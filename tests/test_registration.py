"""Validate the Linux desktop integration without updating real preferences."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile


class DesktopRegistrationTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0 and
                         all(map(shutil.which, ("gio", "update-mime-database"))),
                         "requires Linux desktop tools and a regular user")
    def test_register_only_projects(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, HOME=directory, XDG_DATA_HOME=str(root / "data"),
                       XDG_CONFIG_HOME=str(root / "config"), XDG_CACHE_HOME=str(root / "cache"),
                       LC_ALL="C")
            def run(*cmd):
                return subprocess.check_output(cmd, text=True, env=env)
            script = Path(__file__).resolve().parents[1] / "register_files.py"
            pdf = run("gio", "mime", "application/pdf")
            run(sys.executable, script)
            run(sys.executable, script)
            self.assertEqual(run("gio", "mime", "application/pdf"), pdf)
            self.assertIn("io.lessonboard.Lessonboard.desktop",
                          run("gio", "mime", "application/x-lessonboard").splitlines()[0])
            for suffix in (".lb", ".LB", ".lessonboard"):
                path = root / ("My lesson" + suffix)
                with ZipFile(path, "w") as archive:
                    archive.writestr("lesson.json", "{}")
                self.assertIn("application/x-lessonboard",
                              run("gio", "info", "-a", "standard::content-type", path))

    def test_appimage_launcher_uses_permanent_path_even_with_spaces(self):
        from register_files import desktop_entry
        launcher = desktop_entry('/home/teacher/100% My Apps/Lessonboard.AppImage', packaged=True)
        self.assertIn('Exec="/home/teacher/100%% My Apps/Lessonboard.AppImage" %f\n', launcher)
        self.assertIn('Icon=io.lessonboard.Lessonboard\n', launcher)
        self.assertNotIn('python3', launcher)
        fallback = desktop_entry('/tmp/Lessonboard.AppImage', packaged=True, extract=True)
        self.assertIn('Exec="/tmp/Lessonboard.AppImage" --appimage-extract-and-run %f', fallback)
        with self.assertRaises(ValueError):
            desktop_entry('/tmp/unsafe\nName=other', packaged=True)
