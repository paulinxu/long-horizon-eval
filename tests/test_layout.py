import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from recorder import layout


class LayoutTest(unittest.TestCase):
    def test_launch_time_in_shanghai_orders_runs_across_midnight(self):
        stamp = datetime.fromisoformat("2026-12-15T15:59:59+00:00")
        earlier = layout.run_name(stamp, "nightstand", "deepseek-flash")
        later = layout.run_name(stamp + timedelta(seconds=1), "chair", "model-v4.1")
        self.assertEqual(earlier, "2026-12-15_23-59-59_nightstand_deepseek-flash")
        self.assertEqual(later, "2026-12-16_00-00-00_chair_model-v4.1")
        self.assertLess(earlier, later)

    def test_repeated_launch_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            stamp = datetime.fromisoformat("2026-12-16T10:12:13+08:00")
            first = layout.create_run(root, stamp, "workshop/chair", "test:1")
            (first / "test").touch()
            second = layout.create_run(root, stamp, "workshop/chair", "test:1")
            self.assertEqual(first.name, "2026-12-16_10-12-13_workshop-chair_test-1")
            self.assertEqual(second.name, first.name + "_02")
            self.assertTrue((first / "test").exists())
            self.assertEqual(layout.archive_path(first), root / (first.name + ".zip"))

    def test_index_and_downloads_in_launch_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            runs = root / "runs"
            with patch.multiple(layout, OUTPUTS=root, RUNS=runs):
                stamp = datetime.fromisoformat("2026-12-16T00:00:00+08:00")
                second = layout.create_run(runs, stamp, "chair", "flash")
                first = layout.create_run(runs, stamp - timedelta(seconds=1), "lamp", "flash")
                (first / "README.md").touch()
                (second / "index.html").touch()
                archive = layout.archive_path(first)
                self.assertEqual(archive.parent, root / "archives")
                archive.parent.mkdir()
                archive.touch()
                layout.update_index(second)
                index = (root / "index.md").read_text()
                self.assertLess(index.index(first.name), index.index(second.name))
                self.assertIn(f"archives/{first.name}.zip", index)
                self.assertIn(f"runs/{second.name}/index.html", index)
                self.assertNotIn(f"archives/{second.name}.zip", index)
