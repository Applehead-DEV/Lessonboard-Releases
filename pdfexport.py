"""Write a lesson as ordinary PDF pages, without the live editing controls."""

from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

import cairo

from canvas import BoardCanvas, paint_layers
from codeitem import CodeItem, block_metrics
from documents import BlankDocument, PdfDocument
from pageitems import ImageItem, clip_group
from imagecrop import clip_rect


def _background(surface, document, number):
    """Use PDF points. Preserve imported page sizes and the original vector artwork."""
    if isinstance(document, PdfDocument):
        page = document._pdf.get_page(number)
        if page is None:
            raise ValueError(f"Couldn’t read page {number + 1} of {document.name}.")
        width, height = page.get_size()
        if not all(isfinite(v) and v > 0 for v in (width, height)):
            raise ValueError("The source PDF has invalid page dimensions.")
    elif isinstance(document, BlankDocument):
        # US Letter and widescreen slides (13 1/3 by 7 1/2 inches).
        scale = (960 if document.width > document.height else 792) / max(document.width, document.height)
        width, height = document.width * scale, document.height * scale
    else:
        image = document.render(number)
        scale = 792 / max(image.get_width(), image.get_height())
        width, height = image.get_width() * scale, image.get_height() * scale

    surface.set_size(width, height)
    cr = cairo.Context(surface)
    if isinstance(document, BlankDocument):
        cr.set_source_rgb(*document.rgb)
        cr.paint()
        document.paint_grid(cr, 0, 0, width, height)
    elif isinstance(document, PdfDocument):
        cr.save()
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        page.render(cr)
        cr.restore()
    else:
        cr.save()
        cr.scale(scale, scale)
        cr.set_source_surface(image)
        cr.get_source().set_extend(cairo.EXTEND_PAD)
        cr.paint()
        cr.restore()
    return cr, (0, 0, width, height)


def _paint_crop(cr, item, geometry):
    # PDF clipping alone would embed the hidden part of a browser or image.
    left, top, right, bottom = item.crop
    crop = cairo.ImageSurface(cairo.FORMAT_ARGB32, right - left, bottom - top)
    pixels = cairo.Context(crop)
    pixels.set_source_surface(item.surface, -left, -top)
    pixels.paint()
    x, y, width, height = item.rect(geometry)
    cr.save()
    cr.translate(x, y)
    item.orient(cr, width, height)
    cr.scale(width / crop.get_width(), height / crop.get_height())
    cr.set_source_surface(crop)
    cr.paint()
    cr.restore()


def paint_static_item(cr, geometry, item, code_positions=None):
    """Draw an item in whole-page coordinates without editing controls."""
    if item.group_clip:
        cr.save()
        clip_group(cr, item, geometry)
    if isinstance(item, CodeItem):
        reading = None
        if code_positions and item.key in code_positions:
            # Match BoardCanvas._code_window with the whole page as viewport.
            _, top, _, height = item.rect(geometry)
            factor = geometry[2] / item.fit_width
            pad = block_metrics(item)[0]
            inset = max(0., -top / factor - pad)
            end = min(height / factor - 2 * pad, (geometry[3] - top) / factor - pad)
            reading = code_positions[item.key], inset, max(1., end - inset)
        # Bypass the screen raster cache so glyphs remain sharp in print.
        item.paint(cr, geometry, reflow_preview=True, reading=reading)
    else:
        item.paint(cr, geometry)
    if item.group_clip:
        cr.restore()


def _paint_group_member(cr, item, geometry, code_positions):
    # PDF clipping alone can leak hidden pixels or selectable text. Render
    # only the intersection for partially visible objects. Leave complete
    # objects as vectors, including searchable text and cell values.
    from parkpreview import _box
    from pincode import _frame
    x, y, w, h = clip_rect(item.group_clip, geometry)
    left, top, right, bottom = _box(item, geometry, source=True)
    if x <= left and y <= top and x+w >= right and y+h >= bottom:
        if isinstance(item, ImageItem) and item.crop:
            _paint_crop(cr, item, geometry)
        else:
            paint_static_item(cr, geometry, item, code_positions)
        return
    left, top = max(x, left), max(y, top)
    w, h = min(x+w, right)-left, min(y+h, bottom)-top
    if w <= 0 or h <= 0:
        return
    image, cropped = _frame((left, top, w, h))
    paint_static_item(cropped, geometry, item, code_positions)
    cr.save()
    cr.translate(left, top)
    cr.scale(w/image.get_width(), h/image.get_height())
    cr.set_source_surface(image)
    cr.paint()
    cr.restore()


def _paint_page(surface, document, number, operations, code_positions=None):
    cr, geometry = _background(surface, document, number)
    for item in paint_layers(operations):
        if isinstance(item, tuple):
            # Keep each eraser confined to its run, even above an opaque shape.
            cr.push_group()
            for stroke in item:
                BoardCanvas._paint_ink(cr, geometry, stroke)
            cr.pop_group_to_source()
            cr.paint()
        elif item.group_clip:
            _paint_group_member(cr, item, geometry, code_positions)
        elif isinstance(item, ImageItem) and item.crop:
            _paint_crop(cr, item, geometry)
        else:
            paint_static_item(cr, geometry, item, code_positions)
    cr.show_page()


def iter_pdf(path, pages):
    """Yield each completed page number. Exhaust to publish, close to cancel.

    Each snapshot is (document, page index, operations[, code scroll positions]).
    Advance on the GTK thread, where text and syntax layout caches live.
    """
    path = Path(path)
    temporary = NamedTemporaryFile(dir=path.parent, prefix=".lessonboard-", delete=False)
    staging = Path(temporary.name)
    try:
        with temporary:
            surface = cairo.PDFSurface(temporary, 1, 1)
            try:
                count = 0
                for count, snapshot in enumerate(pages, 1):
                    _paint_page(surface, *snapshot)
                    yield count
                if not count:
                    raise ValueError("There are no lesson pages to export.")
            finally:
                surface.finish()
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def write_pdf(path, pages):
    for _ in iter_pdf(path, pages):
        pass
