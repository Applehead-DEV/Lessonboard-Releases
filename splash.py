"""The animated startup mark follows the quadratic curve in our SVG icon."""
import math


def size(height):
    return min(448, max(128, round(height * .27)))


def position(seconds):
    # Start in the logo's normal position. Ease into each turn.
    phase = math.sin(seconds * math.tau / 1.6)
    if phase < 0:
        t = phase + 1
        return 29 + 28*t + 3*t*t, 74 - 82*t + 66*t*t
    t = phase
    return 60 + 34*t + 4*t*t, 58 + 50*t - 69*t*t


def artwork(path):
    svg = path.read_text(encoding="utf-8")
    dot = '<circle cx="60" cy="58" r="7" fill="#ffda45"/>'
    if svg.count(dot) != 1:
        raise ValueError("Startup mark needs the Lessonboard dot")
    return svg.replace(dot, "")


def begin():
    """Draw in a helper so loading GTK and the editor cannot stall the animation."""
    import os
    import sys

    if not (os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY")):
        return None
    # Only this process holds the write end. Startup errors also dismiss the
    # splash automatically, without polling a PID or creating a temporary file.
    try:
        read_fd, write_fd = os.pipe()
    except OSError:
        return None
    try:
        flags = ["-B", "-s", "-S"] if sys.flags.no_site else ["-B"]
        args = [sys.executable, *flags, __file__]
        env = os.environ.copy()
        for name in ("DESKTOP_STARTUP_ID", "XDG_ACTIVATION_TOKEN"):
            env.pop(name, None)
        pid = os.posix_spawn(sys.executable, args, env,
                             file_actions=[(os.POSIX_SPAWN_DUP2, read_fd, 0)])
    except OSError:
        os.close(write_fd)
        return None
    finally:
        os.close(read_fd)
    return pid, write_fd


def dismiss_on_draw(window, handle):
    import os
    from gi.repository import GLib

    pid, write_fd = handle
    GLib.child_watch_add(GLib.PRIORITY_DEFAULT, pid, lambda *_: None)

    def painted(*_):
        window.disconnect(handler)
        os.close(write_fd)
        return False
    handler = window.connect_after("draw", painted)


def run():
    import select
    import time
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    gi.require_foreign("cairo")
    from gi.repository import Gtk, Gdk, GdkPixbuf, GLib
    from register_files import ICON
    import cairo

    if not Gtk.init_check()[0] or select.select([0], [], [], 0)[0]:
        return
    win = Gtk.Window()
    win.set_title("Lessonboard startup")
    win.set_type_hint(Gdk.WindowTypeHint.SPLASHSCREEN)
    win.set_decorated(False)
    win.set_resizable(False)
    win.set_skip_taskbar_hint(True)
    win.set_skip_pager_hint(True)
    win.set_accept_focus(False)
    win.set_focus_on_map(False)
    win.set_app_paintable(True)
    win.set_position(Gtk.WindowPosition.CENTER)
    display = win.get_display()
    pointer = display.get_default_seat().get_pointer()
    if pointer:
        _, x, y = pointer.get_position()
        monitor = display.get_monitor_at_point(x, y)
    else:
        monitor = display.get_primary_monitor()
    monitor = monitor or display.get_monitor(0)
    side = size(monitor.get_geometry().height)
    scale = monitor.get_scale_factor()
    win.set_default_size(side, side)
    screen = win.get_screen()
    alpha = screen.is_composited() and screen.get_rgba_visual() is not None
    if alpha:
        win.set_visual(screen.get_rgba_visual())
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    loader.set_size(side*scale, side*scale)
    loader.write(artwork(ICON).encode())
    loader.close()
    icon = loader.get_pixbuf()
    started = time.monotonic()
    animate = Gtk.Settings.get_default().get_property("gtk-enable-animations")

    def draw(widget, cr):
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.scale(1/scale, 1/scale)
        Gdk.cairo_set_source_pixbuf(cr, icon, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        cr.scale(side*scale/128, side*scale/128)
        cr.arc(*position(time.monotonic()-started if animate else 0), 7, 0, math.tau)
        cr.set_source_rgb(1, 218/255, 69/255)
        cr.fill()
        return True

    def stop(*_):
        Gtk.main_quit()
        return False

    win.connect("draw", draw)
    win.connect("destroy", stop)
    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_IN | GLib.IO_ERR, stop)
    GLib.timeout_add_seconds(20, stop)
    def redraw():
        win.queue_draw()
        return True

    if animate:
        GLib.timeout_add(33, redraw)
    if select.select([0], [], [], 0)[0]:
        return
    win.show()
    if not alpha:
        # X11 without a compositor still supports a shaped, transparent window.
        surface = Gdk.cairo_surface_create_from_pixbuf(icon, scale, win.get_window())
        win.shape_combine_region(Gdk.cairo_region_create_from_surface(surface))
    Gtk.main()


if __name__ == "__main__":
    run()
