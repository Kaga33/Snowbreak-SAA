"""日常页的主题、画布和通用控件。所有尺寸均为 Qt 逻辑像素。"""

import re
from dataclasses import dataclass
from html import escape, unescape

from PyQt5.QtCore import QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPolygonF,
    QRadialGradient,
    QTextBlockFormat,
    QTextCursor,
)
from PyQt5.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QWidget,
)
from qfluentwidgets import CheckBox, isDarkTheme, qconfig
from qfluentwidgets import FluentIcon as FIF


@dataclass(frozen=True)
class Colors:
    base: str
    panel: str
    field: str
    hover: str
    line: str
    text: str
    secondary: str
    muted: str
    accent: str
    active: str
    gold: str
    purple: str
    error: str


DARK = Colors(
    "#101722", "#192330", "#202e3e", "#293c50", "#304254",
    "#f1f6fb", "#b3c5d6", "#96adbf", "#61e4d4", "#163f45",
    "#f5bf72", "#bfabff", "#ff989c",
)
LIGHT = Colors(
    "#edf3f8", "#ffffff", "#f4f7fb", "#eaf1f7", "#d7e1ea",
    "#15273a", "#42586e", "#5a7085", "#007467", "#dbf5f1",
    "#965800", "#7042ae", "#b63041",
)


def colors():
    return DARK if isDarkTheme() else LIGHT


def font(size=14, bold=False):
    face = QFont("Microsoft YaHei UI")
    face.setPixelSize(size)
    face.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return face


def label(text, kind="body", *, wrap=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setProperty("tone", kind)
    widget.setWordWrap(wrap)
    if wrap:
        widget.setMinimumWidth(1)
    return widget


def rule():
    line = QFrame()
    line.setObjectName("divider")
    line.setFixedHeight(1)
    return line


def action(text, *, compact=False):
    button = QPushButton(text)
    button.setProperty("kind", "link" if compact else "secondary")
    button.setCursor(Qt.PointingHandCursor)
    button.setMinimumHeight(30 if compact else 34)
    return button


def make_scroll():
    area = QScrollArea()
    area.setObjectName("dailyScroll")
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.setFrameShape(QScrollArea.NoFrame)
    area.viewport().setObjectName("scrollViewport")
    area.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
    area.verticalScrollBar().setSingleStep(36)
    contents = QWidget()
    contents.setObjectName("scrollBody")
    area.setWidget(contents)
    return area


def segmented(labels):
    group = QButtonGroup()
    layout = QHBoxLayout()
    layout.setSpacing(2)
    for i, name in enumerate(labels):
        button = action(name, compact=True)
        button.setProperty("kind", "tab")
        button.setCheckable(True)
        group.addButton(button, i)
        layout.addWidget(button)
    group.button(0).setChecked(True)
    return group, layout


def apply_style(root):
    c = colors()
    root.setStyleSheet(f"""
        QFrame#dailyPanel {{ background: {c.panel}; border-radius: 13px; border: 1px solid {c.line}; }}
        QFrame#divider {{ background: {c.line}; border: 0; }}
        QFrame#subPanel {{ background: {c.field}; border: 0; border-radius: 9px; }}
        QLabel[tone] {{
            font: 14px "Microsoft YaHei UI"; color: {c.text}; background: transparent; border: 0;
        }}
        QLabel[tone=small] {{ font-size: 12px; color: {c.muted}; }}
        QLabel[tone=note] {{ font-size: 13px; color: {c.secondary}; }}
        QLabel[tone=warning] {{ font-size: 13px; color: {c.gold}; }}
        QLabel[tone=error] {{ font-size: 13px; color: {c.error}; }}
        QLabel[tone=strong] {{ font-weight: 600; }}
        QLabel[tone=section] {{ font-size: 17px; font-weight: 600; }}
        QLabel[tone=accent] {{ font-size: 13px; font-weight: 600; color: {c.accent}; }}
        QLabel[tone=error] {{ font-size: 13px; font-weight: 600; color: {c.error}; }}
        QLineEdit[shopNumber=true] {{
            background: {c.field}; color: {c.text}; border: 1px solid {c.line}; border-radius: 7px;
            padding: 0 7px; font: 14px "Microsoft YaHei UI"; selection-background-color: {c.active};
            selection-color: {c.accent};
        }}
        QLineEdit[shopNumber=true]:focus {{ border-color: {c.accent}; }}
        QLineEdit[shopNumber=true]:disabled {{ color: {c.muted}; background: {c.base}; }}
        QLineEdit[shopNumber=true][invalid=true] {{ border-color: {c.error}; }}
        QLabel[tone]:disabled {{ color: {c.muted}; }}
        QPushButton[kind] {{
            color: {c.text}; background: {c.field}; border: 1px solid {c.line};
            border-radius: 7px; font: 13px "Microsoft YaHei UI"; padding: 0 12px;
        }}
        QPushButton[kind=link] {{ color: {c.accent}; background: transparent; border-color: transparent;
            padding: 0 7px; }}
        QPushButton[kind=tab] {{ background: transparent; color: {c.secondary};
            border-color: transparent; border-radius: 6px; padding: 0 10px; }}
        QPushButton[kind]:hover {{ background: {c.hover}; }}
        QPushButton[kind]:checked, QPushButton[kind]:pressed {{ color: {c.accent};
            background: {c.active}; font-weight: 600; }}
        QPushButton[kind]:disabled {{ color: {c.muted}; background: transparent; }}
        QPushButton[kind]:focus {{ border: 1px solid {c.accent}; }}
        QScrollArea#dailyScroll, QWidget#scrollBody, QWidget#scrollViewport {{ border: 0; background: transparent; }}
        QScrollBar:vertical {{ width: 9px; background: transparent; }}
        QScrollBar::handle:vertical {{ background: {c.muted}; border-radius: 3px;
            min-height: 30px; margin: 0 0 0 3px; }}
        QScrollBar::handle:vertical:hover {{ background: {c.accent}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QScrollBar:horizontal {{ height: 10px; background: transparent; }}
        QScrollBar::handle:horizontal {{ background: {c.muted}; border-radius: 3px;
            min-width: 30px; margin: 4px 0 0 0; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
        QTextBrowser#dailyLog, QTextBrowser#redeemCodes {{
            background: {c.base}; color: {c.text}; border: 0;
            font: 13px "Microsoft YaHei UI"; border-radius: 7px; padding: 4px 8px;
        }}
    """)


def rounded(painter, rect, fill, stroke=None, radius=8, width=1):
    painter.setPen(QPen(QColor(stroke), width) if stroke else Qt.NoPen)
    painter.setBrush(QColor(fill) if isinstance(fill, str) else fill)
    painter.drawRoundedRect(QRectF(rect), radius, radius)


def draw_text(painter, rect, text, ink, size=14, bold=False, align=Qt.AlignLeft):
    painter.setFont(font(size, bold))
    painter.setPen(QColor(ink))
    painter.drawText(rect, align | Qt.AlignVCenter | Qt.TextSingleLine,
                     painter.fontMetrics().elidedText(text, Qt.ElideRight, rect.width()))


class Panorama(QWidget):
    """随窗口伸缩的山脊和极光。左右两端留给标题与启动按钮。"""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(94)
        self.title = QLabel("日常任务", self)
        self.title.setStyleSheet('font: 600 24px "Microsoft YaHei UI"; color: #f6fcff;')
        self.state = QLabel(self)
        self.state.setStyleSheet('font: 13px "Microsoft YaHei UI"; color: #c2dfe8;')
        self.mode_switch = QFrame(self)
        self.mode_switch.setObjectName("modeSwitch")
        self.mode_group, choices = segmented(("自定义", "纯领取"))
        self.mode_switch.setLayout(choices)
        choices.setContentsMargins(3, 3, 3, 3)
        self.mode_switch.setStyleSheet("""
            QFrame#modeSwitch { background: rgba(8, 30, 48, 184); border-radius: 9px; }
            QPushButton[kind=tab] { color: #d4eaf0; font-size: 13px; border-radius: 6px;
                background: transparent; padding: 0 10px; border: 1px solid transparent; }
            QPushButton[kind=tab]:hover { background: #23526a; }
            QPushButton[kind=tab]:checked { color: #cbfffa; background: #206164; font-weight: 600; }
            QPushButton[kind=tab]:focus { border-color: #7ff5e5; }
        """)
        self.mode_group.button(0).setToolTip("按自己的清单执行")
        self.mode_group.button(1).setToolTip("仅检查好友体力、免费物资及日常和定期奖励")
        self.trigger = RunButton(self)
        self.set_state("按清单顺序执行，任务奖励仅领日常和定期")

    def set_state(self, text):
        self.state.setText(text)
        self.state.setAccessibleName(text)

    def resizeEvent(self, event):
        w, h = self.width(), self.height()
        y = h // 2
        self.title.setGeometry(24, y - 34, 111, 38)
        self.mode_switch.setGeometry(139, y - 33, 150, 36)
        self.state.setGeometry(25, y + 6, w - 235, 22)
        self.trigger.setGeometry(w - 187, y - 23, 162, 46)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        sky = QLinearGradient(0, 0, w, -0.24 * h)
        for t, color in [(0, "#17354b"), (.35, "#20526a"), (.68, "#428da2"), (1, "#143e55")]:
            sky.setColorAt(t, QColor(color))
        rounded(p, self.rect(), sky, radius=14)
        # 用等比例坐标绘制峰顶，多出的宽度由低山补齐。
        from PyQt5.QtGui import QPainterPath
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 14, 14)
        p.setClipPath(clip)
        p.translate(w * .60, 0)
        p.scale(h / 100, h / 100)

        def polygon(fill, *pts):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(fill) if isinstance(fill, str) else fill)
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        glow = QRadialGradient(74, 57, 240)
        glow.setColorAt(0, QColor(158, 249, 236, 175))
        glow.setColorAt(1, QColor(104, 205, 228, 0))
        p.fillRect(-170, 0, 492, 110, glow)
        for x, y, r in [(-353, 31, 1.3), (-267, 20, .8), (-218, 44, .9), (-173, 13, 1.4),
                        (-142, 25, .7), (-87, 9, .9), (-37, 31, 1.1), (19, 18, 1),
                        (97, 10, 1.25), (136, 26, .8), (213, 19, 1.1), (260, 9, .7)]:
            p.setBrush(QColor(222, 255, 255, 184))
            p.drawEllipse(QPointF(x, y), r, r)
        p.setBrush(QColor("#d6fbf4"))
        p.drawEllipse(QPointF(73, 50), 27, 27)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(212, 253, 255, 100), .7))
        p.drawEllipse(QPointF(73, 50), 34, 34)
        polygon("#739fb0", (-410, 100), (-224, 51), (-190, 66), (-141, 42), (-115, 55),
                (-87, 28), (-24, 61), (9, 44), (51, 72), (101, 49), (135, 56),
                (197, 27), (235, 55), (289, 36), (460, 110))
        polygon("#a7d2d8", (-314, 104), (-164, 69), (-114, 71), (-69, 40), (-57, 43),
                (-18, 13), (23, 44), (33, 42), (66, 67), (120, 42), (215, 104))
        polygon("#3a718b", (-113, 100), (-18, 13), (-27, 38), (-21, 34), (-6, 51),
                (2, 45), (18, 62), (4, 42), (53, 69), (78, 103))
        polygon("#d2edf0", (-104, 67), (-69, 40), (-57, 43), (-18, 13), (-39, 38),
                (-43, 36), (-61, 56), (-70, 47))
        polygon("#e2f8f8", (-18, 13), (-6, 35), (-4, 29), (11, 42), (5, 32))
        polygon("#26607a", (-440, 102), (-253, 72), (-202, 80), (-145, 65), (-117, 76),
                (-68, 53), (-25, 73), (1, 60), (39, 77), (101, 55), (113, 56), (160, 31),
                (210, 69), (242, 51), (301, 74), (540, 103))
        polygon("#76aebb", (97, 57), (160, 31), (154, 49), (148, 43), (128, 61),
                (135, 49), (112, 62))
        polygon("#17425d", (-400, 102), (-230, 90), (-154, 79), (-127, 83), (-89, 68),
                (-36, 84), (-8, 78), (72, 96), (127, 75), (151, 79), (208, 63),
                (238, 72), (325, 59), (510, 107))
        polygon("#122f46", (-380, 104), (-246, 89), (-186, 95), (-145, 89), (-78, 96),
                (-24, 90), (10, 96), (126, 100), (226, 79), (291, 70), (407, 87), (460, 109))
        p.resetTransform()
        shade = QLinearGradient(0, 0, w, 0)
        for t, opacity in [(0, 170), (.24, 124), (.51, 0), (.68, 0), (.84, 120), (1, 168)]:
            shade.setColorAt(t, QColor(12, 33, 57, opacity))
        p.fillRect(self.rect(), shade)


class RunButton(QAbstractButton):
    def __init__(self, parent):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.set_running(False)

    def set_running(self, running, stopping=False):
        self.running = running
        self.setEnabled(not stopping)
        self.setText("正在停止" if stopping else "停止执行" if running else "开始执行")
        self.setShortcut("F1")
        self.setToolTip(f"{self.text()}  (F1)")
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = QColor("#ffafb2" if self.running else "#67efdb")
        if self.isDown():
            bg = bg.darker(118)
        elif self.underMouse():
            bg = bg.lighter(112)
        if not self.isEnabled():
            bg = QColor("#a2b6c6")
        ink = "#102d37"
        rounded(p, self.rect().adjusted(1, 1, -1, -1), bg,
                "#ffffff" if self.hasFocus() else None, 10, 2)
        if self.running:
            rounded(p, QRect(17, 17, 12, 12), ink, radius=2)
        else:
            FIF.PLAY_SOLID.render(p, QRectF(16, 15, 15, 16), fill=ink)
        draw_text(p, QRect(40, 0, 77, 46), self.text(), ink, 15, True)
        rounded(p, QRect(115, 12, 32, 22), QColor(13, 47, 61, 26), radius=5)
        draw_text(p, QRect(115, 12, 32, 22), "F1", ink, 12, True, Qt.AlignCenter)


class TaskRow(QAbstractButton):
    """一个检查框只控制是否加入队列，其余整行进入详情。"""

    def __init__(self, name, icon, key):
        super().__init__()
        self.setText(name)
        self.icon_type = icon
        self.detail = ""
        self.short_detail = ""
        self.result = ""
        self.active = False
        self.fixed = False
        self.excluded = False
        self.warning = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(50)
        self.setMaximumHeight(78)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(f"查看{name}设置")
        self.check = CheckBox(self)
        self.check.setObjectName(key)
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.setFixedSize(28, 32)
        self.check.setAccessibleName(f"执行{name}")
        self.check.setToolTip(f"将{name}加入或移出日常")
        self.check.toggled.connect(self.update)

    def show_summary(self, text, warning=False, short_detail=""):
        self.detail = text
        self.short_detail = short_detail or ("需检查" if warning else "")
        self.warning = warning
        self.setToolTip(f"{self.text()} · {text}")
        self.setAccessibleDescription(text)
        self.update()

    def resizeEvent(self, event):
        self.check.move(self.width() - 39, (self.height() - 32) // 2)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, y = self.width(), self.height() // 2
        c = colors()
        fill = c.active if self.active else c.hover if self.underMouse() and self.isEnabled() else c.panel
        rounded(p, self.rect().adjusted(1, 1, -1, -1), fill, c.accent if self.hasFocus() else None)
        if self.active:
            rounded(p, QRect(1, y - 13, 3, 26), c.accent, radius=2)
        if self.fixed and self.check.isChecked():
            # 固定清单使用只读标记，避免禁用复选框的灰色遮住勾选状态。
            rounded(p, QRect(w - 38, y - 10, 20, 20), c.accent, radius=10)
            FIF.ACCEPT.render(p, QRectF(w - 34, y - 6, 12, 12), fill=c.base)
        if self.excluded:
            p.setOpacity(.6)
        fg = c.accent if self.active else c.text
        self.icon_type.render(p, QRectF(16, y - 9, 19, 19), fill=c.accent if self.active else c.secondary)
        if self.result:
            secondary = {"未完成": c.error, "已跳过": c.gold, "已停止": c.muted, "未执行": c.muted,
                         "等待执行": c.secondary}.get(self.result, c.accent)
        else:
            secondary = c.gold if self.short_detail and self.check.isChecked() else c.secondary
        if self.height() < 45:
            draw_text(p, QRect(49, y - 12, w - 95, 24), self.text(), fg, 14, True)
            status = self.result or (self.short_detail if self.check.isChecked() else "")
            if status:
                draw_text(p, QRect(112, y - 12, w - 161, 24), status, secondary, 12, False, Qt.AlignRight)
            return
        draw_text(p, QRect(49, y - 21, w - 95, 23), self.text(), fg, 14, True)
        status = "本轮不执行" if self.excluded else self.result or self.detail
        draw_text(p, QRect(49, y + 1, w - 94, 19), status, secondary, 12)


class ShopNumber(QLineEdit):
    """按原文校验，避免滚轮、输入中途的值或越界截断改变本轮限额。"""

    def __init__(self, title, minimum, maximum, width):
        super().__init__()
        self.minimum, self.maximum = minimum, maximum
        self.setFixedSize(width, 33)
        self.setProperty("shopNumber", True)
        self.setAccessibleName(title)
        self.setToolTip(f"{title}（{minimum} 到 {maximum:,} 的整数）")
        self.setInputMethodHints(Qt.ImhDigitsOnly)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.textChanged.connect(self._validate)

    def setValue(self, value):
        self.setText(str(value))
        self._validate()

    def value(self):
        text = self.text().strip()
        if not re.fullmatch(r"[0-9]{1,8}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2}", text):
            return None
        number = int(text.replace(",", ""))
        return number if self.minimum <= number <= self.maximum else None

    def _validate(self):
        invalid = self.value() is None
        if self.property("invalid") != invalid:
            self.setProperty("invalid", invalid)
            self.style().unpolish(self)
            self.style().polish(self)


class ShopChoice(QCheckBox):
    """整行都可点击，沿用实际商品键和复选框的键盘语义。"""

    def __init__(self, name):
        super().__init__(name)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(44)

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        checked = self.isChecked()
        hover = self.underMouse() and self.isEnabled()
        edge = c.accent if checked or self.hasFocus() else c.muted if hover else c.line
        fill = c.active if checked else c.hover if hover else c.field
        rounded(p, self.rect().adjusted(1, 1, -1, -1), fill, edge, 8, 2 if self.hasFocus() else 1)
        y = self.height() // 2
        indicator = QRect(13, y - 9, 18, 18)
        rounded(p, indicator, c.accent if checked else Qt.transparent, None if checked else c.muted, 5)
        if checked:
            FIF.ACCEPT.render(p, QRectF(16, y - 6, 12, 12), fill=c.base)
        draw_text(p, QRect(41, 0, self.width() - 49, self.height()), self.text(),
                  c.accent if checked else c.text, 14, checked)


class LogView(QTextBrowser):
    """保留可选中文字及 HTML 导出，用当前主题显示时间、级别和消息。"""

    latest = pyqtSignal(str, str)
    _entry = re.compile(r'<span style="color: [a-z]+;">(\d\d:\d\d:\d\d) - ([A-Z]+) - (.*)</span><br/>', re.DOTALL)

    def __init__(self):
        super().__init__()
        self.setObjectName("dailyLog")
        self.setOpenLinks(False)
        self.setMinimumSize(0, 0)
        self.setPlaceholderText("等待运行消息")
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        qconfig.themeChangedFinished.connect(self.refresh_colors)
        self.records = []

    def insertHtml(self, message):
        match = self._entry.fullmatch(message)
        when, level, body = match.groups() if match else ("", "", message.strip())
        if not body.strip():
            return
        body = unescape(body) if match else body
        self.records.append((when, level, body))
        self._append(when, level, body)
        self.latest.emit(level, f"{when}    {body.splitlines()[0]}".strip())

    def insertPlainText(self, text):
        # BaseInterface 为每条消息附带一个换行，已由 _append 统一处理。
        if text != "\n":
            super().insertPlainText(text)

    def _append(self, when, level, body):
        c = colors()
        ink = {"ERROR": c.error, "CRITICAL": c.error, "WARNING": c.gold,
               "DEBUG": c.muted, "INFO": c.accent}.get(level, c.text)
        timestamp = f'<span style="color:{c.muted}">{when}</span>&nbsp;&nbsp;' if when else ""
        prefix = f'<b style="color:{ink}">{level}</b>&nbsp;&nbsp;' if level else ""
        text = escape(body).replace("\n", "<br/>")
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        block = QTextBlockFormat()
        block.setLineHeight(145, QTextBlockFormat.ProportionalHeight)
        cursor.setBlockFormat(block)
        cursor.insertHtml(f'{timestamp}{prefix}<span style="color:{c.text}">{text}</span>')
        cursor.insertBlock()
        if not self.textCursor().hasSelection():
            self.setTextCursor(cursor)

    def toHtml(self):
        # 外部浏览器不会载入 Qt 主题。导出时保留与消息前景对应的底色。
        css = f"body {{background-color:{colors().base}; color:{colors().text}; line-height:1.45;}}"
        return super().toHtml().replace("</style>", css + "</style>", 1)

    def refresh_colors(self):
        self.clear()
        for item in self.records:
            self._append(*item)


class LogToggle(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(40)
        self.setText("运行日志")
        self.show_message("", "暂无记录")

    def show_message(self, level, message):
        self.message = message
        self.level = level
        self.setAccessibleDescription(message)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        w = self.width()
        rounded(p, self.rect().adjusted(1, 1, -1, -1),
                c.hover if self.underMouse() else c.panel, c.accent if self.hasFocus() else None)
        FIF.COMMAND_PROMPT.render(p, QRectF(12, 12, 16, 16), fill=c.secondary)
        draw_text(p, QRect(36, 0, 72, 40), self.text(), c.text, 13, True)
        if not self.isChecked():
            ink = {"WARNING": c.gold, "ERROR": c.error, "CRITICAL": c.error}.get(self.level, c.secondary)
            draw_text(p, QRect(120, 0, w - 200, 40), self.message, ink, 13)
        draw_text(p, QRect(w - 67, 0, 38, 40), "收起" if self.isChecked() else "展开", c.accent, 13)
        icon = FIF.UP if self.isChecked() else FIF.DOWN
        icon.render(p, QRectF(w - 30, 14, 12, 12), fill=c.accent)
