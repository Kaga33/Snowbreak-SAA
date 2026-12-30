"""供应站的每日配给箱。卡片只用于打开详情，购买资格在弹窗内单独核对。"""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from app.common.screen_labels import crop, positioned_labels, screen_labels

PACK = "每日物资配给箱"
CARD = (176, 605, 556, 783)
REFRESH = (194, 295, 528, 625)
DIALOG = (452, 200, 1510, 856)
PAYMENT = (420, 678, 1530, 843)
BUY = (1210, 705, 1480, 839)
ZERO = re.compile(r"(?:(?:总价|价格|售价|合计)[:：]?)?0元?|免费")
CONFLICT = re.compile(r"充值|支付|付费|人民币|比特金|数据金|通用银|代币|折扣|优惠|[价购]|不足|售罄|已领|"
                      r"余额|持有|拥有|库存|数量|消耗|花费|剩余|合计|总计|兑换|礼包|配给箱|补给箱|[¥￥$€£%％]|\d")


def _labels(auto, area):
    rows = auto.read_text_from_crop(crop=crop(area), is_log=False)
    return screen_labels(auto, rows, area)


def cooling_down(auto):
    """领取后仍然显示 0，卡片中央出现下一次刷新倒计时。只用于阻止点击。"""
    return any(re.fullmatch(r"\d{1,2}[:：][0-5]\d[:：][0-5]\d", name)
               and abs(x - 334) < 60 and abs(y - 469) < 34 for name, _, x, y in _labels(auto, REFRESH))


def _price_labels(auto, area, scale, stretch):
    """PC 方体数字较宽。仅调整原图比例，要求 OCR 直接输出数字，拒绝字母 O。"""
    image = auto.first_screenshot
    h, w = image.shape[:2]
    x, y, r, b = area
    patch = image[round(y*h/1080):round(b*h/1080), round(x*w/1920):round(r*w/1920)]
    sx, sy = scale, scale * stretch
    patch = cv2.resize(patch, None, fx=sx*1920/w, fy=sy*1080/h, interpolation=cv2.INTER_LINEAR)
    auto.perform_ocr(image=patch, is_log=False)
    try:
        labels = positioned_labels(auto.ocr_result, (0, 0, 1920, 1080), patch.shape[1], patch.shape[0])
        return [(text, score, x + cx*patch.shape[1]/1920/sx, y + cy*patch.shape[0]/1080/sy)
                for text, score, cx, cy in labels]
    except (TypeError, ValueError, OverflowError):
        return []


def _single_zero(auto, area, width, height):
    # 额外检查整个金额区，防止 OCR 漏掉前后数字。轮廓本身不作为零价依据。
    image = getattr(auto, "first_screenshot", None)
    if (not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8
            or image.shape[0] < 720 or abs(image.shape[1] / image.shape[0] - 16/9) > .02):
        return False
    x, y, r, b = area
    patch = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)[y:b, x:r]
    mask = (patch[:, :, 1:].min(axis=2) >= 175).astype(np.uint8)
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 2 or hierarchy[0, 1, 3] != 0:
        return False
    left, top, w, h = cv2.boundingRect(contours[0])
    return (3 <= left <= 9 and abs(top + h / 2 - (b-y) / 2) <= 3
            and abs(w-width) <= 2 and abs(h-height) <= 2
            and cv2.contourArea(contours[1]) >= .45 * w * h)


def _at(row, text, x, y, dx=10, dy=9):
    value, score, cx, cy = row
    return value == text and .9 <= score <= 1 and abs(cx-x) <= dx and abs(cy-y) <= dy


def _pc_card(auto):
    if not _single_zero(auto, (377, 689, 542, 735), 25, 23):
        return False
    for area, scale in (((166, 680, 568, 785), 1.5), ((232, 680, 551, 747), 2)):
        price = _price_labels(auto, area, scale, 1.6)
        if len(price) != 1 or not _at(price[0], "0", 395, 712):
            return False
    # 让调用方使用未缩放的原图标题框，只能点击第一张卡的标题。
    labels = _labels(auto, CARD)
    return len(labels) == 1 and _at(labels[0], PACK, 366, 654, 16)


def zero_card(auto, price_rows):
    """只认第一张卡片同列的完整标题和零价。保留本次识别框供点标题。"""
    if isinstance(price_rows, list) and not price_rows:
        return _pc_card(auto)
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


def _pc_offer(auto, labels):
    """新版按钮把价签放在购买文字左边，左侧的 1/1 是限购次数。"""
    def limit_and_buy(rows):
        if len(rows) != 2:
            return False
        limit, buy = sorted(rows, key=lambda row: row[2])
        return (any(_at(limit, text, 681, 764, 18) for text in ("今日限购：1/1", "今日限购:1/1"))
                and _at(buy, "购买", 1342, 772, 14))

    if not limit_and_buy([row for row in labels if row[3] >= PAYMENT[1]]):
        return None
    if not _single_zero(auto, (1220, 750, 1300, 798), 19, 17):
        return None
    price = _price_labels(auto, (1169, 738, 1303, 809), 1, 1.7)
    combined = _price_labels(auto, (1158, 725, 1418, 824), 1, 1.8)
    if len(price) != 1 or not _at(price[0], "0", 1235, 774) or len(combined) != 2:
        return None
    amount, action = sorted(combined, key=lambda row: row[2])
    if not _at(amount, "0", 1235, 774) or not _at(action, "购买", 1342, 772, 14):
        return None
    # 重新识别原始交易行，保留同帧原始坐标。点击范围不得覆盖左侧购物车。
    rows = auto.read_text_from_crop(crop=crop(PAYMENT), is_log=False)
    original = screen_labels(auto, rows, PAYMENT)
    if limit_and_buy(original):
        for text, _, ((left, top), (right, bottom)) in rows:
            if (text == "购买" and 1290 <= PAYMENT[0] + left * auto.scale_x
                    and PAYMENT[0] + right * auto.scale_x <= 1395
                    and 740 <= PAYMENT[1] + top * auto.scale_y and PAYMENT[1] + bottom * auto.scale_y <= 805):
                return Offer("0", (*amount[2:], *action[2:]))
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
        if (any(_at(row, PACK, 1282, 378, 16) for row in labels)
                and any(_at(row, "立即获得", 1239, 446, 16) for row in labels)):
            pc = _pc_offer(auto, labels)
            if pc:
                return Offer(pc.price, (*titles[0], *pc.points)), ""
        return None, "未确认零价和购买按钮在同一行"
    # 最后一次识别保留完整交易行中的购买框，点击时不重新读小区域。
    row_offer = _payment_row(auto)
    if not row_offer or not offer.matches(row_offer):
        return None, "配给箱交易行与详情不一致"
    return Offer(offer.price, (*titles[0], *offer.points)), ""
