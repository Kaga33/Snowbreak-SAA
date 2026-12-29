"""Offline regressions for reward template matching. No desktop capture or input."""

import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from app.common.image_utils import ImageUtils


ROOT = Path(__file__).resolve().parents[1]
REWARD = str(ROOT / "app/resource/images/reward/execution.png")


class ImageMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Importing the application singleton normally probes the desktop and
        # can read the user's scale cache. Keep both outside the test.
        config = SimpleNamespace(saveScaleCache=SimpleNamespace(value=True))
        stubs = {
            "pyautogui": SimpleNamespace(size=lambda: (3840, 2160)),
            "app.common.config": SimpleNamespace(config=config),
        }
        with patch.dict(sys.modules, stubs), patch("os.path.exists", return_value=False):
            cls.matcher = runpy.run_path(str(ROOT / "app/common/matcher.py"))["matcher"]

    def setUp(self):
        self.matcher.scales.clear()

    def test_absent_reward_in_4k_crop(self):
        # At 53% the 4K reward crop is 101x99, exactly three rows taller
        # than the 101x96 execution template (OpenCV issue #26389).
        crop = np.full((188, 192, 3), 85, dtype=np.uint8)
        self.assertEqual(self.matcher.match(REWARD, crop), [])

    def test_opaque_rgba_reward_matches_at_last_row(self):
        template = cv2.imread(REWARD, cv2.IMREAD_UNCHANGED)
        self.assertIsNone(ImageUtils.get_template_mask(template))
        crop = cv2.copyMakeBorder(template[:, :, :3], 3, 0, 0, 0, cv2.BORDER_REPLICATE)
        self.matcher.scales[REWARD] = 1
        hits = self.matcher.match(REWARD, crop)
        self.assertEqual(hits[0][:4], (0, 3, 101, 96))
        self.assertGreater(hits[0][4], 0.99)

    def test_partial_alpha_preserves_only_real_candidates(self):
        rng = np.random.default_rng(42)
        template = rng.integers(0, 256, size=(16, 22), dtype=np.uint8)
        alpha = np.zeros_like(template)
        alpha[:, :8] = 255
        rgba = cv2.merge([template, template, template, alpha])
        mask = ImageUtils.get_template_mask(rgba)
        np.testing.assert_array_equal(mask, alpha)
        target = rng.integers(0, 256, size=(19, 22), dtype=np.uint8)
        target[3:, :8] = template[:, :8]
        for method in (cv2.TM_CCOEFF, cv2.TM_CCOEFF_NORMED):
            with self.subTest(method=method):
                result = ImageUtils.template_scores(target, template, method, mask)
                self.assertEqual(result.shape, (4, 1))
        scores, boxes = self.matcher.step(1, 22, 19, 22, 16, template, target, mask)
        self.assertEqual(boxes, [[0, 3, 22, 16]])
        self.assertGreater(scores[0], 0.99)


if __name__ == "__main__":
    unittest.main()
