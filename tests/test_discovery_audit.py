import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

import audit_discovery


class DiscoveryAuditTests(unittest.TestCase):
    def test_audit_uses_deezer_only_and_never_reads_persistent_state(self):
        artist = {"nombre": "Artista Uno", "deezer_id": "123"}
        song = {
            "id": "deezer:1",
            "titulo": "Tema nuevo",
            "artistas": "Artista Uno",
            "artista_monitorizado": "Artista Uno",
            "anio": "2026",
            "tipo": "Single",
            "nombre_publicacion": "Single",
            "fuente": "deezer",
            "fecha_lanzamiento_deezer": "2026-12-01",
            "boton_url": "https://www.deezer.com/track/1",
        }

        with (
            patch.object(audit_discovery, "ARTISTAS", [artist]),
            patch.object(
                audit_discovery.bot,
                "buscar_lanzamientos_deezer",
                return_value=[song],
            ) as discover_deezer,
            patch.object(
                audit_discovery.bot,
                "cargar_estado",
                side_effect=AssertionError("No se lee estado persistente"),
            ),
            patch.object(
                audit_discovery.bot,
                "obtener_lanzamientos_artista",
                side_effect=AssertionError("YTM no es detector"),
            ),
        ):
            output = StringIO()
            with redirect_stdout(output):
                audit_discovery.ejecutar_auditoria()

        discover_deezer.assert_called_once()
        self.assertIn("Fuente única de detección y fechas: Deezer", output.getvalue())
        self.assertIn("Tema nuevo", output.getvalue())
        self.assertIn("No se leyó ni modificó ningún archivo de estado", output.getvalue())

    def test_artist_without_deezer_id_is_skipped_without_other_source(self):
        artist = {"nombre": "Dj Honda"}
        with (
            patch.object(audit_discovery, "ARTISTAS", [artist]),
            patch.object(
                audit_discovery.bot,
                "buscar_lanzamientos_deezer",
                side_effect=AssertionError("No hay Deezer ID"),
            ) as discover,
        ):
            output = StringIO()
            with redirect_stdout(output):
                audit_discovery.ejecutar_auditoria()

        discover.assert_not_called()
        self.assertIn("REVISIÓN MANUAL", output.getvalue())
        self.assertIn("Artistas pendientes de revisión manual (sin Deezer): 1", output.getvalue())


if __name__ == "__main__":
    unittest.main()
