import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import preview_url_refresher as refresher

def row(index=1, source="Deezer", candidate=""):
    return {"orden_publicacion": str(index), "titulo": "Tema Uno", "creditos_deezer": "Artista Uno",
            "deezer_track_id": str(1000 + index), "preview_fuente": source,
            "preview_url": "https://old.example/preview.mp3", "preview_track_id_candidato": candidate,
            "preview_seleccion": "Manual: primera opción" if candidate else "Automática: coincidencia fiable",
            "preview_validacion": "anterior", "duracion_candidato_ytmusic": ""}

class RefreshRowTests(unittest.TestCase):
    @patch("preview_url_refresher._validate_audio", return_value={"http_status": 200})
    @patch("preview_url_refresher._validate_candidate")
    @patch("preview_url_refresher._deezer_preview", return_value=("https://new.example/a.mp3", {"title":"Tema Uno","artist":{"name":"Artista Uno"},"duration":180}))
    def test_deezer_uses_exact_selected_candidate(self, lookup, candidate, validate):
        result = refresher.refresh_row(row(source="Deezer", candidate="98765"), Mock())
        self.assertEqual(lookup.call_args.args[1], "98765")
        self.assertEqual(result["preview_track_id_candidato"], "98765")
        self.assertEqual(result["preview_refresco_estado"], "preview_refrescado_validado")

    @patch("preview_url_refresher._validate_audio", return_value={"http_status": 200})
    @patch("preview_url_refresher._validate_candidate")
    @patch("preview_url_refresher._apple_lookup", return_value=("https://new.example/a.m4a", {"trackName":"Tema Uno","artistName":"Artista Uno","trackTimeMillis":180000}))
    def test_manual_apple_candidate_is_preserved(self, lookup, candidate, validate):
        result = refresher.refresh_row(row(source="Apple Music", candidate="1840809015.0"), Mock())
        self.assertEqual(lookup.call_args.args[1], "1840809015")
        self.assertEqual(result["preview_track_id_candidato"], "1840809015")
        self.assertEqual(result["preview_fuente"], "Apple Music")
        self.assertEqual(result["preview_track_id_candidato"], "1840809015")

    @patch("preview_url_refresher._apple_lookup", side_effect=refresher.RefreshError("missing exact id"))
    @patch("preview_url_refresher._deezer_preview")
    def test_manual_apple_failure_does_not_switch_source(self, deezer, apple):
        result = refresher.refresh_row(row(source="Apple Music", candidate="1840809015"), Mock())
        deezer.assert_not_called()
        self.assertEqual(result["preview_fuente"], "Apple Music")
        self.assertEqual(result["preview_refresco_estado"], "pendiente_revision")

    @patch("preview_url_refresher._validate_audio", return_value={"http_status": 200})
    @patch("preview_url_refresher._validate_candidate")
    @patch("preview_url_refresher._deezer_preview", return_value=("https://new.example/a.mp3", {"title":"Tema Uno","artist":{"name":"Artista Uno"},"duration":180}))
    def test_automatic_apple_failure_uses_deezer_track_fallback(self, lookup, candidate, validate):
        with patch("preview_url_refresher._apple_search", side_effect=refresher.RefreshError("no match")):
            result = refresher.refresh_row(row(source="Apple Music"), Mock())
        self.assertEqual(lookup.call_args.args[1], "1001")
        self.assertEqual(result["preview_fuente"], "Deezer")

    @patch("preview_url_refresher._apple_lookup", return_value=("https://new.example/a.m4a", {"trackName":"Tema Uno","artistName":"Otro Artista","trackTimeMillis":180000,"isrc":"USABC2600001"}))
    def test_manual_apple_rejection_keeps_candidate_diagnostics(self, lookup):
        result = refresher.refresh_row(row(source="Apple Music", candidate="1840809015"), Mock())
        self.assertEqual(result["preview_refresco_estado"], "pendiente_revision")
        self.assertEqual(result["preview_candidato_id"], "1840809015")
        self.assertEqual(result["preview_candidato_titulo"], "Tema Uno")
        self.assertEqual(result["preview_candidato_artista"], "Otro Artista")
        self.assertEqual(result["preview_candidato_isrc"], "USABC2600001")
        self.assertEqual(result["preview_candidato_similitud_titulo"], 1.0)
        self.assertEqual(result["preview_candidato_similitud_artista"], 0.0)
        self.assertTrue(result["preview_candidato_version_compatible"])
        self.assertIn("artista=0.000", result["preview_refresco_error"])


class ManifestTests(unittest.TestCase):
    def test_requires_51_rows_and_never_modifies_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); manifest = root / "manifest.csv"; output = root / "out"
            fields = list(row().keys())
            with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
                for i in range(1,52): writer.writerow(row(i))
            original = manifest.read_bytes()
            with patch.object(refresher, "refresh_row", side_effect=lambda item, session: {**item, "preview_refresco_estado":"pendiente_revision", "preview_refresco_error":"test"}):
                report = refresher.run(manifest, output, pause_seconds=0)
            self.assertEqual(report["total_canciones"], 51)
            self.assertFalse(report["publicacion_habilitada"])
            self.assertEqual(manifest.read_bytes(), original)
            self.assertTrue((output / "manifiesto-51-previews-renovados.csv").is_file())
            self.assertTrue((output / "preview-refresh-report.json").is_file())

    def test_rejects_duplicate_deezer_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); manifest = root / "manifest.csv"
            fields = list(row().keys())
            with manifest.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
                for i in range(1,52):
                    item = row(i)
                    if i == 2: item["deezer_track_id"] = "1001"
                    writer.writerow(item)
            with self.assertRaises(refresher.RefreshError):
                refresher.run(manifest, root / "out", pause_seconds=0)

if __name__ == "__main__":
    unittest.main()
