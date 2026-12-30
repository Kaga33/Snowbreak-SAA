"""取帧状态只携带固定说明，不把原始画面、路径或系统异常传进报告。"""
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum

import win32gui

quiet_blank_active = ContextVar("quiet_blank_active", default=False)


@contextmanager
def quiet_blank():
    """已知场景加载期间由调用方汇报空画面。仍丢弃本帧并返回原始错误。"""
    token = quiet_blank_active.set(True)
    try:
        yield
    finally:
        quiet_blank_active.reset(token)


class WindowStatus(Enum):
    CHANNEL = (40, "尚未选择渠道", "请在自动登录或纯领取中选择游戏渠道。")
    MISSING = (41, "未找到游戏窗口", "请打开游戏并确认渠道。只打开启动器时无法读取游戏画面。")
    MINIMIZED = (42, "游戏窗口已最小化", "请还原游戏窗口，再点“检查窗口”。")
    RESIZED = (43, "游戏窗口尺寸不稳定", "请等游戏切换分辨率或窗口模式后，再点“检查窗口”。")
    DENIED = (44, "Windows 拒绝读取游戏画面（错误 5）",
              "请先让游戏和助手都用普通权限。若游戏需要管理员权限且你信任此版本，请退出助手，右键本次使用的助手程序以管理员身份运行，再检查窗口。若仍被拒绝，请停止操作。")
    BLANK = (45, "游戏画面为空", "请等待加载完成。若仍为空，可切换到窗口或无边框模式后再检查。")
    FAILED = (46, "无法截取游戏窗口", "请确认游戏窗口已打开、未最小化，等待画面稳定后再检查。")
    TIMEOUT = (47, "检查游戏窗口超时", "请确认游戏有响应，待画面稳定后再检查。")
    CHECK_FAILED = (48, "窗口检查未完成", "请确认助手已完整解压，再重新检查。")

    # 独立检查使用专用退出码，进程意外提前正常退出（0）也不能表示已读到画面。
    READY = (49, "可以读取游戏画面", "已读取一帧，未执行任务。请确认游戏所在页面后再开始。")
    RESIZE_FAILED = (50, "无法调整游戏窗口", "请手动将游戏画面调整为 16:9，再开始任务。")

    def __init__(self, exit_code, title, detail):
        self.exit_code = exit_code
        self.title = title
        self.detail = detail

    @classmethod
    def from_exit_code(cls, code):
        return next((state for state in cls if state.exit_code == code), cls.CHECK_FAILED)


class CaptureError(RuntimeError):
    def __init__(self, status):
        self.status = status if isinstance(status, WindowStatus) and status is not WindowStatus.READY else WindowStatus.FAILED
        super().__init__(self.status.title + "。" + self.status.detail)


def keep_cursor_enabled(argv):
    """日常默认保持光标。只有显式传入旧模式参数时才允许移动系统指针。"""
    return "--keep-cursor" in argv or "--foreground-input" not in argv


def game_window_title(channel):
    if type(channel) is not int or channel not in (0, 1, 2):
        return None
    return "Snowbreak: Containment Zone" if channel == 2 else "尘白禁区"


def get_hwnd(window_title, window_class):
    """检查目标窗口类。供只读检查和正式任务共用，不初始化 GUI、配置或输入。"""
    hwnd = win32gui.FindWindow(window_class, window_title)
    if hwnd:
        return hwnd
    # 部分窗口把游戏画面放在子窗口中。优先匹配完整标题和窗口类，避免同名窗口遮蔽游戏。
    hwnd = win32gui.FindWindow(None, window_title)
    if not hwnd:
        return None

    def collect(handle, children):
        children.append(handle)
        return True

    handles = []
    win32gui.EnumChildWindows(hwnd, collect, handles)
    return next((handle for handle in handles if win32gui.GetClassName(handle) == window_class), None)
