"""Compara los detectores Deezer por perfil y por búsqueda global.

Auditoría estrictamente de solo lectura: no carga estado persistente, no escribe
en state/, no inicializa publicación ni contacta con Telegram. El único archivo
que puede generar es el informe solicitado explícitamente por --output.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from typing import Any, Callable
from urllib.parse import urlparse
from unittest.mock import patch

import requests

import bot
from artists import ARTISTAS
from deezer_global_discovery import buscar_lanzamientos_globales, normalizar_nombre


def _track_id(song: dict[str, Any]) -> str:
    value = song.get("deezer_track_id") or song.get("id") or ""
    value = str(value).strip()
    return value.removeprefix("deezer:")


def _artist_key(value: Any) -> str:
    return normalizar_nombre(value)


def _association_key(song: dict[str, Any], artist_field: str) -> tuple[str, str] | None:
    artist = _artist_key(song.get(artist_field))
    track_id = _track_id(song)
    if not artist or not track_id:
        return None
    return artist, track_id


def _summary(song: dict[str, Any], artist_field: str) -> dict[str, Any]:
    return {
        "artista_monitorizado": song.get(artist_field),
        "titulo": song.get("titulo") or song.get("title"),
        "artistas": song.get("artistas") or song.get("artists"),
        "fecha_lanzamiento_deezer": song.get("fecha_lanzamiento_deezer"),
        "deezer_track_id": _track_id(song) or None,
        "isrc": song.get("isrc"),
        "deezer_url": song.get("boton_url") or song.get("link"),
    }


def comparar_detectores(
    legacy_songs: list[dict[str, Any]],
    global_songs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compara asociaciones artista+track ID; no colapsa colaboraciones."""
    legacy_by_key = {}
    global_by_key = {}
    for song in legacy_songs:
        key = _association_key(song, "artista_monitorizado")
        if key:
            legacy_by_key.setdefault(key, song)
    for song in global_songs:
        key = _association_key(song, "artista_monitorizado")
        if key:
            global_by_key.setdefault(key, song)

    legacy_keys = set(legacy_by_key)
    global_keys = set(global_by_key)
    global_only = sorted(global_keys - legacy_keys)
    profile_only = sorted(legacy_keys - global_keys)
    overlap = sorted(legacy_keys & global_keys)

    return {
        "legacy_associations": len(legacy_keys),
        "global_associations": len(global_keys),
        "overlap": len(overlap),
        "global_only": [
            _summary(global_by_key[key], "artista_monitorizado")
            for key in global_only
        ],
        "profile_only": [
            _summary(legacy_by_key[key], "artista_monitorizado")
            for key in profile_only
        ],
        "overlap_examples": [
            _summary(global_by_key[key], "artista_monitorizado")
            for key in overlap[:100]
        ],
        "overlap_examples_omitted": max(0, len(overlap) - 100),
    }



def _medir_discoverer(discoverer: Callable, *args, **kwargs):
    """Mide duración y peticiones HTTP Deezer sin alterar el resultado."""
    calls = []
    original_get = requests.get

    def counted_get(url, *request_args, **request_kwargs):
        endpoint = urlparse(str(url)).path
        started = perf_counter()
        failed = False
        try:
            response = original_get(url, *request_args, **request_kwargs)
            failed = int(getattr(response, "status_code", 200)) >= 400
            return response
        except Exception:
            failed = True
            raise
        finally:
            calls.append({
                "endpoint": endpoint,
                "elapsed_seconds": perf_counter() - started,
                "failed": failed,
            })

    started = perf_counter()
    with patch("requests.get", side_effect=counted_get):
        result = discoverer(*args, **kwargs)
    elapsed = perf_counter() - started

    endpoint_counts = Counter()
    for call in calls:
        parts = call["endpoint"].strip("/").split("/")
        if len(parts) == 3 and parts[0] == "artist" and parts[2] == "albums":
            key = "artist_albums"
        elif len(parts) == 3 and parts[0] == "album" and parts[2] == "tracks":
            key = "album_tracks"
        elif len(parts) == 2 and parts[0] == "album":
            key = "album_detail"
        elif len(parts) == 2 and parts[0] == "track":
            key = "track_detail"
        elif call["endpoint"] == "/search":
            key = "track_search"
        else:
            key = "other"
        endpoint_counts[key] += 1

    return result, {
        "elapsed_seconds": round(elapsed, 3),
        "api_requests": len(calls),
        "api_request_seconds": round(
            sum(call["elapsed_seconds"] for call in calls), 3
        ),
        "api_failures": sum(call["failed"] for call in calls),
        "api_endpoints": dict(sorted(endpoint_counts.items())),
    }


def _sumar_metricas(total: dict, current: dict) -> None:
    total["elapsed_seconds"] += current["elapsed_seconds"]
    total["api_requests"] += current["api_requests"]
    total["api_request_seconds"] += current["api_request_seconds"]
    total["api_failures"] += current["api_failures"]
    for endpoint, count in current["api_endpoints"].items():
        total["api_endpoints"][endpoint] += count


def _serializar_metricas(metrics: dict) -> dict:
    return {
        "elapsed_seconds": round(metrics["elapsed_seconds"], 3),
        "api_requests": metrics["api_requests"],
        "api_request_seconds": round(metrics["api_request_seconds"], 3),
        "api_failures": metrics["api_failures"],
        "api_endpoints": dict(sorted(metrics["api_endpoints"].items())),
    }


def ejecutar_auditoria(
    artists: list[dict[str, Any]] | None = None,
    *,
    legacy_discoverer: Callable | None = None,
    global_discoverer: Callable | None = None,
    current_year: int | None = None,
) -> dict[str, Any]:
    roster = [dict(item) for item in (ARTISTAS if artists is None else artists)]
    year = current_year or datetime.now(timezone.utc).year
    legacy_discoverer = legacy_discoverer or bot.buscar_lanzamientos_deezer
    global_discoverer = global_discoverer or buscar_lanzamientos_globales

    searchable = [
        artist for artist in roster
        if str(artist.get("deezer_id") or "").strip().isdigit()
    ]
    no_profile = [
        str(artist.get("nombre") or "Sin nombre")
        for artist in roster
        if not str(artist.get("deezer_id") or "").strip().isdigit()
    ]

    legacy_songs: list[dict[str, Any]] = []
    legacy_status: dict[str, dict[str, Any]] = {}
    legacy_api_cache = bot.DeezerResponseCache()
    legacy_metrics = {
        "elapsed_seconds": 0.0,
        "api_requests": 0,
        "api_request_seconds": 0.0,
        "api_failures": 0,
        "api_endpoints": Counter(),
    }
    for artist in searchable:
        name = str(artist["nombre"])
        captured = io.StringIO()
        try:
            with contextlib.redirect_stdout(captured):
                songs, artist_metrics = _medir_discoverer(
                    legacy_discoverer, artist, set(),
                    **({"api_cache": legacy_api_cache}
                       if legacy_discoverer is bot.buscar_lanzamientos_deezer
                       else {})
                )
            songs = list(songs or [])
            legacy_songs.extend(songs)
            _sumar_metricas(legacy_metrics, artist_metrics)
            diagnostics = [
                line.strip() for line in captured.getvalue().splitlines()
                if "ERROR" in line.upper() or "NO SE PUDO LEER" in line.upper()
            ]
            legacy_status[name] = {
                "status": "error" if diagnostics else "ok",
                "candidate_associations": len(songs),
                "api_requests": artist_metrics["api_requests"],
                "elapsed_seconds": artist_metrics["elapsed_seconds"],
                "diagnostics": diagnostics[:10],
            }
        except Exception as error:
            legacy_status[name] = {
                "status": "error",
                "candidate_associations": 0,
                "api_requests": 0,
                "elapsed_seconds": 0.0,
                "diagnostics": [f"{type(error).__name__}: {error}"],
            }

    global_result, global_metrics = _medir_discoverer(
        global_discoverer, searchable, current_year=year
    )
    global_songs = list(global_result.get("candidates") or [])
    comparison = comparar_detectores(legacy_songs, global_songs)

    per_artist = {}
    for artist in searchable:
        name = str(artist["nombre"])
        legacy_count = sum(
            _artist_key(song.get("artista_monitorizado")) == _artist_key(name)
            for song in legacy_songs
        )
        global_count = sum(
            _artist_key(song.get("artista_monitorizado")) == _artist_key(name)
            for song in global_songs
        )
        per_artist[name] = {
            "legacy_profile_candidates": legacy_count,
            "global_search_candidates": global_count,
            "legacy_status": legacy_status.get(name, {}).get("status", "unknown"),
            "legacy_diagnostics": legacy_status.get(name, {}).get("diagnostics", []),
            "legacy_api_requests": legacy_status.get(name, {}).get("api_requests", 0),
            "legacy_elapsed_seconds": legacy_status.get(name, {}).get("elapsed_seconds", 0.0),
        }

    unique_track_ids = {
        _track_id(song) for song in global_songs if _track_id(song)
    }
    return {
        "mode": "read_only_comparison",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "year": year,
        "roster": {
            "configured_artists": len(roster),
            "artists_with_valid_deezer_id": len(searchable),
            "artists_without_valid_deezer_id": no_profile,
        },
        "method": {
            "legacy": "artist Deezer ID -> album IDs -> individual tracklists via bot.buscar_lanzamientos_deezer; tracks remain separate candidates",
            "layer_2": "global Deezer track search by monitored artist name and conservative name variants",
            "comparison_key": "normalized monitored artist name + Deezer track ID",
            "date_authority": "Deezer release_date only",
            "state": "not read or written; each detector uses in-memory deduplication only",
        },
        "summary": {
            "legacy_candidate_associations": comparison["legacy_associations"],
            "global_candidate_associations": comparison["global_associations"],
            "overlap": comparison["overlap"],
            "global_only": len(comparison["global_only"]),
            "profile_only": len(comparison["profile_only"]),
            "global_unique_deezer_track_ids": len(unique_track_ids),
            "global_pending_review": len(global_result.get("pending") or []),
            "global_excluded": len(global_result.get("excluded") or []),
            "global_errors": len(global_result.get("errors") or []),
            "global_search_queries": (global_result.get("stats") or {}).get("search_queries", 0),
            "global_search_pages_fetched": (global_result.get("stats") or {}).get("search_pages_fetched", 0),
            "global_saturated_queries": (global_result.get("stats") or {}).get("saturated_queries", 0),
            "legacy_artists_with_errors": sum(
                item["status"] == "error" for item in legacy_status.values()
            ),
            "legacy_api_requests": legacy_metrics["api_requests"],
            "global_api_requests": global_metrics["api_requests"],
            "legacy_elapsed_seconds": round(legacy_metrics["elapsed_seconds"], 3),
            "global_elapsed_seconds": global_metrics["elapsed_seconds"],
        },
        "per_artist": per_artist,
        "comparison": comparison,
        "global_pending_review": global_result.get("pending") or [],
        "global_excluded": global_result.get("excluded") or [],
        "global_errors": global_result.get("errors") or [],
        "global_stats": global_result.get("stats") or {},
        "global_query_diagnostics": global_result.get("query_diagnostics") or [],
        "performance": {
            "measurement": "wall-clock duration and HTTP requests observed during each detector; retries count as separate requests",
            "album_id_discovery": {
                **_serializar_metricas(legacy_metrics),
                "response_cache_entries": len(legacy_api_cache),
                "response_cache_hits": legacy_api_cache.hits,
            },
            "global_track_search": global_metrics,
        },
        "guarantees": {
            "telegram_contacted": False,
            "publication_functions_called": False,
            "production_state_read": False,
            "production_state_written": False,
            "sqlite_read_or_written": False,
            "fpsms_touched": False,
            "production_workflows_triggered": False,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=None)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    output = args.output.resolve()
    if "state" in output.parts:
        parser.error("El informe no puede guardarse dentro de state/.")

    report = ejecutar_auditoria(current_year=args.year)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    summary = report["summary"]
    print("AUDITORÍA COMPARATIVA DEEZER — SOLO LECTURA")
    print(f"Roster configurado: {report['roster']['configured_artists']}")
    print(f"Artistas con Deezer ID: {report['roster']['artists_with_valid_deezer_id']}")
    print(f"Sin Deezer ID: {', '.join(report['roster']['artists_without_valid_deezer_id']) or 'ninguno'}")
    print(f"Detector por perfil: {summary['legacy_candidate_associations']}")
    print(f"Capa 2 global: {summary['global_candidate_associations']}")
    print(f"Coincidencias: {summary['overlap']}")
    print(f"Solo Capa 2: {summary['global_only']}")
    print(f"Solo perfiles: {summary['profile_only']}")
    print(f"Pendientes de revisión: {summary['global_pending_review']}")
    print(f"Errores globales: {summary['global_errors']}")
    print(f"Consultas globales: {summary['global_search_queries']}")
    print(f"Páginas consultadas: {summary['global_search_pages_fetched']}")
    print(f"Consultas truncadas por límite: {summary['global_saturated_queries']}")
    print("MÉTRICAS DE EFICIENCIA (peticiones HTTP / segundos)")
    print(
        "Descubrimiento por Album ID: "
        f"{summary['legacy_api_requests']} / {summary['legacy_elapsed_seconds']}"
    )
    print(
        "Búsqueda global por Track ID: "
        f"{summary['global_api_requests']} / {summary['global_elapsed_seconds']}"
    )
    print(f"Informe: {output}")
    print("Telegram no contactado; estado persistente no leído ni modificado.")
    return 1 if summary["global_errors"] or summary["legacy_artists_with_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
