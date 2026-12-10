import unittest

from bot_candidate_policy_adapter import adaptar_cancion_bot, evaluar_cancion_bot


class BotCandidatePolicyAdapterTests(unittest.TestCase):
    def song(self, **overrides):
        result = {
            "id": "deezer:track-1",
            "titulo": "Tema nuevo",
            "artistas": "Mauro y El Pitu, Invitado",
            "artista_monitorizado": "Mauro y El Pitu",
            "anio": "2026",
            "fecha_lanzamiento_deezer": "2026-05-01",
            "fuente": "deezer",
            "tipo": "Single",
            "nombre_publicacion": "Single",
        }
        result.update(overrides)
        return result

    def test_maps_bot_fields_and_uses_deezer_release_date(self):
        candidate = adaptar_cancion_bot(self.song(), "Mauro y El Pitu")
        self.assertEqual(candidate["id"], "deezer:track-1")
        self.assertEqual(candidate["title"], "Tema nuevo")
        self.assertEqual(candidate["artist"], "Mauro y El Pitu")
        self.assertEqual(candidate["artists"], ["Mauro y El Pitu", "Invitado"])
        self.assertEqual(candidate["year"], "2026-05-01")
        self.assertEqual(candidate["type"], "Single")

    def test_current_year_album_track_keeps_album_date_and_full_tracklist_rule(self):
        track = self.song(
            id="deezer:old-track",
            titulo="Tema antiguo incluido",
            artistas="Mauro y El Pitu",
            anio="2022",
            fecha_lanzamiento_deezer="2026-05-01",
            tipo="Album",
            fecha_pista_original="2022-04-01",
        )
        result = evaluar_cancion_bot(track, "Mauro y El Pitu", current_year=2026)
        self.assertEqual(result["decision"], "incluir")
        self.assertEqual(result["motivo"], "candidato_nuevo_validado")
        self.assertTrue(result["incluir_tracklist_completo"])

    def test_old_deezer_release_is_excluded_and_missing_deezer_date_is_manual(self):
        old = evaluar_cancion_bot(
            self.song(anio="2026", fecha_lanzamiento_deezer="2025-11-30"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        unknown = evaluar_cancion_bot(
            self.song(anio="2026", fecha_lanzamiento_deezer=""),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(old["decision"], "excluir")
        self.assertEqual(unknown["decision"], "revision_manual")
        self.assertEqual(unknown["motivo"], "fecha_desconocida_o_invalida")

    def test_ytmusic_year_never_substitutes_for_deezer_date(self):
        result = evaluar_cancion_bot(
            self.song(
                fuente="ytmusic",
                anio="2026",
                fecha_lanzamiento_deezer=None,
            ),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "fecha_desconocida_o_invalida")

    def test_deezer_date_overrides_conflicting_display_year(self):
        result = evaluar_cancion_bot(
            self.song(anio="2025", fecha_lanzamiento_deezer="2026-12-01"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(result["decision"], "incluir")

    def test_wrong_artist_credit_is_manual_review_not_rewritten(self):
        result = evaluar_cancion_bot(
            self.song(artistas="Otro Artista"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "atribucion_no_confirmada")

    def test_duplicate_id_and_duplicate_identity_are_excluded(self):
        track = self.song()
        by_id = evaluar_cancion_bot(
            track, "Mauro y El Pitu",
            historial_ids={"deezer:track-1"}, current_year=2026,
        )
        by_identity = evaluar_cancion_bot(
            track, "Mauro y El Pitu",
            identidades_vistas={("mauro y el pitu", "tema nuevo")},
            current_year=2026,
        )
        self.assertEqual(by_id["motivo"], "duplicado_en_historial_o_fuentes")
        self.assertEqual(by_identity["motivo"], "duplicado_en_historial_o_fuentes")

    def test_remix_remains_distinct_from_original(self):
        original = evaluar_cancion_bot(
            self.song(titulo="Mírala"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        remix = evaluar_cancion_bot(
            self.song(id="deezer:remix", titulo="Mírala Remix"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(original["decision"], "incluir")
        self.assertEqual(remix["decision"], "incluir")
        self.assertNotEqual(original["identidad"], remix["identidad"])

    def test_inputs_and_fake_history_are_not_mutated(self):
        track = self.song()
        history_ids = {"deezer:already-known"}
        identities = {("otro", "tema")}
        track_before = dict(track)
        ids_before = set(history_ids)
        identities_before = set(identities)

        evaluar_cancion_bot(
            track, "Mauro y El Pitu",
            historial_ids=history_ids,
            identidades_vistas=identities,
            current_year=2026,
        )

        self.assertEqual(track, track_before)
        self.assertEqual(history_ids, ids_before)
        self.assertEqual(identities, identities_before)


if __name__ == "__main__":
    unittest.main()
