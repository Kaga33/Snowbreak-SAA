"""Simulated frames only. No window, keyboard, mouse, or game access."""

import runpy
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import ConfirmationInterrupted, StaleInput
from app.common.screen_labels import crop
from app.modules.chasm.chasm import ATTEMPTS, QUICK
from app.modules.person.story_scan import NAMES, TAB

ROOT = Path(__file__).resolve().parents[1]


class Frames:
    scale_x = scale_y = 1

    def __init__(self, *frames):
        self.frames = iter(frames)
        self.actions = []
        self._input_at_capture = 1

    def take_screenshot(self):
        self.frame = next(self.frames)
        return True if self.frame is not None else None

    def back_to_home(self, *, route=None):
        self.actions.append("home")

    def is_home(self):
        return "基地" in self.frame and "任务" in self.frame

    def find_element(self, target, kind, **kwargs):
        if target == "快速测评" and kwargs.get("crop") == QUICK and target in self.frame:
            return (1330, 979), (1489, 1028)
        if target == "个人故事" and kwargs.get("crop") == TAB:
            # 旧测试的“故事”简写和带剩余次数的卡片帧均表示已在底部个人故事页签。
            return "故事" in self.frame or any("/" in word for word in self.frame)
        labels = [target] if isinstance(target, str) else target
        if any(label in self.frame for label in labels):
            return (100, 750), (140, 810)
        return None

    def click_element(self, target, kind, **kwargs):
        if self.find_element(target, kind):
            self.actions.append(target)
            return True
        return False

    def click_element_with_pos(self, pos, **kwargs):
        if pos == ((1330, 979), (1489, 1028)):
            if kwargs.get("action") != "verified_click" or not kwargs.get("deadline"):
                raise AssertionError("快速测评必须核对本帧输入和截止时间")
            pos = "快速测评"
        if pos == (150, 890) and (kwargs.get("action") != "verified_click" or not kwargs.get("deadline")):
            raise AssertionError("入口必须核对本帧的键鼠状态和截止时间")
        self.actions.append(pos)
        return True

    def read_text_from_crop(self, **kwargs):
        if kwargs.get("crop") == crop(ATTEMPTS):
            counts = [label for label in self.frame if label.startswith("测评次数")]
            # 原有“快速测评”简写代表可操作的页面，显式指定次数时以该帧为准。
            if not counts and "快速测评" in self.frame:
                counts = ["测评次数：1/4"]
            return [[label, .99, [[9, 8], [187, 32]]] for label in counts]
        return [[label, 1.0] for label in self.frame if "/" in label]

    def find_target_near_source(self, *args, **kwargs):
        if kwargs.get("need_update_ocr", True):
            raise AssertionError("人物和速战按钮必须来自同一帧")
        return ((150, 890), 80) if "速战" in self.frame else (None, float("inf"))

    def verified_scroll(self, x, y, delta, *, deadline):
        if not deadline:
            raise AssertionError("翻页需要截止时间")
        self.actions.append("scroll")
        return True


class DailyStepsTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.names = {}
        self.config = SimpleNamespace(
            isLog=SimpleNamespace(value=False),
            all_characters=SimpleNamespace(value=37),
            CheckBox_is_use_chip=SimpleNamespace(value=False),
            toDict=lambda: {"home_interface_person": self.names},
        )
        timer = Mock()
        self.expired = timer.return_value.start.return_value.reached
        self.expired.return_value = False
        stubs = {
            "app.common.config": SimpleNamespace(config=self.config),
            "app.modules.automation.timer": SimpleNamespace(Timer=timer),
        }
        with patch.dict(sys.modules, stubs):
            self.enter = runpy.run_path(str(ROOT / "app/modules/enter_game/enter_game.py"))["EnterGameModule"]
            self.chasm = runpy.run_path(str(ROOT / "app/modules/chasm/chasm.py"))["ChasmModule"]
            self.person = runpy.run_path(str(ROOT / "app/modules/person/person.py"))["PersonModule"]
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_login_requires_confirmed_home_after_popup(self):
        game = Frames(["获得道具"], ["基地"], ["基地", "任务"])
        game.input_handler = SimpleNamespace(navigation_context=Mock(return_value=(23, (10, 20))))
        self.assertIs(self.enter(game, self.log).run(), True)
        self.assertEqual(game.actions, ["获得道具"])

    def test_login_timeout_or_capture_failure_stops_without_home_input(self):
        for frame in (None, ["获得道具"], ["开始"]):
            with self.subTest(frame=frame):
                self.expired.side_effect = [False, True]
                game = Frames(frame)
                game.input_handler = SimpleNamespace(navigation_context=Mock(return_value=(23, (10, 20))))
                self.assertIs(self.enter(game, self.log).run(), False)
                self.assertNotIn("home", game.actions)

    def test_launcher_update_cannot_reset_the_deadline(self):
        self.expired.side_effect = [False, False, True]
        game = Frames(["正在更新"], ["正在更新"])
        self.assertIs(self.enter(game, self.log).handle_starter_new(), False)

    def test_schedule_at_weekly_boundaries(self):
        clock = Mock()
        for when, opened, second in (
            ("2026-12-28 03:59", True, True), ("2026-12-28 04:00", False, False),
            ("2026-12-29 09:59", False, False), ("2026-12-29 10:00", True, False),
            ("2026-12-30 03:59", True, False), ("2026-12-30 04:00", True, True),
        ):
            clock.now.return_value = datetime.fromisoformat(when)
            with self.subTest(when=when), patch.dict(self.chasm.run.__globals__, datetime=clock):
                self.assertIs(self.chasm.is_in_time_range(), opened)
                self.assertIs(self.chasm.is_after_wednesday_4am(), second)

    def test_closed_chasm_and_empty_names_skip_all_actions(self):
        game = Frames()
        self.names.update(LineEdit_c1="  ", LineEdit_c2=None)
        self.chasm.is_in_time_range = Mock(return_value=False)
        self.assertIsNone(self.chasm(game, self.log).run())
        self.assertIsNone(self.person(game, self.log).run())
        self.assertEqual(game.actions, [])

    def test_chasm_no_reward_on_failure_or_exhaustion(self):
        for frame, expected in ((["测评次数不足"], None), (None, False), (["战斗"], False), (["确定"], False)):
            with self.subTest(frame=frame):
                self.expired.side_effect = [False, True]
                game = Frames(frame)
                module = self.chasm(game, self.log)
                module.is_in_time_range = Mock(return_value=True)
                module.receive_reward = Mock()
                self.assertIs(module.run(), expected)
                module.receive_reward.assert_not_called()
                self.assertNotIn("确定", game.actions)
                self.assertEqual(game.actions[-1], "home")

    def test_chasm_does_not_confirm_cost_prompt(self):
        game = Frames(["快速测评"], ["数据金", "确定"])
        module = self.chasm(game, self.log)
        module.is_in_time_range = Mock(return_value=True)
        self.assertIs(module.run(), False)
        self.assertEqual(game.actions, ["home", "快速测评", "home"])

    def test_chasm_zero_attempts_may_only_check_rank_rewards(self):
        game = Frames(["快速测评", "准备作战", "测评次数：0/4", "稳定值"], ["拟境"], ["排行奖励"])
        module = self.chasm(game, self.log)
        module.is_in_time_range = module.is_after_wednesday_4am = Mock(return_value=True)
        self.assertTrue(module.run())
        self.assertEqual(game.actions, ["home", (143, 911), "home"])

    def test_chasm_quick_assessment_requires_unambiguous_available_attempts(self):
        for counts in (["测评次数：0/4"], ["测评次数：5/4"], ["测评次数：?/4"], ["测评次数：0/4", "测评次数：1/4"]):
            with self.subTest(counts=counts):
                game = Frames(["快速测评", *counts])
                module = self.chasm(game, self.log)
                module.is_in_time_range = Mock(return_value=True)
                self.assertFalse(module.run())
                self.assertTrue(module.halt_queue)
                self.assertEqual(game.actions, ["home"])

    def test_chasm_success_checks_both_opponents_then_collects(self):
        game = Frames(
            ["快速测评"], ["确定"], ["准备作战", "稳定值"], [],
            ["快速测评"], ["确定"], ["准备作战"], ["拟境"],
            ["排行奖励", "键领取"], ["排行奖励", "键领取"], ["获得道具"],
        )
        module = self.chasm(game, self.log)
        module.is_in_time_range = module.is_after_wednesday_4am = Mock(return_value=True)
        self.assertIs(module.run(), True)
        self.assertEqual(game.actions, [
            "home", "快速测评", "确定", "稳定值", "快速测评", "确定", (143, 911), "键领取", "home",
        ])

    def test_chasm_reward_timeout_is_failure(self):
        self.expired.side_effect = [False, False, True]
        game = Frames(["准备作战"], ["精神"])
        module = self.chasm(game, self.log)
        module.is_in_time_range = Mock(return_value=True)
        module.is_after_wednesday_4am = Mock(return_value=False)
        self.assertIs(module.run(), False)
        self.assertTrue(module.halt_queue)
        self.assertEqual(game.actions, ["home", (143, 911)])

    def test_chasm_does_not_reopen_entries_during_transitions(self):
        game = Frames(["精神"], ["精神"], ["准备作战"], ["拟境"], ["拟境"], ["排行奖励"])
        module = self.chasm(game, self.log)
        module.is_in_time_range = Mock(return_value=True)
        module.is_after_wednesday_4am = Mock(return_value=False)
        self.assertTrue(module.run())
        self.assertEqual(game.actions, ["home", "精神", (143, 911), "home"])

    def test_chasm_lost_frame_after_claim_never_sends_another_input(self):
        game = Frames(["准备作战"], ["排行奖励", "键领取"], None)
        module = self.chasm(game, self.log)
        module.is_in_time_range = Mock(return_value=True)
        module.is_after_wednesday_4am = Mock(return_value=False)
        self.assertFalse(module.run())
        self.assertTrue(module.halt_queue)
        self.assertIn("已点领取", module.report_detail)
        self.assertEqual(game.actions, ["home", "键领取"])

    def test_recovery_failure_stops_the_queue(self):
        self.names["LineEdit_c1"] = "朝翼"
        for module_type in (self.chasm, self.person):
            with self.subTest(module=module_type.__name__):
                game = Frames(["测评次数不足"] if module_type is self.chasm else None)
                game.back_to_home = Mock(side_effect=[True, TimeoutError("无法确认主页")])
                module = module_type(game, self.log)
                module.is_in_time_range = Mock(return_value=True)
                with self.assertRaisesRegex(TimeoutError, "无法确认主页"):
                    module.run()

    def test_story_entry_timeout_never_searches_or_refills(self):
        self.names["LineEdit_c1"] = "朝翼"
        self.expired.side_effect = [False, False, True]
        game = Frames(["战斗"], ["个人故事"])
        self.assertIs(self.person(game, self.log).run(), False)
        self.assertEqual(game.actions, ["home", "战斗", "个人故事", "home"])

    def test_fragment_zero_no_opt_in_skips_without_chips_or_combat(self):
        self.names.update(LineEdit_c1="朝翼", LineEdit_c2="夜天光")
        for value in (False, "true", 1):
            with self.subTest(value=value):
                self.config.CheckBox_is_use_chip.value = value
                game = Frames(["故事"], ["朝翼", "0/12", "速战"])
                self.assertIsNone(self.person(game, self.log).run())
                self.assertEqual(game.actions, ["home", "scroll", "home"])

    def test_fragments_stop_on_uncertain_count_or_missing_screenshot(self):
        self.names.update(LineEdit_c1="朝翼", LineEdit_c2="夜天光")
        self.config.CheckBox_is_use_chip.value = True
        for frame in (None, ["朝翼", "0/0", "速战"], ["朝翼", "0/?", "速战"], ["朝翼", "0/12", "6/12", "速战"]):
            with self.subTest(frame=frame):
                game = Frames(["故事"], frame)
                self.assertIs(self.person(game, self.log).run(), False)
                self.assertEqual(game.actions, ["home", "scroll", "home"])

    def test_cancel_during_count_read_prevents_further_input(self):
        self.names["LineEdit_c1"] = "朝翼"
        game = Frames(["故事"], ["朝翼", "6/12", "速战"])
        game.read_text_from_crop = Mock(side_effect=RuntimeError("已停止"))
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.person(game, self.log).run()
        self.assertEqual(game.actions, ["home", "scroll"])

    def test_fragment_search_waits_on_transitions_and_scrolls_only_settled_pages(self):
        self.names["LineEdit_c1"] = "小天师"
        others = ["故事", "朝翼", "夜天光"]
        target = ["故事", "小天师", "12/12", "速战"]
        battle = (["快速作战", "最大"], ["快速作战", "开始作战"], ["完成"], ["故事"])
        game = Frames(["故事"], [], others, [], others, others, target, *battle)
        original = game.read_text_from_crop

        def visible(**kwargs):
            if kwargs["crop"] == crop(NAMES):
                return [["朝翼", .99, [[100, 25], [180, 58]]], ["夜天光", .99, [[506, 25], [590, 58]]]]
            return original(**kwargs)

        game.read_text_from_crop = visible
        game.verified_scroll = Mock(wraps=game.verified_scroll)
        self.assertTrue(self.person(game, self.log).run())
        offsets = [c.args[2] for c in game.verified_scroll.call_args_list]
        self.assertGreater(offsets[0], 0)
        self.assertEqual(offsets[1:], [-3980])
        self.assertEqual(game.actions.count("开始作战"), 1)

    def test_missing_tab_cannot_authorize_scrolling_or_combat(self):
        self.names["LineEdit_c1"] = "小天师"
        game = Frames(["故事"], *([["小天师", "速战", "活动"]] * 6))
        self.assertFalse(self.person(game, self.log).run())
        self.assertEqual(game.actions, ["home", "scroll", "home"])

    def test_fragment_first_page_delayed_name_and_no_adjacent_click(self):
        self.names["LineEdit_c1"] = "小天师"
        game = Frames(["故事"], [], ["小天师", "12/12", "速战"])
        game.find_target_near_source = Mock(return_value=((369, 900), 248))
        self.assertIsNone(self.person(game, self.log).run())
        self.assertEqual(game.actions, ["home", "scroll", "home"])

    def test_interrupted_story_scroll_stops_before_any_more_input(self):
        self.names["LineEdit_c1"] = "小天师"
        game = Frames(["故事"], ["小天师", "12/12", "速战"])
        game.verified_scroll = Mock(return_value=False)
        with self.assertRaises(ConfirmationInterrupted):
            self.person(game, self.log).run()
        self.assertEqual(game.actions, ["home"])

    def _moving_list(self, *frames):
        game = Frames(*frames)
        game.input_handler = SimpleNamespace(navigation_context=Mock(return_value=(12, (1, 1))))
        original = game.read_text_from_crop

        def visible(**kwargs):
            if kwargs["crop"] == crop(NAMES):
                return [[name, .99, [[100 + i * 400, 25], [180 + i * 400, 58]]]
                        for i, name in enumerate(game.frame[1:3])]
            return original(**kwargs)

        game.read_text_from_crop = visible
        self.names["LineEdit_c1"] = "小天师"
        return game

    def test_story_rewind_and_forward_scroll_both_need_two_new_frames_after_motion(self):
        others = ["故事", "朝翼", "夜天光"]
        game = self._moving_list(["故事"], [], others, others, others, others, others, [], others, others,
                                 ["故事", "小天师", "朝翼", "0/12"])
        sent = []
        attempts = []

        def scroll(x, y, delta, **kwargs):
            attempts.append(delta)
            if len(attempts) in (1, 3):
                game.input_handler.navigation_context.return_value = (12, (len(attempts) + 1, 10))
                raise StaleInput()
            sent.append(delta)
            return True

        game.verified_scroll = scroll
        with patch("app.common.confirmation.wait_for_idle", return_value=1) as wait:
            self.assertIsNone(self.person(game, self.log).run())
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(len(sent), 2)
        self.assertGreater(sent[0], 0)
        self.assertEqual(sent[1], -3980)
        self.assertEqual(game.actions, ["home", "home"])

    def test_story_target_after_motion_must_settle_before_using_current_count(self):
        others = ["故事", "朝翼", "夜天光"]
        target = ["故事", "小天师", "朝翼", "6/12", "速战"]
        game = self._moving_list(["故事"], others, others, target, ["故事", "小天师", "朝翼", "0/12", "速战"])

        def scroll(x, y, delta, **kwargs):
            if delta < 0:
                game.input_handler.navigation_context.return_value = (12, (12, 10))
                raise StaleInput()
            return True

        game.verified_scroll = Mock(side_effect=scroll)
        with patch("app.common.confirmation.wait_for_idle", return_value=1):
            self.assertIsNone(self.person(game, self.log).run())
        self.assertEqual(game.verified_scroll.call_count, 2)
        self.assertEqual(game.actions, ["home", "home"])

    def test_story_never_retries_resource_actions_after_motion(self):
        game = self._moving_list(["故事"], ["故事", "小天师", "朝翼", "6/12", "速战"])

        def interrupted(*args, **kwargs):
            game.input_handler.navigation_context.return_value = (12, (12, 10))
            raise StaleInput()

        game.click_element_with_pos = Mock(side_effect=interrupted)
        with patch("app.common.confirmation.wait_for_idle") as wait, self.assertRaises(StaleInput):
            self.person(game, self.log).run()
        wait.assert_not_called()
        game.click_element_with_pos.assert_called_once()
        self.assertEqual(game.actions, ["home", "scroll"])

    def test_story_confirmation_does_not_accept_purchase_or_missing_maximum(self):
        self.names["LineEdit_c1"] = "小天师"
        for first, last in ((["最大"], ["购买"]), (["开始作战"], ["记忆嵌片"])):
            with self.subTest(first=first):
                game = Frames(["故事"], ["小天师", "12/12", "速战"],
                              ["快速作战", *first], ["快速作战", "开始作战", *last])
                self.assertFalse(self.person(game, self.log).run())
                self.assertNotIn("开始作战", game.actions)
                self.assertNotIn("确定", game.actions)

    def test_chip_opt_in_never_authorizes_purchase(self):
        self.names["LineEdit_c1"] = "朝翼"
        self.config.CheckBox_is_use_chip.value = True
        game = Frames(["故事"], ["朝翼", "0/12", "速战"], ["故事"], ["是否", "记忆嵌片", "确定", "购买"])
        self.assertIs(self.person(game, self.log).run(), False)
        self.assertEqual(game.actions, ["home", "scroll", (1574, 50), "home"])

    def test_unrelated_dialog_cannot_confirm_or_trigger_repeat_clicks(self):
        self.names["LineEdit_c1"] = "朝翼"
        self.config.CheckBox_is_use_chip.value = True
        self.expired.side_effect = [False, False, False, False, True]
        game = Frames(["故事"], ["朝翼", "0/12", "速战"], ["故事"], ["是否", "确定", "最大"])
        self.assertIs(self.person(game, self.log).run(), False)
        self.assertEqual(game.actions, ["home", "scroll", (1574, 50), "home"])

    def test_stale_zero_count_after_chip_does_not_repeat_spending(self):
        self.names["LineEdit_c1"] = "朝翼"
        self.config.CheckBox_is_use_chip.value = True
        character = ["朝翼", "0/12", "速战"]
        game = Frames(["故事"], character, ["故事"], ["是否", "记忆嵌片", "确定", "最大"], character)
        self.assertIs(self.person(game, self.log).run(), False)
        self.assertEqual(game.actions, ["home", "scroll", (1574, 50), "确定", "home"])

    def test_opted_in_refill_rechecks_count_before_combat(self):
        self.names["LineEdit_c1"] = "朝翼"
        self.config.CheckBox_is_use_chip.value = True
        game = Frames(
            ["故事"], ["朝翼", "0/12", "速战"], ["故事"], ["是否", "记忆嵌片", "确定", "最大"],
            ["获得道具"], ["朝翼", "6/12", "速战"], ["快速作战", "最大"], ["快速作战", "开始作战"],
            ["完成"], ["故事"],
        )
        self.assertIs(self.person(game, self.log).run(), True)
        self.assertEqual(game.actions, [
            "home", "scroll", (1574, 50), "确定", "获得道具", (150, 890), "最大", "开始作战", "完成", "home",
        ])

    def test_fragments_confirm_once_then_require_story_before_next_character(self):
        self.names.update(LineEdit_c1=" 朝翼 ", LineEdit_c2="朝翼")
        dialog = ["快速作战", "最大", "开始作战"]
        game = Frames(["故事"], ["朝翼", "6/12", "速战"], dialog, dialog, dialog, ["完成"], [], ["故事"])
        self.assertIs(self.person(game, self.log).run(), True)
        self.assertEqual(game.actions, ["home", "scroll", (150, 890), "最大", "开始作战", "完成", "home"])


if __name__ == "__main__":
    unittest.main()
