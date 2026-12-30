"""常规物资的图标式侧栏。原始 OCR 与币标、商品卡必须来自同一帧。"""
import re
from typing import NamedTuple

import cv2

from app.common.confirmation import raw_ocr
from app.common.screen_labels import positioned_labels
from app.modules.shopping.limits import UNSAFE_PAYMENT
from app.modules.shopping.silver_icon import silver_prices_adjacent


class SilverOrder(NamedTuple):
    quantity: int
    total: int
    available: int
    limit: int

    @property
    def unit(self):
        return self.total // self.quantity


class Label(NamedTuple):
    text: str
    score: float
    x: float
    y: float
    left: float


def _read(auto, image, rect):
    x, y, right, bottom = rect
    auto.perform_ocr(image=image[y:bottom, x:right], is_log=False)
    rows = auto.ocr_result
    try:
        return [Label(*label, x + rows[i][2][0][0])
                for i, label in enumerate(positioned_labels(rows, rect, 1920, 1080))]
    except (IndexError, ValueError, TypeError, OverflowError):
        return []


def _card_price(cards, item):
    # 只取同列商品名紧下方的一行。侧栏覆盖的卡片或滚出画面的价格不作推断。
    text = ''.join(row.text for row in cards)
    if UNSAFE_PAYMENT.search(text) or re.search('确认|确定|取消|支付|购买|总额|消耗', text):
        return None
    names = [row for row in cards if row.text == item]
    if len(names) != 1 or not .9 <= names[0].score <= 1:
        return None
    name = names[0]
    prices = [r for r in cards if abs(r.x - name.x) < 125 and 22 <= r.y - name.y <= 55]
    if (len(prices) == 1 and .9 <= prices[0].score <= 1 and abs(prices[0].x - name.x - 20) <= 15
            and re.fullmatch('[1-9][0-9]{0,7}', prices[0].text)):
        return int(prices[0].text)
    return None


def _panel_fields(rows, item, product_names):
    # 上方标题的 ×1 是每份规格。份数取自加减框，右侧上下两处均显示合计。
    fields = {
        'title': (1606, 97, re.escape(item) + '[×xX]1'),
        'subtotal': (1626, 382, '[1-9][0-9]{0,7}'),
        'maximum': (1834, 853, '最大'),
        'quota': (1589, 889, '限购[:：][1-9][0-9]{0,3}/[1-9][0-9]{0,3}'),
        'label': (1540, 937, '总额[:：]?'),
        'total': (1674, 937, '[1-9][0-9]{0,7}'),
        'details': (1444, 1012, '详情'),
        'buy': (1781, 1012, '购买'),
    }
    compact = ''.join(row.text for row in rows)
    if (item not in product_names or compact.count(item) != 1 or UNSAFE_PAYMENT.search(compact)
            or any(other != item and other in compact for other in product_names)):
        return None
    result = {}
    for row in rows:
        if 130 <= row.y <= 165 and row.x > 1700 and re.fullmatch('持有[:：][0-9]+', row.text):
            continue
        if 430 <= row.y <= 790 and not re.search(r'\d|通用银|支付|价格|数量|总额|单价|购买|最大|限购', row.text):
            continue
        if not .9 <= row.score <= 1:
            return None
        for key, (x, y, pattern) in fields.items():
            if abs(row.x - x) <= 31 and abs(row.y - y) <= 13 and re.fullmatch(pattern, row.text):
                if key in result:
                    return None
                result[key] = row
                break
        else:
            return None
    return result if fields.keys() <= result.keys() else None


@raw_ocr()
def read_silver_order(auto, item, product_names, expected_unit):
    frame = auto.first_screenshot
    image = cv2.resize(frame, (1920, 1080), interpolation=cv2.INTER_AREA)
    tab = _read(auto, image, (89, 140, 220, 191))
    if (len(tab) != 1 or tab[0].text != '常规物资' or not .9 <= tab[0].score <= 1
            or image[122:208, 20:95].mean() + 40 >= image[230:307, 20:95].mean()):
        return None, '未确认选中常规物资'
    # 整栏有时漏读独立的数字 1。用窄框另读数量，整栏若也读到必须相同。
    count = _read(auto, image, (1410, 826, 1720, 875))
    if (len(count) != 1 or not .9 <= count[0].score <= 1 or abs(count[0].x - 1563) > 22
            or abs(count[0].y - 853) > 12 or not re.fullmatch('[1-9][0-9]{0,3}', count[0].text)):
        return None, '未确认加减框内的购买数量'
    panel = _read(auto, image, (1290, 70, 1900, 1070))
    inline = [r for r in panel if abs(r.x - 1563) <= 22 and abs(r.y - 853) <= 12]
    if inline and (len(inline) != 1 or inline[0].text != count[0].text or not .9 <= inline[0].score <= 1):
        return None, '侧栏与数量框不符'
    fields = _panel_fields([r for r in panel if r not in inline], item, product_names)
    if not fields:
        return None, '未确认唯一商品、限购和通用银总额'
    if not silver_prices_adjacent(frame, fields['subtotal'].left, fields['total'].left):
        return None, '未确认两处金额紧邻通用银币标'
    quantity = int(count[0].text)
    available, limit = map(int, fields['quota'].text[3:].split('/'))
    if not quantity <= available <= limit:
        return None, '购买数量与限购不符'
    unit = _card_price(_read(auto, image, (320, 195, 1220, 1005)), item)
    if not unit or (expected_unit is not None and unit != expected_unit):
        return None, '未确认同名商品卡单价或单价变化'
    total = int(fields['total'].text)
    if total != int(fields['subtotal'].text) or unit * quantity != total:
        return None, '单价、数量与两处总额不符'
    return SilverOrder(quantity, total, available, limit), ''


def increment_center(frame):
    """确认数量栏暗色按钮上有唯一白色正十字，返回检测到的中心。"""
    image = cv2.resize(frame, (1920, 1080), interpolation=cv2.INTER_AREA)
    patch = cv2.cvtColor(image[836:871, 1730:1787], cv2.COLOR_BGR2GRAY)
    mask = (patch > 165).astype('uint8')
    components, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if components != 2 or patch.mean() > 105:
        return None
    x, y, w, h, area = stats[1]
    if not (19 <= w <= 25 and 19 <= h <= 25 and 90 <= area <= 160):
        return None
    cross = mask[y:y + h, x:x + w]
    if (cross[h // 2 - 1:h // 2 + 1].mean() < .9 or cross[:, w // 2 - 1:w // 2 + 1].mean() < .9
            or abs(x + w / 2 - 29) > 3 or abs(y + h / 2 - 19) > 3):
        return None
    return (round(float(1730 + x + w / 2) * frame.shape[1] / 1920),
            round(float(836 + y + h / 2) * frame.shape[0] / 1080))
