import unittest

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


if __name__ == "__main__":
    unittest.main()
