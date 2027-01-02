"""体力消耗的两条路线与申请回执。仅使用构造的原始文字框，所有输入均为记录。"""
import unittest
from unittest.mock import Mock, patch

from app.common.confirmation import ConfirmationInterrupted, DeliveryUncertain, raw_ocr
from app.common.screen_labels import crop
from app.modules.use_power.abyss import EVENT, REGULAR
from app.modules.use_power.application import DETAIL as TITLE_AREA
from app.modules.use_power.application import (
    PANEL,
    quick_entry,
    read_application,
    read_stage,
)

if __package__:
    from . import test_daily_tasks as game
else:
    import test_daily_tasks as game

CARDS = {"visible": [*game.CARD["visible"], ("活动后勤获取", 1418, 740), (EVENT, 1420, 820)]}
ENTRY = (game.ROUTINE, CARDS, CARDS)
DETAIL = {"visible": [(EVENT, 1516, 117), ("速战", 1488, 1013)]}
BATTLE = (game.QUICK_DIALOG, game.QUICK_DIALOG, {"buttons": ["完成"]})


def panel(stage, value=100, button="领取", *, shift=0):
    return {"visible": [
        (stage, 132, 209), ("选择小队", 120 + shift, 980),
        (f"申请进度 {value}/100", 460 + shift, 974), (button, 948 + shift, 978),
    ]}


def detail_panel(stage=EVENT, value=20, button="未完成"):
    # 右上关卡标题、左下申请栏和右下速战同屏。左下细体标题不是可靠的文字框。
    return {"visible": [
        ("深渊 " + stage, 1520, 127), (stage[:2] + "之占战", 125, 717),
        ("选择小队", 85, 1016), (f"申请进度 {value}/100", 418, 1009), (button, 914, 1014),
        ("速战", 1488, 1009), ("准备作战", 1745, 1009),
    ]}


class LogisticsApplicationTests(unittest.TestCase):
    setUp = game.DailyTasksTests.setUp

    def task(self, stage, *frames):
        self.config.ComboBox_power_usage.value = 2 if stage == EVENT else 1
        auto = game.Frames(*frames)
        auto.click_element_with_pos = Mock(wraps=auto.click_element_with_pos)
        return self.power(auto, self.log), auto

    def test_both_routes_claim_before_and_after_battle_without_changing_team(self):
        for stage, route in ((REGULAR, (*game.LOGISTICS_STAGE, game.QUICK_ENTRY)),
                             (EVENT, (*ENTRY, DETAIL, DETAIL, DETAIL))):
            with self.subTest(stage=stage):
                ready = panel(stage, 120, "可领取")
                done = panel(stage, 20, "未完成")
                before = (*route[:3], ready, ready, ready, done, done, *route[3:])
                task, auto = self.task(stage, *before, *BATTLE, {"buttons": ["接收"]},
                                       ready, ready, done, done)
                self.assertTrue(task.run(), task.report_detail)
                self.assertIn(stage, task.report_detail)
                self.assertIn("进度减少 2 次", task.report_detail)
                self.assertIn("240 感知", task.report_detail)
                self.assertNotIn("到账", task.report_detail)
                self.assertFalse(task.halt_queue)
                levels = ["深渊"] if stage == REGULAR else []
                self.assertEqual(auto.actions, [
                    "home", stage, (948, 978), *levels, "速战", "最大", "开始作战", "完成", "接收",
                    (948, 978), "home",
                ])
                for call in auto.click_element_with_pos.call_args_list:
                    self.assertEqual(call.kwargs["action"], "verified_click")
                    self.assertGreater(call.kwargs["deadline"], 0)

    def test_direct_event_detail_uses_its_own_title_and_visible_application(self):
        # 和申请栏同页的速战，标题在小队上方，右边没有单独的关卡标题。
        done = panel(EVENT, 20, "未完成")
        done["visible"][0] = (EVENT, 159, 680)
        detail = {"visible": [*done["visible"], ("速战", 1488, 1013)]}
        task, auto = self.task(EVENT, game.ROUTINE, game.ROUTINE, game.ROUTINE, CARDS, CARDS,
                               detail, detail, detail, *BATTLE, done, done)
        self.assertTrue(task.run(), task.report_detail)
        self.assertEqual(auto.actions, ["home", EVENT, "速战", "最大", "开始作战", "完成", "home"])
        self.assertIn("申请进度未满", task.report_detail)
        auto.verified_scroll.assert_called_once()

    def test_same_frame_detail_title_allows_sweep_with_incomplete_application(self):
        detail = detail_panel()
        post = detail_panel(value=40)
        dialog = {"visible": [*game.QUICK_DIALOG["visible"][:-2], ("1", 906, 717), ("-40", 993, 374)]}
        task, auto = self.task(EVENT, *ENTRY, detail, detail, detail, dialog, dialog, {"buttons": ["完成"]},
                               post, post)
        self.assertTrue(task.run(), task.report_detail)
        self.assertIn("40 感知", task.report_detail)
        self.assertEqual(auto.actions, ["home", EVENT, "速战", "最大", "开始作战", "完成", "home"])
        auto.click_element_with_pos.assert_not_called()

    def test_same_frame_title_and_claim_are_checked_independently_on_both_routes(self):
        for stage, route in ((EVENT, (*ENTRY, DETAIL, DETAIL)), (REGULAR, game.LOGISTICS_STAGE)):
            with self.subTest(stage=stage):
                ready, done = detail_panel(stage, 100, "可领取"), detail_panel(stage, 0)
                task, auto = self.task(stage, *route, detail_panel(stage), *BATTLE, ready, ready, done, done)
                self.assertTrue(task.run(), task.report_detail)
                self.assertEqual(auto.actions[-3:], ["完成", (914, 1014), "home"])
                self.assertIn("进度减少 1 次", task.report_detail)

    def test_detail_cannot_override_wrong_stage_incomplete_panel_or_conflicting_labels(self):
        rows = detail_panel()["visible"]
        for bad in (rows[1:], detail_panel(REGULAR)["visible"], [*rows, (REGULAR, 104, 718)],
                    [*rows, ("普通", 1390, 110)], [*rows, ("充值", 1500, 760)],
                    rows[:3] + rows[4:], rows[:4] + rows[5:], detail_panel(value=100)["visible"],
                    detail_panel(button="领取")["visible"], [*rows, ("申请进度100/100", 423, 1009)]):
            with self.subTest(bad=bad):
                task, auto = self.task(EVENT, *ENTRY, *([{"visible": bad}] * 10))
                self.assertFalse(task.run())
                self.assertEqual(auto.actions, ["home", EVENT])

    def test_detail_must_be_strong_and_reread_progress_must_match_in_full(self):
        panel_area, title_area = crop(PANEL), crop(TITLE_AREA)
        for score, broad, narrow, expected in (
                (.89, "申请进度20/100", 20, False),
                (1, "电请进度20/100", 20, True),
                (1, "?申请进度20/100", 20, True),
                (1, "电请进度120/100", 20, False),
                (1, "电请进度20/100", 100, False),
                (1, "电请进度20/100", "2O", False),
                (1, "电请进度20/1000", 20, False)):
            with self.subTest(score=score, broad=broad, narrow=narrow):
                auto = game.Frames(detail_panel(value=narrow, button="领取" if narrow == 100 else "未完成"))
                auto.take_screenshot()

                def read_labels(*, crop, read=auto.read_text_from_crop, score=score, broad=broad, **kwargs):
                    rows = read(crop=crop, **kwargs)
                    for row in rows:
                        if crop == title_area:
                            row[1] = score
                        if crop == panel_area and row[0].startswith("申请进度"):
                            row[0] = broad
                    return rows

                auto.read_text_from_crop = read_labels
                view = read_stage(auto, EVENT)
                self.assertEqual(bool(quick_entry(auto, view)), expected)
                self.assertEqual(bool(view and view.application), expected)

    def test_event_map_never_uses_regular_card_and_difficulty(self):
        event_map = {"visible": [(EVENT, 132, 209), *game.LAST_MAP["visible"][1:]]}
        task, auto = self.task(EVENT, *ENTRY, event_map, event_map, DETAIL, {"visible": ["恢复感知"]})
        self.assertTrue(task.run(), task.report_detail)
        self.assertEqual(auto.actions, ["home", EVENT, "深渊", "速战", "esc", "home"])
        for bad in (game.LAST_MAP, game.QUICK_ENTRY, {"visible": [("速战", 1488, 1013)]},
                    {"visible": [(EVENT, 1516, 117), ("普通", 1390, 100), ("速战", 1488, 1013)]},
                    {"visible": [*DETAIL["visible"], (REGULAR, 1558, 143)]}):
            task, auto = self.task(EVENT, *ENTRY, *([bad] * 10))
            self.assertFalse(task.run())
            self.assertEqual(auto.actions, ["home", EVENT])

    def test_event_card_requires_same_column_exact_name_category_tab_and_stability(self):
        for bad in (CARDS["visible"][1:], [*game.CARD["visible"], (EVENT, 1420, 820)],
                    [*CARDS["visible"][:-1], (EVENT, 959, 820)], [*CARDS["visible"], (EVENT, 1700, 820)],
                    [*CARDS["visible"], ("购买", 100, 742)], [*CARDS["visible"], ("后勤获取", 1418, 740)],
                    [*CARDS["visible"][:-1], ("活动炼心之战", 1420, 820)]):
            task, auto = self.task(EVENT, game.ROUTINE, CARDS, *([{"visible": bad}] * 10))
            self.assertFalse(task.run())
            self.assertEqual(auto.actions, ["home"])

    def test_event_cost_must_match_before_submitting_any_sweep(self):
        wrong = {"visible": [*game.QUICK_DIALOG["visible"][:-1], ("-120", 1010, 374)]}
        for bad in (wrong, {"visible": ["购买"]}, None):
            task, auto = self.task(EVENT, *ENTRY, DETAIL, DETAIL, DETAIL, game.QUICK_DIALOG, bad)
            self.assertFalse(task.run())
            self.assertEqual(auto.actions, ["home", EVENT, "速战", "最大"])

    def test_wrong_stage_in_either_header_blocks_clicks_and_approval(self):
        conflict = {"visible": [*DETAIL["visible"], game.HEADING]}
        task, auto = self.task(EVENT, *ENTRY, *([conflict] * 10))
        self.assertFalse(task.run())
        self.assertEqual(auto.actions, ["home", EVENT])
        for prefix in ((), (game.QUICK_DIALOG,)):
            changed = {"visible": [*game.QUICK_DIALOG["visible"], ("深渊浴火之战", 1516, 117)]}
            task, auto = self.task(EVENT, *ENTRY, DETAIL, DETAIL, DETAIL, *prefix, changed)
            self.assertFalse(task.run())
            self.assertNotIn("开始作战", auto.actions)
            self.assertEqual(auto.actions.count("最大"), len(prefix))
            task, auto = self.task(EVENT, *ENTRY, DETAIL, DETAIL, DETAIL, *prefix, dict(game.QUICK_DIALOG, stamp=2))
            with self.assertRaises(ConfirmationInterrupted):
                task.run()
            self.assertNotIn("开始作战", auto.actions)

    def test_partial_panel_cannot_authorize_result_acceptance_or_claim(self):
        for bad in (panel(REGULAR, "?0", "接收", shift=62),
                    {"visible": [*panel(REGULAR)["visible"], (EVENT, 1516, 117)]}):
            bad["buttons"] = [("接收", 1010, 978)]
            task, auto = self.task(REGULAR, *game.LOGISTICS_STAGE, game.QUICK_ENTRY, *BATTLE, *([bad] * 12))
            self.assertFalse(task.run())
            self.assertIn("未确认申请状态", task.report_detail)
            self.assertNotIn("接收", auto.actions)
            auto.click_element_with_pos.assert_not_called()

    def test_waits_for_progress_and_button_to_update_after_completion(self):
        ready = panel(EVENT)
        done = panel(EVENT, 0, "未完成")
        task, auto = self.task(EVENT, *ENTRY, DETAIL, DETAIL, DETAIL, *BATTLE, {}, {}, {},
                               panel(EVENT, 100, "未完成"), ready, ready, done, done)
        self.assertTrue(task.run(), task.report_detail)
        self.assertEqual(auto.actions.count((948, 978)), 1)

    def test_wrong_progress_and_nearby_or_disabled_buttons_are_not_claimable(self):
        for bad in (panel(EVENT, 20, "未完成"), panel(EVENT, 20), panel(EVENT, 100, "未完成"),
                    panel(REGULAR), panel(EVENT, 100, "一键领取"), panel(EVENT, 100, "领取活动奖励"),
                    panel(EVENT, "O100"), panel(EVENT, "1O0"), panel(EVENT, "1000元"),
                    {"visible": panel(EVENT)["visible"][1:]},
                    {"visible": [*panel(EVENT)["visible"], ("领取", 1255, 980)]},
                    {"visible": [*panel(EVENT)["visible"], ("兑换", 460, 640)]},
                    {"visible": [*panel(EVENT)["visible"], ("申请进度20/100", 460, 976)]},
                    {"visible": [*panel(EVENT)["visible"][:-1], ("领取", 1345, 978)]}):
            auto = game.Frames(bad)
            auto.take_screenshot()
            value = read_application(auto, EVENT)
            self.assertFalse(value and value.ready, bad)
        auto = game.Frames(panel(EVENT))
        auto.scale_y = 1.2
        auto.take_screenshot()
        self.assertIsNone(read_application(auto, EVENT))

    def test_changed_frame_cancel_or_input_during_claim_prevents_press(self):
        ready = panel(REGULAR)
        for bad in (panel(REGULAR, 120), panel(REGULAR, shift=25), panel(EVENT),
                    {"visible": [*ready["visible"], ("支付", 980, 340)]}, None):
            task, auto = self.task(REGULAR, *ENTRY, ready, bad)
            self.assertFalse(task.run())
            self.assertEqual(auto.actions, ["home", REGULAR])
        task, auto = self.task(REGULAR, *ENTRY, ready, dict(ready, stamp=2))
        with self.assertRaises(ConfirmationInterrupted):
            task.run()
        self.assertEqual(auto.actions, ["home", REGULAR])
        task, auto = self.task(REGULAR, *ENTRY, ready, ready)
        auto.click_element_with_pos.side_effect = DeliveryUncertain()
        with self.assertRaises(DeliveryUncertain):
            task.run()
        self.assertTrue(task.halt_queue)
        auto.click_element_with_pos.assert_called_once()

    def test_dropped_or_unconfirmed_result_cannot_retry_claim_or_spend(self):
        ready = panel(EVENT)
        for tail in ((None,), ({"visible": ["购买"]},), (ready,) * 24, (panel(REGULAR, 0, "未完成"),) * 24):
            task, auto = self.task(EVENT, *ENTRY, ready, ready, *tail)
            self.assertFalse(task.run())
            self.assertTrue(task.halt_queue)
            self.assertIn("结果未确认", task.report_detail)
            self.assertEqual(auto.actions, ["home", EVENT, (948, 978)])

    def test_stale_panel_after_confirmed_decrease_is_never_clicked_again(self):
        ready, done = panel(EVENT), panel(EVENT, 0, "未完成")
        task, auto = self.task(EVENT, *ENTRY, ready, ready, done, done, ready)
        self.assertFalse(task.run())
        auto.click_element_with_pos.assert_called_once()

    def test_only_confirmed_new_progress_allows_second_reward(self):
        first, second, done = panel(REGULAR, 200), panel(REGULAR), panel(REGULAR, 0, "未完成")
        task, auto = self.task(REGULAR, *game.LOGISTICS_STAGE, game.QUICK_ENTRY, *BATTLE,
                               first, first, second, second, second, second, done, done)
        self.assertTrue(task.run())
        self.assertEqual(auto.actions.count((948, 978)), 2)
        self.assertIn("进度减少 2 次", task.report_detail)

    def test_expired_check_no_press_and_stop_during_receipt_cancels_queue(self):
        task, auto = self.task(EVENT, panel(EVENT), panel(EVENT))
        auto.take_screenshot()
        with raw_ocr():
            self.assertFalse(task._claim(read_application(auto, EVENT), 0))
        auto.click_element_with_pos.assert_not_called()
        task, auto = self.task(EVENT, *ENTRY, panel(EVENT), panel(EVENT), {})
        with (patch("app.modules.get_reward.task_receipt.TaskReceipt.update", side_effect=RuntimeError("已停止")),
              self.assertRaisesRegex(RuntimeError, "已停止")):
            task.run()
        self.assertTrue(task.halt_queue)
        auto.click_element_with_pos.assert_called_once()
