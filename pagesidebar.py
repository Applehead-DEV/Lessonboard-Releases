"""A page navigator with a viewport-sized set of native preview rows."""
import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from documents import BlankDocument


_CSS = b"""
.lesson .page-numbers { background-color: #fafcf8; border-left: 1px solid #ccd5cc; }
.lesson.dark .page-numbers { background-color: #202732; border-color: #354153; }
.lesson .page-numbers button { min-width: 0; min-height: 0; padding: 0; }
.lesson .page-numbers button.current { background-color: #daeadc; border-left: 3px solid #19764e; }
.lesson.dark .page-numbers button.current { background-color: #35465e; border-left: 3px solid #49d6bd; }
.lesson .page-numbers button.current label { font-weight: bold; }
.lesson .page-previews { background-color: #f7faf5; border-left: 1px solid #bfcdbf; }
.lesson .page-preview { border: 1px solid transparent; border-radius: 2px; }
.lesson .page-preview.current { background-color: #e0ece0; border-color: #7d9c85; }
.lesson .page-preview button { padding: 1px 2px; min-height: 0; min-width: 0; }
.lesson .page-preview button.preview-face { padding: 1px 3px; border: 0; }
.lesson.dark .page-previews { background-color: #202732; border-color: #465469; }
.lesson.dark .page-preview.current { background-color: #304155; border-color: #7695ba; }
"""


class _TouchScroll:
    """Own finger contacts on the virtual list. Leave other input to GTK."""

    def __init__(self, scroll):
        # GtkScrolledWindow can replay a press into a native child after that
        # row has scrolled away. Don't let it capture and replay list presses.
        scroll.set_kinetic_scrolling(False)
        self.scroll = scroll
        self.adj = scroll.get_vadjustment()
        self.target = None
        self.retired = None
        self.tick = 0
        self.drag = Gtk.GestureDrag.new(scroll)
        self.drag.set_touch_only(True)
        self.drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.drag.connect("drag-begin", self._begin)
        self.drag.connect("drag-update", self._move)
        self.drag.connect("drag-end", self._end)
        self.drag.connect("cancel", self._cancel)
        scroll.connect("unmap", self._cancel)
        scroll.connect("scroll-event", self.stop)

    def retire(self, widget):
        # Keep the original event window mapped through release or cancel,
        # even on a slow drag. Only one contact can own the list.
        if self.target and (widget == self.target or self.target.is_ancestor(widget)):
            self.retired = widget
        else:
            widget.destroy()

    def stop(self, *_):
        if self.tick:
            self.scroll.remove_tick_callback(self.tick)
            self.tick = 0
        return False

    def _cancel(self, *_):
        self.stop()
        self.target = None
        if self.retired:
            # Never tear down the event window during event dispatch.
            GLib.idle_add(self.retired.destroy)
            self.retired = None

    def _begin(self, drag, x, y):
        event = drag.get_last_event(drag.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        if not target or target.get_ancestor(Gtk.Scrollbar):
            return
        self.moved = bool(self.tick)
        self._cancel()
        self.target = target
        self.start = event.x_root, event.y_root
        self.last_y = event.y_root
        self.last_time = event.time
        self.velocity = 0
        drag.set_state(Gtk.EventSequenceState.CLAIMED)

    def _move(self, drag, *_):
        if not self.target:
            return
        event = drag.get_last_event(drag.get_current_sequence())
        if not event:
            return
        if not self.moved:
            if not self.scroll.drag_check_threshold(*self.start, event.x_root, event.y_root):
                return
            self.moved = True
        dy = self.last_y - event.y_root
        elapsed = event.time - self.last_time
        if dy:
            top = self.adj.get_value()
            self.adj.set_value(top + dy)
            self.velocity = (self.adj.get_value() - top) / max(8, elapsed)
            self.last_y, self.last_time = event.y_root, event.time

    def _end(self, drag, *_):
        event = drag.get_last_event(drag.get_current_sequence())
        target = self.target
        if not target or not event or event.type not in (Gdk.EventType.TOUCH_END, Gdk.EventType.BUTTON_RELEASE):
            self._cancel()
            return
        self._move(drag)
        tap = not self.moved and not self.retired
        self._cancel()
        if tap:
            button = target.get_ancestor(Gtk.Button)
            if button:
                # Choosing a page can destroy the event target. Finish
                # dispatching the release before running the action.
                GLib.idle_add(self._activate, button, priority=GLib.PRIORITY_HIGH_IDLE)
        elif self.moved and event.time - self.last_time < 80 and abs(self.velocity) > .2:
            # Short ease-out capped at half a viewport. Retouch stops it.
            limit = self.adj.get_page_size() / 2
            self.distance = max(-limit, min(limit, 100 * self.velocity))
            self.origin = self.adj.get_value()
            self.released = GLib.get_monotonic_time()
            self.tick = self.scroll.add_tick_callback(self._coast)

    @staticmethod
    def _activate(button):
        if button.get_mapped() and button.is_sensitive():
            button.clicked()
        return GLib.SOURCE_REMOVE

    def _coast(self, widget, clock):
        progress = min(1, max(0, (clock.get_frame_time() - self.released) / 200000))
        position = self.origin + self.distance * progress * (2 - progress)
        self.adj.set_value(position)
        if progress >= 1 or abs(position - self.adj.get_value()) > 1:
            self.tick = 0
            return False
        return True


class _PreviewRow(Gtk.Box):
    def __init__(self, sidebar, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar, self.page = sidebar, page
        self.surface = None
        self.requested = False
        self.index = self.selected = None
        self.y = None
        self.actions = None
        self.get_style_context().add_class("page-preview")

        self.face = sidebar._button()
        self.face.get_style_context().add_class("preview-face")
        self.face.connect("clicked", lambda *_: sidebar._choose(page))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.image = Gtk.DrawingArea()
        self.image.connect("draw", self._draw)
        body.pack_start(self.image, True, True, 0)
        self.label = Gtk.Label()
        body.pack_end(self.label, False, False, 0)
        self.face.add(body)
        self.pack_start(self.face, True, True, 0)
        self.show_all()

    def _draw(self, area, cr):
        available_w = max(1, area.get_allocated_width() - 6)
        available_h = max(1, area.get_allocated_height() - 4)
        surface = self.surface
        if surface is None and isinstance(self.page.document, BlankDocument):
            w, h = self.page.document.width, self.page.document.height
        elif surface is None:
            w, h = 4, 3
        else:
            w, h = surface.get_width(), surface.get_height()
        scale = min(available_w / w, available_h / h)
        x = (area.get_allocated_width() - w * scale) / 2
        y = (area.get_allocated_height() - h * scale) / 2
        cr.save()
        cr.rectangle(x, y, w * scale, h * scale)
        cr.clip()
        if surface is not None:
            cr.translate(x, y)
            cr.scale(scale, scale)
            cr.set_source_surface(surface)
            cr.get_source().set_extend(cairo.EXTEND_PAD)
        elif isinstance(self.page.document, BlankDocument):
            cr.set_source_rgb(*self.page.document.rgb)
        else:
            cr.set_source_rgba(.5, .55, .53, .14)
        cr.paint()
        cr.restore()
        cr.rectangle(x + .5, y + .5, max(0, w * scale - 1), max(0, h * scale - 1))
        cr.set_source_rgba(.45, .50, .48, .78)
        cr.set_line_width(1)
        cr.stroke()
        return False

    def _action(self, column, row, icon, title, callback):
        button = self.sidebar._button()
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
        button.set_tooltip_text(title)
        button.get_accessible().set_name(title)
        button.connect("clicked", lambda *_: callback(self.page))
        self.actions.attach(button, column, row, 1, 1)
        return button

    def refresh_shortcuts(self):
        host = self.sidebar.window
        self.blank.set_tooltip_text(host.shortcut_hint("new_page", "Add blank page"))
        self.duplicate.set_tooltip_text(host.shortcut_hint("duplicate_page", "Duplicate page"))

    def _make_actions(self):
        host = self.sidebar.window
        gap = self.sidebar.ACTION_GAP
        self.actions = Gtk.Grid(row_homogeneous=True, column_homogeneous=True,
                                row_spacing=gap, column_spacing=gap)
        self.up = self._action(0, 0, "go-up-symbolic", "Move page up", lambda p: host.reorder_preview_page(p, -1))
        self.down = self._action(1, 0, "go-down-symbolic", "Move page down", lambda p: host.reorder_preview_page(p, 1))
        self.blank = self._action(0, 1, "list-add-symbolic", "Add blank page", host.insert_preview_blank)
        self.duplicate = self._action(1, 1, "edit-copy-symbolic", "Duplicate page", host.duplicate_preview_page)
        self.refresh_shortcuts()
        # Reserve a complete empty target between Duplicate and Remove, even on PDF pages.
        self.actions.attach(Gtk.Box(), 2, 1, 1, 1)
        self.remove_button = self._action(3, 1, "user-trash-symbolic", "Remove page", host.remove_preview_page)
        self.remove_button.set_tooltip_text("Remove page (Delete)")
        if isinstance(self.page.document, BlankDocument):
            self.orientation = self._action(2, 0, "object-rotate-right-symbolic", "Switch page orientation",
                                            host.toggle_preview_orientation)
            self.orientation.set_always_show_image(True)
            self._orientation_hint()
            chip = self._action(3, 0, "applications-graphics-symbolic", "Change page background", host.choose_preview_background)
            self.swatch = Gtk.DrawingArea()
            self.swatch.set_size_request(15, 15)
            self.swatch.connect("draw", self._draw_swatch)
            chip.set_image(self.swatch)
            chip.set_always_show_image(True)
        self.actions.set_size_request(-1, self.sidebar.ACTION_HEIGHT)
        self.pack_end(self.actions, False, False, 0)
        self.actions.show_all()

    def _orientation_hint(self):
        doc = self.page.document
        title = "Switch to portrait document" if doc.width > doc.height else "Switch to widescreen"
        self.orientation.set_tooltip_text(title)
        self.orientation.get_accessible().set_name(title)

    def _draw_swatch(self, area, cr):
        size = min(14, area.get_allocated_width(), area.get_allocated_height())
        x, y = (area.get_allocated_width() - size) / 2, (area.get_allocated_height() - size) / 2
        cr.rectangle(x + .5, y + .5, size - 1, size - 1)
        cr.set_source_rgb(*self.page.document.rgb)
        cr.fill_preserve()
        cr.set_source_rgb(.48, .51, .5)
        cr.set_line_width(1)
        cr.stroke()
        return False

    def update(self, index, selected, count, busy):
        if self.index != index:
            title = f"Page {index + 1}"
            self.label.set_text(title)
            self.face.get_accessible().set_name(title)
            self.face.set_tooltip_text(f"{title} · {self.page.document.name}")
            self.index = index
        if selected != self.selected:
            if selected:
                self.get_style_context().add_class("current")
                self._make_actions()
            else:
                self.get_style_context().remove_class("current")
                if self.actions:
                    self.sidebar.touch.retire(self.actions)
                    self.actions = None
            self.selected = selected
        if selected:
            self.up.set_sensitive(index > 0)
            self.down.set_sensitive(index < count - 1)
        self.set_sensitive(not busy)

    def refresh(self):
        self.image.queue_draw()
        if self.actions and isinstance(self.page.document, BlankDocument):
            self.swatch.queue_draw()
            self._orientation_hint()


class PageSidebar:
    BASE_HEIGHT = 98
    ACTION_GAP = 4
    ACTION_SIZE = 40
    ACTION_HEIGHT = 2 * ACTION_SIZE + ACTION_GAP
    PANEL_WIDTH = 4 * ACTION_SIZE + 3 * ACTION_GAP + 12  # Borders and row insets.

    def __init__(self, window):
        self.window, self.overlay = window, window.overlay
        self.pinned = False
        self.opened = False
        self.rows = {}
        self.timer = self.pending_update = self.pointer_check = 0
        self._last_current = None
        self._last_index = -1
        self._scroll_to_current = False
        self._focus_target = None
        self._viewport_size = None

        self._hover_opened = False
        self._blank_start = None
        self._finger = False
        self._build_rail()
        self.frame = Gtk.EventBox()
        self.frame.set_size_request(self.PANEL_WIDTH, -1)
        self.frame.set_no_show_all(True)
        self.frame.set_halign(Gtk.Align.END)
        self.frame.set_valign(Gtk.Align.FILL)
        self.frame.get_style_context().add_class("page-previews")
        self.frame.get_accessible().set_name("Page previews")
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_overlay_scrolling(True)
        self.layout = Gtk.Layout()
        self.layout.set_app_paintable(True)
        self.scroll.add(self.layout)
        self.touch = _TouchScroll(self.scroll)
        for touch in (self.touch, self.number_touch):
            touch.drag.connect("drag-begin", self._finger_down)
        self.frame.add(self.scroll)
        self.overlay.add_overlay(self.frame)
        self.scroll.show_all()
        self.adjustment = self.scroll.get_vadjustment()
        self._scroll_noted = 0
        self.adjustment.connect("value-changed", self._scrolled)
        self.adjustment.connect("changed", lambda *_: self._schedule())
        self.scroll.connect("size-allocate", self._scroll_size)
        self.overlay.connect("size-allocate", lambda *_: self._margins())
        self.overlay.connect("destroy", self._destroy)
        events = (Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK |
                  Gdk.EventMask.LEAVE_NOTIFY_MASK)
        for widget in (window, window.tools, window.board, self.frame):
            widget.add_events(events)
        self.motion = Gtk.EventControllerMotion.new(window)
        self.motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for event in ("enter", "motion"):
            self.motion.connect(event, lambda _, x, y: self._motion(x, y))
        self.motion.connect("leave", self._leave)
        self.css = Gtk.CssProvider()
        self.css.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    NUMBER_HEIGHT = 40

    def _button(self, **kwargs):
        button = Gtk.Button(**kwargs)
        button.connect("query-tooltip", self._hint)
        return button

    def _finger_down(self, *_):
        self._finger = True

    def _hint(self, button, x, y, keyboard, tooltip):
        # A swipe leaves a synthetic pointer over the row. GTK can then map
        # a separate tooltip window that swallows the entire next contact.
        if self._finger and not keyboard:
            button.stop_emission_by_name("query-tooltip")
        return False

    def _build_rail(self):
        self.rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.rail.get_style_context().add_class("page-numbers")
        self.rail.set_no_show_all(True)
        self.rail.get_accessible().set_name("Page numbers")
        self.overlay.get_parent().pack_end(self.rail, False, False, 0)
        self.preview_button = Gtk.Button.new_from_icon_name("view-grid-symbolic", Gtk.IconSize.BUTTON)
        self.preview_button.connect("query-tooltip", self._hint)
        self.preview_button.set_tooltip_text("Page previews")
        self.preview_button.get_accessible().set_name("Page previews")
        self.preview_button.set_size_request(40, self.NUMBER_HEIGHT)
        self.preview_button.connect("clicked", self._preview_click)
        self.rail.add(self.preview_button)
        self.preview_button.show_all()
        self.number_scroll = Gtk.ScrolledWindow()
        self.number_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.number_scroll.set_overlay_scrolling(True)
        self.number_layout = Gtk.Layout()
        self.number_layout.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK)
        # The scroller can consume touch events before the layout gets a click.
        self.blank_tap = Gtk.GestureMultiPress.new(self.rail)
        self.blank_tap.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.blank_tap.connect("pressed", self._blank_press)
        self.blank_tap.connect("released", self._blank_release)
        self.blank_tap.connect("cancel", self._blank_cancel)
        self.number_scroll.add(self.number_layout)
        self.number_touch = _TouchScroll(self.number_scroll)
        self.rail.pack_start(self.number_scroll, True, True, 0)
        self.number_scroll.show_all()
        self.numbers = {}
        self._number_state = None
        self._number_update = self._hover = 0
        self._follow_number = True
        self.number_adjustment = self.number_scroll.get_vadjustment()
        self.number_adjustment.connect("value-changed", self._schedule_numbers)
        self.number_adjustment.connect("changed", self._schedule_numbers)
        self.number_scroll.connect("size-allocate", self._schedule_numbers)
        self.rail.connect("map", self._schedule_numbers)
        self.rail.connect("unmap", lambda *_: self._cancel_hover())

    def _schedule_numbers(self, *_):
        if not self._number_update and self.rail.get_mapped():
            self._number_update = GLib.idle_add(self._refresh_numbers, priority=Gtk.PRIORITY_RESIZE + 1)

    def _refresh_numbers(self):
        # Keep a viewport of native, focusable targets even for long PDFs.
        self._number_update = 0
        count, current = len(self.window.pages), self.window.index
        if not count or not self.rail.get_mapped():
            return False
        width = self.number_scroll.get_allocated_width()
        height = self.number_scroll.get_allocated_height()
        step = self.NUMBER_HEIGHT
        total = count * step
        if min(width, height) <= 1:
            return False
        if self.number_layout.get_size() != (width, total):
            self.number_layout.set_size(width, total)
        adj = self.number_adjustment
        if self._follow_number and (adj.get_upper() >= total or total <= height):
            adj.clamp_page(current*step, (current+1)*step)
            self._follow_number = False
        first = max(0, int(adj.get_value()/step)-1)
        visible = range(first, min(count, int((adj.get_value()+height)/step)+2))
        for i in self.numbers.keys() - set(visible):
            self.number_touch.retire(self.numbers.pop(i))
        for i in visible:
            if i not in self.numbers:
                button = self.numbers[i] = self._button(label=str(i+1))
                button.set_tooltip_text(f"Page {i+1}")
                button.connect("clicked", self._jump, i)
                self.number_layout.put(button, 0, i*step)
                button.show_all()
            button = self.numbers[i]
            if button.get_size_request() != (width,step):
                button.set_size_request(width,step)
            context = button.get_style_context()
            (context.add_class if i == current else context.remove_class)("current")
            button.get_accessible().set_name(f"Page {i+1}" + (", current" if i == current else ""))
            button.set_sensitive(not self.window.importing)
        return False

    def _jump(self, button, index):
        if index < len(self.window.pages):
            self._choose(self.window.pages[index])

    def _choose(self, page):
        if self.window.reports:
            self.window.reports.note("Page selected")
        self.dismiss_preview()
        self.window.select_preview_page(page)

    def dismiss_preview(self):
        self._cancel_hover()
        if self.opened and not self.pinned:
            clicked = not self._hover_opened
            self._close()
            return clicked
        return False

    def _over_blank(self, x, y):
        scroll = self.number_scroll
        point = self.rail.translate_coordinates(scroll, int(x), int(y))
        return bool(point and 0 <= point[0] < scroll.get_allocated_width()
                    and len(self.window.pages)*self.NUMBER_HEIGHT <= point[1] < scroll.get_allocated_height())

    def _blank_press(self, gesture, count, x, y):
        if gesture.get_current_sequence() is not None:
            self._finger_down()
        self._blank_start = (x, y) if self._over_blank(x, y) else None

    def _blank_cancel(self, *_):
        self._blank_start = None

    def _blank_release(self, gesture, count, x, y):
        # Consume the press once, even if a touch release is replayed.
        start, self._blank_start = self._blank_start, None
        if (start and self._over_blank(x, y)
                and not self.rail.drag_check_threshold(*start, x, y)):
            self._preview_click()

    def _preview_click(self, *_):
        self._cancel_hover()
        if self.pinned:
            self.toggle()
        elif self.opened and not self._hover_opened:
            self._close()
        else:
            self._hover_opened = False
            self._cancel_hide()
            if not self.opened:
                self._open()

    def _cancel_hover(self):
        if self._hover:
            GLib.source_remove(self._hover)
            self._hover = 0

    def _cancel_hide(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def _peek(self):
        self._hover = 0
        point = self._pointer()
        if point and self._over_grid(*point) and not self.opened:
            self._open()
            self._hover_opened = True
        return False

    def _over_grid(self, x, y):
        if x is None or not self.preview_button.get_mapped():
            return False
        button = self.preview_button
        point = self.window.translate_coordinates(button, round(x), round(y))
        return bool(point and 0 <= point[0] < button.get_allocated_width()
                    and 0 <= point[1] < button.get_allocated_height())

    def _scrolled(self, *_):
        self._schedule()
        if not self.window.reports or self._scroll_to_current or not self.opened:
            return
        now = GLib.get_monotonic_time()
        if now - self._scroll_noted < 1000000:
            return
        self._scroll_noted = now
        event = Gtk.get_current_event()
        device = event.get_source_device() if event else None
        if device and device.get_source() == Gdk.InputSource.TOUCHSCREEN:
            action = "Preview swipe"
        elif event and event.type == Gdk.EventType.SCROLL:
            action = "Preview wheel"
        else:
            action = "Preview scroll"
        self.window.reports.note(action)

    def _scroll_size(self, widget, allocation):
        size = allocation.width, allocation.height
        if size != self._viewport_size:
            self._viewport_size = size
            self._schedule()

    def _margins(self):
        host = self.window
        full = host.presenting
        side = host.prefs.toolbar
        top = host.header.get_allocated_height() if full else 0
        if full and side == "top":
            top += host.tools.get_allocated_height()
        bottom = host.footer.get_allocated_height() if full else 0
        end = host.tools.get_allocated_width() if full and side == "right" else 0
        if full and self.rail.get_visible():
            end += self.rail.get_allocated_width()
        self.frame.set_margin_top(max(0, top))
        self.frame.set_margin_bottom(max(0, bottom))
        self.frame.set_margin_end(max(0, end))

    def _near(self, x, y):
        if x is None or not self.window.pages or not self.window.get_mapped():
            return False
        for target in (self.frame,self.rail):
            if target.get_mapped():
                point = self.window.translate_coordinates(target, round(x), round(y))
                if point and 0 <= point[0] < target.get_allocated_width() and 0 <= point[1] < target.get_allocated_height():
                    return True
        return False

    def _motion(self, x, y):
        if self._finger:
            event = Gtk.get_current_event()
            if event and event.type == Gdk.EventType.MOTION_NOTIFY and not event.get_pointer_emulated():
                device = event.get_source_device()
                if device and device.get_source() != Gdk.InputSource.TOUCHSCREEN:
                    self._finger = False
        if self.pinned:
            return
        # A number is always a direct jump. Only dwell over the grid to peek.
        if not self.opened:
            event = Gtk.get_current_event()
            device = event.get_source_device() if event else None
            if (self._over_grid(x,y) and device and device.get_source() == Gdk.InputSource.MOUSE
                    and not self.window.board.trash.active):
                if not self._hover:
                    self._hover = GLib.timeout_add(300, self._peek)
            else:
                self._cancel_hover()
            return
        # Only a mouse peek belongs to the pointer. A tap/click stays open
        # until another activation, a page choice or a tap on the board.
        # Mapping the previews can synthesize a leave on touch displays.
        if not self._hover_opened:
            return
        if self._near(x, y):
            self._cancel_hide()
        elif not self.timer:
            self.timer = GLib.timeout_add(450, self._hide_if_away)

    def _leave(self, *_):
        self._motion(None, None)
        if self._hover_opened and not self.pointer_check:
            self.pointer_check = GLib.idle_add(self._check_pointer)

    def _check_pointer(self):
        self.pointer_check = 0
        # An idle check has no input device. Only use it for delayed hiding.
        point = self._pointer()
        if point and self.opened and self._hover_opened:
            self._motion(*point)
        return GLib.SOURCE_REMOVE

    def _pointer(self):
        device = self.window.get_display().get_default_seat().get_pointer()
        surface = self.window.get_window()
        if device and surface:
            child, _, _ = device.get_window_at_position_double()
            if child and child.get_toplevel() == surface:
                _, x, y, _ = surface.get_device_position_double(device)
                return x, y
        return None

    def _hide_if_away(self):
        self.timer = 0
        if self.pinned or not self._hover_opened:
            return GLib.SOURCE_REMOVE
        point = self._pointer()
        if point and self._near(*point):
            return GLib.SOURCE_REMOVE
        self._close()
        return GLib.SOURCE_REMOVE

    def contains_pointer(self):
        """Exclude the edge trigger and the delayed hide after leaving the panel."""
        if not self.opened or not self.frame.get_mapped():
            return False
        point = self._pointer()
        origin = self.frame.translate_coordinates(self.window, 0, 0)
        if point is None or origin is None:
            return False
        x, y = point[0] - origin[0], point[1] - origin[1]
        return 0 <= x < self.frame.get_allocated_width() and 0 <= y < self.frame.get_allocated_height()

    def toggle(self):
        self.window.remember_option("pin_previews", not self.pinned)
        if self.pinned:
            self._close()
        elif self.window.pages:
            self.pinned = True
            self._cancel_hide()
            self._open()

    def _open(self):
        if self.window.reports:
            self.window.reports.note("Previews opened")
        self._scroll_noted = 0
        self.opened = True
        self._margins()
        self._scroll_to_current = True
        self.frame.show()
        self.sync()

    def _close(self):
        if self.window.reports and self.opened:
            self.window.reports.note("Previews closed")
        self._cancel_hover()
        self._hover_opened = False
        self.pinned = False
        self.opened = False
        self._cancel_hide()
        focus = self.window.get_focus()
        restore_focus = focus and (focus == self.frame or focus.is_ancestor(self.frame))
        self.frame.hide()
        for row in self.rows.values():
            self.touch.retire(row)
        self.rows.clear()
        self._visibility_changed()
        self._focus_target = self._last_current = None
        self._last_index = -1
        if restore_focus:
            self.window.board.grab_focus()

    def sync(self):
        w = self.window
        state = len(w.pages), w.index, w.importing
        if not w.presenting or not w.pages:
            self.rail.set_visible(bool(w.pages))
        if not w.pages and self.numbers:
            for button in self.numbers.values():
                self.number_touch.retire(button)
            self.numbers.clear()
        if state != self._number_state:
            self.number_touch.stop()
            self._number_state = state
            self._follow_number = True
            self.rail.set_size_request(max(41, 12*len(str(state[0]))+7), -1)
            self._schedule_numbers()
        if not w.presenting and w.pages and w.prefs.pin_previews and not self.pinned:
            self.pinned = True
            self._open()
            return
        if not self.opened:
            return
        if not self.window.pages:
            self._close()
            return
        current = self.window.pages[self.window.index]
        if current is not self._last_current or self.window.index != self._last_index:
            self._scroll_to_current = True
        self._last_current = current
        self._last_index = self.window.index
        self._schedule()

    def _schedule(self):
        if self.opened and not self.pending_update:
            # Populate visible touch targets after layout, ahead of the next
            # board repaint. Normal idle work can starve on busy 4K displays.
            self.pending_update = GLib.idle_add(self._update, priority=Gtk.PRIORITY_RESIZE + 1)

    def _row_y(self, i):
        return i * self.BASE_HEIGHT + (self.ACTION_HEIGHT if i > self.window.index else 0)

    def _index_at(self, y):
        current = self.window.index
        if y >= current * self.BASE_HEIGHT:
            y = max(current * self.BASE_HEIGHT, y - self.ACTION_HEIGHT)
        return int(y // self.BASE_HEIGHT)

    def visible_pages(self):
        if not self.opened:
            return ()
        top = self.adjustment.get_value()
        height = self.scroll.get_allocated_height()
        start = max(0, self._index_at(top))
        end = min(len(self.window.pages), self._index_at(top + max(1, height) - 1) + 1)
        return tuple(self.window.pages[start:end])

    def _visibility_changed(self):
        thumbnails = getattr(self.window, "thumbnails", None)
        if thumbnails:
            thumbnails.visibility_changed()

    def _update(self):
        self.pending_update = 0
        if not self.opened or not self.window.pages:
            return GLib.SOURCE_REMOVE
        pages, index = self.window.pages, self.window.index
        width = max(1, self.scroll.get_allocated_width() - 2)
        height = self.scroll.get_allocated_height()
        if width <= 1 or height <= 1:
            return GLib.SOURCE_REMOVE
        total = len(pages) * self.BASE_HEIGHT + self.ACTION_HEIGHT
        if self.layout.get_size() != (width, total):
            self.layout.set_size(width, total)
        if self._scroll_to_current:
            self.touch.stop()
            y = self._row_y(index)
            bottom = y + self.BASE_HEIGHT + self.ACTION_HEIGHT
            top = self.adjustment.get_value()
            # Gtk.Layout updates its adjustment upper bound on the next allocation.
            if self.adjustment.get_upper() >= total or total <= height:
                self.adjustment.set_value(max(0, min(top, y)) if y < top else max(top, bottom - height))
                self._scroll_to_current = False
            elif y >= height:
                self.layout.queue_resize()
                return GLib.SOURCE_REMOVE
        start = self._index_at(self.adjustment.get_value())
        visible = self.visible_pages()
        wanted = set(visible)
        if self.rows.keys() != wanted:
            self._visibility_changed()
        for page in self.rows.keys() - wanted:
            self.touch.retire(self.rows.pop(page))
        for i, page in enumerate(visible, start):
            if page not in self.rows:
                row = self.rows[page] = _PreviewRow(self, page)
                row.y = self._row_y(i)
                self.layout.put(row, 1, row.y)
            row = self.rows[page]
            row.update(i, i == index, len(pages), self.window.importing)
            y = self._row_y(i)
            if row.y != y:
                row.y = y
                self.layout.move(row, 1, y)
            row_height = self.BASE_HEIGHT + (self.ACTION_HEIGHT if i == index else 0)
            if row.get_size_request() != (width-2, row_height-3):
                row.set_size_request(width-2, row_height-3)
            if not row.requested:
                row.requested = True
                surface = self.window.request_thumbnail(page)
                if surface is not None:
                    self.thumbnail_ready(page, surface)
        if self._focus_target is pages[index] and pages[index] in self.rows:
            self.rows[pages[index]].face.grab_focus()
            self._focus_target = None
        return GLib.SOURCE_REMOVE

    def navigate_offset(self, step):
        if not self.opened or not self.window.pages or self.window.importing:
            return False
        current = self.window.target
        dest = min(len(self.window.pages) - 1, max(0, current + step))
        self._focus_target = self.window.pages[dest]
        self._scroll_to_current = True
        if dest != current:
            self.window.select_preview_page(self.window.pages[dest])
        self._schedule()
        return True

    def thumbnail_ready(self, page, surface):
        row = self.rows.get(page)
        if row:
            row.surface = surface
            row.refresh()

    def invalidate_thumbnail(self, page):
        row = self.rows.get(page)
        if row:
            row.surface = None
            row.requested = False
            row.refresh()
            self._schedule()

    def _destroy(self, *_):
        self.opened = False
        for source in (self.timer, self.pending_update, self.pointer_check, self._hover, self._number_update):
            if source:
                GLib.source_remove(source)
        self.timer = self.pending_update = self.pointer_check = 0
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.css)
