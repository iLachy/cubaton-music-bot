#!/usr/bin/env python3
"""Auditoría manual de previews Apple Music -> Deezer. Solo lectura."""
from __future__ import annotations

import argparse
import csv
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from apple_music_search import (
    MATCH_THRESHOLD,
    artist_similarity,
    normalize_isrc,
    search_apple_music,
    title_similarity,
    version_compatibility,
)

DEEZER_API = "https://api.deezer.com"
TIMEOUT = 25
MIN_AUDIO_BYTES = 1024
APPLE_MARGIN = 0.05


def load_tracks(path: Path) -> list[dict[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = payload.get("pistas")
    if payload.get("modo") != "solo_lectura" or not isinstance(rows, list):
        raise ValueError("El archivo no es un informe de coincidencias YTM válido.")
    tracks = []
    seen = set()
    for row in rows:
        track = row.get("deezer") if isinstance(row, dict) else None
        if not isinstance(track, dict):
            raise ValueError("Una entrada no contiene metadatos Deezer.")
        track_id = str(track.get("deezer_track_id") or "").strip()
        if not track_id or track_id in seen:
            raise ValueError("Falta un ID Deezer o hay IDs duplicados.")
        if not track.get("titulo") or not track.get("artistas"):
            raise ValueError(f"Metadatos incompletos para la pista Deezer {track_id}.")
        seen.add(track_id)
        tracks.append(dict(track))
    if len(tracks) != 51:
        raise ValueError(f"Se esperaban 51 pistas únicas; se recibieron {len(tracks)}.")
    return tracks


def _json_get(session: requests.Session, url: str, params=None) -> dict[str, Any]:
    response = session.get(url, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError(f"Respuesta API inválida: {payload}")
    return payload


def _artist_list(track: dict[str, Any]) -> list[str]:
    values = track.get("artistas") or []
    if isinstance(values, str):
        values = [part.strip() for part in values.split(",") if part.strip()]
    return [str(value).strip() for value in values if str(value).strip()]


def _validate_audio(session: requests.Session, url: str) -> dict[str, Any]:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("La URL del preview no es HTTPS válida.")
    response = session.get(url, timeout=40)
    response.raise_for_status()
    content = response.content or b""
    content_type = response.headers.get("Content-Type", "").split(";")[0].lower()
    if len(content) < MIN_AUDIO_BYTES:
        raise ValueError(f"Audio vacío o demasiado corto ({len(content)} bytes).")
    signature_ok = (
        content[4:8] == b"ftyp"
        or content[:3] == b"ID3"
        or (len(content) > 1 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0)
        or content[:4] == b"OggS"
    )
    if not content_type.startswith("audio/") and not signature_ok:
        raise ValueError(f"El recurso descargado no parece audio ({content_type or 'MIME ausente'}).")
    return {
        "http_status": response.status_code,
        "content_type": content_type or None,
        "bytes_validacion": len(content),
        "firma_audio": signature_ok,
    }


def _apple_candidates(track: dict[str, Any], isrc: str, duration: int) -> tuple[list[dict], list[str]]:
    result = search_apple_music(
        track["titulo"], _artist_list(track), isrc=isrc,
        duration_seconds=duration or None, country="us",
    )
    data = result.get("data") or {}
    errors = [str(item.get("error")) for item in data.get("errores_busqueda", [])]
    eligible = [
        item for item in data.get("resultados", [])
        if item.get("preview_url")
        and item.get("version_compatible") is True
        and float(item.get("score") or 0) >= MATCH_THRESHOLD
        and (float(item.get("artist_score") or 0) >= 0.50 or item.get("isrc_match") is True)
    ]
    eligible.sort(
        key=lambda item: (bool(item.get("isrc_match")), float(item.get("score") or 0)),
        reverse=True,
    )
    return eligible, errors


def _deezer_candidates(session: requests.Session, track: dict[str, Any], duration: int) -> tuple[list[dict], list[str]]:
    credits = _artist_list(track)
    title = str(track.get("titulo") or "")
    if not credits:
        return [], ["No hay créditos Deezer para buscar."]
    queries = [
        f'artist:"{credits[0]}" track:"{title}"',
        f'{title} {" ".join(credits)}',
    ]
    found: dict[str, dict] = {}
    errors = []
    for query in queries:
        try:
            payload = _json_get(session, f"{DEEZER_API}/search", {"q": query, "limit": 25})
            for item in payload.get("data") or []:
                if isinstance(item, dict) and item.get("id") and item.get("preview"):
                    found[str(item["id"])] = item
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    eligible = []
    for item in found.values():
        candidate_artists = [(item.get("artist") or {}).get("name", "")]
        title_score = title_similarity(title, item.get("title") or "")
        artist_score = artist_similarity(credits, candidate_artists)
        version_ok, *_ = version_compatibility(title, item.get("title") or "")
        candidate_duration = item.get("duration")
        try:
            duration_delta = abs(int(candidate_duration) - int(duration)) if duration and candidate_duration else None
        except (TypeError, ValueError):
            duration_delta = None
        if version_ok and title_score >= 0.95 and artist_score >= 0.65 and (
            duration_delta is None or duration_delta <= 15
        ):
            eligible.append({
                "track_id": str(item["id"]),
                "titulo": item.get("title"),
                "artista": (item.get("artist") or {}).get("name"),
                "album": (item.get("album") or {}).get("title"),
                "duracion_segundos": candidate_duration,
                "preview_url": item.get("preview"),
                "deezer_url": item.get("link"),
                "title_score": round(title_score, 4),
                "artist_score": round(artist_score, 4),
                "duration_delta_segundos": duration_delta,
            })
    eligible.sort(key=lambda item: (
        item["duration_delta_segundos"] is not None,
        -(item["duration_delta_segundos"] or 0),
        item["title_score"],
        item["artist_score"],
    ), reverse=True)
    return eligible, errors


def audit_track(track: dict[str, Any], session: requests.Session | None = None) -> dict[str, Any]:
    session = session or requests.Session()
    track_id = str(track["deezer_track_id"])
    base = {
        "deezer": dict(track),
        "deezer_track_id": track_id,
        "estado": "error",
        "fuente_preview": None,
        "preview_url": None,
        "validacion_audio": None,
        "apple_music": {"estado": "no_consultado", "candidatos": [], "errores": []},
        "deezer_preview": {"estado": "no_consultado", "candidatos": [], "errores": []},
    }
    try:
        detail = _json_get(session, f"{DEEZER_API}/track/{track_id}")
        isrc = normalize_isrc(detail.get("isrc"))
        try:
            duration = int(detail.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        base["deezer_enriquecimiento"] = {
            "isrc": isrc or None, "duracion_segundos": duration or None,
        }
    except Exception as exc:
        isrc, duration = "", 0
        base["deezer_enriquecimiento"] = {"error": f"{type(exc).__name__}: {exc}"}

    apple, apple_errors = _apple_candidates(track, isrc, duration)
    base["apple_music"] = {
        "estado": "coincidencia" if apple else ("error" if apple_errors else "sin_preview_coincidente"),
        "candidatos": apple[:10], "errores": apple_errors,
    }
    chosen = None
    if apple:
        top = apple[0]
        second = apple[1] if len(apple) > 1 else None
        margin = float(top.get("score") or 0) - float(second.get("score") or 0) if second else None
        if second and margin < APPLE_MARGIN and not top.get("isrc_match"):
            base["apple_music"]["estado"] = "ambiguo"
        else:
            chosen = ("Apple Music", top["preview_url"], top)
    if chosen is None:
        deezer, deezer_errors = _deezer_candidates(session, track, duration)
        base["deezer_preview"] = {
            "estado": "coincidencia" if deezer else ("error" if deezer_errors else "sin_preview_coincidente"),
            "candidatos": deezer[:10], "errores": deezer_errors,
        }
        if len(deezer) == 1:
            chosen = ("Deezer", deezer[0]["preview_url"], deezer[0])
        elif len(deezer) > 1:
            best = deezer[0]
            second = deezer[1]
            if best.get("duration_delta_segundos") != second.get("duration_delta_segundos"):
                chosen = ("Deezer", best["preview_url"], best)
            else:
                base["deezer_preview"]["estado"] = "ambiguo"

    if chosen:
        source, url, candidate = chosen
        try:
            validation = _validate_audio(session, url)
            base.update({
                "estado": "preview_validado",
                "fuente_preview": source,
                "preview_url": url,
                "candidato_seleccionado": candidate,
                "validacion_audio": validation,
            })
        except Exception as exc:
            base["validacion_audio"] = {"error": f"{type(exc).__name__}: {exc}"}
            # Si el recurso de Apple falla al descargarse/validarse, intentar Deezer.
            if source == "Apple Music":
                deezer, deezer_errors = _deezer_candidates(session, track, duration)
                base["deezer_preview"] = {
                    "estado": "coincidencia" if deezer else ("error" if deezer_errors else "sin_preview_coincidente"),
                    "candidatos": deezer[:10], "errores": deezer_errors,
                }
                if len(deezer) == 1:
                    fallback = deezer[0]
                elif len(deezer) > 1 and deezer[0].get("duration_delta_segundos") != deezer[1].get("duration_delta_segundos"):
                    fallback = deezer[0]
                else:
                    fallback = None
                if fallback:
                    try:
                        fallback_validation = _validate_audio(session, fallback["preview_url"])
                        base.update({
                            "estado": "preview_validado",
                            "fuente_preview": "Deezer",
                            "preview_url": fallback["preview_url"],
                            "candidato_seleccionado": fallback,
                            "validacion_audio": fallback_validation,
                        })
                    except Exception as fallback_exc:
                        base.update({
                            "estado": "preview_url_invalida",
                            "fuente_preview": "Deezer",
                            "preview_url": fallback["preview_url"],
                            "candidato_seleccionado": fallback,
                            "validacion_audio": {"error": f"{type(fallback_exc).__name__}: {fallback_exc}"},
                        })
                else:
                    base.update({
                        "estado": "preview_url_invalida",
                        "fuente_preview": source,
                        "preview_url": url,
                        "candidato_seleccionado": candidate,
                    })
            else:
                base.update({
                    "estado": "preview_url_invalida",
                    "fuente_preview": source,
                    "preview_url": url,
                    "candidato_seleccionado": candidate,
                })
    elif base["apple_music"]["estado"] == "error" and base["deezer_preview"]["estado"] == "error":
        base["estado"] = "error"
    elif base["apple_music"]["estado"] == "ambiguo" or base["deezer_preview"]["estado"] == "ambiguo":
        base["estado"] = "coincidencia_ambigua"
    else:
        base["estado"] = "sin_preview"
    return base


def run_audit(input_path: Path, output_dir: Path, pause_seconds: float = 0.25) -> dict[str, Any]:
    tracks = load_tracks(input_path)
    session = requests.Session()
    session.headers.update({"User-Agent": "CubatonMusicBot-PreviewAudit/1.0"})
    results = []
    for index, track in enumerate(tracks):
        results.append(audit_track(track, session))
        if pause_seconds and index < len(tracks) - 1:
            time.sleep(pause_seconds)
    counts = Counter(item["estado"] for item in results)
    report = {
        "modo": "solo_lectura",
        "generado_utc": datetime.now(timezone.utc).isoformat(),
        "fuente": str(input_path),
        "reglas": {
            "prioridad": "Apple Music primero; Deezer solo si Apple no ofrece una coincidencia fiable con preview.",
            "coincidencia_apple": f"versión compatible, score >= {MATCH_THRESHOLD}, artista >= 0.50 o ISRC exacto; margen mínimo {APPLE_MARGIN} salvo ISRC exacto.",
            "coincidencia_deezer": "título casi exacto, crédito de artista compatible, versión compatible y duración a no más de 15 s cuando esté disponible; varias coincidencias equivalentes se marcan ambiguas.",
            "validacion": "descarga temporal del preview; exige HTTPS, respuesta HTTP correcta, contenido > 1 KB y MIME/firma de audio.",
            "seguridad": "no importa bot.py/config.py; no accede a Telegram ni a archivos de estado/configuración de producción; no modifica metadatos Deezer.",
        },
        "resumen": {
            "pistas_auditadas": len(results),
            "preview_validado": counts.get("preview_validado", 0),
            "sin_preview": counts.get("sin_preview", 0),
            "coincidencias_ambiguas": counts.get("coincidencia_ambigua", 0),
            "urls_invalidas": counts.get("preview_url_invalida", 0),
            "errores": counts.get("error", 0),
            "apple_music": sum(x.get("fuente_preview") == "Apple Music" for x in results),
            "deezer": sum(x.get("fuente_preview") == "Deezer" for x in results),
        },
        "pistas": results,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "preview-audit-report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    fields = [
        "fecha_lanzamiento", "artista_monitorizado", "titulo", "deezer_track_id",
        "estado", "fuente_preview", "preview_url", "apple_estado", "deezer_estado",
        "duracion_deezer", "error_validacion",
    ]
    with (output_dir / "preview-audit.csv").open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in results:
            d = item["deezer"]
            writer.writerow({
                "fecha_lanzamiento": d.get("fecha_lanzamiento"),
                "artista_monitorizado": d.get("artista_monitorizado"),
                "titulo": d.get("titulo"),
                "deezer_track_id": item["deezer_track_id"],
                "estado": item["estado"],
                "fuente_preview": item.get("fuente_preview"),
                "preview_url": item.get("preview_url"),
                "apple_estado": item["apple_music"]["estado"],
                "deezer_estado": item["deezer_preview"]["estado"],
                "duracion_deezer": (item.get("deezer_enriquecimiento") or {}).get("duracion_segundos"),
                "error_validacion": (item.get("validacion_audio") or {}).get("error"),
            })
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    parser.add_argument("--pause-seconds", type=float, default=0.25)
    args = parser.parse_args()
    report = run_audit(args.input, args.output_dir, max(0.0, args.pause_seconds))
    print(json.dumps(report["resumen"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
