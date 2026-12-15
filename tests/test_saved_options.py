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
    def test_line_thickness_per_style_and_temporary_shortcuts(self):
        from lessonboard import LessonWindow, Gdk
        from lineitem import STYLES

        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=directory))
        widths = {style: i + 7 for i, style in enumerate(STYLES)}

        def draw(b, style, width):
            x, y, pw, ph = b._geometry()
            b._begin(None, x+pw/3, y+ph/2)
            b._end(None, pw/4, 0)
            item = b.visible_items()[-1]
            self.assertEqual(item.style, style)
            self.assertAlmostEqual(item.line * pw, width)
            return item

        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.brush_size.set_value(3)
        for style, width in widths.items():
            w.select_tool("line")
            w.set_line_style(style)
            item = draw(w.board, style, 3)
            w.select_tool("pointer")
            w.board._selection.select((item,))
            w.width_button.set_active(True)
            w.width_button.get_popover().get_child().get_children()[0].set_value(width)
            w.width_button.set_active(False)
            w.select_tool("line")
            draw(w.board, style, width)
        w.destroy()
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("line")
        for style, width in widths.items():
            w.set_line_style(style)
            draw(w.board, style, width)
        w.select_tool("pen")
        self.assertEqual(w.board._width, 3)
        with patch.object(w.board, "_modifier", side_effect=lambda _, mask: mask == Gdk.ModifierType.CONTROL_MASK):
            draw(w.board, "plain", widths["plain"])
        w.board.quick_arrow = "both"
        draw(w.board, "both", widths["both"])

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
                    self.assertEqual(window.tool, "pointer")
                    self.assertEqual(window.board.zoom, 1)
                    if change is not None:
                        snap.set_active(change)
                        window.pages_button.clicked()
                        window.board.set_zoom(11)
                        self.assertEqual(window.board.zoom, 10)
                finally:
                    window.destroy()

    def test_pointer_reselected_and_formatting_defaults_survive_restart(self):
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
                self.assertEqual(window.tool, "pointer")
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
