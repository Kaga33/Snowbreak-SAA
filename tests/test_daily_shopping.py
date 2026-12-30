"""日常商店的离线画面序列。测试不会导入实际窗口或键鼠控制。"""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import InputChanged, StaleInput

SHOP = Path(__file__).resolve().parents[1] / 'app/modules/shopping/shopping.py'
TAB = '常规物资'
ITEM = '通用强化套件'
OTHER = '优选强化套件'
DETAIL = (ITEM, '最大', '购买', '购买数量：1', '总价：100 通用银')
MAXIMUM = (ITEM, '购买', '购买数量：3', '总价：300 通用银')


class FrameTimer:
    def __init__(self, limit):
        self.remaining = limit

    def start(self):
        return self

    def reached(self):
        self.remaining -= 1
        return self.remaining < 0


class FakeStore:
    scale_x = scale_y = 1
    frame_limit = 100

    def __init__(self, frames):
        self.frames = frames
        self.frame = 0
        self.clicks = []
        self.scrolls = []
        self.keys = []
        self.home_calls = 0
        self.input_handler = SimpleNamespace(navigation_context=Mock(return_value=None),
                                             last_input=lambda: self._input_at_capture)
        self._input_at_capture = 42

    def take_screenshot(self):
        if self.frame >= self.frame_limit:
            raise AssertionError('未检查超时')
        self.frame += 1
        self.labels = self.frames[min(self.frame, len(self.frames)) - 1]
        return self.labels

    def find_element(self, target, kind, *, crop, include=True, **kwargs):
        targets = [target] if isinstance(target, str) else target
        return any(value in label if include else value == label for value in targets for label in self.labels)

    def click_element(self, target, *args, **kwargs):
        if kwargs.get('action') != 'verified_click' or not kwargs.get('deadline'):
            raise AssertionError("商店点击必须核对当帧输入和截止时间")
        if self.find_element(target, *args, **kwargs):
            self.clicks.append((self.frame, target))
            return True
        return False

    def read_text_from_crop(self, **kwargs):
        if kwargs["crop"][0] == 1740 / 1920:
            return [[name, 1, None] for name in self.labels if name == '购买']

        def box(label):
            if label.startswith('购买数量'):
                return [[1200, 630], [1300, 670]]
            if label == '+':
                return [[1320, 630], [1360, 670]]
            return None
        return [[label, 1, box(label)] for label in self.labels]

    def verified_scroll(self, x, y, delta, *, deadline):
        return self.mouse_scroll(x, y, delta) is not False

    def mouse_scroll(self, x, y, delta, **kwargs):
        self.scrolls.append(self.frame)

    def press_key(self, key):
        self.keys.append(key)

    def verified_escape(self, deadline):
        return self.press_key('esc') is not False

    def back_to_home(self):
        self.home_calls += 1


class ShoppingTestCase(unittest.TestCase):
    def setUp(self):
        self.choices = {
            'home_interface_shopping': {'CheckBox_buy_3': True},
            'home_interface_shopping_person': {},
            'home_interface_shopping_weapon': {},
            'daily_shop_limits': {'maximum': True, 'quantity': 1, 'budget': 1000},
        }
        config = SimpleNamespace(toDict=lambda: self.choices, isLog=SimpleNamespace(value=False))
        stubs = {
            'app.common.config': SimpleNamespace(config=config),
            'app.modules.automation.timer': SimpleNamespace(Timer=FrameTimer),
        }
        with patch.dict(sys.modules, stubs):
            module = runpy.run_path(str(SHOP))
        self.shopping = module['ShoppingModule']
        self.sold_card = module['_sold_card']
        self.has_selected_goods = module['has_selected_goods']
        self.shop_skip_reason = module['shop_skip_reason']
        self.logger = Mock()

    def simulate(self, *frames):
        self.auto = FakeStore(frames)
        self.task = self.shopping(self.auto, self.logger)
        with patch('time.sleep'):
            result = self.task.run()
        self.actions = [target for _, target in self.auto.clicks]
        return result


class DailyShoppingTests(ShoppingTestCase):
    def test_sold_out_and_zero_quantity_must_belong_to_the_same_product_card(self):
        auto = FakeStore([])

        def box(text, x, y):
            return [text, .99, [[x-340, y-210], [x-300, y-190]]]

        name = box('光纤轴突', 777, 914)
        sold = box('售罄', 777, 824)
        zero = box('限购：0/5', 847, 714)
        for expected, rows in (
                (True, [name, sold, zero]), (False, [name, sold]), (False, [name, zero]),
                (False, [name, name, sold, zero]), (False, [name, sold, zero, zero]),
                (False, [name, sold, box('限购：5/5', 847, 714)]),
                (False, [name, box('售罄', 468, 825), zero]),
                (False, [name, sold, box('限购：0/5', 847, 389)])):
            auto.read_text_from_crop = Mock(return_value=rows)
            self.assertEqual(self.sold_card(auto, '光纤轴突'), expected, rows)
        self.assertFalse(auto.clicks)

    def test_empty_selection_ignores_group_headers_and_unknown_keys(self):
        self.choices['home_interface_shopping'] = {'unknown': True, 'CheckBox_buy_3': 'False'}
        self.choices['home_interface_shopping_person'] = {'item_person_1': False, 'item_person_0': True}
        self.choices['home_interface_shopping_weapon'] = {'item_weapon_0': True}
        self.assertIs(self.has_selected_goods(), False)
        self.assertIsNone(self.simulate())
        self.assertEqual((self.auto.frame, self.auto.home_calls, self.auto.clicks, self.auto.scrolls), (0, 0, [], []))

    def test_queue_and_runtime_agree_on_selected_items_without_positional_headers(self):
        self.choices['home_interface_shopping_person'] = {'item_person_4': True, 'item_person_0': True}
        self.choices['home_interface_shopping_weapon'] = {'item_weapon_2': True, 'item_weapon_1': False}
        self.assertIs(self.has_selected_goods(), True)
        self.assertEqual(self.shopping.collect_item(), ['辰星', '草莓蛋糕', ITEM])
        self.choices = {'home_interface_shopping_weapon': {'item_weapon_2': True}}
        self.assertIs(self.has_selected_goods(), True)
        self.assertEqual(self.shopping.collect_item(), ['草莓蛋糕'])
        self.choices = {'home_interface_shopping_weapon': None}
        self.assertIs(self.has_selected_goods(), False)
        self.assertIsNone(self.simulate())

    def test_open_failure_never_attempts_purchase(self):
        for stuck in (('商店',), ('活动商店',), ('限时常规物资',), (ITEM, '购买', '最大'), None):
            with self.subTest(stuck=stuck):
                self.assertIs(self.simulate(stuck), False)
                self.assertFalse(self.auto.scrolls)
                self.assertNotIn('购买', self.actions)
                self.assertEqual(self.actions, ['商店'] if stuck == ('商店',) else [])

    def test_no_purchase_when_initial_recovery_or_currency_is_uncertain(self):
        with patch.object(FakeStore, 'back_to_home', return_value=False):
            self.assertIs(self.simulate((TAB,), (TAB, ITEM), DETAIL), False)
            self.assertFalse(self.actions)
        for currency in ('数据金', '比特金', '需要充值', '￥6'):
            with self.subTest(currency=currency):
                self.assertIs(self.simulate((TAB,), (TAB, ITEM), (*DETAIL, currency)), False)
                self.assertEqual(self.actions, [TAB, ITEM])

    def test_missing_item_skips_after_three_fresh_retries(self):
        self.assertIsNone(self.simulate((TAB,), (TAB, OTHER, '特惠' + ITEM)))
        self.assertIn('未找到', self.task.report_detail)
        self.assertEqual(self.actions, [TAB])
        self.assertEqual(self.auto.scrolls, [2, 3, 4])
        self.assertEqual(self.auto.home_calls, 2)

    def test_explicit_scroll_and_return_failures_are_not_reported_as_success(self):
        with patch.object(FakeStore, 'mouse_scroll', return_value=False):
            self.assertIs(self.simulate((TAB,), (TAB, OTHER)), False)
            self.assertEqual(self.actions, [TAB])
        with patch.object(FakeStore, 'back_to_home', side_effect=[True, False]):
            self.assertIs(self.simulate((TAB,), (TAB, ITEM), DETAIL, MAXIMUM, MAXIMUM, ('获得道具',)), False)
            self.assertEqual(self.actions.count('购买'), 1)

    def test_scroll_then_select_maximum_and_submit_on_separate_frames(self):
        self.assertIs(self.simulate(('商店',), (TAB,), (TAB, OTHER), (TAB, ITEM), DETAIL,
                                    MAXIMUM, MAXIMUM, DETAIL, ('获得道具',)), True)
        self.assertEqual(self.auto.scrolls, [3])
        self.assertEqual(self.auto.clicks, [(1, '商店'), (2, TAB), (4, ITEM), (5, '最大'), (7, '购买')])
        self.assertIn('300/1000 通用银', self.task.report_detail)
        self.assertEqual(self.auto.keys, ['esc'])
        self.assertEqual(self.auto.home_calls, 2)

    def test_store_and_scroll_transitions_wait_without_repeating_input(self):
        self.assertIs(self.simulate(('商店',), (), (), (TAB,), (), (), (TAB, OTHER), (), (TAB, ITEM),
                                    DETAIL, MAXIMUM, MAXIMUM, ('获得道具',)), True)
        self.assertEqual(self.actions, ['商店', TAB, ITEM, '最大', '购买'])
        self.assertEqual(self.auto.scrolls, [7])

    def test_stale_entrance_must_find_target_again_before_sending_input(self):
        original = FakeStore.click_element
        original_init = FakeStore.__init__

        def foreground(store, frames):
            original_init(store, frames)
            store.input_handler.navigation_context.return_value = (23, (100, 200))

        def stale(store, target, *args, **kwargs):
            if target == '商店' and store.frame == 1:
                raise StaleInput()
            return original(store, target, *args, **kwargs)

        with patch.object(FakeStore, '__init__', foreground), patch.object(FakeStore, 'click_element', stale), \
                patch('app.common.confirmation.wait_for_idle', return_value=42):
            self.assertFalse(self.simulate(('商店',), ('活动商店',)))
            self.assertEqual(self.actions, [])
            self.assertTrue(self.simulate(('商店',), (), ('商店',), (TAB,), (TAB, ITEM), DETAIL,
                                          MAXIMUM, MAXIMUM, ('获得道具',)))
            self.assertEqual(self.auto.clicks[0], (3, '商店'))

    def test_stamp_change_between_matching_quotes_stops_before_purchase(self):
        original = FakeStore.take_screenshot

        def change(store):
            frame = original(store)
            if store.frame == 5:
                store._input_at_capture += 1
            return frame

        with patch.object(FakeStore, 'take_screenshot', change), self.assertRaises(InputChanged):
            self.simulate((TAB,), (TAB, ITEM), DETAIL, MAXIMUM, MAXIMUM, ('获得道具',))
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '最大')])
        self.assertEqual(self.task.pending, 0)
        self.assertIn("未提交", self.task.report_detail)
        self.assertEqual(self.auto.home_calls, 1)

    def test_bare_panel_total_blocks_even_a_valid_quote_in_the_background(self):
        original = FakeStore.read_text_from_crop

        def panel(store, **kwargs):
            if kwargs["crop"][1] == 904 / 1080:
                return [["总额：", .94, [[232, 22], [290, 46]]], ["250", .998, [[366, 22], [422, 46]]]]
            return original(store, **kwargs)

        with patch.object(FakeStore, 'read_text_from_crop', panel):
            self.assertFalse(self.simulate((TAB,), (TAB, ITEM), DETAIL, MAXIMUM, MAXIMUM, ('获得道具',)))
        self.assertEqual(self.actions, [TAB, ITEM])
        self.assertIn("总额行未读到", self.task.report_detail)
        self.assertNotIn("250", self.task.report_detail)
        self.assertEqual((self.task.pending, self.task.spent), (0, 0))

    def test_sidebar_cannot_borrow_an_unrelated_currency_title_or_different_total(self):
        label = ["总额：", .94, [[232, 22], [290, 46]]]
        bare = ["250", .99, [[366, 22], [422, 46]]]
        price = ["250 通用银", .99, [[314, 22], [427, 46]]]
        body = [[ITEM, .999, [[287, 42], [395, 71]]], ["购买数量：1", .99, [[233, 791], [356, 822]]],
                ["总额：250 通用银", .99, [[232, 880], [427, 911]]], ["购买", 1, [[488, 951], [547, 992]]]]
        cases = [
            ([label, bare, ["通用银余额", .5, [[444, 22], [580, 46]]]], body),
            ([label, ["250 数据金", 1, bare[2]], ["通用银", 1, [[544, 46], [598, 69]]]], body),
            ([label, bare, ["通用银", 1, None]], body),
            ([label, bare, ["通用银", 1, [[445, 50], [524, 71]]]], body),
            ([label, price], body[1:]),
            ([label, price], [[OTHER, 1, body[0][2]], *body[1:]]),
            ([label, price], [body[0], *body[2:]]),
            ([label, price], body),  # 右侧 250 与背景 100 冲突
        ]
        original = FakeStore.read_text_from_crop
        for row, panel in cases:
            def read(store, row=row, panel=panel, **kwargs):
                if kwargs["crop"][1] == 904 / 1080:
                    return row
                if kwargs["crop"][1] == 42 / 1080:
                    return panel
                return original(store, **kwargs)

            with self.subTest(row=row, panel=panel), patch.object(FakeStore, "read_text_from_crop", read):
                self.assertIs(self.simulate((TAB,), (TAB, ITEM), DETAIL, MAXIMUM, MAXIMUM, ('获得道具',)), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertEqual(self.task.pending, 0)
                self.assertNotIn("250", self.task.report_detail)

    def test_fully_labelled_sidebar_requires_two_matching_whole_orders(self):
        self.choices['daily_shop_limits']['maximum'] = False
        original = FakeStore.read_text_from_crop

        def read(store, **kwargs):
            if kwargs["crop"][1] == 904 / 1080:
                return [["总额：", .99, [[232, 22], [290, 46]]], ["100 通用银", .99, [[314, 22], [427, 46]]]]
            if kwargs["crop"][1] == 42 / 1080:
                return [[ITEM, .99, [[287, 42], [395, 71]]], ["购买数量：1", .99, [[233, 791], [356, 822]]],
                        ["总额：100 通用银", .99, [[232, 880], [427, 911]]], ["购买", 1, [[488, 951], [547, 992]]]]
            return original(store, **kwargs)

        with patch.object(FakeStore, "read_text_from_crop", read):
            self.assertTrue(self.simulate((TAB,), (TAB, ITEM), DETAIL, DETAIL, ('获得道具',)))
            self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, "购买")])
            self.assertFalse(self.simulate((TAB,), (TAB, ITEM), DETAIL, MAXIMUM, ('获得道具',)))
            self.assertEqual(self.actions, [TAB, ITEM])

    def test_reject_unconfirmed_store_or_existing_purchase_dialog(self):
        for stale in (None, (ITEM,), (TAB, *DETAIL)):
            with self.subTest(stale=stale):
                self.assertIs(self.simulate((TAB,), stale), False)
                self.assertEqual(self.actions, [TAB])

    def test_check_name_and_funds_before_maximum_and_before_purchase(self):
        for frame in (None, ('最大', '购买'), (OTHER, '最大', '购买'), (*DETAIL, OTHER), (*DETAIL, '余额不足')):
            for previous in ([], [DETAIL]):
                with self.subTest(frame=frame, previous=previous):
                    self.assertIs(self.simulate((TAB,), (TAB, ITEM), *previous, frame), False)
                    self.assertEqual(self.actions, [TAB, ITEM] + (['最大'] if previous else []))

    def test_sold_out_does_not_purchase_or_discard_next_selection(self):
        self.choices['home_interface_shopping']['CheckBox_buy_4'] = True
        other_detail = (OTHER, *DETAIL[1:])
        other_maximum = (OTHER, *MAXIMUM[1:])
        self.assertIs(self.simulate((TAB,), (TAB, ITEM), ('售', '罄', *DETAIL), (TAB, OTHER), other_detail,
                                    other_maximum, other_maximum, ('获得道具',)), True)
        self.assertEqual(self.actions, [TAB, ITEM, OTHER, '最大', '购买'])

    def test_stuck_frames_time_out_without_repeating_purchase(self):
        for frames, expected in [
            ([(TAB, '售罄')], [TAB]),
            ([(TAB, ITEM), (ITEM, '购买')], [TAB, ITEM]),
            ([(TAB, ITEM), DETAIL, MAXIMUM], [TAB, ITEM, '最大', '购买']),
        ]:
            with self.subTest(frames=frames):
                self.assertIs(self.simulate((TAB,), *frames), False)
                self.assertEqual(self.actions, expected)
                self.logger.error.assert_called_with(f'购买{ITEM}超时，已停止购买')


if __name__ == '__main__':
    unittest.main()
