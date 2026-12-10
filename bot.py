import os
import re
import time
import json
import tempfile
import html
import unicodedata
from datetime import datetime, timezone
from io import BytesIO

import requests
from PIL import Image
from ytmusicapi import YTMusic

from config import (
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TELEGRAM_ALERT_CHAT_ID,
    TELEGRAM_API,
    PUBLICAR_SIN_PORTADA_SI_FALLA,
    ENVIAR_PREVIEW_AUDIO,
    BOTON_EN_POST,
    PAUSA_ENTRE_PUBLICACIONES,
    BUSCAR_COLABORACIONES,
    BUSCAR_EN_DEEZER,
    DEEZER_API,
    STATE_FILE,
)
from artists import ARTISTAS
from logging_setup import get_logger
from telegram_message_state import TelegramMessageState, PublicationStateError
from release_link_resolver import resolver_enlace_ytmusic
from bot_candidate_policy_adapter import evaluar_cancion_bot

log = get_logger("bot")


def evaluar_cancion_para_detector(
    cancion,
    artista_esperado,
    historial_ids=(),
    current_year=None,
):
    """Aplica la política anual y de atribución a una canción normalizada.

    Se mantiene pura: no consulta servicios ni modifica el historial recibido.
    La deduplicación por claves entre fuentes continúa en el flujo principal.
    """
    return evaluar_cancion_bot(
        cancion,
        artista_esperado,
        historial_ids=historial_ids,
        current_year=current_year,
    )


def filtrar_canciones_por_politica(
    canciones,
    artista_esperado,
    historial_ids=(),
    current_year=None,
):
    """Separa candidatos incluidos, excluidos y retenidos para revisión.

    No muta canciones ni historial. Debe ejecutarse antes de preparar fuentes
    nuevas para impedir que lanzamientos antiguos se registren como históricos.
    """
    incluidas = []
    excluidas = []
    revision_manual = []

    for cancion in canciones:
        decision = evaluar_cancion_para_detector(
            cancion,
            artista_esperado,
            historial_ids=historial_ids,
            current_year=current_year,
        )
        if decision["decision"] == "incluir":
            incluidas.append(cancion)
        elif decision["decision"] == "excluir":
            excluidas.append((cancion, decision))
        else:
            revision_manual.append((cancion, decision))

    return incluidas, excluidas, revision_manual


# ============================================================
# UTILIDADES
# ============================================================

def escapar(texto):
    """Escapa texto para Telegram HTML."""
    if texto is None:
        return ""

    return html.escape(str(texto))


def normalizar_nombre(nombre):
    """Normaliza un nombre para comparaciones."""
    return " ".join(
        str(nombre).strip().split()
    ).casefold()


def normalizar_titulo_album(titulo):
    """Normaliza un título para detectar álbumes equivalentes."""
    texto = " ".join(
        str(titulo or "").strip().split()
    ).casefold()

    texto = unicodedata.normalize(
        "NFKD",
        texto
    )

    return "".join(
        caracter
        for caracter in texto
        if not unicodedata.combining(caracter)
    )


# ============================================================
# ESTADO
# ============================================================

def _titulo_sin_feat(titulo):
    """Título normalizado sin '(feat. ...)' / '(with ...)'."""
    texto = re.sub(
        r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\b[^\)\]]*[\)\]]",
        "",
        str(titulo or ""),
        flags=re.IGNORECASE,
    )
    return normalizar_titulo_album(texto)


def clave_base_cancion(cancion):
    """
    Clave entre fuentes (YouTube Music / Deezer): artista monitorizado +
    título sin feat. Evita publicar dos veces la misma canción.
    """
    monitorizado = normalizar_titulo_album(
        cancion.get("artista_monitorizado")
    )
    return f"m:{monitorizado}|{_titulo_sin_feat(cancion.get('titulo'))}"


def registrar_claves_cancion(canciones_publicadas, cancion):
    """Registra las dos claves de comparación de una canción."""
    canciones_publicadas.add(clave_cancion(cancion))
    canciones_publicadas.add(clave_base_cancion(cancion))


def clave_cancion(cancion):
    """
    Clave estable (artista + título) para detectar la misma canción
    aunque YouTube Music le asigne IDs distintos (single, álbum, video).
    """
    artistas = normalizar_titulo_album(cancion.get("artistas"))
    titulo = normalizar_titulo_album(cancion.get("titulo"))
    return f"k:{artistas}|{titulo}"


ESTADO_VERSION = 2


def cargar_estado():
    """
    Carga el estado de canciones publicadas.

    Solo devuelve None cuando el archivo no existe (primera ejecución).
    Un archivo corrupto, incompatible o mal formado detiene el bot:
    nunca se reconstruye una línea base sobre un estado dudoso.
    """

    if not os.path.exists(STATE_FILE):
        return None

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as archivo:
            estado = json.load(archivo)
    except Exception as error:
        raise RuntimeError(
            f"No se pudo leer el estado {STATE_FILE}: {error}. "
            "Se detiene el bot; no se creará una nueva línea base."
        ) from error

    if not isinstance(estado, dict):
        raise RuntimeError(
            f"El estado {STATE_FILE} no contiene un objeto JSON."
        )

    if estado.get("version") != ESTADO_VERSION:
        raise RuntimeError(
            f"Versión de estado incompatible en {STATE_FILE}: "
            f"{estado.get('version')!r}; se esperaba {ESTADO_VERSION}. "
            "No se reconstruirá automáticamente la línea base."
        )

    canciones = estado.get("canciones")
    if not isinstance(canciones, list):
        raise RuntimeError(
            f"El campo 'canciones' de {STATE_FILE} no es una lista."
        )

    if any(not isinstance(item, str) or not item for item in canciones):
        raise RuntimeError(
            f"El estado {STATE_FILE} contiene claves de canción inválidas."
        )

    return {
        "version": ESTADO_VERSION,
        "canciones": set(canciones),
    }


def guardar_estado(estado):
    """Guarda state/releases.json mediante reemplazo atómico."""

    carpeta = os.path.dirname(STATE_FILE)
    if carpeta:
        os.makedirs(carpeta, exist_ok=True)

    datos = {
        "version": ESTADO_VERSION,
        "canciones": sorted(set(estado["canciones"])),
    }

    directorio = carpeta or "."
    descriptor, ruta_temporal = tempfile.mkstemp(
        prefix=".releases.",
        suffix=".tmp",
        dir=directorio,
    )

    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as archivo:
            json.dump(
                datos,
                archivo,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            archivo.flush()
            os.fsync(archivo.fileno())

        os.replace(ruta_temporal, STATE_FILE)

        try:
            descriptor_directorio = os.open(directorio, os.O_DIRECTORY)
            try:
                os.fsync(descriptor_directorio)
            finally:
                os.close(descriptor_directorio)
        except (AttributeError, OSError):
            pass

    except Exception as error:
        try:
            if os.path.exists(ruta_temporal):
                os.unlink(ruta_temporal)
        except OSError:
            pass
        raise RuntimeError(
            f"No se pudo guardar el estado {STATE_FILE}: {error}"
        ) from error


# ============================================================
# ARTISTAS
# ============================================================

def formatear_artistas(artistas):
    """
    Formatea los artistas acreditados.

    Ejemplos:

    Bebeshito

    Bebeshito, Dj Honda

    Bebeshito, Charly & Johayron, Dany Ome

    Excepción:

    Rey Tony + Helabusador
    -> Rey Tony & Helabusador
    """

    nombres = []
    vistos = set()

    for artista in artistas:

        if not artista:
            continue

        nombre = str(
            artista
        ).strip()

        if not nombre:
            continue

        clave = normalizar_nombre(
            nombre
        )

        if clave in vistos:
            continue

        vistos.add(clave)
        nombres.append(nombre)

    claves = {
        normalizar_nombre(nombre)
        for nombre in nombres
    }

    tiene_rey_tony = (
        "rey tony" in claves
    )

    tiene_helabusador = (
        "helabusador" in claves
    )

    if (
        tiene_rey_tony
        and tiene_helabusador
    ):

        resultado = []

        for nombre in nombres:

            clave = normalizar_nombre(
                nombre
            )

            if clave in (
                "rey tony",
                "helabusador",
            ):
                continue

            resultado.append(nombre)

        resultado.insert(
            0,
            "Rey Tony & Helabusador"
        )

        nombres = resultado

    return ", ".join(nombres)


def extraer_artistas_de_objetos(objetos):
    """Extrae nombres de artistas."""

    resultado = []

    if not objetos:
        return resultado

    for artista in objetos:

        if not isinstance(
            artista,
            dict
        ):
            continue

        nombre = artista.get(
            "name"
        )

        if nombre:
            resultado.append(
                nombre
            )

    return resultado


# ============================================================
# INFORMACIÓN DEL ÁLBUM / EP
# ============================================================

def obtener_datos_album(
    ytmusic,
    browse_id
):
    """
    Obtiene información completa
    de un EP o álbum.
    """

    if not browse_id:
        return None

    try:

        datos = ytmusic.get_album(
            browse_id
        )
        if not datos:
            print(
                f"AVISO: YouTube Music no devolvió datos para el álbum {browse_id}."
            )
        return datos

    except Exception as error:

        print(
            f"No se pudo obtener "
            f"el álbum {browse_id}: "
            f"{error}"
        )

        return None


# ============================================================
# CREAR CANCIÓN
# ============================================================

def crear_cancion_desde_track(
    track,
    artista_principal,
    tipo_lanzamiento,
    anio,
    titulo_lanzamiento=None,
    album_browse_id=None,
):
    """
    Convierte una pista de YouTube Music
    en una canción individual.

    La publicación mostrará:

    📀 Single

    o:

    📀 Nombre del EP

    o:

    📀 Nombre del Álbum
    """

    if not isinstance(
        track,
        dict
    ):
        return None

    video_id = track.get(
        "videoId"
    )

    if not video_id:
        titulo_sin_id = track.get("title") or "sin título"
        print(
            f"AVISO: pista '{titulo_sin_id}' de {artista_principal} "
            "sin videoId; se omite porque no tiene enlace reproducible."
        )
        return None

    titulo = track.get(
        "title"
    )

    if not titulo:
        return None

    artistas = (
        extraer_artistas_de_objetos(
            track.get("artists")
        )
    )

    if not artistas:
        artistas = [
            artista_principal
        ]

    artistas_formateados = (
        formatear_artistas(
            artistas
        )
    )

    if tipo_lanzamiento == "Single":

        nombre_publicacion = "Single"

    else:

        nombre_publicacion = (
            titulo_lanzamiento
            or "Sin título"
        )

    youtube_url = (
        "https://music.youtube.com/"
        f"watch?v={video_id}"
    )

    return {

        # Identificador único de la canción
        "id": f"video:{video_id}",

        "video_id": video_id,

        "titulo": titulo,

        "artistas": (
            artistas_formateados
        ),

        # Single / EP / Album
        "tipo": tipo_lanzamiento,

        "anio": str(
            anio or ""
        ),

        # Esto es lo que aparecerá
        # después del icono 📀
        "nombre_publicacion": (
            nombre_publicacion
        ),

        "youtube_url": youtube_url,

        "artista_monitorizado": (
            artista_principal
        ),

        "titulo_lanzamiento": (
            titulo_lanzamiento
            or titulo
        ),

        "album_browse_id": (
            album_browse_id
        ),
    }


# ============================================================
# OBTENER CANCIONES DE UN ARTISTA
# ============================================================

def obtener_anio_para_track(ytmusic, track, titulo, artistas):
    """Obtiene el año de un track del fallback aunque no venga en el track."""

    anio_directo = track.get("year")
    if anio_directo:
        return str(anio_directo)

    nombres = [str(a).strip() for a in artistas if a]
    claves_artistas = {normalizar_nombre(x) for x in nombres}

    # 1. Intentar directamente con el álbum asociado al track.
    album = track.get("album")
    album_ids = []
    titulo_album = None

    if isinstance(album, dict):
        titulo_album = album.get("name") or album.get("title")
        album_id = album.get("id") or album.get("browseId")
        if album_id:
            album_ids.append(album_id)

    for album_id in album_ids:
        try:
            datos_album = ytmusic.get_album(album_id)
            if datos_album and datos_album.get("year"):
                return str(datos_album.get("year"))
        except Exception:
            pass

    # 2. Buscar la canción exacta y utilizar el álbum que YouTube Music
    #    asocia al resultado. También comprobamos el videoId cuando existe.
    consultas = []
    if nombres:
        consultas.append(f"{titulo} {nombres[0]}")
    consultas.append(str(titulo))

    vistos = set()
    for consulta in consultas:
        clave = consulta.casefold()
        if clave in vistos:
            continue
        vistos.add(clave)

        try:
            resultados = ytmusic.search(
                consulta,
                filter="songs",
                limit=20,
                ignore_spelling=True,
            )
        except Exception:
            continue

        for resultado in resultados:
            titulo_resultado = str(resultado.get("title", "")).strip()
            if titulo_resultado.casefold() != str(titulo).casefold():
                continue

            video_resultado = resultado.get("videoId")
            video_original = track.get("videoId")
            if video_original and video_resultado and video_resultado != video_original:
                continue

            artistas_resultado = extraer_artistas_de_objetos(
                resultado.get("artists")
            )

            if claves_artistas and artistas_resultado:
                claves_resultado = {normalizar_nombre(x) for x in artistas_resultado}
                if not (claves_artistas & claves_resultado):
                    continue

            album_resultado = resultado.get("album")
            album_resultado_id = None
            if isinstance(album_resultado, dict):
                album_resultado_id = (
                    album_resultado.get("id")
                    or album_resultado.get("browseId")
                )
                if not titulo_album:
                    titulo_album = (
                        album_resultado.get("name")
                        or album_resultado.get("title")
                    )

            if album_resultado_id and album_resultado_id not in album_ids:
                album_ids.append(album_resultado_id)

            for album_id in album_ids:
                try:
                    datos_album = ytmusic.get_album(album_id)
                    if datos_album and datos_album.get("year"):
                        return str(datos_album.get("year"))
                except Exception:
                    pass

    # 3. Último intento: buscar el álbum/single por su título.
    consultas_album = []
    if titulo_album:
        consultas_album.append(titulo_album)
    consultas_album.append(str(titulo))

    vistos_album = set()
    for consulta in consultas_album:
        clave = consulta.casefold()
        if clave in vistos_album:
            continue
        vistos_album.add(clave)

        try:
            resultados = ytmusic.search(
                consulta,
                filter="albums",
                limit=20,
                ignore_spelling=True,
            )
        except Exception:
            continue

        for resultado in resultados:
            titulo_resultado = str(resultado.get("title", "")).strip()
            if titulo_album and titulo_resultado.casefold() != str(titulo_album).casefold():
                continue

            album_id = resultado.get("browseId") or resultado.get("albumId")
            if not album_id:
                continue

            try:
                datos_album = ytmusic.get_album(album_id)
                if datos_album and datos_album.get("year"):
                    return str(datos_album.get("year"))
            except Exception:
                pass

    return ""


def obtener_lanzamientos_fuente_nueva(
    ytmusic,
    channel_id,
    nombre,
    canciones_procesadas,
):
    """
    Obtiene de forma completa los lanzamientos de una fuente nueva.

    YouTube Music puede mostrar en get_artist() solamente una lista
    resumida. Para una fuente nueva necesitamos consultar las listas
    completas de singles y álbumes/EP mediante get_artist_albums().
    """

    canciones = []

    try:
        datos = ytmusic.get_artist(channel_id)
    except Exception as error:
        print(
            f"ERROR obteniendo artista {nombre} "
            f"(canal {channel_id}): {error}"
        )
        return canciones

    # ------------------------------------------------------------
    # Procesar una lista completa de lanzamientos.
    # ------------------------------------------------------------
    def procesar_lista_completa(clave):
        bloque = datos.get(clave, {})
        if not isinstance(bloque, dict):
            print(
                f"AVISO: sección {clave} de {nombre} tiene una estructura inválida."
            )
            return

        browse_id = bloque.get("browseId")
        params = bloque.get("params")

        if not browse_id or not params:
            if bloque.get("results"):
                print(
                    f"AVISO: {nombre} tiene lanzamientos en {clave}, pero faltan "
                    "browseId/params para consultar el catálogo completo."
                )
            return

        try:
            lanzamientos = ytmusic.get_artist_albums(
                browse_id,
                params,
                limit=None,
                order="Recency",
            )
            if not lanzamientos and bloque.get("results"):
                print(
                    f"AVISO: la consulta completa de {clave} para {nombre} "
                    "no devolvió lanzamientos pese a existir resultados resumidos."
                )
        except Exception as error:
            print(
                f"ERROR obteniendo lista completa de {clave} "
                f"para {nombre} ({channel_id}): {error}"
            )
            return

        for lanzamiento in lanzamientos:
            if not isinstance(lanzamiento, dict):
                print(
                    f"AVISO: lanzamiento inválido en la sección {clave} de {nombre}."
                )
                continue

            release_browse_id = lanzamiento.get("browseId")

            if not release_browse_id:
                print(
                    f"AVISO: lanzamiento sin browseId en la sección {clave} de {nombre}."
                )
                continue

            titulo_lanzamiento = lanzamiento.get(
                "title",
                "Sin título"
            )

            tipo_lanzamiento = lanzamiento.get(
                "type",
                "Album"
            )

            tipo_normalizado = str(
                tipo_lanzamiento
            ).strip()

            if tipo_normalizado.casefold() == "ep":
                tipo_normalizado = "EP"
            elif tipo_normalizado.casefold() in (
                "album",
                "álbum",
            ):
                tipo_normalizado = "Album"
            else:
                # La sección de singles corresponde a Single.
                if clave == "singles":
                    tipo_normalizado = "Single"

            anio = lanzamiento.get("year", "")

            try:
                datos_lanzamiento = ytmusic.get_album(
                    release_browse_id
                )
            except Exception as error:
                print(
                    f"No se pudo obtener el lanzamiento "
                    f"{titulo_lanzamiento} ({release_browse_id}): "
                    f"{error}"
                )
                continue

            if not datos_lanzamiento:
                print(
                    f"AVISO: no se recibieron datos del lanzamiento "
                    f"{titulo_lanzamiento} ({release_browse_id}) de {nombre}."
                )
                continue

            tipo_datos = datos_lanzamiento.get("type")
            if tipo_datos:
                tipo_normalizado = str(
                    tipo_datos
                ).strip()

                if tipo_normalizado.casefold() == "ep":
                    tipo_normalizado = "EP"
                elif tipo_normalizado.casefold() in (
                    "album",
                    "álbum",
                ):
                    tipo_normalizado = "Album"

            anio_datos = datos_lanzamiento.get("year")
            if anio_datos:
                anio = anio_datos

            tracks = datos_lanzamiento.get("tracks", [])
            if not tracks:
                print(
                    f"AVISO: el lanzamiento {titulo_lanzamiento} de {nombre} "
                    "no devolvió pistas."
                )
                continue

            print(
                f"Fuente nueva -> {tipo_normalizado}: "
                f"{titulo_lanzamiento} -> "
                f"{len(tracks)} canciones"
            )

            for track in tracks:
                if not isinstance(track, dict) or not track.get("videoId"):
                    print(
                        f"AVISO: pista sin videoId en {titulo_lanzamiento} de {nombre}."
                    )
                    continue
                video_id = track.get("videoId")

                cancion_id = f"video:{video_id}"
                if cancion_id in canciones_procesadas:
                    continue

                cancion = crear_cancion_desde_track(
                    track,
                    nombre,
                    tipo_normalizado,
                    anio,
                    titulo_lanzamiento=titulo_lanzamiento,
                    album_browse_id=release_browse_id,
                )

                if not cancion:
                    continue

                cancion["_canal_origen"] = channel_id
                cancion["_orden_origen"] = len(canciones)
                cancion["_fuente_solo_ultima"] = True

                canciones.append(cancion)
                canciones_procesadas.add(cancion_id)

    procesar_lista_completa("singles")
    procesar_lista_completa("albums")

    # ------------------------------------------------------------
    # Fallback para canales que no exponen correctamente las
    # pestañas de singles/álbumes. En esos casos get_artist()
    # puede proporcionar una lista de canciones con un browseId.
    # YouTube Music permite consultar ese browseId con get_playlist().
    # ------------------------------------------------------------
    if not canciones:
        bloque_canciones = datos.get("songs", {})
        songs_browse_id = bloque_canciones.get("browseId")

        if songs_browse_id:
            print(
                f"AVISO: {nombre} requiere el fallback Songs; esa lista no "
                "verifica por sí sola el catálogo completo de singles y álbumes."
            )
            try:
                playlist = ytmusic.get_playlist(
                    songs_browse_id,
                    limit=None,
                )

                tracks = playlist.get("tracks", [])

                if tracks:
                    print(
                        f"Fuente nueva -> Songs fallback: "
                        f"{len(tracks)} canciones"
                    )

                for indice, track in enumerate(tracks):
                    video_id = track.get("videoId")
                    titulo = track.get("title")

                    if not video_id or not titulo:
                        continue

                    cancion_id = f"video:{video_id}"

                    if cancion_id in canciones_procesadas:
                        continue

                    artistas = extraer_artistas_de_objetos(
                        track.get("artists")
                    )

                    if not artistas:
                        artista_track = track.get("artist")
                        if artista_track:
                            artistas = [artista_track]

                    if not artistas:
                        artistas = [nombre]

                    track_para_cancion = dict(track)
                    track_para_cancion["videoId"] = video_id
                    track_para_cancion["title"] = titulo
                    track_para_cancion["artists"] = [
                        {"name": artista_nombre}
                        for artista_nombre in artistas
                    ]

                    cancion = crear_cancion_desde_track(
                        track_para_cancion,
                        nombre,
                        "Single",
                        obtener_anio_para_track(ytmusic, track, titulo, artistas),
                        titulo_lanzamiento=titulo,
                    )

                    if not cancion:
                        continue

                    cancion["_canal_origen"] = channel_id
                    cancion["_orden_origen"] = indice
                    cancion["_fuente_solo_ultima"] = True

                    canciones.append(cancion)
                    canciones_procesadas.add(cancion_id)

            except Exception as error:
                print(
                    f"ERROR en Songs fallback para {nombre} "
                    f"({channel_id}): {error}"
                )

    return canciones


def obtener_lanzamientos_artista(
    ytmusic,
    artista
):
    """
    Obtiene canciones individuales.

    Un artista puede tener uno o varios canales de YouTube Music.

    Single:
        1 canción.

    EP:
        Todas sus canciones.

    Álbum:
        Todas sus canciones.
    """

    nombre = artista["nombre"]

    # Mantiene compatibilidad con la estructura anterior:
    # si existe "channel_ids", se revisan todos;
    # si no, se usa el único "channel_id".
    channel_ids = artista.get("channel_ids")

    if not channel_ids:
        channel_id = artista.get("channel_id")

        if not channel_id and artista.get("deezer_id"):
            # Artista configurado solo con Deezer.
            return []

        if not channel_id:
            print(
                f"ERROR: {nombre} no tiene "
                f"ningún channel_id configurado."
            )
            return []

        channel_ids = [channel_id]

    print(
        f"Comprobando: {nombre}"
    )

    canciones = []

    # Evita duplicar la misma canción si aparece
    # en más de un canal del mismo artista.
    canciones_procesadas = set()

    # Evita llamar a get_album() dos veces para
    # lanzamientos equivalentes dentro del conjunto
    # de canales del artista.
    albumes_procesados = set()

    canales_solo_ultima = set(
        artista.get(
            "channels_solo_ultima_nueva",
            []
        )
    )

    artista_es_nuevo = bool(
        artista.get(
            "solo_ultima_nueva",
            False
        )
    )

    for numero_canal, channel_id in enumerate(
        channel_ids,
        start=1
    ):

        if len(channel_ids) > 1:
            print(
                f"  Canal {numero_canal}/"
                f"{len(channel_ids)}: "
                f"{channel_id}"
            )

        fuente_nueva = (
            artista_es_nuevo
            or channel_id in canales_solo_ultima
        )

        if fuente_nueva:
            canciones_nuevas = obtener_lanzamientos_fuente_nueva(
                ytmusic,
                channel_id,
                nombre,
                canciones_procesadas,
            )

            canciones.extend(canciones_nuevas)
            continue

        try:

            datos = ytmusic.get_artist(
                channel_id
            )

        except Exception as error:

            print(
                f"ERROR obteniendo "
                f"artista {nombre} "
                f"(canal {channel_id}): "
                f"{error}"
            )

            # Si un canal falla, se continúa con
            # los demás canales del mismo artista.
            continue

        # ========================================================
        # SINGLES
        # ========================================================

        # En ytmusicapi, singles.results contiene lanzamientos (browseId),
        # no pistas con videoId. Para obtener las canciones hay que pedir
        # el catálogo completo con get_artist_albums() y abrir cada single.
        singles = datos.get("singles", {})
        singles_browse_id = singles.get("browseId")
        singles_params = singles.get("params")

        if singles.get("results") and not (singles_browse_id and singles_params):
            print(
                f"AVISO: {nombre} tiene singles en get_artist(), pero "
                "faltan browseId/params para consultar el catálogo completo."
            )

        if singles_browse_id and singles_params:
            try:
                lanzamientos_singles = ytmusic.get_artist_albums(
                    singles_browse_id,
                    singles_params,
                    limit=None,
                    order="Recency",
                )
            except Exception as error:
                print(
                    f"ERROR obteniendo lista completa de singles "
                    f"para {nombre} ({channel_id}): {error}"
                )
                lanzamientos_singles = None

            if not lanzamientos_singles and singles.get("results"):
                print(
                    f"AVISO: la consulta completa de singles para {nombre} "
                    "no devolvió lanzamientos pese a existir resultados resumidos."
                )

            for single in lanzamientos_singles or []:
                if not isinstance(single, dict):
                    print(
                        f"AVISO: elemento de single inválido en el catálogo de {nombre}."
                    )
                    continue
                browse_id = single.get("browseId")
                if not browse_id:
                    print(
                        f"AVISO: single sin browseId en el catálogo de {nombre}."
                    )
                    continue

                titulo_single = single.get("title") or "Sin título"

                try:
                    datos_single = ytmusic.get_album(browse_id)
                except Exception as error:
                    print(
                        f"ERROR obteniendo el single {titulo_single} "
                        f"({browse_id}) de {nombre}: {error}"
                    )
                    continue

                if not datos_single:
                    print(
                        f"AVISO: no se recibieron datos del single "
                        f"{titulo_single} ({browse_id}) de {nombre}."
                    )
                    continue

                tipo_single = str(
                    datos_single.get("type")
                    or single.get("type")
                    or "Single"
                ).strip()
                if tipo_single.casefold() == "ep":
                    tipo_single = "EP"
                elif tipo_single.casefold() in ("album", "álbum"):
                    tipo_single = "Album"
                else:
                    tipo_single = "Single"

                anio_single = (
                    datos_single.get("year")
                    or single.get("year", "")
                )
                tracks_single = datos_single.get("tracks") or []
                if not tracks_single:
                    print(
                        f"AVISO: el single {titulo_single} de {nombre} no devolvió pistas."
                    )
                    continue

                for track in tracks_single:
                    if not isinstance(track, dict) or not track.get("videoId"):
                        print(
                            f"AVISO: pista sin videoId en el single {titulo_single} de {nombre}."
                        )
                        continue
                    video_id = track.get("videoId")

                    cancion_id = f"video:{video_id}"
                    if cancion_id in canciones_procesadas:
                        continue

                    cancion = crear_cancion_desde_track(
                        track,
                        nombre,
                        tipo_single,
                        anio_single,
                        titulo_lanzamiento=titulo_single,
                        album_browse_id=browse_id,
                    )
                    if not cancion:
                        continue

                    cancion["_canal_origen"] = channel_id
                    cancion["_orden_origen"] = len(canciones)
                    cancion["_fuente_solo_ultima"] = (
                        artista_es_nuevo
                        or channel_id in canales_solo_ultima
                    )
                    canciones.append(cancion)
                    canciones_procesadas.add(cancion_id)

        # Si YouTube Music no expone los handles de paginación de singles,
        # algunos resultados individuales todavía incluyen browseId. Abrimos
        # esos lanzamientos visibles para no perder sus pistas, pero mantenemos
        # el aviso de catálogo incompleto porque no podemos recorrer todas las páginas.
        if not (singles_browse_id and singles_params) and singles.get("results"):
            print(
                f"AVISO: {nombre} procesará los singles visibles individualmente; "
                "el catálogo puede seguir incompleto al no existir paginación."
            )
            for single in singles.get("results") or []:
                if not isinstance(single, dict):
                    print(f"AVISO: resultado de single inválido para {nombre}.")
                    continue

                browse_id = single.get("browseId")
                if not browse_id:
                    print(
                        f"AVISO: single visible sin browseId para {nombre}: "
                        f"{single.get('title') or 'Sin título'}."
                    )
                    continue

                titulo_single = single.get("title") or "Sin título"
                try:
                    datos_single = ytmusic.get_album(browse_id)
                except Exception as error:
                    print(
                        f"ERROR obteniendo el single visible {titulo_single} "
                        f"({browse_id}) de {nombre}: {error}"
                    )
                    continue

                if not datos_single:
                    print(
                        f"AVISO: no se recibieron datos del single visible "
                        f"{titulo_single} ({browse_id}) de {nombre}."
                    )
                    continue

                tipo_single = str(
                    datos_single.get("type") or single.get("type") or "Single"
                ).strip()
                if tipo_single.casefold() == "ep":
                    tipo_single = "EP"
                elif tipo_single.casefold() in ("album", "álbum"):
                    tipo_single = "Album"
                else:
                    tipo_single = "Single"

                anio_single = datos_single.get("year") or single.get("year", "")
                tracks_single = datos_single.get("tracks") or []
                if not tracks_single:
                    print(
                        f"AVISO: el single visible {titulo_single} de {nombre} "
                        "no devolvió pistas."
                    )
                    continue

                for track in tracks_single:
                    if not isinstance(track, dict) or not track.get("videoId"):
                        print(
                            f"AVISO: pista sin videoId en el single visible "
                            f"{titulo_single} de {nombre}."
                        )
                        continue

                    video_id = track["videoId"]
                    cancion_id = f"video:{video_id}"
                    if cancion_id in canciones_procesadas:
                        continue

                    cancion = crear_cancion_desde_track(
                        track,
                        nombre,
                        tipo_single,
                        anio_single,
                        titulo_lanzamiento=titulo_single,
                        album_browse_id=browse_id,
                    )
                    if not cancion:
                        continue

                    cancion["_canal_origen"] = channel_id
                    cancion["_orden_origen"] = len(canciones)
                    cancion["_fuente_solo_ultima"] = False
                    canciones.append(cancion)
                    canciones_procesadas.add(cancion_id)

        # ========================================================
        # EP / ÁLBUMES
        # ========================================================

        albums = datos.get("albums", {})
        resultados_resumen = albums.get("results", []) or []
        albums_browse_id = albums.get("browseId")
        albums_params = albums.get("params")

        # get_artist() solo entrega una selección resumida. Consultamos el
        # catálogo completo para no perder EP/álbumes recientes que no estén
        # en results. Si falla la consulta, conservamos el resumen disponible.
        if albums_browse_id and albums_params:
            try:
                resultados_catalogo = ytmusic.get_artist_albums(
                    albums_browse_id,
                    albums_params,
                    limit=None,
                    order="Recency",
                )
            except Exception as error:
                print(
                    f"ERROR obteniendo catálogo completo de álbumes "
                    f"para {nombre} ({channel_id}): {error}"
                )
                resultados_catalogo = None
        else:
            resultados_catalogo = None
            # YouTube Music omite ambos campos cuando la sección no ofrece
            # un botón "Más". En ese caso, results es la lista disponible.
            # Si solo falta uno de los campos, la referencia sí es anómala.
            if resultados_resumen and bool(albums_browse_id) != bool(albums_params):
                print(
                    f"AVISO: {nombre} tiene una referencia incompleta para "
                    "paginar álbumes (browseId/params). Se usará el resumen visible."
                )

        if (
            not resultados_catalogo
            and resultados_resumen
            and albums_browse_id
            and albums_params
        ):
            print(
                f"AVISO: la consulta completa de álbumes para {nombre} "
                "no devolvió lanzamientos; se usará el resumen visible."
            )

        # El catálogo completo es la fuente principal; añadimos el resumen
        # como respaldo y deduplicamos por browseId.
        resultados_albums = []
        browse_ids_vistos = set()
        for elemento in (resultados_catalogo or []) + resultados_resumen:
            if not isinstance(elemento, dict):
                print(
                    f"AVISO: elemento de álbum inválido en el catálogo de {nombre}."
                )
                continue
            browse_id_elemento = elemento.get("browseId")
            if not browse_id_elemento:
                print(
                    f"AVISO: álbum sin browseId en el catálogo de {nombre}."
                )
                continue
            if browse_id_elemento in browse_ids_vistos:
                continue
            browse_ids_vistos.add(browse_id_elemento)
            resultados_albums.append(elemento)

        for album in resultados_albums:

            browse_id = album.get(
                "browseId"
            )

            if not browse_id:
                continue

            titulo_album = album.get(
                "title",
                "Sin título"
            )

            tipo_album = album.get(
                "type",
                "Album"
            )

            clave_album = (
                normalizar_titulo_album(
                    titulo_album
                ),
                normalizar_nombre(
                    tipo_album
                ),
                str(
                    album.get(
                        "year",
                        ""
                    )
                    or ""
                ).strip()
            )

            if clave_album in albumes_procesados:

                print(
                    f"Álbum equivalente omitido: "
                    f"{titulo_album}"
                )

                continue

            albumes_procesados.add(
                clave_album
            )

            tipo_normalizado = str(
                tipo_album
            ).strip()

            if (
                tipo_normalizado.casefold()
                == "ep"
            ):

                tipo_normalizado = "EP"

            elif (
                tipo_normalizado.casefold()
                in ("album", "álbum")
            ):

                tipo_normalizado = "Album"

            anio = album.get(
                "year",
                ""
            )

            datos_album = (
                obtener_datos_album(
                    ytmusic,
                    browse_id
                )
            )

            if not datos_album:
                continue

            tipo_datos = (
                datos_album.get(
                    "type"
                )
            )

            if tipo_datos:

                tipo_normalizado = str(
                    tipo_datos
                ).strip()

                if (
                    tipo_normalizado.casefold()
                    == "ep"
                ):

                    tipo_normalizado = "EP"

                elif (
                    tipo_normalizado.casefold()
                    in ("album", "álbum")
                ):

                    tipo_normalizado = "Album"

            anio_datos = (
                datos_album.get(
                    "year"
                )
            )

            if anio_datos:
                anio = anio_datos

            tracks = (
                datos_album.get(
                    "tracks",
                    []
                )
            )

            if not tracks:

                print(
                    f"AVISO: sin pistas disponibles para el álbum {titulo_album} de {nombre}."
                )

                continue

            print(
                f"{tipo_normalizado}: "
                f"{titulo_album} -> "
                f"{len(tracks)} canciones"
            )

            for track in tracks:

                if not isinstance(track, dict) or not track.get("videoId"):
                    print(
                        f"AVISO: pista sin videoId en el álbum {titulo_album} de {nombre}."
                    )
                    continue

                video_id = track.get(
                    "videoId"
                )

                cancion_id = f"video:{video_id}"

                if cancion_id in canciones_procesadas:
                    continue

                cancion = (
                    crear_cancion_desde_track(
                        track,
                        nombre,
                        tipo_normalizado,
                        anio,
                        titulo_lanzamiento=(
                            titulo_album
                        ),
                        album_browse_id=(
                            browse_id
                        ),
                    )
                )

                if cancion:

                    cancion["_canal_origen"] = channel_id
                    cancion["_orden_origen"] = len(canciones)
                    cancion["_fuente_solo_ultima"] = (
                        artista_es_nuevo
                        or channel_id in canales_solo_ultima
                    )

                    canciones.append(
                        cancion
                    )

                    canciones_procesadas.add(
                        cancion_id
                    )

    return canciones


def _anio_numerico(cancion):
    """Convierte el año de una canción a entero para ordenar."""
    try:
        return int(str(cancion.get("anio") or "0").strip())
    except (TypeError, ValueError):
        return 0


def seleccionar_ultima_cancion(canciones):
    """Selecciona el lanzamiento más reciente de una fuente nueva."""
    if not canciones:
        return None

    # YouTube Music suele entregar los lanzamientos recientes primero.
    # El año refuerza la selección cuando el orden entre secciones difiere.
    mejores = sorted(
        canciones,
        key=lambda cancion: (
            _anio_numerico(cancion),
            1 if cancion.get("tipo") == "Single" else 0,
            -int(cancion.get("_orden_origen", 0)),
        ),
        reverse=True,
    )

    return mejores[0]


def preparar_nuevas_fuentes(
    canciones,
    canciones_publicadas,
):
    """
    Para cada fuente configurada como nueva:
    - deja solamente su lanzamiento más reciente para publicar;
    - registra como histórico todo lo anterior, evitando que se publique
      en ejecuciones posteriores;
    - cuando pase la primera integración, la fuente vuelve a funcionar
      normalmente porque lo anterior ya quedó registrado.
    """

    grupos = {}

    for cancion in canciones:
        if not cancion.get("_fuente_solo_ultima"):
            continue

        canal = cancion.get("_canal_origen")

        if not canal:
            continue

        grupos.setdefault(canal, []).append(cancion)

    ultimas = {}

    for canal, grupo in grupos.items():
        ultima = seleccionar_ultima_cancion(grupo)

        if not ultima:
            continue

        ultima_id = ultima["id"]
        ultimas[canal] = ultima_id

        for cancion in grupo:
            if cancion["id"] == ultima_id:
                continue

            canciones_publicadas.add(cancion["id"])

    resultado = []

    for cancion in canciones:
        if not cancion.get("_fuente_solo_ultima"):
            resultado.append(cancion)
            continue

        canal = cancion.get("_canal_origen")
        ultima_id = ultimas.get(canal)

        if cancion["id"] == ultima_id:
            resultado.append(cancion)

    return resultado


# ============================================================
# ALERTAS
# ============================================================

def enviar_alerta_error(
    cancion,
    etapa,
    detalle
):
    """
    Envía una alerta privada cuando
    una publicación falla.
    """

    try:

        titulo = escapar(
            cancion.get(
                "titulo",
                "Desconocido"
            )
        )

        artistas = escapar(
            cancion.get(
                "artistas",
                "Desconocido"
            )
        )

        tipo = escapar(
            cancion.get(
                "tipo",
                "Desconocido"
            )
        )

        nombre_publicacion = (
            cancion.get(
                "nombre_publicacion",
                ""
            )
        )

        nombre_publicacion = escapar(
            nombre_publicacion
        )

        anio = escapar(
            cancion.get(
                "anio",
                ""
            )
        )

        ahora = (
            datetime.now(
                timezone.utc
            ).strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
        )

        mensaje = (
            "⚠️ <b>Error en "
            "Cubaton Music Bot</b>\n\n"

            f"🎤 <b>Artista(s):</b> "
            f"{artistas}\n"

            f"🎵 <b>Canción:</b> "
            f"{titulo}\n"

            f"📀 <b>Lanzamiento:</b> "
            f"{nombre_publicacion}\n"

            f"🗓 <b>Año:</b> "
            f"{anio}\n"

            f"🔧 <b>Etapa:</b> "
            f"{escapar(etapa)}\n"

            f"🕐 <b>Hora:</b> "
            f"{ahora}\n\n"

            f"❌ <b>Error:</b>\n"
            f"{escapar(detalle)}\n\n"

            "🔄 La canción NO se marcará "
            "como publicada y será "
            "intentada nuevamente "
            "en la próxima ejecución."
        )

        respuesta = requests.post(

            f"{TELEGRAM_API}/sendMessage",

            json={
                "chat_id":
                    TELEGRAM_ALERT_CHAT_ID,

                "text":
                    mensaje,

                "parse_mode":
                    "HTML",
            },

            timeout=30,
        )

        if not respuesta.ok:

            print(
                "No se pudo enviar "
                "la alerta de Telegram: "
                f"{respuesta.text}"
            )

    except Exception as error:

        print(
            "No se pudo enviar "
            f"la alerta de error: {error}"
        )


# ============================================================
# PUBLICAR CANCIÓN
# ============================================================

def obtener_album_browse_id_para_cancion(ytmusic, cancion):
    """Resuelve el album/browse ID necesario para obtener la portada con get_album()."""
    album_browse_id = cancion.get("album_browse_id")
    if album_browse_id:
        return album_browse_id

    titulo = str(cancion.get("titulo") or "").strip()
    video_id = str(cancion.get("video_id") or "").strip()
    artistas_texto = str(cancion.get("artistas") or "").strip()

    if not titulo:
        return None

    consultas = []
    if artistas_texto:
        primer_artista = artistas_texto.split(",")[0].strip()
        if primer_artista:
            consultas.append(f"{titulo} {primer_artista}")
    consultas.append(titulo)

    vistas = set()
    for consulta in consultas:
        clave = consulta.casefold()
        if clave in vistas:
            continue
        vistas.add(clave)

        try:
            resultados = ytmusic.search(
                consulta,
                filter="songs",
                limit=20,
                ignore_spelling=True,
            )
        except Exception as error:
            print(f"No se pudo resolver album.id para '{titulo}': {error}")
            continue

        for resultado in resultados:
            if not isinstance(resultado, dict):
                continue
            if video_id:
                if resultado.get("videoId") != video_id:
                    continue
            elif str(resultado.get("title") or "").strip().casefold() != titulo.casefold():
                continue

            album = resultado.get("album")
            if not isinstance(album, dict):
                continue

            album_id = album.get("id") or album.get("browseId")
            if album_id:
                return album_id

    if video_id:
        try:
            lista = ytmusic.get_watch_playlist(
                videoId=video_id,
                limit=1,
            )
            for pista in (lista.get("tracks") or []):
                if pista.get("videoId") != video_id:
                    continue
                album = pista.get("album")
                if isinstance(album, dict):
                    album_id = album.get("id") or album.get("browseId")
                    if album_id:
                        return album_id
        except Exception as error:
            print(
                f"No se pudo resolver album.id con get_watch_playlist "
                f"para '{titulo}': {error}"
            )

    return None


def enviar_sin_portada(caption, reply_markup, publication_state, song_key):
    """Publica solo texto con el botón cuando no hay portada disponible."""
    publication_state.mark_sending(song_key, "cover")
    try:
        respuesta = requests.post(
            f"{TELEGRAM_API}/sendMessage",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": caption,
                "parse_mode": "HTML",
                "disable_web_page_preview": "true",
                **(
                    {
                        "reply_markup": json.dumps(
                            reply_markup,
                            ensure_ascii=False,
                        )
                    }
                    if reply_markup
                    else {}
                ),
            },
            timeout=60,
        )
        if not respuesta.ok:
            detalle = respuesta.text
            if respuesta.status_code >= 500:
                publication_state.mark_unknown(song_key, "cover", detalle)
            else:
                publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle
        datos = respuesta.json()
        if not datos.get("ok"):
            detalle = str(datos)
            publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle
        message_id = int(datos.get("result", {}).get("message_id"))
        publication_state.mark_sent(song_key, "cover", message_id)
        return True, message_id, None
    except Exception as error:
        publication_state.mark_unknown(song_key, "cover", str(error))
        return False, None, str(error)


def _titulo_base(titulo):
    """Quita (feat. ...), [..] y similares para comparar títulos."""
    texto = re.sub(r"\s*[\(\[].*?[\)\]]", "", str(titulo or ""))
    return normalizar_titulo_album(texto)


def _datos_busqueda_preview(cancion):
    """Prepara artista y título normalizados para buscar previews."""
    artistas_texto = str(cancion.get("artistas") or "").strip()
    titulo = str(cancion.get("titulo") or "").strip()
    if not artistas_texto or not titulo:
        return None

    primer_artista = artistas_texto.split(",")[0].strip()
    titulo_limpio = re.sub(r"\s*[\(\[].*?[\)\]]", "", titulo).strip()
    return {
        "primer_artista": primer_artista,
        "titulo_limpio": titulo_limpio,
        "artista_norm": normalizar_titulo_album(primer_artista),
        "titulo_norm": _titulo_base(titulo),
    }


def _coincide_preview(titulo_resultado, artista_resultado, datos):
    """Exige que título y artista coincidan para evitar canciones erróneas."""
    if _titulo_base(titulo_resultado) != datos["titulo_norm"]:
        return False
    artista_res = normalizar_titulo_album(artista_resultado)
    if not artista_res:
        return False
    artista_norm = datos["artista_norm"]
    return (
        artista_norm == artista_res
        or artista_norm in artista_res
        or artista_res in artista_norm
    )


def buscar_preview_deezer(cancion):
    """Devuelve la URL del preview de 30 s en Deezer, o None."""
    datos = _datos_busqueda_preview(cancion)
    if not datos:
        return None

    consultas = [
        f'artist:"{datos["primer_artista"]}" track:"{datos["titulo_limpio"]}"',
        f'{datos["primer_artista"]} {datos["titulo_limpio"]}',
    ]

    hubo_error_temporal = False
    for consulta in consultas:
        try:
            respuesta = requests.get(
                "https://api.deezer.com/search",
                params={"q": consulta, "limit": 10},
                timeout=20,
            )
            respuesta.raise_for_status()
            resultados = respuesta.json().get("data") or []
        except Exception as error:
            hubo_error_temporal = True
            print(f"Preview: no se pudo consultar Deezer: {error}")
            continue

        for resultado in resultados:
            if not isinstance(resultado, dict):
                continue
            preview = resultado.get("preview")
            if not preview:
                continue
            if _coincide_preview(
                resultado.get("title"),
                (resultado.get("artist") or {}).get("name"),
                datos,
            ):
                return {"url": preview}

    if hubo_error_temporal:
        return {"temporary_error": True}
    return None


def buscar_preview_apple(cancion):
    """Devuelve la URL del preview de 30 s en Apple Music (iTunes), o None."""
    datos = _datos_busqueda_preview(cancion)
    if not datos:
        return None

    hubo_error_temporal = False
    for pais in ("US", "ES"):
        try:
            respuesta = requests.get(
                "https://itunes.apple.com/search",
                params={
                    "term": f'{datos["primer_artista"]} {datos["titulo_limpio"]}',
                    "media": "music",
                    "entity": "song",
                    "limit": 15,
                    "country": pais,
                },
                timeout=20,
            )
            respuesta.raise_for_status()
            resultados = respuesta.json().get("results") or []
        except Exception as error:
            hubo_error_temporal = True
            print(f"Preview: no se pudo consultar Apple Music ({pais}): {error}")
            continue

        for resultado in resultados:
            if not isinstance(resultado, dict):
                continue
            preview = resultado.get("previewUrl")
            if not preview:
                continue
            if _coincide_preview(
                resultado.get("trackName"),
                resultado.get("artistName"),
                datos,
            ):
                return {"url": preview}

    if hubo_error_temporal:
        return {"temporary_error": True}
    return None


class PreviewSearchTemporaryError(RuntimeError):
    """La búsqueda del preview no pudo completarse por fallos temporales."""


def buscar_preview(cancion):
    """
    Busca el preview en Apple Music y, si falla, en Deezer.
    Descarga el audio de antemano. Devuelve un diccionario con el
    contenido o None si no hay preview disponible.
    """
    fuentes = (
        ("Apple Music", buscar_preview_apple, "m4a", "audio/mp4"),
        ("Deezer", buscar_preview_deezer, "mp3", "audio/mpeg"),
    )

    hubo_error_temporal = False
    errores = []

    for nombre, funcion, extension, mime in fuentes:
        try:
            datos = funcion(cancion)
            if not datos:
                continue
            if datos.get("temporary_error"):
                hubo_error_temporal = True
                errores.append(f"{nombre}: consulta temporalmente fallida")
                continue

            audio = requests.get(datos["url"], timeout=30)
            audio.raise_for_status()
            if not audio.content:
                raise ValueError("el preview descargado está vacío")

            print(f"Preview encontrado en {nombre}.")
            return {
                "bytes": audio.content,
                "extension": extension,
                "mime": mime,
                "fuente": nombre,
            }
        except Exception as error:
            hubo_error_temporal = True
            errores.append(f"{nombre}: {error}")
            print(f"Preview: fallo con {nombre}: {error}")

    if hubo_error_temporal:
        detalle = "; ".join(errores) or "falló la consulta a los proveedores"
        raise PreviewSearchTemporaryError(detalle)

    print("Preview: no existe una coincidencia disponible en Apple Music ni Deezer.")
    return None


def enviar_preview_audio(cancion, preview, publication_state, song_key):
    """
    Envía el preview como audio justo debajo de la publicación.
    Registra el estado y el message_id; los errores ambiguos quedan bloqueados.
    Si Telegram pide esperar (error 429), espera y reintenta una vez.
    """
    teclado = json.dumps(
        _boton_cancion(cancion),
        ensure_ascii=False,
    )

    publication_state.mark_sending(song_key, "preview")
    try:
        for intento in range(2):
            respuesta = requests.post(
                f"{TELEGRAM_API}/sendAudio",
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "title": str(cancion.get("titulo") or ""),
                    "performer": str(cancion.get("artistas") or ""),
                    "duration": 30,
                    "reply_markup": teclado,
                },
                files={
                    "audio": (
                        f"{cancion.get('video_id') or 'preview'}."
                        f"{preview['extension']}",
                        BytesIO(preview["bytes"]),
                        preview["mime"],
                    )
                },
                timeout=60,
            )

            if respuesta.status_code == 429 and intento == 0:
                try:
                    espera = int(
                        respuesta.json()
                        .get("parameters", {})
                        .get("retry_after", 5)
                    )
                except Exception:
                    espera = 5
                espera = max(1, min(espera, 30))
                print(f"Preview: Telegram pide esperar {espera} s; reintentando.")
                time.sleep(espera)
                continue

            break

        if not respuesta.ok:
            detalle = respuesta.text
            if respuesta.status_code >= 500:
                publication_state.mark_unknown(song_key, "preview", detalle)
            else:
                publication_state.mark_failed(song_key, "preview", detalle)
            print(f"Preview: Telegram respondió con error al audio: {detalle}")
            return False, None, detalle

        datos = respuesta.json()
        if not datos.get("ok"):
            detalle = str(datos)
            publication_state.mark_failed(song_key, "preview", detalle)
            print(f"Preview: Telegram rechazó el audio: {detalle}")
            return False, None, detalle
        message_id = int(datos.get("result", {}).get("message_id"))
        publication_state.mark_sent(song_key, "preview", message_id)
        print(f"Preview de 30 s enviado correctamente ({preview['fuente']}).")
        return True, message_id, None
    except Exception as error:
        publication_state.mark_unknown(song_key, "preview", str(error))
        print(f"Preview: no se pudo confirmar el envío del audio: {error}")
        return False, None, str(error)


def _boton_cancion(cancion):
    """Botón inline de la canción (YouTube Music por defecto)."""
    texto = cancion.get("boton_texto") or "▶️ Escuchar en YouTube Music"
    url = cancion.get("boton_url") or cancion.get("youtube_url")
    return {"inline_keyboard": [[{"text": texto, "url": url}]]}


def _publicar_con_portada_url(cancion, caption, reply_markup, con_boton, publication_state, song_key):
    """Publica usando una portada ya disponible por URL (p. ej. Deezer)."""
    try:
        imagen = requests.get(cancion["portada_url"], timeout=30)
        imagen.raise_for_status()
        contenido = imagen.content
        if not contenido:
            raise ValueError("la portada descargada está vacía")
    except Exception as error:
        if PUBLICAR_SIN_PORTADA_SI_FALLA:
            print(f"AVISO: no se pudo descargar la portada ({error}); se publica sin portada.")
            return enviar_sin_portada(
                caption,
                reply_markup if con_boton else None,
                publication_state,
                song_key,
            )
        return False, None, f"No se pudo descargar la portada: {error}"

    publication_state.mark_sending(song_key, "cover")
    try:
        respuesta = requests.post(
            f"{TELEGRAM_API}/sendPhoto",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "HTML",
                **(
                    {
                        "reply_markup": json.dumps(
                            reply_markup,
                            ensure_ascii=False,
                        )
                    }
                    if con_boton
                    else {}
                ),
            },
            files={
                "photo": (
                    f"{cancion.get('video_id') or 'portada'}.jpg",
                    BytesIO(contenido),
                    "image/jpeg",
                )
            },
            timeout=60,
        )
        if not respuesta.ok:
            detalle = respuesta.text
            if respuesta.status_code >= 500:
                publication_state.mark_unknown(song_key, "cover", detalle)
            else:
                publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle
        datos = respuesta.json()
        if not datos.get("ok"):
            detalle = str(datos)
            publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle
        message_id = int(datos.get("result", {}).get("message_id"))
        publication_state.mark_sent(song_key, "cover", message_id)
        return True, message_id, None
    except Exception as error:
        publication_state.mark_unknown(song_key, "cover", str(error))
        return False, None, str(error)


def publicar_cancion(
    ytmusic,
    cancion,
    con_boton=False,
    publication_state=None,
    song_key=None,
):
    """
    Publica una canción.

    Formato:

    🎤 Artistas
    🎵 Título
    📀 Nombre del EP/Álbum o Single
    🗓 2026

    @Cubaton_Music
    """

    titulo = escapar(
        cancion["titulo"]
    )

    artistas = escapar(
        cancion["artistas"]
    )

    nombre_publicacion = escapar(
        cancion[
            "nombre_publicacion"
        ]
    )

    anio = escapar(
        cancion["anio"]
    )

    # ========================================================
    # FORMATO EXACTO DE PUBLICACIÓN
    # ========================================================

    caption = (
        f"🎤 <b>{artistas}</b>\n"
        f"<blockquote>🎵 <b>{titulo}</b></blockquote>\n"
        f"📀 <i>{nombre_publicacion}</i>\n"
        f"🗓 {anio}\n"
        f"\n"
        f"<b>@Cubaton_Music</b>"
    )

    # ========================================================
    # BOTÓN
    # ========================================================

    reply_markup = _boton_cancion(cancion)

    # ========================================================
    # PORTADA DE YOUTUBE MUSIC MEDIANTE EL ALBUM ID
    # ========================================================

    video_id = cancion[
        "video_id"
    ]

    # Canciones de otras fuentes (Deezer) traen su portada por URL.
    if cancion.get("portada_url"):
        return _publicar_con_portada_url(
            cancion,
            caption,
            reply_markup,
            con_boton,
            publication_state,
            song_key,
        )

    if ytmusic is None:
        if PUBLICAR_SIN_PORTADA_SI_FALLA:
            print(
                "AVISO: Deezer no proporcionó una portada utilizable; "
                "se publica sin portada."
            )
            return enviar_sin_portada(
                caption,
                reply_markup if con_boton else None,
                publication_state,
                song_key,
            )
        return (
            False,
            None,
            "La canción no contiene portada de Deezer y no se consulta "
            "YouTube Music para obtenerla."
        )

    album_browse_id = obtener_album_browse_id_para_cancion(ytmusic, cancion)
    if not album_browse_id:
        if PUBLICAR_SIN_PORTADA_SI_FALLA:
            return enviar_sin_portada(
                caption,
                reply_markup if con_boton else None,
                publication_state,
                song_key,
            )
        return (False, None, "No se pudo obtener una portada de Deezer.")

    try:
        print(
            f"Obteniendo portada desde YouTube Music mediante get_album(): "
            f"{album_browse_id}"
        )

        datos_album = ytmusic.get_album(
            album_browse_id
        )

        if not datos_album:
            return (
                False,
                None,
                f"get_album() no devolvió datos para {album_browse_id}."
            )

        thumbnails = datos_album.get("thumbnails") or []

        if not thumbnails:
            return (
                False,
                None,
                f"El álbum {album_browse_id} no contiene thumbnails."
            )

        # Seleccionar la miniatura de mayor resolución declarada por
        # YouTube Music, sin fabricar ni alterar la URL.
        thumbnails_validas = [
            thumbnail
            for thumbnail in thumbnails
            if isinstance(thumbnail, dict) and thumbnail.get("url")
        ]

        if not thumbnails_validas:
            return (
                False,
                None,
                f"El álbum {album_browse_id} no contiene thumbnails válidas."
            )

        portada = max(
            thumbnails_validas,
            key=lambda thumbnail: (
                int(thumbnail.get("width") or 0),
                int(thumbnail.get("height") or 0),
            ),
        )

        thumbnail_url = portada["url"]
        ancho_declarado = portada.get("width")
        alto_declarado = portada.get("height")

        print(
            f"Portada seleccionada: {ancho_declarado}x{alto_declarado}"
        )
        print(
            f"URL de YouTube Music: {thumbnail_url}"
        )

        imagen_respuesta = requests.get(
            thumbnail_url,
            timeout=30,
        )
        imagen_respuesta.raise_for_status()

        # Se envían exactamente los bytes de la imagen entregada por
        # YouTube Music. No se redimensiona, recorta ni recomprime.
        buffer = BytesIO(imagen_respuesta.content)
        buffer.seek(0)

        imagen = Image.open(buffer)
        print(
            f"Dimensiones reales descargadas: {imagen.width}x{imagen.height}"
        )
        print(
            f"Formato real descargado: {imagen.format}"
        )
        print(
            "La portada NO será redimensionada, recortada ni recomprimida."
        )

        buffer.seek(0)

    except Exception as error:
        return (
            False,
            None,
            f"No se pudo preparar la portada de YouTube Music mediante get_album(): {error}"
        )

    # ========================================================
    # ENVIAR A TELEGRAM
    # ========================================================

    publication_state.mark_sending(song_key, "cover")
    try:
        respuesta = requests.post(
            f"{TELEGRAM_API}/sendPhoto",
            data={
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "HTML",
                **(
                    {
                        "reply_markup": json.dumps(
                            reply_markup,
                            ensure_ascii=False,
                        )
                    }
                    if con_boton
                    else {}
                ),
            },
            files={
                "photo": (
                    f"{video_id}.jpg",
                    buffer,
                    "image/jpeg",
                )
            },
            timeout=60,
        )

        if not respuesta.ok:
            detalle = respuesta.text
            if respuesta.status_code >= 500:
                publication_state.mark_unknown(song_key, "cover", detalle)
            else:
                publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle

        datos = respuesta.json()
        if not datos.get("ok"):
            detalle = str(datos)
            publication_state.mark_failed(song_key, "cover", detalle)
            return False, None, detalle

        message_id = int(datos.get("result", {}).get("message_id"))
        publication_state.mark_sent(song_key, "cover", message_id)
        return True, message_id, None

    except Exception as error:
        publication_state.mark_unknown(song_key, "cover", str(error))
        return False, None, str(error)


# ============================================================
# CREAR LÍNEA BASE
# ============================================================

def crear_linea_base():
    """
    Crea una línea base exclusivamente con identificadores de Deezer.
    No publica lanzamientos ni consulta el catálogo de YouTube Music.
    """
    print()
    print("CREANDO NUEVA LÍNEA BASE DE DEEZER")
    print("No se publicará ningún lanzamiento.")
    print()

    canciones_registradas = set()
    artistas_sin_deezer = []

    for numero, artista in enumerate(ARTISTAS, start=1):
        print(f"[{numero}/{len(ARTISTAS)}] Comprobando: {artista['nombre']}")
        if not artista.get("deezer_id"):
            artistas_sin_deezer.append(artista["nombre"])
            print("  AVISO: falta deezer_id; no se puede crear su línea base.")
            continue

        antes = len(canciones_registradas)
        buscar_lanzamientos_deezer(
            artista,
            canciones_registradas,
            crear_base=True,
        )
        print(
            f"  Identificadores añadidos a la línea base: "
            f"{len(canciones_registradas) - antes}"
        )

    estado = {
        "version": ESTADO_VERSION,
        "canciones": canciones_registradas,
    }
    guardar_estado(estado)

    print()
    print("=" * 60)
    print("LÍNEA BASE DE DEEZER CREADA")
    print(f"Artistas sin deezer_id: {', '.join(artistas_sin_deezer) or 'ninguno'}")
    print(f"Identificadores registrados: {len(canciones_registradas)}")
    print("No se publicó ninguna canción.")
    print("=" * 60)
    return estado


# ============================================================
# PROGRAMA PRINCIPAL
# ============================================================

def ids_canales_monitorizados():
    """Conjunto con todos los channel_id de los artistas configurados."""
    ids = set()
    for artista in ARTISTAS:
        if artista.get("channel_id"):
            ids.add(artista["channel_id"])
        ids.update(artista.get("channel_ids") or [])
    return ids


def buscar_colaboraciones_artista(
    ytmusic,
    artista,
    ids_monitorizados,
    canciones_publicadas,
    albumes_cache,
):
    """
    Busca canciones donde aparece un artista monitorizado (por ID de canal,
    nunca por nombre) aunque estén en el canal de otro artista.
    Devuelve las canciones candidatas del año actual. Las de años anteriores,
    y todo lo encontrado en la primera pasada de cada artista, se registran
    como históricas.
    """
    if not (artista.get("channel_id") or artista.get("channel_ids")):
        return []

    nombre = artista["nombre"]
    marca_base = f"base:colab:{normalizar_nombre(nombre)}"
    primera_pasada = marca_base not in canciones_publicadas
    anio_actual = datetime.now(timezone.utc).year

    try:
        resultados = ytmusic.search(
            nombre,
            filter="songs",
            limit=40,
        )
    except Exception as error:
        print(f"  Colaboraciones: no se pudo buscar '{nombre}': {error}")
        return []

    candidatas = []
    registradas = 0

    for resultado in resultados or []:
        if not isinstance(resultado, dict):
            continue

        video_id = resultado.get("videoId")
        titulo = resultado.get("title")
        if not video_id or not titulo:
            continue

        cancion_id = f"video:{video_id}"
        if cancion_id in canciones_publicadas:
            continue

        artistas_resultado = [
            a
            for a in (resultado.get("artists") or [])
            if isinstance(a, dict)
        ]
        ids_resultado = {
            a.get("id") for a in artistas_resultado if a.get("id")
        }
        if not (ids_resultado & ids_monitorizados):
            continue

        album = resultado.get("album")
        album = album if isinstance(album, dict) else {}
        album_id = album.get("id")

        datos_album = None
        if album_id:
            if album_id in albumes_cache:
                datos_album = albumes_cache[album_id]
            else:
                try:
                    datos_album = ytmusic.get_album(album_id)
                except Exception as error:
                    print(
                        f"  Colaboraciones: no se pudo obtener el álbum "
                        f"{album_id}: {error}"
                    )
                    datos_album = None
                albumes_cache[album_id] = datos_album

        datos_album = datos_album if isinstance(datos_album, dict) else {}
        anio = datos_album.get("year") or resultado.get("year") or ""

        tipo = str(datos_album.get("type") or "Single").strip()
        if tipo.casefold() == "ep":
            tipo = "EP"
        elif tipo.casefold() in ("album", "álbum"):
            tipo = "Album"
        else:
            tipo = "Single"

        titulo_lanzamiento = (
            datos_album.get("title")
            or album.get("name")
            or titulo
        )

        cancion = crear_cancion_desde_track(
            {
                "videoId": video_id,
                "title": titulo,
                "artists": artistas_resultado,
            },
            nombre,
            tipo,
            anio,
            titulo_lanzamiento=titulo_lanzamiento,
            album_browse_id=album_id,
        )
        if not cancion:
            continue

        anio_numero = _anio_numerico(cancion)
        if not anio_numero:
            # Sin año fiable: no se publica ni se registra todavía.
            continue

        if primera_pasada or anio_numero != anio_actual:
            canciones_publicadas.add(cancion_id)
            registrar_claves_cancion(canciones_publicadas, cancion)
            registradas += 1
        else:
            candidatas.append(cancion)

    canciones_publicadas.add(marca_base)

    if primera_pasada:
        print(
            f"  Colaboraciones: primera pasada, {registradas} "
            f"registrada(s) como históricas."
        )
    elif candidatas or registradas:
        print(
            f"  Colaboraciones: {len(candidatas)} candidata(s), "
            f"{registradas} histórica(s)."
        )

    return candidatas


def _deezer_get(ruta, params=None):
    """GET a la API pública de Deezer. Devuelve el JSON o None si falla."""
    for intento in range(2):
        try:
            time.sleep(0.2)
            respuesta = requests.get(
                f"{DEEZER_API}{ruta}",
                params=params,
                timeout=20,
            )
        except Exception as error:
            print(f"  Deezer: error HTTP consultando {ruta}: {type(error).__name__}: {error}")
            return None

        try:
            datos = respuesta.json()
        except (ValueError, requests.exceptions.JSONDecodeError) as error:
            estado_http = getattr(respuesta, "status_code", "desconocido")
            tipo_contenido = respuesta.headers.get("Content-Type", "desconocido")
            cuerpo = " ".join((getattr(respuesta, "text", "") or "").split())[:200]
            print(
                f"  Deezer: respuesta no JSON en {ruta} "
                f"(HTTP {estado_http}, Content-Type: {tipo_contenido}); "
                f"cuerpo={cuerpo!r}; error={type(error).__name__}: {error}"
            )
            return None

        if isinstance(datos, dict) and datos.get("error"):
            codigo = (datos["error"] or {}).get("code")
            if codigo == 4 and intento == 0:
                time.sleep(3)
                continue
            estado_http = getattr(respuesta, "status_code", "desconocido")
            print(
                f"  Deezer: {ruta} devolvió error "
                f"(HTTP {estado_http}): {datos['error']}"
            )
            return None

        return datos

    return None


def _albumes_deezer(deezer_id):
    """Lista los lanzamientos de un artista (hasta 300). None si falla."""
    albumes = []
    indice = 0
    for _ in range(3):
        datos = _deezer_get(
            f"/artist/{deezer_id}/albums",
            {"limit": 100, "index": indice},
        )
        if not isinstance(datos, dict):
            return None
        albumes.extend(datos.get("data") or [])
        if not datos.get("next"):
            break
        indice += 100
    return albumes


def _canciones_de_album_deezer(
    nombre,
    deezer_id,
    album_id,
    resumen,
    canciones_publicadas,
):
    """
    Convierte un álbum/EP/single de Deezer en canciones publicables.
    Solo incluye pistas donde participa el artista. Devuelve None si falla.
    """
    detalle = _deezer_get(f"/album/{album_id}")
    if not isinstance(detalle, dict):
        return None

    tipo_deezer = str(
        detalle.get("record_type") or resumen.get("record_type") or ""
    ).casefold()
    if tipo_deezer == "single":
        tipo = "Single"
    elif tipo_deezer == "ep":
        tipo = "EP"
    else:
        tipo = "Album"

    titulo_album = detalle.get("title") or resumen.get("title") or "Sin título"
    fecha = str(detalle.get("release_date") or resumen.get("release_date") or "")
    anio = fecha[:4]
    portada = (
        detalle.get("cover_xl")
        or detalle.get("cover_big")
        or resumen.get("cover_xl")
        or resumen.get("cover_big")
    )
    pistas = ((detalle.get("tracks") or {}).get("data")) or []

    resultado = []
    for pista in pistas:
        track_id = pista.get("id")
        if not track_id:
            continue
        cancion_id = f"deezer:{track_id}"
        if cancion_id in canciones_publicadas:
            continue

        detalle_pista = _deezer_get(f"/track/{track_id}")
        if not isinstance(detalle_pista, dict):
            return None

        contribuyentes = [
            c
            for c in (detalle_pista.get("contributors") or [])
            if isinstance(c, dict) and c.get("name")
        ]
        if not contribuyentes:
            contribuyentes = [pista.get("artist") or {"name": nombre}]

        ids_contribuyentes = {str(c.get("id")) for c in contribuyentes}
        if str(deezer_id) not in ids_contribuyentes:
            # Pista donde no participa el artista (p. ej. recopilatorios).
            canciones_publicadas.add(cancion_id)
            continue

        titulo = detalle_pista.get("title") or pista.get("title")
        if not titulo:
            continue

        resultado.append(
            {
                "id": cancion_id,
                "video_id": f"deezer{track_id}",
                "titulo": titulo,
                "artistas": formatear_artistas(
                    [c["name"] for c in contribuyentes]
                ),
                "tipo": tipo,
                "anio": anio,
                "nombre_publicacion": (
                    "Single" if tipo == "Single" else titulo_album
                ),
                "youtube_url": None,
                "boton_texto": "▶️ Escuchar en Deezer",
                "boton_url": (
                    detalle_pista.get("link")
                    or pista.get("link")
                    or detalle.get("link")
                ),
                "artista_monitorizado": nombre,
                "titulo_lanzamiento": titulo_album,
                "album_browse_id": None,
                "portada_url": portada,
                "fuente": "deezer",
                "fecha_lanzamiento_deezer": fecha,
            }
        )

    return resultado


def buscar_lanzamientos_deezer(artista, canciones_publicadas, crear_base=False):
    """
    Fuente exclusiva de detección: catálogo de lanzamientos de Deezer.

    release_date del álbum Deezer gobierna la elegibilidad. Los marcadores
    deezer:baseline:album:* distinguen álbumes presentes al crear la línea
    base de marcadores heredados que pudieron omitir canciones en la migración.
    """
    deezer_id = str(artista.get("deezer_id") or "").strip()
    if not deezer_id:
        print(f"  Deezer: {artista.get('nombre')} no tiene deezer_id; requiere configuración.")
        return []

    nombre = artista["nombre"]
    marca_base = f"base:deezer:{deezer_id}"
    primera_pasada = marca_base not in canciones_publicadas
    albumes = _albumes_deezer(deezer_id)
    if albumes is None:
        print(f"  Deezer: no se pudo leer el catálogo de {nombre}; se reintentará.")
        return []

    hoy = datetime.now(timezone.utc).date()
    candidatas = []
    registrados = 0

    for album in albumes:
        if not isinstance(album, dict) or not album.get("id"):
            continue

        album_id = str(album["id"])
        marca_album = f"deezer:album:{album_id}"
        marca_baseline = f"deezer:baseline:album:{album_id}"
        marca_procesado = f"deezer:processed:album:{album_id}"

        try:
            fecha = datetime.strptime(
                str(album.get("release_date") or "")[:10],
                "%Y-%m-%d",
            ).date()
        except ValueError:
            print(
                f"  Deezer: fecha ausente o inválida; revisión manual: "
                f"{nombre} — {album.get('title') or album_id}."
            )
            continue

        if fecha > hoy:
            continue

        if crear_base:
            if marca_album in canciones_publicadas:
                continue
            if fecha.year < hoy.year:
                canciones_publicadas.add(marca_album)
                registrados += 1
                continue

            # Para álbumes del año vigente se registran IDs y claves de pista
            # en memoria, sin resolver previews ni publicar.
            if fecha.year == hoy.year:
                canciones_album = _canciones_de_album_deezer(
                    nombre,
                    deezer_id,
                    album_id,
                    album,
                    canciones_publicadas,
                )
                if canciones_album is None:
                    continue
                for cancion in canciones_album:
                    canciones_publicadas.add(cancion["id"])
                    registrar_claves_cancion(canciones_publicadas, cancion)
                canciones_publicadas.add(marca_album)
                canciones_publicadas.add(marca_baseline)
                registrados += 1
            continue

        if fecha.year < hoy.year:
            canciones_publicadas.add(marca_album)
            continue

        if fecha.year > hoy.year:
            continue

        # Una línea base nueva ya registró las pistas del álbum actual.
        if marca_baseline in canciones_publicadas:
            continue

        # No se omite por el marcador heredado deezer:album:*: versiones
        # anteriores pudieron marcar el álbum sin registrar sus pistas.
        if marca_procesado in canciones_publicadas:
            continue

        canciones_album = _canciones_de_album_deezer(
            nombre,
            deezer_id,
            album_id,
            album,
            canciones_publicadas,
        )
        if canciones_album is None:
            continue

        if canciones_album:
            candidatas.extend(canciones_album)
        else:
            canciones_publicadas.add(marca_album)
            canciones_publicadas.add(marca_procesado)

    canciones_publicadas.add(marca_base)

    if crear_base:
        print(
            f"  Deezer: línea base de {nombre}, "
            f"{registrados} lanzamiento(s) registrados."
        )
    elif primera_pasada:
        print(
            f"  Deezer: migración de historial para {nombre}; "
            f"{len(candidatas)} canción(es) del año vigente evaluadas."
        )
    elif candidatas:
        print(f"  Deezer: {len(candidatas)} canción(es) candidata(s) para {nombre}.")

    return candidatas


def resolver_handle_a_channel_id(handle):
    """
    Obtiene el channel_id (UC...) de un canal a partir de su @usuario.
    Devuelve None si no se logra; en ese caso el artista se omite.
    """
    handle = str(handle or "").strip()
    if not handle:
        return None
    if not handle.startswith("@"):
        handle = "@" + handle

    try:
        respuesta = requests.get(
            f"https://www.youtube.com/{handle}",
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36"
                ),
                "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
                "Cookie": "CONSENT=YES+1; SOCS=CAI",
            },
            timeout=30,
        )
        respuesta.raise_for_status()
        texto = respuesta.text

        patrones = (
            r'<link rel="canonical" href="https://www\.youtube\.com/channel/(UC[\w-]{22})"',
            r'"externalId":"(UC[\w-]{22})"',
            r'"channelId":"(UC[\w-]{22})"',
        )
        for patron in patrones:
            coincidencia = re.search(patron, texto)
            if coincidencia:
                return coincidencia.group(1)
    except Exception as error:
        print(f"No se pudo resolver {handle}: {error}")

    return None


def resolver_handles_artistas(artistas):
    """
    Completa el channel_id de los artistas configurados con "handle".
    Si no se puede resolver, ese artista se omite en esta ejecución
    (sin alertas ni cambios en el estado).
    """
    resultado = []
    for artista in artistas:
        handle = artista.get("handle")
        if handle and not artista.get("channel_id"):
            channel_id = resolver_handle_a_channel_id(handle)
            if not channel_id:
                print(
                    f"AVISO: no se pudo resolver {handle} "
                    f"({artista.get('nombre')}); se omite en esta ejecución."
                )
                continue
            print(f"Resuelto {handle} -> {channel_id}")
            artista = {**artista, "channel_id": channel_id}
        resultado.append(artista)
    return resultado


def main():

    print(
        "=" * 60
    )

    print(
        "CUBATON MUSIC BOT"
    )

    print(
        "Detector automático "
        "de nuevas canciones"
    )

    print(
        "Singles + EP + Álbumes"
    )

    print(
        "=" * 60
    )

    if not TELEGRAM_BOT_TOKEN:

        print(
            "ERROR: No existe el secreto "
            "TELEGRAM_BOT_TOKEN."
        )

        raise SystemExit(1)

    # Verificar que el token sea válido antes de continuar.
    try:
        respuesta_token = requests.get(
            f"{TELEGRAM_API}/getMe",
            timeout=30,
        )
    except Exception as error:
        print(
            "ERROR: No se pudo contactar con Telegram "
            f"para validar el token ({type(error).__name__})."
        )
        raise SystemExit(1)

    if not respuesta_token.ok:
        print(
            "ERROR: TELEGRAM_BOT_TOKEN no es válido "
            f"({respuesta_token.status_code})."
        )
        raise SystemExit(1)

    # La detección no consulta YouTube Music: Deezer es la fuente única.
    ytmusic = None

    # ========================================================
    # CARGAR ESTADO
    # ========================================================

    # Cargar primero el estado granular para no crear una línea base
    # si existe historial de mensajes pero falta releases.json.
    try:
        publication_state = TelegramMessageState()
    except PublicationStateError as error:
        log.critical("Estado de publicaciones no seguro: %s", error)
        raise SystemExit(1)

    try:
        estado = cargar_estado()
    except RuntimeError as error:
        log.critical("Estado de lanzamientos no seguro: %s", error)
        raise SystemExit(1)

    if estado is None:
        if publication_state.data.get("songs"):
            log.critical(
                "Falta %s, pero existe historial de mensajes de Telegram. "
                "Se detiene el bot para evitar perder publicaciones pendientes.",
                STATE_FILE,
            )
            raise SystemExit(1)

        crear_linea_base()
        return

    canciones_publicadas = estado["canciones"]


    print()

    print(
        "Canciones registradas "
        "actualmente: "
        f"{len(canciones_publicadas)}"
    )

    print()

    # ========================================================
    # DETECTAR NUEVAS CANCIONES
    # ========================================================

    tamano_estado_inicial = len(canciones_publicadas)

    nuevas_canciones = []

    detectadas_en_esta_ejecucion = (
        set()
    )

    for numero, artista in enumerate(
        ARTISTAS,
        start=1
    ):

        print(
            f"[{numero}/{len(ARTISTAS)}] "
            f"Comprobando: "
            f"{artista['nombre']}"
        )

        # Único detector de lanzamientos: Deezer.
        canciones = []
        if BUSCAR_EN_DEEZER:
            canciones = buscar_lanzamientos_deezer(
                artista,
                canciones_publicadas,
            )
        else:
            print(
                "  Detector Deezer desactivado por configuración; "
                "no se consulta YouTube Music como alternativa."
            )

        # Registra la clave (artista + título) de las canciones ya
        # conocidas, para reconocerlas si reaparecen con otro ID.
        for cancion in canciones:
            if cancion.get("id") in canciones_publicadas:
                registrar_claves_cancion(canciones_publicadas, cancion)

        # Aplicar la política anual antes de preparar fuentes nuevas:
        # así los lanzamientos antiguos tampoco se registran como históricos
        # por la regla de "solo la última".
        (
            canciones_elegibles,
            canciones_excluidas,
            canciones_revision_manual,
        ) = filtrar_canciones_por_politica(
            canciones,
            artista["nombre"],
            historial_ids=canciones_publicadas,
            current_year=datetime.now(timezone.utc).year,
        )

        for cancion, decision in canciones_excluidas:
            print(
                "  Omitida (fuera del año actual): "
                f"{cancion.get('titulo')} "
                f"[{decision['motivo']}]"
            )

        for cancion, decision in canciones_revision_manual:
            log.warning(
                "Candidata retenida para revisión manual: artista=%s, "
                "cancion=%s, año=%s, motivo=%s",
                artista["nombre"],
                cancion.get("titulo"),
                cancion.get("anio"),
                decision["motivo"],
            )
            # No se registra como publicada ni entra en el selector
            # de la fuente nueva; podrá reevaluarse más adelante.

        canciones = preparar_nuevas_fuentes(
            canciones_elegibles,
            canciones_publicadas,
        )

        for cancion in canciones:

            cancion_id = cancion[
                "id"
            ]

            # Ya publicada
            if (
                cancion_id
                in canciones_publicadas
            ):
                continue

            # Duplicada en esta ejecución
            if (
                cancion_id
                in detectadas_en_esta_ejecucion
            ):
                continue

            clave = clave_cancion(cancion)
            clave_base = clave_base_cancion(cancion)

            # Misma canción con otro ID o desde otra fuente
            if (
                clave in canciones_publicadas
                or clave_base in canciones_publicadas
                or clave in detectadas_en_esta_ejecucion
                or clave_base in detectadas_en_esta_ejecucion
            ):
                print(
                    "  Omitida (misma canción con otro ID): "
                    f"{cancion['titulo']}"
                )
                canciones_publicadas.add(cancion_id)
                continue

            detectadas_en_esta_ejecucion.add(
                cancion_id
            )
            detectadas_en_esta_ejecucion.add(
                clave
            )
            detectadas_en_esta_ejecucion.add(
                clave_base
            )

            # Para canciones detectadas por Deezer, intenta resolver un enlace
            # fiable de YouTube Music. El resolver conserva Deezer si hay
            # ambigüedad, error o datos inválidos. Se ejecuta solo después
            # de deduplicar y aceptar la canción, evitando búsquedas inútiles.
            if cancion.get("fuente") == "deezer":
                try:
                    cancion = resolver_enlace_ytmusic(cancion)
                except Exception as error:
                    # Una falla del buscador de enlaces nunca debe bloquear
                    # la publicación ni reemplazar el enlace Deezer.
                    log.warning(
                        "No se pudo resolver enlace YTM para %s; "
                        "se conserva Deezer: %s",
                        cancion.get("titulo"),
                        error,
                    )

                estado_resolucion = cancion.get("resolucion_ytmusic")
                if estado_resolucion == "coincidencia":
                    print("  Enlace de publicación resuelto a YouTube Music.")
                else:
                    print(
                        "  Se conserva el enlace Deezer "
                        f"(resolución YTM: {estado_resolucion or 'sin dato'})."
                    )

            nuevas_canciones.append(
                cancion
            )

    # Guarda lo registrado como histórico o duplicado en esta ejecución
    if len(canciones_publicadas) != tamano_estado_inicial:
        guardar_estado(estado)

    # ========================================================
    # RECUPERAR PUBLICACIONES INCOMPLETAS
    # ========================================================

    claves_detectadas = {
        clave_cancion(cancion)
        for cancion in nuevas_canciones
    }
    reanudadas = 0
    for clave_pendiente, datos_guardados in publication_state.incomplete_songs():
        if clave_pendiente in claves_detectadas:
            continue
        nuevas_canciones.append(datos_guardados)
        claves_detectadas.add(clave_pendiente)
        reanudadas += 1

    if reanudadas:
        print(
            f"Se recuperan {reanudadas} publicación(es) incompleta(s) "
            "desde el estado persistente."
        )

    # ========================================================
    # RESULTADO DEL DETECTOR
    # ========================================================

    print()

    if not nuevas_canciones:

        print(
            "No se detectaron "
            "canciones nuevas."
        )

        print(
            "No hay nada que publicar."
        )

        return

    print(
        f"Se detectaron "
        f"{len(nuevas_canciones)} "
        "canción(es) nueva(s)."
    )

    print()

    # ========================================================
    # PUBLICAR / REANUDAR
    # ========================================================

    publicadas = 0
    errores = 0

    for numero, cancion in enumerate(nuevas_canciones, start=1):
        print(f"[PUBLICACIÓN {numero}/{len(nuevas_canciones)}]")
        print(f"Artista(s): {cancion['artistas']}")
        print(f"Canción: {cancion['titulo']}")
        print(f"Lanzamiento: {cancion['nombre_publicacion']}")
        print(f"Año: {cancion['anio']}")

        song_key = clave_cancion(cancion)
        try:
            publication_state.ensure_song(
                song_key,
                song_id=cancion.get("id"),
                title=cancion.get("titulo"),
                artists=cancion.get("artistas"),
                video_id=cancion.get("video_id"),
                song_data=cancion,
            )

            cover_step = publication_state.get_step(song_key, "cover")
            preview_step = publication_state.get_step(song_key, "preview")

            # Un envío desconocido no se reintenta: podría duplicar un
            # mensaje que Telegram sí recibió antes de perderse la respuesta.
            unknown_steps = [
                name for name, step in (
                    ("portada", cover_step),
                    ("preview", preview_step),
                )
                if step.get("status") == "unknown"
            ]
            if unknown_steps:
                detalle = (
                    "Estado de envío desconocido para: "
                    + ", ".join(unknown_steps)
                    + ". Revisar el canal antes de autorizar un reintento."
                )
                print(f"PUBLICACIÓN BLOQUEADA: {detalle}")
                errores += 1
                enviar_alerta_error(cancion, "Revisión de publicación", detalle)
                continue

            # Buscar el preview solo si aún no está resuelto.
            preview = None
            if preview_step.get("status") in ("pending", "failed"):
                if ENVIAR_PREVIEW_AUDIO:
                    try:
                        preview = buscar_preview(cancion)
                    except PreviewSearchTemporaryError as error:
                        # Un fallo de proveedor no demuestra que el preview no exista.
                        # Se conserva como failed para reintentarlo en el próximo ciclo.
                        publication_state.mark_failed(
                            song_key,
                            "preview",
                            f"Error temporal buscando preview: {error}",
                        )
                        print(
                            "Preview pendiente de reintento por fallo temporal: "
                            f"{error}"
                        )
                    else:
                        if preview is None:
                            publication_state.mark_not_available(
                                song_key,
                                "preview",
                                "No se encontró un preview disponible en Apple Music ni Deezer.",
                            )
                else:
                    publication_state.mark_not_available(
                        song_key,
                        "preview",
                        "El envío de previews está desactivado en config.py.",
                    )

            # Si el preview ya fue enviado o se determinó que no existe,
            # no hace falta volver a buscarlo.
            preview_step = publication_state.get_step(song_key, "preview")
            preview_disponible = (
                preview is not None
                or preview_step.get("status") == "sent"
            )
            cover_step = publication_state.get_step(song_key, "cover")

            if cover_step.get("status") != "sent":
                exito, cover_message_id, error = publicar_cancion(
                    None,
                    cancion,
                    con_boton=(BOTON_EN_POST or not preview_disponible),
                    publication_state=publication_state,
                    song_key=song_key,
                )
                if not exito:
                    print("ERROR AL PUBLICAR LA PORTADA")
                    print(error)
                    errores += 1
                    enviar_alerta_error(cancion, "Publicación de portada", error)
                    continue
                print(f"Portada publicada. message_id={cover_message_id}")
            else:
                print(
                    "Portada ya publicada; se conserva message_id="
                    f"{cover_step.get('message_id')}. No se duplica."
                )

            # El preview se envía únicamente si todavía no se ha enviado.
            preview_step = publication_state.get_step(song_key, "preview")
            if preview is not None and preview_step.get("status") != "sent":
                exito, preview_message_id, error = enviar_preview_audio(
                    cancion,
                    preview,
                    publication_state,
                    song_key,
                )
                if not exito:
                    print("ERROR AL PUBLICAR EL PREVIEW")
                    print(error)
                    errores += 1
                    enviar_alerta_error(cancion, "Publicación de preview", error)
                    continue
                print(f"Preview publicado. message_id={preview_message_id}")
            elif preview_step.get("status") == "sent":
                print(
                    "Preview ya publicado; se conserva message_id="
                    f"{preview_step.get('message_id')}. No se duplica."
                )

            # La canción solo entra en el estado de deduplicación cuando
            # portada y preview están resueltos (enviado/no disponible).
            if publication_state.is_song_complete(song_key):
                canciones_publicadas.add(cancion["id"])
                registrar_claves_cancion(canciones_publicadas, cancion)
                guardar_estado(estado)
                publicadas += 1
                print("PUBLICACIÓN COMPLETA Y ESTADO GUARDADO.")
            else:
                errores += 1
                print("PUBLICACIÓN INCOMPLETA: se reanudará en el próximo ciclo.")

            time.sleep(PAUSA_ENTRE_PUBLICACIONES)

        except PublicationStateError as error:
            log.exception("Error en estado granular de %s", song_key)
            errores += 1
            enviar_alerta_error(cancion, "Estado granular de publicación", str(error))
            continue

        print()

    # ========================================================
    # RESUMEN
    # ========================================================

    print(
        "=" * 60
    )

    print(
        "RESUMEN DE LA EJECUCIÓN"
    )

    print(
        f"Nuevas detectadas: "
        f"{len(nuevas_canciones)}"
    )

    print(
        f"Publicadas: "
        f"{publicadas}"
    )

    print(
        f"Errores: "
        f"{errores}"
    )

    print(
        "Total registradas en estado: "
        f"{len(canciones_publicadas)}"
    )

    print(
        "=" * 60
    )

    if errores > 0:
        raise SystemExit(1)


# ============================================================
# INICIO
# ============================================================

if __name__ == "__main__":
    main()
