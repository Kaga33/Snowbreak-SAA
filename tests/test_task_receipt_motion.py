"""领取已提交后，离线模拟关闭提示时的前台、鼠标、时间和原始文字框。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app.common import confirmation
from app.common.confirmation import (
    ConfirmationInterrupted,
    StaleInput,
    raw_text_required,
)
from app.common.screen_labels import crop
from app.modules.get_reward import task_receipt
from app.modules.get_reward.task_receipt import (
    CLOSE_AREA,
    CLOSE_TEXT,
    TITLE_AREA,
    TaskReceipt,
)


class ReceiptMotionTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.
        clock = SimpleNamespace(monotonic=lambda: self.now, sleep=self.advance)
        for module in (task_receipt, confirmation):
            timer = patch.object(module, 'time', clock)
            timer.start()
            self.addCleanup(timer.stop)
        self.receipt = TaskReceipt()
        self.auto = Mock(first_screenshot=np.zeros((1080, 1920, 3), np.uint8), _input_at_capture=10)
        self.handler = self.auto.input_handler
        self.handler.navigation_context.return_value = (42, (20, 30))
        self.handler.last_input.side_effect = lambda: self.auto._input_at_capture
        self.rows = {
            crop(TITLE_AREA): [['获得道具', .99, [[48, 34], [296, 104]]]],
            crop(CLOSE_AREA): [[CLOSE_TEXT, .99, [[44, 26], [260, 50]]]],
        }
        self.auto.read_text_from_crop.side_effect = lambda crop, is_log: self.rows[crop]
        self.auto.click_element.return_value = True
        self.step()

    def advance(self, seconds):
        self.now += seconds

    def step(self, deadline=20.):
        self.assertTrue(self.receipt.update(self.auto, deadline))

    def move(self):
        self.auto._input_at_capture += 1
        self.handler.navigation_context.return_value = (42, (self.auto._input_at_capture, 30))

    def test_motion_waits_for_idle_then_requires_new_pair_and_original_animation_delay(self):
        self.move()
        self.step()
        self.assertGreaterEqual(self.now, 1.6)
        self.step()
        self.now = 2.99
        self.step()
        self.auto.click_element.assert_not_called()
        self.now = 3.
        self.step()
        self.assertTrue(self.receipt.sent)
        self.move()
        self.advance(3.)
        self.step()
        self.auto.click_element.assert_called_once_with(
            CLOSE_TEXT, 'text', crop=crop(CLOSE_AREA), include=False, need_ocr=False,
            action='verified_click', deadline=20.)

    def test_motion_before_press_discards_old_close_box_and_partial_frame_breaks_pair(self):
        sent = []

        def close(label, *args, **kwargs):
            self.assertTrue(raw_text_required.get())
            if self.auto.click_element.call_count == 1:
                self.move()
                raise StaleInput()
            sent.append(label)
            return True

        self.auto.click_element.side_effect = close
        self.advance(2.)
        self.step()
        self.assertFalse(self.receipt.sent)
        self.step()
        self.assertFalse(sent)
        with patch.dict(self.rows, {crop(CLOSE_AREA): []}):
            self.advance(.3)
            self.step()
        self.advance(.3)
        self.step()
        self.assertFalse(sent)
        self.auto.read_text_from_crop.reset_mock()
        self.advance(.3)
        self.step()
        self.assertEqual([call.kwargs['crop'] for call in self.auto.read_text_from_crop.call_args_list],
                         [crop(TITLE_AREA), crop(CLOSE_AREA)])
        self.advance(1.)
        self.step()
        self.assertEqual(sent, [CLOSE_TEXT])
        self.assertFalse(raw_text_required.get())

    def test_timestamp_alone_or_foreground_loss_cannot_restart_confirmation(self):
        self.advance(2.)
        self.auto._input_at_capture += 1
        for context in ((42, (20, 30)), None, (99, (21, 30))):
            with self.subTest(context=context), self.assertRaises(ConfirmationInterrupted):
                self.handler.navigation_context.return_value = context
                self.step()
        self.handler.last_input.assert_not_called()
        self.auto.click_element.assert_not_called()

    def test_loss_of_focus_while_waiting_stops(self):
        self.move()
        self.auto.check_running.side_effect = lambda: setattr(self.handler.navigation_context, 'return_value', None)
        with self.assertRaises(ConfirmationInterrupted):
            self.step()
        self.auto.click_element.assert_not_called()

    def test_stop_while_waiting_propagates(self):
        self.move()
        self.auto.check_running.side_effect = RuntimeError("用户停止")
        with self.assertRaisesRegex(RuntimeError, "用户停止"):
            self.step()
        self.auto.click_element.assert_not_called()

    def test_discard_does_not_extend_deadline_or_allow_unbounded_motion(self):
        for _ in range(3):
            self.move()
            self.step()
        self.move()
        with self.assertRaises(StaleInput):
            self.step()
        self.auto.click_element.assert_not_called()

    def test_deadline_expires_during_idle_wait(self):
        self.advance(2.)
        self.move()
        self.step(deadline=3.3)
        self.assertGreater(self.now, 3.3)
        self.auto.read_text_from_crop.reset_mock()
        self.step(deadline=3.3)
        self.auto.read_text_from_crop.assert_not_called()
        self.auto.click_element.assert_not_called()
