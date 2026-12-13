import subprocess
import sys
import unittest
from pathlib import Path

from fpsms_scheduler import next_interval_timestamp, publication_enabled


class FpsmsSchedulerTests(unittest.TestCase):
    def test_returns_next_quarter_hour(self):
        self.assertEqual(next_interval_timestamp(0), 900)
        self.assertEqual(next_interval_timestamp(901), 1800)
        self.assertEqual(next_interval_timestamp(3599), 3600)

    def test_exact_boundary_advances_to_following_boundary(self):
        self.assertEqual(next_interval_timestamp(900), 1800)

    def test_custom_interval(self):
        self.assertEqual(next_interval_timestamp(61, 60), 120)

    def test_invalid_interval(self):
        with self.assertRaises(ValueError):
            next_interval_timestamp(100, 0)

    def test_publication_is_disabled_unless_explicitly_enabled(self):
        for value in (None, "", "false", "0", "no", "off"):
            self.assertFalse(publication_enabled(value))

    def test_publication_accepts_explicit_true_values(self):
        for value in ("true", "TRUE", "1", "yes", "on"):
            self.assertTrue(publication_enabled(value))

    def test_state_utility_scripts_start_from_repository_root(self):
        root = Path(__file__).resolve().parents[1]
        for script in (
            "scripts/migrate_state_to_sqlite.py",
            "scripts/backup_sqlite_state.py",
            "scripts/export_sqlite_state.py",
        ):
            result = subprocess.run(
                [sys.executable, str(root / script), "--help"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
