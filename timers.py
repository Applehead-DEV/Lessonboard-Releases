"""Floating classroom clocks. Neither the canvas nor the lesson owns the widgets."""
from dataclasses import dataclass
import math

from gi.repository import Gdk, GLib, Gtk, Pango

from imagecrop import ImageCrop
from textlayer import handle_at
from lessonclock import Clock, digits, now
from movegrip import HandleTouch, TOOL_SIZE, hover_hint, move_handle
from timeralarm import chime
from touchkeyboard import finger


MIN_WIDTH = 8  # Maintain a visible short side in both layouts.
CARD_WIDTH, CARD_HEIGHT = 316, 368
COMPACT_WIDTH, COMPACT_HEIGHT = 380, 56
TOP_GRIP, BOTTOM_GRIP = 38, 28


def dimensions(compact):
    return (COMPACT_WIDTH, COMPACT_HEIGHT) if compact else (CARD_WIDTH, CARD_HEIGHT)


def minimum_width(compact):
    w, h = dimensions(compact)
    return max(MIN_WIDTH, math.ceil(MIN_WIDTH*w/h))


def timer_limit(overlay, compact=False):
    width, height = dimensions(compact)
    return max(minimum_width(compact), min(overlay.get_allocated_width(),
                              overlay.get_allocated_height() * width // height))


def timer_height(width, compact=False):
    w, h = dimensions(compact)
    return max(MIN_WIDTH, round(width * h / w))


CSS = b"""
.lesson .clock, .lesson .clock-alert { background: #13212f; border-radius: 2px; }
.lesson .clock label, .lesson .clock-alert label { color: #edf5ff; font: bold 15px Sans; }
.lesson .clock button, .lesson .clock-alert button {
 min-width: 40px; min-height: 40px; padding: 1px; border-radius: 2px; }
.lesson .clock button, .lesson .clock-alert button { color: #dfecf6; }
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
        # GTK can leave a tooltip anchored to the emulated pointer after
        # a tap. Its native window covers the first row and steals the next
        # touch, which GTK interprets as clicking outside the popover.
        anchor = card if card else self.window.timer_button
        anchor.set_has_tooltip(False)
        self.popup = Gtk.Popover.new(anchor)
        if card:
            # A Win32 modal grab can crash GTK on touch when Settings shrinks
            # to stopwatch mode and closes. Dismiss on outside press instead.
            self.popup.set_modal(False)
        self.popup.set_transitions_enabled(False)
        self.popup.connect("closed", self.closed)
        if not card:
            self.keyboard_input = self.window.keyboard.watch(self.popup)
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

        def detach(*_):
            if self.window.handler_is_connected(resize):
                self.window.disconnect(resize)
                anchor.set_has_tooltip(True)

        self.detach = detach
        self.popup.connect("destroy", detach)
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
        # Keep mode buttons and the right-hand steppers aligned when
        # switching modes next to an edge. Only the height should change.
        self.mode_content = Gtk.Stack(hhomogeneous=True, vhomogeneous=False)
        self.mode_content.add_named(self.options, "timer")
        self.mode_content.add_named(Gtk.Box(), "stopwatch")
        panel.add(self.mode_content)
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
                               "Expand" if card.compact else "Compact view", self.request_shrink))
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
        # A rapid tap on the name while a panel control is fading can
        # crash GTK 3 in popover allocation. Limit the workaround to this
        # menu and preserve direct pressed feedback.
        css = Gtk.CssProvider()
        css.load_from_data(b"* { transition: none; animation: none; }")

        def instant(widget):
            widget.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            if isinstance(widget, Gtk.Container):
                widget.foreach(instant)

        instant(self.popup)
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
        self.mode_content.set_visible_child_name("stopwatch" if watch else "timer")
        for mode, control in enumerate(self.modes):
            mark(control, "choice", mode == watch)
        self.refresh()
        self._settle_layout()

    def _settle_layout(self):
        # A popover can retain its old size until the next window redraw,
        # moving Apply or the name field under an in-progress second tap.
        # Allocate the new layout now, without spinning the event loop.
        if self.popup.get_mapped():
            self.window.queue_resize()
            self.window.check_resize()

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
        self._settle_layout()
        self.entry.grab_focus()

    def find(self, target):
        self.close()
        self.manager.find(target)

    def request_shrink(self):
        # Avoid unmapping the menu and resizing its parent in the middle of
        # Win32 GTK's touch-release dispatch. Ignore a subsequently closed menu.
        def apply():
            if self.manager.settings is self and self.card in self.manager.cards:
                self.shrink()
            return False
        GLib.idle_add(apply)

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
        self.detach()

    def closed(self, *_):
        if self.manager.settings is self:
            self.manager.settings = None
        # GTK emits closed before releasing the modal grab. Let that finish
        # before tearing down the popup or raising sibling input windows.
        def dispose():
            self.popup.destroy()
            if not self.window.closed and self.card in self.manager.selected:
                self.card.show_handle()
            return False
        GLib.idle_add(dispose)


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
        self.crop = self.other_crop = (0., 0., 1., 1.)
        self.last_frame = None
        self.connect("size-allocate", self.frame_changed)
        self.x, self.y = 12, 12
        self.value = None
        mark(self, "clock")
        # Keep one native layout at design size, then render and hit-test it
        # through the same scale. GTK button minimums never limit the clock.
        self.set_above_child(True)
        self.origin = self.pressed = self.hover = self.parked = None
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.set_has_tooltip(True)
        hover_hint(self)
        self.connect("query-tooltip", self.tooltip)
        self.connect("button-press-event", self.begin)
        self.connect("motion-notify-event", self.move)
        self.connect("button-release-event", self.release)
        self.connect("leave-notify-event", self.left)
        self.connect("enter-notify-event", self.show_handle)
        self.connect("unmap", self.cancel_move)
        self.quick = None
        # Keep a full-size touch target even at the minimum clock size.
        self.hide_source = 0
        grip = self.floating_grip = mark(move_handle("Move"), "shape-appearance")
        self.touch = HandleTouch(self.manager.window, self._begin_touch, self.move, self.release, self.cancel_move)
        self.touch.watch(self, self.cancel_move)
        self.touch.watch(grip, self.cancel_move)
        grip.set_no_show_all(True)
        grip.get_child().show()
        grip.add_events(Gdk.EventMask.BUTTON1_MOTION_MASK)
        grip.connect("enter-notify-event", self.show_handle)
        grip.connect("leave-notify-event", self.left)
        grip.connect("button-press-event", self.begin)
        grip.connect("motion-notify-event", self.move)
        grip.connect("button-release-event", self.release)
        self.connect("destroy", lambda *_: grip.destroy())
        trash = self.delete_button = mark(action("user-trash", "Delete", self.delete), "shape-appearance")
        trash.set_size_request(TOOL_SIZE, TOOL_SIZE)
        trash.get_image().show()
        trash.set_no_show_all(True)
        trash.connect("enter-notify-event", self.show_handle)
        trash.connect("leave-notify-event", self.left)
        self.connect("destroy", lambda *_: trash.destroy())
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
        # Keep the whole header draggable, even when the teacher hasn't
        # named the clock. The floating handle is the only move icon.
        self.move_grip = self.name
        self.move_grip.set_tooltip_text("Move")
        head.pack_start(self.move_grip, True, True, 0)
        self.small_play = action("media-playback-start", "Start", self.toggle)
        self.pin = action("view-pin", "Pin across pages", self.pin_here)
        self.expand = action("window-minimize", "Compact view", lambda: self.set_compact(not self.compact))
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

    def delete(self):
        if self.manager.moving or self.origin:
            return
        if self in self.manager.selected:
            self.manager.window.delete_selected_objects()
        else:
            self.manager.remove(self)

    def show_handle(self, *_):
        self.stop_hiding()
        if self.manager.moving or self.manager.settings or not self.get_mapped():
            return
        if self.manager.selected and self not in self.manager.selected and not self.pressed:
            return
        other = self.manager.handle_card
        if other is not None and other is not self:
            other.hide_handle()
        self.manager.handle_card = self
        self.manager.window.overlay.reorder_overlay(self.floating_grip, -1)
        self.floating_grip.show()
        # A mixed marquee already has one Delete button on the canvas strip.
        if self in self.manager.selected and self.manager.window.board.selected_objects:
            self.delete_button.hide()
        else:
            self.manager.window.overlay.reorder_overlay(self.delete_button, -1)
            self.delete_button.show()

    def left(self, *_):
        self.highlight(None)
        self.stop_hiding()
        if self.floating_grip.get_visible() and not self.origin and self not in self.manager.selected:
            self.hide_source = GLib.timeout_add(550, self.hide_handle)

    def hide_handle(self, *_):
        self.stop_hiding()
        self.floating_grip.hide()
        self.delete_button.hide()
        if self.manager.handle_card is self:
            self.manager.handle_card = None
        return False

    def frame_changed(self, *_):
        if self in self.manager.selected:
            frame = self.rect(None)
            if self.last_frame != frame:
                self.last_frame = frame
                self.manager.window.board.queue_draw()

    def source_size(self):
        width = min(self.width, timer_limit(self.manager.window.overlay, self.compact))
        return width, timer_height(width, self.compact)

    def visible_size(self, width=None):
        w, h = self.source_size() if width is None else (width, timer_height(width, self.compact))
        l, t, r, b = self.crop
        return max(MIN_WIDTH, round(w*(r-l))), max(MIN_WIDTH, round(h*(b-t)))

    def rect(self, geometry):
        # The clock and canvas share the overlay's coordinates. Give very
        # small clocks room for distinct crop bars and resize handles.
        w, h = self.visible_size()
        return (self.x-max(9, (72-w)/2), self.y-max(9, (72-h)/2),
                max(72, w+18), max(72, h+18))

    def contains(self, x, y, geometry):
        left, top, w, h = self.rect(geometry)
        return left <= x <= left+w and top <= y <= top+h

    def scale(self):
        width, height = self.source_size()
        # A native theme can lay out buttons larger than their design size.
        return (width / max(self.base_width, self.body.get_allocated_width()),
                height / max(self.base_height, self.body.get_allocated_height()))

    def crop_offset(self):
        w, h = self.source_size()
        return round(self.crop[0]*w), round(self.crop[1]*h)

    def do_draw(self, cr):
        cr.save()
        cr.rectangle(0, 0, self.get_allocated_width(), self.get_allocated_height())
        cr.clip()
        Gtk.render_background(self.get_style_context(), cr, 0, 0,
                              self.get_allocated_width(), self.get_allocated_height())
        x, y = self.crop_offset()
        cr.translate(-x, -y)
        cr.scale(*self.scale())
        self.body.draw(cr)
        cr.restore()
        return True

    def scaled_rect(self, control):
        sx, sy = self.scale()
        x, y = control.translate_coordinates(self.body, 0, 0) or (0, 0)
        ox, oy = self.crop_offset()
        return (round(x*sx)-ox, round(y*sy)-oy, max(1, round(control.get_allocated_width()*sx)),
                max(1, round(control.get_allocated_height()*sy)))

    def target(self, x, y):
        # Reserve both ends of the compact strip, split at its midline.
        # The full view keeps the centre of each side free for moving.
        width, height = self.get_allocated_width(), self.get_allocated_height()
        top = y < height / 2
        # Keep direct corner dragging as a fallback against a window edge.
        if (self.crop == (0., 0., 1., 1.)
                and (self.compact or width < 12 or min(y, height-y) <= height * .14)):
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

    def quick_controls(self):
        if self.compact:
            return self.small_play, self.pin, self.expand, self.more
        return self.reset, self.less, self.play, self.extra, self.pin, self.expand, self.more

    def needs_choices(self, button, x, y):
        # A finger on the face selects a small clock. A near miss between
        # neighboring icons should never trigger an unintended action.
        if self.scaled_rect(self.pin)[2] >= 40:
            return False
        if button is self.move_grip:
            # Pointer selects on press, before a face tap can be recognized.
            if self.dragging_grip:
                return False
            # Touch the header to reveal the grip. A face tap still offers
            # the larger controls on a small countdown.
            left, top, width, height = self.scaled_rect(self.move_grip)
            return not (left <= x < left+width and top <= y < top+height)
        if button in self.corners:
            return self not in self.manager.selected
        for control in self.quick_controls():
            if control is button or not control.get_mapped():
                continue
            left, top, width, height = self.scaled_rect(control)
            if abs(x-left-width/2) <= 9 and abs(y-top-height/2) <= 9:
                return True
        return False

    def show_choices(self):
        self.hide_handle()
        self.set_has_tooltip(False)
        popup = self.quick = Gtk.Popover.new(self)
        popup.set_transitions_enabled(False)
        popup.connect("destroy", lambda *_: self.set_has_tooltip(True))
        row = Gtk.Box(spacing=4)
        popup.add(row)
        popup.connect("closed", lambda *_: popup.destroy())
        popup.connect("destroy", lambda *_: setattr(self, "quick", None))

        def activate(_, original):
            popup.destroy()
            if original.get_sensitive() and original.get_mapped():
                original.clicked()

        for control in self.quick_controls():
            if control is self.more:
                trash = action("user-trash", "Delete", self.delete)
                trash.set_size_request(44, 44)
                row.add(trash)
            if control.get_mapped():
                button = Gtk.Button()
                button.set_size_request(44, 44)
                button.connect("clicked", activate, control)
                button.original = control
                row.add(button)
        self.update_choices()
        popup.show_all()
        popup.popup()

    def update_choices(self):
        # The countdown can reach zero while the strip is open.
        if self.quick:
            for button in self.quick.get_child().get_children():
                original = getattr(button, "original", None)
                if original is None:
                    continue
                if original.get_image():
                    name = original.get_image().get_icon_name()[0]
                    icon(button, name.removesuffix("-symbolic"), original.get_tooltip_text())
                else:
                    button.set_label(original.get_label())
                    button.set_tooltip_text(original.get_tooltip_text())
                button.set_sensitive(original.get_sensitive())

    @property
    def contact(self):
        return self.touch.sequence

    def _begin_touch(self, widget, event):
        return self.origin is None and self.begin(widget, event)

    def begin(self, widget, event):
        if self.contact is not None or (event.type != Gdk.EventType.TOUCH_BEGIN and event.button != 1):
            return False
        window = self.manager.window
        if window.board.trash.active:
            return False
        self.manager.raise_card(self)
        self.show_handle()
        self.pressed = self.move_grip if widget is self.floating_grip else self.target(event.x, event.y)
        if window.tool == "pointer" and (self.pressed is self.move_grip or self.pressed in self.corners):
            if self not in self.manager.selected:
                window.board.clear_selection()
                self.manager.select({self})
            window.board.grab_focus()
        self.touch_press = (event.x, event.y) if finger(event) else None
        self.original_width = self.width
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
        if self.contact is not None and event.type != Gdk.EventType.TOUCH_UPDATE:
            return True
        if not self.origin or (event.type != Gdk.EventType.TOUCH_UPDATE
                               and not event.state & Gdk.ModifierType.BUTTON1_MASK):
            if widget is self:
                self.highlight(self.target(event.x, event.y))
            return False
        x, y, left, top, width = self.origin
        dx, dy = event.x_root - x, event.y_root - y
        if self.pressed in self.corners:
            from_left, from_top = self.corners[self.pressed]
            if width == MIN_WIDTH:
                # The smallest clock has overlapping grips. Allow recovery in either direction.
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
        self.touch.reset()
        if self.quick:
            self.quick.destroy()
        if self.origin and self.pressed in self.corners:
            self.x, self.y = self.origin[2:4]
            self.width = self.original_width
            self.manager.window.overlay.queue_allocate()
        if self.manager.moving is self:
            self.manager.moving = None
            self.x, self.y = self.origin[2:4]
            self.manager.window.board.trash.reset()
            self.manager.window.overlay.queue_allocate()
        self.pressed = self.origin = None
        self.hide_handle()

    def release(self, widget, event):
        if self.contact is not None:
            return True
        primary = event.type == Gdk.EventType.TOUCH_END or event.button == 1
        button = self.pressed
        self.stop_hiding()
        if self.floating_grip.get_visible() and self not in self.manager.selected:
            self.hide_source = GLib.timeout_add(1800, self.hide_handle)
        if button is self.move_grip and self.origin:
            x, y, left, top, _ = self.origin
            if primary:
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
                    if self in self.manager.selected:
                        self.show_handle()
                return True
        released = self.target(event.x, event.y)
        if self.origin and self.touch_press and primary:
            dx, dy = event.x_root-self.origin[0], event.y_root-self.origin[1]
            if self.width == self.original_width and max(abs(dx), abs(dy)) <= 8:
                # Small buttons can be narrower than a fingertip. Keep a
                # centred tap when lift drifts into an empty gap, never
                # transfer it to a neighboring action or a resize corner.
                if isinstance(button, Gtk.Button) and released is self.move_grip:
                    released = button
                if ((widget is self.floating_grip or released is button)
                        and self.needs_choices(button, *self.touch_press)):
                    self.pressed = self.origin = None
                    self.show_choices()
                    return True
        self.pressed = self.origin = None
        if isinstance(button, Gtk.Button) and button.get_sensitive() and released is button:
            if self not in self.manager.selected:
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
        l, t, r, b = self.crop
        w, h = dimensions(self.compact)
        floor = math.ceil(max(MIN_WIDTH/(r-l), MIN_WIDTH*w/(h*(b-t))))
        self.width = min(timer_limit(overlay, self.compact), max(floor, width + delta))
        if from_left is None:
            from_left = from_top
        old_w, old_h = self.visible_size(width)
        new_w, new_h = self.visible_size()
        self.x = left + (old_w - new_w if from_left else 0)
        self.y = top + (old_h - new_h if from_top else 0)

    def title(self):
        return self.clock.label or ("Stopwatch" if self.clock.watch else "Timer")

    def update_title(self):
        self.name.set_text(digits(self.value) if self.compact else self.clock.label)

    def set_compact(self, compact):
        if self.compact != compact:
            # Each view remembers its own size for the life of the clock.
            previous = self.width
            self.width = self.other_width if self.other_width is not None else min(previous, 176)
            self.other_width = previous
            self.crop, self.other_crop = self.other_crop, self.crop
        self.compact = compact
        self.width = max(self.width, minimum_width(compact))
        self.base_width, self.base_height = dimensions(compact)
        self.body.set_size_request(self.base_width, self.base_height)
        mark(self.name, "small-clock", compact)
        for item in (self.face, self.controls):
            item.set_visible(not compact)
        self.small_play.set_visible(compact)
        icon(self.expand, "view-restore" if compact else "window-minimize",
             "Expand" if compact else "Compact view")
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
        self.update_choices()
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


class ClockFrame:
    """Board-side handles for live overlay clocks, outside their GTK input windows."""
    def __init__(self, manager):
        self.manager = manager
        self.drag = None

    def paint(self, cr):
        for card in self.manager.selected:
            if card.get_mapped() and card is not self.manager.moving:
                ImageCrop(card).paint_handles(cr, None)

    def hit(self, x, y, touch=False):
        radius = 15 if touch else 7
        for card in reversed(self.manager.cards):
            if card not in self.manager.selected or not card.get_mapped():
                continue
            edge = ImageCrop(card).hit(None, x, y, radius)
            if edge and edge != "body":
                return card, edge, True
            grip = handle_at(card.rect(None), x, y, radius=radius, vertical=True)
            if grip:
                return card, grip, False

    def begin(self, x, y, touch):
        hit = self.hit(x, y, touch)
        if hit is None or self.manager.moving or self.drag:
            return False
        card, edge, crop = hit
        self.drag = (card, edge, crop, card.x, card.y, card.width, card.source_size(), card.crop)
        return True

    def move(self, dx, dy):
        card, edge, crop, x, y, _, (w, h), original = self.drag
        l, t, r, b = original
        if crop:
            # Always derive the clip from the press, so reversing direction
            # restores hidden controls without accumulating rounding errors.
            if edge == "w":
                l = max(0, min(r-MIN_WIDTH/w, l+dx/w))
            elif edge == "e":
                r = min(1, max(l+MIN_WIDTH/w, r+dx/w))
            elif edge == "n":
                t = max(0, min(b-MIN_WIDTH/h, t+dy/h))
            else:
                b = min(1, max(t+MIN_WIDTH/h, b+dy/h))
            card.x = x + round((l-original[0])*w)
            card.y = y + round((t-original[1])*h)
            card.crop = (l, t, r, b)
            card.queue_draw()
        else:
            # Preserve the face aspect ratio, including on single-axis grips.
            horizontal = (-dx if "w" in edge else dx)/(r-l) if edge not in ("n", "s") else 0
            vertical = (-dy if "n" in edge else dy)*w/h/(b-t) if edge not in ("w", "e") else 0
            delta = round(max(horizontal, vertical, key=abs))
            card.resize_from(x, y, w, delta, "n" in edge, "w" in edge)
        self.manager.window.overlay.queue_allocate()

    def cancel(self):
        if self.drag:
            card, _, _, x, y, width, _, crop = self.drag
            self.drag = None
            card.x, card.y, card.width, card.crop = x, y, width, crop
            card.queue_draw()
            self.manager.window.overlay.queue_allocate()


class Timers:
    def __init__(self, window):
        self.window = window
        self.cards = []
        self.selected = set()
        self.frame = ClockFrame(self)
        self.handle_card = None
        self.moving = None
        self.settings = None
        self.source = 0
        self.current = None
        self.page_count = 0
        self.alert = None
        self.expired = None
        window.overlay.connect("get-child-position", self.position)
        self.outside = Gtk.GestureMultiPress.new(window)
        self.outside.set_button(0)
        self.outside.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.outside.connect("pressed", self.outside_settings)

    def outside_settings(self, gesture, *_):
        panel = self.settings
        if panel is None or not panel.card:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        if (target and target != panel.popup and not target.is_ancestor(panel.popup)
                and not self.window.keyboard.owns(target)):
            panel.close()
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def select(self, cards):
        changed = self.selected ^ cards
        if changed:
            self.frame.cancel()
            self.window.board.queue_draw()
        self.selected = cards
        for card in changed:
            if card not in cards:
                card.hide_handle()
            card.queue_draw()
        if cards:
            owner = self.handle_card if self.handle_card in cards else next(c for c in self.cards if c in cards)
            owner.show_handle()

    def marquee(self, box):
        # Session clocks are overlay children, never lesson or PDF objects.
        if box is None:
            if self.selected:
                self.select(set())
            return
        left, top, right, bottom = box
        hits = set()
        for card in self.cards:
            if card.parked or not card.get_mapped():
                continue
            pos = card.translate_coordinates(self.window.board, 0, 0)
            if pos:
                x, y = pos
                if (x < right and y < bottom and x+card.get_allocated_width() > left
                        and y+card.get_allocated_height() > top):
                    hits.add(card)
        self.select(self.selected | hits)

    def nudge(self, dx, dy):
        for card in self.selected:
            card.x += dx
            card.y += dy
        self.window.overlay.queue_allocate()

    def page(self):
        return self.window.pages[self.window.index] if self.window.pages else None

    def open(self, card=None):
        if self.settings:
            self.settings.close()
        if self.handle_card:
            self.handle_card.hide_handle()
        self.settings = Settings(self, card)
        if self.window.reports:
            self.window.reports.note("Clock settings")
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
            if not card or child not in (card.floating_grip, card.delete_button):
                return False
            x, y, w, h = self.window.visible_page_bounds()
            side = TOOL_SIZE
            if self.moving is card:
                # Keep the handle under the pointer when crossing the top edge.
                rect.x, rect.y = card.x + card.grip_dx, card.y + card.grip_dy
            else:
                pad = max(16, (86-card.visible_size()[1])/2) if card in self.selected else 2
                above = card.y - side - pad
                below = card.y + card.visible_size()[1] + pad
                top = above if above >= y or below+side > y+h else below
                toolbar = side * 2 + 3 if card.delete_button.get_visible() else side
                rect.x = round(max(x, min(x+w-toolbar, card.x)))
                rect.y = round(max(y, min(y+h-side, top)))
            if child is card.delete_button:
                rect.x += side + 3
            rect.width = rect.height = side
            return True
        w, h = overlay.get_allocated_width(), overlay.get_allocated_height()
        width, height = child.visible_size()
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
        # still shrink to the visible minimum or fill the viewport.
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
        overlay.add_overlay(card.delete_button)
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
        width, height = card.visible_size()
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
            if card in self.selected:
                self.select(self.selected - {card})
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
        self.frame.drag = None
        self.selected.clear()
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
        if self.selected and self.page() is not self.current:
            self.select(set())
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
            if not visible and card in self.selected:
                self.select(self.selected - {card})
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
