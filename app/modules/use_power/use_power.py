import re
import time

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    NavigationCheck,
    StaleInput,
    raw_ocr,
    unique_button,
    wait_for_idle,
)
from app.common.screen_labels import crop
from app.modules.automation.timer import Timer
from app.modules.get_reward.task_receipt import ReceiptView, TaskReceipt, read_receipt
from app.modules.use_power.abyss import (
    BATTLE_ENTRY,
    CARDS,
    EVENT,
    LOWER,
    REGULAR,
    ROUTINE_ENTRY,
    ROUTINE_TAB,
    read_card,
    read_entry,
    read_map,
)
from app.modules.use_power.application import (
    QUICK,
    battle_count,
    quick_entry,
    read_application,
    read_stage,
    read_titles,
)


def power_skip_reason() -> str:
    """活动后勤由新的独立设置启用，旧活动材料本一律跳过。"""
    mode = config.ComboBox_power_usage.value
    if type(mode) is int and mode == 0:
        return "当前设置不消耗体力，已跳过后勤和用药"
    if type(mode) is not int or mode not in (1, 2):
        return "未选择后勤刷取方式，已跳过刷体力和使用体力药"
    use_medicine = config.CheckBox_is_use_power.value
    if type(use_medicine) is not bool:
        return "体力药选项无效，已跳过刷体力"
    if use_medicine:
        day_index = config.ComboBox_power_day.value
        if type(day_index) is not int or not 0 <= day_index <= 5:
            return "请先选择体力药期限（1 至 6 天），已跳过刷体力"
    return ""


class UsePowerModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.day_num = 0
        self.is_log = False
        self.report_detail = ""
        self.stage = REGULAR
        self.halt_queue = False
        self._claims = 0
        self._last_claim = None
        self._medicine_clicked = False
        self._quick_cost = 0

    def run(self):
        self.report_detail = ""
        self.halt_queue = False
        self._claims = 0
        self._last_claim = None
        self._medicine_clicked = False
        self._quick_cost = 0
        reason = power_skip_reason()
        if reason:
            self.report_detail = reason
            self.logger.info(reason)
            return None

        self.stage = EVENT if config.ComboBox_power_usage.value == 2 else REGULAR
        self.is_log = config.isLog.value
        use_medicine = config.CheckBox_is_use_power.value is True
        if use_medicine:
            self.day_num = config.ComboBox_power_day.value + 1

        self.report_detail = "后勤开始前未确认游戏主页"
        if not self.auto.back_to_home():
            self.halt_queue = True
            return False
        try:
            if use_medicine:
                if not self.check_power():
                    return False
                self.report_detail = "检查体力后未确认游戏主页"
                if not self.auto.back_to_home():
                    self.halt_queue = True
                    return False
            if not self.by_routine_logistics():
                return False
            try:
                if not self.auto.back_to_home():
                    self.halt_queue = True
                    self.report_detail += "，返回主页未确认"
                    return False
            except Exception:
                self.report_detail += "，返回主页未确认"
                raise
        except ConfirmationInterrupted:
            self.report_detail = f"后勤核对中断，请检查当前页面。{self.report_detail}"
            raise
        finally:
            if self._claims:
                self.report_detail += f"。申请领取后已见进度减少 {self._claims} 次"
            if self._quick_cost:
                self.report_detail = f"已点开始作战，窗口显示消耗 {self._quick_cost} 感知。{self.report_detail}"
            if self._medicine_clicked:
                self.report_detail = f"已点用药确认，{self.report_detail}"
            self.report_detail = f"「{self.stage}」{self.report_detail}"
        self.logger.info("「%s」检查完毕，%s", self.stage, self.report_detail)
        return True

    def _payment_prompt(self):
        """只检查本帧的弹窗区域，包含说明和按钮，不读取顶部常驻货币栏。"""
        return self.auto.find_element(
            ['购买', '兑换', '充值', '数据金', '比特金', '付费', '支付', '消费', '售价', '价格'], 'text',
            crop=(350 / 1920, 180 / 1080, 1580 / 1920, 910 / 1080), is_log=self.is_log,
        )

    def _recovery_dialog(self):
        return self.auto.find_element('恢复感知', 'text', include=False,
                                      crop=(1044 / 1920, 295 / 1080, 1487 / 1920, 402 / 1080), is_log=self.is_log)

    def _expiration_label(self, results):
        """只匹配完整期限，优先用不足一天的试剂，再按天数从近到远选择。"""
        candidates = []
        for result in results:
            label = result[0]
            text = label.strip().replace('：', ':')
            if re.fullmatch(r'(?:[01]?[0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]', text):
                return label
            match = re.fullmatch(r'([1-6])\s*天', text)
            if match and int(match[1]) <= self.day_num:
                candidates.append((int(match[1]), label))
        return min(candidates)[1] if candidates else None

    @raw_ocr()
    def check_power(self):
        deadline = time.monotonic() + 50
        timeout = Timer(50).start()
        expiry_crop = (387 / 2560, 409 / 1440, 1023 / 2560, 495 / 1440)
        opened = False
        selected = False
        confirmed = False
        while not timeout.reached():
            self.report_detail = "检查体力时截图失败，请检查窗口"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                self.logger.error("检查体力时截图失败")
                return False

            self.report_detail = "未确认恢复感知窗口"
            if confirmed:
                self.report_detail = "体力药使用结果未确认"
                if self.auto.find_element('获得道具', 'text', include=False,
                                          crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080), is_log=self.is_log):
                    self.auto.press_key('esc')
                    selected = confirmed = opened = False
                elif self._payment_prompt():
                    self.report_detail = "出现消费提示，已停止后勤"
                    self.logger.error("用药后出现购买或兑换提示，已停止刷体力")
                    return False
                time.sleep(0.2)
                continue

            recovery = self._recovery_dialog()
            if (recovery or selected) and self._payment_prompt():
                self.report_detail = "恢复感知涉及消费，已停止后勤"
                self.logger.error("恢复感知弹窗涉及购买或兑换，已停止刷体力")
                return False
            if selected:
                if not recovery or not self.auto.click_element(
                        "确定", "text", include=False, crop=(1259 / 1920, 808 / 1080, 1422 / 1920, 864 / 1080),
                        is_log=self.is_log, action="verified_click", deadline=deadline):
                    self.report_detail = "未确认体力药使用窗口"
                    self.logger.error("无法确认体力药使用窗口，已停止刷体力")
                    return False
                confirmed = True
                self._medicine_clicked = True
                time.sleep(0.2)
                continue
            if recovery:
                opened = True
                self.report_detail = "未能确认体力药期限"
                results = self.auto.read_text_from_crop(crop=expiry_crop, is_log=self.is_log)
                label = self._expiration_label(results)
                if not label:
                    self.report_detail = "未识别到符合期限的体力药"
                    return True
                # 复用刚才的 OCR 结果和裁剪框，精确匹配，避免“1天”命中“11天”。
                selected = self.auto.click_element(label, "text", crop=expiry_crop, include=False, need_ocr=False,
                                                   action="verified_click", deadline=deadline)
                if not selected:
                    self.logger.error("未能确认体力药期限，停止本次刷体力")
                    return False
                time.sleep(0.2)
                continue

            if not opened and self.auto.is_home():
                pos = (int(910 / self.auto.scale_x), int(35 / self.auto.scale_y))
                opened = self.auto.click_element_with_pos(pos, action="verified_click", deadline=deadline)
                time.sleep(0.5)

        self.report_detail = "等待用药结果超时" if confirmed else "检查体力药超时，请核对恢复感知窗口"
        self.logger.error("检查体力超时")
        return False

    def _open_routine(self, timeout, deadline):
        """入口各点一次。过渡动画中旧按钮可能还在，不能据此再次打开或关闭菜单。"""
        self.report_detail = "等待后勤入口键鼠空闲"
        stamp = wait_for_idle(self.auto, timeout=3, quiet=.5)
        if stamp is None:
            raise ConfirmationInterrupted("无法确认后勤入口的键鼠状态")
        entrance = NavigationCheck(self.auto, stamp)
        battle_sent = routine_sent = False
        stage_end = min(time.monotonic() + 10, deadline)
        self.report_detail = "未确认大厅的「战斗」入口"
        while not timeout.reached() and time.monotonic() < stage_end:
            waiting = self.report_detail
            self.report_detail = "后勤入口截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                self.logger.error(self.report_detail)
                return False
            self.report_detail = waiting
            try:
                entrance.check_frame()
                if read_entry(self.auto, ROUTINE_TAB, "常规行动"):
                    return True
                entry = None
                if not routine_sent:
                    if battle_sent:
                        entry = read_entry(self.auto, ROUTINE_ENTRY, "常规行动")
                    elif self.auto.is_home():
                        entry = read_entry(self.auto, BATTLE_ENTRY, "战斗")
                        if entry:
                            # 若展开层仍露出主页和战斗入口，不能再把菜单收起。
                            entry = read_entry(self.auto, ROUTINE_ENTRY, "常规行动") or entry
                if not entry:
                    time.sleep(.25)
                    continue
                self.report_detail = f"未能点击「{entry.target}」入口"
                point = round(entry.x / self.auto.scale_x), round(entry.y / self.auto.scale_y)
                if not self.auto.click_element_with_pos(point, action="verified_click", deadline=stage_end):
                    return False
            except StaleInput:
                # 已点常规行动后只读底部页签。鼠标移动可等待静置，不能再点入口或放宽选关核对。
                if not entrance.discard_stale(motion_only=routine_sent):
                    raise
                self.logger.info("后勤入口键鼠状态变化，已丢弃旧画面，重新识别")
                continue
            if entry.target == "常规行动":
                routine_sent = True
                self.report_detail = "已点「常规行动」，未确认底部页签"
            else:
                battle_sent = True
                self.report_detail = "已点「战斗」，未确认右侧「常规行动」"
            self.logger.debug("已点击后勤入口「%s」，等待切页", entry.target)
            entrance.sent()
            stage_end = min(time.monotonic() + 10, deadline)
            time.sleep(.5)
        self.report_detail += "，等待超时"
        self.logger.error("等待常规行动入口超时")
        return False

    def _wait_overlay(self, receipt, deadline):
        # 仅本轮点过接收或申请领取才允许关闭道具提示。即使已点关闭，也要等遮罩消失。
        if receipt is None or receipt.sent:
            return read_receipt(self.auto) is not ReceiptView.ABSENT
        return receipt.update(self.auto, deadline)

    def _claim(self, panel, deadline):
        """只提交当前申请。回到原关卡看到进度扣除后，下一份申请才能再次进入核对。"""
        self.report_detail = "未能复核后勤申请，未点领取"
        if self._last_claim and not panel.stable(self._last_claim):
            return False
        if (self._payment_prompt() or self._recovery_dialog() or self._quick_battle_dialog()
                or read_receipt(self.auto) is not ReceiptView.ABSENT):
            return False
        check = NavigationCheck(self.auto)
        check.check_frame()
        size = self.auto.scale_x, self.auto.scale_y
        time.sleep(.35)
        if self.auto.take_screenshot() is None:
            self.halt_queue = True
            self.report_detail = "核对申请领取时截图失败"
            return False
        check.check_frame()
        current = read_application(self.auto, self.stage)
        if (not current or not current.ready or not current.stable(panel)
                or size != (self.auto.scale_x, self.auto.scale_y) or self._payment_prompt()
                or self._recovery_dialog() or self._quick_battle_dialog()
                or read_receipt(self.auto) is not ReceiptView.ABSENT or time.monotonic() >= deadline):
            return False
        point = round(current.button.x / size[0]), round(current.button.y / size[1])
        self.halt_queue = True
        self.report_detail = "申请领取结果未确认，请检查后勤进度，勿重复提交"
        if not self.auto.click_element_with_pos(point, action="verified_click", deadline=deadline):
            return False
        receipt = TaskReceipt()
        previous = None
        deadline = min(time.monotonic() + 14, deadline)
        for _ in range(24):
            time.sleep(.35)
            if time.monotonic() >= deadline:
                break
            if self.auto.take_screenshot() is None:
                self.report_detail = "申请领取后截图失败，结果未确认"
                return False
            if self._payment_prompt() or self._recovery_dialog() or self._quick_battle_dialog():
                return False
            if self._wait_overlay(receipt, deadline):
                previous = None
                continue
            updated = read_application(self.auto, self.stage)
            if (updated and updated.progress == current.progress - 100
                    and (updated.ready or updated.inactive)):
                if updated.stable(previous):
                    self.halt_queue = False
                    self._claims += 1
                    self._last_claim = updated
                    return True
                previous = updated
            else:
                previous = None
        return False

    def _select_stage(self, timeout, deadline):
        entered = False
        scrolls = missing = 0
        previous = previous_input = None
        size = self.auto.scale_x, self.auto.scale_y
        selection = NavigationCheck(self.auto)
        while not timeout.reached():
            self.report_detail = "后勤截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                return False

            target = ("深渊" if self.stage == REGULAR else "炼心之战速战或深渊") if entered else self.stage
            self.report_detail = f"未能确认「{target}」，请检查关卡列表"
            stamp = getattr(self.auto, "_input_at_capture", None)
            if stamp is None or size != (self.auto.scale_x, self.auto.scale_y):
                raise ConfirmationInterrupted("关卡核对期间的键鼠输入状态发生变化")
            if previous_input is not None and previous_input != stamp:
                if not selection.discard_stale(motion_only=True):
                    raise ConfirmationInterrupted("关卡核对期间的键鼠输入状态发生变化")
                previous = previous_input = None
                continue
            previous_input = stamp
            if entered:
                view = read_stage(self.auto, self.stage)
                panel = view.application if view else None
                if panel and panel.ready:
                    if not self._claim(panel, deadline):
                        return False
                    previous = previous_input = None
                    continue
                position = quick_entry(self.auto, view) if self.stage == EVENT else None
                if view and view.pending:
                    self.report_detail = "后勤申请进度或按钮未确认，未开始速战"
                elif view and not position:
                    position = read_map(self.auto, self.stage)
            else:
                position = read_card(self.auto, self.stage)
            if position is None:
                previous = None
                missing += 1
                if missing >= 10:
                    self.logger.error(self.report_detail)
                    return False
                time.sleep(.35)
                continue
            missing = 0
            if not position.stable(previous):
                previous = position
                time.sleep(.35)
                continue
            previous = previous_input = None
            try:
                if position.target == "速战":
                    return True  # 炼心之战直接进入详情时，下一帧仍须核对关卡和速战。
                if position.target:
                    area = LOWER if entered else CARDS
                    if not self.auto.click_element(position.target, "text", include=False, crop=crop(area),
                                                   need_ocr=False, action="verified_click", deadline=deadline):
                        self.report_detail = f"未能选中「{position.target}」，已停止后勤"
                        return False
                    time.sleep(1)
                    if entered:
                        return True
                    entered = True
                    scrolls = 0
                    continue
                if scrolls >= (2 if entered else 6):
                    self.logger.error(f"查找「{target}」滚动后仍无进展，已停止后勤")
                    return False
                if not self.auto.verified_scroll(int(1280 / self.auto.scale_x), int(720 / self.auto.scale_y),
                                                 -8500 if entered else -6000, deadline=deadline):
                    self.report_detail = f"查找「{target}」时滚动中断"
                    return False
            except StaleInput:
                if not selection.discard_stale(motion_only=True):
                    raise
                continue
            scrolls += 1
            time.sleep(1.4)
        self.report_detail = f"等待「{self.stage}」关卡稳定超时"
        return False

    @raw_ocr()
    def by_routine_logistics(self):
        """两种后勤都从常规行动进入。只允许本次选择的关卡，使用同一套速战核价。"""
        deadline = time.monotonic() + 80
        timeout = Timer(80).start()
        if not self._open_routine(timeout, deadline) or not self._select_stage(timeout, deadline):
            return False
        battle_stage = '发起速战'
        missing_dialog = 0
        guard = None
        size = self.auto.scale_x, self.auto.scale_y
        while not timeout.reached():
            self.report_detail = "后勤截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                return False
            self.report_detail = "后勤速战结果未确认"
            if size != (self.auto.scale_x, self.auto.scale_y):
                raise ConfirmationInterrupted("后勤速战期间窗口尺寸变化")
            if guard:
                guard.check_frame()
            if self._payment_prompt():
                self.report_detail = "后勤出现消费提示，已停止速战"
                self.logger.error(self.report_detail)
                return False
            if self._recovery_dialog():
                if self._quick_cost:
                    return False
                self.report_detail = "感知不足，未确认速战完成"
                if not self.auto.verified_escape(deadline):
                    return False
                self.logger.info(self.report_detail)
                return True
            if battle_stage == '等待完成':
                if self.auto.click_element('完成', 'text', include=False,
                                           crop=(880 / 1920, 968 / 1080, 1033 / 1920, 1024 / 1080),
                                           is_log=self.is_log, action="verified_click", deadline=deadline):
                    break
                self.auto.click_element('等级提升', 'text', include=False,
                                        crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080), is_log=self.is_log,
                                        action="verified_click", deadline=deadline)
                time.sleep(0.2)
                continue

            dialog = self._quick_battle_dialog()
            if battle_stage == '发起速战':
                if dialog:
                    self.report_detail = "发现非本轮速战弹窗，已停止确认"
                    self.logger.error("出现非本轮发起的速战窗口，已停止刷体力")
                    return False
                view = read_stage(self.auto, self.stage)
                panel = view.application if view else None
                if panel and panel.ready:
                    if not self._claim(panel, deadline):
                        return False
                    continue
                if not quick_entry(self.auto, view):
                    self.report_detail = f"未能确认{self.stage}详情和速战按钮"
                    time.sleep(.35)
                    continue
                if self.auto.click_element('速战', 'text', include=False, crop=crop(QUICK),
                                           need_ocr=False, is_log=self.is_log,
                                           action="verified_click", deadline=deadline):
                    battle_stage = '选择次数'
                    guard = self._guard_after_click()
                time.sleep(0.5)
                continue
            # 选择次数与执行速战必须分别验证当前帧，避免第二次点击落在新弹窗上。
            if dialog and read_titles(self.auto, self.stage) is None:
                self.report_detail = "速战时关卡或难度不一致，未开始作战"
                return False
            if battle_stage == '选择次数':
                if dialog:
                    if not self._quick_action("最大", deadline):
                        self.report_detail = "未能核对后勤速战的最大次数按钮"
                        self.logger.error("无法选择速战次数，已停止刷体力")
                        return False
                    battle_stage = '确认速战'
                    guard = self._guard_after_click()
                time.sleep(0.5)
                continue
            # 切换最大次数后的首帧可能只有背景。仅空白面板允许短暂只读等待，
            # 原弹窗、消费提示、数量和消耗仍须在后续同一帧完整核对。
            if (not dialog and missing_dialog < 2 and self.auto.read_text_from_crop(
                    crop=crop((808, 219, 1368, 875)), is_log=False) == []):
                missing_dialog += 1
                time.sleep(.35)
                continue
            cost = self._read_cost() if dialog else None
            if not cost:
                self.report_detail = f"未能核对{self.stage}速战次数和感知消耗"
                self.logger.error(self.report_detail)
                return False
            if not self._quick_action("开始作战", deadline):
                self.report_detail = "未能核对后勤速战的开始作战按钮"
                self.logger.error("未能确认速战，已停止刷体力")
                return False
            self._quick_cost = cost
            self.halt_queue = True
            self._last_claim = None
            guard = None
            battle_stage = '等待完成'
            time.sleep(0.5)
        else:
            self.report_detail = f"后勤速战超时，停在「{battle_stage}」"
            self.logger.error(self.report_detail)
            return False

        return self._settle(deadline)

    def _settle(self, deadline):
        """先处理本次速战的结算，再核对申请。两个按钮有可能相邻，不能互相充当回执。"""
        accepted = returned = False
        previous = receipt = None
        deadline = min(deadline, time.monotonic() + 24)
        confirmed = False
        for _ in range(12):
            time.sleep(.5)
            if time.monotonic() >= deadline:
                break
            self.report_detail = "速战完成，接收后勤时截图失败"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                self.logger.error("领取后勤时截图失败")
                return False
            self.report_detail = "速战完成，后勤接收结果未确认"
            if self._payment_prompt() or self._recovery_dialog() or self._quick_battle_dialog():
                self.report_detail = "速战完成，接收时出现消费提示"
                self.logger.error(self.report_detail)
                return False
            if self._wait_overlay(receipt, deadline):
                previous = None
                continue
            view = read_stage(self.auto, self.stage)
            if not view:
                previous = None
                continue
            panel = view.application
            if panel:
                if panel.ready:
                    if not self._claim(panel, deadline):
                        self.report_detail = "速战完成，" + self.report_detail
                        return False
                    if not self._last_claim.ready:
                        confirmed = True
                        break
                    previous = None
                    continue
                if panel.inactive and panel.stable(previous):
                    confirmed = True
                    break
                previous = panel
            elif view.has_panel:
                previous = None
            elif not accepted and self.auto.click_element(
                    "接收", "text", include=False, crop=crop((982, 964, 1038, 998)),
                    action="verified_click", deadline=deadline, is_log=self.is_log):
                accepted = True
                receipt = TaskReceipt()
                previous = None
                continue
            elif not returned and quick_entry(self.auto, view):
                # 详情遮住申请栏时，核对当前关卡再退一层。不要在未知画面上盲按 Esc。
                if not self.auto.verified_escape(deadline):
                    return False
                returned = True
                previous = None
                continue
            else:
                previous = None
        self.halt_queue = accepted and not confirmed
        self.report_detail = "速战完成，已点击接收" if accepted else "速战完成，未触发接收"
        self.report_detail += "，申请进度未满" if confirmed else "，未确认申请状态，请核对后勤"
        return confirmed

    def _guard_after_click(self):
        # 前台模式自身定位光标可能更新时间戳，故以该次操作结束时的状态为准。
        stamp = self.auto.input_handler.last_input()
        if stamp is None:
            raise ConfirmationInterrupted("无法核对速战操作后的键鼠状态")
        return NavigationCheck(self.auto, stamp)

    def _quick_battle_dialog(self):
        area = crop((825, 219, 1094, 303))
        return unique_button(self.auto.read_text_from_crop(crop=area, is_log=False), "快速作战")

    def _read_cost(self):
        # 两条路线只接受每次 40 感知。核对两处独立数字，不能把“最大”按钮响应当作扣费成功。
        # 4K 的孤立数字 1 在偏右的窄框中会被读成 L。以数量框中心留出上下边距，
        # 原文必须是唯一的正整数，绝不把字母改写成次数。
        count = battle_count(self.auto)
        if not count:
            return None
        cost = count * 40
        price = self.auto.read_text_from_crop(crop=crop((943, 331, 1066, 407)), is_log=False)
        return cost if unique_button(price, f"-{cost}") else None

    def _quick_action(self, name, deadline):
        # 点击必须来自当前速战窗口的原始文字框，不能在加载帧上发送固定坐标。
        area = crop({"最大": (1204, 665, 1364, 767), "开始作战": (814, 793, 1106, 875)}[name])
        rows = self.auto.read_text_from_crop(crop=area, is_log=False)
        return unique_button(rows, name) and self.auto.click_element(
            name, "text", include=False, crop=area, need_ocr=False, action="verified_click", deadline=deadline,
        )
