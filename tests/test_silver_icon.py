"""只用人工几何图案测试通用银核验，不含客户端图像或账号数据。"""

import unittest

import cv2
import numpy as np

from app.modules.shopping.silver_icon import silver_icons, silver_prices_adjacent

MARKS = ((1700, 47, 41, 33), (1581, 381, 27, 22), (1623, 937, 34, 28))


def _tile(frame, mark):
    cx, cy, w, h = mark
    return frame[2 * cy - h - 4:2 * cy + h + 4, 2 * cx - w - 4:2 * cx + w + 4]


def _order(texture=True):
    frame = np.full((2160, 3840, 3), 243, np.uint8)
    for mark in MARKS:
        _, _, w, h = mark
        y, x = np.mgrid[-h:h, -w:w]
        mask = np.zeros((2 * h, 2 * w), np.uint8)
        pts = [(w // 2, 1), (3 * w // 2, 0), (2 * w - 1, h - 2),
               (3 * w // 2 + 2, 2 * h - 1), (w // 2 + 2, 2 * h - 1), (0, h + 2)]
        cv2.fillConvexPoly(mask, np.asarray(pts), 1)
        tile = _tile(frame, mark)
        tile[:] = 73
        # 四块亮度不同的波纹模拟明暗变化，通过第二组条纹独立改变色差。
        u, v = x >= 0, y >= 0
        light = 166 + 32 * u + 33 * v - 10 * (u & v)
        green = light + (10 + 6 * (u ^ v)) * np.sin(6 * np.pi * (x / w + y / h)) * 1.4
        grain = 3.3 * np.sin(4 * np.pi * (x / w - y / h)) if texture else 0
        face = np.stack((green - 7 + 3 * u + grain, green, green - 24 + 2 * u + 2 * v + grain), axis=2)
        tile[4:-4, 4:-4][mask > 0] = face[mask > 0]
    return frame


class SilverIconTests(unittest.TestCase):
    def test_three_marks_and_nearby_amounts_at_different_scales(self):
        source = _order()
        for width in (1920, 2560, 3840):
            with self.subTest(width=width):
                frame = cv2.resize(source, (width, width * 9 // 16), interpolation=cv2.INTER_AREA)
                self.assertIs(silver_icons(frame), True)
                self.assertIs(silver_prices_adjacent(frame, 1598.5, 1647), True)

    def test_shifted_total_must_stay_paired_with_price(self):
        frame = _order()
        frame[1818:1928] = np.roll(frame[1818:1928], -26, axis=1)
        self.assertTrue(silver_prices_adjacent(frame, 1601, 1635))
        self.assertFalse(silver_prices_adjacent(frame, 1601, 1648))
        self.assertFalse(silver_prices_adjacent(frame, 1635, 1601))
        self.assertFalse(silver_prices_adjacent(frame, 1592, 1635))
        self.assertFalse(silver_prices_adjacent(frame, 1598, 1625))
        frame[1818:1928] = np.roll(frame[1818:1928], -26, axis=1)
        self.assertFalse(silver_icons(frame))

    def test_each_mark_required_and_partial_occlusion_blocks(self):
        frame = _order()
        for mark in MARKS:
            with self.subTest(mark=mark):
                tile = _tile(frame, mark)
                original = tile.copy()
                h, w = tile.shape[:2]
                tile[h // 2 - 2:h // 2 + 2, w // 2 - 2:w // 2 + 2] = 247
                self.assertFalse(silver_icons(frame))
                tile[:] = 243
                self.assertFalse(silver_prices_adjacent(frame, 1600, 1648))
                tile[:] = original
        _tile(frame, MARKS[0])[:] = 243
        _tile(frame, MARKS[1])[:] = 243
        self.assertFalse(silver_icons(frame))

    def test_same_or_different_second_currency_blocks_each_row(self):
        frame = _order()
        for mark in MARKS:
            with self.subTest(mark=mark):
                duplicate = _tile(frame, (mark[0] - 75, *mark[1:]))
                duplicate[:] = _tile(frame, mark)
                self.assertFalse(silver_icons(frame))
                duplicate[:] = duplicate[:, :, ::-1].copy()
                self.assertFalse(silver_icons(frame))
                duplicate[:] = 243

    def test_shape_tint_dark_rim_and_texture_must_all_match(self):
        self.assertFalse(silver_icons(_order(texture=False)))
        frame = _order()
        for change in ("tint", "flat", "shape", "rim", "flipped"):
            with self.subTest(change=change):
                for mark in MARKS:
                    tile = _tile(frame, mark)
                    if change == "tint":
                        tile[:] = tile[:, :, ::-1].copy()
                    elif change == "flat":
                        tile[tile[:, :, 1] != 73] = (185, 191, 170)
                    elif change == "shape":
                        tile[4:-4, 4:-4] = (185, 191, 170)
                    elif change == "rim":
                        tile[tile[:, :, 1] == 73] = 243
                    else:
                        tile[:] = tile[::-1, ::-1].copy()
                self.assertFalse(silver_icons(frame))
                frame = _order()

    def test_invalid_frames_and_coordinates_rejected(self):
        frame = _order()
        for value in (None, [], frame[:, :, 0], frame[:, :-1], np.zeros_like(frame),
                      np.zeros((1080, 1920, 4), np.uint8), np.zeros((1080, 1920, 3), np.float32)):
            self.assertFalse(silver_icons(value))
        for x in (None, "1600", True, 0, -1, float("inf"), float("nan"), 1921):
            self.assertFalse(silver_prices_adjacent(frame, x, 1648))
            self.assertFalse(silver_prices_adjacent(frame, 1600, x))
