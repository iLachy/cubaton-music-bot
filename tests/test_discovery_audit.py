import unittest

from audit_discovery import _ids_canales


class DiscoveryAuditTests(unittest.TestCase):
    def test_collects_primary_and_additional_channel_ids(self):
        artistas = [
            {"nombre": "Uno", "channel_id": "UC_ONE"},
            {
                "nombre": "Dos",
                "channel_id": "UC_TWO",
                "channel_ids": ["UC_TWO", "UC_TWO_ALT"],
            },
            {"nombre": "Solo Deezer", "deezer_id": "123"},
        ]

        self.assertEqual(
            _ids_canales(artistas),
            {"UC_ONE", "UC_TWO", "UC_TWO_ALT"},
        )


if __name__ == "__main__":
    unittest.main()
