import time

from app.common.config import config
from app.common.confirmation import ConfirmationInterrupted, raw_ocr, unique_button
from app.modules.automation.timer import Timer
from app.modules.shopping.limits import has_increment, read_limits, read_quote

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

    @raw_ocr()
    def run(self):
        data = config.toDict()
        self.spent = self.pending = self.purchased = 0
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
        opened = False
        while not timeout.reached():
            if self.auto.take_screenshot() is None:
                return self._fail('打开商店时截图失败')
            if self.auto.click_element('常规物资', 'text', crop=self.STORE_TAB, include=False, is_log=self.is_log):
                time.sleep(0.5)
                return True
            if not opened:
                opened = self.auto.click_element('商店', 'text', crop=self.STORE_ENTRY, include=False, is_log=self.is_log)
            time.sleep(0.2)
        return self._fail('打开商店超时')

    def buy(self, item):
        """每件商品独立计时。每帧只执行一步，提交后不重复点击购买。"""
        timeout = Timer(30).start()
        stage = 'select'
        scrolls = 0
        remaining = self.limits.remaining(self.spent)
        previous = candidate = None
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
                if receipt and not purchase_visible:
                    self.spent += self.pending
                    self.pending = 0
                    self.purchased += candidate.quantity
                    self._report('关闭回执时中断')
                    self.auto.press_key('esc')
                    time.sleep(0.3)
                    return True
                time.sleep(0.2)
                continue
            if receipt:
                return self._fail('出现非本次购买的回执，已停止购买')
            # 原界面动画可能将“售罄”分成两个识别框。
            if self.auto.find_element(['售', '罄'], 'text', crop=self.SOLD_OUT, is_log=self.is_log):
                if stage == 'detail':
                    return self._skip(f'{item}已售罄，跳过')
                if stage != 'select':
                    return self._fail(f'{item}核对时出现售罄提示，已停止购买')
                time.sleep(0.2)
                continue

            if stage == 'select':
                if purchase_visible or not self.auto.find_element('常规物资', 'text', crop=self.STORE_TAB,
                                                                  include=False, is_log=self.is_log):
                    return self._fail('未确认常规物资列表，已停止购买')
                if self.auto.click_element(item, 'text', crop=self.ITEMS, include=False, is_log=self.is_log):
                    stage = 'detail'
                    time.sleep(0.3)
                    continue
                if scrolls == 3:
                    return self._skip(f'商店未找到{item}，跳过')
                if not self.scroll_once():
                    return self._fail('商店滚动失败，已停止购买')
                scrolls += 1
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

            lines = self.auto.read_text_from_crop(crop=self.ITEMS, is_log=False)
            baseline = candidate or previous
            quote, reason = read_quote(lines, item, PRODUCT_NAMES, baseline.unit if baseline else None)
            if reason:
                return self._fail(f'{item}{reason}，已停止购买')
            if candidate and quote != candidate:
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
                if stage == 'increase':
                    # 只有确认件数恰好增加 1 才重新计时，最多增加到配置上限。
                    timeout = Timer(30).start()
                    stage = 'detail'
                else:
                    stage = 'verify'
            if not self.limits.maximum and quote.quantity > self.limits.quantity:
                return self._fail(f'{item}超过每种数量上限，已停止购买')
            if remaining is not None and quote.total > remaining:
                if self.auto.press_key('esc') is False:
                    return self._fail(f'{item}超出剩余预算，未能关闭购买页')
                time.sleep(0.3)
                return self._skip(f'{item}需 {quote.total} 通用银，超出剩余预算，跳过')
            if stage == 'detail' and self.limits.maximum:
                if not self.auto.click_element('最大', 'text', crop=self.MAXIMUM, include=False, is_log=False):
                    return self._fail(f'{item}无法选择最大数量，已停止购买')
                previous = quote
                stage = 'maximum'
                time.sleep(0.3)
                continue
            if (stage == 'detail' and quote.quantity < self.limits.quantity
                    and (remaining is None or quote.total + quote.unit <= remaining)):
                # 只点数量栏内唯一的文字加号，不根据猜测的固定坐标点击。
                if has_increment(lines) and (
                        self.auto.find_element('+', 'text', crop=self.QUANTITY_ROW, include=False, is_log=False)):
                    if not self.auto.click_element('+', 'text', crop=self.QUANTITY_ROW, include=False, is_log=False):
                        return self._fail(f'{item}加购操作未确认，已停止购买')
                    previous = quote
                    stage = 'increase'
                    time.sleep(0.2)
                    continue
                self.notes.append(f'{item}未确认加号，按 {quote.quantity} 件核对')
            if candidate is None:
                candidate = quote
                stage = 'verify'
            else:
                button = self.auto.read_text_from_crop(crop=self.PURCHASE, is_log=False)
                if not unique_button(button, '购买'):
                    return self._fail(f'{item}购买按钮不明确，已停止购买')
                # 按钮单独识别，耗时可能已超出本件期限。过期画面不能用于提交。
                if timeout.reached():
                    break
                # 在发出输入前记录待确认金额。抛出停止异常、失去窗口或回执时绝不重试。
                self.pending = quote.total
                self._report()
                try:
                    sent = self.auto.click_element('购买', 'text', crop=self.PURCHASE, include=False,
                                                   need_ocr=False, is_log=False, action='verified_click')
                except ConfirmationInterrupted:
                    self.pending = 0
                    self._report('确认期间检测到键鼠活动，本件未提交')
                    raise
                if not sent:
                    return self._fail(f'{item}提交未确认，已停止购买')
                stage = 'result'
            time.sleep(0.2)

        if stage == 'maximum':
            return self._fail(f'{item}最大数量未确认，已停止购买')
        return self._fail(f'购买{item}超时，已停止购买')

    def scroll_once(self):
        total = len(self.scroll_fallback_points)
        for offset in range(total):
            idx = (self.scroll_point_index + offset) % total
            x, y = self.scroll_fallback_points[idx]
            sx = int(x / self.auto.scale_x)
            sy = int(y / self.auto.scale_y)
            self.auto.move_to(sx, sy)
            # 旧版滚轮接口不返回结果，交由下一帧核对，避免连续滚动三个位置。
            if self.auto.mouse_scroll(sx, sy, -1200, time_out=0.8) is not False:
                self.scroll_point_index = (idx + 1) % total
                return True
        return False
