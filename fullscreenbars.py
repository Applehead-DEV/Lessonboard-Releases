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
        self.bars = (self.header, self.tools, self.footer)
        self.touch_pinned = False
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

    def update_reveal(self, *_):
        self.collapse.set_visible(self.window.presenting and self.footer.get_visible())
        self.reveal.set_visible(self.window.presenting and not self.footer.get_visible())

    def show_for_touch(self, *_):
        self.cancel_timers()
        self.touch_pinned = True
        for bar in self.bars:
            bar.show()

    def hide_for_touch(self, *_):
        self.cancel_timers()
        self.touch_pinned = False
        for bar in self.bars:
            bar.hide()
        self.window.board.grab_focus()

    def resume_auto_hide(self):
        if self.touch_pinned:
            self.touch_pinned = False
            self._motion(-1, -1)

    def _header_size(self, bar, rect):
        if self.window.presenting and self.tools in self.frames:
            self.frames[self.tools].set_margin_top(rect.height)

    def _footer_size(self, bar, rect):
        if (self.window.presenting and self.tools in self.frames
                and self.window.prefs.toolbar != "top"):
            self.frames[self.tools].set_margin_bottom(rect.height)

    def layout(self, fullscreen):
        self.touch_pinned = False
        self.cancel_timers()
        side = self.window.prefs.toolbar
        h, f = self.header.get_allocated_height(), self.footer.get_allocated_height()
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

    def _near_bars(self, x, y):
        width, height = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        edge = 8
        if not 0 <= x < width or not 0 <= y < height:
            return False, False, False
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
        return header, tools, footer

    def _motion(self, x, y):
        if self.touch_pinned or not self.window.presenting or not self.frames:
            return
        for bar, near in zip(self.bars, self._near_bars(x, y)):
            if near:
                self._cancel_timer(bar)
                bar.show()
            elif bar.get_visible() and bar not in self.timers:
                self.timers[bar] = GLib.timeout_add(600, self._hide, bar)

    def _pinned(self, bar):
        if bar is self.footer:
            return self.window.board.trash.active or self.window.get_focus() == self.window.zoom_label or self.window.actions_button.get_active()
        if bar is self.header:
            return self.window.chooser is not None
        if bar is self.tools:
            return self.window.color_dialog is not None or any(
                button.get_popover().get_mapped() for button in self.tools.get_children()
                if isinstance(button, Gtk.MenuButton) and button.get_popover())
        return False

    def _hide(self, bar):
        if self._pinned(bar):
            return GLib.SOURCE_CONTINUE
        self.timers.pop(bar, None)
        # Mapping a native child can send the overlay a synthetic leave while the
        # pointer is stationary. Verify the actual position at the hide deadline.
        if not self._near_bars(*self._pointer_position())[self.bars.index(bar)]:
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
        self.touch_pinned = False
        self.cancel_timers()
        visible = not all(bar.get_visible() for bar in self.bars)
        for bar in self.bars:
            bar.set_visible(visible or self._pinned(bar))
        if visible:
            self._check_pointer()
        self.window.board.grab_focus()
