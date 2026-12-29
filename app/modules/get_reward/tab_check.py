"""用户手动开始的任务标签检查。只检查已打开的任务页，不调用领取或导航回主页。"""
import time
from enum import Enum

from app.common.confirmation import ConfirmationInterrupted, raw_ocr
from app.common.window_status import CaptureError
from app.modules.get_reward.get_reward import DAILY_TAB, PERIODIC_TAB, GetRewardModule
from app.modules.get_reward.task_page import TaskPage


class TabResult(Enum):
    DAY_OK = (61, "已确认日常 → 定期 → 日常")
    WEEK_OK = (62, "已确认定期 → 日常 → 定期")
    NO_MENU = (63, "未确认任务菜单。请先打开游戏中的日常或定期页。")
    NO_SWITCH = (64, "未确认首次切换，已停止。请核对当前标签。")
    NO_RETURN = (65, "已确认另一页，未确认切回原页。请核对当前标签。")
    INTERRUPTED = (66, "已停止检查。请核对游戏当前标签。")
    ERROR = (67, "任务标签检查失败，已停止。请检查游戏窗口。")
    CLOSED = (68, "未开始检查")
    BUSY = (69, "键鼠尚未空闲，没有点击标签。请松开键鼠后再试。")
    BEFORE_SWITCH = (70, "切换前检测到键鼠活动，没有点击标签。请静置键鼠后再试。")
    AFTER_SWITCH = (71, "已点第一个标签，随后检测到键鼠活动。已停止，未点第二次。")
    AFTER_RETURN = (72, "已点两次标签，核对时检测到键鼠活动。请确认是否返回原页。")
    STALE = (73, "无法核对画面与输入状态，已停止。请核对当前标签。")
    FIRST_MISSING = (74, "未读清目标标签，没有点击。请保持任务菜单完整可见。")
    RETURN_MISSING = (75, "已确认另一页，未读清返回标签。请手动切回原页。")

    def __init__(self, exit_code, title):
        self.exit_code = exit_code
        self.title = title


def wait_for_quiet(auto, *, timeout=5.0, quiet=1.0):
    """在第一张确认画面之前留出松开键鼠的时间。之后不复用失效画面。"""
    start = unchanged = time.monotonic()
    stamp = auto.input_handler.last_input()
    while time.monotonic() - start < timeout:
        auto.check_running()
        current = auto.input_handler.last_input()
        now = time.monotonic()
        if current is None:
            return TabResult.STALE
        if current != stamp:
            stamp, unchanged = current, now
        elif now - unchanged >= quiet:
            return None
        time.sleep(.1)
    return TabResult.BUSY


def check_tabs(auto, logger, *, seconds=20, progress=None):
    """第一次切换未确认时，不能猜测当前位置。任何阶段均不重发已提交的操作。"""
    reader = GetRewardModule(auto, logger)
    deadline = time.monotonic() + seconds
    original = previous = last_input = None
    step = 0
    failures = (TabResult.NO_MENU, TabResult.NO_SWITCH, TabResult.NO_RETURN)
    changed = (TabResult.BEFORE_SWITCH, TabResult.AFTER_SWITCH, TabResult.AFTER_RETURN)
    try:
        with raw_ocr():
            while time.monotonic() < deadline:
                if auto.take_screenshot() is None:
                    return TabResult.ERROR
                current_input = getattr(auto, "_input_at_capture", None)
                if current_input is None:
                    return TabResult.STALE
                if last_input is not None and current_input != last_input:
                    return changed[step]
                last_input = current_input
                page = reader._page()
                # 最后一帧也要复核。此时没有下一次点击，不能依赖点击前的检查。
                if auto.input_handler.last_input() != current_input:
                    return changed[step]
                if time.monotonic() >= deadline:
                    break
                if page in (TaskPage.BLOCKED, TaskPage.CONFLICT, TaskPage.OTHER):
                    return failures[step]
                if not reader.sidebar or page not in (TaskPage.DAILY, TaskPage.PERIODIC):
                    if not step:
                        return TabResult.NO_MENU
                    previous = None
                elif previous is page:
                    if step == 0:
                        original = page
                        target, area = (("定期", PERIODIC_TAB) if page is TaskPage.DAILY else ("日常", DAILY_TAB))
                    elif step == 1 and page is not original:
                        target, area = (("日常", DAILY_TAB) if original is TaskPage.DAILY else ("定期", PERIODIC_TAB))
                    elif step == 2 and page is original:
                        return TabResult.DAY_OK if original is TaskPage.DAILY else TabResult.WEEK_OK
                    else:
                        time.sleep(.25)
                        continue
                    # verified_click 使用当前截图的输入时间戳，在等候鼠标和按下前检查。
                    sent = auto.click_element(target, "text", crop=area, include=False, action="verified_click",
                                              deadline=deadline)
                    if not sent:
                        if time.monotonic() >= deadline:
                            return failures[step + 1]
                        return TabResult.FIRST_MISSING if step == 0 else TabResult.RETURN_MISSING
                    step += 1
                    previous = None
                    # 点击已同步释放并还原鼠标，以此时为新基准。转场空帧不能清除输入保护。
                    last_input = auto.input_handler.last_input()
                    if last_input is None:
                        return TabResult.STALE
                    if progress:
                        progress(f"已确认{page.value}，正在核对{target}…")
                else:
                    previous = page
                time.sleep(.25)
    except CaptureError:
        raise
    except ConfirmationInterrupted:
        return changed[step]
    except RuntimeError:
        return TabResult.ERROR if auto.running else TabResult.INTERRUPTED
    except Exception:  # noqa: BLE001  检查失败时不把识别文字和原始异常暴露在诊断中
        return TabResult.ERROR
    return failures[step]
