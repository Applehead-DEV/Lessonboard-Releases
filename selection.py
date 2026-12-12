"""Pointer gestures and immutable, single-step transformations of page annotations."""
from dataclasses import dataclass, replace
from math import dist
from lineitem import LineItem
from pageitems import CodeItem, ImageItem, ItemChange, WebItem
from calculatorframe import transformed as transform_web
from shapes import HANDLES, ShapeItem
from imagecrop import ImageCrop
from textlayer import TextItem, handle_at, paint_selection


@dataclass(frozen=True)
class InkPlacement:
    before: object
    after: object
    anchor: object


@dataclass(frozen=True)
class GroupChange:
    ink: tuple
    items: tuple


def stroke_box(mark, geometry):
    x, y, w, h = geometry
    a, b, c, d = mark.bounds
    pad = mark.width * w / 2
    pad_y = pad * mark.brush_aspect
    left, top, right, bottom = mark.clip or (0, 0, 1, 1)
    return (max(x, x + left * w, x + a * w - pad), max(y, y + top * h, y + b * h - pad_y),
            min(x + w, x + right * w, x + c * w + pad), min(y + h, y + bottom * h, y + d * h + pad_y))


def intersects(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def item_box(item, geometry):
    x, y, w, h = item.rect(geometry)
    return x, y, x + w, y + h


@dataclass(frozen=True)
class Transform:
    scale_x: float = 1
    scale_y: float = 1
    dx: float = 0
    dy: float = 0

    def point(self, pos):
        return pos[0] * self.scale_x + self.dx, pos[1] * self.scale_y + self.dy

    def stroke(self, stroke, cuts=()):
        left, top, right, bottom = stroke.clip or (0, 0, 1, 1)
        clip = (*self.point((max(0, left), max(0, top))), *self.point((min(1, right), min(1, bottom))))
        layers = tuple(tuple((*self.point((x, y)), *self.point((right, bottom)))
                             for x, y, right, bottom in layer) for layer in stroke.fragment_clips)
        return replace(stroke, points=[self.point(p) for p in stroke.points], width=stroke.width * self.scale_x,
                       brush_aspect=stroke.brush_aspect * (self.scale_y / self.scale_x),
                       sample_scale=stroke.sample_scale * self.scale_x, tip=self.point(stroke.tip) if stroke.tip else None,
                       cuts=cuts, clip=clip, fragment_clips=layers)

    def text(self, item, geometry):
        width = item.width
        if width is None and self.scale_x != 1:
            width = item.extent(geometry)[0] * item.fit_width / geometry[2]
        spans = tuple(replace(s, size=s.size * self.scale_y) if s.size is not None else s for s in item.spans)
        updated = replace(item, pos=self.point(item.pos), size=item.size * self.scale_y,
                       width=None if width is None else width * self.scale_x, spans=spans)
        if self.scale_x != self.scale_y:
            updated = replace(updated, pos=updated.clamp(updated.pos, geometry))
        return updated


class TransformPlan:
    def __init__(self, board, selected):
        self.geometry = board._geometry()
        operations = board._visible_operations(include_preview=False)
        self.items = tuple(item for item in board.visible_items() if item in selected)
        self.code = tuple(item for item in self.items if isinstance(item, CodeItem))
        self.texts = tuple(item for item in self.items if isinstance(item, TextItem))
        self.brushes = [(i, op, stroke_box(op, self.geometry)) for i, op in enumerate(operations) if op.eraser]
        self.pens = []
        self.operations = operations
        for i, op in enumerate(operations):
            if op in selected:
                box = stroke_box(op, self.geometry)
                cuts = op.cuts + tuple(cut for j, cut, bounds in self.brushes if j > i and intersects(box, bounds))
                self.pens.append((i, op, cuts))

    def apply(self, transform):
        moved_cuts = {}
        placements = []
        last_slot = 0
        for i, pen, cuts in self.pens:
            for cut in cuts:
                if cut not in moved_cuts:
                    moved_cuts[cut] = transform.stroke(cut)
            moved = transform.stroke(pen, tuple(moved_cuts[cut] for cut in cuts))
            box = stroke_box(moved, self.geometry)
            # Keep the original stack slot unless an old erasure at the new
            # location would wrongly remove ink. Preserve order within the group.
            slot = max(last_slot, i)
            for j, _, bounds in self.brushes:
                if j > slot and intersects(box, bounds):
                    slot = j
            placements.append(InkPlacement(pen, moved, self.operations[slot]))
            last_slot = slot
        items = []
        for item in self.items:
            if isinstance(item, ShapeItem):
                moved = replace(item, pos=transform.point(item.pos), width=item.width * transform.scale_x,
                                height=item.height * transform.scale_y)
            elif isinstance(item, CodeItem):
                width = item.width * transform.scale_x
                manual_width = item.manual_width
                if transform.scale_x != transform.scale_y:
                    manual_width = width
                elif manual_width is not None:
                    manual_width *= transform.scale_x
                height = item.viewport_height(self.geometry) * transform.scale_y
                moved = replace(item, pos=transform.point(item.pos), width=width,
                                manual_width=manual_width, max_height=height,
                                size=item.size * transform.scale_y)
            elif isinstance(item, LineItem):
                vx, vy = item.vector
                moved = replace(item, pos=transform.point(item.pos),
                                vector=(vx * transform.scale_x, vy * transform.scale_y))
            elif isinstance(item, ImageItem):
                moved = replace(item, pos=transform.point(item.pos), width=item.width * transform.scale_x)
            else:
                moved = transform.text(item, self.geometry)
            items.append((item, moved))
        return GroupChange(tuple(placements), tuple(items))


@dataclass
class Gesture:
    origin: tuple
    action: str
    hit: object
    shift: bool
    moving: bool = False
    start_rect: tuple | None = None
    marquee: tuple | None = None
    plan: TransformPlan | None = None
    transform: Transform = Transform()
    change: GroupChange | None = None


class PointerSelection:
    def __init__(self, board):
        self.board = board
        self.objects = frozenset()
        self._keys = set()
        self.drag = None

    def _identities(self):
        keys = {}
        for op in self.board._strokes:
            if isinstance(op, GroupChange):
                for placement in op.ink:
                    keys[placement.after] = keys.get(placement.before, placement.before)
        return keys

    def select(self, items):
        self.objects = frozenset(items)
        self.board.selection_changed()
        keys = self._identities() if self.objects else {}
        self._keys = {getattr(item, "key", keys.get(item, item)) for item in self.objects}
        self.board.queue_draw()

    def restore(self):
        if self._keys:
            keys = self._identities()
            available = (s for s in self.board._visible_operations(False) if not s.eraser)
            restored = [s for s in available if keys.get(s, s) in self._keys]
            restored.extend(t for t in self.board.visible_items() if t.key in self._keys)
            self.select(restored)

    def rect(self):
        if not self.objects:
            return None
        geometry = self.board._geometry()
        drag = self.drag
        if (drag and drag.start_rect and drag.plan and drag.plan.code
                and drag.transform.scale_y != 1):
            # Corner previews scale the original drawing uniformly. Its bounds
            # can follow that same transform without laying out a new font size.
            x, y, w, h = drag.start_rect
            ox, oy, pw, ph = geometry
            tx, ty = drag.transform.point(((x - ox) / pw, (y - oy) / ph))
            return ox + tx * pw, oy + ty * ph, w * drag.transform.scale_x, h * drag.transform.scale_y
        items = self.objects
        change = self.preview()
        if change:
            items = [p.after for p in change.ink] + [after for _, after in change.items]
        boxes = [item_box(item, geometry) if hasattr(item, "rect") else stroke_box(item, geometry)
                 for item in items]
        x = min(b[0] for b in boxes)
        y = min(b[1] for b in boxes)
        return x, y, max(b[2] for b in boxes) - x, max(b[3] for b in boxes) - y

    def single_shape(self):
        if len(self.objects) == 1:
            item = next(iter(self.objects))
            if isinstance(item, ShapeItem):
                return item
        return None

    def single_line(self):
        item = next(iter(self.objects)) if len(self.objects) == 1 else None
        return item if isinstance(item, LineItem) else None

    def vertical_handles(self):
        return len(self.objects) == 1 and isinstance(next(iter(self.objects)), (CodeItem, ImageItem))

    def side_handles(self):
        return self.vertical_handles() or not any(isinstance(item, (ImageItem, ShapeItem)) for item in self.objects)

    def handle(self, rect, x, y, touch=False):
        line = self.single_line()
        if line:
            ends = line.endpoints(self.board._geometry())
            distance, name = min((dist((x, y), p), name) for p, name in zip(ends, ("start", "end")))
            return name if distance <= (16 if touch else 7) else None
        shape = self.single_shape()
        if shape:
            return shape.handle_at(x, y, self.board._geometry(), 16 if touch else 7)
        return handle_at(rect, x, y, self.side_handles(), radius=16 if touch else 7,
                         vertical=self.vertical_handles())

    def hit_at(self, x, y):
        return self.board.top_hit(x, y)

    def begin(self, x, y, shift, touch=False):
        board = self.board
        rect = self.rect()
        geometry = board._geometry()
        handle = self.handle(rect, x, y, touch) if rect else None
        if shift and handle not in ("rotate", "start", "end"):
            handle = None
        # Tiny dots/short strokes have overlapping handles. Their painted center
        # remains a move target; pull a corner from its outside half to scale.
        if handle and not self.single_line() and rect[2] < 16 and rect[3] < 16:
            if rect[0] < x < rect[0] + rect[2] and rect[1] < y < rect[1] + rect[3]:
                handle = None
        if handle:
            self.drag = Gesture((x, y), handle, None, False)
            return
        ox, oy, pw, ph = geometry
        if not ox <= x <= ox + pw or not oy <= y <= oy + ph:
            self.drag = Gesture((x, y), "marquee", None, shift)
            return
        hit = self.hit_at(x, y)
        action = "move" if hit else "marquee"
        if rect and not shift and len(self.objects) > 1:
            left, top, width, height = rect
            if left - 3 <= x <= left + width + 3 and top - 3 <= y <= top + height + 3:
                action = "group"
        self.drag = Gesture((x, y), action, hit, shift)

    def _start_drag(self, drag):
        drag.moving = True
        if self.board.on_selection:
            self.board.on_selection()
        if drag.action == "marquee":
            return
        if drag.action != "group" and drag.hit and drag.hit not in self.objects:
            self.select(self.objects | {drag.hit} if drag.shift else (drag.hit,))
        drag.start_rect = self.rect()
        drag.plan = TransformPlan(self.board, self.objects)

    def _transform(self, drag, dx, dy):
        ox, oy, pw, ph = drag.plan.geometry
        x, y, w, h = drag.start_rect
        if drag.action in ("move", "group"):
            def bound(delta, start, room):
                return max(min(0, room) - start, min(delta, max(0, room) - start))
            return Transform(dx=bound(dx, x - ox, pw - w) / pw, dy=bound(dy, y - oy, ph - h) / ph)
        west, north = "w" in drag.action, "n" in drag.action
        ax, ay = (x + w if west else x), (y + h if north else y)
        limit_x = (ax - ox if west else ox + pw - ax) / max(.0001, w)
        if drag.action in ("w", "e"):
            minimum = min(1, 2 / max(2, w))
            for item in drag.plan.code:
                minimum = max(minimum, min(1, 80 / item.width))
            for text in drag.plan.texts:
                width = text.layout()[3]
                minimum = max(minimum, min(1, 28 / max(.0001, width)))
            scale = 1 + (-dx if west else dx) / max(.0001, w)
            scale = max(minimum, min(max(1, limit_x), scale))
            return Transform(scale_x=scale, dx=(ax - ox) / pw * (1 - scale))
        vx, vy = (-w if west else w), (-h if north else h)
        scale = 1 + (vx * dx + vy * dy) / max(.0001, w * w + h * h)
        limit_y = (ay - oy if north else oy + ph - ay) / max(.0001, h)
        min_scale = min(1, 2 / max(2, w, h))
        max_scale = max(1, min(limit_x, limit_y))
        for item in drag.plan.code:
            min_scale = max(min_scale, min(1, 6 / item.size))
            max_scale = min(max_scale, max(1, 240 / item.size))
        for text in drag.plan.texts:
            sizes = [text.size] + [span.size for span in text.spans if span.size is not None]
            min_scale = max(min_scale, min(1, 6 / min(sizes)))
            max_scale = min(max_scale, max(1, 240 / max(sizes)))
        scale = max(min_scale, min(max_scale, scale))
        return Transform(scale, scale, (ax - ox) / pw * (1 - scale), (ay - oy) / ph * (1 - scale))

    def move(self, dx, dy, snap=False):
        drag = self.drag
        if not drag:
            return
        x, y = drag.origin
        if not drag.moving:
            if not self.board.drag_check_threshold(round(x), round(y), round(x + dx), round(y + dy)):
                return
            self._start_drag(drag)
        if drag.action == "marquee":
            drag.marquee = min(x, x + dx), min(y, y + dy), max(x, x + dx), max(y, y + dy)
        elif drag.action in ("n", "s", "e", "w") and self.board.selected_image:
            item = self.board.selected_image
            if isinstance(item, WebItem):
                resized = transform_web(item, drag.plan.geometry, drag.action, dx, dy)
            else:
                resized = item.resize_edge(drag.plan.geometry, drag.action, dx, dy)
            drag.change = (None if resized.rect(drag.plan.geometry) == item.rect(drag.plan.geometry)
                           else GroupChange((), ((item, resized),)))
        elif drag.action in ("n", "s") and self.vertical_handles():
            item, = drag.plan.code
            resized = item.resize_vertical(drag.action, dy, drag.plan.geometry, drag.start_rect)
            drag.change = None if resized is item else GroupChange((), ((item, resized),))
        elif drag.action in ("start", "end"):
            line = self.single_line()
            geo = drag.plan.geometry
            point = line.endpoints(geo)[int(drag.action == "end")]
            moved = line.aim(drag.action, (point[0]+dx, point[1]+dy), geo, snap)
            drag.change = GroupChange((), ((line, moved),))
        elif self.single_shape() and (drag.action in HANDLES or drag.action == "rotate"):
            shape = self.single_shape()
            moved = shape.transformed(drag.action, drag.origin, dx, dy, drag.plan.geometry, snap)
            drag.change = GroupChange((), ((shape, moved),))
        else:
            transform = self._transform(drag, dx, dy)
            if transform == drag.transform:
                return
            drag.transform = transform
            drag.change = None
            if drag.plan.pens:
                self.board._cache = None
        self.board.queue_draw()

    def preview(self):
        drag = self.drag
        if drag and drag.change is not None:
            return drag.change
        if drag and drag.plan and drag.transform != Transform():
            if drag.change is None:
                drag.change = drag.plan.apply(drag.transform)
            return drag.change
        return None

    def end(self, dx, dy, snap=False):
        drag = self.drag
        if not drag:
            return
        self.move(dx, dy, snap)
        change = self.preview()
        self.drag = None
        if change:
            selected = [p.after for p in change.ink] + [after for _, after in change.items]
            if self.board.selected_image and drag.action in ("n", "s", "e", "w"):
                change = ItemChange(*change.items[0])
            self.board._commit_pointer(change, selected)
        elif drag.moving and drag.marquee:
            box = drag.marquee
            selected = self.board.pointer_ink_in(box)
            geometry = self.board._geometry()
            selected.update(item for item in self.board.visible_items()
                            if intersects(box, item_box(item, geometry)))
            self.select(self.objects | selected if drag.shift else selected)
        elif not drag.moving and drag.hit:
            if drag.shift:
                self.select(self.objects ^ {drag.hit})
            elif drag.hit not in self.objects:
                self.select((drag.hit,))
        elif not drag.moving and drag.action in ("marquee", "group") and not drag.shift:
            self.select(())
        if drag.moving and self.board.on_selection:
            self.board.on_selection()
        self.board.queue_draw()

    def cancel(self):
        drag, self.drag = self.drag, None
        if drag:
            if drag.plan and drag.plan.pens:
                self.board._cache = None
            self.board.queue_draw()
            if self.board.on_selection:
                self.board.on_selection()

    def paint(self, cr):
        drag = self.drag
        rect = self.rect()
        if not rect and not (drag and drag.marquee):
            return
        cr.save()
        shape = self.single_shape()
        if shape:
            preview = self.preview()
            if preview:
                shape = preview.items[0][1]
            shape.paint_handles(cr, self.board._geometry(), drag and drag.action == "rotate")
        elif self.single_line():
            change = self.preview()
            line = change.items[0][1] if change else self.single_line()
            line.paint_handles(cr, self.board._geometry())
        elif rect:
            if self.board.selected_image:
                change = self.preview()
                image = change.items[0][1] if change else self.board.selected_image
                ImageCrop(image).paint_handles(cr, self.board._geometry())
            else:
                paint_selection(cr, rect, self.side_handles(), vertical=self.vertical_handles())
        if drag and drag.marquee:
            x, y, right, bottom = drag.marquee
            cr.rectangle(x, y, right - x, bottom - y)
            cr.set_source_rgba(.12, .42, .83, .13)
            cr.fill_preserve()
            cr.set_source_rgb(.12, .40, .78)
            cr.set_line_width(1)
            cr.set_dash((4, 3))
            cr.stroke()
        cr.restore()
