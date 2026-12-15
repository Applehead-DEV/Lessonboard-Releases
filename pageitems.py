"""Movable page content that sits beneath the ink layer."""
from dataclasses import dataclass, field, replace

import cairo

from documents import link_target
from textlayer import TextItem
from codeitem import CodeItem
from lineitem import LineItem
from shapes import ShapeItem
from tableitem import TableItem
from imagecrop import clip_rect


def clip_group(cr, item, geometry):
    """Intersect the current drawing area with the group's reversible crop."""
    if item.group_clip:
        cr.rectangle(*clip_rect(item.group_clip, geometry))
        cr.clip()


@dataclass(frozen=True, eq=False)
class ImageItem:
    surface: object
    pos: tuple
    width: float  # Fraction of the page width.
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    crop: tuple | None = None  # Left, top, right, bottom in original image pixels.

    # Relative vertical scale keeps the original pixels and crop intact.
    stretch_y: float = field(default=1, kw_only=True)
    flip_x: bool = field(default=False, kw_only=True)
    flip_y: bool = field(default=False, kw_only=True)

    links: tuple = field(default=(), kw_only=True)  # Web links on the original PDF image.

    def link_at(self, x, y, geometry):
        if not self.links:
            return None
        for bounds in (geometry, clip_rect(self.group_clip, geometry) if self.group_clip else None):
            if bounds:
                left, top, w, h = bounds
                if not (left <= x < left+w and top <= y < top+h):
                    return None
        left, top, w, h = self.rect(geometry)
        if not (left <= x < left+w and top <= y < top+h):
            return None
        u, v = (x-left)/w, (y-top)/h
        l, t, r, b = self.source_box
        px = l + (1-u if self.flip_x else u) * (r-l)
        py = t + (1-v if self.flip_y else v) * (b-t)
        return link_target(self.links, px/self.surface.get_width(), py/self.surface.get_height())

    def oriented_box(self, box):
        """Map either way between displayed and original pixel coordinates."""
        l, t, r, b = box
        if self.flip_x:
            w = self.surface.get_width()
            l, r = w-r, w-l
        if self.flip_y:
            h = self.surface.get_height()
            t, b = h-b, h-t
        return l, t, r, b

    def orient(self, cr, width, height):
        if self.flip_x or self.flip_y:
            cr.translate(width if self.flip_x else 0, height if self.flip_y else 0)
            cr.scale(-1 if self.flip_x else 1, -1 if self.flip_y else 1)

    def copy_at(self, pos, scale):
        return replace(self, key=object(), pos=pos, width=self.width * scale)

    @property
    def source_box(self):
        return self.crop or (0, 0, self.surface.get_width(), self.surface.get_height())

    def rect(self, geometry):
        x, y, w, h = geometry
        width = self.width * w
        left, top, right, bottom = self.source_box
        height = width * (bottom - top) / (right - left) * self.stretch_y
        return x + self.pos[0] * w, y + self.pos[1] * h, width, height

    def resize_edge(self, geometry, edge, dx, dy):
        ox, oy, pw, ph = geometry
        x, y, w, h = self.rect(geometry)
        left, top = x - ox, y - oy
        if edge in ("w", "e"):
            room = left+w if edge == "w" else pw-left
            width = max(min(12, w), min(max(w, room), w + (-dx if edge == "w" else dx)))
            if edge == "w":
                left += w-width
            height = h
        else:
            room = top+h if edge == "n" else ph-top
            height = max(min(12, h), min(max(h, room), h + (-dy if edge == "n" else dy)))
            if edge == "n":
                top += h-height
            width = w
        if (width, height) == (w, h):
            return self
        return replace(self, pos=(left/pw, top/ph), width=width/pw,
                       stretch_y=self.stretch_y * (height/h) / (width/w))

    def contains(self, x, y, geometry):
        left, top, width, height = self.rect(geometry)
        return left <= x <= left + width and top <= y <= top + height

    def paint(self, cr, geometry, *, show_source=False):
        x, y, width, height = self.rect(geometry)
        cr.save()
        cr.rectangle(*geometry)
        cr.clip()
        if show_source:
            cr.rectangle(*geometry)
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(x, y, width, height)
        cr.clip()
        left, top, right, bottom = self.source_box
        cr.translate(x, y)
        self.orient(cr, width, height)
        cr.scale(width / (right - left), height / (bottom - top))
        cr.set_source_surface(self.surface, -left, -top)
        cr.paint_with_alpha(.35 if show_source else 1)
        cr.restore()


class WebKey:
    """Weakly referenced identity shared by moves, crops and undo history."""
    frame_revision = 0


@dataclass(frozen=True, eq=False)
class WebItem(ImageItem):
    """A fixed source image keeps crop coordinates independent of browser zoom."""
    key: object = field(default_factory=WebKey)

    # CSS dimensions of the uncropped browser, independent of board zoom.
    layout_width: float = 800
    layout_height: float = 500

    def rect(self, geometry):
        x, y, w, h = super().rect(geometry)
        # The capture buffer stays fixed while the browser changes aspect.
        ratio = self.layout_height / self.layout_width
        return x, y, w, h * ratio * self.surface.get_width() / self.surface.get_height()

    size_preference = "browser_size"

    @property
    def uncropped_size(self):
        # Width on the board includes only visible pixels. Recover the full
        # width independently of the board zoom or the edges cropped away.
        left, _, right, _ = self.source_box
        return self.width * self.surface.get_width() / (right-left), self.layout_width, self.layout_height

    @classmethod
    def centered(cls, geometry, viewport, size=None):
        x, y, w, h = geometry
        left, top = max(0, x), max(0, y)
        right, bottom = min(viewport[0], x+w), min(viewport[1], y+h)
        available_w, available_h = right-left, bottom-top
        if size is None:
            layout_w, layout_h = 800, 500
            width = min(800, .88 * available_w, .84 * available_h * 1.6)
        else:
            fraction, layout_w, layout_h = size
            # Fit a smaller split window without overwriting the saved size.
            ratio = layout_w / layout_h
            width = min(max(fraction*w, 80, 30*ratio), available_w, available_h*ratio)
        width = max(1, width)
        height = width * layout_h / layout_w
        pos = ((left+right-width-2*x)/(2*w), (top+bottom-height-2*y)/(2*h))
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 2400, 1500)
        return cls(surface, pos, width / w, layout_width=layout_w, layout_height=layout_h)

    def viewport(self, geometry):
        x, y, w, h = self.rect(geometry)
        left, top, right, bottom = self.source_box
        scale = w / (right-left)
        # Clip the full browser instead of reflowing Desmos into the cropped area.
        rect = round(x), round(y), max(1, round(w)), max(1, round(h))
        return rect, (-round(left*scale), -round(top*h/(bottom-top))), scale * self.surface.get_width()

    def still(self):
        # Copies must never follow edits in the original browser tab.
        sw, sh = self.surface.get_width(), self.surface.get_height()
        ratio = self.layout_height / self.layout_width
        width = min(sw, round(sh / ratio))
        height = round(width * ratio)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
        cr = cairo.Context(surface)
        cr.scale(width / sw, height / sh)
        cr.set_source_surface(self.surface)
        cr.paint()
        crop = None
        if self.crop:
            l, t, r, b = self.crop
            left, top = min(width-1, round(l*width/sw)), min(height-1, round(t*height/sh))
            crop = left, top, max(left+1, round(r*width/sw)), max(top+1, round(b*height/sh))
        return ImageItem(surface, self.pos, self.width, crop=crop, group_id=self.group_id, group_clip=self.group_clip)


class CalculatorItem(WebItem):
    """A web block restricted to the selected official Desmos calculator."""
    size_preference = "calculator_size"


@dataclass(frozen=True)
class ItemChange:
    before: TableItem | TextItem | ImageItem | ShapeItem | LineItem | CodeItem | None
    after: TableItem | TextItem | ImageItem | ShapeItem | LineItem | CodeItem | None


@dataclass(frozen=True)
class PageAddition:
    items: tuple
    ink: tuple
    order: tuple = ()  # Back-to-front indices in items + ink, excluding erasers.
