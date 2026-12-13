"""Wheel routing for portrait pages that extend below the board."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas
from codeitem import CodeItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class PortraitWheelTests(unittest.TestCase):
    def setUp(self):
        self.resize = Mock()
        self.board = BoardCanvas(lambda: None, on_size_scroll=self.resize)
        self.addCleanup(self.board.destroy)
        self.viewport = patch.object(self.board, "_size", return_value=(1000, 600))
        self.size = self.viewport.start()
        self.addCleanup(self.viewport.stop)
        self.paper = cairo.ImageSurface(cairo.FORMAT_ARGB32, 612, 792)
        self.board.set_page(self.paper, [])

    def wheel(self, direction=Gdk.ScrollDirection.DOWN, state=0, dy=0):
        event = Gdk.Event.new(Gdk.EventType.SCROLL)
        event.x, event.y = 250, 150
        event.direction, event.state = direction, state
        event.delta_y = dy
        self.assertTrue(self.board.emit("scroll-event", event))

    def test_blank_and_imported_scroll_between_limits_without_resizing(self):
        b = self.board
        for imported in (False, True):
            with self.subTest(imported=imported):
                b.set_page(self.paper, [], imported=imported)
                for _ in range(30):
                    self.wheel()
                self.assertEqual(b._vertical_view()[1], 1)
                bottom = b._pan
                self.wheel()
                self.assertEqual(b._pan, bottom)
                self.wheel(Gdk.ScrollDirection.SMOOTH, dy=-.25)
                self.assertEqual(b._pan, (bottom[0], bottom[1]+12))
                for _ in range(30):
                    self.wheel(Gdk.ScrollDirection.UP)
                self.assertEqual(b._vertical_view()[0], 0)
                self.assertEqual(b._pan, (0, 0))
                self.assertEqual(b.zoom, 1)
                self.assertFalse(b._strokes)
        self.resize.assert_not_called()

    def test_pointer_pan_and_pen_keep_existing_modifiers_and_drag(self):
        b = self.board
        b.set_pointer_tool(True)
        self.wheel()
        self.assertEqual(b._pan, (0, -48))
        b.set_pan_tool(True)
        self.wheel()
        self.assertEqual(b._pan, (0, -96))
        b.set_pan_tool(False)
        b.set_pointer_tool(False)
        self.wheel(state=Gdk.ModifierType.BUTTON1_MASK)
        self.assertEqual(b._pan, (0, -96))
        ctrl = Gdk.ModifierType.CONTROL_MASK
        self.wheel(state=ctrl | Gdk.ModifierType.SHIFT_MASK)
        self.resize.assert_called_once_with(-1)
        self.wheel(Gdk.ScrollDirection.UP, state=ctrl)
        self.assertGreater(b.zoom, 1)

    def test_code_and_fitting_pages_keep_existing_wheel_behavior(self):
        b = self.board
        code = CodeItem("line\n" * 200, (.1, .05), b._geometry()[2], max_height=200)
        b.insert_items([code])
        self.wheel()
        self.assertGreater(b.code_positions[code.key], 0)
        self.assertEqual(b._pan, (0, 0))
        self.resize.assert_not_called()
        self.size.return_value = (400, 800)
        b.set_page(self.paper, [])
        self.wheel()
        self.resize.assert_called_once_with(-1)
        b.set_page(cairo.ImageSurface(cairo.FORMAT_ARGB32, 900, 600), [])
        self.wheel(Gdk.ScrollDirection.UP)
        self.resize.assert_called_with(1)
