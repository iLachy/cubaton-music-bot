import unittest
from unittest.mock import patch

import release_policy_dry_run as audit


class ReleasePolicyDryRunTests(unittest.TestCase):
    def song(self, **overrides):
        data = {
            "id": "video:one",
            "titulo": "Canción de prueba",
            "artistas": "Artista de prueba",
            "anio": "2026",
            "fecha_lanzamiento_deezer": "2026-01-01",
            "fuente": "deezer",
            "tipo": "Single",
            "artista_monitorizado": "Artista de prueba",
        }
        data.update(overrides)
        return data

    def test_current_year_release_is_included(self):
        result = audit.clasificar_canciones([self.song()], "Artista de prueba", 2026)
        self.assertEqual(result["conteos"]["incluir"], 1)

    def test_old_release_is_excluded(self):
        result = audit.clasificar_canciones(
            [self.song(anio="2025", fecha_lanzamiento_deezer="2025-01-01")], "Artista de prueba", 2026
        )
        self.assertEqual(result["conteos"]["excluir"], 1)

    def test_unknown_year_is_manual_review(self):
        result = audit.clasificar_canciones(
            [self.song(anio="", fecha_lanzamiento_deezer="")], "Artista de prueba", 2026
        )
        self.assertEqual(result["conteos"]["revision_manual"], 1)

    def test_wrong_artist_is_manual_review(self):
        result = audit.clasificar_canciones(
            [self.song(artistas="Otro artista")], "Artista de prueba", 2026
        )
        self.assertEqual(result["conteos"]["revision_manual"], 1)

    def test_album_uses_release_year_not_track_original_year(self):
        result = audit.clasificar_canciones(
            [self.song(anio="2026", fecha_lanzamiento_deezer="2026-04-01", tipo="Album", fecha_pista_original="2021")],
            "Artista de prueba",
            2026,
        )
        self.assertEqual(result["conteos"]["incluir"], 1)
        self.assertTrue(result["canciones"]["incluir"][0]["incluir_tracklist_completo"])

    def test_duplicate_source_id_is_counted_once(self):
        duplicate = self.song()
        result = audit.clasificar_canciones(
            [self.song(), duplicate], "Artista de prueba", 2026
        )
        self.assertEqual(result["conteos"]["incluir"], 1)

    def test_deezer_old_album_is_excluded_before_track_lookup(self):
        artist = {"nombre": "Artista de prueba", "deezer_id": "123"}
        with patch.object(audit.bot, "_albumes_deezer", return_value=[
            {"id": 1, "title": "Antiguo", "release_date": "2025-10-01", "record_type": "album"}
        ]), patch.object(audit.bot, "_canciones_de_album_deezer") as tracks:
            result = audit.auditar_deezer(artist, 2026)
        self.assertEqual(result["albumes"]["excluir"], 1)
        tracks.assert_not_called()

    def test_deezer_unknown_date_is_manual_review(self):
        artist = {"nombre": "Artista de prueba", "deezer_id": "123"}
        with patch.object(audit.bot, "_albumes_deezer", return_value=[
            {"id": 2, "title": "Sin fecha", "release_date": "", "record_type": "album"}
        ]), patch.object(audit.bot, "_canciones_de_album_deezer") as tracks:
            result = audit.auditar_deezer(artist, 2026)
        self.assertEqual(result["albumes"]["revision_manual"], 1)
        tracks.assert_not_called()

    def test_deezer_current_album_fetches_whole_tracklist(self):
        artist = {"nombre": "Artista de prueba", "deezer_id": "123"}
        tracks_data = [self.song(tipo="Album")]
        with patch.object(audit.bot, "_albumes_deezer", return_value=[
            {"id": 3, "title": "Nuevo", "release_date": "2026-04-01", "record_type": "album"}
        ]), patch.object(audit.bot, "_canciones_de_album_deezer", return_value=tracks_data) as tracks:
            result = audit.auditar_deezer(artist, 2026)
        self.assertEqual(result["albumes"]["incluir"], 1)
        tracks.assert_called_once()
        self.assertEqual(result["pistas"]["conteos"]["incluir"], 1)

    def test_report_uses_deezer_only_and_never_starts_ytmusic(self):
        artist = {"nombre": "Artista de prueba", "deezer_id": "123"}
        tracks = [self.song(fecha_lanzamiento_deezer="2026-02-01")]
        with (
            patch.object(audit, "ARTISTAS", [artist]),
            patch.object(
                audit.bot, "obtener_lanzamientos_artista",
                side_effect=AssertionError("YTM no detecta lanzamientos"),
            ),
            patch.object(audit.bot, "_albumes_deezer", return_value=[
                {"id": 9, "title": "Nuevo", "release_date": "2026-02-01", "record_type": "single"}
            ]),
            patch.object(audit.bot, "_canciones_de_album_deezer", return_value=tracks),
        ):
            report = audit.ejecutar(2026)

        self.assertEqual(report["fuente_deteccion"], "Deezer exclusivamente")
        self.assertEqual(
            report["fuente_fecha_lanzamiento"],
            "Deezer release_date exclusivamente",
        )
        self.assertEqual(report["resumen"]["deezer_incluir"], 1)
        self.assertNotIn("ytmusic", report["artistas"]["Artista de prueba"])
        self.assertFalse(report["garantias"]["ytmusic_usado_para_deteccion"])

    def test_artist_without_deezer_id_is_manual_review_and_kept_in_roster(self):
        artist = {"nombre": "Dj Honda"}
        with patch.object(audit.bot, "_albumes_deezer",
                          side_effect=AssertionError("No hay ID; no consultar")):
            result = audit.auditar_deezer(artist, 2026)
        self.assertEqual(result["estado"], "revision_manual")
        self.assertEqual(result["motivo"], "sin_perfil_deezer")
        self.assertIn("conservado en el monitoreo", result["detalle"])

    def test_report_lists_artists_without_deezer_as_manual_review(self):
        artist = {"nombre": "Dj Honda"}
        with patch.object(audit, "ARTISTAS", [artist]):
            report = audit.ejecutar(2026)
        self.assertEqual(report["artistas_revision_manual"], ["Dj Honda"])
        self.assertEqual(report["resumen"]["artistas_revision_manual_sin_deezer"], 1)
        self.assertEqual(report["artistas"]["Dj Honda"]["deezer"]["estado"], "revision_manual")


if __name__ == "__main__":
    unittest.main()
