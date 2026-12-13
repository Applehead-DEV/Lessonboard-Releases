"""Temporary, page-local storage for selections moved past a visible edge."""
from dataclasses import replace

from canvas import Park, RestorePark, layer_order, parked_groups
from pageitems import PageAddition
from selection import Transform, TransformPlan, group_bounds


class Parking:
    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.target = None

    def groups(self):
        return parked_groups(self.board._strokes)

    def bounds(self):
        return self.window.visible_page_bounds()

    def track(self, origin, dx, dy):
        l, t, w, h = self.bounds()
        x, y = origin[0]+dx, origin[1]+dy
        # Require deliberate movement toward the edge, so a grip that already
        # sits in the margin can still be dragged parallel to the page.
        hits = [(edge, depth, distance, fraction)
                for edge, depth, distance, fraction in (
                    ("left", l-x, -dx, (y-t)/h), ("right", x-l-w, dx, (y-t)/h),
                    ("top", t-y, -dy, (x-l)/w), ("bottom", y-t-h, dy, (x-l)/w))
                if depth >= -3 and distance >= 12]
        if not hits:
            self.clear()
            return
        # At a corner keep the first edge reached, even if the hand drifts.
        first = self.target[0] if self.target else None
        edge, _, _, fraction = max(hits, key=lambda hit: (hit[0] == first, hit[1]/hit[2]))
        self.target = edge, max(0., min(1., fraction))
        self.board.queue_draw()

    def clear(self):
        if self.target:
            self.target = None
            self.board.queue_draw()

    def paint_target(self, cr):
        if not self.target:
            return
        edge, f = self.target
        x, y, w, h = self.bounds()
        cr.save()
        cr.set_source_rgb(.02, .65, .53)
        if edge in ("left", "right"):
            cr.rectangle(x if edge == "left" else x+w-4, y+max(0, min(h-64, f*h-32)), 4, 64)
        else:
            cr.rectangle(x+max(0, min(w-64, f*w-32)), y if edge == "top" else y+h-4, 64, 4)
        cr.fill()
        cr.restore()

    def park(self, edge, fraction):
        board = self.board
        targets = board.selected_objects
        if not targets:
            return
        board._selection.cancel()
        content = self.selection_content(TransformPlan(board, targets))
        if content.items or content.ink:
            board._commit_pointer(Park(targets, edge, fraction, content), ())

    def selection_content(self, plan):
        order = layer_order(self.board._strokes, plan.items, tuple(pen for _, pen, _ in plan.pens))
        # Detach strokes from chronological erasers, preserving existing cuts.
        ink = tuple(replace(pen, cuts=cuts) for _, pen, cuts in plan.pens)
        return PageAddition(plan.items, ink, order)

    def reposition_tab(self, groups, edge, fraction):
        """Move the tab without adding an undo step or changing lesson content."""
        moved = {id(g): replace(g, edge=edge, fraction=fraction) for g in groups
                 if isinstance(g, Park) and (g.edge, g.fraction) != (edge, fraction)}
        if not moved:
            return
        page = self.window.pages[self.window.index]
        for index, op in enumerate(page.strokes):
            if id(op) in moved:
                page.strokes[index] = moved[id(op)]
        # A restore that was undone refers to the exact park record by identity.
        for index, (order, op) in enumerate(page.redo_strokes):
            if isinstance(op, RestorePark) and id(op.source) in moved:
                page.redo_strokes[index] = order, replace(op, source=moved[id(op.source)])
        self.window.files.changed()

    def restore(self, group, point=None):
        if (self.window.importing or self.window.pending_page or
                not any(op is group for op in self.groups())):
            return
        self.window.finish_editors(deselect=True)
        self.window.select_tool("pointer")
        content = group.content
        geo = self.board._geometry()
        left, top, width, height = group_bounds(content.items + content.ink, geo)
        right, bottom = left + width, top + height
        x, y, w, h = self.bounds()
        # Tap returns to the old position. When the view has changed, bring
        # the object back within reach, retaining its size at every zoom.
        def offset(a, b, low, size, axis):
            start = a if point is None else point[axis] - (b-a)/2
            end = low+size-(b-a)
            return min(max(low,end), max(min(low,end),start))-a
        dx = offset(left, right, x, w, 0)/geo[2]
        dy = offset(top, bottom, y, h, 1)/geo[3]
        if dx or dy:
            shift = Transform(dx=dx, dy=dy)
            def move(mark):
                return shift.stroke(mark, tuple(move(cut) for cut in mark.cuts))
            items = tuple(replace(item, pos=shift.point(item.pos), group_clip=shift.group_clip(item.group_clip))
                          for item in content.items)
            content = PageAddition(items, tuple(move(mark) for mark in content.ink), content.order)
        self.board._commit_pointer(RestorePark(content.items, content.ink, content.order, source=group),
                                   content.items + content.ink)
        self.board.grab_focus()
