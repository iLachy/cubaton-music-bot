import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import preview_audio_audit as audit


def make_track(index=0):
    return {
        "deezer_track_id": str(1000 + index),
        "titulo": f"Cancion {index}",
        "artistas": ["Artista Uno"],
        "artista_monitorizado": "Artista Uno",
        "fecha_lanzamiento": "2026-11-01",
        "deezer_album_id": "500",
        "portada": "https://example.test/cover.jpg",
    }


def make_input(path, tracks=None):
    rows = tracks if tracks is not None else [make_track(i) for i in range(51)]
    path.write_text(json.dumps({
        "modo": "solo_lectura",
        "pistas": [{"deezer": row, "estado": "coincidencia_fiable"} for row in rows],
    }), encoding="utf-8")


class LoadTracksTests(unittest.TestCase):
    def test_loads_51_unique_tracks_and_preserves_source_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.json"
            make_input(path)
            tracks = audit.load_tracks(path)
        self.assertEqual(len(tracks), 51)
        self.assertEqual(tracks[0]["deezer_track_id"], "1000")
        self.assertEqual(tracks[0]["portada"], "https://example.test/cover.jpg")

    def test_rejects_duplicate_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.json"
            rows = [make_track(i) for i in range(51)]
            rows[1]["deezer_track_id"] = rows[0]["deezer_track_id"]
            make_input(path, rows)
            with self.assertRaises(ValueError):
                audit.load_tracks(path)

    def test_rejects_wrong_track_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.json"
            make_input(path, [make_track(i) for i in range(50)])
            with self.assertRaises(ValueError):
                audit.load_tracks(path)


class PreviewAuditTests(unittest.TestCase):
    @patch("preview_audio_audit._validate_audio", return_value={"http_status": 200, "bytes_validacion": 5000})
    @patch("preview_audio_audit._apple_candidates")
    @patch("preview_audio_audit._json_get")
    def test_exact_deezer_track_preview_has_priority(self, get_json, apple, validate):
        get_json.return_value = {
            "isrc": "USABC2600001", "duration": 180,
            "preview": "https://deezer.test/exact.mp3",
            "title": "Cancion 0", "artist": {"name": "Artista Uno"},
        }
        result = audit.audit_track(make_track())
        self.assertEqual(result["estado"], "preview_validado")
        self.assertEqual(result["fuente_preview"], "Deezer")
        self.assertEqual(result["deezer_preview"]["candidatos"][0]["coincidencia"], "ID Deezer exacto")
        apple.assert_not_called()
        validate.assert_called_once_with(unittest.mock.ANY, "https://deezer.test/exact.mp3")

    @patch("preview_audio_audit._validate_audio", return_value={"http_status": 200, "bytes_validacion": 5000})
    @patch("preview_audio_audit._apple_candidates", return_value=(
        [{"preview_url": "https://apple.test/a.m4a", "score": 0.99, "isrc_match": True}], []
    ))
    @patch("preview_audio_audit._json_get", return_value={"isrc": "USABC2600001", "duration": 180})
    def test_apple_music_is_fallback_when_exact_deezer_preview_is_missing(self, get_json, apple, validate):
        result = audit.audit_track(make_track())
        self.assertEqual(result["fuente_preview"], "Apple Music")
        self.assertEqual(result["estado"], "preview_validado")
        apple.assert_called_once()
        validate.assert_called_once_with(unittest.mock.ANY, "https://apple.test/a.m4a")

    @patch("preview_audio_audit._validate_audio", side_effect=[ValueError("not audio"), {"http_status": 200}])
    @patch("preview_audio_audit._apple_candidates", return_value=(
        [{"preview_url": "https://apple.test/a.m4a", "score": 0.99, "isrc_match": True}], []
    ))
    @patch("preview_audio_audit._json_get", return_value={
        "isrc": "USABC2600001", "duration": 180, "preview": "https://deezer.test/bad.mp3"
    })
    def test_invalid_deezer_preview_falls_back_to_apple(self, get_json, apple, validate):
        result = audit.audit_track(make_track())
        self.assertEqual(result["fuente_preview"], "Apple Music")
        self.assertEqual(result["estado"], "preview_validado")
        self.assertIn("not audio", result["validacion_audio"].get("error", ""))

    @patch("preview_audio_audit._validate_audio")
    @patch("preview_audio_audit._apple_candidates", return_value=(
        [{"preview_url": "https://apple.test/a.m4a", "score": 0.91},
         {"preview_url": "https://apple.test/b.m4a", "score": 0.90}], []
    ))
    @patch("preview_audio_audit._json_get", return_value={"isrc": "", "duration": 180})
    def test_ambiguous_apple_fallback_is_not_selected(self, get_json, apple, validate):
        result = audit.audit_track(make_track())
        self.assertEqual(result["apple_music"]["estado"], "ambiguo")
        self.assertEqual(result["estado"], "coincidencia_ambigua")
        validate.assert_not_called()

    @patch("preview_audio_audit._validate_audio", side_effect=ValueError("not audio"))
    @patch("preview_audio_audit._apple_candidates", return_value=([], []))
    @patch("preview_audio_audit._json_get", return_value={
        "isrc": "USABC2600001", "duration": 180, "preview": "https://deezer.test/bad.mp3"
    })
    def test_invalid_deezer_preview_is_not_reported_as_valid(self, get_json, apple, validate):
        result = audit.audit_track(make_track())
        self.assertEqual(result["estado"], "preview_url_invalida")
        self.assertIn("error", result["validacion_audio"])


if __name__ == "__main__":
    unittest.main()
