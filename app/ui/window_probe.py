"""用独立的只读进程检查窗口，避免无响应的 PrintWindow 卡住主界面。"""
import sys
from functools import partial
from pathlib import Path

from PyQt5.QtCore import QObject, QProcess, QTimer, pyqtSignal

from app.common.window_status import WindowStatus, game_window_title


class WindowProbe(QObject):
    completed = pyqtSignal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.process = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)

    @property
    def running(self):
        return self.process is not None

    def start(self, channel):
        if self.running:
            return
        if not game_window_title(channel):
            self.completed.emit(WindowStatus.CHANNEL)
            return
        args = ["--check-window", str(channel)]
        if not getattr(sys, "frozen", False):
            args[:0] = ["-B", "-X", "utf8", str(Path(__file__).resolve().parents[2] / "SAA.py")]
        process = self.process = QProcess(self)
        process.finished.connect(partial(self._finished, process))
        process.errorOccurred.connect(partial(self._failed, process))
        self.timer.start(12_000)
        process.start(sys.executable, args)

    def _finished(self, process, code, status):
        if process is self.process:
            result = WindowStatus.from_exit_code(code) if status == QProcess.NormalExit else WindowStatus.CHECK_FAILED
            self._complete(result)

    def _failed(self, process, error):
        if process is self.process and error == QProcess.FailedToStart:
            self._complete(WindowStatus.CHECK_FAILED)

    def _timeout(self):
        self._complete(WindowStatus.TIMEOUT)

    def cancel(self):
        self._complete(None)

    def _complete(self, result):
        process, self.process = self.process, None
        if process is None:
            return
        self.timer.stop()
        if process.state() != QProcess.NotRunning:
            process.kill()
            process.waitForFinished(1000)
        process.deleteLater()
        if result is not None:
            self.completed.emit(result)
