import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ytmusic_audio import (
    AudioDownloadError,
    AudioSourceAccessBlocked,
    _es_bloqueo_de_acceso,
    _validar_duracion,
    validar_url_ytmusic,
)


class YTMusicAudioTests(unittest.TestCase):
    def test_accepts_youtube_music_watch_url(self):
        self.assertTrue(validar_url_ytmusic("https://music.youtube.com/watch?v=abc123"))

    def test_accepts_youtube_watch_url(self):
        self.assertTrue(validar_url_ytmusic("https://www.youtube.com/watch?v=abc123"))

    def test_rejects_non_youtube_hosts(self):
        self.assertFalse(validar_url_ytmusic("https://example.com/watch?v=abc123"))

    def test_rejects_short_or_playlist_urls(self):
        self.assertFalse(validar_url_ytmusic("https://music.youtube.com/playlist?list=abc"))
        self.assertFalse(validar_url_ytmusic("https://music.youtube.com/watch?v="))

    def test_rejects_duplicate_video_ids(self):
        self.assertFalse(validar_url_ytmusic(
            "https://music.youtube.com/watch?v=abc&v=def"
        ))

    def test_detects_youtube_bot_challenge(self):
        error = RuntimeError("Sign in to confirm you're not a bot")
        self.assertTrue(_es_bloqueo_de_acceso(error))

    def test_does_not_misclassify_generic_download_errors(self):
        error = RuntimeError("HTTP 503: Service Unavailable")
        self.assertFalse(_es_bloqueo_de_acceso(error))

    def test_access_blocked_is_a_download_error(self):
        self.assertTrue(issubclass(AudioSourceAccessBlocked, AudioDownloadError))

    def test_duration_requires_full_track(self):
        with self.assertRaises(AudioDownloadError):
            _validar_duracion(30, 900)

    def test_duration_enforces_upper_limit(self):
        with self.assertRaises(AudioDownloadError):
            _validar_duracion(901, 900)

    def test_duration_rejects_missing_metadata(self):
        with self.assertRaises(AudioDownloadError):
            _validar_duracion(None, 900)


if __name__ == "__main__":
    unittest.main()
