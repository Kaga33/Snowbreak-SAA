"""常规物资的限额与确认框核对。此模块不接触窗口，也不记录原始 OCR。"""

import re
from typing import NamedTuple


class ShopLimits(NamedTuple):
    quantity: int
    budget: int
    maximum: bool
    unlimited: bool = False

    def remaining(self, spent: int) -> int | None:
        """仅显式开启不设预算时返回 None。保留配置中的限额，切回后仍可用。"""
        return None if self.unlimited else max(0, self.budget - spent)


def read_limits(settings):
    """排队和运行共用。旧配置不会隐式打开不设预算或最大数量。"""
    if not isinstance(settings, dict):
        return None, '未设置商店预算，已跳过'
    quantity = settings.get('quantity', 1)
    budget = settings.get('budget', 0)
    maximum = settings.get('maximum', False)
    unlimited = settings.get('unlimited', False)
    if type(unlimited) is not bool or type(budget) is not int or not 0 <= budget <= 99_999_999:
        return None, '商店预算无效，已跳过'
    if unlimited and not {'quantity', 'budget', 'maximum'} <= settings.keys():
        return None, '商店设置不完整，已跳过'
    if not unlimited and not budget:
        return None, '商店预算为 0 通用银，已跳过'
    if type(quantity) is not int or not 1 <= quantity <= 99 or type(maximum) is not bool:
        return None, '商店数量设置无效，已跳过'
    return ShopLimits(quantity, budget, maximum, unlimited), ''


class Quote(NamedTuple):
    quantity: int
    total: int

    @property
    def unit(self):
        return self.total // self.quantity


_FULLWIDTH = str.maketrans('０１２３４５６７８９，：￥', '0123456789,:¥')
UNSAFE_PAYMENT = re.compile(r'数据金|比特金|充值|付费|人民币|代币|金币|兑换|折扣|免费|不足|[¥￥$€£%]|RMB|CNY|USD', re.IGNORECASE)
_FIELD = re.compile(r'^(购买数量|数量|单价|购买总价|总价|合计|总计|总金额|总额|花费|消耗|需支付)\s*:?\s*(.*)$')
_AMOUNT = re.compile(r'(?:通用银\s*([0-9,]+)|([0-9,]+)\s*通用银)')
_NUMBER = re.compile(r'[1-9][0-9]{0,7}|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2}')


def _adjacent(left, right, max_gap=3):
    """不同识别框只在同一行、相邻且从左往右时拼接，绝不借用另一行的余额。"""
    if not left or not right:
        return False
    (_, top), (end, bottom) = left
    (start, other_top), (_, other_bottom) = right
    height = min(bottom - top, other_bottom - other_top)
    return (height > 0 and abs(top + bottom - other_top - other_bottom) <= height
            and -height / 4 <= start - end <= max_gap * height)


def has_increment(lines):
    """须在数量字段同一行且右侧找到唯一的加号，页面别处的加号不作数量控件。"""
    buttons = [line[2] for line in lines if line[0].strip() == '+']
    labels = [line[2] for line in lines if line[0].strip().startswith(('数量', '购买数量'))]
    try:
        return len(buttons) == len(labels) == 1 and _adjacent(labels[0], buttons[0], max_gap=12)
    except (TypeError, ValueError):
        return False


def _fields(lines):
    """只接受自带含义的交易字段，裸数字、币标或页面余额均不能作为价格。"""
    values = {}
    i = 0
    while i < len(lines):
        text, _, box = lines[i]
        i += 1
        match = _FIELD.fullmatch(text)
        if not match:
            # 另一处金额或缺损的字段不能被当作无关行忽略。
            if re.search(r'通用银|数量|单价|总价|合计|总计|总金额|总额|价格|支付|花费|消耗|[0-9]', text):
                return None
            continue
        label, value = match.groups()
        key = 'quantity' if label.endswith('数量') else 'unit' if label == '单价' else 'total'
        if key in values:
            return None
        while i < len(lines) and (
            value in ('', ':', '通用银') or (key != 'quantity' and _NUMBER.fullmatch(value))
        ):
            other, _, other_box = lines[i]
            if not _adjacent(box, other_box):
                return None
            value = (value + other).lstrip(':').strip()
            box = other_box
            i += 1
        if key == 'quantity':
            if not re.fullmatch(r'[1-9][0-9]{0,3}', value):
                return None
            values[key] = int(value)
        else:
            amount = _AMOUNT.fullmatch(value)
            if not amount:
                return None
            number = amount[1] or amount[2]
            if not _NUMBER.fullmatch(number):
                return None
            values[key] = int(number.replace(',', ''))
    return values


def read_total_row(rows):
    """只接受同一行、从左向右紧邻的总额、明确币名和金额。位置范围由调用端核对。"""
    if not 1 <= len(rows) <= 3:
        return None
    try:
        fields = []
        for text, score, box in rows:
            if not isinstance(text, str) or type(score) not in (float, int) or not .9 <= score <= 1:
                return None
            if fields and not _adjacent(fields[-1][2], box):
                return None
            fields.append((text.translate(_FULLWIDTH).strip(), score, box))
        line = ''.join(field[0] for field in fields)
        if not line.startswith("总额") or not _AMOUNT.fullmatch(line[2:].strip().lstrip(':').strip()):
            return None
        values = _fields(fields)
    except (TypeError, ValueError):
        return None
    return values.get('total') if values else None


def read_quote(ocr, item, product_names, expected_unit=None):
    """失败时仅返回固定提示。单价可以由首帧单件总价确定，后续帧须按同一单价核对。"""
    lines = []
    for line in ocr or ():
        if not isinstance(line, (tuple, list)) or len(line) != 3 or not isinstance(line[0], str):
            return None, '商品识别结果不完整'
        text, confidence, box = line
        text = text.translate(_FULLWIDTH).strip()
        if type(confidence) not in (float, int) or not 0.90 <= confidence <= 1:
            return None, '商品识别置信度不足'
        lines.append((text, confidence, box))
    labels = [text for text, _, _ in lines]
    compact = re.sub(r'\s+', '', ''.join(labels))
    if UNSAFE_PAYMENT.search(compact):
        return None, '出现其他币种或消费提示'
    # 列表可能透过详情页露出旧品名。另一个带前缀、后缀或被切分的标题同样视为冲突。
    if (item not in product_names or labels.count(item) != 1 or compact.count(item) != 1
            or labels.count('购买') != 1 or re.search(r'商品名|商品:|物品名|道具名|购买目标|品名:', compact)
            or any(other != item and other in compact for other in product_names)):
        return None, '未确认唯一商品和购买按钮'
    if labels.count('+') > 1 or labels.count('最大') > 1:
        return None, '购买数量控件不唯一'
    try:
        values = _fields(lines)
    except (TypeError, ValueError):
        return None, '商品识别位置异常'
    if not values or not {'quantity', 'total'} <= values.keys():
        return None, '未确认数量或通用银总额'
    quote = Quote(values['quantity'], values['total'])
    if quote.total % quote.quantity or values.get('unit', quote.unit) != quote.unit:
        return None, '单价与数量、总额不符'
    if expected_unit is None and quote.quantity > 1 and 'unit' not in values:
        return None, '未确认多件商品的单价'
    if expected_unit is not None and quote.unit != expected_unit:
        return None, '单价变化'
    return quote, ''
