"""Resolución aislada de enlaces Deezer -> YouTube Music.

Este módulo no publica, no modifica el estado y no activa ninguna fuente.
Solo intenta localizar en YTM una canción que ya fue detectada por Deezer.
Ante cualquier duda conserva el enlace original de Deezer.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable
from urllib.parse import urlparse

from youtube_music_search import search_youtube_music


def _artistas_busqueda(valor: Any) -> list[str]:
    if isinstance(valor, (list, tuple)):
        return [str(item).strip() for item in valor if str(item).strip()]
    return [parte.strip() for parte in str(valor or "").split(",") if parte.strip()]


def _url_ytm_valida(url: Any) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urlparse(url.strip())
    return (
        parsed.scheme == "https"
        and parsed.hostname in {"music.youtube.com", "youtube.com", "www.youtube.com"}
        and parsed.path == "/watch"
        and bool(parsed.query)
    )


def resolver_enlace_ytmusic(
    cancion: dict[str, Any],
    *,
    buscar: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Devuelve una copia de la canción con YTM preferente si hay match fiable.

    Si no hay coincidencia válida, ocurre un error o el resultado es ambiguo,
    mantiene intactos el botón y el enlace Deezer de entrada.
    """
    resultado = deepcopy(cancion)
    if str(resultado.get("fuente") or "").casefold() != "deezer":
        return resultado

    titulo = str(resultado.get("titulo") or "").strip()
    artistas = _artistas_busqueda(resultado.get("artistas"))
    enlace_deezer = (
        resultado.get("deezer_url")
        or resultado.get("boton_url")
        or resultado.get("youtube_url")
    )
    if enlace_deezer:
        resultado["deezer_url"] = enlace_deezer

    if not titulo or not artistas:
        resultado["resolucion_ytmusic"] = "datos_insuficientes"
        return resultado

    buscador = buscar or search_youtube_music
    try:
        respuesta = buscador(
            titulo,
            artistas,
            resultado.get("isrc"),
            resultado.get("duracion_segundos"),
        )
    except Exception as error:
        resultado["resolucion_ytmusic"] = "error"
        resultado["error_resolucion_ytmusic"] = str(error)
        return resultado

    if not isinstance(respuesta, dict) or not respuesta.get("ok"):
        resultado["resolucion_ytmusic"] = "sin_resultado"
        return resultado

    datos = respuesta.get("data")
    if not isinstance(datos, dict) or not datos.get("encontrado"):
        resultado["resolucion_ytmusic"] = "sin_coincidencia"
        return resultado

    url_ytm = datos.get("youtube_music_url")
    video_id = datos.get("video_id")
    if not video_id or not _url_ytm_valida(url_ytm):
        resultado["resolucion_ytmusic"] = "resultado_invalido"
        return resultado

    # YTM gana prioridad para el botón, pero se conserva Deezer como respaldo.
    resultado["deezer_url"] = enlace_deezer
    resultado["youtube_url"] = url_ytm
    resultado["boton_url"] = url_ytm
    resultado["boton_texto"] = "▶️ Escuchar en YouTube Music"
    resultado["video_id_ytmusic"] = video_id
    resultado["resolucion_ytmusic"] = "coincidencia"
    resultado["puntuacion_ytmusic"] = datos.get("mejor_puntuacion")
    return resultado
