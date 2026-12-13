"""Small pull tabs for parked selections, with previews on demand."""
from dataclasses import replace
from math import pi
from time import monotonic

import cairo
from gi.repository import Gdk, Gtk

from timers import ParkedClock


# The 34 x 15 glyph is flush with the page. Extra touch space extends inward.
LENGTH, DEPTH = 46, 30
INWARD = {"left": Gtk.PositionType.RIGHT, "right": Gtk.PositionType.LEFT,
          "top": Gtk.PositionType.BOTTOM, "bottom": Gtk.PositionType.TOP}


def tab_rect(edge, fraction, bounds):
    x, y, w, h = bounds
    side = edge in ("left", "right")
    span = h if side else w
    # Leave room for neighbouring tabs and the fullscreen reveal button.
    margin = min(40 + LENGTH/2, span/2)
    along = round(max(margin, min(span - margin, fraction * span)) - LENGTH/2)
    if side:
        return round(x if edge == "left" else x+w-DEPTH), round(y+along), DEPTH, LENGTH
    return round(x+along), round(y if edge == "top" else y+h-DEPTH), LENGTH, DEPTH


class ParkTabs:
    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.tabs = {}
        self.groups = {}
        self.active = ()
        self.popup = self.press = self.slide = self.sequence = None
        for edge in INWARD:
            tab = Gtk.EventBox(can_focus=True)
            tab.set_no_show_all(True)
            tab.add_events(Gdk.EventMask.BUTTON1_MOTION_MASK | Gdk.EventMask.TOUCH_MASK)
            tab.connect("touch-event", self.touch, edge)
            tab.connect("motion-notify-event", self.move, edge)
            tab.connect("realize", lambda t: t.get_window().set_cursor(
                Gdk.Cursor.new_from_name(t.get_display(), "grab")))
            tab.connect("draw", self.draw, edge)
            tab.connect("button-press-event", self.begin, edge)
            tab.connect("button-release-event", self.end, edge)
            tab.connect("grab-broken-event", self.cancel)
            tab.connect("key-press-event", self.key, edge)
            window.overlay.add_overlay(tab)
            self.tabs[edge] = tab
        window.overlay.connect("get-child-position", self.position)

    def sync(self):
        active = self.board.parking.groups()
        if getattr(self.window, "timers", None):
            active += self.window.timers.parked_here()
        if len(active) == len(self.active) and all(a is b for a, b in zip(active, self.active)):
            return
        self.active = active
        groups = {}
        for group in active:
            groups.setdefault(group.edge, []).append(group)
        self.cancel()
        if self.popup:
            self.popup.destroy()
        self.groups = groups
        for edge, tab in self.tabs.items():
            tab.set_visible(edge in groups)
            if edge in groups:
                count = len(groups[edge])
                title = "Restore" if count == 1 else f"Parked ({count})"
                tab.set_tooltip_text(title)
                tab.get_accessible().set_name(title)
                tab.queue_draw()
        self.reposition()

    def reposition(self):
        if self.groups:
            self.window.overlay.queue_allocate()

    def position(self, overlay, child, rect):
        for edge, groups in self.groups.items():
            if child == self.tabs[edge]:
                side, fraction = self.slide if self.sliding(edge) else (edge, groups[-1].fraction)
                rect.x, rect.y, rect.width, rect.height = tab_rect(
                    side, fraction, self.board.parking.bounds())
                return True
        return False

    def contains(self, x, y):
        """Hit test actual tab allocations in overlay coordinates during fullscreen."""
        for edge in self.groups:
            tab = self.tabs[edge]
            if tab.get_mapped():
                left, top = tab.translate_coordinates(self.window.overlay, 0, 0)
                if left <= x < left + tab.get_allocated_width() and top <= y < top + tab.get_allocated_height():
                    return True
        return False

    def draw(self, tab, cr, edge):
        if edge not in self.groups:
            return
        count = len(self.groups[edge])
        if self.sliding(edge):
            edge = self.slide[0]
        side = edge in ("left", "right")
        offset = 7.5 if edge in ("left", "top") else DEPTH - 7.5
        cr.translate(offset if side else LENGTH/2, LENGTH/2 if side else offset)
        cr.save()
        if side:
            cr.rotate(pi/2)
        cr.rectangle(-17, -7.5, 34, 15)
        cr.set_source_rgb(.08, .38, .33)
        cr.fill_preserve()
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(2 if tab.has_focus() else 1)
        cr.stroke()
        cr.restore()
        cr.set_source_rgb(1, 1, 1)
        cr.set_line_width(1.5)
        cr.save()
        cr.translate(0 if side else -8, -8 if side else 0)
        cr.rotate({"left": 0, "right": pi, "top": pi/2, "bottom": -pi/2}[edge])
        cr.set_line_width(2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.move_to(-2, -3.5)
        cr.line_to(1.5, 0)
        cr.line_to(-2, 3.5)
        cr.stroke()
        cr.restore()
        cr.translate(0 if side else 7, 7 if side else 0)
        if count == 1:
            cr.rectangle(-4, -3.5, 8, 7)
            cr.stroke()
        else:
            label = str(count) if count < 100 else "99+"
            cr.set_font_size(10)
            x, y, w, h, *_ = cr.text_extents(label)
            cr.scale(min(1, 13/max(1, w)), 1)
            cr.move_to(-x-w/2, -y-h/2)
            cr.show_text(label)

    def key(self, tab, event, edge):
        if event.keyval in (Gdk.KEY_space, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.activate(edge)
            return True
        return False

    def sliding(self, edge):
        return self.slide is not None and self.press[0] == edge

    def cancel(self, *_):
        if self.slide:
            self.tabs[self.press[0]].queue_draw()
            self.reposition()
        self.press = self.slide = self.sequence = None

    def point(self, event):
        _, bx, by = self.board.get_window().get_origin()
        return event.x_root-bx, event.y_root-by

    def touch(self, tab, event, edge):
        if event.type == Gdk.EventType.TOUCH_BEGIN:
            if not self.press:
                self.sequence = event.sequence
                self.start(tab, event, edge)
        elif self.press and self.press[0] == edge and self.sequence == event.sequence:
            if event.type == Gdk.EventType.TOUCH_CANCEL:
                self.cancel()
            elif event.type == Gdk.EventType.TOUCH_END:
                self.release(tab, event, edge)
            else:
                self.move(tab, event, edge)
        return True

    def begin(self, tab, event, edge):
        if event.button != 1 or self.press:
            return False
        return self.start(tab, event, edge)

    def start(self, tab, event, edge):
        self.pulling = False
        self.hold_at = monotonic() + tab.get_settings().get_property("gtk-long-press-time") / 1000
        x, y = self.point(event)
        # Allocation can still be from the previous frame just after a restore.
        left, top, _, _ = tab_rect(edge, self.groups[edge][-1].fraction, self.board.parking.bounds())
        offset = (y-top if edge in ("left", "right") else x-left) - LENGTH/2
        self.press = edge, x, y, offset
        return True

    def move(self, tab, event, edge):
        if not self.press or self.press[0] != edge:
            return False
        _, x0, y0, offset = self.press
        x, y = self.point(event)
        if not self.slide and not tab.drag_check_threshold(0, 0, round(x-x0), round(y-y0)):
            return False
        left, top, width, height = self.board.parking.bounds()
        x, y = x-left, y-top
        distances = {"left": x, "right": width-x, "top": y, "bottom": height-y}
        nearest = min(distances, key=distances.get)
        # A quick inward pull restores one item. A hold or a slide along
        # the edge locks onto the perimeter even if the finger drifts.
        if not self.slide and len(self.groups[edge]) == 1:
            dx, dy = x+left-x0, y+top-y0
            inward = {"top": dy, "bottom": -dy, "left": dx, "right": -dx}[edge]
            parallel = abs(dy if edge in ("left", "right") else dx)
            if monotonic() < self.hold_at and inward > parallel:
                self.pulling = True
            if self.pulling and nearest == edge and inward > parallel:
                return True
            if self.pulling and distances[nearest] > DEPTH:
                return True
        prior = self.slide[0] if self.slide else edge
        if distances[prior] <= distances[nearest] + 4:
            nearest = prior
        along, span = (y, height) if nearest in ("left", "right") else (x, width)
        fraction = (along - (offset if nearest == edge else 0)) / max(1, span)
        self.slide = nearest, min(1., max(0., fraction))
        tab.queue_draw()
        self.reposition()
        return True

    def end(self, tab, event, edge):
        if event.button != 1 or not self.press or self.press[0] != edge:
            return False
        return self.release(tab, event, edge)

    def release(self, tab, event, edge):
        dragged = self.move(tab, event, edge)
        slide = self.slide
        self.cancel()
        if not dragged:
            self.activate(edge)
        elif slide:
            dest, fraction = slide
            groups = self.groups[edge] + (self.groups.get(dest, []) if dest != edge else [])
            self.board.parking.reposition_tab(groups, dest, fraction)
            for group in groups:
                if isinstance(group, ParkedClock):
                    group.card.parked = replace(group, edge=dest, fraction=fraction)
            self.sync()
        else:
            self.restore(self.groups[edge][0], self.point(event))
        return True

    def restore(self, group, point=None):
        if isinstance(group, ParkedClock):
            self.window.timers.restore(group, point)
        elif point is None:
            self.board.parking.restore(group)
        else:
            self.board.parking.restore(group, point)

    def activate(self, edge):
        groups = self.groups[edge]
        if len(groups) == 1:
            self.restore(groups[0])
            return
        if self.popup:
            self.popup.destroy()
        popup = self.popup = Gtk.Popover.new(self.tabs[edge])
        popup.set_position(INWARD[edge])
        popup.connect("closed", lambda p: p.destroy())
        popup.connect("destroy", lambda *_: setattr(self, "popup", None))
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(min(220, max(96, self.board.get_allocated_height()-100)))
        grid = Gtk.Grid(row_spacing=2, column_spacing=2, margin=2)
        columns = 2 if self.board.get_allocated_width() >= 440 else 1
        for index, group in enumerate(reversed(groups)):
            tile = Gtk.Button()
            if isinstance(group, ParkedClock):
                title = "Restore " + group.card.title()
                tile.add(group.tile())
            else:
                title = f"Restore parked selection {len(groups)-index}"
                image = Gtk.DrawingArea(width_request=144, height_request=86)
                image.connect("draw", self.thumbnail, group)
                tile.add(image)
            tile.set_tooltip_text(title)
            tile.get_accessible().set_name(title)
            tile.connect("clicked", self.choose, group)
            grid.attach(tile, index % columns, index // columns, 1, 1)
        scroll.add(grid)
        popup.add(scroll)
        popup.show_all()
        popup.popup()

    def thumbnail(self, image, cr, group):
        # Render only when a tile scrolls into view. Cache until the picker closes.
        if not hasattr(image, "preview"):
            from parkpreview import preview
            image.preview = preview(self.board, group)
        # Paper and toolbar themes can differ. Use the actual paper color for ink.
        paper = self.window.pages[self.window.index].document
        cr.set_source_rgb(*getattr(paper, "rgb", (.94, .94, .94)))
        cr.paint()
        cr.set_source_surface(image.preview)
        cr.paint()

    def choose(self, button, group):
        self.popup.destroy()
        self.restore(group)
