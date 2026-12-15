"""On-demand editor for Desmos calculator and browser blocks."""
from dataclasses import replace
import sys
import weakref

import cairo
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, GObject, Gtk

from touchkeyboard import finger, finger_gesture, is_cursor_handle
from movegrip import HandleTouch, TOOL_SIZE, move_handle, size_buttons, toolbar_side
from calculatorframe import CalculatorFrame, transformed
from pageitems import CalculatorItem, ItemChange, WebItem, WebKey
from preferences import DESMOS_VERSIONS
if sys.platform == "win32":
    from windowsengine import create_engine
else:
    from webkitengine import create_engine
from imagecrop import clip_rect
from webzoom import MAX_NATIVE_EDGE, Magnifier, visible_rect
from hyperlinks import safe_url
from webbar import HOME, WebBar, is_web_url

LOAD_ERROR = "Unable to connect to Desmos. Check your internet connection."


def placeholder(surface, text, crop=None):
    cr = cairo.Context(surface)
    left, top, right, bottom = crop or (0, 0, surface.get_width(), surface.get_height())
    cr.translate((left+right)/2, (top+bottom)/2)
    cr.set_source_rgb(.95, .96, .97)
    cr.paint()
    cr.set_source_rgb(.17, .24, .29)
    cr.set_font_size(min(63, (bottom-top)/3))
    if cr.text_extents(text).width > .9*(right-left):
        cr.set_font_size(cr.get_font_matrix().xx * .9*(right-left)/cr.text_extents(text).width)
    extents = cr.text_extents(text)
    cr.move_to(-extents.width/2, extents.height/2)
    cr.show_text(text)


class CalculatorEditor:
    """Host web blocks using one lazily created engine per window.

    The factory supplies new_view(tab, related) and browser-only filters.
    Views expose a GTK widget, report navigation and playback to BrowserTab,
    and return snapshots asynchronously as Cairo images in device pixels.
    """
    def __init__(self, window, engine_factory=create_engine):
        self.engine_factory = engine_factory
        self.window = window
        self.board = window.board
        self.overlay = window.overlay
        self.engine = self.active = self.item = None
        self.tabs = weakref.WeakKeyDictionary()
        self.saved = weakref.WeakKeyDictionary()
        self.pending = weakref.WeakKeyDictionary()
        self.positions = {}
        self.playback = set()
        self.media_layer = None
        self.ink_pending = False
        self.ink_damage = None
        self.media_rects = ()
        self.media_order = ()
        self.board.on_web_view_changed = self.sync_playback
        self.overlay.connect("get-child-position", self._position)
        self.board.connect("size-allocate", lambda *_: self.reposition())
        self.press = self.drag = self.start = None
        self.grip_offset = None
        self.grip_touch = HandleTouch(window, self._begin_touch, self._move_touch, self._end_touch, self._cancel)
        self.edge_tap = False
        self.controls = self.controls_host = None
        self.scaling = False

    def _make_controls(self):
        self.controls = Gtk.Box()
        self.controls.get_style_context().add_class("shape-appearance")
        self.controls.get_style_context().add_class("floating")
        self.grip = move_handle("Move block")
        self.grip_touch.watch(self.grip)
        self.controls.add(self.grip)
        self.zoom_tools = Gtk.Box()
        self.controls.add(self.zoom_tools)
        for icon, label in (("zoom-out", "Zoom out"), ("zoom-in", "Zoom in")):
            button = Gtk.Button.new_from_icon_name(icon+"-symbolic", Gtk.IconSize.BUTTON)
            button.set_tooltip_text(label)
            button.get_accessible().set_name(label)
            button.connect("clicked", self._zoom, icon)
            self.zoom_tools.add(button)
        self.pin_button = self.window.pins.button()
        self.controls.add(self.pin_button)
        self.version = Gtk.ComboBoxText()
        self.version.set_tooltip_text("Desmos version")
        self.version.get_accessible().set_name("Desmos version")
        for name, (label, _) in DESMOS_VERSIONS.items():
            self.version.append(name, label)
        self.version.connect("changed", self._switch_version)
        self.controls.add(self.version)
        self.webbar = WebBar(self)
        self.controls.pack_start(self.webbar, True, True, 0)
        self.control_side = None
        self.control_font = Gtk.CssProvider()
        for field in (self.version, self.webbar.address):
            field.get_style_context().add_provider(self.control_font, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.more = Gtk.MenuButton()
        self.more.set_image(Gtk.Image.new_from_icon_name("view-more-horizontal-symbolic", Gtk.IconSize.BUTTON))
        self.more.set_tooltip_text("More controls")
        self.more.get_accessible().set_name("More controls")
        self.extra = Gtk.Popover.new(self.more)
        self.keyboard_input = self.window.keyboard.watch(self.extra)
        self.overflow = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5, margin=6)
        self.overflow.get_style_context().add_class("shape-appearance")
        self.extra.add(self.overflow)
        self.overflow.show()
        self.more.set_popover(self.extra)
        self.controls.pack_end(self.more, False, False, 0)
        self.delete_button = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
        self.delete_button.set_tooltip_text("Delete")
        self.delete_button.get_accessible().set_name("Delete")
        self.delete_button.connect("clicked", self._delete)
        self.controls.pack_end(self.delete_button, False, False, 0)
        # Immediate press feedback even when the web engine needs time to reflow.
        feedback = Gtk.CssProvider()
        feedback.load_from_data(b"* { transition: none; } *:active { background-color: alpha(currentColor, .2); }")
        for button in (self.grip, self.pin_button, self.delete_button, self.more, *self.zoom_tools,
                       *self.webbar.navigation, *self.webbar.extras):
            button.get_style_context().add_provider(feedback, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        # Give the floating strip its own event window for GTK tooltip lookup.
        self.controls_host = Gtk.EventBox()
        self.controls_host.set_no_show_all(True)
        self.controls_host.add(self.controls)
        self.overlay.add_overlay(self.controls_host)
        self.controls.show_all()
        self.controls.set_no_show_all(True)
        self.controls.hide()
        self.controls.bind_property("visible", self.controls_host, "visible", GObject.BindingFlags.SYNC_CREATE)

    def _adapt_controls(self, width):
        # Only move whole groups when crossing a size threshold. Keep the
        # camera and drag grip in the strip, including on cropped blocks.
        web = self.webbar
        browser = self.active.browser
        available = min(width, self.board._size()[0])
        side = toolbar_side(width, self.board._size())
        if self.control_side != side:
            # Use the same 80–100% range as the icons, relative to the user's
            # system font even when either field moves into the overflow menu.
            self.control_side = side
            self.control_font.load_from_data(f"* {{ font-size: {side / TOOL_SIZE:.0%}; }}".encode())
        size_buttons(side, self.grip, self.pin_button, self.delete_button, self.more,
                     *self.zoom_tools, *web.navigation, *web.extras)
        groups = ((web.address, web, 1), (self.zoom_tools, self.controls, 1),
                  (web.navigation, web, 0), (web.extras, web, 2)) if browser else (
                  (self.zoom_tools, self.controls, 1), (self.version, self.controls, 3))
        room = available - 10 - sum(button.get_preferred_width()[1]
                                    for button in (self.grip, self.pin_button, self.delete_button))
        widths = [widget.get_preferred_width()[1] for widget, _, _ in groups]
        count = len(groups)
        if sum(widths) > room:
            room -= side
            while count and sum(widths[:count]) > room:
                count -= 1
        for index, (widget, inline, order) in enumerate(groups):
            parent = inline if index < count else self.overflow
            if widget.get_parent() is parent:
                continue
            self.more.set_active(False)
            widget.get_parent().remove(widget)
            if widget == web.address and parent == web:
                web.pack_start(widget, True, True, 2)
            else:
                parent.add(widget)
            parent.reorder_child(widget, order if parent == inline else index-count)
        self.more.set_visible(count < len(groups))

    def _delete(self, _):
        # Match drag-to-trash, including playback cleanup and normal undo.
        if self.active and not self.start:
            item = self.item
            self.finish(select=True)
            if item in self.board.selected_objects:
                self.board.delete_selection()

    def focus_address(self):
        entry = self.webbar.address
        if entry.get_parent() == self.overflow:
            self.more.set_active(True)
        entry.grab_focus()
        entry.select_region(0, -1)

    def _zoom(self, button, action):
        if self.active and not self.start:
            self.start = self.item, action
            self._end(None, 0, 0)

    def _ensure_engine(self):
        window = self.window
        if self.engine is None:
            try:
                self.engine = self.engine_factory(window)
            except RuntimeError as error:
                window.message(str(error), 8)
                return False
            self._make_controls()
            self.press = Gtk.GestureMultiPress.new(window)
            self.press.set_button(0)
            self.press.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            self.press.connect("pressed", self._outside)
            self.drag = Gtk.GestureDrag.new(self.overlay)
            self.drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
            self.drag.connect("drag-begin", self._begin)
            self.drag.connect("drag-update", self._update)
            self.drag.connect("drag-end", self._end)
            self.drag.connect("cancel", self._gesture_cancelled)
        return True

    def insert(self, browser=False, *, uri=None):
        if uri is not None and (not browser or not safe_url(uri)):
            return
        window = self.window
        if window.importing or window.pending_page or not window.pages or not self._ensure_engine():
            return
        window.finish_editors(deselect=True)
        window.select_tool("pointer")
        block = WebItem if browser else CalculatorItem
        size = getattr(window.prefs, block.size_preference)
        item = block.centered(self.board._geometry(), self.board._size(), size)
        placeholder(item.surface, "Loading page…" if browser else "Loading Desmos…")
        version = None if browser else window.prefs.desmos_version
        self.tabs[item.key] = self._new_tab(item, version)
        if uri is not None:
            self.tabs[item.key].uri = uri
        self.board.insert_items((item,))
        self.open(item, new=True)

    def duplicate(self, item):
        # Allocate a separate frame and identity, never a reference to the
        # source tab. Additional blocks on a page load on first use.
        tab = self.tabs.get(item.key)
        if tab:
            version, uri = tab.version, tab.uri if tab.browser else None
        elif item.key in self.pending:
            version, uri = self.pending[item.key]
        elif isinstance(item, CalculatorItem):
            version, uri = self.window.prefs.desmos_version, None
        else:
            version, uri = None, HOME
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, item.surface.get_width(), item.surface.get_height())
        label = DESMOS_VERSIONS[version][0] if version else "Browser"
        placeholder(surface, f"{label} · Double-click to open", item.crop)
        fresh = replace(item, key=WebKey(), surface=surface)
        self.pending[fresh.key] = version, uri
        return fresh

    def _new_tab(self, item, version):
        related = None
        if version is not None:
            related = next((t.web for t in self.tabs.values() if not t.browser and t.ready), None)
        tab = BrowserTab(self, self.window.pages[self.window.index], item, version, related)
        # Preserve sessions through undo. Discard them with the last history entry.
        tab.release = weakref.finalize(item.key, tab.dispose)
        tab.release.atexit = False
        return tab

    def _switch_version(self, selector):
        name = selector.get_active_id()
        old = self.active
        if not old or old.browser or name not in DESMOS_VERSIONS or name == old.version:
            return
        self.window.pins.cancel()
        key = self.item.key
        saved = self.saved.setdefault(key, {})
        new = saved.pop(name, None)
        if old.interacted and not old.failed:
            # A hidden WebView preserves unsaved expressions. Unused versions
            # cost no extra session, and all versions share one image buffer.
            old.parked = True
            old.generation += 1
            old.host.hide()
            saved[old.version] = old
        else:
            del self.tabs[key]
            old.release()
        if new is None:
            new = self._new_tab(self.item, name)
        self.active = self.tabs[key] = new
        new.parked = new.has_frame = False
        placeholder(self.item.surface, "Loading Desmos…")
        self.item.key.frame_revision += 1
        self.window.remember_option("desmos_version", name)
        self.reposition()
        if self.active:
            new.show()

    def open(self, item, *, new=False):
        if not item or self.window.importing or self.window.pending_page:
            return
        if item.key in self.pending and self._ensure_engine():
            version, uri = self.pending.pop(item.key)
            tab = self.tabs[item.key] = self._new_tab(item, version)
            if tab.browser and uri and is_web_url(uri):
                tab.uri = uri
            placeholder(item.surface, "Loading page…" if tab.browser else "Loading Desmos…", item.crop)
            item.key.frame_revision += 1
        if item.key not in self.tabs:
            return
        self.window.finish_editors()
        self.board.clear_selection()
        if not new:
            self.window.remember_option(item.size_preference, item.uncropped_size)
        self.item, self.active = item, self.tabs[item.key]
        if self.window.reports:
            self.window.reports.note("Browser editing" if self.active.browser else "Desmos editing")
        self.end_playback(self.active)
        if self.media_order:
            self.overlay.reorder_overlay(self.active.host, len(self.media_order)+1)
        self.board.calculator_frame = CalculatorFrame(self.board, item)
        self.board.queue_draw()
        self.version.set_visible(not self.active.browser)
        if not self.active.browser:
            self.version.set_active_id(self.active.version)
        self.webbar.set_visible(self.active.browser)
        for group in (self.webbar.address, self.webbar.navigation, self.webbar.extras):
            group.set_visible(self.active.browser)
        if self.active.browser:
            self.webbar.sync(self.active)
        self.controls.show()
        self.active.generation += 1
        self.reposition()
        if self.active:
            self.active.show()

    def _misdirected_press(self, event):
        # After moving a native child, a new finger press can still be
        # delivered to the old input window. Only dismiss on the board,
        # outside both the actual web rectangle and its control strip.
        if (not self.active or self.start or self.grip_contact or not finger(event)
                or self.extra.get_mapped() or not self.board.get_window()):
            return False
        _, left, top = self.board.get_window().get_origin()
        x, y = event.x_root - left, event.y_root - top
        w, h = self.board._size()
        if not (0 <= x < w and 0 <= y < h):
            return False
        if self.item.contains(x, y, self.board._geometry()):
            return False
        strip = self.controls_host
        at = strip.translate_coordinates(self.board, 0, 0)
        if not at or (0 <= x-at[0] < strip.get_allocated_width()
                      and 0 <= y-at[1] < strip.get_allocated_height()):
            return False
        self.finish()
        return True

    def _outside(self, gesture, count, x, y):
        if self.active:
            event = gesture.get_last_event(gesture.get_current_sequence())
            target = Gtk.get_event_widget(event) if event else None
            if self.window.keyboard.owns(target) or is_cursor_handle(target):
                return
            if target and (target == self.extra or target.is_ancestor(self.extra)):
                return
            if target and (target == self.controls_host or target.is_ancestor(self.controls_host)
                           or target == self.active.host or target.is_ancestor(self.active.host)):
                self._misdirected_press(event)
                return
            if target:
                if target == self.board:
                    point = self.window.translate_coordinates(self.board, round(x), round(y))
                    if point and self._action(gesture, *point):
                        return
                pointer = self.window.pointer_button
                self.finish(select=target == pointer or target.is_ancestor(pointer))

    def _action(self, gesture, x, y):
        if self.active and not self.item.contains(x, y, self.board._geometry()):
            radius = 15 if finger_gesture(gesture) else 7
            return self.board.calculator_frame.action_at(x, y, radius)

    @property
    def grip_contact(self):
        return self.grip_touch.sequence

    def _gesture_cancelled(self, *_):
        if self.grip_contact is None:
            self._cancel()

    def _begin_touch(self, widget, event):
        if not self.active or self.start or self._misdirected_press(event):
            return False
        _, left, top = self.board.get_window().get_origin()
        self.grip_origin = event.x_root, event.y_root
        self._start_drag("move", event.x_root-left, event.y_root-top)
        return True

    def _move_touch(self, widget, event):
        x, y = self.grip_origin
        self._update(None, event.x_root-x, event.y_root-y)

    def _end_touch(self, widget, event):
        x, y = self.grip_origin
        self._end(None, event.x_root-x, event.y_root-y)

    def _begin(self, gesture, x, y):
        event = gesture.get_last_event(gesture.get_current_sequence())
        target = Gtk.get_event_widget(event) if event else None
        if (self.grip_contact is not None or
                (target == self.grip and event.type == Gdk.EventType.TOUCH_BEGIN)):
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        if self.active and target == self.grip:
            action = "move"
        elif target == self.board:
            action = self._action(gesture, x, y)
        else:
            action = None
        if not action:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._start_drag(action, x, y, edge_tap=target == self.board and finger_gesture(gesture))

    def _start_drag(self, action, x, y, *, edge_tap=False):
        self.start = self.item, action
        self.move_origin = x, y
        # The touch halo outside the frame doubles as a dismissal target.
        # Wait for real motion before starting expensive live resize work.
        self.edge_tap = edge_tap
        if edge_tap:
            return
        if action == "move":
            self.grip.set_state_flags(Gtk.StateFlags.ACTIVE, False)
            at = self.controls_host.translate_coordinates(self.board, 0, 0)
            if at:
                left, top, *_ = self.item.rect(self.board._geometry())
                self.grip_offset = at[0] - left, at[1] - top
        if self.active.browser and action in ("n", "s", "e", "w", "nw", "ne", "sw", "se"):
            # Keep the media surface mapped. A WebKit snapshot or a stream of
            # video reallocations during the drag can stall the web process.
            self.scaling = True
        elif action in ("nw", "ne", "sw", "se") and self.active.ready:
            self._preview_scale()

    def _preview_scale(self):
        # One asynchronous capture per drag. While it is in flight leave the
        # view at its original size so that the snapshot cannot race a reflow.
        start = self.start
        self.scaling = True

        def received(image):
            if self.start is not start:
                return
            if image is None:
                self.scaling = False
                self.reposition()
                return
            self.board.calculator_frame.preview = image
            # Keep the live page mapped and focused without covering the preview.
            host = self.active.host
            _, _, w, h = self.positions[host]
            self.positions[host] = -w-1, -h-1, w, h
            self.overlay.queue_allocate()
            self.board.queue_draw()

        self.active.web.snapshot(received)

    def _end_preview(self):
        if self.scaling:
            self.scaling = False
            self.board.calculator_frame.preview = None
            self.reposition()
            self.board.queue_draw()

    def _update(self, gesture, dx, dy, *, final=False):
        if not self.start or (gesture is not None and self.grip_contact is not None):
            return
        initial, action = self.start
        if self.edge_tap:
            if not self.board.drag_check_threshold(0, 0, round(dx), round(dy)):
                return
            self._start_drag(action, *self.move_origin)
        if action == "move":
            self.board.trash.track(self.move_origin, dx, dy, item=initial)
            # Follow the finger immediately. Only commit moves that passed
            # the same threshold as the other objects at least once.
            if final and not self.board.trash.active:
                return
        geo = self.board._geometry()
        draft = transformed(initial, geo, action, dx, dy, preview=not final)
        if self._fits(draft, geo):
            if action == "move" and not final:
                if draft.viewport(geo)[0] == self.item.viewport(geo)[0]:
                    return
            self.item = self.board.calculator_frame.item = draft
            if self.scaling:
                if self.active.browser:
                    # Clip the original live viewport inside the moving outline.
                    # Release commits one new WebKit layout, even for a long drag.
                    x, y, width, height = draft.viewport(geo)[0]
                    _, _, w, h = initial.viewport(geo)[0]
                    rect = x, y, min(width, w), min(height, h)
                    if self.active.magnifier is not None and self.active.magnifier.get_visible():
                        rect = visible_rect(rect, self.board._size()) or (-1, -1, 1, 1)
                    self.positions[self.active.host] = rect
                self.overlay.queue_allocate()
            elif action == "move" and not final:
                # Translation does not change toolbar size or overflow groups.
                self._place(self.active, draft)
            else:
                self.reposition()
            self.board.queue_draw()

    def _release_grip(self):
        self.grip_touch.reset()
        self.grip.unset_state_flags(Gtk.StateFlags.ACTIVE)
        self.grip_offset = None
        self.overlay.queue_allocate()

    def _end(self, gesture, dx, dy):
        if not self.start or (gesture is not None and self.grip_contact is not None):
            return
        self._update(gesture, dx, dy, final=True)
        if self.edge_tap:
            self.start = None
            self.edge_tap = False
            self.finish()
            return
        initial, action = self.start
        if action == "move":
            if not self.board.trash.active:
                self._cancel()
                return
            if target := self.board.trash.drop():
                self.finish(select=True)
                target()
                return
            self._release_grip()
        self.start = None
        self._end_preview()
        if (initial.viewport(self.board._geometry()) != self.item.viewport(self.board._geometry())
                or initial.layout_width != self.item.layout_width or initial.layout_height != self.item.layout_height):
            self.board._commit_pointer(ItemChange(initial, self.item), ())
        else:
            self.item = self.board.calculator_frame.item = initial
            self.reposition()
        if self.active:
            self.active.view.grab_focus()

    def _cancel(self, *_):
        self.edge_tap = False
        if self.start:
            if self.start[1] == "move":
                self._release_grip()
                self.board.trash.reset()
            self.item = self.board.calculator_frame.item = self.start[0]
            self.start = None
            self._end_preview()
            self.reposition()
            self.board.queue_draw()

    def _fits(self, item, geometry, tab=None):
        width = item.viewport(geometry)[2]
        height = width * item.layout_height / item.layout_width
        return width >= 80 and height >= 30 and (
            not isinstance(item, CalculatorItem) or
            max(width, height) * (tab or self.active).view.get_scale_factor() <= MAX_NATIVE_EDGE)

    def _position(self, overlay, child, allocation):
        if self.active and child in (self.controls_host, self.controls):
            _, size = child.get_preferred_size()
            width = size.width
            if self.active.browser and self.webbar.address.get_parent() == self.webbar:
                block_width = round(self.item.rect(self.board._geometry())[2])
                width = min(self.board._size()[0], max(width, min(640, block_width)))
            allocation.width, allocation.height = width, size.height
            allocation.x, allocation.y = self.board.calculator_frame.strip(width, size.height, self.grip_offset)
            return True
        if child not in self.positions:
            return False
        allocation.x, allocation.y, allocation.width, allocation.height = self.positions[child]
        return True

    def _draw_media_layer(self, widget, cr, damage=None):
        # A live WebView sits above the normal canvas. Restore only what
        # belongs above it, once per pixel even where two videos overlap.
        items = self.board.visible_items()
        covered = cairo.Region()
        for index in range(len(items)-1, -1, -1):
            item = items[index]
            if not isinstance(item, WebItem):
                continue
            tab = self.tabs.get(item.key)
            if tab not in self.playback:
                continue
            area = cairo.Region(cairo.RectangleInt(*self.positions[tab.host]))
            area.subtract(covered)
            if damage is not None:
                # Test only the exposed part, but repaint that entire part:
                # a native upload replaces all pixels, including clear ones.
                dirty = area.copy()
                dirty.intersect(damage)
                if dirty.is_empty():
                    covered.union(area)
                    continue
            if getattr(tab.web, "direct", False) is True and tab.web.paint_overlay(
                    self.positions[tab.host], items[index+1:], area):
                covered.union(area)
                continue
            if cr is None or area.is_empty():
                continue
            covered.union(area)
            cr.save()
            Gdk.cairo_region(cr, area)
            cr.clip()
            if cr.copy_clip_rectangle_list():
                if hasattr(tab.web, "paint_frame"):
                    tab.web.paint_frame(cr, self.positions[tab.host])
                self.board.paint_content(cr, items[index+1:])
            cr.restore()
        return True

    # A GtkOverlay child can cover the native HWND even if it is
    # transparent to GTK. In native mode, invalidate without showing it.
    def queue_draw(self, *_):
        self.ink_damage = None  # Full redraw supersedes all queued damage.
        self._schedule_ink()

    def queue_draw_area(self, x, y, width, height):
        if width <= 0 or height <= 0:
            return
        if not self.ink_pending:
            self.ink_damage = cairo.Region()
        if self.ink_damage is not None:
            self.ink_damage.union(cairo.RectangleInt(x, y, width, height))
            if self.ink_damage.num_rectangles() > 32:
                self.ink_damage = cairo.Region(self.ink_damage.get_extents())
        self._schedule_ink()

    def _schedule_ink(self):
        if not self.ink_pending:
            self.ink_pending = True
            GLib.idle_add(self._upload_ink, priority=GLib.PRIORITY_HIGH_IDLE)

    def _upload_ink(self):
        self.ink_pending = False
        damage, self.ink_damage = self.ink_damage, None
        if self.board.playback_layer is self:
            self._draw_media_layer(None, None, damage)
        return False

    def _stack_media(self, order):
        rects = tuple(self.positions[tab.host] for tab in order)
        moved = rects != self.media_rects
        self.media_rects = rects
        if self.media_order == order:
            if moved and self.board.playback_layer is self:
                # A moved video can uncover another video's ink.
                self.queue_draw()
            return
        self.media_order = order
        if not order:
            self.board.playback_layer = None
            if self.media_layer is not None:
                self.media_layer.hide()
            return
        if all(getattr(tab.web, "direct", False) is True for tab in order):
            if self.media_layer is not None:
                self.media_layer.hide()
            for tab in reversed(order):
                self.overlay.reorder_overlay(tab.host, 0)
            self.board.playback_layer = self
            self.queue_draw()
            return
        if self.media_layer is None:
            layer = self.media_layer = Gtk.DrawingArea()
            layer.set_has_window(False)
            layer.set_app_paintable(True)
            layer.set_no_show_all(True)
            layer.connect("draw", self._draw_media_layer)
            self.overlay.add_overlay(layer)
            self.overlay.set_overlay_pass_through(layer, True)
        self.board.playback_layer = self.media_layer
        self.overlay.reorder_overlay(self.media_layer, 0)
        for tab in reversed(order):
            self.overlay.reorder_overlay(tab.host, 0)
        self.media_layer.show()
        self.media_layer.queue_draw()

    def sync_playback(self):
        if not self.playback:
            self._stack_media(())
            return
        board = self.board
        visible = {self.tabs.get(item.key): item for item in board.visible_items()
                   if isinstance(item, WebItem)}
        drag = board._selection.drag
        for tab in tuple(self.playback):
            item = visible.get(tab)
            if item is None or not self.window.is_current_page(tab.page()):
                tab.capture()
                continue
            if ((board.crop and board.crop.original is item)
                    or (drag and drag.moving and item in board.selected_objects)
                    or not self._fits(item, board._geometry(), tab)):
                # Use the existing preview for the transform, without muting
                # or losing track of the playing view when the drag ends.
                tab.hide_magnifier()
                self.positions[tab.host] = (-799, -499, 800, 500)
                self.overlay.queue_allocate()
            else:
                self._place(tab, item)
        self._stack_media(tuple(tab for tab in visible if tab in self.playback))

    def end_playback(self, tab):
        self.playback.discard(tab)
        if tab in self.media_order:
            self._stack_media(tuple(other for other in self.media_order if other is not tab))

    def reposition(self):
        self.sync_playback()
        if not self.active:
            return
        if self.scaling:
            return
        if self.controls:
            self._adapt_controls(self.item.rect(self.board._geometry())[2])
        width = self.item.viewport(self.board._geometry())[2]
        # Bound browser allocation at extreme board zoom without distorting the crop.
        if not self._fits(self.item, self.board._geometry()):
            too_small = width < 80 or width*self.item.layout_height/self.item.layout_width < 30
            self.finish(select=True)
            self.window.message("Zoom in to edit this block." if too_small else "Zoom out to edit this block.")
            return
        self._place(self.active, self.item)

    def _place(self, tab, item):
        geometry = self.board._geometry()
        rect, offset, width = item.viewport(geometry)
        if item.group_clip:
            # Clip the native video host as well as its still frame. Keep the
            # original browser layout and playback session behind the crop.
            x, y, w, h = rect
            left, top, cw, ch = clip_rect(item.group_clip, geometry)
            right, bottom = min(x+w, round(left+cw)), min(y+h, round(top+ch))
            left, top = max(x, round(left)), max(y, round(top))
            if right <= left or bottom <= top:
                tab.hide_magnifier()
                self.positions[tab.host] = (-799, -499, 800, 500)
                self.overlay.queue_allocate()
                return
            offset = offset[0]+x-left, offset[1]+y-top
            rect = left, top, right-left, bottom-top
        tab.layout_width, tab.layout_height = item.layout_width, item.layout_height
        height = width * item.layout_height / item.layout_width
        scale = tab.view.get_scale_factor()
        if tab.browser and max(width, height) * scale > MAX_NATIVE_EDGE:
            clipped = visible_rect(rect, self.board._size())
            if clipped:
                origin = rect[0]+offset[0]-clipped[0], rect[1]+offset[1]-clipped[1]
                tab.magnify(clipped, origin, width, height, scale)
                rect = clipped
            else:
                tab.hide_magnifier()
                rect = (-799, -499, 800, 500)
        else:
            if tab.browser:
                tab.hide_magnifier()
            tab.resize(width, offset)
        if self.positions.get(tab.host) != rect:
            self.positions[tab.host] = rect
            self.overlay.queue_allocate()

    def restore_layout(self, item):
        # History shares the session and buffer. Re-render the current equations
        # at the restored layout rather than stretching a differently sized frame.
        tab = self.tabs.get(item.key)
        if not tab or (tab.layout_width, tab.layout_height) == (item.layout_width, item.layout_height):
            return
        tab.layout_width, tab.layout_height = item.layout_width, item.layout_height
        if tab in self.playback:
            self.sync_playback()
        elif tab.ready:
            tab.host.show()
            tab.capture(refresh=True)

    def finish(self, select=False):
        if self.active is None:
            return
        self.window.pins.cancel()
        self._cancel()
        tab, item = self.active, self.item
        if hasattr(self, "more"):
            self.more.set_active(False)
        self.controls.hide()
        self.board.calculator_frame = self.start = None
        self.active = self.item = None
        self.board.queue_draw()
        if (tab.browser and tab.ready
                and (tab.playing or tab.web.playing_audio())):
            self.playback.add(tab)
            tab.capture(keep_live=True)
            self.sync_playback()
        else:
            tab.capture()
        if select and item in self.board.visible_items():
            self.board._selection.select((item,))
        self.board.grab_focus()

    def close(self):
        self.media_order = ()
        self.board.playback_layer = None
        self.board.calculator_frame = self.start = None
        self.active = self.item = None
        for tab in list(self.tabs.values()):
            tab.release()
        for versions in list(self.saved.values()):
            for tab in versions.values():
                tab.release()
        self.playback.clear()
        self.saved.clear()
        self.pending.clear()
        self.tabs.clear()


class BrowserTab:
    """One live page. Its full viewport survives cropping and page switches."""
    def __init__(self, editor, page, item, version, related=None):
        self.version = version
        self.browser = browser = version is None
        self.filtering = self.waiting = False
        self.parked = self.interacted = False
        self.uri = HOME if browser else DESMOS_VERSIONS[version][1]
        self.editor, self.page = editor, weakref.ref(page)
        self.key, self.surface = weakref.ref(item.key), item.surface
        self.ready = self.failed = self.disposed = self.has_frame = False
        self.capture_token = None
        self.timeout = self.generation = 0
        self.viewport = None
        self.layout_width, self.layout_height = 800, 500
        self.web = self.magnifier = None
        self.host = Gtk.Stack()
        self.host.set_no_show_all(True)
        self.layout = Gtk.Layout()
        self._install_view(related)
        self.layout.show_all()
        self.host.add_named(self.layout, "browser")
        error = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        error.set_valign(Gtk.Align.CENTER)
        label = Gtk.Label(label="Unable to open this page. Check the address and your connection."
                          if browser else LOAD_ERROR)
        self.error_label = label
        label.set_line_wrap(True)
        label.set_max_width_chars(30)
        label.set_justify(Gtk.Justification.CENTER)
        error.pack_start(label, False, False, 0)
        retry = Gtk.Button(label="Try again")
        retry.set_tooltip_text("Retry")
        retry.set_halign(Gtk.Align.CENTER)
        retry.get_style_context().add_class("primary")
        retry.connect("clicked", lambda *_: self.load())
        error.pack_start(retry, False, False, 0)
        panel = Gtk.EventBox()
        panel.get_style_context().add_class("shape-appearance")
        panel.connect("draw", self._paint_error)
        panel.add(error)
        panel.show_all()
        self.host.add_named(panel, "error")
        self.host.set_homogeneous(False)
        editor.overlay.add_overlay(self.host)
        editor.overlay.reorder_overlay(self.host, 0)
        self.crashed = False

    @property
    def view(self):
        return self.web.widget

    def _install_view(self, related=None):
        self.playing = False
        self.web = self.editor.engine.new_view(self, related)
        self.view.connect("event", self._track_input)
        self.layout.put(self.view, 0, 0)
        if self.magnifier is not None:
            self.magnifier.watch_view()

    def media_changed(self, playing):
        self.playing = playing
        if self.magnifier is not None:
            self.magnifier.request_frame()
        if not self.playing and self in self.editor.playback:
            self.capture()

    def terminated(self):
        self.crashed = self.browser
        if self.editor.active is self:
            self.editor._cancel()
        self._failed(reason="The web process stopped unexpectedly.")

    def _replace_view(self):
        # A terminated process can leave the old media surface blank on reload.
        old = self.view
        self._install_view()
        old.destroy()
        self.view.show()
        self.crashed = self.filtering = False
        self.viewport = None
        self.editor.reposition()

    def _track_input(self, view, event):
        if event.type in (Gdk.EventType.KEY_PRESS, Gdk.EventType.BUTTON_PRESS,
                          Gdk.EventType.TOUCH_BEGIN, Gdk.EventType.SCROLL):
            self.interacted = True
            self.editor.window.files.changed()
        return False

    @staticmethod
    def _paint_error(panel, cr):
        # Keep the message legible over the last captured image in either theme.
        color = panel.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        shade = .15 if color.green > .5 else .97
        cr.set_source_rgb(shade, shade, shade)
        cr.paint()
        return False

    def progress_changed(self):
        if self.editor.active is self:
            self.editor.webbar.progress(self)

    def uri_changed(self, uri):
        # Keep the failed destination when a provisional load reverts the URL.
        if not self.failed and is_web_url(uri):
            self.uri = uri
            self.editor.webbar.sync(self)

    def allows_navigation(self, uri):
        return is_web_url(uri) if self.browser else (uri or "").split("#")[0] == self.uri

    def open_link(self, uri):
        if self.browser and is_web_url(uri):
            self.load(uri)

    def _cancel_timeout(self):
        if self.timeout:
            GLib.source_remove(self.timeout)
            self.timeout = 0

    def load_started(self):
        if self.editor.active is self:
            self.editor.window.keyboard.web_leaving(self.view)
            self.editor.window.pins.cancel()
        if self.browser:
            self.playing = False
            if self in self.editor.playback:
                self.editor.end_playback(self)
                self.web.mute(True)
                self.host.hide()
            self.ready = self.failed = False
            self.host.set_visible_child_name("browser")
            self._watch_load()

    def load_committed(self, uri):
        if self.browser and not self.failed:
            # A site may continue loading video, ads or other resources long
            # after the document is usable. Only time out the initial response.
            self._cancel_timeout()
            self.ready = True
            self.uri_changed(uri)

    def load_finished(self, uri):
        if not self.failed and (self.browser or self.allows_navigation(uri)):
            self._cancel_timeout()
            self.ready = True
            if self.parked:
                return
            if self.editor.active is self:
                if self.browser:
                    self.editor.webbar.sync(self)
                if not self.editor.start and (not self.browser or not self.editor.webbar.address.has_focus()):
                    self.view.grab_focus()
            elif self not in self.editor.playback:
                self.capture()

    def load_failed(self, uri, reason):
        if self.browser and not self.failed and is_web_url(uri):
            self.uri = uri
        self._failed(reason=reason)

    def _failed(self, reason=None):
        if self.disposed or self.failed:
            return True
        self._cancel_timeout()
        self.failed, self.ready = True, False
        self.editor.end_playback(self)
        if self.browser:
            self.error_label.set_text(reason or "Unable to display this type of content.")
            self.editor.webbar.sync(self)
        self.generation += 1
        self.host.set_visible_child_name("error")
        if not self.has_frame and not self.parked:
            name = "Page" if self.browser else "Desmos"
            placeholder(self.surface, name + " unavailable · Double-click to retry")
            self.publish()
        if self.editor.active is not self:
            self.host.hide()
        return True

    def _watch_load(self):
        self._cancel_timeout()

        def expired():
            self.timeout = 0
            self._failed(reason="The site took too long to respond. Check your connection and try again.")
            self.web.stop()
            return False
        self.timeout = GLib.timeout_add_seconds(45 if self.browser else 20, expired)

    def apply_filters(self):
        if not self.browser or self.disposed:
            return
        filters = self.editor.engine.filters
        enabled = self.editor.window.prefs.block_ads and filters.available
        if self.filtering == enabled:
            return
        self.web.set_filtering(enabled)
        self.filtering = enabled

    def _filters_ready(self):
        if self.disposed or not self.waiting:
            return
        self.waiting = False
        self.editor.webbar.sync(self)
        self.load()

    def load(self, uri=None):
        if uri and self.browser and is_web_url(uri):
            self.uri = uri
        if self.browser:
            if self.editor.window.prefs.block_ads and not self.editor.engine.filters.ready:
                if not self.waiting:
                    self.waiting = True
                    self.editor.engine.filters.prepare(self._filters_ready)
                return
            self.waiting = False
        if self.crashed:
            self._replace_view()
        if self.browser:
            self.apply_filters()
        self.failed = self.ready = False
        self.host.set_visible_child_name("browser")
        self._watch_load()
        self.web.load(self.uri)
        if self.editor.active is self:
            self.view.grab_focus()

    def _pass_through(self, enabled):
        if hasattr(self.web, "set_interactive"):
            self.web.set_interactive(not enabled)
        self.editor.overlay.set_overlay_pass_through(self.host, enabled)
        # GTK's overlay flag leaves the nested windows of the stack, layout
        # and WebView interactive. Pass events through the entire subtree.
        if self.host.get_realized():
            windows = list(self.host.get_window().get_children())
            while windows:
                window = windows.pop()
                window.set_pass_through(enabled)
                windows.extend(window.get_children())

    def show(self):
        self.host.set_opacity(1)
        self._pass_through(False)
        self.host.show()
        if self.browser:
            self.web.mute(False)
        if not self.ready and not self.timeout:
            self.load()
        else:
            self.view.grab_focus()

    def magnify(self, rect, origin, width, height, scale):
        # Retain a mapped corner of the real view so video keeps advancing.
        # Its CSS dimensions stay constant as the board pans or zooms.
        factor = 1600 / (max(width, height)*scale)
        w = max(1, round(width*factor))
        h = max(1, round(w*self.layout_height/self.layout_width))
        self.resize(w, (1-w, 1-h))
        if self.magnifier is None:
            self.magnifier = Magnifier(self)
        self.magnifier.place(rect, origin, width, height)

    def hide_magnifier(self):
        if self.magnifier is not None:
            self.magnifier.hide()

    def resize(self, width, offset, nudge=0):
        width = round(width)
        zoom = width / self.layout_width
        height = max(1, round(zoom * self.layout_height))
        viewport = width, height, zoom, offset, nudge
        if self.viewport == viewport:
            return
        self.viewport = viewport
        self.layout.move(self.view, *offset)
        self.web.set_zoom(zoom)
        width += nudge
        self.view.set_size_request(width, height)
        if self.view.get_mapped():
            rect = Gdk.Rectangle()
            rect.x, rect.y = offset
            rect.width, rect.height = width, height
            self.view.size_allocate(rect)

    def publish(self, *, changed=True):
        key = self.key()
        if key is not None:
            key.frame_revision += 1
        window, page = self.editor.window, self.page()
        if page in window.pages:
            if changed:
                window.files.changed()
            window.refresh_thumbnail(page)
            if window.is_current_page(page):
                self.editor.board.queue_draw()

    @property
    def capturing(self):
        return not self.disposed and self.capture_token == self.generation

    def capture(self, refresh=False, keep_live=False):
        # Keep the view mapped only until the asynchronous snapshot completes.
        # WebKit suspends graph redraws in a fully occluded view. During
        # reflow let just one corner pixel intersect the canvas, keeping the
        # full viewport and leaving the rest of the board free for the pen.
        if not keep_live:
            # The native child can be larger than the offscreen allocation.
            # Keep it mapped for capture but never paint a second copy.
            self.host.set_opacity(0)
            self.hide_magnifier()
            self.editor.end_playback(self)
            if self.browser:
                self.web.mute(True)
            self.editor.positions[self.host] = (-799, -499, 800, 500) if refresh else (-810, -510, 800, 500)
            self.editor.overlay.queue_allocate()
        if self.editor.active is not self:
            self._pass_through(True)
        if self.failed:
            self.host.hide()
            return
        if not self.ready:
            return
        self.generation += 1
        token = self.capture_token = self.generation
        pixels = min(2400, 3000 * self.layout_width / self.layout_height)
        target = round(pixels / self.view.get_scale_factor())

        def current():
            return not self.disposed and self.generation == token

        def received(image, preview):
            if not current():
                return
            try:
                if image is None:
                    raise ValueError("No snapshot")
                cr = cairo.Context(self.surface)
                cr.scale(2400 / image.get_width(), 1500 / image.get_height())
                cr.set_source_surface(image)
                cr.paint()
                self.has_frame = True
                self.publish(changed=self.editor.active is not self)
            except (GLib.Error, cairo.Error, ValueError):
                self.capture_token = None
                if keep_live:
                    return
                self.host.hide()
                self.editor.window.message("Capture failed. Reopen the block to try again.")
                return
            if keep_live or self.browser or not preview or image.get_width() >= pixels:
                self.capture_token = None
            if keep_live:
                return
            # Keep arbitrary sites at their live size so scroll positions and
            # responsive layouts survive leaving and reopening the block.
            if self.browser:
                self.host.hide()
            elif preview and image.get_width() < pixels:
                redraw()
            else:
                self.host.hide()
                self.resize(min(800, target), (0, 0))

        def snap(preview):
            if current():
                self.web.snapshot(lambda image: received(image, preview))
            return False

        def redraw():
            # A previously hidden calculator can resize its controls but leave
            # the plot at its old dimensions. Trigger a second layout before
            # capturing at print resolution, including on undo and redo.
            self.resize(target, (0, 0), nudge=round(target / 100))
            GLib.timeout_add(160, settle)

        def settle():
            if current():
                self.resize(target, (0, 0))
                GLib.timeout_add(650, snap, False)
            return False
        if refresh and self.browser:
            self.resize(min(800, target), (0, 0))
            GLib.timeout_add(300, snap, False)
        elif refresh:
            redraw()
        else:
            snap(True)

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        self.editor.end_playback(self)
        self._cancel_timeout()
        self.editor.positions.pop(self.host, None)
        self.host.destroy()
