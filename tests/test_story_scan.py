"""个人故事的稳定识别、翻页保护与末页退出。只使用模拟帧。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from app.common.confirmation import ConfirmationInterrupted
from app.modules.person.story_scan import NAMES, StoryScan, visible_cards


def row(text, x, *, y=773, score=.99, scale=1):
    y -= NAMES[1]
    return [text, score, [[(x - 32) * scale, (y - 12) * scale], [(x + 32) * scale, (y + 12) * scale]]]


FIRST = ((124, "魔术师"), (504, "小天师"), (862, "蓝闪"))
NEXT = ((182, "溯影"), (558, "豹豹"), (952, "夜天光"))


class StoryScanTests(unittest.TestCase):
    def test_whole_codes_and_horizontal_order_across_scales(self):
        for scale in (1, 2):
            with self.subTest(scale=scale):
                auto = Mock(scale_x=1/scale, scale_y=1/scale)
                rows = [row(code, x, scale=scale) for x, code in reversed(FIRST)]
                auto.read_text_from_crop.return_value = rows + [row("苔丝", 1150, scale=scale)]
                self.assertEqual(visible_cards(auto), FIRST)

    def test_partial_low_score_or_malformed_rows_do_not_authorize_scroll(self):
        auto = Mock(scale_x=1, scale_y=1)
        for other in (None, row("天师", 504), row("卜卜", 504), row("魔术师", 520),
                      row("蓝闪", 504, score=.89), row("蓝闪", 514, y=742)):
            with self.subTest(other=other):
                auto.read_text_from_crop.return_value = [row("魔术师", 124), other]
                self.assertFalse(visible_cards(auto))

    def test_no_scroll_until_still_and_end_is_bounded(self):
        scan = StoryScan()
        moved = ((210, "魔术师"), (589, "小天师"), (943, "蓝闪"))
        settled = ((127, "魔术师"), (498, "小天师"), (865, "蓝闪"))
        sequence = [moved, FIRST, (), FIRST, settled, NEXT, NEXT, NEXT, NEXT, NEXT, NEXT]
        actions = []
        for cards in sequence:
            actions.append(scan.observe(cards))
            if actions[-1] == "scroll":
                scan.scrolled(cards)
        self.assertEqual(actions, [
            "wait", "wait", "wait", "wait", "scroll", "wait", "scroll", "wait", "scroll", "wait", "end",
        ])

    def test_unknown_page_is_bounded_and_does_not_reset_input_check(self):
        scan = StoryScan()
        auto = SimpleNamespace(_input_at_capture=42)
        scan.check_input(auto)
        self.assertEqual([scan.observe(()) for _ in range(6)], ["wait"] * 5 + ["unknown"])
        for stamp in (None, 77):
            auto._input_at_capture = stamp
            with self.assertRaises(ConfirmationInterrupted):
                scan.check_input(auto)

    def test_first_capture_after_own_scroll_starts_a_new_pair(self):
        scan = StoryScan()
        auto = SimpleNamespace(_input_at_capture=30)
        scan.check_input(auto)
        self.assertEqual(scan.observe(FIRST), "wait")
        self.assertEqual(scan.observe(FIRST), "scroll")
        scan.scrolled(FIRST)
        auto._input_at_capture = 40
        scan.check_input(auto)
        self.assertEqual(scan.observe(NEXT), "wait")
        auto._input_at_capture = 41
        with self.assertRaises(ConfirmationInterrupted):
            scan.check_input(auto)
