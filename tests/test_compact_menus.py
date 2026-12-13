"""Check that GTK menus follow the lesson window when tiled."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def settle():
    end = time.monotonic() + .20
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(.001)


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class CompactMenuTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import CSS, TIMER_CSS, LessonWindow
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=directory.name, XDG_STATE_HOME=directory.name)
        env.start()
        self.addCleanup(env.stop)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS + TIMER_CSS)
        screen = Gdk.Screen.get_default()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.addCleanup(Gtk.StyleContext.remove_provider_for_screen, screen, provider)
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.resize(1100, 760)
        settle()

    def test_picker_hints_on_large_and_small_windows(self):
        from codecontrols import CodeControls
        from colorpicker import RGBDialog, rgba
        picker = self.w.tables.picker
        picker.prepare(self.w)
        picker.set_size(2, 5)
        self.assertEqual(picker.grid.get_tooltip_text(), "5 columns × 2 rows")
        cols, rows, insert = picker.small.get_children()
        self.assertEqual(cols.get_children()[0].get_tooltip_text(), "Remove column")
        self.assertEqual(rows.get_children()[-1].get_tooltip_text(), "Add row")
        self.assertEqual(insert.get_tooltip_text(), "Insert table")

        code = CodeControls(self.w)
        self.addCleanup(code.destroy)
        code.adapt(50)
        for widget in (code.language, code.theme, code.size, code.indent_width, *code.toggles.values()):
            self.assertTrue(widget.get_tooltip_text())

        dialog = RGBDialog(self.w, rgba("#345678"), lambda _: None)
        self.addCleanup(dialog.destroy)
        self.assertEqual([spin.get_tooltip_text() for spin in dialog.channels], ["Red", "Green", "Blue"])
        self.assertEqual(dialog.eyedropper.get_tooltip_text(), "Pick from screen")

    def test_tiled_popovers(self):
        self.w.files.control.set_active(True)
        settle()
        files = self.w.files.control.get_popover()
        normal_height = files.get_allocated_height()
        self.w.files.control.set_active(False)
        self.w.timer_button.clicked()
        settle()
        panel = self.w.timers.settings
        normal_width = panel.popup.get_allocated_width()
        self.w.resize(660, 470)
        settle()
        self.assertLess(panel.popup.get_allocated_width(), normal_width)
        self.assertLess(panel.popup.get_allocated_height(), self.w.get_allocated_height())
        self.assertTrue(panel.accept.get_mapped())
        panel.presets[15].clicked()
        self.assertEqual(panel.minutes.get_value(), 15)
        panel.close()
        self.w.files.control.set_active(True)
        settle()
        self.assertLess(files.get_allocated_height(), normal_height)
        self.assertTrue(self.w.files.rows["export_pdf"].get_mapped())
        self.w.files.control.set_active(False)

    def test_tiled_dialogs(self):
        self.w.show_shortcuts()
        settle()
        editor = self.w.shortcut_editor
        width, height = editor.get_size()
        self.assertEqual(editor.edit.get_tooltip_text(), "Change shortcut")
        self.w.resize(660, 470)
        settle()
        self.assertLess(editor.get_size().width, width)
        self.assertLess(editor.get_size().height, height)
        self.assertTrue(editor.reset_all.get_mapped())
        self.assertEqual(editor.edit.get_tooltip_text(), "Change shortcut")
        self.assertGreater(editor.table.get_allocated_height(), 60)
        editor.destroy()
        self.w.files.choose("export_pdf")
        settle()
        dialog = self.w.chooser
        self.assertEqual(dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT).get_tooltip_text(), "Save")
        minimum = dialog.get_preferred_size()[0]
        self.assertLessEqual(dialog.get_size().width, max(minimum.width, self.w.get_allocated_width()))
        self.assertLessEqual(dialog.get_size().height, max(minimum.height, self.w.get_allocated_height()))
        dialog.response(Gtk.ResponseType.CANCEL)
        self.assertIsNone(self.w.chooser)
