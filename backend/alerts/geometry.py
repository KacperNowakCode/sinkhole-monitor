"""Rzut zmiany nachylenia na kierunek leja (kroki 5–6 potoku)."""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike, NDArray


def project_to_sink(
    dx: ArrayLike, dy: ArrayLike, alpha_deg: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Zwraca (d, m): składową w stronę leja i całkowitą wielkość zmiany.

    d = Δθx·cos(α) + Δθy·sin(α), m = √(Δθx² + Δθy²);
    α to kąt od osi X węzła do kierunku ku lejowi (docs/data-format.md).
    """
    dx_arr = np.asarray(dx, dtype=float)
    dy_arr = np.asarray(dy, dtype=float)
    alpha = np.deg2rad(alpha_deg)
    d = dx_arr * np.cos(alpha) + dy_arr * np.sin(alpha)
    m = np.hypot(dx_arr, dy_arr)
    return d, m


def is_toward_sink(
    d: ArrayLike, m: ArrayLike, threshold_deg: float, direction_ratio: float
) -> NDArray[np.bool_]:
    """Ruch „w stronę leja”: d > próg i d/m > direction_ratio.

    Warunek d/m > r zapisany jako d > r·m, bez dzielenia; przy d > próg > 0 i tak m > 0.
    """
    d_arr = np.asarray(d, dtype=float)
    m_arr = np.asarray(m, dtype=float)
    return (d_arr > threshold_deg) & (d_arr > direction_ratio * m_arr)
