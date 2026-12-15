"""WebView2 adapter for the portable Windows build. Loaded on first use."""
import ctypes as c
from io import BytesIO
import json
import os
from pathlib import Path
import weakref
from urllib.parse import urlsplit

import cairo
from gi.repository import Gdk, GLib, Gtk
from touchkeyboard import finger


Notify = c.CFUNCTYPE(c.c_int, c.c_wchar_p, c.c_wchar_p, c.c_void_p, c.c_size_t)

# The modifier bits and virtual keys are Chromium DevTools Input.dispatchKeyEvent
# values. They apply to one event in the target renderer only.
_MODIFIERS = {"Alt": 1, "Ctrl": 2, "Shift": 8}
_VIRTUAL_KEYS = {
    "Backspace": 8, "Tab": 9, "Enter": 13, "Escape": 27,
    "PageUp": 33, "PageDown": 34, "End": 35, "Home": 36,
    "Left": 37, "Up": 38, "Right": 39, "Down": 40, "Insert": 45, "Delete": 46,
    **{f"F{i}": 111+i for i in range(1, 13)},
}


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
        lib.lb_action.argtypes = lib.lb_keyboard.argtypes = [ptr, text, text]
        lib.lb_web_key.argtypes = [ptr, num, text]
        lib.lb_mouse.argtypes = [ptr, num, num, num, num, num]
        lib.lb_touch.argtypes = [ptr, c.c_uint, num, num, num, c.c_uint]
        lib.lb_touch.restype = c.c_long
        lib.lb_bounds.argtypes = [ptr, num, num, c.c_double, num]
        lib.lb_overlay.argtypes = [ptr, ptr, num, num, num, num, num]
        lib.lb_overlay.restype = c.c_long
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
        self._contacts = {}
        self._last_down = None
        self._tap = None
        self._keyboard_serial = 0
        self._keyboard_pending = {}
        self.tick = 0
        self.force_png = self.direct = self.broken_overlay = False
        self.uploads = self.captures = 0
        self.callback = Notify(self._notify)
        area.set_can_focus(True)
        area.add_events(Gdk.EventMask.TOUCH_MASK | Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK |
                        Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        area.connect('realize', self._create)
        area.connect('destroy', self._destroy)
        area.connect('map', self._layout)
        area.connect('unmap', self._cancel_contacts)
        area.connect('grab-notify', self._grab_changed)
        area.connect('grab-broken-event', self._cancel_contacts)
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
        self._cancel_contacts()
        self.closed = True
        self._cancel_keyboard()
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
        if kind in ('keyboard-yes', 'keyboard-no'):
            self._keyboard_result(text, tab is not None and kind == 'keyboard-yes')
            return
        if not tab:
            return
        if kind in ('start', 'failed', 'crash', 'error'):
            # A contact on the old document must never activate the next one.
            self._cancel_contacts()
            self._cancel_keyboard()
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
            if tab.editor.active is tab and not tab.editor.start and self.widget.has_focus():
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

    def _keyboard_result(self, token, result=False, expired=False):
        pending = self._keyboard_pending.pop(token, None)
        if pending:
            callback, timeout = pending
            if not expired:
                GLib.source_remove(timeout)
            callback(result)
        return False

    def _cancel_keyboard(self):
        for token in tuple(self._keyboard_pending):
            self._keyboard_result(token)

    def web_keyboard(self, script, callback=None):
        token = ""
        if callback is not None:
            self._keyboard_serial += 1
            token = str(self._keyboard_serial)
            timeout = GLib.timeout_add(2000, self._keyboard_result, token, False, True)
            self._keyboard_pending[token] = callback, timeout
        if (not self._current() or not self.initialized or not self.handle or
                not self.lib.lb_keyboard(self.handle, script, token)):
            if token:
                GLib.idle_add(self._keyboard_result, token)

    def keyboard_focus(self, enabled):
        if not self.closed:
            self._act("keyboardFocus", "on" if enabled else None)

    def web_key(self, key, modifiers=()):
        tab = self._current()
        if (not tab or tab.editor.active is not tab or not tab.ready or not self.handle
                or not self.initialized or not self.widget.get_mapped()):
            return False
        mask = 0
        for modifier in modifiers:
            if modifier not in _MODIFIERS:
                return False
            mask |= _MODIFIERS[modifier]
        shortcut = "Ctrl" in modifiers or "Alt" in modifiers
        if key in _VIRTUAL_KEYS:
            name = "Arrow" + key if key in ("Left", "Right", "Up", "Down") else key
            event = {"key": name, "code": name, "windowsVirtualKeyCode": _VIRTUAL_KEYS[key]}
        elif len(key) == 1 and key.isprintable():
            if tab.browser and not mask:
                return bool(self.lib.lb_web_key(self.handle, 1, json.dumps({"text": key})))
            # Desmos MathQuill listens for keypress on its hidden textarea.
            # Input.insertText alone leaves the expression unchanged.
            event = {"key": key}
            if mask and key.isascii() and key.isalnum():
                code = key.upper()
                event["code"] = ("Key" if key.isalpha() else "Digit") + code
                event["windowsVirtualKeyCode"] = ord(code)
            elif mask and key == " ":
                event.update(code="Space", windowsVirtualKeyCode=32)
        else:
            return False
        if mask:
            event["modifiers"] = mask
        down = dict(event, type="keyDown")
        if not shortcut and (key == "Enter" or len(key) == 1):
            down["text"] = "\r" if key == "Enter" else key
        if not self.lib.lb_web_key(self.handle, 0, json.dumps(down)):
            return False
        self.lib.lb_web_key(self.handle, 0, json.dumps(dict(event, type="keyUp")))
        return True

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
        previous = self.direct
        self.direct = bool(mode and passive and not self.force_png and not self.broken_overlay
                           and not (tab.magnifier and tab.magnifier.get_visible()))
        if mode and passive:
            mode = 3 if self.direct else 2
        elif mode and tab.editor.active is not tab:
            # CapturePreview needs a visible controller. Clip its native
            # composition visual before GTK moves or enlarges the host.
            mode = 4
        self.lib.lb_bounds(self.handle, max(1, area.get_allocated_width()*scale),
                           max(1, area.get_allocated_height()*scale), self.zoom, mode)
        if passive and previous != self.direct and tab in tab.editor.media_order:
            order, tab.editor.media_order = tab.editor.media_order, ()
            tab.editor._stack_media(order)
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

    def paint_overlay(self, rect, items, region):
        tab = self._current()
        if not self.direct or not tab:
            return False
        x, y, w, h = rect
        dx, dy = tab.viewport[3]
        scale = self.widget.get_scale_factor()
        # Cairo ARGB32 is premultiplied BGRA on little-endian Windows.
        img = cairo.ImageSurface(cairo.FORMAT_ARGB32, w*scale, h*scale)
        img.set_device_scale(scale, scale)
        ctx = cairo.Context(img)
        ctx.translate(-x, -y)
        Gdk.cairo_region(ctx, region)
        ctx.clip()
        tab.editor.board.paint_content(ctx, items)
        img.flush()
        data = img.get_data()
        buf = (c.c_ubyte * len(data)).from_buffer(data)
        hr = self.lib.lb_overlay(self.handle, buf, img.get_width(), img.get_height(),
                                 img.get_stride(), round(-dx*scale), round(-dy*scale))
        if hr < 0:
            print("Native overlay unavailable", hex(hr & 0xffffffff))
            self.broken_overlay = True
            self._layout()
            return False
        self.uploads += 1
        return True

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

    def _grab_changed(self, area, was_shadowed):
        # A modal GTK grab can redirect the release without hiding the view.
        if not was_shadowed:
            self._cancel_contacts()

    def _cancel_contacts(self, *_):
        self._tap = None
        self._last_down = None
        if not self._contacts:
            return
        contacts, self._contacts = self._contacts, {}
        for ident, x, y in contacts.values():
            self.lib.lb_touch(self.handle, ident, 3, x, y, 0)

    def _duplicate_down(self, event, key):
        # GTK can emit a touchscreen button press and a native touch begin
        # for the same down. Match only opposite forms with an exact stamp,
        # device and position. Never delay input or debounce nearby taps.
        stamp, device = event.get_time(), event.get_source_device()
        promoted = key is None
        signature = (stamp, device, event.x, event.y)
        if stamp and device and getattr(self, "_last_down", None) == (not promoted, signature):
            if not promoted and None in self._contacts:
                # The button press arrived first. Keep its WebView2 pointer ID
                # and let the native sequence handle movement and release.
                self._contacts[key] = self._contacts.pop(None)
            self._last_down = None
            return True
        self._last_down = promoted, signature
        return False

    def _focus_tapped_field(self, area, x, y):
        # WebView2 can accept a tap just after navigation without sending it
        # to the document. Recover focus only on an exposed text input. Never
        # synthesize a second click or override focus chosen by the page.
        width, height = area.get_allocated_width(), area.get_allocated_height()
        if not (0 <= x < width and 0 <= y < height):
            return
        self.web_keyboard(f"""(() => {{
            if (!document.hasFocus() || document.activeElement !== document.body) return;
            const el = document.elementFromPoint(innerWidth * {x/width}, innerHeight * {y/height});
            if (!el || el.disabled || el.readOnly) return;
            if (el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' &&
                    ['text', 'search', 'tel', 'url', 'email', 'number'].includes(el.type)))
                el.focus({{preventScroll: true}});
        }})()""")

    def _touch(self, tab, area, event, key, phase):
        # Keep each GTK sequence on one WebView2 pointer. The first contact
        # stays primary until all fingers are up, including on a pinch.
        if phase == 0:
            if key in self._contacts:
                return True
            if not (0 <= event.x < area.get_allocated_width() and 0 <= event.y < area.get_allocated_height()):
                tab.editor._misdirected_press(event)
                return True
            if self._duplicate_down(event, key):
                return True
            tab._track_input(area, event)
            area.grab_focus()
            self._act('focus')
            ident = max((c[0] for c in self._contacts.values()), default=0) + 1
            # Moving focus into WebView2 can cancel GTK's outer tap gesture
            # in both Browser and Desmos. Confirm a single tap locally too.
            self._tap = None if self._contacts else (event.x, event.y)
        elif key in self._contacts:
            ident = self._contacts[key][0]
        else:
            return True
        if self._tap and max(abs(event.x-self._tap[0]), abs(event.y-self._tap[1])) > 10:
            self._tap = None
        scale = area.get_scale_factor()
        x, y = round(event.x * scale), round(event.y * scale)
        if phase < 2:
            self._contacts[key] = ident, x, y
        else:
            del self._contacts[key]
        hr = self.lib.lb_touch(self.handle, ident, phase, x, y, event.get_time())
        if hr < 0:
            self._cancel_contacts()
            print("WebView2 touch failed", hex(hr & 0xffffffff))
        elif phase >= 2:
            tap, self._tap = self._tap, None
            if phase == 2 and tap:
                if tab.browser and tab.ready:
                    self._focus_tapped_field(area, event.x, event.y)
                tab.editor.window.keyboard.web_tap(area, event.x, event.y)
        return True

    def _input(self, area, event):
        tab = self._current()
        if not self.initialized or not tab or tab.editor.active is not tab:
            return False
        kind = event.type
        if kind in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_UPDATE,
                    Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL):
            phase = (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_UPDATE,
                     Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL).index(kind)
            return self._touch(tab, area, event, event.sequence, phase)
        # Some GDK builds promote the primary finger to button events.
        if kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE, Gdk.EventType.MOTION_NOTIFY) and finger(event):
            if self._contacts and None not in self._contacts:
                return True
            phase = 1 if kind == Gdk.EventType.MOTION_NOTIFY else int(kind == Gdk.EventType.BUTTON_RELEASE) * 2
            return self._touch(tab, area, event, None, phase)
        msg, data, button_mask = 0, 0, 0
        if kind == Gdk.EventType.MOTION_NOTIFY:
            msg = 0x200
        elif kind == Gdk.EventType.LEAVE_NOTIFY:
            msg = 0x2A3
        elif kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            msg, button_mask = {1: (0x201, 1), 2: (0x207, 16), 3: (0x204, 2)}.get(
                event.get_button()[1], (0, 0))
            if not msg:
                return False
            if kind == Gdk.EventType.BUTTON_RELEASE:
                msg += 1
            else:
                if not (0 <= event.x < area.get_allocated_width() and 0 <= event.y < area.get_allocated_height()):
                    if tab.editor._misdirected_press(event):
                        return True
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
        # GDK reports the modifiers before the transition. WebView2 takes
        # Win32 MK_* flags after it, including for touch-promoted clicks.
        if button_mask:
            keys = keys & ~button_mask if kind == Gdk.EventType.BUTTON_RELEASE else keys | button_mask
        self.lib.lb_mouse(self.handle, msg, keys, data, round(event.x*scale), round(event.y*scale))
        return True

    def snapshot(self, callback):
        if not self.initialized or not self.handle:
            callback(None)
            return
        self.frames.append(callback)
        if len(self.frames) == 1:
            self.captures += 1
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
