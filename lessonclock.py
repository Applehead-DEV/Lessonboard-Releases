"""Session clocks. All state changes and reads use the same elapsed-time clock."""
from dataclasses import dataclass
import math
import time


def now():
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)  # Includes Linux suspend.
    return time.monotonic()


def digits(seconds):
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02}:{seconds:02}"


@dataclass(eq=False)
class Clock:
    page: object  # None follows the teacher.
    duration: int
    volume: int
    watch: bool = False
    label: str = ""

    def __post_init__(self):
        self.reset()

    def reset(self):
        self.total = self.duration
        self.elapsed = 0
        self.started = None
        self.state = "Ready"

    def read(self, at):
        elapsed = self.elapsed
        if self.started is not None:
            elapsed += at - self.started
        return int(elapsed) if self.watch else max(0, self.total - int(elapsed))

    def tick(self, at):
        """Report an expiry exactly once, even after a delayed dispatch."""
        if self.started is None or self.watch or self.read(at):
            return False
        self.elapsed = self.total
        self.started = None
        self.state = "Time’s up"
        return True

    def toggle(self, at):
        if self.state == "Time’s up":
            self.reset()
        elif self.started is None:
            self.started = at
            self.state = "Running"
        else:
            self.elapsed += at - self.started
            self.started = None
            self.state = "Paused"

    def extend(self, at):
        if self.watch:
            return
        if self.state == "Time’s up":
            self.total = 60
            self.elapsed = 0
            self.started = at
            self.state = "Running"
        else:
            self.total += 60

    def shorten(self, at):
        if self.watch or self.state == "Time’s up":
            return
        if self.read(at) > 60:
            self.total -= 60
        else:
            # Use the normal expiry path even when paused. tick() consumes it once.
            self.elapsed = self.total
            self.started = at

    def configure(self, duration, watch, at):
        if (self.duration, self.watch) != (duration, watch):
            running = self.started is not None
            self.duration, self.watch = duration, watch
            self.reset()
            if running:
                self.toggle(at)
