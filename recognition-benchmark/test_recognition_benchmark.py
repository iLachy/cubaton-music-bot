import json
import tempfile
import unittest
from pathlib import Path

import recognition_benchmark as bench


class ManifestTests(unittest.TestCase):
    def test_reads_manifest_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.csv"
            path.write_text(
                "orden_publicacion,titulo,preview_url,preview_candidato_artista\n"
                "1,El Carrito,https://example.com/preview.mp3,Artista\n",
                encoding="utf-8",
            )
            rows = bench._read_manifest(path)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["titulo"], "El Carrito")

    def test_rejects_non_https(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sample.csv"
            p.write_text("orden_publicacion,titulo,preview_url,preview_candidato_artista\n1,T,http://bad,A\n")
            with self.assertRaises(bench.BenchmarkError):
                bench._read_manifest(p)


class AudDLedgerTests(unittest.TestCase):
    def test_reserves_before_request_and_blocks_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ledger.json"
            bench._reserve_audd(p, "1", 300)
            data = json.loads(p.read_text())
            self.assertEqual(data["audd_attempts"], 1)
            self.assertEqual(data["audd"]["1"]["state"], "reserved")
            with self.assertRaises(bench.BenchmarkError):
                bench._reserve_audd(p, "1", 300)

    def test_enforces_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "ledger.json"
            p.write_text(json.dumps({"version": 1, "audd_attempts": 1, "audd": {"x": {"state": "completed"}}}))
            with self.assertRaises(bench.BenchmarkError):
                bench._reserve_audd(p, "2", 1)


class MatchingTests(unittest.TestCase):
    def test_isrc_is_decisive(self):
        self.assertEqual(bench._compare("Song", "Artist", "USABC1234567",
                                        {"title": "Different", "artist": "Someone", "isrc": "USABC1234567"}), "match")

    def test_no_match(self):
        self.assertEqual(bench._compare("Song", "Artist", "", {}), "no_match")

    def test_title_and_artist_match_ignores_accents(self):
        self.assertEqual(
            bench._compare("Dale Tu Si", "wow popy", "",
                           {"title": "Dale Tú Si", "artist": "Wow Popy"}),
            "match",
        )

    def test_spanish_enye_normalizes_consistently(self):
        self.assertEqual(
            bench._compare("Nino", "Artista", "",
                           {"title": "Niño", "artist": "Artista"}),
            "match",
        )

    def test_title_and_artist_match(self):
        self.assertEqual(bench._compare("El Carrito", "Musteerifa & Yulien Oviedo", "",
                                        {"title": "El Carrito", "artist": "Musteerifa & Yulien Oviedo"}), "match")


if __name__ == "__main__":
    unittest.main(verbosity=2)
