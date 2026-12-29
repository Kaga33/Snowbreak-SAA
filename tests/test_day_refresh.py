"""游戏跨日数据提示，只测试识别结果和模拟输入。"""
import time
import unittest
from unittest.mock import Mock, patch

from app.common.confirmation import ConfirmationInterrupted, raw_text_required
from app.modules.automation.day_refresh import CONFIRM, MESSAGE, DayRefresh


def line(word, score=.99):
    return [word, score, [[2, 3], [84, 44]]]


class DayRefreshTests(unittest.TestCase):
    def setUp(self):
        self.auto = Mock(_input_at_capture=0)
        self.message = [line("检测到时间节点变化，需要更新数据")]
        self.action = [line("确定")]

        def read(crop, **_):
            self.assertTrue(raw_text_required.get())
            return {MESSAGE: self.message, CONFIRM: self.action}[crop]

        self.auto.read_text_from_crop.side_effect = read
        self.refresh = DayRefresh()
        self.deadline = time.monotonic() + 5

    def step(self):
        return self.refresh.update(self.auto, self.deadline)

    def test_requires_stable_complete_notice_and_exact_button_then_waits_for_home(self):
        self.assertTrue(self.step())
        self.auto.click_element.assert_not_called()
        self.message = [line("检测到时间节点变化,"), line("需要更新数据")]
        self.assertTrue(self.step())
        self.assertTrue(self.refresh.sent)
        self.assertFalse(raw_text_required.get())
        with patch.object(self.refresh.receipt, "update") as receipt:
            self.assertTrue(self.step())
            receipt.assert_called_once_with(self.auto, self.deadline)
        self.auto.click_element.assert_called_once_with(
            "确定", "text", crop=CONFIRM, include=False, need_ocr=False, action="verified_click", deadline=self.deadline)

    def test_no_generic_confirm_or_uncertain_payment(self):
        for text in ("确定", "购买体力", "检测到时间节点变化", "活动需要更新数据",
                     "检测到时间节点变化，需要更新数据，是否支付", "需要更新数据并兑换"):
            with self.subTest(text=text):
                self.refresh = DayRefresh()
                self.message = [line(text)]
                self.step()
                self.step()
                self.auto.click_element.assert_not_called()

    def test_empty_frame_and_uncertain_button_break_continuity(self):
        self.step()
        for labels in ([], [line("确认")], [line("确定", .85)], [line("确定"), line("购买")]):
            self.action = labels
            self.assertTrue(self.step())
            self.action = [line("确定")]
            self.assertTrue(self.step())
        self.auto.click_element.assert_not_called()
        self.message = []
        self.assertTrue(self.step())
        self.assertFalse(self.refresh.ready)
        self.assertEqual(self.refresh.first_input, 0)
        self.auto._input_at_capture = 90
        with self.assertRaises(ConfirmationInterrupted):
            self.step()
        self.auto.click_element.assert_not_called()

    def test_new_input_before_second_check_never_clicks(self):
        self.step()
        self.auto._input_at_capture = 1
        with self.assertRaises(ConfirmationInterrupted):
            self.step()
        self.auto.click_element.assert_not_called()
        self.assertFalse(raw_text_required.get())
