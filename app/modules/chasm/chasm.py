import time
from datetime import datetime, timedelta

from app.common.config import config
from app.modules.automation.timer import Timer


class ChasmModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = False
        self.report_detail = ""

    def run(self):
        self.report_detail = ""
        if not self.is_in_time_range():
            self.report_detail = "当前不在拟境开放时段"
            self.logger.info('当前未开放拟境，已跳过')
            return None
        self.is_log = config.isLog.value
        self.report_detail = "进入拟境前未确认游戏主页"
        self.auto.back_to_home()
        result = self.chasm()
        if result is True:
            result = self.receive_reward()
        try:
            self.auto.back_to_home()
        except Exception:
            self.report_detail += "，返回主页未确认"
            raise
        return result

    def chasm(self):
        timeout = Timer(50).start()
        enter_second = False
        pending = False
        while not timeout.reached():
            self.report_detail = "拟境截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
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
            if self.auto.click_element("快速测评", "text", include=False, crop=(1236 / 1920, 943 / 1080, 1552 / 1920, 1),
                                       is_log=self.is_log):
                pending = True
                time.sleep(1)
                continue
            # 切换对手的过渡画面也没有“快速测评”，不能单凭缺少按钮判定完成。
            if self.auto.find_element("准备作战", "text", crop=(
                    1675 / 1920, 988 / 1080, 1833 / 1920, 1051 / 1080), is_log=self.is_log):
                if enter_second or not self.is_after_wednesday_4am():
                    return True
                if self.auto.click_element("稳定值", "text", crop=(220 / 2560, 410 / 1440, 430 / 2560, 480 / 1440),
                                           is_log=self.is_log,
                                           extract=[(176, 175, 179), 128]):
                    enter_second = True
                    time.sleep(1)
                continue
            if self.auto.click_element("精神", "text", crop=(0, 758 / 1080, 1, 828 / 1080), is_log=self.is_log):
                continue
            if self.auto.click_element("特别派遣", "text", crop=(181 / 1920, 468 / 1080, 422 / 1920, 541 / 1080),
                                       is_log=self.is_log):
                time.sleep(0.3)
                continue
            if self.auto.click_element("战斗", "text", crop=(1510 / 1920, 450 / 1080, 1650 / 1920, 530 / 1080),
                                       is_log=self.is_log, extract=[(39, 39, 56), 128]):
                time.sleep(0.3)
                continue

        if pending:
            self.report_detail = "等待快速测评确认超时"
        elif enter_second:
            self.report_detail = "等待第二位对手的作战页超时"
        else:
            self.report_detail = "拟境测评超时，请检查作战页"
        self.logger.error("精神拟境超时")
        return False

    def receive_reward(self):
        timeout = Timer(10).start()
        claimed = False
        while not timeout.reached():
            self.report_detail = "已检查测评，排行奖励截图失败"
            if self.auto.take_screenshot() is None:
                self.logger.error("领取拟境奖励时截图失败")
                return False
            self.report_detail = "已检查测评，未确认排行奖励页"
            if claimed:
                self.report_detail = "已点领取，未确认排行奖励结果"
                if self.auto.find_element('获得道具', 'text', crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080),
                                          is_log=self.is_log):
                    self.report_detail = "已检查测评，排行领奖后见到道具提示"
                    return True
                continue
            if self.auto.find_element('排行奖励', 'text', crop=(0, 0, 233 / 1920, 118 / 1080), is_log=self.is_log):
                if self.auto.click_element('键领取', 'text', crop=(2226 / 2560, 1300 / 1440, 2430 / 2560, 1362 / 1440),
                                           is_log=self.is_log):
                    claimed = True
                    time.sleep(0.3)
                    continue
                self.report_detail = "已检查测评和排行奖励，未触发领取"
                return True
            if self.auto.find_element(['拟境', '精神'], 'text', crop=(73 / 1920, 56 / 1080, 218 / 1920, 112 / 1080),
                                      is_log=self.is_log):
                self.auto.click_element_with_pos((int(143 / self.auto.scale_x), int(911 / self.auto.scale_y)))
                time.sleep(1)

        self.report_detail = "已点领取，等待道具提示超时" if claimed else "已检查测评，等待排行奖励页超时"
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
