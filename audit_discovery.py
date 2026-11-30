"""Auditoría de descubrimiento en modo estrictamente de solo lectura.

No importa ni ejecuta el flujo de publicación, no llama a Telegram y nunca
guarda cambios en state/releases.json ni state/telegram_messages.json.
"""

from datetime import datetime, timezone

import bot
from artists import ARTISTAS
from config import BUSCAR_COLABORACIONES, BUSCAR_EN_DEEZER, MAX_ANTIGUEDAD_ANIOS


def _ids_canales(artistas):
    ids = set()
    for artista in artistas:
        if artista.get("channel_id"):
            ids.add(artista["channel_id"])
        ids.update(artista.get("channel_ids") or [])
    return ids


def ejecutar_auditoria():
    estado = bot.cargar_estado()
    if estado is None:
        raise RuntimeError(
            "No existe state/releases.json. La auditoría se detiene para "
            "no confundir una línea base vacía con lanzamientos nuevos."
        )

    # Todas las funciones que simulan el filtrado reciben una copia en
    # memoria. Ningún cambio se escribe en el historial real.
    canciones_conocidas = set(estado["canciones"])
    canciones_trabajo = set(canciones_conocidas)

    artistas_configurados = [dict(artista) for artista in ARTISTAS]
    artistas = bot.resolver_handles_artistas(artistas_configurados)
    artistas_sin_youtube = [
        artista["nombre"]
        for artista in artistas
        if not (artista.get("channel_id") or artista.get("channel_ids"))
    ]

    print("=" * 76)
    print("AUDITORÍA DE DESCUBRIMIENTO — SOLO LECTURA")
    print(f"Fecha UTC: {datetime.now(timezone.utc).isoformat()}")
    print(f"Artistas configurados: {len(ARTISTAS)}")
    print(f"Artistas con canal resuelto: {len(artistas)}")
    print(f"Claves en el historial: {len(canciones_conocidas)}")
    print(f"Buscar colaboraciones: {BUSCAR_COLABORACIONES}")
    print(f"Buscar en Deezer: {BUSCAR_EN_DEEZER}")
    if not BUSCAR_EN_DEEZER:
        print("AVISO: Deezer está desactivado; no aporta descubrimientos en esta auditoría.")
    if artistas_sin_youtube:
        print("Artistas sin canal YouTube Music:")
        for nombre in artistas_sin_youtube:
            print(f"  - {nombre}")
    print("=" * 76)

    ytmusic = bot.YTMusic()
    ids_monitorizados = _ids_canales(artistas)
    albumes_colaboraciones = {}
    detectadas = set()
    candidatas = []
    errores = 0
    total_tracks = 0

    for numero, artista in enumerate(artistas, start=1):
        nombre = artista["nombre"]
        print(f"\n[{numero}/{len(artistas)}] {nombre}")
        try:
            canciones = bot.obtener_lanzamientos_artista(ytmusic, artista)

            if BUSCAR_COLABORACIONES:
                canciones.extend(
                    bot.buscar_colaboraciones_artista(
                        ytmusic,
                        artista,
                        ids_monitorizados,
                        canciones_trabajo,
                        albumes_colaboraciones,
                    )
                )

            if BUSCAR_EN_DEEZER:
                canciones.extend(
                    bot.buscar_lanzamientos_deezer(
                        artista,
                        canciones_trabajo,
                    )
                )

            total_artista = len(canciones)
            total_tracks += total_artista

            for cancion in canciones:
                if cancion.get("id") in canciones_trabajo:
                    bot.registrar_claves_cancion(canciones_trabajo, cancion)

            canciones = bot.preparar_nuevas_fuentes(
                canciones,
                canciones_trabajo,
            )

            nuevas_artista = 0
            antiguas_artista = 0
            duplicadas_artista = 0

            for cancion in canciones:
                cancion_id = cancion["id"]
                clave = bot.clave_cancion(cancion)
                clave_base = bot.clave_base_cancion(cancion)

                if cancion_id in canciones_trabajo:
                    duplicadas_artista += 1
                    continue

                if (
                    clave in canciones_trabajo
                    or clave_base in canciones_trabajo
                    or clave in detectadas
                    or clave_base in detectadas
                    or cancion_id in detectadas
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
                f"ya conocidas/duplicadas: {duplicadas_artista} | "
                f"antiguas: {antiguas_artista}"
            )
        except Exception as error:
            errores += 1
            print(f"  ERROR en {nombre}: {type(error).__name__}: {error}")

    print("\n" + "=" * 76)
    print("CANDIDATAS QUE EL BOT CONSIDERARÍA PARA PUBLICAR")
    print(f"Total de pistas recuperadas: {total_tracks}")
    print(f"Total de candidatas nuevas: {len(candidatas)}")
    print(f"Artistas con error: {errores}")
    print("=" * 76)

    for numero, cancion in enumerate(candidatas, start=1):
        print(
            f"\n{numero}. {cancion.get('artistas')} — "
            f"{cancion.get('titulo')}"
        )
        print(
            f"   Monitorizado: {cancion.get('artista_monitorizado')} | "
            f"Año: {cancion.get('anio') or 'desconocido'} | "
            f"Tipo: {cancion.get('tipo')} | "
            f"Lanzamiento: {cancion.get('nombre_publicacion')}"
        )
        print(f"   Video ID: {cancion.get('video_id')}")
        print(f"   YouTube: {cancion.get('youtube_url')}")

    print("\nAUDITORÍA FINALIZADA.")
    print("No se enviaron mensajes a Telegram.")
    print("No se guardó ni modificó ningún archivo de estado.")
    if errores:
        raise SystemExit(1)


if __name__ == "__main__":
    ejecutar_auditoria()
