"""常规物资右栏的通用银币标。只读当前 BGR 帧，不代替订单文字、金额和数量核验。"""

from math import isfinite
from numbers import Real

import cv2
import numpy as np

# 1920 × 1080 基准。余额、商品图下方金额、总额三行内分别只允许一个币标。
# 图下方显示的金额也会随件数改变。总额行整体居中，数字变宽时币标会左移。
_ROWS = (
    # 行顶、行底、中心横坐标范围、中心纵坐标、币面宽高（不含黑边）
    (24, 70, 1695, 1705, 47, 41, 33),
    (364, 406, 1577, 1586, 381, 27, 22),
    (909, 964, 1602, 1633, 937, 34, 28),
)


def _silver_face(patch, mask):
    """核对斜六边形、暗边和币面四个象限的明暗、色差及纹理。"""
    h, w = mask.shape
    if not .68 <= mask.mean() <= .79:
        return False
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    hull = cv2.convexHull(max(contours, key=cv2.contourArea))
    # 降采样后圆角有时会多出一个短边。六个角仍须全部存在。
    vertices = cv2.approxPolyDP(hull, .072 * w, True).reshape(-1, 2)
    corners = ((.22, .05), (.71, .01), (.99, .47), (.76, .97), (.29, .99), (.01, .53))
    points = (vertices + .5) / (w, h)
    if len(points) not in (6, 7) or any(
            np.abs(points - corner).max(axis=1).min() > .13 for corner in corners):
        return False

    blue, green, red = cv2.split(patch.astype(np.int16))
    # 外圈暗描边必须包住币面。避免把同色背景、亮色描边或纯色图案识别成币标。
    padded = np.pad(mask, 1)
    rim = cv2.dilate(padded, cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))) > padded
    if (green[rim] < 135).mean() < .70:
        return False
    blue, green, red = (channel[1:-1, 1:-1] for channel in (blue, green, red))
    yy, xx = np.ogrid[:h, :w]
    core = ((xx + .5) / w - .5) ** 2 + ((yy + .5) / h - .5) ** 2 < .35 ** 2
    tint = (green - red)[core]
    if (green[core].min() < 135 or green[core].max() > 246
            or tint.min() < 6 or tint.max() > 34 or not 2 <= tint.std() <= 4
            or not 1.8 <= (green - blue)[core].std() <= 3.3):
        return False
    inside = cv2.erode(mask, np.ones((3, 3), np.uint8), borderValue=0).astype(bool)
    # 左上较暗且偏绿，右下较亮，另外两侧有更明显的明暗变化。
    left, upper = xx < w // 2, yy < h // 2
    quadrants = (left & upper, ~left & upper, left & ~upper, ~left & ~upper)
    for region, light, contrast, gr, gb in zip(
            quadrants, (166, 198, 199, 221), (10, 15, 17, 12), (24, 22, 23, 20), (6.5, 4.2, 6.5, 4.6)):
        selected = inside & region
        if not selected.any():
            return False
        levels = green[selected]
        if (abs(levels.mean() - light) > 7 or abs(levels.std() - contrast) > 5
                or abs((levels - red[selected]).mean() - gr) > 1.6
                or abs((levels - blue[selected]).mean() - gb) > 1.1):
            return False
    return True


def _row_right(frame, scale, row):
    top, bottom, min_x, max_x, center_y, width, height = row
    x0, y0 = round(1320 * scale), round(top * scale)
    stripe = frame[y0:round(bottom * scale), x0:round(1915 * scale)]
    # 先查整行有色区域，其他颜色的第二个图标也必须拒绝。
    b, g, r = cv2.split(stripe)
    spread = cv2.max(cv2.max(b, g), r) - cv2.min(cv2.min(b, g), r)
    color = (spread >= 13).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(color)
    candidates = [i for i, (_, _, w, h, area) in enumerate(stats[1:], 1)
                  if w >= 6 * scale and h >= 7 * scale and area >= 35 * scale ** 2]
    if len(candidates) != 1:
        return None
    index = candidates[0]
    x, y, w, h, _ = stats[index]
    if (not min_x <= (x0 + x + w / 2) / scale <= max_x
            or abs((y0 + y + h / 2) / scale - center_y) > 3
            or abs(w / scale - width) > 2 or abs(h / scale - height) > 2
            or x < 1 or y < 1 or x + w >= stripe.shape[1] or y + h >= stripe.shape[0]):
        return None
    mask = (labels[y:y + h, x:x + w] == index).astype(np.uint8)
    if not _silver_face(stripe[y - 1:y + h + 1, x - 1:x + w + 1], mask):
        return None
    return (x0 + x + w) / scale


def _right_edges(frame):
    if (not isinstance(frame, np.ndarray) or frame.dtype != np.uint8
            or frame.ndim != 3 or frame.shape[2] != 3):
        return None
    height, width = frame.shape[:2]
    if height < 1080 or 9 * width != 16 * height:
        return None
    edges = []
    for row in _ROWS:
        edge = _row_right(frame, width / 1920, row)
        if edge is None:
            return None
        edges.append(edge)
    return edges


def silver_icons(frame) -> bool:
    """同帧三处均为独立、唯一且符合对应尺寸的通用银币标。"""
    return _right_edges(frame) is not None


def silver_prices_adjacent(frame, unit_left, total_left) -> bool:
    """同时核对三处币标及两处金额框的左边缘，传入全图 1920 基准横坐标。"""
    starts = (unit_left, total_left)
    if not all(isinstance(x, Real) and 0 < x < 1920 and isfinite(x) for x in starts):
        return False
    edges = _right_edges(frame)
    return edges is not None and all(1 <= x - edge <= 13 for x, edge in zip(starts, edges[1:]))
