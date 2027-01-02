"""手写日常页布局。交互和任务线程见 app/view/home.py。"""

from functools import partial

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CheckBox,
    ComboBox,
    HyperlinkButton,
    LineEdit,
    qconfig,
)
from qfluentwidgets import FluentIcon as FIF

from app.common.config import config
from app.common.operatives import ordered_codes
from app.common.setting import AGREEMENT_URL
from app.modules.shopping.shopping import GOODS
from app.ui.character_picker import CharacterPicker
from app.ui.daily_widgets import (
    LogToggle,
    LogView,
    Panorama,
    ShopChoice,
    ShopNumber,
    TaskRow,
    action,
    apply_style,
    label,
    make_scroll,
    rule,
    segmented,
)
from app.ui.run_report import ReportView


def panel(name="dailyPanel"):
    widget = QFrame()
    widget.setObjectName(name)
    return widget


def row(*widgets, spacing=10):
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        if widget is None:
            layout.addStretch(1)
        else:
            layout.addWidget(widget)
    return layout


def form_page():
    area = make_scroll()
    layout = QVBoxLayout(area.widget())
    layout.setSpacing(14)
    layout.setContentsMargins(1, 2, 7, 5)
    return area, layout


def info_group(title, description):
    group = panel("subPanel")
    layout = QVBoxLayout(group)
    layout.setContentsMargins(16, 13, 16, 14)
    layout.setSpacing(7)
    layout.addWidget(label(title, "strong"))
    layout.addWidget(label(description, "note", wrap=True))
    return group


class Ui_home:
    def setupUi(self, tasks):
        self.controls = {}
        self.rows = []
        self.setMinimumWidth(0)
        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(14, 8, 20, 8)
        self.root_layout.setSpacing(12)

        self.banner = Panorama()
        self.PushButton_start = self.banner.trigger
        self.root_layout.addWidget(self.banner)
        # 部分高缩放或远程桌面的可用高度低于常规最小窗口，避免工作区互相覆盖。
        self.workspace_scroll = make_scroll()
        self.workspace_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.workspace_scroll.widget().setMinimumSize(728, 386)
        workspace = QHBoxLayout(self.workspace_scroll.widget())
        workspace.setContentsMargins(0, 0, 0, 0)
        workspace.setSpacing(14)
        self.root_layout.addWidget(self.workspace_scroll, 1)
        workspace.addWidget(self._task_list(tasks))

        self.right = QStackedWidget()
        self.right.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.right.addWidget(self._details())
        self.log_view = self._logs()
        self.right.addWidget(self.log_view)
        self.pure_view = self._pure_plan()
        self.right.addWidget(self.pure_view)
        self.report_view = ReportView()
        self.right.addWidget(self.report_view)
        workspace.addWidget(self.right, 1)
        self._footer()
        self._apply_theme()
        qconfig.themeChangedFinished.connect(self._apply_theme)

    def _apply_theme(self):
        apply_style(self)
        self.risk.setTextColor("#506376", "#a7bacc")
        self.update()

    def _check(self, key, text):
        check = CheckBox(text)
        check.setCursor(Qt.PointingHandCursor)
        return self._bind(key, check)

    def _combo(self, key, items, placeholder=""):
        combo = ComboBox()
        combo.addItems(items)
        if placeholder:
            combo.setPlaceholderText(placeholder)
        return self._bind(key, combo)

    def _bind(self, key, widget):
        setattr(self, key, widget)
        self.controls[key] = widget
        widget.setObjectName(key)
        return widget

    def _task_list(self, tasks):
        self.SimpleCardWidget_option = panel()
        frame = self.SimpleCardWidget_option
        frame.setFixedWidth(296)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(9, 11, 9, 12)
        layout.setSpacing(7)
        self.task_count = label("", "accent")
        self.PushButton_select_all = action("全选", compact=True)
        self.PushButton_no_select = action("清空", compact=True)
        self.fixed_plan = label("固定清单", "note")
        header = row(label("执行清单", "section"), self.task_count, None, self.fixed_plan,
                     self.PushButton_select_all, self.PushButton_no_select, spacing=5)
        header.setContentsMargins(10, 2, 3, 6)
        layout.addLayout(header)
        layout.addWidget(rule())

        self.task_scroll = make_scroll()
        task_list = QVBoxLayout(self.task_scroll.widget())
        task_list.setContentsMargins(0, 0, 1, 0)
        task_list.setSpacing(2)
        icons = (FIF.GAME, FIF.MAIL, FIF.SHOPPING_CART, FIF.CALORIES, FIF.PEOPLE, FIF.FLAG, FIF.COMPLETED)
        for i, ((key, name, _module), icon) in enumerate(zip(tasks, icons, strict=True)):
            task = TaskRow(name, icon, key)
            task.clicked.connect(partial(self.set_current_index, i))
            self._bind(key, task.check)
            self.rows.append(task)
            task_list.addWidget(task, 1)
        task_list.addStretch(0)
        layout.addWidget(self.task_scroll, 1)

        layout.addWidget(rule())
        after = self._combo("ComboBox_after_use", ["无动作", "退出游戏和助手", "退出助手", "退出游戏"])
        after.setAccessibleName("完成后")
        after.setMinimumWidth(146)
        options = row(label("完成后", "note"), None, after)
        options.setContentsMargins(12, 4, 7, 0)
        layout.addLayout(options)
        return frame

    def _details(self):
        self.SimpleCardWidget_2 = panel()
        layout = QVBoxLayout(self.SimpleCardWidget_2)
        layout.setContentsMargins(20, 11, 20, 13)
        layout.setSpacing(11)
        self.TitleLabel_setting = label("", "section")
        self.include = action("加入清单")
        self.include.setCheckable(True)
        self.include.setMinimumWidth(108)
        self.include.clicked.connect(self.toggle_current_task)
        layout.addLayout(row(self.TitleLabel_setting, None, self.include))
        layout.addWidget(rule())
        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        for factory in (self._login, self._supplies, self._shop, self._power, self._characters,
                        self._chasm, self._rewards):
            self.pages.addWidget(factory())
        layout.addWidget(self.pages, 1)
        return self.SimpleCardWidget_2

    def _login(self):
        page, layout = form_page()
        self.server = ComboBox()
        self.server.setAccessibleName("游戏渠道")
        self.server.addItems(["请选择", "官服", "B服", "国际服"])
        self.server.setMinimumWidth(155)
        layout.addLayout(row(label("游戏渠道", "strong"), None, self.server))
        layout.addWidget(rule())
        layout.addWidget(self._check("CheckBox_open_game_directly", "未运行时自动打开游戏"))
        self.PrimaryPushButton_path_tutorial = action("如何查找目录", compact=True)
        layout.addLayout(row(label("游戏安装目录", "strong"), None, self.PrimaryPushButton_path_tutorial))
        path = self._bind("LineEdit_game_directory", LineEdit())
        path.setReadOnly(True)
        path.setClearButtonEnabled(False)
        path.setPlaceholderText("选择游戏所在文件夹")
        path.setAccessibleName("游戏安装目录")
        path.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.PushButton_select_directory = action("浏览…")
        layout.addLayout(row(path, self.PushButton_select_directory))
        layout.addSpacing(4)
        layout.addWidget(info_group("游戏已在主页", "直接勾选需要的日常任务即可，可以不选自动登录。"))
        layout.addWidget(info_group("需要自动启动", "请将自动登录加入清单，开启自动打开游戏，并选好渠道和目录。"
                                    "请保持游戏窗口可见，使用 16∶9 的画面比例。"))
        layout.addStretch(1)
        return page

    def _supplies(self):
        page, layout = form_page()
        layout.addWidget(info_group("默认领取", "好友体力和供应站明确标为“免费领取”的每日物资配给箱。"))
        self.supplies_hint = label("请点击右上角“加入清单”，再执行下方勾选的项目。", "note", wrap=True)
        layout.addWidget(self.supplies_hint)
        layout.addWidget(self._check("CheckBox_station_zero", "0 元体力药（购买每日物资配给箱）"))
        layout.addWidget(label("卡片和详情均确认零价后才购买一次。无需勾选“商店购买”，不会用药。", "note", wrap=True))
        layout.addWidget(label("同时领取", "strong"))
        layout.addLayout(row(self._check("CheckBox_mail", "邮件"), self._check("CheckBox_fish_bait", "鱼饵"),
                             self._check("CheckBox_dormitory", "宿舍拼图碎片"), None, spacing=22))
        layout.addWidget(rule())
        self.PrimaryPushButton_import_codes = action("导入")
        self.PushButton_reset_codes = action("重置")
        layout.addLayout(row(self._check("CheckBox_redeem_code", "兑换已导入的码"), None,
                             self.PrimaryPushButton_import_codes, self.PushButton_reset_codes))
        layout.addWidget(label("仅使用本地导入的兑换码，每行一个。已兑换的码会自动跳过。", "note", wrap=True))
        self.textBrowser_import_codes = QTextBrowser()
        self.textBrowser_import_codes.setObjectName("redeemCodes")
        self.textBrowser_import_codes.setAccessibleName("已导入的兑换码")
        self.textBrowser_import_codes.setMinimumHeight(92)
        self.textBrowser_import_codes.setMaximumHeight(202)
        self.textBrowser_import_codes.setPlaceholderText("暂无兑换码")
        layout.addWidget(self.textBrowser_import_codes)
        layout.addStretch(1)
        return page

    def _shop(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 1, 0, 0)
        layout.setSpacing(12)
        self.shop_keys = ("home_interface_shopping", "home_interface_shopping_weapon",
                          "home_interface_shopping_person")
        self.shop_groups = {}
        self.shop_tabs, tabs = segmented(("养成材料", "武器", "角色碎片"))
        self.shop_tabs.idClicked.connect(self.show_shop_group)
        self.shop_all = action("全选本组", compact=True)
        self.shop_none = action("清空本组", compact=True)
        self.shop_all.clicked.connect(lambda: self.set_shop_group(True))
        self.shop_none.clicked.connect(lambda: self.set_shop_group(False))
        self.shop_total = label("", "strong")
        budget = self._bind("shop_budget", ShopNumber("本轮预算（通用银）", 0, 99_999_999, 102))
        quantity = self._bind("shop_quantity", ShopNumber("每种商品最多购买件数", 1, 99, 48))
        self.quantity_label = label("每种最多", "strong")
        unlimited = self._check("shop_unlimited", "不设预算")
        unlimited.setToolTip("取消本轮通用银总额上限，仍按每种数量购买。取消勾选可恢复原预算。")
        maximum = self._check("shop_maximum", "最大")
        maximum.setAccessibleName("按游戏允许的最大数量购买")
        maximum.setToolTip("每种商品选择游戏内最大数量。设置预算时，超过剩余额度的整单跳过。")
        layout.addLayout(row(label("预算", "strong"), budget, label("通用银", "note"), unlimited, None,
                             self.quantity_label, quantity, maximum, spacing=5))
        self.shop_notice = label("", "warning", wrap=True)
        layout.addWidget(self.shop_notice)
        tabs.addStretch(1)
        layout.addLayout(tabs)
        tabs.addWidget(self.shop_all)
        tabs.addWidget(self.shop_none)
        self.shop_scroll = make_scroll()
        self.shop_grid = QGridLayout(self.shop_scroll.widget())
        self.shop_grid.setAlignment(Qt.AlignTop)
        self.shop_grid.setContentsMargins(0, 2, 6, 2)
        self.shop_grid.setHorizontalSpacing(8)
        self.shop_grid.setVerticalSpacing(9)
        for group, goods in GOODS.items():
            self.shop_groups[group] = []
            for key, name in goods.items():
                check = self._bind(key, ShopChoice(name))
                check.setParent(self.shop_scroll.widget())
                check.hide()
                self.shop_groups[group].append(check)
        layout.addWidget(self.shop_scroll, 1)
        self.shop_summary = label("", "note")
        layout.addWidget(rule())
        layout.addLayout(row(self.shop_total, None, self.shop_summary))
        return page

    def _power(self):
        page, layout = form_page()
        mode = self._combo("ComboBox_power_usage", ["不消耗体力", "常规后勤刷取", "活动后勤刷取"], "不消耗体力")
        mode.setAccessibleName("刷取方式")
        mode.setMinimumWidth(160)
        layout.addLayout(row(label("刷取方式", "strong"), None, mode))
        layout.addWidget(label("常规后勤刷取「浴火之战 · 深渊」，活动后勤刷取「炼心之战」。", "note", wrap=True))
        layout.addWidget(label("选择后勤并加入清单后，按最大次数速战，可能用完感知。", "warning", wrap=True))
        layout.addWidget(label("请先在游戏中选好小队。两种后勤都会核对申请进度和领取按钮，确认可领取时自动点击，不会更换小队。",
                               "note", wrap=True))
        layout.addWidget(rule())
        layout.addWidget(self._check("CheckBox_is_use_power", "使用即将到期的体力药"))
        day = self._combo("ComboBox_power_day", [f"{i} 天内" for i in range(1, 7)], "选择天数")
        day.setMinimumWidth(160)
        day.setAccessibleName("体力药到期时间")
        layout.addLayout(row(label("体力药到期时间", "note"), None, day))
        self.power_status = label("", "warning", wrap=True)
        layout.addWidget(self.power_status)
        layout.addStretch(1)
        return page

    def _characters(self):
        chip = self._check("CheckBox_is_use_chip", "次数用完时使用记忆嵌片")
        chip.setToolTip("仅在识别到剩余次数为 0 时使用。不勾选时，次数用完即停止刷取。")
        codes = ordered_codes(config.toDict().get("home_interface_person"))
        self.picker = CharacterPicker(codes, chip)
        self._bind("character_order", self.picker.order)
        return self.picker

    def _chasm(self):
        page, layout = form_page()
        self.chasm_status = label("", "accent")
        layout.addLayout(row(label("精神拟境开放时间", "strong"), None, self.chasm_status))
        layout.addWidget(label("周二 10:00 至下周一 04:00，按本机时间判断。", "note", wrap=True))
        layout.addWidget(rule())
        layout.addWidget(info_group("快速测评", "周三 04:00 起会检查第二名对手。测评次数不足时会跳过。"))
        layout.addWidget(info_group("排行奖励", "本次测评完成后，检查并领取可用的排行奖励。"))
        layout.addStretch(1)
        return page

    def _rewards(self):
        page, layout = form_page()
        self.check_tabs = action("检查任务标签")
        layout.addLayout(row(label("领取范围", "strong"), None, self.check_tabs))
        for name, state in (("日常任务", "领取"), ("定期任务", "领取"),
                            ("限时活动", "跳过"), ("凭证奖励", "跳过")):
            layout.addLayout(row(label(name), None, label(state, "accent" if state == "领取" else "note")))
            layout.addWidget(rule())
        layout.addWidget(label("先在游戏中打开「任务」，再点这里的「检查任务标签」。检查只切换标签，不领取奖励。",
                               "note", wrap=True))
        layout.addStretch(1)
        return page

    def _pure_plan(self):
        frame = panel()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 12, 20, 14)
        layout.setSpacing(10)
        self.pure_server = ComboBox()
        self.pure_server.setAccessibleName("纯领取游戏渠道")
        self.pure_server.addItems(["请选择", "官服", "B服", "国际服"])
        self.pure_server.setMinimumWidth(112)
        layout.addLayout(row(label("纯领取", "section"), None, label("游戏渠道", "note"), self.pure_server))
        layout.addWidget(rule())
        area, body = form_page()
        body.addWidget(label("请先进入游戏主页，再点「开始执行」。", "strong", wrap=True))
        for index, title, description in (
                ("01", "领取物资", "好友体力一键收赠。供应站只点明确标为“免费领取”的每日配给箱。"),
                ("02", "任务奖励", "检查日常和定期任务。跳过活动和凭证。")):
            group = panel("subPanel")
            block = QVBoxLayout(group)
            block.setContentsMargins(16, 13, 16, 14)
            block.setSpacing(7)
            heading = row(label(index, "accent"), label(title, "strong"), None)
            if index == "02":
                self.pure_check_tabs = action("检查任务标签", compact=True)
                heading.addWidget(self.pure_check_tabs)
            block.addLayout(heading)
            block.addWidget(label(description, "note", wrap=True))
            body.addWidget(group)
        body.addWidget(label("本轮不买商品，不刷后勤、角色碎片或拟境，也不使用兑换码。", "note", wrap=True))
        body.addWidget(label("不自动登录或退出游戏。切回自定义可恢复原清单和完成后的操作。", "note", wrap=True))
        body.addStretch(1)
        layout.addWidget(area, 1)
        return frame

    def _logs(self):
        page = panel()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 12, 18, 16)
        self.close_log = action("返回清单")
        self.close_log.clicked.connect(lambda: self.log_toggle.setChecked(False))
        layout.addLayout(row(label("运行日志", "section"), None, self.close_log))
        self.textBrowser_log = LogView()
        layout.addWidget(self.textBrowser_log, 1)
        return page

    def _footer(self):
        log = panel()
        strip = QHBoxLayout(log)
        strip.setContentsMargins(4, 2, 4, 2)
        self.log_toggle = LogToggle()
        strip.addWidget(self.log_toggle)
        self.check_window = action("检查窗口")
        self.check_window.setToolTip("只读取一帧游戏画面，不保存截图、不发送输入、不执行任务")
        strip.addWidget(self.check_window)
        self.report_toggle = action("执行报告")
        self.report_toggle.setCheckable(True)
        self.report_toggle.setToolTip("查看最近一轮的结果、耗时和跳过原因")
        strip.addWidget(self.report_toggle)
        self.log_toggle.toggled.connect(self._toggle_log)
        self.report_toggle.toggled.connect(self._toggle_report)
        self.report_view.close_button.clicked.connect(lambda: self.report_toggle.setChecked(False))
        self.textBrowser_log.latest.connect(self.show_log_message)
        self.root_layout.addWidget(log)
        self.risk = BodyLabel("未经许可使用自动化工具可能导致账号封停。")
        self.risk.setStyleSheet('font: 12px "Microsoft YaHei UI"; background: transparent;')
        self.agreement = HyperlinkButton(AGREEMENT_URL, "查看游戏使用协议", self)
        self.agreement.setFixedHeight(26)
        self.root_layout.addLayout(row(self.risk, self.agreement, None, spacing=4))
