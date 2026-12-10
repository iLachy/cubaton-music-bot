import unittest
from unittest.mock import patch

import bot


class DeezerExclusiveDetectorTests(unittest.TestCase):
    def test_migration_keeps_current_year_deezer_releases_as_candidates(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 1, "title": "Single nuevo", "release_date": "2026-04-01", "record_type": "single"},
            {"id": 2, "title": "Álbum antiguo", "release_date": "2025-04-01", "record_type": "album"},
            {"id": 3, "title": "Fecha desconocida", "release_date": "", "record_type": "single"},
        ]
        track = {
            "id": "deezer:101",
            "titulo": "Tema nuevo",
            "artistas": "Artista",
            "artista_monitorizado": "Artista",
            "anio": "2026",
            "tipo": "Single",
            "fuente": "deezer",
        }
        history = {"base:deezer:123", "deezer:album:1"}

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(artist, history)

        self.assertEqual([item["id"] for item in candidates], ["deezer:101"])
        self.assertIn("deezer:album:2", history)
        self.assertNotIn("deezer:album:3", history)
        self.assertIn("base:deezer:123", history)
        fetch_tracks.assert_called_once()

    def test_explicit_baseline_records_existing_deezer_track_identities(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 1, "title": "Single actual", "release_date": "2026-04-01", "record_type": "single"},
            {"id": 2, "title": "Single antiguo", "release_date": "2024-04-01", "record_type": "single"},
        ]
        track = {
            "id": "deezer:101",
            "titulo": "Tema",
            "artistas": "Artista",
            "artista_monitorizado": "Artista",
        }
        history = set()

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(
                artist,
                history,
                crear_base=True,
            )

        self.assertEqual(candidates, [])
        self.assertIn("deezer:album:1", history)
        self.assertIn("deezer:album:2", history)
        self.assertIn("deezer:101", history)
        self.assertIn("base:deezer:123", history)
        self.assertEqual(fetch_tracks.call_count, 2)

    def test_missing_deezer_id_does_not_fall_back_to_ytmusic(self):
        with patch.object(bot, "_albumes_deezer") as fetch:
            self.assertEqual(
                bot.buscar_lanzamientos_deezer({"nombre": "Dj Honda"}, set()),
                [],
            )
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
