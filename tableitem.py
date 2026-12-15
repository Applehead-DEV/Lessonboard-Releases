"""One page object per table. All dimensions scale with page width."""
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import ceil, floor
import re

import cairo
import gi
gi.require_version('Pango', '1.0')
gi.require_version('PangoCairo', '1.0')
from gi.repository import Pango, PangoCairo

from codeitem import effective_theme
from preferences import MAX_TABLE_WIDTH as MAX_WIDTH, TABLE_LIMIT as LIMIT

MAX_TEXT = 256
_UNCHANGED = object()


@lru_cache(maxsize=256)
def _rgba(color):
    channels = bytes.fromhex(color[1:] if len(color) == 9 else color[1:] + "ff")
    return tuple(channel / 255 for channel in channels)


@lru_cache(maxsize=256)
def _text_style(color):
    # Choose text against the usual white page. If a darker backdrop could
    # hide that text, outline the letters while keeping the cell transparent.
    r, g, b, alpha = _rgba(color)

    def luminance(page):
        def linear(channel):
            c = channel*alpha + page*(1-alpha)
            return c / 12.92 if c <= .04045 else ((c+.055)/1.055) ** 2.4
        return .2126*linear(r) + .7152*linear(g) + .0722*linear(b)

    if (luminance(1) + .05)**2 < .0525:
        return "#ffffff", False
    return "#000000", alpha < 1 and luminance(0) < .175


def _grid_color():
    return "#95abbb" if effective_theme("match") == "dark" else "#526e69"


def _width(value):
    if value is None:
        return 1
    if type(value) is not int or not 0 <= value <= MAX_WIDTH:
        raise ValueError("Invalid table line width")
    return value


@dataclass(frozen=True, eq=False)
class TableItem:
    pos: tuple
    width: float
    height: float
    cells: tuple
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    # Flat, row-major arrays. Empty means every cell/edge uses the default.
    fills: tuple = ()
    horizontal: tuple = ()  # (rows - 1) x cols, one shared segment per pair
    vertical: tuple = ()    # rows x (cols - 1)
    border_width: int = 1
    horizontal_colors: tuple = ()
    vertical_colors: tuple = ()
    border_ink: str | None = None
    # Left, top, right, bottom in cell units. pos anchors the visible frame,
    # while width and height always describe the entire editable table.
    crop: tuple | None = None

    @classmethod
    def at_point(cls, point, geometry, rows, cols, cell_size=None):
        ox, oy, w, h = geometry
        if cell_size:
            # Keep the user's cell proportions when changing orientation or
            # adding rows. Fit this insertion without overwriting the preference.
            cw, ch = cell_size
            width, height = cw * cols * w, ch * rows * w
            scale = min(1., w/width, h/height)
            width, height = width*scale, height*scale
        else:
            cw = min(.125 * w, .88 * w / cols, .85 * h / rows * 2.7)
            width, height = cw * cols, cw / 2.7 * rows
        x = min(w-width, max(0, point[0]-ox-width/2))
        y = min(h-height, max(0, point[1]-oy-height/2))
        return cls((x/w, y/h), width/w, height/w, (('',) * cols,) * rows)

    def copy_at(self, pos, scale):
        return replace(self, key=object(), pos=pos, width=self.width*scale, height=self.height*scale)

    @property
    def source_box(self):
        return self.crop or (0, 0, len(self.cells[0]), len(self.cells))

    def visible_cells(self):
        left, top, right, bottom = self.source_box
        return floor(top), floor(left), ceil(bottom)-1, ceil(right)-1

    def rect(self, geometry):
        x, y, w, h = geometry
        left, top, right, bottom = self.source_box
        return (x+self.pos[0]*w, y+self.pos[1]*h, self.width*w*(right-left)/len(self.cells[0]),
                self.height*w*(bottom-top)/len(self.cells))

    def cell_rect(self, geometry, row, col):
        x, y, w, h = self.rect(geometry)
        left, top, right, bottom = self.source_box
        cw, ch = w/(right-left), h/(bottom-top)
        return (x+(max(left, col)-left)*cw, y+(max(top, row)-top)*ch,
                max(0, min(right, col+1)-max(left, col))*cw,
                max(0, min(bottom, row+1)-max(top, row))*ch)

    def handle_radius(self, geometry, x, y, radius):
        # Leave the center of small or partially cropped edge cells tappable.
        if self.contains(x, y, geometry):
            _, _, w, h = self.cell_rect(geometry, *self.cell_at((x, y), geometry))
            return min(radius, .35*min(w, h))
        return radius

    def crop_edge(self, geometry, edge, dx, dy):
        ox, oy, pw, ph = geometry
        x, y, w, h = self.rect(geometry)
        box = list(self.source_box)
        i = "wnes".index(edge)
        horizontal = edge in ("w", "e")
        if horizontal:
            delta, size, origin, limit, count = dx, w, x-ox, pw, len(self.cells[0])
            unit = self.width*pw/count
        else:
            delta, size, origin, limit, count = dy, h, y-oy, ph, len(self.cells)
            unit = self.height*pw/count
        # Keep the opposite edge fixed. Snap near a grid line so a hidden
        # row or column can't leave a sliver that still accepts keystrokes.
        value = box[i] + delta/unit
        if abs(value-round(value))*unit <= min(4, unit*.12) and delta:
            value = round(value)
        minimum = min(size, 8) / unit
        if i < 2:
            value = min(box[i+2]-minimum, max(0, box[i]-max(0, origin)/unit, value))
        else:
            value = max(box[i-2]+minimum, min(count, box[i]+max(0, limit-origin-size)/unit, value))
        if abs(value-round(value)) < 1e-9:
            value = round(value)
        if abs(value-box[i]) < 1e-9:
            return self
        pos = list(self.pos)
        if i < 2:
            pos[i] += (value-box[i])*unit/limit
        box[i] = value
        crop = None if box == [0, 0, len(self.cells[0]), len(self.cells)] else tuple(box)
        return replace(self, pos=tuple(pos), crop=crop)

    def contains(self, x, y, geometry):
        left, top, w, h = self.rect(geometry)
        return left <= x <= left+w and top <= y <= top+h

    def cell_at(self, point, geometry):
        x, y, w, h = self.rect(geometry)
        left, top, right, bottom = self.source_box
        r0, c0, r1, c1 = self.visible_cells()
        return (max(r0, min(r1, floor(top+(point[1]-y)*(bottom-top)/h))),
                max(c0, min(c1, floor(left+(point[0]-x)*(right-left)/w))))

    def edited(self, row, col, text):
        if text == self.cells[row][col]:
            return self
        cells = list(self.cells)
        cells[row] = cells[row][:col] + (text,) + cells[row][col+1:]
        return replace(self, cells=tuple(cells))

    def background(self, row, col):
        if self.fills:
            color = self.fills[row*len(self.cells[0])+col]
            if color is not None:
                return color
        header = row == 0 and len(self.cells) > 1
        if effective_theme("match") == "dark":
            return "#245454" if header else "#263544"
        return "#c6e7db" if header else "#f1f6f4"

    def foreground(self, row, col):
        return _text_style(self.background(row, col))[0]

    def _edge_value(self, row, col, horizontal, vertical, default):
        rows, cols = len(self.cells), len(self.cells[0])
        values = []
        for r in (row-1, row):
            if 0 <= r < rows-1:
                values.append(horizontal[r*cols+col] if horizontal else default)
        for c in (col-1, col):
            if 0 <= c < cols-1:
                values.append(vertical[row*(cols-1)+c] if vertical else default)
        return max(values, key=values.count, default=default)

    def line_size(self, row, col):
        return self._edge_value(row, col, self.horizontal, self.vertical, 1)

    def line_color(self, row, col):
        return self._edge_value(row, col, self.horizontal_colors, self.vertical_colors, None) or _grid_color()

    def border_size(self):
        return self.border_width

    def border_color(self):
        return self.border_ink or _grid_color()

    def styled(self, region, *, fill=_UNCHANGED, line_width=_UNCHANGED, border_width=_UNCHANGED,
               line_color=_UNCHANGED, border_color=_UNCHANGED):
        """Change an inclusive rectangle, preserving identity and unrelated styling."""
        rows, cols = len(self.cells), len(self.cells[0])
        top, left, bottom, right = region if region is not None else (0, 0, rows-1, cols-1)
        if not (0 <= top <= bottom < rows and 0 <= left <= right < cols):
            raise ValueError("Invalid cell selection")
        changes = {}

        def patch(name, width, height, start, end, first, last, value, default):
            values = getattr(self, name)
            updated = list(values) if values else [default] * (width * height)
            for r in range(max(0, start), min(end+1, height)):
                for c in range(max(0, first), min(last+1, width)):
                    updated[r*width+c] = value
            result = tuple(updated) if any(x != default for x in updated) else ()
            if result != values:
                changes[name] = result

        for color in (fill, line_color, border_color):
            if color is not _UNCHANGED and color is not None and not re.fullmatch(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?", color):
                raise ValueError("Invalid table color")
        if fill is not _UNCHANGED:
            patch("fills", cols, rows, top, bottom, left, right, fill, None)
        if line_color is not _UNCHANGED:
            patch("horizontal_colors", cols, rows-1, top-1, bottom, left, right, line_color, None)
            patch("vertical_colors", cols-1, rows, top, bottom, left-1, right, line_color, None)
        if border_color is not _UNCHANGED and border_color != self.border_ink:
            changes["border_ink"] = border_color
        if line_width is not _UNCHANGED:
            size = _width(line_width)
            patch("horizontal", cols, rows-1, top-1, bottom, left, right, size, 1)
            patch("vertical", cols-1, rows, top, bottom, left-1, right, size, 1)
        if border_width is not _UNCHANGED:
            size = _width(border_width)
            if size != self.border_width:
                changes["border_width"] = size
        return replace(self, **changes) if changes else self

    def _paint_grid(self, cr, cw, ch, unit):
        rows, cols = len(self.cells), len(self.cells[0])
        # Batch equal widths and colors. Every segment is drawn exactly once, including
        # edges between a selected range and the rest of the table.
        paths = {}
        for r in range(rows-1):
            for c in range(cols):
                index = r*cols+c
                width = self.horizontal[index] if self.horizontal else 1
                if width:
                    color = self.horizontal_colors[index] if self.horizontal_colors else None
                    paths.setdefault((width, color), []).append((c*cw, (r+1)*ch, cw, 0))
        for r in range(rows):
            for c in range(cols-1):
                index = r*(cols-1)+c
                width = self.vertical[index] if self.vertical else 1
                if width:
                    color = self.vertical_colors[index] if self.vertical_colors else None
                    paths.setdefault((width, color), []).append(((c+1)*cw, r*ch, 0, ch))
        for (width, color), segments in paths.items():
            cr.set_source_rgba(*_rgba(color or _grid_color()))
            cr.set_line_width(width*unit)
            for x, y, dx, dy in segments:
                cr.move_to(x, y)
                cr.rel_line_to(dx, dy)
            cr.stroke()
        if self.border_width:
            cr.set_source_rgba(*_rgba(self.border_color()))
            cr.set_line_width(self.border_width*unit)
            cr.rectangle(0, 0, cw*cols, ch*rows)
            cr.stroke()

    def paint(self, cr, geometry, *, show_source=False):
        if show_source and not self.crop:
            return
        x, y, w, h = self.rect(geometry)
        cr.save()
        if self.crop:
            left, top, right, bottom = self.crop
            if show_source:
                cr.rectangle(*geometry)
                cr.clip()
                cr.rectangle(*geometry)
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(x, y, w, h)
            cr.clip()
            if show_source:
                cr.push_group()
            x -= left*w/(right-left)
            y -= top*h/(bottom-top)
        self._paint_table(cr, x, y, geometry[2], show_source)
        if show_source:
            cr.pop_group_to_source()
            cr.paint_with_alpha(.35)
        cr.restore()

    def _paint_table(self, cr, x, y, page_width, show_source):
        rows, cols = len(self.cells), len(self.cells[0])
        w, h = self.width*page_width, self.height*page_width
        cw, ch = w/cols, h/rows
        unit = page_width/1000
        left, top, right, bottom = cr.clip_extents()
        pad = self.border_width * unit / 2
        if right < x-pad or bottom < y-pad or left > x+w+pad or top > y+h+pad:
            return
        cr.save()
        cr.translate(x, y)
        # Avoid hairline seams between cells when internal lines are hidden.
        cr.save()
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        for i in range(rows):
            for j in range(cols):
                cr.set_source_rgba(*_rgba(self.background(i, j)))
                cr.rectangle(j*cw, i*ch, cw, ch)
                cr.fill()
        cr.restore()
        self._paint_grid(cr, cw, ch, unit)
        cr.rectangle(0, 0, w, h)
        cr.clip()
        # Don't emit hidden cells as searchable text in a shared PDF.
        r0, c0, r1, c1 = (0, 0, rows-1, cols-1) if show_source else self.visible_cells()
        layout = None
        for i, row in enumerate(self.cells):
            if not r0 <= i <= r1 or top > y+(i+1)*ch or bottom < y+i*ch:
                continue
            for j, text in enumerate(row):
                if not text or not c0 <= j <= c1 or left > x+(j+1)*cw or right < x+j*cw:
                    continue
                if layout is None:
                    layout = PangoCairo.create_layout(cr)
                    # Rounding each advance to a pixel can split words in small PDF text.
                    layout.get_context().set_round_glyph_positions(False)
                    layout.set_wrap(Pango.WrapMode.WORD_CHAR)
                    layout.set_width(int(.9*cw*Pango.SCALE))
                    layout.set_alignment(Pango.Alignment.CENTER)
                    font = Pango.FontDescription.from_string("Sans")
                font.set_weight(Pango.Weight.BOLD if i == 0 and rows > 1 else Pango.Weight.NORMAL)
                layout.set_text(text, -1)
                # Keep short labels at their original size. Reflow longer ones
                # without changing the grid geometry, including cropped tables.
                size = min(ch*.42, cw*.22)
                for _ in range(4):
                    font.set_absolute_size(max(1, round(size*Pango.SCALE)))
                    layout.set_font_description(font)
                    tw, th = (v / Pango.SCALE for v in layout.get_size())
                    if th <= ch*.92 and tw <= cw*.92:
                        break
                    size *= min(.94, (ch*.88/max(th, .001))**.5, cw*.9/max(tw, .001))
                # Even a long unbroken word or many manual breaks must stay
                # inside the cell. Apply the same fit in snapshots and PDFs.
                fit = min(1., ch*.92/max(th, .001), cw*.92/max(tw, .001))
                cr.save()
                cr.rectangle(j*cw, i*ch, cw, ch)
                cr.clip()
                cr.translate((j+.5)*cw, (i+.5)*ch)
                cr.scale(fit, fit)
                origin = -.45*cw, -th/2
                text_color, halo = _text_style(self.background(i, j))
                if halo:
                    cr.move_to(*origin)
                    PangoCairo.layout_path(cr, layout)
                    cr.set_line_join(cairo.LINE_JOIN_ROUND)
                    cr.set_line_width(min(size*.12, cw*.026))
                    cr.set_source_rgb(1, 1, 1)
                    cr.stroke()
                cr.move_to(*origin)
                cr.set_source_rgba(*_rgba(text_color))
                if self.crop and isinstance(cr.get_target(), cairo.PDFSurface) and not (
                        self.crop[0] <= j and self.crop[1] <= i and
                        j+1 <= self.crop[2] and i+1 <= self.crop[3]):
                    # Preserve the visible part of glyphs without embedding a whole string.
                    PangoCairo.layout_path(cr, layout)
                    cr.fill()
                else:
                    PangoCairo.show_layout(cr, layout)
                cr.restore()
        cr.restore()
