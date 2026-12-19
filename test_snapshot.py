"""Ensure the offline dashboard screenshot is a real, nonblank PNG."""

import tempfile
import unittest
from pathlib import Path

import cv2

from main import write_dashboard_snapshot


class DashboardSnapshotTests(unittest.TestCase):
    def test_saves_nonblank_dashboard_png(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as temporary_directory:
            output = Path(temporary_directory) / "preview.png"
            write_dashboard_snapshot(output)
            image = cv2.imread(str(output))
            self.assertIsNotNone(image)
            self.assertEqual(image.shape, (900, 1440, 3))
            self.assertGreater(float(image.var()), 0.0)


if __name__ == "__main__":
    unittest.main()
