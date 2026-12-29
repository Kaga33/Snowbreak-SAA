import os

from PyQt5.QtCore import QRectF, Qt
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPainterPath
from PyQt5.QtWidgets import (
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import FluentIcon, ScrollArea

from app.common.setting import AGREEMENT_URL, ISSUES_URL, RELEASES_URL, REPO_URL
from app.common.style_sheet import StyleSheet
from app.common.utils import get_local_version
from app.repackage.link_card import LinkCardView
from app.repackage.samplecardview import SampleCardView


class BannerWidget(QWidget):
    """Banner widget"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setFixedHeight(350)

        self.vBoxLayout = QVBoxLayout(self)
        # 大标题
        self.galleryLabel = QLabel(
            f'SAA 日常维护版 {get_local_version()}\nSnowbreak Auto Assistant', self
        )
        self.galleryLabel.setStyleSheet(
            "color: #ECF9F8;font-size: 30px; font-weight: 600;"
        )

        # 创建阴影效果
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(20)  # 阴影模糊半径
        shadow.setColor(Qt.black)  # 阴影颜色
        shadow.setOffset(1.2, 1.2)  # 阴影偏移量

        # 将阴影效果应用于小部件
        self.galleryLabel.setGraphicsEffect(shadow)

        # 超链接卡片
        self.linkCardView = LinkCardView(self)
        # 设置边界
        self.linkCardView.setContentsMargins(0, 0, 0, 36)
        self.galleryLabel.setObjectName("galleryLabel")
        # 纵向布局
        linkCardLayout = QHBoxLayout()
        linkCardLayout.addWidget(self.linkCardView)
        linkCardLayout.setAlignment(Qt.AlignBottom)
        # 设置横向布局使靠左上显示
        self.vBoxLayout.setSpacing(0)
        self.vBoxLayout.setContentsMargins(0, 20, 0, 0)
        self.vBoxLayout.addWidget(self.galleryLabel)
        self.vBoxLayout.addLayout(linkCardLayout)
        self.vBoxLayout.setAlignment(Qt.AlignLeft | Qt.AlignTop)

        self.linkCardView.addCard(
            FluentIcon.GITHUB,
            self.tr("项目主页"),
            self.tr("Kaga33 维护的\n代码和使用说明"),
            REPO_URL,
        )
        self.linkCardView.addCard(
            FluentIcon.FEEDBACK,
            self.tr("问题反馈"),
            self.tr("提交脱敏摘要\n请勿公开账号信息"),
            ISSUES_URL,
        )
        self.linkCardView.addCard(
            FluentIcon.INFO,
            self.tr("游戏使用协议"),
            self.tr("自动化操作有\n账号封停风险"),
            AGREEMENT_URL,
        )

    def paintEvent(self, event):
        # 原仓库的横幅和背景插画不随维护版分发。直接绘制，不依赖外部图片。
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        width, height = self.width(), self.height()
        bounds = QPainterPath()
        bounds.addRoundedRect(QRectF(0, 0, width, height), 10, 10)
        painter.setClipPath(bounds)
        gradient = QLinearGradient(0, 0, width, height)
        gradient.setColorAt(0, QColor("#102844"))
        gradient.setColorAt(.58, QColor("#145368"))
        gradient.setColorAt(1, QColor("#18877e"))
        painter.fillRect(self.rect(), gradient)
        for offset, alpha in ((90, 17), (0, 30)):
            ridge = QPainterPath()
            ridge.moveTo(0, height - 24 + offset)
            for x, y in ((.32, .57), (.44, .69), (.71, .21), (.81, .39), (1, .1)):
                ridge.lineTo(width * x, height * y + offset)
            ridge.lineTo(width, height)
            ridge.lineTo(0, height)
            painter.fillPath(ridge, QColor(188, 250, 249, alpha))


class DisplayInterface(ScrollArea):
    """Home interface"""

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.banner = BannerWidget(self)
        self.view = QWidget(self)
        self.vBoxLayout = QVBoxLayout(self.view)
        self.basedir = "app/resource/images/display"

        self.__initWidget()
        self.loadSamples()

    def __initWidget(self):
        self.view.setObjectName("view")
        self.setObjectName("displayInterface")
        StyleSheet.DISPLAY_INTERFACE.apply(self)

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(self.view)
        self.setWidgetResizable(True)

        self.vBoxLayout.setContentsMargins(0, 0, 0, 36)
        self.vBoxLayout.setSpacing(40)
        self.vBoxLayout.addWidget(self.banner)
        self.vBoxLayout.setAlignment(Qt.AlignTop)

    def loadSamples(self):
        """load samples"""

        quick_jump = SampleCardView(self.tr("快捷跳转"), self.view)
        # 跳转设置
        quick_jump.addSampleCard(
            icon=os.path.join(self.basedir, "setting.svg"),
            title="设置",
            content=self.tr("软件相关设置"),
            routeKey="settingInterface",
            index=0,
        )
        quick_jump.addSampleCard(
            icon=os.path.join(self.basedir, "play.svg"),
            title="功能界面",
            content=self.tr("配置并执行日常任务"),
            routeKey="Home-Interface",
            index=0,
        )
        # 使用教程跳转
        quick_jump.addSampleCard(
            icon=os.path.join(self.basedir, "explain.svg"),
            title="使用教程",
            content=self.tr("查看教程快速使用"),
            routeKey="Help-Interface",
            index=0,
        )
        quick_jump.addSampleCard_URL(
            icon=os.path.join(self.basedir, "electronics.svg"),
            title="下载新版",
            content=self.tr("打开维护版发布页"),
            url=RELEASES_URL,
        )

        self.vBoxLayout.addWidget(quick_jump)
