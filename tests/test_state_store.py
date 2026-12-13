import json
import tempfile
import unittest
from pathlib import Path

from state_store import SQLiteStateStore, StateStoreError


class SQLiteStateStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.db = self.root / "state.sqlite3"
        self.store = SQLiteStateStore(self.db)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_round_trip_preserves_unicode_and_nested_data(self):
        payload = {"version": 1, "songs": {"canción": {"message_id": 123}}}
        self.store.save_document("telegram_messages", payload)
        self.assertEqual(self.store.load_document("telegram_messages"), payload)

    def test_multiple_documents_are_saved_together(self):
        docs = {"releases": {"version": 3}, "telegram_messages": {"version": 1}}
        self.store.save_documents(docs)
        self.assertEqual(self.store.document_keys(), set(docs))
        self.assertEqual(self.store.load_document("releases"), docs["releases"])

    def test_legacy_json_is_imported_only_when_sqlite_key_is_missing(self):
        legacy = self.root / "legacy.json"
        legacy.write_text(json.dumps({"version": 1, "songs": {}}), encoding="utf-8")
        imported = self.store.load_document("telegram_messages", legacy_path=legacy)
        self.assertEqual(imported["version"], 1)
        self.store.save_document("telegram_messages", {"version": 2})
        self.assertEqual(
            self.store.load_document("telegram_messages", legacy_path=legacy)["version"],
            2,
        )
        self.assertEqual(json.loads(legacy.read_text(encoding="utf-8"))["version"], 1)

    def test_missing_document_without_legacy_file_returns_none(self):
        self.assertIsNone(self.store.load_document("missing"))

    def test_corrupt_sqlite_json_fails_closed(self):
        with self.store._connection() as connection:
            connection.execute(
                "INSERT INTO state_documents(document_key, payload) VALUES (?, ?)",
                ("broken", "{"),
            )
        with self.assertRaises(StateStoreError):
            self.store.load_document("broken")

    def test_non_object_payload_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.save_document("invalid", ["not", "an", "object"])


if __name__ == "__main__":
    unittest.main()
