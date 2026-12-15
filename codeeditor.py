"""One lazily constructed GtkSource editor shared by the code blocks on a board."""
from dataclasses import replace
from functools import lru_cache
from math import ceil
import re

import cairo
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from codeitem import (MAX_SYNTAX_LINE, SnippetWidths, configure_syntax, effective_theme,
                      source_api)
from pageitems import ItemChange
from texteditor import TouchSelection
from touchkeyboard import is_cursor_handle


# Match GtkTextBuffer paragraph separators, including CRLF from Windows.
LINE_BREAK = re.compile(r"\r\n|[\r\n\u2029]")


def line_length(at):
    end = at.copy()
    if not end.ends_line():
        end.forward_to_line_end()
    return end.get_line_offset()


@lru_cache(maxsize=1)
def source_view_type(source):
    # GtkSourceView 4 has native brackets, numbering and indent/unindent commands,
    # but no indentation guides. Paint just the visible logical lines in buffer
    # coordinates, using GTK's actual line positions and tab stops.
    class CodeView(source.View):
        show_guides = False
        dark = False

        def do_draw_layer(self, layer, cr):
            source.View.do_draw_layer(self, layer, cr)
            if layer != Gtk.TextViewLayer.ABOVE_TEXT or not self.show_guides:
                return
            visible = self.get_visible_rect()
            line, _ = self.get_line_at_y(visible.y)
            step = self.get_tab_width()
            char_width = self.create_pango_layout(" ").get_size()[0] / Pango.SCALE
            if char_width <= 0:
                return
            cr.save()
            cr.set_source_rgba(*((1, 1, 1) if self.dark else (0, 0, 0)), .19)
            cr.set_line_width(1)
            while True:
                top, height = self.get_line_yrange(line)
                if top >= visible.y + visible.height:
                    break
                pos = self.get_iter_location(line)
                limit = max(0, ceil((visible.x + visible.width - pos.x) / char_width)) + step
                it, columns = line.copy(), 0
                while not it.ends_line() and columns < limit:
                    ch = it.get_char()
                    if ch == "\t":
                        columns += step - columns % step
                    elif ch == " ":
                        columns += 1
                    else:
                        break
                    if not it.forward_char():
                        break
                for column in range(0, columns - step + 1, step):
                    x = round(pos.x + column * char_width) + .5
                    if x >= visible.x:
                        cr.move_to(x, top)
                        cr.line_to(x, top + height)
                if not line.forward_line():
                    break
            cr.stroke()
            cr.restore()

    return CodeView


class CodeEditor:
    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.overlay = window.overlay
        self.completion = None
        self.original = self.draft = None
        self.view = self.scroll = self.buffer = None
        self.rect = None
        self.scale = None
        self.page = None
        self.language = None
        self.restore_syntax = 0
        self.new = False
        self.resize_idle = self.caret_idle = 0

    @property
    def active(self):
        return self.original is not None

    def _create(self, source):
        from codecompletion import CodeCompletion
        self.view = source_view_type(source)()
        self.touch_selection = TouchSelection(self.view, self.overlay)
        self.completion = CodeCompletion(self.view)
        self.view.set_monospace(True)
        context = self.view.get_pango_context()
        context.set_round_glyph_positions(False)
        options = cairo.FontOptions()
        options.set_hint_metrics(cairo.HINT_METRICS_OFF)
        PangoCairo.context_set_font_options(context, options)
        self.view.set_auto_indent(True)
        self.view.set_indent_on_tab(True)
        self.view.set_accepts_tab(True)
        self.view.set_insert_spaces_instead_of_tabs(True)
        self.view.get_accessible().set_name("Edit code")
        self.view.connect("key-press-event", self._key_press)
        self.view.connect("size-allocate", self._queue_resize)
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_no_show_all(True)
        self.scroll.add(self.view)
        self.view.show()
        self.overlay.add_overlay(self.scroll)
        self.overlay.connect("get-child-position", self._position)
        self.board.connect("size-allocate", lambda *_: self.reposition())
        self.window.connect("destroy", self._destroyed)
        self.outside_press = Gtk.GestureMultiPress.new(self.window)
        self.outside_press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.outside_press.connect("pressed", self._outside)

    def _key_press(self, view, event):
        if not self.active:
            return False
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        if event.keyval == Gdk.KEY_Escape and self.completion.visible:
            self.completion.popup.hide()
            return True
        if event.keyval == Gdk.KEY_Escape or (ctrl and event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)):
            self.finish(focus=True)
            return True
        return self.typing.handle(event, self.draft.language, self.draft.indent_width)

    def _outside(self, gesture, count, x, y):
        if not self.active:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        # GTK parents touch selection handles directly to the window.
        if self.window.keyboard.owns(target) or is_cursor_handle(target):
            return
        if target is None:
            return
        # Popovers and combo menus may own separate GTK windows.
        while target:
            if target in (self.scroll, self.window.selection_strip):
                return
            if isinstance(target, Gtk.Popover):
                target = target.get_relative_to()
            elif isinstance(target, Gtk.Menu):
                target = target.get_attach_widget()
            else:
                target = target.get_parent()
        self.finish()

    def open(self, item, new=False, point=None):
        if self.window.importing or not self.window.pages or self.window.pending_page:
            return False
        source = source_api()
        if source is None:
            self.window.message("Code editing needs GtkSourceView 4. On Arch install gtksourceview4; "
                                "on Debian or Ubuntu install gir1.2-gtksource-4.", seconds=8)
            return False
        if self.view is None:
            self._create(source)
        self.finish()
        if not new and self.board.selected_objects != {item}:
            self.board._selection.select((item,))
        self.original = self.draft = item
        self.new = new
        self.page = self.window.pages[self.window.index]
        self.scale = None
        buf = source.Buffer()
        self.language = (source.LanguageManager.get_default().get_language(item.language)
                         if item.language != "plain" else None)
        buf.set_language(self.language)
        buf.set_highlight_syntax(item.language != "plain")
        buf.set_highlight_matching_brackets(True)
        configure_syntax(buf, item.theme, editing=True)
        buf.connect("insert-text", self._before_insert)
        buf.connect("delete-range", self._before_delete)
        buf.begin_not_undoable_action()
        buf.set_text(item.text)
        buf.end_not_undoable_action()
        location = self.board.code_edit_location(item, point)
        caret = buf.get_iter_at_line_offset(*location) if location else buf.get_end_iter()
        buf.place_cursor(caret)
        from codetyping import SnippetTyping
        self.typing = SnippetTyping(buf)
        self.buffer = buf
        self.widths = SnippetWidths(item.text, item.indent_width)
        self.width = self.widths.fit(item) if new else item.width
        self.view.set_buffer(buf)
        self.completion.configure(item.language)
        self._configure_view(item)
        buf.connect("changed", self._text_changed)
        self.scroll.show()
        self.reposition()
        self.window.update_selection_controls()
        self.board.queue_draw()
        self.view.grab_focus()
        if point is not None and location is None:
            def place_caret():
                self.caret_idle = 0
                if self.active and self.original is item:
                    at = self.board.translate_coordinates(self.view, round(point[0]), round(point[1]))
                    if at:
                        bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, *at)
                        _, it = self.view.get_iter_at_location(bx, by)
                        self.buffer.place_cursor(it)
                return GLib.SOURCE_REMOVE
            self.caret_idle = GLib.idle_add(place_caret)
        self._queue_resize()
        return True

    def _configure_view(self, item):
        self.view.show_guides = item.guides
        self.view.dark = effective_theme(item.theme) == "dark"
        self.view.set_tab_width(item.indent_width)
        self.view.set_indent_width(item.indent_width)
        self.view.set_show_line_numbers(item.line_numbers)
        self.view.set_wrap_mode(Gtk.WrapMode.CHAR if item.wrap else Gtk.WrapMode.NONE)
        self.scroll.set_policy(Gtk.PolicyType.NEVER if item.wrap else Gtk.PolicyType.AUTOMATIC,
                               Gtk.PolicyType.AUTOMATIC)

    def style(self, **changes):
        self.window.files.changed()
        self.draft = replace(self.draft, **changes)
        item = self.draft
        if "language" in changes:
            source = source_api()
            self.language = source.LanguageManager.get_default().get_language(item.language)
            self.buffer.remove_tag(self.typing.generated, *self.buffer.get_bounds())
            self.completion.configure(item.language)
            self.buffer.set_language(None)
            self.buffer.set_highlight_syntax(self.language is not None)
            self.buffer.set_highlight_matching_brackets(False)
            if self.restore_syntax:
                GLib.source_remove(self.restore_syntax)
                self.restore_syntax = 0
            if self.language:
                self._maybe_restore_language()
        if "theme" in changes:
            configure_syntax(self.buffer, item.theme)
        if "indent_width" in changes:
            self.widths = SnippetWidths(self.buffer.get_text(*self.buffer.get_bounds(), True), item.indent_width)
        if changes.keys() & {"indent_width", "size", "line_numbers", "wrap"}:
            self.width = self.widths.fit(item)
        self._configure_view(item)
        self.scale = None
        self.reposition()
        self.view.queue_draw()
        self.window.update_selection_controls()

    def _suspend_language(self, buf):
        # Native lexers can monopolize the UI on minified, token-dense lines.
        # Keep the source editable and give GTK a plain buffer for that case.
        if buf.get_language():
            buf.set_language(None)
            buf.set_highlight_matching_brackets(False)
            self.window.message(f"A line exceeds {MAX_SYNTAX_LINE:,} characters. Split it to resume highlighting.")

    def _before_insert(self, buf, at, text, _length):
        if buf is self.buffer:
            self.widths.before_edit(at, at)
        if not buf.get_language():
            if LINE_BREAK.search(text):
                self._queue_restore()
            return
        # get_chars_in_line includes the terminator. Only measure the actual
        # end of the line when an edit could reach the limit.
        if at.get_chars_in_line() + len(text) <= MAX_SYNTAX_LINE:
            return
        lines = LINE_BREAK.split(text)
        prefix = at.get_line_offset()
        suffix = line_length(at) - prefix
        first = len(lines[0]) + prefix
        last = (first if len(lines) == 1 else len(lines[-1])) + suffix
        if max(first, last) > MAX_SYNTAX_LINE or any(len(line) > MAX_SYNTAX_LINE for line in lines[1:-1]):
            self._suspend_language(buf)

    def _before_delete(self, buf, start, end):
        if buf is self.buffer:
            self.widths.before_edit(start, end)
        if not buf.get_language():
            self._queue_restore()
        elif start.get_line() != end.get_line():
            joined = start.get_line_offset() + line_length(end) - end.get_line_offset()
            if joined > MAX_SYNTAX_LINE:
                self._suspend_language(buf)

    def _queue_restore(self):
        if not self.language:
            return
        if self.restore_syntax:
            GLib.source_remove(self.restore_syntax)
        self.restore_syntax = GLib.timeout_add(250, self._maybe_restore_language)

    def _maybe_restore_language(self):
        self.restore_syntax = 0
        if self.active and self.language:
            text = self.buffer.get_text(*self.buffer.get_bounds(), True)
            if all(len(line) <= MAX_SYNTAX_LINE for line in LINE_BREAK.split(text)):
                self.buffer.set_language(self.language)
                self.buffer.set_highlight_matching_brackets(True)
        return GLib.SOURCE_REMOVE

    def _text_changed(self, buf):
        self.window.files.changed()
        self.widths.changed(buf)
        self.width = self.widths.fit(self.draft)
        self._queue_resize()

    def _queue_resize(self, *_):
        if self.active and not self.resize_idle:
            self.resize_idle = GLib.idle_add(self._resize)

    def _resize(self):
        self.resize_idle = 0
        self.reposition()
        if self.active and self.view.get_mapped():
            # Scroll immediately on paste. An animated scroll to a text mark can
            # retain a GTK frame-clock callback after this overlay is dismissed.
            caret = self.view.get_iter_location(self.buffer.get_iter_at_mark(self.buffer.get_insert()))
            visible = self.view.get_visible_rect()
            for adjustment, start, extent, point, size in (
                    (self.scroll.get_vadjustment(), visible.y, visible.height, caret.y, caret.height),
                    (self.scroll.get_hadjustment(), visible.x, visible.width, caret.x, caret.width)):
                shift = min(0, point - start) if point < start else max(0, point + size - start - extent)
                if shift:
                    adjustment.set_value(adjustment.get_value() + shift)
        return GLib.SOURCE_REMOVE

    def move_from(self, original, dx, dy):
        geometry = self.board._geometry()
        pos = (original.pos[0] + dx/geometry[2], original.pos[1] + dy/geometry[3])
        pos = original.clamp(pos, geometry)
        self.draft = original if pos == original.pos else replace(original, pos=pos)
        self.reposition()

    def reposition(self):
        if not self.active or self.window.closed or self.board._page is None:
            return
        item = self.draft
        geometry = self.board._geometry()
        ox, oy, pw, ph = geometry
        factor = pw / item.fit_width
        x, y = ox + item.pos[0]*pw, oy + item.pos[1]*ph
        width = self.width * factor
        if factor != self.scale:
            self.scale = factor
            font = Pango.FontDescription("monospace")
            font.set_absolute_size(item.size * factor * Pango.SCALE)
            self.view.override_font(font)
            # GTK may still report the previous theme's font until its next
            # layout pass. Measure the requested font once per scale change.
            layout = self.view.create_pango_layout("Mg")
            layout.set_font_description(font)
            self.row_height = max(1, layout.get_pixel_size()[1])
            padding = max(1, round(8 * factor))
            self.view.set_left_margin(padding)
            self.view.set_right_margin(padding)
            self.view.set_top_margin(padding)
            self.view.set_bottom_margin(padding)
        # A long paste caps at the visible page. GTK owns scrolling and caret
        # placement within the cap, so the board never pans to the last line.
        vw, vh = self.board._size()
        right = min(vw, ox + pw)
        bottom = min(vh, oy + ph, y + item.viewport_height(geometry) * factor)
        left, top = max(0, x), max(0, y)
        max_height = max(1, bottom - top)
        natural = max_height
        if not item.height_is_fixed:
            padding = self.view.get_top_margin()
            natural = self.row_height * self.buffer.get_line_count() + 2 * padding
            if item.wrap and natural < max_height and self.view.get_realized():
                last_y, last_height = self.view.get_line_yrange(self.buffer.get_end_iter())
                natural = max(natural, last_y + last_height + 2 * padding)
        rect = (round(left), round(top), max(1, ceil(min(x + width, right) - left)),
                max(1, ceil(min(natural, max_height))))
        if rect != self.rect:
            self.rect = rect
            self.overlay.queue_allocate()

    def _position(self, overlay, child, allocation):
        if child != self.scroll or self.rect is None:
            return False
        allocation.x, allocation.y, allocation.width, allocation.height = self.rect
        return True

    def _destroyed(self, *_):
        self._cancel_idle()

    def _cancel_idle(self):
        for source in (self.caret_idle, self.resize_idle, self.restore_syntax):
            if source:
                GLib.source_remove(source)
        self.caret_idle = self.resize_idle = self.restore_syntax = 0

    def checkpoint(self):
        """Record pending edits separately from a subsequent pin or move."""
        text = self.buffer.get_text(*self.buffer.get_bounds(), True)
        if self.new or self.draft is not self.original or text != self.original.text:
            before = None if self.new else self.original
            self.original = self.draft = replace(self.draft, text=text, width=self.width)
            self.new = False
            self.board._commit_pointer(ItemChange(before, self.original), (self.original,))
        return self.original

    def finish(self, focus=False):
        if not self.active:
            return None
        before = self.original
        page = self.page
        text = self.buffer.get_text(*self.buffer.get_bounds(), True)
        draft = self.draft
        self.original = self.draft = self.page = self.rect = None
        self._cancel_idle()
        self.completion.clear()
        self.scroll.hide()
        # Drop the editing session's undo history and syntax tags while idle.
        self.view.set_buffer(None)
        self.buffer = self.typing = self.widths = None
        same_page = self.window.pages and self.window.pages[self.window.index] is page
        after = before
        if same_page and (self.new or draft is not before or text != before.text):
            after = replace(draft, text=text, width=self.width)
            self.board._commit_pointer(ItemChange(None if self.new else before, after), (after,))
        self.window.update_selection_controls()
        self.board.queue_draw()
        if focus:
            self.board.grab_focus()
        return after
