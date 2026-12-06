import unittest

from release_link_resolver import resolver_enlace_ytmusic


def respuesta_match(
    url="https://music.youtube.com/watch?v=yt-123",
    video_id="yt-123",
    resultados=None,
):
    if resultados is None:
        resultados = [
            {
                "video_id": video_id,
                "score": 0.94,
                "version_compatible": True,
                "disponible": True,
            }
        ]
    return {
        "ok": True,
        "data": {
            "encontrado": True,
            "youtube_music_url": url,
            "video_id": video_id,
            "mejor_puntuacion": 0.94,
            "resultados": resultados,
        },
    }


class ReleaseLinkResolverTests(unittest.TestCase):
    def setUp(self):
        self.cancion = {
            "fuente": "deezer",
            "titulo": "Tema nuevo",
            "artistas": "Artista Uno, Artista Dos",
            "boton_texto": "▶️ Escuchar en Deezer",
            "boton_url": "https://www.deezer.com/track/456",
            "video_id": "deezer456",
        }

    def test_prefers_ytmusic_and_preserves_deezer_fallback(self):
        llamadas = []

        def buscar(*args):
            llamadas.append(args)
            return respuesta_match()

        resultado = resolver_enlace_ytmusic(self.cancion, buscar=buscar)

        self.assertEqual(resultado["boton_url"], "https://music.youtube.com/watch?v=yt-123")
        self.assertEqual(resultado["boton_texto"], "▶️ Escuchar en YouTube Music")
        self.assertEqual(resultado["deezer_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["video_id_ytmusic"], "yt-123")
        self.assertEqual(resultado["resolucion_ytmusic"], "coincidencia")
        self.assertEqual(llamadas[0][0:2], ("Tema nuevo", ["Artista Uno", "Artista Dos"]))
        self.assertEqual(self.cancion["boton_url"], "https://www.deezer.com/track/456")

    def test_keeps_deezer_when_no_match(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: {"ok": True, "data": {"encontrado": False}},
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["boton_texto"], "▶️ Escuchar en Deezer")
        self.assertEqual(resultado["resolucion_ytmusic"], "sin_coincidencia")

    def test_rejects_match_without_valid_ytm_url(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match("https://example.com/watch?v=bad"),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "resultado_invalido")

    def test_rejects_match_without_video_id(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(video_id=None),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "resultado_invalido")

    def test_rejects_url_when_video_id_does_not_match_query_parameter(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(
                url="https://music.youtube.com/watch?v=other-video",
                video_id="yt-123",
            ),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "resultado_invalido")

    def test_rejects_duplicate_video_query_parameters(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(
                url="https://music.youtube.com/watch?v=yt-123&v=other-video",
                video_id="yt-123",
            ),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "resultado_invalido")

    def test_keeps_deezer_when_candidates_are_tied(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(
                resultados=[
                    {"video_id": "yt-123", "score": 0.94, "version_compatible": True, "disponible": True},
                    {"video_id": "yt-456", "score": 0.94, "version_compatible": True, "disponible": True},
                ],
            ),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "coincidencia_ambigua_o_no_verificable")

    def test_keeps_deezer_when_candidate_scores_are_too_close(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(
                resultados=[
                    {"video_id": "yt-123", "score": 0.94, "version_compatible": True, "disponible": True},
                    {"video_id": "yt-456", "score": 0.89, "version_compatible": True, "disponible": True},
                ],
            ),
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "coincidencia_ambigua_o_no_verificable")

    def test_accepts_candidate_when_score_margin_is_sufficient(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: respuesta_match(
                resultados=[
                    {"video_id": "yt-123", "score": 0.94, "version_compatible": True, "disponible": True},
                    {"video_id": "yt-456", "score": 0.85, "version_compatible": True, "disponible": True},
                ],
            ),
        )
        self.assertEqual(resultado["boton_url"], "https://music.youtube.com/watch?v=yt-123")
        self.assertEqual(resultado["resolucion_ytmusic"], "coincidencia")

    def test_keeps_deezer_on_search_error(self):
        def buscar(*args):
            raise TimeoutError("temporal")

        resultado = resolver_enlace_ytmusic(self.cancion, buscar=buscar)
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "error")

    def test_does_not_search_non_deezer_songs(self):
        cancion = {**self.cancion, "fuente": "ytmusic"}
        resultado = resolver_enlace_ytmusic(
            cancion,
            buscar=lambda *args: self.fail("No debe buscar YTM para canciones YTM"),
        )
        self.assertEqual(resultado, cancion)

    def test_missing_source_metadata_keeps_original_link(self):
        cancion = {**self.cancion, "artistas": ""}
        resultado = resolver_enlace_ytmusic(
            cancion,
            buscar=lambda *args: self.fail("No debe buscar sin artistas"),
        )
        self.assertEqual(resultado["boton_url"], self.cancion["boton_url"])
        self.assertEqual(resultado["resolucion_ytmusic"], "datos_insuficientes")

    def test_missing_candidate_diagnostics_fails_closed(self):
        resultado = resolver_enlace_ytmusic(
            self.cancion,
            buscar=lambda *args: {
                "ok": True,
                "data": {
                    "encontrado": True,
                    "youtube_music_url": "https://music.youtube.com/watch?v=yt-123",
                    "video_id": "yt-123",
                },
            },
        )
        self.assertEqual(resultado["boton_url"], "https://www.deezer.com/track/456")
        self.assertEqual(resultado["resolucion_ytmusic"], "coincidencia_ambigua_o_no_verificable")


if __name__ == "__main__":
    unittest.main()
