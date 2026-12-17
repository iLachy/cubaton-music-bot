"""Manual, private Telegram intake for identifying submitted MP3s.

The receiver is deliberately read-only with respect to channel publications:
it never edits, forwards, republishes, or persists submitted audio. It runs
only when explicitly started from the private-audio-receiver workflow.
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from mutagen import MutagenError
from mutagen.mp3 import MP3

from full_track_intake import match_submitted_audio


MAX_AUDIO_BYTES = 20 * 1024 * 1024
POLL_TIMEOUT_SECONDS = 15
REQUEST_TIMEOUT_SECONDS = 25
DEFAULT_STATE_PATH = Path("state/telegram_messages.json")


class TelegramAPIError(RuntimeError):
    """Telegram Bot API returned an unsuccessful response."""


def _api_call(
    session: requests.Session,
    token: str,
    method: str,
    *,
    payload: dict[str, Any] | None = None,
) -> Any:
    response = session.post(
        f"https://api.telegram.org/bot{token}/{method}",
        json=payload or {},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or body.get("ok") is not True:
        description = (
            body.get("description", "respuesta no válida")
            if isinstance(body, dict)
            else "respuesta no válida"
        )
        raise TelegramAPIError(f"{method}: {description}")
    return body.get("result")


def _get_updates(
    session: requests.Session,
    token: str,
    offset: int | None,
) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {
        "timeout": POLL_TIMEOUT_SECONDS,
        "allowed_updates": ["message"],
    }
    if offset is not None:
        payload["offset"] = offset
    result = _api_call(session, token, "getUpdates", payload=payload)
    return result if isinstance(result, list) else []


def _send_text(
    session: requests.Session,
    token: str,
    chat_id: int,
    text: str,
) -> None:
    _api_call(
        session,
        token,
        "sendMessage",
        payload={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
    )


def _authorized_private_message(
    message: dict[str, Any],
    allowed_user_id: int,
) -> bool:
    chat = message.get("chat")
    sender = message.get("from")
    return (
        isinstance(chat, dict)
        and chat.get("type") == "private"
        and isinstance(sender, dict)
        and sender.get("is_bot") is not True
        and sender.get("id") == allowed_user_id
        and chat.get("id") == allowed_user_id
    )


def _mp3_attachment(message: dict[str, Any]) -> dict[str, Any] | None:
    audio = message.get("audio")
    if isinstance(audio, dict):
        filename = str(audio.get("file_name") or "")
        mime_type = str(audio.get("mime_type") or "").lower()
        if filename.lower().endswith(".mp3") or mime_type in {
            "audio/mpeg",
            "audio/mp3",
        }:
            return audio

    document = message.get("document")
    if isinstance(document, dict):
        filename = str(document.get("file_name") or "")
        mime_type = str(document.get("mime_type") or "").lower()
        if filename.lower().endswith(".mp3") or mime_type in {
            "audio/mpeg",
            "audio/mp3",
        }:
            return document
    return None


def _id3_text(tags: Any, key: str) -> str | None:
    if tags is None:
        return None
    value = tags.get(key)
    if value is None:
        return None
    raw = getattr(value, "text", value)
    if isinstance(raw, (list, tuple)):
        raw = ", ".join(str(item) for item in raw if str(item).strip())
    text = str(raw).strip()
    return text or None


def extract_mp3_metadata(
    path: str | Path,
    *,
    telegram_audio: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read ID3 metadata and duration without retaining the submitted file."""
    audio = MP3(path)
    tags = audio.tags
    telegram_audio = telegram_audio or {}

    title = (
        _id3_text(tags, "TIT2")
        or str(telegram_audio.get("title") or "").strip()
    )
    artist = (
        _id3_text(tags, "TPE1")
        or str(telegram_audio.get("performer") or "").strip()
    )
    isrc = _id3_text(tags, "TSRC")
    duration = int(round(float(audio.info.length)))

    result: dict[str, Any] = {
        "title": title,
        "artist": artist,
        "duration_seconds": duration,
    }
    if isrc:
        result["isrc"] = isrc
    return result


def _load_publication_records(path: str | Path) -> list[tuple[str, dict[str, Any]]]:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"No se pudo leer el estado de publicaciones: {error}") from error

    if (
        not isinstance(state, dict)
        or state.get("version", 1) != 1
        or not isinstance(state.get("songs"), dict)
    ):
        raise RuntimeError("El estado de publicaciones no tiene el formato esperado.")
    return [
        (song_key, record)
        for song_key, record in state["songs"].items()
        if isinstance(record, dict)
    ]


def _download_mp3(
    session: requests.Session,
    token: str,
    file_id: str,
    declared_size: Any,
) -> Path:
    if isinstance(declared_size, int) and (
        declared_size <= 0 or declared_size > MAX_AUDIO_BYTES
    ):
        raise ValueError("El MP3 debe pesar entre 1 byte y 20 MiB.")

    file_info = _api_call(
        session,
        token,
        "getFile",
        payload={"file_id": file_id},
    )
    if not isinstance(file_info, dict):
        raise TelegramAPIError("Telegram no devolvió información del archivo.")
    file_path = file_info.get("file_path")
    file_size = file_info.get("file_size", declared_size)
    if not isinstance(file_path, str) or not file_path:
        raise TelegramAPIError("Telegram no devolvió la ruta del archivo.")
    if isinstance(file_size, int) and (
        file_size <= 0 or file_size > MAX_AUDIO_BYTES
    ):
        raise ValueError("El MP3 debe pesar como máximo 20 MiB.")

    url = f"https://api.telegram.org/file/bot{token}/{quote(file_path, safe='/')}"
    with session.get(url, stream=True, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        response.raise_for_status()
        handle = tempfile.NamedTemporaryFile(prefix="cubaton-intake-", suffix=".mp3", delete=False)
        path = Path(handle.name)
        total = 0
        try:
            with handle:
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > MAX_AUDIO_BYTES:
                        raise ValueError("El MP3 supera el límite de 20 MiB.")
                    handle.write(chunk)
            if total < 1024:
                raise ValueError("El archivo recibido está vacío o es demasiado pequeño.")
            return path
        except Exception:
            path.unlink(missing_ok=True)
            raise


def format_match_reply(result: dict[str, Any]) -> str:
    status = result.get("status")
    if status == "matched":
        match = result["match"]
        return (
            "Audio recibido y analizado.\n"
            "Coincidencia única encontrada:\n"
            f"{match['title']} — {match['artists']}\n"
            f"Duración registrada: {match['duration_seconds']} s\n"
            f"ID de publicación: {match['message_id']}\n\n"
            "Esta prueba solo identificó la publicación. No se modificó el canal "
            "ni se sustituyó el preview."
        )
    if status == "ambiguous":
        candidates = result.get("matches", [])
        details = "\n".join(
            f"• {item.get('title')} — {item.get('artists')} "
            f"(mensaje {item.get('message_id')})"
            for item in candidates[:5]
        )
        return (
            "Encontré más de una publicación compatible. No elegiré ninguna "
            "automáticamente.\n" + details
        )
    if status == "insufficient_metadata":
        return (
            "Recibí el MP3, pero no contiene suficientes metadatos para identificar "
            "la canción. Comprueba que tenga título, artista y duración."
        )
    if status == "no_match":
        return (
            "No encontré una publicación con título, artista y duración compatibles. "
            "No se modificó ningún mensaje."
        )
    return "No pude analizar el MP3 de forma segura. No se modificó ningún mensaje."


def process_update(
    update: dict[str, Any],
    *,
    session: requests.Session,
    token: str,
    allowed_user_id: int,
    publication_records: list[tuple[str, dict[str, Any]]],
) -> None:
    message = update.get("message")
    if not isinstance(message, dict) or not _authorized_private_message(
        message, allowed_user_id
    ):
        return

    chat_id = message["chat"]["id"]
    attachment = _mp3_attachment(message)
    if attachment is None:
        if str(message.get("text") or "").startswith("/start"):
            _send_text(
                session,
                token,
                chat_id,
                "Receptor privado activo. Envíame un archivo MP3 como audio o documento. "
                "Por ahora solo comprobaré sus metadatos y localizaré la publicación; "
                "no editaré ni reenviaré audio.",
            )
        return

    file_id = attachment.get("file_id")
    if not isinstance(file_id, str) or not file_id:
        _send_text(session, token, chat_id, "No pude identificar el archivo recibido.")
        return

    temporary_path: Path | None = None
    try:
        temporary_path = _download_mp3(
            session,
            token,
            file_id,
            attachment.get("file_size"),
        )
        metadata = extract_mp3_metadata(
            temporary_path,
            telegram_audio=attachment,
        )
        result = match_submitted_audio(metadata, publication_records)
        _send_text(session, token, chat_id, format_match_reply(result))
    except (
        requests.RequestException,
        TelegramAPIError,
        MutagenError,
        ValueError,
        OSError,
        RuntimeError,
    ) as error:
        _send_text(
            session,
            token,
            chat_id,
            f"No pude procesar el MP3: {str(error)[:500]}",
        )
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def run_receiver(
    *,
    token: str,
    allowed_user_id: int,
    duration_minutes: int,
    state_path: str | Path = DEFAULT_STATE_PATH,
) -> None:
    if not token:
        raise RuntimeError("Falta TELEGRAM_BOT_TOKEN.")
    if allowed_user_id <= 0:
        raise RuntimeError("TELEGRAM_PRIVATE_INTAKE_USER_ID debe ser un ID numérico positivo.")
    if not 1 <= duration_minutes <= 30:
        raise ValueError("duration_minutes debe estar entre 1 y 30.")

    publication_records = _load_publication_records(state_path)
    deadline = time.monotonic() + duration_minutes * 60
    offset: int | None = None

    with requests.Session() as session:
        webhook = _api_call(session, token, "getWebhookInfo")
        if isinstance(webhook, dict) and webhook.get("url"):
            raise RuntimeError(
                "El bot tiene un webhook configurado. No se modificó: getUpdates "
                "no puede utilizarse mientras el webhook esté activo."
            )

        print(
            f"Receptor privado iniciado durante {duration_minutes} minuto(s). "
            f"Registros de publicaciones cargados: {len(publication_records)}."
        )
        while time.monotonic() < deadline:
            try:
                updates = _get_updates(session, token, offset)
            except (requests.RequestException, TelegramAPIError) as error:
                print(f"Error temporal consultando Telegram: {error}")
                time.sleep(3)
                continue

            for update in updates:
                if not isinstance(update, dict):
                    continue
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = update_id + 1
                try:
                    process_update(
                        update,
                        session=session,
                        token=token,
                        allowed_user_id=allowed_user_id,
                        publication_records=publication_records,
                    )
                except (requests.RequestException, TelegramAPIError) as error:
                    print(f"No se pudo responder a una actualización: {error}")

        print("Receptor privado detenido. No se modificó el estado ni el canal.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--duration-minutes", type=int, default=10)
    parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    args = parser.parse_args()

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    allowed_user_raw = os.environ.get("TELEGRAM_PRIVATE_INTAKE_USER_ID", "")
    try:
        allowed_user_id = int(allowed_user_raw)
    except ValueError as error:
        raise SystemExit(
            "Configura el secreto TELEGRAM_PRIVATE_INTAKE_USER_ID con tu ID numérico de Telegram."
        ) from error

    run_receiver(
        token=token,
        allowed_user_id=allowed_user_id,
        duration_minutes=args.duration_minutes,
        state_path=args.state,
    )


if __name__ == "__main__":
    main()
