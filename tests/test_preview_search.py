import unittest
from unittest.mock import patch

import bot


CANCION = {
    "titulo": "Canción de prueba",
    "artistas": "Artista de prueba",
}


class PreviewSearchTests(unittest.TestCase):
    @patch("bot.buscar_preview_deezer", return_value=None)
    @patch("bot.buscar_preview_apple", return_value=None)
    def test_no_match_from_both_sources_is_definitive(self, apple, deezer):
        self.assertIsNone(bot.buscar_preview(CANCION))

    @patch("bot.buscar_preview_deezer", return_value=None)
    @patch(
        "bot.buscar_preview_apple",
        side_effect=RuntimeError("Apple Music no responde"),
    )
    def test_temporary_provider_failure_is_not_reported_as_no_preview(
        self, apple, deezer
    ):
        with self.assertRaises(bot.PreviewSearchTemporaryError):
            bot.buscar_preview(CANCION)

    @patch("bot.requests.get")
    @patch(
        "bot.buscar_preview_deezer",
        return_value={"url": "https://example.test/preview.mp3"},
    )
    @patch(
        "bot.buscar_preview_apple",
        side_effect=RuntimeError("Apple Music no responde"),
    )
    def test_successful_fallback_wins_despite_other_provider_error(
        self, apple, deezer, get
    ):
        response = type(
            "Response",
            (),
            {
                "content": b"audio",
                "raise_for_status": lambda self: None,
            },
        )()
        get.return_value = response

        preview = bot.buscar_preview(CANCION)

        self.assertEqual(preview["bytes"], b"audio")
        self.assertEqual(preview["fuente"], "Deezer")

    @patch("bot.requests.get")
    @patch("bot.buscar_preview_deezer", return_value=None)
    @patch(
        "bot.buscar_preview_apple",
        return_value={"url": "https://example.test/preview.m4a"},
    )
    def test_download_failure_is_retryable_not_definitive(
        self, apple, deezer, get
    ):
        get.side_effect = TimeoutError("descarga interrumpida")

        with self.assertRaises(bot.PreviewSearchTemporaryError):
            bot.buscar_preview(CANCION)


    @patch("bot.buscar_preview_apple", return_value=None)
    @patch("bot.buscar_preview_deezer", return_value={"url": "https://cdn.example.test/exact.mp3"})
    @patch("bot.requests.get")
    def test_deezer_preview_is_selected_before_apple(self, get, deezer, apple):
        response = type(
            "Response",
            (),
            {
                "content": b"audio",
                "raise_for_status": lambda self: None,
            },
        )()
        get.return_value = response

        preview = bot.buscar_preview(CANCION)

        self.assertEqual(preview["fuente"], "Deezer")
        apple.assert_not_called()

    @patch("bot.requests.get")
    def test_exact_track_preview_from_deezer_metadata_avoids_search(self, get):
        response = type(
            "Response",
            (),
            {
                "content": b"audio",
                "raise_for_status": lambda self: None,
            },
        )()
        get.return_value = response
        song = {**CANCION, "preview_deezer": "https://cdn.example.test/exact.mp3"}

        preview = bot.buscar_preview(song)

        self.assertEqual(preview["fuente"], "Deezer")
        get.assert_called_once_with("https://cdn.example.test/exact.mp3", timeout=30)

    @patch("bot.buscar_preview_deezer", return_value=None)
    @patch("bot.buscar_preview_apple", return_value={"url": "https://example.test/preview.m4a"})
    @patch("bot.requests.get")
    def test_apple_music_is_used_when_deezer_has_no_preview(self, get, apple, deezer):
        response = type(
            "Response",
            (),
            {
                "content": b"audio",
                "raise_for_status": lambda self: None,
            },
        )()
        get.return_value = response

        preview = bot.buscar_preview(CANCION)

        self.assertEqual(preview["fuente"], "Apple Music")
        deezer.assert_called_once_with(CANCION)
        apple.assert_called_once_with(CANCION)

if __name__ == "__main__":
    unittest.main()
