import datetime
import os.path
import re
import sys
import threading
import time

import cv2
import numpy as np
from PyQt5.QtCore import QRect, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt5.QtWidgets import QApplication, QFrame, QSizePolicy
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import (
    MessageBox,
    MSFluentWindow,
    NavigationItemPosition,
    SplashScreen,
    SystemThemeListener,
    isDarkTheme,
    setThemeColor,
)

from ..common import resource  # noqa: F401  注册 Qt 资源
from ..common.config import config
from ..common.icon import Icon
from ..common.logger import logger
from ..common.matcher import matcher
from ..common.signal_bus import signalBus
from ..common.utils import get_local_version
from ..common.window_status import keep_cursor_enabled
from ..modules.ocr import ocr
from ..repackage.custom_message_box import CustomMessageBox
from ..ui.daily_widgets import DARK, LIGHT
from ..ui.display_interface import DisplayInterface
from .additional_features import Additional
from .help import Help
from .home import Home
from .ocr_replacement_table import OcrReplacementTable
from .setting_interface import SettingInterface
from .trigger import Trigger


def _window_title():
    title = "SAA 日常维护版"
    if getattr(sys, "frozen", False):
        # 只取本地修复版的编号，不能把用户重命名的文件或完整路径写入标题和日志。
        match = re.fullmatch(r"SAA-Daily-(修复版[0-9]+)\.exe", os.path.basename(sys.executable))
        if match:
            title += f" · {match[1]}"
    if keep_cursor_enabled(sys.argv):
        title += " · 保持光标"
    return title


def _window_placement(position, screens):
    """沿用仍在当前桌面内的逻辑坐标。缩放或换屏后须能看到完整窗口。"""
    screen = screens[0]
    restored = False
    if isinstance(position, (tuple, list)) and len(position) == 2 and all(type(v) is int for v in position):
        x, y = position
        for area in screens:
            if area.left() <= x <= area.right() and area.top() <= y <= area.bottom():
                screen = area
                restored = True
                break
    size = QSize(1190, 800).boundedTo(screen.size())
    rect = QRect(screen.topLeft(), size)
    if restored:
        rect.moveTo(min(x, screen.right() + 1 - size.width()), min(y, screen.bottom() + 1 - size.height()))
    else:
        rect.moveCenter(screen.center())
    return screen, rect


class MainWindow(MSFluentWindow):

    def __init__(self, self_check=False):
        super().__init__()
        self.self_check = self_check
        self.message_window = None
        self.initWindow()

        # create system theme listener
        self.themeListener = SystemThemeListener(self)

        # TODO: create sub interface
        self.displayInterface = DisplayInterface(self)
        self.homeInterface = Home('Home Interface', self)
        self.additionalInterface = Additional('Additional Interface', self)
        # 避免隐藏的小工具页面把日常窗口撑出高缩放显示器的工作区。
        self.additionalInterface.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.triggerInterface = Trigger('Trigger Interface', self)

        self.helpInterface = Help('Help Interface', self)
        self.tableInterface = OcrReplacementTable('Table Interface', self)
        self.settingInterface = SettingInterface(self)

        self.connectSignalToSlot()

        # add items to navigation interface
        self.initNavigation()
        self.splashScreen.finish()

        if self_check:
            return

        version = get_local_version() or ""
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-daily\.[0-9]+)?", version):
            version = "版本未知"
        logger.info("已启动 %s · %s", self.windowTitle(), version)

        # start theme listener
        self.themeListener.start()

        # 初始化ocr
        ocr_thread = threading.Thread(target=self.init_ocr)
        ocr_thread.daemon = True
        ocr_thread.start()

        # 手动复查入口优先于已保存的自动开始设置。本次运行由用户自行决定何时开始。
        if "--check-first" in sys.argv:
            self.stackedWidget.setCurrentWidget(self.homeInterface, False)
            self.homeInterface.check_capture()
        elif config.auto_start_task.value or '--auto' in sys.argv:
            if self.homeInterface.collect_only:
                logger.info("纯领取模式请进入游戏主页后手动开始")
            elif self.homeInterface.CheckBox_open_game_directly.isChecked():
                if config.LineEdit_game_directory.value == './':
                    logger.warning("未配置游戏路径，请先根据教程配置路径")
                else:
                    logger.info("开始自动运行日常")
                    self.homeInterface.on_start_button_click()
            else:
                logger.warning('未勾选"自动打开游戏"')

    def connectSignalToSlot(self):
        signalBus.micaEnableChanged.connect(self.setMicaEffectEnabled)
        signalBus.switchToSampleCard.connect(self.switchToSample)
        signalBus.showMessageBox.connect(self.showMessageBox)
        signalBus.showScreenshot.connect(self.showScreenshot)

    def initNavigation(self):
        # 图标按钮宽 64，左右各留 4。防止低缩放时隐藏滚动区的尺寸提示撑宽导航。
        self.navigationInterface.setFixedWidth(72)
        self.addSubInterface(self.displayInterface, FIF.PHOTO, '展示页')
        self.addSubInterface(self.homeInterface, FIF.HOME, '主页', FIF.HOME_FILL)
        self.addSubInterface(self.additionalInterface, FIF.APPLICATION, '小工具')
        self.addSubInterface(self.triggerInterface, FIF.COMPLETED, '触发器')
        self.addSubInterface(self.tableInterface, FIF.SYNC, '替换表')

        self.addSubInterface(self.helpInterface, FIF.HELP, '帮助', position=NavigationItemPosition.BOTTOM)
        self.addSubInterface(
            self.settingInterface, Icon.SETTINGS, '设置', Icon.SETTINGS_FILLED,
            NavigationItemPosition.BOTTOM)

        self.stackedWidget.setCurrentIndex(config.enter_interface.value, popOut=False)

    def init_ocr(self):
        try:
            ocr.instance_ocr()
        except Exception:
            logger.exception("文字识别无法初始化，请检查模型文件及运行环境")

    def initWindow(self):
        screens = [screen.availableGeometry() for screen in QApplication.screens()]
        screen, rect = _window_placement(config.position.value, screens)
        self.setMinimumSize(QSize(856, 618).boundedTo(screen.size()))
        self.resize(rect.size())
        self.setWindowIcon(QIcon(':app/resource/images/logo.png'))
        self.setWindowTitle(_window_title())

        setThemeColor("#009989")
        self.setMicaEffectEnabled(config.get(config.micaEnabled))
        # 先恢复云母选项，避免背景过渡动画在禁用云母后仍以透明色结束。
        self.setCustomBackgroundColor(QColor(LIGHT.base), QColor(DARK.base))

        # create splash screen
        self.splashScreen = SplashScreen(self.windowIcon(), self)
        self.splashScreen.setIconSize(QSize(150, 150))
        self.splashScreen.raise_()

        self.move(rect.topLeft())
        self.show()
        QApplication.processEvents()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if hasattr(self, 'splashScreen'):
            self.splashScreen.resize(self.size())

    def switchToSample(self, routeKey, index):
        """
        用于跳转到指定页面
        :param routeKey: 跳转路径
        :param index:
        :return:
        """
        interfaces = self.findChildren(QFrame)
        for w in interfaces:
            if w.objectName() == routeKey:
                self.stackedWidget.setCurrentWidget(w, False)
                # w.scrollToCard(index)

    def save_log(self):
        """保存所有log到html中"""

        def is_empty_html(content):
            """
            判断 HTML 内容是否为空
            """
            # 使用正则表达式匹配空的段落 (<p>) 或者换行 (<br />)
            empty_html_pattern = re.compile(r'<p[^>]*>\s*(<br\s*/?>)?\s*</p>', re.IGNORECASE)

            # 去掉默认的头部信息后，检查是否只剩下空的段落
            body_content = re.sub(r'<!DOCTYPE[^>]*>|<html[^>]*>|<head[^>]*>.*?</head>|<body[^>]*>|</body>|</html>', '',
                                  content, flags=re.DOTALL)
            return bool(empty_html_pattern.fullmatch(body_content.strip()))

        def save_html(path, content):
            """保存HTML内容，如果是空内容则跳过"""
            if not content or is_empty_html(content):
                return
            with open(path, "w", encoding='utf-8') as file:
                file.write(content)

        def clean_old_logs(log_dir, max_files=30):
            """清理旧日志文件，保留最多max_files个"""
            if not os.path.exists(log_dir):
                return

            all_logs = [
                f for f in os.listdir(log_dir)
                if f.endswith('.html') and os.path.isfile(os.path.join(log_dir, f))
            ]

            if len(all_logs) <= max_files:
                return

            # 按创建时间排序并删除最旧的文件
            all_logs.sort(key=lambda x: os.path.getctime(os.path.join(log_dir, x)))
            for file_to_remove in all_logs[:len(all_logs) - max_files]:
                os.remove(os.path.join(log_dir, file_to_remove))

        # 日志配置：目录、UI组件、文件名前缀
        log_configs = [
            ("./log/home", self.homeInterface.textBrowser_log, "home"),
            ("./log/fishing", self.additionalInterface.textBrowser_log_fishing, "fishing"),
            ("./log/action", self.additionalInterface.textBrowser_log_action, "action"),
            ("./log/jigsaw", self.additionalInterface.textBrowser_log_jigsaw, "jigsaw"),
            ("./log/water_bomb", self.additionalInterface.textBrowser_log_water_bomb, "water_bomb"),
            ("./log/alien_guardian", self.additionalInterface.textBrowser_log_alien_guardian, "alien_guardian"),
            ("./log/maze", self.additionalInterface.textBrowser_log_maze, "maze"),
            ("./log/massaging", self.additionalInterface.textBrowser_log_massaging, "massaging"),
            ("./log/drink", self.additionalInterface.textBrowser_log_drink, "drink")
        ]

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        for log_dir, text_browser, prefix in log_configs:
            # 确保日志目录存在
            os.makedirs(log_dir, exist_ok=True)

            # 清理旧日志
            clean_old_logs(log_dir)

            # 获取并保存日志内容
            log_content = text_browser.toHtml()
            filename = f"{prefix}_{timestamp}.html"
            save_html(os.path.join(log_dir, filename), log_content)

    def save_position(self):
        # 获取当前窗口的位置和大小
        geometry = self.geometry()
        position = (geometry.left(), geometry.top())
        config.set(config.position, position)

    def closeEvent(self, a0):
        home = self.homeInterface
        if home.tab_dialog is not None:
            # 检查线程收尾前不得销毁窗口或关闭 OCR。
            a0.ignore()
            home.tab_dialog.reject()
            return
        home.window_probe.cancel()
        if home.waiting_tasks is not None:
            home.cancel_wait()
        if home.start_thread is not None:
            # 不销毁正在运行的 QThread。先停止输入，等收尾及窗口还原完成后再关闭。
            a0.ignore()
            if not getattr(self, "_closing_daily", False):
                self._closing_daily = True
                home.start_thread.stop()
            return
        if self.self_check:
            super().closeEvent(a0)
            return
        ocr.stop_ocr()
        if self.themeListener.isRunning():
            self.themeListener.terminate()
            self.themeListener.wait()
        try:
            # 保存日志到文件
            self.save_log()
            self.save_position()
            # 保存缩放数据
            if config.saveScaleCache.value:
                matcher.save_scale_cache()
        except Exception:
            logger.exception("关闭助手时保存本地记录失败")
        super().closeEvent(a0)

    def _onThemeChangedFinished(self):
        super()._onThemeChangedFinished()

        # retry
        if self.isMicaEffectEnabled():
            QTimer.singleShot(100, lambda: self.windowEffect.setMicaEffect(self.winId(), isDarkTheme()))

    def showMessageBox(self, title, content):
        massage = MessageBox(title, content, self)
        if massage.exec():
            w = self.settingInterface
            self.stackedWidget.setCurrentWidget(w, False)
            w.scrollToAboutCard()
        else:
            pass

    def showScreenshot(self, screenshot):
        """
        展示当前截图
        :param screenshot:
        :return:
        """
        def ndarray_to_qpixmap(ndarray):
            # 确保ndarray是3维的 (height, width, channels)
            if ndarray.ndim == 2:
                ndarray = np.expand_dims(ndarray, axis=-1)
                ndarray = np.repeat(ndarray, 3, axis=-1)

            height, width, _ = ndarray.shape
            bytes_per_line = 3 * width
            # 显示需要rgb格式
            ndarray = cv2.cvtColor(ndarray, cv2.COLOR_BGR2RGB)

            # 将ndarray转换为QImage
            qimage = QImage(ndarray.data, width, height, bytes_per_line, QImage.Format_RGB888)

            # 将QImage转换为QPixmap
            return QPixmap.fromImage(qimage)

        def save_screenshot(ndarray):
            # 检查 temp 目录是否存在，如果不存在则创建
            if not os.path.exists('temp'):
                os.makedirs('temp')
            # cv2保存是bgr格式
            cv2.imwrite(f'temp/{time.time()}.png', ndarray)

        save_screenshot(screenshot)

        if not isinstance(self.message_window, CustomMessageBox):
            self.message_window = CustomMessageBox(self, '当前截图', 'image')
        screenshot_pixmap = ndarray_to_qpixmap(screenshot)
        # 按比例缩放图像
        scaled_pixmap = screenshot_pixmap.scaled(
            200, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation
        )
        self.message_window.content.setPixmap(scaled_pixmap)
        if self.message_window.exec():
            pass
        else:
            pass
