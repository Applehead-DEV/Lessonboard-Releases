"""Delayed web focus checks must not redirect or reorder on-screen typing."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch, call

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk
from touchkeyboard import TouchKeyboard


class WebKeyOrderTests(unittest.TestCase):
    def setUp(self):
        self.field, self.web = Mock(), Mock()
        self.tab = SimpleNamespace(view=self.field, web=self.web, browser=True)
        window = SimpleNamespace(connect=Mock(), connect_after=Mock(),
                                 get_focus=Mock(return_value=self.field),
                                 calculator=SimpleNamespace(active=self.tab, start=None))
        with patch.object(TouchKeyboard, 'watch'):
            window.numpad = self.pad = TouchKeyboard(window, numeric=True)
            window.keyboard = self.kb = TouchKeyboard(window)
        for pad in (self.pad, self.kb):
            pad.field, pad.popup, pad.shift, pad.manual = self.field, Mock(), False, True
            pad.keys, pad.handles, pad.hint = {}, [], Mock()
            pad._anchor = Mock()
        window.board = Mock()
        self.sent = []
        self.checks = []
        self.web.web_keyboard.side_effect = lambda script, callback: self.checks.append(callback)
        self.web.web_key.side_effect = lambda key: self.sent.append(key) or True

    def type(self, key):
        (self.pad if key.isdigit() else self.kb)._key(Mock(get_label=lambda: key), key)

    def resolve(self):
        self.assertEqual(len(self.checks), 1)
        self.checks.pop()(True)

    def test_keep_web_focus_until_both_pads_leave(self):
        for pad in (self.kb, self.pad):
            pad._target(self.field)
            pad._target(self.field)
        self.kb.hide()
        self.web.keyboard_focus.assert_called_once_with(True)
        self.pad.hide()
        self.assertEqual(self.web.keyboard_focus.call_args_list, [call(True), call(False)])

    def test_focus_hold_ends_on_navigation_blur_and_editor_close(self):
        for leave in (lambda: self.kb.web_leaving(self.field), self.kb._blur,
                      lambda: self.kb._focus(self.kb.window, None)):
            self.web.keyboard_focus.reset_mock()
            self.kb._target(self.field)
            leave()
            self.assertIsNone(self.kb.field)
            self.assertEqual(self.web.keyboard_focus.call_args_list, [call(True), call(False)])

    def test_one_check_at_a_time_across_both_pads(self):
        for key in ('a', '7', 'Backspace', 'b'):
            self.type(key)
            self.kb._cancel()  # Window press gestures also see taps on the pads.
        for _ in range(4):
            self.resolve()
        self.assertEqual(self.sent, ['a', '7', 'Backspace', 'b'])
        self.assertFalse(self.checks)

    def test_stale_reply_after_tapping_another_field_in_same_view(self):
        self.type('x')
        stale = self.checks.pop()
        self.field.translate_coordinates.return_value = None
        self.kb.web_tap(self.field, 10, 20)
        self.type('y')
        stale(True)
        self.resolve()
        self.assertEqual(self.sent, ['y'])

    def test_rejected_check_stops_the_entire_burst(self):
        self.type('x')
        self.type('7')
        self.checks.pop()(False)
        self.assertFalse(self.sent)
        self.assertFalse(self.checks)
        self.assertIsNone(self.kb.field)

    def test_webkit_synthetic_event_does_not_cancel_other_pad(self):
        self.pad.field = None
        self.type("a")
        self.type("b")
        self.pad._physical_key(self.pad.window, Mock(send_event=True))
        self.resolve()
        self.resolve()
        self.assertEqual(self.sent, ["a", "b"])

    def test_web_dispatch_failure_discards_pending_keys(self):
        self.type("a")
        self.type("7")
        self.web.web_key.side_effect = None
        self.web.web_key.return_value = False
        self.resolve()
        self.assertFalse(self.checks)
        self.assertIsNone(self.kb.field)
        self.assertFalse(self.kb._web_keys)

    def test_physical_key_focus_change_blur_and_navigation(self):
        for cancel in (lambda: self.kb._physical_key(None, Mock(send_event=False, keyval=Gdk.KEY_Tab)),
                       lambda: self.kb._focus(None, None), self.kb._blur,
                       lambda: self.kb.web_leaving(self.field), self.kb.hide):
            self.type('x')
            cancel()
            self.resolve()
            self.assertFalse(self.sent)
            self.kb.field = self.field

    def test_enter_advances_desmos_but_ends_browser_input(self):
        for browser in (False, True):
            self.tab.browser = browser
            self.type('Enter')
            self.type('7')
            self.resolve()
            if not browser:
                self.resolve()
            self.assertFalse(self.checks)
        self.assertEqual(self.sent, ['Enter', '7', 'Enter'])

    def test_stalled_renderer_cannot_build_unbounded_backlog(self):
        for _ in range(33):
            self.type('x')
        self.resolve()
        self.assertFalse(self.sent)
        self.assertFalse(self.kb._web_keys)
