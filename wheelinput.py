"""Normalize GDK scroll events for stepped controls."""
from math import trunc

import gi

gi.require_version("Gdk", "3.0")
from gi.repository import Gdk


class WheelInput:
    def __init__(self):
        self.remainder = 0.0
        self.wayland_wheel_unit = 1.5

    def deltas(self, event):
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.is_scroll_stop_event():
                self.remainder = 0.0
            _, dx, dy = event.get_scroll_deltas()
            source = event.get_source_device()
            if source and source.get_name() == "Wayland Wheel Scrolling":
                # GTK 3 reports axis distance / 10. Common compositors send
                # 15 units per wheel click, while others send 10.
                distance = max(abs(dx), abs(dy))
                if distance in (1.0, 1.5):
                    self.wayland_wheel_unit = distance
                dx /= self.wayland_wheel_unit
                dy /= self.wayland_wheel_unit
            return dx, dy
        # GDK may synthesize a discrete copy for legacy scroll handlers.
        if event.get_pointer_emulated():
            return 0, 0
        self.remainder = 0.0
        return {
            Gdk.ScrollDirection.UP: (0, -1),
            Gdk.ScrollDirection.DOWN: (0, 1),
            Gdk.ScrollDirection.LEFT: (-1, 0),
            Gdk.ScrollDirection.RIGHT: (1, 0),
        }.get(event.direction, (0, 0))

    def vertical_steps(self, dy):
        if self.remainder * dy > 0:
            self.remainder = 0.0
        self.remainder = round(self.remainder - dy, 9)
        steps = trunc(self.remainder)
        self.remainder -= steps
        return steps


def bind_slider_wheel(slider, increment):
    wheel = WheelInput()

    def scroll(widget, event):
        dx, dy = wheel.deltas(event)
        if dy and abs(dy) >= abs(dx):
            steps = wheel.vertical_steps(dy)
            if steps:
                widget.set_value(widget.get_value() + steps * increment)
        return True

    slider.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
    slider.connect("scroll-event", scroll)
