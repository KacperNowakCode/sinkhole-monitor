"""Poziomy alarmu per węzeł (kroki 2–6 potoku, poziomy 0–2, FAULT, histereza).

Jeszcze niezaimplementowane: kompensacja temperatury (krok 1), tempo z regresji
i CUSUM (krok 7), poziom 3.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .config import AlertConfig
from .filters import angle_baseline, ewma, rolling_median, wrap180
from .geometry import is_toward_sink, project_to_sink


class AlertLevel(Enum):
    NORMAL = 0
    CAUTION = 1
    WARNING = 2
    FAULT = "FAULT"


@dataclass(frozen=True)
class NodeConfig:
    node_id: str
    is_reference: bool
    # Kąt od osi X węzła do kierunku ku lejowi; None = alarm przy przechyle w dowolnym kierunku
    alpha_deg: float | None = 0.0


@dataclass(frozen=True)
class _FilteredSeries:
    """Zmiana od bazy po medianie i EWMA, dla obu osi."""

    ts: NDArray[np.int64]
    dx: NDArray[np.float64]
    dy: NDArray[np.float64]


def evaluate(
    measurements: Iterable[Mapping[str, Any]],
    nodes: Iterable[NodeConfig],
    config: AlertConfig,
    now: int,
) -> dict[str, AlertLevel]:
    """Wyznacza poziom alarmu dla każdego skonfigurowanego węzła.

    `measurements` to rekordy wszystkich węzłów w dowolnej kolejności, od instalacji
    (baza θ₀ to mediana z pierwszych N). Pomiary nieznanych węzłów są pomijane.

    Węzeł referencyjny jest opcjonalny (najwyżej jeden). Bez niego nic nie jest odejmowane
    i nie ma poziomu 2 (prototyp z jednym czujnikiem).
    """
    nodes = list(nodes)
    reference = _reference(nodes)
    series = _group_by_node(measurements, {n.node_id for n in nodes})

    levels: dict[str, AlertLevel] = {}
    for node in nodes:
        if _is_stale(series[node.node_id], config, now):
            levels[node.node_id] = AlertLevel.FAULT

    if reference is not None and levels.get(reference.node_id) is AlertLevel.FAULT:
        # Bez referencji nie da się odjąć zmian wspólnych dla całego terenu
        return {n.node_id: AlertLevel.FAULT for n in nodes}

    ref = _filtered_delta(series[reference.node_id], config) if reference is not None else None
    measuring = [n for n in nodes if not n.is_reference]

    for node in nodes:
        if node.node_id in levels:
            continue
        # Referencja nie alarmuje; bez bazy referencji (za mało pomiarów) nie ma czego odjąć
        if node.is_reference or (reference is not None and ref is None):
            levels[node.node_id] = AlertLevel.NORMAL
            continue
        filtered = _filtered_delta(series[node.node_id], config)
        caution = filtered is not None and _confirmed_toward_sink(filtered, ref, node, config)
        levels[node.node_id] = AlertLevel.CAUTION if caution else AlertLevel.NORMAL

    # Poziom 2: wszystkie węzły pomiarowe (w prototypie node 1 i node 2) na poziomie 1,
    # a referencja spokojna
    if (
        len(measuring) >= 2
        and all(levels[n.node_id] is AlertLevel.CAUTION for n in measuring)
        and ref is not None
        and _is_calm(ref, config)
    ):
        for n in measuring:
            levels[n.node_id] = AlertLevel.WARNING

    return {n.node_id: levels[n.node_id] for n in nodes}


def _reference(nodes: list[NodeConfig]) -> NodeConfig | None:
    ids = [n.node_id for n in nodes]
    if len(set(ids)) != len(ids):
        raise ValueError(f"duplicate node_id in {ids}")
    refs = [n for n in nodes if n.is_reference]
    if len(refs) > 1:
        raise ValueError(f"expected at most one reference node, got {len(refs)}")
    return refs[0] if refs else None


def _group_by_node(
    measurements: Iterable[Mapping[str, Any]], node_ids: set[str]
) -> dict[str, list[Mapping[str, Any]]]:
    grouped: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for m in measurements:
        if m["node_id"] in node_ids:
            grouped[m["node_id"]].append(m)
    for series in grouped.values():
        series.sort(key=lambda m: m["ts"])
    return grouped


def _is_stale(series: list[Mapping[str, Any]], config: AlertConfig, now: int) -> bool:
    if not series:
        return True
    return now - series[-1]["ts"] > config.fault_missed_intervals * config.interval_s


def _filtered_delta(
    series: list[Mapping[str, Any]], config: AlertConfig
) -> _FilteredSeries | None:
    """Kroki 2–3: Δθ = θ − θ₀, mediana krocząca, EWMA. None, gdy za mało pomiarów na bazę."""
    if len(series) < config.baseline_n:
        return None
    axes = []
    for key in ("theta_x", "theta_y"):
        theta = np.array([float(m[key]) for m in series])
        delta = wrap180(theta - angle_baseline(theta, config.baseline_n))
        axes.append(ewma(rolling_median(delta, config.median_window), config.ewma_alpha))
    ts = np.array([int(m["ts"]) for m in series], dtype=np.int64)
    return _FilteredSeries(ts=ts, dx=axes[0], dy=axes[1])


def _confirmed_toward_sink(
    node: _FilteredSeries, ref: _FilteredSeries | None, cfg: NodeConfig, config: AlertConfig
) -> bool:
    """Kroki 4–6 z potwierdzeniem i histerezą.

    Poziom 1 włącza się po `confirm_count` kolejnych pomiarach z przechyłem powyżej progu i trzyma się,
    dopóki przechył ≥ hysteresis_ratio · próg; gaśnie przy pierwszym pomiarze poniżej tej wartości.
    Przechył to składowa w stronę leja (d) albo, gdy alpha_deg is None, cała zmiana (m).
    Bez referencji (ref is None) nic nie jest odejmowane.
    """
    if ref is None:
        dx, dy = node.dx, node.dy
        has_ref = np.ones(node.ts.size, dtype=bool)
    else:
        # Węzły nie mierzą w tych samych chwilach: bierzemy ostatni pomiar referencji z ts ≤ ts węzła
        idx = np.searchsorted(ref.ts, node.ts, side="right") - 1
        has_ref = idx >= 0
        idx = np.clip(idx, 0, None)
        dx = node.dx - ref.dx[idx]
        dy = node.dy - ref.dy[idx]

    if cfg.alpha_deg is None:
        tilt = np.hypot(dx, dy)
        flags = (tilt > config.angle_threshold_deg) & has_ref
    else:
        tilt, m = project_to_sink(dx, dy, cfg.alpha_deg)
        flags = is_toward_sink(tilt, m, config.angle_threshold_deg, config.direction_ratio) & has_ref
    hold = (tilt >= config.hysteresis_ratio * config.angle_threshold_deg) & has_ref

    active = False
    run = 0
    for flag, keep in zip(flags, hold):
        run = run + 1 if flag else 0
        if not active:
            active = run >= config.confirm_count
        elif not keep:
            active = False
    return active


def _is_calm(ref: _FilteredSeries, config: AlertConfig) -> bool:
    """Referencja spokojna: jej własna zmiana (dowolny kierunek) poniżej progu."""
    return float(np.hypot(ref.dx[-1], ref.dy[-1])) < config.angle_threshold_deg
