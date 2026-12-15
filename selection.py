"""Pointer gestures and immutable, single-step transformations of page annotations."""
from dataclasses import dataclass, replace
from math import ceil, dist, floor
from codeitem import block_metrics
from lineitem import LineItem, MIN_HANDLE_SPAN
from pageitems import TableItem, CodeItem, ImageItem, ItemChange, WebItem
from calculatorframe import transformed as transform_web
from shapes import HANDLES, ShapeItem
from imagecrop import GroupFrame, ImageCrop, clip_rect
from tableitem import MAX_WIDTH as MAX_TABLE_LINE_WIDTH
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
    a, b, c, d = mark.paint_bounds(geometry)
    left, top, right, bottom = mark.clip or (0, 0, 1, 1)
    return (max(x, x + left * w, a), max(y, y + top * h, b),
            min(x + w, x + right * w, c), min(y + h, y + bottom * h, d))


def intersects(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def item_box(item, geometry):
    x, y, w, h = item.rect(geometry)
    return x, y, x + w, y + h


def group_bounds(items, geometry, *, source=False):
    """Union of visible selection frames, including gaps in cropped groups."""
    boxes = []
    for item in items:
        if getattr(item, "eraser", False):
            continue
        if not source and item.group_clip:
            x, y, w, h = clip_rect(item.group_clip, geometry)
            boxes.append((x, y, x+w, y+h))
        elif hasattr(item, "rect"):
            boxes.append(item_box(item, geometry))
        else:
            boxes.append(stroke_box(item, geometry))
    x = min(b[0] for b in boxes)
    y = min(b[1] for b in boxes)
    return x, y, max(b[2] for b in boxes)-x, max(b[3] for b in boxes)-y


def _in_marquee(item, geometry, box):
    left, top, right, bottom = item_box(item, geometry)
    if item.group_clip:
        x, y, w, h = clip_rect(item.group_clip, geometry)
        left, top = max(x, left), max(y, top)
        right, bottom = min(x+w, right), min(y+h, bottom)
    return right > left and bottom > top and intersects(box, (left, top, right, bottom))


@dataclass(frozen=True)
class Transform:
    scale_x: float = 1
    scale_y: float = 1
    dx: float = 0
    dy: float = 0

    def point(self, pos):
        return pos[0] * self.scale_x + self.dx, pos[1] * self.scale_y + self.dy

    def box(self, left, top, right, bottom):
        x, y = self.point((left, top))
        u, v = self.point((right, bottom))
        if self.scale_x < 0:
            x, u = u, x
        if self.scale_y < 0:
            y, v = v, y
        return x, y, u, v

    def group_clip(self, clip):
        if clip is None:
            return None
        x, y, w, h = clip
        left, top, _, _ = self.box(x, y, x+w, y+h)
        return left, top, abs(self.scale_x)*w, abs(self.scale_y)*h

    def stroke(self, stroke, cuts=()):
        left, top, right, bottom = stroke.clip or (0, 0, 1, 1)
        # A cropped group can travel with some hidden ink outside the page.
        # Preserve that ink if the user later moves it back and expands the crop.
        if stroke.group_clip:
            clip = self.box(left, top, right, bottom)
        else:
            clip = self.box(max(0, left), max(0, top), min(1, right), min(1, bottom))
        layers = tuple(tuple(self.box(*box) for box in layer) for layer in stroke.fragment_clips)
        sx, sy = abs(self.scale_x), abs(self.scale_y)
        return replace(stroke, points=[self.point(p) for p in stroke.points], width=stroke.width * sx,
                       brush_aspect=stroke.brush_aspect * (sy / sx),
                       sample_scale=stroke.sample_scale * sx, tip=self.point(stroke.tip) if stroke.tip else None,
                       cuts=cuts, clip=clip, fragment_clips=layers, group_clip=self.group_clip(stroke.group_clip))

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


@dataclass(frozen=True)
class FlipChange(GroupChange):
    # Reuse each mirror plane on the return trip, even if the first
    # reflection had to be nudged back inside the visible page.
    horizontal: Transform | None
    vertical: Transform | None

    def matches(self, selected):
        return (len(selected) == len(self.ink) + len(self.items)
                and all(p.after in selected for p in self.ink)
                and all(item in selected for _, item in self.items))


class TransformPlan:
    def __init__(self, board, selected):
        self.geometry = board._geometry()
        operations = board._visible_operations(include_preview=False)
        self.items = tuple(item for item in board.visible_items() if item in selected)
        self.code = tuple(item for item in self.items if isinstance(item, CodeItem))
        self.texts = tuple(item for item in self.items if isinstance(item, TextItem))
        self.web = tuple(item for item in self.items if isinstance(item, WebItem))
        self.brushes = [(i, op, stroke_box(op, self.geometry)) for i, op in enumerate(operations) if op.eraser]
        self.pens = []
        self.operations = operations
        for i, op in enumerate(operations):
            if op in selected:
                box = stroke_box(op, self.geometry)
                cuts = op.cuts + tuple(cut for j, cut, bounds in self.brushes if j > i and intersects(box, bounds))
                self.pens.append((i, op, cuts))
        self.ink_min_scale = 0
        if not self.items and self.pens:
            weight = max(pen.width*min(1, pen.brush_aspect) for _, pen, _ in self.pens)
            self.ink_min_scale = .5/max(.5, weight*self.geometry[2])

    def edge_flip(self, rect, bounds, horizontal):
        """Reflect around a visible edge, keeping tips and outlines in view."""
        axis = 0 if horizontal else 1
        start, size = rect[axis], rect[axis+2]
        origin, length = self.geometry[axis], self.geometry[axis+2]
        low, span = bounds[axis], bounds[axis+2]
        # Reflect only the overhang beyond the group's bounding box.
        near = far = 0
        for item in self.items:
            if isinstance(item, ShapeItem) and not item.group_clip:
                box = item.rect(self.geometry)
                pad = item.outline_padding * self.geometry[2]
                near = max(near, box[axis] + box[axis+2] + pad - (start + size))
                far = max(far, start - box[axis] + pad)

        # Prefer right or down. Where neither side fits, use the one
        # with more room and slide back just enough to keep the object visible.
        first, last = low + near, low + span - far - size
        before, after = start - first, last - start
        dest = start + (size if after >= size or after >= before else -size)
        # A zoomed selection can exceed the viewport, but still fit the page.
        dest = min(max(first, last), max(min(first, last), dest))
        if size + near + far <= length:
            dest = min(origin + length - size - far, max(origin + near, dest))
        else:
            dest = start
        offset = (start + size + dest - 2*origin) / length
        return Transform(scale_x=-1, dx=offset) if horizontal else Transform(scale_y=-1, dy=offset)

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
        mx, my = transform.scale_x < 0, transform.scale_y < 0
        for item in self.items:
            if isinstance(item, ShapeItem) and (mx or my):
                moved = replace(item, pos=transform.point(item.pos), angle=-item.angle if mx != my else item.angle,
                                flip_x=item.flip_x ^ mx, flip_y=item.flip_y ^ my)
            elif (mx or my) and isinstance(item, (ImageItem, TextItem, TableItem, CodeItem)):
                # Mirror the frame's top-left anchor, keeping text and live
                # content readable. Only still images reverse their pixels.
                _, _, w, h = item.rect(self.geometry)
                x, y = transform.point(item.pos)
                pos = (x-w/self.geometry[2] if mx else x, y-h/self.geometry[3] if my else y)
                if isinstance(item, ImageItem) and not isinstance(item, WebItem):
                    moved = replace(item, pos=pos, flip_x=item.flip_x ^ mx, flip_y=item.flip_y ^ my)
                elif isinstance(item, CodeItem):
                    moved = replace(item, pos=pos, max_height=item.viewport_height(self.geometry))
                else:
                    moved = replace(item, pos=pos)
            elif item.group_id and transform.scale_x == transform.scale_y > 0:
                # Use the same proportional scaling as paste, preserving keys,
                # stroke weights relative to the group, and the original layout.
                pos = transform.point(item.pos)
                if isinstance(item, CodeItem):
                    moved = replace(item, pos=pos, fit_width=item.fit_width / transform.scale_x,
                                    max_height=item.viewport_height(self.geometry))
                else:
                    moved = replace(item.copy_at(pos, transform.scale_x), key=item.key)
            elif isinstance(item, CodeItem) and item.group_id:
                # Shrink the viewport first. When it reaches one line, scale
                # that line too so a short code block cannot lock the group.
                height = item.extent(self.geometry)[1] * item.fit_width / self.geometry[2] * transform.scale_y
                pad, _, _, row = block_metrics(item)
                factor = min(1., height / (2*pad + row))
                width = item.width * transform.scale_x / factor
                moved = replace(item, pos=transform.point(item.pos), width=width,
                                manual_width=width if width != item.width else item.manual_width,
                                fit_width=item.fit_width / factor, max_height=height / factor,
                                height_is_fixed=True)
            elif isinstance(item, WebItem):
                # Resize the browser viewport instead of stretching its pixels.
                moved = replace(item, pos=transform.point(item.pos), width=item.width * transform.scale_x,
                                layout_width=item.layout_width * transform.scale_x,
                                layout_height=item.layout_height * transform.scale_y)
            elif isinstance(item, (ShapeItem, TableItem)):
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
                moved = replace(item, pos=transform.point(item.pos), width=item.width * transform.scale_x,
                                stretch_y=item.stretch_y * transform.scale_y / transform.scale_x)
            else:
                moved = transform.text(item, self.geometry)
            if item.group_clip:
                moved = replace(moved, group_clip=transform.group_clip(item.group_clip))
            items.append((item, moved))
        return GroupChange(tuple(placements), tuple(items))


@dataclass
class Gesture:
    origin: tuple
    action: str
    hit: object
    shift: bool
    moving: bool = False
    cells: tuple | None = None
    start_rect: tuple | None = None
    marquee: tuple | None = None
    plan: TransformPlan | None = None
    transform: Transform = Transform()
    change: GroupChange | None = None
    web_preview: tuple | None = None
    background: tuple | None = None  # Owned by this drag only, never part of a lesson.
    painted: GroupChange | None = None  # Last ink preview actually drawn, not the last pointer event.


class PointerSelection:
    def __init__(self, board):
        self.board = board
        self.objects = frozenset()
        self._keys = set()
        self.drag = None
        self.table_range = None
        self.crop_change = None

    def grouped(self):
        if not self.objects:
            return False
        # If erasing leaves just one member, retain its reversible frame.
        if len(self.objects) == 1:
            return next(iter(self.objects)).group_clip is not None
        first = next(iter(self.objects)).group_id
        return first is not None and all(item.group_id == first for item in self.objects)

    def expand_groups(self, items):
        """A hit on any member selects the visible members on this page."""
        items = frozenset(items)
        groups = {item.group_id for item in items if item.group_id is not None}
        if not groups:
            return items
        from canvas import visible_layers
        return items.union(obj for obj in visible_layers(self.board._strokes) if obj.group_id in groups)

    def _identities(self):
        keys = {}
        for op in self.board._strokes:
            if isinstance(op, GroupChange):
                for placement in op.ink:
                    keys[placement.after] = keys.get(placement.before, placement.before)
        return keys

    def select(self, items):
        if self.crop_change and self.crop_change.ink:
            self.board._cache = None
        self.crop_change = None
        previous = self.objects
        self.objects = self.expand_groups(items)
        if self.table_range is not None:
            item = next(iter(self.objects)) if len(self.objects) == 1 else None
            if (not isinstance(item, TableItem) or item.key not in self._keys or
                    any(isinstance(old, TableItem) and old.crop != item.crop for old in previous)):
                self.table_range = None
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
        return group_bounds(items, geometry)

    def group_frame(self, rect=None):
        geometry = self.board._geometry()
        # Painting and hover need only the current frame. Measure hidden
        # members once, when the user starts a reversible crop.
        clip = None
        if rect is None:
            rect = group_bounds(self.objects, geometry, source=True)
            clip = next(iter(self.objects)).group_clip
        x, y, w, h = rect
        ox, oy, pw, ph = geometry
        return GroupFrame(((x-ox)/pw, (y-oy)/ph, w/pw, h/ph), clip)

    def preview_clip(self, frame):
        # Preserve layer order, session keys and each member's own crop.
        ink, items = [], []
        for member in self.objects:
            updated = replace(member, group_clip=frame.clip)
            if hasattr(member, "rect"):
                items.append((member, updated))
            else:
                ink.append(InkPlacement(member, updated, member))
        if ink:
            self.board._cache = None
        self.crop_change = GroupChange(tuple(ink), tuple(items))

    def finish_clip(self, apply):
        change, self.crop_change = self.crop_change, None
        if change and apply:
            selected = [p.after for p in change.ink] + [after for _, after in change.items]
            self.board._commit_pointer(change, selected)
        else:
            if change and change.ink:
                self.board._cache = None
            self.board.queue_draw()
            if self.board.on_selection:
                self.board.on_selection()

    def single_shape(self):
        if len(self.objects) == 1:
            item = next(iter(self.objects))
            if isinstance(item, ShapeItem) and not item.group_clip:
                return item
        return None

    def single_line(self):
        item = next(iter(self.objects)) if len(self.objects) == 1 else None
        return item if isinstance(item, LineItem) and not item.group_clip else None

    def vertical_handles(self):
        return self.grouped() or (len(self.objects) == 1 and
                                  isinstance(next(iter(self.objects)), (CodeItem, ImageItem, TableItem)))

    def side_handles(self):
        if self.vertical_handles():
            return True
        if len(self.objects) > 1 and any(item.group_id for item in self.objects):
            return False
        return not any(isinstance(item, (ImageItem, ShapeItem)) for item in self.objects)

    def handle(self, rect, x, y, touch=False):
        line = self.single_line()
        if line:
            ends = line.endpoints(self.board._geometry())
            distance, name = min((dist((x, y), p), name) for p, name in zip(ends, ("start", "end")))
            return name if distance <= (16 if touch else 7) else None
        shape = self.single_shape()
        if shape:
            return shape.handle_at(x, y, self.board._geometry(), 16 if touch else 7)
        radius = 16 if touch else 7
        item = next(iter(self.objects)) if len(self.objects) == 1 else None
        if isinstance(item, TableItem):
            radius = item.handle_radius(self.board._geometry(), x, y, radius)
        return handle_at(rect, x, y, self.side_handles(), radius=radius,
                         vertical=self.vertical_handles())

    def hit_at(self, x, y):
        return self.board.top_hit(x, y)

    def begin(self, x, y, shift, touch=False):
        board = self.board
        if not shift and board.on_marquee:
            board.on_marquee(None)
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
        if (not shift and isinstance(hit, TableItem) and self.objects == {hit} and not hit.group_clip):
            # After a tap, let the next drag start in any cell at any pace.
            # Only opening the editor requires a double-click in the same cell.
            if self.table_range is not None or board.last_tap_on(hit):
                action = "cells"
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
        if drag.action == "cells":
            return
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
        if drag.action in ("n", "s"):
            room = ay-oy if north else oy+ph-ay
            scale = 1 + (-dy if north else dy) / h
            minimum, maximum = min(1, MIN_HANDLE_SPAN/h), max(1, room/h)
            for item in drag.plan.web:
                minimum = max(minimum, min(1, 100/item.layout_height))
                maximum = min(maximum, max(1, 4000/item.layout_height))
            for item in drag.plan.texts:
                sizes = [item.size] + [s.size for s in item.spans if s.size is not None]
                minimum = max(minimum, min(1, 6/min(sizes)))
                maximum = min(maximum, max(1, 240/max(sizes)))
            scale = max(minimum, min(maximum, scale))
            return Transform(scale_y=scale, dy=(ay-oy)/ph * (1-scale))
        if drag.action in ("w", "e"):
            minimum = MIN_HANDLE_SPAN / max(MIN_HANDLE_SPAN, w)
            for item in drag.plan.code:
                minimum = max(minimum, min(1, 80 / item.width))
            for item in drag.plan.web:
                minimum = max(minimum, min(1, 160/item.layout_width))
                limit_x = min(limit_x, 4000/item.layout_width)
            for text in drag.plan.texts:
                width = text.layout()[3]
                minimum = max(minimum, min(1, 28 / max(.0001, width)))
            scale = 1 + (-dx if west else dx) / max(.0001, w)
            scale = max(minimum, min(max(1, limit_x), scale))
            return Transform(scale_x=scale, dx=(ax - ox) / pw * (1 - scale))
        vx, vy = (-w if west else w), (-h if north else h)
        scale = 1 + (vx * dx + vy * dy) / max(.0001, w * w + h * h)
        limit_y = (ay - oy if north else oy + ph - ay) / max(.0001, h)
        # Keep both sides of the visible frame usable. Thin pen marks have
        # no frame of their own, so constrain their length and brush instead.
        span = min(w, h) if drag.plan.items else max(w, h)
        min_scale = max(drag.plan.ink_min_scale, MIN_HANDLE_SPAN / max(MIN_HANDLE_SPAN, span))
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

    def move(self, dx, dy, snap=False, *, final=False):
        drag = self.drag
        if not drag:
            return
        x, y = drag.origin
        if not drag.moving:
            if not self.board.drag_check_threshold(round(x), round(y), round(x + dx), round(y + dy)):
                return
            self._start_drag(drag)
        if self.board.trash and drag.action in ("move", "group"):
            self.board.trash.track(drag.origin, dx, dy)
        if drag.action == "cells":
            geometry = self.board._geometry()
            r, c = drag.hit.cell_at(drag.origin, geometry)
            end_r, end_c = drag.hit.cell_at((x + dx, y + dy), geometry)
            region = min(r, end_r), min(c, end_c), max(r, end_r), max(c, end_c)
            if drag.cells == region:
                return
            drag.cells = region
        elif drag.action == "marquee":
            drag.marquee = min(x, x + dx), min(y, y + dy), max(x, x + dx), max(y, y + dy)
        elif drag.action in ("n", "s", "e", "w") and self.board.selected_image:
            item = self.board.selected_image
            if isinstance(item, WebItem):
                resized = transform_web(item, drag.plan.geometry, drag.action, dx, dy)
            else:
                resized = item.resize_edge(drag.plan.geometry, drag.action, dx, dy)
            drag.change = (None if resized.rect(drag.plan.geometry) == item.rect(drag.plan.geometry)
                           else GroupChange((), ((item, resized),)))
        elif drag.action in ("n", "s") and drag.plan.code and len(self.objects) == 1 and not self.grouped():
            item, = drag.plan.code
            resized = item.resize_vertical(drag.action, dy, drag.plan.geometry, drag.start_rect)
            drag.change = None if resized is item else GroupChange((), ((item, resized),))
        elif drag.action in ("start", "end"):
            line = self.single_line()
            geo = drag.plan.geometry
            point = line.endpoints(geo)[int(drag.action == "end")]
            moved = line.aim(drag.action, (point[0]+dx, point[1]+dy), geo, snap,
                             minimum=MIN_HANDLE_SPAN)
            drag.change = GroupChange((), ((line, moved),))
        elif self.single_shape() and (drag.action in HANDLES or drag.action == "rotate"):
            shape = self.single_shape()
            moved = shape.transformed(drag.action, drag.origin, dx, dy, drag.plan.geometry, snap)
            drag.change = GroupChange((), ((shape, moved),))
        else:
            # Let the preview follow the hand past the edge. Only bound the
            # final on-page placement. Parking and trash use the original.
            if not final and drag.action in ("move", "group"):
                _, _, pw, ph = drag.plan.geometry
                transform = Transform(dx=dx / pw, dy=dy / ph)
            else:
                transform = self._transform(drag, dx, dy)
            if transform == drag.transform:
                return
            old = drag.transform
            drag.transform = transform
            drag.change = None
            if (not final and drag.action in ("move", "group")
                    and self._queue_move(drag, old)):
                return
        self.board.queue_draw()

    def _queue_move(self, drag, old):
        # During translation only the old and new footprints change. Invalidating
        # the entire board also repaints every overlapping presentation panel.
        if len(self.objects) > 1:
            # Other groups may have text overhangs, clips or ink outside their
            # frame. Limit damage only for shapes with conservative bounds.
            if (not drag.background or drag.background.stamp is None
                    or drag.plan.geometry != self.board._geometry()
                    or any(not isinstance(item, ShapeItem) or item.group_clip
                           or item.crop or item.angle for item in self.objects)):
                return False
            pw = drag.plan.geometry[2]
            pad = max(40, ceil(3 * max(i.outline_padding for i in self.objects) * pw) + 2)
            return self._queue_translation(drag, old, pad)
        if len(self.objects) != 1 or drag.action != "move":
            return False
        item, = self.objects  # Toolbar grip moves have no direct hit.
        if (not isinstance(item, (ImageItem, ShapeItem, TableItem)) or item.group_clip
                or drag.plan.geometry != self.board._geometry()):
            return False
        _, _, pw, ph = drag.plan.geometry
        # Allow for crop grips, the rotation handle and thick arrowheads.
        pad = 10
        if isinstance(item, ShapeItem):
            pad = max(32, ceil(3 * item.outline_padding * pw) + 2)
        elif isinstance(item, TableItem):
            # Table strokes are measured in thousandths of the page width.
            # Include half the thickest possible line, even when zoomed in.
            pad = max(pad, ceil(MAX_TABLE_LINE_WIDTH * pw / 2000) + 2)
        return self._queue_translation(drag, old, pad)

    def _queue_translation(self, drag, old, pad):
        _, _, pw, ph = drag.plan.geometry
        x, y, w, h = drag.start_rect
        width, height = self.board._size()
        new = drag.transform
        left = max(0, floor(x + min(old.dx, new.dx) * pw) - pad)
        top = max(0, floor(y + min(old.dy, new.dy) * ph) - pad)
        right = min(width, ceil(x + w + max(old.dx, new.dx) * pw) + pad)
        bottom = min(height, ceil(y + h + max(old.dy, new.dy) * ph) + pad)
        if left < right and top < bottom:
            self.board.queue_draw_area(left, top, right - left, bottom - top)
        return True

    def preview(self):
        if self.crop_change is not None:
            return self.crop_change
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
        self.move(dx, dy, snap, final=True)
        drag.background = None
        if self.board.trash and drag.action in ("move", "group"):
            target = self.board.trash.drop()
            if target:
                target()
                return
        change = self.preview()
        if drag.painted and drag.painted is not change and self.board._cache is not None:
            # A release can land between frames or clamp the preview back onto the page.
            self.board._ensure_cache()
        self.drag = None
        if drag.action == "cells":
            # A tap returns to whole-table mode unless it opens the editor.
            self.board.set_table_range(drag.cells)
        elif change:
            selected = [p.after for p in change.ink] + [after for _, after in change.items]
            # Moving existing items keeps the same slots between ink layers.
            keep_ink = not change.ink or change is drag.painted
            if self.board.selected_image and drag.action in ("n", "s", "e", "w"):
                change = ItemChange(*change.items[0])
            self.board._commit_pointer(change, selected, keep_ink=keep_ink)
        elif drag.moving and drag.marquee:
            box = drag.marquee
            selected = self.board.pointer_ink_in(box)
            geometry = self.board._geometry()
            selected.update(item for item in self.board.visible_items()
                            if _in_marquee(item, geometry, box))
            self.select(self.objects | selected if drag.shift else selected)
            if self.board.on_marquee:
                self.board.on_marquee(box)
        elif not drag.moving and drag.hit:
            if drag.shift:
                self.select(self.objects ^ self.expand_groups((drag.hit,)))
            elif drag.hit not in self.objects or (drag.action == "group" and not self.grouped()):
                # After Ungroup the items are still selected. A drag moves all
                # of them, but a tap can immediately target one member again.
                self.select((drag.hit,))
                if drag.action == "group":
                    drag.action = "move"  # Count this tap toward double-click editing.
        elif not drag.moving and drag.action in ("marquee", "group") and not drag.shift:
            self.select(())
        if drag.moving and self.board.on_selection:
            self.board.on_selection()
        self.board.queue_draw()

    def cancel(self):
        drag, self.drag = self.drag, None
        if drag:
            drag.background = None
            if self.board.trash:
                self.board.trash.reset()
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
            if self.board.crop_target:
                ImageCrop(shape).paint_bars(cr, self.board._geometry())
        elif self.single_line():
            change = self.preview()
            line = change.items[0][1] if change else self.single_line()
            line.paint_handles(cr, self.board._geometry())
        elif rect:
            region = self.board.table_range
            if region is not None:
                table, = self.objects
                preview = self.preview()
                if preview:
                    table = preview.items[0][1]
                r0, c0, r1, c1 = region
                geo = self.board._geometry()
                left, top, _, _ = table.cell_rect(geo, r0, c0)
                x, y, w, h = table.cell_rect(geo, r1, c1)
                cr.rectangle(left, top, x+w-left, y+h-top)
                cr.set_source_rgba(.11, .55, .96, .20)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, .9)
                cr.set_line_width(4)
                cr.stroke_preserve()
                cr.set_source_rgb(.07, .43, .85)
                cr.set_line_width(2)
                cr.stroke()
            if self.grouped():
                ImageCrop(self.group_frame(rect)).paint_handles(cr, self.board._geometry())
            elif self.board.crop_target:
                change = self.preview()
                target = change.items[0][1] if change else self.board.crop_target
                ImageCrop(target).paint_handles(cr, self.board._geometry())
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
