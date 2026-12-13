"""Render a comparison image without the board, selection or editor controls."""
from math import sqrt

import cairo


def _frame(rect):
    x, y, width, height = rect
    # Supersample text for later zooms. Round down to stay within both
    # the browser snapshot budget and Cairo's per-axis limit.
    scale = min(2., sqrt(3_600_000 / (width * height)), 32767 / max(width, height))
    w, h = max(1, int(width * scale)), max(1, int(height * scale))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    cr = cairo.Context(surface)
    cr.scale(w / width, h / height)
    cr.translate(-x, -y)

    return surface, cr


def table_frame(board, item):
    geometry = board._geometry()
    surface, cr = _frame(item.rect(geometry))
    item.paint(cr, geometry)
    return surface


def code_frame(board, item):
    geometry = board._geometry()
    surface, cr = _frame(item.rect(geometry))
    _paint_code(board, cr, geometry, item)
    return surface


def _paint_code(board, cr, geometry, item):
    reading = None
    if item.key in board.code_positions:
        reading = (board.code_positions[item.key], *board._code_window(item, geometry))
    # Paint directly into the final surface, bypassing the board's raster cache.
    item.paint(cr, geometry, reflow_preview=True, reading=reading)


def pin_objects(board):
    """Capture group members only, or the lesson objects in a graph's frame."""
    from parkpreview import _box
    from selection import intersects, item_box

    graph = board.selected_shape
    if not graph:
        return board.selected_objects
    geometry = board._geometry()
    bounds = item_box(graph, geometry)
    return frozenset(item for item in board.visible_items()
                     if intersects(bounds, _box(item, geometry, source=True))
                     and (not item.group_clip or intersects(bounds, _box(item, geometry))))


def selection_frame(board, frames=None):
    """Composite a selection or a graph region in the original layer order."""
    from canvas import paint_layers
    from pageitems import CodeItem, ImageItem, clip_group
    from parkpreview import _box, _image, paint_ink
    from selection import intersects, stroke_box

    selected = board.selected_objects
    graph = board.selected_shape
    objects = pin_objects(board)
    geometry = board._geometry()
    ox, oy, pw, ph = geometry
    boxes = [_box(item, geometry) for item in selected]
    left, top, right, bottom = zip(*boxes)
    x, y = max(ox, min(left)), max(oy, min(top))
    r, b = min(ox+pw, max(right)), min(oy+ph, max(bottom))
    if r <= x or b <= y:
        return None, None
    rect = x, y, r-x, b-y
    surface, cr = _frame(rect)
    for layer in paint_layers(board._strokes):
        ink = isinstance(layer, tuple)
        if ink:
            # Keep erasers in their own ink run, away from underlying objects.
            marks = [mark for mark in layer if (graph or mark.eraser or mark in selected)
                     and intersects((x, y, r, b), stroke_box(mark, geometry))]
            if not any(not mark.eraser for mark in marks):
                continue
        elif layer not in objects:
            continue
        cr.save()
        if graph and layer is not graph:
            # Retain the axes' own arrow tips but clip everything else to
            # the rotated graph interior, including objects crossing an edge.
            cr.save()
            cr.translate(*graph.center(geometry))
            cr.rotate(graph.angle)
            width, height = graph.width*pw, graph.height*pw
            cr.rectangle(-width/2, -height/2, width, height)
            cr.restore()
            cr.clip()
        if ink:
            paint_ink(cr, geometry, marks)
        elif isinstance(layer, ImageItem):
            _image(cr, layer, geometry, (frames or {}).get(layer))
        else:
            clip_group(cr, layer, geometry)
            if isinstance(layer, CodeItem):
                _paint_code(board, cr, geometry, layer)
            else:
                layer.paint(cr, geometry)
        cr.restore()
    return rect, surface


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
