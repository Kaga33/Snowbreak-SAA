import ctypes

import win32con
import win32gui

from app.common.config import config
from app.common.logger import logger
from app.common.window_status import CaptureError, WindowStatus, game_window_title
from app.modules.automation.automation import Automation


class BaseTask:
    def __init__(self):
        self.logger = logger
        self.auto = None
        self.original_window_rect = None
        self.connection_failure = None

    def run(self):
        pass

    def stop(self):
        self.auto.stop()

    def determine_screen_ratio(self, hwnd):
        """判断句柄对应窗口是否为16:9"""
        # 获取窗口客户区尺寸（不含边框和标题栏）
        client_rect = win32gui.GetClientRect(hwnd)
        client_width = client_rect[2] - client_rect[0]
        client_height = client_rect[3] - client_rect[1]

        minimized = win32gui.IsIconic(hwnd)
        if client_width <= 0 or client_height <= 0 or minimized:
            self.connection_failure = WindowStatus.MINIMIZED if minimized else WindowStatus.RESIZED
            self.logger.warning(self.connection_failure.title)
            return False

        def standard_ratio(width, height):
            return height > 0 and abs(width / height / (16 / 9) - 1) <= 0.01

        self.logger.info("游戏画面尺寸 %d × %d", client_width, client_height)
        if standard_ratio(client_width, client_height):
            return True
        if not config.autoScaling.value:
            self.connection_failure = WindowStatus.RESIZE_FAILED
            self.logger.warning("自动缩放未开启，请手动调整窗口比例为 16:9")
            return False

        ctypes.windll.user32.SetProcessDPIAware()
        # 只记录本次任务确实需要还原的窗口，避免把另一轮或另一机器的坐标写入配置。
        original = win32gui.GetWindowRect(hwnd)
        left, top, right, bottom = original
        extra_width = right - left - client_width
        extra_height = bottom - top - client_height
        cancelled = getattr(self, "cancelled", None)
        if cancelled is not None and cancelled.is_set():
            return False
        try:
            win32gui.SetWindowPos(
                hwnd, win32con.HWND_TOP, left, top, 1920 + extra_width, 1080 + extra_height,
                win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE,
            )
        except (win32gui.error, OSError):
            self.connection_failure = WindowStatus.RESIZE_FAILED
            self.logger.warning(self.connection_failure.detail)
            return False
        self.original_window_rect = original
        _, _, width, height = win32gui.GetClientRect(hwnd)
        self.logger.info("已请求调整游戏画面至 1920 × 1080，实际 %d × %d", width, height)
        if not standard_ratio(width, height):
            self.connection_failure = WindowStatus.RESIZE_FAILED
            return False
        return True

    def init_auto(self, name):
        self.connection_failure = None
        game_name = game_window_title(config.server_interface.value)
        if not game_name:
            self.connection_failure = WindowStatus.CHANNEL
            self.logger.error("请先在设置中选择有效的游戏渠道")
            return False
        if name != "game":
            return False
        if self.auto is None:
            try:
                self.auto = Automation(game_name, "UnrealWindow", self.logger)
                if self.determine_screen_ratio(self.auto.hwnd):
                    return True
                if self.connection_failure is None:
                    self.logger.error("游戏窗口比例不是 16:9")
                return False
            except CaptureError as exc:
                self.connection_failure = exc.status
                self.logger.error("%s", exc)
                return False
            except Exception as e:  # noqa: BLE001  窗口初始化异常时不可进入任务
                if getattr(e, "winerror", None) == 5:
                    self.connection_failure = WindowStatus.DENIED
                self.logger.error("无法连接游戏窗口，请检查游戏权限、窗口状态和渠道")
                return False
        else:
            self.logger.debug(f'延用auto：{self.auto.hwnd}')
            return True
