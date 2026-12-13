import unittest

from scripts.test_rich_message_private_channel import build_rich_message


class EditorialVersionATests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "id": 123456,
            "title": "Rico y Suave",
            "artist": {"name": "Bebeshito, Charly & Johayron"},
            "album": {"title": "El Comboy EP 1", "release_date": "2026-12-04"},
        }
        self.message = build_rich_message(self.track, 30)
        self.blocks = self.message["blocks"]

    def test_editorial_hierarchy_and_release_metadata(self):
        self.assertEqual(self.blocks[1]["text"], "🎤 Bebeshito, Charly & Johayron")
        self.assertEqual(self.blocks[2]["text"], ["> 🎵 ", {"type": "bold", "text": "Rico y Suave"}])
        self.assertEqual(self.blocks[3]["text"], ["📀 ", {"type": "italic", "text": "El Comboy EP 1"}])
        self.assertEqual(self.blocks[4], {
            "type": "table",
            "is_compact": True,
            "cells": [[
                {"text": "⏳ 0:30", "align": "left"},
                {"text": "📆 4/12/2026", "align": "right"},
            ]],
        })

    def test_divider_precedes_native_audio(self):
        self.assertEqual(self.blocks[5], {"type": "divider"})
        self.assertEqual(self.blocks[6]["type"], "audio")
        self.assertEqual(self.blocks[6]["audio"]["duration"], 30)
        self.assertEqual(self.blocks[6]["audio"]["media"], "attach://audio")

    def test_deezer_button_is_compact_centered_and_blue(self):
        button_block = self.blocks[7]
        self.assertEqual(button_block["type"], "buttons")
        self.assertEqual(button_block["align"], "center")
        self.assertEqual(button_block["buttons"], [{
            "text": "Deezer",
            "style": "primary",
            "url": "https://www.deezer.com/track/123456",
        }])

    def test_youtube_music_button_is_centered_and_red(self):
        message = build_rich_message(
            self.track,
            30,
            button_provider="youtube_music",
            button_url="https://music.youtube.com/watch?v=example",
        )
        button = message["blocks"][7]
        self.assertEqual(button["align"], "center")
        self.assertEqual(button["buttons"], [{
            "text": "YouTube Music",
            "style": "danger",
            "url": "https://music.youtube.com/watch?v=example",
        }])

    def test_signature_has_spacing_and_uses_exact_channel_alias(self):
        self.assertEqual(self.blocks[8], {"type": "divider"})
        self.assertEqual(self.blocks[9], {"type": "paragraph", "text": "\u00a0"})
        self.assertEqual(self.blocks[10], {
            "type": "footer",
            "text": [{"type": "bold", "text": "@Cubaton_Music"}],
        })

    def test_invalid_track_is_rejected(self):
        with self.assertRaises(RuntimeError):
            build_rich_message({"id": "not-numeric", "title": "Track", "artist": {"name": "Artist"}}, 30)


if __name__ == "__main__":
    unittest.main()
