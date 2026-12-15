"""Edit a web address without replacing the label or its formatting."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Pango

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from textlayer import Span


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class LinkEditorTests(unittest.TestCase):
    url = "https://example.org/lesson?a=1&b=2"

    def setUp(self):
        from lessonboard import LessonWindow
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=directory.name, XDG_STATE_HOME=directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("text")
        self.overlay = self.w.text_overlay
        self.overlay.edit(None, (.2, .3))
        self.c = self.w.text_controls
        self.buffer = self.c.buffer
        self.buffer.set_text("απ Test link.")
        self.i = self.buffer.get_iter_at_offset
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def open_link(self):
        c = self.c
        if c.more.get_visible() and c.link_button.is_ancestor(c.popup):
            c.more.set_active(True)
        c.link_button.clicked()
        self.assertFalse(c.more.get_active())
        self.assertTrue(c.link_popup.get_visible())
        self.assertIs(self.w.get_focus(), c.link_entry)
        self.assertTrue(self.overlay.owns_focus())

    def test_selected_unicode_label_keeps_styles_on_edit_and_remove(self):
        c = self.c
        self.buffer.select_range(self.i(3), self.i(7))
        c.bold_button.clicked()
        c._format("color", "#992233")
        self.buffer.select_range(self.i(8), self.i(12))
        c.italic_button.clicked()
        c.underline_button.clicked()
        original = c.draft()
        self.buffer.select_range(self.i(12), self.i(3))
        self.open_link()
        self.assertFalse(c.link_remove.get_sensitive())
        c.link_entry.set_text("  " + self.url + " ")
        c.link_apply.clicked()
        self.assertEqual(self.w.get_focus(), c.view)
        self.assertEqual(c._target()[:2], (12, 3))
        self.assertEqual(c.draft().text, original.text)
        self.assertEqual(c.draft().spans, (replace(original.spans[0], link=self.url),
                                          Span(7, 8, link=self.url),
                                          replace(original.spans[1], link=self.url)))
        self.assertEqual(c._tags["link", self.url].props.underline, Pango.Underline.SINGLE)
        self.assertGreater(c._tags["color", "#992233"].get_priority(),
                           c._tags["link", self.url].get_priority())
        self.buffer.place_cursor(self.i(5))
        self.open_link()
        self.assertEqual(c.link_entry.get_text(), self.url)
        new = "http://example.net/"
        c.link_entry.set_text(new)
        c.link_entry.emit("activate")
        self.assertEqual([s.link for s in c.draft().spans], [new]*3)
        self.open_link()
        self.assertTrue(c.link_remove.get_sensitive())
        c.link_remove.clicked()
        self.assertEqual(c.draft().spans, original.spans)
        self.assertEqual(c.draft().text, original.text)

    def test_whole_box_and_history(self):
        c = self.c
        self.overlay.finish()
        original = self.w.board.selected_text
        self.open_link()
        c.link_entry.set_text(self.url)
        c.link_apply.clicked()
        linked = self.w.board.selected_text
        self.assertEqual(linked.spans, (Span(0, len(original.text), link=self.url),))
        c._format("color", "#abc123")
        self.assertEqual(self.w.board.selected_text.spans[0].color, "#abc123")
        self.w.undo()
        self.assertEqual(self.w.board.visible_items(), (linked,))
        self.w.undo()
        self.assertEqual(self.w.board.visible_items(), (original,))
        self.w.redo()
        self.assertEqual(self.w.board.visible_items(), (linked,))

    def test_overflow_cancel_invalid_url_and_touch_keyboard(self):
        c = self.c
        c.item = self.overlay.item = replace(self.overlay.item, width=80)
        self.overlay.reposition()
        self.assertTrue(c.link_button.is_ancestor(c.popup))
        self.buffer.select_range(self.i(0), self.i(2))
        self.open_link()
        for text in ("", "not a URL", "file:///grades", "javascript:ignored"):
            c.link_entry.set_text(text)
            self.assertFalse(c.link_apply.get_sensitive())
            c.link_entry.emit("activate")
            self.assertTrue(c.link_popup.get_visible())
        c.link_entry.set_text(self.url)
        c.link_popup.popdown()
        self.assertFalse(c.draft().spans)
        self.assertEqual(c._target()[:2], (0, 2))
        self.open_link()
        c.link_entry.set_text("https://example.or")
        c.link_entry.set_position(-1)
        self.w.keyboard.show(c.link_entry, 150, 100)
        # Letters use insert-at-cursor. Only nonprinting keys use GTK
        # key events, which cannot type ordinary characters on all backends.
        self.assertTrue(c.link_entry.get_mapped())
        self.assertIs(self.w.get_focus(), c.link_entry)
        self.w.keyboard.keys["g"].clicked()
        self.assertEqual(c.link_entry.get_text(), "https://example.org")
        self.w.keyboard.keys["Enter"].clicked()
        self.assertTrue(self.w.board.editing_text)
        self.assertEqual(c.draft().spans, (Span(0, 2, link="https://example.org"),))
