"""Local failure reports must stay small and omit all user-provided values."""
from pathlib import Path
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from diagnostics import LIMIT, Reports


class ReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = Reports(self.root, "test")

    def test_normal_run_no_report_and_restore_hooks(self):
        before = sys.excepthook, threading.excepthook
        with self.log:
            self.log.note("Table picker opened")
            self.log.beat()
        self.assertFalse(self.log.read())
        self.assertFalse(any(p.stat().st_size for p in self.root.rglob("*") if p.is_file()))
        self.assertEqual(before, (sys.excepthook, threading.excepthook))

    def test_only_one_report_no_exception_text_or_paths(self):
        for i in range(20):
            self.log.note("step " + str(i))
        with patch.object(sys, "excepthook") as original, self.log:
            try:
                raise ValueError("private search")
            except ValueError:
                sys.excepthook(*sys.exc_info())
            original.assert_called_once()
            text = self.log.read()
            self.assertIn("ValueError", text)
            self.assertIn("step 19", text)
            self.assertNotIn("step 0", text)
            self.assertNotIn("private", text)
            self.assertNotIn(__file__, text)
            self.log.exception(TypeError, None)
            self.assertNotIn("ValueError", self.log.read())
        self.assertEqual(len([p for p in self.root.rglob("*") if p.is_file() and p.stat().st_size]), 1)
        self.assertLessEqual(self.log.path.stat().st_size, LIMIT)

    def test_clear_removes_previous_report_and_history(self):
        self.log.note("More opened")
        self.log.exception(RuntimeError, None)
        self.assertTrue(self.log.clear())
        self.assertFalse(self.log.read())
        self.log.exception(RuntimeError, None)
        self.assertIn("RuntimeError", self.log.read())
        self.assertNotIn("More opened", self.log.read())

    def test_old_report_and_pending_fault_expire_on_launch(self):
        pending = self.root / ".native-fault"
        self.log.path.parent.mkdir()
        for path in (pending, self.log.path):
            path.write_text("stale")
            os.utime(path, (1, 1))
        with patch("faulthandler.is_enabled", return_value=False), patch("faulthandler.enable"), \
                patch("faulthandler.disable"), self.log:
            self.assertFalse(self.log.read())
        self.assertFalse(pending.stat().st_size)

    def test_restart_sanitizes_native_trace(self):
        pending = self.root / ".native-fault"
        pending.write_text('  File "C:\\Users\\private\\lessonboard.py", line 42 in main\n'
                           '  File "/private/secret.py", line 21\n')
        with patch("faulthandler.is_enabled", return_value=False), patch("faulthandler.enable"), \
                patch("faulthandler.disable"), self.log:
            text = self.log.read()
            self.assertIn("lessonboard.py:42", text)
            self.assertNotIn("private", text)
            self.assertNotIn("secret", text)

        self.assertEqual(pending.stat().st_size, 0)

    def test_native_crash_preserves_type_and_recent_actions_only(self):
        with patch("faulthandler.is_enabled", return_value=False), patch("faulthandler.enable"), \
                patch("faulthandler.disable"), self.log:
            self.log.note("PDF imported (50+ pages)")
            self.log.note("Previews opened")
            self.log.note("not a permitted name")
            for _ in range(40):
                self.log.note("Preview swipe")
                self.log.note("Preview scroll")
            self.assertFalse(self.log.read())
            self.log.native.write(b'Windows fatal exception: access violation\r\n'
                                  b'  File "C:\\private\\lessonboard.py", line 2739 in main\n')
        with Reports(self.root, "test") as next_run:
            text = next_run.read()
            self.assertIn("access violation", text)
            self.assertIn("PDF imported (50+ pages)", text)
            self.assertIn("Previews opened", text)
            self.assertEqual(text.count("Preview swipe"), 1)
            self.assertIn("lessonboard.py:2739", text)
            self.assertNotIn("private", text)
            self.assertNotIn("permitted", text)

    def test_swipe_survives_rapid_navigation_in_stall_and_crash_reports(self):
        with patch("faulthandler.is_enabled", return_value=False), patch("faulthandler.enable"), \
                patch("faulthandler.disable"), self.log:
            self.log.note("Preview swipe")
            for _ in range(7):
                self.log.note("Next page")
                self.log.note("Rendering page")
                self.log.note("Page displayed")
            self.log.note("Page selected")
            self.log.note("Page displayed")  # Cache hit
            self.log.note("Previous page")
            self.log.note("Rendering page")
            self.log._save("UI unresponsive for 20 seconds", [])
            stall = self.log.read()
            self.log.native.write(b"Windows fatal exception: access violation\n")
        with Reports(self.root, "test") as next_run:
            crash = next_run.read()
            self.assertIn("access violation", crash)
        for report in (stall, crash):
            self.assertIn("Preview swipe", report)
            self.assertEqual(report.count("Next page (displayed)"), 7)
            self.assertIn("Page selected (displayed)", report)
            self.assertIn("Previous page (rendering)", report)

    def test_no_false_report_for_incomplete_session(self):
        from diagnostics import _MAGIC, _SIZE
        (self.root / ".native-fault").write_bytes(_MAGIC.ljust(_SIZE, b"\0"))
        with self.log:
            self.assertFalse(self.log.read())

    def test_watch_reports_stall_once(self):
        self.log.pulse -= 21
        with patch.object(self.log.stop, "wait", side_effect=[False, False, True, True]):
            self.log._watch()
        self.assertIn("unresponsive", self.log.read())

    def test_bad_state_folder_does_not_break_launch_or_error_handling(self):
        log = Reports(self.root / "file", "test")
        (self.root / "file").write_text("intact")
        with log:
            log.exception(ValueError, None)
        self.assertEqual(log.read(), "")
        self.assertEqual((self.root / "file").read_text(), "intact")
