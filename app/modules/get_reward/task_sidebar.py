"""任务列表的左侧导航。四行同时出现，只有选中的一行是浅底深字。"""

import numpy as np

from app.common.screen_labels import crop, positioned_labels
from app.modules.get_reward.task_page import BLOCKED_NAMES, TaskPage

__all__ = ["CENTERS", "HEAD", "LABELS", "TABS", "crop", "read_sidebar"]

# 相对于 1920 × 1080 客户区。只取汉字，避开图标、黄点和任务进度。
HEAD = (6, 3, 160, 82)
TABS = (42, 97, 152, 522)
CENTERS = (140, 252, 364, 476)
LABELS = ("日常", "定期", "主线", "目标")


def _selected_row(image):
    h, w = image.shape[:2]

    def patch(left, right, center):
        area = image[round((center - 20) * h / 1080):round((center + 20) * h / 1080),
                     round(left * w / 1920):round(right * w / 1920), :3]
        return area.mean(axis=2)

    # 同行文字右侧是一块空白底色。比较四行相对亮度，再验证字色反转，
    # 这样高亮的角标、鼠标悬停和一片白屏都不能替代选中状态。
    backgrounds = [float(np.median(patch(135, 200, y))) for y in CENTERS]
    top, second = sorted(range(4), key=backgrounds.__getitem__, reverse=True)[:2]
    if backgrounds[top] < 165 or backgrounds[top] - backgrounds[second] < 35:
        return TaskPage.UNKNOWN
    for i, y in enumerate(CENTERS):
        low, high = np.percentile(patch(53, 114, y), (8, 92))
        if i == top:
            if backgrounds[i] - low < 60 or high - backgrounds[i] > 35:
                return TaskPage.UNKNOWN
        elif high - backgrounds[i] < 35:
            return TaskPage.UNKNOWN
    return (TaskPage.DAILY, TaskPage.PERIODIC, TaskPage.OTHER, TaskPage.OTHER)[top]


def read_sidebar(image, title_rows, tab_rows):
    """返回当前页。None 表示未发现此版导航，UNKNOWN 表示有导航但无法安全判断。"""
    if not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] < 3 or image.dtype != np.uint8:
        return TaskPage.UNKNOWN
    h, w = image.shape[:2]
    if h < 360 or abs(w / h - 16 / 9) > .02:
        return TaskPage.UNKNOWN
    try:
        title = list(positioned_labels(title_rows, HEAD, w, h))
        tabs = list(positioned_labels(tab_rows, TABS, w, h))
    except (TypeError, ValueError, OverflowError):
        return TaskPage.UNKNOWN
    if any(word in text for text, *_ in title + tabs for word in BLOCKED_NAMES):
        return TaskPage.BLOCKED
    selected = _selected_row(image)
    menu_labels = {text for text, *_ in tabs if text in LABELS}
    # 旧页也会写“任务”并显示“定期”切换按钮。反过来，侧栏被部分遮挡时，
    # 即使仅剩主线或目标文字，或仍有清晰的反色行，也不得把列表文字当旧版标题。
    if selected is TaskPage.UNKNOWN and len(menu_labels) < 2 and not menu_labels.intersection(("主线", "目标")):
        return None
    if not any(text == "任务" and .8 <= score <= 1 and 45 <= x <= 118 and 16 <= y <= 60
               for text, score, x, y in title):
        return TaskPage.UNKNOWN
    # 主线和目标即使漏读一项，也要能从图像确认那一行未被选中。
    valid = set()
    for text, score, x, y in tabs:
        if text not in LABELS:
            continue
        index = LABELS.index(text)
        if index in valid or not 55 <= x <= 112 or abs(y - CENTERS[index]) > 24:
            return TaskPage.UNKNOWN
        if .8 <= score <= 1:
            valid.add(index)
    if not {0, 1} <= valid or len(valid) < 3:
        return TaskPage.UNKNOWN
    return selected
