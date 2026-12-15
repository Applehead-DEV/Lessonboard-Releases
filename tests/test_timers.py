"""Check elapsed time, GTK controls and separation from lesson history."""
import io
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lessonclock import Clock, digits
from preferences import Preferences
import timeralarm


class ClockTests(unittest.TestCase):
    def test_elapsed_fraction_and_missed_deadline(self):
        clock = Clock(None, 60, 35)
        clock.toggle(5)
        clock.toggle(5.5)
        self.assertEqual(clock.read(9), 60)
        clock.toggle(10)
        self.assertEqual(clock.read(10.5), 59)
        self.assertFalse(clock.tick(69.49))
        self.assertTrue(clock.tick(900))
        self.assertFalse(clock.tick(901))
        self.assertEqual(clock.read(901), 0)
        clock.extend(902)
        self.assertEqual(clock.read(905), 57)
        self.assertTrue(clock.tick(962))
        clock.toggle(963)
        self.assertEqual(clock.state, "Ready")

    def test_extension_does_not_change_settings(self):
        clock = Clock(None, 95, 80)
        clock.toggle(0)
        clock.extend(5)
        self.assertEqual(clock.read(10), 145)
        clock.toggle(11)
        clock.extend(25)
        self.assertEqual(clock.read(30), 204)
        clock.configure(95, False, 31)
        self.assertEqual(clock.state, "Paused")
        clock.reset()
        self.assertEqual(clock.read(32), 95)
        clock.toggle(35)
        clock.configure(20, False, 37)
        self.assertEqual(clock.read(38), 19)

    def test_subtract_minute_preserves_original_setting_and_elapsed_fraction(self):
        clock = Clock(None, 121, 50)
        clock.toggle(0)
        clock.toggle(10.5)
        clock.shorten(14)
        self.assertEqual((clock.read(20), clock.state), (51, "Paused"))
        clock.toggle(20)
        self.assertEqual(clock.read(20.5), 50)
        clock.reset()
        self.assertEqual(clock.read(23), 121)
        clock.configure(121, True, 24)
        clock.shorten(25)
        self.assertEqual(clock.total, 121)

    def test_stopwatch(self):
        clock = Clock(None, 30, 50, True)
        clock.toggle(0)
        self.assertFalse(clock.tick(6001))
        self.assertEqual(digits(clock.read(6001)), "100:01")
        clock.configure(30, False, 6005)
        self.assertEqual(clock.read(6006), 29)

    def test_chime(self):
        quiet = timeralarm.samples(0)
        loud = timeralarm.samples(100)
        self.assertFalse(any(quiet))
        with wave.open(io.BytesIO(timeralarm.wav(loud))) as sound:
            self.assertEqual(sound.getnframes(), sound.getframerate())
            self.assertEqual(sound.readframes(timeralarm.RATE), loud)
            self.assertTrue(any(loud))
        with patch.object(timeralarm.threading, "Thread") as thread:
            timeralarm.chime(0, self.fail)
            thread.assert_not_called()

    def test_invalid_saved_values(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, XDG_CONFIG_HOME=directory):
            file = Preferences().path
            file.parent.mkdir(parents=True)
            for value in ("0", "-1", "6000", "oops"):
                file.write_text(f"[board]\ntimer_seconds={value}\ntimer_volume=123\n")
                prefs = Preferences()
                self.assertEqual((prefs.timer_seconds, prefs.timer_volume), (300, 50))


@unittest.skipUnless(Gtk.init_check()[0], "requires a GTK display")
class TimerWindowTests(unittest.TestCase):
    def setUp(self):
        from lessonboard import LessonWindow
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        env = patch.dict(os.environ, XDG_CONFIG_HOME=self.directory.name, XDG_STATE_HOME=self.directory.name)
        env.start()
        self.addCleanup(env.stop)
        self.w = LessonWindow(None)
        self.addCleanup(self.w.destroy)
        self.w.add_blank_page()
        self.manager = self.w.timers

    def add(self, seconds=60):
        self.w.timer_button.clicked()
        panel = self.manager.settings
        panel.minutes.set_value(seconds // 60)
        panel.seconds.set_value(seconds % 60)
        panel.accept.clicked()
        return self.manager.cards[-1]

    def wait_for_layout(self, card, grip_width=None):
        from timers import timer_height
        # GTK can take several frames to allocate a scaled card on a busy display.
        size = card.width, timer_height(card.width, card.compact)
        end = time.monotonic() + 2
        while ((card.get_allocated_width(), card.get_allocated_height()) != size
               or (grip_width is not None and (not card.floating_grip.get_mapped()
                   or card.floating_grip.get_allocated_width() != grip_width))):
            self.assertLess(time.monotonic(), end, "Clock did not reach its requested size")
            Gtk.main_iteration_do(False)
            time.sleep(.002)

    def test_resize_from_either_corner_and_fit_viewport(self):
        from timers import MIN_WIDTH, timer_height, timer_limit
        card = self.add()
        overlay = self.w.overlay
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        w, h = overlay.get_allocated_width(), overlay.get_allocated_height()
        limit = timer_limit(overlay)
        rect = Gdk.Rectangle()
        start = card.clock.started

        # Drag the bottom-right handle out when both edges are flush with the window.
        card.resize_from(w - 200, h - timer_height(200), 200, 10000, False)
        self.manager.position(overlay, card, rect)
        self.assertEqual(rect.width, limit)
        self.assertEqual((rect.x + rect.width, rect.y + rect.height), (w, h))

        # The opposite handle stays anchored, even when dragging beyond the minimum.
        card.resize_from(rect.x, rect.y, rect.width, -10000, True)
        self.manager.position(overlay, card, rect)
        self.assertGreaterEqual(MIN_WIDTH, 5)
        self.assertEqual(rect.width, MIN_WIDTH)
        self.assertEqual((rect.x + rect.width, rect.y + rect.height), (w, h))
        self.assertTrue(card.name.get_visible())
        card.set_compact(True)
        self.assertTrue(card.top_grip.get_visible())
        card.expand.clicked()
        self.assertTrue(card.top_grip.get_visible())
        self.assertEqual(card.width, MIN_WIDTH)
        card.resize_from(rect.x, rect.y, rect.width, 10000, True)
        self.manager.position(overlay, card, rect)
        self.assertEqual(rect.width, limit)
        self.assertEqual(start, card.clock.started)

    def test_move_handle_in_normal_tiny_and_compact_views(self):
        card = self.add()
        handle = card.move_grip
        self.assertTrue(handle.is_ancestor(card))
        self.assertIs(card.name, handle)
        for width, compact in ((316, False), (84, False), (84, True)):
            card.width = width
            card.set_compact(compact)
            self.assertTrue(card.name.get_visible())
            self.assertEqual(card.name.get_text(), digits(card.value) if compact else "")
            card.x, card.y = 80, 80
            self.w.overlay.queue_allocate()
            self.wait_for_layout(card)
            press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
            x, y, w, h = card.scaled_rect(handle)
            press.x, press.y = x + w/2, y + h/2
            self.assertIs(card.target(press.x, press.y), handle)
            if not compact:
                for button in (card.less, card.extra, card.play, card.more, card.pin, card.bottom_grip):
                    x, y, w, h = card.scaled_rect(button)
                    self.assertIs(card.target(x+w/2, y+h/2), button)
            # Allocation can move the card up to fit a short viewport.
            start_x, start_y = card.x, card.y
            # Root coordinates must stay on the board even when the
            # window manager centers the app on a large desktop.
            _, left, top = card.get_window().get_origin()
            press.button, press.x_root, press.y_root = 1, left + press.x, top + press.y
            card.emit("button-press-event", press)
            move = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
            move.state = Gdk.ModifierType.BUTTON1_MASK
            move.x_root, move.y_root = press.x_root - 20, press.y_root + 30
            card.emit("motion-notify-event", move)
            card.emit("button-release-event", Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE))
            self.assertEqual((card.x, card.y, card.width), (start_x - 20, start_y + 30, width))

    def test_each_corner_resizes_around_its_opposite_without_pressing_buttons(self):
        from timers import timer_height
        for watch, wide in ((False, False), (True, False), (False, True)):
            card = self.manager.add(Clock(self.w.pages[0], 300, 0, watch))
            if wide:
                # Reproduce a native theme with minimums larger than the design.
                for control in card.targets:
                    if isinstance(control, Gtk.Button):
                        control.set_size_request(92, 60)
            started = card.clock.started
            for compact in (False, True):
                card.set_compact(compact)
                width = card.width = 84
                height = timer_height(width, compact)
                card.x, card.y = 160, 160
                self.w.overlay.queue_allocate()
                self.wait_for_layout(card)
                for btn in (card.pin, card.more, card.reset, card.expand, card.less, card.extra,
                            card.play, card.small_play):
                    if btn.get_mapped():
                        x, y, bw, bh = card.scaled_rect(btn)
                        with self.subTest(watch=watch, compact=compact, button=btn.get_tooltip_text()):
                            self.assertLessEqual(x+bw, width+1)
                            self.assertLessEqual(y+bh, height+1)
                            self.assertIs(card.target(x+bw/2, y+bh/2), btn)
                for left, top, grip in ((True, True, card.top_grip), (False, True, card.top_right_grip),
                                        (True, False, card.bottom_left_grip), (False, False, card.bottom_grip)):
                    with self.subTest(watch=watch, compact=compact, left=left, top=top):
                        press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
                        press.x = 1 if left else width-2
                        press.y = 1 if top else height-2
                        press.button, press.x_root, press.y_root = 1, 200, 200
                        card.emit("button-press-event", press)
                        self.assertIs(card.pressed, grip)
                        move = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
                        move.state = Gdk.ModifierType.BUTTON1_MASK
                        for delta in (30, -20, 0):
                            move.x_root = 200 + (-delta if left else delta)
                            move.y_root = 200 + (-delta if top else delta)
                            card.emit("motion-notify-event", move)
                            self.assertEqual(card.width, width+delta)
                            self.assertEqual(card.x, 160-delta if left else 160)
                            self.assertEqual(card.y, 160+height-timer_height(width+delta, compact) if top else 160)
                        card.emit("button-release-event", Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE))
                        self.assertFalse(self.manager.settings)
                        self.assertEqual(card.clock.started, started)
            self.manager.remove(card)

    def test_floating_clock_grip_and_local_tooltip(self):
        from unittest.mock import Mock
        from movegrip import TOOL_SIZE
        for watch in (False, True):
            card = self.manager.add(Clock(self.w.pages[0], 300, 0, watch))
            for compact in (False, True):
                card.set_compact(compact)
                card.width = 84
                card.x, card.y = 100, 100
                self.w.overlay.queue_allocate()
                card.show_handle()
                self.wait_for_layout(card, TOOL_SIZE)
                grip = card.floating_grip
                self.assertTrue(grip.get_mapped())
                self.assertEqual(grip.get_allocated_width(), TOOL_SIZE)
                button = card.small_play if compact else card.play
                # The design-size widgets must not intercept scaled hovers,
                # including when a dynamic label changes during playback.
                button.clicked()
                self.assertEqual(button.get_tooltip_text(), "Resume")
                self.assertTrue(card.get_has_tooltip())
                for child in (*card.targets, *card.corners):
                    self.assertTrue(child.get_tooltip_text())
                    self.assertFalse(child.get_has_tooltip())
                button.clicked()
                x, y, w, h = card.scaled_rect(button)
                px, py = x + w//2, y + h//2
                tip = Mock()
                self.assertTrue(card.tooltip(card, px, py, False, tip))
                tip.set_text.assert_called_once_with(button.get_tooltip_text())
                area = tip.set_tip_area.call_args.args[0]
                self.assertEqual((area.x+area.width//2, area.y+area.height//2), (px, py))
                gx, gy = grip.translate_coordinates(self.w.overlay, 0, 0)
                down = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
                down.button, down.x_root, down.y_root = 1, 130, 94
                grip.emit("button-press-event", down)
                self.assertFalse(card.tooltip(card, px, py, False, tip))
                move = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
                move.state = Gdk.ModifierType.BUTTON1_MASK
                move.x_root, move.y_root = 170, 122
                grip.emit("motion-notify-event", move)
                rect = Gdk.Rectangle()
                self.assertTrue(self.manager.position(self.w.overlay, grip, rect))
                self.assertEqual((rect.x, rect.y), (gx+40, gy+28))
                up = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
                up.button, up.x_root, up.y_root = 1, 170, 122
                grip.emit("button-release-event", up)
                self.assertEqual((card.x, card.y, card.width), (140, 128, 84))
                card.park("left", .3)
                self.assertFalse(grip.get_visible())
                self.manager.restore(card.parked)
            self.manager.remove(card)
            self.assertIsNone(grip.get_parent())

    def test_expand_compact_clock_preserves_playback(self):
        for watch in (False, True):
            card = self.manager.add(Clock(self.w.pages[0], 300, 0, watch))
            original = card.width
            for width, paused in ((240, False), (224, True)):
                with self.subTest(watch=watch, paused=paused):
                    if paused:
                        card.toggle()
                    started, state = card.clock.started, card.clock.state
                    self.assertTrue(card.expand.get_visible())
                    self.assertEqual(card.expand.get_tooltip_text(), "Compact view")
                    card.expand.clicked()
                    self.assertTrue(card.compact)
                    self.assertEqual(card.expand.get_tooltip_text(), "Expand")
                    self.assertIsNone(self.manager.settings)
                    card.width = width
                    self.w.overlay.queue_allocate()
                    end = time.monotonic() + 2
                    while card.get_allocated_width() != width or not card.expand.get_mapped():
                        self.assertLess(time.monotonic(), end)
                        Gtk.main_iteration_do(False)
                        time.sleep(.002)
                    # Late-mapped buttons must not stack native input windows
                    # alongside the event layer that handles scaled clicks.
                    self.assertNotEqual(card.small_play.get_window(), card.get_window())
                    x, y, bw, bh = card.scaled_rect(card.expand)
                    for signal, kind in (("button-press-event", Gdk.EventType.BUTTON_PRESS),
                                         ("button-release-event", Gdk.EventType.BUTTON_RELEASE)):
                        event = Gdk.Event.new(kind)
                        event.button = 1
                        event.x, event.y = x + bw//2, y + bh//2
                        card.emit(signal, event)
                    self.assertFalse(card.compact)
                    self.assertEqual(card.width, original)
                    self.assertEqual((card.clock.started, card.clock.state), (started, state))
            self.manager.remove(card)

    def test_timer_and_stopwatch_start_at_page_corner_and_resize_compact(self):
        from timers import timer_height, timer_limit
        overlay = self.w.overlay
        for watch in (True, False):
            with self.subTest(watch=watch):
                left, top, w, h = self.w.visible_page_bounds()
                card = self.manager.add(Clock(self.w.pages[0], 300, 0, watch))
                self.assertEqual(card.width, min(240, max(128, round(w/8))))
                self.assertAlmostEqual(card.x+card.width, left+w-10, delta=1)
                self.assertAlmostEqual(card.y, top+10, delta=1)
                card.width = 150
                start = card.clock.started
                card.set_compact(True)
                self.assertEqual(card.width, 150)
                self.assertGreaterEqual(timer_height(1, True), 5)
                card.resize_from(50, 30, 150, -70, True)
                self.assertEqual(card.x, 120)
                self.assertEqual(card.y+timer_height(card.width, True), 30+timer_height(150, True))
                card.set_compact(False)
                self.assertEqual(card.width, 150)
                card.set_compact(True)
                self.assertEqual(card.width, 80)
                card.resize_from(0, 0, 80, 10000, False)
                self.assertEqual(card.width, timer_limit(overlay, True))
                self.assertEqual(card.clock.started, start)
                with patch("timers.Gtk.MessageDialog", side_effect=AssertionError("unexpected dialog")):
                    self.manager.open(card).delete.clicked()
                self.assertFalse(self.manager.cards)

    def test_subtract_minute_sounds_once_when_running_or_paused(self):
        with patch("timers.now", return_value=10), patch.object(self.manager, "play") as sound:
            for seconds, paused in ((60, False), (60, True), (15, True)):
                sound.reset_mock()
                card = self.add(seconds)
                if paused:
                    card.play.clicked()
                card.less.clicked()
                self.assertEqual((card.value, card.clock.state), (0, "Time’s up"))
                self.assertFalse(card.less.get_sensitive())
                card.less.clicked()
                self.manager.update()
                sound.assert_called_once_with(50)
                card.reset.clicked()
                self.assertEqual(card.value, seconds)

    def test_panel_and_restart(self):
        panel = self.manager.open()
        self.assertEqual(list(panel.presets), [5, 10, 15, 30])
        for button in (*panel.presets.values(), panel.minutes, panel.seconds, panel.volume,
                       panel.entry, panel.accept):
            self.assertTrue(button.get_tooltip_text())
        panel.set_mode(True)
        self.assertEqual(panel.entry.get_tooltip_text(), "Stopwatch name")
        panel.set_mode(False)
        self.assertEqual(panel.entry.get_tooltip_text(), "Timer name")
        panel.presets[15].clicked()
        self.assertEqual(panel.duration(), 900)
        panel.minutes.set_value(0)
        self.assertFalse(panel.accept.get_sensitive())
        panel.minutes.set_value(99)
        panel.seconds.set_value(59)
        panel.volume.set_value(72)
        panel.mute.clicked()
        self.assertFalse(panel.preview.get_sensitive())
        panel.mute.clicked()
        with patch.object(self.manager, "play") as sound:
            panel.preview.clicked()
            sound.assert_called_once_with(72)
        panel.accept.clicked()
        card, = self.manager.cards
        card.play.clicked()
        card.extra.clicked()
        panel = self.manager.open(card)
        panel.rename()
        panel.entry.set_text("Quiz")
        panel.accept.clicked()
        self.assertEqual(card.name.get_text(), "Quiz")
        self.assertEqual((card.title(), card.value, card.clock.state), ("Quiz", 6059, "Paused"))
        panel = self.manager.open(card)
        panel.set_preset(10)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.keyval = Gdk.KEY_Escape
        self.assertTrue(self.w.key_press(self.w, event))
        self.assertIsNone(self.manager.settings)
        self.w.destroy()
        self.assertFalse(self.manager.source)
        self.assertFalse(self.manager.cards)
        prefs = Preferences()
        self.assertEqual((prefs.timer_seconds, prefs.timer_volume), (5999, 72))

    def test_pin_reorder_duplicate_unpin_and_clean_project(self):
        from lessonfiles import lesson_snapshot
        w = self.w
        card = self.add()
        page = w.pages[0]
        w.duplicate_preview_page(page)
        self.assertFalse(card.get_visible())
        self.assertEqual(len(self.manager.cards), 1)
        w.reorder_preview_page(w.pages[w.index], -1)
        self.assertIs(card.clock.page, page)
        w.select_preview_page(page)
        self.assertTrue(card.get_visible())
        card.pin.clicked()
        w.move_page(-1)
        self.assertTrue(card.get_visible())
        card.pin.clicked()
        self.assertIs(card.clock.page, w.pages[0])
        from canvas import visible_layers
        for editable in (False, True):
            for _, _, ops, _ in lesson_snapshot(w, editable=editable):
                self.assertFalse(list(visible_layers(ops)))
        self.assertTrue(all(not p.strokes for p in w.pages))
        card.more.clicked()
        self.manager.settings.shrink()
        self.assertTrue(card.compact)
        card.expand.clicked()
        self.assertFalse(card.compact)
        self.manager.clear()
        self.assertEqual(self.manager.source, 0)

    def test_expiry_away_and_jump(self):
        with patch("timers.now", return_value=20) as current, patch.object(self.manager, "play") as sound:
            first = self.add(3)
            second = self.add(3)
            self.w.add_blank_page()
            current.return_value = 25
            self.manager.update()
            self.manager.update()
            sound.assert_called_once_with(50)
            self.assertEqual(self.w.index, 1)
            self.assertIs(self.manager.expired, first)
            self.assertEqual(self.manager.jump.get_tooltip_text(), self.manager.jump.get_label())
            self.manager.alert.get_children()[-1].clicked()
            self.assertIs(self.manager.expired, second)
            self.manager.jump.clicked()
            self.assertEqual(self.w.index, 0)
            self.assertIsNone(self.manager.alert)
            self.assertEqual(second.clock.state, "Time’s up")
            second.play.clicked()
            self.assertEqual(second.clock.state, "Ready")
            self.assertFalse(self.manager.source)

    def test_page_removal_and_running_timer_confirmation(self):
        card = self.add()
        def answer(response):
            def respond():
                for window in Gtk.Window.list_toplevels():
                    if isinstance(window, Gtk.MessageDialog):
                        window.response(response)
                return False
            GLib.idle_add(respond)
        answer(Gtk.ResponseType.CANCEL)
        self.w.remove_preview_page(self.w.pages[0])
        self.assertIs(card.clock.page, self.w.pages[0])
        answer(Gtk.ResponseType.ACCEPT)
        self.w.remove_preview_page(self.w.pages[0])
        self.assertIsNone(card.clock.page)
        self.assertTrue(card.get_visible())
        with patch("timers.Gtk.MessageDialog", side_effect=AssertionError("unexpected dialog")):
            self.manager.open(card).delete.clicked()
        self.assertFalse(self.manager.cards)

    def test_parked_clock_alarm_pin_and_cleanup(self):
        w = self.w
        with patch("timers.now", return_value=10) as at, patch.object(self.manager, "play") as sound:
            card = self.add(12)
            card.park("right", .6)
            self.assertFalse(card.get_visible())
            w.add_blank_page()
            self.assertFalse(w.park_tabs.groups)
            w.move_page(-1)
            self.assertIn("right", w.park_tabs.groups)
            card.pin_here()
            w.move_page(1)
            self.assertIn("right", w.park_tabs.groups)
            at.return_value = 23
            self.manager.update()
            sound.assert_called_once()
            self.assertIs(self.manager.expired, card)
            self.manager.jump.clicked()
            self.assertTrue(card.get_visible())
            self.assertFalse(w.park_tabs.groups)
            self.assertEqual(card.clock.state, "Time’s up")
            card.park("bottom", .4)
            self.manager.clear()
            self.assertFalse(w.park_tabs.groups)
            self.assertIsNone(self.manager.alert)

    def test_real_dispatch_and_silent_alarm(self):
        with patch.object(self.manager, "play") as sound:
            panel = self.manager.open()
            panel.minutes.set_value(0)
            panel.seconds.set_value(1)
            panel.volume.set_value(0)
            panel.accept.clicked()
            card, = self.manager.cards
            end = time.monotonic() + 4
            while self.manager.source and time.monotonic() < end:
                Gtk.main_iteration_do(False)
                time.sleep(.002)
            self.assertTrue(card.get_mapped())
            self.assertEqual(card.clock.state, "Time’s up")
            self.assertEqual(card.value, 0)
            sound.assert_not_called()
