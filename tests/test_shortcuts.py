import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from shortcuts import Shortcuts


def press(key, state=0):
    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.keyval = key
    event.state = Gdk.ModifierType(state)
    return event


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class ShortcutTests(unittest.TestCase):
    def test_web_and_code_shortcuts_on_board_and_in_editor(self):
        from lessonboard import LessonWindow
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            try:
                w.add_blank_page()
                w.show_shortcuts()
                rows = {row[0]: row[2] for row in w.shortcut_editor.model}
                w.shortcut_editor.destroy()
                for action, key, button in (("calculator", Gdk.KEY_d, w.calculator_button),
                                            ("browser", Gdk.KEY_b, w.browser_button),
                                            ("code", Gdk.KEY_k, w.code_button)):
                    label = Gdk.keyval_name(key).upper()
                    self.assertEqual(rows[action], label)
                    self.assertIn(f"({label})", button.get_tooltip_text())
                with patch.object(w.calculator, "insert") as insert:
                    self.assertTrue(w.key_press(w, press(Gdk.KEY_d)))
                    insert.assert_called_once_with(browser=False)
                    self.assertTrue(w.key_press(w, press(Gdk.KEY_b)))
                    insert.assert_called_with(browser=True)
                    self.assertTrue(w.key_press(w, press(Gdk.KEY_k)))
                    self.assertEqual(w.tool, "code")
                    w.text_overlay.edit(None, (.2, .2))
                    for key in (Gdk.KEY_d, Gdk.KEY_b, Gdk.KEY_k):
                        self.assertFalse(w.key_press(w, press(key)))
                    self.assertTrue(w.board.editing_text)
                    self.assertEqual(insert.call_count, 2)
            finally:
                w.destroy()

    def test_existing_custom_shortcuts_take_priority_over_new_defaults(self):
        saved = {"duplicate_page": "d", "pan": "b", "pen": "k", "eraser": "j"}
        keys = Shortcuts(saved)
        for key, action in ((Gdk.KEY_d, "duplicate_page"), (Gdk.KEY_b, "pan"),
                            (Gdk.KEY_k, "pen"), (Gdk.KEY_j, "eraser")):
            self.assertEqual(keys.lookup(press(key)), action)
        for action in ("calculator", "browser", "code"):
            self.assertEqual(keys.keys[action], ())
            self.assertEqual(saved[action], "")
            with self.assertRaises(ValueError):
                keys.assign(action, None)
        keys.assign("pan", None)
        keys.assign("browser", None)
        keys.assign("calculator", "g")
        restored = Shortcuts(saved.copy())
        self.assertEqual(restored.lookup(press(Gdk.KEY_b)), "browser")
        self.assertEqual(restored.lookup(press(Gdk.KEY_g)), "calculator")
        self.assertEqual(restored.lookup(press(Gdk.KEY_d)), "duplicate_page")
        self.assertEqual(restored.lookup(press(Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK)), "bold")

    def test_shortcut_editor_and_persistence(self):
        from lessonboard import LessonWindow
        from preferences import Preferences
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            try:
                self.assertIsNone(w.shortcut_editor)
                self.assertTrue(w.key_press(w, press(Gdk.KEY_F1)))
                editor = w.shortcut_editor
                editor.search.set_text("blank page")
                editor.refresh()
                self.assertEqual(len(editor.model), 1)
                editor.table.get_selection().select_path(0)
                editor.apply("new_page", "<Control>v")
                self.assertIn("Paste", editor.status.get_text())
                self.assertFalse(w.prefs.shortcuts)
                editor.edit.clicked()
                dialog = next(t for t in Gtk.Window.list_toplevels() if t.get_transient_for() == editor)
                dialog.emit("key-press-event", press(Gdk.KEY_j, Gdk.ModifierType.CONTROL_MASK))
                self.assertIn("J", w.insert_page_button.get_tooltip_text())
                editor.destroy()
                ctrl = Gdk.ModifierType.CONTROL_MASK
                self.assertFalse(w.key_press(w, press(Gdk.KEY_m, ctrl)))
                self.assertTrue(w.key_press(w, press(Gdk.KEY_j, ctrl)))
                self.assertEqual(len(w.pages), 1)
            finally:
                w.destroy()
            restored = Shortcuts(Preferences().shortcuts)
            self.assertEqual(restored.lookup(press(Gdk.KEY_j, ctrl)), "new_page")
            restored.assign("new_page", "")
            self.assertIsNone(restored.lookup(press(Gdk.KEY_j, ctrl)))
            restored.assign("new_page", None)
            self.assertEqual(restored.lookup(press(Gdk.KEY_m, ctrl)), "new_page")

    def test_escape_closes_only_the_topmost_menu_or_dialog(self):
        from lessonboard import LessonWindow
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            try:
                w.add_blank_page()
                for menu in (w.pen_button, w.eraser_button, w.line_button, w.shape_button,
                             w.add_page_button, w.insert_table_button, w.files.control, w.actions_button):
                    menu.set_active(True)
                    self.assertTrue(menu.get_active())
                    tool = w.tool
                    self.assertTrue(w.key_press(w, press(Gdk.KEY_Escape)))
                    self.assertFalse(menu.get_active())
                    self.assertEqual(w.tool, tool)
                w.show_shortcuts()
                editor = w.shortcut_editor
                editor.apply("pan", "j")
                editor.search.set_text("pan")
                editor.reset_all.clicked()
                prompt = next(t for t in Gtk.Window.list_toplevels() if t.get_transient_for() == editor)
                prompt.emit("key-press-event", press(Gdk.KEY_Escape))
                self.assertIs(w.shortcut_editor, editor)
                self.assertEqual(w.shortcuts.lookup(press(Gdk.KEY_j)), "pan")
                editor.search.grab_focus()
                editor.emit("key-press-event", press(Gdk.KEY_Escape))
                self.assertIsNone(w.shortcut_editor)
            finally:
                w.destroy()

    def test_restore_all_shortcuts_with_confirmation(self):
        from lessonboard import LessonWindow
        from preferences import Preferences
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            try:
                w.show_shortcuts()
                editor = w.shortcut_editor
                self.assertFalse(editor.reset_all.get_sensitive())
                editor.apply("redo", "")
                editor.apply("pan", "<Control>y")
                editor.search.set_text("pan")
                editor.refresh()
                self.assertTrue(editor.reset_all.get_sensitive())
                for response in (Gtk.ResponseType.CANCEL, Gtk.ResponseType.ACCEPT):
                    editor.reset_all.clicked()
                    dialog = next(t for t in Gtk.Window.list_toplevels() if t.get_transient_for() == editor)
                    dialog.response(response)
                    if response == Gtk.ResponseType.CANCEL:
                        self.assertEqual(w.shortcuts.lookup(press(Gdk.KEY_y, Gdk.ModifierType.CONTROL_MASK)), "pan")
                        self.assertEqual(w.prefs.shortcuts["redo"], "")
                self.assertEqual(w.shortcuts.keys, w.shortcuts.defaults)
                self.assertFalse(w.prefs.shortcuts)
                self.assertFalse(editor.reset_all.get_sensitive())
                self.assertEqual(editor.search.get_text(), "pan")
                self.assertEqual(w.shortcuts.lookup(press(Gdk.KEY_y, Gdk.ModifierType.CONTROL_MASK)), "redo")
            finally:
                w.destroy()
            self.assertFalse(Preferences().shortcuts)

    def test_tool_defaults_menu_labels_and_custom_hints(self):
        from lessonboard import LessonWindow
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            self.addCleanup(w.destroy)
            w.add_blank_page()
            self.assertEqual([b.get_label() for b in (w.insert_page_button, w.add_files_button,
                                                      w.import_here_button)],
                             ["Add blank page", "Import as separate page", "Import on this page"])
            self.assertTrue(all(w.shortcuts.keys.values()))
            shift = Gdk.ModifierType.SHIFT_MASK
            for key, kind in ((Gdk.KEY_x, "axes"), (Gdk.KEY_q, "quadrant")):
                self.assertTrue(w.key_press(w, press(key)))
                self.assertEqual(w.board.shape_kind, kind)
                self.assertIn(w.shortcuts.label(kind), w.shape_choices[kind].get_tooltip_text())
            self.assertTrue(w.key_press(w, press(Gdk.KEY_t, shift)))
            self.assertTrue(w.insert_table_button.get_active())
            w.close_tool_menus()
            for key, watch in ((Gdk.KEY_w, True), (Gdk.KEY_m, False)):
                self.assertTrue(w.key_press(w, press(key)))
                panel = w.timers.settings
                self.assertEqual(panel.watch, watch)
                panel.popup.destroy()
                w.timers.settings = None
                w.board.grab_focus()
            with patch.object(w, "choose_files") as choose:
                self.assertTrue(w.key_press(w, press(Gdk.KEY_i, shift | Gdk.ModifierType.CONTROL_MASK)))
                choose.assert_called_once_with(insert=True)
            w.shortcuts.assign("stopwatch", "j")
            w.refresh_shortcut_hints()
            self.assertEqual(w.add_page_button.get_tooltip_text(), "Add")
            self.assertEqual(w.files.control.get_tooltip_text(), "File")
            for name, title in (("pointer", "Pointer"), ("pen", "Pen"), ("line", "Line"),
                                ("eraser", "Eraser"), ("shape", "Shape"), ("text", "Text"),
                                ("table", "Table"), ("code", "Code"), ("calculator", "Desmos"),
                                ("browser", "Browser"), ("pan", "Pan"), ("timer", "Timer")):
                widget = getattr(w, ("insert_table" if name == "table" else name) + "_button")
                self.assertEqual(widget.get_tooltip_text(), w.shortcut_hint(name, title))
            for action, widget, title in (("fullscreen", w.present_button, "Full screen"),
                                          ("fit", w.fit_button, "Reset View"),
                                          ("clear", w.clear_button, "Clear all")):
                self.assertEqual(widget.get_tooltip_text(), w.shortcut_hint(action, title))
            for theme, title in (("day", "Dark mode"), ("dark", "Day mode")):
                w.prefs.theme = theme
                w.apply_theme()
                self.assertEqual(w.theme_button.get_tooltip_text(), w.shortcut_hint("theme", title))
            self.assertEqual(w.timers.open().modes[1].get_tooltip_text(), "Stopwatch (J)")
            w.timers.settings.close()
            saved = {"pen": "w", "eraser": "x"}
            keys = Shortcuts(saved)
            self.assertEqual(keys.lookup(press(Gdk.KEY_w)), "pen")
            self.assertFalse(keys.keys["stopwatch"])
            self.assertFalse(keys.keys["axes"])

    def test_custom_printable_shortcut_yields_to_text_entry(self):
        from lessonboard import LessonWindow
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            w = LessonWindow(None)
            try:
                w.add_blank_page()
                w.shortcuts.assign("new_page", "j")
                w.text_overlay.edit(None, (.2, .2))
                self.assertFalse(w.key_press(w, press(Gdk.KEY_j)))
                self.assertEqual(len(w.pages), 1)
                self.assertTrue(w.board.editing_text)
            finally:
                w.destroy()
