"""Offline checks for a one-shot pin, independent of WebKit and a display."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch
import weakref

import cairo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pageitems import CalculatorItem, WebItem
from pincapture import capture_pin, still_from_frame


def frame(width, height):
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    cr = cairo.Context(surface)
    cr.set_source_rgb(1, 0, 0)
    cr.paint()
    cr.rectangle(width / 4, height / 4, width / 2, height / 2)
    cr.set_source_rgb(0, 1, 0)
    cr.fill()
    return surface


class PinTests(unittest.TestCase):
    def setUp(self):
        self.item = WebItem(frame(160, 100), (.1, .2), .4, crop=(40, 25, 120, 75),
                            layout_width=800, layout_height=800)

    def test_crop_restores_layout_from_settled_frame(self):
        still = still_from_frame(self.item.surface, self.item)
        self.assertEqual((still.get_width(), still.get_height()), (50, 50))
        self.assertEqual(set(still.get_data().cast("I")), {0xff00ff00})

    def test_live_snapshot_uses_device_pixels_and_detaches(self):
        live = frame(320, 320)
        tab, done = Mock(), Mock()
        before = bytes(self.item.surface.get_data())
        cancel = capture_pin(tab, self.item, done)
        reply = tab.web.snapshot.call_args.args[0]
        self.assertEqual(tab.mock_calls, [call.web.snapshot(reply)])
        done.assert_not_called()
        reply(live)
        reply(None)
        cancel()
        done.assert_called_once()
        still = done.call_args.args[0]
        cairo.Context(live).paint()
        self.assertEqual((still.get_width(), still.get_height()), (160, 160))
        self.assertEqual(set(still.get_data().cast("I")), {0xff00ff00})
        self.assertEqual(bytes(self.item.surface.get_data()), before)

    def test_tiny_crop_on_last_pixel(self):
        item = CalculatorItem(frame(160, 100), (0, 0), .2, crop=(159, 99, 160, 100))
        still = still_from_frame(frame(16, 10), item)
        self.assertEqual((still.get_width(), still.get_height()), (1, 1))
        self.assertEqual(still.get_data().cast("I")[0], 0xffff0000)

    def test_failed_reply_or_request_never_uses_the_preview(self):
        for failure in (lambda reply: reply(None), RuntimeError("renderer closed")):
            tab, done = Mock(), Mock()
            tab.web.snapshot.side_effect = failure
            capture_pin(tab, self.item, done)
            done.assert_called_once_with(None)

    @patch("pincapture.GLib.timeout_add")
    def test_timeout_ignores_late_frame(self, timeout):
        tab, done = Mock(), Mock()
        capture_pin(tab, self.item, done)
        expire = timeout.call_args.args[1]
        self.assertFalse(expire())
        tab.web.snapshot.call_args.args[0](self.item.surface)
        done.assert_called_once_with(None)

    def test_cancel_releases_references_and_ignores_late_frame(self):
        tab, done = Mock(), Mock()
        item_ref, done_ref = weakref.ref(self.item), weakref.ref(done)
        cancel = capture_pin(tab, self.item, done)
        cancel()
        cancel()
        tab.web.snapshot.call_args.args[0](self.item.surface)
        done.assert_not_called()
        del self.item, done
        self.assertIsNone(item_ref())
        self.assertIsNone(done_ref())


if __name__ == "__main__":
    unittest.main()
