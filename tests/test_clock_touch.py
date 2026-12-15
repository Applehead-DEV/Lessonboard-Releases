"""Small clocks stay freely scalable while ambiguous taps offer larger buttons."""
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

from lessonclock import Clock


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class ClockTouchTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=home.name, XDG_STATE_HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.window = LessonWindow(None)
        self.addCleanup(self.window.destroy)
        self.window.add_blank_page()
        self.manager = self.window.timers

    def clock(self, watch=False, compact=True):
        card = self.manager.add(Clock(self.window.pages[0], 300, 0, watch))
        card.set_compact(compact)
        card.x, card.y, card.width = 160, 160, 120
        self.window.overlay.queue_allocate()
        end = time.monotonic() + 2
        while card.get_allocated_width() != 120 or not card.pin.get_mapped():
            self.assertLess(time.monotonic(), end)
            Gtk.main_iteration_do(False)
            time.sleep(.002)
        return card

    @staticmethod
    def tap(card, x, y, touch=True):
        with patch("timers.finger", return_value=touch):
            for signal, kind in (("button-press-event", Gdk.EventType.BUTTON_PRESS),
                                 ("button-release-event", Gdk.EventType.BUTTON_RELEASE)):
                event = Gdk.Event.new(kind)
                event.button = 1
                event.x = event.x_root = x
                event.y = event.y_root = y
                card.emit(signal, event)

    def test_direct_contact_owns_clock_until_lift_or_cancel(self):
        from types import SimpleNamespace
        card = self.clock(compact=False)
        x, y, w, h = card.scaled_rect(card.more)
        seq = object()
        def send(kind, token=seq):
            event = SimpleNamespace(type=kind, sequence=token,
                                    x=x+w/2, y=y+h/2, x_root=200, y_root=200)
            with patch("timers.finger", return_value=True):
                self.assertTrue(card.touch(card, event))
        for surface in (card, card.floating_grip):
            self.assertTrue(surface.get_events() & Gdk.EventMask.TOUCH_MASK)
        send(Gdk.EventType.TOUCH_BEGIN)
        send(Gdk.EventType.TOUCH_END, object())
        self.assertIs(card.contact, seq)
        self.assertIsNone(self.manager.settings)
        send(Gdk.EventType.TOUCH_CANCEL)
        self.assertIsNone(card.contact)
        self.assertIsNone(card.origin)
        send(Gdk.EventType.TOUCH_BEGIN)
        send(Gdk.EventType.TOUCH_END)
        self.assertIsNone(card.contact)
        self.assertIs(self.manager.settings.card, card)
        self.manager.settings.close()

    @patch("timers.finger", return_value=True)
    def test_modal_grab_interrupts_touch_without_waiting_for_release(self, _finger):
        from types import SimpleNamespace
        card = self.clock(compact=False)
        x, y, width, height = card.scaled_rect(card.more)
        finger = SimpleNamespace(type=Gdk.EventType.TOUCH_BEGIN, sequence=object(),
                                 x=x+width/2, y=y+height/2, x_root=200, y_root=200)
        card.touch(card, finger)
        self.assertIs(self.window.handle_touch, card.touch)
        # Hiding a sibling widget is normal while dragging the card body.
        card.floating_grip.hide()
        card.floating_grip.emit("grab-broken-event", Gdk.Event.new(Gdk.EventType.GRAB_BROKEN))
        self.assertIs(self.window.handle_touch, card.touch)
        blocker = self.window.pan_button
        blocker.grab_add()
        try:
            self.assertIsNone(self.window.handle_touch)
            self.assertIsNone(card.origin)
            self.assertIsNone(card.contact)
        finally:
            blocker.grab_remove()
        finger.type = Gdk.EventType.TOUCH_END
        card.touch(card, finger)
        self.assertIsNone(self.manager.settings)
        finger.sequence = object()
        finger.type = Gdk.EventType.TOUCH_BEGIN
        card.touch(card, finger)
        self.assertIs(self.window.handle_touch, card.touch)
        self.window.window_blurred()
        self.assertIsNone(card.contact)
        self.assertIsNone(self.window.handle_touch)

    def test_only_first_grip_moves_and_interrupted_drop_never_commits(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from movegrip import HandleTouch
        first, second = self.window.pan_button, self.window.pointer_button
        starts = Mock(return_value=True)
        moved, dropped, cancelled = Mock(), Mock(), Mock()
        one = HandleTouch(self.window, starts, moved, dropped, cancelled)
        two = HandleTouch(self.window, starts, moved, dropped, cancelled)
        one.watch(first)
        two.watch(second)
        def event(kind, contact):
            return SimpleNamespace(type=kind, sequence=contact)
        one(first, event(Gdk.EventType.TOUCH_BEGIN, 1))
        two(second, event(Gdk.EventType.TOUCH_BEGIN, 2))
        two(second, event(Gdk.EventType.TOUCH_END, 2))
        one(first, event(Gdk.EventType.TOUCH_UPDATE, 2))
        starts.assert_called_once()
        moved.assert_not_called()
        one(first, event(Gdk.EventType.TOUCH_UPDATE, 1))
        moved.assert_called_once()
        cancelled.side_effect = lambda: self.assertIsNone(self.window.handle_touch)
        first.hide()
        one(first, event(Gdk.EventType.TOUCH_CANCEL, 1))
        one(first, event(Gdk.EventType.TOUCH_END, 1))
        cancelled.assert_called_once()
        dropped.assert_not_called()
        two(second, event(Gdk.EventType.TOUCH_BEGIN, 3))
        dropped.side_effect = lambda *_: second.hide()
        two(second, event(Gdk.EventType.TOUCH_END, 3))
        dropped.assert_called_once()
        cancelled.assert_called_once()
        self.assertIsNone(self.window.handle_touch)

    def test_fresh_contact_reusing_missing_lift_cancels_without_dropping(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from movegrip import HandleTouch

        first, second = self.window.pan_button, self.window.pointer_button
        drop, cancel, finish = Mock(), Mock(), Mock()
        old = HandleTouch(self.window, Mock(return_value=True), Mock(), drop, cancel)
        new = HandleTouch(self.window, Mock(return_value=True), Mock(), finish, Mock())

        def begin(stamp):
            return SimpleNamespace(type=Gdk.EventType.TOUCH_BEGIN, sequence=1, time=stamp)
        old(first, begin(10))
        old(first, begin(10))
        cancel.assert_not_called()
        new(second, begin(20))
        cancel.assert_called_once()
        self.assertIs(self.window.handle_touch, new)
        lift = SimpleNamespace(type=Gdk.EventType.TOUCH_END, sequence=1, time=30)
        old(first, lift)
        new(second, lift)
        drop.assert_not_called()
        finish.assert_called_once()
        self.assertIsNone(self.window.handle_touch)

    def test_near_miss_does_not_pin_or_open_settings(self):
        for watch in (False, True):
            for dx in (-8, 8, 0):
                with self.subTest(watch=watch, dx=dx):
                    card = self.clock(watch)
                    started = card.clock.started
                    x, y, w, h = card.scaled_rect(card.expand)
                    self.tap(card, x + w/2 + dx, y + h/2)
                    self.assertIsNone(self.manager.settings)
                    self.assertIs(card.clock.page, self.window.pages[0])
                    if card.quick:
                        self.assertNotEqual(dx, 0)
                        buttons = card.quick.get_child().get_children()
                        expand = next(b for b in buttons if b.get_tooltip_text() == "Expand")
                        self.assertGreaterEqual(min(expand.get_size_request()), 44)
                        expand.clicked()
                    self.assertIsNone(card.quick)
                    self.assertFalse(card.compact)
                    self.assertEqual(card.clock.started, started)
                    self.manager.remove(card)

    def test_touch_face_opens_strip_mouse_does_not_and_parking_dismisses(self):
        card = self.clock(compact=False)
        self.tap(card, 60, 60, touch=False)
        self.assertIsNone(card.quick)
        self.tap(card, 60, 60)
        self.assertTrue(card.quick)
        self.assertEqual(card.width, 120)
        card.park("left", .25)
        self.assertIsNone(card.quick)

    def test_header_waits_for_its_popovers_and_restores_tooltips(self):
        w = self.window
        bars = w.fullscreen_bars
        self.assertFalse(bars._pinned(w.header))
        panel = self.manager.open()
        self.assertTrue(bars._pinned(w.header))
        self.assertFalse(w.timer_button.get_has_tooltip())
        panel.close()
        self.assertTrue(w.timer_button.get_has_tooltip())
        self.assertFalse(bars._pinned(w.header))
        w.files.control.set_active(True)
        self.assertTrue(bars._pinned(w.header))
        w.files.control.set_active(False)

        # Card settings anchor to a clock, so the header can still hide.
        card = self.clock()
        panel = self.manager.open(card)
        self.assertFalse(bars._pinned(w.header))
        self.assertFalse(card.get_has_tooltip())
        panel.close()
        self.assertTrue(card.get_has_tooltip())

    def test_move_hints_require_real_hover_after_touch_or_drag(self):
        from types import SimpleNamespace
        from movegrip import _hint_input
        w = self.window
        w.calculator._make_controls()
        grips = [w.mover.grip, w.text_overlay.grip, w.calculator.grip,
                 self.clock().floating_grip, self.clock(watch=True).floating_grip]
        for pad in (w.keyboard, w.numpad):
            pad.toggle()
            grips.append(pad.grip)

        def motion(source=Gdk.InputSource.MOUSE, emulated=False, buttons=0):
            return SimpleNamespace(type=Gdk.EventType.MOTION_NOTIFY, state=buttons,
                                   get_source_device=lambda: SimpleNamespace(get_source=lambda: source),
                                   get_pointer_emulated=lambda: emulated)

        for grip in grips:
            with self.subTest(label=grip.get_tooltip_text()):
                def hint(keyboard=False):
                    return grip.emit("query-tooltip", 2, 2, keyboard, Gtk.Tooltip())
                _hint_input(grip, motion())
                self.assertTrue(hint())
                _hint_input(grip, SimpleNamespace(type=Gdk.EventType.TOUCH_BEGIN))
                self.assertFalse(hint())
                self.assertTrue(hint(True))
                _hint_input(grip, motion(Gdk.InputSource.TOUCHSCREEN))
                self.assertFalse(hint())
                _hint_input(grip, motion(emulated=True))
                self.assertFalse(hint())
                _hint_input(grip, motion())
                self.assertTrue(hint())
                _hint_input(grip, motion(buttons=Gdk.ModifierType.BUTTON1_MASK))
                self.assertFalse(hint())

    def test_compact_button_waits_for_release_and_ignores_closed_menu(self):
        card = self.clock(watch=True, compact=False)
        for dismiss in (True, False):
            panel = self.manager.open(card)
            button = next(control for control in panel.accept.get_parent().get_children()
                          if control.get_tooltip_text() == "Compact view")
            button.clicked()
            self.assertFalse(card.compact)
            self.assertIs(self.manager.settings, panel)
            if dismiss:
                panel.close()
            drained = []
            GLib.idle_add(lambda: drained.append(True))
            deadline = time.monotonic() + 1
            while not drained:
                self.assertLess(time.monotonic(), deadline)
                Gtk.main_iteration_do(False)
            self.assertEqual(card.compact, not dismiss)

    def test_switch_and_rename_settle_before_next_tap(self):
        panel = self.manager.open()
        end = time.monotonic() + .35
        while time.monotonic() < end:
            Gtk.main_iteration_do(False)
            time.sleep(.002)
        full = panel.popup.get_allocated_height()
        panel.modes[1].clicked()
        self.assertLess(panel.popup.get_allocated_height(), full)
        panel.modes[0].clicked()
        self.assertEqual(panel.popup.get_allocated_height(), full)
        panel.rename()
        self.assertGreater(panel.entry.get_allocated_width(), 1)
        self.assertGreater(panel.popup.get_allocated_height(), full)
        panel.close()

    def test_tiny_clock_releases_into_gap_but_not_across_neighbor(self):
        card = self.clock()
        x, y, width, height = card.scaled_rect(card.small_play)
        x, y = x+width/2, y+height/2
        self.assertIs(card.target(x, y), card.small_play)
        for touch, drift, paused in ((False, 8, False), (True, 20, False), (True, 8, True)):
            with patch("timers.finger", return_value=touch):
                down = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
                down.button, down.x, down.y = 1, x, y
                down.x_root, down.y_root = x, y
                card.emit("button-press-event", down)
                up = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
                up.button, up.x, up.y = 1, x, y+drift
                up.x_root, up.y_root = x, y+drift
                card.emit("button-release-event", up)
            self.assertEqual(card.clock.started is None, paused)
            self.assertIsNone(card.quick)

    def test_cancel_corner_drag_restores_geometry(self):
        for compact in (False, True):
            card = self.clock(compact=compact)
            for x, y in ((1, 1), (118, 1), (1, card.get_allocated_height()-1),
                         (118, card.get_allocated_height()-1)):
                press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
                press.button = 1
                press.x = press.x_root = x
                press.y = press.y_root = y
                card.emit("button-press-event", press)
                change = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
                change.state = Gdk.ModifierType.BUTTON1_MASK
                change.x_root = x + 36
                change.y_root = y
                card.emit("motion-notify-event", change)
                self.assertNotEqual(card.width, 120)
                card.cancel_move()
                self.assertEqual((card.x, card.y, card.width), (160, 160, 120))
                self.assertIsNone(card.quick)
            self.manager.remove(card)
