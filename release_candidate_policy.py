"""Evaluación aislada de candidatos para pruebas sintéticas.

Este módulo no está conectado al detector del bot y no consulta servicios,
configuración, Telegram ni archivos de estado. Los créditos dudosos se
envían a revisión manual; la identidad usa el título completo para no
fusionar automáticamente versiones como Remix/Original.
"""
import re
import unicodedata

from release_year_policy import evaluar_lanzamiento


def _normalizar(valor):
    texto = unicodedata.normalize("NFKD", str(valor or ""))
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.casefold()
    texto = re.sub(r"[^a-z0-9]+", " ", texto)
    return " ".join(texto.split())


def _creditos(candidato):
    valor = candidato.get("artists")
    if isinstance(valor, (list, tuple, set)):
        return {_normalizar(x) for x in valor if _normalizar(x)}
    valor = candidato.get("artist_credit") or candidato.get("artist") or ""
    partes = re.split(r"\\s+(?:feat(?:uring)?\\.?|ft\\.?)\\s+", str(valor), flags=re.I)
    return {_normalizar(x) for x in partes if _normalizar(x)}


def identidad_candidato(candidato):
    """Identidad conservadora: artista esperado + título completo/versionado."""
    return (
        _normalizar(candidato.get("artist") or candidato.get("artist_credit")),
        _normalizar(candidato.get("title")),
    )


def evaluar_candidato(candidato, artista_esperado, historial_ids=(),
                       identidades_vistas=(), current_year=None):
    """Devuelve incluir/excluir/revisión sin modificar historial ni candidato."""
    lanzamiento = evaluar_lanzamiento(candidato, current_year=current_year)
    if lanzamiento["decision"] != "incluir":
        return {"decision": lanzamiento["decision"], "motivo": lanzamiento["motivo"],
                "identidad": identidad_candidato(candidato)}

    esperado = _normalizar(artista_esperado)
    if not esperado or esperado not in _creditos(candidato):
        return {"decision": "revision_manual", "motivo": "atribucion_no_confirmada",
                "identidad": identidad_candidato(candidato)}

    track_id = str(candidato.get("id") or "").strip()
    identidad = identidad_candidato(candidato)
    ids_previos = {str(x).strip() for x in historial_ids}
    identidades_previas = set(identidades_vistas)
    if (track_id and track_id in ids_previos) or identidad in identidades_previas:
        return {"decision": "excluir", "motivo": "duplicado_en_historial_o_fuentes",
                "identidad": identidad}

    return {"decision": "incluir", "motivo": "candidato_nuevo_validado",
            "identidad": identidad,
            "incluir_tracklist_completo": lanzamiento["incluir_tracklist_completo"]}
