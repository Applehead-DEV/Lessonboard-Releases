"""End-to-end group commands on the same selection the teacher manipulates."""
from pathlib import Path
import sys
import unittest
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, Gdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke, visible_layers
from lessonboard import LessonWindow
from pageitems import ShapeItem, TableItem, ImageItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class GroupControlTests(unittest.TestCase):
    def setUp(self):
        self.w = w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        w.select_tool("pointer")
        self.b = w.board
        self.table = TableItem((.15, .3), .15, .1, (("Before", "After"),))
        self.shape = ShapeItem("axes", (.37, .38), .12, .12, (0,0,0), .004, 1)
        self.pen = Stroke((1,0,0), .006, [(.36,.34),(.38,.42)])
        self.b.insert_items([self.table, self.shape], [self.pen], (0, 2, 1))

    def shortcut(self, shift):
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_g
        event.state = Gdk.ModifierType.CONTROL_MASK
        if shift:
            event.state |= Gdk.ModifierType.SHIFT_MASK
        self.assertTrue(self.w.key_press(self.w, event))

    def test_toolbar_menu_shortcuts_and_history(self):
        b, w = self.b, self.w
        before = visible_layers(b._strokes)
        self.assertTrue(w.group_button.get_visible() and w.group_action.get_visible())
        self.assertIn("Ctrl+G", w.group_button.get_tooltip_text())
        self.assertFalse(w.ungroup_button.get_visible())
        self.assertFalse(w.code_pin.get_visible())
        self.shortcut(False)
        self.assertTrue(b.is_grouped_selection())
        self.assertFalse(w.group_button.get_visible() or w.group_action.get_visible())
        self.assertTrue(w.ungroup_button.get_visible() and w.ungroup_action.get_visible())
        self.assertTrue(w.code_pin.get_visible() and w.pin_action.get_visible())
        self.assertTrue(all(btn.get_visible() for btn in w.flip_buttons))
        self.assertFalse(b.group_selection())
        members = visible_layers(b._strokes)
        self.assertEqual(list(map(type, before)), list(map(type, members)))
        w.undo()
        self.assertEqual(visible_layers(b._strokes), before)
        self.assertFalse(b.is_grouped_selection())
        w.redo()
        self.assertTrue(b.is_grouped_selection())
        w.ungroup_action.clicked()
        self.assertTrue(all(o.group_id is None for o in b.selected_objects))
        w.group_button.clicked()
        self.assertTrue(b.is_grouped_selection())
        self.shortcut(True)
        self.assertFalse(b.is_grouped_selection())
        self.assertFalse(b.ungroup_selection())

    def test_group_table_double_tap_pin_park_duplicate_delete(self):
        b, w = self.b, self.w
        w.group_action.clicked()
        members = b.selected_objects
        b.clear_selection()
        x, y, width, height = self.table.rect(b._geometry())
        for _ in range(2):
            b._begin(None, x + width*.25, y + height*.5)
            b._end(None, 0, 0)
        self.assertEqual(b.selected_objects, members)
        self.assertIsNone(w.tables.item)
        w.code_pin.clicked()
        still, = [item for item in b.visible_items() if isinstance(item, ImageItem)]
        self.assertIsNone(still.group_id)
        b._selection.select(members)
        b.parking.park("left", .5)
        self.assertEqual(visible_layers(b._strokes), (still,))
        b.parking.restore(b.parking.groups()[0])
        self.assertTrue(b.is_grouped_selection())
        w.duplicate_selection()
        self.assertTrue(b.is_grouped_selection())
        self.assertFalse(members & b.selected_objects)
        self.assertEqual(len(b.selected_objects), 3)
        b.delete_selection()
        self.assertEqual(len(visible_layers(b._strokes)), 4)
        w.undo()
        self.assertEqual(len(visible_layers(b._strokes)), 7)
