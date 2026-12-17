"""Resolución aislada de enlaces Deezer -> YouTube Music.

Este módulo no publica, no modifica el estado y no activa ninguna fuente.
Solo intenta localizar en YTM una canción que ya fue detectada por Deezer.
Ante cualquier duda conserva el enlace original de Deezer.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse



# La diferencia mínima evita elegir arbitrariamente entre dos grabaciones
# distintas con puntuaciones prácticamente iguales.
MARGEN_MINIMO_COINCIDENCIA = 0.08


def _artistas_busqueda(valor: Any) -> list[str]:
    if isinstance(valor, (list, tuple)):
        return [str(item).strip() for item in valor if str(item).strip()]
    return [parte.strip() for parte in str(valor or "").split(",") if parte.strip()]


def _url_ytm_valida(url: Any, video_id: Any) -> bool:
    if not isinstance(url, str) or not url.strip() or not video_id:
        return False
    parsed = urlparse(url.strip())
    if not (
        parsed.scheme == "https"
        and parsed.hostname in {"music.youtube.com", "youtube.com", "www.youtube.com"}
        and parsed.path == "/watch"
    ):
        return False
    # Exigir un único parámetro v y que identifique el mismo vídeo.
    return parse_qs(parsed.query, keep_blank_values=True).get("v") == [str(video_id)]


def _coincidencia_no_ambigua(datos: dict[str, Any], video_id: Any) -> bool:
    """Valida que el mejor candidato sea único con margen suficiente."""
    resultados = datos.get("resultados")
    if not isinstance(resultados, list):
        return False

    candidatos: dict[str, float] = {}
    for candidato in resultados:
        if not isinstance(candidato, dict):
            continue
        candidato_id = candidato.get("video_id")
        if not candidato_id or candidato.get("version_compatible") is not True:
            continue
        if candidato.get("disponible") is not True:
            continue
        try:
            puntuacion = float(candidato.get("score"))
        except (TypeError, ValueError):
            continue
        if not 0.0 <= puntuacion <= 1.0:
            continue
        candidatos[str(candidato_id)] = max(
            puntuacion, candidatos.get(str(candidato_id), float("-inf"))
        )

    ordenados = sorted(candidatos.items(), key=lambda item: item[1], reverse=True)
    if not ordenados or ordenados[0][0] != str(video_id):
        return False
    if len(ordenados) == 1:
        return True

    margen = ordenados[0][1] - ordenados[1][1]
    return margen >= MARGEN_MINIMO_COINCIDENCIA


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

    if buscar is None:
        # Keep imports of this resolver lightweight for Deezer-only workflows.
        # ytmusicapi is needed only when an actual YTM lookup is requested.
        from youtube_music_search import search_youtube_music

        buscador = search_youtube_music
    else:
        buscador = buscar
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
    if not isinstance(datos, dict):
        resultado["resolucion_ytmusic"] = "respuesta_invalida"
        resultado["diagnostico_ytmusic"] = {
            "titulo_buscado": titulo,
            "artistas_buscados": artistas,
            "isrc": resultado.get("isrc"),
            "duracion_segundos": resultado.get("duracion_segundos"),
            "detalle": "El buscador no devolvió un objeto data válido.",
        }
        return resultado

    # Preserve compact evidence for troubleshooting without exposing full raw
    # provider payloads or weakening the matching rules.
    candidatos = []
    for candidato in datos.get("resultados", [])[:5]:
        if not isinstance(candidato, dict):
            continue
        candidatos.append({
            "titulo": candidato.get("titulo"),
            "artistas": candidato.get("artistas") or [],
            "duracion_segundos": candidato.get("duracion_segundos"),
            "score": candidato.get("score"),
            "title_score": candidato.get("title_score"),
            "artist_score": candidato.get("artist_score"),
            "duration_score": candidato.get("duration_score"),
            "disponible": candidato.get("disponible"),
            "version_compatible": candidato.get("version_compatible"),
            "version_reason": candidato.get("version_reason"),
            "video_id": candidato.get("video_id"),
        })
    resultado["diagnostico_ytmusic"] = {
        "titulo_buscado": datos.get("titulo_publicacion") or titulo,
        "artistas_buscados": datos.get("artistas_buscados") or artistas,
        "isrc": datos.get("isrc") or resultado.get("isrc"),
        "duracion_segundos": resultado.get("duracion_segundos"),
        "umbral": datos.get("umbral"),
        "mejor_puntuacion": datos.get("mejor_puntuacion"),
        "version_reason": datos.get("version_reason"),
        "errores_busqueda": datos.get("errores_busqueda") or [],
        "candidatos": candidatos,
    }

    if not datos.get("encontrado"):
        resultado["resolucion_ytmusic"] = "sin_coincidencia"
        return resultado

    url_ytm = datos.get("youtube_music_url")
    video_id = datos.get("video_id")
    if not _url_ytm_valida(url_ytm, video_id):
        resultado["resolucion_ytmusic"] = "resultado_invalido"
        return resultado

    if not _coincidencia_no_ambigua(datos, video_id):
        resultado["resolucion_ytmusic"] = "coincidencia_ambigua_o_no_verificable"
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
