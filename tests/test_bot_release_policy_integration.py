import unittest

import bot


class BotReleasePolicyIntegrationTests(unittest.TestCase):
    def song(self, **overrides):
        result = {
            "id": "video:track-1",
            "titulo": "Tema nuevo",
            "artistas": "Mauro y El Pitu, Invitado",
            "artista_monitorizado": "Mauro y El Pitu",
            "anio": "2026",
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
            self.song(anio="2025"), "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "excluir")

    def test_unknown_year_is_held_for_manual_review(self):
        result = bot.evaluar_cancion_para_detector(
            self.song(anio=""), "Mauro y El Pitu", current_year=2026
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
        history = {"video:track-1"}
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
            self.song(anio="2027"), "Mauro y El Pitu", current_year=2027
        )
        self.assertEqual(result["decision"], "incluir")


if __name__ == "__main__":
    unittest.main()
