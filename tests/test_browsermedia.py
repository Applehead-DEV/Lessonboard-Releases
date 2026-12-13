"""Check media lookup without installing libraries or starting WebKit."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from browsermedia import configure_media


class BrowserMediaTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "linux" and os.uname().machine == "x86_64", "Linux x86-64")
    def test_video_fallback_is_driver_specific_and_respects_overrides(self):
        with patch.dict(os.environ, {"GST_PLUGIN_SYSTEM_PATH_1_0": ""}, clear=True), \
                patch("browsermedia.NVIDIA_VERSION") as version, patch("browsermedia.NVIDIA_INFO") as info:
            version.read_text.return_value = "620.85.021\n"
            configure_media()
            self.assertNotIn("WEBKIT_GST_DISABLE_GL_SINK", os.environ)
            version.read_text.return_value = "620.85.02\n"
            configure_media()
            self.assertEqual(os.environ.pop("WEBKIT_GST_DISABLE_GL_SINK"), "1")
            self.assertNotIn("WEBKIT_DISABLE_COMPOSITING_MODE", os.environ)
            version.read_text.side_effect = FileNotFoundError
            info.read_text.return_value = "NVRM version: NVIDIA Kernel Module  620.85.02  Sat\n"
            configure_media()
            self.assertEqual(os.environ["WEBKIT_GST_DISABLE_GL_SINK"], "1")
            os.environ["WEBKIT_GST_DISABLE_GL_SINK"] = "0"
            configure_media()
            self.assertEqual(os.environ["WEBKIT_GST_DISABLE_GL_SINK"], "0")

    def test_media_contents_match_manifest(self):
        folder = ROOT / "media"
        for row in (folder / "SHA256SUMS").read_text().splitlines():
            expected, path = row.split()
            self.assertEqual(hashlib.sha256((folder / path).read_bytes()).hexdigest(), expected, path)

    @unittest.skipUnless(sys.platform == "linux" and os.uname().machine == "x86_64", "Linux x86-64")
    def test_only_missing_plugins_trigger_fallback(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            plugins = Path(directory) / "gstreamer-1.0"
            plugins.mkdir()
            with patch("browsermedia.SYSTEM_DIRS", (plugins,)), patch("browsermedia._avoid_nvidia_gl_crash"):
                self.assertIsNone(configure_media())
                (plugins / "libgstcoreelements.so").touch()
                media = configure_media()
                self.assertEqual(configure_media(), media)
                self.assertEqual(os.environ["GST_PLUGIN_SYSTEM_PATH_1_0"].split(os.pathsep),
                                 [str(plugins), str(media / "plugins")])
                self.assertIn(str(media / "lib"), os.environ["LD_LIBRARY_PATH"])
                os.environ.clear()
                for file in (media / "plugins").iterdir():
                    (plugins / file.name).touch()
                self.assertIsNone(configure_media())
                self.assertFalse(os.environ)
                for name in ("libavformat.so.61", "libavfilter.so.10", "libavutil.so.59"):
                    (plugins.parent / name).touch()
                self.assertIsNone(configure_media())
                (plugins.parent / "libavcodec.so.61").touch()
                self.assertEqual(configure_media(), media)
                self.assertEqual(os.environ["GST_PLUGIN_SYSTEM_PATH_1_0"].split(os.pathsep)[-1],
                                 str(media.parent / "bridge"))
                os.environ.clear()
                (plugins / "libgstlibav.so").touch()
                self.assertIsNone(configure_media())

    def test_honor_explicit_plugin_overrides(self):
        with patch.dict(os.environ, {"GST_PLUGIN_SYSTEM_PATH_1_0": ""}):
            self.assertIsNone(configure_media())
            self.assertEqual(os.environ["GST_PLUGIN_SYSTEM_PATH_1_0"], "")
