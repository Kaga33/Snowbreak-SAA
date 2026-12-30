"""用人工拟境页面驱动真实 OCR、图标匹配和日常队列。所有窗口及输入均为替身。"""
import unittest
from unittest.mock import Mock, patch

import cv2

from app.common.image_utils import ImageUtils
from app.modules.automation import automation
from app.modules.chasm.chasm import ChasmModule
from app.modules.chasm.rank_return import STAGE, _battle_title
from app.view.home import StartThread

if __package__:
    from . import test_reward_ocr as fixtures
else:
    import test_reward_ocr as fixtures


def with_icon(page, x, y):
    image, sx, sy, rect = page
    result = image.copy()
    icon = ImageUtils.read_image("app/resource/images/reward/home.png")
    icon = cv2.resize(icon, None, fx=1 / sx, fy=1 / sy)
    h, w = icon.shape[:2]
    left, top = round(x / sx) - w // 2, round(y / sy) - h // 2
    result[top:top + h, left:left + w] = icon
    return result, sx, sy, rect


@unittest.skipUnless(fixtures.FONT.exists(), "离线中文 OCR 检查需要 Windows 微软雅黑")
class ChasmOcrTests(unittest.TestCase):
    setUp = fixtures.RewardOcrTests.setUp

    @classmethod
    def setUpClass(cls):
        cls.engine = fixtures.OCR(Mock(), fixtures.ocr.replacements)
        cls.addClassCleanup(delattr, cls, "engine")

    def play(self, scale, *, stuck=False, reward=False, perspective=False):
        auto = self.auto
        home = fixtures.frame(scale, ("基地", 1630, 710), ("任务", 1490, 350))
        center = (1613, 58) if perspective else (1672, 46)
        extra = [("测评次数：0/4", 1747, 592), ("快速测评", 1442, 1005)] if perspective else []
        battle = with_icon(fixtures.frame(scale, ("精神拟境", 143, 84), ("准备作战", 1754, 1016), *extra), *center)
        # 即便排行页有一个完全吻合的干扰图标，也不能当成作战页的主页键。
        rank = with_icon(fixtures.frame(scale, ("排行奖励", 120, 59)), 1615, 71)
        if reward:
            available = fixtures.frame(scale, ("排行奖励", 120, 59), ("一键领取", 1745, 997))
            receipt = fixtures.frame(scale, ("获得道具", 958, 85), ("点击空白区域关闭", 960, 950))
        self.client_rect.return_value = home[3]
        actions = []
        rank_actions = ["排行", "领取", "关提示"] if reward else ["排行"]
        now = 1.0
        returned = False
        pending = [home]

        def sleep(delay):
            nonlocal now
            now += delay

        def capture(*args, **kwargs):
            nonlocal returned
            sleep(.2)
            self.assertLess(now, 65, "未按时退出拟境")
            if pending:
                return pending.pop(0)
            if reward and actions == ["排行"]:
                return available
            if reward and actions == ["排行", "领取"]:
                return receipt
            if actions == rank_actions:
                return rank
            if actions == rank_actions + ["esc", "主页"] and not stuck:
                returned = True
                return home
            return battle

        def click(x, y, **kwargs):
            self.assertEqual(kwargs["confirmed_input"], 0)
            if not actions:
                self.assertEqual((x, y), (143 * scale, 911 * scale))
                actions.append("排行")
            elif reward and actions == ["排行"]:
                self.assertLess(abs(x / scale - 1745), 65)
                self.assertLess(abs(y / scale - 997), 24)
                actions.append("领取")
            elif reward and actions == ["排行", "领取"]:
                self.assertLess(abs(x / scale - 960), 120)
                self.assertLess(abs(y / scale - 950), 25)
                actions.append("关提示")
                pending.append(receipt)
            else:
                self.assertEqual(actions, rank_actions + ["esc"])
                self.assertLess(abs(x / scale - center[0]), 4)
                self.assertLess(abs(y / scale - center[1]), 4)
                actions.append("主页")
                pending.append(battle)  # 主页键发出后仍可能短暂显示作战页。
            return True

        def key(name):
            self.assertEqual((actions, name), (rank_actions, "esc"))
            actions.append(name)
            pending.append(rank)  # 返回动画中不重复按 Esc。

        auto.input_handler = Mock()
        auto.input_handler.last_input.return_value = 0
        auto.input_handler.navigation_context.return_value = None
        auto.screenshot = Mock()
        auto.screenshot.screenshot.side_effect = capture
        auto.click_element_with_pos = automation.Automation.click_element_with_pos.__get__(auto)
        auto.move_click = Mock(side_effect=click)
        auto.press_key = Mock(side_effect=key)
        auto.mouse_click = auto.mouse_down = auto.move_to = Mock(side_effect=AssertionError("意外输入"))
        later = Mock()
        later.return_value.run.side_effect = lambda: returned
        worker = StartThread([("精神拟境", ChasmModule), ("任务奖励", later)])
        worker.auto, worker.logger = auto, auto.logger
        worker.init_auto = Mock(return_value=True)
        worker.notify_power = Mock()
        with patch.object(ChasmModule, "is_in_time_range", return_value=True), \
                patch.object(ChasmModule, "is_after_wednesday_4am", return_value=False), \
                patch.object(automation.matcher, "scales", {}), \
                patch("time.sleep", side_effect=sleep), patch("time.monotonic", side_effect=lambda: now):
            worker.run()
        self.assertEqual(actions, rank_actions + ["esc", "主页"], worker.report.as_text())
        # 工作线程会捕获输入异常，须在其外侧额外核对调用次数。
        self.assertEqual(auto.move_click.call_count, len(rank_actions) + 1)
        auto.press_key.assert_called_once_with("esc")
        auto.mouse_click.assert_not_called()
        if stuck:
            later.assert_not_called()
            self.assertIn("精神拟境返回主页超时", worker.report.rows[1].detail)
            self.assertIn("已在拟境作战页点击主页图标", worker.report.rows[0].detail)
            self.assertIn("未触发领取", worker.report.rows[0].detail)
            self.assertEqual(worker.outcome, "failed")
            self.assertEqual([row.state for row in worker.report.rows], ["未完成", "未执行"])
        else:
            self.assertTrue(returned)
            later.return_value.run.assert_called_once()
            self.assertEqual(worker.outcome, "end", worker.report.as_text())
            self.assertEqual([row.state for row in worker.report.rows], ["已完成", "已完成"])

    def test_rank_exit_then_battle_home_before_next_task(self):
        for scale in (1, 2):
            with self.subTest(scale=scale):
                self.play(scale)

    def test_zero_attempts_and_left_home_icon_on_battle_page(self):
        for scale in (1, 2):
            with self.subTest(scale=scale):
                self.play(scale, perspective=True)

    def test_stretched_title_requires_exact_ocr_after_normalizing_glyph_width(self):
        # 人工拉宽标题，模拟透视字体造成的拆字。不能将未校正的“精神”直接作为证据。
        for size in (1, 2):
            with self.subTest(scale=size):
                source, *_ = fixtures.frame(size, ("精神拟境", 145, 84))
                canvas = source.copy()
                x0, y0, x1, y1 = (n * size for n in STAGE)
                canvas[y0:y1, x0:x1] = cv2.resize(source[y0:y1, 95 * size:195 * size], (x1 - x0, y1 - y0))
                auto = self.auto
                auto.first_screenshot = canvas
                self.assertTrue(_battle_title(auto, [("精神批拟境", .93, 145, 84)]))
                auto.first_screenshot = fixtures.frame(size, ("精神活动", 145, 84))[0]
                self.assertFalse(_battle_title(auto, [("精神批拟境", .93, 145, 84)]))

    def test_stuck_battle_after_home_click_never_retries_or_starts_next_task(self):
        self.play(2, stuck=True)

    def test_own_receipt_is_closed_once_before_leaving_rank(self):
        self.play(2, reward=True)
