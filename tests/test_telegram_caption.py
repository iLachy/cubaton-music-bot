import unittest
from unittest.mock import patch

import bot


class TelegramCaptionTests(unittest.TestCase):
    def sample_song(self):
        return {
            "artistas": "Bebeshito, El Dany MG, DJ Honda",
            "titulo": "Rico Y Suave (Prod. by Dj Honda)",
            "nombre_publicacion": "El Comboy EP 1",
            "duracion_segundos": 170,
            "fecha_lanzamiento_deezer": "2026-12-04",
        }

    def test_caption_matches_requested_layout(self):
        self.assertEqual(
            bot._crear_caption_publicacion(self.sample_song()),
            (
                "🎤 Bebeshito, El Dany MG, DJ Honda\n"
                "\n"
                "<blockquote>🎵 <b>Rico Y Suave (Prod. by Dj Honda)</b></blockquote>\n"
                "📀 <i>El Comboy EP 1</i>\n"
                "\n"
                "⏳ 2:50\n"
                "📆 4/12/2026\n"
                "\n"
                "<b>@Cubaton_Music</b>"
            ),
        )

    def test_caption_escapes_user_supplied_text(self):
        song = self.sample_song()
        song["artistas"] = "Artista & Grupo"
        song["titulo"] = "Tema <Especial>"
        song["nombre_publicacion"] = "EP & Álbum"

        caption = bot._crear_caption_publicacion(song)

        self.assertIn("🎤 Artista &amp; Grupo", caption)
        self.assertIn("<b>Tema &lt;Especial&gt;</b>", caption)
        self.assertIn("<i>EP &amp; Álbum</i>", caption)

    def test_duration_formats_minutes_and_hours(self):
        self.assertEqual(bot._formatear_duracion_pista(170), "2:50")
        self.assertEqual(bot._formatear_duracion_pista("60"), "1:00")
        self.assertEqual(bot._formatear_duracion_pista(3723), "1:02:03")

    def test_missing_or_invalid_duration_is_rejected(self):
        for value in (None, "", 0, -1, "170.5", True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    bot._formatear_duracion_pista(value)

    def test_invalid_or_missing_release_date_is_rejected(self):
        for value in (None, "", "2026-13-04", "04/12/2026"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    bot._formatear_fecha_lanzamiento(value)

    def test_deezer_track_duration_and_album_release_date_are_preserved(self):
        album = {
            "record_type": "ep",
            "title": "El Comboy EP 1",
            "release_date": "2026-12-04",
            "cover_xl": "https://example.test/cover.jpg",
            "link": "https://www.deezer.com/album/500",
            "tracks": {"data": [{"id": 123, "title": "Rico Y Suave"}]},
        }
        track = {
            "id": 123,
            "title": "Rico Y Suave",
            "duration": 170,
            "link": "https://www.deezer.com/track/123",
            "contributors": [{"id": 102097852, "name": "Bebeshito"}],
        }

        with patch.object(bot, "_deezer_get", side_effect=[album, track]):
            songs = bot._canciones_de_album_deezer(
                "Bebeshito",
                "102097852",
                "500",
                {"id": "500", "title": "El Comboy EP 1"},
                set(),
            )

        self.assertEqual(len(songs), 1)
        self.assertEqual(songs[0]["duracion_segundos"], 170)
        self.assertEqual(songs[0]["fecha_lanzamiento_deezer"], "2026-12-04")


if __name__ == "__main__":
    unittest.main()
