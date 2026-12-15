"""Project and PDF actions for a single Lessonboard window."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import os
import re
import stat
import time
from uuid import uuid4

from gi.repository import GLib, Gtk

from canvas import Park, layer_order, parked_groups, visible_ink, visible_page_items
from pageitems import ItemChange, PageAddition, WebItem
from pdfexport import iter_pdf
from shortcuts import cancel_on_escape, dialog_button


SUFFIX = ".lb"
LEGACY_SUFFIX = ".lessonboard"
PROJECT_SUFFIXES = (SUFFIX, LEGACY_SUFFIX)


RECOVERY_LIFETIME = 90 * 86400
_RECOVERY_NAME = re.compile(
    r".{1,48} [0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}-[0-9]{2}-[0-9]{2} [0-9a-f]{8}\.(?:lb|lessonboard)"
)


def prune_recovery(directory, opening=None):
    """Only our generated files in the private recovery directory, never subfolders."""
    cutoff = time.time() - RECOVERY_LIFETIME
    try:
        info = directory.lstat()
        if (not stat.S_ISDIR(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            return
        keep = None
        if opening and str(opening).lower().endswith(PROJECT_SUFFIXES):
            try:
                keep = Path(opening).stat()
            except FileNotFoundError:
                pass
        for path in directory.iterdir():
            if not _RECOVERY_NAME.fullmatch(path.name):
                continue
            try:
                info = path.lstat()
                if stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                    if keep is not None and os.path.samestat(info, keep):
                        continue
                    path.unlink()
            except OSError:
                continue  # A locked file can be retried on the next launch.
    except OSError:
        pass  # No saved sessions yet or the state folder is unavailable.


def lesson_snapshot(window, *, editable=True, images=None):
    """Freeze current contents without undo history, even during typing."""
    if images is not None:
        images.begin()

    def freeze(items):
        if images is not None:
            return tuple(images.freeze(obj) for obj in items)
        return tuple(obj.still() if isinstance(obj, WebItem) else obj for obj in items)

    pages = []
    for index, page in enumerate(window.pages):
        ops = tuple(page.strokes)
        if index == window.index:
            text, code = window.text_overlay, window.code_editor
            if window.board.editing_text:
                drag = getattr(text, "drag", None)
                draft = drag.item if drag and drag.action == "body" else text.item
                item = draft if draft.text.strip() else None
                if item or text.original:
                    ops += (ItemChange(text.original, item),)
            if getattr(window, "tables", None) and window.tables.item:
                ops += (ItemChange(window.tables.item, window.tables.draft()),)
            if code.active:
                value = code.buffer.get_text(*code.buffer.get_bounds(), True)
                item = replace(code.draft, text=value, width=code.width)
                ops += (ItemChange(None if code.new else code.original, item),)
        if editable:
            # WebKit mutates its capture buffer. Store an independent image,
            # with a reversible crop, and no browser data or live session.
            items = visible_page_items(ops)
            ink = tuple(visible_ink(ops))
            # Resolve the stack before web snapshots get fresh object identities.
            order = layer_order(ops, items, ink)
            parked = tuple(Park(frozenset(), group.edge, group.fraction,
                                replace(group.content, items=freeze(group.content.items)))
                           for group in parked_groups(ops))
            ops = (PageAddition(freeze(items), ink, order), *parked)
        pages.append((page.document, page.number, ops, page.code_positions.copy()))
    return pages


class LessonFiles:
    def __init__(self, window):
        self.window = window
        self.path = None
        self.directory = Path(GLib.get_user_state_dir()) / "lessonboard" / "recovery"
        self.recovery = None
        self.revision = self.backed_up = 0
        self.timer = self.source = self.capture_poll = 0
        self.writing = self.progress = self.pdf = None
        self.closing = False
        self.rows = {}
        self.images = None
        window.connect("delete-event", self.close_request)

    def menu(self):
        control = Gtk.MenuButton()
        control.set_image(Gtk.Image.new_from_icon_name("document-save-symbolic", Gtk.IconSize.BUTTON))
        control.set_tooltip_text("File")
        control.get_accessible().set_name("File")
        popup = Gtk.Popover.new(control)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin=3)
        box.get_style_context().add_class("lesson-files")
        popup.add(box)
        for action in ("open_project", "save", "save_as", "export_pdf", "recover"):
            row = Gtk.Button()
            row.set_relief(Gtk.ReliefStyle.NONE)
            row.connect("clicked", lambda _, name=action: self.run(name))
            box.add(row)
            self.rows[action] = row
        if os.environ.get("LESSONBOARD_APPIMAGE"):
            box.add(Gtk.Separator())
            register = Gtk.Button(label="Add to Applications")
            register.set_relief(Gtk.ReliefStyle.NONE)
            register.get_child().set_xalign(0)
            register.set_tooltip_text("Add to Applications")
            register.connect("clicked", self.register_app)
            box.add(register)
        box.show_all()
        control.set_popover(popup)
        self.control = control
        return control

    def register_app(self, button):
        from register_files import register
        self.control.set_active(False)
        button.set_sensitive(False)

        def done(future):
            if self.window.closed:
                return
            button.set_sensitive(True)
            if error := future.exception():
                self.window.message(f"Couldn’t add Lessonboard. {error}", 8)
            else:
                self.window.message("Added Lessonboard to Applications and associated .lb projects.")

        job = self.window.executor.submit(register, os.environ["LESSONBOARD_APPIMAGE"])
        self.window.on_result(job, done)

    def sync(self):
        w = self.window
        self.control.set_sensitive(not w.importing and not w.pending_page)
        for action in ("save", "save_as", "export_pdf"):
            self.rows[action].set_sensitive(bool(w.pages))

    def hints(self):
        from shortcuts import COMMANDS
        for action, row in self.rows.items():
            row.set_label(self.window.shortcut_hint(action, COMMANDS[action][0]))
            row.set_tooltip_text(row.get_label())
            row.get_child().set_xalign(0)

    def changed(self):
        self.revision += 1
        if not self.timer and not self.window.closed:
            # A steady stream of pen samples must never postpone recovery forever.
            self.timer = GLib.timeout_add_seconds(15, self.autosave)

    def autosave(self):
        w = self.window
        if not w.pages or self.revision == self.backed_up or w.closed:
            self.timer = 0
            return False
        if self.writing or self.progress or w.importing or w.pending_page:
            return True
        self.timer = 0
        tab = w.calculator.active
        if tab and tab.ready:
            # Let the teacher keep typing while WebKit copies this frame.
            tab.capture(keep_live=True)
            deadline = time.monotonic() + 3
            def after_capture():
                if tab.capturing and time.monotonic() < deadline:
                    return True
                self.capture_poll = 0
                if not self.progress and not self.writing and w.pages:
                    self.write_project(self.recovery_path(), recovery=True)
                return False
            self.capture_poll = GLib.timeout_add(80, after_capture)
        else:
            self.write_project(self.recovery_path(), recovery=True)
        return False

    def recovery_path(self):
        if not self.recovery:
            stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
            name = self.path.stem[:48] if self.path else "Lesson"
            self.recovery = self.directory / f"{name} {stamp} {uuid4().hex[:8]}{SUFFIX}"
        return self.recovery

    def write_project(self, path, *, recovery=False):
        from projectfile import ProjectImageCache, save_project
        if self.images is None:
            self.images = ProjectImageCache()
        w = self.window
        background = recovery and not self.closing
        images = self.images
        pages, index, revision = lesson_snapshot(w, images=images), w.index, self.revision
        def write():
            if recovery:
                path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            save_project(path, pages, index, images=images)
        def done(future):
            self.writing = None
            try:
                future.result()
            except Exception as error:
                if background:
                    w.message(f"Couldn’t autosave this lesson. {error}", 8)
                else:
                    self.finish(f"Couldn’t save this lesson. {error}", failed=True)
                return
            self.backed_up = revision
            if not recovery:
                self.path = path
                if self.recovery:
                    try:
                        if self.recovery != path:
                            self.recovery.unlink(missing_ok=True)
                    except OSError:
                        pass
                    self.recovery = None
                w.sync()
                self.finish(f"Saved {path.name}")
            elif not background:
                self.finish("")
        self.writing = w.executor.submit(write)
        w.on_result(self.writing, done)

    def run(self, action):
        w = self.window
        if w.closed or w.chooser or w.chooser_idle or self.progress or w.importing or w.pending_page:
            return
        if not w.pages and action not in ("open_project", "recover"):
            return
        self.control.set_active(False)
        w.close_tool_menus()
        w.board.cancel_placement()
        w.finish_editors(deselect=True)
        if action == "save" and self.path:
            self.start(self.path)
        else:
            w.chooser_idle = GLib.idle_add(self.choose, action)

    def restore_folder(self, dialog):
        folder = self.window.prefs.last_folder
        if folder and os.access(folder, os.R_OK | os.X_OK) and folder.is_dir():
            dialog.set_current_folder(str(folder))

    def remember_folder(self, filename):
        folder = Path(filename).parent
        if folder == self.directory:
            return
        w = self.window
        w.remember_option("last_folder", folder)
        app = w.get_application()
        if app:
            for other in app.get_windows():
                if isinstance(other, type(w)):
                    other.prefs.last_folder = folder

    def choose(self, action):
        w = self.window
        w.chooser_idle = 0
        if w.closed:
            return
        opening = action in ("open_project", "recover")
        suffix = ".pdf" if action == "export_pdf" else SUFFIX
        if action == "recover" and not any(
                p.name.lower().endswith(PROJECT_SUFFIXES) for p in self.directory.glob("*")):
            w.message("No autosaved lessons to recover.")
            return
        dialog = Gtk.FileChooserDialog(title=self.rows[action].get_label().split(" (")[0],
            transient_for=w, modal=True, destroy_with_parent=True,
            action=Gtk.FileChooserAction.OPEN if opening else Gtk.FileChooserAction.SAVE)
        w.chooser = dialog
        from touchkeyboard import TouchKeyboard
        dialog.keyboard = TouchKeyboard(dialog, w)
        dialog.connect("key-press-event", cancel_on_escape)
        dialog_button(dialog, "Cancel", Gtk.ResponseType.CANCEL)
        dialog_button(dialog, "Open" if opening else "Save", Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.ACCEPT)
        if action == "recover":
            dialog.set_current_folder(str(self.directory))
        else:
            self.restore_folder(dialog)
        if not opening:
            dialog.set_current_name((self.path.stem if self.path else "Lesson") + suffix)
            dialog.set_do_overwrite_confirmation(True)
        fmt = Gtk.FileFilter()
        fmt.set_name("PDF" if suffix == ".pdf" else "Lessonboard projects")
        if opening:
            fmt.add_custom(Gtk.FileFilterFlags.DISPLAY_NAME,
                           lambda info, _: info.display_name.lower().endswith(PROJECT_SUFFIXES), None)
        else:
            fmt.add_pattern("*" + suffix)
        dialog.add_filter(fmt)

        def respond(chooser, response):
            if chooser is not w.chooser:
                return
            filename = chooser.get_filename() if response == Gtk.ResponseType.ACCEPT else None
            path = Path(filename) if filename else None
            if path and not opening and path.suffix.lower() != suffix:
                if suffix == SUFFIX and path.suffix.lower() == LEGACY_SUFFIX:
                    path = path.with_suffix(SUFFIX)
                else:
                    path = Path(str(path) + suffix)
                if path.exists():
                    # Ask GTK to confirm the actual destination, including the extension.
                    chooser.set_current_name(path.name)
                    GLib.idle_add(chooser.response, Gtk.ResponseType.ACCEPT)
                    return
            self.dismiss_chooser(chooser)
            if path:
                if action != "recover":
                    self.remember_folder(path)
                if opening:
                    self.open(path)
                else:
                    self.start(path, pdf=action == "export_pdf")
        dialog.connect("response", respond)
        self.show_chooser(dialog)

    def dismiss_chooser(self, dialog):
        # Release the modal grab before the next touch can open a popover.
        self.window.chooser = None
        dialog.keyboard.hide()
        dialog.set_modal(False)
        dialog.hide()
        GLib.idle_add(dialog.destroy)

    def show_chooser(self, dialog):
        def destroyed(chooser):
            # Native closure can skip response. Never clear a newer dialog.
            if self.window.chooser is chooser:
                self.window.chooser = None
        dialog.connect("destroy", destroyed)
        # GTK applies its own screen-sized default when the chooser is shown.
        # Shrink only oversized windows and respect GTK's native minimum size.
        # Keep the modal picker in front of the board in presentation mode.
        dialog.set_position(Gtk.WindowPosition.CENTER_ON_PARENT)
        dialog.present()
        width, height = dialog.get_size()
        limit_w, limit_h = self.window.get_size()
        if width > limit_w or height > limit_h:
            dialog.resize(min(width, max(1, limit_w-24)), min(height, max(1, limit_h-48)))

    def open(self, path):
        from projectfile import load_project
        w = self.window
        if w.importing or w.closed:
            return
        if w.pages:
            # Keep the current lesson and any unsaved work intact.
            other = type(w)(w.get_application())
            other.prefs.last_folder = w.prefs.last_folder
            other.files.open(path)
            return
        w.importing = True
        w.sync()
        w.message("Opening lesson…", seconds=0)
        def read():
            pages, index = load_project(path)
            doc, number = pages[index][:2]
            return pages, index, doc.render(number)
        def loaded(job):
            w.importing = False
            try:
                pages, index, surface = job.result()
            except Exception as error:
                w.message(f"Couldn’t open the lesson. {error}", 8)
                w.sync()
                return
            self.path = path if path.parent != self.directory else None
            self.recovery = None
            self.images = None
            self.backed_up = self.revision
            w.replace_lesson(pages, index, surface)
            w.message("Recovered lesson. Save a project to keep this copy." if not self.path else "")
        w.on_result(w.executor.submit(read), loaded)

    def start(self, path, *, pdf=False):
        w = self.window
        self.progress = Gtk.Dialog(title="Export PDF" if pdf else "Save lesson",
                                   transient_for=w, modal=True, destroy_with_parent=True)
        label = Gtk.Label(label="Preparing lesson…", margin=18)
        self.progress.get_content_area().add(label)
        if pdf:
            dialog_button(self.progress, "Cancel", Gtk.ResponseType.CANCEL)
            self.progress.connect("key-press-event", cancel_on_escape)
            self.progress.connect("response", lambda *_: self.finish("Export canceled."))
        else:
            self.progress.set_deletable(False)
        self.progress.show_all()
        for tab in tuple(w.calculator.playback):
            tab.capture(keep_live=True)
        deadline = time.monotonic() + 5

        def prepare():
            if self.writing or (pdf and w.thumbnails.job is not None):
                return True
            if any(tab.capturing for tab in w.calculator.tabs.values()):
                if time.monotonic() < deadline:
                    return True
                self.source = 0
                self.finish("Web capture timed out. Reopen the block and try again.", failed=True)
                return False
            self.source = 0
            if pdf:
                pages = lesson_snapshot(w, editable=False)
                self.pdf = iter_pdf(path, pages)
                self.source = GLib.idle_add(render, len(pages))
            else:
                self.write_project(path, recovery=self.closing)
            return False

        def render(count):
            try:
                number = next(self.pdf)
                label.set_text(f"Exporting page {number} of {count}…")
                return True
            except StopIteration:
                message = f"Exported {path.name}"
            except Exception as error:
                message = f"Couldn’t export PDF. {error}"
            self.source = 0
            self.finish(message)
            return False
        self.source = GLib.timeout_add(40, prepare)

    def finish(self, message, *, failed=False):
        self.cancel()
        if self.progress:
            self.window.thumbnails.visibility_changed()
            self.progress.destroy()
            self.progress = None
        if self.closing and not failed:
            self.window.destroy()
            return
        if self.closing and failed:
            dialog = Gtk.MessageDialog(transient_for=self.window, modal=True,
                destroy_with_parent=True, message_type=Gtk.MessageType.WARNING,
                text="Couldn’t save a recovery copy.")
            dialog.format_secondary_text(message)
            dialog_button(dialog, "Close without saving", Gtk.ResponseType.REJECT)
            dialog_button(dialog, "Keep working", Gtk.ResponseType.CANCEL)
            dialog.set_default_response(Gtk.ResponseType.CANCEL)
            def decide(prompt, response):
                prompt.destroy()
                if response == Gtk.ResponseType.REJECT:
                    self.window.destroy()
            dialog.connect("key-press-event", cancel_on_escape)
            dialog.connect("response", decide)
            dialog.show()
        self.closing = False
        self.window.message(message, 8 if failed else 4)

    def close_request(self, *_):
        w = self.window
        if self.progress:
            return True
        w.finish_editors()
        capturing = any(tab.capturing for tab in w.calculator.tabs.values())
        if not w.pages or (self.revision == self.backed_up and not self.writing and not capturing):
            return False
        self.closing = True
        self.start(self.recovery_path())
        return True

    def cancel(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        if self.pdf:
            self.pdf.close()
            self.pdf = None

    def cleanup(self):
        self.images = None
        self.cancel()
        if self.capture_poll:
            GLib.source_remove(self.capture_poll)
            self.capture_poll = 0
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
