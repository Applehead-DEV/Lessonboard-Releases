"""One-shot web snapshots for independent, static comparison images."""
from math import sqrt

import cairo
from gi.repository import GLib


def still_from_frame(frame, item):
    """Copy only the visible crop from a full WebKit frame or settled buffer."""
    if frame is None or not frame.get_width() or not frame.get_height():
        return None
    # Crop coordinates belong to the fixed preview buffer. A live snapshot
    # instead uses the current viewport's device pixels.
    left, top, right, bottom = item.source_box
    sx = frame.get_width() / item.surface.get_width()
    sy = frame.get_height() / item.surface.get_height()
    x = min(frame.get_width() - 1, round(left * sx))
    y = min(frame.get_height() - 1, round(top * sy))
    w = max(1, round(right * sx) - x)
    h = max(1, round(bottom * sy) - y)

    # Restore the displayed aspect if the buffer was stretched. Bound even a
    # zoomed HiDPI pin to the pixel budget of one ordinary browser preview.
    _, _, width, height = item.rect((0, 0, 1, 1))
    ratio = height / width
    limit = sqrt(2400 * 1500 / ratio)
    out_w = max(1, min(w, round(h / ratio), int(limit)))
    out_h = max(1, min(h, round(w * ratio), int(limit * ratio)))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, out_w, out_h)
    cr = cairo.Context(surface)
    cr.scale(out_w / w, out_h / h)
    cr.set_source_surface(frame.create_for_rectangle(x, y, w, h))
    # Cairo's default downsampling can stall the GTK thread on 4K frames.
    cr.get_source().set_filter(cairo.FILTER_BILINEAR)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    return surface


def capture_pin(tab, item, done):
    """Request one fresh frame without disturbing playback or save captures.

    Return a cancellation function. A late WebKit reply must retain neither
    the original block nor the caller's callback after cancellation or timeout.
    """
    def cancel():
        nonlocal timer, item, done
        if timer:
            GLib.source_remove(timer)
            timer = 0
        item = done = None

    def received(frame):
        if done is None:
            return
        callback, source = done, item
        cancel()
        try:
            result = still_from_frame(frame, source)
        except (cairo.Error, ValueError, OverflowError):
            result = None
        callback(result)

    def expired():
        nonlocal timer
        timer = 0
        received(None)
        return GLib.SOURCE_REMOVE

    timer = GLib.timeout_add(3000, expired)
    try:
        tab.web.snapshot(received)
    except (GLib.Error, cairo.Error, RuntimeError, ValueError):
        received(None)
    return cancel
