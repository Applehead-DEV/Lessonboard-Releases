"""Static pages and thumbnails keep the visual depth of mixed ink and objects."""
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Stroke
from documents import BlankDocument, PdfDocument
from pageitems import ItemChange, PageAddition, ShapeItem
from pdfexport import write_pdf
from thumbnails import ThumbnailCache, render_layers


def rgb(surface, x, y):
    offset = int(y * surface.get_height()) * surface.get_stride() + int(x * surface.get_width()) * 4
    return int.from_bytes(surface.get_data()[offset:offset + 4], sys.byteorder) & 0xffffff


class MixedLayerTests(unittest.TestCase):
    def setUp(self):
        self.paper = BlankDocument(16, 9, (1, 1, 1))
        self.shape = ShapeItem("square", (.5, .5), .4, .3, (0, 0, 0), .01, 1, fill=(1, 0, 0, 1))
        self.low = Stroke((0, 0, 1), .04, [(.1, .4), (.9, .4)])
        self.high = Stroke((0, 1, 0), .04, [(.1, .6), (.9, .6)])
        self.eraser = Stroke((0, 0, 0), .05, [(.5, .2), (.5, .8)], eraser=True)

    def thumbnail(self, operations):
        page = Mock(code_positions={})
        sidebar = Mock(opened=True)
        sidebar.visible_pages.return_value = (page,)
        cache = ThumbnailCache(SimpleNamespace(page_sidebar=sidebar, files=SimpleNamespace(pdf=None)))

        def submit(target, function, *args):
            cache.job_page = target
            result = Future()
            result.set_result(function(*args))
            cache._finish(target, result)

        with patch.object(cache, "_submit", side_effect=submit) as jobs:
            submit(page, render_layers, self.paper, 0, None, operations)
            self.assertGreater(jobs.call_count, 0)
        sidebar.thumbnail_ready.assert_called_once_with(page, cache.cache[page])
        return cache.cache[page]

    def test_ink_above_and_below_shape_with_erasure(self):
        chronological = (self.low, ItemChange(None, self.shape), self.high, self.eraser)
        saved = (PageAddition((self.shape,), (self.low, self.high, self.eraser), (1, 0, 2)),)
        with TemporaryDirectory() as folder, patch("thumbnails.INK_BATCH", 1):
            path = Path(folder) / "layers.pdf"
            write_pdf(path, [(self.paper, 0, ops) for ops in (chronological, saved)])
            doc = PdfDocument(path)
            for i, ops in enumerate((chronological, saved)):
                for surface in (doc.render(i, 960), self.thumbnail(ops)):
                    self.assertEqual(rgb(surface, .2, .4), 0x0000ff)
                    self.assertEqual(rgb(surface, .4, .4), 0xff0000)
                    self.assertEqual(rgb(surface, .4, .6), 0x00ff00)
                    self.assertEqual(rgb(surface, .5, .6), 0xff0000)

    def test_eraser_does_not_affect_later_ink_moved_below_it(self):
        later = replace(self.high, points=self.low.points)
        operation = PageAddition((self.shape,), (self.low, self.eraser, later), (0, 3, 1))
        with TemporaryDirectory() as folder, patch("thumbnails.INK_BATCH", 1):
            path = Path(folder) / "layers.pdf"
            write_pdf(path, [(self.paper, 0, (operation,))])
            for surface in (PdfDocument(path).render(0, 960), self.thumbnail((operation,))):
                self.assertEqual(rgb(surface, .4, .4), 0x0000ff)
                self.assertEqual(rgb(surface, .5, .4), 0x00ff00)
