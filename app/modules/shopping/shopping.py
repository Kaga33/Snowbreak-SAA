import re
import time

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    DeliveryUncertain,
    InputChanged,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    unique_button,
)
from app.common.screen_labels import crop, screen_labels
from app.modules.automation.timer import Timer
from app.modules.get_reward.task_receipt import CLOSE_AREA, CLOSE_TEXT, TaskReceipt
from app.modules.shopping.limits import (
    has_increment,
    read_limits,
    read_quote,
    read_total_row,
)
from app.modules.shopping.silver_icon import silver_icons
from app.modules.shopping.silver_order import increment_center, read_silver_order

# 只保留可购买的子项，不把角色、武器分组标题作为商品。
GOODS = {
    'home_interface_shopping_person': {
        'item_person_1': '肴',
        'item_person_2': '安卡希雅',
        'item_person_3': '里芙',
        'item_person_4': '辰星',
        'item_person_5': '茉莉安',
        'item_person_6': '芬妮',
        'item_person_7': '芙提雅',
        'item_person_8': '瑟瑞斯',
        'item_person_9': '琴诺',
        'item_person_10': '猫汐尔',
        'item_person_11': '晴',
        'item_person_12': '恩雅',
        'item_person_13': '妮塔',
    },
    'home_interface_shopping_weapon': {
        'item_weapon_1': '彩虹打火机',
        'item_weapon_2': '草莓蛋糕',
        'item_weapon_3': '深海呼唤',
    },
    'home_interface_shopping': {
        'CheckBox_buy_3': '通用强化套件',
        'CheckBox_buy_4': '优选强化套件',
        'CheckBox_buy_5': '精致强化套件',
        'CheckBox_buy_6': '新手战斗记录',
        'CheckBox_buy_7': '普通战斗记录',
        'CheckBox_buy_8': '优秀战斗记录',
        'CheckBox_buy_9': '初级职级认证',
        'CheckBox_buy_10': '中级职级认证',
        'CheckBox_buy_11': '高级职级认证',
        'CheckBox_buy_12': '合成颗粒',
        'CheckBox_buy_13': '芳烃塑料',
        'CheckBox_buy_14': '单极纤维',
        'CheckBox_buy_15': '光纤轴突',
    },
}
PRODUCT_NAMES = frozenset(name for group in GOODS.values() for name in group.values())
PC_GRID = (320, 200, 1710, 990)


def _sold_card(auto, item):
    """只依据同一张商品卡的品名、售罄章及零库存跳过，不能拿邻格的状态作判断。"""
    rows = auto.read_text_from_crop(crop=crop(PC_GRID), is_log=False)
    labels = screen_labels(auto, rows, PC_GRID)
    names = [(x, y) for name, conf, x, y in labels if name == item and .9 <= conf <= 1]
    if len(names) != 1:
        return False
    x, y = names[0]
    status = [(name, conf) for name, conf, cx, cy in labels if abs(cx-x) <= 55 and abs(cy-y+91) <= 20]
    quota = [(name, conf) for name, conf, cx, cy in labels if abs(cx-x-70) <= 45 and abs(cy-y+199) <= 18]
    return (len(status) == 1 and status[0][0] == '售罄' and .9 <= status[0][1] <= 1
            and len(quota) == 1 and re.fullmatch(r"限购[：:]0/[1-9]\d{0,3}", quota[0][0]) is not None
            and .9 <= quota[0][1] <= 1)


def has_selected_goods():
    """排队前即可检查勾选项，无需初始化自动化窗口。"""
    return bool(ShoppingModule.collect_item())


def shop_skip_reason() -> str:
    """仅检查限额，选品由 has_selected_goods 单独核对。"""
    return read_limits(config.toDict().get('daily_shop_limits'))[1]


class ShoppingModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.report_detail = ''
        self.halt_queue = False
        # 交易页可能含余额及账户信息，不在调试日志中输出原始 OCR。
        self.is_log = False
        self.scroll_fallback_points = [
            (960, 540),
            (1552, 537),
            (520, 540),
        ]
        self.scroll_point_index = 0

    # 沿用原有识别范围。选中商品后还要在新的画面上核对品名和操作按钮。
    STORE_TAB = (89 / 1920, 140 / 1080, 220 / 1920, 191 / 1080)
    STORE_ENTRY = (1759 / 1920, 1002 / 1080, 1843 / 1920, 1050 / 1080)
    ITEMS = (302 / 1920, 194 / 1080, 1, 1)
    SOLD_OUT = (850 / 1920, 500 / 1080, 1070 / 1920, 900 / 1080)
    INSUFFICIENT = (866 / 1920, 513 / 1080, 1048 / 1920, 880 / 1080)
    MAXIMUM = (1713 / 1920, 822 / 1080, 1, 895 / 1080)
    QUANTITY_ROW = (ITEMS[0], MAXIMUM[1], MAXIMUM[0], MAXIMUM[3])
    PURCHASE = (1740 / 1920, 993 / 1080, 1828 / 1920, 1038 / 1080)
    RECEIPT = (824 / 1920, 0, 1089 / 1920, 129 / 1080)
    PC_DETAIL = (1260, 42, 1920, 1080)
    PC_TOTAL = (1280, 904, 1915, 976)

    def _check_sidebar(self, item, lines, expected_unit):
        """侧栏覆盖在列表上。不得借用背景品名、数量、余额或报价。"""
        rows = self.auto.read_text_from_crop(crop=crop(self.PC_TOTAL), is_log=False)

        def text(lines):
            return "".join("".join(row[0].split()) for row in lines or ()
                           if isinstance(row, (list, tuple)) and row and isinstance(row[0], str))

        # 先读原文判断是否有侧栏。坏框不能使已经看见的总额标志消失。
        price = text(rows)
        wide = text(lines)
        if "总额" not in price and "总额" not in wide and not ("限购" in wide and "最大" in wide):
            return None, ""
        if "通用银" not in price:
            return None, "详情的总额行未读到“通用银”，未提交"
        labels = screen_labels(self.auto, rows, self.PC_TOTAL)
        amount = read_total_row(rows) if labels else None
        if not amount or not all(1440 <= x <= 1840 and abs(y - 938) <= 16 for _, _, x, y in labels):
            return None, "详情总额行不明确，未提交"
        body = self.auto.read_text_from_crop(crop=crop(self.PC_DETAIL), is_log=False)
        panel = screen_labels(self.auto, body, self.PC_DETAIL)
        if not any(name == item and abs(x - 1605) <= 135 and 60 <= y <= 135 for name, _, x, y in panel):
            return None, "未确认右侧详情的商品标题，未提交"
        if not any(name.startswith(("购买数量", "数量")) and 810 <= y <= 887 for name, _, _, y in panel):
            return None, "未确认右侧详情的购买数量，未提交"
        if not any(name.startswith("总额") and abs(y - 938) <= 16 for name, _, _, y in panel):
            return None, "未确认右侧详情的总额，未提交"
        quote, reason = read_quote(body, item, PRODUCT_NAMES, expected_unit)
        if reason or quote.total != amount:
            return None, "右侧详情与总额行不一致，未提交"
        return quote, ""

    @raw_ocr()
    def run(self):
        data = config.toDict()
        self.spent = self.pending = self.purchased = 0
        self.halt_queue = False
        self.notes = []
        self.limits, self.report_detail = read_limits(data.get('daily_shop_limits'))
        items = self.collect_item(data)
        if not items:
            self.report_detail = '没有勾选商品，已跳过商店'
        if self.report_detail:
            self.logger.info(self.report_detail)
            return None

        self._report('商店购买前未确认主页')
        if self.auto.back_to_home() is False:
            return False
        self._report('未能打开常规物资')
        if not self.open_store():
            return False
        for item in items:
            if self.limits.remaining(self.spent) == 0:
                self.notes.append('本轮预算已用完，跳过剩余商品')
                break
            self._report(f'{item}检查中断')
            if not self.buy(item):
                return False
        self._report('返回主页未确认')
        if self.auto.back_to_home() is False:
            return False
        self._report()
        # 全部缺货、未找到或超出预算均为主动跳过，不能触发完成后退出。
        return True if self.purchased else None

    def _report(self, reason=''):
        if self.limits.unlimited:
            quantity = '按最大数量' if self.limits.maximum else f'每种最多 {self.limits.quantity} 件'
            cost = f'{self.spent} 通用银（不设预算，{quantity}）'
        else:
            cost = f'{self.spent}/{self.limits.budget} 通用银'
        parts = [f'已确认 {self.purchased} 件，{cost}']
        if self.pending:
            parts.append(f'另有 {self.pending} 通用银结果未确认，请核对')
        if reason:
            parts.append(reason)
        if self.notes:
            parts.extend(self.notes[:2])
            if len(self.notes) > 2:
                parts.append(f'另有 {len(self.notes) - 2} 项提示')
        self.report_detail = '，'.join(parts)

    def _fail(self, reason):
        self._report(reason)
        self.logger.error(reason)
        return False

    def _skip(self, reason):
        self.notes.append(reason)
        self.logger.info(reason)
        return True

    @staticmethod
    def collect_item(data=None):
        if data is None:
            data = config.toDict()
        result = []
        for group, names in GOODS.items():
            choices = data.get(group, {})
            if not isinstance(choices, dict):
                continue
            for key, checked in choices.items():
                if checked is True and key in names:
                    result.append(names[key])
        return result

    def open_store(self):
        timeout = Timer(10).start()
        deadline = time.monotonic() + 10
        navigation = NavigationCheck(self.auto)
        opened = False
        while not timeout.reached():
            if self.auto.take_screenshot() is None:
                return self._fail('打开商店时截图失败')
            try:
                navigation.check_frame()
                if self.auto.click_element('常规物资', 'text', crop=self.STORE_TAB, include=False, is_log=False,
                                           action='verified_click', deadline=deadline):
                    time.sleep(0.5)
                    return True
                if not opened:
                    opened = self.auto.click_element('商店', 'text', crop=self.STORE_ENTRY, include=False, is_log=False,
                                                     action='verified_click', deadline=deadline)
                    if opened:
                        navigation.sent()
            except StaleInput:
                if not navigation.discard_stale():
                    raise
                self.logger.info("商店入口输入时间变化，已丢弃旧画面，重新识别")
            time.sleep(0.2)
        return self._fail('打开商店超时')

    def _adjust_quantity(self, icons, lines, deadline):
        """仅返回已发送的操作名。加号未识别时保留当前件数。"""
        if self.limits.maximum:
            sent = self.auto.click_element('最大', 'text', crop=self.MAXIMUM, include=False, is_log=False,
                                           action='verified_click', deadline=deadline)
            return 'maximum' if sent else False
        if icons:
            plus = increment_center(self.auto.first_screenshot)
            if not plus:
                return None
            sent = self.auto.click_element_with_pos(plus, action='verified_click', deadline=deadline)
        else:
            if not has_increment(lines) or not self.auto.find_element(
                    '+', 'text', crop=self.QUANTITY_ROW, include=False, is_log=False):
                return None
            sent = self.auto.click_element('+', 'text', crop=self.QUANTITY_ROW, include=False,
                                           is_log=False, action='verified_click', deadline=deadline)
        return 'increase' if sent else False

    def buy(self, item):
        """每件商品独立计时。每帧只执行一步，提交后不重复点击购买。"""
        timeout = Timer(30).start()
        deadline = time.monotonic() + 30
        stage = 'select'
        scrolls = missing_tab = 0
        navigation = NavigationCheck(self.auto)
        remaining = self.limits.remaining(self.spent)
        previous = candidate = candidate_stamp = None
        layout = None
        popup = TaskReceipt()
        while not timeout.reached():
            if self.auto.take_screenshot() is None:
                return self._fail(f'购买{item}时截图失败')

            if self.auto.find_element('不足', 'text', crop=self.INSUFFICIENT, is_log=self.is_log):
                return self._fail('余额不足，已停止购买')
            purchase_visible = self.auto.find_element('购买', 'text', crop=self.PURCHASE,
                                                      include=False, is_log=self.is_log)
            receipt = self.auto.find_element('获得道具', 'text', crop=self.RECEIPT,
                                             include=False, is_log=self.is_log)
            if stage == 'result':
                # 提交后即使光标移动，也不能丢弃这笔待确认订单后再买一遍。
                navigation.check_frame()
                if layout == 'icons':
                    # PC 道具动画期间 Esc 可能返回大厅或被忽略。只关闭本次完整回执，
                    # 再看到商店列表才能记账和检查下一件商品。
                    if popup.sent:
                        if (not receipt and not purchase_visible
                                and not self.auto.find_element(CLOSE_TEXT, 'text', crop=crop(CLOSE_AREA), is_log=False)
                                and self.auto.find_element('常规物资', 'text', include=False, crop=self.STORE_TAB,
                                                           is_log=False)):
                            self._record_order(candidate)
                            return True
                    elif not purchase_visible:
                        if receipt and not unique_button(self.auto.read_text_from_crop(
                                crop=self.RECEIPT, is_log=False), '获得道具'):
                            return self._fail('购买回执不明确，已停止购买')
                        popup.update(self.auto, deadline)
                        if popup.sent:
                            navigation.sent()
                    time.sleep(.25)
                    continue
                if receipt and not purchase_visible:
                    title = self.auto.read_text_from_crop(crop=self.RECEIPT, is_log=False)
                    if not unique_button(title, '获得道具'):
                        return self._fail('购买回执不明确，已停止购买')
                    navigation.check_frame()
                    if not self.auto.verified_escape(deadline):
                        return self._fail('购买回执关闭未确认，已停止购买')
                    self._record_order(candidate)
                    time.sleep(0.3)
                    return True
                time.sleep(0.2)
                continue
            if receipt:
                return self._fail('出现非本次购买的回执，已停止购买')
            # 原界面动画可能将“售罄”分成两个识别框。
            if stage != 'select' and self.auto.find_element(['售', '罄'], 'text', crop=self.SOLD_OUT, is_log=self.is_log):
                if stage == 'detail':
                    return self._skip(f'{item}已售罄，跳过')
                return self._fail(f'{item}核对时出现售罄提示，已停止购买')

            if stage == 'select':
                if purchase_visible:
                    return self._fail('未确认常规物资列表，已停止购买')
                try:
                    navigation.check_frame()
                    if not self.auto.find_element('常规物资', 'text', crop=self.STORE_TAB, include=False, is_log=False):
                        missing_tab += 1
                        if missing_tab >= 5:
                            return self._fail('未确认常规物资列表，已停止购买')
                        time.sleep(.3)
                        continue
                    missing_tab = 0
                    if _sold_card(self.auto, item):
                        return self._skip(f'{item}限购剩余为零，已售罄')
                    if self.auto.find_element(['售', '罄'], 'text', crop=self.SOLD_OUT, is_log=False):
                        time.sleep(.2)
                        continue
                    if self.auto.click_element(item, 'text', crop=self.ITEMS, include=False, is_log=False,
                                               action='verified_click', deadline=deadline):
                        navigation.sent()
                        stage = 'detail'
                        time.sleep(0.3)
                        continue
                    if scrolls == 3:
                        return self._skip(f'商店未找到{item}，跳过')
                    if not self.scroll_once(deadline):
                        return self._fail('商店滚动失败，已停止购买')
                    navigation.sent()
                    scrolls += 1
                except StaleInput:
                    if not navigation.discard_stale():
                        raise
                    self.logger.info("常规物资列表已丢弃过时画面，重新识别")
                time.sleep(0.2)
                continue

            if not purchase_visible or (
                stage == 'detail' and self.limits.maximum and
                not self.auto.find_element('最大', 'text', crop=self.MAXIMUM, include=False, is_log=self.is_log)
            ):
                if previous or candidate:
                    return self._fail(f'{item}购买界面已变化，已停止购买')
                time.sleep(0.2)
                continue

            # 仅在未提交、仍是同一前台且确有位移时重新取帧。旧报价仅用于阻止改价。
            try:
                navigation.check_frame()
            except StaleInput:
                if not navigation.discard_stale(motion_only=True):
                    self._report('核价期间键鼠状态变化，本件未提交')
                    raise
                candidate_stamp = None
                continue
            stamp = self.auto._input_at_capture
            baseline = candidate or previous
            unit = baseline.unit if baseline else None
            frame = getattr(self.auto, 'first_screenshot', None)
            lines = None
            icons = silver_icons(frame)
            if layout is not None and (layout == 'icons') != icons:
                return self._fail(f'{item}核价时详情布局发生变化，已停止购买')
            if icons:
                layout = 'icons'
                quote, reason = read_silver_order(self.auto, item, PRODUCT_NAMES, unit)
                if reason:
                    return self._fail(f'{item}{reason}，已停止购买')
                if baseline is None and quote.quantity != 1:
                    return self._fail(f'{item}初始数量不是一件，已停止购买')
                if baseline and (quote.available != baseline.available or quote.limit != baseline.limit):
                    return self._fail(f'{item}限购数量变化，已停止购买')
            else:
                lines = self.auto.read_text_from_crop(crop=self.ITEMS, is_log=False)
                panel, reason = self._check_sidebar(item, lines, unit)
                if reason:
                    return self._fail(f'{item}{reason}，已停止购买')
                current_layout = 'sidebar' if panel is not None else 'dialog'
                if layout is not None and layout != current_layout:
                    return self._fail(f'{item}核价时详情布局发生变化，已停止购买')
                layout = current_layout
                quote, reason = read_quote(lines, item, PRODUCT_NAMES, unit)
                if reason:
                    return self._fail(f'{item}{reason}，已停止购买')
                if panel is not None and panel != quote:
                    return self._fail(f'{item}右侧详情和整页报价冲突，已停止购买')
            if (candidate and quote != candidate) or (stage == 'detail' and previous and quote != previous):
                return self._fail(f'{item}数量或金额变化，已停止购买')
            if timeout.reached():
                break
            if stage in ('increase', 'maximum'):
                # 动画中的首帧可能仍是点击前的金额。数量未改变时不能拿旧金额授权新订单。
                if quote.quantity == previous.quantity:
                    time.sleep(0.2)
                    continue
                if quote.quantity < previous.quantity:
                    return self._fail(f'{item}数量意外减少，已停止购买')
                if stage == 'increase' and quote.quantity != previous.quantity + 1:
                    return self._fail(f'{item}加购数量异常，已停止购买')
                if stage == 'maximum' and icons and quote.quantity != quote.available:
                    return self._fail(f'{item}未达到可购买的最大数量，已停止购买')
                if stage == 'increase':
                    # 只有确认件数恰好增加 1 才重新计时，最多增加到配置上限。
                    timeout = Timer(30).start()
                    deadline = time.monotonic() + 30
                    stage = 'detail'
                else:
                    stage = 'verify'
            if not self.limits.maximum and quote.quantity > self.limits.quantity:
                return self._fail(f'{item}超过每种数量上限，已停止购买')
            if remaining is not None and quote.total > remaining:
                navigation.check_frame()
                if not self.auto.verified_escape(deadline):
                    return self._fail(f'{item}超出剩余预算，未能关闭购买页')
                time.sleep(0.3)
                return self._skip(f'{item}需 {quote.total} 通用银，超出剩余预算，跳过')
            can_increase = not icons or quote.quantity < quote.available
            can_add_one = (quote.quantity < self.limits.quantity
                           and (remaining is None or quote.total + quote.unit <= remaining))
            if stage == 'detail' and can_increase and (self.limits.maximum or can_add_one):
                try:
                    navigation.check_frame()
                    adjustment = self._adjust_quantity(icons, lines, deadline)
                except StaleInput:
                    if not navigation.discard_stale(motion_only=True):
                        raise
                    previous = quote
                    continue
                if adjustment is False:
                    return self._fail(f'{item}加购操作未确认，已停止购买')
                if adjustment:
                    previous = quote
                    navigation.sent()
                    stage = adjustment
                    time.sleep(0.3)
                    continue
                self.notes.append(f'{item}未确认加号，按 {quote.quantity} 件核对')
            if candidate_stamp is None:
                candidate = quote
                candidate_stamp = stamp
                stage = 'verify'
            else:
                if candidate_stamp != stamp:
                    raise InputChanged('两次核价期间键鼠状态变化，本件未提交')
                button = self.auto.read_text_from_crop(crop=self.PURCHASE, is_log=False)
                if not unique_button(button, '购买'):
                    return self._fail(f'{item}购买按钮不明确，已停止购买')
                # 按钮单独识别，耗时可能已超出本件期限。过期画面不能用于提交。
                if timeout.reached():
                    break
                # 在发出输入前记录待确认金额。抛出停止异常、失去窗口或回执时绝不重试。
                self.pending = quote.total
                self.halt_queue = True
                self._report()
                try:
                    navigation.check_frame()
                    sent = self.auto.click_element('购买', 'text', crop=self.PURCHASE, include=False,
                                                   need_ocr=False, is_log=False, action='verified_click', deadline=deadline)
                except DeliveryUncertain:
                    self._report("购买结果未确认，请勿重复提交")
                    raise
                except ConfirmationInterrupted as exc:
                    self.pending = 0
                    self.halt_queue = False
                    self._report('确认期间检测到键鼠活动，本件未提交')
                    if isinstance(exc, StaleInput) and navigation.discard_stale(motion_only=True):
                        candidate_stamp = None
                        continue
                    raise
                if not sent:
                    return self._fail(f'{item}提交未确认，已停止购买')
                navigation.sent()
                navigation.stamp = self.auto.input_handler.last_input()
                if navigation.stamp is None:
                    raise InputChanged('购买后无法核对键鼠状态，请核对结果')
                stage = 'result'
            time.sleep(0.2)

        if stage == 'maximum':
            return self._fail(f'{item}最大数量未确认，已停止购买')
        if stage == 'result' and layout == 'icons':
            return self._fail(f'{item}回执或返回常规物资未确认，请勿重复购买')
        return self._fail(f'购买{item}超时，已停止购买')

    def _record_order(self, order):
        self.spent += self.pending
        self.pending = 0
        self.halt_queue = False
        self.purchased += order.quantity
        self._report()

    def scroll_once(self, deadline):
        x, y = self.scroll_fallback_points[self.scroll_point_index]
        sx, sy = int(x / self.auto.scale_x), int(y / self.auto.scale_y)
        # 核对帧已消耗，不能复用同一帧换位置重试。
        if not self.auto.verified_scroll(sx, sy, -1200, deadline=deadline):
            return False
        self.scroll_point_index = (self.scroll_point_index + 1) % len(self.scroll_fallback_points)
        return True
