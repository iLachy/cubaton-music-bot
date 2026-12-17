#!/usr/bin/env python3
"""Independent, opt-in audio-recognition benchmark for Cubaton Music Bot.

Safe by default: --dry-run downloads nothing and makes no API calls.
Live calls require --live and --confirm-live. AudD attempts are reserved in a
persistent ledger BEFORE the network call, so failures are conservatively counted.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

DEFAULT_AUDD_CAP = 300
AUDD_ENDPOINT = "https://api.audd.io/"
ACR_ENDPOINT_PATH = "/v1/identify"
MAX_DOWNLOAD_BYTES = 10 * 1024 * 1024
CLIP_SECONDS = 12
TIMEOUT = 45


class BenchmarkError(RuntimeError):
    pass


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise BenchmarkError(f"Falta la variable de entorno {name}.")
    return value


def _safe_host(value: str) -> str:
    value = value.strip()
    if not value:
        raise BenchmarkError("ACRCLOUD_HOST está vacío.")
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.path not in ("", "/"):
        raise BenchmarkError("ACRCLOUD_HOST debe ser un host HTTPS, sin ruta.")
    return parsed.netloc


def _read_manifest(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise BenchmarkError(f"No existe el CSV de muestra: {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    required = {"orden_publicacion", "titulo", "preview_url", "preview_candidato_artista"}
    missing = required - set(rows[0] if rows else [])
    if missing:
        raise BenchmarkError("Al manifiesto le faltan columnas: " + ", ".join(sorted(missing)))
    if not rows:
        raise BenchmarkError("El manifiesto no contiene canciones.")
    seen = set()
    for row in rows:
        key = row.get("orden_publicacion", "").strip()
        if not key or key in seen:
            raise BenchmarkError("orden_publicacion está vacío o duplicado.")
        seen.add(key)
        url = row.get("preview_url", "").strip()
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise BenchmarkError(f"La fila {key} no contiene una URL HTTPS válida.")
    return rows


def _download_audio(url: str, destination: Path, session: requests.Session) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise BenchmarkError("Solo se permiten previews HTTPS.")
    total = 0
    with session.get(url, stream=True, timeout=TIMEOUT) as response:
        response.raise_for_status()
        with destination.open("wb") as output:
            for chunk in response.iter_content(64 * 1024):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise BenchmarkError("El preview supera el límite de descarga de 10 MB.")
                output.write(chunk)
    if total < 1024:
        raise BenchmarkError("El preview descargado es demasiado pequeño.")


def _make_clip(source: Path, destination: Path, ffmpeg: str) -> None:
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
               "-i", str(source), "-t", str(CLIP_SECONDS), "-vn", "-ac", "1",
               "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "96k", str(destination)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if result.returncode != 0 or not destination.is_file() or destination.stat().st_size < 512:
        detail = (result.stderr or "ffmpeg no produjo un clip válido")[-500:]
        raise BenchmarkError(f"No se pudo preparar el clip de {CLIP_SECONDS} segundos: {detail}")


def _acrcloud_identify(audio_path: Path, session: requests.Session) -> dict[str, Any]:
    access_key = _required_env("ACRCLOUD_ACCESS_KEY")
    secret = _required_env("ACRCLOUD_ACCESS_SECRET")
    host = _safe_host(_required_env("ACRCLOUD_HOST"))
    data_type = "audio"
    signature_version = "1"
    timestamp = str(int(time.time()))
    string_to_sign = "\n".join(("POST", ACR_ENDPOINT_PATH, access_key, data_type,
                                 signature_version, timestamp))
    signature = base64.b64encode(
        hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha1).digest()
    ).decode("ascii")
    data = {"access_key": access_key, "sample_bytes": str(audio_path.stat().st_size),
            "timestamp": timestamp, "signature": signature, "data_type": data_type,
            "signature_version": signature_version}
    with audio_path.open("rb") as audio:
        response = session.post(f"https://{host}{ACR_ENDPOINT_PATH}", data=data,
                                files={"sample": (audio_path.name, audio, "audio/mpeg")}, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise BenchmarkError("ACRCloud devolvió una respuesta JSON inesperada.")
    status = payload.get("status") or {}
    metadata = payload.get("metadata") or {}
    music = metadata.get("music") or []
    match = music[0] if music else {}
    artists = match.get("artists") or []
    artist = ", ".join(str(a.get("name", "")).strip() for a in artists if a.get("name"))
    external = match.get("external_ids") or {}
    return {"status_code": status.get("code"), "status_message": status.get("msg"),
            "title": match.get("title"), "artist": artist or None,
            "isrc": external.get("isrc"), "acrid": match.get("acrid")}


def _audd_identify(audio_path: Path, session: requests.Session) -> dict[str, Any]:
    token = _required_env("AUDD_API_TOKEN")
    with audio_path.open("rb") as audio:
        response = session.post(AUDD_ENDPOINT, data={"api_token": token},
                                files={"file": (audio_path.name, audio, "audio/mpeg")}, timeout=TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise BenchmarkError("AudD no confirmó una respuesta satisfactoria.")
    match = payload.get("result") or {}
    return {"title": match.get("title"), "artist": match.get("artist"),
            "album": match.get("album"), "isrc": match.get("isrc"),
            "song_link": match.get("song_link")}


@contextmanager
def _exclusive_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise BenchmarkError(f"Ya existe el bloqueo {lock_path}; comprueba que no haya otro benchmark activo.") from exc
    try:
        os.write(fd, str(os.getpid()).encode("ascii"))
        os.close(fd)
        yield
    finally:
        try:
            lock_path.unlink()
        except FileNotFoundError:
            pass


def _load_ledger(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"version": 1, "audd_attempts": 0, "audd": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise BenchmarkError(f"El contador AudD no se puede leer; no se continuará: {exc}") from exc
    if data.get("version") != 1 or not isinstance(data.get("audd"), dict):
        raise BenchmarkError("Formato del contador AudD desconocido; no se continuará.")
    return data


def _save_ledger(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".audd-ledger-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def _reserve_audd(ledger_path: Path, sample_key: str, cap: int) -> None:
    lock = ledger_path.with_suffix(ledger_path.suffix + ".lock")
    with _exclusive_lock(lock):
        ledger = _load_ledger(ledger_path)
        if sample_key in ledger["audd"]:
            raise BenchmarkError(f"AudD ya tiene un intento registrado para la canción {sample_key}; no se repetirá.")
        used = int(ledger.get("audd_attempts", 0))
        if used >= cap:
            raise BenchmarkError(f"Límite AudD alcanzado: {used}/{cap}. No se enviará la solicitud.")
        ledger["audd_attempts"] = used + 1
        ledger["audd"][sample_key] = {"state": "reserved", "reserved_at": int(time.time())}
        _save_ledger(ledger_path, ledger)


def _finish_audd(ledger_path: Path, sample_key: str, state: str) -> None:
    lock = ledger_path.with_suffix(ledger_path.suffix + ".lock")
    with _exclusive_lock(lock):
        ledger = _load_ledger(ledger_path)
        if sample_key in ledger["audd"]:
            ledger["audd"][sample_key]["state"] = state
            ledger["audd"][sample_key]["finished_at"] = int(time.time())
            _save_ledger(ledger_path, ledger)


def _compare(expected_title: str, expected_artist: str, expected_isrc: str, result: dict[str, Any]) -> str:
    if not result.get("title"):
        return "no_match"
    def norm(value: str) -> str:
        # Normalize accents before stripping punctuation so "Tú" and "Tu"
        # compare consistently across providers and CSV metadata.
        decomposed = unicodedata.normalize("NFKD", (value or "").casefold())
        without_marks = "".join(char for char in decomposed
                                if unicodedata.category(char) != "Mn")
        return re.sub(r"[^a-z0-9]+", "", without_marks)
    title_ok = norm(expected_title) == norm(str(result.get("title") or ""))
    expected_artist_norm = norm(expected_artist)
    result_artist_norm = norm(str(result.get("artist") or ""))
    artist_ok = bool(expected_artist_norm and result_artist_norm and
                     (expected_artist_norm in result_artist_norm or result_artist_norm in expected_artist_norm))
    expected_isrc_norm = norm(expected_isrc)
    result_isrc_norm = norm(str(result.get("isrc") or ""))
    if expected_isrc_norm and result_isrc_norm:
        return "match" if expected_isrc_norm == result_isrc_norm else "mismatch"
    return "match" if title_ok and artist_ok else "mismatch"


def run(args: argparse.Namespace) -> int:
    rows = _read_manifest(Path(args.manifest))
    selected = rows[:args.limit]
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    if not providers or any(p not in {"acrcloud", "audd"} for p in providers):
        raise BenchmarkError("--providers solo acepta acrcloud,audd.")
    if not args.live:
        print(f"DRY RUN: {len(selected)} canciones listas; proveedores={','.join(providers)}; 0 descargas; 0 solicitudes API.")
        print("El modo real requiere --live --confirm-live. Las llamadas de AudD se contabilizan antes de enviarse.")
        return 0
    if not args.confirm_live:
        raise BenchmarkError("Para llamadas reales debes indicar --live --confirm-live.")
    if "acrcloud" in providers:
        for name in ("ACRCLOUD_ACCESS_KEY", "ACRCLOUD_ACCESS_SECRET", "ACRCLOUD_HOST"):
            _required_env(name)
    if "audd" in providers:
        _required_env("AUDD_API_TOKEN")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise BenchmarkError("No se encontró ffmpeg. Instálalo antes de iniciar llamadas reales; no se ha consumido ninguna solicitud.")

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path = Path(args.audd_ledger)
    results: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers.update({"User-Agent": "CubatonRecognitionBenchmark/0.1"})
    for row in selected:
        sample_key = str(row["orden_publicacion"]).strip()
        record: dict[str, Any] = {
            "orden_publicacion": sample_key, "fecha_lanzamiento": row.get("fecha_lanzamiento", ""),
            "titulo_esperado": row.get("titulo", ""),
            "artista_referencia": row.get("preview_candidato_artista", ""),
            "isrc_referencia": row.get("preview_candidato_isrc", ""),
            "referencia": "metadatos_del_candidato_del_preview; no es ground-truth acústico independiente",
        }
        with tempfile.TemporaryDirectory(prefix="cubaton-bench-") as temp_dir:
            source = Path(temp_dir) / "source.audio"
            clip = Path(temp_dir) / "clip.mp3"
            try:
                _download_audio(row["preview_url"], source, session)
                _make_clip(source, clip, ffmpeg)
            except Exception as exc:
                record["preparacion_error"] = str(exc)
                results.append(record)
                continue
            if "acrcloud" in providers:
                try:
                    started = time.monotonic()
                    result = _acrcloud_identify(clip, session)
                    record["acrcloud"] = {**result, "elapsed_ms": round((time.monotonic()-started)*1000),
                                          "classification": _compare(row.get("preview_candidato_titulo", row["titulo"]),
                                                                      row.get("preview_candidato_artista", ""),
                                                                      row.get("preview_candidato_isrc", ""), result)}
                except Exception as exc:
                    record["acrcloud"] = {"error": str(exc)}
            if "audd" in providers:
                try:
                    _reserve_audd(ledger_path, sample_key, args.audd_cap)
                except Exception as exc:
                    record["audd"] = {"error": str(exc), "request_counted": False}
                else:
                    try:
                        started = time.monotonic()
                        result = _audd_identify(clip, session)
                        record["audd"] = {**result, "elapsed_ms": round((time.monotonic()-started)*1000),
                                          "classification": _compare(row.get("preview_candidato_titulo", row["titulo"]),
                                                                      row.get("preview_candidato_artista", ""),
                                                                      row.get("preview_candidato_isrc", ""), result)}
                        _finish_audd(ledger_path, sample_key, "completed")
                    except Exception as exc:
                        _finish_audd(ledger_path, sample_key, "error_or_interrupted")
                        record["audd"] = {"error": str(exc), "request_counted": True}
        results.append(record)
        _write_results(out_path, results)
        print(f"Procesada canción {sample_key}/{len(selected)}")
    _write_results(out_path, results)
    print(f"Informe guardado en {out_path}")
    if "audd" in providers and ledger_path.exists():
        ledger = _load_ledger(ledger_path)
        print(f"AudD: {ledger['audd_attempts']}/{args.audd_cap} intentos reservados en el contador local.")
    return 0


def _write_results(path: Path, rows: list[dict[str, Any]]) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default="cubaton-benchmark-sample-30.csv")
    parser.add_argument("--providers", default="acrcloud,audd")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--output", default="benchmark-results.json")
    parser.add_argument("--audd-ledger", default="audd-usage-ledger.json")
    parser.add_argument("--audd-cap", type=int, default=DEFAULT_AUDD_CAP)
    parser.add_argument("--live", action="store_true", help="Habilita descargas y llamadas reales; sin esta opción solo se valida el manifiesto.")
    parser.add_argument("--confirm-live", action="store_true", help="Confirmación explícita adicional.")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.limit < 1 or args.limit > 30:
        parser.error("--limit debe estar entre 1 y 30.")
    if args.audd_cap < 1 or args.audd_cap > DEFAULT_AUDD_CAP:
        parser.error("--audd-cap debe estar entre 1 y 300.")
    try:
        return run(args)
    except BenchmarkError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
