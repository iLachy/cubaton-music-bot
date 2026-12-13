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
        self.assertEqual(self.blocks[4]["text"], "⏳ 0:30  ·  📆 4/12/2026")

    def test_divider_precedes_native_audio(self):
        self.assertEqual(self.blocks[5], {"type": "divider"})
        self.assertEqual(self.blocks[6]["type"], "audio")
        self.assertEqual(self.blocks[6]["audio"]["duration"], 30)
        self.assertEqual(self.blocks[6]["audio"]["media"], "attach://audio")

    def test_compact_deezer_url_button_uses_default_style(self):
        button_block = self.blocks[7]
        self.assertEqual(button_block["type"], "buttons")
        self.assertEqual(button_block["align"], "right")
        self.assertEqual(button_block["buttons"], [{
            "text": "Deezer ↗",
            "url": "https://www.deezer.com/track/123456",
        }])
        self.assertNotIn("style", button_block["buttons"][0])

    def test_signature_is_last_and_separated(self):
        self.assertEqual(self.blocks[8], {"type": "divider"})
        self.assertEqual(self.blocks[9], {
            "type": "footer",
            "text": [{"type": "bold", "text": "@Cubatón_Music"}],
        })

    def test_invalid_track_is_rejected(self):
        with self.assertRaises(RuntimeError):
            build_rich_message({"id": "not-numeric", "title": "Track", "artist": {"name": "Artist"}}, 30)


if __name__ == "__main__":
    unittest.main()
