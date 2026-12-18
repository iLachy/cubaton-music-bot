import unittest

from full_track_intake import match_submitted_audio


def record(song_key="song-1", *, message_id=321, title="El Carrito",
           artists="Musteerifa, Yulien Oviedo", duration=171, isrc=None):
    song_data = {
        "titulo": title,
        "artistas": artists,
        "duracion_segundos": duration,
    }
    if isrc:
        song_data["isrc"] = isrc
    return (
        song_key,
        {
            "song_data": song_data,
            "preview": {"status": "sent", "message_id": message_id},
            "cover": {"status": "sent", "message_id": message_id},
        },
    )


class FullTrackIntakeMatchingTests(unittest.TestCase):
    def setUp(self):
        self.audio = {
            "title": "El Carrito",
            "artist": "Musteerifa, Yulien Oviedo",
            "duration_seconds": 171,
        }

    def test_unique_exact_match(self):
        result = match_submitted_audio(self.audio, [record()])
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["match"]["song_key"], "song-1")
        self.assertEqual(result["match"]["message_id"], 321)

    def test_normalizes_accents_case_and_feat_suffix(self):
        audio = {
            "title": "EL CARRITO (feat. Otro Artista)",
            "artist": "MUSTEERIFA, YULIÉN OVIEDO",
            "duration_seconds": 179,
        }
        result = match_submitted_audio(audio, [record()])
        self.assertEqual(result["status"], "matched")

    def test_artist_comma_and_ampersand_separators_match_exact_artist_set(self):
        audio = dict(self.audio, artist="Yulien Oviedo & Musteerifa")
        self.assertEqual(
            match_submitted_audio(
                audio,
                [record(artists="Musteerifa, Yulien Oviedo")],
            )["status"],
            "matched",
        )

    def test_duration_outside_tolerance_does_not_match(self):
        audio = dict(self.audio, duration_seconds=184)
        self.assertEqual(
            match_submitted_audio(audio, [record()])["status"], "no_match"
        )

    def test_conflicting_isrc_disqualifies_candidate(self):
        audio = dict(self.audio, isrc="USABC1234567")
        self.assertEqual(
            match_submitted_audio(
                audio, [record(isrc="USXYZ7654321")]
            )["status"],
            "no_match",
        )

    def test_missing_candidate_isrc_does_not_block_title_match(self):
        audio = dict(self.audio, isrc="USABC1234567")
        self.assertEqual(
            match_submitted_audio(audio, [record()])["status"], "matched"
        )

    def test_ambiguous_matches_are_not_guessed(self):
        result = match_submitted_audio(
            self.audio, [record("song-1", message_id=321),
                         record("song-2", message_id=654)]
        )
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(len(result["matches"]), 2)

    def test_unpublished_or_unknown_message_is_ignored(self):
        unpublished = record()
        unpublished[1]["preview"]["status"] = "unknown"
        unpublished[1]["cover"]["status"] = "pending"
        self.assertEqual(
            match_submitted_audio(self.audio, [unpublished])["status"],
            "no_match",
        )

    def test_rich_publication_without_preview_matches_original_message(self):
        no_preview = record(message_id=321)
        no_preview[1]["preview"] = {"status": "not_available", "message_id": None}
        no_preview[1]["rich_message"] = {"blocks": [{"type": "photo"}]}
        result = match_submitted_audio(self.audio, [no_preview])
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["match"]["message_id"], 321)

    def test_publication_without_preview_and_without_rich_structure_is_ignored(self):
        no_preview = record()
        no_preview[1]["preview"] = {"status": "not_available", "message_id": None}
        self.assertEqual(match_submitted_audio(self.audio, [no_preview])["status"], "no_match")

    def test_insufficient_metadata_is_rejected(self):
        self.assertEqual(
            match_submitted_audio({"title": "El Carrito"}, [record()])["status"],
            "insufficient_metadata",
        )

    def test_invalid_tolerance_is_rejected(self):
        with self.assertRaises(ValueError):
            match_submitted_audio(self.audio, [record()],
                                  duration_tolerance_seconds=-1)


if __name__ == "__main__":
    unittest.main()
