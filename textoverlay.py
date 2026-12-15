"""Position the inline editor and formatting controls on the teaching board."""
from dataclasses import replace
from math import ceil

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from touchkeyboard import finger_gesture, is_cursor_handle
from movegrip import block_drag_hint, move_handle, size_buttons, toolbar_side
from texteditor import InlineTextControls
from textlayer import TEXT_CURSORS, Span, TextDrag, edit_frame_action, paint_selection


class PageTextOverlay:
    def __init__(self, window, local_icon):
        self.window = window
        self.board = window.board
        self.overlay = window.overlay
        self.original = None
        self.item = None
        self.scale = None
        self.controls = InlineTextControls(window, self.changed, self.finish, local_icon)
        self.view = self.controls.view
        self.drag = None
        self.cursor_window = None
        self.cursors = {}
        self.previous_cursor = None
        self.cursor_idle = 0
        self.motion = Gtk.EventControllerMotion.new(self.overlay)
        self.motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for signal in ("enter", "motion", "leave"):
            self.motion.connect(signal, self.queue_cursor)
        self.outline = Gtk.DrawingArea()
        self.outline.set_has_window(False)
        self.outline.set_app_paintable(True)
        self.outline.connect("draw", self.draw_outline)
        self.frame = Gtk.EventBox()
        row = Gtk.Box()
        row.get_style_context().add_class("shape-appearance")
        row.get_style_context().add_class("floating")
        self.frame.add(row)
        self.grip = move_handle("Move text")
        row.add(self.grip)
        row.add(self.controls.toolbar)
        row.show_all()
        self.positions = {}
        for widget in (self.view, self.outline, self.frame):
            widget.set_no_show_all(True)
            self.overlay.add_overlay(widget)
        self.overlay.set_overlay_pass_through(self.outline, True)
        self.frame_gesture = Gtk.GestureDrag.new(self.overlay)
        self.frame_gesture.set_button(Gdk.BUTTON_PRIMARY)
        self.frame_gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.frame_gesture.connect("drag-begin", self.begin_drag)
        self.frame_gesture.connect("drag-update", self.update_drag)
        self.frame_gesture.connect("drag-end", self.end_drag)
        self.frame_gesture.connect("cancel", self.cancel_drag)
        self.overlay.connect("get-child-position", self.position_child)
        self.board.connect("size-allocate", lambda *_: self.reposition())
        self.board.on_edit_text = self.edit
        self.board.on_select_text = self.selected
        self.board.on_finish_text = lambda: self.finish(deselect=True, focus=False)
        self.board.on_text_view_changed = self.reposition
        self.outside_press = Gtk.GestureMultiPress.new(window)
        self.outside_press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.outside_press.connect("pressed", self.chrome_pressed)

    def queue_cursor(self, *_):
        if self.board.editing_text and not self.cursor_idle:
            # Resolve the native window after GTK dispatches the motion and the
            # text view has installed its own insertion cursor.
            self.cursor_idle = GLib.idle_add(self.update_cursor)

    def restore_cursor(self):
        if self.cursor_window and not self.cursor_window.is_destroyed():
            self.cursor_window.set_cursor(self.previous_cursor)
        self.cursor_window = self.previous_cursor = None

    def update_cursor(self):
        self.cursor_idle = 0
        if not self.board.editing_text or self.window.closed:
            return GLib.SOURCE_REMOVE
        pointer = self.window.get_display().get_default_seat().get_pointer()
        surface, _, _ = pointer.get_window_at_position_double()
        name = None
        if surface and surface.get_toplevel() == self.window.get_window():
            # Only override the window under the pointer when it belongs to the
            # canvas or editor. Toolbars layered over the page keep native cursors.
            editor_windows = (self.board.get_window(), self.view.get_window(Gtk.TextWindowType.TEXT),
                              self.view.get_window(Gtk.TextWindowType.WIDGET))
            if surface in editor_windows:
                _, x, y, _ = self.window.get_window().get_device_position_double(pointer)
                point = self.window.translate_coordinates(self.overlay, round(x), round(y))
                if point:
                    action = self.drag.action if self.drag else edit_frame_action(self.board.text_rect(self.item), *point)
                    if action:
                        name = TEXT_CURSORS[action]
                    elif surface == self.view.get_window(Gtk.TextWindowType.TEXT):
                        name = "text"
        if not name or self.cursor_window != surface:
            self.restore_cursor()
        if name:
            if self.cursor_window is None:
                self.cursor_window, self.previous_cursor = surface, surface.get_cursor()
            if name not in self.cursors:
                self.cursors[name] = Gdk.Cursor.new_from_name(self.window.get_display(), name)
            if surface.get_cursor() != self.cursors[name]:
                surface.set_cursor(self.cursors[name])
        return GLib.SOURCE_REMOVE

    def draw_outline(self, widget, cr):
        if self.board.editing_text and self.item and widget in self.positions:
            x, y, w, h = self.board.text_rect(self.item)
            ox, oy, _, _ = self.positions[widget]
            paint_selection(cr, (x-ox, y-oy, w, h))
        return True

    def begin_drag(self, gesture, x, y):
        if self.board.editing_text:
            event = gesture.get_last_event(gesture.get_current_sequence())
            target = Gtk.get_event_widget(event) if event else None
            if target is self.grip:
                block_drag_hint(target)
                self.drag = TextDrag(self.item, self.item.pos, (x, y), "body")
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                return
            if target in (self.view, self.board, self.outline, self.overlay):
                radius = 16 if finger_gesture(gesture) else 7
                action = edit_frame_action(self.board.text_rect(self.item), x, y, radius)
                if action:
                    self.drag = TextDrag(self.item, self.item.pos, (x, y), action)
                    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                    return
        gesture.set_state(Gtk.EventSequenceState.DENIED)

    def update_drag(self, gesture, dx, dy):
        if self.drag and self.board.editing_text:
            if self.drag.action == "body":
                self.board.trash.track(self.drag.origin, dx, dy, item=self.drag.item)
            self.item = self.drag.transformed(dx, dy, self.board._geometry(), preview=True)
            self.reposition()

    def end_drag(self, gesture, dx, dy):
        if self.drag:
            self.update_drag(gesture, dx, dy)
            if self.drag.action == "body" and (target := self.board.trash.drop()):
                self.cancel_drag()
                self.finish()
                item = self.board.selected_text
                if item:
                    self.board._selection.select((item,))
                    target()
                return
            self.finish_drag()

    def finish_drag(self):
        if self.drag:
            self.board.trash.reset()
            if self.drag.action == "body":
                self.item = replace(self.item, pos=self.item.clamp(self.item.pos, self.board._geometry()))
            self.drag = None
            self.controls.apply_box_transform(self.item, self.board._geometry()[2] / self.item.fit_width)
            self.reposition()

    def cancel_drag(self, *_):
        if self.drag:
            self.board.trash.reset()
            self.item = self.drag.item
            self.drag = None
            self.reposition()

    def chrome_pressed(self, gesture, count, x, y):
        if not self.board.editing_text:
            return
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        if self.window.keyboard.owns(target) or is_cursor_handle(target):
            return
        if target is self.overlay:
            point = self.window.translate_coordinates(self.overlay, round(x), round(y))
            if point and edit_frame_action(self.board.text_rect(self.item), *point):
                return
        if target is None or target in (self.board, self.view, self.frame, self.outline):
            return
        # GTK gives the overflow palette and its alignment menu separate windows.
        while target:
            if target in (self.frame, self.controls.popup, self.controls.link_popup, self.view):
                return
            if isinstance(target, Gtk.Popover):
                target = target.get_relative_to()
            elif isinstance(target, Gtk.Menu):
                target = target.get_attach_widget()
            else:
                target = target.get_parent()
        self.finish(deselect=True, focus=False)

    def position_child(self, overlay, child, allocation):
        rect = self.positions.get(child)
        if rect is None:
            return False
        allocation.x, allocation.y, allocation.width, allocation.height = rect
        return True

    def reposition(self, *_):
        if self.item is None or self.window.closed:
            return
        _, _, page_width, _ = self.board._geometry()
        scale = page_width / self.item.fit_width
        if self.drag:
            scale *= self.item.size / self.drag.item.size
        if scale != self.scale:
            self.scale = scale
            self.controls.set_scale(scale)
        if self.window.mover.active and not self.board.editing_text:
            x, y, width, height = self.board.selection_rect()
        else:
            x, y, width, height = self.board.text_rect(self.item)
        width, height = max(1, ceil(width)), max(1, ceil(height))
        viewport_w = self.overlay.get_allocated_width()
        viewport_h = self.overlay.get_allocated_height()
        visible = x + width >= 0 and y + height >= 0 and x < viewport_w and y < viewport_h
        # Unmapping the move grip mid-drag loses the release over the footer.
        self.frame.set_visible(visible or self.drag is not None)
        if not visible and self.drag is None and not self.board.editing_text:
            return
        side = toolbar_side(width, (viewport_w, viewport_h))
        size_buttons(side, self.grip, self.controls.delete, self.controls.more)
        self.grip.set_visible(self.board.editing_text)
        grip_width = self.grip.get_preferred_width()[1] if self.board.editing_text else 0
        self.controls.fit_toolbar(min(width, viewport_w) - grip_width)
        tool_w = min(viewport_w, self.frame.get_preferred_width().natural_width)
        tool_h = self.frame.get_preferred_height_for_width(max(1, tool_w)).natural_height
        tool_x = max(0, min(round(x), viewport_w - tool_w))
        tool_y = y - tool_h - 8
        if tool_y < 0:
            tool_y = min(y + height + 8, viewport_h - tool_h)
        rects = {
            self.view: (round(x), round(y), width, height),
            self.frame: (tool_x, max(0, min(viewport_h - tool_h, round(tool_y))), max(1, tool_w), max(1, tool_h)),
        }
        if self.board.editing_text:
            left = max(0, int(x) - 6)
            top = max(0, int(y) - 6)
            right = min(viewport_w, ceil(x + width) + 6)
            bottom = min(viewport_h, ceil(y + height) + 6)
            rects[self.outline] = left, top, max(1, right - left), max(1, bottom - top)
            self.outline.queue_draw()
            self.queue_cursor()
        if rects != self.positions:
            self.positions = rects
            self.overlay.queue_allocate()

    def selected(self, item):
        if self.board.editing_text or self.window.closed:
            return
        self.item = item
        if item is None:
            self.controls.link_popup.popdown()
            self.controls.more.set_active(False)
            self.frame.hide()
            self.view.hide()
            self.positions.clear()
            return
        self.scale = self.board._geometry()[2] / item.fit_width
        self.controls.load(item, False, self.scale)
        self.frame.show()
        self.reposition()

    def default_style(self):
        return {field: True for field in ("bold", "italic", "underline")
                if getattr(self.window.prefs, "text_" + field)}

    def new_item(self, pos, text=None):
        prefs = self.window.prefs
        item = self.board.new_text_item(pos, prefs.text_color or prefs.ink, prefs.text_size)
        if text is None:
            text = {"bullet": "• ", "number": "1. "}.get(prefs.text_list, "")
        style = self.default_style()
        spans = (Span(0, len(text), **style),) if text and style else ()
        return replace(item, text=text, align=prefs.text_align, spans=spans)

    def edit(self, item, pos):
        if self.window.importing or not self.window.pages:
            return
        if self.window.pending_page:
            self.window.cancel_navigation()
            self.window.message("")
            self.window.sync()
        self.original = item
        self.item = item or self.new_item(pos)
        if item is not None:
            self.board.select_text(item)
        self.board.editing_text = True
        self.window.update_selection_controls()
        self.scale = self.board._geometry()[2] / self.item.fit_width
        self.controls.load(self.item, True, self.scale, self.default_style() if item is None else None)
        self.frame.show()
        self.view.show()
        self.outline.show()
        self.reposition()
        self.board.queue_draw()
        self.view.grab_focus()
        if item is not None:
            # Text layout uses the allocated editor width to wrap and hit-test.
            def allocated(view, allocation):
                view.disconnect(handler)
                self.place_caret(item, pos)
            handler = self.view.connect_after("size-allocate", allocated)
            self.view.queue_allocate()

    def place_caret(self, item, pos):
        if self.board.editing_text and self.original is item:
            x, y = self.board._screen(pos, self.board._geometry())
            left, top, _, _ = self.positions[self.view]
            bx, by = self.view.window_to_buffer_coords(Gtk.TextWindowType.WIDGET, round(x-left), round(y-top))
            _, at = self.view.get_iter_at_location(bx, by)
            self.view.get_buffer().place_cursor(at)
        return GLib.SOURCE_REMOVE

    def changed(self):
        if self.item is None or self.window.closed:
            return
        draft = self.controls.draft()
        if self.board.editing_text:
            self.window.files.changed()
            self.item = replace(draft, pos=draft.clamp(draft.pos, self.board._geometry()))
            if draft.text.strip():
                self.window.clear_button.set_sensitive(True)
                self.window.undo_button.set_sensitive(True)
            self.reposition()
        else:
            self.board.commit_text_item(self.board.selected_text, draft)

    def finish(self, deselect=False, focus=True):
        # The toolbar can unmap before GTK sends focus-out. Apply a typed
        # size to the saved text selection while the draft is still active.
        if self.window.get_focus() == self.controls.size_spin:
            self.controls.size_spin.update()
        if self.board.editing_text:
            self.finish_drag()
            draft = self.controls.draft()
            original = self.original
            self.original = None
            self.board.editing_text = False
            self.restore_cursor()
            self.outline.hide()
            self.view.hide()
            if original is None and draft.text in ("• ", "1. "):
                draft = replace(draft, text="", spans=())
            item = self.board.commit_text_item(original, draft)
            self.board.select_text(item)
            self.selected(item)
            self.window.update_selection_controls()
            self.window.sync()
            self.board.queue_draw()
            if focus:
                self.board.grab_focus()
        if deselect:
            if self.board.selected_text in self.board.selected_objects:
                self.board.clear_selection()
            self.board.select_text(None)
            self.selected(None)

    def owns_focus(self):
        widget = self.window.get_focus()
        return widget and (widget is self.view or widget.is_ancestor(self.frame)
                           or widget.is_ancestor(self.controls.popup) or widget.is_ancestor(self.controls.link_popup))
