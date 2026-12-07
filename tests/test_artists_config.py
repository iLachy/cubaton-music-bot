import unittest

from artists import ARTISTAS


class ArtistCatalogConfigurationTests(unittest.TestCase):
    def test_removed_artists_are_not_monitored(self):
        names = {artist["nombre"] for artist in ARTISTAS}
        removed = {
            "La Diosa",
            "Seidy La Niña",
            "El Chacal",
            "El Micha",
            "Gente de Zona",
            "Jacob Forever",
        }
        self.assertTrue(removed.isdisjoint(names))

    def test_new_artists_have_expected_source_ids(self):
        artists = {artist["nombre"]: artist for artist in ARTISTAS}

        self.assertEqual(artists["Melodiako"]["deezer_id"], "13881981")
        self.assertEqual(
            artists["Melodiako"]["channel_ids"],
            [
                "UCRINXoLsuM6Y_Zhe5zPAjPQ",
                "UCe0W4GTwbRsPNo9j_lxI6HQ",
            ],
        )
        self.assertEqual(artists["Naii Naii"]["deezer_id"], "230260995")
        self.assertEqual(artists["Naii Naii"]["handle"], "@naiinaii99")

    def test_ozunaje_youtube_channel_is_configured(self):
        ozunaje = next(a for a in ARTISTAS if a["nombre"] == "Ozunaje")
        self.assertEqual(
            ozunaje["channel_id"],
            "UCqMbvn3y-kOWPD9A6Z-d-BA",
        )


if __name__ == "__main__":
    unittest.main()
