import unittest

from telegram_audio_replacement import detect_publication_format
from telegram_rich_message import build_rich_message


class RichMessageWithoutPreviewTest(unittest.TestCase):
    def test_builder_creates_rich_message_without_audio_block(self):
        song = {
            "titulo": "Tema de prueba",
            "artistas": "Artista de prueba",
            "nombre_publicacion": "Lanzamiento de prueba",
            "duracion_segundos": 180,
            "fecha_lanzamiento_deezer": "2026-12-17",
            "deezer_url": "https://www.deezer.com/track/123456",
        }
        rich = build_rich_message(song, None)
        self.assertTrue(rich["blocks"])
        self.assertFalse(any(block.get("type") == "audio" for block in rich["blocks"]))

    def test_no_preview_record_is_classified_as_rich(self):
        record = {
            "cover": {"status": "sent", "message_id": 123},
            "preview": {"status": "not_available", "message_id": None},
            "rich_message": {"blocks": [{"type": "photo"}, {"type": "buttons"}]},
        }
        self.assertEqual(detect_publication_format(record), "rich")


if __name__ == "__main__":
    unittest.main()
