import tempfile
import unittest
from pathlib import Path

from private_audio_receiver import (
    _authorized_private_message,
    _load_publication_records,
    _mp3_attachment,
    format_match_reply,
)


class PrivateAudioReceiverTests(unittest.TestCase):
    def setUp(self):
        self.message = {
            "chat": {"id": 123456, "type": "private"},
            "from": {"id": 123456, "is_bot": False},
        }

    def test_authorizes_only_the_configured_private_user(self):
        self.assertTrue(_authorized_private_message(self.message, 123456))

    def test_rejects_another_user(self):
        self.assertFalse(_authorized_private_message(self.message, 987654))

    def test_rejects_group_chats(self):
        message = {
            "chat": {"id": -100123, "type": "supergroup"},
            "from": {"id": 123456, "is_bot": False},
        }
        self.assertFalse(_authorized_private_message(message, 123456))

    def test_rejects_bot_sender(self):
        message = {
            "chat": {"id": 123456, "type": "private"},
            "from": {"id": 123456, "is_bot": True},
        }
        self.assertFalse(_authorized_private_message(message, 123456))

    def test_accepts_mp3_audio(self):
        attachment = {"file_name": "song.mp3", "mime_type": "audio/mpeg"}
        self.assertEqual(_mp3_attachment({"audio": attachment}), attachment)

    def test_accepts_mp3_document(self):
        attachment = {"file_name": "song.mp3", "mime_type": "application/octet-stream"}
        self.assertEqual(_mp3_attachment({"document": attachment}), attachment)

    def test_rejects_non_mp3_document(self):
        self.assertIsNone(
            _mp3_attachment({
                "document": {
                    "file_name": "cover.jpg",
                    "mime_type": "image/jpeg",
                }
            })
        )

    def test_loads_existing_legacy_publication_state_read_only(self):
        state = {
            "songs": {
                "song-1": {
                    "song_data": {"titulo": "Song"},
                    "preview": {"status": "sent", "message_id": 123},
                }
            }
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "telegram_messages.json"
            path.write_text(__import__("json").dumps(state), encoding="utf-8")
            before = path.read_bytes()
            records = _load_publication_records(path)
            after = path.read_bytes()
        self.assertEqual(records[0][0], "song-1")
        self.assertEqual(before, after)

    def test_unique_match_reply_explicitly_says_no_edit(self):
        message = format_match_reply({
            "status": "matched",
            "match": {
                "title": "El Carrito",
                "artists": "Musteerifa, Yulien Oviedo",
                "duration_seconds": 171,
                "message_id": 321,
            },
        })
        self.assertIn("El Carrito", message)
        self.assertIn("No se modificó el canal", message)

    def test_ambiguous_match_is_not_selected(self):
        message = format_match_reply({
            "status": "ambiguous",
            "matches": [
                {"title": "Track A", "artists": "Artist A", "message_id": 1},
                {"title": "Track B", "artists": "Artist B", "message_id": 2},
            ],
        })
        self.assertIn("No elegiré ninguna", message)

    def test_no_match_reply_is_safe(self):
        self.assertIn(
            "No se modificó ningún mensaje",
            format_match_reply({"status": "no_match", "matches": []}),
        )


if __name__ == "__main__":
    unittest.main()
