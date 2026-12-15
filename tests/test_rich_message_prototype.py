import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from experiments.rich_message_prototype import (
    build_rich_message,
    send_rich_message_test,
)


SONG = {
    "titulo": "Rico y Suave",
    "artistas": "Bebeshito, Charly & Johayron",
    "album": "El Comboy EP 1",
    "fecha": "4/12/2026",
    "youtube_url": "https://music.youtube.com/watch?v=example",
}


class RichMessagePrototypeTests(unittest.TestCase):
    def test_builds_photo_audio_and_button_in_one_message(self):
        rich = build_rich_message(SONG)
        blocks = rich["blocks"]
        types = [block["type"] for block in blocks]

        self.assertEqual(types, ["photo", "paragraph", "paragraph", "paragraph", "paragraph", "audio", "buttons"])
        self.assertEqual(blocks[0]["photo"]["media"], "attach://cover")
        self.assertEqual(blocks[5]["audio"]["media"], "attach://audio")
        self.assertEqual(blocks[5]["audio"]["duration"], 30)
        self.assertEqual(
            blocks[6]["buttons"][0]["url"],
            SONG["youtube_url"],
        )

    def test_rejects_song_without_https_button(self):
        song = dict(SONG, youtube_url="http://insecure.example")
        with self.assertRaises(ValueError):
            build_rich_message(song)

    def test_refuses_production_channel(self):
        with self.assertRaises(ValueError):
            send_rich_message_test(
                chat_id="@Cubaton_Music",
                api_url="https://api.telegram.org/botTEST",
                cancion=SONG,
                cover_bytes=b"jpg",
                audio_bytes=b"audio",
                audio_extension="m4a",
                audio_mime="audio/mp4",
                session=Mock(),
            )

    def test_sends_one_multipart_rich_message_to_test_chat(self):
        session = Mock()
        session.post.return_value = SimpleNamespace(
            raise_for_status=Mock(),
            json=lambda: {"ok": True, "result": {"message_id": 987}},
        )

        result = send_rich_message_test(
            chat_id="-1001234567890",
            api_url="https://api.telegram.org/botTEST",
            cancion=SONG,
            cover_bytes=b"jpg-bytes",
            audio_bytes=b"audio-bytes",
            audio_extension="m4a",
            audio_mime="audio/mp4",
            session=session,
        )

        self.assertEqual(result["message_id"], 987)
        args, kwargs = session.post.call_args
        self.assertTrue(args[0].endswith("/sendRichMessage"))
        self.assertEqual(kwargs["data"]["chat_id"], "-1001234567890")
        rich = json.loads(kwargs["data"]["rich_message"])
        self.assertTrue(any(block["type"] == "audio" for block in rich["blocks"]))
        self.assertEqual(set(kwargs["files"]), {"cover", "audio"})


if __name__ == "__main__":
    unittest.main()
