"""自动登录请求前台的离线检查。窗口查询、前台切换和输入对象全部隔离。"""

import unittest
from unittest.mock import Mock, patch

from pywintypes import error as Win32Error

from app.common.window_status import CaptureError, WindowStatus, game_window_title
from app.modules.automation import automation


class LoginActivationTests(unittest.TestCase):
    def setUp(self):
        auto = self.auto = automation.Automation.__new__(automation.Automation)
        auto.running, auto.paused, auto.is_starter = True, False, False
        auto.window_title = game_window_title(0)
        auto.window_class = "UnrealWindow"
        auto.hwnd = auto.screenshot_hwnd = 72
        auto.input_handler = Mock()
        self.gui = self.enter_mock('win32gui')
        self.find = self.enter_mock('get_hwnd')
        self.find.return_value = auto.hwnd
        self.gui.GetClassName.return_value = auto.window_class
        self.gui.IsWindow.return_value = self.gui.IsWindowVisible.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetForegroundWindow.return_value = 12

    def enter_mock(self, name):
        stub = patch.object(automation, name)
        self.addCleanup(stub.stop)
        return stub.start()

    def tearDown(self):
        self.assertEqual(self.auto.input_handler.mock_calls, [])
        allowed = {'IsWindow', 'GetClassName', 'IsWindowVisible', 'IsIconic',
                   'GetForegroundWindow', 'SetForegroundWindow'}
        for name, args, _ in self.gui.method_calls:
            self.assertIn(name, allowed)
            if name != 'GetForegroundWindow':
                self.assertEqual(args, (72,))

    def test_foreground_game_is_left_in_place(self):
        self.gui.GetForegroundWindow.return_value = 72
        self.assertIs(self.auto.request_login_foreground(), True)
        self.find.assert_called_with("尘白禁区", "UnrealWindow")
        self.gui.SetForegroundWindow.assert_not_called()

    def test_one_request_then_check_actual_foreground(self):
        self.auto.window_title = game_window_title(2)
        self.gui.GetForegroundWindow.side_effect = [12, 72]
        self.gui.SetForegroundWindow.return_value = None
        self.assertIs(self.auto.request_login_foreground(), True)
        self.find.assert_called_with("Snowbreak: Containment Zone", "UnrealWindow")
        self.gui.SetForegroundWindow.assert_called_once_with(72)

    def test_denial_or_delayed_activation_never_forces_or_retries(self):
        for failure in (None, OSError("denied"), Win32Error(0, 'SetForegroundWindow', 'denied')):
            with self.subTest(failure=failure):
                self.gui.SetForegroundWindow.reset_mock()
                self.gui.SetForegroundWindow.side_effect = failure
                self.assertIs(self.auto.request_login_foreground(), False)
                self.gui.SetForegroundWindow.assert_called_once_with(72)

    def test_launcher_unrelated_title_and_mismatched_capture_target_are_rejected(self):
        for attr, value in (('is_starter', True), ('window_class', 'QtWindow'), ('window_title', '其他游戏'),
                            ('hwnd', 0), ('screenshot_hwnd', 73)):
            with self.subTest(attr=attr), patch.object(self.auto, attr, value), self.assertRaises(CaptureError) as ctx:
                self.auto.request_login_foreground()
            self.assertIs(ctx.exception.status, WindowStatus.MISSING)
        self.find.assert_not_called()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_lost_replaced_hidden_or_minimized_window_never_activated(self):
        self.gui.GetForegroundWindow.return_value = 72
        for query, value, status in (
                (self.find, None, WindowStatus.MISSING), (self.find, 73, WindowStatus.MISSING),
                (self.gui.IsWindow, False, WindowStatus.MISSING),
                (self.gui.GetClassName, 'QtWindow', WindowStatus.MISSING),
                (self.gui.IsWindowVisible, False, WindowStatus.MISSING),
                (self.gui.IsIconic, True, WindowStatus.MINIMIZED)):
            with self.subTest(value=value):
                previous = query.return_value
                query.return_value = value
                try:
                    with self.assertRaises(CaptureError) as ctx:
                        self.auto.request_login_foreground()
                    self.assertIs(ctx.exception.status, status)
                finally:
                    query.return_value = previous
        self.gui.SetForegroundWindow.assert_not_called()

    def test_changed_handle_during_activation_is_not_retargeted(self):
        for failure in (None, OSError('denied')):
            with self.subTest(failure=failure):
                self.find.side_effect = [72, 73]
                self.gui.SetForegroundWindow.reset_mock()
                self.gui.SetForegroundWindow.side_effect = failure
                with self.assertRaises(CaptureError) as ctx:
                    self.auto.request_login_foreground()
                self.assertIs(ctx.exception.status, WindowStatus.MISSING)
                self.gui.SetForegroundWindow.assert_called_once_with(72)
                self.assertEqual(self.auto.hwnd, 72)

    def test_invalid_window_error_is_not_a_recoverable_denial(self):
        self.gui.GetClassName.side_effect = Win32Error(1400, 'GetClassName', 'invalid handle')
        with self.assertRaises(CaptureError) as ctx:
            self.auto.request_login_foreground()
        self.assertIs(ctx.exception.status, WindowStatus.MISSING)
        self.gui.SetForegroundWindow.assert_not_called()

    def test_stop_before_or_during_preflight_prevents_activation(self):
        self.auto.running = False
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.auto.request_login_foreground()
        self.find.assert_not_called()
        self.auto.running = True

        def stop():
            self.auto.running = False
            return 12

        self.gui.GetForegroundWindow.side_effect = stop
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.auto.request_login_foreground()
        self.gui.SetForegroundWindow.assert_not_called()

    def test_stop_during_denied_request_propagates(self):
        def stop(_):
            self.auto.running = False
            raise OSError("denied")

        self.gui.SetForegroundWindow.side_effect = stop
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.auto.request_login_foreground()
        self.gui.SetForegroundWindow.assert_called_once_with(72)
