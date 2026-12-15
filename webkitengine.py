"""WebKitGTK adapter. Only creating an engine imports the native web runtime."""
import weakref

import cairo
import gi
from gi.repository import Gdk, Gio, GLib, Gtk

_MODIFIERS = {"Ctrl": Gdk.ModifierType.CONTROL_MASK, "Alt": Gdk.ModifierType.MOD1_MASK,
              "Shift": Gdk.ModifierType.SHIFT_MASK}
_KEYVALS = {
    "Enter": Gdk.KEY_Return, "Backspace": Gdk.KEY_BackSpace, "Tab": Gdk.KEY_Tab,
    "Escape": Gdk.KEY_Escape, "Delete": Gdk.KEY_Delete, "Insert": Gdk.KEY_Insert,
    "Home": Gdk.KEY_Home, "End": Gdk.KEY_End, "PageUp": Gdk.KEY_Page_Up,
    "PageDown": Gdk.KEY_Page_Down, "Left": Gdk.KEY_Left, "Right": Gdk.KEY_Right,
    "Up": Gdk.KEY_Up, "Down": Gdk.KEY_Down,
    **{f"F{i}": Gdk.KEY_F1+i-1 for i in range(1, 13)},
}


def create_engine(window):
    try:
        gi.require_version("WebKit2", "4.1")
        from gi.repository import WebKit2
    except (ImportError, ValueError) as exc:
        raise RuntimeError("This tool needs WebKitGTK 4.1. See README.md for installation.") from exc
    return WebKitEngine(window, WebKit2)


class WebKitEngine:
    """One per Lessonboard window. Never share Desmos sessions with websites."""
    def __init__(self, window, api):
        self.window, self.api = window, api
        self.calculators = self.browser = self.filters = None
        window.connect("destroy", self._close)

    def _close(self, *_):
        # WebKit contexts must be released on the GTK thread. Otherwise the
        # window cycle can be collected by the next document's worker.
        self.calculators = self.browser = self.filters = None

    def new_view(self, tab, related=None):
        api = self.api
        if tab.browser:
            if self.browser is None:
                from browserfilters import BrowserFilters
                from browsermedia import configure_media
                self.filters = BrowserFilters(self.window, api)
                media = configure_media()
                self.browser = api.WebContext.new_ephemeral()
                if media and self.browser.get_sandbox_enabled():
                    self.browser.add_path_to_sandbox(str(media), True)
                self.browser.connect("download-started", lambda _, download: download.cancel())
            widget = api.WebView.new_with_context(self.browser)
        elif related is not None:
            widget = api.WebView.new_with_related_view(related.widget)
        else:
            if self.calculators is None:
                self.calculators = api.WebContext.new_ephemeral()
            widget = api.WebView.new_with_context(self.calculators)
        return WebKitView(self, widget, tab)


class WebKitView:
    """Translate native events into tab actions. The widget is for GTK layout only."""
    def __init__(self, engine, view, tab):
        self.engine, self.widget = engine, view
        self._tab = weakref.ref(tab)
        self._keyboard_pending = set()
        self._media_handler = None
        view.connect("destroy", self._destroy)
        view.connect("decide-policy", self._navigation)
        view.connect("context-menu", lambda *_: True)
        view.connect("permission-request", lambda _, request: request.deny() or True)
        view.connect("load-changed", self._loaded)
        view.connect("load-failed", self._load_failed)
        if tab.browser:
            self._watch_media(view)
            view.connect("notify::uri", self._uri_changed)
            view.connect("notify::estimated-load-progress", self._progress)
            view.connect("run-file-chooser", lambda _, request: request.cancel() or True)
            view.connect("authenticate", lambda _, request: request.cancel() or True)
            view.connect("script-dialog", lambda *_: True)
            view.connect("enter-fullscreen", lambda *_: True)
        view.connect("web-process-terminated", self._terminated)

    def _current(self):
        # Late events from a renderer replaced on Retry must be harmless.
        tab = self._tab()
        if self.widget is not None and tab and not tab.disposed and tab.web is self:
            return tab

    def _destroy(self, view):
        # A delayed callback can retain this adapter after the host is gone.
        # Drop its native view now, while destroy runs on the GTK thread.
        self.widget = None
        self._cancel_keyboard()
        if self._media_handler is not None:
            manager = view.get_user_content_manager()
            manager.disconnect(self._media_handler)
            manager.unregister_script_message_handler_in_world("playback", "lessonboard-playback")
            self._media_handler = None

    def _cancel_keyboard(self, *_):
        for request in tuple(self._keyboard_pending):
            request.cancel()

    def web_keyboard(self, script, callback=None):
        # Isolated world, main frame only. A navigated or closed page cannot
        # complete a previous page's focus check.
        request = Gio.Cancellable()
        self._keyboard_pending.add(request)
        evaluate = getattr(self.widget, "evaluate_javascript", None)
        timeout = 0

        def expire():
            nonlocal timeout
            timeout = 0
            request.cancel()
            return False

        def received(view, result=None, *_):
            self._keyboard_pending.discard(request)
            if timeout:
                GLib.source_remove(timeout)
            accepted = False
            if result is not None:
                try:
                    value = view.evaluate_javascript_finish(result)
                    accepted = bool(value and value.is_boolean() and value.to_boolean())
                except (GLib.Error, ValueError, TypeError):
                    pass
            if callback is not None:
                callback(bool(accepted and not request.is_cancelled() and self._current()))
            return False

        if evaluate and self._current():
            timeout = GLib.timeout_add(2000, expire)
            try:
                evaluate(script, -1, "lessonboard-keyboard", None, request, received, None)
                return
            except (GLib.Error, ValueError, TypeError):
                pass
        GLib.idle_add(received, self.widget)

    def keyboard_focus(self, enabled):
        # WebKitGTK shares GTK focus with the keyboard buttons.
        pass

    def web_key(self, key, modifiers=()):
        tab = self._current()
        view = self.widget
        if not tab or tab.editor.active is not tab or not tab.ready or not view.get_mapped():
            return False
        state = Gdk.ModifierType(0)
        for modifier in modifiers:
            if modifier not in _MODIFIERS:
                return False
            state |= _MODIFIERS[modifier]
        value = _KEYVALS.get(key)
        if key == "Tab" and state & Gdk.ModifierType.SHIFT_MASK:
            value = Gdk.KEY_ISO_Left_Tab
        if value is None:
            if len(key) != 1 or not key.isprintable():
                return False
            value = Gdk.unicode_to_keyval(ord(key))
        # Send directly to this WebView, never to the desktop or global event queue.
        display = view.get_display()
        keyboard = display.get_default_seat().get_keyboard()
        found, entries = Gdk.Keymap.get_for_display(display).get_entries_for_keyval(value)
        for phase in (Gdk.EventType.KEY_PRESS, Gdk.EventType.KEY_RELEASE):
            event = Gdk.Event.new(phase)
            event.window = view.get_window()
            event.keyval = value
            event.state = state
            event.set_device(keyboard)
            event.send_event = True
            event.time = Gtk.get_current_event_time()
            if found:
                event.hardware_keycode = entries[0].keycode
                event.group = entries[0].group
                if entries[0].level & 1:
                    event.state |= Gdk.ModifierType.SHIFT_MASK
            view.event(event)
        return True

    def _terminated(self, *_):
        self._cancel_keyboard()
        if tab := self._current():
            tab.terminated()

    def _progress(self, *_):
        if tab := self._current():
            tab.progress_changed()

    def _uri_changed(self, view, _):
        if tab := self._current():
            tab.uri_changed(view.get_uri())

    def _loaded(self, view, event):
        tab = self._current()
        if not tab:
            return
        events = self.engine.api.LoadEvent
        if event == events.STARTED:
            self._cancel_keyboard()
            tab.load_started()
        elif event == events.COMMITTED:
            tab.load_committed(view.get_uri())
        elif event == events.FINISHED:
            tab.load_finished(view.get_uri())

    def _load_failed(self, view, event, uri, error):
        tab = self._current()
        api = self.engine.api
        if tab and not (tab.browser and error.matches(api.network_error_quark(), api.NetworkError.CANCELLED)):
            tab.load_failed(uri, error.message)
        return True

    def _navigation(self, view, decision, kind):
        tab = self._current()
        policy = self.engine.api.PolicyDecisionType
        if not tab:
            decision.ignore()
            return True
        if kind == policy.NEW_WINDOW_ACTION:
            action = decision.get_navigation_action()
            uri = action.get_request().get_uri()
            gesture = action.is_user_gesture()
            decision.ignore()
            if gesture:
                tab.open_link(uri)
            return True
        if kind == policy.NAVIGATION_ACTION:
            uri = decision.get_navigation_action().get_request().get_uri()
            if not tab.allows_navigation(uri):
                decision.ignore()
                return True
        if kind == policy.RESPONSE and decision.is_main_frame_main_resource():
            response = decision.get_response()
            status = response.get_status_code()
            if tab.browser and decision.is_mime_type_supported():
                return False
            if tab.browser or status >= 400:
                uri = response.get_uri()
                decision.ignore()
                tab.load_failed(uri, f"Request failed (HTTP {status})." if status >= 400 else None)
                return True
        return False

    def _watch_media(self, view):
        # WebKit's audio flag misses muted video. Listen in a private script
        # world so a page cannot send messages to the application directly.
        api = self.engine.api
        manager = view.get_user_content_manager()
        world = "lessonboard-playback"
        manager.register_script_message_handler_in_world("playback", world)
        self._media_handler = manager.connect("script-message-received::playback", self._media_changed)
        manager.add_script(api.UserScript.new_for_world("""
            (() => {
                let playing = false;
                const update = () => {
                    const current = [...document.querySelectorAll('video,audio')]
                        .some(media => !media.paused && !media.ended);
                    if (playing !== current) {
                        playing = current;
                        window.webkit.messageHandlers.playback.postMessage(playing);
                    }
                };
                for (const event of ['playing', 'pause', 'ended', 'emptied'])
                    document.addEventListener(event, update, true);
            })();
        """, api.UserContentInjectedFrames.TOP_FRAME, api.UserScriptInjectionTime.START,
            world, None, None))

    def _media_changed(self, manager, message):
        if tab := self._current():
            tab.media_changed(message.get_js_value().to_boolean())

    def set_filtering(self, enabled):
        manager = self.widget.get_user_content_manager()
        filters = self.engine.filters
        if enabled:
            for rule in filters.rules:
                manager.add_filter(rule)
            manager.add_script(filters.player_script)
        else:
            manager.remove_script(filters.player_script)
            manager.remove_all_filters()

    def snapshot(self, callback):
        """Return a Cairo image in device pixels, or None on failure, asynchronously."""
        def received(view, result, *_):
            try:
                image = view.get_snapshot_finish(result)
                if image is not None:
                    image.set_device_scale(1, 1)
            except (GLib.Error, cairo.Error, ValueError):
                image = None
            callback(image)
        api = self.engine.api
        self.widget.get_snapshot(api.SnapshotRegion.VISIBLE, api.SnapshotOptions.NONE, None, received, None)

    def load(self, uri):
        self.widget.load_uri(uri)

    def stop(self):
        self.widget.stop_loading()

    def reload(self):
        self.widget.reload()

    def back(self):
        self.widget.go_back()

    def forward(self):
        self.widget.go_forward()

    def history(self):
        return self.widget.can_go_back(), self.widget.can_go_forward()

    def progress(self):
        return self.widget.get_estimated_load_progress()

    def set_zoom(self, level):
        self.widget.set_zoom_level(level)

    def mute(self, muted):
        self.widget.set_is_muted(muted)

    def playing_audio(self):
        return self.widget.is_playing_audio()
