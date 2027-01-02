"""登录时覆盖大厅的活动日历。只读取本帧表头，日程区可能为空或还在加载。"""
import re

import cv2
import numpy as np

from app.common.confirmation import raw_ocr
from app.common.screen_labels import crop, screen_labels

HEADER = (314, 201, 1551, 395)
MONTH = r"(?:0?[1-9]|1[0-2])"
DAY = r"(?:0?[1-9]|[12][0-9]|3[01])"
TODAY = re.compile(rf"今日({MONTH})/{DAY}周[一二三四五六日天]")
WEEK = re.compile(rf"({DAY})日[-－—–]({DAY})日")


def calendar_panel(frame):
    """先查紫色月份栏和下面的浅色周栏，避免为普通登录画面额外跑 OCR。"""
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] != 3):
        return False
    h, w = frame.shape[:2]
    if h < 360 or abs(w / h - 16 / 9) > .02:
        return False

    def band(top, bottom, lower, upper):
        region = frame[round(top * h / 1080):round(bottom * h / 1080),
                       round(350 * w / 1920):round(1510 * w / 1920)]
        mask = cv2.inRange(region, lower, upper)
        return cv2.countNonZero(mask) > .60 * mask.size

    return (band(267, 319, (195, 115, 110), (255, 200, 195))
            and band(336, 384, (205, 205, 205), (255, 255, 255)))


def _signature(labels, size):
    """日期、对应月份及至少三列完整周区间须在同一帧各自的行内。"""
    today = None
    months, weeks = [], []
    for text, score, x, y in sorted(labels, key=lambda row: row[2]):
        if not .9 <= score <= 1:
            return None
        if abs(y - 240) <= 12 and today is None and (date := TODAY.fullmatch(text)):
            today = date
        elif abs(y - 292) <= 16 and re.fullmatch(rf"{MONTH}月", text):
            months.append(int(text[:-1]))
        elif abs(y - 362) <= 14 and (week := WEEK.fullmatch(text)):
            first, last = map(int, week.groups())
            # 七日区间可跨越 28 至 31 天的月份。相邻文字框须属于不同的列。
            if last - first != 6 and not 28 <= first + 6 - last <= 31:
                return None
            if weeks and x - weeks[-1][0] < 150:
                return None
            weeks.append((x, text))
        else:
            return None
    if not today or int(today[1]) not in months or len(months) > 2 or not 3 <= len(weeks) <= 5:
        return None
    return size, today[0], tuple(months), tuple(text for _, text in weeks)


@raw_ocr()
def read_calendar(auto):
    """返回是否可见日历，以及可供两帧互证的完整表头。残缺的日历只能等待。"""
    frame = getattr(auto, "first_screenshot", None)
    if not calendar_panel(frame):
        return False, None
    rows = auto.read_text_from_crop(crop=crop(HEADER), is_log=False)
    labels = screen_labels(auto, rows, HEADER)
    if not any((abs(y - 240) <= 12 and TODAY.fullmatch(text))
               or (abs(y - 362) <= 14 and WEEK.fullmatch(text)) for text, _, _, y in labels):
        return False, None
    return True, _signature(labels, frame.shape)
