"""登录加载、开始按钮和公告。人工文字画面，窗口、取帧、输入均隔离。"""
import sys
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from app.common import confirmation
from app.common.confirmation import (
    ConfirmationInterrupted,
    InputBusy,
    InputChanged,
    StaleInput,
    raw_text_required,
)
from app.common.image_utils import ImageUtils
from app.common.window_status import CaptureError, WindowStatus, quiet_blank_active
from app.modules.automation import automation, timer
from app.modules.automation.screenshot import _blank_frame
from app.modules.enter_game import enter_game
from app.modules.ocr.ocr import OCR

if __package__:
    from .test_reward_ocr import FONT, frame
else:
    from test_reward_ocr import FONT, frame


def label(text="开始游戏", x=960, y=950, score=.99):
    left, top, _, _ = enter_game.START_AREA
    return [text, score, [[x - left - 20, y - top - 12], [x - left + 20, y - top + 12]]]


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.auto = auto = Mock(scale_x=1, scale_y=1, _input_at_capture=42, hwnd=123)
        auto.input_handler.navigation_context.return_value = (123, (100, 100))
        auto.input_handler.last_input.return_value = 42
        auto.click_element.return_value = auto.find_element.return_value = False
        auto.is_home.return_value = False
        auto.read_text_from_crop.return_value = [label()]
        self.task = enter_game.EnterGameModule(auto, Mock())
        self.now = 10

        def advance(seconds):
            self.now += seconds

        self.clock = SimpleNamespace(monotonic=lambda: self.now, sleep=advance)
        for module in (timer, enter_game, automation, confirmation):
            self.stack.enter_context(patch.object(module, "time", self.clock))

    def tearDown(self):
        self.assertFalse(raw_text_required.get())
        self.assertFalse(quiet_blank_active.get())

    def test_loading_breaks_pair_and_cannot_repeat_start(self):
        blank = CaptureError(WindowStatus.BLANK)
        self.auto.take_screenshot.side_effect = [blank, blank, True, blank, True, True, True, blank, True]
        self.auto.is_home.side_effect = [False, False, False, False, True]
        self.auto.read_text_from_crop.return_value = [label("游戏", 1000), label("开始", 920)]

        def click(*args, **kwargs):
            self.assertEqual(self.auto.take_screenshot.call_count, 6)
            return True

        self.auto.click_element_with_pos.side_effect = click
        self.assertTrue(self.task.run())
        self.auto.click_element_with_pos.assert_called_once_with((960, 950), action="verified_click",
                                                                 deadline=10 + enter_game.LOGIN_SECONDS)
        self.assertEqual(self.auto.is_home.call_count, 5)
        self.assertEqual(self.auto.read_text_from_crop.call_count, 4)
        self.task.logger.error.assert_not_called()

    def test_persistent_blank_retains_status_and_has_a_bound(self):
        def empty():
            self.assertTrue(quiet_blank_active.get() and raw_text_required.get())
            self.assertLess(self.now, 12)
            raise CaptureError(WindowStatus.BLANK)

        self.auto.take_screenshot.side_effect = empty
        with patch.object(enter_game, "LOGIN_SECONDS", 1), self.assertRaises(CaptureError) as ctx:
            self.task.run()
        self.assertIs(ctx.exception.status, WindowStatus.BLANK)
        self.assertIn("超时", self.task.report_detail)
        self.assertGreater(self.auto.take_screenshot.call_count, 1)
        self.auto.click_element.assert_not_called()
        self.auto.is_home.assert_not_called()
        messages = [call.args[0] for call in self.task.logger.info.call_args_list]
        self.assertEqual(messages.count("游戏画面暂时为空，等待加载，期间不会点击"), 1)
        self.assertEqual(messages.count("等待登录画面加载"), 1)

    def test_nonblank_capture_failures_and_stop_propagate_immediately(self):
        for error in (RuntimeError("已停止"), CaptureError(WindowStatus.DENIED), CaptureError(WindowStatus.FAILED),
                      CaptureError(WindowStatus.RESIZED), CaptureError(WindowStatus.MISSING),
                      CaptureError(WindowStatus.MINIMIZED)):
            with self.subTest(error=error):
                self.auto.take_screenshot.side_effect = [CaptureError(WindowStatus.BLANK), error, True]
                with self.assertRaises(type(error)) as ctx:
                    self.task.run()
                self.assertIs(ctx.exception, error)
                self.auto.click_element.assert_not_called()
                self.auto.click_element_with_pos.assert_not_called()

    def test_partial_wrong_unstable_or_ambiguous_button_never_starts(self):
        for rows in (
            [label("开始")], [label("游戏")], [label("开始游戏活动")], [label("尘白禁区")], [label("×")],
            [label("游戏", 920), label("开始", 1000)], [label("开始", 920), label("游戏", 1000, 980)],
            [label(score=.899)], [label(y=855)], [label(x=1090)], [label(x=0)], [label(), label()],
            [label(), label("购买", 1090)], [label(), ["缺框", 1]],
            [label("点击开始")], [label("点击开始游戏活动")], [label("请点击开始游戏")],
            [label("点击开始游戏", score=.899)], [label("点击开始游戏"), label("开始游戏")],
            [label("点击开始游戏"), label("充值", 1180, 850)],
        ):
            with self.subTest(rows=rows):
                self.auto.read_text_from_crop.return_value = rows
                self.assertIsNone(enter_game._start_button(self.auto))
        self.auto.read_text_from_crop.side_effect = [[label()], [label(x=1000)], [], [label()]]
        self.auto.is_home.side_effect = [False] * 4 + [True]
        self.assertTrue(self.task.run())
        self.auto.click_element_with_pos.assert_not_called()

    def test_same_position_with_new_wording_requires_another_frame(self):
        new = label("点击开始游戏", 965, 952)
        self.auto.is_home.side_effect = [False] * 4 + [True]
        self.auto.read_text_from_crop.side_effect = [[label()], [new], [new], [new]]
        self.auto.click_element_with_pos.side_effect = lambda *a, **kw: self.auto.take_screenshot.call_count == 3
        self.assertTrue(self.task.run())
        self.auto.click_element_with_pos.assert_called_once_with((965, 952), action="verified_click",
                                                                deadline=10 + enter_game.LOGIN_SECONDS)

    def test_changed_input_discards_pair_waits_and_checks_two_new_frames(self):
        self.auto.is_home.side_effect = [False] * 5 + [True]
        self.auto.input_handler.last_input.return_value = 43

        def capture():
            if self.auto.take_screenshot.call_count >= 2:
                self.auto._input_at_capture = 43
            if self.auto.take_screenshot.call_count >= 3:
                self.auto.read_text_from_crop.return_value = [label("点击开始游戏", 1000, 980)]
            return True

        self.auto.take_screenshot.side_effect = capture
        self.auto.click_element_with_pos.side_effect = lambda *a, **kw: self.auto.take_screenshot.call_count == 4
        self.assertTrue(self.task.run())
        self.assertGreaterEqual(self.now, 10 + 4 * .3 + .6 - 1e-6)
        self.auto.click_element_with_pos.assert_called_once_with((1000, 980), action="verified_click",
                                                                deadline=10 + enter_game.LOGIN_SECONDS)

    def test_movement_just_before_press_rechecks_after_overlay_and_never_reuses_point(self):
        self.auto.is_home.side_effect = [False] * 6 + [True]
        self.auto.find_element.side_effect = lambda *a, **kw: (
            kw["crop"] == enter_game.LOGIN_DIALOG and self.auto.take_screenshot.call_count == 3
        )
        self.auto.read_text_from_crop.side_effect = [[label()]] * 3 + [[label("点击开始游戏", 995)]] * 3
        submitted = []

        def click(point, **kwargs):
            if self.auto.take_screenshot.call_count == 2:
                raise StaleInput()
            submitted.append((self.auto.take_screenshot.call_count, point))
            return True

        self.auto.click_element_with_pos.side_effect = click
        self.assertTrue(self.task.run())
        self.assertEqual(submitted, [(5, (995, 950))])
        self.auto.input_handler.last_input.assert_called()

    def test_idle_wait_stops_on_focus_loss_stop_or_busy_deadline(self):
        self.auto.click_element_with_pos.side_effect = StaleInput()
        self.auto.input_handler.navigation_context.side_effect = [(123, (100, 100))] * 4 + [None]
        with self.assertRaises(InputChanged):
            self.task.run()
        self.assertEqual(self.auto.take_screenshot.call_count, 2)
        self.auto.input_handler.navigation_context.side_effect = None
        self.auto.check_running.side_effect = RuntimeError("已停止")
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.task.run()
        self.assertEqual(self.auto.take_screenshot.call_count, 4)
        self.auto.check_running.side_effect = None
        self.auto.input_handler.last_input.side_effect = range(99)
        start = self.now
        with patch.object(enter_game, "LOGIN_SECONDS", 1), self.assertRaises(InputBusy):
            self.task.run()
        self.assertLess(self.now - start, 1.11)
        self.assertEqual(self.auto.take_screenshot.call_count, 6)

    def test_cursor_move_and_focus_loss_between_frames_without_timestamp_change(self):
        before, after = (123, (100, 100)), (123, (300, 100))
        self.auto.input_handler.navigation_context.side_effect = [before, before, None]
        with self.assertRaises(InputChanged):
            self.task.run()
        self.auto.click_element_with_pos.assert_not_called()
        self.auto.input_handler.navigation_context.side_effect = [before, before] + [after] * 20
        self.auto.is_home.side_effect = [False] * 4 + [True]
        self.assertTrue(self.task.run())
        self.auto.input_handler.last_input.assert_called()
        self.auto.click_element_with_pos.assert_called_once()

    def test_non_retryable_input_change_is_never_replayed(self):
        self.auto.click_element_with_pos.side_effect = InputChanged()
        with self.assertRaises(InputChanged):
            self.task.run()
        self.auto.click_element_with_pos.assert_called_once()
        self.auto.input_handler.last_input.assert_not_called()

    def test_missing_input_stamp_is_not_reported_as_keyboard_activity(self):
        self.auto._input_at_capture = None
        with self.assertRaises(ConfirmationInterrupted) as ctx:
            self.task.run()
        self.assertNotIsInstance(ctx.exception, InputChanged)
        self.auto.click_element_with_pos.assert_not_called()

    def test_timeout_during_second_ocr_never_clicks(self):
        def read(**kwargs):
            self.now += .5
            return [label()]

        self.auto.read_text_from_crop.side_effect = read
        with patch.object(enter_game, "LOGIN_SECONDS", 1):
            self.assertFalse(self.task.run())
        self.assertEqual(self.auto.read_text_from_crop.call_count, 2)
        self.auto.click_element_with_pos.assert_not_called()

    def test_notice_without_close_marker_does_not_authorize_underlying_page(self):
        self.auto.find_element.side_effect = lambda *a, **kw: kw["crop"] == enter_game.NOTICE_TITLE
        self.auto.is_home.return_value = True
        with patch.object(enter_game, "LOGIN_SECONDS", 1):
            self.assertFalse(self.task.run())
        self.auto.is_home.assert_not_called()
        self.auto.read_text_from_crop.assert_not_called()
        self.auto.click_element_with_pos.assert_not_called()

    def test_notice_before_login_occludes_start_and_is_closed_once(self):
        def notice(*args, **kwargs):
            return kwargs["crop"] == enter_game.NOTICE_TITLE and self.auto.take_screenshot.call_count <= 2

        self.auto.find_element.side_effect = notice
        self.auto.click_element.side_effect = lambda target, kind, **kw: kind == "image"
        self.auto.is_home.side_effect = [False, False, True]
        self.assertTrue(self.task.run())
        icons = [c for c in self.auto.click_element.call_args_list if c.args[1] == "image"]
        self.assertEqual(len(icons), 1)
        self.assertEqual(icons[0].kwargs["action"], "verified_click")
        self.assertEqual(self.auto.read_text_from_crop.call_count, 2)
        self.auto.click_element_with_pos.assert_called_once()

    def test_stuck_item_title_is_not_clicked_repeatedly(self):
        self.auto.find_element.side_effect = lambda target, *a, **kw: target == "获得道具"
        self.auto.click_element.return_value = True
        with patch.object(enter_game, "LOGIN_SECONDS", 2):
            self.assertFalse(self.task.run())
        self.assertGreater(self.auto.take_screenshot.call_count, 2)
        self.auto.click_element.assert_called_once()
        self.assertEqual(self.auto.click_element.call_args.args[0], "获得道具")
        self.auto.is_home.assert_not_called()

    def test_one_missed_overlay_title_does_not_repeat_dismissal(self):
        for area in (enter_game.NOTICE_TITLE, enter_game.ITEM_TITLE):
            with self.subTest(area=area):
                self.auto.reset_mock()
                self.auto.click_element.return_value = True
                self.auto.read_text_from_crop.return_value = []
                self.auto.find_element.side_effect = (
                    lambda *args, area=area, **kw: kw["crop"] == area and self.auto.take_screenshot.call_count != 2
                )
                with patch.object(enter_game, "LOGIN_SECONDS", 1.5):
                    self.assertFalse(self.task.run())
                self.assertGreater(self.auto.take_screenshot.call_count, 3)
                self.auto.click_element.assert_called_once()
                self.auto.click_element_with_pos.assert_not_called()

    def test_stuck_close_icon_after_start_is_not_clicked_repeatedly(self):
        def read(**kwargs):
            return [label()] if self.auto.take_screenshot.call_count <= 2 else []

        self.auto.read_text_from_crop.side_effect = read
        self.auto.click_element.return_value = True
        with patch.object(enter_game, "LOGIN_SECONDS", 2):
            self.assertFalse(self.task.run())
        self.assertGreater(self.auto.take_screenshot.call_count, 4)
        self.auto.click_element_with_pos.assert_called_once()
        self.auto.click_element.assert_called_once()
        self.assertEqual(self.auto.click_element.call_args.args[1], "image")
        self.assertIn("已点击开始游戏", self.task.report_detail)

    def test_close_icon_uses_client_pixels_and_rejects_duplicates(self):
        template = ImageUtils.read_image(enter_game.CLOSE_IMAGE)
        for width, height in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
            with self.subTest(width=width):
                self.auto.reset_mock()
                scene = np.full((height, width, 3), 44, dtype=np.uint8)
                self.auto.first_screenshot = scene
                icon = cv2.resize(template, None, fx=width / 1920, fy=height / 1080)
                h, w = icon.shape[:2]
                x, y = round(.86 * width) | 1, round(.15 * height) | 1
                scene[y:y + h, x:x + w] = icon
                self.assertTrue(self.task._close_icon(35, notice=True))
                self.auto.click_element_with_pos.assert_called_once_with(
                    (x + w // 2, y + h // 2), action="verified_click", deadline=35,
                )
                self.auto.reset_mock()
                scene[y:y + h, x - 2 * w:x - w] = icon
                self.assertFalse(self.task._close_icon(35, notice=True))
                self.auto.click_element_with_pos.assert_not_called()
                self.auto.click_element.assert_not_called()

    @unittest.skipUnless(FONT.exists(), "本地 OCR 需微软雅黑")
    def test_local_ocr_with_blank_transitions_and_button_outside_old_crop(self):
        p = self.stack.enter_context
        auto = automation.Automation.__new__(automation.Automation)
        auto.hwnd = auto.screenshot_hwnd = 0
        auto.is_starter = auto.paused = False
        auto.running = True
        auto.logger = Mock()
        auto.screenshot = Mock(failure=WindowStatus.BLANK)
        auto.input_handler = Mock()
        auto.input_handler.navigation_context.return_value = (0, (100, 100))
        for method in ("move_click", "mouse_click", "mouse_down", "move_to", "press_key"):
            setattr(auto, method, Mock())
        engine = OCR(auto.logger, {"direct": {"开始游戏": "错误按钮", "结束游戏": "开始游戏"}, "conditional": {}})
        p(patch.object(automation, "ocr", engine))
        p(patch.object(automation.Input, "last_input", return_value=73))
        p(patch.object(automation, "config")).showScreenshot.value = False
        ocr_config = p(patch.object(sys.modules[OCR.__module__], "config"))
        ocr_config.cpu_support_avx2.value = True
        ocr_config.ocr_use_gpu.value = False
        rect = p(patch("app.common.image_utils.win32gui.GetClientRect"))
        p(patch("app.common.image_utils.is_fullscreen", return_value=True))
        p(patch.object(automation.matcher, "scales", {}))
        p(patch.object(automation.matcher, "max_scale", 1.0))
        p(patch.object(automation.matcher, "scale_steps", 51))
        close = ImageUtils.read_image("app/resource/images/start_game/newbird_cancel.png", cv2.IMREAD_COLOR)

        def scene(scale, *labels):
            # 给人工画面加一条清晰的侧栏。仅有几笔白字的纯色底图会被真实判空逻辑拒绝。
            picture = frame(scale, *labels)
            canvas = picture[0].copy()
            canvas[:, :32 * scale] = 120
            return canvas, *picture[1:]

        def captures(*pictures):
            for picture in pictures:
                rect.return_value = picture[3]
                yield None if _blank_frame(picture[0]) else picture

        pressed = []
        auto.move_click.side_effect = lambda *a, **kw: pressed.append(auto.screenshot.screenshot.call_count)
        for scale in (1, 2):
            with self.subTest(scale=scale):
                blank = frame(scale)
                wrong = scene(scale, ("结束游戏", 960, 950), ("尘白禁区", 960, 855), ("X", 1580, 175))
                other_size = scene(3 - scale, ("开始游戏", 1010, 993))
                start = scene(scale, ("开始游戏", 1010, 993))
                # 公告盖住登录按钮。关闭动画仍可见时不重复关，也不提前按下开始游戏。
                notice = scene(scale, ("游戏公告", 960, 170), ("开始游戏", 1010, 993))
                icon = cv2.resize(close, None, fx=scale, fy=scale)
                # 4K 下使用奇数物理坐标，缩小截图时图标的边缘会与背景混合。
                offset = 1 if scale == 2 else 0
                x0, y0 = 1640 * scale + offset, 135 * scale + offset
                notice[0][y0:y0 + icon.shape[0], x0:x0 + icon.shape[1]] = icon
                home = scene(scale, ("基地", 1630, 705), ("任务", 1490, 350))
                auto.screenshot.screenshot.reset_mock()
                auto.screenshot.screenshot.side_effect = captures(
                    blank, wrong, wrong, notice, notice, other_size, start, start, blank, home,
                )
                auto.move_click.reset_mock()
                pressed.clear()
                task = enter_game.EnterGameModule(auto, auto.logger)
                deadline = self.now + enter_game.LOGIN_SECONDS
                self.assertTrue(task.run())
                self.assertEqual(pressed, [4, 8])
                dismiss, login = auto.move_click.call_args_list
                x, y = dismiss.args
                self.assertTrue(x0 <= x <= x0 + icon.shape[1] and y0 <= y <= y0 + icon.shape[0])
                x, y = login.args
                self.assertAlmostEqual(x / scale, 1010, delta=8)
                self.assertAlmostEqual(y / scale, 993, delta=8)
                for step in (dismiss, login):
                    self.assertEqual(step.kwargs, {"deadline": deadline, "confirmed_input": 73})

                # 当前 PC 登录页的六字提示。公告和断线弹窗不能授权点击底层按钮。
                prompt = ("点击开始游戏", 965, 952)
                dialog = scene(scale, prompt, ("连接失败", 955, 430), ("确定", 960, 765))
                current = scene(scale, prompt)
                auto.screenshot.screenshot.reset_mock()
                auto.screenshot.screenshot.side_effect = captures(
                    dialog, dialog, current, dialog, current, current, current, home,
                )
                auto.move_click.reset_mock()
                pressed.clear()
                self.assertTrue(task.run(), task.report_detail)
                self.assertEqual(pressed, [6])
                x, y = auto.move_click.call_args.args
                self.assertAlmostEqual(x / scale, 965, delta=8)
                self.assertAlmostEqual(y / scale, 952, delta=8)
                self.assertEqual(auto.move_click.call_args.kwargs["confirmed_input"], 73)
