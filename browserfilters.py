"""On-demand WebKit content blocking for regular browser blocks only."""
import gzip
import os
from pathlib import Path
import platform
import shutil
import sys
import tempfile

from gi.repository import GLib

DATA = Path(__file__).with_name("filters")
LISTS = ("easylist", "ublock-filters", "ublock-privacy")


# Network filters cannot see ad slots bundled into a watch page's initial
# player data. Only inspect that first assignment, without intercepting
# fetch, changing media controls, or repeatedly scanning the page.
INITIAL_PLAYER = """
(() => {
    const key = "ytInitialPlayerResponse";
    if (Object.hasOwn(window, key)) return;
    Object.defineProperty(window, key, {
        configurable: true,
        set(value) {
            Object.defineProperty(window, key, {
                configurable: true, enumerable: true, writable: true, value
            });
            if (value && typeof value === "object") {
                delete value.adPlacements;
                delete value.playerAds;
                delete value.adSlots;
            }
        }
    });
})();
"""


def initial_player_script(api):
    return api.UserScript.new(
        INITIAL_PLAYER, api.UserContentInjectedFrames.TOP_FRAME,
        api.UserScriptInjectionTime.START,
        ["https://www.youtube.com/watch*", "https://m.youtube.com/watch*",
         "https://youtube.com/watch*"], None)


def prepare_cache(directory):
    # An AppImage ships matching WebKit and compiled rules on a read-only
    # filesystem. Use those directly, without a 48 MiB per-user duplicate.
    compiled = DATA / "compiled"
    if all((compiled / ("ContentRuleList-" + name)).is_file() for name in LISTS):
        return compiled
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform != "linux" or platform.machine() != "x86_64":
        return
    for name in LISTS:
        target = directory / ("ContentRuleList-" + name)
        if target.exists():
            continue
        # Publish only complete files, including when two windows open at once.
        try:
            with tempfile.TemporaryDirectory(dir=directory) as tmp:
                path = Path(tmp) / target.name
                with gzip.open(DATA / "prebuilt" / (target.name + ".gz")) as src, path.open("wb") as out:
                    shutil.copyfileobj(src, out)
                os.replace(path, target)
        except (EOFError, OSError):
            # WebKit can compile the bundled source on a cache miss.
            continue


def read_rules(name):
    with gzip.open(DATA / (name + ".json.gz")) as src:
        return GLib.Bytes.new(src.read())


class BrowserFilters:
    """Share filter objects across tabs and gate the first navigation on readiness."""
    def __init__(self, window, api):
        self.window, self.api = window, api
        self.directory = Path(GLib.get_user_cache_dir()) / "lessonboard" / "filters-20261212"
        self.player_script = initial_player_script(api)
        self.rules = []
        self.waiting = []
        self.ready = False

    @property
    def available(self):
        return bool(self.rules)

    def prepare(self, callback):
        if self.ready:
            callback()
            return
        self.waiting.append(callback)
        if len(self.waiting) == 1:
            self.window.on_result(self.window.executor.submit(prepare_cache, self.directory), self._start)

    def _start(self, future):
        if future.exception() or not hasattr(self.api, "UserContentFilterStore"):
            self._finish()
            return
        self.store = self.api.UserContentFilterStore.new(str(future.result() or self.directory))
        self.names = iter(LISTS)
        self._next()

    def _next(self):
        if self.window.closed:
            return
        self.name = next(self.names, None)
        if self.name is None:
            self._finish()
        else:
            self.store.load(self.name, None, self._loaded, None)

    def _loaded(self, store, result, *_):
        try:
            self.rules.append(store.load_finish(result))
        except GLib.Error:
            # WebKit validates its cache format. Recompile locally for other versions.
            if not self.window.closed:
                self.window.on_result(self.window.executor.submit(read_rules, self.name), self._compile)
            return
        self._next()

    def _compile(self, future):
        if future.exception():
            self._next()
        else:
            # Any repairs must go into the user's writable cache.
            output = self.api.UserContentFilterStore.new(str(self.directory))
            output.save(self.name, future.result(), None, self._saved, None)

    def _saved(self, store, result, *_):
        try:
            self.rules.append(store.save_finish(result))
        except GLib.Error:
            pass
        self._next()

    def _finish(self):
        self.ready = True
        if len(self.rules) < len(LISTS):
            self.window.message("Some browser filters couldn’t load." if self.rules
                                else "Browser ad blocking is unavailable.")
        pending, self.waiting = self.waiting, []
        for callback in pending:
            callback()
