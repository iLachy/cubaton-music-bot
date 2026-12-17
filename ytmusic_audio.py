"""Descarga aislada de audio desde URLs de YouTube Music.

Usa yt-dlp con el extractor estándar y sin cookies, credenciales,
tokens externos, argumentos de extractor personalizados ni mecanismos
para sortear restricciones de acceso. El llamador es responsable de
verificar que dispone de derechos para descargar y distribuir el audio.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse


MAX_AUDIO_BYTES = 45 * 1024 * 1024
MAX_DURATION_SECONDS = 15 * 60


class AudioDownloadError(RuntimeError):
    """La descarga no pudo producir un archivo de audio válido."""


class AudioSourceAccessBlocked(AudioDownloadError):
    """La plataforma exige autenticación o bloquea el acceso automatizado."""


def _es_bloqueo_de_acceso(error: Exception) -> bool:
    """Detecta mensajes explícitos de challenge/autenticación, sin sortearlos."""
    message = str(error).casefold()
    markers = (
        "sign in to confirm",
        "confirm you're not a bot",
        "not a bot",
        "login required",
        "authentication required",
    )
    return any(marker in message for marker in markers)


def validar_url_ytmusic(url: str) -> bool:
    """Acepta únicamente URLs de reproducción de YouTube/YouTube Music."""
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or parsed.hostname not in {
        "music.youtube.com", "youtube.com", "www.youtube.com"
    }:
        return False
    if parsed.path != "/watch":
        return False
    video_ids = parse_qs(parsed.query, keep_blank_values=True).get("v", [])
    return len(video_ids) == 1 and bool(video_ids[0])


def _validar_duracion(duracion: Any, max_duration_seconds: int) -> int:
    if isinstance(duracion, bool):
        raise AudioDownloadError("La duración del audio no es válida.")
    try:
        segundos = int(round(float(duracion)))
    except (TypeError, ValueError, OverflowError) as error:
        raise AudioDownloadError("No se pudo verificar la duración del audio.") from error
    if segundos < 60:
        raise AudioDownloadError("El archivo es demasiado corto; podría ser un preview.")
    if segundos > max_duration_seconds:
        raise AudioDownloadError("El audio supera la duración máxima permitida.")
    return segundos


def descargar_audio_ytmusic(
    url: str,
    output_dir: str | Path,
    *,
    max_duration_seconds: int = MAX_DURATION_SECONDS,
    max_audio_bytes: int = MAX_AUDIO_BYTES,
    ydl_factory: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Obtiene un MP3 y devuelve sus metadatos y ruta local.

    No realiza búsquedas, no selecciona resultados y no contacta Telegram.
    El archivo queda en output_dir; su ciclo de vida lo gestiona el llamador.
    """
    if not validar_url_ytmusic(url):
        raise AudioDownloadError("URL de YouTube Music no válida.")
    if max_duration_seconds < 60 or max_audio_bytes <= 0:
        raise ValueError("Los límites de descarga deben ser positivos y razonables.")

    destination = Path(output_dir).resolve()
    destination.mkdir(parents=True, exist_ok=True)
    output_template = str(destination / "track.%(ext)s")

    if ydl_factory is None:
        try:
            from yt_dlp import YoutubeDL
        except ImportError as error:
            raise AudioDownloadError("yt-dlp no está instalado.") from error
        ydl_factory = YoutubeDL

    # No se pasan cookies, credenciales, extractor_args ni opciones de cliente
    # especiales. Si el contenido no está disponible por la vía normal, falla.
    options = {
        "format": "bestaudio/best",
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "max_filesize": max_audio_bytes,
        "match_filter": lambda info, *, incomplete=False: (
            "Duración fuera de límites"
            if info.get("duration") is not None
            and not 60 <= float(info["duration"]) <= max_duration_seconds
            else None
        ),
        "postprocessors": [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }],
    }

    try:
        with ydl_factory(options) as downloader:
            info = downloader.extract_info(url, download=True)
    except AudioDownloadError:
        raise
    except Exception as error:
        if _es_bloqueo_de_acceso(error):
            raise AudioSourceAccessBlocked(
                "SOURCE_ACCESS_BLOCKED: YouTube exige autenticación o bloqueó "
                "el acceso automatizado. No se reintentará ni se usarán cookies "
                "o mecanismos para eludir el control."
            ) from error
        raise AudioDownloadError(f"yt-dlp no pudo obtener el audio: {error}") from error

    if not isinstance(info, dict):
        raise AudioDownloadError("YouTube no devolvió metadatos de audio válidos.")

    duration = _validar_duracion(info.get("duration"), max_duration_seconds)
    audio_path = destination / "track.mp3"
    if not audio_path.is_file():
        raise AudioDownloadError("La conversión no produjo el archivo MP3 esperado.")

    size = audio_path.stat().st_size
    if size <= 0 or size > max_audio_bytes:
        audio_path.unlink(missing_ok=True)
        raise AudioDownloadError("El MP3 está vacío o supera el tamaño máximo.")

    try:
        from mutagen.mp3 import MP3
        audio = MP3(str(audio_path))
        actual_duration = _validar_duracion(audio.info.length, max_duration_seconds)
    except AudioDownloadError:
        audio_path.unlink(missing_ok=True)
        raise
    except Exception as error:
        audio_path.unlink(missing_ok=True)
        raise AudioDownloadError("El archivo generado no es un MP3 válido.") from error

    # Rechaza archivos recortados o metadatos de duración incoherentes.
    if abs(actual_duration - duration) > 8:
        audio_path.unlink(missing_ok=True)
        raise AudioDownloadError("La duración del MP3 no coincide con la pista.")

    return {
        "path": str(audio_path),
        "title": str(info.get("title") or ""),
        "duration_seconds": actual_duration,
        "filesize_bytes": size,
        "format": "mp3",
        "source_url": url,
    }
