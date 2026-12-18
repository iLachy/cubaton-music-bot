"""Manual private Telegram intake that replaces only registered private-test previews."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from mutagen import MutagenError
from mutagen.mp3 import MP3

from full_track_intake import match_submitted_audio
from telegram_audio_replacement import (
    AudioReplacementError,
    build_legacy_edit_request,
    build_rich_edit_request,
    detect_publication_format,
)

PRIVATE_TEST_CHAT_ID = -1003715166953
PRODUCTION_CHAT = "@Cubaton_Music"
MAX_AUDIO_BYTES = 20 * 1024 * 1024
POLL_TIMEOUT_SECONDS = 15
REQUEST_TIMEOUT_SECONDS = 25
EDIT_TIMEOUT_SECONDS = 120
DEFAULT_STATE_PATH = Path("artifacts/private_test_messages.json")


class TelegramAPIError(RuntimeError):
    """Telegram Bot API returned an unsuccessful response."""


def _response_body(response: requests.Response, method: str) -> dict[str, Any]:
    """Read Telegram's JSON error description without exposing tokenized request URLs."""
    try:
        body = response.json()
    except ValueError as error:
        if not response.ok:
            raise TelegramAPIError(
                f"{method}: Telegram respondió HTTP {response.status_code} sin descripción JSON."
            ) from error
        raise TelegramAPIError(f"{method}: Telegram devolvió una respuesta JSON inválida.") from error

    if not isinstance(body, dict) or body.get("ok") is not True:
        description = (
            body.get("description", "respuesta no válida")
            if isinstance(body, dict)
            else "respuesta no válida"
        )
        raise TelegramAPIError(f"{method}: HTTP {response.status_code}: {description}")
    return body


def _safe_error_description(error: Exception) -> str:
    """Format request failures without ever including a bot-token URL."""
    if isinstance(error, requests.HTTPError):
        response = error.response
        if response is not None:
            try:
                body = response.json()
            except ValueError:
                body = None
            if isinstance(body, dict) and body.get("description"):
                return f"Telegram respondió HTTP {response.status_code}: {body['description']}"
            return f"Telegram respondió HTTP {response.status_code} sin una descripción legible."
        return "Telegram devolvió un error HTTP."
    if isinstance(error, requests.RequestException):
        return f"Error de conexión con Telegram ({type(error).__name__})."
    return str(error)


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
    body = _response_body(response, method)
    return body.get("result")


def _get_updates(session: requests.Session, token: str, offset: int | None) -> list[dict[str, Any]]:
    payload: dict[str, Any] = {"timeout": POLL_TIMEOUT_SECONDS, "allowed_updates": ["message"]}
    if offset is not None:
        payload["offset"] = offset
    result = _api_call(session, token, "getUpdates", payload=payload)
    return result if isinstance(result, list) else []


def _send_text(session: requests.Session, token: str, chat_id: int, text: str) -> None:
    _api_call(
        session, token, "sendMessage",
        payload={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
    )


def _authorized_private_message(message: dict[str, Any], allowed_user_id: int) -> bool:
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
    for key in ("audio", "document"):
        attachment = message.get(key)
        if not isinstance(attachment, dict):
            continue
        filename = str(attachment.get("file_name") or "").lower()
        mime_type = str(attachment.get("mime_type") or "").lower()
        if filename.endswith(".mp3") or mime_type in {"audio/mpeg", "audio/mp3"}:
            return attachment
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


def extract_mp3_metadata(path: str | Path, *, telegram_audio: dict[str, Any] | None = None) -> dict[str, Any]:
    """Parse the MP3 itself and derive duration; Telegram MIME is not trusted."""
    audio = MP3(path)
    tags = audio.tags
    telegram_audio = telegram_audio or {}
    title = _id3_text(tags, "TIT2") or str(telegram_audio.get("title") or "").strip()
    artist = _id3_text(tags, "TPE1") or str(telegram_audio.get("performer") or "").strip()
    isrc = _id3_text(tags, "TSRC")
    duration = int(round(float(audio.info.length)))
    result: dict[str, Any] = {"title": title, "artist": artist, "duration_seconds": duration}
    if isrc:
        result["isrc"] = isrc
    return result


def _load_publication_records(path: str | Path) -> list[tuple[str, dict[str, Any]]]:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, json.JSONDecodeError) as error:
        raise RuntimeError(f"No se pudo leer el registro privado de pruebas: {error}") from error

    channel = state.get("channel") if isinstance(state, dict) else None
    songs = state.get("songs") if isinstance(state, dict) else None
    if (
        not isinstance(state, dict)
        or state.get("version") != 1
        or not isinstance(channel, dict)
        or channel.get("kind") != "private_test"
        or channel.get("id") != PRIVATE_TEST_CHAT_ID
        or not isinstance(songs, dict)
        or not songs
    ):
        raise RuntimeError("El archivo no es un registro válido del canal privado de pruebas.")

    records = []
    for song_key, record in songs.items():
        if (
            not isinstance(record, dict)
            or record.get("private_test_only") is not True
            or record.get("chat_id") != PRIVATE_TEST_CHAT_ID
            or not isinstance(record.get("song_data"), dict)
        ):
            raise RuntimeError(f"Registro no autorizado o incompleto: {song_key}")
        records.append((song_key, record))
    return records


def _download_mp3(session: requests.Session, token: str, file_id: str, declared_size: Any) -> Path:
    if isinstance(declared_size, int) and (declared_size <= 0 or declared_size > MAX_AUDIO_BYTES):
        raise ValueError("El MP3 debe pesar entre 1 byte y 20 MiB.")
    file_info = _api_call(session, token, "getFile", payload={"file_id": file_id})
    if not isinstance(file_info, dict):
        raise TelegramAPIError("Telegram no devolvió información del archivo.")
    file_path = file_info.get("file_path")
    file_size = file_info.get("file_size", declared_size)
    if not isinstance(file_path, str) or not file_path:
        raise TelegramAPIError("Telegram no devolvió la ruta del archivo.")
    if isinstance(file_size, int) and (file_size <= 0 or file_size > MAX_AUDIO_BYTES):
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


def build_edit_request(
    record: dict[str, Any],
    *,
    audio_bytes: bytes,
    metadata: dict[str, Any],
    chat_id: int = PRIVATE_TEST_CHAT_ID,
) -> dict[str, Any]:
    """Build a replacement only for an explicitly allowlisted private-test record."""
    if chat_id != PRIVATE_TEST_CHAT_ID:
        raise AudioReplacementError("Destino bloqueado: solo se permite el canal privado de pruebas.")
    if record.get("private_test_only") is not True or record.get("chat_id") != PRIVATE_TEST_CHAT_ID:
        raise AudioReplacementError("El registro no pertenece al canal privado de pruebas.")
    song = record.get("song_data")
    if not isinstance(song, dict):
        raise AudioReplacementError("El registro no contiene metadatos de canción.")
    title = str(song.get("titulo") or "")
    artists = str(song.get("artistas") or "")
    duration = metadata.get("duration_seconds")
    publication_format = detect_publication_format(record)
    preview = record["preview"]
    # A Rich Message without a preview has only the cover message_id.
    # For Rich Messages with a preview, both IDs identify the same message;
    # legacy publications still target their separate preview message.
    message_id = (
        record["cover"]["message_id"]
        if publication_format == "rich" and preview.get("status") == "not_available"
        else preview["message_id"]
    )

    common = {
        "chat_id": PRIVATE_TEST_CHAT_ID,
        "message_id": message_id,
        "title": title,
        "artists": artists,
        "duration_seconds": duration,
        "audio_bytes": audio_bytes,
    }
    if publication_format == "legacy":
        return build_legacy_edit_request(**common)
    rich_message = record.get("rich_message")
    if not isinstance(rich_message, dict):
        raise AudioReplacementError("Falta la estructura Rich Message persistida; no se editará.")
    return build_rich_edit_request(**common, rich_message=rich_message)


def _edit_message(session: requests.Session, token: str, request: dict[str, Any]) -> dict[str, Any]:
    method = request.get("method")
    if method not in {"editMessageMedia", "editMessageText"}:
        raise AudioReplacementError("Método de edición no permitido.")
    files = {}
    streams = []
    try:
        for field, (filename, content, mime_type) in request["files"].items():
            stream = BytesIO(content)
            streams.append(stream)
            files[field] = (filename, stream, mime_type)
        response = session.post(
            f"https://api.telegram.org/bot{token}/{method}",
            data=request["data"],
            files=files,
            timeout=EDIT_TIMEOUT_SECONDS,
        )
    finally:
        for stream in streams:
            stream.close()
    body = _response_body(response, method)
    result = body.get("result")
    if not isinstance(result, dict):
        raise TelegramAPIError(f"{method}: Telegram no devolvió el mensaje editado.")
    return result


def _validate_private_destination(session: requests.Session, token: str) -> None:
    me = _api_call(session, token, "getMe")
    private_chat = _api_call(session, token, "getChat", payload={"chat_id": PRIVATE_TEST_CHAT_ID})
    production_chat = _api_call(session, token, "getChat", payload={"chat_id": PRODUCTION_CHAT})
    if (
        not isinstance(private_chat, dict)
        or private_chat.get("type") != "channel"
        or private_chat.get("id") != PRIVATE_TEST_CHAT_ID
    ):
        raise RuntimeError("El destino privado no coincide con el canal de pruebas autorizado.")
    if not isinstance(production_chat, dict) or production_chat.get("id") == PRIVATE_TEST_CHAT_ID:
        raise RuntimeError("No se pudo distinguir con seguridad el canal de producción.")
    membership = _api_call(
        session, token, "getChatMember",
        payload={"chat_id": PRIVATE_TEST_CHAT_ID, "user_id": me["id"]},
    )
    if not isinstance(membership, dict) or membership.get("status") not in {"administrator", "creator"}:
        raise RuntimeError("El bot no tiene permisos de administrador en el canal privado.")


def format_match_reply(result: dict[str, Any], *, edited: bool = False, publication_format: str | None = None) -> str:
    status = result.get("status")
    if status == "matched" and edited:
        match = result["match"]
        return (
            "Audio recibido y analizado.\n"
            "Coincidencia única confirmada:\n"
            f"{match['title']} — {match['artists']}\n"
            f"Duración: {match['duration_seconds']} s\n"
            f"Formato actualizado: {publication_format or 'desconocido'}\n"
            "El preview fue sustituido por el audio completo y el pie cambió a «Audio oficial»."
        )
    if status == "ambiguous":
        details = "\n".join(
            f"• {item.get('title')} — {item.get('artists')} (mensaje {item.get('message_id')})"
            for item in result.get("matches", [])[:5]
        )
        return "Encontré más de una publicación compatible. No editaré ninguna automáticamente.\n" + details
    if status == "insufficient_metadata":
        return "El MP3 no contiene suficientes metadatos para identificar la canción. No se modificó ningún mensaje."
    if status == "no_match":
        return "No encontré una publicación compatible en el registro privado. No se modificó ningún mensaje."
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
    if not isinstance(message, dict) or not _authorized_private_message(message, allowed_user_id):
        return
    intake_chat_id = message["chat"]["id"]
    attachment = _mp3_attachment(message)
    if attachment is None:
        if str(message.get("text") or "").startswith("/start"):
            _send_text(
                session, token, intake_chat_id,
                "Receptor privado activo. Envíame el MP3 completo de una de las dos canciones "
                "publicadas en el canal privado de pruebas. Solo se editarán esos mensajes.",
            )
        return
    file_id = attachment.get("file_id")
    if not isinstance(file_id, str) or not file_id:
        _send_text(session, token, intake_chat_id, "No pude identificar el archivo recibido.")
        return

    temporary_path: Path | None = None
    try:
        temporary_path = _download_mp3(session, token, file_id, attachment.get("file_size"))
        metadata = extract_mp3_metadata(temporary_path, telegram_audio=attachment)
        result = match_submitted_audio(metadata, publication_records)
        if result.get("status") != "matched":
            _send_text(session, token, intake_chat_id, format_match_reply(result))
            return

        match = result["match"]
        record_map = dict(publication_records)
        record = record_map.get(match.get("song_key"))
        if not isinstance(record, dict):
            raise AudioReplacementError("La coincidencia no apunta a un registro privado.")
        audio_bytes = temporary_path.read_bytes()
        if not audio_bytes.startswith(b"ID3") and not (
            len(audio_bytes) > 1 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0
        ):
            raise ValueError("El archivo no contiene una cabecera MP3 válida.")
        edit_request = build_edit_request(record, audio_bytes=audio_bytes, metadata=metadata)
        edited_message = _edit_message(session, token, edit_request)
        expected_message_id = edit_request["data"]["message_id"]
        edited_chat = edited_message.get("chat")
        if (
            edited_message.get("message_id") != expected_message_id
            or not isinstance(edited_chat, dict)
            or edited_chat.get("id") != PRIVATE_TEST_CHAT_ID
        ):
            raise TelegramAPIError("Telegram devolvió un mensaje editado distinto del destino privado esperado.")
        publication_format = detect_publication_format(record)
        _send_text(
            session, token, intake_chat_id,
            format_match_reply(result, edited=True, publication_format=publication_format),
        )
    except (
        requests.RequestException, TelegramAPIError, MutagenError,
        AudioReplacementError, ValueError, OSError, RuntimeError,
    ) as error:
        _send_text(
            session, token, intake_chat_id,
            f"No pude completar la sustitución: {_safe_error_description(error)[:500]}. "
            "Si Telegram llegó a aplicar el cambio, comprueba el mensaje antes de reintentar.",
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
        _validate_private_destination(session, token)
        webhook = _api_call(session, token, "getWebhookInfo")
        if isinstance(webhook, dict) and webhook.get("url"):
            raise RuntimeError(
                "El bot tiene un webhook configurado. No se modificó: getUpdates "
                "no puede utilizarse mientras el webhook esté activo."
            )
        print(
            f"Receptor privado iniciado durante {duration_minutes} minuto(s). "
            f"Registros privados cargados: {len(publication_records)}. "
            "Destino de edición fijado al canal privado."
        )
        while time.monotonic() < deadline:
            try:
                updates = _get_updates(session, token, offset)
            except (requests.RequestException, TelegramAPIError) as error:
                print(f"Error temporal consultando Telegram: {_safe_error_description(error)}")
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
                        update, session=session, token=token,
                        allowed_user_id=allowed_user_id,
                        publication_records=publication_records,
                    )
                except (requests.RequestException, TelegramAPIError) as error:
                    print(f"No se pudo responder a una actualización: {_safe_error_description(error)}")
        print("Receptor privado detenido.")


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
