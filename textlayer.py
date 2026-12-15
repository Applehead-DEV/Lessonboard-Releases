"""Rich-text layout and manipulation in page coordinates."""
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import isfinite

import cairo
import gi

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo

# Shape in a fixed em size so uniform scaling cannot introduce different word
# breaks through Pango's fixed-point rounding.
_LAYOUT_SIZE = 24.0

@dataclass(frozen=True)
class Span:
    start: int
    end: int
    bold: bool = False
    italic: bool = False
    underline: bool = False
    color: str | None = None
    size: float | None = None
    link: str | None = None


def _rgb(color):
    if len(color) not in (7, 9) or not color.startswith("#"):
        raise ValueError("Expected an RGB or RGBA color")
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def _attributes(text, spans, scale):
    attrs = Pango.AttrList()
    # Gtk.TextBuffer counts Unicode characters; Pango counts UTF-8 bytes.
    last_char = last_byte = 0
    for span in spans:
        if not last_char <= span.start < span.end <= len(text):
            raise ValueError("Text style runs must be ordered, non-overlapping character ranges")
        start = last_byte + len(text[last_char:span.start].encode())
        end = start + len(text[span.start:span.end].encode())
        run = []
        if span.bold:
            run.append(Pango.attr_weight_new(Pango.Weight.BOLD))
        if span.italic:
            run.append(Pango.attr_style_new(Pango.Style.ITALIC))
        if span.underline or span.link:
            run.append(Pango.attr_underline_new(Pango.Underline.SINGLE))
        color = span.color or ("#247bc4" if span.link else None)
        if color:
            alpha = int(color[7:] or "ff", 16)
            run.append(Pango.attr_foreground_alpha_new(max(1, alpha * 257)))
            run.append(Pango.attr_foreground_new(*(c * 257 for c in _rgb(color))))
        if span.size is not None:
            if not isfinite(span.size) or span.size <= 0:
                raise ValueError("Expected a positive font size")
            run.append(Pango.attr_size_new_absolute(round(span.size / scale * Pango.SCALE)))
        for attr in run:
            attr.start_index, attr.end_index = start, end
            attrs.insert(attr)
        last_char, last_byte = span.end, end
    return attrs


@lru_cache(maxsize=96)
def _shape(text, size, fit_width, width=None, align="left", spans=()):
    scale = size / _LAYOUT_SIZE
    context = PangoCairo.FontMap.get_default().create_context()
    context.set_round_glyph_positions(False)
    options = cairo.FontOptions()
    options.set_hint_metrics(cairo.HINT_METRICS_OFF)
    PangoCairo.context_set_font_options(context, options)
    layout = Pango.Layout.new(context)
    font = Pango.FontDescription()
    font.set_family("JetBrains Mono,JetBrainsMono Nerd Font,monospace")
    font.set_absolute_size(_LAYOUT_SIZE * Pango.SCALE)
    layout.set_font_description(font)
    layout.set_text(text, -1)
    if spans:
        layout.set_attributes(_attributes(text, spans, scale))
    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
    if width is not None:
        # Use physical left/right alignment for every paragraph, including RTL.
        layout.set_auto_dir(False)
        layout.set_alignment({"left": Pango.Alignment.LEFT, "center": Pango.Alignment.CENTER,
                              "right": Pango.Alignment.RIGHT}[align])
        layout.set_width(max(1, round(width / scale * Pango.SCALE)))
    elif layout.get_size()[0] > fit_width / scale * Pango.SCALE:
        layout.set_width(max(1, round(fit_width / scale * Pango.SCALE)))
    ink, logical = layout.get_extents()
    left = 0 if width is not None else min(ink.x, logical.x) / Pango.SCALE
    top = min(ink.y, logical.y) / Pango.SCALE
    right = max(ink.x + ink.width, logical.x + logical.width) / Pango.SCALE
    bottom = max(ink.y + ink.height, logical.y + logical.height) / Pango.SCALE
    return layout, left, top, width if width is not None else (right - left) * scale, (bottom - top) * scale


@dataclass(frozen=True, eq=False)
class TextItem:
    text: str
    color: str
    size: float
    pos: tuple
    fit_width: float
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    width: float | None = None
    align: str = "left"
    spans: tuple = ()

    def copy_at(self, pos, scale):
        return replace(self, key=object(), pos=pos, fit_width=self.fit_width / scale)

    def layout(self):
        return _shape(self.text, self.size, self.fit_width, self.width, self.align, self.spans)

    def extent(self, geometry):
        _, _, _, width, height = self.layout()
        scale = geometry[2] / self.fit_width
        return width * scale, height * scale

    def rect(self, geometry):
        ox, oy, w, h = geometry
        return ox + self.pos[0] * w, oy + self.pos[1] * h, *self.extent(geometry)

    def clamp(self, pos, geometry):
        width, height = self.extent(geometry)
        def constrain(value, free_space):
            # An oversized annotation can slide to expose either end.
            return max(min(0., free_space), min(value, max(0., free_space)))
        return (constrain(pos[0], 1 - width / geometry[2]),
                constrain(pos[1], 1 - height / geometry[3]))

    def contains(self, x, y, geometry):
        left, top, width, height = self.rect(geometry)
        return left - 3 <= x <= left + width + 3 and top - 3 <= y <= top + height + 3

    def link_at(self, x, y, geometry):
        if not any(span.link for span in self.spans):
            return None
        layout, left, top, _, _ = self.layout()
        ox, oy, w, h = geometry
        scale = w / self.fit_width * self.size / _LAYOUT_SIZE
        inside, index, _ = layout.xy_to_index(
            round(((x - ox - w * self.pos[0]) / scale + left) * Pango.SCALE),
            round(((y - oy - h * self.pos[1]) / scale + top) * Pango.SCALE))
        if inside:
            # Pango returns a UTF-8 cluster offset, even for the right half
            # of a glyph. Use that glyph rather than the nearest caret.
            char = len(self.text.encode()[:index].decode())
            return next((s.link for s in self.spans if s.start <= char < s.end), None)
        return None

    def paint(self, cr, geometry):
        ox, oy, w, h = geometry
        layout, left, top, _, _ = self.layout()
        cr.save()
        cr.rectangle(ox, oy, w, h)
        cr.clip()
        cr.translate(ox + w * self.pos[0], oy + h * self.pos[1])
        scale = w / self.fit_width * self.size / _LAYOUT_SIZE
        cr.scale(scale, scale)
        cr.move_to(-left, -top)
        cr.set_source_rgba(*(c / 255 for c in _rgb(self.color)), int(self.color[7:] or "ff", 16) / 255)
        PangoCairo.show_layout(cr, layout)
        cr.restore()


def handles(rect, sides=True, vertical=False):
    x, y, w, h = rect
    points = (("nw", x, y), ("ne", x + w, y), ("sw", x, y + h), ("se", x + w, y + h))
    if sides:
        points += (("w", x, y + h / 2), ("e", x + w, y + h / 2))
    if vertical:
        points += (("n", x + w / 2, y), ("s", x + w / 2, y + h))
    return points


def handle_at(rect, x, y, sides=True, radius=7, *, vertical=False):
    nearby = [(abs(x - hx) + abs(y - hy), kind) for kind, hx, hy in handles(rect, sides, vertical)
              if abs(x - hx) <= radius and abs(y - hy) <= radius]
    return min(nearby)[1] if nearby else None


TEXT_CURSORS = {"w": "ew-resize", "e": "ew-resize", "nw": "nwse-resize", "se": "nwse-resize",
                "ne": "nesw-resize", "sw": "nesw-resize", "body": "move"}


def edit_frame_action(rect, x, y, radius=7):
    handle = handle_at(rect, x, y, radius=radius)
    if handle:
        return handle
    left, top, width, height = rect
    right, bottom = left + width, top + height
    if left - 3 <= x <= right + 3 and top - 3 <= y <= bottom + 3:
        if min(abs(x-left), abs(x-right), abs(y-top), abs(y-bottom)) <= 3:
            return "body"
    return None


def paint_selection(cr, rect, sides=True, *, vertical=False, handle_size=7):
    x, y, w, h = rect
    cr.save()
    cr.set_source_rgb(1, 1, 1)
    cr.set_line_width(3)
    cr.rectangle(x, y, w, h)
    cr.stroke_preserve()
    cr.set_source_rgb(.12, .40, .78)
    cr.set_line_width(1.4)
    cr.stroke()
    for _, hx, hy in handles(rect, sides, vertical):
        cr.rectangle(hx - handle_size/2, hy - handle_size/2, handle_size, handle_size)
        cr.set_source_rgb(1, 1, 1)
        cr.fill_preserve()
        cr.set_source_rgb(.12, .40, .78)
        cr.stroke()
    cr.restore()


@dataclass
class TextDrag:
    item: TextItem | None
    pos: tuple
    origin: tuple
    action: str
    moving: bool = False
    preview: TextItem | None = None

    def transformed(self, dx, dy, geometry, *, preview=False):
        item = self.item
        ox, oy, pw, ph = geometry
        if self.action == "body":
            pos = (item.pos[0] + dx / pw, item.pos[1] + dy / ph)
            return replace(item, pos=pos if preview else item.clamp(pos, geometry))

        x, y, width, height = item.rect(geometry)
        west, north = "w" in self.action, "n" in self.action
        scale = pw / item.fit_width
        dw = -dx if west else dx
        max_width = max(1, x + width - ox if west else ox + pw - x)
        if self.action in ("w", "e"):
            new_width = min(max_width, max(min(28 * scale, max_width), width + dw))
            if abs(new_width - width) < 1e-8:
                return item
            updated = replace(item, width=new_width / scale)
        else:
            # Project the pointer onto the box diagonal and hold the opposite corner.
            dh = -dy if north else dy
            factor = 1 + (dw * width + dh * height) / max(1, width**2 + height**2)
            sizes = [item.size] + [s.size for s in item.spans if s.size is not None]
            minimum = min(1, 6 / min(sizes))
            available_height = y + height - oy if north else oy + ph - y
            maximum = max(1, min(240 / max(sizes), max_width / max(width, .01),
                                 available_height / max(height, .01)))
            factor = max(minimum, min(maximum, factor))
            if abs(factor - 1) < 1e-10:
                return item
            spans = tuple(replace(s, size=s.size * factor) if s.size is not None else s
                          for s in item.spans)
            updated = replace(item, size=item.size * factor, width=width / scale * factor, spans=spans)
        new_width, new_height = updated.extent(geometry)
        pos = ((x - ox + (width - new_width if west else 0)) / pw,
               (y - oy + (height - new_height if north else 0)) / ph)
        return replace(updated, pos=updated.clamp(pos, geometry))
