#!/usr/bin/env python3
"""Publish one legacy and one Rich Message sample to the fixed private test channel.

This runner deliberately does not import or mutate production publication state.
It writes only artifacts/private_test_messages.json for the later replacement test.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import requests
from mutagen.mp3 import MP3

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from telegram_rich_message import build_rich_message
from scripts.test_rich_message_private_channel import (
    TEST_CHAT_ID,
    _download_asset,
    _get_deezer_track,
    _validate_private_destination,
)

TELEGRAM_API = "https://api.telegram.org"
MAX_ASSET_BYTES = 20 * 1024 * 1024


def _telegram(token: str, method: str, *, data=None, files=None) -> dict:
    response = requests.post(
        f"{TELEGRAM_API}/bot{token}/{method}",
        data=data,
        files=files,
        timeout=60,
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"Telegram devolvió HTTP {response.status_code} sin JSON.") from exc
    if not response.ok or not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError(f"Telegram rechazó {method}: {str(payload)[:1000]}")
    result = payload.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("message_id"), int):
        raise RuntimeError(f"Telegram no devolvió message_id válido para {method}.")
    return result


def _artists(track: dict) -> str:
    names = []
    for item in [track.get("artist") or {}, *(track.get("contributors") or [])]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if name and name.casefold() not in {value.casefold() for value in names}:
            names.append(name)
    if not names:
        raise RuntimeError("Deezer no devolvió artistas.")
    return ", ".join(names)


def _song_data(track: dict) -> dict:
    title = str(track.get("title") or "").strip()
    duration = track.get("duration")
    track_id = str(track.get("id") or "")
    album = track.get("album") or {}
    if not title or not re.fullmatch(r"\d{1,12}", track_id):
        raise RuntimeError("Metadatos Deezer incompletos.")
    if isinstance(duration, bool) or not isinstance(duration, int) or duration <= 0:
        raise RuntimeError("Deezer no devolvió una duración válida.")
    return {
        "id": f"deezer:{track_id}",
        "titulo": title,
        "artistas": _artists(track),
        "nombre_publicacion": str(album.get("title") or title),
        "duracion_segundos": duration,
        "fecha_lanzamiento_deezer": album.get("release_date") or track.get("release_date"),
        "isrc": track.get("isrc"),
        "portada_url": album.get("cover_xl") or album.get("cover_big") or album.get("cover"),
        "deezer_url": track.get("link") or f"https://www.deezer.com/track/{track_id}",
    }


def _assets(track: dict) -> tuple[bytes, str, bytes, str, int]:
    album = track.get("album") or {}
    cover_url = album.get("cover_xl") or album.get("cover_big") or album.get("cover")
    preview_url = track.get("preview")
    if not cover_url or not preview_url:
        raise RuntimeError("La pista no ofrece portada y preview.")
    cover, cover_mime = _download_asset(cover_url, "portada")
    audio, audio_mime = _download_asset(preview_url, "audio")
    if len(cover) > MAX_ASSET_BYTES or len(audio) > MAX_ASSET_BYTES:
        raise RuntimeError("Un recurso supera el límite de 20 MiB.")
    if cover_mime not in {"image/jpeg", "image/png"}:
        raise RuntimeError("La portada debe ser JPEG o PNG.")
    if audio_mime not in {"audio/mpeg", "audio/mp3"}:
        raise RuntimeError("El preview debe ser MP3 para esta prueba.")
    duration = int(round(float(MP3(BytesIO(audio)).info.length)))
    if not 28 <= duration <= 32:
        raise RuntimeError(f"El preview dura {duration}s; se esperaba aproximadamente 30s.")
    return cover, cover_mime, audio, audio_mime, duration


def _legacy_publish(token: str, song: dict, cover: bytes, cover_mime: str,
                    preview: bytes, preview_mime: str, preview_duration: int) -> dict:
    title = html.escape(song["titulo"])
    artists = html.escape(song["artistas"])
    album = html.escape(song["nombre_publicacion"])
    caption = (
        f"🎤 {artists}\n<blockquote>🎵 <b>{title}</b></blockquote>\n"
        f"📀 <i>{album}</i>\n\n⏳ {song['duracion_segundos']} s\n"
        f"📆 {html.escape(str(song.get('fecha_lanzamiento_deezer') or ''))}\n\n"
        "<b>@Cubaton_Music</b>"
    )
    keyboard = {
        "inline_keyboard": [[{
            "text": "Deezer",
            "url": song["deezer_url"],
        }]]
    }
    photo_name = "cover.jpg" if cover_mime == "image/jpeg" else "cover.png"
    photo = _telegram(
        token,
        "sendPhoto",
        data={
            "chat_id": TEST_CHAT_ID,
            "caption": caption,
            "parse_mode": "HTML",
            "reply_markup": json.dumps(keyboard, ensure_ascii=False),
        },
        files={"photo": (photo_name, BytesIO(cover), cover_mime)},
    )
    audio = _telegram(
        token,
        "sendAudio",
        data={
            "chat_id": TEST_CHAT_ID,
            "title": song["titulo"],
            "performer": song["artistas"],
            "duration": preview_duration,
            "caption": "Preview oficial",
        },
        files={"audio": ("preview.mp3", BytesIO(preview), preview_mime)},
    )
    return {"cover": photo["message_id"], "preview": audio["message_id"]}


def _rich_publish(token: str, song: dict, cover: bytes, cover_mime: str,
                  preview: bytes, preview_mime: str, preview_duration: int) -> tuple[int, dict]:
    preview_data = {
        "bytes": preview,
        "extension": "mp3",
        "mime": preview_mime,
    }
    rich = build_rich_message(song, preview_data)
    photo_name = "cover.jpg" if cover_mime == "image/jpeg" else "cover.png"
    files = {
        "cover": (photo_name, BytesIO(cover), cover_mime),
        "audio": ("preview.mp3", BytesIO(preview), preview_mime),
    }
    try:
        result = _telegram(
            token,
            "sendRichMessage",
            data={
                "chat_id": TEST_CHAT_ID,
                "rich_message": json.dumps(rich, ensure_ascii=False),
            },
            files=files,
        )
    finally:
        for _, stream, _ in files.values():
            stream.close()
    returned = result.get("rich_message")
    if not isinstance(returned, dict) or not isinstance(returned.get("blocks"), list):
        raise RuntimeError(
            "Telegram no devolvió el Rich Message completo; no se registrará "
            "un objetivo que no pueda editarse con seguridad."
        )
    return result["message_id"], returned


def _record(song: dict, cover_id: int, preview_id: int,
            rich_message: dict | None = None) -> dict:
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "song_data": song,
        "cover": {"status": "sent", "message_id": cover_id, "sent_at": now},
        "preview": {"status": "sent", "message_id": preview_id, "sent_at": now},
        "private_test_only": True,
        "chat_id": int(TEST_CHAT_ID),
    }
    if rich_message is not None:
        record["rich_message"] = rich_message
    return record


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    legacy_id = os.environ.get("LEGACY_DEEZER_TRACK_ID", "").strip()
    rich_id = os.environ.get("RICH_DEEZER_TRACK_ID", "").strip()
    confirm = os.environ.get("CONFIRM_PRIVATE_TEST", "").strip().lower()
    rights = os.environ.get("CONFIRM_OWNERSHIP_OR_DISTRIBUTION_RIGHTS", "").strip().lower()
    if not token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN.")
    if confirm != "true" or rights != "true":
        raise RuntimeError("Faltan las confirmaciones explícitas de prueba y derechos.")
    if not re.fullmatch(r"\d{1,12}", legacy_id) or not re.fullmatch(r"\d{1,12}", rich_id):
        raise RuntimeError("Ambos Deezer Track ID deben ser numéricos.")
    if legacy_id == rich_id:
        raise RuntimeError("Usa dos canciones distintas para evitar cruces en la prueba.")

    destination = _validate_private_destination(token)
    if str(destination.get("id")) != TEST_CHAT_ID:
        raise RuntimeError("Bloqueado: el destino no es el canal privado permitido.")

    legacy_track = _get_deezer_track(legacy_id)
    rich_track = _get_deezer_track(rich_id)
    if str(legacy_track.get("id")) != legacy_id or str(rich_track.get("id")) != rich_id:
        raise RuntimeError("Deezer no devolvió exactamente los IDs solicitados.")

    legacy_song = _song_data(legacy_track)
    rich_song = _song_data(rich_track)
    legacy_assets = _assets(legacy_track)
    rich_assets = _assets(rich_track)

    legacy_ids = _legacy_publish(token, legacy_song, *legacy_assets)
    rich_message_id, returned_rich = _rich_publish(token, rich_song, *rich_assets)

    state = {
        "version": 1,
        "channel": {"id": int(TEST_CHAT_ID), "kind": "private_test"},
        "songs": {
            f"private-legacy-{legacy_id}": _record(
                legacy_song, legacy_ids["cover"], legacy_ids["preview"]
            ),
            f"private-rich-{rich_id}": _record(
                rich_song, rich_message_id, rich_message_id, returned_rich
            ),
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    output = ROOT / "artifacts" / "private_test_messages.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Canal privado validado: {destination.get('title', '(sin título)')}")
    print(f"Legacy: {legacy_song['titulo']} — {legacy_song['artistas']}; "
          f"cover={legacy_ids['cover']}, preview={legacy_ids['preview']}")
    print(f"Rich Message: {rich_song['titulo']} — {rich_song['artistas']}; "
          f"message_id={rich_message_id}")
    print(f"Registro aislado generado: {output}")


if __name__ == "__main__":
    main()
