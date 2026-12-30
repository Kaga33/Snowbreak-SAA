"""日常专用的光标保持模式。只给游戏发消息，临时对齐游戏客户区并还原。"""
import time
from contextlib import contextmanager

import win32api
import win32con
import win32gui
import win32process

from app.common.confirmation import (
    DeliveryUncertain,
    InputBusy,
    InputChanged,
    StaleInput,
    WindowNotMovable,
)
from app.common.window_status import CaptureError, WindowStatus, game_window_title
from app.modules.automation.input import Input

MOVE_FLAGS = (win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
              | win32con.SWP_NOOWNERZORDER)


class WindowInput(Input):
    """本机客户端用系统光标命中控件。保持光标原位，改为短暂移动游戏窗口。

    不把光标移到操作点，也不激活前台。所有操作都要有当前帧。
    只在退出基地、游戏自行将光标送到中心、期间没有用户输入时复原这一次位移。
    """

    def __init__(self, hwnd, logger, check_running, title):
        super().__init__(hwnd, logger, check_running)
        self.title = title
        self.owner = win32process.GetWindowThreadProcessId(hwnd)
        self.frame = None
        self._target()

    def _same_game(self):
        return (self.title in (game_window_title(0), game_window_title(2))
                and win32gui.IsWindow(self.hwnd)
                and win32process.GetWindowThreadProcessId(self.hwnd) == self.owner
                and win32gui.GetClassName(self.hwnd) == "UnrealWindow"
                and win32gui.GetWindowText(self.hwnd) == self.title)

    def _target(self):
        if not self._same_game() or not win32gui.IsWindowVisible(self.hwnd):
            raise CaptureError(WindowStatus.MISSING)
        if win32gui.IsIconic(self.hwnd):
            raise CaptureError(WindowStatus.MINIMIZED)
        if win32gui.GetWindowLong(self.hwnd, win32con.GWL_STYLE) & (win32con.WS_MAXIMIZE | win32con.WS_CHILD):
            raise WindowNotMovable("请使用可移动的游戏窗口或无边框窗口")
        return win32gui.GetWindowRect(self.hwnd), win32gui.GetClientRect(self.hwnd)

    def navigation_context(self):
        # 导航仍绑定原游戏窗口。每次操作还会核对本帧实际前台是否变化。
        self._target()
        return self.hwnd, win32api.GetCursorPos()

    @staticmethod
    def _busy():
        return any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 5, 6, 16, 17, 18))

    def before_capture(self):
        self.frame = None
        self.check_running()
        until = time.monotonic() + 5
        while True:
            self.check_running()
            stamp = self.last_input()
            # 系统的最后输入时间和开机时间均为毫秒计数，按 DWORD 回绕。
            if stamp is None:
                raise InputChanged("无法读取最后输入时间")
            if not self._busy() and ((win32api.GetTickCount() - stamp) & 0xffffffff) >= 380:
                break
            if time.monotonic() >= until:
                raise InputBusy("请暂时停下键鼠操作")
            time.sleep(.08)
        geometry = self._target()
        front = win32gui.GetForegroundWindow()
        stamp = self.last_input()
        if not front or stamp is None:
            raise InputChanged("无法确认游戏窗口和键鼠状态")
        return geometry, front, win32api.GetCursorPos(), stamp

    def _consume(self, stamp):
        current, self.frame = self.frame, None
        if not current:
            raise InputChanged("没有新的游戏画面")
        geometry, front, cursor, captured = current
        if stamp is not None and stamp != captured:
            raise StaleInput("输入状态与确认画面不一致")
        self._check(front, cursor, captured, geometry)
        return current

    def _check(self, front, cursor, captured, geometry):
        self.check_running()
        if self._target() != geometry:
            raise CaptureError(WindowStatus.RESIZED)
        if win32gui.GetForegroundWindow() != front:
            raise InputChanged("操作期间前台窗口改变")
        if self._busy() or win32api.GetCursorPos() != cursor or self.last_input() != captured:
            raise StaleInput("操作前键鼠活动，取消本次输入")

    def _position(self, origin):
        win32gui.SetWindowPos(self.hwnd, 0, *origin, 0, 0, MOVE_FLAGS)

    @contextmanager
    def _align(self, x, y, confirmed_input, deadline):
        geometry, front, cursor, stamp = self._consume(confirmed_input)
        (left, top, right, bottom), client = geometry
        if not (0 <= x < client[2] and 0 <= y < client[3]):
            raise InputChanged("操作位置超出游戏客户区")
        cx, cy = win32gui.ScreenToClient(self.hwnd, cursor)
        dx, dy = cx - x, cy - y
        aligned = (left + dx, top + dy, right + dx, bottom + dy), client

        def verify(expected=cursor):
            self._check(front, expected, stamp, aligned)
            if win32gui.ClientToScreen(self.hwnd, (x, y)) != cursor:
                raise InputChanged("游戏窗口未能对齐")
            return deadline is None or time.monotonic() < deadline

        moved = False
        try:
            if deadline is not None and time.monotonic() >= deadline:
                yield None
                return
            if dx or dy:
                self._position(aligned[0][:2])
                moved = True
                time.sleep(.09)
            if not verify():
                yield None
                return
            # 保持桌面焦点不变，只向原游戏句柄投递其窗口消息。
            self.activate()
            time.sleep(.06)
            if not verify():
                yield None
                return
            self.move_to(x, y)
            time.sleep(.11)
            yield (cursor, verify) if verify() else None
        finally:
            if moved:
                try:
                    if self._same_game():
                        self._position((left, top))
                        if win32gui.GetWindowRect(self.hwnd) != geometry[0]:
                            raise DeliveryUncertain("游戏窗口未还原")
                except (OSError, win32gui.error) as exc:
                    raise DeliveryUncertain("还原游戏窗口失败") from exc

    def open_base_map(self, confirmed_input, deadline):
        """游戏打开基地地图会把指针置于视口中心。先把窗口中心对到原指针。"""
        _, _, width, height = win32gui.GetClientRect(self.hwnd)
        with self._align(width // 2, height // 2, confirmed_input, deadline) as placement:
            if not placement or not placement[1]():
                return False
            super().press_key("esc")
            time.sleep(.23)
        return True

    def _center(self):
        _, _, width, height = win32gui.GetClientRect(self.hwnd)
        x, y = win32gui.ClientToScreen(self.hwnd, (width // 2, height // 2))
        # 只有单屏时才能无歧义地预测屏幕边缘的落点。多屏只接受中心原值。
        if win32api.GetSystemMetrics(win32con.SM_CMONITORS) == 1:
            x = max(0, min(x, win32api.GetSystemMetrics(win32con.SM_CXSCREEN) - 1))
            y = max(0, min(y, win32api.GetSystemMetrics(win32con.SM_CYSCREEN) - 1))
        return x, y

    def _undo_base_recenter(self, cursor, center, verify):
        """只响应退出基地后的第一次变位。绝不锁定光标，也不跟随用户的鼠标。"""
        if center == cursor:
            return
        until = time.monotonic() + .12
        while time.monotonic() < until:
            self.check_running()
            current = win32api.GetCursorPos()
            if current == cursor:
                # Windows 上 sleep(.001) 有时会等一整帧。短暂让出时间片即可。
                time.sleep(0)
                continue
            if current != center:
                return
            try:
                # 同一游戏、窗口几何、前台、实际指针、输入时间、按键和截止时间都必须一致。
                if verify(center) and win32api.GetCursorPos() == center:
                    win32api.SetCursorPos(cursor)
            except (CaptureError, InputChanged):
                # 操作已经发出。不能把用户接手误作尚未点击，再次提交退出。
                return
            return

    def move_click(self, x, y, mouse_key="left", press_time=.10, time_out=10,
                   *, confirmed_input=None, deadline=None, base_exit=False):
        if mouse_key != "left":
            raise InputChanged("保持光标模式只允许日常左键操作")
        x, y = int(x), int(y)
        with self._align(x, y, confirmed_input, deadline) as placement:
            if not placement:
                return False
            cursor, verify = placement
            center = self._center() if base_exit and confirmed_input is not None else None
            if not verify():
                return False
            win32gui.PostMessage(self.hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, y << 16 | x)
            try:
                try:
                    time.sleep(press_time)
                    displaced = win32api.GetCursorPos() != cursor
                finally:
                    if not self._same_game():
                        raise DeliveryUncertain("按下后游戏窗口已变化，结果待核对")
                    self.mouse_up(x, y)
                if center is not None and not displaced:
                    self._undo_base_recenter(cursor, center, verify)
            except (OSError, win32gui.error) as exc:
                raise DeliveryUncertain("未能确认松开后的窗口状态") from exc
            time.sleep(.14)
            if displaced:
                raise DeliveryUncertain("按下后检测到鼠标移动，结果待核对")
        self.logger.debug("已向游戏窗口发送点击，保持系统光标位置")
        return True

    def mouse_click(self, x, y, mouse_key="left", press_time=.10):
        return self.move_click(x, y, mouse_key, press_time)

    def mouse_scroll(self, x, y, delta=120, time_out=10, *, confirmed_input=None, deadline=None):
        with self._align(int(x), int(y), confirmed_input, deadline) as placement:
            if not placement:
                return False
            (sx, sy), verify = placement
            position = (sy & 0xffff) << 16 | (sx & 0xffff)
            remaining = delta
            while remaining:
                if not verify():
                    return False
                part = max(-32760, min(32760, remaining))
                win32gui.PostMessage(self.hwnd, win32con.WM_MOUSEWHEEL, part << 16, position)
                remaining -= part
            time.sleep(.16)
        return True

    def press_key(self, key, press_time=.2):
        self._consume(None)
        return super().press_key(key, press_time)
