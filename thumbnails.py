"""Lazy page previews using the document render worker and the board's annotation order."""
from collections import OrderedDict

import cairo
from gi.repository import GLib

from documents import BlankDocument
from canvas import BoardCanvas, paint_layers
from pdfexport import paint_static_item


THUMB_EDGE = 256
CACHE_LIMIT = 48
INK_BATCH = 8  # At most 2 MiB of temporary RGBA ink surfaces at 256 x 256.


def scaled_copy(source):
    width, height = source.get_width(), source.get_height()
    ratio = THUMB_EDGE / max(width, height)
    w, h = max(1, round(width * ratio)), max(1, round(height * ratio))
    result = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    cr = cairo.Context(result)
    cr.scale(w / width, h / height)
    cr.set_source_surface(source)
    cr.get_source().set_extend(cairo.EXTEND_PAD)
    cr.paint()
    return result


def render_layers(document, number, background, operations):
    if background is None:
        background = document.render(number, max_edge=THUMB_EDGE)
        if max(background.get_width(), background.get_height()) != THUMB_EDGE:
            background = scaled_copy(background)
    width, height = background.get_width(), background.get_height()
    if isinstance(document, BlankDocument):
        document.paint_grid(cairo.Context(background), 0, 0, width, height)
    return _render_batch(background, iter(paint_layers(operations)))


def _render_batch(background, layers):
    """Rasterize ink off-thread, keeping intervening objects in their original order."""
    width, height = background.get_width(), background.get_height()
    batch = []
    count = 0
    for layer in layers:
        if not isinstance(layer, tuple):
            batch.append(layer)
            continue
        ink = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cr = cairo.Context(ink)
        for stroke in layer:
            BoardCanvas._paint_ink(cr, (0, 0, width, height), stroke)
        batch.append(ink)
        count += 1
        if count == INK_BATCH:
            return background, batch, layers
    return background, batch, None


def _composite(surface, batch, code_positions):
    # Cached Pango layouts and mutable browser snapshots belong to the GTK thread.
    cr = cairo.Context(surface)
    geometry = (0, 0, surface.get_width(), surface.get_height())
    for layer in batch:
        if isinstance(layer, cairo.ImageSurface):
            cr.set_source_surface(layer)
            cr.paint()
        else:
            paint_static_item(cr, geometry, layer, code_positions)


class ThumbnailCache:
    def __init__(self, window):
        self.window = window
        self.cache = OrderedDict()
        self.wanted = set()
        self.job = None
        self.job_page = None
        self.idle = 0
        self.closed = False

    def request(self, page):
        if self.closed:
            return None
        if page in self.cache:
            self.cache.move_to_end(page)
            return self.cache[page]
        if page is not self.job_page and self.window.page_sidebar.opened:
            self.wanted.add(page)
            self._schedule()
        return None

    def invalidate(self, page):
        self.cache.pop(page, None)
        self.wanted.discard(page)
        if page is self.job_page:
            self.job_page = None
            self.job.cancel()

    def discard(self, page):
        self.invalidate(page)

    def _visible(self):
        sidebar = self.window.page_sidebar
        return sidebar.visible_pages() if sidebar.opened and not self.window.files.pdf else ()

    def visibility_changed(self):
        if self.closed:
            return
        visible = self._visible()
        self.wanted.intersection_update(visible)
        if self.job_page is not None and self.job_page not in visible:
            self.job_page = None
            self.job.cancel()
        self._schedule()

    def _schedule(self):
        if self.wanted and not self.closed and not self.idle and self.job is None:
            self.idle = GLib.idle_add(self._start, priority=GLib.PRIORITY_LOW)

    def _start(self):
        self.idle = 0
        visible = self._visible()
        self.wanted.intersection_update(visible)
        page = next((p for p in visible if p in self.wanted), None)
        if page is not None:
            self.wanted.remove(page)
            source = self.window.cache.get(page)
            # Copy the small preview on the UI thread if the main board is using
            # the same source surface. The worker only receives private surfaces.
            background = scaled_copy(source) if source is not None else None
            self._submit(page, render_layers, page.document, page.number, background, tuple(page.strokes))
        return GLib.SOURCE_REMOVE

    def _submit(self, page, render, *args):
        self.job_page = page
        self.job = self.window.executor.submit(render, *args)
        self.job.add_done_callback(lambda future: GLib.idle_add(
            self._finish, page, future, priority=GLib.PRIORITY_DEFAULT_IDLE))

    def _finish(self, page, future):
        if self.closed:
            return GLib.SOURCE_REMOVE
        publish = self.job_page is page and page in self._visible() and not future.cancelled()
        self.job = self.job_page = None
        if publish:
            try:
                surface, batch, remaining = future.result()
                _composite(surface, batch, page.code_positions)
                if remaining is not None:
                    batch.clear()
                    self._submit(page, _render_batch, surface, remaining)
                    return GLib.SOURCE_REMOVE
            except (ValueError, OSError, RuntimeError, GLib.Error, cairo.Error):
                # Keep a failed preview as a placeholder until the page is invalidated.
                surface = None
            self.cache[page] = surface
            if len(self.cache) > CACHE_LIMIT:
                self.cache.popitem(last=False)
            if surface is not None:
                self.window.page_sidebar.thumbnail_ready(page, surface)
        self._schedule()
        return GLib.SOURCE_REMOVE

    def close(self):
        self.closed = True
        if self.idle:
            GLib.source_remove(self.idle)
            self.idle = 0
        if self.job is not None:
            self.job.cancel()
        self.job_page = self.job = None
        self.cache.clear()
        self.wanted.clear()
