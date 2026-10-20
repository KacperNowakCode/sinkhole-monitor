"""Ręcznie przygotowane serie pomiarów do testów logiki alarmów."""

from __future__ import annotations

import math
from typing import Any

from backend.alerts import NodeConfig

T0 = 1_760_000_000
INTERVAL_S = 300  # zgodnie z config.yaml
BASELINE_N = 10  # zgodnie z config.yaml
TOTAL = 20  # 10 pomiarów na bazę + 10 po zmianie
NOW = T0 + (TOTAL - 1) * INTERVAL_S

# Prototyp: node 1 i node 2 na linii do leja, referencja daleko.
# n2 ma oś X obróconą o 30° względem kierunku do leja.
NODES = [
    NodeConfig("n1", is_reference=False, alpha_deg=0.0),
    NodeConfig("n2", is_reference=False, alpha_deg=30.0),
    NodeConfig("ref", is_reference=True, alpha_deg=0.0),
]

# Nachylenie po montażu [°] (θx, θy): baza powinna je usunąć
MOUNT_OFFSET = {"n1": (1.20, -0.70), "n2": (-0.40, 2.10), "ref": (0.30, 0.15)}

# Drobny szum czujnika [°], deterministyczny
NOISE = (0.01, -0.01, 0.005, -0.005, 0.0)


def calm(n: int = TOTAL, phase: int = 0) -> list[float]:
    """Brak zmiany, tylko szum."""
    return [NOISE[(i + phase) % len(NOISE)] for i in range(n)]


def step(amount: float, start: int = BASELINE_N, n: int = TOTAL, phase: int = 0) -> list[float]:
    """Szum, a od pomiaru `start` trwała zmiana o `amount` stopni."""
    return [v + (amount if i >= start else 0.0) for i, v in enumerate(calm(n, phase))]


def toward(node_id: str, amount: float) -> tuple[list[float], list[float]]:
    """Przechył o `amount` stopni w stronę leja, rozłożony na osie węzła."""
    alpha = math.radians(next(n.alpha_deg for n in NODES if n.node_id == node_id))
    return step(amount * math.cos(alpha)), step(amount * math.sin(alpha), phase=2)


def series(
    node_id: str, dx: list[float] | None = None, dy: list[float] | None = None
) -> list[dict[str, Any]]:
    """Rekordy pomiarów w formacie z docs/data-format.md; dx/dy to zmiany od montażu."""
    dx = dx if dx is not None else calm()
    dy = dy if dy is not None else calm(phase=2)
    off_x, off_y = MOUNT_OFFSET[node_id]
    return [
        {
            "node_id": node_id,
            "ts": T0 + i * INTERVAL_S,
            "theta_x": off_x + x,
            "theta_y": off_y + y,
            "temp_mcp": 15.0,
            "temp_mpu": None,
            "n_samples": 64,
        }
        for i, (x, y) in enumerate(zip(dx, dy, strict=True))
    ]
