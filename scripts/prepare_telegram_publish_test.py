#!/usr/bin/env python3
"""Prepara una republicación de prueba aislada en una rama temporal.

Selecciona una pista ya registrada en releases.json, de un álbum 2026
cacheado, y confirma que no existe ya en el estado granular de Telegram.
Solo después de encontrar una pista válida para cada perfil, retira esos
tres IDs y las tres claves de caché de álbum para forzar una detección real.
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from datetime import date, datetime, timezone
from pathlib import Path
import sys

# Ejecutado como script, Python añade scripts/ a sys.path; incorporar la raíz del repo.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests

from config import BUSCAR_EN_DEEZER, DEEZER_API

RELEASES = Path("state/releases.json")
MESSAGES = Path("state/telegram_messages.json")
MANIFEST = Path("artifacts/telegram_publish_test_manifest.json")
ARTISTS = [
    {"name": "Bebeshito", "id": "102097852"},
    {"name": "Charly & Johayron", "id": "151878182"},
    {"name": "Wampi", "id": "53583382"},
]


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKD", str(value or "").strip().casefold())
    return "".join(c for c in value if not unicodedata.combining(c))


def api(path: str, params: dict | None = None) -> dict:
    response = requests.get(
        f"{DEEZER_API.rstrip('/')}/{path.lstrip('/')}",
        params=params,
        timeout=25,
        headers={"User-Agent": "CubatonMusicBot-controlled-test/1.0"},
    )
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or data.get("error"):
        raise RuntimeError(f"Respuesta Deezer inválida en {path}: {data!r}")
    time.sleep(0.15)
    return data


def artists_from_track(track: dict, fallback: dict) -> list[dict]:
    contributors = [
        item for item in (track.get("contributors") or [])
        if isinstance(item, dict) and item.get("name")
    ]
    if not contributors and isinstance(track.get("artist"), dict):
        contributors = [track["artist"]]
    if not contributors:
        contributors = [fallback]
    unique = []
    seen = set()
    for item in contributors:
        key = norm(item["name"])
        if key and key not in seen:
            unique.append(item)
            seen.add(key)
    return unique


def select_one(artist: dict, releases: dict, telegram: dict) -> dict:
    artist_id = artist["id"]
    year = datetime.now(timezone.utc).year
    saved_tracks = set(releases["tracks"])
    cached_albums = set(releases["albums"])
    existing_songs = telegram["songs"]

    albums_data = api(f"/artist/{artist_id}/albums", {"limit": 100, "index": 0})
    albums = list(albums_data.get("data") or [])
    next_url = albums_data.get("next")
    index = 100
    while next_url and index < 300:
        page = api(f"/artist/{artist_id}/albums", {"limit": 100, "index": index})
        albums.extend(page.get("data") or [])
        next_url = page.get("next")
        index += 100

    for album in albums:
        album_id = str(album.get("id") or "")
        if not album_id:
            continue
        album_key = f"{artist_id}:{album_id}"
        if album_key not in cached_albums:
            continue
        release_date = str(album.get("release_date") or "")[:10]
        try:
            parsed_date = date.fromisoformat(release_date)
        except ValueError:
            continue
        if parsed_date.year != year or parsed_date > datetime.now(timezone.utc).date():
            continue

        detail = api(f"/album/{album_id}")
        detail_date = str(detail.get("release_date") or release_date)[:10]
        try:
            if date.fromisoformat(detail_date).year != year:
                continue
        except ValueError:
            continue

        tracks = ((detail.get("tracks") or {}).get("data")) or []
        album_tracks = []
        titles_seen = set()
        complete_album = True
        for item in tracks:
            track_id = str(item.get("id") or "")
            if not track_id:
                complete_album = False
                break
            track = api(f"/track/{track_id}")
            contributors = artists_from_track(track, {"id": artist_id, "name": artist["name"]})
            if artist_id not in {str(x.get("id")) for x in contributors}:
                continue

            # No publicar accidentalmente otras pistas que ya faltaran en la línea base.
            if f"deezer:{track_id}" not in saved_tracks:
                complete_album = False
                break

            title = str(track.get("title") or item.get("title") or "").strip()
            if not title:
                complete_album = False
                break
            title_norm = norm(title)
            if not title_norm or title_norm in titles_seen:
                continue
            titles_seen.add(title_norm)
            credited = ", ".join(str(x["name"]).strip() for x in contributors)
            song_key = f"k:{norm(credited)}|{title_norm}"
            monitor_key = f"m:{norm(artist['name'])}|{title_norm}"
            already_in_telegram = song_key in existing_songs or any(
                norm((entry.get("song_data") or {}).get("artista_monitorizado")) == norm(artist["name"])
                and norm(entry.get("title")) == title_norm
                for entry in existing_songs.values()
                if isinstance(entry, dict)
            )
            album_tracks.append({
                "track_id": track_id,
                "title": title,
                "credited_artists": credited,
                "song_key": song_key,
                "monitor_key": monitor_key,
                "deezer_url": track.get("link") or item.get("link") or detail.get("link"),
                "preview_available": bool(track.get("preview")),
                "already_in_telegram": already_in_telegram,
            })

        if not complete_album:
            continue
        # La prueba exige portada de álbum y preview real para comprobar ambos envíos.
        if not (detail.get("cover_xl") or detail.get("cover_big")):
            continue
        candidate = next(
            (
                item for item in album_tracks
                if not item["already_in_telegram"] and item["preview_available"]
            ),
            None,
        )
        if candidate is None:
            continue

        return {
            "artist": artist["name"],
            "artist_id": artist_id,
            "album_id": album_id,
            "album_key": album_key,
            "album_title": detail.get("title") or album.get("title") or "",
            "release_date": detail_date,
            "track_id": candidate["track_id"],
            "release_track_id": f"deezer:{candidate['track_id']}",
            "title": candidate["title"],
            "credited_artists": candidate["credited_artists"],
            "song_key": candidate["song_key"],
            "monitor_key": candidate["monitor_key"],
            "deezer_url": candidate["deezer_url"],
        }

    raise RuntimeError(
        f"No se encontró una pista segura y no publicada en un álbum 2026 "
        f"cacheado para {artist['name']}; no se modificó el estado."
    )


def atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    temporary.replace(path)


def main() -> None:
    if BUSCAR_EN_DEEZER is not True:
        raise SystemExit("Detector Deezer desactivado; se cancela la prueba.")
    releases = json.loads(RELEASES.read_text(encoding="utf-8"))
    telegram = json.loads(MESSAGES.read_text(encoding="utf-8"))
    year = datetime.now(timezone.utc).year
    if releases.get("version") != 3 or releases.get("year") != year:
        raise SystemExit("El estado anual no es v3 o no corresponde al año UTC vigente.")
    if not isinstance(telegram.get("songs"), dict):
        raise SystemExit("El estado de Telegram no tiene el formato esperado.")

    selected = []
    for artist in ARTISTS:
        selected.append(select_one(artist, releases, telegram))

    track_ids = [item["release_track_id"] for item in selected]
    album_keys = [item["album_key"] for item in selected]
    if len(set(track_ids)) != len(track_ids) or len(set(album_keys)) != len(album_keys):
        raise SystemExit("Selección ambigua: IDs de pista o álbum repetidos.")

    original_track_count = len(releases["tracks"])
    original_album_count = len(releases["albums"])
    releases["tracks"] = [x for x in releases["tracks"] if x not in set(track_ids)]
    releases["albums"] = [x for x in releases["albums"] if x not in set(album_keys)]
    if len(releases["tracks"]) != original_track_count - 3:
        raise SystemExit("No se pudieron retirar exactamente tres IDs de pista.")
    if len(releases["albums"]) != original_album_count - 3:
        raise SystemExit("No se pudieron retirar exactamente tres claves de caché.")

    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "year": year,
        "branch_isolated_test": True,
        "expected_publications": 3,
        "selected": selected,
        "original_track_count": original_track_count,
        "original_album_count": original_album_count,
        "telegram_state_was_not_modified": True,
    }
    atomic_write(RELEASES, releases)
    atomic_write(MANIFEST, manifest)

    print("SELECCIÓN DE PRUEBA (una canción por perfil):")
    for item in selected:
        print(
            f"- {item['artist']}: {item['title']} | {item['album_title']} "
            f"| Deezer track {item['track_id']} | album {item['album_id']}"
        )
    print("Se retiraron exactamente 3 IDs y 3 claves de caché.")
    print("El estado granular de Telegram no se modificó.")
    print(f"Manifiesto: {MANIFEST}")


if __name__ == "__main__":
    main()
