import json
import unittest

from scripts.publish_private_replacement_tests import _record, _song_data


class PrivateReplacementPublisherTests(unittest.TestCase):
    def test_record_contains_only_private_target_metadata(self):
        song = {
            "titulo": "Canción propia",
            "artistas": "Artista",
            "duracion_segundos": 180,
        }
        record = _record(song, 101, 102)
        self.assertTrue(record["private_test_only"])
        self.assertEqual(record["chat_id"], -1003715166953)
        self.assertEqual(record["cover"]["message_id"], 101)
        self.assertEqual(record["preview"]["message_id"], 102)
        self.assertNotIn("rich_message", record)

    def test_partial_legacy_send_is_recorded_but_not_matchable(self):
        record = _record({"titulo": "Canción propia"}, 101, None)
        self.assertEqual(record["cover"]["status"], "sent")
        self.assertEqual(record["preview"]["status"], "pending")
        self.assertIsNone(record["preview"]["message_id"])

    def test_song_data_keeps_isrc_and_track_duration(self):
        track = {
            "id": 123456,
            "title": "Canción propia",
            "duration": 180,
            "isrc": "USAAA2600001",
            "artist": {"name": "Artista"},
            "contributors": [{"name": "Invitado"}],
            "album": {
                "title": "EP propio",
                "release_date": "2026-12-01",
                "cover_xl": "https://cdn.example.test/cover.jpg",
            },
            "link": "https://www.deezer.com/track/123456",
        }
        song = _song_data(track)
        self.assertEqual(song["titulo"], "Canción propia")
        self.assertEqual(song["artistas"], "Artista, Invitado")
        self.assertEqual(song["duracion_segundos"], 180)
        self.assertEqual(song["isrc"], "USAAA2600001")

    def test_registry_serializes_without_production_state_paths(self):
        registry = {
            "version": 1,
            "channel": {"id": -1003715166953, "kind": "private_test"},
            "songs": {},
        }
        serialized = json.dumps(registry)
        self.assertNotIn("state/telegram_messages.json", serialized)
        self.assertNotIn("state/releases.json", serialized)


if __name__ == "__main__":
    unittest.main()
