"""Auditoría conjunta Deezer + YouTube Music, sin publicar ni tocar el estado."""
from __future__ import annotations

import argparse
import io
import json
import re
from collections import Counter, defaultdict
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import bot
from artists import ARTISTAS
from release_link_resolver import resolver_enlace_ytmusic


PATRON_PROBLEMA_YTM = re.compile(r"^(?:AVISO:|ERROR\b|No se pudo obtener\b)", re.IGNORECASE)
PATRON_ERROR_DEEZER = re.compile(
    r"^\\s*Deezer:\\s*(?:"
    r"no se pudo leer el catálogo|"
    r"error\\b|"
    r"respuesta no JSON\\b|"
    r"/.* devolvió error"
    r")",
    re.IGNORECASE,
)


def _canales(artista: dict[str, Any]) -> list[str]:
    ids = list(artista.get("channel_ids") or [])
    if artista.get("channel_id"):
        ids.insert(0, artista["channel_id"])
    return list(dict.fromkeys(ids))


def _problemas_youtube(salida: str) -> list[str]:
    return [
        linea.strip() for linea in salida.splitlines()
        if PATRON_PROBLEMA_YTM.search(linea.strip())
    ]


def _problemas_deezer(salida: str) -> list[str]:
    """Conserva tanto el error general como el diagnóstico HTTP/API detallado."""
    return [
        linea.strip() for linea in salida.splitlines()
        if PATRON_ERROR_DEEZER.search(linea.strip())
    ]


def _anio(cancion: dict[str, Any]) -> int:
    return bot._anio_numerico(cancion)


def _es_del_anio(cancion: dict[str, Any], anio: int) -> bool:
    return _anio(cancion) == anio


def _resumen_cancion(cancion: dict[str, Any]) -> dict[str, Any]:
    return {
        "artista_monitorizado": cancion.get("artista_monitorizado"),
        "titulo": cancion.get("titulo"),
        "artistas": cancion.get("artistas"),
        "anio": cancion.get("anio"),
        "tipo": cancion.get("tipo"),
        "nombre_publicacion": cancion.get("nombre_publicacion"),
        "id": cancion.get("id"),
        "youtube_url": cancion.get("youtube_url"),
        "deezer_url": cancion.get("boton_url") or cancion.get("deezer_url"),
        "fuente": cancion.get("fuente", "ytmusic"),
    }


def comparar_catalogos(
    canciones_ytm: list[dict[str, Any]],
    canciones_deezer: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compara por artista monitorizado + título normalizado sin feat."""
    por_clave_ytm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cancion in canciones_ytm:
        por_clave_ytm[bot.clave_base_cancion(cancion)].append(cancion)

    claves_deezer = {bot.clave_base_cancion(c) for c in canciones_deezer}
    coincidencias = []
    solo_deezer = []
    solo_ytmusic = [
        cancion for cancion in canciones_ytm
        if bot.clave_base_cancion(cancion) not in claves_deezer
    ]
    for cancion in canciones_deezer:
        candidatos = por_clave_ytm.get(bot.clave_base_cancion(cancion), [])
        if candidatos:
            coincidencias.append({
                "deezer": _resumen_cancion(cancion),
                "ytmusic": _resumen_cancion(candidatos[0]),
                "candidatos_ytmusic": len(candidatos),
            })
        else:
            solo_deezer.append(cancion)
    return {
        "coincidencias": coincidencias,
        "solo_deezer": solo_deezer,
        "solo_ytmusic": solo_ytmusic,
    }


def resumir_catalogo_global(canciones: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Cuenta IDs únicos globalmente sin perder las asociaciones por artista.

    Una misma pista Deezer puede aparecer bajo varios artistas monitorizados.
    Esas asociaciones no deben confundirse con canciones distintas.
    """
    por_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    sin_id = 0

    for cancion in canciones:
        identificador = str(cancion.get("id") or "").strip()
        if not identificador:
            sin_id += 1
            continue
        por_id[identificador].append(cancion)

    repetidos = []
    compartidos = 0
    for identificador, grupo in por_id.items():
        if len(grupo) < 2:
            continue

        artistas = sorted({
            str(c.get("artista_monitorizado") or "").strip()
            for c in grupo
            if str(c.get("artista_monitorizado") or "").strip()
        })
        titulos = sorted({
            str(c.get("titulo") or "").strip()
            for c in grupo
            if str(c.get("titulo") or "").strip()
        })
        if len(artistas) > 1:
            compartidos += 1

        repetidos.append({
            "id": identificador,
            "apariciones": len(grupo),
            "artistas_monitorizados": artistas,
            "titulo": titulos[0] if len(titulos) == 1 else None,
            "titulos_distintos": titulos if len(titulos) > 1 else [],
        })

    repetidos.sort(key=lambda item: item["id"])
    return {
        "asociaciones_por_artista": len(canciones),
        "pistas_unicas_por_id": len(por_id),
        "asociaciones_duplicadas_por_id": sum(len(grupo) - 1 for grupo in por_id.values() if len(grupo) > 1),
        "pistas_sin_id": sin_id,
        "ids_repetidos": len(repetidos),
        "ids_compartidos_entre_artistas": compartidos,
        "ejemplos_ids_repetidos": repetidos[:100],
        "ids_repetidos_adicionales": max(0, len(repetidos) - 100),
    }


def seleccionar_muestra_resolver(
    canciones: list[dict[str, Any]],
    limite: int,
) -> list[dict[str, Any]]:
    """Selecciona hasta el límite de canciones únicas, respetando el orden Deezer."""
    if limite <= 0:
        return []
    muestra = []
    ids_vistos = set()
    claves_sin_id_vistas = set()
    for cancion in canciones:
        identificador = str(cancion.get("id") or "").strip()
        if identificador:
            if identificador in ids_vistos:
                continue
            ids_vistos.add(identificador)
        else:
            clave = (
                str(cancion.get("artista_monitorizado") or "").casefold(),
                bot.clave_base_cancion(cancion),
            )
            if clave in claves_sin_id_vistas:
                continue
            claves_sin_id_vistas.add(clave)
        muestra.append(cancion)
        if len(muestra) >= limite:
            break
    return muestra


def _normalizar_nombre_artista(nombre: str) -> str:
    """Normaliza diferencias tipográficas comunes sin cambiar el nombre mostrado."""
    normalizado = nombre.casefold().replace("&", " y ")
    normalizado = re.sub(r"[^\w\s]", " ", normalizado, flags=re.UNICODE)
    return " ".join(normalizado.split())


def seleccionar_artistas(artistas: list[dict[str, Any]], nombre: str | None = None) -> list[dict[str, Any]]:
    """Selecciona el catálogo completo o un único artista por nombre normalizado."""
    if not nombre:
        return [dict(a) for a in artistas]
    buscado = _normalizar_nombre_artista(nombre)
    seleccionados = [
        dict(a) for a in artistas
        if _normalizar_nombre_artista(str(a.get("nombre", ""))) == buscado
    ]
    if len(seleccionados) > 1:
        disponibles = ", ".join(str(a.get("nombre")) for a in seleccionados)
        raise ValueError(f"Nombre de artista ambiguo: {nombre}. Coincidencias: {disponibles}")
    if not seleccionados:
        disponibles = ", ".join(str(a.get("nombre")) for a in artistas)
        raise ValueError(f"Artista no configurado: {nombre}. Disponibles: {disponibles}")
    return seleccionados

def ejecutar(limite_resolver: int = 40, artista_nombre: str | None = None, anio: int = 2026) -> dict[str, Any]:
    anio_actual = anio
    originales = seleccionar_artistas(ARTISTAS, artista_nombre)
    with redirect_stdout(io.StringIO()):
        resueltos = bot.resolver_handles_artistas([dict(a) for a in originales])
    por_nombre = {a["nombre"]: a for a in resueltos}

    ytmusic = None
    error_inicio_ytm = None
    if any(_canales(a) for a in resueltos):
        try:
            ytmusic = bot.YTMusic()
        except Exception as error:
            error_inicio_ytm = f"{type(error).__name__}: {error}"

    ytm_por_artista: dict[str, list[dict[str, Any]]] = defaultdict(list)
    deezer_por_artista: dict[str, list[dict[str, Any]]] = defaultdict(list)
    estado_ytm: dict[str, dict[str, Any]] = {}
    estado_deezer: dict[str, dict[str, Any]] = {}
    total_ytm = 0
    total_deezer = 0

    # Historial temporal: marca cada fuente Deezer como inicializada sin
    # leer, crear ni guardar el historial persistente del bot.
    historial_temporal: set[str] = set()

    for original in originales:
        nombre = original["nombre"]
        artista = por_nombre.get(nombre, original)
        canales = _canales(artista)
        deezer_id = str(artista.get("deezer_id") or "").strip()

        if canales and ytmusic is None:
            estado_ytm[nombre] = {
                "estado": "error_inicio_ytmusic",
                "detalle": error_inicio_ytm or "No se pudo inicializar YTMusic.",
                "canales": canales,
                "canciones_anio_actual": 0,
            }
        elif canales:
            captura = io.StringIO()
            try:
                with redirect_stdout(captura):
                    canciones = bot.obtener_lanzamientos_artista(ytmusic, artista)
                diagnosticos = _problemas_youtube(captura.getvalue())
                actuales = [c for c in (canciones or []) if _es_del_anio(c, anio_actual)]
                unicas = {}
                for cancion in actuales:
                    unicas.setdefault(
                        cancion.get("id") or bot.clave_base_cancion(cancion),
                        cancion,
                    )
                actuales = list(unicas.values())
                ytm_por_artista[nombre].extend(actuales)
                total_ytm += len(actuales)
                estado_ytm[nombre] = {
                    "estado": (
                        "catalogo_incompleto" if diagnosticos
                        else "ok" if actuales
                        else "sin_lanzamientos_del_anio"
                    ),
                    "canales": canales,
                    "canciones_anio_actual": len(actuales),
                    "diagnosticos": diagnosticos[:20],
                    "diagnosticos_adicionales": max(0, len(diagnosticos) - 20),
                }
            except Exception as error:
                estado_ytm[nombre] = {
                    "estado": "error",
                    "canales": canales,
                    "canciones_anio_actual": 0,
                    "detalle": f"{type(error).__name__}: {error}",
                }
        elif original.get("handle") and nombre not in por_nombre:
            estado_ytm[nombre] = {
                "estado": "error_handle_no_resuelto",
                "canales": [],
                "canciones_anio_actual": 0,
            }
        else:
            estado_ytm[nombre] = {
                "estado": "pendiente_sin_canal_youtube",
                "canales": [],
                "canciones_anio_actual": 0,
            }

        if not deezer_id:
            estado_deezer[nombre] = {
                "estado": "sin_deezer_id",
                "canciones_anio_actual": 0,
            }
            continue

        historial_temporal.add(f"base:deezer:{deezer_id}")
        captura_deezer = io.StringIO()
        try:
            with redirect_stdout(captura_deezer):
                canciones_dz = bot.buscar_lanzamientos_deezer(
                    artista,
                    historial_temporal,
                )
            errores_dz = _problemas_deezer(captura_deezer.getvalue())
            actuales_dz = [
                c for c in (canciones_dz or []) if _es_del_anio(c, anio_actual)
            ]
            unicas_dz = {}
            for cancion in actuales_dz:
                unicas_dz.setdefault(
                    cancion.get("id") or bot.clave_base_cancion(cancion),
                    cancion,
                )
            actuales_dz = list(unicas_dz.values())
            deezer_por_artista[nombre].extend(actuales_dz)
            total_deezer += len(actuales_dz)
            estado_deezer[nombre] = {
                "estado": (
                    "error_catalogo" if errores_dz
                    else "ok" if actuales_dz
                    else "sin_lanzamientos_del_anio"
                ),
                "canciones_anio_actual": len(actuales_dz),
                "diagnosticos": errores_dz[:20],
                "diagnosticos_adicionales": max(0, len(errores_dz) - 20),
            }
        except Exception as error:
            estado_deezer[nombre] = {
                "estado": "error",
                "canciones_anio_actual": 0,
                "detalle": f"{type(error).__name__}: {error}",
            }

    canciones_ytm = [c for grupo in ytm_por_artista.values() for c in grupo]
    canciones_deezer = [c for grupo in deezer_por_artista.values() for c in grupo]
    comparacion = comparar_catalogos(canciones_ytm, canciones_deezer)
    resumen_global_ytm = resumir_catalogo_global(canciones_ytm)
    resumen_global_deezer = resumir_catalogo_global(canciones_deezer)
    muestra = seleccionar_muestra_resolver(
        comparacion["solo_deezer"],
        max(0, limite_resolver),
    )

    pruebas_resolver = []
    for cancion in muestra:
        nombre = str(cancion.get("artista_monitorizado") or "")
        try:
            resultado = resolver_enlace_ytmusic(cancion)
            pruebas_resolver.append({
                "cancion": _resumen_cancion(cancion),
                "estado_catalogo_ytmusic": estado_ytm.get(nombre, {}).get("estado"),
                "resolucion": resultado.get("resolucion_ytmusic", "sin_dato"),
                "enlace_final": resultado.get("boton_url") or resultado.get("youtube_url"),
                "enlace_deezer_conservado": resultado.get("deezer_url") or cancion.get("boton_url"),
                "video_id_ytmusic": resultado.get("video_id_ytmusic"),
                "puntuacion_ytmusic": resultado.get("puntuacion_ytmusic"),
                "error": resultado.get("error_resolucion_ytmusic"),
            })
        except Exception as error:
            pruebas_resolver.append({
                "cancion": _resumen_cancion(cancion),
                "estado_catalogo_ytmusic": estado_ytm.get(nombre, {}).get("estado"),
                "resolucion": "error_no_controlado",
                "error": f"{type(error).__name__}: {error}",
            })

    return {
        "modo": "solo_lectura",
        "fecha_utc": datetime.now(timezone.utc).isoformat(),
        "anio_comparado": anio_actual,
        "artistas_configurados": len(originales),
        "artista_solicitado": artista_nombre,
        "artistas_auditados": [a["nombre"] for a in originales],
        "reglas": {
            "fuentes": ["YouTube Music", "Deezer"],
            "comparacion": "artista monitorizado + título normalizado sin feat",
            "conteos": "los totales originales son asociaciones por artista; catalogos_globales separa IDs únicos y asociaciones repetidas",
            "resolver": "canciones Deezer sin coincidencia en catálogo YTM; máximo el límite configurado, sin repetir IDs",
            "historial": "set temporal en memoria; nunca se lee ni guarda state/releases.json",
            "telegram": "no se llama a Telegram ni a funciones de publicación",
        },
        "resumen": {
            "ytmusic_canciones_anio_actual": total_ytm,
            "deezer_canciones_anio_actual": total_deezer,
            "ytmusic_pistas_unicas_por_id": resumen_global_ytm["pistas_unicas_por_id"],
            "ytmusic_asociaciones_duplicadas_por_id": resumen_global_ytm["asociaciones_duplicadas_por_id"],
            "deezer_pistas_unicas_por_id": resumen_global_deezer["pistas_unicas_por_id"],
            "deezer_asociaciones_duplicadas_por_id": resumen_global_deezer["asociaciones_duplicadas_por_id"],
            "deezer_ids_compartidos_entre_artistas": resumen_global_deezer["ids_compartidos_entre_artistas"],
            "coincidencias_entre_fuentes": len(comparacion["coincidencias"]),
            "canciones_solo_deezer": len(comparacion["solo_deezer"]),
            "canciones_solo_ytmusic": len(comparacion["solo_ytmusic"]),
            "muestra_resolver_intentada": len(pruebas_resolver),
            "resoluciones": dict(Counter(x["resolucion"] for x in pruebas_resolver)),
            "estados_ytmusic": dict(Counter(x["estado"] for x in estado_ytm.values())),
            "estados_deezer": dict(Counter(x["estado"] for x in estado_deezer.values())),
        },
        "catalogos_globales": {
            "ytmusic": resumen_global_ytm,
            "deezer": resumen_global_deezer,
        },
        "artistas": {
            nombre: {"ytmusic": estado_ytm.get(nombre), "deezer": estado_deezer.get(nombre)}
            for nombre in [a["nombre"] for a in originales]
        },
        "catalogos": {
            "ytmusic": [_resumen_cancion(c) for c in canciones_ytm],
            "deezer": [_resumen_cancion(c) for c in canciones_deezer],
        },
        "coincidencias": comparacion["coincidencias"][:200],
        "coincidencias_adicionales": max(0, len(comparacion["coincidencias"]) - 200),
        "canciones_solo_ytmusic": [
            _resumen_cancion(c) for c in comparacion["solo_ytmusic"][:200]
        ],
        "canciones_solo_ytmusic_adicionales": max(
            0, len(comparacion["solo_ytmusic"]) - 200
        ),
        "resoluciones_ytmusic": pruebas_resolver,
        "canciones_solo_deezer_no_probadas": max(
            0, len(comparacion["solo_deezer"]) - len(muestra)
        ),
        "garantias": {
            "telegram_contactado": False,
            "estado_leido": False,
            "estado_escrito": False,
            "configuracion_produccion_modificada": False,
            "buscar_deezer_produccion_activado": False,
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artist",
        help="Nombre de un artista del catálogo; si se omite, audita todos.",
    )
    parser.add_argument(
        "--year", type=int, default=2026, choices=(2026,),
        help="Año auditado (solo 2026).",
    )
    parser.add_argument(
        "--max-resolver-candidates",
        type=int,
        default=40,
        help="Máximo de canciones Deezer únicas a probar.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Ruta opcional para guardar el JSON del informe fuera de state/.",
    )
    args = parser.parse_args()
    informe = ejecutar(args.max_resolver_candidates, args.artist, args.year)
    contenido = json.dumps(informe, ensure_ascii=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(contenido + "\n", encoding="utf-8")

    print("AUDITORÍA CONJUNTA DE FUENTES — SOLO LECTURA")
    print(f"Año comparado: {informe['anio_comparado']}")
    print(f"Artistas auditados: {informe['artistas_auditados']}")
    for clave, etiqueta in (
        ("ytmusic_canciones_anio_actual", "YouTube Music"),
        ("deezer_canciones_anio_actual", "Deezer"),
        ("coincidencias_entre_fuentes", "Coincidencias entre fuentes"),
        ("canciones_solo_deezer", "Solo Deezer"),
        ("muestra_resolver_intentada", "Resolver probado"),
    ):
        print(f"{etiqueta}: {informe['resumen'][clave]}")
    print(f"Solo YouTube Music: {informe['resumen']['canciones_solo_ytmusic']}")
    print(f"Resoluciones: {json.dumps(informe['resumen']['resoluciones'], ensure_ascii=False)}")
    print("\nINFORME_JSON_BEGIN")
    print(contenido)
    print("INFORME_JSON_END")
    print("\nTelegram no contactado; estado no leído ni modificado.")


if __name__ == "__main__":
    main()
