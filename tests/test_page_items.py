"""Placed images share page history and scale proportionally with their selection."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import RemovedStrokes, visible_page_items
from imagecrop import ImageCrop
from pageitems import ImageItem, ItemChange
from selection import GroupChange
from textlayer import TextItem, handle_at


class PageItemsTests(unittest.TestCase):
    def setUp(self):
        self.image = ImageItem(cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 100), (.2, .3), .4)
        self.text = TextItem("Caption", "#112233", 20, (.4, .6), 600)
        self.items = [ItemChange(None, self.image), ItemChange(None, self.text)]

    def test_geometry_tracks_page_at_every_zoom(self):
        for geometry in [(0, 0, 600, 400), (-120, 75, 1800, 1200)]:
            x, y, width, height = self.image.rect(geometry)
            self.assertEqual(width, 2 * height)
            self.assertTrue(self.image.contains(x + width / 2, y + height / 2, geometry))
            self.assertFalse(self.image.contains(x - 1, y + height / 2, geometry))
            self.assertIsNone(handle_at((x, y, width, height), x, y + height / 2, sides=False))

    def test_mixed_transform_delete_and_undo_preserve_order(self):
        image = replace(self.image, width=.3)
        text = replace(self.text, size=15)
        change = GroupChange((), ((self.image, image), (self.text, text)))
        history = self.items + [change, RemovedStrokes(frozenset((image,)))]
        self.assertEqual(visible_page_items(history), (text,))
        self.assertEqual(visible_page_items(history[:-1]), (image, text))
        self.assertEqual(visible_page_items(history[:-2]), (self.image, self.text))

    def test_reopen_crop_after_resizing_restores_original_pixels(self):
        geo = (0, 0, 500, 400)
        crop = ImageCrop(self.image)
        x, y, w, h = self.image.rect(geo)
        self.assertTrue(crop.begin(geo, x, y + 3*h / 4))
        crop.move(geo, 50, 0)
        trimmed = crop.draft
        self.assertEqual(trimmed.source_box, (50, 0, 200, 100))
        for actual, expected in zip(trimmed.rect(geo), (x + 50, y, w - 50, h)):
            self.assertAlmostEqual(actual, expected)
        resized = replace(trimmed, width=trimmed.width / 2)
        crop = ImageCrop(resized)
        x, y, w, h = resized.rect(geo)
        self.assertTrue(crop.begin(geo, x, y + 3*h / 4))
        crop.move(geo, -200, 0)
        restored = crop.draft
        self.assertIs(restored.surface, self.image.surface)
        self.assertEqual(restored.source_box, self.image.source_box)
        for actual, expected in zip(restored.rect(geo), (x - 25, y, 100, 50)):
            self.assertAlmostEqual(actual, expected)

    def test_reposition_preserves_frame_and_limits_crop_to_source(self):
        geo = (0, 0, 500, 400)
        item = replace(self.image, crop=(50, 20, 150, 80))
        crop = ImageCrop(item)
        x, y, w, h = item.rect(geo)
        self.assertTrue(crop.begin(geo, x + w / 2, y + h / 2))
        crop.move(geo, 999, -999)
        self.assertEqual(crop.draft.source_box, (0, 40, 100, 100))
        self.assertEqual(crop.draft.rect(geo), item.rect(geo))

    def test_crop_renders_only_pixels_inside_source_box(self):
        source = cairo.Context(self.image.surface)
        source.set_source_rgb(1, 0, 0)
        source.paint()
        source.rectangle(50, 20, 100, 60)
        source.set_source_rgb(0, 0, 1)
        source.fill()
        target = cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 400)
        item = replace(self.image, width=.2, crop=(50, 20, 150, 80))
        item.paint(cairo.Context(target), (0, 0, 500, 400))
        def pixel(x, y):
            offset = target.get_stride() * y + 4 * x
            return int.from_bytes(target.get_data()[offset:offset + 4], sys.byteorder)
        self.assertEqual(pixel(100, 120), 0xff0000ff)
        self.assertEqual(pixel(199, 179), 0xff0000ff)
        self.assertEqual(pixel(99, 120), 0)
        self.assertEqual(pixel(100, 180), 0)
