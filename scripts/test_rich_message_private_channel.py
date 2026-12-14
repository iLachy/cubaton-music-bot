#!/usr/bin/env python3
"""Prueba manual y aislada de Telegram sendRichMessage en un canal privado.

No importa el bot, no toca el estado de publicación y tiene el chat de destino
fijado en código. Solo envía después de validar el canal, permisos y recursos.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from io import BytesIO
from urllib.parse import urlparse

import requests

# When invoked as `python scripts/...`, Python puts scripts/ (not the
# repository root) first on sys.path. The resolver lives at the repository root.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from release_link_resolver import resolver_enlace_ytmusic

TEST_CHAT_ID = "-1003715166953"
PRODUCTION_CHAT = "@Cubaton_Music"
DEEZER_API = "https://api.deezer.com"
TELEGRAM_API = "https://api.telegram.org"
TIMEOUT = 30


def _deezer_error(payload: object) -> str | None:
    """Return a useful provider error without assuming Deezer's error shape."""
    if not isinstance(payload, dict):
        return "respuesta JSON inesperada"
    error = payload.get("error")
    if not error:
        return None
    if isinstance(error, dict):
        message = error.get("message") or error.get("type") or error.get("code")
        return str(message or "error de API sin descripción")
    return str(error)


def _decode_deezer_jsonp(body: str, callback: str) -> dict:
    """Decode Deezer's JSONP response without evaluating provider JavaScript."""
    pattern = rf"\s*{re.escape(callback)}\((.*)\)\s*;?\s*"
    match = re.fullmatch(pattern, body or "", flags=re.DOTALL)
    if not match:
        raise RuntimeError("Deezer no devolvió un JSONP válido.")
    try:
        payload = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise RuntimeError("Deezer devolvió un JSONP con datos inválidos.") from exc
    error = _deezer_error(payload)
    if error:
        raise RuntimeError(f"Deezer rechazó la consulta JSONP: {error}.")
    return payload


def _get_deezer_track(track_id: str) -> dict:
    """Fetch track metadata, retrying JSONP for HTTP and API-level errors."""
    url = f"{DEEZER_API}/track/{track_id}"
    headers = {"User-Agent": "Mozilla/5.0 (compatible; CubatonMusicBotTest/1.0)"}
    first_error = None

    try:
        response = requests.get(url, headers=headers, timeout=TIMEOUT)
        if response.status_code != 403:
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError:
                first_error = "la respuesta principal no contiene JSON válido"
            else:
                first_error = _deezer_error(payload)
                if first_error is None and isinstance(payload, dict) and payload.get("id") is not None:
                    return payload
                if first_error is None:
                    first_error = "la respuesta JSON no contiene metadatos de una canción"
        else:
            first_error = "HTTP 403 Forbidden"
    except requests.RequestException as exc:
        first_error = f"fallo HTTP en consulta principal: {exc}"

    callback = "deezerCallback"
    try:
        fallback = requests.get(
            url,
            params={"output": "jsonp", "callback": callback},
            headers={
                "Accept": "application/javascript, text/javascript, */*;q=0.1",
                **headers,
            },
            timeout=TIMEOUT,
        )
        fallback.raise_for_status()
        return _decode_deezer_jsonp(fallback.text, callback)
    except (requests.RequestException, RuntimeError) as exc:
        raise RuntimeError(
            "No se pudieron obtener metadatos de Deezer. "
            f"Consulta JSON: {first_error}. Consulta JSONP: {exc}"
        ) from exc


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


def _format_duration(seconds: int) -> str:
    """Format the full Deezer track duration as M:SS or H:MM:SS."""
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds <= 0:
        raise RuntimeError("Deezer no devolvió una duración completa válida.")
    minutes, remaining_seconds = divmod(seconds, 60)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{remaining_seconds:02d}"
    return f"{minutes}:{remaining_seconds:02d}"


def resolve_required_youtube_music_button(track: dict) -> tuple[str, float]:
    """Resolve a confident YTM match; never fall back to Deezer in this test."""
    artist = (track.get("artist") or {}).get("name")
    contributors = track.get("contributors") or []
    artists = []
    for name in [artist, *(item.get("name") for item in contributors if isinstance(item, dict))]:
        value = str(name or "").strip()
        if value and value.casefold() not in {item.casefold() for item in artists}:
            artists.append(value)

    deezer_track = {
        "fuente": "deezer",
        "titulo": str(track.get("title") or "").strip(),
        "artistas": artists,
        "isrc": track.get("isrc"),
        "duracion_segundos": track.get("duration"),
        "deezer_url": track.get("link") or f"https://www.deezer.com/track/{track.get('id')}",
    }
    resolved = resolver_enlace_ytmusic(deezer_track)
    if resolved.get("resolucion_ytmusic") != "coincidencia" or not resolved.get("youtube_url"):
        status = str(resolved.get("resolucion_ytmusic") or "sin_estado")
        diagnostic = resolved.get("diagnostico_ytmusic") or {}
        lines = [
            "No se publicó: YouTube Music no devolvió una coincidencia fiable.",
            f"Estado: {status}.",
            f"Deezer: {deezer_track['titulo']} — {', '.join(artists)}.",
            f"ISRC: {deezer_track.get('isrc') or 'no disponible'}; "
            f"duración: {deezer_track.get('duracion_segundos') or 'no disponible'} s.",
            "No se usará un botón Deezer en esta prueba.",
        ]
        if diagnostic:
            lines.append("Diagnóstico YTM:")
            lines.append(
                "  Búsqueda: "
                f"{diagnostic.get('titulo_buscado') or deezer_track['titulo']} — "
                f"{', '.join(diagnostic.get('artistas_buscados') or artists)}."
            )
            lines.append(
                f"  Mejor puntuación: {diagnostic.get('mejor_puntuacion')}; "
                f"umbral: {diagnostic.get('umbral') or 'no informado'}."
            )
            if diagnostic.get("version_reason"):
                lines.append(f"  Versiones: {diagnostic['version_reason']}")
            for index, candidate in enumerate(diagnostic.get("candidatos") or [], start=1):
                lines.append(
                    f"  Candidato {index}: {candidate.get('titulo') or '(sin título)'} — "
                    f"{', '.join(candidate.get('artistas') or []) or '(sin artistas)'}; "
                    f"duración={candidate.get('duracion_segundos')}; "
                    f"score={candidate.get('score')}; "
                    f"título={candidate.get('title_score')}; "
                    f"artista={candidate.get('artist_score')}; "
                    f"duración_score={candidate.get('duration_score')}; "
                    f"disponible={candidate.get('disponible')}; "
                    f"versión_compatible={candidate.get('version_compatible')}."
                )
            for error in diagnostic.get("errores_busqueda") or []:
                if isinstance(error, dict):
                    lines.append(
                        f"  Error de búsqueda [{error.get('query', 'consulta')}]: "
                        f"{error.get('error', 'error sin detalle')}"
                    )
        raise RuntimeError("\\n".join(lines))
    return str(resolved["youtube_url"]), float(resolved.get("puntuacion_ytmusic") or 0.0)


def build_rich_message(
    track: dict,
    track_duration: int,
    audio_duration: int,
    button_provider: str = "deezer",
    button_url: str | None = None,
) -> dict:
    """Compose Version B: original cover, pull quote, editorial metadata and native audio."""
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
        {"type": "divider"},
        {
            "type": "heading",
            "size": 3,
            "text": [{"type": "bold", "text": f"🎤 {artist}"}],
        },
    ]
    if album_title:
        blocks.append({
            "type": "paragraph",
            "text": f"💿 {album_title}",
        })

    # The editorial table shows the full song duration from Deezer. The
    # native Telegram audio block below represents only the ~30s preview.
    duration_text = f"⏳️ {_format_duration(track_duration)}"
    if release_date:
        details_block = {
            "type": "table",
            "is_bordered": False,
            "is_striped": False,
            "cells": [[
                {
                    "text": [
                        {"type": "superscript", "text": {"type": "subscript", "text": "DURACIÓN"}},
                        "\n⏳️ ",
                        _format_duration(track_duration),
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
            "caption": {
                "text": {
                    "type": "subscript",
                    "text": {"type": "superscript", "text": "Preview oficial"},
                },
            },
        },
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
    track = _get_deezer_track(track_id)
    if str(track.get("id")) != track_id:
        raise RuntimeError("Deezer no devolvió exactamente el ID solicitado.")
    album = track.get("album") or {}
    ytm_url, ytm_score = resolve_required_youtube_music_button(track)
    cover_url = album.get("cover_xl") or album.get("cover_big") or album.get("cover")
    preview_url = track.get("preview")
    if not cover_url or not preview_url:
        raise RuntimeError("El lanzamiento no ofrece portada y preview de audio.")

    cover_bytes, _ = _download_asset(cover_url, "portada")
    audio_bytes, _ = _download_asset(preview_url, "audio")
    from mutagen.mp3 import MP3

    audio = MP3(BytesIO(audio_bytes))
    duration = int(round(float(audio.info.length)))
    if not 28 <= duration <= 32:
        raise RuntimeError(f"El preview dura {duration}s; se esperaba un clip cercano a 30s.")

    track_duration = track.get("duration")
    if isinstance(track_duration, bool) or not isinstance(track_duration, int) or track_duration <= 0:
        raise RuntimeError("Deezer no devolvió una duración completa válida.")

    rich_message = build_rich_message(
        track,
        track_duration,
        duration,
        button_provider="youtube_music",
        button_url=ytm_url,
    )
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
    print(f"YouTube Music: {ytm_url} (coincidencia: {ytm_score:.2f})")
    print(f"Duración de la canción: {_format_duration(track_duration)}")
    print(f"Preview: {duration}s; {len(audio_bytes)} bytes")
    print(f"Portada: {len(cover_bytes)} bytes")
    print(f"Telegram message_id: {result.get('message_id')}")


if __name__ == "__main__":
    main()
