"""One-shot placement of a full-size still, in board pixels."""

GAP = 16  # Clear the live frame and its resize grips.


def _overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    width = min(x+w, u+s) - max(x, u)
    if width <= 0:
        return 0
    return width * max(0, min(y+h, v+t) - max(y, v))


def _along_edge(x, y, w, h, left, top, bw, bh):
    """Try each side, sliding only along the visible part of the source."""
    last = top+bh-h
    for start in (x+w+GAP, x-GAP-w):
        if left <= start and start+w <= left+bw:
            for row in dict.fromkeys((max(top, min(y, last)), top, last)):
                if row < y+h and row+h > y:
                    yield abs(row-y), start, row


def placement(source, bounds, obstacles=()):
    """Return a clear adjacent pin rectangle, or None if it cannot fit."""
    x, y, w, h = source
    left, top, bw, bh = bounds
    if w > bw or h > bh or not _overlap(source, bounds):
        return None
    options = list(_along_edge(x, y, w, h, left, top, bw, bh))
    options.extend((shift, u, v) for shift, v, u in _along_edge(y, x, h, w, top, left, bh, bw))
    obstacles = tuple(obstacles)
    for _, u, v in sorted(options, key=lambda option: option[0]):
        pin = u, v, w, h
        if not any(_overlap(pin, other) for other in obstacles):
            return pin
    return None


def _anchors(start, span, size, pos):
    end = max(start, start+span-size)
    points = (pos+size+GAP, pos-size-GAP, pos, start, end, (start+end)/2)
    return dict.fromkeys(max(start, min(point, end)) for point in points)


def fallback(source, bounds, obstacles=()):
    """Find a clear full-size spot or offset the copy slightly like a duplicate."""
    x, y, w, h = source
    left, top, bw, bh = bounds
    obstacles = tuple(other for other in obstacles if _overlap(other, bounds))

    # Look for an open spot elsewhere before staggering the pin on top.
    # A fixed set of positions keeps the search linear in the number of strokes.
    cols = _anchors(left, bw, w, x)
    rows = _anchors(top, bh, h, y)
    candidates = ((u, v, w, h) for u in cols for v in rows)
    for pin in sorted(candidates, key=lambda r: (r[0]-x)**2 + (r[1]-y)**2):
        if not _overlap(pin, source) and not any(_overlap(pin, other) for other in obstacles):
            return pin

    def offset(pos, start, end, step):
        delta = step if end-pos >= 24 or end-pos >= pos-start else -step
        return max(start, min(pos+delta, end))

    # Keep a corner of the previous pin exposed, even after repeated clicks.
    occupied = {(round(u), round(v)) for u, v, _, _ in obstacles}
    occupied.add((round(x), round(y)))
    for step in (24, 48, 72, -24, -48, -72):
        u = offset(x, left, left+bw-w, step)
        v = offset(y, top, top+bh-h, step)
        if step == 24:
            first = u, v, w, h
        if (round(u), round(v)) not in occupied:
            return u, v, w, h
    return first
