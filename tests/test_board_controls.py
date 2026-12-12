"""Touch-accessible board actions use the same handlers as pointer and keyboard input."""
from pathlib import Path
import sys
import unittest

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class BoardControlTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        from unittest.mock import patch
        self.w = LessonWindow(None)
        save = patch.object(self.w.prefs, "save")
        save.start()
        self.addCleanup(save.stop)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()

    def test_brush_cursor_only_paints_within_its_tip(self):
        import cairo

        board = self.w.board
        for tool in ("pen", "eraser"):
            with self.subTest(tool=tool):
                self.w.select_tool(tool)
                board._brush_position = (48, 32)
                board._cursor_width = 12
                surface = cairo.ImageSurface(cairo.FORMAT_A8, 64, 64)
                cr = cairo.Context(surface)
                cr.move_to(4, 32)  # A previously painted item can leave a current point.
                board._paint_brush_cursor(cr)
                surface.flush()
                pixels = bytes(surface.get_data())
                stride = surface.get_stride()
                self.assertTrue(any(pixels))
                self.assertFalse(any(pixels[y * stride + x] for y in range(64)
                                     for x in range(64) if abs(x - 48) > 8 or abs(y - 32) > 8))

    def test_split_view_fits_height_and_can_pan_to_both_edges(self):
        from unittest.mock import patch
        board = self.w.board
        with patch.object(board, "_size", return_value=(400, 700)):
            board.fit()
            x, y, width, height = board._geometry()
            self.assertGreater(width, 400)
            self.assertAlmostEqual(height + 2 * y, 700)
            self.assertLess(x, 0)
            board._pan = (10000, 0)
            self.assertGreaterEqual(board._geometry()[0], 0)
            board._pan = (-10000, 0)
            self.assertLessEqual(board._geometry()[0] + width, 400)

    def test_imported_pdf_fits_each_page_to_its_format(self):
        import cairo
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from documents import PdfDocument
        from lessonboard import Page

        board = self.w.board
        with TemporaryDirectory() as directory:
            path = Path(directory) / "worksheet-and-slide.pdf"
            pdf = cairo.PDFSurface(str(path), 612, 792)
            pdf.show_page()
            pdf.set_size(960, 540)
            pdf.show_page()
            pdf.finish()
            doc = PdfDocument(path)
            self.w.pages = [Page(doc, n) for n in range(2)]
            with patch.object(board, "_size", return_value=(1600, 900)):
                self.w.show_page(0, doc.render(0))
                x, y, width, height = board._geometry()
                self.assertEqual(board.zoom, 1)
                self.assertAlmostEqual(width, 1600 - 48)
                self.assertAlmostEqual(y, 24)
                self.assertGreater(height, 900)
                board._pan_begin(None, 400, 400)
                board._pan_end(None, 0, -200)
                self.assertAlmostEqual(board._geometry()[1], y - 200)
                before = board._geometry()
                board.set_zoom(1.5, 400, 400)
                after = board._geometry()
                for axis in (0, 1):
                    self.assertAlmostEqual((400-before[axis])/before[axis+2],
                                           (400-after[axis])/after[axis+2])
                board.fit()
                self.assertEqual(board._geometry(), (x, y, width, height))
            with patch.object(board, "_size", return_value=(500, 800)):
                self.w.show_page(1, doc.render(1))
                x, y, width, height = board._geometry()
                self.assertGreater(y, 0)
                self.assertAlmostEqual(2*x + width, 500)
                self.assertAlmostEqual(2*y + height, 800)
                self.assertAlmostEqual(width, 465)

    def test_pinned_navigation_and_single_contact_pan(self):
        w = self.w
        w.pages_button.clicked()
        self.assertTrue(w.page_sidebar.opened and w.page_sidebar.pinned)
        w.page_sidebar._motion(None, None)
        self.assertFalse(w.page_sidebar.timer)
        w.pages_button.clicked()
        self.assertFalse(w.page_sidebar.opened)
        w.pan_button.clicked()
        w.board.set_zoom(2)
        w.board._begin(None, 150, 160)
        w.board._end(None, 45, 30)
        self.assertEqual(w.board._pan, (45, 30))
        self.assertFalse(w.pages[0].strokes)

    def test_shortcuts_menu_and_restoring_controls(self):
        w = self.w
        w.insertion.place("Select me", None)
        w.actions_button.set_active(True)
        entries = w.actions_button.get_popover().get_children()
        self.assertEqual([entry.get_label() for entry in entries], ["Keyboard shortcuts…"])
        entries[0].clicked()
        self.assertTrue(w.shortcut_editor.get_visible())
        w.shortcut_editor.destroy()

        w.presenting = True
        w.presentation_layout(True)
        w.footer.hide()
        self.assertTrue(w.fullscreen_bars.reveal.get_visible())
        w.fullscreen_bars.reveal.clicked()
        self.assertTrue(all(bar.get_visible() for bar in w.fullscreen_bars.bars))
        w.close_tool_menus()
        self.assertFalse(w.fullscreen_bars.touch_pinned)
        w.presenting = False
        w.presentation_layout(False)

    def test_exact_brush_step_buttons(self):
        for slider in (self.w.brush_size, self.w.eraser_size):
            decrease, middle, increase = slider.get_parent().get_children()
            self.assertIs(slider, middle)
            slider.set_value(10)
            increase.clicked()
            self.assertEqual(slider.get_value(), 11)
            decrease.clicked()
            self.assertEqual(slider.get_value(), 10)
