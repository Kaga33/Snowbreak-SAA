"""把原始 OCR 框还原到 1920 × 1080 客户区坐标。"""
from math import isfinite


def crop(rect):
    x0, y0, x1, y1 = rect
    return x0 / 1920, y0 / 1080, x1 / 1920, y1 / 1080


def positioned_labels(rows, rect, width, height):
    # 与原始帧的取整方式保持一致，把文字框中心还原到基准尺寸。
    left, top, right, bottom = rect
    ox, oy = int(left * width / 1920), int(top * height / 1080)
    for name, confidence, ((x0, y0), (x1, y1)) in rows:
        if not isinstance(name, str) or isinstance(confidence, bool):
            raise TypeError
        if not all(isfinite(v) for v in (confidence, x0, y0, x1, y1)):
            raise ValueError
        if not 0 <= x0 < x1 <= int(right * width / 1920) - ox + 1:
            raise ValueError
        if not 0 <= y0 < y1 <= int(bottom * height / 1080) - oy + 1:
            raise ValueError
        x = (ox + (x0 + x1) / 2) * 1920 / width
        y = (oy + (y0 + y1) / 2) * 1080 / height
        yield "".join(name.split()), confidence, x, y
