"""Offline supply checks with simulated frames and no live config, clipboard or input."""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import ConfirmationInterrupted

SOURCE = Path(__file__).resolve().parents[1] / "app/modules/collect_supplies/collect_supplies.py"


class Frames:
    """Advance once per screenshot. Reuse the last frame to model a stuck interface."""

    scale_x = scale_y = 1

    def __init__(self, *frames):
        self.frames = frames
        self.count = 0
        self.actions = []
        self.pasted = []
        self.debug_targets = []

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
                if text in ("主页", "旧补给图标", "补给", "每日物资配给箱", "好友"):
                    continue
            box = None
            if isinstance(entry, tuple):
                cx, cy = x - crop[0] * 1920, y - crop[1] * 1080
                box = [[cx - 20, cy - 11], [cx + 20, cy + 11]]
            lines.append([text, 1, box])
        return lines

    def click_element(self, *args, **kwargs):
        return self.click_element_with_pos(self.find_element(*args, **kwargs))

    def click_element_with_pos(self, pos, **kwargs):
        if not pos:
            return False
        self.actions.append(pos)
        return True

    def type_string(self, value):
        self.pasted.append(value)

    def press_key(self, key):
        self.actions.append(key)


class FrameTimer:
    def __init__(self, seconds):
        self.remaining = seconds

    def start(self):
        return self

    def reached(self):
        self.remaining -= 1
        return self.remaining < 0


class DailySuppliesTests(unittest.TestCase):
    HOME = ("主页",)
    OLD_HOME = (*HOME, "旧补给图标")
    STATION = (OLD_HOME, ("补给", "供应站"))
    REDEEM = (HOME, ("游戏性设置",), ("前往兑换",), ("礼品兑换",), ("礼品兑换", "确定"))

    def setUp(self):
        self.log = Mock()
        self.config = SimpleNamespace(
            isLog=SimpleNamespace(value=True),
            CheckBox_mail=SimpleNamespace(value=False),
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
        self.free = supplies["FreeSuppliesModule"]
        self.normalize = supplies["normalize_codes"]
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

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
        for frames, actions in (
                ((("活动", "供应站"),), []),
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

    def test_normal_mail_friends_and_fishing(self):
        auto = Frames(self.HOME, ("批量领取",), ("获得道具",))
        self.assertTrue(self.module(auto, self.log).receive_mail())
        self.assertEqual(auto.actions, [(115, 468), "批量领取"])
        auto = Frames(self.HOME, ("好友", "一键收赠"), ("感知",))
        self.assertTrue(self.module(auto, self.log).friends_power())
        self.assertEqual(auto.actions, [(330, 486), "一键收赠"])
        auto = Frames(("主页", "战斗"), ("特别派遣",), ("新星开拓",), ("开拓目标",), ("开拓任务", "一键领取"))
        self.assertTrue(self.module(auto, self.log).receive_fish_bait())
        self.assertEqual(auto.actions, ["战斗", "特别派遣", "新星开拓", "开拓目标", "一键领取"])

    def test_dormitory_full_or_collected_and_exit_uses_new_frames(self):
        for message in ("谢谢", "已经达到上限"):
            with self.subTest(message=message):
                auto = Frames(("主页", "基地"), ("一键收取",), (message,), ("退出",), ("退出",), self.HOME)
                self.assertTrue(self.module(auto, self.log).receive_dormitory())
                self.assertEqual(auto.actions.count("一键收取"), 1)
                self.assertEqual(auto.actions.count("退出"), 1)
                self.assertEqual(auto.count, 6)

    def test_stuck_dormitory_exit_and_repeated_navigation_are_bounded(self):
        auto = Frames(("主页", "基地"), ("一键收取",), ("已经达到上限",), ("退出",))
        self.assertFalse(self.module(auto, self.log).receive_dormitory())
        self.assertEqual(auto.actions, ["基地", "一键收取", "退出"])
        self.assertEqual(auto.count, 30)
        auto = Frames(("主页", "战斗"), ("开拓目标",))
        self.assertFalse(self.module(auto, self.log).receive_fish_bait())
        self.assertEqual(auto.count, 30)
        self.assertEqual(auto.actions, ["战斗", "开拓目标"])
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
