"""Render a single parked selection into a transparent, fixed-size thumbnail."""
import cairo

from pageitems import ImageItem, ShapeItem, TableItem, clip_group
from selection import clip_rect, item_box, stroke_box


def _box(item, geometry, *, source=False):
    if item.group_clip and not source:
        x, y, w, h = clip_rect(item.group_clip, geometry)
        return x, y, x+w, y+h
    if not hasattr(item, "rect"):
        return stroke_box(item, geometry)
    left, top, right, bottom = item_box(item, geometry)
    pad = 0
    if isinstance(item, ShapeItem):
        pad = item.outline_padding * geometry[2]
    elif isinstance(item, TableItem):
        pad = item.border_size() * geometry[2] / 2000
    return left-pad, top-pad, right+pad, bottom+pad


def _image(cr, item, geometry, frame=None):
    # Filtering across a clip boundary could expose a sliver of a hidden
    # image. A Cairo subsurface restricts sampling without copying the crop.
    x, y, w, h = item.rect(geometry)
    if frame is None:
        left, top, right, bottom = item.source_box
        sw, sh = right-left, bottom-top
        frame = item.surface.create_for_rectangle(left, top, sw, sh)
    else:
        sw, sh = frame.get_width(), frame.get_height()
    cr.save()
    clip_group(cr, item, geometry)
    cr.rectangle(x, y, w, h)
    cr.clip()
    cr.translate(x, y)
    item.orient(cr, w, h)
    cr.scale(w/sw, h/sh)
    cr.set_source_surface(frame)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    cr.restore()


def paint_ink(cr, geometry, layer):
    from canvas import BoardCanvas
    cr.push_group()
    for stroke in layer:
        BoardCanvas._paint_ink(cr, geometry, stroke)
    cr.pop_group_to_source()
    cr.paint()


def preview(board, group):
    """Use the page aspect ratio independently of zoom and viewport position."""
    return content_preview(board, group.content)


def content_preview(board, content):
    from canvas import paint_layers
    from pdfexport import paint_static_item

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 144, 86)
    # _geometry can clamp the current pan when the window has just resized.
    pan = getattr(board, "_pan", None)
    try:
        _, _, w, h = board._geometry()
    finally:
        if pan is not None:
            board._pan = pan
    geometry = (0, 0, 1000, 1000*h/w)
    boxes = [_box(item, geometry) for item in content.items]
    boxes.extend(_box(mark, geometry) for mark in content.ink if not mark.eraser and mark.points)
    if not boxes:
        return surface
    left, top, right, bottom = zip(*boxes)
    x, y = max(0, min(left)), max(0, min(top))
    width, height = min(geometry[2], max(right))-x, min(geometry[3], max(bottom))-y
    if width <= 0 or height <= 0:
        return surface
    scale = min(136/width, 78/height)
    cr = cairo.Context(surface)
    cr.translate(72, 43)
    cr.scale(scale, scale)
    cr.translate(-x-width/2, -y-height/2)
    cr.rectangle(*geometry)
    cr.clip()
    for layer in paint_layers((content,)):
        if isinstance(layer, tuple):
            paint_ink(cr, geometry, layer)
        elif isinstance(layer, ImageItem):
            _image(cr, layer, geometry)
        else:
            paint_static_item(cr, geometry, layer, getattr(board, "code_positions", None))
    return surface
