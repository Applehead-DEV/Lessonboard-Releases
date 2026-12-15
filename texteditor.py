"""Inline GTK editing and formatting for a page-anchored text box."""
from dataclasses import replace
import re

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, Gtk, Pango, PangoCairo

from colorpicker import choose_color, color_hex, icon_button, rgba, swatch_chip
from hyperlinks import safe_url
from textlayer import Span
from touchkeyboard import finger_gesture


LIST_PREFIX = re.compile(r"^([ \t]*)(• |([0-9]+)\. )")
ALIGNMENTS = {"left": Gtk.Justification.LEFT, "center": Gtk.Justification.CENTER,
              "right": Gtk.Justification.RIGHT}


def label_control(widget, title):
    widget.set_tooltip_text(title)
    widget.get_accessible().set_name(title)


def _word_range(at):
    """Prefer a whole word, or one grapheme for standalone math symbols."""
    start, end = at.copy(), at.copy()
    if at.inside_word():
        if not at.starts_word():
            start.backward_word_start()
        end.forward_word_end()
    else:
        end.forward_cursor_position()
    return start.get_offset(), end.get_offset()


class TouchSelection:
    """Claim a finger only after the system hold delay. Leave taps and swipes native."""
    def __init__(self, view, capture=None):
        self.view = view
        self.anchor = None
        # A scrollable GtkScrolledWindow can withhold the press for a full
        # hold interval. Start the timer above it, leaving swipes to GTK.
        self.capture = capture or view
        self.hold = Gtk.GestureLongPress.new(self.capture)
        self.hold.set_touch_only(True)
        if capture is None:
            self.hold.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        else:
            self.hold.set_propagation_phase(Gtk.PropagationPhase.NONE)
            view.connect("map", self._watch_editor)
            view.connect("unmap", self._watch_editor)
        self.hold.connect("pressed", self.pressed)
        self.hold.connect("update", self.extend)
        self.hold.connect("end", self.clear)
        self.hold.connect("cancel", self.clear)
        view.connect("unmap", self.clear)

    def _watch_editor(self, view):
        phase = Gtk.PropagationPhase.CAPTURE if view.get_mapped() else Gtk.PropagationPhase.NONE
        self.hold.set_propagation_phase(phase)

    def clear(self, *_):
        self.anchor = None

    def position(self, x, y):
        if self.capture is not self.view:
            x, y = self.capture.translate_coordinates(self.view, round(x), round(y))
        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, round(x), round(y))
        inside, at, _ = self.view.get_iter_at_position(bx, by)
        return inside, at

    def pressed(self, gesture, x, y):
        if self.capture is not self.view:
            event = gesture.get_last_event(gesture.get_current_sequence())
            if not self.view.get_mapped() or not event or Gtk.get_event_widget(event) != self.view:
                return
        inside, at = self.position(x, y)
        if not inside or at.is_end() or at.get_char().isspace():
            return
        if not gesture.set_state(Gtk.EventSequenceState.CLAIMED):
            return
        buf = self.view.get_buffer()
        left, right = _word_range(at)
        self.anchor = buf, left, right
        self.last_range = right, left
        buf.select_range(buf.get_iter_at_offset(right), buf.get_iter_at_offset(left))

    def extend(self, gesture, sequence):
        if self.anchor is None:
            return
        buf, left, right = self.anchor
        ok, x, y = gesture.get_point(sequence)
        if not ok or buf != self.view.get_buffer():
            return
        _, at = self.position(x, y)
        start, end = _word_range(at)
        caret, bound = (start, right) if start < left else (max(right, end), left)
        # Mark changes refresh the formatting toolbar. Skip repeated samples
        # inside the same word, especially for a large mixed-style selection.
        if self.last_range != (caret, bound):
            self.last_range = caret, bound
            buf.select_range(buf.get_iter_at_offset(caret), buf.get_iter_at_offset(bound))


class InlineTextControls:
    _compact_css = None

    def __init__(self, parent, on_change, on_finish, local_icon):
        self.parent = parent
        self.on_change = on_change
        self.on_finish = on_finish
        self.item = None
        self.editing = False
        self.scale = 1
        self.color_dialog = None
        self._busy = False
        self._inserting = False
        self._typing = {}
        self._saved_target = None
        self._color_target = None
        self._tags = {}
        self._styles = {}
        self.view = Gtk.TextView()
        self.touch_selection = TouchSelection(self.view)
        self.view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.view.set_accepts_tab(False)
        self.view.get_accessible().set_name("Text box")
        self.view.get_style_context().add_class("inline-text-view")
        self.view_css = Gtk.CssProvider()
        self.view.get_style_context().add_provider(self.view_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        context = self.view.get_pango_context()
        context.set_round_glyph_positions(False)
        options = cairo.FontOptions()
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        PangoCairo.context_set_font_options(context, options)
        self.buffer = self.view.get_buffer()
        # Internal GTK clipboard transfers replay tags in priority order. This
        # first tag clears destination styling before the source tags arrive.
        self._source_text = self.buffer.create_tag()
        self.buffer.connect("apply-tag", self._copied_style)
        self.buffer.connect("paste-done", self._paste_done)
        self.buffer.connect("mark-set", self._mark_set)
        self.buffer.connect("insert-text", self._before_insert)
        self.buffer.connect_after("insert-text", self._after_insert)
        self.buffer.connect("delete-range", self._before_delete)
        self.buffer.connect_after("delete-range", self._after_delete)
        self.view.connect("focus-out-event", self._leave_view)
        self.view.connect("focus-in-event", self._enter_view)
        self.view.connect("key-press-event", self._key_press)

        self.toolbar = Gtk.Box(spacing=3)
        self.toolbar.get_style_context().add_class("inline-text-tools")
        if self._compact_css is None:
            provider = Gtk.CssProvider()
            provider.load_from_data(b"""
                .inline-text-tools button { min-width: 22px; min-height: 22px; padding: 0; }
                .inline-text-tools .format-letter { font-family: sans-serif; font-size: 13px; }
                .inline-text-tools spinbutton, .inline-text-tools spinbutton entry { min-height: 20px; }
                .inline-text-tools spinbutton entry { min-width: 3em; padding: 0 2px; }
            """)
            Gtk.StyleContext.add_provider_for_screen(parent.get_screen(), provider,
                                                    Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
            InlineTextControls._compact_css = provider
        self.toolbar.get_accessible().set_name("Text formatting")
        self.size_spin = Gtk.SpinButton.new_with_range(6, 240, 1)
        self.size_spin.set_numeric(True)
        self.size_spin.set_input_purpose(Gtk.InputPurpose.DIGITS)
        self.size_spin.set_update_policy(Gtk.SpinButtonUpdatePolicy.IF_VALID)
        self.size_spin.connect_after("activate", self._size_done)
        self.size_spin.set_width_chars(3)
        self.size_spin.set_max_width_chars(3)
        label_control(self.size_spin, "Font size in pixels")
        self.size_spin.connect("value-changed", lambda spin: self._format("size", spin.get_value_as_int()))
        styles = Gtk.Box(spacing=1)
        paragraph = Gtk.Box(spacing=1)
        self.groups = self.size_spin, styles, paragraph
        for group in self.groups:
            self.toolbar.add(group)
        self._toggles = {}
        for field, title, glyph in (("bold", "Bold", "<b>B</b>"), ("italic", "Italic", "<i>I</i>"),
                                    ("underline", "Underline", "<u>U</u>")):
            control = Gtk.ToggleButton()
            letter = Gtk.Label()
            letter.get_style_context().add_class("format-letter")
            letter.set_markup(glyph)
            control.add(letter)
            label_control(control, title)
            control.set_tooltip_text(f"{title} (Ctrl+{title[0]})")
            control.connect("toggled", lambda button, name: self._format(name, button.get_active()), field)
            self._toggles[field] = control
            self._append(styles, control)
        self.bold_button = self._toggles["bold"]
        self.italic_button = self._toggles["italic"]
        self.underline_button = self._toggles["underline"]

        self.color_button = Gtk.Button()
        label_control(self.color_button, "Text color")
        self._chip_color = rgba("#000000")
        self._chip = swatch_chip(lambda: self._chip_color)
        self.color_button.add(self._chip)
        self.color_button.connect("clicked", self._choose_color)
        self._append(styles, self.color_button)
        self.link_button = Gtk.Button()
        self.link_button.set_image(local_icon("link"))
        self.link_button.set_focus_on_click(False)
        label_control(self.link_button, "Link")
        self.link_button.connect("clicked", self._choose_link)
        styles.add(self.link_button)
        # Anchor to the toolbar so the field stays visible when More closes.
        self.link_popup = Gtk.Popover.new(self.toolbar)
        self.link_popup.connect("closed", self._link_closed)
        self._link_touches = parent.keyboard.watch(self.link_popup)
        self._link_target = None
        row = Gtk.Box(spacing=4, margin=5)
        self.link_entry = Gtk.Entry(placeholder_text="https://…", width_chars=23)
        self.link_entry.set_input_purpose(Gtk.InputPurpose.URL)
        self.link_entry.get_accessible().set_name("Link address")
        self.link_apply = icon_button("object-select-symbolic", "Apply")
        self.link_remove = icon_button("user-trash-symbolic", "Remove link")
        self.link_entry.connect("changed", self._validate_link)
        self.link_entry.connect("activate", self._apply_link)
        self.link_apply.connect("clicked", self._apply_link)
        self.link_remove.connect("clicked", self._apply_link, True)
        for control in (self.link_entry, self.link_remove, self.link_apply):
            row.add(control)
        self.link_popup.add(row)
        row.show_all()

        model = Gtk.ListStore(str, str)
        for align in ALIGNMENTS:
            model.append((align, f"format-justify-{align}-symbolic"))
        self.align_combo = Gtk.ComboBox.new_with_model(model)
        self.align_combo.set_id_column(0)
        icon = Gtk.CellRendererPixbuf()
        self.align_combo.pack_start(icon, False)
        self.align_combo.add_attribute(icon, "icon-name", 1)
        label_control(self.align_combo, "Text alignment")
        self.align_combo.connect("changed", self._align)
        paragraph.add(self.align_combo)
        self.bullet_button = icon_button("view-list-bullet-symbolic", "Bulleted list")
        self.number_button = icon_button("view-list-ordered-symbolic", "Numbered list")
        for button, kind in ((self.bullet_button, "bullet"), (self.number_button, "number")):
            button.connect("clicked", self._list, kind)
            self._append(paragraph, button)

        self.more = Gtk.MenuButton()
        self.more.set_image(Gtk.Image.new_from_icon_name("view-more-horizontal-symbolic", Gtk.IconSize.BUTTON))
        self.more.set_focus_on_click(False)
        label_control(self.more, "More text formatting")
        self.toolbar.pack_end(self.more, False, False, 0)
        self.delete = icon_button("user-trash-symbolic", "Delete")
        self.delete.set_focus_on_click(False)
        self.delete.connect("clicked", lambda *_: parent.delete_selected_objects())
        self.delete.set_no_show_all(True)
        self.toolbar.pack_end(self.delete, False, False, 0)
        self.popup = Gtk.Popover.new(self.more)
        self.overflow = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, margin=5)
        self.overflow.get_style_context().add_class("inline-text-tools")
        self.popup.add(self.overflow)
        self.size_touches = [Gtk.GestureMultiPress.new(box) for box in (self.toolbar, self.overflow)]
        for gesture in self.size_touches:
            gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            gesture.connect("pressed", self._touch_size)
        self.overflow.show()
        self.more.set_popover(self.popup)
        self.toolbar.show_all()
        self.more.set_no_show_all(True)
        self.more.hide()

    def _touch_size(self, gesture, count, x, y):
        # Keep native +/- repeat and mouse editing. A finger on the digits
        # should never start GTK's swipe-to-change or text selection drag.
        spin = self.size_spin
        event = gesture.get_last_event(gesture.get_current_sequence())
        if not event or Gtk.get_event_widget(event) != spin or not finger_gesture(gesture):
            return
        x, y = gesture.get_widget().translate_coordinates(spin, round(x), round(y))
        area = spin.get_text_area()
        if not area.x <= x < area.x + area.width:
            return
        if not gesture.set_state(Gtk.EventSequenceState.CLAIMED):
            return
        spin.grab_focus()
        spin.select_region(0, -1)
        w = self.parent
        if w.prefs.touch_keyboard and not w.keyboard.manual and not w.numpad.manual:
            w.numpad.show(spin, *spin.translate_coordinates(w, round(x), round(y)))

    def _size_done(self, spin):
        self.more.set_active(False)
        (self.view if self.editing else self.parent.board).grab_focus()

    def _append(self, group, button):
        button.set_focus_on_click(False)
        button.connect_after("clicked", lambda *_: self.more.set_active(False))
        group.add(button)

    def fit_toolbar(self, width):
        # Move whole groups, retaining their values, callbacks and shortcuts.
        gap = self.toolbar.get_spacing()
        widths = [group.get_preferred_width().natural_width for group in self.groups]
        room = width - 4  # Frame padding and border.
        if self.delete.get_visible():
            room -= self.delete.get_preferred_width()[1] + gap
        count = len(widths)
        if sum(widths) + gap * (count - 1) > room:
            room -= self.more.get_size_request().width
            while count and sum(widths[:count]) + gap * count > room:
                count -= 1
        if count == len(self.toolbar.get_children()) - 2:
            return
        focused = self.toolbar.get_focus_child()
        self.more.set_active(False)
        for index, group in enumerate(self.groups):
            box = self.toolbar if index < count else self.overflow
            if group.get_parent() != box:
                group.get_parent().remove(group)
                box.add(group)
                box.reorder_child(group, index if index < count else index - count)
        self.more.set_visible(count < len(widths))
        if focused and self.editing and (focused.get_parent() != self.toolbar or not focused.get_visible()):
            self.view.grab_focus()

    def toggle_style(self, name):
        button = self._toggles[name]
        button.set_active(not button.get_active())

    def load(self, item, editing, scale, initial_style=None):
        self.link_popup.popdown()
        if self.color_dialog is not None:
            self.color_dialog.destroy()
        self._busy = True
        self.item, self.editing = item, editing
        # The shared selection strip provides Delete outside text editing.
        self.delete.set_visible(editing)
        self._saved_target = None
        self.set_scale(scale)
        self.buffer.set_text(item.text)
        self.buffer.apply_tag(self._source_text, *self.buffer.get_bounds())
        for span in item.spans:
            start = self.buffer.get_iter_at_offset(span.start)
            end = self.buffer.get_iter_at_offset(span.end)
            for field in ("bold", "italic", "underline", "color", "size", "link"):
                value = getattr(span, field)
                if value and (value != getattr(item, field, None) or (field == "color" and span.link)):
                    self.buffer.apply_tag(self._tag(field, value), start, end)
        self.buffer.place_cursor(self.buffer.get_end_iter())
        self.view.set_justification(ALIGNMENTS[item.align])
        self.view.set_editable(editing)
        self.view.set_cursor_visible(editing)
        self._busy = False
        if initial_style is not None:
            self._typing = initial_style
        self._refresh(keep_typing=initial_style is not None)

    def apply_box_transform(self, item, scale):
        # Reflow needs only new box geometry. A corner also scales rich-text runs.
        factor = item.size / self.item.size
        if factor == 1:
            self.item = item
            return
        insert, bound, typing = self._saved_target or self._target()
        if "size" in typing:
            typing = dict(typing, size=typing["size"] * factor)
        self.load(item, True, scale)
        self._restore_target((insert, bound, typing))

    def set_scale(self, scale):
        self.scale = scale
        if self.item is None:
            return
        size = max(.1, self.item.size * scale)
        color = rgba(self.item.color).to_string()
        self.view_css.load_from_data(f"""
            .inline-text-view, .inline-text-view text {{
                background-image: none; background-color: transparent; color: {color};
                caret-color: {color}; padding: 0; margin: 0; border: 0;
                font-family: "JetBrains Mono", "JetBrainsMono Nerd Font", monospace;
                font-size: {size:.4f}px; font-weight: normal; font-style: normal;
            }}
        """.encode())
        for (field, value), tag in self._tags.items():
            if field == "size":
                self._scale_tag(tag, value)

    def _scale_tag(self, tag, value):
        desc = Pango.FontDescription()
        desc.set_absolute_size(max(1, round(value * self.scale * Pango.SCALE)))
        tag.set_property("font-desc", desc)

    def _tag(self, field, value):
        key = (field, value)
        if key not in self._tags:
            tag = self.buffer.create_tag()
            if field == "size":
                self._scale_tag(tag, value)
            elif field == "color":
                tag.set_property("foreground-rgba", rgba(value))
            elif field == "bold":
                tag.set_property("weight", Pango.Weight.BOLD)
            elif field == "italic":
                tag.set_property("style", Pango.Style.ITALIC)
            elif field == "underline":
                tag.set_property("underline", Pango.Underline.SINGLE)
            elif field == "link":
                # Explicit color overrides the link default in either edit order.
                tag.set_priority(1)
                tag.set_property("foreground-rgba", rgba("#247bc4"))
                tag.set_property("underline", Pango.Underline.SINGLE)
            self._tags[key] = tag
            self._styles[tag] = key
        return self._tags[key]

    def _style_at(self, where):
        return dict(self._styles[tag] for tag in where.get_tags() if tag in self._styles)

    def _runs(self, start, end):
        at = start.copy()
        while at.compare(end) < 0:
            style = self._style_at(at)
            boundary = at.copy()
            boundary.forward_to_tag_toggle(None)
            if boundary.compare(end) > 0:
                boundary = end.copy()
            yield at.get_offset(), boundary.get_offset(), style
            at = boundary

    def draft(self):
        start, end = self.buffer.get_bounds()
        spans = []
        for a, b, style in self._runs(start, end):
            style = {k: v for k, v in style.items()
                     if v != getattr(self.item, k, None) or (k == "color" and style.get("link"))}
            if style:
                spans.append(Span(a, b, **style))
        return replace(self.item, text=self.buffer.get_text(start, end, True), spans=tuple(spans))

    def _range(self):
        if not self.editing:
            return self.buffer.get_bounds()
        if self._saved_target is not None:
            a, b, _ = self._saved_target
            if a != b:
                return tuple(self.buffer.get_iter_at_offset(n) for n in sorted((a, b)))
            return ()
        return self.buffer.get_selection_bounds()

    def _target(self):
        insert = self.buffer.get_iter_at_mark(self.buffer.get_insert()).get_offset()
        bound = self.buffer.get_iter_at_mark(self.buffer.get_selection_bound()).get_offset()
        return insert, bound, dict(self._typing)

    def _leave_view(self, *_):
        if self.editing and self._saved_target is None:
            self._saved_target = self._target()
        return False

    def _enter_view(self, *_):
        if self._saved_target is not None and self.color_dialog is None:
            self._restore_target(self._saved_target)
        return False

    def _restore_target(self, target):
        self._saved_target = None
        insert, bound, typing = target
        self.buffer.select_range(self.buffer.get_iter_at_offset(insert), self.buffer.get_iter_at_offset(bound))
        self._typing = dict(typing)
        self._refresh(keep_typing=True)

    def _refresh(self, keep_typing=False):
        if self._busy or self.item is None:
            return
        self._busy = True
        bounds = self._range()
        if bounds and not bounds[0].equal(bounds[1]):
            runs = self._runs(*bounds)
            first = next(runs)[2]
            style = dict(first)
            for _, _, other in runs:
                for field in self._toggles:
                    if not other.get(field):
                        style.pop(field, None)
            self._typing = dict(first)
        else:
            if not keep_typing:
                at = self.buffer.get_iter_at_mark(self.buffer.get_insert())
                if not at.starts_line():
                    at.backward_char()
                self._typing = self._style_at(at)
            style = self._typing
        for field, button in self._toggles.items():
            button.set_active(bool(style.get(field)))
        self.link_button.set_sensitive(self.buffer.get_char_count() > 0)
        self.size_spin.set_value(style.get("size", self.item.size))
        color = style.get("color", "#247bc4" if style.get("link") else self.item.color)
        self._chip_color = rgba(color)
        self.color_button.set_tooltip_text(f"Text color ({color})")
        self._chip.queue_draw()
        self.align_combo.set_active_id(self.item.align)
        self._busy = False

    def _mark_set(self, buffer, where, mark):
        if self._saved_target is None and not self._inserting and mark in (buffer.get_insert(), buffer.get_selection_bound()):
            self._refresh()

    def _apply_field(self, field, value, start, end):
        for (name, _), tag in self._tags.items():
            if name == field:
                self.buffer.remove_tag(tag, start, end)
        if value:
            self.buffer.apply_tag(self._tag(field, value), start, end)

    def _format(self, field, value):
        if self._busy or self.item is None:
            return
        self.parent.remember_option("text_" + field, value)
        self._busy = True
        bounds = self._range()
        if not self.editing and field in ("size", "color"):
            self.item = replace(self.item, **{field: value})
            self.set_scale(self.scale)
        if field != "color" and value == getattr(self.item, field, None):
            value = None
        if bounds:
            self._apply_field(field, value, *bounds)
        if value:
            self._typing[field] = value
        else:
            self._typing.pop(field, None)
        if self._saved_target is not None:
            self._saved_target = (*self._saved_target[:2], dict(self._typing))
        self._busy = False
        self._refresh(keep_typing=True)
        self.on_change()

    def _before_insert(self, buffer, at, text, length):
        if not self._busy:
            self._inserting = True
            self._insert_style = dict(self._typing)

    def _after_insert(self, buffer, end, text, length):
        if self._busy:
            return
        start = buffer.get_iter_at_offset(end.get_offset() - len(text))
        for tag in self._styles:
            buffer.remove_tag(tag, start, end)
        buffer.apply_tag(self._source_text, start, end)
        for field, value in self._insert_style.items():
            buffer.apply_tag(self._tag(field, value), start, end)
        self._typing = self._insert_style
        self._inserting = False
        self._refresh(keep_typing=True)
        self.on_change()

    def _copied_style(self, buffer, tag, start, end):
        if tag == self._source_text and not self._busy and not self._inserting:
            for old in self._styles:
                buffer.remove_tag(old, start, end)

    def _paste_done(self, *_):
        if not self._busy:
            self._refresh()
            self.on_change()

    def _before_delete(self, buffer, start, end):
        self._deleted_style = self._style_at(start) if buffer.get_has_selection() else None

    def _after_delete(self, *_):
        if not self._busy:
            if self._deleted_style is not None:
                self._typing = self._deleted_style
            self._refresh(keep_typing=self._deleted_style is not None)
            self.on_change()

    def _link_bounds(self):
        # A selection wins. A caret on an existing link edits its entire
        # address, even across differently formatted runs.
        bounds = self._range()
        if bounds:
            return bounds
        at = self.buffer.get_iter_at_offset((self._saved_target or self._target())[0])
        for tag in at.get_tags():
            if self._styles.get(tag, (None,))[0] == "link":
                start, end = at.copy(), at.copy()
                if not start.starts_tag(tag):
                    start.backward_to_tag_toggle(tag)
                end.forward_to_tag_toggle(tag)
                return start, end
        return self.buffer.get_bounds()

    def _choose_link(self, *_):
        if not self.item or not self.buffer.get_char_count():
            return
        start, end = self._link_bounds()
        urls = {style.get("link") for _, _, style in self._runs(start, end)}
        self._link_target = (start.get_offset(), end.get_offset())
        self.more.set_active(False)
        self.link_remove.set_sensitive(any(urls))
        existing = urls.pop() if len(urls) == 1 else None
        self.link_entry.set_text(existing or "")
        self._validate_link()
        self.link_popup.popup()
        self.link_entry.grab_focus()
        self.link_entry.select_region(0, -1)

    def _validate_link(self, *_):
        text = self.link_entry.get_text()
        valid = bool(safe_url(text))
        self.link_apply.set_sensitive(valid)
        self.link_entry.set_tooltip_text(None if valid else "Use https:// or http://")

    def _apply_link(self, _, remove=False):
        url = None if remove else safe_url(self.link_entry.get_text())
        if self._link_target is None or (not remove and not url):
            return
        start, end = (self.buffer.get_iter_at_offset(n) for n in self._link_target)
        self._apply_field("link", url, start, end)
        self.link_popup.popdown()
        self._refresh()
        self.on_change()

    def _link_closed(self, *_):
        self._link_target = None
        if self.editing and self.view.get_mapped():
            self.view.grab_focus()

    def _choose_color(self, *_):
        if self.item is None:
            return
        if self.color_dialog is None:
            self._color_target = self._saved_target or self._target()
            self.color_dialog = choose_color(self.parent, self._chip_color, self._color_picked)
            self.color_dialog.set_title("Text color")
            self.color_dialog.connect("destroy", self._color_closed)
        elif self.color_dialog.get_visible():
            self.color_dialog.present()

    def _color_picked(self, color):
        if self.editing and self._color_target is not None:
            self._saved_target = self._color_target
        self._format("color", color_hex(color))

    def _color_closed(self, *_):
        self.color_dialog = None
        if self.editing and self._color_target is not None:
            self._restore_target(self._saved_target or self._color_target)
        self._color_target = None

    def _align(self, combo):
        if not self._busy and self.item and combo.get_active_id():
            self.parent.remember_option("text_align", combo.get_active_id())
            self.item = replace(self.item, align=combo.get_active_id())
            self.view.set_justification(ALIGNMENTS[self.item.align])
            self.more.set_active(False)
            self.on_change()

    def _list(self, button, kind):
        if self._busy or self.item is None:
            return
        # A focused spin button can own the primary selection. Restore the
        # text marks first so GTK moves both ends as we insert list prefixes.
        if self._saved_target is not None:
            self.buffer.select_range(*(self.buffer.get_iter_at_offset(n) for n in self._saved_target[:2]))
        bounds = self._range()
        if bounds:
            start, end = bounds
        else:
            start = end = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        first, last = start.get_line(), end.get_line()
        if last > first and end.starts_line() and self.editing:
            last -= 1
        rows = []
        for line in range(first, last + 1):
            at = self.buffer.get_iter_at_line(line)
            end = at.copy()
            if not end.ends_line():
                end.forward_to_line_end()
            text = self.buffer.get_text(at, end, True)
            match = LIST_PREFIX.match(text)
            indent = len(text) - len(text.lstrip(" \t"))
            previous = match.group(2) if match else ""
            rows.append((at.get_offset() + indent, previous))
        remove = all((p == "• " if kind == "bullet" else bool(p and p != "• ")) for _, p in rows)
        self._busy = True
        self.parent.remember_option("text_list", "none" if remove else kind)
        for i in reversed(range(len(rows))):
            offset, previous = rows[i]
            at = self.buffer.get_iter_at_offset(offset)
            if previous:
                self.buffer.delete(at, self.buffer.get_iter_at_offset(offset + len(previous)))
            if not remove:
                prefix = "• " if kind == "bullet" else f"{i + 1}. "
                self.buffer.insert(at, prefix)
        self._busy = False
        if self._saved_target is not None:
            self._saved_target = self._target()
        self._refresh()
        self.on_change()

    def _list_enter(self):
        if self.buffer.get_has_selection():
            return False
        caret = self.buffer.get_iter_at_mark(self.buffer.get_insert())
        start = self.buffer.get_iter_at_line(caret.get_line())
        end = caret.copy()
        if not end.ends_line():
            end.forward_to_line_end()
        line = self.buffer.get_text(start, end, True)
        match = LIST_PREFIX.match(line)
        if not match or caret.get_line_offset() < match.end():
            return False
        if not line[match.end():].strip():
            self.parent.remember_option("text_list", "none")
            self.buffer.delete(start, end)
        else:
            number = match.group(3)
            prefix = f"{int(number) + 1}. " if number else "• "
            self.buffer.insert_at_cursor("\n" + match.group(1) + prefix)
        return True

    def _key_press(self, _, event):
        modifiers = event.state & Gtk.accelerator_get_default_mod_mask()
        enter = event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)
        if event.keyval == Gdk.KEY_Escape or (enter and modifiers == Gdk.ModifierType.CONTROL_MASK):
            self.on_finish()
            return True
        field = self.parent.shortcuts.lookup(event)
        if (field in ("bold", "italic", "underline")
                and (modifiers & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK)
                     or not Gdk.keyval_to_unicode(event.keyval))):
            self.toggle_style(field)
            return True
        return enter and not modifiers and self._list_enter()
