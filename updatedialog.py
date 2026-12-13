"""Manual checks only. Use a separate worker so page rendering never queues behind a download."""
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError

from gi.repository import GLib, Gtk

from shortcuts import cancel_on_escape, dialog_button
import updates


class UpdateDialog:
    def __init__(self, window, button):
        self.window, self.button = window, button
        self.release = None
        self.busy = self.closed = False
        self.dialog = Gtk.MessageDialog(transient_for=window, modal=True, destroy_with_parent=True,
                                        text=f"Lessonboard {updates.VERSION}")
        self.dialog.format_secondary_text("Checking for updates…")
        self.close = dialog_button(self.dialog, "Close", Gtk.ResponseType.CANCEL)
        self.dialog.connect("key-press-event", cancel_on_escape)
        self.dialog.connect("response", self.respond)
        self.dialog.connect("destroy", self.destroy)
        self.dialog.show()
        self.run(updates.check, self.checked)

    def run(self, work, done):
        worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="update")
        future = worker.submit(work)
        worker.shutdown(wait=False)

        def finish(job):
            if self.closed:
                return
            self.busy = False
            self.close.set_sensitive(True)
            self.dialog.set_deletable(True)
            try:
                done(job.result())
            except HTTPError as exc:
                self.error(f"GitHub returned HTTP {exc.code}. Try again later.")
            except (URLError, TimeoutError):
                self.error("Couldn’t connect to GitHub. Check your connection and try again.")
            except PermissionError:
                self.error("Lessonboard needs a writable folder. Close other copies and try again.")
            except Exception as exc:
                self.error(str(exc))

        self.window.on_result(future, finish)

    def error(self, reason):
        self.dialog.format_secondary_text(f"Couldn’t complete the update.\n{reason}")

    def checked(self, release):
        self.release = release
        current = updates.installation()
        if not release:
            self.dialog.format_secondary_text(
                "No newer public release is available." if updates.VERSION.endswith("-alpha")
                else "You’re up to date.")
        elif current is None:
            self.dialog.format_secondary_text(
                f"Lessonboard {release.version} is available. Update this source checkout with Git.")
        else:
            self.dialog.format_secondary_text(
                f"Version {release.version} is available ({release.size / 2**20:.0f} MiB).\n"
                "The update takes effect next time you open Lessonboard.\n\n" + release.notes)
            dialog_button(self.dialog, "Download & Update", Gtk.ResponseType.ACCEPT)
        if updates.can_restore(current):
            dialog_button(self.dialog, "Restore Previous Version", Gtk.ResponseType.REJECT)

    def show_progress(self, fraction):
        if not self.closed and self.busy:
            self.bar.set_fraction(fraction)
            if fraction == 1:
                self.dialog.format_secondary_text("Verifying and preparing the update…")
        return False

    def respond(self, dialog, response):
        if self.busy:
            return
        if response not in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.REJECT):
            dialog.destroy()
            return
        for kind in (Gtk.ResponseType.ACCEPT, Gtk.ResponseType.REJECT):
            if widget := dialog.get_widget_for_response(kind):
                widget.destroy()
        self.busy = True
        self.close.set_sensitive(False)
        dialog.set_deletable(False)
        if response == Gtk.ResponseType.REJECT:
            dialog.format_secondary_text("Restoring the previous version…")
            self.run(updates.restore, self.ready)
        else:
            dialog.format_secondary_text("Downloading the update…")
            self.bar = Gtk.ProgressBar()
            dialog.get_message_area().add(self.bar)
            self.bar.show()
            def progress(fraction):
                GLib.idle_add(self.show_progress, fraction)
            self.run(lambda: updates.install(self.release, progress), self.ready)

    def ready(self, _):
        self.button.set_sensitive(False)
        self.dialog.format_secondary_text(
            "Ready. Save your work and reopen Lessonboard when you’re finished teaching.")

    def destroy(self, *_):
        self.closed = True
