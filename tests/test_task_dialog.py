"""任务标签检查只允许在独立窗口手动开始。窗口、OCR 和按键全部隔离。"""
import os
import sys
import unittest
from contextlib import ExitStack
from unittest.mock import ANY, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

import SAA
from app.common.window_status import CaptureError, WindowStatus
from app.modules.get_reward.tab_check import TabResult
from app.view import task_tab_check as ui


class TaskDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["tests"])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.connect = self.stack.enter_context(patch.object(ui, "Automation"))
        self.check = self.stack.enter_context(patch.object(ui, "check_tabs", return_value=TabResult.DAY_OK))
        self.ocr = self.stack.enter_context(patch.object(ui, "ocr"))
        self.idle = self.stack.enter_context(patch.object(ui, "wait_for_quiet", return_value=None))
        self.timer = self.stack.enter_context(patch.object(ui, "QTimer"))

    def test_own_entry_cannot_combine_with_auto_or_other_modes(self):
        with patch.object(SAA.os, "chdir"), patch.object(ui, "run_tab_dialog", return_value=68) as open_check:
            for flags in (["--auto"], ["--check-first"], ["--self-check"], ["1"]):
                with patch.object(sys, "argv", ["SAA", "--check-task-tabs", *flags]):
                    self.assertEqual(SAA.main(), TabResult.CLOSED.exit_code)
            open_check.assert_not_called()
            with patch.object(sys, "argv", ["SAA", "--check-task-tabs"]):
                self.assertEqual(SAA.main(), TabResult.CLOSED.exit_code)
            open_check.assert_called_once_with()
        self.connect.assert_not_called()

    def dialog(self):
        widget = ui.TaskTabDialog()
        widget.setAttribute(Qt.WA_DontShowOnScreen)
        widget.show()
        self.addCleanup(widget.close)
        self.app.processEvents()
        return widget

    def test_only_open_and_cancel_do_not_connect(self):
        widget = self.dialog()
        self.assertFalse(widget.start_button.isDefault())
        self.assertIn("不领取奖励", widget.note.text())
        widget.cancel.click()
        self.assertEqual(widget.outcome, TabResult.CLOSED)
        self.connect.assert_not_called()
        self.check.assert_not_called()

    def test_explicit_start_checks_once_and_displays_result(self):
        widget = self.dialog()
        widget.start_button.click()
        widget.start()
        self.assertTrue(widget.worker.wait(5000))
        self.app.processEvents()
        self.assertIsNone(widget.worker)
        self.assertEqual(widget.outcome, TabResult.DAY_OK)
        self.assertIn("定期", widget.note.text())
        widget.start()
        self.connect.assert_called_once_with("尘白禁区", "UnrealWindow", ui.logger)
        self.check.assert_called_once_with(self.connect.return_value, ui.logger, progress=ANY)
        self.assertFalse(self.connect.return_value.allow_debug_screenshots)
        self.timer.return_value.start.assert_called_once_with(12000)

    def test_retry_is_manual_and_only_before_first_input(self):
        widget = self.dialog()
        self.idle.side_effect = (TabResult.BUSY, None)
        widget.start_button.click()
        self.assertTrue(widget.worker.wait(5000))
        self.app.processEvents()
        self.assertIs(widget.outcome, TabResult.BUSY)
        self.assertTrue(widget.start_button.isVisible())
        self.assertEqual(widget.start_button.text(), "重新检查")
        self.timer.return_value.start.assert_called_once_with(45000)
        self.check.assert_not_called()
        self.check.return_value = TabResult.AFTER_SWITCH
        widget.start_button.click()
        self.assertTrue(widget.worker.wait(5000))
        self.app.processEvents()
        self.assertIs(widget.outcome, TabResult.AFTER_SWITCH)
        self.assertTrue(widget.start_button.isHidden())
        self.assertIn("未点第二次", widget.note.text())
        widget.start()
        self.check.assert_called_once()
        self.assertEqual(self.connect.call_count, 2)

    def test_capture_error_and_partial_completion_never_offer_automatic_retries(self):
        for result in (TabResult.NO_RETURN, TabResult.AFTER_SWITCH, TabResult.AFTER_RETURN,
                       TabResult.NO_SWITCH, TabResult.INTERRUPTED, WindowStatus.DENIED):
            with self.subTest(result=result):
                self.check.return_value = result
                widget = self.dialog()
                widget.start_button.click()
                self.assertTrue(widget.worker.wait(5000))
                self.app.processEvents()
                self.assertIs(widget.outcome, result)
                self.assertTrue(widget.start_button.isHidden())
                self.assertIsNone(widget.worker)
                widget.close()

    def test_cancellation_or_failure_never_enters_daily_task(self):
        stopped = ui.TabCheckThread()
        stopped.stop()
        stopped.run()
        self.assertEqual(stopped.outcome, TabResult.INTERRUPTED)
        self.connect.assert_not_called()
        self.connect.side_effect = CaptureError(WindowStatus.DENIED)
        error = ui.TabCheckThread()
        error.run()
        self.assertEqual(error.outcome, WindowStatus.DENIED)
        self.check.assert_not_called()

    def test_close_while_initializing_requests_stop_and_blocks_inputs(self):
        worker = ui.TabCheckThread()
        self.ocr.instance_ocr.side_effect = worker.stop
        worker.run()
        self.connect.return_value.stop.assert_called_once()
        self.check.assert_not_called()
        self.assertEqual(worker.outcome, TabResult.INTERRUPTED)
