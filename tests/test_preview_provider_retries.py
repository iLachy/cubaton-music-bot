import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import bot
from telegram_message_state import TelegramMessageState


CANCION = {
    "titulo": "Canción de prueba",
    "artistas": "Artista de prueba",
}


def respuesta_ok(payload):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


def respuesta_http_error(status=503):
    response = Mock()
    response.raise_for_status.side_effect = requests.HTTPError(
        f"HTTP {status}"
    )
    return response


class PreviewProviderRetryTests(unittest.TestCase):
    @patch("bot.requests.get")
    def test_apple_http_error_is_reported_as_temporary(self, get):
        # US falla por HTTP; ES responde correctamente, pero sin resultados.
        get.side_effect = [
            respuesta_http_error(503),
            respuesta_ok({"results": []}),
        ]

        result = bot.buscar_preview_apple(CANCION)

        self.assertEqual(result, {"temporary_error": True})
        self.assertEqual(get.call_count, 2)
        self.assertTrue(
            all(call.kwargs.get("timeout") == 20 for call in get.call_args_list)
        )

    @patch("bot.requests.get")
    def test_deezer_http_error_is_reported_as_temporary(self, get):
        # La primera consulta falla por HTTP; la segunda no encuentra canciones.
        get.side_effect = [
            respuesta_http_error(503),
            respuesta_ok({"data": []}),
        ]

        result = bot.buscar_preview_deezer(CANCION)

        self.assertEqual(result, {"temporary_error": True})
        self.assertEqual(get.call_count, 2)
        self.assertTrue(
            all(call.kwargs.get("timeout") == 20 for call in get.call_args_list)
        )

    @patch("bot.requests.get")
    def test_successful_empty_provider_responses_are_definitive(self, get):
        get.side_effect = [
            respuesta_ok({"results": []}),
            respuesta_ok({"results": []}),
        ]

        self.assertIsNone(bot.buscar_preview_apple(CANCION))

        get.side_effect = [
            respuesta_ok({"data": []}),
            respuesta_ok({"data": []}),
        ]

        self.assertIsNone(bot.buscar_preview_deezer(CANCION))


class PreviewRetryStateTests(unittest.TestCase):
    def test_failed_preview_survives_restart_and_is_pending_next_cycle(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "telegram_messages.json"
            song_key = "song:retry-test"
            song_data = dict(CANCION)

            first_cycle = TelegramMessageState(state_path)
            first_cycle.ensure_song(
                song_key,
                title=CANCION["titulo"],
                artists=CANCION["artistas"],
                song_data=song_data,
            )
            first_cycle.mark_failed(
                song_key,
                "preview",
                "Apple Music y Deezer no respondieron temporalmente",
            )

            # Simula un nuevo ciclo del proceso: se vuelve a cargar el JSON.
            next_cycle = TelegramMessageState(state_path)

            self.assertEqual(
                next_cycle.get_step(song_key, "preview")["status"],
                "failed",
            )
            self.assertIn("preview", next_cycle.pending_steps(song_key))
            self.assertIn(
                (song_key, song_data),
                next_cycle.incomplete_songs(),
            )


if __name__ == "__main__":
    unittest.main()
