"""Conservative metadata matching for privately submitted full-track audio.

This module never downloads, forwards, stores, or publishes audio. It only compares
metadata already extracted from a user-submitted file with publication records.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable


DEFAULT_DURATION_TOLERANCE_SECONDS = 12


def _normalise_text(value: Any) -> str:
    text = " ".join(str(value or "").strip().split()).casefold()
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _normalise_title(value: Any) -> str:
    text = str(value or "")
    text = re.sub(
        r"\s*[\[(]\s*(?:feat|ft|featuring|with)\b[^)\]]*[)\]]",
        "",
        text,
        flags=re.IGNORECASE,
    )
    return _normalise_text(text)


def _normalise_artists(value: Any) -> str:
    if isinstance(value, (list, tuple, set)):
        raw_values = [str(item).strip() for item in value if str(item).strip()]
    else:
        raw_text = str(value or "")
        raw_values = re.split(r"\\s*(?:,|&)\\s*", raw_text)
    # Artist order and the common comma/ampersand separator are presentation
    # details; compare exact normalized artist names as an unordered set.
    normalized = sorted({_normalise_text(item) for item in raw_values if _normalise_text(item)})
    return " & ".join(normalized)


def _positive_duration(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        duration = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return duration if duration > 0 else None


def _metadata_value(metadata: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = metadata.get(key)
        if value not in (None, ""):
            return value
    return None


def match_submitted_audio(
    audio_metadata: dict[str, Any],
    publication_records: Iterable[tuple[str, dict[str, Any]]],
    *,
    duration_tolerance_seconds: int = DEFAULT_DURATION_TOLERANCE_SECONDS,
) -> dict[str, Any]:
    """Return a unique exact metadata match or an explicit non-match status.

    A candidate must have the same normalized title and artist string and a
    duration within the configured tolerance. If both sides contain an ISRC,
    conflicting ISRCs disqualify the candidate. Ambiguous matches are never
    resolved by list order or fuzzy scoring.
    """
    if not isinstance(audio_metadata, dict):
        return {"status": "invalid_metadata", "matches": []}
    if (
        isinstance(duration_tolerance_seconds, bool)
        or not isinstance(duration_tolerance_seconds, int)
        or duration_tolerance_seconds < 0
    ):
        raise ValueError("duration_tolerance_seconds debe ser un entero >= 0.")

    title = _normalise_title(_metadata_value(audio_metadata, "title", " TIT2 "))
    artists = _normalise_artists(
        _metadata_value(audio_metadata, "artist", "artists", "TPE1")
    )
    duration = _positive_duration(
        _metadata_value(audio_metadata, "duration_seconds", "duration")
    )
    isrc = _normalise_text(_metadata_value(audio_metadata, "isrc", "TSRC"))

    if not title or not artists or duration is None:
        return {"status": "insufficient_metadata", "matches": []}

    matches = []
    for song_key, record in publication_records:
        if not isinstance(record, dict):
            continue
        song_data = record.get("song_data")
        if not isinstance(song_data, dict):
            continue

        candidate_title = _normalise_title(song_data.get("titulo"))
        candidate_artists = _normalise_artists(song_data.get("artistas"))
        candidate_duration = _positive_duration(song_data.get("duracion_segundos"))
        if not candidate_title or not candidate_artists or candidate_duration is None:
            continue
        if candidate_title != title or candidate_artists != artists:
            continue
        if abs(candidate_duration - duration) > duration_tolerance_seconds:
            continue

        candidate_isrc = _normalise_text(
            _metadata_value(song_data, "isrc", "deezer_isrc")
        )
        if isrc and candidate_isrc and isrc != candidate_isrc:
            continue

        cover_step = record.get("cover")
        preview_step = record.get("preview")
        if not isinstance(cover_step, dict) or cover_step.get("status") != "sent" or not isinstance(preview_step, dict):
            continue
        if preview_step.get("status") == "not_available":
            rich_message = record.get("rich_message")
            if not isinstance(rich_message, dict) or not isinstance(rich_message.get("blocks"), list):
                continue
            message_id = cover_step.get("message_id")
        elif preview_step.get("status") == "sent":
            message_id = preview_step.get("message_id")
        else:
            continue
        if isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
            continue

        matches.append({
            "song_key": song_key,
            "message_id": message_id,
            "title": song_data.get("titulo"),
            "artists": song_data.get("artistas"),
            "duration_seconds": candidate_duration,
        })

    if not matches:
        return {"status": "no_match", "matches": []}
    if len(matches) > 1:
        return {"status": "ambiguous", "matches": matches}
    return {"status": "matched", "match": matches[0], "matches": matches}
