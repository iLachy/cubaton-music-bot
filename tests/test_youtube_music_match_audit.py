import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import youtube_music_match_audit as audit


def raw(video_id, title="Tema", artists=None, duration=180):
    return {
        "videoId": video_id,
        "title": title,
        "artists": [{"name": name} for name in (artists or ["Artista"])],
        "duration_seconds": duration,
        "duration": "3:00",
        "isAvailable": True,
        "isExplicit": False,
    }


class FakeYtmusic:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def search(self, query, **kwargs):
        self.calls.append(query)
        value = self.mapping[query]
        if isinstance(value, Exception):
            raise value
        return value


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.track = {
            "fecha_lanzamiento": "2026-12-01",
            "artista_monitorizado": "Artista",
            "titulo": "Tema",
            "artistas": ["Artista"],
            "deezer_track_id": "123",
            "deezer_track_url": "https://www.deezer.com/track/123",
            "portada": "https://example.com/cover.jpg",
        }

    def test_ambiguity_is_detected_even_when_runner_up_is_after_fifth_result(self):
        queries = audit._queries(self.track)
        ids = ["v1", "v2", "v3", "v4", "v5", "v6"]
        scores = {"v1": 0.99, "v2": 0.80, "v3": 0.79, "v4": 0.78, "v5": 0.77, "v6": 0.98}
        fake = FakeYtmusic({queries[0]: [raw(video_id) for video_id in ids], queries[1]: []})
        with patch.object(audit, "process_result") as process:
            process.side_effect = lambda result, *args: {
                "titulo": result["title"], "artistas": ["Artista"],
                "video_id": result["videoId"],
                "youtube_music_url": "https://music.youtube.com/watch?v=" + result["videoId"],
                "disponible": True, "score": scores[result["videoId"]],
                "version_compatible": True,
            }
            result = audit.audit_track(self.track, fake, pause_seconds=0)
        self.assertEqual(len(result["candidatos"]), 6)
        self.assertEqual(result["candidatos"][1]["video_id"], "v6")
        self.assertEqual(result["estado"], "coincidencia_ambigua")
        self.assertIsNone(result["youtube_music"]["url"])
        self.assertEqual(result["enlace_boton_recomendado"], self.track["deezer_track_url"])
        self.assertEqual(result["deezer"], self.track)

    def test_all_query_errors_are_error_not_no_match(self):
        queries = audit._queries(self.track)
        fake = FakeYtmusic({query: TimeoutError("timeout") for query in queries})
        result = audit.audit_track(self.track, fake, pause_seconds=0)
        self.assertEqual(result["estado"], "error")
        self.assertEqual(len(result["errores_busqueda"]), len(queries))

    def test_partial_errors_never_auto_select_ytm(self):
        queries = audit._queries(self.track)
        fake = FakeYtmusic({
            queries[0]: [raw("v1")],
            queries[1]: TimeoutError("temporary"),
        })
        with patch.object(audit, "process_result") as process:
            process.return_value = {
                "titulo": "Tema", "artistas": ["Artista"], "video_id": "v1",
                "youtube_music_url": "https://music.youtube.com/watch?v=v1",
                "disponible": True, "score": 0.99, "version_compatible": True,
            }
            result = audit.audit_track(self.track, fake, pause_seconds=0)
        self.assertEqual(result["estado"], "busqueda_parcial")
        self.assertIsNone(result["youtube_music"]["url"])
        self.assertEqual(result["enlace_boton_recomendado"], self.track["deezer_track_url"])

    def test_confirmed_unique_candidate_is_match(self):
        queries = audit._queries(self.track)
        fake = FakeYtmusic({query: ([raw("v1")] if i == 0 else []) for i, query in enumerate(queries)})
        with patch.object(audit, "process_result") as process:
            process.return_value = {
                "titulo": "Tema", "artistas": ["Artista"], "video_id": "v1",
                "youtube_music_url": "https://music.youtube.com/watch?v=v1",
                "disponible": True, "score": 0.96, "version_compatible": True,
            }
            result = audit.audit_track(self.track, fake, pause_seconds=0)
        self.assertEqual(result["estado"], "coincidencia_fiable")
        self.assertEqual(result["youtube_music"]["url"], "https://music.youtube.com/watch?v=v1")

    def test_credit_mismatch_is_flagged_without_changing_metadata(self):
        track = {**self.track, "artista_monitorizado": "Wampi", "artistas": ["Gnio"]}
        result = audit.audit_track(track, FakeYtmusic({q: [] for q in audit._queries(track)}), pause_seconds=0)
        self.assertTrue(result["credito_distinto_del_artista_monitorizado"])
        self.assertEqual(result["deezer"]["artistas"], ["Gnio"])

    def test_source_selection_produces_51_unique_tracks_and_excludes_unselected_ties(self):
        tie_albums = {
            "El Taiger": ["1109780672", "1126970431"],
            "Wampi": ["1151475531", "1152336501", "1152336551"],
            "Wildey": ["1156371681", "1156384051"],
            "Wow Popy": ["1136938841", "1136938801"],
        }
        rows = []
        counter = 0
        for artist, albums in tie_albums.items():
            for album_index, album_id in enumerate(albums):
                rows.append({
                    "artista_monitorizado": artist,
                    "deezer_album_id": album_id,
                    "deezer_track_id": str(10000 + counter),
                    "titulo": f"{artist} track {album_index}",
                    "artistas": [artist],
                    "deezer_track_url": f"https://www.deezer.com/track/{10000 + counter}",
                })
                counter += 1
        # Expand the selected MUNDIAL album to 16 tracks, as in the real source.
        for index in range(15):
            rows.append({
                "artista_monitorizado": "Wow Popy", "deezer_album_id": "1136938841",
                "deezer_track_id": str(10000 + counter), "titulo": f"MUNDIAL {index + 2}",
                "artistas": ["wow popy"], "deezer_track_url": f"https://www.deezer.com/track/{10000 + counter}",
            })
            counter += 1
        # 32 tracks from the other 34 roster artists.
        for index in range(32):
            rows.append({
                "artista_monitorizado": f"Roster {index}", "deezer_album_id": f"album-{index}",
                "deezer_track_id": str(20000 + index), "titulo": f"Roster song {index}",
                "artistas": [f"Roster {index}"], "deezer_track_url": f"https://www.deezer.com/track/{20000 + index}",
            })
        artist_rows = [{"artista": name} for name in tie_albums]
        artist_rows += [{"artista": f"Roster {index}"} for index in range(34)]
        payload = {"artistas": artist_rows, "pistas_cronologicas": rows, "resumen": {}}
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.json"
            source.write_text(json.dumps(payload), encoding="utf-8")
            _, selected = audit.load_tracks(source)
        self.assertEqual(len(selected), 51)
        self.assertEqual(len({item["deezer_track_id"] for item in selected}), 51)
        self.assertEqual(sum(item["artista_monitorizado"] == "Wow Popy" for item in selected), 16)
        self.assertEqual(sum(item["artista_monitorizado"] == "Wampi" for item in selected), 1)
        self.assertNotIn("Bad Bunny", {item["artista_monitorizado"] for item in selected})
        self.assertNotIn("DJ Honda", {item["artista_monitorizado"] for item in selected})


if __name__ == "__main__":
    unittest.main()
