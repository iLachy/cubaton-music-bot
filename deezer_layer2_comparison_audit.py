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
from typing import Any, Callable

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
    for artist in searchable:
        name = str(artist["nombre"])
        captured = io.StringIO()
        try:
            with contextlib.redirect_stdout(captured):
                songs = legacy_discoverer(artist, set())
            songs = list(songs or [])
            legacy_songs.extend(songs)
            diagnostics = [
                line.strip() for line in captured.getvalue().splitlines()
                if "ERROR" in line.upper() or "NO SE PUDO LEER" in line.upper()
            ]
            legacy_status[name] = {
                "status": "error" if diagnostics else "ok",
                "candidate_associations": len(songs),
                "diagnostics": diagnostics[:10],
            }
        except Exception as error:
            legacy_status[name] = {
                "status": "error",
                "candidate_associations": 0,
                "diagnostics": [f"{type(error).__name__}: {error}"],
            }

    global_result = global_discoverer(searchable, current_year=year)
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
            "legacy": "artist profile albums and tracklists via bot.buscar_lanzamientos_deezer",
            "layer_2": "global Deezer search by monitored artist name and conservative name variants",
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
        },
        "per_artist": per_artist,
        "comparison": comparison,
        "global_pending_review": global_result.get("pending") or [],
        "global_excluded": global_result.get("excluded") or [],
        "global_errors": global_result.get("errors") or [],
        "global_stats": global_result.get("stats") or {},
        "global_query_diagnostics": global_result.get("query_diagnostics") or [],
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
    print(f"Informe: {output}")
    print("Telegram no contactado; estado persistente no leído ni modificado.")
    return 1 if summary["global_errors"] or summary["legacy_artists_with_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
