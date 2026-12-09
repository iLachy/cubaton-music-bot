import unittest
from datetime import date

from release_year_policy import evaluar_lanzamiento


class ReleaseYearPolicyTests(unittest.TestCase):
    def test_current_year_single_is_included(self):
        result = evaluar_lanzamiento(
            {"type": "Single", "release_date": "2026-04-12"}, current_year=2026
        )
        self.assertEqual(result["decision"], "incluir")
        self.assertFalse(result["incluir_tracklist_completo"])

    def test_new_album_keeps_old_and_new_tracks_in_full_tracklist(self):
        album = {
            "type": "Album",
            "release_date": "2026-11-30",
            "tracks": [
                {"title": "Tema antiguo", "release_date": "2023-02-01"},
                {"title": "Tema nuevo", "release_date": "2026-11-30"},
            ],
        }
        result = evaluar_lanzamiento(album, current_year=2026)
        self.assertEqual(result["decision"], "incluir")
        self.assertTrue(result["incluir_tracklist_completo"])
        self.assertEqual(len(album["tracks"]), 2)

    def test_old_album_is_excluded_even_if_track_metadata_looks_new(self):
        result = evaluar_lanzamiento(
            {
                "type": "Album",
                "release_date": "2024-08-01",
                "tracks": [{"title": "Pista", "release_date": "2026-01-01"}],
            },
            current_year=2026,
        )
        self.assertEqual(result["decision"], "excluir")

    def test_old_standalone_release_is_excluded(self):
        result = evaluar_lanzamiento(
            {"type": "Single", "year": "2025"}, current_year=2026
        )
        self.assertEqual(result["decision"], "excluir")

    def test_unknown_date_requires_manual_review(self):
        result = evaluar_lanzamiento({"type": "Album"}, current_year=2026)
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "fecha_desconocida_o_invalida")

    def test_malformed_date_requires_manual_review(self):
        result = evaluar_lanzamiento(
            {"type": "Album", "release_date": "2026-99-45"}, current_year=2026
        )
        self.assertEqual(result["decision"], "revision_manual")

    def test_future_date_requires_manual_review(self):
        result = evaluar_lanzamiento(
            {"type": "Single", "release_date": "2027-01-01"}, current_year=2026
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "fecha_futura")

    def test_year_rollover_is_dynamic_and_testable(self):
        self.assertEqual(
            evaluar_lanzamiento(
                {"type": "Album", "year": "2026"}, current_year=2026
            )["decision"],
            "incluir",
        )
        self.assertEqual(
            evaluar_lanzamiento(
                {"type": "Album", "year": "2026"}, current_year=2027
            )["decision"],
            "excluir",
        )

    def test_date_object_is_supported(self):
        result = evaluar_lanzamiento(
            {"type": "EP", "release_date": date(2026, 5, 2)}, current_year=2026
        )
        self.assertEqual(result["decision"], "incluir")
        self.assertTrue(result["incluir_tracklist_completo"])


if __name__ == "__main__":
    unittest.main()
