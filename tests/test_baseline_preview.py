import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import baseline_preview


class BaselinePreviewTests(unittest.TestCase):
    def test_parses_valid_deezer_release_date(self):
        self.assertEqual(
            baseline_preview._fecha_valida({"release_date": "2026-12-01"}),
            baseline_preview.datetime(2026, 12, 1).date(),
        )

    def test_invalid_deezer_release_date_is_not_accepted(self):
        self.assertIsNone(
            baseline_preview._fecha_valida({"release_date": "unknown"})
        )

    def test_preview_selects_latest_deezer_album_and_keeps_its_tracklist_count(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 1, "title": "Álbum anterior", "release_date": "2025-12-01"},
            {"id": 2, "title": "Álbum más reciente", "release_date": "2026-12-01"},
        ]
        tracks = [{
            "id": "deezer:20",
            "titulo": "Tema de prueba",
            "artistas": "Artista",
            "tipo": "Album",
            "anio": "2026",
            "nombre_publicacion": "Álbum más reciente",
            "boton_url": "https://www.deezer.com/track/20",
            "portada_url": "https://cdn.example/cover.jpg",
        }]

        with (
            patch.object(baseline_preview, "ARTISTAS", [artist]),
            patch.object(baseline_preview.bot, "_albumes_deezer", return_value=albums),
            patch.object(baseline_preview.bot, "_canciones_de_album_deezer",
                         return_value=tracks) as fetch_tracks,
            patch.object(baseline_preview.bot, "obtener_lanzamientos_artista",
                         side_effect=AssertionError("YTM no se usa para detectar")),
            patch.object(baseline_preview.bot, "cargar_estado",
                         side_effect=AssertionError("No se lee estado persistente")),
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                baseline_preview.ejecutar()

        fetch_tracks.assert_called_once()
        self.assertEqual(fetch_tracks.call_args.args[2], 2)
        self.assertIn("2026-12-01", output.getvalue())
        self.assertIn("Tema de prueba", output.getvalue())
        self.assertIn('"fuente": "Deezer exclusivamente"', output.getvalue())

    def test_unknown_deezer_date_blocks_latest_release_selection(self):
        artist = {"nombre": "Artista", "deezer_id": "123"}
        albums = [
            {"id": 1, "title": "Álbum fechado", "release_date": "2026-12-01"},
            {"id": 2, "title": "Álbum sin fecha", "release_date": ""},
        ]
        with (
            patch.object(baseline_preview, "ARTISTAS", [artist]),
            patch.object(baseline_preview.bot, "_albumes_deezer", return_value=albums),
            patch.object(
                baseline_preview.bot,
                "_canciones_de_album_deezer",
                side_effect=AssertionError("No debe elegirse un álbum ambiguo"),
            ),
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                with self.assertRaises(SystemExit) as error:
                    baseline_preview.ejecutar()

        self.assertEqual(error.exception.code, 1)
        self.assertIn("sin fecha Deezer", output.getvalue())

    def test_artist_without_deezer_id_is_manual_review_without_ytm_fallback(self):
        with (
            patch.object(baseline_preview, "ARTISTAS", [{"nombre": "Dj Honda"}]),
            patch.object(baseline_preview.bot, "_albumes_deezer",
                         side_effect=AssertionError("No hay Deezer ID")),
            patch.object(baseline_preview.bot, "obtener_lanzamientos_artista",
                         side_effect=AssertionError("YTM no es detector")),
        ):
            output = io.StringIO()
            with redirect_stdout(output):
                with self.assertRaises(SystemExit) as error:
                    baseline_preview.ejecutar()

        self.assertIsNone(error.exception.code)
        self.assertIn('"estado": "revision_manual"', output.getvalue())
        self.assertIn('"motivo": "sin_perfil_deezer"', output.getvalue())
        self.assertIn('"artistas_revision_manual": 1', output.getvalue())


if __name__ == "__main__":
    unittest.main()
