import io
import unittest
from contextlib import redirect_stdout

import bot
from baseline_preview import _clave_orden, _problemas_catalogo, seleccionar_ultima


class BaselinePreviewTests(unittest.TestCase):
    def test_prefers_newer_year(self):
        songs = [
            {"id": "old", "anio": "2025", "tipo": "Single", "_orden_origen": 0},
            {"id": "new", "anio": "2026", "tipo": "Album", "_orden_origen": 8},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "new")

    def test_prefers_single_when_year_is_equal(self):
        songs = [
            {"id": "album", "anio": "2026", "tipo": "Album", "_orden_origen": 0},
            {"id": "single", "anio": "2026", "tipo": "Single", "_orden_origen": 5},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "single")

    def test_prefers_earlier_catalog_position_when_year_and_type_match(self):
        songs = [
            {"id": "later", "anio": "2026", "tipo": "Single", "_orden_origen": 3},
            {"id": "newest", "anio": "2026", "tipo": "Single", "_orden_origen": 0},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "newest")

    def test_unknown_year_sorts_below_known_year(self):
        songs = [
            {"id": "unknown", "anio": "", "tipo": "Single", "_orden_origen": 0},
            {"id": "known", "anio": "2025", "tipo": "Album", "_orden_origen": 9},
        ]
        self.assertEqual(seleccionar_ultima(songs)["id"], "known")

    def test_catalog_warnings_invalidate_audit(self):
        output = "Album: release -> 4 canciones\nAVISO: faltan browseId/params"
        self.assertEqual(len(_problemas_catalogo(output)), 1)

    def test_catalog_errors_invalidate_audit(self):
        output = 'ERROR obteniendo el single: "Unable to find musicShelfRenderer"'
        self.assertEqual(len(_problemas_catalogo(output)), 1)

    def test_error_word_inside_release_title_is_not_a_catalog_error(self):
        output = "Album: LA NOCHE ES OSCURA Y LLENA DE TERRORES -> 7 canciones"
        self.assertEqual(_problemas_catalogo(output), [])

    def test_catalog_diagnostics_may_be_indented(self):
        output = "  AVISO: catálogo incompleto\\n  ERROR obteniendo single"
        self.assertEqual(len(_problemas_catalogo(output)), 2)

    def test_new_source_warns_when_release_sections_cannot_be_fully_listed(self):
        class FakeYTMusic:
            def get_artist(self, channel_id):
                return {
                    "singles": {"results": [{"title": "Single reciente"}]},
                    "albums": {"results": [{"title": "Álbum reciente"}]},
                }

        output = io.StringIO()
        with redirect_stdout(output):
            songs = bot.obtener_lanzamientos_fuente_nueva(
                FakeYTMusic(), "channel-id", "Artista prueba", set()
            )

        self.assertEqual(songs, [])
        issues = _problemas_catalogo(output.getvalue())
        self.assertEqual(len(issues), 2)
        self.assertTrue(all("browseId/params" in issue for issue in issues))

    def test_songs_fallback_is_flagged_as_incomplete_for_baseline(self):
        class FakeYTMusic:
            def get_artist(self, channel_id):
                return {
                    "singles": {},
                    "albums": {},
                    "songs": {"browseId": "songs-playlist"},
                }

            def get_playlist(self, browse_id, limit=None):
                return {
                    "tracks": [{
                        "videoId": "video-1",
                        "title": "Tema de prueba",
                        "year": "2026",
                        "artists": [{"name": "Artista prueba"}],
                    }]
                }

        output = io.StringIO()
        with redirect_stdout(output):
            songs = bot.obtener_lanzamientos_fuente_nueva(
                FakeYTMusic(), "channel-id", "Artista prueba", set()
            )

        self.assertEqual(len(songs), 1)
        issues = _problemas_catalogo(output.getvalue())
        self.assertTrue(any("fallback Songs" in issue for issue in issues))

    def test_clean_catalog_has_no_issues(self):
        self.assertEqual(_problemas_catalogo("Album: release -> 4 canciones"), [])

    def test_artist_without_youtube_channel_is_pending_not_empty(self):
        original = list(bot.ARTISTAS)
        resolver_original = bot.resolver_handles_artistas
        ytmusic_original = bot.YTMusic
        try:
            bot.ARTISTAS[:] = [{"nombre": "Artista Deezer", "deezer_id": "123"}]
            bot.resolver_handles_artistas = lambda artists: artists
            bot.YTMusic = lambda: object()
            output = io.StringIO()
            with redirect_stdout(output):
                try:
                    import baseline_preview
                    baseline_preview.ejecutar()
                except SystemExit as error:
                    self.assertEqual(error.code, 0)
            self.assertIn('"estado": "pendiente_sin_canal_youtube"', output.getvalue())
            self.assertNotIn('"estado": "catalogo_vacio"', output.getvalue())
        finally:
            bot.ARTISTAS[:] = original
            bot.resolver_handles_artistas = resolver_original
            bot.YTMusic = ytmusic_original


if __name__ == "__main__":
    unittest.main()
