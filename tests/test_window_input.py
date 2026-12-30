"""保持光标路径只操作模拟窗口，不读取真实桌面或发送系统输入。"""
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, call, patch

import win32con as wc

from app.common.confirmation import (
    DeliveryUncertain,
    InputBusy,
    InputChanged,
    StaleInput,
    WindowNotMovable,
)
from app.common.window_status import CaptureError
from app.modules.automation import input as base
from app.modules.automation import window_input as win


class WindowInputTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.gui, self.api, self.process = Mock(), Mock(), Mock()
        self.gui.error = OSError
        for module in (base, win):
            stack.enter_context(patch.object(module, "win32api", self.api))
            stack.enter_context(patch.object(module, "win32gui", self.gui))
        stack.enter_context(patch.object(win, "win32process", self.process))
        stack.enter_context(patch.object(base, "ctypes"))
        user = stack.enter_context(patch.object(base, "windll")).user32
        user.MapVirtualKeyW.return_value = 1
        self.clock = stack.enter_context(patch.object(win, "time"))
        self.clock.monotonic.return_value = 10
        self.gui.IsWindow.return_value = self.gui.IsWindowVisible.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetWindowLong.return_value = 0
        self.gui.GetClassName.return_value = "UnrealWindow"
        self.gui.GetWindowText.return_value = "尘白禁区"
        self.gui.GetForegroundWindow.return_value = 222
        self.process.GetWindowThreadProcessId.return_value = (42, 84)
        self.api.GetCursorPos.return_value = (200, 150)
        self.api.GetLastInputInfo.return_value = 123
        self.api.GetTickCount.return_value = 1000
        self.api.GetSystemMetrics.side_effect = {wc.SM_CMONITORS: 1, wc.SM_CXSCREEN: 1920, wc.SM_CYSCREEN: 1080}.get
        self.api.GetAsyncKeyState.return_value = 0
        self.rect = self.origin = (20, 30, 1960, 1140)
        self.gui.GetWindowRect.side_effect = lambda h: self.rect
        self.gui.GetClientRect.return_value = (0, 0, 1920, 1080)
        self.gui.ScreenToClient.side_effect = lambda h, p: (p[0]-self.rect[0]-10, p[1]-self.rect[1]-20)
        self.gui.ClientToScreen.side_effect = lambda h, p: (p[0]+self.rect[0]+10, p[1]+self.rect[1]+20)

        def shift(hwnd, z, x, y, w, h, flags):
            self.assertEqual((hwnd, z, w, h), (101, 0, 0, 0))
            for flag in (wc.SWP_NOSIZE, wc.SWP_NOZORDER, wc.SWP_NOACTIVATE, wc.SWP_NOOWNERZORDER):
                self.assertTrue(flags & flag)
            self.rect = x, y, x+1940, y+1110

        self.gui.SetWindowPos.side_effect = shift
        self.stop = Mock()
        self.driver = win.WindowInput(101, Mock(), self.stop, "尘白禁区")
        self.capture()

    def capture(self):
        self.driver.frame = self.driver.before_capture()

    def tearDown(self):
        self.api.SetCursorPos.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()
        self.gui.SetActiveWindow.assert_not_called()
        self.assertTrue(all(c.args[0] == 101 for c in self.gui.PostMessage.call_args_list))

    def messages(self):
        return [c.args[1] for c in self.gui.PostMessage.call_args_list]

    def test_click_maps_client_coordinates_and_restores_without_desktop_input(self):
        self.assertEqual(self.driver.navigation_context(), (101, (200, 150)))
        self.assertTrue(self.driver.move_click(960, 950, confirmed_input=123))
        self.assertEqual(self.gui.SetWindowPos.call_args_list, [
            call(101, 0, -770, -820, 0, 0, win.MOVE_FLAGS),
            call(101, 0, 20, 30, 0, 0, win.MOVE_FLAGS),
        ])
        self.assertEqual(self.messages(), [wc.WM_ACTIVATE, wc.WM_MOUSEMOVE, wc.WM_LBUTTONDOWN, wc.WM_LBUTTONUP])
        self.gui.PostMessage.assert_any_call(101, wc.WM_LBUTTONDOWN, wc.MK_LBUTTON, 950 << 16 | 960)
        self.assertEqual(self.rect, self.origin)
        with self.assertRaises(InputChanged):
            self.driver.move_click(960, 950)

    def test_no_move_if_already_aligned(self):
        self.assertTrue(self.driver.mouse_click(170, 100))
        self.gui.SetWindowPos.assert_not_called()

    def test_wheel_messages_use_signed_screen_coordinates_and_safe_chunks(self):
        self.api.GetCursorPos.return_value = (-110, 200)
        self.capture()
        self.assertTrue(self.driver.mouse_scroll(960, 540, -36000, confirmed_input=123))
        wheel = [c.args for c in self.gui.PostMessage.call_args_list if c.args[1] == wc.WM_MOUSEWHEEL]
        self.assertEqual([msg[2] >> 16 for msg in wheel], [-32760, -3240])
        self.assertTrue(all(msg[3] == 200 << 16 | (-110 & 0xffff) for msg in wheel))
        self.assertEqual(self.rect, self.origin)

    def test_escape_requires_a_fresh_frame_for_each_press(self):
        self.driver.press_key("esc")
        with self.assertRaises(InputChanged):
            self.driver.press_key("esc")
        self.assertEqual(self.messages(), [wc.WM_KEYDOWN, wc.WM_KEYUP])

    def test_map_opens_with_window_center_under_pointer_and_restores(self):
        def client(h, message, w, l):
            if message == wc.WM_KEYDOWN:
                self.assertEqual(self.gui.ClientToScreen(h, (960, 540)), self.api.GetCursorPos())

        self.gui.PostMessage.side_effect = client
        self.assertTrue(self.driver.open_base_map(123, 14))
        self.assertEqual(self.rect, self.origin)
        self.assertEqual(self.messages()[-2:], [wc.WM_KEYDOWN, wc.WM_KEYUP])
        self.assertIsNone(self.driver.frame)

    def test_only_base_exit_can_reverse_exact_unattended_game_recenter(self):
        def client(h, message, w, l):
            if message == wc.WM_LBUTTONUP:
                # 窗口左移后中心在主屏左边界之外，客户端落点被裁到 0。
                self.api.GetCursorPos.return_value = (0, 646)

        self.gui.PostMessage.side_effect = client
        self.driver.move_click(1650, 44, confirmed_input=123)
        self.api.SetCursorPos.assert_not_called()
        self.api.GetCursorPos.return_value = (200, 150)
        self.capture()
        with patch.object(self.api, "SetCursorPos") as restore:
            self.driver.move_click(1650, 44, confirmed_input=123, base_exit=True)
            restore.assert_called_once_with((200, 150))
        self.assertEqual(self.rect, self.origin)

    def test_no_cursor_reset_when_client_does_not_recenter(self):
        self.clock.monotonic.side_effect = [10, 10.01, 10.10, 10.13]
        verify = Mock()
        self.driver._undo_base_recenter((200, 150), (0, 646), verify)
        verify.assert_not_called()
        self.api.SetCursorPos.assert_not_called()

    def test_exit_does_not_pull_back_after_user_input_or_desktop_changes(self):
        metrics = self.api.GetSystemMetrics.side_effect
        for event in ("typing", "motion", "button", "focus", "different_monitor", "timeout"):
            with self.subTest(event=event):
                self.api.GetSystemMetrics.side_effect = metrics
                self.api.GetCursorPos.return_value = (200, 150)
                self.api.GetLastInputInfo.return_value = 123
                self.api.GetAsyncKeyState.return_value = 0
                self.gui.GetForegroundWindow.return_value = 222
                self.clock.monotonic.return_value = 10
                self.capture()
                self.gui.PostMessage.reset_mock()

                def release(h, message, w, l, event=event):
                    if message != wc.WM_LBUTTONUP:
                        return
                    self.api.GetCursorPos.return_value = (0, 647 if event == "motion" else 646)
                    if event == "typing":
                        self.api.GetLastInputInfo.return_value = 124
                    elif event == "button":
                        self.api.GetAsyncKeyState.return_value = 0x8000
                    elif event == "focus":
                        self.gui.GetForegroundWindow.return_value = 333
                    elif event == "timeout":
                        self.clock.monotonic.return_value = 20

                self.gui.PostMessage.side_effect = release
                if event == "different_monitor":
                    self.api.GetSystemMetrics.side_effect = lambda metric: 2
                self.assertTrue(self.driver.move_click(1650, 44, confirmed_input=123, base_exit=True, deadline=14))
                self.api.SetCursorPos.assert_not_called()
                self.assertEqual(self.rect, self.origin)
                self.assertEqual(self.messages().count(wc.WM_LBUTTONDOWN), 1)

    def test_intervening_input_or_focus_change_blocks_target(self):
        for attr, value, reason in (
                (self.api.GetCursorPos, (500, 600), StaleInput), (self.api.GetLastInputInfo, 124, StaleInput),
                (self.gui.GetForegroundWindow, 102, InputChanged),
                (self.gui.IsIconic, True, CaptureError), (self.gui.IsWindow, False, CaptureError),
                (self.gui.IsWindowVisible, False, CaptureError),
                (self.process.GetWindowThreadProcessId, (42, 99), CaptureError),
                (self.gui.GetWindowText, "其他", CaptureError), (self.gui.GetClassName, "其他", CaptureError),
                (self.gui.GetWindowLong, wc.WS_MAXIMIZE, WindowNotMovable),
                (self.gui.GetWindowLong, wc.WS_CHILD, WindowNotMovable),
                (self.gui.GetClientRect, (0, 0, 1280, 720), CaptureError)):
            with self.subTest(value=value):
                self.capture()
                previous, attr.return_value = attr.return_value, value
                with self.assertRaises(reason):
                    self.driver.move_click(40, 25)
                attr.return_value = previous
        self.gui.PostMessage.assert_not_called()
        self.gui.SetWindowPos.assert_not_called()

    def test_missing_or_stale_confirmation_never_sends_actions(self):
        with self.assertRaises(StaleInput):
            self.driver.mouse_scroll(25, 40, confirmed_input=124)
        with self.assertRaises(InputChanged):
            self.driver.mouse_scroll(25, 40, confirmed_input=123)
        for xy in ((-1, 22), (44, -1), (1920, 12), (123, 1080)):
            self.capture()
            with self.assertRaises(InputChanged):
                self.driver.move_click(*xy)
        self.gui.PostMessage.assert_not_called()
        self.gui.SetWindowPos.assert_not_called()

    def test_waits_for_idle_before_capture_and_honours_stop(self):
        self.api.GetTickCount.side_effect = [125, 180, 600]
        self.capture()
        self.assertEqual(self.clock.sleep.call_count, 2)
        self.api.GetTickCount.side_effect = None
        self.api.GetAsyncKeyState.return_value = 0x8000
        self.clock.monotonic.side_effect = [10, 11, 16]
        with self.assertRaises(InputBusy):
            self.capture()
        self.assertIsNone(self.driver.frame)
        self.gui.PostMessage.assert_not_called()

    def test_deadline_and_stop_after_positioning_always_restore(self):
        def expire(delay):
            if delay == .06:
                self.clock.monotonic.return_value = 20

        self.clock.sleep.side_effect = expire
        self.assertFalse(self.driver.move_click(300, 300, deadline=14))
        self.assertEqual(self.messages(), [wc.WM_ACTIVATE])
        self.assertEqual(self.rect, self.origin)
        self.capture()
        self.clock.sleep.side_effect = lambda delay: setattr(self.stop, "side_effect", RuntimeError("停止"))
        with self.assertRaises(RuntimeError):
            self.driver.move_click(300, 300)
        self.assertEqual(self.rect, self.origin)
        self.assertEqual(self.messages(), [wc.WM_ACTIVATE])

    def test_motion_before_press_abandons_frame_after_down_never_retries(self):
        for delay, expected in ((.09, StaleInput), (.10, DeliveryUncertain), (.14, None)):
            with self.subTest(delay=delay):
                self.gui.PostMessage.reset_mock()
                self.api.GetCursorPos.return_value = (200, 150)
                self.capture()

                def move(d, delay=delay):
                    if d == delay:
                        self.api.GetCursorPos.return_value = (220, 210)

                self.clock.sleep.side_effect = move
                if expected:
                    with self.assertRaises(expected):
                        self.driver.move_click(300, 350)
                else:
                    self.assertTrue(self.driver.move_click(300, 350))
                sent = int(delay != .09)
                self.assertEqual(self.messages().count(wc.WM_LBUTTONDOWN), sent)
                self.assertEqual(self.messages().count(wc.WM_LBUTTONUP), sent)
                self.assertEqual(self.rect, self.origin)
                self.assertIsNone(self.driver.frame)

    def test_release_failure_or_window_loss_cannot_be_replayed(self):
        def fail_up(h, msg, wp, lp):
            if msg == wc.WM_LBUTTONUP:
                raise OSError("release failed")

        self.gui.PostMessage.side_effect = fail_up
        with self.assertRaises(DeliveryUncertain):
            self.driver.move_click(314, 552)
        self.assertEqual(self.rect, self.origin)
        self.assertIsNone(self.driver.frame)
        self.assertEqual(self.messages().count(wc.WM_LBUTTONDOWN), 1)


if __name__ == "__main__":
    unittest.main()
