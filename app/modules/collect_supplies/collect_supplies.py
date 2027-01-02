import re
import time
from contextlib import nullcontext
from itertools import islice

import cv2
import numpy as np

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    DeliveryUncertain,
    InputBusy,
    InputChanged,
    NavigationCheck,
    raw_ocr,
    unique_button,
    wait_for_idle,
)
from app.common.screen_labels import crop, screen_labels
from app.common.window_status import CaptureError, WindowStatus, quiet_blank
from app.modules.automation.timer import Timer
from app.modules.collect_supplies import daily_pack
from app.modules.get_reward.task_receipt import (
    CLOSE_AREA,
    CLOSE_TEXT,
    ReceiptView,
    TaskReceipt,
    read_receipt,
)
from app.modules.use_power.abyss import BATTLE_ENTRY, read_entry

# 以 1920×1080 客户区为基准。标题、选项和操作按钮不能混用。
FRIENDS_HEADER = (8 / 1920, 2 / 1080, 168 / 1920, 80 / 1080)
FRIENDS_SIDEBAR = (0, 95, 270, 520)
FRIENDS_FOOTER = (0, 960, 1920, 1080)
MY_FRIENDS = (39 / 1920, 96 / 1080, 219 / 1920, 176 / 1080)
FRIEND_AREA = (1687, 990, 1894, 1073)
FRIEND_BUTTON = crop(FRIEND_AREA)
STATION_ENTRY = (118 / 1920, 531 / 1080, 254 / 1920, 611 / 1080)
OLD_STATION = (0, 398 / 1080, 104 / 1920, 500 / 1080)
SUPPLY_HEADER = crop((133, 44, 376, 91))
MAIL_ENTRY = crop((36, 367, 242, 527))
MAIL_HEADER = (0, 0, 315, 102)
MAIL_TOOLBAR = (0, 910, 605, 1080)
MAIL_ACTIONS = (212, 910, 605, 1080)
MAIL_DELETE_LABEL = (55, 969, 223, 1040)
MAIL_BATCH_LABEL = (310, 964, 501, 1047)
MAIL_SINGLE = (1420, 934, 1920, 1080)
MAIL_EMPTY = crop((520, 400, 1400, 640))
MAIL_NAMES = ("邮件", "邮箱", "邮件箱", "收件箱")
MAIL_CLAIMS = ("批量领取", "一键领取", "全部领取")
NO_ATTACHMENTS = ("暂时没有邮件", "暂无邮件", "暂无附件可领取", "没有可领取的附件", "暂无可领取的附件",
                  "没有可领取的邮件", "暂无可领取邮件", "暂无可领取的邮件")
PIECE_TITLE = (64, 247, 508, 378)
PIECE_CAPACITY = (121, 380, 496, 459)
PIECE_CANCEL = (414, 716, 595, 815)
PIECE_COLLECT = (1240, 690, 1720, 822)
PIECE_REWARD = (736, 200, 1184, 317)
PIECE_THANKS = (685, 790, 1235, 882)


def _single_label(auto, rect):
    rows = auto.read_text_from_crop(crop=crop(rect), is_log=False)
    labels = screen_labels(auto, rows, rect)
    if len(labels) == 1 and .9 <= labels[0][1] <= 1:
        return labels[0][0]
    return ""


def _full_storage(auto):
    if _single_label(auto, PIECE_TITLE) != "信源断片":
        return False
    match = re.fullmatch(r"当前持有([1-9]\d{0,4})/([1-9]\d{0,4})", _single_label(auto, PIECE_CAPACITY))
    return bool(match and match[1] == match[2] and _single_label(auto, PIECE_COLLECT) == "一键收取")


def _mail_page(auto):
    rows = auto.read_text_from_crop(crop=crop(MAIL_HEADER), is_log=False)
    if rows == []:
        # 老布局的标题旁有图标，可能漏读。仅以左下方成对出现的两个完整按钮补证。
        # 左侧删除按钮仅用于定位邮箱，绝不作为点击目标。
        toolbar = auto.read_text_from_crop(crop=crop(MAIL_TOOLBAR), is_log=False)
        pair = sorted(screen_labels(auto, toolbar, MAIL_TOOLBAR), key=lambda item: item[2])
        if len(pair) != 2:
            return False
        (left, ls, lx, ly), (right, rs, rx, ry) = pair
        return (left == "删除已读" and .9 <= ls <= 1 and 65 <= lx <= 220 and 941 <= ly <= 1060
                and right == "批量领取" and .9 <= rs <= 1 and 285 <= rx <= 525 and abs(ry - ly) <= 18)
    labels = sorted(screen_labels(auto, rows, MAIL_HEADER), key=lambda item: item[2])
    if len(labels) not in (1, 2):
        return False
    name, score, x, y = labels[0]
    if not (.9 <= score <= 1 and 26 <= x <= 215 and 11 <= y <= 84):
        return False
    count = r"[(（]?\d{1,4}/\d{1,4}[)）]?"
    if len(labels) == 1:
        # 4K 透视标题的“邮”可能漏掉右侧偏旁。只允许实测位置的这一种残字，
        # 再独立核对两个完整按钮。左侧按钮只读，绝不点击或改写原始文字。
        if name == "由件" and abs(x - 78) <= 22 and abs(y - 32) <= 15:
            for area, expected, cx in ((MAIL_DELETE_LABEL, "删除已读", 144),
                                       (MAIL_BATCH_LABEL, "批量领取", 397)):
                text = auto.read_text_from_crop(crop=crop(area), is_log=False)
                hits = screen_labels(auto, text, area)
                if not unique_button(text, expected) or len(hits) != 1:
                    return False
                _, _, bx, by = hits[0]
                if abs(bx - cx) > 26 or abs(by - 1005) > 13:
                    return False
            return True
        return any(re.fullmatch(title + "(?:" + count + ")?", name) for title in MAIL_NAMES)
    value, confidence, cx, cy = labels[1]
    return (name in MAIL_NAMES and .9 <= confidence <= 1 and cx >= x + 50
            and abs(y - cy) <= 24 and re.fullmatch(count, value) is not None)


def _unmarked_envelope(auto, icon):
    """只在 PC 大厅信封模板位置吻合时检查角标。无角标本身不能判定附件状态。"""
    image = getattr(auto, "first_screenshot", None)
    if (not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 3
            or image.dtype != np.uint8 or image.shape[0] < 720 or abs(image.shape[1] / image.shape[0] - 16 / 9) > .02):
        return False
    try:
        (x, y), (r, b) = icon
        if not (81 <= x * auto.scale_x <= 99 and 439 <= y * auto.scale_y <= 457
                and 126 <= r * auto.scale_x <= 144 and 472 <= b * auto.scale_y <= 490):
            return False
    except (TypeError, ValueError):
        return False
    patch = cv2.resize(image, (1920, 1080), interpolation=cv2.INTER_AREA)[413:475, 115:168]
    blue, _, red = cv2.split(patch)
    # 红色和金色角标一律保留批量领取路径。
    return not np.any((red > 186) & (blue < 155) & (cv2.subtract(red, blue) > 59))


def _read_mail_without_claim(auto):
    # 当前版本所有附件收完后仍显示“批量领取”，点击也没有空提示。
    # 只读核对右侧单封操作已变为删除，绝不点击删除按钮。
    return (_single_label(auto, MAIL_SINGLE) == "删除"
            and _single_label(auto, MAIL_DELETE_LABEL) == "删除已读"
            and _single_label(auto, MAIL_BATCH_LABEL) == "批量领取")


def _has_item_overlay(auto):
    """标题或关闭提示可能先消失，不能操作透过弹窗看见的页面。"""
    if read_receipt(auto) is not ReceiptView.ABSENT:
        return True
    rows = auto.read_text_from_crop(crop=crop(CLOSE_AREA), is_log=False)
    return any(isinstance(row, (tuple, list)) and row and isinstance(row[0], str)
               and CLOSE_TEXT in "".join(row[0].split()) for row in rows or ())


class PackReturn:
    """只在配给箱已打开且尚未提交时使用。每层各确认两帧，最多操作一次。"""

    def __init__(self):
        self.escaped = self.sent = False
        self.previous = self.navigation = None

    @staticmethod
    def _stable(previous, scale, target):
        if not previous or previous[0] != scale:
            return False
        last = previous[1]
        if last == "详情" or target == "详情":
            return last == target
        return all(abs(a - b) * s <= 2 for a, b, s in zip(last, target, scale))

    def update(self, auto, deadline):
        previous, self.previous = self.previous, None
        if self.sent or time.monotonic() >= deadline or _has_item_overlay(auto):
            return
        target = daily_pack.return_target(auto)
        if target is None or (target == "详情" and self.escaped):
            return
        if self.navigation is None:
            self.navigation = NavigationCheck(auto)
        with self.navigation.entrance_attempt():
            self.navigation.check_frame()
            scale = auto.scale_x, auto.scale_y
            if not self._stable(previous, scale, target):
                self.previous = scale, target
                return
            auto.check_running()
            if target == "详情":
                self.escaped = auto.verified_escape(deadline)
                if self.escaped:
                    self.navigation.sent()
                    auto.logger.info("已在未提交的配给箱详情按一次返回，等待供应站列表")
            else:
                self.sent = auto.click_element_with_pos(target, action="verified_click", deadline=deadline)
                if self.sent:
                    auto.logger.info("已确认供应站列表并点击主页图标，等待大厅")


def _mail_button(auto):
    """允许按钮在左下方移动，排除旁边的删除按钮、右侧单封邮件和正文。"""
    rows = auto.read_text_from_crop(crop=crop(MAIL_ACTIONS), is_log=False)
    labels = screen_labels(auto, rows, MAIL_ACTIONS)
    targets = [i for i, row in enumerate(labels) if "领取" in row[0]]
    if len(targets) != 1:
        return None
    index = targets[0]
    name, score, x, y = labels[index]
    if name not in MAIL_CLAIMS or not (.9 <= score <= 1 and 265 <= x <= 550 and 941 <= y <= 1060):
        return None
    if any(text != name and abs(cx - x) < 110 and abs(cy - y) < 48 for text, _, cx, cy in labels):
        return None
    # 规范化仅用于核对，自动化层精确匹配时需要原始文本（含字间空格）。
    return rows[index][0], x, y


def _friends_sidebar(auto):
    """4K 的页头可能读错。只在同一帧左栏的三项文字和位置都正确时认可此布局。"""
    rows = auto.read_text_from_crop(crop=crop(FRIENDS_SIDEBAR), is_log=False)
    anchors = {"我的好友": (122, 138), "好友申请": (122, 250), "黑名单": (106, 475)}
    seen = set()
    for label, score, x, y in screen_labels(auto, rows, FRIENDS_SIDEBAR):
        if label not in anchors:
            continue
        cx, cy = anchors[label]
        if label in seen or not .9 <= score <= 1 or abs(x - cx) > 32 or abs(y - cy) > 21:
            return False
        seen.add(label)
    return seen == anchors.keys()


def _empty_friends_bar(auto):
    """当前列表加载完成且只剩左侧好友数。不把空白、缺字或别的操作当作已收赠。"""
    rows = auto.read_text_from_crop(crop=crop(FRIENDS_FOOTER), is_log=False)
    labels = sorted(screen_labels(auto, rows, FRIENDS_FOOTER), key=lambda row: row[2])
    if len(labels) != 2:
        return False
    (name, score, x, y), (count, confidence, cx, cy) = labels
    return (name == "我的好友" and .9 <= score <= 1 and abs(x - 59) <= 25 and abs(y - 1031) <= 16
            and re.fullmatch(r"[0-9]{1,4}[/／][0-9]{1,4}", count) is not None
            and .9 <= confidence <= 1 and abs(cx - 177) <= 35 and abs(cy - y) <= 10)


def _gift_target(auto, rows):
    """只取完整的一键收赠。分框时须在同一行相邻，且区域内不能有第三段文字。"""
    if unique_button(rows, "一键收赠"):
        return "一键收赠"
    labels = sorted(screen_labels(auto, rows, FRIEND_AREA), key=lambda row: row[2])
    if len(labels) == 1:
        text, score, _, _ = labels[0]
        return rows[0][0] if text == "一键收赠" and .9 <= score <= 1 else None
    if len(labels) != 2:
        return None
    (left, ls, lx, ly), (right, rs, rx, ry) = labels
    if (left != "一键" or right != "收赠" or not (.9 <= ls <= 1 and .9 <= rs <= 1)
            or not 32 <= rx - lx <= 82 or abs(ry - ly) > 9):
        return None
    x, y = (lx + rx) / 2, (ly + ry) / 2
    if abs(x - 1791) <= 35 and abs(y - 1031) <= 22:
        return round(x / auto.scale_x), round(y / auto.scale_y)
    return None


def normalize_codes(values):
    """只接收逐行导入的字符串，去空、去重并保留输入顺序和大小写。"""
    if not isinstance(values, (list, tuple)):
        return []
    codes = (value.strip() for value in values if isinstance(value, str))
    return list(dict.fromkeys(code for code in codes if code and len(code.splitlines()) == 1))


class CollectSuppliesModule:
    free_only = False

    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = False
        self.report_detail = ""
        self.mail_note = ""
        self.fish_note = ""
        self.friend_note = ""
        self.station_note = ""
        self._pack_opened = False
        self._station_submitted = False
        self._mail_unmarked = False
        self._lost_screen = False
        self.halt_queue = False

    def run(self):
        self.is_log = config.isLog.value
        self._lost_screen = False
        self.halt_queue = False
        self.mail_note = ""
        self.fish_note = ""
        self.friend_note = ""
        self.station_note = ""
        self._pack_opened = False
        self.report_detail = "检查游戏主页时中断"
        steps = []
        if self.free_only:
            # 纯领取不会登录或尝试用 Esc 关闭用户当前的界面。
            if self.auto.take_screenshot() is None or not self.auto.is_home():
                self.halt_queue = True
                self.report_detail = "请先进入游戏主页，再开始纯领取"
                self.logger.warning(self.report_detail)
                return False
        else:
            optional = (
                (config.CheckBox_mail, "邮箱", self.receive_mail),
                (config.CheckBox_fish_bait, "鱼饵", self.receive_fish_bait),
                (config.CheckBox_dormitory, "宿舍", self.receive_dormitory),
                (config.CheckBox_redeem_code, "兑换码", self.redeem_code),
            )
            steps.extend((name, step) for option, name, step in optional if option.value is True)
            try:
                if not self.auto.back_to_home():
                    self.halt_queue = True
                    self.report_detail = "未能确认游戏主页"
                    return False
            except TimeoutError:
                self.report_detail = "未能确认游戏主页"
                raise
        steps.extend((("好友体力", self.friends_power), ("供应站", self.station_power)))
        failed = []
        friend_skipped = False
        for name, step in steps:
            self.report_detail = self._summary(f"{name}检查中断")
            try:
                completed = step()
            except ConfirmationInterrupted as exc:
                if not self.halt_queue:
                    detail = "请检查当前页面"
                    if isinstance(exc, InputBusy):
                        detail = "键鼠持续活动，未点击入口"
                    elif isinstance(exc, InputChanged):
                        detail = "键鼠状态发生变化，已取消点击"
                    self.report_detail = self._summary(f"{name}核对中断，{detail}")
                raise
            if completed is None and name == "好友体力":
                friend_skipped = True
            elif not completed:
                if self.halt_queue:
                    return False
                if self._lost_screen:
                    self.halt_queue = True
                    self.report_detail = self._summary(f"{name}检查时截图失败")
                    return False
                failed.append(name)
            # 子任务超时也必须确认已回到主页。恢复失败或用户停止时不再操作。
            self.report_detail = self._summary(f"{name}检查后未能确认主页")
            if name == "供应站" and self._pack_opened and not self._station_submitted:
                home = self.auto.back_to_home(route=PackReturn())
            else:
                home = self.auto.back_to_home()
            if not home:
                self.halt_queue = True
                return False
        if failed:
            self.report_detail = "、".join(failed) + "未完成"
        elif friend_skipped and len(steps) == 2 and not self._station_submitted:
            self.report_detail = self._summary("本轮未提交物资领取")
            self.logger.info(self.report_detail)
            return None
        elif self.free_only:
            self.report_detail = "已检查好友体力" if self.station_note else "已检查好友体力和供应站"
        else:
            self.report_detail = f"已检查 {len(steps)} 项"
        self.report_detail = self._summary(self.report_detail)
        return not failed

    def _summary(self, status):
        return "，".join(filter(None, (status, self.mail_note, self.fish_note, self.friend_note, self.station_note)))

    def _frames(self, action, seconds=30, *, loading_until=None):
        """每次循环检查截止时间、更新画面，包含点击后直接 continue 的分支。"""
        timeout = Timer(seconds).start()
        waiting = False
        while not timeout.reached():
            until = loading_until() if loading_until else 0
            loading = bool(until) and time.monotonic() < until
            try:
                with quiet_blank() if loading else nullcontext():
                    frame = self.auto.take_screenshot()
            except CaptureError as exc:
                if not loading or exc.status is not WindowStatus.BLANK or time.monotonic() >= until:
                    raise
                if not waiting:
                    self.logger.info("%s时正在加载场景，等待画面恢复", action)
                waiting = True
                self.auto.check_running()
                time.sleep(.3)
                continue
            waiting = False
            if frame is None:
                self._lost_screen = True
                self.logger.error(f"{action}时截图失败")
                return
            yield
            time.sleep(0.3)
        if waiting:
            raise CaptureError(WindowStatus.BLANK)
        self.logger.error(f"{action}超时")

    def _home_frames(self, frames, name):
        """回到大厅后动画可能使主页文字短暂缺失。只读重查，不按 Esc 或复用返回前的画面。"""
        stamp = wait_for_idle(self.auto, timeout=3, quiet=.5)
        if stamp is None:
            raise ConfirmationInterrupted("无法核对入口的键鼠状态")
        deadline = time.monotonic() + 3
        navigation = NavigationCheck(self.auto, stamp)
        for _ in islice(frames, 6):
            if time.monotonic() >= deadline:
                break
            moves = navigation.moves
            with navigation.entrance_attempt():
                navigation.check_frame()
                if self.auto.is_home() and time.monotonic() < deadline:
                    yield navigation
            if navigation.moves != moves:
                # 静置等待可能超过大厅识别的三秒窗口。仍受六帧及本项总时限约束。
                deadline = time.monotonic() + 3
        self.halt_queue = True
        reason = "截图失败" if self._lost_screen else "未确认主页"
        self.report_detail = self._summary(f"{name}入口处{reason}，已停止")

    def _click_position(self, x, y):
        return self.auto.click_element_with_pos((int(x / self.auto.scale_x), int(y / self.auto.scale_y)))

    @raw_ocr()
    def friends_power(self):
        """当前 PC 页头是「好友」，第一行是「我的好友」；只认右下角完整收赠按钮。"""
        claimed = False
        pending = absent = empty = 0
        previous_status = None
        deadline = time.monotonic() + 12
        self.friend_note = ""
        frames = self._frames("领取好友体力", seconds=12)
        for navigation in self._home_frames(frames, "好友体力"):
            with navigation.entrance_attempt():
                position = (int(330 / self.auto.scale_x), int(486 / self.auto.scale_y))
                if not self.auto.click_element_with_pos(position, action="verified_click", deadline=deadline):
                    self.friend_note = "未能打开好友页"
                    return False
                break
        else:
            return False
        for _ in frames:
            if claimed and self.auto.find_element('感知', 'text', crop=(761 / 1920, 517 / 1080, 1175 / 1920, 563 / 1080),
                                                  is_log=False):
                return True
            current = self.auto.find_element("我的好友", "text", include=False, crop=MY_FRIENDS)
            sidebar = False
            if current:
                header = self.auto.find_element("好友", "text", include=False, crop=FRIENDS_HEADER)
                sidebar = not header and _friends_sidebar(self.auto)
                if not (header or sidebar):
                    previous_status = None
                    empty = 0
                    continue
            elif not self.auto.find_element("好友", "text", include=False, crop=MY_FRIENDS):
                previous_status = None
                empty = 0
                # 游戏偶尔先绘制场景再合成整层菜单。两处都没有文字时重计等待帧，
                # 不能把缺帧前的计数用于提前终止，也不能把半截控件当成空好友页。
                if (absent and not self.auto.read_text_from_crop(crop=crop(FRIENDS_SIDEBAR), is_log=False)
                        and not self.auto.read_text_from_crop(crop=crop(FRIENDS_FOOTER), is_log=False)):
                    absent = 0
                continue
            if claimed:
                # 同一页面可能持续显示收赠按钮。只记录已发送操作，不因按钮未消失重复提交。
                pending += 1
                if pending >= 2:
                    return True
                continue
            lines = self.auto.read_text_from_crop(crop=FRIEND_BUTTON, is_log=False)
            target = _gift_target(self.auto, lines)
            if not target:
                status = next((s for s in ("已收赠", "今日已收赠") if unique_button(lines, s)), None)
                if status and status == previous_status:
                    self.friend_note = "好友页显示已收赠，未重复点击"
                    return True
                previous_status = status
                absent += 1
                # 延迟加载的按钮仍有机会出现。只有连续多帧完整的无操作栏才跳过。
                if (absent >= 4 and not lines and current and (sidebar or _friends_sidebar(self.auto))
                        and _empty_friends_bar(self.auto)):
                    empty += 1
                else:
                    empty = 0
                if absent < 6:
                    continue
                if empty >= 3:
                    self.friend_note = "好友列表未显示收赠按钮，已跳过"
                    return None
                self.friend_note = "好友页未确认一键收赠"
                return False
            if isinstance(target, str):
                claimed = self.auto.click_element(target, "text", include=False, crop=FRIEND_BUTTON, deadline=deadline,
                                                  action="verified_click", need_ocr=False, is_log=False)
            else:
                claimed = self.auto.click_element_with_pos(target, action="verified_click", deadline=deadline)
            if not claimed:
                self.friend_note = "未能点击一键收赠"
                return False
            self.friend_note = "已点好友收赠"
        if not self._lost_screen:
            self.friend_note = "好友收赠后未确认页面" if claimed else "未确认好友页，请核对入口"
        return False

    @raw_ocr()
    def station_power(self):
        """纯领取只点明确的免费按钮。自定义可以另行启用零价配给箱核对。"""
        title = (223 / 1920, 625 / 1080, 500 / 1920, 677 / 1080)
        button = (223 / 1920, 677 / 1080, 500 / 1920, 785 / 1080)
        selected = claimed = direct = False
        missing_title = missing_card = entry_reads = 0
        self.station_note = ""
        self._pack_opened = False
        self._station_submitted = False
        allow_zero = not self.free_only and config.CheckBox_station_zero.value is True
        deadline = time.monotonic() + 30
        frames = self._frames("领取每日物资配给箱")
        for navigation in self._home_frames(frames, "供应站"):
            with navigation.entrance_attempt():
                # 当前 PC 主页左下直接写着“供应站”。入口同时完成选页，无需再点左侧菜单。
                labels = self.auto.read_text_from_crop(crop=STATION_ENTRY, is_log=False)
                if unique_button(labels, "供应站"):
                    if not self.auto.click_element("供应站", "text", include=False, crop=STATION_ENTRY,
                                                   need_ocr=False, action="verified_click", deadline=deadline, is_log=False):
                        self.station_note = "未能打开供应站"
                        return True
                    direct = selected = True
                    title = (206 / 1920, 605 / 1080, 534 / 1920, 680 / 1080)
                    button = (166 / 1920, 680 / 1080, 568 / 1920, 785 / 1080)
                elif labels or entry_reads:
                    # 仅重读一次未完整显示的名称，不点击残缺字样，也不在其消失后改点旧图标。
                    if (not entry_reads and isinstance(labels, (list, tuple)) and len(labels) == 1
                            and isinstance(labels[0], (tuple, list)) and len(labels[0]) == 3
                            and labels[0][0] in ("供应站", "供应", "应站")):
                        entry_reads += 1
                        continue
                    self.station_note = "供应站入口不明确，已跳过"
                    return True
                elif not self.auto.click_element("app/resource/images/collect_supplies/supply_station.png",
                                                 "image", threshold=.9, crop=OLD_STATION, action="verified_click",
                                                 deadline=deadline):
                    self.station_note = "未找到供应站入口，已跳过"
                    return True
                if not selected:
                    navigation.sent()
                break
        else:
            return False
        for _ in frames:
            if claimed and self.auto.find_element('获得道具', 'text', include=False,
                                                   crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080),
                                                   is_log=self.is_log):
                return True
            if (not self.auto.find_element('补给', 'text', include=False, crop=SUPPLY_HEADER, is_log=False)
                    and not (direct and daily_pack.pc_listing(self.auto))):
                missing_title += 1
                if not claimed and missing_title >= 5:
                    self.logger.warning("未确认补给页面，已跳过供应站领取")
                    self.station_note = "未确认补给页，跳过供应站"
                    return True
                continue
            missing_title = 0
            if not selected:
                # 旧布局还需点侧栏入口。弃帧后重新确认补给页头，不重开主页入口。
                with navigation.entrance_attempt():
                    navigation.check_frame()
                    selected = self.auto.click_element('供应站', 'text', include=False,
                                                       crop=(141 / 1920, 553 / 1080, 229 / 1920, 596 / 1080),
                                                       action="verified_click", deadline=deadline, is_log=self.is_log)
                    if not selected:
                        self.logger.info("未识别到供应站入口，已跳过每日物资")
                        self.station_note = "未找到供应站入口"
                        return True
                    time.sleep(0.5)
                continue
            if not claimed and not self.auto.find_element('每日物资配给箱', 'text', include=False, crop=title,
                                                         is_log=False):
                missing_card += 1
                if direct and missing_card < 4:
                    continue
                self.logger.info("未识别到每日物资配给箱，已跳过供应站领取")
                self.station_note = "未找到每日配给箱"
                return True
            if self.auto.find_element('已领取', 'text', include=False, crop=button, is_log=False):
                self.logger.info("每日物资已领取")
                self.station_note = "配给箱显示已领取"
                return True
            if claimed:
                continue
            if direct and daily_pack.cooling_down(self.auto):
                self.station_note = "配给箱显示刷新倒计时，未重复领取"
                return True
            if self.auto.find_element(['购买', '付费'], 'text', crop=button, is_log=False):
                self.logger.warning("每日物资区域包含付费提示，已跳过领取")
                self.station_note = "配给箱含付费提示，已跳过"
                return True
            if allow_zero and _has_item_overlay(self.auto):
                self.station_note = "打开配给箱前出现其他道具提示"
                return False
            # 明确免费的旧按钮和需要打开详情的零价卡片分开，绝不点击价格本身。
            lines = self.auto.read_text_from_crop(crop=button, is_log=False)
            if not unique_button(lines, "免费领取"):
                if allow_zero and daily_pack.zero_card(self.auto, lines):
                    area = daily_pack.CARD if lines else daily_pack.CARD_TITLE
                    if not self.auto.click_element(daily_pack.PACK, "text", include=False, need_ocr=False,
                                                   crop=crop(area), action="verified_click",
                                                   deadline=deadline, is_log=False):
                        self.station_note = "未能打开配给箱详情"
                        return False
                    self._pack_opened = True
                    return self._buy_zero_pack(frames, deadline)
                if allow_zero:
                    self.station_note = "未确认配给箱卡片零价，已跳过"
                elif not self.free_only and unique_button(lines, "0"):
                    self.station_note = "配给箱未确认免费领取，未启用 0 元体力药"
                else:
                    self.station_note = "配给箱未确认免费领取，已跳过"
                self.logger.info(self.station_note)
                return True
            # 在同一帧、同一裁剪区域使用刚核对过的识别框。
            claimed = self.auto.click_element('免费领取', 'text', include=False, crop=button,
                                              need_ocr=False, is_log=False, action="verified_click")
            if not claimed:
                self.logger.info("未确认每日物资可以免费领取，已跳过，不执行购买")
                self.station_note = "未能确认免费按钮，已跳过"
                return True
            self._station_submitted = True
        return False

    def _buy_zero_pack(self, frames, deadline):
        """卡片已打开。两次独立截图都核对详情和交易行，至多提交一次。"""
        previous = None
        scale = self.auto.scale_x, self.auto.scale_y
        navigation = NavigationCheck(self.auto)
        self.station_note = "配给箱详情未确认，未购买"
        # 详情淡入时可能先显示购买文字，细线价签仍和背景混合。只在核价前等候，
        # 任一帧读到不明确的金额或出现输入变化都不能重试。
        time.sleep(.3)
        for _ in frames:
            navigation.check_frame()
            if scale != (self.auto.scale_x, self.auto.scale_y):
                raise ConfirmationInterrupted("配给箱核对期间客户区尺寸变化")
            if _has_item_overlay(self.auto):
                self.station_note = "出现非本次购买的道具提示，未购买"
                return False
            button = crop(daily_pack.BUY)
            if not self.auto.find_element("购买", "text", include=False, crop=button, is_log=False):
                if previous is None:
                    continue
                self.station_note = "配给箱购买按钮变化，未购买"
                return False
            offer, reason = daily_pack.read_offer(self.auto)
            if not offer:
                self.station_note = f"{reason}，未购买"
                return False
            if previous and not offer.matches(previous):
                self.station_note = "配给箱两次核价不一致，未购买"
                return False
            if previous is None:
                previous = offer
                continue
            self.auto.check_running()
            try:
                sent = self.auto.click_element("购买", "text", include=False, need_ocr=False,
                                               crop=crop(daily_pack.PAYMENT), is_log=False,
                                               action="verified_click", deadline=deadline)
            except DeliveryUncertain:
                self.halt_queue = True
                self.station_note = "0 元配给箱购买可能已提交，请核对游戏，勿重复操作"
                self.report_detail = self._summary("供应站结果未确认")
                raise
            if not sent:
                self.station_note = "未能确认配给箱购买按钮，未购买"
                return False
            self._station_submitted = True
            return self._wait_for_claim(frames, deadline, mail=False)
        return False

    def _wait_for_claim(self, frames, deadline, *, mail):
        """只处理本轮提交后的回执。结果未明时保留现场，不交给通用返回逻辑。"""
        receipt = TaskReceipt()
        name = "邮件领取" if mail else "0 元配给箱购买"
        if mail:
            self.mail_note = ""
        else:
            self.station_note = ""
        self.halt_queue = True
        self.report_detail = self._summary(f"{name}已提交，结果未确认，请勿重复操作")
        for _ in frames:
            if receipt.sent:
                if _has_item_overlay(self.auto):
                    continue
                if not mail and self.auto.find_element("购买", "text", crop=crop(daily_pack.BUY), is_log=False):
                    continue
                original = (_mail_page(self.auto) if mail else
                            self.auto.find_element("补给", "text", include=False, crop=SUPPLY_HEADER, is_log=False)
                            or daily_pack.pc_listing(self.auto))
                if original or self.auto.is_home():
                    if mail:
                        self.mail_note = "邮件领取后见到道具提示"
                    else:
                        self.station_note = "0 元配给箱购买后见到道具提示"
                    self.halt_queue = False
                    return True
                continue
            if receipt.update(self.auto, deadline):
                if receipt.confirmed:
                    self.report_detail = self._summary(f"{name}后见到道具提示，未确认页面恢复，请勿重复操作")
                continue
            if mail and self._empty_mail() and _mail_page(self.auto):
                self.mail_note = "邮件页显示无可领取附件"
                self.halt_queue = False
                return True
        return False

    def _empty_mail(self):
        rows = self.auto.read_text_from_crop(crop=MAIL_EMPTY, is_log=False)
        return any(unique_button(rows, message) for message in NO_ATTACHMENTS)

    def _open_mail(self, deadline):
        self._mail_unmarked = False
        rows = self.auto.read_text_from_crop(crop=MAIL_ENTRY, is_log=False)
        for name in MAIL_NAMES:
            if unique_button(rows, name):
                return self.auto.click_element(name, "text", include=False, need_ocr=False, crop=MAIL_ENTRY,
                                               action="verified_click", deadline=deadline, is_log=False)
        icon = self.auto.find_element("app/resource/images/collect_supplies/mail.png", "image",
                                      threshold=.85, crop=MAIL_ENTRY, is_log=False)
        self._mail_unmarked = _unmarked_envelope(self.auto, icon)
        if not icon:
            if rows:
                return False
            # 旧版主页只有无文字的信封。沿用经主页双锚点确认的位置，进入后仍须核对页头。
            icon = (int(115 / self.auto.scale_x), int(468 / self.auto.scale_y))
        return self.auto.click_element_with_pos(icon, action="verified_click", deadline=deadline)

    @raw_ocr()
    def receive_mail(self):
        previous = stamp = None
        inactive = False
        self.mail_note = "未确认邮箱入口"
        deadline = time.monotonic() + 20
        frames = self._frames("领取邮箱资源", seconds=20)
        for navigation in self._home_frames(frames, "邮箱"):
            with navigation.entrance_attempt():
                if not self._open_mail(deadline):
                    return False
                self.mail_note = "未确认邮箱页面"
                break
        else:
            return False
        for _ in frames:
            if not _mail_page(self.auto):
                previous = None
                inactive = False
                continue
            if _has_item_overlay(self.auto):
                self.mail_note = "邮件领取前出现其他道具提示"
                return False
            if self._empty_mail():
                self.mail_note = "邮件页显示无可领取附件"
                return True
            self.mail_note = "邮箱未确认批量领取按钮"
            no_claim = self._mail_unmarked and _read_mail_without_claim(self.auto)
            button = _mail_button(self.auto)
            if not button:
                previous = None
                inactive = False
                continue
            current = getattr(self.auto, "_input_at_capture", None)
            if current is None or (stamp is not None and stamp != current):
                raise ConfirmationInterrupted("邮件核对期间收到键鼠输入")
            stamp = current
            name, x, y = button
            if no_claim and name == "批量领取":
                if inactive:
                    self.mail_note = "邮箱无角标且当前邮件无领取按钮，未点批量领取"
                    return True
                inactive = True
                previous = None
                continue
            inactive = False
            if (previous is None or previous[0] != name
                    or abs(previous[1] - x) > 10 or abs(previous[2] - y) > 10):
                previous = button
                continue
            if not self.auto.click_element(name, "text", include=False, crop=crop(MAIL_ACTIONS),
                                           need_ocr=False, is_log=False, action="verified_click", deadline=deadline):
                self.mail_note = "未能点击邮件领取按钮"
                return False
            return self._wait_for_claim(frames, deadline, mail=True)
        return False

    @raw_ocr()
    def receive_fish_bait(self):
        # 页面可默认选中某个标签，但同一入口不在加载期间反复点击。
        self.fish_note = ""
        receipt = None
        deadline = time.monotonic() + 30
        title = crop((36, 103, 163, 155))
        button = crop((22, 965, 227, 1030))
        frames = self._frames("领取鱼饵")
        missing = 0
        for navigation in self._home_frames(frames, "鱼饵"):
            with navigation.entrance_attempt():
                entry = read_entry(self.auto, BATTLE_ENTRY, "战斗", padding=(10, 10))
                if not entry:
                    missing += 1
                    if missing < 3:
                        continue
                    self.fish_note = "鱼饵未能在大厅确认战斗入口"
                    self.logger.warning(self.fish_note)
                    return False
                point = round(entry.x / self.auto.scale_x), round(entry.y / self.auto.scale_y)
                if not self.auto.click_element_with_pos(point, action="verified_click", deadline=deadline):
                    self.fish_note = "鱼饵未能点击战斗入口"
                    return False
                navigation.sent()
                stage = "战斗"
                break
        else:
            return False
        for _ in frames:
            if receipt is not None:
                # 领取完成后会出现“获得道具”。不能把回执交给通用返回流程。
                if not receipt.sent:
                    receipt.update(self.auto, deadline)
                elif (not _has_item_overlay(self.auto)
                      and self.auto.find_element("开拓任务", "text", include=False, crop=title)
                      and not self.auto.find_element("领取", "text", crop=button)):
                    self.halt_queue = False
                    return True
                continue
            if self.auto.find_element('开拓任务', 'text', include=False, crop=title, is_log=self.is_log):
                if _has_item_overlay(self.auto):
                    self.halt_queue = True
                    self.report_detail = "开拓任务出现非本轮道具提示，已停止"
                    return False
                if not self.auto.find_element("一键领取", "text", include=False, crop=button,
                                              extract=[(241, 240, 241), 128], is_log=False):
                    if self.auto.find_element("领取", "text", crop=button, is_log=False):
                        self.fish_note = "开拓任务领取按钮不完整，未提交"
                        return False
                    return True
                self.report_detail = "已点开拓任务领取，结果未确认，请勿重复领取"
                self.halt_queue = True
                if not self.auto.click_element("一键领取", "text", include=False, crop=button, need_ocr=False,
                                               action="verified_click", deadline=deadline, is_log=False):
                    self.report_detail = "开拓任务领取未提交"
                    return False
                receipt = TaskReceipt()
                continue
            with navigation.entrance_attempt():
                if stage == '开拓目标':
                    continue
                navigation.check_frame()
                if self.auto.click_element('开拓目标', 'text', include=False,
                                           crop=crop((1611, 879, 1716, 919)), is_log=self.is_log,
                                           action="verified_click", deadline=deadline):
                    navigation.sent()
                    stage = '开拓目标'
                    continue
                if stage == '新星开拓':
                    continue
                if self.auto.click_element('新星开拓', 'text', include=False,
                                           crop=crop((0, 758, 1920, 828)), is_log=self.is_log,
                                           action="verified_click", deadline=deadline):
                    navigation.sent()
                    stage = '新星开拓'
                    continue
                if stage == '战斗' and self.auto.click_element(
                        ['特别派遣', '特別派遣'], 'text', include=False, crop=crop((181, 468, 422, 541)),
                        is_log=self.is_log, action="verified_click", deadline=deadline):
                    navigation.sent()
                    stage = '特别派遣'
        if receipt is None and not self._lost_screen:
            self.fish_note = f"鱼饵已点{stage}，未确认下一页"
            self.logger.warning(self.fish_note)
        return False

    @raw_ocr()
    def receive_dormitory(self):
        """领取宿舍碎片。收取和退出各点一次，等新画面确认，所有阶段共用同一个超时。"""
        opened = collected = finished = exiting = False
        map_requested = pieces_requested = False
        deadline = time.monotonic() + 30
        navigation = NavigationCheck(self.auto)
        # 仅在本轮成功点过进出基地的按钮后容许短暂空帧。其余界面仍立即报错。
        loading_until = 0

        def scene_deadline():
            return loading_until

        for _ in self._frames("领取宿舍拼图", loading_until=scene_deadline):
            if not opened:
                with navigation.entrance_attempt():
                    if self.auto.is_home():
                        opened = self.auto.click_element('基地', 'text', include=False,
                                                         crop=(2130 / 2560, 913 / 1440, 2217 / 2560, 977 / 1440),
                                                         is_log=self.is_log)
                        if opened:
                            loading_until = min(deadline, time.monotonic() + 8)
                continue
            if finished:
                if self.auto.is_home():
                    return True
                if not exiting:
                    with navigation.entrance_attempt():
                        exiting = self.auto.click_element('退出', 'text', include=False,
                                                          crop=(2161 / 2560, 32 / 1440, 2250 / 2560, 94 / 1440),
                                                          action="base_exit", deadline=deadline, is_log=False)
                    if exiting:
                        loading_until = min(deadline, time.monotonic() + 8)
                        # 3D 场景卸载时会短暂黑屏。此处只等待且响应停止，不向加载帧补按键。
                        for _ in range(45):
                            self.auto.check_running()
                            time.sleep(.1)
                continue
            if collected:
                if _single_label(self.auto, PIECE_REWARD) == "获得信源断片":
                    thanks = _single_label(self.auto, PIECE_THANKS)
                    if re.fullmatch(r"谢谢[\u4e00-\u9fff·]{1,12}", thanks):
                        finished = self.auto.click_element(thanks, "text", include=False, need_ocr=False,
                                                           crop=crop(PIECE_THANKS), action="verified_click",
                                                           deadline=deadline, is_log=False)
                    continue
                if self.auto.click_element('谢谢', 'text', include=False,
                                           crop=(1138 / 2560, 1075 / 1440, 1418 / 2560, 1153 / 1440),
                                           action="verified_click", deadline=deadline, is_log=False):
                    finished = True
                    continue
                finished = bool(self.auto.find_element(['已经', '上线', '上限', '断片'], 'text',
                                                       crop=(979 / 2560, 687 / 1440, 1592 / 2560, 750 / 1440),
                                                       is_log=self.is_log))
                continue
            if _full_storage(self.auto):
                loading_until = 0
                # PC 满仓后按钮仍可用，不触发收取，也不消耗任何断片来腾出空间。
                finished = self.auto.click_element("取消", "text", include=False, crop=crop(PIECE_CANCEL),
                                                   action="verified_click", deadline=deadline, is_log=False)
                if finished:
                    self.logger.info("信源断片持有量已满，未收取")
                continue
            if self.auto.click_element("一键收取", "text", include=False, crop=crop(PIECE_COLLECT),
                                       action="verified_click", deadline=deadline, is_log=False):
                collected = True
                loading_until = 0
                time.sleep(1)
                continue
            if pieces_requested:
                continue
            with navigation.entrance_attempt():
                if not map_requested and (self.auto.find_element('Esc', 'text', crop=(57 / 2560, 117 / 1440, 127 / 2560, 157 / 1440),
                                           is_log=self.is_log)
                        or self.auto.find_element('Enter', 'text', crop=(9 / 2560, 1377 / 1440, 130 / 2560, 1431 / 1440),
                                                  is_log=self.is_log)):
                    map_requested = self.auto.open_base_map(deadline)
                    loading_until = 0
                    if not map_requested:
                        return False
                    continue
                pieces_requested = self.auto.click_element("剩余", "text", include=False, crop=crop((1540, 1011, 1630, 1072)),
                                                           action="verified_click", deadline=deadline, is_log=False)
                if pieces_requested:
                    loading_until = 0
        return False

    def redeem_code(self):
        """仅使用手动导入的兑换码。兑换界面的 OCR 详情不得写入日志。"""
        used = normalize_codes(config.used_codes.value)
        codes = [code for code in normalize_codes(config.import_codes.value) if code not in used]
        if not codes:
            self.logger.info("没有待提交的手动导入兑换码")
            return True

        frames = self._frames("提交兑换码", 120)
        for index, code in enumerate(codes):
            # 切换到下一项前先关闭旧弹窗，避免在同一输入框追加第二个码。
            if index and not self.auto.back_to_home():
                return False
            if not self._redeem_one(code, frames):
                return False
            used.append(code)
            config.set(config.used_codes, used.copy())
        self.logger.info(f"已处理全部 {len(codes)} 个手动导入兑换码")
        return True

    def _redeem_one(self, code, frames):
        stage = '主页'
        response_timeout = Timer(10)
        result = (733 / 1920, 473 / 1080, 1182 / 1920, 570 / 1080)
        for _ in frames:
            if stage == '主页':
                if self.auto.is_home() and self._click_position(1864, 33):
                    stage = '设置'
                continue
            if stage == '设置':
                if self.auto.find_element('游戏性设置', 'text', include=False,
                                          crop=(305 / 1920, 23 / 1080, 586 / 1920, 131 / 1080)):
                    if self._click_position(160, 760):
                        stage = '兑换入口'
                elif self.auto.find_element('其他设置', 'text', include=False,
                                            crop=(305 / 1920, 23 / 1080, 586 / 1920, 131 / 1080)):
                    stage = '兑换入口'
                continue
            if stage == '兑换入口':
                other_settings = self.auto.find_element('其他设置', 'text', include=False,
                                                        crop=(305 / 1920, 23 / 1080, 586 / 1920, 131 / 1080))
                targets = ['前往兑换', '兑换', '前往'] if other_settings else ['前往兑换']
                if self.auto.click_element(targets, 'text', include=False,
                                           crop=(1573 / 1920, 568 / 1080, 1793 / 1920, 660 / 1080)):
                    stage = '输入'
                continue

            if self.auto.find_element('频繁', 'text', crop=result):
                self.logger.warning("兑换操作频繁，已停止本轮提交，未将当前码标记为已使用")
                return False
            if stage == '等待结果':
                if self.auto.find_element(['无效', '过期', '失效', '错误', '失败'], 'text', crop=result):
                    self.logger.warning("兑换未成功，已停止提交，请检查手动导入的兑换码")
                    return False
                if (self.auto.find_element(['兑换成功', '已兑换', '已使用'], 'text', crop=result)
                        or self.auto.find_element('获得道具', 'text', include=False,
                                                  crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080))):
                    return True
                if response_timeout.reached():
                    self.logger.error("未识别到兑换结果，已停止提交，不重复输入")
                    return False
                continue

            if not self.auto.find_element(['礼品兑换', '兑换礼品', '兑换码', '礼包兑换', '兑换'], 'text',
                                          include=False, crop=(823 / 1920, 294 / 1080, 1105 / 1920, 409 / 1080)):
                continue
            if stage == '输入':
                if self._click_position(960, 506):
                    self.auto.type_string(code)
                    stage = '提交'
                continue
            if self.auto.click_element(['确定', '确认'], 'text', include=False,
                                       crop=(1290 / 1920, 714 / 1080, 1545 / 1920, 812 / 1080)):
                stage = '等待结果'
                response_timeout.start()
        return False


class FreeSuppliesModule(CollectSuppliesModule):
    """纯领取固定清单，不读取或改写自定义的可选项。"""

    free_only = True
