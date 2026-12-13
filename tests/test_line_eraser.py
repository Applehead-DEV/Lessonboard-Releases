"""Swept eraser contact and editable, page-relative line fragments."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from lineitem import LineItem


class LineEraserTests(unittest.TestCase):
    geo = (0, 0, 1000, 600)
    arrow = LineItem((.1, .5), (.8, 0), .01, (.3, .6, .9), .42, "both")

    def brush(self, *points, width=.04):
        return Stroke((0, 0, 0), width, list(points), eraser=True)

    def assert_points(self, line, first, second):
        for actual, expected in zip(line.endpoints(self.geo), (first, second)):
            for a, b in zip(actual, expected):
                self.assertAlmostEqual(a, b)

    def test_swept_eraser_obeys_arrowhead_silhouette_and_flat_caps(self):
        line = replace(self.arrow, style="plain")
        self.assertTrue(line.hit_sweep((400, 0), (400, 600), 1, self.geo))
        self.assertTrue(line.hit_sweep((200, 306), (500, 306), 2, self.geo))
        self.assertFalse(line.hit_sweep((200, 308), (500, 308), 2, self.geo))
        self.assertFalse(line.hit_sweep((97, 300), (97, 300), 2, self.geo))
        self.assertEqual(self.arrow.dimensions(self.geo)[2], 30)
        for x in (126, 874):
            self.assertTrue(self.arrow.hit_sweep((x, 312), (x, 312), 1, self.geo))
            self.assertFalse(line.hit_sweep((x, 312), (x, 312), 1, self.geo))
        self.assertFalse(self.arrow.hit_sweep((134, 316), (134, 316), 1, self.geo))
        self.assertFalse(self.arrow.hit_sweep((898, 315), (899, 315), 1, self.geo))
        self.assertTrue(self.arrow.hit_sweep((850, 315), (940, 315), 1, self.geo))
        invisible = replace(self.arrow, opacity=0)
        self.assertFalse(invisible.hit_sweep((200, 0), (200, 600), 2, self.geo))

    def test_double_arrow_splits_into_opposing_single_arrows(self):
        cut = self.brush((.5, .05), (.5, .95))
        a, b = self.arrow.erase_brush(cut, self.geo)
        self.assert_points(a, (480, 300), (100, 300))
        self.assert_points(b, (520, 300), (900, 300))
        self.assertIs(a.key, self.arrow.key)
        self.assertIsNot(a.key, b.key)
        for piece in (a, b):
            self.assertEqual(piece.style, "end")
            self.assertEqual(piece.line, self.arrow.line)
            self.assertEqual(piece.rgb, self.arrow.rgb)
            self.assertEqual(piece.opacity, self.arrow.opacity)
        self.assertEqual(self.arrow.erase_brush(cut, (-120, 215, 3000, 1800))[0].pos, a.pos)

    def test_tip_hit_only_removes_that_head(self):
        cut = self.brush((.874, .518), width=.004)
        piece, = self.arrow.erase_brush(cut, self.geo)
        self.assert_points(piece, (870, 300), (100, 300))
        self.assertEqual(piece.style, "end")
        short = replace(self.arrow, vector=(.03, 0), style="end")
        self.assertEqual(short.erase_brush(self.brush((.115, .5)), self.geo), ())

    def test_multiple_cuts_and_overlap(self):
        line = replace(self.arrow, style="end")
        cut = self.brush((.65, .2), (.65, .8), (.3, .8), (.3, .2), (.3, .8))
        a, b, c = line.erase_brush(cut, self.geo)
        self.assertEqual((a.style, b.style, c.style), ("plain", "plain", "end"))
        self.assert_points(a, (100, 300), (280, 300))
        self.assert_points(b, (320, 300), (630, 300))
        self.assert_points(c, (670, 300), (900, 300))
        self.assertEqual(len({a.key, b.key, c.key}), 3)
        self.assertEqual(line.erase_brush(self.brush((0, .5), (1, .5)), self.geo), ())
        self.assertEqual(line.erase_brush(self.brush((.5, .8)), self.geo), (line,))

    def test_diagonal_tap_preserves_direction_and_page_aspect(self):
        line = replace(self.arrow, pos=(.3, .25), vector=(.4, .3), style="plain")
        a, b = line.erase_brush(self.brush((.5, .5)), self.geo)
        self.assert_points(a, (300, 150), (484, 288))
        self.assert_points(b, (516, 312), (700, 450))
