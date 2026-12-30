"""个人故事横向列表。只有已确认的角色行才能据此继续翻页。"""

from dataclasses import dataclass

from app.common.confirmation import NavigationCheck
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
    missing: int = 0
    stuck: int = 0
    navigation: NavigationCheck | None = None
    recovering: bool = False

    def check_input(self, auto):
        if self.navigation is None:
            self.navigation = NavigationCheck(auto)
        self.navigation.check_frame()

    def discard_motion(self):
        if self.navigation is None or not self.navigation.discard_stale(motion_only=True):
            return False
        self.previous = ()
        self.recovering = True
        return True

    def stable(self, cards):
        if not cards:
            self.previous = ()
            self.missing += 1
            return "unknown" if self.missing >= 6 else "wait"
        self.missing = 0
        if not _same_page(cards, self.previous):
            self.previous = cards
            return "wait"
        self.recovering = False
        return "ready"

    def observe(self, cards):
        state = self.stable(cards)
        if state != "ready":
            return state
        if self.stuck and _same_page(cards, self.last_scroll):
            return "end"
        return "scroll"

    def scrolled(self, cards):
        # 只有已发出的滚轮操作纳入末页判断，按下前弃帧不算重复翻页。
        self.stuck = self.stuck + 1 if _same_page(cards, self.last_scroll) else 0
        self.last_scroll = cards
        self.previous = ()
        if self.navigation is not None:
            self.navigation.sent()
