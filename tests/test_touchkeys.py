"""Exercise virtual keys through real focused editors without desktop input."""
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
from touchkeys import send_key


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class TouchKeyTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=folder.name, XDG_STATE_HOME=folder.name)
        env.start()
        self.addCleanup(env.stop)
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.pad = self.w.keyboard

    def press(self, key, *modifiers):
        return send_key(self.pad, self.w.get_focus(), key, modifiers)

    def test_qwerty_buttons_keep_text_focus_and_reset_modifiers(self):
        self.w.select_tool("text")
        self.w.text_overlay.edit(None, (.2, .2))
        field = self.w.text_controls.view
        buffer = field.get_buffer()
        self.pad.toggle()

        def type_keys(*keys):
            for name in keys:
                self.pad.keys[name].clicked()
                self.assertIs(self.w.get_focus(), field)

        type_keys("RightShift", "a", "b", "Shift", "1", "Enter", "c")
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "Ab!\nc")
        type_keys("RightCtrl", "a", "Delete", "d")
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "d")

    def test_table_navigation_and_line_breaks(self):
        from tableitem import TableItem

        table = TableItem((.25, .25), .4, .2, (("", ""), ("", "")))
        self.w.board.insert_items((table,))
        cells = self.w.tables
        cells.open_cell(table, 0, 0)
        cells.entry.set_text("ABC")
        self.press("End")
        self.press("Enter", "Shift")
        self.press("Enter", "Alt")
        self.assertEqual(cells.entry.get_text(), "ABC\n\n")
        self.press("Tab")
        self.assertEqual((cells.row, cells.col), (0, 1))
        self.press("Tab", "Shift")
        self.assertEqual((cells.row, cells.col), (0, 0))
        self.press("Enter")
        self.assertEqual((cells.row, cells.col), (1, 0))
        self.press("Right")
        self.assertEqual((cells.row, cells.col), (1, 1))
        self.press("Tab")
        self.assertEqual((cells.row, cells.col), (0, 0))
        self.assertEqual(cells.entry.get_text(), "ABC\n\n")

    def test_code_indent_and_newline(self):
        from codeitem import CodeItem
        editor = self.w.code_editor
        block = CodeItem(text="abc", pos=(.2, .2), fit_width=800, width=230, indent_width=4)
        self.w.board.insert_items([block])
        editor.open(block)
        buf = editor.buffer
        self.press("Home")
        self.press("Tab")
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), "    abc")
        self.press("Tab", "Shift")
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), "abc")
        self.press("End")
        self.press("Enter", "Shift")
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), "abc\n")
        self.press("Backspace")
        self.assertEqual(buf.get_text(*buf.get_bounds(), True), "abc")

    def test_entry_shortcuts_and_focus_safety(self):
        field = Gtk.Entry()
        self.w.overlay.add_overlay(field)
        field.show()
        field.grab_focus()
        field.set_text("ABC")
        self.press("Home")
        self.press("Right", "Shift")
        self.press("Delete")
        self.assertEqual(field.get_text(), "BC")
        self.press("a", "Ctrl")
        self.assertEqual(field.get_selection_bounds(), (0, 2))
        # Stop the default action so a local test cannot overwrite the desktop clipboard.
        actions = []
        def clipboard(entry, signal):
            actions.append(signal)
            entry.stop_emission_by_name(signal)
        for shortcut, signal in (("c", "copy-clipboard"), ("x", "cut-clipboard"), ("v", "paste-clipboard")):
            field.connect(signal, clipboard, signal)
            self.press(shortcut, "Ctrl")
        self.assertEqual(actions, ["copy-clipboard", "cut-clipboard", "paste-clipboard"])
        self.press("Insert")
        self.assertTrue(field.get_overwrite_mode())
        self.press("Home")
        self.press("Delete")
        self.assertEqual(field.get_text(), "C")
        seen = []
        field.connect("activate", lambda *_: seen.append(True))
        self.press("Enter")
        self.assertEqual(seen, [True])
        self.w.board.grab_focus()
        self.assertFalse(send_key(self.pad, field, "Backspace", ()))
        self.assertEqual(field.get_text(), "C")

    def test_field_receives_navigation_keys_without_desktop_injection(self):
        self.w.select_tool("text")
        self.w.text_overlay.edit(None, (.2, .2))
        field = self.w.text_controls.view
        received = []

        def capture(view, event):
            received.append((event.keyval, event.state, event.send_event))
            return True

        field.connect("key-press-event", capture)
        for name, keyval in (("PageUp", Gdk.KEY_Page_Up), ("PageDown", Gdk.KEY_Page_Down),
                             ("Left", Gdk.KEY_Left), ("Right", Gdk.KEY_Right),
                             ("Up", Gdk.KEY_Up), ("Down", Gdk.KEY_Down),
                             ("F2", Gdk.KEY_F2), ("F12", Gdk.KEY_F12)):
            self.press(name, "Shift")
            self.assertEqual(received.pop(), (keyval, Gdk.ModifierType.SHIFT_MASK, True))

    def test_text_selection_and_window_shortcuts(self):
        self.w.select_tool("text")
        self.w.text_overlay.edit(None, (.2, .2))
        buffer = self.w.text_controls.buffer
        buffer.set_text("ABC")
        self.press("a", "Ctrl")
        self.press("Backspace")
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "")
        self.press("Enter")
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "\n")
        window_keys = []
        self.w.connect("key-press-event", lambda _, e: window_keys.append(e.keyval))
        for key, modifiers in (("F4", ("Alt",)), ("m", ("Ctrl",)), ("F1", ())):
            self.press(key, *modifiers)
        self.assertEqual(window_keys, [])
        self.assertEqual(len(self.w.pages), 1)
        self.assertEqual(buffer.get_text(*buffer.get_bounds(), True), "\n")
