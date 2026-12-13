"""Editable selection snapshots and standard clipboard formats for other apps."""
from collections import defaultdict
from dataclasses import replace
from math import ceil
from uuid import uuid4

import cairo
from gi.repository import Gdk, Gtk

from pageitems import CodeItem, ImageItem, WebItem, clip_group
from selection import Transform, TransformPlan
from textlayer import TextItem


class SelectionSnapshot:
    def __init__(self, board, *, duplicate_web=None):
        from canvas import layer_order
        plan = TransformPlan(board, board.selected_objects)
        self.order = layer_order(board._strokes, plan.items, tuple(pen for _, pen, _ in plan.pens))
        self.geometry = plan.geometry
        self.rect = board.selection_rect()
        self.duplicate_web = duplicate_web
        self.items = tuple(item.still() if isinstance(item, WebItem) and not duplicate_web else item
                           for item in plan.items)
        self.ink = tuple(replace(pen, cuts=cuts) for _, pen, cuts in plan.pens)

    def paste(self, board, point=None, *, in_place=False):
        ox, oy, pw, ph = board._geometry()
        sx, sy, sw, sh = self.geometry
        x, y, width, height = self.rect
        if in_place:
            cx = ox + (x + width / 2 - sx) * pw / sw
            cy = oy + (y + height / 2 - sy) * ph / sh
        elif point is None:
            vw, vh = board._size()
            cx = (max(0, ox) + min(vw, ox + pw)) / 2
            cy = (max(0, oy) + min(vh, oy + ph)) / 2
        else:
            cx, cy = point
        # Keep proportions and relative positions even on a different page aspect ratio.
        scale = min(pw / sw, pw / max(1, width), ph / max(1, height))
        scaled_w, scaled_h = width * scale, height * scale
        left = max(ox, min(cx - scaled_w / 2, ox + pw - scaled_w))
        top = max(oy, min(cy - scaled_h / 2, oy + ph - scaled_h))
        transform = Transform(sw * scale / pw, sh * scale / ph,
                              (left - ox - (x - sx) * scale) / pw,
                              (top - oy - (y - sy) * scale) / ph)

        self._insert(board, transform)

    def duplicate(self, board):
        ox, oy, pw, ph = self.geometry
        x, y, w, h = self.rect

        def offset(start, end, limit):
            forward = max(0, limit - end)
            backward = max(0, start)
            return min(16, forward) if forward >= 16 or forward >= backward else -min(16, backward)

        dx = offset(x - ox, x + w - ox, pw)
        dy = offset(y - oy, y + h - oy, ph)
        return self._insert(board, Transform(dx=dx / pw, dy=dy / ph))

    def _insert(self, board, transform):
        # Copies share membership with each other, never with earlier pastes.
        groups = defaultdict(lambda: uuid4().hex, {None: None})

        def copy_stroke(stroke):
            cuts = tuple(copy_stroke(cut) for cut in stroke.cuts)
            return replace(transform.stroke(stroke, cuts), brush_aspect=stroke.brush_aspect,
                           group_id=groups[stroke.group_id])

        items = []
        for item in self.items:
            pos = transform.point(item.pos)
            if isinstance(item, WebItem) and self.duplicate_web:
                copy = replace(self.duplicate_web(item), pos=pos)
            else:
                copy = item.copy_at(pos, transform.scale_x)
            if item.group_id is not None:
                copy = replace(copy, group_id=groups[item.group_id],
                               group_clip=transform.group_clip(item.group_clip))
            items.append(copy)
        board.insert_items(items, [copy_stroke(stroke) for stroke in self.ink], self.order)
        return items

    def image(self, board):
        if (len(self.items) == 1 and isinstance(self.items[0], ImageItem)
                and self.items[0].stretch_y == 1 and not self.items[0].group_clip and not self.ink):
            item = self.items[0]
            left, top, right, bottom = item.source_box
            pixels = Gdk.pixbuf_get_from_surface(item.surface, left, top, right - left, bottom - top)
            if item.flip_x:
                pixels = pixels.flip(True)
            return pixels.flip(False) if item.flip_y else pixels
        x, y, width, height = self.rect
        # Include shape outlines, whose centerlines define their selection bounds.
        pad = max((getattr(item, "outline_padding", item.line/2) * self.geometry[2] for item in self.items if hasattr(item, "line")), default=0) + 2
        width, height = width + 2 * pad, height + 2 * pad
        scale = min(1, 2048 / max(1, width, height))
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, ceil(width * scale)), max(1, ceil(height * scale)))
        cr = cairo.Context(surface)
        cr.scale(scale, scale)
        cr.translate(pad - x, pad - y)
        objects = self.items + self.ink
        for i in self.order or range(len(objects)):
            if i < len(self.items):
                cr.save()
                clip_group(cr, objects[i], self.geometry)
                objects[i].paint(cr, self.geometry)
                cr.restore()
            else:
                board._paint_ink(cr, self.geometry, objects[i])
        return Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())


class BoardClipboard:
    def __init__(self, board):
        self.board = board
        self.snapshot = None
        self.owner = Gtk.Invisible()
        self.owner.realize()
        self.owner.connect("selection-get", self._provide)
        self.target = Gdk.Atom.intern("application/x-lessonboard-" + uuid4().hex, False)
        board.connect("destroy", lambda *_: self.owner.destroy())

    def copy(self):
        snapshot = SelectionSnapshot(self.board)
        selection = Gdk.SELECTION_CLIPBOARD
        if not Gtk.selection_owner_set(self.owner, selection, Gdk.CURRENT_TIME):
            return False
        self.snapshot = snapshot
        Gtk.selection_clear_targets(self.owner, selection)
        Gtk.selection_add_target(self.owner, selection, self.target, 0)
        Gtk.selection_add_target(self.owner, selection, Gdk.Atom.intern("image/png", False), 1)
        if (len(snapshot.items) == 1 and isinstance(snapshot.items[0], (TextItem, CodeItem))
                and not snapshot.items[0].group_clip and not snapshot.ink):
            for name in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain"):
                Gtk.selection_add_target(self.owner, selection, Gdk.Atom.intern(name, False), 2)
        return True

    def _provide(self, owner, data, info, timestamp):
        if self.snapshot is None:
            return
        if info == 0:
            data.set(self.target, 8, b"selection")
        elif info == 1:
            data.set_pixbuf(self.snapshot.image(self.board))
        else:
            data.set_text(self.snapshot.items[0].text, -1)
