"""Interactions between Pin snapshot, the live block, and lesson history."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import cairo
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from calculator import BrowserTab
from calculatorframe import CalculatorFrame
from canvas import Stroke, visible_layers, visible_page_items
from lessonboard import LessonWindow
from lessonfiles import lesson_snapshot
from pageitems import CalculatorItem, CodeItem, ImageItem, WebItem
from projectfile import load_project, save_project


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class PinTests(unittest.TestCase):
    def setUp(self):
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.w.select_tool("pointer")
        self.b, self.editor = self.w.board, self.w.calculator
        self.geo = 0, 0, 1200, 750
        self.b._geometry = lambda: self.geo
        self.b._size = lambda: self.geo[2:]
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 320, 200)

    def live(self, block=CalculatorItem, pos=(.05, .15), width=.35, crop=None):
        ed = self.editor
        ed._make_controls()
        item = block(self.surface, pos, width, crop=crop)
        self.b.insert_items((item,))
        self.b.clear_selection()
        self.b.calculator_frame = CalculatorFrame(self.b, item)
        tab = Mock(browser=block is WebItem, ready=True, failed=False, disposed=False,
                   playing=False, generation=1, has_frame=True, capturing=False)
        tab.page.return_value = self.w.pages[0]
        tab.resize.side_effect = lambda *args: BrowserTab.resize(tab, *args)
        tab.view.get_scale_factor.return_value = 1
        ed.active = ed.tabs[item.key] = tab
        ed.item = item
        ed.reposition()
        return tab, item

    def reply(self, tab):
        self.editor.pin_button.clicked()
        tab.web.snapshot.call_args.args[0](self.surface)

    def test_live_pin_preserves_controls_and_only_inserts_visible_crop(self):
        tab, src = self.live(WebItem, width=.22, crop=(0, 0, 160, 200))
        tab.playing = True
        tab.web.set_zoom.reset_mock()
        tab.view.set_size_request.reset_mock()
        self.reply(tab)
        original, pin = self.b.visible_items()
        self.assertIs(src, original)
        self.assertIs(self.editor.active, tab)
        self.assertIs(self.editor.item, src)
        self.assertFalse(self.b.selected_objects)
        self.assertIs(type(pin), ImageItem)
        self.assertIsNone(pin.crop)
        self.assertEqual(pin.surface.get_width(), 160)
        self.assertEqual(pin.rect(self.geo)[2:], src.rect(self.geo)[2:])
        self.assertAlmostEqual(pin.rect(self.geo)[0], src.rect(self.geo)[0]+264+16)
        tab.web.mute.assert_not_called()
        tab.web.set_zoom.assert_not_called()
        tab.view.set_size_request.assert_not_called()
        tab.capture.assert_not_called()
        self.assertEqual(len(self.editor.tabs), 1)
        self.reply(tab)
        self.assertEqual(len(self.b.visible_items()), 3)
        self.assertNotEqual(pin.pos, self.b.visible_items()[-1].pos)

    def test_staggered_pin_single_undo_and_project_roundtrip(self):
        tab, src = self.live(pos=(.15, .15), width=.7)
        mark = Stroke((0, 0, 1), .01, [(.02, .02), (.3, .02)])
        self.b.insert_items((), (mark,))
        self.b.clear_selection()
        self.reply(tab)
        original, pin = self.b.visible_items()
        self.assertIs(original, src)
        self.assertIsNone(self.editor.item)
        self.assertEqual(self.b.selected_objects, {pin})
        for actual, expected in zip(pin.rect(self.geo), (204, 136.5, 840, 525)):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(visible_layers(self.b._strokes), (original, mark, pin))
        self.w.undo()
        self.assertEqual(visible_layers(self.b._strokes), (src, mark))
        self.w.redo()
        self.assertEqual(visible_layers(self.b._strokes), (original, mark, pin))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pinned.lb"
            save_project(path, lesson_snapshot(self.w), 0)
            pages, _ = load_project(path)
            items = visible_page_items(pages[0][2])
            self.assertEqual([type(i) for i in items], [ImageItem, ImageItem])
            self.assertEqual(items[1].pos, pin.pos)

    def test_ignore_duplicate_click_failed_capture_navigation_and_old_page(self):
        tab, src = self.live()
        for _ in range(2):
            self.editor.pin_button.clicked()
        self.assertEqual(tab.web.snapshot.call_count, 1)
        tab.web.snapshot.call_args.args[0](None)
        self.assertEqual(self.b.visible_items(), (src,))
        self.editor.pin_button.clicked()
        tab.uri = "https://example.org/"
        tab.web.snapshot.call_args.args[0](self.surface)
        self.assertEqual(self.b.visible_items(), (src,))
        self.editor.pin_button.clicked()
        callback = tab.web.snapshot.call_args.args[0]
        self.w.add_blank_page()
        callback(self.surface)
        self.assertFalse(self.b.visible_items())
        self.assertIsNone(self.w.pins.cancel_capture)

    def test_full_width_pin_staggers_vertically_in_portrait(self):
        self.geo = (0, 0, 500, 540)
        tab, src = self.live(pos=(0, .21), width=1)
        self.reply(tab)
        original, pin = self.b.visible_items()
        self.assertIs(original, src)
        x, y, width, height = src.rect(self.geo)
        self.assertEqual(pin.rect(self.geo), (x, y+24, width, height))

    def test_active_code_pins_current_draft_and_keeps_editing(self):
        self.w.new_code(70, 100, 300)
        code = self.w.code_editor
        code.buffer.set_text("print(42)")
        while Gtk.events_pending():
            Gtk.main_iteration()
        self.assertTrue(self.w.code_pin.get_visible())
        self.assertFalse(self.w.code_pin.get_label())
        expected = code.rect[2:]
        self.w.code_pin.clicked()
        src, pin = self.b.visible_items()
        self.assertIs(code.original, src)
        self.assertEqual(src.text, "print(42)")
        self.assertEqual(pin.rect(self.geo)[2:], expected)
        code.buffer.set_text("print(99)")
        code.finish()
        self.assertEqual(self.b.visible_items()[0].text, "print(99)")
        self.w.undo()
        self.assertEqual(self.b.visible_items(), (src, pin))
        self.w.undo()
        self.assertEqual(self.b.visible_items(), (src,))

    def check_live_delete(self, kind):
        tab, item = self.live(kind, width=.1)
        tab.web.playing_audio.return_value = False
        ed = self.editor
        ed.controls.show()
        ed.version.set_visible(kind is CalculatorItem)
        ed.webbar.set_visible(kind is WebItem)
        for width in (120, 800, 120):
            ed._adapt_controls(width)
            self.assertTrue(ed.delete_button.get_visible())
            self.assertEqual(ed.delete_button.get_tooltip_text(), "Delete")
            self.assertEqual(ed.delete_button.get_image().get_icon_name()[0], "user-trash-symbolic")
            self.assertEqual(ed.controls.get_children()[-2:], [ed.delete_button, ed.more])
            self.assertTrue(ed.pin_button.get_visible())
        ed.delete_button.clicked()
        self.assertIsNone(ed.active)
        self.assertFalse(ed.controls.get_visible())
        self.assertFalse(self.b.visible_items())
        self.w.undo()
        self.assertEqual(self.b.visible_items(), (item,))

    def test_narrow_browser_delete_and_undo(self):
        self.check_live_delete(WebItem)

    def test_narrow_desmos_delete_and_undo(self):
        self.check_live_delete(CalculatorItem)

    def test_narrow_browser_keeps_camera_and_restores_address(self):
        self.live(WebItem, width=.1)
        ed = self.editor
        self.assertTrue(ed.more.get_visible())
        self.assertTrue(ed.pin_button.get_visible())
        self.assertFalse(ed.pin_button.get_label())
        self.assertIs(ed.webbar.address.get_parent(), ed.overflow)
        ed._adapt_controls(800)
        self.assertFalse(ed.more.get_visible())
        self.assertIs(ed.webbar.address.get_parent(), ed.webbar)
        self.assertIs(ed.webbar.navigation.get_parent(), ed.webbar)

    def test_table_pin_freezes_current_draft_and_only_visible_cells(self):
        from pageitems import TableItem
        from pincode import table_frame
        table = TableItem((.12, .3), .28, .16, (("X", "hidden"), ("1", "2")), crop=(0, 0, 1, 2))
        self.b.insert_items([table])
        x, y, w, h = table.cell_rect(self.geo, 0, 0)
        self.w.tables.edit(table, (x+w/2, y+h/2))
        self.w.tables.entry.set_text("Draft")
        self.w.code_pin.clicked()
        original, pin = self.b.visible_items()
        self.assertIs(type(pin), ImageItem)
        self.assertEqual(original.cells[0], ("Draft", "hidden"))
        self.assertEqual(original.rect(self.geo)[2:], pin.rect(self.geo)[2:])
        expected = table_frame(self.b, original.edited(0, 1, "different"))
        frozen = bytes(pin.surface.get_data())
        self.assertEqual(frozen, bytes(expected.get_data()))
        self.w.tables.edit(original, (x+w/2, y+h/2))
        self.w.tables.entry.set_text("Next")
        self.w.tables.finish()
        self.assertEqual(self.b.visible_items()[0].cells[0][0], "Next")
        self.assertEqual(frozen, bytes(pin.surface.get_data()))
        self.w.undo()
        self.w.undo()
        self.assertEqual(self.b.visible_items(), (original,))

    def test_selected_code_pin_and_no_room(self):
        item = CodeItem("x = 4", (.1, .2), 1200, width=320)
        self.b.insert_items((item,))
        self.assertTrue(self.w.pin_action.get_visible())
        self.w.pin_action.clicked()
        src, pin = self.b.visible_items()
        self.assertIs(src, item)
        self.assertIs(type(pin), ImageItem)
        self.w.undo()
        self.assertEqual(self.b.visible_items(), (item,))
        background = ImageItem(self.surface, (0, 0), 1)
        self.b.insert_items((background,))
        self.assertFalse(self.w.pin_action.get_visible())
        self.b._selection.select((item,))
        with patch.object(self.w, "message") as notice:
            self.w.pin_action.clicked()
            notice.assert_not_called()
        src, bg, pin = self.b.visible_items()
        self.assertIs(src, item)
        self.assertIs(bg, background)
        self.assertEqual(self.b.selected_objects, {pin})
        self.assertEqual(src.rect(self.geo)[2:], pin.rect(self.geo)[2:])
