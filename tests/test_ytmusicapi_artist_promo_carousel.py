import unittest
from unittest.mock import patch

from ytmusicapi import YTMusic


class YTMusicArtistPromoCarouselRegressionTests(unittest.TestCase):
    def test_headerless_promo_carousel_does_not_hide_top_songs_shelf(self):
        response = {
            "header": {
                "musicImmersiveHeaderRenderer": {
                    "title": {"runs": [{"text": "Artista de prueba"}]},
                    "subscriptionButton": {
                        "subscribeButtonRenderer": {
                            "channelId": "UC_test_artist",
                            "subscribed": False,
                            "subscriberCountText": {"runs": [{"text": "1"}]},
                        }
                    },
                }
            },
            "contents": {
                "singleColumnBrowseResultsRenderer": {
                    "tabs": [
                        {
                            "tabRenderer": {
                                "content": {
                                    "sectionListRenderer": {
                                        "contents": [
                                            {
                                                # YouTube sometimes inserts this promotional
                                                # carousel before the actual songs shelf.
                                                "musicCarouselShelfRenderer": {
                                                    "contents": []
                                                }
                                            },
                                            {
                                                "musicShelfRenderer": {
                                                    "title": {
                                                        "runs": [
                                                            {
                                                                "text": "Top songs",
                                                                "navigationEndpoint": {
                                                                    "browseEndpoint": {
                                                                        "browseId": "VL_test_top_songs"
                                                                    }
                                                                },
                                                            }
                                                        ]
                                                    },
                                                    "contents": [],
                                                }
                                            },
                                        ]
                                    }
                                }
                            }
                        }
                    ]
                }
            },
        }

        ytmusic = YTMusic()
        with patch.object(ytmusic, "_send_request", return_value=response):
            artist = ytmusic.get_artist("UC_test_artist")

        self.assertEqual(
            artist["songs"]["browseId"],
            "VL_test_top_songs",
        )
        self.assertEqual(artist["songs"]["results"], [])


if __name__ == "__main__":
    unittest.main()
