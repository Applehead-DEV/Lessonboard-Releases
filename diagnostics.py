"""One local problem report. No input values, URLs, exception text or uploads."""
from collections import deque
from datetime import datetime, timezone
import faulthandler
import mmap
import os
from pathlib import Path
import re
import struct
import sys
import threading
import time
import traceback

LIMIT = 8192
STALL_SECONDS = 20
RETENTION = 7 * 24 * 60 * 60
_APP = Path(__file__).parent
_MODULES = {p.name for p in _APP.glob("*.py")}


# Only numeric IDs and times enter the shared crash context. Append new IDs
# at the end so a new build can still read a fault left by the previous build.
_PAGE_ACTIONS = ("Next page", "Previous page", "Page selected")
_PAGE_STAGES = {"Rendering page": "rendering", "Page displayed": "displayed"}
_ACTIONS = (
    "Board ready", "More opened", "More closed", "Table picker opened",
    "Table picker closed", "Table lines opened", "Table lines closed",
    "Tool pointer", "Tool pen", "Tool eraser", "Tool line", "Tool shape", "Tool text",
    "Tool code", "Tool pan", "PDF imported", "PDF imported (50+ pages)",
    "Previews opened", "Previews closed", "Preview scroll", "Preview swipe",
    "Preview wheel", "Cell editing", "Browser editing", "Desmos editing",
    "Clock settings", "Fullscreen", "Windowed",
    *_PAGE_ACTIONS, *_PAGE_STAGES,
    *(f"{action} ({stage})" for action in _PAGE_ACTIONS for stage in _PAGE_STAGES.values()),
)
_MAGIC = b"LBctx01:"
_RECORD = struct.Struct("<IB")
_SLOTS = 12
_SIZE = len(_MAGIC) + _SLOTS * _RECORD.size
_FAULTS = {
    "access violation", "stack overflow", "illegal instruction", "integer divide by zero",
    "integer overflow", "segmentation fault", "bus error", "aborted", "floating point exception",
}


def _fault_reason(data):
    # Never include arbitrary exception text, memory addresses or paths.
    for line in data.splitlines():
        if line.startswith(("Windows fatal exception: ", "Fatal Python error: ")):
            label = line.partition(": ")[2].strip().lower()
            if label in _FAULTS or re.fullmatch(r"(?:code )?0x[0-9a-f]{8}", label):
                return "Native crash on previous run (" + label + ")"
    return "Native crash on previous run"


def _lock_context(file):
    # Independent Lessonboard processes must not overwrite a live context.
    if sys.platform == "win32":
        import msvcrt
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _location(filename, line):
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    if name in _MODULES:
        return f"{name}:{line}"


class Reports:
    def __init__(self, directory, version):
        self.path = Path(directory) / "reports" / "last-problem.txt"
        self.version = version
        self.recent = deque(maxlen=_SLOTS)
        self.context = None
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.native = None
        self.last_write = None
        self.beat()

    def note(self, action):
        # Only fixed labels supplied by the app. Never pass widget text here.
        # Momentum can keep scrolling without another touch. Repeated updates
        # should not evict the import or the action that started the scroll.
        scroll = ("Preview scroll", "Preview swipe", "Preview wheel")
        replace = False
        # A burst of page turns must not push the preceding swipe out of
        # the report. Update the status of the turn in its original slot.
        if self.recent and action in _PAGE_STAGES:
            last = self.recent[-1][1]
            turn = last.removesuffix(" (rendering)")
            if turn in _PAGE_ACTIONS:
                action = f"{turn} ({_PAGE_STAGES[action]})"
                replace = True
        elif self.recent and action in scroll and self.recent[-1][1] in scroll:
            if action == "Preview scroll":
                action = self.recent[-1][1]
            if action == self.recent[-1][1]:
                replace = True
        if replace:
            self.recent.pop()
        self.recent.append((time.monotonic(), action))
        if self.context is not None and action in _ACTIONS:
            if not replace:
                self.context.move(len(_MAGIC), len(_MAGIC) + _RECORD.size, (_SLOTS - 1) * _RECORD.size)
            _RECORD.pack_into(self.context, _SIZE - _RECORD.size, int(time.time()), _ACTIONS.index(action) + 1)

    def beat(self):
        self.pulse = time.monotonic()
        return True

    def read(self):
        try:
            with self.path.open("rb") as source:
                return source.read(LIMIT).decode("ascii", "replace")
        except OSError:
            return ""

    def clear(self):
        with self.lock:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                return False
            self.last_write = None
            self.recent.clear()
            return True

    def _save(self, reason, locations, when=None):
        with self.lock:
            now = time.monotonic()
            # A failing redraw callback may fire dozens of times per second.
            if self.last_write and self.last_write[0] == reason and now - self.last_write[1] < 60:
                return
            self.last_write = reason, now
            stamp = datetime.fromtimestamp(when or time.time(), timezone.utc)
            lines = [f"Lessonboard {self.version} / {sys.platform} / Python {sys.version.split()[0]}",
                     stamp.strftime("%Y-%m-%d %H:%M:%S UTC"), reason]
            lines.extend(f"-{max(0, int(now-t))}s  {action}" for t, action in self.recent.copy())
            lines.extend(loc for loc in locations if loc)
            try:
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with open(self.path, "wb", opener=lambda p, f: os.open(p, f, 0o600)) as out:
                    out.write(("\n".join(lines) + "\n").encode("ascii", "replace")[:LIMIT])
            except OSError:
                pass  # Diagnostics must never block startup or error handling.

    def exception(self, kind, tb):
        if not issubclass(kind, Exception):
            return
        locations = [_location(frame.f_code.co_filename, line) for frame, line in traceback.walk_tb(tb)]
        self._save("Unhandled " + kind.__name__, locations[-32:])

    def _watch(self):
        # GTK is main-thread only. Inspect Python frames without calling GTK.
        while not self.stop.wait(2):
            pulse = self.pulse
            if time.monotonic() - pulse < STALL_SECONDS:
                continue
            frame = sys._current_frames().get(threading.main_thread().ident)
            locations = []
            while frame and len(locations) < 32:
                locations.append(_location(frame.f_code.co_filename, frame.f_lineno))
                frame = frame.f_back
            if pulse == self.pulse:
                self._save("UI unresponsive for 20 seconds", reversed(locations))
                while pulse == self.pulse and not self.stop.wait(2):
                    pass

    def _recover(self, pending):
        info = os.fstat(pending.fileno())
        if not info.st_size or time.time() - info.st_mtime > RETENTION:
            return
        pending.seek(0)
        data = pending.read(65536)
        history = []
        if data.startswith(_MAGIC):
            if len(data) <= _SIZE:
                return  # A forced exit without a fault trace is not a crash report.
            records = list(_RECORD.iter_unpack(data[len(_MAGIC):_SIZE]))
            data = data[_SIZE:]
            for stamp, code in records:
                if 1 <= code <= len(_ACTIONS) and abs(info.st_mtime - stamp) <= RETENTION:
                    history.append((stamp, _ACTIONS[code - 1]))
        raw = data.decode("ascii", "replace")
        frames = re.findall(r'File "([^"\n]+)", line (\d+)', raw)
        lines = [f"-{max(0, int(info.st_mtime - t))}s  {action}" for t, action in history]
        lines.extend(_location(*f) for f in frames[:32])
        self._save(_fault_reason(raw), lines, info.st_mtime)

    def _native_faults(self):
        # Use the existing fault descriptor for a tiny fixed-size memory map.
        # No extra files, synchronous flushes, timers or per-frame writes.
        if faulthandler.is_enabled():
            return
        try:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            raw = self.path.parent.parent / ".native-fault"
            self.native = open(raw, "a+b", buffering=0, opener=lambda p, f: os.open(p, f, 0o600))
            _lock_context(self.native)
            self._recover(self.native)
            self.native.truncate(0)
            self.native.write(_MAGIC.ljust(_SIZE, b"\0"))
            self.context = mmap.mmap(self.native.fileno(), _SIZE, access=mmap.ACCESS_WRITE)
            self.native.seek(0, os.SEEK_END)
            faulthandler.enable(self.native, all_threads=False,
                                **({"c_stack": False} if sys.version_info >= (3, 14) else {}))
        except (OSError, ValueError, RuntimeError):
            if self.context is not None:
                self.context.close()
                self.context = None
            if self.native:
                self.native.close()
                self.native = None

    def __enter__(self):
        try:
            if time.time() - self.path.stat().st_mtime > RETENTION:
                self.clear()
        except OSError:
            pass
        self._native_faults()
        self.original = sys.excepthook
        self.thread_original = threading.excepthook

        def caught(kind, error, tb):
            try:
                self.exception(kind, tb)
            finally:
                self.original(kind, error, tb)

        def thread_caught(args):
            try:
                self.exception(args.exc_type, args.exc_traceback)
            finally:
                self.thread_original(args)

        sys.excepthook = caught
        threading.excepthook = thread_caught
        self.beat()
        self.worker = threading.Thread(target=self._watch, name="ui-watch", daemon=True)
        try:
            self.worker.start()
        except RuntimeError:
            pass  # The app can still open without a watchdog.
        return self

    def __exit__(self, kind, error, tb):
        self.stop.set()
        sys.excepthook = self.original
        threading.excepthook = self.thread_original
        if self.native:
            faulthandler.disable()
            self.context.close()
            self.context = None
            try:
                if os.fstat(self.native.fileno()).st_size == _SIZE:
                    self.native.truncate(0)
            except OSError:
                pass
            self.native.close()
        if kind:
            self.exception(kind, tb)
