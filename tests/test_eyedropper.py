"""The screen picker samples RGB while keeping the pending stroke opacity."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from colorpicker import choose_color, color_hex, screen_pixel


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class EyedropperTests(unittest.TestCase):
    def setUp(self):
        parent = Gtk.Window()
        self.addCleanup(parent.destroy)
        parent.prefs = Mock(colors=[])
        self.accepted = []
        self.dialog = choose_color(parent, Gdk.RGBA(1, 0, 0, .6), self.accepted.append)
        self.dialog.hide()

    def test_click_only_previews_and_keeps_alpha(self):
        d = self.dialog
        with patch("colorpicker.screen_pixel", return_value=Gdk.RGBA(.2, .4, .6, 1)):
            d._pixel_clicked(None, Mock(button=1))
        self.assertTrue(d.get_visible())
        self.assertEqual([s.get_value_as_int() for s in d.channels], [51, 102, 153])
        self.assertFalse(self.accepted)
        d.response(Gtk.ResponseType.OK)
        self.assertEqual(color_hex(self.accepted[0]), "#33669999")

    def test_release_capture_on_cancel_error_or_close(self):
        d = self.dialog
        for case in ("escape", "secondary", "error", "destroy"):
            seat, target = Mock(), Mock()
            d._grab = seat, target
            if case == "escape":
                d._pixel_key(None, Mock(keyval=Gdk.KEY_Escape))
            elif case == "secondary":
                d._pixel_clicked(None, Mock(button=3))
            elif case == "error":
                with patch("colorpicker.screen_pixel", return_value=None):
                    d._pixel_clicked(None, Mock(button=1))
                self.assertTrue(d.error.get_visible())
            else:
                d.destroy()
            seat.ungrab.assert_called_once()
            target.destroy.assert_called_once()
            if case != "destroy":
                self.assertTrue(d.get_visible())
                self.assertEqual(color_hex(d.chooser.get_rgba()), "#ff000099")
                d.hide()
            self.assertFalse(self.accepted)

    @unittest.skipIf(sys.platform == "win32", "X11 pixel coordinates")
    def test_x11_reads_one_pixel_from_the_root(self):
        event = Mock(x_root=420.5, y_root=71.8)
        with patch("colorpicker.Gdk.pixbuf_get_from_window") as sample:
            sample.return_value.get_pixels.return_value = bytes((51, 102, 153, 255))
            self.assertEqual(color_hex(screen_pixel(event)), "#336699")
            sample.assert_called_once_with(event.get_screen().get_root_window(), 420, 71, 1, 1)
