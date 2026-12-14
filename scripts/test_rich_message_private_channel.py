#!/usr/bin/env python3
"""Prueba manual y aislada de Telegram sendRichMessage en un canal privado.

No importa el bot, no toca el estado de publicación y tiene el chat de destino
fijado en código. Solo envía después de validar el canal, permisos y recursos.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime
from io import BytesIO

from PIL import Image, ImageFilter
from urllib.parse import urlparse

import requests

TEST_CHAT_ID = "-1003715166953"
PRODUCTION_CHAT = "@Cubaton_Music"
DEEZER_API = "https://api.deezer.com"
TELEGRAM_API = "https://api.telegram.org"
TIMEOUT = 30


def _get_json(url: str, *, params=None) -> dict:
    response = requests.get(url, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise RuntimeError("El proveedor devolvió datos no válidos.")
    return payload


def _telegram(token: str, method: str, *, data=None, files=None) -> dict:
    response = requests.post(
        f"{TELEGRAM_API}/bot{token}/{method}",
        data=data,
        files=files,
        timeout=TIMEOUT,
    )
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"Telegram devolvió HTTP {response.status_code} sin JSON.") from exc
    if not response.ok or not payload.get("ok"):
        description = str(payload.get("description") or "error sin descripción")
        raise RuntimeError(f"Telegram rechazó {method} (HTTP {response.status_code}): {description}")
    return payload["result"]


def _validate_private_destination(token: str) -> dict:
    me = _telegram(token, "getMe")
    test_chat = _telegram(token, "getChat", data={"chat_id": TEST_CHAT_ID})
    production_chat = _telegram(token, "getChat", data={"chat_id": PRODUCTION_CHAT})

    if str(test_chat.get("id")) != TEST_CHAT_ID or test_chat.get("type") != "channel":
        raise RuntimeError("El destino fijado no coincide con el canal privado esperado.")
    if str(test_chat.get("id")) == str(production_chat.get("id")):
        raise RuntimeError("Bloqueado: el destino coincide con el canal productivo.")

    membership = _telegram(
        token,
        "getChatMember",
        data={"chat_id": TEST_CHAT_ID, "user_id": me["id"]},
    )
    if membership.get("status") not in {"administrator", "creator"}:
        raise RuntimeError("El bot no es administrador del canal privado.")
    if membership.get("status") == "administrator" and not membership.get("can_post_messages"):
        raise RuntimeError("El bot no tiene permiso para publicar en el canal privado.")
    return test_chat


def _download_asset(url: str, kind: str) -> tuple[bytes, str]:
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not parsed.netloc:
        raise RuntimeError(f"La URL de {kind} no es HTTPS válida.")
    response = requests.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    content = response.content or b""
    mime = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
    if len(content) < 1024:
        raise RuntimeError(f"El recurso de {kind} está vacío o es demasiado pequeño.")
    if kind == "portada":
        valid = content.startswith(b"\xff\xd8\xff") or content.startswith(b"\x89PNG\r\n\x1a\n")
        if not valid or not mime.startswith("image/"):
            raise RuntimeError("La portada descargada no es una imagen válida.")
    else:
        if not (mime in {"audio/mpeg", "audio/mp3"} or content.startswith(b"ID3") or (
            len(content) > 1 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0
        )):
            raise RuntimeError("El preview descargado no parece ser MP3.")
    return content, mime


def _format_date(value: str) -> str:
    try:
        return datetime.strptime(value[:10], "%Y-%m-%d").strftime("%-d/%-m/%Y")
    except (TypeError, ValueError):
        return ""


def _make_compact_cover(image_bytes: bytes) -> bytes:
    """Keep the full square artwork while making the displayed cover slightly wider."""
    with Image.open(BytesIO(image_bytes)) as source:
        artwork = source.convert("RGB")
    width, height = artwork.size
    target_width = max(width, round(height * 16 / 15))
    background = artwork.resize((target_width, height), Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(radius=max(8, round(height * 0.025)))
    )
    background.paste(artwork, ((target_width - width) // 2, 0))
    output = BytesIO()
    background.save(output, format="JPEG", quality=92, optimize=True)
    return output.getvalue()


def build_rich_message(
    track: dict,
    audio_duration: int,
    button_provider: str = "deezer",
    button_url: str | None = None,
) -> dict:
    """Compose Version B: compact cover, pull quote, editorial metadata and native audio."""
    title = str(track.get("title") or "").strip()
    artist = str((track.get("artist") or {}).get("name") or "").strip()
    album = track.get("album") or {}
    album_title = str(album.get("title") or "").strip()
    release_date = _format_date(str(album.get("release_date") or track.get("release_date") or ""))
    track_id = str(track.get("id") or "")
    provider = str(button_provider or "").strip().lower()
    button_options = {
        "deezer": ("Deezer", "primary"),
        "youtube_music": ("YouTube Music", "danger"),
    }
    if provider not in button_options:
        raise RuntimeError("La plataforma del botón debe ser Deezer o YouTube Music.")
    button_label, button_style = button_options[provider]
    if not title or not artist or not re.fullmatch(r"\d+", track_id):
        raise RuntimeError("Deezer no devolvió título, artista e ID válidos.")

    blocks = [
        {"type": "photo", "photo": {"type": "photo", "media": "attach://cover"}},
        {
            "type": "pullquote",
            "text": ["🎵 ", {"type": "italic", "text": title}],
        },
        {"type": "paragraph", "text": [{"type": "bold", "text": f"🎤 {artist}"}]},
    ]
    if album_title:
        blocks.append({
            "type": "paragraph",
            "text": ["💿 ", {"type": "italic", "text": album_title}],
        })

    duration_text = f"⏳ {audio_duration // 60}:{audio_duration % 60:02d}"
    if release_date:
        details_block = {
            "type": "table",
            "is_compact": True,
            "cells": [[
                {"text": duration_text, "align": "left"},
                {"text": f"📆 {release_date}", "align": "right"},
            ]],
        }
    else:
        details_block = {"type": "paragraph", "text": duration_text}
    resolved_button_url = button_url or track.get("button_url") or track.get("youtube_url")
    if not resolved_button_url:
        if provider == "deezer":
            resolved_button_url = f"https://www.deezer.com/track/{track_id}"
        else:
            raise RuntimeError("Falta la URL de YouTube Music para el botón.")
    blocks.extend([
        details_block,
        {"type": "divider"},
        {
            "type": "audio",
            "audio": {
                "type": "audio",
                "media": "attach://audio",
                "title": title,
                "performer": artist,
                "duration": audio_duration,
            },
        },
        {"type": "paragraph", "text": [{"type": "italic", "text": "Preview oficial"}]},
        {
            "type": "buttons",
            "align": "center",
            "buttons": [{
                "text": button_label,
                "style": button_style,
                "url": resolved_button_url,
            }],
        },
        {"type": "divider"},
        {"type": "footer", "text": [{"type": "bold", "text": "@Cubaton_Music"}]},
    ])
    return {"blocks": blocks}


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    track_id = os.environ.get("DEEZER_TRACK_ID", "3135556").strip()
    if not token:
        raise RuntimeError("Falta el secreto TELEGRAM_BOT_TOKEN.")
    if not re.fullmatch(r"\d{1,12}", track_id):
        raise RuntimeError("El ID Deezer debe ser numérico.")

    destination = _validate_private_destination(token)
    track = _get_json(f"{DEEZER_API}/track/{track_id}")
    if str(track.get("id")) != track_id:
        raise RuntimeError("Deezer no devolvió exactamente el ID solicitado.")
    album = track.get("album") or {}
    cover_url = album.get("cover_xl") or album.get("cover_big") or album.get("cover")
    preview_url = track.get("preview")
    if not cover_url or not preview_url:
        raise RuntimeError("El lanzamiento no ofrece portada y preview de audio.")

    cover_bytes, _ = _download_asset(cover_url, "portada")
    cover_bytes = _make_compact_cover(cover_bytes)
    audio_bytes, _ = _download_asset(preview_url, "audio")
    from mutagen.mp3 import MP3

    audio = MP3(BytesIO(audio_bytes))
    duration = int(round(float(audio.info.length)))
    if not 28 <= duration <= 32:
        raise RuntimeError(f"El preview dura {duration}s; se esperaba un clip cercano a 30s.")

    rich_message = build_rich_message(track, duration)
    result = _telegram(
        token,
        "sendRichMessage",
        data={
            "chat_id": TEST_CHAT_ID,
            "rich_message": json.dumps(rich_message, ensure_ascii=False),
        },
        files={
            "cover": ("cover.jpg", BytesIO(cover_bytes), "image/jpeg"),
            "audio": ("preview.mp3", BytesIO(audio_bytes), "audio/mpeg"),
        },
    )
    print("Prueba enviada correctamente.")
    print(f"Canal privado: {destination.get('title', '(sin título)')}")
    print(f"Lanzamiento: {track.get('title')} — {(track.get('artist') or {}).get('name')}")
    print(f"Preview: {duration}s; {len(audio_bytes)} bytes")
    print(f"Portada: {len(cover_bytes)} bytes")
    print(f"Telegram message_id: {result.get('message_id')}")


if __name__ == "__main__":
    main()
