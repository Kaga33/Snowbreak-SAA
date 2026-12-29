import time

from app.common.config import config
from app.modules.automation.timer import Timer


class EnterGameModule:
    def __init__(self, auto, logger):
        self.auto = auto
        self.logger = logger
        self.is_log = True
        self.report_detail = ""

    def run(self):
        self.report_detail = ""
        self.is_log = config.isLog.value
        return self.handle_game()

    def handle_starter_new(self):
        """
        处理官方新启动器启动器窗口部分
        :return:
        """
        timeout = Timer(20).start()
        while not timeout.reached():
            self.report_detail = "启动器截图失败，请检查启动器窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("启动器截图失败")
                return False

            self.report_detail = "未确认游戏运行，请检查启动器"
            if self.auto.find_element('游戏运行中', 'text', crop=(0.5, 0.5, 1, 1), is_log=self.is_log):
                self.report_detail = "启动器显示游戏运行中"
                return True
            # 对截图内容做对应处理
            if self.auto.click_element('开始游戏', 'text', crop=(0.5, 0.5, 1, 1), action='move_click',
                                       is_log=self.is_log):
                # self.logger.info("游戏无需更新或更新完毕")
                continue
            if self.auto.find_element('正在更新', 'text', crop=(0.5, 0.5, 1, 1), is_log=self.is_log):
                # 还在更新
                time.sleep(5)
                continue
            if self.auto.click_element('继续更新', 'text', crop=(0.5, 0.5, 1, 1), action='mouse_click',
                                       is_log=self.is_log):
                time.sleep(5)
                continue
            if self.auto.click_element('更新', 'text', include=False, crop=(0.5, 0.5, 1, 1), action='mouse_click',
                                       is_log=self.is_log):
                time.sleep(2)
                self.logger.info("需要更新")
                continue
        self.report_detail = "启动游戏超时，请检查启动器更新进度"
        self.logger.error("启动器开始游戏超时")
        return False

    def handle_game(self):
        """处理游戏窗口部分"""
        timeout = Timer(180).start()
        while not timeout.reached():
            self.report_detail = "登录截图失败，请检查游戏窗口"
            if self.auto.take_screenshot() is None:
                self.logger.error("登录时截图失败")
                return False

            self.report_detail = "未确认游戏主页，请检查登录界面"
            if self.auto.click_element('获得道具', 'text', crop=(824 / 1920, 0, 1089 / 1920, 129 / 1080),
                                       is_log=self.is_log):
                # 关闭弹窗后必须在新截图中确认主页，才能继续日常任务。
                time.sleep(0.3)
                continue
            if self.auto.is_home():
                self.report_detail = "已确认游戏主页"
                self.logger.info("已进入游戏")
                return True

            if self.auto.click_element(['开始游戏', '游戏', '开始'], 'text', include=False, crop=(852 / 1920, 920 / 1080, 1046 / 1920, 981 / 1080),
                                       is_log=self.is_log):
                time.sleep(2)
                continue
            # 看到尘白禁区但是没看到开始游戏可以直接点尘白禁区跳过账号登录等待的那几秒
            if self.auto.click_element(['尘白禁区', '尘白', '禁区'], 'text',
                                       crop=(812 / 1920, 814 / 1080, 1196 / 1920, 923 / 1080),
                                       is_log=self.is_log):
                time.sleep(1)
                continue

            if self.auto.click_element(['X', 'x', '×'], 'text', include=False, crop=(1271 / 1920, 88 / 1080, 1890 / 1920, 367 / 1080),
                                       is_log=self.is_log):
                continue
            if self.auto.click_element("app/resource/images/start_game/newbird_cancel.png", "image",
                                       crop=(0.5, 0, 1, 0.5), is_log=self.is_log):
                continue

        self.report_detail = "等待游戏主页超时，请检查登录和弹窗"
        self.logger.error("进入游戏超时")
        return False
