"""Render a code block without the board, selection or editor controls."""
from math import sqrt

import cairo


def code_frame(board, item):
    geometry = board._geometry()
    x, y, width, height = item.rect(geometry)
    # Supersample text for later zooms. Round down to stay within both
    # the browser snapshot budget and Cairo's per-axis limit.
    scale = min(2., sqrt(3_600_000 / (width * height)), 32767 / max(width, height))
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surface)
    cr.scale(w / width, h / height)
    cr.translate(-x, -y)

    reading = None
    if item.key in board.code_positions:
        reading = (board.code_positions[item.key], *board._code_window(item, geometry))
    # Paint directly into the final surface, bypassing the board's raster cache.
    item.paint(cr, geometry, reflow_preview=True, reading=reading)
    return surface


def live_code_frame(editor):
    """Capture the live text viewport, including its gutter and current scroll."""
    view = editor.view
    if not editor.active or view is None or not view.get_mapped():
        return None
    # A paste or style change may still have a layout pending. Settle it
    # synchronously without dispatching key events or moving the caret.
    view.get_toplevel().check_resize()
    width, height = view.get_allocated_width(), view.get_allocated_height()
    if width <= 1 or height <= 1:
        return None
    scale = min(2., sqrt(3_600_000 / (width * height)), 32767 / max(width, height))
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surface)
    cr.scale(w / width, h / height)
    # Render only the source view. The scrollbars, selection strip and
    # neighboring blocks belong to separate widgets.
    visible = view.get_cursor_visible()
    try:
        view.set_cursor_visible(False)
        view.draw(cr)
    finally:
        view.set_cursor_visible(visible)
    return surface
