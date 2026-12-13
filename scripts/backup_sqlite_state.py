#!/usr/bin/env python3
"""Crea una copia consistente de la base SQLite mediante la API backup de SQLite."""
from __future__ import annotations

import argparse
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from state_store import database_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=database_path())
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()

    if not args.source.is_file():
        raise SystemExit(f"No existe la base SQLite: {args.source}")

    destination = args.destination or (
        args.source.parent
        / "backups"
        / f"cubaton-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.sqlite3"
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.resolve() == args.source.resolve():
        raise SystemExit("El destino de backup no puede ser el archivo de origen.")
    if destination.exists():
        raise SystemExit(f"El destino ya existe y no se sobrescribirá: {destination}")

    try:
        with sqlite3.connect(args.source, timeout=15) as source:
            with sqlite3.connect(destination, timeout=15) as target:
                source.backup(target)
                result = target.execute("PRAGMA integrity_check").fetchone()
                if not result or result[0] != "ok":
                    raise RuntimeError(f"integrity_check falló: {result!r}")
    except Exception as error:
        if destination.exists():
            destination.unlink()
        raise SystemExit(f"No se pudo crear el backup: {error}") from error

    print(f"Backup SQLite verificado: {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
