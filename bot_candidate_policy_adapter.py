"""Adaptador aislado entre el esquema de bot.py y la política de candidatos.

No consulta servicios, no lee/escribe estado y no está conectado al bot.
"""
import re

from release_candidate_policy import evaluar_candidato


_SEPARADOR_FEAT = re.compile(r"\s+(?:feat(?:uring)?\.?|ft\.?)\s+", re.IGNORECASE)


def _creditos_desde_esquema_bot(valor):
    """Convierte el crédito visible del bot en créditos verificables."""
    if isinstance(valor, (list, tuple, set)):
        partes = [str(item).strip() for item in valor if str(item).strip()]
    else:
        partes = [str(valor or "").strip()]

    creditos = []
    for parte in partes:
        for bloque in parte.split(","):
            for item in _SEPARADOR_FEAT.split(bloque):
                item = item.strip()
                if not item:
                    continue
                # Conserva el crédito conjunto completo y añade sus miembros
                # individuales. Esto cubre la normalización especial
                # "Rey Tony & Helabusador" sin perder nombres de dúos.
                creditos.append(item)
                if "&" in item:
                    creditos.extend(
                        miembro.strip()
                        for miembro in item.split("&")
                        if miembro.strip()
                    )
    return creditos


def adaptar_cancion_bot(cancion, artista_esperado):
    """Mapea campos del bot; solo acepta fecha de lanzamiento de Deezer.

    El campo 'anio' no es autoridad: únicamente se usa
    'fecha_lanzamiento_deezer' cuando la canción declara fuente Deezer.
    Así una fecha de YTM nunca puede habilitar una publicación.
    """
    if not isinstance(cancion, dict):
        raise TypeError("La canción debe ser un diccionario.")

    return {
        "id": str(cancion.get("id") or "").strip(),
        "title": str(cancion.get("titulo") or "").strip(),
        # La identidad se fija al artista monitorizado; los créditos reales
        # se validan por separado y nunca se reescriben.
        "artist": str(artista_esperado or "").strip(),
        "artists": _creditos_desde_esquema_bot(cancion.get("artistas")),
        "year": (
            cancion.get("fecha_lanzamiento_deezer")
            if str(cancion.get("fuente") or "").casefold() == "deezer"
            else None
        ),
        "type": cancion.get("tipo"),
    }


def evaluar_cancion_bot(
    cancion,
    artista_esperado,
    historial_ids=(),
    identidades_vistas=(),
    current_year=None,
):
    """Evalúa una canción del esquema bot sin mutar entradas ni historial."""
    candidato = adaptar_cancion_bot(cancion, artista_esperado)
    return evaluar_candidato(
        candidato,
        artista_esperado,
        historial_ids=historial_ids,
        identidades_vistas=identidades_vistas,
        current_year=current_year,
    )
