"""国服各套装甲首次开放获取日期。口径和公告见 docs/OPERATIVE_RELEASES.md。"""

from datetime import date
from types import MappingProxyType

from app.common.operatives import OPERATIVES

_LAUNCH = date(2023, 7, 20)

# 以装甲代号为键。分期开放、常驻赠送和更名均按首次可获取的日期记录。
RELEASE_DATES = MappingProxyType({
    "[不予显示]": _LAUNCH,
    "辉夜": _LAUNCH,
    "星期三": _LAUNCH,
    "狂猎": _LAUNCH,
    "四手": _LAUNCH,
    "小太阳": _LAUNCH,
    "缄默": _LAUNCH,
    "绷带小姐": _LAUNCH,
    "雨燕": _LAUNCH,
    "旧日王牌": _LAUNCH,
    "双面": _LAUNCH,
    "黄金狮子": _LAUNCH,
    "咎冠": _LAUNCH,
    "养生专家": _LAUNCH,
    "冬至": _LAUNCH,
    "姐姐大人": _LAUNCH,
    "猫猫": _LAUNCH,
    "观测者": _LAUNCH,
    "小金鱼": date(2023, 8, 7),
    "云篆": date(2023, 8, 7),
    "藏锋": date(2023, 9, 21),
    "溯影": date(2023, 11, 2),
    "魔术师": date(2023, 12, 14),
    "蓝闪": date(2024, 1, 18),
    "豹豹": date(2024, 3, 7),
    "悖谬": date(2024, 4, 18),
    "羽蜕": date(2024, 5, 2),
    "瞬刻": date(2024, 5, 30),
    "无限之视": date(2024, 7, 11),
    "辉耀": date(2024, 7, 25),
    "龙舌兰": date(2024, 8, 22),
    "朝翼": date(2024, 9, 26),
    "幽潮": date(2024, 10, 10),
    "驰掣": date(2024, 11, 7),
    "小天师": date(2024, 12, 19),
    "琼弦": date(2025, 1, 23),
    "夜天光": date(2025, 2, 6),
    "澜风": date(2025, 3, 6),
    "悸响": date(2025, 4, 17),
    "冥河代理人": date(2025, 4, 17),
    "天鹅座": date(2025, 5, 29),
    "狂诗": date(2025, 7, 10),
    "绮幻": date(2025, 7, 24),
    "绯月": date(2025, 8, 21),
    "澄意": date(2025, 9, 25),
    "悠游": date(2025, 10, 16),
    "星彩": date(2025, 11, 6),
    "霆光": date(2025, 11, 27),
    "灵鉴": date(2025, 12, 18),
    "莲驱": date(2026, 1, 1),
    "时之重奏": date(2026, 1, 29),
    "霄鹰": date(2026, 2, 12),
    "瑞狐": date(2026, 5, 8),
    "炬芯": date(2026, 5, 22),
})

# 稳定排序让同日上线的装甲保持名单顺序。只供候选列表使用，不能重排玩家的刷取队列。
LATEST_FIRST = tuple(sorted(OPERATIVES, key=lambda item: RELEASE_DATES[item.code], reverse=True))
