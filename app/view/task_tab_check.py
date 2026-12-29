"""独立的任务标签检查。启动只显示说明，必须由用户在本窗口开始。"""
import sys
from threading import Event

from PyQt5.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from app.common.logger import logger
from app.common.window_status import CaptureError, game_window_title
from app.modules.automation.automation import Automation
from app.modules.get_reward.tab_check import TabResult, check_tabs, wait_for_quiet
from app.modules.ocr import ocr

# 只有未按下过标签的情况才在原窗口提供手动重试。
RETRYABLE = (TabResult.NO_MENU, TabResult.BUSY, TabResult.BEFORE_SWITCH, TabResult.FIRST_MISSING)


class TabCheckThread(QThread):
    progress = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cancelled = Event()
        self.auto = None
        self.outcome = TabResult.INTERRUPTED

    def stop(self):
        self.cancelled.set()
        if self.auto is not None:
            self.auto.stop()

    def run(self):
        try:
            if self.cancelled.is_set():
                return
            self.auto = Automation(game_window_title(0), "UnrealWindow", logger)
            self.auto.allow_debug_screenshots = False
            ocr.instance_ocr()
            if self.cancelled.is_set():
                return
            self.progress.emit("请松开键鼠，静置 1 秒后开始核对…")
            idle = wait_for_quiet(self.auto)
            if idle is not None:
                self.outcome = idle
            elif not self.cancelled.is_set():
                self.progress.emit("正在确认当前选中的任务标签…")
                self.outcome = check_tabs(self.auto, logger, progress=self.progress.emit)
        except CaptureError as exc:
            self.outcome = exc.status
        except Exception:  # noqa: BLE001  只向界面报告固定的错误类别
            self.outcome = TabResult.ERROR
        finally:
            if self.cancelled.is_set():
                self.outcome = TabResult.INTERRUPTED
            self.auto = None


class TaskTabDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.worker = None
        self.dismiss = QTimer(self)
        self.dismiss.setSingleShot(True)
        self.dismiss.timeout.connect(self.reject)
        self.outcome = TabResult.CLOSED
        self.setWindowTitle("SAA · 任务标签检查")
        self.setWindowIcon(QIcon("app/resource/images/logo.ico"))
        self.setWindowFlags(Qt.Dialog | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint)
        self.setFixedWidth(492)
        self.setStyleSheet("""
            QDialog { background: #101a28; }
            QLabel, QPushButton { font: 14px 'Microsoft YaHei UI'; color: #e7f0fa; }
            QLabel#title { font-size: 23px; font-weight: bold; }
            QLabel#notice { color: #afc4d9; font-size: 13px; }
            QLabel#result { color: #76ecda; background: #1c2d40; padding: 12px; border-radius: 8px; }
            QPushButton { background: #26394e; padding: 8px 18px; border-radius: 6px; }
            QPushButton:hover { background: #354f69; }
            QPushButton#start { background: #6ae5d6; color: #0d2734; font-weight: bold; }
            QPushButton#start:hover { background: #92f4e7; }
            QPushButton:disabled { color: #8597aa; background: #24374a; }
        """)
        body = QVBoxLayout(self)
        body.setContentsMargins(26, 24, 26, 22)
        body.setSpacing(15)
        for key, text in (
            ("title", "任务标签检查"),
            ("help", "请在游戏中打开「任务」，停在日常或定期页。\n检查时会切换标签再回到原页，请暂时不要动键鼠。"),
            ("result", "等待开始 · 不领取奖励，不保存画面"),
            ("notice", "不会启动日常。未经许可使用自动化工具可能导致账号封停。"),
        ):
            label = QLabel(text)
            label.setObjectName(key)
            label.setWordWrap(True)
            body.addWidget(label)
            if key == "result":
                self.note = label
        actions = QHBoxLayout()
        actions.addStretch()
        self.cancel = QPushButton("关闭")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.start_button = QPushButton("开始检查")
        self.start_button.setObjectName("start")
        self.start_button.setAutoDefault(False)
        self.start_button.clicked.connect(self.start)
        actions.addWidget(self.cancel)
        actions.addWidget(self.start_button)
        body.addLayout(actions)

    def start(self):
        if self.worker is not None or self.outcome not in (TabResult.CLOSED, *RETRYABLE):
            return
        self.dismiss.stop()
        self.start_button.hide()
        self.cancel.setText("停止")
        self.note.setText("准备识别任务页，请暂时不要动键鼠…")
        self.worker = TabCheckThread(self)
        self.worker.progress.connect(self.show_progress)
        self.worker.finished.connect(self.finished_check)
        self.worker.start()

    def show_progress(self, message):
        if self.worker is not None and not self.worker.cancelled.is_set():
            self.note.setText(message)

    def finished_check(self):
        self.outcome = self.worker.outcome
        self.worker.deleteLater()
        self.worker = None
        self.note.setText(self.outcome.title)
        self.cancel.setText("关闭")
        self.cancel.setEnabled(True)
        if self.outcome in RETRYABLE:
            self.start_button.setText("重新检查")
            self.start_button.show()
        self.adjustSize()
        self.dismiss.start(45000 if self.outcome in RETRYABLE else 12000)

    def reject(self):
        if self.worker is not None:
            self.worker.stop()
            self.cancel.setEnabled(False)
            self.note.setText("正在停止，等待当前识别返回…")
            return
        self.dismiss.stop()
        super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            self.reject()
            event.ignore()
        else:
            super().closeEvent(event)


def run_tab_dialog():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    app = QApplication([sys.argv[0]])
    dialog = TaskTabDialog()
    dialog.exec()
    app.processEvents()
    return dialog.outcome.exit_code
