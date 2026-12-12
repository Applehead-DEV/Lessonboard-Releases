"""Mixed ink and object layers survive project saves and recovery snapshots."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import LayerChange, Stroke, layer_order, visible_layers
from documents import BlankDocument
from lessonfiles import lesson_snapshot
from pageitems import ImageItem, PageAddition, WebItem
from projectfile import ProjectImageCache, load_project, save_project
from shapes import ShapeItem


class ProjectOrderTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "layers.lb"
        self.doc = BlankDocument(16, 9, (1, 1, 1))
        self.shape = ShapeItem("square", (.3, .3), .4, .4, (1, 0, 0), .01, 1)
        self.ink = (Stroke((0, 1, 0), .02, [(.1, .2), (.5, .2)]),
                    Stroke((0, 0, 0), .03, [(.2, .1), (.2, .3)], eraser=True),
                    Stroke((0, 0, 1), .02, [(.1, .3), (.5, .3)]))

    def manifest(self):
        with ZipFile(self.path) as archive:
            return json.loads(archive.read("lesson.json"))

    def test_legacy_default_and_interleaved_order(self):
        for order in ((), (1, 0, 3)):
            with self.subTest(order=order):
                operation = PageAddition((self.shape,), self.ink, order)
                save_project(self.path, [(self.doc, 0, (operation,), {})], 0)
                page = self.manifest()["pages"][0]
                if order:
                    self.assertEqual(page["order"], list(order))
                else:
                    self.assertNotIn("order", page)
                snapshots, _ = load_project(self.path)
                ops = snapshots[0][2]
                self.assertEqual(ops[0].order, order)
                self.assertTrue(ops[0].ink[1].eraser)
                self.assertEqual(layer_order(ops, ops[0].items, ops[0].ink), order)

    def test_web_snapshot_and_repeated_autosave(self):
        web = WebItem(cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50), (.1, .1), .4)
        order = (4, 0, 2, 1)
        operation = PageAddition((web, self.shape), self.ink)
        change = LayerChange((self.ink[2], web, self.ink[0], self.shape))
        page = SimpleNamespace(document=self.doc, number=0, strokes=[operation, change], code_positions={})
        window = SimpleNamespace(pages=[page], index=0, board=SimpleNamespace(editing_text=False),
                                 code_editor=SimpleNamespace(active=False), text_overlay=None)
        cache = ProjectImageCache()
        for images in (None, cache, cache):
            pages = lesson_snapshot(window, images=images)
            self.assertEqual(pages[0][2][0].order, order)
            save_project(self.path, pages, 0, images=images)
            saved = load_project(self.path)[0][0][2][0]
            self.assertIs(type(saved.items[0]), ImageItem)
            self.assertEqual(saved.order, order)
            self.assertEqual(visible_layers([saved]), (saved.ink[2], saved.items[0], saved.ink[0], saved.items[1]))

    def test_order_must_permute_all_visible_layers_exactly_once(self):
        operation = PageAddition((self.shape,), self.ink)
        save_project(self.path, [(self.doc, 0, (operation,), {})], 0)
        manifest = self.manifest()
        for bad in (None, [], [0, 1], [0, 1, 1], [0, 1, 2], [0, 1, 3, 2],
                    [0, 1, 4], [-1, 1, 3], [False, 1, 3], [0, 1.0, 3], "013"):
            with self.subTest(order=bad):
                manifest["pages"][0]["order"] = bad
                with ZipFile(self.path, "w") as archive:
                    archive.writestr("lesson.json", json.dumps(manifest))
                with self.assertRaises(ValueError):
                    load_project(self.path)
