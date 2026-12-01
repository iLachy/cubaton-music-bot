import unittest

from baseline_preview import _clave_orden, seleccionar_ultima


class BaselinePreviewTests(unittest.TestCase):
    def test_prefers_newer_year(self):
        songs = [
            {"id": "old", "anio": "2025", "tipo": "Single", "_orden_origen": 0},
            {"id": "new", "anio": "2026", "tipo": "Album", "_orden_origen": 8},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "new")

    def test_prefers_single_when_year_is_equal(self):
        songs = [
            {"id": "album", "anio": "2026", "tipo": "Album", "_orden_origen": 0},
            {"id": "single", "anio": "2026", "tipo": "Single", "_orden_origen": 5},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "single")

    def test_prefers_earlier_catalog_position_when_year_and_type_match(self):
        songs = [
            {"id": "later", "anio": "2026", "tipo": "Single", "_orden_origen": 3},
            {"id": "newest", "anio": "2026", "tipo": "Single", "_orden_origen": 0},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "newest")

    def test_unknown_year_sorts_below_known_year(self):
        songs = [
            {"id": "unknown", "anio": "", "tipo": "Single", "_orden_origen": 0},
            {"id": "known", "anio": "2025", "tipo": "Album", "_orden_origen": 9},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "known")


if __name__ == "__main__":
    unittest.main()
