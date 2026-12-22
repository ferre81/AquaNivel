"""Funciones que usa AquaNivel para calcular el nivel y controlar la alarma."""
from __future__ import annotations

import math

NIVEL_MINIMO = 0.0
NIVEL_MAXIMO = 100.0
UMBRAL_MINIMO = 20.0
UMBRAL_MAXIMO = 95.0
HISTERESIS_PCT = 3.0


def validar_calibracion(distancia_vacio_cm: float, distancia_lleno_cm: float) -> bool:
    """Comprueba que la distancia con el depósito vacío sea mayor que la de lleno."""
    valores = (distancia_vacio_cm, distancia_lleno_cm)
    if not all(math.isfinite(float(v)) for v in valores):
        return False
    return float(distancia_vacio_cm) > float(distancia_lleno_cm) + 2.0


def limitar(valor: float, minimo: float, maximo: float) -> float:
    return max(minimo, min(maximo, float(valor)))


def calcular_nivel_pct(
    distancia_cm: float,
    distancia_vacio_cm: float,
    distancia_lleno_cm: float,
) -> float:
    """Calcula el porcentaje de llenado a partir de la distancia medida.

    La distancia de vacío equivale a 0 % y la de lleno a 100 %.
    Si la lectura sale del rango, el resultado se deja entre 0 y 100 %.
    """
    if not validar_calibracion(distancia_vacio_cm, distancia_lleno_cm):
        raise ValueError("Calibración inválida: distancia de vacío debe superar la de lleno en más de 2 cm.")
    if not math.isfinite(float(distancia_cm)) or float(distancia_cm) < 0:
        raise ValueError("La distancia debe ser un número finito no negativo.")
    porcentaje = (
        (float(distancia_vacio_cm) - float(distancia_cm))
        / (float(distancia_vacio_cm) - float(distancia_lleno_cm))
    ) * 100.0
    return limitar(porcentaje, NIVEL_MINIMO, NIVEL_MAXIMO)


def calcular_distancia_cm(
    nivel_pct: float,
    distancia_vacio_cm: float,
    distancia_lleno_cm: float,
) -> float:
    """Obtiene la distancia que corresponde al nivel usado en la simulación."""
    if not validar_calibracion(distancia_vacio_cm, distancia_lleno_cm):
        raise ValueError("Calibración inválida.")
    porcentaje = limitar(nivel_pct, NIVEL_MINIMO, NIVEL_MAXIMO) / 100.0
    return float(distancia_vacio_cm) - porcentaje * (
        float(distancia_vacio_cm) - float(distancia_lleno_cm)
    )


def actualizar_estado_alarma(
    nivel_pct: float,
    umbral_pct: float,
    alarma_activa: bool = False,
) -> bool:
    """Mantiene una diferencia de 3 puntos para que la alarma no cambie a cada rato."""
    nivel = limitar(nivel_pct, NIVEL_MINIMO, NIVEL_MAXIMO)
    umbral = limitar(umbral_pct, UMBRAL_MINIMO, UMBRAL_MAXIMO)
    if alarma_activa:
        return nivel >= max(NIVEL_MINIMO, umbral - HISTERESIS_PCT)
    return nivel >= umbral
