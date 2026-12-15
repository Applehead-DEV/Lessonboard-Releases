"""Editable straight segment with arrowheads measured in stroke widths."""
from dataclasses import dataclass, field, replace
from math import atan2, ceil, cos, hypot, inf, pi, sin, sqrt, tau

STYLES = {"plain": "Plain line", "end": "Arrow", "both": "Double arrow"}
MIN_HANDLE_SPAN = 8  # Logical screen pixels while resizing, independent of page zoom.


def head_size(length, width, style):
    return min(3 * width, length / (2 if style == "both" else 1))


def line_path(cr, length, width, style, *, dotted=False, head=None):
    """Append a shaft and its heads in uniform coordinates, pointing right."""
    if head is None:
        head = head_size(length, width, style)
    start = head if style == "both" else 0
    end = length-head if style != "plain" else length
    # One filled silhouette keeps translucent joins the same opacity as the shaft.
    half = min(width/2, head/2) if style != "plain" else width/2
    if dotted and end-start > width:
        # Bound the work for subpixel strokes on very large pages.
        dash = max(width, (end-start)/5000)
        for i in range(ceil((end-start)/(5*dash))):
            x = start+i*5*dash
            cr.rectangle(x, -half, min(3*dash, end-x), 2*half)
        half = 0
    cr.move_to(start, -half)
    cr.line_to(end, -half)
    if style != "plain":
        for point in ((end, -head/2), (length, 0), (end, head/2)):
            cr.line_to(*point)
    cr.line_to(end, half)
    cr.line_to(start, half)
    if style == "both":
        for point in ((start, head/2), (0, 0), (start, -head/2)):
            cr.line_to(*point)
    cr.close_path()


def _swept_interval(a, b, radius, half=0):
    """Return the x extent of a swept disk inside the strip -half <= y <= half."""
    low, high = inf, -inf
    # The two circular end caps, including a stationary tap.
    for x, y in (a, b):
        distance = max(0, abs(y) - half)
        if distance <= radius:
            reach = sqrt(max(0, radius*radius - distance*distance))
            low, high = min(low, x-reach), max(high, x+reach)
    # The straight sides may cross the shaft even if both caps miss.
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dy:
        scale = radius / hypot(dx, dy)
        for offset in (scale, -scale):
            x, y = a[0] - dy*offset, a[1] + dx*offset
            for edge in (-half, half):
                t = (edge - y) / dy
                if 0 <= t <= 1:
                    cut = x + t*dx
                    low, high = min(low, cut), max(high, cut)
    return low, high


def _hits_head(a, b, radius, size):
    """Triangle with tip at the origin and a vertical base at x=size."""
    if min(a[0], b[0]) > size + radius:
        return False
    if any(2 * abs(y) <= x <= size for x, y in (a, b)):
        return True
    # Project the sweep into the local frame of each of the three edges.
    corners = ((0, 0), (size, size/2), (size, -size/2), (0, 0))
    for (x, y), (ex, ey) in zip(corners, corners[1:]):
        length = hypot(ex-x, ey-y)
        ux, uy = (ex-x)/length, (ey-y)/length
        def local(point):
            dx, dy = point[0]-x, point[1]-y
            return dx*ux + dy*uy, dy*ux - dx*uy
        low, high = _swept_interval(local(a), local(b), radius)
        if low <= length and high >= 0:
            return True
    return False


@dataclass(frozen=True, eq=False)
class LineItem:
    pos: tuple
    vector: tuple  # Both components use page-width units, like stroke width.
    line: float
    rgb: tuple
    opacity: float
    style: str
    key: object = field(default_factory=object)
    group_id: str | None = field(default=None, kw_only=True)
    group_clip: tuple | None = field(default=None, kw_only=True)  # Page-relative x, y, width, height.

    def copy_at(self, pos, scale):
        return replace(self, pos=pos, vector=tuple(v * scale for v in self.vector),
                       line=self.line * scale, key=object())

    def endpoints(self, geo):
        ox, oy, w, h = geo
        x, y = ox + self.pos[0] * w, oy + self.pos[1] * h
        return (x, y), (x + self.vector[0] * w, y + self.vector[1] * w)

    def aim(self, handle, target, geo, snap, *, minimum=0):
        start, end = self.endpoints(geo)
        anchor = end if handle == "start" else start
        dx, dy = target[0] - anchor[0], target[1] - anchor[1]
        if snap:
            angle = round(atan2(dy, dx) / (pi / 12)) * pi / 12
            length = hypot(dx, dy)
            dx, dy = cos(angle) * length, sin(angle) * length
        ox, oy, w, h = geo
        fraction = 1
        for coord, delta, low, high in ((anchor[0], dx, ox, ox+w), (anchor[1], dy, oy, oy+h)):
            if delta:
                fraction = min(fraction, ((high if delta > 0 else low) - coord) / delta)
        dx, dy = dx * max(0, fraction), dy * max(0, fraction)
        # Drawing a new segment can start at zero. While editing, keep the
        # endpoints distinct even when dragging directly onto the anchor.
        minimum = min(minimum, hypot(*self.vector)*w)
        length = hypot(dx, dy)
        if length < minimum:
            if length:
                dx, dy = dx*minimum/length, dy*minimum/length
            if not length or not (ox <= anchor[0]+dx <= ox+w and oy <= anchor[1]+dy <= oy+h):
                # The new direction points out of the page. Keep the old one.
                factor = (-minimum if handle == "start" else minimum) / hypot(*self.vector)
                dx, dy = self.vector[0]*factor, self.vector[1]*factor
        if handle == "start":
            pos = ((anchor[0]+dx-ox)/w, (anchor[1]+dy-oy)/h)
            return replace(self, pos=pos, vector=(-dx/w, -dy/w))
        return replace(self, vector=(dx/w, dy/w))

    def dimensions(self, geo):
        dx, dy = self.vector
        length = hypot(dx, dy) * geo[2]
        width = self.line * geo[2]
        head = head_size(length, width, self.style)
        return length, width, head

    def rect(self, geo):
        (x, y), (ex, ey) = self.endpoints(geo)
        _, width, head = self.dimensions(geo)
        pad = max(width/2, head/2 if self.style != "plain" else 0)
        return min(x, ex)-pad, min(y, ey)-pad, abs(ex-x)+2*pad, abs(ey-y)+2*pad

    def contains(self, x, y, geo):
        (sx, sy), _ = self.endpoints(geo)
        length, width, head = self.dimensions(geo)
        angle = atan2(self.vector[1], self.vector[0])
        dx, dy = x-sx, y-sy
        along, across = dx*cos(angle)+dy*sin(angle), abs(dy*cos(angle)-dx*sin(angle))
        if not -5 <= along <= length+5:
            return False
        if (self.style != "plain" and along >= length-head or
                self.style == "both" and along <= head):
            return across <= head/2+5
        return across <= width/2+5

    def _cuts(self, points, radius, geo):
        """Cut intervals in pixels along the original line. Arrowheads are indivisible."""
        length, width, head = self.dimensions(geo)
        if not length or not width or not self.opacity:
            return
        (sx, sy), (ex, ey) = self.endpoints(geo)
        ux, uy = (ex-sx)/length, (ey-sy)/length
        start = head if self.style == "both" else 0
        end = length-head if self.style != "plain" else length
        left_head, right_head = start > 0, end < length
        reach = radius + (width/2 if self.style == "plain" else head/2)
        previous = None
        for x, y in points:
            dx, dy = x-sx, y-sy
            b = dx*ux + dy*uy, dy*ux - dx*uy
            a, previous = previous or b, b
            if (min(a[0], b[0]) > length + radius or max(a[0], b[0]) < -radius
                    or min(a[1], b[1]) > reach or max(a[1], b[1]) < -reach):
                continue
            if left_head and _hits_head(a, b, radius, head):
                yield 0, start
                left_head = False
            if right_head and _hits_head((length-a[0], a[1]), (length-b[0], b[1]), radius, head):
                yield end, length
                right_head = False
            if start < end:
                low, high = _swept_interval(a, b, radius, width/2)
                low, high = max(low, start), min(high, end)
                if low < high:
                    yield low, high

    def hit_sweep(self, a, b, radius, geo):
        """Test the visible shaft and arrowheads without the pointer's extra hit padding."""
        return next(self._cuts((a, b), radius, geo), None) is not None

    def erase_brush(self, brush, geo):
        """Split the shaft into editable segments. Retain only original, uncut heads."""
        x, y, w, h = geo
        # Use the finished brush's cached bounds before walking a long path.
        radius = brush.width * w / 2
        left, top, right, bottom = brush.bounds
        sx, sy, sw, sh = self.rect(geo)
        if (sx > x + right*w + radius or sx + sw < x + left*w - radius
                or sy > y + bottom*h + radius or sy + sh < y + top*h - radius):
            return (self,)
        points = ((x + px*w, y + py*h) for px, py in brush.points)
        cuts = sorted(self._cuts(points, radius, geo))
        if not cuts:
            return (self,)
        length = self.dimensions(geo)[0]
        pieces = []
        start = 0
        for end, resume in [*cuts, (length, length)]:
            if end - start > 1e-8:
                # A lone start arrow is represented by a reversed single arrow.
                reverse = start == 0 and self.style == "both"
                style = "end" if reverse or (end == length and self.style != "plain") else "plain"
                offset = (end if reverse else start) / length
                scale = (start-end if reverse else end-start) / length
                dx, dy = self.vector
                pos = self.pos[0] + offset*dx, self.pos[1] + offset*dy*w/h
                pieces.append(replace(self, pos=pos, vector=(dx*scale, dy*scale),
                                      style=style, key=object() if pieces else self.key))
            start = max(start, resume)
        return tuple(pieces)

    def paint(self, cr, geo):
        length, width, _ = self.dimensions(geo)
        if not length:
            return
        cr.save()
        cr.new_path()
        cr.rectangle(*geo)
        cr.clip()
        cr.translate(*self.endpoints(geo)[0])
        cr.rotate(atan2(self.vector[1], self.vector[0]))
        line_path(cr, length, width, self.style)
        cr.set_source_rgba(*self.rgb, self.opacity)
        cr.fill()
        cr.restore()

    def paint_handles(self, cr, geo):
        for x, y in self.endpoints(geo):
            cr.new_path()
            cr.arc(x, y, 4, 0, tau)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(.12, .42, .83)
            cr.set_line_width(1.5)
            cr.stroke()
