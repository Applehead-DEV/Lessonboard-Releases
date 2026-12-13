"""Separate surviving islands of brush-erased ink in page coordinates."""
from dataclasses import dataclass, replace
from math import ceil, floor, sqrt
import re

import cairo

from selection import intersects, stroke_box


@dataclass(frozen=True)
class BrushErase:
    brush: object
    replacements: tuple  # (original stroke, tuple of surviving independent strokes)
    lines: tuple = ()  # (original line, tuple of surviving editable segments)


_INK_RUN = re.compile(rb"[^\x00]+")


def connected_regions(image):
    """Label 8-connected horizontal runs, including diagonal joins between rows."""
    image.flush()
    data = image.get_data()
    stride = image.get_stride()
    parents = []
    rows = []
    previous = []

    def root(label):
        while label != parents[label]:
            parents[label] = parents[parents[label]]
            label = parents[label]
        return label

    for y in range(image.get_height()):
        offset = y * stride
        current = []
        first = 0
        for match in _INK_RUN.finditer(data, offset, offset + image.get_width()):
            left, right = match.start() - offset, match.end() - offset
            while first < len(previous) and previous[first][1] < left:
                first += 1
            label = None
            index = first
            while index < len(previous) and previous[index][0] <= right:
                other = root(previous[index][2])
                if label is None:
                    label = other
                else:
                    parents[other] = label
                index += 1
            if label is None:
                label = len(parents)
                parents.append(label)
            current.append((left, right, label))
        rows.append(current)
        previous = current

    # Most eraser contacts only trim an edge. Skip building component shapes then.
    if sum(i == parent for i, parent in enumerate(parents)) <= 1:
        return [None] if parents else []
    groups = {}
    for y, row in enumerate(rows):
        for left, right, label in row:
            groups.setdefault(root(label), []).append(cairo.RectangleInt(left, y, right - left, 1))
    return [cairo.Region(rectangles) for rectangles in groups.values()]


def split_stroke(pen, cuts, geometry, paint):
    """Measure connectivity from the same ink and eraser silhouettes used on screen."""
    _, _, width, height = geometry
    page = (0, 0, width, height)
    x, y, right, bottom = stroke_box(pen, page)
    w, h = right - x, bottom - y
    if min(w, h) <= 0:
        return ()
    # Use at least the capture density when zoomed out. Bound the scratch mask
    # for large marks while including ink beyond the visible viewport.
    capture_width = 1 / pen.sample_scale if pen.sample_scale else width
    density = min(2 * max(1, capture_width / width), 16000 / max(w, h),
                  sqrt(4_000_000 / (w * h)))
    left, top = floor(x * density), floor(y * density)
    image = cairo.ImageSurface(cairo.FORMAT_A8, ceil(right * density) - left,
                               ceil(bottom * density) - top)
    cr = cairo.Context(image)
    cr.translate(-left, -top)
    cr.scale(density, density)
    # A group crop is reversible. Splitting only the visible portion would
    # permanently discard hidden ink, even on a cut through a different mark.
    paint(cr, page, replace(pen, group_clip=None) if pen.group_clip else pen, coverage=True)
    for cut in cuts:
        paint(cr, page, cut)
    regions = connected_regions(image)
    if len(regions) == 1:
        return (pen,)

    def page_rect(rect):
        return ((left + rect.x) / (width * density), (top + rect.y) / (height * density),
                (left + rect.x + rect.width) / (width * density),
                (top + rect.y + rect.height) / (height * density))

    pieces = []
    for region in regions:
        bounds = region.get_extents()
        clip = page_rect(bounds)
        layers = pen.fragment_clips
        # A loop can surround another surviving island. In that case the
        # bounding box alone cannot isolate it from its sibling.
        if any(other is not region and other.contains_rectangle(bounds) != cairo.RegionOverlap.OUT
               for other in regions):
            layers += (tuple(page_rect(region.get_rectangle(i)) for i in range(region.num_rectangles())),)
        if pen.clip:
            clip = (max(clip[0], pen.clip[0]), max(clip[1], pen.clip[1]),
                    min(clip[2], pen.clip[2]), min(clip[3], pen.clip[3]))
        pieces.append(replace(pen, clip=clip, fragment_clips=layers))
    return tuple(pieces)


def brush_erase(operations, brush, geometry, paint):
    brush_box = stroke_box(brush, geometry)
    cuts = [(brush, brush_box)]
    replacements = []
    for pen in reversed(operations):
        bounds = stroke_box(pen, geometry)
        if pen.eraser:
            cuts.append((pen, bounds))
        elif intersects(brush_box, bounds):
            later = [cut for cut, box in cuts if intersects(box, bounds)]
            pieces = split_stroke(pen, later, geometry, paint)
            if pieces != (pen,):
                replacements.append((pen, pieces))
    return BrushErase(brush, tuple(replacements))
