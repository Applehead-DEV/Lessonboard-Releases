"""Parked objects belong to editable lessons and recovery, never the student PDF."""
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import Park, RestorePark, Stroke, parked_groups, visible_layers
from codeitem import CodeItem
from documents import BlankDocument, PdfDocument
from lessonfiles import lesson_snapshot
from pageitems import ImageItem, PageAddition, WebItem
from pdfexport import write_pdf
from projectfile import ProjectImageCache, load_project, save_project
from textlayer import TextItem


class ParkFileTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "parked.lb"
        self.page = SimpleNamespace(document=BlankDocument(16, 9, (1, 1, 1)), number=0,
                                    strokes=[], code_positions={})
        self.window = SimpleNamespace(pages=[self.page], index=0, board=SimpleNamespace(editing_text=False),
                                      text_overlay=None, code_editor=SimpleNamespace(active=False))
        self.answer = TextItem("Answer", "#123456", 32, (.2, .4), 900)
        self.ink = Stroke((1, 0, 0), .01, [(.1, .2), (.2, .3)])

    def save(self, images=None):
        save_project(self.path, lesson_snapshot(self.window, images=images), 0, images=images)
        pages, _ = load_project(self.path)
        return pages[0][2:]

    def test_page_and_parked_groups_survive_restore_and_resave(self):
        shown = TextItem("Prompt", "#123456", 32, (.2, .1), 900)
        code = CodeItem("print(42)", (.4, .5), 800, max_height=36)
        self.page.code_positions[code.key] = 19
        cut = replace(self.ink, eraser=True)
        pen = replace(self.ink, cuts=(cut,))
        content = PageAddition((self.answer, code), (pen,), (2, 0, 1))
        park = Park(frozenset((self.answer, code, pen)), "left", .32, content)
        self.page.strokes = [PageAddition((shown, self.answer, code), (pen,)), park,
                             Park(frozenset(), "bottom", 1, PageAddition((), (self.ink,)))]
        ops, offsets = self.save()
        self.assertEqual([obj.text for obj in visible_layers(ops)], ["Prompt"])
        first, second = parked_groups(ops)
        self.assertEqual((first.targets, first.edge, first.fraction), (frozenset(), "left", .32))
        self.assertEqual(first.content.order, (2, 0, 1))
        self.assertEqual(first.content.items[0].text, "Answer")
        self.assertTrue(first.content.ink[0].cuts[0].eraser)
        self.assertEqual(offsets, {first.content.items[1].key: 19})
        self.assertEqual((second.edge, second.fraction), ("bottom", 1))
        self.assertEqual(second.content.ink[0].points, self.ink.points)
        self.page.strokes, self.page.code_positions = ops, offsets
        ops.append(RestorePark(first.content.items, first.content.ink, first.content.order, source=first))
        restored, positions = self.save()
        self.assertEqual([group.edge for group in parked_groups(restored)], ["bottom"])
        prompt, ink, answer, block = visible_layers(restored)
        self.assertEqual((prompt.text, answer.text, block.text), ("Prompt", "Answer", "print(42)"))
        self.assertEqual(ink.points, self.ink.points)
        self.assertEqual(positions, {block.key: 19})

    def test_parked_web_snapshot_is_static_and_recovery_cache_tracks_frames(self):
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50)
        cr = cairo.Context(surface)
        cr.set_source_rgb(.2, .7, .9)
        cr.paint()
        web = WebItem(surface, (.15, .4), .4, crop=(2, 3, 78, 50))
        self.page.strokes = [Park(frozenset(), "top", 0, PageAddition((web,), ()))]
        cache = ProjectImageCache()
        for i, images in enumerate((None, cache, cache, cache)):
            if i == 3:
                cr.set_source_rgb(1, .1, .2)
                cr.paint()
                web.key.frame_revision += 1
            ops, _ = self.save(images)
            self.assertFalse(visible_layers(ops))
            group, = parked_groups(ops)
            item, = group.content.items
            self.assertIs(type(item), ImageItem)
            self.assertEqual(item.crop, web.crop)
            self.assertEqual(bytes(item.surface.get_data()), bytes(surface.get_data()))

    def test_pdf_has_only_visible_objects_before_and_after_reopening(self):
        prompt = TextItem("Prompt", "#123456", 32, (.1, .1), 900)
        self.page.strokes = [PageAddition((self.answer, prompt), ()),
                             Park(frozenset((self.answer,)), "right", .4, PageAddition((self.answer,), ()))]
        for reopened in (False, True):
            if reopened:
                self.page.strokes, self.page.code_positions = self.save()
            path = self.path.with_suffix(".pdf")
            write_pdf(path, lesson_snapshot(self.window, editable=False))
            text = PdfDocument(path)._pdf.get_page(0).get_text()
            self.assertIn("Prompt", text)
            self.assertNotIn("Answer", text)

    def test_no_metadata_without_parking_and_reject_malformed_groups(self):
        self.save()
        with ZipFile(self.path) as archive:
            manifest = json.loads(archive.read("lesson.json"))
        page = manifest["pages"][0]
        self.assertNotIn("parked", page)
        self.assertEqual(manifest["version"], 1)
        self.page.strokes = [Park(frozenset(), "top", .5, PageAddition((self.answer,), (self.ink,)))]
        self.save()
        with ZipFile(self.path) as archive:
            saved = json.loads(archive.read("lesson.json"))
            self.assertEqual(saved["version"], 2)
            group, = saved["pages"][0]["parked"]
        content = group["content"]
        for changes in ({"edge": "center"}, {"fraction": False}, {"fraction": 1.5}, {"fraction": -.1},
                        {"content": dict(items=[], ink=[])}, {"content": dict(content, order=[1, 1])},
                        {"content": dict(content, parked=[group])},
                        {"content": dict(content, ink=[dict(content["ink"][0], eraser=True)])},
                        {"content": dict(content, items=[dict(content["items"][0], size=-10)])}):
            with self.subTest(changes=tuple(changes)):
                page["parked"] = [dict(group, **changes)]
                with ZipFile(self.path, "w") as archive:
                    archive.writestr("lesson.json", json.dumps(manifest))
                with self.assertRaises(ValueError):
                    load_project(self.path)
