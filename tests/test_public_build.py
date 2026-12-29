"""公开版依赖、链接与默认资源回归。所有外部启动由替身接管。"""

import os
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from app.common.config import config
from app.common.operatives import OPERATIVES
from app.common.setting import (
    AGREEMENT_URL,
    ISSUES_URL,
    RELEASES_URL,
    REPO_URL,
    UPSTREAM_URL,
)
from app.modules.fishing.key_match import match_key
from app.modules.ocr.ocr import OCR
from app.modules.onnxocr.predict_base import PredictBase
from app.repackage.link_card import LinkCard
from app.repackage.samplecardview import SampleCard_URL
from app.ui import operative_portraits
from app.view.main_window import MainWindow


class PublicBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["test-public"])

    def test_navigation_uses_maintenance_site_and_distinguishes_upstream(self):
        self.assertEqual(REPO_URL, "https://github.com/Kaga33/Snowbreak-SAA")
        self.assertEqual(ISSUES_URL, REPO_URL + "/issues")
        self.assertEqual(RELEASES_URL, REPO_URL + "/releases/latest")
        self.assertEqual(UPSTREAM_URL, "https://github.com/LaoZhuJackson/SnowbreakAutoAssistant")
        with patch.object(config, "save"), patch("app.view.main_window.setThemeColor"), \
                patch("app.view.setting_interface.QDesktopServices") as desktop:
            window = MainWindow(self_check=True)
            try:
                display = window.displayInterface
                urls = {card.url.toString() for card in display.findChildren(LinkCard)}
                self.assertEqual(urls, {REPO_URL, ISSUES_URL, AGREEMENT_URL})
                self.assertEqual(display.findChild(SampleCard_URL).url.toString(), RELEASES_URL)
                self.assertFalse(display.banner.grab().isNull())
                settings = window.settingInterface
                desktop.openUrl.assert_not_called()
                for card, url in ((settings.aboutCard, REPO_URL), (settings.upstreamCard, UPSTREAM_URL),
                                  (settings.agreementCard, AGREEMENT_URL), (settings.feedbackCard, ISSUES_URL)):
                    desktop.openUrl.reset_mock()
                    card.clicked.emit()
                    desktop.openUrl.assert_called_once()
                    self.assertEqual(desktop.openUrl.call_args.args[0].toString(), url)
                self.assertIsNone(window.homeInterface.start_thread)
            finally:
                window.close()
                self.app.processEvents()

    def test_all_avatars_render_without_local_art(self):
        render = operative_portraits._render
        render.cache_clear()
        self.addCleanup(render.cache_clear)
        with patch.object(operative_portraits, "portrait_image", return_value=None):
            self.assertEqual(len(OPERATIVES), 54)
            for item in OPERATIVES:
                with self.subTest(code=item.code):
                    image = render(item, 42)
                    self.assertFalse(image.isNull())
                    self.assertEqual(image.width(), 42)
                    self.assertGreater(image.pixelColor(21, 21).alpha(), 0)

    def test_keyboard_match_ignores_case_without_guessing_empty_text(self):
        keys = ["shift", "space", "ctrl"]
        self.assertEqual(match_key("  Ctrl! ", keys), ("ctrl", 100))
        self.assertEqual(match_key("ShifT", keys), ("shift", 100))
        self.assertEqual(match_key("Spac", keys)[0], "space")
        for value in (None, "", "  ", "?!"):
            self.assertIsNone(match_key(value, keys))
        self.assertIsNone(match_key("Ctrl", []))

    def test_ocr_uses_available_providers_only(self):
        cpu = "CPUExecutionProvider"
        gpu = "DmlExecutionProvider"
        with patch("onnxruntime.get_available_providers") as available, \
                patch("onnxruntime.InferenceSession") as create:
            for providers, request, expect in (([cpu], True, [cpu]), ([gpu, cpu], False, [cpu]),
                                               ([gpu, cpu], True, [gpu, cpu])):
                available.return_value = providers
                create.reset_mock()
                PredictBase().get_onnx_session("sample", request)
                create.assert_called_once_with("sample", None, providers=expect)

    def test_cpu_build_handles_saved_acceleration_preference(self):
        with patch("onnxruntime.get_available_providers", return_value=["CPUExecutionProvider"]), \
                patch.object(sys.modules[OCR.__module__], "config") as settings, \
                patch.object(sys.modules[OCR.__module__], "ONNXPaddleOcr") as create:
            settings.ocr_use_gpu.value = True
            settings.cpu_support_avx2.value = False
            with self.assertRaisesRegex(RuntimeError, "AVX2"):
                OCR(Mock()).instance_ocr()
            create.assert_not_called()
            settings.cpu_support_avx2.value = True
            OCR(Mock()).instance_ocr()
            create.assert_called_once_with(use_angle_cls=True, use_gpu=False)
