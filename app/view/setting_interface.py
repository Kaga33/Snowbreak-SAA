# coding:utf-8
import os.path
import subprocess
import sys

from PyQt5.QtCore import Qt, QUrl
from PyQt5.QtGui import QDesktopServices, QFont
from PyQt5.QtWidgets import QWidget, QLabel
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import InfoBar
from qfluentwidgets import SettingCardGroup as CardGroup
from qfluentwidgets import (SwitchSettingCard, PrimaryPushSettingCard, ScrollArea,
                            ComboBoxSettingCard, ExpandLayout, setTheme, setFont, SettingCard)

from ..common.config import config, isWin11
from ..common.setting import AGREEMENT_URL, ISSUES_URL, REPO_URL, UPSTREAM_URL
from ..common.signal_bus import signalBus
from ..common.style_sheet import StyleSheet
from ..common.utils import get_local_version


class SettingCardGroup(CardGroup):

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        setFont(self.titleLabel, 14, QFont.Weight.DemiBold)


class SettingInterface(ScrollArea):
    """ Setting interface """

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.parent = parent
        self.scrollWidget = QWidget()
        self.expandLayout = ExpandLayout(self.scrollWidget)

        self.app_name = "SAA Daily"
        # 获取当前应用路径
        if getattr(sys, 'frozen', False):
            # 打包后的可执行文件
            self.app_path = sys.executable
        else:
            # 脚本运行模式
            self.app_path = sys.argv[0]

        # setting label
        self.settingLabel = QLabel('设置', self)

        # personalization
        self.personalGroup = SettingCardGroup(
            self.tr('Personalization'), self.scrollWidget)
        self.micaCard = SwitchSettingCard(
            FIF.TRANSPARENT,
            self.tr('Mica effect'),
            self.tr('Apply semi transparent to windows and surfaces'),
            config.micaEnabled,
            self.personalGroup
        )
        self.themeCard = ComboBoxSettingCard(
            config.themeMode,
            FIF.BRUSH,
            self.tr('Application theme'),
            self.tr("Change the appearance of your application"),
            texts=[
                self.tr('Light'), self.tr('Dark'),
                self.tr('Use system setting')
            ],
            parent=self.personalGroup
        )
        self.enterCard = ComboBoxSettingCard(
            config.enter_interface,
            FIF.HOME,
            '启动时进入',
            self.tr("选择启动软件时直接进入哪个页面"),
            texts=[
                self.tr('展示页'), self.tr('主页'),
                self.tr('小工具')
            ],
            parent=self.personalGroup
        )
        self.zoomCard = ComboBoxSettingCard(
            config.dpiScale,
            FIF.ZOOM,
            self.tr("Interface zoom"),
            self.tr("Change the size of widgets and fonts"),
            texts=[
                "100%", "125%", "150%", "175%", "200%",
                self.tr("Use system setting")
            ],
            parent=self.personalGroup
        )
        # self.languageCard = ComboBoxSettingCard(
        #     config.language,
        #     FIF.LANGUAGE,
        #     self.tr('Language'),
        #     self.tr('Set your preferred language for UI'),
        #     texts=['简体中文', '繁體中文', 'English', self.tr('Use system setting')],
        #     parent=self.personalGroup
        # )

        # update software
        self.aboutSoftwareGroup = SettingCardGroup(
            self.tr("软件相关"), self.scrollWidget)
        self.dailyCard = SettingCard(
            FIF.CALENDAR, "日常模式", "跳过限时活动和凭证，不再请求上游活动配置。", self.aboutSoftwareGroup,
        )
        self.serverCard = ComboBoxSettingCard(
            config.server_interface,
            FIF.GAME,
            '游戏渠道选择',
            self.tr("请选择你所在的区服"),
            texts=['请选择', '官服', 'B服', '国际服'],
            parent=self.aboutSoftwareGroup
        )
        self.isLogCard = SwitchSettingCard(
            FIF.DEVELOPER_TOOLS,
            self.tr('展示OCR识别结果'),
            '打开将在日志中显示ocr识别结果，获得更详细的日志信息',
            configItem=config.isLog,
            parent=self.aboutSoftwareGroup
        )
        self.showScreenshotCard = SwitchSettingCard(
            FIF.PHOTO,
            self.tr('展示运行时的窗口截图'),
            '用于在查错时查看是否正确截取了游戏对应位置的画面，截取的所有画面会保存在SAA/temp下，需要手动删除',
            configItem=config.showScreenshot,
            parent=self.aboutSoftwareGroup
        )
        self.saveScaleCacheCard = SwitchSettingCard(
            FIF.SAVE,
            self.tr('保存缩放比例数据'),
            '如果你的游戏窗口固定使用，可以选择保存，这样运行会匹配得更快，如果窗口大小经常变化则取消勾选',
            configItem=config.saveScaleCache,
            parent=self.aboutSoftwareGroup
        )
        self.autoScaling = SwitchSettingCard(
            FIF.BACK_TO_WINDOW,
            self.tr('自动缩放比例'),
            '启动任务时，游戏画面比例不符合 16:9 则尝试调整至 1920 × 1080。日常结束后还原。',
            configItem=config.autoScaling,
            parent=self.aboutSoftwareGroup
        )
        self.autoStartTask = SwitchSettingCard(
            FIF.PLAY,
            self.tr('自动开始任务'),
            '打开SAA自动开始运行日常，必须先勾选并配置好自动打开游戏',
            configItem=config.auto_start_task,
            parent=self.aboutSoftwareGroup
        )
        self.autoBootStartup = SwitchSettingCard(
            FIF.POWER_BUTTON,
            self.tr('开机自启'),
            '开机时自动打开SAA',
            configItem=config.auto_boot_startup,
            parent=self.aboutSoftwareGroup
        )
        self.informMessage = SwitchSettingCard(
            FIF.HISTORY,
            self.tr('消息通知'),
            '是否打开体力恢复通知',
            configItem=config.inform_message,
            parent=self.aboutSoftwareGroup
        )

        # application
        self.aboutGroup = SettingCardGroup(self.tr('About'), self.scrollWidget)
        self.agreementCard = PrimaryPushSettingCard(
            "查看协议", FIF.INFO, "西山居游戏使用协议",
            "未经许可使用自动化工具可能导致账号封停。", self.aboutGroup,
        )
        self.aboutCard = PrimaryPushSettingCard(
            "项目主页", "app/resource/images/logo.png", "SAA 日常维护版 " + get_local_version(),
            "Kaga33 独立维护 · GPLv3 · 不提供担保。", self.aboutGroup,
        )
        self.feedbackCard = PrimaryPushSettingCard(
            "问题反馈", FIF.CHAT, "反馈使用问题",
            "请提供版本、分辨率和脱敏摘要，勿上传账号信息、配置或完整日志。", self.aboutGroup,
        )
        self.upstreamCard = PrimaryPushSettingCard(
            "上游源码", FIF.HISTORY, "SnowbreakAutoAssistant",
            "感谢 LaoZhuJackson 与上游贡献者。原仓库已归档。", self.aboutGroup,
        )

        self.__initWidget()

    def __initWidget(self):
        self.resize(1000, 800)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setViewportMargins(0, 100, 0, 20)
        self.setWidget(self.scrollWidget)
        self.setWidgetResizable(True)
        self.setObjectName('settingInterface')

        # initialize style sheet
        setFont(self.settingLabel, 23, QFont.Weight.DemiBold)
        self.scrollWidget.setObjectName('scrollWidget')
        self.settingLabel.setObjectName('settingLabel')
        StyleSheet.SETTING_INTERFACE.apply(self)
        self.scrollWidget.setStyleSheet("QWidget{background:transparent}")

        self.micaCard.setEnabled(isWin11())

        # initialize layout
        self.__initLayout()
        self._connectSignalToSlot()

    def __initLayout(self):
        self.settingLabel.move(36, 50)

        self.personalGroup.addSettingCard(self.micaCard)
        self.personalGroup.addSettingCard(self.themeCard)
        self.personalGroup.addSettingCard(self.enterCard)
        self.personalGroup.addSettingCard(self.zoomCard)
        # self.personalGroup.addSettingCard(self.languageCard)

        self.aboutSoftwareGroup.addSettingCard(self.dailyCard)
        self.aboutSoftwareGroup.addSettingCard(self.serverCard)
        self.aboutSoftwareGroup.addSettingCard(self.isLogCard)
        self.aboutSoftwareGroup.addSettingCard(self.showScreenshotCard)
        self.aboutSoftwareGroup.addSettingCard(self.saveScaleCacheCard)
        self.aboutSoftwareGroup.addSettingCard(self.autoScaling)
        self.aboutSoftwareGroup.addSettingCard(self.autoStartTask)
        self.aboutSoftwareGroup.addSettingCard(self.autoBootStartup)
        self.aboutSoftwareGroup.addSettingCard(self.informMessage)

        self.aboutGroup.addSettingCard(self.agreementCard)
        self.aboutGroup.addSettingCard(self.aboutCard)
        self.aboutGroup.addSettingCard(self.feedbackCard)
        self.aboutGroup.addSettingCard(self.upstreamCard)

        # add setting card group to layout
        self.expandLayout.setSpacing(28)
        self.expandLayout.setContentsMargins(36, 10, 36, 0)
        self.expandLayout.addWidget(self.personalGroup)
        self.expandLayout.addWidget(self.aboutSoftwareGroup)
        self.expandLayout.addWidget(self.aboutGroup)

    def _showRestartTooltip(self):
        """ show restart tooltip """
        InfoBar.success(
            self.tr('Updated successfully'),
            self.tr('Configuration takes effect after restart'),
            duration=2000,
            parent=self
        )

    def _connectSignalToSlot(self):
        """ connect signal to slot """
        config.appRestartSig.connect(self._showRestartTooltip)

        # personalization
        config.themeChanged.connect(setTheme)
        self.micaCard.checkedChanged.connect(signalBus.micaEnableChanged)
        self.autoBootStartup.checkedChanged.connect(self.set_windows_start)

        self.aboutCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        self.feedbackCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(ISSUES_URL)))
        self.upstreamCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(UPSTREAM_URL)))
        self.agreementCard.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(AGREEMENT_URL)))

    def set_windows_start(self, is_checked):
        if is_checked:
            self._enable_windows()
        else:
            self._disable_windows()

    def _enable_windows(self):
        """Windows 启用自启"""
        try:
            # 获取应用程序所在目录
            app_dir = os.path.dirname(self.app_path)
            cmd_file_path = os.path.join(app_dir, "saa_startup.cmd")

            # 创建 cmd 文件内容
            cmd_content = f'@echo off\ncd "{app_dir}"\nstart "" "{self.app_path}"'

            # 写入 cmd 文件
            with open(cmd_file_path, 'w', encoding='utf-8') as f:
                f.write(cmd_content)

            # 创建计划任务
            task_command = [
                'schtasks', '/create',
                '/tn', f"{self.app_name} 开机自启",  # 任务名称
                '/tr', f'cmd.exe /c "{cmd_file_path}"',  # 要执行的命令
                '/sc', 'onlogon',  # 触发条件：用户登录时
                '/rl', 'highest',  # 使用最高权限
                '/f'  # 强制创建（如果已存在则覆盖）
            ]

            subprocess.run(task_command, check=True, capture_output=True, text=True)

            InfoBar.success(
                '添加自启成功',
                f'已通过计划任务创建开机自启',
                isClosable=True,
                duration=2000,
                parent=self
            )
        except subprocess.CalledProcessError as e:
            InfoBar.error(
                '添加自启失败',
                f"创建计划任务失败：{e.stderr}",
                isClosable=True,
                duration=2000,
                parent=self
            )
        except Exception as e:
            InfoBar.error(
                '添加自启失败',
                f"创建启动文件失败：{e}",
                isClosable=True,
                duration=2000,
                parent=self
            )

    def _disable_windows(self):
        """Windows 禁用自启"""
        try:
            # 删除计划任务
            subprocess.run(['schtasks', '/delete', '/tn', f"{self.app_name} 开机自启", '/f'],
                           check=True, capture_output=True, text=True)

            # 删除 cmd 文件
            app_dir = os.path.dirname(self.app_path)
            cmd_file_path = os.path.join(app_dir, "saa_startup.cmd")
            if os.path.exists(cmd_file_path):
                os.remove(cmd_file_path)

            InfoBar.success(
                '删除自启成功',
                f'已关闭开机自启',
                isClosable=True,
                duration=2000,
                parent=self
            )
        except subprocess.CalledProcessError as e:
            if "找不到系统指定的" in e.stderr or "cannot find" in e.stderr.lower():
                InfoBar.warning(
                    '任务不存在',
                    f'计划任务可能已被删除',
                    isClosable=True,
                    duration=2000,
                    parent=self
                )
            else:
                InfoBar.error(
                    '删除自启失败',
                    f"删除计划任务失败：{e.stderr}",
                    isClosable=True,
                    duration=2000,
                    parent=self
                )
        except Exception as e:
            InfoBar.error(
                '删除自启失败',
                f"{e}",
                isClosable=True,
                duration=2000,
                parent=self
            )

    def scrollToAboutCard(self):
        """ scroll to example card """
        try:
            w = self.aboutCard
            self.verticalScrollBar().setValue(w.y())
        except Exception as e:
            print(e)
