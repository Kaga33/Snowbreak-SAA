"""日常主队列、旧设置与离线 Qt 生命周期。所有游戏和系统动作均替换为模拟。"""
import os
import sys
import time
import unittest
from contextlib import ExitStack
from threading import Event
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QRect
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from app.common.config import config
from app.common.setting import AGREEMENT_URL
from app.view import home
from app.view.main_window import MainWindow, _window_placement


class DailyFlow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["daily-tests"])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(config, "save"))
        self.stack.enter_context(patch.object(home.Home, "redirectOutput"))
        self.stack.enter_context(patch.object(sys, "argv", ["daily-tests"]))
        self.log = self.stack.enter_context(patch.object(home, "logger"))
        self.launch = self.stack.enter_context(patch.object(home, "subprocess")).Popen
        # 一个测试进程会反复创建窗口，避免第三方全局样式表在垃圾回收时再次遍历旧控件。
        self.stack.enter_context(patch("app.view.main_window.setThemeColor"))
        self.game = self.stack.enter_context(patch.object(home, "is_exist_snowbreak", return_value=None))
        self.post = self.stack.enter_context(patch.object(home.win32gui, "PostMessage"))
        self.move = self.stack.enter_context(patch.object(home.win32gui, "SetWindowPos"))
        self.connect = self.stack.enter_context(patch.object(home.StartThread, "init_auto", return_value=False))
        for key, _, _ in home.DAILY_TASKS:
            self.option(key, False)
        for key, value in (
            ("inform_message", False), ("CheckBox_open_game_directly", False),
            ("CheckBox_is_use_power", False), ("ComboBox_power_usage", -1),
            ("ComboBox_power_day", -1), ("ComboBox_after_use", 0),
            ("server_interface", 0), ("enter_interface", 1), ("auto_start_task", False),
            ("LineEdit_c1", ""), ("LineEdit_c2", ""), ("LineEdit_c3", ""), ("LineEdit_c4", ""),
        ):
            self.option(key, value)

    def option(self, key, value):
        item = getattr(config, key)
        self.stack.callback(setattr, item, "value", item.value)
        item.value = value

    def runner(self, *modules):
        worker = home.StartThread([(str(i), cls) for i, cls in enumerate(modules)])
        worker.logger = self.log
        worker.auto = Mock(hwnd=42)
        worker.init_auto = Mock(return_value=True)
        worker.notify_power = Mock()
        return worker

    def test_full_order_filtering_old_activity_while_other_tasks_continue(self):
        config.ComboBox_power_usage.value = 0
        config.CheckBox_is_use_power.value = True
        config.LineEdit_c1.value = "朝翼"
        self.option("CheckBox_buy_3", True)
        self.option("shop_budget", 10000)
        selected = {key for key, *_ in reversed(home.DAILY_TASKS)}
        with patch.object(home.ChasmModule, "is_in_time_range", return_value=True):
            queue = home.daily_queue(selected, self.log)
        self.assertEqual([module for _, module in queue], [
            home.EnterGameModule, home.CollectSuppliesModule, home.ShoppingModule,
            home.PersonModule, home.ChasmModule, home.GetRewardModule])
        called = []
        for name, module in queue:
            def run(label=name):
                called.append(label)
                return True
            self.stack.enter_context(patch.object(module, "run", side_effect=run))
        worker = self.runner(*(module for _, module in queue))
        worker.run()
        self.assertEqual(worker.outcome, "end")
        self.assertEqual(called, [name for name, _ in queue])
        self.log.warning.assert_called_once()

    def test_closed_chasm_and_old_activity_are_skipped_before_window_access(self):
        config.ComboBox_power_usage.value = 0
        with patch.object(home.ChasmModule, "is_in_time_range", return_value=False):
            self.assertEqual(home.daily_queue({"CheckBox_use_power_4", "CheckBox_chasm_6"}, self.log), [])
        self.game.assert_not_called()
        self.connect.assert_not_called()

    def test_malformed_old_settings_do_not_opt_in(self):
        for key in ("CheckBox_is_use_power", "CheckBox_use_power_4", "CheckBox_is_use_chip",
                    "CheckBox_shop_3", "CheckBox_buy_7", "auto_start_task", "auto_boot_startup"):
            for value in (None, "false", 1, 1.0, [True]):
                self.option(key, value)
                self.assertIs(getattr(config, key).value, False, key)
        for key in ("ComboBox_power_usage", "ComboBox_after_use", "ComboBox_power_day"):
            for value in ("1", True, 1.0, 8, None):
                self.option(key, value)
                self.assertEqual(getattr(config, key).value, -1)

    def test_invalid_old_power_index_does_not_enable_the_new_event_route(self):
        option = config.ComboBox_power_usage
        config.CheckBox_is_use_power.value = True
        config.ComboBox_power_day.value = 0
        selected = {"CheckBox_use_power_4"}
        for saved in (0, -1, 2, "2", 2.0, "event", True, 1.0, None, [2], {}):
            with self.subTest(saved=saved):
                option.deserializeFrom(saved)
                self.assertIn(option.value, (-1, 0))
                self.assertEqual(home.daily_queue(selected, self.log), [])
        option.deserializeFrom(1)
        self.assertEqual(option.value, 1)
        self.assertEqual(home.daily_queue(selected, self.log), [("体力消耗", home.UsePowerModule)])
        self.game.assert_not_called()
        self.connect.assert_not_called()

    def test_saved_window_position_fits_after_resolution_scale_or_monitor_change(self):
        main = QRect(0, 0, 1536, 824)
        side = QRect(-800, -40, 800, 484)
        for saved, expected in (([125, 10], main), ([1520, 780], main), ([-200, -30], side),
                                ([3100, 450], main), ([10**100, 1], main), (None, main), ([True, False], main)):
            with self.subTest(saved=saved):
                screen, bounds = _window_placement(saved, [main, side])
                self.assertEqual(screen, expected)
                self.assertTrue(expected.contains(bounds))
                if saved == [125, 10]:
                    self.assertEqual(bounds, QRect(125, 10, 1190, 800))
                if expected == side:
                    self.assertEqual(bounds, side)

    def test_empty_options_do_not_start_game_or_connect(self):
        config.CheckBox_open_game_directly.value = True
        config.CheckBox_use_power_4.value = True
        config.ComboBox_power_usage.value = 0
        config.CheckBox_is_use_power.value = True
        config.CheckBox_shop_3.value = True
        config.CheckBox_person_5.value = True
        with patch.object(home, "has_selected_goods", return_value=False), patch.object(home.InfoBar, "warning") as tip:
            page = home.Home("Daily")
            page.on_start_button_click()
            tip.assert_called_once()
        self.assertIsNone(page.start_thread)
        self.connect.assert_not_called()
        self.game.assert_not_called()
        self.launch.assert_not_called()

    def test_incomplete_step_requires_confirmed_home_and_blocks_final_actions(self):
        first, last = Mock(), Mock()
        first.return_value.run.return_value = False
        last.return_value.run.return_value = True
        config.inform_message.value = True
        worker = self.runner(first, last)
        worker.run()
        worker.auto.back_to_home.assert_called_once()
        self.assertIn("0未完成", worker.report.reason)
        last.return_value.run.assert_called_once()
        self.assertEqual(worker.outcome, "failed")
        worker.notify_power.assert_not_called()
        last.reset_mock()
        for result in (False, TimeoutError()):
            worker = self.runner(first, last)
            worker.auto.back_to_home.side_effect = [result]
            worker.run()
            last.assert_not_called()
            self.assertEqual(worker.outcome, "failed")

    def test_preempted_confirmation_stops_without_home_recovery_or_next_task(self):
        later = Mock()
        worker = self.runner(home.UsePowerModule, later)
        with patch.object(home.UsePowerModule, "run", side_effect=home.ConfirmationInterrupted("私密信息")):
            worker.run()
        worker.auto.back_to_home.assert_not_called()
        later.assert_not_called()
        self.assertEqual(worker.outcome, "failed")
        self.assertEqual([r.state for r in worker.report.rows], ["未完成", "未执行"])
        self.assertIn("键鼠", worker.report.reason)
        self.assertNotIn("私密信息", worker.report.as_text())

    def test_failed_login_or_exception_does_not_start_later_tasks(self):
        for result in (False, RuntimeError("stopped")):
            later = Mock()
            worker = self.runner(home.EnterGameModule, later)
            with patch.object(home.EnterGameModule, "run", side_effect=[result]):
                worker.run()
            self.assertEqual(worker.outcome, "failed")
            worker.auto.back_to_home.assert_not_called()
            later.assert_not_called()

    def test_immediate_and_mid_flow_cancellation(self):
        first, later = Mock(), Mock()
        worker = self.runner(first, later)
        worker.stop()
        worker.run()
        worker.init_auto.assert_not_called()
        first.assert_not_called()
        self.assertEqual(worker.outcome, "stopped")
        worker = self.runner(first, later)
        first.return_value.run.side_effect = worker.stop
        worker.run()
        worker.auto.stop.assert_called_once()
        self.assertEqual(worker.outcome, "stopped")
        later.assert_not_called()

    def test_only_skips_does_not_trigger_notification_or_exit(self):
        skip = Mock()
        skip.return_value.run.return_value = None
        config.inform_message.value = True
        worker = self.runner(skip)
        worker.run()
        self.assertEqual(worker.outcome, "skipped")
        worker.notify_power.assert_not_called()

    def test_post_action_only_for_success_and_current_window(self):
        page = home.Home("Daily")
        page.ComboBox_after_use.setCurrentIndex(3)
        self.game.return_value = 42
        with patch.object(home.win32gui, "IsWindow", return_value=True):
            for outcome in ("stopped", "skipped", "failed", "end"):
                worker = self.runner()
                worker.outcome = outcome
                if outcome == "end":
                    worker.stop()  # run() 结束，Qt 尚未分派 finished 时用户按停止。
                page.start_thread = worker
                page.finish_daily()
            self.post.assert_not_called()
            self.game.return_value = 99
            page.after_finish()
            self.post.assert_not_called()
            self.game.return_value = 42
            page.start_thread = self.runner()
            page.start_thread.outcome = "end"
            page.finish_daily()
            self.post.assert_called_once_with(42, home.win32con.WM_CLOSE, 0, 0)

    def test_startup_waits_for_ready_window_then_hands_off_once(self):
        page = home.Home("Daily")
        page.start_daily = Mock()
        page.waiting_tasks = ["task"]
        page.game_deadline = time.monotonic() + 120
        self.game.side_effect = [None, 42, 42, 42, 42]
        with patch.object(home.win32gui, "IsIconic", side_effect=[True, False, False, False]), \
                patch.object(home.win32gui, "GetClientRect", side_effect=[
                    home.win32gui.error(1400, "GetClientRect", "Invalid handle"),
                    (0, 0, 0, 0), (0, 0, 1920, 1080)]):
            for _ in range(4):
                page.check_game_open()
                page.start_daily.assert_not_called()
            page.check_game_open()
            page.check_game_open()
        page.start_daily.assert_called_once_with(["task"])
        self.assertIsNone(page.waiting_tasks)
        self.assertFalse(page.check_game_window_timer.isActive())

    def test_timeout_and_cancel_while_waiting(self):
        for expire in (True, False):
            page = home.Home("Daily")
            page.set_running(True)
            page.waiting_tasks = ["task"]
            page.check_game_window_timer.start(500)
            page.game_deadline = time.monotonic() - 1
            if expire:
                page.check_game_open()
            else:
                page.on_start_button_click()
            page.check_game_open()
            self.assertIsNone(page.waiting_tasks)
            self.assertFalse(page.is_running)
            self.assertFalse(page.check_game_window_timer.isActive())
            self.assertTrue(page.SimpleCardWidget_option.isEnabled())
            self.connect.assert_not_called()
            self.game.assert_not_called()
            self.post.assert_not_called()

    def test_invalid_channel_opens_settings_but_cannot_run(self):
        config.server_interface.value = 3
        config.CheckBox_entry_1.value = True
        config.CheckBox_open_game_directly.value = True
        config.auto_start_task.value = True
        window = MainWindow(self_check=True)
        self.addCleanup(window.close)
        self.assertEqual(config.server_interface.value, -1)
        self.assertEqual(window.settingInterface.serverCard.comboBox.currentText(), "请选择")
        self.assertEqual(window.stackedWidget.currentIndex(), 1)
        page = window.homeInterface
        page.on_start_button_click()
        self.assertFalse(page.is_running)
        self.launch.assert_not_called()
        self.connect.assert_not_called()
        self.game.assert_not_called()
        self.assertIn("账号封停", " ".join(s.text() for s in page.findChildren(home.BodyLabel)))
        self.assertEqual(page.findChild(home.HyperlinkButton).url.toString(), AGREEMENT_URL)

    def test_medicine_requires_logistics_and_explicit_checkbox(self):
        page = home.Home("Daily")
        self.assertFalse(page.CheckBox_is_use_power.isEnabled())
        page.ComboBox_power_usage.setCurrentIndex(1)
        self.assertTrue(page.CheckBox_is_use_power.isEnabled())
        self.assertFalse(page.ComboBox_power_day.isEnabled())
        page.CheckBox_is_use_power.setChecked(True)
        self.assertTrue(page.ComboBox_power_day.isEnabled())
        page.ComboBox_power_usage.setCurrentIndex(2)
        self.assertTrue(page.CheckBox_is_use_power.isEnabled())
        self.assertTrue(page.ComboBox_power_day.isEnabled())
        self.assertIn("期限", page.rows[3].detail)
        page.ComboBox_power_day.setCurrentIndex(2)
        self.assertIn("活动后勤", page.rows[3].detail)
        self.assertIn("3 天内", page.rows[3].detail)
        page.ComboBox_power_usage.setCurrentIndex(0)
        self.assertFalse(page.ComboBox_power_day.isEnabled())
        self.assertFalse(page.CheckBox_is_use_power.isEnabled())

    def test_real_qthread_finish_and_drain_on_window_close(self):
        window = MainWindow(self_check=True)
        page = window.homeInterface
        page.after_finish = Mock()
        started, release = Event(), Event()

        def slow_task():
            started.set()
            return release.wait(4)

        module = Mock()
        module.return_value.run.side_effect = slow_task
        self.connect.return_value = True
        page.start_daily([("测试", module)])
        thread = page.start_thread
        try:
            self.assertTrue(started.wait(2))
            self.assertTrue(page.is_running)
            self.assertFalse(window.close())
            self.assertTrue(thread.cancelled.is_set())
        finally:
            release.set()
            self.assertTrue(thread.wait(3000))
            QTest.qWait(60)
            QCoreApplication.processEvents()
        self.assertIsNone(page.start_thread)
        self.assertFalse(page.is_running)
        self.assertFalse(window.isVisible())
        page.after_finish.assert_not_called()
        self.post.assert_not_called()
