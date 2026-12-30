"""离屏核对本地修复版标识和登录进度。隔离设置、启动、窗口检查及键鼠输入。"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

if __package__:
    from . import test_daily_modes as ui
else:
    import test_daily_modes as ui

home, main_window = ui.home, ui.main_window


class DailyConnectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = ui.QApplication.instance() or ui.QApplication(["offline-login-progress"])

    def test_daily_connection_selects_window_input_only_on_success(self):
        for flags, connected, expected in (
            ([], True, True), (["--foreground-input"], True, False),
            (["--keep-cursor", "--foreground-input"], True, True), ([], False, False),
        ):
            thread = home.StartThread([("自动登录", home.EnterGameModule)])
            thread.auto = Mock()
            with self.subTest(flags=flags, connected=connected), \
                    patch.object(home.sys, "argv", ["test", *flags]), \
                    patch.object(home.BaseTask, "init_auto", return_value=connected):
                self.assertEqual(thread.init_auto("game"), connected)
                self.assertEqual(thread.auto.keep_cursor.call_count, int(expected))


class LoginProgressTests(unittest.TestCase):
    setUp = ui.DailyModes.setUp
    page = ui.DailyModes.page
    worker = ui.DailyModes.worker
    dispose = staticmethod(ui.DailyModes.dispose)

    @classmethod
    def setUpClass(cls):
        cls.app = ui.QApplication.instance() or ui.QApplication(["offline-login-progress"])

    def test_only_exact_local_executable_name_can_add_a_label(self):
        for name, frozen, suffix in (
            ("SAA-Daily-修复版5.exe", True, " · 修复版5"),
            ("SAA-Daily-修复版12.exe", True, " · 修复版12"),
            ("SAA-Daily.exe", True, ""),
            ("SAA-Daily-修复版5.exe", False, ""),
            ("SAA-Daily-修复版.exe", True, ""),
            ("SAA-Daily-修复版５.exe", True, ""),
            ("SAA-Daily-修复版5.exe.bak", True, ""),
            ("SAA-Daily-修复版5 (1).exe", True, ""),
            ("个人-SAA-Daily-修复版5.exe", True, ""),
        ):
            app = SimpleNamespace(frozen=frozen, executable=str(self.temp / name), argv=["SAA-Daily-修复版1.exe"])
            with self.subTest(name=name, frozen=frozen), patch.object(main_window, "sys", app):
                self.assertEqual(main_window._window_title(), "SAA 日常维护版" + suffix + " · 保持光标")
                app.argv.append("--foreground-input")
                self.assertEqual(main_window._window_title(), "SAA 日常维护版" + suffix)
                app.argv.append("--keep-cursor")
                self.assertEqual(main_window._window_title(), "SAA 日常维护版" + suffix + " · 保持光标")

    def test_offscreen_title_and_startup_log_identify_the_same_instance(self):
        app = SimpleNamespace(frozen=True, executable=str(self.temp / "SAA-Daily-修复版5.exe"), argv=["test"])
        for version, shown in (("2.0.7-daily.14", "2.0.7-daily.14"), ("私密路径", "版本未知")):
            with self.subTest(version=version), patch.object(main_window, "sys", app), \
                    patch.object(home, "REPORT_PATH", self.path), patch.object(main_window, "logger") as log, \
                    patch.object(main_window, "get_local_version", return_value=version), \
                    patch.object(main_window, "threading"), patch.object(main_window, "SystemThemeListener"), \
                    patch.object(main_window, "ocr"), patch.object(main_window, "matcher"), \
                    patch.object(main_window.MainWindow, "save_log"), patch.object(main_window.MainWindow, "save_position"):
                window = main_window.MainWindow()
                try:
                    self.assertEqual(window.windowTitle(), "SAA 日常维护版 · 修复版5 · 保持光标")
                    log.info.assert_called_once_with("已启动 %s · %s", window.windowTitle(), shown)
                    self.assertIsNone(window.homeInterface.start_thread)
                    self.init.assert_not_called()
                    self.launch.assert_not_called()
                    self.post.assert_not_called()
                finally:
                    window.close()

    def test_stopping_records_last_announced_stage_and_never_restores_stale_banner(self):
        page = self.page()
        later = Mock()
        with patch.object(home.StartThread, "start"):
            page.start_daily([("自动登录", home.EnterGameModule), ("领取物资", later)])
        worker = page.start_thread
        worker.init_auto, worker.auto, worker.logger = Mock(return_value=True), Mock(), self.log
        waiting = "请按 Alt+Tab 切到游戏，松开键鼠"
        sent = "已点击开始游戏，等待大厅"
        states = []

        def login(module):
            for stage in (waiting, sent):
                module._progress(stage)
                states.append(page.banner.state.text())
            module.report_detail = "点击开始游戏后截图失败，请检查游戏窗口"
            worker.stop()
            module.on_login_progress("不应覆盖停止提示")
            states.append(page.banner.state.text())
            raise RuntimeError("已停止")

        with patch.object(home.EnterGameModule, "run", login):
            worker.run()
        self.assertEqual(states, [waiting, sent, sent])
        self.assertEqual(worker.outcome, "stopped")
        self.assertEqual(worker.report.reason, "用户停止了本轮任务")
        self.assertEqual([r.state for r in worker.report.rows], ["已停止", "未执行"])
        self.assertEqual(worker.report.rows[0].detail, sent)
        self.assertNotIn("截图失败", worker.report.as_text())
        later.assert_not_called()
        page.finish_daily()
        self.assertEqual(page.banner.state.text(), "已停止执行")

    def test_no_observed_login_stage_keeps_default_stop_reason(self):
        worker = self.worker([("自动登录", home.EnterGameModule)])

        def stop(module):
            module.login_progress = ""
            module.report_detail = "登录截图失败，请检查游戏窗口"
            worker.stop()

        with patch.object(home.EnterGameModule, "run", stop):
            worker.run()
        self.assertEqual(worker.report.rows[0].detail, "用户停止了本轮任务")
