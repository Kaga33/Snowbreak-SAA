"""纯人工任务侧栏。使用本地 CPU OCR，不读取游戏画面，不接入实际输入。"""
import unittest
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.modules.automation import input as controls
from app.modules.get_reward import get_reward, tab_check, task_receipt

if __package__:
    from . import test_reward_ocr as fixtures
else:
    import test_reward_ocr as fixtures


def sidebar(scale, selected, *, button="一键领取", missing=()):
    """按 1080p 基准绘制，中央留空，右侧始终保留另一个「领取」按钮。"""
    width, height = 1920 * scale, 1080 * scale
    canvas = Image.new("RGB", (width, height), "#e4e5ea")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(str(fixtures.FONT), size=29 * scale)
    small = ImageFont.truetype(str(fixtures.FONT), size=26 * scale)

    def rect(x0, y0, x1, y1, color):
        draw.rectangle((x0 * scale, y0 * scale, x1 * scale - 1, y1 * scale - 1), fill=color)

    def text(value, x, y, color, face=small):
        draw.text((x * scale, y * scale), value, font=face, fill=color, anchor="mm")

    if "任务" not in missing:
        title = Image.new("L", (80 * scale, 40 * scale))
        ImageDraw.Draw(title).text((0, 0), "任务", font=small, fill=255)
        title = title.crop(title.getbbox()).resize((72 * scale, 24 * scale))
        canvas.paste("#303340", (41 * scale, 24 * scale), title)
    for name, y in (("日常", 140), ("定期", 252), ("主线", 364), ("目标", 476)):
        active = name in selected
        rect(0, y - 44, 252 if active else 228, y + 45, "#c9c9d0" if active else "#747a91")
        if name not in missing:
            text(name, 83, y, "#303340" if active else "#e3e7f4", font)
    if "日常" in selected:
        text("执行度", 365, 915, "#303340")
    if button:
        rect(10, 950, 250, 1040, "#303340")
        text("一键领取", 130, 995, "white")
        if button != "一键领取":
            # 覆盖开头一到两个字，保留原来右侧文字的位置。
            rect(10, 950, 130 - (len(button) - 2) * 26, 1040, "#303340")
    rect(1650, 540, 1830, 612, "#303340")
    text("领取", 1740, 576, "white")
    return np.ascontiguousarray(np.asarray(canvas)[:, :, ::-1]), 1 / scale, 1 / scale, (0, 0, width, height)


@unittest.skipUnless(fixtures.FONT.exists(), "离线中文 OCR 检查需要 Windows 微软雅黑")
class SidebarOcrTests(unittest.TestCase):
    # 复用原有的离线窗口和点击终点，不继承旧测试用例。
    setUp = fixtures.RewardOcrTests.setUp
    assert_clicks = fixtures.RewardOcrTests.assert_clicks

    @classmethod
    def setUpClass(cls):
        cls.engine = fixtures.OCR(Mock(), fixtures.ocr.replacements)
        cls.addClassCleanup(delattr, cls, "engine")

    def play(self, scale, *pages, timeout=30):
        """按模拟点击顺序切页，每帧推进一秒；停留期间反复识别同一张图。"""
        auto = self.auto
        auto.click_element_with_pos.reset_mock()
        home = fixtures.frame(scale, ("基地", 1630, 705), ("任务", 1490, 350))
        self.client_rect.return_value = home[3]
        self.counts = [0] * (len(pages) + 1)
        self.module = get_reward.GetRewardModule(auto, auto.logger)
        now, current, screen = 1, 0, home

        def capture(*args, **kwargs):
            nonlocal now, current, screen
            now += 1
            self.assertLess(now, timeout + 10, "任务领奖未在预期时间退出")
            if go_home.call_count > 1:
                return home
            step = auto.click_element_with_pos.call_count
            self.assertLessEqual(step, len(pages), "出现未预期的点击")
            if step != current:
                current = step
                screen = pages[step - 1]()
            self.counts[step] += 1
            return screen

        clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: None)
        with patch.object(auto, "back_to_home", wraps=auto.back_to_home) as go_home, \
                patch.object(auto, "screenshot", SimpleNamespace(screenshot=capture)), \
                patch("app.modules.automation.timer.time", clock), \
                patch.object(get_reward, "time", clock), \
                patch.object(task_receipt, "time", clock), \
                patch.object(get_reward, "TIMEOUT", timeout), \
                patch.object(fixtures.automation, "time", clock):
            result = self.module.run()
            self.assertEqual(go_home.call_count, 2 if result else 1)
            return result

    def check_both_pages(self, scale, *, initially_periodic=False):
        daily = partial(sidebar, scale, ("日常",))
        periodic = partial(sidebar, scale, ("定期",))
        receipt = partial(fixtures.frame, scale, ("获得道具", 958, 85), ("点击空白区域关闭", 960, 950))
        pages = [daily, receipt, partial(daily, button=None), periodic, receipt, partial(periodic, button=None)]
        clicks = [(1490, 350), (130, 995), (960, 950), (83, 252), (130, 995), (960, 950)]
        if initially_periodic:
            pages.insert(0, periodic)
            clicks.insert(1, (83, 140))
        self.assertTrue(self.play(scale, *pages), self.module.report_detail)
        self.assert_clicks(scale, clicks)
        for step in range(1, len(pages) + 1):
            self.assertGreaterEqual(self.counts[step], 2, "侧栏、道具提示或空页尚未稳定")
        dismissals = [c for c in self.auto.click_element_with_pos.call_args_list if c.args[1] == "verified_click"]
        self.assertEqual(len(dismissals), 2)
        self.assertIn("已检查日常和定期", self.module.report_detail)
        self.assertIn("，见到道具提示", self.module.report_detail)

    def test_tab_check_tracks_own_cursor_restore_and_stops_on_last_frame_changes(self):
        # 使用真实的识别和输入保护，窗口、移动、按下及松开均由替身实现。
        auto = self.auto
        auto.click_element_with_pos = fixtures.automation.Automation.click_element_with_pos.__get__(auto)
        daily, weekly = sidebar(2, ("日常",)), sidebar(2, ("定期",))
        self.client_rect.return_value = daily[3]

        def simulate(interfere, expected):
            state = SimpleNamespace(stamp=1, frames=0, cursor=(990, 880), elapsed=0.)
            clicks = []

            def capture(*args, **kwargs):
                state.frames += 1
                if interfere and state.frames == 6:
                    state.stamp += 1
                return weekly if len(clicks) == 1 else daily

            def move(position):
                state.cursor = position
                state.stamp += 1

            def post(hwnd, message, flags, position):
                if message == 0x0202:  # WM_LBUTTONUP
                    clicks.append(((position & 65535) / 2, (position >> 16) / 2))

            def sleep(duration):
                state.elapsed += duration

            clock = SimpleNamespace(monotonic=lambda: state.elapsed, sleep=sleep)
            with self.subTest(interfere=interfere), patch.object(controls, "ctypes"), \
                    patch.object(controls, "win32api") as api, patch.object(controls, "win32gui") as gui, \
                    patch.object(controls, "time", clock), patch.object(tab_check, "time", clock), \
                    patch.object(fixtures.automation, "time", clock), \
                    patch.object(controls.Input, "last_input", side_effect=lambda: state.stamp):
                api.GetCursorPos.side_effect = lambda: state.cursor
                api.SetCursorPos.side_effect = move
                gui.IsIconic.return_value = False
                gui.IsWindow.return_value = True
                gui.ClientToScreen.side_effect = lambda hwnd, pos: pos
                gui.PostMessage.side_effect = post
                auto._init_input()
                auto.screenshot = SimpleNamespace(screenshot=capture)
                self.assertIs(tab_check.check_tabs(auto, auto.logger, seconds=5), expected)
                self.assertEqual(state.frames, 6)
                self.assertEqual(len(clicks), 2)
                self.assertEqual(state.cursor, (990, 880))
                self.assertEqual(api.SetCursorPos.call_count, 4)
                for (x, y), center in zip(clicks, (252, 140), strict=True):
                    self.assertTrue(42 <= x <= 150 and abs(y - center) < 35, clicks)

        simulate(False, tab_check.TabResult.DAY_OK)
        simulate(True, tab_check.TabResult.AFTER_RETURN)

    def test_stable_sidebar_claims_daily_then_periodic(self):
        for scale in (1, 2):
            with self.subTest(scale=scale):
                self.check_both_pages(scale)

    def test_initial_periodic_switches_to_daily_before_claiming(self):
        self.check_both_pages(1, initially_periodic=True)

    def test_unresponsive_daily_tab_does_not_claim_periodic_or_retry(self):
        periodic = partial(sidebar, 1, ("定期",))
        self.assertFalse(self.play(1, periodic, periodic, timeout=8))
        self.assert_clicks(1, [(1490, 350), (83, 140)])
        self.assertGreaterEqual(self.counts[1], 2)
        self.assertGreaterEqual(self.counts[2], 2)
        self.assertIn("未确认切换成功", self.module.report_detail)

    def test_ambiguous_or_other_sidebar_never_claims(self):
        for scale in (1, 2):
            for selected, missing in (
                (("日常", "定期"), ()), (("主线",), ()),
                (("日常",), ("任务",)), (("日常",), ("日常",)), (("定期",), ("主线", "目标")),
            ):
                with self.subTest(scale=scale, selected=selected, missing=missing):
                    page = partial(sidebar, scale, selected, missing=missing)
                    self.assertFalse(self.play(scale, page, timeout=5))
                    self.assert_clicks(scale, [(1490, 350)])
                    if "主线" in selected:
                        self.assertIn("主线", self.module.report_detail)

    def test_partial_or_single_claim_does_not_authorize_click(self):
        for scale in (1, 2):
            for button in ("键领取", "领取"):
                with self.subTest(scale=scale, button=button):
                    page = partial(sidebar, scale, ("日常",), button=button)
                    self.assertFalse(self.play(scale, page, timeout=6))
                    self.assert_clicks(scale, [(1490, 350)])
                    self.assertIn("未读全一键领取", self.module.report_detail)
