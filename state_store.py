"""Almacenamiento SQLite de los documentos de estado de Cubatón.

Conserva las estructuras JSON actuales dentro de SQLite para que la migración
no cambie las reglas de detección ni la lógica de publicación.
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator


DEFAULT_DATABASE_PATH = Path("state/cubaton.sqlite3")


class StateStoreError(RuntimeError):
    """El estado SQLite no se puede leer o escribir de forma segura."""


def sqlite_enabled() -> bool:
    return os.environ.get("STATE_BACKEND", "json").strip().lower() == "sqlite"


def database_path() -> Path:
    return Path(os.environ.get("SQLITE_STATE_PATH", str(DEFAULT_DATABASE_PATH)))


class SQLiteStateStore:
    """Almacena documentos JSON validados en una base SQLite local."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self._connection() as connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS state_documents (
                        document_key TEXT PRIMARY KEY,
                        payload TEXT NOT NULL,
                        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
        except sqlite3.Error as error:
            raise StateStoreError(
                f"No se pudo inicializar SQLite ({self.path}): {error}"
            ) from error

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            connection.execute("PRAGMA busy_timeout = 15000")
            connection.execute("PRAGMA synchronous = FULL")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _encode(document_key: str, payload: dict[str, Any]) -> str:
        if not isinstance(document_key, str) or not document_key.strip():
            raise ValueError("document_key debe ser una cadena no vacía.")
        if not isinstance(payload, dict):
            raise ValueError(f"El documento {document_key} debe ser un objeto.")
        try:
            return json.dumps(
                payload,
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
        except (TypeError, ValueError) as error:
            raise StateStoreError(
                f"El documento {document_key} no es serializable: {error}"
            ) from error

    def load_document(
        self,
        document_key: str,
        *,
        legacy_path: str | Path | None = None,
    ) -> dict[str, Any] | None:
        try:
            with self._connection() as connection:
                row = connection.execute(
                    "SELECT payload FROM state_documents WHERE document_key = ?",
                    (document_key,),
                ).fetchone()
            if row is not None:
                loaded = json.loads(row[0])
                if not isinstance(loaded, dict):
                    raise StateStoreError(
                        f"El documento SQLite {document_key} no contiene un objeto JSON."
                    )
                return loaded

            # Solo importa el JSON si SQLite todavía no contiene ese documento.
            if legacy_path is not None:
                legacy = Path(legacy_path)
                if legacy.is_file():
                    try:
                        with legacy.open("r", encoding="utf-8") as handle:
                            loaded = json.load(handle)
                    except Exception as error:
                        raise StateStoreError(
                            f"No se pudo leer el estado legado {legacy}: {error}"
                        ) from error
                    if not isinstance(loaded, dict):
                        raise StateStoreError(
                            f"El estado legado {legacy} no contiene un objeto JSON."
                        )
                    self.save_document(document_key, loaded)
                    return loaded
            return None
        except (sqlite3.Error, json.JSONDecodeError) as error:
            raise StateStoreError(
                f"No se pudo leer el documento {document_key} en {self.path}: {error}"
            ) from error

    def save_document(self, document_key: str, payload: dict[str, Any]) -> None:
        self.save_documents({document_key: payload})

    def save_documents(self, documents: dict[str, dict[str, Any]]) -> None:
        if not isinstance(documents, dict) or not documents:
            raise ValueError("documents debe contener al menos un documento.")
        encoded = [
            (key, self._encode(key, payload))
            for key, payload in documents.items()
        ]
        try:
            with self._connection() as connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.executemany(
                    """
                    INSERT INTO state_documents (document_key, payload, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(document_key) DO UPDATE SET
                        payload = excluded.payload,
                        updated_at = CURRENT_TIMESTAMP
                    """,
                    encoded,
                )
        except sqlite3.Error as error:
            raise StateStoreError(
                f"No se pudo guardar el estado SQLite: {error}"
            ) from error

    def document_keys(self) -> set[str]:
        try:
            with self._connection() as connection:
                rows = connection.execute(
                    "SELECT document_key FROM state_documents"
                ).fetchall()
            return {row[0] for row in rows}
        except sqlite3.Error as error:
            raise StateStoreError(f"No se pudo consultar SQLite: {error}") from error


def get_state_store() -> SQLiteStateStore:
    return SQLiteStateStore()
