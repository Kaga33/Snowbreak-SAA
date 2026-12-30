"""拟境分层返回的边界。仅使用模拟文字框、输入状态与窗口。"""
import unittest
from unittest.mock import Mock, patch

from app.common.confirmation import InputChanged, raw_ocr
from app.common.screen_labels import crop
from app.modules.automation.automation import Automation
from app.modules.chasm.rank_return import HEADER, HOME_AREAS, READY, RankReturn
from app.modules.get_reward.task_receipt import CLOSE_TEXT, ReceiptView


class RankReturnTests(unittest.TestCase):
    def setUp(self):
        self.auto = auto = Automation.__new__(Automation)
        auto.scale_x = auto.scale_y = 1
        auto.first_screenshot = None
        auto.running, auto.paused = True, False
        auto.logger = Mock()
        auto.press_key = Mock()
        auto.click_element_with_pos = Mock(return_value=True)
        auto.input_handler = Mock()
        auto.input_handler.last_input.return_value = 10
        auto.input_handler.navigation_context.return_value = (42, (1, 1))
        self.route = RankReturn(claimed=False)

    @raw_ocr()
    def frame(self, title="排行奖励", score=1., *, ready=False, icon=1672, overlay=False, stamp=10):
        auto = self.auto
        auto._input_at_capture = stamp
        rows = {crop(HEADER): [[title, score, [[65, 62], [170, 95]]]]}
        if ready:
            rows[crop(READY)] = [["准备作战", 1., [[5, 9], [145, 41]]]]
        auto.read_text_from_crop = lambda **kw: rows.get(kw["crop"], [])

        def find(name, kind, **kwargs):
            if kind == "image":
                if icon == "both":
                    center = (1613, 58) if kwargs["crop"] == crop(HOME_AREAS[0][0]) else (1672, 46)
                else:
                    center = icon if isinstance(icon, tuple) else (icon, 46)
                x, y = center
                return (x - 23, y - 20), (x + 23, y + 20)
            return name == CLOSE_TEXT and overlay

        auto.find_element = find
        self.route.update(auto, float("inf"))

    def test_wrong_page_and_unsafe_overlays_never_send_input(self):
        for _ in range(2):
            self.frame("活动排行奖励")
            self.frame("排行奖励", .89)
            self.frame("排行奖励", overlay=True)
            self.frame("其他作战", ready=True)
            self.frame("精神拟境")
            self.frame("精神拟境", ready=True, icon=1615)
        with patch("app.modules.chasm.rank_return.read_receipt", return_value=ReceiptView.READY):
            self.frame()
            self.frame()
        self.auto.press_key.assert_not_called()
        self.auto.click_element_with_pos.assert_not_called()

    def test_two_stable_frames_per_page_before_escape_and_click(self):
        self.frame()
        self.frame("切换中")
        self.frame()
        self.auto.press_key.assert_not_called()
        self.frame()
        self.frame()
        self.frame()
        self.auto.press_key.assert_called_once_with("esc")
        self.frame("精神拟境", ready=True, icon=1661)
        self.frame("精神拟境", ready=True)
        self.auto.click_element_with_pos.assert_not_called()
        self.frame("精神拟境", ready=True, icon=1673)
        self.frame("精神拟境", ready=True)
        self.frame()
        self.auto.click_element_with_pos.assert_called_once_with((1673, 46), action="verified_click",
                                                               deadline=float("inf"))
        self.auto.press_key.assert_called_once_with("esc")

    def test_conflicting_icons_or_layout_change_need_a_new_stable_pair(self):
        for icon in ("both", "both", (1615, 71), (1615, 71), 1672, (1613, 58)):
            self.frame("精神拟境", ready=True, icon=icon)
        self.auto.click_element_with_pos.assert_not_called()
        self.frame("精神拟境", ready=True, icon=(1613, 57))
        self.auto.click_element_with_pos.assert_called_once_with((1613, 57), action="verified_click",
                                                               deadline=float("inf"))
        self.auto.press_key.assert_not_called()

    def test_changed_input_before_escape_is_not_retried(self):
        self.frame()
        self.auto.input_handler.last_input.return_value = 11
        with self.assertRaises(InputChanged):
            self.frame()
        self.assertIsNone(self.auto._input_at_capture)
        self.auto.press_key.assert_not_called()
        self.auto.click_element_with_pos.assert_not_called()

    def test_movement_after_escape_discards_old_home_icon_and_requires_two_new_frames(self):
        self.frame()
        self.frame()
        self.frame("精神拟境", ready=True)
        self.auto.input_handler.navigation_context.return_value = (42, (2, 1))
        with patch("app.common.confirmation.wait_for_idle", return_value=11) as wait:
            self.frame("精神拟境", ready=True)
            wait.assert_called_once()
        self.frame("精神拟境", ready=True, icon=(1613, 58), stamp=11)
        self.auto.click_element_with_pos.assert_not_called()
        self.frame("精神拟境", ready=True, icon=(1614, 58), stamp=11)
        self.auto.click_element_with_pos.assert_called_once_with((1614, 58), action="verified_click",
                                                               deadline=float("inf"))
        self.auto.press_key.assert_called_once_with("esc")

    def test_focus_loss_after_escape_stops_without_click(self):
        self.frame()
        self.frame()
        self.frame("精神拟境", ready=True)
        self.auto.input_handler.navigation_context.return_value = None
        with self.assertRaises(InputChanged):
            self.frame("精神拟境", ready=True)
        self.auto.press_key.assert_called_once_with("esc")
        self.auto.click_element_with_pos.assert_not_called()

    def test_movement_on_rank_page_needs_two_new_frames_even_if_title_is_unchanged(self):
        self.frame()
        self.auto.input_handler.navigation_context.return_value = (42, (2, 1))
        with patch("app.common.confirmation.wait_for_idle", return_value=10):
            self.frame()
        self.frame()
        self.auto.press_key.assert_not_called()
        self.frame("其他页面")
        self.frame()
        self.auto.press_key.assert_not_called()
        self.frame()
        self.auto.press_key.assert_called_once_with("esc")
        self.auto.click_element_with_pos.assert_not_called()

    def test_stop_after_recognition_prevents_escape(self):
        self.auto.hwnd = 42
        with patch("app.modules.automation.automation.Input"):
            self.auto._init_input()
        self.auto.input_handler.last_input = Mock(return_value=10)
        self.auto.input_handler.navigation_context = Mock(return_value=None)
        self.frame()
        self.auto.running = False
        with self.assertRaisesRegex(RuntimeError, "已停止"):
            self.frame()
        self.auto.input_handler.press_key.assert_not_called()
