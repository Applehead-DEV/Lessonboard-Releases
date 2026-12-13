"""Keyboard commands shared by the board and shortcut editor."""
from gi.repository import Gdk, Gtk


# One logical pixel on the board, or one column/row in a table.
ARROW_STEPS = {
    Gdk.KEY_Left: (-1, 0), Gdk.KEY_KP_Left: (-1, 0),
    Gdk.KEY_Right: (1, 0), Gdk.KEY_KP_Right: (1, 0),
    Gdk.KEY_Up: (0, -1), Gdk.KEY_KP_Up: (0, -1),
    Gdk.KEY_Down: (0, 1), Gdk.KEY_KP_Down: (0, 1),
}


def dialog_button(dialog, label, response):
    button = dialog.add_button(label, response)
    button.set_tooltip_text(label)
    return button


def cancel_on_escape(dialog, event):
    """Cancel before a focused search or filename entry can consume Escape."""
    if event.keyval != Gdk.KEY_Escape:
        return False
    dialog.response(Gtk.ResponseType.CANCEL)
    return True


# id, display name, default accelerators (the first is the primary shortcut).
COMMANDS = {
    "help": ("Keyboard Shortcuts", "F1"),
    "new_page": ("Add blank page", "<Control>m"),
    "open_project": ("Open project…", "<Control><Shift>o"),
    "save": ("Save project", "<Control>s"),
    "save_as": ("Save project as…", "<Control><Shift>s"),
    "export_pdf": ("Export PDF…", "<Control><Shift>e"),
    "recover": ("Recover autosave…", "<Control><Shift>r"),
    "import": ("Import as separate page", "<Control>o"),
    "import_here": ("Import on this page", "<Control><Shift>i"),
    "table": ("Table", "<Shift>t"),
    "timer": ("Timer", "m"),
    "stopwatch": ("Stopwatch", "w"),
    "snapshot": ("Pin snapshot", "<Control><Shift>p"),
    "calculator": ("Desmos", "d"),
    "browser": ("Browser", "b"),
    "duplicate_page": ("Duplicate current page", "<Control>d"),
    "previews": ("Page previews", "<Alt>p"),
    "theme": ("Toggle dark mode", "<Shift>d"),
    "previous": ("Previous page", "Left", "Page_Up"),
    "next": ("Next page", "Right", "Page_Down"),
    "fullscreen": ("Full screen", "F11", "f"),
    "bars": ("Show or hide presentation controls", "Tab"),
    "undo": ("Undo", "<Control>z"),
    "redo": ("Redo", "<Control><Shift>z", "<Control>y"),
    "group": ("Group", "<Control>g"),
    "ungroup": ("Ungroup", "<Control><Shift>g"),
    "flip_horizontal": ("Flip horizontally", "<Shift>h"),
    "flip_vertical": ("Flip vertically", "<Shift>v"),
    "copy": ("Copy selection", "<Control>c"),
    "paste": ("Paste", "<Control>v"),
    "paste_in_place": ("Paste in place", "<Control><Shift>v"),
    "clear": ("Clear all", "<Control><Shift>Delete"),
    "pointer": ("Pointer", "v"), "pen": ("Pen", "p"),
    "eraser": ("Eraser", "e"), "text": ("Text", "t"),
    "code": ("Code", "k"),
    "line": ("Line", "l"), "arrow": ("Arrow", "a"),
    "double_arrow": ("Double arrow", "<Shift>a"),
    "shape": ("Shape", "s"), "pan": ("Pan", "h"),
    "square": ("Square", "<Shift>s"),
    "circle": ("Circle", "o"),
    "equilateral": ("Equilateral triangle", "y"),
    "right": ("Right triangle", "r"),
    "quadrant": ("Graph · One quadrant", "q"),
    "axes": ("Graph · Four quadrants", "x"),
    "smaller": ("Smaller pen or eraser", "<Shift>minus"),
    "larger": ("Larger pen or eraser", "<Shift>equal"),
    "zoom_in": ("Zoom in", "<Control>equal", "equal"),
    "zoom_out": ("Zoom out", "<Control>minus", "minus"),
    "fit": ("Reset View", "<Control>0", "0"),
    "edit_color": ("Edit current pen color", "c"),
    **{f"color{i}": (f"Select pen color {i}", str(i)) for i in range(1, 7)},
    "bold": ("Bold text", "<Control>b"), "italic": ("Italic text", "<Control>i"),
    "underline": ("Underline text", "<Control>u"),
}

REFERENCE = (
    ("Finish editing text", "Esc or Ctrl+Enter"), ("Deselect or cancel active interaction", "Esc"),
    ("Accept crop / zoom entry / color dialog", "Enter"), ("Leave fullscreen", "Esc"),
    ("Delete selected content", "Delete"), ("Delete selected text box", "Backspace"),
    ("Remove page with pointer over previews", "Delete"), ("Navigate open previews", "↑ / ↓"),
    ("Add to selection", "Shift+click"), ("Snap rotation to 15°", "Shift+rotate"),
    ("Draw one straight line with Pen", "Ctrl+drag"), ("Snap line angle to 15°", "Shift+drag"),
    ("Move a pull tab around the page", "Hold and drag"),
    ("Pan temporarily", "Middle-button drag"), ("Zoom at pointer", "Ctrl+wheel or pinch"),
    ("Adjust pen or eraser size", "Wheel or Ctrl+Shift+wheel"),
    ("Adjust a focused slider", "Arrows / Page Up / Page Down / Home / End"),
)

CTRL = Gdk.ModifierType.CONTROL_MASK
SHIFT = Gdk.ModifierType.SHIFT_MASK
MASK = Gtk.accelerator_get_default_mod_mask()
KEYPAD = {Gdk.KEY_KP_Delete: Gdk.KEY_Delete, Gdk.KEY_KP_Add: Gdk.KEY_plus, Gdk.KEY_KP_Subtract: Gdk.KEY_minus,
          **{Gdk.KEY_KP_0 + i: Gdk.KEY_0 + i for i in range(10)}}


def chord(key, mods):
    key = Gdk.keyval_to_lower(KEYPAD.get(key, key))
    mods = int(mods & MASK)
    if key in (Gdk.KEY_plus, Gdk.KEY_underscore):
        key = Gdk.KEY_equal if key == Gdk.KEY_plus else Gdk.KEY_minus
    if key in (Gdk.KEY_equal, Gdk.KEY_minus) and mods & CTRL:
        mods &= ~int(SHIFT)
    return key, mods


def parse(accel):
    return chord(*Gtk.accelerator_parse(accel))


class Shortcuts:
    def __init__(self, overrides):
        self.overrides = overrides
        self.defaults = {action: tuple(parse(s) for s in row[1:]) for action, row in COMMANDS.items()}
        self.keys = self.defaults.copy()
        for action, accel in overrides.items():
            if action in COMMANDS:
                key = parse(accel) if accel else None
                if not accel or key[0]:
                    self.keys[action] = (key,) if key else ()
        # Older profiles may already use these new defaults. Preserve their
        # bindings and let Restore default reclaim a key once it is free.
        claimed = {key for action in overrides for key in self.keys.get(action, ())}
        for action, keys in self.defaults.items():
            if action not in overrides and claimed.intersection(keys):
                self.keys[action] = ()
                overrides[action] = ""
        self.reindex()
        if len(self.index) != sum(map(len, self.keys.values())):
            # Recover predictably from conflicting hand-edited settings.
            self.restore_defaults()

    def restore_defaults(self):
        self.keys = self.defaults.copy()
        self.overrides.clear()
        self.reindex()

    def reindex(self):
        self.index = {key: action for action, keys in self.keys.items() for key in keys}

    def lookup(self, event):
        return self.index.get(chord(event.keyval, event.state))

    def label(self, action):
        return " / ".join(Gtk.accelerator_get_label(k, Gdk.ModifierType(m)) for k, m in self.keys[action])

    def assign(self, action, accel):
        keys = self.defaults[action] if accel is None else ((parse(accel),) if accel else ())
        for key, mods in keys:
            other = self.index.get((key, mods))
            if other and other != action:
                raise ValueError(f"Already assigned to {COMMANDS[other][0]}.")
            if not key or (not mods and key in (Gdk.KEY_Escape, Gdk.KEY_Return, Gdk.KEY_KP_Enter,
                    Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_Up, Gdk.KEY_Down)) or (
                    mods == CTRL and key == Gdk.KEY_Return):
                raise ValueError("This key is used for editing or navigation.")
        self.keys[action] = keys
        if keys == self.defaults[action]:
            self.overrides.pop(action, None)
        else:
            self.overrides[action] = accel
        self.reindex()
