"""Pointer editing and clipboard integration on a GTK display."""
from pathlib import Path
import sys
import unittest

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from pageitems import CalculatorItem, ImageItem, WebItem
from shapes import ShapeItem
from textlayer import Span, TextItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class SelectionEditTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.window = LessonWindow(None)
        self.addCleanup(self.window.destroy)
        self.window.add_blank_page()
        self.window.select_tool("pointer")
        self.board = self.window.board
        self.image = ImageItem(cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 100), (.1, .2), .3)
        self.shape = ShapeItem("circle", (.5, .5), .12, .12, (.8, .2, .1), .004, .7)

    def test_pointer_reselects_formats_and_edits_text(self):
        board, window = self.board, self.window
        item = board.apply_text(None, (.3, .4), "A lesson note", "#224466", 20)
        x, y, width, height = item.rect(board._geometry())
        def click():
            board._begin(None, x + width / 2, y + height / 2)
            board._end(None, 0, 0)
        click()
        self.assertTrue(window.text_overlay.frame.get_visible())
        window.text_controls.toggle_style("bold")
        self.assertIn(board.selected_text, board.selected_objects)
        self.assertTrue(board.selected_text.spans[0].bold)
        board.clear_selection()
        self.assertFalse(window.text_overlay.frame.get_visible())
        click()
        click()
        self.assertTrue(board.editing_text)
        self.assertEqual(window.get_focus(), window.text_overlay.view)
        self.assertEqual(window.tool, "pointer")

    def test_reselect_and_expand_image_after_edge_drag(self):
        board = self.board
        board.insert_items([self.image])
        geo = board._geometry()
        x, y, w, h = self.image.rect(geo)
        board._begin(None, x, y + h / 2 + min(44, h / 4))
        board._end(None, w / 4, 0)
        trimmed = board.selected_image
        self.assertEqual(trimmed.source_box, (50, 0, 200, 100))
        board.clear_selection()
        board._begin(None, x + w / 2, y + h / 2)
        board._end(None, 0, 0)
        board._begin(None, x + w / 4, y + h / 2 + min(44, h / 4))
        board._end(None, -w / 4, 0)
        self.assertEqual(board.selected_image.source_box, self.image.source_box)
        self.assertIs(board.selected_image.surface, self.image.surface)
        self.window.undo()
        self.assertIs(board.selected_image, trimmed)

    def test_image_and_web_edge_squares_resize_independently_of_crop(self):
        board = self.board
        geo = board._geometry()
        for kind in (ImageItem, CalculatorItem, WebItem):
            item = kind(self.image.surface, (.3, .3), .36, crop=(10, 10, 190, 90))
            board.insert_items([item])
            x, y, w, h = item.rect(geo)
            for edge, start, delta, expected in (
                    ("n", (x+w/2, y), (0, -24), (x, y-24, w, h+24)),
                    ("s", (x+w/2, y+h), (0, 24), (x, y, w, h+24)),
                    ("w", (x, y+h/2), (-24, 0), (x-24, y, w+24, h)),
                    ("e", (x+w, y+h/2), (24, 0), (x, y, w+24, h))):
                with self.subTest(kind=kind, edge=edge):
                    board._begin(None, *start)
                    self.assertIsNone(board.crop)
                    self.assertEqual(board._selection.drag.action, edge)
                    board._end(None, *delta)
                    resized = board.selected_image
                    self.assertEqual(item.source_box, resized.source_box)
                    self.assertIs(item.surface, resized.surface)
                    for actual, target in zip(resized.rect(geo), expected):
                        self.assertAlmostEqual(actual, target)
                    self.window.undo()
                    self.assertIs(board.selected_image, item)
                    self.window.redo()
                    self.assertIs(board.selected_image, resized)
                    self.window.undo()

    def test_selection_menu_for_mixed_annotations(self):
        w, board = self.window, self.board
        mark = Stroke((0, 0, 1), .02, [(.15, .2), (.3, .4)])
        text = TextItem("Lesson", "#112233", 14, (.2, .3), 600)
        board.insert_items([text, self.image, self.shape], [mark])
        originals = board.selected_objects
        menu = w.selection_more
        actions = {b.get_label(): b for b in menu.get_popover().get_child().get_children()}
        self.assertFalse(actions["Edit text"].get_visible())
        menu.set_active(True)
        actions["Copy"].clicked()
        clipboard = w.insertion.clipboard.snapshot
        self.assertIsNotNone(clipboard)
        menu.set_active(True)
        actions["Duplicate"].clicked()
        self.assertIs(w.insertion.clipboard.snapshot, clipboard)
        copies = board.selected_objects
        self.assertEqual(len(copies), 4)
        self.assertTrue(originals.isdisjoint(copies))
        self.assertNotEqual(board.selection_rect()[:2], clipboard.rect[:2])
        self.assertEqual(len(board.visible_items()), 6)
        menu.set_active(True)
        actions["Delete"].clicked()
        self.assertFalse(w.selection_strip.get_visible())
        self.assertEqual(set(board.visible_items()), {text, self.image, self.shape})
        w.undo()
        self.assertEqual(len(board.visible_items()), 6)
        w.undo()
        self.assertEqual(len(board.visible_items()), 3)
        w.redo()
        self.assertEqual(len(board.visible_items()), 6)

    def test_text_tool_menu_enters_editor(self):
        w, board = self.window, self.board
        w.select_tool("text")
        board.apply_text(None, (.3, .4), "Edit this", "#224466", 20)
        self.assertTrue(w.selection_strip.get_visible())
        self.assertTrue(w.edit_text_action.get_visible())
        w.selection_more.set_active(True)
        w.edit_text_action.clicked()
        self.assertTrue(board.editing_text)
        self.assertFalse(w.selection_strip.get_visible())
        self.assertIs(w.get_focus(), w.text_overlay.view)

    def test_line_endpoints_clipboard_and_history(self):
        from boardclipboard import SelectionSnapshot
        from selection import Transform, TransformPlan

        w, board = self.window, self.board
        w.select_tool("line")
        w.set_line_style("both")
        board._begin(None, 200, 220)
        board._end(None, 160, 20)
        line, = board.visible_items()
        geo = board._geometry()
        start, end = line.endpoints(geo)
        self.assertAlmostEqual(end[0], 360)
        self.assertAlmostEqual(end[1], 240)
        w.select_tool("pointer")
        board._selection.select((line,))
        board._begin(None, *end)
        board._end(None, -240, 20)
        flipped, = board.selected_objects
        self.assertEqual(flipped.endpoints(geo)[0], start)
        self.assertLess(flipped.vector[0], 0)
        self.assertEqual(line.dimensions(geo)[2], flipped.dimensions(geo)[2])
        transformed = TransformPlan(board, (flipped,)).apply(Transform(2, .5)).items[0][1]
        self.assertEqual(transformed.vector, (flipped.vector[0]*2, flipped.vector[1]*.5))
        self.assertEqual(flipped.line, transformed.line)
        w.change_selected_line("plain")
        w.undo()
        self.assertEqual(board.visible_items()[0].style, "both")
        w.redo()
        self.assertEqual(board.visible_items()[0].style, "plain")
        board._selection.select(board.visible_items())
        snapshot = SelectionSnapshot(board)
        snapshot.duplicate(board)
        self.assertEqual(len(board.visible_items()), 2)
        w.add_blank_page()
        snapshot.paste(board)
        pasted, = board.selected_objects
        self.assertIsNot(pasted.key, line.key)
        self.assertEqual(pasted.vector, flipped.vector)
        self.assertTrue(board.delete_selection())
        self.assertFalse(board.visible_items())
        w.undo()
        self.assertEqual(board.visible_items(), (pasted,))

    def test_line_tool_color_is_independent_and_remembered(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from preferences import Preferences

        w, board = self.window, self.board
        with (TemporaryDirectory() as folder, patch.dict("os.environ", XDG_CONFIG_HOME=folder),
              patch.object(w, "queue_preference_save"), patch.object(w.prefs, "path", Preferences().path)):
            w.set_line_color("#3478ca")
            w.select_tool("pen")
            pen = board._color, board._opacity
            w.line_button.set_active(True)
            w.line_color.clicked()
            self.assertEqual(w.line_color.get_label(), "Color")
            self.assertEqual(w.color_dialog.get_title(), "Color")
            w.color_dialog.chooser.set_rgba(Gdk.RGBA(.2, .4, .6, .6))
            w.color_dialog.response(Gtk.ResponseType.OK)
            w.prefs.save()
            self.assertEqual(Preferences().line_color, "#33669999")
            for index, style in enumerate(("plain", "end", "both")):
                w.set_line_style(style)
                board._begin(None, 200, 200 + index * 20)
                board._end(None, 160, 0)
                line = board.visible_items()[-1]
                self.assertEqual((line.style, line.rgb, line.opacity), (style, (.2, .4, .6), .6))
            w.select_tool("pen")
            self.assertEqual((board._color, board._opacity), pen)
            w.change_color(w.prefs.color_slot, Gdk.RGBA(1, 0, 0, .4))
            w.select_tool("line")
            self.assertEqual((board._color, board._opacity), ((.2, .4, .6), .6))
            w.prefs.save()
            self.assertEqual(Preferences().line_color, "#33669999")

    def test_stroke_color_selection_history_and_project(self):
        from tempfile import TemporaryDirectory
        from canvas import visible_page_items
        from lessonfiles import lesson_snapshot
        from lineitem import LineItem
        from projectfile import load_project, save_project

        w, board = self.window, self.board
        defaults = w.prefs.ink, w.prefs.line_color
        line = LineItem((.1, .4), (.4, .1), .004, (1, 0, 0), .8, "both")
        pen = Stroke((0, 0, 1), .002, [(.2, .3), (.4, .4)], opacity=.6)
        board.insert_items([self.shape, line], [pen])
        self.assertFalse(w.stroke_color.get_visible())
        for item in (line, pen):
            board._selection.select((item,))
            self.assertTrue(w.stroke_color.get_visible())
            w.stroke_color.clicked()
            w.color_dialog.response(Gtk.ResponseType.CANCEL)
            self.assertIs(board.selected_stroke(), item)
            w.stroke_color.clicked()
            w.color_dialog.response(Gtk.ResponseType.OK)
            self.assertIs(board.selected_stroke(), item)
            w.stroke_color.clicked()
            w.color_dialog.chooser.set_rgba(Gdk.RGBA(.4, .6, .8, .5))
            w.color_dialog.response(Gtk.ResponseType.OK)
            changed = board.selected_stroke()
            self.assertEqual(tuple(round(x*255) for x in changed.rgb), (102, 153, 204))
            self.assertAlmostEqual(changed.opacity, .5, places=3)
            w.undo()
            self.assertIs(board.selected_stroke(), item)
            w.redo()
            self.assertIs(board.selected_stroke(), changed)
        self.assertEqual((w.prefs.ink, w.prefs.line_color), defaults)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "arrows.lb"
            save_project(path, lesson_snapshot(w), 0)
            pages, _ = load_project(path)
            _, restored = visible_page_items(pages[0][2])
            self.assertEqual((restored.style, restored.vector, restored.line), ("both", line.vector, line.line))
            self.assertEqual(tuple(round(x*255) for x in restored.rgb), (102, 153, 204))
            self.assertAlmostEqual(restored.opacity, .5, places=3)

    def test_selected_pen_and_arrow_width(self):
        from lineitem import LineItem

        w, board = self.window, self.board
        pen = Stroke((0, 0, 1), .002, [(.2, .3), (.4, .4)], opacity=.6)
        arrow = LineItem((.3, .5), (.4, .1), .003, (1, 0, 0), .7, "both")
        board.insert_items([arrow], [pen])
        for original in (pen, arrow):
            board._selection.select((original,))
            menu = w.width_button
            self.assertTrue(menu.get_parent().get_visible())
            menu.set_active(True)
            spin, pattern = menu.get_popover().get_child().get_children()
            self.assertFalse(pattern.get_visible())
            spin.set_value(12)
            menu.set_active(False)
            updated, = board.selected_objects
            self.assertAlmostEqual(board.selected_width() * board._geometry()[2], 12)
            self.assertEqual(updated.opacity, original.opacity)
            if original is arrow:
                self.assertEqual(updated.endpoints(board._geometry()), arrow.endpoints(board._geometry()))
                self.assertEqual(updated.style, "both")
            else:
                self.assertEqual(board._visible_operations(), [updated])
                self.assertEqual(updated.points, pen.points)
            w.undo()
            self.assertIn(original, board.selected_objects)
            w.redo()
            self.assertIn(updated, board.selected_objects)

    def test_outline_menu_updates_shape_and_undo(self):
        self.board.insert_items([self.shape])
        menu = self.window.width_button
        menu.set_active(True)
        self.assertTrue(menu.get_image().get_visible())
        spin, pattern = menu.get_popover().get_child().get_children()
        self.assertEqual(pattern.get_active_id(), "solid")
        spin.set_value(7)
        pattern.set_active_id("dotted")
        dotted = self.board.selected_shape
        self.assertEqual(dotted.outline_style, "dotted")
        self.assertAlmostEqual(dotted.line * self.board._geometry()[2], 7)
        menu.set_active(False)
        self.window.undo()
        self.assertEqual(self.board.selected_shape.outline_style, "solid")
        self.window.redo()
        self.assertIs(self.board.selected_shape, dotted)

    def test_shape_color_picker_and_history(self):
        w, board = self.window, self.board
        board.insert_items([self.shape])
        for part in ("fill", "outline"):
            w.choose_shape_color(part)
            dialog = w.color_dialog
            self.assertTrue(dialog.chooser.get_use_alpha())
            dialog.chooser.set_rgba(Gdk.RGBA(.4, .6, .8, .5))
            dialog.response(Gtk.ResponseType.OK)
        styled = board.selected_shape
        self.assertAlmostEqual(styled.fill[3], .5, places=3)
        self.assertAlmostEqual(styled.opacity, .5, places=3)
        w.undo()
        self.assertAlmostEqual(board.selected_shape.opacity, .7)
        w.redo()
        self.assertIs(board.selected_shape, styled)

    def test_paste_positions_across_zoom_levels(self):
        from boardclipboard import SelectionSnapshot

        board = self.board
        board.insert_items([self.image])
        copied = SelectionSnapshot(board)
        self.window.add_blank_page()
        board.set_zoom(3)
        ox, oy, pw, ph = geo = board._geometry()
        vw, vh = board._size()
        for point in ((vw * .7, vh * .4), None, (ox, oy)):
            copied.paste(board, point)
            x, y, width, height = board.selected_image.rect(geo)
            if point == (ox, oy):
                self.assertAlmostEqual(x, ox)
                self.assertAlmostEqual(y, oy)
            else:
                cx, cy = point or ((max(0, ox) + min(vw, ox + pw)) / 2,
                                   (max(0, oy) + min(vh, oy + ph)) / 2)
                self.assertAlmostEqual(x + width / 2, cx)
                self.assertAlmostEqual(y + height / 2, cy)
        copied.paste(board, in_place=True)
        for actual, expected in zip(board.selected_image.pos, self.image.pos):
            self.assertAlmostEqual(actual, expected)

    def test_mixed_clipboard_paste_on_other_page_and_undo(self):
        w, board = self.window, self.board
        text = TextItem("Lesson", "#112233", 14, (.2, .3), 600, spans=(Span(0, 3, bold=True),))
        mark = Stroke((0, 0, 1), .02, [(.15, .2), (.3, .4)])
        board.insert_items([text, self.image, self.shape], [mark])
        self.assertTrue(w.insertion.copy_selection())
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.assertIsNotNone(clipboard.wait_for_image())
        w.add_blank_page()
        w.insertion.paste()
        while GLib.MainContext.default().iteration(False):
            pass
        pasted = board.visible_items()
        self.assertEqual(len(board.selected_objects), 4)
        self.assertEqual(pasted[0].spans, text.spans)
        self.assertIs(pasted[1].surface, self.image.surface)
        self.assertEqual(pasted[2].rgb, self.shape.rgb)
        self.assertTrue(all(a.key is not b.key for a, b in zip(pasted, (text, self.image, self.shape))))
        self.assertIsNot(board._visible_operations()[0], mark)
        w.undo()
        self.assertFalse(board.visible_items())
        self.assertFalse(board._visible_operations())
        w.redo()
        self.assertEqual(board.visible_items(), pasted)
        clipboard.set_text("From another app", -1)
        w.insertion.paste()
        while GLib.MainContext.default().iteration(False):
            pass
        self.assertEqual(board.visible_items()[-1].text, "From another app")
