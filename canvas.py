"""Native annotation surface. Stroke coordinates are fractions of the original page."""
from dataclasses import dataclass, field, replace
from bisect import bisect_right
from collections import OrderedDict
from functools import cached_property
from math import ceil, floor, hypot, sqrt, tau
from time import monotonic
from uuid import uuid4

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk
from inkfragments import BrushErase, brush_erase
from wheelinput import WheelInput
from touchkeyboard import finger_gesture
from codeitem import block_metrics, code_reader, effective_theme
from imagecrop import GroupFrame, ImageCrop, clip_rect
from lineitem import LineItem, head_size
from shapes import AXES, ShapeItem
from pageitems import clip_group, TableItem, WebItem, CodeItem, ImageItem, ItemChange, PageAddition
from textlayer import TEXT_CURSORS, TextDrag, TextItem, handle_at, paint_selection
from selection import (FlipChange, GroupChange, InkPlacement, PointerSelection, Transform, TransformPlan,
                       group_bounds, intersects, stroke_box)


@dataclass(frozen=True)
class CodeScrollThumb:
    x: float
    y: float
    length: float
    travel: float
    maximum: float
    offset: float

    def paint(self, cr, dark, active):
        shade = 1. if dark else 0.
        cr.save()
        cr.set_source_rgba(shade, shade, shade, .46 if active else .26)
        cr.set_line_width(2.)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(self.x, self.y + 1)
        cr.line_to(self.x, self.y + self.length - 1)
        cr.stroke()
        cr.restore()


@dataclass(eq=False)
class Stroke:
    rgb: tuple
    width: float
    points: list = field(default_factory=list)
    opacity: float = 1.0
    tip: tuple | None = None
    sample_scale: float = 0.0
    eraser: bool = False
    cuts: tuple = ()  # Brush erasures that travel with this transformed stroke.
    clip: tuple | None = None  # Page bounds at capture, transformed with the pen.
    brush_aspect: float = 1.0  # Vertical / horizontal brush diameter after a resize.
    fragment_clips: tuple = ()  # Nonrectangular islands from brush erasures.
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    end_arrow: bool = field(default=False, kw_only=True)

    @cached_property
    def bounds(self):
        """Centerline bounds of finished ink in page coordinates."""
        xs, ys = zip(*self.points)
        tx, ty = self.tip or self.points[-1]
        return min(min(xs), tx), min(min(ys), ty), max(max(xs), tx), max(max(ys), ty)

    def arrowhead(self, page_aspect):
        """Return shaft sample count, base and triangle in page coordinates."""
        if self.eraser or not self.points or self.width <= 0 or page_aspect <= 0:
            return None
        tip = self.tip or self.points[-1]
        # Measure direction over one head length in the original brush space.
        # A tiny last sample or a duplicate release point is a poor tangent.
        aspect = page_aspect / self.brush_aspect
        size = head_size(float("inf"), self.width, "end")
        longest = px = py = 0.
        for i in range(len(self.points)-1, -1, -1):
            x, y = self.points[i]
            dx, dy = tip[0]-x, (tip[1]-y)*aspect
            distance = hypot(dx, dy)
            if distance >= size:
                # Intersect this segment with the head radius. Even a very
                # long segment before a short final bend must not skew the tip.
                ux, uy = dx-px, dy-py
                length = hypot(ux, uy)
                ux, uy = ux/length, uy/length
                offset = px*uy-py*ux
                reach = sqrt(max(0., size*size-offset*offset)) - px*ux - py*uy
                vx, vy = px+reach*ux, py+reach*uy
                count = i+1 if i or distance > size else 0
                break
            if distance > longest:
                longest, index, vx, vy = distance, i, dx, dy
            px, py = dx, dy
        else:
            # Short strokes use a smaller head. A dot has no direction.
            if not longest:
                return None
            count = index+1 if index else 0
        x, y = tip[0]-vx, tip[1]-vy/aspect
        return count, (x, y), ((x-vy/2, y+vx/(2*aspect)), tip, (x+vy/2, y-vx/(2*aspect)))

    def paint_bounds(self, geometry):
        x, y, w, h = geometry
        a, b, c, d = self.bounds
        pad = self.width * w / 2
        pad_y = pad * self.brush_aspect
        left, top, right, bottom = x+a*w-pad, y+b*h-pad_y, x+c*w+pad, y+d*h+pad_y
        if self.end_arrow and (arrow := self.arrowhead(h/w)):
            for px, py in arrow[2]:
                left, top = min(left, x+px*w), min(top, y+py*h)
                right, bottom = max(right, x+px*w), max(bottom, y+py*h)
        return left, top, right, bottom

    def finish(self, page_aspect):
        """Gently remove local pen wobble, measured at the original drawing zoom."""
        if len(self.points) < 5 or self.sample_scale <= 0:
            return False
        x0, y0 = self.points[0]
        sx, sy = self.sample_scale, self.sample_scale / page_aspect
        xy = [((x - x0) / sx, (y - y0) / sy) for x, y in self.points]
        xs, ys = zip(*xy)
        if max(max(xs) - min(xs), max(ys) - min(ys)) < 15:
            return False

        # Integrate the polyline along its length. Sampling a fixed distance on
        # each side gives the same filter to both fast and slow pointer events.
        distance = [0.0]
        area = [(0.0, 0.0)]
        for (ax, ay), (bx, by) in zip(xy, xy[1:]):
            length = hypot(bx - ax, by - ay)
            distance.append(distance[-1] + length)
            area.append((area[-1][0] + length * (ax + bx) / 2,
                         area[-1][1] + length * (ay + by) / 2))

        def sample(at):
            i = min(bisect_right(distance, at) - 1, len(xy) - 2)
            ax, ay = xy[i]
            bx, by = xy[i + 1]
            step = at - distance[i]
            span = distance[i + 1] - distance[i]
            t = step / span if span else 0.0
            x, y = ax + (bx - ax) * t, ay + (by - ay) * t
            return x, y, area[i][0] + step * (ax + x) / 2, area[i][1] + step * (ay + y) / 2

        changed = False
        for i in range(1, len(xy) - 1):
            x, y = xy[i]
            pos = distance[i]
            r = min(8.0, pos / 2, (distance[-1] - pos) / 2)
            if r < 2:
                continue
            lx, ly, ax, ay = sample(pos - r)
            rx, ry, bx, by = sample(pos + r)
            lengths = hypot(x - lx, y - ly) * hypot(rx - x, ry - y)
            if lengths < 1:
                continue
            heading = ((x - lx) * (rx - x) + (y - ly) * (ry - y)) / lengths
            if heading <= 0.64:
                continue  # Preserve corners, hairpins and small handwriting loops.
            _, _, cx, cy = sample(pos - 2 * r)
            _, _, dx, dy = sample(pos + 2 * r)
            # Subtract the broad curvature estimate to preserve arcs and loops.
            nx = (bx - ax) / (2 * r) - x
            ny = (by - ay) / (2 * r) - y
            wx = (dx - cx) / (4 * r) - x
            wy = (dy - cy) / (4 * r) - y
            # Move across the centerline only. Cap the correction at one pixel.
            tx, ty = rx - lx, ry - ly
            chord = hypot(tx, ty)
            local = (ny * tx - nx * ty) / chord
            shift = local - (wy * tx - wx * ty) / (4 * chord)
            if local * shift <= 0:
                continue  # A neighboring bend must not put a ripple in a straight leg.
            shift *= min(0.8, (heading - 0.64) * 3)
            shift = max(-1.0, min(1.0, shift))
            if abs(shift) > 0.015:
                ox, oy = self.points[i]
                self.points[i] = ox - sx * ty * shift / chord, oy + sy * tx * shift / chord
                changed = True
        return changed


@dataclass(frozen=True)
class RemovedStrokes:
    targets: frozenset


@dataclass(frozen=True)
class Park(RemovedStrokes):
    edge: str
    fraction: float
    content: PageAddition


@dataclass(frozen=True)
class RestorePark(PageAddition):
    source: Park = field(kw_only=True)


def parked_groups(operations):
    """Resolve tabs independently of the visible layer stack and eraser history."""
    groups = {}
    for op in operations:
        if isinstance(op, Park):
            groups[id(op)] = op
        elif isinstance(op, RestorePark):
            groups.pop(id(op.source), None)
    return tuple(groups.values())


@dataclass(frozen=True)
class GraphFlip(ItemChange):
    # Keep the original axes for a sequence of flips near a page edge.
    original: ShapeItem


@dataclass(frozen=True)
class OrientationChange:
    before: tuple
    after: tuple
    original: PageAddition
    resized: PageAddition


@dataclass(frozen=True)
class LayerChange:
    # This is a history entry. It holds references, never copies of pixels.
    objects: tuple


def moved_layers(objects, selected, action):
    """Move each selected run by one neighbor, or take the group to an end."""
    if action in ("front", "back"):
        return tuple(sorted(objects, key=selected.__contains__, reverse=action == "back"))
    result = list(objects)
    step = 1 if action == "forward" else -1
    indices = range(len(objects)-2, -1, -1) if step == 1 else range(1, len(objects))
    for i in indices:
        if result[i] in selected and result[i+step] not in selected:
            result[i], result[i+step] = result[i+step], result[i]
    return tuple(result)


def visible_layers(operations):
    """Replay visual slots separately from the chronological brush/eraser history."""
    slots, anchors = {}, {}
    children, nested = {}, set()

    def key(obj):
        return anchors.get(obj, obj) if isinstance(obj, Stroke) else obj.key

    def add(obj):
        if isinstance(obj, Stroke):
            if not obj.eraser:
                slots[obj] = obj
        else:
            slots[obj.key] = obj

    # Only the latest complete visual stack matters. Eraser order is still
    # replayed independently by visible_ink.
    start = 0
    for i in range(len(operations)-1, -1, -1):
        op = operations[i]
        if isinstance(op, LayerChange):
            if i == len(operations)-1:
                return op.objects
            for obj in op.objects:
                add(obj)
            start = i + 1
            break
        if isinstance(op, OrientationChange):
            start = i
            break
    for i in range(start, len(operations)):
        op = operations[i]
        if isinstance(op, OrientationChange):
            op = op.resized
        if isinstance(op, PageAddition):
            objects = op.items + op.ink
            for i in op.order or range(len(objects)):
                add(objects[i])
        elif isinstance(op, Stroke):
            add(op)
        elif isinstance(op, ItemChange):
            if op.after is None:
                slots[op.before.key] = None
            else:
                add(op.after)
        elif isinstance(op, RemovedStrokes):
            for obj in op.targets:
                slots[key(obj)] = None
        elif isinstance(op, GroupChange):
            for before, after in op.items:
                add(after)
            for placement in op.ink:
                slot = anchors.pop(placement.before, placement.before)
                anchors[placement.after] = slot
                slots[slot] = placement.after
        elif isinstance(op, BrushErase):
            # Keep the first piece in its old slot. Expand siblings once at
            # the end instead of rebuilding the page after every brush cut.
            for original, pieces in op.replacements + op.lines:
                slot = key(original)
                slots[slot] = pieces[0] if pieces else None
                if pieces and isinstance(original, Stroke):
                    anchors[pieces[0]] = slot
                for piece in reversed(pieces[1:]):
                    child = key(piece)
                    slots[child] = piece
                    nested.add(child)
                    children.setdefault(slot, []).append(child)

    if not nested:
        return tuple(obj for obj in slots.values() if obj is not None)
    pending = [slot for slot in reversed(slots) if slot not in nested]
    layers = []
    while pending:
        slot = pending.pop()
        if slots[slot] is not None:
            layers.append(slots[slot])
        pending.extend(children.get(slot, ()))
    return tuple(layers)


def visible_page_items(operations):
    return tuple(obj for obj in visible_layers(operations) if not isinstance(obj, Stroke))


def layer_order(operations, items, ink):
    """Indices into (items + ink), excluding erasers. Empty means legacy order."""
    indices = {obj: i for i, obj in enumerate((*items, *ink))
               if not isinstance(obj, Stroke) or not obj.eraser}
    order = tuple(indices[obj] for obj in visible_layers(operations) if obj in indices)
    return () if order == tuple(indices.values()) else order


def paint_layers(operations, preview_targets=()):
    """Yield items and independently composited ink runs from back to front.

    Erasers act on earlier ink even after a pen changes visual depth. A run
    can share a mask until it crosses an object or moves back in eraser time.
    """
    brushes, epochs = [], {}
    for stroke in visible_ink(operations, preview_targets):
        if stroke.eraser:
            brushes.append(stroke)
        else:
            epochs[stroke] = len(brushes)
    run = []
    epoch = 0
    for obj in visible_layers(operations):
        pen = isinstance(obj, Stroke)
        if pen and obj not in epochs:
            continue
        if run and (not pen or epochs[obj] < epoch):
            run.extend(brushes[epoch:])
            yield tuple(run)
            run = []
        if pen:
            if run:
                run.extend(brushes[epoch:epochs[obj]])
            run.append(obj)
            epoch = epochs[obj]
        else:
            yield obj
    if run:
        run.extend(brushes[epoch:])
        yield tuple(run)


def visible_ink(operations, preview_targets=()):
    hidden = set(preview_targets)
    roots = []
    insertions = {}
    for operation in operations:
        if isinstance(operation, OrientationChange):
            roots = list(operation.resized.ink)
            insertions.clear()
            hidden = set(preview_targets)
        elif isinstance(operation, PageAddition):
            roots.extend(operation.ink)
        elif isinstance(operation, Stroke):
            roots.append(operation)
        elif isinstance(operation, BrushErase):
            if operation.brush is not None:
                roots.append(operation.brush)
            for original, pieces in operation.replacements:
                hidden.add(original)
                insertions.setdefault(original, []).extend(reversed(pieces))
        elif isinstance(operation, RemovedStrokes):
            hidden.update(operation.targets)
        elif isinstance(operation, GroupChange):
            for placement in reversed(operation.ink):
                hidden.add(placement.before)
                insertions.setdefault(placement.anchor, []).append(placement.after)
    if not insertions:
        return [stroke for stroke in roots if stroke not in hidden]
    # Anchored replacements keep the original stacking order. An explicit
    # stack handles long histories of successive transforms without recursion.
    result = []
    roots.reverse()
    while roots:
        stroke = roots.pop()
        if stroke not in hidden:
            result.append(stroke)
        roots.extend(insertions.get(stroke, ()))
    return result


def inside_group(item, x, y, geometry):
    if not item.group_clip:
        return True
    left, top, width, height = clip_rect(item.group_clip, geometry)
    return left <= x <= left+width and top <= y <= top+height


class StrokeSweep:
    """Hit-test the swept disk against the ink visible at the start of this drag."""

    def __init__(self, board, point, width=None):
        self.board = board
        self.last = point
        self.width = board._eraser_width if width is None else width
        self.operations = [obj for obj in visible_layers(board._strokes) if isinstance(obj, Stroke)]
        # Mask each stroke with the brushes that came after it in time,
        # regardless of where the stroke now sits in the visual stack.
        self.cuts, self.epoch = [], {}
        for op in board._visible_operations():
            if op.eraser:
                self.cuts.append(op)
            else:
                self.epoch[op] = len(self.cuts)
        self.lines = [item for item in board.visible_items() if isinstance(item, LineItem)] if width is None else []

        self.targets = set()
        self.view = None
        self.masks = OrderedDict()

    def _prepare_view(self):
        geo = self.board._geometry()
        spec = self.board._view_spec()
        if self.view == (geo, spec):
            return
        self.view = geo, spec
        width, height, self.density = spec
        self.pixel_width = ceil(width * self.density)
        self.pixel_height = ceil(height * self.density)
        self.masks.clear()
        self.mask_bytes = 0
        self.entries = []
        for stroke in self.operations:
            left, top, right, bottom = stroke_box(stroke, geo)
            box = self._bounds(left - 1, top - 1, right + 1, bottom + 1)
            if box[0] < box[2] and box[1] < box[3]:
                self.entries.append((stroke, box))

    def _bounds(self, x, y, right, bottom):
        d = self.density
        return (max(0, floor(x * d)), max(0, floor(y * d)), min(self.pixel_width, ceil(right * d)),
                min(self.pixel_height, ceil(bottom * d)))

    def _surface(self, box):
        image = cairo.ImageSurface(cairo.FORMAT_A8, box[2] - box[0], box[3] - box[1])
        image.set_device_scale(self.density, self.density)
        cr = cairo.Context(image)
        cr.translate(-box[0] / self.density, -box[1] / self.density)
        return image, cr

    def _stroke_mask(self, stroke, box, region):
        if stroke in self.masks:
            self.masks.move_to_end(stroke)
            return self.masks[stroke]
        # Reuse small handwriting masks during this gesture. For page-spanning
        # marks, rasterize only the part under the cursor.
        small = (box[2] - box[0]) * (box[3] - box[1]) <= 1_000_000
        if not small:
            box = (max(box[0], region[0]), max(box[1], region[1]),
                   min(box[2], region[2]), min(box[3], region[3]))
        image, cr = self._surface(box)
        self.board._paint_ink(cr, self.view[0], stroke, coverage=True)
        for i in range(self.epoch[stroke], len(self.cuts)):
            cut = self.cuts[i]
            if intersects(stroke_box(cut, self.view[0]), cr.clip_extents()):
                self.board._paint_ink(cr, self.view[0], cut)
        result = image, box[0] / self.density, box[1] / self.density
        if small:
            self.masks[stroke] = result
            self.mask_bytes += image.get_stride() * image.get_height()
            while self.mask_bytes > 8_000_000:
                _, (old, _, _) = self.masks.popitem(last=False)
                self.mask_bytes -= old.get_stride() * old.get_height()
        return result

    def _intersections(self, a, b):
        radius = self.width / 2
        pad = radius + 1
        box = self._bounds(min(a[0], b[0]) - pad, min(a[1], b[1]) - pad,
                           max(a[0], b[0]) + pad, max(a[1], b[1]) + pad)
        if box[0] >= box[2] or box[1] >= box[3]:
            return
        nearby = [(op, rect) for op, rect in self.entries
                  if rect[0] < box[2] and rect[1] < box[3] and rect[2] > box[0] and rect[3] > box[1]]
        if not any(op not in self.targets for op, _ in nearby):
            return
        visible, cr = self._surface(box)
        self.board._brush(cr, self.width)
        if a == b:
            cr.arc(*a, radius, 0, tau)
            cr.fill()
        else:
            cr.move_to(*a)
            cr.line_to(*b)
            cr.stroke()
        self._collect(box, nearby, visible, cr)

    def _collect(self, box, nearby, visible, cr):
        overlap, test = self._surface(box)
        cr.set_operator(cairo.OPERATOR_DEST_OUT)
        # Work front to back. Transparent strokes leave a proportion visible.
        for op, rect in reversed(nearby):
            mask, left, top = self._stroke_mask(op, rect, box)
            if op not in self.targets:
                test.set_operator(cairo.OPERATOR_CLEAR)
                test.paint()
                test.set_operator(cairo.OPERATOR_OVER)
                test.set_source_surface(visible, box[0] / self.density, box[1] / self.density)
                test.mask_surface(mask, left, top)
                overlap.flush()
                if bytes(overlap.get_data()).strip(b"\x00"):
                    self.targets.add(op)
            cr.mask_surface(mask, left, top)

    def rectangle(self, rect):
        self._prepare_view()
        left, top, right, bottom = self._bounds(*rect)
        for y in range(top, bottom, 256):
            for x in range(left, right, 256):
                box = x, y, min(x+256, right), min(y+256, bottom)
                nearby = [(op, r) for op, r in self.entries
                          if r[0] < box[2] and r[2] > x and r[1] < box[3] and r[3] > y]
                if any(op not in self.targets for op, _ in nearby):
                    visible, cr = self._surface(box)
                    cr.set_source_rgb(1, 1, 1)
                    cr.paint()
                    self._collect(box, nearby, visible, cr)
        return self.targets

    def advance(self, point):
        self._prepare_view()
        before = len(self.targets)
        a = self.last
        for line in self.lines:
            if line not in self.targets and line.hit_sweep(a, point, self.width / 2, self.view[0]):
                self.targets.add(line)
        dx, dy = point[0] - a[0], point[1] - a[1]
        # Bound temporary rasters even when sparse input spans the entire page.
        count = max(1, ceil(hypot(dx, dy) / 96))
        for i in range(1, count + 1):
            b = self.last[0] + dx * i / count, self.last[1] + dy * i / count
            self._intersections(a, b)
            a = b
        self.last = point
        if len(self.targets) != before:
            self.board._invalidate()


def _reserve_drag_pixels(size):
    # Prepare raw memory only. ctypes releases the GIL while the OS backs
    # these pages. All Cairo and GTK work stays on the drawing thread.
    import ctypes
    import mmap
    data = mmap.mmap(-1, size)
    ctypes.memset(ctypes.addressof(ctypes.c_char.from_buffer(data)), 0, size)
    return data


class _DragLayer:
    """One temporary backing image for the current drag only."""
    _pool = None

    def __init__(self, width, height, scale):
        from concurrent.futures import ThreadPoolExecutor
        if _DragLayer._pool is None:
            _DragLayer._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drag-buffer")
        self.spec = width, height, scale
        self.pending = self._pool.submit(_reserve_drag_pixels, width * height * 4)
        from weakref import finalize
        finalize(self, self.pending.cancel)
        self.image = self.stamp = None
        self.first = 0

    def ready(self):
        if self.pending is not None and self.pending.done():
            task, self.pending = self.pending, None
            width, height, scale = self.spec
            try:
                self.image = cairo.ImageSurface.create_for_data(
                    task.result(), cairo.FORMAT_ARGB32, width, height)
                self.image.set_device_scale(scale, scale)
            except (MemoryError, OSError, ImportError, cairo.Error):
                self.image = None
        return self.image is not None


class BoardCanvas(Gtk.DrawingArea):
    MIN_ZOOM = 0.5
    MAX_ZOOM = 10.0

    def __init__(self, on_change, on_stroke=None, on_size_scroll=None, on_page_press=None):
        super().__init__()
        self._changed = on_change
        self._on_stroke = on_stroke
        self._on_page_press = on_page_press
        self.edge_tap = self._edge_action = None
        self._dismiss_press = None
        self._on_size_scroll = on_size_scroll
        self._wheel = WheelInput()
        self._page = None
        self._paint_grid = None
        self._strokes = []
        self._has_ink = None
        self._active = None
        self._origin = None
        self._pan_start = None
        self._cache = None
        self._cache_spec = None
        self._under = {}
        self._web_stills = {}
        self.zoom = 1.0
        self._imported_page = False
        self.scroll_cue = Gtk.DrawingArea(width_request=14)
        self.scroll_cue.connect("draw", self._draw_scroll_cue)
        self.connect("size-allocate", lambda *_: self.scroll_cue.queue_draw())
        self.trash = self.parking = None
        self.on_park_view_changed = None
        self._pan = (0.0, 0.0)
        self._mask = None
        self._mask_geometry = None
        self._raw = None
        self._opacity = 1.0
        self._dark = False
        self._color = (0.06, 0.44, 0.36)
        self._width = 4.0
        self._cursor_width = self._width
        self._resize_tick = 0
        self._brush_position = None
        self._erasing = False
        self._eraser_mode = "brush"
        self._sweep = None
        self._eraser_width = 24.0
        self.on_edit_table = None
        self.on_edit_text = None
        self.on_select_text = None
        self.on_finish_text = None
        self.on_text_view_changed = self.on_web_view_changed = None
        self.playback_layer = None
        self.selected_text = None
        self.editing_text = False
        self._last_text_click = None
        self._text_tool = False
        self._items = None
        self._linked_items = ()
        self._text_drag = None
        self._hover_cursor = "text"
        self.pan_tool = False
        self.snap_rotation = False
        self.tool_widths = {}
        self.line_ink = None
        self.line_style = None
        self.line_draft = None
        self.quick_arrow = None
        self.quick_arrow_used = False
        self.code_tool = False
        self.editing_code = None
        self.code_positions = {}
        self.code_pan = self.code_thumb_drag = None
        self.code_origin = self.code_preview = None
        self.on_new_code = self.on_edit_code = self.on_edit_calculator = None
        self.on_page_link = self.on_open_link = None
        self.calculator_frame = None
        self.shape_kind = self.shape_fill = None
        self.placement_press = None
        self.place_at = None
        self.placement_generation = 0
        self.on_placement_canceled = None
        self.on_shape_created = None
        self._pointer_tool = False
        self.crop = None
        self.on_selection = None
        self.on_marquee = None
        self.clock_frame = None
        self._selection = PointerSelection(self)

        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_can_focus(True)
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK |
                        Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("scroll-event", self._scroll)
        self.connect("enter-notify-event", self._track_brush)
        self.connect("leave-notify-event", self._track_brush)
        self.connect("motion-notify-event", self._track_brush)
        self.connect("motion-notify-event", self._text_hover)
        self.connect("draw", self._draw)
        self.connect("realize", self._realized)
        # GTK unifies primary mouse, stylus and touch sequences for this gesture.
        self._drag = Gtk.GestureDrag.new(self)
        self._drag.set_button(Gdk.BUTTON_PRIMARY)
        self._drag.connect("drag-begin", self._begin)
        self._drag.connect("drag-update", self._move)
        self._drag.connect("drag-end", self._end)
        self._drag.connect("cancel", lambda *_: self._cancel())
        self._pinch = Gtk.GestureZoom.new(self)
        self._pinch.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._pinch.connect("begin", self._pinch_begin)
        self._pinch.connect("update", self._pinch_update)
        self._pinch_view = None
        self._middle = Gtk.GestureDrag.new(self)
        self._middle.set_button(Gdk.BUTTON_MIDDLE)
        self._middle.connect("drag-begin", self._pan_begin)
        self._middle.connect("drag-update", self._pan_move)
        self._middle.connect("drag-end", self._pan_end)
        self._middle.connect("cancel", lambda *_: self._pan_cancel())

    def set_page(self, surface, strokes, paint_grid=None, *, imported=False, code_positions=None):
        self.cancel_placement()
        self._cancel()
        self.clear_selection()
        self.code_positions = code_positions if code_positions is not None else {}
        self._imported_page = imported
        self._page, self._strokes = surface, strokes
        self._web_stills.clear()
        self._paint_grid = paint_grid
        self._has_ink = None
        self._items = None
        self._linked_items = ()
        self.select_text(None)
        self._last_text_click = None
        self.fit()

    def orientation_change(self, before, after):
        previous = self._strokes[-1] if self._strokes else None
        if isinstance(previous, OrientationChange) and previous.before == after:
            return OrientationChange(before, after, previous.resized, previous.original)
        items, ink = self.visible_items(), tuple(self._visible_operations(False))
        original = PageAddition(items, ink, layer_order(self._strokes, items, ink))
        # Keep the content proportional. Scale down only when the group needs room.
        geo = (0, 0, 1, before[1] / before[0])
        if not items and not any(not mark.eraser for mark in ink):
            return OrientationChange(before, after, original, original)
        left, y, width, height = group_bounds(items + ink, geo)
        right = left + width
        top, bottom = y / geo[3], (y + height) / geo[3]
        ratio = (before[0] / before[1]) / (after[0] / after[1])
        sx = min(ratio ** .5, 1 / max(1e-9, right - left), ratio / max(1e-9, bottom - top))
        sy = sx / ratio
        def offset(low, high, scale):
            start = (low + high - (high - low) * scale) / 2
            start = max(0, min(start, 1 - (high - low) * scale))
            return start - low * scale
        transform = Transform(sx, sy, offset(left, right, sx), offset(top, bottom, sy))
        def resize_stroke(stroke):
            cuts = tuple(resize_stroke(cut) for cut in stroke.cuts)
            return replace(transform.stroke(stroke, cuts), brush_aspect=stroke.brush_aspect)
        items = tuple(replace(item.copy_at(transform.point(item.pos), sx), key=item.key,
                              group_clip=transform.group_clip(item.group_clip))
                      for item in original.items)
        resized = PageAddition(items, tuple(resize_stroke(stroke) for stroke in original.ink), original.order)
        return OrientationChange(before, after, original, resized)

    def replace_background(self, surface, paint_grid=None):
        """Repaint the page at the existing zoom and pan, retaining its annotations."""
        self._page = surface
        self._paint_grid = paint_grid
        self.queue_draw()

    def set_ink(self, color, width, opacity=1.0):
        color = color.removeprefix("#")
        if len(color) != 6 or width <= 0 or not 0 <= opacity <= 1:
            raise ValueError("Expected six-digit ink color, positive width and opacity from 0 to 1")
        rgb = tuple(int(color[i:i + 2], 16) / 255 for i in (0, 2, 4))
        resized = width != self._width
        changed = self._color != rgb or resized
        self._color = rgb
        self._width = float(width)
        self._opacity = float(opacity)
        if not self._erasing:
            if resized:
                self._resize_brush_cursor(width)
            elif changed:
                self._damage_cursor()

    def _resize_brush_cursor(self, width, *, animate=True):
        if self._resize_tick:
            self.remove_tick_callback(self._resize_tick)
            self._resize_tick = 0
        if (not animate or not self.get_mapped() or self._active or self._sweep or
                self._pan_start is not None or self._pointer_tool or self._text_tool or
                not self.get_settings().get_property("gtk-enable-animations")):
            self._set_cursor_width(width)
            return

        start_width = self._cursor_width
        start_time = monotonic()

        def advance(widget, clock):
            progress = min(1, (monotonic() - start_time) / .22)
            if progress == 1:
                self._set_cursor_width(width)
                self._resize_tick = 0
                return False
            diameter = width + (start_width - width) * (1 - progress) ** 2
            self._set_cursor_width(diameter)
            return True

        self._resize_tick = self.add_tick_callback(advance)

    def _set_cursor_width(self, width):
        self._damage_cursor()
        self._cursor_width = width
        self._damage_cursor()

    def set_dark(self, active):
        self._dark = bool(active)
        self._invalidate()

    def set_eraser(self, active, width, mode="brush"):
        """Choose the primary drag tool; eraser diameter is measured in screen pixels."""
        if not 0 < width < float("inf"):
            raise ValueError("Expected a positive eraser diameter")
        if mode not in ("brush", "stroke"):
            raise ValueError("Expected brush or stroke eraser mode")
        if self._erasing != bool(active) or self._eraser_mode != mode:
            self._cancel_ink()
        switched = self._erasing != bool(active)
        resized = width != self._eraser_width
        self._erasing = bool(active)
        if active:
            self.set_pointer_tool(False)
            self._text_tool = False
            self.select_text(None)
        self._eraser_mode = mode
        self._eraser_width = float(width)
        if switched:
            self._resize_brush_cursor(width if active else self._width, animate=False)
        elif active and resized:
            self._resize_brush_cursor(width)
        self._cursor()

    def set_text_tool(self, active):
        if self._text_tool != bool(active):
            self._cancel_ink()
        if self._text_tool and not active:
            self.clear_selection()
        self._text_tool = bool(active)
        self._hover_cursor = "default" if self._pointer_tool and not active else "text"
        if active:
            self.set_pointer_tool(False)
            self._erasing = False
        elif not self._pointer_tool:
            self.select_text(None)
            self._last_text_click = None
        self._cursor()

    def select_text(self, item):
        if self.selected_text is not item:
            self.selected_text = item
            self._last_text_click = None
            self.queue_draw()
            if self.on_select_text:
                self.on_select_text(item)
            if self._text_tool:
                objects = (item,) if item is not None else ()
                if self.selected_objects != frozenset(objects):
                    self._selection.select(objects)

    def set_pan_tool(self, active):
        if active != self.pan_tool:
            self._cancel()
            self.pan_tool = active
            self._cursor()

    def set_shape_tool(self, kind, fill=None):
        self.shape_fill = fill
        if self.shape_kind != kind:
            self._cancel_ink()
            self.shape_kind = kind
            self._cursor()

    def set_pointer_tool(self, active):
        if self._pointer_tool == bool(active):
            return
        self._cancel_ink()
        self._pointer_tool = bool(active)
        self.clear_selection()
        if active:
            self._text_tool = self._erasing = False
            self.select_text(None)
        self._hover_cursor = "default" if active else "text"
        self._cursor()

    @property
    def selected_objects(self):
        return self._selection.objects

    @property
    def table_range(self):
        """Inclusive row/column bounds, or None for the entire table."""
        drag = self._selection.drag
        return drag.cells if drag and drag.cells is not None else self._selection.table_range

    def set_table_range(self, region):
        if region is not None:
            item = next(iter(self.selected_objects)) if len(self.selected_objects) == 1 else None
            if not isinstance(item, TableItem):
                return
        if region != self._selection.table_range:
            self._selection.table_range = region
            self.queue_draw()
            if self.on_selection:
                self.on_selection()

    @property
    def crop_target(self):
        if self.is_grouped_selection():
            return self._selection.group_frame()
        if len(self.selected_objects) == 1:
            item, = self.selected_objects
            if isinstance(item, (ImageItem, TableItem)) or (isinstance(item, ShapeItem) and item.kind in AXES):
                return item

    @property
    def selected_image(self):
        if len(self.selected_objects) == 1 and not self.is_grouped_selection():
            item = next(iter(self.selected_objects))
            if isinstance(item, ImageItem):
                return item
        return None

    def selection_changed(self):
        self.crop = None
        if self._last_text_click and self._last_text_click[2] not in self.selected_objects:
            self._last_text_click = None
        if self._pointer_tool or self._text_tool:
            item = next(iter(self.selected_objects)) if len(self.selected_objects) == 1 and not self.is_grouped_selection() else None
            self.select_text(item if isinstance(item, TextItem) else None)
        if self.on_selection:
            self.on_selection()

    def finish_crop(self, apply=True):
        crop, self.crop = self.crop, None
        if crop and isinstance(crop.original, GroupFrame):
            self._selection.finish_clip(apply and crop.draft != crop.original)
            return
        if crop and apply and (crop.draft.source_box != crop.original.source_box or crop.draft.pos != crop.original.pos):
            self._commit_pointer(ItemChange(crop.original, crop.draft), (crop.draft,))
        else:
            self.queue_draw()
            if self.on_selection:
                self.on_selection()

    @property
    def selected_shape(self):
        return self._selection.single_shape()

    def style_shape(self, original, **changes):
        if original is not None and self.selected_shape is original:
            if any(getattr(original, key) != value for key, value in changes.items()):
                item = replace(original, **changes)
                self._commit_pointer(ItemChange(original, item), (item,))

    def selected_stroke(self):
        if len(self.selected_objects) == 1:
            item = next(iter(self.selected_objects))
            if isinstance(item, LineItem) or (isinstance(item, Stroke) and not item.eraser):
                return item
        return None

    def selected_width(self):
        item = self.selected_stroke() or self.selected_shape
        if item is not None:
            return item.width if isinstance(item, Stroke) else item.line
        return None

    def set_selected_width(self, width):
        current = self.selected_width()
        if current is None or width <= 0 or abs(current - width) < 1e-10:
            return
        item, = self.selected_objects
        updated = replace(item, width=width) if isinstance(item, Stroke) else replace(item, line=width)
        self._replace_stroke(item, updated)

    def set_stroke_color(self, item, rgb, opacity):
        if item is None or self.selected_stroke() is not item:
            return
        # GTK's color editor can round-trip a channel with a small rounding error.
        if any(abs(a - b) > 1e-7 for a, b in zip((*item.rgb, item.opacity), (*rgb, opacity))):
            self._replace_stroke(item, replace(item, rgb=rgb, opacity=opacity))

    def _replace_stroke(self, item, updated):
        if isinstance(item, Stroke):
            change = GroupChange((InkPlacement(item, updated, item),), ())
        else:
            change = ItemChange(item, updated)
        self._commit_pointer(change, (updated,))

    def selection_rect(self):
        return self._selection.rect()

    def is_grouped_selection(self):
        return self._selection.grouped()

    def group_selection(self):
        if len(self.selected_objects) < 2 or self.is_grouped_selection():
            return False
        return self._set_group(uuid4().hex)

    def ungroup_selection(self):
        if not self.is_grouped_selection():
            return False
        return self._set_group(None)

    def _set_group(self, group_id):
        if (self._selection.drag or self.crop or self.editing_text or self.editing_code is not None
                or (self.trash and self.trash.active)):
            return False
        # Ungrouping removes the shared crop. Keep each layer and each eraser in its
        # existing slot, and share image data and live session keys.
        ink, items, selected = [], [], []
        for item in self.selected_objects:
            updated = replace(item, group_id=group_id, group_clip=None)
            if isinstance(item, Stroke):
                ink.append(InkPlacement(item, updated, item))
            else:
                items.append((item, updated))
            selected.append(updated)
        self._commit_pointer(GroupChange(tuple(ink), tuple(items)), selected)
        return True

    def can_flip_selection(self):
        selected = self.selected_objects
        if not selected or self.crop or self.editing_text or self.editing_code is not None:
            return False
        # A group can still reflect its layout while keeping its contents readable.
        # WebItem includes Desmos. A pinned snapshot is an ordinary ImageItem.
        return len(selected) > 1 or not isinstance(next(iter(selected)), (CodeItem, TableItem, WebItem))

    def nudge_selection(self, dx, dy):
        """Move the selection in screen pixels without entering drag or parking mode."""
        if (not self.selected_objects or self.crop or self._selection.drag or self._text_drag
                or self.editing_text or self.editing_code is not None or (self.trash and self.trash.active)):
            return
        ox, oy, pw, ph = self._geometry()
        x, y, w, h = self.selection_rect()

        def step(delta, start, room):
            # Clamp only the requested direction, even for oversized groups.
            if delta > 0:
                return min(delta, max(0, max(0, room)-start))
            return max(delta, min(0, min(0, room)-start))

        dx, dy = step(dx, x-ox, pw-w), step(dy, y-oy, ph-h)
        if abs(dx)+abs(dy) < 1e-7:
            return
        plan = TransformPlan(self, self.selected_objects)
        change = plan.apply(Transform(dx=dx/pw, dy=dy/ph))
        self._commit_pointer(change, [p.after for p in change.ink] + [item for _, item in change.items])

    def flip_selection(self, horizontal):
        if not self.can_flip_selection() or self._selection.drag or (self.trash and self.trash.active):
            return False
        previous = self._strokes[-1] if self._strokes else None
        bounds = self.parking.bounds() if self.parking else self._geometry()
        shape = self.selected_shape
        if shape and shape.kind in AXES:
            original = previous.original if isinstance(previous, GraphFlip) and previous.after is shape else shape
            updated = original.reflect_axes(self._geometry(), bounds, shape.flip_x ^ horizontal,
                                            shape.flip_y ^ (not horizontal))
            self._commit_pointer(GraphFlip(shape, updated, original), (updated,))
            return True

        plan = TransformPlan(self, self.selected_objects)
        x_flip = y_flip = None
        if isinstance(previous, FlipChange) and previous.matches(self.selected_objects):
            x_flip, y_flip = previous.horizontal, previous.vertical
        transform = x_flip if horizontal else y_flip
        if transform is None:
            transform = plan.edge_flip(self.selection_rect(), bounds, horizontal)
        moved = plan.apply(transform)
        change = FlipChange(moved.ink, moved.items, transform if horizontal else x_flip,
                            y_flip if horizontal else transform)
        self._commit_pointer(change, [p.after for p in change.ink] + [item for _, item in change.items])
        return True

    def clear_selection(self):
        if self.on_marquee:
            self.on_marquee(None)
        if not self.selected_objects and not self._selection.drag:
            return False
        self._selection.cancel()
        self._selection.select(())
        return True

    def delete_selection(self):
        if not self.selected_objects:
            return False
        self._selection.cancel()
        self._commit_pointer(RemovedStrokes(self.selected_objects), ())
        return True

    def _commit_pointer(self, operation, selected, *, keep_ink=False):
        self._strokes.append(operation)
        self._has_ink = self._items = None
        self._selection.select(selected)
        self._invalidate(keep_ink=keep_ink)
        if self._on_stroke:
            self._on_stroke()
        self._changed()

    def top_hit(self, x, y):
        geometry = self._geometry()
        probe = fallback = None
        for obj in reversed(visible_layers(self._strokes)):
            if obj.group_clip:
                if not inside_group(obj, x, y, geometry):
                    continue
                # A crop may contain only the gap between two objects.
                # Keep it recoverable without blocking visible content.
                if fallback is None:
                    fallback = obj
            if isinstance(obj, Stroke):
                if probe is None:
                    probe = self._ink_probe(x, y)
                if obj in probe.targets:
                    return obj
            elif obj.contains(x, y, geometry):
                return obj
        return fallback

    def _ink_probe(self, x, y):
        probe = StrokeSweep(self, (x, y), width=5)
        probe._prepare_view()
        probe._intersections((x,y), (x,y))
        return probe

    def pointer_ink_hit(self, x, y):
        probe = self._ink_probe(x, y)
        return next((op for op in reversed(probe.operations) if op in probe.targets), None)

    def pointer_ink_in(self, box):
        return StrokeSweep(self, box[:2]).rectangle(box)

    def text_rect(self, item):
        drag = self._text_drag
        if drag and drag.item is item and drag.preview:
            item = drag.preview
        return item.rect(self._geometry())

    def new_text_item(self, pos, color, size):
        geometry = self._geometry()
        fit_width = geometry[2] / self.zoom
        width = min(fit_width, max(120, min(320, fit_width * .38)))
        item = TextItem("", color, float(size), pos, fit_width, width=width)
        return replace(item, pos=item.clamp(pos, geometry))

    def visible_items(self):
        if self._items is None:
            self._items = visible_page_items(self._strokes)
            self._linked_items = tuple(item for item in self._items if
                                       (isinstance(item, TextItem) and any(s.link for s in item.spans))
                                       or (isinstance(item, ImageItem) and item.links))
            if self._web_stills:
                self._web_stills = {item: data for item, data in self._web_stills.items() if item in self._items}
        return self._items

    def _visible_texts(self):
        return tuple(item for item in self.visible_items() if isinstance(item, TextItem))

    def can_move_layer(self, action):
        objects = visible_layers(self._strokes)
        return moved_layers(objects, self.selected_objects, action) != objects

    def move_layer(self, action):
        objects = visible_layers(self._strokes)
        order = moved_layers(objects, self.selected_objects, action)
        if objects == order:
            return False
        self._commit_pointer(LayerChange(order), self.selected_objects)
        return True

    def insert_items(self, items, ink=(), order=()):
        addition = PageAddition(tuple(items), tuple(ink), order)
        self._commit_pointer(addition, (*addition.items, *addition.ink))

    def commit_text_item(self, before, after):
        """Commit an editor or transform draft as a single page history operation."""
        if self._page is None or before is not None and before not in self._visible_texts():
            return None
        if after is not None and not after.text.strip():
            after = None
        if after is not None:
            color = after.color.removeprefix("#").lower()
            if (len(color) not in (6, 8) or not 0 < after.size < float("inf")
                    or after.width is not None and not 0 < after.width < float("inf")
                    or after.align not in ("left", "center", "right")):
                raise ValueError("Invalid text color, size, width or alignment")
            int(color, 16)
            after = replace(after, color="#" + color, key=before.key if before else after.key)
            if before and vars(before) == vars(after):
                return before
            after = replace(after, pos=after.clamp(after.pos, self._geometry()))
        if after is None and before is None or before and after and vars(before) == vars(after):
            return before
        self._strokes.append(ItemChange(before, after))
        if before is None or after is None:
            self._cache = None
        self._items = None
        self._linked_items = ()
        if self._pointer_tool and before in self.selected_objects:
            self._selection.select((after,) if after else ())
        elif self._text_tool:
            self.select_text(after)
        self.queue_draw()
        if self._on_stroke:
            self._on_stroke()
        self._changed()
        return after

    def apply_text(self, item, pos, text, color, size):
        """Commit a native editor result at a normalized page position."""
        if self._page is None or text is None:
            return item
        if item is not None and item not in self._visible_texts():
            return None
        geometry = self._geometry()
        if item is None:
            updated = TextItem(text, color, float(size), pos, geometry[2] / self.zoom)
        else:
            updated = replace(item, text=text, color=color, size=float(size), pos=pos,
                              spans=item.spans if text == item.text else ())
        return self.commit_text_item(item, updated)

    def refresh_ink(self, change=None):
        """Rebuild the visible annotation layer after undo or redo."""
        self._cancel_ink()
        self._has_ink = None
        self._items = None
        self._linked_items = ()
        self._selection.restore()
        if self.selected_text:
            selection = next((item for item in self._visible_texts()
                              if item.key is self.selected_text.key), None)
            self.select_text(selection)
        self._last_text_click = None
        self._invalidate(keep_ink=self._refresh_stroke(change))

    def has_ink(self):
        """Whether the current page contains any visible annotations."""
        if self._page is None:
            return False
        if self.visible_items():
            return True
        if self._has_ink is None:
            cuts = []
            self._has_ink = False
            for stroke in reversed(self._visible_operations(include_preview=False)):
                if stroke.eraser:
                    cuts.append(stroke)
                elif stroke.opacity and (not (cuts or stroke.cuts or stroke.clip) or self._survives_brushes(stroke, cuts)):
                    self._has_ink = True
                    break
        return self._has_ink

    def _survives_brushes(self, stroke, cuts):
        # Evaluate pen coverage in page space, including areas outside the viewport.
        # Capture-scale rendering preserves tiny details drawn while zoomed in.
        width = max(self._page.get_width(), 1 / stroke.sample_scale if stroke.sample_scale else 1)
        height = width * self._page.get_height() / self._page.get_width()
        geometry = (0, 0, width, height)

        def bounds(mark):
            left, top, right, bottom = stroke_box(mark, geometry)
            return (max(0, floor(left - 1)), max(0, floor(top - 1)),
                    min(ceil(width), ceil(right + 1)), min(ceil(height), ceil(bottom + 1)))

        def intersects(a, b):
            return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]

        ink = bounds(stroke)
        overlaps = [(cut, box) for cut in cuts if intersects(ink, box := bounds(cut))]
        if not overlaps and not (stroke.cuts or stroke.clip):
            return True
        for y in range(ink[1], ink[3], 512):
            for x in range(ink[0], ink[2], 512):
                tile = (x, y, min(x + 512, ink[2]), min(y + 512, ink[3]))
                alpha = cairo.ImageSurface(cairo.FORMAT_A8, tile[2] - x, tile[3] - y)
                cr = cairo.Context(alpha)
                cr.translate(-x, -y)
                self._paint_ink(cr, geometry, stroke)
                for cut, box in reversed(overlaps):
                    if intersects(tile, box):
                        self._paint_ink(cr, geometry, cut)
                alpha.flush()
                if bytes(alpha.get_data()).strip(b"\x00"):
                    return True
        return False

    def clear_ink(self):
        self._cancel_ink()
        self.clear_selection()
        if not self.has_ink():
            return
        targets = {op for op in self._visible_operations() if not op.eraser}
        targets.update(self.visible_items())
        self._strokes.append(RemovedStrokes(frozenset(targets)))
        self._items = self._linked_items = ()
        self._web_stills.clear()
        self.select_text(None)
        self._has_ink = False
        self._invalidate()
        if self._on_stroke:
            self._on_stroke()
        self._changed()

    def _realized(self, widget):
        self.get_window().set_event_compression(False)
        self._cursor()

    def _link_at(self, hit, x, y):
        geometry = self._geometry()
        ox, oy, pw, ph = geometry
        if not (ox <= x <= ox + pw and oy <= y <= oy + ph):
            return None
        if isinstance(hit, (TextItem, ImageItem)):
            return hit.link_at(x, y, geometry)
        if hit is None and self.on_page_link:
            return self.on_page_link(x, y, geometry)
        return None

    def _over_link(self, x, y):
        # Run the more expensive layer/ink hit test only over a possible link.
        self.visible_items()
        if self._link_at(None, x, y) or any(self._link_at(item, x, y) for item in self._linked_items):
            return self._link_at(self.top_hit(x, y), x, y)
        return None

    def _text_hover(self, widget, event):
        if self._pointer_tool and self._page is not None and self._pan_start is None:
            rect = self.selection_rect()
            part = self._selection.handle(rect, event.x, event.y) if rect else None
            if self.calculator_frame:
                part = self.calculator_frame.action_at(event.x, event.y)
                if part:
                    part = part.removeprefix("crop-")
            target = self._selection.group_frame(rect) if self.is_grouped_selection() else self.crop_target
            if target:
                edge = self.crop.action if self.crop else ImageCrop(target).hit(self._geometry(), event.x, event.y)
                if edge in ("n", "s", "w", "e") or (not part and self.selected_image):
                    part = edge
            if self._selection.drag and self._selection.drag.moving:
                part = self._selection.drag.action
            if self.clock_frame:
                hit = self.clock_frame.hit(event.x, event.y)
                if hit:
                    part = hit[1]
            name = "ns-resize" if part in ("n", "s") else TEXT_CURSORS.get(part, "move" if part == "move" else "default")
            if (part in (None, "body") and not self._selection.drag
                    and self.on_open_link and self._over_link(event.x, event.y)):
                name = "pointer"
            if name != self._hover_cursor:
                self._hover_cursor = name
                self._cursor()
            return False
        if not self._text_tool or self.editing_text or self._page is None or self._pan_start is not None:
            return False
        name = "text"
        if self._text_drag and self._text_drag.item:
            action = self._text_drag.action
        else:
            geo = self._geometry()
            action = handle_at(self.selected_text.rect(geo), event.x, event.y) if self.selected_text else None
            if not action and any(inside_group(item, event.x, event.y, geo) and item.contains(event.x, event.y, geo)
                                  for item in reversed(self._visible_texts())):
                action = "body"
        if action:
            name = TEXT_CURSORS[action]
        if name != self._hover_cursor:
            self._hover_cursor = name
            self._cursor()
        return False

    def _damage_cursor(self):
        if self._brush_position is not None:
            x, y = self._brush_position
            pad = ceil(self._cursor_width / 2) + 3
            self.queue_draw_area(floor(x) - pad, floor(y) - pad, 2 * pad + 1, 2 * pad + 1)

    def _track_brush(self, widget, event):
        self._damage_cursor()
        self._brush_position = None if event.type == Gdk.EventType.LEAVE_NOTIFY else (event.x, event.y)
        self._damage_cursor()
        return False

    def _paint_brush_cursor(self, cr):
        if (self._brush_position is None or self._pan_start is not None
                or self._text_tool or self._pointer_tool or self.shape_kind or self.line_style or self.code_tool or self.pan_tool):
            return
        x, y = self._brush_position
        radius = self._cursor_width / 2
        cr.save()
        cr.new_path()  # Cairo otherwise connects the previous current point to the tip.
        if self._erasing:
            cr.arc(x, y, radius, 0, tau)
            cr.set_line_width(2.5)
            cr.set_source_rgba(1, 1, 1, .95)
            cr.stroke_preserve()
            cr.set_line_width(1)
            cr.set_source_rgba(0, 0, 0, .85)
            cr.stroke()
        else:
            cr.arc(x, y, radius + .5, 0, tau)
            cr.set_line_width(1)
            edge = 1 if sum(self._color) < 1.5 else 0
            cr.set_source_rgba(edge, edge, edge, .65)
            cr.stroke()
            cr.arc(x, y, radius, 0, tau)
            cr.set_source_rgb(*self._color)
            cr.fill()
        cr.restore()

    def _cursor(self):
        window = self.get_window()
        if window:
            self._damage_cursor()
            if self._pan_start is not None:
                name = "grabbing"
            elif self.pan_tool:
                name = "grab"
            elif self.line_style or self.shape_kind or self.place_at or self.code_tool:
                name = "crosshair"
            elif self._text_tool or self._pointer_tool:
                name = self._hover_cursor
            else:
                # The brush tip is drawn on the board even when typing hides the OS cursor.
                window.set_cursor(Gdk.Cursor.new_for_display(self.get_display(), Gdk.CursorType.BLANK_CURSOR))
                return
            window.set_cursor(Gdk.Cursor.new_from_name(self.get_display(), name))

    def _size(self):
        return self.get_allocated_width(), self.get_allocated_height()

    def _geometry(self):
        width, height = self._size()
        pw, ph = self._page.get_width(), self._page.get_height()
        padding = min(24, width * 0.035, height * 0.035)
        scale = max(1, height - 2 * padding) / ph
        # Portrait paper opens at the top, whether blank or imported.
        # Landscape blanks still fit height and imported slides fit both axes.
        worksheet = ph > pw or (self._imported_page and pw / ph < 1.6)
        if worksheet or self._imported_page:
            fit_width = max(1, width - 2 * padding) / pw
            scale = fit_width if worksheet else min(scale, fit_width)
        w, h = pw * scale * self.zoom, ph * scale * self.zoom
        limit_x = max(0.0, (w - width) / 2 + padding)
        limit_y = max(0.0, (h - height) / 2 + padding)
        px = min(limit_x, max(-limit_x, self._pan[0]))
        origin_offset = limit_y if worksheet else 0.0
        py = min(limit_y, max(-limit_y, self._pan[1] + origin_offset))
        self._pan = px, py - origin_offset
        return (width - w) / 2 + px, (height - h) / 2 + py, w, h

    def _vertical_view(self):
        """Visible page interval, excluding the empty padding at either end."""
        if self._page is None:
            return None
        _, top, _, height = self._geometry()
        above = max(0, -top)
        below = max(0, top + height - self._size()[1])
        if max(above, below) < .5:
            return None
        start = above / height if above >= .5 else 0.
        end = 1 - below / height if below >= .5 else 1.
        return start, end

    def _draw_scroll_cue(self, widget, cr):
        # This narrow strip sits outside the board, even when zoomed into live content.
        cr.set_source_rgb(*self._background())
        cr.paint()
        view = self._vertical_view()
        height = widget.get_allocated_height()
        if not view or height < 48:
            return
        start, end = view
        scale = widget.get_allocated_width() / 14
        cr.scale(scale, scale)
        height /= scale
        x = 7
        color = (.50, .83, .77) if self._dark else (.12, .38, .33)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_source_rgba(*color, .92)
        cr.set_line_width(2)
        for enabled, y, sign in ((start > 0, 8, 1), (end < 1, height-8, -1)):
            if enabled:
                cr.move_to(x-4, y+4*sign)
                cr.line_to(x, y)
                cr.line_to(x+4, y+4*sign)
                cr.stroke()
        track = height - 40
        cr.set_source_rgba(*color, .16)
        cr.move_to(x, 20)
        cr.line_to(x, height-20)
        cr.stroke()
        cr.set_source_rgba(*color, .68)
        cr.set_line_width(4)
        cr.move_to(x, 20 + start*track)
        cr.line_to(x, 20 + end*track)
        cr.stroke()

    def fit(self):
        self._cancel()
        self.zoom = 1.0
        self._pan = (0.0, 0.0)
        self._invalidate()
        self._changed()

    def zoom_step(self, direction):
        w, h = self._size()
        self._zoom_at(direction, w / 2, h / 2)

    def _zoom_at(self, direction, x, y):
        self.set_zoom(self.zoom * 1.25 ** direction, x, y)

    def set_zoom(self, value, x=None, y=None):
        if self._page is None:
            return
        value = round(min(self.MAX_ZOOM, max(self.MIN_ZOOM, value)), 6)
        if abs(value - 1) < 0.00001:
            value = 1.0
        if value == self.zoom:
            return
        self._cancel()
        ox, oy, _, _ = self._geometry()
        factor = value / self.zoom
        if x is None or y is None:
            vw, vh = self._size()
            x, y = vw / 2, vh / 2
        self.zoom = value
        self._pan = (0.0, 0.0)
        base_x, base_y, _, _ = self._geometry()
        self._pan = (x - (x - ox) * factor - base_x,
                     y - (y - oy) * factor - base_y)
        self._invalidate()
        self._changed()

    def _code_window(self, item, geometry):
        _, top, _, height = item.rect(geometry)
        factor = geometry[2] / item.fit_width
        pad = block_metrics(item)[0]
        first = max(0., -top / factor - pad)
        last = min(height / factor - 2 * pad, (self._size()[1] - top) / factor - pad)
        return first, max(1., last - first)

    def _code_thumb(self, item, geometry):
        x, top, width, height = item.rect(geometry)
        vw, vh = self._size()
        right = min(x + width, vw)
        y = max(0., top) + 4
        track = min(vh, top + height) - 4 - y
        if track < 8 or right - max(0., x) < 12:
            return None
        inset, viewport = self._code_window(item, geometry)
        if not item.overflows(geometry, viewport):
            return None
        total = item.read_index.tops[-1]
        maximum = total - viewport
        if maximum <= .01:
            return None
        minimum = min(20., track / 2)
        length = max(minimum, min(track - 2, track * viewport / total))
        offset = min(maximum, max(0., self.code_positions.get(item.key, inset)))
        travel = track - length
        return CodeScrollThumb(right - 5, y + travel * offset / maximum, length, travel, maximum, offset)

    def _paint_code_thumb(self, cr, item, geometry):
        # Most pen redraws cover only a few pixels away from the block edge.
        left, _, right, bottom = cr.clip_extents()
        x, y = self._screen(item.pos, geometry)
        edge = min(self._size()[0], x + item.width * geometry[2] / item.fit_width)
        if edge - 4 < left or edge - 6 > right or y > bottom:
            return
        thumb = self._code_thumb(item, geometry)
        if thumb:
            active = self.code_thumb_drag and self.code_thumb_drag[0] is item
            thumb.paint(cr, effective_theme(item.theme) == "dark", active)

    def _grab_code_thumb(self, x, y, touch):
        geometry = self._geometry()
        items = self.visible_items()
        for i in range(len(items) - 1, -1, -1):
            item = items[i]
            if not isinstance(item, CodeItem) or item is self.editing_code:
                continue
            edge = geometry[0] + (item.pos[0] + item.width / item.fit_width) * geometry[2]
            right = min(edge, self._size()[0])
            if not right - (22 if touch else 13) <= x <= right:
                continue
            thumb = self._code_thumb(item, geometry)
            extra = 7 if touch else 2
            if not thumb or not thumb.y - extra <= y <= thumb.y + thumb.length + extra:
                continue
            if not inside_group(item, x, y, geometry):
                continue
            if any(inside_group(front, x, y, geometry) and front.contains(x, y, geometry) for front in items[i + 1:]):
                return False
            if self._pointer_tool and item.group_id and (item.group_clip or len(self._selection.expand_groups((item,))) > 1):
                return False
            if self._pointer_tool and self.selected_objects and abs(x - edge) <= 4:
                rect = self._selection.rect()
                if rect and self._selection.handle(rect, x, y, touch=touch):
                    return False
            self.code_thumb_drag = item, thumb
            self._last_text_click = None
            self.grab_focus()
            self.queue_draw()
            return True
        return False

    def _scrollable_code(self, x, y):
        geometry = self._geometry()
        for item in reversed(self.visible_items()):
            if not inside_group(item, x, y, geometry) or not item.contains(x, y, geometry):
                continue
            if isinstance(item, CodeItem) and item is not self.editing_code:
                _, height = self._code_window(item, geometry)
                if item.overflows(geometry, height) and item.read_index.tops[-1] > height + .01:
                    return item
            break
        return None

    def code_edit_location(self, item, point):
        if item.key not in self.code_positions:
            return None
        geometry = self._geometry()
        left, top, _, _ = item.rect(geometry)
        factor = geometry[2] / item.fit_width
        pad, gutter, _, _ = block_metrics(item)
        inset, height = self._code_window(item, geometry)
        reader = code_reader(item, effective_theme(item.theme))
        offset = reader.clamp(self.code_positions[item.key], height)
        if point is None:
            return reader.location(0., offset)
        return reader.location((point[0] - left) / factor - pad - gutter,
                               offset + (point[1] - top) / factor - pad - inset)

    def _set_code_position(self, item, requested):
        geometry = self._geometry()
        inset, height = self._code_window(item, geometry)
        position = self.code_positions.get(item.key, inset)
        updated = item.read_index.clamp(requested, height)
        if updated != position:
            if abs(updated - inset) < .001:
                self.code_positions.pop(item.key, None)
            else:
                self.code_positions[item.key] = updated
            x, y, w, h = item.rect(geometry)
            self.queue_draw_area(floor(x), floor(y), ceil(w) + 1, ceil(h) + 1)

    def _scroll_code(self, item, delta):
        inset, height = self._code_window(item, self._geometry())
        current = self.code_positions.get(item.key, inset)
        self._set_code_position(item, item.read_index.clamp(current, height) + delta)

    def _scroll(self, widget, event):
        if self._page is None:
            return False
        dx, dy = self._wheel.deltas(event)
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        resize = (modifiers == (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
                  and not (self._text_tool or self._pointer_tool))
        if not modifiers and dy and abs(dy) >= abs(dx):
            item = self._scrollable_code(event.x, event.y)
            if item is not None:
                self._wheel.remainder = 0.
                self._scroll_code(item, dy * 3 * block_metrics(item)[3])
                return True
            # On tall worksheets the wheel follows the scroll cue. Stay in
            # page-scroll mode at either end instead of changing the brush.
            if (self._page.get_height() > self._page.get_width()
                    and (self._vertical_view() or self._pan[1])):
                self._wheel.remainder = 0.
                if event.state & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK):
                    return True
                before = self._pan
                self._pan = before[0], before[1] - dy * 48
                self._geometry()
                if self._pan != before:
                    self._invalidate()
                return True
        if event.state & Gdk.ModifierType.CONTROL_MASK and not resize:
            self._wheel.remainder = 0.0
            if dy:
                self._zoom_at(max(-1, min(1, -dy)), event.x, event.y)
        elif abs(dx) > abs(dy):
            self._cancel()
            self._pan = self._pan[0] - dx * 48, self._pan[1]
            self._geometry()
            self._invalidate()
        elif dy and self._on_size_scroll:
            steps = self._wheel.vertical_steps(dy)
            if steps:
                self._on_size_scroll(steps)
        return True

    def _invalidate(self, *, keep_ink=False):
        if self._selection.drag:
            self._selection.drag.background = None
        self.scroll_cue.queue_draw()
        if self.on_park_view_changed:
            self.on_park_view_changed()
        if not keep_ink:
            self._cache = None
            self._under.clear()
        self.queue_draw()
        self._text_view_changed()
        if self.on_web_view_changed:
            self.on_web_view_changed()
        if self.selected_objects and self.on_selection:
            self.on_selection()

    def _text_view_changed(self):
        if self.on_text_view_changed and self._page is not None and (self.editing_text or self.selected_text):
            self.on_text_view_changed()

    @staticmethod
    def _screen(point, geometry):
        x, y, w, h = geometry
        return x + point[0] * w, y + point[1] * h

    @staticmethod
    def _mid(a, b):
        return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2

    @staticmethod
    def _brush(cr, width):
        cr.set_antialias(cairo.ANTIALIAS_GRAY)
        cr.set_source_rgba(1, 1, 1, 1)
        cr.set_line_width(width)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)

    @classmethod
    def _stable_segment(cls, cr, geometry, stroke, i):
        """Append the curve up to the latest midpoint; earlier curves never change."""
        pts = stroke.points
        end = cls._screen(pts[i], geometry)
        if i == 0:
            cr.arc(*end, stroke.width * geometry[2] / 2, 0, tau)
            cr.fill()
            return
        control = cls._screen(pts[i - 1], geometry)
        if stroke.eraser:
            cr.move_to(*control)
            cr.line_to(*end)
            cr.stroke()
            return
        start = cls._mid(cls._screen(pts[i - 2], geometry), control) if i >= 2 else control
        end = cls._mid(control, end)
        cr.move_to(*start)
        destination = end
        ux, uy = start[0] - control[0], start[1] - control[1]
        vx, vy = end[0] - control[0], end[1] - control[1]
        lu, lv = hypot(ux, uy), hypot(vx, vy)
        # A deliberate corner with well-separated samples should stay a corner.
        # Tiny alternating hand movements are better served by the full spline.
        if min(lu, lv) > 3 * stroke.sample_scale * geometry[2] and (ux * vx + uy * vy) / (lu * lv) > -0.55:
            radius = min(2 * stroke.sample_scale, stroke.width / 2) * geometry[2]
            start = control[0] + ux * radius / lu, control[1] + uy * radius / lu
            end = control[0] + vx * radius / lv, control[1] + vy * radius / lv
            cr.line_to(*start)
        # Quadratic Bezier represented by Cairo's cubic primitive.
        cr.curve_to((start[0] + 2 * control[0]) / 3, (start[1] + 2 * control[1]) / 3,
                    (end[0] + 2 * control[0]) / 3, (end[1] + 2 * control[1]) / 3, *end)
        if destination != end:
            cr.line_to(*destination)
        cr.stroke()

    @classmethod
    def _tail(cls, cr, geometry, stroke):
        last = cls._screen(stroke.points[-1], geometry)
        previous = cls._screen(stroke.points[-2], geometry) if len(stroke.points) > 1 else last
        start = cls._mid(previous, last)
        tip = cls._screen(stroke.tip, geometry) if stroke.tip is not None else last
        if start == tip:
            return
        cr.move_to(*start)
        cr.curve_to((start[0] + 2 * last[0]) / 3, (start[1] + 2 * last[1]) / 3,
                    (tip[0] + 2 * last[0]) / 3, (tip[1] + 2 * last[1]) / 3, *tip)
        cr.stroke()

    @staticmethod
    def _ink_bounds(stroke, geometry):
        left, top, right, bottom = stroke.paint_bounds(geometry)
        return left - 2, top - 2, right + 2, bottom + 2

    @classmethod
    def _paint_ink(cls, cr, geometry, stroke, stable_mask=None, coverage=False, *, damage=None):
        # Build an opaque silhouette then apply the chosen opacity exactly once.
        # The group inherits GTK's damage clip on live updates.
        x, y, w, h = geometry
        cr.save()
        cr.rectangle(x, y, w, h)
        cr.clip()
        if stroke.group_clip:
            clip_group(cr, stroke, geometry)
        if stroke.clip:
            left, top, right, bottom = stroke.clip
            cr.rectangle(x + left * w, y + top * h, (right - left) * w, (bottom - top) * h)
            cr.clip()
        for layer in stroke.fragment_clips:
            for left, top, right, bottom in layer:
                cr.rectangle(x + left * w, y + top * h, (right - left) * w, (bottom - top) * h)
            cr.clip()
        if stable_mask is None:
            left, top, right, bottom = cls._ink_bounds(stroke, geometry)
            cr.rectangle(left, top, right - left, bottom - top)
            cr.clip()
        cr.push_group_with_content(cairo.CONTENT_ALPHA)
        cr.save()
        brush_geometry = geometry
        if stroke.brush_aspect != 1:
            # Trace in the original brush proportions, including caps and bends.
            cr.translate(x, y)
            cr.scale(1, stroke.brush_aspect)
            brush_geometry = (0, 0, w, h / stroke.brush_aspect)
        cls._brush(cr, stroke.width * w)
        if stroke.end_arrow and (arrow := stroke.arrowhead(h/w)):
            # Stop the round pen cap at the base, leaving the point sharp.
            # The head shares the shaft's opacity, clipping and eraser mask.
            count, base, triangle = arrow
            cr.move_to(*cls._screen(triangle[0], brush_geometry))
            cr.line_to(*cls._screen(triangle[1], brush_geometry))
            cr.line_to(*cls._screen(triangle[2], brush_geometry))
            cr.close_path()
            cr.fill()
            stroke = replace(stroke, points=stroke.points[:count], tip=base)
            stable_mask = None
        if stable_mask is None:
            for i in range(len(stroke.points)):
                cls._stable_segment(cr, brush_geometry, stroke, i)
        else:
            cr.mask_surface(stable_mask)
        if not stroke.eraser and stroke.points:
            cls._tail(cr, brush_geometry, stroke)
        cr.restore()
        if not stroke.eraser:
            for cut in stroke.cuts:
                cls._paint_ink(cr, geometry, cut)
        mask = cr.pop_group()
        if damage is not None:
            # Clipping before the mask is built changes Cairo's antialiasing.
            cr.rectangle(*damage)
            cr.clip()
        cr.set_source_rgba(*stroke.rgb, stroke.opacity)
        if stroke.eraser and not coverage:
            cr.set_operator(cairo.OPERATOR_DEST_OUT)
        cr.mask(mask)
        cr.restore()

    def _background(self):
        return (0.075, 0.094, 0.125) if self._dark else (0.91, 0.93, 0.91)

    def _paint_page(self, cr):
        cr.set_source_rgb(*self._background())
        cr.paint()
        if self._page is not None:
            geometry = self._geometry()
            x, y, w, h = geometry
            cr.set_source_rgba(0.06, 0.15, 0.09, 0.12)
            cr.rectangle(x - 1, y + 1, w + 2, h + 2)
            cr.fill()
            cr.save()
            cr.rectangle(x, y, w, h)
            cr.clip()
            cr.translate(x, y)
            cr.scale(w / self._page.get_width(), h / self._page.get_height())
            cr.set_source_surface(self._page)
            cr.get_source().set_extend(cairo.EXTEND_PAD)
            cr.paint()
            cr.restore()
            if self._paint_grid:
                self._paint_grid(cr, *geometry)

    def _visible_operations(self, include_preview=True):
        preview = self._sweep.targets if include_preview and self._sweep else ()
        change = self._selection.preview() if include_preview else None
        history = (*self._strokes, change) if change and change.ink else self._strokes
        return visible_ink(history, preview)

    def _view_spec(self):
        width, height = self._size()
        # Keep only a screen-sized transparent ink layer, regardless of page zoom.
        density = min(self.get_scale_factor(), (12_000_000 / max(1, width * height)) ** 0.5)
        return width, height, density

    def _refresh_stroke(self, change):
        """Repair only a single changed stroke on an otherwise valid ink layer."""
        if (not isinstance(change, Stroke) or change.eraser or self._cache is None
                or self._cache_spec != self._view_spec()):
            return False
        foreground = self._ink_runs().get(None, ())
        if len(foreground) > 1:
            return False
        self._repair_ink(self._cache, foreground, self._ink_bounds(change, self._geometry()))
        return True

    def _repair_ink(self, surface, runs, bounds):
        """Rebuild only the affected pixels, in the original stacking order."""
        cr = cairo.Context(surface)
        if not intersects(bounds, cr.clip_extents()):
            return
        # Align the clear and composite to device pixels even at fractional density.
        density = self._cache_spec[2]
        left, top, right, bottom = bounds
        left, top = floor(left * density) / density, floor(top * density) / density
        right, bottom = ceil(right * density) / density, ceil(bottom * density) / density
        damage = left, top, right - left, bottom - top
        cr.rectangle(*damage)
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_OVER)
        self._paint_runs(cr, runs, damage=damage)

    def _refresh_drag(self, previous, current):
        # An erasure can change a moving stroke's compositing order. In that
        # case replay the full layers rather than reusing an incompatible run.
        for change in (previous, current):
            if change and any(p.anchor is not p.before for p in change.ink):
                return False
        geometry = self._geometry()
        moved = {p.after if current else p.before for p in (current or previous).ink}
        old = (p.after for p in previous.ink) if previous else (p.before for p in current.ink)
        boxes = [self._ink_bounds(stroke, geometry) for stroke in (*old, *moved)]
        left, top, right, bottom = zip(*boxes)
        bounds = min(left), min(top), max(right), max(bottom)
        for key, runs in self._ink_runs().items():
            if not any(stroke in moved for run in runs for stroke in run):
                continue
            layer = self._cache if key is None else self._under[key]
            if isinstance(layer, cairo.ImageSurface):
                self._repair_ink(layer, runs, bounds)
            else:
                self._under[key] = runs
        return True

    def _ink_runs(self):
        """Index ink by the next object above it, with None for the top."""
        preview = self._sweep.targets if self._sweep else ()
        change = self._selection.preview()
        history = (*self._strokes, change) if change and change.ink else self._strokes
        runs, pending = {}, []
        for layer in paint_layers(history, preview):
            if isinstance(layer, tuple):
                pending.append(layer)
            elif pending:
                runs[layer.key] = pending
                pending = []
        if pending:
            runs[None] = pending
        return runs

    def _paint_runs(self, cr, runs, *, damage=None):
        geometry = self._geometry()
        viewport = cr.clip_extents()
        if damage:
            x, y, width, height = damage
            viewport = x, y, x + width, y + height
        for i, run in enumerate(runs):
            # Reordered strokes may cross an earlier erasure. Keep that
            # erasure isolated from ink drawn after it.
            if i:
                cr.push_group()
            for stroke in run:
                if intersects(self._ink_bounds(stroke, geometry), viewport):
                    self._paint_ink(cr, geometry, stroke, damage=damage)
            if i:
                cr.pop_group_to_source()
                cr.paint()

    def _ensure_cache(self):
        spec = self._view_spec()
        drag = self._selection.drag
        previous = current = None
        if drag and drag.plan and drag.plan.pens:
            previous, current = drag.painted, self._selection.preview()
            drag.painted = current
        if self._cache is not None and self._cache_spec == spec:
            if previous is current or self._refresh_drag(previous, current):
                return
        width, height, density = spec
        def surface():
            image = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, ceil(width * density)),
                                       max(1, ceil(height * density)))
            image.set_device_scale(density, density)
            return image
        self._under.clear()
        self._cache = surface()
        self._cache_spec = spec
        if self._page is None:
            return
        runs = self._ink_runs()
        self._paint_runs(cairo.Context(self._cache), runs.pop(None, ()))
        # Bound the combined size of the extra layers. For a long stack,
        # replay overflow runs in the current damage clip when needed.
        budget = 12_000_000
        pixels = self._cache.get_width() * self._cache.get_height()
        for key, group in sorted(runs.items(), key=lambda pair: -sum(map(len, pair[1]))):
            if pixels <= budget:
                image = surface()
                self._paint_runs(cairo.Context(image), group)
                self._under[key] = image
                budget -= pixels
            else:
                self._under[key] = group

    def _paint_under(self, cr, layer, erase=False):
        if erase or not isinstance(layer, cairo.ImageSurface):
            cr.push_group_with_content(cairo.CONTENT_COLOR_ALPHA)
        if isinstance(layer, cairo.ImageSurface):
            cr.set_source_surface(layer)
            cr.paint()
        else:
            self._paint_runs(cr, layer)
        if erase:
            self._paint_ink(cr, self._geometry(), self._active, self._mask)
        if erase or not isinstance(layer, cairo.ImageSurface):
            cr.pop_group_to_source()
            cr.paint()

    def queue_draw(self):
        super().queue_draw()
        if self.playback_layer is not None:
            self.playback_layer.queue_draw()

    def queue_draw_area(self, x, y, w, h):
        super().queue_draw_area(x, y, w, h)
        if self.playback_layer is not None:
            self.playback_layer.queue_draw_area(x, y, w, h)

    def _draw(self, widget, cr):
        items = self.visible_items()
        drag = self._selection.drag
        base = self._group_background(drag, items) if drag else None
        if base is None:
            self._paint_page(cr)
        else:
            image, first = base
            cr.set_source_surface(image)
            cr.paint()
            items = items[first:]
        self.paint_content(cr, items, screen=True)
        if self.parking:
            self.parking.paint_target(cr)
        if self.clock_frame:
            self.clock_frame.paint(cr)
        return True

    def _group_background(self, drag, items):
        # Cache only layers below the first moving object. Repaint intervening
        # objects and all foreground ink in their original stacking order.
        if (not drag.moving or drag.action not in ("group", "move") or not drag.plan
                or len(drag.plan.items) + len(drag.plan.pens) < 2 or self._page is None
                or self._active or self._sweep or self.crop or self.calculator_frame
                or self.editing_code or self.editing_text or self._text_drag
                or self.playback_layer is not None or self._pan_start is not None
                or self._pinch.is_recognized() or self._geometry() != drag.plan.geometry):
            return None
        scale = self.get_scale_factor()
        w, h = (v * scale for v in self._size())
        if min(w, h) <= 0 or max(w, h) > 8192 or w*h > 8_388_608:
            return None
        selected = self._selection.objects
        if (not selected.issuperset(drag.plan.items)
                or any(pen not in selected for _, pen, _ in drag.plan.pens)):
            return None
        layer = drag.background
        if layer is None or layer.spec != (w, h, scale):
            drag.background = None
            try:
                drag.background = _DragLayer(w, h, scale)
            except (MemoryError, cairo.Error):
                return None
            return None
        if not layer.ready():
            return None
        self._ensure_cache()
        # Web snapshots can refresh in place without replacing their item.
        revisions = tuple(getattr(i.key, 'frame_revision', None)
                          for i in items if isinstance(i, WebItem))
        stamp = (self._page, self._dark, self._paint_grid, self._cache,
                 items, revisions, tuple(self.code_positions.items()))
        if layer.stamp != stamp:
            if drag.plan.pens:
                # Each underlay is painted together with the next item above it.
                # Stop before the first moving stroke or item, whichever comes
                # first in visual order (which can differ from eraser history).
                layer.first = 0
                for obj in visible_layers(self._strokes):
                    if obj in selected:
                        break
                    if not isinstance(obj, Stroke):
                        layer.first += 1
                else:
                    return None
            else:
                if drag.plan.items[0] not in items:
                    return None
                layer.first = items.index(drag.plan.items[0])
            try:
                ctx = cairo.Context(layer.image)
                self._paint_page(ctx)
                self.paint_content(ctx, items[:layer.first], screen=True, base_only=True)
            except (MemoryError, cairo.Error):
                drag.background = None
                return None
            layer.stamp = stamp
        return layer.image, layer.first

    def _paint_web_drag(self, cr, geometry, item, drag):
        # Only translate the inactive frame under a single finger. Live video
        # uses a separate compositor and never goes through this shortcut.
        if (not drag or drag.action != "move" or not drag.moving
                or len(self.selected_objects) != 1 or self.crop or self.calculator_frame
                or self.playback_layer is not None or item.crop or item.group_clip
                or item.group_id or item.flip_x or item.flip_y or not hasattr(item.key, "frame_revision")):
            return False
        x, y, w, h = item.rect(geometry)
        scale = self.get_scale_factor()
        width, height = round(w * scale), round(h * scale)
        if min(width, height) < 1 or max(width, height) > 8192 or width * height > 4_194_304:
            return False
        # One disposable surface per gesture, 16 MiB maximum. Asynchronous
        # captures can refresh the same source buffer in place.
        key = (item.surface, item.key.frame_revision, width, height, scale)
        if not drag.web_preview or drag.web_preview[0] != key:
            drag.web_preview = None
            try:
                image = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
                image.set_device_scale(scale, scale)
                preview = cairo.Context(image)
                preview.scale(width / scale / item.surface.get_width(),
                              height / scale / item.surface.get_height())
                preview.set_source_surface(item.surface)
                preview.paint()
            except (MemoryError, cairo.Error):
                return False
            drag.web_preview = key, image
        cr.save()
        cr.rectangle(*geometry)
        cr.clip()
        cr.set_source_surface(drag.web_preview[1], round(x * scale) / scale, round(y * scale) / scale)
        cr.paint()
        cr.restore()
        return True

    def _paint_web_still(self, cr, geometry, item):
        # A full board repaint otherwise filters every 2400x1500 captured page
        # again, even when the only change is moving an unrelated object.
        if (self.crop or self._pan_start is not None or self._pinch.is_recognized() or item.group_clip
                or not hasattr(item.key, "frame_revision")):
            return False
        scale = self.get_scale_factor()
        stamp = geometry, scale, item.key.frame_revision
        entry = self._web_stills.get(item)
        if not entry or entry[0] != stamp:
            self._web_stills.pop(item, None)
            if len(self._web_stills) >= 8:
                return False
            x, y, w, h = item.rect(geometry)
            # Let Cairo service small ink damage without creating a new cache.
            left, top, right, bottom = cr.clip_extents()
            if min(right, x+w)-max(left, x) < w/2 or min(bottom, y+h)-max(top, y) < h/2:
                return False
            ix, iy = floor(x*scale), floor(y*scale)
            width, height = ceil((x+w)*scale)-ix, ceil((y+h)*scale)-iy
            # Never evict another visible frame to insert a new one. Steady
            # over-budget pages should not churn through allocations.
            used = sum(im.get_width()*im.get_height() for _, im, _, _ in self._web_stills.values())
            if min(width, height) < 1 or max(width, height) > 8192 or used + width*height > 4_194_304:
                return False
            try:
                image = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
                image.set_device_scale(scale, scale)
                preview = cairo.Context(image)
                preview.translate(-ix/scale, -iy/scale)
                item.paint(preview, geometry)
            except (MemoryError, cairo.Error):
                return False
            entry = self._web_stills[item] = stamp, image, ix/scale, iy/scale
        _, image, x, y = entry
        cr.save()
        cr.set_source_surface(image, x, y)
        cr.paint()
        cr.restore()
        return True

    def paint_content(self, cr, items, *, screen=False, base_only=False):
        self._ensure_cache()
        erasing = self._active is not None and self._active.eraser
        if erasing:
            self._ensure_mask()
        if self._page is not None and items:
            geometry = self._geometry()
            drag = self._text_drag
            change = self._selection.preview()
            moved = dict(change.items) if change else {}
            for item in items:
                if item.key in self._under:
                    self._paint_under(cr, self._under[item.key], erasing)
                if self._sweep and item in self._sweep.targets:
                    continue
                if self.calculator_frame and item.key is self.calculator_frame.item.key:
                    continue
                if item is self.editing_code or (self.editing_text and item is self.selected_text):
                    continue
                visible = drag.preview if drag and drag.item is item and drag.preview else moved.get(item, item)
                if self.crop and item is self.crop.original:
                    visible = self.crop.draft
                    visible.paint(cr, geometry, show_source=True)
                if visible.group_clip:
                    cr.save()
                    clip_group(cr, visible, geometry)
                # Selected axes already have a dashed frame. Graph guides
                # belong to the board only, never to the artwork or exports.
                if (isinstance(visible, ShapeItem) and visible.kind in AXES and
                        not visible.group_id and item is not self.selected_shape):
                    visible.paint_capture_guide(cr, geometry)
                selection_drag = self._selection.drag
                vertical_resize = (isinstance(item, CodeItem) and visible is not item and
                                   selection_drag and selection_drag.action in ("n", "s"))
                reading = None
                if isinstance(item, CodeItem) and item.key in self.code_positions:
                    frame = visible if vertical_resize else item
                    reading = (self.code_positions[item.key], *self._code_window(frame, geometry))
                if vertical_resize:
                    reader = code_reader(item, effective_theme(item.theme)) if reading else None
                    visible.paint(cr, geometry, reflow_preview=True, reading=reading, reader=reader)
                elif isinstance(item, CodeItem) and (visible.size != item.size or
                        (reading and visible is not item and visible.width == item.width)):
                    # Reuse the original layout throughout a corner drag. The
                    # committed block is shaped at its final size on release.
                    start = self._screen(item.pos, geometry)
                    end = self._screen(visible.pos, geometry)
                    scale = visible.size / item.size * item.fit_width / visible.fit_width
                    cr.save()
                    cr.translate(*end)
                    cr.scale(scale, scale)
                    cr.translate(-start[0], -start[1])
                    item.paint(cr, geometry, scaling_preview=True, reading=reading)
                    cr.restore()
                elif isinstance(item, CodeItem) and visible.width != item.width:
                    visible.paint(cr, geometry, reflow_preview=True)
                elif erasing and isinstance(item, LineItem):
                    cr.push_group()
                    visible.paint(cr, geometry)
                    self._paint_ink(cr, geometry, self._active, self._mask)
                    cr.pop_group_to_source()
                    cr.paint()
                elif reading:
                    visible.paint(cr, geometry, reading=reading)
                elif isinstance(visible, WebItem):
                    if visible is item:
                        cached = screen and self._paint_web_still(cr, geometry, item)
                    else:
                        cached = self._paint_web_drag(cr, geometry, visible, selection_drag)
                    if not cached:
                        visible.paint(cr, geometry)
                else:
                    visible.paint(cr, geometry)
                if isinstance(item, CodeItem) and visible is item:
                    self._paint_code_thumb(cr, item, geometry)
                if visible.group_clip:
                    cr.restore()
        if base_only:
            return
        if self._active:
            # Preview on a temporary ink layer limited to GTK's dirty rectangle.
            cr.push_group_with_content(cairo.CONTENT_COLOR_ALPHA)
        cr.set_source_surface(self._cache)
        cr.paint()
        if self._active:
            self._ensure_mask()
            self._paint_ink(cr, self._geometry(), self._active, self._mask)
            cr.pop_group_to_source()
            cr.paint()
        if self.selected_text and self._text_tool and not self.editing_text:
            paint_selection(cr, self.text_rect(self.selected_text))
        if self.calculator_frame:
            self.calculator_frame.paint(cr)
        elif self.crop:
            self.crop.paint_handles(cr, self._geometry())
        elif self._pointer_tool and not self.editing_text and self.editing_code is None:
            self._selection.paint(cr)

        if self.code_preview:
            cr.save()
            cr.new_path()
            cr.rectangle(*self.code_preview)
            cr.set_source_rgba(.12, .42, .83, .10)
            cr.fill_preserve()
            cr.set_source_rgb(.12, .42, .83)
            cr.set_line_width(1)
            cr.stroke()
            cr.restore()
        if self.line_draft:
            self.line_draft.paint(cr, self._geometry())
        self._paint_brush_cursor(cr)

    def _ensure_mask(self):
        geometry = self._geometry()
        key = self._cache_spec, geometry
        if self._mask is None or self._mask_geometry != key:
            self._mask = cairo.ImageSurface(cairo.FORMAT_A8, self._cache.get_width(),
                                            self._cache.get_height())
            self._mask.set_device_scale(*self._cache.get_device_scale())
            mc = cairo.Context(self._mask)
            self._brush(mc, self._active.width * geometry[2])
            for i in range(len(self._active.points)):
                self._stable_segment(mc, geometry, self._active, i)
            self._mask_geometry = key

    def _damage(self, points):
        geometry = self._geometry()
        coords = [self._screen(p, geometry) for p in points]
        xs, ys = zip(*coords)
        pad = ceil(self._active.width * geometry[2] / 2) + 2
        self.queue_draw_area(floor(min(xs)) - pad, floor(min(ys)) - pad,
                             ceil(max(xs) - min(xs)) + 2 * pad + 1,
                             ceil(max(ys) - min(ys)) + 2 * pad + 1)

    def _begin(self, gesture, x, y, *, resumed=False):
        if self._resize_tick:
            self._resize_brush_cursor(self._eraser_width if self._erasing else self._width, animate=False)
        touch = finger_gesture(gesture)
        if self.clock_frame and self.clock_frame.begin(x, y, touch):
            self.grab_focus()
            return
        if self.edge_tap and not resumed and touch:
            self._edge_action = self.edge_tap(x, y)
            if self._edge_action:
                self._dismiss_press = (x, y)
                return
        if (self._page is not None and self._pan_start is None and not self.editing_text
                and not self.place_at and self._grab_code_thumb(x, y, touch)):
            return
        if self.place_at or self.shape_kind:
            if self._pan_start is None and (self._page is not None or self.place_at):
                ox, oy, w, h = self._geometry() if self._page else (0, 0, *self._size())
                if ox <= x <= ox + w and oy <= y <= oy + h:
                    if self._on_page_press:
                        self._on_page_press()
                    self.grab_focus()
                    self.placement_press = (x, y)
            return
        if self._page is None or self._pan_start is not None:
            return
        ox, oy, w, h = self._geometry()
        on_page = ox <= x <= ox + w and oy <= y <= oy + h
        if on_page and self._on_page_press and self._on_page_press():
            # A tap outside a transient page picker dismisses it without a mark.
            # If this becomes a drag, start from the original contact point.
            self._dismiss_press = (x, y)
            return
        if self.editing_text:
            self._last_text_click = None
            if self.on_finish_text:
                self.on_finish_text()
            return
        if self._erasing and not self._strokes:
            return
        self.grab_focus()
        if self.pan_tool:
            item = self._scrollable_code(x, y)
            if item is None:
                self._pan_begin(gesture, x, y)
            else:
                self.code_pan = item, 0.
            return
        if self.code_tool:
            if on_page:
                self.code_origin = (x, y)
            return
        if self._pointer_tool:
            shift = self._shift_held(gesture)
            target = self.crop_target
            if target and not shift:
                crop = ImageCrop(target)
                radius = 16 if touch else 7
                if crop.begin(self._geometry(), x, y, radius) and crop.action != "body":
                    self._last_text_click = None
                    self.crop = crop
                    if self.on_selection:
                        self.on_selection()
                    return
            self._selection.begin(x, y, shift, touch=touch)
            return
        if self._text_tool:
            geometry = (ox, oy, w, h)
            selected = self.selected_text
            handle = handle_at(selected.rect(geometry), x, y, radius=16 if touch else 7) if selected else None
            if handle:
                self._text_drag = TextDrag(selected, selected.pos, (x, y), handle)
            elif on_page:
                hit = next((item for item in reversed(self._visible_texts())
                            if inside_group(item, x, y, geometry) and item.contains(x, y, geometry)), None)
                if hit and hit.group_id and (hit.group_clip or len(self._selection.expand_groups((hit,))) > 1):
                    self._selection.select((hit,))
                    return
                pos = hit.pos if hit else ((x - ox) / w, (y - oy) / h)
                action = "body" if hit else ("deselect" if selected else "create")
                self._text_drag = TextDrag(hit, pos, (x, y), action)
            elif selected:
                self.select_text(None)
            return
        if on_page:
            style = self.line_style
            if not self._erasing and not style:
                if self.quick_arrow:
                    style = self.quick_arrow
                    self.quick_arrow_used = True
                elif self._modifier(gesture, Gdk.ModifierType.CONTROL_MASK):
                    style = "plain"
            if style:
                rgb, opacity = self.line_ink or (self._color, self._opacity)
                width = self.tool_widths.get(style, self._width)
                self.line_draft = LineItem(((x-ox)/w, (y-oy)/h), (0, 0), width/w,
                                           rgb, opacity, style)
                return
            self._origin = self._raw = x, y
            if self._erasing and self._eraser_mode == "stroke":
                self._sweep = StrokeSweep(self, (x, y))
                self._sweep.advance((x, y))
                return
            width = self._eraser_width if self._erasing else self._width
            self._active = Stroke(self._color, width / w, [((x - ox) / w, (y - oy) / h)],
                                  1.0 if self._erasing else self._opacity,
                                  sample_scale=1 / w, eraser=self._erasing)
            self._mask = None
            self._damage(self._active.points)

    def _sample(self, dx, dy):
        if self._active is None:
            return
        x, y = self._origin[0] + dx, self._origin[1] + dy
        if self._raw == (x, y):
            return
        self._raw = x, y
        geo = self._geometry()
        ox, oy, w, h = geo
        px, py = self._screen(self._active.points[-1], geo)
        distance = hypot(x - px, y - py)
        self._active.tip = ((x - ox) / w, (y - oy) / h)
        if distance < 0.6 and not self._active.eraser:
            self._damage(self._active.points[-2:] + [self._active.tip])
            return
        # Damp small hand tremors; bound tip lag to one logical pixel on fast moves.
        follow = 1.0 if self._active.eraser else max(0.38, 1 - 1.0 / distance)
        point = ((px + (x - px) * follow - ox) / w, (py + (y - py) * follow - oy) / h)
        self._active.points.append(point)
        if self._mask is not None and self._mask_geometry == (self._cache_spec, geo):
            mc = cairo.Context(self._mask)
            self._brush(mc, self._active.width * w)
            self._stable_segment(mc, geo, self._active, len(self._active.points) - 1)
        self._damage(self._active.points[-3:])

    @staticmethod
    def _modifier(gesture, mask):
        event = gesture.get_last_event(gesture.get_current_sequence()) if gesture else None
        return bool(event and event.get_state()[1] & mask)

    def _shift_held(self, gesture):
        return self._modifier(gesture, Gdk.ModifierType.SHIFT_MASK)

    def _move(self, gesture, dx, dy):
        if self.clock_frame and self.clock_frame.drag:
            self.clock_frame.move(dx, dy)
            return
        if self._dismiss_press:
            if not self.drag_check_threshold(0, 0, round(dx), round(dy)):
                return
            point, self._dismiss_press = self._dismiss_press, None
            self._edge_action = None
            self._begin(gesture, *point, resumed=True)
        if self.code_thumb_drag:
            item, thumb = self.code_thumb_drag
            position = thumb.offset + dy * thumb.maximum / thumb.travel
            self._set_code_position(item, position)
            return
        if self.code_pan:
            item, previous = self.code_pan
            self._scroll_code(item, (previous - dy) * item.fit_width / self._geometry()[2])
            self.code_pan = item, dy
            return
        if self.code_origin:
            x, y = self.code_origin
            ox, oy, pw, ph = self._geometry()
            end_x = min(ox + pw, max(ox, x + dx))
            end_y = min(oy + ph, max(oy, y + dy))
            self.code_preview = min(x, end_x), min(y, end_y), abs(end_x - x), abs(end_y - y)
            self.queue_draw()
            return
        if self.line_draft:
            geo = self._geometry()
            x, y = self.line_draft.endpoints(geo)[0]
            self.line_draft = self.line_draft.aim("end", (x+dx, y+dy), geo,
                                                  self.snap_rotation or self._shift_held(gesture))
            self.queue_draw()
            return
        if self.place_at or self.shape_kind:
            if self.drag_check_threshold(0, 0, int(dx), int(dy)):
                self.placement_press = None
            return
        if self.pan_tool:
            self._pan_move(gesture, dx, dy)
            return
        if self.crop and self.crop.drag_start:
            self.crop.move(self._geometry(), dx, dy)
            if isinstance(self.crop.draft, GroupFrame):
                self._selection.preview_clip(self.crop.draft)
            self.queue_draw()
            return
        if self._selection.drag:
            self._selection.move(dx, dy, self.snap_rotation or self._shift_held(gesture))
            return
        if self._text_drag:
            drag = self._text_drag
            x, y = drag.origin
            if not drag.moving:
                drag.moving = self.drag_check_threshold(round(x), round(y), round(x + dx), round(y + dy))
                if drag.moving and self.on_selection:
                    self.on_selection()
            if drag.moving and drag.item:
                self.select_text(drag.item)
                if self.trash and drag.action == "body":
                    self.trash.track(drag.origin, dx, dy, item=drag.item)
                drag.preview = drag.transformed(dx, dy, self._geometry(), preview=True)
                self.queue_draw()
                self._text_view_changed()
            return
        if self._sweep is not None:
            point = self._origin[0] + dx, self._origin[1] + dy
            if point != self._sweep.last:
                self._sweep.advance(point)
            return
        self._sample(dx, dy)

    def _eraser_hits_ink(self, stroke):
        """A pass over empty space should preserve the current undo and redo history."""
        x, y, w, h = self._geometry()
        xs, ys = zip(*stroke.points)
        radius = stroke.width * w / 2 + 1
        density = self._cache_spec[2]
        left = max(0, floor((x + min(xs) * w - radius) * density))
        top = max(0, floor((y + min(ys) * h - radius) * density))
        right = min(self._cache.get_width(), ceil((x + max(xs) * w + radius) * density))
        bottom = min(self._cache.get_height(), ceil((y + max(ys) * h + radius) * density))
        if left >= right or top >= bottom:
            return False
        overlap = cairo.ImageSurface(cairo.FORMAT_A8, right - left, bottom - top)
        overlap.set_device_scale(density, density)
        cr = cairo.Context(overlap)
        cr.translate(-left / density, -top / density)
        cr.set_source_surface(self._cache)
        cr.mask_surface(self._mask)
        if self._under:
            cr.push_group()
            for layer in self._under.values():
                self._paint_under(cr, layer)
            cr.pop_group_to_source()
            cr.mask_surface(self._mask)
        overlap.flush()
        return bool(bytes(overlap.get_data()).strip(b"\x00"))

    def _text_click(self, drag, *, touch=False):
        if drag.action == "deselect":
            self.select_text(None)
            return
        if drag.action == "create":
            self._last_text_click = None
            if self.on_edit_text:
                self.on_edit_text(None, drag.pos)
            return
        self.select_text(drag.item)
        if drag.action != "body":
            self._last_text_click = None
            return
        self._text_body_click(drag.item, drag.origin, touch=touch)

    def last_tap_on(self, item):
        return self._last_text_click is not None and self._last_text_click[2] is item

    def last_tapped_cell(self, item):
        return self._last_text_click[3] if self.last_tap_on(item) else None

    def _is_repeat_click(self, item, origin, cell, touch, stamp):
        last = self._last_text_click
        if not self.last_tap_on(item) or last[3] != cell:
            return False
        settings = self.get_settings()
        delay = settings.get_property("gtk-double-click-time")
        distance = settings.get_property("gtk-double-click-distance")
        # Slow frames can separate or bunch up taps in GTK's event queue.
        # GDK timestamps are unsigned 32-bit milliseconds. Use the local
        # clock only for mouse clicks or events without a device time.
        elapsed = ((stamp - last[4]) & 0xffffffff if stamp and last[4]
                   else (monotonic() - last[0]) * 1000)
        if touch:
            # The identity and (for tables) cell check above still applies.
            distance = max(distance, 16)
        return elapsed <= delay and max(abs(a-b) for a, b in zip(origin, last[1])) <= distance

    def _text_body_click(self, item, origin, *, touch=False):
        cell = item.cell_at(origin, self._geometry()) if isinstance(item, TableItem) else None
        stamp = Gtk.get_current_event_time() if touch else 0
        if not self._is_repeat_click(item, origin, cell, touch, stamp):
            self._last_text_click = monotonic(), origin, item, cell, stamp
            return
        self._last_text_click = None
        if cell is not None:
            if self.on_edit_table:
                self.on_edit_table(item, origin)
        elif isinstance(item, WebItem):
            self.on_edit_calculator(item)
        elif isinstance(item, CodeItem):
            self.on_edit_code(item, origin)
        elif self.on_edit_text:
            x, y, w, h = self._geometry()
            self.on_edit_text(item, ((origin[0] - x) / w, (origin[1] - y) / h))

    def _end(self, gesture, dx, dy):
        if self.clock_frame and self.clock_frame.drag:
            self.clock_frame.move(dx, dy)
            self.clock_frame.drag = None
            return
        if self._dismiss_press:
            self._move(gesture, dx, dy)
            self._dismiss_press = None
            if self._edge_action:
                action, self._edge_action = self._edge_action, None
                action()
                return
        if self.code_thumb_drag:
            self._move(gesture, dx, dy)
            self.code_thumb_drag = None
            self.queue_draw()
            return
        if self.code_pan:
            self._move(gesture, dx, dy)
            self.code_pan = None
            return
        if self.code_origin:
            self._move(gesture, dx, dy)
            x, y, width, _ = self.code_preview
            if width < 8:
                x, y = self.code_origin
                width = None
            self.code_origin = self.code_preview = None
            self.queue_draw()
            self.on_new_code(x, y, width)
            return
        if self.line_draft:
            self._move(gesture, dx, dy)
            item, self.line_draft = self.line_draft, None
            if item.dimensions(self._geometry())[0] >= 1:
                self._commit_pointer(PageAddition((item,), ()), ())
            self.queue_draw()
            return
        if self.place_at or self.shape_kind:
            self._move(gesture, dx, dy)
            point, self.placement_press = self.placement_press, None
            if point is not None:
                if self.place_at:
                    self.place_at(point)
                else:
                    width = self.tool_widths.get(self.shape_kind, self._width)
                    item = ShapeItem.at_point(self.shape_kind, point, self._geometry(),
                                              self._color, width, self._opacity, self.shape_fill)
                    self.on_shape_created()
                    self.insert_items((item,))
            return
        if self.pan_tool:
            self._pan_end(gesture, dx, dy)
            return
        if self.crop and self.crop.drag_start:
            self._move(gesture, dx, dy)
            self.finish_crop()
            return
        if self._selection.drag:
            drag = self._selection.drag
            self._selection.end(dx, dy, self.snap_rotation or self._shift_held(gesture))
            # Wait for release so a drag, pinch, resize or Shift-selection
            # never navigates. The Text tool keeps its usual editing gestures.
            if (self.on_open_link and not drag.shift and not drag.moving
                    and drag.action in ("move", "marquee", "group")
                    and (uri := self._link_at(drag.hit, *drag.origin))):
                self._last_text_click = None
                self.on_open_link(uri)
                return
            if (len(self.selected_objects) == 1 and not self.is_grouped_selection() and not drag.shift and not drag.moving
                    and drag.action in ("move", "cells")
                    and (isinstance(drag.hit, (CodeItem, WebItem, TableItem)) or
                         isinstance(drag.hit, TextItem) and drag.hit is self.selected_text)):
                self._text_body_click(drag.hit, drag.origin,
                                      touch=finger_gesture(gesture))
            else:
                self._last_text_click = None
            return
        if self._text_drag:
            self._move(gesture, dx, dy)
            drag, self._text_drag = self._text_drag, None
            if drag.moving:
                self._last_text_click = None
                if self.trash and (target := self.trash.drop()):
                    target()
                elif drag.preview:
                    self.commit_text_item(drag.item, drag.preview)
            else:
                self._text_click(drag, touch=finger_gesture(gesture))
            if drag.moving and self.on_selection:
                self.on_selection()
            return
        if self._sweep is not None:
            self._move(gesture, dx, dy)
            targets = self._sweep.targets
            self._sweep = self._origin = self._raw = None
            if targets:
                self._strokes.append(RemovedStrokes(frozenset(targets)))
                self._has_ink = self._items = None
                self._invalidate()
                if self._on_stroke:
                    self._on_stroke()
                self._changed()
            return
        if self._active is None:
            return
        self._sample(dx, dy)
        stroke = self._active
        self._ensure_cache()
        refined = not stroke.eraser and stroke.finish(self._page.get_height() / self._page.get_width())
        if not refined:
            self._ensure_mask()
        if stroke.eraser:
            geo = self._geometry()
            lines = tuple((item, parts) for item in self.visible_items()
                          if isinstance(item, LineItem) and (parts := item.erase_brush(stroke, geo)) != (item,))
            hits_ink = self._eraser_hits_ink(stroke)
            if not lines and not hits_ink:
                self._cancel_ink()
                return
            if hits_ink:
                operation = brush_erase(self._visible_operations(False), stroke, geo, self._paint_ink)
                if lines:
                    operation = replace(operation, lines=lines)
            else:
                operation = BrushErase(None, (), lines)
            self._has_ink = self._items = None
        else:
            self._paint_ink(cairo.Context(self._cache), self._geometry(), stroke,
                            None if refined else self._mask)
            operation = stroke
            if stroke.opacity:
                self._has_ink = True
        self._strokes.append(operation)
        self._active = self._mask = self._origin = self._raw = None
        if stroke.eraser:
            self._invalidate()
        elif refined:
            # Smoothing moves each point by at most one original sample
            # pixel. Include that margin even if zoom changed mid-stroke.
            geometry = self._geometry()
            left, top, right, bottom = self._ink_bounds(stroke, geometry)
            pad = ceil(stroke.sample_scale * geometry[2]) + 1
            self.queue_draw_area(floor(left)-pad, floor(top)-pad,
                                 ceil(right)-floor(left)+2*pad, ceil(bottom)-floor(top)+2*pad)
        if self._on_stroke:
            self._on_stroke()
        self._changed()

    def _pinch_begin(self, gesture, sequence):
        self._pinch_view = None
        if self._page is None or self.editing_text:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        ok, x, y = gesture.get_bounding_box_center()
        if ok:
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)
            self._cancel()
            ox, oy, pw, ph = self._geometry()
            self._pinch_view = self.zoom, (x-ox)/pw, (y-oy)/ph

    def _pinch_update(self, gesture, sequence):
        if self._pinch_view is None or self._page is None:
            return
        ok, x, y = gesture.get_bounding_box_center()
        if ok:
            zoom, u, v = self._pinch_view
            self.set_zoom(zoom * gesture.get_scale_delta(), x, y)
            ox, oy, pw, ph = self._geometry()
            self._pan = self._pan[0] + x - ox - u*pw, self._pan[1] + y - oy - v*ph
            self._geometry()
            self._invalidate()

    def _pan_begin(self, gesture, x, y):
        if self._page is not None:
            self.grab_focus()
            self._cancel_ink()
            self._geometry()
            self._pan_start = self._pan
            self._cursor()

    def _pan_move(self, gesture, dx, dy):
        if self._pan_start is not None:
            self._pan = self._pan_start[0] + dx, self._pan_start[1] + dy
            self._geometry()
            self._invalidate()

    def _pan_end(self, gesture, dx, dy):
        self._pan_move(gesture, dx, dy)
        self._pan_cancel()

    def _pan_cancel(self):
        if self._pan_start is not None:
            self._pan_start = None
            self._cursor()

    def cancel_placement(self):
        self.placement_generation += 1
        self.placement_press = None
        if self.place_at:
            self.place_at = None
            self._cursor()
            if self.on_placement_canceled:
                self.on_placement_canceled()

    def _cancel_ink(self):
        if self.clock_frame:
            self.clock_frame.cancel()
        self._edge_action = self._dismiss_press = None
        if self.code_thumb_drag:
            self.code_thumb_drag = None
            self.queue_draw()
        self.code_pan = None
        if self.code_origin:
            self.code_origin = self.code_preview = None
            self.queue_draw()
        if self.line_draft:
            self.line_draft = None
            self.queue_draw()
        self.placement_press = None
        if self.crop and self.crop.drag_start:
            self.finish_crop(apply=False)
        self._selection.cancel()
        if self._text_drag is not None:
            if self.trash:
                self.trash.reset()
            self._text_drag = None
            if self.on_selection:
                self.on_selection()
            self.queue_draw()
            self._text_view_changed()
        if self._sweep is not None:
            self._sweep = self._origin = self._raw = None
            self._invalidate()
        if self._active is not None:
            self._active = self._mask = self._origin = self._raw = None
            self.queue_draw()

    def _cancel(self):
        self._cancel_ink()
        self._pan_cancel()
