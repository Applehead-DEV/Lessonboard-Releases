"""A small grid picker and a single shared cell editor."""

from gi.repository import Gdk, Gtk, Pango

from colorpicker import add_theme_reset, choose_color, color_hex, rgba, swatch_chip
from pageitems import ItemChange
from tableitem import TableItem, LIMIT, MAX_TEXT, MAX_WIDTH
from shortcuts import ARROW_STEPS


class TablePicker(Gtk.Box):
    """One drawing surface for large screens, large step buttons for split view."""
    def __init__(self, choose, back):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        self.choose = choose
        self.label = Gtk.Label()
        self.add(self.label)
        self.rows = self.cols = 0
        self.grid = Gtk.DrawingArea()
        self.grid.set_size_request(44*LIMIT, 44*LIMIT)
        self.grid.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                             Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.grid.connect("button-press-event", self.point)
        self.grid.connect("motion-notify-event", self.point)
        self.grid.connect("button-release-event", self.release)
        self.grid.connect("draw", self.draw_grid)
        self.add(self.grid)
        self.small = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add(self.small)
        for name, dr, dc in (("Columns", 0, 1), ("Rows", 1, 0)):
            row = Gtk.Box(spacing=8)
            self.small.add(row)
            for step, symbol in ((-1, "−"), (1, "+")):
                button = Gtk.Button(label=symbol)
                button.set_size_request(48, 44)
                title = ("Remove " if step < 0 else "Add ") + ("row" if dr else "column")
                button.set_tooltip_text(title)
                button.get_accessible().set_name(title)
                button.connect("clicked", self.adjust, dr*step, dc*step)
                row.add(button)
                if step == -1:
                    row.pack_start(Gtk.Label(label=name), True, True, 0)
        insert = Gtk.Button(label="Insert table")
        insert.set_tooltip_text("Insert table")
        insert.set_size_request(-1, 44)
        insert.connect("clicked", lambda *_: choose(self.rows, self.cols))
        self.small.add(insert)
        cancel = Gtk.Button(label="Cancel")
        cancel.set_tooltip_text("Cancel")
        cancel.set_size_request(-1, 44)
        cancel.connect("clicked", back)
        self.add(cancel)
        self.set_can_focus(True)

    def prepare(self, window):
        compact = window.get_allocated_width() < 500 or window.get_allocated_height() < 530
        self.grid.set_visible(not compact)
        self.small.set_visible(compact)
        self.set_size(window.prefs.table_rows, window.prefs.table_cols)
        self.grab_focus()

    def set_size(self, rows, cols):
        size = tuple(max(1, min(n, LIMIT)) for n in (rows, cols))
        if size == (self.rows, self.cols):
            return
        self.rows, self.cols = size
        self.label.set_text(f"{self.cols} column{'s' if self.cols != 1 else ''} × "
                            f"{self.rows} row{'s' if self.rows != 1 else ''}")
        self.grid.set_tooltip_text(self.label.get_text())
        self.grid.queue_draw()

    def adjust(self, button, dr, dc):
        self.set_size(self.rows+dr, self.cols+dc)

    def point(self, widget, event):
        self.set_size(int(event.y * LIMIT / widget.get_allocated_height()) + 1,
                      int(event.x * LIMIT / widget.get_allocated_width()) + 1)

    def release(self, widget, event):
        if (event.button == 1 and 0 <= event.x < widget.get_allocated_width()
                and 0 <= event.y < widget.get_allocated_height()):
            self.point(widget, event)
            self.choose(self.rows, self.cols)
            return True

    def key(self, key):
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.choose(self.rows, self.cols)
        elif key in ARROW_STEPS:
            dc, dr = ARROW_STEPS[key]
            self.set_size(self.rows + dr, self.cols + dc)
        else:
            return False
        return True

    def draw_grid(self, widget, cr):
        w, h = widget.get_allocated_width()/LIMIT, widget.get_allocated_height()/LIMIT
        for r in range(LIMIT):
            for c in range(LIMIT):
                cr.rectangle(c*w+2, r*h+2, w-4, h-4)
                cr.set_source_rgba(.21, .69, .48, .85 if r < self.rows and c < self.cols else .16)
                cr.fill_preserve()
                cr.set_source_rgba(.28, .62, .49, .75)
                cr.set_line_width(1)
                cr.stroke()
        return True


class CellEditor(Gtk.TextView):
    """One wrapping editor shared by every table, with the project text limit."""
    def __init__(self):
        super().__init__(wrap_mode=Gtk.WrapMode.WORD_CHAR, justification=Gtk.Justification.CENTER,
                         accepts_tab=False, left_margin=4, right_margin=4, top_margin=3, bottom_margin=3)
        self.get_buffer().connect("insert-text", self.limit_text)

    @staticmethod
    def limit_text(buffer, where, text, length):
        clean = text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "")
        clean = clean[:max(0, MAX_TEXT-buffer.get_char_count())]
        if clean != text:
            buffer.stop_emission_by_name("insert-text")
            if clean:
                buffer.insert(where, clean)

    def set_text(self, text):
        self.get_buffer().set_text(text)

    def get_text(self):
        buffer = self.get_buffer()
        return buffer.get_text(*buffer.get_bounds(), True)

    def newline(self):
        buffer = self.get_buffer()
        buffer.delete_selection(True, True)
        buffer.insert_at_cursor("\n")
        self.scroll_mark_onscreen(buffer.get_insert())


def configure_touch_popover(popup):
    """Close immediately when a second finger taps outside a held menu."""
    popup.set_transitions_enabled(False)
    popup.connect("event", _outside_touch)
    anchor = popup.get_relative_to()

    watch = None

    def stop(*_):
        nonlocal watch
        if watch:
            window, handler = watch
            window.disconnect(handler)
            watch = None

    def unmap(button):
        stop()
        if popup.get_visible():
            popup.popdown()

    def watch_press(button, event):
        nonlocal watch
        if event.type == Gdk.EventType.TOUCH_BEGIN and not watch:
            window = button.get_toplevel()
            sequence = event.sequence

            def second_contact(_, other):
                # A cell editor may consume the press but pass the release on.
                if (other.type in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.TOUCH_END)
                        and other.sequence != sequence):
                    stop()
                    # Cancel the pressed GtkButton gesture before its eventual
                    # release can open a menu over the new selection.
                    if button.get_sensitive():
                        button.set_sensitive(False)
                        button.set_sensitive(True)
                return False

            watch = window, window.connect("event", second_contact)
        elif event.type in (Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL):
            stop()
        return False

    def released(button, event):
        # Deselecting the table unmaps More before the first finger lifts.
        if event.type == Gdk.EventType.TOUCH_END and not button.get_mapped():
            unmap(button)

    anchor.connect("unmap", unmap)
    anchor.connect("event", watch_press)
    anchor.connect("event-after", released)


def _outside_touch(popup, event):
    # GTK can ignore a second finger's outside tap while the first holds
    # a control. The modal popover receives the original widget's event.
    if (event.type != Gdk.EventType.TOUCH_BEGIN or not popup.get_mapped()
            or Gtk.grab_get_current() != popup):
        return False
    target = Gtk.get_event_widget(event)
    if (target and target.get_toplevel() == popup.get_toplevel()
            and target.get_ancestor(Gtk.Popover) is None):
        popup.popdown()
        return True
    return False


class TableTool:
    def __init__(self, window, local_icon):
        self.window, self.board = window, window.board
        self.item = self.entry = None
        self.board.on_edit_table = self.edit
        window.overlay.connect("get-child-position", self.position)
        button = window.insert_table_button
        popup = Gtk.Popover.new(button)
        configure_touch_popover(popup)
        self.picker = TablePicker(self.place, lambda *_: button.set_active(False))
        popup.add(self.picker)
        self.picker.show_all()
        button.set_popover(popup)
        popup.connect("show", lambda *_: self.picker.prepare(window))
        popup.connect("map", lambda *_: self.picker.grab_focus())

        self.controls = Gtk.Box(spacing=2)
        self.fill = Gtk.Button()
        self.fill.add(swatch_chip(self.fill_sample))
        self.fill.connect("clicked", self.pick_fill)
        self.controls.add(self.fill)
        self.lines = Gtk.Button()
        self.lines.add(local_icon("line-width"))
        self.lines.set_tooltip_text("Cell lines and table border")
        self.lines.get_accessible().set_name("Cell lines and table border")
        self.line_panel = Gtk.Popover.new(self.lines)
        configure_touch_popover(self.line_panel)
        self.lines.connect("clicked", self.line_options)
        self.controls.add(self.lines)
        self.controls.show_all()
        self.controls.set_no_show_all(True)
        self.controls.hide()
        window.selection_strip.add(self.controls)
        window.selection_strip.reorder_child(self.controls, 1)

    def selected(self):
        selected = self.board.selected_objects
        if len(selected) == 1:
            item, = selected
            if isinstance(item, TableItem) and not item.group_clip:
                return item

    def sync(self):
        item = self.selected()
        self.controls.set_visible(item is not None)
        if item:
            title = self.target(self.board.table_range) + " background"
            self.fill.set_tooltip_text(title)
            self.fill.get_accessible().set_name(title)
            self.fill.queue_draw()

    def fill_sample(self):
        item = self.selected()
        if item:
            region = self.board.table_range or item.visible_cells()
            return rgba(item.background(*region[:2]))

    @staticmethod
    def target(region):
        if region is None:
            return "Whole table"
        top, left, bottom, right = region
        if top == bottom and left == right:
            return f"Cell {chr(65+left)}{top+1}"
        return f"Cells {chr(65+left)}{top+1}–{chr(65+right)}{bottom+1}"

    def style(self, item, region, **changes):
        if item is not self.selected() or item not in self.board.visible_items():
            return
        updated = item.styled(region, **changes)
        # A highlighted answer or header belongs to this lesson only.
        whole = region is None or region == (0, 0, len(item.cells)-1, len(item.cells[0])-1)
        for name in ("fill", "line_color", "border_color"):
            if name in changes and (whole or name == "border_color"):
                self.window.remember_option("table_" + name, changes[name] or "")
        for name in ("line_width", "border_width"):
            if name in changes and (whole or name == "border_width"):
                value = changes[name]
                self.window.remember_option("table_" + name, 1 if value is None else value)
        if updated is not item:
            self.board._commit_pointer(ItemChange(item, updated), (updated,))

    def pick_fill(self, *_):
        self.finish()
        item, region = self.selected(), self.board.table_range
        if not item:
            return
        window = self.window
        if window.color_dialog:
            window.color_dialog.present()
            return
        initial = self.fill_sample()

        def apply(color):
            self.style(item, region, fill=color_hex(color))

        def reset(*_):
            self.style(item, region, fill=None)

        window.color_dialog = dialog = choose_color(window, initial, apply)
        dialog.set_title(self.target(region) + " background")
        dialog.connect("destroy", window.color_dialog_closed)
        add_theme_reset(dialog, reset, item.styled(region, fill=None) is not item)

    def line_options(self, *_):
        self.finish()
        item, region = self.selected(), self.board.table_range
        if not item:
            return
        popup = self.line_panel
        if popup.get_child():
            popup.get_child().destroy()
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        popup.add(panel)
        header = Gtk.Box(spacing=6)
        header.pack_start(Gtk.Label(label=self.target(region), xalign=0), True, True, 0)
        cancel = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.BUTTON)
        cancel.set_tooltip_text("Cancel")
        cancel.get_accessible().set_name("Cancel")
        cancel.set_size_request(40, 40)
        cancel.connect("clicked", lambda *_: popup.popdown())
        header.add(cancel)
        panel.add(header)
        cell = region[:2] if region else (0, 0)
        widths, changed = [], {}

        def color_button(name, title, read):
            field = name + "_color"
            swatch = Gtk.Button(width_request=40, height_request=40)
            swatch.set_tooltip_text(title + " color")
            swatch.get_accessible().set_name(title + " color")
            current = rgba(read(item))
            chip = swatch_chip(lambda: current, outline=True)
            swatch.add(chip)

            def change(value):
                nonlocal current
                changed[field] = value
                current = rgba(value or read(item.styled(region, **{field: None})))
                chip.queue_draw()

            def choose(*_):
                window = self.window
                if window.color_dialog:
                    window.color_dialog.present()
                    return
                # Let the modal chooser own the grab, then resume the same
                # draft. Only Apply commits a change to the lesson.
                popup.hide()
                window.color_dialog = dialog = choose_color(
                    window, current, lambda color: change(color_hex(color)))
                dialog.set_title(title + " color")
                add_theme_reset(dialog, lambda: change(None))
                dialog.connect("destroy", window.color_dialog_closed)

                def resume(*_):
                    if (not window.closed and self.lines.get_mapped() and item is self.selected()
                            and popup.get_child() is panel):
                        popup.popup()

                dialog.connect("destroy", resume)

            swatch.connect("clicked", choose)
            return swatch

        for name, title, value, read in (
                ("line", "Cell lines", item.line_size(*cell), lambda table: table.line_color(*cell)),
                ("border", "Outer border", item.border_size(), lambda table: table.border_color())):
            row = Gtk.Box(spacing=10)
            row.pack_start(Gtk.Label(label=title, xalign=0), True, True, 0)
            spin = Gtk.SpinButton.new_with_range(0, MAX_WIDTH, 1)
            spin.set_numeric(True)
            spin.set_size_request(-1, 40)
            spin.set_tooltip_text("Line width" if name == "line" else "Border width")
            spin.get_accessible().set_name(title)
            spin.set_value(value)
            spin.connect("value-changed", lambda widget, field=name + "_width": changed.update(
                {field: widget.get_value_as_int()}))
            row.add(spin)
            widths.append(spin)
            row.add(color_button(name, title, read))
            if name == "line" and len(item.cells) * len(item.cells[0]) == 1:
                row.set_sensitive(False)
            panel.add(row)

        def apply(*_):
            for spin in widths:
                spin.update()
            popup.popdown()
            if changed:
                self.style(item, region, **changed)

        accept = Gtk.Button(label="Apply", height_request=40)
        accept.set_tooltip_text("Apply")
        accept.get_style_context().add_class("primary")
        accept.connect("clicked", apply)
        panel.add(accept)
        panel.show_all()
        _, top = self.lines.translate_coordinates(self.window, 0, 0)
        popup.set_position(Gtk.PositionType.TOP if top > panel.get_preferred_height()[1]+36
                           else Gtk.PositionType.BOTTOM)
        popup.popup()

    def place(self, rows, cols):
        w, board = self.window, self.board
        w.insert_table_button.set_active(False)
        if not w.pages or w.importing or w.pending_page:
            return
        w.finish_editors(deselect=True)
        w.select_tool('pointer')

        def insert(point):
            board.cancel_placement()
            prefs = w.prefs
            table = TableItem.at_point(point, board._geometry(), rows, cols, prefs.table_cell_size)
            table = table.styled(None, fill=prefs.table_fill or None, line_color=prefs.table_line_color or None,
                                 border_color=prefs.table_border_color or None,
                                 line_width=prefs.table_line_width, border_width=prefs.table_border_width)
            board.insert_items((table,))
            w.remember_option("table_rows", rows)
            w.remember_option("table_cols", cols)
            w.message("Drag to move. Tap once, then drag across cells to select. Double-tap to type.")

        board.place_at = insert
        board._cursor()
        board.grab_focus()
        w.message("Tap the page to place your table. Escape cancels.")

    def edit(self, item, point):
        # The next touch can arrive before the native focus-out signal.
        # Commit the draft before reusing the entry for another cell.
        if self.item is not None:
            previous = self.item
            saved = self.finish(advance=True)
            if item is previous:
                item = saved
        self.open_cell(item, *item.cell_at(point, self.board._geometry()))

    def open_cell(self, item, row, col):
        if self.entry is None:
            self.entry = CellEditor()
            self.entry_css = Gtk.CssProvider()
            self.entry.get_style_context().add_provider(self.entry_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION+1)
            self.entry.set_no_show_all(True)
            self.window.overlay.add_overlay(self.entry)
            self.entry.connect_after("focus-out-event", self.leave_cell)
            self.entry.get_buffer().connect("changed", self.changed)
        self.item = None
        self.entry.set_text(item.cells[row][col])
        self.item, self.row, self.col = item, row, col
        if self.window.reports:
            self.window.reports.note("Cell editing")
        self.board.set_table_range((row, col, row, col))
        # GTK3 entry CSS needs an opaque editing surface. Match the text
        # contrast calculation by compositing the draft against white.
        bg = rgba(item.background(row, col))
        background = "#" + "".join(f"{round(255*(1-bg.alpha*(1-c))):02x}"
                                    for c in (bg.red, bg.green, bg.blue))
        self.entry_css.load_from_data((
            f"textview, textview text {{ background: {background}; color: {item.foreground(row, col)}; }} "
            "textview { border: 1px solid #16927c; border-radius: 2px; }").encode())
        self.entry.get_accessible().set_name(f"Row {row+1}, column {col+1}")
        self.entry.show()
        self.window.overlay.queue_allocate()
        self.entry.grab_focus()
        buffer = self.entry.get_buffer()
        buffer.select_range(*buffer.get_bounds())
        self.entry.scroll_mark_onscreen(buffer.get_insert())

    def leave_cell(self, *_):
        self.finish()
        return False

    def changed(self, *_):
        if self.item:
            self.window.overlay.queue_allocate()
            self.window.files.changed()

    def position(self, overlay, child, rect):
        if child != self.entry or not self.item:
            return False
        x, y, w, h = self.item.cell_rect(self.board._geometry(), self.row, self.col)
        vw, vh = self.board._size()
        rect.width = min(vw, max(90, round(w)))
        # Grow the editor for wrapped lines without changing the table.
        # Long entries scroll within the editor instead of covering the page.
        layout = child.create_pango_layout(child.get_text())
        layout.set_width(max(1, rect.width-10)*Pango.SCALE)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        needed = layout.get_pixel_size()[1] + 10
        rect.height = min(vh, max(44, round(h), min(needed, 144, vh//3)))
        rect.x = max(0, min(vw-rect.width, round(x + (w-rect.width)/2)))
        rect.y = max(0, min(vh-rect.height, round(y + (h-rect.height)/2)))
        return True

    def draft(self):
        return self.item.edited(self.row, self.col, self.entry.get_text())

    def finish(self, cancel=False, advance=False):
        if self.item is None:
            return
        old, new = self.item, self.draft()
        self.item = None
        if not advance:
            self.entry.hide()
        if cancel:
            self.window.files.changed()
        elif new is not old and old in self.board.visible_items():
            self.board._commit_pointer(ItemChange(old, new), (new,))
        return new

    def navigate(self, key):
        """Move between visible cells without falling through to page shortcuts."""
        if key not in ARROW_STEPS and (self.item or key not in (Gdk.KEY_Return, Gdk.KEY_KP_Enter)):
            return False
        item = self.item or self.selected()
        if not item:
            return False
        if self.item:
            row, col = self.row, self.col
        else:
            region = self.board.table_range
            # With the whole table selected arrows move the object.
            if not region and key in ARROW_STEPS:
                return False
            start = region[:2] if region else self.board.last_tapped_cell(item)
            if not start:
                return False
            row, col = start
            if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.open_cell(item, row, col)
                return True
        dc, dr = ARROW_STEPS[key]
        first, left, last, right = item.visible_cells()
        dest = max(first, min(last, row+dr)), max(left, min(right, col+dc))
        if not self.item:
            self.board.set_table_range(dest + dest)
        elif dest != (row, col):
            self.open_cell(self.finish(advance=True), *dest)
        return True

    def key(self, event):
        key = event.keyval
        if self.picker and self.picker.is_focus() and self.picker.get_mapped() and self.picker.key(key):
            return True
        if not self.item:
            return False
        if key == Gdk.KEY_Escape:
            self.finish(cancel=True)
            self.board.grab_focus()
            return True
        if key in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and event.state & (
                Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.MOD1_MASK):
            self.entry.newline()
            return True
        if key in ARROW_STEPS and not event.state & Gtk.accelerator_get_default_mod_mask():
            return self.navigate(key)
        if key not in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            return False
        first, left, last, right = self.item.visible_cells()
        rows, cols = last-first+1, right-left+1
        row, col = self.row-first, self.col-left
        # Cycle within the visible grid. Tab traverses rows, Enter columns.
        if key in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            backward = key == Gdk.KEY_ISO_Left_Tab or event.state & Gdk.ModifierType.SHIFT_MASK
            carry, col = divmod(col + (-1 if backward else 1), cols)
            row = (row + carry) % rows
        else:
            carry, row = divmod(row + 1, rows)
            col = (col + carry) % cols
        self.open_cell(self.finish(advance=True), first+row, left+col)
        return True
