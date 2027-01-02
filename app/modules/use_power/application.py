"""后勤申请栏。用「选择小队」定位同一行的进度和操作，不点击小队或头像。"""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from app.common.confirmation import unique_button
from app.common.screen_labels import crop
from app.modules.use_power.abyss import (
    CATEGORIES,
    EVENT,
    HEADING,
    LEVELS,
    Position,
    _blocked,
    _labels,
    _one,
)

PANEL = (0, 460, 1536, 1080)
DETAIL = (1330, 58, 1910, 186)
QUICK = (1368, 963, 1592, 1080)
CLAIM = ("领取", "可领取", "领取奖励", "领取后勤", "接收", "可接收")
INACTIVE = ("未完成", "已领取", "已接收")


@dataclass(frozen=True)
class Application:
    progress: int
    button: Position

    def stable(self, previous):
        return (previous is not None and self.progress == previous.progress
                and self.button.stable(previous.button))

    @property
    def ready(self):
        return self.progress >= 100 and self.button.target in CLAIM

    @property
    def inactive(self):
        return self.progress < 100 and self.button.target in INACTIVE


@dataclass(frozen=True)
class StageView:
    application: Application | None
    has_panel: bool
    has_detail: bool

    @property
    def pending(self):
        return self.has_panel and not (self.application and (self.application.ready or self.application.inactive))


def read_titles(auto, stage):
    """弹窗可能遮住关卡，允许不可见。明确显示了别的关卡或难度时不能继续。"""
    heading = _labels(auto, HEADING)
    detail = _labels(auto, DETAIL)
    if stage not in CATEGORIES or heading is None or detail is None or _blocked(heading + detail):
        return None
    if any("之战" in text and text != stage for text, *_ in heading):
        return None
    if any(level in text for text, *_ in detail for level in LEVELS[:-1]):
        return None
    title = _one(heading, stage)
    on_map = bool(title and abs(title.x - 132) <= 50 and abs(title.y - 209) <= 32)
    titles = [row for row in detail if "之战" in row[0]]
    if not titles:
        return on_map, False
    allowed = (EVENT, "深渊" + EVENT) if stage == EVENT else ("深渊" + stage,)
    separate = titles[0][0] == stage and _one(detail, "深渊")
    if len(titles) != 1 or not .9 <= titles[0][1] <= 1 or not (titles[0][0] in allowed or separate):
        return None
    return on_map, True


def _panel_title(auto, anchor, stage):
    # 关卡说明的细体标题会被 OCR 拆成多个字。仅改变同帧字形宽度再读，不能替换文字。
    x, y = round(anchor.x + 39), round(anchor.y - 300)
    rect = max(0, x - 126), y - 37, x + 127, y + 36
    rows = _labels(auto, rect)
    if rows is None or _blocked(rows) or any(
            other in text for text, *_ in rows for other in CATEGORIES if other != stage):
        return False
    if _one(rows, stage):
        return True
    image = getattr(auto, "first_screenshot", None)
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.dtype != np.uint8:
        return False
    h, w = image.shape[:2]
    if (w, h) != (round(1920 / auto.scale_x), round(1080 / auto.scale_y)):
        return False
    left, top, right, bottom = rect
    part = image[int(top*h/1080):int(bottom*h/1080), int(left*w/1920):int(right*w/1920)]
    auto.perform_ocr(image=cv2.resize(part, (166, 88), interpolation=cv2.INTER_CUBIC), is_log=False)
    return unique_button(auto.ocr_result, stage)


def _progress(rows):
    # 同一行有时分成「申请进度」「100/100」两框，说明文字中的「推进申请进度」不能参与。
    if not 1 <= len(rows) <= 2 or any(not .9 <= score <= 1 for _, score, *_ in rows):
        return None
    parts = [row[0] for row in sorted(rows, key=lambda row: row[2])]
    if len(parts) == 2 and parts[0] not in ("申请进度", "申请进度：", "申请进度:"):
        return None
    match = re.fullmatch(r"申请进度[：:]?(0|[1-9][0-9]{0,3})/100", "".join(parts))
    return int(match[1]) if match else None


def read_stage(auto, stage):
    """申请栏可见但不完整时保留这一信息，禁止将其按钮误作速战结算的接收。"""
    titles = read_titles(auto, stage)
    if titles is None:
        return None
    rows = _labels(auto, PANEL)
    if rows is None or _blocked(rows) or any(
            other in text for text, *_ in rows for other in CATEGORIES if other != stage):
        return None
    visible = any("选择小队" in text or "申请进度" in text for text, *_ in rows)
    # 详情页的右上标题与左下申请栏同屏。已核实关卡时，无需再从细体说明中辨认一次。
    application = _application(auto, stage, rows, title_verified=any(titles)) if visible else None
    return StageView(application, visible, titles[1])


def read_application(auto, stage):
    view = read_stage(auto, stage)
    return view.application if view else None


def _application(auto, stage, rows, *, title_verified):
    """申请、已满的数值和右端领取文字缺一不可。无法读清时绝不按进度猜测按钮。"""
    select = _one(rows, "选择小队")
    if not select or not 45 <= select.x <= 620 or not 540 <= select.y <= 1040:
        return None
    line = [row for row in rows if abs(row[3] - select.y) <= 27]
    candidates = [row for row in line if 215 <= row[2] - select.x <= 444]
    progress = _progress(candidates)
    if progress is None and len(candidates) <= 1:
        # 小窗口中放大镜可能粘连到「申」。避开图标再读完整字段，两次看到的数值必须一致。
        x, y = round(select.x), round(select.y)
        progress = _progress(_labels(auto, (x + 273, y - 37, x + 435, y + 25)) or [])
        if candidates:
            field = re.fullmatch(r"(?:[^0-9/]?申请|[\u4e00-\u9fff]请)进度[：:]?([0-9]+)/100", candidates[0][0])
            if not field or field[1] != str(progress):
                return None
    if progress is None:
        return None
    # 两侧按钮中心相隔约 828，另取右端小框，避免把同屏的任务、速战结算或头像当作领取。
    x, y = round(select.x + 828), round(select.y - 3)
    area = (x - 64, y - 31, x + 64, y + 31)
    buttons = _labels(auto, area)
    if not buttons or len(buttons) != 1:
        return None
    name, score, bx, by = buttons[0]
    if (name not in CLAIM + INACTIVE or not .9 <= score <= 1 or abs(bx - x) > 25 or abs(by - y) > 20
            or any((("领取" in text or "接收" in text) and abs(tx - bx) > 25)
                   or (abs(tx - bx) <= 55 and text != name) for text, _, tx, _ in line)):
        return None
    if not title_verified and not _panel_title(auto, select, stage):
        return None
    return Application(progress, Position(name, bx, by))


def quick_entry(auto, view):
    """必须有对应的申请栏或右侧关卡标题。最后读取速战框，供当帧原样点击。"""
    if not view or view.pending or not (view.has_detail or view.application):
        return None
    entries = _labels(auto, QUICK)
    return _one(entries, "速战") if entries and len(entries) == 1 else None


def battle_count(auto):
    """小窗口常漏读孤立的 1。只在缺字或单个数字置信度不足时放大同一帧复读。"""
    rect = (838, 665, 974, 769)
    rows = auto.read_text_from_crop(crop=crop(rect), is_log=False)
    original = None
    if rows != []:
        if not (isinstance(rows, (tuple, list)) and len(rows) == 1
                and isinstance(rows[0], (tuple, list)) and len(rows[0]) == 3
                and isinstance(rows[0][0], str) and re.fullmatch(r"[1-9][0-9]?", rows[0][0])):
            return None
        original = rows[0][0]
        if unique_button(rows, original):
            return int(original)
    image = getattr(auto, "first_screenshot", None)
    if not isinstance(image, np.ndarray) or image.ndim != 3:
        return None
    h, w = image.shape[:2]
    if h < 720 or h >= 1080 or abs(w/h - 16/9) > .02:
        return None
    left, top, right, bottom = rect
    part = image[int(top*h/1080):int(bottom*h/1080), int(left*w/1920):int(right*w/1920)]
    auto.perform_ocr(image=cv2.resize(part, (272, 208), interpolation=cv2.INTER_CUBIC), is_log=False)
    if original in (None, "1") and unique_button(auto.ocr_result, "1"):
        return 1
    return None
