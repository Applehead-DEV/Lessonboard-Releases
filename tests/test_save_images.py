"""Cached project saves retain the same contents as an uncached save."""
from dataclasses import replace
import gc
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref
from zipfile import ZipFile

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import visible_page_items
from documents import BlankDocument
from lessonfiles import lesson_snapshot
from pageitems import CalculatorItem, ImageItem, PageAddition, WebItem
from projectfile import ProjectImageCache, load_project, save_project


def block(kind, color):
    image = cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50)
    cr = cairo.Context(image)
    cr.set_source_rgb(*color)
    cr.paint()
    return kind(image, (.1, .05), .25, crop=(10, 10, 70, 48))


class SaveImageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "cached.lb"
        self.cache = ProjectImageCache()
        page = SimpleNamespace(document=BlankDocument(16, 9, (1, 1, 1)), number=0,
                               strokes=[], code_positions={})
        self.window = SimpleNamespace(pages=[page], index=0, board=SimpleNamespace(editing_text=False),
                                      code_editor=SimpleNamespace(active=False), text_overlay=None)

    def snapshot(self, *items):
        self.window.pages[0].strokes = [PageAddition(items, ())]
        return lesson_snapshot(self.window, images=self.cache)

    def save(self, *items):
        save_project(self.path, self.snapshot(*items), 0, images=self.cache)

    def check_against_uncached(self):
        other = self.path.with_name("reference.lb")
        save_project(other, lesson_snapshot(self.window), 0)
        with ZipFile(self.path) as a, ZipFile(other) as b:
            self.assertEqual(a.namelist(), b.namelist())
            for name in a.namelist():
                self.assertEqual(a.read(name), b.read(name))

    def test_warm_saves_reuse_pngs_without_live_web_state(self):
        photo = block(ImageItem, (1, 0, 0))
        graph = block(CalculatorItem, (0, 0, 1))
        self.save(photo, graph)
        with patch.object(WebItem, "still", side_effect=AssertionError("copied pixels again")), \
                patch("projectfile.sha256", side_effect=AssertionError("hashed cached PNG again")), \
                patch.object(self.cache, "remember", side_effect=AssertionError("encoded again")):
            self.save(photo, graph)
        self.check_against_uncached()
        for saved in self.cache.entries.values():
            self.assertIs(type(saved), ImageItem)
            self.assertTrue(saved.surface.png.startswith(b"\x89PNG"))
        self.save(replace(photo, crop=None), replace(graph, pos=(.55, .4)))
        self.check_against_uncached()

    def test_frame_changed_while_save_in_progress(self):
        browser = block(WebItem, (1, 0, 0))
        frozen = self.snapshot(browser)
        # GTK writes a new frame before the worker encodes the old one.
        cr = cairo.Context(browser.surface)
        cr.set_source_rgb(0, 0, 1)
        cr.paint()
        browser.key.frame_revision += 1
        save_project(self.path, frozen, 0, images=self.cache)
        old, = visible_page_items(load_project(self.path)[0][0][2])
        self.assertNotEqual(bytes(old.surface.get_data()), bytes(browser.surface.get_data()))
        self.save(browser)
        self.check_against_uncached()
        updated, = visible_page_items(load_project(self.path)[0][0][2])
        self.assertEqual(bytes(updated.surface.get_data()), bytes(browser.surface.get_data()))

    def test_byte_cap_eviction_and_deleted_objects(self):
        a = block(ImageItem, (1, 0, 0))
        b = block(WebItem, (0, 1, 0))
        self.save(a, b)
        limit = max(len(v.surface.png) for v in self.cache.entries.values())
        self.cache = ProjectImageCache(limit)
        self.save(a, b)
        self.assertLessEqual(self.cache.size, self.cache.limit)
        self.assertEqual(len(self.cache.entries), 1)
        self.check_against_uncached()
        ref = weakref.ref(b)
        self.window.pages[0].strokes = []
        del b
        gc.collect()
        self.assertIsNone(ref())
        self.cache.begin()
        self.assertEqual(self.cache.size, 0)
        self.cache = ProjectImageCache(1)
        self.save(a)
        self.assertEqual(self.cache.size, 0)
        self.check_against_uncached()
