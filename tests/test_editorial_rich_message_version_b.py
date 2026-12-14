import unittest
from io import BytesIO

from PIL import Image

from scripts.test_rich_message_private_channel import (
    _make_compact_cover,
    build_rich_message,
)


class EditorialVersionBTests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "id": 123456,
            "title": "Cuba (Prod. by Roberto Ferrante)",
            "artist": {"name": "Charly & Johayron"},
            "album": {
                "title": "Todos Los Días Son Iguales",
                "release_date": "2026-05-29",
            },
        }
        self.blocks = build_rich_message(self.track, 30)["blocks"]

    def test_compact_cover_preserves_artwork_and_uses_16_by_15_ratio(self):
        source = Image.new("RGB", (600, 600), "red")
        buffer = BytesIO()
        source.save(buffer, format="JPEG")
        compact = Image.open(BytesIO(_make_compact_cover(buffer.getvalue())))
        self.assertEqual(compact.size, (640, 600))
        self.assertEqual(compact.format, "JPEG")

    def test_pullquote_is_first_text_block_after_cover(self):
        self.assertEqual(self.blocks[0]["type"], "photo")
        self.assertEqual(self.blocks[1], {
            "type": "pullquote",
            "text": ["🎵 ", {"type": "italic", "text": "Cuba (Prod. by Roberto Ferrante)"}],
        })

    def test_artist_is_bold_and_album_is_italic(self):
        self.assertEqual(self.blocks[2], {
            "type": "paragraph",
            "text": [{"type": "bold", "text": "🎤 Charly & Johayron"}],
        })
        self.assertEqual(self.blocks[3], {
            "type": "paragraph",
            "text": ["💿 ", {"type": "italic", "text": "Todos Los Días Son Iguales"}],
        })

    def test_duration_and_date_share_one_aligned_row(self):
        self.assertEqual(self.blocks[4], {
            "type": "table",
            "is_compact": True,
            "cells": [[
                {"text": "⏳ 0:30", "align": "left"},
                {"text": "📆 29/5/2026", "align": "right"},
            ]],
        })

    def test_native_audio_and_preview_label_are_preserved(self):
        self.assertEqual(self.blocks[5], {"type": "divider"})
        self.assertEqual(self.blocks[6]["type"], "audio")
        self.assertEqual(self.blocks[6]["audio"]["duration"], 30)
        self.assertEqual(self.blocks[6]["audio"]["media"], "attach://audio")
        self.assertEqual(self.blocks[7], {
            "type": "paragraph",
            "text": [{"type": "italic", "text": "Preview oficial"}],
        })

    def test_centered_deezer_button_and_channel_footer(self):
        self.assertEqual(self.blocks[8]["align"], "center")
        self.assertEqual(self.blocks[8]["buttons"][0]["text"], "Deezer")
        self.assertEqual(self.blocks[8]["buttons"][0]["style"], "primary")
        self.assertEqual(self.blocks[9], {"type": "divider"})
        self.assertEqual(self.blocks[10], {
            "type": "footer",
            "text": [{"type": "bold", "text": "@Cubaton_Music"}],
        })

    def test_youtube_music_button_remains_red(self):
        message = build_rich_message(
            self.track,
            30,
            button_provider="youtube_music",
            button_url="https://music.youtube.com/watch?v=example",
        )
        button = message["blocks"][8]["buttons"][0]
        self.assertEqual(button["text"], "YouTube Music")
        self.assertEqual(button["style"], "danger")

    def test_invalid_track_is_rejected(self):
        with self.assertRaises(RuntimeError):
            build_rich_message(
                {"id": "bad", "title": "Track", "artist": {"name": "Artist"}},
                30,
            )


if __name__ == "__main__":
    unittest.main()
