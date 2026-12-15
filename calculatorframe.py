"""Screen-space controls around a live calculator. Leave the graph itself to WebKit."""
from dataclasses import replace

from imagecrop import ImageCrop, clamp
from textlayer import handle_at

MARGIN = 7


def transformed(item, geometry, action, dx, dy, *, preview=False):
    """Always transform from the press position, so reversing a drag is lossless."""
    ox, oy, pw, ph = geometry
    x, y, w, h = item.rect(geometry)
    if action.startswith("crop-"):
        crop = ImageCrop(item)
        crop.action = action[-1]
        crop.drag_start = item
        crop.move(geometry, dx, dy)
        return crop.draft
    if action in ("zoom-in", "zoom-out"):
        factor = 1.2 if action == "zoom-out" else 1 / 1.2
        factor = clamp(factor, 160 / item.layout_width, 4000 / max(item.layout_width, item.layout_height))
        return replace(item, layout_width=item.layout_width * factor,
                       layout_height=item.layout_height * factor)
    if action == "move":
        if preview:
            return replace(item, pos=(item.pos[0]+dx/pw, item.pos[1]+dy/ph))
        return replace(item, pos=(clamp(item.pos[0]+dx/pw, 0, max(0, 1-w/pw)),
                                  clamp(item.pos[1]+dy/ph, 0, max(0, 1-h/ph))))

    # Corners scale the existing layout. A plain edge changes how much fits
    # in the browser while keeping its font size and the opposite edge fixed.
    max_w = x+w-ox if "w" in action else ox+pw-x
    max_h = y+h-oy if "n" in action else oy+ph-y
    sx = (-dx if "w" in action else dx) / w
    sy = (-dy if "n" in action else dy) / h
    if len(action) == 2:
        factor = 1 + (sx*w*w + sy*h*h) / (w*w + h*h)
        fx = fy = clamp(factor, min(1, max(80/w, 60/h)), min(max_w/w, max_h/h))
        layout = item
    elif action in ("e", "w"):
        fx = clamp(1+sx, min(1, max(80/w, 160/item.layout_width)), min(max_w/w, 4000/item.layout_width))
        fy = 1
        layout = replace(item, layout_width=item.layout_width * fx)
    else:
        fx = 1
        fy = clamp(1+sy, min(1, max(60/h, 100/item.layout_height)), min(max_h/h, 4000/item.layout_height))
        layout = replace(item, layout_height=item.layout_height * fy)
    px, py = item.pos
    if "w" in action:
        px += w*(1-fx)/pw
    if "n" in action:
        py += h*(1-fy)/ph
    return replace(layout, pos=(px, py), width=item.width * fx)


class CalculatorFrame:
    def __init__(self, board, item):
        self.board = board
        self.item = item
        self.preview = None

    def bounds(self):
        x, y, w, h = self.item.rect(self.board._geometry())
        return x-MARGIN, y-MARGIN, w+2*MARGIN, h+2*MARGIN

    def strip(self, width=106, height=40, grip_offset=None):
        x, y, w, h = self.bounds()
        vw, vh = self.board._size()
        if grip_offset is not None:
            # Stay on the grabbed side until release, just like other objects.
            x += MARGIN + grip_offset[0]
            y += MARGIN + grip_offset[1]
        elif y >= height+6:
            y -= height+6
        elif y+h+height+6 <= vh:
            y += h+6
        elif x+w+width+6 <= vw:
            x += w+6
        elif x >= width+6:
            x -= width+6
        else:
            y += 14
        return round(clamp(x, 0, vw-width)), round(clamp(y, 0, vh-height))

    def action_at(self, x, y, radius=7):
        rect = self.bounds()
        edge = ImageCrop(self.item).hit(self.board._geometry(), x, y, radius, MARGIN)
        if edge and edge != "body":
            return "crop-" + edge
        grip = handle_at(rect, x, y, radius=radius, vertical=True)
        if grip:
            return grip
        l, t, w, h = rect
        if l-radius <= x <= l+w+radius and t-radius <= y <= t+h+radius:
            for name, dist in (("w", x-l), ("e", x-l-w), ("n", y-t), ("s", y-t-h)):
                if abs(dist) <= radius:
                    return name
        return None

    def paint(self, cr):
        if self.preview is not None:
            # WebKit snapshots contain the full view, including cropped pixels.
            # Use the original crop fractions even on a HiDPI screen.
            x, y, w, h = self.item.rect(self.board._geometry())
            l, t, r, b = self.item.source_box
            sw, sh = self.item.surface.get_width(), self.item.surface.get_height()
            cr.save()
            cr.rectangle(x, y, w, h)
            cr.clip()
            cr.translate(x - l*w/(r-l), y - t*h/(b-t))
            cr.scale(w*sw/((r-l)*self.preview.get_width()), h*sh/((b-t)*self.preview.get_height()))
            cr.set_source_surface(self.preview)
            cr.paint()
            cr.restore()
        ImageCrop(self.item).paint_handles(cr, self.board._geometry(), MARGIN)
