"""只读检查入口。复用正式任务的取窗与截图实现，不构造输入对象或启动游戏。"""

from app.common.window_status import WindowStatus, game_window_title, get_hwnd
from app.modules.automation.screenshot import Screenshot


def probe_channel(args):
    if len(args) != 2 or args[0] != "--check-window" or args[1] not in ("0", "1", "2"):
        return WindowStatus.CHANNEL
    try:
        hwnd = get_hwnd(game_window_title(int(args[1])), "UnrealWindow")
        if not hwnd:
            return WindowStatus.MISSING
        grabber = Screenshot()
        frame = grabber.screenshot(hwnd, is_starter=False, is_interval=False)
        if frame is None:
            return grabber.failure or WindowStatus.FAILED
        return WindowStatus.READY
    except Exception as exc:  # noqa: BLE001  只返回固定状态，不将系统异常带回主程序
        return WindowStatus.DENIED if getattr(exc, "winerror", None) == 5 else WindowStatus.CHECK_FAILED
