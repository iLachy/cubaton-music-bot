"""Detector global Deezer para complementar la búsqueda por discografías.

Este módulo es deliberadamente independiente del flujo de publicación:
- no importa bot.py ni Telegram;
- no lee ni escribe archivos de estado;
- no modifica SQLite;
- devuelve candidatos verificados y resultados pendientes para que un
  orquestador posterior decida cómo conservarlos y cuándo revisarlos.

La fecha válida procede exclusivamente de Deezer.
"""
from __future__ import annotations

import re
import time
import unicodedata
from typing import Any, Callable

import requests

from bot_candidate_policy_adapter import evaluar_cancion_bot


DEEZER_API = "https://api.deezer.com"
TIMEOUT = 20
PAGE_SIZE = 25
MAX_PAGES = 3


def normalizar_nombre(valor: Any) -> str:
    """Normaliza un nombre para comparar variantes sin perder el original."""
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto).split())


def variantes_busqueda(nombre: str) -> list[str]:
    """Devuelve variantes conservadoras; no inventa alias fonéticos."""
    original = " ".join(str(nombre or "").split()).strip()
    if not original:
        return []

    variantes = [original]
    if "&" in original:
        variantes.append(re.sub(r"\s*&\s*", " y ", original))
        variantes.append(re.sub(r"\s*&\s*", " and ", original))
    if re.search(r"\s+y\s+", original, flags=re.IGNORECASE):
        variantes.append(re.sub(r"\s+y\s+", " & ", original, flags=re.IGNORECASE))
    if re.search(r"\s+and\s+", original, flags=re.IGNORECASE):
        variantes.append(re.sub(r"\s+and\s+", " & ", original, flags=re.IGNORECASE))

    resultado = []
    vistos = set()
    for variante in variantes:
        clave = normalizar_nombre(variante)
        if clave and clave not in vistos:
            vistos.add(clave)
            resultado.append(variante)
    return resultado


def _api_get(endpoint: str, params: dict | None = None) -> dict:
    """Consulta Deezer y convierte errores de API/transporte en excepciones."""
    ultimo_error = None
    for intento in range(4):
        time.sleep(0.2)
        try:
            respuesta = requests.get(
                f"{DEEZER_API}{endpoint}",
                params=params,
                timeout=TIMEOUT,
                headers={"User-Agent": "CubatonMusicBot/Layer2"},
            )
            if respuesta.status_code == 429 or respuesta.status_code >= 500:
                raise requests.HTTPError(
                    f"HTTP {respuesta.status_code} en {endpoint}"
                )
            respuesta.raise_for_status()
            datos = respuesta.json()
            break
        except (requests.RequestException, ValueError) as error:
            ultimo_error = error
            if intento == 3:
                raise
            time.sleep(float(intento + 1))
    else:
        raise RuntimeError(f"No se pudo consultar Deezer: {ultimo_error}")
    if not isinstance(datos, dict):
        raise ValueError(f"Respuesta Deezer inválida en {endpoint}")
    if datos.get("error"):
        raise RuntimeError(str(datos["error"]))
    return datos


def _consulta_busqueda(
    consulta: str,
    get_json: Callable[[str, dict | None], dict],
    limit: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
    diagnostics: dict | None = None,
) -> list[dict]:
    """Busca páginas sucesivas e informa si el límite pudo truncar resultados."""
    resultados = []
    pages_limit = max(1, int(max_pages))
    for pagina in range(pages_limit):
        datos = get_json(
            "/search",
            {"q": consulta, "limit": int(limit), "index": pagina * int(limit)},
        )
        if not isinstance(datos, dict) or not isinstance(datos.get("data"), list):
            raise ValueError("Deezer devolvió un resultado de búsqueda incompleto.")
        page_items = [item for item in datos["data"] if isinstance(item, dict)]
        resultados.extend(page_items)
        has_next = bool(datos.get("next"))
        if not has_next:
            if diagnostics is not None:
                diagnostics.update({"pages_fetched": pagina + 1, "saturated": False,
                                    "stop_reason": "no_next_page"})
            break
        if len(page_items) < int(limit):
            if diagnostics is not None:
                diagnostics.update({"pages_fetched": pagina + 1, "saturated": False,
                                    "stop_reason": "short_page"})
            break
        if pagina + 1 == pages_limit:
            if diagnostics is not None:
                diagnostics.update({"pages_fetched": pagina + 1, "saturated": True,
                                    "stop_reason": "page_limit_reached"})
    if diagnostics is not None:
        diagnostics["result_count"] = len(resultados)
    return resultados


def _creditos_principales(track: dict) -> list[dict]:
    """Extrae intérpretes principales; excluye productores y otros roles."""
    contributors = track.get("contributors") or []
    principales = [
        item for item in contributors
        if isinstance(item, dict)
        and item.get("name")
        and str(item.get("role") or "Main").casefold() == "main"
    ]
    if principales:
        return principales
    artist = track.get("artist")
    return [artist] if isinstance(artist, dict) and artist.get("name") else []


def _fecha_de_lanzamiento(track: dict) -> str:
    album = track.get("album") or {}
    return str(track.get("release_date") or album.get("release_date") or "").strip()


def _tipo_lanzamiento(track: dict) -> str:
    album = track.get("album") or {}
    record_type = str(album.get("record_type") or "").casefold()
    return {"single": "Single", "ep": "EP", "album": "Album"}.get(record_type, "Single")


def _nombre_aparece_en_creditos(nombre: str, creditos: list[dict]) -> bool:
    """Comprueba evidencia textual conservadora sin aceptar por nombre solamente."""
    objetivo = normalizar_nombre(nombre)
    if not objetivo:
        return False
    conectores = {"y", "and", "el", "la", "los", "las", "de", "del", "the", "un", "una"}
    tokens_objetivo = [
        token for token in objetivo.split()
        if token not in conectores and len(token) > 2
    ]
    tokens_creditos = {
        token
        for item in creditos
        for token in normalizar_nombre(item.get("name")).split()
    }
    return bool(tokens_objetivo) and all(
        token in tokens_creditos for token in tokens_objetivo
    )


def _pendiente(artista: str, track_id: str | None, isrc: str | None,
               motivo: str, titulo: str | None = None) -> dict:
    return {
        "artista_monitorizado": artista,
        "deezer_track_id": track_id,
        "isrc": isrc,
        "titulo": titulo,
        "motivo": motivo,
        "estado": "pending_review",
    }


def _evaluar_track(
    track: dict,
    artista: dict,
    get_json: Callable[[str, dict | None], dict],
    current_year: int | None,
) -> tuple[dict | None, dict | None, str | None]:
    """Hidrata y valida una pista. Nunca acepta coincidencias solo por nombre."""
    raw_id = track.get("id")
    if not raw_id:
        return None, _pendiente(artista["nombre"], None, track.get("isrc"),
                                "deezer_track_id_missing", track.get("title")), None

    detail = get_json(f"/track/{raw_id}", None)
    if not isinstance(detail, dict) or detail.get("error"):
        raise ValueError(f"No se pudo hidratar la pista Deezer {raw_id}")

    contributors = _creditos_principales(detail)
    expected_id = str(artista.get("deezer_id") or "").strip()
    credited_ids = {str(item.get("id")) for item in contributors if item.get("id") is not None}
    if not expected_id:
        return None, _pendiente(artista["nombre"], str(raw_id), detail.get("isrc"),
                                "artist_deezer_id_missing", detail.get("title")), None
    if expected_id not in credited_ids:
        credit_names = [str(item.get("name") or "").strip() for item in contributors]
        if credit_names and not _nombre_aparece_en_creditos(artista["nombre"], contributors):
            return None, None, "search_match_not_in_main_credits"
        return None, _pendiente(artista["nombre"], str(raw_id), detail.get("isrc"),
                                "artist_id_not_confirmed_in_credits", detail.get("title")), None

    credits = [str(item.get("name") or "").strip() for item in contributors]
    credits = [name for name in credits if name]
    album = detail.get("album") or {}
    date = _fecha_de_lanzamiento(detail)
    track_id = str(detail.get("id") or raw_id)
    song = {
        "id": f"deezer:{track_id}",
        "titulo": str(detail.get("title") or track.get("title") or "").strip(),
        "artistas": ", ".join(dict.fromkeys(credits)),
        "artista_monitorizado": artista["nombre"],
        "fuente": "deezer",
        "fecha_lanzamiento_deezer": date,
        "anio": date[:4] if len(date) >= 4 else "",
        "tipo": _tipo_lanzamiento(detail),
        "nombre_publicacion": str(album.get("title") or ""),
        "isrc": detail.get("isrc"),
        "deezer_upc": album.get("upc"),
        "deezer_track_id": track_id,
        "deezer_album_id": str(album.get("id") or "") or None,
        "boton_url": detail.get("link") or track.get("link"),
        "portada_url": album.get("cover_xl") or album.get("cover_big"),
        "duracion_segundos": detail.get("duration"),
    }
    if not song["titulo"]:
        return None, _pendiente(artista["nombre"], track_id, detail.get("isrc"),
                                "track_title_missing"), None

    decision = evaluar_cancion_bot(
        song,
        artista["nombre"],
        current_year=current_year,
    )
    if decision["decision"] == "incluir":
        song["verificacion_capa_2"] = {
            "artist_id_confirmed": True,
            "credit_names": credits,
            "policy_reason": decision["motivo"],
        }
        return song, None, None
    if decision["decision"] == "revision_manual":
        return None, _pendiente(
            artista["nombre"], track_id, detail.get("isrc"),
            decision["motivo"], song["titulo"],
        ), None
    return None, None, decision["motivo"]


def buscar_lanzamientos_globales(
    artistas: list[dict],
    *,
    get_json: Callable[[str, dict | None], dict] | None = None,
    current_year: int | None = None,
    limit: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
) -> dict:
    """Ejecuta una pasada global de solo lectura sobre los nombres monitorizados.

    Devuelve:
      candidates: lanzamientos con ID Deezer y créditos/fecha validados.
      pending: resultados ambiguos o incompletos para revisión posterior.
      excluded: duplicados o lanzamientos descartados por política.
      errors: fallos por artista/consulta, sin convertirlos en falsos negativos.
    """
    getter = get_json or _api_get
    candidates = []
    pending = []
    excluded = []
    errors = []
    seen_track_ids = set()
    query_diagnostics = []

    for artist in artistas:
        seen_artist_track_ids = set()
        seen_isrcs = {}
        name = str(artist.get("nombre") or "").strip()
        if not name:
            continue
        for variant in variantes_busqueda(name):
            query = f'artist:"{variant.replace(chr(34), "")}"'
            query_info = {"artista": name, "consulta": query}
            try:
                results = _consulta_busqueda(
                    query, getter, limit, max_pages, diagnostics=query_info
                )
                query_diagnostics.append(query_info)
            except Exception as error:
                query_info.update({"pages_fetched": 0, "result_count": 0,
                                   "saturated": False, "stop_reason": "error"})
                query_diagnostics.append(query_info)
                errors.append({
                    "artista": name,
                    "consulta": query,
                    "error": f"{type(error).__name__}: {error}",
                })
                continue

            for result in results:
                result_id = str(result.get("id") or "").strip()
                if not result_id:
                    pending.append(_pendiente(
                        name, None, result.get("isrc"),
                        "search_result_without_track_id", result.get("title"),
                    ))
                    continue
                if result_id in seen_artist_track_ids:
                    continue
                seen_artist_track_ids.add(result_id)
                seen_track_ids.add(result_id)

                try:
                    candidate, review, exclusion = _evaluar_track(
                        result, artist, getter, current_year
                    )
                except Exception as error:
                    errors.append({
                        "artista": name,
                        "deezer_track_id": result_id,
                        "error": f"{type(error).__name__}: {error}",
                    })
                    continue

                if review:
                    pending.append(review)
                    continue
                if exclusion:
                    excluded.append({
                        "artista": name,
                        "deezer_track_id": result_id,
                        "motivo": exclusion,
                    })
                    continue
                if not candidate:
                    continue

                isrc = str(candidate.get("isrc") or "").strip().upper()
                if isrc and isrc in seen_isrcs:
                    excluded.append({
                        "artista": name,
                        "deezer_track_id": result_id,
                        "motivo": "duplicate_isrc",
                        "duplicate_of": seen_isrcs[isrc],
                    })
                    continue
                if isrc:
                    seen_isrcs[isrc] = result_id
                candidates.append(candidate)

    return {
        "candidates": candidates,
        "pending": pending,
        "excluded": excluded,
        "errors": errors,
        "stats": {
            "artists_scanned": len(artistas),
            "unique_search_track_ids": len(seen_track_ids),
            "verified_candidates": len(candidates),
            "pending_review": len(pending),
            "excluded": len(excluded),
            "errors": len(errors),
            "search_queries": len(query_diagnostics),
            "search_pages_fetched": sum(item.get("pages_fetched", 0) for item in query_diagnostics),
            "saturated_queries": sum(bool(item.get("saturated")) for item in query_diagnostics),
        },
        "query_diagnostics": query_diagnostics,
    }
