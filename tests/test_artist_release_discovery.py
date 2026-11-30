import unittest
from unittest.mock import Mock

import bot


class ArtistReleaseDiscoveryTests(unittest.TestCase):
    def test_reads_full_singles_catalog_and_extracts_track(self):
        ytmusic = Mock()
        ytmusic.get_artist.return_value = {
            "singles": {
                "browseId": "UC_ARTIST",
                "params": "SINGLES_PARAMS",
                "results": [
                    {
                        "title": "Single recién lanzado",
                        "browseId": "MPREb_SINGLE",
                        "year": "2026",
                    }
                ],
            },
            "albums": {"results": []},
        }
        ytmusic.get_artist_albums.return_value = [
            {
                "title": "Single recién lanzado",
                "browseId": "MPREb_SINGLE",
                "type": "Single",
                "year": "2026",
            }
        ]
        ytmusic.get_album.return_value = {
            "title": "Single recién lanzado",
            "type": "Single",
            "year": "2026",
            "tracks": [
                {
                    "videoId": "VIDEO_NUEVO",
                    "title": "Tema nuevo",
                    "artists": [{"name": "Artista de prueba"}],
                }
            ],
        }

        canciones = bot.obtener_lanzamientos_artista(
            ytmusic,
            {
                "nombre": "Artista de prueba",
                "channel_id": "UC_ARTIST",
            },
        )

        ytmusic.get_artist_albums.assert_called_once_with(
            "UC_ARTIST",
            "SINGLES_PARAMS",
            limit=None,
            order="Recency",
        )
        ytmusic.get_album.assert_called_once_with("MPREb_SINGLE")
        self.assertEqual(len(canciones), 1)
        self.assertEqual(canciones[0]["id"], "video:VIDEO_NUEVO")
        self.assertEqual(canciones[0]["titulo"], "Tema nuevo")
        self.assertEqual(canciones[0]["tipo"], "Single")
        self.assertEqual(canciones[0]["anio"], "2026")
        self.assertEqual(canciones[0]["nombre_publicacion"], "Single")

    def test_does_not_duplicate_track_already_found_in_another_release(self):
        ytmusic = Mock()
        ytmusic.get_artist.return_value = {
            "singles": {
                "browseId": "UC_ARTIST",
                "params": "SINGLES_PARAMS",
                "results": [{"title": "Single", "browseId": "MPREb_SINGLE"}],
            },
            "albums": {
                "results": [
                    {
                        "title": "Álbum",
                        "browseId": "MPREb_ALBUM",
                        "type": "Album",
                        "year": "2026",
                    }
                ]
            },
        }
        ytmusic.get_artist_albums.return_value = [
            {
                "title": "Single",
                "browseId": "MPREb_SINGLE",
                "type": "Single",
                "year": "2026",
            }
        ]
        track = {
            "videoId": "VIDEO_COMPARTIDO",
            "title": "Tema compartido",
            "artists": [{"name": "Artista de prueba"}],
        }
        ytmusic.get_album.side_effect = [
            {
                "title": "Single",
                "type": "Single",
                "year": "2026",
                "tracks": [track],
            },
            {
                "title": "Álbum",
                "type": "Album",
                "year": "2026",
                "tracks": [track],
            },
        ]

        canciones = bot.obtener_lanzamientos_artista(
            ytmusic,
            {
                "nombre": "Artista de prueba",
                "channel_id": "UC_ARTIST",
            },
        )

        self.assertEqual(
            [cancion["id"] for cancion in canciones],
            ["video:VIDEO_COMPARTIDO"],
        )



    def test_reads_full_album_catalog_beyond_artist_summary(self):
        ytmusic = Mock()
        ytmusic.get_artist.return_value = {
            "singles": {"results": []},
            "albums": {
                "browseId": "UC_ARTIST",
                "params": "ALBUMS_PARAMS",
                "results": [
                    {
                        "title": "Álbum destacado",
                        "browseId": "MPREb_FEATURED",
                        "type": "Album",
                        "year": "2026",
                    }
                ],
            },
        }
        ytmusic.get_artist_albums.return_value = [
            {
                "title": "Álbum reciente no incluido en el resumen",
                "browseId": "MPREb_RECENT",
                "type": "Album",
                "year": "2026",
            }
        ]
        ytmusic.get_album.side_effect = [
            {
                "title": "Álbum reciente no incluido en el resumen",
                "type": "Album",
                "year": "2026",
                "tracks": [
                    {
                        "videoId": "VIDEO_ALBUM_RECIENTE",
                        "title": "Tema del álbum reciente",
                        "artists": [{"name": "Artista de prueba"}],
                    }
                ],
            },
            {
                "title": "Álbum destacado",
                "type": "Album",
                "year": "2026",
                "tracks": [],
            },
        ]

        canciones = bot.obtener_lanzamientos_artista(
            ytmusic,
            {
                "nombre": "Artista de prueba",
                "channel_id": "UC_ARTIST",
            },
        )

        ytmusic.get_artist_albums.assert_called_once_with(
            "UC_ARTIST",
            "ALBUMS_PARAMS",
            limit=None,
            order="Recency",
        )
        self.assertEqual(
            [cancion["id"] for cancion in canciones],
            ["video:VIDEO_ALBUM_RECIENTE"],
        )
        self.assertEqual(canciones[0]["tipo"], "Album")

if __name__ == "__main__":
    unittest.main()
