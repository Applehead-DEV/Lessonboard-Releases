"""Logical groups keep editable members in projects, recovery and clipboard copies."""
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
from canvas import Park, Stroke, parked_groups, visible_layers
from boardclipboard import SelectionSnapshot
from documents import BlankDocument
from lessonfiles import lesson_snapshot
from pageitems import CalculatorItem, CodeItem, ImageItem, LineItem, PageAddition, ShapeItem, TableItem, TextItem, WebItem
from projectfile import ProjectImageCache, load_project, save_project


class GroupStorageTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "groups.lb"
        self.page = SimpleNamespace(document=BlankDocument(16, 9, (1, 1, 1)), number=0,
                                    strokes=[], code_positions={})
        self.window = SimpleNamespace(pages=[self.page], index=0, board=SimpleNamespace(editing_text=False),
                                      text_overlay=None, code_editor=SimpleNamespace(active=False))
        self.text = TextItem("Answer", "#123456", 32, (.2, .4), 900, group_id="a"*32)
        self.ink = Stroke((1, 0, 0), .01, [(.1, .2), (.2, .3)], group_id=self.text.group_id)
        self.surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 80, 50)

    def save(self, images=None):
        save_project(self.path, lesson_snapshot(self.window, images=images), 0, images=images)
        with ZipFile(self.path) as archive:
            self.manifest = json.loads(archive.read("lesson.json"))
        pages, _ = load_project(self.path)
        return pages[0][2:]

    def test_mixed_group_preserves_order_and_editable_data(self):
        group = self.text.group_id
        shape = ShapeItem("axes", (.3, .3), .3, .2, (0, 0, 0), .01, 1, group_id=group)
        line = LineItem((.3, .4), (.1, .1), .01, (0, 0, 0), 1, "end", group_id=group)
        table = TableItem((.3, .3), .25, .1, (("a", "b"),), group_id=group, crop=(0, 0, 1, 1))
        code = CodeItem("print(42)", (.4, .5), 800, group_id=group)
        self.page.code_positions[code.key] = 19
        image = ImageItem(self.surface, (.1, .3), .2, group_id=group, flip_x=True)
        plain = replace(self.text, key=object(), text="Ungrouped", group_id=None)
        self.page.strokes = [PageAddition((self.text, shape, line, table, code, image, plain),
                                          (self.ink,), (0, 1, 2, 7, 3, 4, 5, 6))]
        ops, offsets = self.save()
        self.assertEqual(self.manifest["version"], 3)
        layers = visible_layers(ops)
        self.assertEqual([obj.group_id for obj in layers], [group]*7 + [None])
        self.assertEqual([type(obj) for obj in layers], [TextItem, ShapeItem, LineItem, Stroke,
                                                         TableItem, CodeItem, ImageItem, TextItem])
        self.assertEqual(layers[4].cells, table.cells)
        self.assertEqual(layers[4].crop, table.crop)
        self.assertEqual(offsets, {layers[5].key: 19})
        self.assertTrue(layers[6].flip_x)
        # A group crop is separate from an individual table or image crop.
        clip = (.19, .20, .25, .18)
        members = tuple(replace(obj, group_clip=clip) for obj in self.page.strokes[0].items[:-1])
        self.page.strokes = [PageAddition(members, (replace(self.ink, group_clip=clip),))]
        ops, _ = self.save()
        self.assertEqual(self.manifest["version"], 4)
        self.assertEqual([obj.group_clip for obj in visible_layers(ops)], [clip]*7)
        self.assertEqual(ops[0].items[3].crop, table.crop)
        self.assertEqual(ops[0].items[3].cells, table.cells)
        self.assertEqual(ops[0].ink[0].points, self.ink.points)

    def test_cropped_ink_and_parked_web_recovery(self):
        clip = (.1, .2, .35, .3)
        stroke = replace(self.ink, group_clip=clip)
        self.page.strokes = [stroke, replace(stroke)]
        ops, _ = self.save()
        self.assertEqual(self.manifest["version"], 4)
        self.assertEqual([s.group_clip for s in visible_layers(ops)], [clip, clip])
        web = WebItem(self.surface, (.2, .4), .4, group_id=stroke.group_id, group_clip=clip)
        self.page.strokes = [Park(frozenset(), "left", .3, PageAddition((web,), (stroke,)))]
        cache = ProjectImageCache()
        for images in (None, cache, cache):
            ops, _ = self.save(images)
            self.assertEqual(self.manifest["version"], 4)
            content = parked_groups(ops)[0].content
            self.assertEqual(content.items[0].group_clip, clip)
            self.assertEqual(content.ink[0].group_clip, clip)

    def test_reject_invalid_or_inconsistent_frames(self):
        clip = (.1, .2, .35, .3)
        self.page.strokes = [PageAddition((replace(self.text, group_clip=clip),),
                                          (replace(self.ink, group_clip=clip),))]
        self.save()
        raw = self.manifest["pages"][0]["items"][0]
        for invalid in (None, [0, 0, 0, 1], [0, 0, 1, -1], [0, 0, 1], [0, 0, 1, 1], [True, 0, 1, 1]):
            with self.subTest(invalid=invalid):
                raw["group_clip"] = invalid
                with ZipFile(self.path, "w") as archive:
                    archive.writestr("lesson.json", json.dumps(self.manifest))
                with self.assertRaises(ValueError):
                    load_project(self.path)

    def test_clip_follows_paste_across_page_sizes_and_duplicate(self):
        frame = (.1, .2, .4, .3)
        text, stroke = (replace(obj, group_clip=frame) for obj in (self.text, self.ink))
        copies = []
        board = SimpleNamespace(_strokes=[PageAddition((text,), (stroke,))],
                                _geometry=lambda: (0, 0, 900, 600), _size=lambda: (900, 600),
                                selection_rect=lambda: (90, 120, 360, 180),
                                selected_objects=frozenset((text, stroke)), visible_items=lambda: (text,),
                                _visible_operations=lambda include_preview: (stroke,),
                                insert_items=lambda *args: copies.append(PageAddition(*args)))
        snapshot = SelectionSnapshot(board)
        snapshot.duplicate(board)
        board._geometry = lambda: (0, 0, 600, 900)
        snapshot.paste(board, point=(300, 450))
        duplicate, pasted = copies
        for copy, size, expected in ((duplicate, (900, 600), (106, 136, 360, 180)),
                                     (pasted, (600, 900), (180, 390, 240, 120))):
            item, mark = copy.items[0], copy.ink[0]
            self.assertNotEqual(item.group_id, text.group_id)
            self.assertEqual(item.group_clip, mark.group_clip)
            self.assertEqual(item.group_clip[:2], mark.points[0])
            for coord, axis, pixel in zip(item.group_clip, size*2, expected):
                self.assertAlmostEqual(coord*axis, pixel)

    def test_cached_and_parked_web_stills_keep_membership(self):
        for kind in (WebItem, CalculatorItem):
            web = kind(self.surface, (.2, .4), .4, group_id=self.text.group_id)
            contents = PageAddition((web,), (self.ink,))
            self.page.strokes = [Park(frozenset(), "right", .4, contents)]
            cache = ProjectImageCache()
            for images in (None, cache, cache):
                ops, _ = self.save(images)
                self.assertEqual(self.manifest["version"], 3)
                parked, = parked_groups(ops)
                image, = parked.content.items
                self.assertIs(type(image), ImageItem)
                self.assertEqual(image.group_id, self.text.group_id)
                self.assertEqual(parked.content.ink[0].group_id, image.group_id)

    def test_grouped_items_raise_version_only_while_grouped(self):
        shape = ShapeItem("axes", (.3, .3), .3, .2, (0, 0, 0), .01, 1, group_id=self.text.group_id)
        for items, version in (((self.text, shape), 3), ((replace(shape, group_id=None),), 2),
                               ((replace(self.text, group_id=None),), 1)):
            self.page.strokes = [PageAddition(items, ())]
            self.save()
            self.assertEqual(self.manifest["version"], version)
            if version < 3:
                self.assertNotIn("group_id", self.manifest["pages"][0]["items"][0])

    def test_ungrouped_image_flips_do_not_block_older_readers(self):
        for x, y in ((True, False), (False, True), (True, True), (False, False)):
            with self.subTest(flip_x=x, flip_y=y):
                image = ImageItem(self.surface, (.1, .3), .2, crop=(2, 3, 70, 45), flip_x=x, flip_y=y)
                self.page.strokes = [PageAddition((image,), ())]
                ops, _ = self.save()
                self.assertEqual(self.manifest["version"], 1)
                restored, = ops[0].items
                self.assertEqual((restored.flip_x, restored.flip_y), (x, y))

    def test_plain_and_multiline_tables_require_supported_readers(self):
        for text, version in (("a", 2), ("a\nb", 5)):
            with self.subTest(text=text):
                table = TableItem((.3, .3), .25, .1, ((text, "b"),))
                self.page.strokes = [PageAddition((table,), ())]
                ops, _ = self.save()
                self.assertEqual(self.manifest["version"], version)
                self.assertEqual(ops[0].items[0].cells, table.cells)

    def test_ink_only_and_invalid_group_ids(self):
        self.page.strokes = [self.ink, replace(self.ink)]
        ops, _ = self.save()
        self.assertEqual(self.manifest["version"], 3)
        self.assertEqual([s.group_id for s in visible_layers(ops)], [self.ink.group_id]*2)
        raw = self.manifest["pages"][0]["ink"][0]
        for invalid in ("", "a"*33, "g"*32, True, 3, [], {}):
            with self.subTest(invalid=invalid):
                raw["group_id"] = invalid
                with ZipFile(self.path, "w") as archive:
                    archive.writestr("lesson.json", json.dumps(self.manifest))
                with self.assertRaises(ValueError):
                    load_project(self.path)

    def test_duplicate_and_paste_assign_independent_groups(self):
        second = replace(self.text, key=object(), group_id="b"*32)
        plain = replace(self.text, key=object(), group_id=None)
        web = WebItem(self.surface, (.2, .4), .4, group_id=second.group_id)
        items = (self.text, second, plain, web)
        copies = []
        board = SimpleNamespace(_strokes=[PageAddition(items, (self.ink,))],
                                _geometry=lambda: (0, 0, 900, 600), _size=lambda: (900, 600),
                                selection_rect=lambda: (70, 50, 480, 420),
                                selected_objects=frozenset((*items, self.ink)),
                                visible_items=lambda: items,
                                _visible_operations=lambda include_preview: (self.ink,),
                                insert_items=lambda *args: copies.append(PageAddition(*args)))
        snapshot = SelectionSnapshot(board)
        snapshot.paste(board)
        snapshot.paste(board)
        SelectionSnapshot(board, duplicate_web=lambda w: replace(w, key=object())).duplicate(board)
        seen = {self.text.group_id, second.group_id, None}
        for copy in copies:
            text, other, ungrouped, image = copy.items
            self.assertIsNone(ungrouped.group_id)
            self.assertEqual(text.group_id, copy.ink[0].group_id)
            self.assertEqual(image.group_id, other.group_id)
            for value in (text.group_id, other.group_id):
                self.assertNotIn(value, seen)
                seen.add(value)
        self.assertIs(type(copies[0].items[-1]), ImageItem)
        self.assertIs(type(copies[-1].items[-1]), WebItem)
