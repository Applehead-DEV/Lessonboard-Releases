"""Offline checks for embedded calculator geometry and board operations."""
import os
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from calculatorframe import CalculatorFrame, transformed
from imagecrop import ImageCrop
from pageitems import CalculatorItem, ImageItem, WebItem


class GeometryTests(unittest.TestCase):
    def test_preview_is_scoped_to_a_single_inactive_web_drag(self):
        from types import SimpleNamespace
        from dataclasses import replace
        from canvas import BoardCanvas
        from selection import Gesture
        frame = 0, 0, 600, 360
        item = WebItem.centered(frame, frame[2:])
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 600, 360))
        drag = Gesture((100, 100), "move", item, False, moving=True)
        board = SimpleNamespace(crop=None, calculator_frame=None, playback_layer=None,
                                selected_objects={item}, get_scale_factor=lambda: 1)

        def paint(current=item, geometry=frame):
            return BoardCanvas._paint_web_drag(board, cr, geometry, current, drag)

        self.assertTrue(paint())
        old = drag.web_preview[1]
        self.assertTrue(paint(replace(item, pos=(.1, .1))))
        self.assertIs(drag.web_preview[1], old)
        item.key.frame_revision += 1
        self.assertTrue(paint())
        self.assertIsNot(drag.web_preview[1], old)
        self.assertFalse(paint(geometry=(0, 0, 8000, 8000)))
        self.assertFalse(paint(replace(item, crop=(0, 0, 100, 100))))
        self.assertFalse(paint(replace(item, group_id="mixed")))
        board.playback_layer = object()
        self.assertFalse(paint())
        board.playback_layer = None
        drag.action = "se"
        self.assertFalse(paint())

    def test_centered_in_visible_part_of_page(self):
        geo = -800, -200, 2450, 1380
        item = CalculatorItem.centered(geo, (700, 510))
        x, y, width, height = item.rect(geo)
        self.assertAlmostEqual(x + width/2, 350)
        self.assertAlmostEqual(y + height/2, 255)
        self.assertGreater(min(x, y), 0)
        self.assertAlmostEqual(width/height, 1.6)

    def test_new_blocks_recover_the_full_size_even_after_resizing_a_crop(self):
        geo = (0, 0, 1200, 800)
        for kind in (WebItem, CalculatorItem):
            original = kind.centered(geo, (1200, 800))
            cropped = transformed(original, geo, "crop-w", 200, 0)
            cropped = transformed(cropped, geo, "crop-s", 0, -100)
            cropped = transformed(cropped, geo, "se", -150, -100)
            cropped = transformed(cropped, geo, "zoom-out", 0, 0)
            fresh = kind.centered(geo, (1200, 800), cropped.uncropped_size)
            self.assertEqual(fresh.viewport(geo)[0], (300, 212, 600, 375))
            self.assertEqual((fresh.layout_width, fresh.layout_height), (960, 600))
            self.assertIsNone(fresh.crop)
            self.assertIsNot(fresh.key, cropped.key)
            self.assertIsNot(fresh.surface, cropped.surface)
            narrow = kind.centered(geo, (400, 600), cropped.uncropped_size)
            self.assertEqual(narrow.viewport(geo)[0], (0, 175, 400, 250))

    def test_web_size_preferences_are_independent_and_validated(self):
        from preferences import Preferences
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            prefs = Preferences()
            self.assertIsNone(prefs.browser_size)
            self.assertIsNone(prefs.calculator_size)
            prefs.browser_size = (.4, 960, 540)
            prefs.calculator_size = (.3, 800, 720)
            prefs.save()
            restored = Preferences()
            self.assertEqual(restored.browser_size, prefs.browser_size)
            self.assertEqual(restored.calculator_size, prefs.calculator_size)
            prefs.path.write_text("[board]\nbrowser_size = nan 0 8\ncalculator_size = bad data\n")
            restored = Preferences()
            self.assertIsNone(restored.browser_size)
            self.assertIsNone(restored.calculator_size)

    def test_all_four_edges_reveal_the_same_source(self):
        geo = 0, 0, 1200, 800
        item = CalculatorItem.centered(geo, (1200, 800))
        rect, offset, width = item.viewport(geo)
        self.assertEqual((rect, offset, width), ((200, 150, 800, 500), (0, 0), 800))
        for edge, delta, expected in (
                ("w", (320, 0), (-320, 0)), ("e", (-480, 0), (0, 0)),
                ("s", (0, -90), (0, 0)), ("n", (0, 75), (0, -75))):
            with self.subTest(edge=edge):
                crop = ImageCrop(item)
                for sign in (1, -1):
                    _, (x, y, x2, y2) = next(bar for bar in crop.bars(geo) if bar[0] == edge)
                    self.assertTrue(crop.begin(geo, (x+x2)/2, (y+y2)/2))
                    crop.move(geo, delta[0]*sign, delta[1]*sign)
                    crop.release()
                    self.assertIs(crop.draft.key, item.key)
                    self.assertIs(crop.draft.surface, item.surface)
                    if sign == 1:
                        self.assertEqual(crop.draft.viewport(geo)[1:], (expected, 800))
                self.assertIsNone(crop.draft.crop)
                self.assertEqual(crop.draft.viewport(geo), item.viewport(geo))


class FrameTests(unittest.TestCase):
    def setUp(self):
        self.geo = (0, 0, 1200, 800)
        self.item = CalculatorItem.centered(self.geo, (1200, 800))

    def test_live_handles_leave_the_graph_alone(self):
        frame = CalculatorFrame(self, self.item)
        self._geometry = lambda: self.geo
        self.assertIsNone(frame.action_at(520, 300))
        for edge, grip, bar in (("n", (600, 143), (644, 143)), ("s", (600, 657), (644, 657)),
                                ("w", (193, 400), (193, 444)), ("e", (1007, 400), (1007, 444))):
            for radius in (7, 15):
                self.assertEqual(frame.action_at(*grip, radius), edge)
                self.assertEqual(frame.action_at(*bar, radius), "crop-" + edge)
        self.assertEqual(frame.action_at(1007, 300), "e")
        self.assertEqual(frame.action_at(193, 143), "nw")

    def test_reflow_preserves_font_size_and_opposite_edge(self):
        for edge, delta, expected in (
                ("n", (0, -100), (200, 50, 800, 600)),
                ("s", (0, 100), (200, 150, 800, 600)),
                ("e", (100, 0), (200, 150, 900, 500)),
                ("w", (-100, 0), (100, 150, 900, 500))):
            draft = transformed(self.item, self.geo, edge, *delta)
            self.assertEqual(draft.viewport(self.geo)[0], expected)
            self.assertEqual((draft.layout_width, draft.layout_height), expected[2:])
            self.assertIs(draft.key, self.item.key)

    def test_move_scale_zoom_crop_and_copy(self):
        moved = transformed(self.item, self.geo, "move", 50, -50)
        self.assertEqual(moved.viewport(self.geo)[0], (250, 100, 800, 500))
        scaled = transformed(moved, self.geo, "se", -80, -50)
        self.assertEqual(scaled.viewport(self.geo)[0], (250, 100, 720, 450))
        self.assertEqual(scaled.layout_width, 800)
        tall = transformed(moved, self.geo, "s", 0, 100)
        small = transformed(tall, self.geo, "zoom-out", 0, 0)
        self.assertEqual(small.viewport(self.geo), tall.viewport(self.geo))
        self.assertGreater(small.layout_height, tall.layout_height)
        self.assertEqual(transformed(small, self.geo, "zoom-in", 0, 0).layout_height, tall.layout_height)
        cropped = transformed(small, self.geo, "crop-n", 0, 80)
        self.assertEqual(cropped.viewport(self.geo)[1], (0, -80))
        self.assertEqual(cropped.still().rect(self.geo), cropped.rect(self.geo))
        self.assertIsNone(transformed(cropped, self.geo, "crop-n", 0, -80).crop)


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class CalculatorTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()

    def test_browser_and_desmos_toolbars_scale_text_and_keep_hints(self):
        import time
        ed, board = self.w.calculator, self.w.board
        ed._make_controls()
        board._size = lambda: (1200, 750)
        ed.item = WebItem.centered(board._geometry(), board._size())
        board.calculator_frame = CalculatorFrame(board, ed.item)
        ed.active = Mock(browser=True, version="georgia")
        ed.version.set_active_id("georgia")
        address = ed.webbar.address
        address.set_text("https://example.org/")
        self.assertIn("Ctrl+L", address.get_tooltip_text())
        for widget in (ed.grip, *ed.zoom_tools, ed.pin_button, ed.version, ed.more,
                       *ed.webbar.navigation, *ed.webbar.extras):
            self.assertTrue(widget.get_tooltip_text())

        def size(field, width):
            ed._adapt_controls(width)
            # Let GTK's entry font transition finish before measuring.
            until = time.monotonic() + .3
            while time.monotonic() < until:
                Gtk.main_iteration_do(False)
                time.sleep(.002)
            return field.create_pango_layout("Graphing calculator").get_pixel_size().width

        with patch.object(ed, "reposition"):
            ed.controls.show()
            self.assertTrue(ed.controls_host.get_visible())
            self.assertTrue(ed.controls_host.get_has_window())
            for field in (address, ed.version):
                ed.active.browser = field is address
                ed.version.set_visible(field is ed.version)
                ed.webbar.set_visible(field is address)
                full = size(field, 800)
                small = size(field, 250)
                self.assertLess(small, full)
                self.assertGreaterEqual(small, full * .75)
                self.assertEqual(size(field, 1800), full)
            self.assertEqual(address.get_text(), "https://example.org/")
            self.assertEqual(ed.version.get_active_id(), "georgia")
            ed.controls.hide()
            self.assertFalse(ed.controls_host.get_visible())
            ed.active = None

    def test_live_scaling_defers_webkit_resize_and_ignores_late_preview(self):
        editor, board = self.w.calculator, self.w.board
        item = CalculatorItem.centered(board._geometry(), board._size())
        editor.item = item
        editor.active = tab = Mock()
        tab.view.get_scale_factor.return_value = 1
        editor.positions[tab.host] = item.viewport(board._geometry())[0]
        board.calculator_frame = CalculatorFrame(board, item)
        with patch.object(board, "_commit_pointer") as commit:
            editor.start = (item, "se")
            editor._preview_scale()
            callback = tab.web.snapshot.call_args.args[0]
            for delta in (-10, -20, -30):
                editor._update(None, delta, delta)
            tab.resize.assert_not_called()
            editor._end(None, -30, -30)
            callback(Mock())
            self.assertIsNone(board.calculator_frame.preview)
            tab.resize.assert_called_once()
            commit.assert_called_once()
            editor.start = (editor.item, "nw")
            editor._preview_scale()
            tab.web.snapshot.call_args.args[0](Mock())
            self.assertIsNotNone(board.calculator_frame.preview)
            editor._cancel()
            self.assertIsNone(board.calculator_frame.preview)
            self.assertFalse(editor.scaling)
            commit.assert_called_once()
        editor.active = None

    def test_inactive_edge_drag_refreshes_web_layout_on_release_and_history(self):
        editor, board = self.w.calculator, self.w.board
        self.w.select_tool("pointer")
        item = CalculatorItem.centered(board._geometry(), board._size())
        tab = editor.tabs[item.key] = Mock(ready=True, layout_width=800, layout_height=500)
        board.insert_items((item,))
        x, y, w, h = item.rect(board._geometry())
        board._begin(None, x+w/2, y+h)
        board._move(None, 0, -30)
        tab.capture.assert_not_called()
        board._end(None, 0, -30)
        tab.capture.assert_called_once_with(refresh=True)
        resized = board.selected_image
        self.assertEqual(self.w.prefs.calculator_size, resized.uncropped_size)
        self.assertLess(resized.layout_height, item.layout_height)
        self.assertEqual(tab.layout_height, resized.layout_height)
        self.w.undo()
        self.assertEqual(tab.layout_height, item.layout_height)
        self.assertEqual(self.w.prefs.calculator_size, item.uncropped_size)
        self.w.redo()
        self.assertEqual(self.w.prefs.calculator_size, resized.uncropped_size)
        self.assertEqual(tab.layout_height, resized.layout_height)
        self.assertEqual(tab.capture.call_count, 3)

    def test_version_setting_is_validated_and_remembered(self):
        from preferences import Preferences
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            prefs = Preferences()
            self.assertEqual(prefs.desmos_version, "georgia")
            prefs.desmos_version = "collegeboard"
            prefs.save()
            self.assertEqual(Preferences().desmos_version, "collegeboard")
            prefs.desmos_version = "https://example.org"
            prefs.save()
            self.assertEqual(Preferences().desmos_version, "georgia")

    def test_switch_releases_unedited_tabs_and_restores_interacted_versions(self):
        editor = self.w.calculator
        editor._make_controls()
        editor.item = item = CalculatorItem.centered((0, 0, 1200, 800), (1200, 800))
        original = Mock(version="georgia", browser=False, interacted=False, failed=False)
        editor.active = editor.tabs[item.key] = original
        college = Mock(version="collegeboard", browser=False, interacted=True, failed=False, generation=0)
        standard = Mock(version="standard", browser=False, interacted=False, failed=False)
        with patch.object(editor, "_new_tab", side_effect=[college, standard]) as create, \
                patch.object(editor, "reposition"), patch.object(self.w, "remember_option") as remember:
            editor.version.set_active_id("georgia")
            create.assert_not_called()
            editor.version.set_active_id("collegeboard")
            original.release.assert_called_once()
            editor.version.set_active_id("standard")
            self.assertTrue(college.parked)
            college.host.hide.assert_called_once()
            editor.version.set_active_id("collegeboard")
            self.assertIs(editor.active, college)
            self.assertFalse(college.parked)
            standard.release.assert_called_once()
            self.assertEqual(create.call_count, 2)
            remember.assert_called_with("desmos_version", "collegeboard")
            editor.active.browser = True
            editor.version.set_active_id("georgia")
            self.assertIs(editor.active, college)

    def test_alternate_engine_creates_and_captures_both_kinds_of_block(self):
        from webbar import HOME

        class TestView:
            def __init__(self):
                self.widget = Gtk.DrawingArea()
                self.loaded = None

            def load(self, uri):
                self.loaded = uri

            def set_zoom(self, zoom):
                self.zoom = zoom

            def snapshot(self, callback):
                self.deliver = callback

            def mute(self, muted):
                self.muted = muted

            def playing_audio(self):
                return False

            def progress(self):
                return 1.0

            def history(self):
                return False, False

        editor = self.w.calculator
        engine = Mock()
        engine.filters.ready = True
        engine.filters.available = False
        engine.new_view.side_effect = lambda tab, related: TestView()
        editor.engine_factory = Mock(return_value=engine)
        for browser in (False, True):
            editor.insert(browser)
            tab, item = editor.active, editor.item
            self.assertEqual(tab.web.loaded, tab.uri)
            self.assertEqual(tab.uri == HOME, browser)
            self.assertGreater(tab.web.zoom, 0)
            tab.load_finished(tab.uri)
            editor.finish()
            self.assertTrue(tab.capturing)
            tab.web.deliver(cairo.ImageSurface(cairo.FORMAT_RGB24, 2400, 1500))
            self.assertEqual(item.key.frame_revision, 1)
            self.assertTrue(tab.has_frame)
            self.assertFalse(tab.capturing)
            editor.open(item)
            self.assertIs(editor.active, tab)
            editor.finish()
            tab.web.deliver(None)
            self.assertEqual(item.key.frame_revision, 1)
        editor.engine_factory.assert_called_once_with(self.w)

    def test_missing_webkit_does_not_change_board_or_history(self):
        self.assertIsNone(self.w.calculator.engine)
        with patch("gi.require_version", side_effect=ValueError):
            self.w.calculator_button.clicked()
        self.assertIn("WebKitGTK", self.w.notice.get_text())
        self.assertFalse(self.w.board.visible_items())
        self.assertFalse(self.w.pages[0].undo_order)

    def test_history_and_independent_copies(self):
        from boardclipboard import SelectionSnapshot
        board = self.w.board
        self.w.select_tool("pointer")
        item = CalculatorItem(cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50),
                              (.3, .3), .25, crop=(0, 5, 30, 45))
        board.insert_items((item,))
        self.w.undo()
        self.assertFalse(board.visible_items())
        self.w.redo()
        self.assertIs(board.visible_items()[0], item)
        board._selection.select((item,))
        self.assertTrue(self.w.open_calculator_action.get_visible())
        SelectionSnapshot(board).paste(board)
        copied = board.selected_image
        self.assertIs(type(copied), ImageItem)
        self.assertEqual(copied.crop, item.crop)
        self.assertIsNot(copied.surface, item.surface)
        editor = self.w.calculator
        editor.tabs[item.key] = Mock(version="collegeboard", browser=False)
        browser = WebItem(item.surface, (.6, .4), .24, layout_height=720)
        editor.tabs[browser.key] = Mock(version=None, browser=True, uri="https://example.org/lesson")
        board.insert_items((browser,))
        with patch.object(editor, "open") as opened:
            self.w.duplicate_preview_page(self.w.pages[0])
        duplicate, still, web = board.visible_items()
        opened.assert_called_once_with(duplicate)
        self.assertIs(still, copied)
        for source, new in ((item, duplicate), (browser, web)):
            self.assertIs(type(new), type(source))
            self.assertIsNot(new.surface, source.surface)
            self.assertIsNot(new.key, source.key)
            self.assertEqual(new.crop, source.crop)
            self.assertEqual(new.viewport(board._geometry()), source.viewport(board._geometry()))
        self.assertEqual(editor.pending[duplicate.key], ("collegeboard", None))
        self.assertEqual(editor.pending[web.key], (None, "https://example.org/lesson"))
        self.assertEqual(len(editor.tabs), 2)

    def test_duplicate_selected_web_blocks_keeps_settings_and_undo(self):
        editor, board = self.w.calculator, self.w.board
        self.w.select_tool("pointer")
        for kind, settings in ((CalculatorItem, ("standard", None)), (WebItem, (None, "https://example.org/"))):
            item = kind(cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50), (.3, .3), .25,
                        crop=(5, 4, 70, 48), layout_width=960, layout_height=600)
            editor.pending[item.key] = settings
            board.insert_items((item,))
            with patch.object(editor, "open") as opened:
                self.w.duplicate_selection()
            new = board.visible_items()[-1]
            opened.assert_called_once_with(new)
            self.assertIs(type(new), kind)
            self.assertIsNot(new.key, item.key)
            self.assertIsNot(new.surface, item.surface)
            self.assertEqual(editor.pending[new.key], settings)
            self.assertEqual((new.layout_width, new.layout_height, new.crop), (960, 600, item.crop))
            self.w.undo()
            self.assertIs(board.visible_items()[-1], item)
            self.w.redo()
            self.assertIs(board.visible_items()[-1], new)

    def test_playing_browser_stays_live_across_tools_until_leaving_page(self):
        self.w.select_tool("pointer")
        board, editor = self.w.board, self.w.calculator
        item = WebItem.centered(board._geometry(), board._size())
        board.insert_items((item,))
        editor.controls = Mock()
        tab = Mock(browser=True, ready=True, playing=True, host=Gtk.Stack())
        editor.overlay.add_overlay(tab.host)
        tab.view.get_scale_factor.return_value = 1
        tab.page.return_value = self.w.pages[0]
        editor.tabs[item.key] = tab

        def capture(keep_live=False):
            if not keep_live:
                editor.end_playback(tab)
        tab.capture.side_effect = capture
        editor.item, editor.active = item, tab
        editor.finish()
        tab.capture.assert_called_once_with(keep_live=True)
        self.assertIn(tab, editor.playback)
        for tool in ("pen", "eraser", "shape", "line", "text", "code", "pan", "pointer"):
            self.w.select_tool(tool)
            self.assertIn(tab, editor.playback)
            self.assertTrue(editor.media_layer.get_visible())
        tab.capture.assert_called_once_with(keep_live=True)
        self.w.add_blank_page()
        self.assertNotIn(tab, editor.playback)
        self.assertFalse(editor.media_layer.get_visible())
        tab.capture.assert_called_with()

    def test_direct_playback_uploads_on_damage_without_covering_the_host(self):
        board, editor = self.w.board, self.w.calculator
        item = WebItem.centered(board._geometry(), board._size())
        board.insert_items((item,))
        tab = Mock(browser=True, ready=True, playing=True, host=Gtk.Stack())
        tab.web.direct = True
        tab.view.get_scale_factor.return_value = 1
        tab.page.return_value = self.w.pages[0]
        editor.overlay.add_overlay(tab.host)
        editor.tabs[item.key] = tab
        editor.playback.add(tab)
        editor.sync_playback()
        self.assertIs(board.playback_layer, editor)
        self.assertIsNone(editor.media_layer)
        board.queue_draw_area(0, 0, 5, 5)
        board.queue_draw()
        for _ in range(50):
            if not editor.ink_pending:
                break
            Gtk.main_iteration_do(False)
        tab.web.paint_overlay.assert_called_once()
        self.assertFalse(tab.web.paint_overlay.call_args.args[1])
        board.queue_draw()
        editor.end_playback(tab)
        self.assertIsNone(board.playback_layer)
        editor._upload_ink()
        tab.web.paint_overlay.assert_called_once()

    def test_inactive_nonplaying_web_page_still_uses_a_snapshot(self):
        self.w.select_tool("pointer")
        editor = self.w.calculator
        editor.controls = Mock()
        editor.active = tab = Mock(browser=True, ready=True, playing=False)
        tab.web.playing_audio.return_value = False
        editor.finish()
        tab.capture.assert_called_once_with()
        self.assertFalse(editor.playback)
