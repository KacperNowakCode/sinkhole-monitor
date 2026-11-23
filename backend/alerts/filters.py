"""Filtry serii pomiarowych: baza, mediana krocząca, EWMA (kroki 2–3 potoku).

Wszystkie funkcje są bezstanowe i przyczynowe: wynik dla pomiaru i zależy tylko
od pomiarów 0..i, więc przeliczenie całej historii daje to samo co filtr online.
"""

from __future__ import annotations

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from numpy.typing import ArrayLike, NDArray


def baseline(values: ArrayLike, n: int) -> float:
    """Baza θ₀: mediana z pierwszych n pomiarów."""
    arr = np.asarray(values, dtype=float)
    if arr.size < n:
        raise ValueError(f"need at least {n} values for baseline, got {arr.size}")
    return float(np.median(arr[:n]))


def wrap180(values: ArrayLike) -> NDArray[np.float64]:
    """Różnica kątów sprowadzona do (−180°, 180°]: przejście 179° → −179° to zmiana o 2°, nie o 358°."""
    r = np.fmod(np.asarray(values, dtype=float), 360.0)
    r[r > 180.0] -= 360.0
    r[r <= -180.0] += 360.0
    return r


def angle_baseline(values: ArrayLike, n: int) -> float:
    """Baza θ₀ kąta: mediana z pierwszych n pomiarów liczona względem pierwszego pomiaru,
    żeby kąty krążące wokół ±180° (np. 179.9° i −179.9°) nie dawały bazy bliskiej 0°."""
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        raise ValueError(f"need at least {n} values for baseline, got 0")
    return float(arr[0] + baseline(wrap180(arr - arr[0]), n))


def rolling_median(values: ArrayLike, window: int) -> NDArray[np.float64]:
    """Przyczynowa mediana krocząca; na początku serii okno jest krótsze."""
    arr = np.asarray(values, dtype=float)
    out = np.empty_like(arr)
    head = min(window - 1, arr.size)
    for i in range(head):
        out[i] = np.median(arr[: i + 1])
    if arr.size >= window:
        out[window - 1 :] = np.median(sliding_window_view(arr, window), axis=1)
    return out


def ewma(values: ArrayLike, alpha: float) -> NDArray[np.float64]:
    """EWMA: y₀ = x₀, yᵢ = α·xᵢ + (1 − α)·yᵢ₋₁."""
    arr = np.asarray(values, dtype=float)
    out = np.empty_like(arr)
    if arr.size == 0:
        return out
    out[0] = arr[0]
    for i in range(1, arr.size):
        out[i] = alpha * arr[i] + (1 - alpha) * out[i - 1]
    return out
