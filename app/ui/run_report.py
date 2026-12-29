"""日常主页中的上次执行记录。与原始日志分开，复制时只复制本页文字。"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from app.common.daily_report import OUTCOMES, format_duration
from app.ui.daily_widgets import action, label, make_scroll, rule


class ReportView(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("dailyPanel")
        self.report = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        header.addWidget(label("执行报告", "section"))
        header.addStretch(1)
        self.copy_button = action("复制摘要", compact=True)
        self.copy_button.clicked.connect(self.copy_summary)
        self.close_button = action("返回清单")
        header.addWidget(self.copy_button)
        header.addWidget(self.close_button)
        layout.addLayout(header)
        layout.addWidget(rule())
        self.scroll = make_scroll()
        layout.addWidget(self.scroll, 1)
        self.content = QVBoxLayout(self.scroll.widget())
        self.content.setContentsMargins(2, 2, 8, 3)
        self.content.setSpacing(6)
        self.notice = label("", "note", wrap=True)
        layout.addWidget(self.notice)
        self.set_report(None)

    def copy_summary(self):
        if self.report is not None:
            QApplication.clipboard().setText(self.report.as_text())
            self.copy_button.setText("已复制")

    def set_report(self, report, *, saved=True):
        self.report = report
        self.copy_button.setEnabled(report is not None)
        self.copy_button.setText("复制摘要")
        while self.content.count():
            old = self.content.takeAt(0).widget()
            if old:
                old.hide()
                old.deleteLater()
        self.notice.setVisible(report is not None)
        if report is None:
            self.content.addStretch(1)
            self.content.addWidget(label("还没有执行记录", "strong"), 0, Qt.AlignCenter)
            self.content.addWidget(label("结束后，这里会显示每项任务的耗时和结果。", "note"),
                                   0, Qt.AlignCenter)
        else:
            top = QFrame()
            top.setObjectName("subPanel")
            summary = QVBoxLayout(top)
            summary.setContentsMargins(14, 10, 14, 10)
            summary.setSpacing(5)
            title = f"{report.mode}   ·   {report.started}   ·   耗时 {format_duration(report.ms)}"
            summary.addWidget(label(title, "note", wrap=True))
            summary.addWidget(label(report.summary, "strong", wrap=True))
            if report.reason:
                summary.addWidget(label(report.reason, "warning", wrap=True))
            top.setAccessibleName(OUTCOMES[report.outcome])
            self.content.addWidget(top)
            for i, result in enumerate(report.rows):
                if i:
                    self.content.addWidget(rule())
                self.content.addWidget(self._result(result))
            self.notice.setText(("仅保留最近一轮。" if saved else "本次报告未写入磁盘，请及时复制。")
                                + "“已完成”表示流程结束，请在游戏中核对实际到账。")
        self.content.addStretch(1)
        self.scroll.verticalScrollBar().setValue(0)

    @staticmethod
    def _result(result):
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(5, 4, 5, 4)
        layout.setSpacing(10)
        widget.setMinimumHeight(34)
        title = label(result.name, "strong")
        title.setFixedWidth(66)
        layout.addWidget(title)
        tone = {"已完成": "accent", "未完成": "error", "已停止": "warning",
                "已跳过": "warning"}.get(result.state, "note")
        state = label(result.state, tone)
        state.setFixedWidth(47)
        layout.addWidget(state)
        layout.addWidget(label(result.detail, "note", wrap=True), 1)
        duration = label(result.duration, "note")
        duration.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        layout.addWidget(duration)
        return widget
