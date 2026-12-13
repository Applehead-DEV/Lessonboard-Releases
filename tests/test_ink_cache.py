"""Compare optimized screen ink against an unconditional replay of the page."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, Stroke, visible_ink
from inkfragments import BrushErase
from pageitems import PageAddition, TableItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class InkCacheTests(unittest.TestCase):
    def setUp(self):
        self.board = BoardCanvas(lambda: None)
        self.addCleanup(self.board.destroy)
        self.board._size = lambda: (480, 320)
        self.strokes = []
        self.board.set_page(cairo.ImageSurface(cairo.FORMAT_RGB24, 16, 9), self.strokes)
        self.crossing = Stroke((.2, .3, .8), .036, [(.2, .31), (.43, .62), (.53, .4), (.8, .75)], .57)
        self.far = Stroke((0, .2, .7), .01, [(.04, .02), (.1, .2)])
        self.eraser = Stroke((0, 0, 0), .02, [(.45, .27), (.45, .72)], eraser=True)

    def assert_exact(self):
        board = self.board
        board._ensure_cache()
        actual = board._cache
        expected = cairo.ImageSurface(cairo.FORMAT_ARGB32, actual.get_width(), actual.get_height())
        expected.set_device_scale(*actual.get_device_scale())
        cr = cairo.Context(expected)
        for stroke in visible_ink(self.strokes):
            BoardCanvas._paint_ink(cr, board._geometry(), stroke)
        self.assertTrue(bytes(actual.get_data()) == bytes(expected.get_data()))

    def test_zoom_skips_hidden_strokes_and_keeps_brush_extent_and_tip(self):
        board = self.board
        board.set_zoom(5)
        x, y, w, h = board._geometry()
        # A center just outside the screen can still paint inside it.
        edge = Stroke((1, 0, 0), .005, [(.5, (-9 - y) / h)], brush_aspect=3)
        tip = Stroke((0, 1, 0), .003, [(.05, .5), (.09, .52)], tip=(.55, .51))
        self.strokes.extend([self.far, edge, tip, self.crossing])
        with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
            self.assert_exact()
            self.assertEqual([call.args[2] for call in paint.call_args_list], [edge, tip, self.crossing])
        self.strokes.remove(self.far)
        board.refresh_ink(self.far)
        self.assert_exact()

    def test_single_stroke_undo_redo_replays_only_neighbors(self):
        board = self.board
        pen = Stroke((.9, 0, .7), .023, [(.42, .5), (.49, .51)], opacity=.48)
        self.strokes.extend([self.far, self.crossing, self.eraser, pen])
        for density in (1, 1.375, 2):
            with self.subTest(density=density), patch.object(board, "_view_spec", return_value=(480, 320, density)):
                self.assert_exact()
                original = board._cache
                with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
                    board.refresh_ink(self.strokes.pop())
                    self.assertIs(board._cache, original)
                    self.assert_exact()
                    self.assertEqual([call.args[2] for call in paint.call_args_list],
                                     [self.crossing, self.eraser])
                self.strokes.append(pen)
                board.refresh_ink(pen)
                self.assertIs(board._cache, original)
                self.assert_exact()

    def test_group_drag_reuses_ink_and_matches_full_replay(self):
        board = self.board
        selection = board._selection
        group = "a" * 32
        table = TableItem((.3, .3), .2, .18, (("A", "B"),), group_id=group)
        below = Stroke((.2, .5, .6), .02, [(.27, .37), (.42, .55)], .5, group_id=group, end_arrow=True)
        above = Stroke((.9, .1, .7), .03, [(.36, .52), (.44, .58)], .7, group_id=group)
        self.strokes.extend([self.far, PageAddition((table,), (below, above), (1, 0, 2)), self.crossing])
        selection.select([table])
        x, y, w, h = table.rect(board._geometry())

        def pixels():
            board._ensure_cache()
            return [bytes(layer.get_data()) for layer in (board._cache, board._under[table.key])]

        def compare():
            actual = pixels()
            board._cache = None
            self.assertTrue(actual == pixels())

        with patch.object(board, "_view_spec", return_value=(480, 320, 1.375)):
            for cancel in (True, False):
                board._ensure_cache()
                original = board._cache
                selection.begin(x+w/2, y+h/2, shift=False)
                self.assertEqual(selection.drag.action, "group")
                selection.move(20, 12)
                selection.move(30, 13)  # Two events within a single frame.
                with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
                    board._ensure_cache()
                    self.assertIs(board._cache, original)
                    self.assertNotIn(self.far, [call.args[2] for call in paint.call_args_list])
                compare()
                for dx in (-25, 0, 18):
                    selection.move(dx, 0)
                    compare()
                if cancel:
                    selection.cancel()
                else:
                    selection.end(500, 30)  # Release beyond the page between frames.
                compare()

    def test_unsupported_history_and_resized_view_rebuild_cache(self):
        board = self.board
        self.strokes.extend([self.crossing, BrushErase(self.eraser, ())])
        self.assert_exact()
        board.refresh_ink(self.strokes.pop())
        self.assertIsNone(board._cache)
        self.assert_exact()
        board._size = lambda: (510, 328)
        board.refresh_ink(self.strokes.pop())
        self.assertIsNone(board._cache)
        self.assert_exact()
        board.set_zoom(2)
        self.strokes.append(self.crossing)
        board.refresh_ink(self.crossing)
        self.assertIsNone(board._cache)
        self.assert_exact()
