"""Pixel regressions for brush-erased ink that is moved with the pointer."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, Stroke, visible_ink
from selection import GroupChange, InkPlacement, Transform


def render(*strokes, coverage=False):
    image = cairo.ImageSurface(cairo.FORMAT_ARGB32, 240, 180)
    cr = cairo.Context(image)
    for stroke in strokes:
        BoardCanvas._paint_ink(cr, (0, 0, 240, 180), stroke, coverage=coverage)
    image.flush()
    return image


def pixel(image, x, y):
    offset = y * image.get_stride() + x * 4
    return int.from_bytes(image.get_data()[offset:offset + 4], sys.byteorder)


class SelectionInkTests(unittest.TestCase):
    def setUp(self):
        self.pen = Stroke((0.2, 0.5, 0.8), 0.06, [(0.13, 0.42), (0.83, 0.42)], opacity=0.75, tip=(0.83, 0.42))
        self.eraser = Stroke((0, 0, 0), 0.16, [(0.55, 0.2), (0.55, 0.75)], eraser=True)
        self.masked = replace(self.pen, cuts=(self.eraser,))

    def test_transformed_stroke_retains_original_erasure(self):
        sequential = render(self.pen, self.eraser)
        attached = render(self.masked)
        for a, b in zip(bytes(sequential.get_data()), bytes(attached.get_data())):
            self.assertLessEqual(abs(a - b), 1)

    def test_horizontal_resize_stretches_the_brush_and_its_erased_gap(self):
        transform = Transform(scale_x=0.5, dx=0.1)
        moved = transform.stroke(self.pen, (transform.stroke(self.eraser),))
        image = render(moved)
        # Compare against the original silhouette under the same Cairo transform.
        expected = cairo.ImageSurface(cairo.FORMAT_ARGB32, 240, 180)
        cr = cairo.Context(expected)
        cr.translate(24, 0)
        cr.scale(0.5, 1)
        BoardCanvas._paint_ink(cr, (0, 0, 240, 180), self.masked)
        expected.flush()
        for actual, wanted in zip(bytes(image.get_data()), bytes(expected.get_data())):
            self.assertLessEqual(abs(actual - wanted), 1)

    def test_gap_excludes_hits_and_preserves_underlying_stroke(self):
        background_ink = replace(self.eraser, eraser=False, rgb=(1, 0, 0))
        self.assertEqual(pixel(render(self.masked, coverage=True), 132, 76), 0)
        self.assertEqual(pixel(render(background_ink, self.masked), 132, 76), 0xffff0000)

    def test_repeated_moves_preserve_other_strokes_and_their_order(self):
        lower = replace(self.pen, rgb=(1, 0, 0))
        upper = replace(self.pen, rgb=(0, 1, 0))
        first = replace(self.masked, width=0.08)
        second = replace(first, width=0.04)
        history = [lower, self.pen, upper, self.eraser,
                   GroupChange((InkPlacement(self.pen, first, self.pen),), ()),
                   GroupChange((InkPlacement(first, second, first),), ())]
        self.assertEqual(visible_ink(history), [lower, second, upper, self.eraser])
        self.assertEqual(visible_ink(history[:-1]), [lower, first, upper, self.eraser])

    def test_original_page_clip_moves_with_stroke(self):
        clipped = render(replace(self.pen, clip=(0.0, 0.0, 0.5, 1.0)))
        self.assertNotEqual(pixel(clipped, 72, 76), 0)
        self.assertEqual(pixel(clipped, 138, 76), 0)


if __name__ == "__main__":
    unittest.main()
