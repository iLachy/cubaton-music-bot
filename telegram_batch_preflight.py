#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only preflight for a curated Telegram batch manifest.

This module never imports the bot/publisher, never calls Telegram, and never
reads or writes production state. Preview URLs are deliberately checked at
execution time because Apple Music/Deezer preview URLs may expire.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import requests

EXPECTED_TRACKS = 51
REQUIRED_COLUMNS = {
    "orden_publicacion", "fecha_lanzamiento", "creditos_deezer", "titulo",
    "deezer_track_id", "deezer_album_id", "orden_pista", "youtube_music", "deezer", "portada_url",
    "preview_fuente", "preview_url", "preview_track_id_candidato",
    "preview_seleccion", "preview_validacion",
}
AUDIO_TYPES = ("audio/", "application/octet-stream", "binary/octet-stream")


class PreflightError(Exception):
    pass


def _https_url(value: str, field: str, row_number: int) -> None:
    parsed = urlparse((value or "").strip())
    if parsed.scheme != "https" or not parsed.netloc:
        raise PreflightError(f"Fila {row_number}: {field} no es una URL HTTPS válida.")


def _is_audio(content: bytes, content_type: str) -> bool:
    mime = (content_type or "").split(";", 1)[0].strip().lower()
    signature_ok = (
        content.startswith(b"ID3")
        or (len(content) > 1 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0)
        or (len(content) > 8 and content[4:8] == b"ftyp")
        or content.startswith(b"\x00\x00\x00\x18ftyp")
    )
    return signature_ok and (not mime or any(mime.startswith(t) for t in AUDIO_TYPES))


def load_manifest(path: Path) -> list[dict]:
    if not path.is_file():
        raise PreflightError(f"No existe el manifiesto: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
        if missing:
            raise PreflightError("Faltan columnas obligatorias: " + ", ".join(sorted(missing)))
        rows = list(reader)
    if len(rows) != EXPECTED_TRACKS:
        raise PreflightError(f"Se esperaban {EXPECTED_TRACKS} canciones; se encontraron {len(rows)}.")
    return rows


def validate_manifest(rows: list[dict]) -> None:
    orders, track_ids, dates = [], [], []
    for n, row in enumerate(rows, 2):
        try:
            order = int(row["orden_publicacion"])
            release_date = date.fromisoformat(row["fecha_lanzamiento"].strip())
        except (TypeError, ValueError):
            raise PreflightError(f"Fila {n}: orden o fecha de lanzamiento inválidos.")
        orders.append(order)
        dates.append(release_date)
        track_id = (row.get("deezer_track_id") or "").strip()
        if not track_id or not re.fullmatch(r"\d+", track_id):
            raise PreflightError(f"Fila {n}: deezer_track_id ausente o inválido.")
        track_ids.append(track_id)
        for column in ("youtube_music", "deezer", "portada_url", "preview_url"):
            _https_url(row.get(column, ""), column, n)
        if not (row.get("titulo") or "").strip() or not (row.get("creditos_deezer") or "").strip():
            raise PreflightError(f"Fila {n}: título o créditos vacíos.")
        if not (row.get("preview_fuente") or "").strip():
            raise PreflightError(f"Fila {n}: fuente de preview vacía.")
        if not (row.get("preview_seleccion") or "").strip():
            raise PreflightError(f"Fila {n}: selección de preview sin documentar.")
        if not (row.get("preview_track_id_candidato") or "").strip():
            raise PreflightError(f"Fila {n}: falta el ID del candidato de preview.")
    if orders != list(range(1, EXPECTED_TRACKS + 1)):
        raise PreflightError("El orden debe ser consecutivo del 1 al 51.")
    if len(set(track_ids)) != EXPECTED_TRACKS:
        raise PreflightError("Hay Deezer track IDs duplicados.")
    if dates != sorted(dates):
        raise PreflightError("Las canciones no están ordenadas cronológicamente.")
    album_positions = {}
    for n, row in enumerate(rows, 2):
        album_id = (row.get("deezer_album_id") or "").strip()
        track_order = (row.get("orden_pista") or "").strip()
        if album_id and track_order:
            try:
                position = int(track_order)
            except ValueError:
                raise PreflightError(f"Fila {n}: orden_pista inválido.")
            album_positions.setdefault(album_id, []).append(position)
    for album_id, positions in album_positions.items():
        if positions != sorted(positions):
            raise PreflightError(f"El orden de pistas del álbum {album_id} no se conserva.")


def validate_previews(rows: list[dict], timeout: int = 30, session=None) -> list[dict]:
    client = session or requests
    results = []
    for index, row in enumerate(rows, 1):
        url = row["preview_url"].strip()
        try:
            response = client.get(
                url, headers={"User-Agent": "Mozilla/5.0"},
                timeout=timeout, allow_redirects=True,
            )
            response.raise_for_status()
            content = response.content or b""
            mime = response.headers.get("Content-Type", "")
            valid = len(content) > 1024 and _is_audio(content, mime)
            results.append({
                "orden": index,
                "deezer_track_id": row["deezer_track_id"],
                "titulo": row["titulo"],
                "fuente": row["preview_fuente"],
                "http_status": response.status_code,
                "bytes": len(content),
                "content_type": mime,
                "valido": valid,
                "error": None if valid else "La respuesta no parece un archivo de audio válido.",
            })
        except requests.RequestException as exc:
            results.append({
                "orden": index,
                "deezer_track_id": row["deezer_track_id"],
                "titulo": row["titulo"],
                "fuente": row["preview_fuente"],
                "http_status": None,
                "bytes": 0,
                "content_type": "",
                "valido": False,
                "error": f"{type(exc).__name__}: {exc}",
            })
    return results


def run(manifest: Path, output: Path, session=None) -> dict:
    rows = load_manifest(manifest)
    validate_manifest(rows)
    previews = validate_previews(rows, session=session)
    valid_count = sum(item["valido"] for item in previews)
    report = {
        "ok": valid_count == EXPECTED_TRACKS,
        "modo": "preflight_read_only",
        "telegram_calls": 0,
        "production_state_access": False,
        "total_canciones": len(rows),
        "previews_validos": valid_count,
        "previews_fallidos": EXPECTED_TRACKS - valid_count,
        "publicacion_habilitada": False,
        "resultados": previews,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Validación previa, solo lectura, de un lote de Telegram.")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output", default=Path("telegram-batch-preflight.json"), type=Path)
    args = parser.parse_args()
    try:
        report = run(args.manifest, args.output)
    except PreflightError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({k: v for k, v in report.items() if k != "resultados"}, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
