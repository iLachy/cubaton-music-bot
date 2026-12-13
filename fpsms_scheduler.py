"""Funciones puras para el calendario de ejecución de Cubatón."""
from __future__ import annotations


def next_interval_timestamp(now: float, interval_seconds: int = 900) -> int:
    """Devuelve el siguiente límite de intervalo, nunca el instante actual."""
    if interval_seconds <= 0:
        raise ValueError("interval_seconds debe ser mayor que cero.")
    return (int(now // interval_seconds) + 1) * interval_seconds
