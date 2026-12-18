"""Pure payload builders for replacing official previews with full audio.

No Telegram requests are made here. Callers must explicitly validate the target
chat and publication record before invoking the Bot API.
"""
from __future__ import annotations

import copy
import json
from typing import Any


class AudioReplacementError(ValueError):
    """The publication format or audio block cannot be identified safely."""


def detect_publication_format(record: dict[str, Any]) -> str:
    """Return 'legacy' or 'rich' only when persisted message IDs prove the type."""
    if not isinstance(record, dict):
        raise AudioReplacementError("Registro de publicación inválido.")

    cover = record.get("cover")
    preview = record.get("preview")
    if not isinstance(cover, dict) or not isinstance(preview, dict):
        raise AudioReplacementError("Faltan los pasos cover/preview.")

    cover_id = cover.get("message_id")
    preview_id = preview.get("message_id")
    if cover.get("status") != "sent" or isinstance(cover_id, bool) or not isinstance(cover_id, int) or cover_id <= 0:
        raise AudioReplacementError("La portada no tiene un ID confirmado.")

    if preview.get("status") == "not_available":
        rich_message = record.get("rich_message")
        if not isinstance(rich_message, dict) or not isinstance(rich_message.get("blocks"), list):
            raise AudioReplacementError("No se puede confirmar un Rich Message sin preview.")
        return "rich"

    if preview.get("status") != "sent" or isinstance(preview_id, bool) or not isinstance(preview_id, int) or preview_id <= 0:
        raise AudioReplacementError("La publicación no tiene IDs confirmados.")
    return "rich" if cover_id == preview_id else "legacy"


def _audio_media(
    *,
    title: str,
    artists: str,
    duration_seconds: int,
    file_field: str,
) -> dict[str, Any]:
    if not title.strip() or not artists.strip():
        raise AudioReplacementError("Faltan título o artistas.")
    if isinstance(duration_seconds, bool) or not isinstance(duration_seconds, int) or duration_seconds <= 0:
        raise AudioReplacementError("La duración debe ser un entero positivo.")
    if not file_field or not file_field.replace("_", "").isalnum():
        raise AudioReplacementError("Nombre de campo de archivo inválido.")
    return {
        "type": "audio",
        "media": f"attach://{file_field}",
        "title": title.strip(),
        "performer": artists.strip(),
        "duration": duration_seconds,
    }


def build_legacy_edit_request(
    *,
    chat_id: int | str,
    message_id: int,
    title: str,
    artists: str,
    duration_seconds: int,
    audio_bytes: bytes,
    filename: str = "audio-oficial.mp3",
    mime_type: str = "audio/mpeg",
    file_field: str = "full_track",
) -> dict[str, Any]:
    """Build editMessageMedia multipart fields for the legacy standalone audio."""
    if not chat_id or isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
        raise AudioReplacementError("Destino o message_id inválido.")
    if not isinstance(audio_bytes, bytes) or not audio_bytes:
        raise AudioReplacementError("El archivo de audio está vacío.")
    if not filename.lower().endswith(".mp3") or mime_type != "audio/mpeg":
        raise AudioReplacementError("El audio completo debe ser un MP3 válido.")

    media = _audio_media(
        title=title,
        artists=artists,
        duration_seconds=duration_seconds,
        file_field=file_field,
    )
    media["caption"] = "Audio oficial"
    return {
        "method": "editMessageMedia",
        "data": {
            "chat_id": chat_id,
            "message_id": message_id,
            "media": json.dumps(media, ensure_ascii=False),
        },
        "files": {
            **({"cover": cover_file} if cover_file is not None else {}),
            file_field: (filename, audio_bytes, mime_type),
        },
    }


def build_rich_edit_request(
    *,
    chat_id: int | str,
    message_id: int,
    rich_message: dict[str, Any],
    title: str,
    artists: str,
    duration_seconds: int,
    audio_bytes: bytes,
    filename: str = "audio-oficial.mp3",
    mime_type: str = "audio/mpeg",
    file_field: str = "full_track",
    cover_file: tuple[str, bytes, str] | None = None,
) -> dict[str, Any]:
    """Build editMessageText request, changing only the existing audio block."""
    if not chat_id or isinstance(message_id, bool) or not isinstance(message_id, int) or message_id <= 0:
        raise AudioReplacementError("Destino o message_id inválido.")
    if not isinstance(audio_bytes, bytes) or not audio_bytes:
        raise AudioReplacementError("El archivo de audio está vacío.")
    if not filename.lower().endswith(".mp3") or mime_type != "audio/mpeg":
        raise AudioReplacementError("El audio completo debe ser un MP3 válido.")
    if not isinstance(rich_message, dict) or not isinstance(rich_message.get("blocks"), list):
        raise AudioReplacementError("Rich Message inválido.")

    updated = copy.deepcopy(rich_message)
    # Message.rich_message returns output RichBlockPhoto.photo as PhotoSize[].
    # InputRichBlockPhoto instead requires InputMediaPhoto, so reuse a stable
    # Telegram file_id from the returned photo sizes when preparing an edit.
    for block in updated["blocks"]:
        if not isinstance(block, dict) or block.get("type") != "photo":
            continue
        photo = block.get("photo")
        if isinstance(photo, list):
            reusable = [
                item for item in photo
                if isinstance(item, dict) and isinstance(item.get("file_id"), str) and item.get("file_id")
            ]
            if not reusable:
                raise AudioReplacementError("La portada Rich Message no tiene un file_id reutilizable.")
            selected = max(
                reusable,
                key=lambda item: (
                    int(item.get("width") or 0) * int(item.get("height") or 0),
                    int(item.get("file_size") or 0),
                ),
            )
            block["photo"] = {
                "type": "photo",
                "media": selected["file_id"],
            }
        elif isinstance(photo, dict):
            media = photo.get("media")
            if media == "attach://cover":
                if (
                    not isinstance(cover_file, tuple)
                    or len(cover_file) != 3
                    or not isinstance(cover_file[0], str)
                    or not isinstance(cover_file[1], bytes)
                    or not cover_file[1]
                    or cover_file[2] not in {"image/jpeg", "image/png"}
                ):
                    raise AudioReplacementError("La portada reconstruida no tiene un archivo válido.")
            elif not isinstance(media, str) or media.startswith("attach://"):
                raise AudioReplacementError("La portada Rich Message no tiene un medio reutilizable.")
        else:
            raise AudioReplacementError("El bloque de portada Rich Message es inválido.")

    audio_blocks = [block for block in updated["blocks"] if isinstance(block, dict) and block.get("type") == "audio"]
    if len(audio_blocks) > 1:
        raise AudioReplacementError("Se esperaba como máximo un bloque de audio.")

    audio_block = {
        "type": "audio",
        "audio": _audio_media(
            title=title,
            artists=artists,
            duration_seconds=duration_seconds,
            file_field=file_field,
        ),
        "caption": {
            "text": {
                "type": "subscript",
                "text": {"type": "superscript", "text": "Audio oficial"},
            }
        },
    }
    if audio_blocks:
        updated["blocks"][updated["blocks"].index(audio_blocks[0])] = audio_block
    else:
        blocks = updated["blocks"]

        def is_channel_signature(block: Any) -> bool:
            if not isinstance(block, dict) or block.get("type") != "buttons":
                return False
            buttons = block.get("buttons")
            return isinstance(buttons, list) and any(
                isinstance(button, dict)
                and (
                    button.get("text") == "Cubaton Music"
                    or button.get("url") == "https://t.me/Cubaton_Music"
                )
                for button in buttons
            )

        signature_index = next(
            (index for index, block in enumerate(blocks) if is_channel_signature(block)),
            None,
        )
        if signature_index is not None:
            # The signature is the final channel button group. Its preceding
            # divider is the footer separator; audio belongs before that footer,
            # after the editorial metadata and before platform buttons.
            footer_index = signature_index -  1 if (
                signature_index > 0
                and isinstance(blocks[signature_index - 1], dict)
                and blocks[signature_index - 1].get("type") == "divider"
            ) else signature_index
            platform_index = footer_index - 1 if (
                footer_index > 0
                and isinstance(blocks[footer_index - 1], dict)
                and blocks[footer_index - 1].get("type") == "buttons"
            ) else footer_index
            insert_at = platform_index
        else:
            # Older/simplified Rich Messages may not carry the channel footer.
            # Keep audio before the first action buttons rather than after them.
            insert_at = next(
                (index for index, block in enumerate(blocks)
                 if isinstance(block, dict) and block.get("type") == "buttons"),
                len(blocks),
            )
        blocks.insert(insert_at, audio_block)

    return {
        "method": "editMessageText",
        "data": {
            "chat_id": chat_id,
            "message_id": message_id,
            "rich_message": json.dumps(updated, ensure_ascii=False),
        },
        "files": {
            file_field: (filename, audio_bytes, mime_type),
        },
    }
