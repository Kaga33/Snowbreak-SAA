"""模拟四行菜单，只用占位笔画检验位置、字号和明暗极性。"""
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from app.modules.get_reward.task_page import TITLE_RECT, TaskPage
from app.modules.get_reward.task_sidebar import (
    CENTERS,
    HEAD,
    LABELS,
    TABS,
    crop,
    read_sidebar,
)


def label(rect, text, x, y, k, score=.95):
    x0 = x * k - int(rect[0] * k)
    y0 = y * k - int(rect[1] * k)
    return [text, score, [[x0 - 25 * k, y0 - 14 * k], [x0 + 25 * k, y0 + 14 * k]]]


def menu(selected=(0,), width=1920):
    k = width / 1920
    image = np.full((round(1080 * k), width, 3), 195, dtype=np.uint8)
    title = [label(HEAD, "任务", 76, 36, k)]
    tabs = []
    for i, y in enumerate(CENTERS):
        tabs.append(label(TABS, LABELS[i], 83, y, k))
        bg, fg = (204, 56) if i in selected else (120, 227)
        image[round((y - 43) * k):round((y + 43) * k), :round(230 * k)] = bg
        for x in (58, 68, 87, 104):
            image[round((y - 14) * k):round((y + 14) * k), round(x * k):round((x + 5) * k)] = fg
    return image, title, tabs


class SidebarTests(unittest.TestCase):
    def test_active_row_is_identified_under_scaling_and_different_ocr_order(self):
        for i, expected in enumerate((TaskPage.DAILY, TaskPage.PERIODIC, TaskPage.OTHER, TaskPage.OTHER)):
            for width in (1280, 1536, 1920, 2560, 3840):
                with self.subTest(width=width, selected=i):
                    image, title, tabs = menu((i,), width)
                    self.assertIs(read_sidebar(image, title, tabs[::-1]), expected)

    def test_only_unrelated_rows_may_be_missing(self):
        image, title, tabs = menu((1,))
        self.assertIs(read_sidebar(image, title, tabs[:3]), TaskPage.PERIODIC)
        for incomplete in ([], tabs[:2], tabs[1:], [tabs[0], *tabs[2:]], [*tabs, tabs[0]]):
            self.assertIs(read_sidebar(image, title, incomplete), TaskPage.UNKNOWN)
        self.assertIs(read_sidebar(image, [], tabs), TaskPage.UNKNOWN)
        self.assertIs(read_sidebar(image, [], []), TaskPage.UNKNOWN)
        blank = np.full_like(image, 45)
        self.assertIsNone(read_sidebar(blank, [], []))
        for tab in tabs[2:]:
            self.assertIs(read_sidebar(blank, [], [tab]), TaskPage.UNKNOWN)

    def test_highlighted_tab_must_have_reverse_text_contrast(self):
        for selected in ((), (0, 1), (0, 2), (1, 3)):
            self.assertIs(read_sidebar(*menu(selected)), TaskPage.UNKNOWN)
        for region, color in ((np.s_[120:162, 50:117], 198), (np.s_[230:280, 50:117], 125),
                              (np.s_[230:280, 130:211], 174), (np.s_[:, :], 250)):
            image, title, tabs = menu()
            image[region] = color
            self.assertIs(read_sidebar(image, title, tabs), TaskPage.UNKNOWN)

    def test_wrong_position_low_confidence_or_ambiguous_names_cannot_authorize(self):
        image, title, tabs = menu()
        for bad in (label(TABS, "每日", 83, 140, 1), label(TABS, "日常", 83, 252, 1),
                    label(TABS, "日常", 83, 140, 1, .799),
                    label(TABS, "日常", 83, 140, 1, True), label(TABS, "日常", 83, 140, 1, float("nan")),
                    ["日常", 1.0], ["日常", 1.0, [[-3, 10], [33, 20]]]):
            self.assertIs(read_sidebar(image, title, [bad, *tabs[1:]]), TaskPage.UNKNOWN)
        self.assertIs(read_sidebar(image, [label(HEAD, "任务", 76, 36, 1, .65)], tabs), TaskPage.UNKNOWN)
        for extra in ("日常 活 动", "凭 证"):
            self.assertIs(read_sidebar(image, title, [*tabs, label(TABS, extra, 83, 140, 1)]), TaskPage.BLOCKED)

    def test_malformed_frames_do_not_fall_back_to_the_center(self):
        image, title, tabs = menu()
        for frame in (None, image[:, :, 0], image.astype(np.float32), image[:180], image[:, :800]):
            self.assertIs(read_sidebar(frame, title, tabs), TaskPage.UNKNOWN)


class SidebarFlowTests(unittest.TestCase):
    def setUp(self):
        # 仅提供内存中的文字框，不加载本地配置或窗口。
        path = Path(__file__).resolve().parents[1] / "app/modules/get_reward/get_reward.py"
        with patch.dict(sys.modules, {"app.common.config": SimpleNamespace(config=Mock())}):
            reward = runpy.run_path(str(path))["GetRewardModule"]
        self.auto = Mock(scale_x=1, scale_y=1)
        self.auto.find_element.return_value = None
        self.module = reward(self.auto, Mock())

    def _frame(self, image, title, tabs):
        self.auto.first_screenshot = image
        regions = {
            crop(HEAD): title,
            crop(TABS): tabs,
            crop(TITLE_RECT): [label(TITLE_RECT, "日常", 1035, 263, 1)],
        }
        self.auto.read_text_from_crop.side_effect = lambda crop, **_: regions[crop]

    def test_masked_main_story_menu_cannot_authorize_a_center_daily_label(self):
        image, _, tabs = menu((2,))
        self._frame(image, [], tabs[2:3])
        self.assertIs(self.module._page(), TaskPage.UNKNOWN)
        self.assertTrue(self.module.sidebar)
        reads = self.auto.read_text_from_crop.call_args_list
        self.assertNotIn(crop(TITLE_RECT), [call.kwargs["crop"] for call in reads])

    def test_legacy_center_heading_survives_a_tasks_title_without_sidebar(self):
        image, title, tabs = menu()
        for labels in ([], tabs[1:2]):
            with self.subTest(labels=labels):
                self._frame(np.full_like(image, 45), title, labels)
                self.assertIs(self.module._page(), TaskPage.DAILY)
                self.assertFalse(self.module.sidebar)

    def test_partial_button_after_claim_does_not_count_as_two_empty_frames(self):
        self.module.sidebar = True
        self.module.pending = TaskPage.DAILY
        self.module.claimed = {TaskPage.DAILY}
        self.auto.read_text_from_crop.return_value = [["领取", .99, [[98, 16], [145, 50]]]]
        for _ in range(2):
            self.assertTrue(self.module._check_claim(TaskPage.DAILY))
            self.assertTrue(self.module.partial_claim)
            self.assertIs(self.module.pending, TaskPage.DAILY)
        self.auto.click_element.assert_not_called()
