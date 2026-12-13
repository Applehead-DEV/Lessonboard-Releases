"""End-to-end page history, edge gestures and selection-only deletion."""
from pathlib import Path
import sys
import unittest

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke, visible_layers
from lessonboard import LessonWindow
from shapes import ShapeItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class ParkingTests(unittest.TestCase):
    def setUp(self):
        w = self.w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("pointer")
        self.b = w.board
        self.park = w.board.parking
        self.item = ShapeItem("circle", (.45, .45), .18, .18, (0, 0, 0), .005, 1)
        self.b.insert_items([self.item])
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def drag(self, end, cancel=False):
        b = self.b
        x, y = self.item.center(b._geometry())
        dx, dy = end[0]-x, end[1]-y
        b._selection.begin(x, y, False)
        b._selection.move(dx, dy)
        self.assertTrue(b.trash.active)
        if cancel:
            b._selection.cancel()
        else:
            b._selection.end(dx, dy)
        self.assertFalse(b.trash.active)
        self.assertIsNone(self.park.target)

    def test_preview_follows_pointer_past_edge_without_committing(self):
        b = self.b
        geo = b._geometry()
        x, y = self.item.center(geo)
        l, t, width, height = self.park.bounds()
        for px, py in ((l-18, y), (l+width+18, y), (x, t-18), (x, t+height+18)):
            b._selection.begin(x, y, False)
            b._selection.move(px-x, py-y)
            moved = b._selection.preview().items[0][1]
            mx, my = moved.center(geo)
            self.assertAlmostEqual(mx, px)
            self.assertAlmostEqual(my, py)
            self.assertEqual(b.visible_items(), (self.item,))
            self.assertIsNotNone(self.park.target)
            b._selection.cancel()
            self.assertFalse(self.park.groups())
        # Come back just inside the page. The entire object must be reachable.
        b._selection.begin(x, y, False)
        b._selection.move(l-18-x, 0)
        b._selection.end(l+8-x, 0)
        self.assertFalse(self.park.groups())
        moved, = b.visible_items()
        self.assertGreaterEqual(moved.rect(geo)[0], geo[0] - .01)
        self.w.undo()
        self.assertEqual(b.visible_items(), (self.item,))

    def test_text_grip_stays_active_and_autosave_keeps_original_during_drag(self):
        from lessonfiles import lesson_snapshot
        from textlayer import TextDrag, TextItem

        b, editor = self.b, self.w.text_overlay
        item = TextItem("Move me", "#ff2277", 21, (.2, .42), b._geometry()[2])
        b.insert_items([item])
        editor.edit(item, item.pos)
        editor.drag = TextDrag(item, item.pos, (50, 50), "body")
        editor.update_drag(None, 0, b._size()[1])
        self.assertGreater(editor.item.pos[1], 1)
        self.assertTrue(editor.frame.get_visible())
        saved = lesson_snapshot(self.w)[0][2][0].items[-1]
        self.assertEqual(saved.pos, item.pos)
        editor.cancel_drag()
        self.assertEqual(editor.item.pos, item.pos)
        self.assertFalse(b.trash.active)

    def test_park_on_each_edge_and_undo_restore(self):
        l, t, width, height = self.park.bounds()
        for edge, point in (("top", (l+width*.35, t-2)), ("bottom", (l+width*.3, t+height+1)),
                            ("left", (l-1, t+height*.45)), ("right", (l+width+1, t+height*.4))):
            self.drag(point)
            self.assertFalse(self.b.visible_items())
            group, = self.park.groups()
            self.assertEqual(group.edge, edge)
            self.assertTrue(self.w.park_tabs.tabs[edge].get_visible())
            self.w.park_tabs.activate(edge)
            self.assertEqual(self.b.visible_items(), (self.item,))
            self.w.undo()
            self.assertEqual(self.park.groups(), (group,))
            self.w.undo()
            self.assertFalse(self.park.groups())
            self.assertEqual(self.b.visible_items(), (self.item,))

    def test_groups_restore_once_page_local_with_layer_order(self):
        b = self.b
        mark = Stroke((1, 0, 0), .006, [(.3, .3), (.4, .4)])
        b.insert_items([], [mark])
        b._selection.select((mark, self.item))
        self.park.park("top", .5)
        group, = self.park.groups()
        self.w.add_blank_page()
        self.park.restore(group)
        self.assertFalse(self.park.groups())
        self.assertFalse(b.visible_items())
        self.w.undo()
        self.park.restore(group)
        self.park.restore(group)
        self.assertEqual(visible_layers(b._strokes), (self.item, group.content.ink[0]))
        self.w.undo()
        self.assertFalse(visible_layers(b._strokes))
        self.w.redo()
        self.assertFalse(self.park.groups())

    def test_cropped_group_restores_at_visible_center_and_resizes_with_page(self):
        from dataclasses import replace

        b = self.b
        b._geometry = lambda: (0, 0, 1000, 600)
        self.park.bounds = lambda: (0, 0, 1000, 600)
        clip = (.4, .35, .1, .15)
        shape = replace(self.item, key=object(), group_id="a"*32, group_clip=clip)
        pen = Stroke((0, 0, 1), .01, [(.4, .35), (.55, .55)], group_id=shape.group_id, group_clip=clip)
        b.insert_items((shape,), (pen,))
        self.park.park("top", .5)
        self.park.restore(self.park.groups()[0], (750, 300))
        group = b.visible_items()[-1]
        mark = visible_layers(b._strokes)[-1]
        self.assertEqual(group.group_clip, mark.group_clip)
        self.assertEqual(mark.points[0], mark.group_clip[:2])
        for actual, expected in zip(b.selection_rect(), (700, 255, 100, 90)):
            self.assertAlmostEqual(actual, expected)
        resized = b.orientation_change((1000, 600), (600, 1000)).resized
        self.assertEqual(resized.items[-1].group_clip, resized.ink[-1].group_clip)
        self.assertEqual(resized.ink[-1].points[0], resized.ink[-1].group_clip[:2])

    def test_hold_tab_slide_merge_cancel_and_redo(self):
        from gi.repository import Gdk
        from unittest.mock import patch
        from lessonclock import Clock
        from lessonfiles import lesson_snapshot
        from canvas import parked_groups

        w, b, tabs = self.w, self.b, self.w.park_tabs
        self.park.park("left", .4)
        tabs.activate("left")
        w.undo()
        card = w.timers.add(Clock(None, 60, 0))
        card.park("bottom", .5)
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        _, bx, by = b.get_window().get_origin()
        left, top, width, height = self.park.bounds()
        tab = tabs.tabs["left"]

        def touch(kind, x, y):
            event = Gdk.Event.new(kind)
            event.x_root, event.y_root = bx+x, by+y
            tab.emit("touch-event", event)

        with patch("parktabs.monotonic", return_value=10) as now:
            touch(Gdk.EventType.TOUCH_BEGIN, left+8, top+.4*height)
            now.return_value = 12
            touch(Gdk.EventType.TOUCH_UPDATE, left+45, top+.4*height)
            self.assertEqual(tabs.slide[0], "left")
            touch(Gdk.EventType.TOUCH_CANCEL, left+45, top+.4*height)
            self.assertIsNone(tabs.slide)
            self.assertEqual(self.park.groups()[0].edge, "left")
            touch(Gdk.EventType.TOUCH_BEGIN, left+8, top+.4*height)
            now.return_value = 14
            touch(Gdk.EventType.TOUCH_UPDATE, left+8, top+.7*height)
            self.assertAlmostEqual(tabs.slide[1], .7, delta=.01)
            touch(Gdk.EventType.TOUCH_END, left+width*.62, top+height-4)
        self.assertEqual(len(tabs.groups["bottom"]), 2)
        group, = parked_groups(lesson_snapshot(w)[0][2])
        self.assertEqual(group.edge, "bottom")
        self.assertAlmostEqual(group.fraction, .62)
        w.redo()
        self.assertFalse(self.park.groups())
        self.assertIn(self.item, b.visible_items())
        tabs.activate("bottom")
        self.assertTrue(card.get_visible())

    def test_drag_badge_cached_until_release_and_trash_wins(self):
        b = self.b
        x, y = self.item.center(b._geometry())
        b._selection.begin(x, y, False)
        b._selection.move(20, 0)
        self.assertIsNone(b.trash.thumbnail)
        left, top, _, _ = self.park.bounds()
        b._selection.move(left-3-x, 0)
        frame = b.trash.thumbnail
        self.assertTrue(b.trash.badge.get_visible())
        self.assertTrue(any(frame.get_data()))
        tx, ty = self.w.clear_button.translate_coordinates(b, 10, 10)
        b._selection.move(tx-x, ty-y)
        self.assertTrue(b.trash.over)
        self.assertIs(frame, b.trash.thumbnail)
        b._selection.cancel()
        self.assertFalse(b.trash.badge.get_visible())
        self.assertIsNone(b.trash.thumbnail)

    def test_trash_wins_over_bottom_edge_cancel_and_undo(self):
        w, b = self.w, self.b
        other = ShapeItem("square", (.7, .2), .09, .09, (0, 0, 0), .005, 1)
        mark = Stroke((0, 1, 0), .006, [(.36, .47), (.56, .56)])
        b.insert_items([other], [mark])
        b._selection.select((self.item, mark))
        button = w.clear_button
        end = button.translate_coordinates(b, button.get_allocated_width()//2,
                                           button.get_allocated_height()//2)
        self.drag(end, cancel=True)
        self.assertEqual(visible_layers(b._strokes), (self.item, other, mark))
        self.drag(end)
        self.assertEqual(visible_layers(b._strokes), (other,))
        self.assertFalse(self.park.groups())
        w.undo()
        self.assertEqual(visible_layers(b._strokes), (self.item, other, mark))
        w.redo()
        self.assertEqual(visible_layers(b._strokes), (other,))
