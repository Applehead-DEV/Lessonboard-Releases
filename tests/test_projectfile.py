"""Editable projects carry current content, independent of paths or undo history."""
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import RemovedStrokes, Stroke, visible_ink, visible_page_items
from codeitem import CodeItem
from documents import BlankDocument, ImageDocument, PdfDocument
from lineitem import LineItem
from pageitems import CalculatorItem, ImageItem, ItemChange, PageAddition, WebItem
from projectfile import load_project, save_project
from shapes import ShapeItem
from textlayer import Span, TextItem


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "class.lessonboard"
        self.blank = BlankDocument(8, 11, (.1, .4, .6, .8), "graph")

    def test_assets_survive_move_and_repeated_save(self):
        src = self.folder / "source.pdf"
        image = self.folder / "photo.png"
        surface = cairo.PDFSurface(str(src), 240, 160)
        cr = cairo.Context(surface)
        for label in ("One", "Two"):
            cr.move_to(30, 60)
            cr.show_text(label)
            cr.show_page()
        surface.finish()
        pdf = PdfDocument(src)
        cairo.ImageSurface(cairo.FORMAT_ARGB32, 30, 10).write_to_png(str(image))
        pages = [(pdf, 1, (), {}), (ImageDocument(image), 0, (), {}), (pdf, 0, (), {})]
        save_project(self.path, pages, 2)
        with ZipFile(self.path) as archive:
            self.assertEqual(len(archive.namelist()), 3)
            self.assertNotIn(str(self.folder), archive.read("lesson.json").decode())
        src.unlink()
        image.unlink()
        moved = self.path.rename(self.folder / "renamed.lessonboard")
        snapshots, index = load_project(moved)
        moved.unlink()
        save_project(self.path, snapshots, index)
        snapshots, index = load_project(self.path)
        self.assertEqual(index, 2)
        self.assertIs(snapshots[0][0], snapshots[2][0])
        self.assertEqual(snapshots[0][0]._pdf.get_page(snapshots[0][1]).get_text(), "Two")
        self.assertEqual(snapshots[1][0].name, image.name)
        self.assertEqual(snapshots[1][0].render(0).get_width(), 30)

    def test_ink_objects_and_editable_text_roundtrip(self):
        pen = Stroke((0., .5, .6), .025, [(.1, .1), (.5, .7)], opacity=.6, tip=(.6, .8))
        cut = replace(pen, eraser=True, points=[(.13, .18)])
        clipped = replace(pen, cuts=(cut,), clip=(0, 0, .5, 1), brush_aspect=1.25,
                          fragment_clips=(((0, 0, .3, 1), (.4, 0, .5, .7)),))
        text = TextItem("πr²", "#123456", 32, (.1, .1), 900, align="center",
                        spans=(Span(1, 3, bold=True, size=26, color="#fefefe99"),))
        code = CodeItem("function f() {}", (.2, .3), 960, language="js", theme="dark",
                        line_numbers=False, max_height=40, height_is_fixed=True)
        shape = ShapeItem("square", (.4, .4), .3, .25, (1, .1, .2), .01, .7, angle=.5,
                          fill=(1, .3, .2, .4), flip_y=True, outline_style="dotted")
        line = LineItem((.3, .4), (-.1, .5), .02, (.1, 0, .1), .5, "both")
        old = replace(text, text="secret old text")
        gone = replace(text, text="Deleted", key=object())
        ops = (PageAddition((old, code, shape, line, gone), (pen, clipped)), ItemChange(old, text),
               RemovedStrokes(frozenset((gone, pen))), cut)
        save_project(self.path, [(self.blank, 0, ops, {code.key: 40})], 0)
        with ZipFile(self.path) as archive:
            self.assertNotIn(b"secret", archive.read("lesson.json"))
        [(doc, _, ops, positions)], _ = load_project(self.path)
        self.assertEqual((doc.width, doc.height, doc.rgba, doc.pattern), (8, 11, self.blank.rgba, "graph"))
        items = visible_page_items(ops)
        self.assertEqual(len(items), 4)
        for actual, expected in zip(items, (text, code, shape, line)):
            self.assertIs(type(actual), type(expected))
            self.assertIsNot(actual.key, expected.key)
            self.assertEqual(vars(actual), vars(replace(expected, key=actual.key)))
        self.assertEqual(positions, {items[1].key: 40})
        moved, eraser = visible_ink(ops)
        self.assertEqual(vars(replace(moved, cuts=())), vars(replace(clipped, cuts=())))
        self.assertEqual(vars(moved.cuts[0]), vars(cut))
        self.assertEqual(vars(eraser), vars(cut))

    def test_crop_and_browser_pixels_are_portable_but_sessions_are_independent(self):
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 200, 140)
        cr = cairo.Context(surface)
        cr.set_source_rgb(.2, .5, .7)
        cr.paint()
        kinds = (ImageItem, WebItem, CalculatorItem)
        items = tuple(cls(surface, (.1, .2), .4, crop=(12, 0, 180, 124), stretch_y=1.1) for cls in kinds)
        save_project(self.path, [(self.blank, 0, (PageAddition(items, ()),), {})], 0)
        with ZipFile(self.path) as archive:
            self.assertEqual(len(archive.namelist()), 2)
        [(doc, _, ops, _)], _ = load_project(self.path)
        restored = visible_page_items(ops)
        self.assertEqual([type(i) for i in restored], list(kinds))
        self.assertEqual(len({i.surface for i in restored}), 3)
        for item in restored:
            self.assertEqual(item.surface.get_width(), 200)
            self.assertEqual(item.crop, (12, 0, 180, 124))
            self.assertEqual(item.stretch_y, 1.1)
            self.assertEqual(bytes(item.surface.get_data()), bytes(surface.get_data()))

    def test_corrupt_or_untrusted_project(self):
        for edits in ({"version": 99}, {"index": -1},
                      {"pages": [{"background": {"kind": "pdf", "name": "bad", "asset": "../source"}}]},
                      {"pages": [{"background": {"kind": "blank", "pattern": "plain", "width": 1,
                                                 "height": 0, "rgba": [1, 1, 1, 1]}}]}):
            with self.subTest(edits=edits):
                with ZipFile(self.path, "w") as archive:
                    archive.writestr("lesson.json", json.dumps({"version": 1, "pages": [{}], "index": 0, **edits}))
                with self.assertRaises(ValueError):
                    load_project(self.path)

    def test_corrupt_asset_and_out_of_bounds_crop(self):
        pixels = cairo.ImageSurface(cairo.FORMAT_RGB24, 20, 20)
        item = ImageItem(pixels, (.3, .6), .4)
        save_project(self.path, [(self.blank, 0, (PageAddition((item,), ()),), {})], 0)
        with ZipFile(self.path) as archive:
            manifest = json.loads(archive.read("lesson.json"))
            name = next(n for n in archive.namelist() if n.startswith("assets/"))
            data = archive.read(name)
        for content, crop in ((data + b"bad", None), (data, [1, 2, 21, 18])):
            manifest["pages"][0]["items"][0]["crop"] = crop
            with ZipFile(self.path, "w") as archive:
                archive.writestr("lesson.json", json.dumps(manifest))
                archive.writestr(name, content)
            with self.assertRaises(ValueError):
                load_project(self.path)

    def test_failed_save_preserves_existing_project(self):
        save_project(self.path, [(self.blank, 0, (), {})], 0)
        before = self.path.read_bytes()
        bad = Stroke((0, 0, 0), float("nan"), [(.1, .3)])
        with self.assertRaises(ValueError):
            save_project(self.path, [(self.blank, 0, (bad,), {})], 0)
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual(list(self.folder.iterdir()), [self.path])
