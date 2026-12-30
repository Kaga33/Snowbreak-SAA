import re
import time
from datetime import datetime, timedelta

from app.common.config import config
from app.common.confirmation import HomeTimeout, NavigationCheck, raw_ocr
from app.common.screen_labels import crop, screen_labels
from app.modules.automation.timer import Timer
from app.modules.chasm.rank_return import HEADER, READY, STAGE, RankReturn

ATTEMPTS = (1640, 568, 1850, 609)
QUICK = crop((1236, 943, 1552, 1080))


def _remaining_attempts(auto):
    rows = auto.read_text_from_crop(crop=crop(ATTEMPTS), is_log=False)
    labels = screen_labels(auto, rows, ATTEMPTS)
    if len(labels) != 1 or not .9 <= labels[0][1] <= 1:
        return None
    match = re.fullmatch(r"测评次数[：:]([0-9])/([1-9])", labels[0][0])
    if not match or int(match[1]) > int(match[2]):
        return None
    return int(match[1])


class ChasmModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = False
        self.report_detail = ""
        self.halt_queue = False
        self.claimed = False

    def run(self):
        self.report_detail = ""
        self.halt_queue = self.claimed = False
        if not self.is_in_time_range():
            self.report_detail = "当前不在拟境开放时段"
            self.logger.info('当前未开放拟境，已跳过')
            return None
        self.is_log = config.isLog.value
        self.report_detail = "进入拟境前未确认游戏主页"
        if self.auto.back_to_home() is False:
            raise HomeTimeout("进入拟境前未确认主页")
        result = self.chasm()
        route = None
        if result is True:
            result = self.receive_reward()
            if result is True:
                route = RankReturn(claimed=self.claimed)
        if self.halt_queue:
            return False
        try:
            if self.auto.back_to_home(route=route) is False:
                raise HomeTimeout("拟境返回主页未确认")
        except Exception:
            if route is not None:
                self.report_detail += "，" + route.status
            self.report_detail += "，返回主页未确认"
            raise
        return result

    @raw_ocr()
    def chasm(self):
        timeout = Timer(50).start()
        deadline = time.monotonic() + 50
        enter_second = False
        entered = False
        pending = False
        navigation = NavigationCheck(self.auto)
        while not timeout.reached():
            self.report_detail = "拟境截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                self.logger.error("精神拟境截图失败")
                return False

            self.report_detail = "未确认拟境测评页面"
            if self.auto.find_element('测评次数不足', 'text', crop=(1141 / 2560, 684 / 1440, 1420 / 2560, 747 / 1440),
                                      is_log=self.is_log):
                self.report_detail = "测评次数不足，未检查排行奖励"
                self.logger.info("测评次数不足，跳过本次拟境")
                return None
            # 只确认本轮发起的快速测评，不在其他弹窗中点击“确定”。
            if pending:
                self.report_detail = "快速测评结果未确认"
                if self.auto.find_element(['购买', '兑换', '充值', '数据金', '比特金', '付费'], 'text',
                                          crop=(350 / 1920, 180 / 1080, 1580 / 1920, 910 / 1080)):
                    self.report_detail = "拟境出现消费提示，已停止确认"
                    self.logger.error("拟境确认框包含消费提示，已停止")
                    return False
                if self.auto.click_element('确定', 'text', crop=(1888 / 2560, 980 / 1440, 2020 / 2560, 1059 / 1440),
                                           include=False, is_log=self.is_log):
                    pending = False
                    time.sleep(2)
                continue
            quick = self.auto.find_element("快速测评", "text", include=False, crop=QUICK, is_log=self.is_log)
            ready = self.auto.find_element("准备作战", "text", crop=crop(READY), include=False, is_log=self.is_log)
            attempts = _remaining_attempts(self.auto) if quick or ready else None
            if attempts == 0 and ready:
                self.logger.info("测评次数为零，跳过快速测评，只检查排行奖励")
                return True
            if quick:
                if not attempts:
                    self.halt_queue = True
                    self.report_detail = "无法确认剩余测评次数，未发起快速测评"
                    return False
                pending = self.auto.click_element_with_pos(quick, action="verified_click", deadline=deadline)
                if pending:
                    time.sleep(1)
                continue
            # 切换对手的过渡画面也没有“快速测评”，不能单凭缺少按钮判定完成。
            if ready:
                if enter_second or not self.is_after_wednesday_4am():
                    return True
                if self.auto.click_element("稳定值", "text", crop=(220 / 2560, 410 / 1440, 430 / 2560, 480 / 1440),
                                           is_log=self.is_log,
                                           extract=[(176, 175, 179), 128]):
                    enter_second = True
                    time.sleep(1)
                continue
            if entered:
                time.sleep(.3)
                continue
            with navigation.entrance_attempt():
                if self.auto.click_element("精神", "text", crop=(0, 758 / 1080, 1, 828 / 1080),
                                           is_log=self.is_log, deadline=deadline):
                    entered = True
                elif not self.auto.click_element("特别派遣", "text", crop=crop((181, 468, 422, 541)),
                                                 is_log=self.is_log, deadline=deadline):
                    self.auto.click_element("战斗", "text", crop=crop((1510, 450, 1650, 530)),
                                            is_log=self.is_log, extract=[(39, 39, 56), 128], deadline=deadline)
            time.sleep(.3)

        if pending:
            self.report_detail = "等待快速测评确认超时"
        elif enter_second:
            self.report_detail = "等待第二位对手的作战页超时"
        else:
            self.report_detail = "拟境测评超时，请检查作战页"
        self.logger.error("精神拟境超时")
        return False

    @raw_ocr()
    def receive_reward(self):
        timeout = Timer(10).start()
        deadline = time.monotonic() + 10
        opened = False
        navigation = NavigationCheck(self.auto)
        while not timeout.reached():
            self.report_detail = "已点领取，排行奖励结果未确认" if self.claimed else "已检查测评，排行奖励截图失败"
            if self.auto.take_screenshot() is None:
                self.halt_queue = True
                self.logger.error("领取拟境奖励时截图失败")
                return False
            if self.claimed:
                if self.auto.find_element('获得道具', 'text', crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080),
                                          is_log=self.is_log):
                    self.report_detail = "已检查测评，排行领奖后见到道具提示"
                    return True
                time.sleep(.2)
                continue
            self.report_detail = "已检查测评，未确认排行奖励页"
            if self.auto.find_element('排行奖励', 'text', crop=crop(HEADER), include=False, is_log=self.is_log):
                if self.auto.click_element('键领取', 'text', crop=(2226 / 2560, 1300 / 1440, 2430 / 2560, 1362 / 1440),
                                           action="verified_click", deadline=deadline, is_log=self.is_log):
                    self.claimed = True
                    self.report_detail = "已点领取，排行奖励结果未确认"
                    time.sleep(0.3)
                    continue
                self.report_detail = "已检查测评和排行奖励，未触发领取"
                return True
            if not opened and self.auto.find_element(['拟境', '精神'], 'text', crop=crop(STAGE),
                                                     is_log=self.is_log):
                point = int(143 / self.auto.scale_x), int(911 / self.auto.scale_y)
                with navigation.entrance_attempt():
                    opened = self.auto.click_element_with_pos(point, action="verified_click", deadline=deadline)
                    time.sleep(1)
            else:
                time.sleep(.2)

        # 排行页未确认时也不能交给通用退回流程，否则仍可能点中背景图标。
        self.halt_queue = True
        self.report_detail = "已点领取，等待道具提示超时" if self.claimed else "已检查测评，等待排行奖励页超时"
        self.logger.error("领取拟境奖励超时")
        return False

    @staticmethod
    def is_after_wednesday_4am():
        # 04:00 切换游戏日，周一凌晨仍属于上一轮的周日。
        return (datetime.now() - timedelta(hours=4)).weekday() >= 2

    @staticmethod
    def is_in_time_range():
        # 周二 10:00 至次周一 04:00。
        now = datetime.now()
        day = now.weekday()
        return day >= 2 or (day == 1 and now.hour >= 10) or (day == 0 and now.hour < 4)
