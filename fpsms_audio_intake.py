"""Temporary, owner-controlled full-track intake for the FPS.ms process.

The listener is opt-in, uses the same Telegram update consumer for commands and
audio, and never changes webhook configuration. Audio edits are restricted to
the configured production channel and confirmed publication records in SQLite.
"""
from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
from mutagen import MutagenError
from mutagen.mp3 import MP3

from config import TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
from full_track_intake import match_submitted_audio
from state_store import SQLiteStateStore, database_path
from telegram_rich_message import _download_cover, build_rich_message
from telegram_audio_replacement import (
    AudioReplacementError,
    build_legacy_edit_request,
    build_rich_edit_request,
    detect_publication_format,
)

log = logging.getLogger("fpsms.audio_intake")
SESSION_SECONDS = 10 * 60
MAX_AUDIO_BYTES = 20 * 1024 * 1024
POLL_TIMEOUT_SECONDS = 10
REQUEST_TIMEOUT_SECONDS = 25
EDIT_TIMEOUT_SECONDS = 120
STATE_KEY = "telegram_audio_intake"
REPLACEMENTS_KEY = "telegram_audio_replacements"
PRE_EDIT_RICH_ERROR = "Falta la estructura Rich Message persistida."


class IntakeError(RuntimeError):
    """The intake service cannot safely continue."""


def intake_enabled(value: str | None) -> bool:
    return str(value or "").strip().casefold() in {"1", "true", "yes", "on"}


def _utc_label(timestamp: int) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%H:%M:%S UTC")


class AudioIntakeService:
    def __init__(
        self,
        *,
        store: SQLiteStateStore | None = None,
        token: str | None = None,
        allowed_user_id: int | None = None,
        target_chat: str = TELEGRAM_CHAT_ID,
        session: requests.Session | None = None,
    ):
        self.store = store or SQLiteStateStore()
        self.token = token or TELEGRAM_BOT_TOKEN
        configured_user = allowed_user_id
        if configured_user is None:
            configured_user = int(os.environ.get("TELEGRAM_PRIVATE_INTAKE_USER_ID", "0") or 0)
        self.allowed_user_id = configured_user
        self.target_chat = target_chat
        self.session = session or requests.Session()
        self._owns_session = session is None
        self._target_chat_id: int | None = None
        self._bot_id: int | None = None
        self._lock_handle = None

    def _api(self, method: str, payload: dict[str, Any] | None = None) -> Any:
        response = self.session.post(
            f"https://api.telegram.org/bot{self.token}/{method}",
            json=payload or {},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True:
            description = body.get("description", "respuesta no válida") if isinstance(body, dict) else "respuesta no válida"
            raise IntakeError(f"Telegram {method}: {description}")
        return body.get("result")

    def _load_state(self) -> dict[str, Any]:
        state = self.store.load_document(STATE_KEY) or {}
        if not isinstance(state, dict):
            raise IntakeError("El estado de recepción de audio no es válido.")
        return {
            "version": 1,
            "offset": state.get("offset") if isinstance(state.get("offset"), int) else None,
            "active_until": state.get("active_until") if isinstance(state.get("active_until"), int) else 0,
            "active_user_id": state.get("active_user_id") if isinstance(state.get("active_user_id"), int) else None,
        }

    def _save_state(self, state: dict[str, Any]) -> None:
        self.store.save_document(STATE_KEY, state)

    def _load_replacement_state(self, *, recover_interrupted: bool = False) -> dict[str, Any]:
        stored = self.store.load_document(REPLACEMENTS_KEY) or {}
        if not isinstance(stored, dict):
            raise IntakeError("El historial SQLite de sustituciones no es válido.")
        songs = stored.get("songs", {})
        if stored and (stored.get("version") != 1 or not isinstance(songs, dict)):
            raise IntakeError("La versión del historial SQLite de sustituciones no es compatible.")
        state = {"version": 1, "songs": songs}
        changed = False
        if recover_interrupted:
            for entry in songs.values():
                if isinstance(entry, dict) and entry.get("status") == "processing":
                    entry["status"] = "unknown"
                    entry["error"] = (
                        "El proceso se interrumpió durante la edición. Telegram pudo "
                        "haber aplicado el cambio; se requiere revisión manual."
                    )
                    changed = True
        if changed:
            self.store.save_document(REPLACEMENTS_KEY, state)
        return state

    def _reserve_replacement(
        self,
        song_key: str,
        *,
        chat_id: int,
        message_id: int,
        update_id: int | None,
        allow_known_pre_edit_retry: bool = False,
    ) -> tuple[bool, str | None]:
        state = self._load_replacement_state()
        previous = state["songs"].get(song_key)
        previous_status = previous.get("status") if isinstance(previous, dict) else None
        retryable_pre_edit_failure = (
            allow_known_pre_edit_retry
            and previous_status == "unknown"
            and isinstance(previous, dict)
            and previous.get("error") == PRE_EDIT_RICH_ERROR
            and previous.get("chat_id") == chat_id
            and previous.get("message_id") == message_id
        )
        if previous_status in {"completed", "processing", "unknown"} and not retryable_pre_edit_failure:
            return False, previous_status
        state["songs"][song_key] = {
            "status": "processing",
            "chat_id": chat_id,
            "message_id": message_id,
            "update_id": update_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        }
        self.store.save_document(REPLACEMENTS_KEY, state)
        return True, None

    def _mark_replacement_unknown(self, song_key: str, error: Exception) -> None:
        state = self._load_replacement_state(recover_interrupted=False)
        entry = state["songs"].get(song_key)
        if not isinstance(entry, dict):
            entry = {"chat_id": self._target_chat_id}
            state["songs"][song_key] = entry
        entry.update(
            status="unknown",
            error=str(error)[:1000],
            updated_at=datetime.now(timezone.utc).isoformat(),
        )
        self.store.save_document(REPLACEMENTS_KEY, state)

    def _complete_replacement(
        self,
        song_key: str,
        *,
        publication_format: str,
        request: dict[str, Any],
        chat_id: int,
        message_id: int,
        update_id: int | None,
    ) -> None:
        state = self._load_replacement_state(recover_interrupted=False)
        entry = state["songs"].get(song_key)
        if not isinstance(entry, dict) or entry.get("status") != "processing":
            raise IntakeError("Se perdió la reserva SQLite de la sustitución; requiere revisión.")
        if publication_format == "rich":
            try:
                rich_message = json.loads(request["data"]["rich_message"])
            except (KeyError, TypeError, json.JSONDecodeError) as error:
                raise IntakeError("No se pudo guardar la estructura Rich Message editada.") from error
            if not isinstance(rich_message, dict) or not isinstance(rich_message.get("blocks"), list):
                raise IntakeError("La estructura Rich Message editada no es válida.")
            entry["rich_message"] = rich_message
        entry.update(
            status="completed",
            chat_id=chat_id,
            message_id=message_id,
            publication_format=publication_format,
            update_id=update_id,
            completed_at=datetime.now(timezone.utc).isoformat(),
            error=None,
        )
        self.store.save_document(REPLACEMENTS_KEY, state)

    def _send_text(self, chat_id: int, text: str, reply_markup: dict[str, Any] | None = None) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        self._api("sendMessage", payload)

    def _answer_callback(self, callback_id: str, text: str = "") -> None:
        self._api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180]})

    def _validate_startup(self) -> None:
        if not self.token:
            raise IntakeError("Falta TELEGRAM_BOT_TOKEN para activar la recepción.")
        if self.allowed_user_id <= 0:
            raise IntakeError("TELEGRAM_PRIVATE_INTAKE_USER_ID debe ser un ID numérico positivo.")

        webhook = self._api("getWebhookInfo")
        if isinstance(webhook, dict) and webhook.get("url"):
            raise IntakeError(
                "Hay un webhook configurado. No se modificó; el polling de recepción "
                "no puede arrancar mientras exista ese webhook."
            )

        me = self._api("getMe")
        chat = self._api("getChat", {"chat_id": self.target_chat})
        if not isinstance(me, dict) or not isinstance(me.get("id"), int):
            raise IntakeError("Telegram no devolvió la identidad del bot.")
        if not isinstance(chat, dict) or chat.get("type") != "channel" or not isinstance(chat.get("id"), int):
            raise IntakeError("El destino configurado no es un canal Telegram válido.")
        membership = self._api(
            "getChatMember",
            {"chat_id": chat["id"], "user_id": me["id"]},
        )
        if not isinstance(membership, dict) or membership.get("status") not in {"administrator", "creator"}:
            raise IntakeError("El bot no es administrador del canal de publicaciones.")
        self._bot_id = me["id"]
        self._target_chat_id = chat["id"]

    def _acquire_singleton_lock(self) -> None:
        lock_path = database_path().with_suffix(".audio-intake.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        handle = lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            handle.close()
            raise IntakeError("Ya existe otro receptor de audio usando esta base SQLite.") from error
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._lock_handle = handle

    def _release_singleton_lock(self) -> None:
        if self._lock_handle is not None:
            try:
                fcntl.flock(self._lock_handle.fileno(), fcntl.LOCK_UN)
                self._lock_handle.close()
            finally:
                self._lock_handle = None

    @staticmethod
    def _authorized(message: dict[str, Any], user_id: int) -> bool:
        chat = message.get("chat")
        sender = message.get("from")
        return (
            isinstance(chat, dict)
            and chat.get("type") == "private"
            and chat.get("id") == user_id
            and isinstance(sender, dict)
            and sender.get("id") == user_id
            and sender.get("is_bot") is not True
        )

    def _start_prompt(self, chat_id: int, state: dict[str, Any]) -> None:
        now = int(time.time())
        if state["active_until"] > now:
            self._send_text(chat_id, f"La recepción ya está activa hasta {_utc_label(state['active_until'])}.")
            return
        keyboard = {
            "inline_keyboard": [[
                {"text": "Iniciar sesión de 10 minutos", "callback_data": "audio_intake_start"}
            ]]
        }
        self._send_text(
            chat_id,
            "La recepción de audio está desactivada. Confirma si quieres abrir una sesión de 10 minutos.",
            keyboard,
        )

    def _stop_session(self, chat_id: int, state: dict[str, Any], reason: str = "detenida") -> None:
        state["active_until"] = 0
        state["active_user_id"] = None
        self._save_state(state)
        self._send_text(chat_id, f"Sesión de recepción {reason}. Ya no aceptaré audios completos.")

    def _handle_callback(self, callback: dict[str, Any], state: dict[str, Any]) -> None:
        callback_id = callback.get("id")
        sender = callback.get("from")
        message = callback.get("message")
        chat = message.get("chat") if isinstance(message, dict) else None
        if (
            not isinstance(callback_id, str)
            or not isinstance(sender, dict)
            or sender.get("id") != self.allowed_user_id
            or not isinstance(chat, dict)
            or chat.get("type") != "private"
            or chat.get("id") != self.allowed_user_id
        ):
            if isinstance(callback_id, str):
                self._answer_callback(callback_id, "No autorizado.")
            return

        action = callback.get("data")
        now = int(time.time())
        if action == "audio_intake_start":
            if state["active_until"] > now:
                self._answer_callback(callback_id, "La sesión ya está activa.")
                return
            state["active_until"] = now + SESSION_SECONDS
            state["active_user_id"] = self.allowed_user_id
            self._save_state(state)
            self._answer_callback(callback_id, "Recepción activada.")
            self._send_text(
                self.allowed_user_id,
                "Recepción de audio activada durante 10 minutos.\n"
                f"Finaliza a las {_utc_label(state['active_until'])}. Envíame el MP3 completo.",
                {"inline_keyboard": [[
                    {"text": "Detener recepción", "callback_data": "audio_intake_stop"}
                ]]},
            )
        elif action == "audio_intake_stop":
            self._answer_callback(callback_id, "Sesión detenida.")
            self._stop_session(self.allowed_user_id, state)
        else:
            self._answer_callback(callback_id, "Acción no reconocida.")

    def _publication_records(self) -> list[tuple[str, dict[str, Any]]]:
        state = self.store.load_document("telegram_messages")
        replacements = self._load_replacement_state()
        if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("songs"), dict):
            raise IntakeError("No se pudo cargar el estado de publicaciones de Telegram.")
        records = []
        recovered_any = False
        for song_key, song in state["songs"].items():
            if not isinstance(song, dict) or not isinstance(song.get("song_data"), dict):
                continue
            cover, preview = song.get("cover"), song.get("preview")
            if not isinstance(cover, dict) or not isinstance(preview, dict):
                continue

            rich_message = song.get("rich_message")
            replacement = replacements["songs"].get(song_key)
            if isinstance(replacement, dict) and replacement.get("status") == "completed":
                if isinstance(replacement.get("rich_message"), dict):
                    rich_message = replacement["rich_message"]

            has_sent_preview = preview.get("status") == "sent"
            rich_without_preview = preview.get("status") == "not_available"

            # A sent preview sharing the cover message_id proves this is a
            # Rich Message. For no-preview posts, only the explicit format
            # marker written by the Rich publisher can distinguish them from
            # an incomplete legacy photo-only publication.
            confirmed_rich = (
                has_sent_preview
                and cover.get("message_id") == preview.get("message_id")
            ) or (
                rich_without_preview
                and song.get("publication_format") == "rich"
            )

            if (
                not isinstance(rich_message, dict)
                and confirmed_rich
                and cover.get("status") == "sent"
            ):
                try:
                    preview_data = (
                        {"bytes": b"recovery-placeholder", "extension": "mp3", "mime": "audio/mpeg"}
                        if has_sent_preview else None
                    )
                    rich_message = build_rich_message(song["song_data"], preview_data)
                    song["rich_message"] = rich_message
                    song["rich_message_recovered_at"] = datetime.now(timezone.utc).isoformat()
                    recovered_any = True
                    log.info("Estructura Rich Message reconstruida desde song_data para %s.", song_key)
                except (KeyError, TypeError, ValueError) as error:
                    log.warning("No se pudo reconstruir el Rich Message de %s: %s", song_key, error)
                    continue

            if cover.get("status") != "sent" or not (has_sent_preview or rich_without_preview):
                continue
            record = {
                "song_data": song["song_data"],
                "cover": cover,
                "preview": preview,
                "rich_message": rich_message,
                "publication_format": song.get("publication_format"),
            }
            try:
                detect_publication_format(record)
            except AudioReplacementError:
                continue
            records.append((song_key, record))

        if recovered_any:
            self.store.save_document("telegram_messages", state)
        return records

    def _download_audio(self, file_id: str, declared_size: Any) -> Path:
        if isinstance(declared_size, int) and not 0 < declared_size <= MAX_AUDIO_BYTES:
            raise ValueError("El MP3 debe pesar como máximo 20 MiB.")
        info = self._api("getFile", {"file_id": file_id})
        if not isinstance(info, dict) or not isinstance(info.get("file_path"), str):
            raise IntakeError("Telegram no devolvió la ruta del archivo.")
        if isinstance(info.get("file_size"), int) and not 0 < info["file_size"] <= MAX_AUDIO_BYTES:
            raise ValueError("El MP3 debe pesar como máximo 20 MiB.")
        url = f"https://api.telegram.org/file/bot{self.token}/{quote(info['file_path'], safe='/')}"
        with self.session.get(url, stream=True, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            response.raise_for_status()
            handle = tempfile.NamedTemporaryFile(prefix="cubaton-full-track-", suffix=".mp3", delete=False)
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

    @staticmethod
    def _extract_metadata(path: Path, attachment: dict[str, Any]) -> dict[str, Any]:
        audio = MP3(path)
        tags = audio.tags
        def tag_text(key: str) -> str | None:
            value = tags.get(key) if tags else None
            if value is None:
                return None
            raw = getattr(value, "text", value)
            if isinstance(raw, (list, tuple)):
                raw = ", ".join(str(item) for item in raw if str(item).strip())
            return str(raw).strip() or None
        return {
            "title": tag_text("TIT2") or str(attachment.get("title") or "").strip(),
            "artist": tag_text("TPE1") or str(attachment.get("performer") or "").strip(),
            "isrc": tag_text("TSRC"),
            "duration_seconds": int(round(float(audio.info.length))),
        }

    def _edit(self, record: dict[str, Any], audio_bytes: bytes, metadata: dict[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]]:
        if self._target_chat_id is None:
            raise IntakeError("No se ha validado el canal de destino.")
        song = record["song_data"]
        fmt = detect_publication_format(record)
        message_id = record["cover"]["message_id"] if fmt == "rich" and record["preview"].get("status") == "not_available" else record["preview"]["message_id"]
        common = {
            "chat_id": self._target_chat_id,
            "message_id": message_id,
            "title": str(song.get("titulo") or ""),
            "artists": str(song.get("artistas") or ""),
            "duration_seconds": metadata["duration_seconds"],
            "audio_bytes": audio_bytes,
        }
        if fmt == "legacy":
            request = build_legacy_edit_request(**common)
        else:
            rich_message = record.get("rich_message")
            if not isinstance(rich_message, dict):
                raise AudioReplacementError(PRE_EDIT_RICH_ERROR)
            cover_file = None
            if any(
                isinstance(block, dict)
                and block.get("type") == "photo"
                and isinstance(block.get("photo"), dict)
                and block["photo"].get("media") == "attach://cover"
                for block in rich_message.get("blocks", [])
            ):
                cover_bytes, cover_mime, cover_name = _download_cover(song.get("portada_url"))
                cover_file = (cover_name, cover_bytes, cover_mime)
            request = build_rich_edit_request(
                **common,
                rich_message=rich_message,
                cover_file=cover_file,
            )

        streams = []
        files = {}
        try:
            for field, (filename, content, mime) in request["files"].items():
                stream = BytesIO(content)
                streams.append(stream)
                files[field] = (filename, stream, mime)
            response = self.session.post(
                f"https://api.telegram.org/bot{self.token}/{request['method']}",
                data=request["data"],
                files=files,
                timeout=EDIT_TIMEOUT_SECONDS,
            )
        finally:
            for stream in streams:
                stream.close()
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("ok") is not True or not isinstance(body.get("result"), dict):
            raise IntakeError(f"Telegram rechazó la edición: {body.get('description', 'respuesta inválida') if isinstance(body, dict) else 'respuesta inválida'}")
        result = body["result"]
        result_chat = result.get("chat")
        if result.get("message_id") != common["message_id"] or not isinstance(result_chat, dict) or result_chat.get("id") != self._target_chat_id:
            raise IntakeError("Telegram devolvió un mensaje distinto del destino verificado.")
        return result, fmt, request

    def _handle_audio(
        self,
        message: dict[str, Any],
        state: dict[str, Any],
        *,
        update_id: int | None = None,
    ) -> None:
        now = int(time.time())
        if state["active_until"] <= now:
            self._send_text(self.allowed_user_id, "No hay una sesión activa. Usa /recibir_audio para iniciar una.")
            return
        attachment = message.get("audio") or message.get("document")
        if not isinstance(attachment, dict):
            self._send_text(self.allowed_user_id, "Envíame el archivo MP3 como audio o documento.")
            return
        filename = str(attachment.get("file_name") or "").lower()
        mime = str(attachment.get("mime_type") or "").lower()
        if not (filename.endswith(".mp3") or mime in {"audio/mpeg", "audio/mp3"}):
            self._send_text(self.allowed_user_id, "Solo acepto archivos MP3 durante la sesión.")
            return
        file_id = attachment.get("file_id")
        if not isinstance(file_id, str) or not file_id:
            self._send_text(self.allowed_user_id, "No pude identificar el archivo recibido.")
            return

        path: Path | None = None
        reserved_song_key: str | None = None
        try:
            path = self._download_audio(file_id, attachment.get("file_size"))
            metadata = self._extract_metadata(path, attachment)
            records = self._publication_records()
            match = match_submitted_audio(metadata, records)
            if match.get("status") != "matched":
                if match.get("status") == "ambiguous":
                    self._send_text(self.allowed_user_id, "Encontré varias publicaciones compatibles. No modifiqué ninguna.")
                elif match.get("status") == "insufficient_metadata":
                    self._send_text(self.allowed_user_id, "El MP3 no contiene metadatos suficientes para identificar la canción. No modifiqué nada.")
                else:
                    self._send_text(self.allowed_user_id, "No encontré una publicación compatible. No modifiqué nada.")
                return
            record_map = dict(records)
            record = record_map.get(match["match"]["song_key"])
            if not isinstance(record, dict):
                raise IntakeError("La coincidencia no apunta a un registro válido.")
            audio_bytes = path.read_bytes()
            if not (audio_bytes.startswith(b"ID3") or (len(audio_bytes) > 1 and audio_bytes[0] == 0xFF and (audio_bytes[1] & 0xE0) == 0xE0)):
                raise ValueError("El archivo no contiene una cabecera MP3 válida.")
            target_message_id = (
                record["cover"]["message_id"]
                if detect_publication_format(record) == "rich" and record["preview"].get("status") == "not_available"
                else record["preview"]["message_id"]
            )
            reserved, previous_status = self._reserve_replacement(
                match["match"]["song_key"],
                chat_id=self._target_chat_id or 0,
                message_id=target_message_id,
                update_id=update_id,
                allow_known_pre_edit_retry=True,
            )
            if not reserved:
                if previous_status == "completed":
                    self._send_text(self.allowed_user_id, "Esta publicación ya recibió el audio completo. No se realizó otra edición.")
                else:
                    self._send_text(
                        self.allowed_user_id,
                        "Esta publicación tiene una sustitución en curso o de resultado incierto. No la repetiré automáticamente; comprueba el mensaje antes de reintentar.",
                    )
                return
            reserved_song_key = match["match"]["song_key"]
            _, fmt, edit_request = self._edit(record, audio_bytes, metadata)
            self._complete_replacement(
                reserved_song_key,
                publication_format=fmt,
                request=edit_request,
                chat_id=self._target_chat_id or 0,
                message_id=target_message_id,
                update_id=update_id,
            )
            reserved_song_key = None
            self._send_text(
                self.allowed_user_id,
                "Audio recibido y analizado.\n"
                f"Coincidencia única: {match['match']['title']} — {match['match']['artists']}\n"
                f"Formato actualizado: {fmt}\n"
                + (
                    "El audio oficial se integró en el Rich Message original."
                    if fmt == "rich" and record["preview"].get("status") == "not_available"
                    else "El preview fue sustituido y el pie cambió a «Audio oficial»."
                ),
            )
        except (requests.RequestException, MutagenError, AudioReplacementError, ValueError, OSError, IntakeError) as error:
            if reserved_song_key is not None:
                try:
                    self._mark_replacement_unknown(reserved_song_key, error)
                except Exception:
                    log.exception("No se pudo persistir el estado incierto de la sustitución.")
            log.exception("No se pudo procesar el audio recibido.")
            try:
                self._send_text(self.allowed_user_id, f"No pude completar la sustitución: {str(error)[:350]}. No reenvíes el archivo hasta comprobar el mensaje.")
            except Exception:
                log.exception("Tampoco se pudo notificar el error al usuario.")
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def _handle_update(self, update: dict[str, Any], state: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            self._handle_callback(callback, state)
            return
        message = update.get("message")
        if not isinstance(message, dict) or not self._authorized(message, self.allowed_user_id):
            return
        text = str(message.get("text") or "").strip().split("@", 1)[0]
        if text == "/recibir_audio":
            self._start_prompt(self.allowed_user_id, state)
        elif text == "/detener_audio":
            if state["active_until"] > int(time.time()):
                self._stop_session(self.allowed_user_id, state)
            else:
                self._send_text(self.allowed_user_id, "No hay ninguna sesión activa.")
        elif message.get("audio") or message.get("document"):
            self._handle_audio(message, state, update_id=update.get("update_id") if isinstance(update.get("update_id"), int) else None)

    def _expire_session(self, state: dict[str, Any]) -> None:
        if state["active_until"] and state["active_until"] <= int(time.time()):
            state["active_until"] = 0
            state["active_user_id"] = None
            self._save_state(state)
            self._send_text(self.allowed_user_id, "La sesión de recepción de 10 minutos ha finalizado. La recepción vuelve a estar desactivada.")

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        self._validate_startup()
        self._acquire_singleton_lock()
        try:
            # Convert a prior process's unfinished edit to an uncertain state once,
            # at startup. Never do this during ordinary polling or reservation.
            self._load_replacement_state(recover_interrupted=True)
            state = self._load_state()
            if state["active_until"] <= int(time.time()):
                state["active_until"] = 0
                state["active_user_id"] = None
                self._save_state(state)
            log.info("Listener de control de audio iniciado; recepción de MP3 desactivada hasta confirmación.")
            while stop_event is None or not stop_event.is_set():
                self._expire_session(state)
                payload: dict[str, Any] = {
                    "timeout": POLL_TIMEOUT_SECONDS,
                    "allowed_updates": ["message", "callback_query"],
                }
                if state["offset"] is not None:
                    payload["offset"] = state["offset"]
                try:
                    updates = self._api("getUpdates", payload)
                    for update in updates if isinstance(updates, list) else []:
                        if not isinstance(update, dict):
                            continue
                        update_id = update.get("update_id")
                        try:
                            self._handle_update(update, state)
                        except Exception:
                            log.exception("Error procesando una actualización de Telegram.")
                        if isinstance(update_id, int):
                            state["offset"] = update_id + 1
                            self._save_state(state)
                except (requests.RequestException, IntakeError) as error:
                    message = str(error)
                    if "409" in message or "Conflict" in message:
                        raise IntakeError("Otro consumidor está usando getUpdates con este token.") from error
                    log.warning("Error temporal consultando Telegram: %s", error)
                    time.sleep(3)
        finally:
            self._release_singleton_lock()
            if self._owns_session:
                self.session.close()


def start_audio_intake_thread() -> threading.Thread | None:
    if not intake_enabled(os.environ.get("FPSMS_ENABLE_AUDIO_INTAKE")):
        return None
    service = AudioIntakeService()

    def run() -> None:
        try:
            service.run_forever()
        except Exception:
            log.exception("El listener de recepción de audio se detuvo; no se modificó la configuración de Telegram.")

    thread = threading.Thread(target=run, name="telegram-audio-intake", daemon=True)
    thread.start()
    return thread
