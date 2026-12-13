"""Non-destructive cropping of images, tables, graph axes and groups in board coordinates."""
from dataclasses import dataclass, replace
from math import ceil, floor

from shapes import ShapeItem, rotate
from tableitem import TableItem
from textlayer import handles, paint_selection


def clamp(value, low, high):
    return max(low, min(high, value))


def clip_rect(clip, geometry):
    x, y, width, height = clip
    ox, oy, pw, ph = geometry
    return ox + x*pw, oy + y*ph, width*pw, height*ph


@dataclass(frozen=True)
class GroupFrame:
    """One page-relative window shared by all the original, editable members."""
    source: tuple
    clip: tuple | None

    def rect(self, geometry):
        return clip_rect(self.clip or self.source, geometry)

    def contains(self, x, y, geometry):
        left, top, width, height = self.rect(geometry)
        return left <= x <= left+width and top <= y <= top+height

    def crop_edge(self, geometry, edge, dx, dy):
        axis = 0 if edge in ("w", "e") else 1
        length = geometry[axis+2]
        delta = (dx if axis == 0 else dy) / length
        if not delta:
            return self
        rect = list(self.clip or self.source)
        lo, hi = rect[axis], rect[axis]+rect[axis+2]
        minimum = min(8/length, rect[axis+2])
        # The group may have moved since cropping. Reveal the original as
        # far as the current page edge, without nudging the opposite edge.
        if edge in ("w", "n"):
            rect[axis] = clamp(lo+delta, min(lo, max(0, self.source[axis])), hi-minimum)
            rect[axis+2] = hi-rect[axis]
        else:
            end = self.source[axis]+self.source[axis+2]
            rect[axis+2] = clamp(hi+delta, lo+minimum, max(hi, min(1, end)))-lo
        restored = all(abs(a-b) < 1e-10 for a, b in zip(rect, self.source))
        return replace(self, clip=None if restored else tuple(rect))


class ImageCrop:
    def __init__(self, image):
        self.original = self.draft = image
        self.drag_start = None
        self.action = None

    def bars(self, geometry, margin=0):
        if isinstance(self.draft, ShapeItem):
            cx, cy = self.draft.center(geometry)
            for name, (x, y, u, v) in self._bars(geometry, margin):
                ax, ay = rotate(x-cx, y-cy, self.draft.angle)
                bx, by = rotate(u-cx, v-cy, self.draft.angle)
                yield name, (cx+ax, cy+ay, cx+bx, cy+by)
        else:
            yield from self._bars(geometry, margin)

    def _frame(self, geometry):
        if isinstance(self.draft, ShapeItem):
            cx, cy = self.draft.center(geometry)
            w, h = self.draft.width*geometry[2], self.draft.height*geometry[2]
            return cx-w/2, cy-h/2, w, h
        return self.draft.rect(geometry)

    def _bars(self, geometry, margin):
        x, y, w, h = self._frame(geometry)
        x, y, w, h = x-margin, y-margin, w+2*margin, h+2*margin
        # Leave the midpoint free for the square resize grip. Shorten the
        # crop bar on small blocks so it fits between the grip and corner.
        half_w, half_h = min(13, w / 9), min(13, h / 9)
        mid_x = x + w / 2 + min(44, w / 4)
        mid_y = y + h / 2 + min(44, h / 4)
        for name, cy in (("n", y), ("s", y + h)):
            yield name, (mid_x - half_w, cy, mid_x + half_w, cy)
        for name, cx in (("w", x), ("e", x + w)):
            yield name, (cx, mid_y - half_h, cx, mid_y + half_h)

    def hit(self, geometry, x, y, radius=7, margin=0):
        if isinstance(self.draft, TableItem):
            radius = self.draft.handle_radius(geometry, x, y, radius)
        inside = self.draft.contains(x, y, geometry)
        if isinstance(self.draft, ShapeItem):
            cx, cy = self.draft.center(geometry)
            dx, dy = rotate(x-cx, y-cy, -self.draft.angle)
            x, y = cx+dx, cy+dy
        matches = []
        for name, (x1, y1, x2, y2) in self._bars(geometry, margin):
            dx, dy = max(x1 - x, 0, x - x2), max(y1 - y, 0, y - y2)
            if max(dx, dy) <= radius:
                matches.append((dx * dx + dy * dy, name))
        if matches:
            distance, edge = min(matches)
            left, top, w, h = self._frame(geometry)
            # Resolve overlapping touch targets by proximity to the painted controls.
            competing = [(left + w / 2, top + h / 2)]
            rect = left-margin, top-margin, w+2*margin, h+2*margin
            competing.extend((cx, cy) for _, cx, cy in handles(rect, vertical=True))
            if all(distance < (cx - x)**2 + (cy - y)**2 for cx, cy in competing):
                return edge
        return "body" if inside else None

    def begin(self, geometry, x, y, radius=7):
        self.action = self.hit(geometry, x, y, radius)
        self.drag_start = self.draft if self.action else None
        return bool(self.action)

    def move(self, geometry, dx, dy):
        item = self.drag_start
        if item is None:
            return
        if isinstance(item, (TableItem, ShapeItem, GroupFrame)):
            if self.action != "body":
                self.draft = item.crop_edge(geometry, self.action, dx, dy)
            return
        ox, oy, pw, ph = geometry
        x, y, width, height = item.rect(geometry)
        left, top, right, bottom = item.oriented_box(item.source_box)
        scale = width / (right - left)
        scale_y = height / (bottom - top)
        sx, sy = round(dx / scale), round(dy / scale_y)
        sw, sh = item.surface.get_width(), item.surface.get_height()
        px, py = item.pos
        if self.action == "body":
            sx = clamp(-sx, -left, sw - right)
            sy = clamp(-sy, -top, sh - bottom)
            box = (left + sx, top + sy, right + sx, bottom + sy)
        else:
            # Keep the opposite edge anchored and the visible frame on the page.
            if self.action == "w":
                sx = clamp(sx, max(-left, min(0, ceil((ox - x) / scale))), right - left - 1)
                left += sx
                px += sx * scale / pw
            elif self.action == "n":
                sy = clamp(sy, max(-top, min(0, ceil((oy - y) / scale_y))), bottom - top - 1)
                top += sy
                py += sy * scale_y / ph
            elif self.action == "e":
                right += clamp(sx, left + 1 - right, min(sw - right, max(0, floor((ox + pw - x - width) / scale))))
            elif self.action == "s":
                bottom += clamp(sy, top + 1 - bottom, min(sh - bottom, max(0, floor((oy + ph - y - height) / scale_y))))
            box = left, top, right, bottom
        crop = None if box == (0, 0, sw, sh) else item.oriented_box(box)
        self.draft = replace(item, pos=(px, py), width=(box[2] - box[0]) * scale / pw, crop=crop)

    def release(self):
        self.drag_start = self.action = None

    def paint_handles(self, cr, geometry, margin=0):
        cr.save()
        if isinstance(self.draft, ShapeItem):
            self.draft.paint_handles(cr, geometry, False)
        else:
            x, y, w, h = self.draft.rect(geometry)
            rect = x-margin, y-margin, w+2*margin, h+2*margin
            paint_selection(cr, rect, vertical=True, handle_size=10)
        self.paint_bars(cr, geometry, margin)
        cr.restore()

    def paint_bars(self, cr, geometry, margin=0):
        cr.save()
        for _, (x1, y1, x2, y2) in self.bars(geometry, margin):
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.set_line_width(6)
            cr.set_source_rgba(0, 0, 0, .85)
            cr.stroke_preserve()
            cr.set_line_width(3)
            cr.set_source_rgb(1, 1, 1)
            cr.stroke()
        cr.restore()
