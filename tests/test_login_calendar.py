"""活动日历只使用内存画面和模拟输入，不连接游戏。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.common.confirmation import DeliveryUncertain, InputChanged, raw_text_required
from app.common.screen_labels import crop as region
from app.common.window_status import CaptureError, WindowStatus
from app.modules.automation import automation, timer
from app.modules.enter_game import calendar_popup, enter_game

if __package__:
    from . import test_login as login
    from . import test_reward_ocr as fixtures
else:
    import test_login as login
    import test_reward_ocr as fixtures


def label(text, x, y, score=.99):
    left, top, *_ = calendar_popup.HEADER
    return [text, score, [[x - left - 16, y - top - 10], [x - left + 16, y - top + 10]]]


DATES = [label("今日12/27周日", 1120, 240), label("12月", 750, 292), label("1月", 1390, 292),
         label("13日-19日", 459, 362), label("20日-26日", 694, 362), label("27日-2日", 929, 362),
         label("3日-9日", 1164, 362), label("10日-16日", 1399, 362)]


def panel(scale=1):
    data = np.full((1080 * scale, 1920 * scale, 3), 45, np.uint8)
    data[260 * scale:325 * scale, 340 * scale:1520 * scale] = (238, 158, 152)
    data[333 * scale:398 * scale, 340 * scale:1520 * scale] = (245, 240, 240)
    return data


class LoginCalendarTests(unittest.TestCase):
    tearDown = login.LoginTests.tearDown

    def setUp(self):
        login.LoginTests.setUp(self)
        self.panel = panel()
        self.progress = []
        self.task.on_login_progress = self.progress.append
        self.auto.take_screenshot.side_effect = self.capture
        self.auto.read_text_from_crop.side_effect = self.read
        overlays = {"dialog": enter_game.LOGIN_DIALOG, "notice": enter_game.NOTICE_TITLE, "item": enter_game.ITEM_TITLE}
        self.auto.find_element.side_effect = lambda *args, **kw: kw["crop"] == overlays.get(self.page)
        self.auto.is_home.side_effect = lambda: self.page == "home"
        self.pressed = []
        self.auto.verified_escape.side_effect = self.escape

    def capture(self):
        self.page = next(self.pages, self.page)
        if isinstance(self.page, Exception):
            raise self.page
        self.auto.first_screenshot = None if self.page in ("start", "unknown", "home") else self.panel
        return True

    def read(self, *, crop, **kwargs):
        self.assertTrue(raw_text_required.get())
        if crop == region(calendar_popup.HEADER):
            if self.page == "same_colors":
                return [label("今日福利", 450, 240)]
            if self.page == "partial":
                return DATES[:4]
            if self.page == "new":
                return [label("今日12/28周一", 1140, 240), *DATES[1:]]
            return DATES
        self.assertEqual(crop, region(enter_game.START_AREA))
        return [login.label()] if self.page == "start" else []

    def escape(self, deadline):
        self.assertTrue(raw_text_required.get())
        self.assertLess(self.now, deadline)
        self.pressed.append(self.auto.take_screenshot.call_count)
        return True

    def play(self, *pages):
        self.page = None
        self.pages = iter(pages)
        return self.task.run()

    def test_after_start_escapes_once_and_requires_a_fresh_home(self):
        self.assertTrue(self.play("start", "start", "calendar", "calendar", "calendar", "unknown", "home"))
        self.auto.click_element_with_pos.assert_called_once()
        self.auto.click_element.assert_not_called()
        self.assertEqual(self.pressed, [4])
        self.assertEqual(self.auto.take_screenshot.call_count, 7)
        self.assertTrue(any("日历" in hint for hint in self.progress))
        self.assertEqual(self.task.report_detail, "已确认游戏主页")

    def test_already_visible_calendar_cannot_borrow_a_frame_across_interruptions(self):
        blank = CaptureError(WindowStatus.BLANK)
        self.assertTrue(self.play("calendar", blank, "calendar", "partial", "calendar", "dialog",
                                  "calendar", "new", "new", "home"))
        self.assertEqual(self.pressed, [9])
        self.auto.click_element_with_pos.assert_not_called()
        self.auto.click_element.assert_not_called()

    def test_stuck_or_disappeared_without_home_does_not_repeat_or_restart(self):
        self.assertFalse(self.play("calendar", "calendar", "calendar", "unknown", "calendar", "start"))
        self.assertEqual(self.pressed, [2])
        self.assertLess(self.now - 10, enter_game.CALENDAR_WAIT_SECONDS + 1)
        self.assertIn("日历", self.task.report_detail)
        self.assertIn("超时", self.task.report_detail)
        self.auto.click_element_with_pos.assert_not_called()
        self.auto.click_element.assert_not_called()

    def test_partial_header_overlapping_prompts_and_single_frame_never_authorize_input(self):
        self.assertTrue(self.play("partial", "partial", "dialog", "dialog", "notice", "notice",
                                  "item", "item", "calendar", "home"))
        self.assertFalse(self.pressed)
        self.auto.click_element_with_pos.assert_not_called()
        self.auto.click_element.assert_not_called()

    def test_same_colors_without_dates_do_not_block_home(self):
        self.auto.is_home.side_effect = None
        self.auto.is_home.return_value = True
        self.assertTrue(self.play("partial", "same_colors"))
        self.assertEqual(self.auto.take_screenshot.call_count, 2)
        self.assertFalse(self.pressed)

    def test_invalid_or_unrelated_raw_labels_are_rejected(self):
        self.auto.first_screenshot = self.panel
        self.auto.read_text_from_crop.side_effect = None
        for rows in ([], DATES[:5], DATES[1:], DATES + [DATES[0]], DATES + [DATES[3]],
                     [label("今日福利", 441, 240), *DATES[1:]], [label("今日2/1周一", 441, 240), *DATES[1:]],
                     [label("今日12/27周日", 441, 240, .899), *DATES[1:]],
                     [*DATES[:-1], label("10日-16日", 1399, 292)],
                     [*DATES[:-1], label("10日-18日", 1399, 362)], DATES + [label("购买", 1000, 240)],
                     DATES + [["无效框", .99, None]]):
            with self.subTest(rows=rows):
                self.auto.read_text_from_crop.return_value = rows
                self.assertIsNone(calendar_popup.read_calendar(self.auto)[1])
        for frame in (self.panel[:, :1200], self.panel[:, :, 0], self.panel.astype(float), self.panel * 0):
            self.assertFalse(calendar_popup.calendar_panel(frame))

    def test_input_or_focus_change_between_frames_stops_without_escape(self):
        for stamp, context in ((43, (123, (100, 100))), (None, (123, (100, 100))),
                               (42, (123, (101, 100))), (42, None)):
            with self.subTest(stamp=stamp, context=context):
                self.auto._input_at_capture = 42
                self.auto.input_handler.navigation_context.return_value = (123, (100, 100))

                def capture(stamp=stamp, context=context):
                    if self.page:
                        self.auto._input_at_capture = stamp
                        self.auto.input_handler.navigation_context.return_value = context
                    return self.capture()

                self.auto.take_screenshot.side_effect = capture
                with self.assertRaises(InputChanged):
                    self.play("calendar", "calendar")
                self.assertFalse(self.pressed)

    def test_uncertain_key_delivery_is_not_replayed(self):
        self.auto.verified_escape.side_effect = DeliveryUncertain()
        with self.assertRaises(DeliveryUncertain):
            self.play("calendar", "calendar", "calendar")
        self.auto.verified_escape.assert_called_once()
        self.auto.click_element.assert_not_called()
        self.auto.click_element_with_pos.assert_not_called()

    def test_stop_capture_error_and_deadline_during_second_ocr(self):
        for error in (RuntimeError("已停止"), CaptureError(WindowStatus.DENIED)):
            with self.assertRaises(type(error)) as result:
                self.play("calendar", error)
            self.assertIs(result.exception, error)
        self.auto.take_screenshot.reset_mock()

        def slow(**kw):
            self.now += .5
            return self.read(**kw)

        self.auto.read_text_from_crop.side_effect = slow
        with patch.object(enter_game, "LOGIN_SECONDS", 1):
            self.assertFalse(self.play("calendar", "calendar"))
        self.assertEqual(self.auto.take_screenshot.call_count, 2)
        self.assertFalse(self.pressed)


@unittest.skipUnless(fixtures.FONT.exists(), "离线中文 OCR 检查需要 Windows 微软雅黑")
class CalendarOcrTests(unittest.TestCase):
    setUp = fixtures.RewardOcrTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.engine = fixtures.OCR(Mock(), {"direct": {"今日": "错误", "日": "错误"}, "conditional": {}})
        cls.addClassCleanup(delattr, cls, "engine")

    @staticmethod
    def calendar(scale):
        canvas = Image.fromarray(panel(scale))
        draw = ImageDraw.Draw(canvas)
        font = ImageFont.truetype(str(fixtures.FONT), size=23 * scale)
        for text, _, ((x, y), _) in DATES:
            center = ((calendar_popup.HEADER[0] + x + 16) * scale, (calendar_popup.HEADER[1] + y + 10) * scale)
            draw.text(center, text, font=font, anchor="mm", fill="white" if text.startswith("今日") else "black")
        return np.asarray(canvas), 1 / scale, 1 / scale, (0, 0, 1920 * scale, 1080 * scale)

    def test_real_raw_ocr_at_two_sizes_and_only_one_verified_escape(self):
        auto = self.auto
        auto.input_handler = Mock()
        auto.input_handler.navigation_context.return_value = (0, (50, 50))
        auto.input_handler.last_input.return_value = 0
        small, large = self.calendar(1), self.calendar(2)
        home = fixtures.frame(2, ("基地", 1630, 705), ("任务", 1490, 350))
        screens = iter([small, large, large, large, home])
        keys = []

        def capture(*args, **kwargs):
            picture = next(screens)
            self.client_rect.return_value = picture[3]
            return picture

        def press(key):
            self.assertIsNone(auto._input_at_capture)
            keys.append((key, auto.screenshot.screenshot.call_count))

        auto.screenshot = Mock()
        auto.screenshot.screenshot.side_effect = capture
        auto.press_key.side_effect = press
        clock = SimpleNamespace(monotonic=lambda: 1, sleep=lambda _: None)
        with patch.object(timer, "time", clock), patch.object(automation, "time", clock), \
                patch.object(enter_game, "time", clock):
            self.assertTrue(enter_game.EnterGameModule(auto, auto.logger).run())
        self.assertEqual(keys, [("esc", 3)])
        auto.click_element_with_pos.assert_not_called()
        self.assertEqual(auto.screenshot.screenshot.call_count, 5)
