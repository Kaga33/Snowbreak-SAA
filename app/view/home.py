import os
import subprocess
import sys
import time
from functools import partial
from threading import Event

import win32con
import win32gui
from PyQt5.QtCore import QSignalBlocker, Qt, QThread, QTimer, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QFileDialog, QFrame
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    Flyout,
    FlyoutView,
    HyperlinkButton,
    InfoBar,
    InfoBarPosition,
    LineEdit,
    MessageBox,
)

from app.common.config import config
from app.common.confirmation import (
    ConfirmationInterrupted,
    DeliveryUncertain,
    HomeTimeout,
    InputBusy,
    InputChanged,
    WindowNotMovable,
)
from app.common.daily_report import REPORT_PATH, RunReport
from app.common.logger import logger, original_stderr, original_stdout
from app.common.operatives import BY_CODE, SLOT_KEYS, ordered_codes, playable_codes
from app.common.utils import get_start_arguments, is_exist_snowbreak, resolve_game_exe
from app.common.window_status import CaptureError, WindowStatus, keep_cursor_enabled
from app.modules.base_task.base_task import BaseTask
from app.modules.chasm.chasm import ChasmModule
from app.modules.collect_supplies.collect_supplies import (
    CollectSuppliesModule,
    FreeSuppliesModule,
    normalize_codes,
)
from app.modules.enter_game.enter_game import EnterGameModule
from app.modules.get_reward.get_reward import GetRewardModule
from app.modules.person.person import PersonModule
from app.modules.shopping.shopping import (
    ShoppingModule,
    has_selected_goods,
    shop_skip_reason,
)
from app.modules.use_power.use_power import UsePowerModule, power_skip_reason
from app.repackage.custom_message_box import CustomMessageBox
from app.ui.daily_widgets import ShopNumber
from app.ui.home_interface import Ui_home
from app.ui.window_probe import WindowProbe
from app.view.base_interface import BaseInterface
from app.view.task_tab_check import TaskTabDialog

# 任务顺序明确，不依赖 Qt 控件的创建顺序或控件名中的数字。
DAILY_TASKS = (
    ("CheckBox_entry_1", "自动登录", EnterGameModule),
    ("CheckBox_stamina_2", "领取物资", CollectSuppliesModule),
    ("CheckBox_shop_3", "商店购买", ShoppingModule),
    ("CheckBox_use_power_4", "体力消耗", UsePowerModule),
    ("CheckBox_person_5", "角色碎片", PersonModule),
    ("CheckBox_chasm_6", "精神拟境", ChasmModule),
    ("CheckBox_reward_7", "任务奖励", GetRewardModule),
)
GAME_START_TIMEOUT = 120
FREE_TASKS = (
    ("CheckBox_stamina_2", "领取物资", FreeSuppliesModule),
    ("CheckBox_reward_7", "任务奖励", GetRewardModule),
)
FREE_KEYS = frozenset(key for key, _, _ in FREE_TASKS)


def daily_queue(selected, log, *, collect_only=False, report=None):
    """纯领取只从独立清单构建，任何旧设置和勾选都不能加入其他操作。"""
    tasks = []
    for key, name, module in (FREE_TASKS if collect_only else DAILY_TASKS):
        if not collect_only and key not in selected:
            continue
        reason = ""
        if module is UsePowerModule:
            reason = power_skip_reason()
        elif module is ShoppingModule:
            reason = shop_skip_reason() if has_selected_goods() else "未勾选具体商品，已跳过商店"
        elif module is PersonModule:
            section = config.toDict().get("home_interface_person")
            if not playable_codes(section):
                reason = "未选择有效角色，已跳过角色碎片"
            elif len(playable_codes(section)) != len(ordered_codes(section)):
                log.warning("未收录的旧角色代号将跳过，请在角色碎片中重新选择")
        elif module is ChasmModule and not ChasmModule.is_in_time_range():
            reason = "按本机时间拟境未开放，已跳过"
        if reason:
            (log.warning if module is UsePowerModule else log.info)(reason)
            if report is not None:
                report.record(name, "已跳过", reason)
        else:
            tasks.append((name, module))
    return tasks


class StartThread(QThread, BaseTask):
    progress = pyqtSignal(str, str)
    login_progress = pyqtSignal(str)

    def __init__(self, tasks, report=None):
        super().__init__()
        self.tasks = tasks
        self.report = report or RunReport(
            (name for name, _ in tasks), any(module is FreeSuppliesModule for _, module in tasks)
        )
        self.cancelled = Event()
        self.outcome = "failed"

    def init_auto(self, name):
        """只为日常队列配置输入。检查窗口、小工具及离线画面都不连接窗口输入。"""
        if not super().init_auto(name):
            return False
        if keep_cursor_enabled(sys.argv):
            self.auto.keep_cursor()
        return True

    def stop(self):
        self.cancelled.set()
        if self.auto is not None:
            self.auto.stop()

    def run(self):
        reason = ""
        current = None
        try:
            if not self.tasks or self.cancelled.is_set():
                return
            if not self.init_auto("game"):
                self.outcome = "no_auto"
                if self.connection_failure:
                    reason = str(CaptureError(self.connection_failure))
                    for row in self.report.rows:
                        if row.state == "等待执行":
                            self.report.record(row.name, "未执行", self.connection_failure.title)
                return
            failed = []
            completed = 0
            for name, module in self.tasks:
                if self.cancelled.is_set():
                    return
                self.report.begin(name)
                self.progress.emit(name, "执行中")
                self.logger.info("当前任务：%s", name)
                current = module(self.auto, self.logger)
                if isinstance(current, EnterGameModule):
                    current.on_login_progress = self.login_progress.emit
                result = current.run()
                if self.cancelled.is_set():
                    return
                state = "已完成" if result is True else "未完成" if result is False else "已跳过"
                self.report.record(name, state, getattr(current, "report_detail", ""))
                halt = (isinstance(current, (CollectSuppliesModule, ChasmModule, ShoppingModule, UsePowerModule))
                        and current.halt_queue)
                if (result is False and isinstance(current, (CollectSuppliesModule, ChasmModule, UsePowerModule))
                        and current.report_detail):
                    self.logger.warning("%s：%s", name, current.report_detail)
                current = None
                self.progress.emit(name, state)
                if result is False:
                    failed.append(name)
                    if halt:
                        reason = f"{name}中断，已停止后续操作，请核对当前页面"
                        break
                    if module is GetRewardModule:
                        # 领奖是最后一项。保留失败现场，避免对未确认的画面继续发送返回键。
                        reason = "任务奖励未完成，已停止操作，请核对当前页面"
                        break
                    if module is EnterGameModule or self.report.collect_only:
                        reason = f"{name}未完成，已停止后续任务"
                        break
                    # 只有再次确认主页，才允许继续其他任务。恢复失败会抛出异常并停止。
                    reason = "无法确认已返回主页，停止后续任务"
                    if not self.auto.back_to_home():
                        self.logger.error(reason)
                        break
                    reason = ""
                elif result is True:
                    completed += 1
            if failed:
                reason = reason or f"{'、'.join(failed)}未完成，已取消结束后的自动操作"
                self.logger.warning("未完成：%s。已取消结束后的自动操作。", "、".join(failed))
                return
            if not completed:
                self.logger.info("所选任务均已跳过")
                self.outcome = "skipped"
                return
            self.outcome = "end"
            self.logger.info("日常流程结束，已执行 %d 项", completed)
            if not self.report.collect_only and (config.inform_message.value or '--toast-only' in sys.argv):
                self.notify_power()
        except CaptureError as exc:
            if not self.cancelled.is_set():
                self.outcome = "failed"
                self.connection_failure = exc.status
                reason = str(exc)
                if current is not None:
                    # 已提交的购买、用药和速战进度要留给玩家核对。取帧错误同时显示在报告顶部。
                    detail = getattr(current, "report_detail", "")
                    if not isinstance(current, ShoppingModule):
                        detail = f"{exc.status.title} · {detail}" if detail else exc.status.title
                    self.report.record(name, "未完成", detail)
                for row in self.report.rows:
                    if row.state == "等待执行":
                        self.report.record(row.name, "未执行", "前序任务无法读取画面，已停止")
                self.logger.error("无法继续日常，已停止输入并取消结束动作")
        except HomeTimeout:
            if not self.cancelled.is_set():
                self.outcome = "failed"
                reason = f"{name}返回主页超时，已停止后续任务"
                if current is not None:
                    self.report.record(name, "未完成", getattr(current, "report_detail", "") or reason)
                self.logger.error("%s，已取消结束后的自动操作", reason)
        except ConfirmationInterrupted as exc:
            if not self.cancelled.is_set():
                self.outcome = "failed"
                if isinstance(exc, DeliveryUncertain):
                    reason = "操作后未能确认窗口或鼠标状态，请核对游戏，勿重复提交"
                elif isinstance(exc, InputBusy):
                    reason = "等待键鼠空闲超时，已停止。请在画面稳定后松开键鼠再试"
                elif isinstance(exc, WindowNotMovable):
                    reason = "保持光标需要可移动的游戏窗口或无边框窗口，请先取消最大化"
                elif isinstance(exc, InputChanged):
                    reason = "核对期间键鼠状态发生变化，已停止输入。请核对当前游戏画面"
                else:
                    reason = "无法确认画面或键鼠状态，已停止输入。请核对当前游戏画面"
                if current is not None:
                    detail = getattr(current, "report_detail", "")
                    self.report.record(name, "未完成", detail or reason)
                    if isinstance(current, (CollectSuppliesModule, EnterGameModule, UsePowerModule, ChasmModule)) and detail:
                        self.logger.warning("%s：%s", name, detail)
                self.logger.warning(reason)
        except Exception:
            if not self.cancelled.is_set():
                self.outcome = "failed"
                if current is not None:
                    self.report.record(name, "未完成", getattr(current, "report_detail", ""))
                reason = reason or "操作中断，请查看运行日志"
                self.logger.exception("日常任务中断，已取消结束后的自动操作")
        finally:
            if self.cancelled.is_set():
                self.outcome = "stopped"
                if isinstance(current, EnterGameModule):
                    # 登录循环在取帧前会暂设失败原因。用户停止时只记录已观察到的阶段。
                    stage = getattr(current, "login_progress", "")
                    if isinstance(stage, str) and stage.strip():
                        self.report.record(name, "已停止", stage)
                elif (isinstance(current, (CollectSuppliesModule, ShoppingModule, UsePowerModule, PersonModule, ChasmModule))
                      and current.report_detail):
                    # 可能已经消耗资源，停止时仍保留已知的进度，避免盲目重试。
                    self.report.record(name, "已停止", current.report_detail)
                reason = ""
                self.logger.info("日常任务已停止")
            self.report.finish(self.outcome, reason)

    def notify_power(self):
        try:
            full_time = self.auto.calculate_power_time()
            if full_time and not self.cancelled.is_set():
                # 通知不应阻塞任务线程，尤其不能让用户等待通知消失才能停止。
                from win11toast import notify
                notify("日常流程结束", f"体力将在 {full_time} 完全恢复",
                       icon=os.path.abspath("app/resource/images/logo.ico"))
        except Exception as exc:  # noqa: BLE001  系统通知失败不能改变任务结果
            if not self.cancelled.is_set():
                self.logger.warning("未能发送体力通知：%s", exc)


class Home(QFrame, Ui_home, BaseInterface):
    risk: BodyLabel
    agreement: HyperlinkButton

    def __init__(self, text: str, parent=None):
        super().__init__()
        self.setObjectName(text.replace(' ', '-'))
        self.parent = parent
        self.is_running = False
        self.game_hwnd = None
        self.start_thread = None
        self.waiting_tasks = None
        self.shop_layout_key = None
        self.collect_only = config.collect_only.value is True
        self._save_failed = False
        self.pending_report = None
        self.window_probe = WindowProbe(self)
        self.tab_dialog = None
        self.report_path = REPORT_PATH if parent is not None and not getattr(parent, "self_check", False) else None
        self.setupUi(DAILY_TASKS)
        if self.report_path is not None:
            self.report_view.set_report(RunReport.load([name for _, name, _ in DAILY_TASKS], self.report_path))
        self._load_config()
        self._connect_to_slot()
        self.check_game_window_timer = QTimer(self)
        self.check_game_window_timer.timeout.connect(self.check_game_open)
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self.refresh_schedule)
        self.schedule_timer.start(60_000)
        self.redirectOutput(self.textBrowser_log)
        # 仅打开设置，不勾选或执行任何任务。
        self.pages.setCurrentIndex(next((i for i, task in enumerate(self.rows) if task.check.isChecked()), 4))
        self._apply_mode()
        self._fit_workspace()

    def _load_config(self):
        for name, widget in self.controls.items():
            value = getattr(config, name).value
            with QSignalBlocker(widget):
                if isinstance(widget, QCheckBox):
                    widget.setChecked(value is True)
                elif isinstance(widget, ComboBox):
                    widget.setCurrentIndex(value)
                elif isinstance(widget, ShopNumber):
                    widget.setValue(value)
                elif isinstance(widget, LineEdit):
                    widget.setText(value if isinstance(value, str) and value != "./" else "")
        self.picker.filter()
        self._set_server(config.server_interface.value)
        self.textBrowser_import_codes.setPlainText("\n".join(normalize_codes(config.import_codes.value)))

    def _connect_to_slot(self):
        self.PushButton_start.clicked.connect(self.on_start_button_click)
        self.check_window.clicked.connect(self.check_capture)
        for button in (self.check_tabs, self.pure_check_tabs):
            button.setToolTip("打开检查说明。手动开始后仅切换日常和定期标签，不领取奖励")
            button.clicked.connect(self.open_tab_check)
        self.window_probe.completed.connect(self.show_capture_result)
        self.PrimaryPushButton_path_tutorial.clicked.connect(self.on_path_tutorial_click)
        self.PushButton_select_all.clicked.connect(lambda: self._check_tasks(True))
        self.PushButton_no_select.clicked.connect(lambda: self._check_tasks(False))
        self.PushButton_select_directory.clicked.connect(self.on_select_directory_click)
        self.PrimaryPushButton_import_codes.clicked.connect(self.on_import_codes_click)
        self.PushButton_reset_codes.clicked.connect(self.on_reset_codes_click)
        self.picker.selectionChanged.connect(self.save_characters)
        self.server.currentIndexChanged.connect(self.change_server)
        self.pure_server.currentIndexChanged.connect(self.change_server)
        self.banner.mode_group.idClicked.connect(self.switch_mode)
        config.server_interface.valueChanged.connect(self._set_server)
        for widget in self.controls.values():
            if isinstance(widget, QCheckBox):
                widget.toggled.connect(partial(self.save_changed, widget))
            elif isinstance(widget, ComboBox):
                widget.currentIndexChanged.connect(partial(self.save_changed, widget))
            elif isinstance(widget, ShopNumber):
                widget.editingFinished.connect(self._commit_limits)
                widget.textChanged.connect(self.show_shop_group)

    def _set_server(self, value):
        interrupted = self.window_probe.running
        if interrupted:
            self.window_probe.cancel()
            self._set_checking(False)
        for widget in (self.server, self.pure_server):
            with QSignalBlocker(widget):
                widget.setCurrentIndex(value + 1)
        self._refresh_login()
        self._refresh_banner()
        if interrupted:
            self.banner.set_state("渠道已更新，请重新检查窗口")

    def change_server(self, index):
        self._save({"server_interface": index - 1})

    def switch_mode(self, index):
        if not self.is_running:
            self._save({"collect_only": index == 1})
            self._apply_mode()

    def _apply_mode(self):
        self.collect_only = pure = config.collect_only.value is True
        self.banner.mode_group.button(int(pure)).setChecked(True)
        self.fixed_plan.setVisible(pure)
        self.PushButton_select_all.setVisible(not pure)
        self.PushButton_no_select.setVisible(not pure)
        for task in self.rows:
            key = task.check.objectName()
            included = key in FREE_KEYS if pure else getattr(config, key).value is True
            with QSignalBlocker(task.check):
                task.check.setChecked(included)
            task.fixed = pure
            task.excluded = pure and not included
            task.setEnabled(not task.excluded)
            task.check.setEnabled(not pure)
            task.check.setVisible(not pure)
            task.setAccessibleName(f"{task.text()}，本轮不执行" if task.excluded else f"查看{task.text()}设置")
        with QSignalBlocker(self.ComboBox_after_use):
            self.ComboBox_after_use.setCurrentIndex(0 if pure else config.ComboBox_after_use.value)
        self.ComboBox_after_use.setEnabled(not pure and not self.is_running)
        self.set_current_index(self.pages.currentIndex())
        self._refresh_summary()

    def _toggle_log(self, checked):
        if checked:
            with QSignalBlocker(self.report_toggle):
                self.report_toggle.setChecked(False)
        self._show_panel()

    def _toggle_report(self, checked):
        if checked:
            with QSignalBlocker(self.log_toggle):
                self.log_toggle.setChecked(False)
        self._show_panel()

    def _show_panel(self):
        if self.log_toggle.isChecked():
            target = self.log_view
        elif self.report_toggle.isChecked():
            target = self.report_view
        else:
            target = self.pure_view if self.collect_only else self.SimpleCardWidget_2
        self.right.setCurrentWidget(target)

    def _commit_limits(self):
        if self.is_running or self.collect_only:
            return True
        # F1 也在此提交。空白、粘贴的无效文本或越界值一律关闭对应额度。
        budget, quantity = self.shop_budget.value(), self.shop_quantity.value()
        settings = {"shop_budget": budget or 0, "shop_quantity": quantity or 0}
        if budget is None or quantity is None:
            with QSignalBlocker(self.shop_unlimited):
                self.shop_unlimited.setChecked(False)
            settings["shop_unlimited"] = False
        saved = self._save(settings)
        self._refresh_summary()
        return saved

    def _save(self, values):
        old = {key: getattr(config, key).value for key in values}
        if old == values:
            return True
        try:
            for key, value in values.items():
                config.set(getattr(config, key), value, save=False)
            config.save()
            self._save_failed = False
        except (OSError, ValueError, TypeError):
            self._save_failed = True
            for key, value in old.items():
                config.set(getattr(config, key), value, save=False)
            self._load_config()
            self._apply_mode()
            InfoBar.error(title="无法保存设置", content="已恢复刚才的选择，请检查配置目录的写入权限。",
                          position=InfoBarPosition.TOP_RIGHT, duration=4000, parent=self)
            return False
        return True

    def save_characters(self, codes):
        values = dict(zip(SLOT_KEYS, codes + ("",) * (len(SLOT_KEYS) - len(codes)), strict=True))
        if not self._save(values):
            self.picker.restore(ordered_codes(config.toDict().get("home_interface_person")))
        self._refresh_summary()

    def save_changed(self, widget):
        if isinstance(widget, QCheckBox):
            value = widget.isChecked()
        elif isinstance(widget, ComboBox):
            value = widget.currentIndex()
        else:
            raise TypeError("仅复选框和下拉框使用即时保存")
        if self._save({widget.objectName(): value}):
            for i, task in enumerate(self.rows):
                if widget is task.check and value:
                    self.set_current_index(i)
                    break
        self._refresh_summary()

    def _check_tasks(self, enabled):
        if self.collect_only:
            return
        self._save({task.check.objectName(): enabled for task in self.rows})
        for task in self.rows:
            with QSignalBlocker(task.check):
                task.check.setChecked(getattr(config, task.check.objectName()).value is True)
        self._refresh_summary()

    def toggle_current_task(self, checked):
        self.rows[self.pages.currentIndex()].check.setChecked(checked)

    def _refresh_login(self):
        direct = self.CheckBox_open_game_directly.isChecked()
        self.PushButton_select_directory.setEnabled(direct)
        self.LineEdit_game_directory.setEnabled(direct)
        text = "自动启动" if direct else "游戏已打开时登录"
        channel = self.server.currentText()
        if self.server.currentIndex() <= 0:
            self.rows[0].show_summary("请选择游戏渠道", True)
        elif direct and not self.LineEdit_game_directory.text().strip():
            self.rows[0].show_summary(f"{channel} · 请选择游戏目录", True)
        else:
            self.rows[0].show_summary(f"{channel} · {text}")

    def _refresh_power_controls(self):
        enabled = self.ComboBox_power_usage.currentIndex() in (1, 2)
        self.CheckBox_is_use_power.setEnabled(enabled)
        medicine = enabled and self.CheckBox_is_use_power.isChecked()
        self.ComboBox_power_day.setEnabled(medicine)
        reason = power_skip_reason()
        self.power_status.setText("请先选择体力药到期时间，否则将跳过体力消耗。" if medicine and reason
                                  else "当前设置不会消耗体力或体力药。")
        self.power_status.setVisible(bool(reason) and (medicine or self.CheckBox_use_power_4.isChecked()))
        if not enabled:
            self.rows[3].show_summary("不消耗体力 · 将跳过", True, "将跳过")
        elif reason:
            self.rows[3].show_summary("请设置体力药期限", True)
        else:
            route = self.ComboBox_power_usage.currentText().removesuffix("刷取")
            detail = f"用 {self.ComboBox_power_day.currentText()}到期药" if medicine else "仅用现有感知"
            compact = route.removesuffix("后勤") + "·用药" if medicine else route
            self.rows[3].show_summary(f"{route} · {detail}", short_detail=compact)

    def refresh_schedule(self):
        active = ChasmModule.is_in_time_range()
        self.chasm_status.setText("当前开放" if active else "暂未开放")
        self.rows[5].show_summary("快速测评 · 排行奖励" if active else "暂未开放 · 将跳过",
                                  not active, "" if active else "未开放")
        self._refresh_banner()

    def _refresh_summary(self):
        self._refresh_login()
        self._refresh_power_controls()
        self.refresh_schedule()
        self.show_shop_group()
        extra = sum(box.isChecked() for box in (self.CheckBox_fish_bait, self.CheckBox_dormitory,
                                               self.CheckBox_redeem_code))
        mail, zero = self.CheckBox_mail.isChecked(), self.CheckBox_station_zero.isChecked()
        supplies = ("邮件 · " if mail else "") + ("好友 · 0 元体力药" if zero else "好友 · 每日物资")
        self.supplies_hint.setVisible(not self.CheckBox_stamina_2.isChecked() and bool(mail or zero or extra))
        self.rows[1].show_summary("好友体力 · 免费物资" if self.collect_only
                                  else supplies + (f"  +{extra}" if extra else ""))
        picks = self.picker.codes
        valid = [code for code in picks if code in BY_CODE]
        if len(valid) < len(picks):
            self.rows[4].show_summary(f"{len(valid)} 位可用 · 旧代号将跳过", True)
        else:
            names = " → ".join(valid[:2])
            if len(valid) > 2:
                names += f" 等 {len(valid)} 位"
            use_chip = self.CheckBox_is_use_chip.isChecked() and bool(valid)
            if use_chip:
                names = f"{len(valid)} 位 · 可用记忆嵌片"
            self.rows[4].show_summary(names or "未选择角色 · 将跳过", not valid,
                                      "可用嵌片" if use_chip else "")
        self.rows[6].show_summary("日常任务 · 定期任务")
        self._sync_task_header()
        if not self.is_running:
            for task in self.rows:
                task.result = ""
                task.update()
        self._refresh_banner()

    def _refresh_banner(self):
        if self.is_running or self.window_probe.running or any(task.result for task in self.rows):
            return
        pending = sum(task.warning and task.check.isChecked() for task in self.rows)
        if self.server.currentIndex() <= 0:
            self.banner.set_state("请先选择游戏渠道" if self.collect_only else "请在自动登录中选择游戏渠道")
        elif self.collect_only:
            self.banner.set_state("仅领取免费物资和任务奖励，完成后保留游戏窗口")
        elif pending:
            self.banner.set_state(f"清单中有 {pending} 项需检查，请查看左侧提示")
        else:
            self.banner.set_state("按清单顺序执行，任务奖励仅领日常和定期")

    def _sync_task_header(self):
        count = sum(task.check.isChecked() for task in self.rows)
        self.task_count.setText(f"{count} / {len(self.rows)}")
        self.PushButton_select_all.setEnabled(count < len(self.rows))
        self.PushButton_no_select.setEnabled(count > 0)
        active = self.rows[self.pages.currentIndex()]
        checked = active.check.isChecked()
        self.picker.set_included(self.CheckBox_person_5.isChecked())
        self.include.setChecked(checked)
        self.include.setText("已加入清单" if checked else "加入清单")
        self.include.setToolTip("点击从本次执行清单移除" if checked else "点击加入本次执行清单")
        self.TitleLabel_setting.setText(active.text())

    def set_current_index(self, index):
        self.log_toggle.setChecked(False)
        self.report_toggle.setChecked(False)
        self._show_panel()
        if not self.collect_only:
            self.pages.setCurrentIndex(index)
        for i, task in enumerate(self.rows):
            task.active = task.check.isChecked() if self.collect_only else i == index
            task.update()
        self._sync_task_header()
        if index == 2:
            self.show_shop_group()
        if index == 5:
            self.refresh_schedule()

    def set_shop_group(self, checked):
        group = self.shop_keys[self.shop_tabs.checkedId()]
        boxes = self.shop_groups[group]
        if self._save({box.objectName(): checked for box in boxes}):
            for box in boxes:
                with QSignalBlocker(box):
                    box.setChecked(checked)
        self._refresh_summary()

    def show_shop_group(self):
        group = self.shop_keys[self.shop_tabs.checkedId()]
        boxes = self.shop_groups[group]
        cols = min(4, max(2, (self.width() - self.SimpleCardWidget_option.width() - 106) // 172))
        if (group, cols) != self.shop_layout_key:
            self.shop_layout_key = (group, cols)
            while self.shop_grid.count():
                self.shop_grid.takeAt(0).widget().hide()
            for i, box in enumerate(boxes):
                self.shop_grid.addWidget(box, *divmod(i, cols))
                box.show()
            for i in range(4):
                self.shop_grid.setColumnStretch(i, int(i < cols))
            self.shop_scroll.verticalScrollBar().setValue(0)
        counts = [sum(box.isChecked() for box in self.shop_groups[key]) for key in self.shop_keys]
        selected = counts[self.shop_tabs.checkedId()]
        self.shop_all.setEnabled(selected != len(boxes))
        self.shop_none.setEnabled(bool(selected))
        self.shop_total.setText(f"本组 {selected} / {len(boxes)}")
        count = sum(counts)
        self.shop_summary.setText(f"共选 {count} 种   ·   材料 {counts[0]}   ·   武器 {counts[1]}   ·   碎片 {counts[2]}")
        budget, quantity = self.shop_budget.value(), self.shop_quantity.value()
        unlimited = self.shop_unlimited.isChecked()
        maximum = self.shop_maximum.isChecked()
        valid = budget is not None and quantity is not None
        self.shop_unlimited.setEnabled(unlimited or valid)
        self.shop_budget.setEnabled(not unlimited or budget is None)
        show_quantity = not maximum or quantity is None
        self.shop_quantity.setEnabled(show_quantity)
        self.shop_quantity.setVisible(show_quantity)
        self.quantity_label.setText("每种最多" if show_quantity else "每种数量")
        if budget is None or quantity is None:
            hint = "请输入整数，预算为 0 到 99,999,999，每种为 1 到 99。无效时跳过商店。"
        elif unlimited and maximum:
            hint = "不设预算且按最大数量购买，可能用完通用银。金额不明时停止。"
        elif unlimited:
            hint = f"不设预算，每种最多 {quantity} 件。仅使用通用银，金额不明时停止。"
        elif not budget:
            hint = "预算为 0，本轮不购买。可输入通用银总额，或勾选「不设预算」。"
        elif maximum:
            hint = "按游戏最大数量购买。超出剩余预算不买，无法核对金额就停止。"
        else:
            hint = f"每种最多 {quantity} 件，合计不超过 {budget:,} 通用银。金额不明时停止。"
        tone = "error" if not valid or (unlimited and maximum) else "warning"
        if self.shop_notice.property("tone") != tone:
            self.shop_notice.setProperty("tone", tone)
            self.shop_notice.style().unpolish(self.shop_notice)
            self.shop_notice.style().polish(self.shop_notice)
        self.shop_notice.setText(hint)
        if not count:
            self.rows[2].show_summary("未选择商品 · 将跳过", True, "未选商品")
        elif budget is None or quantity is None:
            self.rows[2].show_summary("限额无效 · 将跳过", True, "限额无效")
        elif unlimited:
            amount = "最大" if maximum else f"每种 {quantity} 件"
            self.rows[2].show_summary(f"不设预算 · {amount} · {count} 种", maximum,
                                      "最大不限额" if maximum else "不设预算")
        elif not budget:
            self.rows[2].show_summary("预算为 0 · 将跳过", True, "预算为 0")
        else:
            self.rows[2].show_summary(f"{count} 种 · {budget:,} 通用银", False, "用通用银")
        self._refresh_banner()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "log_toggle"):
            self._fit_workspace()

    def _fit_workspace(self):
        short = self.height() < 686
        small = self.width() < 925 or short
        self.SimpleCardWidget_option.setFixedWidth(max(250, min(344, int(self.width() * .275))))
        self.root_layout.setContentsMargins(*((9, 5, 10, 5) if small else (14, 8, 20, 8)))
        self.picker.set_compact(short)
        for task in self.rows:
            task.setMinimumHeight(35 if short else 47)
        details = self.SimpleCardWidget_2.layout()
        details.setContentsMargins(*((14, 6, 14, 7) if short else (20, 11, 20, 13)))
        details.setSpacing(6 if short else 11)
        task_layout = self.SimpleCardWidget_option.layout()
        task_layout.setContentsMargins(9, 6 if short else 11, 9, 9 if short else 12)
        task_layout.setSpacing(6 if short else 7)
        task_layout.itemAt(0).layout().setContentsMargins(10, 2, 3, 2 if short else 6)
        self.root_layout.setSpacing(7 if small else 12)
        self.banner.setFixedHeight(68 if short else 79 if small else min(120, int(self.height() * .124)))
        self.show_shop_group()

    def show_log_message(self, level, message):
        self.log_toggle.show_message(level, message)
        if level in ("ERROR", "CRITICAL"):
            self.log_toggle.setChecked(True)

    def on_path_tutorial_click(self):
        """说明各渠道游戏目录的位置。"""
        view = FlyoutView(
            title="如何查找对应游戏路径",
            content="先在自动登录页选择游戏渠道。官服和 B 服可在启动器设置中查找安装目录。\n国际服请选择 Steam 游戏库中的 SNOWBREAK 文件夹。",
            isClosable=True,
        )
        # 调整布局
        view.widgetLayout.insertSpacing(1, 5)
        view.widgetLayout.addSpacing(5)

        w = Flyout.make(view, self.PrimaryPushButton_path_tutorial, self)
        view.closed.connect(w.close)

    def on_select_directory_click(self):
        """ 选择启动器路径 """
        folder = QFileDialog.getExistingDirectory(self, '选择游戏文件夹', "./")
        if not folder or config.LineEdit_game_directory.value == folder:
            return
        if self._save({"LineEdit_game_directory": folder}):
            self.LineEdit_game_directory.setText(folder)
            self._refresh_summary()

    def on_reset_codes_click(self):
        if not config.import_codes.value and not config.used_codes.value:
            return
        dialog = MessageBox("重置兑换记录", "将清空已导入和已使用的兑换码记录。此操作无法撤销。", self)
        if dialog.exec() and self._save({"import_codes": [], "used_codes": []}):
            self.textBrowser_import_codes.clear()

    def on_import_codes_click(self):
        """点击了导入兑换码按钮"""
        w = CustomMessageBox(self, "导入兑换码", "text_edit")
        w.content.setEnabled(True)
        w.content.setPlaceholderText("一行一个兑换码")
        if w.exec():
            raw_codes = w.content.toPlainText()
            lines = [line.replace('：', ':').rsplit(':', 1)[-1] for line in raw_codes.splitlines()]
            codes = normalize_codes(lines)
            if self._save({"import_codes": codes}):
                self.textBrowser_import_codes.setPlainText("\n".join(codes))

    def _publish_report(self, outcome, reason="", *, show=False):
        report = self.pending_report
        self.pending_report = None
        if report is None or not report.rows:
            return
        report.finish(outcome, reason)
        saved = True
        if self.report_path is not None:
            try:
                report.save(self.report_path)
            except OSError:
                saved = False
                logger.warning("无法保存本轮报告，关闭助手前可以复制摘要")
        self.report_view.set_report(report, saved=saved)
        if show:
            self.report_toggle.setChecked(True)

    def open_game_directly(self, tasks):
        path = config.LineEdit_game_directory.value
        if not isinstance(path, str) or not os.path.isabs(path) or not os.path.isdir(path):
            logger.error("请先选择有效的游戏安装目录")
            self._publish_report("failed", "请先选择有效的游戏安装目录")
            return
        start_path = os.path.normpath(path)
        try:
            exe_path = resolve_game_exe(start_path)
            if not exe_path:
                logger.error("未找到游戏主程序，请检查游戏目录")
                self._publish_report("failed", "未找到游戏主程序，请检查游戏目录")
                return
            args = get_start_arguments(start_path, config.server_interface.value, exe_path=exe_path)
            if not args:
                logger.error("游戏启动参数不完整，请检查游戏渠道和目录")
                self._publish_report("failed", "游戏启动参数不完整，请检查游戏渠道和目录")
                return
            subprocess.Popen([exe_path] + args)
        except Exception as exc:  # noqa: BLE001  启动参数解析和系统启动失败时都不能进入等待
            logger.error("无法启动游戏：%s", exc)
            self._publish_report("failed", "无法启动游戏，请检查渠道和安装目录")
            return
        self.waiting_tasks = tasks
        self.game_deadline = time.monotonic() + GAME_START_TIMEOUT
        self.check_game_window_timer.start(500)
        self.set_running(True)
        self.banner.set_state("等待游戏窗口，可随时停止")
        logger.info("等待游戏窗口，可点击停止取消等待")

    def check_game_open(self):
        if self.waiting_tasks is None:
            return
        if time.monotonic() >= self.game_deadline:
            self.cancel_wait(timed_out=True)
            logger.error("等待游戏窗口超时，已取消日常任务")
            return
        try:
            hwnd = is_exist_snowbreak()
            if not hwnd or win32gui.IsIconic(hwnd):
                return
            left, top, right, bottom = win32gui.GetClientRect(hwnd)
            if right <= left or bottom <= top:
                return
        except win32gui.error:
            # 游戏可能替换临时启动窗口，下一轮再检查，不提前耗尽启动预算。
            return
        tasks = self.waiting_tasks
        self.check_game_window_timer.stop()
        self.waiting_tasks = None
        self.start_daily(tasks)

    def cancel_wait(self, *, timed_out=False):
        self.check_game_window_timer.stop()
        self.waiting_tasks = None
        self.set_running(False)
        message = "等待游戏窗口超时" if timed_out else "已取消等待游戏窗口"
        self.banner.set_state(message)
        self._publish_report("failed" if timed_out else "stopped", message, show=True)

    def _set_checking(self, checking):
        self.check_window.setEnabled(not checking and not self.is_running)
        for button in (self.check_tabs, self.pure_check_tabs):
            button.setEnabled(not checking and not self.is_running)
        self.check_window.setText("检查中…" if checking else "检查窗口")
        self.PushButton_start.setEnabled(not checking)

    def open_tab_check(self):
        if self.is_running or self.window_probe.running or self.tab_dialog is not None:
            return
        if config.server_interface.value == 2:
            InfoBar.warning(title="暂不支持国际服标签", content="当前只支持简体中文客户端的日常和定期任务页。",
                            position=InfoBarPosition.TOP_RIGHT, duration=5000, parent=self)
            return
        self.tab_dialog = TaskTabDialog(self)
        try:
            self.tab_dialog.exec()
        finally:
            self.tab_dialog.deleteLater()
            self.tab_dialog = None

    def check_capture(self):
        if self.is_running or self.window_probe.running or self.tab_dialog is not None:
            return
        self._set_checking(True)
        self.banner.set_state("正在检查游戏窗口，不执行任务")
        self.window_probe.start(config.server_interface.value)

    def show_capture_result(self, status):
        self._set_checking(False)
        self.banner.set_state(status.title)
        ok = status is WindowStatus.READY
        (logger.info if ok else logger.warning)("%s。%s", status.title, status.detail)
        show = InfoBar.success if ok else InfoBar.warning
        show(title=status.title, content=status.detail, orient=Qt.Vertical,
             position=InfoBarPosition.TOP_RIGHT, duration=4500 if ok else 10000, parent=self)

    def on_start_button_click(self):
        if self.window_probe.running or self.tab_dialog is not None:
            return
        if self.waiting_tasks is not None:
            self.cancel_wait()
            logger.info("已停止等待游戏窗口")
            return
        if self.start_thread is not None:
            self.start_thread.stop()
            self.PushButton_start.set_running(True, stopping=True)
            self.banner.set_state("正在停止，等待当前操作退出")
            return

        if not self._commit_limits() or self._save_failed:
            InfoBar.error(title="设置尚未保存", content="请检查配置目录的写入权限并重新保存设置后再开始。",
                          position=InfoBarPosition.TOP_RIGHT, duration=5000, parent=self)
            return
        selected = FREE_KEYS if self.collect_only else {
            task.check.objectName() for task in self.rows if task.check.isChecked()
        }
        self._refresh_summary()
        self.redirectOutput(self.textBrowser_log)
        names = [name for key, name, _ in DAILY_TASKS if key in selected]
        self.pending_report = RunReport(names, self.collect_only)
        tasks = daily_queue(selected, logger, collect_only=self.collect_only, report=self.pending_report)
        if not tasks:
            self._publish_report("skipped")
            tip = "请先勾选至少一项日常任务。"
            if "CheckBox_use_power_4" in selected:
                tip = power_skip_reason()
                self.set_current_index(3)
            elif "CheckBox_shop_3" in selected:
                tip = shop_skip_reason() if has_selected_goods() else "请在商店设置中勾选具体商品。"
                self.set_current_index(2)
            elif "CheckBox_person_5" in selected:
                tip = "请在角色碎片中勾选至少一位已收录的角色。"
                self.set_current_index(4)
            elif "CheckBox_chasm_6" in selected:
                tip = "当前不在拟境开放时间内，已跳过。"
            InfoBar.warning(
                title="没有可执行的任务", content=tip,
                position=InfoBarPosition.TOP_RIGHT, duration=4000, parent=self,
            )
            return

        self.game_hwnd = None
        if config.server_interface.value not in (0, 1, 2):
            message = "请选择游戏渠道" if self.collect_only else "游戏渠道未设置，请在自动登录中选择"
            logger.error(message)
            self._publish_report("failed", message)
            self.set_current_index(0)
            return
        if not self.collect_only and config.CheckBox_open_game_directly.value and self.CheckBox_entry_1.isChecked():
            try:
                running = is_exist_snowbreak()
            except win32gui.error as exc:
                logger.error("无法识别现有游戏窗口：%s", exc)
                self._publish_report("failed", "无法识别现有游戏窗口")
                return
            if not running:
                self.open_game_directly(tasks)
                return
        self.start_daily(tasks)

    def start_daily(self, tasks):
        self.set_running(True)
        self.start_thread = StartThread(tasks, report=self.pending_report)
        self.pending_report = self.start_thread.report
        self.start_thread.progress.connect(self.report_progress)
        self.start_thread.login_progress.connect(self.show_login_progress)
        self.start_thread.finished.connect(self.finish_daily)
        for task in self.rows:
            if task.check.isChecked():
                task.result = "等待执行" if any(name == task.text() for name, _ in tasks) else "已跳过"
                task.update()
        self.start_thread.start()

    def set_running(self, running):
        self.is_running = running
        self.check_window.setEnabled(not running)
        for button in (self.check_tabs, self.pure_check_tabs):
            button.setEnabled(not running and not self.window_probe.running)
        self.SimpleCardWidget_option.setEnabled(not running)
        self.SimpleCardWidget_2.setEnabled(not running)
        self.ComboBox_after_use.setEnabled(not running and not self.collect_only)
        self.pure_server.setEnabled(not running)
        settings = getattr(self.parent, "settingInterface", None)
        if settings is not None:
            settings.serverCard.setEnabled(not running)
        self.banner.mode_switch.setEnabled(not running)
        self.report_toggle.setText("上次报告" if running else "执行报告")
        self.PushButton_start.set_running(running)
        if running:
            self.banner.set_state("准备连接游戏窗口")

    def show_login_progress(self, message):
        worker = self.start_thread
        if worker is not None and self.sender() is worker and not worker.cancelled.is_set() and message:
            self.banner.set_state(message)

    def report_progress(self, name, status):
        if self.start_thread is None:
            return
        for task in self.rows:
            if task.text() == name:
                task.result = status
                self.task_scroll.ensureWidgetVisible(task, 0, 6)
                task.update()
        if status == "执行中" and not self.start_thread.cancelled.is_set():
            names = [item[0] for item in self.start_thread.tasks]
            self.banner.set_state(f"正在执行  {names.index(name) + 1} / {len(names)}    ·    {name}")

    def finish_daily(self):
        worker = self.start_thread
        self.start_thread = None
        self.set_running(False)
        state = "stopped" if worker.cancelled.is_set() else worker.outcome
        failure = worker.connection_failure if state != "stopped" else None
        self.banner.set_state(failure.title if failure else {
            "end": "日常流程已结束", "failed": "部分任务未完成，请查看执行报告",
            "skipped": "本次任务均已跳过", "no_auto": "无法连接游戏，请检查窗口与渠道",
            "stopped": "已停止执行",
        }.get(state, "流程已结束"))
        for task in self.rows:
            if task.result == "执行中":
                task.result = "已停止" if state == "stopped" else "未完成"
            if task.result == "等待执行":
                task.result = "未执行"
            task.update()
        self.pending_report = worker.report
        self._publish_report(state, show=True)
        worker.deleteLater()
        self.game_hwnd = worker.auto.hwnd if worker.auto else None
        self.resize_window(worker.original_window_rect)
        if getattr(self.parent, "_closing_daily", False):
            QTimer.singleShot(0, self.parent.close)
            return
        if worker.cancelled.is_set():
            return
        if worker.outcome == "end" and not worker.report.collect_only:
            self.after_finish()
        elif worker.outcome == "no_auto":
            InfoBar.error(
                title=failure.title if failure else "无法连接游戏窗口",
                content=failure.detail if failure else "请确认游戏已打开、渠道正确，并使用 16:9 画面。",
                orient=Qt.Vertical,
                position=InfoBarPosition.TOP_RIGHT, duration=5000, parent=self,
            )

    def has_game_window(self):
        # 仅使用本轮任务实际连接过的窗口，失效或被复用的句柄不能用来关闭游戏。
        return (self.game_hwnd and win32gui.IsWindow(self.game_hwnd)
                and is_exist_snowbreak() == self.game_hwnd)

    def resize_window(self, state):
        if not state or self.game_hwnd is None:
            return
        try:
            if self.has_game_window() and len(state) == 4:
                win32gui.SetWindowPos(
                    self.game_hwnd, win32con.HWND_TOP, state[0], state[1],
                    state[2] - state[0], state[3] - state[1],
                    win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE,
                )
        except (TypeError, ValueError, win32gui.error) as exc:
            logger.warning("跳过游戏窗口还原：%s", exc)

    def after_finish(self):
        action = self.ComboBox_after_use.currentIndex()
        if action in (1, 3):
            try:
                if self.has_game_window():
                    win32gui.PostMessage(self.game_hwnd, win32con.WM_CLOSE, 0, 0)
                else:
                    logger.warning("游戏窗口已关闭或发生变化，跳过退出游戏")
            except win32gui.error as exc:
                logger.warning("无法退出游戏：%s", exc)
        if action in (1, 2):
            self.parent.close()

    def closeEvent(self, event):
        self.window_probe.cancel()
        # 恢复原始标准输出
        sys.stdout = original_stdout
        sys.stderr = original_stderr
        super().closeEvent(event)
