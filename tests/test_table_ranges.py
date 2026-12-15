"""Cell selection is transient pointer state, separate from table geometry."""
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pageitems import TableItem


@skipUnless(Gtk.init_check()[0], "requires a GTK display")
class TableRangeTests(TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("pointer")
        self.b = self.w.board
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.table = TableItem((.15, .18), .5, .19, (("",) * 5,) * 4)
        self.b.insert_items((self.table,))
        self.touch = Mock()
        self.touch.get_last_event.return_value = None
        self.touch.get_current_sequence.return_value = object()

    def cell(self, r, c):
        x, y, w, h = self.table.cell_rect(self.b._geometry(), r, c)
        return x+w/2, y+h/2

    def drag(self, start, end, touch=False):
        gesture = self.touch if touch else None
        self.b._begin(gesture, *start)
        self.b._end(gesture, end[0]-start[0], end[1]-start[1])

    def select_cells(self, start, end, touch=False):
        self.drag(start, start, touch)
        self.drag(start, end, touch)

    def test_first_drag_moves_whole_table_and_preserves_contents(self):
        for touch in (False, True):
            for selected in (True, False):
                with self.subTest(touch=touch, selected=selected):
                    if not selected:
                        self.b.clear_selection()
                    gesture = self.touch if touch else None
                    point = self.cell(1, 2)
                    history = len(self.b._strokes)
                    self.b._begin(gesture, *point)
                    self.b._move(gesture, 36, 18)
                    self.assertEqual(self.b._selection.drag.action, "move")
                    self.assertIsNone(self.b.table_range)
                    self.assertEqual(len(self.b._strokes), history)
                    self.b._end(gesture, 46, 27)
                    moved = self.w.tables.selected()
                    self.assertIsNotNone(moved)
                    self.assertIs(moved.key, self.table.key)
                    self.assertEqual(moved.cells, self.table.cells)
                    self.assertIsNone(self.w.tables.item)
                    self.assertEqual(len(self.b._strokes), history+1)
                    x, y, width, height = self.b._geometry()
                    self.assertAlmostEqual((moved.pos[0]-self.table.pos[0])*width, 46)
                    self.assertAlmostEqual((moved.pos[1]-self.table.pos[1])*height, 27)
                    self.w.undo()
                    self.assertIs(self.w.tables.selected(), self.table)

    def test_tap_then_drag_selects_cells_even_after_delay_or_in_another_cell(self):
        start, end = self.cell(1, 1), self.cell(2, 3)
        for touch in (False, True):
            for first in (start, self.cell(0, 4)):
                with self.subTest(touch=touch, first=first), patch("canvas.monotonic") as clock:
                    self.b.clear_selection()
                    history = tuple(self.b._strokes)
                    clock.return_value = 1.
                    self.drag(first, first, touch)
                    clock.return_value += 30
                    gesture = self.touch if touch else None
                    self.b._begin(gesture, *start)
                    dx, dy = end[0]-start[0], end[1]-start[1]
                    self.b._move(gesture, dx, dy)
                    self.assertEqual(self.b.table_range, (1, 1, 2, 3))
                    self.assertFalse(self.b.trash.active)
                    self.b._end(gesture, dx, dy)
                    self.assertEqual(self.b.table_range, (1, 1, 2, 3))
                    self.assertIs(self.w.tables.selected(), self.table)
                    self.assertIsNone(self.w.tables.item)
                    self.assertEqual(tuple(self.b._strokes), history)

    def test_click_away_cancels_cell_selection_gesture(self):
        point = self.cell(1, 1)
        self.drag(point, point)
        x, y, w, h = self.b._geometry()
        outside = (x+w*.05, y+h*.1)
        self.drag(outside, outside)
        self.assertFalse(self.b.selected_objects)
        self.drag(point, self.cell(2, 3))
        self.assertIsNone(self.b.table_range)
        self.assertNotEqual(self.w.tables.selected().pos, self.table.pos)

    def test_reverse_touch_drag_is_transient_and_highlighted(self):
        history = tuple(self.b._strokes)
        self.b.clear_selection()
        self.select_cells(self.cell(3, 4), self.cell(1, 1), touch=True)
        self.assertEqual(self.b.table_range, (1, 1, 3, 4))
        self.assertEqual(self.b.selected_objects, {self.table})
        self.assertIsNone(self.w.tables.item)
        self.assertEqual(tuple(self.b._strokes), history)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *self.b._size())
        self.b._selection.paint(cairo.Context(surface))
        def alpha(r, c):
            x, y = map(round, self.cell(r, c))
            return surface.get_data()[y * surface.get_stride() + 4*x + 3]
        self.assertGreater(alpha(1, 2), 0)
        self.assertEqual(alpha(0, 1), 0)
        self.w.select_tool("pen")
        self.assertIsNone(self.b.table_range)

    def test_tap_then_edit_and_preserve_range_with_history(self):
        self.b.clear_selection()
        point = self.cell(1, 2)
        self.drag(point, point)
        self.assertEqual(self.b.selected_objects, {self.table})
        self.assertIsNone(self.b.table_range)
        self.assertIsNone(self.w.tables.item)
        self.drag(point, point)
        self.assertIs(self.w.tables.item, self.table)
        self.assertEqual(self.b.table_range, (1, 2, 1, 2))
        self.w.tables.entry.set_text("Example")
        self.w.tables.finish()
        self.assertEqual(self.b.table_range, (1, 2, 1, 2))
        self.w.undo()
        self.assertEqual(self.b.table_range, (1, 2, 1, 2))
        self.w.add_blank_page()
        self.assertIsNone(self.b.table_range)

    def test_clamp_cancel_and_move_grip(self):
        self.select_cells(self.cell(1, 1), (10000, 10000))
        self.assertEqual(self.b.table_range, (1, 1, 3, 4))
        sel = self.b._selection
        sel.begin(*self.cell(0, 0), False)
        sel.move(10000, 10000)
        self.assertEqual(self.b.table_range, (0, 0, 3, 4))
        sel.cancel()
        self.assertEqual(self.b.table_range, (1, 1, 3, 4))
        tool = self.w.mover
        tool.begin(tool.grip, SimpleNamespace(button=1, x_root=300, y_root=220))
        end = SimpleNamespace(button=1, x_root=342, y_root=244)
        tool.move(tool.grip, end)
        self.assertTrue(self.w.selection_strip.get_visible())
        tool.end(tool.grip, end)
        self.assertNotEqual(self.table.pos, self.b.visible_items()[0].pos)
        self.assertEqual(self.b.table_range, (1, 1, 3, 4))

    def test_slow_clicks_and_click_after_range_select_whole_table(self):
        point = self.cell(2, 3)
        delay = self.b.get_settings().get_property("gtk-double-click-time") / 1000
        with patch("canvas.monotonic") as clock:
            clock.return_value = 1.
            self.drag(point, point)
            clock.return_value += delay + .1
            self.drag(point, point)
            self.assertIsNone(self.b.table_range)
            self.assertIsNone(self.w.tables.item)
            self.select_cells(self.cell(0, 0), point)
            self.assertEqual(self.b.table_range, (0, 0, 2, 3))
            self.drag(point, point)
            self.assertIsNone(self.b.table_range)
            self.assertIsNone(self.w.tables.item)
            self.assertEqual(self.b.selected_objects, {self.table})

    def test_touch_uses_release_times_even_when_redraw_blocks_dispatch(self):
        point = self.cell(1, 1)
        with patch("canvas.monotonic", return_value=1.) as clock, \
                patch("canvas.Gtk.get_current_event_time", return_value=0xfffffff0) as stamp:
            self.drag(point, point, touch=True)
            clock.return_value += 2
            stamp.return_value = 84  # 100 ms later across the 32-bit GDK wrap.
            self.drag(point, point, touch=True)
        self.assertIs(self.w.tables.item, self.table)

    def test_slow_taps_queued_together_do_not_open_the_editor(self):
        point = self.cell(1, 1)
        delay = self.b.get_settings().get_property("gtk-double-click-time")
        with patch("canvas.monotonic", return_value=1.), \
                patch("canvas.Gtk.get_current_event_time", return_value=100) as stamp:
            self.drag(point, point, touch=True)
            stamp.return_value += delay + 1
            self.drag(point, point, touch=True)
        self.assertIsNone(self.w.tables.item)

    def test_adjacent_cells_never_form_a_double_tap(self):
        x, y, width, height = self.table.cell_rect(self.b._geometry(), 1, 1)
        edge = x + width
        for offset in (-1, 1):
            p = edge + offset, y + height/2
            self.drag(p, p, touch=True)
            self.assertIsNone(self.b.table_range)
            self.assertIsNone(self.w.tables.item)
        p = edge + 13, y + height/2
        self.drag(p, p, touch=True)
        self.assertIs(self.w.tables.item, self.table)
        self.assertEqual(self.b.table_range, (1, 2, 1, 2))

    def test_grip_tracks_preview_before_release_and_escape_restores_it(self):
        import time
        from gi.repository import Gdk

        def settle():
            until = time.monotonic() + .08
            while time.monotonic() < until:
                Gtk.main_iteration_do(False)
                time.sleep(.002)

        mover = self.w.mover
        def position():
            settle()
            return mover.grip.translate_coordinates(self.b, 0, 0)

        history = tuple(self.b._strokes)
        origin = position()
        mover.begin(mover.grip, SimpleNamespace(button=1, x_root=400, y_root=240))
        for delta in (25, 45, 19):
            mover.move(mover.grip, SimpleNamespace(x_root=400+delta, y_root=240+delta))
            x, y = position()
            self.assertAlmostEqual(x-origin[0], delta, delta=1)
            self.assertAlmostEqual(y-origin[1], delta, delta=1)
        self.assertTrue(self.w.key_press(self.w, SimpleNamespace(keyval=Gdk.KEY_Escape)))
        self.assertEqual(position(), origin)
        self.assertEqual(tuple(self.b._strokes), history)
        self.assertFalse(mover.active)

    def test_handles_and_group_selection(self):
        self.select_cells(self.cell(1, 2), self.cell(3, 2))
        x, y, w, h = self.table.rect(self.b._geometry())
        self.drag((x+w, y+h), (x+w+36, y+h+24), touch=True)
        updated, = self.b.visible_items()
        self.assertGreater(updated.width, self.table.width)
        self.assertEqual(self.b.table_range, (1, 2, 3, 2))
        self.b._selection.begin(*self.cell(1, 2), True)
        self.b._selection.end(0, 0)
        self.assertFalse(self.b.selected_objects)
        self.assertIsNone(self.b.table_range)

    def test_small_touch_cells_keep_resize_targets_outside(self):
        self.table = TableItem((.2, .2), .1, .065, (("",) * 8,) * 8)
        self.b.insert_items((self.table,))
        point = self.cell(0, 0)
        self.drag(point, point, touch=True)
        self.assertIsNone(self.b.table_range)
        self.assertIsNone(self.w.tables.item)
        self.drag(point, point, touch=True)
        self.assertIs(self.w.tables.item, self.table)
        self.assertEqual(self.b.table_range, (0, 0, 0, 0))
        self.w.tables.finish()
        x, y, _, _ = self.table.rect(self.b._geometry())
        self.drag((x-8, y-8), (x-30, y-30), touch=True)
        self.assertGreater(self.b.visible_items()[-1].width, self.table.width)
