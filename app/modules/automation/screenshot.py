import ctypes
from contextlib import ExitStack
from ctypes import wintypes
from functools import lru_cache

import cv2
import numpy as np
import win32gui
import win32ui

from app.common.image_utils import ImageUtils
from app.common.window_status import CaptureError, WindowStatus, quiet_blank_active
from app.modules.automation.timer import Timer


@lru_cache(maxsize=1)
def _window_printer():
    draw = ctypes.WinDLL("user32", use_last_error=True).PrintWindow
    draw.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
    draw.restype = wintypes.BOOL
    return draw


def _print_window(hwnd, dc):
    # 保留调用线程的错误码。不要在失败后读取清理 GDI 对象所产生的错误。
    draw = _window_printer()
    ctypes.set_last_error(0)
    if not draw(hwnd, dc, 2):
        number = ctypes.get_last_error()
        raise CaptureError(WindowStatus.DENIED if number == 5 else WindowStatus.FAILED)


def _blank_frame(img):
    # 排除小块鼠标光标、边缘亮点和近乎纯色的底噪，不用单个像素决定整帧有效。
    sample = img[::16, ::16].reshape(-1, 3)
    margin = len(sample) // 400
    lo, hi = margin, len(sample) - 1 - margin
    values = np.partition(sample, (lo, hi), axis=0)
    return bool(np.all(values[hi] - values[lo] <= 5))


def auto_crop_image(img):
    """裁切四周的黑边"""
    # 如果是全图都是黑的
    if np.mean(img) < 50:
        return img
    # 转换为灰度图
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    # =============== 垂直方向裁剪（左右黑边） ===============
    col_sum = np.sum(gray, axis=0) / 255  # 每列像素强度总和

    # 动态阈值（取最大值的3%作为黑边判断基准）
    col_threshold = np.max(col_sum) * 0.03

    # 左边界检测（第一个非黑列）
    left = 0
    for i in range(w):
        if col_sum[i] > col_threshold:
            left = i + 1  # 直接使用检测到的索引
            break

    # 右边界检测（最后一个非黑列）
    right = w - 1
    for i in range(w - 1, -1, -1):
        if col_sum[i] > col_threshold:
            right = i - 1
            break

    # =============== 水平方向裁剪（顶部标题+底部黑边） ===============
    row_sum = np.sum(gray, axis=1) / 255

    # 动态阈值（取最大值的3%作为内容判断基准）
    row_threshold = np.max(row_sum) * 0.03

    # 顶部边界检测
    top = 0
    for i in range(h):
        if row_sum[i] > row_threshold:
            top = i
            break

    # 底部边界检测
    bottom = h - 1
    for i in range(h - 1, -1, -1):
        if row_sum[i] > row_threshold:
            bottom = i
            break

    # =============== 执行精确裁剪 ===============
    cropped = img[top:bottom + 1, left:right + 1]  # Python切片含头不含尾
    return cropped


class Screenshot:
    _screenshot_interval = Timer(0.01)

    def __init__(self, logger=None):
        self.base_width = 1920
        self.base_height = 1080
        self.failure = None
        self.logger = logger
        # 排除缩放干扰
        ctypes.windll.user32.SetProcessDPIAware()

    def get_window(self, title):
        hwnd = win32gui.FindWindow(None, title)  # 获取窗口句柄
        if hwnd:
            # logger.info(f"找到窗口‘{title}’的句柄为：{hwnd}")
            return hwnd
        else:
            self.logger.error(f"未找到窗口: {title}")
            return None

    def screenshot(self, hwnd, crop=(0, 0, 1, 1), is_starter=True, is_interval=True):
        """
        截取特定区域
        :param is_interval: 是否间隔
        :param is_starter: 是否是启动器
        :param hwnd: 需要截图的窗口句柄
        :param crop: 截取区域, 格式为 (crop_left, crop_top, crop_right, crop_bottom)，范围是0到1之间，表示相对于窗口的比例
        :return:
        """

        self.failure = None
        try:
            if is_interval:
                self._screenshot_interval.wait()
            self._screenshot_interval.reset()
            if not hwnd or not win32gui.IsWindow(hwnd):
                raise CaptureError(WindowStatus.MISSING)
            if win32gui.IsIconic(hwnd):
                raise CaptureError(WindowStatus.MINIMIZED)
            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            w, h = right - left, bottom - top
            _, _, client_width, client_height = win32gui.GetClientRect(hwnd)
            if min(w, h, client_width, client_height) <= 0:
                raise CaptureError(WindowStatus.RESIZED)
            # 窗口边框随 DPI 及窗口模式变化，按客户区位置裁剪，避免固定偏移量。
            client_left, client_top = win32gui.ClientToScreen(hwnd, (0, 0))
            x, y = client_left - left, client_top - top
            if x < 0 or y < 0 or x + client_width > w or y + client_height > h:
                raise CaptureError(WindowStatus.RESIZED)

            with ExitStack() as cleanup:
                hwnd_dc = win32gui.GetWindowDC(hwnd)
                cleanup.callback(win32gui.ReleaseDC, hwnd, hwnd_dc)
                save_dc = win32gui.CreateCompatibleDC(hwnd_dc)
                cleanup.callback(win32gui.DeleteDC, save_dc)
                handle = win32gui.CreateCompatibleBitmap(hwnd_dc, w, h)
                cleanup.callback(win32gui.DeleteObject, handle)
                previous = win32gui.SelectObject(save_dc, handle)
                cleanup.callback(win32gui.SelectObject, save_dc, previous)
                try:
                    _print_window(hwnd, save_dc)
                except CaptureError as exc:
                    # 清理设备上下文时的次生异常不应盖掉取帧失败的原始原因。
                    self.failure = exc.status
                    raise
                bitmap = win32ui.CreateBitmapFromHandle(handle)
                pixels = bitmap.GetBitmapBits(True)

            if not win32gui.IsWindow(hwnd):
                raise CaptureError(WindowStatus.MISSING)
            if win32gui.IsIconic(hwnd):
                raise CaptureError(WindowStatus.MINIMIZED)
            if (win32gui.GetClientRect(hwnd) != (0, 0, client_width, client_height)
                    or win32gui.GetWindowRect(hwnd) != (left, top, right, bottom)):
                raise CaptureError(WindowStatus.RESIZED)
            img = np.frombuffer(pixels, dtype=np.uint8).reshape((h, w, 4))
            img = cv2.cvtColor(img[y:y + client_height, x:x + client_width], cv2.COLOR_BGRA2BGR)
            if _blank_frame(img):
                raise CaptureError(WindowStatus.BLANK)
            img_crop, relative_pos = ImageUtils.crop_image(img, crop, hwnd)

            # 缩放图像以自适应分辨率图像识别
            if is_starter:
                scale_x = 1
                scale_y = 1
            else:
                # 需要除以用户区域（无标题）才是正确的比例
                scale_x = self.base_width / client_width
                scale_y = self.base_height / client_height

            return img_crop, scale_x, scale_y, relative_pos
        except Exception as exc:  # noqa: BLE001  任意取帧或解码异常均丢弃画面并停止输入
            if self.failure is None:
                if isinstance(exc, CaptureError):
                    self.failure = exc.status
                else:
                    self.failure = WindowStatus.DENIED if getattr(exc, "winerror", None) == 5 else WindowStatus.FAILED
            if self.logger and not (self.failure is WindowStatus.BLANK and quiet_blank_active.get()):
                self.logger.error("截图失败：%s。%s", self.failure.title, self.failure.detail)
            return None


if __name__ == '__main__':
    from app.common.logger import logger

    # 替换成你的游戏窗口标题
    game_window = "尘白禁区"
    screen = Screenshot(logger=logger)
    hwnd = screen.get_window(game_window)
    result = screen.screenshot(hwnd, (0, 0, 1, 1), False)

    # game_window = "尘白禁区"
    # screen = Screenshot(logger=logger)
    # hwnd = screen.get_window(game_window)
    # result = screen.take_screenshot(hwnd, (0.5, 0.5, 1, 1), False)

    if result is not None:
        img_resized, scale_x, scale_y, screenshot_pos = result
        # print(scale_x, scale_y, screenshot_pos)
        img_resized = auto_crop_image(img_resized)
        cv2.imshow("Game Screenshot", img_resized)
        cv2.waitKey(0)
        cv2.destroyAllWindows()
