"""Contextual language and appearance controls for the selected code block."""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

from codeitem import LANGUAGES
from movegrip import TOOL_SIZE, size_buttons


def _guides_option(language):
    return "code_plain_guides" if language == "plain" else "code_guides"


def code_defaults(prefs):
    return {
        "language": prefs.code_language,
        "size": prefs.code_size,
        "theme": prefs.code_theme,
        "wrap": prefs.code_wrap,
        "line_numbers": prefs.code_line_numbers,
        "indent_width": prefs.code_indent_width,
        "guides": getattr(prefs, _guides_option(prefs.code_language)),
    }


class CodeControls(Gtk.Box):
    def __init__(self, window):
        super().__init__(spacing=2)
        self.window = window
        self.item = None
        self.syncing = False

        self.language = Gtk.ComboBoxText()
        for value, title in LANGUAGES.items():
            self.language.append(value, title)
        self.language.set_tooltip_text("Code language")
        self.language.get_accessible().set_name("Code language")
        self.language.connect("changed", lambda combo: self.change("language", combo.get_active_id()))
        self.add(self.language)

        self.format_button = Gtk.MenuButton(label="Aa")
        size_buttons(TOOL_SIZE, self.format_button)
        self.format_button.get_accessible().set_name("Code formatting")
        self.format_button.set_tooltip_text("Code formatting")
        self.add(self.format_button)
        popup = Gtk.Popover.new(self.format_button)
        self.grid = grid = Gtk.Grid(column_spacing=12, row_spacing=6, margin=8)
        popup.add(grid)
        self.language_label = Gtk.Label(label="Language", xalign=0)
        self.language_label.set_no_show_all(True)
        grid.attach(self.language_label, 0, 0, 1, 1)

        self.theme = Gtk.ComboBoxText()
        for value, title in (("match", "Match app"), ("light", "Light"), ("dark", "Dark")):
            self.theme.append(value, title)
        self.theme.connect("changed", lambda combo: self.change("theme", combo.get_active_id()))

        self.size = Gtk.SpinButton.new_with_range(6, 240, 1)
        self.indent_width = Gtk.SpinButton.new_with_range(1, 8, 1)
        for row, (title, widget) in enumerate((("Appearance", self.theme), ("Font size", self.size),
                                               ("Indent width (spaces)", self.indent_width)), start=1):
            grid.attach(Gtk.Label(label=title, xalign=0), 0, row, 1, 1)
            widget.set_tooltip_text(title)
            widget.get_accessible().set_name(title)
            grid.attach(widget, 1, row, 1, 1)
        self.size.connect("value-changed", lambda spin: self.change("size", spin.get_value_as_int()))
        self.indent_width.connect("value-changed", lambda spin: self.change("indent_width", spin.get_value_as_int()))

        self.toggles = {}
        for row, (name, title) in enumerate((("line_numbers", "Line numbers"), ("guides", "Indent guides"),
                                              ("wrap", "Wrap lines")), start=4):
            toggle = Gtk.CheckButton(label=title, tooltip_text=title)
            toggle.connect("toggled", lambda check, field=name: self.change(field, check.get_active()))
            grid.attach(toggle, 0, row, 2, 1)
            self.toggles[name] = toggle
        grid.show_all()
        self.format_button.set_popover(popup)
        self.show_all()
        self.set_no_show_all(True)
        self.hide()

    def adapt(self, available, side=TOOL_SIZE):
        """Keep a single language selector, moving it into Aa when space is tight."""
        size_buttons(side, self.format_button)
        width = self.language.get_preferred_width()[1] + self.get_spacing()
        inline = width + self.format_button.get_preferred_width()[1] <= available
        if inline == (self.language.get_parent() is self):
            return
        self.language.get_parent().remove(self.language)
        if inline:
            self.add(self.language)
            self.reorder_child(self.language, 0)
        else:
            self.grid.attach(self.language, 1, 0, 1, 1)
        self.language_label.set_visible(not inline)
        title = "Code formatting" if inline else "Code language and formatting"
        self.format_button.set_tooltip_text(title)
        self.format_button.get_accessible().set_name(title)

    def change(self, name, value):
        if self.syncing or self.item is None or value is None or value == getattr(self.item, name):
            return
        changes = {name: value}
        if name == "language" and (value == "plain") != (self.item.language == "plain"):
            changes["guides"] = getattr(self.window.prefs, _guides_option(value))
        pref = _guides_option(self.item.language) if name == "guides" else "code_" + name
        self.window.remember_option(pref, value)
        self.window.style_code(**changes)

    def sync(self, item):
        if item is self.item:
            return
        self.item = item
        if item is None:
            self.format_button.set_active(False)
            self.hide()
            return
        self.syncing = True
        try:
            self.language.set_active_id(item.language)
            self.theme.set_active_id(item.theme)
            self.size.set_value(item.size)
            self.indent_width.set_value(item.indent_width)
            for name, toggle in self.toggles.items():
                toggle.set_active(getattr(item, name))
        finally:
            self.syncing = False
        self.show()
