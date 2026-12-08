import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from telegram_batch_preflight import (
    EXPECTED_TRACKS, PreflightError, load_manifest, validate_manifest,
    validate_previews, run,
)

COLUMNS = [
    "orden_publicacion", "fecha_lanzamiento", "creditos_deezer", "titulo",
    "deezer_track_id", "deezer_album_id", "orden_pista", "youtube_music", "deezer", "portada_url",
    "preview_fuente", "preview_url", "preview_track_id_candidato",
    "preview_seleccion", "preview_validacion",
]


def sample_rows():
    rows = []
    for i in range(1, EXPECTED_TRACKS + 1):
        rows.append({
            "orden_publicacion": str(i),
            "fecha_lanzamiento": f"2026-{1 + (i - 1) // 28:02d}-{1 + (i - 1) % 28:02d}",
            "creditos_deezer": f"Artista {i}",
            "titulo": f"Canción {i}",
            "deezer_track_id": str(10000 + i),
            "deezer_album_id": str(30000 + ((i - 1) // 4)),
            "orden_pista": str(1 + ((i - 1) % 4)),
            "youtube_music": f"https://music.youtube.com/watch?v=video{i}",
            "deezer": f"https://www.deezer.com/track/{10000 + i}",
            "portada_url": f"https://example.com/cover{i}.jpg",
            "preview_fuente": "Apple Music",
            "preview_url": f"https://example.com/preview{i}.m4a",
            "preview_track_id_candidato": str(20000 + i),
            "preview_seleccion": "automatica",
            "preview_validacion": "pendiente",
        })
    return rows


class Response:
    status_code = 200
    headers = {"Content-Type": "audio/mp4"}
    content = b"\x00\x00\x00\x18ftypM4A " + b"x" * 2048
    def raise_for_status(self):
        pass


class PreflightTests(unittest.TestCase):
    def test_accepts_51_unique_chronological_rows(self):
        validate_manifest(sample_rows())

    def test_rejects_duplicate_deezer_ids(self):
        rows = sample_rows()
        rows[1]["deezer_track_id"] = rows[0]["deezer_track_id"]
        with self.assertRaises(PreflightError):
            validate_manifest(rows)

    def test_rejects_non_chronological_order(self):
        rows = sample_rows()
        rows[2]["fecha_lanzamiento"] = "2025-01-01"
        with self.assertRaises(PreflightError):
            validate_manifest(rows)

    def test_rejects_non_https_preview(self):
        rows = sample_rows()
        rows[0]["preview_url"] = "http://example.com/a.mp3"
        with self.assertRaises(PreflightError):
            validate_manifest(rows)

    def test_preview_requires_audio_signature_and_size(self):
        rows = sample_rows()[:1]
        client = Mock()
        client.get.return_value = Response()
        result = validate_previews(rows, session=client)
        self.assertTrue(result[0]["valido"])

        client.get.return_value.content = b"not audio" * 300
        result = validate_previews(rows, session=client)
        self.assertFalse(result[0]["valido"])

    def test_run_never_marks_publication_enabled(self):
        rows = sample_rows()
        with tempfile.TemporaryDirectory() as temp:
            manifest = Path(temp) / "manifest.csv"
            output = Path(temp) / "report.json"
            with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=COLUMNS)
                writer.writeheader()
                writer.writerows(rows)
            client = Mock()
            client.get.return_value = Response()
            report = run(manifest, output, session=client)
            self.assertTrue(report["ok"])
            self.assertFalse(report["publicacion_habilitada"])
            self.assertEqual(report["telegram_calls"], 0)
            self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
