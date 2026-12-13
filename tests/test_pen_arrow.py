"""Freehand arrows use the same coverage for drawing, selection and erasing."""
from dataclasses import replace
from math import dist
from pathlib import Path
import sys
import unittest

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, Stroke, visible_ink
from inkfragments import brush_erase
from lineitem import head_size
from selection import Transform, stroke_box


GEOMETRY = (0, 0, 400, 240)


def render(*strokes):
    image = cairo.ImageSurface(cairo.FORMAT_A8, 400, 240)
    cr = cairo.Context(image)
    for stroke in strokes:
        BoardCanvas._paint_ink(cr, GEOMETRY, stroke)
    return bytes(image.get_data())


class PenArrowTests(unittest.TestCase):
    def setUp(self):
        self.pen = Stroke((0, 0, 0), .025, [(.15, .5), (.8, .5)], opacity=.5, end_arrow=True)

    def test_tip_and_wings_share_one_opacity_and_selection_bounds(self):
        pixels = render(self.pen)
        self.assertEqual(max(pixels), 128)
        self.assertEqual(pixels[120*400+289], 128)
        self.assertEqual(pixels[130*400+292], 128)  # wing beyond the shaft
        self.assertFalse(pixels[120*400+320])     # no rounded cap past the tip
        left, top, right, bottom = stroke_box(self.pen, GEOMETRY)
        self.assertAlmostEqual(top, 105)
        self.assertAlmostEqual(bottom, 135)
        self.assertLessEqual(left, 55)
        self.assertGreaterEqual(right, 320)
        bounds = BoardCanvas._ink_bounds(self.pen, GEOMETRY)
        self.assertLess(bounds[1], top)
        self.assertGreater(bounds[3], bottom)
        self.assertEqual(self.pen.points, [(.15, .5), (.8, .5)])

    def test_bend_with_duplicate_samples_uses_release_point_and_page_aspect(self):
        stroke = replace(self.pen, points=[(.1, .4), (.8, .4), (.8, .5), (.8, .5)], tip=(.8, .52))
        count, base, (a, tip, b) = stroke.arrowhead(.6)
        self.assertEqual(count, 1)
        self.assertEqual(tip, stroke.tip)
        screen = lambda point: BoardCanvas._screen(point, GEOMETRY)
        self.assertAlmostEqual(dist(screen(base), screen(tip)), head_size(280, 10, 'end'))
        self.assertAlmostEqual(dist(screen(a), screen(b)), 30)
        self.assertAlmostEqual(base[1], .4)
        self.assertGreater(base[0], .77)
        self.assertTrue(any(render(stroke)))

    def test_short_strokes_shrink_the_head_and_taps_stay_dots(self):
        short = replace(self.pen, points=[(.48, .5)], tip=(.5, .5))
        count, base, _ = short.arrowhead(.6)
        self.assertEqual(count, 0)
        self.assertEqual(base, short.points[0])
        self.assertTrue(any(render(short)))
        dot = replace(short, tip=short.points[0])
        self.assertIsNone(dot.arrowhead(.6))
        self.assertEqual(render(dot), render(replace(dot, end_arrow=False)))

    def test_brush_split_and_group_crop_do_not_reveal_erased_ink(self):
        cut = Stroke((0, 0, 0), .05, [(.5, .3), (.5, .7)], eraser=True)
        erase = brush_erase([self.pen], cut, GEOMETRY, BoardCanvas._paint_ink)
        self.assertEqual(len(erase.replacements[0][1]), 2)
        self.assertEqual(render(*visible_ink([self.pen, erase])), render(self.pen, cut))
        self.assertEqual(render(replace(self.pen, cuts=(cut,))), render(self.pen, cut))
        clipped = replace(self.pen, group_clip=(0, 0, .72, 1))
        pixels = render(clipped)
        self.assertTrue(pixels[120*400+280])
        self.assertFalse(pixels[130*400+292])

    def test_flips_and_nonuniform_scaling_transform_head_with_brush(self):
        stroke = replace(self.pen, points=[(.2, .3), (.6, .5), (.6, .6)])
        for transform in (Transform(-1, 1, 1, 0), Transform(1, -1, 0, 1), Transform(.5, 1.2)):
            moved = transform.stroke(stroke)
            self.assertTrue(moved.end_arrow)
            expected = sorted(transform.point(pt) for pt in stroke.arrowhead(.6)[2])
            for point, target in zip(sorted(moved.arrowhead(.6)[2]), expected):
                self.assertAlmostEqual(dist(point, target), 0.)
