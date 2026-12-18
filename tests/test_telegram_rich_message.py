import unittest
from unittest.mock import patch

from telegram_rich_message import (
    CHANNEL_URL,
    build_rich_message,
    send_rich_message,
)


class RichMessageBuilderTests(unittest.TestCase):
    def setUp(self):
        self.song = {
            "id": "deezer:123456",
            "titulo": "Canción de prueba",
            "artistas": "Artista A, Artista B",
            "nombre_publicacion": "EP de prueba",
            "duracion_segundos": 168,
            "fecha_lanzamiento_deezer": "2026-12-13",
            "portada_url": "https://cdn.example.test/cover.jpg",
            "youtube_url": "https://music.youtube.com/watch?v=abc123",
            "deezer_url": "https://www.deezer.com/track/123456",
            "spotify_url": "https://open.spotify.com/track/spotify123",
        }

    def _buttons(self, blocks):
        return [block for block in blocks if block["type"] == "buttons"]

    def test_version_b_has_three_platform_buttons_and_neutral_channel_button(self):
        message = build_rich_message(
            self.song,
            {
                "bytes": b"audio-preview",
                "extension": "m4a",
                "mime": "audio/mp4",
                "fuente": "Apple Music",
            },
        )
        blocks = message["blocks"]

        self.assertEqual(blocks[0]["type"], "photo")
        self.assertEqual(blocks[1]["type"], "pullquote")
        self.assertEqual(blocks[2], {"type": "divider"})
        self.assertEqual(blocks[3], {
            "type": "heading",
            "size": 3,
            "text": "🎤 Artista A, Artista B",
        })
        self.assertEqual(blocks[4]["text"], [
            "📀 ", {"type": "italic", "text": "EP de prueba"}
        ])
        self.assertEqual(blocks[5]["cells"][0][0]["text"], [
            {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}},
            "\n⏳️ ",
            "2:48",
        ])
        self.assertEqual(blocks[6], {"type": "divider"})
        self.assertEqual(blocks[7]["type"], "audio")
        self.assertEqual(blocks[7]["audio"]["duration"], 30)
        self.assertEqual(
            blocks[7]["caption"]["text"],
            {"type": "subscript", "text": {"type": "superscript", "text": "Preview oficial"}},
        )

        button_blocks = self._buttons(blocks)
        self.assertEqual(len(button_blocks), 2)
        self.assertEqual(button_blocks[0]["align"], "center")
        self.assertEqual(button_blocks[0]["buttons"], [
            {"text": "Deezer", "style": "primary", "url": "https://www.deezer.com/track/123456"},
            {"text": "YT Music", "style": "danger", "url": "https://music.youtube.com/watch?v=abc123"},
            {"text": "Spotify", "style": "success", "url": "https://open.spotify.com/track/spotify123"},
        ])
        self.assertEqual(button_blocks[1], {
            "type": "buttons",
            "align": "center",
            "buttons": [{"text": "Cubaton Music", "url": CHANNEL_URL}],
        })
        self.assertEqual(blocks[-2], {"type": "divider"})

    def test_missing_platform_link_is_omitted_without_affecting_other_buttons(self):
        song = dict(self.song)
        song["spotify_url"] = None
        blocks = build_rich_message(song)["blocks"]
        button_blocks = self._buttons(blocks)
        self.assertEqual(
            [button["text"] for button in button_blocks[0]["buttons"]],
            ["Deezer", "YT Music"],
        )

    def test_invalid_platform_urls_are_omitted(self):
        song = dict(self.song)
        song["spotify_url"] = "https://example.com/track/123"
        song["youtube_url"] = "https://example.com/watch?v=abc123"
        blocks = build_rich_message(song)["blocks"]
        button_blocks = self._buttons(blocks)
        self.assertEqual(
            [button["text"] for button in button_blocks[0]["buttons"]],
            ["Deezer"],
        )

    def test_without_preview_omits_audio_but_keeps_platforms_and_signature(self):
        blocks = build_rich_message(self.song)["blocks"]
        self.assertFalse(any(block["type"] == "audio" for block in blocks))
        self.assertEqual(len(self._buttons(blocks)), 2)
        self.assertEqual(blocks[-1]["buttons"][0]["url"], CHANNEL_URL)

    def test_no_platform_links_does_not_block_message(self):
        song = dict(self.song)
        song.update({
            "id": "track:unknown",
            "deezer_url": None,
            "youtube_url": None,
            "boton_url": None,
            "spotify_url": None,
        })
        blocks = build_rich_message(song)["blocks"]
        button_blocks = self._buttons(blocks)
        self.assertEqual(len(button_blocks), 1)
        self.assertEqual(button_blocks[0]["buttons"][0]["url"], CHANNEL_URL)

    def test_missing_required_metadata_is_rejected(self):
        song = dict(self.song)
        song["duracion_segundos"] = None
        with self.assertRaises(ValueError):
            build_rich_message(song)

    def test_invalid_preview_is_rejected(self):
        with self.assertRaises(ValueError):
            build_rich_message(self.song, {"bytes": b""})


class RichMessagePersistenceTests(unittest.TestCase):
    def test_persists_submitted_structure_when_telegram_returns_only_message_id(self):
        song = {
            "id": "deezer:123456",
            "titulo": "Canción de prueba",
            "artistas": "Artista A",
            "nombre_publicacion": "EP de prueba",
            "duracion_segundos": 168,
            "fecha_lanzamiento_deezer": "2026-12-13",
            "portada_url": "https://cdn.example.test/cover.jpg",
            "deezer_url": "https://www.deezer.com/track/123456",
        }
        expected_structure = build_rich_message(song)

        class State:
            def __init__(self):
                self.saved = None

            def mark_rich_message_sending(self, song_key, *, has_preview):
                self.started = (song_key, has_preview)

            def mark_rich_message_sent(
                self, song_key, message_id, *, has_preview, rich_message=None
            ):
                self.saved = {
                    "song_key": song_key,
                    "message_id": message_id,
                    "has_preview": has_preview,
                    "rich_message": rich_message,
                }

            def mark_rich_message_failed(self, *args, **kwargs):
                raise AssertionError("No debía marcarse el envío como fallido.")

        class Response:
            status_code = 200
            ok = True

            @staticmethod
            def json():
                # Telegram confirma el envío, pero omite result.rich_message.
                return {"ok": True, "result": {"message_id": 987}}

        state = State()
        with patch(
            "telegram_rich_message._download_cover",
            return_value=(b"cover", "image/jpeg", "cover.jpg"),
        ), patch(
            "telegram_rich_message.requests.post",
            return_value=Response(),
        ):
            result = send_rich_message(
                song,
                None,
                state,
                "deezer:123456",
                "https://api.telegram.org",
                "-1001234567890",
            )

        self.assertEqual(result, (True, 987, None))
        self.assertEqual(state.saved["song_key"], "deezer:123456")
        self.assertEqual(state.saved["message_id"], 987)
        self.assertEqual(state.saved["rich_message"], expected_structure)
        self.assertIsInstance(state.saved["rich_message"].get("blocks"), list)


if __name__ == "__main__":
    unittest.main()
