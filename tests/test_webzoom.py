"""Extreme lesson zoom must keep live web blocks bounded and interactive."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lessonboard import LessonWindow
from pageitems import WebItem
from webzoom import visible_rect


class ClippingTests(unittest.TestCase):
    def test_offscreen_intersections(self):
        self.assertIsNone(visible_rect((-110, 0, 100, 60), (500, 300)))
        self.assertEqual(visible_rect((-20, 70, 4000, 8000), (500, 300)), (0, 70, 500, 230))


@unittest.skipUnless(Gtk.init_check()[0], "requires GTK")
class ZoomTests(unittest.TestCase):
    def setUp(self):
        w = self.w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        self.ed = w.calculator
        self.ed.engine = Mock()
        self.ed.engine.new_view.return_value.widget = Gtk.DrawingArea()
        self.ed._make_controls()
        self.item = item = WebItem(cairo.ImageSurface(cairo.FORMAT_RGB24, 800, 500),
                                   (0, 0), .6, crop=(100, 50, 700, 450))
        self.board = w.board
        self.board._geometry = lambda: (-1200, -550, 10000, 6250)
        self.board._size = lambda: (800, 500)
        self.board.insert_items((item,))
        self.tab = tab = self.ed._new_tab(item, None)
        self.ed.tabs[item.key] = tab
        tab.ready = True
        tab.web.progress.return_value = 1.0
        tab.web.history.return_value = False, False
        self.ed.open(item)

    def test_clip_and_pan_without_resizing_the_source(self):
        tab = self.tab
        self.assertIs(self.ed.active, tab)
        self.assertEqual(self.ed.positions[tab.host], (0, 0, 800, 500))
        self.assertEqual(tab.magnifier.origin, (-2200, -1050))
        self.assertEqual(tab.magnifier.extent, (8000, 5000))
        self.assertLessEqual(max(tab.viewport[:2]) * tab.view.get_scale_factor(), 1600)
        tab.web.set_zoom.reset_mock()
        self.board._geometry = lambda: (-2400, 15, 10000, 6250)
        self.ed.reposition()
        self.assertEqual(tab.magnifier.origin, (-3400, -500))
        self.assertEqual(self.ed.positions[tab.host], (0, 15, 800, 485))
        tab.web.set_zoom.assert_not_called()
        self.board._geometry = lambda: (0, 0, 1000, 625)
        self.ed.reposition()
        self.assertFalse(tab.magnifier.get_visible())
        self.assertEqual(tab.viewport[:2], (800, 500))
        self.assertIs(self.ed.active, tab)

    def test_late_frame_after_zoom_out_is_discarded(self):
        tab = self.tab
        lens = tab.magnifier
        self.w.check_resize()
        self.assertTrue(lens.get_mapped())
        receive = tab.web.snapshot.call_args.args[0]
        lens.request_frame()
        tab.web.snapshot.assert_called_once()
        self.board._geometry = lambda: (0, 0, 1000, 625)
        self.ed.reposition()
        receive(self.item.surface)
        self.assertIsNone(lens.frame)
        self.assertFalse(lens.timer)

    def test_paused_video_restarts_and_page_exit_releases_frames(self):
        tab = self.tab
        lens = tab.magnifier
        self.w.check_resize()
        self.assertTrue(lens.get_mapped())
        tab.web.snapshot.call_args.args[0](self.item.surface)
        self.assertIsNotNone(lens.frame)
        tab.media_changed(True)
        self.assertTrue(lens.timer)
        self.ed.finish()
        self.assertIn(tab, self.ed.playback)
        self.assertTrue(lens.get_visible())
        self.w.add_blank_page()
        self.assertFalse(lens.timer)
        self.assertIsNone(lens.frame)
        tab.web.mute.assert_called_with(True)
