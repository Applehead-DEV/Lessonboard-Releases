"""A portable lesson is a versioned JSON manifest and its original, local assets.

Only current content is stored. On reopening it forms one baseline per page,
with new object identities and empty undo history. No live browser state is saved.
"""
from collections import OrderedDict
from dataclasses import dataclass, fields, replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import json
import os
import re
import shutil
import struct
from tempfile import NamedTemporaryFile, mkdtemp
import weakref
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib

import cairo

from canvas import Park, Stroke, layer_order, parked_groups, visible_ink, visible_page_items
from codeitem import CodeItem, LANGUAGES
from documents import BlankDocument, ImageDocument, PdfDocument, MAX_SOURCE_PIXELS
from lineitem import LineItem, STYLES
from pageitems import CalculatorItem, ImageItem, PageAddition, WebItem
from shapes import AXES, ShapeItem, SHAPES
from tableitem import LIMIT, MAX_TEXT, MAX_WIDTH as TABLE_MAX_WIDTH, TableItem
from textlayer import Span, TextItem
from hyperlinks import safe_url


_VERSION = 6
_MANIFEST = "lesson.json"
_MAX_JSON = 32 << 20
_MAX_ASSETS = 1024 << 20
_MAX_PAGES = 10_000
_MAX_PIXELS = 128_000_000
_TYPES = {"table": TableItem, "text": TextItem, "code": CodeItem, "shape": ShapeItem, "line": LineItem,
          "image": ImageItem, "browser": WebItem, "calculator": CalculatorItem}
_NAMES = {cls: name for name, cls in _TYPES.items()}


def _check(valid):
    if not valid:
        raise ValueError("This Lessonboard project contains invalid data.")


def _record(obj):
    # Skip caches, in-process object identities, and Cairo handles.
    return {f.name: getattr(obj, f.name) for f in fields(obj)
            if f.name not in ("key", "surface")
            and (f.name != "link" or obj.link is not None)
            and (f.name != "links" or obj.links)
            and (f.name != "end_arrow" or obj.end_arrow)
            and (f.name not in ("group_id", "group_clip") or getattr(obj, f.name) is not None)}


def _pixel_count(total, width, height):
    total += width * height
    if width * height > MAX_SOURCE_PIXELS or total > _MAX_PIXELS:
        raise ValueError("This project contains too many image pixels.")
    return total


def _digest(stream, output=None):
    """Hash large source documents in bounded chunks, optionally copying."""
    digest = sha256()
    while chunk := stream.read(256 * 1024):
        digest.update(chunk)
        if output is not None:
            output.write(chunk)
    return digest.hexdigest()


class ProjectImageCache:
    """Per-window PNGs shared across successive, never concurrent, saves.

    Keys are weak references to immutable placements, so moving or cropping
    can't reuse old geometry. Web captures also change pixels in place.
    """
    def __init__(self, limit=12 << 20):
        self.limit = limit
        self.size = 0
        self.entries = OrderedDict()
        self.pending = {}

    def begin(self):
        # Don't use weakref callbacks: objects may die on the GTK thread
        # while the worker is populating the cache for this save.
        self.pending.clear()
        for key in list(self.entries):
            if key() is None:
                self.size -= len(self.entries.pop(key).surface.png)

    def freeze(self, item):
        if not isinstance(item, ImageItem):
            return item
        key = weakref.ref(item)
        revision = item.key.frame_revision if isinstance(item, WebItem) else None
        cached = self.entries.get(key)
        if cached is not None and cached.surface.revision == revision:
            self.entries.move_to_end(key)
            return cached
        # Only volatile WebKit pixels need copying on the GTK thread.
        image = item.still() if isinstance(item, WebItem) else item
        self.pending[weakref.ref(image)] = key, revision
        return image

    def remember(self, image, png, digest):
        if not image or (entry := self.pending.pop(weakref.ref(image), None)) is None:
            return
        key, revision = entry
        old = self.entries.pop(key, None)
        if old is not None:
            self.size -= len(old.surface.png)
        size = len(png)
        if size > self.limit or key() is None:
            return
        pixels = _SavePixels(image.surface.get_width(), image.surface.get_height(), revision, png, digest)
        self.entries[key] = replace(image, surface=pixels)
        self.size += size
        while self.size > self.limit or len(self.entries) > 512:
            _, evicted = self.entries.popitem(last=False)
            self.size -= len(evicted.surface.png)


@dataclass(frozen=True, eq=False)
class _SavePixels:
    """Save-only pixels. No resident Cairo surface or live web session."""
    width: int
    height: int
    revision: int | None
    png: bytes
    digest: str

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height


class _Writer:
    def __init__(self, archive, images):
        self.version = 1
        self.cache = images
        self.archive = archive
        self.names = set()
        self.sources = {}
        self.size = self.pixels = 0
        self.images = set()

    def _reserve(self, name, size):
        if name in self.names:
            return False
        self.size += size
        if self.size > _MAX_ASSETS or len(self.names) >= 2 * _MAX_PAGES - 1:
            raise ValueError("Too much embedded content for one lesson.")
        self.names.add(name)
        return True

    def asset(self, source, image=None):
        if source in self.sources:
            return self.sources[source]
        if isinstance(source, Path):
            if not source.is_file() or source.stat().st_size > _MAX_ASSETS:
                raise ValueError("This source file is unavailable or too large to embed.")
            with source.open("rb") as stream:
                name = _digest(stream)
                if self._reserve(name, stream.tell()):
                    stream.seek(0)
                    with self.archive.open("assets/" + name, "w") as output:
                        if _digest(stream, output) != name:
                            raise ValueError("A source file changed while saving. Please save again.")
        else:
            # Unlike external files, the encoded PNG bytes cannot change
            # underneath a save. Reuse their digest across autosaves.
            if isinstance(source, _SavePixels):
                png, name = source.png, source.digest
            else:
                with BytesIO() as stream:
                    source.write_to_png(stream)
                    png = stream.getvalue()
                name = sha256(png).hexdigest()
                if self.cache is not None:
                    self.cache.remember(image, png, name)
            if self._reserve(name, len(png)):
                self.archive.writestr("assets/" + name, png, compress_type=ZIP_STORED)
        self.sources[source] = name
        return name

    def page(self, document, number, operations, offsets):
        if isinstance(document, BlankDocument):
            background = dict(kind="blank", width=document.width, height=document.height,
                              rgba=document.rgba, pattern=document.pattern)
        else:
            _check(isinstance(document, (PdfDocument, ImageDocument)))
            background = dict(kind="pdf" if isinstance(document, PdfDocument) else "image",
                              asset=self.asset(document._path), name=document.name)
        placements = visible_page_items(operations)
        ink = tuple(visible_ink(operations))
        order = layer_order(operations, placements, ink)
        page = dict(background=background, number=number,
                    **self.content(PageAddition(placements, ink, order), offsets))
        groups = parked_groups(operations)
        if groups:
            self.version = max(self.version, 2)
            page["parked"] = []
            for group in groups:
                _check_park(group.edge, group.fraction, group.content)
                page["parked"].append(dict(edge=group.edge, fraction=group.fraction,
                                           content=self.content(group.content, offsets)))
        return page

    def content(self, addition, offsets):
        # Older readers would dissolve a group (before v3) or reveal its
        # hidden members (before v4), including those in parked selections.
        for stroke in addition.ink:
            if stroke.end_arrow or stroke.group_clip:
                self.version = max(self.version, 4)
            elif stroke.group_id:
                self.version = max(self.version, 3)
        items = []
        for item in addition.items:
            if isinstance(item, TableItem) and any("\n" in cell for row in item.cells for cell in row):
                self.version = max(self.version, 5)  # Earlier readers reject line breaks in cells.
            if item.group_id:
                self.version = max(self.version, 4 if item.group_clip else 3)
            elif isinstance(item, TableItem) or (isinstance(item, ShapeItem) and item.kind in AXES):
                self.version = max(self.version, 2)
            if ((isinstance(item, TextItem) and any(s.link for s in item.spans))
                    or (isinstance(item, ImageItem) and item.links)):
                self.version = max(self.version, 6)  # Preserve embedded link targets on resave.
            data = _record(item)
            data["type"] = _NAMES[type(item)]
            if isinstance(item, ImageItem):
                asset = data["asset"] = self.asset(item.surface, item)
                if isinstance(item, WebItem) or asset not in self.images:
                    self.pixels = _pixel_count(self.pixels, item.surface.get_width(), item.surface.get_height())
                    if not isinstance(item, WebItem):
                        self.images.add(asset)
            if isinstance(item, CodeItem) and item.key in offsets:
                data["scroll"] = offsets[item.key]
            items.append(data)
        content = dict(items=items, ink=addition.ink)
        if addition.order:
            content["order"] = addition.order
        return content


def save_project(path, pages, index, *, images=None):
    """Atomically save an ordered sequence of (document, number, operations, scrolls)."""
    _check(0 <= index < len(pages) <= _MAX_PAGES)
    path = Path(path)
    temp = NamedTemporaryFile(dir=path.parent, prefix=".lessonboard-", delete=False)
    try:
        with temp:
            with ZipFile(temp, "w") as archive:
                writer = _Writer(archive, images)
                records = [writer.page(*p) for p in pages]
                manifest = dict(version=writer.version, index=index, pages=records)
                data = json.dumps(manifest, default=_record, allow_nan=False, ensure_ascii=False,
                                  separators=(",", ":")).encode()
                if len(data) > _MAX_JSON:
                    raise ValueError("Too much text or ink for one project. Split the lesson into parts.")
                archive.writestr(_MANIFEST, data, compress_type=ZIP_DEFLATED, compresslevel=2)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def _integer(value, low=0, high=2**31-1):
    _check(type(value) is int and low <= value <= high)
    return value


def _number(value, low=-1_000_000, high=1_000_000):
    _check(type(value) in (int, float) and low <= value <= high)
    return value


def _sequence(value):
    _check(isinstance(value, list))
    return value


def _vector(value, length, low=-100, high=100):
    _check(len(_sequence(value)) == length)
    return tuple(_number(n, low, high) for n in value)


def _image_links(data):
    for link in _sequence(data):
        _check(len(_sequence(link)) == 5 and isinstance(link[4], str))
        x, y, w, h = _vector(link[:4], 4, 0, 1)
        url = safe_url(link[4])
        _check(url and w > 0 and h > 0 and x+w <= 1 and y+h <= 1)
        yield x, y, w, h, url


def _check_park(edge, fraction, content):
    _check(edge in ("top", "right", "bottom", "left"))
    _number(fraction, 0, 1)
    _check(content.items or content.ink)
    _check(not any(stroke.eraser for stroke in content.ink))


def _color(value):
    _check(re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", value))
    return value


def _table_color(value):
    return None if value is None else _color(value)


def _boolean(value):
    _check(type(value) is bool)
    return value


def _group_fields(data):
    value = data.get("group_id")
    if value is not None:
        _check(isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value))
        _check(not data.get("eraser"))
    clip = data.get("group_clip")
    if clip is not None:
        clip = _vector(clip, 4)
        _check(value is not None and clip[2] > 0 and clip[3] > 0)
    return dict(group_id=value, group_clip=clip)


def _stroke(data, cut=False):
    # Brush cuts are flat eraser strokes, never recursive histories.
    _check(isinstance(data, dict) and data["points"])
    _check(not cut or (data["eraser"] and not data["cuts"]))
    arrow = _boolean(data.get("end_arrow", False))
    _check(not arrow or not data["eraser"])
    return Stroke(end_arrow=arrow, rgb=_vector(data["rgb"], 3, 0, 1), width=_number(data["width"], 1e-12, 100),
                  points=[_vector(point, 2) for point in _sequence(data["points"])],
                  opacity=_number(data["opacity"], 0, 1),
                  tip=None if data["tip"] is None else _vector(data["tip"], 2),
                  sample_scale=_number(data["sample_scale"], 0),
                  eraser=_boolean(data["eraser"]), **_group_fields(data),
                  cuts=tuple(_stroke(s, True) for s in _sequence(data["cuts"])),
                  clip=None if data["clip"] is None else _vector(data["clip"], 4),
                  brush_aspect=_number(data["brush_aspect"], 1e-8),
                  fragment_clips=tuple(tuple(_vector(rect, 4) for rect in _sequence(layer))
                                       for layer in _sequence(data["fragment_clips"])))


def _text_fields(data):
    text = data["text"]
    _check(isinstance(text, str) and "\0" not in text)
    text.encode("utf-8")
    size = _number(data["size"], .01, 10_000)
    fit = _number(data["fit_width"], .01)
    width = data["width"]
    if width is not None:
        _number(width, .01)
        _check(width * 24 / size < 2_000_000)
    return dict(text=text, size=size, fit_width=fit, width=width)


def _spans(data):
    last = 0
    for row in _sequence(data["spans"]):
        span = Span(**row)
        if span.link is not None:
            _check(safe_url(span.link) is not None)
        _integer(span.start, last)
        last = _integer(span.end, span.start + 1, len(data["text"]))
        for flag in (span.bold, span.italic, span.underline):
            _boolean(flag)
        if span.color is not None:
            _color(span.color)
        if span.size is not None:
            _number(span.size, .01, 10_000)
            _check(span.size * 24 / data["size"] < 2_000_000)
        yield span


class _Storage:
    """Keep lazy PDF and image sources available until their last page closes."""
    def __init__(self):
        self.path = Path(mkdtemp(prefix="lessonboard-"))
        weakref.finalize(self, shutil.rmtree, self.path, ignore_errors=True)


class _Reader:
    def __init__(self, archive):
        self.archive = archive
        self.sources = {}
        self.surfaces = {}
        self.storage = None
        self.pixels = 0

    def document(self, data):
        kind = data["kind"]
        if kind == "blank":
            _check(data["pattern"] in ("plain", "graph"))
            width = _integer(data["width"], 1, 32767)
            height = _integer(data["height"], 1, 32767)
            _check(width * height <= MAX_SOURCE_PIXELS)
            return BlankDocument(width, height, _vector(data["rgba"], 4, 0, 1), data["pattern"])
        name, asset = data["name"], data["asset"]
        _check(isinstance(name, str) and "\0" not in name and kind in ("pdf", "image"))
        name.encode("utf-8")
        key = (asset, kind, name)
        if key not in self.sources:
            # Never extract a ZIP entry by path. Only generated hash names are
            # written, and the backing folder lives as long as the documents.
            if self.storage is None:
                self.storage = _Storage()
            _check(re.fullmatch("[0-9a-f]{64}", asset))
            path = self.storage.path / asset
            if not path.exists():
                with self.archive.open("assets/" + asset) as source, path.open("xb") as output:
                    _check(_digest(source, output) == asset)
            doc = (PdfDocument if kind == "pdf" else ImageDocument)(path)
            doc.name = name
            doc._storage = self.storage
            self.sources[key] = doc
        return self.sources[key]

    def surface(self, asset, mutable):
        if not mutable and asset in self.surfaces:
            return self.surfaces[asset]
        _check(re.fullmatch("[0-9a-f]{64}", asset))
        entry = self.archive.getinfo("assets/" + asset)
        _check(entry.file_size <= MAX_SOURCE_PIXELS * 5)
        png = self.archive.read(entry)
        _check(sha256(png).hexdigest() == asset)
        _check(png.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR"))
        width, height = struct.unpack_from(">II", png, 16)
        self.pixels = _pixel_count(self.pixels, width, height)
        image = cairo.ImageSurface.create_from_png(BytesIO(png))
        if not mutable:
            self.surfaces[asset] = image
        return image

    def item(self, data, offsets):
        cls = _TYPES[data["type"]]
        group = _group_fields(data)
        pos = _vector(data["pos"], 2)
        if cls is TableItem:
            rows = _sequence(data["cells"])
            _check(1 <= len(rows) <= LIMIT)
            cols = len(_sequence(rows[0]))
            _check(1 <= cols <= LIMIT)
            for row in rows:
                _check(len(_sequence(row)) == cols)
                for text in row:
                    _check(isinstance(text, str) and len(text) <= MAX_TEXT and
                           not any(c in text for c in "\0\r"))
                    text.encode("utf-8")
            styles = {}
            for name, size in (("fills", len(rows)*cols), ("horizontal", (len(rows)-1)*cols),
                               ("vertical", len(rows)*(cols-1))):
                if name != "fills":
                    widths = _sequence(data.get(name, []))
                    _check(len(widths) in (0, size))
                    styles[name] = tuple(_integer(value, 0, TABLE_MAX_WIDTH) for value in widths)
                    name += "_colors"
                colors = _sequence(data.get(name, []))
                _check(len(colors) in (0, size))
                styles[name] = tuple(_table_color(value) for value in colors)
            if data.get("crop") is not None:
                l, t, r, b = _vector(data["crop"], 4, 0, LIMIT)
                _check(l + 1e-6 <= r <= cols and t + 1e-6 <= b <= len(rows))
                styles["crop"] = (l, t, r, b)
            return TableItem(pos, _number(data["width"], 1e-12, 100),
                             _number(data["height"], 1e-12, 100), tuple(map(tuple, rows)),
                             border_width=_integer(data.get("border_width", 1), 0, TABLE_MAX_WIDTH),
                             border_ink=_table_color(data.get("border_ink")),
                             **group, **styles)
        if cls is TextItem:
            _check(data["align"] in ("left", "center", "right"))
            return TextItem(pos=pos, **group, **_text_fields(data), align=data["align"],
                            color=_color(data["color"]), spans=tuple(_spans(data)))
        if cls is CodeItem:
            _check(data["language"] in LANGUAGES and data["theme"] in ("match", "light", "dark"))
            _check(data["width"] is not None)
            item = CodeItem(pos=pos, **group, **_text_fields(data),
                            language=data["language"], theme=data["theme"],
                            indent_width=_integer(data["indent_width"], 1, 8),
                            **{k: _boolean(data[k]) for k in ("guides", "line_numbers", "wrap", "height_is_fixed")},
                            **{k: None if data[k] is None else _number(data[k], .01)
                               for k in ("manual_width", "max_height")})
            if "scroll" in data:
                offsets[item.key] = _number(data["scroll"], 0, 1e10)
            return item
        if cls in (ShapeItem, LineItem):
            args = dict(pos=pos, **group, rgb=_vector(data["rgb"], 3, 0, 1),
                        line=_number(data["line"], 1e-9, 100), opacity=_number(data["opacity"], 0, 1))
            if cls is LineItem:
                _check(data["style"] in STYLES)
                return LineItem(**args, style=data["style"], vector=_vector(data["vector"], 2))
            _check(data["kind"] in SHAPES and data["outline_style"] in ("solid", "dotted"))
            crop = data.get("crop")
            if crop is not None:
                _check(data["kind"] in AXES)
                crop = _vector(crop, 4, 0, 1)
                l, t, r, b = crop
                _check(r-l >= 1e-9 and b-t >= 1e-9)
                ax, ay = (0, 1) if data["kind"] == "quadrant" else (.5, .5)
                _check(l <= ax <= r or t <= ay <= b)
            return ShapeItem(**args, kind=data["kind"], outline_style=data["outline_style"], crop=crop,
                             width=_number(data["width"], 1e-12, 100), height=_number(data["height"], 1e-12, 100),
                             fill=None if data["fill"] is None else _vector(data["fill"], 4, 0, 1),
                             angle=_number(data["angle"]), flip_x=_boolean(data["flip_x"]),
                             flip_y=_boolean(data["flip_y"]))
        image = self.surface(data["asset"], cls is not ImageItem)
        crop = data["crop"]
        if crop is not None:
            crop = tuple(_integer(n) for n in _sequence(crop))
            left, top, right, bottom = crop
            _check(left < right <= image.get_width() and top < bottom <= image.get_height())
        if cls is ImageItem:
            layout = {k: _boolean(data.get(k, False)) for k in ("flip_x", "flip_y")}
            layout["links"] = tuple(_image_links(data.get("links", [])))
        else:
            layout = {k: _number(data[k], 1) for k in ("layout_width", "layout_height")}
        return cls(image, pos, _number(data["width"], 1e-12, 100), crop=crop,
                   stretch_y=_number(data["stretch_y"], 1e-8), **group, **layout)

    def page(self, data):
        document = self.document(data["background"])
        number = _integer(data["number"], 0, document.count - 1)
        offsets = {}
        visible = self.content(data, offsets)
        operations = [visible] if visible.items or visible.ink else []
        for group in _sequence(data.get("parked", [])):
            edge, fraction, raw = group["edge"], group["fraction"], group["content"]
            # Parked groups are flat selections, never another page or history.
            _check(isinstance(raw, dict) and raw.keys() <= {"items", "ink", "order"})
            content = self.content(raw, offsets)
            _check_park(edge, fraction, content)
            operations.append(Park(frozenset(), edge, fraction, content))
        return document, number, operations, offsets

    def content(self, data, offsets):
        items = tuple(self.item(row, offsets) for row in _sequence(data["items"]))
        ink = tuple(_stroke(row) for row in _sequence(data["ink"]))
        frames = {}
        for members in (items, ink):
            for obj in members:
                if obj.group_id:
                    _check(frames.setdefault(obj.group_id, obj.group_clip) == obj.group_clip)
        order = ()
        if "order" in data:
            # Eraser strokes retain their ink indices but aren't selectable layers.
            indices = set(range(len(items)))
            indices.update(i for i, stroke in enumerate(ink, len(items)) if not stroke.eraser)
            values = _sequence(data["order"])
            _check(len(values) == len(indices))
            order = tuple(_integer(i) for i in values)
            _check(set(order) == indices)
        return PageAddition(items, ink, order)


def load_project(path):
    """Return page snapshots and the last displayed page. No browser or GTK UI needed."""
    try:
        with ZipFile(path) as archive:
            entries = archive.infolist()
            _check(len(entries) <= 2 * _MAX_PAGES and
                   len(set(archive.namelist())) == len(entries) and
                   all(f.compress_type in (ZIP_STORED, ZIP_DEFLATED) for f in entries) and
                   sum(f.file_size for f in entries) <= _MAX_ASSETS + _MAX_JSON)
            _check(archive.getinfo(_MANIFEST).file_size <= _MAX_JSON)
            data = json.loads(archive.read(_MANIFEST))
            if data["version"] not in (1, 2, 3, 4, 5, _VERSION):
                raise ValueError("This project needs a different version of Lessonboard.")
            pages = _sequence(data["pages"])
            _check(0 < len(pages) <= _MAX_PAGES)
            index = _integer(data["index"], 0, len(pages) - 1)
            reader = _Reader(archive)
            return [reader.page(page) for page in pages], index
    except (BadZipFile, zlib.error, RuntimeError, TypeError, KeyError, struct.error,
            UnicodeError, json.JSONDecodeError, cairo.Error, OverflowError) as error:
        raise ValueError("This Lessonboard project is damaged or incomplete.") from error
