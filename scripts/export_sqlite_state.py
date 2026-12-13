#!/usr/bin/env python3
"""Exporta los documentos SQLite a JSON sin modificar la base ni los archivos fuente."""
from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from state_store import SQLiteStateStore, database_path


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        if os.path.exists(temporary):
            os.unlink(temporary)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=database_path())
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args()

    if not args.database.is_file():
        raise SystemExit(f"No existe la base SQLite: {args.database}")

    output_dir = args.output_dir or (
        Path("state")
        / f"rollback-export-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    )
    if output_dir.exists() and any(output_dir.iterdir()):
        raise SystemExit(
            f"El directorio de salida no está vacío y no se sobrescribirá: {output_dir}"
        )

    store = SQLiteStateStore(args.database)
    releases = store.load_document("releases")
    telegram = store.load_document("telegram_messages")
    if releases is None or telegram is None:
        raise SystemExit("La base SQLite no contiene ambos documentos de estado.")
    if releases.get("version") != 3 or not isinstance(releases.get("tracks"), list):
        raise SystemExit("El documento releases de SQLite no tiene un esquema compatible.")
    if telegram.get("version") != 1 or not isinstance(telegram.get("songs"), dict):
        raise SystemExit("El documento telegram_messages de SQLite no tiene un esquema compatible.")

    _write_json(output_dir / "releases.json", releases)
    _write_json(output_dir / "telegram_messages.json", telegram)

    print(f"Estados exportados a: {output_dir}")
    print(f"IDs Deezer: {len(releases['tracks'])}")
    print(f"Álbumes en caché: {len(releases.get('albums', []))}")
    print(f"Registros de Telegram: {len(telegram['songs'])}")
    print("La base SQLite y los archivos JSON de origen no se modificaron.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
