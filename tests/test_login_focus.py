"""登录时的前台申请、等待和焦点丢失。窗口、输入、帧和时钟全部模拟。"""
import unittest
from unittest.mock import patch

from app.common.confirmation import InputChanged
from app.common.window_status import CaptureError, WindowStatus
from app.modules.enter_game import enter_game

if __package__:
    from . import test_login as fixtures
else:
    import test_login as fixtures


class LoginFocusTests(unittest.TestCase):
    def setUp(self):
        fixtures.LoginTests.setUp(self)
        self.stack.enter_context(patch.object(enter_game, "LOGIN_SECONDS", 9))
        self.progress = []
        self.task.on_login_progress = self.progress.append
        self.context = self.auto.input_handler.navigation_context
        self.front = self.context.return_value
        self.context.return_value = None
        self.request = self.auto.request_login_foreground
        self.request.return_value = False

    tearDown = fixtures.LoginTests.tearDown

    def assert_no_clicks(self):
        self.auto.click_element.assert_not_called()
        self.auto.click_element_with_pos.assert_not_called()

    def test_activation_requires_idle_and_two_new_frames_even_for_the_same_button(self):
        frames = []

        def activate():
            # 刚切前台后鼠标仍在移动，最后输入时间戳保持不变。
            self.context.side_effect = lambda: self.front if self.now < 10.25 else (123, (200, 100))
            return True

        def capture():
            if self.request.called:
                frames.append(self.now)
            return True

        def click(*args, **kwargs):
            self.assertGreaterEqual(len(frames), 2)
            self.assertGreaterEqual(frames[0], 10.25 + .6 - 1e-6)
            self.auto.is_home.return_value = True
            return True

        self.request.side_effect = activate
        self.auto.take_screenshot.side_effect = capture
        self.auto.click_element_with_pos.side_effect = click
        self.assertTrue(self.task.run())
        self.request.assert_called_once_with()
        self.auto.input_handler.last_input.assert_called()
        self.auto.click_element_with_pos.assert_called_once_with(
            (960, 950), action="verified_click", deadline=10 + enter_game.LOGIN_SECONDS,
        )

    def test_refusal_prompts_user_and_manual_switch_uses_new_button(self):
        self.context.side_effect = lambda: self.front if self.now >= 11 else None
        self.auto.read_text_from_crop.side_effect = lambda **kw: [
            fixtures.label("点击开始游戏", 1000 if self.now >= 11 else 920)
        ]
        self.auto.is_home.side_effect = lambda: self.auto.click_element_with_pos.called
        self.assertTrue(self.task.run())
        self.request.assert_called_once_with()
        self.assertTrue(any("Alt+Tab" in hint and "前台" in hint for hint in self.progress))
        self.auto.click_element_with_pos.assert_called_once_with(
            (1000, 950), action="verified_click", deadline=10 + enter_game.LOGIN_SECONDS,
        )

    def test_request_result_alone_never_authorizes_input_or_repeated_activation(self):
        for accepted in (False, True):
            with self.subTest(accepted=accepted):
                self.auto.reset_mock()
                self.request.return_value = accepted
                start = self.now
                self.assertFalse(self.task.run())
                self.assertLess(self.now - start, enter_game.LOGIN_SECONDS + .4)
                self.request.assert_called_once_with()
                self.assertIn("前台", self.task.report_detail)
                self.assert_no_clicks()

    def test_background_notice_item_or_unknown_frame_is_discarded(self):
        for area in (enter_game.NOTICE_TITLE, enter_game.ITEM_TITLE, None):
            with self.subTest(area=area):
                self.auto.reset_mock()
                self.context.return_value = None
                self.auto.read_text_from_crop.return_value = []

                def activate():
                    self.context.return_value = self.front
                    return True

                self.request.side_effect = activate
                self.auto.find_element.side_effect = lambda *a, area=area, **kw: (
                    self.auto.take_screenshot.call_count == 1 and kw["crop"] == area
                )
                self.auto.is_home.side_effect = lambda: self.auto.take_screenshot.call_count > 1
                self.assertTrue(self.task.run())
                self.request.assert_called_once_with()
                self.assert_no_clicks()

    def test_stop_during_manual_switch_wait_keeps_last_visible_hint(self):
        def check():
            if self.request.called:
                raise RuntimeError("已停止")

        self.auto.check_running.side_effect = check
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.task.run()
        self.request.assert_called_once_with()
        self.assertIn("前台", self.task.login_progress)
        self.assertEqual(self.progress[-1], self.task.login_progress)
        self.assert_no_clicks()

    def test_focus_lost_between_frames_must_not_request_it_back(self):
        self.context.side_effect = lambda: self.front if self.auto.take_screenshot.call_count <= 1 else None
        with self.assertRaises(InputChanged):
            self.task.run()
        self.request.assert_not_called()
        self.assert_no_clicks()

    def test_minimized_during_wait_is_not_misreported_as_a_foreground_timeout(self):
        self.auto.take_screenshot.side_effect = [True, CaptureError(WindowStatus.MINIMIZED)]
        with self.assertRaises(CaptureError) as error:
            self.task.run()
        self.assertIs(error.exception.status, WindowStatus.MINIMIZED)
        self.request.assert_called_once_with()
        self.assert_no_clicks()

    def test_focus_lost_after_submission_preserves_progress_and_never_reactivates(self):
        self.context.side_effect = lambda: None if self.auto.click_element_with_pos.called else self.front
        self.auto.click_element_with_pos.return_value = True
        with self.assertRaises(InputChanged):
            self.task.run()
        self.request.assert_not_called()
        self.auto.click_element_with_pos.assert_called_once()
        self.auto.click_element.assert_not_called()
        self.assertIn("已点击开始游戏", self.task.report_detail)

    def test_start_still_visible_after_submission_warns_once_without_resubmission(self):
        self.context.return_value = self.front
        self.auto.click_element_with_pos.return_value = True
        self.assertFalse(self.task.run())
        self.request.assert_not_called()
        self.auto.click_element_with_pos.assert_called_once()
        self.auto.click_element.assert_not_called()
        self.assertIn("已点击开始游戏，等待大厅", self.progress)
        self.assertEqual(sum("未重复点击" in hint for hint in self.progress), 1)
        self.assertIn("已点击开始游戏", self.task.report_detail)
