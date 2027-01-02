"""Offline daily-task checks. No desktop, real config, or input driver is loaded."""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock, patch

from app.common.confirmation import (
    ConfirmationInterrupted,
    InputBusy,
    InputChanged,
    StaleInput,
)
from app.common.screen_labels import crop
from app.modules.use_power.abyss import BOARD, LOWER, read_map
from app.modules.use_power.abyss import HEADING as MAP_TITLE

ROOT = Path(__file__).resolve().parents[1]
TASK_HOME = {"buttons": ["任务"], "visible": ["主页"]}
DAILY_TAB = {"visible": ["日常"], "buttons": ["定期"]}
WEEKLY_PAGE = {"visible": ["定期"]}
ROUTINE = {"visible": [("常规行动", 391, 1024)]}
BATTLE = {"visible": ["主页", ("战斗", 1586, 493)]}
MENU = {"visible": [*BATTLE["visible"], ("常规行动", 1710, 561)]}
CARD = {"visible": [*ROUTINE["visible"], ("后勤获取", 960, 740), ("浴火之战", 959, 820)]}
HEADING = ("浴火之战", 132, 209)
FIRST_MAP = {"visible": [HEADING, ("普通", 610, 607), ("困难", 1024, 494),
                         ("恐惧", 1440, 608), ("噩梦", 1859, 494)]}
LAST_MAP = {"visible": [HEADING, ("恐惧", 57, 607), ("噩梦", 475, 495), ("深渊", 891, 607)]}
LOGISTICS_STAGE = (ROUTINE, CARD, CARD, LAST_MAP, LAST_MAP)
QUICK_ENTRY = {"visible": [("深渊浴火之战", 1516, 117), ("速战", 1488, 1013)]}
INCOMPLETE = {"visible": [HEADING, ("选择小队", 120, 980), ("申请进度20/100", 460, 974), ("未完成", 948, 978)]}
QUICK_DIALOG = {"visible": [("快速作战", 960, 265), ("最大", 1282, 717), ("开始作战", 960, 834),
                            ("6", 906, 717), ("-240", 1010, 374)]}


class Frames:
    """One frame per capture, with independently visible labels and buttons."""

    scale_x = scale_y = 1

    def __init__(self, *frames):
        self.frames = iter(frames)
        self.first_screenshot = None
        self.actions = []
        self.targets = []
        self.verified_scroll = Mock(return_value=True)
        self.input_handler = SimpleNamespace(navigation_context=Mock(return_value=None),
                                             last_input=lambda: self._input_at_capture)

    def take_screenshot(self):
        self.frame = next(self.frames)
        self._input_at_capture = (self.frame or {}).get('stamp', 1)
        self.last_crop = self.last_rows = None
        return True if self.frame is not None else None

    def back_to_home(self):
        self.actions.append("home")
        return True

    def is_home(self):
        return "主页" in self.frame.get("visible", [])

    def read_text_from_crop(self, crop=(0, 0, 1, 1), **kwargs):
        if "expiry" in self.frame:
            self.last_crop = crop
            self.last_rows = [[text, 1.0] for text in self.frame["expiry"]]
            return self.last_rows
        labels = []
        for label in self.frame.get("visible", []):
            if isinstance(label, tuple):
                text, x, y = label
            else:
                # 未指定位置的任务标签沿用旧的标题中心。坐标换算与真实 OCR 一致。
                text = label
                x, y = {"目标达成": (1060, 502), "一键领取": (125, 995)}.get(label, (1035, 263))
            if crop[0] <= x / 1920 <= crop[2] and crop[1] <= y / 1080 <= crop[3]:
                local_x, local_y = x - crop[0] * 1920, y - crop[1] * 1080
                labels.append([text, 1.0, [[local_x - 24, local_y - 12], [local_x + 24, local_y + 12]]])
        self.last_crop, self.last_rows = crop, labels
        return labels

    def _match(self, target, labels, include, crop):
        targets = [target] if isinstance(target, str) else target
        self.targets.extend(targets)
        for label in labels:
            if isinstance(label, tuple):
                label, x, y = label
                if not (crop[0] <= x / 1920 <= crop[2] and crop[1] <= y / 1080 <= crop[3]):
                    continue
            if any((t in label if include else t == label) for t in targets):
                return label
        return None

    def find_element(self, target, kind, include=True, crop=(0, 0, 1, 1), **kwargs):
        return self._match(target, self.frame.get("visible", []), include, crop)

    def click_element(self, target, kind, include=True, need_ocr=True, crop=(0, 0, 1, 1), **kwargs):
        if target in ("最大", "开始作战") and (need_ocr or include or not kwargs.get("deadline")
                                         or kwargs.get("action") != "verified_click"):
            raise AssertionError("速战必须复用已核对的原始文字框并检查输入和截止时间")
        labels = self.frame.get("buttons" if need_ocr else "expiry", [])
        if not need_ocr and kwargs.get("action") == "verified_click":
            if self.last_crop != crop:
                raise AssertionError("不能复用别处 OCR 结果")
            labels = [row[0] for row in self.last_rows]
        label = self._match(target, labels, include, crop)
        if label:
            self.actions.append(label)
        return bool(label)

    def click_element_with_pos(self, pos, **kwargs):
        if (pos == (910, 35)
                and (kwargs.get("action") != "verified_click" or not kwargs.get("deadline"))):
            raise AssertionError("后勤坐标操作必须核对输入和截止时间")
        self.actions.append(pos)
        return True

    def press_key(self, key):
        self.actions.append(key)

    def verified_escape(self, deadline):
        if not deadline or self._input_at_capture is None:
            raise AssertionError("返回键必须核对当前帧和截止时间")
        self.press_key("esc")
        return True


class DailyTasksTests(unittest.TestCase):
    STAGE = LOGISTICS_STAGE
    START: ClassVar = QUICK_ENTRY
    DIALOG = QUICK_DIALOG

    def setUp(self):
        self.log = Mock()
        self.config = SimpleNamespace(
            isLog=SimpleNamespace(value=False),
            ComboBox_power_usage=SimpleNamespace(value=1),
            CheckBox_is_use_power=SimpleNamespace(value=False),
            ComboBox_power_day=SimpleNamespace(value=-1),
        )
        timer = Mock()
        self.timeout = timer.return_value.start.return_value.reached
        self.timeout.return_value = False
        stubs = {
            "app.common.config": SimpleNamespace(config=self.config),
            "app.modules.automation.timer": SimpleNamespace(Timer=timer),
        }
        idle = patch("app.common.confirmation.wait_for_idle", return_value=1)
        self.idle = idle.start()
        self.addCleanup(idle.stop)
        with patch.dict(sys.modules, stubs):
            power = runpy.run_path(str(ROOT / "app/modules/use_power/use_power.py"))
            reward = runpy.run_path(str(ROOT / "app/modules/get_reward/get_reward.py"))
        self.power = power["UsePowerModule"]
        self.reason = power["power_skip_reason"]
        self.reward = reward["GetRewardModule"]
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def assert_power_skipped(self):
        auto = Mock()
        reason = self.reason()
        self.assertTrue(reason)
        self.assertIsNone(self.power(auto, self.log).run())
        self.log.info.assert_called_with(reason)
        self.assertEqual(auto.mock_calls, [])

    def test_activity_and_bad_modes_never_touch_the_game_even_with_medicine_enabled(self):
        self.config.CheckBox_is_use_power.value = True
        self.config.ComboBox_power_day.value = 0
        for mode in (0, -1, 3, None, "1", True, 1.0, 2.0, "event_logistics"):
            with self.subTest(mode=mode):
                self.config.ComboBox_power_usage.value = mode
                self.assert_power_skipped()

    def test_malformed_medicine_option_or_invalid_days_skip_before_input(self):
        for value in (None, 0, 1, "true"):
            with self.subTest(enabled=value):
                self.config.CheckBox_is_use_power.value = value
                self.assert_power_skipped()
        self.config.CheckBox_is_use_power.value = True
        for day in (-1, 6, None, True, 0.0, "0"):
            with self.subTest(day=day):
                self.config.ComboBox_power_day.value = day
                self.assert_power_skipped()

    def test_logistics_does_not_collect_activity_rewards(self):
        auto = Frames(
            *self.STAGE, self.START, self.DIALOG, self.DIALOG,
            {"buttons": ["完成"]}, {"buttons": ["接收"]}, {"buttons": ["接收活动奖励"]}, self.START,
            {}, INCOMPLETE, INCOMPLETE,
        )
        self.assertEqual(self.reason(), "")
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, [
            "home", "浴火之战", "深渊", "速战", "最大", "开始作战", "完成", "接收", "esc", "home",
        ])
        self.assertNotIn("任务", auto.targets)
        self.assertNotIn("领取", auto.targets)
        self.log.error.assert_not_called()

    def test_expiration_requires_a_full_day_or_clock_label(self):
        module = self.power(Mock(), self.log)
        module.day_num = 3
        for label in ("11天", "13天", "4天", "11天01:00:00", "30:00:00", "5:99:99", "时间：", ":"):
            with self.subTest(label=label):
                self.assertIsNone(module._expiration_label([[label]]))
        self.assertEqual(module._expiration_label([["3天"], ["2天"]]), "2天")
        self.assertEqual(module._expiration_label([["1天"], ["05：54：13"]]), "05：54：13")

    def test_medicine_uses_exact_label_and_waits_for_receipt(self):
        self.config.CheckBox_is_use_power.value = True
        self.config.ComboBox_power_day.value = 0
        confirm = {"visible": ["恢复感知", ("数据金", 1300, 40)], "buttons": ["确定"]}
        auto = Frames(
            {"visible": ["恢复感知"], "expiry": ["11天", "1天"]}, confirm, confirm,
            {"visible": ["获得道具"]}, {"visible": ["恢复感知"], "expiry": ["11天"]},
        )
        module = self.power(auto, self.log)
        module.by_routine_logistics = Mock(return_value=True)
        self.assertTrue(module.run())
        self.assertEqual(auto.actions, ["home", "1天", "确定", "esc", "home", "home"])
        module.by_routine_logistics.assert_called_once()

    def test_medicine_rejects_payment_prompts_ambiguous_confirm_or_lost_dialog(self):
        self.config.CheckBox_is_use_power.value = True
        self.config.ComboBox_power_day.value = 0
        for visible, button in (
                (["恢复感知", "购买", "数据金"], "确定购买"),
                (["恢复感知", ("购买", 740, 480)], "确定"),
                (["恢复感知", ("使用比特金", 1250, 586)], "确定"),
                (["恢复感知", "支付"], "确定"),
                (["恢复感知"], "确定购买"),
                (["恢复感知"], "确定使用"),
                (["获得道具"], "确定"),
                (["购买并恢复感知"], "确定"),
                ([], "确定")):
            with self.subTest(visible=visible, button=button):
                auto = Frames({"visible": ["恢复感知"], "expiry": ["1天"]},
                              {"visible": visible, "buttons": [button]})
                module = self.power(auto, self.log)
                module.by_routine_logistics = Mock()
                self.assertFalse(module.run())
                self.assertEqual(auto.actions, ["home", "1天"])
                module.by_routine_logistics.assert_not_called()

    def test_medicine_never_selects_an_expiry_in_a_purchase_window(self):
        self.config.CheckBox_is_use_power.value = True
        self.config.ComboBox_power_day.value = 0
        auto = Frames({"visible": ["主页"]}, {"visible": ["恢复感知", "充值"], "expiry": ["1天"]})
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (910, 35)])

    def test_uncertain_medicine_result_stops_before_logistics(self):
        self.config.CheckBox_is_use_power.value = True
        self.config.ComboBox_power_day.value = 0
        self.timeout.side_effect = [False, False, False, True]
        auto = Frames(
            {"visible": ["恢复感知"], "expiry": ["1天"]},
            {"visible": ["恢复感知"], "buttons": ["确定"]},
            {"visible": ["恢复感知"], "buttons": ["确定"]},
        )
        module = self.power(auto, self.log)
        module.by_routine_logistics = Mock()
        self.assertFalse(module.run())
        self.assertEqual(auto.actions, ["home", "1天", "确定"])
        self.log.error.assert_called_once_with("检查体力超时")
        module.by_routine_logistics.assert_not_called()

    def test_repeated_battle_button_cannot_bypass_timeout(self):
        self.timeout.side_effect = [False, False, True]
        auto = Frames(BATTLE, BATTLE)
        module = self.power(auto, self.log)
        self.assertFalse(module.run())
        self.assertEqual(auto.actions, ["home", (1586, 493)])
        self.assertIn("已点「战斗」", module.report_detail)
        self.log.error.assert_called_once_with("等待常规行动入口超时")

    def test_battle_and_menu_click_once_through_lag_and_visible_home_anchors(self):
        auto = Frames(BATTLE, BATTLE, {}, MENU, MENU, {}, *self.STAGE, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1586, 493), (1710, 561), "浴火之战", "深渊", "esc", "home"])
        self.idle.assert_called_once_with(auto, timeout=3, quiet=.5)

    def test_open_menu_with_visible_lobby_does_not_toggle_battle(self):
        auto = Frames(MENU, MENU, *self.STAGE, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1710, 561), "浴火之战", "深渊", "esc", "home"])

    def test_entrance_rejects_wrong_pages_duplicate_controls_and_outside_text(self):
        self.timeout.side_effect = [False] * 5 + [True]
        auto = Frames({"visible": [("战斗", 1586, 493)]}, {"visible": [("常规行动", 1710, 561)]},
                      {"visible": ["主页", ("活动战斗", 1586, 493)]},
                      {"visible": ["主页", ("战斗", 1586, 493), ("战斗", 1612, 493)]},
                      {"visible": ["主页", ("战斗", 1586, 531)]})
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home"])

    def test_entrance_input_change_and_capture_loss_abort_before_any_further_click(self):
        for frames, message, sent in (((dict(BATTLE, stamp=2),), "大厅", []),
                                      ((BATTLE, {}, dict(MENU, stamp=2)), "右侧", [(1586, 493)]),
                                      ((BATTLE, MENU, {}, dict(ROUTINE, stamp=2)), "底部",
                                       [(1586, 493), (1710, 561)])):
            auto = Frames(*frames)
            module = self.power(auto, self.log)
            with self.assertRaises(InputChanged):
                module.run()
            self.assertIn(message, module.report_detail)
            self.assertEqual(auto.actions, ["home", *sent])
        auto = Frames(BATTLE, None)
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1586, 493)])
        self.idle.side_effect = InputBusy()
        auto = Frames()
        with self.assertRaises(InputBusy):
            self.power(auto, self.log).run()
        self.assertEqual(auto.actions, ["home"])

    def test_stale_navigation_without_pointer_change_rechecks_new_frame_before_click(self):
        shifted = {"visible": ["主页", ("战斗", 1610, 500)], "stamp": 2}
        auto = Frames(BATTLE, {"stamp": 2}, shifted, MENU, *self.STAGE, {"visible": ["恢复感知"]})
        auto.input_handler.navigation_context.return_value = (10, (10, 10))
        self.idle.side_effect = [1, 2]
        original = auto.click_element_with_pos

        def reject_old_frame(point, **kwargs):
            if point == (1586, 493):
                raise StaleInput()
            return original(point, **kwargs)

        auto.click_element_with_pos = reject_old_frame
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1610, 500), (1710, 561), "浴火之战", "深渊", "esc", "home"])
        self.assertEqual(self.idle.call_count, 2)

    def test_continued_interference_cursor_motion_and_changed_foreground_stop_navigation(self):
        context = (10, (10, 10))
        for changed in (None, context, (15, (10, 10)), (10, (20, 20))):
            with self.subTest(changed=changed):
                self.idle.side_effect = [1, 2]
                auto = Frames(dict(BATTLE, stamp=2), dict(BATTLE, stamp=3))
                auto.input_handler.navigation_context.side_effect = [context, changed] + [context] * 8
                with self.assertRaises(InputChanged):
                    self.power(auto, self.log).run()
                self.assertEqual(auto.actions, ["home"])

    def test_stationary_after_movement_rechecks_new_lobby_and_never_reopens_routine(self):
        # 从旧大厅坐标移开，过渡页不能点击。进入常规行动后再次移动只影响页签核对。
        shifted = {"visible": ["主页", ("战斗", 1610, 500)], "stamp": 2}
        auto = Frames(BATTLE, {"stamp": 2}, shifted, MENU, ROUTINE, dict(ROUTINE, stamp=3),
                      *self.STAGE[1:], {"visible": ["恢复感知"]})
        auto.input_handler.navigation_context.return_value = (10, (10, 10))
        self.idle.side_effect = [1, 2, 3]
        original = auto.click_element_with_pos

        def move(point, **kwargs):
            if point == (1586, 493):
                auto.input_handler.navigation_context.return_value = (10, (11, 20))
                raise StaleInput()
            if point == (1710, 561):
                auto.input_handler.navigation_context.return_value = (10, (30, 50))
            return original(point, **kwargs)

        auto.click_element_with_pos = move
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1610, 500), (1710, 561), "浴火之战", "深渊", "esc", "home"])
        self.assertEqual(self.idle.call_count, 3)
        for call in self.idle.call_args_list[1:]:
            self.assertEqual(call.kwargs, {"timeout": 5, "quiet": .6, "foreground": 10})

    def test_interruption_before_menu_click_reports_target(self):
        auto = Frames(BATTLE, MENU)
        auto.click_element_with_pos = Mock(side_effect=[True, InputChanged()])
        module = self.power(auto, self.log)
        with self.assertRaises(InputChanged):
            module.run()
        self.assertIn("未能点击「常规行动」", module.report_detail)
        for call in auto.click_element_with_pos.call_args_list:
            self.assertEqual(call.kwargs["action"], "verified_click")
            self.assertTrue(call.kwargs["deadline"])

    def test_navigation_cannot_renew_twice_or_reset_a_lost_foreground(self):
        context = (10, (10, 10))
        auto = Frames(BATTLE, BATTLE, MENU)
        auto.input_handler.navigation_context.return_value = context
        auto.click_element_with_pos = Mock(side_effect=[StaleInput(), True, StaleInput()])
        with self.assertRaises(StaleInput):
            self.power(auto, self.log).run()
        self.assertEqual(self.idle.call_count, 2)
        auto = Frames(BATTLE, MENU)
        auto.input_handler.navigation_context.side_effect = [context, context, None]
        with self.assertRaises(InputChanged):
            self.power(auto, self.log).run()
        self.assertEqual(auto.actions, ["home", (1586, 493)])

    def test_missing_stage_stops_after_six_scrolls(self):
        auto = Frames(*([ROUTINE] * 15))
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.verified_scroll.call_count, 6)
        self.assertEqual(auto.actions, ["home"])
        self.log.error.assert_called_once()

    def test_logistics_scrolls_once_per_stable_page_then_uses_verified_lower_row(self):
        auto = Frames(ROUTINE, ROUTINE, ROUTINE, CARD, CARD, {}, FIRST_MAP, FIRST_MAP,
                      {}, LAST_MAP, {}, LAST_MAP, LAST_MAP, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战", "深渊", "esc", "home"])
        self.assertEqual([c.args for c in auto.verified_scroll.call_args_list],
                         [(1280, 720, -6000), (1280, 720, -8500)])

    def test_other_logistics_card_does_not_hide_the_standard_card(self):
        adjacent = {"visible": [*CARD["visible"], ("活动后勤获取", 1418, 740)]}
        game = Frames(ROUTINE, adjacent, adjacent, LAST_MAP, LAST_MAP, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(game, self.log).run())
        self.assertEqual(game.actions, ["home", "浴火之战", "深渊", "esc", "home"])
        for extra in (("特殊后勤获取", 964, 740), ("浴火之战", 1418, 820),
                      ("活动后勤获取", 965, 740), ("活动后勤获取", 1418, 815),
                      ("活动", 1418, 740), ("购买", 1418, 740)):
            ambiguous = {"visible": [*CARD["visible"], extra]}
            game = Frames(ROUTINE, *([ambiguous] * 10))
            self.assertFalse(self.power(game, self.log).run())
            self.assertEqual(game.actions, ["home"])
            game.verified_scroll.assert_not_called()

    def test_wrong_page_or_unstable_map_never_selects_a_difficulty(self):
        before = LAST_MAP["visible"][:-1]
        for labels in ([], LAST_MAP["visible"][1:], [*before, ("深渊活动", 891, 607)],
                       [*before, ("深渊", 891, 495)], [*before, ("深渊", 1032, 607)],
                       [*LAST_MAP["visible"], ("深渊", 1310, 607)],
                       [*LAST_MAP["visible"], ("限时活动", 710, 509)],
                       [*LAST_MAP["visible"], ("兑换", 1140, 666)]):
            with self.subTest(labels=labels):
                auto = Frames(ROUTINE, CARD, CARD, *([{"visible": labels}] * 10))
                module = self.power(auto, self.log)
                self.assertFalse(module.run())
                self.assertIn("深渊", module.report_detail)
                self.assertEqual(auto.actions, ["home", "浴火之战"])
                auto.verified_scroll.assert_not_called()
        moving = {"visible": [HEADING, ("噩梦", 552, 495), ("深渊", 968, 607)]}
        auto = Frames(*self.STAGE[:-1], moving, None)
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战"])
        auto.verified_scroll.assert_not_called()

    def test_two_map_crops_must_agree_about_a_unique_high_confidence_abyss(self):
        title = [["浴火之战", .99, [[30, 35], [234, 93]]]]
        nightmare = ["噩梦", .999, [[436, 100], [514, 143]]]
        wide = ["深渊", .9998, [[854, 211], [928, 257]]]
        lower = ["深渊", .9999, [[852, 30], [930, 72]]]
        for broad, narrow in (([nightmare], [lower]), ([nightmare, wide], []),
                              ([nightmare, wide], [lower, lower]), ([nightmare, wide, wide], [lower]),
                              ([nightmare, wide], [["深渊", .89, lower[2]]]),
                              ([nightmare, wide], [["深渊", 1, [[896, 30], [974, 72]]]]),
                              ([nightmare, wide], [["深渊", 1, [[852, 30], [930, 120]]]]),
                              ([nightmare, wide], [["深渊", float("nan"), lower[2]]])):
            with self.subTest(broad=broad, narrow=narrow):
                auto = Frames()
                results = {crop(MAP_TITLE): title, crop(BOARD): broad, crop(LOWER): narrow}
                auto.read_text_from_crop = lambda crop, rows=results, **_: rows[crop]
                self.assertIsNone(read_map(auto))

    def test_input_between_checks_invalidates_both_scroll_and_stage_click(self):
        for page in (FIRST_MAP, LAST_MAP):
            with self.subTest(page=page):
                auto = Frames(ROUTINE, CARD, CARD, page, {**page, "stamp": 2})
                module = self.power(auto, self.log)
                with self.assertRaises(ConfirmationInterrupted):
                    module.run()
                self.assertIn("中断", module.report_detail)
                self.assertEqual(auto.actions, ["home", "浴火之战"])
                auto.verified_scroll.assert_not_called()

    def test_no_more_than_two_scrolls_on_stuck_map(self):
        auto = Frames(ROUTINE, CARD, CARD, *([FIRST_MAP] * 6))
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.verified_scroll.call_count, 2)
        self.assertEqual(auto.actions, ["home", "浴火之战"])

    def test_missing_home_tab_or_category_never_starts_stage(self):
        auto = Frames()
        auto.back_to_home = Mock(return_value=False)
        self.assertFalse(self.power(auto, self.log).run())
        auto.verified_scroll.assert_not_called()
        for labels in ([], CARD["visible"][1:], [*ROUTINE["visible"], ("浴火之战", 960, 820)],
                       [*ROUTINE["visible"], ("后勤获取", 1400, 740), ("浴火之战", 960, 820)]):
            with self.subTest(labels=labels):
                auto = Frames(ROUTINE, *([{"visible": labels}] * 10))
                self.assertFalse(self.power(auto, self.log).run())
                auto.verified_scroll.assert_not_called()
                self.assertEqual(auto.actions, ["home"])

    def test_interrupt_or_capture_loss_before_difficulty_cancels_all_followup(self):
        auto = Frames(ROUTINE, CARD, CARD, LAST_MAP, None)
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战"])
        auto = Frames(ROUTINE, CARD, CARD, FIRST_MAP, FIRST_MAP, LAST_MAP, LAST_MAP)
        auto.verified_scroll.return_value = False
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战"])

    def test_insufficient_power_dismisses_prompt_without_using_medicine(self):
        for stage in (self.STAGE, (*self.STAGE, self.START), (*self.STAGE, self.START, self.DIALOG)):
            with self.subTest(stage=stage):
                auto = Frames(*stage, {"visible": ["恢复感知"], "buttons": ["确定"], "expiry": ["1天"]},
                              {"buttons": ["接收"]}, {}, {})
                self.assertTrue(self.power(auto, self.log).run())
                self.assertEqual(auto.actions[-2:], ["esc", "home"])
                self.assertNotIn("接收", auto.targets)
                self.assertNotIn("确定", auto.actions)
        self.log.error.assert_not_called()

    def test_quick_battle_requires_exact_stage_and_action_names(self):
        for prefix, wrong in (
                ((), {"visible": ["活动行动"], "buttons": ["活动战斗", "限时行动"]}),
                (self.STAGE[:1], {"visible": [*CARD["visible"][:-1], ("限时浴火之战", 959, 820)]}),
                (self.STAGE[:3], {"visible": [*LAST_MAP["visible"][:-1], ("深渊活动", 891, 607)]}),
                (self.STAGE, {"buttons": ["购买速战"]}),
                ((*self.STAGE, self.START), {"visible": ["预览快速作战"]}),
                ((*self.STAGE, self.START, self.DIALOG, self.DIALOG), {"buttons": ["完成购买"]})):
            with self.subTest(wrong=wrong):
                frames = (*prefix, wrong)
                self.timeout.side_effect = [False] * len(frames) + [True]
                auto = Frames(*frames)
                auto.mouse_scroll = Mock()
                self.assertFalse(self.power(auto, self.log).run())
                for label in wrong.get("buttons", []):
                    self.assertNotIn(label, auto.actions)

    def test_existing_quick_battle_dialog_never_starts_or_completes_a_run(self):
        auto = Frames(*self.STAGE, self.DIALOG, self.DIALOG, {"buttons": ["完成"]}, {"buttons": ["接收"]}, {}, {})
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战", "深渊"])
        self.assertNotIn("接收", auto.targets)

    def test_finish_button_before_confirm_does_not_authorize_receiving(self):
        for stage in (self.STAGE, (*self.STAGE, self.START)):
            with self.subTest(stage=stage):
                self.timeout.side_effect = [False] * (len(stage) + 1) + [True]
                auto = Frames(*stage, {"buttons": ["完成", "接收"]})
                self.assertFalse(self.power(auto, self.log).run())
                self.assertNotIn("完成", auto.actions)
                self.assertNotIn("接收", auto.targets)

    def test_abyss_checks_count_against_cost_before_starting(self):
        for count, cost in (("6", "-40"), ("0", "-0"), ("六", "-240"), ("6", "240"), ("6", "-240金"),
                            ("6", "-2400"), ("1", ""), ("-1", "-40")):
            with self.subTest(count=count, cost=cost):
                wrong = {"visible": [*self.DIALOG["visible"][:3], (count, 906, 717), (cost, 1010, 374)]}
                auto = Frames(*self.STAGE, self.START, self.DIALOG, wrong)
                task = self.power(auto, self.log)
                self.assertFalse(task.run())
                self.assertNotIn("开始作战", auto.actions)
                self.assertIn("未能核对", task.report_detail)

    def test_abyss_report_retains_submitted_cost_on_lost_result(self):
        auto = Frames(*self.STAGE, self.START, self.DIALOG, self.DIALOG, None)
        task = self.power(auto, self.log)
        self.assertFalse(task.run())
        self.assertIn("窗口显示消耗 240 感知", task.report_detail)
        self.assertIn("截图失败", task.report_detail)
        self.assertNotIn("速战完成", task.report_detail)
        self.assertEqual(auto.actions.count("开始作战"), 1)

    def test_abyss_waits_for_empty_transition_without_reselecting_maximum(self):
        one = {"visible": [*self.DIALOG["visible"][:3], ("1", 906, 717), ("-40", 1010, 374)]}
        auto = Frames(*self.STAGE, self.START, one, {}, one, {"buttons": ["完成"]}, {}, {}, {}, INCOMPLETE, INCOMPLETE)
        task = self.power(auto, self.log)
        self.assertTrue(task.run())
        self.assertEqual(task._quick_cost, 40)
        self.assertEqual(auto.actions.count("最大"), 1)
        self.assertEqual(auto.actions.count("开始作战"), 1)
        for after in (({}, {}, {}), ({}, {"visible": [("兑换", 997, 482)]}), ({}, None)):
            auto = Frames(*self.STAGE, self.START, one, *after)
            self.assertFalse(self.power(auto, self.log).run())
            self.assertNotIn("开始作战", auto.actions)

    def test_quick_actions_must_be_unique_exact_and_correctly_positioned(self):
        for index, prefix, label in ((1, (), "最大"), (2, (self.DIALOG,), "开始作战")):
            visible = self.DIALOG["visible"]
            _, x, y = visible[index]
            for bad in ([], [(label, x, y - 160)], [(label + "购买", x, y)], [(label, x, y)] * 2):
                with self.subTest(label=label, bad=bad):
                    wrong = {"visible": [*visible[:index], *bad, *visible[index + 1:]]}
                    auto = Frames(*self.STAGE, self.START, *prefix, wrong)
                    self.assertFalse(self.power(auto, self.log).run())
                    self.assertNotIn(label, auto.actions)
                    self.assertNotIn("开始作战", auto.actions)

    def test_purchase_prompt_blocks_both_quick_battle_buttons(self):
        paid = {"visible": ["快速作战", ("花费数据金", 830, 590)], "buttons": ["确定购买"]}
        for before, expected in (((), []), ((self.DIALOG,), ["最大"])):
            with self.subTest(before=before):
                auto = Frames(*self.STAGE, self.START, *before, paid)
                self.assertFalse(self.power(auto, self.log).run())
                self.assertEqual(auto.actions, ["home", "浴火之战", "深渊", "速战", *expected])

    def test_timeout_between_quick_battle_clicks_prevents_confirm(self):
        self.timeout.side_effect = [False] * (len(self.STAGE) + 2) + [True]
        auto = Frames(*self.STAGE, self.START, self.DIALOG, self.DIALOG)
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战", "深渊", "速战", "最大"])

    def test_unrelated_or_lost_quick_battle_dialog_never_confirms(self):
        auto = Frames(
            *self.STAGE, self.START,
            {"visible": ["准备作战"]}, self.DIALOG, {}, {}, {},
        )
        self.assertFalse(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "浴火之战", "深渊", "速战", "最大"])
        self.log.error.assert_called_once()

    def test_normal_and_periodic_rewards_only(self):
        auto = Frames(
            {"visible": ["主页"], "buttons": ["任务", "凭证"]},
            {"visible": [("日常", 1030, 265), ("定期", 70, 260)], "buttons": ["一键领取"]},
            {"buttons": ["获得道具"]},
            DAILY_TAB, DAILY_TAB,
            {"visible": ["周常"], "buttons": ["一键领取"]}, {"buttons": ["获得道具"]},
            {"visible": ["周常"]}, {"visible": ["周常"]},
        )
        self.assertTrue(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取", "获得道具", "定期", "一键领取", "获得道具", "home"])
        self.assertNotIn("凭证", auto.actions)
        self.assertIn("已跳过凭证", str(self.log.info.call_args_list))
        self.log.error.assert_not_called()

    def test_no_claimable_daily_rewards_still_checks_periodic(self):
        done = {"visible": ["日常", "目标达成"], "buttons": ["定期"]}
        auto = Frames(TASK_HOME, done, done, WEEKLY_PAGE, WEEKLY_PAGE)
        self.assertTrue(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "定期", "home"])

    def test_first_entry_rechecks_same_frame_after_home_precheck(self):
        for labels in ([], ["日常"], [("活动", 100, 60)], ["主页", ("凭证", 200, 56)]):
            with self.subTest(labels=labels):
                self.timeout.side_effect = [False, True]
                auto = Frames({"visible": labels, "buttons": [("任务", 1490, 345)]})
                self.assertFalse(self.reward(auto, self.log).run())
                self.assertEqual(auto.actions, ["home"])

    def test_late_button_and_late_receipt_are_seen_before_advancing(self):
        receipt = {"buttons": ["获得道具"]}
        daily = {"visible": ["日常"], "buttons": [("定期任务", 78, 255)]}
        auto = Frames(TASK_HOME, daily, {"visible": ["日常"], "buttons": ["一键领取"]},
                      daily, receipt, daily, daily, WEEKLY_PAGE,
                      {"visible": ["定期"], "buttons": ["一键领取"]},
                      WEEKLY_PAGE, receipt, WEEKLY_PAGE, WEEKLY_PAGE)
        module = self.reward(auto, self.log)
        self.assertTrue(module.run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取", "获得道具", "定期任务", "一键领取", "获得道具", "home"])
        self.assertEqual(module.report_detail, "已检查日常和定期，见到道具提示")

    def test_sidebar_can_explain_timeout_but_cannot_authorize_clicks(self):
        tab = {"visible": [("定期", 65, 255), ("未脱敏文本", 1030, 264)],
               "buttons": ["一键领取", "定期"]}
        self.timeout.side_effect = [False] * 4 + [True]
        auto = Frames(TASK_HOME, tab, TASK_HOME, TASK_HOME)
        module = self.reward(auto, self.log)
        self.assertFalse(module.run())
        self.assertIn("已看到定期标签", module.report_detail)
        self.assertNotIn("未脱敏文本", module.report_detail)
        self.assertEqual(auto.actions, ["home", "任务"])

    def test_interrupted_quiet_page_needs_two_fresh_frames(self):
        auto = Frames(TASK_HOME, WEEKLY_PAGE, {}, WEEKLY_PAGE,
                      {"visible": ["定期"], "buttons": ["一键领取"]},
                      {"buttons": ["获得道具"]}, WEEKLY_PAGE, WEEKLY_PAGE)
        self.assertTrue(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取", "获得道具", "home"])

    def test_task_entry_retries_once_only_after_two_home_frames(self):
        start = TASK_HOME
        daily = {"visible": ["日常任务"], "buttons": ["定期"]}
        weekly = {"visible": ["定期任务"]}
        for frames, entries in (((start, start), 2), ((start, {}, start), 1), (({}, start), 1)):
            with self.subTest(frames=frames):
                auto = Frames(start, *frames, daily, daily, weekly, weekly)
                self.assertTrue(self.reward(auto, self.log).run())
                self.assertEqual(auto.actions, ["home", *(["任务"] * entries), "定期", "home"])

    def test_task_entry_timeout_explains_last_confirmed_position(self):
        start = TASK_HOME
        for frames, entries, note in (
            (({}, {}), 0, "未点到任务入口"),
            ((start, start, start, start, start, start), 2, "仍停留在游戏主页"),
            ((start, start, start, {}), 2, "未确认日常或定期"),
            ((start, {"visible": ["日常", "周常"]}, start, start), 1, "标题冲突"),
            ((start, {"visible": ["日常"]}, start, start), 1, "未找到定期标签"),
            ((start, DAILY_TAB, DAILY_TAB, start, start), 1, "等待定期任务页"),
        ):
            with self.subTest(note=note):
                self.timeout.side_effect = [False] * len(frames) + [True]
                auto = Frames(*frames)
                module = self.reward(auto, self.log)
                self.assertFalse(module.run())
                self.assertIn(note, module.report_detail)
                self.assertEqual(auto.actions.count("任务"), entries)
                self.assertEqual(auto.actions.count("home"), 1)

    def test_sidebar_claim_uses_only_the_confirmed_box_after_ocr_retry(self):
        from app.modules.get_reward.task_page import TaskPage

        auto = Mock()
        box = [[45, 18], [151, 51]]
        auto.read_text_from_crop.side_effect = [
            [["一键领取", .86, box]], [["键领取", 1.0, box]], [["一键领取", .99, box]],
        ]
        module = self.reward(auto, self.log)
        module.sidebar, module.pending, module.deadline = True, None, float("inf")
        module.claimed, module.attempts = set(), 0
        self.assertTrue(module._check_claim(TaskPage.DAILY))
        self.assertIs(module.pending, TaskPage.DAILY)
        self.assertFalse(module.partial_claim)
        auto.click_element.assert_called_once()
        click = auto.click_element.call_args
        self.assertEqual(click.args, ("一键领取", "text"))
        self.assertFalse(click.kwargs["need_ocr"])
        self.assertEqual(click.kwargs["crop"], auto.read_text_from_crop.call_args.kwargs["crop"])
        auto.take_screenshot.assert_not_called()

    def test_sidebar_cannot_trim_context_off_an_unrelated_claim(self):
        from app.modules.get_reward.task_page import TaskPage

        valid = ["一键领取", 1.0, [[40, 25], [150, 55]]]
        for rows in ([["活动一键领取", 1.0, valid[2]]], [valid, valid], [valid, ["凭证", 1.0, valid[2]]]):
            with self.subTest(rows=rows):
                auto = Mock()
                auto.read_text_from_crop.side_effect = [rows, [valid]]
                module = self.reward(auto, self.log)
                module.sidebar, module.pending, module.claimed = True, None, set()
                self.assertTrue(module._check_claim(TaskPage.PERIODIC))
                self.assertTrue(module.partial_claim)
                auto.read_text_from_crop.assert_called_once()
                auto.click_element.assert_not_called()

    def test_unrelated_popups_and_other_pages_cannot_confirm_a_pending_claim(self):
        for frame in ({"buttons": ["查看详情"]},
                      {"visible": ["定期"], "buttons": ["获得道具", "一键领取"]},
                      {"visible": ["日常", "每周"], "buttons": ["获得道具"]}):
            with self.subTest(frame=frame):
                self.timeout.side_effect = [False, False, False, True]
                auto = Frames(TASK_HOME, {"visible": ["日常"], "buttons": ["一键领取"]}, frame)
                module = self.reward(auto, self.log)
                self.assertFalse(module.run())
                self.assertIn("等待领取结果超时", module.report_detail)
                self.assertEqual(auto.actions, ["home", "任务", "一键领取"])

    def test_one_level_up_popup_does_not_issue_repeated_escape_or_claim(self):
        self.timeout.side_effect = [False] * 5 + [True]
        level = {"buttons": ["等级提升", "定期"], "visible": ["日常", ("等级提升", 956, 53)]}
        auto = Frames(TASK_HOME, {"visible": ["日常"], "buttons": ["一键领取"]},
                      level, level, level)
        self.assertFalse(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取", "等级提升", "esc"])

    def test_receipt_then_old_daily_claim_does_not_submit_twice(self):
        daily = {"visible": ["日常"], "buttons": ["一键领取", "定期"]}
        auto = Frames(TASK_HOME, daily, {"buttons": ["获得道具"]}, daily, daily,
                      {"visible": ["周常"]}, {"visible": ["周常"]})
        self.assertTrue(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取", "获得道具", "定期", "home"])

    def test_late_frame_cannot_trigger_input(self):
        auto = Frames(TASK_HOME)
        clock = Mock(side_effect=[10, 40])
        with patch("time.monotonic", clock):
            self.assertFalse(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home"])

    def test_stuck_claim_button_times_out_without_double_click(self):
        self.timeout.side_effect = [False, False, False, True]
        frame = {"visible": ["周常", "一键领取"], "buttons": ["一键领取"]}
        auto = Frames(TASK_HOME, frame, frame)
        self.assertFalse(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", "一键领取"])
        self.log.error.assert_called_once_with("领取任务奖励超时")

    def test_never_claims_on_an_activity_or_credential_screen(self):
        self.timeout.side_effect = [False, True]
        auto = Frames({"visible": ["主页"], "buttons": ["活动任务", "凭证", "一键领取"]})
        self.assertFalse(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home"])
        self.assertEqual(auto.targets, ["活动", "凭证", "任务"])

    def test_opening_task_is_not_evidence_for_activity_or_credential_claims(self):
        for labels in (["凭证"], ["活动"], ["活动任务", "日常"], ["周常", "凭证奖励"]):
            with self.subTest(labels=labels):
                auto = Frames(TASK_HOME, {"visible": labels, "buttons": ["一键领取", "定期"]},
                              {"visible": ["定期"]})
                self.assertFalse(self.reward(auto, self.log).run())
                self.assertEqual(auto.actions, ["home", "任务"])

    def test_no_claim_on_unknown_page_or_sidebar_only(self):
        image = "app/resource/images/reward/execution.png"
        self.timeout.side_effect = [False] * 4 + [True]
        auto = Frames(TASK_HOME, {"buttons": ["一键领取", "定期", image]},
                      {"visible": [("日常", 45, 170), ("定期", 70, 260)], "buttons": ["一键领取", "定期"]},
                      {"visible": ["日常", "周常"], "buttons": ["一键领取", "获得道具"]})
        self.assertFalse(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务"])

    def test_daily_icon_and_details_before_periodic_rewards(self):
        image = "app/resource/images/reward/execution.png"
        box = {"visible": ["日常"], "buttons": [(image, 860, 932)]}
        weekly = {"visible": ["周常任务"], "buttons": ["活动一键领取"]}
        auto = Frames(TASK_HOME, box, box, {"buttons": ["查看详情"]}, DAILY_TAB, DAILY_TAB,
                      {"visible": ["日常"], "buttons": ["一键领取"]}, weekly, weekly)
        self.assertTrue(self.reward(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", "任务", image, "查看详情", "esc", "定期", "home"])

    def test_missing_frame_stops_and_manual_cancellation_propagates(self):
        for task in (self.power, self.reward):
            with self.subTest(task=task):
                auto = Frames(None)
                self.assertFalse(task(auto, self.log).run())
                self.assertEqual(auto.actions, ["home"])
                auto.take_screenshot = Mock(side_effect=RuntimeError("已停止"))
                with self.assertRaisesRegex(RuntimeError, "已停止"):
                    task(auto, self.log).run()
                self.assertEqual(auto.actions, ["home", "home"])


if __name__ == "__main__":
    unittest.main()
