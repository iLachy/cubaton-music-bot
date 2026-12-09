import unittest
from unittest.mock import Mock

import bot
from release_candidate_policy import evaluar_candidato, evaluar_lanzamiento
from source_integration_preview import comparar_catalogos


class MockDiscoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.artist = {
            "nombre": "Artista Sintético",
            "channel_id": "UC_TEST",
        }

    @staticmethod
    def artist_response(channel="UC_TEST"):
        return {
            "singles": {
                "browseId": channel,
                "params": f"SINGLES_{channel}",
                "results": [{"title": "Lanzamiento", "browseId": "MPREb_RELEASE"}],
            },
            "albums": {"results": []},
        }

    @staticmethod
    def track(video_id, title, artist="Artista Sintético", year=None):
        result = {
            "videoId": video_id,
            "title": title,
            "artists": [{"name": artist}],
        }
        if year is not None:
            result["year"] = str(year)
        return result

    @staticmethod
    def album(title, year, tracks, release_type="Album"):
        return {
            "title": title,
            "type": release_type,
            "year": str(year) if year is not None else "",
            "tracks": tracks,
        }

    def make_client(self, release_lists, albums, channels=None):
        client = Mock()
        channels = channels or ["UC_TEST"]
        client.get_artist.side_effect = [
            self.artist_response(channel) for channel in channels
        ]
        client.get_artist_albums.side_effect = release_lists
        client.get_album.side_effect = albums
        return client

    def test_new_album_keeps_older_tracks_under_album_release_year(self):
        client = self.make_client(
            [[{"title": "Disco 2026", "browseId": "MPREb_2026",
               "type": "Album", "year": "2026"}]],
            [self.album("Disco 2026", 2026, [
                self.track("v-old", "Tema antiguo", year=2022),
                self.track("v-new", "Tema nuevo", year=2026),
            ])],
        )

        songs = bot.obtener_lanzamientos_artista(client, self.artist)

        self.assertEqual([s["id"] for s in songs], ["video:v-old", "video:v-new"])
        self.assertEqual({s["anio"] for s in songs}, {"2026"})
        self.assertTrue(all(
            evaluar_lanzamiento({"type": s["tipo"], "year": s["anio"]},
                                current_year=2026)["decision"] == "incluir"
            for s in songs
        ))

    def test_same_video_from_two_channels_is_emitted_once(self):
        artist = {
            "nombre": "Artista Sintético",
            "channel_ids": ["UC_ONE", "UC_TWO"],
        }
        releases = [
            [{"title": "Single", "browseId": "MPREb_ONE", "type": "Single"}],
            [{"title": "Single", "browseId": "MPREb_TWO", "type": "Single"}],
        ]
        albums = [
            self.album("Single", 2026, [self.track("same-video", "Tema repetido")],
                       "Single"),
            self.album("Single", 2026, [self.track("same-video", "Tema repetido")],
                       "Single"),
        ]
        client = self.make_client(releases, albums, ["UC_ONE", "UC_TWO"])

        songs = bot.obtener_lanzamientos_artista(client, artist)

        self.assertEqual([s["id"] for s in songs], ["video:same-video"])
        self.assertEqual(client.get_artist.call_count, 2)

    def test_discovered_wrong_artist_credit_is_not_silently_rewritten(self):
        client = self.make_client(
            [[{"title": "Single", "browseId": "MPREb_WRONG",
               "type": "Single", "year": "2026"}]],
            [self.album("Single", 2026, [
                self.track("wrong-credit", "Tema", artist="Otro Artista")
            ], "Single")],
        )

        songs = bot.obtener_lanzamientos_artista(client, self.artist)
        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0]["artista_monitorizado"], "Artista Sintético")
        self.assertEqual(songs[0]["artistas"], "Otro Artista")

        review = evaluar_candidato({
            "id": songs[0]["id"],
            "type": songs[0]["tipo"],
            "year": songs[0]["anio"],
            "title": songs[0]["titulo"],
            "artist": songs[0]["artistas"],
        }, "Artista Sintético", current_year=2026)
        self.assertEqual(review["decision"], "revision_manual")
        self.assertEqual(review["motivo"], "atribucion_no_confirmada")

    def test_missing_release_year_is_manual_review_not_auto_inclusion(self):
        client = self.make_client(
            [[{"title": "Single sin fecha", "browseId": "MPREb_UNKNOWN",
               "type": "Single"}]],
            [self.album("Single sin fecha", None, [
                self.track("unknown-year", "Tema sin fecha")
            ], "Single")],
        )

        songs = bot.obtener_lanzamientos_artista(client, self.artist)

        self.assertEqual(len(songs), 1)
        decision = evaluar_lanzamiento(
            {"type": songs[0]["tipo"], "year": songs[0]["anio"]},
            current_year=2026,
        )
        self.assertEqual(decision["decision"], "revision_manual")
        self.assertEqual(decision["motivo"], "fecha_desconocida_o_invalida")

    def test_catalog_comparison_matches_different_source_ids_without_merging_remix(self):
        ytm = [{
            "id": "video:yt-1",
            "titulo": "Mírala (feat. Invitado)",
            "artistas": "Artista Sintético",
            "artista_monitorizado": "Artista Sintético",
            "anio": "2026",
        }]
        deezer = [
            {
                "id": "deezer:dz-1",
                "titulo": "Mírala",
                "artistas": "Artista Sintético, Invitado",
                "artista_monitorizado": "Artista Sintético",
                "anio": "2026",
                "fuente": "deezer",
            },
            {
                "id": "deezer:dz-2",
                "titulo": "Mírala Remix",
                "artistas": "Artista Sintético",
                "artista_monitorizado": "Artista Sintético",
                "anio": "2026",
                "fuente": "deezer",
            },
        ]

        result = comparar_catalogos(ytm, deezer)

        self.assertEqual(len(result["coincidencias"]), 1)
        self.assertEqual(result["coincidencias"][0]["deezer"]["id"], "deezer:dz-1")
        self.assertEqual([s["id"] for s in result["solo_deezer"]], ["deezer:dz-2"])
        self.assertEqual(result["solo_ytmusic"], [])


if __name__ == "__main__":
    unittest.main()
