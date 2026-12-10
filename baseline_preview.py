"""Previsualización de la línea base Deezer, en modo estrictamente de solo lectura.

No consulta YouTube Music ni Telegram y no modifica archivos de estado.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import bot
from artists import ARTISTAS


def _fecha_valida(album):
    try:
        return datetime.strptime(
            str(album.get("release_date") or "")[:10],
            "%Y-%m-%d",
        ).date()
    except (TypeError, ValueError):
        return None


def ejecutar():
    seleccionados = []
    resumen = []
    errores = []
    revision_manual = []

    print("PREVISUALIZACIÓN DE LÍNEA BASE DEEZER — SOLO LECTURA")
    print("No se enviarán mensajes ni se guardará estado.")
    print(f"Artistas configurados: {len(ARTISTAS)}")
    artistas_con_deezer = [
        artista for artista in ARTISTAS if artista.get("deezer_id")
    ]
    print(f"Artistas con Deezer ID: {len(artistas_con_deezer)}")

    for indice, artista in enumerate(ARTISTAS, start=1):
        nombre = artista["nombre"]
        deezer_id = str(artista.get("deezer_id") or "").strip()
        print(f"[{indice}/{len(ARTISTAS)}] {nombre}")
        if not deezer_id:
            detalle = "No tiene deezer_id; requiere configuración manual."
            revision_manual.append({"artista": nombre, "motivo": "sin_perfil_deezer"})
            resumen.append({
                "artista": nombre,
                "estado": "revision_manual",
                "motivo": "sin_perfil_deezer",
                "seleccion": None,
                "detalle": detalle,
            })
            print(f"  REVISIÓN MANUAL: {detalle}")
            continue

        try:
            albumes = bot._albumes_deezer(deezer_id)
            if albumes is None:
                raise RuntimeError("No se pudo leer el catálogo de Deezer.")

            albumes_validos = [
                album for album in albumes
                if isinstance(album, dict) and album.get("id")
            ]
            sin_fecha = [
                album for album in albumes_validos
                if _fecha_valida(album) is None
            ]
            if sin_fecha:
                raise RuntimeError(
                    f"{len(sin_fecha)} lanzamiento(s) sin fecha Deezer; "
                    "no se puede confirmar cuál es el más reciente."
                )

            fechados = [
                (_fecha_valida(album), album)
                for album in albumes_validos
                if _fecha_valida(album) <= datetime.now(timezone.utc).date()
            ]
            if not fechados:
                raise RuntimeError(
                    "No hay lanzamientos con fecha Deezer verificable."
                )

            fecha, album = max(fechados, key=lambda item: item[0])
            pistas = bot._canciones_de_album_deezer(
                nombre,
                deezer_id,
                album["id"],
                album,
                set(),
            )
            if pistas is None:
                raise RuntimeError(
                    "No se pudo obtener el detalle completo del lanzamiento."
                )
            if not pistas:
                raise RuntimeError(
                    "El lanzamiento más reciente no contiene pistas atribuibles al artista."
                )

            primera = pistas[0]
            seleccion = {
                "id": primera.get("id"),
                "titulo": primera.get("titulo"),
                "artistas": primera.get("artistas"),
                "artista_monitorizado": nombre,
                "tipo": primera.get("tipo"),
                "anio": fecha.year,
                "fecha_lanzamiento_deezer": fecha.isoformat(),
                "nombre_publicacion": primera.get("nombre_publicacion"),
                "deezer_url": primera.get("boton_url"),
                "portada_url": primera.get("portada_url"),
                "pistas_del_lanzamiento": len(pistas),
                "album_id_deezer": str(album["id"]),
            }
            seleccionados.append(seleccion)
            resumen.append({
                "artista": nombre,
                "estado": "ok",
                "pistas": len(pistas),
                "seleccion": seleccion,
            })
            print(
                f"  {len(pistas)} pista(s) | lanzamiento más reciente: "
                f"{album.get('title')} ({fecha.isoformat()})"
            )
        except Exception as error:
            detalle = f"{type(error).__name__}: {error}"
            errores.append({"artista": nombre, "error": detalle})
            resumen.append({
                "artista": nombre,
                "estado": "error",
                "seleccion": None,
                "error": detalle,
            })
            print(f"  ERROR: {detalle}")

    informe = {
        "modo": "solo_lectura",
        "fuente": "Deezer exclusivamente",
        "fuente_fecha": "Deezer release_date exclusivamente",
        "artistas_configurados": len(ARTISTAS),
        "artistas_con_deezer_id": len(artistas_con_deezer),
        "selecciones": len(seleccionados),
        "errores": errores,
        "artistas_revision_manual": len(revision_manual),
        "revision_manual": revision_manual,
        "resumen": resumen,
        "seleccionados": seleccionados,
        "garantias": {
            "telegram_contactado": False,
            "ytmusic_usado_para_deteccion": False,
            "estado_leido": False,
            "estado_escrito": False,
        },
    }

    print(f"Artistas pendientes de revisión manual: {len(revision_manual)}")
    print("\nRESUMEN POR ARTISTA")
    for item in resumen:
        if item["estado"] == "ok":
            seleccion = item["seleccion"]
            print(
                f"- {item['artista']}: {seleccion['titulo']} | "
                f"{seleccion['fecha_lanzamiento_deezer']} | "
                f"{seleccion['deezer_url']}"
            )
        else:
            print(f"- {item['artista']}: {item['estado']}")

    print("\nINFORME_JSON_BEGIN")
    print(json.dumps(informe, ensure_ascii=False, indent=2))
    print("INFORME_JSON_END")
    print("\nNo se contactó Telegram. No se leyó ni modificó ningún estado.")
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    ejecutar()
