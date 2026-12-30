"""侧栏图标式订单的原始文字和位置约束，不依赖玩家文件。"""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from app.common.confirmation import raw_text_required
from app.modules.shopping import silver_order as order

ITEM = '光纤轴突'
OTHER = '芳烃塑料'


class SilverOrderTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((1080, 1920, 3), 210, dtype=np.uint8)
        self.image[122:208, 20:95] = 75
        self.tab = [('常规物资', 154, 165)]
        self.count = [('5', 1563, 853)]
        self.panel = [
            (ITEM + ' ×1', 1606, 97), ('持有：10', 1810, 145), ('9000', 1626, 382),
            ('材料描述', 1500, 480), ('5', 1563, 854), ('最大', 1834, 853),
            ('限购：5/5', 1589, 889), ('总额：', 1540, 937), ('9000', 1674, 937),
            ('详情', 1444, 1012), ('购买', 1781, 1012),
        ]
        self.cards = [(ITEM, 775, 914), ('1800', 795, 952), (OTHER, 460, 914), ('900', 480, 952)]
        self.icons = True

    def read(self, unit=None):
        auto = SimpleNamespace(first_screenshot=self.image)
        regions = {
            (51, 131): (89, 140, self.tab),
            (49, 310): (1410, 826, self.count),
            (1000, 610): (1290, 70, self.panel),
            (810, 900): (320, 195, self.cards),
        }

        def capture(image, is_log):
            self.assertTrue(raw_text_required.get())
            self.assertFalse(is_log)
            left, top, fields = regions[image.shape[:2]]
            auto.ocr_result = [[text, score[0] if score else .99,
                                [[x - left - 26, y - top - 10], [x - left + 26, y - top + 10]]]
                               for text, x, y, *score in fields]

        def adjacent(frame, first, second):
            self.assertIs(frame, self.image)
            return self.icons and (first, second) == (1600, 1648)

        auto.perform_ocr = capture
        with patch.object(order, 'silver_prices_adjacent', adjacent):
            result, reason = order.read_silver_order(auto, ITEM, {ITEM, OTHER}, unit)
        self.assertFalse(raw_text_required.get())
        self.assertEqual(bool(reason), result is None)
        return result

    def test_two_totals_and_quantity_control_are_distinct_from_package_size(self):
        self.assertEqual(self.read(1800), order.SilverOrder(5, 9000, 5, 5))
        self.assertIsNone(self.read(9000))
        self.count = [('1', 1563, 853)]
        self.panel[2] = ('1800', 1626, 382)
        self.panel[8] = ('1800', 1674, 937)
        self.assertIsNone(self.read())
        del self.panel[4]  # 单件数在整栏漏读，仍须在窄框内看清。
        self.assertEqual(self.read(), order.SilverOrder(1, 1800, 5, 5))
        self.count = []
        self.assertIsNone(self.read())

    def test_no_duplicate_missing_or_conflicting_fields(self):
        original = self.panel
        for i in (0, 2, 5, 6, 7, 8, 9, 10):
            for replacement in ([], [original[i]] * 2, [(*original[i], .89)]):
                with self.subTest(i=i, replacement=replacement):
                    self.panel = original[:i] + replacement + original[i + 1:]
                    self.assertIsNone(self.read())
        for i, value in ((0, OTHER + '×1'), (0, ITEM + '×5'), (2, '1800'), (3, '数据金'),
                         (6, '限购：4/5'), (6, '限购：6/5'), (8, '9OOO'), (8, '1800')):
            self.panel = original.copy()
            self.panel[i] = (value, *original[i][1:])
            self.assertIsNone(self.read())

    def test_price_must_be_under_exact_card_and_match_both_amounts(self):
        original = self.cards
        for cards in (original[1:], original + [original[0]], original + [original[1]],
                      original + [('使用数据金', 950, 510)], original + [('确定', 960, 765)],
                      [original[0], ('1800', 1090, 952)], [original[0], ('1800', 795, 855)],
                      [original[0], ('9000', 795, 952)], [original[0], ('1800', 795, 952, .6)]):
            with self.subTest(cards=cards):
                self.cards = cards
                self.assertIsNone(self.read())

    def test_bad_boxes_ambiguous_numbers_and_inactive_tab(self):
        original = self.count
        for count in (original * 2, [('5', 1563, 853, .6)], [('05', 1563, 853)], [('5', 1420, 853)]):
            self.count = count
            self.assertIsNone(self.read())
        self.count = original
        self.icons = False
        self.assertIsNone(self.read())
        self.icons = True
        self.image[122:208, 20:95] = 210
        self.assertIsNone(self.read())

    def test_increment_requires_a_single_cross_on_dark_button(self):
        self.image[836:871, 1730:1787] = 52
        self.image[853:856, 1748:1770] = 245
        self.assertIsNone(order.increment_center(self.image))
        self.image[844:866, 1757:1760] = 245
        self.assertEqual(order.increment_center(self.image), (1759, 855))
        self.image[840:847, 1731:1738] = 245
        self.assertIsNone(order.increment_center(self.image))
