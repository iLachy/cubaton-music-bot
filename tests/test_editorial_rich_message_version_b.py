import unittest
from scripts.test_rich_message_private_channel import build_rich_message


class EditorialVersionBTests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "id": 123456,
            "duration": 210,
            "title": "Cuba (Prod. by Roberto Ferrante)",
            "artist": {"name": "Charly & Johayron"},
            "album": {
                "title": "Todos Los Días Son Iguales",
                "release_date": "2026-05-29",
            },
        }
        self.blocks = build_rich_message(self.track, self.track["duration"], 30)["blocks"]

    def test_pullquote_is_first_text_block_after_cover(self):
        self.assertEqual(self.blocks[0]["type"], "photo")
        self.assertEqual(self.blocks[1], {
            "type": "pullquote",
            "text": ["🎵 ", {"type": "italic", "text": "Cuba (Prod. by Roberto Ferrante)"}],
        })

    def test_artist_is_bold_and_album_or_ep_is_plain_text(self):
        self.assertEqual(self.blocks[2], {"type": "divider"})
        self.assertEqual(self.blocks[3], {
            "type": "heading",
            "size": 3,
            "text": [{"type": "bold", "text": "🎤 Charly & Johayron"}],
        })
        self.assertEqual(self.blocks[4], {
            "type": "paragraph",
            "text": "💿 Todos Los Días Son Iguales",
        })

    def test_duration_and_date_share_one_aligned_row(self):
        self.assertEqual(self.blocks[5], {
            "type": "table",
            "is_bordered": False,
            "is_striped": False,
            "cells": [[
                {
                    "text": [
                        {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}},
                        "\n⏳️ ",
                        "3:30",
                    ],
                    "align": "center",
                    "valign": "middle",
                },
                {
                    "text": [
                        {"type": "superscript", "text": {"type": "subscript", "text": "LANZAMIENTO"}},
                        "\n📆 ",
                        "29/5/2026",
                    ],
                    "align": "center",
                    "valign": "middle",
                },
            ]],
        })
        self.assertEqual(len(self.blocks[5]["cells"]), 1)
        self.assertEqual(len(self.blocks[5]["cells"][0]), 2)
        self.assertTrue(all("is_header" not in cell for cell in self.blocks[5]["cells"][0]))

    def test_native_audio_and_preview_label_are_preserved(self):
        self.assertEqual(self.blocks[6], {"type": "divider"})
        self.assertEqual(self.blocks[7]["type"], "audio")
        self.assertEqual(self.blocks[7]["audio"]["duration"], 30)
        self.assertEqual(self.blocks[7]["audio"]["media"], "attach://audio")
        self.assertEqual(self.blocks[7]["caption"], {
            "text": {
                "type": "subscript",
                "text": {"type": "superscript", "text": "Preview oficial"},
            },
        })
        self.assertEqual(self.blocks[8]["type"], "buttons")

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
            self.track["duration"],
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
                210,
                30,
            )


if __name__ == "__main__":
    unittest.main()
