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
