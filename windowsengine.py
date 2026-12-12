"""WebView2 adapter for the portable Windows build. Loaded on first use."""
import ctypes as c
from io import BytesIO
import os
from pathlib import Path
import weakref
from urllib.parse import urlsplit

import cairo
from gi.repository import Gdk, GLib, Gtk


Notify = c.CFUNCTYPE(c.c_int, c.c_wchar_p, c.c_wchar_p, c.c_void_p, c.c_size_t)


def create_engine(window):
    try:
        return WindowsEngine()
    except (OSError, AttributeError) as error:
        raise RuntimeError("This tool needs the Windows WebView2 runtime and Lessonboard's runtime folder.") from error


class WindowsEngine:
    def __init__(self):
        self.gdk = c.CDLL(str(Path(__file__).parent.parent / 'bin/libgdk-3-0.dll'))
        self.gdk.gdk_win32_window_get_handle.argtypes = [c.c_void_p]
        self.gdk.gdk_win32_window_get_handle.restype = c.c_void_p
        self.lib = lib = c.CDLL(str(Path(__file__).with_name('lessonweb.dll')))
        ptr, text, num = c.c_void_p, c.c_wchar_p, c.c_int
        lib.lb_create.argtypes = [ptr, text, num, Notify]
        lib.lb_create.restype = ptr
        lib.lb_action.argtypes = [ptr, text, text]
        lib.lb_mouse.argtypes = [ptr, num, num, num, num, num]
        lib.lb_bounds.argtypes = [ptr, num, num, c.c_double, num]
        lib.lb_snapshot.argtypes = lib.lb_release.argtypes = [ptr]
        for function in (lib.lb_mouse, lib.lb_bounds, lib.lb_snapshot, lib.lb_release):
            function.restype = None
        if lib.lb_runtime() < 0:
            raise RuntimeError("This tool needs Microsoft Edge WebView2 Runtime.")
        # Only the UI thread creates and calls controllers.
        if c.windll.ole32.CoInitializeEx(None, 2) < 0:
            raise RuntimeError("WebView2 needs the Windows UI thread.")
        self.folder = str(Path(os.environ['LOCALAPPDATA']) / 'Lessonboard' / 'WebView2')
        self.filters = self
        try:
            hosts = Path(__file__).with_name('filters') / 'hosts.txt'
            self.hosts = frozenset(hosts.read_text('ascii').splitlines())
        except OSError:
            self.hosts = frozenset()
        self.available = bool(self.hosts)
        self.ready = True

    def blocks(self, uri):
        try:
            host = (urlsplit(uri).hostname or '').rstrip('.')
        except ValueError:
            return False
        while host:
            if host in self.hosts:
                return True
            host = host.partition('.')[2]
        return False

    def prepare(self, callback):
        callback()

    def new_view(self, tab, related=None):
        return WindowsView(self, tab)


class WindowsView:
    def __init__(self, engine, tab):
        self.engine, self.lib = engine, engine.lib
        self._tab = weakref.ref(tab)
        self.widget = area = Gtk.DrawingArea()
        self.handle = self.pending_url = self.frame = None
        self.initialized = self.closed = self.muted = False
        self.filtering = False
        self.zoom, self.fraction = 1., 0.
        self.frames = []
        self.tick = 0
        self.callback = Notify(self._notify)
        area.set_can_focus(True)
        area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK |
                        Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        area.connect('realize', self._create)
        area.connect('destroy', self._destroy)
        area.connect('map', self._layout)
        area.connect('unmap', self._layout)
        area.connect('size-allocate', self._layout)
        area.connect('event', self._input)

    def _current(self):
        tab = self._tab()
        if not self.closed and tab and not tab.disposed and tab.web is self:
            return tab

    def _create(self, area):
        if self.handle or self.closed:
            return
        win = area.get_window()
        win.ensure_native()
        hwnd = self.engine.gdk.gdk_win32_window_get_handle(hash(win))
        if not hwnd:
            GLib.idle_add(self._dispatch, 'error', 'missing drawing window')
            return
        self.handle = self.lib.lb_create(hwnd, self.engine.folder, self._tab().browser, self.callback)

    def _destroy(self, *_):
        self.closed = True
        if self.tick:
            GLib.source_remove(self.tick)
            self.tick = 0
        if self.handle:
            self.lib.lb_release(self.handle)
            self.handle = None
        self.frames.clear()
        self.frame = None

    def _notify(self, kind, text, data, size):
        # Navigation decisions must be synchronous. Dispatch GTK changes
        # after WebView2 returns so callbacks cannot reenter the controller.
        tab = self._current()
        if not tab:
            return 0
        if kind == 'block':
            return int(bool(text and self.engine.blocks(text)))
        if kind == 'allow':
            return int(bool(text and tab.allows_navigation(text)))
        if kind == 'frame':
            GLib.idle_add(self._receive, c.string_at(data, size) if data else None)
        else:
            GLib.idle_add(self._dispatch, kind, text)
        return 0

    def _dispatch(self, kind, text):
        tab = self._current()
        if not tab:
            return
        if kind == 'ready':
            self.initialized = True
            self._layout()
            self.mute(self.muted)
            self.set_filtering(self.filtering)
            if self.pending_url:
                self.load(self.pending_url)
        elif kind == 'start':
            self.fraction = .15
            tab.load_started()
        elif kind == 'commit':
            self.fraction = .65
            tab.load_committed(text)
        elif kind == 'uri' and tab.browser:
            tab.uri_changed(text)
        elif kind == 'finish':
            self.fraction = 1.
            tab.load_finished(text)
            if tab.editor.active is tab and self.widget.has_focus():
                self._act('focus')
        elif kind == 'open':
            tab.open_link(text)
        elif kind == 'error':
            tab.crashed = True
            tab.load_failed(tab.uri, f'WebView2 failed to start ({text}).')
        elif kind == 'failed':
            tab.load_failed(text, 'Unable to connect. Check the address and your connection.')
        elif kind == 'crash':
            tab.terminated()
            tab.crashed = True
        elif kind in ('playing', 'paused'):
            tab.media_changed(kind == 'playing')
        elif tab.editor.active is tab:
            if kind == 'escape':
                tab.editor.finish(select=True)
            elif kind == 'address':
                tab.editor.focus_address()
            elif kind == 'reload':
                self.reload()
        if tab.browser and kind in ('start', 'commit', 'finish'):
            tab.progress_changed()

    def _act(self, action, uri=None):
        if self.handle and self.initialized:
            return self.lib.lb_action(self.handle, action, uri)
        return 0

    def load(self, uri):
        self.pending_url = None if self.initialized else uri
        self._act('load', uri)

    def stop(self):
        self.pending_url = None
        self._act('stop')

    def reload(self):
        self._act('reload')

    def back(self):
        self._act('back')

    def forward(self):
        self._act('forward')

    def history(self):
        return bool(self._act('canBack')), bool(self._act('canForward'))

    def progress(self):
        return self.fraction

    def playing_audio(self):
        return bool(self._act('playing'))

    def set_filtering(self, enabled):
        self.filtering = enabled
        self._act('filter', 'yes' if enabled else None)

    def mute(self, muted):
        self.muted = muted
        self._act('mute', 'yes' if muted else None)

    def set_zoom(self, zoom):
        self.zoom = zoom
        self._layout()

    def _layout(self, *_):
        if not self.initialized or not self.handle:
            return
        tab = self._current()
        if not tab:
            return
        area = self.widget
        scale = area.get_scale_factor()
        mode = 1 if area.get_mapped() else 0
        passive = tab in tab.editor.playback
        if mode and passive:
            mode = 2
        self.lib.lb_bounds(self.handle, max(1, area.get_allocated_width()*scale),
                           max(1, area.get_allocated_height()*scale), self.zoom, mode)
        if mode == 2 and not self.tick:
            self.tick = GLib.timeout_add(33, self._refresh)
        elif mode != 2:
            if self.tick:
                GLib.source_remove(self.tick)
                self.tick = 0
            self.frame = None

    def set_interactive(self, enabled):
        self._layout()

    def _refresh(self):
        if not self.frames:
            self.snapshot(self._update)
        return True

    def _update(self, frame):
        tab = self._current()
        if self.tick and frame is not None and tab and tab in tab.editor.playback:
            self.frame = frame
            # The transparent GTK overlay, not its native child, owns the
            # final pixels on Windows. Invalidate exactly its visible region.
            rect = tab.editor.positions.get(tab.host)
            if rect and tab.editor.media_layer:
                tab.editor.board.queue_draw_area(*rect)

    def paint_frame(self, cr, rect):
        tab = self._current()
        if not tab or self.frame is None or (tab.magnifier and tab.magnifier.get_visible()):
            return
        width, height, _, (dx, dy), _ = tab.viewport
        cr.save()
        cr.translate(rect[0]+dx, rect[1]+dy)
        cr.scale(width/self.frame.get_width(), height/self.frame.get_height())
        cr.set_source_surface(self.frame)
        cr.paint()
        cr.restore()

    def _input(self, area, event):
        tab = self._current()
        if not self.initialized or not tab or tab.editor.active is not tab:
            return False
        kind = event.type
        msg, data = 0, 0
        if kind == Gdk.EventType.MOTION_NOTIFY:
            msg = 0x200
        elif kind == Gdk.EventType.LEAVE_NOTIFY:
            msg = 0x2A3
        elif kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            msg = {1: 0x201, 2: 0x207, 3: 0x204}.get(event.get_button()[1], 0)
            if not msg:
                return False
            if kind == Gdk.EventType.BUTTON_RELEASE:
                msg += 1
            else:
                tab._track_input(area, event)
                area.grab_focus()
                self._act('focus')
        elif kind == Gdk.EventType.SCROLL:
            tab._track_input(area, event)
            msg = 0x20A
            if event.direction == Gdk.ScrollDirection.SMOOTH:
                _, dx, dy = event.get_scroll_deltas()
                if abs(dx) > abs(dy):
                    msg, data = 0x20E, round(dx * 120)
                else:
                    data = -round(dy * 120)
            elif event.direction in (Gdk.ScrollDirection.LEFT, Gdk.ScrollDirection.RIGHT):
                msg, data = 0x20E, 120 if event.direction == Gdk.ScrollDirection.RIGHT else -120
            else:
                data = 120 if event.direction == Gdk.ScrollDirection.UP else -120
        else:
            return False
        scale = area.get_scale_factor()
        flags = Gdk.ModifierType
        keys = sum(value for mask, value in ((flags.BUTTON1_MASK, 1), (flags.BUTTON3_MASK, 2),
                   (flags.SHIFT_MASK, 4), (flags.CONTROL_MASK, 8), (flags.BUTTON2_MASK, 16))
                   if event.state & mask)
        self.lib.lb_mouse(self.handle, msg, keys, data, round(event.x*scale), round(event.y*scale))
        return True

    def snapshot(self, callback):
        if not self.initialized or not self.handle:
            callback(None)
            return
        self.frames.append(callback)
        if len(self.frames) == 1:
            self.lib.lb_snapshot(self.handle)

    def _receive(self, png):
        callbacks, self.frames = self.frames, []
        if self._current():
            try:
                frame = cairo.ImageSurface.create_from_png(BytesIO(png)) if png else None
            except (cairo.Error, ValueError, OSError):
                frame = None
            for callback in callbacks:
                callback(frame)
