import unittest

from telegram_rich_message import build_rich_message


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
        }

    def test_version_b_with_preview_is_one_message_with_native_audio(self):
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
        self.assertEqual(blocks[0]["photo"]["media"], "attach://cover")
        self.assertEqual(blocks[1]["type"], "pullquote")
        self.assertEqual(
            blocks[1]["text"],
            ["🎵 ", {"type": "italic", "text": "Canción de prueba"}],
        )
        self.assertEqual(
            blocks[2]["text"],
            [{"type": "bold", "text": "🎤 Artista A, Artista B"}],
        )
        self.assertEqual(blocks[3]["text"], [
            "📀 ", {"type": "italic", "text": "EP de prueba"}
        ])
        self.assertEqual(blocks[4]["cells"], [[
            {
                "text": [
                    {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}},
                    "\n⏳️ ",
                    "2:48",
                ],
                "align": "center",
                "valign": "middle",
            },
            {
                "text": [
                    {"type": "superscript", "text": {"type": "subscript", "text": "LANZAMIENTO"}},
                    "\n📆 ",
                    "13/12/2026",
                ],
                "align": "center",
                "valign": "middle",
            },
        ]])
        self.assertEqual(blocks[5], {"type": "divider"})
        self.assertEqual(blocks[6]["type"], "audio")
        self.assertEqual(blocks[6]["audio"]["media"], "attach://audio")
        self.assertEqual(blocks[6]["audio"]["duration"], 30)
        self.assertEqual(
            blocks[6]["caption"]["text"],
            {
                "type": "subscript",
                "text": {"type": "superscript", "text": "Preview oficial"},
            },
        )
        self.assertEqual(blocks[7]["buttons"][0], {
            "text": "YouTube Music",
            "style": "danger",
            "url": "https://music.youtube.com/watch?v=abc123",
        })
        self.assertEqual(blocks[-1], {
            "type": "footer",
            "text": [{"type": "bold", "text": "@Cubaton_Music"}],
        })

    def test_without_preview_keeps_cover_caption_and_preferred_button(self):
        blocks = build_rich_message(self.song)["blocks"]
        self.assertEqual(blocks[0]["type"], "photo")
        self.assertFalse(any(block["type"] == "audio" for block in blocks))
        self.assertFalse(any(block["type"] == "divider" and i < 5 for i, block in enumerate(blocks)))
        button_blocks = [block for block in blocks if block["type"] == "buttons"]
        self.assertEqual(len(button_blocks), 1)
        self.assertEqual(button_blocks[0]["buttons"][0]["text"], "YouTube Music")
        self.assertEqual(button_blocks[0]["buttons"][0]["style"], "danger")
        self.assertEqual(blocks[-1]["type"], "footer")

    def test_deezer_is_fallback_when_youtube_music_link_is_missing(self):
        song = dict(self.song)
        song["youtube_url"] = None
        message = build_rich_message(song)
        button = next(
            block["buttons"][0]
            for block in message["blocks"]
            if block["type"] == "buttons"
        )
        self.assertEqual(button["text"], "Deezer")
        self.assertEqual(button["style"], "primary")
        self.assertEqual(button["url"], "https://www.deezer.com/track/123456")

    def test_missing_required_metadata_is_rejected(self):
        song = dict(self.song)
        song["duracion_segundos"] = None
        with self.assertRaises(ValueError):
            build_rich_message(song)

    def test_invalid_external_button_is_rejected(self):
        song = dict(self.song)
        song["youtube_url"] = "https://example.com/not-a-music-link"
        song["deezer_url"] = None
        song["boton_url"] = None
        song["id"] = "video:abc123"
        with self.assertRaises(ValueError):
            build_rich_message(song)


if __name__ == "__main__":
    unittest.main()
