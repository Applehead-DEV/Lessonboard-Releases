"""Headless checks for frozen code comparisons."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas
from codeitem import CodeItem, block_metrics, source_api
from pincode import code_frame, live_code_frame
from gi.repository import Gtk


class Board:
    _code_window = BoardCanvas._code_window

    def __init__(self):
        self.code_positions = {}

    def _geometry(self):
        return -25, -16, 1200, 900

    def _size(self):
        return 1000, 720


class CodeFrameTests(unittest.TestCase):
    def test_scrolled_rows_match_standalone_snippet_without_scrollbar(self):
        board = Board()
        snippet = CodeItem("print(42)\nprint(43)", (.2, .1), 1200, width=240,
                           max_height=100, height_is_fixed=True, language="plain",
                           line_numbers=False, theme="dark")
        long = replace(snippet, key=object(), text="\n" * 64 + snippet.text + "\n" * 20)
        offset = 64 * block_metrics(long)[3]
        board.code_positions[long.key] = offset
        frame = code_frame(board, long)
        expected = code_frame(board, snippet).get_data()
        self.assertEqual(frame.get_data(), expected)
        self.assertEqual(board.code_positions, {long.key: offset})

        board.code_positions.clear()
        self.assertNotEqual(code_frame(board, long).get_data(), expected)
        self.assertEqual(frame.get_data(), expected)

    def test_large_frame_keeps_aspect_within_pixel_budget(self):
        board = Board()
        item = CodeItem("sample", (0, 0), 1200, width=1199, max_height=885,
                        height_is_fixed=True, language="plain")
        frame = code_frame(board, item)
        width, height = frame.get_width(), frame.get_height()
        self.assertLessEqual(width * height, 3_600_000)
        self.assertAlmostEqual(height, width * 885 / 1199, delta=1)


@unittest.skipUnless(Gtk.init_check()[0] and source_api(), "requires GTK and GtkSourceView")
class LiveCodeFrameTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from codeeditor import source_view_type
        view = source_view_type(source_api())()
        view.set_show_line_numbers(True)
        view.set_monospace(True)
        view.get_buffer().set_text("".join(f"print({i})\n" for i in range(100)))
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_default_size(280, 140)
        scroll = Gtk.ScrolledWindow()
        scroll.set_overlay_scrolling(False)
        scroll.add(view)
        window.add(scroll)
        window.show_all()
        view.grab_focus()
        self.editor = SimpleNamespace(view=view, active=True, scroll=scroll, window=window)

    def test_live_frame_keeps_scroll_focus_and_cursor(self):
        editor = self.editor
        view, scroll = editor.view, editor.scroll
        buf = view.get_buffer()
        first = live_code_frame(editor)
        self.assertEqual(first.get_width(), view.get_allocated_width() * 2)
        self.assertEqual(first.get_height(), view.get_allocated_height() * 2)
        self.assertGreater(len(set(first.get_data().cast('I'))), 10)
        position = scroll.get_vadjustment()
        position.set_value(10)
        self.assertEqual(position.get_value(), 10)
        frame = live_code_frame(editor)
        self.assertNotEqual(first.get_data(), frame.get_data())
        self.assertEqual(position.get_value(), 10)
        self.assertIs(view.get_buffer(), buf)
        self.assertTrue(view.get_cursor_visible())
        self.assertTrue(view.is_focus())
        view.set_cursor_visible(False)
        self.assertEqual(live_code_frame(editor).get_data(), frame.get_data())
        self.assertFalse(view.get_cursor_visible())

    def test_capture_after_pending_layout(self):
        editor = self.editor
        view = editor.view
        view.set_left_margin(20)
        view.get_buffer().set_text("pending edit")
        view.queue_resize()
        frame = live_code_frame(editor)
        self.assertGreater(len(set(frame.get_data().cast('I'))), 10)
        editor.scroll.hide()
        self.assertIsNone(live_code_frame(editor))
