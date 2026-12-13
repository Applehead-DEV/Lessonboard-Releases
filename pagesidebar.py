"""A page navigator with a viewport-sized set of native preview rows."""
import cairo
import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from documents import BlankDocument


_CSS = b"""
.lesson .page-previews { background-color: #f7faf5; border-left: 1px solid #bfcdbf; }
.lesson .page-preview { border: 1px solid transparent; border-radius: 2px; }
.lesson .page-preview.current { background-color: #e0ece0; border-color: #7d9c85; }
.lesson .page-preview button { padding: 1px 2px; min-height: 0; min-width: 0; }
.lesson .page-preview button.preview-face { padding: 1px 3px; border: 0; }
.lesson.dark .page-previews { background-color: #202732; border-color: #465469; }
.lesson.dark .page-preview.current { background-color: #304155; border-color: #7695ba; }
"""


class _PreviewRow(Gtk.Box):
    def __init__(self, sidebar, page):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.sidebar, self.page = sidebar, page
        self.surface = None
        self.requested = False
        self.index = self.selected = None
        self.y = None
        self.actions = None
        self.get_style_context().add_class("page-preview")

        self.face = Gtk.Button()
        self.face.get_style_context().add_class("preview-face")
        self.face.connect("clicked", lambda *_: sidebar.window.select_preview_page(page))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        self.image = Gtk.DrawingArea()
        self.image.connect("draw", self._draw)
        body.pack_start(self.image, True, True, 0)
        self.label = Gtk.Label()
        body.pack_end(self.label, False, False, 0)
        self.face.add(body)
        self.pack_start(self.face, True, True, 0)
        self.show_all()

    def _draw(self, area, cr):
        available_w = max(1, area.get_allocated_width() - 6)
        available_h = max(1, area.get_allocated_height() - 4)
        surface = self.surface
        if surface is None and isinstance(self.page.document, BlankDocument):
            w, h = self.page.document.width, self.page.document.height
        elif surface is None:
            w, h = 4, 3
        else:
            w, h = surface.get_width(), surface.get_height()
        scale = min(available_w / w, available_h / h)
        x = (area.get_allocated_width() - w * scale) / 2
        y = (area.get_allocated_height() - h * scale) / 2
        cr.save()
        cr.rectangle(x, y, w * scale, h * scale)
        cr.clip()
        if surface is not None:
            cr.translate(x, y)
            cr.scale(scale, scale)
            cr.set_source_surface(surface)
            cr.get_source().set_extend(cairo.EXTEND_PAD)
        elif isinstance(self.page.document, BlankDocument):
            cr.set_source_rgb(*self.page.document.rgb)
        else:
            cr.set_source_rgba(.5, .55, .53, .14)
        cr.paint()
        cr.restore()
        cr.rectangle(x + .5, y + .5, max(0, w * scale - 1), max(0, h * scale - 1))
        cr.set_source_rgba(.45, .50, .48, .78)
        cr.set_line_width(1)
        cr.stroke()
        return False

    def _action(self, icon, title, callback):
        button = Gtk.Button()
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
        button.set_tooltip_text(title)
        button.get_accessible().set_name(title)
        button.connect("clicked", lambda *_: callback(self.page))
        self.actions.pack_start(button, True, True, 0)
        return button

    def refresh_shortcuts(self):
        host = self.sidebar.window
        self.blank.set_tooltip_text(host.shortcut_hint("new_page", "Add blank page"))
        self.duplicate.set_tooltip_text(host.shortcut_hint("duplicate_page", "Duplicate page"))

    def _make_actions(self):
        host = self.sidebar.window
        self.actions = Gtk.Box(spacing=1, homogeneous=True)
        self.up = self._action("go-up-symbolic", "Move page up", lambda p: host.reorder_preview_page(p, -1))
        self.down = self._action("go-down-symbolic", "Move page down", lambda p: host.reorder_preview_page(p, 1))
        self.blank = self._action("list-add-symbolic", "Add blank page", host.insert_preview_blank)
        self.duplicate = self._action("edit-copy-symbolic", "Duplicate page", host.duplicate_preview_page)
        self.refresh_shortcuts()
        remove = self._action("user-trash-symbolic", "Remove page", host.remove_preview_page)
        remove.set_tooltip_text("Remove page (Delete)")
        if isinstance(self.page.document, BlankDocument):
            self.orientation = self._action("object-rotate-right-symbolic", "Switch page orientation",
                                            host.toggle_preview_orientation)
            self.orientation.set_always_show_image(True)
            self._orientation_hint()
            chip = self._action("applications-graphics-symbolic", "Change page background", host.choose_preview_background)
            self.swatch = Gtk.DrawingArea()
            self.swatch.set_size_request(15, 15)
            self.swatch.connect("draw", self._draw_swatch)
            chip.set_image(self.swatch)
            chip.set_always_show_image(True)
        self.actions.set_size_request(-1, self.sidebar.ACTION_HEIGHT)
        self.pack_end(self.actions, False, False, 0)
        self.actions.show_all()

    def _orientation_hint(self):
        doc = self.page.document
        title = "Switch to portrait document" if doc.width > doc.height else "Switch to widescreen"
        self.orientation.set_tooltip_text(title)
        self.orientation.get_accessible().set_name(title)

    def _draw_swatch(self, area, cr):
        size = min(14, area.get_allocated_width(), area.get_allocated_height())
        x, y = (area.get_allocated_width() - size) / 2, (area.get_allocated_height() - size) / 2
        cr.rectangle(x + .5, y + .5, size - 1, size - 1)
        cr.set_source_rgb(*self.page.document.rgb)
        cr.fill_preserve()
        cr.set_source_rgb(.48, .51, .5)
        cr.set_line_width(1)
        cr.stroke()
        return False

    def update(self, index, selected, count, busy):
        if self.index != index:
            title = f"Page {index + 1}"
            self.label.set_text(title)
            self.face.get_accessible().set_name(title)
            self.face.set_tooltip_text(f"{title} · {self.page.document.name}")
            self.index = index
        if selected != self.selected:
            if selected:
                self.get_style_context().add_class("current")
                self._make_actions()
            else:
                self.get_style_context().remove_class("current")
                if self.actions:
                    self.actions.destroy()
                    self.actions = None
            self.selected = selected
        if selected:
            self.up.set_sensitive(index > 0)
            self.down.set_sensitive(index < count - 1)
        self.set_sensitive(not busy)

    def refresh(self):
        self.image.queue_draw()
        if self.actions and isinstance(self.page.document, BlankDocument):
            self.swatch.queue_draw()
            self._orientation_hint()


class PageSidebar:
    BASE_HEIGHT = 98
    ACTION_HEIGHT = 26
    EDGE = 10

    def __init__(self, window):
        self.window, self.overlay = window, window.overlay
        self.pinned = False
        self.opened = False
        self.rows = {}
        self.timer = self.pending_update = self.pointer_check = 0
        self._last_current = None
        self._last_index = -1
        self._scroll_to_current = False
        self._focus_target = None
        self._panel_width = 146
        self._viewport_size = None

        self.frame = Gtk.EventBox()
        self.frame.set_no_show_all(True)
        self.frame.set_halign(Gtk.Align.END)
        self.frame.set_valign(Gtk.Align.FILL)
        self.frame.get_style_context().add_class("page-previews")
        self.frame.get_accessible().set_name("Page previews")
        self.scroll = Gtk.ScrolledWindow()
        self.scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scroll.set_overlay_scrolling(True)
        self.layout = Gtk.Layout()
        self.layout.set_app_paintable(True)
        self.scroll.add(self.layout)
        self.frame.add(self.scroll)
        self.overlay.add_overlay(self.frame)
        self.scroll.show_all()
        self.adjustment = self.scroll.get_vadjustment()
        self.adjustment.connect("value-changed", lambda *_: self._schedule())
        self.adjustment.connect("changed", lambda *_: self._schedule())
        self.scroll.connect("size-allocate", self._scroll_size)
        self.overlay.connect("size-allocate", self._size)
        self.overlay.connect("destroy", self._destroy)
        events = (Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.ENTER_NOTIFY_MASK |
                  Gdk.EventMask.LEAVE_NOTIFY_MASK)
        for widget in (window, window.tools, window.board, self.frame):
            widget.add_events(events)
        self.motion = Gtk.EventControllerMotion.new(window)
        self.motion.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for event in ("enter", "motion"):
            self.motion.connect(event, lambda _, x, y: self._motion(x, y))
        self.motion.connect("leave", self._leave)
        self.css = Gtk.CssProvider()
        self.css.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_screen(window.get_screen(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def _size(self, widget, allocation):
        width = min(184, max(126, round(allocation.width * .21)))
        if self._panel_width != width or self.frame.get_size_request().width != width:
            self._panel_width = width
            self.frame.set_size_request(width, -1)
        self._margins()

    def _scroll_size(self, widget, allocation):
        size = allocation.width, allocation.height
        if size != self._viewport_size:
            self._viewport_size = size
            self._schedule()

    def _margins(self):
        host = self.window
        full = host.presenting
        side = host.prefs.toolbar
        top = host.header.get_allocated_height() if full else 0
        if full and side == "top":
            top += host.tools.get_allocated_height()
        bottom = host.footer.get_allocated_height() if full else 0
        end = host.tools.get_allocated_width() if full and side == "right" else 0
        self.frame.set_margin_top(max(0, top))
        self.frame.set_margin_bottom(max(0, bottom))
        self.frame.set_margin_end(max(0, end))

    def _near(self, x, y):
        if x is None or not self.window.pages or not self.window.get_mapped():
            return False
        point = self.window.translate_coordinates(self.overlay, round(x), round(y))
        if point is None:
            return False
        u, v = point
        w, h = self.overlay.get_allocated_width(), self.overlay.get_allocated_height()
        if not self.frame.get_margin_top() <= v < h - self.frame.get_margin_bottom():
            return False
        right = w - self.frame.get_margin_end()
        if self.opened and right - self._panel_width <= u < right:
            return True
        if self.window.prefs.toolbar == "right":
            # Leave the top of the physical right edge to the dock's tool buttons.
            # The remaining edge opens previews just inside that dock.
            children = self.window.tools.get_children()
            bottom = self.frame.get_margin_top()
            if children:
                last = children[-1]
                location = last.translate_coordinates(self.overlay, 0, last.get_allocated_height())
                if location:
                    bottom = max(bottom, location[1])
            outer = w if self.window.presenting else w + self.window.tools.get_allocated_width()
            if v >= bottom and right - self.EDGE <= u < outer:
                return True
        return right - self.EDGE <= u < right

    def _motion(self, x, y):
        if self.pinned:
            return
        if self._near(x, y):
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            if not self.opened:
                self._open()
        elif self.opened and not self.timer:
            self.timer = GLib.timeout_add(450, self._hide_if_away)

    def _leave(self, *_):
        self._motion(None, None)
        if not self.pointer_check:
            self.pointer_check = GLib.idle_add(self._check_pointer)

    def _check_pointer(self):
        self.pointer_check = 0
        point = self._pointer()
        if point:
            self._motion(*point)
        return GLib.SOURCE_REMOVE

    def _pointer(self):
        device = self.window.get_display().get_default_seat().get_pointer()
        surface = self.window.get_window()
        if device and surface:
            child, _, _ = device.get_window_at_position_double()
            if child and child.get_toplevel() == surface:
                _, x, y, _ = surface.get_device_position_double(device)
                return x, y
        return None

    def _hide_if_away(self):
        self.timer = 0
        point = self._pointer()
        if point and self._near(*point):
            return GLib.SOURCE_REMOVE
        self._close()
        return GLib.SOURCE_REMOVE

    def contains_pointer(self):
        """Exclude the edge trigger and the delayed hide after leaving the panel."""
        if not self.opened or not self.frame.get_mapped():
            return False
        point = self._pointer()
        origin = self.frame.translate_coordinates(self.window, 0, 0)
        if point is None or origin is None:
            return False
        x, y = point[0] - origin[0], point[1] - origin[1]
        return 0 <= x < self.frame.get_allocated_width() and 0 <= y < self.frame.get_allocated_height()

    def toggle(self):
        self.window.remember_option("pin_previews", not self.pinned)
        if self.pinned:
            self._close()
        elif self.window.pages:
            self.pinned = True
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            self._open()

    def _open(self):
        self.opened = True
        self._margins()
        self._scroll_to_current = True
        self.frame.show()
        self.sync()

    def _close(self):
        self.pinned = False
        self.opened = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        focus = self.window.get_focus()
        restore_focus = focus and (focus == self.frame or focus.is_ancestor(self.frame))
        self.frame.hide()
        for row in self.rows.values():
            row.destroy()
        self.rows.clear()
        self._visibility_changed()
        self._focus_target = self._last_current = None
        self._last_index = -1
        if restore_focus:
            self.window.board.grab_focus()

    def sync(self):
        if self.window.pages and self.window.prefs.pin_previews and not self.pinned:
            self.pinned = True
            self._open()
            return
        if not self.opened:
            return
        if not self.window.pages:
            self._close()
            return
        current = self.window.pages[self.window.index]
        if current is not self._last_current or self.window.index != self._last_index:
            self._scroll_to_current = True
        self._last_current = current
        self._last_index = self.window.index
        self._schedule()

    def _schedule(self):
        if self.opened and not self.pending_update:
            self.pending_update = GLib.idle_add(self._update)

    def _row_y(self, i):
        return i * self.BASE_HEIGHT + (self.ACTION_HEIGHT if i > self.window.index else 0)

    def _index_at(self, y):
        current = self.window.index
        if y >= current * self.BASE_HEIGHT:
            y = max(current * self.BASE_HEIGHT, y - self.ACTION_HEIGHT)
        return int(y // self.BASE_HEIGHT)

    def visible_pages(self):
        if not self.opened:
            return ()
        top = self.adjustment.get_value()
        height = self.scroll.get_allocated_height()
        start = max(0, self._index_at(top))
        end = min(len(self.window.pages), self._index_at(top + max(1, height) - 1) + 1)
        return tuple(self.window.pages[start:end])

    def _visibility_changed(self):
        thumbnails = getattr(self.window, "thumbnails", None)
        if thumbnails:
            thumbnails.visibility_changed()

    def _update(self):
        self.pending_update = 0
        if not self.opened or not self.window.pages:
            return GLib.SOURCE_REMOVE
        pages, index = self.window.pages, self.window.index
        width = max(1, self.scroll.get_allocated_width() - 2)
        height = self.scroll.get_allocated_height()
        if width <= 1 or height <= 1:
            return GLib.SOURCE_REMOVE
        total = len(pages) * self.BASE_HEIGHT + self.ACTION_HEIGHT
        if self.layout.get_size() != (width, total):
            self.layout.set_size(width, total)
        if self._scroll_to_current:
            y = self._row_y(index)
            bottom = y + self.BASE_HEIGHT + self.ACTION_HEIGHT
            top = self.adjustment.get_value()
            # Gtk.Layout updates its adjustment upper bound on the next allocation.
            if self.adjustment.get_upper() >= total or total <= height:
                self.adjustment.set_value(max(0, min(top, y)) if y < top else max(top, bottom - height))
                self._scroll_to_current = False
            elif y >= height:
                self.layout.queue_resize()
                return GLib.SOURCE_REMOVE
        start = self._index_at(self.adjustment.get_value())
        visible = self.visible_pages()
        wanted = set(visible)
        if self.rows.keys() != wanted:
            self._visibility_changed()
        for page in self.rows.keys() - wanted:
            self.rows.pop(page).destroy()
        for i, page in enumerate(visible, start):
            if page not in self.rows:
                row = self.rows[page] = _PreviewRow(self, page)
                row.y = self._row_y(i)
                self.layout.put(row, 1, row.y)
            row = self.rows[page]
            row.update(i, i == index, len(pages), self.window.importing)
            y = self._row_y(i)
            if row.y != y:
                row.y = y
                self.layout.move(row, 1, y)
            row_height = self.BASE_HEIGHT + (self.ACTION_HEIGHT if i == index else 0)
            if row.get_size_request() != (width-2, row_height-3):
                row.set_size_request(width-2, row_height-3)
            if not row.requested:
                row.requested = True
                surface = self.window.request_thumbnail(page)
                if surface is not None:
                    self.thumbnail_ready(page, surface)
        if self._focus_target is pages[index] and pages[index] in self.rows:
            self.rows[pages[index]].face.grab_focus()
            self._focus_target = None
        return GLib.SOURCE_REMOVE

    def navigate_offset(self, step):
        if not self.opened or not self.window.pages or self.window.importing:
            return False
        current = self.window.target
        dest = min(len(self.window.pages) - 1, max(0, current + step))
        self._focus_target = self.window.pages[dest]
        self._scroll_to_current = True
        if dest != current:
            self.window.select_preview_page(self.window.pages[dest])
        self._schedule()
        return True

    def thumbnail_ready(self, page, surface):
        row = self.rows.get(page)
        if row:
            row.surface = surface
            row.refresh()

    def invalidate_thumbnail(self, page):
        row = self.rows.get(page)
        if row:
            row.surface = None
            row.requested = False
            row.refresh()
            self._schedule()

    def _destroy(self, *_):
        self.opened = False
        for source in (self.timer, self.pending_update, self.pointer_check):
            if source:
                GLib.source_remove(source)
        self.timer = self.pending_update = self.pointer_check = 0
        Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.css)
