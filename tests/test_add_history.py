"""Exercise add actions through the GTK window with a test display."""
from pathlib import Path
import sys
import tempfile
import time
import unittest

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class AddHistoryTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.window = LessonWindow(None)
        self.addCleanup(self.window.destroy)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate():
            self.assertLess(time.monotonic(), deadline, "timed out waiting for the board")
            GLib.MainContext.default().iteration(False)
            time.sleep(.002)

    def test_add_menu_picker_on_empty_board_then_graph_paper(self):
        w = self.window
        for on_graph in (False, True, True):
            if on_graph and not w.pages:
                w.add_page_button.set_active(True)
                controls = w.add_page_button.get_popover().get_child()
                controls.get_child_at(1, 0).get_children()[1].clicked()
                w.insert_page_button.clicked()
            w.add_page_button.set_active(True)
            w.add_files_button.clicked()
            w.choose_files()  # A second activation must not stack two dialogs.
            self.wait_for(lambda: w.chooser is not None and w.chooser.get_visible())
            self.assertIsInstance(w.chooser, Gtk.FileChooserDialog)
            self.assertTrue(w.chooser.get_select_multiple())
            self.assertFalse(w.add_page_button.get_active())
            self.assertIsNone(w.calculator.engine)
            w.chooser.response(Gtk.ResponseType.CANCEL)
            self.assertIsNone(w.chooser)
            self.assertEqual(len(w.pages), int(on_graph))
            if on_graph:
                self.assertEqual(w.pages[0].document.pattern, "graph")

    def test_blank_page_shortcut_inserts_after_current_and_opens_it(self):
        w = self.window
        w.add_blank_page()
        first = w.pages[0]
        w.insert_preview_blank(first)
        last = w.pages[-1]
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_m
        event.state = Gdk.ModifierType.CONTROL_MASK
        self.assertTrue(w.key_press(w, event))
        new_page = w.pages[w.index]
        self.assertEqual(w.pages, [first, new_page, last])
        self.assertFalse(new_page.strokes)
        w.undo()
        self.wait_for(lambda: w.pages == [first, last])
        self.assertIs(w.pages[w.index], first)

    def test_duplicate_has_independent_edits_and_undo(self):
        w = self.window
        w.add_blank_page()
        source = w.pages[0]
        w.insertion.place("Original note", None)
        w.duplicate_preview_page(source)
        duplicate = w.pages[w.index]
        self.assertEqual(w.pages, [source, duplicate])
        self.assertEqual(w.board.visible_items()[0].text, "Original note")
        w.clear_ink()
        self.assertFalse(w.board.visible_items())
        w.undo()
        w.undo()
        self.wait_for(lambda: w.pages == [source])
        self.assertEqual(w.board.visible_items()[0].text, "Original note")
        w.redo()
        self.wait_for(lambda: w.pages[w.index] is duplicate)
        self.assertEqual(w.board.visible_items()[0].text, "Original note")

    def make_pdf(self, name, count):
        path = Path(self.directory.name) / name
        surface = cairo.PDFSurface(str(path), 100, 100)
        for _ in range(count):
            surface.show_page()
        surface.finish()
        return path

    def test_pointer_on_launch_and_first_import_preserves_later_tool_choice(self):
        w = self.window
        self.assertEqual(w.tool, "pointer")
        self.assertTrue(w.board._pointer_tool)
        self.assertTrue(w.pointer_button.get_style_context().has_class("selected-tool"))
        path = self.make_pdf("sample.pdf", 1)
        w.select_tool("pen")
        w.import_files([path])
        self.wait_for(lambda: not w.importing and len(w.pages) == 1)
        self.assertEqual(w.tool, "pointer")
        self.assertTrue(w.board._pointer_tool)
        w.select_tool("pen")
        w.import_files([path])
        self.wait_for(lambda: not w.importing and len(w.pages) == 2)
        self.assertEqual(w.tool, "pen")
        self.assertFalse(w.board._pointer_tool)
        w.add_blank_page()
        self.assertEqual(w.tool, "pen")

    def test_drop_add_all_includes_pages_outside_preview_and_is_one_undo(self):
        w = self.window
        w.add_blank_page()
        original = w.pages[0]
        w.insertion.place("Keep this note", None)
        path = self.make_pdf("lesson.pdf", 9)
        self.assertTrue(w.insertion.uris([path.as_uri()], (40, 80)))
        self.wait_for(lambda: w.chooser is not None)
        picker = w.chooser
        picker.next.clicked()
        self.assertEqual(picker.first, 6)
        picker.get_widget_for_response(Gtk.ResponseType.APPLY).clicked()
        self.wait_for(lambda: len(w.pages) == 10 and not w.importing)
        self.assertEqual([p.number for p in w.pages[1:]], list(range(9)))
        self.assertIs(w.pages[w.index], w.pages[1])
        self.assertIsNone(w.board.place_at)
        w.undo()
        self.wait_for(lambda: w.pages == [original])
        self.assertEqual(w.board.visible_items()[0].text, "Keep this note")
        w.redo()
        self.wait_for(lambda: len(w.pages) == 10)
        self.assertEqual(w.index, 1)

    def test_picker_single_page_cancel_and_mixed_batch(self):
        w = self.window
        w.add_blank_page()
        path = self.make_pdf("lesson.pdf", 3)
        w.insertion.files([path], choose_position=True)
        self.wait_for(lambda: w.chooser is not None)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Escape
        w.chooser.emit("key-press-event", event)
        self.assertIsNone(w.chooser)
        self.assertEqual(len(w.pages), 1)
        self.assertIsNone(w.board.place_at)
        w.insertion.files([path, path], (80, 100))
        self.wait_for(lambda: w.chooser is not None)
        w.chooser.grid.get_child_at(1, 0).clicked()
        self.wait_for(lambda: w.chooser is not None)
        w.chooser.response(Gtk.ResponseType.APPLY)
        self.wait_for(lambda: len(w.pages) == 4)
        w.undo()
        self.wait_for(lambda: len(w.pages) == 1)
        self.assertEqual(len(w.board.visible_items()), 1)
        w.undo()
        self.assertFalse(w.board.visible_items())

    def test_picker_add_all_to_empty_board_without_placement_step(self):
        w = self.window
        paths = [self.make_pdf("one.pdf", 2), self.make_pdf("two.pdf", 3)]
        w.insertion.files(paths, choose_position=True)
        for _ in paths:
            self.wait_for(lambda: w.chooser is not None)
            w.chooser.response(Gtk.ResponseType.APPLY)
        self.wait_for(lambda: len(w.pages) == 5)
        self.assertIsNone(w.board.place_at)
        self.assertEqual([p.number for p in w.pages], [0, 1, 0, 1, 2])
        w.undo()
        self.assertFalse(w.pages)

    def test_multipage_batch_after_an_edit(self):
        w = self.window
        w.add_blank_page()
        original = w.pages[0]
        w.insertion.place("Original note", None)
        paths = []
        for n in (2, 3):
            path = Path(self.directory.name) / f"{n}.pdf"
            surface = cairo.PDFSurface(str(path), 100, 100)
            for _ in range(n):
                surface.show_page()
            surface.finish()
            paths.append(path)
        w.import_files(paths)
        self.wait_for(lambda: not w.importing)
        imported = list(w.pages)
        self.assertEqual([p.number for p in imported[1:]], [0, 1, 0, 1, 2])
        w.select_preview_page(imported[-1])
        self.wait_for(lambda: w.pages[w.index] is imported[-1])
        w.undo()
        self.wait_for(lambda: w.pages == [original])
        self.assertEqual(w.board.visible_items()[0].text, "Original note")
        w.redo()
        self.wait_for(lambda: w.pages == imported)
        self.assertIs(w.pages[w.index], imported[1])

    def test_place_multiple_files_in_one_step(self):
        w = self.window
        w.add_blank_page()
        w.insertion.place("Keep me", None)
        paths = []
        for i in range(2):
            path = Path(self.directory.name) / f"{i}.png"
            cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20).write_to_png(str(path))
            paths.append(path)
        w.insertion.files(paths, choose_position=True)
        self.wait_for(lambda: w.board.place_at is not None)
        self.assertEqual(len(w.board.visible_items()), 1)
        ox, oy, width, height = w.board._geometry()
        w.board._begin(None, ox + width / 2, oy + height / 2)
        w.board._end(None, 0, 0)
        self.wait_for(lambda: len(w.board.visible_items()) == 3)
        items = w.board.visible_items()
        w.undo_button.clicked()
        self.assertEqual(w.board.visible_items(), items[:1])
        w.redo_button.clicked()
        self.assertEqual(w.board.visible_items(), items)
        w.undo()
        w.insertion.place("New edit", None)
        self.assertFalse(w.redo_button.get_sensitive())

    def test_cancel_then_place_file_on_empty_board(self):
        w = self.window
        path = Path(self.directory.name) / "first.png"
        cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20).write_to_png(str(path))
        w.insertion.files([path], choose_position=True)
        self.wait_for(lambda: w.board.place_at is not None)
        w.select_tool("pen")
        self.assertIsNone(w.board.place_at)
        self.assertFalse(w.pages)
        w.insertion.files([path], choose_position=True)
        self.wait_for(lambda: w.board.place_at is not None)
        width, height = w.board._size()
        w.board._begin(None, width / 2, height / 2)
        w.board._end(None, 0, 0)
        self.assertEqual(len(w.board.visible_items()), 1)
        w.undo()
        self.assertFalse(w.pages)

    def test_place_on_empty_board_and_restore(self):
        w = self.window
        w.insertion.place("First note", None)
        w.undo()
        self.assertEqual(w.pages, [])
        self.assertTrue(w.redo_button.is_sensitive())
        w.redo_button.clicked()
        self.wait_for(lambda: bool(w.pages))
        self.assertEqual(w.board.visible_items()[0].text, "First note")

    def test_thumbnail_add_keeps_current_page(self):
        w = self.window
        w.add_blank_page()
        first = w.pages[0]
        w.insertion.place("Earlier note", None)
        w.insert_preview_blank(first)
        pages = list(w.pages)
        w.undo()
        self.assertEqual(w.pages, [first])
        w.redo()
        self.assertEqual(w.pages, pages)
        self.assertIs(w.pages[w.index], first)

    def test_undo_redo_reaches_the_start_across_pages(self):
        w = self.window
        for _ in range(3):
            w.add_blank_page()
        pages = tuple(w.pages)
        for i in range(36):
            page = pages[i % 3]
            w.select_preview_page(page)
            self.wait_for(lambda: w.pages[w.index] is page)
            w.insertion.place(str(i), None)
        original = [tuple(p.strokes) for p in pages]
        for i in reversed(range(36)):
            self.assertTrue(w.undo_button.is_sensitive())
            w.undo_button.clicked()
            self.wait_for(lambda: w.pending_page is None)
            self.assertIs(w.pages[w.index], pages[i % 3])
            self.assertEqual(sum(len(p.strokes) for p in pages), i)
        for _ in pages:
            w.undo()
            self.wait_for(lambda: w.pending_page is None)
        self.assertFalse(w.pages)
        for _ in range(39):
            self.assertTrue(w.redo_button.is_sensitive())
            w.redo_button.clicked()
            self.wait_for(lambda: w.pending_page is None)
        self.assertEqual(tuple(w.pages), pages)
        self.assertEqual([tuple(p.strokes) for p in pages], original)

    def test_edit_on_another_page_discards_redo(self):
        w = self.window
        w.add_blank_page()
        w.add_blank_page()
        w.insertion.place("Discard", None)
        w.undo()
        w.select_preview_page(w.pages[0])
        w.insertion.place("Replacement", None)
        w.select_preview_page(w.pages[1])
        self.assertFalse(w.redo_button.is_sensitive())

    def test_remove_first_middle_last_and_only_page(self):
        w = self.window
        for n in range(3):
            w.add_blank_page()
            w.insertion.place(str(n), None)
        pages = w.pages.copy()
        edits = [p.strokes.copy() for p in pages]
        for page in (pages[0], pages[1], pages[2]):
            w.select_preview_page(page)
            self.wait_for(lambda: w.pages[w.index] is page)
            w.remove_preview_page(page)
            self.wait_for(lambda: page not in w.pages)
            self.assertEqual(w.pages, [p for p in pages if p is not page])
            w.undo_button.clicked()
            self.wait_for(lambda: w.pages == pages)
            self.assertIs(w.pages[w.index], page)
            self.assertEqual([p.strokes for p in w.pages], edits)
            w.redo_button.clicked()
            self.wait_for(lambda: page not in w.pages)
            w.undo()
            self.wait_for(lambda: w.pages == pages)
        for page in reversed(pages):
            w.remove_preview_page(page)
            self.wait_for(lambda: page not in w.pages)
        self.assertTrue(w.undo_button.is_sensitive())
        for page in pages:
            w.undo()
            self.wait_for(lambda: page in w.pages)
        self.assertEqual(w.pages, pages)
        self.assertEqual([p.strokes for p in w.pages], edits)
        w.insertion.place("New edit", None)
        self.assertFalse(w.redo_button.get_sensitive())

    def test_import_remove_roundtrip_and_batch_history(self):
        w = self.window
        from documents import PdfDocument
        pdf = PdfDocument(self.make_pdf("Multi.pdf", 3))
        # Page history retains the reader. Let the worker finish, then release
        # Poppler's file handle before Windows removes the temporary folder.
        self.addCleanup(setattr, pdf, "_pdf", None)
        self.addCleanup(w.executor.shutdown, wait=True)
        w.import_files([pdf])
        self.wait_for(lambda: not w.importing and len(w.pages) == 3)
        order = w.pages.copy()
        w.select_preview_page(order[1])
        self.wait_for(lambda: w.index == 1)
        w.remove_preview_page(order[1])
        self.wait_for(lambda: len(w.pages) == 2)
        w.undo()
        self.wait_for(lambda: w.pages == order)
        w.undo()
        self.wait_for(lambda: not w.pages)
        w.redo()
        self.wait_for(lambda: w.pages == order)
        w.redo()
        self.wait_for(lambda: w.pages == [order[0], order[2]])

    def test_remove_restore_parked_content_and_save(self):
        from canvas import Park, parked_groups
        from lessonfiles import lesson_snapshot
        from pageitems import PageAddition
        from projectfile import load_project, save_project
        w = self.window
        w.add_blank_page()
        w.insertion.place("Answer", None)
        page = w.pages[0]
        answer = w.board.visible_items()[0]
        page.strokes.append(Park(frozenset([answer]), "bottom", .5, PageAddition((answer,), ())))
        w.remove_preview_page(page)
        w.undo()
        self.wait_for(lambda: w.pages == [page])
        path = Path(self.directory.name) / "Restored.lessonboard"
        save_project(path, lesson_snapshot(w), w.index)
        pages, index = load_project(path)
        self.assertEqual(index, 0)
        group, = parked_groups(pages[0][2])
        self.assertEqual(group.content.items[0].text, "Answer")
