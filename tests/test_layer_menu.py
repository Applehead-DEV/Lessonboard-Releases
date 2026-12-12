"""Selection menu controls and copied page stacking order."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from pageitems import WebItem
from textlayer import TextItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class LayerMenuTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("pointer")
        self.board = self.w.board
        self.text = TextItem("A", "#111111", 16, (.2, .2), 600)
        self.ink = Stroke((0, 0, 1), .02, [(.15, .2), (.3, .4)])

    def layer_menu(self):
        menu = self.w.selection_more
        menu.set_active(True)
        layers = next(b for b in menu.get_popover().get_child().get_children() if b.get_label() == "Layers")
        layers.set_active(True)
        return {b.get_label(): b for b in layers.get_popover().get_child().get_children()}

    def test_menu_boundary_actions_and_undo(self):
        self.board.insert_items((self.text,), (self.ink,))
        self.board._selection.select((self.text,))
        entries = self.layer_menu()
        self.assertEqual(set(entries), {"Bring to front", "Move forward", "Move backward", "Send to back"})
        self.assertFalse(entries["Move backward"].get_sensitive())
        self.assertFalse(entries["Send to back"].get_sensitive())
        self.assertTrue(entries["Move forward"].get_sensitive())
        entries["Bring to front"].clicked()
        self.assertFalse(self.w.selection_more.get_active())
        self.assertEqual(self.board.selected_objects, {self.text})
        entries = self.layer_menu()
        self.assertFalse(entries["Bring to front"].get_sensitive())
        self.assertFalse(entries["Move forward"].get_sensitive())
        self.assertTrue(entries["Send to back"].get_sensitive())
        entries["Move backward"].clicked()
        self.w.undo()
        self.assertFalse(self.board.can_move_layer("front"))

    def test_duplicate_preserves_mixed_layers_with_new_web_identity(self):
        web = WebItem(cairo.ImageSurface(cairo.FORMAT_ARGB32, 80, 40), (.2, .2), .25)
        self.board.insert_items((web, self.text), (self.ink,))
        self.board._selection.select((web,))
        self.assertTrue(self.board.move_layer("front"))
        page = self.w.pages[0]
        with patch.object(self.w.calculator, "open"):
            self.w.duplicate_preview_page(page)
        duplicate = next(item for item in self.board.visible_items() if isinstance(item, WebItem))
        self.assertIsNot(duplicate.key, web.key)
        self.board._selection.select((duplicate,))
        self.assertFalse(self.board.can_move_layer("front"))
        self.board._selection.select((self.ink,))
        self.assertTrue(self.board.can_move_layer("backward"))
        self.assertTrue(self.board.can_move_layer("forward"))
