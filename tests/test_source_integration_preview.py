import unittest
from unittest.mock import Mock, patch

import bot
from bot import crear_cancion_desde_track

from source_integration_preview import (
    comparar_catalogos,
    _problemas_deezer,
    seleccionar_artistas,
    resumir_catalogo_global,
    seleccionar_muestra_resolver,
)


class SourceIntegrationPreviewTests(unittest.TestCase):
    def test_loads_annual_history_and_rejects_wrong_year(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from source_integration_preview import cargar_historial_anual
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "releases.json"
            path.write_text(json.dumps({"version": 3, "year": 2026, "tracks": ["deezer:1", "deezer:2"], "albums": []}), encoding="utf-8")
            self.assertEqual(cargar_historial_anual(path, 2026), {"deezer:1", "deezer:2"})
            with self.assertRaisesRegex(ValueError, "corresponde a 2026"):
                cargar_historial_anual(path, 2027)

    def test_audit_separates_registered_tracks_from_new_candidates(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from source_integration_preview import ejecutar
        artist = {"nombre": "Artista Uno", "deezer_id": "123"}
        songs = [{"id": "deezer:old", "titulo": "Ya publicada", "artista_monitorizado": "Artista Uno", "anio": "2026", "fecha_lanzamiento_deezer": "2026-01-01", "fuente": "deezer"}, {"id": "deezer:new", "titulo": "Nueva", "artista_monitorizado": "Artista Uno", "anio": "2026", "fecha_lanzamiento_deezer": "2026-12-01", "fuente": "deezer"}]
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "releases.json"
            path.write_text(json.dumps({"version": 3, "year": 2026, "tracks": ["deezer:old"], "albums": []}), encoding="utf-8")
            with patch("source_integration_preview.ARTISTAS", [artist]), patch("bot.buscar_lanzamientos_deezer", return_value=songs), patch("source_integration_preview.resolver_enlace_ytmusic", side_effect=lambda song: {**song, "resolucion_ytmusic": "sin_coincidencia"}):
                report = ejecutar(10, None, 2026, path)
        self.assertEqual(report["resumen"]["deezer_ya_registradas"], 1)
        self.assertEqual(report["resumen"]["deezer_candidatas_nuevas"], 1)
        self.assertEqual(report["comparacion_historial"]["candidatas_nuevas"][0]["id"], "deezer:new")
        self.assertEqual(report["resumen"]["muestra_resolver_intentada"], 1)
        self.assertTrue(report["garantias"]["estado_leido_solo_lectura"])

    def test_deezer_diagnostics_keep_http_json_and_api_errors(self):
        output = "\n".join([
            "  Deezer: error HTTP consultando /artist/268432602/albums: Timeout",
            "  Deezer: respuesta no JSON en /artist/268432602/albums (HTTP 503, Content-Type: text/html); cuerpo='<html>busy</html>'",
            "  Deezer: /artist/268432602/albums devolvió error (HTTP 200): {'code': 4}",
            "  Deezer: no se pudo leer el catálogo de Kaly Y Kowa.",
            "  Deezer: 12 canción(es) candidata(s).",
        ])
        diagnosticos = _problemas_deezer(output)
        self.assertEqual(len(diagnosticos), 4)
        self.assertIn("HTTP consultando", diagnosticos[0])
        self.assertIn("HTTP 503", diagnosticos[1])
        self.assertIn("code", diagnosticos[2])
        self.assertIn("Kaly Y Kowa", diagnosticos[3])

    def test_selects_one_artist_case_insensitively(self):
        artists = [{"nombre": "Bebeshito"}, {"nombre": "Dany Ome"}]
        self.assertEqual(seleccionar_artistas(artists, "bebeshito"), [{"nombre": "Bebeshito"}])

    def test_unknown_artist_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "Artista no configurado"):
            seleccionar_artistas([{"nombre": "Bebeshito"}], "Inventado")

    def test_artist_selection_accepts_ampersand_or_y(self):
        artists = [{"nombre": "Charly & Johayron"}, {"nombre": "Dany Ome"}]
        self.assertEqual(
            seleccionar_artistas(artists, "Charly y Johayron"),
            [{"nombre": "Charly & Johayron"}],
        )
        self.assertEqual(
            seleccionar_artistas(artists, "CHARLY & JOHAYRON"),
            [{"nombre": "Charly & Johayron"}],
        )

    def test_artist_selection_rejects_ambiguous_normalized_names(self):
        artists = [{"nombre": "A & B"}, {"nombre": "A y B"}]
        with self.assertRaisesRegex(ValueError, "Nombre de artista ambiguo"):
            seleccionar_artistas(artists, "A y B")

    def test_matches_same_song_across_sources_with_different_ids(self):
        ytm = [{
            "id": "video:yt-1",
            "titulo": "Tema Nuevo",
            "artistas": "Artista Uno",
            "artista_monitorizado": "Artista Uno",
            "anio": "2026",
        }]
        deezer = [{
            "id": "deezer:dz-1",
            "titulo": "Tema Nuevo",
            "artistas": "Artista Uno, Invitado",
            "artista_monitorizado": "Artista Uno",
            "anio": "2026",
            "fuente": "deezer",
        }]
        resultado = comparar_catalogos(ytm, deezer)
        self.assertEqual(len(resultado["coincidencias"]), 1)
        self.assertEqual(resultado["coincidencias"][0]["ytmusic"]["id"], "video:yt-1")
        self.assertEqual(resultado["solo_deezer"], [])

    def test_singles_summary_browse_ids_are_used_without_pagination_handles(self):
        from contextlib import redirect_stdout
        from io import StringIO

        ytmusic = Mock()
        ytmusic.get_artist.return_value = {
            "singles": {
                "results": [{
                    "browseId": "MPREb_single_2026",
                    "title": "Single visible",
                    "year": "2026",
                }]
            },
            "albums": {"results": []},
        }
        ytmusic.get_album.return_value = {
            "type": "Single",
            "year": "2026",
            "tracks": [{
                "videoId": "video-single-2026",
                "title": "Single visible",
                "artists": [{"name": "Artista Uno"}],
            }],
        }

        output = StringIO()
        with redirect_stdout(output):
            canciones = bot.obtener_lanzamientos_artista(
                ytmusic,
                {"nombre": "Artista Uno", "channel_id": "UCartist"},
            )

        self.assertEqual(len(canciones), 1)
        self.assertEqual(canciones[0]["video_id"], "video-single-2026")
        self.assertEqual(canciones[0]["anio"], "2026")
        self.assertIn("el catálogo puede seguir incompleto", output.getvalue())
        ytmusic.get_album.assert_called_once_with("MPREb_single_2026")

    def test_identifies_ytmusic_only_tracks(self):
        ytm = [
            {"id": "video:yt-1", "titulo": "Tema A", "artista_monitorizado": "Artista Uno"},
            {"id": "video:yt-2", "titulo": "Tema B", "artista_monitorizado": "Artista Uno"},
        ]
        deezer = [
            {"id": "deezer:dz-1", "titulo": "Tema A", "artista_monitorizado": "Artista Uno"},
        ]
        resultado = comparar_catalogos(ytm, deezer)
        self.assertEqual([c["titulo"] for c in resultado["solo_ytmusic"]], ["Tema B"])
        self.assertEqual(resultado["solo_deezer"], [])

    def test_ytmusic_only_comparison_uses_normalized_title_and_artist(self):
        ytm = [
            {"id": "video:yt-1", "titulo": "Tema Nuevo (feat. Invitado)", "artista_monitorizado": "Artista Uno"},
        ]
        deezer = [
            {"id": "deezer:dz-1", "titulo": "Tema Nuevo", "artista_monitorizado": "Artista Uno"},
        ]
        resultado = comparar_catalogos(ytm, deezer)
        self.assertEqual(resultado["solo_ytmusic"], [])

    def test_keeps_different_titles_as_deezer_only(self):
        ytm = [{
            "id": "video:yt-1",
            "titulo": "Tema A",
            "artista_monitorizado": "Artista Uno",
        }]
        deezer = [{
            "id": "deezer:dz-1",
            "titulo": "Tema B",
            "artista_monitorizado": "Artista Uno",
        }]
        resultado = comparar_catalogos(ytm, deezer)
        self.assertEqual(resultado["coincidencias"], [])
        self.assertEqual(len(resultado["solo_deezer"]), 1)

    def test_global_summary_counts_shared_deezer_track_once(self):
        songs = [
            {"id": "deezer:123", "titulo": "Tema", "artista_monitorizado": "Artista Uno"},
            {"id": "deezer:123", "titulo": "Tema", "artista_monitorizado": "Artista Dos"},
        ]
        summary = resumir_catalogo_global(songs)
        self.assertEqual(summary["asociaciones_por_artista"], 2)
        self.assertEqual(summary["pistas_unicas_por_id"], 1)
        self.assertEqual(summary["asociaciones_duplicadas_por_id"], 1)
        self.assertEqual(summary["ids_compartidos_entre_artistas"], 1)
        self.assertEqual(
            summary["ejemplos_ids_repetidos"][0]["artistas_monitorizados"],
            ["Artista Dos", "Artista Uno"],
        )

    def test_global_summary_does_not_merge_different_track_ids_by_title(self):
        songs = [
            {"id": "deezer:123", "titulo": "Tema", "artista_monitorizado": "Artista Uno"},
            {"id": "deezer:456", "titulo": "Tema", "artista_monitorizado": "Artista Dos"},
        ]
        summary = resumir_catalogo_global(songs)
        self.assertEqual(summary["pistas_unicas_por_id"], 2)
        self.assertEqual(summary["asociaciones_duplicadas_por_id"], 0)
        self.assertEqual(summary["ids_compartidos_entre_artistas"], 0)

    def test_global_summary_separates_repeated_association_from_shared_artist_id(self):
        songs = [
            {"id": "deezer:123", "titulo": "Tema", "artista_monitorizado": "Artista Uno"},
            {"id": "deezer:123", "titulo": "Tema", "artista_monitorizado": "Artista Uno"},
        ]
        summary = resumir_catalogo_global(songs)
        self.assertEqual(summary["asociaciones_duplicadas_por_id"], 1)
        self.assertEqual(summary["ids_compartidos_entre_artistas"], 0)

    def test_global_summary_reports_missing_ids_without_merging_them(self):
        songs = [
            {"titulo": "Tema A", "artista_monitorizado": "Artista Uno"},
            {"titulo": "Tema A", "artista_monitorizado": "Artista Dos"},
        ]
        summary = resumir_catalogo_global(songs)
        self.assertEqual(summary["pistas_unicas_por_id"], 0)
        self.assertEqual(summary["pistas_sin_id"], 2)
        self.assertEqual(summary["asociaciones_duplicadas_por_id"], 0)

    def test_missing_video_id_is_reported_as_incomplete_track(self):
        from contextlib import redirect_stdout
        from io import StringIO

        output = StringIO()
        with redirect_stdout(output):
            song = crear_cancion_desde_track(
                {"title": "Tema sin ID"},
                "Artista Uno",
                "Single",
                "2026",
            )
        self.assertIsNone(song)
        self.assertIn("AVISO:", output.getvalue())
        self.assertIn("Tema sin ID", output.getvalue())
        self.assertIn("sin videoId", output.getvalue())

    def test_resolver_sample_includes_multiple_tracks_from_same_artist(self):
        songs = [
            {"id": "deezer:1", "artista_monitorizado": "Artista Uno", "titulo": "A"},
            {"id": "deezer:2", "artista_monitorizado": "Artista Uno", "titulo": "B"},
            {"id": "deezer:3", "artista_monitorizado": "Artista Dos", "titulo": "C"},
        ]
        muestra = seleccionar_muestra_resolver(songs, 10)
        self.assertEqual([s["titulo"] for s in muestra], ["A", "B", "C"])

    def test_resolver_sample_deduplicates_ids_and_respects_limit(self):
        songs = [
            {"id": "deezer:1", "artista_monitorizado": "Artista Uno", "titulo": "A"},
            {"id": "deezer:1", "artista_monitorizado": "Artista Dos", "titulo": "A"},
            {"id": "deezer:2", "artista_monitorizado": "Artista Uno", "titulo": "B"},
            {"id": "deezer:3", "artista_monitorizado": "Artista Tres", "titulo": "C"},
        ]
        muestra = seleccionar_muestra_resolver(songs, 2)
        self.assertEqual([s["titulo"] for s in muestra], ["A", "B"])
        self.assertEqual(seleccionar_muestra_resolver(songs, 0), [])


    @patch("bot.time.sleep")
    @patch("bot.requests.get")
    def test_deezer_non_json_response_logs_http_diagnostics(self, mock_get, _sleep):
        response = Mock()
        response.status_code = 502
        response.headers = {"Content-Type": "text/html"}
        response.text = "<html>upstream unavailable</html>"
        response.json.side_effect = ValueError("Expecting value")
        mock_get.return_value = response

        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with redirect_stdout(output):
            result = bot._deezer_get("/artist/95702072/albums")

        self.assertIsNone(result)
        diagnostic = output.getvalue()
        self.assertIn("HTTP 502", diagnostic)
        self.assertIn("Content-Type: text/html", diagnostic)
        self.assertIn("upstream unavailable", diagnostic)
        mock_get.assert_called_once()

    @patch("bot.time.sleep")
    @patch("bot.requests.get")
    def test_deezer_valid_json_response_keeps_existing_behavior(self, mock_get, _sleep):
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Type": "application/json"}
        response.json.return_value = {"data": [{"id": 123}]}
        mock_get.return_value = response

        self.assertEqual(
            bot._deezer_get("/artist/95702072/albums"),
            {"data": [{"id": 123}]},
        )

if __name__ == "__main__":
    unittest.main()
