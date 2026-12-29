import os
import sys
from pathlib import Path


def main():
    # 快捷方式的起始目录可能不同。始终使用当前维护版自己的配置、帮助与模型文件。
    root = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    os.chdir(root)
    if "--check-window" in sys.argv:
        # 只读检查在创建主窗口前结束，即使启用了自动运行也不进入日常任务。
        from app.modules.automation.window_check import probe_channel
        return probe_channel(sys.argv[1:]).exit_code
    if "--check-task-tabs" in sys.argv:
        # 与只读取帧的 --check-window 分开。只能单独打开，忽略日常自动启动设置。
        if sys.argv[1:] != ["--check-task-tabs"]:
            return 68
        from app.view.task_tab_check import run_tab_dialog
        return run_tab_dialog()
    self_check = "--self-check" in sys.argv
    if self_check:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"

    from PyQt5.QtCore import Qt, QTranslator
    from PyQt5.QtWidgets import QApplication
    from qfluentwidgets import FluentTranslator

    from app.common.config import config
    from app.ui.portrait_pack import check_portraits, warm_portraits
    from app.view.main_window import MainWindow

    if config.dpiScale.value != "Auto":
        os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "0"
        os.environ["QT_SCALE_FACTOR"] = str(config.dpiScale.value)
    else:
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings)
    app = QApplication(sys.argv)
    locale = config.language.value.value
    translator = FluentTranslator(locale)
    gallery_translator = QTranslator()
    gallery_translator.load(locale, "app", ".", ":/app/resource/i18n")
    app.installTranslator(translator)
    app.installTranslator(gallery_translator)

    if not self_check:
        warm_portraits()
    window = MainWindow(self_check=self_check)
    window.show()
    if self_check:
        # 只验证随包资源及 OCR，绝不启动任务、查找游戏、发送输入或使用网络。
        from win11toast import notify

        from app.common.operatives import BY_CODE
        from app.modules.ocr import ocr

        try:
            app.processEvents()
            result = ocr.run("app/resource/images/start_game/age.png") or []
            home = window.homeInterface
            ready = (home.start_thread is None and home.pending_report is None and callable(notify)
                     and home.banner.mode_group.checkedId() == int(home.collect_only)
                     and home.report_view.report is None
                     and home.CheckBox_mail.isChecked() == config.CheckBox_mail.value
                     and home.CheckBox_station_zero.isChecked() == config.CheckBox_station_zero.value
                     and home.shop_budget.value() == config.shop_budget.value
                     and home.shop_unlimited.isChecked() == config.shop_unlimited.value
                     and home.picker.order.currentIndex() == config.character_order.value
                     and not home.window_probe.running and home.check_window.isEnabled()
                     and check_portraits()
                     and not home.picker.tiles["朝翼"].grab().isNull()
                     and set(home.picker.tiles) == set(BY_CODE)
                     and "朝翼" in BY_CODE
                     and len(home.picker.slots) == 4
                     and window.tableInterface.TableWidget_ocr_table.rowCount() > 0
                     and not window.windowIcon().isNull()
                     and not window.helpInterface.TextEdit_markdown.document().isEmpty()
                     and any(item[0] == "16+" for item in result))
            return 0 if ready else 1
        finally:
            window.close()
            app.processEvents()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
