"""个人故事头像。优先显示本地立绘，未安装或单张损坏时使用内置示意图。"""

from functools import lru_cache
from math import ceil, hypot
from typing import NamedTuple

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

from app.common.operatives import Operative
from app.ui.portrait_pack import portrait_image


class _Face(NamedTuple):
    hair: str
    shadow: str
    iris: str
    shape: str
    skin: str = "#ffebd9"


class _Look(NamedTuple):
    hairdo: str
    fringe: str
    accessory: str
    expression: str
    accent: str
    tilt: int


# 同队员共享五官与发色。装甲在下表分别指定轮廓、发饰、表情与服装主色。
_FACES = {
    "安卡希雅": _Face("#e8e5f1", "#a19ebd", "#efa029", "圆"),
    "里芙": _Face("#f9fbff", "#9daeca", "#f5ab26", "尖"),
    "妮塔": _Face("#584045", "#271e34", "#29ae87", "尖", "#de9a73"),
    "芙提雅": _Face("#ffb4bf", "#cc6176", "#e64e52", "圆"),
    "茉莉安": _Face("#dcc0a7", "#936558", "#9763d8", "鹅蛋"),
    "晴": _Face("#674557", "#352638", "#e89d39", "尖"),
    "琴诺": _Face("#806168", "#473343", "#b87550", "圆"),
    "芬妮": _Face("#ffdb78", "#c37739", "#fc8628", "鹅蛋"),
    "肴": _Face("#424054", "#191c34", "#b65fba", "鹅蛋"),
    "恩雅": _Face("#9476af", "#4c396f", "#ac64d8", "尖"),
    "猫汐尔": _Face("#514858", "#272439", "#f9b140", "圆", "#ecaf82"),
    "瑟瑞斯": _Face("#514854", "#292437", "#7998a9", "圆"),
    "辰星": _Face("#e8ebfa", "#a09fc1", "#5589a0", "尖"),
    "凯茜娅": _Face("#384269", "#1f254b", "#45b9ec", "尖"),
    "伊切尔": _Face("#fcf7e9", "#bbb1ad", "#73b25c", "圆"),
    "苔丝": _Face("#db605e", "#87354f", "#53b3e9", "鹅蛋"),
    "薇蒂雅": _Face("#514465", "#292039", "#a572d8", "鹅蛋"),
    "卜卜": _Face("#eee2f4", "#a391b5", "#e98856", "圆"),
    "奈莉德": _Face("#e7ebf5", "#929dbb", "#dd4766", "尖"),
    "克罗瑞娜": _Face("#ffe5af", "#d09967", "#5cacf9", "圆"),
    "米娅": _Face("#ffb5d5", "#b76898", "#8170d9", "圆"),
    "胧嫣": _Face("#fff1ea", "#cc9caf", "#e36787", "尖"),
}

# 琴诺的两套装甲连发色也有区别。
_VARIANTS = {"悖谬": _Face("#dcd4e7", "#927d9d", "#8e6bc9", "圆")}
_DEFAULT_FACE = _Face("#9da9c0", "#68728c", "#5494c2", "鹅蛋")
_DEFAULT_LOOK = _Look("短发", "分", "", "笑", "#648eb5", 0)

_LOOKS = {
    "[不予显示]": _Look("短发", "碎", "耳机", "淡然", "#9f8ce8", -4),
    "辉夜": _Look("长发", "偏", "新月", "笑", "#916bd9", 5),
    "时之重奏": _Look("双尾", "分", "时钟", "惊讶", "#619fe5", -7),
    "星期三": _Look("长发", "斜", "双夹", "淡然", "#578cdd", 0),
    "狂猎": _Look("马尾", "斜", "猎角", "认真", "#10b6bb", -6),
    "无限之视": _Look("长发", "偏", "光翼", "笑", "#4997fa", 6),
    "四手": _Look("单辫", "分", "耳机", "眨眼", "#b092dc", -7),
    "悸响": _Look("双辫", "翘", "结绳", "开心", "#3cb9c2", 4),
    "小太阳": _Look("短发", "碎", "双夹", "开心", "#ff9a35", 6),
    "缄默": _Look("短发", "齐", "耳机", "认真", "#e55c48", 0),
    "驰掣": _Look("双尾", "翘", "长耳", "眨眼", "#e54a66", -7),
    "炬芯": _Look("双髻", "分", "火种", "笑", "#fd733e", 5),
    "绷带小姐": _Look("短发", "偏", "绷带", "惊讶", "#ac8cce", -5),
    "雨燕": _Look("短发", "分", "羽夹", "认真", "#6d88a5", 0),
    "幽潮": _Look("长发", "斜", "鱼鳍", "笑", "#7f6ae3", 6),
    "霄鹰": _Look("马尾", "翘", "鹰羽", "眨眼", "#bf4967", -6),
    "旧日王牌": _Look("马尾", "翘", "结绳", "认真", "#e55348", 6),
    "藏锋": _Look("马尾", "分", "簪", "淡然", "#5283bd", -4),
    "霆光": _Look("长发", "偏", "雷电", "笑", "#a16bda", 5),
    "双面": _Look("双辫", "齐", "结绳", "惊讶", "#7699bb", 6),
    "悖谬": _Look("双辫", "碎", "女仆", "认真", "#9868c7", -6),
    "黄金狮子": _Look("双尾", "翘", "双夹", "开心", "#f58a31", -5),
    "咎冠": _Look("双尾", "分", "王冠", "认真", "#2cb8a7", 0),
    "辉耀": _Look("马尾", "偏", "星冠", "眨眼", "#e6974c", 6),
    "澄意": _Look("长发", "斜", "花", "笑", "#ed798b", -4),
    "养生专家": _Look("长发", "碎", "目镜", "困", "#76b4c8", -6),
    "冬至": _Look("短发", "斜", "头盔", "认真", "#edb340", 3),
    "夜天光": _Look("短发", "偏", "星夹", "眨眼", "#5885e0", -4),
    "姐姐大人": _Look("单辫", "分", "簪", "笑", "#efad52", 6),
    "羽蜕": _Look("长发", "偏", "蝶", "眨眼", "#5cc1b7", -7),
    "澜风": _Look("马尾", "翘", "鱼鳍", "开心", "#52aeeb", 3),
    "猫猫": _Look("长发", "碎", "猫耳", "猫", "#faa24b", -6),
    "溯影": _Look("长发", "齐", "金耳", "淡然", "#61bfb8", 0),
    "莲驱": _Look("双辫", "分", "莲耳", "眨眼", "#df739b", 5),
    "小金鱼": _Look("短发", "碎", "护镜", "惊讶", "#ffc43d", 6),
    "瞬刻": _Look("长发", "偏", "蝶", "认真", "#f28449", -4),
    "悠游": _Look("双髻", "翘", "鱼鳍", "笑", "#5ec2ee", 5),
    "观测者": _Look("单辫", "齐", "双夹", "淡然", "#c55164", -5),
    "云篆": _Look("长发", "分", "簪", "笑", "#39ad99", 6),
    "琼弦": _Look("马尾", "偏", "花", "认真", "#c66983", -4),
    "蓝闪": _Look("单辫", "斜", "雷电", "笑", "#419eff", -6),
    "朝翼": _Look("长发", "分", "光翼", "眨眼", "#57bbd4", 7),
    "狂诗": _Look("双尾", "偏", "蝶", "认真", "#a16bd9", -3),
    "豹豹": _Look("长发", "翘", "豹耳", "猫", "#85bb55", 6),
    "魔术师": _Look("短发", "偏", "礼帽", "眨眼", "#be5867", -7),
    "绮幻": _Look("双尾", "分", "蝶", "开心", "#b378dd", 6),
    "龙舌兰": _Look("长发", "斜", "眼镜", "笑", "#a778dd", 4),
    "天鹅座": _Look("马尾", "分", "天鹅", "认真", "#938de5", -5),
    "小天师": _Look("双尾", "碎", "符", "眨眼", "#ef7351", -7),
    "灵鉴": _Look("双髻", "齐", "时钟", "惊讶", "#ae84d9", 5),
    "冥河代理人": _Look("长发", "斜", "军帽", "淡然", "#c94b6c", -3),
    "绯月": _Look("双尾", "齐", "蝠翼", "猫", "#c93958", 6),
    "星彩": _Look("短发", "翘", "星耳", "开心", "#be71df", -7),
    "瑞狐": _Look("长发", "分", "狐耳", "笑", "#ed6184", 5),
}

_INK = "#30283d"
_GOLD = "#ffcf62"
_WHITE = "#fffbf7"
_RED = "#d73957"


def _mix(first, second, weight):
    a, b = QColor(first), QColor(second)
    return QColor(*(round(x + (y - x) * weight) for x, y in zip(a.getRgb(), b.getRgb())))


def _gradient(y1, y2, top, bottom):
    gradient = QLinearGradient(0, y1, 0, y2)
    gradient.setColorAt(0, QColor(top))
    gradient.setColorAt(1, QColor(bottom))
    return gradient


class _Portrait:
    def __init__(self, painter, item):
        self.p = painter
        self.name = item.name
        self.face = _VARIANTS.get(item.code) or _FACES.get(item.name, _DEFAULT_FACE)
        self.look = _LOOKS.get(item.code, _DEFAULT_LOOK)
        self.accent = self.look.accent
        self.dark = _mix(self.face.shadow, _INK, 0.55)

    def _style(self, fill, pen, width):
        self.p.setPen(QPen(QColor(pen), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin) if pen else Qt.NoPen)
        if isinstance(fill, str):
            fill = QColor(fill)
        self.p.setBrush(fill if fill is not None else Qt.NoBrush)

    def path(self, fill, pen, width, start, *parts):
        """每段按坐标对数量表示直线、二次或三次贝塞尔曲线。"""
        shape = QPainterPath()
        shape.moveTo(*start)
        for segment in parts:
            if len(segment) == 2:
                shape.lineTo(*segment)
            elif len(segment) == 4:
                shape.quadTo(*segment)
            else:
                shape.cubicTo(*segment)
        if fill is not None:
            shape.closeSubpath()
        self._style(fill, pen, width)
        self.p.drawPath(shape)

    def oval(self, x, y, rx, ry, fill, pen=None, width=2):
        self._style(fill, pen, width)
        self.p.drawEllipse(QRectF(x - rx, y - ry, rx * 2, ry * 2))

    def line(self, color, width, start, *parts):
        self.path(None, color, width, start, *parts)

    def star(self, x, y, r, color):
        self.path(color, None, 0, (x, y - r), (x + r / 4, y - r / 4), (x + r, y),
                  (x + r / 4, y + r / 4), (x, y + r), (x - r / 4, y + r / 4),
                  (x - r, y), (x - r / 4, y - r / 4))

    def paint(self):
        p = self.p
        square = QRectF(0, 0, 100, 100)
        clip = QPainterPath()
        clip.addRoundedRect(square, 18, 18)
        p.setClipPath(clip)
        p.fillRect(square, _gradient(0, 96, _mix(self.accent, "#ffffff", .58), _mix(self.accent, "#243c63", .31)))
        self.star(92, 21, 8, "#aaffffff")
        self.star(7, 68, 6, "#bfffffff")
        p.translate(50, 57)
        p.rotate(self.look.tilt)
        p.translate(-50, -57)
        self._hair()
        self._clothes()
        self._features()
        self._bangs()
        self._ornament()

    def _hair(self):
        hair, shade = self.face.hair, self.face.shadow
        fill = _gradient(9, 91, hair, shade)
        style = self.look.hairdo
        if style in ("长发", "马尾", "双辫", "单辫"):
            self.path(fill, self.dark, 2.4, (12, 47), (17, 4, 83, 4, 88, 47), (89, 79, 98, 100),
                      (83, 97), (79, 80), (78, 114), (20, 114), (19, 84), (4, 104), (11, 82, 12, 47))
        else:
            self.path(fill, self.dark, 2.4, (12, 47), (16, 3, 83, 4, 88, 47), (87, 69, 93, 79),
                      (84, 75), (86, 84), (73, 92, 50, 87), (21, 93, 14, 83), (16, 73),
                      (7, 79), (12, 67, 12, 47))
        for right in (False, True):
            self.p.save()
            if right:
                self.p.translate(100, 0)
                self.p.scale(-1, 1)
            if self.name == "伊切尔" and right:
                self.path("#393141", self.dark, 2, (12, 42), (12, 79, 2, 108), (52, 108), (49, 7))
            if style == "双髻":
                self.oval(16, 21, 15, 16, fill, self.dark, 2.5)
                self.line(self.accent, 4.5, (9, 34), (9, 14, 29, 14))
                self.line("#9affffff", 3, (6, 19), (8, 12, 15, 10))
            if style == "双尾" or (style == "马尾" and not right):
                self.path(fill, self.dark, 2.6, (29, 27), (20, -1, -1, 8, 1, 36), (0, 69, -9, 84),
                          (6, 78, 9, 65), (8, 81, 6, 90), (29, 75, 11, 43, 24, 39))
                self.line("#78ffffff", 3.1, (6, 34), (6, 22, 12, 19))
                self.path(self.accent, self.dark, 2, (14, 37), (15, 18), (24, 29), (31, 16), (29, 40))
            if style == "双辫" or (style == "单辫" and right):
                for n in range(4):
                    self.oval(11 + 3 * (n % 2), 69 + 7 * n, 7.5, 6, fill, self.dark, 1.7)
                self.line(self.accent, 5, (11, 96), (18, 95))
            self.p.restore()

    def _clothes(self):
        collar = _INK if self.look.expression in ("认真", "淡然", "猫") else _WHITE
        self.path(self.accent, self.dark, 2, (15, 110), (18, 87, 50, 85), (79, 85, 85, 110))
        self.path(collar, self.dark, 2, (25, 86), (41, 80), (50, 95), (59, 80),
                  (75, 86), (64, 108), (36, 108))
        self.path(self.accent, self.dark, 2, (44, 96), (50, 91), (56, 96), (50, 103))

    def _features(self):
        face = self.face
        mood = self.look.expression
        cheek = {"圆": 9, "鹅蛋": 14, "尖": 20}[face.shape]
        skin = _gradient(39, 86, _mix(face.skin, "#d26965", .33), face.skin)
        skin.setColorAt(.42, QColor(face.skin))
        self.oval(18, 65, 7, 8, face.skin, self.dark)
        self.oval(82, 65, 7, 8, face.skin, self.dark)
        self.path(skin, self.dark, 2.4, (18, 44), (19, 2, 81, 2, 82, 44),
                  (100 - cheek, 73, 75, 84, 50, 88), (25, 84, cheek, 73, 18, 44))
        for right in (False, True):
            self.p.save()
            if right:
                self.p.translate(100, 0)
                self.p.scale(-1, 1)
            self.oval(27, 71, 6.2, 3.1, "#70fe847d")
            self.line("#93ea776e", 1.2, (26, 70), (25, 72))
            self.line("#93ea776e", 1.2, (30, 70), (29, 72))
            if face.shape == "尖":
                self.p.translate(0, 10)
                self.p.scale(1, .84)
            elif face.shape == "圆":
                self.p.translate(-2.5, -7)
                self.p.scale(1.07, 1.11)
            self._eye(right)
            self.p.restore()
        lip = "#863d49"
        if mood in ("开心", "眨眼"):
            self.path("#f07879", lip, 1.6, (44, 74), (49, 76, 56, 74), (54, 84, 46, 84, 44, 74))
        elif mood == "惊讶":
            self.oval(50, 76, 2.6, 3.2, "#cf686c", lip, 1.6)
        elif mood == "猫":
            self.line(lip, 2, (43, 74), (46, 80, 50, 74), (54, 80, 57, 74))
        else:
            smile = {"笑": 81, "认真": 73, "困": 76, "淡然": 77}[mood]
            self.line(lip, 2, (45, 75), (50, smile, 55, 75))

    def _eye(self, right):
        mood = self.look.expression
        eye = self.face.iris
        start = {"认真": 52, "淡然": 56, "困": 60}.get(mood, 55)
        end = {"认真": 58, "困": 60, "淡然": 57}.get(mood, 54)
        self.line(self.dark, 2.1, (28, start - 6), (35, start - 9, 42, end - 6))
        if right and mood == "眨眼":
            self.line(_INK, 3.6, (25, 63), (34, 55, 42, 63))
            self.line(_INK, 2.5, (25, 58), (28, 60))
            return
        top = 60 if mood == "困" else (start + end) / 2 - 1
        height = 70 - top
        self.oval(34, top + height / 2, 10, height / 2, "#fffaf1")
        iris = _gradient(top, 70, _INK, _mix(eye, "#ffeabc", .25))
        iris.setColorAt(.68, QColor(eye))
        self.oval(35, top + height / 2, 6.9, height / 2, iris, _INK, 1.9)
        pupil = 2 if mood == "猫" else 3.2
        self.oval(35, top + height * .4, pupil, height * .33, "#ce241d38")
        if self.name in ("芬妮", "米娅"):
            self.star(37 if right else 33, top + 5, 4.5, _WHITE)
        else:
            self.oval(37 if right else 32, top + 4, 2.5, 2.35, "#ffffff")
        self.oval(32 if right else 38, 66, 1.15, 1.15, "#ffffff")
        self.line(_INK, 3.4, (24, start + 1), (32, top - 3, 42, end + 1))
        self.path(_INK, None, 0, (21, start - 3), (30, start), (25, start + 5))

    def _bangs(self):
        # 从左鬓到右鬓的发梢。短发和长发共用同一头顶，配件的锚点因此保持稳定。
        edges = {
            "碎": ((26, 48), (33, 34), (31, 46), (43, 45), (47, 32, 49, 52),
                  (60, 46, 58, 34), (66, 46), (67, 36), (76, 51)),
            "偏": ((25, 42), (44, 42, 56, 25), (53, 38, 38, 47),
                  (61, 42, 63, 32), (69, 46, 76, 49)),
            "斜": ((29, 32), (29, 40, 24, 50), (44, 43, 52, 32),
                  (48, 48, 40, 57), (65, 51, 66, 36), (76, 53)),
            "齐": ((24, 44), (30, 40), (31, 45), (44, 46), (45, 33), (49, 46),
                  (66, 45), (67, 37), (70, 44), (76, 43)),
            "分": ((26, 45), (43, 43, 50, 24), (54, 42, 71, 46), (65, 35), (76, 45)),
            "翘": ((24, 48), (28, 35), (30, 42, 27, 47), (39, 45, 43, 31),
                  (43, 48, 55, 51), (52, 40, 55, 35), (65, 47, 76, 45)),
        }
        hair = self.face.hair
        root = _gradient(8, 68, hair, self.face.shadow)
        root.setColorAt(.43, QColor(hair))
        style = self.look.fringe
        tip = 72 if self.look.hairdo == "短发" else 86
        self.path(root, self.dark, 2.3, (11, 45), (9, 68, 18, tip), (18, 50, 23, 38),
                  *edges[style], (82, 60, 79, tip), (92, 66, 89, 45),
                  (88, -8, 13, -8, 11, 45))
        if self.look.accessory == "豹耳":
            self.path("#393141", self.dark, 2, (51, 6), (92, 6, 95, 49, 83, 72),
                      (81, 53, 76, 45), (65, 47, 55, 35), (52, 40, 55, 51), (44, 38, 51, 6))
        if self.name == "凯茜娅":
            self.path("#529bea", None, 0, (61, 13), (79, 22, 83, 56), (82, 34, 83, 31),
                      (77, 19, 61, 13))
            self.line("#62afff", 2, (80, 39), (84, 52, 82, 71))
        if style in ("碎", "翘"):
            self.path(hair, self.dark, 1.7, (45, 9), (43, -4, 61, -2, 61, 6), (53, 1, 50, 11))
        self.line("#480e1833", 1.4, (47, 10), (30, 12, 24, 30))
        self.line("#480e1833", 1.4, (57, 12), (76, 17, 79, 39))
        self.path("#8fffffff", None, 0, (17, 33), (23, 20, 40, 18),
                  (37, 24), (32, 25), (30, 29), (26, 28))
        self.path("#70ffffff", None, 0, (62, 19), (76, 21, 82, 32), (74, 28), (71, 29), (69, 24))
        self.oval(42, 21, 2.1, 2, "#aaffffff")

    def _ornament(self):
        kind = self.look.accessory
        a = self.accent
        if kind in ("猫耳", "金耳", "星耳", "莲耳", "豹耳", "狐耳", "长耳", "猎角", "蝠翼",
                    "耳机", "光翼", "鱼鳍", "天鹅", "眼镜", "目镜", "头盔", "护镜"):
            for right in (False, True):
                self.p.save()
                if right:
                    self.p.translate(100, 0)
                    self.p.scale(-1, 1)
                self._pair(kind, right)
                self.p.restore()
            if kind in ("眼镜", "天鹅"):
                self.line(_INK, 1.9, (45, 60), (50, 57, 55, 60))
            if kind in ("护镜", "目镜"):
                self.line(_INK, 4, (45, 26), (55, 26))
            if kind == "头盔":
                self.path("#e7ecf8", _INK, 2.4, (9, 41), (10, -9, 90, -9, 91, 41),
                          (67, 29), (50, 34), (33, 29))
                self.line(a, 6, (41, 7), (43, 25), (54, 28))
                self.line(_INK, 3, (58, 8), (57, 21))
            if kind in ("莲耳", "狐耳"):
                self._flower(77, 33)
            if kind == "星耳":
                self.star(23, 32, 11, _GOLD)
            if kind == "金耳":
                self.line(_GOLD, 3, (26, 22), (50, 32), (74, 22))
                self.path(_GOLD, _INK, 1.8, (50, 20), (58, 31), (50, 42), (42, 31))
        elif kind in ("礼帽", "军帽", "女仆", "王冠", "星冠"):
            self._hat(kind)
        else:
            self._pin(kind)

    def _pair(self, kind, right):
        a = self.accent
        if kind in ("猫耳", "金耳", "星耳", "莲耳", "狐耳", "长耳"):
            color = _INK if kind in ("猫耳", "金耳", "莲耳") else self.face.hair
            if kind == "长耳":
                self.path(_WHITE, _INK, 2.6, (19, 26), (4, 2, 14, -12, 33, 19))
                self.line(a, 5, (18, 6), (25, 21))
            else:
                tip_x = 1 if kind == "狐耳" else 9
                self.path(color, self.dark, 2.3, (10, 35), (4, 17, tip_x, 2),
                          (18, 5, 32, 18), (21, 20, 10, 35))
                self.path(_GOLD if kind == "金耳" else "#fc8494", None, 0, (13, 26),
                          (tip_x + 4, 10), (24, 17))
            if kind in ("猫耳", "莲耳"):
                self.line(_GOLD, 3, (8, 22), (13, 23))
                self.oval(13, 64, 5, 5, _GOLD, _INK)
        elif kind == "豹耳":
            self.oval(15, 15, 13, 12, _INK if right else _WHITE, _INK, 2.4)
            self.oval(15, 16, 7, 7, "#e99c8b")
            self.line(_GOLD, 3, (5, 12), (10, 15))
        elif kind == "猎角":
            self.path(_INK, self.dark, 2, (18, 45), (4, 30), (6, 0), (24, 26))
            self.line(a, 4.3, (10, 15), (18, 34))
        elif kind == "蝠翼":
            self.path(_INK, _INK, 2, (24, 30), (20, 6, 0, 7), (11, 16, 1, 24),
                      (14, 22, 11, 34))
            self.oval(20, 29, 6, 6, _RED, _GOLD)
        elif kind in ("光翼", "鱼鳍", "天鹅"):
            self.path(_WHITE if kind != "鱼鳍" else a, self.dark, 2.2, (18, 52),
                      (1, 49, 2, 34), (11, 37), (3, 28), (5, 9), (24, 34))
            self.line(a if kind != "鱼鳍" else _WHITE, 3, (9, 25), (17, 41))
            self.oval(17, 46, 5, 5, _GOLD, self.dark)
        elif kind in ("耳机", "头盔"):
            self.line(_INK, 5, (10, 49), (8, 22, 29, 14))
            self.oval(12, 53, 10, 15, _INK, self.dark)
            self.oval(10, 52, 5, 9, a)
            self.line(_WHITE, 2, (9, 49), (9, 54))
            if right:
                self.line(_INK, 2.5, (11, 64), (13, 77, 29, 76))
                self.oval(30, 76, 4, 2.6, _INK)
        elif kind in ("护镜", "目镜"):
            self.line(_INK, 6, (12, 33), (31, 26))
            self.path(a, _INK, 3.7, (16, 21), (46, 16), (45, 32), (30, 38, 19, 34))
            self.line(_WHITE, 3, (25, 31), (31, 23))
            self.line(_WHITE, 2, (32, 30), (38, 22))
        if kind in ("眼镜", "天鹅"):
            self.oval(34, 62, 12.5, 11.5, "#2574caff", _INK, 2.3)
            self.line(_INK, 2.3, (16, 55), (22, 59))
            self.line("#bdffffff", 2.4, (25, 62), (28, 58))

    def _hat(self, kind):
        a = self.accent
        if kind == "军帽":
            self.path(_INK, self.dark, 2, (12, 28), (3, 12), (51, 0), (97, 17),
                      (86, 35), (51, 45, 12, 28))
            self.line(a, 6, (14, 23), (71, 21, 88, 31))
            self.line(_GOLD, 2, (22, 29), (60, 28, 83, 34))
            self.star(50, 19, 11, _GOLD)
        elif kind == "礼帽":
            self.path(_INK, self.dark, 2, (54, 1), (92, 11), (81, 33), (55, 25))
            self.line(a, 6, (57, 17), (86, 25))
            self.line(_INK, 7, (43, 21), (93, 36))
            self.star(78, 21, 8, _GOLD)
        elif kind == "女仆":
            self.line(_INK, 8, (16, 29), (31, -1, 69, -1, 84, 29))
            for x, y in ((19, 24), (32, 14), (44, 10), (56, 10), (68, 14), (81, 24)):
                self.oval(x, y, 8, 8, _WHITE, self.dark, 1.6)
            self.line(_INK, 5, (15, 32), (32, 11, 68, 11, 85, 32))
            self.oval(50, 16, 5, 5, a, _GOLD)
        else:
            self.path(_GOLD, self.dark, 2.1, (33, 25), (27, 3), (41, 13),
                      (50, 1), (59, 13), (73, 3), (67, 25))
            self.line(_INK, 3, (35, 21), (65, 21))
            self.oval(50, 17, 5, 5, a, self.dark)
            if kind == "星冠":
                self.star(50, 16, 9, _WHITE)
                self.star(22, 35, 11, _WHITE)

    def _flower(self, x, y):
        for dx, dy in ((0, -8), (8, -2), (5, 6), (-5, 6), (-8, -2)):
            self.oval(x + dx, y + dy, 6.4, 6.4, self.accent, _WHITE, 1.4)
        self.oval(x, y, 4.7, 4.7, _GOLD, self.dark, 1.5)

    def _pin(self, kind):
        a = self.accent
        if kind == "新月":
            self.line(self.dark, 4, (14, 36), (29, -2, 71, -2, 86, 36))
            self.path(_GOLD, self.dark, 2, (84, 9), (54, 6, 58, 49, 90, 36),
                      (70, 36, 71, 15, 84, 9))
            self.star(84, 23, 7, _WHITE)
        elif kind == "时钟":
            self.oval(23, 25, 14, 14, _GOLD, self.dark)
            self.oval(23, 25, 10, 10, a, self.dark)
            self.line(_WHITE, 2.5, (23, 17), (23, 25), (29, 28))
            self.star(37, 18, 6, _WHITE)
        elif kind == "双夹":
            self.line(_INK, 5.2, (18, 35), (31, 26))
            self.line(_INK, 5.2, (22, 42), (35, 33))
            self.line(a, 2.3, (24, 41), (34, 34))
        elif kind == "结绳":
            self.path(a, self.dark, 2, (13, 20), (6, 1), (24, 13), (36, 2), (30, 22),
                      (21, 50), (17, 34), (6, 37))
            self.oval(20, 20, 5, 5, _GOLD, self.dark)
        elif kind == "火种":
            self.path(a, self.dark, 2, (78, 40), (56, 38, 77, 24, 72, 10),
                      (81, 17, 81, 26), (88, 20), (92, 36, 78, 40))
            self.path(_GOLD, None, 0, (78, 39), (73, 36, 78, 26), (86, 36, 78, 39))
        elif kind == "绷带":
            self.path(_WHITE, self.dark, 1.8, (12, 31), (56, 20, 85, 23), (88, 35), (11, 43))
            self.line("#9493a6", 1.3, (13, 37), (86, 28))
            self.line(a, 3, (23, 30), (25, 39))
        elif kind in ("羽夹", "鹰羽", "簪", "花", "符"):
            self.line(self.dark, 3.8, (64, 35), (91, 10))
            self.line(_GOLD, 3.5, (81, 32), (85, 53))
            self.oval(85, 54, 3.8, 5, a, self.dark, 1.6)
            if kind in ("羽夹", "鹰羽"):
                self.path(_WHITE if kind == "羽夹" else a, self.dark, 2, (65, 36),
                          (63, 12, 92, 5), (87, 19), (79, 22), (85, 24), (76, 34))
                self.line(self.dark, 1.8, (66, 35), (81, 17))
            elif kind == "花":
                self._flower(75, 28)
            elif kind == "符":
                self.path(_GOLD, self.dark, 2, (60, 10), (78, 7), (85, 40), (68, 43))
                self.line(_RED, 3.6, (67, 18), (74, 16), (71, 26), (78, 23), (75, 34))
            else:
                self.oval(76, 29, 9, 9, _GOLD, self.dark)
                self.oval(76, 29, 5, 5, a)
                self.star(74, 27, 4, _WHITE)
        elif kind == "雷电":
            self.path(_GOLD, self.dark, 2, (24, 14), (10, 33), (21, 33), (18, 47),
                      (36, 25), (25, 25), (33, 14))
        elif kind == "星夹":
            self.oval(78, 28, 12, 12, a, _WHITE)
            self.star(78, 28, 10, _GOLD)
            self.star(62, 37, 5, _WHITE)
        elif kind == "蝶":
            self.path(a, self.dark, 2, (78, 28), (53, 0, 55, 28, 68, 31), (58, 48, 76, 46, 78, 34),
                      (88, 47, 95, 35, 85, 29), (102, 14, 80, 6, 78, 28))
            self.line(_GOLD, 3, (76, 30), (75, 36))
            self.oval(67, 24, 3, 3, _WHITE)


@lru_cache(maxsize=180)
def _render(item: Operative, pixels: int) -> QImage:
    # 用预乘透明度缩小，浅底和深底均可复用同一个圆角边缘。
    size = max(144, pixels * 2)
    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = QPainter(image)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(size / 100, size / 100)
        artwork = portrait_image(item)
        if artwork is None:
            _Portrait(p, item).paint()
        else:
            square = QRectF(0, 0, 100, 100)
            clip = QPainterPath()
            clip.addRoundedRect(square, 18, 18)
            p.setClipPath(clip)
            p.fillRect(square, QColor("#96adc6"))
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(square, artwork)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 255, 62), 1.5))
            p.drawRoundedRect(square.adjusted(.75, .75, -.75, -.75), 17.25, 17.25)
    finally:
        p.end()
    return image.scaled(pixels, pixels, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def paint_portrait(painter: QPainter, rect: QRectF, item: Operative) -> None:
    """在目标区域居中绘制方形头像，保留调用者的画笔状态、裁剪和缩放。"""
    bounds = QRectF(rect)
    side = min(bounds.width(), bounds.height())
    if side <= 0:
        return
    t = painter.deviceTransform()
    scale = max(hypot(t.m11(), t.m12()), hypot(t.m21(), t.m22()))
    pixels = min(192, max(1, ceil(side * scale)))
    target = QRectF(0, 0, side, side)
    target.moveCenter(bounds.center())
    painter.save()
    try:
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(target, _render(item, pixels))
    finally:
        painter.restore()
