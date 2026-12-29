"""供应站的每日配给箱。卡片只用于打开详情，购买资格在弹窗内单独核对。"""
import re
from dataclasses import dataclass

from app.common.screen_labels import crop, screen_labels

PACK = "每日物资配给箱"
CARD = (176, 605, 556, 783)
DIALOG = (452, 200, 1510, 856)
PAYMENT = (420, 678, 1530, 843)
BUY = (1210, 705, 1480, 839)
ZERO = re.compile(r"(?:(?:总价|价格|售价|合计)[:：]?)?0元?|免费")
CONFLICT = re.compile(r"充值|支付|付费|人民币|比特金|数据金|通用银|代币|折扣|优惠|[价购]|不足|售罄|已领|"
                      r"余额|持有|拥有|库存|数量|消耗|花费|剩余|合计|总计|兑换|礼包|配给箱|补给箱|[¥￥$€£%％]|\d")


def _labels(auto, area):
    rows = auto.read_text_from_crop(crop=crop(area), is_log=False)
    return screen_labels(auto, rows, area)


def zero_card(auto, price_rows):
    """只认第一张卡片同列的完整标题和零价。保留本次识别框供点标题。"""
    if not isinstance(price_rows, (list, tuple)) or len(price_rows) != 1:
        return False
    row = price_rows[0]
    if not isinstance(row, (list, tuple)) or len(row) != 3 or not isinstance(row[0], str):
        return False
    labels = _labels(auto, CARD)
    if len(labels) != 2:
        return False
    (name, score, x, y), (price, confidence, px, py) = sorted(labels, key=lambda row: row[3])
    return (name == PACK and .9 <= score <= 1 and 277 <= x <= 455 and 625 <= y <= 670
            and price == "".join(row[0].split()) and ZERO.fullmatch(price) is not None and .9 <= confidence <= 1
            and abs(px - x) <= 90 and 694 <= py <= 759)


@dataclass(frozen=True)
class Offer:
    price: str
    points: tuple

    def matches(self, other):
        return (self.price == other.price
                and all(abs(a - b) <= 10 for a, b in zip(self.points, other.points, strict=True)))


def _payment(labels):
    # 数量、余额、限购次数和其他卡片的 0 均不能作为本次价格。
    if len(labels) != 2:
        return None
    (value, confidence, px, py), (action, score, x, y) = sorted(labels, key=lambda row: row[2])
    if (action == "购买" and .9 <= score <= 1 and 1250 <= x <= 1425 and 737 <= y <= 810
            and ZERO.fullmatch(value) and .9 <= confidence <= 1
            and 500 <= px <= 1220 and abs(py - y) <= 35):
        return Offer(value, (px, py, x, y))
    return None


def _payment_row(auto):
    """点击会在原始文字框内取点，整个购买框都必须位于按钮区域。"""
    rows = auto.read_text_from_crop(crop=crop(PAYMENT), is_log=False)
    offer = _payment(screen_labels(auto, rows, PAYMENT))
    if offer is None:
        return None
    x, y = offer.points[2:]
    for text, _, ((left, top), (right, bottom)) in rows:
        if text == "购买":
            half_width = (right - left) * auto.scale_x / 2
            half_height = (bottom - top) * auto.scale_y / 2
            if (BUY[0] <= x - half_width and x + half_width <= BUY[2]
                    and BUY[1] <= y - half_height and y + half_height <= BUY[3]):
                return offer
    return None


def read_offer(auto):
    """整张详情与独立交易行须一致，不能把背景卡片的标题配到另一件商品上。"""
    labels = _labels(auto, DIALOG)
    titles = [(x, y) for text, score, x, y in labels
              if text == PACK and .9 <= score <= 1 and 550 <= x <= 1370 and 225 <= y <= 500]
    if len(titles) != 1:
        return None, "未确认详情中的每日物资配给箱"
    body = []
    for text, score, x, y in labels:
        if y >= PAYMENT[1] or (text == PACK and (x, y) == titles[0]):
            continue
        # 允许内容栏列出一份道具、每日限购一份。其他金额、限购状态或商品一律拒绝。
        if .9 <= score <= 1 and re.fullmatch(r"(?:[×xX]1|(?:每日)?限购[:：]?1(?:/1)?(?:次)?)", text):
            continue
        body.append(text)
    if CONFLICT.search("".join(body)):
        return None, "配给箱详情含其他金额或交易信息"
    offer = _payment([row for row in labels if row[3] >= PAYMENT[1]])
    if not offer:
        return None, "未确认零价和购买按钮在同一行"
    # 最后一次识别保留完整交易行中的购买框，点击时不重新读小区域。
    row_offer = _payment_row(auto)
    if not row_offer or not offer.matches(row_offer):
        return None, "配给箱交易行与详情不一致"
    return Offer(offer.price, (*titles[0], *offer.points)), ""
