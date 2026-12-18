import tempfile
import unittest
from pathlib import Path

from telegram_message_state import TelegramMessageState


class RichMessageStateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state = TelegramMessageState(
            Path(self.temp_dir.name) / "telegram_messages.json"
        )
        self.key = "k:artist|track"
        self.state.ensure_song(
            self.key,
            title="Track",
            artists="Artist",
            song_data={"titulo": "Track", "artistas": "Artist"},
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_rich_message_with_audio_records_same_message_id_for_both_steps(self):
        self.state.mark_rich_message_sending(self.key, has_preview=True)
        self.assertEqual(self.state.get_song(self.key)["publication_format"], "rich")
        self.assertEqual(self.state.get_step(self.key, "cover")["status"], "sending")
        self.assertEqual(self.state.get_step(self.key, "preview")["status"], "sending")

        self.state.mark_rich_message_sent(self.key, 700, has_preview=True)
        self.assertEqual(self.state.get_step(self.key, "cover")["message_id"], 700)
        self.assertEqual(self.state.get_step(self.key, "preview")["message_id"], 700)
        self.assertTrue(self.state.is_song_complete(self.key))

    def test_rich_message_without_audio_marks_preview_not_available(self):
        self.state.mark_rich_message_sending(self.key, has_preview=False)
        self.assertEqual(self.state.get_step(self.key, "preview")["status"], "not_available")

        self.state.mark_rich_message_sent(self.key, 701, has_preview=False)
        self.assertEqual(self.state.get_song(self.key)["publication_format"], "rich")
        self.assertEqual(self.state.get_step(self.key, "cover")["message_id"], 701)
        self.assertEqual(self.state.get_step(self.key, "preview")["status"], "not_available")
        self.assertTrue(self.state.is_song_complete(self.key))

    def test_ambiguous_rich_message_blocks_both_steps(self):
        self.state.mark_rich_message_sending(self.key, has_preview=True)
        self.state.mark_rich_message_failed(
            self.key,
            "connection lost",
            has_preview=True,
            unknown=True,
        )
        self.assertEqual(self.state.get_step(self.key, "cover")["status"], "unknown")
        self.assertEqual(self.state.get_step(self.key, "preview")["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
