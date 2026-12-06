import unittest

from source_integration_preview import comparar_catalogos, seleccionar_muestra_resolver


class SourceIntegrationPreviewTests(unittest.TestCase):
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

    def test_resolver_sample_uses_at_most_one_track_per_artist(self):
        songs = [
            {"artista_monitorizado": "Artista Uno", "titulo": "A"},
            {"artista_monitorizado": "Artista Uno", "titulo": "B"},
            {"artista_monitorizado": "Artista Dos", "titulo": "C"},
        ]
        muestra = seleccionar_muestra_resolver(songs, 10)
        self.assertEqual([s["titulo"] for s in muestra], ["A", "C"])

    def test_resolver_sample_respects_limit_and_zero(self):
        songs = [
            {"artista_monitorizado": "Artista Uno", "titulo": "A"},
            {"artista_monitorizado": "Artista Dos", "titulo": "B"},
            {"artista_monitorizado": "Artista Tres", "titulo": "C"},
        ]
        self.assertEqual(len(seleccionar_muestra_resolver(songs, 2)), 2)
        self.assertEqual(seleccionar_muestra_resolver(songs, 0), [])


if __name__ == "__main__":
    unittest.main()
