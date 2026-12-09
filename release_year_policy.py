"""Política aislada de elegibilidad anual para lanzamientos.

No consulta catálogos, historial, configuración ni servicios externos.
La unidad de decisión es el lanzamiento: si un álbum es nuevo, se
conserva su tracklist completo aunque algunas pistas sean antiguas.
"""
from datetime import date, datetime
import re


_ALBUM_TYPES = {"album", "ep", "compilation", "compilación", "álbum"}


def _release_year(value):
    """Devuelve el año de una fecha/año válido; None si falta o es dudoso."""
    if value is None:
        return None
    if isinstance(value, int):
        return value if 1 <= value <= 9999 else None
    if isinstance(value, date):
        return value.year
    if not isinstance(value, str):
        return None

    raw = value.strip()
    if not raw:
        return None
    if re.fullmatch(r"\d{4}", raw):
        year = int(raw)
        return year if 1 <= year <= 9999 else None
    try:
        return date.fromisoformat(raw[:10]).year
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).year
    except ValueError:
        return None


def evaluar_lanzamiento(lanzamiento, current_year=None):
    """Clasifica un lanzamiento como incluir, excluir o revisión manual.

    Para álbumes/EP/recopilaciones se usa la fecha del lanzamiento como
    criterio y se incluye el tracklist completo. Para singles u otros
    lanzamientos individuales se usa la fecha disponible del propio
    lanzamiento. Las fechas desconocidas nunca se aceptan automáticamente.
    """
    if current_year is None:
        current_year = date.today().year

    tipo = str(lanzamiento.get("type") or lanzamiento.get("tipo") or "").strip().lower()
    es_album = tipo in _ALBUM_TYPES
    fecha = lanzamiento.get("release_date")
    if fecha is None:
        fecha = lanzamiento.get("year")
    anio = _release_year(fecha)

    if anio is None:
        return {
            "decision": "revision_manual",
            "motivo": "fecha_desconocida_o_invalida",
            "incluir_tracklist_completo": False,
            "anio": None,
        }
    if anio < current_year:
        return {
            "decision": "excluir",
            "motivo": "lanzamiento_de_anio_anterior",
            "incluir_tracklist_completo": False,
            "anio": anio,
        }
    if anio > current_year:
        return {
            "decision": "revision_manual",
            "motivo": "fecha_futura",
            "incluir_tracklist_completo": False,
            "anio": anio,
        }

    return {
        "decision": "incluir",
        "motivo": "album_nuevo_tracklist_completo" if es_album else "lanzamiento_del_anio_actual",
        "incluir_tracklist_completo": es_album,
        "anio": anio,
    }
