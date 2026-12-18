import json
import tempfile
import unittest
import requests
from pathlib import Path

from private_audio_receiver import (
    PRIVATE_TEST_CHAT_ID,
    _authorized_private_message,
    _load_publication_records,
    _mp3_attachment,
    _safe_error_description,
    _response_body,
    build_edit_request,
    format_match_reply,
    TelegramAPIError,
)
from telegram_audio_replacement import AudioReplacementError


def private_record(*, cover_id=100, preview_id=101, rich=False):
    record = {
        "private_test_only": True,
        "chat_id": PRIVATE_TEST_CHAT_ID,
        "song_data": {
            "titulo": "Canción propia",
            "artistas": "Artista A, Artista B",
            "duracion_segundos": 180,
        },
        "cover": {"status": "sent", "message_id": cover_id},
        "preview": {"status": "sent", "message_id": preview_id},
    }
    if rich:
        record["rich_message"] = {
            "blocks": [
                {"type": "photo", "photo": [{"file_id": "photo-file", "width": 1000, "height": 1000}]},
                {"type": "audio", "audio": {"type": "audio", "media": "old-audio"}, "caption": {
                    "text": {"type": "subscript", "text": {"type": "superscript", "text": "Preview oficial"}}
                }},
                {"type": "buttons", "buttons": [{"text": "Deezer", "url": "https://www.deezer.com/track/123"}]},
            ]
        }
    return record


class PrivateAudioReceiverTests(unittest.TestCase):
    def setUp(self):
        self.message = {
            "chat": {"id": 123456, "type": "private"},
            "from": {"id": 123456, "is_bot": False},
        }


    def test_http_error_reports_telegram_description_without_tokenized_url(self):
        response = requests.Response()
        response.status_code = 400
        response.url = "https://api.telegram.org/botSECRET_TOKEN/editMessageText"
        response._content = b'{"ok":false,"error_code":400,"description":"Bad Request: invalid rich message"}'
        error = requests.HTTPError("400 Client Error: Bad Request for url: " + response.url, response=response)
        description = _safe_error_description(error)
        self.assertIn("Bad Request: invalid rich message", description)
        self.assertNotIn("SECRET_TOKEN", description)
        self.assertNotIn("api.telegram.org", description)

    def test_telegram_error_body_is_parsed_before_http_status_is_raised(self):
        response = requests.Response()
        response.status_code = 400
        response._content = b'{"ok":false,"error_code":400,"description":"Bad Request: invalid rich message"}'
        with self.assertRaisesRegex(TelegramAPIError, "invalid rich message"):
            _response_body(response, "editMessageText")

    def test_non_json_http_error_does_not_expose_request_url(self):
        response = requests.Response()
        response.status_code = 502
        response.url = "https://api.telegram.org/botSECRET_TOKEN/getFile"
        response._content = b"upstream failure"
        error = requests.HTTPError("502 Server Error for url: " + response.url, response=response)
        description = _safe_error_description(error)
        self.assertIn("502", description)
        self.assertNotIn("SECRET_TOKEN", description)

    def test_authorizes_only_configured_private_user(self):
        self.assertTrue(_authorized_private_message(self.message, 123456))
        self.assertFalse(_authorized_private_message(self.message, 987654))

    def test_rejects_groups_and_bot_senders(self):
        group = {"chat": {"id": -100123, "type": "supergroup"}, "from": {"id": 123456}}
        bot = {"chat": {"id": 123456, "type": "private"}, "from": {"id": 123456, "is_bot": True}}
        self.assertFalse(_authorized_private_message(group, 123456))
        self.assertFalse(_authorized_private_message(bot, 123456))

    def test_accepts_mp3_audio_and_document_only(self):
        audio = {"file_name": "song.mp3", "mime_type": "audio/mpeg"}
        document = {"file_name": "song.mp3", "mime_type": "application/octet-stream"}
        self.assertEqual(_mp3_attachment({"audio": audio}), audio)
        self.assertEqual(_mp3_attachment({"document": document}), document)
        self.assertIsNone(_mp3_attachment({"document": {"file_name": "cover.jpg", "mime_type": "image/jpeg"}}))

    def test_loads_only_private_test_registry(self):
        state = {
            "version": 1,
            "channel": {"id": PRIVATE_TEST_CHAT_ID, "kind": "private_test"},
            "songs": {"private-song": private_record()},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private_test_messages.json"
            path.write_text(json.dumps(state), encoding="utf-8")
            before = path.read_bytes()
            records = _load_publication_records(path)
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(records[0][0], "private-song")

    def test_rejects_production_or_unmarked_registry(self):
        bad_states = [
            {"version": 1, "channel": {"id": -100123, "kind": "private_test"}, "songs": {}},
            {"version": 1, "channel": {"id": PRIVATE_TEST_CHAT_ID, "kind": "private_test"},
             "songs": {"song": {"song_data": {}, "chat_id": PRIVATE_TEST_CHAT_ID}}},
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            for state in bad_states:
                path.write_text(json.dumps(state), encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    _load_publication_records(path)

    def test_builds_legacy_edit_only_for_allowlisted_private_record(self):
        request = build_edit_request(
            private_record(), audio_bytes=b"ID3" + b"x" * 100,
            metadata={"duration_seconds": 180},
        )
        self.assertEqual(request["method"], "editMessageMedia")
        self.assertEqual(request["data"]["chat_id"], PRIVATE_TEST_CHAT_ID)
        self.assertEqual(request["data"]["message_id"], 101)
        self.assertIn("Audio oficial", request["data"]["media"])

    def test_builds_rich_edit_and_preserves_non_audio_blocks(self):
        record = private_record(cover_id=200, preview_id=200, rich=True)
        request = build_edit_request(
            record, audio_bytes=b"ID3" + b"x" * 100,
            metadata={"duration_seconds": 180},
        )
        self.assertEqual(request["method"], "editMessageText")
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(updated["blocks"][0]["photo"]["media"], "photo-file")
        self.assertEqual(updated["blocks"][2], record["rich_message"]["blocks"][2])
        self.assertIn("Audio oficial", json.dumps(updated["blocks"][1]["caption"]))

    def test_builds_rich_edit_for_record_without_preview_using_cover_message(self):
        record = private_record(cover_id=321, preview_id=None, rich=True)
        record["preview"] = {"status": "not_available", "message_id": None}
        record["rich_message"]["blocks"] = [
            record["rich_message"]["blocks"][0],
            record["rich_message"]["blocks"][2],
        ]
        request = build_edit_request(
            record, audio_bytes=b"ID3" + b"x" * 100,
            metadata={"duration_seconds": 180},
        )
        self.assertEqual(request["method"], "editMessageText")
        self.assertEqual(request["data"]["chat_id"], PRIVATE_TEST_CHAT_ID)
        self.assertEqual(request["data"]["message_id"], 321)
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(updated["blocks"][0]["photo"]["media"], "photo-file")
        self.assertEqual(updated["blocks"][1]["type"], "audio")
        self.assertEqual(updated["blocks"][2], record["rich_message"]["blocks"][1])
        self.assertIn("Audio oficial", json.dumps(updated["blocks"][1]["caption"]))

    def test_rejects_record_with_production_destination(self):
        record = private_record()
        record["chat_id"] = "@Cubaton_Music"
        with self.assertRaises(AudioReplacementError):
            build_edit_request(record, audio_bytes=b"ID3x", metadata={"duration_seconds": 180})

    def test_rejects_partial_legacy_publication(self):
        record = private_record()
        record["preview"] = {"status": "pending", "message_id": None}
        with self.assertRaises(AudioReplacementError):
            build_edit_request(record, audio_bytes=b"ID3x", metadata={"duration_seconds": 180})

    def test_rejects_rich_record_without_persisted_layout(self):
        record = private_record(cover_id=200, preview_id=200)
        with self.assertRaises(AudioReplacementError):
            build_edit_request(record, audio_bytes=b"ID3x", metadata={"duration_seconds": 180})

    def test_match_reply_reports_success_only_after_edit(self):
        result = {"status": "matched", "match": {
            "title": "Canción propia", "artists": "Artista A", "duration_seconds": 180,
            "message_id": 101,
        }}
        self.assertIn("sustituido", format_match_reply(result, edited=True, publication_format="legacy"))
        self.assertNotIn("sustituido", format_match_reply(result))

    def test_ambiguous_reply_says_no_edit(self):
        reply = format_match_reply({"status": "ambiguous", "matches": [
            {"title": "A", "artists": "Artist A", "message_id": 1},
            {"title": "B", "artists": "Artist B", "message_id": 2},
        ]})
        self.assertIn("No editaré ninguna", reply)


if __name__ == "__main__":
    unittest.main()
