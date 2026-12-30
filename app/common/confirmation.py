"""核对交易与免费资格时，使用原始文字和同一幅画面中的按钮。"""
import time
from contextlib import contextmanager
from contextvars import ContextVar

raw_text_required = ContextVar("raw_text_required", default=False)


class HomeTimeout(TimeoutError):
    """未确认游戏主页。队列不能对当前页面再次发起恢复。"""


class ConfirmationInterrupted(RuntimeError):
    """当前画面或输入状态无法核对，不再发送输入。"""


class InputBusy(ConfirmationInterrupted):
    """尚未取得第一张确认画面，键鼠持续活动。"""


class InputChanged(ConfirmationInterrupted):
    """确认期间的键鼠状态发生变化。"""


class WindowNotMovable(InputChanged):
    """保持光标需要一个可移动的独立游戏窗口。"""


class StaleInput(InputChanged):
    """按下前时间戳已变化，未发出按键。旧画面和坐标均不可继续使用。"""


class DeliveryUncertain(ConfirmationInterrupted):
    """可能已按下，不能按未发送处理或自动重试。"""


def _navigation_context(auto):
    """没有完整的前台窗口和光标位置时，不能据此恢复一次被中断的操作。"""
    read = getattr(getattr(auto, "input_handler", None), "navigation_context", None)
    context = read() if callable(read) else None
    if not isinstance(context, tuple) or len(context) != 2:
        return None
    hwnd, point = context
    if type(hwnd) is not int or not isinstance(point, tuple) or len(point) != 2:
        return None
    return context if all(type(n) is int for n in point) else None


def wait_for_idle(auto, *, timeout, quiet, foreground=None):
    """仅在开始核对前等候键鼠静置，返回后要用新截图核对这个时间戳。"""
    start = unchanged = time.monotonic()
    stamp = auto.input_handler.last_input()
    if stamp is None:
        auto.check_running()
        return None
    previous_context = None
    while time.monotonic() - start < timeout:
        auto.check_running()
        if foreground is not None:
            current_context = _navigation_context(auto)
            if not current_context or current_context[0] != foreground:
                raise InputChanged("等待鼠标静置时游戏失去焦点")
            # 光标位置和系统的最后输入时间不保证同步变化，两者均须静置。
            if previous_context is not None and current_context != previous_context:
                unchanged = time.monotonic()
            previous_context = current_context
        current = auto.input_handler.last_input()
        now = time.monotonic()
        if current is None:
            return None
        if current != stamp:
            stamp, unchanged = current, now
        elif now - unchanged >= quiet:
            return current
        time.sleep(.1)
    raise InputBusy("等待键鼠空闲超时")


class NavigationCheck:
    """只允许在按下前丢弃过时定位。移动后重新截图、辨认页面和定位。

    交易遇到移动必须完整重新核价，任何已经提交的操作都不能重发。
    """

    def __init__(self, auto, stamp=None):
        self.auto = auto
        self.stamp = stamp
        self.cursor = _navigation_context(auto)
        self.rechecked = False
        self.moves = 0

    def check_frame(self):
        current = getattr(self.auto, "_input_at_capture", None)
        if current is None:
            raise InputChanged("核对入口时输入状态不可用")
        if self.cursor is not None:
            latest = _navigation_context(self.auto)
            if not latest or latest[0] != self.cursor[0]:
                raise InputChanged("核对入口时游戏失去焦点")
            if latest != self.cursor:
                raise StaleInput("鼠标移动，丢弃当前画面")
        if self.stamp is not None and current != self.stamp:
            raise StaleInput("切页期间输入时间变化")
        self.stamp = current

    def sent(self):
        # 程序本身的鼠标移动也会改变输入时间。保留原前台和位置，不把切出去的窗口当成新基准。
        self.stamp = None
        if self.cursor is None:
            self.cursor = _navigation_context(self.auto)

    def discard_stale(self, *, motion_only=False):
        """只在按下前弃帧。移动后以静置位置为新起点，不复用原坐标和识别结果。"""
        if self.cursor is None:
            return False
        latest = _navigation_context(self.auto)
        if not latest or latest[0] != self.cursor[0]:
            return False
        if latest == self.cursor:
            if motion_only or self.rechecked:
                return False
            self.rechecked = True
            self.stamp = wait_for_idle(self.auto, timeout=2, quiet=.7, foreground=self.cursor[0])
            return self.stamp is not None and _navigation_context(self.auto) == self.cursor
        if self.moves >= 3:
            return False
        self.moves += 1
        self.stamp = wait_for_idle(self.auto, timeout=5, quiet=.6, foreground=self.cursor[0])
        settled = _navigation_context(self.auto)
        if self.stamp is None or not settled or settled[0] != self.cursor[0]:
            return False
        self.cursor = settled
        return True

    @contextmanager
    def entrance_attempt(self):
        """包住单帧入口核对与点击。弃帧时跳过块内余下操作，由外层循环重新截图。"""
        try:
            yield
        except StaleInput:
            if not self.discard_stale():
                raise


def unique_button(lines, name):
    return (isinstance(lines, (list, tuple)) and len(lines) == 1
            and isinstance(lines[0], (list, tuple)) and len(lines[0]) == 3
            and lines[0][0] == name and type(lines[0][1]) in (int, float)
            and .9 <= lines[0][1] <= 1)


@contextmanager
def raw_ocr():
    # 后台可能同时有其他识别任务，不能临时改写共享 OCR 实例或全局替换表。
    token = raw_text_required.set(True)
    try:
        yield
    finally:
        raw_text_required.reset(token)
