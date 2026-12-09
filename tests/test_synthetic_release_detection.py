import unittest

from release_candidate_policy import evaluar_candidato, identidad_candidato


class SyntheticReleaseDetectionTests(unittest.TestCase):
    def candidate(self, **overrides):
        data = {
            "id": "ytm-001",
            "type": "Single",
            "release_date": "2026-12-01",
            "title": "Mírala",
            "artist": "Mauro y El Pitu",
        }
        data.update(overrides)
        return data

    def test_same_track_from_two_sources_is_deduplicated_by_identity(self):
        first = self.candidate(id="ytm-001")
        second = self.candidate(id="deezer-991")
        identity = identidad_candidato(first)
        result = evaluar_candidato(second, "Mauro y El Pitu",
                                   identidades_vistas={identity}, current_year=2026)
        self.assertEqual(result["decision"], "excluir")
        self.assertEqual(result["motivo"], "duplicado_en_historial_o_fuentes")

    def test_historical_source_id_prevents_reposting(self):
        result = evaluar_candidato(self.candidate(id="known-123"),
                                   "Mauro y El Pitu",
                                   historial_ids={"known-123"}, current_year=2026)
        self.assertEqual(result["decision"], "excluir")

    def test_wrong_artist_attribution_requires_manual_review(self):
        result = evaluar_candidato(
            self.candidate(artist="Otro Artista"),
            "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "revision_manual")
        self.assertEqual(result["motivo"], "atribucion_no_confirmada")

    def test_featured_expected_artist_is_accepted(self):
        result = evaluar_candidato(
            self.candidate(artist_credit="Artista Principal feat. Mauro y El Pitu"),
            "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "incluir")

    def test_remix_is_not_collapsed_into_original(self):
        original = self.candidate(title="Mírala")
        remix = self.candidate(id="deezer-992", title="Mírala Remix")
        self.assertNotEqual(identidad_candidato(original), identidad_candidato(remix))
        result = evaluar_candidato(remix, "Mauro y El Pitu",
                                   identidades_vistas={identidad_candidato(original)},
                                   current_year=2026)
        self.assertEqual(result["decision"], "incluir")

    def test_new_album_keeps_entire_tracklist_even_with_old_tracks(self):
        album = self.candidate(
            id="album-2026", type="Album", title="Disco Nuevo",
            release_date="2026-11-30",
            tracks=[
                {"title": "Tema de 2023", "release_date": "2023-02-01"},
                {"title": "Tema de 2026", "release_date": "2026-11-30"},
            ],
        )
        result = evaluar_candidato(album, "Mauro y El Pitu", current_year=2026)
        self.assertEqual(result["decision"], "incluir")
        self.assertTrue(result["incluir_tracklist_completo"])
        self.assertEqual(len(album["tracks"]), 2)

    def test_old_album_is_excluded_even_if_track_is_new(self):
        album = self.candidate(
            type="Album", release_date="2024-08-01",
            tracks=[{"title": "Tema", "release_date": "2026-01-01"}],
        )
        result = evaluar_candidato(album, "Mauro y El Pitu", current_year=2026)
        self.assertEqual(result["decision"], "excluir")

    def test_unknown_release_date_requires_manual_review(self):
        result = evaluar_candidato(
            self.candidate(release_date=None, year=None),
            "Mauro y El Pitu", current_year=2026
        )
        self.assertEqual(result["decision"], "revision_manual")


if __name__ == "__main__":
    unittest.main()
