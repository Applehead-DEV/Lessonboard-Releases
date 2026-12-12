"""Shape creation, rotated resizing, and board history."""
from math import hypot, pi, sqrt
from pathlib import Path
import sys
import unittest

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shapes import SHAPES, ShapeItem, rotate


class ShapeGeometryTests(unittest.TestCase):
    def test_shape_proportions_and_hits_on_portrait_page(self):
        geo = (20, 40, 300, 700)
        for kind in SHAPES:
            shape = ShapeItem.at_point(kind, (90, 90), geo, (0, 0, 0), 3, 1)
            _, _, width, height = shape.rect(geo)
            self.assertAlmostEqual(height/width, {"equilateral": sqrt(3)/2, "arrow": .5}.get(kind, 1))
            self.assertTrue(shape.contains(*shape.center(geo), geo))

    def test_placement_keeps_each_shape_inside_page_at_edges(self):
        geo = (10, 20, 600, 400)
        for kind in SHAPES:
            shape = ShapeItem.at_point(kind, (610, 420), geo, (0, 0, 0), 2, 1)
            x, y, width, height = shape.rect(geo)
            self.assertAlmostEqual(x + width, 610)
            self.assertAlmostEqual(y + height, 420)

    def test_rotated_handle_crossings_reflect_about_opposite_handle(self):
        geo = (10, 20, 600, 400)
        shape = ShapeItem("right", (.45, .5), .2, .15, (0, 0, 0), .01, 1, pi/3)
        handles = shape.handles(geo)
        for action, dx, dy, fixed, after, flips in (
                ("e", -180, 0, "w", "e", (True, False)),
                ("s", 0, -150, "n", "s", (False, True)),
                ("se", -240, -180, "nw", "se", (True, True))):
            delta = rotate(dx, dy, shape.angle)
            moved = shape.transformed(action, handles[action], *delta, geo, False)
            self.assertEqual((moved.flip_x, moved.flip_y), flips)
            self.assertAlmostEqual(moved.angle, shape.angle)
            for before, actual in zip(handles[fixed], moved.handles(geo)[after]):
                self.assertAlmostEqual(actual, before)
            if action == "se":
                self.assertAlmostEqual(moved.width/moved.height, shape.width/shape.height)

    def test_rotated_stretch_leaves_opposite_handle_fixed(self):
        geo = (30, 80, 850, 600)
        shape = ShapeItem("square", (.4, .5), .2, .2, (0, 0, 0), .01, 1, pi/4)
        handles = shape.handles(geo)
        for action, opposite in (("e", "w"), ("n", "s"), ("sw", "ne")):
            dx, dy = rotate(32, -7, shape.angle)
            moved = shape.transformed(action, handles[action], dx, dy, geo, False)
            for original, after in zip(handles[opposite], moved.handles(geo)[opposite]):
                self.assertAlmostEqual(original, after)
            if action == "sw":
                self.assertAlmostEqual(moved.width/moved.height, shape.width/shape.height)


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class ShapeWindowTests(unittest.TestCase):
    def test_picker_drag_transform_and_history(self):
        from lessonboard import LessonWindow

        from unittest.mock import patch

        w = LessonWindow(None)
        save = patch.object(w.prefs, "save")
        save.start()
        self.addCleanup(save.stop)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        board = w.board
        geo = board._geometry()
        x, y = geo[0] + 60, geo[1] + 60
        for kind in SHAPES:
            w.shape_button.set_active(True)
            w.shape_choices[kind].clicked()
            board._begin(None, x, y)
            board._move(None, 120, 60)
            board._end(None, 0, 0)
            self.assertEqual(w.tool, "shape")
            board._begin(None, x, y)
            board._end(None, 0, 0)
            shape, = board.selected_objects
            self.assertEqual(w.tool, "pointer")
            self.assertEqual(shape.kind, kind)
        w.board.snap_rotation = True
        cx, cy = shape.center(geo)
        hx, hy = shape.handles(geo)["rotate"]
        dy = hypot(hx-cx, hy-cy)
        board._begin(None, hx, hy)
        board._end(None, dy, dy)
        turned, = board.selected_objects
        self.assertAlmostEqual(turned.angle, pi/2)
        w.undo()
        self.assertIn(shape, board.visible_items())
        w.redo()
        self.assertIn(turned, board.visible_items())
        w.clear_ink()
        self.assertFalse(board.visible_items())
        w.undo()
        self.assertIn(turned, board.visible_items())
