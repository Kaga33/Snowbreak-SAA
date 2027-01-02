import functools
import math
import threading
import time
from datetime import datetime, timedelta

import cv2
import win32clipboard
import win32con
import win32gui
from pywintypes import error as Win32Error

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    HomeTimeout,
    InputChanged,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    raw_text_required,
)
from app.common.image_utils import ImageUtils
from app.common.matcher import matcher
from app.common.screen_labels import crop, screen_labels
from app.common.signal_bus import signalBus
from app.common.utils import random_rectangle_point
from app.common.window_status import (
    CaptureError,
    WindowStatus,
    game_window_title,
    get_hwnd,
)
from app.modules.automation.day_refresh import DayRefresh
from app.modules.automation.input import Input
from app.modules.automation.screenshot import Screenshot
from app.modules.automation.timer import Timer
from app.modules.automation.window_input import WindowInput
from app.modules.ocr import ocr


def atoms(func):
    """停止后不再开始新的操作。已按下的按键和鼠标仍允许释放。"""

    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        self.check_running()
        return func(self, *args, **kwargs)

    return wrapper


class Automation:
    """
    自动化管理类，用于管理与游戏窗口相关的自动化操作。
    """

    # 诊断实例单独关闭调试画面信号。不要修改全局开关或影响其他任务。
    allow_debug_screenshots = True

    def __init__(self, window_title, window_class, logger):
        """
        :param window_title: 游戏窗口的标题。
        :param window_class: 是启动器还是游戏窗口
        :param logger: 用于记录日志的Logger对象，可选参数。
        """
        # 截图和输入使用同一个已核对窗口类的游戏窗口。
        self.window_title = window_title
        self.window_class = window_class
        # self.is_starter = window_class != config.LineEdit_game_class.value
        self.is_starter = False
        self.logger = logger
        self.hwnd = self.get_hwnd()
        self.screenshot_hwnd = self.hwnd
        self.screenshot = Screenshot(self.logger)
        # 当前截图
        self.current_screenshot = None
        # 保存状态机的第一张截图，为了让current_screenshot可以肆无忌惮的裁切
        self.first_screenshot = None
        self.scale_x = 1
        self.scale_y = 1
        self.relative_pos = None
        self.ocr_result = None

        self.running = True
        self.paused = False
        self.pause_event = threading.Event()  # 用来控制暂停

        self._init_input()

    def check_running(self):
        if self.paused and self.running:
            self.pause_event.wait()
        if not self.running:
            raise RuntimeError("已停止")

    def _init_input(self, *, keep_cursor=False):
        if keep_cursor:
            self.input_handler = WindowInput(self.hwnd, self.logger, self.check_running, self.window_title)
        else:
            self.input_handler = Input(self.hwnd, self.logger, self.check_running)

        def guarded(action):
            @functools.wraps(action)
            def send(*args, **kwargs):
                self.check_running()
                if (isinstance(self.input_handler, WindowInput) and action == self.input_handler.press_key
                        and self.input_handler.frame is None):
                    # “谢谢”和“接收”后原流程紧接 Esc。禁止沿用点击之前的窗口状态。
                    self.take_screenshot()
                return action(*args, **kwargs)
            return send

        for name in ("move_click", "mouse_click", "mouse_down", "mouse_scroll", "move_to", "press_key", "key_down"):
            setattr(self, name, guarded(getattr(self.input_handler, name)))
        self.mouse_up = self.input_handler.mouse_up
        self.key_up = self.input_handler.key_up

    def keep_cursor(self):
        self._init_input(keep_cursor=True)
        self.logger.info("已开启保持光标模式，点击时临时移动游戏窗口，不切换前台")

    @atoms
    def open_base_map(self, deadline):
        if isinstance(self.input_handler, WindowInput):
            return self.input_handler.open_base_map(self._consume_capture(), deadline)
        return self.verified_escape(deadline)

    @atoms
    def type_string(self, text):
        """
        向句柄窗口粘贴文本内容
        :param text: 需要粘贴的字符串
        :return:
        """
        win32clipboard.OpenClipboard()

        try:
            # 设置剪贴板内容
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(text, win32con.CF_UNICODETEXT)

            time.sleep(0.3)

            # 激活目标窗口
            # win32gui.SetForegroundWindow(self.hwnd)

            self.check_running()
            # 发送粘贴命令 (Shift+Insert)
            win32gui.PostMessage(self.hwnd, win32con.WM_KEYDOWN, win32con.VK_SHIFT, 0)
            win32gui.PostMessage(self.hwnd, win32con.WM_KEYDOWN, win32con.VK_INSERT, 0)
            win32gui.PostMessage(self.hwnd, win32con.WM_KEYUP, win32con.VK_INSERT, 0)
            win32gui.PostMessage(self.hwnd, win32con.WM_KEYUP, win32con.VK_SHIFT, 0)
        finally:
            # 关闭剪贴板
            win32clipboard.CloseClipboard()

    def get_hwnd(self):
        """根据传入的窗口名和类型确定可操作的句柄"""
        hwnd = get_hwnd(self.window_title, self.window_class)
        if hwnd:
            self.logger.info(f"找到窗口 {self.window_title} 的句柄为：{hwnd}")
            return hwnd
        else:
            raise CaptureError(WindowStatus.MISSING)

    @atoms
    def request_login_foreground(self) -> bool:
        """登录时仅向已连接的游戏请求一次前台。拒绝或尚未生效时由调用方等待。"""
        hwnd = self.hwnd

        def check_target():
            if (not hwnd or self.is_starter or self.window_class != "UnrealWindow"
                    or self.window_title not in (game_window_title(0), game_window_title(2))
                    or hwnd != self.hwnd or hwnd != self.screenshot_hwnd
                    or get_hwnd(self.window_title, self.window_class) != hwnd
                    or not win32gui.IsWindow(hwnd) or win32gui.GetClassName(hwnd) != self.window_class):
                raise CaptureError(WindowStatus.MISSING)
            if win32gui.IsIconic(hwnd):
                raise CaptureError(WindowStatus.MINIMIZED)
            if not win32gui.IsWindowVisible(hwnd):
                raise CaptureError(WindowStatus.MISSING)

        try:
            check_target()
            if win32gui.GetForegroundWindow() == hwnd:
                return True
            self.check_running()
            try:
                win32gui.SetForegroundWindow(hwnd)
            except (Win32Error, OSError):
                # Windows 可能拒绝激活，也可能是游戏已关闭或换窗。不能转向新句柄。
                check_target()
                raise
            check_target()
            return win32gui.GetForegroundWindow() == hwnd
        except (Win32Error, OSError) as exc:
            if getattr(exc, "winerror", None) in (6, 1400):
                raise CaptureError(WindowStatus.MISSING) from None
            return False
        finally:
            self.check_running()

    def is_home(self):
        """同一帧同时识别到两个主页锚点才允许执行依赖主页位置的操作。"""
        return (self._home_label("基地", (1598, 678, 1661, 736))
                and self._home_label("任务", (1452, 327, 1529, 376)))

    def _home_label(self, name, area):
        if self.find_element(name, "text", include=False, crop=crop(area)):
            return True
        if getattr(self, "first_screenshot", None) is None:
            return False
        # 登录、返回大厅和物资入口共用这一判据。同帧留边只读原文，文字中心仍须位于原位置。
        left, top, right, bottom = area
        padded = left - 24, top - 12, right + 24, bottom + 12
        with raw_ocr():
            rows = self.read_text_from_crop(crop=crop(padded), is_log=False)
        labels = screen_labels(self, rows, padded)
        if len(labels) != 1:
            return False
        text, score, x, y = labels[0]
        return text == name and .9 <= score <= 1 and left <= x <= right and top <= y <= bottom

    def verified_escape(self, deadline):
        """只对刚核对的当前帧返回一次。"""
        stamp = self._consume_capture()
        current = self.input_handler.last_input()
        if current is None:
            raise InputChanged("无法核对当前键鼠状态，已取消返回键")
        if stamp != current:
            raise StaleInput("返回主页时键鼠状态变化，已取消返回键")
        if time.monotonic() >= deadline:
            return False
        self.press_key('esc')
        return True

    def back_to_home(self, *, route=None):
        """指定返回路径时，由它独占所有普通导航，不对未知页补发通用操作。"""
        seconds = 15 if route is not None else 10
        timeout = Timer(seconds).start()
        deadline = time.monotonic() + seconds
        refresh = DayRefresh()
        missing = 0
        returning = cancelled = escaped = False
        navigation = NavigationCheck(self) if route is None else None
        while not timeout.reached():
            with raw_ocr():
                if self.take_screenshot() is None:
                    raise CaptureError(WindowStatus.FAILED)
            if self.is_home():
                return True
            was_sent = refresh.sent
            if refresh.update(self, deadline):
                missing = 0
                if refresh.sent and not was_sent:
                    # 实机跨日确认后会短暂黑屏。过渡期间不取图、不发输入，响应用户停止。
                    for _ in range(32):
                        self.check_running()
                        time.sleep(0.25)
                    timeout.reset()
                    deadline = time.monotonic() + seconds
                else:
                    time.sleep(0.4)
                continue
            if route is not None:
                with raw_ocr():
                    route.update(self, deadline)
                time.sleep(.3)
                continue
            if returning:
                # 主页键已经发出。切页时可能短暂显示旧页面或只显示背景，不再点图标或按 Esc。
                time.sleep(.3)
                continue
            try:
                with raw_ocr():
                    # 后台模式仍由每次操作的当帧时间戳约束，不能恢复被中断的输入。
                    if navigation.cursor is not None:
                        navigation.check_frame()
                    if self.click_element('app/resource/images/reward/home.png', 'image', threshold=0.5,
                                          crop=(1580 / 1920, 18 / 1080, 1701 / 1920, 120 / 1080),
                                          action="verified_click", deadline=deadline):
                        returning = True
                    elif not cancelled and self.click_element(
                            "取消", "text", include=False, action="verified_click", deadline=deadline,
                            crop=(463 / 1920, 728 / 1080, 560 / 1920, 790 / 1080)):
                        cancelled = True
                        missing = 0
                        navigation.sent()
                    elif not escaped and not cancelled:
                        missing += 1
                        if missing == 3 and time.monotonic() < deadline:
                            if navigation.cursor is not None:
                                navigation.check_frame()
                            escaped = self.verified_escape(deadline)
                            if escaped:
                                navigation.sent()
            except StaleInput:
                # 只处理按下之前的鼠标移动；已点主页、跨日确认和领奖回执不走这条路径。
                self._input_at_capture = None
                if not navigation.discard_stale(motion_only=not isinstance(self.input_handler, WindowInput)):
                    raise
                missing = 0
                continue
            # 点击取消或主页图标只代表发出操作，下一帧还需重新确认。
            time.sleep(0.5)
        if refresh.pending:
            raise HomeTimeout("跨日刷新后未确认游戏主页，已停止操作")
        raise HomeTimeout("未能确认已返回主页，停止后续操作")

    @atoms
    def take_screenshot(self, crop=(0, 0, 1, 1), is_interval=True):
        """截图失败时丢弃旧画面与 OCR 结果，避免按上一个页面的位置继续输入。"""
        self.first_screenshot = self.current_screenshot = self.relative_pos = None
        self.ocr_result = []
        self._input_at_capture = None
        driver = getattr(self, "input_handler", None)
        context = driver.before_capture() if isinstance(driver, WindowInput) else None
        stamp = (context[-1] if context else Input.last_input()) if raw_text_required.get() else None
        result = self.screenshot.screenshot(self.screenshot_hwnd, (0, 0, 1, 1), self.is_starter,
                                            is_interval=is_interval)
        if not result:
            raise CaptureError(getattr(self.screenshot, "failure", None))
        image, self.scale_x, self.scale_y, position = result
        current = image
        if crop != (0, 0, 1, 1):
            current, position = ImageUtils.crop_image(image, crop, self.hwnd)
        self.first_screenshot, self.current_screenshot, self.relative_pos = image, current, position
        self._input_at_capture = stamp
        if context is not None:
            driver.frame = context
        return result

    def calculate_positions(self, max_loc):
        """
        找到图片后计算相对位置，input_handler接收的均为相对窗口的相对坐标，所以这里要返回的也是相对坐标
        :param template:
        :param max_loc:匹配点左上角坐标(x,y,w,h)
        :return:
        """
        top_left = (
            int(max_loc[0] + self.relative_pos[0]),
            int(max_loc[1] + self.relative_pos[1]),
        )
        bottom_right = (
            top_left[0] + int(max_loc[2]),
            top_left[1] + int(max_loc[3]),
        )
        return top_left, bottom_right

    # def find_image_element(self, target, threshold, match_method=cv2.TM_SQDIFF_NORMED, extract=None, is_log=False):
    #     """
    #     寻找图像
    #     :param is_log:
    #     :param extract:
    #     :param match_method: 模版匹配使用的方法
    #     :param target: 图片路径
    #     :param threshold: 置信度
    #     :return: 左上，右下相对坐标，寻找到的目标的置信度
    #     """
    #     try:
    #         # 获取透明部分的掩码（允许模版图像有透明处理）
    #         mask = ImageUtils.get_template_mask(target)
    #         template = cv2.imread(target)  # 读取模板图片
    #         if mask is not None:
    #             matchVal, matchLoc = ImageUtils.match_template(self.current_screenshot, template, mask,
    #                                                            (self.scale_x, self.scale_y),
    #                                                            match_method=match_method, extract=extract)
    #         else:
    #             matchVal, matchLoc = ImageUtils.match_template(self.current_screenshot, template,
    #                                                            scale=(self.scale_x, self.scale_y),
    #                                                            match_method=match_method, extract=extract)
    #         if is_log:
    #             self.logger.debug(f"目标图片：{target.replace('app/resource/images/', '')} 相似度：{matchVal:.2f}")
    #         if not math.isinf(matchVal) and (threshold is None or matchVal >= threshold):
    #             top_left, bottom_right = self.calculate_positions(template, matchLoc)
    #             return top_left, bottom_right, matchVal
    #         if is_log:
    #             self.logger.debug(f"没有找到相似度大于 {threshold} 的结果")
    #     except Exception as e:
    #         # print(traceback.format_exc())
    #         self.logger.error(f"寻找图片出错：{e}")
    #     return None, None, None

    def find_image_element(self, template, threshold, match_method=cv2.TM_SQDIFF_NORMED, extract=None, is_log=False,
                           is_show=False):
        """
        寻找图像
        :param is_show:
        :param is_log:
        :param extract:
        :param match_method: 模版匹配使用的方法
        :param template: 模版图片路径
        :param threshold: 置信度
        :return: 左上，右下相对坐标，寻找到的目标的置信度
        """
        temp = self.current_screenshot
        if extract:
            letter = extract[0]
            thr = extract[1]
            temp = ImageUtils.extract_letters(temp, letter, thr)
        try:
            # ImageUtils.show_ndarray(temp, title="find_image_element")
            matches = matcher.match(template, temp, client_size=self.first_screenshot.shape[1::-1],
                                    threshold=threshold)
            if len(matches) >= 1:
                x, y, w, h, conf = matches[0]
                if conf >= threshold or threshold is None:
                    top_left, bottom_right = self.calculate_positions((x, y, w, h))
                    if is_log:
                        self.logger.debug(f"目标图片：{template.replace('app/resource/images/', '')} 相似度：{conf:.2f}")
                    return top_left, bottom_right, conf
                else:
                    if is_log:
                        self.logger.debug(
                            f"目标图片：{template.replace('app/resource/images/', '')} 相似度：{conf:.2f}，低于{threshold}")
            else:
                if is_log:
                    self.logger.debug(
                        f"目标图片：{template.replace('app/resource/images/', '')} 未找到匹配项")
            if is_show:
                for idx, (x, y, w, h, conf) in enumerate(matches):
                    cv2.rectangle(temp,
                                  (x, y),
                                  (x + w, y + h),
                                  (0, 255, 0), 2)
                    text = f"{conf:.2f}"
                    cv2.putText(temp, text,
                                (x, y - 5),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.5, (0, 255, 0), 2)
                # 显示最终结果
                ImageUtils.show_ndarray(temp)
        except Exception as e:
            # print(traceback.format_exc())
            self.logger.error(f"寻找图片出错：{e}")
        return None, None, None

    @atoms
    def perform_ocr(self, extract: list = None, image=None, is_log=False):
        """执行OCR识别，并更新OCR结果列表。如果未识别到文字，保留ocr_result为一个空列表。"""
        try:
            # image=None时
            if image is None:
                # ImageUtils.show_ndarray(self.current_screenshot)
                self.ocr_result = ocr.run(self.current_screenshot, extract, is_log=is_log)
            # 传入特定的图片进行ocr识别
            else:
                # ImageUtils.show_ndarray(image)
                self.ocr_result = ocr.run(image, extract, is_log=is_log)
            if not self.ocr_result:
                # self.logger.info(f"未识别出任何文字")
                self.ocr_result = []
        except Exception as e:
            # print(traceback.format_exc())
            self.logger.error(f"OCR识别失败：{e}")
            self.ocr_result = []
            raise

    def calculate_text_position(self, result):
        """
        计算文本所在的相对位置
        :param result: 格式=['适龄提示', 1.0, [[10.0, 92.0], [71.0, 106.0]]],单条结果
        :return: 左上，右下相对坐标
        """
        result_pos = result[2]
        result_width = result_pos[1][0] - result_pos[0][0]
        result_height = result_pos[1][1] - result_pos[0][1]

        # self.relative_pos格式：(800, 480, 1600, 960),转回用户尺度后再加相对窗口坐标
        top_left = (
            self.relative_pos[0] + result_pos[0][0],
            self.relative_pos[1] + result_pos[0][1]
        )
        bottom_right = (
            top_left[0] + result_width,
            top_left[1] + result_height,
        )
        # print(f"{top_left=}")
        # print(f"{bottom_right=}")
        return top_left, bottom_right

    def is_text_match(self, text, targets, include):
        """
        判断文本是否符合搜索条件，并返回匹配的文本。
        :param text: OCR识别出的文本。
        :param targets: 目标文本列表。
        :param include: 是否包含目标字符串。
        :return: (是否匹配, 匹配的目标文本)
        """
        if include:
            for target in targets:
                if target in text:
                    return True, target  # 直接返回匹配成功及匹配的目标文本
            return False, None  # 如果没有匹配，返回False和None
        else:
            return text in targets, text if text in targets else None

    def search_text_in_ocr_results(self, targets, include):
        """从ocr识别结果中找目标文字"""
        for result in self.ocr_result:
            match, matched_text = self.is_text_match(result[0], targets, include)
            if match:
                # self.matched_text = matched_text  # 更新匹配的文本变量
                # self.logger.info(f"目标文字：{matched_text} 相似度：{result[1]:.2f}")
                return self.calculate_text_position(result)
        # self.logger.info(f"目标文字：{', '.join(targets)} 未找到匹配文字")
        return None, None

    def find_text_element(self, target, include, need_ocr=True, extract=None, is_log=False):
        """

        :param is_log:
        :param target:
        :param include:
        :param need_ocr:
        :param extract: 是否提取文字，[(文字rgb颜色),threshold数值]
        :return:
        """
        target_texts = [target] if isinstance(target, str) else list(target)  # 确保目标文本是列表格式
        if need_ocr:
            self.perform_ocr(extract, is_log=is_log)
        return self.search_text_in_ocr_results(target_texts, include)

    @atoms
    def find_element(self, target, find_type: str, threshold: float = 0.5, crop: tuple = (0, 0, 1, 1),
                     take_screenshot=False, include: bool = True, need_ocr: bool = True, extract: list = None,
                     match_method=cv2.TM_SQDIFF_NORMED, is_log=False):
        """
        寻找元素
        :param is_log: 是否显示详细日志
        :param match_method: 模版匹配方法（已废弃：目前的方案是用特征匹配）
        :param target: 寻找目标，图像路径或文字
        :param find_type: 寻找类型
        :param threshold: 置信度
        :param crop: 截图区域，take_screenshot为任何值crop都生效，为true时直接得到裁剪后的截图，为false时将根据crop对current_screenshot进行二次裁剪
        :param take_screenshot: 是否截图
        :param include: 是否允许target含于ocr结果
        :param need_ocr: 是否ocr
        :param extract: 是否使截图转换成白底黑字，只有find_type=="text"且需要ocr的时候才生效，[(文字rgb颜色),threshold数值]
        :return: 查找成功返回（top_left,bottom_right），失败返回None
        """
        top_left = bottom_right = image_threshold = None
        if take_screenshot:
            # 调用take_screenshot更新self.current_screenshot,self.scale_x,self.scale_y,self.relative_pos
            screenshot_result = self.take_screenshot(crop)
            if not screenshot_result:
                return None
        else:
            # 不截图的时候做相应的裁切，使外部可以不写参数
            if self.current_screenshot is not None:
                # 更新当前裁切后的截图和相对位置坐标
                # ImageUtils.show_ndarray(self.first_screenshot, 'before_current')
                self.current_screenshot, self.relative_pos = ImageUtils.crop_image(self.first_screenshot, crop,
                                                                                   self.hwnd)
                # ImageUtils.show_ndarray(self.current_screenshot, 'after_current')
            else:
                return None
        if self.allow_debug_screenshots and config.showScreenshot.value:
            signalBus.showScreenshot.emit(self.current_screenshot)
        if find_type in ['image', 'text', 'image_threshold']:
            if find_type == 'image':
                top_left, bottom_right, image_threshold = self.find_image_element(target, threshold,
                                                                                  match_method=match_method,
                                                                                  extract=extract, is_log=is_log)
            elif find_type == 'text':
                top_left, bottom_right = self.find_text_element(target, include, need_ocr, extract, is_log)
            if top_left and bottom_right:
                if find_type == 'image_threshold':
                    return image_threshold
                return top_left, bottom_right
        else:
            raise ValueError(f"错误的类型{find_type}")
        return None

    @atoms
    def click_element_with_pos(self, pos, action="move_click", offset=(0, 0), n=3, *, deadline=None):
        """
        根据左上和右下坐标确定点击位置并执行点击
        :param pos: （top_left,bottom_right） or (x,y)
        :param action: 执行的动作类型
        :param offset: x,y的偏移量
        :param n: 聚拢值，越大越聚拢
        :param deadline: 单调时钟截止时间，等待鼠标空闲也计时。
        :return: 是否已发出操作
        """
        if not pos or (deadline is not None and time.monotonic() >= deadline):
            return False
        if isinstance(pos[0], int):
            x, y = pos
        else:
            x, y = random_rectangle_point(pos, n)  # 范围内正态分布取点
        # print(f"{x=},{y=}")
        # 加上手动设置的偏移量
        click_x = x + offset[0]
        click_y = y + offset[1]
        # print(f"{x=},{y=}")
        # 动作到方法的映射
        action_map = {
            "mouse_click": self.mouse_click,
            "down": self.mouse_down,
            "move": self.move_to,
        }
        options = {} if deadline is None else {"deadline": deadline}
        if action in ("verified_click", "base_exit"):
            if action == "base_exit" and isinstance(self.input_handler, WindowInput):
                options["base_exit"] = True
            options["confirmed_input"] = self._consume_capture()
            action = "move_click"
        if action == "move_click":
            return self.move_click(click_x, click_y, **options) is not False
        if action in action_map:
            action_map[action](click_x, click_y)
            # print(f"点击{click_x},{click_y}")
        else:
            raise ValueError(f"未知的动作类型: {action}")
        return True

    def _consume_capture(self):
        stamp = getattr(self, "_input_at_capture", None)
        if stamp is None or not raw_text_required.get():
            raise ConfirmationInterrupted("没有有效的确认画面，已取消输入")
        self._input_at_capture = None
        return stamp

    def verified_scroll(self, x, y, delta, *, deadline):
        """滚轮与按钮一样，只允许用已核对的当前帧操作一次。"""
        return self.mouse_scroll(x, y, delta, time_out=1.2, confirmed_input=self._consume_capture(),
                                 deadline=deadline) is not False

    def click_element(self, target, find_type: str, threshold: float = 0.5, crop: tuple = (0, 0, 1, 1),
                      take_screenshot=False, include: bool = True, need_ocr: bool = True, extract: list = None,
                      action: str = 'move_click', offset: tuple = (0, 0), n: int = 3,
                      match_method=cv2.TM_SQDIFF_NORMED, is_log=False, deadline=None):
        """
        寻找目标位置，并在位置做出对应action
        :param deadline: 可选的单调时钟截止时间，识别或等待鼠标空闲超时则放弃点击。
        :param is_log:
        :param match_method: 模版匹配方法（已废弃：目前使用特征匹配）
        :param n: 正态分布随机获取点的居中程度，越大越居中
        :param target: 寻找目标
        :param find_type: 寻找类型
        :param threshold: 置信度
        :param crop: 截图区域，take_screenshot为任何值crop都生效，为true时直接得到裁剪后的截图，为false时将根据crop对current_screenshot进行二次裁剪
        :param take_screenshot: 是否截图
        :param include: 是否允许target含于ocr结果
        :param need_ocr: 是否ocr
        :param extract: 是否使截图转换成白底黑字，只有find_type=="text"且需要ocr的时候才生效，[(文字rgb颜色),threshold数值]
        :param action: 默认假后台点击，可选'mouse_click','mouse_down','move','move_click'
        :param offset: 点击位置偏移量，默认不偏移
        :return:
        """
        coordinates = self.find_element(target, find_type, threshold, crop, take_screenshot, include, need_ocr, extract,
                                        match_method, is_log)
        # print(f"{coordinates=}")
        if not coordinates or (deadline is not None and time.monotonic() >= deadline):
            return False
        if deadline is None:
            return self.click_element_with_pos(coordinates, action, offset, n)
        return self.click_element_with_pos(coordinates, action, offset, n, deadline=deadline)

    @atoms
    def find_target_near_source(self, target, source_pos, need_update_ocr: bool = True, crop=(0, 0, 1, 1), include=True,
                                n=30, is_log=False):
        """
        查找距离源最近的目标文本的中心坐标。
        :param is_log:
        :param n: 聚拢度
        :param include: 是否包含
        :param target:目标文本
        :param need_update_ocr: 是否需要重新截图更新self.ocr_result
        :param crop: 截图区域,只有need_update_ocr为true时才生效
        :param source_pos:源的位置坐标，用于计算与目标的距离,格式：（x,y）
        :return:相对窗口的最近目标文本的中心坐标，格式(x,y)
        """
        target_texts = [target] if isinstance(target, str) else list(target)  # 确保目标文本是列表格式
        min_distance = float('inf')
        target_pos = None
        if need_update_ocr:
            # 更新self.current_screenshot
            self.take_screenshot(crop)
            # 更新self.ocr_result
            self.perform_ocr(is_log=is_log)
        for result in self.ocr_result:
            text = result[0]
            match, matched_text = self.is_text_match(text, target_texts, include)
            if match:
                # 计算出相对屏幕的坐标后再计算中心坐标，用于后续与传入的source_pos计算距离
                result_x, result_y = random_rectangle_point(self.calculate_text_position(result), n)
                # 计算距离
                distance = math.sqrt((source_pos[0] - result_x) ** 2 + (source_pos[1] - result_y) ** 2)
                if distance < min_distance:
                    min_distance = distance
                    target_pos = (result_x, result_y)
        if target_pos is None:
            # self.logger.error(f"目标文字：{target_texts} 未找到匹配文字")
            return None, min_distance
        return target_pos, min_distance

    def stop(self):
        self.running = False
        self.pause_event.set()

    def reset(self):
        self.running = True
        self.resume()

    def pause(self):
        self.paused = True
        # 清除事件，线程会暂停
        self.pause_event.clear()

    def resume(self):
        self.paused = False
        # 设置事件，线程会继续
        self.pause_event.set()

    def get_crop_form_first_screenshot(self, crop=(0, 0, 1, 1), is_resize=False):
        """
        从完整图中裁剪出局部图
        :param crop:
        :param is_resize:
        :return:
        """
        crop_image, _ = ImageUtils.crop_image(self.first_screenshot, crop, self.hwnd)
        if self.allow_debug_screenshots and config.showScreenshot.value:
            signalBus.showScreenshot.emit(crop_image)
        if is_resize:
            crop_image = ImageUtils.resize_image(crop_image, (self.scale_x, self.scale_y))
        return crop_image

    @atoms
    def read_text_from_crop(self, crop=(0, 0, 1, 1), extract=None, is_screenshot=False, is_log=False):
        """
        通过crop找对应的文本内容
        :param is_log:
        :param crop: 查找区域
        :param extract: 指定提取背景
        :param is_screenshot: 是否截图
        :return: ocr识别内容（格式化后的）
        """
        if is_screenshot:
            self.take_screenshot()
        crop_image, _ = ImageUtils.crop_image(self.first_screenshot, crop, self.hwnd)
        # ImageUtils.show_ndarray(crop_image)
        self.perform_ocr(image=crop_image, extract=extract, is_log=is_log)
        return self.ocr_result

    @atoms
    def find_image_and_count(self, target, template: str, threshold=0.6, extract=None, is_show=False, is_log=False):
        """在屏幕截图中查找与目标图片相似的图片，并计算匹配数量。

        参数:
        - target: 背景图片。
        - template: 模板图片路径(str)。
        - threshold: 匹配阈值。
        - extract: 是否提取目标颜色，[(对应的rgb颜色),threshold数值]

        返回:
        - 匹配的数量，或在出错时返回 None。
        """
        try:
            client_size = None
            if isinstance(target, str):
                target = ImageUtils.read_image(target)
            elif self.first_screenshot is not None:
                client_size = self.first_screenshot.shape[1::-1]
            temp = target
            if extract:
                letter = extract[0]
                thr = extract[1]
                temp = ImageUtils.extract_letters(temp, letter, thr)
            # ImageUtils.show_ndarray(temp, title="find_image_and_count")
            matches = matcher.match(template, temp, client_size=client_size)
            if is_log:
                if len(matches) > 0:
                    for i in range(len(matches)):
                        x, y, w, h, conf = matches[i]
                        self.logger.debug(f"目标图片：{template.replace('app/resource/images/', '')} 相似度：{conf:.2f}")
                self.logger.debug(f"图片{template.replace('app/resource/images/', '')} 个数为 {len(matches)}")
            if is_show:
                for idx, (x, y, w, h, conf) in enumerate(matches):
                    cv2.rectangle(temp,
                                  (x, y),
                                  (x + w, y + h),
                                  (0, 255, 0), 2)
                    text = f"{conf:.2f}"
                    cv2.putText(temp, text,
                                (x, y - 5),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.5, (0, 255, 0), 2)
                # 显示最终结果
                ImageUtils.show_ndarray(temp)
            return len(matches)
        except Exception as e:
            # print(traceback.format_exc())
            self.logger.error(f"寻找图片并计数出错：{e}")
            return None

    def calculate_power_time(self):
        """
        识别并计算当前体力值，然后计算出恢复时间
        :return: 返回体力回满的时间字符串
        """
        ocr_result = self.read_text_from_crop(crop=(900 / 1920, 0, 1076 / 1920, 70 / 1080))
        try:
            text = ocr_result[0][0]
            if "/" in text:
                num = int(text.split("/")[0])
                # 获取当前时间
                now = datetime.now()
                if num >= 240:
                    return now.strftime('%m-%d %H:%M')
                # 计算要增加的分钟数
                minutes_to_add = max(0, 6 * (240 - num))

                # 计算未来时间
                future_time = now + timedelta(minutes=minutes_to_add)
                # 格式化为 '月-日 时:分' 的字符串
                formatted_time = future_time.strftime('%m-%d %H:%M')

                return formatted_time
            else:
                self.logger.error(f"识别结果出错：{text}")
                return None
        except Exception as e:
            self.logger.error(f"未识别出体力：{e}")
            return None


if __name__ == '__main__':
    pass
