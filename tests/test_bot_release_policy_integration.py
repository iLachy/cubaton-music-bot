import unittest

import bot


class BotReleasePolicyIntegrationTests(unittest.TestCase):
    def song(self, **overrides):
        result = {
            "id": "deezer:track-1",
            "titulo": "Tema nuevo",
            "artistas": "Mauro y El Pitu, Invitado",
            "artista_monitorizado": "Mauro y El Pitu",
            "anio": "2026",
            "fecha_lanzamiento_deezer": "2026-01-01",
            "fuente": "deezer",
            "tipo": "Single",
        }
        result.update(overrides)
        return result

    def test_current_year_single_is_accepted(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(), "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "incluir")

    def test_new_album_keeps_old_track_by_album_year(self):
        track = self.song(
            titulo="Pista publicada originalmente en 2022",
            anio="2026",
            tipo="Album",
            fecha_pista_original="2022-04-01",
        )
        result = bot.evaluar_cancion_para_detector(
            track, "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "incluir")
        self.assertTrue(result["incluir_tracklist_completo"])

    def test_previous_year_release_is_excluded(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(anio="2025", fecha_lanzamiento_deezer="2025-01-01"), "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "excluir")

    def test_unknown_year_is_held_for_manual_review(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(anio="", fecha_lanzamiento_deezer=""), "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "revision_manual")

    def test_wrong_artist_credit_is_held_for_manual_review(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(artistas="Otro Artista"),
            "Mauro y El Pitu",
            current_year=2026,
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "atribucion_no_confirmada")

    def test_joint_artist_credit_is_recognized(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(artistas="Rey Tony & Helabusador"),
            "Rey Tony",
            current_year=2026,
        )
        self.assertEqual(result["decision"], "incluir")

    def test_known_id_is_rejected_without_mutating_history(self):
        history = {"deezer:track-1"}
        before = set(history)
        result = bot.evaluar_cancion_para_detector(
            self.song(), "Mauro y El Pitu",
            historial_ids=history,
            current_year=2026,
        )
        self.assertEqual(result["decision"], "excluir")
        self.assertEqual(result["motivo"], "duplicado_en_historial_o_fuentes")
        self.assertEqual(history, before)

    def test_current_year_is_passed_dynamically_by_caller(self):
        # La función no fija 2026: acepta el año que aporta el reloj del bot.
        result = bot.evaluar_cancion_para_detector(
            self.song(anio="2027", fecha_lanzamiento_deezer="2027-01-01"), "Mauro y El Pitu", current_year=2027
        )
        self.assertEqual(result["decision"], "incluir")

    def test_old_new_source_release_is_filtered_before_history_setup(self):
        old = self.song(
            anio="2025",
            fecha_lanzamiento_deezer="2025-01-01",
            _fuente_solo_ultima=True,
            _canal_origen="UC_NEW_SOURCE",
        )
        history = set()
        eligible, excluded, manual = bot.filtrar_canciones_por_politica(
            [old], "Mauro y El Pitu", history, current_year=2026
        )
        self.assertEqual(eligible, [])
        self.assertEqual(len(excluded), 1)
        self.assertEqual(manual, [])

        # Simula el paso siguiente del detector: la fuente nueva solo recibe
        # candidatos elegibles y no registra el lanzamiento antiguo.
        bot.preparar_nuevas_fuentes(eligible, history)
        self.assertEqual(history, set())

    def test_unknown_date_is_held_without_mutating_history(self):
        unknown = self.song(
            anio="",
            fecha_lanzamiento_deezer="",
            _fuente_solo_ultima=True,
            _canal_origen="UC_NEW_SOURCE",
        )
        history = set()
        eligible, excluded, manual = bot.filtrar_canciones_por_politica(
            [unknown], "Mauro y El Pitu", history, current_year=2026
        )
        self.assertEqual(eligible, [])
        self.assertEqual(excluded, [])
        self.assertEqual(len(manual), 1)
        bot.preparar_nuevas_fuentes(eligible, history)
        self.assertEqual(history, set())


if __name__ == "__main__":
    unittest.main()
