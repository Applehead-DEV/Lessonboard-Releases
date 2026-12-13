"""Comparison pins preserve the chosen layers, without flattening the original."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from lessonboard import LessonWindow
from pageitems import CodeItem, ImageItem, ShapeItem, WebItem
from pincode import selection_frame


def pixel(surface, x=.5, y=.5):
    i = int(y*surface.get_height())*surface.get_stride() + int(x*surface.get_width())*4
    return int.from_bytes(surface.get_data()[i:i+4], sys.byteorder)


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class GroupPinTests(unittest.TestCase):
    def setUp(self):
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("pointer")
        self.b = self.w.board
        self.b._geometry = lambda: (0, 0, 1000, 600)
        self.b._size = lambda: (1000, 600)
        self.shape = ShapeItem("square", (.25, .5), .25, .2, (1, 0, 0), .004, 1, fill=(1, 0, 0, 1))
        self.pen = Stroke((0, 0, 1), .02, [(.15, .5), (.35, .5)])
        self.cut = Stroke((0, 0, 0), .04, [(.25, .3), (.25, .7)], eraser=True)

    def test_group_captures_only_members_and_keeps_erasures(self):
        unrelated = replace(self.shape, key=object(), fill=(0, 1, 0, 1))
        self.b.insert_items((self.shape,), (self.pen, self.cut))
        self.b.insert_items((unrelated,), (replace(self.pen, rgb=(0, 1, 0)),))
        self.b._selection.select((self.shape, self.pen))
        self.assertFalse(self.w.pins.can_pin_selection())
        self.assertTrue(self.b.group_selection())
        group = self.b.selected_objects
        self.assertTrue(self.w.code_pin.get_visible())
        self.w.code_pin.clicked()
        pin = self.b.visible_items()[-1]
        self.assertIs(type(pin), ImageItem)
        self.assertIsNone(pin.group_id)
        self.assertEqual(pixel(pin.surface), 0xffff0000)
        self.assertEqual(pixel(pin.surface, .25), 0xff0000ff)
        self.assertEqual(group, self.b.selected_objects)
        self.w.undo()
        self.assertNotIn(pin, self.b.visible_items())
        self.w.redo()
        self.assertIn(pin, self.b.visible_items())
        self.b._selection.select(group)
        self.assertTrue(self.b.ungroup_selection())
        self.assertEqual(pixel(pin.surface, .25), 0xff0000ff)

    def test_graph_pin_includes_ink_and_no_background(self):
        self.b.insert_items((), (self.pen, self.cut))
        for kind in ("quadrant", "axes"):
            graph = replace(self.shape, key=object(), kind=kind, fill=None)
            self.b.insert_items((graph,))
            self.assertTrue(self.w.pins.can_pin_selection())
            self.w.pin_action.clicked()
            pin = self.b.visible_items()[-1]
            self.assertIs(type(pin), ImageItem)
            self.assertEqual(pixel(pin.surface, .25, .25), 0)
            self.assertEqual(pixel(pin.surface, .25), 0xff0000ff if kind == "quadrant" else 0xffff0000)
            self.assertEqual(pixel(pin.surface), 0 if kind == "quadrant" else 0xffff0000)
            self.w.undo()
            self.w.undo()

    def test_graph_pin_captures_labels_and_other_objects_in_layer_order(self):
        from pageitems import TextItem, TableItem
        for kind in ("quadrant", "axes"):
            graph = replace(self.shape, key=object(), kind=kind, fill=None)
            self.b.insert_items((graph,))
            def capture():
                self.b._selection.select((graph,))
                return bytes(selection_frame(self.b)[1].get_data())
            original = capture()
            self.b.insert_items((TextItem("y = 3x", "#000000", 18, (.16, .39), 1000),))
            labeled = capture()
            self.assertNotEqual(original, labeled)
            self.b.insert_items((TableItem((.3, .53), .15, .1, (("x", "3"),)),))
            with_table = capture()
            self.assertNotEqual(labeled, with_table)
            self.b.insert_items((replace(self.shape, key=object(), pos=(.75, .5)),))
            self.assertEqual(capture(), with_table)
            self.w.add_blank_page()

    def test_graph_pin_masks_crossing_objects_and_respects_group_crops(self):
        from math import pi
        graph = replace(self.shape, kind="axes", fill=None, angle=pi/4)
        cover = replace(self.shape, key=object(), width=.5, height=.5,
                        group_id="b"*32, group_clip=(.25, 0, .5, 1))
        self.b.insert_items((graph, cover))
        self.b._selection.select((graph,))
        _, frame = selection_frame(self.b)
        self.assertEqual(pixel(frame, .98, .02), 0)
        self.assertEqual(pixel(frame, .65, .45), 0xffff0000)
        self.assertEqual(pixel(frame, .35, .45), 0)

    def test_rotated_graph_excludes_ink_outside_its_actual_frame(self):
        from math import pi
        graph = replace(self.shape, kind="axes", fill=None, angle=pi/4)
        unrelated = replace(self.pen, points=[(.13, .30), (.15, .30)])
        self.b.insert_items((graph,))
        expected = bytes(selection_frame(self.b)[1].get_data())
        self.b.insert_items((), (unrelated,))
        self.b._selection.select((graph,))
        self.assertEqual(expected, bytes(selection_frame(self.b)[1].get_data()))
        self.b.insert_items((), (replace(unrelated, points=[(.2, .43), (.25, .43)]),))
        self.b._selection.select((graph,))
        self.assertNotEqual(expected, bytes(selection_frame(self.b)[1].get_data()))

    def test_group_cropped_image_scrolled_code_and_budget(self):
        original = cairo.ImageSurface(cairo.FORMAT_RGB24, 10, 10)
        cr = cairo.Context(original)
        cr.set_source_rgb(0, 1, 0)
        cr.paint()
        cr.set_source_rgb(1, 0, 0)
        cr.rectangle(0, 0, 5, 10)
        cr.fill()
        image = ImageItem(original, (.1, .1), .1, crop=(5, 0, 10, 10))
        code = CodeItem("x = 1\n"*6 + "longer_name = 100\n"*12, (.24, .1), 1000,
                        width=160, max_height=100, language="plain")
        self.b.insert_items((image, code))
        self.assertTrue(self.b.group_selection())
        _, frame = selection_frame(self.b)
        self.assertEqual(pixel(frame, .01), 0xff00ff00)
        self.b.code_positions[code.key] = 170
        _, next_frame = selection_frame(self.b)
        self.assertNotEqual(frame.get_data(), next_frame.get_data())
        self.assertEqual(self.b.code_positions[code.key], 170)
        self.b._geometry = lambda: (0, 0, 10000, 6000)
        _, enlarged = selection_frame(self.b)
        self.assertLessEqual(enlarged.get_width()*enlarged.get_height(), 3_600_000)

    def test_group_crop_frames_pin_clipboard_and_parked_preview(self):
        from boardclipboard import SelectionSnapshot
        from parkpreview import preview

        clip = (.2, .2, .1, .2)
        image = cairo.ImageSurface(cairo.FORMAT_RGB24, 20, 20)
        cr = cairo.Context(image)
        cr.set_source_rgb(1, 0, 0)
        cr.paint()
        cr.set_source_rgb(0, 1, 0)
        cr.rectangle(10, 0, 10, 20)
        cr.fill()
        item = ImageItem(image, (.1, .2), .2, group_id="a"*32, group_clip=clip)
        mark = replace(self.pen, group_id=item.group_id, group_clip=clip)
        self.b.insert_items((item,), (mark,))
        rect, frame = selection_frame(self.b)
        self.assertEqual(rect, (200, 120, 100, 120))
        self.assertEqual(pixel(frame), 0xff00ff00)
        pixels = SelectionSnapshot(self.b).image(self.b)
        self.assertEqual(pixels.get_pixels()[pixels.get_rowstride()*50 + 3], 0)
        self.b.parking.park("left", .5)
        tile = preview(self.b, self.b.parking.groups()[0])
        self.assertEqual(pixel(tile), 0xff00ff00)
        self.assertEqual(pixel(tile, .14), 0)

    def test_live_browser_waits_for_a_fresh_frame_and_rejects_late_reply(self):
        blank = cairo.ImageSurface(cairo.FORMAT_RGB24, 10, 10)
        fresh = cairo.ImageSurface(cairo.FORMAT_RGB24, 10, 10)
        cr = cairo.Context(fresh)
        cr.set_source_rgb(0, 1, 0)
        cr.paint()
        web = WebItem(blank, (.1, .2), .2, layout_width=200, layout_height=200)
        self.b.insert_items((web,), (self.pen,))
        self.assertTrue(self.b.group_selection())
        tab = Mock(disposed=False, failed=False, generation=1)
        tab.page.return_value = self.w.pages[0]
        editor = self.w.calculator
        with (patch.dict(editor.tabs, {web.key: tab}), patch.object(editor, "playback", {tab}),
              patch.object(self.w.pins, "_place") as placed):
            self.w.pins.pin()
            self.w.pins.pin()
            self.assertEqual(tab.web.snapshot.call_count, 1)
            tab.web.snapshot.call_args.args[0](fresh)
            self.assertEqual(pixel(placed.call_args.args[1], .2, .2), 0xff00ff00)
            self.w.pins.pin()
            tab.generation += 1
            tab.web.snapshot.call_args.args[0](fresh)
            self.assertEqual(placed.call_count, 1)
            self.assertIsNone(self.w.pins.cancel_capture)
            tab.web.mute.assert_not_called()
