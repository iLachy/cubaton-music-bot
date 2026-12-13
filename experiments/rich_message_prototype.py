"""Aislamiento experimental para Telegram Bot API sendRichMessage.

Este módulo NO se importa desde bot.py y no participa en publicaciones normales.
Solo permite pruebas dirigidas explícitamente a un chat distinto del canal principal.
"""
import json
from io import BytesIO

import requests


PRODUCTION_CHAT_ID = "@Cubaton_Music"
DEFAULT_TIMEOUT = 60


def build_rich_message(cancion, cover_name="cover", audio_name="audio"):
    """Construye el InputRichMessage; no realiza ninguna petición HTTP."""
    titulo = str(cancion.get("titulo") or "").strip()
    artistas = str(cancion.get("artistas") or "").strip()
    album = str(cancion.get("album") or cancion.get("lanzamiento") or "").strip()
    fecha = str(cancion.get("fecha") or "").strip()
    boton_url = str(
        cancion.get("boton_url")
        or cancion.get("youtube_url")
        or ""
    ).strip()

    if not titulo or not artistas:
        raise ValueError("La canción necesita título y artistas.")
    if not boton_url.startswith("https://"):
        raise ValueError("El botón necesita una URL HTTPS válida.")

    blocks = [
        {
            "type": "photo",
            "photo": {
                "type": "photo",
                "media": f"attach://{cover_name}",
            },
        },
        {"type": "paragraph", "text": f"🎤 {artistas}"},
        {
            "type": "paragraph",
            "text": [
                "> 🎵 ",
                {"type": "bold", "text": titulo},
            ],
        },
    ]

    if album:
        blocks.append({
            "type": "paragraph",
            "text": [
                "📀 ",
                {"type": "italic", "text": album},
            ],
        })

    details = ["⏳ 0:30"]
    if fecha:
        details.append(f"📆 {fecha}")
    blocks.append({"type": "paragraph", "text": "  ·  ".join(details)})

    blocks.extend([
        {
            "type": "audio",
            "audio": {
                "type": "audio",
                "media": f"attach://{audio_name}",
                "title": titulo,
                "performer": artistas,
                "duration": 30,
            },
        },
        {
            "type": "buttons",
            "align": "center",
            "buttons": [
                {
                    "text": "▶️ Escuchar en YouTube Music",
                    "url": boton_url,
                    "style": "primary",
                }
            ],
        },
    ])

    return {"blocks": blocks}


def send_rich_message_test(
    *,
    chat_id,
    api_url,
    cancion,
    cover_bytes,
    audio_bytes,
    audio_extension,
    audio_mime,
    session=requests,
    timeout=DEFAULT_TIMEOUT,
):
    """Envía un único Rich Message a un chat de pruebas, nunca al canal real.

    No modifica el estado de publicación ni contiene fallback automático:
    el experimento debe poder fallar sin tocar el flujo productivo.
    """
    if not chat_id or str(chat_id).strip() == PRODUCTION_CHAT_ID:
        raise ValueError("El prototipo no puede publicar en el canal principal.")
    if not api_url or not api_url.startswith("https://api.telegram.org/bot"):
        raise ValueError("api_url de Telegram no válido.")
    if not cover_bytes or not audio_bytes:
        raise ValueError("Se necesitan portada y audio no vacíos.")
    if audio_extension not in {"mp3", "m4a"}:
        raise ValueError("El audio debe ser MP3 o M4A.")
    if audio_mime not in {"audio/mpeg", "audio/mp4"}:
        raise ValueError("MIME de audio no compatible.")

    rich_message = build_rich_message(cancion)
    response = session.post(
        f"{api_url}/sendRichMessage",
        data={
            "chat_id": str(chat_id),
            "rich_message": json.dumps(rich_message, ensure_ascii=False),
        },
        files={
            "cover": ("cover.jpg", BytesIO(cover_bytes), "image/jpeg"),
            "audio": (
                f"preview.{audio_extension}",
                BytesIO(audio_bytes),
                audio_mime,
            ),
        },
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(
            f"Telegram rechazó sendRichMessage: {payload.get('description', payload)}"
        )
    return payload["result"]
