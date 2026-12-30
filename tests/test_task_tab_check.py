"""任务标签检查只使用模拟的帧、识别器和点击记录，不接入窗口或输入设备。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import ConfirmationInterrupted, raw_text_required
from app.common.window_status import CaptureError, WindowStatus
from app.modules.get_reward import tab_check
from app.modules.get_reward.get_reward import DAILY_TAB, PERIODIC_TAB
from app.modules.get_reward.tab_check import TabResult
from app.modules.get_reward.task_page import TaskPage

DAY = (TaskPage.DAILY,) * 2
WEEK = (TaskPage.PERIODIC,) * 2
TABS = {"日常": (DAILY_TAB, TaskPage.PERIODIC), "定期": (PERIODIC_TAB, TaskPage.DAILY)}


class TaskTabCheckTests(unittest.TestCase):
    def check(self, frames, expected, labels=(), *, seconds=20, responses=(), running=True,
              changed_at=None, during=None, missing=False):
        """每次采帧推进一秒；序列耗尽表示画面一直未变。"""
        auto, logger, reader = Mock(running=running), Mock(), Mock(sidebar=False)
        now = 0
        captures, observations = {}, {}
        clicks = []
        replies = iter(responses)

        def stamp():
            altered = (changed_at is not None and now >= changed_at) or (during is not None and now >= during)
            return 100 + len(clicks) + int(altered)

        auto.input_handler.last_input.side_effect = stamp

        def capture():
            nonlocal now
            now += 1
            item = frames[min(now, len(frames)) - 1]
            if isinstance(item, Exception):
                raise item
            if item is None:
                return None
            page, sidebar = item if isinstance(item, tuple) else (item, True)
            # 自身的点击可能改变时间戳，另可模拟两次取帧之间的用户操作。
            auto._input_at_capture = None if missing else 100 + len(clicks) + int(
                changed_at is not None and now >= changed_at)
            captures[now] = (page, sidebar, raw_text_required.get())
            return object()

        def read():
            observations[now] = captures[now]
            page, reader.sidebar, _ = observations[now]
            return page

        def click(*args, **kwargs):
            clicks.append((now, raw_text_required.get()))
            reply = next(replies, True)
            if isinstance(reply, Exception):
                raise reply
            return reply

        auto.take_screenshot.side_effect = capture
        auto.click_element.side_effect = click
        reader._page.side_effect = read
        clock = SimpleNamespace(monotonic=lambda: now, sleep=lambda _: None)
        with patch.object(tab_check, "GetRewardModule", return_value=reader) as factory, \
                patch.object(tab_check, "time", clock):
            if isinstance(expected, CaptureError):
                with self.assertRaises(CaptureError) as raised:
                    tab_check.check_tabs(auto, logger, seconds=seconds)
                self.assertIs(raised.exception, expected)
            else:
                self.assertIs(tab_check.check_tabs(auto, logger, seconds=seconds), expected)

        factory.assert_called_once_with(auto, logger)
        # 只允许识别页面、取帧和按标签文字点击。禁止领奖、返回主页、ESC 或坐标输入。
        self.assertFalse(raw_text_required.get())
        self.assertTrue(all(c[0] == "_page" for c in reader.mock_calls), reader.mock_calls)
        allowed = ("take_screenshot", "click_element", "input_handler.last_input")
        self.assertTrue(all(c[0] in allowed for c in auto.mock_calls), auto.mock_calls)
        self.assertEqual(auto.click_element.call_count, len(labels))
        for call, label, (frame, raw) in zip(auto.click_element.call_args_list, labels, clicks, strict=True):
            area, source = TABS[label]
            self.assertEqual(call.args, (label, "text"))
            self.assertEqual(call.kwargs["crop"], area)
            self.assertIs(call.kwargs["include"], False)
            self.assertEqual(call.kwargs["action"], "verified_click")
            self.assertEqual(call.kwargs["deadline"], seconds)
            self.assertLess(frame, seconds)
            self.assertTrue(raw)
            for index in (frame - 1, frame):
                self.assertEqual(observations.get(index), (source, True, True))
        return now

    def test_checks_both_directions_and_confirms_the_original_tab_twice(self):
        self.assertEqual(self.check(DAY + WEEK + DAY, TabResult.DAY_OK, ("定期", "日常")), 6)
        self.assertEqual(self.check(WEEK + DAY + WEEK, TabResult.WEEK_OK, ("日常", "定期")), 6)

    def test_initially_unconfirmed_or_legacy_page_never_authorizes_input(self):
        for missing in (TaskPage.UNKNOWN, (TaskPage.DAILY, False), (TaskPage.PERIODIC, False)):
            with self.subTest(missing=missing):
                self.check((missing,) + DAY, TabResult.NO_MENU)
                self.check((TaskPage.DAILY, missing) + DAY, TabResult.NO_MENU)

    def test_other_page_ends_each_stage_without_recovery_input(self):
        for wrong in (TaskPage.OTHER, TaskPage.CONFLICT, TaskPage.BLOCKED):
            with self.subTest(wrong=wrong):
                self.check((wrong,) + DAY, TabResult.NO_MENU)
                self.check(DAY + (wrong,) + WEEK, TabResult.NO_SWITCH, ("定期",))
                self.check(DAY + WEEK + (wrong,) + DAY, TabResult.NO_RETURN, ("定期", "日常"))

    def test_transitions_restart_confirmation_and_never_repeat_an_input(self):
        transient = (TaskPage.PERIODIC, TaskPage.UNKNOWN, TaskPage.PERIODIC, (TaskPage.PERIODIC, False))
        frames = DAY + DAY + transient + WEEK + WEEK + (TaskPage.DAILY, TaskPage.UNKNOWN) + DAY
        self.assertEqual(self.check(frames, TabResult.DAY_OK, ("定期", "日常")), len(frames))

    def test_unchanged_tab_or_unsent_click_is_not_retried(self):
        self.check(DAY, TabResult.NO_SWITCH, ("定期",))
        self.check(DAY + WEEK, TabResult.NO_RETURN, ("定期", "日常"))
        self.check(WEEK + DAY, TabResult.FIRST_MISSING, ("日常",), responses=(False,))
        self.check(WEEK + DAY + WEEK, TabResult.RETURN_MISSING, ("日常", "定期"), responses=(True, False))

    def test_deadline_frame_cannot_authorize_switch_or_success(self):
        frames = DAY + WEEK + DAY
        self.check(frames, TabResult.NO_MENU, seconds=2)
        self.check(frames, TabResult.NO_SWITCH, ("定期",), seconds=4)
        self.check(frames, TabResult.NO_RETURN, ("定期", "日常"), seconds=6)

    def test_intervening_input_and_stop_prevent_further_operations(self):
        frames = DAY + WEEK + DAY
        self.check(frames, TabResult.BEFORE_SWITCH, ("定期",), responses=(ConfirmationInterrupted(),))
        self.check(frames, TabResult.AFTER_SWITCH, ("定期", "日常"), responses=(True, ConfirmationInterrupted()))
        self.check(DAY + (RuntimeError(),), TabResult.INTERRUPTED, ("定期",), running=False)

    def test_user_activity_between_confirmation_frames_stops_each_stage(self):
        frames = DAY + WEEK + DAY
        for index in range(2, 7):
            sent = (index - 1) // 2
            state = (TabResult.BEFORE_SWITCH, TabResult.AFTER_SWITCH, TabResult.AFTER_RETURN)[sent]
            with self.subTest(index=index):
                self.assertEqual(self.check(frames, state, ("定期", "日常")[:sent], changed_at=index), index)
        self.check(DAY + (TaskPage.UNKNOWN,) + WEEK + DAY, TabResult.AFTER_SWITCH, ("定期",), changed_at=4)

    def test_user_activity_during_ocr_including_the_final_frame(self):
        for index in range(1, 7):
            sent = (index - 1) // 2
            state = (TabResult.BEFORE_SWITCH, TabResult.AFTER_SWITCH, TabResult.AFTER_RETURN)[sent]
            with self.subTest(frame=index):
                self.assertEqual(self.check(DAY + WEEK + DAY, state, ("定期", "日常")[:sent], during=index), index)
        self.check(DAY, TabResult.STALE, missing=True)

    def test_initial_idle_gate_waits_for_release_but_is_bounded_and_cancellable(self):
        now = 0
        auto = Mock()

        def tick(amount):
            nonlocal now
            now += amount

        clock = SimpleNamespace(monotonic=lambda: now, sleep=tick)
        with patch("app.common.confirmation.time", clock):
            auto.input_handler.last_input.side_effect = lambda: min(round(now * 10), 3)
            self.assertIsNone(tab_check.wait_for_quiet(auto))
            self.assertGreaterEqual(now, 1.3)
            auto.input_handler.last_input.side_effect = lambda: now
            self.assertIs(tab_check.wait_for_quiet(auto), TabResult.BUSY)
            self.assertLess(now, 6.6)
            auto.input_handler.last_input.side_effect = lambda: None
            self.assertIs(tab_check.wait_for_quiet(auto), TabResult.STALE)
            auto.check_running.side_effect = RuntimeError("用户停止")
            with self.assertRaisesRegex(RuntimeError, "用户停止"):
                tab_check.wait_for_quiet(auto)
        auto.take_screenshot.assert_not_called()
        auto.click_element.assert_not_called()

    def test_capture_errors_propagate_without_any_recovery(self):
        error = CaptureError(WindowStatus.DENIED)
        self.check((error,), error)
        self.check(DAY + (error,), error, ("定期",))
        self.check(DAY + WEEK + (error,), error, ("定期", "日常"))
        self.check((None,), TabResult.ERROR)
        self.check(DAY + (RuntimeError(),), TabResult.ERROR, ("定期",))
