"""Exercise table placement and cell edits through the normal lesson history."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import os
import sys

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import visible_layers, visible_page_items, Stroke
from documents import BlankDocument, PdfDocument
from lessonfiles import lesson_snapshot
from pageitems import PageAddition
from pdfexport import write_pdf
from projectfile import load_project, save_project
from tableitem import TableItem


class TableTests(TestCase):
    def test_edges_and_scale(self):
        for geo in ((50, 60, 900, 540), (-55, -20, 500, 1200)):
            x, y, w, h = geo
            for pt in ((x, y), (x+w, y+h)):
                table = TableItem.at_point(pt, geo, 8, 8)
                a, b, tw, th = table.rect(geo)
                self.assertTrue(a >= x and b >= y and a+tw <= x+w+.01 and b+th <= y+h+.01)
                self.assertEqual(table.cell_at((a+tw, b+th), geo), (7, 7))
                copy = table.copy_at(table.pos, .5)
                self.assertIsNot(table.key, copy.key)
                self.assertAlmostEqual(copy.rect(geo)[3], th/2)

    def test_cropped_project_restores_contents_and_pdf_excludes_hidden_text(self):
        doc = BlankDocument(16, 9, (1, 1, 1))
        geo = (0, 0, 1000, 562.5)
        source = TableItem((.1, .1), .6, .2, (("Answer", "Prompt"), ("Hidden", "Visible")))
        source = source.styled((0, 0, 0, 0), fill="#ffaa0080", line_color="#221133")
        cropped = source.crop_edge(geo, "w", 298, 0)
        self.assertEqual(cropped.crop, (1, 0, 2, 2))
        self.assertFalse(cropped.contains(200, 100, geo))
        self.assertEqual(cropped.cell_at((0, 0), geo), (0, 1))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"table.lb"
            save_project(path, [(doc, 0, (PageAddition((cropped,), ()),), {})], 0)
            pages, _ = load_project(path)
            loaded, = visible_page_items(pages[0][2])
            self.assertEqual(loaded.crop, cropped.crop)
            expanded = loaded.crop_edge(geo, "w", -500, 0)
            self.assertIsNone(expanded.crop)
            for a, b in zip(expanded.rect(geo), source.rect(geo)):
                self.assertAlmostEqual(a, b)
            self.assertEqual(expanded.cells, source.cells)
            self.assertEqual(expanded.fills, source.fills)
            self.assertEqual(expanded.vertical_colors, source.vertical_colors)
            pdf = path.with_suffix(".pdf")
            write_pdf(pdf, pages)
            text = PdfDocument(pdf)._pdf.get_page(0).get_text()
            self.assertIn("Prompt", text)
            self.assertIn("Visible", text)
            self.assertNotIn("Answer", text)
            self.assertNotIn("Hidden", text)

    def test_partial_crop_geometry_and_edge_clamping(self):
        geo = (24, -120, 1000, 1200)
        table = TableItem((.2, .2), .6, .3, (("a", "b"), ("c", "d")))
        for edge, dx, dy in (("n", 0, 45), ("s", 0, -45), ("w", 55, 0), ("e", -55, 0)):
            cut = table.crop_edge(geo, edge, dx, dy)
            self.assertIsNotNone(cut.crop)
            for r in range(2):
                for c in range(2):
                    x, y, w, h = cut.cell_rect(geo, r, c)
                    self.assertEqual(cut.cell_at((x+w/2, y+h/2), geo), (r, c))
            self.assertIsNone(cut.crop_edge(geo, edge, -dx, -dy).crop)
            tiny = cut.crop_edge(geo, edge, dx*100, dy*100)
            self.assertGreaterEqual(min(tiny.rect(geo)[2:]), 7.99)
            self.assertEqual(tiny.copy_at((0, 0), .5).crop, tiny.crop)

    def test_small_wrapped_cells_keep_searchable_words(self):
        doc = BlankDocument(16, 9, (1, 1, 1))
        sentence = "This text will wrap over several lines of the cell."
        table = TableItem((.2, .18), .03, .00975, (("Before\nAfter\nFinal", sentence),))
        with TemporaryDirectory() as tmp:
            pdf = Path(tmp)/"tiny.pdf"
            write_pdf(pdf, [(doc, 0, (PageAddition((table,), ()),), {})])
            text = PdfDocument(pdf)._pdf.get_page(0).get_text()
            self.assertIn("Before After Final", " ".join(text.split()))
            self.assertIn(sentence, " ".join(text.split()))

    def test_reject_invalid_cells(self):
        doc = BlankDocument(16, 9, (1, 1, 1))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'test.lb'
            for cells in ((), (('a',), ()), (('a',)*9,), (('x'*257,),), (('bad\rline',),), (('bad\0line',),)):
                item = TableItem((.2, .2), .3, .3, cells)
                save_project(path, [(doc, 0, (PageAddition((item,), ()),), {})], 0)
                with self.assertRaises(ValueError):
                    load_project(path)


@skipUnless(Gtk.init_check()[0], "requires a GTK display")
class TableInteractionTests(TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, XDG_CONFIG_HOME=directory))
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.b, self.tool = self.w.board, self.w.tables
        self.touch = Mock()
        self.touch.get_last_event.return_value = None
        self.touch.get_current_sequence.return_value = object()
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        x, y, w, h = self.b._geometry()
        self.tool.place(3, 3)
        self.tap(x+w/2, y+h/2)
        self.table = self.b.visible_items()[0]

    def tap(self, x, y):
        self.b._begin(self.touch, x, y)
        self.b._end(self.touch, 0, 0)

    def cell(self, row, col):
        x, y, cw, ch = self.table.cell_rect(self.b._geometry(), row, col)
        return x+cw/2, y+ch/2

    def key(self, key):
        return self.w.key_press(self.w, SimpleNamespace(keyval=key, state=0, hardware_keycode=0))

    def test_crop_handle_select_edit_undo_and_restore(self):
        from imagecrop import ImageCrop
        geo = self.b._geometry()
        def begin(edge):
            x1, y1, x2, y2 = dict(ImageCrop(self.tool.selected()).bars(geo))[edge]
            self.b._begin(self.touch, (x1+x2)/2, (y1+y2)/2)
            self.assertEqual(self.b.crop.action, edge)
        self.tap(*self.cell(0, 0))
        width = self.table.cell_rect(geo, 0, 0)[2]
        begin("w")
        self.b._move(self.touch, width, 0)
        self.b.finish_crop(apply=False)
        self.assertIs(self.tool.selected(), self.table)
        begin("w")
        self.b._end(self.touch, width, 0)
        self.assertIsNone(self.b.table_range)
        self.assertEqual(self.tool.selected().crop, (1, 0, 3, 3))
        self.w.undo()
        self.assertIs(self.tool.selected(), self.table)
        self.w.redo()
        self.tap(*self.cell(0, 2))
        self.tap(*self.cell(0, 2))
        self.tool.entry.set_text("Keep")
        self.key(Gdk.KEY_Tab)
        self.assertEqual((self.tool.row, self.tool.col), (1, 1))
        self.assertTrue(self.key(Gdk.KEY_Left))
        self.assertEqual((self.tool.row, self.tool.col), (1, 1))
        self.key(Gdk.KEY_Escape)
        begin("w")
        self.b._end(self.touch, -width, 0)
        self.assertIsNone(self.tool.selected().crop)
        self.assertEqual(self.tool.selected().cells[0][2], "Keep")

    def test_table_defaults_after_restart(self):
        from lessonboard import LessonWindow
        from preferences import Preferences
        geo = self.b._geometry()
        x, y, width, height = geo
        self.tool.place(2, 4)
        self.tap(x+width/2, y+height/2)
        item = self.tool.selected()
        left, top, tw, th = item.rect(geo)
        self.b._begin(None, left+tw, top+th)
        self.b._move(None, -36, -18)
        self.b._end(None, -36, -18)
        resized = self.tool.selected()
        self.assertLess(resized.width, item.width)
        self.w.undo()
        self.assertAlmostEqual(self.w.prefs.table_cell_size[0], item.width/4)
        self.w.redo()
        self.tool.style(resized, None, fill="#11223380", line_color="#889900", border_color="#123456cc",
                        line_width=4, border_width=0)
        self.tool.style(self.tool.selected(), (0, 0, 0, 0), fill="#ffff00", line_color="#aabbcc", line_width=2)
        self.tool.place(8, 8)
        self.b.cancel_placement()
        self.w.destroy()

        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        w.add_blank_page()
        picker = w.tables.picker
        picker.prepare(w)
        self.assertEqual((picker.rows, picker.cols), (2, 4))
        w.tables.place(picker.rows, picker.cols)
        w.board.place_at((0, 0))
        new = w.tables.selected()
        self.assertAlmostEqual(new.width, resized.width)
        self.assertAlmostEqual(new.height, resized.height)
        self.assertEqual(new.cells, (("",)*4,)*2)
        self.assertEqual(new.fills, ("#11223380",)*8)
        self.assertEqual(new.line_color(0, 0), "#889900")
        self.assertEqual(new.border_color(), "#123456cc")
        self.assertEqual(new.line_size(0, 0), 4)
        self.assertEqual(new.border_size(), 0)
        w.tables.style(new, None, fill=None, line_color=None, border_color=None)
        w.destroy()
        reset = Preferences()
        self.assertFalse(reset.table_fill or reset.table_line_color or reset.table_border_color)

    def test_invalid_table_defaults_are_ignored(self):
        from preferences import Preferences
        prefs = Preferences()
        prefs.path.parent.mkdir(parents=True, exist_ok=True)
        prefs.path.write_text("[board]\ntable_rows = -1\ntable_cols = 90\ntable_cell_size = nan 1\n"
                              "table_line_width = -1\ntable_border_width = 9\ntable_fill = #fffff\naxes_outline = broken\ncircle_fill = None\n")
        fresh = Preferences()
        self.assertEqual((fresh.table_rows, fresh.table_cols), (3, 3))
        self.assertIsNone(fresh.table_cell_size)
        self.assertEqual((fresh.table_line_width, fresh.table_border_width), (1, 1))
        self.assertFalse(fresh.table_fill or fresh.axes_outline or fresh.circle_fill)
        geo = (0, 0, 960, 540)
        table = TableItem.at_point((0, 0), geo, 8, 8, (.3, .15))
        self.assertLessEqual(table.width, 1)
        self.assertLessEqual(table.height, 540/960)
        self.assertAlmostEqual(table.width/table.height, 2)

    def test_picker_on_large_and_compact_screens(self):
        from tabletool import TablePicker
        choose = Mock()
        picker = TablePicker(choose, lambda *_: None)
        self.addCleanup(picker.destroy)
        picker.show_all()
        window = Mock()
        window.prefs.table_rows = window.prefs.table_cols = 3
        window.get_allocated_width.return_value = 1200
        window.get_allocated_height.return_value = 700
        picker.prepare(window)
        self.assertTrue(picker.grid.get_visible())
        self.assertFalse(picker.small.get_visible())
        self.assertEqual(tuple(picker.grid.get_size_request()), (352, 352))
        picker.release(picker.grid, SimpleNamespace(x=.27*picker.grid.get_allocated_width(),
                                                    y=.53*picker.grid.get_allocated_height(), button=1))
        choose.assert_called_once_with(5, 3)
        window.get_allocated_height.return_value = 480
        picker.prepare(window)
        self.assertFalse(picker.grid.get_visible())
        self.assertTrue(picker.small.get_visible())
        cols, rows, insert = picker.small.get_children()
        cols.get_children()[-1].clicked()
        rows.get_children()[0].clicked()
        insert.clicked()
        choose.assert_called_with(2, 4)

    def test_enter_and_tab_cycle_visible_cells(self):
        for crop in (None, (1, 1, 4, 3), (1, 1, 4, 2), (1, 0, 2, 3), (1, 1, 2, 2)):
            table = TableItem((.2, .15), .48, .18, (("",)*4,)*3, crop=crop)
            self.b.insert_items((table,))
            top, left, bottom, right = table.visible_cells()
            rows, cols = range(top, bottom+1), range(left, right+1)
            across = [(r, c) for r in rows for c in cols]
            down = [(r, c) for c in cols for r in rows]
            self.tool.open_cell(table, top, left)
            for key, order in ((Gdk.KEY_Return, down), (Gdk.KEY_KP_Enter, down),
                               (Gdk.KEY_Tab, across), (Gdk.KEY_ISO_Left_Tab, across[:1]+across[:0:-1])):
                with self.subTest(crop=crop, key=key):
                    for r, c in order:
                        self.assertEqual((self.tool.row, self.tool.col), (r, c))
                        self.tool.entry.set_text(f"{r},{c}")
                        self.assertTrue(self.key(key))
                    self.assertEqual((self.tool.row, self.tool.col), (top, left))
                    self.assertEqual(self.tool.entry.get_text(), f"{top},{left}")
                    self.assertEqual(self.b.table_range, (top, left, top, left))
            for r, row in enumerate(self.tool.item.cells):
                for c, value in enumerate(row):
                    self.assertEqual(value, f"{r},{c}" if (r, c) in across else "")
            self.key(Gdk.KEY_Escape)

    def test_arrow_navigation_inside_cells_and_after_tap(self):
        self.tap(*self.cell(1, 1))
        start = self.b.selection_rect()
        self.assertTrue(self.key(Gdk.KEY_Right))
        self.assertIsNone(self.b.table_range)
        self.assertAlmostEqual(self.b.selection_rect()[0], start[0]+1)
        self.w.undo()
        self.tap(*self.cell(1, 1))
        self.assertTrue(self.key(Gdk.KEY_Return))
        self.assertTrue(self.key(Gdk.KEY_Right))
        self.assertEqual(self.b.table_range, (1, 2, 1, 2))
        self.tool.entry.set_text("Keep")
        for key, dest in ((Gdk.KEY_Right, (1, 2)), (Gdk.KEY_Down, (2, 2)),
                          (Gdk.KEY_Left, (2, 1)), (Gdk.KEY_Up, (1, 1)), (Gdk.KEY_KP_Right, (1, 2))):
            self.assertTrue(self.key(key))
            self.assertEqual((self.tool.row, self.tool.col), dest)
            self.assertEqual(self.b.table_range, dest + dest)
        self.assertEqual(self.tool.entry.get_text(), "Keep")
        self.key(Gdk.KEY_Escape)
        self.assertTrue(self.key(Gdk.KEY_Left))
        self.assertEqual(self.b.table_range, (1, 1, 1, 1))
        self.w.undo()
        self.assertEqual(self.b.visible_items()[0].cells[1][2], "")

    def test_wrapping_and_manual_breaks_round_trip(self):
        self.tap(*self.cell(0, 1))
        self.tap(*self.cell(0, 1))
        entry = self.tool.entry
        self.assertEqual(entry.get_wrap_mode(), Gtk.WrapMode.WORD_CHAR)
        entry.set_text("Before")
        for modifier, label in ((Gdk.ModifierType.SHIFT_MASK, "After"), (Gdk.ModifierType.MOD1_MASK, "Final")):
            self.assertTrue(self.w.key_press(self.w, SimpleNamespace(keyval=Gdk.KEY_Return, state=modifier)))
            self.assertEqual((self.tool.row, self.tool.col), (0, 1))
            entry.get_buffer().insert_at_cursor(label)
        self.assertEqual(entry.get_text(), "Before\nAfter\nFinal")
        self.key(Gdk.KEY_Return)
        self.assertEqual((self.tool.row, self.tool.col), (1, 1))
        sentence = "This text will wrap over several lines of the cell."
        entry.set_text(sentence)
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"wrapped.lb"
            save_project(path, lesson_snapshot(self.w), 0)
            pages, _ = load_project(path)
            table, = visible_page_items(pages[0][2])
            self.assertEqual(table.cells[0][1], "Before\nAfter\nFinal")
            self.assertEqual(table.cells[1][1], sentence)
            pdf = path.with_suffix(".pdf")
            write_pdf(pdf, pages)
            text = PdfDocument(pdf)._pdf.get_page(0).get_text()
            self.assertIn("Before After Final", " ".join(text.split()))
            self.assertIn(sentence, " ".join(text.split()))
            self.assertNotIn(sentence, text)

    def test_multiline_paste_respects_project_character_limit(self):
        from tableitem import MAX_TEXT
        self.tap(*self.cell(0, 0))
        self.tap(*self.cell(0, 0))
        buffer = self.tool.entry.get_buffer()
        buffer.insert_at_cursor("A\r\nB\rC" + "é"*MAX_TEXT)
        self.assertEqual(self.tool.entry.get_text(), "A\nB\nC" + "é"*(MAX_TEXT-5))
        buffer.insert_at_cursor("!")
        self.assertEqual(buffer.get_char_count(), MAX_TEXT)

    def test_cell_navigation_cancel_and_undo(self):
        self.tap(*self.cell(0, 0))
        self.tap(*self.cell(0, 0))
        self.tool.entry.set_text('First')
        self.assertFalse(self.key(Gdk.KEY_Delete))
        self.assertTrue(self.key(Gdk.KEY_Tab))
        self.assertEqual((self.tool.row, self.tool.col), (0, 1))
        self.key(Gdk.KEY_Return)
        self.assertEqual((self.tool.row, self.tool.col), (1, 1))
        self.tool.entry.set_text('cancel me')
        self.key(Gdk.KEY_Escape)
        current = self.b.visible_items()[0]
        self.assertEqual(current.cells[1][1], '')
        self.w.undo()
        self.assertIs(self.b.visible_items()[0], self.table)
        self.w.redo()
        self.assertEqual(self.b.visible_items()[0].cells[0][0], 'First')

    def test_second_cell_keeps_draft_before_native_focus_out(self):
        self.tool.open_cell(self.table, 1, 0)
        self.tool.entry.set_text("First")
        self.tool.edit(self.table, self.cell(1, 1))
        self.assertEqual(self.tool.item.cells[1][0], "First")
        self.assertEqual((self.tool.row, self.tool.col), (1, 1))
        self.tool.entry.set_text("Second")
        self.tool.finish()
        self.assertEqual(self.b.visible_items()[0].cells[1][:2], ("First", "Second"))
        self.w.undo()
        self.assertEqual(self.b.visible_items()[0].cells[1][:2], ("First", ""))

    def test_tap_between_cells_and_drag_without_edit(self):
        self.tap(*self.cell(1, 0))
        self.tap(*self.cell(1, 0))
        self.tool.entry.set_text('x')
        self.tap(*self.cell(1, 1))
        self.tap(*self.cell(1, 1))
        self.assertEqual(self.tool.item.cells[1][0], 'x')
        self.assertEqual(self.tool.col, 1)
        self.tool.finish()
        self.b._begin(self.touch, *self.cell(1, 1))
        self.b._end(self.touch, 35, 20)
        self.assertEqual(self.b.visible_items()[0].pos, self.table.pos)
        self.assertIsNone(self.tool.item)

    def test_draft_snapshot_and_pen_layer_survive_project_and_pdf(self):
        self.tap(*self.cell(0, 0))
        self.tap(*self.cell(0, 0))
        self.tool.entry.set_text("Input")
        pages = lesson_snapshot(self.w)
        self.assertEqual(visible_page_items(pages[0][2])[0].cells[0][0], 'Input')
        self.w.select_tool('pen')
        self.tap(*self.cell(1, 2))
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'lesson.lb'
            save_project(path, lesson_snapshot(self.w), 0)
            pages, _ = load_project(path)
            table, pen = visible_layers(pages[0][2])
            self.assertEqual(table.cells[0][0], 'Input')
            self.assertIsInstance(pen, Stroke)
            path = path.with_suffix('.pdf')
            write_pdf(path, pages)
            self.assertIn('Input', PdfDocument(path)._pdf.get_page(0).get_text())

    def test_single_swatch_uses_table_cell_or_range(self):
        controls = self.w.tools.get_children()
        self.assertIs(controls[controls.index(self.w.text_button)+1], self.w.insert_table_button)
        self.assertIs(controls[controls.index(self.w.code_button)-1], self.w.insert_table_button)
        self.assertTrue(self.tool.fill.get_visible())

        def color(value, response=Gtk.ResponseType.OK):
            self.tool.fill.clicked()
            rgba = Gdk.RGBA()
            self.assertTrue(rgba.parse(value))
            self.w.color_dialog.chooser.set_rgba(rgba)
            self.w.color_dialog.response(response)

        color("#666666", Gtk.ResponseType.CANCEL)
        self.assertIs(self.tool.selected(), self.table)
        color("#342c62")
        self.assertEqual(self.tool.selected().fills, ("#342c62",)*9)
        self.tap(*self.cell(2, 2))
        self.assertIsNone(self.tool.item)
        self.assertIsNone(self.b.table_range)
        self.tap(*self.cell(2, 2))
        self.assertIsNotNone(self.tool.item)
        self.assertEqual(self.b.table_range, (2, 2, 2, 2))
        color("#ffac55")
        self.assertEqual(self.tool.selected().fills, ("#342c62",)*8+("#ffac55",))
        self.b._begin(self.touch, *self.cell(0, 0))
        self.b._end(self.touch, 0, self.cell(2, 0)[1]-self.cell(0, 0)[1])
        self.assertEqual(self.b.table_range, (0, 0, 2, 0))
        color("#cbefff")
        table = self.tool.selected()
        self.assertEqual(table.fills[::3], ("#cbefff",)*3)
        self.assertEqual(table.background(2, 2), "#ffac55")
        event = SimpleNamespace(button=1, x_root=20, y_root=20)
        self.w.mover.begin(self.w.mover.grip, event)
        self.w.mover.end(self.w.mover.grip, event)
        self.assertIsNone(self.b.table_range)
        color("#000000")
        self.assertEqual(self.tool.selected().fills, ("#000000",)*9)
        self.w.undo()
        self.assertEqual(self.b.visible_items()[0].fills, table.fills)

    def test_transparent_cell_fill_edit_and_reset(self):
        from colorpicker import rgba
        self.tap(*self.cell(1, 1))
        self.tap(*self.cell(1, 1))
        self.tool.fill.clicked()
        dialog = self.w.color_dialog
        self.assertTrue(dialog.chooser.get_use_alpha())
        dialog.chooser.set_rgba(rgba("#12345680"))
        dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(self.tool.selected().background(1, 1), "#12345680")
        self.tap(*self.cell(1, 1))
        self.assertIsNone(self.b.table_range)
        self.tap(*self.cell(1, 1))
        self.assertTrue(self.tool.entry.get_visible())
        self.tool.entry.set_text("Note")
        self.tool.fill.clicked()
        dialog = self.w.color_dialog
        buttons = dialog.get_widget_for_response(Gtk.ResponseType.OK).get_parent()
        next(c for c in buttons if c.get_label() == "Reset to theme").clicked()
        self.assertEqual(self.tool.selected().fills, ())
        self.assertEqual(self.tool.selected().cells[1][1], "Note")

    def test_line_menu_ignores_inside_contact_and_releases_outside_touch(self):
        from tabletool import _outside_touch
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.tool.lines.clicked()
        popup = self.tool.line_panel
        self.assertIs(Gtk.grab_get_current(), popup)
        spin = popup.get_child().get_children()[1].get_children()[1]
        event = SimpleNamespace(type=Gdk.EventType.TOUCH_BEGIN)
        with patch.object(Gtk, "get_event_widget", return_value=spin):
            self.assertFalse(_outside_touch(popup, event))
        self.assertTrue(popup.get_mapped())
        with patch.object(Gtk, "get_event_widget", return_value=self.b):
            self.assertTrue(_outside_touch(popup, event))
        self.assertFalse(popup.get_mapped())
        self.assertIsNone(Gtk.grab_get_current())
        self.tool.lines.clicked()
        self.assertTrue(popup.get_mapped())
        self.tool.lines.hide()
        self.assertFalse(popup.get_mapped())
        self.assertIsNone(Gtk.grab_get_current())

    def test_color_dialog_does_not_reopen_hidden_line_menu(self):
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.tool.lines.clicked()
        popup = self.tool.line_panel
        popup.get_child().get_children()[1].get_children()[2].clicked()
        self.tool.lines.hide()
        self.w.color_dialog.response(Gtk.ResponseType.CANCEL)
        self.assertFalse(popup.get_visible())
        self.assertIsNone(Gtk.grab_get_current())

    def test_line_menu_keeps_unselected_edges_and_undo(self):
        self.tap(*self.cell(1, 1))
        self.tap(*self.cell(1, 1))
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.tool.lines.clicked()
        _, grid, outline, apply = self.tool.line_panel.get_child().get_children()
        grid.get_children()[1].set_value(4)
        outline.get_children()[1].set_value(6)
        apply.clicked()
        self.assertEqual(self.tool.selected().horizontal, (1, 4, 1, 1, 4, 1))
        self.assertEqual(self.tool.selected().border_size(), 6)
        self.w.undo()
        self.assertIs(self.b.visible_items()[0], self.table)
        self.w.redo()
        self.assertEqual(self.b.visible_items()[0].border_size(), 6)

    def test_line_and_border_swatch_drafts_cancel_and_apply_once(self):
        from colorpicker import rgba
        self.tap(*self.cell(1, 1))
        self.tap(*self.cell(1, 1))
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)

        def choose(row, value, response=Gtk.ResponseType.OK):
            row.get_children()[2].clicked()
            dialog = self.w.color_dialog
            self.assertTrue(dialog.chooser.get_use_alpha())
            dialog.chooser.set_rgba(rgba(value))
            dialog.response(response)
            self.assertIsNone(self.w.color_dialog)
            self.assertTrue(self.tool.line_panel.get_visible())

        self.tool.lines.clicked()
        header, grid, outline, apply = self.tool.line_panel.get_child().get_children()
        grid.get_children()[1].set_value(4)
        choose(grid, "#644488")
        header.get_children()[-1].clicked()
        self.assertIs(self.tool.selected(), self.table)
        self.tool.lines.clicked()
        _, grid, outline, apply = self.tool.line_panel.get_child().get_children()
        self.assertEqual(grid.get_children()[1].get_value_as_int(), 1)
        grid.get_children()[1].set_value(3)
        choose(grid, "#135f2380")
        choose(grid, "#ffffff", Gtk.ResponseType.CANCEL)
        choose(outline, "#278def")
        self.assertIs(self.tool.selected(), self.table)
        apply.clicked()
        table = self.tool.selected()
        self.assertEqual(table.line_size(1, 1), 3)
        self.assertEqual(table.line_color(1, 1), "#135f2380")
        self.assertEqual(table.line_color(0, 0), self.table.line_color(0, 0))
        self.assertEqual(table.border_color(), "#278def")
        self.w.undo()
        self.assertIs(self.tool.selected(), self.table)

    def test_reset_line_colors_independently_of_width_or_border(self):
        self.tool.style(self.table, None, line_width=2, line_color="#1b84e9", border_color="#12093990")
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        self.tool.lines.clicked()
        _, grid, outline, apply = self.tool.line_panel.get_child().get_children()
        grid.get_children()[2].clicked()
        dialog = self.w.color_dialog
        buttons = dialog.get_widget_for_response(Gtk.ResponseType.OK).get_parent()
        reset = next(control for control in buttons
                     if control.get_label() == "Reset to theme")
        reset.clicked()
        self.assertIsNone(self.w.color_dialog)
        self.assertEqual(self.tool.selected().line_color(0, 0), "#1b84e9")
        apply.clicked()
        table = self.tool.selected()
        self.assertEqual(table.line_color(0, 0), self.table.line_color(0, 0))
        self.assertEqual(table.line_color(2, 2), self.table.line_color(2, 2))
        self.assertEqual(table.line_size(0, 0), 2)
        self.assertEqual(table.border_color(), "#12093990")
