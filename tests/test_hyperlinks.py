"""Web links follow the visible word and only activate on a Pointer tap."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import BoardCanvas, visible_page_items
from documents import BlankDocument
from hyperlinks import safe_url
from pageitems import PageAddition
from projectfile import load_project, save_project
from textlayer import Span, TextItem


URL = "https://example.org/lesson?unit=1#intro"


class LinkTests(unittest.TestCase):
    def test_web_destinations_only(self):
        self.assertEqual(safe_url("  "+URL+"  "), URL)
        for uri in (None, 5, "", "file:///demo", "javascript:alert(0)", "ftp://test",
                    "http:a", "https://@example.org", "http://server:bad", "//example.org",
                    "https://a\n.example.org", "https://a\\example.org", "https://[bad"):
            self.assertIsNone(safe_url(uri), uri)

    def test_links_survive_round_trip_without_affecting_old_text(self):
        text = "αβ\nFollow me"
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "lesson.lb"
            blank = BlankDocument(8, 11, (.1, .4, .6, .8), "graph")
            for url in (None, URL):
                item = TextItem(text, "#181818", 22, (.1, .3), 1000, width=320, align="right",
                                spans=(Span(3, 9, italic=True, link=url),))
                save_project(path, [(blank, 0, (PageAddition((item,), ()),), {})], 0)
                with ZipFile(path) as archive:
                    data = archive.read("lesson.json")
                    self.assertEqual(json.loads(data)["version"], 6 if url else 1)
                    if not url:
                        self.assertNotIn(b'"link"', data)
                pages, _ = load_project(path)
                saved, = visible_page_items(pages[0][2])
                self.assertEqual(saved.spans, item.spans)
                for scale in (.5, 1, 2):
                    geometry = (-40, -16, 1000*scale, 720*scale)
                    x, y, w, h = saved.rect(geometry)
                    self.assertEqual(saved.link_at(x+w-75*scale, y+h*.75, geometry), url)
                    self.assertIsNone(saved.link_at(x+w-5*scale, y+h*.75, geometry))
                    self.assertIsNone(saved.link_at(x+2, y+h*.75, geometry))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class PointerLinkTests(unittest.TestCase):
    def setUp(self):
        self.b = b = BoardCanvas(lambda: None)
        self.addCleanup(b.destroy)
        b._size = lambda: (960, 600)
        self.item = TextItem("π lesson", "#000000", 32, (.25, .25), 900, spans=(Span(2, 8, link=URL),))
        b.set_page(cairo.ImageSurface(cairo.FORMAT_RGB24, 16, 9), [PageAddition((self.item,), ())])
        b.set_pointer_tool(True)
        self.opened = []
        b.on_open_link = self.opened.append
        b.on_page_link = lambda *_: "https://example.org/background"
        x, y, w, h = self.item.rect(b._geometry())
        self.word = (x+w*.6, y+h*.5)
        self.prefix = (x+5, y+h*.5)

    def test_one_click_opens_only_topmost_link(self):
        b = self.b
        self.assertEqual(b._over_link(*self.word), URL)
        for point in (self.prefix, self.word, (530, 380)):
            b._begin(None, *point)
            b._end(None, 0, 0)
        self.assertEqual(self.opened, [URL, "https://example.org/background"])

    def test_drag_shift_cancel_and_pen_do_not_navigate(self):
        b = self.b
        b._begin(None, *self.word)
        b._end(None, 60, 20)
        b._begin(None, 570, 400)
        b._cancel()
        b._end(None, 0, 0)
        b._selection.begin(560, 400, True)
        b._end(None, 0, 0)
        b.set_pointer_tool(False)
        b._begin(None, 570, 400)
        b._end(None, 30, 20)
        self.assertEqual(self.opened, [])
        self.assertTrue(b.has_ink())
