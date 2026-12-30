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
from app.modules.use_power.abyss import (
    BATTLE_ENTRY,
    CARDS,
    LOWER,
    ROUTINE_ENTRY,
    ROUTINE_TAB,
    read_card,
    read_entry,
    read_map,
)


def power_skip_reason() -> str:
    """沿用旧选项编号，只有明确选择常规后勤时才允许消耗体力。"""
    mode = config.ComboBox_power_usage.value
    if type(mode) is int and mode == 0:
        return "活动材料本已停用，已跳过刷体力和使用体力药"
    if type(mode) is not int or mode != 1:
        return "未选择常规后勤，已跳过刷体力和使用体力药"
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
        self._medicine_clicked = False
        self._quick_cost = 0

    def run(self):
        self.report_detail = ""
        self._medicine_clicked = False
        self._quick_cost = 0
        reason = power_skip_reason()
        if reason:
            self.report_detail = reason
            self.logger.info(reason)
            return None

        self.is_log = config.isLog.value
        use_medicine = config.CheckBox_is_use_power.value is True
        if use_medicine:
            self.day_num = config.ComboBox_power_day.value + 1

        self.report_detail = "后勤开始前未确认游戏主页"
        if not self.auto.back_to_home():
            return False
        try:
            if use_medicine:
                if not self.check_power():
                    return False
                self.report_detail = "检查体力后未确认游戏主页"
                if not self.auto.back_to_home():
                    return False
            if not self.by_routine_logistics():
                return False
            try:
                if not self.auto.back_to_home():
                    self.report_detail += "，返回主页未确认"
                    return False
            except Exception:
                self.report_detail += "，返回主页未确认"
                raise
        except ConfirmationInterrupted:
            self.report_detail = f"后勤核对中断，请检查当前页面。{self.report_detail}"
            raise
        finally:
            if self._quick_cost:
                self.report_detail = f"已点开始作战，窗口显示消耗 {self._quick_cost} 感知。{self.report_detail}"
            if self._medicine_clicked:
                self.report_detail = f"已点用药确认，{self.report_detail}"
        self.logger.info("常规后勤检查完毕，已跳过活动领奖")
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
        self.logger.error("刷常规后勤超时")
        return False

    @raw_ocr()
    def by_routine_logistics(self):
        """通过常规后勤使用体力"""
        deadline = time.monotonic() + 50
        timeout = Timer(50).start()
        if not self._open_routine(timeout, deadline):
            return False
        enter_battle = enter_chasm = False
        scrolls = missing = 0
        previous = previous_input = None
        selection = NavigationCheck(self.auto)
        battle_stage = '发起速战'
        missing_dialog = 0

        while not timeout.reached():
            self.report_detail = "后勤截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("刷常规后勤时截图失败")
                return False

            if not enter_chasm:
                target = "深渊" if enter_battle else "浴火之战"
                self.report_detail = f"未能确认「{target}」，请检查关卡列表"
                stamp = getattr(self.auto, "_input_at_capture", None)
                if stamp is None:
                    raise ConfirmationInterrupted("关卡核对期间的键鼠输入状态发生变化")
                if previous_input is not None and previous_input != stamp:
                    if not selection.discard_stale(motion_only=True):
                        raise ConfirmationInterrupted("关卡核对期间的键鼠输入状态发生变化")
                    previous = previous_input = None
                    continue
                previous_input = stamp
                position = read_map(self.auto) if enter_battle else read_card(self.auto)
                if position is None:
                    previous = None
                    missing += 1
                    if missing >= 10:
                        self.logger.error(self.report_detail)
                        return False
                    time.sleep(0.35)
                    continue
                missing = 0
                if not position.stable(previous):
                    previous = position
                    time.sleep(0.35)
                    continue
                previous = previous_input = None
                try:
                    if position.target:
                        # 仅用第二张稳定画面中的原始文字框。移动中断后必须从头核对两次。
                        area = LOWER if enter_battle else CARDS
                        if not self.auto.click_element(target, "text", include=False, crop=crop(area),
                                                       need_ocr=False, action="verified_click", deadline=deadline):
                            self.report_detail = f"未能选中「{target}」，已停止后勤"
                            return False
                        if enter_battle:
                            enter_chasm = True
                        else:
                            enter_battle = True
                        scrolls = 0
                        time.sleep(1)
                        continue

                    if scrolls >= (2 if enter_battle else 6):
                        self.logger.error(f"查找「{target}」滚动后仍无进展，已停止后勤")
                        return False
                    if not self.auto.verified_scroll(int(1280 / self.auto.scale_x), int(720 / self.auto.scale_y),
                                                     -8500 if enter_battle else -6000, deadline=deadline):
                        self.report_detail = f"查找「{target}」时滚动中断"
                        return False
                except StaleInput:
                    if not selection.discard_stale(motion_only=True):
                        raise
                    continue
                scrolls += 1
                time.sleep(1.4)
                continue

            self.report_detail = "后勤速战结果未确认"
            if self._payment_prompt():
                self.report_detail = "后勤出现消费提示，已停止速战"
                self.logger.error("常规后勤出现购买或兑换提示，已停止刷体力")
                return False
            if self._recovery_dialog():
                self.report_detail = "感知不足，未确认速战完成"
                self.auto.press_key('esc')
                self.logger.info("感知不足，已退出常规后勤，不再接收奖励")
                return True
            if battle_stage == '等待完成':
                if self.auto.click_element('完成', 'text', include=False,
                                           crop=(880 / 1920, 968 / 1080, 1033 / 1920, 1024 / 1080),
                                           is_log=self.is_log):
                    break
                self.auto.click_element('等级提升', 'text', include=False,
                                        crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080), is_log=self.is_log)
                time.sleep(0.2)
                continue

            dialog = self._quick_battle_dialog()
            if battle_stage == '发起速战':
                if dialog:
                    self.report_detail = "发现非本轮速战弹窗，已停止确认"
                    self.logger.error("出现非本轮发起的速战窗口，已停止刷体力")
                    return False
                if self.auto.click_element('速战', 'text', include=False,
                                           crop=(1368 / 1920, 963 / 1080, 1592 / 1920, 1), is_log=self.is_log,
                                           action="verified_click", deadline=deadline):
                    battle_stage = '选择次数'
                time.sleep(0.5)
                continue
            # 选择次数与执行速战必须分别验证当前帧，避免第二次点击落在新弹窗上。
            if battle_stage == '选择次数':
                if dialog:
                    if not self._quick_action("最大", deadline):
                        self.report_detail = "未能核对后勤速战的最大次数按钮"
                        self.logger.error("无法选择速战次数，已停止刷体力")
                        return False
                    battle_stage = '确认速战'
                time.sleep(0.5)
                continue
            # 切换最大次数后的首帧可能只有背景。仅空白面板允许短暂只读等待，
            # 原弹窗、消费提示、数量和消耗仍须在后续同一帧完整核对。
            if (not dialog and missing_dialog < 2 and self.auto.read_text_from_crop(
                    crop=crop((808, 219, 1368, 875)), is_log=False) == []):
                missing_dialog += 1
                time.sleep(.35)
                continue
            cost = self._read_abyss_cost() if dialog else None
            if not cost:
                self.report_detail = "未能核对深渊速战次数和感知消耗"
                self.logger.error(self.report_detail)
                return False
            if not self._quick_action("开始作战", deadline):
                self.report_detail = "未能核对后勤速战的开始作战按钮"
                self.logger.error("未能确认速战，已停止刷体力")
                return False
            self._quick_cost = cost
            battle_stage = '等待完成'
            time.sleep(0.5)
        else:
            if not enter_chasm:
                self.report_detail = "等待深渊难度稳定超时" if enter_battle else "查找浴火之战超时"
            else:
                self.report_detail = f"后勤速战超时，停在「{battle_stage}」"
            self.logger.error("刷常规后勤超时")
            return False

        time.sleep(0.5)
        accepted = False
        for _ in range(3):
            self.report_detail = "速战完成，接收后勤时截图失败"
            if self.auto.take_screenshot() is None:
                self.logger.error("领取后勤时截图失败")
                return False
            self.report_detail = "速战完成，后勤接收结果未确认"
            if self._payment_prompt():
                self.report_detail = "速战完成，接收时出现消费提示"
                self.logger.error("接收后勤时出现购买或兑换提示，已停止")
                return False
            if self.auto.click_element('接收', 'text', include=False,
                                       crop=(982 / 1920, 964 / 1080, 1038 / 1920, 998 / 1080),
                                       is_log=self.is_log):
                accepted = True
                time.sleep(0.5)
                self.auto.press_key('esc')
                time.sleep(0.3)
        self.report_detail = "速战完成，已点击接收" if accepted else "速战完成，未触发接收"
        return True

    def _quick_battle_dialog(self):
        area = crop((825, 219, 1094, 303))
        return unique_button(self.auto.read_text_from_crop(crop=area, is_log=False), "快速作战")

    def _read_abyss_cost(self):
        # 当前深渊每次消耗 40 感知。核对两处独立数字，不能把“最大”按钮响应当作扣费成功。
        # 4K 的孤立数字 1 在偏右的窄框中会被读成 L。以数量框中心留出上下边距，
        # 原文必须是唯一的正整数，绝不把字母改写成次数。
        rows = self.auto.read_text_from_crop(crop=crop((838, 665, 974, 769)), is_log=False)
        if not isinstance(rows, (tuple, list)) or not rows or not isinstance(rows[0], (tuple, list)) or not rows[0]:
            return None
        count = rows[0][0]
        if not isinstance(count, str) or not re.fullmatch(r"[1-9][0-9]?", count) or not unique_button(rows, count):
            return None
        cost = int(count) * 40
        price = self.auto.read_text_from_crop(crop=crop((943, 331, 1066, 407)), is_log=False)
        return cost if unique_button(price, f"-{cost}") else None

    def _quick_action(self, name, deadline):
        # 点击必须来自当前速战窗口的原始文字框，不能在加载帧上发送固定坐标。
        area = crop({"最大": (1204, 665, 1364, 767), "开始作战": (814, 793, 1106, 875)}[name])
        rows = self.auto.read_text_from_crop(crop=area, is_log=False)
        return unique_button(rows, name) and self.auto.click_element(
            name, "text", include=False, crop=area, need_ocr=False, action="verified_click", deadline=deadline,
        )
