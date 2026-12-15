"""GTK's full color editor with RGB entry and a desktop screen picker."""
import os
import shutil
import sys

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk


def icon_button(icon, name):
    button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    button.set_tooltip_text(name)
    button.get_accessible().set_name(name)
    return button


def draw_swatch(widget, cr, color):
    width, height = widget.get_allocated_width(), widget.get_allocated_height()
    side = min(width, height) - 1
    left, top = (width-side)/2, (height-side)/2
    cr.rectangle(left, top, side, side)
    if color.alpha < 1:
        cr.save()
        cr.clip_preserve()
        cr.set_source_rgb(.95, .95, .95)
        cr.paint()
        cr.new_path()
        for row in range(4):
            for col in range(row % 2, 4, 2):
                cr.rectangle(left + col*side/4, top + row*side/4, side/4, side/4)
        cr.set_source_rgb(.62, .62, .62)
        cr.fill()
        cr.restore()
        cr.rectangle(left, top, side, side)
    Gdk.cairo_set_source_rgba(cr, color)
    cr.fill_preserve()
    cr.set_source_rgba(0.52, 0.55, 0.60, 0.8)
    cr.set_line_width(1)
    cr.stroke()


def swatch_chip(read, *, outline=False):
    """A live, fixed-size sample on every object toolbar."""
    chip = Gtk.DrawingArea(width_request=18, height_request=18,
                           halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)

    def draw(widget, cr):
        color = read()
        if color is None:
            return
        cr.save()
        if outline:
            cr.rectangle(0, 0, 18, 18)
            cr.rectangle(5, 5, 8, 8)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.clip()
        draw_swatch(widget, cr, color)
        cr.restore()
        if outline:
            cr.rectangle(4.5, 4.5, 9, 9)
            cr.set_source_rgb(.52, .55, .60)
            cr.set_line_width(1)
            cr.stroke()

    chip.connect("draw", draw)
    return chip


def color_hex(color):
    channels = [color.red, color.green, color.blue]
    if color.alpha < 1:
        channels.append(color.alpha)
    return "#" + "".join(f"{round(value * 255):02x}" for value in channels)


def rgba(value):
    color = Gdk.RGBA()
    color.parse(value[:7])
    if len(value) == 9:
        color.alpha = int(value[7:], 16) / 255
    return color


def fixed_color_buttons(select, palette=()):
    buttons = {}
    swatches = [("Black", "#000000"), ("White", "#ffffff")]
    swatches.extend((f"Pen color {i}", value) for i, value in enumerate(palette, 1))
    for name, value in swatches:
        color = rgba(value)
        button = Gtk.Button()
        button.set_tooltip_text(name)
        button.get_accessible().set_name(name)
        chip = Gtk.DrawingArea()
        chip.set_size_request(14, 14)
        chip.connect("draw", draw_swatch, color)
        button.set_image(chip)
        button.set_always_show_image(True)
        button.connect("clicked", lambda _, value=color: select(value))
        buttons[name] = button
    return buttons


def configure_editor(chooser):
    """Label GTK's embedded color controls and find its optional screen picker."""
    hints = {"picker_button": "Pick from screen", "sv_plane": "Saturation and brightness",
             "a_slider": "Opacity", "h_slider": "Hue", "entry": "Color code", "swatch": "Preview"}
    pending = [chooser]
    picker = None
    while pending:
        widget = pending.pop()
        name = Gtk.Buildable.get_name(widget)
        if name in hints:
            widget.set_tooltip_text(hints[name])
        if name == "picker_button" and isinstance(widget, Gtk.Button) and widget.get_visible():
            picker = widget
        if isinstance(widget, Gtk.Container):
            pending.extend(widget.get_children())
    return picker


def screen_pixel(event):
    """Read only the pixel selected by the user, in the display's coordinate system."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
        user.GetDC.restype = wintypes.HDC
        user.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
        gdi.GetPixel.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
        gdi.GetPixel.restype = wintypes.COLORREF
        point = wintypes.POINT()
        # GTK's logical coordinates can differ from physical pixels on mixed-DPI monitors.
        if not user.GetPhysicalCursorPos(ctypes.byref(point)):
            return None
        dc = user.GetDC(None)
        if not dc:
            return None
        try:
            pixel = gdi.GetPixel(dc, point.x, point.y)
        finally:
            user.ReleaseDC(None, dc)
        if pixel == 0xffffffff:
            return None
        rgb = (pixel & 255, (pixel >> 8) & 255, (pixel >> 16) & 255)
    else:
        root = event.get_screen().get_root_window()
        sample = Gdk.pixbuf_get_from_window(root, int(event.x_root), int(event.y_root), 1, 1)
        if sample is None:
            return None
        rgb = sample.get_pixels()[:3]
    return Gdk.RGBA(*(v / 255 for v in rgb), 1)


class RGBDialog(Gtk.Dialog):
    def __init__(self, parent, initial, on_accept, *, alpha=True):
        super().__init__(title="Pen color", transient_for=parent,
                         modal=True, destroy_with_parent=True)
        from touchkeyboard import TouchKeyboard
        self.keyboard = TouchKeyboard(self, parent)
        cancel = icon_button("window-close-symbolic", "Cancel")
        select = icon_button("object-select-symbolic", "Select")
        select.set_can_default(True)
        self.add_action_widget(cancel, Gtk.ResponseType.CANCEL)
        self.add_action_widget(select, Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.set_resizable(False)
        self._syncing = False
        self._closed = False
        self._process = None
        self._grab = None
        self._cancel = Gio.Cancellable()

        content = self.get_content_area()
        content.set_spacing(10)
        content.set_border_width(8)
        self.chooser = Gtk.ColorChooserWidget()
        self.chooser.set_property("show-editor", True)
        self.chooser.set_use_alpha(alpha)
        self.chooser.set_rgba(initial)
        content.pack_start(self.chooser, True, True, 0)

        row = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        content.pack_start(row, False, False, 0)
        self.channels = []
        for name in ("Red", "Green", "Blue"):
            spin = Gtk.SpinButton.new_with_range(0, 255, 1)
            spin.set_numeric(True)
            spin.set_width_chars(3)
            spin.set_tooltip_text(name)
            spin.get_accessible().set_name(name)
            spin.connect("value-changed", self._from_channels)
            row.pack_start(Gtk.Label(label=name[0]), False, False, 0)
            row.pack_start(spin, False, False, 0)
            self.channels.append(spin)

        self.eyedropper = configure_editor(self.chooser)
        if self.eyedropper is None:
            self.eyedropper = icon_button("color-select-symbolic", "Pick from screen")
            self.eyedropper.set_halign(Gtk.Align.CENTER)
            self.eyedropper.connect("clicked", self._pick_screen)
            content.pack_start(self.eyedropper, False, False, 0)
        self.error = Gtk.Label()
        self.error.set_line_wrap(True)
        self.error.set_max_width_chars(46)
        self.error.set_no_show_all(True)
        content.pack_start(self.error, False, False, 0)
        presets = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        for button in fixed_color_buttons(self._pick_rgb, parent.prefs.colors).values():
            presets.add(button)
        content.pack_start(presets, False, False, 0)
        self.chooser.connect("notify::rgba", self._from_chooser)
        self._from_chooser()
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.TOUCH_MASK)
        self.connect("event", self._outside_press)
        self.connect("key-press-event", self._dialog_key)
        self.connect("response", self._response, on_accept)
        self.connect("destroy", self._destroyed)

    def _outside_press(self, dialog, event):
        # GTK routes presses on the blocked parent to its modal dialog. Check
        # their original destination so an eyedropper or editor popup stays usable.
        if event.type not in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN):
            return False
        target = Gtk.get_event_widget(event)
        if self.get_mapped() and target and target.get_toplevel() is self.get_transient_for():
            self.response(Gtk.ResponseType.CANCEL)
            return True
        return False

    def _pick_rgb(self, color):
        self.chooser.set_rgba(Gdk.RGBA(color.red, color.green, color.blue, self.chooser.get_rgba().alpha))

    def _from_chooser(self, *_):
        if self._syncing:
            return
        self._syncing = True
        color = self.chooser.get_rgba()
        for spin, value in zip(self.channels, (color.red, color.green, color.blue)):
            spin.set_value(round(value * 255))
        self._syncing = False

    def _from_channels(self, *_):
        if self._syncing:
            return
        self._syncing = True
        red, green, blue = (spin.get_value_as_int() / 255 for spin in self.channels)
        self._pick_rgb(Gdk.RGBA(red, green, blue, 1))
        self._syncing = False

    def _dialog_key(self, dialog, event):
        if event.keyval == Gdk.KEY_Escape:
            self.response(Gtk.ResponseType.CANCEL)
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            focus = self.get_focus()
            if isinstance(focus, Gtk.Button):
                focus.clicked()
            else:
                # Let the color editor parse pending hex text before accepting it.
                if isinstance(focus, Gtk.Entry) and not isinstance(focus, Gtk.SpinButton):
                    focus.emit("activate")
                if not self._closed:
                    self.response(Gtk.ResponseType.OK)
            return True
        return False

    def _response(self, dialog, response, on_accept):
        if response == Gtk.ResponseType.OK:
            for spin in self.channels:
                spin.update()
            on_accept(self.chooser.get_rgba())
        self.destroy()

    def _destroyed(self, *_):
        self._closed = True
        self._end_grab()
        self._cancel.cancel()
        if self._process is not None:
            self._process.force_exit()
            self._process = None

    def _finish_pick(self, color=None, error=None):
        if self._closed:
            return
        if color is not None:
            self._pick_rgb(color)
        if error:
            self.error.set_text(error)
        self.error.set_visible(bool(error))
        self.show()
        self.present()

    def _pick_screen(self, *_):
        self.error.hide()
        # Uncover the document before the desktop freezes or samples the screen.
        self.hide()
        display = self.get_display().__gtype__.name
        wayland = display == "GdkWaylandDisplay" or bool(os.getenv("WAYLAND_DISPLAY"))
        if sys.platform == "win32" or (display == "GdkX11Display" and not wayland):
            self._pick_pixel()
            return
        program = shutil.which("hyprpicker") if wayland else None
        if program:
            try:
                flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE
                self._process = Gio.Subprocess.new([program, "--no-fancy", "--format=hex"], flags)
                self._process.communicate_utf8_async(None, self._cancel, self._sample_ready)
                return
            except GLib.Error:
                self._process = None
        self._pick_portal()

    def _pick_pixel(self):
        # Catch the next click without activating the window underneath it.
        target = Gtk.Invisible.new_for_screen(self.get_screen())
        target.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                          Gdk.EventMask.KEY_PRESS_MASK)
        target.connect("button-release-event", self._pixel_clicked)
        target.connect("key-press-event", self._pixel_key)
        target.connect("grab-broken-event", self._cancel_grab)
        target.show()
        seat = self.get_display().get_default_seat()
        caps = Gdk.SeatCapabilities.POINTER | Gdk.SeatCapabilities.KEYBOARD
        cursor = Gdk.Cursor.new_for_display(self.get_display(), Gdk.CursorType.CROSSHAIR)
        if seat.grab(target.get_window(), caps, False, cursor) == Gdk.GrabStatus.SUCCESS:
            self._grab = seat, target
        else:
            target.destroy()
            self._finish_pick(error="Couldn’t start the screen picker. Try again.")

    def _end_grab(self):
        if self._grab:
            seat, target = self._grab
            self._grab = None
            seat.ungrab()
            target.destroy()

    def _cancel_grab(self, *_):
        if self._grab:
            self._end_grab()
            self._finish_pick()
        return True

    def _pixel_key(self, widget, event):
        if event.keyval == Gdk.KEY_Escape:
            self._cancel_grab()
        return True

    def _pixel_clicked(self, widget, event):
        if event.button != 1:
            return self._cancel_grab()
        try:
            color = screen_pixel(event)
        except (GLib.Error, OSError):
            color = None
        finally:
            self._end_grab()
        self._finish_pick(color, None if color else "Couldn’t read that pixel. Try again.")
        return True

    def _sample_ready(self, process, result):
        self._process = None
        if self._closed:
            return
        try:
            _, output, diagnostic = process.communicate_utf8_finish(result)
        except GLib.Error:
            self._pick_portal()
            return
        value = output.strip().lstrip("#")
        color = Gdk.RGBA()
        if len(value) == 6 and color.parse("#" + value):
            self._finish_pick(color)
        elif not process.get_successful() and (output.strip() or diagnostic.strip()):
            self._pick_portal()
        else:
            self._finish_pick()  # Escape leaves the pending pen color unchanged.

    def _pick_portal(self):
        # libportal handles the request handle, cancellation and response subscription.
        try:
            gi.require_version("Xdp", "1.0")
            from gi.repository import Xdp
            Xdp.Portal.new().pick_color(None, self._cancel, self._portal_ready)
        except (ImportError, ValueError, GLib.Error):
            self._finish_pick(error="Screen picking needs a desktop color picker or the screenshot portal.")

    def _portal_ready(self, portal, result):
        if self._closed:
            return
        try:
            rgb = portal.pick_color_finish(result).unpack()
            self._finish_pick(Gdk.RGBA(*rgb, 1))
        except GLib.Error as error:
            cancelled = error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)
            self._finish_pick(error=None if cancelled else "The desktop could not pick a screen color.")


def choose_color(parent, initial, on_accept, *, alpha=True):
    dialog = RGBDialog(parent, initial, on_accept, alpha=alpha)
    dialog.show_all()
    return dialog


def add_theme_reset(dialog, callback, sensitive=True):
    """Clear the custom color so the selection follows light and dark mode."""
    reset = Gtk.Button(label="Reset to theme", height_request=36)
    reset.set_tooltip_text("Match theme")
    reset.set_sensitive(sensitive)
    reset.connect("clicked", lambda *_: callback())
    dialog.add_action_widget(reset, Gtk.ResponseType.CANCEL)
    reset.show()
