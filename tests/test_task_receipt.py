"""PC 任务领奖的弹窗确认与中断，只传入内存中的文字框和虚拟时钟。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app.common.confirmation import ConfirmationInterrupted, raw_text_required
from app.modules.get_reward import get_reward, task_receipt
from app.modules.get_reward.task_page import PERIODIC_NAMES, TaskPage
from app.modules.get_reward.task_receipt import (
    CLOSE_AREA,
    CLOSE_TEXT,
    TITLE_AREA,
    ReceiptView,
    TaskReceipt,
    read_receipt,
)
from app.modules.get_reward.task_sidebar import crop

FRAME = np.zeros((1080, 1920, 3), dtype=np.uint8)
TITLE = ["获得道具", .99, [[48, 34], [296, 104]]]
PROMPT = [CLOSE_TEXT, .99, [[44, 26], [260, 50]]]


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.auto = Mock(first_screenshot=FRAME, _input_at_capture=10)
        self.rows = {crop(TITLE_AREA): [TITLE], crop(CLOSE_AREA): [PROMPT]}

        def read(crop, is_log):
            self.assertTrue(raw_text_required.get())
            self.assertFalse(is_log)
            return self.rows[crop]

        self.auto.read_text_from_crop.side_effect = read
        self.receipt = TaskReceipt()
        self.now = 1.
        clock = patch.object(task_receipt, "time", SimpleNamespace(monotonic=lambda: self.now))
        clock.start()
        self.addCleanup(clock.stop)

    def test_accepts_only_a_unique_strong_centered_pair(self):
        self.assertIs(read_receipt(self.auto), ReceiptView.READY)
        for area, row in ((TITLE_AREA, TITLE), (CLOSE_AREA, PROMPT)):
            for bad in (
                [], [row, row], [row, ["其他", 1., row[2]]], [[row[0][1:], *row[1:]]],
                [[row[0] + "中", *row[1:]]], [[row[0], .89, row[2]]], [[row[0], True, row[2]]],
                [[row[0], float("nan"), row[2]]], [row[:2]], [[*row[:2], [[1, 1], [24, 20]]]],
                [[*row[:2], [[-1, 33], [310, 49]]]], [[*row[:2], [[0, 0], [311, float("inf")]]]],
            ):
                with self.subTest(area=area, bad=bad), patch.dict(self.rows, {crop(area): bad}):
                    self.assertIsNot(read_receipt(self.auto), ReceiptView.READY)
        self.assertFalse(raw_text_required.get())
        self.auto.click_element.assert_not_called()

    def test_invalid_frames_do_not_reuse_ocr(self):
        for frame in (None, FRAME[:180, :320], FRAME[:, :800], FRAME[:, :, 0], FRAME.view(np.int8)):
            self.auto.first_screenshot = frame
            self.assertIs(read_receipt(self.auto), ReceiptView.ABSENT)
        self.auto.read_text_from_crop.assert_not_called()

    def test_stable_prompt_uses_exact_last_box_once(self):
        def click(*args, **kwargs):
            self.assertTrue(raw_text_required.get())
            self.assertEqual(self.auto.read_text_from_crop.call_args.kwargs["crop"], crop(CLOSE_AREA))
            return True

        self.auto.click_element.side_effect = click
        for self.now in (1., 1.1, 1.31, 1.7, 2., 2.99, 3., 3.5):
            self.assertTrue(self.receipt.update(self.auto, 4.))
            self.assertEqual(self.receipt.sent, self.now >= 3.)
        self.auto.click_element.assert_called_once_with(
            CLOSE_TEXT, "text", crop=crop(CLOSE_AREA), include=False, need_ocr=False,
            action="verified_click", deadline=4.)
        self.assertFalse(raw_text_required.get())

    def test_disappearing_title_cannot_be_closed_by_an_expired_pair(self):
        self.now = 1.
        self.receipt.update(self.auto, 6.)
        self.now = 2.8
        with patch.dict(self.rows, {crop(TITLE_AREA): []}):
            self.receipt.update(self.auto, 6.)
        self.now = 3.1
        self.receipt.update(self.auto, 6.)
        self.auto.click_element.assert_not_called()
        self.now = 3.5
        self.receipt.update(self.auto, 6.)
        self.auto.click_element.assert_called_once()

    def test_partial_frame_restarts_pair_without_resetting_input_guard(self):
        for stamp in (10, 11, None):
            with self.subTest(stamp=stamp):
                self.auto._input_at_capture = 10
                receipt = TaskReceipt()
                self.now = 1.
                receipt.update(self.auto, 3.)
                with patch.dict(self.rows, {crop(CLOSE_AREA): []}):
                    receipt.update(self.auto, 3.)
                self.now = 1.5
                self.auto._input_at_capture = stamp
                if stamp == 10:
                    receipt.update(self.auto, 3.)
                else:
                    with self.assertRaises(ConfirmationInterrupted):
                        receipt.update(self.auto, 3.)
        self.auto.click_element.assert_not_called()

    def test_deadline_reached_during_second_read_cancels_click(self):
        self.receipt.update(self.auto, 3.)
        with patch.object(task_receipt.time, "monotonic", side_effect=[2., 3.]):
            self.receipt.update(self.auto, 3.)
        self.assertFalse(self.receipt.sent)
        self.auto.click_element.assert_not_called()


class ReceiptFlowTests(unittest.TestCase):
    def play(self, *tail, reject=False):
        # 从主页进入日常（无奖励），再进入定期并提交一次领取。最后一帧持续到超时。
        steps = iter(("home", "day", "day", "day", "claim", "claim", *tail))
        auto = Mock(first_screenshot=FRAME, _input_at_capture=10)
        auto.find_element.return_value = None
        auto.back_to_home.return_value = True
        module = self.module = get_reward.GetRewardModule(auto, Mock())
        now, frame = 1, ""
        actions = self.actions = []

        def capture():
            nonlocal now, frame
            self.assertTrue(raw_text_required.get())
            now += 1
            frame = next(steps, frame)
            if frame == "stop":
                raise RuntimeError("用户停止")
            if frame == "input":
                auto._input_at_capture += 1
            return None if frame == "lost" else FRAME

        def page():
            if frame != "home":
                module.sidebar = True
            return {"day": TaskPage.DAILY, "claim": TaskPage.PERIODIC, "empty": TaskPage.PERIODIC,
                    "other": TaskPage.OTHER, "blocked": TaskPage.BLOCKED}.get(frame, TaskPage.UNKNOWN)

        def read(crop, **kwargs):
            self.assertTrue(raw_text_required.get())
            if frame == "claim" and crop in get_reward.CLAIM_REGIONS:
                return [["一键领取", .99, [[30, 20], [170, 60]]]]
            if frame in ("popup", "input", "title") and crop == title:
                return [TITLE]
            if frame in ("popup", "input") and crop == prompt:
                return [PROMPT]
            return []

        def click(label, kind, **kwargs):
            if kind == "image" or label == "等级提升":
                return False
            self.assertIn(label, ("任务", PERIODIC_NAMES, "一键领取", CLOSE_TEXT))
            actions.append(label)
            if label == CLOSE_TEXT:
                self.assertEqual(frame, "popup")
                return not reject
            return True

        title, prompt = crop(TITLE_AREA), crop(CLOSE_AREA)
        auto.take_screenshot.side_effect = capture
        auto.is_home.side_effect = lambda: frame == "home"
        auto.read_text_from_crop.side_effect = read
        auto.click_element.side_effect = click
        clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: None)
        with patch.object(module, "_page", side_effect=page), patch.object(get_reward, "time", clock), \
                patch.object(task_receipt, "time", clock), patch("app.modules.automation.timer.time", clock):
            try:
                result = module.run()
            finally:
                auto.press_key.assert_not_called()
                self.assertEqual(actions[:3], ["任务", PERIODIC_NAMES, "一键领取"])
                self.assertIn(actions[3:], ([], [CLOSE_TEXT]))
            self.assertEqual(auto.back_to_home.call_count, 2 if result else 1)
            return result

    def test_animation_late_prompt_and_slow_return(self):
        self.assertTrue(self.play("unknown", "title", "popup", "popup", "popup", "empty", "empty", "empty"))
        self.assertEqual(self.actions[3:], [CLOSE_TEXT])
        self.assertEqual(self.module.receipts, 1)
        self.assertEqual(self.module.report_detail, "已检查日常和定期，见到道具提示")

    def test_no_retry_if_popup_stays_or_claim_button_remains(self):
        for end in ("popup", "unknown", "claim"):
            with self.subTest(end=end):
                self.assertFalse(self.play("popup", "popup", "popup", "empty", end))
                self.assertEqual(self.actions[3:], [CLOSE_TEXT])
                self.assertEqual(self.module.receipts, 0)
                self.assertIn("已点关闭但未确认原页状态，请勿重复领取", self.module.report_detail)

    def test_title_without_prompt_and_partial_frames_never_close(self):
        self.assertFalse(self.play("title", "popup", "title"))
        self.assertEqual(len(self.actions), 3)
        self.assertIn("未确认完整关闭提示", self.module.report_detail)

    def test_wrong_page_interruption_and_capture_loss_stop_before_close(self):
        for step in ("blocked", "other", "day", "input", "lost"):
            with self.subTest(step=step):
                self.assertFalse(self.play("popup", step))
                self.assertEqual(len(self.actions), 3)
                self.assertEqual(self.module.receipts, 0)
        with self.assertRaisesRegex(RuntimeError, "用户停止"):
            self.play("popup", "stop")
        self.assertEqual(len(self.actions), 3)

    def test_failed_dismissal_stops_without_fallback(self):
        self.assertFalse(self.play("popup", "popup", "popup", "empty", reject=True))
        self.assertIn("核对中断", self.module.report_detail)
        self.assertEqual(self.actions[3:], [CLOSE_TEXT])
        self.assertEqual(self.module.receipts, 0)
