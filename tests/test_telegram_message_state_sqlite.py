import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_message_state import TelegramMessageState


class TelegramMessageStateSQLiteTests(unittest.TestCase):
    def test_publication_state_survives_process_recreation_in_sqlite(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            database = root / "state.sqlite3"
            legacy = root / "telegram_messages.json"
            with patch.dict(os.environ, {
                "STATE_BACKEND": "sqlite",
                "SQLITE_STATE_PATH": str(database),
            }):
                first = TelegramMessageState(legacy)
                first.ensure_song(
                    "k:artist|track",
                    song_id="deezer:123",
                    title="Track",
                    artists="Artist",
                )
                first.mark_sending("k:artist|track", "cover")
                first.mark_sent("k:artist|track", "cover", 456)

                restarted = TelegramMessageState(legacy)
                self.assertEqual(
                    restarted.get_step("k:artist|track", "cover")["status"],
                    "sent",
                )
                self.assertEqual(
                    restarted.get_step("k:artist|track", "cover")["message_id"],
                    456,
                )
                self.assertEqual(restarted.pending_steps("k:artist|track"), ["preview"])
                self.assertFalse(legacy.exists())


if __name__ == "__main__":
    unittest.main()
