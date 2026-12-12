"""On-demand GTK shortcut lookup and key capture."""
from gi.repository import Gdk, Gtk

from shortcuts import COMMANDS, REFERENCE, cancel_on_escape, chord


class ShortcutEditor(Gtk.Dialog):
    def __init__(self, window):
        super().__init__(title="Keyboard shortcuts", transient_for=window, modal=True,
                         destroy_with_parent=True)
        self.host = window
        self.bindings = window.shortcuts
        self.set_default_size(540, 460)
        self.add_button("Close", Gtk.ResponseType.CLOSE)
        self.connect("key-press-event", cancel_on_escape)
        self.connect("response", lambda *_: self.destroy())
        box = self.get_content_area()
        box.set_border_width(8)
        box.set_spacing(6)
        self.search = Gtk.SearchEntry()
        self.search.set_placeholder_text("Find an action or shortcut")
        box.pack_start(self.search, False, False, 0)
        self.model = Gtk.ListStore(str, str, str)
        self.table = Gtk.TreeView(model=self.model)
        for index, title in enumerate(("Action", "Shortcut"), 1):
            column = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=index)
            column.set_expand(index == 1)
            self.table.append_column(column)
        scroll = Gtk.ScrolledWindow()
        scroll.add(self.table)
        box.pack_start(scroll, True, True, 0)
        bar = Gtk.Box(spacing=6)
        box.pack_start(bar, False, False, 0)
        self.edit = Gtk.Button(label="Change shortcut")
        self.reset = Gtk.Button(label="Restore default")
        bar.add(self.edit)
        bar.add(self.reset)
        self.reset_all = Gtk.Button(label="Restore all defaults…")
        bar.pack_end(self.reset_all, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        box.pack_start(self.status, False, False, 0)
        self.edit.connect("clicked", self.capture)
        self.reset.connect("clicked", lambda *_: self.apply(self.selected(), None))
        self.reset_all.connect("clicked", self.confirm_restore_all)
        self.table.connect("row-activated", self.capture)
        self.table.get_selection().connect("changed", self.selection_changed)
        self.search.connect("search-changed", self.refresh)
        self.refresh()
        self.show_all()
        self.search.grab_focus()

    def selected(self):
        model, row = self.table.get_selection().get_selected()
        return model[row][0] if row is not None else ""

    def refresh(self, *_):
        previous = self.selected()
        query = self.search.get_text().casefold().strip()
        self.model.clear()
        rows = [(key, data[0], self.bindings.label(key) or "Unassigned") for key, data in COMMANDS.items()]
        rows.extend(("", name, keys) for name, keys in REFERENCE)
        for key, name, keys in rows:
            if query in (name + " " + keys).casefold():
                row = self.model.append((key, name, keys))
                if key and key == previous:
                    self.table.get_selection().select_iter(row)
        self.selection_changed()
        self.reset_all.set_sensitive(bool(self.bindings.overrides))

    def selection_changed(self, *_):
        key = self.selected()
        self.edit.set_sensitive(bool(key))
        self.reset.set_sensitive(key in self.bindings.overrides)
        model, row = self.table.get_selection().get_selected()
        self.status.set_text("Built-in editing or navigation gesture." if row is not None and not key else "")

    def apply(self, action, accel):
        try:
            self.bindings.assign(action, accel)
        except ValueError as error:
            self.status.set_text(str(error))
            return
        self.bindings_changed()

    def confirm_restore_all(self, *_):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, destroy_with_parent=True,
                                   message_type=Gtk.MessageType.QUESTION,
                                   text="Restore all default keyboard shortcuts?")
        dialog.format_secondary_text("This removes all custom keyboard shortcuts.")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Restore defaults", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        dialog.connect("key-press-event", cancel_on_escape)

        def respond(_, result):
            if result == Gtk.ResponseType.ACCEPT:
                self.bindings.restore_defaults()
                self.bindings_changed()
            dialog.destroy()
        dialog.connect("response", respond)
        dialog.show_all()

    def bindings_changed(self):
        self.host.queue_preference_save()
        self.host.refresh_shortcut_hints()
        self.refresh()

    def capture(self, *_):
        action = self.selected()
        if not action:
            return
        dialog = Gtk.Dialog(title=COMMANDS[action][0], transient_for=self, modal=True, destroy_with_parent=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Remove shortcut", Gtk.ResponseType.REJECT)
        prompt = Gtk.Label(label="Press the new key combination.", margin=12)
        dialog.get_content_area().add(prompt)
        def pressed(_, event):
            if event.is_modifier:
                return True
            if event.keyval == Gdk.KEY_Escape:
                dialog.destroy()
                return True
            key, mods = chord(event.keyval, event.state)
            if not key or key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter) and not mods:
                return False
            accel = Gtk.accelerator_name(key, Gdk.ModifierType(mods))
            self.apply(action, accel)
            dialog.destroy()
            return True
        def response(_, result):
            if result == Gtk.ResponseType.REJECT:
                self.apply(action, "")
            dialog.destroy()
        dialog.connect("key-press-event", pressed)
        dialog.connect("response", response)
        dialog.show_all()
