"""Floating classroom clocks. Neither the canvas nor the lesson owns the widgets."""
from dataclasses import dataclass
import math

from gi.repository import Gdk, GLib, Gtk, Pango

from lessonclock import Clock, digits, now
from movegrip import TOOL_SIZE, arrow_icon, move_handle
from timeralarm import chime


MIN_WIDTH = 1  # GTK allocations cannot be smaller than one logical pixel.
CARD_WIDTH, CARD_HEIGHT = 316, 368
COMPACT_WIDTH, COMPACT_HEIGHT = 380, 56
TOP_GRIP, BOTTOM_GRIP = 38, 28


def dimensions(compact):
    return (COMPACT_WIDTH, COMPACT_HEIGHT) if compact else (CARD_WIDTH, CARD_HEIGHT)


def timer_limit(overlay, compact=False):
    width, height = dimensions(compact)
    return max(MIN_WIDTH, min(overlay.get_allocated_width(),
                              overlay.get_allocated_height() * width // height))


def timer_height(width, compact=False):
    w, h = dimensions(compact)
    return max(1, round(width * h / w))


CSS = b"""
.lesson .clock, .lesson .clock-alert { background: #13212f; border-radius: 2px; }
.lesson .clock label, .lesson .clock-alert label { color: #edf5ff; font: bold 15px Sans; }
.lesson .clock button, .lesson .clock-alert button {
 min-width: 40px; min-height: 40px; padding: 1px; border-radius: 2px; }
.lesson .clock button, .lesson .clock-alert button, .lesson .clock .timer-move { color: #dfecf6; }
.lesson .clock button:hover, .lesson .clock-alert button:hover { background: #2b4155; }
.lesson .clock button.pinned { color: #ffda45; background: #343931; }
.lesson .clock button.play, .lesson .clock button.play:hover {
 background: #41cebc; color: #13212f; border-radius: 2px; }
.lesson .clock button.done { background: #ff827c; }
.lesson .clock button.play:hover { background: #84ecdc; }
.lesson .clock .small-clock { font: bold 23px monospace; }
.lesson .clock .small-clock.done { color: #ff827c; }
.lesson .clock-panel { padding: 6px; }
.lesson .clock-panel button {
 min-width: 30px; min-height: 30px; padding: 1px; border: 1px solid alpha(currentColor,0.14); }
.lesson .clock-panel button.preset { min-width: 54px; }
.lesson.compact .clock-panel { padding: 3px; }
.lesson.compact .clock-panel button {
 min-width: 26px; min-height: 26px; padding: 0; font-size: .93em; }
.lesson.compact .clock-panel button.preset { min-width: 48px; }
.lesson.compact .clock-panel scale { padding: 3px 8px; }
.lesson.compact .clock-panel scale slider { min-width: 15px; min-height: 15px; }
.lesson .clock-panel button.choice { color: #085b4c; background: #d4f5ea; border-color: #159779; }
.lesson .clock-panel button.accept { background: #106d5b; color: white; font-weight: bold; }
.lesson .clock-panel button.accept label { color: white; }
.lesson .clock-panel button.choice label { color: #085b4c; }
.lesson .clock-panel button.accept:hover { background: #16836d; }
.lesson .clock-panel button.accept:disabled { background: #627878; color: #dedede; }
.lesson .clock-panel scale slider { border-radius: 50%; min-width: 18px; min-height: 18px; }
.lesson .clock-panel scale highlight { background: #16836d; }
.lesson .clock-panel scale { min-height: 20px; }
.lesson .clock-panel .danger { color: #e94c50; }
.lesson .clock button:focus, .lesson .clock-panel button:focus { outline-color: #faa72d; }
"""


def mark(widget, name, active=True):
    context = widget.get_style_context()
    (context.add_class if active else context.remove_class)(name)
    return widget


def icon(button, name, tip):
    if tip != button.get_tooltip_text():
        button.set_image(Gtk.Image.new_from_icon_name(name + "-symbolic", Gtk.IconSize.BUTTON))
        button.set_tooltip_text(tip)
        button.get_accessible().set_name(tip)


def action(name, tip, callback):
    button = Gtk.Button()
    icon(button, name, tip)
    button.connect("clicked", lambda *_: callback())
    return button


def scale(title, limit, value):
    widget = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, limit, 1)
    widget.set_draw_value(False)
    widget.set_round_digits(0)
    widget.set_value(value)
    widget.set_hexpand(True)
    widget.get_accessible().set_name(title)
    widget.set_tooltip_text(title)
    return widget


class Settings:
    def __init__(self, manager, card):
        self.manager, self.card = manager, card
        self.window = manager.window
        prefs = self.window.prefs
        clock = card.clock if card else None
        duration = clock.duration if clock else prefs.timer_seconds
        volume = clock.volume if clock else prefs.timer_volume
        self.watch = bool(clock and clock.watch)
        self.popup = Gtk.Popover.new(card if card else self.window.timer_button)
        self.popup.connect("closed", self.closed)
        if card:
            if card.x > 330:
                self.popup.set_position(Gtk.PositionType.LEFT)
            elif self.window.overlay.get_allocated_width() - card.x - card.get_allocated_width() > 330:
                self.popup.set_position(Gtk.PositionType.RIGHT)
            else:
                rect = Gdk.Rectangle()
                rect.x, rect.y, rect.width, rect.height = card.scaled_rect(card.more)
                self.popup.set_pointing_to(rect)
        panel = mark(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4), "clock-panel")
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        last_width = None

        def fit_window(window, allocation):
            nonlocal last_width
            # Keep the bottom actions reachable, even after tiling an open menu.
            limit = max(120, allocation.height - 96)
            if scroll.get_max_content_height() != limit:
                scroll.set_max_content_height(limit)
            # GTK can retain an open popover's old allocation across a CSS change.
            width = self.popup.get_preferred_width().natural_width
            if width != last_width:
                last_width = width
                self.popup.queue_resize()

        fit_window(self.window, self.window.get_allocation())
        resize = self.window.connect("size-allocate", fit_window)
        self.popup.connect("destroy", lambda *_: self.window.disconnect(resize))
        scroll.add(panel)
        self.popup.add(scroll)
        modes = Gtk.Box(spacing=4)
        panel.add(modes)
        self.modes = []
        for watch, label in enumerate(("Timer", "Stopwatch")):
            mode = Gtk.Button(label=label, hexpand=True)
            mode.set_tooltip_text(self.window.shortcut_hint("stopwatch" if watch else "timer", label))
            mode.connect("clicked", lambda _, value=watch: self.set_mode(bool(value)))
            modes.add(mode)
            self.modes.append(mode)
        modes.add(action("window-close", "Cancel", self.close))
        self.entry = Gtk.Entry(placeholder_text="Timer name", max_length=40)
        self.entry.set_text(clock.label if clock else "")
        self.entry.connect("activate", lambda *_: self.apply())
        panel.add(self.entry)
        self.options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        panel.add(self.options)
        presets = Gtk.Box(homogeneous=True, spacing=4)
        self.options.add(presets)
        self.presets = {}
        for minutes in (5, 10, 15, 30):
            preset = mark(Gtk.Button(label=f"{minutes} min"), "preset")
            preset.set_tooltip_text(f"Set {minutes} minutes")
            preset.connect("clicked", lambda _, m=minutes: self.set_preset(m))
            presets.add(preset)
            self.presets[minutes] = preset
        self.minutes = self.stepper("Minutes", 99, duration // 60)
        self.seconds = self.stepper("Seconds", 59, duration % 60)
        self.options.add(Gtk.Separator())
        sound = Gtk.Box(spacing=4)
        self.options.add(sound)
        self.mute = action("audio-volume-high", "Mute alarm", self.toggle_mute)
        self.volume = scale("Alarm volume", 100, volume)
        self.volume.connect("value-changed", self.refresh)
        self.previous_volume = volume or 50
        self.preview = action("media-playback-start", "Preview alarm", lambda: manager.play(self.level()))
        for item in (self.mute, self.volume, self.preview):
            sound.add(item)
        panel.add(Gtk.Separator())
        actions = Gtk.Box(spacing=5)
        panel.add(actions)
        if card:
            self.delete = mark(action("user-trash", "Delete stopwatch" if card.clock.watch else "Delete timer",
                                      self.remove), "danger")
            actions.add(self.delete)
            actions.add(action("view-restore" if card.compact else "window-minimize",
                               "Expand" if card.compact else "Compact view", self.shrink))
        actions.add(action("document-edit", "Rename", self.rename))
        self.accept = mark(Gtk.Button(hexpand=True), "accept")
        self.accept.connect("clicked", lambda *_: self.apply())
        actions.add(self.accept)
        if not card and manager.cards:
            panel.add(Gtk.Separator())
            for other in manager.cards:
                item = other.clock
                location = "Pinned" if item.page is None else f"Page {self.window.pages.index(item.page)+1}"
                jump = Gtk.Button(label=f"{other.title()[:16]} · {location}")
                jump.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                jump.set_tooltip_text(f"{other.title()} · {location}")
                jump.connect("clicked", lambda _, target=other: self.find(target))
                panel.add(jump)
        self.popup.show_all()
        self.entry.set_visible(bool(self.entry.get_text()))
        self.set_mode(self.watch)
        self.popup.popup()

    def stepper(self, title, limit, value):
        row = Gtk.Box()
        row.pack_start(Gtk.Label(label=title), False, False, 6)
        number = Gtk.Label()
        row.pack_end(number, False, False, 6)
        self.options.add(row)
        slider = scale(title, limit, value)
        def update(*_):
            number.set_markup(f"<b>{int(slider.get_value()):02}</b>")
        update()
        slider.connect("value-changed", update)
        slider.connect("value-changed", self.refresh)
        controls = Gtk.Box()
        controls.add(action("list-remove", "Decrease " + title.lower(),
                            lambda: slider.set_value(slider.get_value() - 1)))
        controls.add(slider)
        controls.add(action("list-add", "Increase " + title.lower(),
                            lambda: slider.set_value(slider.get_value() + 1)))
        self.options.add(controls)
        return slider

    def set_preset(self, minutes):
        self.minutes.set_value(minutes)
        self.seconds.set_value(0)

    def set_mode(self, watch):
        self.watch = watch
        title = "Stopwatch name" if watch else "Timer name"
        self.entry.set_placeholder_text(title)
        self.entry.set_tooltip_text(title)
        self.options.set_visible(not watch)
        for mode, control in enumerate(self.modes):
            mark(control, "choice", mode == watch)
        self.refresh()

    def duration(self):
        return int(self.minutes.get_value()) * 60 + int(self.seconds.get_value())

    def level(self):
        return int(self.volume.get_value())

    def toggle_mute(self):
        if self.level():
            self.previous_volume = self.level()
            self.volume.set_value(0)
        else:
            self.volume.set_value(self.previous_volume)

    def refresh(self, *_):
        for minutes, preset in self.presets.items():
            mark(preset, "choice", self.duration() == minutes * 60)
        self.accept.set_sensitive(self.watch or self.duration() > 0)
        caption = "Start"
        if self.card:
            clock = self.card.clock
            changed = self.watch != clock.watch or (not self.watch and self.duration() != clock.duration)
            caption = "Restart" if changed and clock.started is not None else "Set"
        self.accept.set_label(caption)
        self.accept.set_tooltip_text(caption)
        self.preview.set_sensitive(self.level() > 0)
        if self.level():
            icon(self.mute, "audio-volume-high", "Mute alarm")
        else:
            icon(self.mute, "audio-volume-muted", "Unmute alarm")

    def rename(self):
        self.entry.show()
        self.entry.grab_focus()

    def find(self, target):
        self.close()
        self.manager.find(target)

    def shrink(self):
        self.close()
        self.card.set_compact(not self.card.compact)

    def remove(self):
        self.close()
        self.manager.remove(self.card)

    def apply(self):
        if not self.accept.get_sensitive():
            return
        prefs = self.window.prefs
        if not self.watch:
            prefs.timer_seconds, prefs.timer_volume = self.duration(), self.level()
            self.window.queue_preference_save()
        title = self.entry.get_text().strip()
        volume, duration = self.level(), self.duration()
        self.close()
        if self.card:
            clock = self.card.clock
            clock.label = title
            if not self.watch:
                clock.volume = volume
            clock.configure(clock.duration if self.watch else duration, self.watch, now())
            self.manager.update()
        else:
            self.manager.add(Clock(self.manager.page(), prefs.timer_seconds, prefs.timer_volume,
                                   self.watch, title))

    def close(self):
        self.popup.popdown()

    def closed(self, *_):
        if self.manager.settings is self:
            self.manager.settings = None
        self.popup.destroy()


@dataclass(eq=False)
class ParkedClock:
    """Session-only entry in the same edge picker as lesson objects."""
    card: object
    edge: str
    fraction: float

    def tile(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                      width_request=144, height_request=86, valign=Gtk.Align.CENTER)
        clock = self.card.clock
        box.add(Gtk.Image.new_from_icon_name("alarm-symbolic", Gtk.IconSize.LARGE_TOOLBAR))
        box.add(Gtk.Label(label=self.card.title(), ellipsize=Pango.EllipsizeMode.END, max_width_chars=16))
        box.add(Gtk.Label(label=digits(clock.read(now())) + " · " + clock.state))
        return box


class Card(Gtk.EventBox):
    def __init__(self, manager, clock):
        super().__init__()
        self.manager, self.clock = manager, clock
        self.compact = False
        self.width = CARD_WIDTH
        self.other_width = None
        self.x, self.y = 12, 12
        self.value = None
        mark(self, "clock")
        # Keep one native layout at design size, then render and hit-test it
        # through the same scale. GTK button minimums never limit the clock.
        self.set_above_child(True)
        self.origin = self.pressed = self.hover = self.parked = None
        self.connect("grab-broken-event", self.cancel_move)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self.tooltip)
        self.connect("button-press-event", self.begin)
        self.connect("motion-notify-event", self.move)
        self.connect("button-release-event", self.release)
        self.connect("leave-notify-event", self.left)
        self.connect("enter-notify-event", self.show_handle)
        self.connect("unmap", self.hide_handle)
        # This handle stays at toolbar size, even for a one-pixel clock.
        self.hide_source = 0
        grip = self.floating_grip = mark(move_handle("Move"), "shape-appearance")
        grip.set_no_show_all(True)
        grip.get_child().show()
        grip.add_events(Gdk.EventMask.BUTTON1_MOTION_MASK)
        grip.connect("enter-notify-event", self.show_handle)
        grip.connect("leave-notify-event", self.left)
        grip.connect("button-press-event", self.begin)
        grip.connect("motion-notify-event", self.move)
        grip.connect("button-release-event", self.release)
        grip.connect("grab-broken-event", self.cancel_move)
        self.connect("destroy", lambda *_: grip.destroy())
        # Compact buttons are mapped after the card. Keep their unscaled
        # input windows below the card's event layer even when remapped,
        # otherwise e.g. Pause can intercept a click on the scaled Expand.
        layout = Gtk.Fixed()
        layout.set_has_window(True)
        self.add(layout)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        layout.put(self.body, 0, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=6)
        self.body.pack_start(box, True, True, 0)
        head = self.head = Gtk.Box(spacing=2)
        box.add(head)
        self.name = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.top_grip = self.grip(TOP_GRIP)
        self.top_right_grip = self.grip(TOP_GRIP)
        head.add(self.top_grip)
        title = Gtk.Box(spacing=5)
        self.move_icon = mark(arrow_icon(), "timer-move")
        self.move_icon.set_valign(Gtk.Align.CENTER)
        title.add(self.move_icon)
        title.pack_start(self.name, True, True, 0)
        self.move_grip = title
        self.move_grip.set_tooltip_text("Move")
        head.pack_start(self.move_grip, True, True, 0)
        self.small_play = action("media-playback-start", "Start", self.toggle)
        self.pin = action("view-pin", "Pin across pages", self.pin_here)
        self.expand = action("view-restore", "Expand", lambda: self.set_compact(False))
        self.more = action("view-more-horizontal", "Settings", lambda: manager.open(self))
        for button in (self.small_play, self.pin, self.expand, self.more):
            head.add(button)
        head.add(self.top_right_grip)
        self.face = Gtk.DrawingArea()
        self.face.set_has_window(False)
        self.face.connect("draw", self.draw_face)
        box.pack_start(self.face, True, True, 0)
        self.controls = Gtk.Box(spacing=2)
        box.add(self.controls)
        self.reset = action("view-refresh", "Reset", self.restart)
        self.play = mark(action("media-playback-start", "Start", self.toggle), "play")
        self.less = Gtk.Button(label="−1")
        self.extra = Gtk.Button(label="+1")
        for control, tip in ((self.less, "Subtract one minute"), (self.extra, "Add one minute")):
            control.set_tooltip_text(tip)
            control.get_accessible().set_name(tip)
            control.connect("clicked", self.adjust_minute)
        self.controls.set_center_widget(self.play)
        self.bottom_left_grip = self.grip(BOTTOM_GRIP)
        self.bottom_grip = self.grip(BOTTOM_GRIP)
        self.corners = {self.top_grip: (True, True), self.top_right_grip: (False, True),
                        self.bottom_left_grip: (True, False), self.bottom_grip: (False, False)}
        self.controls.pack_start(self.bottom_left_grip, False, False, 0)
        self.controls.pack_start(self.reset, False, False, 0)
        self.controls.pack_start(self.less, True, False, 0)
        self.controls.pack_end(self.bottom_grip, False, False, 0)
        self.controls.pack_end(self.extra, True, False, 0)
        self.targets = (self.move_grip, self.more, self.pin, self.play, self.less, self.extra,
                        self.reset, self.small_play, self.expand)
        # GTK checks children at unscaled layout coordinates before querying
        # this card. Keep their labels, but let only the scaled card show them.
        for control in (*self.targets, *self.corners):
            control.set_has_tooltip(False)
            control.connect("notify::tooltip-text", lambda child, _: child.set_has_tooltip(False))
        mark(self.small_play, "play")
        self.show_all()
        self.set_no_show_all(True)
        self.set_compact(False)

    @staticmethod
    def grip(width):
        area = Gtk.DrawingArea()
        area.set_has_window(False)
        area.set_size_request(width, 26)
        area.set_tooltip_text("Resize")
        area.get_accessible().set_name("Resize")
        return area

    def stop_hiding(self):
        if self.hide_source:
            GLib.source_remove(self.hide_source)
            self.hide_source = 0

    def show_handle(self, *_):
        self.stop_hiding()
        if self.manager.moving or self.manager.settings or not self.get_mapped():
            return
        if self.compact or self.get_allocated_width() < CARD_WIDTH:
            other = self.manager.handle_card
            if other is not None and other is not self:
                other.hide_handle()
            self.manager.handle_card = self
            self.manager.window.overlay.reorder_overlay(self.floating_grip, -1)
            self.floating_grip.show()

    def left(self, *_):
        self.highlight(None)
        self.stop_hiding()
        if self.floating_grip.get_visible() and not self.origin:
            self.hide_source = GLib.timeout_add(550, self.hide_handle)

    def hide_handle(self, *_):
        self.stop_hiding()
        self.floating_grip.hide()
        if self.manager.handle_card is self:
            self.manager.handle_card = None
        return False

    def scale(self):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        # The requested design size is a minimum. Native themes can lay
        # out wider or taller buttons, especially on Windows.
        return (width / max(self.base_width, self.body.get_allocated_width()),
                height / max(self.base_height, self.body.get_allocated_height()))

    def do_draw(self, cr):
        Gtk.render_background(self.get_style_context(), cr, 0, 0,
                              self.get_allocated_width(), self.get_allocated_height())
        cr.save()
        cr.scale(*self.scale())
        self.body.draw(cr)
        cr.restore()
        # Draw above the scaled GTK body. Its children can be clipped
        # outside the native event box when the timer is small.
        width, height = self.get_allocated_width(), self.get_allocated_height()
        side = min(8, width*.055, height*.38)
        for grip, (left, top) in self.corners.items():
            cr.save()
            cr.translate(0 if left else width, 0 if top else height)
            cr.scale(1 if left else -1, 1 if top else -1)
            cr.translate(side*.23, side*.23)
            cr.set_source_rgb(*((.36, .92, .82) if self.hover is grip else (.91, .95, 1)))
            cr.move_to(0, 0)
            cr.line_to(side, 0)
            cr.line_to(0, side)
            cr.close_path()
            cr.fill()
            cr.restore()
        return True

    def scaled_rect(self, control):
        sx, sy = self.scale()
        x, y = control.translate_coordinates(self.body, 0, 0) or (0, 0)
        return (round(x*sx), round(y*sy), max(1, round(control.get_allocated_width()*sx)),
                max(1, round(control.get_allocated_height()*sy)))

    def target(self, x, y):
        # Reserve both ends of the compact strip, split at its midline.
        # The full view keeps the centre of each side free for moving.
        width, height = self.get_allocated_width(), self.get_allocated_height()
        top = y < height / 2
        if self.compact or width < 12 or min(y, height-y) <= height * .14:
            span = TOP_GRIP if self.compact or top else BOTTOM_GRIP
            if width < 12 or min(x, width-x) <= (span + 6) * self.scale()[0]:
                if x < width / 2:
                    return self.top_grip if top else self.bottom_left_grip
                return self.top_right_grip if top else self.bottom_grip
        for control in self.targets:
            if control.get_mapped():
                left, top, width, height = self.scaled_rect(control)
                if left <= x < left+width and top <= y < top+height:
                    return control
        # The face and unoccupied space are also drag surfaces.
        return self.move_grip

    def tooltip(self, widget, x, y, keyboard, tooltip):
        control = self.target(x, y)
        if control and not self.origin:
            # Keep the tooltip near this point instead of the entire card.
            area = Gdk.Rectangle()
            area.x, area.y, area.width, area.height = x-6, y-6, 13, 13
            tooltip.set_tip_area(area)
            tooltip.set_text(control.get_tooltip_text())
            return True
        return False

    def highlight(self, control):
        if self.hover is control:
            return
        if self.hover:
            self.hover.unset_state_flags(Gtk.StateFlags.PRELIGHT)
        self.hover = control
        cursor = None
        if control is self.move_grip:
            cursor = "move"
        elif control in self.corners:
            left, top = self.corners[control]
            cursor = "nwse-resize" if left == top else "nesw-resize"
        if self.get_window():
            self.get_window().set_cursor(Gdk.Cursor.new_from_name(self.get_display(), cursor) if cursor else None)
        if control:
            control.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
        self.queue_draw()

    def begin(self, widget, event):
        if event.button != 1:
            return False
        window = self.manager.window
        if window.board.trash.active:
            return False
        self.manager.raise_card(self)
        self.show_handle()
        self.pressed = self.move_grip if widget is self.floating_grip else self.target(event.x, event.y)
        if self.pressed is self.move_grip:
            self.dragging_grip = widget is self.floating_grip
            if self.dragging_grip:
                gx, gy = widget.translate_coordinates(window.overlay, 0, 0)
                self.grip_dx, self.grip_dy = gx - self.x, gy - self.y
            _, bx, by = window.board.get_window().get_origin()
            self.board_origin = event.x_root-bx, event.y_root-by
        self.origin = (event.x_root, event.y_root, self.x, self.y, self.get_allocated_width())
        return True

    def move(self, widget, event):
        if not self.origin or not event.state & Gdk.ModifierType.BUTTON1_MASK:
            if widget is self:
                self.highlight(self.target(event.x, event.y))
            return False
        x, y, left, top, width = self.origin
        dx, dy = event.x_root - x, event.y_root - y
        if self.pressed in self.corners:
            from_left, from_top = self.corners[self.pressed]
            if width == MIN_WIDTH:
                # Corners coincide at one pixel. Let any outward drag grow it.
                from_left, from_top = dx < 0, dy < 0
            # A thin strip should not amplify a small vertical wobble.
            if not self.compact:
                dy *= CARD_WIDTH / CARD_HEIGHT
            delta = max(-dx if from_left else dx, -dy if from_top else dy, key=abs)
            self.resize_from(left, top, width, round(delta), from_top, from_left)
        elif self.pressed is self.move_grip:
            self.track_move(dx, dy)
        self.manager.window.overlay.queue_allocate()
        return True

    def track_move(self, dx, dy):
        window = self.manager.window
        trash = window.board.trash
        trash.track(self.board_origin, dx, dy, clock=self)
        if trash.active:
            if not self.manager.moving and window.presenting:
                window.overlay.reorder_overlay(window.fullscreen_bars.frames[window.footer], -1)
            if not self.dragging_grip and self.floating_grip.get_visible():
                self.hide_handle()
            self.manager.moving = self
            self.x, self.y = round(self.origin[2]+dx), round(self.origin[3]+dy)

    def cancel_move(self, *_):
        if self.manager.moving is self:
            self.manager.moving = None
            self.x, self.y = self.origin[2:4]
            self.manager.window.board.trash.reset()
            self.manager.window.overlay.queue_allocate()
        self.pressed = self.origin = None
        self.hide_handle()

    def release(self, widget, event):
        button = self.pressed
        self.stop_hiding()
        if self.floating_grip.get_visible():
            self.hide_source = GLib.timeout_add(1800, self.hide_handle)
        if button is self.move_grip and self.origin:
            x, y, left, top, _ = self.origin
            if event.button == 1:
                self.track_move(event.x_root-x, event.y_root-y)
            if self.manager.moving is self:
                self.manager.moving = None
                window = self.manager.window
                target = window.board.trash.drop(delete=lambda: self.manager.remove(self), park=self.park)
                self.pressed = self.origin = None
                if target:
                    self.x, self.y = left, top
                    target()
                else:
                    window.overlay.queue_allocate()
                return True
        self.pressed = self.origin = None
        if isinstance(button, Gtk.Button) and button.get_sensitive() and self.target(event.x, event.y) is button:
            self.hide_handle()
            button.clicked()
        return True

    def park(self, edge, fraction):
        self.parked = ParkedClock(self, edge, fraction)
        self.highlight(None)
        self.manager.update()

    def resize_from(self, left, top, width, delta, from_top, from_left=None):
        # Clamp the position after computing the size. A clock against an edge
        # can still grow inward to fill the available height or width.
        overlay = self.manager.window.overlay
        self.width = max(MIN_WIDTH, min(timer_limit(overlay, self.compact), width + delta))
        if from_left is None:
            from_left = from_top
        self.x = left + (width - self.width if from_left else 0)
        self.y = top
        if from_top:
            self.y += timer_height(width, self.compact) - timer_height(self.width, self.compact)

    def title(self):
        return self.clock.label or ("Stopwatch" if self.clock.watch else "Timer")

    def update_title(self):
        self.name.set_text(digits(self.value) if self.compact else self.title())

    def set_compact(self, compact):
        if self.compact != compact:
            # Each view remembers its own size for the life of the clock.
            previous = self.width
            self.width = self.other_width if self.other_width is not None else min(previous, 176)
            self.other_width = previous
        self.compact = compact
        self.base_width, self.base_height = dimensions(compact)
        self.body.set_size_request(self.base_width, self.base_height)
        mark(self.name, "small-clock", compact)
        for item in (self.face, self.controls):
            item.set_visible(not compact)
        for item in (self.small_play, self.expand):
            item.set_visible(compact)
        self.refresh(now())
        self.queue_resize()

    def pin_here(self):
        self.clock.page = self.manager.page() if self.clock.page is None else None
        self.manager.update()

    def toggle(self):
        self.clock.toggle(now())
        self.manager.update()

    def restart(self):
        self.clock.reset()
        self.manager.update()

    def adjust_minute(self, button):
        if button is self.less:
            self.clock.shorten(now())
        else:
            self.clock.extend(now())
        self.manager.update()

    def refresh(self, at):
        clock = self.clock
        self.value = clock.read(at)
        finished = clock.state == "Time’s up"
        self.update_title()
        mark(self.name, "done", finished)
        self.face.get_accessible().set_name(f"{digits(self.value)} {clock.state}")
        mark(self.pin, "pinned", clock.page is None)
        self.pin.set_sensitive(self.manager.page() is not None)
        icon(self.pin, "view-pin", "Pin across pages" if clock.page else "Keep on this page")
        for button in (self.play, self.small_play):
            mark(button, "done", finished)
            if finished:
                icon(button, "object-select", "Dismiss alarm")
            elif clock.started is not None:
                icon(button, "media-playback-pause", "Pause")
            else:
                icon(button, "media-playback-start", "Resume" if clock.state == "Paused" else "Start")
        self.less.set_visible(not clock.watch)
        self.less.set_sensitive(not finished)
        self.extra.set_visible(not clock.watch)
        self.queue_draw()

    def draw_face(self, area, cr):
        w, h = area.get_allocated_width(), area.get_allocated_height()
        size = min(w, h)
        if size < 8:
            return
        clock = self.clock
        fraction = 1 if clock.watch else self.value / clock.total
        teal, yellow, red = (.25,.81,.74), (1,.85,.27), (1,.51,.49)
        color = teal if fraction > .25 else yellow if fraction > .10 else red
        cr.translate(w/2, h/2)
        cr.scale(size, size)
        cr.set_line_width(.043)
        cr.set_source_rgb(.18,.26,.33)
        cr.arc(0, 0, .46, 0, math.tau)
        cr.stroke()
        cr.set_source_rgb(*color)
        cr.set_line_cap(1)
        cr.arc(0, 0, .46, -math.pi/2, math.tau * (fraction or 1) - math.pi/2)
        cr.stroke()

        def text(string, scale, y, bold):
            cr.select_font_face("Sans", 0, int(bold))
            cr.set_font_size(scale)
            x0, y0, width, height = cr.text_extents(string)[:4]
            if width > .78:
                cr.set_font_size(scale*.78/width)
                x0, y0, width, height = cr.text_extents(string)[:4]
            cr.move_to(-width/2 - x0, y-height/2-y0)
            cr.show_text(string)

        cr.set_source_rgb(.94,.97,1)
        text(digits(self.value), .23, -.04, True)
        cr.set_source_rgb(*((.71,.79,.84) if fraction else red))
        subtitle = clock.state
        if subtitle == "Running" and not clock.watch:
            subtitle = "of " + digits(clock.total)
        text(subtitle, max(.067, 10 / size), .145, False)


class Timers:
    def __init__(self, window):
        self.window = window
        self.cards = []
        self.handle_card = None
        self.moving = None
        self.settings = None
        self.source = 0
        self.current = None
        self.page_count = 0
        self.alert = None
        self.expired = None
        window.overlay.connect("get-child-position", self.position)

    def page(self):
        return self.window.pages[self.window.index] if self.window.pages else None

    def open(self, card=None):
        if self.settings:
            self.settings.close()
        if self.handle_card:
            self.handle_card.hide_handle()
        self.settings = Settings(self, card)
        return self.settings

    def play(self, volume):
        def fallback():
            if not self.window.closed:
                self.window.get_display().beep()
                self.window.message("Timer chime unavailable. Check audio output.")
        chime(volume, lambda: GLib.idle_add(fallback))

    def position(self, overlay, child, rect):
        if not isinstance(child, Card):
            card = self.handle_card
            if not card or child is not card.floating_grip:
                return False
            x, y, w, h = self.window.visible_page_bounds()
            side = TOOL_SIZE
            if self.moving is card:
                # Keep the handle under the pointer when crossing the top edge.
                rect.x, rect.y = card.x + card.grip_dx, card.y + card.grip_dy
            else:
                above = card.y - side - 2
                below = card.y + card.get_allocated_height() + 2
                top = above if above >= y or below+side > y+h else below
                rect.x = round(max(x, min(x+w-side, card.x)))
                rect.y = round(max(y, min(y+h-side, top)))
            rect.width = rect.height = side
            return True
        w, h = overlay.get_allocated_width(), overlay.get_allocated_height()
        width = min(child.width, timer_limit(overlay, child.compact))
        height = min(h, timer_height(width, child.compact))
        rect.width, rect.height = width, height
        if child is self.moving:
            rect.x, rect.y = child.x, child.y
            return True
        rect.x = child.x = max(0, min(w-width, child.x))
        rect.y = child.y = max(0, min(h-height, child.y))
        return True

    def raise_card(self, card):
        self.window.overlay.reorder_overlay(card, -1)
        if self.alert:
            self.window.overlay.reorder_overlay(self.alert, -1)

    def start_size(self):
        # Only the starting size has a readability floor. The user can
        # still resize to a single pixel or expand to the full viewport.
        _, _, width, height = self.window.visible_page_bounds()
        return max(MIN_WIDTH, min(240, max(128, round(width/8)),
                                  int(width), int(height*CARD_WIDTH/CARD_HEIGHT)))

    def add(self, clock):
        card = Card(self, clock)
        overlay = self.window.overlay
        left, top, w, h = self.window.visible_page_bounds()
        width = card.width = self.start_size()
        height = timer_height(width)
        gap = max(0, min(10, int((w-width)/2), int((h-height)/2)))
        visible = [c for c in self.cards if c.get_visible()]
        right = round(left+w) - gap - width
        for y in range(round(top)+gap, round(top+h)-height+1, height+gap):
            for x in range(right, round(left)-1, -width-gap):
                if all(x >= c.x+c.get_allocated_width() or c.x >= x+width or
                       y >= c.y+c.get_allocated_height() or c.y >= y+height for c in visible):
                    card.x, card.y = x, y
                    break
            else:
                continue
            break
        else:
            offset = len(visible) % 6 * 24
            card.x = max(round(left), right-offset)
            card.y = min(round(top+h)-height, round(top)+gap+offset)
        self.cards.append(card)
        overlay.add_overlay(card)
        overlay.add_overlay(card.floating_grip)
        clock.toggle(now())
        self.update()
        return card

    def parked_here(self):
        page = self.page()
        return tuple(c.parked for c in self.cards if c.parked and
                     (c.clock.page is None or c.clock.page is page))

    def restore(self, entry, point=None):
        card = entry.card
        if card not in self.cards or card.parked is not entry:
            return
        left, top, w, h = self.window.visible_page_bounds()
        width = min(card.width, timer_limit(self.window.overlay, card.compact))
        height = timer_height(width, card.compact)
        if point:
            card.x, card.y = point[0]-width/2, point[1]-height/2
        card.x = round(max(left, min(left+w-width, card.x)))
        card.y = round(max(top, min(top+h-height, card.y)))
        card.parked = None
        self.update()
        self.raise_card(card)
        self.window.overlay.queue_allocate()

    def find(self, card):
        if card.width < 44:
            card.width = self.start_size()
            self.window.overlay.queue_allocate()
        if card.clock.page is not None:
            self.window.select_preview_page(card.clock.page)
        if card.parked:
            self.restore(card.parked)
        else:
            self.raise_card(card)

    def sync(self):
        if self.cards and (self.page() is not self.current or len(self.window.pages) != self.page_count):
            self.update()

    def can_delete_page(self, page):
        if not any(c.clock.page is page and c.clock.started is not None for c in self.cards):
            return True
        dialog = Gtk.MessageDialog(transient_for=self.window, modal=True, destroy_with_parent=True,
                                   text="Pin running timers and remove this page?")
        dialog.format_secondary_text("Timers on this page will follow you across pages.")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Pin and remove page", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        response = dialog.run()
        dialog.destroy()
        return response == Gtk.ResponseType.ACCEPT

    def remove(self, card):
        if card in self.cards:
            card.cancel_move()
            self.cards.remove(card)
            card.destroy()
            self.update()

    def clear(self):
        if self.settings:
            self.settings.close()
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        for card in self.cards:
            card.cancel_move()
            card.destroy()
        self.cards.clear()
        if not self.window.closed:
            self.window.park_tabs.sync()
        self.current = None
        self.show_alert(None)

    def wake(self):
        self.source = 0
        self.update(force=False)
        return False

    def update(self, force=True):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        at = now()
        if self.moving and self.page() is not self.current:
            self.moving.cancel_move()
        self.current = self.page()
        self.page_count = len(self.window.pages)
        volume, hidden, delay = 0, None, None
        for card in self.cards:
            clock = card.clock
            if force and clock.page is not None and clock.page not in self.window.pages:
                clock.page = None  # A removed page must never strand a running timer.
            visible = not card.parked and (clock.page is None or clock.page is self.current)
            if clock.tick(at):
                volume = max(volume, clock.volume)
            if clock.started is not None:
                # Only wake at whole seconds. Never poll faster than the display changes.
                if visible or not clock.watch:
                    wait = 1 - ((clock.elapsed + (at - clock.started)) % 1) if visible else 1
                    delay = min(delay or 1, wait)
            if not visible and clock.state == "Time’s up" and not hidden:
                hidden = card
            card.set_visible(visible)
            if visible and (force or card.value != clock.read(at)):
                card.refresh(at)
        if volume:
            self.play(volume)
        if force:
            self.window.park_tabs.sync()
        self.show_alert(hidden)
        if delay is not None:
            self.source = GLib.timeout_add(max(1, math.ceil(delay*1000)), self.wake)

    def show_alert(self, card):
        if card is None and self.expired is None:
            return
        if card is not self.expired:
            if self.alert:
                self.alert.destroy()
            self.expired, self.alert = card, None
            if card is None:
                return
            self.alert = mark(Gtk.Box(spacing=6, halign=Gtk.Align.CENTER, valign=Gtk.Align.END,
                                       margin_bottom=12), "clock-alert")
            self.message = Gtk.Label(margin_start=12, ellipsize=Pango.EllipsizeMode.END, max_width_chars=26)
            self.jump = Gtk.Button()
            self.jump.connect("clicked", lambda *_: self.find(card))
            self.alert.add(self.message)
            self.alert.add(self.jump)
            self.alert.add(action("window-close", "Dismiss alarm", card.restart))
            self.window.overlay.add_overlay(self.alert)
            self.alert.show_all()
        self.message.set_text(card.title() + " · Time’s up")
        page = card.clock.page
        self.jump.set_label("Show timer" if page is None or page is self.current
                            else f"Page {self.window.pages.index(page)+1}")
        self.jump.set_tooltip_text(self.jump.get_label())
