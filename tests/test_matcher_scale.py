"""在模拟的 4K 主屏上切换游戏客户区。只使用内存画面和随包主页图标。"""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from app.common.image_utils import ImageUtils
from app.common.screen_labels import crop

ROOT = Path(__file__).resolve().parents[1]
HOME = str(ROOT / "app/resource/images/reward/home.png")
REGION = (1625, 4, 1720, 93)


class MatcherScaleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cache = SimpleNamespace(value=False)
        config = SimpleNamespace(saveScaleCache=cls.cache, showScreenshot=SimpleNamespace(value=False))
        stubs = {
            "pyautogui": SimpleNamespace(size=lambda: (3840, 2160)),
            "app.common.config": SimpleNamespace(config=config),
            "app.common.logger": SimpleNamespace(logger=Mock()),
            "app.modules.ocr": SimpleNamespace(ocr=None),
        }
        with patch.dict(sys.modules, stubs):
            cls.matcher = runpy.run_path(str(ROOT / "app/common/matcher.py"))["matcher"]
            sys.modules["app.common.matcher"] = SimpleNamespace(matcher=cls.matcher)
            cls.automation = runpy.run_path(str(ROOT / "app/modules/automation/automation.py"))["Automation"]
        cls.icon = ImageUtils.read_image(HOME)

    def setUp(self):
        self.cache.value = True
        self.matcher.scales.clear()
        self.auto = self.automation.__new__(self.automation)
        self.auto.hwnd = 0
        self.auto.running, self.auto.paused = True, False
        self.auto.logger = Mock()

    def locate(self, width, height, *, visible=True):
        frame = np.full((height, width, 3), 90, np.uint8)
        sx, sy = width / 1920, height / 1080
        icon = cv2.resize(self.icon, None, fx=sx, fy=sy, interpolation=cv2.INTER_AREA)
        h, w = icon.shape[:2]
        x, y = round(1672 * sx - w / 2), round(46 * sy - h / 2)
        if visible:
            frame[y:y + h, x:x + w] = icon
        self.auto.current_screenshot = self.auto.first_screenshot = frame
        with patch("app.common.image_utils.win32gui.GetClientRect", return_value=(0, 0, width, height)), \
                patch("app.common.image_utils.is_fullscreen", return_value=True):
            result = self.auto.find_element(HOME, "image", threshold=.8, crop=crop(REGION))
        self.auto.logger.error.assert_not_called()
        if not visible:
            self.assertIsNone(result)
            return
        self.assertIsNotNone(result)
        (left, top), (right, bottom) = result
        self.assertAlmostEqual((left + right) / 2 / sx, 1672, delta=4)
        self.assertAlmostEqual((top + bottom) / 2 / sy, 46, delta=4)

    def test_game_size_not_desktop_or_crop_determines_scale(self):
        sizes = [(3840, 2160), (1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440)]
        for enabled in (False, True):
            self.cache.value = enabled
            self.matcher.scales.clear()
            self.matcher.scales[HOME] = .5  # 旧版只有路径的缓存不能用于其他窗口。
            for size in sizes:
                with self.subTest(cache=enabled, size=size):
                    self.locate(*size)
            self.assertEqual(len(self.matcher.scales), 1 + (len(sizes) if enabled else 0))

    def test_wrong_scale_recovered_then_reused_and_blank_still_rejected(self):
        self.locate(1280, 720)
        key, = self.matcher.scales
        self.matcher.scales[key] = .5
        self.locate(1280, 720)
        self.assertGreater(self.matcher.scales[key], 1)
        with patch.object(self.matcher, "step", wraps=self.matcher.step) as step:
            self.locate(1280, 720)
            self.assertEqual(step.call_count, 1)
        self.locate(1280, 720, visible=False)

    def test_weak_cache_hit_cannot_hide_better_match(self):
        self.locate(1280, 720)
        key, = self.matcher.scales
        self.matcher.scales[key] = 1
        original = self.matcher.step

        def match(scale, *args):
            if scale == 1:
                return [.74], [[0, 0, 21, 20]]
            return original(scale, *args)

        with patch.object(self.matcher, "step", side_effect=match):
            self.locate(1280, 720)
        self.assertGreater(self.matcher.scales[key], 1)
