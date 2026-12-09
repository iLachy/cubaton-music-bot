"""Auditoría real en seco de la política anual; nunca publica ni usa estado persistente."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import bot
from artists import ARTISTAS
from release_year_policy import evaluar_lanzamiento


def resumir_cancion(cancion: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    return {
        "artista_monitorizado": cancion.get("artista_monitorizado"),
        "titulo": cancion.get("titulo"),
        "artistas": cancion.get("artistas"),
        "anio": cancion.get("anio"),
        "tipo": cancion.get("tipo"),
        "nombre_publicacion": cancion.get("nombre_publicacion"),
        "id": cancion.get("id"),
        "fuente": cancion.get("fuente", "ytmusic"),
        "decision": decision.get("decision"),
        "motivo": decision.get("motivo"),
        "incluir_tracklist_completo": decision.get("incluir_tracklist_completo", False),
    }


def clasificar_canciones(
    canciones: list[dict[str, Any]],
    artista: str,
    anio: int,
) -> dict[str, Any]:
    """Clasifica pistas normalizadas sin consultar ni mutar historial."""
    grupos = {"incluir": [], "excluir": [], "revision_manual": []}
    ids_vistos: set[str] = set()
    for cancion in canciones or []:
        identificador = str(cancion.get("id") or "").strip()
        if identificador and identificador in ids_vistos:
            continue
        if identificador:
            ids_vistos.add(identificador)

        decision = bot.evaluar_cancion_para_detector(
            cancion,
            artista,
            historial_ids=(),
            current_year=anio,
        )
        destino = decision.get("decision")
        if destino not in grupos:
            destino = "revision_manual"
            decision = {**decision, "decision": destino, "motivo": "decision_no_reconocida"}
        grupos[destino].append(resumir_cancion(cancion, decision))

    return {
        "conteos": {clave: len(valor) for clave, valor in grupos.items()},
        "canciones": grupos,
    }


def _tipo_deezer(album: dict[str, Any]) -> str:
    tipo = str(album.get("record_type") or "").casefold()
    if tipo == "single":
        return "Single"
    if tipo == "ep":
        return "EP"
    return "Album"


def auditar_deezer(artista: dict[str, Any], anio: int) -> dict[str, Any]:
    """Lee álbumes Deezer; solo descarga pistas de lanzamientos elegibles."""
    deezer_id = str(artista.get("deezer_id") or "").strip()
    nombre = artista["nombre"]
    if not deezer_id:
        return {"estado": "sin_deezer_id", "albumes": {}, "pistas": {
            "conteos": {"incluir": 0, "excluir": 0, "revision_manual": 0},
            "canciones": {"incluir": [], "excluir": [], "revision_manual": []},
        }}

    albumes = bot._albumes_deezer(deezer_id)
    if albumes is None:
        return {"estado": "error_catalogo", "detalle": "No se pudo leer el catálogo Deezer."}

    resumen_albumes = {"incluir": [], "excluir": [], "revision_manual": []}
    canciones_elegibles = []
    ids_temporales: set[str] = set()

    for album in albumes:
        if not isinstance(album, dict) or not album.get("id"):
            continue
        lanzamiento = {
            "year": album.get("release_date"),
            "type": _tipo_deezer(album),
        }
        decision = evaluar_lanzamiento(lanzamiento, current_year=anio)
        destino = decision["decision"]
        resumen = {
            "id": str(album.get("id")),
            "titulo": album.get("title"),
            "fecha_lanzamiento": album.get("release_date"),
            "tipo": lanzamiento["type"],
            "decision": destino,
            "motivo": decision["motivo"],
        }
        resumen_albumes[destino].append(resumen)

        if destino != "incluir":
            continue

        pistas = bot._canciones_de_album_deezer(
            nombre,
            deezer_id,
            album["id"],
            album,
            ids_temporales,
        )
        if pistas is None:
            resumen["error_detalle_album"] = "No se pudo leer el detalle o alguna pista; revisar/reintentar."
            continue
        canciones_elegibles.extend(pistas)

    clasificacion = clasificar_canciones(canciones_elegibles, nombre, anio)
    return {
        "estado": "ok",
        "albumes": {clave: len(valor) for clave, valor in resumen_albumes.items()},
        "detalle_albumes": resumen_albumes,
        "pistas": clasificacion,
    }


def ejecutar(anio: int | None = None) -> dict[str, Any]:
    anio = anio or datetime.now(timezone.utc).year
    artistas = [dict(artista) for artista in ARTISTAS]
    with contextlib.redirect_stdout(io.StringIO()):
        artistas_resueltos = bot.resolver_handles_artistas(artistas)
    resueltos_por_nombre = {artista["nombre"]: artista for artista in artistas_resueltos}

    informe_artistas = {}
    ytmusic = None
    error_ytm = None
    if any(a.get("channel_id") or a.get("channel_ids") for a in artistas_resueltos):
        try:
            ytmusic = bot.YTMusic()
        except Exception as error:
            error_ytm = f"{type(error).__name__}: {error}"

    for original in artistas:
        nombre = original["nombre"]
        artista = resueltos_por_nombre.get(nombre, original)
        ytmusic_resultado: dict[str, Any]
        canales = artista.get("channel_ids") or ([artista["channel_id"]] if artista.get("channel_id") else [])
        if not canales:
            ytmusic_resultado = {"estado": "sin_canal_youtube"}
        elif ytmusic is None:
            ytmusic_resultado = {"estado": "error_inicio", "detalle": error_ytm or "YTMusic no disponible"}
        else:
            captura = io.StringIO()
            try:
                with contextlib.redirect_stdout(captura):
                    catalogo = bot.obtener_lanzamientos_artista(ytmusic, artista)
                ytmusic_resultado = {
                    "estado": "ok",
                    **clasificar_canciones(catalogo or [], nombre, anio),
                    "diagnosticos": [
                        linea.strip() for linea in captura.getvalue().splitlines()
                        if linea.strip().startswith(("AVISO:", "ERROR"))
                    ][:30],
                }
            except Exception as error:
                ytmusic_resultado = {
                    "estado": "error",
                    "detalle": f"{type(error).__name__}: {error}",
                }

        try:
            deezer_resultado = auditar_deezer(artista, anio)
        except Exception as error:
            deezer_resultado = {
                "estado": "error",
                "detalle": f"{type(error).__name__}: {error}",
            }

        informe_artistas[nombre] = {
            "ytmusic": ytmusic_resultado,
            "deezer": deezer_resultado,
        }

    resumen = Counter()
    for datos in informe_artistas.values():
        for fuente in ("ytmusic", "deezer"):
            resultado = datos[fuente]
            for decision, cantidad in (resultado.get("conteos") or resultado.get("pistas", {}).get("conteos") or {}).items():
                resumen[f"{fuente}_{decision}"] += cantidad

    return {
        "modo": "auditoria_real_solo_lectura",
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "anio_evaluado": anio,
        "artistas_configurados": len(artistas),
        "artistas_resueltos": len(artistas_resueltos),
        "resumen": dict(resumen),
        "artistas": informe_artistas,
        "garantias": {
            "telegram_contactado": False,
            "publicaciones_iniciadas": False,
            "estado_produccion_leido": False,
            "estado_produccion_escrito": False,
            "configuracion_modificada": False,
            "busqueda_deezer_produccion_activada": False,
            "historial_usado": "ninguno; deduplicación local temporal por ID",
            "resolucion_de_previews": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, default=None, help="Año a evaluar; por defecto el año UTC actual.")
    parser.add_argument("--output", type=Path, default=Path("release-policy-dry-run-report.json"))
    args = parser.parse_args()

    informe = ejecutar(args.year)
    contenido = json.dumps(informe, ensure_ascii=False, indent=2)
    args.output.write_text(contenido + "\n", encoding="utf-8")
    print("AUDITORÍA DE POLÍTICA ANUAL — SOLO LECTURA")
    print(f"Año evaluado: {informe['anio_evaluado']}")
    print(f"Artistas configurados: {informe['artistas_configurados']}")
    print(f"Artistas resueltos: {informe['artistas_resueltos']}")
    for clave, valor in sorted(informe["resumen"].items()):
        print(f"{clave}: {valor}")
    print(f"Informe JSON: {args.output}")
    print("Telegram no contactado; estado de producción no leído ni modificado.")


if __name__ == "__main__":
    main()
