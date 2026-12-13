"""Mirror the visible selection without flattening data or reversing live controls."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from boardclipboard import SelectionSnapshot
from canvas import Stroke, visible_layers
from imagecrop import ImageCrop
from lessonboard import LessonWindow
from lessonfiles import lesson_snapshot
from pageitems import CalculatorItem, CodeItem, ImageItem, LineItem, ShapeItem, TableItem, TextItem, WebItem
from projectfile import load_project, save_project


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class FlipTests(unittest.TestCase):
    def setUp(self):
        self.w = w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("pointer")
        self.b = w.board
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 60, 40)
        self.image = ImageItem(self.surface, (.2, .3), .2, crop=(10, 0, 50, 40))

    def test_flip_controls_respect_object_type(self):
        b = self.b
        code = CodeItem("print(1)\n"*50, (.2, .2), 900, width=120, max_height=65)
        b.code_positions[code.key] = 80.
        table = TableItem((.2, .2), .24, .1, (("A", "B"), ("1", "2")), crop=(1, 0, 2, 2))
        for obj in (code, table, WebItem(self.surface, (.2, .3), .2, crop=(10, 0, 50, 40)),
                    CalculatorItem(self.surface, (.2, .3), .2)):
            with self.subTest(item=type(obj).__name__):
                b.insert_items([obj])
                if obj is table:
                    b.set_table_range((0, 1, 0, 1))
                self.assertEqual(b.selected_objects, {obj})
                self.assertFalse(b.can_flip_selection())
                for horizontal, control in zip((True, False), self.w.flip_buttons):
                    self.assertFalse(control.get_visible())
                    self.assertFalse(b.flip_selection(horizontal))
                    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                    event.keyval = Gdk.KEY_h if horizontal else Gdk.KEY_v
                    event.state = Gdk.ModifierType.SHIFT_MASK
                    self.w.key_press(self.w, event)
                    self.assertEqual(b.selected_objects, {obj})
                b.insert_items([ImageItem(self.surface, (.42, .3), .2)])
                self.assertTrue(all(c.get_visible() for c in self.w.flip_buttons))
                b._selection.select([obj])
                self.assertFalse(any(c.get_visible() for c in self.w.flip_buttons))

        label = TextItem("Hi", "#000000", 16, (.2, .2), 900)
        b.insert_items([label])
        for axis, control in enumerate(self.w.flip_buttons):
            self.assertTrue(control.get_visible())
            self.assertFalse(control.get_label())
            self.assertIn("Flip", control.get_tooltip_text())
            before = b.selection_rect()
            control.clicked()
            after = b.selection_rect()
            self.assertAlmostEqual(after[axis], before[axis]+before[axis+2])
            self.assertAlmostEqual(after[1-axis], before[1-axis])
            moved, = b.selected_objects
            self.assertIs(moved.key, label.key)
            self.assertEqual(moved.text, label.text)
            self.w.undo()
            self.assertEqual(b.selected_objects, {label})

    def test_mixed_selection_mirrors_image_and_keeps_text_upright_without_grouping(self):
        b = self.b
        label = TextItem("North", "#000000", 16, (.12, .2), 900)
        b.insert_items([label, self.image])
        self.assertTrue(b.flip_selection(True))
        moved, mirrored = b.visible_items()
        self.assertGreater(moved.pos[0], mirrored.pos[0])
        self.assertEqual(moved.text, label.text)
        self.assertTrue(mirrored.flip_x)
        self.assertFalse(b.is_grouped_selection())
        self.w.undo()
        self.assertEqual(b.visible_items(), (label, self.image))

    def test_no_flips_during_editing_or_without_selection(self):
        b = self.b
        self.assertFalse(b.flip_selection(True))
        code = CodeItem("x", (.2, .2), 900)
        b.insert_items([code])
        b.editing_code = code
        self.assertFalse(b.flip_selection(False))
        b.editing_code = None
        self.assertEqual(b.selected_objects, {code})
        text = TextItem("Title", "#000000", 16, (.2, .2), 900)
        b.insert_items([text])
        b.editing_text = True
        self.assertFalse(b.flip_selection(True))
        b.editing_text = False
        self.assertEqual(b.selected_objects, {text})

    def test_edge_flip_prefers_right_and_down_then_uses_opposite_side(self):
        from dataclasses import replace
        from unittest.mock import patch
        b = self.b
        ox, oy, pw, ph = b._geometry()
        with patch.object(b.parking, "bounds", return_value=(ox+.25*pw, oy+.25*ph, .5*pw, .5*ph)):
            for start, end in ((.3, .4), (.65, .55)):
                item = replace(self.image, pos=(start, start), width=.1)
                b.insert_items([item])
                self.assertTrue(b.flip_selection(True))
                self.assertAlmostEqual(b.selected_image.pos[0], end)
                self.assertEqual(b.selected_image.pos[1], start)
                height = item.rect(b._geometry())[3] / ph
                self.assertTrue(b.flip_selection(False))
                self.assertAlmostEqual(b.selected_image.pos[1], start + (height if start < .5 else -height))
                self.w.undo()
                self.w.undo()
                self.assertIs(b.selected_image, item)

    def test_graph_flips_keep_axes_fixed(self):
        from math import pi
        from shapes import rotate
        b = self.b
        geo = b._geometry()

        def origin(item):
            left, top, width, height = item.axis_geometry(geo)
            x, y = ((left, top+height) if item.kind == "quadrant"
                    else (left+width/2, top+height/2))
            u, v = rotate(-x if item.flip_x else x, -y if item.flip_y else y, item.angle)
            cx, cy = item.center(geo)
            return cx+u, cy+v

        for kind in ("quadrant", "axes"):
            for angle, crop in ((0, None), (.17*pi, (0, .15, .75, 1))):
                graph = ShapeItem(kind, (.49, .43), .11, .075, (0, 0, 0), .004, 1,
                                  angle=angle, crop=crop)
                b.insert_items([graph])
                for axis in (0, 0, 1, 1, 0, 1, 0, 1):
                    self.w.flip_buttons[axis].clicked()
                    current = b.selected_shape
                    for expected, actual in zip(origin(graph), origin(current)):
                        self.assertAlmostEqual(actual, expected)
                    self.assertEqual((current.crop, current.angle), (crop, angle))
                self.assertEqual(current.pos, graph.pos)
                self.assertFalse(current.flip_x or current.flip_y)
                if not angle and kind == "quadrant":
                    b.flip_selection(True)
                    self.assertAlmostEqual(b.selected_shape.pos[0], graph.pos[0]-graph.width)
                    b.flip_selection(False)
                    self.assertAlmostEqual(b.selected_shape.pos[1], graph.pos[1]+graph.height*geo[2]/geo[3])

    def test_repeated_flips_do_not_walk(self):
        b = self.b
        shape = ShapeItem("right", (.26, .3), .09, .07, (0,0,0), .004, 1, angle=.23)
        line = LineItem((.24, .38), (.07, .015), .004, (0,0,0), 1, "end")
        label = TextItem("North", "#000000", 16, (.16, .22), 900)
        pen = Stroke((1,0,0), .006, [(.2,.23), (.25,.3)])
        for obj in (shape, line, self.image, label, pen, None):
            with self.subTest(item=type(obj).__name__):
                if obj is None:
                    b._selection.select(visible_layers(b._strokes))
                    self.assertTrue(b.group_selection())
                elif obj is pen:
                    b.insert_items([], [obj])
                else:
                    b.insert_items([obj])
                start = b.selection_rect()
                for horizontal in (True, False, True, False, True, True, False, False):
                    self.assertTrue(b.flip_selection(horizontal))
                for actual, expected in zip(b.selection_rect(), start):
                    self.assertAlmostEqual(actual, expected)
                self.w.undo()
                self.assertNotAlmostEqual(b.selection_rect()[1], start[1])
                self.w.redo()
                self.assertAlmostEqual(b.selection_rect()[1], start[1])

    def test_quadrant_tip_stays_inside_the_page(self):
        b = self.b
        shape = ShapeItem("quadrant", (.325, .4), .45, .12, (0, 0, 0), .006, 1)
        b.insert_items([shape])
        b.flip_selection(True)
        x, _, width, _ = b.selection_rect()
        left, _, pw, _ = b.parking.bounds()
        self.assertAlmostEqual(x - shape.outline_padding*b._geometry()[2], left)
        self.assertTrue(b.selected_shape.flip_x)
        b.flip_selection(True)
        self.assertEqual(b.selected_shape.pos, shape.pos)
        self.w.undo()
        self.assertTrue(b.selected_shape.flip_x)
        self.w.redo()
        self.assertEqual(b.selected_shape.pos, shape.pos)

    def test_group_shortcuts_and_history(self):
        b = self.b
        shape = ShapeItem("quadrant", (.3, .3), .1, .1, (0, 0, 0), .004, 1, angle=.4)
        arrow = LineItem((.6, .5), (.1, .03), .004, (0, 0, 0), 1, "end")
        b.insert_items([shape, arrow])
        before = b.selection_rect()
        for key in (Gdk.KEY_h, Gdk.KEY_v):
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval, event.state = key, Gdk.ModifierType.SHIFT_MASK
            self.assertTrue(self.w.key_press(self.w, event))
            changed, line = visible_layers(b._strokes)
            self.assertTrue(changed.flip_x)
            self.assertEqual(changed.flip_y, key == Gdk.KEY_v)
            self.assertEqual(changed.angle, -.4 if key == Gdk.KEY_h else .4)
            self.assertGreater(changed.pos[0], line.pos[0])
            self.assertEqual(line.vector, (-.1, .03 if key == Gdk.KEY_h else -.03))
            x, y, w, h = b.selection_rect()
            self.assertAlmostEqual(w, before[2])
            self.assertAlmostEqual(h, before[3])
            left, top, width, height = b.parking.bounds()
            # This wide group has no free side. Keep it flush to the page.
            self.assertAlmostEqual(x+w + shape.outline_padding*b._geometry()[2], left+width)
            self.assertAlmostEqual(y, before[1] + (0 if key == Gdk.KEY_h else before[3]))
        self.w.undo()
        self.assertFalse(b.visible_items()[0].flip_y)
        self.w.undo()
        self.assertEqual(b.visible_items(), (shape, arrow))
        self.w.redo()
        self.assertTrue(b.visible_items()[0].flip_x)

    def test_ink_reflects_erasures_and_clips(self):
        cut = Stroke((0, 0, 0), .02, [(.21, .3)], eraser=True)
        pen = Stroke((1, 0, 0), .01, [(.2, .3), (.4, .5)], sample_scale=2, brush_aspect=.7,
                     cuts=(cut,), fragment_clips=(((.19,.29,.25,.4),),))
        self.b.insert_items([], [pen])
        for control in self.w.flip_buttons:
            control.clicked()
        mark, = self.b.selected_objects
        self.assertEqual((mark.width, mark.sample_scale, mark.brush_aspect), (.01, 2, .7))
        self.assertAlmostEqual(mark.cuts[0].points[0][0], .60)
        self.assertAlmostEqual(mark.points[0][1], .70 + pen.width*pen.brush_aspect*self.b._geometry()[2]/self.b._geometry()[3])
        for x, y, r, bottom in (mark.clip, mark.fragment_clips[0][0]):
            self.assertGreater(r, x)
            self.assertGreater(bottom, y)
        self.assertAlmostEqual(mark.fragment_clips[0][0][0], .56)

    def test_crop_clipboard_preview_export_and_reopen(self):
        from pdfexport import _paint_crop
        from parkpreview import _image
        cr = cairo.Context(self.surface)
        cr.set_source_rgb(1, 0, 0)
        cr.paint()
        cr.set_source_rgb(0, 0, 1)
        cr.rectangle(30, 20, 20, 20)
        cr.fill()
        self.b.insert_items([self.image])
        for control in self.w.flip_buttons:
            control.clicked()
        item = self.b.selected_image
        self.assertIs(item.surface, self.surface)
        pixels = SelectionSnapshot(self.b).image(self.b)
        self.assertEqual(tuple(pixels.get_pixels()[:3]), (0, 0, 255))
        with TemporaryDirectory() as folder:
            path = Path(folder)/"flipped.lb"
            save_project(path, lesson_snapshot(self.w), 0)
            pages, _ = load_project(path)
            item, = visible_layers(pages[0][2])
        self.assertEqual(item.crop, self.image.crop)
        self.assertTrue(item.flip_x and item.flip_y)
        geometry = 0, 0, 200, 200
        for paint in (_paint_crop, _image, lambda c, i, g: i.paint(c, g)):
            target = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
            paint(cairo.Context(target), item, geometry)
            x, y, _, _ = item.rect(geometry)
            corner = Gdk.pixbuf_get_from_surface(target, round(x)+5, round(y)+5, 1, 1)
            self.assertEqual(tuple(corner.get_pixels()[:3]), (0, 0, 255))
        crop = ImageCrop(item)
        crop.drag_start, crop.action = item, "w"
        crop.move(geometry, 5, 0)
        self.assertEqual(crop.draft.crop, (10, 0, 45, 40))
        crop.move(geometry, -10, 0)
        self.assertEqual(crop.draft.crop, (10, 0, 60, 40))
