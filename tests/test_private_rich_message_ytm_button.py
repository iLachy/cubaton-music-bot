import unittest
from unittest.mock import patch

from scripts.test_rich_message_private_channel import (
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

        self.assertEqual(details["cells"][0][0]["text"], "⏳ 3:30")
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
        self.assertEqual(details["cells"][0][0]["text"], "⏳ 1:02:03")

    @patch("scripts.test_rich_message_private_channel.resolver_enlace_ytmusic")
    def test_refuses_to_publish_when_ytm_match_is_not_confident(self, resolver):
        resolver.return_value = {
            "resolucion_ytmusic": "coincidencia_ambigua_o_no_verificable",
            "boton_url": "https://www.deezer.com/track/123456",
        }
        with self.assertRaisesRegex(RuntimeError, "No se publicó"):
            resolve_required_youtube_music_button(self.track)


if __name__ == "__main__":
    unittest.main()
