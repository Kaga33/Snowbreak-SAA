"""日常清单、限额和执行报告的离线集成检查，所有系统与游戏动作均隔离。"""
import json
import os
import sys
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QEvent, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from app.common.config import config
from app.common.daily_report import RunReport
from app.common.operative_release import LATEST_FIRST
from app.common.operatives import OPERATIVES, SLOT_KEYS
from app.common.window_status import CaptureError, WindowStatus
from app.modules.shopping.shopping import GOODS
from app.view import home, main_window
from app.view.main_window import MainWindow


class DailyModes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["daily-modes"])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        enter = self.stack.enter_context
        enter(patch.object(sys, "argv", ["daily-modes"]))
        enter(patch.object(home.Home, "redirectOutput"))
        enter(patch("app.view.main_window.setThemeColor"))
        self.save = enter(patch.object(config, "save"))
        self.log = enter(patch.object(home, "logger"))
        self.error = enter(patch.object(home.InfoBar, "error"))
        self.warn = enter(patch.object(home.InfoBar, "warning"))
        self.init = enter(patch.object(home.StartThread, "init_auto", return_value=False))
        self.window = enter(patch.object(home, "is_exist_snowbreak", side_effect=AssertionError("no window")))
        self.launch = enter(patch.object(home, "subprocess")).Popen
        self.launch.side_effect = AssertionError("no launch")
        self.post = enter(patch.object(home.win32gui, "PostMessage", side_effect=AssertionError("no real input")))
        self.after = enter(patch.object(home.Home, "after_finish"))
        self.temp = Path(enter(TemporaryDirectory()))
        self.path = self.temp / "log" / "daily" / "latest.json"
        defaults = dict.fromkeys((key for key, _, _ in home.DAILY_TASKS), False)
        defaults.update(dict.fromkeys(SLOT_KEYS, ""))
        defaults.update({key: False for goods in GOODS.values() for key in goods})
        defaults.update(collect_only=False, character_order=0, shop_maximum=False, shop_unlimited=False,
                        shop_budget=0, shop_quantity=1,
                        CheckBox_open_game_directly=False, auto_start_task=False, LineEdit_game_directory="./",
                        CheckBox_mail=False, CheckBox_station_zero=False, CheckBox_fish_bait=False, CheckBox_dormitory=False,
                        CheckBox_redeem_code=False, import_codes=[], used_codes=[],
                        ComboBox_after_use=0, ComboBox_power_usage=0, CheckBox_is_use_chip=False,
                        CheckBox_is_use_power=False, server_interface=0, enter_interface=1, inform_message=False)
        for key, value in defaults.items():
            option = getattr(config, key)
            self.stack.callback(setattr, option, "value", option.value)
            option.value = value

    def page(self):
        page = home.Home("DailyModes")
        page.report_path = self.path
        page.setAttribute(Qt.WA_DontShowOnScreen)
        page.resize(1117, 751)
        page.show()
        self.app.processEvents()
        self.stack.callback(self.dispose, page)
        return page

    @staticmethod
    def dispose(page):
        page.hide()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def worker(self, tasks, report=None):
        worker = home.StartThread(tasks, report)
        worker.auto = Mock(hwnd=33)
        worker.init_auto = Mock(return_value=True)
        worker.logger = self.log
        worker.notify_power = Mock()
        return worker

    def test_switch_does_not_rewrite_custom_choices_or_post_action(self):
        page = self.page()
        page.CheckBox_entry_1.click()
        page.CheckBox_open_game_directly.click()
        page.CheckBox_shop_3.click()
        page.CheckBox_buy_3.click()
        page.CheckBox_mail.click()
        page.CheckBox_redeem_code.click()
        page.ComboBox_after_use.setCurrentIndex(3)
        page.set_current_index(2)
        page.banner.mode_group.button(1).click()
        self.assertTrue(page.collect_only)
        self.assertTrue(page.pure_view.isVisible())
        self.assertEqual([r.text() for r in page.rows if r.check.isChecked()], ["领取物资", "任务奖励"])
        for row in page.rows:
            self.assertFalse(row.check.isEnabled())
            row.check.click()
        self.assertFalse(page.PushButton_select_all.isVisible())
        self.assertFalse(page.ComboBox_after_use.isEnabled())
        self.assertEqual(page.ComboBox_after_use.currentIndex(), 0)
        self.assertEqual(config.ComboBox_after_use.value, 3)
        self.assertTrue(config.CheckBox_shop_3.value)
        self.assertFalse(config.CheckBox_reward_7.value)
        self.assertFalse(config.CheckBox_stamina_2.value)
        self.window.assert_not_called()
        self.launch.assert_not_called()
        self.init.assert_not_called()
        page.banner.mode_group.button(0).click()
        self.assertEqual([r.text() for r in page.rows if r.check.isChecked()], ["自动登录", "商店购买"])
        self.assertEqual(page.pages.currentIndex(), 2)
        self.assertEqual(page.ComboBox_after_use.currentIndex(), 3)
        self.assertTrue(page.CheckBox_mail.isChecked())
        self.assertTrue(page.CheckBox_redeem_code.isChecked())
        self.assertTrue(page.CheckBox_buy_3.isChecked())

    def test_pure_plan_stays_fixed_across_saved_config_and_start(self):
        for key, _, _ in home.DAILY_TASKS:
            getattr(config, key).value = True
        config.ComboBox_power_usage.value = 2
        config.CheckBox_open_game_directly.value = True
        config.CheckBox_buy_3.value = True
        config.ComboBox_after_use.value = 1
        config.shop_budget.value = 50_000
        config.inform_message.value = True
        config.auto_start_task.value = True
        config.CheckBox_redeem_code.value = True
        target = self.temp / "AppData" / "config.json"
        with patch.object(config, "file", target):
            self.save.side_effect = lambda: type(config).save(config)
            page = self.page()
            page.banner.mode_group.button(1).click()
            data = json.loads(target.read_text(encoding="utf8"))
            self.assertTrue(data["home_interface_option"]["collect_only"])
            self.assertTrue(data["home_interface_option"]["CheckBox_shop"])
            config.collect_only.value = False
            config.load(target)
            reopened = self.page()
            self.assertTrue(reopened.collect_only)
            self.assertEqual(reopened.ComboBox_power_usage.currentText(), "活动后勤刷取")
            with patch.object(reopened, "start_daily") as start:
                reopened.PushButton_start.click()
            tasks = start.call_args.args[0]
            self.assertEqual(tasks, [("领取物资", home.FreeSuppliesModule), ("任务奖励", home.GetRewardModule)])
            self.launch.assert_not_called()
            self.window.assert_not_called()
            worker = self.worker(tasks, reopened.pending_report)
            with patch.object(home.FreeSuppliesModule, "run", return_value=True), \
                    patch.object(home.GetRewardModule, "run", return_value=True):
                worker.run()
            worker.notify_power.assert_not_called()
            reopened.start_thread = worker
            reopened.finish_daily()
            self.assertTrue(reopened.report_view.isVisible())
            self.assertTrue(reopened.report_view.report.collect_only)
            self.assertEqual(reopened.report_view.report.outcome, "end")
            self.after.assert_not_called()
            self.post.assert_not_called()
            self.assertEqual(RunReport.load(["领取物资", "任务奖励"], self.path).summary, "2 项已完成")

    def test_mail_and_zero_pack_require_supplies_but_never_enable_the_store(self):
        page = self.page()
        page.resize(856, 627)
        page.set_current_index(1)
        self.assertFalse(page.CheckBox_station_zero.isChecked())
        self.assertFalse(page.supplies_hint.isVisible())
        page.CheckBox_mail.click()
        page.CheckBox_station_zero.click()
        self.app.processEvents()
        self.assertTrue(page.supplies_hint.isVisible())
        self.assertFalse(config.CheckBox_stamina_2.value)
        page.include.click()
        self.assertFalse(page.supplies_hint.isVisible())
        self.assertTrue(config.CheckBox_stamina_2.value)
        self.assertTrue(config.CheckBox_station_zero.value)
        self.assertTrue(config.CheckBox_mail.value)
        for label in ("0 元体力药", "邮件"):
            self.assertIn(label, page.rows[1].detail)
        page.banner.mode_group.button(1).click()
        self.assertNotIn("体力药", page.rows[1].detail)
        self.assertNotIn("邮件", page.rows[1].detail)
        page.banner.mode_group.button(0).click()
        restored = self.page()
        self.assertTrue(restored.CheckBox_mail.isChecked())
        self.assertTrue(restored.CheckBox_station_zero.isChecked())
        self.assertFalse(restored.CheckBox_shop_3.isChecked())
        self.assertFalse(restored.CheckBox_is_use_power.isChecked())
        self.assertEqual(config.shop_budget.value, 0)
        with patch.object(restored, "start_daily") as start:
            restored.PushButton_start.click()
        self.assertEqual(start.call_args.args[0], [("领取物资", home.CollectSuppliesModule)])

    def test_unconfirmed_supplies_stop_before_later_purchases_and_preserve_the_report(self):
        for outcome in ("halt", "stop", "capture"):
            worker = self.worker([("领取物资", home.CollectSuppliesModule), ("商店购买", home.ShoppingModule)])

            def unconfirmed(module, outcome=outcome, worker=worker):
                module.halt_queue = True
                module.report_detail = "0 元配给箱购买已提交，结果未确认，请勿重复操作"
                if outcome == "capture":
                    raise CaptureError(WindowStatus.BLANK)
                if outcome == "stop":
                    worker.stop()
                    raise RuntimeError("stopped")
                return False

            with patch.object(home.CollectSuppliesModule, "run", unconfirmed), \
                    patch.object(home.ShoppingModule, "run") as purchase:
                worker.run()
                purchase.assert_not_called()
            worker.auto.back_to_home.assert_not_called()
            worker.auto.press_key.assert_not_called()
            self.assertEqual(worker.outcome, "stopped" if outcome == "stop" else "failed")
            self.assertEqual(worker.report.rows[1].state, "未执行")
            self.assertIn("结果未确认", worker.report.rows[0].detail)

    def test_pure_wrong_page_and_interruption_never_attempt_recovery(self):
        tasks = home.daily_queue(set(), self.log, collect_only=True)
        for initial in (False, RuntimeError("private screen")):
            worker = self.worker(tasks)
            worker.auto.is_home.side_effect = [initial]
            worker.run()
            self.assertEqual(worker.outcome, "failed")
            worker.auto.back_to_home.assert_not_called()
            worker.auto.press_key.assert_not_called()
            self.assertEqual([r.state for r in worker.report.rows], ["未完成", "未执行"])
            self.assertIn("主页", worker.report.as_text())
            self.assertNotIn("private screen", worker.report.as_text())

    def test_supplies_stage_and_previous_gift_are_visible_without_exception_text(self):
        for failure, phrase in ((None, "未确认主页"), (home.InputBusy, "键鼠空闲超时"),
                                (home.InputChanged, "键鼠状态发生变化"),
                                (home.ConfirmationInterrupted, "画面或键鼠状态")):
            with self.subTest(failure=failure):
                self.log.reset_mock()
                worker = self.worker([("领取物资", home.CollectSuppliesModule), ("商店购买", home.ShoppingModule)])
                worker.auto.back_to_home.return_value = True

                def gift(task):
                    task.friend_note = "已点好友收赠"
                    return True

                def station(task, failure=failure):
                    if failure:
                        raise failure("PRIVATE_INPUT")
                    task.report_detail = task._summary("供应站入口处未确认主页，已停止")
                    task.halt_queue = True
                    return False

                with patch.object(home.CollectSuppliesModule, "friends_power", gift), \
                        patch.object(home.CollectSuppliesModule, "station_power", station), \
                        patch.object(home.ShoppingModule, "run") as purchase:
                    worker.run()
                purchase.assert_not_called()
                self.assertEqual(worker.auto.back_to_home.call_count, 2)
                self.assertEqual([row.state for row in worker.report.rows], ["未完成", "未执行"])
                for text in (worker.report.as_text(), str(self.log.warning.call_args_list)):
                    self.assertIn("供应站", text)
                    self.assertIn("已点好友收赠", text)
                    self.assertIn(phrase, text)
                    self.assertNotIn("PRIVATE_INPUT", text)

    def test_sync_server_and_lock_both_channel_controls_during_preparation(self):
        window = MainWindow(self_check=True)
        self.addCleanup(window.close)
        page = window.homeInterface
        page.banner.mode_group.button(1).click()
        page.pure_server.setCurrentIndex(2)
        self.assertEqual(config.server_interface.value, 1)
        self.assertEqual(page.server.currentIndex(), 2)
        self.assertEqual(window.settingInterface.serverCard.comboBox.currentText(), "B服")
        page.set_running(True)
        self.assertFalse(window.settingInterface.serverCard.comboBox.isEnabled())
        self.assertFalse(page.pure_server.isEnabled())
        page.banner.mode_group.button(0).click()
        self.assertTrue(page.collect_only)
        page.set_running(False)
        self.assertTrue(window.settingInterface.serverCard.comboBox.isEnabled())
        self.assertTrue(page.pure_server.isEnabled())
        self.assertFalse(page.ComboBox_after_use.isEnabled())
        page.pure_server.setCurrentIndex(0)
        page.on_start_button_click()
        self.assertIsNone(page.start_thread)
        self.assertIn("渠道", page.report_view.report.reason)
        self.init.assert_not_called()

    def test_default_budget_and_invalid_data_do_not_enable_spending(self):
        for name in ("shop_budget", "shop_quantity"):
            for bad in (None, True, False, -1, 100_000_000, {}, "200", 1.5):
                option = getattr(config, name)
                option.value = bad
                self.assertEqual(option.value, 0)
                self.assertIs(type(option.value), int)
        for name in ("shop_maximum", "shop_unlimited", "collect_only"):
            for bad in ("true", 1, -1, None, 1.0, []):
                getattr(config, name).value = bad
                self.assertIs(getattr(config, name).value, False)
        config.CheckBox_shop_3.value = True
        config.CheckBox_buy_3.value = True
        config.shop_quantity.value = 1
        page = self.page()
        page.on_start_button_click()
        self.init.assert_not_called()
        self.launch.assert_not_called()
        self.assertIsNone(page.start_thread)
        self.assertIn("预算", self.warn.call_args.kwargs["content"])
        self.assertEqual(page.report_view.report.rows[0].state, "已跳过")
        self.assertEqual(page.report_view.report.outcome, "skipped")
        self.assertTrue(self.path.is_file())
        self.assertEqual(page.pages.currentIndex(), 2)

    def test_f1_with_focused_editor_uses_new_budget_instead_of_saved_value(self):
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        config.shop_budget.value = 70_000
        page = self.page()
        self.app.setActiveWindow(page)
        page.shop_budget.setFocus()
        page.shop_budget.selectAll()
        QTest.keyClicks(page.shop_budget, "0")
        self.assertEqual(config.shop_budget.value, 70_000)
        with patch.object(page, "start_daily") as start:
            QTest.keyClick(page.shop_budget, Qt.Key_F1)
            QTest.qWait(155)
        start.assert_not_called()
        self.assertEqual(config.shop_budget.value, 0)
        self.assertEqual(page.report_view.report.outcome, "skipped")

    def test_start_honors_visible_limits_even_before_field_loses_focus(self):
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        page = self.page()
        page.shop_quantity.setText("3")
        page.shop_budget.setFocus()
        page.shop_budget.setText("13,500")
        start = self.stack.enter_context(patch.object(page, "start_daily"))
        page.on_start_button_click()
        self.assertEqual(config.shop_budget.value, 13_500)
        self.assertEqual(config.shop_quantity.value, 3)
        start.assert_called_once_with([("商店购买", home.ShoppingModule)])
        page.shop_maximum.click()
        self.assertTrue(config.shop_maximum.value)
        self.assertFalse(page.shop_quantity.isEnabled())
        self.assertIn("最大", page.shop_notice.text())
        for budget in ("0", "1,23", "", "1e4", "-88", "一万", "120000000", "1.5", "99 000"):
            with self.subTest(budget=budget):
                page.shop_budget.setText(budget)
                page.on_start_button_click()
                self.assertEqual(config.shop_budget.value, 0)
                self.assertEqual(start.call_count, 1)
        page.shop_maximum.click()
        self.assertTrue(page.shop_quantity.isEnabled())
        page.shop_budget.setText("99999999")
        for quantity in ("0", "100", "-5", ""):
            page.shop_quantity.setText(quantity)
            page.on_start_button_click()
            self.assertEqual(start.call_count, 1)
            self.assertIn("无效", page.report_view.report.rows[0].detail)
        page.shop_quantity.setText("99")
        page.on_start_button_click()
        self.assertEqual(start.call_count, 2)
        self.assertEqual(config.shop_budget.value, 99_999_999)
        self.assertEqual(config.shop_quantity.value, 99)

    def test_failed_limit_or_mode_write_cannot_start_old_plan(self):
        config.shop_budget.value = 30_000
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        page = self.page()
        self.save.side_effect = PermissionError
        page.shop_budget.setText("0")
        page.shop_budget.editingFinished.emit()
        self.assertEqual(page.shop_budget.value(), 30_000)
        page.on_start_button_click()
        self.init.assert_not_called()
        self.assertIsNone(page.start_thread)
        page.banner.mode_group.button(1).click()
        self.assertFalse(page.collect_only)
        self.assertTrue(page.banner.mode_group.button(0).isChecked())
        page.on_start_button_click()
        self.init.assert_not_called()
        self.save.side_effect = None
        page.banner.mode_group.button(1).click()
        with patch.object(page, "start_daily") as start:
            page.on_start_button_click()
            start.assert_called_once()
            self.assertTrue(page.pending_report.collect_only)

    def test_latest_sort_is_saved_separately_from_selection_and_task_order(self):
        page = self.page()
        page.set_current_index(4)
        picker = page.picker
        self.assertEqual(picker._visible_codes, tuple(item.code for item in OPERATIVES))
        picker.tiles["朝翼"].click()
        picker.tiles["炬芯"].click()
        self.save.reset_mock()
        picker.order.setCurrentIndex(1)
        self.save.assert_called_once()
        self.assertEqual(config.character_order.value, 1)
        self.assertEqual(picker._visible_codes, tuple(item.code for item in LATEST_FIRST))
        self.assertEqual(picker.grid.itemAtPosition(0, 0).widget().item.code, "炬芯")
        self.assertIn("2026-05-22", picker.tiles["炬芯"].toolTip())
        self.assertEqual(picker.tiles["炬芯"].nextInFocusChain(), picker.tiles["瑞狐"])
        for i, rarity in ((1, 5), (2, 4)):
            picker.group.button(i).click()
            self.assertEqual(picker._visible_codes, tuple(item.code for item in LATEST_FIRST if item.rarity == rarity))
        picker.group.button(0).click()
        picker.search.setText("凯茜娅")
        self.assertEqual(picker._visible_codes, tuple(item.code for item in LATEST_FIRST if item.name == "凯茜娅"))
        self.assertGreater(len(picker._visible_codes), 1)
        picker.group.button(3).click()
        self.assertTrue(picker.order.isHidden())
        self.assertEqual(picker._visible_codes, ("朝翼", "炬芯"))
        picker.group.button(0).click()
        self.assertFalse(picker.order.isHidden())
        self.assertEqual(picker._visible_codes[0], "炬芯")
        self.assertEqual(picker.codes, ("朝翼", "炬芯"))
        self.assertEqual(tuple(getattr(config, k).value for k in SLOT_KEYS), ("朝翼", "炬芯", "", ""))
        self.assertFalse(config.CheckBox_person_5.value)
        other = self.page().picker
        self.assertEqual(other.order.currentIndex(), 1)
        self.assertEqual(other._visible_codes, picker._visible_codes)
        self.assertEqual(other.codes, picker.codes)
        other.order.setCurrentIndex(0)
        self.assertEqual(other._visible_codes, tuple(item.code for item in OPERATIVES))

    def test_invalid_sort_defaults_to_by_operative_and_failed_save_rolls_back_grid(self):
        for bad in (True, False, -1, 2, "1", None, 1.0):
            config.character_order.value = 1
            config.character_order.value = bad
            self.assertIs(type(config.character_order.value), int)
            self.assertEqual(config.character_order.value, 0)
        picker = self.page().picker
        picker.tiles["朝翼"].click()
        self.save.side_effect = OSError
        picker.order.setCurrentIndex(1)
        self.assertEqual(picker.order.currentIndex(), 0)
        self.assertEqual(picker._visible_codes, tuple(item.code for item in OPERATIVES))
        self.assertEqual(picker.codes, ("朝翼",))

    def test_no_budget_is_explicit_independent_and_restores_previous_cap(self):
        config.shop_budget.value, config.shop_quantity.value = 12_345, 3
        page = self.page()
        page.set_current_index(2)
        page.shop_unlimited.click()
        self.assertTrue(config.shop_unlimited.value)
        self.assertFalse(config.shop_maximum.value)
        self.assertFalse(config.CheckBox_shop_3.value)
        self.assertFalse(page.shop_budget.isEnabled())
        self.assertTrue(page.shop_quantity.isEnabled())
        self.assertIn("每种最多 3 件", page.shop_notice.text())
        self.assertEqual(config.shop_budget.value, 12_345)
        self.assertEqual(home.daily_queue({"CheckBox_shop_3"}, self.log), [])
        page.CheckBox_shop_3.click()
        page.CheckBox_buy_3.click()
        page.shop_maximum.click()
        self.assertIn("可能用完", page.shop_notice.text())
        self.assertEqual(page.shop_notice.property("tone"), "error")
        with patch.object(page, "start_daily") as start:
            page.on_start_button_click()
            start.assert_called_once_with([("商店购买", home.ShoppingModule)])
        other = self.page()
        self.assertTrue(other.shop_unlimited.isChecked())
        self.assertFalse(other.shop_budget.isEnabled())
        other.shop_unlimited.click()
        self.assertTrue(other.shop_maximum.isChecked())
        self.assertTrue(other.shop_budget.isEnabled())
        self.assertEqual(other.shop_budget.value(), 12_345)
        self.assertEqual(other.shop_quantity.value(), 3)
        self.assertFalse(config.shop_unlimited.value)
        self.assertEqual(config.shop_budget.value, 12_345)

    def test_zero_only_works_with_no_budget_and_bad_entry_disarms_it_even_on_f1(self):
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        page = self.page()
        page.set_current_index(2)
        self.assertIn("预算为 0", page.shop_notice.text())
        page.shop_unlimited.click()
        self.assertEqual(config.shop_budget.value, 0)
        with patch.object(page, "start_daily") as start:
            page.on_start_button_click()
            start.assert_called_once_with([("商店购买", home.ShoppingModule)])
            self.app.setActiveWindow(page)
            page.shop_quantity.setFocus()
            page.shop_quantity.clear()
            QTest.keyClick(page.shop_quantity, Qt.Key_F1)
            QTest.qWait(155)
            self.assertEqual(start.call_count, 1)
            self.assertFalse(config.shop_unlimited.value)
            self.assertFalse(page.shop_unlimited.isChecked())
            self.assertIn("预算", page.report_view.report.rows[0].detail)
            page.shop_quantity.setText("3")
            page.shop_budget.setText("??")
            self.assertFalse(page.shop_unlimited.isEnabled())
            page.on_start_button_click()
            self.assertEqual(start.call_count, 1)

    def test_failing_unlimited_save_reverts_and_cannot_run_old_purchase(self):
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        config.shop_budget.value = 300
        page = self.page()
        self.save.side_effect = PermissionError
        page.shop_unlimited.click()
        self.assertFalse(config.shop_unlimited.value)
        self.assertFalse(page.shop_unlimited.isChecked())
        self.assertTrue(page.shop_budget.isEnabled())
        with patch.object(page, "start_daily") as start:
            page.on_start_button_click()
            start.assert_not_called()

    def test_corrupt_persisted_limits_cannot_turn_into_permitted_orders(self):
        config.CheckBox_shop_3.value = config.CheckBox_buy_3.value = True
        defaults = {"quantity": 1, "budget": 0, "maximum": False, "unlimited": False}
        for name in defaults:
            item = getattr(config, "shop_" + name)
            self.stack.callback(setattr, item, "loaded_valid", item.loaded_valid)

        def load_values(settings):
            for key, default in defaults.items():
                item = getattr(config, "shop_" + key)
                item.loaded_valid = None
                item.value = default
                if key in settings:
                    item.deserializeFrom(settings[key])
            config.check_loaded_shop_limits()
            return home.daily_queue({"CheckBox_shop_3"}, self.log)

        legacy = {"budget": 400, "maximum": False, "quantity": 3}
        self.assertTrue(load_values(legacy))
        self.assertFalse(config.shop_unlimited.value)
        self.assertTrue(load_values(dict(legacy, unlimited=True, budget=0)))
        for key in defaults:
            for enabled in (False, True):
                with self.subTest(key=key, enabled=enabled):
                    corrupt = dict(legacy, unlimited=enabled)
                    corrupt[key] = "False"
                    self.assertFalse(load_values(corrupt))
                    self.assertFalse(config.shop_unlimited.value)
                    self.assertEqual(config.shop_budget.value, 0)
        for missing in legacy:
            incomplete = dict(legacy, unlimited=True)
            incomplete.pop(missing)
            self.assertFalse(load_values(incomplete))

    def test_tab_dialog_from_both_modes_blocks_hotkeys_and_keeps_the_report(self):
        page = self.page()
        page.set_current_index(6)
        self.assertTrue(page.check_tabs.isVisible())
        self.assertEqual(page.check_tabs.text(), "检查任务标签")
        original = RunReport(["任务奖励"], False)
        original.finish("stopped")
        original.save(self.path)
        data = self.path.read_bytes()

        def inspect():
            self.assertIs(page.tab_dialog, dialog.return_value)
            page.open_tab_check()
            page.on_start_button_click()
            page.check_capture()
            self.assertIsNone(page.pending_report)
            self.assertIsNone(page.start_thread)
            event = Mock()
            main_window.MainWindow.closeEvent(Mock(homeInterface=page), event)
            event.ignore.assert_called_once()
            page.tab_dialog.reject.assert_called()

        with patch.object(home, "TaskTabDialog") as dialog, patch.object(page.window_probe, "start") as probe:
            dialog.return_value.exec.side_effect = inspect
            page.check_tabs.click()
            self.assertIsNone(page.tab_dialog)
            self.assertEqual(dialog.call_count, 1)
            page.switch_mode(1)
            self.app.processEvents()
            self.assertTrue(page.pure_check_tabs.isVisible())
            page.pure_check_tabs.click()
            self.assertEqual(dialog.call_count, 2)
            self.assertEqual(dialog.return_value.deleteLater.call_count, 2)
            probe.assert_not_called()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertTrue(page.CheckBox_reward_7.isChecked())
        self.assertFalse(config.CheckBox_reward_7.value)
        page.switch_mode(0)
        self.assertFalse(page.CheckBox_reward_7.isChecked())
        self.launch.assert_not_called()
        self.post.assert_not_called()
        self.window.assert_not_called()

    def test_tab_dialog_is_exclusive_with_window_check_and_active_task(self):
        page = self.page()
        with patch.object(home, "TaskTabDialog") as dialog:
            page.set_running(True)
            page.open_tab_check()
            self.assertFalse(page.check_tabs.isEnabled())
            self.assertFalse(page.pure_check_tabs.isEnabled())
            page.set_running(False)
            with patch.object(page.window_probe, "process", Mock()):
                page._set_checking(True)
                page.open_tab_check()
                self.assertFalse(page.check_tabs.isEnabled())
                self.assertFalse(page.pure_check_tabs.isEnabled())
            page._set_checking(False)
            self.assertTrue(page.check_tabs.isEnabled())
            self.assertTrue(page.pure_check_tabs.isEnabled())
            config.server_interface.value = 2
            page.open_tab_check()
            self.warn.assert_called_once()
            dialog.assert_not_called()

    def test_window_check_does_not_start_or_overwrite_reports_and_blocks_f1(self):
        config.CheckBox_stamina_2.value = True
        page = self.page()
        old = RunReport(["领取物资"])
        old.finish("stopped")
        old.save(self.path)
        data = self.path.read_bytes()
        with patch.object(page.window_probe, "start") as check:
            page.check_window.click()
            check.assert_called_once_with(0)
            self.assertFalse(page.PushButton_start.isEnabled())
            self.assertFalse(page.check_window.isEnabled())
            with patch.object(page.window_probe, "process", Mock()), patch.object(page, "start_daily") as start:
                page.check_capture()
                page.on_start_button_click()
                start.assert_not_called()
            page.window_probe.completed.emit(WindowStatus.DENIED)
            self.assertTrue(page.PushButton_start.isEnabled())
            self.assertTrue(page.check_window.isEnabled())
            self.assertIn("错误 5", self.warn.call_args.kwargs["title"])
            self.assertIn("权限", self.warn.call_args.kwargs["content"])
            page.set_running(True)
            self.assertFalse(page.check_window.isEnabled())
            page.check_capture()
            check.assert_called_once()
        self.assertEqual(self.path.read_bytes(), data)
        self.assertIsNone(page.pending_report)
        self.assertIsNone(page.start_thread)
        self.launch.assert_not_called()
        self.post.assert_not_called()
        self.window.assert_not_called()

    def test_reward_failure_preserves_page_without_extra_input_in_either_mode(self):
        for free in (False, True):
            with self.subTest(free=free):
                report = RunReport(["任务奖励"], free)
                worker = self.worker([("任务奖励", home.GetRewardModule)], report)
                worker.auto.back_to_home.return_value = True
                with patch.object(home.GetRewardModule, "receive_work", return_value=False):
                    worker.run()
                worker.auto.back_to_home.assert_called_once()
                worker.notify_power.assert_not_called()
                self.assertEqual(worker.outcome, "failed")
                self.assertEqual(report.rows[0].state, "未完成")
                self.assertIn("请核对当前页面", report.reason)

    def test_capture_failure_explains_error_instead_of_home_mismatch(self):
        worker = self.worker([("领取物资", home.CollectSuppliesModule), ("任务奖励", home.GetRewardModule)])
        worker.auto.back_to_home.side_effect = CaptureError(WindowStatus.DENIED)
        with patch.object(home.GetRewardModule, "run") as reward:
            worker.run()
            reward.assert_not_called()
        worker.auto.back_to_home.assert_called_once()
        worker.notify_power.assert_not_called()
        self.assertEqual(worker.outcome, "failed")
        self.assertEqual([row.state for row in worker.report.rows], ["未完成", "未执行"])
        self.assertIn("错误 5", worker.report.rows[0].detail)
        self.assertIn("权限", worker.report.reason)
        self.assertNotIn("未能确认游戏主页", worker.report.as_text())
        worker.report.save(self.path)
        reloaded = RunReport.load(["领取物资", "任务奖励"], self.path)
        self.assertEqual(reloaded.as_text(), worker.report.as_text())

    def test_window_missing_or_minimized_at_connect_has_specific_reason(self):
        for status in (WindowStatus.MISSING, WindowStatus.MINIMIZED, WindowStatus.DENIED):
            worker = self.worker([("领取物资", home.CollectSuppliesModule)])
            worker.init_auto.return_value = False
            worker.connection_failure = status
            worker.run()
            self.assertEqual(worker.outcome, "no_auto")
            self.assertIn(status.title, worker.report.reason)
            self.assertEqual(worker.report.rows[0].state, "未执行")
            worker.auto.back_to_home.assert_not_called()

    def test_capture_error_after_purchase_keeps_pending_and_aborts_following_tasks(self):
        worker = self.worker([("商店购买", home.ShoppingModule), ("任务奖励", home.GetRewardModule)])

        def pending(instance):
            instance.report_detail = "已确认 2 件，300 通用银（不设预算），另有 100 通用银结果未确认，请核对"
            raise CaptureError(WindowStatus.BLANK)

        with patch.object(home.ShoppingModule, "run", pending):
            worker.run()
        self.assertEqual(worker.outcome, "failed")
        self.assertEqual([row.state for row in worker.report.rows], ["未完成", "未执行"])
        self.assertIn("结果未确认", worker.report.rows[0].detail)
        self.assertIn("不设预算", worker.report.rows[0].detail)
        self.assertIn("画面为空", worker.report.reason)
        worker.auto.back_to_home.assert_not_called()

    def test_check_first_has_priority_over_saved_autostart_and_auto_flag(self):
        config.CheckBox_open_game_directly.value = True
        config.CheckBox_entry_1.value = True
        config.auto_start_task.value = True
        config.enter_interface.value = 0
        config.LineEdit_game_directory.value = str(self.temp)
        with patch.object(sys, "argv", ["SAA-Daily.exe", "--check-first", "--auto"]),                 patch.object(home, "REPORT_PATH", self.path), patch.object(home.WindowProbe, "start") as check,                 patch.object(home.Home, "on_start_button_click") as launch,                 patch.object(main_window, "SystemThemeListener"), patch.object(main_window, "threading"),                 patch.object(main_window, "ocr"), patch.object(main_window, "matcher"),                 patch.object(MainWindow, "save_log"), patch.object(MainWindow, "save_position"):
            window = MainWindow()
            try:
                page = window.homeInterface
                self.assertIs(window.stackedWidget.currentWidget(), page)
                check.assert_called_once_with(0)
                self.assertFalse(page.PushButton_start.isEnabled())
                with patch.object(home.InfoBar, "success"):
                    page.window_probe.completed.emit(WindowStatus.READY)
                self.assertTrue(page.PushButton_start.isEnabled())
                self.assertTrue(config.auto_start_task.value)
                self.assertIsNone(page.pending_report)
                self.assertIsNone(page.start_thread)
                launch.assert_not_called()
                self.launch.assert_not_called()
                self.init.assert_not_called()
                self.post.assert_not_called()
            finally:
                window.close()

    def test_switch_channel_cancels_old_probe_and_restores_controls(self):
        page = self.page()
        with patch.object(page.window_probe, "start"):
            page.check_capture()
        proc = Mock()
        page.window_probe.process = proc
        page.server.setCurrentIndex(3)
        proc.kill.assert_called_once()
        self.assertFalse(page.window_probe.running)
        self.assertTrue(page.PushButton_start.isEnabled())
        self.assertTrue(page.check_window.isEnabled())
        self.assertEqual(config.server_interface.value, 2)
        with patch.object(home.InfoBar, "success") as success:
            page.window_probe._finished(proc, WindowStatus.READY.exit_code, 0)
            success.assert_not_called()

    def test_capture_interruption_keeps_medicine_and_partial_person_progress(self):
        config.ComboBox_power_usage.value = 1
        config.CheckBox_is_use_power.value = True
        day = config.ComboBox_power_day
        self.stack.callback(setattr, day, "value", day.value)
        day.value = 0
        worker = self.worker([("体力消耗", home.UsePowerModule)])

        def medicine(instance):
            instance._medicine_clicked = True
            instance.report_detail = "用药后未能确认结果"
            raise CaptureError(WindowStatus.DENIED)

        with patch.object(home.UsePowerModule, "check_power", medicine):
            worker.run()
        self.assertIn("已点用药确认", worker.report.rows[0].detail)
        self.assertIn("错误 5", worker.report.reason)
        config.LineEdit_c1.value = "朝翼"
        config.LineEdit_c2.value = "炬芯"
        worker = self.worker([("角色碎片", home.PersonModule)])
        with patch.object(home.PersonModule, "enter_person", return_value=True),                 patch.object(home.PersonModule, "scroll_page"),                 patch.object(home.PersonModule, "find_person_and_quick_fight",
                             side_effect=[True, CaptureError(WindowStatus.BLANK)]):
            worker.run()
        self.assertIn("速战完成 1/2 人", worker.report.rows[0].detail)
        self.assertIn("画面为空", worker.report.reason)
        worker.auto.back_to_home.assert_called_once()

    def test_logistics_pending_claim_skips_generic_recovery_and_stops_queue(self):
        later = Mock()
        worker = self.worker([("体力消耗", home.UsePowerModule), ("角色碎片", later)])

        def pending(instance):
            instance.halt_queue = True
            instance.report_detail = "已点领取，申请结果未确认"
            return False

        with patch.object(home.UsePowerModule, "run", pending):
            worker.run()
        worker.auto.back_to_home.assert_not_called()
        later.assert_not_called()
        self.assertEqual(worker.outcome, "failed")
        self.assertEqual([r.state for r in worker.report.rows], ["未完成", "未执行"])
        self.assertIn("申请结果未确认", worker.report.rows[0].detail)

    def test_home_timeout_stays_distinct_from_a_capture_error(self):
        worker = self.worker([("领取物资", home.CollectSuppliesModule)])
        worker.auto.back_to_home.side_effect = TimeoutError("private details")
        worker.run()
        self.assertEqual(worker.report.rows[0].detail, "未能确认游戏主页")
        self.assertNotIn("错误 5", worker.report.as_text())
        self.assertNotIn("private", worker.report.as_text())

    def test_unconfirmed_rank_does_not_trigger_generic_recovery_or_later_tasks(self):
        later = Mock()
        worker = self.worker([("精神拟境", home.ChasmModule), ("任务奖励", later)])
        worker.auto.take_screenshot.return_value = None
        with patch.object(home.ChasmModule, "is_in_time_range", return_value=True), \
                patch.object(home.ChasmModule, "chasm", return_value=True):
            worker.run()
        worker.auto.back_to_home.assert_called_once_with()
        later.assert_not_called()
        self.assertEqual([r.state for r in worker.report.rows], ["未完成", "未执行"])
        self.assertIn("排行奖励截图失败", worker.report.rows[0].detail)

    def test_stop_or_capture_loss_after_rank_claim_keeps_pending_result(self):
        for stopping in (True, False):
            later = Mock()
            worker = self.worker([("精神拟境", home.ChasmModule), ("任务奖励", later)])

            def capture(worker=worker, stopping=stopping):
                if worker.auto.click_element.called:
                    if stopping:
                        worker.stop()
                    raise CaptureError(WindowStatus.BLANK)
                return True

            worker.auto.take_screenshot.side_effect = capture
            with patch.object(home.ChasmModule, "is_in_time_range", return_value=True), \
                    patch.object(home.ChasmModule, "chasm", return_value=True), patch("time.sleep"):
                worker.run()
            self.assertEqual(worker.outcome, "stopped" if stopping else "failed")
            self.assertIn("已点领取", worker.report.rows[0].detail)
            self.assertIn("未确认", worker.report.rows[0].detail)
            worker.auto.back_to_home.assert_called_once_with()
            worker.auto.click_element.assert_called_once()
            later.assert_not_called()

    def test_ordered_report_includes_prechecks_and_module_reasons_without_private_text(self):
        config.CheckBox_buy_3.value = True
        tasks = home.DAILY_TASKS
        selected = {key for key, _, _ in tasks}
        report = RunReport([name for _, name, _ in tasks])
        with patch.object(home.ChasmModule, "is_in_time_range", return_value=False):
            queue = home.daily_queue(selected, self.log, report=report)
        self.assertEqual([name for name, _ in queue], ["自动登录", "领取物资", "任务奖励"])
        worker = self.worker(queue, report)
        with patch.object(home.EnterGameModule, "run", return_value=True), \
                patch.object(home.CollectSuppliesModule, "run", return_value=None), \
                patch.object(home.GetRewardModule, "run", side_effect=TimeoutError("PRIVATE_TEST_PATH")):
            worker.run()
        self.assertEqual(worker.outcome, "failed")
        self.assertEqual([r.name for r in report.rows], [name for _, name, _ in tasks])
        self.assertEqual([r.state for r in report.rows], ["已完成"] + ["已跳过"] * 5 + ["未完成"])
        self.assertIn("预算", report.rows[2].detail)
        self.assertIn("角色", report.rows[4].detail)
        self.assertIn("拟境", report.rows[5].detail)
        self.assertNotIn("PRIVATE_TEST_PATH", report.as_text())
        self.assertNotIn("Mock", report.as_text())

    def test_stop_preserves_unconfirmed_order_and_marks_later_steps_unstarted(self):
        for throws in (False, True):
            worker = self.worker([("商店购买", home.ShoppingModule), ("任务奖励", home.GetRewardModule)])

            def pending(instance, worker=worker, throws=throws):
                instance.report_detail = "已确认 2 件，300/900 通用银，另有 100 通用银结果未确认，请核对"
                worker.stop()
                if throws:
                    raise RuntimeError("interrupt")
                return False

            with patch.object(home.ShoppingModule, "run", pending):
                worker.run()
            self.assertEqual(worker.outcome, "stopped")
            self.assertEqual([row.state for row in worker.report.rows], ["已停止", "未执行"])
            self.assertIn("另有 100 通用银结果未确认", worker.report.as_text())
            self.assertIn("300/900", worker.report.as_text())
            worker.auto.back_to_home.assert_not_called()

    def test_wait_timeout_cancel_and_prelaunch_failure_get_distinct_reports(self):
        page = self.page()
        for expired in (False, True):
            page.pending_report = RunReport(["自动登录", "任务奖励"])
            page.waiting_tasks = [("自动登录", home.EnterGameModule)]
            page.set_running(True)
            if expired:
                page.game_deadline = time.monotonic() - 1
                page.check_game_open()
            else:
                page.on_start_button_click()
            self.assertFalse(page.is_running)
            self.assertIsNone(page.pending_report)
            self.assertEqual(page.report_view.report.outcome, "failed" if expired else "stopped")
            self.assertIn("超时" if expired else "取消", page.report_view.report.reason)
            self.assertTrue(all(r.state == "未执行" for r in page.report_view.report.rows))
        page.pending_report = RunReport(["自动登录"])
        page.open_game_directly([])
        self.assertIn("安装目录", page.report_view.report.reason)
        self.launch.assert_not_called()
        self.init.assert_not_called()

    def test_report_and_log_are_exclusive_and_return_to_current_mode(self):
        page = self.page()
        page.report_toggle.click()
        self.assertTrue(page.report_view.isVisible())
        self.assertFalse(page.report_view.copy_button.isEnabled())
        page.log_toggle.click()
        self.assertTrue(page.textBrowser_log.isVisible())
        self.assertFalse(page.report_toggle.isChecked())
        page.report_toggle.click()
        self.assertFalse(page.log_toggle.isChecked())
        page.report_view.close_button.click()
        self.assertTrue(page.picker.isVisible())
        page.banner.mode_group.button(1).click()
        page.log_toggle.click()
        page.close_log.click()
        self.assertTrue(page.pure_view.isVisible())
        page.pending_report = RunReport(["任务奖励"], True)
        with patch.object(RunReport, "save", side_effect=PermissionError()):
            page._publish_report("no_auto", show=True)
        report = page.report_view
        self.assertTrue(report.isVisible())
        self.assertIn("未写入", report.notice.text())
        self.assertIn("16:9", report.report.reason)
        with patch("app.ui.run_report.QApplication.clipboard") as clipboard:
            report.copy_button.click()
            clipboard.return_value.setText.assert_called_once_with(report.report.as_text())
        report.close_button.click()
        self.assertTrue(page.pure_view.isVisible())

    def test_regular_startup_loads_report_but_never_autostarts_pure_mode(self):
        config.collect_only.value = True
        config.CheckBox_open_game_directly.value = True
        config.CheckBox_entry_1.value = True
        config.auto_start_task.value = True
        config.LineEdit_game_directory.value = str(self.temp)
        report = RunReport(["商店购买"])
        report.finish("stopped")
        report.save(self.path)
        with patch.object(sys, "argv", ["modes", "--auto"]), patch.object(home, "REPORT_PATH", self.path), \
                patch.object(home.Home, "on_start_button_click") as launch, \
                patch.object(main_window, "SystemThemeListener"), patch.object(main_window, "threading"), \
                patch.object(main_window, "ocr"), patch.object(main_window, "matcher"), \
                patch.object(MainWindow, "save_log"), patch.object(MainWindow, "save_position"):
            window = MainWindow()
            try:
                page = window.homeInterface
                self.assertTrue(page.collect_only)
                self.assertIsNone(page.pending_report)
                self.assertEqual(page.report_view.report.as_text(), report.as_text())
                self.assertFalse(page.CheckBox_shop_3.isChecked())
                self.assertTrue(page.CheckBox_reward_7.isChecked())
                launch.assert_not_called()
                self.init.assert_not_called()
            finally:
                window.close()

    def test_real_worker_to_qt_report_when_connection_fails(self):
        page = self.page()
        page.CheckBox_reward_7.click()
        page.PushButton_start.click()
        thread = page.start_thread
        self.assertTrue(thread.wait(3000))
        QTest.qWait(50)
        self.assertIsNone(page.start_thread)
        self.assertTrue(page.report_view.isVisible())
        self.assertEqual(page.report_view.report.outcome, "no_auto")
        self.assertEqual(page.report_view.report.rows[0].state, "未执行")
        self.assertIn("窗口", page.report_view.report.reason)
        self.assertFalse(page.is_running)
        self.after.assert_not_called()
        self.assertTrue(self.path.is_file())
