"""Shared four-arrow handle for object toolbars."""
from math import pi
from time import monotonic

import cairo
from gi.repository import Gdk, Gtk


# Logical pixels. Keep a usable floor for a tiny selection and don't enlarge
# controls on a projector. Explicit requests work with both GTK desktop themes.
TOOL_SIZE = 30
MIN_TOOL_SIZE = 24


def toolbar_side(width, viewport):
    vw, vh = viewport
    fraction = min(1, width/420, vw/900, vh/600)
    # Reach the minimum when the block is one-quarter of its reference size.
    scale = max(0, (fraction-.25)/.75)
    return MIN_TOOL_SIZE + round((TOOL_SIZE - MIN_TOOL_SIZE)*scale)


def size_buttons(side, *buttons):
    for button in buttons:
        if button.get_size_request()[0] != side:
            button.set_size_request(side, side)


def draw_arrows(widget, cr):
    cr.save()
    cr.translate(widget.get_allocated_width()/2, widget.get_allocated_height()/2)
    Gdk.cairo_set_source_rgba(cr, widget.get_style_context().get_color(widget.get_state_flags()))
    cr.set_line_width(1.7)
    for _ in range(4):
        cr.rotate(pi / 2)
        cr.move_to(0, 0)
        cr.line_to(0, -8)
        cr.move_to(-3, -5)
        cr.line_to(0, -8)
        cr.line_to(3, -5)
    cr.stroke()
    cr.restore()


def arrow_icon(size=20):
    icon = Gtk.DrawingArea()
    icon.set_has_window(False)
    icon.set_size_request(size, size)
    icon.connect("draw", draw_arrows)
    return icon


def block_drag_hint(widget):
    # A GTK tooltip is its own window. Hide an existing mouse hint as soon
    # as a drag begins, including presses claimed by an ancestor gesture.
    if getattr(widget, "_hint_hover", False):
        widget._hint_hover = False
        if widget.get_mapped():
            widget.trigger_tooltip_query()


def _hint_input(widget, event):
    if event.type == Gdk.EventType.MOTION_NOTIFY:
        source = event.get_source_device()
        if (source and source.get_source() != Gdk.InputSource.TOUCHSCREEN
                and not event.get_pointer_emulated()
                and not event.state & Gdk.ModifierType.BUTTON1_MASK):
            widget._hint_hover = True
        else:
            block_drag_hint(widget)
    elif event.type in (Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.BUTTON_PRESS,
                        Gdk.EventType.TOUCH_END, Gdk.EventType.TOUCH_CANCEL,
                        Gdk.EventType.LEAVE_NOTIFY):
        block_drag_hint(widget)
    return False


def _drag_hint(widget, x, y, keyboard, tooltip):
    if not keyboard and (not widget._hint_hover or
                         getattr(widget.get_toplevel(), "handle_touch", None)):
        widget.stop_emission_by_name("query-tooltip")
    return False


def hover_hint(widget):
    """Show the existing label only after genuine, button-free pointer motion."""
    widget._hint_hover = False
    widget.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
    widget.connect("event", _hint_input)
    widget.connect("query-tooltip", _drag_hint)


def move_handle(label):
    grip = Gtk.EventBox()
    grip.set_size_request(TOOL_SIZE, TOOL_SIZE)
    grip.add(arrow_icon())
    grip.set_tooltip_text(label)
    hover_hint(grip)
    grip.get_accessible().set_name(label)
    grip.connect("realize", lambda widget: widget.get_window().set_cursor(
        Gdk.Cursor.new_from_name(widget.get_display(), "move")))
    return grip


class HandleTouch:
    """One direct touch owns the window's move handles until release or interruption.

    The board still handles pinch and ink, and GTK handles ordinary buttons.
    As in Xournal++'s InputContext, a GTK grab can divert the eventual touch
    end to another widget. Cancel the original interaction when shadowed.
    """
    def __init__(self, window, begin, update, end, cancel):
        self.window = window
        self.begin, self.update, self.end, self.cancel = begin, update, end, cancel
        self.source = self.sequence = None

    def watch(self, widget, mouse_cancel=None):
        widget.add_events(Gdk.EventMask.TOUCH_MASK)
        widget.connect("touch-event", self)
        widget.connect("grab-notify", self._grab_changed)
        widget.connect("unmap", self.interrupt)
        widget.connect("grab-broken-event", self._broken, mouse_cancel)

    def _broken(self, widget, event, mouse_cancel):
        if self.sequence is not None:
            self.interrupt(widget)
        elif mouse_cancel:
            mouse_cancel()
        return False

    def _grab_changed(self, widget, was_shadowed):
        if not was_shadowed:
            self.interrupt(widget)

    def reset(self):
        if self.window.handle_touch is self:
            self.window.handle_touch = None
        self.source = self.sequence = None

    def interrupt(self, widget=None, *_):
        if self.sequence is not None and (widget is None or widget is self.source):
            self.reset()
            self.cancel()
        return False

    def __call__(self, widget, event):
        if event.type == Gdk.EventType.TOUCH_BEGIN:
            owner = self.window.handle_touch
            # A fresh press reusing an active contact means its lift was lost.
            # Leave a different finger or a replay of the same press alone.
            stamp = getattr(event, "time", None)
            if owner is not None and owner.sequence == event.sequence and stamp != owner.started_at:
                owner.interrupt()
            if self.window.handle_touch is None and self.begin(widget, event):
                self.started_at = stamp
                self.source, self.sequence = widget, event.sequence
                self.window.handle_touch = self
        elif widget is self.source and self.sequence is not None and event.sequence == self.sequence:
            if event.type == Gdk.EventType.TOUCH_CANCEL:
                self.interrupt()
            elif event.type == Gdk.EventType.TOUCH_END:
                # A drop can unmap the grip or open a modal popover.
                self.reset()
                self.end(widget, event)
            elif event.type == Gdk.EventType.TOUCH_UPDATE:
                self.update(widget, event)
        return True


class SelectionMover:
    """Use window coordinates so the handle can move under the pointer."""
    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.drag = self.offset = None
        self.grip = move_handle("Move selection")
        self.grip.add_events(Gdk.EventMask.BUTTON1_MOTION_MASK)
        self.touch = HandleTouch(window, self._begin_touch, self.move, self._end_touch, self.cancel)
        self.touch.watch(self.grip, self.cancel)
        self.grip.connect("button-press-event", self.begin)
        self.grip.connect("motion-notify-event", self.pointer_move)
        self.grip.connect("button-release-event", self.end)

    @property
    def active(self):
        return self.drag is not None and self.board._selection.drag is self.drag

    def _begin_touch(self, widget, event):
        return not self.active and self._begin(event)

    def _end_touch(self, widget, event):
        if self.active:
            self._end(widget, event)

    def begin(self, widget, event):
        if event.button != 1 or self.active or self.touch.sequence is not None:
            return False
        return self._begin(event)

    def _begin(self, event):
        from selection import Gesture
        self.window.tables.finish()
        code = self.window.code_editor
        self.editor = code if code.active else None
        if not self.editor and not self.board.selected_objects:
            return False
        self.start = event.x_root, event.y_root
        _, bx, by = self.board.get_window().get_origin()
        self.drag = Gesture((event.x_root-bx, event.y_root-by), "move", None, False)
        self.board._selection.drag = self.drag
        x, y = self.window.selection_strip.translate_coordinates(self.board, 0, 0)
        left, top, *_ = code.rect if self.editor else self.board.selection_rect()
        self.offset = x - left, y - top
        return True

    def pointer_move(self, widget, event):
        if self.touch.sequence is not None:
            return True
        return self.move(widget, event)

    def move(self, widget, event):
        if not self.active:
            return False
        dx, dy = event.x_root-self.start[0], event.y_root-self.start[1]
        if self.editor:
            if not self.editor.active:
                self.cancel()
                return False
            if not self.drag.moving:
                if not widget.drag_check_threshold(0, 0, round(dx), round(dy)):
                    return True
                self.original = self.editor.checkpoint()
                self.start_rect = self.editor.rect
                self.drag.moving = True
            self.board.trash.track(self.drag.origin, dx, dy, item=self.original)
            # Translate the editor without reflowing its contents at the
            # edge or saving an off-page draft during an autosave.
            x, y, width, height = self.start_rect
            self.editor.rect = round(x + dx), round(y + dy), width, height
        else:
            self.board._selection.move(dx, dy)
            if self.board.selected_text:
                self.window.text_overlay.reposition()
        if self.editor or not self._move_toolbar():
            self.window.overlay.queue_allocate()
        return True

    def _move_toolbar(self):
        # Relaying out the whole overlay can invalidate all four fullscreen
        # bars. Move just the grip's overlay child for a simple translation.
        if not self.drag.moving or not (self.board.selected_image or self.board.selected_shape):
            return False
        host, overlay = self.window.selection_host, self.window.overlay
        slot = host.get_parent_window()
        if (not host.get_mapped() or not slot or slot == overlay.get_window()
                or slot.get_parent() != overlay.get_window() or host.get_window().get_parent() != slot):
            return False
        rect = host.get_allocation()
        if not self.window.position_selection_controls(overlay, host, rect):
            return False
        if (rect.width, rect.height) != (slot.get_width(), slot.get_height()):
            return False
        # Translate by the displacement so windowed toolbar margins are kept.
        origin = host.translate_coordinates(overlay, 0, 0)
        if origin is None:
            return False
        x, y = slot.get_position()
        slot.move(x + rect.x - origin[0], y + rect.y - origin[1])
        return True

    def end(self, widget, event):
        if not self.active or event.button != 1 or self.touch.sequence is not None:
            return False
        return self._end(widget, event)

    def _end(self, widget, event):
        self.move(widget, event)
        drag, self.drag = self.drag, None
        if self.editor:
            self.board._selection.drag = None
            if drag and drag.moving and self.editor.active:
                if target := self.board.trash.drop():
                    self.editor.draft = self.original
                    self.editor.finish(focus=True)
                    target()
                else:
                    self.editor.move_from(self.original, event.x_root-self.start[0], event.y_root-self.start[1])
                    self.editor.checkpoint()
        else:
            self.board._selection.end(event.x_root-self.start[0], event.y_root-self.start[1])
            if not drag.moving:
                self.board.set_table_range(None)
        self.window.overlay.queue_allocate()
        return True

    def cancel(self, *_):
        self.touch.reset()
        if self.active:
            if self.editor and self.editor.active and self.drag.moving:
                self.editor.draft = self.original
                self.editor.reposition()
            self.board._selection.cancel()
            if self.board.selected_text:
                self.window.text_overlay.reposition()
        self.drag = None


class SelectionTrash:
    """Borrow Clear's slot during a move. Hit-test the pointer, never the item's bounds."""
    def __init__(self, window):
        self.window = window
        self.button = window.clear_button
        self.image = self.button.get_image()
        self.broom, self.size = self.image.get_gicon()
        self.label = self.button.get_tooltip_text()
        self.active = self.over = False
        self.button.connect("draw", self.draw)
        self.tick = None
        self.thumbnail = None
        self.badge = Gtk.DrawingArea()
        self.badge.set_no_show_all(True)
        self.badge.connect("draw", self.draw_badge)
        window.overlay.add_overlay(self.badge)
        window.overlay.set_overlay_pass_through(self.badge, True)
        window.overlay.connect("get-child-position", self.position_badge)

    def swell(self, widget, clock):
        widget.queue_draw()
        if self.active and monotonic() - self.started < .12:
            return True
        self.tick = None
        return False

    def draw(self, widget, cr):
        if not self.active:
            return False
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cr.save()
        if self.over:
            cr.set_source_rgb(.75, .14, .15)
            cr.rectangle(0, 0, w, h)
            cr.fill()
        # Enlarge the same trash glyph without moving the adjacent undo/redo buttons.
        progress = min(1, (monotonic() - self.started) / .12)
        zoom = min(1.4 if self.over else 1.2 - .2*(1-progress)**2,
                   (h-2)/self.image.get_allocated_height())
        cr.translate(w/2, h/2)
        cr.scale(zoom, zoom)
        cr.translate(-self.image.get_allocated_width()/2, -self.image.get_allocated_height()/2)
        self.image.draw(cr)
        cr.restore()
        return True

    def position_badge(self, overlay, child, rect):
        if child != self.badge or self.thumbnail is None:
            return False
        w, h = self.window.board._size()
        x, y = self.pointer
        rect.width, rect.height = min(98, w), min(60, h)
        rect.x = max(0, min(w-rect.width, round(x-rect.width/2)))
        # Keep both the finger and the drop target clear of the preview.
        top = y-rect.height-24
        rect.y = max(0, min(h-rect.height, round(top if top >= 0 else y+24)))
        return True

    def draw_badge(self, widget, cr):
        if self.thumbnail is None:
            return
        w, h = widget.get_allocated_width(), widget.get_allocated_height()
        cr.set_source_rgb(*self.paper)
        cr.paint()
        cr.save()
        cr.scale(w/144, h/86)
        cr.set_source_surface(self.thumbnail)
        cr.paint()
        cr.restore()
        cr.rectangle(1.5, 1.5, w-3, h-3)
        cr.set_source_rgb(*((.84, .12, .15) if self.over else (.02, .6, .48)))
        cr.set_line_width(3)
        cr.stroke()

    def capture(self, item, clock):
        from pageitems import PageAddition
        from parkpreview import content_preview
        board = self.window.board
        if clock is not None:
            self.paper = (.075, .13, .18)
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 144, 86)
            cr = cairo.Context(surface)
            w, h = clock.get_allocated_width(), clock.get_allocated_height()
            factor = min(136/w, 78/h)
            cr.translate((144-w*factor)/2, (86-h*factor)/2)
            cr.scale(factor, factor)
            clock.do_draw(cr)
            return surface
        paper = self.window.pages[self.window.index].document
        self.paper = getattr(paper, "rgb", (.94, .94, .94))
        content = (PageAddition((item,), ()) if item is not None else
                   board.parking.selection_content(board._selection.drag.plan))
        return content_preview(board, content)

    def track(self, origin, dx, dy, *, item=None, clock=None):
        board = self.window.board
        if not self.active:
            if not board.drag_check_threshold(0, 0, round(dx), round(dy)):
                return
            self.active = True
            self.started = monotonic()
            if self.tick is None:
                self.tick = self.button.add_tick_callback(self.swell)
            self.image.set_from_icon_name("user-trash-symbolic", self.size)
            self.button.set_tooltip_text("Drop to delete")
            self.button.get_accessible().set_name("Drop to delete")
            if self.window.presenting:
                self.window.footer.show()
            self.button.queue_draw()
        point = board.translate_coordinates(self.button, round(origin[0]+dx), round(origin[1]+dy))
        over = bool(point and self.button.get_mapped() and
                    0 <= point[0] < self.button.get_allocated_width() and
                    0 <= point[1] < self.button.get_allocated_height())
        if over:
            board.parking.clear()
        else:
            board.parking.track(origin, dx, dy)
        if over or board.parking.target:
            self.pointer = origin[0]+dx, origin[1]+dy
            if self.thumbnail is None:
                self.thumbnail = self.capture(item, clock)
            if not self.badge.get_visible():
                self.window.overlay.reorder_overlay(self.badge, -1)
                self.badge.show()
            self.window.overlay.queue_allocate()
        else:
            self.badge.hide()
        if self.over != over:
            self.over = over
            self.badge.queue_draw()
            style = self.button.get_style_context()
            (style.add_class if over else style.remove_class)("trash-over")
            self.button.queue_draw()

    def drop(self, *, delete=None, park=None):
        """Resolve the final move before closing an editor or canceling a preview."""
        board = self.window.board
        target = board.parking.target
        if self.reset():
            return delete or board.delete_selection
        if target:
            park_target = park or board.parking.park
            return lambda: park_target(*target)

    def reset(self):
        if not self.active:
            return False
        self.window.board.parking.clear()
        self.badge.hide()
        self.thumbnail = None
        dropped = self.over
        self.active = self.over = False
        self.image.set_from_gicon(self.broom, self.size)
        self.button.get_style_context().remove_class("trash-over")
        self.button.set_tooltip_text(self.label)
        self.button.get_accessible().set_name(self.label)
        self.button.queue_draw()
        if self.window.presenting and not self.window.fullscreen_bars.touch_pinned:
            self.window.fullscreen_bars._motion(*self.window.fullscreen_bars._pointer_position())
        return dropped
