"""Offline supply checks with simulated frames and no live config, clipboard or input."""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app.common.confirmation import (
    ConfirmationInterrupted,
    DeliveryUncertain,
    InputBusy,
    InputChanged,
    StaleInput,
    raw_ocr,
    raw_text_required,
)
from app.common.window_status import CaptureError, WindowStatus, quiet_blank_active
from app.modules.collect_supplies import daily_pack
from app.modules.get_reward import task_receipt

SOURCE = Path(__file__).resolve().parents[1] / "app/modules/collect_supplies/collect_supplies.py"


class Frames:
    """Advance once per screenshot. Reuse the last frame to model a stuck interface."""

    scale_x = scale_y = 1
    first_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
    _input_at_capture = 42

    def __init__(self, *frames):
        self.frames = frames
        self.count = 0
        self.actions = []
        self.pasted = []
        self.debug_targets = []
        self.verified = []
        self.input_handler = SimpleNamespace(last_input=Mock(return_value=42),
                                             navigation_context=Mock(return_value=None))
        self.check_running = Mock()

    def take_screenshot(self):
        self.frame = self.frames[min(self.count, len(self.frames) - 1)]
        self.count += 1
        return True if self.frame is not None else None

    def is_home(self):
        return "主页" in self.frame

    def back_to_home(self):
        self.actions.append("回主页")
        return True

    def find_element(self, target, kind, include=True, is_log=False, crop=(0, 0, 1, 1), **kwargs):
        if is_log:
            self.debug_targets.append(target)
        targets = [target] if isinstance(target, str) else target
        if kind == "image" and target.endswith("collect_supplies/supply_station.png"):
            return (47, 448) if "旧补给图标" in self.frame else None
        if kind == "image" and target.endswith("collect_supplies/mail.png"):
            return (141, 486) if "信封图标" in self.frame else None
        for label in self.frame:
            if isinstance(label, tuple):
                label, x, y = label
                if not (crop[0] <= x / 1920 <= crop[2] and crop[1] <= y / 1080 <= crop[3]):
                    continue
            if any((t in label if include else t == label) for t in targets):
                return label
        return None

    def read_text_from_crop(self, *, crop, **kwargs):
        lines = []
        for entry in self.frame:
            if isinstance(entry, tuple):
                text, x, y = entry
                if not (crop[0] <= x / 1920 <= crop[2] and crop[1] <= y / 1080 <= crop[3]):
                    continue
            else:
                text = entry
                if text in ("主页", "旧补给图标", "补给", "每日物资配给箱", "好友", "信封图标"):
                    continue
            box = None
            if isinstance(entry, tuple):
                cx, cy = x - crop[0] * 1920, y - crop[1] * 1080
                box = [[cx - 20, cy - 11], [cx + 20, cy + 11]]
            lines.append([text, 1, box])
        return lines

    def click_element(self, *args, **kwargs):
        return self.click_element_with_pos(self.find_element(*args, **kwargs), **kwargs)

    def click_element_with_pos(self, pos, **kwargs):
        if not pos:
            return False
        if kwargs.get("action") == "verified_click" and raw_text_required.get():
            self.verified.append(pos)
        self.actions.append(pos)
        return True

    def type_string(self, value):
        self.pasted.append(value)

    def press_key(self, key):
        self.actions.append(key)

    def open_base_map(self, deadline):
        self.press_key("esc")
        return True


class FrameTimer:
    def __init__(self, seconds):
        self.remaining = seconds

    def start(self):
        return self

    def reached(self):
        self.remaining -= 1
        return self.remaining < 0


class StationFrames(Frames):
    """弹窗后仍有可以匹配的主页图标，用于检验返回顺序。"""

    icon = ((1649, 26), (1695, 67))

    def __init__(self, *frames):
        super().__init__(*frames)
        self.logger = Mock()

    def find_element(self, target, kind, **kwargs):
        if kind == "image" and target.endswith("/home.png"):
            return self.icon
        return super().find_element(target, kind, **kwargs)

    def verified_escape(self, deadline):
        assert raw_text_required.get()
        self.actions.append("esc")
        return True

    def back_to_home(self, *, route=None):
        if route is None:
            return super().back_to_home()
        with raw_ocr():
            for _ in range(12):
                if self.take_screenshot() is None:
                    raise CaptureError(WindowStatus.FAILED)
                if self.is_home():
                    return True
                route.update(self, float("inf"))
        return False


class DailySuppliesTests(unittest.TestCase):
    HOME = ("主页",)
    BATTLE = (*HOME, ("战斗", 1586, 493))
    OLD_HOME = (*HOME, "旧补给图标")
    STATION = (OLD_HOME, ("补给", "供应站"))
    REDEEM = (HOME, ("游戏性设置",), ("前往兑换",), ("礼品兑换",), ("礼品兑换", "确定"))
    MAIL = (("邮箱", 78, 32), ("批量领取", 422, 1033))
    EMPTY = (("邮箱", 78, 32), ("暂时没有邮件", 960, 534))
    DIRECT = (*HOME, ("供应站", 188, 573))
    CARD = (("补给", 338, 70), (daily_pack.PACK, 365, 652), ("0", 360, 719))
    OFFER = ((daily_pack.PACK, 1030, 345), ("感知恢复剂", 960, 564), ("0", 1075, 771), ("购买", 1338, 771))
    PC_DETAIL = ((daily_pack.PACK, 1282, 378), ("立即获得", 1239, 446), ("今日限购：1/1", 681, 764),
                 ("+", 1135, 773), ("购买", 1342, 772))
    PC_LIST = (*CARD, ("限时补给箱", 260, 135), ("日常补给箱", 502, 135))
    POPUP = (("获得道具", 958, 85), (task_receipt.CLOSE_TEXT, 960, 950))

    def setUp(self):
        self.log = Mock()
        self.config = SimpleNamespace(
            isLog=SimpleNamespace(value=True),
            CheckBox_mail=SimpleNamespace(value=False),
            CheckBox_station_zero=SimpleNamespace(value=False),
            CheckBox_fish_bait=SimpleNamespace(value=False),
            CheckBox_dormitory=SimpleNamespace(value=False),
            CheckBox_redeem_code=SimpleNamespace(value=False),
            import_codes=SimpleNamespace(value=[]),
            used_codes=SimpleNamespace(value=[]),
            update_data=SimpleNamespace(value={"data": {"redeemCodes": [{"code": "CACHED_EVENT"}]}}),
            set=Mock(side_effect=lambda field, value: setattr(field, "value", value)),
        )
        stubs = {
            "app.common.config": SimpleNamespace(config=self.config),
            "app.modules.automation.timer": SimpleNamespace(Timer=FrameTimer),
        }
        with patch.dict(sys.modules, stubs):
            supplies = runpy.run_path(str(SOURCE))
        self.module = supplies["CollectSuppliesModule"]
        self.pack_return = supplies["PackReturn"]
        self.free = supplies["FreeSuppliesModule"]
        self.normalize = supplies["normalize_codes"]
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.elapsed = 0

        def advance(seconds):
            self.elapsed += seconds

        idle = patch("app.common.confirmation.time", SimpleNamespace(monotonic=lambda: self.elapsed, sleep=advance))
        idle.start()
        self.addCleanup(idle.stop)
        clock = patch.object(task_receipt, "time", SimpleNamespace(monotonic=Mock(side_effect=range(1, 201))))
        clock.start()
        self.addCleanup(clock.stop)

    def test_normalize_accepts_only_nonempty_single_line_text(self):
        self.assertEqual(self.normalize(["  A ", "", "  ", "A", None, 2, "b", "B", "C\nD"]), ["A", "b", "B"])
        for invalid in (None, "INVALID", {"code": "OLD"}):
            self.assertEqual(self.normalize(invalid), [])

    def test_cached_event_and_used_codes_never_open_settings(self):
        self.config.import_codes.value = ["  ", " OLD ", "OLD"]
        self.config.used_codes.value = ["OLD"]
        auto = Frames()
        self.assertTrue(self.module(auto, self.log).redeem_code())
        self.assertEqual(auto.count, 0)
        self.assertEqual(auto.actions, [])
        self.config.set.assert_not_called()

    def test_manual_only_deduplicated_and_final_popup_does_not_resubmit(self):
        self.config.import_codes.value = [" CODE_ALPHA ", "CODE_ALPHA", "OLD", "", "CODE_BETA"]
        self.config.used_codes.value = ["OLD"]
        auto = Frames(*self.REDEEM, ("兑换成功",), *self.REDEEM, ("礼品兑换", "确定", "已兑换"))
        module = self.module(auto, self.log)
        module.is_log = True
        self.assertTrue(module.redeem_code())
        self.assertEqual(auto.pasted, ["CODE_ALPHA", "CODE_BETA"])
        self.assertEqual(auto.actions.count("确定"), 2)
        self.assertEqual(auto.actions.count("回主页"), 1)
        self.assertEqual(self.config.used_codes.value, ["OLD", "CODE_ALPHA", "CODE_BETA"])
        self.assertEqual(auto.debug_targets, [])
        for code in auto.pasted:
            self.assertNotIn(code, str(self.log.mock_calls))

    def test_rate_limit_stops_without_saving_pending_codes(self):
        self.config.import_codes.value = ["CODE_ALPHA", "CODE_BETA", "CODE_GAMMA"]
        auto = Frames(*self.REDEEM, ("兑换成功",), *self.REDEEM, ("礼品兑换", "操作过于频繁", "确定"))
        self.assertFalse(self.module(auto, self.log).redeem_code())
        self.assertEqual(auto.pasted, ["CODE_ALPHA", "CODE_BETA"])
        self.assertEqual(self.config.used_codes.value, ["CODE_ALPHA"])
        self.assertIn("频繁", str(self.log.warning.call_args))
        self.assertNotIn("CODE_", str(self.log.mock_calls))

    def test_rejected_or_stuck_final_code_never_marks_or_submits_it_twice(self):
        self.config.import_codes.value = ["CODE_ALPHA"]
        for result in (("兑换码无效",), ("礼品兑换", "确定")):
            with self.subTest(result=result):
                auto = Frames(*self.REDEEM, result)
                self.assertFalse(self.module(auto, self.log).redeem_code())
                self.assertEqual(auto.pasted, ["CODE_ALPHA"])
                self.assertEqual(auto.actions.count("确定"), 1)
                # Result timeout is checked after reading each frame, including the first expired one.
                self.assertLessEqual(auto.count, len(self.REDEEM) + 11)
                self.config.set.assert_not_called()

    def test_unrelated_settings_or_event_dialog_never_receives_code(self):
        self.config.import_codes.value = ["CODE_ALPHA"]
        for frames in ((self.HOME, ("活动", "前往")), (*self.REDEEM[:2], ("活动", "前往")),
                       (*self.REDEEM[:3], ("活动兑换", "确认"))):
            with self.subTest(frames=frames):
                auto = Frames(*frames)
                self.assertFalse(self.module(auto, self.log).redeem_code())
                self.assertEqual(auto.pasted, [])
                self.assertNotIn("确认", auto.actions)
                self.assertNotIn("前往", auto.actions)
                self.config.set.assert_not_called()

    def test_station_never_clicks_coordinates_without_home_or_repeats_entry(self):
        auto = Frames(("活动", "供应站"))
        module = self.module(auto, self.log)
        self.assertFalse(module.station_power())
        self.assertTrue(module.halt_queue)
        self.assertEqual(auto.actions, [])
        for frames, actions in (
                ((self.HOME,), []),
                (((*self.OLD_HOME, ("限时供应站", 188, 573)),), []),
                ((self.OLD_HOME, ("活动补给", "供应站")), [(47, 448)]),
                ((self.OLD_HOME, ("补给", "活动供应站")), [(47, 448)])):
            with self.subTest(frames=frames):
                auto = Frames(*frames)
                self.assertTrue(self.module(auto, self.log).station_power())
                self.assertEqual(auto.actions, actions)
        self.log.error.assert_not_called()

    def test_station_transition_is_reread_without_fallback_or_blind_click(self):
        loading = (*self.OLD_HOME, ("供应", 188, 573))
        ready = (*self.HOME, ("供应站", 188, 573))
        card = (("每日物资配给箱", 330, 650), ("0", 330, 710))
        for second, actions in ((self.OLD_HOME, []), (loading, []), (ready, ["供应站"])):
            with self.subTest(second=second):
                auto = Frames(loading, second, card)
                self.assertTrue(self.module(auto, self.log).station_power())
                self.assertEqual(auto.actions, actions)
        auto = Frames((*self.OLD_HOME, ("活动供应站", 188, 573)), ready, card)
        self.assertTrue(self.module(auto, self.log).station_power())
        self.assertFalse(auto.actions)

    def test_transient_loss_of_home_after_friends_never_repeats_a_gift_or_stops_a_valid_queue(self):
        page = (("好友", 77, 31), ("我的好友", 121, 138), ("一键收赠", 1791, 1031))
        for cls in (self.module, self.free):
            with self.subTest(mode=cls.__name__):
                initial = (self.HOME,) if cls is self.free else ()
                auto = Frames(*initial, self.HOME, page, page, page, (), (("供应站", 188, 573),),
                              self.DIRECT, self.CARD)
                module = cls(auto, self.log)
                self.assertTrue(module.run(), module.report_detail)
                self.assertFalse(module.halt_queue)
                self.assertEqual(auto.verified, [(330, 486), "一键收赠", "供应站"])
                self.assertIn("已点好友收赠", module.report_detail)
                self.assertIn("未确认免费领取", module.report_detail)
                self.assertNotIn("到账", module.report_detail)
                self.assertNotIn("esc", auto.actions)

    def test_home_entry_rereads_are_bounded_and_never_recover_by_input(self):
        for entry in ("station_power", "friends_power", "receive_mail"):
            for tail in (None, ("活动", "供应站")):
                with self.subTest(entry=entry, tail=tail):
                    auto = Frames((), tail)
                    module = self.module(auto, self.log)
                    self.assertFalse(getattr(module, entry)())
                    self.assertEqual(auto.actions, [])
                    self.assertEqual(auto.count, 2 if tail is None else 6)
                    self.assertTrue(module.halt_queue)
                    self.assertIn("截图失败" if tail is None else "未确认主页", module.report_detail)
        auto = Frames((), self.DIRECT)
        auto.take_screenshot = Mock(side_effect=[True, CaptureError(WindowStatus.BLANK)])
        auto.is_home = Mock(return_value=False)
        with self.assertRaises(CaptureError):
            self.module(auto, self.log).station_power()
        self.assertEqual(auto.actions, [])

    def test_station_waits_for_initial_idle_but_does_not_ignore_later_input_or_stale_frames(self):
        auto = Frames(self.DIRECT, self.CARD)
        auto.input_handler.last_input.side_effect = lambda: 40 if self.elapsed < .3 else 42
        self.assertTrue(self.module(auto, self.log).station_power())
        self.assertGreaterEqual(self.elapsed, .8)
        self.assertEqual(auto.verified, ["供应站"])
        for changed in (None, 43):
            for first in ((), (*self.HOME, ("供应", 188, 573))):
                with self.subTest(changed=changed, first=first):
                    auto = Frames(first, self.DIRECT)

                    def capture(auto=auto, changed=changed):
                        if auto.count:
                            auto._input_at_capture = changed
                        return Frames.take_screenshot(auto)

                    auto.take_screenshot = capture
                    with self.assertRaises(ConfirmationInterrupted if changed is None else InputChanged):
                        self.module(auto, self.log).station_power()
                    self.assertEqual(auto.actions, [])
        self.assertFalse(raw_text_required.get())

    def test_busy_unavailable_and_cancelled_input_stop_before_first_entry_frame(self):
        for mode, error in (("busy", InputBusy), ("unavailable", ConfirmationInterrupted), ("stop", RuntimeError)):
            with self.subTest(mode=mode):
                auto = Frames(self.DIRECT)
                start = self.elapsed
                if mode == "busy":
                    auto.input_handler.last_input.side_effect = lambda: self.elapsed
                elif mode == "unavailable":
                    auto.input_handler.last_input.return_value = None
                else:
                    auto.check_running.side_effect = RuntimeError("已停止")
                with self.assertRaises(error):
                    self.module(auto, self.log).station_power()
                self.assertLessEqual(self.elapsed - start, 3.11)
                self.assertEqual(auto.count, 0)
                self.assertFalse(auto.actions)

    def test_only_station_navigation_can_discard_a_time_change_before_the_click(self):
        auto = Frames(self.DIRECT, (), self.DIRECT, self.CARD)
        auto.input_handler.navigation_context.return_value = (10, (60, 20))
        original = auto.click_element

        def stale_at_first_frame(*args, **kwargs):
            if auto.count == 1:
                raise StaleInput()
            return original(*args, **kwargs)

        auto.click_element = stale_at_first_frame
        self.assertTrue(self.module(auto, self.log).station_power())
        self.assertEqual(auto.verified, ["供应站"])
        self.assertEqual(auto.count, 4)
        for changing in (False, True):
            auto = Frames(self.DIRECT, self.DIRECT)
            pointer = (10, (60, 20))
            if changing:
                auto.input_handler.navigation_context.side_effect = [pointer, pointer, None]
            else:
                auto.input_handler.navigation_context.return_value = pointer
            auto.click_element = Mock(side_effect=StaleInput())
            with self.assertRaises(StaleInput):
                self.module(auto, self.log).station_power()
            self.assertEqual(auto.click_element.call_count, 1 if changing else 2)
            self.assertFalse(auto.actions)

    def test_time_change_on_gift_itself_never_restarts_or_retries(self):
        page = (("我的好友", 121, 138), ("好友", 77, 31), ("一键收赠", 1791, 1031))
        auto = Frames(self.HOME, page, page)
        auto.input_handler.navigation_context.return_value = (10, (60, 20))
        auto.click_element = Mock(side_effect=StaleInput())
        with self.assertRaises(StaleInput):
            self.module(auto, self.log).friends_power()
        auto.click_element.assert_called_once()
        self.assertEqual(auto.actions, [(330, 486)])

    def test_station_waits_for_motion_then_requires_fresh_lobby_even_after_three_seconds(self):
        auto = Frames(self.DIRECT, ("活动", "供应站"), self.DIRECT, self.CARD)
        auto.input_handler.navigation_context.return_value = (10, (60, 20))
        original = auto.click_element

        def attempt(*args, **kwargs):
            if auto.count == 1:
                auto.input_handler.navigation_context.return_value = (10, (130, 90))
                auto.input_handler.last_input.side_effect = lambda: self.elapsed if self.elapsed < 3.6 else 42
                raise StaleInput()
            self.assertEqual(auto.count, 3)
            return original(*args, **kwargs)

        auto.click_element = attempt
        clock = SimpleNamespace(monotonic=lambda: self.elapsed, sleep=lambda _: None)
        with patch.dict(self.module._home_frames.__globals__, time=clock):
            self.assertTrue(self.module(auto, self.log).station_power())
        self.assertGreaterEqual(self.elapsed, 4.2)
        self.assertEqual(auto.verified, ["供应站"])
        self.assertEqual(auto.count, 4)

    def test_station_sidebar_motion_rechecks_header_but_never_reopens_station_or_replays_claim(self):
        auto = Frames(*self.STATION, ("活动", "供应站"), self.STATION[1],
                      ("补给", "每日物资配给箱", "免费领取"))
        auto.input_handler.navigation_context.return_value = (10, (60, 20))
        original = auto.click_element

        def attempt(target, *args, **kwargs):
            if auto.count in (2, 5):
                auto.input_handler.navigation_context.return_value = (10, (130, auto.count))
                raise StaleInput()
            self.assertIn(auto.count, (1, 4))
            return original(target, *args, **kwargs)

        auto.click_element = attempt
        with self.assertRaises(StaleInput):
            self.module(auto, self.log).station_power()
        self.assertEqual(auto.verified, [(47, 448), "供应站"])
        self.assertEqual(auto.count, 5)

    def test_station_sidebar_lost_focus_does_not_attempt_entry(self):
        auto = Frames(*self.STATION, self.CARD)
        auto.input_handler.navigation_context.side_effect = [(10, (60, 20)), (10, (60, 20)), None]
        with self.assertRaises(InputChanged):
            self.module(auto, self.log).station_power()
        self.assertEqual(auto.actions, [(47, 448)])
        self.assertEqual(auto.count, 2)

    def test_station_missing_already_claimed_paid_or_ambiguous_is_a_safe_skip(self):
        for labels in (
            (), ("每日物资配给箱", "已领取"), ("每日", "免费领取"), ("活动物资配给箱", "免费领取"),
            ("每日物资配给箱", "购买"), ("每日物资配给箱", "免费", "购买"),
            ("每日物资配给箱", "购买", "免费领取"), ("每日物资配给箱", "充值后免费领取"),
            (("每日物资配给箱", 330, 650), ("免费领取", 740, 710)),  # Free button on a different card.
        ):
            with self.subTest(labels=labels):
                auto = Frames(*self.STATION, ("补给", *labels))
                self.assertTrue(self.module(auto, self.log).station_power())
                self.assertEqual(auto.actions, [(47, 448), "供应站"])
                self.assertTrue(self.log.info.called or self.log.warning.called)
                self.log.error.assert_not_called()
                self.log.reset_mock()

    def test_station_never_trusts_conflicting_currency_or_low_confidence(self):
        free = ("补给", ("每日物资配给箱", 330, 650), ("免费领取", 330, 710))
        for extra in ("数据金 60", "比特金", "￥6", "充值", "通用银100", "免费领取", "60", "价格待定"):
            with self.subTest(extra=extra):
                auto = Frames(*self.STATION, (*free, (extra, 335, 752)))
                self.assertTrue(self.free(auto, self.log).station_power())
                self.assertEqual(auto.actions, [(47, 448), "供应站"])
        for lines in ([], None, [["免费领取", .899, None]], [["免费领取", "1", None]], [None]):
            with self.subTest(lines=lines):
                auto = Frames(*self.STATION, free)
                auto.read_text_from_crop = Mock(side_effect=[[], lines])
                self.assertTrue(self.free(auto, self.log).station_power())
                self.assertEqual(auto.actions, [(47, 448), "供应站"])

    def test_station_claims_only_free_daily_card_once_and_waits_for_receipt(self):
        free = ("补给", ("每日物资配给箱", 330, 650), ("免费领取", 330, 710))
        auto = Frames(*self.STATION, free, free, ("获得道具",))
        self.assertTrue(self.module(auto, self.log).station_power())
        self.assertEqual(auto.actions, [(47, 448), "供应站", "免费领取"])
        self.assertEqual(auto.count, 5)
        auto = Frames(*self.STATION, free)
        self.assertFalse(self.module(auto, self.log).station_power())
        self.assertEqual(auto.actions.count("免费领取"), 1)
        self.assertEqual(auto.count, 30)

    def test_current_friends_title_is_not_the_name_of_the_first_tab(self):
        # 4K 实机位置按 1080p 基准换算。只放入标题、菜单和按钮，不放入好友信息。
        page = (("好友", 77, 31), ("我的好友", 121, 138), ("好友申请", 120, 248),
                ("一键收赠", 1791, 1031))
        for cls in (self.module, self.free):
            with self.subTest(cls=cls.__name__):
                auto = Frames(self.HOME, (), page, page, page)
                module = cls(auto, self.log)
                self.assertTrue(module.friends_power())
                self.assertEqual(auto.actions, [(330, 486), "一键收赠"])
                self.assertIn("已点", module.friend_note)
        for bad in (page[1:], page[:1] + page[2:], page[:-1] + (("收赠", 1791, 1031),),
                    page[:-1] + (("一键收赠", 300, 300),), page + (("购买", 1790, 1018),)):
            with self.subTest(bad=bad):
                auto = Frames(self.HOME, bad)
                module = self.module(auto, self.log)
                self.assertFalse(module.friends_power())
                self.assertEqual(auto.actions, [(330, 486)])
                self.assertTrue(module.friend_note)

    def test_friends_sidebar_fallback_requires_all_three_rows_and_full_action(self):
        tab = ("我的好友", 122, 138)
        request = ("好友申请", 122, 250)
        blocked = ("黑名单", 106, 475)
        button = ("一键收赠", 1789, 1031)
        page = (("误读", 77, 32), tab, request, blocked, button)
        auto = Frames(self.HOME, page, ("感知",))
        self.assertTrue(self.module(auto, self.log).friends_power())
        self.assertEqual(auto.actions, [(330, 486), "一键收赠"])
        for bad in ((tab, request, button), (tab, blocked, button), (request, blocked, button),
                    (tab, request, ("黑名单", 106, 366), button), (*page, request),
                    (*page, button), (tab, request, blocked, ("收赠", 1789, 1031))):
            with self.subTest(bad=bad):
                auto = Frames(self.HOME, bad)
                self.assertFalse(self.module(auto, self.log).friends_power())
                self.assertEqual(auto.actions, [(330, 486)])

    def test_friend_button_allows_spaces_and_aligned_halves_but_not_partial_actions(self):
        page = (("好友", 77, 31), ("我的好友", 121, 138))
        left, right = ("一键", 1761, 1031), ("收赠", 1821, 1031)
        for labels, action in (((("一键 收赠", 1791, 1031),), "一键 收赠"), ((right, left), (1791, 1031))):
            with self.subTest(labels=labels):
                auto = Frames(self.HOME, *([page] * 4), (*page, *labels), ("感知",))
                self.assertTrue(self.module(auto, self.log).friends_power())
                self.assertEqual(auto.verified, [(330, 486), action])
        for labels in ((left,), (right,), (left, ("收赠", 1821, 1054)), (("收赠", 1740, 1031), left),
                       (left, ("收赠", 1850, 1031)), (left, right, ("购买", 1790, 1052))):
            with self.subTest(labels=labels):
                auto = Frames(self.HOME, (*page, *labels))
                self.assertFalse(self.module(auto, self.log).friends_power())
                self.assertEqual(auto.actions, [(330, 486)])

    def test_explicit_friend_status_must_be_stable_and_never_implies_credit(self):
        page = (("好友", 77, 31), ("我的好友", 121, 138))
        done = (*page, ("今日已收赠", 1791, 1031))
        auto = Frames(self.HOME, done, done, self.DIRECT, self.CARD)
        task = self.module(auto, self.log)
        self.assertTrue(task.run())
        self.assertEqual(auto.verified, [(330, 486), "供应站"])
        self.assertIn("显示已收赠", task.report_detail)
        self.assertNotIn("到账", task.report_detail)
        for stuck in (page, (*done, ("购买", 1791, 1010)), (*page, ("已赠送", 1791, 1031))):
            auto = Frames(self.HOME, done, stuck)
            task = self.module(auto, self.log)
            self.assertFalse(task.friends_power())
            self.assertIn("未确认", task.friend_note)
            self.assertEqual(auto.actions, [(330, 486)])

    FRIEND_LIST = (("我的好友", 121, 138), ("好友申请", 122, 250), ("黑名单", 106, 475),
                   ("我的好友", 59, 1031), ("16/100", 177, 1032))

    def test_loaded_friend_list_without_action_returns_skip_and_checks_station(self):
        for cls in (self.module, self.free):
            with self.subTest(cls=cls.__name__):
                before = [self.HOME] * (2 if cls is self.free else 1)
                auto = Frames(*before, (), (), *([self.FRIEND_LIST] * 6), self.DIRECT, self.CARD)
                task = cls(auto, self.log)
                self.assertIsNone(task.run(), task.report_detail)
                self.assertEqual(auto.verified, [(330, 486), "供应站"])
                self.assertIn("未显示收赠按钮，已跳过", task.report_detail)
                self.assertIn("本轮未提交物资领取", task.report_detail)
                for sensitive in ("已收赠", "到账", "16/100"):
                    self.assertNotIn(sensitive, task.report_detail)

    def test_empty_friends_bar_does_not_allow_skipping_incomplete_or_ambiguous_ui(self):
        page = self.FRIEND_LIST
        for bad in (page[:-1], page[1:], (*page, ("其他", 1410, 1030)), (*page, ("收赠", 1788, 1031)),
                    (*page[:-1], ("16/100", 350, 1030)), (*page[:-1], ("错误", 177, 1030))):
            with self.subTest(bad=bad):
                auto = Frames(self.HOME, *([page] * 4), bad, page)
                self.assertIs(self.module(auto, self.log).friends_power(), False)
                self.assertEqual(auto.actions, [(330, 486)])

    def test_background_only_frame_resets_recognition_before_skipping_friends(self):
        page = self.FRIEND_LIST
        auto = Frames(self.HOME, page, page, page, page, (), *([page] * 6))
        task = self.module(auto, self.log)
        self.assertIsNone(task.friends_power(), task.friend_note)
        self.assertEqual(auto.count, 12)
        self.assertIn("未显示收赠按钮", task.friend_note)
        self.assertEqual(auto.actions, [(330, 486)])

    def test_delayed_friend_button_after_five_empty_frames_still_clicks_once(self):
        page = self.FRIEND_LIST
        auto = Frames(self.HOME, *([page] * 5), (*page, ("一键收赠", 1791, 1031)), ("感知",))
        self.assertTrue(self.module(auto, self.log).friends_power())
        self.assertEqual(auto.verified, [(330, 486), "一键收赠"])

    def test_skipped_friends_do_not_hide_a_submitted_free_claim(self):
        free = (*self.CARD[:-1], ("免费领取", 360, 719))
        auto = Frames(self.HOME, *([self.FRIEND_LIST] * 6), self.DIRECT, free, ("获得道具",))
        task = self.module(auto, self.log)
        self.assertIs(task.run(), True, task.report_detail)
        self.assertIn("免费领取", auto.verified)
        self.assertNotIn("未提交", task.report_detail)

    def test_interrupted_gift_never_returns_home_or_moves_to_station(self):
        page = (("好友", 77, 31), ("我的好友", 121, 138), ("一键收赠", 1791, 1031))
        auto = Frames(self.HOME, self.HOME, page)
        auto.click_element = Mock(side_effect=ConfirmationInterrupted("模拟键鼠操作"))
        module = self.free(auto, self.log)
        module.station_power = Mock()
        with self.assertRaises(ConfirmationInterrupted):
            module.run()
        self.assertEqual(auto.actions, [(330, 486)])
        module.station_power.assert_not_called()
        self.assertIn("好友体力核对中断", module.report_detail)

    def test_station_direct_entry_is_not_a_second_tab_or_a_purchase(self):
        start = (*self.HOME, ("供应站", 188, 573))
        product = (("补给", 338, 74), ("每日物资配给箱", 366, 653))
        for cue in ("0", "数据金 0", "已领取", "购买", "免费领取", "充值", "免费", "6", ""):
            with self.subTest(cue=cue):
                card = (*product, (cue, 366, 716))
                auto = Frames(start, (), (product[0],), card, ("获得道具",))
                module = self.module(auto, self.log)
                self.assertTrue(module.station_power())
                expected = ["供应站"] + (["免费领取"] if cue == "免费领取" else [])
                self.assertEqual(auto.actions, expected)
                if cue != "免费领取":
                    self.assertTrue(module.station_note)

    def test_mail_uses_visible_entry_and_waits_for_prompt_and_original_page(self):
        for home, entry in ((self.HOME, (115, 468)), ((*self.HOME, "信封图标"), (141, 486)),
                            ((*self.HOME, ("邮件", 138, 480)), "邮件")):
            with self.subTest(entry=entry):
                auto = Frames(home, (), self.MAIL, self.MAIL, self.POPUP, self.POPUP, self.POPUP, self.MAIL)
                module = self.module(auto, self.log)
                module.is_log = True
                self.assertTrue(module.receive_mail(), module.report_detail)
                self.assertEqual(auto.actions, [entry, "批量领取", task_receipt.CLOSE_TEXT])
                self.assertEqual(auto.verified, auto.actions)
                self.assertIn("见到道具提示", module.mail_note)
                self.assertFalse(module.halt_queue)
                self.assertEqual(auto.debug_targets, [])
                self.assertFalse(raw_text_required.get())

    def test_mail_requires_header_and_a_unique_complete_button_in_the_toolbar(self):
        for page in (
            (self.MAIL[1],), (("任务", 71, 34), self.MAIL[1]), self.POPUP,
            (*self.MAIL, ("任务", 190, 35)), (*self.MAIL, ("获得 道具", 953, 83)),
            (*self.MAIL, self.POPUP[1]),
            (*self.MAIL, self.POPUP[0]), (*self.MAIL, self.MAIL[1]),
            (*self.MAIL, ("付费", 430, 1025)), (*self.MAIL, ("一键领取", 315, 1025)),
            (self.MAIL[0], ("领取", 430, 1025)), (self.MAIL[0], ("批量领取", 1580, 1030)),
            (self.MAIL[0], ("充值后领取", 432, 1025)), (self.MAIL[0], ("批量删除", 425, 1030)),
        ):
            with self.subTest(page=page):
                auto = Frames(self.HOME, page)
                self.assertFalse(self.module(auto, self.log).receive_mail())
                self.assertEqual(auto.actions, [(115, 468)])
                self.assertLessEqual(auto.count, 20)
        for page in ((("邮件", 135, 468),), (*self.HOME, ("商店", 135, 468)), None):
            auto = Frames(page)
            self.assertFalse(self.module(auto, self.log).receive_mail())
            self.assertFalse(auto.actions)

    def test_mail_allows_a_count_and_reuses_original_button_spacing(self):
        action = ("批量 领取", 431, 1027)
        for header in ((("邮箱", 75, 32), ("12/100", 202, 31)), (("邮件（7/100）", 134, 40),)):
            auto = Frames(self.HOME, (*header, action), (*header, action), self.EMPTY)
            self.assertTrue(self.module(auto, self.log).receive_mail())
            self.assertEqual(auto.actions, [(115, 468), "批量 领取"])

    def test_legacy_mail_requires_a_stable_aligned_pair_when_title_is_absent(self):
        pair = (("删除已读", 141, 1008), ("批量领取", 382, 1006))
        auto = Frames(self.HOME, pair, (), pair, pair, self.EMPTY)
        self.assertTrue(self.module(auto, self.log).receive_mail())
        self.assertEqual(auto.actions, [(115, 468), "批量领取"])
        for page in ((pair[1],), (("删除已读", 141, 947), pair[1]),
                     (*pair, ("任务", 75, 38)), (pair[0], ("一键领取", 382, 1006))):
            auto = Frames(self.HOME, pair, page)
            self.assertFalse(self.module(auto, self.log).receive_mail())
            self.assertEqual(auto.actions, [(115, 468)])

    def test_perspective_mail_title_needs_both_complete_buttons_in_place(self):
        heading, left, batch = ("由件", 78, 32), ("删除已读", 145, 1005), ("批量领取", 396, 1006)
        good = (heading, left, batch)
        auto = Frames(self.HOME, good, good, self.POPUP, self.POPUP, good)
        self.assertTrue(self.module(auto, self.log).receive_mail())
        self.assertEqual(auto.actions, [(115, 468), "批量领取", task_receipt.CLOSE_TEXT])
        for page in ((heading, batch), (heading, left), (("由件", 190, 32), left, batch),
                     (("任务", 78, 32), left, batch), (heading, left, ("一键领取", 396, 1006)),
                     (heading, left, ("批量领取", 483, 1006)), (*good, ("付费", 365, 1006))):
            with self.subTest(page=page):
                auto = Frames(self.HOME, good, page)
                self.assertFalse(self.module(auto, self.log).receive_mail())
                self.assertEqual(auto.actions, [(115, 468)])

    def test_read_pc_mail_only_skips_when_envelope_and_controls_agree_twice(self):
        header = (("由件", 78, 32), ("删除已读", 145, 1005), ("批量领取", 396, 1006))
        icon = ((90, 448), (135, 481))
        for marker, action in ((None, "删除"), ((5, 5, 240), "删除"), ((15, 200, 240), "删除"), (None, "领取")):
            with self.subTest(marker=marker, action=action):
                page = (*header, (action, 1778, 1008))
                auto = Frames(self.HOME, page, page, self.POPUP, self.POPUP, page)
                auto.first_screenshot = np.zeros_like(Frames.first_screenshot)
                if marker:
                    auto.first_screenshot[424:433, 137:145] = marker
                original = auto.find_element

                def find(target, kind, original=original, **kwargs):
                    if kind == "image" and target.endswith("mail.png"):
                        return icon
                    return original(target, kind, **kwargs)

                auto.find_element = find
                self.assertTrue(self.module(auto, self.log).receive_mail())
                if not marker and action == "删除":
                    self.assertEqual(auto.actions, [icon])
                    self.assertEqual(auto.count, 3)
                else:
                    self.assertEqual(auto.actions, [icon, "批量领取", task_receipt.CLOSE_TEXT])

    def test_input_lost_or_changed_between_checks_aborts_before_submit(self):
        self.config.CheckBox_station_zero.value = True
        for frames, name, actions in (
            ((self.HOME, self.MAIL, self.MAIL), "receive_mail", [(115, 468)]),
            ((self.DIRECT, self.CARD, self.OFFER, self.OFFER), "station_power", ["供应站", daily_pack.PACK]),
        ):
            for change in (None, 43, "stop"):
                with self.subTest(name=name, change=change):
                    auto = Frames(*frames)

                    def capture(auto=auto, frames=frames, change=change):
                        if auto.count == len(frames) - 1:
                            if change == "stop":
                                raise RuntimeError("已停止")
                            auto._input_at_capture = change
                        return Frames.take_screenshot(auto)

                    auto.take_screenshot = capture
                    module = self.module(auto, self.log)
                    with self.assertRaises(RuntimeError if change == "stop" else ConfirmationInterrupted):
                        getattr(module, name)()
                    self.assertEqual(auto.actions, actions)
                    self.assertFalse(raw_text_required.get())

    def test_unreliable_mail_or_price_boxes_never_authorize_a_click(self):
        self.config.CheckBox_station_zero.value = True
        for frames, name, target, allowed in (
            ((self.HOME, self.MAIL), "receive_mail", "批量领取", [(115, 468)]),
            ((self.DIRECT, self.CARD, self.OFFER), "station_power", daily_pack.PACK, ["供应站"]),
            ((self.DIRECT, self.CARD, self.OFFER), "station_power", "0", ["供应站"]),
            ((self.DIRECT, self.CARD, self.OFFER), "station_power", "购买", ["供应站", daily_pack.PACK]),
        ):
            for score in (.899, float("nan"), True, "1", None):
                with self.subTest(target=target, score=score):
                    auto = Frames(*frames)

                    def low_confidence(auto=auto, target=target, score=score, **kwargs):
                        rows = Frames.read_text_from_crop(auto, **kwargs)
                        for row in rows:
                            if row[0] == target:
                                row[1] = score
                        return rows

                    auto.read_text_from_crop = low_confidence
                    getattr(self.module(auto, self.log), name)()
                    self.assertEqual(auto.actions, allowed)

    def test_zero_pack_rejects_unsafe_final_payment_row_even_with_matching_centers(self):
        self.config.CheckBox_station_zero.value = True
        for fault in ("wide", "tall", "weak price"):
            with self.subTest(fault=fault):
                auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER, None)

                def change_last_row(*, crop, auto=auto, fault=fault, **kwargs):
                    rows = Frames.read_text_from_crop(auto, crop=crop, **kwargs)
                    if auto.count == 4 and crop == daily_pack.crop(daily_pack.PAYMENT):
                        for row in rows:
                            if row[0] == "0" and fault == "weak price":
                                row[1] = .899
                            elif row[0] == "购买" and fault == "wide":
                                row[2] = [[735, 82], [1101, 104]]
                            elif row[0] == "购买" and fault == "tall":
                                row[2] = [[898, 23], [938, 163]]
                    return rows

                auto.read_text_from_crop = change_last_row
                module = self.module(auto, self.log)
                self.assertFalse(module.station_power())
                self.assertEqual(auto.actions, ["供应站", daily_pack.PACK])
                self.assertIn("未购买", module.station_note)

    def test_mail_empty_without_claim_or_after_one_click(self):
        for action in ("一键领取", "全部领取", "批量领取", None):
            with self.subTest(action=action):
                steps = [(self.MAIL[0], (action, 382, 1006))] * 2 if action else []
                auto = Frames(self.HOME, *steps, self.EMPTY)
                module = self.module(auto, self.log)
                self.assertTrue(module.receive_mail())
                self.assertEqual(auto.actions, [(115, 468)] + ([action] if action else []))
                self.assertIn("无可领取", module.mail_note)

    def test_lost_or_stuck_mail_receipt_never_counts_as_success_or_runs_other_steps(self):
        self.config.CheckBox_mail.value = True
        for tail in (self.MAIL, self.POPUP, (), None, (("获得道具", 958, 85),)):
            with self.subTest(tail=tail):
                auto = Frames(self.HOME, self.MAIL, self.MAIL, tail)
                module = self.module(auto, self.log)
                self.assertFalse(module.run())
                self.assertTrue(module.halt_queue)
                self.assertIn("邮件领取", module.report_detail)
                self.assertEqual(auto.actions[:3], ["回主页", (115, 468), "批量领取"])
                self.assertEqual(len(auto.actions), 3 + int(tail == self.POPUP))
                self.assertFalse(raw_text_required.get())

    def test_zero_pack_is_opt_in_and_does_not_change_free_only(self):
        for cls, checked in ((self.module, False), (self.module, 1), (self.module, "True"), (self.free, True)):
            with self.subTest(cls=cls, checked=checked):
                self.config.CheckBox_station_zero.value = checked
                auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER)
                self.assertTrue(cls(auto, self.log).station_power())
                self.assertEqual(auto.actions, ["供应站"])

    def test_zero_pack_opens_title_verifies_twice_and_waits_for_receipt(self):
        self.config.CheckBox_station_zero.value = True
        auto = Frames(self.DIRECT, self.CARD, (), self.OFFER, self.OFFER, self.OFFER,
                      self.POPUP, self.POPUP, self.POPUP, self.CARD)
        module = self.module(auto, self.log)
        self.assertTrue(module.station_power(), module.station_note)
        self.assertEqual(auto.actions, ["供应站", daily_pack.PACK, "购买", task_receipt.CLOSE_TEXT])
        self.assertEqual(auto.verified, auto.actions)
        self.assertFalse(module.halt_queue)
        self.assertIn("见到道具提示", module.station_note)
        self.assertFalse(raw_text_required.get())

    def test_pc_countdown_keeps_zero_card_closed(self):
        self.config.CheckBox_station_zero.value = True
        auto = Frames(self.DIRECT, (*self.CARD, ("06:05:49", 334, 469)))
        task = self.module(auto, self.log)
        self.assertTrue(task.station_power())
        self.assertIn("刷新倒计时", task.station_note)
        self.assertEqual(auto.actions, ["供应站"])
        for other in (("06:05:49", 495, 469), ("06:65:49", 334, 469), ("06:05", 334, 469)):
            auto.frame = (other,)
            self.assertFalse(daily_pack.cooling_down(auto))

    def test_pc_supply_page_requires_both_tabs_if_header_merged(self):
        self.config.CheckBox_station_zero.value = True
        header = ("补给箱", 352, 75)
        title = self.CARD[1]
        limited, daily = self.PC_LIST[-2:]
        listing = (("供应立占/补给", 255, 68), header, limited, daily, title, self.CARD[-1])
        auto = Frames(self.DIRECT, listing, self.OFFER, self.OFFER, self.POPUP, self.POPUP, self.POPUP, listing)
        module = self.module(auto, self.log)
        self.assertTrue(module.station_power(), module.station_note)
        self.assertEqual(auto.verified, ["供应站", daily_pack.PACK, "购买", task_receipt.CLOSE_TEXT])
        for incomplete in ((header, limited), (header, daily), (limited, daily), (header, daily, limited, limited),
                           (header, limited, ("日常补给箱", 331, 136)), (("补给箱", 352, 48), limited, daily)):
            auto = Frames(self.DIRECT, (*incomplete, title, self.CARD[-1]))
            module = self.module(auto, self.log)
            self.assertTrue(module.station_power())
            self.assertEqual(auto.actions, ["供应站"])
            self.assertIn("未确认补给页", module.station_note)

    def test_pack_frame_size_and_focus_must_stay_stable_before_purchase(self):
        self.config.CheckBox_station_zero.value = True
        for change in ("size", "foreground", "cursor"):
            with self.subTest(change=change):
                auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER)
                auto.input_handler.navigation_context.return_value = (11, (42, 42))

                def capture(auto=auto, change=change):
                    if auto.count == 3:
                        if change == "size":
                            auto.scale_x = auto.scale_y = .5
                        elif change == "foreground":
                            auto.input_handler.navigation_context.return_value = (12, (42, 42))
                        else:
                            auto.input_handler.navigation_context.return_value = (11, (42, 41))
                    return Frames.take_screenshot(auto)

                auto.take_screenshot = capture
                with self.assertRaises(ConfirmationInterrupted):
                    self.module(auto, self.log).station_power()
                self.assertEqual(auto.verified, ["供应站", daily_pack.PACK])

    def test_uncertain_pack_delivery_neither_retries_nor_returns_home(self):
        self.config.CheckBox_station_zero.value = True
        auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER)

        def uncertain(name, *args, **kwargs):
            sent = Frames.click_element(auto, name, *args, **kwargs)
            if name == "购买":
                raise DeliveryUncertain()
            return sent

        auto.click_element = uncertain
        module = self.module(auto, self.log)
        module.friends_power = Mock(return_value=True)
        with self.assertRaises(DeliveryUncertain):
            module.run()
        self.assertTrue(module.halt_queue)
        self.assertIn("可能已提交", module.report_detail)
        self.assertNotIn("未购买", module.report_detail)
        self.assertEqual(auto.actions, ["回主页", "回主页", "供应站", daily_pack.PACK, "购买"])

    @staticmethod
    def _pc_price_frame(labels, left, top, width, height, price_rows):
        auto = Frames(labels)
        auto.take_screenshot()
        auto.first_screenshot = np.zeros_like(Frames.first_screenshot)
        ring = auto.first_screenshot[top:top+height, left:left+width]
        ring[:] = 255
        ring[2:-2, 2:-2] = 0
        readings = iter(price_rows)

        def read(*, image, is_log):
            auto.ocr_result = [[text, confidence, [[x-7, y-7], [x+7, y+7]]]
                               for text, confidence, x, y in next(readings)]

        auto.perform_ocr = read
        return auto

    def test_pc_zero_card_requires_one_digit_and_two_unaltered_ocr_results(self):
        for digit, confidence, extra in (("0", 1, False), ("O", 1, False), ("0", .85, False),
                                         ("0", 1, True), ("9", 1, False)):
            auto = self._pc_price_frame(((daily_pack.PACK, 366, 654),), 383, 701, 25, 23,
                                        [[("0", 1, 344, 77)], [(digit, confidence, 245, 77)]])
            if extra:
                auto.first_screenshot[705:720, 422:425] = 255
            self.assertEqual(daily_pack.zero_card(auto, []), digit == "0" and confidence == 1 and not extra)

    def test_pc_title_uses_its_own_native_box_after_both_amount_reads(self):
        auto = self._pc_price_frame(((daily_pack.PACK, 366, 654),), 383, 701, 25, 23,
                                    [[("0", .98, 344, 77)], [("0", .98, 245, 77)]])
        auto.read_text_from_crop = Mock(wraps=auto.read_text_from_crop)
        self.assertTrue(daily_pack.zero_card(auto, []))
        auto.read_text_from_crop.assert_called_once_with(crop=daily_pack.crop(daily_pack.CARD_TITLE), is_log=False)
        self.assertFalse(daily_pack.zero_card(auto, [["O", .99, None]]))

    def test_leading_digit_in_original_image_blocks_a_misread_zero_before_ocr(self):
        card = self._pc_price_frame(((daily_pack.PACK, 366, 654),), 383, 701, 25, 23, [])
        card.first_screenshot[701:723, 372:375] = 255
        self.assertFalse(daily_pack.zero_card(card, []))
        dialog = self._pc_price_frame(self.PC_DETAIL, 1226, 766, 19, 17, [])
        dialog.first_screenshot[766:783, 1215:1218] = 255
        offer, reason = daily_pack.read_offer(dialog)
        self.assertIsNone(offer)
        self.assertIn("金额区", reason)

    def test_pc_zero_offer_rejects_changed_price_limits_and_unknown_digits(self):
        for digit, limit, extra in (("0", "1/1", False), ("O", "1/1", False), ("0", "0/1", False),
                                    ("0", "1/1", True), ("1", "1/1", False)):
            labels = ((daily_pack.PACK, 1282, 378), ("立即获得", 1239, 446),
                      ("今日限购：" + limit, 681, 764), ("购买", 1342, 772))
            auto = self._pc_price_frame(labels, 1226, 766, 19, 17, [
                [("0", 1, 132, 122)], [(digit, 1, 154, 147), ("购买", 1, 368, 141)]])
            if extra:
                auto.first_screenshot[770:778, 1261:1264] = 255
            offer, reason = daily_pack.read_offer(auto)
            self.assertEqual(offer is not None, digit == "0" and limit == "1/1" and not extra, reason)
            self.assertFalse(auto.actions)

    def test_pc_cart_plus_is_allowed_only_inside_cart_and_cannot_replace_zero(self):
        zero = [("0", .97, 132, 122)]
        combined = [("0", .97, 154, 147), ("购买", 1, 368, 141)]
        title, grant, limit, cart, buy = self.PC_DETAIL
        for mark, price, valid in (
            (cart, zero, True), (("+", 1180, 773), zero, False), (("+", 1142, 773), zero, False),
            (("+", 1135, 760), zero, False), (("0", 1135, 773), zero, False), (("+0", 1135, 773), zero, False),
            (cart, [], False), (cart, [("0", .89, 132, 122)], False), (cart, [("O", .99, 132, 122)], False),
            (cart, [("60", 1, 132, 122)], False), (cart, zero + [("0", 1, 160, 122)], False),
        ):
            with self.subTest(mark=mark, price=price):
                labels = title, grant, limit, mark, buy
                auto = self._pc_price_frame(labels, 1226, 766, 19, 17, [price, combined])
                offer, reason = daily_pack.read_offer(auto)
                self.assertEqual(offer is not None, valid, reason)
        for extra in (cart, ("购买", 1350, 773), ("60", 1235, 774), ("0", 1235, 774)):
            auto = self._pc_price_frame((*self.PC_DETAIL, extra), 1226, 766, 19, 17, [zero, combined])
            self.assertIsNone(daily_pack.read_offer(auto)[0])

    def test_pc_cart_in_dialog_only_still_checks_original_payment_row(self):
        for extra in ((), (("60", 1225, 773),), (("+", 1169, 773),), (("购买", 1342, 772),)):
            auto = self._pc_price_frame(self.PC_DETAIL, 1226, 766, 19, 17, [
                [("0", 1, 132, 122)], [("0", 1, 154, 147), ("购买", 1, 368, 141)]])
            dialog = auto.read_text_from_crop(crop=daily_pack.crop(daily_pack.DIALOG))
            auto.frame = self.PC_DETAIL[2], self.PC_DETAIL[-1], *extra
            payment = auto.read_text_from_crop(crop=daily_pack.crop(daily_pack.PAYMENT))
            auto.read_text_from_crop = Mock(side_effect=[dialog, payment])
            offer, reason = daily_pack.read_offer(auto)
            self.assertEqual(offer is not None, not extra, reason)

    def test_pc_detail_distinguishes_price_and_button_failures_without_logging_ocr(self):
        zero = [("0", .98, 132, 122)]
        buy = ("购买", .99, 368, 141)
        for rows, expected in (([[]], "独立价签"), ([[("0", .8999, 132, 122)]], "独立价签"),
                               ([zero, [buy]], "完整按钮"),
                               ([zero, [("0", .8999, 154, 147), buy]], "按钮上的零价"),
                               ([zero, [("60", 1, 154, 147), buy]], "按钮上的零价")):
            auto = self._pc_price_frame(self.PC_DETAIL, 1226, 766, 19, 17, rows)
            offer, reason = daily_pack.read_offer(auto)
            self.assertIsNone(offer)
            self.assertIn(expected, reason)
            self.assertNotIn("60", reason)
            self.assertFalse(auto.actions)

    def test_pc_limit_misread_as_zero_cannot_use_old_payment_layout(self):
        self.config.CheckBox_station_zero.value = True
        title, grant, _, _, buy = self.PC_DETAIL
        for header in ((title, grant), (title,), (self.OFFER[0], grant)):
            with self.subTest(header=header):
                wrong = (*header, ("0", 681, 764), buy)
                auto = Frames(self.DIRECT, self.CARD, wrong, wrong)
                task = self.module(auto, self.log)
                self.assertFalse(task.station_power())
                self.assertIn("未购买", task.station_note)
                self.assertEqual(auto.actions, ["供应站", daily_pack.PACK])

    def test_zero_pack_rejects_conflicting_cards_before_opening_details(self):
        self.config.CheckBox_station_zero.value = True
        for card in (self.CARD[:-1], (*self.CARD, ("付费", 382, 750)), (*self.CARD, ("60", 176, 717)),
                     (*self.CARD, self.CARD[1]), (*self.CARD[:-1], ("0", 523, 720)),
                     (*self.CARD[:-1], ("60", 365, 721)), (*self.CARD[:-1], ("数据金0", 365, 721)),
                     (*self.CARD[:-1], ("0", 745, 720)), (*self.CARD[:-1], ("免费购买", 365, 721))):
            with self.subTest(card=card):
                auto = Frames(self.DIRECT, card, self.OFFER)
                self.assertTrue(self.module(auto, self.log).station_power())
                self.assertEqual(auto.actions, ["供应站"])

    def test_zero_pack_never_purchases_on_unknown_changed_or_ambiguous_dialog(self):
        self.config.CheckBox_station_zero.value = True
        title, contents, price, buy = self.OFFER
        for page in (
            (), self.POPUP, (price, buy), (title, buy), (title, price), (title, contents, ("0", 974, 525), buy),
            (("每周物资配给箱", 940, 377), price, buy), (self.CARD[1], price, buy),
            (title, price, ("购买", 1700, 990)), (title, price, ("确认购买", 1338, 771)),
            (*self.OFFER, price), (*self.OFFER, buy), (*self.OFFER, ("购买", 1242, 764)),
            (*self.OFFER, ("限时礼包", 1020, 360)), (*self.OFFER, ("支付", 1100, 469)),
            (*self.OFFER, ("原价60", 1280, 625)), (*self.OFFER, ("数据金", 873, 771)),
            (*self.OFFER, ("余额", 1075, 657)), (*self.OFFER, ("库存", 1075, 657)),
            (*self.OFFER, ("充", 978, 468), ("值", 1018, 468)),
            (title, ("0", 1150, 771), buy), (title, ("总价0", 1075, 771), buy),
            *((title, (text, 1075, 771), buy)
              for text in ("60", "10", "0.1", "0折", "0/1", "0元起", "充值后免费", "¥0", "O", "-0", "00")),
        ):
            with self.subTest(page=page):
                auto = Frames(self.DIRECT, self.CARD, self.OFFER, page, self.OFFER)
                self.assertFalse(self.module(auto, self.log).station_power())
                self.assertEqual(auto.actions, ["供应站", daily_pack.PACK])

    def test_zero_pack_stale_or_missing_confirmation_never_retries(self):
        self.config.CheckBox_station_zero.value = True
        for tail in (self.OFFER, None, (), ("购买失败",), self.CARD):
            auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER, tail)
            module = self.module(auto, self.log)
            module.friends_power = Mock(return_value=True)
            self.assertFalse(module.run())
            self.assertIn("结果未确认", module.report_detail)
            self.assertTrue(module.halt_queue)
            self.assertEqual(auto.actions, ["回主页", "回主页", "供应站", daily_pack.PACK, "购买"])

    def test_unsubmitted_pc_pack_returns_by_layer_only_after_two_fresh_frames(self):
        self.config.CheckBox_station_zero.value = True
        detail, listing = self.PC_DETAIL, self.PC_LIST
        for tail, actions, halt in (
            ((detail, detail, detail, listing, listing, listing, self.HOME), ["esc", (1672, 46)], False),
            ((listing, listing, self.HOME), [(1672, 46)], False),
            ((detail, (), listing, self.HOME), [], False),
            ((detail, detail), ["esc"], True),
            ((listing, listing), [(1672, 46)], True),
            ((self.POPUP,), [], True), (((*detail, ("确认支付", 976, 611)),), [], True),
            (((*listing, ("购买", 1342, 772)),), [], True), ((listing[:-1],), [], True),
            ((self.CARD,), [], True), (((),), [], True),
        ):
            with self.subTest(tail=tail):
                auto = StationFrames(self.DIRECT, self.CARD, detail, *tail)
                task = self.module(auto, self.log)
                task.friends_power = Mock(return_value=True)
                self.assertFalse(task.run())
                self.assertEqual(task.halt_queue, halt)
                self.assertIn("未购买", task.report_detail)
                self.assertEqual(auto.actions, ["回主页", "回主页", "供应站", daily_pack.PACK, *actions])
                self.assertEqual(auto.verified, ["供应站", daily_pack.PACK, *[a for a in actions if a != "esc"]])

    def test_pack_return_aborts_on_missing_frame_movement_or_deadline(self):
        auto = StationFrames(self.PC_DETAIL, None)
        with self.assertRaises(CaptureError):
            auto.back_to_home(route=self.pack_return())
        self.assertFalse(auto.actions)
        with raw_ocr():
            for scene in (self.PC_DETAIL, self.PC_LIST):
                auto = StationFrames(scene)
                route = self.pack_return()
                auto.take_screenshot()
                route.update(auto, float("inf"))
                route.update(auto, 0)
                route.update(auto, float("inf"))
                auto._input_at_capture += 1
                with self.assertRaises(InputChanged):
                    route.update(auto, float("inf"))
                self.assertFalse(auto.actions)
            auto = StationFrames(self.PC_LIST)
            auto.icon = ((1510, 26), (1550, 67))
            self.assertFalse(auto.back_to_home(route=self.pack_return()))
            self.assertFalse(auto.actions)

    def test_pack_return_rechecks_stop_before_escape_and_home(self):
        for scene in (self.PC_DETAIL, self.PC_LIST):
            auto = StationFrames(scene)
            auto.check_running.side_effect = InterruptedError()
            with self.assertRaises(InterruptedError):
                auto.back_to_home(route=self.pack_return())
            self.assertEqual(auto.count, 2)
            self.assertFalse(auto.actions)

    def test_custom_mail_and_pack_keep_separate_receipts_and_summary(self):
        self.config.CheckBox_mail.value = self.config.CheckBox_station_zero.value = True
        for confirmed in (True, False):
            tail = (self.POPUP, self.POPUP, self.CARD) if confirmed else (None,)
            auto = Frames(self.HOME, self.MAIL, self.MAIL, self.POPUP, self.POPUP, self.MAIL,
                          self.HOME, ("好友", "一键收赠"), ("感知",), self.DIRECT, self.CARD,
                          self.OFFER, self.OFFER, *tail)
            module = self.module(auto, self.log)
            self.assertIs(module.run(), confirmed)
            self.assertIn("邮件领取后见到道具提示", module.report_detail)
            self.assertIn("0 元配给箱购买", module.report_detail)
            self.assertIn("已点好友收赠", module.report_detail)
            self.assertEqual(auto.actions.count(task_receipt.CLOSE_TEXT), 1 + int(confirmed))
            self.assertEqual(auto.actions.count("购买"), 1)
            self.assertEqual(auto.actions.count("批量领取"), 1)
            if not confirmed:
                self.assertEqual(auto.actions[-1], "购买")
                self.assertIn("结果未确认", module.report_detail)

    def test_supply_receipt_must_disappear_along_with_purchase_dialog(self):
        self.config.CheckBox_station_zero.value = True
        for stuck in ((*self.CARD, *self.OFFER), (*self.CARD, self.POPUP[1])):
            auto = Frames(self.DIRECT, self.CARD, self.OFFER, self.OFFER, self.POPUP, self.POPUP, stuck)
            module = self.module(auto, self.log)
            self.assertFalse(module.station_power())
            self.assertTrue(module.halt_queue)
            self.assertIn("未确认页面恢复", module.report_detail)
            self.assertEqual(auto.actions, ["供应站", daily_pack.PACK, "购买", task_receipt.CLOSE_TEXT])

    def test_normal_friends_and_fishing(self):
        auto = Frames(self.HOME, ("好友", "一键收赠"), ("感知",))
        self.assertTrue(self.module(auto, self.log).friends_power())
        self.assertEqual(auto.actions, [(330, 486), "一键收赠"])
        auto = Frames(self.BATTLE, ("特别派遣",), ("新星开拓",), ("开拓目标",), ("开拓任务", "一键领取"),
                      self.POPUP, self.POPUP, ("开拓任务",))
        self.assertTrue(self.module(auto, self.log).receive_fish_bait())
        self.assertEqual(auto.actions, [(1586, 493), "特别派遣", "新星开拓", "开拓目标", "一键领取", task_receipt.CLOSE_TEXT])
        self.assertEqual(auto.verified, auto.actions)

    def test_fishing_no_duplicate_or_generic_back_when_receipt_unconfirmed(self):
        claim = ("开拓任务", "一键领取")
        for suffix in ((claim,), (self.POPUP,), (self.POPUP, self.POPUP, claim),
                       (self.POPUP, self.POPUP, ("其他",)), (None,)):
            with self.subTest(suffix=suffix):
                auto = Frames(self.BATTLE, claim, *suffix)
                task = self.module(auto, self.log)
                self.assertFalse(task.receive_fish_bait())
                self.assertTrue(task.halt_queue)
                self.assertEqual(auto.actions.count("一键领取"), 1)
                self.assertLessEqual(auto.actions.count(task_receipt.CLOSE_TEXT), 1)
        for overlay in (("键领取",), self.POPUP):
            auto = Frames(self.BATTLE, ("开拓任务", *overlay))
            self.assertFalse(self.module(auto, self.log).receive_fish_bait())
            self.assertEqual(auto.actions, [(1586, 493)])
        auto = Frames(self.BATTLE, ("开拓任务",))
        self.assertTrue(self.module(auto, self.log).receive_fish_bait())
        self.assertEqual(auto.actions, [(1586, 493)])

    def test_fishing_requires_visible_lobby_and_unique_battle_entry(self):
        for scene in (None, (), (self.BATTLE[1],), ("主页", ("战斗准备", 1586, 493)),
                      (*self.BATTLE, ("战斗", 1600, 503)), (*self.BATTLE, ("购买", 1600, 503))):
            with self.subTest(scene=scene):
                auto = Frames(scene)
                task = self.module(auto, self.log)
                self.assertFalse(task.receive_fish_bait())
                self.assertFalse(auto.actions)
                self.assertLessEqual(auto.count, 6)
                self.assertEqual(task.halt_queue, not scene or "主页" not in scene)
        auto = Frames(self.BATTLE)
        auto.click_element_with_pos = Mock(side_effect=DeliveryUncertain())
        with self.assertRaises(DeliveryUncertain):
            self.module(auto, self.log).receive_fish_bait()
        auto.click_element_with_pos.assert_called_once()

    def test_fishing_timeout_and_station_failure_both_survive_in_report(self):
        self.config.CheckBox_fish_bait.value = self.config.CheckBox_station_zero.value = True
        auto = StationFrames(*([self.BATTLE] * 30), self.DIRECT, self.CARD, self.PC_DETAIL, self.PC_LIST)
        task = self.module(auto, self.log)
        task.friends_power = Mock(return_value=True)
        self.assertFalse(task.run())
        self.assertTrue(task.halt_queue)
        self.assertIn("鱼饵已点战斗", task.report_detail)
        self.assertIn("未购买", task.report_detail)
        self.assertEqual(auto.actions.count((1586, 493)), 1)
        self.assertEqual(auto.actions.count((1672, 46)), 1)

    def test_pc_piece_capacity_and_named_receipt_are_distinct(self):
        base = ("主页", "基地")
        buttons = (("信源断片", 182, 312), ("一键收取", 1437, 761), ("取消", 502, 764))
        full = (*buttons, ("当前持有200/200", 303, 421))
        auto = Frames(base, full, ("退出",), self.HOME)
        self.assertTrue(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "取消", "退出"])
        room = (*buttons, ("当前持有199/200", 303, 421))
        receipt = (("获得信源断片", 943, 265), ("谢谢芙提雅", 960, 831))
        auto = Frames(base, room, receipt[1:], receipt, ("退出",), self.HOME)
        self.assertTrue(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "一键收取", "谢谢芙提雅", "退出"])
        self.assertEqual(auto.count, 6)

    def test_pc_base_waits_for_loading_without_repeating_actions(self):
        room = (("Enter", 58, 1057),)
        page = (("退出", 1651, 44), ("剩余", 1589, 1047))
        full = (("信源断片", 182, 312), ("一键收取", 1437, 761), ("取消", 502, 764),
                ("当前持有200/200", 303, 421))
        auto = Frames(("主页", "基地"), room, room, page, full, page, page, self.HOME)
        self.assertTrue(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "esc", "剩余", "取消", "退出"])
        self.assertGreaterEqual(auto.check_running.call_count, 45)

    def test_base_can_only_wait_for_blank_frames_during_known_transitions(self):
        auto = Frames(("主页", "基地"), (), ("一键收取",), ("已经达到上限",), ("退出",), self.HOME)
        capture = auto.take_screenshot
        quiet = []

        def loading():
            quiet.append(quiet_blank_active.get())
            if len(quiet) in (3, 4, 8):
                raise CaptureError(WindowStatus.BLANK)
            return capture()

        auto.take_screenshot = loading
        self.assertTrue(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "一键收取", "退出"])
        self.assertEqual(quiet, [False, True, True, True, True, False, False, True, True])
        self.assertFalse(quiet_blank_active.get())

    def test_base_loading_errors_and_timeout_stop_without_more_input(self):
        home = ("主页", "基地")
        for status in (WindowStatus.DENIED, WindowStatus.MINIMIZED, WindowStatus.MISSING,
                       WindowStatus.RESIZED, WindowStatus.FAILED, WindowStatus.BLANK):
            with self.subTest(status=status):
                auto = Frames(home)
                capture = auto.take_screenshot

                def failing(status=status, capture=capture, auto=auto):
                    if not auto.count:
                        return capture()
                    raise CaptureError(status)

                auto.take_screenshot = Mock(side_effect=failing)
                with self.assertRaises(CaptureError) as ctx:
                    self.module(auto, self.log).receive_dormitory()
                self.assertIs(ctx.exception.status, status)
                self.assertEqual(auto.actions, ["基地"])
                self.assertEqual(auto.take_screenshot.call_count, 30 if status is WindowStatus.BLANK else 2)
                self.assertFalse(quiet_blank_active.get())
        auto = Frames(home)
        auto.take_screenshot = Mock(side_effect=CaptureError(WindowStatus.BLANK))
        with self.assertRaises(CaptureError):
            self.module(auto, self.log).receive_dormitory()
        auto.take_screenshot.assert_called_once()
        self.assertFalse(auto.actions)

    def test_dormitory_full_or_collected_and_exit_uses_new_frames(self):
        for message in ("谢谢", "已经达到上限"):
            with self.subTest(message=message):
                auto = Frames(("主页", "基地"), ("一键收取",), (message,), ("退出",), ("退出",), self.HOME)
                self.assertTrue(self.module(auto, self.log).receive_dormitory())
                self.assertEqual(auto.actions.count("一键收取"), 1)
                self.assertEqual(auto.actions.count("退出"), 1)
                self.assertEqual(auto.count, 6)

    def test_dormitory_rechecks_menu_only_before_press(self):
        home = ("主页", "基地")
        auto = Frames(home, self.HOME, home, ("一键收取",), ("已经达到上限",), ("退出",), self.HOME)
        auto.input_handler.navigation_context.return_value = (222, (0, 0))
        click = auto.click_element

        def moved(*args, **kwargs):
            if auto.count == 1:
                auto.input_handler.navigation_context.return_value = (222, (80, 50))
                raise StaleInput()
            return click(*args, **kwargs)

        auto.click_element = moved
        self.assertTrue(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "一键收取", "退出"])
        self.assertEqual(auto.count, 7)
        auto = Frames(home)
        auto.input_handler.navigation_context.return_value = (222, (0, 0))
        auto.click_element = Mock(side_effect=DeliveryUncertain())
        with self.assertRaises(DeliveryUncertain):
            self.module(auto, self.log).receive_dormitory()
        auto.click_element.assert_called_once()

    def test_stuck_dormitory_exit_and_repeated_navigation_are_bounded(self):
        auto = Frames(("主页", "基地"), ("一键收取",), ("已经达到上限",), ("退出",))
        self.assertFalse(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "一键收取", "退出"])
        self.assertEqual(auto.count, 30)
        auto = Frames(self.BATTLE, ("开拓目标",))
        self.assertFalse(self.module(auto, self.log).receive_fish_bait())
        self.assertEqual(auto.count, 30)
        self.assertEqual(auto.actions, [(1586, 493), "开拓目标"])
        self.assertIn("超时", str(self.log.error.call_args))

    def test_free_mode_ignores_all_saved_extras_and_only_visits_two_entries(self):
        for name in ("CheckBox_mail", "CheckBox_fish_bait", "CheckBox_dormitory", "CheckBox_redeem_code"):
            getattr(self.config, name).value = True
        self.config.import_codes.value = ["NEVER_USED"]
        auto = Frames(self.HOME, self.HOME, ("好友", "一键收赠"), ("感知",),
                      *self.STATION, ("补给", "每日物资配给箱", "购买", "免费领取"))
        module = self.free(auto, self.log)
        self.assertTrue(module.run())
        self.assertEqual(auto.actions, [(330, 486), "一键收赠", "回主页", (47, 448), "供应站", "回主页"])
        self.assertEqual(auto.pasted, [])
        self.assertIn("付费", module.report_detail)
        self.assertNotIn("NEVER_USED", module.report_detail)
        self.config.set.assert_not_called()

    def test_free_mode_requires_current_home_without_recovery_input(self):
        for initial in (None, ("奖励", "活动"), ("确认", "登录"), ("购买",)):
            with self.subTest(frame=initial):
                auto = Frames(initial)
                module = self.free(auto, self.log)
                self.assertFalse(module.run())
                self.assertIn("游戏主页", module.report_detail)
                self.assertEqual(auto.actions, [])
        auto = Frames(self.HOME, None)
        module = self.free(auto, self.log)
        self.assertFalse(module.run())
        self.assertEqual(auto.actions, [])
        self.assertIn("截图失败", module.report_detail)

    def test_recover_after_each_step_and_report_earlier_failure(self):
        self.config.CheckBox_mail.value = True
        auto = Frames()
        module = self.module(auto, self.log)
        module.receive_mail = Mock(side_effect=lambda: auto.actions.append("邮箱") or False)
        module.friends_power = Mock(side_effect=lambda: auto.actions.append("好友") or True)
        module.station_power = Mock(side_effect=lambda: auto.actions.append("供应站") or True)
        self.assertFalse(module.run())
        self.assertEqual(auto.actions, ["回主页", "邮箱", "回主页", "好友", "回主页", "供应站", "回主页"])

    def test_failed_recovery_or_cancellation_stops_next_step(self):
        auto = Frames()
        auto.back_to_home = Mock(side_effect=[True, TimeoutError("未能回主页")])
        module = self.module(auto, self.log)
        module.friends_power = Mock(return_value=False)
        module.station_power = Mock()
        with self.assertRaises(TimeoutError):
            module.run()
        module.station_power.assert_not_called()

        auto = Frames(None)
        module = self.module(auto, self.log)
        self.assertFalse(module.receive_dormitory())
        self.assertEqual(auto.actions, [])
        auto.take_screenshot = Mock(side_effect=RuntimeError("已停止"))
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            module.run()
        self.assertEqual(auto.actions, ["回主页"])


if __name__ == "__main__":
    unittest.main()
