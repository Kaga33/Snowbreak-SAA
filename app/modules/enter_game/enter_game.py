import time

import cv2
import numpy as np

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    InputChanged,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    wait_for_idle,
)
from app.common.image_utils import ImageUtils
from app.common.screen_labels import crop, screen_labels
from app.common.window_status import CaptureError, WindowStatus, quiet_blank
from app.modules.automation.timer import Timer
from app.modules.enter_game.calendar_popup import read_calendar

LOGIN_SECONDS = 180
CALENDAR_WAIT_SECONDS = 10
START_AREA = (700, 828, 1220, 1044)
START_LABELS = ("开始游戏", "点击开始游戏")
LOGIN_DIALOG = crop((510, 265, 1410, 828))
BLOCKED = ("确定", "确认", "取消", "重试", "重新登录", "连接失败", "断开连接", "退出游戏", "购买", "充值", "付费")
ITEM_TITLE = crop((824, 0, 1089, 129))
NOTICE_TITLE = crop((235, 60, 1270, 330))
NOTICE_CLOSE = crop((1271, 88, 1890, 367))
CLOSE_IMAGE = "app/resource/images/start_game/newbird_cancel.png"


def _start_button(auto):
    """宽一些的识别框避免截字，只有底部中央的完整按钮能授权点击。"""
    rows = auto.read_text_from_crop(crop=crop(START_AREA), is_log=False)
    labels = screen_labels(auto, rows, START_AREA)
    parts = sorted((row for row in labels if row[0] in (*START_LABELS, "开始", "游戏")), key=lambda row: row[2])
    if not all(.9 <= row[1] <= 1 for row in parts):
        return None
    if len(parts) == 1 and parts[0][0] in START_LABELS:
        name, _, x, y = parts[0]
    elif len(parts) == 2 and (parts[0][0], parts[1][0]) == ("开始", "游戏"):
        (_, _, left, ly), (_, _, right, ry) = parts
        if not (30 <= right - left <= 125 and abs(ly - ry) <= 12):
            return None
        name, x, y = "开始游戏", (left + right) / 2, (ly + ry) / 2
    else:
        return None
    if abs(x - 960) > 90 or not 875 <= y <= 1010:
        return None
    if any(row not in parts and abs(row[2] - x) < 175 and abs(row[3] - y) < 33 for row in labels):
        return None
    if any(word in text for text, *_ in labels for word in BLOCKED):
        return None
    # 断线等提示可能不挡住底部文字。不能透过对话框点登录。
    if auto.find_element(BLOCKED, "text", crop=LOGIN_DIALOG, is_log=False):
        return None
    return name, x, y


class EnterGameModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = True
        self.report_detail = ""
        self.login_progress = ""
        self.on_login_progress = None

    def _progress(self, text):
        """只传递固定阶段文案，停止时保留最近一步，不记录原始识别内容。"""
        if self.login_progress != text:
            self.login_progress = text
            self.logger.info(text)
            if self.on_login_progress:
                self.on_login_progress(text)

    def run(self):
        self.report_detail = ""
        self.is_log = config.isLog.value
        return self.handle_game()

    def handle_starter_new(self):
        """
        处理官方新启动器启动器窗口部分
        :return:
        """
        timeout = Timer(20).start()
        while not timeout.reached():
            self.report_detail = "启动器截图失败，请检查启动器窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("启动器截图失败")
                return False

            self.report_detail = "未确认游戏运行，请检查启动器"
            if self.auto.find_element('游戏运行中', 'text', crop=(0.5, 0.5, 1, 1), is_log=self.is_log):
                self.report_detail = "启动器显示游戏运行中"
                return True
            # 对截图内容做对应处理
            if self.auto.click_element('开始游戏', 'text', crop=(0.5, 0.5, 1, 1), action='move_click',
                                       is_log=self.is_log):
                # self.logger.info("游戏无需更新或更新完毕")
                continue
            if self.auto.find_element('正在更新', 'text', crop=(0.5, 0.5, 1, 1), is_log=self.is_log):
                # 还在更新
                time.sleep(5)
                continue
            if self.auto.click_element('继续更新', 'text', crop=(0.5, 0.5, 1, 1), action='mouse_click',
                                       is_log=self.is_log):
                time.sleep(5)
                continue
            if self.auto.click_element('更新', 'text', include=False, crop=(0.5, 0.5, 1, 1), action='mouse_click',
                                       is_log=self.is_log):
                time.sleep(2)
                self.logger.info("需要更新")
                continue
        self.report_detail = "启动游戏超时，请检查启动器更新进度"
        self.logger.error("启动器开始游戏超时")
        return False

    def _close_icon(self, deadline, *, notice=False):
        # 4K 下把画面缩小一半会让奇数坐标的图标与背景混合。先按当前客户区放大模板，
        # 保留本帧原始像素及位置。若有两个不同的关闭图标，不能按匹配顺序任选一个。
        frame = getattr(self.auto, "first_screenshot", None)
        if isinstance(frame, np.ndarray):
            if frame.ndim != 3 or frame.shape[2] != 3 or frame.dtype != np.uint8:
                return False
            height, width = frame.shape[:2]
            if height < 360 or abs(width / height - 16 / 9) > .02:
                return False
            left, top, right, bottom = (int(f * size) for f, size in zip(NOTICE_CLOSE, (width, height) * 2))
            region = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
            icon = ImageUtils.read_image(CLOSE_IMAGE, cv2.IMREAD_GRAYSCALE)
            icon = cv2.resize(icon, None, fx=width / 1920, fy=height / 1080)
            h, w = icon.shape
            scores = ImageUtils.template_scores(region, icon, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (x, y) = cv2.minMaxLoc(scores)
            if peak >= .95:
                scores[max(0, y - h // 2):y + h // 2 + 1, max(0, x - w // 2):x + w // 2 + 1] = 0
                if cv2.minMaxLoc(scores)[1] >= .9:
                    return False
                point = left + x + w // 2, top + y + h // 2
                return self.auto.click_element_with_pos(point, action="verified_click", deadline=deadline)
        # 界面缩放与客户区比例不同时，保留原有的文字和多尺度模板核对。
        if notice and self.auto.click_element(["X", "x", "×"], "text", include=False, crop=NOTICE_CLOSE,
                                              action="verified_click", deadline=deadline):
            return True
        return self.auto.click_element(CLOSE_IMAGE, "image", crop=NOTICE_CLOSE, threshold=.7 if notice else .8,
                                       action="verified_click", deadline=deadline)

    def _wait_before_start(self, deadline):
        """只在尚未按下时调用。等待也计入登录总时限，返回后重新截图核对。"""
        self._progress("等待键鼠静置，重新核对登录页")
        stamp = wait_for_idle(self.auto, timeout=min(5, deadline - time.monotonic()), quiet=.6,
                              foreground=self.auto.hwnd)
        if stamp is None:
            raise ConfirmationInterrupted("等待登录时无法核对键鼠状态")
        check = NavigationCheck(self.auto, stamp)
        if check.cursor is None:
            raise InputChanged("重新核对登录时游戏已失去焦点")
        return check

    def _activate_login(self, deadline):
        """每轮只请求一次前台。Windows 未同意时，等待用户切换，不发送键鼠。"""
        self._progress("正在切换到游戏前台")
        self.auto.request_login_foreground()
        next_probe = time.monotonic() + 1
        while time.monotonic() < deadline:
            self.auto.check_running()
            if NavigationCheck(self.auto).cursor is not None:
                return self._wait_before_start(deadline)
            self._progress("请按 Alt+Tab 切到游戏前台，松开键鼠")
            # 用户可能在等待期间关闭或最小化游戏，不能一直显示“切到前台”。
            if time.monotonic() >= next_probe:
                try:
                    with quiet_blank():
                        if self.auto.take_screenshot() is None:
                            raise CaptureError(WindowStatus.FAILED)
                except CaptureError as exc:
                    if exc.status is not WindowStatus.BLANK:
                        raise
                next_probe = time.monotonic() + 1
            time.sleep(.2)
        return None

    @raw_ocr()
    def handle_game(self):
        """启动和进大厅共用一个截止时间。仅登录期间允许等待加载空帧。"""
        deadline = time.monotonic() + LOGIN_SECONDS
        timeout = Timer(LOGIN_SECONDS).start()
        previous = start_check = None
        blank = started = False
        foreground_seen = False
        clicked_at = None
        item_sent = notice_sent = icon_sent = False
        calendar_visible = calendar_sent = False
        calendar_pair = None
        self._progress("正在确认登录页和游戏大厅")
        while not timeout.reached():
            # 空帧、其他弹窗或一次漏读都会打断日历的连续确认，不能重置已发出的 Esc。
            last_calendar, calendar_pair = calendar_pair, None
            self.report_detail = "点击开始游戏后截图失败，请检查游戏窗口" if started else "登录截图失败，请检查游戏窗口"
            try:
                with quiet_blank():
                    frame = self.auto.take_screenshot()
            except CaptureError as exc:
                if exc.status is not WindowStatus.BLANK:
                    raise
                frame = None
                if not blank:
                    self.logger.info("游戏画面暂时为空，等待加载，期间不会点击")
                blank = True
            else:
                blank = False
                if frame is None:
                    self.logger.error("登录时截图失败")
                    return False
            if time.monotonic() >= deadline:
                break

            # 传统输入必须等到游戏处于前台。保持光标时由窗口驱动核对原游戏与当前桌面状态。
            focus = NavigationCheck(self.auto)
            if focus.cursor is None:
                if foreground_seen:
                    self.report_detail = self.login_progress + "，游戏已失去前台，停止输入"
                    raise InputChanged(self.report_detail)
                self.report_detail = "等待游戏切到前台，未点击开始游戏"
                start_check = self._activate_login(deadline)
                if start_check is None:
                    self.report_detail = "等待游戏前台超时，未点击开始游戏，请用 Alt+Tab 切到游戏"
                    self.logger.error(self.report_detail)
                    return False
                foreground_seen = True
                previous = None
                # 切换可能改变窗口尺寸、内容和键鼠状态，只用切换后的新帧。
                continue
            foreground_seen = True
            if blank:
                self._progress("已点击开始游戏，等待画面恢复" if started else "等待登录画面加载")
                previous = start_check = None
                time.sleep(.3)
                continue

            self.report_detail = "未确认游戏主页，请检查登录界面"
            calendar_visible, signature = read_calendar(self.auto)
            item = self.auto.find_element("获得道具", "text", crop=ITEM_TITLE, include=False)
            notice = not item and self.auto.find_element(
                ["公告", "游戏公告", "更新公告", "活动公告", "系统公告"], "text", crop=NOTICE_TITLE, include=False)
            if calendar_visible:
                previous = start_check = None
                if not calendar_sent:
                    self._progress("正在核对活动日历")
                    self.report_detail = "活动日历核对中断，未按返回键"
                    if signature and not (item or notice or self.auto.find_element(
                            BLOCKED, "text", crop=LOGIN_DIALOG, is_log=False)):
                        if time.monotonic() >= deadline:
                            break
                        if last_calendar and last_calendar[0] == signature:
                            last_calendar[1].check_frame()
                            self.report_detail = "活动日历返回中断，请核对当前画面"
                            if not self.auto.verified_escape(deadline):
                                break
                            calendar_sent = True
                            deadline = min(deadline, time.monotonic() + CALENDAR_WAIT_SECONDS)
                            self._progress("已在活动日历按一次 Esc，等待大厅")
                        else:
                            focus.check_frame()
                            calendar_pair = signature, focus
                time.sleep(.3)
                continue
            if item:
                # 关闭后要等标题消失，再从新截图确认主页。相同提示卡住时不连点。
                self._progress("已点击开始游戏，等待道具提示关闭" if started else "等待登录道具提示关闭")
                if not item_sent:
                    focus.check_frame()
                    item_sent = self.auto.click_element("获得道具", "text", crop=ITEM_TITLE, include=False,
                                                        need_ocr=False, action="verified_click", deadline=deadline)
                previous = start_check = None
                time.sleep(.3)
                continue
            # 公告可能先于“开始游戏”出现，也可能遮住它。未确认关闭前不操作底下的页面。
            if notice:
                self._progress("已点击开始游戏，等待公告关闭" if started else "等待登录公告关闭")
                if not notice_sent and not icon_sent:
                    focus.check_frame()
                    notice_sent = self._close_icon(deadline, notice=True)
                    if started and notice_sent:
                        icon_sent = True
                previous = start_check = None
                time.sleep(.3)
                continue
            if self.auto.is_home():
                if NavigationCheck(self.auto).cursor is None:
                    self.report_detail = "确认大厅时游戏失去前台，已停止"
                    raise InputChanged(self.report_detail)
                if time.monotonic() >= deadline:
                    break
                self.report_detail = "已确认游戏主页"
                self._progress("已进入游戏")
                return True
            if calendar_sent:
                # 关闭动画可能短暂丢失表头，不能回到开始按钮或通用关闭图标的分支。
                self._progress("已在活动日历按一次 Esc，等待大厅")
                time.sleep(.3)
                continue

            button = _start_button(self.auto)
            if time.monotonic() >= deadline:
                break
            if not started and button:
                name, x, y = button
                self._progress("已识别开始游戏，正在核对按钮位置")
                self.report_detail = "开始游戏按钮核对中断，未点击"
                if getattr(self.auto, "_input_at_capture", None) is None:
                    raise ConfirmationInterrupted("无法核对开始游戏时的键鼠状态")
                scale = (self.auto.scale_x, self.auto.scale_y)
                if start_check is None:
                    start_check = focus
                try:
                    start_check.check_frame()
                    if previous:
                        (last_name, last_x, last_y), last_scale = previous
                        # 四字和六字按钮不能互相佐证，切换分辨率后也须重新核对两帧。
                        if (last_scale == scale and last_name == name
                                and abs(last_x - x) <= 12 and abs(last_y - y) <= 12):
                            point = (round(x / self.auto.scale_x), round(y / self.auto.scale_y))
                            if not self.auto.click_element_with_pos(point, action="verified_click", deadline=deadline):
                                break
                            started = True
                            clicked_at = time.monotonic()
                except StaleInput:
                    previous = None
                    start_check = self._wait_before_start(deadline)
                    continue
                if started:
                    # 只有真正提交开始游戏才进入新阶段。一帧漏读标题不能重置已发出的关闭操作。
                    item_sent = notice_sent = False
                    self._progress("已点击开始游戏，等待大厅")
                previous = button, scale
            else:
                previous = start_check = None
                if not started:
                    self._progress("等待完整的开始游戏按钮或大厅")
                elif button and time.monotonic() - clicked_at >= 6:
                    self._progress("已点击开始游戏，仍在登录页，未重复点击")
                else:
                    self._progress("已点击开始游戏，等待大厅")
                # 登录后只认右上方的关闭图标，孤立的 X、游戏名或半个按钮均不触发输入。
                if started and not button and not icon_sent:
                    focus.check_frame()
                    icon_sent = self._close_icon(deadline)
            time.sleep(.3)

        stage = "已点击开始游戏，" if started else ""
        if blank:
            self.report_detail = stage + "登录等待画面恢复超时，请检查游戏窗口"
            self.logger.error(self.report_detail)
            raise CaptureError(WindowStatus.BLANK)
        if calendar_sent:
            self.report_detail = "活动日历已按一次 Esc，等待游戏主页超时，请手动检查"
        elif calendar_visible:
            self.report_detail = "未能连续确认活动日历，未按返回键，请手动检查"
        else:
            self.report_detail = (stage or "未点击开始游戏，") + "等待游戏主页超时，请检查登录和弹窗"
        self.logger.error(self.report_detail)
        return False
