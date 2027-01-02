"""只用人工画面和本地 CPU OCR 回放 PC 配给箱，不读取游戏窗口。"""
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.common.confirmation import raw_ocr
from app.modules.collect_supplies import daily_pack
from app.modules.ocr.ocr import OCR

if __package__:
    from .test_reward_ocr import FONT, frame
else:
    from test_reward_ocr import FONT, frame


def _dialog():
    scene = frame(2, (daily_pack.PACK, 1282, 378), ("立即获得", 1239, 446), ("今日限购：1/1", 681, 764))[0].copy()
    # 超采样画出浅色细线的宽体 0。模拟缩放时边缘与按钮底色混合。
    button = Image.new("RGB", (1400, 480), (98, 95, 230))
    draw = ImageDraw.Draw(button)
    draw.rounded_rectangle((504, 224, 579, 291), radius=20, outline="white", width=8)
    draw.text((968, 248), "购买", fill="white", font=ImageFont.truetype(str(FONT), size=96), anchor="mm")
    bgr = cv2.cvtColor(np.asarray(button), cv2.COLOR_RGB2BGR)
    scene[1420:1660, 2200:2900] = cv2.resize(bgr, (700, 240), interpolation=cv2.INTER_AREA)
    return scene


@unittest.skipUnless(FONT.exists(), "此项离线中文 OCR 检查需要 Windows 微软雅黑")
class PackPriceOcrTests(unittest.TestCase):
    def test_raw_price_button_and_original_payment_across_client_sizes(self):
        scene = _dialog()
        engine = OCR(Mock())
        auto = SimpleNamespace()

        def price_ocr(*, image, is_log):
            self.assertFalse(is_log)
            auto.ocr_result = engine.run(image) or []

        def read(*, crop, is_log):
            x, y, right, bottom = (int(k * v) for k, v in zip((width, height, width, height), crop))
            price_ocr(image=auto.first_screenshot[y:bottom, x:right], is_log=is_log)
            return auto.ocr_result

        auto.perform_ocr = price_ocr
        auto.read_text_from_crop = read
        with raw_ocr(), patch.object(sys.modules[OCR.__module__], "config") as config:
            config.cpu_support_avx2.value = True
            config.ocr_use_gpu.value = False
            for height in (2160, 1440, 1080, 900, 720):
                width = height * 16 // 9
                with self.subTest(height=height):
                    auto.first_screenshot = cv2.resize(scene, (width, height), interpolation=cv2.INTER_AREA)
                    auto.scale_x, auto.scale_y = 1920 / width, 1080 / height
                    offer, reason = daily_pack.read_offer(auto)
                    self.assertIsNotNone(offer, reason)
                    self.assertEqual(offer.price, "0")
                    self.assertEqual([row[0] for row in auto.ocr_result].count("购买"), 1)
