"""The touch targets for copying and removing a page must stay separated."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class PreviewActionTests(unittest.TestCase):
    def test_finger_suppresses_pointer_hints_but_keeps_keyboard_hints(self):
        from pagesidebar import PageSidebar

        sidebar = PageSidebar.__new__(PageSidebar)
        button = sidebar._button()
        self.addCleanup(button.destroy)
        button.set_tooltip_text("Page 2")
        tooltip = Gtk.Tooltip()
        sidebar._finger_down()
        self.assertFalse(button.emit("query-tooltip", 0, 0, False, tooltip))
        self.assertTrue(button.emit("query-tooltip", 0, 0, True, tooltip))
        sidebar._finger = False
        self.assertTrue(button.emit("query-tooltip", 0, 0, False, tooltip))

    def test_duplicate_miss_stays_clear_of_remove(self):
        from documents import BlankDocument
        from pagesidebar import PageSidebar, _PreviewRow

        for document in (BlankDocument(16, 9, (1, 1, 1)), SimpleNamespace(name="Imported page")):
            with self.subTest(document=document.name):
                host = Mock()
                host.shortcut_hint.side_effect = lambda action, name: name
                sidebar = PageSidebar.__new__(PageSidebar)
                sidebar.window = host
                sidebar._finger = False
                page = SimpleNamespace(document=document)
                row = _PreviewRow(sidebar, page)
                row.update(0, True, 2, False)
                frame = Gtk.OffscreenWindow()
                self.addCleanup(frame.destroy)
                frame.add(row)
                frame.set_default_size(PageSidebar.PANEL_WIDTH - 6,
                                       PageSidebar.BASE_HEIGHT + PageSidebar.ACTION_HEIGHT - 3)
                frame.show_all()
                for control in row.actions.get_children():
                    if isinstance(control, Gtk.Button):
                        self.assertGreaterEqual(control.get_allocated_width(), 40)
                        self.assertGreaterEqual(control.get_allocated_height(), 40)
                copy = row.duplicate.get_allocation()
                remove = row.remove_button.get_allocation()
                self.assertGreaterEqual(remove.x - copy.x - copy.width, 40)
                self.assertLess(copy.x + copy.width // 2 + 16, copy.x + copy.width)
                row.duplicate.clicked()
                host.duplicate_preview_page.assert_called_once_with(page)
                host.remove_preview_page.assert_not_called()
                row.remove_button.clicked()
                host.remove_preview_page.assert_called_once_with(page)
