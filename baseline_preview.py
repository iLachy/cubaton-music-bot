"""Previsualización de línea base con validación estricta del catálogo.

Solo lectura: no consulta Telegram ni modifica archivos de estado. Una selección
solo se acepta si la lectura del catálogo no produjo avisos ni errores.
"""
from __future__ import annotations

import io
import json
import re
from collections import Counter
from contextlib import redirect_stdout

import bot
from artists import ARTISTAS


def _canales(artista):
    ids = list(artista.get("channel_ids") or [])
    if not ids and artista.get("channel_id"):
        ids = [artista["channel_id"]]
    return list(dict.fromkeys(ids))


def _clave_orden(cancion):
    """Año primero; luego single; dentro del catálogo, orden de recencia."""
    try:
        anio = int(str(cancion.get("anio") or "").strip())
    except (TypeError, ValueError):
        anio = 0
    try:
        orden = int(cancion.get("_orden_origen", 10**9))
    except (TypeError, ValueError):
        orden = 10**9
    return (
        anio,
        1 if str(cancion.get("tipo") or "").casefold() == "single" else 0,
        -orden,
    )


def seleccionar_ultima(canciones):
    if not canciones:
        return None
    return max(canciones, key=_clave_orden)


def _problemas_catalogo(salida):
    """Detecta diagnósticos al inicio de línea, no palabras dentro de títulos."""
    patron = re.compile(r"^(?:AVISO:|ERROR\b|No se pudo obtener\b)")
    return [
        linea.strip()
        for linea in salida.splitlines()
        if patron.search(linea.strip())
    ]


def ejecutar():
    artistas = bot.resolver_handles_artistas(
        [dict(artista) for artista in ARTISTAS]
    )
    ytmusic = bot.YTMusic()

    seleccionados = []
    resumen = []
    errores = []

    print("PREVISUALIZACIÓN DE LÍNEA BASE — SOLO LECTURA")
    print("No se enviarán mensajes ni se guardará estado.")
    print(f"Artistas configurados: {len(ARTISTAS)}")
    artistas_con_canal = [artista for artista in artistas if _canales(artista)]
    print(f"Artistas con configuración YouTube resuelta: {len(artistas_con_canal)}")

    nombres_con_canal = {a["nombre"] for a in artistas_con_canal}
    for artista_original in ARTISTAS:
        nombre = artista_original["nombre"]
        if _canales(artista_original) or nombre in nombres_con_canal:
            continue
        if artista_original.get("handle"):
            error = f"No se pudo resolver el handle {artista_original['handle']}."
            errores.append({"artista": nombre, "error": error})
            resumen.append({
                "artista": nombre,
                "estado": "error_handle_no_resuelto",
                "canciones": 0,
                "error": error,
                "seleccion": None,
            })
        else:
            resumen.append({
                "artista": nombre,
                "estado": "pendiente_sin_canal_youtube",
                "canciones": 0,
                "seleccion": None,
                "detalle": "No tiene canal YouTube configurado; requiere resolver fuente.",
            })

    for indice, artista in enumerate(artistas_con_canal, start=1):
        nombre = artista["nombre"]
        canales = _canales(artista)
        print(f"[{indice}/{len(artistas_con_canal)}] {nombre} ({len(canales)} canal(es))")
        captura = io.StringIO()
        try:
            with redirect_stdout(captura):
                canciones = bot.obtener_lanzamientos_artista(ytmusic, artista)
            diagnostico = captura.getvalue()
            for linea in diagnostico.splitlines():
                print(f"  {linea}")

            problemas = _problemas_catalogo(diagnostico)
            if problemas:
                detalle = " | ".join(problemas)
                errores.append({
                    "artista": nombre,
                    "error": "Catálogo incompleto o con errores: " + detalle,
                })
                resumen.append({
                    "artista": nombre,
                    "estado": "catalogo_incompleto",
                    "canales": canales,
                    "canciones": len(canciones or []),
                    "problemas": problemas,
                    "seleccion": None,
                })
                print("  SELECCIÓN DESCARTADA: lectura del catálogo no íntegra.")
                continue

            if not canciones:
                error = (
                    "El catálogo no devolvió pistas; no se puede afirmar "
                    "que la selección sea la última."
                )
                errores.append({"artista": nombre, "error": error})
                resumen.append({
                    "artista": nombre,
                    "estado": "catalogo_vacio",
                    "canales": canales,
                    "canciones": 0,
                    "error": error,
                    "seleccion": None,
                })
                print(f"  ERROR: {error}")
                continue

            # Una misma pista puede aparecer en varios canales del artista.
            por_id = {}
            for cancion in canciones:
                cancion_id = cancion.get("id")
                if not cancion_id:
                    continue
                existente = por_id.get(cancion_id)
                if existente is None or _clave_orden(cancion) > _clave_orden(existente):
                    por_id[cancion_id] = cancion

            catalogo = list(por_id.values())
            ultima = seleccionar_ultima(catalogo)
            if ultima is None:
                raise RuntimeError("No hay pistas con identificador válido.")

            seleccion = {
                "id": ultima.get("id"),
                "video_id": ultima.get("video_id"),
                "titulo": ultima.get("titulo"),
                "artistas": ultima.get("artistas"),
                "artista_monitorizado": nombre,
                "tipo": ultima.get("tipo"),
                "anio": ultima.get("anio") or "",
                "nombre_publicacion": ultima.get("nombre_publicacion"),
                "youtube_url": ultima.get("youtube_url"),
                "album_browse_id": ultima.get("album_browse_id"),
                "canal_origen": ultima.get("_canal_origen"),
                "orden_origen": ultima.get("_orden_origen"),
                "criterio_orden": list(_clave_orden(ultima)),
                "confianza_anio": bool(bot._anio_numerico(ultima)),
            }
            seleccionados.append(seleccion)
            resumen.append({
                "artista": nombre,
                "estado": "ok",
                "canales": canales,
                "canciones": len(catalogo),
                "seleccion": seleccion,
            })
            print(
                f"  {len(catalogo)} pistas | última propuesta: "
                f"{seleccion['titulo']} ({seleccion['anio'] or 'año desconocido'})"
            )
        except Exception as error:
            errores.append({"artista": nombre, "error": str(error)})
            resumen.append({
                "artista": nombre,
                "estado": "error",
                "canales": canales,
                "canciones": 0,
                "error": str(error),
                "seleccion": None,
            })
            print(f"  ERROR: {type(error).__name__}: {error}")

    informe = {
        "modo": "solo_lectura",
        "artistas_configurados": len(ARTISTAS),
        "artistas_con_youtube": len(artistas_con_canal),
        "selecciones": len(seleccionados),
        "errores": errores,
        "resumen": resumen,
        "seleccionados": seleccionados,
    }

    print("\nRESUMEN POR ARTISTA")
    for item in resumen:
        if item["estado"] == "ok":
            s = item["seleccion"]
            print(
                f"- {item['artista']}: {s['titulo']} | {s['tipo']} | "
                f"{s['anio'] or 'año desconocido'} | {s['youtube_url']}"
            )
        else:
            print(f"- {item['artista']}: {item['estado']}")

    print("\nINFORME_JSON_BEGIN")
    print(json.dumps(informe, ensure_ascii=False, indent=2))
    print("INFORME_JSON_END")
    print("\nNo se contactó Telegram. No se modificó ningún estado.")

    # Fallar cerrado ante cualquier catálogo no verificable.
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    ejecutar()
