"""Object identity and coverage after cutting an ink stroke."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, RemovedStrokes, Stroke, visible_ink
from inkfragments import brush_erase, connected_regions
from selection import Transform

GEOMETRY = (0, 0, 400, 240)


def cut(x, start=.2, end=.8):
    return Stroke((0, 0, 0), .06, [(x, start), (x, end)], eraser=True)


def erase(history, brush):
    return brush_erase(visible_ink(history), brush, GEOMETRY, BoardCanvas._paint_ink)


def render(strokes):
    surface = cairo.ImageSurface(cairo.FORMAT_A8, 400, 240)
    cr = cairo.Context(surface)
    for stroke in strokes:
        BoardCanvas._paint_ink(cr, GEOMETRY, stroke)
    return bytes(surface.get_data())


class BrushFragmentTests(unittest.TestCase):
    def setUp(self):
        self.pen = Stroke((0, 0, 0), .04, [(.1, .5), (.9, .5)], tip=(.9, .5), opacity=.65)

    def test_crosscut_keeps_appearance_and_each_side_can_be_deleted(self):
        brush = cut(.5)
        op = erase([self.pen], brush)
        left, right = op.replacements[0][1]
        history = [self.pen, op]
        self.assertEqual(visible_ink(history), [left, right, brush])
        self.assertEqual(render(visible_ink(history)), render([self.pen, brush]))
        self.assertEqual(visible_ink(history + [RemovedStrokes({left})]), [right, brush])
        self.assertEqual(visible_ink(history[:-1]), [self.pen])
        self.assertLess(left.clip[2], right.clip[0])

    def test_second_cut_only_splits_its_target_and_preserves_stack(self):
        upper = replace(self.pen, rgb=(1, 0, 0))
        history = [self.pen, upper]
        first = erase(history, cut(.5))
        history.append(first)
        lower_left, lower_right, upper_left, upper_right, _ = visible_ink(history)
        again = erase(history, cut(.24))
        self.assertEqual({p for p, _ in again.replacements}, {lower_left, upper_left})
        history.append(again)
        pens = [s for s in visible_ink(history) if not s.eraser]
        self.assertEqual((pens[2], pens[5]), (lower_right, upper_right))
        self.assertEqual(len(set(pens)), 6)

    def test_graze_keeps_identity_and_full_erase_removes_the_mark(self):
        self.assertEqual(erase([self.pen], cut(.5, .45, .45)).replacements, ())
        broad = Stroke((0, 0, 0), .2, self.pen.points, eraser=True)
        self.assertEqual(erase([self.pen], broad).replacements, ((self.pen, ()),))

    def test_component_inside_another_bounding_box_stays_independent(self):
        # A closed rectangular loop with a connected inward tail. Cut the tail.
        points = [(.1,.1), (.85,.1), (.85,.85), (.1,.85), (.1,.1), (.5,.5)]
        ring = replace(self.pen, points=points, tip=points[-1], sample_scale=.0025)
        brush = cut(.3,.26,.35)
        op = erase([ring], brush)
        outer, inner = op.replacements[0][1]
        self.assertTrue(outer.fragment_clips)
        sample = slice(120 * 400 + 197, 120 * 400 + 203)
        self.assertFalse(any(render([outer, brush])[sample]))
        self.assertTrue(any(render([inner, brush])[sample]))
        moved = Transform(dx=.05).stroke(outer)
        self.assertTrue(moved.fragment_clips)
        self.assertAlmostEqual(moved.fragment_clips[0][0][0], outer.fragment_clips[0][0][0] + .05)

    def test_diagonal_pixel_contact_is_connected(self):
        surface = cairo.ImageSurface(cairo.FORMAT_A8, 3, 2)
        cr = cairo.Context(surface)
        cr.rectangle(0, 0, 1, 1)
        cr.rectangle(1, 1, 1, 1)
        cr.fill()
        self.assertEqual(len(connected_regions(surface)), 1)
