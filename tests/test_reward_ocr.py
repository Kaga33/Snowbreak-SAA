"""用隔离的文字画面驱动真实的本地 OCR 和领取流程。不截屏、不接收外部输入。"""
import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.common.config import config
from app.modules.automation import automation
from app.modules.get_reward.get_reward import GetRewardModule
from app.modules.ocr import ocr
from app.modules.ocr.ocr import OCR

FONT = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "msyh.ttc"


def frame(scale, *texts):
    canvas = Image.new("RGB", (1920 * scale, 1080 * scale), (44, 44, 44))
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(str(FONT), size=24 * scale)
    for text, x, y in texts:
        draw.text((x * scale, y * scale), text, fill="white", font=font, anchor="mm")
    return np.asarray(canvas), 1 / scale, 1 / scale, (0, 0, 1920 * scale, 1080 * scale)


@unittest.skipUnless(FONT.exists(), "此项离线中文 OCR 检查需要 Windows 微软雅黑")
class RewardOcrTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = OCR(Mock(), ocr.replacements)
        cls.addClassCleanup(delattr, cls, "engine")

    def setUp(self):
        # 真实 Automation 识别路径，始终模拟窗口、截图来源和点击终点。
        auto = self.auto = automation.Automation.__new__(automation.Automation)
        auto.hwnd = auto.screenshot_hwnd = 0
        auto.is_starter = auto.paused = False
        auto.running = True
        auto.logger = Mock()
        auto.screenshot = None
        auto.click_element_with_pos = Mock(return_value=True)
        auto.press_key = Mock(side_effect=AssertionError("不应有其他操作"))

        stack = ExitStack()
        self.addCleanup(stack.close)
        enter = stack.enter_context
        enter(patch.object(config, "save"))
        enter(patch.object(automation, "ocr", self.engine))
        settings = enter(patch.object(automation, "config"))
        ocr_config = enter(patch.object(sys.modules[OCR.__module__], "config"))
        self.client_rect = enter(patch("app.common.image_utils.win32gui.GetClientRect"))
        enter(patch("app.common.image_utils.is_fullscreen", return_value=True))
        enter(patch.object(automation.Input, "last_input", return_value=0))
        ocr_config.cpu_support_avx2.value = True
        ocr_config.ocr_use_gpu.value = False
        settings.showScreenshot.value = False

    def play(self, *screens):
        # 仅采集新画面时推进时间。同一帧可以多次 OCR，未切页时重复最后一帧直到超时。
        frames = iter(screens)
        now = 1

        def capture(*args, **kwargs):
            nonlocal now
            now += 2
            self.assertLess(now, 90, "领奖流程未按时退出")
            return next(frames, screens[-1])

        height, width = screens[0][0].shape[:2]
        self.client_rect.return_value = (0, 0, width, height)
        self.auto.click_element_with_pos.reset_mock()
        self.module = GetRewardModule(self.auto, self.auto.logger)
        clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: None)
        with patch.object(self.auto, "screenshot", SimpleNamespace(screenshot=capture)), \
                patch("app.modules.automation.timer.time", clock), \
                patch("app.modules.get_reward.get_reward.time", clock), \
                patch.object(automation, "time", clock):
            return self.module.run()

    def assert_clicks(self, scale, expected):
        clicks = self.auto.click_element_with_pos.call_args_list
        self.assertEqual(len(clicks), len(expected))
        for call, (x, y) in zip(clicks, expected):
            (x0, y0), (x1, y1) = call.args[0]
            self.assertLess(abs((x0 + x1) / (2 * scale) - x), 12)
            self.assertLess(abs((y0 + y1) / (2 * scale) - y), 12)
        self.auto.press_key.assert_not_called()

    def check_both_pages(self, scale, title, weekly, x):
        start = frame(scale, ("基地", 1630, 705), ("任务", 1490, 350))
        receipt = frame(scale, ("获得道具", 946, 60))
        daily = (title, x, 263)
        periodic = (weekly, x, 263)
        claim = ("一键领取", 125, 995)
        day_done = frame(scale, daily, ("定期", 65, 251))
        week_done = frame(scale, periodic)
        self.assertTrue(self.play(
            start, start, frame(scale, daily, claim), receipt, day_done, day_done,
            frame(scale, periodic, claim), receipt, week_done, week_done, start,
        ))
        self.assert_clicks(scale, [(1490, 350), (125, 995), (946, 60), (65, 251), (125, 995), (946, 60)])
        self.assertIn("已检查日常和定期", self.module.report_detail)

    def test_real_local_ocr_and_click_targets(self):
        for scale, title in ((1, "日常"), (2, "每日")):
            with self.subTest(scale=scale):
                self.check_both_pages(scale, title, "定期", 1035)

    def test_full_task_titles_near_old_crop_edge(self):
        # 旧标题框右界 x=1083，四字标题右移后末字被裁掉。
        for scale in (1, 2):
            with self.subTest(scale=scale):
                self.check_both_pages(scale, "日常任务", "定期任务", 1051)

    def test_clipped_activity_suffix_must_not_authorize_claim(self):
        # 标题和禁词共用旧右界时，两处都只读到「日常」。
        for scale in (1, 2):
            with self.subTest(scale=scale):
                start = frame(scale, ("基地", 1630, 705), ("任务", 1490, 350))
                activity = frame(scale, ("日常活动", 1083, 263), ("一键领取", 125, 995))
                self.assertFalse(self.play(start, start, activity))
                self.assert_clicks(scale, [(1490, 350)])
                self.assertIn("活动", self.module.report_detail)
