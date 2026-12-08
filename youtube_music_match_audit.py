"""Auditoría manual Deezer -> YouTube Music; solo lectura y sin publicar."""
from __future__ import annotations

import argparse
import csv
import json
import time
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ytmusicapi import YTMusic
from youtube_music_search import MATCH_THRESHOLD, process_result

MARGIN_MINIMUM = 0.08
DEFAULT_INPUT = Path("deezer-source/deezer-latest-release-report.json")
CONFIRMED_ALBUMS = {
    "el taiger": "1109780672",  # El Mejor de Todos los Tiempos
    "wampi": "1151475531",      # Cual Es Tu Plan
    "wildey": "1156371681",     # La Pieza
    "wow popy": "1136938841",   # MUNDIAL
}


def _norm(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or "").casefold())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _queries(track: dict[str, Any]) -> list[str]:
    title = str(track.get("titulo") or "").strip()
    credits = [str(x).strip() for x in (track.get("artistas") or []) if str(x).strip()]
    monitored = str(track.get("artista_monitorizado") or "").strip()
    candidates = []
    if title and credits:
        candidates.append(f"{title} {', '.join(credits)}")
    if title and monitored:
        candidates.append(f"{title} {monitored}")
    if title:
        candidates.append(title)
    return list(dict.fromkeys(candidates))


def _credit_mismatch(track: dict[str, Any]) -> bool:
    monitored = _norm(track.get("artista_monitorizado"))
    credits = {_norm(x) for x in (track.get("artistas") or [])}
    return bool(monitored and credits and monitored not in credits)


def audit_track(
    track: dict[str, Any],
    ytmusic: Any,
    *,
    pause_seconds: float = 0.25,
) -> dict[str, Any]:
    """Busca todas las variantes, conserva todos los candidatos y falla de forma segura."""
    queries = _queries(track)
    errors: list[dict[str, str]] = []
    successful_queries = 0
    raw_by_id: dict[str, dict[str, Any]] = {}

    for index, query in enumerate(queries):
        try:
            results = ytmusic.search(
                query,
                filter="songs",
                limit=20,
                ignore_spelling=False,
            )
            successful_queries += 1
            for raw in results or []:
                video_id = raw.get("videoId") if isinstance(raw, dict) else None
                if not video_id:
                    continue
                key = str(video_id)
                if key not in raw_by_id:
                    raw_by_id[key] = {"raw": raw, "queries": [query]}
                elif query not in raw_by_id[key]["queries"]:
                    raw_by_id[key]["queries"].append(query)
        except Exception as exc:
            errors.append({"query": query, "error": f"{type(exc).__name__}: {exc}"})
        if pause_seconds and index < len(queries) - 1:
            time.sleep(pause_seconds)

    candidates = []
    for video_id, entry in raw_by_id.items():
        processed = process_result(
            entry["raw"],
            str(track.get("titulo") or ""),
            [str(x) for x in (track.get("artistas") or [])],
            None,
        )
        processed["consultas_origen"] = entry["queries"]
        candidates.append(processed)

    candidates.sort(
        key=lambda item: (bool(item.get("version_compatible")), float(item.get("score") or 0)),
        reverse=True,
    )
    eligible = [
        item for item in candidates
        if item.get("version_compatible") is True
        and item.get("disponible") is True
        and float(item.get("score") or 0) >= MATCH_THRESHOLD
    ]
    compatible_above_threshold = [
        item for item in candidates
        if item.get("version_compatible") is True
        and float(item.get("score") or 0) >= MATCH_THRESHOLD
    ]

    best = eligible[0] if eligible else None
    second = eligible[1] if len(eligible) > 1 else None
    margin = (
        round(float(best["score"]) - float(second["score"]), 4)
        if best and second else None
    )

    # Si alguna consulta falló, el conjunto de candidatos está incompleto:
    # no se recomienda automáticamente YouTube Music.
    if errors and successful_queries == 0:
        status = "error"
    elif errors:
        status = "busqueda_parcial"
    elif not candidates:
        status = "sin_coincidencia"
    elif not eligible and compatible_above_threshold:
        status = "candidato_no_disponible"
    elif not eligible:
        status = "sin_coincidencia"
    elif second and margin is not None and margin < MARGIN_MINIMUM:
        status = "coincidencia_ambigua"
    else:
        status = "coincidencia_fiable"

    # El objeto Deezer se copia íntegro. Los datos YTM se añaden por separado.
    return {
        "deezer": dict(track),
        "estado": status,
        "credito_distinto_del_artista_monitorizado": _credit_mismatch(track),
        "youtube_music": {
            "url": best.get("youtube_music_url") if status == "coincidencia_fiable" and best else None,
            "video_id": best.get("video_id") if status == "coincidencia_fiable" and best else None,
            "mejor_puntuacion": best.get("score") if best else None,
            "segundo_candidato_puntuacion": second.get("score") if second else None,
            "margen": margin,
            "umbral": MATCH_THRESHOLD,
            "margen_minimo": MARGIN_MINIMUM,
        },
        "consultas": queries,
        "consultas_correctas": successful_queries,
        "errores_busqueda": errors,
        # Lista completa ordenada; la ambigüedad no se limita a los cinco primeros.
        "candidatos": candidates,
        "enlace_deezer_respaldo": track.get("deezer_track_url"),
        "enlace_boton_recomendado": (
            best.get("youtube_music_url")
            if status == "coincidencia_fiable" and best
            else track.get("deezer_track_url")
        ),
    }


def load_tracks(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Aplica las cuatro decisiones de empate del usuario y deduplica por ID Deezer."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    source_tracks = payload.get("pistas_cronologicas")
    if not isinstance(source_tracks, list) or not source_tracks:
        raise ValueError("El informe fuente no contiene pistas_cronologicas.")

    artist_rows = payload.get("artistas") or []
    artist_names = {_norm(row.get("artista")) for row in artist_rows}
    if len(artist_rows) != 38 or "bad bunny" in artist_names or "dj honda" in artist_names:
        raise ValueError("El informe no corresponde al roster confirmado de 38 artistas.")
    if "el taiger" not in artist_names:
        raise ValueError("El Taiger debe estar incluido en el roster auditado.")

    seen_album_ids: dict[str, set[str]] = {}
    for item in source_tracks:
        artist = _norm(item.get("artista_monitorizado"))
        seen_album_ids.setdefault(artist, set()).add(str(item.get("deezer_album_id") or ""))
    for artist, album_id in CONFIRMED_ALBUMS.items():
        if album_id not in seen_album_ids.get(artist, set()):
            raise ValueError(f"No aparece la selección confirmada para {artist}: álbum Deezer {album_id}.")

    selected = []
    for item in source_tracks:
        artist = _norm(item.get("artista_monitorizado"))
        selected_album = CONFIRMED_ALBUMS.get(artist)
        if selected_album and str(item.get("deezer_album_id")) != selected_album:
            continue
        selected.append(dict(item))

    unique: dict[str, dict[str, Any]] = {}
    for item in selected:
        track_id = str(item.get("deezer_track_id") or "").strip()
        if not track_id:
            raise ValueError("Hay pistas sin deezer_track_id; no se ejecuta la auditoría.")
        if track_id not in unique:
            unique[track_id] = item
        else:
            current = unique[track_id]
            associations = list(current.get("artistas_monitorizados") or [current.get("artista_monitorizado")])
            for name in item.get("artistas_monitorizados") or [item.get("artista_monitorizado")]:
                if name and name not in associations:
                    associations.append(name)
            current["artistas_monitorizados"] = associations

    tracks = list(unique.values())
    if len(tracks) != 51:
        raise ValueError(f"Se esperaban 51 pistas tras aplicar las selecciones y deduplicar; se obtuvieron {len(tracks)}.")
    return payload, tracks


def run_audit(input_path: Path, output_dir: Path, pause_seconds: float = 0.25) -> dict[str, Any]:
    source, tracks = load_tracks(input_path)
    client = YTMusic()
    results = [audit_track(track, client, pause_seconds=pause_seconds) for track in tracks]
    counts = Counter(item["estado"] for item in results)
    report = {
        "modo": "solo_lectura",
        "generado_utc": datetime.now(timezone.utc).isoformat(),
        "fuente": "metadatos Deezer; no se modifican",
        "archivo_fuente": str(input_path),
        "resumen_fuente": source.get("resumen", {}),
        "selecciones_empates_confirmadas": CONFIRMED_ALBUMS,
        "reglas": {
            "busquedas_por_pista": "título + créditos Deezer; título + artista monitorizado; título solo",
            "candidatos": "se conservan todos los videoId únicos devueltos por las consultas; no solo los cinco primeros",
            "errores": "si fallan todas las consultas: error; si falla alguna: busqueda_parcial; ambos conservan Deezer como enlace recomendado",
            "coincidencia": f"versión compatible, disponible, score >= {MATCH_THRESHOLD} y margen >= {MARGIN_MINIMUM} frente al segundo candidato elegible",
            "metadatos": "el objeto deezer se copia íntegro; los datos YTM se guardan aparte y nunca sustituyen título, créditos, fecha, portada ni IDs Deezer",
            "publicacion": "no se importa bot.py; no se llama a Telegram; no se leen/escriben estados de producción",
        },
        "resumen": {
            "pistas_auditadas": len(results),
            "coincidencias_fiables": counts.get("coincidencia_fiable", 0),
            "coincidencias_ambiguas": counts.get("coincidencia_ambigua", 0),
            "sin_coincidencia": counts.get("sin_coincidencia", 0),
            "candidatos_no_disponibles": counts.get("candidato_no_disponible", 0),
            "busquedas_parciales": counts.get("busqueda_parcial", 0),
            "errores_totales": counts.get("error", 0),
            "creditos_distintos_del_artista_monitorizado": sum(bool(x["credito_distinto_del_artista_monitorizado"]) for x in results),
            "candidatos_ytmusic_evaluados": sum(len(x["candidatos"]) for x in results),
        },
        "pistas": results,
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "youtube-music-match-audit.json"
    csv_path = output_dir / "youtube-music-match-audit.csv"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    fields = [
        "fecha_lanzamiento", "artista_monitorizado", "titulo", "artistas_deezer",
        "deezer_track_id", "estado", "credito_distinto_del_artista_monitorizado",
        "ytmusic_titulo_candidato", "ytmusic_artistas_candidato", "ytmusic_video_id",
        "ytmusic_score", "ytmusic_margen", "enlace_boton_recomendado", "errores_busqueda",
    ]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for item in results:
            deezer = item["deezer"]
            candidates = item["candidatos"]
            top = candidates[0] if candidates else {}
            writer.writerow({
                "fecha_lanzamiento": deezer.get("fecha_lanzamiento"),
                "artista_monitorizado": deezer.get("artista_monitorizado"),
                "titulo": deezer.get("titulo"),
                "artistas_deezer": ", ".join(deezer.get("artistas") or []),
                "deezer_track_id": deezer.get("deezer_track_id"),
                "estado": item["estado"],
                "credito_distinto_del_artista_monitorizado": item["credito_distinto_del_artista_monitorizado"],
                "ytmusic_titulo_candidato": top.get("titulo"),
                "ytmusic_artistas_candidato": ", ".join(top.get("artistas") or []),
                "ytmusic_video_id": top.get("video_id"),
                "ytmusic_score": top.get("score"),
                "ytmusic_margen": item["youtube_music"].get("margen"),
                "enlace_boton_recomendado": item["enlace_boton_recomendado"],
                "errores_busqueda": " | ".join(error["error"] for error in item["errores_busqueda"]),
            })
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    parser.add_argument("--pause-seconds", type=float, default=0.25)
    args = parser.parse_args()
    report = run_audit(args.input, args.output_dir, max(0.0, args.pause_seconds))
    print(json.dumps(report["resumen"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
