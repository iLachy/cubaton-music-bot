import json
import unittest

from telegram_audio_replacement import (
    AudioReplacementError,
    build_legacy_edit_request,
    build_rich_edit_request,
    detect_publication_format,
)


class PublicationFormatTests(unittest.TestCase):
    def test_distinct_ids_are_legacy(self):
        self.assertEqual(detect_publication_format({
            "cover": {"status": "sent", "message_id": 10},
            "preview": {"status": "sent", "message_id": 11},
        }), "legacy")

    def test_same_id_is_rich(self):
        self.assertEqual(detect_publication_format({
            "cover": {"status": "sent", "message_id": 10},
            "preview": {"status": "sent", "message_id": 10},
        }), "rich")

    def test_rich_without_preview_is_supported_when_structure_is_saved(self):
        self.assertEqual(detect_publication_format({
            "cover": {"status": "sent", "message_id": 12},
            "preview": {"status": "not_available", "message_id": None},
            "rich_message": {"blocks": [{"type": "photo"}]},
        }), "rich")

    def test_unknown_or_unconfirmed_records_fail_closed(self):
        for record in (
            {},
            {"cover": {"status": "sent", "message_id": 10}, "preview": {"status": "unknown", "message_id": 11}},
            {"cover": {"status": "sent", "message_id": 10}, "preview": {"status": "sent", "message_id": None}},
        ):
            with self.subTest(record=record), self.assertRaises(AudioReplacementError):
                detect_publication_format(record)


class LegacyReplacementPayloadTests(unittest.TestCase):
    def test_replaces_audio_caption_and_keeps_existing_keyboard_untouched(self):
        request = build_legacy_edit_request(
            chat_id=-100123,
            message_id=77,
            title="Track",
            artists="Artist",
            duration_seconds=188,
            audio_bytes=b"mp3-data",
        )
        media = json.loads(request["data"]["media"])
        self.assertEqual(request["method"], "editMessageMedia")
        self.assertEqual(media["type"], "audio")
        self.assertEqual(media["media"], "attach://full_track")
        self.assertEqual(media["caption"], "Audio oficial")
        self.assertEqual(media["duration"], 188)
        self.assertNotIn("reply_markup", request["data"])
        self.assertEqual(request["files"]["full_track"][1], b"mp3-data")

    def test_rejects_invalid_audio(self):
        with self.assertRaises(AudioReplacementError):
            build_legacy_edit_request(
                chat_id=-100123, message_id=77, title="Track", artists="Artist",
                duration_seconds=188, audio_bytes=b"",
            )


class RichReplacementPayloadTests(unittest.TestCase):
    def test_changes_only_audio_block_and_caption(self):
        original = {
            "blocks": [
                {"type": "photo", "photo": [
                    {"file_id": "cover-file-small", "width": 100, "height": 100},
                    {"file_id": "cover-file-large", "width": 1000, "height": 1000},
                ]},
                {"type": "pullquote", "text": "🎵 Track"},
                {
                    "type": "audio",
                    "audio": {"type": "audio", "media": "attach://audio", "title": "Track", "performer": "Artist", "duration": 30},
                    "caption": {"text": {"type": "subscript", "text": {"type": "superscript", "text": "Preview oficial"}}},
                },
                {"type": "buttons", "align": "center", "buttons": [{"text": "Deezer", "url": "https://deezer.com"}]},
            ]
        }
        request = build_rich_edit_request(
            chat_id=-100123, message_id=77, rich_message=original,
            title="Track", artists="Artist", duration_seconds=188,
            audio_bytes=b"full-mp3",
        )
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(request["method"], "editMessageText")
        self.assertEqual(updated["blocks"][0], {
            "type": "photo",
            "photo": {"type": "photo", "media": "cover-file-large"},
        })
        self.assertEqual(updated["blocks"][1], original["blocks"][1])
        self.assertEqual(updated["blocks"][3], original["blocks"][3])
        self.assertEqual(updated["blocks"][2]["audio"]["media"], "attach://full_track")
        self.assertEqual(updated["blocks"][2]["audio"]["duration"], 188)
        self.assertEqual(
            updated["blocks"][2]["caption"]["text"]["text"]["text"],
            "Audio oficial",
        )
        self.assertIn("Preview oficial", json.dumps(original, ensure_ascii=False))

    def test_converts_returned_photo_sizes_to_reusable_input_media(self):
        original = {
            "blocks": [
                {"type": "photo", "photo": [
                    {"file_id": "small-file", "width": 100, "height": 100},
                    {"file_id": "large-file", "width": 1000, "height": 1000},
                ]},
                {"type": "audio", "audio": {"file_id": "old-audio"}, "caption": {"text": "Preview oficial"}},
            ]
        }
        request = build_rich_edit_request(
            chat_id=-100123, message_id=77, rich_message=original,
            title="Track", artists="Artist", duration_seconds=188,
            audio_bytes=b"full-mp3",
        )
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(updated["blocks"][0]["photo"], {
            "type": "photo", "media": "large-file"
        })
        self.assertEqual(original["blocks"][0]["photo"][0]["file_id"], "small-file")

    def test_rejects_returned_photo_without_reusable_file_id(self):
        original = {
            "blocks": [
                {"type": "photo", "photo": [{"file_unique_id": "not-reusable"}]},
                {"type": "audio", "audio": {}, "caption": {}},
            ]
        }
        with self.assertRaises(AudioReplacementError):
            build_rich_edit_request(
                chat_id=-100123, message_id=77, rich_message=original,
                title="Track", artists="Artist", duration_seconds=188,
                audio_bytes=b"full-mp3",
            )

    def test_inserts_audio_block_when_rich_message_has_no_preview(self):
        original = {
            "blocks": [
                {"type": "photo", "photo": [{"file_id": "cover-file", "width": 800, "height": 800}]},
                {"type": "pullquote", "text": "🎵 Track"},
                {"type": "divider"},
                {"type": "paragraph", "text": "Editorial metadata"},
                {"type": "divider"},
                {"type": "buttons", "buttons": [{"text": "Deezer", "url": "https://deezer.com"}]},
                {"type": "divider"},
                {"type": "buttons", "buttons": [{"text": "Cubaton Music", "url": "https://t.me/Cubaton_Music"}]},
            ]
        }
        request = build_rich_edit_request(
            chat_id=-100123, message_id=77, rich_message=original,
            title="Track", artists="Artist", duration_seconds=188,
            audio_bytes=b"full-mp3",
        )
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(
            [b["type"] for b in updated["blocks"]],
            ["photo", "pullquote", "divider", "paragraph", "divider", "audio", "buttons", "divider", "buttons"],
        )
        self.assertEqual(updated["blocks"][5]["audio"]["media"], "attach://full_track")
        self.assertEqual(updated["blocks"][5]["caption"]["text"]["text"]["text"], "Audio oficial")
        self.assertEqual(updated["blocks"][6], original["blocks"][5])
        self.assertEqual(updated["blocks"][8], original["blocks"][7])
        self.assertEqual(original["blocks"][-1]["type"], "buttons")

    def test_reconstructed_cover_attachment_is_included_as_multipart_file(self):
        original = {
            "blocks": [
                {"type": "photo", "photo": {"type": "photo", "media": "attach://cover"}},
                {"type": "pullquote", "text": "🎵 Track"},
                {"type": "divider"},
            ]
        }
        cover_file = ("cover.jpg", b"jpeg-data", "image/jpeg")
        request = build_rich_edit_request(
            chat_id=-100123, message_id=77, rich_message=original,
            title="Track", artists="Artist", duration_seconds=188,
            audio_bytes=b"full-mp3", cover_file=cover_file,
        )
        updated = json.loads(request["data"]["rich_message"])
        self.assertEqual(updated["blocks"][0]["photo"]["media"], "attach://cover")
        self.assertEqual(request["files"]["cover"], cover_file)
        self.assertEqual(request["files"]["full_track"][1], b"full-mp3")

    def test_reconstructed_cover_requires_valid_upload(self):
        original = {"blocks": [{"type": "photo", "photo": {"type": "photo", "media": "attach://cover"}}]}
        with self.assertRaises(AudioReplacementError):
            build_rich_edit_request(
                chat_id=-100123, message_id=77, rich_message=original,
                title="Track", artists="Artist", duration_seconds=188,
                audio_bytes=b"full-mp3",
            )

    def test_rejects_multiple_audio_blocks(self):
        for rich_message in ({"blocks": [{"type": "audio"}, {"type": "audio"}]},):
            with self.subTest(rich_message=rich_message), self.assertRaises(AudioReplacementError):
                build_rich_edit_request(
                    chat_id=-100123, message_id=77, rich_message=rich_message,
                    title="Track", artists="Artist", duration_seconds=188,
                    audio_bytes=b"full-mp3",
                )


if __name__ == "__main__":
    unittest.main()
