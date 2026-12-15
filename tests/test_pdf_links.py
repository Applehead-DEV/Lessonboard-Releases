"""PDF actions follow the rendered page and survive project round trips."""
from dataclasses import replace
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import visible_page_items
from documents import PdfDocument
from insertion import _pdf_image
from pageitems import PageAddition
from projectfile import load_project, save_project


URL = "https://example.org/page"


def pdf(path, rotation=0, action=None):
    """A nonzero crop origin and an asymmetrical mark under the link."""
    action = action or f"/S /URI /URI ({URL})"
    draw = "1 0 0 rg 35 55 30 25 re f\n"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 240 150] /CropBox [25 35 205 125] "
        f"/Rotate {rotation} /Contents 4 0 R /Annots [5 0 R] >>",
        f"<< /Length {len(draw)} >>\nstream\n{draw}endstream",
        f"<< /Type /Annot /Subtype /Link /Rect [35 55 65 80] /A << {action} >> >>",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += f"{i} 0 obj\n{body}\nendobj\n".encode()
    start = len(data)
    data += b"xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets:
        data += f"{offset:010} 00000 n \n".encode()
    data += f"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n{start}\n%%EOF\n".encode()
    path.write_bytes(data)


class PdfLinkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "source.pdf"

    def test_mapping_matches_rendered_pixels_at_every_rotation(self):
        for angle, center in ((0, (25, 57.5)), (90, (32.5, 25)),
                              (180, (155, 32.5)), (270, (57.5, 155))):
            path = self.path.with_name(f"angle-{angle}.pdf")
            pdf(path, angle)
            doc = PdfDocument(path)
            doc.render(0, max_edge=90)
            self.assertEqual(doc.links(0), ())
            surface = doc.render(0)
            sw, sh = surface.get_width(), surface.get_height()
            x, y = (round(n * max(sw, sh) / 180) for n in center)
            pixels = surface.get_data()
            offset = y * surface.get_stride() + x*4
            self.assertEqual(int.from_bytes(pixels[offset:offset+4], sys.byteorder) & 0xffffff, 0xff0000)
            geo = (36, -120, sw/2, sh/2)
            self.assertEqual(doc.link_at(0, 36+x/2, -120+y/2, geo), URL)
            self.assertIsNone(doc.link_at(0, 36, -120, geo))

    def test_nonweb_actions_are_ignored(self):
        for i, action in enumerate(("/S /URI /URI (file:///example.txt)", "/S /URI /URI (javascript:alert)",
                                    "/S /Launch /F (example.exe)", "/S /URI /URI (https://name@example.com)")):
            path = self.path.with_name(f"unsafe-{i}.pdf")
            pdf(path, action=action)
            doc = PdfDocument(path)
            doc.render(0)
            self.assertEqual(doc.links(0), ())

    def test_background_and_placed_pdf_survive_save_reopen_crop_and_flip(self):
        pdf(self.path)
        doc = PdfDocument(self.path)
        image = _pdf_image(doc, 0)
        width, height = image.surface.get_width(), image.surface.get_height()
        image = replace(image, pos=(.1, .1), width=.6, stretch_y=2, flip_x=True, flip_y=True,
                        crop=(0, height//2, width//2, height))
        path = self.path.with_suffix(".lb")
        save_project(path, [(doc, 0, (PageAddition((image,), ()),), {})], 0)
        pages, _ = load_project(path)
        source, number, operations, _ = pages[0]
        source.render(number)
        self.assertEqual(source.links(number), doc.links(0))
        restored, = visible_page_items(operations)
        self.assertEqual(restored.links, image.links)
        geo = (10, 30, 900, 900)
        x, y, w, h = restored.rect(geo)
        self.assertEqual(restored.link_at(x+w*.75, y+h*.75, geo), URL)
        self.assertIsNone(restored.link_at(x+w*.25, y+h*.25, geo))
        clipped = replace(restored, group_clip=(0, 0, .35, .35))
        self.assertIsNone(clipped.link_at(x+w*.75, y+h*.75, geo))

    def test_tampered_placed_links_are_rejected_on_load(self):
        pdf(self.path)
        doc = PdfDocument(self.path)
        image = _pdf_image(doc, 0)
        path = self.path.with_suffix(".lb")
        for link in ((0, 0, 1, 1, "file:///local.txt"), (0, .8, 1, .4, URL)):
            content = PageAddition((replace(image, links=(link,)),), ())
            save_project(path, [(doc, 0, (content,), {})], 0)
            with self.assertRaises(ValueError):
                load_project(path)

    @unittest.skipUnless(Gtk.init_check()[0], "requires GTK")
    def test_import_on_render_worker_for_both_placement_modes(self):
        from lessonboard import LessonWindow
        import documents

        pdf(self.path)
        w = LessonWindow(None)
        self.addCleanup(w.destroy)
        threads = []
        extract = documents._web_links

        def record(*args):
            threads.append(threading.current_thread())
            return extract(*args)

        def wait(done):
            end = time.monotonic() + 5
            while not done():
                self.assertLess(time.monotonic(), end)
                GLib.MainContext.default().iteration(False)
                time.sleep(.002)

        with patch.object(documents, "_web_links", record):
            w.import_files([self.path])
            wait(lambda: w.pages and not w.importing)
            w.insertion.files([self.path], point=(120, 120))
            wait(lambda: w.board.visible_items())
            image, = w.board.visible_items()
            self.assertEqual(image.links, w.pages[0].document.links(0))
            self.assertEqual(image.links[0][-1], URL)
        self.assertEqual(len(threads), 2)
        self.assertIs(threads[0], threads[1])
        self.assertIsNot(threads[0], threading.current_thread())
