"""Minimal one-page navigation for Lessonboard's web blocks."""
import os
from pathlib import Path
import sys
from urllib.parse import quote_plus, urlsplit

from gi.repository import Gio, GLib, Gtk

HOME = "https://start.duckduckgo.com/"


def is_web_url(url):
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


def open_in_browser(window, url):
    if not is_web_url(url):
        return
    if sys.platform == "win32":
        # Let the Windows shell use the user's HTTP(S) association.
        try:
            os.startfile(url)
        except (OSError, ValueError):
            window.message("Couldn’t open the link. Check your default browser in Windows Settings.")
        return

    def launched(source, result):
        try:
            Gio.AppInfo.launch_default_for_uri_finish(result)
        except GLib.Error:
            if not window.closed:
                window.message("Couldn’t open your default browser.")

    Gio.AppInfo.launch_default_for_uri_async(url, None, None, launched)


def destination(text):
    text = text.strip()
    if not text:
        return HOME
    if is_web_url(text):
        return text
    if "://" in text or ":" in text.split("/")[0]:
        return None
    if "." in text.split("/")[0] and not any(c.isspace() for c in text):
        url = "https://" + text
        return url if is_web_url(url) else None
    return HOME + "?q=" + quote_plus(text)


def local_icon(name):
    path = Path(__file__).with_name("icons") / f"lessonboard-{name}-symbolic.svg"
    return Gtk.Image.new_from_gicon(Gio.FileIcon.new(Gio.File.new_for_path(str(path))), Gtk.IconSize.BUTTON)


class WebBar(Gtk.Box):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.navigation = Gtk.Box()
        self.add(self.navigation)
        for icon, label, action in (
                ("go-previous", "Back", lambda: editor.active.web.back()),
                ("go-next", "Forward", lambda: editor.active.web.forward()),
                ("go-home", "Home", lambda: editor.active.load(HOME)),
                ("view-refresh", "Refresh (Ctrl+R)", self.reload)):
            button = Gtk.Button.new_from_icon_name(icon+"-symbolic", Gtk.IconSize.BUTTON)
            button.set_tooltip_text(label)
            button.get_accessible().set_name(label)
            button.connect("clicked", lambda _, run=action: run())
            self.navigation.add(button)
        self.back, self.forward = self.navigation.get_children()[:2]
        self.address = Gtk.Entry()
        self.address.set_width_chars(8)
        self.address.set_placeholder_text("Search or enter address")
        self.address.set_tooltip_text("Search or enter address (Ctrl+L)")
        self.address.get_accessible().set_name("Search or enter address")
        self.address.connect("activate", self.visit)
        self.pack_start(self.address, True, True, 2)

        self.shield = Gtk.ToggleButton()
        self.shield.set_image(local_icon("shield"))
        self.shield.set_active(editor.window.prefs.block_ads)
        self.shield.set_tooltip_text("Block ads and trackers")
        self.shield.get_accessible().set_name("Block ads and trackers")
        self.shield.connect("toggled", self.toggle_filters)
        self.extras = Gtk.Box()
        self.add(self.extras)
        self.extras.add(self.shield)

        self.external = Gtk.Button()
        self.external.set_image(local_icon("external"))
        self.external.set_tooltip_text("Open in default browser")
        self.external.get_accessible().set_name("Open in default browser")
        self.external.connect("clicked", self.open_external)
        self.extras.add(self.external)

    def toggle_filters(self, button):
        editor = self.editor
        tab = editor.active
        if not tab or not tab.browser:
            return
        enabled = button.get_active()
        editor.window.remember_option("block_ads", enabled)

        def update():
            if editor.window.closed or enabled != editor.window.prefs.block_ads:
                return
            for other in list(editor.tabs.values()):
                other.apply_filters()
            if editor.active is tab:
                self.sync(tab)
                if tab.waiting or tab.failed:
                    tab.load()
                else:
                    tab.web.reload()

        if enabled:
            editor.engine.filters.prepare(update)
        else:
            update()

    def open_external(self, *_):
        tab = self.editor.active
        if not tab or not tab.browser:
            return

        open_in_browser(self.editor.window, tab.uri)

    def visit(self, entry):
        url = destination(entry.get_text())
        if url:
            self.editor.active.load(url)
        else:
            self.editor.window.message("Enter a web address starting with https:// or http://.")

    def reload(self):
        tab = self.editor.active
        if tab.failed:
            tab.load()
        else:
            tab.web.reload()

    def progress(self, tab):
        value = tab.web.progress()
        self.address.set_progress_fraction(value if not tab.failed and 0 < value < 1 else 0)

    def sync(self, tab):
        if self.editor.active is tab:
            filters = self.editor.engine.filters
            unavailable = filters.ready and not filters.available
            self.shield.set_sensitive(not unavailable)
            self.shield.set_tooltip_text("Ad blocking unavailable" if unavailable else
                                         "Disable ad blocking" if self.shield.get_active()
                                         else "Enable ad blocking")
            self.progress(tab)
            back, forward = tab.web.history()
            self.back.set_sensitive(back)
            self.forward.set_sensitive(forward)
            if not self.address.has_focus():
                self.address.set_text(tab.uri)
                self.address.set_position(0)
