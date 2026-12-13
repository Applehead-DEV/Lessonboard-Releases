"""Exercise table styling on the canvas, in PDFs and after project reload."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import visible_page_items
from codeitem import effective_theme, set_app_theme
from documents import BlankDocument, PdfDocument
from pageitems import PageAddition
from pdfexport import write_pdf
from projectfile import load_project, save_project
from tableitem import TableItem


def pixel(surface, x, y):
    surface.flush()
    i = y*surface.get_stride() + x*4
    return f"#{int.from_bytes(surface.get_data()[i:i+4], sys.byteorder) & 0xffffff:06x}"


class StyleTests(TestCase):
    def setUp(self):
        self.addCleanup(set_app_theme, effective_theme("match"))
        set_app_theme("day")
        self.item = TableItem((.1, .2), .3, .15, (("",)*3,)*3)

    def test_theme_and_readable_text(self):
        item = self.item.styled((1, 0, 2, 1), fill="#0000ff").styled((2, 2, 2, 2), fill="#ffdd00")
        self.assertIs(item.key, self.item.key)
        light = item.background(0, 1), item.background(1, 2)
        self.assertNotEqual(*light)
        self.assertEqual(item.foreground(0, 0), "#000000")
        set_app_theme("dark")
        for i in (0, 1):
            self.assertNotIn(item.background(i, 2), (*light, "#ffffff"))
            self.assertEqual(item.foreground(i, 2), "#ffffff")
        self.assertEqual(item.background(1, 0), "#0000ff")
        self.assertEqual(item.foreground(2, 1), "#ffffff")
        self.assertEqual(item.foreground(2, 2), "#000000")
        self.assertEqual(item.styled(None, fill=None).fills, ())
        self.assertEqual(item.styled(None, fill="#ab0102").fills, ("#ab0102",)*9)

    def test_edges_and_reset(self):
        item = self.item.styled(None, line_width=2, border_width=6)
        item = item.styled((1, 1, 1, 1), line_width=4)
        self.assertEqual(item.horizontal, (2, 4, 2, 2, 4, 2))
        self.assertEqual(item.vertical, (2, 2, 4, 4, 2, 2))
        self.assertEqual(item.line_size(1, 1), 4)
        self.assertEqual(item.line_size(0, 0), 2)
        self.assertIs(item, item.styled((1, 1, 1, 1), line_width=4))
        reset = item.styled(None, line_width=None)
        self.assertEqual((reset.horizontal, reset.vertical, reset.border_size()), ((), (), 6))
        single = TableItem((.1, .1), .3, .1, (("x",),))
        self.assertIs(single, single.styled(None, line_width=8))
        self.assertEqual(single.styled(None, border_width=0).border_size(), 0)

    def test_edge_colors_and_reset(self):
        item = self.item.styled(None, line_color="#123456", border_color="#fedcba", border_width=4)
        item = item.styled((1, 1, 1, 1), line_color="#aa3344")
        self.assertEqual(item.horizontal_colors, ("#123456", "#aa3344", "#123456")*2)
        self.assertEqual(item.vertical_colors, ("#123456",)*2 + ("#aa3344",)*2 + ("#123456",)*2)
        self.assertEqual((item.line_color(1, 1), item.line_color(2, 2)), ("#aa3344", "#123456"))
        self.assertIs(item.key, self.item.key)
        self.assertIs(item.styled((1, 1, 1, 1), line_color="#aa3344"), item)
        reset = item.styled(None, line_color=None)
        self.assertEqual((reset.horizontal_colors, reset.vertical_colors), ((), ()))
        self.assertEqual((reset.border_color(), reset.border_size()), ("#fedcba", 4))
        reset = reset.styled(None, border_color=None)
        light = reset.border_color()
        set_app_theme("dark")
        self.assertNotEqual(reset.border_color(), light)
        self.assertEqual(reset.border_color(), reset.line_color(1, 1))
        self.assertEqual(item.line_color(1, 1), "#aa3344")

    def test_transparent_cells_and_lines(self):
        item = self.item.styled(None, fill="#00000000", line_width=4, line_color="#0000ff80",
                                border_width=4, border_color="#ff000080")
        item = item.styled((1, 1, 1, 1), fill="#ff000080")
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 450, 300)
        cr = cairo.Context(surface)
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        item.paint(cr, (0, 0, 1000, 500))
        self.assertEqual(pixel(surface, 150, 125), "#ffffff")
        self.assertEqual(pixel(surface, 250, 175), "#ff7f7f")
        self.assertEqual(pixel(surface, 100, 175), "#ff7f7f")
        self.assertEqual(pixel(surface, 200, 125), "#7f7fff")
        self.assertEqual(item.foreground(0, 0), "#000000")

    def test_text_over_transparent_cell_has_contrast_on_dark_page(self):
        item = self.item.styled(None, fill="#00000000", line_width=0, border_width=0)
        item = item.edited(1, 1, "Test")
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 450, 300)
        cr = cairo.Context(surface)
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        item.paint(cr, (0, 0, 1000, 500))
        self.assertEqual(pixel(surface, 210, 155), "#000000")
        self.assertGreater(max(int(pixel(surface, x, y)[1:3], 16)
                               for x in range(220, 280) for y in range(160, 190)), 100)

    def test_render_scaled_edges_and_fills(self):
        item = self.item.styled(None, fill="#ffffff", line_width=0, border_width=6)
        item = item.styled((1, 1, 1, 1), fill="#ffee00", line_width=4)
        for k in (1, 2):
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 450*k, 300*k)
            item.paint(cairo.Context(surface), (0, 0, 1000*k, 500*k))
            self.assertEqual(pixel(surface, 250*k, 175*k), "#ffee00")
            self.assertEqual(pixel(surface, 200*k, 125*k), "#ffffff")
            line = pixel(surface, 200*k, 175*k)
            self.assertNotIn(line, ("#ffffff", "#ffee00"))
            count = lambda at: sum(pixel(surface, x, 175*k) == line for x in range((at-8)*k, (at+8)*k))
            self.assertEqual((count(100), count(200)), (6*k, 4*k))

    def save(self, item):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "table.lb"
        page = BlankDocument(2, 1, (1, 1, 1)), 0, (PageAddition((item,), ()),), {}
        save_project(path, [page], 0)
        return path

    def test_round_trip_and_pdf(self):
        item = self.item.styled(None, fill="#123456", border_width=4, border_color="#ff000080")
        item = item.styled((0, 1, 1, 2), fill="#ffdd00", line_width=5, line_color="#008855")
        item = item.styled((0, 1, 0, 1), fill="#00000000").edited(0, 1, "Input")
        item = item.styled((2, 2, 2, 2), fill="#0000ff80", line_color="#334455aa")
        copy = item.copy_at(item.pos, 1)
        self.assertIsNot(copy.key, item.key)
        path = self.save(copy)
        pages, _ = load_project(path)
        saved, = visible_page_items(pages[0][2])
        for field in ("cells", "fills", "vertical", "horizontal", "border_width",
                      "horizontal_colors", "vertical_colors", "border_ink"):
            self.assertEqual(getattr(item, field), getattr(saved, field))
        pdf = path.with_suffix(".pdf")
        write_pdf(pdf, pages)
        document = PdfDocument(pdf)
        self.assertIn("Input", document._pdf.get_page(0).get_text())
        image = document.render(0, max_edge=1000)
        self.assertEqual(pixel(image, 250, 175), "#ffdd00")
        self.assertEqual(pixel(image, 150, 225), "#123456")
        self.assertEqual(pixel(image, 200, 175), "#008855")
        self.assertIn(pixel(image, 99, 125), ("#ff7f7f", "#ff8080"))
        self.assertIn(pixel(image, 350, 225), ("#7f7fff", "#8080ff"))

    def test_old_and_damaged_styles(self):
        path = self.save(self.item)
        with ZipFile(path) as archive:
            data = json.loads(archive.read("lesson.json"))
        table = data["pages"][0]["items"][0]
        for key in ("fills", "horizontal", "vertical", "border_width", "horizontal_colors", "vertical_colors", "border_ink"):
            table.pop(key, None)

        def rewrite():
            with ZipFile(path, "w") as archive:
                archive.writestr("lesson.json", json.dumps(data))

        rewrite()
        pages, _ = load_project(path)
        old, = visible_page_items(pages[0][2])
        self.assertEqual(old.background(0, 0), self.item.background(0, 0))
        self.assertEqual((old.border_size(), old.line_size(0, 0)), (1, 1))
        for key, value in (("fills", ["#ff0000"]), ("fills", ["#ff0000888"]*9),
                           ("horizontal_colors", ["#ff0000"]), ("vertical_colors", ["#1234zz"]*6),
                           ("border_ink", "#abcdef2"),
                           ("horizontal", [1]*5), ("vertical", [True]*6), ("vertical", [-1]*6),
                           ("border_width", 9), ("border_width", None)):
            with self.subTest(key=key, value=value):
                table[key] = value
                rewrite()
                with self.assertRaises(ValueError):
                    load_project(path)
                del table[key]
