"""Publicación editorial Version B mediante un único Telegram Rich Message."""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from io import BytesIO
from urllib.parse import urlparse

import requests


CHANNEL_URL = "https://t.me/Cubaton_Music"


def _format_duration(value: object) -> str:
    if isinstance(value, bool):
        raise ValueError("La duración del lanzamiento no es válida.")
    text = str(value or "").strip()
    if not re.fullmatch(r"\d+", text) or int(text) <= 0:
        raise ValueError("El lanzamiento no tiene una duración válida.")
    minutes, seconds = divmod(int(text), 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def _format_date(value: object) -> str | None:
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    return f"{parsed.day}/{parsed.month}/{parsed.year}"


def _https_url(value: object, hosts: set[str]) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    parsed = urlparse(value.strip())
    host = (parsed.hostname or "").casefold()
    if parsed.scheme != "https" or not any(
        host == allowed or host.endswith("." + allowed) for allowed in hosts
    ):
        return None
    return value.strip()


def _platform_buttons(cancion: dict) -> list[dict]:
    """Devuelve solo enlaces directos válidos, en el orden editorial acordado."""
    buttons = []

    deezer_candidates = (cancion.get("deezer_url"), cancion.get("boton_url"))
    deezer_url = None
    for candidate in deezer_candidates:
        url = _https_url(candidate, {"deezer.com"})
        if url and re.fullmatch(r"/(?:track|album)/\d+", urlparse(url).path):
            deezer_url = url
            break
    if not deezer_url:
        match = re.fullmatch(r"deezer:(\d+)", str(cancion.get("id") or ""))
        if match:
            deezer_url = f"https://www.deezer.com/track/{match.group(1)}"
    if deezer_url:
        buttons.append({"text": "Deezer", "style": "primary", "url": deezer_url})

    ytm_candidates = (cancion.get("youtube_url"), cancion.get("boton_url"))
    for candidate in ytm_candidates:
        url = _https_url(candidate, {"music.youtube.com", "youtube.com"})
        parsed = urlparse(url) if url else None
        if (
            url
            and parsed.path == "/watch"
            and parsed.hostname in {"music.youtube.com", "youtube.com", "www.youtube.com"}
            and parsed.query
        ):
            buttons.append({"text": "YT Music", "style": "danger", "url": url})
            break

    spotify_candidates = (cancion.get("spotify_url"), cancion.get("spotify_track_url"))
    for candidate in spotify_candidates:
        url = _https_url(candidate, {"open.spotify.com"})
        parsed = urlparse(url) if url else None
        if url and re.fullmatch(r"/(?:intl-[a-z]{2}/)?track/[A-Za-z0-9]+/?", parsed.path):
            buttons.append({"text": "Spotify", "style": "success", "url": url})
            break

    return buttons


def build_rich_message(cancion: dict, preview: dict | None = None) -> dict:
    """Construye el diseño B actualizado; omite previews y plataformas no disponibles."""
    title = str(cancion.get("titulo") or "").strip()
    artists = str(cancion.get("artistas") or "").strip()
    album = str(cancion.get("nombre_publicacion") or "").strip()
    if not title or not artists or not album:
        raise ValueError("Faltan título, artistas o nombre del lanzamiento.")

    duration = _format_duration(cancion.get("duracion_segundos"))
    release_date = _format_date(cancion.get("fecha_lanzamiento_deezer"))

    blocks = [
        {"type": "photo", "photo": {"type": "photo", "media": "attach://cover"}},
        {"type": "pullquote", "text": ["🎵 ", {"type": "italic", "text": title}]},
        {"type": "divider"},
        {"type": "heading", "size": 3, "text": f"🎤 {artists}"},
        {"type": "paragraph", "text": ["📀 ", {"type": "italic", "text": album}]},
    ]

    if release_date:
        blocks.append({
            "type": "table",
            "is_bordered": False,
            "is_striped": False,
            "cells": [[
                {
                    "text": [
                        {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}},
                        "\n⏳️ ",
                        duration,
                    ],
                    "align": "center",
                    "valign": "middle",
                },
                {
                    "text": [
                        {"type": "superscript", "text": {"type": "subscript", "text": "LANZAMIENTO"}},
                        "\n📆 ",
                        release_date,
                    ],
                    "align": "center",
                    "valign": "middle",
                },
            ]],
        })
    else:
        blocks.append({"type": "paragraph", "text": f"⏳ {duration}"})

    blocks.append({"type": "divider"})

    if preview is not None:
        audio_bytes = preview.get("bytes")
        if not isinstance(audio_bytes, bytes) or not audio_bytes:
            raise ValueError("El preview no contiene bytes de audio válidos.")
        blocks.append({
            "type": "audio",
            "audio": {
                "type": "audio",
                "media": "attach://audio",
                "title": title,
                "performer": artists,
                "duration": 30,
            },
            "caption": {
                "text": {
                    "type": "subscript",
                    "text": {"type": "superscript", "text": "Preview oficial"},
                },
            },
        })

    platform_buttons = _platform_buttons(cancion)
    if platform_buttons:
        blocks.append({"type": "buttons", "align": "center", "buttons": platform_buttons})

    blocks.extend([
        {"type": "divider"},
        {
            "type": "buttons",
            "align": "center",
            "buttons": [{"text": "Cubaton Music", "url": CHANNEL_URL}],
        },
    ])
    return {"blocks": blocks}


def _download_cover(url: object) -> tuple[bytes, str, str]:
    parsed = urlparse(str(url or ""))
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("No existe una URL HTTPS válida para la portada.")
    response = requests.get(str(url), timeout=30)
    response.raise_for_status()
    content = response.content or b""
    if content.startswith(b"\xff\xd8\xff"):
        return content, "image/jpeg", "cover.jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return content, "image/png", "cover.png"
    raise ValueError("La portada no es una imagen JPEG o PNG válida.")


def send_rich_message(
    cancion: dict,
    preview: dict | None,
    publication_state,
    song_key: str,
    telegram_api: str,
    chat_id: str,
) -> tuple[bool, int | None, str | None]:
    """Descarga recursos y envía un único mensaje, registrando ambos pasos."""
    try:
        cover_bytes, cover_mime, cover_name = _download_cover(cancion.get("portada_url"))
        rich_message = build_rich_message(cancion, preview)
    except Exception as error:
        return False, None, str(error)

    has_preview = preview is not None
    publication_state.mark_rich_message_sending(song_key, has_preview=has_preview)

    def build_files():
        payload_files = {
            "cover": (cover_name, BytesIO(cover_bytes), cover_mime),
        }
        if has_preview:
            payload_files["audio"] = (
                f"{cancion.get('id') or 'preview'}.{preview.get('extension') or 'm4a'}",
                BytesIO(preview["bytes"]),
                preview.get("mime") or "audio/mp4",
            )
        return payload_files

    try:
        response = None
        for attempt in range(2):
            files = build_files()
            try:
                response = requests.post(
                    f"{telegram_api}/sendRichMessage",
                    data={
                        "chat_id": chat_id,
                        "rich_message": json.dumps(rich_message, ensure_ascii=False),
                    },
                    files=files,
                    timeout=60,
                )
            finally:
                for _, stream, _ in files.values():
                    stream.close()
            if response.status_code != 429 or attempt:
                break
            try:
                retry_after = int(
                    response.json().get("parameters", {}).get("retry_after", 5)
                )
            except Exception:
                retry_after = 5
            time.sleep(max(1, min(retry_after, 30)))

        if not response.ok:
            detail = response.text[:2000]
            publication_state.mark_rich_message_failed(
                song_key, detail, has_preview=has_preview,
                unknown=response.status_code >= 500,
            )
            return False, None, detail

        payload = response.json()
        if not payload.get("ok"):
            detail = str(payload)[:2000]
            publication_state.mark_rich_message_failed(
                song_key, detail, has_preview=has_preview
            )
            return False, None, detail

        message_id = int(payload.get("result", {}).get("message_id") or 0)
        if message_id <= 0:
            raise RuntimeError("Telegram no devolvió un message_id válido.")

        # Persist the exact structure submitted to Telegram. The Bot API may
        # return only message_id and omit result.rich_message; relying on that
        # optional response field leaves published messages impossible to edit.
        publication_state.mark_rich_message_sent(
            song_key,
            message_id,
            has_preview=has_preview,
            rich_message=rich_message,
        )
        mode = "con preview" if has_preview else "sin preview"
        print(f"Rich Message B enviado en un solo mensaje ({mode}).")
        return True, message_id, None
    except Exception as error:
        publication_state.mark_rich_message_failed(
            song_key, str(error), has_preview=has_preview, unknown=True
        )
        return False, None, str(error)
