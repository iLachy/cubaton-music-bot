#!/usr/bin/env python3
"""Prueba manual: resolver y enviar una pista completa al canal privado.

No importa el publicador de producción ni modifica archivos de estado.
La descarga y el envío requieren confirmación explícita de autorización.
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
from pathlib import Path

# Executing this file by path sets sys.path[0] to scripts/, not the repository root.
# Add the root explicitly so the existing top-level resolver modules are importable.
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

import requests

from release_link_resolver import resolver_enlace_ytmusic
from ytmusic_audio import AudioSourceAccessBlocked, descargar_audio_ytmusic

DEEZER_TRACK_ID_DEFAULT = "4292497112"
EXPECTED_ISRC = "PYC842613617"
TEST_CHAT_ID = "-1003715166953"
PRODUCTION_CHAT = "@Cubaton_Music"
DEEZER_API = "https://api.deezer.com"
TELEGRAM_API = "https://api.telegram.org"
TIMEOUT = 30


def _json_response(response: requests.Response, label: str) -> dict:
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise RuntimeError(f"{label}: respuesta JSON inválida.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"{label}: respuesta inesperada.")
    return payload


def _telegram(token: str, method: str, *, data=None, files=None, timeout=TIMEOUT) -> dict:
    response = requests.post(
        f"{TELEGRAM_API}/bot{token}/{method}",
        data=data,
        files=files,
        timeout=timeout,
    )
    payload = _json_response(response, f"Telegram {method}")
    if not payload.get("ok"):
        raise RuntimeError(
            f"Telegram rechazó {method}: {payload.get('description') or 'error sin descripción'}"
        )
    result = payload.get("result")
    if not isinstance(result, dict):
        raise RuntimeError(f"Telegram {method}: resultado inválido.")
    return result


def _load_deezer_track(track_id: str) -> dict:
    response = requests.get(f"{DEEZER_API}/track/{track_id}", timeout=TIMEOUT)
    payload = _json_response(response, "Deezer")
    if payload.get("error") or str(payload.get("id")) != track_id:
        raise RuntimeError(f"Deezer no confirmó la pista {track_id}: {payload.get('error')}")
    if str(payload.get("isrc") or "").upper() != EXPECTED_ISRC:
        raise RuntimeError(
            "El ISRC no coincide con la pista de prueba esperada; "
            "se cancela para evitar descargar una grabación distinta."
        )
    duration = payload.get("duration")
    if isinstance(duration, bool) or not isinstance(duration, int) or duration < 60:
        raise RuntimeError("Deezer no devolvió una duración completa válida.")
    return payload


def _resolve_youtube_music(track: dict) -> tuple[str, float]:
    primary_artist = (track.get("artist") or {}).get("name")
    contributors = track.get("contributors") or []
    artists = []
    for value in [primary_artist, *(item.get("name") for item in contributors if isinstance(item, dict))]:
        name = str(value or "").strip()
        if name and name.casefold() not in {artist.casefold() for artist in artists}:
            artists.append(name)

    source = {
        "fuente": "deezer",
        "titulo": str(track.get("title") or "").strip(),
        "artistas": artists,
        "isrc": track.get("isrc"),
        "duracion_segundos": track.get("duration"),
        "deezer_url": track.get("link"),
    }
    resolved = resolver_enlace_ytmusic(source)
    if resolved.get("resolucion_ytmusic") != "coincidencia" or not resolved.get("youtube_url"):
        diagnostic = resolved.get("diagnostico_ytmusic") or {}
        raise RuntimeError(
            "No se encontró una coincidencia YTM inequívoca. "
            f"Estado={resolved.get('resolucion_ytmusic')}; "
            f"mejor_puntuación={diagnostic.get('mejor_puntuacion')}; "
            f"candidatos={diagnostic.get('candidatos')}"
        )
    return str(resolved["youtube_url"]), float(resolved.get("puntuacion_ytmusic") or 0.0)


def _validate_private_channel(token: str) -> dict:
    bot = _telegram(token, "getMe")
    test_chat = _telegram(token, "getChat", data={"chat_id": TEST_CHAT_ID})
    production_chat = _telegram(token, "getChat", data={"chat_id": PRODUCTION_CHAT})
    if str(test_chat.get("id")) != TEST_CHAT_ID or test_chat.get("type") != "channel":
        raise RuntimeError("El destino no es el canal privado de pruebas esperado.")
    if str(test_chat.get("id")) == str(production_chat.get("id")):
        raise RuntimeError("Bloqueado: el destino coincide con el canal de producción.")
    membership = _telegram(
        token,
        "getChatMember",
        data={"chat_id": TEST_CHAT_ID, "user_id": bot["id"]},
    )
    if membership.get("status") not in {"administrator", "creator"}:
        raise RuntimeError("El bot no es administrador del canal privado.")
    if membership.get("status") == "administrator" and not membership.get("can_post_messages"):
        raise RuntimeError("El bot no tiene permiso para publicar en el canal privado.")
    return test_chat


def main() -> None:
    if os.environ.get("AUDIO_DISTRIBUTION_AUTHORIZED", "").strip().lower() != "true":
        raise RuntimeError(
            "Bloqueado: antes de descargar o enviar, confirma mediante el input "
            "del workflow que tienes autorización para descargar y distribuir esta grabación."
        )
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Falta el secreto TELEGRAM_BOT_TOKEN.")
    track_id = os.environ.get("DEEZER_TRACK_ID", DEEZER_TRACK_ID_DEFAULT).strip()
    if not re.fullmatch(r"\d{1,12}", track_id):
        raise RuntimeError("DEEZER_TRACK_ID debe ser numérico.")
    if track_id != DEEZER_TRACK_ID_DEFAULT:
        raise RuntimeError("Esta prueba está limitada a la pista objetivo aprobada.")

    destination = _validate_private_channel(token)
    track = _load_deezer_track(track_id)
    ytm_url, score = _resolve_youtube_music(track)

    with tempfile.TemporaryDirectory(prefix="cubaton-full-audio-") as temp_dir:
        try:
            audio = descargar_audio_ytmusic(ytm_url, Path(temp_dir))
        except AudioSourceAccessBlocked as error:
            raise SystemExit(str(error)) from error
        if audio["duration_seconds"] < 60:
            raise RuntimeError("El archivo parece un preview; se cancela el envío.")
        if audio["format"] != "mp3" or audio["filesize_bytes"] <= 0:
            raise RuntimeError("El archivo descargado no pasó la validación MP3.")
        title = str(track.get("title") or audio.get("title") or "").strip()
        artist = str((track.get("artist") or {}).get("name") or "").strip()
        with open(audio["path"], "rb") as audio_file:
            result = _telegram(
                token,
                "sendAudio",
                data={
                    "chat_id": TEST_CHAT_ID,
                    "title": title,
                    "performer": artist,
                    "duration": audio["duration_seconds"],
                    "caption": "Prueba privada · audio completo",
                },
                files={"audio": ("track.mp3", audio_file, "audio/mpeg")},
                timeout=180,
            )
        sent_audio = result.get("audio") or {}
        if int(sent_audio.get("duration") or 0) < 60:
            raise RuntimeError("Telegram no confirmó un audio completo en el mensaje enviado.")
        print("Prueba de audio completo enviada al canal privado.")
        print(f"Destino: {destination.get('title') or TEST_CHAT_ID}")
        print(f"Canción: {title} — {artist}")
        print(f"ISRC: {track.get('isrc')}")
        print(f"YouTube Music: {ytm_url} (score={score:.3f})")
        print(f"Duración: {audio['duration_seconds']} s")
        print(f"Tamaño: {audio['filesize_bytes']} bytes")
        print(f"Telegram message_id: {result.get('message_id')}")


if __name__ == "__main__":
    main()
