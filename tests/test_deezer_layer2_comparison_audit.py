import unittest
from unittest.mock import Mock, patch

import deezer_layer2_comparison_audit as audit
from deezer_layer2_comparison_audit import (
    _medir_discoverer,
    comparar_detectores,
    ejecutar_auditoria,
)


class DeezerLayer2ComparisonAuditTests(unittest.TestCase):
    def song(self, artist, track_id, title="Tema"):
        return {
            "artista_monitorizado": artist,
            "titulo": title,
            "id": f"deezer:{track_id}",
            "fecha_lanzamiento_deezer": "2026-12-01",
        }

    def test_comparison_uses_artist_and_track_id_and_keeps_shared_collaboration(self):
        legacy = [self.song("Artista Uno", "10")]
        global_songs = [
            self.song("Artista Uno", "10"),
            self.song("Artista Dos", "10"),
            self.song("Artista Dos", "11"),
        ]
        result = comparar_detectores(legacy, global_songs)
        self.assertEqual(result["overlap"], 1)
        self.assertEqual(result["global_associations"], 3)
        self.assertEqual(len(result["global_only"]), 2)

    def test_performance_metrics_count_album_endpoints_and_http_errors(self):
        response = Mock(status_code=429)

        def fake_album_discovery():
            audit.requests.get("https://api.deezer.com/artist/123/albums")
            audit.requests.get("https://api.deezer.com/album/900/tracks")

        with patch.object(audit.requests, "get", return_value=response):
            _, metrics = _medir_discoverer(fake_album_discovery)

        self.assertEqual(metrics["api_requests"], 2)
        self.assertEqual(metrics["api_failures"], 2)
        self.assertEqual(metrics["api_endpoints"], {
            "album_tracks": 1,
            "artist_albums": 1,
        })

    def test_audit_skips_roster_entry_without_deezer_id_and_never_touches_state(self):
        artists = [
            {"nombre": "Artista Uno", "deezer_id": "123"},
            {"nombre": "DJ Honda"},
        ]
        legacy_calls = []

        def legacy(artist, history, **kwargs):
            legacy_calls.append(artist["nombre"])
            return [self.song(artist["nombre"], "10")]

        def global_search(artists, current_year=None):
            self.assertEqual([item["nombre"] for item in artists], ["Artista Uno"])
            return {
                "candidates": [{
                    "artista_monitorizado": "Artista Uno",
                    "deezer_track_id": "10",
                    "titulo": "Tema",
                    "isrc": "ISRC0001",
                }],
                "pending": [],
                "excluded": [],
                "errors": [],
                "stats": {"artists_scanned": 1},
            }

        report = ejecutar_auditoria(
            artists,
            legacy_discoverer=legacy,
            global_discoverer=global_search,
            current_year=2026,
        )
        self.assertEqual(legacy_calls, ["Artista Uno"])
        self.assertEqual(report["roster"]["configured_artists"], 2)
        self.assertEqual(report["roster"]["artists_with_valid_deezer_id"], 1)
        self.assertEqual(report["roster"]["artists_without_valid_deezer_id"], ["DJ Honda"])
        self.assertFalse(report["guarantees"]["production_state_read"])
        self.assertFalse(report["guarantees"]["production_state_written"])
        self.assertEqual(report["summary"]["overlap"], 1)
        self.assertEqual(report["performance"]["album_id_discovery"]["api_requests"], 0)
        self.assertEqual(report["performance"]["global_track_search"]["api_requests"], 0)
        self.assertIn("album IDs", report["method"]["legacy"])


if __name__ == "__main__":
    unittest.main()
