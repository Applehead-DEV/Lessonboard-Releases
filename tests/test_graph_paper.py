"""Graph paper stays beneath annotations and responds to the page color."""
from pathlib import Path
import sys
import unittest

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class GraphPaperTests(unittest.TestCase):
    def test_menu_creates_graph_and_recolor_preserves_grid(self):
        from lessonboard import LessonWindow
        from preferences import Preferences
        from unittest.mock import patch

        prefs = Preferences()
        prefs.page_pattern = "plain"
        with patch.object(prefs, "save"):
            window = LessonWindow(None, prefs)
            try:
                controls = window.add_page_button.get_popover().get_child()
                plain, graph = controls.get_child_at(1, 0).get_children()
                graph.clicked()
                window.insert_page_button.clicked()
                page = window.pages[0]
                self.assertEqual(page.document.pattern, "graph")
                window.change_preview_background(page, Gdk.RGBA(.05, .1, .3, 1))
                self.assertEqual(page.document.pattern, "graph")
                window.undo()
                self.assertEqual(page.document.pattern, "graph")
                plain.clicked()
                window.insert_page_button.clicked()
                self.assertEqual([p.document.pattern for p in window.pages], ["graph", "plain"])
            finally:
                window.destroy()

    def test_thumbnail_orientation_toggle_preserves_drawing_and_history(self):
        from canvas import Stroke
        from lessonboard import LessonWindow
        from pagesidebar import _PreviewRow

        window = LessonWindow(None)
        self.addCleanup(window.destroy)
        window.prefs.page_pattern = "graph"
        window.add_blank_page()
        page = window.pages[0]
        ink = Stroke((0, 0, 0), .01, [(.2, .3), (.7, .5)])
        window.board.insert_items([], [ink])
        window.insertion.place("Keep upright", None)
        original_items = window.board.visible_items()
        row = _PreviewRow(window.page_sidebar, page)
        self.addCleanup(row.destroy)
        row.update(0, True, 1, False)
        row.orientation.clicked()
        self.assertEqual((page.document.width, page.document.height), (17, 22))
        self.assertEqual(page.document.pattern, "graph")
        self.assertEqual(window.board.visible_items()[0].text, "Keep upright")
        resized, = window.board._visible_operations()
        def slope(mark):
            (x, y), (xx, yy) = mark.points
            return (yy - y) / (xx - x)
        self.assertAlmostEqual(slope(resized) * 22 / 17, slope(ink) * 9 / 16)
        row.orientation.clicked()
        self.assertEqual((page.document.width, page.document.height), (16, 9))
        self.assertEqual(window.board.visible_items(), original_items)
        self.assertEqual(window.board._visible_operations(), [ink])
        window.undo()
        self.assertEqual(page.document.width, 17)
        window.redo()
        self.assertEqual(page.document.width, 16)

    def test_grid_contrast_and_fifth_lines(self):
        from documents import BlankDocument

        for rgb, direction in [((1, 1, 1), -1), ((0, 0, 0), 1), ((.05, .1, .3), 1)]:
            doc = BlankDocument(16, 9, rgb, "graph")
            surface = doc.render(0, max_edge=960)
            doc.paint_grid(cairo.Context(surface), 0, 0, 960, 540)
            surface.flush()
            pixels = memoryview(surface.get_data())
            def value(x):
                offset = 8 * surface.get_stride() + x * 4
                return sum(pixels[offset:offset + 3])
            self.assertGreater(direction * (value(16) - value(8)), 0)
            self.assertGreater(direction * (value(80) - value(16)), 0)
