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
        self.assertIn("deezer:baseline:album:1", history)
        self.assertIn("deezer:album:2", history)
        self.assertIn("deezer:101", history)
        self.assertIn("base:deezer:123", history)
        fetch_tracks.assert_called_once()

    def test_only_deezer_release_date_controls_year_eligibility(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {
                "id": 10,
                "title": "Fecha vieja aunque YTM diga 2026",
                "release_date": "2025-11-30",
                "year": "2026",
                "record_type": "single",
            },
            {
                "id": 11,
                "title": "Fecha actual aunque YTM diga 2025",
                "release_date": "2026-12-01",
                "year": "2025",
                "record_type": "single",
            },
        ]
        history = {"base:deezer:123"}
        track = {
            "id": "deezer:111",
            "titulo": "Tema actual",
            "artistas": "Artista",
            "artista_monitorizado": "Artista",
            "anio": "2026",
            "tipo": "Single",
            "fuente": "deezer",
        }

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(artist, history)

        self.assertEqual([song["id"] for song in candidates], ["deezer:111"])
        self.assertEqual(fetch_tracks.call_count, 1)
        self.assertIn("deezer:album:10", history)

    def test_artist_profile_track_id_wins_for_same_title_and_versions_remain(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 20, "title": "Single original", "release_date": "2026-04-01", "record_type": "single"},
            {"id": 21, "title": "Single duplicado", "release_date": "2026-04-02", "record_type": "single"},
            {"id": 22, "title": "Remix", "release_date": "2026-04-03", "record_type": "single"},
        ]
        first = {
            "id": "deezer:201", "titulo": "Tema", "artistas": "Artista",
            "artista_monitorizado": "Artista", "anio": "2026", "fuente": "deezer",
        }
        duplicate = {**first, "id": "deezer:202"}
        remix = {**first, "id": "deezer:203", "titulo": "Tema (Remix)"}
        history = {"base:deezer:123"}

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(
                bot,
                "_canciones_de_album_deezer",
                side_effect=[[first], [duplicate], [remix]],
            ),
        ):
            candidates = bot.buscar_lanzamientos_deezer(artist, history)

        self.assertEqual(
            [(song["id"], song["titulo"]) for song in candidates],
            [("deezer:201", "Tema"), ("deezer:203", "Tema (Remix)")],
        )

    def test_profile_first_id_remains_authoritative_when_already_in_history(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 30, "title": "Original", "release_date": "2026-05-01", "record_type": "single"},
            {"id": 31, "title": "Duplicado", "release_date": "2026-05-02", "record_type": "single"},
        ]
        first = {
            "id": "deezer:301", "titulo": "Tema", "artistas": "Artista",
            "artista_monitorizado": "Artista", "anio": "2026", "fuente": "deezer",
        }
        duplicate = {**first, "id": "deezer:302"}
        history = {"base:deezer:123", "deezer:301"}

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(
                bot,
                "_canciones_de_album_deezer",
                side_effect=[[first], [duplicate]],
            ) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(artist, history)

        self.assertEqual(candidates, [])
        self.assertEqual(fetch_tracks.call_count, 2)

    def test_profile_dedup_ignores_punctuation_but_preserves_versions(self):
        artist = {"nombre": "L Kimii", "deezer_id": "123"}
        albums = [
            {"id": 40, "title": "Cultura (Freestyle)", "release_date": "2026-07-03", "record_type": "single"},
            {"id": 41, "title": "Cultura freestyle", "release_date": "2026-07-03", "record_type": "single"},
            {"id": 42, "title": "Cultura freestyle Remix", "release_date": "2026-07-04", "record_type": "single"},
        ]
        first = {
            "id": "deezer:401", "titulo": "Cultura (Freestyle)", "artistas": "L Kimii, DJ Conds",
            "artista_monitorizado": "L Kimii", "anio": "2026", "fuente": "deezer",
        }
        punctuation_variant = {
            **first, "id": "deezer:402", "titulo": "Cultura freestyle", "artistas": "L Kimii",
        }
        remix = {**first, "id": "deezer:403", "titulo": "Cultura freestyle - Remix"}
        history = {"base:deezer:123"}

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(
                bot,
                "_canciones_de_album_deezer",
                side_effect=[[first], [punctuation_variant], [remix]],
            ),
        ):
            candidates = bot.buscar_lanzamientos_deezer(artist, history)

        self.assertEqual(
            [(song["id"], song["titulo"]) for song in candidates],
            [
                ("deezer:401", "Cultura (Freestyle)"),
                ("deezer:403", "Cultura freestyle - Remix"),
            ],
        )

    def test_missing_deezer_id_does_not_fall_back_to_ytmusic(self):
        with patch.object(bot, "_albumes_deezer") as fetch:
            self.assertEqual(
                bot.buscar_lanzamientos_deezer({"nombre": "Dj Honda"}, set()),
                [],
            )
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
