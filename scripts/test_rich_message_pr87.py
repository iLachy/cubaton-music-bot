#!/usr/bin/env python3
"""Envía una sola muestra del diseño de la rama indicada a un canal privado fijo."""
from __future__ import annotations

import json
import os
import sys
from io import BytesIO
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from telegram_rich_message import build_rich_message
from scripts.test_rich_message_private_channel import (
    TEST_CHAT_ID,
    _download_asset,
    _get_deezer_track,
    _validate_private_destination,
    resolve_required_youtube_music_button,
)

API = "https://api.telegram.org"


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    track_id = os.environ.get("DEEZER_TRACK_ID", "").strip()
    if not token or not track_id.isdigit():
        raise RuntimeError("Faltan TELEGRAM_BOT_TOKEN o DEEZER_TRACK_ID numérico.")

    destination = _validate_private_destination(token)
    track = _get_deezer_track(track_id)
    if str(track.get("id")) != track_id:
        raise RuntimeError("Deezer no devolvió el ID solicitado.")

    ytm_url, score = resolve_required_youtube_music_button(track)
    album = track.get("album") or {}
    cover_url = album.get("cover_xl") or album.get("cover_big") or album.get("cover")
    preview_url = track.get("preview")
    if not cover_url or not preview_url:
        raise RuntimeError("La pista no ofrece portada y preview.")

    cover_bytes, cover_mime = _download_asset(cover_url, "portada")
    audio_bytes, audio_mime = _download_asset(preview_url, "audio")
    if cover_mime not in {"image/jpeg", "image/png"}:
        raise RuntimeError("La portada debe ser JPEG o PNG.")

    song = {
        "id": f"deezer:{track_id}",
        "titulo": track.get("title"),
        "artistas": ", ".join(
            dict.fromkeys(
                str(item.get("name") or "").strip()
                for item in [
                    track.get("artist") or {},
                    *(track.get("contributors") or []),
                ]
                if str(item.get("name") or "").strip()
            )
        ),
        "nombre_publicacion": (album.get("title") or track.get("title")),
        "duracion_segundos": track.get("duration"),
        "fecha_lanzamiento_deezer": album.get("release_date") or track.get("release_date"),
        "portada_url": cover_url,
        "deezer_url": track.get("link") or f"https://www.deezer.com/track/{track_id}",
        "youtube_url": ytm_url,
        "spotify_url": None,
    }
    preview = {
        "bytes": audio_bytes,
        "extension": "mp3" if audio_mime in {"audio/mpeg", "audio/mp3"} else "m4a",
        "mime": audio_mime or "audio/mpeg",
    }
    message = build_rich_message(song, preview)

    files = {
        "cover": ("cover.jpg" if cover_mime == "image/jpeg" else "cover.png",
                  BytesIO(cover_bytes), cover_mime),
        "audio": ("preview.mp3", BytesIO(audio_bytes), preview["mime"]),
    }
    try:
        response = requests.post(
            f"{API}/bot{token}/sendRichMessage",
            data={"chat_id": TEST_CHAT_ID,
                  "rich_message": json.dumps(message, ensure_ascii=False)},
            files=files,
            timeout=60,
        )
    finally:
        for _, stream, _ in files.values():
            stream.close()

    payload = response.json()
    if not response.ok or not payload.get("ok"):
        raise RuntimeError(f"Telegram rechazó la prueba: {payload}")
    print("Prueba del PR enviada al canal privado.")
    print(f"Destino: {destination.get('title', '(canal privado)')}")
    print(f"Canción: {song['titulo']} — {song['artistas']}")
    print(f"Coincidencia YouTube Music: {score:.2f}")
    print(f"Spotify: omitido (sin enlace directo verificado).")
    print(f"message_id: {payload.get('result', {}).get('message_id')}")


if __name__ == "__main__":
    main()
