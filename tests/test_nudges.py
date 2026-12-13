"""Arrow keys move entire selected objects, keeping alignment and identity."""
from pathlib import Path
import sys
from unittest import TestCase, skipUnless
from unittest.mock import patch

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke, visible_layers
from lessonboard import LessonWindow
from pageitems import CalculatorItem, CodeItem, ImageItem, LineItem, ShapeItem, TableItem, TextItem, WebItem


@skipUnless(Gtk.init_check()[0], "requires a GTK display")
class NudgeTests(TestCase):
    def setUp(self):
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("pointer")
        self.b = self.w.board
        self.b.grab_focus()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

    def key(self, key):
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval, event.state = key, 0
        self.assertTrue(self.w.key_press(self.w, event))

    def test_each_object_and_mixed_groups(self):
        b = self.b
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 90, 60)
        for item in (CodeItem("print(1)", (.2, .2), 900, width=120),
                     TableItem((.2, .3), .2, .1, (("A", "B"),)),
                     ImageItem(surface, (.2, .35), .15, crop=(10, 0, 80, 50)),
                     WebItem(surface, (.35, .4), .18), CalculatorItem(surface, (.55, .3), .14),
                     ShapeItem("axes", (.4, .4), .1, .1, (0, 0, 0), .004, 1),
                     LineItem((.3, .35), (.05, .01), .004, (0, 0, 0), 1, "end"),
                     TextItem("Note", "#000000", 16, (.4, .5), 900),
                     Stroke((1, 0, 0), .006, [(.2, .23), (.25, .3)])):
            with self.subTest(kind=type(item).__name__):
                if isinstance(item, Stroke):
                    b.insert_items([], [item])
                else:
                    b.insert_items([item])
                x, y, width, height = b.selection_rect()
                for key, dx, dy in ((Gdk.KEY_Right, 1, 0), (Gdk.KEY_Down, 1, 1),
                                    (Gdk.KEY_Left, 0, 1), (Gdk.KEY_Up, 0, 0)):
                    self.key(key)
                    for actual, expected in zip(b.selection_rect(), (x+dx, y+dy, width, height)):
                        self.assertAlmostEqual(actual, expected)
                if not isinstance(item, Stroke):
                    self.assertIs(next(iter(b.selected_objects)).key, item.key)
        b._selection.select(visible_layers(b._strokes))
        for grouped in (False, True):
            if grouped:
                self.assertTrue(b.group_selection())
            before = {item.key: item.pos for item in b.visible_items()}
            x, y, width, height = b.selection_rect()
            self.key(Gdk.KEY_KP_Right)
            for item in b.visible_items():
                self.assertAlmostEqual(item.pos[0], before[item.key][0] + 1/b._geometry()[2])
                self.assertAlmostEqual(item.pos[1], before[item.key][1])
            self.w.undo()
            self.assertAlmostEqual(b.selection_rect()[0], x)
            self.w.redo()
            self.assertAlmostEqual(b.selection_rect()[0], x+1)
            self.assertEqual(b.is_grouped_selection(), grouped)

    def test_scrolled_code_keeps_height_and_offset(self):
        b = self.b
        item = CodeItem("print(1)\n"*200, (.2, .48), 900, width=120)
        b.insert_items([item])
        b._scroll_code(item, 60)
        offset = b.code_positions[item.key]
        x, y, width, height = b.selection_rect()
        self.key(Gdk.KEY_Down)
        moved, = b.selected_objects
        self.assertAlmostEqual(b.selection_rect()[1], y+1)
        self.assertAlmostEqual(b.selection_rect()[3], height)
        self.assertEqual(b.code_positions[moved.key], offset)

    def test_page_edge_does_not_create_history_or_change_page(self):
        b = self.b
        b.insert_items([TableItem((0, 0), .15, .08, (("A",),))])
        history = tuple(b._strokes)
        with patch.object(self.w, "move_page") as move:
            self.key(Gdk.KEY_Left)
            self.key(Gdk.KEY_Up)
            self.assertEqual(tuple(b._strokes), history)
            move.assert_not_called()
            b.clear_selection()
            self.key(Gdk.KEY_Left)
            move.assert_called_once_with(-1)
