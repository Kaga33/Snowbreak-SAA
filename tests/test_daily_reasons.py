"""日报只使用本轮可观察的结果，复用离线帧，不接入窗口、输入驱动或玩家配置。"""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2  # noqa: F401  在隔离 sys.modules 前加载原生扩展，防止单独运行此测试时重复初始化。

if __package__:
    from .test_daily_steps import Frames
    from .test_daily_tasks import INCOMPLETE, QUICK_DIALOG, QUICK_ENTRY
    from .test_daily_tasks import LOGISTICS_STAGE as STAGE
    from .test_daily_tasks import Frames as TaskFrames
else:
    from test_daily_steps import Frames
    from test_daily_tasks import INCOMPLETE, QUICK_DIALOG, QUICK_ENTRY
    from test_daily_tasks import LOGISTICS_STAGE as STAGE
    from test_daily_tasks import Frames as TaskFrames


MODULES = Path(__file__).resolve().parents[1] / "app/modules"
TASK_HOME = {"visible": ["主页"], "buttons": ["任务"]}
BATTLE = (QUICK_ENTRY, QUICK_DIALOG, QUICK_DIALOG, {"buttons": ["完成"]})
STORY = (["快速作战", "最大"], ["快速作战", "开始作战"], ["完成"], ["故事"])


class DailyReasonsTests(unittest.TestCase):
    def setUp(self):
        self.log = Mock()
        self.names = {"LineEdit_c1": "朝翼"}
        self.config = SimpleNamespace(
            isLog=SimpleNamespace(value=False),
            ComboBox_power_usage=SimpleNamespace(value=1),
            CheckBox_is_use_power=SimpleNamespace(value=False),
            ComboBox_power_day=SimpleNamespace(value=0),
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
        with patch.dict(sys.modules, stubs), patch("app.common.confirmation.wait_for_idle", return_value=1):
            for name, cls in (("enter_game", "EnterGameModule"), ("get_reward", "GetRewardModule"),
                              ("person", "PersonModule"), ("chasm", "ChasmModule"), ("use_power", "UsePowerModule")):
                module = runpy.run_path(str(MODULES / name / f"{name}.py"))[cls]
                setattr(self, name, module)
        self.chasm.is_in_time_range = Mock(return_value=True)
        self.chasm.is_after_wednesday_4am = Mock(return_value=False)
        sleep = patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def assert_result(self, module, expected, *phrases):
        self.assertIs(module.run(), expected)
        self.assertTrue(module.report_detail)
        self.assertEqual(module.report_detail.splitlines(), [module.report_detail])
        self.assertNotIn("到账", module.report_detail)
        for phrase in phrases:
            self.assertIn(phrase, module.report_detail)

    def test_capture_failures_propagate_without_exposing_exception_or_old_detail(self):
        for cls in (self.enter_game, self.get_reward, self.person, self.chasm, self.use_power):
            with self.subTest(task=cls.__name__):
                game = TaskFrames(None) if cls is self.use_power else Frames(None)
                module = cls(game, self.log)
                self.assertEqual(module.report_detail, "")
                self.assert_result(module, False, "截图失败")
                module.report_detail = "过期结果"
                game.take_screenshot = Mock(side_effect=RuntimeError("私密内容\n未脱敏"))
                with self.assertRaisesRegex(RuntimeError, "私密内容"):
                    module.run()
                self.assertIn("截图失败", module.report_detail)
                self.assertNotIn("私密内容", module.report_detail)
                self.assertNotIn("过期结果", module.report_detail)

    def test_home_errors_preserve_action_result_without_exception_text(self):
        for cls, game, phrase in (
            (self.get_reward, TaskFrames(TASK_HOME, {"visible": ["定期"]}, {"visible": ["定期"]}), "仅检查定期"),
            (self.use_power, TaskFrames(*STAGE, {"visible": ["恢复感知"]}), "感知不足"),
            (self.chasm, Frames(["测评次数不足"]), "次数不足"),
            (self.person, Frames(["故事"], ["朝翼", "0/12"]), "次数已用完"),
        ):
            with self.subTest(task=cls.__name__):
                module = cls(game, self.log)
                game.back_to_home = Mock(side_effect=TimeoutError("私密内容"))
                with self.assertRaises(TimeoutError):
                    module.run()
                self.assertIn("主页", module.report_detail)
                game.back_to_home.side_effect = [True, TimeoutError("私密内容")]
                with self.assertRaises(TimeoutError):
                    module.run()
                self.assertIn(phrase, module.report_detail)
                self.assertIn("返回主页未确认", module.report_detail)
                self.assertNotIn("私密内容", module.report_detail)

    def test_login_needs_home_even_after_dismissing_popup(self):
        module = self.enter_game(Frames(["获得道具"], ["基地", "任务"]), self.log)
        module.auto.input_handler = SimpleNamespace(navigation_context=Mock(return_value=(23, (10, 20))))
        self.assert_result(module, True, "已确认游戏主页")
        module.auto = Frames(["获得道具"])
        module.auto.input_handler = SimpleNamespace(navigation_context=Mock(return_value=(23, (10, 20))))
        self.expired.side_effect = [False, True]
        self.assert_result(module, False, "主页超时")

    def test_reward_distinguishes_pages_click_and_receipt(self):
        daily = {"visible": ["日常"], "buttons": ["定期"]}
        claim = {"visible": ["定期"], "buttons": ["一键领取"]}
        periodic = {"visible": ["定期"]}
        for frames, pages, outcome in (
            ((daily, daily, periodic, periodic), "已检查日常和定期", "未触发领取"),
            ((periodic, periodic), "仅检查定期", "未触发领取"),
            ((daily, daily, claim, periodic, periodic), "已检查日常和定期", "未见道具提示"),
            ((daily, daily, claim, {"buttons": ["获得道具"]}, periodic, periodic), "已检查日常和定期", "见到道具提示"),
        ):
            with self.subTest(frames=frames):
                self.assert_result(self.get_reward(TaskFrames(TASK_HOME, *frames), self.log), True, pages, outcome)

    def test_reward_rejects_wrong_page_and_reports_pending_claim(self):
        game = TaskFrames(TASK_HOME, {"visible": ["凭证"]})
        self.assert_result(self.get_reward(game, self.log), False, "凭证")
        self.expired.side_effect = [False, False, True]
        game = TaskFrames(TASK_HOME, {"visible": ["定期"], "buttons": ["一键领取"]})
        self.assert_result(self.get_reward(game, self.log), False, "领取结果超时")

    def test_reward_does_not_apply_one_item_popup_to_both_claims(self):
        daily = {"visible": ["日常"], "buttons": ["定期"]}
        game = TaskFrames(
            TASK_HOME, {"visible": ["日常"], "buttons": ["一键领取"]},
            {"buttons": ["获得道具"]}, daily, daily,
            {"visible": ["定期"], "buttons": ["一键领取"]}, {"visible": ["定期"]}, {"visible": ["定期"]},
        )
        self.assert_result(self.get_reward(game, self.log), True, "仅部分操作后见到道具提示")

    def test_chasm_distinguishes_schedule_attempts_and_payment(self):
        module = self.chasm(Frames(["测评次数不足"]), self.log)
        module.is_in_time_range = Mock(return_value=False)
        self.assert_result(module, None, "开放时段")
        module.is_in_time_range.return_value = True
        self.assert_result(module, None, "次数不足")
        game = Frames(["快速测评"], ["确定", "购买"])
        self.assert_result(self.chasm(game, self.log), False, "消费提示")
        self.assertNotIn("确定", game.actions)

    def test_chasm_rewards_require_observed_popup(self):
        game = Frames(["准备作战"], ["排行奖励"])
        self.assert_result(self.chasm(game, self.log), True, "未触发领取")
        start = (["准备作战"], ["排行奖励", "键领取"])
        self.assert_result(self.chasm(Frames(*start, ["获得道具"]), self.log), True, "道具提示")
        self.expired.side_effect = [False, False, True]
        self.assert_result(self.chasm(Frames(*start), self.log), False, "已点领取", "超时")

    def test_fragments_missing_selection_count_and_chip(self):
        self.names.clear()
        self.assert_result(self.person(Frames(), self.log), None, "选择")
        self.names["LineEdit_c1"] = "朝翼"
        game = Frames(["故事"], ["朝翼", "私密内容/12"])
        module = self.person(game, self.log)
        self.assert_result(module, False, "剩余次数")
        self.assertNotIn("私密内容", module.report_detail)
        self.config.CheckBox_is_use_chip.value = True
        game = Frames(["故事"], ["朝翼", "0/12", "速战"], ["没有该类道具"])
        self.assert_result(self.person(game, self.log), None, "嵌片不足")

    def test_fragments_count_only_returned_characters_and_keep_earlier_skip(self):
        self.names["LineEdit_c2"] = "夜天光"
        game = Frames(["故事"], ["朝翼", "6/12"], ["夜天光", "6/12", "速战"], *STORY)
        self.assert_result(self.person(game, self.log), True, "1/2", "未找到对应速战")
        for last, expected, reason in ((["夜天光", "0/12"], True, "次数已用完"),
                                       (["夜天光", "?/12"], False, "剩余次数"),
                                       (None, False, "截图失败")):
            with self.subTest(last=last):
                game = Frames(["故事"], ["朝翼", "6/12", "速战"], *STORY, last)
                self.assert_result(self.person(game, self.log), expected, "1/2", reason)
        game = Frames(["故事"], ["朝翼", "6/12", "速战"], *STORY, ["夜天光", "6/12", "速战"], *STORY)
        self.assert_result(self.person(game, self.log), True, "2/2")

    def test_fragment_unavailable_slots_use_order_only(self):
        self.names.update(LineEdit_c2="夜天光", LineEdit_c3="狂猎")
        game = Frames(["故事"], ["朝翼", "6/12"], ["夜天光", "6/12", "速战"], *STORY, ["狂猎", "4/12"])
        module = self.person(game, self.log)
        self.assert_result(module, True, "1/3", "第 1、3 位未找到对应速战")
        self.assertNotIn("朝翼", module.report_detail)
        self.assertNotIn("狂猎", module.report_detail)

    def test_fragment_stop_keeps_progress_and_does_not_trigger_new_input(self):
        self.names["LineEdit_c2"] = "夜天光"
        game = Frames(["故事"], ["朝翼", "6/12", "速战"], *STORY, ["夜天光", "6/12", "速战"])
        game.read_text_from_crop = Mock(side_effect=[[["6/12", 1.0]], RuntimeError("私密内容")])
        module = self.person(game, self.log)
        with self.assertRaises(RuntimeError):
            module.run()
        self.assertIn("1/2", module.report_detail)
        self.assertIn("剩余次数", module.report_detail)
        self.assertNotIn("私密内容", module.report_detail)
        self.assertEqual(game.actions[-1], "scroll")

    def test_logistics_disabled_mode_exhaustion_and_cost_prompt(self):
        self.config.ComboBox_power_usage.value = 0
        self.assert_result(self.use_power(TaskFrames(), self.log), None, "当前设置不消耗体力")
        self.config.ComboBox_power_usage.value = 1
        game = TaskFrames(*STAGE, {"visible": ["恢复感知"]})
        self.assert_result(self.use_power(game, self.log), True, "感知不足", "未确认速战完成")
        game = TaskFrames(*STAGE, {"visible": ["购买"]})
        self.assert_result(self.use_power(game, self.log), False, "消费提示")

    def test_logistics_medicine_click_survives_timeout_and_is_reset_next_run(self):
        self.config.CheckBox_is_use_power.value = True
        game = TaskFrames({"visible": ["恢复感知"], "expiry": ["1天"]},
                          {"visible": ["恢复感知"], "buttons": ["确定"]})
        self.expired.side_effect = [False, False, True]
        module = self.use_power(game, self.log)
        self.assert_result(module, False, "已点用药确认", "等待用药结果超时")
        self.config.CheckBox_is_use_power.value = False
        self.expired.side_effect = None
        module.auto = TaskFrames(*STAGE, {"visible": ["恢复感知"]})
        self.assert_result(module, True, "感知不足")
        self.assertNotIn("用药", module.report_detail)

    def test_logistics_reports_post_battle_status_without_promising_items(self):
        for frame, expected, reason in (({}, True, "未触发接收"), ({"buttons": ["接收"]}, True, "已点击接收"),
                                        (None, False, "截图失败"), ({"visible": ["购买"]}, False, "消费提示")):
            with self.subTest(frame=frame):
                game = TaskFrames(*STAGE, *BATTLE, frame, {}, {}, {}, INCOMPLETE, INCOMPLETE)
                self.assert_result(self.use_power(game, self.log), expected, "速战完成", reason)


if __name__ == "__main__":
    unittest.main()
