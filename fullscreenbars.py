"""Show the window's existing controls on hover without resizing the teaching board."""
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, GObject, Gtk


class FullscreenBars:
    def __init__(self, window, local_icon):
        self.window = window
        self.overlay = window.overlay
        self.header, self.tools, self.footer = window.header, window.tools, window.footer
        self.rail = window.page_sidebar.rail
        self.bars = (self.header, self.tools, self.footer, self.rail)
        self.touch_pinned = False
        window.board.edge_tap = self._edge_tap
        def panel_button(icon, title, action):
            control = Gtk.Button()
            control.set_image(local_icon(icon))
            control.set_always_show_image(True)
            control.set_tooltip_text(title)
            control.get_accessible().set_name(title)
            control.connect("clicked", action)
            return control
        self.reveal = panel_button("panel-open", "Show presentation controls", self.show_for_touch)
        self.collapse = panel_button("panel-close", "Hide presentation controls", self.hide_for_touch)
        self.pin = panel_button("panel-open", "Show presentation controls", self.show_for_touch)
        self.pin.set_no_show_all(True)
        self.footer.pack_start(self.pin, False, False, 0)
        self.footer.reorder_child(self.pin, 0)
        self.collapse.set_no_show_all(True)
        self.footer.pack_start(self.collapse, False, False, 0)
        self.footer.reorder_child(self.collapse, 0)
        self.reveal.set_no_show_all(True)
        self.reveal.set_halign(Gtk.Align.START)
        self.reveal.set_valign(Gtk.Align.END)
        self.overlay.add_overlay(self.reveal)
        self.footer.connect("notify::visible", self.update_reveal)
        self.frames = {}
        self.timers = {}
        self.initial_check = 0
        # DrawingArea owns a native window; enable hover there even between strokes.
        window.board.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK
                                | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.motion = Gtk.EventControllerMotion.new(self.overlay)
        self.motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for signal in ("enter", "motion"):
            self.motion.connect(signal, lambda _, x, y: self._motion(x, y))
        self.motion.connect("leave", lambda *_: self._motion(-1000, -1000))
        self.header.connect("size-allocate", self._header_size)
        self.footer.connect("size-allocate", self._footer_size)
        self.tools.connect("size-allocate", self._tools_size)

    def update_reveal(self, *_):
        visible = self.window.presenting and self.footer.get_visible()
        self.collapse.set_visible(visible and self.touch_pinned)
        self.pin.set_visible(visible and not self.touch_pinned)
        self.reveal.set_visible(self.window.presenting and not self.footer.get_visible())

    def show_for_touch(self, *_):
        self.cancel_timers()
        self.window.page_sidebar._close()
        self.touch_pinned = True
        for bar in self.bars:
            bar.show()
        self.update_reveal()

    def hide_for_touch(self, *_):
        self.cancel_timers()
        self.window.page_sidebar._close()
        self.touch_pinned = False
        for bar in self.bars:
            bar.hide()
        self.window.board.grab_focus()

    def _rail_margins(self, width, height):
        side = self.window.prefs.toolbar
        rail = self.frames[self.rail]
        rail.set_margin_top(self.frames[self.tools].get_margin_top() + (height if side == "top" else 0))
        rail.set_margin_end(width if side == "right" else 0)

    def _tools_size(self, bar, rect):
        if self.window.presenting and self.rail in self.frames:
            self._rail_margins(rect.width, rect.height)

    def _header_size(self, bar, rect):
        if self.window.presenting and self.tools in self.frames:
            self.frames[self.tools].set_margin_top(rect.height)
            self._rail_margins(self.tools.get_allocated_width(), self.tools.get_allocated_height())

    def _footer_size(self, bar, rect):
        if self.window.presenting and self.rail in self.frames:
            self.frames[self.rail].set_margin_bottom(rect.height)
            if self.window.prefs.toolbar != "top":
                self.frames[self.tools].set_margin_bottom(rect.height)

    def layout(self, fullscreen):
        self.touch_pinned = fullscreen
        self.cancel_timers()
        side = self.window.prefs.toolbar
        h, f = self.header.get_allocated_height(), self.footer.get_allocated_height()
        self.window.page_sidebar._close()
        if fullscreen:
            # GtkOverlay's edge alignment can allocate just the control width,
            # losing the padding GtkBox gave this dock in the ordinary layout.
            self.dock_request = self.tools.get_size_request()
            dock_width = self.tools.get_allocated_width()
            dock_height = self.tools.get_allocated_height()
        for bar in self.bars:
            bar.get_parent().remove(bar)
            bar.set_halign(Gtk.Align.FILL)
            bar.set_valign(Gtk.Align.FILL)
        if fullscreen:
            # Give each windowless box a GDK event window so GTK's native tooltip
            # lookup reaches its buttons instead of the drawing area underneath.
            self.frames = {bar: Gtk.EventBox() for bar in self.bars}
            self.frames[self.header].set_valign(Gtk.Align.START)
            self.frames[self.footer].set_valign(Gtk.Align.END)
            dock = self.frames[self.tools]
            dock.set_margin_top(h)
            self.frames[self.rail].set_halign(Gtk.Align.END)
            self.frames[self.rail].set_margin_bottom(f)
            self._rail_margins(dock_width, dock_height)
            if side == "top":
                self.tools.set_size_request(-1, dock_height)
                dock.set_valign(Gtk.Align.START)
            else:
                self.tools.set_size_request(dock_width, -1)
                dock.set_margin_bottom(f)
                dock.set_halign(Gtk.Align.START if side == "left" else Gtk.Align.END)
            for bar, frame in self.frames.items():
                frame.add(bar)
                self.overlay.add_overlay(frame)
                bar.bind_property("visible", frame, "visible", GObject.BindingFlags.SYNC_CREATE)
                bar.show()
            self.initial_check = GLib.idle_add(self._check_pointer)
        else:
            for frame in self.frames.values():
                frame.destroy()
            self.frames.clear()
            self.tools.set_size_request(*self.dock_request)
            self.overlay.get_parent().pack_end(self.rail, False, False, 0)
            self.window.dock_header()
            self.window.root.pack_end(self.footer, False, False, 0)
            if side == "right":
                self.window.middle.pack_end(self.tools, False, False, 0)
            else:
                self.window.middle.pack_start(self.tools, False, False, 0)
                self.window.middle.reorder_child(self.tools, 0)
            for bar in self.bars:
                bar.show()
        self.update_reveal()
        self.window.board.grab_focus()

    def _pointer_position(self):
        device = self.window.get_display().get_default_seat().get_pointer()
        if self.overlay.get_window() and device:
            _, x, y, _ = self.overlay.get_window().get_device_position_double(device)
            return x, y
        return -1000, -1000

    def _check_pointer(self):
        self.initial_check = 0
        self._motion(*self._pointer_position())
        return GLib.SOURCE_REMOVE

    def _near_bars(self, x, y, edge=8):
        width, height = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        if not 0 <= x < width or not 0 <= y < height:
            return (False,) * len(self.bars)
        # Hovering a tab should neither reveal a hidden bar over it nor
        # retract an already visible bar and move the tab out from under it.
        if self.window.park_tabs.press or self.window.park_tabs.contains(x, y):
            return tuple(bar.get_visible() for bar in self.bars)
        header = y < (self.header.get_allocated_height() if self.header.get_visible() else edge)
        footer = y >= height - (self.footer.get_allocated_height() if self.footer.get_visible() else edge)
        side = self.window.prefs.toolbar
        dock = self.frames[self.tools]
        if side == "top":
            tools = y < (dock.get_margin_top() + self.tools.get_allocated_height()
                         if self.tools.get_visible() else edge)
        else:
            depth = self.tools.get_allocated_width() if self.tools.get_visible() else edge
            tools = x < depth if side == "left" else x >= width - depth
            tools &= dock.get_margin_top() <= y < height - dock.get_margin_bottom()
        rail = self.frames[self.rail]
        depth = rail.get_margin_end() + self.rail.get_allocated_width() if self.rail.get_visible() else edge
        numbers = x >= width - depth and rail.get_margin_top() <= y < height - rail.get_margin_bottom()
        # Treat adjacent right-hand controls as one hover region.
        if side == "right":
            tools = numbers = tools or numbers
        return header, tools, footer, numbers

    def _edge_tap(self, x, y):
        if self.touch_pinned or not self.frames or self.window.board.trash.active:
            return None
        targets = [bar for bar, near in zip(self.bars, self._near_bars(x, y, edge=18))
                   if near and not bar.get_visible()]
        if not targets:
            return None

        def reveal():
            if self.touch_pinned or not self.frames:
                return
            for bar in targets:
                self._cancel_timer(bar)
                bar.show()
                self.timers[bar] = GLib.timeout_add(2200, self._hide, bar, True)

        return reveal

    def _motion(self, x, y):
        if self.touch_pinned or not self.window.presenting or not self.frames:
            return
        # A touchscreen can leave a synthetic mouse pointer parked on the edge.
        event = Gtk.get_current_event()
        device = event.get_source_device() if event else None
        if device and device.get_source() == Gdk.InputSource.TOUCHSCREEN:
            return
        for bar, near in zip(self.bars, self._near_bars(x, y)):
            if self.window.board.trash.active and bar is not self.footer:
                self._cancel_timer(bar)
                continue
            if near:
                self._cancel_timer(bar)
                bar.show()
            elif bar.get_visible() and bar not in self.timers:
                self.timers[bar] = GLib.timeout_add(600, self._hide, bar)

    def _pinned(self, bar):
        if bar is self.footer:
            return self.window.board.trash.active or self.window.get_focus() == self.window.zoom_label or self.window.actions_button.get_active()
        if self.window.board.trash.active:
            return True
        if bar is self.rail:
            # A reveal timeout can expire between touch-down and release.
            # Allow the grid button or a page number to finish its click.
            sidebar = self.window.page_sidebar
            return sidebar.opened or sidebar.blank_tap.is_active()
        if bar is self.header:
            settings = self.window.timers.settings
            # Hiding an anchor dismisses its popover mid-touch.
            return (self.window.chooser is not None or self.window.files.control.get_active()
                    or (settings is not None and settings.card is None))
        if bar is self.tools:
            return self.window.color_dialog is not None or any(
                button.get_popover().get_mapped() for button in self.tools.get_children()
                if isinstance(button, Gtk.MenuButton) and button.get_popover())
        return False

    def _hide(self, bar, touch=False):
        if self._pinned(bar):
            return GLib.SOURCE_CONTINUE
        self.timers.pop(bar, None)
        # Mapping a native child can send the overlay a synthetic leave while the
        # pointer is stationary. Verify the actual position at the hide deadline.
        if touch or not self._near_bars(*self._pointer_position())[self.bars.index(bar)]:
            bar.hide()
        return GLib.SOURCE_REMOVE

    def _cancel_timer(self, bar):
        timer = self.timers.pop(bar, 0)
        if timer:
            GLib.source_remove(timer)

    def cancel_timers(self):
        if self.initial_check:
            GLib.source_remove(self.initial_check)
            self.initial_check = 0
        for bar in list(self.timers):
            self._cancel_timer(bar)

    def toggle(self):
        if self.touch_pinned:
            self.hide_for_touch()
        else:
            self.show_for_touch()
            self.window.board.grab_focus()
