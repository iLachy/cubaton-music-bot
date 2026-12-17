#!/usr/bin/env python3
"""Publish one Rich Message without audio to the fixed private test channel."""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from telegram_rich_message import build_rich_message
from scripts.publish_private_replacement_tests import _song_data
from scripts.test_rich_message_private_channel import (
    TEST_CHAT_ID, _download_asset, _get_deezer_track, _validate_private_destination,
)

MAX_ASSET_BYTES = 20 * 1024 * 1024
TELEGRAM_API = "https://api.telegram.org"


def _write_registry(song_key: str, song: dict, message_id: int | None, rich_message: dict | None) -> None:
    now = datetime.now(timezone.utc).isoformat()
    record = {
        "song_data": song,
        "cover": {"status": "sent" if message_id else "pending", "message_id": message_id, "sent_at": now if message_id else None},
        "preview": {"status": "not_available", "message_id": None, "sent_at": None},
        "rich_message": rich_message,
        "private_test_only": True,
        "chat_id": int(TEST_CHAT_ID),
    }
    state = {
        "version": 1,
        "channel": {"id": int(TEST_CHAT_ID), "kind": "private_test"},
        "songs": {song_key: record},
        "created_at": now,
    }
    output = ROOT / "artifacts" / "private_test_messages.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(output)


def main() -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    track_id = os.environ.get("RICH_DEEZER_TRACK_ID", "").strip()
    if not token or not re.fullmatch(r"\d{1,12}", track_id):
        raise RuntimeError("Falta el token o el Deezer Track ID no es válido.")
    if os.environ.get("CONFIRM_PRIVATE_TEST", "").lower() != "true":
        raise RuntimeError("Falta confirmación explícita de publicación privada.")
    if os.environ.get("CONFIRM_OWNERSHIP_OR_DISTRIBUTION_RIGHTS", "").lower() != "true":
        raise RuntimeError("Falta confirmación de derechos o autorización.")

    destination = _validate_private_destination(token)
    if str(destination.get("id")) != TEST_CHAT_ID:
        raise RuntimeError("Bloqueado: el destino no es el canal privado permitido.")

    track = _get_deezer_track(track_id)
    if str(track.get("id")) != track_id:
        raise RuntimeError("Deezer no devolvió exactamente el ID solicitado.")
    song = _song_data(track)
    album = track.get("album") or {}
    cover_url = album.get("cover_xl") or album.get("cover_big") or album.get("cover")
    if not cover_url:
        raise RuntimeError("La canción no ofrece portada.")
    cover, mime = _download_asset(cover_url, "portada")
    if len(cover) > MAX_ASSET_BYTES or mime not in {"image/jpeg", "image/png"}:
        raise RuntimeError("La portada no es JPEG/PNG válida o supera 20 MiB.")

    rich = build_rich_message(song, None)
    if any(isinstance(block, dict) and block.get("type") == "audio" for block in rich.get("blocks", [])):
        raise RuntimeError("La publicación de prueba contiene un bloque de audio inesperado.")

    key = f"private-rich-no-preview-{track_id}"
    # Persist a pending record before the Telegram side effect. If the request
    # times out after Telegram accepted it, the artifact still documents the
    # attempted publication without authorizing an edit.
    _write_registry(key, song, None, None)

    filename = "cover.jpg" if mime == "image/jpeg" else "cover.png"
    stream = BytesIO(cover)
    try:
        response = requests.post(
            f"{TELEGRAM_API}/bot{token}/sendRichMessage",
            data={"chat_id": TEST_CHAT_ID, "rich_message": json.dumps(rich, ensure_ascii=False)},
            files={"cover": (filename, stream, mime)},
            timeout=60,
        )
    finally:
        stream.close()
    response.raise_for_status()
    payload = response.json()
    result = payload.get("result") if isinstance(payload, dict) and payload.get("ok") is True else None
    if not isinstance(result, dict) or not isinstance(result.get("message_id"), int):
        raise RuntimeError(f"Telegram no confirmó la publicación: {str(payload)[:1000]}")
    returned = result.get("rich_message")
    # Record the confirmed Telegram message_id immediately, even if Telegram's
    # returned Rich Message shape is incomplete. Such a record remains
    # non-editable until a valid layout is persisted below.
    _write_registry(key, song, result["message_id"], returned if isinstance(returned, dict) else None)
    if not isinstance(returned, dict) or not isinstance(returned.get("blocks"), list):
        raise RuntimeError("Telegram no devolvió la estructura Rich Message; el mensaje quedó registrado sin autorización de edición.")
    if any(isinstance(block, dict) and block.get("type") == "audio" for block in returned["blocks"]):
        raise RuntimeError("Telegram devolvió un bloque de audio inesperado; el mensaje quedó registrado sin autorización de edición.")

    _write_registry(key, song, result["message_id"], returned)
    print(f"Canal privado validado: {destination.get('title', '(sin título)')}")
    print(f"Rich Message SIN preview: {song['titulo']} — {song['artistas']}; message_id={result['message_id']}")
    print("Registro privado aislado guardado con preview.status=not_available.")


if __name__ == "__main__":
    main()
