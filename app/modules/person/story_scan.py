"""个人故事横向列表。只有已确认的角色行才能据此继续翻页。"""

from dataclasses import dataclass

from app.common.confirmation import ConfirmationInterrupted
from app.common.operatives import BY_CODE, canonical_code
from app.common.screen_labels import crop, positioned_labels

TAB = crop((776, 977, 1057, 1076))
NAMES = (0, 728, 1920, 794)


def visible_cards(auto):
    """忽略队员名和不完整的边缘卡片，按横坐标排列已确认的代号。"""
    rows = auto.read_text_from_crop(crop=crop(NAMES), is_log=False)
    cards = []
    try:
        width, height = round(1920 / auto.scale_x), round(1080 / auto.scale_y)
        if height < 360 or abs(width / height - 16 / 9) > .02:
            return ()
        for label, score, x, y in positioned_labels(rows, NAMES, width, height):
            code = canonical_code(label)
            if code in BY_CODE and .9 <= score <= 1 and abs(y - 772) <= 20:
                cards.append((x, code))
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return ()
    if len({code for _, code in cards}) != len(cards) or len(cards) < 2:
        return ()
    return tuple(sorted(cards))


def _same_page(a, b):
    return bool(a) and len(a) == len(b) and all(
        code == other and abs(x - nx) <= 15 for (x, code), (nx, other) in zip(a, b)
    )


@dataclass
class StoryScan:
    """没有找到目标时，区分过渡画面、稳定列表和滚动后位置不变。"""

    previous: tuple = ()
    last_scroll: tuple = ()
    first_input: int | None = None
    missing: int = 0
    stuck: int = 0

    def check_input(self, auto):
        stamp = getattr(auto, "_input_at_capture", None)
        if stamp is None or self.first_input is not None and self.first_input != stamp:
            raise ConfirmationInterrupted("核对个人故事列表时收到键鼠输入")
        self.first_input = stamp

    def observe(self, cards):
        if not cards:
            self.previous = ()
            self.missing += 1
            return "unknown" if self.missing >= 6 else "wait"
        self.missing = 0
        if not _same_page(cards, self.previous):
            self.previous = cards
            return "wait"
        self.stuck = self.stuck + 1 if _same_page(cards, self.last_scroll) else 0
        if self.stuck >= 2:
            return "end"
        self.last_scroll = cards
        self.previous = ()
        self.first_input = None
        return "scroll"
