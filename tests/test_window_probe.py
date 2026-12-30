"""只读取帧、故障判别和检查进程。全部使用模拟窗口、图片与进程。"""

import ctypes
import os
import sys
import unittest
from contextlib import ExitStack
from threading import Event
from unittest.mock import Mock, call, patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QProcess
from PyQt5.QtWidgets import QApplication

import SAA
from app.common import window_status
from app.common.window_status import (
    CaptureError,
    WindowStatus,
    game_window_title,
    get_hwnd,
)
from app.modules.automation import automation, screenshot, window_check
from app.modules.base_task import base_task
from app.ui import window_probe


class CaptureTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.gui = stack.enter_context(patch.object(screenshot, "win32gui"))
        ui = stack.enter_context(patch.object(screenshot, "win32ui"))
        self.draw = stack.enter_context(patch.object(screenshot, "_window_printer")).return_value
        self.crop = stack.enter_context(patch.object(screenshot.ImageUtils, "crop_image"))
        self.gui.IsWindow.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetWindowRect.return_value = (10, 20, 330, 200)
        self.gui.GetClientRect.return_value = (0, 0, 320, 180)
        self.gui.ClientToScreen.return_value = (10, 20)
        self.pixels = ui.CreateBitmapFromHandle.return_value.GetBitmapBits
        self.image = np.zeros((180, 320, 4), dtype=np.uint8)
        self.image[:, :160, 1] = 128
        self.pixels.return_value = self.image.tobytes()
        self.crop.side_effect = lambda frame, *_: (frame, (0, 0, 320, 180))
        self.screen = screenshot.Screenshot.__new__(screenshot.Screenshot)
        self.screen.logger = Mock()
        self.screen.base_width, self.screen.base_height = 1920, 1080

    def grab(self):
        return self.screen.screenshot(72, is_starter=False, is_interval=False)

    def test_error_5_retained_through_cleanup_and_cleared_on_next_success(self):
        def fail(*_):
            ctypes.set_last_error(5)
            return 0

        self.draw.side_effect = fail
        self.gui.ReleaseDC.side_effect = OSError("do not log")
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.DENIED)
        self.assertNotIn("do not log", str(self.screen.logger.error.call_args))
        self.crop.assert_not_called()
        self.gui.ReleaseDC.side_effect = None
        self.draw.side_effect = None
        self.draw.return_value = True
        frame, scale_x, scale_y, _ = self.grab()
        self.assertEqual((scale_x, scale_y, frame.shape), (6, 6, (180, 320, 3)))
        self.assertIsNone(self.screen.failure)

    def test_print_failure_without_error_never_reuses_old_access_denied(self):
        ctypes.set_last_error(5)
        self.draw.return_value = False
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.FAILED)
        self.gui.GetWindowDC.side_effect = ctypes.WinError(5)
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.DENIED)

    def test_missing_minimized_and_invalid_geometry_do_not_request_pixels(self):
        self.gui.IsWindow.return_value = False
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.MISSING)
        self.gui.IsWindow.return_value = True
        self.gui.IsIconic.return_value = True
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.MINIMIZED)
        self.gui.IsIconic.return_value = False
        self.gui.ClientToScreen.return_value = (1, 2)
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.RESIZED)
        self.draw.assert_not_called()

    def test_frame_discarded_on_close_minimize_move_or_resize_during_print(self):
        for method, changed, status in (
            (self.gui.IsWindow, False, WindowStatus.MISSING),
            (self.gui.IsIconic, True, WindowStatus.MINIMIZED),
            (self.gui.GetWindowRect, (11, 20, 331, 200), WindowStatus.RESIZED),
            (self.gui.GetClientRect, (0, 0, 310, 180), WindowStatus.RESIZED),
        ):
            with self.subTest(status=status):
                method.side_effect = [method.return_value, changed]
                self.assertIsNone(self.grab())
                self.assertIs(self.screen.failure, status)
                method.side_effect = None
        self.crop.assert_not_called()

    def test_blank_and_dark_noise_or_cursor_do_not_count_as_a_valid_frame(self):
        self.pixels.return_value = bytes(self.image.nbytes)
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.BLANK)
        self.crop.assert_not_called()
        for h, w in ((720, 1280), (1080, 1920), (2160, 3840)):
            frame = np.zeros((h, w, 3), dtype=np.uint8)
            frame[:, w // 2:] = 3
            frame[:15, :15] = 255
            self.assertTrue(screenshot._blank_frame(frame))
            frame[100:250, 25:300] = 125
            self.assertFalse(screenshot._blank_frame(frame))

    def test_login_wait_only_quiets_blank_logging_and_still_invalidates_the_frame(self):
        self.pixels.return_value = bytes(self.image.nbytes)
        auto = automation.Automation.__new__(automation.Automation)
        auto.running, auto.paused, auto.is_starter = True, False, False
        auto.hwnd = auto.screenshot_hwnd = 72
        auto.current_screenshot = auto.first_screenshot = self.image
        auto.ocr_result, auto._input_at_capture = ["old"], 42
        auto.screenshot = self.screen
        with self.assertRaises(CaptureError) as ctx, window_status.quiet_blank():
            auto.take_screenshot(is_interval=False)
        self.assertIs(ctx.exception.status, WindowStatus.BLANK)
        self.assertIsNone(auto.current_screenshot)
        self.assertIsNone(auto.first_screenshot)
        self.assertIsNone(auto._input_at_capture)
        self.assertEqual(auto.ocr_result, [])
        self.screen.logger.error.assert_not_called()
        self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.BLANK)
        self.screen.logger.error.assert_called_once()
        self.screen.logger.reset_mock()
        self.gui.IsIconic.return_value = True
        with window_status.quiet_blank():
            self.assertIsNone(self.grab())
        self.assertIs(self.screen.failure, WindowStatus.MINIMIZED)
        self.screen.logger.error.assert_called_once()
        self.crop.assert_not_called()

    def test_capture_exception_reaches_home_before_ocr_or_input_and_clears_stale_image(self):
        auto = automation.Automation.__new__(automation.Automation)
        auto.running, auto.paused, auto.is_starter = True, False, False
        auto.hwnd = auto.screenshot_hwnd = 72
        auto.current_screenshot = auto.first_screenshot = self.image
        auto.ocr_result = ["old"]
        auto.screenshot = self.screen
        auto.is_home, auto.click_element, auto.press_key = Mock(), Mock(), Mock()
        self.gui.GetWindowDC.side_effect = ctypes.WinError(5)
        with self.assertRaises(CaptureError) as ctx:
            auto.back_to_home()
        self.assertIs(ctx.exception.status, WindowStatus.DENIED)
        self.assertIsNone(auto.current_screenshot)
        self.assertIsNone(auto.first_screenshot)
        self.assertFalse(auto.ocr_result)
        auto.is_home.assert_not_called()
        auto.click_element.assert_not_called()
        auto.press_key.assert_not_called()


class ConnectTests(unittest.TestCase):
    def test_same_title_prefers_game_class_and_still_supports_child_windows(self):
        with patch.object(window_status, "win32gui") as gui:
            gui.FindWindow.return_value = 17
            self.assertEqual(get_hwnd("尘白禁区", "UnrealWindow"), 17)
            gui.FindWindow.assert_called_once_with("UnrealWindow", "尘白禁区")
            gui.EnumChildWindows.assert_not_called()
            gui.FindWindow.side_effect = [0, 42]
            gui.EnumChildWindows.side_effect = lambda h, fn, handles: fn(43, handles)
            gui.GetClassName.return_value = "UnrealWindow"
            self.assertEqual(get_hwnd("尘白禁区", "UnrealWindow"), 43)
            gui.FindWindow.side_effect = [0, 42]
            gui.GetClassName.return_value = "QtWindow"
            self.assertIsNone(get_hwnd("尘白禁区", "UnrealWindow"))

    def test_no_resize_on_stop_and_no_restore_after_denied_resize(self):
        task = base_task.BaseTask()
        task.logger = Mock()
        task.cancelled = Event()
        with patch.object(base_task, "win32gui") as gui, patch.object(base_task, "config") as config, \
                patch.object(base_task, "ctypes"):
            gui.error = OSError
            gui.GetClientRect.return_value = (0, 0, 1280, 800)
            gui.IsIconic.return_value = False
            gui.GetWindowRect.return_value = (0, 0, 1280, 800)
            config.autoScaling.value = True
            task.cancelled.set()
            self.assertFalse(task.determine_screen_ratio(24))
            gui.SetWindowPos.assert_not_called()
            task.cancelled.clear()
            gui.SetWindowPos.side_effect = PermissionError("test")
            self.assertFalse(task.determine_screen_ratio(24))
            self.assertIs(task.connection_failure, WindowStatus.RESIZE_FAILED)
            self.assertIsNone(task.original_window_rect)

    def test_init_distinguishes_missing_and_minimized_before_any_input(self):
        with patch.object(base_task, "Automation") as auto, patch.object(base_task, "win32gui") as gui, \
                patch.object(base_task, "config") as settings:
            settings.server_interface.value = 1
            task = base_task.BaseTask()
            task.logger = Mock()
            auto.side_effect = CaptureError(WindowStatus.MISSING)
            self.assertFalse(task.init_auto("game"))
            self.assertIs(task.connection_failure, WindowStatus.MISSING)
            auto.side_effect = None
            gui.IsIconic.return_value = True
            gui.GetClientRect.return_value = (0, 0, 1920, 1080)
            self.assertFalse(task.init_auto("game"))
            self.assertIs(task.connection_failure, WindowStatus.MINIMIZED)
            gui.SetWindowPos.assert_not_called()

    def test_child_entry_uses_no_launcher_and_forbids_auto_or_mixed_commands(self):
        with patch.object(window_check, "get_hwnd") as find, patch.object(window_check, "Screenshot") as grab, \
                patch.object(SAA.os, "chdir"):
            for bad in ([], ["--check-window"], ["--check-window", "3"], ["--check-window", "0", "--auto"]):
                self.assertIs(window_check.probe_channel(bad), WindowStatus.CHANNEL)
            with patch.object(sys, "argv", ["SAA.py", "--auto", "--check-window", "1"]):
                self.assertEqual(SAA.main(), WindowStatus.CHANNEL.exit_code)
            find.assert_not_called()
            grab.assert_not_called()
            for channel in (-1, None, 3, False, "0"):
                self.assertIsNone(game_window_title(channel))
            find.return_value = 25
            for channel, title in enumerate(("尘白禁区", "尘白禁区", "Snowbreak: Containment Zone")):
                with patch.object(sys, "argv", ["SAA.py", "--check-window", str(channel)]):
                    self.assertEqual(SAA.main(), WindowStatus.READY.exit_code)
                find.assert_called_with(title, "UnrealWindow")
                grab.return_value.screenshot.assert_called_with(25, is_starter=False, is_interval=False)

    def test_child_reports_missing_denied_blank_and_unknown_errors_without_details(self):
        args = ["--check-window", "0"]
        with patch.object(window_check, "get_hwnd") as find, patch.object(window_check, "Screenshot") as grab:
            find.return_value = None
            self.assertIs(window_check.probe_channel(args), WindowStatus.MISSING)
            grab.assert_not_called()
            find.return_value = 42
            grab.return_value.screenshot.return_value = None
            grab.return_value.failure = WindowStatus.BLANK
            self.assertIs(window_check.probe_channel(args), WindowStatus.BLANK)
            find.side_effect = ctypes.WinError(5)
            self.assertIs(window_check.probe_channel(args), WindowStatus.DENIED)
            find.side_effect = RuntimeError("PRIVATE")
            self.assertIs(window_check.probe_channel(args), WindowStatus.CHECK_FAILED)
            self.assertNotIn("PRIVATE", str(CaptureError("PRIVATE")))


class ProbeProcessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["probe-tests"])

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.factory = stack.enter_context(patch.object(window_probe, "QProcess"))
        self.factory.NotRunning = QProcess.NotRunning
        self.factory.NormalExit = QProcess.NormalExit
        self.factory.FailedToStart = QProcess.FailedToStart
        self.proc = self.factory.return_value
        self.proc.state.return_value = QProcess.NotRunning
        self.probe = window_probe.WindowProbe(None)
        self.result = Mock()
        self.probe.completed.connect(self.result)
        stack.callback(self.probe.cancel)

    def test_single_child_frozen_and_source_and_late_finish_are_isolated(self):
        self.probe.start(-1)
        self.result.assert_called_once_with(WindowStatus.CHANNEL)
        self.factory.assert_not_called()
        self.result.reset_mock()
        for frozen in (False, True):
            with patch.object(sys, "frozen", frozen, create=True):
                self.probe.start(2)
                self.probe.start(1)
                self.assertTrue(self.probe.running)
                self.assertTrue(self.probe.timer.isActive())
                self.proc.start.assert_called_once()
                executable, args = self.proc.start.call_args.args
                self.assertEqual(executable, sys.executable)
                self.assertEqual(args[-2:], ["--check-window", "2"])
                self.assertEqual(len(args) == 2, frozen)
                done = self.proc.finished.connect.call_args.args[0]
                done(WindowStatus.DENIED.exit_code, QProcess.NormalExit)
                done(WindowStatus.READY.exit_code, QProcess.NormalExit)
                self.result.assert_called_once_with(WindowStatus.DENIED)
                self.assertFalse(self.probe.timer.isActive())
                self.assertFalse(self.probe.running)
                self.result.reset_mock()
                self.proc.reset_mock()

    def test_timeout_cancel_failed_start_and_crash_never_report_success(self):
        self.proc.state.return_value = QProcess.Running
        self.probe.start(0)
        self.probe._timeout()
        self.proc.kill.assert_called_once()
        self.proc.waitForFinished.assert_called_once()
        self.probe.start(0)
        self.probe.cancel()
        self.proc.state.return_value = QProcess.NotRunning
        self.probe.start(0)
        self.probe._failed(self.proc, QProcess.FailedToStart)
        for code, status in ((0, QProcess.NormalExit), (49, QProcess.CrashExit), (49, QProcess.NormalExit)):
            self.probe.start(0)
            self.probe._finished(self.proc, code, status)
        self.assertEqual(self.result.call_args_list, [call(WindowStatus.TIMEOUT), call(WindowStatus.CHECK_FAILED),
                         call(WindowStatus.CHECK_FAILED), call(WindowStatus.CHECK_FAILED), call(WindowStatus.READY)])
        self.assertFalse(self.probe.running)
        self.assertFalse(self.probe.timer.isActive())
