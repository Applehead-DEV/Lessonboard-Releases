"""Vector shapes with page-relative dimensions and screen-sized editing handles."""
from dataclasses import dataclass, field, replace
from math import atan2, copysign, cos, degrees, hypot, pi, sin, sqrt, tau

import cairo


SHAPES = {"square": "Square", "circle": "Circle", "equilateral": "Equilateral triangle",
          "right": "Right triangle"}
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
    flip_x: bool = False
    flip_y: bool = False
    fill: tuple | None = None  # RGBA, independent of the outline.
    outline_style: str = "solid"

    @classmethod
    def at_point(cls, kind, point, geo, color, line, opacity):
        ox, oy, pw, ph = geo
        width = min(120, pw / 4, ph / 4)
        height = width * ASPECT_RATIOS.get(kind, 1)
        cx = max(width / 2, min(point[0] - ox, pw - width / 2))
        cy = max(height / 2, min(point[1] - oy, ph - height / 2))
        return cls(kind, (cx / pw, cy / ph), width / pw, height / pw, color, line / pw, opacity)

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

    def paint(self, cr, geo):
        cr.save()
        cr.rectangle(*geo)
        cr.clip()
        cr.translate(*self.center(geo))
        cr.rotate(self.angle)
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
            scale = max(.01/min(w, h), sqrt(abs(nw/w * nh/h)))
            nw, nh = copysign(w*scale, nw), copysign(h*scale, nh)
        else:
            nw = copysign(max(.01, abs(nw)), nw)
            nh = copysign(max(.01, abs(nh)), nh)
        shift_x, shift_y = rotate(sx*(nw-w)/2, sy*(nh-h)/2, self.angle)
        return replace(self, pos=(self.pos[0]+shift_x/geo[2], self.pos[1]+shift_y/geo[3]),
                       width=abs(nw)/geo[2], height=abs(nh)/geo[2],
                       flip_x=self.flip_x ^ (nw < 0), flip_y=self.flip_y ^ (nh < 0))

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
