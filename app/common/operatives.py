"""简体中文个人故事角色表。名单、品质和特殊写法的出处见 docs/OPERATIVES.md。"""

import re
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class Operative:
    name: str
    code: str
    rarity: int  # 5 星、4 星，0 表示品质待核实


# 同一队员的不同装甲分别列出。此处仅决定候选列表顺序，任务优先级由用户选择。
OPERATIVES = (
    Operative("安卡希雅", "[不予显示]", 4),
    Operative("安卡希雅", "辉夜", 5),
    Operative("安卡希雅", "时之重奏", 5),
    Operative("里芙", "星期三", 4),
    Operative("里芙", "狂猎", 5),
    Operative("里芙", "无限之视", 5),
    Operative("妮塔", "四手", 4),
    Operative("妮塔", "悸响", 5),
    Operative("芙提雅", "小太阳", 4),
    Operative("芙提雅", "缄默", 5),
    Operative("芙提雅", "驰掣", 5),
    Operative("芙提雅", "炬芯", 5),
    Operative("茉莉安", "绷带小姐", 4),
    Operative("茉莉安", "雨燕", 5),
    Operative("茉莉安", "幽潮", 5),
    Operative("茉莉安", "霄鹰", 5),
    Operative("晴", "旧日王牌", 4),
    Operative("晴", "藏锋", 5),
    Operative("晴", "霆光", 5),
    Operative("琴诺", "双面", 4),
    Operative("琴诺", "悖谬", 5),
    Operative("芬妮", "黄金狮子", 4),
    Operative("芬妮", "咎冠", 5),
    Operative("芬妮", "辉耀", 5),
    Operative("芬妮", "澄意", 5),
    Operative("肴", "养生专家", 4),
    Operative("肴", "冬至", 5),
    Operative("肴", "夜天光", 5),
    Operative("恩雅", "姐姐大人", 4),
    Operative("恩雅", "羽蜕", 5),
    Operative("恩雅", "澜风", 5),
    Operative("猫汐尔", "猫猫", 4),
    Operative("猫汐尔", "溯影", 5),
    Operative("猫汐尔", "莲驱", 5),
    Operative("瑟瑞斯", "小金鱼", 4),
    Operative("瑟瑞斯", "瞬刻", 5),
    Operative("瑟瑞斯", "悠游", 5),
    Operative("辰星", "观测者", 4),
    Operative("辰星", "云篆", 5),
    Operative("辰星", "琼弦", 5),
    Operative("凯茜娅", "蓝闪", 5),
    Operative("凯茜娅", "朝翼", 5),
    Operative("凯茜娅", "狂诗", 5),
    Operative("伊切尔", "豹豹", 5),
    Operative("苔丝", "魔术师", 5),
    Operative("苔丝", "绮幻", 5),
    Operative("薇蒂雅", "龙舌兰", 5),
    Operative("薇蒂雅", "天鹅座", 5),
    Operative("卜卜", "小天师", 5),
    Operative("卜卜", "灵鉴", 5),
    Operative("奈莉德", "冥河代理人", 5),
    Operative("克罗瑞娜", "绯月", 5),
    Operative("米娅", "星彩", 5),
    Operative("胧嫣", "瑞狐", 5),
)


def _build_indexes():
    by_code = {}
    aliases = {}
    for item in OPERATIVES:
        if item.code in by_code:
            raise ValueError(f"重复的角色代号：{item.code}")
        by_code[item.code] = item

        # 官方保留方括号，个人故事索引和旧输入也可能省略这一对括号。
        forms = (item.code, "不予显示") if item.code == "[不予显示]" else (item.code,)
        for form in forms:
            labels = [form, *(item.name + sep + form for sep in ("", " ", "·", "-"))]
            for label in labels:
                if aliases.setdefault(label, item.code) != item.code:
                    raise ValueError(f"有歧义的角色写法：{label}")
    return MappingProxyType(by_code), MappingProxyType(aliases)


BY_CODE, _ALIASES = _build_indexes()
SLOT_KEYS = tuple(f"LineEdit_c{i}" for i in range(1, 5))


def canonical_code(text: object) -> str:
    """只转换完整、唯一的写法。未知旧值保留原文供核对，不从末尾推断代号。"""
    if not isinstance(text, str):
        return ""
    value = text.strip()
    label = re.sub(r"\s*([·-])\s*", r"\1", value)
    return _ALIASES.get(label, value)


def ordered_codes(section):
    """按原位置去重，保留未收录旧值供界面提示和移除。"""
    if not isinstance(section, dict):
        return ()
    codes = (canonical_code(section.get(key)) for key in SLOT_KEYS)
    return tuple(dict.fromkeys(code for code in codes if code))


def playable_codes(section):
    """不允许以未核实的旧缩写、队员名或其他任意文字查找速战。"""
    return tuple(code for code in ordered_codes(section) if code in BY_CODE)


def exact_labels(code):
    return tuple(text for text, known in _ALIASES.items() if code == known)
