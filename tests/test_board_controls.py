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

    def test_delivered_page_results_release_without_cyclic_collection(self):
        import gc
        import weakref
        from concurrent.futures import Future
        from unittest.mock import patch
        from gi.repository import GLib
        from lessonboard import Page

        w = self.w
        doc = w.pages[0].document
        w.pages.extend(Page(doc, 0) for _ in range(8))
        refs = []
        was_enabled = gc.isenabled()
        gc.disable()
        try:
            with patch.object(w.executor, "submit", new=lambda *_: Future()):
                for dest in range(1, 9):
                    w.next_button.clicked()
                    job = w.pending_page
                    refs.append(weakref.ref(job))
                    job.set_result(doc.render(0))
                    del job
                    for _ in range(100):
                        if w.pending_page is None:
                            break
                        GLib.MainContext.default().iteration(False)
                    self.assertEqual(w.index, dest)
            self.assertEqual(len(w.cache), 2)
            self.assertFalse(any(ref() is not None for ref in refs))
        finally:
            if was_enabled:
                gc.enable()

    def test_icon_and_about(self):
        from unittest.mock import patch
        from gi.repository import Gdk
        from register_files import ICON
        import updates

        w = self.w
        self.assertIsNotNone(w.get_icon())
        self.assertIsInstance(w.brand, Gtk.Image)
        self.assertEqual(Path(w.brand.get_gicon()[0].get_file().get_path()), ICON)
        w.actions_button.set_active(True)
        with patch("webbar.open_in_browser") as launch:
            w.about_button.clicked()
            dialog = next(d for d in Gtk.Window.list_toplevels()
                          if isinstance(d, Gtk.AboutDialog) and d.get_visible())
            self.assertEqual(dialog.get_program_name(), "Lessonboard")
            self.assertEqual(dialog.get_version(), updates.VERSION)
            self.assertEqual(dialog.get_website(), "https://github.com/Applehead-DEV/Lessonboard-Releases/releases")
            self.assertEqual(dialog.get_logo().get_width(), 72)
            self.assertEqual(dialog.get_license_type(), Gtk.License.GPL_3_0_ONLY)
            launch.assert_not_called()
            self.assertTrue(dialog.emit("activate-link", dialog.get_website()))
            launch.assert_called_once_with(w, updates.RELEASES)
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.keyval = Gdk.KEY_Escape
            dialog.emit("key-press-event", event)
            self.assertFalse(dialog.get_visible())

    def test_about_uses_desktop_titlebar_and_lessonboard_icon(self):
        settings = self.w.get_settings()
        key = "gtk-dialogs-use-header"
        self.addCleanup(settings.set_property, key, settings.get_property(key))
        for prefer_header in (True, False):
            with self.subTest(prefer_header=prefer_header):
                settings.set_property(key, prefer_header)
                self.w.show_about()
                dialog = next(d for d in Gtk.Window.list_toplevels()
                              if isinstance(d, Gtk.AboutDialog) and d.get_visible())
                self.assertIsNone(dialog.get_titlebar())
                self.assertEqual(dialog.get_icon(), self.w.get_icon())
                buttons = [dialog.get_widget_for_response(response) for response in
                           (Gtk.ResponseType.CLOSE, Gtk.ResponseType.DELETE_EVENT)]
                close, = [b for b in buttons if b and b.get_visible()]
                close.clicked()
                self.assertFalse(dialog.get_visible())

    def test_hover_labels_cover_board_menus_and_floating_toolbar(self):
        from pageitems import CodeItem, TableItem
        w = self.w
        w.select_tool("pointer")
        w.board.insert_items([TableItem((.25, .25), .25, .1, (("1", "2"),))])
        w.board.insert_items([CodeItem("hello", (.2, .3), 960)])
        self.assertIs(w.selection_strip.get_parent(), w.selection_host)
        self.assertTrue(w.selection_host.get_has_window())
        self.assertTrue(w.selection_host.get_visible())
        self.assertFalse(w.eraser_mode.get_parent().query_child_packing(w.eraser_mode).expand)
        seen = set()

        def check(widget):
            if not widget or widget in seen:
                return
            seen.add(widget)
            if isinstance(widget, (Gtk.Button, Gtk.Scale, Gtk.SpinButton, Gtk.ComboBox)):
                self.assertTrue(widget.get_tooltip_text(), (widget, widget.get_accessible().get_name()))
                if isinstance(widget, Gtk.MenuButton):
                    check(widget.get_popover())
            elif isinstance(widget, Gtk.Container):
                for child in widget.get_children():
                    check(child)
        for bar in (w.selection_strip, w.actions_button, w.eraser_button, w.shape_button,
                    w.line_button, w.pen_button, w.files.control, w.insert_table_button, w.root):
            check(bar)
        w.board.clear_selection()
        self.assertFalse(w.selection_host.get_visible())

    def test_pen_arrow_button_history_and_reopen(self):
        from tempfile import TemporaryDirectory
        from canvas import Stroke, visible_layers
        from lessonfiles import lesson_snapshot
        from projectfile import load_project, save_project
        w = self.w
        w.select_tool("pointer")
        dot = Stroke((1, 0, 0), .008, [(.2, .3)])
        stroke = Stroke((0, 0, 1), .008, [(.2, .3), (.4, .32), (.55, .4)])
        w.board.insert_items([], [dot, stroke])
        w.board._selection.select((dot,))
        self.assertFalse(w.pen_arrow.get_visible())
        w.board._selection.select((stroke,))
        self.assertTrue(w.pen_arrow.get_visible())
        self.assertEqual(w.pen_arrow.get_tooltip_text(), "Add arrowhead")
        w.pen_arrow.clicked()
        self.assertTrue(w.board.selected_stroke().end_arrow)
        self.assertEqual(w.pen_arrow.get_tooltip_text(), "Remove arrowhead")
        w.pen_arrow.clicked()
        self.assertFalse(w.board.selected_stroke().end_arrow)
        w.undo()
        self.assertTrue(w.board.selected_stroke().end_arrow)
        with TemporaryDirectory() as folder:
            path = Path(folder)/"Arrow.lb"
            save_project(path, lesson_snapshot(w), 0)
            pages, _ = load_project(path)
            saved = visible_layers(pages[0][2])
            self.assertEqual([s.end_arrow for s in saved], [False, True])

    def test_outside_press_and_touch_cancel_pending_color(self):
        from gi.repository import Gdk
        w = self.w
        w.select_tool("pen")
        original = w.prefs.colors[0]
        for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.TOUCH_BEGIN):
            w.edit_slot(0)
            dialog = w.color_dialog
            dialog.chooser.set_rgba(Gdk.RGBA(.12, .34, .56, 1))
            event = Gdk.Event.new(kind)
            event.window = dialog.get_window()
            self.assertFalse(dialog._outside_press(dialog, event))
            self.assertIs(w.color_dialog, dialog)
            event.window = w.board.get_window()
            self.assertTrue(dialog.emit("event", event))
            self.assertIsNone(w.color_dialog)
            self.assertEqual(w.prefs.colors[0], original)

    def test_pen_alpha_is_shared_by_swatches_only(self):
        from gi.repository import Gdk
        w = self.w
        w.select_tool("pen")
        w.transparency.set_value(47)
        for i in range(6):
            w.select_slot(i)
            self.assertEqual(w.board._opacity, .53)
        w.edit_slot(5)
        self.assertFalse(w.color_dialog.chooser.get_use_alpha())
        w.color_dialog.chooser.set_rgba(Gdk.RGBA(.4, .3, .1, 1))
        w.color_dialog.response(Gtk.ResponseType.OK)
        self.assertEqual(w.prefs.transparency, 47)
        w.set_line_color("#0022ee99")
        w.select_tool("line")
        self.assertEqual(w.board._opacity, .6)
        w.line_color.clicked()
        self.assertTrue(w.color_dialog.chooser.get_use_alpha())
        w.color_dialog.response(Gtk.ResponseType.CANCEL)
        w.select_tool("pen")
        self.assertEqual(w.board._opacity, .53)
        w.board.quick_arrow = "end"
        x, y, width, height = w.board._geometry()
        w.board._begin(None, x+width*.2, y+height*.3)
        w.board._end(None, 100, 0)
        self.assertEqual(w.board.visible_items()[-1].opacity, .6)
        w.select_tool("shape")
        self.assertEqual(w.board._opacity, 1)
        w.select_tool("pen")
        self.assertEqual(w.board._opacity, .53)

    def test_tool_palettes_open_towards_board_one_at_a_time(self):
        window = self.w
        for menu in (window.pen_button, window.insert_table_button, window.shape_button,
                     window.insert_table_button, window.line_button, window.add_page_button):
            menu.set_active(True)
            self.assertEqual(menu.get_direction(), window.pen_button.get_direction())
            self.assertEqual([m for m in window.tool_menus if m.get_active()], [menu])
            self.assertFalse(any(m.get_popover().get_mapped() for m in window.tool_menus if m != menu))

    def test_floating_controls_shrink_together_and_stop_at_default_size(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from tableitem import TableItem

        w = self.w
        w.select_tool("pointer")
        w.board.insert_items((TableItem((.1, .2), .45, .1, (("x", "y"),)),))
        buttons = w.mover.grip, w.tables.fill, w.tables.lines, w.selection_more

        def sizes(width, viewport=(1400, 900)):
            with patch.object(w.board, "_size", return_value=viewport), \
                    patch.object(w.board, "selection_rect", return_value=(20, 100, width, 90)):
                self.assertTrue(w.position_selection_controls(w.overlay, w.selection_strip, SimpleNamespace()))
                return {tuple(button.get_size_request()) for button in buttons}

        self.assertEqual(sizes(1000), {(30, 30)})
        self.assertEqual(sizes(80), {(24, 24)})
        self.assertEqual(sizes(1000, (450, 480)), {(26, 26)})
        self.assertEqual(sizes(2200, (3840, 2160)), {(30, 30)})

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

    def test_blank_portrait_opens_at_top_and_tracks_visible_page(self):
        from unittest.mock import patch
        board = self.w.board
        with patch.object(board, "_size", return_value=(1600, 900)):
            self.assertIsNone(board._vertical_view())
            self.w.toggle_preview_orientation(self.w.pages[0])
            x, y, width, height = board._geometry()
            self.assertAlmostEqual(width, 1552)
            self.assertAlmostEqual(y, 24)
            self.assertAlmostEqual(height/width, 22/17)
            start, end = board._vertical_view()
            self.assertEqual(start, 0)
            self.assertLess(end, 1)
            board._pan_begin(None, 400, 400)
            board._pan_move(None, 0, -300)
            start, end = board._vertical_view()
            self.assertTrue(0 < start < end < 1)
            board._pan_end(None, 0, -3000)
            self.assertEqual(board._vertical_view()[1], 1)
            board.fit()
            self.assertEqual(board._vertical_view()[0], 0)
            self.w.add_blank_page()
            self.assertEqual(board._geometry(), (x, y, width, height))
        with patch.object(board, "_size", return_value=(420, 900)):
            self.assertIsNone(board._vertical_view())
            board.set_zoom(3)
            self.assertIsNotNone(board._vertical_view())
            board.set_page(None, [])
            self.assertIsNone(board._vertical_view())

    def test_shape_toolbar_after_compact_resize(self):
        import time
        from shapes import ShapeItem

        def wait_until(ready):
            deadline = time.monotonic()+2
            while not ready() and time.monotonic() < deadline:
                Gtk.main_iteration_do(False)
                time.sleep(.003)
            self.assertTrue(ready())

        w = self.w
        w.select_tool("pointer")
        for width, height, compact in ((1000, 680, False), (730, 465, True)):
            w.resize(width, height)
            wait_until(lambda: w.get_size().width == width and w.layout_state == (compact, True))
        shape = ShapeItem("quadrant", (.36, .4), .24, .2, (0, .4, .7), .005, 1)
        w.board.insert_items((shape,))
        outline, fill = w.shape_colors
        wait_until(lambda: outline.get_mapped() and outline.get_child().get_allocated_width() == 18)
        self.assertFalse(fill.get_visible())
        self.assertTrue(w.width_button.get_mapped())

    def test_timer_popup_does_not_resize_bars(self):
        import time
        from types import SimpleNamespace

        w = self.w

        def wait_for(condition):
            end = time.monotonic() + 3
            while not condition():
                self.assertLess(time.monotonic(), end)
                Gtk.main_iteration_do(False)
                time.sleep(.002)

        def state():
            return (w.layout_state, w.header.get_spacing(), w.tools.get_spacing(),
                    w.footer.get_spacing(), w.brand.get_visible(),
                    w.board.scroll_cue.get_size_request()[0])

        for width, height, compact in ((980, 680, False), (740, 490, True)):
            w.resize(width, height)
            wait_for(lambda: w.get_size().width == width and w.layout_state == (compact, True))
            before = state()
            w.timer_button.clicked()
            settings = w.timers.settings
            wait_for(lambda: settings.popup.get_mapped())
            # Reproduce a Wayland child surface notification on every backend.
            popup_event = SimpleNamespace(window=settings.popup.get_window(), width=248, height=290)
            self.assertNotEqual(popup_event.window, w.get_window())
            self.assertFalse(w.window_configured(w, popup_event))
            self.assertEqual(state(), before)
            settings.close()
            wait_for(lambda: w.timers.settings is None)
            self.assertEqual(state(), before)

    def test_scroll_cue_scales_down_and_stays_capped(self):
        from types import SimpleNamespace
        def width(w, h):
            self.w.size_scroll_cue(None, SimpleNamespace(width=w, height=h))
            return self.w.board.scroll_cue.get_size_request()[0]
        self.assertLess(width(640, 460), width(1000, 680))
        self.assertEqual(width(1000, 680), width(3840, 2160))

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

    def test_public_github_link(self):
        from unittest.mock import patch
        from updates import REPO
        w = self.w
        w.actions_button.set_active(True)
        github = w.about_button.get_parent().get_children()[1]
        self.assertEqual(github.get_tooltip_text(), "Lessonboard GitHub")
        self.assertEqual(github.get_accessible().get_name(), "Lessonboard GitHub")
        icon, _ = github.get_image().get_gicon()
        from gi.repository import GdkPixbuf
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(icon.get_file().get_path())
        self.assertEqual((pixbuf.get_width(), pixbuf.get_height()), (16, 16))
        with patch("webbar.open_in_browser") as launch, patch("updatedialog.UpdateDialog") as check:
            github.clicked()
            launch.assert_called_once_with(w, f"https://github.com/{REPO}")
            check.assert_not_called()
        self.assertFalse(w.actions_button.get_active())
        self.assertFalse(any(isinstance(d, Gtk.AboutDialog) for d in Gtk.Window.list_toplevels()))

    def test_shortcuts_menu_and_restoring_controls(self):
        w = self.w
        w.insertion.place("Select me", None)
        w.actions_button.set_active(True)
        entries = w.actions_button.get_popover().get_child().get_children()
        about, github = entries[3].get_children()
        self.assertIs(about, w.about_button)
        self.assertEqual([entry.get_label() for entry in (*entries[:3], about, entries[4])],
                         ["Auto-show touch keyboard", "Keyboard Shortcuts", "Check for Updates", "About", "Help"])
        entries[1].clicked()
        self.assertTrue(w.shortcut_editor.get_visible())
        w.shortcut_editor.destroy()

        w.presenting = True
        w.presentation_layout(True)
        self.assertTrue(w.fullscreen_bars.touch_pinned)
        self.assertTrue(all(bar.get_visible() for bar in w.fullscreen_bars.bars))
        w.fullscreen_bars.collapse.clicked()
        self.assertTrue(w.fullscreen_bars.reveal.get_visible())
        w.fullscreen_bars.reveal.clicked()
        self.assertTrue(all(bar.get_visible() for bar in w.fullscreen_bars.bars))
        w.close_tool_menus()
        bars = w.fullscreen_bars
        self.assertTrue(bars.touch_pinned)
        bars._motion(-1, -1)
        self.assertFalse(bars.timers)
        self.assertIs(bars.rail.get_parent(), bars.frames[bars.rail])
        w.page_sidebar._open()
        bars.collapse.clicked()
        self.assertFalse(w.page_sidebar.opened)
        self.assertFalse(bars.touch_pinned)
        self.assertFalse(any(bar.get_visible() for bar in bars.bars))
        w.toggle_controls()
        self.assertTrue(bars.touch_pinned)
        self.assertTrue(all(bar.get_visible() for bar in bars.bars))
        self.assertFalse(w.page_sidebar.opened)
        w.toggle_controls()
        self.assertFalse(any(bar.get_visible() for bar in bars.bars))
        w.presenting = False
        w.presentation_layout(False)
        self.assertIs(bars.rail.get_parent(), w.overlay.get_parent())
        self.assertTrue(bars.rail.get_visible())

    def test_presentation_rail_hover_ignores_object_drag(self):
        from unittest.mock import patch
        w = self.w
        w.presenting = True
        w.presentation_layout(True)
        bars = w.fullscreen_bars
        bars.hide_for_touch()
        with patch.object(w.overlay, "get_allocated_width", return_value=1200), \
                patch.object(w.overlay, "get_allocated_height", return_value=800):
            with patch.object(w.board.trash, "active", True):
                bars._motion(1199, 400)
                self.assertFalse(bars.rail.get_visible())
            bars._motion(1199, 400)
            self.assertTrue(bars.rail.get_visible())
            bars._motion(600, 400)
            self.assertIn(bars.rail, bars.timers)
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
