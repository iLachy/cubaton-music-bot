#!/usr/bin/env python3
"""Auditoría manual y de solo lectura de los últimos lanzamientos en Deezer.

No importa bot.py ni config.py: no inicializa Telegram, no lee ni escribe
estado de producción y no ejecuta ninguna función de publicación.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import requests

from artists import ARTISTAS

API_BASE = "https://api.deezer.com"
PAGE_SIZE = 100
REQUEST_TIMEOUT = 25
REQUEST_PAUSE_SECONDS = 0.20

# Orden acordado para el catálogo de publicación: roster original, sin Bad Bunny,
# con El Taiger añadido. DJ Honda no forma parte de esta lista.
ROSTER = [
    "Anyelazo",
    "Baby MAIKOL",
    "Bebeshito",
    "Charly & Johayron",
    "Chocolate MC",
    "Dany Ome",
    "El Ankla",
    "El Chulo",
    "El Dray",
    "EL KAMEL",
    "El Taiger",
    "El Yirow Y El Tingo",
    "El Yohas",
    "Fixty Ordara",
    "Harryson",
    "Ja Rulay",
    "Kaly Y Kowa",
    "L kimii",
    "Los Dele",
    "Mauro y El Pitu",
    "Mawell",
    "Melodiako",
    "Musteerifa",
    "Naii Naii",
    "NANY LA KBRA",
    "Ozunaje",
    "Payaso x Ley",
    "Rey Tony",
    "Talent Fuego",
    "Un Titico",
    "Velito el bufón",
    "Wampi",
    "Wildey",
    "wow popy",
    "Ya Ice Dilan",
    "Yandito",
    "YEYITO DK",
    "Yomil",
]


class DeezerAuditError(RuntimeError):
    """Error de consulta o respuesta no válida de Deezer."""


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or "").casefold())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.replace("&", " y ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def configured_roster(artists: list[dict[str, Any]] | None = None) -> list[dict[str, str]]:
    """Resuelve la lista permitida contra artists.py y exige Deezer ID para todos."""
    source = ARTISTAS if artists is None else artists
    by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for artist in source:
        by_name[normalize_name(artist.get("nombre", ""))].append(artist)

    resolved = []
    for position, requested_name in enumerate(ROSTER):
        matches = by_name.get(normalize_name(requested_name), [])
        if len(matches) != 1:
            raise DeezerAuditError(
                f"{requested_name}: se esperaba una coincidencia en artists.py; "
                f"se encontraron {len(matches)}."
            )
        item = matches[0]
        deezer_id = str(item.get("deezer_id") or "").strip()
        if not deezer_id.isdigit():
            raise DeezerAuditError(f"{requested_name}: falta un Deezer ID válido.")
        resolved.append({
            "orden": str(position),
            "nombre_solicitado": requested_name,
            "nombre_configurado": str(item["nombre"]),
            "deezer_id": deezer_id,
        })
    return resolved


class DeezerClient:
    def __init__(self, session: requests.Session | None = None, pause=time.sleep):
        self.session = session or requests.Session()
        self.pause = pause
        self.session.headers.update({
            "User-Agent": "CubatonMusicBot-DeezerLatestReleaseAudit/1.0",
            "Accept": "application/json",
        })

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{API_BASE}{path}"
        last_error = None
        for attempt in range(4):
            try:
                response = self.session.get(
                    url, params=params or {}, timeout=REQUEST_TIMEOUT
                )
                if response.status_code == 429 or response.status_code >= 500:
                    raise DeezerAuditError(
                        f"HTTP {response.status_code} consultando {path}"
                    )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict):
                    raise DeezerAuditError(f"Respuesta no-JSON-objeto en {path}")
                if payload.get("error"):
                    raise DeezerAuditError(
                        f"Error API Deezer en {path}: {payload['error']}"
                    )
                self.pause(REQUEST_PAUSE_SECONDS)
                return payload
            except (requests.RequestException, ValueError, DeezerAuditError) as exc:
                last_error = exc
                if attempt == 3:
                    break
                self.pause(1.0 * (attempt + 1))
        raise DeezerAuditError(f"No se pudo consultar {path}: {last_error}") from last_error

    def all_artist_albums(self, artist_id: str) -> list[dict[str, Any]]:
        albums: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        index = 0
        expected_total = None

        for _page in range(100):
            payload = self.get(
                f"/artist/{artist_id}/albums",
                {"limit": PAGE_SIZE, "index": index},
            )
            page = payload.get("data")
            if not isinstance(page, list):
                raise DeezerAuditError(
                    f"/artist/{artist_id}/albums no devolvió una lista 'data'."
                )
            if expected_total is None:
                try:
                    expected_total = int(payload.get("total", 0))
                except (TypeError, ValueError):
                    expected_total = 0

            if not page:
                break
            for album in page:
                if not isinstance(album, dict):
                    continue
                album_id = str(album.get("id") or "").strip()
                if album_id and album_id not in seen_ids:
                    seen_ids.add(album_id)
                    albums.append(album)

            index += len(page)
            if len(page) < PAGE_SIZE or (expected_total and index >= expected_total):
                break
        else:
            raise DeezerAuditError(
                f"Se alcanzó el límite de paginación para el artista {artist_id}."
            )

        if expected_total and len(albums) < expected_total:
            raise DeezerAuditError(
                f"Discografía incompleta para {artist_id}: "
                f"{len(albums)} de {expected_total} álbumes."
            )
        return albums

    def album_detail(self, album_id: str) -> dict[str, Any]:
        return self.get(f"/album/{album_id}")

    def all_album_tracks(self, album_id: str) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        index = 0
        expected_total = None

        for _page in range(100):
            payload = self.get(
                f"/album/{album_id}/tracks",
                {"limit": PAGE_SIZE, "index": index},
            )
            page = payload.get("data")
            if not isinstance(page, list):
                raise DeezerAuditError(
                    f"/album/{album_id}/tracks no devolvió una lista 'data'."
                )
            if expected_total is None:
                try:
                    expected_total = int(payload.get("total", 0))
                except (TypeError, ValueError):
                    expected_total = 0
            if not page:
                break
            for track in page:
                if not isinstance(track, dict):
                    continue
                track_id = str(track.get("id") or "").strip()
                if track_id and track_id in seen_ids:
                    continue
                if track_id:
                    seen_ids.add(track_id)
                tracks.append(track)
            index += len(page)
            if len(page) < PAGE_SIZE or (expected_total and index >= expected_total):
                break
        else:
            raise DeezerAuditError(
                f"Se alcanzó el límite de paginación de pistas para el álbum {album_id}."
            )

        if expected_total and len(tracks) < expected_total:
            raise DeezerAuditError(
                f"Lista de pistas incompleta para {album_id}: "
                f"{len(tracks)} de {expected_total}."
            )
        return tracks


def parse_release_date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value or "")[:10])
    except (TypeError, ValueError):
        return None


def _artist_names(track: dict[str, Any]) -> list[str]:
    contributors = track.get("contributors")
    names = []
    if isinstance(contributors, list):
        names.extend(
            str(item.get("name")).strip()
            for item in contributors
            if isinstance(item, dict) and item.get("name")
        )
    primary = track.get("artist")
    if isinstance(primary, dict) and primary.get("name"):
        names.insert(0, str(primary["name"]).strip())
    elif isinstance(primary, str) and primary.strip():
        names.insert(0, primary.strip())

    result = []
    seen = set()
    for name in names:
        key = normalize_name(name)
        if key and key not in seen:
            seen.add(key)
            result.append(name)
    return result


def _track_sort_values(track: dict[str, Any], api_order: int) -> tuple[int, int, int]:
    try:
        disc = int(track.get("disk_number") or 1)
    except (TypeError, ValueError):
        disc = 1
    try:
        position = int(track.get("track_position") or api_order)
    except (TypeError, ValueError):
        position = api_order
    return disc, position, api_order


def audit_artist(client: DeezerClient, artist: dict[str, str], target_year: int) -> dict[str, Any]:
    name = artist["nombre_configurado"]
    artist_id = artist["deezer_id"]
    result: dict[str, Any] = {
        "artista": name,
        "deezer_artist_id": artist_id,
        "deezer_artist_url": f"https://www.deezer.com/artist/{artist_id}",
        "orden_roster": int(artist["orden"]),
        "estado": "error",
        "fecha_ultimo_lanzamiento": None,
        "lanzamientos_candidatos": [],
        "advertencias": [],
        "error": None,
    }

    try:
        artist_info = client.get(f"/artist/{artist_id}")
        result["nombre_en_deezer"] = artist_info.get("name")
        albums = client.all_artist_albums(artist_id)
        if not albums:
            result["estado"] = "sin_lanzamientos"
            return result

        dated = []
        undated = []
        for feed_order, album in enumerate(albums):
            release_date = parse_release_date(album.get("release_date"))
            if release_date is None:
                undated.append(album)
                continue
            dated.append((release_date, feed_order, album))

        if undated:
            result["advertencias"].append(
                f"{len(undated)} álbum(es) de la discografía sin release_date; "
                "no se usaron para determinar el más reciente."
            )
        if not dated:
            raise DeezerAuditError("Deezer no devolvió fechas válidas para la discografía.")

        latest_date = max(item[0] for item in dated)
        result["fecha_ultimo_lanzamiento"] = latest_date.isoformat()
        latest = [item for item in dated if item[0] == latest_date]
        latest.sort(key=lambda item: item[1])

        if latest_date.year != target_year:
            result["estado"] = "fuera_del_anio_objetivo"
            result["advertencias"].append(
                f"El lanzamiento más reciente de Deezer es de {latest_date.year}; "
                f"el informe está limitado a {target_year}."
            )
            result["lanzamientos_candidatos"] = [
                _album_summary(album, latest_date, feed_order)
                for _, feed_order, album in latest
            ]
            return result

        if len(latest) > 1:
            result["estado"] = "multiples_lanzamientos_misma_fecha"
            result["advertencias"].append(
                "Deezer muestra varios lanzamientos con la misma fecha máxima; "
                "se incluyen todos como candidatos para revisión."
            )
        else:
            result["estado"] = "verificado"

        releases = []
        track_rows = []
        for release_order, (listed_date, feed_order, album_summary) in enumerate(latest):
            album_id = str(album_summary.get("id") or "").strip()
            if not album_id:
                result["advertencias"].append("Un lanzamiento candidato no tiene ID de Deezer.")
                result["estado"] = "incompleto"
                continue

            detail = client.album_detail(album_id)
            detail_date = parse_release_date(detail.get("release_date"))
            if detail_date is None or detail_date != listed_date:
                result["advertencias"].append(
                    f"Fecha discordante o ausente en el detalle del álbum {album_id}: "
                    f"lista={listed_date.isoformat()}, detalle={detail.get('release_date')!r}."
                )
                result["estado"] = "incompleto"
                continue

            raw_tracks = client.all_album_tracks(album_id)
            expected_tracks = detail.get("nb_tracks")
            if expected_tracks is not None:
                try:
                    if len(raw_tracks) != int(expected_tracks):
                        result["advertencias"].append(
                            f"Álbum {album_id}: Deezer anuncia {expected_tracks} pistas, "
                            f"pero se recibieron {len(raw_tracks)}."
                        )
                        result["estado"] = "incompleto"
                except (TypeError, ValueError):
                    result["advertencias"].append(
                        f"Álbum {album_id}: nb_tracks inválido en la respuesta."
                    )
                    result["estado"] = "incompleto"

            release = _album_summary(detail, detail_date, feed_order)
            release["orden_candidato_misma_fecha"] = release_order
            release["pistas_recibidas"] = len(raw_tracks)
            release["pistas"] = []
            for api_order, track in enumerate(raw_tracks, start=1):
                disc, position, stable_order = _track_sort_values(track, api_order)
                track_id = str(track.get("id") or "").strip() or None
                row = {
                    "fecha_lanzamiento": detail_date.isoformat(),
                    "artista_monitorizado": name,
                    "artistas_monitorizados": [name],
                    "orden_roster": int(artist["orden"]),
                    "titulo_lanzamiento": release.get("titulo"),
                    "tipo_lanzamiento": release.get("tipo"),
                    "deezer_album_id": album_id,
                    "deezer_album_url": release.get("url"),
                    "portada": release.get("portada"),
                    "orden_lanzamiento": release_order,
                    "disco": disc,
                    "posicion_pista": position,
                    "orden_api": stable_order,
                    "deezer_track_id": track_id,
                    "titulo": track.get("title"),
                    "artistas": _artist_names(track),
                    "deezer_track_url": track.get("link") or (
                        f"https://www.deezer.com/track/{track_id}" if track_id else None
                    ),
                }
                release["pistas"].append({
                    "deezer_track_id": track_id,
                    "titulo": track.get("title"),
                    "artistas": row["artistas"],
                    "disco": disc,
                    "posicion": position,
                    "orden_api": stable_order,
                    "url": row["deezer_track_url"],
                })
                track_rows.append(row)
            release["pistas"].sort(key=lambda item: (
                item["disco"], item["posicion"], item["orden_api"]
            ))
            releases.append(release)

        result["lanzamientos_candidatos"] = releases
        result["pistas_recibidas"] = sum(len(r["pistas"]) for r in releases)
        result["_pistas"] = track_rows
        if not releases and result["estado"] == "verificado":
            result["estado"] = "incompleto"
        return result

    except Exception as exc:
        result["estado"] = "error"
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result


def _album_summary(album: dict[str, Any], release_date: date, feed_order: int) -> dict[str, Any]:
    album_id = str(album.get("id") or "").strip()
    return {
        "deezer_album_id": album_id or None,
        "titulo": album.get("title"),
        "fecha_lanzamiento": release_date.isoformat(),
        "tipo": album.get("record_type") or album.get("type"),
        "portada": (
            album.get("cover_xl") or album.get("cover_big")
            or album.get("cover_medium") or album.get("cover")
        ),
        "url": album.get("link") or (
            f"https://www.deezer.com/album/{album_id}" if album_id else None
        ),
        "pistas_declaradas": album.get("nb_tracks"),
        "orden_en_discografia_deezer": feed_order,
    }


def deduplicate_tracks(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deduplica exclusivamente por ID Deezer; conserva asociaciones de artistas."""
    unique: dict[str, dict[str, Any]] = {}
    duplicates: dict[str, list[dict[str, Any]]] = defaultdict(list)
    without_id = []

    for row in rows:
        track_id = row.get("deezer_track_id")
        if not track_id:
            without_id.append(row)
            continue
        if track_id not in unique:
            unique[track_id] = dict(row)
            duplicates[track_id].append(row)
            continue
        duplicates[track_id].append(row)
        current = unique[track_id]
        for artist_name in row.get("artistas_monitorizados", []):
            if artist_name not in current["artistas_monitorizados"]:
                current["artistas_monitorizados"].append(artist_name)

    duplicate_report = []
    for track_id, group in duplicates.items():
        if len(group) < 2:
            continue
        duplicate_report.append({
            "deezer_track_id": track_id,
            "titulo": unique[track_id].get("titulo"),
            "artistas_monitorizados": unique[track_id]["artistas_monitorizados"],
            "apariciones": len(group),
            "decision": "una_sola_pista_por_id_deezer",
        })
    return list(unique.values()) + without_id, duplicate_report


def build_report(target_year: int = 2026, client: DeezerClient | None = None) -> dict[str, Any]:
    client = client or DeezerClient()
    roster = configured_roster()
    artist_results = []
    all_rows = []

    for artist in roster:
        print(f"Deezer: auditando {artist['nombre_configurado']}...", flush=True)
        result = audit_artist(client, artist, target_year)
        all_rows.extend(result.pop("_pistas", []))
        artist_results.append(result)

    unique_tracks, duplicate_report = deduplicate_tracks(all_rows)
    unique_tracks.sort(key=lambda row: (
        row["fecha_lanzamiento"],
        row["orden_roster"],
        row["orden_lanzamiento"],
        row["disco"],
        row["posicion_pista"],
        row["orden_api"],
    ))

    # Solo se incluyen en la secuencia cronológica los tracks cuyo lanzamiento
    # más reciente está dentro del año auditado y cuya fecha fue verificada.
    return {
        "modo": "solo_lectura",
        "generado_utc": datetime.now(timezone.utc).isoformat(),
        "anio_objetivo": target_year,
        "fuente_autoritativa": "Deezer",
        "metodo_seleccion": (
            "Discografía del endpoint oficial /artist/{id}/albums; se elige la "
            "fecha release_date máxima devuelta por Deezer. En empate se conservan "
            "todos los lanzamientos de esa fecha como candidatos."
        ),
        "orden_cronologico": "fecha ascendente; mismo día conserva orden del roster, "
                             "orden del lanzamiento y orden original de pistas/discos.",
        "resumen": {
            "artistas_objetivo": len(roster),
            "artistas_verificados": sum(x["estado"] == "verificado" for x in artist_results),
            "artistas_con_empate_fecha": sum(
                x["estado"] == "multiples_lanzamientos_misma_fecha" for x in artist_results
            ),
            "artistas_incompletos": sum(x["estado"] == "incompleto" for x in artist_results),
            "artistas_con_error": sum(x["estado"] == "error" for x in artist_results),
            "artistas_fuera_del_anio": sum(
                x["estado"] == "fuera_del_anio_objetivo" for x in artist_results
            ),
            "pistas_unicas_con_id": sum(bool(x.get("deezer_track_id")) for x in unique_tracks),
            "pistas_sin_id": sum(not x.get("deezer_track_id") for x in unique_tracks),
            "duplicados_por_id": len(duplicate_report),
        },
        "artistas": artist_results,
        "pistas_cronologicas": unique_tracks,
        "duplicados_detectados": duplicate_report,
        "garantias": {
            "telegram_contactado": False,
            "publicaciones_realizadas": False,
            "estado_produccion_leido": False,
            "estado_produccion_escrito": False,
            "configuracion_produccion_modificada": False,
            "bot_py_importado": False,
            "workflow_produccion_ejecutado": False,
            "buscar_en_deezer_activado": False,
            "artistas_excluidos": ["Bad Bunny", "DJ Honda"],
        },
    }


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    fields = [
        "fecha_lanzamiento", "artista_monitorizado", "artistas_monitorizados",
        "titulo_lanzamiento", "tipo_lanzamiento", "deezer_album_id",
        "deezer_album_url", "portada", "disco", "posicion_pista",
        "deezer_track_id", "titulo", "artistas", "deezer_track_url",
    ]
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            item = dict(row)
            item["artistas_monitorizados"] = " | ".join(item.get("artistas_monitorizados", []))
            item["artistas"] = " | ".join(item.get("artistas", []))
            writer.writerow(item)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=2026, choices=(2026,))
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    report = build_report(args.year)
    json_path = args.output_dir / "deezer-latest-release-report.json"
    csv_path = args.output_dir / "deezer-latest-release-tracks.csv"
    json_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    write_csv(csv_path, report["pistas_cronologicas"])

    summary = report["resumen"]
    print("\n## Auditoría Deezer — solo lectura")
    print(f"- Año objetivo: {args.year}")
    print(f"- Artistas: {summary['artistas_objetivo']}")
    print(f"- Verificados: {summary['artistas_verificados']}")
    print(f"- Empates de fecha: {summary['artistas_con_empate_fecha']}")
    print(f"- Incompletos: {summary['artistas_incompletos']}")
    print(f"- Errores: {summary['artistas_con_error']}")
    print(f"- Fuera del año: {summary['artistas_fuera_del_anio']}")
    print(f"- Pistas únicas con ID: {summary['pistas_unicas_con_id']}")
    print(f"- Duplicados por ID Deezer: {summary['duplicados_por_id']}")
    print("\n### Estado por artista")
    for artist in report["artistas"]:
        print(
            f"- {artist['artista']}: {artist['estado']} — "
            f"{artist.get('fecha_ultimo_lanzamiento') or 'sin fecha'}"
        )
        if artist.get("error"):
            print(f"  - Error: {artist['error']}")
        for warning in artist.get("advertencias", []):
            print(f"  - Aviso: {warning}")
    print("\nArchivos generados:")
    print(f"- {json_path}")
    print(f"- {csv_path}")
    print("\nTelegram no fue contactado; el estado y la configuración de producción no se leyeron ni modificaron.")
    return 0 if summary["artistas_con_error"] == 0 and summary["artistas_incompletos"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
