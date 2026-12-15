"""Route the touch keyboard's editing keys only to the focused GTK field."""
from gi.repository import Gdk, Gtk


_MODIFIERS = {"Ctrl": Gdk.ModifierType.CONTROL_MASK,
              "Alt": Gdk.ModifierType.MOD1_MASK,
              "Shift": Gdk.ModifierType.SHIFT_MASK}
_KEYS = {name: Gdk.keyval_from_name(name) for name in (
    "Tab", "Escape", "Delete", "Insert", "Home", "End", "Left", "Right", "Up", "Down",
    *(f"F{i}" for i in range(1, 13)))}
_KEYS.update(Enter=Gdk.KEY_Return, Backspace=Gdk.KEY_BackSpace,
             PageUp=Gdk.KEY_Page_Up, PageDown=Gdk.KEY_Page_Down)


def send_key(pad, field, key, modifiers):
    """Use editor bindings without routing a shortcut through the main window."""
    window = pad.window
    if (field is None or field != window.get_focus() or not field.get_mapped()
            or not field.is_sensitive() or not pad._editable(field)):
        return False
    state = Gdk.ModifierType(0)
    for modifier in modifiers:
        state |= _MODIFIERS[modifier]
    if key == "Enter" and isinstance(field, Gtk.Entry):
        pad._leave_field()
        field.emit("activate")
        return True

    value = _KEYS.get(key)
    if key == "Tab" and "Shift" in modifiers:
        value = Gdk.KEY_ISO_Left_Tab
    elif len(key) == 1 and key.isprintable():
        value = Gdk.unicode_to_keyval(ord(key))
    if not value:
        return False

    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.keyval = value
    event.state = state
    event.window = Gtk.Widget.get_window(field)
    event.time = Gtk.get_current_event_time()
    event.send_event = True
    display = field.get_display()
    event.set_device(display.get_default_seat().get_keyboard())
    # Native cursor/selection bindings look up the physical key in the active keymap.
    found, entries = Gdk.Keymap.get_for_display(display).get_entries_for_keyval(value)
    if found:
        event.hardware_keycode = entries[0].keycode
        event.group = entries[0].group

    # These two editor handlers normally run at the window level, before GTK
    # inserts tabs, changes the selection or accepts a completion.
    if window is pad.host:
        if field == window.tables.entry and window.tables.key(event):
            return True
        code = window.code_editor
        if field == code.view and code.active and code.completion.handle_key(event):
            return True
    return field.emit("key-press-event", event)
