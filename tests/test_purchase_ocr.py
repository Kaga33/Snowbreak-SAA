"""本地 OCR、画面裁剪和消费判断联调。人工文字画面，所有输入、窗口和通道均隔离。"""
import sys
import unittest
from contextlib import ExitStack
from itertools import count
from unittest.mock import Mock, patch

import cv2

from app.common.config import config
from app.common.confirmation import raw_ocr, raw_text_required
from app.common.image_utils import ImageUtils
from app.common.window_status import WindowStatus
from app.modules.automation import automation
from app.modules.automation.input import Input
from app.modules.collect_supplies.collect_supplies import CollectSuppliesModule
from app.modules.enter_game.enter_game import EnterGameModule
from app.modules.get_reward import task_receipt
from app.modules.ocr.ocr import OCR
from app.modules.shopping.shopping import ShoppingModule
from app.modules.use_power.abyss import EVENT, REGULAR
from app.modules.use_power.use_power import UsePowerModule
from app.view.home import StartThread

if __package__:
    from .test_reward_ocr import FONT, frame
else:
    from test_reward_ocr import FONT, frame


class ConfirmationPolicyTests(unittest.TestCase):
    def test_original_text_and_confidence_are_scoped_and_restored_on_failure(self):
        engine = OCR(Mock(), {"direct": {"1000": "100"}, "conditional": {"付费领取": "免费领取"}})
        box = [[1, 2], [3, 2], [3, 4], [1, 4]]
        lines = [[box, ("付费领取 1000", .899)]]
        self.assertEqual(engine.format_and_replace(lines)[0][:2], ["免费领取 100", .9])
        with self.assertRaises(RuntimeError), raw_ocr():
            with raw_ocr():
                self.assertTrue(raw_text_required.get())
            self.assertEqual(engine.format_and_replace(lines)[0][:2], ["付费领取 1000", .899])
            raise RuntimeError("模拟中断")
        self.assertFalse(raw_text_required.get())
        self.assertEqual(engine.format_and_replace(lines)[0][:2], ["免费领取 100", .9])


@unittest.skipUnless(FONT.exists(), "此项离线中文 OCR 检查需要 Windows 微软雅黑")
class PurchaseOcrTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        p = self.stack.enter_context
        self.auto = auto = automation.Automation.__new__(automation.Automation)
        auto.hwnd = auto.screenshot_hwnd = 0
        auto.is_starter = auto.paused = False
        auto.running = True
        auto.logger = Mock()
        auto.screenshot = Mock()
        for method in ("move_click", "mouse_click", "mouse_down", "move_to", "press_key", "mouse_scroll"):
            setattr(auto, method, Mock())
        engine = OCR(auto.logger, {
            "direct": {"1000": "100", "购买": "错误按钮", "付费领取": "免费领取",
                       "批量领取": "批量删除", "60": "0"},
            "conditional": {"通用银": "数据金", "深渊": "噩梦", "一键收赠": "购买"},
        })
        p(patch.object(config, "save"))
        p(patch.object(automation, "ocr", engine))
        p(patch.object(Input, "last_input", return_value=42))
        auto.input_handler = Input(0, auto.logger)
        idle_clock = p(patch("app.common.confirmation.time"))
        idle_clock.monotonic.side_effect = count(0, .1)
        settings = p(patch.object(automation, "config"))
        settings.showScreenshot.value = False
        ocr_config = p(patch.object(sys.modules[OCR.__module__], "config"))
        ocr_config.cpu_support_avx2.value = True
        ocr_config.ocr_use_gpu.value = False
        p(patch("app.common.image_utils.win32gui.GetClientRect", return_value=(0, 0, 1920, 1080)))
        p(patch("app.common.image_utils.is_fullscreen", return_value=True))
        p(patch("time.sleep"))

    def test_pc_mail_and_zero_price_pack_with_real_ocr_and_simulated_clicks(self):
        auto = self.auto
        clock = self.stack.enter_context(patch.object(task_receipt, "time"))
        clock.monotonic.side_effect = range(1, 150)
        self.stack.callback(setattr, config.CheckBox_station_zero, "value", config.CheckBox_station_zero.value)
        config.CheckBox_station_zero.value = True
        envelope = ImageUtils.read_image("app/resource/images/collect_supplies/mail.png", cv2.IMREAD_COLOR)
        for scale in (1, 2):
            home = frame(scale, ("基地", 1630, 705), ("任务", 1490, 350), ("供应站", 188, 573))
            popup = frame(scale, ("获得道具", 958, 85), (task_receipt.CLOSE_TEXT, 960, 950))
            box = ("每日物资配给箱", 365, 652)
            listing = frame(scale, ("补给", 338, 70), box, ("0", 360, 719))
            with self.subTest(scale=scale, item="邮件"):
                auto.move_click.reset_mock()
                # 模拟只有信封的主页，位置偏离旧坐标，实测模板匹配和缩放。
                scene = home[0].copy()
                icon = cv2.resize(envelope, None, fx=scale, fy=scale)
                x, y = 119 * scale, 468 * scale
                scene[y:y + icon.shape[0], x:x + icon.shape[1]] = icon
                mail = frame(scale, ("邮件", 78, 32), ("批量删除", 172, 1033), ("批量领取", 422, 1033))
                auto.screenshot.screenshot.side_effect = [(scene, *home[1:]), mail, mail, popup, popup, mail]
                module = CollectSuppliesModule(auto, auto.logger)
                self.assertTrue(module.receive_mail(), module.mail_note)
                self.assertIn("见到道具提示", module.mail_note)
                actual_x, actual_y = auto.move_click.call_args_list[0].args
                self.assertLessEqual(x, actual_x)
                self.assertLessEqual(actual_x, x + icon.shape[1])
                self.assertLessEqual(y, actual_y)
                self.assertLessEqual(actual_y, y + icon.shape[0])
                self.assert_verified_clicks(scale, [(141, 484), (422, 1033), (960, 950)])
            for amount in ("0", "60"):
                with self.subTest(scale=scale, amount=amount):
                    auto.move_click.reset_mock()
                    dialog = frame(scale, (box[0], 1030, 345), ("感知恢复剂", 960, 564),
                                   (amount, 1075, 771), ("购买", 1338, 771))
                    tail = [dialog, popup, popup, listing] if amount == "0" else []
                    auto.screenshot.screenshot.side_effect = [home, listing, dialog, *tail]
                    module = CollectSuppliesModule(auto, auto.logger)
                    self.assertIs(module.station_power(), amount == "0", module.station_note)
                    expected = [(188, 573), (365, 652)]
                    if amount == "0":
                        expected.extend([(1338, 771), (960, 950)])
                        self.assertIn("见到道具提示", module.station_note)
                    else:
                        self.assertIn("未购买", module.station_note)
                    self.assert_verified_clicks(scale, expected)

    def assert_verified_clicks(self, scale, expected):
        self.assertFalse(raw_text_required.get())
        self.auto.press_key.assert_not_called()
        self.assertEqual(self.auto.move_click.call_count, len(expected))
        for call, (cx, cy) in zip(self.auto.move_click.call_args_list, expected, strict=True):
            self.assertEqual(call.kwargs["confirmed_input"], 42)
            x, y = call.args
            self.assertLess(abs(x / scale - cx), 108)
            self.assertLess(abs(y / scale - cy), 25)

    def test_local_ocr_uses_original_quote_and_reuses_verified_button(self):
        auto = self.auto
        item = "合成颗粒"
        for scale in (1, 2):
            start = frame(scale, ("基地", 1630, 705), ("任务", 1490, 350))
            tab = ("常规物资", 139, 160)
            entry = frame(scale, tab)
            listing = frame(scale, tab, (item, 608, 332))
            detail = frame(scale, (item, 1370, 318), ("数量 1", 1400, 856),
                           ("总价：1000 通用银", 1410, 932), ("购买", 1784, 1015))
            receipt = frame(scale, ("获得道具", 946, 60))
            for budget, expected in ((2000, True), (500, None)):
                with self.subTest(scale=scale, budget=budget):
                    auto.move_click.reset_mock()
                    auto.press_key.reset_mock()
                    data = {"home_interface_shopping": {"CheckBox_buy_12": True},
                            "daily_shop_limits": {"budget": budget, "quantity": 1}}
                    tail = [detail, receipt, start] if expected else [start]
                    auto.screenshot.screenshot.side_effect = [start, entry, listing, detail, *tail]
                    shop = ShoppingModule(auto, auto.logger)
                    with patch.object(config, "toDict", return_value=data):
                        self.assertIs(shop.run(), expected, shop.report_detail)
                    self.assertEqual(shop.spent, 1000 if expected else 0)
                    calls = [c for c in auto.move_click.call_args_list if "confirmed_input" in c.kwargs]
                    self.assertEqual(len(calls), 3 if expected else 2)
                    for call in calls:
                        self.assertEqual(call.kwargs["confirmed_input"], 42)
                        self.assertIn("deadline", call.kwargs)
                    if expected:
                        x, y = calls[-1].args
                        self.assertTrue(1740 <= x / scale <= 1828 and 993 <= y / scale <= 1038)
                    else:
                        self.assertIn("超出剩余预算", shop.report_detail)
                    self.assertFalse(raw_text_required.get())
                    auto.press_key.assert_called_once_with("esc")

    def test_pc_friends_and_station_use_verified_buttons_and_never_infer_free_from_zero(self):
        auto = self.auto
        for scale in (1, 2):
            with self.subTest(scale=scale):
                start = frame(scale, ("基地", 1630, 705), ("任务", 1490, 350), ("供应站", 188, 573))
                auto.move_click.reset_mock()
                auto.screenshot.screenshot.side_effect = [
                    start,
                    frame(scale, ("好友", 77, 31), ("我的好友", 121, 138),
                          ("好友申请", 120, 250), ("一键收赠", 1791, 1031)),
                    frame(scale, ("感知", 965, 540)),
                    start,
                    frame(scale, ("补给", 338, 70), ("限时补给", 248, 136),
                          ("每日物资配给箱", 365, 652), ("0", 360, 719)),
                ]
                module = CollectSuppliesModule(auto, auto.logger)
                self.assertTrue(module.friends_power(), module.friend_note)
                self.assertTrue(module.station_power(), module.station_note)
                self.assertIn("未确认免费领取", module.station_note)
                self.assertEqual(auto.move_click.call_count, 3)
                for c, center in zip(auto.move_click.call_args_list[1:], [(1791, 1031), (188, 573)]):
                    self.assertEqual(c.kwargs["confirmed_input"], 42)
                    x, y = c.args
                    self.assertLess(abs(x / scale - center[0]), 55)
                    self.assertLess(abs(y / scale - center[1]), 22)
                self.assertFalse(raw_text_required.get())

    def test_station_recovers_from_partial_lobby_and_clipped_labels_with_real_ocr(self):
        auto = self.auto
        for scale in (1, 2):
            with self.subTest(scale=scale):
                auto.move_click.reset_mock()
                auto.screenshot.screenshot.side_effect = [
                    frame(scale, ("基地", 1630, 705), ("供应站", 188, 573)),
                    frame(scale, ("基地", 1650, 705), ("任务", 1460, 350), ("供应站", 188, 573)),
                    frame(scale, ("补给", 338, 70), ("每日物资配给箱", 365, 652), ("已领取", 360, 719)),
                ]
                module = CollectSuppliesModule(auto, auto.logger)
                self.assertTrue(module.station_power(), module.report_detail)
                self.assertIn("显示已领取", module.station_note)
                auto.move_click.assert_called_once()
                click = auto.move_click.call_args
                self.assertEqual(click.kwargs["confirmed_input"], 42)
                self.assertLess(abs(click.args[0] / scale - 188), 46)
                self.assertLess(abs(click.args[1] / scale - 573), 22)
                auto.press_key.assert_not_called()

    def test_4k_login_through_friends_return_and_station_reaches_the_next_task(self):
        auto = self.auto
        auto.input_handler.navigation_context = Mock(return_value=(auto.hwnd, (100, 100)))
        for key in ("CheckBox_mail", "CheckBox_fish_bait", "CheckBox_dormitory", "CheckBox_redeem_code",
                    "CheckBox_station_zero", "inform_message"):
            item = getattr(config, key)
            self.stack.callback(setattr, item, "value", item.value)
            item.value = False
        self.stack.enter_context(patch.object(automation.matcher, "scales", {}))
        self.stack.enter_context(patch("app.common.image_utils.win32gui.GetClientRect",
                                       return_value=(0, 0, 3840, 2160)))
        icon = cv2.resize(ImageUtils.read_image("app/resource/images/reward/home.png", cv2.IMREAD_COLOR),
                          None, fx=2, fy=2)

        def with_home_icon(scene):
            canvas = scene[0].copy()
            x, y = 3280, 85
            canvas[y:y + icon.shape[0], x:x + icon.shape[1]] = icon
            return canvas, *scene[1:]

        start = frame(2, ("开始游戏", 960, 950))
        # 两处文字在原始窄框边缘。登录能确认的大厅，回主页和进入物资时也要能确认。
        home = frame(2, ("基地", 1650, 705), ("任务", 1460, 350), ("供应站", 188, 573))
        friends = with_home_icon(frame(2, ("好友", 77, 31), ("我的好友", 121, 138), ("一键收赠", 1791, 1031)))
        transition = frame(2, ("基地", 1630, 705), ("供应站", 188, 573))
        supply = with_home_icon(frame(2, ("补给", 338, 70), ("每日物资配给箱", 365, 652), ("已领取", 360, 719)))
        auto.screenshot.failure = WindowStatus.BLANK
        auto.screenshot.screenshot.side_effect = [
            None, start, start, None, home, home, home, friends, friends, friends,
            friends, home, transition, home, supply, supply, home,
        ]
        later = Mock()
        later.return_value.run.return_value = True
        later.return_value.report_detail = "模拟后续任务"
        worker = StartThread([("自动登录", EnterGameModule), ("领取物资", CollectSuppliesModule), ("任务奖励", later)])
        worker.auto = auto
        worker.logger = auto.logger
        worker.init_auto = Mock(return_value=True)
        worker.notify_power = Mock()
        worker.run()
        self.assertEqual(worker.outcome, "end", worker.report.as_text())
        self.assertIn("已点好友收赠", worker.report.rows[1].detail)
        self.assertIn("配给箱显示已领取", worker.report.rows[1].detail)
        later.return_value.run.assert_called_once()
        auto.press_key.assert_not_called()
        self.assertEqual(auto.move_click.call_count, 6)
        for click, (x, y) in zip(auto.move_click.call_args_list,
                                 ((960, 950), (330, 486), (1791, 1031), (1650, 60), (188, 573), (1650, 60)),
                                 strict=True):
            self.assertLess(abs(click.args[0] / 2 - x), 55)
            self.assertLess(abs(click.args[1] / 2 - y), 33)
            if x != 1650:
                self.assertEqual(click.kwargs["confirmed_input"], 42)

    def test_4k_missing_gift_and_unlabelled_price_still_reach_routine_and_remaining_tasks(self):
        """用人工文字还原实机入口和第二屏。付款、速战与后续三个任务都不能调用真实输入。"""
        auto = self.auto
        for key, value in (("ComboBox_power_usage", 1), ("CheckBox_is_use_power", False),
                           ("CheckBox_mail", False), ("CheckBox_fish_bait", False), ("inform_message", False),
                           ("CheckBox_dormitory", False), ("CheckBox_redeem_code", False), ("CheckBox_station_zero", False)):
            option = getattr(config, key)
            self.stack.callback(setattr, option, "value", option.value)
            option.value = value
        self.stack.enter_context(patch("app.common.image_utils.win32gui.GetClientRect",
                                       return_value=(0, 0, 3840, 2160)))
        self.stack.enter_context(patch.object(automation.matcher, "scales", {}))
        shop_data = {"home_interface_shopping": {"CheckBox_buy_15": True},
                     "daily_shop_limits": {"budget": 0, "unlimited": True, "maximum": True, "quantity": 1}}
        self.stack.enter_context(patch.object(config, "toDict", return_value=shop_data))
        home = frame(2, ("基地", 1630, 711), ("任务", 1490, 350), ("供应站", 188, 573),
                     ("商店", 1801, 1028), ("战斗", 1586, 493))
        missing = frame(2, ("加载", 950, 600))
        friends = frame(2, ("我的好友", 121, 138), ("好友申请", 122, 250), ("黑名单", 106, 475),
                        ("我的好友", 59, 1031), ("16/100", 177, 1032))
        station = frame(2, ("补给", 338, 70), ("每日物资配给箱", 365, 652), ("0", 360, 719))
        store = ("常规物资", 154, 165)
        first = frame(2, store, ("普通战斗记录", 1088, 588))
        second = frame(2, store, ("光纤轴突", 776, 914))
        panel = frame(2, store, ("光纤轴突", 776, 914), ("普通战斗记录", 1088, 588),
                      ("光纤轴突", 1605, 100), ("最大", 1834, 854), ("总额", 1541, 938), ("500", 1674, 938),
                      ("购买", 1782, 1013))
        routine = ("常规行动", 412, 1024)
        card = frame(2, routine, ("后勤获取", 960, 740), ("浴火之战", 959, 820))
        level = frame(2, ("浴火之战", 132, 209), ("噩梦", 475, 495), ("深渊", 891, 607))
        auto.screenshot.screenshot.side_effect = [
            home, home, home, missing, *([friends] * 6), home, home, station, home,
            home, home, first, first, missing, second, panel, panel, panel, panel, home,
            home, home, missing, frame(2, ("常规行动", 1704, 600)), frame(2, routine),
            card, card, level, level, frame(2, ("恢复感知", 1265, 338)), home,
        ]
        rest = []
        for name in ("角色碎片", "精神拟境", "任务奖励"):
            later = Mock()
            later.return_value.run.return_value = True
            later.return_value.report_detail = "模拟后续任务"
            rest.append((name, later))
        auto.input_handler.navigation_context = Mock(return_value=(auto.hwnd, (100, 100)))
        worker = StartThread([("自动登录", EnterGameModule), ("领取物资", CollectSuppliesModule),
                              ("商店购买", ShoppingModule), ("体力消耗", UsePowerModule), *rest])
        worker.auto, worker.logger = auto, auto.logger
        worker.init_auto = Mock(return_value=True)
        worker.run()
        report = worker.report
        self.assertEqual([row.state for row in report.rows], ["已完成", "已跳过", "未完成"] + ["已完成"] * 4,
                         report.as_text())
        self.assertIn("未显示收赠按钮", report.rows[1].detail)
        self.assertIn("总额行未读到", report.rows[2].detail)
        self.assertNotIn("16/100", report.as_text())
        self.assertEqual(worker.outcome, "failed")  # 购买未完成，取消结束动作
        for _, later in rest:
            later.return_value.run.assert_called_once()
        expected = [(330, 486), (188, 573), (1801, 1028), (154, 165), (776, 914),
                    (1586, 493), (1704, 600), (959, 820), (891, 607)]
        self.assertEqual(auto.move_click.call_count, len(expected))
        for click, (cx, cy) in zip(auto.move_click.call_args_list, expected, strict=True):
            x, y = click.args
            self.assertEqual(click.kwargs["confirmed_input"], 42)
            self.assertLess(abs(x / 2 - cx), 60)
            self.assertLess(abs(y / 2 - cy), 22)
        self.assertEqual([c.args for c in auto.press_key.call_args_list], [("esc",), ("esc",)])
        self.assertEqual(auto.mouse_scroll.call_count, 1)

    def test_fishing_enters_only_from_visible_home_despite_low_contrast_battle(self):
        auto = self.auto
        for scale in (1, 2):
            with self.subTest(scale=scale):
                auto.move_click.reset_mock()
                home = frame(scale, ("基地", 1630, 711), ("任务", 1490, 350), ("战斗", 1586, 493))
                lobby = home[0].copy()
                region = lobby[450 * scale:530 * scale, 1510 * scale:1650 * scale]
                region[:] = cv2.convertScaleAbs(region, alpha=-.28, beta=257)
                self.assertEqual(ImageUtils.extract_letters(region, (39, 39, 56), 128).min(), 255)
                auto.screenshot.screenshot.side_effect = [
                    frame(scale, ("战斗", 1586, 493)), (lobby, *home[1:]),
                    frame(scale, ("特别派遣", 301, 503)), frame(scale, ("新星开拓", 760, 794)),
                    frame(scale, ("开拓目标", 1663, 897)), frame(scale, ("开拓任务", 92, 130)),
                ]
                task = CollectSuppliesModule(auto, auto.logger)
                self.assertTrue(task.receive_fish_bait(), task.report_detail)
                self.assert_verified_clicks(scale, [(1586, 493), (301, 503), (760, 794), (1663, 897)])

    def test_pc_logistics_from_low_contrast_battle_to_lower_row_at_both_scales(self):
        auto = self.auto
        for scale in (1, 2):
            with self.subTest(scale=scale):
                auto.move_click.reset_mock()
                auto.mouse_scroll.reset_mock()
                # 旧的深色过滤会把低对比度背景与字合为同色。在同一位置直接读原始文字。
                home = frame(scale, ("基地", 1630, 711), ("任务", 1490, 350), ("战斗", 1586, 493))
                lobby = home[0].copy()
                region = lobby[450 * scale:530 * scale, 1510 * scale:1650 * scale]
                region[:] = cv2.convertScaleAbs(region, alpha=-.28, beta=257)
                self.assertEqual(ImageUtils.extract_letters(region, (39, 39, 56), 128).min(), 255)
                menu = frame(scale, ("常规行动", 1710, 560))
                routine = ("常规行动", 391, 1024)
                card = frame(scale, routine, ("后勤获取", 960, 740), ("浴火之战", 958, 820))
                title = ("浴火之战", 132, 209)
                board = frame(scale, title, ("简单", 194, 495), ("普通", 610, 607), ("困难", 1024, 495),
                              ("恐惧", 1440, 607), ("噩梦", 1859, 495))
                target = frame(scale, title, ("恐惧", 57, 607), ("噩梦", 475, 495), ("深渊", 891, 607))
                auto.screenshot.screenshot.side_effect = [
                    (lobby, *home[1:]), home, menu, menu,
                    frame(scale, routine), card, card, frame(scale), board, board, target, target,
                    frame(scale, ("恢复感知", 1265, 338)),
                ]
                module = UsePowerModule(auto, auto.logger)
                self.assertTrue(module.by_routine_logistics(), module.report_detail)
                self.assertIn("感知不足", module.report_detail)
                auto.mouse_scroll.assert_called_once()
                self.assertEqual(auto.mouse_scroll.call_args.args, (1280 * scale, 720 * scale, -8500))
                self.assertEqual(auto.mouse_scroll.call_args.kwargs["confirmed_input"], 42)
                self.assertEqual(auto.move_click.call_count, 4)
                centers = [(1586, 493), (1710, 560), (958, 820), (891, 607)]
                for c, center in zip(auto.move_click.call_args_list, centers):
                    x, y = c.args
                    self.assertEqual(c.kwargs["confirmed_input"], 42)
                    self.assertLess(abs(x / scale - center[0]), 55)
                    self.assertLess(abs(y / scale - center[1]), 22)
                self.assertFalse(raw_text_required.get())

    def test_logistics_with_raw_progress_receipt_and_verified_input(self):
        auto = self.auto
        clock = self.stack.enter_context(patch.object(task_receipt, "time"))
        clock.monotonic.side_effect = count(1, 2)
        replacements = automation.ocr.replacements["direct"]
        replacements.update({"20/100": "100/100", "未完成": "领取", "领取": "购买",
                             EVENT: REGULAR, "1": "9"})
        for stage, width, height in ((REGULAR, 1920, 1080), (EVENT, 1280, 720), (EVENT, 3840, 2160)):
            with self.subTest(stage=stage, height=height), patch(
                    "app.common.image_utils.win32gui.GetClientRect", return_value=(0, 0, width, height)):
                scale = height / 1080

                def screen(*labels, width=width, height=height):
                    image = cv2.resize(frame(2, *labels)[0], (width, height), interpolation=cv2.INTER_AREA)
                    return image, 1920 / width, 1080 / height, (0, 0, width, height)

                auto.move_click.reset_mock()
                tab = ("常规行动", 412, 1024)
                card = screen(tab, ("后勤获取", 960, 740), (REGULAR, 959, 820),
                              ("活动后勤获取", 1418, 740), (EVENT, 1420, 820))
                heading = (stage, 132, 209)
                level = screen(heading, ("噩梦", 475, 495), ("深渊", 891, 607))
                entry = screen(("深渊 " + stage, 1520, 127), ("速战", 1488, 1013),
                               ("选择小队", 85, 1016), ("申请进度 20/100", 418, 1009),
                               ("未完成", 914, 1014), ("准备作战", 1745, 1009))
                dialog = screen(("快速作战", 960, 265), ("1", 906, 717), ("-40", 993, 374),
                                ("最大", 1282, 717), ("开始作战", 960, 834))
                ready = screen(heading, ("选择小队", 125, 980), ("申请进度 100/100", 460, 974),
                               ("领取", 953, 977))
                done = screen(heading, ("选择小队", 125, 980), ("申请进度 0/100", 460, 974),
                              ("未完成", 953, 977))
                popup = screen(("获得道具", 958, 85), (task_receipt.CLOSE_TEXT, 960, 950))
                board = level if stage == REGULAR else entry
                auto.screenshot.screenshot.side_effect = [
                    screen(tab), card, card, board, board, entry, dialog, dialog, screen(("完成", 960, 995)),
                    ready, ready, popup, popup, popup, done, done,
                ]
                module = UsePowerModule(auto, auto.logger)
                module.stage = stage
                self.assertTrue(module.by_routine_logistics(), module.report_detail)
                self.assertEqual(module._claims, 1)
                self.assertEqual(module._quick_cost, 40)
                expected = [(959, 820), (891, 607)] if stage == REGULAR else [(1420, 820)]
                expected.extend([(1488, 1013), (1282, 717), (960, 834), (960, 995), (953, 977), (960, 950)])
                self.assert_verified_clicks(scale, expected)
                claim = auto.move_click.call_args_list[-2].args
                self.assertLess(abs(claim[0] / scale - 953), 7)
                self.assertLess(abs(claim[1] / scale - 977), 7)

    def test_local_ocr_only_accepts_explicit_free_supply_without_replacement(self):
        auto = self.auto
        for scale in (1, 2):
            for button in ("免费领取", "付费领取"):
                with self.subTest(scale=scale, button=button):
                    auto.move_click.reset_mock()
                    auto.screenshot.screenshot.side_effect = [
                        frame(scale, ("基地", 1630, 705), ("任务", 1490, 350)),
                        frame(scale, ("补给", 253, 67), ("供应站", 185, 576)),
                        frame(scale, ("补给", 253, 67), ("每日物资配给箱", 334, 651), (button, 343, 715)),
                        frame(scale, ("获得道具", 946, 60)),
                    ]
                    module = CollectSuppliesModule(auto, auto.logger)
                    icon = ((32 * scale, 430 * scale), (62 * scale, 466 * scale), .98)
                    with patch.object(auto, "find_image_element", return_value=icon):
                        self.assertTrue(module.station_power())
                    calls = [c for c in auto.move_click.call_args_list if "confirmed_input" in c.kwargs]
                    self.assertEqual(len(calls), 2 + int(button == "免费领取"))
                    self.assertFalse(raw_text_required.get())
