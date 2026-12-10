"""Auditoría de descubrimiento en modo estrictamente de solo lectura.

No importa ni ejecuta el flujo de publicación, no llama a Telegram y nunca
guarda cambios en state/releases.json ni state/telegram_messages.json.
"""

from datetime import datetime, timezone

import bot
from artists import ARTISTAS
from config import MAX_ANTIGUEDAD_ANIOS


def ejecutar_auditoria():
    """Audita candidatos Deezer con historial temporal vacío y sin estado real."""
    canciones_trabajo = set()
    detectadas = set()
    candidatas = []
    errores = 0
    revision_manual = []
    total_tracks = 0

    print("=" * 76)
    print("AUDITORÍA DE DESCUBRIMIENTO DEEZER — SOLO LECTURA")
    print(f"Fecha UTC: {datetime.now(timezone.utc).isoformat()}")
    print(f"Artistas configurados: {len(ARTISTAS)}")
    print(
        "Artistas con Deezer ID: "
        f"{sum(bool(a.get('deezer_id')) for a in ARTISTAS)}"
    )
    print("Fuente única de detección y fechas: Deezer")
    print("Historial persistente: no leído; deduplicación temporal en memoria")
    print("=" * 76)

    for numero, artista in enumerate(ARTISTAS, start=1):
        nombre = artista["nombre"]
        print(f"\n[{numero}/{len(ARTISTAS)}] {nombre}")
        if not artista.get("deezer_id"):
            revision_manual.append({"artista": nombre, "motivo": "sin_perfil_deezer"})
            print("  REVISIÓN MANUAL: sin perfil/ID de Deezer; no se usa otra fuente.")
            continue

        try:
            canciones = bot.buscar_lanzamientos_deezer(
                artista,
                canciones_trabajo,
            )
            total_artista = len(canciones or [])
            total_tracks += total_artista

            nuevas_artista = 0
            antiguas_artista = 0
            duplicadas_artista = 0

            for cancion in canciones or []:
                cancion_id = cancion["id"]
                clave = bot.clave_cancion(cancion)
                clave_base = bot.clave_base_cancion(cancion)

                if (
                    cancion_id in canciones_trabajo
                    or clave in canciones_trabajo
                    or clave_base in canciones_trabajo
                    or cancion_id in detectadas
                    or clave in detectadas
                    or clave_base in detectadas
                ):
                    duplicadas_artista += 1
                    continue

                anio = bot._anio_numerico(cancion)
                limite = datetime.now(timezone.utc).year - MAX_ANTIGUEDAD_ANIOS
                if anio and anio < limite:
                    antiguas_artista += 1
                    canciones_trabajo.add(cancion_id)
                    bot.registrar_claves_cancion(canciones_trabajo, cancion)
                    continue

                detectadas.add(cancion_id)
                detectadas.add(clave)
                detectadas.add(clave_base)
                candidatas.append(cancion)
                nuevas_artista += 1

            print(
                f"  Pistas recuperadas: {total_artista} | "
                f"candidatas nuevas: {nuevas_artista} | "
                f"duplicadas: {duplicadas_artista} | "
                f"antiguas: {antiguas_artista}"
            )
        except Exception as error:
            errores += 1
            print(f"  ERROR en {nombre}: {type(error).__name__}: {error}")

    print("\n" + "=" * 76)
    print("CANDIDATAS QUE EL DETECTOR DEEZER CONSIDERARÍA")
    print(f"Total de pistas recuperadas: {total_tracks}")
    print(f"Total de candidatas nuevas: {len(candidatas)}")
    print(f"Artistas con error: {errores}")
    print(f"Artistas pendientes de revisión manual (sin Deezer): {len(revision_manual)}")
    for pendiente in revision_manual:
        print(f"  - {pendiente['artista']}: {pendiente['motivo']}")
    print("=" * 76)

    for numero, cancion in enumerate(candidatas, start=1):
        print(
            f"\n{numero}. {cancion.get('artistas')} — "
            f"{cancion.get('titulo')}"
        )
        print(
            f"   Monitorizado: {cancion.get('artista_monitorizado')} | "
            f"Fecha Deezer: {cancion.get('fecha_lanzamiento_deezer') or cancion.get('anio') or 'desconocida'} | "
            f"Tipo: {cancion.get('tipo')} | "
            f"Lanzamiento: {cancion.get('nombre_publicacion')}"
        )
        print(f"   Deezer: {cancion.get('boton_url')}")

    print("\nAUDITORÍA FINALIZADA.")
    print("No se enviaron mensajes a Telegram.")
    print("No se leyó ni modificó ningún archivo de estado.")
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    ejecutar_auditoria()
