"""Sztuczne scenariusze ruchu gruntu dla symulatora logiki alarmów.

Model sygnału węzła (w osiach czujnika):
    θ = nachylenie po montażu + zmiana gruntu + dryf temperaturowy + szum (+ pojedyncze skoki)
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from numpy.typing import NDArray

from backend.alerts import AlertConfig, AlertLevel, NodeConfig

T0 = 1_760_000_000  # start symulacji (unix s)
HOUR_S = 3600

# Prototyp: node 1 i node 2 na linii do leja, referencja daleko; n2 ma oś X obróconą o 30°
NODES = [
    NodeConfig("n1", is_reference=False, alpha_deg=0.0),
    NodeConfig("n2", is_reference=False, alpha_deg=30.0),
    NodeConfig("ref", is_reference=True, alpha_deg=0.0),
]
MOUNT_OFFSET_DEG = {"n1": (1.20, -0.70), "n2": (-0.40, 2.10), "ref": (0.30, 0.15)}

NOISE_STD_DEG = 0.02  # szum po uśrednieniu n_samples próbek
SPIKE_DEG = 3.0

# Dobowy cykl temperatury czujnika: minimum o 18:00, maksimum o 6:00 czasu symulacji
TEMP_MEAN_C = 12.0
TEMP_AMPLITUDE_C = 8.0
# Dryf kąta z temperaturą [°/°C]; rząd wielkości z noty MPU-9250
# (zmiana zera osi X/Y ±1.5 mg/°C ≈ 0.09°/°C). Oś Y dryfuje o połowę słabiej.
TEMP_COEFF_DEG_PER_C = 0.08

_NO_ALARM = {"n1": 0, "n2": 0, "ref": 0}


@dataclass(frozen=True)
class Expectation:
    """Czego oczekujemy od logiki w całym przebiegu scenariusza."""

    max_level: dict[str, int]  # najwyższy dopuszczalny poziom 0–2 per węzeł
    reach: dict[str, tuple[int, float]] = field(default_factory=dict)  # (poziom, najpóźniej po h)
    fault: frozenset[str] = frozenset()  # te węzły muszą przejść przez FAULT, pozostałe nie mogą
    final: dict[str, AlertLevel] = field(default_factory=dict)  # poziom na końcu przebiegu


@dataclass(frozen=True)
class Scenario:
    name: str
    description: str
    measurements: list[dict[str, Any]]
    expectation: Expectation | None  # None: scenariusz poglądowy, bez sprawdzania


class _Builder:
    """Składa serie pomiarów trzech węzłów na zadanej siatce czasu."""

    def __init__(self, hours: float, interval_s: int, seed: int) -> None:
        self.t = np.arange(0, int(hours * HOUR_S), interval_s)
        self.hours = self.t / HOUR_S
        self.rng = np.random.default_rng(seed)
        self.temp = TEMP_MEAN_C + TEMP_AMPLITUDE_C * np.sin(2 * np.pi * self.t / (24 * HOUR_S))
        ids = [n.node_id for n in NODES]
        self.dx: dict[str, NDArray[np.float64]] = {n: np.zeros(self.t.size) for n in ids}
        self.dy: dict[str, NDArray[np.float64]] = {n: np.zeros(self.t.size) for n in ids}
        self.temp_coeff: dict[str, float] = {n: 0.0 for n in ids}
        self.present: dict[str, NDArray[np.bool_]] = {n: np.ones(self.t.size, bool) for n in ids}

    def ramp(self, node: str, start_h: float, rate_deg_h: float, direction_deg: float) -> None:
        """Stały przyrost nachylenia od `start_h`, w kierunku `direction_deg` w osiach węzła."""
        amount = rate_deg_h * np.clip(self.hours - start_h, 0.0, None)
        self.dx[node] += amount * math.cos(math.radians(direction_deg))
        self.dy[node] += amount * math.sin(math.radians(direction_deg))

    def toward_sink(self, node: str, start_h: float, rate_deg_h: float) -> None:
        self.ramp(node, start_h, rate_deg_h, _alpha(node))

    def spikes(self, node: str, count: int) -> None:
        """Pojedyncze skoki ±SPIKE_DEG, rozstawione równo (nigdy dwa obok siebie)."""
        idx = np.linspace(15, self.t.size - 1, count).astype(int)
        signs = self.rng.choice([-1.0, 1.0], size=count)
        self.dx[node][idx] += signs * SPIKE_DEG

    def gap(self, node: str, start_h: float, end_h: float) -> None:
        """Węzeł nic nie nadaje w przedziale [start_h, end_h)."""
        self.present[node] &= ~((self.hours >= start_h) & (self.hours < end_h))

    def measurements(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        temp_delta = self.temp - TEMP_MEAN_C
        for node in NODES:
            nid = node.node_id
            off_x, off_y = MOUNT_OFFSET_DEG[nid]
            k = self.temp_coeff[nid]
            theta_x = off_x + self.dx[nid] + k * temp_delta + self.rng.normal(0, NOISE_STD_DEG, self.t.size)
            theta_y = (
                off_y + self.dy[nid] + 0.5 * k * temp_delta
                + self.rng.normal(0, NOISE_STD_DEG, self.t.size)
            )
            temp_mcp = self.temp + self.rng.normal(0, 0.1, self.t.size)
            for i in np.flatnonzero(self.present[nid]):
                records.append(
                    {
                        "node_id": nid,
                        "ts": T0 + int(self.t[i]),
                        "theta_x": round(float(theta_x[i]), 3),  # rozdzielczość pakietu: 0.001°
                        "theta_y": round(float(theta_y[i]), 3),
                        "temp_mcp": round(float(temp_mcp[i]), 2),
                        "temp_mpu": None,
                        "n_samples": 64,
                    }
                )
        return records


def _alpha(node_id: str) -> float:
    return next(n.alpha_deg for n in NODES if n.node_id == node_id)


def build_scenarios(config: AlertConfig, hours: float = 24.0, seed: int = 1) -> list[Scenario]:
    """Wszystkie scenariusze; oczekiwane czasy reakcji zakładają hours ≥ 12."""

    def builder() -> _Builder:
        return _Builder(hours, config.interval_s, seed)

    scenarios: list[Scenario] = []

    b = builder()
    scenarios.append(
        Scenario("calm", "Spokój: tylko szum czujników", b.measurements(), Expectation(_NO_ALARM))
    )

    b = builder()
    b.toward_sink("n1", start_h=2, rate_deg_h=0.1)
    scenarios.append(
        Scenario(
            "slow-tilt",
            "n1 przechyla się ku lejowi 0.1°/h od 2 h (próg 0.5° przekroczony po 7 h)",
            b.measurements(),
            # 1.5 h zapasu na opóźnienie filtrów i potwierdzenie 3 pomiarami
            Expectation({"n1": 1, "n2": 0, "ref": 0}, reach={"n1": (1, 8.5)}),
        )
    )

    b = builder()
    b.toward_sink("n1", start_h=2, rate_deg_h=0.1)
    b.toward_sink("n2", start_h=2, rate_deg_h=0.06)
    scenarios.append(
        Scenario(
            "both-tilt",
            "n1 (0.1°/h) i n2 (0.06°/h) ku lejowi od 2 h; n2 przekracza próg po ok. 10.3 h",
            b.measurements(),
            Expectation(
                {"n1": 2, "n2": 2, "ref": 0}, reach={"n1": (2, 12.0), "n2": (2, 12.0)}
            ),
        )
    )

    # Histereza: przechył do 0.8° (6 h), potem cofanie 0.1°/h i zatrzymanie na 0.4° albo 0.2°
    b = builder()
    b.toward_sink("n1", start_h=2, rate_deg_h=0.2)
    b.toward_sink("n1", start_h=6, rate_deg_h=-0.3)
    b.toward_sink("n1", start_h=10, rate_deg_h=0.1)
    scenarios.append(
        Scenario(
            "hover",
            "n1 ku lejowi do 0.8°, potem cofa się i zostaje na 0.4° (między 70% progu a progiem)",
            b.measurements(),
            Expectation({"n1": 1, "n2": 0, "ref": 0}, reach={"n1": (1, 5.5)},
                        final={"n1": AlertLevel.CAUTION}),
        )
    )

    b = builder()
    b.toward_sink("n1", start_h=2, rate_deg_h=0.2)
    b.toward_sink("n1", start_h=6, rate_deg_h=-0.3)
    b.toward_sink("n1", start_h=12, rate_deg_h=0.1)
    scenarios.append(
        Scenario(
            "recover",
            "n1 ku lejowi do 0.8°, potem cofa się do 0.2° (poniżej 70% progu)",
            b.measurements(),
            Expectation({"n1": 1, "n2": 0, "ref": 0}, reach={"n1": (1, 5.5)},
                        final={"n1": AlertLevel.NORMAL}),
        )
    )

    b = builder()
    for nid in ("n1", "n2", "ref"):
        b.ramp(nid, start_h=2, rate_deg_h=0.1, direction_deg=0.0)
    scenarios.append(
        Scenario(
            "common-tilt",
            "Wszystkie węzły z referencją zmieniają się tak samo w osiach czujnika, 0.1°/h",
            b.measurements(),
            Expectation(_NO_ALARM),
        )
    )

    b = builder()
    b.ramp("n1", start_h=2, rate_deg_h=0.15, direction_deg=_alpha("n1") + 90)
    scenarios.append(
        Scenario(
            "sideways",
            "n1 przechyla się prostopadle do kierunku leja, 0.15°/h",
            b.measurements(),
            Expectation(_NO_ALARM),
        )
    )

    b = builder()
    b.ramp("n1", start_h=2, rate_deg_h=0.15, direction_deg=_alpha("n1") + 60)
    scenarios.append(
        Scenario(
            "diagonal",
            "n1 przechyla się 60° od kierunku leja, 0.15°/h: d przekracza próg, ale d/m = 0.5",
            b.measurements(),
            Expectation(_NO_ALARM),
        )
    )

    b = builder()
    for nid in ("n1", "n2", "ref"):
        b.spikes(nid, count=8)
    scenarios.append(
        Scenario(
            "spikes",
            f"Pojedyncze skoki ±{SPIKE_DEG:g}° na wszystkich węzłach (8 na węzeł)",
            b.measurements(),
            Expectation(_NO_ALARM),
        )
    )

    b = builder()
    b.gap("n2", start_h=6, end_h=7)
    scenarios.append(
        Scenario(
            "dropout",
            "n2 nie nadaje między 6 h a 7 h",
            b.measurements(),
            Expectation(_NO_ALARM, fault=frozenset({"n2"}), final={"n2": AlertLevel.NORMAL}),
        )
    )

    b = builder()
    b.temp_coeff.update(dict.fromkeys(b.temp_coeff, TEMP_COEFF_DEG_PER_C))
    scenarios.append(
        Scenario(
            "temperature",
            f"Dobowy cykl ±{TEMP_AMPLITUDE_C:g} °C, ten sam dryf {TEMP_COEFF_DEG_PER_C}°/°C na każdym węźle",
            b.measurements(),
            Expectation(_NO_ALARM),
        )
    )

    b = builder()
    # Rozrzut z noty (±1.5 mg/°C) pozwala na różnicę między egzemplarzami do ok. 0.17°/°C
    b.temp_coeff.update(dict.fromkeys(b.temp_coeff, TEMP_COEFF_DEG_PER_C))
    b.temp_coeff["n1"] = 0.20
    scenarios.append(
        Scenario(
            "temperature-uneven",
            "Jak 'temperature', ale n1 dryfuje mocniej (0.20°/°C); "
            "pokazuje skutek braku kompensacji temperatury",
            b.measurements(),
            None,
        )
    )

    return scenarios
