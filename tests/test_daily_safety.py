"""停止、回主页、丢帧与资源释放。使用假的窗口和设备上下文。"""
import time
import unittest
from contextlib import ExitStack, nullcontext
from ctypes import c_short
from threading import Event
from unittest.mock import Mock, call, patch

import numpy as np

from app.common.confirmation import ConfirmationInterrupted, raw_ocr
from app.modules.automation import automation, screenshot
from app.modules.automation.input import Input
from app.modules.base_task.base_task import BaseTask


class AutomationSafety(unittest.TestCase):
    def setUp(self):
        self.auto = automation.Automation.__new__(automation.Automation)
        self.auto.running = True
        self.auto.paused = False
        self.auto.pause_event = Event()
        self.auto.is_starter = False
        self.auto.screenshot_hwnd = self.auto.hwnd = 123
        self.auto.logger = Mock()
        self.auto.screenshot = Mock()
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.gui = self.stack.enter_context(patch.object(screenshot, "win32gui"))
        self.stack.enter_context(patch.object(automation, "win32gui", self.gui))
        self.stack.enter_context(patch("time.sleep"))

    def test_tab_diagnostics_disable_both_debug_image_signals_locally(self):
        pixels = np.ones((8, 8, 3))
        self.auto.current_screenshot = self.auto.first_screenshot = pixels
        self.auto.ocr_result = []
        with patch.object(automation, "signalBus") as bus, patch.object(automation, "config") as settings, \
                patch.object(automation.ImageUtils, "crop_image", return_value=(pixels, (0, 0, 8, 8))):
            settings.showScreenshot.value = True
            self.auto.allow_debug_screenshots = False
            self.auto.find_element("定期", "text", need_ocr=False)
            self.auto.get_crop_form_first_screenshot()
            bus.showScreenshot.emit.assert_not_called()
            self.assertTrue(settings.showScreenshot.value)
            self.assertTrue(automation.Automation.allow_debug_screenshots)
            self.auto.allow_debug_screenshots = True
            self.auto.find_element("定期", "text", need_ocr=False)
            self.auto.get_crop_form_first_screenshot()
            self.assertEqual(bus.showScreenshot.emit.call_count, 2)

    def test_bad_capture_never_reuses_old_frame(self):
        for result in [None, RuntimeError("window lost")]:
            self.auto.current_screenshot = self.auto.first_screenshot = np.ones((2, 2, 3))
            self.auto.ocr_result = [["任务"]]
            self.auto.screenshot.screenshot.side_effect = [result]
            with self.assertRaises(RuntimeError):
                self.auto.take_screenshot()
            self.assertIsNone(self.auto.current_screenshot)
            self.assertIsNone(self.auto.first_screenshot)
            self.assertEqual(self.auto.ocr_result, [])
            self.assertIsNone(self.auto.find_element("任务", "text", need_ocr=False))

    def test_expiry_after_recognition_prevents_click_without_changing_other_callers(self):
        now = 1

        def slow_lookup(*args, **kwargs):
            nonlocal now
            now = 31
            return (10, 15), (50, 60)

        self.auto.find_element = slow_lookup
        self.auto.click_element_with_pos = Mock(return_value=True)
        with patch.object(automation.time, "monotonic", side_effect=lambda: now):
            self.assertFalse(self.auto.click_element("一键领取", "text", deadline=31))
            self.auto.click_element_with_pos.assert_not_called()
            self.assertTrue(self.auto.click_element("一键领取", "text"))
            self.auto.click_element_with_pos.assert_called_once()

    def _timed_mouse(self):
        enter = self.stack.enter_context
        api = enter(patch("app.modules.automation.input.win32api"))
        enter(patch("app.modules.automation.input.win32gui", self.gui))
        enter(patch("app.modules.automation.input.ctypes"))
        clock = enter(patch("app.modules.automation.input.time"))
        enter(patch.object(automation, "time", clock))
        clock.monotonic.return_value = 30.95

        def advance(seconds):
            clock.monotonic.return_value += seconds

        clock.sleep.side_effect = advance
        api.GetCursorPos.return_value = (200, 120)
        self.gui.IsWindow.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.ClientToScreen.return_value = (623, 417)
        self.auto._init_input()
        self.auto.find_element = Mock(return_value=(23, 17))
        return api, clock

    def test_deadline_during_cursor_wait_prevents_activation_and_click(self):
        api, clock = self._timed_mouse()
        for busy in (False, True):
            with self.subTest(busy=busy):
                clock.monotonic.return_value = 30.95
                api.GetCursorPos.side_effect = [(200, 120), (210 if busy else 200, 120)]
                self.assertFalse(self.auto.click_element("一键领取", "text", deadline=31))
                api.SetCursorPos.assert_not_called()
                self.gui.PostMessage.assert_not_called()

    def test_expiry_after_positioning_restores_cursor_without_pressing(self):
        api, clock = self._timed_mouse()
        api.SetCursorPos.side_effect = lambda _: clock.sleep(.1)
        self.assertFalse(self.auto.click_element("一键领取", "text", deadline=31.1))
        self.assertEqual(api.SetCursorPos.call_args_list, [call((623, 417)), call((200, 120))])
        self.gui.PostMessage.assert_called_once()  # 窗口激活，没有按下鼠标。

    def test_expired_verified_click_cannot_reuse_confirmation(self):
        api, _ = self._timed_mouse()
        self.auto._input_at_capture = api.GetLastInputInfo.return_value = 100
        with raw_ocr():
            self.assertFalse(self.auto.click_element("购买", "text", action="verified_click", deadline=31))
            with self.assertRaises(ConfirmationInterrupted):
                self.auto.click_element("购买", "text", action="verified_click")
        api.SetCursorPos.assert_not_called()
        self.gui.PostMessage.assert_not_called()

    def test_press_before_deadline_always_releases_mouse_and_restores_cursor(self):
        api, clock = self._timed_mouse()
        sent = []
        self.gui.PostMessage.side_effect = lambda hwnd, key, *_: sent.append((key, clock.monotonic()))
        self.assertTrue(self.auto.click_element("一键领取", "text", deadline=31.07))
        keys = self.auto.input_handler.WmCode
        self.assertEqual([key for key, _ in sent[1:]], [keys["left_down"], keys["left_up"]])
        self.assertLess(sent[1][1], 31.07)
        self.assertGreater(sent[2][1], 31.07)
        self.assertEqual(api.SetCursorPos.call_args_list, [call((623, 417)), call((200, 120))])

    def test_home_requires_both_exact_labels(self):
        self.auto.find_element = Mock(side_effect=[True, False, True, True])
        self.assertFalse(self.auto.is_home())
        self.assertTrue(self.auto.is_home())
        self.assertEqual([c.args[0] for c in self.auto.find_element.call_args_list], ["基地", "任务"] * 2)
        self.assertTrue(all(c.kwargs["include"] is False for c in self.auto.find_element.call_args_list))

    def test_padded_home_recognition_still_requires_an_exact_unique_label_at_its_original_position(self):
        self.auto.scale_x = self.auto.scale_y = 1
        self.auto.first_screenshot = np.ones((1080, 1920, 3))
        self.auto.find_element = Mock(side_effect=lambda name, *_args, **_kwargs: name == "基地")
        self.auto.read_text_from_crop = Mock()
        row = ["任务", .99, [[37, 21], [87, 45]]]
        with raw_ocr():
            self.auto.read_text_from_crop.return_value = [row]
            self.assertTrue(self.auto.is_home())
            for rows in ([], [row, row], [["住务", *row[1:]]], [["任务", .899, row[2]]],
                         [["任务", .99, [[0, 19], [32, 45]]]], [["任务奖励", *row[1:]]]):
                self.auto.read_text_from_crop.return_value = rows
                self.assertFalse(self.auto.is_home())
        self.auto.screenshot.screenshot.assert_not_called()

    def test_cancel_button_does_not_mean_home(self):
        self.auto.take_screenshot = Mock()
        self.auto.read_text_from_crop = Mock(return_value=[])
        self.auto.is_home = Mock(side_effect=[False, True])
        self.auto.click_element = Mock(side_effect=[False, True])
        self.auto.press_key = Mock()
        self.assertTrue(self.auto.back_to_home())
        self.assertEqual(self.auto.take_screenshot.call_count, 2)
        self.auto.press_key.assert_not_called()

    def test_repeated_home_icon_only_clicks_once_and_still_times_out(self):
        self.auto.take_screenshot = Mock()
        self.auto.read_text_from_crop = Mock(return_value=[])
        self.auto.click_element = Mock(return_value=True)
        self.auto.is_home = Mock(return_value=False)
        with patch.object(automation, "Timer") as timer:
            timer.return_value.start.return_value.reached.side_effect = [False, False, True]
            with self.assertRaises(TimeoutError):
                self.auto.back_to_home()
        self.auto.click_element.assert_called_once()
        self.assertEqual(self.auto.click_element.call_args.kwargs["action"], "verified_click")

    def test_return_animation_with_missing_controls_never_opens_the_exit_prompt(self):
        for clicked in (False, True):
            with self.subTest(home_button=clicked):
                self.auto.take_screenshot = Mock()
                self.auto.read_text_from_crop = Mock(return_value=[])
                self.auto.click_element = Mock(return_value=clicked)
                self.auto.is_home = Mock(side_effect=[False] * (5 if clicked else 2) + [True])
                self.auto.press_key = Mock()
                self.assertTrue(self.auto.back_to_home())
                self.auto.press_key.assert_not_called()
                if clicked:
                    self.auto.click_element.assert_called_once()

    def test_return_key_waits_for_fresh_frames_and_never_repeats_on_unchanged_page(self):
        self.auto.take_screenshot = Mock()
        self.auto.read_text_from_crop = Mock(return_value=[])
        self.auto.click_element = Mock(return_value=False)
        self.auto.is_home = Mock(side_effect=[False] * 6 + [True])
        self.auto.press_key = Mock()
        self.auto._input_at_capture = 91
        self.auto.input_handler = Mock()
        self.auto.input_handler.last_input.return_value = 91
        self.assertTrue(self.auto.back_to_home())
        self.auto.press_key.assert_called_once_with("esc")
        self.auto.is_home = Mock(return_value=False)
        self.auto.press_key.reset_mock()
        self.auto._input_at_capture = 92
        with self.assertRaises(ConfirmationInterrupted):
            self.auto.back_to_home()
        self.auto.press_key.assert_not_called()

    def _prepare_refresh(self):
        self.auto.take_screenshot = Mock()
        self.auto._input_at_capture = 77
        self.auto.click_element = Mock(return_value=True)
        self.auto.press_key = Mock()
        self.auto.is_home = Mock(side_effect=[False, False, False, True])
        notice = [["检测到时间节点变化，需要更新数据", .99, [[0, 0], [256, 40]]]]
        button = [["确定", .99, [[2, 2], [80, 42]]]]
        self.auto.read_text_from_crop = Mock(side_effect=[notice, button, notice, button])

    def test_cross_day_waits_before_new_capture_and_verifies_home(self):
        self._prepare_refresh()
        with patch("app.modules.automation.day_refresh.TaskReceipt.update", return_value=True) as receipt:
            self.assertTrue(self.auto.back_to_home())
            receipt.assert_called_once()
        self.auto.click_element.assert_called_once()
        self.assertEqual(self.auto.click_element.call_args.args[0], "确定")
        self.assertEqual(self.auto.take_screenshot.call_count, 4)
        self.assertGreaterEqual(time.sleep.call_args_list.count(call(.25)), 32)
        self.auto.press_key.assert_not_called()

    def test_cross_day_stops_during_loading_or_if_capture_fails(self):
        self._prepare_refresh()
        self.auto.check_running = Mock(side_effect=[None, RuntimeError("已停止")])
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.auto.back_to_home()
        self.assertEqual(self.auto.take_screenshot.call_count, 2)
        self.auto.click_element.assert_called_once()
        self.auto.press_key.assert_not_called()
        self._prepare_refresh()
        self.auto.check_running = Mock()
        self.auto.take_screenshot.side_effect = [True, True, None]
        with self.assertRaises(automation.CaptureError):
            self.auto.back_to_home()
        self.auto.click_element.assert_called_once()
        self.auto.press_key.assert_not_called()

    def test_stopped_during_pause_never_sends_new_input(self):
        with patch.object(automation, "Input") as driver:
            self.auto._init_input()
        self.auto.pause()
        self.auto.stop()
        self.assertTrue(self.auto.pause_event.is_set())
        for action, args in (
            (self.auto.press_key, ("esc",)), (self.auto.mouse_scroll, (1, 2)),
            (self.auto.click_element_with_pos, ((1, 2),)), (self.auto.move_to, (2, 2)),
            (self.auto.type_string, ("ignored",)), (self.auto.take_screenshot, ()),
        ):
            with self.assertRaisesRegex(RuntimeError, "已停止"):
                action(*args)
        self.assertEqual(driver.return_value.mock_calls, [])
        self.auto.screenshot.screenshot.assert_not_called()

    def test_cancel_during_mouse_wait_and_restore_on_error(self):
        with patch("app.modules.automation.input.win32api") as api, \
                patch("app.modules.automation.input.win32gui", self.gui):
            api.GetCursorPos.return_value = (200, 120)
            driver = Input(123, self.auto.logger, self.auto.check_running)
            def stop_on_poll(_):
                self.auto.stop()
                return False
            driver.is_mouse_in_use = stop_on_poll
            with self.assertRaisesRegex(RuntimeError, "已停止"):
                driver.move_click(23, 17)
            api.SetCursorPos.assert_not_called()
            self.gui.PostMessage.assert_not_called()
            self.auto.reset()
            driver.is_mouse_in_use = Mock(return_value=False)
            self.gui.IsIconic.return_value = False
            self.gui.ClientToScreen.return_value = (623, 417)
            driver.mouse_down = Mock(side_effect=RuntimeError("window lost"))
            with self.assertRaises(RuntimeError):
                driver.move_click(23, 17)
            self.assertEqual(api.SetCursorPos.call_args_list, [call((623, 417)), call((200, 120))])

    def test_verified_click_refuses_intervening_input_and_never_reuses_confirmation(self):
        with patch("app.modules.automation.input.win32api") as api, \
                patch("app.modules.automation.input.win32gui", self.gui):
            api.GetCursorPos.return_value = (200, 120)
            self.gui.IsIconic.return_value = False
            self.gui.ClientToScreen.return_value = (220, 150)
            self.auto._init_input()
            self.auto.screenshot.screenshot.return_value = (np.ones((6, 6, 3)), 1, 1, (0, 0, 6, 6))

            def send():
                self.auto.click_element_with_pos((1, 2), action="verified_click")

            with self.assertRaises(ConfirmationInterrupted):
                send()
            self.auto.take_screenshot()
            with raw_ocr():
                with self.assertRaises(ConfirmationInterrupted):
                    send()
                driver = self.auto.input_handler
                # 即使下一次轮询会空闲，也不能重用价格和位置。
                driver.is_mouse_in_use = Mock(side_effect=[True, False])
                api.GetLastInputInfo.return_value = 100
                self.auto.take_screenshot()
                with self.assertRaises(ConfirmationInterrupted):
                    send()
                driver.is_mouse_in_use.assert_called_once()
                self.auto.take_screenshot()
                api.GetLastInputInfo.return_value = 101
                with self.assertRaises(ConfirmationInterrupted):
                    send()
                api.SetCursorPos.assert_not_called()
                self.gui.PostMessage.assert_not_called()
                driver.is_mouse_in_use = Mock(return_value=False)
                self.auto.take_screenshot()
                send()
                with self.assertRaises(ConfirmationInterrupted):
                    send()
                self.assertEqual(api.SetCursorPos.call_args_list, [call((220, 150)), call((200, 120))])
                self.assertEqual(self.gui.PostMessage.call_count, 3)
                self.auto.take_screenshot()
                self.auto.screenshot.screenshot.return_value = None
                with self.assertRaises(RuntimeError):
                    self.auto.take_screenshot()
                with self.assertRaises(ConfirmationInterrupted):
                    send()

    def test_verified_scroll_obeys_deadline_input_and_single_use_capture(self):
        with patch("app.modules.automation.input.win32api") as api, \
                patch("app.modules.automation.input.win32gui", self.gui), raw_ocr():
            api.GetCursorPos.return_value = (200, 120)
            api.GetLastInputInfo.return_value = 101
            self.gui.IsIconic.return_value = False
            self.gui.ClientToScreen.return_value = (220, 150)
            self.auto._init_input()
            self.auto.input_handler.is_mouse_in_use = Mock(return_value=False)
            self.auto.screenshot.screenshot.return_value = (np.ones((6, 6, 3)), 1, 1, (0, 0, 6, 6))
            self.auto.take_screenshot()
            self.assertFalse(self.auto.verified_scroll(1, 2, -8500, deadline=time.monotonic() - 1))
            self.auto.take_screenshot()
            api.GetLastInputInfo.return_value = 102
            with self.assertRaises(ConfirmationInterrupted):
                self.auto.verified_scroll(1, 2, -8500, deadline=time.monotonic() + 10)
            api.SetCursorPos.assert_not_called()
            self.gui.PostMessage.assert_not_called()
            self.auto.take_screenshot()
            self.assertTrue(self.auto.verified_scroll(1, 2, -8500, deadline=time.monotonic() + 10))
            with self.assertRaises(ConfirmationInterrupted):
                self.auto.click_element_with_pos((1, 2), action="verified_click")
            self.assertEqual(self.gui.PostMessage.call_count, 2)
            self.assertEqual(self.gui.PostMessage.call_args.args[2], -8500 << 16)

    def test_long_character_list_scroll_preserves_signed_wheel_total_and_direction(self):
        driver = Input(123, self.auto.logger, self.auto.check_running)
        with patch.object(driver, "_cursor_at", return_value=nullcontext((904, 538))), \
                patch("app.modules.automation.input.win32gui", self.gui):
            # 54 位角色为 15 页，100 位为 26 页。也覆盖小幅滚动与反向滚动。
            for delta in (15 * 7000, 26 * 7000, -105000, -7000, 120, 32768, -32768):
                with self.subTest(delta=delta):
                    self.gui.PostMessage.reset_mock()
                    driver.mouse_scroll(904, 538, delta)
                    calls = self.gui.PostMessage.call_args_list
                    sent = [c_short(record.args[2] >> 16).value for record in calls]
                    self.assertEqual(sum(sent), delta)
                    self.assertTrue(all(step * delta > 0 for step in sent))
                    self.assertTrue(all(record.args[3] == (538 << 16) | 904 for record in calls))

    def test_stopping_long_scroll_suppresses_remaining_messages(self):
        driver = Input(123, self.auto.logger, self.auto.check_running)
        with patch.object(driver, "_cursor_at", return_value=nullcontext((904, 538))), \
                patch("app.modules.automation.input.win32gui", self.gui):
            self.gui.PostMessage.side_effect = lambda *_: self.auto.stop()
            with self.assertRaisesRegex(RuntimeError, "已停止"):
                driver.mouse_scroll(904, 538, 105000)
            self.gui.PostMessage.assert_called_once()

    def test_minimized_window_never_attempts_capture(self):
        self.gui.IsIconic.return_value = True
        window = screenshot.Screenshot.__new__(screenshot.Screenshot)
        window.logger = self.auto.logger
        self.assertIsNone(window.screenshot(123, is_interval=False))
        self.gui.GetWindowDC.assert_not_called()

    def test_failed_printwindow_releases_every_handle(self):
        self.gui.IsIconic.return_value = False
        self.gui.GetWindowRect.return_value = (0, 0, 800, 520)
        self.gui.GetClientRect.return_value = (0, 0, 784, 461)
        self.gui.ClientToScreen.return_value = (8, 50)
        self.gui.GetWindowDC.return_value = 10
        self.gui.CreateCompatibleDC.return_value = 11
        self.gui.CreateCompatibleBitmap.return_value = 12
        self.gui.SelectObject.return_value = 13
        window = screenshot.Screenshot.__new__(screenshot.Screenshot)
        window.logger = self.auto.logger
        draw = Mock(return_value=0)
        with patch.object(screenshot, "_window_printer", return_value=draw):
            self.assertIsNone(window.screenshot(123, is_interval=False))
        draw.assert_called_once_with(123, 11, 2)
        self.assertEqual(self.gui.mock_calls[-4:], [
            call.SelectObject(11, 13), call.DeleteObject(12), call.DeleteDC(11), call.ReleaseDC(123, 10)])

    def test_16_9_does_not_move_and_rejected_resize_does_not_run(self):
        self.gui.IsIconic.return_value = False
        self.gui.GetClientRect.side_effect = [(0, 0, 3840, 2160), (0, 0, 980, 768), (0, 0, 980, 768)]
        self.gui.GetWindowRect.return_value = (30, 40, 1030, 840)
        task = BaseTask()
        task.logger = self.auto.logger
        with patch("app.modules.base_task.base_task.win32gui", self.gui), \
                patch("app.modules.base_task.base_task.config") as settings, \
                patch("app.modules.base_task.base_task.ctypes"):
            settings.autoScaling.value = True
            self.assertTrue(task.determine_screen_ratio(123))
            self.gui.SetWindowPos.assert_not_called()
            self.assertIsNone(task.original_window_rect)
            self.assertFalse(task.determine_screen_ratio(123))
            self.assertEqual(task.original_window_rect, (30, 40, 1030, 840))
            self.gui.SetWindowPos.assert_called_once()
            settings.set.assert_not_called()
