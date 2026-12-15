"""Exercise parked object tabs independently of the page history."""
from pathlib import Path
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from parktabs import ParkTabs, tab_rect


def settle():
    end = time.monotonic() + .12
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(.001)


class TabPlacementTests(unittest.TestCase):
    def test_flush_with_corner_clearance(self):
        for bounds in ((0, 0, 500, 400), (64, 52, 920, 660)):
            left, top, width, height = bounds
            rects = []
            for edge in ("left", "right", "top", "bottom"):
                for f in (0, .5, 1):
                    x, y, w, h = tab_rect(edge, f, bounds)
                    gaps = dict(left=x-left, right=left+width-x-w,
                                top=y-top, bottom=top+height-y-h)
                    self.assertEqual(gaps.pop(edge), 0)
                    self.assertGreater(min(gaps.values()), 0)
                    for x2, y2, w2, h2 in rects:
                        self.assertTrue(x >= x2+w2 or y >= y2+h2 or x+w <= x2 or y+h <= y2)
                    rects.append((x, y, w, h))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class ParkTabTests(unittest.TestCase):
    def setUp(self):
        from canvas import Park
        from pageitems import PageAddition
        self.group = lambda edge, f: Park(frozenset(), edge, f, PageAddition((), ()))
        win = Gtk.Window()
        self.addCleanup(win.destroy)
        win.overlay = Gtk.Overlay()
        win.add(win.overlay)
        self.board = win.board = Gtk.DrawingArea(width_request=600, height_request=400)
        win.overlay.add(win.board)
        win.pages = [SimpleNamespace(document=SimpleNamespace(rgb=(1, 1, 1)))]
        win.index = 0
        self.board._geometry = lambda: (0, 0, 600, 400)
        self.park = self.board.parking = Mock()
        self.park.bounds.return_value = self.board._geometry()
        self.tabs = ParkTabs(win)
        win.show_all()
        self.win = win

    def sync(self, *groups):
        self.park.groups.return_value = groups
        self.tabs.sync()
        settle()

    def test_layout_and_restore(self):
        group = self.group("right", .4)
        self.sync(group)
        tab = self.tabs.tabs["right"]
        self.assertTrue(tab.get_mapped())
        self.assertEqual(tab.translate_coordinates(self.board, 0, 0), (570, 137))
        self.park.bounds.return_value = (40, 30, 500, 300)
        self.tabs.reposition()
        settle()
        self.assertEqual(tab.translate_coordinates(self.board, 0, 0), (510, 127))
        self.tabs.activate("right")
        self.park.restore.assert_called_once_with(group)
        self.sync()
        self.assertFalse(tab.get_mapped())

    def test_fullscreen_tab_holds_bars_steady_only_over_tab(self):
        from fullscreenbars import FullscreenBars
        self.sync(self.group("top", .5))
        w = self.win
        w.park_tabs = self.tabs
        w.prefs = SimpleNamespace(toolbar="left")
        w.header, w.footer, w.tools = Gtk.Box(), Gtk.Box(), Gtk.Box()
        w.page_sidebar = SimpleNamespace(rail=Gtk.Box(), opened=False)
        bars = FullscreenBars(w, lambda _: Gtk.Image())
        bars.frames[w.tools] = Gtk.EventBox()
        bars.frames[w.page_sidebar.rail] = Gtk.EventBox()
        self.assertFalse(any(bars._near_bars(300, 1)))
        self.assertTrue(bars._near_bars(245, 1)[0])
        w.header.show()
        self.park.bounds.return_value = 0, 32, 600, 368
        self.tabs.reposition()
        settle()
        self.assertTrue(bars._near_bars(300, 37)[0])
        self.assertFalse(bars._near_bars(245, 37)[0])

    def test_drag_into_page_and_cancel(self):
        group = self.group("left", .4)
        self.sync(group)
        tab = self.tabs.tabs["left"]
        _, x, y = self.board.get_window().get_origin()

        def event(dx, dy):
            return SimpleNamespace(button=1, x_root=x+dx, y_root=y+dy)

        self.tabs.begin(tab, event(24, 160), "left")
        self.tabs.end(tab, event(-10, 200), "left")
        self.park.restore.assert_not_called()
        self.tabs.begin(tab, event(24, 160), "left")
        self.tabs.end(tab, event(320, 200), "left")
        self.park.restore.assert_called_once_with(group, (320, 200))

    def test_multiple_groups_one_picker_and_page_change(self):
        groups = [self.group("bottom", n/10) for n in range(8)]
        self.sync(*groups)
        self.assertEqual(sum(tab.get_visible() for tab in self.tabs.tabs.values()), 1)
        self.tabs.activate("bottom")
        settle()
        scroll = self.tabs.popup.get_child()
        grid = scroll.get_child().get_child()
        latest = grid.get_child_at(0, 0)
        self.assertTrue(hasattr(latest.get_child(), "preview"))
        self.assertGreater(scroll.get_vadjustment().get_upper(), scroll.get_allocated_height())
        latest.clicked()
        self.assertIs(self.park.restore.call_args.args[0], groups[-1])
        self.assertIsNone(self.tabs.popup)
        self.tabs.activate("bottom")
        self.sync()
        self.assertIsNone(self.tabs.popup)
