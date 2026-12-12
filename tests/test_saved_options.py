"""Restore explicitly chosen board and text options in a fresh GTK window."""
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
class SavedOptionTests(unittest.TestCase):
    def test_on_and_off_survive_immediate_close(self):
        from lessonboard import LessonWindow

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            settings = Path(directory, "lessonboard", "settings.ini")
            settings.parent.mkdir()
            settings.write_text("[board]\nzoom = 8\nactive_tool = eraser\n")
            for expected, change in ((False, True), (True, False), (False, None)):
                window = LessonWindow(None)
                try:
                    grid = window.shape_button.get_popover().get_child()
                    snap = next(child for child in grid.get_children() if isinstance(child, Gtk.CheckButton))
                    window.add_blank_page()
                    self.assertEqual((snap.get_active(), window.board.snap_rotation), (expected, expected))
                    self.assertEqual(window.page_sidebar.pinned, expected)
                    self.assertEqual(window.tool, "pen")
                    self.assertEqual(window.board.zoom, 1)
                    if change is not None:
                        snap.set_active(change)
                        window.pages_button.clicked()
                        window.board.set_zoom(11)
                        self.assertEqual(window.board.zoom, 10)
                finally:
                    window.destroy()

    def test_pen_reselected_and_formatting_defaults_survive_restart(self):
        from lessonboard import LessonWindow

        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            window = LessonWindow(None)
            window.add_blank_page()
            window.brush_size.set_value(17)
            window.select_tool("text")
            window.text_overlay.edit(None, (.2, .2))
            controls = window.text_controls
            controls.bold_button.set_active(True)
            controls.size_spin.set_value(42)
            controls.align_combo.set_active_id("center")
            window.destroy()
            window = LessonWindow(None)
            try:
                window.add_blank_page()
                self.assertEqual(window.tool, "pen")
                self.assertEqual(window.board._width, 17)
                window.select_tool("text")
                window.text_overlay.edit(None, (.2, .2))
                controls = window.text_controls
                self.assertTrue(controls.bold_button.get_active())
                self.assertEqual(controls.size_spin.get_value_as_int(), 42)
                self.assertEqual(controls.align_combo.get_active_id(), "center")
                controls.buffer.insert_at_cursor("Test")
                self.assertTrue(controls.draft().spans[0].bold)
            finally:
                window.destroy()
