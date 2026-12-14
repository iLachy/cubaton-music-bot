import unittest
from unittest.mock import patch

from scripts.test_rich_message_private_channel import resolve_required_youtube_music_button


class PrivateYTMButtonTests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "id": 123456,
            "title": "Tema nuevo",
            "artist": {"name": "Artista Uno"},
            "contributors": [{"name": "Artista Dos"}, {"name": "Artista Uno"}],
            "duration": 210,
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
