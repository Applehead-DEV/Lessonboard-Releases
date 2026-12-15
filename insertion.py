"""Clipboard, drop, and local file insertion into the current lesson page."""
from dataclasses import replace
from pathlib import Path

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from boardclipboard import BoardClipboard
from documents import IMAGE_LONG_EDGE, MAX_SOURCE_PIXELS, ImageDocument, PdfDocument, open_document
from pageitems import ImageItem
from shortcuts import cancel_on_escape, dialog_button


def _pdf_image(document, index):
    surface = document.render(index)
    return ImageItem(surface, (0, 0), 1, links=document.links(index))


def image_surface(pixbuf):
    width, height = pixbuf.get_width(), pixbuf.get_height()
    if width * height > MAX_SOURCE_PIXELS:
        raise ValueError("This image exceeds 64 megapixels. Resize it before inserting.")
    scale = min(1, IMAGE_LONG_EDGE / max(width, height))
    if scale < 1:
        width, height = max(1, round(width * scale)), max(1, round(height * scale))
        pixbuf = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
    cr.paint()
    return surface


class PdfPagePicker(Gtk.Dialog):
    """Browse six page previews at a time, even for a long PDF."""
    def __init__(self, window, doc):
        super().__init__(title=f"Add from {doc.name}", transient_for=window,
                         modal=True, destroy_with_parent=True)
        self.host = window
        self.doc = doc
        self.first = 0
        self.choice = None
        self.job = None
        dialog_button(self, "Cancel", Gtk.ResponseType.CANCEL)
        self.connect("key-press-event", cancel_on_escape)
        dialog_button(self, "Add all as separate pages", Gtk.ResponseType.APPLY)
        content = self.get_content_area()
        content.set_border_width(10)
        self.grid = Gtk.Grid(column_spacing=6, row_spacing=6)
        content.add(Gtk.Label(label="Choose one page to place here, or add the entire PDF."))
        content.add(self.grid)
        nav = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        content.add(nav)
        self.previous = Gtk.Button.new_with_label("Previous")
        self.next = Gtk.Button.new_with_label("Next")
        self.previous.set_tooltip_text("Previous pages")
        self.next.set_tooltip_text("Next pages")
        self.range = Gtk.Label()
        for child in (self.previous, self.range, self.next):
            nav.add(child)
        self.previous.connect("clicked", lambda *_: self.show_batch(self.first - 6))
        self.next.connect("clicked", lambda *_: self.show_batch(self.first + 6))
        self.connect("destroy", self.cancel_job)
        self.show_batch(0)

    def cancel_job(self, *_):
        if self.job:
            self.job.cancel()
            self.job = None

    def show_batch(self, first):
        self.cancel_job()
        self.first = first
        end = min(first + 6, self.doc.count)
        self.previous.set_sensitive(first > 0)
        self.next.set_sensitive(end < self.doc.count)
        self.range.set_text(f"{first + 1}–{end} of {self.doc.count}")
        for child in self.grid.get_children():
            child.destroy()
        images = []
        for index in range(first, end):
            button = Gtk.Button()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            image = Gtk.Image()
            image.set_size_request(110, 90)
            box.add(image)
            box.add(Gtk.Label(label=f"Page {index + 1}"))
            button.add(box)
            title = f"Insert page {index + 1}"
            button.set_tooltip_text(title)
            button.get_accessible().set_name(title)
            button.connect("clicked", self.pick, index)
            self.grid.attach(button, (index-first) % 3, (index-first) // 3, 1, 1)
            images.append(image)
        self.grid.show_all()
        def render():
            return [self.doc.render(i, max_edge=90) for i in range(first, end)]
        def displayed(job):
            if job is self.job:
                try:
                    for widget, surface in zip(images, job.result()):
                        widget.set_from_surface(surface)
                except Exception as error:
                    self.host.message(str(error))
        self.job = self.host.executor.submit(render)
        self.host.on_result(self.job, displayed)

    def pick(self, _, index):
        self.choice = index
        self.response(Gtk.ResponseType.OK)


class PageInsertion:
    URI, IMAGE, TEXT = range(3)

    def __init__(self, window):
        self.window = window
        self.board = window.board
        self.clipboard = BoardClipboard(self.board)
        targets = Gtk.TargetList.new([])
        targets.add_image_targets(self.IMAGE, False)
        targets.add_uri_targets(self.URI)
        targets.add_text_targets(self.TEXT)
        self.board.drag_dest_set(Gtk.DestDefaults.MOTION | Gtk.DestDefaults.HIGHLIGHT, [], Gdk.DragAction.COPY)
        self.board.drag_dest_set_target_list(targets)
        self.board.connect("drag-drop", self.drop)
        self.board.connect("drag-data-received", self.received)

    def current_page(self):
        w = self.window
        return w.pages[w.index] if w.pages else None

    def ready(self):
        w = self.window
        return not (w.closed or w.importing or w.pending_page or w.chooser or w.color_dialog)

    def drop(self, board, context, x, y, time):
        target = board.drag_dest_find_target(context, None)
        if not self.ready() or not target or target.name() == "NONE":
            return False
        board.drag_get_data(context, target, time)
        return True

    def received(self, _, context, x, y, data, info, time):
        success = self.ready() and data.get_length() > 0
        if success:
            if info == self.URI:
                success = self.uris(data.get_uris(), (x, y))
            elif info == self.IMAGE:
                success = self.pixbuf(data.get_pixbuf(), (x, y))
            else:
                success = self.place(data.get_text(), (x, y))
        Gtk.drag_finish(context, bool(success), False, time)

    def uris(self, uris, point):
        paths = [Gio.File.new_for_uri(uri).get_path() for uri in uris or ()]
        if not paths or not all(paths):
            self.window.message("Choose a local image or PDF file.")
            return False
        self.files(paths, point)
        return True

    def pixbuf(self, pixbuf, point):
        if pixbuf is None:
            return False
        try:
            return self.place(image_surface(pixbuf), point)
        except (ValueError, cairo.Error) as error:
            self.window.message(str(error))
            return False

    def can_copy_selection(self):
        return bool(self.board.selected_objects)

    def copy_selection(self):
        return self.can_copy_selection() and self.clipboard.copy()

    def pointer_on_page(self):
        board = self.board
        window = board.get_window()
        if self.current_page() is None or window is None:
            return None
        device = board.get_display().get_default_seat().get_pointer()
        if device:
            surface, x, y = device.get_window_at_position_double()
            if surface == window:
                ox, oy, pw, ph = board._geometry()
                if ox <= x <= ox + pw and oy <= y <= oy + ph:
                    return x, y
        return None

    def paste(self, *, in_place=False):
        if not self.ready():
            return
        page = self.current_page()
        point = None if in_place else self.pointer_on_page()
        clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        def receive(method):
            def received(_, value, *args):
                if self.ready() and self.current_page() is page:
                    method(value, point)
            return received
        def targets_ready(cb, targets, *args):
            if not self.ready() or self.current_page() is not page:
                return
            if self.clipboard.target in (targets or ()) and self.clipboard.snapshot:
                self.insert_on_page(lambda: self.clipboard.snapshot.paste(self.board, point, in_place=in_place))
            elif in_place:
                self.window.message("Copy a board selection to paste it in place.")
            elif Gtk.targets_include_image(targets or [], False):
                cb.request_image(receive(self.pixbuf))
            elif Gtk.targets_include_uri(targets or []):
                cb.request_uris(receive(self.uris))
            elif Gtk.targets_include_text(targets or []):
                cb.request_text(receive(self.place))
            else:
                self.window.message("Copy text, an image, or a local file first.")
        clipboard.request_targets(targets_ready)

    def place(self, content, point):
        if content is None or isinstance(content, str) and not content.strip():
            return False
        self.place_many([(content, point)])
        return True

    def place_many(self, entries):
        def insert():
            self.board.insert_items([self.position_item(content, point) for content, point in entries])
        self.insert_on_page(insert)

    def insert_on_page(self, insert):
        w, board = self.window, self.board
        created_page = not w.pages
        if created_page:
            w.add_blank_page()
        w.select_tool("pointer")
        w.close_tool_menus()
        insert()
        if created_page:
            # The blank backing page and its initial content are one add action.
            w.pages[w.index].undo_order.pop()
            w.sync()
        board.grab_focus()

    def position_item(self, content, point):
        w, board = self.window, self.board
        geo = board._geometry()
        ox, oy, pw, ph = geo
        vw, vh = board._size()
        left, top = max(0, ox), max(0, oy)
        right, bottom = min(vw, ox + pw), min(vh, oy + ph)
        if point is None:
            point = ((left + right) / 2, (top + bottom) / 2)
        if isinstance(content, str):
            item = w.text_overlay.new_item((0, 0), content)
        else:
            item = content if isinstance(content, ImageItem) else ImageItem(content, (0, 0), 1)
            width, height = item.surface.get_width(), item.surface.get_height()
            scale = min(1, .65 * (right-left) / width, .65 * (bottom-top) / height)
            item = replace(item, width=width * scale / pw)
        _, _, width, height = item.rect(geo)
        pos = (max(0, min((point[0]-ox-width/2)/pw, 1-width/pw)),
               max(0, min((point[1]-oy-height/2)/ph, 1-height/ph)))
        return replace(item, pos=pos)

    def files(self, paths, point=None, *, choose_position=False):
        if not paths or not self.ready():
            return
        window = self.window
        page = self.current_page()
        if window.open_project_files(paths):
            return
        remaining = iter(paths)
        entries = []
        documents = []
        generation = self.board.placement_generation

        def valid():
            return (self.ready() and self.current_page() is page
                    and (not choose_position or self.board.placement_generation == generation))

        def next_file():
            if not valid():
                return
            path = next(remaining, None)
            if path is None:
                if entries and choose_position:
                    window.select_tool("pointer")
                    def place_at(point):
                        if self.ready() and self.current_page() is page:
                            x, y = point
                            self.place_many([(content, (x + 16*i, y + 16*i))
                                             for i, (content, _) in enumerate(entries)])
                            if documents:
                                window.import_files(documents)
                    self.board.place_at = place_at
                    self.board._cursor()
                    self.board.grab_focus()
                    window.message("Tap to place. Choose a tool or press Esc to cancel.", seconds=0)
                else:
                    if entries:
                        self.place_many(entries)
                    if documents:
                        window.import_files(documents)
                return
            def read():
                doc = open_document(Path(path))
                if isinstance(doc, ImageDocument):
                    return image_surface(doc.load_pixbuf())
                return doc if doc.count > 1 else _pdf_image(doc, 0)
            window.on_result(window.executor.submit(read), loaded)

        def loaded(job):
            nonlocal point
            if not valid():
                return
            try:
                content = job.result()
            except Exception as error:
                window.message(str(error))
                next_file()
                return
            if isinstance(content, PdfDocument):
                dialog = PdfPagePicker(window, content)
                window.chooser = dialog
                def respond(picker, response):
                    window.chooser = None
                    index = picker.choice
                    picker.hide()
                    picker.cancel_job()
                    GLib.idle_add(picker.destroy)
                    if not valid():
                        return
                    if response == Gtk.ResponseType.APPLY:
                        documents.append(content)
                        next_file()
                    elif response == Gtk.ResponseType.OK and index is not None:
                        window.on_result(window.executor.submit(_pdf_image, content, index), loaded)
                    else:
                        next_file()
                dialog.connect("response", respond)
                dialog.show_all()
                return
            entries.append((content, point))
            if point:
                point = point[0] + 16, point[1] + 16
            next_file()

        next_file()
