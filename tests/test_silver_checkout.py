"""模拟常规物资币标订单从选品到回执的逐帧流程，不连接游戏。"""

from types import SimpleNamespace
from unittest.mock import Mock, patch

from app.common.confirmation import InputChanged, StaleInput, raw_text_required
from app.modules.get_reward import task_receipt
from app.modules.shopping.silver_order import SilverOrder

if __package__:
    from .test_daily_shopping import (
        DETAIL,
        ITEM,
        MAXIMUM,
        TAB,
        FakeStore,
        ShoppingTestCase,
    )
else:
    from test_daily_shopping import (
        DETAIL,
        ITEM,
        MAXIMUM,
        TAB,
        FakeStore,
        ShoppingTestCase,
    )

ONE = SilverOrder(1, 100, 3, 5)
TWO = SilverOrder(2, 200, 3, 5)
FULL = SilverOrder(3, 300, 3, 5)
LAST = SilverOrder(1, 100, 1, 5)
PANEL = (ITEM, '购买', '最大', '限购', '总额')
RECEIPT = ('获得道具',)
CLOSE = task_receipt.CLOSE_TEXT
PLUS = (1759, 854)


class SilverCheckoutTests(ShoppingTestCase):
    def checkout(self, *orders, after=RECEIPT, changed_at=None, plus=PLUS, sent=True, restored=True):
        # 传入 DETAIL 或 MAXIMUM 表示退回可独立通过的旧文字模式，不能混用两种核验结果。
        frames = [order if order in (DETAIL, MAXIMUM) else PANEL for order in orders]
        self.reads = []
        capture = FakeStore.take_screenshot

        def take(store):
            frame = capture(store)
            store.first_screenshot = store.frame
            if store.frame == changed_at:
                store._input_at_capture += 1
            return frame

        def icons(frame):
            return frames[min(frame - 3, len(frames) - 1)] == PANEL

        def read(auto, item, product_names, expected_unit):
            self.assertTrue(raw_text_required.get())
            self.assertEqual(item, ITEM)
            self.assertIn(item, product_names)
            self.reads.append((auto.frame, expected_unit))
            order = orders[min(auto.frame - 3, len(orders) - 1)]
            if order is None:
                return None, '右侧订单无法确认'
            self.assertIsInstance(order, SilverOrder)
            if expected_unit is not None and order.unit != expected_unit:
                return None, '单价变化'
            return order, ''

        def increment(store, point, *, action, deadline):
            self.assertEqual((point, action), (PLUS, 'verified_click'))
            self.assertTrue(deadline)
            store.clicks.append((store.frame, '+'))
            return sent

        def view(store):
            return (task_receipt.ReceiptView.READY if store.labels == RECEIPT
                    else task_receipt.ReceiptView.ABSENT)

        def close(store, name, *args, **kwargs):
            if name != CLOSE:
                return click(store, name, *args, **kwargs)
            self.assertTrue(raw_text_required.get())
            self.assertEqual(store.labels, RECEIPT)
            self.assertEqual(kwargs['action'], 'verified_click')
            self.assertFalse(kwargs['need_ocr'])
            store.clicks.append((store.frame, name))
            return True

        click = FakeStore.click_element
        clock = SimpleNamespace(monotonic=Mock(side_effect=range(1, 201)))
        tail = (after, after, (TAB,)) if after == RECEIPT and restored else (after,)
        hooks = {'silver_icons': icons, 'read_silver_order': read, 'increment_center': lambda frame: plus}
        with patch.dict(self.shopping.buy.__globals__, hooks), patch.object(FakeStore, 'take_screenshot', take), \
                patch.object(task_receipt, 'read_receipt', view), patch.object(task_receipt, 'time', clock), \
                patch.object(FakeStore, 'click_element', close), \
                patch.object(FakeStore, 'click_element_with_pos', increment, create=True):
            return self.simulate((TAB,), (TAB, ITEM), *frames, *tail)

    def test_maximum_waits_for_two_matching_frames_and_records_only_the_receipt(self):
        self.assertIs(self.checkout(ONE, FULL, FULL), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '最大'), (5, '购买'), (7, CLOSE)])
        self.assertEqual(self.reads, [(3, None), (4, 100), (5, 100)])
        self.assertEqual((self.task.purchased, self.task.spent, self.task.pending), (3, 300, 0))
        self.assertEqual(self.auto.keys, [])
        self.assertFalse(self.task.halt_queue)

    def test_persistent_popup_blocks_new_orders_and_recovery(self):
        self.assertFalse(self.checkout(ONE, FULL, FULL, restored=False))
        self.assertTrue(self.task.halt_queue)
        self.assertEqual(self.actions, [TAB, ITEM, '最大', '购买', CLOSE])
        self.assertEqual((self.task.pending, self.task.spent), (300, 0))
        self.assertEqual(self.auto.keys, [])

    def test_last_available_item_needs_two_frames_without_clicking_maximum(self):
        self.assertIs(self.checkout(LAST, LAST), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, '购买'), (6, CLOSE)])
        self.assertEqual(self.reads, [(3, None), (4, 100)])
        self.assertEqual((self.task.purchased, self.task.spent), (1, 100))

    def test_single_purchase_does_not_expand_to_available_stock(self):
        self.choices['daily_shop_limits']['maximum'] = False
        self.assertIs(self.checkout(ONE, ONE), True)
        self.assertEqual(self.actions, [TAB, ITEM, '购买', CLOSE])
        self.assertEqual((self.task.purchased, self.task.spent), (1, 100))

    def test_increment_only_to_requested_quantity_and_verify_on_a_fresh_frame(self):
        self.choices['daily_shop_limits'].update(maximum=False, quantity=2)
        self.assertIs(self.checkout(ONE, TWO, TWO), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '+'), (5, '购买'), (7, CLOSE)])
        self.assertEqual((self.task.purchased, self.task.spent), (2, 200))

    def test_unreadable_plus_allows_only_the_already_confirmed_quantity(self):
        self.choices['daily_shop_limits'].update(maximum=False, quantity=3)
        self.assertIs(self.checkout(ONE, ONE, plus=None), True)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (4, '购买'), (6, CLOSE)])
        self.assertEqual((self.task.purchased, self.task.spent), (1, 100))

    def test_increment_stops_at_available_stock_or_remaining_budget(self):
        for quote, budget in ((LAST, 1000), (ONE, 199)):
            with self.subTest(quote=quote, budget=budget):
                self.choices['daily_shop_limits'].update(maximum=False, quantity=3, budget=budget)
                self.assertIs(self.checkout(quote, quote), True)
                self.assertEqual(self.actions, [TAB, ITEM, '购买', CLOSE])
                self.assertEqual((self.task.purchased, self.task.spent), (1, 100))

    def test_failed_increment_or_quantity_jump_never_submits_or_retries(self):
        self.choices['daily_shop_limits'].update(maximum=False, quantity=3)
        for sent, next_order in ((False, TWO), (True, FULL), (True, None), (True, ONE)):
            with self.subTest(sent=sent, next_order=next_order):
                self.assertIs(self.checkout(ONE, next_order, sent=sent, after=PANEL), False)
                self.assertEqual(self.actions, [TAB, ITEM, '+'])
                self.assertEqual((self.task.purchased, self.task.spent, self.task.pending), (0, 0, 0))

    def test_initial_quantity_must_be_one_even_with_unlimited_maximum(self):
        self.choices['daily_shop_limits']['unlimited'] = True
        self.assertIs(self.checkout(FULL, FULL, FULL), False)
        self.assertEqual(self.actions, [TAB, ITEM])
        self.assertEqual((self.task.pending, self.task.spent), (0, 0))

    def test_partial_maximum_or_changed_stock_cannot_authorize_purchase(self):
        for changed in (TWO, SilverOrder(2, 200, 2, 5), SilverOrder(3, 300, 3, 6)):
            with self.subTest(changed=changed):
                self.assertIs(self.checkout(ONE, changed, changed), False)
                self.assertEqual(self.actions, [TAB, ITEM, '最大'])
                self.assertEqual((self.task.pending, self.task.spent), (0, 0))

    def test_repriced_or_uncertain_order_never_submits_even_without_budget(self):
        self.choices['daily_shop_limits']['unlimited'] = True
        repriced = SilverOrder(3, 270, 3, 5)
        for quotes in ((ONE, repriced, repriced), (ONE, FULL, repriced), (ONE, FULL, None),
                       (ONE, FULL, SilverOrder(3, 300, 3, 6)), (ONE, FULL)):
            with self.subTest(quotes=quotes):
                self.assertIs(self.checkout(*quotes), False)
                self.assertEqual(self.actions, [TAB, ITEM, '最大'])
                self.assertEqual(self.task.pending, 0)

    def test_maximum_respects_budget_and_skips_the_whole_order(self):
        self.choices['daily_shop_limits']['budget'] = 299
        self.assertIsNone(self.checkout(ONE, FULL, FULL))
        self.assertNotIn('购买', self.actions)
        self.assertIn('超出剩余预算', self.task.report_detail)
        self.assertEqual((self.task.pending, self.task.spent, self.task.purchased), (0, 0, 0))

    def test_layout_change_between_text_and_icon_orders_is_not_a_fallback(self):
        self.choices['daily_shop_limits']['maximum'] = False
        for quotes in ((ONE, DETAIL, DETAIL), (DETAIL, ONE, ONE)):
            with self.subTest(quotes=quotes):
                self.assertIs(self.checkout(*quotes), False)
                self.assertEqual(self.actions, [TAB, ITEM])
                self.assertEqual(self.task.pending, 0)
        self.choices['daily_shop_limits']['maximum'] = True
        self.assertIs(self.checkout(ONE, MAXIMUM, MAXIMUM), False)
        self.assertEqual(self.actions, [TAB, ITEM, '最大'])

    def test_activity_between_maximum_quotes_stops_without_commit(self):
        with self.assertRaises(InputChanged):
            self.checkout(ONE, FULL, FULL, changed_at=5)
        self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '最大')])
        self.assertEqual((self.task.pending, self.task.spent), (0, 0))

    def test_activity_after_submission_cannot_confirm_or_retry_the_order(self):
        with self.assertRaises(InputChanged):
            self.checkout(ONE, FULL, FULL, changed_at=6)
        self.assertEqual(self.auto.clicks[-1], (5, '购买'))
        self.assertEqual(self.auto.keys, [])
        self.assertEqual((self.task.pending, self.task.spent), (300, 0))
        self.assertFalse(self.checkout(ONE, FULL, FULL, after=RECEIPT * 2))
        self.assertEqual(self.actions.count('购买'), 1)
        self.assertEqual(self.auto.keys, [])
        self.assertEqual((self.task.pending, self.task.spent), (300, 0))

    def test_interrupted_maximum_rechecks_single_order_and_never_accepts_an_edit(self):
        click = FakeStore.click_element

        def move(store, target, *args, **kwargs):
            if target == TAB:
                store.input_handler.navigation_context.return_value = (23, (10, 15))
            if target == '最大' and store.frame == 3:
                store.input_handler.navigation_context.return_value = (23, (45, 60))
                store._input_at_capture += 1
                raise StaleInput()
            return click(store, target, *args, **kwargs)

        with patch.object(FakeStore, 'click_element', move), \
                patch('app.common.confirmation.wait_for_idle', return_value=43):
            self.assertTrue(self.checkout(ONE, ONE, FULL, FULL))
            self.assertEqual(self.auto.clicks[-3:], [(4, '最大'), (6, '购买'), (8, CLOSE)])
            self.assertFalse(self.checkout(ONE, TWO, FULL, FULL))
            self.assertEqual(self.actions, [TAB, ITEM])

    def test_motion_before_press_requires_two_new_frames_and_retains_price_guard(self):
        click = FakeStore.click_element

        def move_before_press(store, target, *args, **kwargs):
            if target == TAB:
                store.input_handler.navigation_context.return_value = (23, (10, 15))
            if target == '购买' and store.frame == 5:
                store.input_handler.navigation_context.return_value = (23, (45, 60))
                store._input_at_capture += 1
                raise StaleInput()
            return click(store, target, *args, **kwargs)

        with patch.object(FakeStore, 'click_element', move_before_press), \
                patch('app.common.confirmation.wait_for_idle', return_value=43):
            self.assertIs(self.checkout(ONE, FULL, FULL, FULL, FULL), True)
            self.assertEqual(self.auto.clicks, [(1, TAB), (2, ITEM), (3, '最大'), (7, '购买'), (9, CLOSE)])
            self.assertEqual(self.reads[-2:], [(6, 100), (7, 100)])
            self.assertEqual((self.task.purchased, self.task.spent, self.task.pending), (3, 300, 0))
            repriced = SilverOrder(3, 270, 3, 5)
            self.assertIs(self.checkout(ONE, FULL, FULL, repriced, repriced), False)
            self.assertEqual(self.actions, [TAB, ITEM, '最大'])
            self.assertEqual((self.task.purchased, self.task.spent, self.task.pending), (0, 0, 0))

    def test_missing_or_ambiguous_receipt_never_retries_or_advances(self):
        self.choices['home_interface_shopping']['CheckBox_buy_4'] = True
        for after in (None, PANEL, ('获得道具', '购买'), ('未获得道具',)):
            with self.subTest(after=after):
                self.assertIs(self.checkout(ONE, FULL, FULL, after=after), False)
                self.assertEqual(self.actions, [TAB, ITEM, '最大', '购买'])
                self.assertEqual((self.task.pending, self.task.spent, self.task.purchased), (300, 0, 0))
                self.assertIn('300 通用银结果未确认', self.task.report_detail)
                self.assertEqual(self.auto.keys, [])
