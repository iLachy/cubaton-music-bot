#!/usr/bin/env python3
"""Migra los estados JSON actuales a un archivo SQLite sin borrar los originales."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from state_store import SQLiteStateStore


def _read_object(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except Exception as error:
        raise SystemExit(f"No se pudo leer {path}: {error}") from error
    if not isinstance(value, dict):
        raise SystemExit(f"{path} no contiene un objeto JSON.")
    return value


def _validate_releases(value: dict) -> None:
    if value.get("version") != 3:
        raise SystemExit("state/releases.json debe tener version=3.")
    if not isinstance(value.get("year"), int) or value["year"] < 2000:
        raise SystemExit("El año de state/releases.json no es válido.")
    tracks = value.get("tracks")
    albums = value.get("albums")
    if not isinstance(tracks, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"deezer:\\d+", item)
        for item in tracks
    ):
        raise SystemExit("La lista tracks contiene IDs Deezer inválidos.")
    if len(tracks) != len(set(tracks)):
        raise SystemExit("La lista tracks contiene IDs duplicados.")
    if not isinstance(albums, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"\\d+:\\d+", item)
        for item in albums
    ):
        raise SystemExit("La lista albums contiene claves inválidas.")
    if len(albums) != len(set(albums)):
        raise SystemExit("La lista albums contiene claves duplicadas.")


def _validate_telegram(value: dict) -> None:
    if value.get("version") != 1 or not isinstance(value.get("songs"), dict):
        raise SystemExit("state/telegram_messages.json tiene una estructura incompatible.")
    allowed = {"pending", "sending", "sent", "failed", "unknown", "not_available"}
    ambiguous = []
    for key, song in value["songs"].items():
        if not isinstance(song, dict):
            raise SystemExit(f"Registro de canción inválido: {key}")
        for step_name in ("cover", "preview"):
            step = song.get(step_name)
            if not isinstance(step, dict) or step.get("status") not in allowed:
                raise SystemExit(f"Estado inválido en {key}/{step_name}.")
            status = step["status"]
            if status in {"sending", "unknown"}:
                ambiguous.append(f"{key}/{step_name}={status}")
            if status == "sent":
                message_id = step.get("message_id")
                if not isinstance(message_id, int) or message_id <= 0:
                    raise SystemExit(f"message_id inválido en {key}/{step_name}.")
            if status == "not_available" and step_name != "preview":
                raise SystemExit(f"not_available no es válido en {key}/{step_name}.")
    if ambiguous:
        raise SystemExit(
            "La migración se detiene porque hay envíos ambiguos que deben revisarse "
            "antes: " + ", ".join(ambiguous[:20])
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--releases", type=Path, default=ROOT / "state/releases.json")
    parser.add_argument(
        "--telegram",
        type=Path,
        default=ROOT / "state/telegram_messages.json",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=ROOT / "state/cubaton.sqlite3",
    )
    args = parser.parse_args()

    if args.database.exists() and args.database.stat().st_size > 0:
        existing = SQLiteStateStore(args.database).document_keys()
        if existing:
            raise SystemExit(
                f"{args.database} ya contiene estado ({', '.join(sorted(existing))}); "
                "no se sobrescribirá."
            )

    releases = _read_object(args.releases)
    telegram = _read_object(args.telegram)
    _validate_releases(releases)
    _validate_telegram(telegram)

    store = SQLiteStateStore(args.database)
    store.save_documents({
        "releases": releases,
        "telegram_messages": telegram,
    })
    imported_releases = store.load_document("releases")
    imported_telegram = store.load_document("telegram_messages")
    if imported_releases != releases or imported_telegram != telegram:
        raise SystemExit("La verificación posterior a la migración no coincide.")

    print("Migración SQLite completada y verificada.")
    print(f"Base de datos: {args.database}")
    print(f"Año: {releases['year']}")
    print(f"IDs Deezer: {len(releases['tracks'])}")
    print(f"Álbumes en caché: {len(releases['albums'])}")
    print(f"Canciones en el estado de Telegram: {len(telegram['songs'])}")
    print("Los archivos JSON originales no se modificaron.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
