#!/usr/bin/env python3
"""Renueva previews del manifiesto aprobado; solo lectura y sin Telegram."""
from __future__ import annotations
import argparse, csv, json, re, sys, time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse
import requests
from apple_music_search import MATCH_THRESHOLD, artist_similarity, normalize_text, search_apple_music, title_similarity, version_compatibility

ITUNES_LOOKUP = "https://itunes.apple.com/lookup"
DEEZER_API = "https://api.deezer.com"
TIMEOUT = 30
MIN_AUDIO_BYTES = 1024
APPLE_MARGIN = 0.05
REQUIRED = {"orden_publicacion", "titulo", "creditos_deezer", "deezer_track_id", "preview_fuente", "preview_track_id_candidato", "preview_seleccion", "preview_url"}

class RefreshError(Exception):
    pass

def _get_json(session, url, params=None):
    response = session.get(url, params=params, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise RefreshError(f"Respuesta API inválida: {payload}")
    return payload

def _artists(value):
    return [p.strip() for p in re.split(r"\s*,\s*|\s*&\s*|\s+feat\.?\s+|\s+ft\.?\s+", value or "", flags=re.I) if p.strip()]

def _validate_candidate(row, title, artist, duration, source):
    title_score = title_similarity(row["titulo"].strip(), title)
    expected_artists = _artists(row["creditos_deezer"])
    artist_score = artist_similarity(expected_artists, artist)
    # Deezer's track endpoint exposes only the primary artist in some cases.
    primary_artist_matches = normalize_text(artist) in {normalize_text(name) for name in expected_artists}
    compatible, *_ = version_compatibility(row["titulo"].strip(), title)
    if not compatible or title_score < 0.90 or (artist_score < 0.50 and not primary_artist_matches):
        raise RefreshError(f"Candidato {source} no compatible: título={title_score:.3f}, artista={artist_score:.3f}, versión={compatible}.")
    try:
        expected_duration = int(row.get("duracion_candidato_ytmusic") or 0)
    except (TypeError, ValueError):
        expected_duration = 0
    if expected_duration and duration and abs(float(duration) - expected_duration) > 15:
        raise RefreshError("La duración del candidato difiere más de 15 segundos.")

def _validate_audio(session, url):
    parsed = urlparse(url or "")
    if parsed.scheme != "https" or not parsed.netloc:
        raise RefreshError("La URL de preview no es HTTPS válida.")
    response = session.get(url, timeout=45, allow_redirects=True)
    response.raise_for_status()
    content = response.content or b""
    mime = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
    signature = (content.startswith(b"ID3") or (len(content) > 1 and content[0] == 0xFF and (content[1] & 0xE0) == 0xE0) or (len(content) > 8 and content[4:8] == b"ftyp") or content.startswith(b"OggS"))
    if len(content) <= MIN_AUDIO_BYTES or not (mime.startswith("audio/") or signature):
        raise RefreshError(f"El recurso no pasó la validación de audio (MIME={mime or 'ausente'}, bytes={len(content)}).")
    return {"http_status": response.status_code, "content_type": mime or None, "bytes_validacion": len(content), "firma_audio": signature}

def _deezer_preview(session, candidate_id):
    payload = _get_json(session, f"{DEEZER_API}/track/{candidate_id}")
    preview = str(payload.get("preview") or "").strip()
    if not preview:
        raise RefreshError(f"Deezer track {candidate_id} no ofrece preview.")
    return preview, payload

def _canonical_track_id(value):
    """Normalize integer IDs serialized by spreadsheets as e.g. 1840809015.0."""
    candidate = str(value or "").strip()
    match = re.fullmatch(r"([0-9]+)\.0+", candidate)
    return match.group(1) if match else candidate


def _apple_lookup(session, candidate_id):
    candidate_id = _canonical_track_id(candidate_id)
    payload = _get_json(session, ITUNES_LOOKUP, {"id": candidate_id, "country": "us", "entity": "song"})
    results = payload.get("results") or []
    match = next((item for item in results if str(item.get("trackId") or "") == str(candidate_id)), None)
    if not match:
        raise RefreshError(f"Apple Music no devolvió el candidato exacto {candidate_id}.")
    preview = str(match.get("previewUrl") or "").strip()
    if not preview:
        raise RefreshError(f"El candidato Apple Music {candidate_id} ya no ofrece preview.")
    return preview, match

def _apple_search(row):
    result = search_apple_music(row["titulo"], _artists(row["creditos_deezer"]), country="us")
    data = result.get("data") or {}
    candidates = [x for x in data.get("resultados", []) if x.get("preview_url") and x.get("version_compatible") is True and float(x.get("score") or 0) >= MATCH_THRESHOLD and float(x.get("artist_score") or 0) >= 0.50]
    if not candidates:
        raise RefreshError("Apple Music no devolvió una coincidencia fiable con preview.")
    best = candidates[0]
    if len(candidates) > 1:
        second = candidates[1]
        margin = float(best.get("score") or 0) - float(second.get("score") or 0)
        if margin < APPLE_MARGIN and not best.get("isrc_match"):
            raise RefreshError("Apple Music devolvió coincidencias ambiguas; no se seleccionó ninguna.")
    return str(best["preview_url"]), str(best["track_id"]), best

DIAGNOSTIC_FIELDS = (
    "preview_candidato_fuente", "preview_candidato_id", "preview_candidato_titulo",
    "preview_candidato_artista", "preview_candidato_isrc", "preview_candidato_duracion_segundos",
    "preview_candidato_similitud_titulo", "preview_candidato_similitud_artista",
    "preview_candidato_version_compatible", "preview_candidato_version_motivo",
)


def _record_candidate_diagnostics(updated, row, title, artist, duration, source, candidate_id, details):
    """Preserve source metadata and match scores even when strict validation rejects a candidate."""
    compatible, *_ = version_compatibility(row["titulo"].strip(), title or "")
    try:
        duration_value = round(float(duration), 3) if duration not in (None, "") else ""
    except (TypeError, ValueError):
        duration_value = ""
    updated.update({
        "preview_candidato_fuente": source,
        "preview_candidato_id": str(candidate_id or ""),
        "preview_candidato_titulo": title or "",
        "preview_candidato_artista": artist or "",
        "preview_candidato_isrc": str(details.get("isrc") or ""),
        "preview_candidato_duracion_segundos": duration_value,
        "preview_candidato_similitud_titulo": round(title_similarity(row["titulo"].strip(), title or ""), 4),
        "preview_candidato_similitud_artista": round(artist_similarity(_artists(row["creditos_deezer"]), artist or ""), 4),
        "preview_candidato_version_compatible": compatible,
        "preview_candidato_version_motivo": version_compatibility(row["titulo"].strip(), title or "")[3],
    })


def refresh_row(row, session):
    updated = dict(row)
    source = (row.get("preview_fuente") or "").strip()
    candidate_id = _canonical_track_id(row.get("preview_track_id_candidato"))
    if candidate_id:
        updated["preview_track_id_candidato"] = candidate_id
    manual = bool(candidate_id) or "manual" in (row.get("preview_seleccion") or "").casefold()
    try:
        if source.casefold() == "apple music":
            if candidate_id:
                url, details = _apple_lookup(session, candidate_id)
                duration = (details.get("trackTimeMillis") or 0) / 1000
                selected_id = candidate_id
            else:
                url, selected_id, details = _apple_search(row)
                duration = details.get("duracion_segundos")
            candidate_title = details.get("trackName") or details.get("titulo") or ""
            candidate_artist = details.get("artistName") or details.get("artista") or ""
            _record_candidate_diagnostics(updated, row, candidate_title, candidate_artist, duration, "Apple Music", selected_id, details)
            _validate_candidate(row, candidate_title, candidate_artist, duration, "Apple Music")
            _validate_audio(session, url)
            selected_source = "Apple Music"
        elif source.casefold() == "deezer":
            selected_id = candidate_id or str(row["deezer_track_id"])
            url, details = _deezer_preview(session, selected_id)
            candidate_title = details.get("title") or ""
            candidate_artist = (details.get("artist") or {}).get("name") or ""
            _record_candidate_diagnostics(updated, row, candidate_title, candidate_artist, details.get("duration"), "Deezer", selected_id, details)
            _validate_candidate(row, candidate_title, candidate_artist, details.get("duration"), "Deezer")
            _validate_audio(session, url)
            selected_source = "Deezer"
        else:
            raise RefreshError(f"Fuente de preview no reconocida: {source!r}")
        updated.update({"preview_fuente": selected_source, "preview_url": url, "preview_track_id_candidato": selected_id, "preview_validacion": "Validado al renovar (descarga y firma/formato)", "preview_refresco_estado": "preview_refrescado_validado", "preview_refresco_error": ""})
    except Exception as primary_error:
        if source.casefold() == "apple music" and not manual:
            try:
                url, details = _deezer_preview(session, str(row["deezer_track_id"]))
                candidate_title = details.get("title") or ""
                candidate_artist = (details.get("artist") or {}).get("name") or ""
                _record_candidate_diagnostics(updated, row, candidate_title, candidate_artist, details.get("duration"), "Deezer", row["deezer_track_id"], details)
                _validate_candidate(row, candidate_title, candidate_artist, details.get("duration"), "Deezer")
                _validate_audio(session, url)
                updated.update({"preview_fuente": "Deezer", "preview_url": url, "preview_track_id_candidato": str(row["deezer_track_id"]), "preview_validacion": "Validado al renovar (descarga y firma/formato)", "preview_refresco_estado": "preview_refrescado_validado", "preview_refresco_error": ""})
                return updated
            except Exception as fallback_error:
                primary_error = RefreshError(f"Apple: {primary_error}; Deezer fallback: {fallback_error}")
        updated.update({"preview_refresco_estado": "pendiente_revision", "preview_refresco_error": f"{type(primary_error).__name__}: {primary_error}", "preview_validacion": "Pendiente: no se pudo renovar y validar"})
    return updated

def run(manifest, output_dir, pause_seconds=0.2):
    if not manifest.is_file():
        raise RefreshError(f"No existe el manifiesto: {manifest}")
    with manifest.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED - set(reader.fieldnames or [])
        if missing:
            raise RefreshError("Faltan columnas: " + ", ".join(sorted(missing)))
        fieldnames, rows = list(reader.fieldnames), list(reader)
    if len(rows) != 51:
        raise RefreshError(f"Se esperaban 51 canciones; se encontraron {len(rows)}.")
    if [int(r["orden_publicacion"]) for r in rows] != list(range(1, 52)):
        raise RefreshError("El orden del manifiesto no es consecutivo del 1 al 51.")
    if len({r["deezer_track_id"] for r in rows}) != 51:
        raise RefreshError("Hay Deezer track IDs duplicados.")
    for extra in ("preview_refresco_estado", "preview_refresco_error", *DIAGNOSTIC_FIELDS):
        if extra not in fieldnames:
            fieldnames.append(extra)
    session = requests.Session()
    session.headers.update({"User-Agent": "CubatonMusicBot-PreviewRefresher/1.0"})
    refreshed = []
    for index, row in enumerate(rows):
        refreshed.append(refresh_row(row, session))
        if pause_seconds and index < len(rows) - 1:
            time.sleep(pause_seconds)
    counts = Counter(r["preview_refresco_estado"] for r in refreshed)
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "manifiesto-51-previews-renovados.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(refreshed)
    report = {
        "modo": "solo_lectura", "total_canciones": len(refreshed),
        "previews_refrescados_validos": counts.get("preview_refrescado_validado", 0),
        "pendientes_revision": counts.get("pendiente_revision", 0),
        "publicacion_habilitada": False, "telegram_calls": 0,
        "production_state_access": False, "manifiesto_original_modificado": False,
        "reglas": {
            "metadatos": "No se modifican título, créditos Deezer, fecha, orden, portada, IDs Deezer ni enlace YouTube Music.",
            "selecciones_manuales": "Se consulta el ID exacto seleccionado; nunca se cambia silenciosamente de candidato ni de fuente.",
            "apple_automatico": "Se vuelve a buscar con el comparador existente; coincidencias ambiguas quedan pendientes. Deezer exacto solo es fallback de selecciones automáticas Apple.",
            "validacion": "Cada URL se descarga y valida por HTTPS, estado HTTP, tamaño y MIME/firma de audio.",
            "limite": "La validación técnica del recurso no es una huella acústica y no demuestra por sí sola la identidad sonora de la grabación."
        },
        "csv_generado": csv_path.name,
        "resultados": [{"orden": r["orden_publicacion"], "titulo": r["titulo"], "fuente": r["preview_fuente"], "candidato": r["preview_track_id_candidato"], "estado": r["preview_refresco_estado"], "error": r["preview_refresco_error"], "diagnostico_candidato": {key: r.get(key) for key in DIAGNOSTIC_FIELDS}} for r in refreshed]
    }
    (output_dir / "preview-refresh-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report

def main():
    parser = argparse.ArgumentParser(description="Renueva los previews del manifiesto aprobado sin publicar.")
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-dir", default=Path("preview-refresh-output"), type=Path)
    args = parser.parse_args()
    try:
        report = run(args.manifest, args.output_dir)
    except (RefreshError, ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({k: v for k, v in report.items() if k != "resultados"}, ensure_ascii=False, indent=2))
    return 0 if report["pendientes_revision"] == 0 else 1

if __name__ == "__main__":
    raise SystemExit(main())
