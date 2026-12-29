"""个人故事的选择、筛选与刷取顺序。这里不启动任务，也不读取游戏窗口。"""

import re
from functools import partial

from PyQt5.QtCore import QRect, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractButton,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import ComboBox, SearchLineEdit
from qfluentwidgets import FluentIcon as FIF

from app.common.operative_release import LATEST_FIRST, RELEASE_DATES
from app.common.operatives import BY_CODE, OPERATIVES, SLOT_KEYS, canonical_code
from app.ui.daily_widgets import (
    action,
    colors,
    draw_text,
    font,
    label,
    make_scroll,
    rounded,
    rule,
    segmented,
)
from app.ui.operative_portraits import paint_portrait


def _code_size(painter, text, width, preferred):
    """兼容系统替代字体将半角括号按全角计宽，优先保留完整代号。"""
    for size in range(preferred, 11, -1):
        painter.setFont(font(size, True))
        # 和 draw_text 使用相同的判定，避免分数缩放时整数宽度刚好够却仍出现省略号。
        if painter.fontMetrics().elidedText(text, Qt.ElideRight, width) == text:
            return size
    return 11


class CharacterTile(QAbstractButton):
    """可勾选的整块按钮，序号与顶部队列对应。"""

    def __init__(self, item):
        super().__init__()
        self.item = item
        self.position = 0
        self.setText(f"{item.name} · {item.code}")
        self.setToolTip(f"{self.text()}  {item.rarity} 星\n国服首发 {RELEASE_DATES[item.code]}")
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setFixedHeight(62)

    def set_position(self, position):
        self.position = position
        self.setChecked(bool(position))
        status = f"第 {position} 位，按空格移除" if position else "按空格选择"
        self.setAccessibleDescription(f"{self.item.rarity} 星，{status}")
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        w, y = self.width(), self.height() // 2
        active = self.isChecked()
        hover = self.underMouse() and self.isEnabled()
        edge = c.accent if active or self.hasFocus() else c.muted if hover else c.line
        fill = c.active if active else c.hover if hover else c.field
        rounded(p, self.rect().adjusted(1, 1, -1, -1), fill, edge, 9, 2 if self.hasFocus() else 1)
        if not self.isEnabled():
            p.setOpacity(.66)
        ink = c.gold if self.item.rarity == 5 else c.purple
        # 头像仅辅助辨识，同一队员的各装甲一直显示完整代号和星级。
        # 左右间距、勾选框和最宽代号优先。列宽临近断点时平滑收窄头像。
        side = max(36, min(48, w - 15 - 32 - 72))
        paint_portrait(p, QRectF(7, y - side / 2, side, side), self.item)
        left = side + 15
        code_width = w - left - 32
        size = _code_size(p, self.item.code, code_width, 15)
        draw_text(p, QRect(left, y - 23, code_width, 24), self.item.code,
                  c.accent if active else c.text, size, True)
        draw_text(p, QRect(left, y + 1, w - left - 44, 20), self.item.name, c.secondary, 12)
        draw_text(p, QRect(w - 44, y + 1, 31, 20), f"{self.item.rarity}★", ink, 12, True, Qt.AlignRight)
        check = QRect(w - 30, y - 19, 17, 17)
        if active:
            rounded(p, check, c.accent, radius=5)
            draw_text(p, check, str(self.position), c.base, 12, True, Qt.AlignCenter)
        else:
            rounded(p, check, Qt.transparent, c.muted, 5)


class SlotButton(QAbstractButton):
    def __init__(self, icon, parent):
        super().__init__(parent)
        self.symbol = icon
        self.setFixedSize(25, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        highlighted = self.hasFocus() or self.underMouse()
        if highlighted:
            rounded(p, self.rect().adjusted(1, 3, -1, -3), c.hover, c.accent if self.hasFocus() else None, 5)
        self.symbol.render(p, QRectF(7, 9, 12, 12), fill=c.text if highlighted else c.secondary)


class PrioritySlot(QWidget):
    def __init__(self, index):
        super().__init__()
        self.index = index
        self.code = ""
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.earlier = SlotButton(FIF.LEFT_ARROW, self)
        self.remove = SlotButton(FIF.CLOSE, self)
        self.set_code("")

    def set_code(self, code):
        self.code = code
        item = BY_CODE.get(code)
        description = (f"{item.name} · {code}" if item else f"未收录，跳过 {code}") if code else "待选择"
        self.setToolTip(f"第 {self.index + 1} 位  {description}")
        self.setAccessibleName(self.toolTip())
        self.earlier.setVisible(bool(code and self.index))
        self.remove.setVisible(bool(code))
        for button, name in ((self.earlier, "提前一位"), (self.remove, "移除")):
            button.setToolTip(f"{name} · {code}")
            button.setAccessibleName(button.toolTip())
        self.update()

    def resizeEvent(self, event):
        y = (self.height() - 30) // 2
        self.earlier.move(self.width() - 54, y)
        self.remove.move(self.width() - 29, y)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = colors()
        rect = self.rect().adjusted(1, 1, -1, -1)
        if self.code:
            item = BY_CODE.get(self.code)
            rounded(p, rect, c.active if item else c.field, radius=8)
            ink = c.accent if item else c.gold
            draw_text(p, QRect(2, 0, 14, self.height()), str(self.index + 1), ink, 13, True, Qt.AlignCenter)
            leave = 54 if self.index else 29
            left = 22
            if item:
                # 序号与头像分开，四列时也为五字代号留 66 像素，后两颗按钮占 54 像素。
                side = min(30, self.height() - 10, max(20, self.width() - left - 66 - 54))
                paint_portrait(p, QRectF(17, (self.height() - side) / 2, side, side), item)
                left += side
            available = self.width() - left - leave
            size = _code_size(p, self.code, available, 14)
            draw_text(p, QRect(left, 0, available, self.height()), self.code, c.text, size, True)
        else:
            p.setPen(QPen(QColor(c.line), 1, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(rect, 8, 8)
            draw_text(p, rect, f"{self.index + 1}   待选择", c.muted, 13, False, Qt.AlignCenter)


class CharacterSearch(SearchLineEdit):
    """结果继续受搜索词筛选时，始终保留清除入口。"""

    scope = 0

    def show_scope(self, scope):
        self.scope = scope
        hints = ("搜索队员或代号", "搜索五星角色", "搜索四星角色", "仅搜索已选角色")
        compact = ("搜索", "搜五星", "搜四星", "搜已选")
        self.setPlaceholderText((compact if self.width() < 164 else hints)[scope])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_scope(self.scope)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.clearButton.setVisible(bool(self.text()))


class CharacterPicker(QWidget):
    selectionChanged = pyqtSignal(tuple)

    def __init__(self, codes, chip_box):
        super().__init__()
        self.codes = codes
        self.included = False
        self.tiles = {}
        self.slots = []
        self.columns = self.slot_columns = 0
        self._visible_codes = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        queue = QHBoxLayout()
        queue.setSpacing(12)
        self.counter = label("", "strong")
        self.hint = label("", "note")
        self.hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.clear_button = action("清空角色", compact=True)
        self.clear_button.clicked.connect(lambda: self._commit(()))
        queue.addWidget(self.counter)
        queue.addWidget(self.hint, 1)
        queue.addWidget(self.clear_button)
        layout.addLayout(queue)
        self.priority = QGridLayout()
        self.priority.setSpacing(7)
        for i in range(len(SLOT_KEYS)):
            slot = PrioritySlot(i)
            slot.earlier.clicked.connect(partial(self.move_up, i))
            slot.remove.clicked.connect(partial(self.remove, i))
            self.slots.append(slot)
        layout.addLayout(self.priority)

        filters = QHBoxLayout()
        self.group, segmented_row = segmented(("全部", "五星", "四星", "已选"))
        self.group.idClicked.connect(self._select_tab)
        filters.addLayout(segmented_row)
        filters.addStretch(1)
        self.order = ComboBox(self)
        self.order.addItems(("按队员", "最新上线"))
        self.order.setAccessibleName("角色列表排序")
        self.order.setToolTip("按队员归类，或按装甲在国服首次可获取的日期从新到旧排列。刷取顺序保持不变。")
        self.order.setFixedWidth(112)
        self.order.currentIndexChanged.connect(self.filter)
        filters.addWidget(self.order)
        self.search = CharacterSearch(self)
        self.search.clearButton.setToolTip("清除搜索")
        self.search.clearButton.setAccessibleName("清除搜索")
        self.search.setAccessibleName("搜索角色")
        self.search.setPlaceholderText("搜索角色")
        self.search.setToolTip("可按队员名或装甲代号搜索")
        self.search.setMinimumWidth(130)
        self.search.setMaximumWidth(240)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search.textChanged.connect(self.filter)
        filters.addWidget(self.search, 5)
        layout.addLayout(filters)

        self.scroll = make_scroll()
        self.scroll.setMinimumHeight(65)
        self.grid = QGridLayout(self.scroll.widget())
        self.grid.setContentsMargins(0, 0, 6, 1)
        self.grid.setSpacing(8)
        self.grid.setAlignment(Qt.AlignTop)
        for item in OPERATIVES:
            tile = CharacterTile(item)
            tile.setParent(self.scroll.widget())
            tile.clicked.connect(partial(self.toggle, item.code))
            self.tiles[item.code] = tile
        self.empty = label("", "note", wrap=True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMinimumHeight(36)
        self.empty.setParent(self.scroll.widget())
        self.empty_action = action("查看全部角色", compact=True)
        self.empty_action.setParent(self.scroll.widget())
        self.empty_action.clicked.connect(self._recover_filter)
        layout.addWidget(self.scroll, 1)
        layout.addWidget(rule())
        bottom = QHBoxLayout()
        bottom.addWidget(chip_box)
        bottom.addStretch(1)
        self.total = label("", "small")
        bottom.addWidget(self.total)
        layout.addLayout(bottom)
        self._update_selection()

    def resizeEvent(self, event):
        self._layout_slots()
        self._layout_tiles()

    def set_compact(self, compact):
        self.layout().setSpacing(5 if compact else 10)
        self.priority.setSpacing(5 if compact else 7)
        for slot in self.slots:
            slot.setFixedHeight(36 if compact else 42)

    def _layout_slots(self):
        columns = 4 if self.width() >= 670 else 2
        if columns == self.slot_columns:
            return
        self.slot_columns = columns
        for i, slot in enumerate(self.slots):
            slot.earlier.symbol = FIF.UP if i and i % columns == 0 else FIF.LEFT_ARROW
            slot.earlier.update()
            self.priority.addWidget(slot, *divmod(i, columns))

    def _layout_tiles(self):
        # 预留滚动条宽度，筛选结果多少不会让临界宽度上的列数来回跳动。
        columns = max(2, min(6, (self.width() - 8) // 172))
        checked = self.group.checkedId()
        term = canonical_code(self.search.text())
        term = re.sub(r"[\s·\-]+", "", term)
        self.order.setVisible(checked != 3)
        matches = []
        candidates = LATEST_FIRST if checked != 3 and self.order.currentIndex() == 1 else OPERATIVES
        for item in candidates:
            if checked == 1 and item.rarity != 5 or checked == 2 and item.rarity != 4:
                continue
            if checked == 3 and item.code not in self.codes:
                continue
            if term and term not in item.name + item.code:
                continue
            matches.append(item.code)
        if checked == 3:
            matches.sort(key=self.codes.index)
        total = sum(code in BY_CODE for code in self.codes) if checked == 3 else len(OPERATIVES)
        self.total.setText(f"{'匹配' if term else '显示'} {len(matches)} / {total}")
        if matches and columns == self.columns and tuple(matches) == self._visible_codes:
            return
        self.columns, self._visible_codes = columns, tuple(matches)
        while self.grid.count():
            self.grid.takeAt(0)
        for code, tile in self.tiles.items():
            tile.setVisible(code in matches)
        previous = self.search
        for i, code in enumerate(matches):
            tile = self.tiles[code]
            self.grid.addWidget(tile, *divmod(i, columns))
            self.setTabOrder(previous, tile)
            previous = tile
        self.empty.setVisible(not matches)
        self.empty_action.setVisible(not matches)
        if not matches:
            if checked and term:
                self.empty.setText("当前筛选中没有匹配的角色。")
                self.empty_action.setText("在全部角色中查找")
            elif term:
                self.empty.setText("没有匹配的角色，请检查队员名或代号。")
                self.empty_action.setText("清除搜索")
            else:
                self.empty.setText("还没有勾选名单中的角色。")
                self.empty_action.setText("查看全部角色")
            self.grid.addWidget(self.empty, 0, 0, 1, columns)
            self.grid.addWidget(self.empty_action, 1, 0, 1, columns, Qt.AlignHCenter)
        else:
            for col in range(columns):
                self.grid.setColumnStretch(col, 1)
            for col in range(columns, self.grid.columnCount()):
                self.grid.setColumnStretch(col, 0)

    def _recover_filter(self):
        if self.group.checkedId():
            self.group.button(0).click()
        else:
            self.search.clear()
            self.search.setFocus()

    def _select_tab(self, index):
        # “已选”用于复核顺序，进入时先看全队，之后仍可在已选范围中搜索。
        if index == 3 and self.search.text():
            self.search.clear()
        else:
            self.filter()

    def filter(self):
        self.search.clearButton.setVisible(bool(self.search.text()))
        self.search.show_scope(self.group.checkedId())
        self._layout_tiles()
        self.scroll.verticalScrollBar().setValue(0)

    def set_included(self, included):
        if self.included != included:
            self.included = included
            self._selection_hint()

    def _update_selection(self):
        self.counter.setText(f"刷取顺序   {len(self.codes)} / {len(self.slots)}")
        self.clear_button.setEnabled(bool(self.codes))
        self._selection_hint()
        for index, slot in enumerate(self.slots):
            slot.set_code(self.codes[index] if index < len(self.codes) else "")
        for code, tile in self.tiles.items():
            tile.set_position(self.codes.index(code) + 1 if code in self.codes else 0)
        self._layout_slots()
        self._layout_tiles()

    def _selection_hint(self):
        if any(code not in BY_CODE for code in self.codes):
            self._hint("旧代号未收录，将跳过，请移除后重选", warning=True)
        elif not self.codes and self.included:
            self._hint("未选择角色，本项将跳过", warning=True)
        elif len(self.codes) == len(self.slots):
            self._hint("已选满，移除后可更换")
        elif len(self.codes) > 1:
            self._hint("点箭头提前一位，点 × 移除")
        else:
            self._hint("按勾选顺序刷取，最多 4 位")

    def _hint(self, hint, warning=False):
        self.hint.setText(hint)
        self.hint.setToolTip(hint)
        self.hint.setProperty("tone", "warning" if warning else "note")
        self.hint.style().unpolish(self.hint)
        self.hint.style().polish(self.hint)

    def restore(self, codes):
        self.codes = codes
        self._update_selection()

    def _commit(self, codes):
        if codes == self.codes:
            return
        self.restore(codes)
        self.selectionChanged.emit(codes)

    def toggle(self, code):
        if code in self.codes:
            self.remove(self.codes.index(code))
        elif len(self.codes) == len(self.slots):
            self.tiles[code].set_position(0)
            self._hint("已选满 4 位，请先移除一位", warning=True)
        else:
            self._commit((*self.codes, code))

    def remove(self, index):
        self._commit(self.codes[:index] + self.codes[index + 1:])

    def move_up(self, index):
        if 0 < index < len(self.codes):
            codes = list(self.codes)
            codes[index - 1], codes[index] = codes[index], codes[index - 1]
            self._commit(tuple(codes))
