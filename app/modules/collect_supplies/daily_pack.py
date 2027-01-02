"""供应站的每日配给箱。卡片只用于打开详情，购买资格在弹窗内单独核对。"""
import re
from dataclasses import dataclass

import cv2
import numpy as np

from app.common.screen_labels import crop, positioned_labels, screen_labels

PACK = "每日物资配给箱"
CARD = (176, 605, 556, 783)
CARD_TITLE = (176, 605, 556, 680)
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


def _price_labels(auto, area, scale, stretch, contrast):
    """只调整同帧图像的字形比例和对比度。金额必须由 OCR 直接读出，拒绝字母 O。"""
    image = auto.first_screenshot
    h, w = image.shape[:2]
    x, y, r, b = area
    patch = image[round(y*h/1080):round(b*h/1080), round(x*w/1920):round(r*w/1920)]
    sx, sy = scale, scale * stretch
    patch = cv2.resize(patch, None, fx=sx*1920/w, fy=sy*1080/h, interpolation=cv2.INTER_LINEAR)
    # PC 的细线数字经客户区缩放会与底色混合。对整块图像使用同一条线性曲线，
    # 不抠除图标或相邻笔画。单零轮廓、原始详情和最终点击框均另用未增强的原帧核对。
    patch = np.clip((patch.astype(np.float32) - 90) * contrast + 128, 0, 255).astype(np.uint8)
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
    # 在币标与价格之间额外保留 8 像素。即使 OCR 漏掉前导的窄数字也会拒绝。
    pad = 8
    patch = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)[y:b, x-pad:r]
    mask = (patch[:, :, 1:].min(axis=2) >= 175).astype(np.uint8)
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    if len(contours) != 2 or hierarchy[0, 1, 3] != 0:
        return False
    left, top, w, h = cv2.boundingRect(contours[0])
    return (3 <= left - pad <= 9 and abs(top + h / 2 - (b-y) / 2) <= 3
            and abs(w-width) <= 2 and abs(h-height) <= 2
            and cv2.contourArea(contours[1]) >= .45 * w * h)


def _at(row, text, x, y, dx=10, dy=9):
    value, score, cx, cy = row
    return value == text and .9 <= score <= 1 and abs(cx-x) <= dx and abs(cy-y) <= dy


def _pc_tabs(auto):
    tabs = sorted(_labels(auto, (115, 110, 646, 157)), key=lambda row: row[2])
    return (len(tabs) == 2 and _at(tabs[0], "限时补给箱", 260, 136, 16)
            and _at(tabs[1], "日常补给箱", 502, 136, 16))


def pc_listing(auto):
    """缩放后「供应站 / 补给箱」会连成一行。单独核对完整页名和两个固定页签。"""
    header = _labels(auto, (302, 32, 414, 108))
    return len(header) == 1 and _at(header[0], "补给箱", 352, 75, 16) and _pc_tabs(auto)


def _pc_card(auto):
    if not _single_zero(auto, (377, 689, 542, 735), 25, 23):
        return False
    for area in ((166, 680, 568, 785), (232, 680, 551, 747)):
        price = _price_labels(auto, area, 1.5, 1.6, contrast=2)
        if len(price) != 1 or not _at(price[0], "0", 395, 712):
            return False
    # 标题与金额分区读取。全卡 OCR 在 1366×768 会把方体数字当作标题旁的字母。
    # 金额由上面两次整行识别核对，点击只保留未增强的原图标题框。
    labels = _labels(auto, CARD_TITLE)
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


def _pc_limit_and_buy(auto, rows, labels, area):
    """限购和购买之间的购物车图标偶尔会单独读出一个加号。"""
    if not labels or not isinstance(rows, (list, tuple)) or len(labels) != len(rows):
        return False
    payment = [(label, row[2]) for label, row in zip(labels, rows) if label[3] >= PAYMENT[1]]
    if len(payment) == 3:
        payment.sort(key=lambda pair: pair[0][2])
        mark, ((left, top), (right, bottom)) = payment[1]
        # 只排除完整落在独立购物车内的单个 +。任何触及价签的框、其他符号或数字仍拒绝。
        if not (mark[0] == "+" and abs(mark[2] - 1135) <= 7 and abs(mark[3] - 773) <= 7
                and 1111 <= area[0] + left * auto.scale_x and area[0] + right * auto.scale_x <= 1161
                and 748 <= area[1] + top * auto.scale_y and area[1] + bottom * auto.scale_y <= 799):
            return False
        payment.pop(1)
    if len(payment) != 2:
        return False
    limit, buy = sorted((label for label, _ in payment), key=lambda row: row[2])
    return (any(_at(limit, text, 681, 764, 18) for text in ("今日限购：1/1", "今日限购:1/1"))
            and _at(buy, "购买", 1342, 772, 14))


def _pc_offer(auto, rows, labels):
    """新版按钮把价签放在购买文字左边，左侧的 1/1 是限购次数。"""
    if not _pc_limit_and_buy(auto, rows, labels, DIALOG):
        return None, "配给箱详情中的限购或购买信息不明确"
    if not _single_zero(auto, (1220, 750, 1300, 798), 19, 17):
        return None, "配给箱金额区未确认单个零"
    # 保留 4K 原图的横向细节。独立金额区和完整按钮须分别读出高置信度的数字 0。
    price = _price_labels(auto, (1169, 738, 1303, 809), 2, 1.7, contrast=1.5)
    if len(price) != 1 or not _at(price[0], "0", 1235, 774):
        return None, "配给箱独立价签未确认零价"
    combined = _price_labels(auto, (1158, 725, 1418, 824), 2, 1.5, contrast=1.5)
    if len(combined) != 2:
        return None, "配给箱完整按钮未同时读到金额和购买文字"
    amount, action = sorted(combined, key=lambda row: row[2])
    if not _at(amount, "0", 1235, 774) or not _at(action, "购买", 1342, 772, 14):
        return None, "配给箱按钮上的零价或购买文字不明确"
    # 重新识别原始交易行，保留同帧原始坐标。点击范围不得覆盖左侧购物车。
    rows = auto.read_text_from_crop(crop=crop(PAYMENT), is_log=False)
    original = screen_labels(auto, rows, PAYMENT)
    if _pc_limit_and_buy(auto, rows, original, PAYMENT):
        for text, _, ((left, top), (right, bottom)) in rows:
            if (text == "购买" and 1290 <= PAYMENT[0] + left * auto.scale_x
                    and PAYMENT[0] + right * auto.scale_x <= 1395
                    and 740 <= PAYMENT[1] + top * auto.scale_y and PAYMENT[1] + bottom * auto.scale_y <= 805):
                return Offer("0", (*amount[2:], *action[2:])), ""
    return None, "配给箱交易行或购买按钮范围未确认"


def read_offer(auto):
    """整张详情与独立交易行须一致，不能把背景卡片的标题配到另一件商品上。"""
    rows = auto.read_text_from_crop(crop=crop(DIALOG), is_log=False)
    labels = screen_labels(auto, rows, DIALOG)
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
    # PC 布局左侧是限购次数。即使那里误读出一个 0，也不能退回旧版的左侧价格判定。
    pc_title = any(_at(row, PACK, 1282, 378, 16) for row in labels)
    grants = [row for row in labels if "立即获得" in row[0]]
    if pc_title or grants:
        if not pc_title or len(grants) != 1 or not _at(grants[0], "立即获得", 1239, 446, 16):
            return None, "配给箱详情布局未确认"
        pc, reason = _pc_offer(auto, rows, labels)
        if not pc:
            return None, reason
        return Offer(pc.price, (*titles[0], *pc.points)), ""
    offer = _payment([row for row in labels if row[3] >= PAYMENT[1]])
    if not offer:
        return None, "未确认零价和购买按钮在同一行"
    # 最后一次识别保留完整交易行中的购买框，点击时不重新读小区域。
    row_offer = _payment_row(auto)
    if not row_offer or not offer.matches(row_offer):
        return None, "配给箱交易行与详情不一致"
    return Offer(offer.price, (*titles[0], *offer.points)), ""


def return_target(auto):
    """仅供未提交的详情退出。返回详情标记、列表主页图标坐标或未知。"""
    rows = auto.read_text_from_crop(crop=crop(DIALOG), is_log=False)
    labels = screen_labels(auto, rows, DIALOG)
    if not isinstance(rows, (list, tuple)) or len(rows) != len(labels):
        return None
    if any(re.search(r"确认|确定|取消|充值|支付|兑换|不足|是否", row[0]) for row in labels):
        return None
    titles = [row for row in labels if "配给箱" in row[0]]
    buttons = [row for row in labels if "购买" in row[0]]
    grants = [row for row in labels if "立即获得" in row[0]]
    if titles or buttons or grants:
        if (len(titles) == len(buttons) == len(grants) == 1
                and _at(titles[0], PACK, 1282, 378, 16) and _at(grants[0], "立即获得", 1239, 446, 16)
                and _at(buttons[0], "购买", 1342, 772, 14)):
            return "详情"
        return None
    # 详情后方的主页图标仍可能命中模板。列表须重新确认两个页签、第一张卡片和清晰图标。
    if not _pc_tabs(auto):
        return None
    title = _labels(auto, (206, 605, 534, 680))
    if len(title) != 1 or not _at(title[0], PACK, 366, 654, 16):
        return None
    box = auto.find_element("app/resource/images/reward/home.png", "image", threshold=.8,
                            crop=crop((1625, 4, 1720, 93)))
    if box:
        (left, top), (right, bottom) = box
        x, y = int((left + right) / 2), int((top + bottom) / 2)
        if abs(x * auto.scale_x - 1672) <= 10 and abs(y * auto.scale_y - 46) <= 10:
            return x, y
    return None
