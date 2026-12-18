import unittest
from unittest.mock import patch

from fpsms_audio_intake import AudioIntakeService, intake_enabled


class FakeStore:
    def __init__(self, documents=None):
        self.documents = documents or {}

    def load_document(self, key):
        return self.documents.get(key)

    def save_document(self, key, payload):
        self.documents[key] = payload


class FpsmsAudioIntakeTests(unittest.TestCase):
    def make_service(self, store=None):
        service = AudioIntakeService(
            store=store or FakeStore(),
            token="test-token",
            allowed_user_id=12345,
        )
        calls = []

        def api(method, payload=None):
            calls.append((method, payload or {}))
            return None

        service._api = api
        service._send_text = lambda chat_id, text, reply_markup=None: calls.append(
            ("sendMessage", {"chat_id": chat_id, "text": text, "reply_markup": reply_markup})
        )
        service._answer_callback = lambda callback_id, text="": calls.append(
            ("answerCallbackQuery", {"callback_query_id": callback_id, "text": text})
        )
        return service, calls

    def test_intake_is_disabled_unless_explicitly_enabled(self):
        for value in (None, "", "false", "0", "no", "off"):
            self.assertFalse(intake_enabled(value))
        for value in ("true", "TRUE", "1", "yes", "on"):
            self.assertTrue(intake_enabled(value))

    def test_only_authorized_private_chat_is_accepted(self):
        valid = {"chat": {"type": "private", "id": 12345}, "from": {"id": 12345}}
        self.assertTrue(AudioIntakeService._authorized(valid, 12345))
        group = {"chat": {"type": "group", "id": 12345}, "from": {"id": 12345}}
        wrong_user = {"chat": {"type": "private", "id": 12345}, "from": {"id": 9}}
        self.assertFalse(AudioIntakeService._authorized(group, 12345))
        self.assertFalse(AudioIntakeService._authorized(wrong_user, 12345))

    def test_receive_command_only_offers_confirmation(self):
        service, calls = self.make_service()
        state = service._load_state()
        service._handle_update(
            {"message": {
                "chat": {"type": "private", "id": 12345},
                "from": {"id": 12345},
                "text": "/recibir_audio",
            }},
            state,
        )
        self.assertEqual(state["active_until"], 0)
        self.assertEqual(calls[-1][0], "sendMessage")
        keyboard = calls[-1][1]["reply_markup"]
        self.assertEqual(
            keyboard["inline_keyboard"][0][0]["callback_data"],
            "audio_intake_start",
        )

    def test_confirmation_starts_exactly_ten_minutes(self):
        store = FakeStore()
        service, calls = self.make_service(store)
        state = service._load_state()
        with patch("fpsms_audio_intake.time.time", return_value=1000):
            service._handle_update(
                {"callback_query": {
                    "id": "callback-1",
                    "from": {"id": 12345},
                    "data": "audio_intake_start",
                    "message": {"chat": {"type": "private", "id": 12345}},
                }},
                state,
            )
        self.assertEqual(state["active_until"], 1600)
        self.assertEqual(state["active_user_id"], 12345)
        self.assertEqual(store.documents["telegram_audio_intake"]["active_until"], state["active_until"])
        self.assertTrue(any(call[0] == "answerCallbackQuery" for call in calls))

    def test_replacement_reservation_blocks_duplicate_and_unknown_edits(self):
        store = FakeStore()
        service, _ = self.make_service(store)
        reserved, status = service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=99
        )
        self.assertTrue(reserved)
        self.assertIsNone(status)
        reserved_again, status = service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=100
        )
        self.assertFalse(reserved_again)
        self.assertEqual(status, "processing")

        service._mark_replacement_unknown("song-1", RuntimeError("timeout"))
        reserved_again, status = service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=101
        )
        self.assertFalse(reserved_again)
        self.assertEqual(status, "unknown")

    def test_retries_only_known_rich_failure_that_happened_before_telegram_edit(self):
        store = FakeStore()
        service, _ = self.make_service(store)
        service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=99
        )
        from fpsms_audio_intake import PRE_EDIT_RICH_ERROR
        service._mark_replacement_unknown("song-1", RuntimeError(PRE_EDIT_RICH_ERROR))

        reserved, status = service._reserve_replacement(
            "song-1",
            chat_id=-100123,
            message_id=456,
            update_id=100,
            allow_known_pre_edit_retry=True,
        )
        self.assertTrue(reserved)
        self.assertIsNone(status)
        entry = store.documents["telegram_audio_replacements"]["songs"]["song-1"]
        self.assertEqual(entry["status"], "processing")
        self.assertEqual(entry["message_id"], 456)

        # A different message is never eligible for this narrow recovery path.
        service._mark_replacement_unknown("song-1", RuntimeError("timeout"))
        reserved, status = service._reserve_replacement(
            "song-1",
            chat_id=-100123,
            message_id=456,
            update_id=101,
            allow_known_pre_edit_retry=True,
        )
        self.assertFalse(reserved)
        self.assertEqual(status, "unknown")

    def test_completed_rich_replacement_persists_snapshot_and_is_idempotent(self):
        import json
        store = FakeStore()
        service, _ = self.make_service(store)
        service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=99
        )
        rich_message = {"blocks": [{"type": "photo"}, {"type": "audio"}, {"type": "buttons"}]}
        request = {"data": {"rich_message": json.dumps(rich_message)}}
        service._complete_replacement(
            "song-1",
            publication_format="rich",
            request=request,
            chat_id=-100123,
            message_id=456,
            update_id=99,
        )
        saved = store.documents["telegram_audio_replacements"]["songs"]["song-1"]
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["rich_message"], rich_message)
        reserved, status = service._reserve_replacement(
            "song-1", chat_id=-100123, message_id=456, update_id=100
        )
        self.assertFalse(reserved)
        self.assertEqual(status, "completed")

    def test_interrupted_processing_state_recovers_as_unknown(self):
        store = FakeStore({
            "telegram_audio_replacements": {
                "version": 1,
                "songs": {"song-1": {"status": "processing"}},
            }
        })
        service, _ = self.make_service(store)
        recovered = service._load_replacement_state(recover_interrupted=True)
        self.assertEqual(recovered["songs"]["song-1"]["status"], "unknown")
        self.assertIn("revisión manual", recovered["songs"]["song-1"]["error"])

    def test_reconstructs_missing_rich_snapshot_when_preview_and_cover_share_id(self):
        song = {
            "titulo": "Track",
            "artistas": "Artist",
            "nombre_publicacion": "Album",
            "duracion_segundos": 188,
            "fecha_lanzamiento_deezer": "2026-12-01",
            "deezer_url": "https://www.deezer.com/track/123",
            "portada_url": "https://example.com/cover.jpg",
        }
        store = FakeStore({
            "telegram_messages": {
                "version": 1,
                "songs": {
                    "song-1": {
                        "song_data": song,
                        "cover": {"status": "sent", "message_id": 456},
                        "preview": {"status": "sent", "message_id": 456},
                    }
                },
            }
        })
        service, _ = self.make_service(store)
        records = service._publication_records()
        self.assertEqual(len(records), 1)
        rich = records[0][1]["rich_message"]
        self.assertTrue(any(block.get("type") == "audio" for block in rich["blocks"]))
        self.assertEqual(rich["blocks"][0]["photo"]["media"], "attach://cover")
        saved = store.documents["telegram_messages"]["songs"]["song-1"]
        self.assertEqual(saved["rich_message"], rich)
        self.assertIn("rich_message_recovered_at", saved)

    def test_reconstructs_no_preview_rich_only_with_explicit_format_marker(self):
        song = {
            "titulo": "Track",
            "artistas": "Artist",
            "nombre_publicacion": "Single",
            "duracion_segundos": 188,
            "portada_url": "https://example.com/cover.jpg",
        }
        store = FakeStore({
            "telegram_messages": {
                "version": 1,
                "songs": {
                    "rich": {
                        "song_data": song,
                        "publication_format": "rich",
                        "cover": {"status": "sent", "message_id": 456},
                        "preview": {"status": "not_available", "message_id": None},
                    },
                    "ambiguous-legacy": {
                        "song_data": song,
                        "cover": {"status": "sent", "message_id": 457},
                        "preview": {"status": "not_available", "message_id": None},
                    },
                },
            }
        })
        service, _ = self.make_service(store)
        records = service._publication_records()
        self.assertEqual([key for key, _ in records], ["rich"])
        rich = records[0][1]["rich_message"]
        self.assertFalse(any(block.get("type") == "audio" for block in rich["blocks"]))
        self.assertEqual(
            store.documents["telegram_messages"]["songs"]["rich"]["rich_message"],
            rich,
        )
        self.assertNotIn(
            "rich_message",
            store.documents["telegram_messages"]["songs"]["ambiguous-legacy"],
        )

    def test_stop_command_deactivates_session(self):
        service, calls = self.make_service()
        state = service._load_state()
        state["active_until"] = 9999999999
        state["active_user_id"] = 12345
        service._handle_update(
            {"message": {
                "chat": {"type": "private", "id": 12345},
                "from": {"id": 12345},
                "text": "/detener_audio",
            }},
            state,
        )
        self.assertEqual(state["active_until"], 0)
        self.assertIsNone(state["active_user_id"])
        self.assertIn("detenida", calls[-1][1]["text"])


if __name__ == "__main__":
    unittest.main()
