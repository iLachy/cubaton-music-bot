import unittest
from unittest.mock import Mock, patch

from scripts.test_rich_message_private_channel import (
    _get_deezer_track,
    build_rich_message,
    resolve_required_youtube_music_button,
)


class PrivateYTMButtonTests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "id": 123456,
            "title": "Tema nuevo",
            "artist": {"name": "Artista Uno"},
            "contributors": [{"name": "Artista Dos"}, {"name": "Artista Uno"}],
            "duration": 210,
            "album": {"title": "Single", "release_date": "2026-12-01"},
            "isrc": "CUB123456789",
            "link": "https://www.deezer.com/track/123456",
        }


    @patch("scripts.test_rich_message_private_channel.requests.get")
    def test_retries_deezer_403_using_jsonp_mode(self, get):
        blocked = Mock(status_code=403)
        fallback = Mock(
            status_code=200,
            text='deezerCallback({"id": 123456, "title": "Tema nuevo"});',
        )
        fallback.raise_for_status.return_value = None
        get.side_effect = [blocked, fallback]

        track = _get_deezer_track("123456")

        self.assertEqual(track["id"], 123456)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(
            get.call_args.kwargs["params"],
            {"output": "jsonp", "callback": "deezerCallback"},
        )

    @patch("scripts.test_rich_message_private_channel.requests.get")
    def test_deezer_403_fails_closed_if_jsonp_is_also_blocked(self, get):
        blocked = Mock(status_code=403)
        fallback = Mock(status_code=403)
        fallback.raise_for_status.side_effect = RuntimeError("403 Forbidden")
        get.side_effect = [blocked, fallback]

        with self.assertRaisesRegex(RuntimeError, "403 Forbidden"):
            _get_deezer_track("123456")

    @patch("scripts.test_rich_message_private_channel.requests.get")
    def test_retries_jsonp_when_deezer_returns_api_error_in_json(self, get):
        blocked_by_api = Mock(status_code=200)
        blocked_by_api.json.return_value = {
            "error": {"type": "Exception", "message": "Quota limit exceeded"}
        }
        fallback = Mock(
            status_code=200,
            text='deezerCallback({"id": 123456, "title": "Tema nuevo"});',
        )
        fallback.raise_for_status.return_value = None
        get.side_effect = [blocked_by_api, fallback]

        track = _get_deezer_track("123456")

        self.assertEqual(track["id"], 123456)
        self.assertEqual(get.call_count, 2)
        self.assertEqual(get.call_args.kwargs["params"]["output"], "jsonp")

    @patch("scripts.test_rich_message_private_channel.requests.get")
    def test_reports_both_deezer_errors_when_jsonp_also_fails(self, get):
        api_error = Mock(status_code=200)
        api_error.json.return_value = {
            "error": {"type": "Exception", "message": "Quota limit exceeded"}
        }
        fallback = Mock(status_code=200, text='deezerCallback({"error":{"message":"Blocked"}});')
        fallback.raise_for_status.return_value = None
        get.side_effect = [api_error, fallback]

        with self.assertRaisesRegex(RuntimeError, "Quota limit exceeded.*Blocked"):
            _get_deezer_track("123456")

    @patch("scripts.test_rich_message_private_channel.resolver_enlace_ytmusic")
    def test_returns_only_verified_ytm_link(self, resolver):
        resolver.return_value = {
            "resolucion_ytmusic": "coincidencia",
            "youtube_url": "https://music.youtube.com/watch?v=verified123",
            "puntuacion_ytmusic": 0.94,
        }
        url, score = resolve_required_youtube_music_button(self.track)
        self.assertEqual(url, "https://music.youtube.com/watch?v=verified123")
        self.assertEqual(score, 0.94)
        song = resolver.call_args.args[0]
        self.assertEqual(song["fuente"], "deezer")
        self.assertEqual(song["artistas"], ["Artista Uno", "Artista Dos"])
        self.assertEqual(song["duracion_segundos"], 210)

    def test_table_uses_full_track_duration_not_preview_duration(self):
        message = build_rich_message(
            self.track,
            track_duration=self.track["duration"],
            audio_duration=30,
            button_provider="youtube_music",
            button_url="https://music.youtube.com/watch?v=verified123",
        )
        blocks = message["blocks"]
        details = next(block for block in blocks if block["type"] == "table")
        audio = next(block for block in blocks if block["type"] == "audio")

        self.assertEqual(details["cells"][0][0]["text"], [
            {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}}, "\n⏳️ ", "3:30"
        ])
        self.assertEqual(details["cells"][0][1]["text"], [
            {"type": "superscript", "text": {"type": "subscript", "text": "LANZAMIENTO"}}, "\n📆 ", "1/12/2026"
        ])
        self.assertEqual(audio["audio"]["duration"], 30)

    def test_duration_format_supports_hours(self):
        track = {**self.track, "duration": 3723}
        message = build_rich_message(
            track,
            track_duration=3723,
            audio_duration=30,
            button_provider="youtube_music",
            button_url="https://music.youtube.com/watch?v=verified123",
        )
        details = next(block for block in message["blocks"] if block["type"] == "table")
        self.assertEqual(details["cells"][0][0]["text"], [
            {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}}, "\n⏳️ ", "1:02:03"
        ])

    @patch("scripts.test_rich_message_private_channel.resolver_enlace_ytmusic")
    def test_refuses_to_publish_when_ytm_match_is_not_confident(self, resolver):
        resolver.return_value = {
            "resolucion_ytmusic": "coincidencia_ambigua_o_no_verificable",
            "boton_url": "https://www.deezer.com/track/123456",
        }
        with self.assertRaisesRegex(RuntimeError, "No se publicó"):
            resolve_required_youtube_music_button(self.track)

    @patch("scripts.test_rich_message_private_channel.resolver_enlace_ytmusic")
    def test_reports_candidate_diagnostics_when_ytm_has_no_match(self, resolver):
        resolver.return_value = {
            "resolucion_ytmusic": "sin_coincidencia",
            "diagnostico_ytmusic": {
                "titulo_buscado": "Tema nuevo",
                "artistas_buscados": ["Artista Uno", "Artista Dos"],
                "isrc": "CUB123456789",
                "duracion_segundos": 210,
                "umbral": 0.70,
                "mejor_puntuacion": 0.61,
                "candidatos": [{
                    "titulo": "Tema Nuevo (Live)",
                    "artistas": ["Artista Uno"],
                    "duracion_segundos": 245,
                    "score": 0.61,
                    "title_score": 0.80,
                    "artist_score": 0.50,
                    "duration_score": 0.0,
                    "disponible": True,
                    "version_compatible": True,
                }],
            },
        }
        with self.assertRaises(RuntimeError) as raised:
            resolve_required_youtube_music_button(self.track)
        message = str(raised.exception)
        self.assertIn("CUB123456789", message)
        self.assertIn("Tema Nuevo (Live)", message)
        self.assertIn("score=0.61", message)
        self.assertIn("umbral: 0.7", message)


if __name__ == "__main__":
    unittest.main()
