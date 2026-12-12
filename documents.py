"""Render local lesson materials as bounded, opaque Cairo surfaces."""

import math
from pathlib import Path

import cairo
import gi

gi.require_version("Poppler", "0.18")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Poppler


PDF_LONG_EDGE = 2400
IMAGE_LONG_EDGE = 3200
# Some image codecs allocate a full-size intermediate before downsampling.
MAX_SOURCE_PIXELS = 64_000_000


def _opaque_surface(width, height, rgb=(1, 1, 1)):
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    context = cairo.Context(surface)
    context.set_source_rgb(*rgb)
    context.paint()
    return surface, context


class BlankDocument:
    name = "Blank page"
    count = 1

    def __init__(self, width, height, rgb, pattern="plain"):
        # A solid fill needs only the smallest surface with the same aspect ratio.
        divisor = math.gcd(width, height)
        self.width = width // divisor
        self.height = height // divisor
        self.rgba = (*rgb, 1) if len(rgb) == 3 else rgb
        alpha = self.rgba[3]
        # Blank pages use white paper beneath the chosen color.
        self.rgb = tuple(channel * alpha + 1 - alpha for channel in self.rgba[:3])
        self.pattern = pattern
        if pattern == "graph":
            self.name = "Graph paper"

    def paint_grid(self, cr, x, y, width, height):
        if self.pattern != "graph":
            return
        # Use page-relative units so the squares follow zoom and pan with the ink.
        step = max(width, height) / 60
        red, green, blue = self.rgb
        lightness = .2126 * red + .7152 * green + .0722 * blue
        ink = (1, 1, 1) if lightness < .5 else (.14, .23, .35)
        cr.save()
        cr.rectangle(x, y, width, height)
        cr.clip()
        cr.translate(x, y)
        cr.scale(step, step)
        for major, opacity, weight in ((False, .19, .045), (True, .36, .075)):
            cr.set_source_rgba(*ink, opacity)
            cr.set_line_width(weight)
            for column in range(math.ceil(width / step)):
                if (column % 5 == 0) == major:
                    cr.move_to(column, 0)
                    cr.line_to(column, height / step)
            for row in range(math.ceil(height / step)):
                if (row % 5 == 0) == major:
                    cr.move_to(0, row)
                    cr.line_to(width / step, row)
            cr.stroke()
        cr.restore()

    def render(self, index, max_edge=None):
        if index != 0:
            raise IndexError("A blank page has one surface")
        scale = max_edge / max(self.width, self.height) if max_edge else 1
        return _opaque_surface(max(1, round(self.width * scale)),
                               max(1, round(self.height * scale)), self.rgb)[0]


class PdfDocument:
    def __init__(self, path):
        self.name = path.name
        self._path = path
        try:
            self._pdf = Poppler.Document.new_from_file(path.as_uri(), None)
        except GLib.Error as error:
            if error.matches(Poppler.error_quark(), Poppler.Error.ENCRYPTED):
                raise ValueError("This PDF needs a password. Open an unlocked copy.") from error
            raise ValueError("The PDF could not be opened. Check that the file is complete.") from error
        self.count = self._pdf.get_n_pages()
        if self.count < 1:
            raise ValueError("The PDF contains no pages.")

    def render(self, index, max_edge=PDF_LONG_EDGE):
        if not 0 <= index < self.count:
            raise IndexError("PDF page out of range")
        page = self._pdf.get_page(index)
        if page is None:
            raise ValueError(f"PDF page {index + 1} could not be read.")
        width, height = page.get_size()
        if not all(math.isfinite(v) and v > 0 for v in (width, height)):
            raise ValueError(f"PDF page {index + 1} has invalid dimensions.")
        scale = max_edge / max(width, height)
        surface, context = _opaque_surface(max(1, round(width * scale)),
                                          max(1, round(height * scale)))
        context.scale(scale, scale)
        page.render(context)
        return surface


class ImageDocument:
    count = 1

    def __init__(self, path):
        self.name = path.name
        self._path = path
        fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(str(path))
        if fmt is None or min(width, height) <= 0:
            raise ValueError("This image format is unreadable. Try a PNG or JPEG.")
        if width * height > MAX_SOURCE_PIXELS:
            raise ValueError("This image exceeds 64 megapixels. Resize it before importing.")
        self._long_edge = min(IMAGE_LONG_EDGE, max(width, height))

    def render(self, index, max_edge=IMAGE_LONG_EDGE):
        if index != 0:
            raise IndexError("An image has one page")
        pixbuf = self.load_pixbuf(max_edge)
        surface, context = _opaque_surface(pixbuf.get_width(), pixbuf.get_height())
        Gdk.cairo_set_source_pixbuf(context, pixbuf, 0, 0)
        context.paint()
        return surface

    def load_pixbuf(self, max_edge=IMAGE_LONG_EDGE):
        try:
            edge = min(max_edge, self._long_edge)
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(self._path), edge, edge, True)
            return pixbuf.apply_embedded_orientation()
        except GLib.Error as error:
            raise ValueError("The image could not be decoded. Check that the file is complete.") from error


def open_document(path: Path):
    """Read a document's page count. Decode individual pages only on render()."""
    path = Path(path).expanduser().absolute()
    if not path.is_file():
        raise ValueError("This file is unavailable.")
    try:
        with path.open("rb") as stream:
            header = stream.read(1024)
        if path.suffix.lower() == ".pdf" or header.lstrip().startswith(b"%PDF-"):
            return PdfDocument(path)
        return ImageDocument(path)
    except (OSError, GLib.Error) as error:
        raise ValueError("This file could not be read.") from error
