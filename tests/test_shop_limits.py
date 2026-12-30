"""仅以模拟确认框和画面序列验证商店消费边界，不导入真实窗口。"""

import unittest
from unittest.mock import patch

from app.common.confirmation import ConfirmationInterrupted
from app.modules.shopping.limits import Quote, has_increment, read_limits, read_quote

if __package__:
    from .test_daily_shopping import (
        DETAIL,
        ITEM,
        OTHER,
        TAB,
        FakeStore,
        FrameTimer,
        ShoppingTestCase,
    )
else:
    from test_daily_shopping import (
        DETAIL,
        ITEM,
        OTHER,
        TAB,
        FakeStore,
        FrameTimer,
        ShoppingTestCase,
    )


def detail(quantity=1, unit=100, item=ITEM):
    return item, '购买', '最大', '+', f'购买数量：{quantity}', f'总价：通用银 {quantity * unit}'


def ocr(*labels):
    return [[label, .99, None] for label in labels]


ENTRY = ((TAB,), (TAB, ITEM))
RECEIPT = ('获得道具',)


class QuoteTests(unittest.TestCase):
    def check_quote(self, lines):
        return read_quote(lines, ITEM, {ITEM, OTHER})[0]

    def test_explicit_prices_accept_full_width_numerals_and_strict_grouping(self):
        lines = ocr(ITEM, '购买', '购买数量：２', '单价：通用银 １，５００', '合计：３，０００ 通用银')
        self.assertEqual(self.check_quote(lines), Quote(2, 3000))
        for value in ('0', '0100', '-5', '10.00', '1,00', '1,2345', '1 000', '10万', '100O', '1:00', 'Ⅳ'):
            with self.subTest(value=value):
                self.assertIsNone(self.check_quote(ocr(ITEM, '购买', '数量：1', f'总价 {value} 通用银')))

    def test_total_requires_its_own_currency_even_when_other_prices_are_present(self):
        base = (ITEM, '购买', '数量 1')
        self.assertEqual(self.check_quote(ocr(*base, '总额：100 通用银')), Quote(1, 100))
        for extra in (('总额：100',), ('总额：100', '总价 100 通用银'), ('总额：100 数据金',),
                      ('总额：100 通用银', '总价 100 通用银'), ('总额', '100', '通用银')):
            self.assertIsNone(self.check_quote(ocr(*base, *extra)))

    def test_split_labels_need_adjacent_boxes_on_the_same_line(self):
        lines = ocr(ITEM, '购买', '单价 100 通用银') + [
            ['购买数量', 1, [[10, 30], [90, 50]]], ['2', 1, [[95, 30], [112, 50]]],
            ['总价', 1, [[10, 60], [50, 80]]], ['通用银', 1, [[60, 60], [120, 80]]],
            ['200', 1, [[125, 60], [160, 80]]],
        ]
        self.assertEqual(self.check_quote(lines), Quote(2, 200))
        for box in (None, [[125, 110], [160, 130]], [[525, 60], [560, 80]], [0], [['?', 0], [0, 0]]):
            with self.subTest(box=box):
                lines[-1][-1] = box
                self.assertIsNone(self.check_quote(lines))

    def test_incomplete_or_low_confidence_results_are_not_authorization(self):
        for line in ([], [None, 1, None], ['购买', .6, None], ['购买', float('nan'), None],
                     ['购买', '0.95', None]):
            with self.subTest(line=line):
                self.assertIsNone(self.check_quote(ocr(ITEM, '数量 1', '总价 100 通用银') + [line]))

    def test_plus_must_be_unique_and_beside_the_quantity(self):
        label = ['购买数量 1', 1, [[10, 30], [90, 50]]]
        plus = ['+', 1, [[100, 30], [120, 50]]]
        self.assertTrue(has_increment([label, plus]))
        self.assertFalse(has_increment([label, plus, plus]))
        self.assertFalse(has_increment([label, ['+', 1, [[100, 90], [120, 110]]]]))
        self.assertFalse(has_increment([label, ['+', 1, None]]))


class ShopLimitTests(ShoppingTestCase):
    def setUp(self):
        super().setUp()
        self.limits = self.choices['daily_shop_limits'] = {'budget': 1000, 'quantity': 1, 'maximum': False}

    def test_all_sold_out_is_a_skip_not_an_exit_trigger(self):
        self.assertIsNone(self.simulate(*ENTRY, ('售罄', *DETAIL)))
        self.assertNotIn('购买', self.actions)
        self.assertIn('已售罄', self.task.report_detail)

    def test_conflicting_titles_in_the_background_or_foreground_block_purchase(self):
        for conflict in [('商品名：' + OTHER,), (OTHER + '（限购）',), ('商品名', '未知'),
                         ('优选', '强化套件'), (' 商品名 ： ' + ITEM,), ('优选 强化套件',)]:
            with self.subTest(conflict=conflict):
                self.assertFalse(self.simulate(*ENTRY, DETAIL, (*DETAIL, *conflict), RECEIPT))
                self.assertNotIn('购买', self.actions)

    def test_invalid_or_zero_budget_skips_before_window_access(self):
        self.choices.pop('daily_shop_limits')
        self.assertTrue(self.shop_skip_reason())
        self.assertIsNone(self.simulate())
        for value in [None, '100', [], {}, *({'budget': number} for number in
                      (0, -1, True, False, 1.5, '5000', None, 100_000_000))]:
            with self.subTest(value=value):
                self.choices['daily_shop_limits'] = value
                self.assertTrue(self.has_selected_goods())
                self.assertTrue(self.shop_skip_reason())
                self.assertIsNone(self.simulate())
                self.assertEqual(self.task.report_detail, self.shop_skip_reason())
                self.assertEqual((self.auto.home_calls, self.auto.frame, self.actions), (0, 0, []))

    def test_invalid_quantity_or_implicit_maximum_never_enables_spending(self):
        self.assertEqual(read_limits({'budget': 99_999_999, 'quantity': 99, 'maximum': True})[1], '')
        for name, values in (('quantity', (0, 100, -1, True, 2.0, '3', None)),
                             ('maximum', (1, 0, 'True', 'False', None))):
            for value in values:
                with self.subTest(field=name, value=value):
                    self.choices['daily_shop_limits'] = {'budget': 1000, name: value}
                    self.assertTrue(self.shop_skip_reason())
                    self.assertIsNone(self.simulate())
                    self.assertEqual((self.auto.home_calls, self.actions), (0, []))

    def test_default_quantity_needs_two_matching_frames_and_ignores_maximum(self):
        self.choices['daily_shop_limits'] = {'budget': 100}
        self.assertEqual(self.shop_skip_reason(), '')
        self.assertIs(self.simulate(*ENTRY, detail(), detail(), RECEIPT), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, '购买')])
        self.assertEqual((self.task.spent, self.task.purchased, self.task.pending), (100, 1, 0))
        self.assertIn('100/100 通用银', self.task.report_detail)

    def test_each_increment_requires_a_new_verified_quantity_up_to_the_limit(self):
        self.limits['quantity'] = 3
        self.assertIs(self.simulate(*ENTRY, detail(), detail(), detail(2), detail(3), detail(3), RECEIPT), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '+'), (5, '+'), (7, '购买')])
        self.assertEqual((self.task.spent, self.task.purchased), (300, 3))

    def test_upper_limit_is_reachable_without_repeated_orders(self):
        self.limits.update(quantity=99, budget=9900)
        frames = [detail(number) for number in range(1, 100)]
        with patch.object(FakeStore, 'frame_limit', 103):
            self.assertIs(self.simulate(*ENTRY, *frames, detail(99), RECEIPT), True)
        self.assertEqual((self.actions.count('+'), self.actions.count('购买')), (98, 1))
        self.assertEqual((self.task.spent, self.task.purchased), (9900, 99))

    def test_without_verified_plus_only_the_smaller_confirmed_quantity_is_bought(self):
        self.limits['quantity'] = 5
        self.assertIs(self.simulate(*ENTRY, DETAIL, DETAIL, RECEIPT), True)
        self.assertEqual(self.actions, [TAB, ITEM, '购买'])
        self.assertIn('未确认加号', self.task.report_detail)
        self.assertEqual(self.task.purchased, 1)

    def test_no_blind_extra_increment_when_count_stalls_or_jumps(self):
        self.limits['quantity'] = 5
        for frame in (detail(), detail(3), detail(2, unit=200), None, ('余额不足',)):
            with self.subTest(frame=frame):
                self.assertIs(self.simulate(*ENTRY, detail(), frame), False)
                self.assertEqual(self.actions, [TAB, ITEM, '+'])
                self.assertEqual((self.task.spent, self.task.pending), (0, 0))

    def test_over_cap_and_unverified_price_frames_never_submit(self):
        fields = [('数量 1', '100'), ('数量 1', '总价 100'), ('数量 1', '通用银 100'),
                  ('数量 1', '单价 100 通用银'), ('总价 100 通用银',), ('数量 0', '总价 100 通用银'),
                  ('数量 2', '总价 99 通用银'), ('数量 1', '总价 100 通用银', '单价 300 通用银')]
        for frame in [detail(2), (*detail(2), '单价 100 通用银'), (*detail(), '数量 1'),
                      (*detail(), '总价 100 通用银'), (*detail(), '购买'), (*detail(), '+'),
                      (*detail(), '数据', '金'), (*detail(), '比 特 金'),
                      (*detail(), ITEM), (*detail(), OTHER), (*detail(), '余额 1,000'), (*detail(), '获得道具'),
                      *((ITEM, '最大', '购买', *pair) for pair in fields)]:
            with self.subTest(frame=frame):
                self.assertIs(self.simulate(*ENTRY, frame), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertFalse(self.auto.keys)

    def test_paid_currency_or_ambiguous_price_on_final_frame_always_stops(self):
        for extra in ('数据金', '比特金', '￥6', '充值', '20金币', 'UID: 123456', '需支付 20 通用银'):
            with self.subTest(extra=extra):
                self.assertIs(self.simulate(*ENTRY, detail(), (*detail(), extra)), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertNotIn(extra, self.task.report_detail)
                self.assertNotIn(extra, str(self.logger.mock_calls))
        self.assertIs(self.simulate(*ENTRY, detail(), detail(unit=90)), False)
        self.assertNotIn('购买', self.actions)

    def test_cumulative_budget_reduces_next_count_and_prevents_another_order(self):
        self.choices['home_interface_shopping'].update(CheckBox_buy_4=True, CheckBox_buy_5=True)
        self.limits.update(quantity=2, budget=300)
        other = detail(item=OTHER)
        self.assertIs(self.simulate(*ENTRY, detail(), detail(2), detail(2), RECEIPT,
                                    (TAB, OTHER), other, other, RECEIPT), True)
        self.assertEqual(self.actions, [TAB, ITEM, '+', '购买', OTHER, '购买'])
        self.assertEqual(self.task.spent, 300)
        self.assertIn('本轮预算已用完', self.task.report_detail)

    def test_too_expensive_item_is_skipped_without_resetting_remaining_budget(self):
        self.choices['home_interface_shopping']['CheckBox_buy_4'] = True
        self.limits['budget'] = 150
        self.assertIs(self.simulate(*ENTRY, detail(), detail(), RECEIPT, (TAB, OTHER), detail(item=OTHER)), True)
        self.assertEqual(self.actions, [TAB, ITEM, '购买', OTHER])
        self.assertEqual(self.task.spent, 100)
        self.assertIn('超出剩余预算', self.task.report_detail)

    def test_maximum_permission_does_not_allow_over_budget_or_repriced_items(self):
        self.limits.update(maximum=True, budget=200)
        self.assertIsNone(self.simulate(*ENTRY, detail(), detail(3)))
        self.assertEqual(self.actions, [TAB, ITEM, '最大'])
        self.assertEqual(self.task.spent, 0)
        self.assertIn('超出剩余预算', self.task.report_detail)
        for final in (detail(2, unit=90), (*detail(2), '比特金'), (*detail(2), OTHER), None):
            with self.subTest(final=final):
                self.assertIs(self.simulate(*ENTRY, detail(), detail(2), final), False)
                self.assertEqual(self.actions, [TAB, ITEM, '最大'])
                self.assertEqual(self.task.spent, 0)

    def test_maximum_requires_a_new_quantity_even_if_the_old_price_looks_affordable(self):
        self.limits.update(maximum=True, budget=200)
        self.assertIs(self.simulate(*ENTRY, detail(), detail()), False)
        self.assertEqual(self.actions, [TAB, ITEM, '最大'])
        self.assertIn('最大数量未确认', self.task.report_detail)
        self.assertIs(self.simulate(*ENTRY, detail(), detail(), detail(), detail(2), detail(2), RECEIPT), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '最大'), (7, '购买')])
        self.assertEqual(self.task.spent, 200)

    def test_changed_page_or_interrupted_second_check_cannot_resume_a_submission(self):
        for interrupted in ((TAB, ITEM), ('其他页面',), ('售罄',), None):
            with self.subTest(interrupted=interrupted):
                self.assertIs(self.simulate(*ENTRY, detail(), interrupted, detail(), detail(), RECEIPT), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertEqual(self.task.spent, 0)

    def test_unconfirmed_submission_never_retries_or_starts_next_item(self):
        self.choices['home_interface_shopping']['CheckBox_buy_4'] = True
        for last in (None, detail(), ('未获得道具',), ('余额不足',), ('获得道具', '购买')):
            with self.subTest(last=last):
                self.assertIs(self.simulate(*ENTRY, detail(), detail(), last), False)
                self.assertEqual(self.actions, [TAB, ITEM, '购买'])
                self.assertEqual(self.auto.keys, [])
                self.assertEqual((self.task.spent, self.task.pending), (0, 100))
                self.assertIn('100 通用银结果未确认', self.task.report_detail)

    def test_stop_and_lost_screenshot_propagate_without_recovery_input(self):
        take = FakeStore.take_screenshot

        def stopped(store):
            if store.frame == 4:
                raise RuntimeError('已停止')
            return take(store)

        with patch.object(FakeStore, 'take_screenshot', stopped), self.assertRaisesRegex(RuntimeError, '已停止'):
            self.simulate(*ENTRY, detail(), detail(), RECEIPT)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, '购买')])
        self.assertEqual((self.auto.home_calls, self.auto.keys), (1, []))
        self.assertIn('结果未确认', self.task.report_detail)

    def test_purchase_requires_a_single_clear_button_in_the_actual_click_area(self):
        original = FakeStore.read_text_from_crop
        for button in ([], [['购买', .89, None]], ocr('购买', '购买'), ocr('购买', '消费'), ocr('确认购买')):
            def read(store, button=button, **kwargs):
                if kwargs['crop'] == self.shopping.PURCHASE:
                    return button
                return original(store, **kwargs)
            with self.subTest(button=button), patch.object(FakeStore, 'read_text_from_crop', read):
                self.assertIs(self.simulate(*ENTRY, detail(), detail(), RECEIPT), False)
                self.assertNotIn('购买', self.actions)
                self.assertIn('按钮不明确', self.task.report_detail)
                self.assertEqual(self.task.pending, 0)

    def test_expiry_during_button_ocr_never_submits_or_marks_pending(self):
        original = FakeStore.read_text_from_crop

        def read(store, **kwargs):
            lines = original(store, **kwargs)
            if kwargs['crop'] == self.shopping.PURCHASE:
                reached.return_value = True
            return lines

        for unlimited in (False, True):
            with self.subTest(unlimited=unlimited), patch.object(FrameTimer, 'reached', return_value=False) as reached:
                self.limits['unlimited'] = unlimited
                with patch.object(FakeStore, 'read_text_from_crop', read):
                    self.assertIs(self.simulate(*ENTRY, detail(), detail(), RECEIPT), False)
                self.assertTrue(reached.return_value)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertEqual((self.task.pending, self.task.spent, self.task.purchased), (0, 0, 0))
                self.assertIn('超时', self.task.report_detail)
                self.assertNotIn('结果未确认', self.task.report_detail)

    def test_busy_input_aborts_and_never_retries_or_counts_unsubmitted_cost(self):
        original = FakeStore.click_element

        def click(store, target, *args, **kwargs):
            if target == '购买':
                self.assertEqual(kwargs['action'], 'verified_click')
                self.assertFalse(kwargs['need_ocr'])
                raise ConfirmationInterrupted()
            return original(store, target, *args, **kwargs)

        with patch.object(FakeStore, 'click_element', click), self.assertRaises(ConfirmationInterrupted):
            self.simulate(*ENTRY, detail(), detail(), RECEIPT)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM)])
        self.assertEqual(self.task.pending, 0)
        self.assertIn('本件未提交', self.task.report_detail)

    def test_failed_submission_is_not_retried_on_the_same_or_next_frame(self):
        click = FakeStore.click_element

        def uncertain(store, target, *args, **kwargs):
            result = click(store, target, *args, **kwargs)
            return False if target == '购买' else result

        with patch.object(FakeStore, 'click_element', uncertain):
            self.assertIs(self.simulate(*ENTRY, detail(), detail(), detail(), RECEIPT), False)
        self.assertEqual(self.actions, [TAB, ITEM, '购买'])
        self.assertEqual((self.auto.frame, self.task.pending, self.task.spent), (4, 100, 0))


class UnlimitedBudgetTests(ShoppingTestCase):
    def setUp(self):
        super().setUp()
        self.limits = self.choices['daily_shop_limits'] = {
            'budget': 0, 'quantity': 1, 'maximum': False, 'unlimited': True,
        }

    def test_only_explicit_permission_with_valid_settings_can_lift_budget(self):
        invalid = {
            'unlimited': (0, 1, 1.0, 'True', 'False', None, [], {}),
            'budget': (-1, 100_000_000, True, False, 1.5, '0', None),
            'maximum': (1, 'True', None),
            'quantity': (0, 100, True, '2', None),
        }
        for field, values in invalid.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    limits = dict(self.limits, budget=1000)
                    limits[field] = value
                    self.choices['daily_shop_limits'] = limits
                    self.assertTrue(self.shop_skip_reason())
                    self.assertIsNone(self.simulate())
                    self.assertEqual(self.task.report_detail, self.shop_skip_reason())
                    self.assertEqual((self.auto.home_calls, self.auto.frame, self.actions), (0, 0, []))

    def test_unlimited_requires_all_fields_even_when_defaults_would_be_valid(self):
        for missing in ('budget', 'quantity', 'maximum'):
            with self.subTest(missing=missing):
                settings = dict(self.limits, budget=1000)
                del settings[missing]
                self.choices['daily_shop_limits'] = settings
                limits, reason = read_limits(settings)
                self.assertIsNone(limits)
                self.assertIn('不完整', reason)
                self.assertEqual(self.shop_skip_reason(), reason)
                self.assertIsNone(self.simulate())
                self.assertEqual(self.task.report_detail, reason)
                self.assertEqual((self.auto.home_calls, self.auto.frame, self.actions), (0, 0, []))

    def test_unlimited_does_not_select_goods_or_authorize_extra_quantity(self):
        self.choices['home_interface_shopping']['CheckBox_buy_3'] = False
        self.assertFalse(self.has_selected_goods())
        self.assertIsNone(self.simulate())
        self.assertEqual((self.auto.home_calls, self.auto.frame, self.actions), (0, 0, []))
        self.choices['home_interface_shopping']['CheckBox_buy_3'] = True
        too_many = (*detail(2), '单价 100 通用银')
        self.assertIs(self.simulate(*ENTRY, too_many, too_many, RECEIPT), False)
        self.assertEqual(self.actions, [TAB, ITEM])
        self.assertIn('超过每种数量上限', self.task.report_detail)

    def test_multiple_items_use_quantity_cap_even_above_largest_configurable_budget(self):
        self.choices['home_interface_shopping']['CheckBox_buy_4'] = True
        self.limits['quantity'] = 2
        first, second = detail(2, 30_000_000), detail(2, 25_000_000, OTHER)
        self.assertEqual(self.shop_skip_reason(), '')
        self.assertIs(self.simulate(
            *ENTRY, detail(1, 30_000_000), first, first, RECEIPT,
            (TAB, OTHER), detail(1, 25_000_000, OTHER), second, second, RECEIPT,
        ), True)
        self.assertEqual(self.actions, [TAB, ITEM, '+', '购买', OTHER, '+', '购买'])
        self.assertEqual((self.task.spent, self.task.purchased, self.task.pending), (110_000_000, 4, 0))
        self.assertIn('已确认 4 件，110000000 通用银', self.task.report_detail)
        self.assertIn('不设预算，每种最多 2 件', self.task.report_detail)
        self.assertNotIn('预算已用完', self.task.report_detail)

    def test_restoring_budget_reuses_original_value_and_does_not_change_maximum(self):
        self.limits.update(budget=50, maximum=True)
        self.assertIs(self.simulate(*ENTRY, detail(), detail(3), detail(3), RECEIPT), True)
        self.assertEqual(self.actions, [TAB, ITEM, '最大', '购买'])
        self.assertIn('300 通用银（不设预算，按最大数量）', self.task.report_detail)
        self.assertEqual(self.limits['budget'], 50)
        self.limits['unlimited'] = False
        self.assertIsNone(self.simulate(*ENTRY, detail()))
        self.assertEqual(self.actions, [TAB, ITEM])
        self.assertEqual(self.auto.keys, ['esc'])
        self.assertTrue(self.task.limits.maximum)
        self.assertIn('0/50 通用银', self.task.report_detail)
        self.assertNotIn('不设预算', self.task.report_detail)
        self.limits['budget'] = 0
        self.assertTrue(self.shop_skip_reason())
        self.assertIsNone(self.simulate())
        self.assertEqual(self.auto.home_calls, 0)

    def test_unlimited_maximum_still_requires_a_verified_increase(self):
        self.limits['maximum'] = True
        self.assertIs(self.simulate(*ENTRY, detail(), detail()), False)
        self.assertEqual(self.actions, [TAB, ITEM, '最大'])
        self.assertIn('最大数量未确认', self.task.report_detail)
        for frame in (detail(3, unit=101), (*detail(3), '比特金'), (*detail(3), OTHER), None):
            with self.subTest(frame=frame):
                self.assertIs(self.simulate(*ENTRY, detail(), detail(3), frame), False)
                self.assertEqual(self.actions, [TAB, ITEM, '最大'])
                self.assertEqual((self.task.spent, self.task.pending), (0, 0))

    def test_unlimited_rejects_wrong_currency_price_product_and_lost_pages(self):
        for invalid in ((*detail(), '数据金'), (*detail(), '充值'), detail(unit=90),
                        detail(item=OTHER), (ITEM, '购买', '数量 1', '总价 100'),
                        (TAB, ITEM), ('余额不足',), None):
            with self.subTest(invalid=invalid):
                self.assertIs(self.simulate(*ENTRY, detail(), invalid, detail(), RECEIPT), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertEqual((self.task.spent, self.task.pending), (0, 0))

    def test_unconfirmed_second_order_separates_spent_from_pending_and_stops(self):
        self.choices['home_interface_shopping'].update(CheckBox_buy_4=True, CheckBox_buy_5=True)
        second = detail(item=OTHER, unit=200)
        for last in (None, second, ('余额不足',)):
            with self.subTest(last=last):
                self.assertIs(self.simulate(*ENTRY, detail(), detail(), RECEIPT,
                                            (TAB, OTHER), second, second, last), False)
                self.assertEqual(self.actions, [TAB, ITEM, '购买', OTHER, '购买'])
                self.assertEqual((self.task.spent, self.task.pending, self.task.purchased), (100, 200, 1))
                self.assertIn('已确认 1 件，100 通用银（不设预算', self.task.report_detail)
                self.assertIn('另有 200 通用银结果未确认', self.task.report_detail)

    def test_stop_after_unlimited_submission_keeps_pending_without_more_input(self):
        take = FakeStore.take_screenshot

        def stop_before_receipt(store):
            if store.frame == 4:
                raise RuntimeError('已停止')
            return take(store)

        with patch.object(FakeStore, 'take_screenshot', stop_before_receipt), self.assertRaisesRegex(RuntimeError, '已停止'):
            self.simulate(*ENTRY, detail(), detail(), RECEIPT)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, '购买')])
        self.assertEqual((self.auto.home_calls, self.auto.keys), (1, []))
        self.assertIn('不设预算', self.task.report_detail)
        self.assertIn('100 通用银结果未确认', self.task.report_detail)


if __name__ == '__main__':
    unittest.main()
