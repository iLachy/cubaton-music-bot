import unittest
from unittest.mock import Mock

from deezer_latest_release_audit import (
    ROSTER,
    DeezerAuditError,
    DeezerClient,
    configured_roster,
    audit_artist,
    deduplicate_tracks,
    normalize_name,
)


class DeezerLatestReleaseAuditTests(unittest.TestCase):
    def test_roster_has_exactly_38_artists_and_excludes_bad_bunny_and_dj_honda(self):
        roster = configured_roster()
        self.assertEqual(len(ROSTER), 38)
        self.assertEqual(len(roster), 38)
        names = [item["nombre_solicitado"] for item in roster]
        self.assertNotIn("Bad Bunny", names)
        self.assertNotIn("DJ Honda", names)
        self.assertIn("El Taiger", names)
        self.assertTrue(all(item["deezer_id"].isdigit() for item in roster))

    def test_name_normalization_handles_accents_ampersands_and_case(self):
        self.assertEqual(normalize_name("Charly & Johayron"), normalize_name("CHARLY y JOHAYRON"))
        self.assertEqual(normalize_name("Velito el bufón"), normalize_name("VELITO EL BUFON"))

    def test_roster_fails_closed_if_artist_id_is_missing(self):
        artists = [{"nombre": "Anyelazo", "deezer_id": "123"}]
        with self.assertRaisesRegex(DeezerAuditError, "Baby MAIKOL"):
            configured_roster(artists)

    def test_deduplicates_only_by_deezer_track_id_and_keeps_artist_associations(self):
        rows = [
            {
                "deezer_track_id": "9001",
                "titulo": "Nada Personal",
                "artistas_monitorizados": ["Rey Tony"],
            },
            {
                "deezer_track_id": "9001",
                "titulo": "Nada Personal",
                "artistas_monitorizados": ["Talent Fuego"],
            },
            {
                "deezer_track_id": "9002",
                "titulo": "Nada Personal",
                "artistas_monitorizados": ["Otro Artista"],
            },
        ]
        unique, duplicates = deduplicate_tracks(rows)
        self.assertEqual(len(unique), 2)
        self.assertEqual(len(duplicates), 1)
        self.assertEqual(
            unique[0]["artistas_monitorizados"],
            ["Rey Tony", "Talent Fuego"],
        )
        self.assertEqual(unique[1]["deezer_track_id"], "9002")

    def test_audit_artist_preserves_deezer_album_track_order(self):
        class FakeClient:
            def get(self, path, params=None):
                return {"id": 123, "name": "Anyelazo"}

            def all_artist_albums(self, artist_id):
                return [{
                    "id": 700,
                    "title": "EP de prueba",
                    "release_date": "2026-04-02",
                    "record_type": "EP",
                    "nb_tracks": 2,
                    "link": "https://www.deezer.com/album/700",
                }]

            def album_detail(self, album_id):
                return {
                    "id": 700,
                    "title": "EP de prueba",
                    "release_date": "2026-04-02",
                    "record_type": "EP",
                    "nb_tracks": 2,
                    "cover_xl": "https://example.invalid/cover.jpg",
                }

            def all_album_tracks(self, album_id):
                return [
                    {"id": 701, "title": "Primera", "track_position": 1, "artist": {"name": "Anyelazo"}},
                    {"id": 702, "title": "Segunda", "track_position": 2, "artist": {"name": "Anyelazo"}},
                ]

        result = audit_artist(
            FakeClient(),
            {
                "nombre_configurado": "Anyelazo",
                "deezer_id": "123",
                "orden": "0",
            },
            2026,
        )
        self.assertEqual(result["estado"], "verificado")
        self.assertEqual(
            [track["titulo"] for track in result["lanzamientos_candidatos"][0]["pistas"]],
            ["Primera", "Segunda"],
        )
        self.assertEqual(result["pistas_recibidas"], 2)

    def test_deezer_api_error_payload_is_not_treated_as_empty_catalog(self):
        session = Mock()
        response = Mock()
        response.status_code = 200
        response.json.return_value = {"error": {"code": 4, "message": "Quota exceeded"}}
        response.raise_for_status.return_value = None
        session.get.return_value = response
        client = DeezerClient(session=session, pause=lambda _seconds: None)
        with self.assertRaisesRegex(DeezerAuditError, "Quota exceeded"):
            client.get("/artist/123/albums")


if __name__ == "__main__":
    unittest.main()
