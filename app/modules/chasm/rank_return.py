"""拟境排行与作战页分层返回。这里只消费当前帧，不负责领取或判定已到大厅。"""
import time

import cv2
import numpy as np

from app.common.confirmation import NavigationCheck, StaleInput, unique_button
from app.common.screen_labels import crop, screen_labels
from app.modules.get_reward.task_receipt import (
    CLOSE_AREA,
    CLOSE_TEXT,
    ReceiptView,
    TaskReceipt,
    read_receipt,
)

HEADER = (0, 0, 233, 118)
STAGE = (73, 56, 218, 112)
READY = (1675, 988, 1833, 1051)
HOME_ICON = "app/resource/images/reward/home.png"
HOME_AREAS = (
    # 透视排版的拟境作战页和常规排版分别核对，不能把两处的整个外接框都视为主页键。
    ((1575, 10, 1654, 98), (1613, 58), (12, 10)),
    ((1634, 10, 1710, 85), (1672, 46), (15, 15)),
)


def _labels(auto, area):
    return screen_labels(auto, auto.read_text_from_crop(crop=crop(area), is_log=False), area)


def _battle_title(auto, header):
    titles = [name for name, score, x, y in header if .9 <= score <= 1 and 73 <= x <= 218 and 56 <= y <= 112]
    if not titles:
        titles = [name for name, score, *_ in _labels(auto, STAGE) if .9 <= score <= 1]
    title = "".join(titles)
    if title in ("精神拟境", "拟境"):
        return True
    if title and (not title.startswith("精神") or len(title) > 5):
        return False
    # 实机标题横向拉长，OCR 会把“拟”拆成两个字。只对同一帧标题区恢复接近方形的字形，
    # 仍须读出唯一的完整原文，不能把误读词或“精神”两个字当作作战页。
    frame = auto.first_screenshot
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.dtype != np.uint8:
        return False
    h, w = frame.shape[:2]
    if h < 360 or abs(w / h - 16 / 9) > .02:
        return False
    x0, y0, x1, y1 = (int(p * size) for p, size in zip(crop(STAGE), (w, h, w, h)))
    title_image = cv2.resize(frame[y0:y1, x0:x1], (100, 56), interpolation=cv2.INTER_AREA)
    auto.perform_ocr(image=title_image)
    return unique_button(auto.ocr_result, "精神拟境")


def _battle_page(auto, header):
    # 复用进入排行时的标题和右下角作战按钮范围，不能只凭右上角图案判定已退回作战页。
    if not _battle_title(auto, header):
        return False
    buttons = _labels(auto, READY)
    return len(buttons) == 1 and buttons[0][0] == "准备作战" and .9 <= buttons[0][1] <= 1


def _battle_home(auto):
    candidates = []
    for area, (cx, cy), (dx, dy) in HOME_AREAS:
        box = auto.find_element(HOME_ICON, "image", threshold=.7, crop=crop(area))
        if not box:
            continue
        (left, top), (right, bottom) = box
        x, y = (left + right) // 2, (top + bottom) // 2
        if abs(x * auto.scale_x - cx) <= dx and abs(y * auto.scale_y - cy) <= dy:
            candidates.append((int(x), int(y)))
    return candidates[0] if len(candidates) == 1 else None


class RankReturn:
    def __init__(self, *, claimed):
        self.receipt = TaskReceipt() if claimed else None
        self.escaped = self.sent = False
        self.previous = self.navigation = None
        self.status = "等待排行奖励页恢复" if claimed else "等待确认排行奖励页"

    def update(self, auto, deadline):
        if self.sent or time.monotonic() >= deadline:
            return
        previous, self.previous = self.previous, None
        if self.receipt and not self.receipt.sent:
            if self.receipt.update(auto, deadline):
                if self.receipt.sent and self.navigation:
                    self.navigation.sent()
                return
        elif read_receipt(auto) is not ReceiptView.ABSENT:
            return
        if auto.find_element(CLOSE_TEXT, "text", crop=crop(CLOSE_AREA)):
            return
        header = _labels(auto, HEADER)
        scale = auto.scale_x, auto.scale_y
        ranks = [row for row in header if "排行" in row[0]]
        if ranks:
            if self.escaped or len(ranks) != 1:
                return
            name, score, *_ = ranks[0]
            if name != "排行奖励" or not .9 <= score <= 1:
                return
            point = None
        elif _battle_page(auto, header):
            self.status = "已识别拟境作战页，等待确认主页图标"
            point = _battle_home(auto)
            if not point:
                return
        else:
            return

        if self.navigation is None:
            self.navigation = NavigationCheck(auto)
        try:
            self._navigate(auto, deadline, previous, scale, point)
        except StaleInput:
            # 仅覆盖尚未按下的返回键和主页按钮。随后必须以两张新画面重新确认。
            self.previous = None
            if not self.navigation.discard_stale(motion_only=point is None):
                raise

    def _navigate(self, auto, deadline, previous, scale, point):
        self.navigation.check_frame()
        self.previous = scale, point
        if not previous or previous[0] != scale or (previous[1] is None) != (point is None):
            return
        if point is None:
            if auto.verified_escape(deadline):
                self.escaped = True
                self.navigation.sent()
                self.status = "已按返回，未确认拟境作战页和主页图标"
                auto.logger.info("已在排行奖励页按一次返回，等待拟境作战页或大厅")
            return
        if any(abs(a - b) * s > 2 for a, b, s in zip(previous[1], point, scale)):
            return
        self.sent = auto.click_element_with_pos(point, action="verified_click", deadline=deadline)
        if self.sent:
            self.status = "已在拟境作战页点击主页图标"
            auto.logger.info("已确认拟境作战页并点击主页图标，等待大厅")
