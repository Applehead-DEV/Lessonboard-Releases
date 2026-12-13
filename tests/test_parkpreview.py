"""Park previews use only the parked content, independently of page zoom."""
from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from pageitems import CodeItem, ImageItem, PageAddition, ShapeItem, TableItem
from parkpreview import preview


def pixel(surface, x=72, y=43):
    surface.flush()
    i = surface.get_stride()*y + x*4
    return int.from_bytes(surface.get_data()[i:i+4], sys.byteorder)


class ParkPreviewTests(unittest.TestCase):
    def setUp(self):
        self.board = SimpleNamespace(_geometry=lambda: (-123, 77, 1000, 500), code_positions={})
        self.shape = ShapeItem("square", (.5, .5), .4, .2, (1, 0, 0), .002, 1, fill=(1, 0, 0, 1))

    def draw(self, items=(), ink=(), order=()):
        group = SimpleNamespace(content=PageAddition(items, ink, order))
        result = preview(self.board, group)
        self.assertEqual((result.get_width(), result.get_height()), (144, 86))
        return result

    def test_centered_appearance_independent_of_pan_and_zoom(self):
        a = self.draw((self.shape,))
        self.assertEqual(pixel(a), 0xffff0000)
        self.assertEqual(pixel(a, 1), 0)
        self.assertEqual(pixel(a, 6), 0xffff0000)
        self.assertEqual(pixel(a, 72, 5), 0)
        self.board._geometry = lambda: (-1800, -900, 5000, 2500)
        b = self.draw((self.shape,))
        self.assertEqual(bytes(a.get_data()), bytes(b.get_data()))

    def test_crop_and_detached_snapshot(self):
        image = cairo.ImageSurface(cairo.FORMAT_ARGB32, 3, 1)
        cr = cairo.Context(image)
        cr.set_source_rgb(1, 0, 0)
        cr.paint()
        cr.set_source_rgb(0, 1, 0)
        cr.rectangle(1, 0, 1, 1)
        cr.fill()
        item = ImageItem(image, (.2, .2), .2, crop=(1, 0, 2, 1))
        result = self.draw((item,))
        cr.set_source_rgb(0, 0, 1)
        cr.paint()
        for x in (34, 72, 109):
            self.assertEqual(pixel(result, x), 0xff00ff00)
        self.assertEqual(pixel(self.draw((item,))), 0xff0000ff)

    def test_layers_and_erased_ink(self):
        pen = Stroke((0, 0, 1), .04, [(.35, .5), (.65, .5)])
        cut = Stroke((0, 0, 0), .05, [(.5, .4), (.5, .6)], eraser=True)
        self.assertEqual(pixel(self.draw((self.shape,), (pen,))), 0xff0000ff)
        self.assertEqual(pixel(self.draw((self.shape,), (pen,), (1, 0))), 0xffff0000)
        result = self.draw((self.shape,), (pen, cut))
        self.assertEqual(pixel(result), 0xffff0000)
        self.assertEqual(pixel(result, 45), 0xff0000ff)
        ink = self.draw(ink=(replace(pen, cuts=(cut,)),))
        self.assertEqual(pixel(ink), 0)
        self.assertEqual(pixel(ink, 45), 0xff0000ff)
        self.assertEqual(pixel(self.draw(ink=(cut,))), 0)

    def test_scrolled_code_and_unchanged_pan(self):
        def geometry():
            self.board._pan = (0, 0)
            return 0, 0, 900, 500
        self.board._geometry = geometry
        self.board._pan = (-42, 20)
        code = CodeItem("print(1)\n"*6 + "longer_name = 100\n"*8, (.3, .1), 900, max_height=100)
        top = self.draw((code,))
        self.board.code_positions[code.key] = 170
        scrolled = self.draw((code,))
        self.assertNotEqual(bytes(top.get_data()), bytes(scrolled.get_data()))
        self.assertEqual(self.board._pan, (-42, 20))
        self.assertEqual(self.board.code_positions, {code.key: 170})

    def test_cropped_table(self):
        table = TableItem((.2, .2), .4, .1, (("", ""),))
        table = table.styled(None, fill="#ff0000").styled((0, 1, 0, 1), fill="#0000ff")
        table = replace(table, crop=(1, 0, 2, 1))
        result = self.draw((table,))
        self.assertEqual(pixel(result, 24), 0xff0000ff)
        self.assertEqual(pixel(result, 112), 0xff0000ff)
