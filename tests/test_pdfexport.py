"""Check final PDF pages by reopening them with Lessonboard's PDF reader."""
from pathlib import Path
import sys
import tempfile
import unittest

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from documents import BlankDocument, ImageDocument, PdfDocument
from pageitems import CalculatorItem, CodeItem, PageAddition, ShapeItem, TextItem
from pdfexport import iter_pdf, write_pdf


def pixel(surface, x, y):
    address = int(y * surface.get_height()) * surface.get_stride() + int(x * surface.get_width()) * 4
    value = int.from_bytes(surface.get_data()[address:address + 4], sys.byteorder)
    return tuple((value >> shift) & 255 for shift in (16, 8, 0))


class PdfExportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "lesson.pdf"
        self.blank = BlankDocument(16, 9, (1, 1, 1))

    def test_mixed_pages_keep_size_order_and_source_text(self):
        source = self.path.with_name("original.pdf")
        surface = cairo.PDFSurface(str(source), 250, 400)
        cr = cairo.Context(surface)
        cr.move_to(15, 26)
        cr.show_text("Worksheet")
        cr.show_page()
        surface.finish()
        image = self.path.with_suffix(".png")
        self.blank.render(0, max_edge=160).write_to_png(str(image))
        pages = [(self.blank, 0, ()), (PdfDocument(source), 0, ()),
                 (BlankDocument(17, 22, (0, 0, 1), "graph"), 0, ()),
                 (ImageDocument(image), 0, ())]
        self.assertEqual(list(iter_pdf(self.path, pages)), [1, 2, 3, 4])
        result = PdfDocument(self.path)
        self.assertEqual(result.count, 4)
        self.assertEqual([result._pdf.get_page(i).get_size() for i in range(4)],
                         [(960, 540), (250, 400), (612, 792), (792, 445.5)])
        self.assertIn("Worksheet", result._pdf.get_page(1).get_text())
        paper = result.render(2, 1200)
        self.assertEqual(pixel(paper, .25, .525), (0, 0, 255))
        self.assertGreater(pixel(paper, .25, .5)[0], 10)

    def test_eraser_reveals_shape_and_crop_preserves_visible_pixels(self):
        shape = ShapeItem("square", (.5, .5), .35, .2, (0, 0, 0), .01, 1, fill=(1, 0, 0, 1))
        line = Stroke((0, 0, 1), .04, [(.3, .5), (.7, .5)])
        eraser = Stroke((0, 0, 0), .05, [(.5, .4), (.5, .6)], eraser=True)
        frame = cairo.ImageSurface(cairo.FORMAT_RGB24, 160, 100)
        cr = cairo.Context(frame)
        cr.set_source_rgb(0, 1, 0)
        cr.rectangle(80, 0, 80, 100)
        cr.fill()
        calculator = CalculatorItem(frame, (0, 0), .1, crop=(80, 0, 160, 100))
        items = PageAddition((calculator, shape), (line, eraser))
        write_pdf(self.path, [(self.blank, 0, (items,))])
        page = PdfDocument(self.path).render(0, 960)
        self.assertEqual(pixel(page, .05, .1), (0, 255, 0))
        self.assertEqual(pixel(page, .15, .1), (255, 255, 255))
        self.assertEqual(pixel(page, .4, .5), (0, 0, 255))
        self.assertEqual(pixel(page, .5, .5), (255, 0, 0))

    @unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
    def test_scroll_position_and_vector_text(self):
        title = TextItem("Example", "#000000", 24, (.1, .1), 960)
        code = CodeItem("\n".join(f"row{i}" for i in range(40)), (.1, .3), 960,
                        line_numbers=False, max_height=106)
        operations = (PageAddition((title, code), ()),)
        write_pdf(self.path, [(self.blank, 0, operations, {code.key: 2000})])
        result = PdfDocument(self.path)
        text = result._pdf.get_page(0).get_text()
        self.assertIn("Example", text)
        self.assertIn("row39", text)
        self.assertNotIn("row0", text)

    @unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
    def test_group_crop_hides_text_pixels_and_ink(self):
        group = dict(group_id="c"*32, group_clip=(.15, .1, .35, .7))
        title = TextItem("Visible", "#000000", 18, (.18, .12), 960, **group)
        hidden = TextItem("Hidden", "#000000", 18, (.6, .12), 960, **group)
        shape = ShapeItem("square", (.5, .5), .35, .2, (0, 0, 0), .01, 1,
                          fill=(1, 0, 0, 1), **group)
        ink = Stroke((0, 0, 1), .02, [(.25, .5), (.75, .5)], **group)
        items = PageAddition((title, hidden, shape), (ink,))
        write_pdf(self.path, [(self.blank, 0, (items,))])
        doc = PdfDocument(self.path)
        text = doc._pdf.get_page(0).get_text()
        self.assertIn("Visible", text)
        self.assertNotIn("Hidden", text)
        page = doc.render(0, 960)
        self.assertEqual(pixel(page, .4, .45), (255, 0, 0))
        self.assertEqual(pixel(page, .4, .5), (0, 0, 255))
        self.assertEqual(pixel(page, .6, .45), (255, 255, 255))
        self.assertEqual(pixel(page, .6, .5), (255, 255, 255))

    def test_cancel_and_errors_leave_destination_untouched(self):
        self.path.write_bytes(b"previous")
        job = iter_pdf(self.path, [(self.blank, 0, ())])
        self.assertEqual(next(job), 1)
        job.close()
        with self.assertRaises(ValueError):
            write_pdf(self.path, [])
        class BadSource:
            def render(self, number):
                raise ValueError("missing image")
        with self.assertRaisesRegex(ValueError, "missing image"):
            write_pdf(self.path, [(self.blank, 0, ()), (BadSource(), 0, ())])
        self.assertEqual(self.path.read_bytes(), b"previous")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
