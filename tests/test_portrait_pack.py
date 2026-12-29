"""使用临时色块图测试立绘取景、错图保护和缓存，不依赖本机安装的图包。"""

import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PyQt5.QtCore import QRect, QThreadPool
from PyQt5.QtGui import QColor, QImage, QPainter

from app.common.operatives import BY_CODE, OPERATIVES, Operative
from app.ui import portrait_pack as pack
from app.ui.operative_portraits import _render


class PortraitPackTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "角色素材 1"
        directory = patch.object(pack, "PORTRAIT_DIR", self.folder)
        directory.start()
        self.addCleanup(directory.stop)
        frames = patch.dict(pack.FRAMES)
        frames.start()
        self.addCleanup(frames.stop)
        for cache in (pack.portrait_image, _render):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def picture(self, code, size=(450, 800), color="#46c6a7"):
        """在该套装甲的眼部放一个小色块，整图居中或误读另一套时不会命中。"""
        self.folder.mkdir(exist_ok=True)
        dest = self.folder / f"{code}.png"
        frame = pack.FRAMES[code]
        image = QImage(*size, QImage.Format_RGB32)
        image.fill(QColor("#303951"))
        ratio = image.width() / 216
        marker = QRect(round((frame.x - 14) * ratio), round((frame.y - 14) * ratio),
                       round(28 * ratio), round(28 * ratio))
        painter = QPainter(image)
        painter.fillRect(marker, QColor(color))
        painter.end()
        self.assertTrue(image.save(str(dest)))
        pack.FRAMES[code] = frame._replace(digest=sha256(dest.read_bytes()).hexdigest())
        return dest

    def test_all_frames_have_a_unique_source_and_valid_viewport(self):
        self.assertEqual(set(pack.FRAMES), set(BY_CODE))
        self.assertEqual(len({frame.digest for frame in pack.FRAMES.values()}), len(BY_CODE))
        for code, frame in pack.FRAMES.items():
            with self.subTest(code=code):
                self.assertRegex(frame.digest, r"^[0-9a-f]{64}$")
                self.assertGreater(frame.side, 0)
                self.assertGreaterEqual(frame.x - frame.side / 2, 0)
                self.assertLessEqual(frame.x + frame.side / 2, 216)
                self.assertGreaterEqual(round(frame.y - .53 * frame.side), 0)
                self.assertLessEqual(round(frame.y + .47 * frame.side), 384)

    def test_pack_is_optional_and_partial_pack_falls_back_per_armor(self):
        self.assertTrue(pack.check_portraits())
        self.picture("蓝闪")
        self.assertFalse(pack.check_portraits())
        self.assertIsNone(pack.portrait_image(BY_CODE["朝翼"]))
        self.assertEqual(_render(BY_CODE["蓝闪"], 48).pixelColor(24, 24).name(), "#46c6a7")
        with patch("app.ui.operative_portraits.portrait_image", return_value=None):
            fallback = _render(BY_CODE["朝翼"], 48)
        _render.cache_clear()
        self.assertEqual(_render(BY_CODE["朝翼"], 48), fallback)

    def test_portrait_views_crop_at_eye_line_at_both_resolutions_and_square(self):
        for code, size in (("澄意", (450, 800)), ("[不予显示]", (1080, 1920)), ("双面", (201, 201))):
            with self.subTest(code=code):
                self.picture(code, size)
                item = BY_CODE[code]
                artwork = pack.portrait_image(item)
                self.assertEqual((artwork.width(), artwork.height()), (240, 240))
                self.assertEqual(artwork.pixelColor(120, 127).name(), "#46c6a7")
                self.assertEqual(artwork.pixelColor(120, 205).name(), "#303951")
                for pixels in (20, 26, 48, 72, 120):
                    tile = _render(item, pixels)
                    self.assertEqual(tile.pixelColor(pixels // 2, pixels // 2).name(), "#46c6a7")
                    self.assertEqual(tile.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(pack.portrait_image.cache_info().misses, 3)

    def test_swapped_corrupt_and_wrong_identity_never_show_another_portrait(self):
        one = self.picture("蓝闪")
        two = self.picture("朝翼", color="#e2bf7f")
        self.picture("狂诗").write_bytes(b"bad PNG")
        one.write_bytes(two.read_bytes())
        with patch.object(pack, "QImageReader", side_effect=AssertionError("不解码未核对内容")):
            self.assertIsNone(pack.portrait_image(BY_CODE["蓝闪"]))
            self.assertIsNone(pack.portrait_image(BY_CODE["狂诗"]))
            self.assertIsNone(pack.portrait_image(Operative("里芙", "朝翼", 5)))
            self.assertIsNone(pack.portrait_image(Operative("未知", "../朝翼", 0)))
        self.assertEqual(pack.portrait_image(BY_CODE["朝翼"]).pixelColor(120, 127).name(), "#e2bf7f")

    def test_wrong_dimensions_or_out_of_bounds_return_no_art(self):
        self.picture("辉夜", (400, 400))
        self.picture("蓝闪")
        pack.FRAMES["蓝闪"] = pack.FRAMES["蓝闪"]._replace(x=0)
        for code in ("辉夜", "蓝闪"):
            self.assertIsNone(pack.portrait_image(BY_CODE[code]))

    def test_worker_preloads_only_when_pack_installed_and_paint_reuses_it(self):
        pool = QThreadPool()
        with patch.object(pack.QThreadPool, "globalInstance", return_value=pool) as get_pool:
            pack.warm_portraits()
            get_pool.assert_not_called()
            self.picture("辉夜")
            pack.warm_portraits()
            self.assertTrue(pool.waitForDone(5000))
        stats = pack.portrait_image.cache_info()
        self.assertEqual(stats.currsize, len(OPERATIVES))
        self.assertEqual(_render(BY_CODE["辉夜"], 72).pixelColor(36, 36).name(), "#46c6a7")
        self.assertEqual(pack.portrait_image.cache_info().hits, stats.hits + 1)
