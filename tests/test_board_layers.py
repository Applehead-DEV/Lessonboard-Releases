"""The on-screen stack, pointer and erasers must agree after edits."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boardclipboard import SelectionSnapshot
from canvas import BoardCanvas, Stroke, visible_layers, visible_ink
from lineitem import LineItem
from pageitems import CalculatorItem, ImageItem, ItemChange, PageAddition


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class BoardLayerTests(unittest.TestCase):
    def setUp(self):
        self.board = b = BoardCanvas(lambda: None)
        self.addCleanup(b.destroy)
        b._size = lambda: (400, 300)
        self.history = []
        paper = cairo.ImageSurface(cairo.FORMAT_RGB24, 400, 300)
        b.set_page(paper, self.history)
        b._geometry = lambda: (0, 0, 400, 300)
        self.red = Stroke((1, 0, 0), .06, [(.1, .5), (.9, .5)])
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, 200, 150)
        pen = cairo.Context(image)
        pen.set_source_rgb(0, 0, 1)
        pen.paint()
        self.image = CalculatorItem(image, (.25, .25), .5)

    def color(self, x=200, y=150):
        output = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
        self.board._draw(self.board, cairo.Context(output))
        pos = y * output.get_stride() + x*4
        return int.from_bytes(output.get_data()[pos:pos+4], sys.byteorder) & 0xffffff

    def test_calculator_above_early_ink_and_below_new_ink(self):
        b = self.board
        self.history.extend((self.red, ItemChange(None, self.image)))
        self.assertEqual(self.color(), 0x0000ff)
        self.assertIs(b._selection.hit_at(200, 150), self.image)
        green = replace(self.red, rgb=(0, 1, 0))
        self.history.append(green)
        b.refresh_ink(green)
        self.assertEqual(self.color(), 0x00ff00)
        b._selection.select((self.image,))
        self.assertTrue(b.move_layer("front"))
        self.assertEqual(self.color(), 0x0000ff)
        self.assertIs(b._selection.hit_at(200, 150), self.image)
        self.assertTrue(b.move_layer("back"))
        self.assertEqual(self.color(), 0x00ff00)
        b._selection.select((self.red,))
        self.assertTrue(b.move_layer("front"))
        self.assertIs(b._selection.hit_at(200, 150), self.red)
        self.assertEqual(self.color(), 0xff0000)

    def test_brush_reaches_ink_behind_object_without_erasing_image(self):
        b = self.board
        self.history.extend((self.red, ItemChange(None, self.image)))
        self.assertEqual(self.color(70), 0xff0000)
        b.set_eraser(True, 16)
        b._begin(None, 70, 100)
        b._end(None, 0, 100)
        self.assertEqual(self.color(70), 0)
        self.assertEqual(self.color(), 0x0000ff)
        self.assertEqual(len(visible_layers(self.history)), 3)
        self.assertIs(visible_layers(self.history)[-1], self.image)
        b.refresh_ink(self.history.pop())
        self.assertEqual(self.color(70), 0xff0000)

    def test_split_then_remove_first_fragment_and_undo(self):
        b = self.board
        line = LineItem((.1, .5), (.8, 0), .015, (0, 1, 0), 1, "both")
        self.history.extend((ItemChange(None, line), ItemChange(None, self.image)))
        b.set_eraser(True, 16)
        b._begin(None, 200, 80)
        b._end(None, 0, 140)
        first, second, image = b.visible_items()
        self.assertEqual((first.style, second.style), ("end", "end"))
        self.assertIs(image, self.image)
        self.assertFalse(visible_ink(self.history))
        b.set_eraser(True, 14, "stroke")
        b._begin(None, 75, 150)
        b._end(None, 0, 0)
        self.assertEqual(b.visible_items(), (second, image))
        b.refresh_ink(self.history.pop())
        self.assertEqual(b.visible_items(), (first, second, image))
        b.refresh_ink(self.history.pop())
        self.assertEqual(b.visible_items(), (line, image))

    def test_clipboard_and_orientation_keep_relative_order(self):
        b = self.board
        self.history.extend((self.red, ItemChange(None, self.image)))
        b._selection.select((self.red, self.image))
        SelectionSnapshot(b).duplicate(b)
        copied = visible_layers(self.history)[2:]
        self.assertIsInstance(copied[0], Stroke)
        self.assertIs(type(copied[1]), ImageItem)
        change = b.orientation_change((400, 300), (300, 400))
        self.assertEqual([type(obj) for obj in visible_layers([change])],
                         [Stroke, CalculatorItem, Stroke, ImageItem])
