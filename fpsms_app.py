"""Punto de entrada de Cubatón para el contenedor Python de FPS.ms.

El proceso permanece activo y ejecuta un ciclo en cada cuarto de hora UTC.
No ejecuta un ciclo inmediato al arrancar: espera al siguiente límite de 15 min.
"""
from __future__ import annotations

import logging
import os
import re
import time
import threading
from datetime import datetime, timezone
from fpsms_scheduler import next_interval_timestamp, publication_enabled
from state_store import (
    SQLiteStateStore,
    database_path,
    sqlite_enabled,
)
from telegram_message_state import TelegramMessageState

import bot
from fpsms_audio_intake import start_audio_intake_thread, intake_enabled


log = logging.getLogger("fpsms")


def _cargar_estado_sqlite():
    """Carga el estado anual con las mismas validaciones estrictas que bot.py."""
    raw = _store.load_document("releases", legacy_path=bot.STATE_FILE)
    if raw is None:
        return None
    if raw.get("version") != bot.ESTADO_VERSION:
        raise RuntimeError(
            f"Versión SQLite incompatible: {raw.get('version')!r}; "
            f"se esperaba {bot.ESTADO_VERSION}."
        )
    year = raw.get("year")
    if not isinstance(year, int) or year < 2000:
        raise RuntimeError("El año del estado SQLite no es válido.")
    tracks = raw.get("tracks")
    if not isinstance(tracks, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"deezer:\d+", item)
        for item in tracks
    ):
        raise RuntimeError("La lista de IDs Deezer de SQLite no es válida.")
    albums = raw.get("albums")
    if not isinstance(albums, list) or any(
        not isinstance(item, str) or not re.fullmatch(r"\d+:\d+", item)
        for item in albums
    ):
        raise RuntimeError("La caché de álbumes Deezer de SQLite no es válida.")
    return {
        "version": bot.ESTADO_VERSION,
        "year": year,
        "tracks": set(tracks),
        "albums": set(albums),
    }


def _guardar_estado_sqlite(state) -> None:
    payload = {
        "version": bot.ESTADO_VERSION,
        "year": int(state.get("year") or datetime.now(timezone.utc).year),
        "tracks": sorted(set(state["tracks"])),
        "albums": sorted(set(state.get("albums", set()))),
    }
    _store.save_document("releases", payload)


def _validate_startup() -> None:
    if not sqlite_enabled():
        raise RuntimeError("FPS.ms requiere STATE_BACKEND=sqlite.")
    path = database_path()
    if not path.is_file():
        raise RuntimeError(
            f"No existe la base SQLite {path}. Ejecuta primero "
            "scripts/migrate_state_to_sqlite.py y sube el archivo generado."
        )

    keys = _store.document_keys()
    missing = {"releases", "telegram_messages"} - keys
    if missing:
        raise RuntimeError(
            "Faltan documentos de estado en SQLite: "
            + ", ".join(sorted(missing))
            + ". No se creará una línea base nueva automáticamente."
        )

    releases = _cargar_estado_sqlite()
    if releases is None:
        raise RuntimeError("No existe el estado anual de lanzamientos en SQLite.")
    current_year = datetime.now(timezone.utc).year
    if releases["year"] > current_year:
        raise RuntimeError(
            f"El estado SQLite corresponde al futuro ({releases['year']}); "
            f"el año UTC actual es {current_year}. Revisa la migración."
        )
    if releases["year"] < current_year:
        log.info(
            "El estado SQLite es del año %s; bot.py creará la nueva línea base anual "
            "en el primer ciclo sin reutilizar los IDs del año anterior.",
            releases["year"],
        )

    publication_state = TelegramMessageState()
    ambiguous = []
    for song_key, song in publication_state.data.get("songs", {}).items():
        for step_name in ("cover", "preview"):
            step = song.get(step_name, {})
            if step.get("status") in {"sending", "unknown"}:
                ambiguous.append(f"{song_key}/{step_name}={step.get('status')}")
    if ambiguous:
        raise RuntimeError(
            "Hay envíos de Telegram ambiguos que requieren revisión manual: "
            + ", ".join(ambiguous[:20])
        )


def run_forever() -> None:
    """Espera al próximo cuarto de hora UTC y ejecuta ciclos sin solaparlos."""
    global _store
    if not database_path().is_file():
        raise RuntimeError(
            f"No existe la base SQLite {database_path()}. "
            "Migra los estados antes de iniciar el contenedor."
        )
    _store = SQLiteStateStore()
    if (
        publication_enabled(os.environ.get("FPSMS_ENABLE_PUBLICATION"))
        and not os.environ.get("TELEGRAM_BOT_TOKEN")
    ):
        raise RuntimeError(
            "FPSMS_ENABLE_PUBLICATION está activo, pero falta TELEGRAM_BOT_TOKEN."
        )

    bot.cargar_estado = _cargar_estado_sqlite
    bot.guardar_estado = _guardar_estado_sqlite

    _validate_startup()
    intake_thread = start_audio_intake_thread()
    if intake_thread is not None:
        log.info("Listener de control de audio habilitado; recepción MP3 requiere confirmación de 10 minutos.")
    log.info("Cubatón preparado. Scheduler UTC activo cada 15 minutos.")
    while True:
        now = time.time()
        next_run = next_interval_timestamp(now)
        delay = max(0.0, next_run - now)
        next_label = datetime.fromtimestamp(next_run, timezone.utc).isoformat()
        log.info("Próximo ciclo: %s (UTC); espera %.1f segundos.", next_label, delay)
        time.sleep(delay)
        if not publication_enabled(os.environ.get("FPSMS_ENABLE_PUBLICATION")):
            log.info(
                "Ciclo omitido: FPSMS_ENABLE_PUBLICATION no está habilitado. "
                "El scheduler sigue activo en modo seguro."
            )
            continue

        started = time.monotonic()
        log.info("Iniciando ciclo programado.")
        try:
            # Revalidar en cada ciclo: un envío puede quedar ambiguo durante
            # la ejecución anterior aunque el contenedor no se haya reiniciado.
            _validate_startup()
            bot.main()
        except SystemExit as error:
            if error.code not in (None, 0):
                log.error("El ciclo terminó con código %s; se intentará en el próximo intervalo.", error.code)
            else:
                log.info("Ciclo completado.")
        except Exception:
            log.exception("Error inesperado en el ciclo; el scheduler continuará.")
        else:
            log.info("Ciclo completado.")
        log.info("Duración del ciclo: %.1f segundos.", time.monotonic() - started)


if __name__ == "__main__":
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        run_forever()
    except KeyboardInterrupt:
        log.info("Apagado solicitado.")
