"""任务标题判定。多留一圈上下文以免截断文字，仍只承认标题位置的完整名称。"""

from enum import Enum
from itertools import pairwise
from math import isfinite


class TaskPage(Enum):
    DAILY = "日常"
    PERIODIC = "定期"
    OTHER = "主线或目标"
    UNKNOWN = "未识别"
    CONFLICT = "标题冲突"
    BLOCKED = "活动或凭证"


DAILY_NAMES = ("日常", "每日", "日常任务", "每日任务")
PERIODIC_NAMES = ("定期", "周常", "每周", "定期任务", "周常任务", "每周任务")
BLOCKED_NAMES = ("活动", "凭证")
# 坐标按 1920 × 1080。旧标题框只有 95 × 50，常将四字标题切成三字。
TITLE_RECT = (855, 198, 1215, 328)
TITLE_CROP = tuple(value / size for value, size in zip(TITLE_RECT, (1920, 1080, 1920, 1080), strict=True))
HEADER_CROP = (0, 0, TITLE_CROP[2], TITLE_CROP[3])


def _clean(text):
    return "".join(text.split()).replace("每曰", "每日")


def _page(text):
    if text in DAILY_NAMES:
        return TaskPage.DAILY
    if text in PERIODIC_NAMES:
        return TaskPage.PERIODIC
    return TaskPage.UNKNOWN


def read_heading(rows, scale_x, scale_y):
    """OCR 框相对标题裁剪区域。拒绝低置信度、切边、跨行和相互矛盾的标题。"""
    if not isinstance(rows, (tuple, list)) or not rows:
        return TaskPage.UNKNOWN
    words = []
    try:
        for text, score, ((left, top), (right, bottom)) in rows:
            if not isinstance(text, str) or isinstance(score, bool):
                return TaskPage.UNKNOWN
            text = _clean(text)
            if any(name in text for name in BLOCKED_NAMES):
                return TaskPage.BLOCKED
            x0 = TITLE_RECT[0] + left * scale_x
            x1 = TITLE_RECT[0] + right * scale_x
            y0 = TITLE_RECT[1] + top * scale_y
            y1 = TITLE_RECT[1] + bottom * scale_y
            if not all(isfinite(v) for v in (x0, x1, y0, y1, score)) or x1 <= x0 or y1 <= y0:
                return TaskPage.UNKNOWN
            # 同一张图上相邻行的任务说明不属于标题。
            if 226 <= (y0 + y1) / 2 <= 300:
                words.append((x0, x1, y0, y1, text, score))
    except (AttributeError, TypeError, ValueError, OverflowError):
        return TaskPage.UNKNOWN
    if not words:
        return TaskPage.UNKNOWN
    words.sort()
    title = "".join(word[4] for word in words)
    if any(name in title for name in BLOCKED_NAMES):
        return TaskPage.BLOCKED
    kinds = {_page(word[4]) for word in words}
    if TaskPage.DAILY in kinds and TaskPage.PERIODIC in kinds:
        return TaskPage.CONFLICT
    if not 955 <= (words[0][0] + words[-1][1]) / 2 <= 1115:
        return TaskPage.UNKNOWN
    if words[0][0] <= TITLE_RECT[0] + 2 or words[-1][1] >= TITLE_RECT[2] - 2:
        return TaskPage.UNKNOWN
    if any(not .8 <= score <= 1 or top <= TITLE_RECT[1] + 2 or bottom >= TITLE_RECT[3] - 2
           for _, _, top, bottom, _, score in words):
        return TaskPage.UNKNOWN
    for a, b in pairwise(words):
        height = min(a[3] - a[2], b[3] - b[2])
        if min(a[3], b[3]) - max(a[2], b[2]) < height * .6 or not -height * .2 <= b[0] - a[1] <= height:
            return TaskPage.UNKNOWN
    return _page(title)
