"""Groups remain one selection through pointer gestures and mixed transforms."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from lessonboard import LessonWindow
from pageitems import CodeItem, ImageItem, LineItem, ShapeItem, TableItem, TextItem, WebItem
from selection import TransformPlan
from textlayer import handles
from imagecrop import ImageCrop


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class GroupGestureTests(unittest.TestCase):
    group = "a" * 32

    def setUp(self):
        self.window = w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("pointer")
        self.board = w.board
        self.geometry = self.board._geometry()
        self.sel = self.board._selection
        self.table = TableItem((.22, .25), .1, .07, (("A", "B"),), group_id=self.group)
        self.shape = ShapeItem("square", (.44, .42), .06, .06, (1, 0, 0), .005, 1, group_id=self.group)
        self.ink = Stroke((1, 0, 0), .01, [(.35, .3), (.35, .48)], group_id=self.group)

    def center(self, item):
        x, y, w, h = item.rect(self.geometry)
        return x+w/2, y+h/2

    def test_tap_marquee_shift_and_context_selection(self):
        extra = replace(self.shape, key=object(), pos=(.62, .5), group_id=None)
        members = {self.table, self.shape, self.ink}
        self.board.insert_items([self.table, self.shape, extra], [self.ink])
        self.board.clear_selection()
        self.sel.begin(*self.center(self.table), shift=False, touch=True)
        self.sel.end(0, 0)
        self.assertEqual(self.sel.objects, members)
        self.assertTrue(self.sel.grouped())
        self.assertIsNone(self.board.table_range)
        for target, expected in ((extra, members | {extra}), (self.shape, {extra}),
                                 (self.table, members | {extra}), (extra, members)):
            self.sel.begin(*self.center(target), shift=True)
            self.sel.end(0, 0)
            self.assertEqual(self.sel.objects, expected)
            self.assertEqual(self.sel.grouped(), expected == members)
        self.board.clear_selection()
        x, y, _, _ = self.table.rect(self.geometry)
        self.sel.begin(x-15, y-15, shift=False)
        self.sel.end(25, 25)
        self.assertEqual(self.sel.objects, members)
        self.sel.select([self.ink])
        self.assertEqual(self.sel.objects, members)

    def test_table_drag_from_deselected_group_moves_all_and_restores(self):
        self.board.insert_items([self.table, self.shape], [self.ink])
        original = self.sel.objects
        self.board.clear_selection()
        self.sel.begin(*self.center(self.table), shift=False, touch=True)
        self.sel.end(42, 33)
        self.assertIsNone(self.board.table_range)
        self.assertTrue(self.sel.grouped())
        moved = self.sel.objects
        _, _, pw, ph = self.geometry
        for new in moved:
            old = next(x for x in original if type(x) is type(new))
            start, end = ((old.points[0], new.points[0]) if isinstance(new, Stroke)
                          else (old.pos, new.pos))
            self.assertAlmostEqual((end[0]-start[0])*pw, 42)
            self.assertAlmostEqual((end[1]-start[1])*ph, 33)
        self.window.undo()
        self.assertEqual(self.sel.objects, original)
        self.window.redo()
        self.assertEqual(self.sel.objects, moved)

    def test_ungroup_allows_an_immediate_double_click_on_a_member(self):
        self.board.insert_items([self.table, self.shape])
        self.assertTrue(self.board.ungroup_selection())
        self.assertEqual(len(self.sel.objects), 2)
        x, y, w, h = self.table.rect(self.geometry)
        for _ in range(2):
            self.board._begin(None, x+w/4, y+h/2)
            self.board._end(None, 0, 0)
        self.assertIsInstance(self.window.tables.item, TableItem)
        self.assertIsNone(self.window.tables.item.group_id)

    def test_corner_scales_group_proportionally_and_preserves_layout(self):
        line = LineItem((.24, .5), (.1, 0), .005, (0, 0, 0), 1, "both", group_id=self.group)
        code = CodeItem("x = 4", (.4, .24), 1000, width=120, group_id=self.group)
        text = TextItem("Title", "#123456", 16, (.22, .13), 1000, group_id=self.group)
        originals = [self.table, self.shape, line, code, text]
        self.board.insert_items(originals, [self.ink])
        x, y, w, h = self.sel.rect()
        self.assertTrue(self.sel.side_handles())
        self.assertTrue(self.sel.vertical_handles())
        self.sel.begin(x+w, y+h, shift=False)
        self.sel.end(.5*w, .5*h)
        self.assertTrue(self.sel.grouped())
        for old, new in zip(originals, self.board.visible_items()):
            self.assertIs(old.key, new.key)
            l, t, width, height = old.rect(self.geometry)
            expected = (x+(l-x)*1.5, y+(t-y)*1.5, width*1.5, height*1.5)
            for value, target in zip(new.rect(self.geometry), expected):
                self.assertAlmostEqual(value, target)
            if isinstance(old, (ShapeItem, LineItem)):
                self.assertAlmostEqual(new.line, old.line*1.5)
        ink, = self.board._visible_operations(False)
        self.assertAlmostEqual(ink.width, self.ink.width*1.5)

    def crop_at(self, edge):
        x, y, u, v = dict(ImageCrop(self.board.crop_target).bars(self.geometry))[edge]
        self.board._begin(None, (x+u)/2, (y+v)/2)
        self.assertEqual(self.board.crop.action, edge)

    def test_crop_each_side_preview_restore_cancel_and_history(self):
        b = self.board
        b.insert_items([self.table, self.shape], [self.ink])
        initial = b.selected_objects
        baseline = self.sel.rect()
        for edge, dx, dy in (("n", 0, 18), ("w", 18, 0), ("s", 0, -18), ("e", -18, 0)):
            with self.subTest(edge=edge):
                self.crop_at(edge)
                b._move(None, dx, dy)
                self.assertEqual(b.selected_objects, initial)
                self.assertAlmostEqual(b.selection_rect()[2], baseline[2]-abs(dx))
                self.assertAlmostEqual(b.selection_rect()[3], baseline[3]-abs(dy))
                b._end(None, dx, dy)
                clipped = b.selected_objects
                self.assertEqual(len({item.group_clip for item in clipped}), 1)
                self.assertTrue(all(item.group_clip for item in clipped))
                self.window.undo()
                self.assertEqual(b.selected_objects, initial)
                self.window.redo()
                self.assertEqual(b.selected_objects, clipped)
                self.crop_at(edge)
                b._move(None, -dx, -dy)
                b.finish_crop(False)
                self.assertIsNone(self.sel.preview())
                self.assertEqual(b.selected_objects, clipped)
                self.crop_at(edge)
                b._end(None, -2*dx, -2*dy)
                self.assertTrue(all(item.group_clip is None for item in b.selected_objects))
                self.assertEqual(self.sel.rect(), baseline)
                initial = b.selected_objects

    def test_mixed_group_edge_grips_preserve_opposite_edge(self):
        pixels = cairo.ImageSurface(cairo.FORMAT_ARGB32, 80, 40)
        items = [self.table, self.shape,
                 ImageItem(pixels, (.24, .3), .08, crop=(2, 2, 42, 30), group_id=self.group),
                 WebItem(pixels, (.32, .24), .08, group_id=self.group)]
        self.board.insert_items(items, [self.ink])
        x, y, w, h = rect = self.sel.rect()
        for edge, hx, hy in handles(rect, vertical=True):
            if len(edge) > 1:
                continue
            with self.subTest(edge=edge):
                dx, dy = {"e": (32, 0), "w": (-32, 0), "n": (0, -32), "s": (0, 32)}[edge]
                self.board._begin(None, hx, hy)
                self.assertIsNone(self.board.crop)
                self.assertEqual(self.sel.drag.action, edge)
                self.board._end(None, dx, dy)
                target = x+min(0, dx), y+min(0, dy), w+abs(dx), h+abs(dy)
                for actual, expected in zip(self.sel.rect(), target):
                    self.assertAlmostEqual(actual, expected)
                for old, new in zip(items, self.board.visible_items()):
                    self.assertIs(old.key, new.key)
                    old_w, old_h = old.rect(self.geometry)[2:]
                    new_w, new_h = new.rect(self.geometry)[2:]
                    self.assertAlmostEqual(new_w/old_w, target[2]/w)
                    self.assertAlmostEqual(new_h/old_h, target[3]/h)
                    if isinstance(old, ImageItem):
                        self.assertEqual(new.crop, old.crop)
                self.window.undo()
                self.assertEqual(rect, self.sel.rect())

    def test_cropped_group_can_move_scale_flip_and_expand_afterwards(self):
        b = self.board
        b.insert_items([self.table, self.shape], [self.ink])
        self.crop_at("w")
        b._end(None, 20, 0)
        x, y, w, h = self.sel.rect()
        self.sel.begin(x+w/2, y+h/2, shift=False)
        self.sel.end(20, 0)
        self.assertAlmostEqual(self.sel.rect()[0], x+20)
        self.sel.begin(x+20+w, y+h/2, shift=False, touch=True)
        self.sel.end(w*.5, 0)
        self.assertAlmostEqual(self.sel.rect()[2], w*1.5)
        self.assertTrue(b.flip_selection(True))
        self.assertAlmostEqual(self.sel.rect()[2], w*1.5)
        self.assertEqual(len({obj.group_clip for obj in b.selected_objects}), 1)
        self.crop_at("e")
        b._end(None, 100, 0)
        self.assertAlmostEqual(self.sel.rect()[2], (w+20)*1.5)
        self.assertTrue(all(obj.group_clip is None for obj in b.selected_objects))

    def test_group_vertical_resize_with_two_code_blocks(self):
        items = [CodeItem("n = 2", (x, .24), 1000, width=120, group_id=self.group) for x in (.2, .5)]
        self.board.insert_items(items)
        x, y, w, h = self.sel.rect()
        self.board._begin(None, x+w/2, y+h)
        self.board._end(None, 0, 30)
        self.assertAlmostEqual(self.sel.rect()[3], h+30, delta=1)
        self.board._begin(None, x+w/2, y+h+30)
        self.board._end(None, 0, -30-h/2)
        self.assertAlmostEqual(self.sel.rect()[3], h/2, delta=1)
        self.assertAlmostEqual(self.sel.rect()[2], w)
        self.assertEqual([item.key for item in self.board.visible_items()], [i.key for i in items])

    def test_mixed_flip_moves_readable_frames_and_mirrors_only_still_image(self):
        pixels = cairo.ImageSurface(cairo.FORMAT_ARGB32, 80, 40)
        items = [self.table,
                 TextItem("Label", "#000000", 12, (.28, .22), 1000, group_id=self.group),
                 CodeItem("x\n"*90, (.26, .2), 1000, width=120, max_height=50, group_id=self.group),
                 WebItem(pixels, (.32, .24), .08, group_id=self.group),
                 ImageItem(pixels, (.32, .24), .08, group_id=self.group)]
        self.board.insert_items(items)
        plan = TransformPlan(self.board, self.sel.objects)
        for axis in (0, 1):
            rect = self.sel.rect()
            flip = plan.edge_flip(rect, self.geometry, axis == 0)
            pivot = rect[axis] + rect[axis+2]
            for old, new in plan.apply(flip).items:
                original = old.rect(self.geometry)
                target = new.rect(self.geometry)
                self.assertAlmostEqual(target[axis], 2*pivot-original[axis]-original[axis+2])
                self.assertAlmostEqual(target[1-axis], original[1-axis])
                self.assertEqual(target[2:], original[2:])
                if isinstance(old, ImageItem):
                    self.assertEqual((new.flip_x, new.flip_y),
                                     (False, False) if isinstance(old, WebItem) else (axis == 0, axis == 1))
                else:
                    self.assertEqual(getattr(new, "text", None), getattr(old, "text", None))
