import time

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    unique_button,
)
from app.modules.automation.timer import Timer
from app.modules.get_reward import task_sidebar
from app.modules.get_reward.task_page import (
    BLOCKED_NAMES,
    HEADER_CROP,
    PERIODIC_NAMES,
    TITLE_CROP,
    TaskPage,
    read_heading,
)
from app.modules.get_reward.task_receipt import TaskReceipt

ENTRY = (1445 / 1920, 321 / 1080, 1552 / 1920, 398 / 1080)
CLAIM = (24 / 1920, 959 / 1080, 231 / 1920, 1032 / 1080)
CLAIM_NAMES = ("一键领取", "键领取")
# 同一个左下角按钮的外框、常规框和内框。宽框先排除额外文字，短词本身不能授权点击。
CLAIM_REGIONS = (task_sidebar.crop((10, 950, 250, 1040)), CLAIM, task_sidebar.crop((31, 966, 225, 1028)))
RECEIPT = (824 / 1920, 0, 1089 / 1920, 129 / 1080)
DETAILS = (839 / 1920, 222 / 1080, 1049 / 1920, 290 / 1080)
DAILY_TAB = (42 / 1920, 104 / 1080, 148 / 1920, 172 / 1080)
PERIODIC_TAB = (0, 225 / 1080, 155 / 1920, 288 / 1080)
DAILY_BOX = (812 / 1920, 891 / 1080, 908 / 1920, 985 / 1080)
TIMEOUT = 30


class GetRewardModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = False
        self.sidebar = False
        self.report_detail = ""

    def run(self):
        self.report_detail = ""
        self.is_log = config.isLog.value
        self.logger.info("只领取日常和定期任务奖励，已跳过凭证奖励")
        self.report_detail = "领奖前未确认游戏主页"
        if self.auto.back_to_home() is False:
            return False
        if not self.receive_work():
            return False
        try:
            if self.auto.back_to_home() is False:
                self.report_detail += "，返回主页未确认"
                return False
        except Exception:
            self.report_detail += "，返回主页未确认"
            raise
        self.logger.info("日常和定期任务奖励检查完毕")
        return True

    def _click(self, target, crop, kind="text", *, need_ocr=True):
        if time.monotonic() >= self.deadline:
            return False
        with raw_ocr():
            return self.auto.click_element(target, kind, include=False, crop=crop, need_ocr=need_ocr,
                                           is_log=self.is_log, deadline=self.deadline)

    def _page(self):
        with raw_ocr():
            if self.auto.find_element(BLOCKED_NAMES, "text", crop=HEADER_CROP, is_log=self.is_log):
                return TaskPage.BLOCKED
            image = getattr(self.auto, "first_screenshot", None)
            if image is not None:
                title = self.auto.read_text_from_crop(crop=task_sidebar.crop(task_sidebar.HEAD), is_log=self.is_log)
                tabs = self.auto.read_text_from_crop(crop=task_sidebar.crop(task_sidebar.TABS), is_log=self.is_log)
                menu = task_sidebar.read_sidebar(image, title, tabs)
                if menu is not None:
                    self.sidebar = True
                    return menu
            # 一旦看到侧栏，遮挡、弹窗和切页期间都不能转而把列表文字当作页标题。
            if self.sidebar:
                return TaskPage.UNKNOWN
            rows = self.auto.read_text_from_crop(crop=TITLE_CROP, is_log=self.is_log)
        return read_heading(rows, self.auto.scale_x, self.auto.scale_y)

    def _check_entry(self):
        # 发出点击不能证明成功转场。仅在尚未进入任务页且连续两帧确认主页时重试一次。
        if self.seen or self.saw_tab:
            return
        if not self.auto.is_home():
            self.home_frames = 0
            # 侧栏是排查漏识别的线索，不能作为领取依据或写入原始画面文字。
            with raw_ocr():
                if self.auto.find_element(PERIODIC_NAMES, "text", include=False,
                                          crop=PERIODIC_TAB, is_log=self.is_log):
                    self.saw_tab = True
                    self.logger.info("看到定期标签，等待确认当前页标题")
            return
        self.home_frames += 1
        if self.entry_clicks == 1 and self.home_frames >= 2 and self._click("任务", ENTRY):
            self.entry_clicks += 1
            self.home_frames = 0
            self.logger.info("仍在游戏主页，已重试一次任务入口")
            time.sleep(.5)

    def _submitted(self, page, *, box=False):
        self.pending = page
        self.receipt = TaskReceipt()
        self.box_pending = box
        self.level_handled = False
        self.attempts += 1
        if not box:
            self.claimed.add(page)

    def _handle_popup(self):
        # 必须有本轮发出的领取操作。仅点击日常箱子才可能打开“查看详情”。
        self.report_detail = "领取结果未确认，请核对任务页"
        # 旧版中央标题布局保留原先的交互。PC 侧栏布局由 TaskReceipt 核对关闭提示。
        if not self.sidebar and self._click("获得道具", RECEIPT):
            self.receipts += 1
            self.pending = None
            self.daily_checked = True
            return True
        if not self.level_handled and self._click("等级提升", RECEIPT):
            self.level_handled = True
            if time.monotonic() < self.deadline:
                self.auto.press_key("esc")
            return True
        if self.level_handled and self.auto.find_element("等级提升", "text", include=False,
                                                         crop=RECEIPT, is_log=self.is_log):
            time.sleep(.25)
            return True
        if self.box_pending and self._click("查看详情", DETAILS):
            if time.monotonic() < self.deadline:
                self.auto.press_key("esc")
            self.pending = None
            self.daily_checked = True
            time.sleep(.2)
            return True
        return False

    def _claim_region(self):
        with raw_ocr():
            for region in CLAIM_REGIONS:
                rows = self.auto.read_text_from_crop(crop=region, is_log=self.is_log)
                if not rows:
                    continue
                if unique_button(rows, "一键领取"):
                    return region
                self.partial_claim = True
                if len(rows) != 1 or rows[0][0] not in (*CLAIM_NAMES, "领取"):
                    break
        return None

    def _check_claim(self, page):
        """本帧仍需等待或已发出操作时返回 True。"""
        self.partial_claim = False
        if self.pending:
            if self.sidebar:
                return self._claim_region() is not None or self.partial_claim
            with raw_ocr():
                return bool(self.auto.find_element(CLAIM_NAMES, "text", include=False,
                                                   crop=CLAIM, is_log=self.is_log))
        if page in self.claimed:
            return False
        if self.sidebar:
            region = self._claim_region()
            if region is None:
                return self.partial_claim
            self.partial_claim = False
            # 复用刚核对过的同帧文字框，不再识别，也不尝试右侧单项按钮。
            clicked = self._click("一键领取", region, need_ocr=False)
        else:
            clicked = self._click(CLAIM_NAMES, CLAIM)
        if clicked:
            self._submitted(page)
        return clicked

    def _inspect_daily(self):
        if not self.daily_checked:
            if self.auto.find_element("目标达成", "text", crop=(1248 / 2560, 602 / 1440, 1595 / 2560, 724 / 1440),
                                      is_log=self.is_log):
                self.daily_checked = True
            elif self._click("app/resource/images/reward/execution.png", DAILY_BOX, "image"):
                self._submitted(TaskPage.DAILY, box=True)
                self.daily_checked = True
                time.sleep(.3)
                return
        if self._click(PERIODIC_NAMES, PERIODIC_TAB):
            self.periodic_selected = True
            self.daily_checked = True
            time.sleep(.5)
        else:
            time.sleep(.2)

    def _finish(self):
        pages = "已检查日常和定期" if TaskPage.DAILY in self.seen else "仅检查定期，未确认日常页"
        if not self.attempts:
            outcome = "未触发领取"
        elif not self.receipts:
            outcome = "未见道具提示"
        elif self.receipts < self.attempts:
            outcome = "仅部分操作后见到道具提示"
        else:
            outcome = "见到道具提示"
        self.report_detail = f"{pages}，{outcome}"
        return True

    def _timeout_reason(self):
        if self.pending:
            if self.sidebar and self.receipt.seen:
                if self.receipt.sent:
                    return f"{self.pending.value}已见道具提示，已点关闭但未确认原页状态，请勿重复领取"
                return f"{self.pending.value}道具弹窗未确认完整关闭提示，未继续点击，请核对奖励"
            return "等待领取结果超时，请核对任务页"
        if not self.entry_clicks:
            return "打开任务页超时，未点到任务入口"
        if self.home_frames >= 2:
            return "已点击任务入口，仍停留在游戏主页"
        if self.partial_claim:
            return "未读全一键领取，已停止，请核对左下角按钮"
        if self.requested_daily and TaskPage.DAILY not in self.seen:
            return "已选择日常，未确认切换成功，未点击领取"
        if self.conflict:
            return "日常和定期任务标题冲突，无法确认当前页"
        if TaskPage.PERIODIC in self.seen:
            return "定期领奖后未确认返回任务页" if TaskPage.PERIODIC in self.claimed else "定期页面未稳定，未确认领取状态"
        if TaskPage.DAILY in self.seen:
            return "已检查日常，等待定期任务页超时" if self.periodic_selected else "已检查日常，未找到定期标签"
        if self.sidebar:
            return "看到了任务菜单，未确认选中项，未点击领取"
        if self.saw_tab:
            return "已看到定期标签，未确认选中的任务页，未点击领取"
        return "已点击任务入口，未确认日常或定期任务页"

    def receive_work(self):
        timer = Timer(TIMEOUT).start()
        self.deadline = time.monotonic() + TIMEOUT
        self.entry_clicks = self.home_frames = 0
        self.attempts = self.receipts = 0
        self.daily_checked = self.periodic_selected = False
        self.saw_tab = self.conflict = False
        self.sidebar = self.requested_daily = self.partial_claim = False
        self.pending = None
        self.seen = set()
        self.claimed = set()
        navigation = NavigationCheck(self.auto)
        quiet_page = last_tab = None
        while not timer.reached():
            previous_quiet, quiet_page = quiet_page, None
            self.report_detail = "任务领奖截图失败，请检查游戏窗口"
            with raw_ocr():
                captured = self.auto.take_screenshot()
            if captured is None:
                self.logger.error("领取任务奖励时截图失败")
                return False
            if time.monotonic() >= self.deadline:
                break

            self.report_detail = "未确认任务页面，请检查游戏窗口"
            page = self._page()
            previous_tab, last_tab = last_tab, page if self.sidebar else None
            if page is TaskPage.OTHER:
                self.report_detail = "当前为主线或目标页，已停止领奖"
                self.logger.warning(self.report_detail)
                return False
            if page is TaskPage.BLOCKED:
                self.report_detail = "检测到活动或凭证页，已停止领奖"
                self.logger.error("当前页面包含活动或凭证标题，已停止任务领奖")
                return False
            if not self.entry_clicks:
                # 预检后页面也可能发生变化，必须按当前截图再次确认主页。
                with navigation.entrance_attempt():
                    if (not self.sidebar and page is TaskPage.UNKNOWN and self.auto.is_home()
                            and self._click("任务", ENTRY)):
                        self.entry_clicks = 1
                time.sleep(.4)
                continue

            if self.pending and self.sidebar:
                if page not in (self.pending, TaskPage.UNKNOWN):
                    self.report_detail = f"{self.pending.value}领奖后页面已变化，停止操作，请核对奖励"
                    self.logger.warning(self.report_detail)
                    return False
                try:
                    # 只在本轮领取后、菜单被遮挡时处理道具弹窗。再见到菜单时重新计帧。
                    if page is not TaskPage.UNKNOWN:
                        self.receipt.reset_pair()
                    elif self.receipt.update(self.auto, self.deadline):
                        time.sleep(.3)
                        continue
                except ConfirmationInterrupted:
                    self.report_detail = "道具弹窗核对中断，已停止，请检查当前页面，勿重复领取"
                    self.logger.warning(self.report_detail)
                    return False
            if page is TaskPage.CONFLICT:
                self.conflict = True
                self.home_frames = 0
                time.sleep(.25)
                continue
            if self.pending and not (self.sidebar and self.receipt.seen):
                # 切到了另一页时，不能将该页的按钮或弹窗当作上一次操作的结果。
                if page not in (self.pending, TaskPage.UNKNOWN):
                    time.sleep(.25)
                    continue
                if self._handle_popup():
                    continue
            if page is TaskPage.UNKNOWN:
                if self.sidebar:
                    self.home_frames = 0
                    self.saw_tab = True
                elif not self.conflict:
                    with navigation.entrance_attempt():
                        self._check_entry()
                time.sleep(.25)
                continue
            if page is TaskPage.DAILY and self.periodic_selected:
                time.sleep(.2)
                continue

            if self.sidebar and previous_tab is not page:
                # 选中行在转场或鼠标经过时会变色。跨帧确认后才允许领取或切换标签。
                self.home_frames = 0
                self.saw_tab = True
                time.sleep(.2)
                continue

            if self.sidebar and page is TaskPage.PERIODIC and not self.periodic_selected:
                # 游戏可能记住上次打开的标签。始终先检查日常，再检查定期。
                with navigation.entrance_attempt():
                    if not self.requested_daily and not self.seen and self._click("日常", DAILY_TAB):
                        self.requested_daily = True
                        self.logger.info("当前选中定期，先切回日常")
                time.sleep(.3)
                continue

            if page not in self.seen:
                self.logger.info("已确认%s任务页", page.value)
                self.seen.add(page)
            self.home_frames = 0
            self.conflict = False
            if self._check_claim(page):
                time.sleep(.2)
                continue
            if time.monotonic() >= self.deadline:
                break
            # 转场时标题可能比按钮先出现，点击后回执也可能晚一帧。
            # 连续两帧在同一页无可处理操作后，才能判空、切页或结束。
            quiet_page = page
            if previous_quiet is not page:
                time.sleep(.3)
                continue
            # 点击关闭不表示返回成功。原标签稳定且领取按钮消失后才记回执。
            if self.pending and self.sidebar and self.receipt.seen:
                if self.receipt.confirmed:
                    self.receipts += 1
                self.daily_checked = True
            self.pending = None
            if page is TaskPage.PERIODIC:
                return self._finish()
            try:
                self._inspect_daily()
            except StaleInput:
                if self.pending or not navigation.discard_stale():
                    raise
                quiet_page = last_tab = None
                continue
            if self.pending or self.periodic_selected:
                quiet_page = None

        self.report_detail = self._timeout_reason()
        self.logger.error("领取任务奖励超时")
        return False
