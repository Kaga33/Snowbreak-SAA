"""日常页使用真实 Qt 控件，隔离玩家配置、系统动作和游戏。"""

import json
import os
import sys
import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QFontMetrics
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QLineEdit

from app.common.config import config
from app.common.operatives import (
    BY_CODE,
    OPERATIVES,
    SLOT_KEYS,
    exact_labels,
    ordered_codes,
    playable_codes,
)
from app.modules.person.person import PersonModule
from app.modules.shopping.shopping import GOODS, ShoppingModule
from app.ui import character_picker
from app.view import home


class DailyWorkspace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["daily-ui-tests"])

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(home.Home, "redirectOutput"))
        self.stack.enter_context(patch.object(sys, "argv", ["daily-ui-tests"]))
        self.log = self.stack.enter_context(patch.object(home, "logger"))
        self.save = self.stack.enter_context(patch.object(config, "save"))
        self.stack.enter_context(patch.object(home, "is_exist_snowbreak", side_effect=AssertionError))
        self.stack.enter_context(patch.object(home.StartThread, "init_auto", side_effect=AssertionError))
        self.stack.enter_context(patch.object(home.subprocess, "Popen", side_effect=AssertionError))
        self.stack.enter_context(patch.object(home.win32gui, "PostMessage", side_effect=AssertionError))
        values = {key: False for key, _, _ in home.DAILY_TASKS}
        values.update({key: False for goods in GOODS.values() for key in goods})
        values.update(dict.fromkeys(SLOT_KEYS, ""))
        values.update(
            CheckBox_open_game_directly=False, CheckBox_is_use_chip=False, CheckBox_is_use_power=False,
            LineEdit_game_directory="./",
            CheckBox_mail=False, CheckBox_redeem_code=False, ComboBox_power_usage=-1, ComboBox_power_day=-1,
            ComboBox_after_use=0, server_interface=0, inform_message=False, import_codes=[], used_codes=[],
        )
        for key, value in values.items():
            item = getattr(config, key)
            self.stack.callback(setattr, item, "value", item.value)
            item.value = value

    def page(self, width=1117, height=751):
        page = home.Home("Daily")
        page.setAttribute(Qt.WA_DontShowOnScreen)
        page.resize(width, height)
        page.show()
        self.app.processEvents()
        self.stack.callback(self.dispose, page)
        return page

    def dispose(self, page):
        page.hide()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    @staticmethod
    def stored_codes():
        return [getattr(config, key).value for key in SLOT_KEYS]

    def test_no_typed_codes_browsing_and_checking_are_separate(self):
        page = self.page()
        self.assertEqual(page.picker.codes, ())
        for key in SLOT_KEYS:
            self.assertIsNone(page.findChild(QLineEdit, key))
        self.assertFalse(any(task.check.isChecked() for task in page.rows))
        for index, task in enumerate(page.rows):
            QTest.mouseClick(task, Qt.LeftButton)
            self.assertEqual(page.pages.currentIndex(), index)
            self.assertFalse(task.check.isChecked())
        self.save.assert_not_called()
        page.rows[4].click()
        QTest.mouseClick(page.picker.tiles["辉夜"], Qt.LeftButton)
        self.assertFalse(page.CheckBox_person_5.isChecked())
        self.assertFalse(page.CheckBox_is_use_chip.isChecked())
        self.assertEqual(self.stored_codes(), ["辉夜", "", "", ""])
        QTest.mouseClick(page.include, Qt.LeftButton)
        self.assertTrue(config.CheckBox_person_5.value)
        self.assertTrue(page.rows[4].check.isChecked())
        page.rows[4].check.click()
        self.assertFalse(page.include.isChecked())
        self.assertEqual(page.picker.codes, ("辉夜",))

    def test_filter_keyboard_priority_maximum_and_remove(self):
        page = self.page()
        picker = page.picker
        picker.search.setText("凯茜娅")
        self.assertEqual(set(picker._visible_codes), {"蓝闪", "朝翼", "狂诗"})
        picker.group.button(2).click()
        self.assertTrue(picker.empty.isVisible())
        picker.search.clear()
        self.assertTrue(all(BY_CODE[code].rarity == 4 for code in picker._visible_codes))
        picker.group.button(1).click()
        self.assertTrue(all(BY_CODE[code].rarity == 5 for code in picker._visible_codes))
        picker.search.setText("凯茜娅 - 朝翼")
        self.assertEqual(picker._visible_codes, ("朝翼",))
        QTest.keyClick(picker.tiles["朝翼"], Qt.Key_Space)
        picker.search.clear()
        picker.group.button(0).click()
        for code in ("夜天光", "辉夜", "无限之视"):
            picker.tiles[code].click()
        self.assertEqual(self.save.call_count, 4)
        picker.tiles["蓝闪"].click()
        self.assertIn("已选满", picker.hint.text())
        self.assertFalse(picker.tiles["蓝闪"].isChecked())
        self.assertEqual(self.save.call_count, 4)
        self.assertEqual(self.stored_codes(), ["朝翼", "夜天光", "辉夜", "无限之视"])
        picker.group.button(3).click()
        self.assertEqual(picker.codes, picker._visible_codes)
        QTest.mouseClick(picker.slots[1].earlier, Qt.LeftButton)
        self.assertEqual(picker.codes, ("夜天光", "朝翼", "辉夜", "无限之视"))
        self.assertEqual(picker.tiles["朝翼"].position, 2)
        picker.slots[1].remove.click()
        self.assertEqual(picker._visible_codes, ("夜天光", "辉夜", "无限之视"))
        self.assertEqual(self.stored_codes(), ["夜天光", "辉夜", "无限之视", ""])
        picker.tiles["辉夜"].click()
        self.assertEqual(picker.codes, ("夜天光", "无限之视"))
        picker.clear_button.click()
        self.assertTrue(picker.empty.isVisible())
        self.assertEqual(self.stored_codes(), [""] * 4)
        self.assertFalse(config.CheckBox_is_use_chip.value)

    def test_portraits_follow_priority_changes_and_skip_unknown_old_codes(self):
        picker = self.page().picker
        picker.restore(("蓝闪", "朝翼", "狂诗", "未收录"))

        def visible_portraits():
            # 不让测试替身持有绘制回调中的 QPainter，离开事件时 Qt 须能销毁它。
            codes = []
            with patch.object(character_picker, "paint_portrait", lambda p, r, item: codes.append(item.code)):
                for slot in picker.slots:
                    slot.grab()
            return tuple(codes)

        self.assertEqual(visible_portraits(), ("蓝闪", "朝翼", "狂诗"))
        picker.slots[2].earlier.click()
        self.assertEqual(visible_portraits(), ("蓝闪", "狂诗", "朝翼"))
        picker.slots[0].remove.click()
        self.assertEqual(visible_portraits(), ("狂诗", "朝翼"))
        self.assertEqual(picker.codes, ("狂诗", "朝翼", "未收录"))

    def test_tight_portrait_cards_and_queue_keep_full_codes_and_separate_numbers(self):
        def measure(widget):
            images, labels = [], {}

            def text(p, rect, label, ink, size, *args):
                labels[label] = (rect, size)

            def paint(p, rect, item):
                images.append((rect, item))

            with patch.object(character_picker, "paint_portrait", paint), \
                    patch.object(character_picker, "draw_text", text):
                widget.grab()
            return images[-1], labels

        slot = character_picker.PrioritySlot(2)
        self.addCleanup(self.dispose, slot)
        for code in ("冥河代理人", "[不予显示]", "无限之视", "时之重奏"):
            slot.set_code(code)
            tile = character_picker.CharacterTile(BY_CODE[code])
            self.addCleanup(self.dispose, tile)
            for widget, width in ((slot, 162), (slot, 175), (tile, 159), (tile, 160)):
                with self.subTest(code=code, widget=type(widget).__name__, width=width):
                    widget.resize(width, widget.height())
                    (portrait, item), labels = measure(widget)
                    self.assertEqual(item, BY_CODE[code])
                    rect, size = labels[code]
                    metrics = QFontMetrics(character_picker.font(size, True), widget)
                    self.assertEqual(metrics.elidedText(code, Qt.ElideRight, rect.width()), code)
                    self.assertLess(portrait.right(), rect.left())
                    if widget is slot:
                        self.assertLess(labels["3"][0].right(), portrait.left())
                        self.assertLess(rect.right(), slot.earlier.x())
                    else:
                        self.assertLess(labels[tile.item.name][0].right(), labels[f"{tile.item.rarity}★"][0].left())

    def test_selected_tab_shows_the_whole_team_and_can_clear_a_refined_search(self):
        page = self.page()
        picker = page.picker
        for code in ("辉夜", "朝翼", "狂猎", "缄默"):
            picker.tiles[code].click()
        picker.search.setText("芙提雅")
        picker.group.button(3).click()
        self.assertEqual(picker.search.text(), "")
        self.assertEqual(picker._visible_codes, picker.codes)
        self.assertIn("4 / 4", picker.total.text())
        picker.search.setFocus()
        picker.search.setText("芙提雅")
        picker.group.button(3).setFocus()
        self.app.processEvents()
        self.assertTrue(picker.search.clearButton.isVisible())
        self.assertEqual(picker.total.text(), "匹配 1 / 4")
        picker.search.clearButton.click()
        self.assertEqual(picker._visible_codes, picker.codes)
        self.assertEqual(self.save.call_count, 4)

    def test_empty_selection_and_replacement_outside_current_filter(self):
        page = self.page()
        picker = page.picker
        picker.tiles["辉夜"].click()
        page.include.click()
        picker.group.button(3).click()
        picker.search.setText("狂猎")
        self.assertTrue(picker.empty_action.isVisible())
        self.assertIn("已选", picker.search.placeholderText())
        picker.empty_action.click()
        self.assertEqual(picker.group.checkedId(), 0)
        self.assertEqual(picker.search.text(), "狂猎")
        self.assertEqual(picker._visible_codes, ("狂猎",))
        picker.tiles["狂猎"].click()
        picker.clear_button.click()
        self.assertTrue(page.include.isChecked())
        self.assertIn("将跳过", picker.hint.text())
        picker.search.setText("不存在的角色")
        picker.empty_action.click()
        self.assertEqual(picker.search.text(), "")
        self.assertEqual(len(picker._visible_codes), len(OPERATIVES))

    def test_legacy_round_trip_with_unlisted_slot_and_duplicate(self):
        old = [" 凯茜娅-朝翼 ", "朝翼", "旧称", "肴·夜天光"]
        for key, value in zip(SLOT_KEYS, old):
            getattr(config, key).value = value
        page = self.page()
        self.save.assert_not_called()
        self.assertEqual(self.stored_codes(), old)
        self.assertEqual(page.picker.codes, ("朝翼", "旧称", "夜天光"))
        self.assertIn("未收录", page.picker.hint.text())
        self.assertEqual(PersonModule(None, self.log).character_list, ["朝翼", "夜天光"])
        queue = home.daily_queue({"CheckBox_person_5"}, self.log)
        self.assertEqual([task for _, task in queue], [PersonModule])
        self.log.warning.assert_called_once()
        page.picker.slots[1].remove.click()
        page.picker.slots[1].earlier.click()
        self.assertEqual(self.stored_codes(), ["夜天光", "朝翼", "", ""])
        self.assertEqual(self.page().picker.codes, ("夜天光", "朝翼"))

    def test_unknown_only_and_empty_selection_never_enter_game(self):
        config.LineEdit_c2.value = "凯茜娅"
        config.LineEdit_c4.value = "翼"
        page = self.page()
        page.CheckBox_person_5.click()
        with patch.object(home.InfoBar, "warning") as tip:
            page.on_start_button_click()
            self.assertIn("勾选", tip.call_args.kwargs["content"])
            self.assertEqual(page.pages.currentWidget(), page.picker)
            page.picker.clear_button.click()
            page.on_start_button_click()
            self.assertEqual(tip.call_count, 2)
        self.assertFalse(page.is_running)
        self.assertIsNone(page.start_thread)
        self.assertIsNone(PersonModule(None, self.log).run())

    def test_commit_all_four_slots_once_restore_if_unsaved(self):
        page = self.page()
        page.picker.tiles["辉夜"].click()
        self.save.assert_called_once()
        self.save.side_effect = PermissionError("read-only")
        with patch.object(home.InfoBar, "error") as tip:
            page.picker.tiles["朝翼"].click()
            tip.assert_called_once()
            self.assertEqual(page.picker.codes, ("辉夜",))
            self.assertFalse(page.picker.tiles["朝翼"].isChecked())
            self.assertEqual(self.stored_codes(), ["辉夜", "", "", ""])
            page.include.click()
            self.assertFalse(page.include.isChecked())
            self.assertFalse(config.CheckBox_person_5.value)

    def test_native_json_keys_survive_save_and_new_widget(self):
        page = self.page()
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "AppData" / "config.json"
            with patch.object(config, "file", target):
                self.save.side_effect = lambda: type(config).save(config)
                for code in ("辉夜", "朝翼", "夜天光"):
                    page.picker.tiles[code].click()
                page.picker.slots[2].earlier.click()
                page.include.click()
                data = json.loads(target.read_text(encoding="utf8"))
                self.assertTrue(data["home_interface_option"]["CheckBox_person"])
                section = data["home_interface_person"]
                self.assertEqual([section[key] for key in SLOT_KEYS], ["辉夜", "夜天光", "朝翼", ""])
                self.assertFalse(section["CheckBox_is_use_chip"])
                for key in SLOT_KEYS:
                    getattr(config, key).value = ""
                config.load(target)
                reopened = self.page()
                self.assertEqual(reopened.picker.codes, ("辉夜", "夜天光", "朝翼"))
                self.assertTrue(reopened.include.isChecked())
                self.assertEqual(PersonModule(None, self.log).character_list, list(reopened.picker.codes))

    def test_event_logistics_requires_explicit_selection_and_survives_reload(self):
        page = self.page()
        page.set_current_index(3)
        self.assertEqual(page.TitleLabel_setting.text(), "体力消耗")
        mode = page.ComboBox_power_usage
        self.assertEqual([mode.itemText(i) for i in range(mode.count())],
                         ["不消耗体力", "常规后勤刷取", "活动后勤刷取"])
        with TemporaryDirectory() as tmp, patch.object(config, "file", Path(tmp) / "settings.json"):
            self.save.side_effect = lambda: type(config).save(config)
            mode.setCurrentIndex(2)
            self.assertFalse(page.include.isChecked())
            self.assertFalse(config.CheckBox_is_use_power.value)
            page.include.click()
            raw = json.loads(config.file.read_text("utf8"))
            self.assertEqual(raw["home_interface_power"]["ComboBox_power_usage"], "event_logistics")
            config.ComboBox_power_usage.value = -1
            config.load(config.file)
            reopened = self.page()
            self.assertTrue(reopened.include.isChecked())
            self.assertEqual(reopened.ComboBox_power_usage.currentIndex(), 2)
            self.assertIn("活动后勤", reopened.rows[3].detail)
            self.assertEqual(home.daily_queue({"CheckBox_use_power_4"}, self.log), [("体力消耗", home.UsePowerModule)])
            reopened.ComboBox_power_usage.setCurrentIndex(1)
            self.assertIn("常规后勤", reopened.rows[3].detail)
            self.assertEqual(json.loads(config.file.read_text("utf8"))["home_interface_power"]["ComboBox_power_usage"], 1)
            self.save.side_effect = PermissionError
            with patch.object(home.InfoBar, "error"):
                reopened.ComboBox_power_usage.setCurrentIndex(2)
            self.assertEqual(config.ComboBox_power_usage.value, 1)
            self.assertEqual(reopened.ComboBox_power_usage.currentIndex(), 1)

    def test_logistics_controls_and_notices_fit_the_scroll_body_at_high_zoom(self):
        page = self.page()
        page.CheckBox_use_power_4.click()
        page.ComboBox_power_usage.setCurrentIndex(2)
        page.CheckBox_is_use_power.click()
        area = page.pages.currentWidget()
        labels = area.findChildren(QLabel)
        instructions = "".join(label.text() for label in labels)
        for name in ("浴火之战", "炼心之战", "最大次数", "申请进度", "可领取时自动点击", "小队"):
            self.assertIn(name, instructions)
        for width, height in ((567, 286), (704, 401), (783, 569), (1117, 751)):
            with self.subTest(width=width, height=height):
                page.resize(width, height)
                QTest.qWait(16)
                viewport = page.workspace_scroll.viewport()
                for control in (page.ComboBox_power_usage, page.CheckBox_is_use_power, page.ComboBox_power_day):
                    self.assertTrue(control.isVisible())
                    self.assertLess(control.geometry().right(), area.viewport().width())
                    self.assertLess(control.geometry().bottom(), area.widget().height())
                    page.workspace_scroll.ensureWidgetVisible(control, 0, 0)
                    bounds = QRect(control.mapTo(viewport, QPoint(0, 0)), control.size())
                    self.assertTrue(viewport.rect().contains(bounds))
                for item in labels:
                    if item.wordWrap():
                        self.assertGreaterEqual(item.height(), item.heightForWidth(item.width()))
                self.assertLess(page.banner.mode_switch.geometry().right(), page.PushButton_start.x())
                self.assertLess(page.agreement.geometry().right(), page.width())

    def test_bulk_tasks_and_shop_sections_remain_independent(self):
        page = self.page()
        page.PushButton_select_all.click()
        self.assertTrue(all(task.check.isChecked() for task in page.rows))
        self.assertEqual(ShoppingModule.collect_item(), [])
        self.assertFalse(config.CheckBox_is_use_chip.value or config.CheckBox_is_use_power.value)
        self.assertFalse(config.CheckBox_redeem_code.value or config.CheckBox_open_game_directly.value)
        self.assertEqual(page.ComboBox_power_usage.currentIndex(), -1)
        page.rows[2].click()
        QTest.mouseClick(page.CheckBox_buy_6, Qt.LeftButton)
        self.assertTrue(config.CheckBox_buy_6.value)
        page.shop_tabs.button(1).click()
        page.shop_all.click()
        self.assertEqual(len(ShoppingModule.collect_item()), 4)
        page.shop_tabs.button(2).click()
        page.item_person_2.click()
        page.PushButton_no_select.click()
        self.assertFalse(any(task.check.isChecked() for task in page.rows))
        self.assertEqual(len(ShoppingModule.collect_item()), 5)
        page.shop_none.click()
        self.assertEqual(len(ShoppingModule.collect_item()), 4)
        self.assertTrue(page.item_weapon_1.isChecked())
        page.shop_tabs.button(1).click()
        page.shop_none.click()
        self.assertEqual(list(ShoppingModule.collect_item()), ["新手战斗记录"])
        self.assertFalse(page.CheckBox_shop_3.isChecked())

    def test_small_and_wide_layout_handles_scroll_and_short_filter(self):
        page = self.page()
        for width, height in [(783, 569), (860, 619), (1293, 671), (1293, 686), (1117, 751), (1463, 767), (1830, 998), (783, 569)]:
            with self.subTest(width=width):
                page.resize(width, height)
                self.app.processEvents()
                self.app.processEvents()
                picker = page.picker
                self.assertGreaterEqual(picker.scroll.viewport().height(), 130)
                self.assertEqual(page.task_scroll.verticalScrollBar().maximum(), 0)
                self.assertGreaterEqual(picker.columns, 2)
                self.assertLessEqual(picker.columns, 6)
                self.assertLessEqual(picker.slots[-1].geometry().right(), picker.width())
                self.assertGreaterEqual(picker.tiles["朝翼"].width(), 135)
                self.assertLessEqual(picker.scroll.widget().width(), picker.scroll.viewport().width())
                picker.search.setText("朝翼")
                self.app.processEvents()
                self.assertTrue(picker.tiles["朝翼"].isVisible())
                self.assertFalse(picker.tiles["夜天光"].isVisible())
                self.assertEqual(picker.scroll.verticalScrollBar().value(), 0)
                picker.search.clear()

    def test_log_progress_and_navigation_are_independent(self):
        page = self.page()
        log = page.textBrowser_log
        log.insertHtml('<span style="color: green;">12:35:45 - INFO - 条件 &lt;就绪&gt;</span><br/>')
        self.assertFalse(page.log_toggle.isChecked())
        self.assertIn("条件 <就绪>", page.log_toggle.message)
        log.insertHtml('<span style="color: red;">12:35:46 - ERROR - 测试中断</span><br/>')
        self.assertTrue(log.isVisible())
        self.assertIn("测试中断", log.toPlainText())
        self.assertIn("条件 <就绪>", log.toPlainText())
        self.assertIn("background-color:", log.toHtml())
        self.assertIn("&lt;就绪&gt;", log.toHtml())
        log.refresh_colors()
        self.assertEqual(log.toPlainText().count("测试中断"), 1)
        page.close_log.click()
        self.assertTrue(page.picker.isVisible())
        page.CheckBox_reward_7.click()
        page.start_thread = home.StartThread([("任务奖励", home.GetRewardModule)])
        page.set_running(True)
        self.assertFalse(page.SimpleCardWidget_2.isEnabled())
        self.assertEqual(page.PushButton_start.shortcut().toString(), "F1")
        page.report_progress("任务奖励", "执行中")
        self.assertIn("1 / 1", page.banner.state.text())
        self.assertEqual(page.rows[6].result, "执行中")
        page.on_start_button_click()
        self.assertFalse(page.PushButton_start.isEnabled())
        page.finish_daily()
        self.assertEqual(page.rows[6].result, "已停止")
        self.assertTrue(page.PushButton_start.isEnabled())

    def test_ultrashort_desktop_preserves_controls_in_scrollable_workspace(self):
        page = self.page()
        for width, height in ((777, 383), (887, 443), (704, 401), (783, 569)):
            with self.subTest(width=width, height=height):
                page.resize(width, height)
                page.set_current_index(4)
                QTest.qWait(16)
                self.assertGreaterEqual(page.picker.scroll.viewport().height(), 118)
                self.assertLess(page.picker.scroll.geometry().bottom(), page.CheckBox_is_use_chip.y())
                self.assertEqual(page.workspace_scroll.verticalScrollBar().maximum() > 0, height < 569)
                page.set_current_index(2)
                QTest.qWait(16)
                self.assertGreaterEqual(page.shop_scroll.viewport().height(), 100)
                self.assertTrue(page.PushButton_start.isVisible())
                self.assertLess(page.agreement.geometry().bottom(), page.height())

    def test_directory_picked_via_browse_or_restored_when_save_fails(self):
        page = self.page()
        page.CheckBox_entry_1.click()
        page.CheckBox_open_game_directly.click()
        self.assertTrue(page.LineEdit_game_directory.isReadOnly())
        QTest.keyClicks(page.LineEdit_game_directory, "D:/unsaved")
        self.assertFalse(page.LineEdit_game_directory.text())
        with patch.object(home.QFileDialog, "getExistingDirectory", side_effect=["D:/first", "D:/second"]):
            page.on_select_directory_click()
            self.assertEqual(config.LineEdit_game_directory.value, "D:/first")
            self.assertEqual(page.LineEdit_game_directory.text(), "D:/first")
            self.save.side_effect = PermissionError
            with patch.object(home.InfoBar, "error"):
                page.on_select_directory_click()
            self.assertEqual(config.LineEdit_game_directory.value, "D:/first")
            self.assertEqual(page.LineEdit_game_directory.text(), "D:/first")

    def test_login_channel_and_clear_code_confirmation(self):
        page = self.page()
        page.CheckBox_entry_1.click()
        page.server.setCurrentIndex(0)
        self.assertIn("选择游戏渠道", page.banner.state.text())
        page.server.setCurrentIndex(3)
        self.assertNotIn("选择游戏渠道", page.banner.state.text())
        self.assertEqual(config.server_interface.value, 2)
        config.server_interface.value = 1
        self.assertEqual(page.server.currentIndex(), 2)
        page.CheckBox_open_game_directly.click()
        self.assertTrue(page.LineEdit_game_directory.isEnabled())
        self.assertTrue(page.PushButton_select_directory.isEnabled())
        config.import_codes.value = ["fake"]
        config.used_codes.value = ["other"]
        with patch.object(home, "MessageBox") as dialog:
            dialog.return_value.exec.return_value = False
            page.on_reset_codes_click()
            self.assertEqual(config.import_codes.value, ["fake"])
            self.assertEqual(config.used_codes.value, ["other"])
            dialog.return_value.exec.return_value = True
            page.on_reset_codes_click()
            self.assertFalse(config.import_codes.value or config.used_codes.value)

    def test_known_codes_are_unique_and_exact_when_used_for_combat(self):
        self.assertEqual(ordered_codes(None), ())
        self.assertEqual(playable_codes({"LineEdit_c2": "肴", "LineEdit_c3": "朝翼"}), ("朝翼",))
        for item in OPERATIVES:
            labels = exact_labels(item.code)
            self.assertIn(item.code, labels)
            self.assertIn(f"{item.name}-{item.code}", labels)
            self.assertNotIn(item.name, labels)
        self.assertEqual(exact_labels("翼"), ())
        self.assertIn("不予显示", exact_labels("[不予显示]"))
        auto = Mock()
        auto.take_screenshot.return_value = object()
        auto.find_element.return_value = ((1, 2), (3, 4))
        auto.read_text_from_crop.return_value = [("0/12", 1)]
        person = PersonModule(auto, self.log)
        self.assertIsNone(person.find_person_and_quick_fight("翼"))
        auto.take_screenshot.assert_not_called()
        self.assertIsNone(person.find_person_and_quick_fight("朝翼"))
        self.assertIs(auto.find_element.call_args.kwargs["include"], False)
        self.assertIn("凯茜娅-朝翼", auto.find_element.call_args.args[0])
        auto.click_element_with_pos.assert_not_called()
