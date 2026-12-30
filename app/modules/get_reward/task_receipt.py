"""当前 PC 任务奖励回执。只核对提示并关闭，绝不调用领取、导航或回退。"""
import time
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from app.common.confirmation import (
    ConfirmationInterrupted,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    unique_button,
)
from app.common.screen_labels import crop, positioned_labels

TITLE_AREA = (786, 16, 1134, 154)
CLOSE_AREA = (808, 912, 1112, 993)
CLOSE_TEXT = "点击空白区域关闭"
# 当前 PC 客户端在道具动画尚未结束时就会显示关闭提示。延时后还须验证连续两帧。
DISMISS_DELAY = 2.0


class ReceiptView(Enum):
    ABSENT = 0
    PARTIAL = 1
    READY = 2


def _centered(rows, name, rect, size, center, tolerance):
    if not unique_button(rows, name):
        return False
    try:
        [(_, _, x, y)] = positioned_labels(rows, rect, *size)
    except (TypeError, ValueError, OverflowError):
        return False
    return abs(x - center[0]) <= tolerance[0] and abs(y - center[1]) <= tolerance[1]


def read_receipt(auto):
    """在同一张未经替换的画面中核对两个位置。最后一次识别保留关闭文字框。"""
    frame = auto.first_screenshot
    if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] < 3:
        return ReceiptView.ABSENT
    height, width = frame.shape[:2]
    if height < 360 or abs(width / height - 16 / 9) > .02:
        return ReceiptView.ABSENT
    with raw_ocr():
        title = auto.read_text_from_crop(crop=crop(TITLE_AREA), is_log=False)
        if not any(isinstance(row, (tuple, list)) and row and isinstance(row[0], str)
                   and "获得道具" in "".join(row[0].split()) for row in title or ()):
            return ReceiptView.ABSENT
        if not _centered(title, "获得道具", TITLE_AREA, (width, height), (958, 85), (36, 31)):
            return ReceiptView.PARTIAL
        prompt = auto.read_text_from_crop(crop=crop(CLOSE_AREA), is_log=False)
        if not _centered(prompt, CLOSE_TEXT, CLOSE_AREA, (width, height), (960, 950), (32, 19)):
            return ReceiptView.PARTIAL
        return ReceiptView.READY


@dataclass
class TaskReceipt:
    """一笔已提交的任务奖励至多关闭一次。调用方须另外核对回到了哪一页。"""
    seen: bool = False
    confirmed: bool = False
    sent: bool = False
    first_complete: float | None = None
    first_ready: float | None = None
    _navigation: NavigationCheck | None = field(default=None, init=False, repr=False)

    def reset_pair(self):
        # 过渡空帧打断画面连续性，但不能解除已经建立的输入保护。
        self.first_ready = None

    def update(self, auto, deadline):
        """只在未发现任务菜单时调用。返回 True 表示等待回执消失，不能进行其他操作。"""
        if self.sent or time.monotonic() >= deadline:
            return True
        view = read_receipt(auto)
        if view is ReceiptView.ABSENT and not self.seen:
            return False
        self.seen = True
        if self._navigation is None:
            self._navigation = NavigationCheck(auto)
        try:
            self._navigation.check_frame()
            return self._dismiss(auto, view, deadline)
        except StaleInput:
            # 只允许关闭前、同一前台发生鼠标位移时弃帧。保留动画等待起点，
            # 但静置后必须重新取得两张完整画面，不复用先前的关闭文字框。
            self.reset_pair()
            if time.monotonic() >= deadline or not self._navigation.discard_stale(motion_only=True):
                raise
            return True

    def _dismiss(self, auto, view, deadline):
        if view is not ReceiptView.READY:
            self.reset_pair()
            return True
        self.confirmed = True
        now = time.monotonic()
        if self.first_complete is None:
            self.first_complete = now
        if self.first_ready is None:
            self.first_ready = now
            return True
        # 标题往往比关闭区域先出现。等完整提示稳定，不能点击动画中的标题。
        if now - self.first_complete < DISMISS_DELAY or now - self.first_ready < .25 or now >= deadline:
            return True
        with raw_ocr():
            if not auto.click_element(CLOSE_TEXT, "text", crop=crop(CLOSE_AREA), include=False,
                                      need_ocr=False, action="verified_click", deadline=deadline):
                raise ConfirmationInterrupted("未能确认道具提示的关闭位置")
        self.sent = True
        return True
