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
        history = set()
        processed_albums = set()

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(
                artist, history, albumes_procesados=processed_albums
            )

        self.assertEqual([item["id"] for item in candidates], ["deezer:101"])
        self.assertEqual(history, set())
        self.assertEqual(processed_albums, set())
        self.assertEqual(candidates[0]["_deezer_album_id"], "1")
        self.assertEqual(candidates[0]["_deezer_album_track_ids"], ["deezer:101"])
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
        processed_albums = set()

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(
                artist,
                history,
                crear_base=True,
                albumes_procesados=processed_albums,
            )

        self.assertEqual(candidates, [])
        self.assertEqual(history, {"deezer:101"})
        self.assertEqual(processed_albums, {"123:1"})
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
        history = set()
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
        self.assertEqual(history, set())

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
        history = set()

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
        history = {"deezer:301"}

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
        history = set()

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

    def test_processed_album_is_skipped_after_all_its_tracks_are_registered(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 50, "title": "Single ya procesado", "release_date": "2026-08-01", "record_type": "single"},
        ]
        track = {
            "id": "deezer:501", "titulo": "Tema", "artistas": "Artista",
            "artista_monitorizado": "Artista", "anio": "2026", "fuente": "deezer",
        }
        history = {"deezer:501"}
        processed_albums = set()

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer", return_value=[track]) as fetch_tracks,
        ):
            candidates = bot.buscar_lanzamientos_deezer(
                artist, history, albumes_procesados=processed_albums
            )

        self.assertEqual(candidates, [])
        self.assertEqual(processed_albums, {"123:50"})
        fetch_tracks.assert_called_once()

        with (
            patch.object(bot, "_albumes_deezer", return_value=albums),
            patch.object(bot, "_canciones_de_album_deezer") as fetch_tracks_again,
        ):
            self.assertEqual(
                bot.buscar_lanzamientos_deezer(
                    artist, history, albumes_procesados=processed_albums
                ),
                [],
            )
        fetch_tracks_again.assert_not_called()

    def test_incomplete_resume_requires_current_year_deezer_date(self):
        self.assertTrue(bot._es_lanzamiento_deezer_del_anio({
            "fuente": "deezer",
            "fecha_lanzamiento_deezer": "2026-12-01",
        }, 2026))
        self.assertFalse(bot._es_lanzamiento_deezer_del_anio({
            "fuente": "deezer",
            "fecha_lanzamiento_deezer": "2025-12-01",
        }, 2026))
        self.assertFalse(bot._es_lanzamiento_deezer_del_anio({
            "fuente": "ytmusic",
            "fecha_lanzamiento_deezer": "2026-12-01",
        }, 2026))
        self.assertFalse(bot._es_lanzamiento_deezer_del_anio({
            "fuente": "deezer",
            "fecha_lanzamiento_deezer": "",
        }, 2026))

    def test_missing_deezer_id_does_not_fall_back_to_ytmusic(self):
        with patch.object(bot, "_albumes_deezer") as fetch:
            self.assertEqual(
                bot.buscar_lanzamientos_deezer({"nombre": "Dj Honda"}, set()),
                [],
            )
        fetch.assert_not_called()

    def test_deezer_detail_cache_reuses_successful_track_and_album_responses(self):
        from unittest.mock import Mock

        payload = {"id": 900, "title": "Tema"}
        response = Mock(status_code=200)
        response.json.return_value = payload
        cache = bot.DeezerResponseCache()

        with (
            patch.object(bot.requests, "get", return_value=response) as request,
            patch.object(bot.time, "sleep"),
        ):
            first = bot._deezer_get("/track/900", cache=cache)
            second = bot._deezer_get("/track/900", cache=cache)
            album = bot._deezer_get("/album/900", cache=cache)

        self.assertEqual(first, payload)
        self.assertIs(first, second)
        self.assertEqual(album, payload)
        self.assertEqual(request.call_count, 2)
        self.assertEqual(cache.hits, 1)
        self.assertEqual(len(cache), 2)

    def test_deezer_cache_does_not_reuse_search_or_artist_catalog_responses(self):
        from unittest.mock import Mock

        response = Mock(status_code=200)
        response.json.return_value = {"data": []}
        cache = bot.DeezerResponseCache()

        with (
            patch.object(bot.requests, "get", return_value=response) as request,
            patch.object(bot.time, "sleep"),
        ):
            bot._deezer_get("/artist/123/albums", cache=cache)
            bot._deezer_get("/artist/123/albums", cache=cache)

        self.assertEqual(request.call_count, 2)
        self.assertEqual(cache.hits, 0)
        self.assertEqual(len(cache), 0)

    def test_shared_cache_rechecks_track_contributors_for_each_monitored_artist(self):
        from unittest.mock import Mock

        album_detail = {
            "id": 900,
            "title": "EP colaborativo",
            "record_type": "ep",
            "release_date": "2026-12-01",
            "tracks": {"data": [{
                "id": 901,
                "title": "Colaboración",
                "artist": {"id": 123, "name": "Artista Uno"},
                "duration": 180,
                "link": "https://www.deezer.com/track/901",
            }]},
        }
        track_detail = {
            "id": 901,
            "title": "Colaboración",
            "contributors": [
                {"id": 123, "name": "Artista Uno", "role": "Main"},
                {"id": 456, "name": "Artista Dos", "role": "Main"},
            ],
            "duration": 180,
            "link": "https://www.deezer.com/track/901",
        }
        album_response = Mock(status_code=200)
        album_response.json.return_value = album_detail
        track_response = Mock(status_code=200)
        track_response.json.return_value = track_detail
        cache = bot.DeezerResponseCache()

        with (
            patch.object(
                bot.requests, "get",
                side_effect=[album_response, track_response],
            ) as request,
            patch.object(bot.time, "sleep"),
        ):
            first = bot._canciones_de_album_deezer(
                "Artista Uno", "123", "900",
                {"id": 900, "release_date": "2026-12-01"},
                set(), api_cache=cache,
            )
            second = bot._canciones_de_album_deezer(
                "Artista Dos", "456", "900",
                {"id": 900, "release_date": "2026-12-01"},
                set(), api_cache=cache,
            )

        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 1)
        self.assertEqual(first[0]["artista_monitorizado"], "Artista Uno")
        self.assertEqual(second[0]["artista_monitorizado"], "Artista Dos")
        self.assertEqual(first[0]["id"], second[0]["id"])
        self.assertEqual(request.call_count, 2)
        self.assertEqual(cache.hits, 2)


if __name__ == "__main__":
    unittest.main()
