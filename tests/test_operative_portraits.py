"""在内存中检查未安装立绘时的示意头像和通用绘制行为。"""

import unittest
from itertools import combinations
from unittest.mock import patch

from PyQt5.QtCore import QRect, QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QPainter, qGray

from app.common.operatives import BY_CODE, OPERATIVES, Operative
from app.ui.operative_portraits import _FACES, _LOOKS, _render, paint_portrait


def canvas(dpr=1):
    size = round(64 * dpr)
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.transparent)
    return image


class OperativePortraits(unittest.TestCase):
    def setUp(self):
        fallback = patch("app.ui.operative_portraits.portrait_image", return_value=None)
        fallback.start()
        self.addCleanup(fallback.stop)
        _render.cache_clear()
        self.addCleanup(_render.cache_clear)

    def test_every_armor_has_a_distinct_face_at_card_size(self):
        self.assertEqual(set(_FACES), {item.name for item in OPERATIVES})
        self.assertEqual(set(_LOOKS), set(BY_CODE))
        faces = {}
        for item in OPERATIVES:
            image = _render(item, 40)
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(image.pixelColor(20, 20).alpha(), 255)
            # 排除背景、衣领和底色的影响，比较刘海到脸颊的灰度图。
            faces[item.code] = tuple(qGray(image.pixel(x, y)) for y in range(8, 32) for x in range(8, 32))
        for a, b in combinations(faces, 2):
            self.assertNotEqual(faces[a], faces[b], (a, b))
            if BY_CODE[a].name == BY_CODE[b].name:
                different = sum(abs(x - y) >= 30 for x, y in zip(faces[a], faces[b]))
                self.assertGreater(different, len(faces[a]) * .03, (a, b))

    def test_dpi_cache_and_repeated_paint(self):
        item = BY_CODE["蓝闪"]
        for dpr in (1, 1.25, 1.5, 2, 2.5):
            with self.subTest(dpr=dpr):
                image = canvas(dpr)
                p = QPainter(image)
                try:
                    paint_portrait(p, QRect(8, 8, 48, 48), item)
                    paint_portrait(p, QRectF(8, 8, 48, 48), item)
                finally:
                    p.end()
                self.assertEqual(image.pixelColor(round(32 * dpr), round(32 * dpr)).alpha(), 255)
                self.assertEqual(image.pixelColor(round(8 * dpr), round(8 * dpr)).alpha(), 0)
                self.assertEqual(image.pixelColor(round(57 * dpr), round(32 * dpr)).alpha(), 0)
        self.assertEqual(_render.cache_info().misses, 5)
        self.assertEqual(_render.cache_info().hits, 5)

    def test_narrow_and_normal_cards_keep_separate_sizes(self):
        image = canvas(2.5)
        p = QPainter(image)
        try:
            for side in (36, 42, 36):
                paint_portrait(p, QRectF(9, 31 - side / 2, side, side), BY_CODE["冥河代理人"])
        finally:
            p.end()
        self.assertEqual(_render.cache_info().misses, 2)
        self.assertEqual(_render.cache_info().hits, 1)
        for pixels in (90, 105):
            _render(BY_CODE["冥河代理人"], pixels)
        self.assertEqual(_render.cache_info().hits, 3)

    def test_caller_transform_clip_opacity_and_style(self):
        image = canvas()
        p = QPainter(image)
        try:
            p.scale(2, 2)
            p.translate(.25, .25)
            p.setClipRect(QRectF(0, 0, 16, 32))
            p.setOpacity(.5)
            p.setPen(QColor("#1ea453"))
            p.setBrush(QColor("#bc8321"))

            def state():
                return (p.transform(), p.clipRegion(), p.opacity(), p.pen(), p.brush(), p.renderHints())

            before = state()
            paint_portrait(p, QRectF(0, 4, 32, 24), BY_CODE["辉夜"])
            self.assertEqual(state(), before)
        finally:
            p.end()
        self.assertEqual(image.pixelColor(4, 32).alpha(), 0)
        self.assertIn(image.pixelColor(24, 32).alpha(), range(126, 130))
        self.assertEqual(image.pixelColor(34, 32).alpha(), 0)
        _render(BY_CODE["辉夜"], 48)
        self.assertEqual(_render.cache_info().hits, 1)

    def test_unknown_code_and_empty_rect(self):
        item = Operative("未知", "待核对", 0)
        image = canvas()
        p = QPainter(image)
        try:
            paint_portrait(p, QRectF(), item)
            self.assertEqual(_render.cache_info().currsize, 0)
            paint_portrait(p, QRectF(0, 0, 64, 64), item)
        finally:
            p.end()
        self.assertEqual(image.pixelColor(32, 32).alpha(), 255)
