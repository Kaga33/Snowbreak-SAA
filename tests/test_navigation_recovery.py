"""只给无消费的导航弃帧，所有输入驱动、前台窗口和时间均为模拟。"""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import (
    InputBusy,
    InputChanged,
    NavigationCheck,
    StaleInput,
    wait_for_idle,
)
from app.modules.automation.automation import Automation
from app.modules.automation.input import Input


class NavigationRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.
        self.context = 12, (10, 30)
        self.stamp = 23
        self.frame = 0
        auto = self.auto = Automation.__new__(Automation)
        auto.running = True
        auto.paused = False
        auto.logger = Mock()
        auto.input_handler = SimpleNamespace(last_input=lambda: self.stamp, navigation_context=lambda: self.context)
        auto.take_screenshot = self.capture
        auto.is_home = lambda: self.frame == 5
        auto.read_text_from_crop = Mock(return_value=[])
        auto.find_element = Mock(side_effect=lambda name, kind, *a, **kw: (self.frame, 50) if kind == "image" else None)
        auto.move_click = Mock(return_value=True)
        auto.mouse_click = auto.move_to = auto.mouse_down = Mock(side_effect=AssertionError("不应有其他输入"))
        auto.press_key = Mock()
        for target, replacement in (("time.monotonic", lambda: self.now), ("time.sleep", self.tick)):
            timer = patch(target, replacement)
            timer.start()
            self.addCleanup(timer.stop)

    def tick(self, seconds):
        self.now += seconds

    def capture(self):
        self.auto.check_running()
        self.frame += 1
        self.auto._input_at_capture = self.stamp
        return True

    def test_motion_rechecks_home_on_new_frame_and_does_not_resend(self):
        sent = []

        def move(x, y, **kw):
            if self.frame == 1:
                self.context = 12, (12, 10)
                self.stamp += 1
                raise StaleInput()
            sent.append((x, y, kw["confirmed_input"]))
            self.context = 12, (22, 20)
            return True

        self.auto.move_click.side_effect = move
        self.assertTrue(self.auto.back_to_home())
        self.assertEqual(sent, [(2, 50, 24)])
        self.assertEqual(self.auto.find_element.call_count, 2)
        self.auto.press_key.assert_not_called()

    def test_new_frame_already_at_home_requires_no_click(self):
        def change_before_capture():
            self.context = 12, (50, 15)
            return self.capture()

        self.auto.take_screenshot = change_before_capture
        self.auto.is_home = lambda: self.frame == 2
        self.assertTrue(self.auto.back_to_home())
        self.auto.find_element.assert_not_called()
        self.auto.move_click.assert_not_called()
        self.auto.press_key.assert_not_called()

    def test_cancel_cannot_repeat_or_trigger_escape_while_original_screen_persists(self):
        self.auto.find_element.side_effect = lambda name, *a, **kw: (1, 2) if name == "取消" else None
        self.auto.is_home = lambda: self.frame == 8
        self.assertTrue(self.auto.back_to_home())
        self.auto.move_click.assert_called_once()
        self.auto.press_key.assert_not_called()

    def test_timestamp_change_without_movement_cannot_authorize_home_retry(self):
        self.auto.move_click.side_effect = StaleInput()
        with self.assertRaises(StaleInput):
            self.auto.back_to_home()
        self.auto.move_click.assert_called_once()
        self.assertEqual(self.frame, 1)
        self.assertIsNone(self.auto._input_at_capture)

    def test_motion_just_before_escape_requires_three_new_frames_and_single_keypress(self):
        self.auto.find_element.return_value = None
        self.auto.find_element.side_effect = None
        self.auto.is_home = lambda: self.frame == 10

        def move_before_escape():
            if self.frame == 3:
                self.context = 12, (60, 20)
                self.stamp = 99
            return self.stamp

        self.auto.input_handler.last_input = move_before_escape
        emitted = []
        self.auto.press_key.side_effect = lambda key: emitted.append((self.frame, key))
        self.assertTrue(self.auto.back_to_home())
        self.assertEqual(emitted, [(6, "esc")])
        self.auto.move_click.assert_not_called()

    def test_only_three_motion_interruptions_and_no_foreground_replacement(self):
        navigation = NavigationCheck(self.auto)
        for n in range(1, 5):
            self.context = 12, (10, 30 + n)
            self.assertIs(navigation.discard_stale(motion_only=True), n < 4)
        for bad in (None, (14, (0, 0)), Mock(), (12, None)):
            self.context = bad
            self.capture()
            with self.assertRaises(InputChanged):
                navigation.check_frame()
            self.assertFalse(navigation.discard_stale())
            if bad != (14, (0, 0)):
                self.assertIsNone(NavigationCheck(self.auto).cursor)

    def test_cursor_motion_without_timestamp_change_must_settle_and_is_bounded(self):
        self.auto.input_handler.navigation_context = lambda: (12, (min(4, round(self.now * 10 - 10)), 0))
        self.assertEqual(wait_for_idle(self.auto, quiet=.6, timeout=5, foreground=12), self.stamp)
        self.assertGreaterEqual(self.now, 2.)
        self.auto.input_handler.navigation_context = lambda: (12, (round(self.now * 10), 0))
        start = self.now
        with self.assertRaises(InputBusy):
            wait_for_idle(self.auto, quiet=.6, timeout=5, foreground=12)
        self.assertLessEqual(self.now - start, 5.11)

    def test_lost_focus_missing_input_and_stop_while_waiting_never_send_input(self):
        for cause, error in (("focus", InputChanged), ("stamp", InputChanged), ("stop", RuntimeError)):
            with self.subTest(cause=cause):
                self.context = 12, (10, 30)
                self.stamp = 23
                self.auto.running = True

                def change():
                    self.context = 12, (20, 30)
                    return self.capture()

                def interrupt(seconds, cause=cause):
                    self.tick(seconds)
                    if cause == "focus":
                        self.context = None
                    elif cause == "stamp":
                        self.stamp = None
                    else:
                        self.auto.running = False

                self.auto.take_screenshot = change
                with patch.object(time, "sleep", interrupt), self.assertRaises(error):
                    self.auto.back_to_home()
                self.auto.move_click.assert_not_called()
                self.auto.press_key.assert_not_called()

    def test_input_driver_refuses_late_motion_focus_loss_and_unreadable_stamp(self):
        for focus, stamp, cursor, error in ((None, 9, (8, 1), InputChanged), (12, None, (8, 1), InputChanged),
                                            (12, 9, (8, 2), StaleInput)):
            with self.subTest(focus=focus, stamp=stamp, cursor=cursor), \
                    patch("app.modules.automation.input.win32gui") as gui, \
                    patch("app.modules.automation.input.win32api") as api:
                driver = Input.__new__(Input)
                driver.hwnd, driver.check_running = 12, self.auto.check_running
                driver.is_mouse_in_use = Mock(return_value=False)
                gui.GetForegroundWindow.side_effect = [12, focus]
                gui.IsIconic.return_value = False
                api.GetCursorPos.side_effect = [(8, 1), cursor]
                api.GetLastInputInfo.return_value = stamp
                with self.assertRaises(error) as exc:
                    driver.move_click(1, 2, confirmed_input=9)
                self.assertIs(type(exc.exception), error)
                gui.PostMessage.assert_not_called()
                api.SetCursorPos.assert_not_called()
