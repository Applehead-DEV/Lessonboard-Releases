"""A field-local touch keyboard for hybrid displays. Never send global keystrokes."""
from collections import deque

from gi.repository import Gdk, GLib, Gtk
from movegrip import arrow_icon, hover_hint
from touchkeys import send_key


# Draw the controls with the button's foreground colour. Windows GTK fonts
# don't reliably include the Unicode keyboard symbols.
_ICONS = {
    "Left": (((17, 10), (3, 10)), ((9, 4), (3, 10), (9, 16))),
    "Right": (((3, 10), (17, 10)), ((11, 4), (17, 10), (11, 16))),
    "Up": (((10, 17), (10, 3)), ((4, 9), (10, 3), (16, 9))),
    "Down": (((10, 3), (10, 17)), ((4, 11), (10, 17), (16, 11))),
    "Resize": (((3, 17), (17, 3)), ((9, 17), (17, 9)), ((15, 17), (17, 15))),
    "Backspace": (((2, 10), (8, 3), (19, 3), (19, 17), (8, 17), (2, 10)),
                  ((10, 7), (16, 13)), ((10, 13), (16, 7))),
    "Hide": (((3, 7), (10, 14), (17, 7)),),
    "Close": (((5, 5), (15, 15)), ((5, 15), (15, 5))),
    "Shift": (((2, 11), (10, 3), (18, 11), (14, 11), (14, 17),
               (6, 17), (6, 11), (2, 11)),),
    "Enter": (((17, 4), (17, 12), (3, 12)), ((8, 7), (3, 12), (8, 17))),
}


def _draw_key(area, cr, key):
    button = area.get_parent()
    color = button.get_style_context().get_color(button.get_state_flags())
    Gdk.cairo_set_source_rgba(cr, color)
    w, h = area.get_allocated_width(), area.get_allocated_height()
    side = min(20, w, h)
    cr.translate((w-side)/2, (h-side)/2)
    cr.scale(side/20, side/20)
    cr.set_line_width(1.8)
    cr.set_line_join(1)
    cr.set_line_cap(1)
    for start, *points in _ICONS[key]:
        cr.move_to(*start)
        for point in points:
            cr.line_to(*point)
    cr.stroke()
    return True


def _draw_legend(area, cr, text):
    # A long label's GTK minimum width would push its entire row out of
    # alignment. Fit the caption inside the key, even with wider system fonts.
    layout = area.create_pango_layout(text)
    tw, th = layout.get_pixel_size()
    w, h = area.get_allocated_width(), area.get_allocated_height()
    scale = min(1, w / max(tw, 1), h / max(th, 1))
    cr.translate(round((w - tw * scale) / 2), round((h - th * scale) / 2))
    cr.scale(scale, scale)
    Gtk.render_layout(area.get_parent().get_style_context(), cr, 0, 0, layout)
    return True


def is_cursor_handle(widget):
    return (isinstance(widget, Gtk.EventBox)
            and widget.get_path().iter_get_object_name(-1) == "cursor-handle")


def finger(event):
    if not event:
        return False
    source = event.get_source_device()
    return (event.type in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_END)
            or bool(source and source.get_source() == Gdk.InputSource.TOUCHSCREEN))


def finger_gesture(gesture):
    # GTK can emulate the primary pointer for a finger, with a null sequence.
    return bool(gesture and (gesture.get_current_sequence() is not None
                             or finger(Gtk.get_current_event())))


# A page never gets to open the keyboard. After a local tap ask the active
# view only whether its focused element is an editor. Never read field data.
_WEB_EDITABLE = """(() => {
    let el = document.activeElement;
    while (el?.shadowRoot?.activeElement) el = el.shadowRoot.activeElement;
    if (!el || el.disabled || el.readOnly || !el.isConnected) return false;
    return el.isContentEditable || el.tagName === 'TEXTAREA' ||
        (el.tagName === 'INPUT' && ['text','search','tel','url','email','number'].includes(el.type));
})()"""


_NUMPAD = (("/", "*", "-", "Backspace"), ("7", "8", "9", "+"),
           ("4", "5", "6", "="), ("1", "2", "3", "Enter"), ("0", ".", "Hide"))
# Each row spans 16 letter keys. The last column doubles as the Right
# arrow below Page Down, with Up tucked between Shift and Page Down.
_KEY_HEIGHT = .9  # fraction of the horizontal key pitch
_GRIP_WIDTH = .625
_KEYBOARD = (
    ("Escape", *(f"F{i}" for i in range(1, 13)), "Hide", "Insert", "Delete"),
    (*"`1234567890-=", "Backspace", "Home"),
    ("Tab", *"qwertyuiop[]\\", "End"),
    ("Caps", *"asdfghjkl;'", "Enter", "PageUp"),
    ("Shift", *"zxcvbnm,./", "RightShift", "Up", "PageDown"),
    ("Ctrl", "Alt", "Space", "RightAlt", "RightCtrl", "Left", "Down", "Right"),
)
_WIDTHS = {"Backspace": 2, "Tab": 1.5, "\\": 1.5, "Caps": 1.75, "Enter": 2.25,
           "Shift": 2.25, "RightShift": 1.75, "Ctrl": 1.5, "Alt": 1.5,
           "RightAlt": 1.5, "RightCtrl": 1.5, "Space": 7}
_ALIASES = {"RightShift": "Shift", "RightAlt": "Alt", "RightCtrl": "Ctrl"}
_LABELS = {"Escape": "Esc", "PageUp": "PgUp", "PageDown": "PgDn",
           "Delete": "Del", "Insert": "Ins"}
_SHIFTED = dict(zip("`1234567890-=[]\\;',./", '~!@#$%^&*()_+{}|:"<>?'))


class TouchKeyboard:
    def __init__(self, window, host=None, *, numeric=False):
        self.numeric = numeric
        self.layout = _NUMPAD if numeric else _KEYBOARD
        self.columns = 4 if numeric else 16
        self.window = window
        self.host = host or window
        self.popup = self.field = self.press = None
        self.spans = []
        self._web_target = None
        self.pending = 0
        self.serial = 0
        # Both pads feed the same focused browser or Desmos expression.
        other = self._other()
        self._web_keys = other._web_keys if other else deque()
        self.desired = self.viewport = self.drag = None
        window.connect_after("size-allocate", self._resize)
        self.shift = self.ctrl = self.alt = self.caps = False
        self.manual = False
        self.board_position = None
        self.gesture = self.watch(window)
        window.connect("key-press-event", self._physical_key)
        window.connect("focus-out-event", self._blur)
        window.connect("destroy", self.hide)
        window.connect_after("set-focus", self._focus)

    def _other(self):
        return getattr(self.window, "keyboard" if self.numeric else "numpad", None)

    def _enabled(self):
        # A manually opened pad is enough for a numeric task. Don't pop a
        # second keyboard over it when the user selects the next field.
        pad = getattr(self.window, "numpad", None)
        return self.manual or (not self.numeric and self.host.prefs.touch_keyboard
                               and (self.popup is not None or not pad or not pad.popup))

    def watch(self, widget):
        # A modal popover gets its own GTK event grab, bypassing the window.
        gesture = Gtk.GestureMultiPress.new(widget)
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        gesture.connect("pressed", self._press)
        gesture.connect("released", self._release)
        gesture.connect("cancel", lambda *_: self._cancel())
        if not self.numeric and widget is not self.window and self._other():
            return gesture, self._other().watch(widget)
        return gesture

    def owns(self, widget):
        if widget is None:
            return False
        for name in ("keyboard_button", "numpad_button"):
            button = getattr(self.window, name, None)
            if button and (widget == button or widget.is_ancestor(button)):
                return True
        bubble = widget.get_ancestor(Gtk.Popover)
        if (bubble and bubble.get_style_context().has_class("touch-selection")
                and bubble.get_relative_to() == self.window.get_focus()):
            return True
        return any(panel and panel.popup and (widget == panel.popup or widget.is_ancestor(panel.popup))
                   for panel in (self, self._other()))

    def _cancel(self):
        self.serial += 1
        self.press = None
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0

    def _blur(self, *_):
        self._web_keys.clear()
        self._cancel()
        if not self.manual:
            self.hide()
        elif self._web_target is not None:
            self._target(None)
        return False

    def _physical_key(self, window, event):
        if event.send_event and self._web(window.get_focus()):
            return False
        self._web_keys.clear()
        if self.manual and event.keyval != Gdk.KEY_Escape:
            return False
        visible = self.popup is not None
        self.hide()
        return visible and event.keyval == Gdk.KEY_Escape

    def _focus(self, window, field):
        if self._web_keys and self._web_keys[0][1] != field:
            self._web_keys.clear()
        if not self.numeric and self._editable(field):
            # Cooperating GTK input methods can defer to this keyboard.
            hints = field.get_input_hints()
            inhibit = Gtk.InputHints.INHIBIT_OSK
            if self.host.prefs.touch_keyboard:
                field.set_input_hints(hints | inhibit)
            elif hints & inhibit:
                field.set_input_hints(Gtk.InputHints(int(hints) & ~int(inhibit)))
        if self.manual:
            # Follow focus for Tab, stylus and mouse as well as finger taps.
            # Web views still require a successful editable-element probe.
            if self.field != field:
                self._target(field if self._editable(field) else None)
        elif self.field is not None and self.field != field:
            self.hide()

    def _web_focus(self, web):
        # A native WebView2 loses OS focus when a GTK key is touched. Keep
        # its document focused only while at least one pad targets this view.
        previous = self._web_target
        if previous is web:
            return
        other = self._other()
        shared = other and other._web_target
        self._web_target = web
        if previous is not None and previous is not shared:
            previous.keyboard_focus(False)
        if web is not None and web is not shared:
            web.keyboard_focus(True)

    def _target(self, field):
        # The toolbar keyboard stays open across fields. GTK modal popovers
        # (e.g. Rename) only accept input from their own descendant widgets.
        if self.manual and self.window is self.host:
            anchor = (field and field.get_ancestor(Gtk.Popover)) or self.host.board
            if self.popup.get_relative_to() not in (anchor, field):
                self._anchor(anchor)
        self.field = field
        self._web_focus(self._web(field) if field else None)
        self.hint.set_visible(field is None and not self.numeric)
        for key, button in self.keys.items():
            button.set_sensitive(field is not None or key in ("Hide", "Close"))

    def _anchor(self, anchor):
        popup = self.popup
        pos = popup.translate_coordinates(self.window, 0, 0)
        if anchor is self.host.board:
            pos = self.board_position or pos
            self.board_position = None
        elif popup.get_relative_to() is self.host.board:
            self.board_position = pos
        # Changing the relative widget synchronously unmaps a popover.
        # Do not run the normal close handler halfway through that change.
        self.popup = None
        try:
            popup.hide()
            popup.set_relative_to(anchor)
        finally:
            self.popup = popup
        if pos:
            self._place(*pos)
        popup.show()

    def _leave_field(self):
        if self.manual:
            self._cancel()
            self._target(None)
        else:
            self.hide()

    def toggle(self):
        if self.popup is not None:
            self.hide()
            return
        w = self.window
        field = w.get_focus()
        if not (self._editable(field) or self._web(field)):
            field = None
        pos = field and field.translate_coordinates(w, 0, 0)
        self.show(field, *(pos or (0, 0)), manual=True)

    def _press(self, gesture, count, x, y):
        self._cancel()
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        owned = self.owns(target)
        if self.numeric and not self.popup:
            return
        if owned and self.popup and finger(event):
            # A tooltip left over from a finger tap can swallow the next key.
            for key in self.keys.values():
                if key.get_has_tooltip():
                    key.set_has_tooltip(False)
        if owned or is_cursor_handle(target):
            return
        # Two different HTML fields can share one GTK widget. A tap
        # outside the pads ends the previous typing sequence.
        self._web_keys.clear()
        if not self._enabled() or (not self.manual and not finger(event)):
            self.hide()
            return
        # A toolbar can focus an entry automatically, without a tap on that field.
        if self.field is not None and target != self.field:
            self._leave_field()
        # The font-size control handles its own number pad in the digit
        # area. Leave the stepper buttons alone.
        if isinstance(target, Gtk.SpinButton):
            return
        if target == self.host.board or self._editable(target) or self._web(target):
            self.press = (target, x, y)

    def _web(self, target):
        editor = self.host.calculator
        tab = editor and editor.active
        if tab and target == tab.view and target.get_mapped() and not editor.start:
            return tab.web

    def web_leaving(self, view):
        if self._web_keys and self._web_keys[0][1] == view:
            self._web_keys.clear()
        if not self.numeric and self._other():
            self._other().web_leaving(view)
        if self.field == view:
            self._leave_field()
        elif self.press and self.press[0] == view:
            self._cancel()
        else:
            self.serial += 1

    def web_tap(self, field, x, y):
        self._web_keys.clear()
        if not self.numeric and self._other():
            self._other().web_tap(field, x, y)
        # A WebView2 focus transfer can cancel the window's press gesture.
        # Accept only a confirmed single tap and reuse the same field check.
        if self.pending or not self._enabled():
            return
        web = self._web(field)
        point = field.translate_coordinates(self.window, round(x), round(y))
        if web and point:
            self.pending = GLib.timeout_add(45, self._probe, field, web, *point, self.serial)

    def _probe(self, field, web, x, y, serial, delays=None):
        self.pending = 0
        if delays is None:
            # Keep dismissal quick if the keyboard was already attached.
            delays = (150,) if self.field == field else (90, 140, 200, 320)

        def result(editable):
            if (serial != self.serial or self.host.closed
                    or not self._enabled()
                    or self._web(field) is not web):
                return
            if editable and self.window.get_focus() == field:
                self.show(field, x, y, manual=self.manual)
            elif delays:
                # A results page can hand focus to its editor after the tap.
                # Retry only this contact, stopping on navigation or new input.
                self.pending = GLib.timeout_add(delays[0], self._probe, field, web,
                                                x, y, serial, delays[1:])
            elif self.field == field:
                self._leave_field()
        if serial == self.serial and self._web(field) is web:
            web.web_keyboard(_WEB_EDITABLE, result)
        return False

    @staticmethod
    def _editable(widget):
        return (isinstance(widget, (Gtk.TextView, Gtk.Entry))
                and widget.get_editable()
                and (not isinstance(widget, Gtk.SpinButton)
                     or widget.get_input_purpose() == Gtk.InputPurpose.DIGITS)
                and (not isinstance(widget, Gtk.Entry) or widget.get_visibility()))

    def _release(self, gesture, count, x, y):
        if self.press is None:
            return
        (target, sx, sy), self.press = self.press, None
        if abs(x-sx) > 10 or abs(y-sy) > 10:
            return
        web = self._web(target)
        if web:
            # The native WebView2 tap may have already scheduled this check.
            if not self.pending:
                self.pending = GLib.timeout_add(45, self._probe, target, web, x, y, self.serial)
            return
        # Finish selection first, then map the keyboard before GTK's next
        # layout and paint. A normal idle can starve behind 4K redraws.
        self.pending = GLib.idle_add(self._finish, target, x, y, priority=GLib.PRIORITY_HIGH_IDLE)

    def _finish(self, target, x, y):
        self.pending = 0
        w = self.host
        field = self.window.get_focus()
        if (w.closed or not self._editable(field) or not field.get_mapped()
                or not field.is_sensitive() or not self._enabled()):
            return False
        if target == field or (target == w.board and field in (
                w.tables.entry, w.code_editor.view, w.text_overlay.view)):
            self.show(field, x, y, manual=self.manual)
        return False

    def hide(self, *_):
        self._web_focus(None)
        if self.popup is not None:
            self._web_keys.clear()
        self._cancel()
        popup, self.popup = self.popup, None
        self.field = None
        self.manual = False
        self.board_position = None
        if popup is not None:
            self.drag = None
            self.handles.clear()
            popup.destroy()
            self.keys.clear()
            self.spans.clear()
        return False

    def show(self, field, x, y, manual=False):
        if self.manual:
            self._target(field)
            return
        if self.popup and field == self.field:
            return
        self.hide()
        self.manual = manual
        self.field = field
        self.shift = self.ctrl = self.alt = self.caps = False
        self.keys = {}
        # Inline editors grow with the text. Anchor the keys to the opposite
        # board edge so wrapping a line cannot move keys under a finger.
        board = self.host.board
        inline = (manual or not field or isinstance(field, Gtk.TextView) or bool(self._web(field))
                  or (isinstance(field, Gtk.SpinButton) and not field.get_ancestor(Gtk.Popover)))
        self.popup = popup = Gtk.Popover.new(board if inline else field)
        popup.set_modal(False)
        popup.set_transitions_enabled(False)
        if inline:
            pos = self.window.translate_coordinates(board, round(x), round(y))
            above = pos and pos[1] > board.get_allocated_height() / 2
            rect = Gdk.Rectangle()
            rect.x = board.get_allocated_width() // 2
            rect.y = 0 if above else board.get_allocated_height()-1
            rect.width = rect.height = 1
            popup.set_pointing_to(rect)
            popup.set_position(Gtk.PositionType.BOTTOM if above else Gtk.PositionType.TOP)
        else:
            popup.set_position(Gtk.PositionType.BOTTOM)
        popup.connect("closed", lambda p: self.hide() if p is self.popup else None)
        popup.connect("unmap", lambda p: self.hide() if p is self.popup else None)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4 if self.numeric else 3, margin=4)
        popup.add(box)
        css = Gtk.CssProvider()
        dark = self.host.prefs.theme == "dark"
        base, edge, fg, space, active = (
            ("#364457", "#77899e", "#f4f7fb", "#235854", "#17665c") if dark else
            ("#ffffff", "#829487", "#173528", "#c4ece2", "#b0dbcb"))
        # The keyboard is a movable panel. Keep GTK's focus handling but
        # paint the background on the inner box, without a pointing arrow.
        panel = Gtk.CssProvider()
        bg = "#252d39" if dark else "#f6f7f5"
        panel.load_from_data(f"""
            popover {{ background: transparent; border: none; box-shadow: none; }}
            box {{ background: {bg}; color: {fg}; border: 1px solid alpha(currentColor, .3);
                  border-radius: 5px; padding: 4px; }}
        """.encode())
        for widget in (popup, box):
            widget.get_style_context().add_provider(panel, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
        self.font = Gtk.CssProvider()
        css.load_from_data(f"""
            button {{ min-height: 0; min-width: 0; padding: 0;
                color: {fg}; background: {base}; border: 1px solid {edge};
                border-radius: 3px; box-shadow: none; text-shadow: none; }}
            button.space {{ background: {space}; border-color: #33998c; }}
            button:checked, button:active {{ background: {active}; border-color: #219984; }}
            button:disabled {{ opacity: .64; }}
        """.encode())
        self.key_size = None
        self.handles = []
        header = Gtk.Box(spacing=4)
        self.grip = self._handle("Move keyboard", False)
        grip = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        grip.add(arrow_icon())
        self.hint = Gtk.Label(label="Tap a text field")
        self.hint.set_no_show_all(True)
        grip.add(self.hint)
        self.grip.add(grip)
        header.pack_start(self.grip, True, True, 0)
        box.add(header)
        controls = ("Close",)
        for row in (controls, *self.layout):
            line = header
            if row != controls:
                line = Gtk.Box(spacing=4, halign=Gtk.Align.CENTER if self.numeric else Gtk.Align.START)
                box.add(line)
            offset = 0
            for item in row:
                key = _ALIASES.get(item, item)
                button = self.keys[item] = Gtk.Button()
                if not self.numeric and key != "Close":
                    end = offset + _WIDTHS.get(item, 1)
                    self.spans.append((button, offset, end))
                    offset = end
                    if len(key) > 1 or key in _SHIFTED:
                        button.get_style_context().add_class("legend")
                button.set_focus_on_click(False)
                button.set_can_focus(False)
                button.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
                if key == "Space":
                    button.get_style_context().add_class("space")
                button.get_style_context().add_provider(self.font, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+2)
                if key == "Close":
                    button.connect("clicked", self.hide)
                else:
                    button.connect("clicked", self._key, key)
                if len(key) > 1:
                    title = key + " keyboard" if key in controls else key
                    button.get_accessible().set_name(title)
                    button.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
                    button.connect("motion-notify-event", self._key_tip)
                if key in _ICONS or (not self.numeric and len(key) > 1):
                    icon = Gtk.DrawingArea()
                    icon.set_has_window(False)
                    if key in _ICONS:
                        icon.set_size_request(14, 14)
                        icon.connect("draw", _draw_key, key)
                    else:
                        icon.connect("draw", _draw_legend, _LABELS.get(key, key))
                    button.add(icon)
                line.add(button)
        self.resize_grip = self._handle("Resize keyboard", True)
        icon = Gtk.DrawingArea()
        icon.set_has_window(False)
        icon.connect("draw", _draw_key, "Resize")
        self.resize_grip.add(icon)
        line.add(self.resize_grip)
        if not self.numeric:
            self.resize_grip.set_halign(Gtk.Align.END)
        self._target(field)
        self._fit()
        self._labels()
        popup.show_all()
        other = self._other()
        if other and other.popup and other.popup.get_mapped():
            self._place_beside(other.popup)

    def _place_beside(self, other):
        # Only position the newly opened panel. Keep the other panel where
        # the user put it, trying either side before stacking vertically.
        pos = other.translate_coordinates(self.window, 0, 0)
        if not pos:
            return
        x, y = pos
        ow, oh = other.get_allocated_width(), other.get_allocated_height()
        width, height = self.viewport
        size = self.popup.get_preferred_size()[1]
        sides = (x+ow, x-size.width)
        for left in sides if self.numeric else reversed(sides):
            if 0 <= left <= width-size.width:
                self._place(left, y+oh-size.height if y+oh/2 > height/2 else y)
                return
        for top in (y-size.height, y+oh):
            if 0 <= top <= height-size.height:
                self._place(x, top)
                return
        self._place(0 if x > width/2 else width-size.width,
                    0 if y+oh/2 > height/2 else height-size.height)

    @staticmethod
    def _key_tip(button, event):
        if not finger(event):
            title = button.get_accessible().get_name()
            if not button.get_has_tooltip() or button.get_tooltip_text() != title:
                button.set_tooltip_text(title)
                button.set_has_tooltip(True)
        return False

    def _handle(self, title, resize):
        area = Gtk.EventBox()
        area.set_tooltip_text(title)
        hover_hint(area)
        area.get_accessible().set_name(title)
        area.connect("realize", lambda widget: widget.get_window().set_cursor(
            Gdk.Cursor.new_from_name(widget.get_display(), "se-resize" if resize else "move")))
        gesture = Gtk.GestureDrag.new(area)
        gesture.connect("drag-begin", self._start_drag, resize)
        gesture.connect("drag-update", self._move)
        gesture.connect("drag-end", self._move)
        self.handles.append(gesture)
        return area

    def _start_drag(self, gesture, x, y, resize):
        pos = self.popup.translate_coordinates(self.window, 0, 0)
        event = gesture.get_last_event(gesture.get_current_sequence())
        self.drag = None
        if pos and event:
            self.drag = gesture, resize, event.x_root, event.y_root, pos, self.key_size

    def _move(self, gesture, dx, dy):
        if not self.popup or not self.drag or self.drag[0] != gesture:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        if not event:
            return
        _, resize, sx, sy, (x, y), (width, height) = self.drag
        # Window coordinates stay stable when a moving handle follows the finger.
        dx, dy = event.x_root - sx, event.y_root - sy
        if resize:
            if self.numeric:
                self.desired = width + round(dx / self.columns), height + round(dy / len(self.layout))
            else:
                # Project the drag onto the diagonal so the two axes scale together.
                across, down = self.columns + _GRIP_WIDTH, len(self.layout) * _KEY_HEIGHT
                delta = round((dx * across + dy * down) / (across**2 + down**2))
                self.desired = width + delta, height
            self._fit()
            self.desired = self.key_size
        else:
            x, y = x + round(dx), y + round(dy)
        self._place(x, y)

    def _fit(self):
        w, h = self.window.get_allocated_width(), self.window.get_allocated_height()
        self.viewport = w, h
        # Leave room to reposition the wider keyboard in a small window.
        max_height = (h-100)//len(self.layout) - 4
        if self.numeric:
            width, height = self.desired or (52, min(48, (h-130)//10))
            width = max(20, min(width, (w-60)//self.columns))
            height = max(20, min(height, max_height))
        else:
            default = min(40, (w-160)//self.columns, int((h-110)/(17*_KEY_HEIGHT)))
            width = self.desired[0] if self.desired else default
            # The resize grip sits beyond the last arrow on QWERTY.
            available = int((w-60)/(self.columns+_GRIP_WIDTH))
            width = max(20, min(width, available, int(max_height/_KEY_HEIGHT)))
            height = max(20, round(width*_KEY_HEIGHT))
        if self.key_size == (width, height):
            return
        font = min(16, round(min(width, height)*.6))
        if not self.numeric:
            legend = min(14, max(8, int(min(width, height) * .34)))
            self.font.load_from_data(
                f"button {{ font-size: {font}px; }} button.legend {{ font-size: {legend}px; }}".encode())
            for widget, start, end in self.spans:
                # Always round half pixels in the same direction. Ties-to-even
                # would alternate wide and narrow keys along the staggered rows.
                widget.set_size_request(int(end*width+.5)-int(start*width+.5)-4, height)
        elif not self.key_size or self.font_size != font:
            self.font_size = font
            self.font.load_from_data(f"button {{ font-size: {font}px; }}".encode())
        redraw = self.key_size and (self.key_size[0] >= 34) != (width >= 34)
        self.key_size = width, height
        if redraw and not self.numeric:
            self._labels()
        for key, button in self.keys.items():
            if key == "Close":
                button.set_size_request(max(30, width-4), min(32, max(24, height)))
            elif self.numeric:
                button.set_size_request(width-4, height)
        self.resize_grip.set_size_request(width-4 if self.numeric else max(16, round(width*_GRIP_WIDTH)-4), height)

    def _place(self, x, y):
        w, h = self.viewport
        size = self.popup.get_preferred_size()[1]
        x = max(2, min(x, w-size.width-2))
        y = max(2, min(y, h-size.height-2))
        anchor = self.popup.get_relative_to()
        pos = self.window.translate_coordinates(anchor, x+size.width//2, y-1)
        if pos:
            rect = Gdk.Rectangle()
            rect.x, rect.y = pos
            rect.width = rect.height = 1
            self.popup.set_position(Gtk.PositionType.BOTTOM)
            self.popup.set_pointing_to(rect)

    def _resize(self, window, allocation):
        if self.popup and self.viewport != (allocation.width, allocation.height):
            pos = self.popup.translate_coordinates(window, 0, 0)
            self._fit()
            if pos:
                self._place(*pos)

    def _labels(self):
        if self.numeric:
            for key, button in self.keys.items():
                if key not in _ICONS:
                    button.set_label({"/": "÷", "*": "×", "-": "−"}.get(key, key))
            return
        for item, button in self.keys.items():
            key = _ALIASES.get(item, item)
            if len(key) == 1:
                label = self._character(key)
                if key in _SHIFTED and not self.shift and self.key_size and self.key_size[0] >= 34:
                    label = f"{key}  {_SHIFTED[key]}"
                button.set_label(label)
            if key in ("Shift", "Ctrl", "Alt", "Caps"):
                if getattr(self, key.lower()):
                    button.set_state_flags(Gtk.StateFlags.CHECKED, False)
                else:
                    button.unset_state_flags(Gtk.StateFlags.CHECKED)

    def _character(self, key):
        if len(key) == 1 and key.isalpha():
            return key.upper() if self.shift != self.caps else key
        return _SHIFTED.get(key, key) if self.shift else key

    def _send_web_key(self):
        # Only one asynchronous editability check may be in flight per
        # typing sequence. Enter can navigate or advance to a new expression.
        queue = self._web_keys
        request = queue[0]
        pad, field, web, value, modifiers = request

        def deliver(editable):
            if not queue or queue[0] is not request:
                return
            if (not pad.popup or pad.field != field or pad._web(field) is not web
                    or field != pad.window.get_focus() or not field.is_sensitive()):
                queue.clear()
                return
            submit = value == "Enter" and not modifiers and pad.host.calculator.active.browser
            args = (value, modifiers) if modifiers else (value,)
            if not editable or not web.web_key(*args) or submit:
                queue.clear()
                pad._leave_field()
                return
            # Dispatch may itself change focus and invalidate the queue.
            if queue and queue[0] is request:
                queue.popleft()
                if queue:
                    self._send_web_key()

        web.web_keyboard(_WEB_EDITABLE, deliver)

    def _key(self, button, key):
        field = self.field
        web = self._web(field)
        if key == "Hide":
            self.hide()
            return
        if (not field or field != self.window.get_focus() or not field.get_mapped()
                or not field.is_sensitive() or not (web or self._editable(field))):
            self._leave_field()
            return
        if key in ("Shift", "Ctrl", "Alt", "Caps"):
            setattr(self, key.lower(), not getattr(self, key.lower()))
            self._labels()
            return
        modifiers = tuple(name for name in ("Ctrl", "Alt", "Shift") if getattr(self, name.lower()))
        value = " " if key == "Space" else key
        if len(value) == 1 and not (self.ctrl or self.alt):
            value = self._character(value)
            modifiers = ()
        if self.shift or self.ctrl or self.alt:
            self.shift = self.ctrl = self.alt = False
            self._labels()
        if web:
            # Bound pending input if the renderer stops responding.
            if len(self._web_keys) >= 32:
                self._web_keys.clear()
                self._leave_field()
                return
            self._web_keys.append((self, field, web, value, modifiers))
            if len(self._web_keys) == 1:
                self._send_web_key()
        elif len(value) != 1 or modifiers:
            send_key(self, field, value, modifiers)
        else:
            if isinstance(field, Gtk.Entry):
                field.delete_selection()
            else:
                field.get_buffer().delete_selection(True, True)
            field.emit("insert-at-cursor", value)
