"""本地 OCR、画面裁剪和消费判断联调。人工文字画面，所有输入、窗口和通道均隔离。"""
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import Mock, patch

import cv2

from app.common.config import config
from app.common.confirmation import raw_ocr, raw_text_required
from app.common.image_utils import ImageUtils
from app.modules.automation import automation
from app.modules.automation.input import Input
from app.modules.collect_supplies.collect_supplies import CollectSuppliesModule
from app.modules.get_reward import task_receipt
from app.modules.ocr.ocr import OCR
from app.modules.shopping.shopping import ShoppingModule
from app.modules.use_power.use_power import UsePowerModule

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
                    self.assertEqual(len(calls), 1 if expected else 0)
                    if expected:
                        self.assertEqual(calls[0].kwargs["confirmed_input"], 42)
                        x, y = calls[0].args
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

    def test_pc_logistics_reuses_lower_row_box_at_both_scales(self):
        auto = self.auto
        for scale in (1, 2):
            with self.subTest(scale=scale):
                auto.move_click.reset_mock()
                auto.mouse_scroll.reset_mock()
                routine = ("常规行动", 391, 1024)
                card = frame(scale, routine, ("后勤获取", 960, 740), ("浴火之战", 958, 820))
                title = ("浴火之战", 132, 209)
                board = frame(scale, title, ("简单", 194, 495), ("普通", 610, 607), ("困难", 1024, 495),
                              ("恐惧", 1440, 607), ("噩梦", 1859, 495))
                target = frame(scale, title, ("恐惧", 57, 607), ("噩梦", 475, 495), ("深渊", 891, 607))
                auto.screenshot.screenshot.side_effect = [
                    frame(scale, routine), card, card, frame(scale), board, board, target, target,
                    frame(scale, ("恢复感知", 1265, 338)),
                ]
                module = UsePowerModule(auto, auto.logger)
                self.assertTrue(module.by_routine_logistics(), module.report_detail)
                self.assertIn("感知不足", module.report_detail)
                auto.mouse_scroll.assert_called_once()
                self.assertEqual(auto.mouse_scroll.call_args.args, (1280 * scale, 720 * scale, -8500))
                self.assertEqual(auto.mouse_scroll.call_args.kwargs["confirmed_input"], 42)
                self.assertEqual(auto.move_click.call_count, 2)
                for c, center in zip(auto.move_click.call_args_list, [(958, 820), (891, 607)]):
                    x, y = c.args
                    self.assertEqual(c.kwargs["confirmed_input"], 42)
                    self.assertLess(abs(x / scale - center[0]), 55)
                    self.assertLess(abs(y / scale - center[1]), 22)
                self.assertFalse(raw_text_required.get())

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
