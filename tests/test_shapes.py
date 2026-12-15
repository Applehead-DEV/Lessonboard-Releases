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
            if kind == "quadrant":
                self.assertFalse(shape.contains(*shape.center(geo), geo))
                self.assertTrue(shape.contains(*shape.handles(geo)["sw"], geo))
            else:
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

    def test_open_axis_paths_mirror_and_paint_as_one_stroke(self):
        import cairo
        geo = 0, 0, 400, 300
        for kind in ("quadrant", "axes"):
            item = ShapeItem(kind, (.5, .5), .3, .2, (1, 0, 0), .015, .5)
            mirrored = item.transformed("e", (260, 150), -240, 0, geo, False)
            self.assertTrue(mirrored.flip_x)
            for shape in (item, mirrored):
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
                shape.paint(cairo.Context(surface), geo)
                x, y = shape.center(geo)
                ax = x if kind == "axes" else x + (60 if shape.flip_x else -60)
                ay = y if kind == "axes" else y+40
                for px, py, hit in ((ax, ay, True), (ax, y-20, True),
                                    (x+25, ay, True), (x+28, y-20, False)):
                    self.assertEqual(shape.contains(px, py, geo), hit)
                    start = int(py)*surface.get_stride()+int(px)*4
                    pixel = int.from_bytes(surface.get_data()[start:start+4], sys.byteorder)
                    self.assertEqual(pixel, 0x80800000 if hit else 0)

    def test_graph_heads_scale_together_without_distorting(self):
        import cairo
        from dataclasses import replace
        geo = (0, 0, 500, 500)
        for kind in ("quadrant", "axes"):
            item = ShapeItem(kind, (.5, .5), .24, .24, (1, 0, 0), .008, 1)
            self.assertAlmostEqual(item.axis_head()*500, 12)
            self.assertLess(replace(item, width=.12, height=.12).axis_head(), item.axis_head())
            self.assertGreater(replace(item, width=.48, height=.48).axis_head(), item.axis_head())
            cropped = item.crop_edge(geo, "e", -30, 0)
            self.assertAlmostEqual(cropped.axis_head(), item.axis_head())
            for w, h in ((.24, .24), (.6, .24), (.24, .6)):
                shape = replace(item, width=w, height=h)
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 500)
                shape.paint(cairo.Context(surface), geo)
                x, y, width, height = shape.rect(geo)
                ax, ay = (250, 250) if kind == "axes" else (x, y+height)
                tips = [(x+width, ay, -1, 0), (ax, y, 0, 1)]
                if kind == "axes":
                    tips.extend([(x, ay, 1, 0), (ax, y+height, 0, -1)])
                for tx, ty, dx, dy in tips:
                    # At 10 pixels from the tip the head spans 10 pixels.
                    # At 14 pixels only the 4-pixel shaft should remain.
                    for along, across, inside in ((10, 3, True), (10, 7, False), (14, 4, False)):
                        px = int(tx + dx*along + dy*across)
                        py = int(ty + dy*along + dx*across)
                        offset = py*surface.get_stride() + px*4
                        self.assertEqual(any(surface.get_data()[offset:offset+4]), inside)

    def test_crop_handles_follow_rotation_and_flip(self):
        from imagecrop import ImageCrop
        geo = (0, 0, 1000, 700)
        for kind in ("quadrant", "axes"):
            for flipped in (False, True):
                shape = ShapeItem(kind, (.5, .5), .3, .24, (0, 0, 0), .004, 1,
                                  angle=pi/4, flip_x=flipped, flip_y=flipped)
                for edge, (dx, dy) in (("w", (55, 0)), ("e", (-55, 0)),
                                       ("n", (0, 55)), ("s", (0, -55))):
                    crop = ImageCrop(shape)
                    x, y, u, v = dict(crop.bars(geo))[edge]
                    self.assertTrue(crop.begin(geo, (x+u)/2, (y+v)/2, radius=16))
                    self.assertEqual(crop.action, edge)
                    crop.move(geo, *rotate(dx, dy, shape.angle))
                    self.assertIsNotNone(crop.draft.crop)
                    restored = crop.draft.crop_edge(geo, edge, *rotate(-2*dx, -2*dy, shape.angle))
                    self.assertIsNone(restored.crop)
                    for a, b in zip(restored.rect(geo), shape.rect(geo)):
                        self.assertAlmostEqual(a, b)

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
    def test_outline_width_per_shape_after_tool_switch_and_restart(self):
        import os
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from lessonboard import LessonWindow

        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=folder))

        def place(w, kind):
            w.shape_choices[kind].clicked()
            x, y, width, height = w.board._geometry()
            w.board._begin(None, x + width/2, y + height/2)
            w.board._end(None, 0, 0)
            return w.board.selected_shape.line * width

        widths = {kind: i + 7 for i, kind in enumerate(SHAPES)}
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.brush_size.set_value(3)
        for kind, width in widths.items():
            self.assertAlmostEqual(place(w, kind), 3)
            w.width_button.set_active(True)
            spin = w.width_button.get_popover().get_child().get_children()[0]
            spin.set_value(width)
            w.width_button.set_active(False)
            w.select_tool("pen")
            self.assertEqual(w.board._width, 3)
            self.assertAlmostEqual(place(w, kind), width, msg=kind)
        w.destroy()

        reopened = LessonWindow(None)
        self.addCleanup(reopened.destroy)
        reopened.add_blank_page()
        reopened.brush_size.set_value(5)
        reopened.board.set_zoom(2)
        for kind, width in widths.items():
            self.assertAlmostEqual(place(reopened, kind), width, msg=kind)
        reopened.select_tool("line")
        self.assertEqual(reopened.board._width, 5)

    def test_shape_colors_after_restart(self):
        import os
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from colorpicker import rgba, color_hex
        from lessonboard import LessonWindow, Gdk
        from shapes import AXES

        def place(w, kind):
            w.shape_choices[kind].clicked()
            x, y, pw, ph = w.board._geometry()
            w.board._begin(None, x+pw/2, y+ph/2)
            w.board._end(None, 0, 0)
            return w.board.selected_shape

        def pick(w, index, value, response=Gtk.ResponseType.OK):
            w.shape_colors[index].clicked()
            w.color_dialog.chooser.set_rgba(rgba(value))
            w.color_dialog.response(response)

        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=directory))
        colors = {}
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        pen = w.prefs.ink
        for i, kind in enumerate(SHAPES):
            item = place(w, kind)
            self.assertIsNone(item.fill)
            outline = f"#ab56{i:02x}80"
            fill = None if kind in AXES else f"#1234{i:02x}90"
            colors[kind] = outline, fill
            pick(w, 0, outline)
            if fill:
                pick(w, 1, fill)
            pick(w, 0, "#ff0000", Gtk.ResponseType.CANCEL)
        self.assertEqual(pen, w.prefs.ink)
        w.destroy()
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        for kind, (outline, fill) in colors.items():
            item = place(w, kind)
            self.assertEqual(color_hex(Gdk.RGBA(*item.rgb, item.opacity)), outline)
            self.assertEqual(color_hex(Gdk.RGBA(*item.fill)) if item.fill else None, fill)
        place(w, "equilateral")
        w.shape_colors[1].clicked()
        buttons = w.color_dialog.get_widget_for_response(Gtk.ResponseType.OK).get_parent()
        next(c for c in buttons if c.get_label() == "No fill").clicked()
        self.assertIsNone(w.board.selected_shape.fill)
        w.destroy()
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        self.assertIsNone(place(w, "equilateral").fill)
        self.assertIsNotNone(place(w, "right").fill)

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
        grid = w.shape_button.get_popover().get_child()
        for index, (kind, name) in enumerate(SHAPES.items()):
            w.shape_button.set_active(True)
            choice = w.shape_choices[kind]
            self.assertIs(choice, grid.get_child_at(index % 3, index // 3))
            self.assertIsInstance(choice.get_child(), Gtk.Image)
            self.assertEqual(choice.get_accessible().get_name(), name)
            self.assertEqual(choice.get_tooltip_text(), w.shortcut_hint(kind, name))
            choice.clicked()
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
