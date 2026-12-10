import json
import unittest
from unittest.mock import Mock, patch

import bot
import source_integration_preview as preview
from release_candidate_policy import evaluar_candidato
from release_year_policy import evaluar_lanzamiento


class FullSyntheticAuditFlowTests(unittest.TestCase):
    @staticmethod
    def song(track_id, title, year="2026", source="ytmusic", kind="Single",
             artist="Mauro y El Pitu", **extra):
        item = {
            "id": track_id,
            "titulo": title,
            "artistas": artist,
            "artista_monitorizado": "Mauro y El Pitu",
            "anio": year,
            "tipo": kind,
            "nombre_publicacion": "Disco nuevo" if kind == "Album" else "Single",
            "youtube_url": "https://music.youtube.com/watch?v=synthetic",
            "fuente": source,
        }
        item.update(extra)
        return item

    def test_inline_audit_discovers_only_in_deezer_then_resolves_ytm_button(self):
        artist = {
            "nombre": "Mauro y El Pitu",
            "channel_id": "UC_SYNTHETIC",
            "deezer_id": "123456",
        }
        deezer_tracks = [
            self.song("deezer:one", "Tema uno", source="deezer",
                      fecha_lanzamiento_deezer="2026-12-01"),
            self.song("deezer:two", "Tema dos", source="deezer",
                      fecha_lanzamiento_deezer="2026-12-02"),
        ]

        def fake_deezer_search(received_artist, in_memory_history):
            self.assertEqual(received_artist["deezer_id"], "123456")
            self.assertIsInstance(in_memory_history, set)
            self.assertIn("deezer:baseline-known", in_memory_history)
            return [dict(track) for track in deezer_tracks]

        def fake_resolver(track):
            return {
                **track,
                "resolucion_ytmusic": "coincidencia",
                "video_id_ytmusic": f"ytm-{track['id']}",
                "boton_url": f"https://music.youtube.com/watch?v=ytm-{track['id']}",
                "deezer_url": f"https://www.deezer.com/track/{track['id']}",
                "puntuacion_ytmusic": 0.99,
            }

        with (
            patch.object(preview, "ARTISTAS", [artist]),
            patch.object(preview, "cargar_historial_anual", return_value=({"deezer:baseline-known"}, set())),
            patch.object(bot, "buscar_lanzamientos_deezer",
                         side_effect=fake_deezer_search) as discover_deezer,
            patch.object(preview, "resolver_enlace_ytmusic",
                         side_effect=fake_resolver) as resolve_inline,
            patch.object(bot, "obtener_lanzamientos_artista",
                         side_effect=AssertionError("YTM no es detector")),
            patch.object(bot, "cargar_estado",
                         side_effect=AssertionError("No debe leerse el estado real")),
            patch.object(bot, "guardar_estado",
                         side_effect=AssertionError("No debe escribirse el estado real")),
            patch.object(bot.requests, "get") as http_get,
            patch.object(bot.requests, "post") as http_post,
        ):
            report = preview.ejecutar(
                limite_resolver=10,
                artista_nombre=None,
                anio=2026,
            )

        self.assertEqual(report["modo"], "solo_lectura")
        self.assertEqual(report["reglas"]["fuente_deteccion"],
                         "Deezer exclusivamente")
        self.assertEqual(report["resumen"]["deezer_candidatas_nuevas_tras_linea_base"], 2)
        self.assertEqual(report["resumen"]["ids_base_anual_cargados"], 1)
        self.assertEqual(report["resumen"]["muestra_resolver_intentada"], 2)
        self.assertEqual(report["resumen"]["resoluciones"], {"coincidencia": 2})
        self.assertEqual(len(report["catalogos"]["deezer"]), 2)
        self.assertNotIn("ytmusic", report["catalogos"])
        self.assertFalse(report["garantias"]["ytmusic_usado_para_deteccion"])
        discover_deezer.assert_called_once()
        self.assertEqual(resolve_inline.call_count, 2)
        http_get.assert_not_called()
        http_post.assert_not_called()

    def test_fake_publication_history_rejects_a_previously_seen_candidate(self):
        fake_history = {"deezer:already-known"}
        candidate = {
            "id": "deezer:already-known",
            "type": "Single",
            "release_date": "2026-12-08",
            "title": "Tema ya conocido",
            "artist": "Mauro y El Pitu",
        }
        result = evaluar_candidato(
            candidate,
            "Mauro y El Pitu",
            historial_ids=fake_history,
            current_year=2026,
        )
        self.assertEqual(result["decision"], "excluir")
        self.assertEqual(result["motivo"], "duplicado_en_historial_o_fuentes")
        self.assertEqual(fake_history, {"deezer:already-known"})

    def test_unknown_release_date_is_held_for_manual_review(self):
        result = evaluar_lanzamiento(
            {"type": "Single", "release_date": None},
            current_year=2026,
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "fecha_desconocida_o_invalida")


if __name__ == "__main__":
    unittest.main()
