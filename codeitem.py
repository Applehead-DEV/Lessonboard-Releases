"""Editable code block and its cached, zoom-independent page rendering."""
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from math import ceil, hypot, sqrt
from pathlib import Path
import re

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo

LANGUAGES = {
    "python3": "Python", "js": "JavaScript", "html": "HTML", "css": "CSS",
    "c": "C", "c-sharp": "C#", "plain": "Plain text",
}
MAX_SYNTAX_LINE = 4096
_RASTER_LIMIT = 20 * 1024 * 1024
_rasters = OrderedDict()
_raster_bytes = 0
_app_theme = "light"


def set_app_theme(theme):
    global _app_theme
    _app_theme = "dark" if theme == "dark" else "light"


def effective_theme(theme):
    return _app_theme if theme == "match" else theme


@lru_cache(maxsize=1)
def source_api():
    """Only load the optional native highlighter when a code block needs it."""
    try:
        gi.require_version("GtkSource", "4")
        from gi.repository import GtkSource
    except (ImportError, ValueError):
        return None
    return GtkSource


_BRACKETS = re.compile(r"[(){}\[\]]")
_BRACKET_COLORS = {
    "dark": ("#FFD166", "#C6A0FF", "#70C5FF"),
    "light": ("#925500", "#7737AE", "#006AA6"),
}


# Supplement GtkSource's built-ins with user-defined names. The lookaheads
# keep the delimiters available for independent bracket highlighting.
_NAME = r"(?<![\w$])(?:[^\W\d]|\$)[\w$]*"
_CALL = re.compile(_NAME + r"(?=[ \t]*\()")
_JS_FUNCTION = re.compile(
    _NAME + r"(?=[ \t]*(?:"
    r"(?:\?\.[ \t]*)?\("                       # call or method declaration
    r"|=[ \t]*(?:async[ \t]+)?(?:function\b"     # assigned function expression
    r"|(?:[\w$]+|\([^()\n]*\))[ \t]*=>)))"      # arrow function
)
_CS_METHOD = re.compile(_NAME + r"(?=[ \t]*(?:<[\w.,?\[\] \t]+>[ \t]*)?\()")
_FUNCTIONS = {"js": _JS_FUNCTION, "html": _JS_FUNCTION, "c-sharp": _CS_METHOD}


def _decorate_syntax(buf, start, end, tags):
    # GtkSource reports the region it just parsed, including changes to
    # multiline strings and comments. Leave prose and literals alone.
    for tag in tags:
        buf.remove_tag(tag, start, end)
    language = buf.get_language()
    if not language:
        return
    base = start.get_offset()
    text = start.get_text(end)
    for match in _BRACKETS.finditer(text):
        at = buf.get_iter_at_offset(base + match.start())
        if not in_code(buf, at):
            continue
        stop = at.copy()
        stop.forward_char()
        buf.apply_tag(tags["(){}[]".index(match[0]) // 2], at, stop)

    # CSS already identifies functions, including hyphenated names.
    lang = language.get_id()
    if lang == "css" or ("(" not in text and "=>" not in text and "function" not in text):
        return
    for match in _FUNCTIONS.get(lang, _CALL).finditer(text):
        at = buf.get_iter_at_offset(base + match.start())
        # Respect existing tokens such as "if (", "return (" and regexes.
        if not in_code(buf, at) or any(tag.props.foreground_set for tag in at.get_tags()):
            continue
        buf.apply_tag(tags[-1], at, buf.get_iter_at_offset(base + match.end()))


def in_code(buf, at):
    contexts = buf.get_context_classes_at_iter(at)
    return "no-spell-check" in contexts and "string" not in contexts and "comment" not in contexts


def configure_syntax(buf, theme, *, editing=False):
    scheme = style_scheme(theme)
    buf.set_style_scheme(scheme)
    table = buf.get_tag_table()
    tags = []
    for index, color in enumerate(_BRACKET_COLORS[effective_theme(theme)]):
        name = f"lessonboard-bracket-{index}"
        tag = table.lookup(name) or buf.create_tag(name)
        tag.props.foreground = color
        tags.append(tag)
    function = table.lookup("lessonboard-function") or buf.create_tag("lessonboard-function")
    style = scheme.get_style("def:function") if scheme else None
    if style:
        function.props.foreground = style.props.foreground
    else:
        function.props.foreground_rgba = tags[2].props.foreground_rgba
    tags.append(function)
    if editing:
        buf.connect("highlight-updated", _decorate_syntax, tags)
        buf.connect("apply-tag", _keep_function_fallback, function)
        buf.connect("notify::language", _clear_syntax, tags)
    return tags


def _keep_function_fallback(buf, tag, start, end, function):
    # The live lexer installs new styles *after* highlight-updated and
    # inserts each at low priority. Let native keywords like "if (" win.
    if function.get_priority():
        function.set_priority(0)


def _clear_syntax(buf, _property, tags):
    for tag in tags:
        buf.remove_tag(tag, *buf.get_bounds())


@lru_cache(maxsize=1)
def _scheme_manager():
    manager = source_api().StyleSchemeManager()
    manager.append_search_path(str(Path(__file__).resolve().parent / "styles"))
    return manager


def style_scheme(theme):
    if source_api():
        manager = _scheme_manager()
        mode = effective_theme(theme)
        fallback = "oblivion" if mode == "dark" else "classic"
        return manager.get_scheme(f"lessonboard-{mode}") or manager.get_scheme(fallback)
    return None


def _source_buffer(text, language, theme):
    source = source_api() if text and language != "plain" else None
    lang = source.LanguageManager.get_default().get_language(language) if source else None
    if not lang:
        return None
    buf = source.Buffer()
    buf.set_max_undo_levels(0)
    buf.syntax_tags = configure_syntax(buf, theme)
    buf.set_language(lang)
    buf.set_text(text)
    return buf


@lru_cache(maxsize=24)
def _syntax(text, language, theme):
    return _syntax_range(_source_buffer(text, language, theme), text, 0)


def _syntax_range(buf, text, offset):
    """Map GtkSource character ranges into byte ranges in this Pango layout."""
    attrs = Pango.AttrList()
    if buf is None:
        return attrs
    it = buf.get_iter_at_offset(offset)
    end = buf.get_iter_at_offset(offset + len(text))
    buf.ensure_highlight(it, end)
    # Seeking near the end can parse thousands of preceding lines. Only
    # decorate the rows requested by this page of the reader.
    _decorate_syntax(buf, it, end, buf.syntax_tags)
    byte_offset = 0
    while it.compare(end) < 0:
        run = []
        for tag in it.get_tags():
            props = tag.props
            if props.foreground_set:
                rgba = props.foreground_rgba
                run.append(Pango.attr_foreground_new(*(round(v * 65535) for v in
                                                       (rgba.red, rgba.green, rgba.blue))))
            if props.weight_set:
                run.append(Pango.attr_weight_new(props.weight))
            if props.style_set:
                run.append(Pango.attr_style_new(props.style))
        start = it.get_offset()
        it.forward_to_tag_toggle(None)
        stop = min(it.get_offset(), end.get_offset())
        next_byte = byte_offset + len(text[start - offset:stop - offset].encode())
        for attr in run:
            attr.start_index, attr.end_index = byte_offset, next_byte
            attrs.insert(attr)
        byte_offset = next_byte
    return attrs


def _text_layout(size):
    context = PangoCairo.FontMap.get_default().create_context()
    context.set_round_glyph_positions(False)
    options = cairo.FontOptions()
    options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    PangoCairo.context_set_font_options(context, options)
    layout = Pango.Layout.new(context)
    font = Pango.FontDescription()
    font.set_family("monospace")
    font.set_absolute_size(size * Pango.SCALE)
    layout.set_font_description(font)
    layout.set_auto_dir(False)
    return layout


@lru_cache(maxsize=32)
def _font_metrics(size):
    layout = _text_layout(size)
    layout.set_text("0", -1)
    return tuple(n / Pango.SCALE for n in layout.get_size())


@lru_cache(maxsize=16)
def _digits(text):
    return max(2, len(str(text.count("\n") + 1)))


def block_metrics(item):
    """Padding, gutter, character width and line height in fit-width pixels."""
    char_width, line_height = _font_metrics(item.size)
    digits = _digits(item.text) if item.line_numbers else 0
    return 8., digits * char_width + 8 if item.line_numbers else 0., char_width, line_height


@lru_cache(maxsize=32)
def _layout(text, size, width, indent_width, wrap):
    layout = _text_layout(size)
    layout.set_text(text, -1)
    char_width, _ = _font_metrics(size)
    interval = max(1, round(indent_width * char_width * Pango.SCALE))
    tabs = Pango.TabArray.new(2, False)
    for i in range(2):
        tabs.set_tab(i, Pango.TabAlign.LEFT, (i + 1) * interval)
    layout.set_tabs(tabs)
    if wrap:
        layout.set_width(max(1, round(width * Pango.SCALE)))
        layout.set_wrap(Pango.WrapMode.CHAR)
    return layout


class SnippetWidths:
    """Keep the longest logical line current without rereading the whole editor."""
    def __init__(self, text, tab_width):
        self.tab_width = tab_width
        self.lines = self._measure(text)
        self.longest = max(self.lines)

    def _measure(self, text):
        lines = re.split(r"\r\n|[\r\n\u2029]", text) if "\r" in text or "\u2029" in text else text.split("\n")
        return [self._columns(line) for line in lines]

    def _columns(self, line):
        sample = line[:MAX_SYNTAX_LINE]
        if sample.isascii():
            width = len(sample.expandtabs(self.tab_width))
        else:
            # Let Pango shape wide and combining characters with the drawing font.
            units = _layout(sample, 16, 0, self.tab_width, False).get_size()[0]
            width = units / (Pango.SCALE * _font_metrics(16)[0])
        return width + (len(line) - len(sample))

    def before_edit(self, start, end):
        # Include adjacent paragraphs: a change can split or join a CRLF.
        self.first = max(0, start.get_line() - 1)
        self.tail = max(0, len(self.lines) - end.get_line() - 2)

    def changed(self, buf):
        stop = buf.get_line_count() - self.tail
        start = buf.get_iter_at_line(self.first)
        end = buf.get_iter_at_line(stop - 1)
        if not end.ends_line():
            end.forward_to_line_end()
        rows = stop - self.first
        oversized = rows <= 3 and end.get_offset() - start.get_offset() > MAX_SYNTAX_LINE
        widths = [] if oversized else self._measure(start.get_text(end))
        if len(widths) != rows:
            # Use GTK's paragraph boundaries for incremental CR/LF edits, and
            # avoid copying an entire minified line on each keystroke.
            widths = [self._row_columns(buf, row) for row in range(self.first, stop)]
        old_stop = len(self.lines) - self.tail
        removed_widest = self.longest in self.lines[self.first:old_stop]
        self.lines[self.first:old_stop] = widths
        widest = max(widths)
        if removed_widest and widest < self.longest:
            self.longest = max(self.lines)
        else:
            self.longest = max(self.longest, widest)

    def _row_columns(self, buf, row):
        it = buf.get_iter_at_line(row)
        end = it.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        sample = it.copy()
        sample.forward_chars(min(end.get_offset() - it.get_offset(), MAX_SYNTAX_LINE))
        return self._columns(it.get_text(sample)) + (end.get_offset() - sample.get_offset())

    def fit(self, item):
        char_width, _ = _font_metrics(item.size)
        gutter = max(2, len(str(len(self.lines)))) * char_width + 8 if item.line_numbers else 0
        # Include a cell for the caret at the end of the longest line.
        natural = ceil(16 + gutter + (self.longest + 1) * char_width)
        available = max(1, (1 - item.pos[0]) * item.fit_width)
        if item.wrap and item.manual_width is not None:
            return min(available, item.manual_width)
        return min(available, max(item.manual_width or 80, natural))


@lru_cache(maxsize=24)
def _presentation(text, size, width, indent_width, wrap, language, theme):
    layout = _layout(text, size, width, indent_width, wrap).copy()
    layout.set_attributes(_syntax(text, language, theme))
    return layout, _rows(layout, text, indent_width)


def _rows(layout, text, indent_width, first_line=1, continuation=False):
    # Paragraph starts map Pango's visual rows back to source line numbers.
    starts, indents, byte_index = [], [], 0
    for line in text.split("\n"):
        starts.append(byte_index)
        byte_index += len(line.encode()) + 1
        leading = line[:len(line) - len(line.lstrip(" \t"))]
        indents.append(len(leading.expandtabs(indent_width)) // indent_width)
    rows = []
    it = layout.get_iter()
    while True:
        start = it.get_line_readonly().start_index
        index = bisect_right(starts, start) - 1
        top, bottom = it.get_line_yrange()
        numbered = start == starts[index] and not (continuation and index == 0)
        rows.append((index + first_line if numbered else None,
                     indents[index], top / Pango.SCALE, bottom / Pango.SCALE,
                     it.get_baseline() / Pango.SCALE, it.get_line_readonly()))
        if not it.next_line():
            break
    return rows


@lru_cache(maxsize=16)
def _preview(text, max_rows, max_cols, wrap):
    # The board displays only what fits on the page. Scan line boundaries in
    # the source string without slicing or shaping the potentially huge tail.
    lines = []
    pos = 0
    syntax = True
    for _ in range(max_rows):
        end = text.find("\n", pos)
        if end < 0:
            end = len(text)
        length = end - pos
        if length > MAX_SYNTAX_LINE:
            syntax = False
        # Keep ordinary lines intact for correct multi-line tokenization.
        # A pathological line is projected in plain text. The editor retains
        # its exact source, including everything beyond the right edge.
        budget = max_cols * max_rows if wrap else max_cols
        limit = max(MAX_SYNTAX_LINE, budget) if syntax else budget
        lines.append(text[pos:min(end, pos + limit)])
        if end == len(text) or (wrap and length > limit):
            break
        pos = end + 1
    return "\n".join(lines), syntax


@lru_cache(maxsize=256)
def _number(number, size):
    layout = _text_layout(size)
    layout.set_text(str(number), -1)
    return layout


def _remember_raster(key, surface):
    global _raster_bytes
    size = surface.get_stride() * surface.get_height()
    while _rasters and (_raster_bytes + size > _RASTER_LIMIT or len(_rasters) >= 96):
        _, old = _rasters.popitem(last=False)
        _raster_bytes -= old.get_stride() * old.get_height()
    _rasters[key] = surface
    _raster_bytes += size


@lru_cache(maxsize=3)
def code_reader(item, theme):
    return CodeReader(item, theme)


class CodePageIndex:
    """Share reading offsets between the scrollbar and the rendered pages."""
    def __init__(self, item):
        self.text = item.text.replace("\r\n", "\n").replace("\r", "\n").replace("\u2029", "\n")
        self.pages = []
        self.tops = [0.]
        _, _, char_width, line_height = block_metrics(item)
        width = item._body_width() if item.wrap else 0
        pos, number, continuation = 0, 1, False
        while pos <= len(self.text):
            start = pos
            text, pos, next_line = self._chunk(item, start, number, width)
            self.pages.append((start, len(text), number, continuation))
            lines = text.split("\n")
            # Ordinary monospace lines have a known height. Only shape text
            # that can wrap or use fallback fonts, without loading a highlighter.
            if text.isascii() and (not item.wrap or all(
                    len(line.expandtabs(item.indent_width)) * char_width <= width for line in lines)):
                height = len(lines) * line_height
            else:
                height = _layout(text, item.size, width, item.indent_width, item.wrap).get_size()[1] / Pango.SCALE
            self.tops.append(self.tops[-1] + height)
            continuation = next_line == number
            number = next_line

    def clamp(self, offset, height):
        return max(0., min(offset, self.tops[-1] - height))

    def _chunk(self, item, start, number, width):
        pos = start
        next_line = number
        parts = []
        while len(parts) < 32:
            limit = pos + MAX_SYNTAX_LINE
            end = self.text.find("\n", pos, limit + 1)
            if end < 0 and limit < len(self.text):
                # A giant logical line gets its own bounded layout. Split at a
                # real display-row boundary so even its wrapped tail is reachable.
                if parts:
                    break
                part = self.text[pos:limit]
                if item.wrap:
                    sample = _layout(part, item.size, width, item.indent_width, True)
                    last = sample.get_line_readonly(sample.get_line_count() - 1)
                    if last.start_index:
                        part = part.encode()[:last.start_index].decode()
                    parts.append(part)
                    pos += len(part)
                    break
                end = self.text.find("\n", limit)
                parts.append(part)
            else:
                parts.append(self.text[pos:end if end >= 0 else len(self.text)])
            pos = len(self.text) + 1 if end < 0 else end + 1
            next_line += 1
            if pos > len(self.text) or pos - start >= MAX_SYNTAX_LINE:
                break
        text = "\n".join(parts)
        return text, pos, next_line


class CodeReader:
    """Keep glyphs and syntax styles only for recently visited source windows."""
    def __init__(self, item, theme):
        self.item = item
        index = item.read_index
        self.text = index.text
        long_line = any(len(line) > MAX_SYNTAX_LINE for line in self.text.split("\n"))
        self.buffer = None if long_line else _source_buffer(self.text, item.language, theme)
        self.starts = index.pages
        self.tops = index.tops
        self.layouts = OrderedDict()
        self.token = object()

    def _page(self, index):
        if index in self.layouts:
            self.layouts.move_to_end(index)
            return self.layouts[index]
        item = self.item
        start, length, number, continuation = self.starts[index]
        text = self.text[start:start + length]
        width = item._body_width() if item.wrap else 0
        layout = _layout(text, item.size, width, item.indent_width, item.wrap).copy()
        layout.set_attributes(_syntax_range(self.buffer, text, start))
        rows = _rows(layout, text, item.indent_width, number, continuation)
        self.layouts[index] = layout, rows
        if len(self.layouts) > 8:
            self.layouts.popitem(last=False)
        return layout, rows

    def clamp(self, offset, height):
        return self.item.read_index.clamp(offset, height)

    def location(self, x, y):
        """Map a displayed point back to a GtkTextBuffer line and character."""
        y = self.clamp(y, 1.)
        index = max(0, bisect_right(self.tops, y) - 1)
        layout, _ = self._page(index)
        _, byte, trailing = layout.xy_to_index(int(max(0., x) * Pango.SCALE),
                                               int((y - self.tops[index]) * Pango.SCALE))
        text = layout.get_text()
        count = len(text.encode()[:byte].decode()) + trailing
        prefix = text[:count]
        start, _, number, continuation = self.starts[index]
        rows = prefix.count("\n")
        column = len(prefix) - prefix.rfind("\n") - 1
        if continuation and not rows:
            column += start - self.text.rfind("\n", 0, start) - 1
        return number - 1 + rows, column

    def visible(self, offset, height):
        index = max(0, bisect_right(self.tops, offset) - 1)
        while index + 1 < len(self.tops) and self.tops[index] < offset + height:
            layout, rows = self._page(index)
            yield self.tops[index] - offset, rows
            index += 1


@dataclass(frozen=True, eq=False)
class CodeItem:
    text: str
    pos: tuple
    fit_width: float
    width: float = 400.
    size: float = 18.
    language: str = "python3"
    theme: str = "match"
    line_numbers: bool = True
    wrap: bool = False
    indent_width: int = 4
    guides: bool = True
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    manual_width: float | None = None
    max_height: float | None = None
    height_is_fixed: bool = False

    @cached_property
    def read_index(self):
        return CodePageIndex(self)

    def copy_at(self, pos, scale):
        return replace(self, pos=pos, fit_width=self.fit_width / scale, key=object())

    def _body_width(self):
        pad, gutter, _, _ = block_metrics(self)
        return max(1., self.width - 2 * pad - gutter)

    def viewport_height(self, geometry):
        """Height limit in fit-width pixels, shared by the editor and the board."""
        pad, _, _, line_height = block_metrics(self)
        factor = geometry[2] / self.fit_width
        room = (1 - max(0., self.pos[1])) * geometry[3] / factor
        # Leave some travel below a newly placed block even on a full-page paste.
        limit = .75 * room if self.max_height is None else self.max_height
        return max(2 * pad + line_height, min(limit, room))

    def resize_vertical(self, edge, dy, geometry, rect):
        _, page_y, page_width, page_height = geometry
        _, top, _, height = rect
        bottom = top + height
        factor = page_width / self.fit_width
        pad, _, _, row = block_metrics(self)
        minimum = (2 * pad + row) * factor
        if edge == "n":
            top = max(page_y, min(top + dy, bottom - minimum))
        else:
            bottom = min(page_y + page_height, max(bottom + dy, top + minimum))
        if abs(bottom - top - height) < .001:
            return self
        return replace(self, pos=(self.pos[0], (top - page_y) / page_height),
                       max_height=(bottom - top) / factor, height_is_fixed=True)

    def _projection(self, geometry):
        pad, _, char_width, line_height = block_metrics(self)
        available = self.viewport_height(geometry)
        max_rows = max(1, ceil((available - 2*pad) / line_height) + 1)
        max_cols = max(8, ceil(self._body_width() / char_width) + 4)
        text, syntax = _preview(self.text, max_rows, max_cols, self.wrap)
        if self.height_is_fixed:
            return text, syntax, available
        layout_width = self._body_width() if self.wrap else 0
        layout = _layout(text, self.size, layout_width, self.indent_width, self.wrap)
        height = min(available, layout.get_size()[1] / Pango.SCALE + 2*pad)
        return text, syntax, height

    def extent(self, geometry):
        _, _, height = self._projection(geometry)
        factor = geometry[2] / self.fit_width
        return self.width * factor, height * factor

    def rect(self, geometry):
        ox, oy, w, h = geometry
        return ox + self.pos[0]*w, oy + self.pos[1]*h, *self.extent(geometry)

    def clamp(self, pos, geometry):
        free = tuple(1 - extent / total for extent, total in zip(self.extent(geometry), geometry[2:]))
        return tuple(max(min(0., room), min(value, max(0., room))) for value, room in zip(pos, free))

    def contains(self, x, y, geometry):
        left, top, w, h = self.rect(geometry)
        return left - 3 <= x <= left + w + 3 and top - 3 <= y <= top + h + 3

    def overflows(self, geometry, viewport):
        text, _, _ = self._projection(geometry)
        if text != self.text:
            return True
        layout = _layout(text, self.size, self._body_width() if self.wrap else 0,
                         self.indent_width, self.wrap)
        return layout.get_size()[1] / Pango.SCALE > viewport + .01

    def paint(self, cr, geometry, *, scaling_preview=False, reflow_preview=False, reading=None, reader=None):
        ox, oy, pw, ph = geometry
        x, y = ox + self.pos[0]*pw, oy + self.pos[1]*ph
        factor = pw / self.fit_width
        left, top, right, bottom = cr.clip_extents()
        if (x >= min(right, ox+pw) or x + self.width*factor <= max(left, ox)
                or y >= min(bottom, oy+ph) or top >= oy+ph):
            return
        text, syntax, height = self._projection(geometry)
        if y + height*factor <= max(top, oy):
            return
        cr.save()
        cr.new_path()
        cr.rectangle(*geometry)
        cr.clip()
        cr.translate(x, y)
        cr.scale(factor, factor)
        theme = effective_theme(self.theme)
        if reading:
            reader = reader or code_reader(self, theme)
            position, inset, viewport = reading
            reading = reader.clamp(position, viewport), inset, viewport
        if reflow_preview:
            # Side handles rewrap at every width. Draw the visible rows once
            # instead of allocating and caching a surface for every pixel.
            self._paint_body(cr, text, syntax, height, theme, reader, reading)
            cr.restore()
            return
        # Key raster resolution to a small set of steps: panning costs one
        # blit and nearby pinch factors can reuse the same glyph rendering.
        dx, dy = cr.user_to_device_distance(1, 0)
        device_scale = cr.get_target().get_device_scale()[0]
        resolution = max(.125, round(hypot(dx, dy) * device_scale * 8) / 8)
        if scaling_preview:
            # One bounded raster at the starting zoom for the entire gesture.
            resolution = min(factor * device_scale, 4095 / self.width, 4095 / height,
                             sqrt(500_000 / (self.width * height)))
        rw, rh = ceil(self.width * resolution), ceil(height * resolution)
        if 0 < rw <= 4096 and 0 < rh <= 4096 and rw * rh <= 512_000:
            key = (text, self.language if syntax else "plain", theme, self.width, self.size,
                   self.indent_width, self.wrap, self.guides, block_metrics(self)[1], height, resolution,
                   reader.token if reader else None, reading)
            surface = _rasters.get(key)
            if surface is None:
                surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, rw, rh)
                surface.set_device_scale(resolution, resolution)
                self._paint_body(cairo.Context(surface), text, syntax, height, theme, reader, reading)
                _remember_raster(key, surface)
            else:
                _rasters.move_to_end(key)
            cr.rectangle(0, 0, self.width, height)
            cr.clip()
            cr.set_source_surface(surface)
            cr.paint()
        else:
            self._paint_body(cr, text, syntax, height, theme, reader, reading)
        cr.restore()

    def _paint_body(self, cr, text, syntax, height, theme, reader=None, reading=None):
        dark = theme == "dark"
        pad, gutter, char_width, _ = block_metrics(self)
        body = self._body_width()
        cr.rectangle(0, 0, self.width, height)
        cr.clip_preserve()
        cr.set_source_rgb(*((.18, .20, .21) if dark else (1., 1., 1.)))
        cr.fill_preserve()
        cr.set_source_rgb(*((.37, .41, .44) if dark else (.78, .80, .82)))
        cr.set_line_width(1.5)
        cr.stroke()
        cr.translate(pad + gutter, pad)
        content_height = max(1., height - 2 * pad)
        cr.rectangle(-gutter, 0, body + gutter, content_height)
        cr.clip()
        if reader:
            scroll, inset, viewport = reading
            cr.translate(0, inset)
            for y, rows in reader.visible(scroll, viewport):
                cr.save()
                cr.translate(0, y)
                self._paint_rows(cr, rows, dark, body, char_width)
                cr.restore()
        else:
            layout, rows = _presentation(text, self.size, body if self.wrap else 0, self.indent_width,
                                         self.wrap, self.language if syntax else "plain", theme)
            self._paint_rows(cr, rows, dark, body, char_width)

    def _paint_rows(self, cr, rows, dark, body, char_width):
        _, clip_top, _, clip_bottom = cr.clip_extents()
        first = bisect_right(rows, clip_top, key=lambda row: row[3])
        last = bisect_left(rows, clip_bottom, key=lambda row: row[2])
        visible = rows[first:last]
        if self.line_numbers:
            cr.set_source_rgb(*((.66, .70, .72) if dark else (.35, .39, .43)))
            for number, _, _, _, baseline, _ in visible:
                if number is not None:
                    numbers = _number(number, self.size)
                    cr.move_to(-8 - numbers.get_size()[0] / Pango.SCALE,
                               baseline - numbers.get_baseline() / Pango.SCALE)
                    PangoCairo.show_layout(cr, numbers)
        cr.rectangle(0, clip_top, body, clip_bottom - clip_top)
        cr.clip()
        if self.guides:
            cr.set_source_rgba(*((1., 1., 1.) if dark else (0., 0., 0.)), .16)
            cr.set_line_width(1)
            spacing = self.indent_width * char_width
            for _, levels, top, bottom, _, _ in visible:
                for level in range(min(levels, int(body / spacing) + 1)):
                    left = .5 + level * spacing
                    cr.move_to(left, top)
                    cr.line_to(left, bottom)
            cr.stroke()
        cr.set_source_rgb(*((.83, .84, .81) if dark else (.12, .14, .16)))
        for _, _, _, _, baseline, line in visible:
            cr.move_to(0, baseline)
            PangoCairo.show_layout_line(cr, line)
