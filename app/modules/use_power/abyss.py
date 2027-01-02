"""常规行动的两张后勤卡及难度地图。所有位置均为当前帧的 1080p 等效坐标。"""
from dataclasses import dataclass

from app.common.screen_labels import crop, positioned_labels

ROUTINE_TAB = (295, 947, 548, 1078)
BATTLE_ENTRY = (1510, 450, 1650, 530)
ROUTINE_ENTRY = (1510, 475, 1920, 695)
CARDS = (10, 715, 1910, 940)
HEADING = (0, 145, 335, 270)
BOARD = (0, 373, 1920, 735)
LOWER = (0, 556, 1920, 669)
LEVELS = ("简单", "普通", "困难", "恐惧", "噩梦", "深渊")
BLOCKED = ("活动", "凭证", "限时", "购买", "兑换", "付费", "充值", "支付", "恢复感知", "快速作战")
REGULAR = "浴火之战"
EVENT = "炼心之战"
CATEGORIES = {REGULAR: "后勤获取", EVENT: "活动后勤获取"}


@dataclass(frozen=True)
class Position:
    # 没有目标时只允许滚动已经确认的列表，坐标用于核对动画是否停稳。
    target: str
    x: float
    y: float

    def stable(self, previous):
        return (previous is not None and self.target == previous.target
                and abs(self.x - previous.x) <= 12 and abs(self.y - previous.y) <= 12)


def _labels(auto, rect):
    rows = auto.read_text_from_crop(crop=crop(rect), is_log=False)
    try:
        width, height = round(1920 / auto.scale_x), round(1080 / auto.scale_y)
        if height < 360 or abs(width / height - 16 / 9) > .02:
            return None
        return list(positioned_labels(rows, rect, width, height))
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None


def _blocked(rows):
    return any(word in text for text, *_ in rows for word in BLOCKED)


def _one(rows, target):
    matches = [row for row in rows if target in row[0]]
    if len(matches) != 1:
        return None
    text, score, x, y = matches[0]
    if text == target and .9 <= score <= 1:
        return Position(target, x, y)
    return None


def read_entry(auto, rect, name, *, padding=(20, 12)):
    """大厅「战斗」会随背景变色。直接在原图读字，留边时仍要求文字中心位于入口内。"""
    left, top, right, bottom = rect
    dx, dy = padding
    for area in (rect, (left - dx, top - dy, min(1920, right + dx), min(1080, bottom + dy))):
        rows = _labels(auto, area)
        if rows is None or _blocked(rows):
            return None
        if any(name in row[0] for row in rows):
            match = _one(rows, name)
            if match and left < match.x < right and top < match.y < bottom:
                return match
            return None
    return None


def read_card(auto, stage=REGULAR):
    """每帧复核底部页签。关卡名、类别必须在同一列，不点击邻近关卡。"""
    tab = _labels(auto, ROUTINE_TAB)
    if not tab or _blocked(tab) or not _one(tab, "常规行动"):
        return None
    cards = _labels(auto, CARDS)
    if cards is None or stage not in CATEGORIES:
        return None
    if not any(stage in name or CATEGORIES[stage] in name for name, *_ in cards):
        return None if _blocked(cards) else Position("", 0, 0)
    card = _one(cards, stage)
    if not card:
        return None
    # 相邻卡片也会包含“后勤获取”字样。先按唯一的关卡名确定列，再核对该列的完整类别。
    column = [row for row in cards if abs(row[2] - card.x) <= 40]
    category = _one(column, CATEGORIES[stage])
    if (not category or not 48 <= card.y - category.y <= 112 or not 770 <= card.y <= 865
            or any(name in text and name != stage for name in CATEGORIES for text, *_ in column)
            or sum("后勤获取" in text for text, *_ in column) != 1):
        return None
    # 仅在同列已匹配的活动类别，或明确相隔一列的活动类别中允许“活动”。
    remaining = [row for row in cards if not (
        row[0] == CATEGORIES[EVENT] and .9 <= row[1] <= 1
        and (abs(row[2] - card.x) <= 40 if stage == EVENT else abs(row[2] - card.x) >= 300)
        and abs(row[3] - category.y) <= 20
    )]
    return None if _blocked(remaining) else card


def read_map(auto, stage=REGULAR):
    """验证本帧的标题、交错排列的难度以及下排文字，最后保留下排的原始识别框。"""
    heading = _labels(auto, HEADING)
    title = _one(heading, stage) if heading and stage in CATEGORIES else None
    if (not title or abs(title.x - 132) > 50 or abs(title.y - 209) > 32 or _blocked(heading)
            or any(text in CATEGORIES and text != stage for text, *_ in heading)):
        return None
    board = _labels(auto, BOARD)
    lower = _labels(auto, LOWER)
    if not board or lower is None or _blocked(board) or _blocked(lower):
        return None

    # 相邻的难度在上下两行交错排列，相距约 416。两个裁剪范围内都要有唯一的「深渊」。
    if any("深渊" in text for text, *_ in board + lower):
        target = _one(lower, "深渊")
        previous = _one(board, "噩梦")
        if (target and target.stable(_one(board, "深渊")) and abs(target.y - 607) <= 24
                and previous and abs(previous.y - 495) <= 24 and 370 <= target.x - previous.x <= 462):
            return target
        return None

    # 进入关卡时会先出现空白帧。只有右边仍有相邻难度，才向后滚动。
    for index in range(4, 0, -1):
        current, previous = _one(board, LEVELS[index]), _one(board, LEVELS[index - 1])
        y0, y1 = (495, 607) if index % 2 == 0 else (607, 495)
        if (current and previous and current.x > 1400 and 370 <= current.x - previous.x <= 462
                and abs(current.y - y0) <= 24 and abs(previous.y - y1) <= 24):
            return Position("", current.x, current.y)
    return None
