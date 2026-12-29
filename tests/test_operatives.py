"""个人故事候选及旧输入的离线回归。"""

import unittest
from collections import Counter
from dataclasses import FrozenInstanceError

from app.common.operatives import BY_CODE, OPERATIVES, Operative, canonical_code


class OperativesTests(unittest.TestCase):
    def test_roster_and_unique_index(self):
        self.assertIsInstance(OPERATIVES, tuple)
        self.assertEqual(len(OPERATIVES), 54)
        self.assertEqual(len({item.name for item in OPERATIVES}), 22)
        self.assertEqual(Counter(item.rarity for item in OPERATIVES), {5: 41, 4: 13})
        self.assertEqual(tuple(BY_CODE), tuple(item.code for item in OPERATIVES))
        for item in OPERATIVES:
            with self.subTest(item=item):
                self.assertTrue(item.name and item.code)
                self.assertIs(BY_CODE[item.code], item)
                self.assertEqual(item.name, item.name.strip())
                self.assertEqual(item.code, item.code.strip())
                self.assertNotIn(item.name, BY_CODE)

    def test_immutable_records_and_index(self):
        with self.assertRaises(FrozenInstanceError):
            BY_CODE["朝翼"].name = "其他队员"
        with self.assertRaises(TypeError):
            BY_CODE["朝翼"] = Operative("其他队员", "朝翼", 0)

    def test_four_star_codes(self):
        self.assertEqual({item.code for item in OPERATIVES if item.rarity == 4}, {
            "[不予显示]", "星期三", "四手", "小太阳", "绷带小姐", "旧日王牌", "双面",
            "黄金狮子", "养生专家", "姐姐大人", "猫猫", "小金鱼", "观测者",
        })

    def test_newer_story_releases(self):
        for name, code in (
            ("卜卜", "灵鉴"), ("猫汐尔", "莲驱"), ("安卡希雅", "时之重奏"),
            ("茉莉安", "霄鹰"), ("胧嫣", "瑞狐"), ("芙提雅", "炬芯"),
        ):
            with self.subTest(code=code):
                self.assertEqual(BY_CODE[code], Operative(name, code, 5))

    def test_all_codes_and_full_names_round_trip(self):
        for item in OPERATIVES:
            with self.subTest(item=item):
                self.assertEqual(canonical_code(f"  {item.code}  "), item.code)
                for sep in ("", " ", "-", "·", " - ", " · "):
                    text = f"  {item.name}{sep}{item.code}  "
                    self.assertEqual(canonical_code(text), item.code)

    def test_brackets_are_specific_to_acacia(self):
        for value in ("不予显示", "安卡希雅·不予显示", "安卡希雅-[不予显示]"):
            self.assertEqual(canonical_code(value), "[不予显示]")
        self.assertEqual(canonical_code("凯茜娅-[朝翼]"), "凯茜娅-[朝翼]")
        self.assertEqual(canonical_code("里芙·不予显示"), "里芙·不予显示")

    def test_no_cross_character_matches(self):
        for item in OPERATIVES:
            for name in {entry.name for entry in OPERATIVES} - {item.name}:
                label = f"{name}-{item.code}"
                self.assertEqual(canonical_code(label), label)

    def test_no_guessed_codes_or_changes_to_unknown_values(self):
        for text in (
            "凯茜娅", "伊切尔", "凯茜娅·朝", "朝翼限定", "芙提雅-烈兔", "朝翼、夜天光",
            "待核对 - 朝翼", "凯茜娅-蓝闪-朝翼", "凯茜娅 / 朝翼", "待核对  装甲",
        ):
            with self.subTest(text=text):
                self.assertEqual(canonical_code(f"  {text}  "), text)
                self.assertNotIn(text, BY_CODE)
        for value in (None, False, 1, b"text", ["朝翼"], {"code": "朝翼"}, "", " \t "):
            self.assertEqual(canonical_code(value), "")


if __name__ == "__main__":
    unittest.main()
