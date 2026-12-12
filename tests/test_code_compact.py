"""Responsive language and formatting controls for selected code blocks."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codecontrols import CodeControls
from codeitem import CodeItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class CompactCodeTests(unittest.TestCase):
    def setUp(self):
        self.window = Mock()
        self.controls = CodeControls(self.window)
        self.addCleanup(self.controls.destroy)
        self.controls.sync(CodeItem("let x = 2", (.2, .2), 1000, language="js"))

    def test_language_moves_at_measured_width_without_changing_code(self):
        bar = self.controls
        width = bar.get_preferred_width()[1]
        bar.adapt(width)
        self.assertIs(bar.language.get_parent(), bar)
        bar.adapt(width - 1)
        self.assertLess(bar.get_preferred_width()[1], width)
        self.assertTrue(bar.language.is_ancestor(bar.format_button.get_popover()))
        self.assertTrue(bar.language_label.get_visible())
        self.assertEqual(bar.language.get_active_id(), "js")
        bar.adapt(width + 100)
        self.assertIs(bar.get_children()[0], bar.language)
        self.assertFalse(bar.language_label.get_visible())
        self.window.style_code.assert_not_called()
        self.window.remember_option.assert_not_called()

    def test_tiled_controls_still_change_language_and_formatting(self):
        bar = self.controls
        bar.adapt(50, compact=True)
        self.assertEqual(tuple(bar.format_button.get_size_request()), (30, 30))
        self.assertEqual(bar.get_children(), [bar.format_button])
        bar.language.set_active_id("c-sharp")
        self.window.style_code.assert_called_once_with(language="c-sharp")
        bar.toggles["wrap"].set_active(True)
        self.window.style_code.assert_called_with(wrap=True)
        bar.adapt(500)
        self.assertEqual(tuple(bar.format_button.get_size_request()), (34, 34))
        self.assertEqual(bar.language.get_active_id(), "c-sharp")
