"""File menu, project recovery and PDF export through the real GTK window."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
from gi.repository import Gdk, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from canvas import visible_page_items
from documents import PdfDocument
from lessonboard import LessonWindow
from pageitems import CalculatorItem, CodeItem, ImageItem, ShapeItem
from projectfile import load_project


class RecoveryRetentionTests(unittest.TestCase):
    def test_launch_keeps_only_requested_expired_recovery_until_next_cleanup(self):
        from lessonfiles import prune_recovery
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            chosen = directory / "Lesson 2023-02-03 04-05-06 1234abcd.lb"
            other = directory / "Lesson 2023-02-03 04-05-06 1234abce.lessonboard"
            for path in (chosen, other):
                path.write_bytes(b"recovery")
                os.utime(path, (1, 1))
            prune_recovery(directory, str(chosen))
            self.assertEqual(chosen.read_bytes(), b"recovery")
            self.assertFalse(other.exists())
            prune_recovery(directory)
            self.assertFalse(chosen.exists())

    def test_older_than_90_days_only_generated_files(self):
        from lessonfiles import prune_recovery, RECOVERY_LIFETIME
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "recovery"
            prune_recovery(directory)
            directory.mkdir()
            now = 1800000000
            def sample(name, age=RECOVERY_LIFETIME + 1):
                path = directory / name
                path.write_bytes(b"test")
                os.utime(path, (now - age, now - age))
                return path
            stem = "Lesson 2023-02-03 04-05-06 1234abcd"
            old = [sample(stem + ext) for ext in (".lb", ".lessonboard")]
            kept = [sample("My " + stem + ".lb", RECOVERY_LIFETIME),
                    sample("New " + stem + ".lb", 1), sample("My lesson.lb"),
                    sample(stem + ".pdf"), sample("../" + stem + ".lb")]
            with patch("lessonfiles.time.time", return_value=now):
                prune_recovery(directory)
            self.assertFalse(any(p.exists() for p in old))
            self.assertTrue(all(p.exists() for p in kept))

    @unittest.skipIf(sys.platform == "win32", "symlink permissions vary")
    def test_no_symlink_traversal(self):
        from lessonfiles import prune_recovery
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "recovery"
            directory.mkdir()
            name = "Lesson 2023-02-03 04-05-06 1234abcd.lb"
            target = Path(tmp) / name
            target.touch()
            os.utime(target, (1, 1))
            (directory / name).symlink_to(target)
            linked = Path(tmp) / "linked"
            linked.symlink_to(Path(tmp), target_is_directory=True)
            prune_recovery(directory)
            prune_recovery(linked)
            self.assertTrue(target.exists())
            self.assertTrue((directory / name).is_symlink())


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class LessonFileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        config = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.folder / "config"))
        config.start()
        self.addCleanup(config.stop)
        self.project = self.folder / "My lesson.lb"
        self.pdf = self.folder / "Handout.pdf"
        self.w = self.window()

    def window(self):
        w = LessonWindow(None)
        w.files.directory = self.folder / "drafts"
        self.addCleanup(w.destroy)
        return w

    def test_startup_can_open_an_expired_recovery_project(self):
        from documents import BlankDocument
        from lessonboard import LessonApp
        from projectfile import save_project

        folder = self.w.files.directory
        folder.mkdir()
        path = folder / "Lesson 2023-02-03 04-05-06 1234abcd.lb"
        save_project(path, [(BlankDocument(160, 120, (1, 1, 1)), 0, [], {})], 0)
        os.utime(path, (1, 1))
        app = LessonApp()
        app.initial_paths = [str(path)]
        with patch("lessonboard.LessonWindow", return_value=self.w):
            app.do_activate()
        self.wait(lambda: not self.w.importing)
        self.w.executor.submit(lambda: None).result(timeout=5)
        self.assertEqual(len(self.w.pages), 1)
        self.assertIsNone(self.w.files.path)
        self.assertTrue(path.is_file())

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate():
            self.assertLess(time.monotonic(), end, self.w.notice.get_text())
            GLib.MainContext.default().iteration(False)
            time.sleep(.002)

    def choose(self, action, name):
        w = self.w
        w.files.rows[action].clicked()
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.set_current_folder(str(self.folder))
        w.chooser.set_current_name(name)
        self.wait(lambda: w.chooser.get_filename() == str(self.folder / name))
        w.chooser.response(Gtk.ResponseType.ACCEPT)
        self.wait(lambda: w.chooser is None and not w.files.progress)

    def test_help_copies_only_latest_report_and_opens_separate_folder(self):
        from diagnostics import Reports
        w = self.w
        w.reports = Reports(self.folder, "test")

        def options():
            w.actions_button.set_active(True)
            items = w.actions_button.get_popover().get_child().get_children()
            self.assertIs(items[-2].get_children()[0], w.about_button)
            self.assertEqual(items[-1].get_label(), "Help")
            items[-1].set_active(True)
            return items[-1].get_popover().get_child().get_children()

        copy, folder = options()
        self.assertFalse(copy.get_sensitive())
        if sys.platform == "win32":
            with patch("os.startfile") as launch:
                folder.clicked()
                launch.assert_called_once_with(str(w.reports.path.parent))
        else:
            with patch("lessonboard.Gio.AppInfo.launch_default_for_uri_async") as launch:
                folder.clicked()
                self.assertEqual(launch.call_args.args[0], w.reports.path.parent.as_uri())
        self.assertNotEqual(w.reports.path.parent, w.files.directory)
        w.reports.exception(RuntimeError, None)
        copy, folder = options()
        self.assertTrue(copy.get_sensitive())
        w.reports.exception(ValueError, None)
        with patch("lessonboard.Gtk.Clipboard.get") as clipboard:
            copy.clicked()
            clipboard.return_value.set_text.assert_called_once_with(w.reports.read(), -1)
        self.assertNotIn("RuntimeError", w.reports.read())
        self.assertFalse(w.actions_button.get_active())

    @patch("updates.check", return_value=None)
    def test_manual_update_check(self, check):
        w = self.w
        self.assertFalse(w.pages)
        for widget in (w.actions_button, w.update_button, w.shortcuts_button, w.about_button):
            self.assertTrue(widget.is_sensitive())
        for widget in (w.prev_button, w.next_button, w.pages_button, w.undo_button, w.redo_button,
                       w.clear_button, w.zoom_in_button, w.zoom_out_button, w.fit_button):
            self.assertFalse(widget.is_sensitive())
        for version, expected in (("0.2.0-alpha", "No newer public release is available."),
                                  ("0.2.0", "You’re up to date.")):
            with self.subTest(version=version), patch("updates.VERSION", version):
                check.assert_not_called()
                self.w.actions_button.set_active(True)
                self.w.update_button.clicked()
                self.assertFalse(self.w.actions_button.get_active())
                def current():
                    return next((d for d in Gtk.Window.list_toplevels() if isinstance(d, Gtk.MessageDialog)
                                 and d.get_property("secondary-text") == expected), None)
                self.wait(current)
                check.assert_called_once_with()
                current().response(Gtk.ResponseType.CANCEL)
                check.reset_mock()

    def test_escape_cancels_file_dialogs_and_pdf_export(self):
        w = self.w
        w.add_blank_page()
        for action in ("open_project", "save", "save_as", "export_pdf", "import", "place"):
            with self.subTest(action=action):
                if action in ("import", "place"):
                    w.choose_files(insert=action == "place")
                else:
                    w.files.run(action)
                self.wait(lambda: w.chooser and w.chooser.get_mapped())
                event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                event.keyval = Gdk.KEY_Escape
                w.chooser.emit("key-press-event", event)
                self.assertIsNone(w.chooser)
                self.assertIsNone(w.files.progress)
                self.assertIsNone(w.files.path)
                self.assertEqual(len(w.pages), 1)
        self.pdf.write_bytes(b"original")
        w.files.start(self.pdf, pdf=True)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Escape
        w.files.progress.emit("key-press-event", event)
        self.assertIsNone(w.files.progress)
        self.assertEqual(self.pdf.read_bytes(), b"original")

    def test_import_closed_without_response_releases_the_window(self):
        w = self.w
        w.add_blank_page()
        w.choose_files()
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.destroy()
        self.assertIsNone(w.chooser)
        self.assertIsNone(Gtk.grab_get_current())
        w.choose_files(insert=True)
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.response(Gtk.ResponseType.CANCEL)
        w.timer_button.clicked()
        self.wait(lambda: w.timers.settings and w.timers.settings.popup.get_mapped())
        w.timers.settings.close()
        self.wait(lambda: not w.timers.settings and not Gtk.grab_get_current())

    def test_timer_replaces_add_menu(self):
        w = self.w
        w.add_blank_page()
        w.add_page_button.set_active(True)
        self.wait(lambda: w.add_page_button.get_popover().get_mapped())
        w.timer_button.clicked()
        self.wait(lambda: w.timers.settings and w.timers.settings.popup.get_mapped())
        self.assertFalse(w.add_page_button.get_popover().get_mapped())
        self.assertFalse(w.add_page_button.get_active())

    def test_shared_folder_survives_restart_cancel_and_missing_drive(self):
        w = self.w
        w.add_blank_page()
        sub = self.folder / "Unit 3 – 100% ready"
        sub.mkdir()
        w.files.run("save")
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.set_current_folder(str(sub))
        w.chooser.set_current_name("Graphs.lb")
        self.wait(lambda: w.chooser.get_filename() == str(sub / "Graphs.lb"))
        w.chooser.response(Gtk.ResponseType.ACCEPT)
        self.wait(lambda: w.chooser is None and not w.files.progress)
        self.assertEqual(w.files.path.parent, sub)
        w.destroy()

        self.w = w = self.window()
        w.add_blank_page()
        for action in ("import", "place", "export_pdf", "open_project"):
            if action in ("import", "place"):
                w.choose_files(insert=action == "place")
            else:
                w.files.run(action)
            self.wait(lambda: w.chooser and w.chooser.get_current_folder() == str(sub))
            w.chooser.set_current_folder(str(self.folder))
            self.wait(lambda: w.chooser.get_current_folder() == str(self.folder))
            w.chooser.response(Gtk.ResponseType.CANCEL)
            self.assertEqual(w.prefs.last_folder, sub)

        sub.rename(self.folder / "moved")
        dialog = Mock()
        w.files.restore_folder(dialog)
        dialog.set_current_folder.assert_not_called()

    def test_import_changes_last_folder_and_recovery_does_not(self):
        w = self.w
        w.add_blank_page()
        w.files.start(self.pdf, pdf=True)
        self.wait(lambda: not w.files.progress)
        w.choose_files()
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.select_filename(str(self.pdf))
        self.wait(lambda: w.chooser.get_filename() == str(self.pdf))
        w.chooser.response(Gtk.ResponseType.ACCEPT)
        self.wait(lambda: not w.chooser and len(w.pages) == 2)
        self.assertEqual(w.prefs.last_folder, self.folder)
        w.files.write_project(w.files.recovery_path(), recovery=True)
        self.wait(lambda: not w.files.writing)
        self.assertEqual(w.files.recovery.suffix, ".lb")
        w.files.recovery.rename(w.files.recovery.with_suffix(".lessonboard"))
        w.files.run("recover")
        self.wait(lambda: w.chooser and w.chooser.get_current_folder() == str(w.files.directory))
        w.chooser.response(Gtk.ResponseType.CANCEL)
        self.assertEqual(w.prefs.last_folder, self.folder)

    def test_legacy_project_opens_in_place_and_save_as_uses_lb(self):
        w = self.w
        w.add_blank_page()
        legacy = self.project.with_suffix(".lessonboard")
        w.files.start(legacy)
        self.wait(lambda: not w.files.progress)
        self.w = w = self.window()
        w.files.run("open_project")
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        w.chooser.select_filename(str(legacy))
        self.wait(lambda: w.chooser.get_filename() == str(legacy))
        w.chooser.response(Gtk.ResponseType.ACCEPT)
        self.wait(lambda: not w.chooser and not w.importing)
        self.assertEqual(w.files.path, legacy)
        w.add_blank_page()
        w.files.run("save")
        self.wait(lambda: not w.files.progress)
        self.assertEqual(len(load_project(legacy)[0]), 2)
        w.files.run("save_as")
        self.wait(lambda: w.chooser and w.chooser.get_mapped())
        self.assertEqual(w.chooser.get_current_name(), self.project.name)
        w.chooser.response(Gtk.ResponseType.CANCEL)
        self.choose("save_as", "Copy.lessonboard")
        self.assertEqual(w.files.path.name, "Copy.lb")
        self.assertTrue(legacy.exists())
        self.choose("save_as", "Capital.LB")
        self.assertEqual(w.files.path.name, "Capital.LB")
        other = self.window()
        other.import_files([w.files.path])
        self.wait(lambda: not other.importing)
        self.assertEqual(len(other.pages), 2)

    def test_file_menu_and_reopen_editable_pages(self):
        w = self.w
        self.assertFalse(w.files.rows["save"].get_sensitive())
        w.add_blank_page()
        w.add_blank_page()
        shape = ShapeItem("square", (.5, .4), .15, .15, (1, 0, 0), .01, 1)
        calculator = CalculatorItem.centered(w.board._geometry(), w.board._size())
        w.board.insert_items((shape, calculator))
        self.choose("save", "My lesson")
        self.assertEqual(w.files.path, self.project)
        self.choose("export_pdf", "Handout")
        self.assertEqual(PdfDocument(self.pdf).count, 2)
        self.assertEqual(w.files.path, self.project)
        self.assertIsInstance(w.board.visible_items()[1], CalculatorItem)
        second = self.window()
        second.import_files([self.project])
        self.wait(lambda: not second.importing)
        self.assertEqual(second.index, 1)
        first, second_item = second.board.visible_items()
        self.assertIsInstance(first, ShapeItem)
        self.assertIs(type(second_item), ImageItem)
        second.select_tool("pointer")
        second.board._selection.select((first,))
        second.board.style_shape(first, fill=(0, 1, 0, 1))
        self.assertIsNotNone(second.board.visible_items()[0].fill)
        second.undo()
        self.assertIsNone(second.board.visible_items()[0].fill)
        self.assertIsNone(second.history_action(False))

    def test_autosave_preserves_private_draft_and_code_focus(self):
        w = self.w
        w.add_blank_page()
        w.files.start(self.project)
        self.wait(lambda: not w.files.progress)
        before = self.project.read_bytes()
        w.new_code(200, 150, None)
        w.code_editor.buffer.set_text("print(42)")
        GLib.source_remove(w.files.timer)
        w.files.autosave()
        self.wait(lambda: not w.files.writing)
        self.assertTrue(w.code_editor.active)
        draft = w.files.recovery
        pages, _ = load_project(draft)
        code, = visible_page_items(pages[0][2])
        self.assertIsInstance(code, CodeItem)
        self.assertEqual(code.text, "print(42)")
        self.assertEqual(self.project.read_bytes(), before)
        w.files.run("save")
        self.wait(lambda: not w.files.progress)
        self.assertFalse(draft.exists())
        self.assertNotEqual(self.project.read_bytes(), before)

    def test_close_during_inflight_autosave_keeps_last_change(self):
        w = self.w
        w.add_blank_page()
        f = w.files
        f.write_project(f.recovery_path(), recovery=True)
        w.add_blank_page()
        self.assertTrue(f.close_request())
        self.wait(lambda: w.closed)
        pages, index = load_project(f.recovery)
        self.assertEqual((len(pages), index), (2, 1))

    def test_failed_save_leaves_window_open(self):
        w = self.w
        w.add_blank_page()
        with patch("projectfile.save_project", side_effect=OSError("out of space")):
            w.files.start(self.project)
            self.wait(lambda: not w.files.progress)
            self.assertIn("out of space", w.notice.get_text())
        self.assertIsNone(w.files.path)
        self.assertFalse(w.closed)
