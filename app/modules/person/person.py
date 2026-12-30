import math
import re
import time

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    NavigationCheck,
    StaleInput,
    raw_ocr,
)
from app.common.operatives import OPERATIVES, exact_labels, playable_codes
from app.common.screen_labels import crop
from app.modules.automation.timer import Timer
from app.modules.person.story_scan import NAMES, TAB, StoryScan, visible_cards


class PersonModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.power_times = None
        names = config.toDict().get("home_interface_person", {})
        self.character_list = list(playable_codes(names))
        all_characters = config.all_characters.value
        count = all_characters if type(all_characters) is int and 0 < all_characters <= 100 else 0
        self.pages = math.ceil(max(count, len(OPERATIVES)) / 4) + 1
        self.no_chip = False
        self.is_log = False
        self.report_detail = ""

    def run(self):
        self.report_detail = ""
        if not self.character_list:
            self.report_detail = "请先选择可刷取碎片的角色"
            self.logger.info("未选择有效角色，已跳过角色碎片")
            return None
        self.is_log = config.isLog.value
        self.report_detail = "进入个人故事前未确认游戏主页"
        if self.auto.back_to_home() is False:
            return False
        result = self.enter_person()
        if result is True:
            result = self._run_characters()
        try:
            self.auto.back_to_home()
        except Exception:
            self.report_detail += "，返回主页未确认"
            raise
        return result

    def _run_characters(self):
        result = None
        completed = 0
        skipped = ""
        skipped_slots = []
        try:
            for index, character in enumerate(self.character_list, 1):
                self.report_detail = f"第 {index} 位角色定位未完成"
                self._rewind()
                # 回到最左侧后仍有滑动动画，立即取图会跳过第一屏。
                time.sleep(1.15)
                outcome = self.find_person_and_quick_fight(character)
                if outcome is True:
                    completed += 1
                    self.report_detail = skipped
                elif outcome is None:
                    # 前面有角色跳过时，后续成功不能把它的原因覆盖掉。
                    if not self.no_chip and len(self.character_list) > 1:
                        skipped_slots.append(str(index))
                        self.report_detail = f"第 {'、'.join(skipped_slots)} 位{self.report_detail}"
                    skipped = self.report_detail
                if outcome is not None:
                    result = outcome
                if outcome is False or self.no_chip:
                    break
        finally:
            if completed:
                summary = f"速战完成 {completed}/{len(self.character_list)} 人"
                self.report_detail = f"{summary}，{self.report_detail}" if self.report_detail else summary
        return result

    def _story_tab(self):
        return self.auto.find_element("个人故事", "text", include=False, crop=TAB, is_log=False)

    @raw_ocr()
    def _rewind(self):
        """进入故事或完成上一名角色后，回到列表左侧。只有尚未发出滚轮时才能重新核对。"""
        scan = StoryScan(navigation=NavigationCheck(self.auto))
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            if scan.recovering and self.auto.take_screenshot() is None:
                raise ConfirmationInterrupted("重新核对个人故事列表时截图失败")
            try:
                scan.check_input(self.auto)
                if scan.recovering:
                    cards = visible_cards(self.auto) if self._story_tab() else ()
                    status = scan.stable(cards)
                    if status == "unknown":
                        raise ConfirmationInterrupted("未确认个人故事列表，已停止翻页")
                    if status != "ready":
                        time.sleep(.25)
                        continue
                self.scroll_page(-1, self.pages, deadline=min(deadline, time.monotonic() + 3))
                return
            except StaleInput:
                if not scan.discard_motion():
                    raise
                self.report_detail = "个人故事回到首屏前检测到鼠标移动，等待重新确认列表"
        raise ConfirmationInterrupted("重新核对个人故事列表超时")

    @raw_ocr()
    def enter_person(self):
        timeout = Timer(30).start()
        while not timeout.reached():
            self.report_detail = "进入个人故事时截图失败，请检查窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("进入个人故事时截图失败")
                return False
            self.report_detail = "未确认个人故事页面"
            # 已进入
            if self._story_tab():
                return True
            if self.auto.click_element("个人故事", "text", crop=(673 / 1920, 806 / 1080, 953 / 1920, 889 / 1080),
                                       is_log=self.is_log):
                time.sleep(0.3)
                continue
            if self.auto.click_element("战斗", "text", crop=(1510 / 1920, 450 / 1080, 1650 / 1920, 530 / 1080),
                                       is_log=self.is_log, extract=[(39, 39, 56), 128]):
                time.sleep(0.3)
                continue

        self.report_detail = "等待个人故事页超时"
        self.logger.error("进入个人故事超时")
        return False

    @raw_ocr()
    def find_person_and_quick_fight(self, person_name):
        labels = exact_labels(person_name)
        if not labels:
            self.report_detail = "角色代号无效，请重新选择角色"
            return None
        deadline = time.monotonic() + 50
        timeout = Timer(50).start()
        scan = StoryScan(navigation=NavigationCheck(self.auto))
        state = "search"
        chip_used = False
        while not timeout.reached():
            self.report_detail = "角色碎片截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("刷取角色碎片时截图失败")
                return False
            self.report_detail = "角色速战结果未确认"
            if state == "return":
                self.report_detail = "速战后未确认返回个人故事"
                if self._story_tab():
                    self.report_detail = "速战完成，已返回个人故事"
                    return True
                time.sleep(.25)
                continue
            if state == "battle":
                if self.auto.click_element("完成", "text", crop=crop((880, 968, 1033, 1024)),
                                           include=False, action="verified_click", deadline=deadline, is_log=self.is_log):
                    state = "return"
                time.sleep(.5)
                continue
            if state in ("select", "start"):
                # 只有本轮点击指定人物的“速战”后，才允许操作作战确认框。
                if self.auto.find_element(["购买", "兑换", "充值", "数据金", "比特金", "记忆嵌片"], "text",
                                          crop=crop((350, 180, 1580, 910)), is_log=False):
                    self.report_detail = "角色速战出现额外消耗提示，已停止确认"
                    return False
                if not self.auto.find_element("快速作战", "text", include=False, crop=crop((825, 219, 1094, 303)),
                                              is_log=self.is_log):
                    time.sleep(.25)
                    continue
                if state == "select":
                    if self.auto.click_element("最大", "text", include=False, crop=crop((1204, 665, 1364, 767)),
                                               action="verified_click", deadline=deadline, is_log=self.is_log):
                        state = "start"
                    time.sleep(.4)
                elif self.auto.click_element("开始作战", "text", include=False, crop=crop((814, 793, 1106, 875)),
                                             action="verified_click", deadline=deadline, is_log=self.is_log):
                    state = "battle"
                    time.sleep(1.5)
                else:
                    time.sleep(.25)
                continue
            if chip_used and self.auto.click_element('获得道具', 'text', crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080),
                                                      is_log=self.is_log):
                time.sleep(0.3)
                continue
            self.report_detail = "未能定位所选角色"
            try:
                scan.check_input(self.auto)
            except StaleInput:
                if chip_used or not scan.discard_motion():
                    raise
                continue
            tab = self._story_tab()
            pos = self.auto.find_element(labels, "text", include=False, crop=crop(NAMES),
                                         is_log=self.is_log) if tab else None
            if pos:
                if scan.recovering:
                    cards = visible_cards(self.auto)
                    status = scan.stable(cards if any(code == person_name for _, code in cards) else ())
                    if status == "unknown":
                        raise ConfirmationInterrupted("鼠标移动后未确认角色位置，已停止")
                    if status != "ready":
                        time.sleep(.25)
                        continue
                self.report_detail = "未能确认个人故事剩余次数"
                self.update_power_times()
                if self.power_times is None:
                    self.logger.error("未能确认剩余次数，停止刷取角色碎片")
                    return False
                if self.power_times == 0 and config.CheckBox_is_use_chip.value is not True:
                    self.report_detail = "次数已用完，未启用记忆嵌片"
                    self.logger.info("剩余次数为 0，未启用记忆嵌片，跳过剩余人物")
                    self.no_chip = True
                    return None
                self.report_detail = "未找到对应速战按钮，请检查解锁状态"
                quick_fight_pos = self.find_quick_fight(pos[1], person_name)
                if not quick_fight_pos:
                    self.logger.warning(f"未找到{person_name}的速战，已跳过")
                    return None
                if self.power_times == 0:
                    if chip_used:
                        self.report_detail = "确认嵌片后次数仍为零，已停止"
                        self.logger.error("使用嵌片后次数仍为 0，停止重复使用")
                        return False
                    if not self.use_chip():
                        return None if self.no_chip else False
                    chip_used = True
                    scan = StoryScan()
                    continue
                self.report_detail = "未能打开角色速战窗口"
                if not self.auto.click_element_with_pos(quick_fight_pos, action="verified_click", deadline=deadline):
                    return False
                state = "select"
                time.sleep(0.5)
            else:
                cards = visible_cards(self.auto) if tab else ()
                # 两次识别有分歧时不翻过可能包含目标的这一页。
                if any(code == person_name for _, code in cards):
                    cards = ()
                action = scan.observe(cards)
                if action == "unknown":
                    self.report_detail = "未确认个人故事列表，已停止翻页"
                    return False
                if action == "end":
                    self.report_detail = "个人故事列表不再移动，未找到所选角色"
                    return False
                if action == "scroll":
                    try:
                        self.scroll_page(deadline=deadline)
                    except StaleInput:
                        if chip_used or not scan.discard_motion():
                            raise
                        continue
                    scan.scrolled(cards)
                    time.sleep(.8)
                else:
                    time.sleep(.25)
        self.report_detail = {
            "search": "查找角色超时，请检查解锁状态",
            "select": "等待速战确认窗口超时",
            "start": "启动角色速战超时",
            "battle": "等待角色速战完成超时",
            "return": "速战后等待个人故事页超时",
        }[state]
        self.logger.error("刷取角色碎片超时")
        return False

    def find_quick_fight(self, name_pos, person_name):
        """
        根据角色名位置寻找最佳的速战
        :param person_name: 角色名
        :param name_pos: (x,y)
        :return: (x,y)|none
        """
        # 保持和人物代号在同一帧，避免滚动期间用旧人名坐标在新画面中选择速战。
        if not self.auto.find_element("速战", "text", include=False, crop=crop((0, 855, 1920, 929)), is_log=False):
            return None
        pos, min_distance = self.auto.find_target_near_source(
            "速战", name_pos, need_update_ocr=False, include=False, is_log=False,
        )
        if not pos:
            return None
        if (min_distance < 250 / self.auto.scale_x
                and abs(pos[0] - name_pos[0]) * self.auto.scale_x <= 145
                and 56 <= (pos[1] - name_pos[1]) * self.auto.scale_y <= 178):
            self.logger.info(f"找到对应的“速战”：({pos},{min_distance})")
            return pos
        self.logger.warning(f"“速战”按钮与{person_name}的卡片位置不符，已跳过")
        return None

    def use_chip(self):
        """
        使用记忆嵌片
        :return:
        """
        timeout = Timer(20).start()
        opened = False
        while not timeout.reached():
            if config.CheckBox_is_use_chip.value is not True or self.power_times != 0:
                self.report_detail = "嵌片设置或剩余次数已变化，已停止"
                return False
            self.report_detail = "检查记忆嵌片时截图失败"
            if self.auto.take_screenshot() is None:
                self.logger.error("使用记忆嵌片时截图失败")
                return False

            self.report_detail = "未确认记忆嵌片窗口"
            # 道具不足，返回false
            if self.auto.find_element('没有该类道具', 'text', crop=(821 / 1920, 511 / 1080, 1092 / 1920, 568 / 1080),
                                      is_log=self.is_log):
                self.no_chip = True
                self.report_detail = "次数已用完，记忆嵌片不足"
                return False
            if opened:
                # 验证本次弹窗确实涉及嵌片，不凭“是否”确认其他消费，也不默认选择最大数量。
                prompt = (588 / 1920, 275 / 1080, 1324 / 1920, 460 / 1080)
                if self.auto.find_element(["购买", "兑换", "充值", "数据金", "比特金"], "text", crop=prompt,
                                          is_log=self.is_log):
                    self.report_detail = "嵌片弹窗涉及消费，已停止确认"
                    self.logger.error("嵌片弹窗涉及购买或兑换，已停止")
                    return False
                if (self.auto.find_element("记忆嵌片", "text", crop=prompt, is_log=self.is_log)
                        and self.auto.find_element("是否", "text", crop=(588 / 1920, 309 / 1080, 1324 / 1920, 384 / 1080),
                                                   is_log=self.is_log)
                        and self.auto.click_element('确定', 'text', crop=(1353 / 1920, 729 / 1080, 1528 / 1920, 800 / 1080),
                                                    include=False, is_log=self.is_log)):
                    time.sleep(1)
                    return True
                continue
            # 点添加嵌片
            if self._story_tab():
                opened = self.auto.click_element_with_pos(pos=(int(1574 / self.auto.scale_x), int(50 / self.auto.scale_y)))
                time.sleep(0.5)
        self.report_detail = "等待记忆嵌片确认超时"
        self.logger.error("使用记忆嵌片超时")
        return False

    @raw_ocr()
    def scroll_page(self, direction: int = 1, page=1, *, deadline=None):
        # 回到首屏保留原有总距离。向后每次约三张卡片，让相邻页面有重叠区域。
        delta = 7000 * page if direction < 0 else -3980
        if deadline is None:
            deadline = time.monotonic() + 3
        if not self.auto.verified_scroll(int(904 / self.auto.scale_x), int(538 / self.auto.scale_y),
                                         delta, deadline=deadline):
            raise ConfirmationInterrupted("个人故事翻页中断")

    def update_power_times(self):
        """只接受当前画面中唯一可确认的剩余次数，不复用上次识别结果。"""
        self.power_times = None
        result = self.auto.read_text_from_crop(crop=(1430 / 1920, 15 / 1080, 1554 / 1920, 104 / 1080))
        if not isinstance(result, (list, tuple)) or len(result) != 1:
            return
        first = result[0]
        if not isinstance(first, (list, tuple)) or not first or not isinstance(first[0], str):
            return
        self.power_times = self.detect_times(first[0].replace("／", "/").replace(" ", ""))
        if self.power_times is not None:
            self.logger.info(f"个人故事剩余次数：{self.power_times}")

    @staticmethod
    def detect_times(text: str):
        """
        通过文本检查还有多少次刷取次数
        :param text:格式为“**/**”,str
        :return: '/'前面的嵌片数量
        """
        match = re.fullmatch(r"(\d+)/(\d+)", text)
        if match and int(match.group(2)) > 0:
            return int(match.group(1))
        return None
