"""Compare optimized screen ink against an unconditional replay of the page."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, Stroke, visible_ink
from inkfragments import BrushErase
from pageitems import PageAddition, TableItem


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class InkCacheTests(unittest.TestCase):
    def setUp(self):
        self.board = BoardCanvas(lambda: None)
        self.addCleanup(self.board.destroy)
        self.board._size = lambda: (480, 320)
        self.strokes = []
        self.board.set_page(cairo.ImageSurface(cairo.FORMAT_RGB24, 16, 9), self.strokes)
        self.crossing = Stroke((.2, .3, .8), .036, [(.2, .31), (.43, .62), (.53, .4), (.8, .75)], .57)
        self.far = Stroke((0, .2, .7), .01, [(.04, .02), (.1, .2)])
        self.eraser = Stroke((0, 0, 0), .02, [(.45, .27), (.45, .72)], eraser=True)

    def test_refined_pen_release_repairs_only_the_live_stroke(self):
        from math import sin
        board = self.board
        for zoom in (.6, 1., 1.5):
            board.set_zoom(zoom)
            stroke = Stroke((.2, .35, .48), .012,
                            [(.42+i*.003, .47+.02*sin(i*.22)) for i in range(48)],
                            opacity=.5, sample_scale=1/480)
            live = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 320)
            board._active = stroke
            board._draw(board, cairo.Context(live))
            areas = []
            with patch.object(board, "_sample"), patch.object(board, "queue_draw_area", side_effect=lambda *a: areas.append(a)):
                board._end(None, 0, 0)
            self.assertEqual(len(areas), 1)
            self.assertLess(areas[0][2]*areas[0][3], 480*320/4)
            cr = cairo.Context(live)
            cr.rectangle(*areas[0])
            cr.clip()
            board._draw(board, cr)
            expected = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 320)
            board._draw(board, cairo.Context(expected))
            self.assertTrue(bytes(live.get_data()) == bytes(expected.get_data()), zoom)

    def test_stationary_web_frames_follow_revision_view_and_page(self):
        from pageitems import WebItem, CalculatorItem
        board = self.board
        source = cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50)
        brush = cairo.Context(source)
        brush.set_source_rgb(1, 0, 0)
        brush.paint()
        item = WebItem(source, (.1, .1), .25)
        calc = CalculatorItem(source, (.5, .4), .25)
        self.strokes.append(PageAddition((item, calc), ()))
        geometry = board._geometry()

        def render(screen=True):
            scale = board.get_scale_factor()
            image = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480*scale, 320*scale)
            image.set_device_scale(scale, scale)
            board.paint_content(cairo.Context(image), board.visible_items(), screen=screen)
            return bytes(image.get_data())

        red = render()
        self.assertEqual(red, render(False))  # Direct media composition bypasses the cache.
        self.assertEqual(set(board._web_stills), {item, calc})
        cached = board._web_stills[item][1]
        self.assertEqual(render(), red)
        self.assertIs(board._web_stills[item][1], cached)
        brush.set_source_rgb(0, 1, 0)
        brush.paint()
        for obj in (item, calc):
            obj.key.frame_revision += 1
        green = render()
        self.assertNotEqual(green, red)
        self.assertEqual(green, render(False))
        self.assertIsNot(board._web_stills[item][1], cached)
        board.set_zoom(1.15)
        render()
        self.assertNotEqual(geometry, board._web_stills[item][0][0])
        board.set_page(board._page, [])
        self.assertFalse(board._web_stills)

    def test_web_still_cache_bounds_and_small_ink_damage(self):
        from pageitems import WebItem
        board = self.board
        source = cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50)
        item = WebItem(source, (0, 0), 1)
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 2048, 1280))
        geometry = (0, 0, 2048, 1280)
        with patch.object(board, "get_scale_factor", return_value=1):
            cr.save()
            cr.rectangle(0, 0, 20, 10)
            cr.clip()
            self.assertFalse(board._paint_web_still(cr, geometry, item))
            self.assertFalse(board._web_stills)
            cr.restore()
            self.assertTrue(board._paint_web_still(cr, geometry, item))
            other = WebItem(source, (0, 0), 1)
            self.assertFalse(board._paint_web_still(cr, geometry, other))
            self.assertEqual(set(board._web_stills), {item})

    def test_translation_damage_covers_handles_reversal_and_off_page_motion(self):
        from dataclasses import replace
        from pageitems import WebItem
        from selection import Gesture
        from shapes import ShapeItem
        board = self.board
        board.set_pointer_tool(True)
        selection = board._selection
        scale = board.get_scale_factor()
        source = cairo.ImageSurface(cairo.FORMAT_RGB24, 160, 100)
        image = WebItem(source, (.3, .4), .25)
        triangle = ShapeItem("right", (.42, .5), .14, .17, (.2, .6, .5), .075, .8, angle=.55)

        table = TableItem((.3, .35), .26, .16, (("a", "b"), ("c", "d")), border_width=8,
                          horizontal=(8, 8), vertical=(8, 8))
        cropped = replace(table, crop=(.35, .15, 1.55, 1.9))
        zoomed = replace(table, pos=(.49, .49), width=.02, height=.02)

        def render(target=None, areas=()):
            if target is None:
                target = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480*scale, 320*scale)
                target.set_device_scale(scale, scale)
            cr = cairo.Context(target)
            if areas:
                for rect in areas:
                    cr.rectangle(*rect)
                cr.clip()
            board._draw(board, cr)
            return target

        for item, grip in ((image, False), (image, True), (triangle, False),
                           (table, False), (table, True), (cropped, True), (zoomed, False)):
            with self.subTest(kind=type(item).__name__, grip=grip, zoomed=item is zoomed):
                board.set_page(board._page, [PageAddition((item,), ()), self.crossing])
                if item is zoomed:
                    board.set_zoom(10)
                selection.select((item,))
                selection.drag = Gesture((190, 145), "move", None if grip else item, False)
                actual = render()
                for moves in (((23.5, 16.5),), ((35, 12), (-48, -36)), ((-300, 0),), ((0, 0),)):
                    areas = []
                    with patch.object(board, "queue_draw") as full, patch.object(
                            board, "queue_draw_area", lambda *r: areas.append(r)):
                        for dx, dy in moves:
                            selection.move(dx, dy)
                    full.assert_not_called()
                    self.assertTrue(areas)
                    self.assertTrue(all(w*h < 480*320 for _, _, w, h in areas))
                    render(actual, areas)
                    self.assertTrue(actual.get_data() == render().get_data(), moves)
                if item is image:
                    self.assertIsNotNone(selection.drag.web_preview)
                selection.cancel()

    def assert_exact(self):
        board = self.board
        board._ensure_cache()
        actual = board._cache
        expected = cairo.ImageSurface(cairo.FORMAT_ARGB32, actual.get_width(), actual.get_height())
        expected.set_device_scale(*actual.get_device_scale())
        cr = cairo.Context(expected)
        for stroke in visible_ink(self.strokes):
            BoardCanvas._paint_ink(cr, board._geometry(), stroke)
        self.assertTrue(bytes(actual.get_data()) == bytes(expected.get_data()))

    def test_zoom_skips_hidden_strokes_and_keeps_brush_extent_and_tip(self):
        board = self.board
        board.set_zoom(5)
        x, y, w, h = board._geometry()
        # A center just outside the screen can still paint inside it.
        edge = Stroke((1, 0, 0), .005, [(.5, (-9 - y) / h)], brush_aspect=3)
        tip = Stroke((0, 1, 0), .003, [(.05, .5), (.09, .52)], tip=(.55, .51))
        self.strokes.extend([self.far, edge, tip, self.crossing])
        with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
            self.assert_exact()
            self.assertEqual([call.args[2] for call in paint.call_args_list], [edge, tip, self.crossing])
        self.strokes.remove(self.far)
        board.refresh_ink(self.far)
        self.assert_exact()

    def test_single_stroke_undo_redo_replays_only_neighbors(self):
        board = self.board
        pen = Stroke((.9, 0, .7), .023, [(.42, .5), (.49, .51)], opacity=.48)
        self.strokes.extend([self.far, self.crossing, self.eraser, pen])
        for density in (1, 1.375, 2):
            with self.subTest(density=density), patch.object(board, "_view_spec", return_value=(480, 320, density)):
                self.assert_exact()
                original = board._cache
                with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
                    board.refresh_ink(self.strokes.pop())
                    self.assertIs(board._cache, original)
                    self.assert_exact()
                    self.assertEqual([call.args[2] for call in paint.call_args_list],
                                     [self.crossing, self.eraser])
                self.strokes.append(pen)
                board.refresh_ink(pen)
                self.assertIs(board._cache, original)
                self.assert_exact()

    def test_group_drag_reuses_ink_and_matches_full_replay(self):
        board = self.board
        selection = board._selection
        group = "a" * 32
        table = TableItem((.3, .3), .2, .18, (("A", "B"),), group_id=group)
        below = Stroke((.2, .5, .6), .02, [(.27, .37), (.42, .55)], .5, group_id=group, end_arrow=True)
        above = Stroke((.9, .1, .7), .03, [(.36, .52), (.44, .58)], .7, group_id=group)
        self.strokes.extend([self.far, PageAddition((table,), (below, above), (1, 0, 2)), self.crossing])
        selection.select([table])
        x, y, w, h = table.rect(board._geometry())

        def pixels():
            board._ensure_cache()
            return [bytes(layer.get_data()) for layer in (board._cache, board._under[table.key])]

        def compare():
            actual = pixels()
            board._cache = None
            self.assertTrue(actual == pixels())

        with patch.object(board, "_view_spec", return_value=(480, 320, 1.375)):
            for cancel in (True, False):
                board._ensure_cache()
                original = board._cache
                selection.begin(x+w/2, y+h/2, shift=False)
                self.assertEqual(selection.drag.action, "group")
                selection.move(20, 12)
                selection.move(30, 13)  # Two events within a single frame.
                with patch.object(board, "_paint_ink", wraps=board._paint_ink) as paint:
                    board._ensure_cache()
                    self.assertIs(board._cache, original)
                    self.assertNotIn(self.far, [call.args[2] for call in paint.call_args_list])
                compare()
                for dx in (-25, 0, 18):
                    selection.move(dx, 0)
                    compare()
                if cancel:
                    selection.cancel()
                else:
                    selection.end(500, 30)  # Release beyond the page between frames.
                compare()

    def test_mixed_drag_background_stops_before_first_moving_ink(self):
        from selection import Gesture
        board = self.board
        board.set_pointer_tool(True)
        base = TableItem((.1, .36), .55, .13, (("Static", "row"),))
        mid = TableItem((.2, .37), .4, .14, (("Above ink",),))
        moving = TableItem((.4, .32), .22, .12, (("Moving",),))
        top = Stroke((.7, .2, .5), .04, [(.22, .53), (.6, .42)], .72)
        selection = board._selection

        def draw():
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 480, 320)
            board._draw(board, cairo.Context(surface))
            return bytes(surface.get_data())

        for order, first in (((3, 0, 1, 2, 4), 0), ((0, 3, 1, 2, 4), 1),
                             ((0, 1, 2, 3, 4), 2)):
            for erased in (False, True):
                changes = [PageAddition((base, mid, moving), (self.crossing, top), order)]
                if erased:
                    changes.append(self.eraser)
                board.set_page(board._page, changes)
                selection.select((moving, self.crossing, top))
                selection.drag = drag = Gesture((200, 140), "group", None, False)
                selection._start_drag(drag)
                selection.move(9, 2)
                draw()
                drag.background.pending.result(timeout=5)
                for dx in (18, -47, 0, 36):
                    selection.move(dx, 0)
                    actual = draw()
                    self.assertEqual(drag.background.first, first)
                    self.assertIsNotNone(drag.background.stamp)
                    with patch.object(board, "_group_background", return_value=None):
                        self.assertTrue(actual == draw(), (order, erased, dx))
                selection.cancel()
                self.assertIsNone(drag.background)

    def test_unsupported_history_and_resized_view_rebuild_cache(self):
        board = self.board
        self.strokes.extend([self.crossing, BrushErase(self.eraser, ())])
        self.assert_exact()
        board.refresh_ink(self.strokes.pop())
        self.assertIsNone(board._cache)
        self.assert_exact()
        board._size = lambda: (510, 328)
        board.refresh_ink(self.strokes.pop())
        self.assertIsNone(board._cache)
        self.assert_exact()
        board.set_zoom(2)
        self.strokes.append(self.crossing)
        board.refresh_ink(self.crossing)
        self.assertIsNone(board._cache)
        self.assert_exact()
