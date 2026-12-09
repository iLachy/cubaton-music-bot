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

    def test_complete_report_uses_only_synthetic_sources_and_memory_history(self):
        artist = {
            "nombre": "Mauro y El Pitu",
            "channel_id": "UC_SYNTHETIC",
            "deezer_id": "123456",
        }
        ytm_tracks = [
            self.song(
                "video:mirala",
                "Mírala (feat. Invitado)",
                extra_source="ignored",
            ),
            self.song(
                "video:album-old-track",
                "Tema antiguo del disco",
                kind="Album",
                track_release_date="2022-04-01",
            ),
            self.song("video:old-single", "Single antiguo", year="2025"),
        ]
        deezer_tracks = [
            self.song("deezer:mirala", "Mírala", source="deezer"),
            self.song("deezer:remix", "Mírala Remix", source="deezer"),
            self.song("deezer:old", "Single antiguo", year="2025", source="deezer"),
        ]

        ytm_client = Mock()
        history_seen = {}

        def fake_deezer_search(received_artist, in_memory_history):
            self.assertEqual(received_artist["deezer_id"], "123456")
            self.assertIsInstance(in_memory_history, set)
            self.assertIn("base:deezer:123456", in_memory_history)
            history_seen["object"] = in_memory_history
            return [dict(track) for track in deezer_tracks]

        def fake_resolver(track):
            self.assertEqual(track["id"], "deezer:remix")
            return {
                **track,
                "resolucion_ytmusic": "coincidencia",
                "video_id_ytmusic": "synthetic-remix-video",
                "boton_url": "https://music.youtube.com/watch?v=synthetic-remix-video",
                "puntuacion_ytmusic": 0.99,
            }

        with patch.object(preview, "ARTISTAS", [artist]), \
             patch.object(bot, "resolver_handles_artistas",
                          side_effect=lambda items: [dict(item) for item in items]), \
             patch.object(bot, "YTMusic", return_value=ytm_client), \
             patch.object(bot, "obtener_lanzamientos_artista",
                          return_value=ytm_tracks) as discover_ytm, \
             patch.object(bot, "buscar_lanzamientos_deezer",
                          side_effect=fake_deezer_search) as discover_deezer, \
             patch.object(preview, "resolver_enlace_ytmusic",
                          side_effect=fake_resolver) as resolve_preview, \
             patch.object(bot, "cargar_estado",
                          side_effect=AssertionError("No debe leerse el estado real")) as load_state, \
             patch.object(bot, "guardar_estado",
                          side_effect=AssertionError("No debe escribirse el estado real")) as save_state, \
             patch.object(bot.requests, "get") as http_get, \
             patch.object(bot.requests, "post") as http_post:

            report = preview.ejecutar(
                limite_resolver=10,
                artista_nombre=None,
                anio=2026,
            )

        self.assertEqual(report["modo"], "solo_lectura")
        self.assertEqual(report["artistas_auditados"], ["Mauro y El Pitu"])
        self.assertEqual(report["resumen"]["ytmusic_canciones_anio_actual"], 2)
        self.assertEqual(report["resumen"]["deezer_canciones_anio_actual"], 2)
        self.assertEqual(report["resumen"]["coincidencias_entre_fuentes"], 1)
        self.assertEqual(report["resumen"]["canciones_solo_deezer"], 1)
        self.assertEqual(report["resumen"]["canciones_solo_ytmusic"], 1)
        self.assertEqual(report["resumen"]["muestra_resolver_intentada"], 1)
        self.assertEqual(report["resumen"]["resoluciones"], {"coincidencia": 1})

        # The old track remains because the new album's release year is 2026.
        ytm_titles = {track["titulo"] for track in report["catalogos"]["ytmusic"]}
        self.assertIn("Tema antiguo del disco", ytm_titles)
        self.assertNotIn("Single antiguo", ytm_titles)
        self.assertNotIn("Single antiguo", {
            track["titulo"] for track in report["catalogos"]["deezer"]
        })

        self.assertEqual(len(report["coincidencias"]), 1)
        self.assertEqual(report["coincidencias"][0]["deezer"]["id"], "deezer:mirala")
        self.assertEqual(
            [item["cancion"]["id"] for item in report["resoluciones_ytmusic"]],
            ["deezer:remix"],
        )
        self.assertTrue(history_seen["object"].issuperset({"base:deezer:123456"}))
        self.assertEqual(len(history_seen["object"]), 1)

        self.assertFalse(report["garantias"]["telegram_contactado"])
        self.assertFalse(report["garantias"]["estado_leido"])
        self.assertFalse(report["garantias"]["estado_escrito"])
        self.assertFalse(report["garantias"]["configuracion_produccion_modificada"])
        self.assertFalse(report["garantias"]["buscar_deezer_produccion_activado"])

        # Prove that the returned artifact is serializable as the JSON report.
        encoded = json.dumps(report, ensure_ascii=False)
        decoded = json.loads(encoded)
        self.assertEqual(decoded["resumen"], report["resumen"])

        discover_ytm.assert_called_once()
        discover_deezer.assert_called_once()
        resolve_preview.assert_called_once()
        load_state.assert_not_called()
        save_state.assert_not_called()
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
