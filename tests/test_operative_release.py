"""仅核对本地首发日期和候选顺序，不读玩家数据或连接游戏。"""

import unittest
from datetime import date

from app.common.operative_release import LATEST_FIRST, RELEASE_DATES
from app.common.operatives import BY_CODE, OPERATIVES


class OperativeReleaseTests(unittest.TestCase):
    def test_dates_cover_every_code_and_are_read_only(self):
        self.assertEqual(set(RELEASE_DATES), set(BY_CODE))
        self.assertTrue(all(type(value) is date for value in RELEASE_DATES.values()))
        self.assertEqual(RELEASE_DATES["[不予显示]"], date(2023, 7, 20))
        self.assertNotIn("不予显示", RELEASE_DATES)
        with self.assertRaises(TypeError):
            RELEASE_DATES["炬芯"] = date(2000, 1, 1)

    def test_latest_first_keeps_original_operatives_and_stable_ties(self):
        self.assertIsInstance(LATEST_FIRST, tuple)
        self.assertCountEqual(LATEST_FIRST, OPERATIVES)
        dates = [RELEASE_DATES[item.code] for item in LATEST_FIRST]
        self.assertEqual(dates, sorted(dates, reverse=True))
        for day in set(dates):
            expected = [item for item in OPERATIVES if RELEASE_DATES[item.code] == day]
            actual = [item for item in LATEST_FIRST if RELEASE_DATES[item.code] == day]
            self.assertEqual(actual, expected)
        self.assertEqual(dates.count(date(2023, 7, 20)), 18)

    def test_different_armors_of_one_operative_have_their_own_dates(self):
        self.assertEqual([item.code for item in LATEST_FIRST if item.name == "凯茜娅"],
                         ["狂诗", "朝翼", "蓝闪"])
        self.assertEqual([item.code for item in OPERATIVES if item.name == "凯茜娅"],
                         ["蓝闪", "朝翼", "狂诗"])
        self.assertEqual(RELEASE_DATES["驰掣"], date(2024, 11, 7))
        self.assertNotIn("烈兔", RELEASE_DATES)

    def test_first_chance_to_obtain_includes_early_invites_and_later_phases(self):
        self.assertEqual(RELEASE_DATES["悸响"], date(2025, 4, 17))
        self.assertEqual(RELEASE_DATES["冥河代理人"], RELEASE_DATES["悸响"])
        self.assertEqual(RELEASE_DATES["灵鉴"], date(2025, 12, 18))
        self.assertEqual(RELEASE_DATES["莲驱"], date(2026, 1, 1))
        self.assertEqual(RELEASE_DATES["瑞狐"], date(2026, 5, 8))
        self.assertEqual(RELEASE_DATES["炬芯"], date(2026, 5, 22))
