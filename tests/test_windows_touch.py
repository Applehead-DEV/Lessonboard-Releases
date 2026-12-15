"""Exercise WebView2 touch ordering and cancellation without loading the DLL."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from windowsengine import WindowsView


class WindowsTouchTests(unittest.TestCase):
    def setUp(self):
        self.area = Mock()
        self.area.get_scale_factor.return_value = 1
        self.area.get_allocated_width.return_value = 640
        self.area.get_allocated_height.return_value = 480
        self.device = Mock()
        self.device.get_source.return_value = Gdk.InputSource.TOUCHSCREEN
        self.tab = Mock(disposed=False, browser=False)
        self.tab.editor.active = self.tab
        self.probe = self.tab.editor.window.keyboard.web_tap
        with patch("windowsengine.Gtk.DrawingArea", return_value=self.area):
            self.view = self.tab.web = WindowsView(Mock(), self.tab)
        self.view.initialized, self.view.handle = True, 5
        self.view._act = Mock()
        self.touch = self.view.lib.lb_touch
        self.touch.return_value = 0

    def emit(self, kind, stamp=101, seq=1, x=55, device=None):
        event = Mock(type=getattr(Gdk.EventType, kind), x=x, y=20, sequence=seq, state=Gdk.ModifierType(0))
        event.get_time.return_value = stamp
        event.get_button.return_value = (True, 1)
        event.get_source_device.return_value = device or self.device
        self.assertTrue(self.view._input(self.area, event))

    def test_shadowed_pinch_cancels_once_and_next_contact_works(self):
        handlers = dict(args.args for args in self.area.connect.call_args_list)
        self.emit("TOUCH_BEGIN")
        self.emit("TOUCH_BEGIN", seq=2, x=80)
        handlers["grab-notify"](self.area, False)
        handlers["grab-broken-event"](self.area, Mock())
        handlers["grab-notify"](self.area, True)
        self.emit("TOUCH_END")
        self.emit("TOUCH_END", seq=2, x=80)
        self.assertEqual(self.touch.call_args_list[2:], [
            call(5, 1, 3, 55, 20, 0), call(5, 2, 3, 80, 20, 0)])
        self.probe.assert_not_called()
        self.emit("TOUCH_BEGIN", 110)
        self.emit("TOUCH_END", 120)
        self.probe.assert_called_once()
        self.assertFalse(self.view._contacts)

    def test_duplicate_press_orders_deliver_one_tap(self):
        for stamp, order in enumerate((
            ("TOUCH_BEGIN", "BUTTON_PRESS", "TOUCH_END", "BUTTON_RELEASE"),
            ("BUTTON_PRESS", "TOUCH_BEGIN", "BUTTON_RELEASE", "TOUCH_END"),
            ("BUTTON_PRESS", "TOUCH_BEGIN", "TOUCH_END", "BUTTON_RELEASE"),
            ("TOUCH_BEGIN", "TOUCH_END", "BUTTON_PRESS", "BUTTON_RELEASE"),
            ("BUTTON_PRESS", "BUTTON_RELEASE", "TOUCH_BEGIN", "TOUCH_END"),
        ), 1):
            with self.subTest(order=order):
                self.touch.reset_mock()
                self.probe.reset_mock()
                for kind in order:
                    self.emit(kind, stamp)
                self.assertEqual(self.touch.call_args_list, [
                    call(5, 1, 0, 55, 20, stamp), call(5, 1, 2, 55, 20, stamp)])
                self.probe.assert_called_once()
                self.assertFalse(self.view._contacts)

    def test_promoted_first_preserves_native_movement(self):
        self.emit("BUTTON_PRESS")
        self.emit("TOUCH_BEGIN")
        self.emit("TOUCH_UPDATE", 102, x=90)
        self.emit("BUTTON_RELEASE", 103, x=90)
        self.emit("TOUCH_END", 103, x=90)
        self.assertEqual([c.args[1:3] for c in self.touch.call_args_list], [(1, 0), (1, 1), (1, 2)])
        self.probe.assert_not_called()

    def test_real_taps_and_other_devices_are_preserved(self):
        other = Mock()
        other.get_source.return_value = Gdk.InputSource.TOUCHSCREEN
        for stamp, device, x in ((101, self.device, 55), (102, self.device, 55),
                                 (102, other, 55), (102, other, 56), (0, other, 56), (0, other, 56)):
            native = self.probe.call_count % 2 == 0
            for kind in (("TOUCH_BEGIN", "TOUCH_END") if native else ("BUTTON_PRESS", "BUTTON_RELEASE")):
                self.emit(kind, stamp, x=x, device=device)
        self.assertEqual(self.probe.call_count, 6)
        for source in (Gdk.InputSource.MOUSE, Gdk.InputSource.PEN):
            device = Mock()
            device.get_source.return_value = source
            self.emit("BUTTON_PRESS", device=device)
            self.emit("BUTTON_RELEASE", device=device)
        self.assertEqual(self.view.lib.lb_mouse.call_count, 4)
        self.assertEqual(self.touch.call_count, 12)
