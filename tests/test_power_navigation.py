"""仅模拟常规后勤入口，不接触真实窗口、鼠标和游戏。"""
import unittest
from unittest.mock import Mock

from app.common.confirmation import InputChanged, StaleInput

if __package__:
    from . import test_daily_tasks as fixtures
else:
    import test_daily_tasks as fixtures


class PowerNavigationTests(unittest.TestCase):
    setUp = fixtures.DailyTasksTests.setUp

    def _frames(self, *frames):
        auto = fixtures.Frames(*frames)
        auto.input_handler.navigation_context.return_value = (10, (60, 20))
        original = auto.take_screenshot

        def capture():
            result = original()
            if auto.frame.get("move"):
                auto.input_handler.navigation_context.return_value = (10, (180, 250))
            return result

        auto.take_screenshot = capture
        return auto

    def test_motion_during_menu_lookup_discards_previous_coordinates(self):
        shifted = {"visible": [("常规行动", 1770, 581)]}
        auto = self._frames(fixtures.BATTLE, dict(fixtures.MENU, move=True), {}, shifted,
                            *fixtures.LOGISTICS_STAGE, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1586, 493), (1770, 581), "浴火之战", "深渊", "esc", "home"])
        self.assertEqual(self.idle.call_args.kwargs["foreground"], 10)

    def test_motion_waiting_for_bottom_tab_only_rereads_and_never_reopens_menu(self):
        auto = self._frames(fixtures.BATTLE, fixtures.MENU, dict(fixtures.ROUTINE, move=True), fixtures.MENU,
                            *fixtures.LOGISTICS_STAGE, {"visible": ["恢复感知"]})
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(auto.actions, ["home", (1586, 493), (1710, 561), "浴火之战", "深渊", "esc", "home"])
        self.assertEqual(self.idle.call_count, 2)

    def test_stage_motion_before_down_needs_two_new_matching_frames(self):
        auto = self._frames(fixtures.ROUTINE, fixtures.CARD, fixtures.CARD,
                            fixtures.CARD, {}, fixtures.CARD, fixtures.CARD,
                            fixtures.LAST_MAP, fixtures.LAST_MAP, {"visible": ["恢复感知"]})
        click = auto.click_element
        attempts = []

        def interrupted(name, *args, **kwargs):
            attempts.append(name)
            if len(attempts) == 1:
                auto.input_handler.navigation_context.return_value = (10, (350, 400))
                raise StaleInput()
            return click(name, *args, **kwargs)

        auto.click_element = interrupted
        self.assertTrue(self.power(auto, self.log).run())
        self.assertEqual(attempts, ["浴火之战", "浴火之战", "深渊"])
        self.assertEqual(auto.actions, ["home", "浴火之战", "深渊", "esc", "home"])
        self.assertEqual(self.idle.call_count, 2)

    def test_unexplained_time_change_after_menu_and_motion_at_stage_click_are_never_replayed(self):
        auto = self._frames(fixtures.BATTLE, fixtures.MENU, {}, dict(fixtures.ROUTINE, stamp=2))
        with self.assertRaises(InputChanged):
            self.power(auto, self.log).run()
        self.assertEqual(auto.actions, ["home", (1586, 493), (1710, 561)])
        self.assertEqual(self.idle.call_count, 1)
        auto = self._frames(fixtures.ROUTINE, fixtures.CARD, fixtures.CARD)
        auto.click_element = Mock(side_effect=StaleInput())
        with self.assertRaises(StaleInput):
            self.power(auto, self.log).run()
        auto.click_element.assert_called_once()
        self.assertEqual(auto.actions, ["home"])
