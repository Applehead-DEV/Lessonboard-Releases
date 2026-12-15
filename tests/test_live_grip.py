"""Live web grips preview instantly while using the shared drop threshold."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from calculatorframe import CalculatorFrame
from pageitems import CalculatorItem, WebItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class LiveGripTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.window = w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        self.board = w.board
        self.editor = w.calculator
        self.editor._make_controls()
        self.addCleanup(setattr, self.editor, "active", None)
        self.board._size = lambda: (1200, 800)
        self.board._geometry = lambda: (0, 0, 1200, 800)
        self.board.drag_check_threshold = lambda x, y, u, v: max(abs(u-x), abs(v-y)) > 8

    def press(self, kind):
        b, ed = self.board, self.editor
        item = ed.item = kind.centered(b._geometry(), b._size())
        b.calculator_frame = CalculatorFrame(b, item)
        tab = ed.active = Mock(browser=kind is WebItem)
        tab.view.get_scale_factor.return_value = 1
        ed.positions[tab.host] = item.viewport(b._geometry())[0]
        origin = b.calculator_frame.strip(240, 34)
        with patch.object(ed.controls_host, "translate_coordinates", return_value=origin), \
                patch.object(Gtk, "get_event_widget", return_value=ed.grip):
            ed._begin(Mock(), origin[0]+15, origin[1]+15)
        self.assertTrue(ed.grip.get_state_flags() & Gtk.StateFlags.ACTIVE)
        return item

    def test_slips_revert_without_history_and_do_not_relayout_the_toolbar(self):
        b, ed = self.board, self.editor
        for kind in (WebItem, CalculatorItem):
            with self.subTest(kind=kind), patch.object(b, "_commit_pointer") as commit:
                item = self.press(kind)
                with patch.object(ed, "_adapt_controls") as adapt:
                    ed._update(None, 6, -4)
                    self.assertNotEqual(ed.item.pos, item.pos)
                    adapt.assert_not_called()
                ed._end(None, 6, -4)
                self.assertIs(ed.item, item)
                self.assertIs(b.calculator_frame.item, item)
                self.assertEqual(ed.positions[ed.active.host], item.viewport(b._geometry())[0])
                self.assertFalse(b.trash.active)
                self.assertFalse(ed.grip.get_state_flags() & Gtk.StateFlags.ACTIVE)
                self.assertIsNone(ed.grip_offset)
                commit.assert_not_called()

    def test_drag_tracks_top_edge_until_release_and_uses_final_coordinates(self):
        b, ed = self.board, self.editor
        for kind in (WebItem, CalculatorItem):
            with self.subTest(kind=kind), patch.object(b, "_commit_pointer") as commit:
                item = self.press(kind)
                ed._update(None, 12, -115)
                self.assertTrue(b.trash.active)
                frame = b.calculator_frame
                self.assertEqual(frame.strip(240, 34, ed.grip_offset)[1], 0)
                self.assertGreater(frame.strip(240, 34)[1], 500)
                ed._end(None, 30, 15)
                commit.assert_called_once()
                self.assertEqual(ed.item.viewport(b._geometry())[0], (230, 165, 800, 500))
                self.assertIsNone(ed.grip_offset)
                self.assertFalse(b.trash.active)
                self.assertIsNot(ed.item, item)

    def test_cancel_removes_press_feedback_and_resets_parking(self):
        b, ed = self.board, self.editor
        item = self.press(WebItem)
        with patch.object(b, "_commit_pointer") as commit:
            ed._update(None, -260, 0)
            self.assertTrue(b.trash.active)
            self.assertEqual(b.parking.target[0], "left")
            ed._cancel()
            self.assertFalse(b.trash.active)
            self.assertIsNone(b.parking.target)
            self.assertIsNone(ed.grip_offset)
            self.assertIs(ed.item, item)
            self.assertFalse(ed.grip.get_state_flags() & Gtk.StateFlags.ACTIVE)
            commit.assert_not_called()


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class InactiveGripTests(unittest.TestCase):
    def test_web_grip_tracks_translation_and_recovers_on_cancel_and_release(self):
        import time
        from types import SimpleNamespace
        from dataclasses import replace
        from lessonboard import LessonWindow

        def settle():
            until = time.monotonic() + .12
            while time.monotonic() < until:
                Gtk.main_iteration_do(False)
                time.sleep(.002)

        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("pointer")
        w.present()
        settle()
        b, mover = w.board, w.mover
        item = WebItem.centered(b._geometry(), b._size(), (.22, 640, 400))
        b.insert_items((replace(item, pos=(.34, .4)),))
        settle()

        def pos():
            return mover.grip.translate_coordinates(b, 0, 0)

        for fullscreen in (False, True):
            if fullscreen:
                w.presenting = True
                w.presentation_layout(True)
                settle()
            start = pos()
            _, left, top = b.get_window().get_origin()

            def event(dx=0):
                return SimpleNamespace(button=1, x_root=left+start[0]+8+dx, y_root=top+start[1]+8)

            for cancel in (True, False):
                self.assertTrue(mover.begin(mover.grip, event()))
                mover.move(mover.grip, event(24))
                settle()
                self.assertEqual(pos(), (start[0]+24, start[1]))
                with patch.object(w.overlay, "queue_allocate") as layout:
                    mover.move(mover.grip, event(-18))
                    layout.assert_not_called()
                self.assertEqual(pos(), (start[0]-18, start[1]))
                if cancel:
                    mover.cancel()
                else:
                    mover.end(mover.grip, event(-18))
                settle()
                self.assertEqual(pos(), (start[0] if cancel else start[0]-18, start[1]))
