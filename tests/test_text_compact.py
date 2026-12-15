"""Text formatting stays accessible through changes in box and window width."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class CompactTextTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        config = patch.dict(os.environ, XDG_CONFIG_HOME=directory.name)
        config.start()
        self.addCleanup(config.stop)
        self.window = LessonWindow(None)
        self.addCleanup(self.window.destroy)
        self.window.add_blank_page()
        self.window.select_tool("text")
        self.overlay = self.window.text_overlay
        self.overlay.edit(None, (.3, .4))
        self.controls = self.window.text_controls
        self.controls.buffer.set_text("hello\nworld\nextra")
        self.resize_box(80)

    def resize_box(self, width):
        self.controls.item = self.overlay.item = replace(self.overlay.item, width=width)
        self.overlay.reposition()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def test_groups_reflow_without_duplicating_controls(self):
        c = self.controls
        for width, inline in ((80, 0), (190, 1), (700, 3), (80, 0), (700, 3)):
            self.resize_box(width)
            self.assertLessEqual(self.overlay.positions[self.overlay.frame][2], width)
            self.assertEqual(c.more.get_visible(), inline < 3)
            self.assertEqual(c.toolbar.get_children(), [*c.groups[:inline], c.delete, c.more])
            self.assertEqual(c.overflow.get_children(), list(c.groups[inline:]))
        with patch.object(self.overlay.overlay, "get_allocated_width", return_value=175):
            self.overlay.reposition()
            self.assertTrue(c.more.get_visible())
            self.assertLessEqual(self.overlay.positions[self.overlay.frame][2], 175)

    def test_overflow_formats_selection_and_returns_focus(self):
        c = self.controls
        c.buffer.select_range(c.buffer.get_start_iter(), c.buffer.get_iter_at_offset(5))
        c.more.set_active(True)
        self.assertTrue(c.bold_button.is_ancestor(c.popup))
        self.assertTrue(self.overlay.owns_focus())
        c.bold_button.clicked()
        self.assertTrue(self.window.board.editing_text)
        self.assertIs(self.window.get_focus(), c.view)
        self.assertEqual(c._target()[:2], (0, 5))
        span, = c.draft().spans
        self.assertEqual((span.start, span.end, span.bold), (0, 5, True))

    def test_focused_size_control_moves_into_popup_on_resize(self):
        c = self.controls
        self.resize_box(700)
        c.buffer.select_range(c.buffer.get_start_iter(), c.buffer.get_iter_at_offset(5))
        c.size_spin.grab_focus()
        self.resize_box(80)
        self.assertIs(self.window.get_focus(), c.view)
        self.assertEqual(c._target()[:2], (0, 5))

    def test_list_prefixes_move_both_selection_marks(self):
        c = self.controls
        c.buffer.select_range(c.buffer.get_start_iter(), c.buffer.get_iter_at_offset(11))
        c.more.set_active(True)
        c.number_button.clicked()
        self.assertEqual(c.draft().text, "1. hello\n2. world\nextra")
        self.assertEqual(c._target()[:2], (3, 17))
        self.assertIs(self.window.get_focus(), c.view)
