#!/usr/bin/env python3
"""Prosty model poszerzania się istniejącego leja zapadliskowego (symulator do testów).

Model analityczny skarpy, nie MES/DEM:
  * lej po zapadnięciu ma ściany niemal pionowe: krawędź w odległości R0 od środka, głębokość h,
  * stateczny kąt ściany zależy od nawodnienia gruntu w (0..1):
        tan(β) = tan(φ) · (1 − 0.5·w)
    (sucho β = φ ≈ 30°, pełne nawodnienie β ≈ 16°),
  * krawędź dąży do położenia równowagi e* = R0 + h / tan(β), więc zasięg cofania
    L = h / tan(β) wynosi ≈ 1.7h na sucho i ≈ 3.5h na mokro,
  * krawędź cofa się skokowo (obrywy bloków 0.15–0.4h). Przed obrywem grunt pełznie:
    „naprężenie” H rośnie od 0 do 1, a przy H = 1 odpada blok. Tempo narastania H rośnie
    z nawodnieniem i z deficytem (odległością krawędzi od e*),
  * nachylenie pala zależy od odległości d od aktualnej krawędzi (profil typu Budryka–Knothego):
        θ(d) = θ_max · exp(−π (d / R)²),   R = h,
    plus pełzanie przed obrywem (zwiastun widoczny w danych). Gdy krawędź dojdzie do pala, pal pada,
  * lej jest symetryczny tylko w przybliżeniu: 4 kierunki (2 prostopadłe przekroje N–S i E–W),
    każdy z nieco innym kątem tarcia i własną losowością obrywów.

Węzeł jest symulowany zgodnie z docs/data-format.md: theta_x/theta_y w osiach płytki
(offset po wbiciu pala, obrót osi alpha_deg, dryf termiczny, szum, obcięcie do zakresu i16),
temp_mcp/temp_mpu, seq, battery_mv (z wymianą koszyka), gubienie pakietów; czas nadaje RPi.

Wyniki (domyślnie sim/results/):
  data_*.csv            rekordy pomiarów jak na RPi (wejście evaluate() z backend/alerts)
  nodes_*.csv           konfiguracja węzłów (node_id, radio_id, is_reference, alpha_deg)
  truth_*.csv           to, czego czujnik nie wie: prawdziwe nachylenie, odległość od krawędzi,
                        nasycenie, opad, obrywy, upadek pala (do oceny logiki alarmów)
  cross_sections_*.png, time_series_*.png, opcjonalnie animation_*.gif

Domyślnie dane są dla prototypu (n1 = P1, n2 = P2, ref = REF w kierunku N);
--all-nodes daje 16 węzłów (4 kierunki). Uruchamiać z katalogu głównego repozytorium:
  python sim/sinkhole_model.py                          # wariant A, scenariusz rain
  python sim/sinkhole_model.py --scenario dry
  python sim/sinkhole_model.py --variant B --scenario deepening --gif
  python sim/sinkhole_model.py --depth 4 --r0 3 --phi 32 --days 45
  python sim/sinkhole_model.py --placement              # tylko odległości pali
  python sim/replay_alerts.py sim/results/data_A_rain.csv   # dane przez evaluate()
"""

from __future__ import annotations

import argparse
import csv
import math
import os
from dataclasses import dataclass, field
from typing import Any

import matplotlib
import numpy as np
from numpy.typing import NDArray

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# ---------------------------------------------------------------------------
# Parametry
# ---------------------------------------------------------------------------

# h = głębokość leja [m], r0 = promień krawędzi na starcie [m] (raporty PIG-PIB)
VARIANTS: dict[str, dict[str, Any]] = {
    "A": {"depth": 3.0, "r0": 3.0, "desc": "typowy nowy lej, h ≈ 3 m, średnica ≈ 6 m"},
    "B": {"depth": 10.0, "r0": 15.0, "desc": "duży lej, h ≈ 10 m, średnica ≈ 30 m (zapadlisko nr 1993)"},
}
SCENARIOS = ("dry", "rain", "deepening")
DIRECTIONS = ("N", "E", "S", "W")  # N–S i E–W = dwa prostopadłe przekroje

STEP_MIN = 5                 # interwał węzła [min] (interval_s: 300 w config.yaml)
THETA_MAX_DEG = 6.0          # maks. trwałe nachylenie gruntu tuż przy krawędzi
THETA_CREEP_DEG = 1.5        # dodatkowe nachylenie od pełzania tuż przed obrywem
FALLEN_TILT_DEG = 35.0       # pal „leży” po dojściu krawędzi
ANGLE_NOISE_DEG = 0.05       # szum odczytu kąta po uśrednieniu
SATURATION_MM = 40.0         # tyle mm opadu nasyca grunt (w = 1)
DRYING_TAU_H = 5 * 24        # stała czasowa schnięcia [h]
K_DRY = 0.003                # tempo narastania H przy suchym gruncie [1/h]
K_WET = 0.25                 # dodatkowe tempo przy pełnym nasyceniu [1/h]
CAPACITY_MAH = 5900          # koszyk 2×18650 równolegle
MEAN_CURRENT_MA = 15.0       # średni pobór (LoPy 1.0 w deep sleep ≈ 15 mA)
SWAP_THRESHOLD_V = 3.65      # próg „wymień koszyk”

START_TS = 1_793_491_200     # 2026-11-01 00:00 UTC
I16_MAX_DEG = 32.767         # zakres theta w pakiecie LoRa (i16, 0.001°)

# Prototyp: 3 węzły na jednej linii (kierunek N), nazwy jak w backend/alerts
PROTOTYPE_IDS = {("N", "P1"): "n1", ("N", "P2"): "n2", ("N", "REF"): "ref"}

PILE_COLORS = {"P1": "#d62728", "P2": "#ff7f0e", "P3": "#2ca02c", "REF": "#7f7f7f"}


def pile_distances(depth: float) -> dict[str, float]:
    """Odległości pali od krawędzi: P1 0.5–1h (min. 2 m), P2 1.7h, P3 3.5h, REF 5–7h."""
    return {
        "P1": max(2.0, 0.75 * depth),
        "P2": 1.7 * depth,
        "P3": 3.5 * depth,
        "REF": 6.0 * depth,
    }


def stable_angle(phi_deg: float, saturation: float) -> float:
    """Stateczny kąt ściany β [°] przy nasyceniu `saturation` (0..1)."""
    return math.degrees(math.atan(math.tan(math.radians(phi_deg)) * (1.0 - 0.5 * saturation)))


def retreat_reach(depth: float, phi_deg: float, saturation: float) -> float:
    """Zasięg cofania krawędzi L = h / tan(β) [m]."""
    return depth / math.tan(math.radians(stable_angle(phi_deg, saturation)))


# ---------------------------------------------------------------------------
# Scenariusze: opad [mm/h] i głębokość h(t)
# ---------------------------------------------------------------------------

def rainfall(scenario: str, t_h: NDArray[np.float64], rng: np.random.Generator) -> NDArray[np.float64]:
    """Opad [mm/h] w każdej chwili `t_h` (godziny od startu)."""
    rain = np.zeros_like(t_h)
    if scenario == "dry":
        return rain
    # dwa epizody deszczu: dzień 8 (25 mm / 12 h) i dzień 18 (45 mm / 24 h) + drobne mżawki
    for start_h, duration_h, total_mm in [(8 * 24, 12, 25.0), (18 * 24, 24, 45.0)]:
        mask = (t_h >= start_h) & (t_h < start_h + duration_h)
        rain[mask] = total_mm / duration_h
    drizzle = rng.random(len(t_h)) < 0.004
    rain[drizzle] += rng.uniform(0.2, 1.0, drizzle.sum())
    return rain


def crater_depth(scenario: str, t_h: NDArray[np.float64], depth0: float) -> NDArray[np.float64]:
    """h(t): w scenariuszu `deepening` środek leja obniża się o 50 % między 10. a 15. dniem."""
    if scenario != "deepening":
        return np.full_like(t_h, depth0)
    frac = np.clip((t_h - 10 * 24) / (5 * 24), 0, 1)
    return depth0 * (1 + 0.5 * frac)


# ---------------------------------------------------------------------------
# Symulacja leja
# ---------------------------------------------------------------------------

@dataclass
class DirectionResult:
    """Przebieg w jednym kierunku (N/E/S/W)."""

    phi_deg: float
    edge: NDArray[np.float64]           # odległość krawędzi od środka [m]
    edge_eq: NDArray[np.float64]        # położenie równowagi e* [m]
    strain: NDArray[np.float64]         # „naprężenie” H przed obrywem (0..1)
    collapse: NDArray[np.bool_]         # obryw w danym kroku
    tilt: dict[str, NDArray[np.float64]]  # prawdziwe nachylenie pali ku lejowi [°]
    fallen: dict[str, bool]


@dataclass
class SimResult:
    """Wynik symulacji leja (bez modelu czujnika)."""

    depth0: float
    r0: float
    phi_deg: float
    t_h: NDArray[np.float64]
    rain: NDArray[np.float64]
    saturation: NDArray[np.float64]
    depth: NDArray[np.float64]
    temp: NDArray[np.float64]
    piles: dict[str, float]
    directions: dict[str, DirectionResult] = field(default_factory=dict)


def simulate(depth0: float, r0: float, phi_deg: float, days: float, scenario: str, seed: int) -> SimResult:
    """Symuluje cofanie krawędzi i nachylenie pali w 4 kierunkach."""
    rng = np.random.default_rng(seed)
    n = int(days * 24 * 60 / STEP_MIN)
    dt_h = STEP_MIN / 60.0
    t_h = np.arange(n) * dt_h

    rain = rainfall(scenario, t_h, rng)
    depth = crater_depth(scenario, t_h, depth0)

    # nasycenie gruntu: prosty zbiornik (deszcz nasyca, grunt schnie wykładniczo)
    sat = np.zeros(n)
    for i in range(1, n):
        sat[i] = sat[i - 1] + rain[i] * dt_h / SATURATION_MM - sat[i - 1] * dt_h / DRYING_TAU_H
        sat[i] = min(max(sat[i], 0.0), 1.0)

    # temperatura: dobowa sinusoida jesienna + wolne wahania
    temp = 8 + 5 * np.sin(2 * np.pi * (t_h - 9) / 24) + np.cumsum(rng.normal(0, 0.05, n))
    temp = temp - (temp.mean() - 8)

    piles = pile_distances(depth0)
    result = SimResult(depth0, r0, phi_deg, t_h, rain, sat, depth, temp, piles)

    for direction in DIRECTIONS:
        phi_k = phi_deg + rng.uniform(-2, 2)   # niejednorodność gruntu
        e = r0                                 # aktualna krawędź [m]
        h_strain = 0.0
        edge, edge_eq, strain = np.zeros(n), np.zeros(n), np.zeros(n)
        collapse = np.zeros(n, dtype=bool)
        permanent = {p: 0.0 for p in piles}
        tilt = {p: np.zeros(n) for p in piles}
        fallen = {p: False for p in piles}

        for i in range(n):
            e_star = r0 + retreat_reach(depth[i], phi_k, sat[i])
            deficit = max(0.0, e_star - e)
            if deficit > 0.05:
                h_strain += (K_DRY + K_WET * sat[i]) * (deficit / depth[i]) * dt_h * rng.uniform(0.5, 1.5)
            if h_strain >= 1.0:
                e += min(deficit, rng.uniform(0.15, 0.4) * depth0)
                h_strain = 0.0
                collapse[i] = True
            edge[i], edge_eq[i], strain[i] = e, e_star, h_strain

            influence = depth[i]  # promień strefy wpływu
            for p, dist in piles.items():
                d = (r0 + dist) - e  # odległość pala od aktualnej krawędzi
                if fallen[p] or d <= 0.2:
                    fallen[p] = True
                    tilt[p][i] = FALLEN_TILT_DEG
                    continue
                f = math.exp(-math.pi * (d / influence) ** 2)
                permanent[p] = max(permanent[p], THETA_MAX_DEG * f)
                tilt[p][i] = permanent[p] + THETA_CREEP_DEG * h_strain * f

        result.directions[direction] = DirectionResult(phi_k, edge, edge_eq, strain, collapse, tilt, fallen)
    return result


# ---------------------------------------------------------------------------
# Model węzła: rekordy w formacie z docs/data-format.md
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SimNode:
    """Węzeł symulowany: konfiguracja widoczna dla RPi + ukryte parametry montażu."""

    node_id: str
    radio_id: int
    is_reference: bool
    alpha_deg: float          # kąt od osi X płytki do kierunku ku lejowi
    direction: str
    pile: str
    dist_from_edge_m: float
    mount_deg: tuple[float, float]   # nachylenie po wbiciu pala (θx, θy)
    drift_deg_per_c: tuple[float, float]  # dryf termiczny osi

    def config_row(self) -> dict[str, Any]:
        """Wiersz do nodes_*.csv (bez parametrów ukrytych)."""
        return {
            "node_id": self.node_id, "radio_id": self.radio_id, "is_reference": self.is_reference,
            "alpha_deg": self.alpha_deg, "direction": self.direction, "pile": self.pile,
            "dist_from_edge_m": round(self.dist_from_edge_m, 2),
        }


def build_nodes(sim: SimResult, all_nodes: bool, rng: np.random.Generator) -> list[SimNode]:
    """Tworzy węzły: prototyp (n1, n2, ref) albo wszystkie 16 pali."""
    nodes: list[SimNode] = []
    for direction in DIRECTIONS:
        for pile, dist in sim.piles.items():
            if all_nodes:
                node_id = f"{direction}-{pile}"
            elif (direction, pile) in PROTOTYPE_IDS:
                node_id = PROTOTYPE_IDS[(direction, pile)]
            else:
                continue
            nodes.append(SimNode(
                node_id=node_id,
                radio_id=len(nodes) + 1,
                is_reference=(pile == "REF"),
                alpha_deg=float(rng.choice(np.arange(0, 360, 15))),  # płytka zamontowana „jak wyszło”
                direction=direction,
                pile=pile,
                dist_from_edge_m=dist,
                mount_deg=(rng.uniform(-2, 2), rng.uniform(-2, 2)),
                drift_deg_per_c=(rng.uniform(0.005, 0.015), rng.uniform(0.005, 0.015)),
            ))
    return nodes


def simulate_sensors(
    sim: SimResult, nodes: list[SimNode], seed: int, loss: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Model czujnika i węzła. Zwraca (records, truth) dla tych samych chwil.

    records: rekordy jak na RPi (docs/data-format.md) + seq, battery_mv, vib_rms_g;
    truth: prawdziwe wartości do oceny logiki alarmów.
    """
    rng = np.random.default_rng(seed + 1)
    n = len(sim.t_h)
    dt_h = STEP_MIN / 60.0
    disturbance = rng.random(n) < 0.02   # wiatr, ruch drogowy: drgania są zawsze

    records: list[dict[str, Any]] = []
    truth: list[dict[str, Any]] = []
    for node in nodes:
        res = sim.directions[node.direction]
        alpha = math.radians(node.alpha_deg)
        mount_x, mount_y = node.mount_deg
        drift_x, drift_y = node.drift_deg_per_c
        side = rng.normal(0, 0.03)          # pal pochyla się też trochę w bok
        offset_s = int(rng.integers(0, 60))  # węzły nie nadają w tej samej sekundzie
        used_mah = rng.uniform(0, 0.3) * CAPACITY_MAH
        for i in range(n):
            used_mah += MEAN_CURRENT_MA * dt_h
            battery_v = 4.15 - 0.65 * used_mah / CAPACITY_MAH
            if battery_v < SWAP_THRESHOLD_V:
                used_mah = 0.0               # wymiana koszyka
            if rng.random() < loss:
                continue                     # pakiet zgubiony w eterze

            tilt = res.tilt[node.pile][i]    # nachylenie ku lejowi (prawda)
            tilt_side = side * tilt
            dist = (sim.r0 + node.dist_from_edge_m) - res.edge[i]
            dtemp = sim.temp[i] - 20
            # obrót z układu (ku lejowi, w bok) do osi płytki
            theta_x = (mount_x + tilt * math.cos(alpha) - tilt_side * math.sin(alpha)
                       + drift_x * dtemp + rng.normal(0, ANGLE_NOISE_DEG))
            theta_y = (mount_y + tilt * math.sin(alpha) + tilt_side * math.cos(alpha)
                       + drift_y * dtemp + rng.normal(0, ANGLE_NOISE_DEG))
            vib = abs(rng.normal(0.003, 0.001))
            if disturbance[i]:
                vib += rng.uniform(0.01, 0.05)
            if res.collapse[i]:
                vib += 0.3 * math.exp(-max(dist, 0) / sim.depth0)
            ts = START_TS + int(round(sim.t_h[i] * 3600)) + offset_s

            records.append({
                "node_id": node.node_id,
                "ts": ts,
                "theta_x": round(float(np.clip(theta_x, -I16_MAX_DEG, I16_MAX_DEG)), 3),
                "theta_y": round(float(np.clip(theta_y, -I16_MAX_DEG, I16_MAX_DEG)), 3),
                "temp_mcp": round(sim.temp[i] + rng.normal(0, 0.05), 2),
                "temp_mpu": round(sim.temp[i] + 1.5 + rng.normal(0, 0.2), 2),  # MPU grzeje się sam
                "n_samples": 64,
                "seq": i % 65536,
                "battery_mv": int(round(battery_v * 1000 + rng.normal(0, 5))),
                "vib_rms_g": round(vib, 4),  # poza pakietem v1 (piezo/INT w przyszłości)
            })
            truth.append({
                "node_id": node.node_id,
                "ts": ts,
                "true_tilt_deg": round(tilt, 3),
                "true_dist_to_edge_m": round(dist, 2),
                "true_saturation": round(sim.saturation[i], 3),
                "rain_mm_h": round(sim.rain[i], 2),
                "true_collapse": int(res.collapse[i]),
                "true_pile_fallen": int(tilt >= FALLEN_TILT_DEG),
            })
    return records, truth


def write_csv(path: str, rows: list[dict[str, Any]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


# ---------------------------------------------------------------------------
# Wykresy
# ---------------------------------------------------------------------------

def ground_profile(r0: float, depth: float, edge: float) -> tuple[list[float], list[float]]:
    """Połowa przekroju dla x ≥ 0: dno do r0, ściana od (r0, −h) do krawędzi (edge, 0), dalej teren."""
    return [0, r0, edge, edge + 100], [-depth, -depth, 0, 0]


def draw_pile(ax: plt.Axes, sim: SimResult, res: DirectionResult, pile: str, sign: int, i: int,
              x_max: float) -> None:
    """Pal stojący (pochylony w stronę leja) albo upadły, leżący na zboczu jako X."""
    r = sim.r0 + sim.piles[pile]
    if res.tilt[pile][i] >= FALLEN_TILT_DEG:
        e, h = res.edge[i], sim.depth[i]
        z = -h * (e - r) / (e - sim.r0) if e > sim.r0 else -h
        ax.plot(sign * r, z, "x", color=PILE_COLORS[pile], ms=9, mew=2.5)
        return
    angle = math.radians(res.tilt[pile][i]) * (-sign)
    length = 0.08 * x_max
    ax.plot([sign * r, sign * r + length * math.sin(angle)], [0, length * math.cos(angle)],
            color=PILE_COLORS[pile], lw=3)


def plot_cross_sections(sim: SimResult, path: str, i_end: int | None = None) -> None:
    """Przekroje N–S i E–W: stan początkowy, końcowy, zasięgi sucho/mokro, pale."""
    i_end = len(sim.t_h) - 1 if i_end is None else i_end
    x_max = sim.r0 + sim.piles["REF"] * 1.1
    fig, axes = plt.subplots(2, 1, figsize=(11, 7), sharex=True)
    for ax, (left, right) in zip(axes, [("W", "E"), ("S", "N")]):
        for direction, sign in [(left, -1), (right, 1)]:
            res = sim.directions[direction]
            for idx, style, label in [(0, ":", "start"), (i_end, "-", "teraz")]:
                xs, zs = ground_profile(sim.r0, sim.depth[idx], res.edge[idx])
                ax.plot([sign * x for x in xs], zs, style, color="saddlebrown", lw=2,
                        label=label if sign == 1 else None)
            for sat, color, label in [(0, "tab:blue", "zasięg sucho (≈1,7h)"),
                                      (1, "navy", "zasięg mokro (≈3,5h)")]:
                x_eq = sim.r0 + retreat_reach(sim.depth0, res.phi_deg, sat)
                ax.axvline(sign * x_eq, color=color, ls="--", lw=0.8, label=label if sign == 1 else None)
            for pile, dist in sim.piles.items():
                draw_pile(ax, sim, res, pile, sign, i_end, x_max)
                if res.tilt[pile][i_end] < FALLEN_TILT_DEG:
                    ax.text(sign * (sim.r0 + dist), -0.12 * sim.depth0, f"{direction}-{pile}",
                            ha="center", va="top", fontsize=7, color=PILE_COLORS[pile])
        ax.set_title(f"Przekrój {left}–{right}")
        ax.set_ylabel("z [m]")
        ax.set_xlim(-x_max, x_max)
        ax.set_ylim(-sim.depth0 * 1.7, 0.15 * x_max)
        ax.grid(alpha=0.3)
    axes[0].legend(loc="upper left", fontsize=8, ncol=2)
    axes[1].set_xlabel("odległość od środka leja [m]")
    days = sim.t_h[i_end] / 24
    fig.suptitle(f"Lej h={sim.depth0:g} m, R0={sim.r0:g} m, φ={sim.phi_deg:g}° — stan po {days:.1f} dniach")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def plot_time_series(sim: SimResult, path: str, direction: str = "N") -> None:
    """Przebiegi prawdziwe (bez szumu czujnika): opad, krawędź, nachylenie pali, obrywy."""
    t_d = sim.t_h / 24
    res = sim.directions[direction]
    fig, ax = plt.subplots(3, 1, figsize=(11, 8.5), sharex=True)

    ax[0].bar(t_d, sim.rain, width=STEP_MIN / 1440, color="tab:blue")
    ax[0].set_ylabel("opad [mm/h]")
    ax_sat = ax[0].twinx()
    ax_sat.plot(t_d, sim.saturation, color="navy")
    ax_sat.set_ylabel("nasycenie w")
    ax_sat.set_ylim(0, 1)
    ax[0].set_title("Opad i nasycenie gruntu")

    for name, r in sim.directions.items():
        ax[1].plot(t_d, r.edge - sim.r0, label=name)
    for pile, dist in sim.piles.items():
        if pile != "REF":
            ax[1].axhline(dist, color=PILE_COLORS[pile], ls=":", lw=1)
            ax[1].text(t_d[-1], dist, f" {pile}", color=PILE_COLORS[pile], va="center", fontsize=8)
    ax[1].set_ylabel("cofnięcie krawędzi [m]")
    ax[1].set_title("Cofanie krawędzi (skoki = obrywy, kropkowane = położenie pali)")
    ax[1].legend(ncol=4, fontsize=8, loc="upper left")

    for pile in sim.piles:
        ax[2].plot(t_d, res.tilt[pile], color=PILE_COLORS[pile], lw=1.5, label=pile)
    for t in t_d[res.collapse]:
        ax[2].axvline(t, color="red", alpha=0.2)
    ax[2].set_ylabel("nachylenie ku lejowi [°]")
    ax[2].set_ylim(-0.5, THETA_MAX_DEG + THETA_CREEP_DEG + 2)
    ax[2].set_xlabel("czas [dni]")
    ax[2].set_title(f"Nachylenie pali w kierunku {direction} (czerwone linie = obrywy, poza skalą = pal upadł)")
    ax[2].legend(ncol=4, fontsize=8)
    for a in ax:
        a.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def animate(sim: SimResult, path: str, frames: int = 60) -> None:
    """Animacja przekroju S–N w czasie (GIF)."""
    from matplotlib.animation import FuncAnimation, PillowWriter

    x_max = sim.r0 + sim.piles["REF"] * 1.1
    idx = np.linspace(0, len(sim.t_h) - 1, frames).astype(int)
    fig, ax = plt.subplots(figsize=(9, 4))

    def frame(j: int) -> None:
        i = idx[j]
        ax.clear()
        for direction, sign in [("S", -1), ("N", 1)]:
            res = sim.directions[direction]
            xs, zs = ground_profile(sim.r0, sim.depth[i], res.edge[i])
            ax.fill_between([sign * x for x in xs], zs, -sim.depth0 * 1.7, color="tan")
            ax.plot([sign * x for x in xs], zs, color="saddlebrown", lw=2)
            for pile in sim.piles:
                draw_pile(ax, sim, res, pile, sign, i, x_max)
        ax.set_xlim(-x_max, x_max)
        ax.set_ylim(-sim.depth0 * 1.7, 0.15 * x_max)
        ax.set_title(f"Przekrój S–N, dzień {sim.t_h[i] / 24:.1f}, nasycenie {sim.saturation[i]:.2f}")
        ax.set_xlabel("[m]")

    FuncAnimation(fig, frame, frames=frames).save(path, writer=PillowWriter(fps=8))
    plt.close(fig)


# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="Prosty model poszerzania leja zapadliskowego")
    ap.add_argument("--variant", choices=VARIANTS.keys(), default="A", help="wariant leja z raportów PIG-PIB")
    ap.add_argument("--depth", type=float, help="głębokość leja h [m] (nadpisuje wariant)")
    ap.add_argument("--r0", type=float, help="promień krawędzi na starcie [m] (nadpisuje wariant)")
    ap.add_argument("--phi", type=float, default=30.0, help="kąt tarcia wewnętrznego / usypu [°]")
    ap.add_argument("--scenario", choices=SCENARIOS, default="rain")
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--loss", type=float, default=0.02, help="odsetek zgubionych pakietów")
    ap.add_argument("--all-nodes", action="store_true",
                    help="16 węzłów (4 kierunki × P1–P3, REF) zamiast prototypu n1/n2/ref")
    ap.add_argument("--out", default="sim/results")
    ap.add_argument("--gif", action="store_true", help="zapisz animację przekroju")
    ap.add_argument("--placement", action="store_true", help="tylko wypisz odległości pali")
    args = ap.parse_args()

    depth = args.depth or VARIANTS[args.variant]["depth"]
    r0 = args.r0 or VARIANTS[args.variant]["r0"]

    print(f"Lej: h = {depth:g} m, R0 = {r0:g} m, φ = {args.phi:g}°")
    for sat, label in [(0, "sucho"), (1, "mokro")]:
        beta = stable_angle(args.phi, sat)
        print(f"  zasięg cofania {label:5s} L = h/tan({beta:.0f}°) = {retreat_reach(depth, args.phi, sat):.1f} m")
    print("  pale (odległość od krawędzi):",
          ", ".join(f"{p} {d:.1f} m" for p, d in pile_distances(depth).items()))
    if args.placement:
        return

    os.makedirs(args.out, exist_ok=True)
    tag = f"{args.variant if not args.depth else f'h{depth:g}'}_{args.scenario}"
    sim = simulate(depth, r0, args.phi, args.days, args.scenario, args.seed)
    nodes = build_nodes(sim, args.all_nodes, np.random.default_rng(args.seed + 7))
    records, truth = simulate_sensors(sim, nodes, args.seed, args.loss)

    write_csv(os.path.join(args.out, f"data_{tag}.csv"), records)
    write_csv(os.path.join(args.out, f"truth_{tag}.csv"), truth)
    write_csv(os.path.join(args.out, f"nodes_{tag}.csv"), [n.config_row() for n in nodes])
    plot_cross_sections(sim, os.path.join(args.out, f"cross_sections_{tag}.png"))
    plot_time_series(sim, os.path.join(args.out, f"time_series_{tag}.png"))
    if args.gif:
        animate(sim, os.path.join(args.out, f"animation_{tag}.gif"))

    print(f"\nScenariusz '{args.scenario}', {args.days:g} dni:")
    for name, res in sim.directions.items():
        fallen = [p for p, f in res.fallen.items() if f]
        print(f"  {name}: obrywów {res.collapse.sum():2d}, cofnięcie krawędzi "
              f"{res.edge[-1] - r0:5.2f} m, upadłe pale: {', '.join(fallen) or '-'}")
    print(f"\nZapisano do '{args.out}/': data_{tag}.csv ({len(records)} rekordów), "
          f"truth_{tag}.csv, nodes_{tag}.csv, wykresy")


if __name__ == "__main__":
    main()
