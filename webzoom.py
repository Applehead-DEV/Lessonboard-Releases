"""A window onto a live browser larger than WebKit's safe allocation."""
from zlib import crc32

import cairo
from gi.repository import Gdk, GLib, Gtk

MAX_NATIVE_EDGE = 4800


def visible_rect(rect, bounds):
    x, y, w, h = rect
    left, top = max(0, x), max(0, y)
    right, bottom = min(bounds[0], x+w), min(bounds[1], y+h)
    if right <= left or bottom <= top:
        return None
    return left, top, right-left, bottom-top


class Magnifier(Gtk.DrawingArea):
    """Keep the original view and focus. Paint only the part on the board."""

    def __init__(self, tab):
        super().__init__()
        self.tab = tab
        self.frame = self.signature = None
        self.pending = None
        self.timer = 0
        self.dirty = False
        self.set_no_show_all(True)
        self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                        | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK
                        | Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.TOUCH_MASK)
        self.connect("event", self._forward)
        self.connect("draw", self._paint)
        self.connect("unmap", self._stop)
        self.connect("map", self._refresh)
        self.connect("realize", self._pass_through)
        tab.layout.put(self, 0, 0)
        self.watch_view()

    def watch_view(self):
        self.tab.view.connect_after("draw", self.request_frame)

    def request_frame(self, *_):
        # Refresh idle pages only on changes to the underlying browser.
        if self.get_mapped():
            self.dirty = True
            if not self.timer and self.pending is None:
                self.timer = GLib.timeout_add(33, self._refresh)

    def _pass_through(self, *_):
        self.get_window().set_pass_through(self.tab.editor.active is not self.tab)

    def place(self, rect, origin, width, height):
        self.origin = origin
        self.extent = width, height
        self.set_size_request(*rect[2:])
        self.show()
        self.queue_draw()

    def _stop(self, *_):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.pending = self.frame = self.signature = None

    def _refresh(self, *_):
        self.timer = 0
        tab = self.tab
        if tab.disposed or tab.failed or not self.get_mapped():
            return False
        self.dirty = False
        token = self.pending = object()
        start = GLib.get_monotonic_time()

        def received(image):
            if self.pending is not token:
                return
            self.pending = None
            if image is not None:
                # Painting the overlay can also invalidate the underlying view.
                # Break that feedback loop on static pages and paused players.
                signature = None if tab.playing else crc32(image.get_data())
                if signature is None or signature != self.signature:
                    self.signature = signature
                    self.frame = image
                    self.queue_draw()
            # Never queue a second frame while WebKit is busy.
            elapsed = (GLib.get_monotonic_time() - start) // 1000
            if tab.playing or self.dirty:
                self.timer = GLib.timeout_add(max(1, 33 - elapsed), self._refresh)

        tab.web.snapshot(received)
        return False

    def _paint(self, widget, cr):
        surface = self.frame or self.tab.surface
        cr.translate(*self.origin)
        cr.scale(self.extent[0]/surface.get_width(), self.extent[1]/surface.get_height())
        cr.set_source_surface(surface)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.paint()
        return True

    def _forward(self, widget, event):
        if self.tab.editor.active is not self.tab or event.type not in (
                Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE,
                Gdk.EventType.DOUBLE_BUTTON_PRESS, Gdk.EventType.TRIPLE_BUTTON_PRESS,
                Gdk.EventType.MOTION_NOTIFY, Gdk.EventType.SCROLL,
                Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_UPDATE,
                Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL):
            return False
        view = self.tab.view
        if event.type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN):
            view.grab_focus()
        forwarded = event.copy()
        forwarded.window = view.get_window()
        forwarded.x = (event.x-self.origin[0]) * view.get_allocated_width()/self.extent[0]
        forwarded.y = (event.y-self.origin[1]) * view.get_allocated_height()/self.extent[1]
        view.event(forwarded)
        return True
