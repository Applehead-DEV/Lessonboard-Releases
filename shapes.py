"""Vector shapes with page-relative dimensions and screen-sized editing handles."""
from dataclasses import dataclass, field, replace
from math import atan2, copysign, cos, degrees, hypot, pi, sin, sqrt, tau

import cairo

from lineitem import MIN_HANDLE_SPAN, line_path


SHAPES = {"square": "Square", "circle": "Circle", "equilateral": "Equilateral triangle",
          "right": "Right triangle", "quadrant": "One quadrant", "axes": "Four quadrants"}
AXES = ("quadrant", "axes")
ASPECT_RATIOS = {"equilateral": sqrt(3) / 2, "arrow": .5}
HANDLES = {"nw": (-1, -1), "n": (0, -1), "ne": (1, -1), "e": (1, 0),
           "se": (1, 1), "s": (0, 1), "sw": (-1, 1), "w": (-1, 0)}


def rotate(x, y, angle):
    c, s = cos(angle), sin(angle)
    return c*x - s*y, s*x + c*y


@dataclass(frozen=True, eq=False)
class ShapeItem:
    kind: str
    pos: tuple  # Center in normalized page coordinates.
    width: float  # Both dimensions and line width are fractions of page width.
    height: float
    rgb: tuple
    line: float
    opacity: float
    angle: float = 0
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.
    flip_x: bool = False
    flip_y: bool = False
    fill: tuple | None = None  # RGBA, independent of the outline.
    outline_style: str = "solid"
    crop: tuple | None = None  # Visible fractions of the unflipped axes.

    @property
    def source_box(self):
        return self.crop or (0., 0., 1., 1.)

    @property
    def outline_padding(self):
        # Arrowheads at the L's open ends extend past the shaft centerline.
        if self.kind == "quadrant":
            return max(self.line, self.axis_head()) / 2
        return self.line / 2

    def axis_head(self):
        # Measure the uncropped axes in page units. Match the 12px line
        # head on a new 120px, 4px-wide graph and scale both tips uniformly.
        l, t, r, b = self.source_box
        short = min(self.width/(r-l), self.height/(b-t))
        head = max(2*self.line, sqrt(.3 * short * self.line))
        return min(head, short / (2 if self.kind == "axes" else 1))

    def axis_geometry(self, geo):
        """Full source in local coordinates relative to the visible center."""
        l, t, r, b = self.source_box
        w = self.width*geo[2]/(r-l)
        h = self.height*geo[2]/(b-t)
        return -(r+l)*w/2, -(t+b)*h/2, w, h

    def reflect_axes(self, geo, bounds, flip_x, flip_y):
        """Keep the graph origin fixed, including after a crop or rotation."""
        if (flip_x, flip_y) == (self.flip_x, self.flip_y):
            return self
        x, y, w, h = self.axis_geometry(geo)
        if self.kind == "axes":
            x, y = x+w/2, y+h/2
        else:
            y += h
        # Mirror in the graph's own coordinate system before rotating back.
        dx, dy = rotate(2*x*(flip_x-self.flip_x), 2*y*(flip_y-self.flip_y), self.angle)
        left, top, width, height = self.rect(geo)
        pad = self.outline_padding * geo[2]

        def constrain(delta, start, size, low, span):
            if not delta or size+2*pad > span:
                return 0
            return min(low+span-pad-size-start, max(low+pad-start, delta))

        dx = constrain(dx, left, width, bounds[0], bounds[2])
        dy = constrain(dy, top, height, bounds[1], bounds[3])
        return replace(self, pos=(self.pos[0]+dx/geo[2], self.pos[1]+dy/geo[3]),
                       flip_x=flip_x, flip_y=flip_y)

    def crop_edge(self, geo, edge, dx, dy):
        # Work in the original orientation so cropped axes can be rotated,
        # mirrored, resized and later expanded from the correct edge.
        _, _, w, h = self.axis_geometry(geo)
        sx, sy = HANDLES[edge]
        dx, dy = rotate(dx, dy, -self.angle)
        fx, fy = (-1 if self.flip_x else 1), (-1 if self.flip_y else 1)
        l, t, r, b = self.source_box
        left, top, right, bottom = l, t, r, b
        ax, ay = (0., 1.) if self.kind == "quadrant" else (.5, .5)
        # Always retain at least one shaft to grab.
        min_w, min_h = min(r-l, 1/w), min(b-t, 1/h)
        if sx*fx < 0:
            left = max(0., min(l+dx*fx/w, r-min_w, 1 if t <= ay <= b else ax))
        elif sx*fx > 0:
            right = min(1., max(r+dx*fx/w, l+min_w, 0 if t <= ay <= b else ax))
        elif sy*fy < 0:
            top = max(0., min(t+dy*fy/h, b-min_h, 1 if l <= ax <= r else ay))
        elif sy*fy > 0:
            bottom = min(1., max(b+dy*fy/h, t+min_h, 0 if l <= ax <= r else ay))
        box = left, top, right, bottom
        if box == self.source_box:
            return self
        x, y = rotate(fx*(left-l+right-r)*w/2, fy*(top-t+bottom-b)*h/2, self.angle)
        return replace(self, pos=(self.pos[0]+x/geo[2], self.pos[1]+y/geo[3]),
                       width=(right-left)*w/geo[2], height=(bottom-top)*h/geo[2],
                       crop=None if box == (0, 0, 1, 1) else box)

    def paint_capture_guide(self, cr, geo):
        """Show the graph pin limits only on the editable canvas."""
        w, h = self.width*geo[2], self.height*geo[2]
        cr.save()
        cr.translate(*self.center(geo))
        cr.rotate(self.angle)
        cr.scale(-1 if self.flip_x else 1, -1 if self.flip_y else 1)
        cr.set_source_rgba(.44, .52, .60, .50)
        cr.set_line_width(1)
        cr.set_dash((3, 4))
        if self.kind == "quadrant" and not self.crop:
            cr.move_to(-w/2, -h/2)
            cr.line_to(w/2, -h/2)
            cr.line_to(w/2, h/2)
        else:
            cr.rectangle(-w/2, -h/2, w, h)
        cr.stroke()
        cr.restore()

    def paint_axes(self, cr, geo, show_source):
        left, top, w, h = self.axis_geometry(geo)
        weight = self.line*geo[2]
        head = self.axis_head()*geo[2]
        both = self.kind == "axes"
        style = "both" if both else "end"
        cr.scale(-1 if self.flip_x else 1, -1 if self.flip_y else 1)
        cr.translate(left, top)
        if self.crop or show_source:
            l, t, r, b = self.source_box
            pad = max(weight, head)
            # Only cut at cropped sides. The L heads straddle the original edge.
            x, y = (l*w if l else -pad), (t*h if t else -pad)
            end_x, end_y = (r*w if r < 1 else w+pad), (b*h if b < 1 else h+pad)
            if show_source:
                cr.rectangle(-pad, -pad, w+2*pad, h+2*pad)
                cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(x, y, end_x-x, end_y-y)
            cr.clip()
            cr.set_fill_rule(cairo.FILL_RULE_WINDING)
        dotted = self.outline_style == "dotted"
        cr.translate(0, h/2 if both else h)
        if not both:
            # Close the outside corner of the two butt-ended shafts.
            side = min(weight, w, h)
            cr.rectangle(-side/2, -side/2, side, side)
        line_path(cr, w, weight, style, dotted=dotted, head=head)
        cr.translate(w/2 if both else 0, h/2 if both else 0)
        cr.rotate(-pi/2)
        line_path(cr, h, weight, style, dotted=dotted, head=head)
        cr.set_source_rgba(*self.rgb, self.opacity * (.35 if show_source else 1))
        cr.fill()

    @classmethod
    def at_point(cls, kind, point, geo, color, line, opacity, fill=None):
        ox, oy, pw, ph = geo
        width = min(120, pw / 4, ph / 4)
        height = width * ASPECT_RATIOS.get(kind, 1)
        cx = max(width / 2, min(point[0] - ox, pw - width / 2))
        cy = max(height / 2, min(point[1] - oy, ph - height / 2))
        return cls(kind, (cx / pw, cy / ph), width / pw, height / pw, color, line / pw, opacity, fill=fill)

    def copy_at(self, pos, scale):
        return replace(self, key=object(), pos=pos, width=self.width * scale, height=self.height * scale, line=self.line * scale)

    def center(self, geo):
        return geo[0] + self.pos[0]*geo[2], geo[1] + self.pos[1]*geo[3]

    def rect(self, geo):
        cx, cy = self.center(geo)
        c, s = abs(cos(self.angle)), abs(sin(self.angle))
        w = (self.width*c + self.height*s)*geo[2]
        h = (self.width*s + self.height*c)*geo[2]
        return cx-w/2, cy-h/2, w, h

    def contains(self, x, y, geo):
        cx, cy = self.center(geo)
        lx, ly = rotate(x-cx, y-cy, -self.angle)
        lx = -lx if self.flip_x else lx
        ly = -ly if self.flip_y else ly
        u, v = lx/(self.width*geo[2]) + .5, ly/(self.height*geo[2]) + .5
        if self.kind in AXES:
            # Leave the graph interior free for selecting plotted points and notes.
            radius = self.line*geo[2]/2 + 5
            left, top, w, h = self.axis_geometry(geo)
            pad = self.outline_padding*geo[2]+5
            if not (-pad <= u*self.width*geo[2] <= self.width*geo[2]+pad and
                    -pad <= v*self.height*geo[2] <= self.height*geo[2]+pad):
                return False
            x, y = lx-left, ly-top
            both = self.kind == "axes"
            size = self.axis_head()*geo[2]
            def hit(along, across, length):
                at_head = along >= length-size or (both and along <= size)
                return abs(across) <= (size/2+5 if at_head else radius)
            return hit(x, y-(h/2 if both else h), w) or hit(h-y, x-(w/2 if both else 0), h)
        if not (0 <= u <= 1 and 0 <= v <= 1):
            return False
        if self.kind == "circle":
            return (2*u-1)**2 + (2*v-1)**2 <= 1
        if self.kind == "equilateral":
            return abs(2*u-1) <= v
        if self.kind == "arrow":
            half_height = .2 if u < .6 else (1 - u) / .8
            return abs(v - .5) <= half_height
        return self.kind != "right" or u <= v

    def paint(self, cr, geo, *, show_source=False):
        cr.save()
        cr.rectangle(*geo)
        cr.clip()
        cr.translate(*self.center(geo))
        cr.rotate(self.angle)
        if self.kind in AXES:
            self.paint_axes(cr, geo, show_source)
            cr.restore()
            return
        w, h = self.width*geo[2], self.height*geo[2]
        cr.save()
        cr.scale(-w/2 if self.flip_x else w/2, -h/2 if self.flip_y else h/2)
        if self.kind == "circle":
            cr.arc(0, 0, 1, 0, tau)
        elif self.kind == "arrow":
            cr.move_to(-1, -.4)
            for point in ((.2, -.4), (.2, -1), (1, 0), (.2, 1), (.2, .4), (-1, .4)):
                cr.line_to(*point)
            cr.close_path()
        elif self.kind == "square":
            cr.rectangle(-1, -1, 2, 2)
        else:
            cr.move_to(0 if self.kind == "equilateral" else -1, -1)
            cr.line_to(1, 1)
            cr.line_to(-1, 1)
            cr.close_path()
        cr.restore()
        if self.fill is not None:
            cr.set_source_rgba(*self.fill)
            cr.fill_preserve()
        cr.set_source_rgba(*self.rgb, self.opacity)
        weight = self.line * geo[2]
        cr.set_line_width(weight)
        if self.outline_style == "dotted":
            cr.set_line_cap(cairo.LINE_CAP_BUTT)
            cr.set_dash((3 * weight, 2 * weight))
        cr.set_line_join(cairo.LINE_JOIN_MITER)
        cr.set_miter_limit(2.5)
        cr.stroke()
        cr.restore()

    def handles(self, geo):
        cx, cy = self.center(geo)
        w, h = self.width*geo[2], self.height*geo[2]
        offsets = {name: (sx*w/2, sy*h/2) for name, (sx, sy) in HANDLES.items()}
        offsets["rotate"] = (0, -h/2-24)
        points = {}
        for name, offset in offsets.items():
            x, y = rotate(*offset, self.angle)
            points[name] = cx+x, cy+y
        return points

    def handle_at(self, x, y, geo, radius=7):
        distances = [(hypot(x-px, y-py), name) for name, (px, py) in self.handles(geo).items()]
        distance, name = min(distances)
        return name if distance <= radius else None

    def transformed(self, action, origin, dx, dy, geo, snap):
        cx, cy = self.center(geo)
        if action == "rotate":
            x, y = origin[0]-cx, origin[1]-cy
            angle = self.angle + atan2(y+dy, x+dx) - atan2(y, x)
            if snap:
                angle = round(angle/(pi/12)) * (pi/12)
            return replace(self, angle=angle % tau)
        sx, sy = HANDLES[action]
        lx, ly = rotate(dx, dy, -self.angle)
        w, h = self.width*geo[2], self.height*geo[2]
        nw, nh = w + sx*lx, h + sy*ly
        if sx and sy:
            # A diagonal proportional drag follows the pointer exactly. Off
            # the diagonal, blend the two scale factors continuously through
            # either axis, keeping the opposite corner stationary.
            scale = max(min(1, MIN_HANDLE_SPAN/min(w, h)), sqrt(abs(nw/w * nh/h)))
            nw, nh = copysign(w*scale, nw), copysign(h*scale, nh)
        else:
            nw = copysign(max(min(w, MIN_HANDLE_SPAN), abs(nw)), nw)
            nh = copysign(max(min(h, MIN_HANDLE_SPAN), abs(nh)), nh)
        shift_x, shift_y = rotate(sx*(nw-w)/2, sy*(nh-h)/2, self.angle)
        moved = replace(self, pos=(self.pos[0]+shift_x/geo[2], self.pos[1]+shift_y/geo[3]),
                        width=abs(nw)/geo[2], height=abs(nh)/geo[2],
                        flip_x=self.flip_x ^ (nw < 0), flip_y=self.flip_y ^ (nh < 0))
        if (nw < 0 or nh < 0) and not all(0 <= c <= 1 for c in moved.pos):
            # A mirror around the page edge would put the entire shape outside.
            _, _, width, height = moved.rect(geo)

            def inside(center, size, span):
                if 0 <= center <= 1:
                    return center
                half = min(.5, size/(2*span))
                return max(half, min(1-half, center))

            return replace(moved, pos=(inside(moved.pos[0], width, geo[2]),
                                       inside(moved.pos[1], height, geo[3])))
        return moved

    def paint_handles(self, cr, geo, rotating):
        points = self.handles(geo)
        cr.save()
        cr.set_source_rgb(.15,.43,.83)
        cr.set_line_width(1.5)
        cr.move_to(*points["nw"])
        for name in ("ne", "se", "sw"):
            cr.line_to(*points[name])
        cr.close_path()
        cr.set_dash((5,3))
        cr.stroke()
        cr.set_dash(())
        cr.move_to(*points["n"])
        cr.line_to(*points["rotate"])
        cr.stroke()
        for name, (x,y) in points.items():
            if name == "rotate":
                cr.arc(x,y,5,0,tau)
            else:
                cr.rectangle(x-3.5,y-3.5,7,7)
            cr.set_source_rgb(1,1,1)
            cr.fill_preserve()
            cr.set_source_rgb(.15,.43,.83)
            cr.stroke()
        if rotating:
            x,y = points["rotate"]
            cr.set_source_rgba(.1,.13,.17,.95)
            cr.rectangle(x+9,y-12,41,21)
            cr.fill()
            cr.set_source_rgb(1,1,1)
            cr.set_font_size(12)
            cr.move_to(x+13,y+3)
            cr.show_text(f"{round(degrees(self.angle)) % 360}°")
        cr.restore()
