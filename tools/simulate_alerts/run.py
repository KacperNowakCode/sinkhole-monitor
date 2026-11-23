"""Symulator logiki alarmów: scenariusze → evaluate krok po kroku → sprawdzenie → wyniki.

Uruchomienie z katalogu głównego repo:
    python -m tools.simulate_alerts.run [--scenario NAZWA ...] [--hours 24] [--out KATALOG] [--no-plot]

Kod wyjścia 1, gdy któryś scenariusz nie spełnił oczekiwań.
"""

from __future__ import annotations

import argparse
import csv
import sys
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from backend.alerts import AlertConfig, AlertLevel, evaluate, load_config
from backend.alerts.filters import baseline
from backend.alerts.geometry import project_to_sink

from .scenarios import HOUR_S, NODES, Scenario, build_scenarios

DEFAULT_OUT_DIR = Path(__file__).with_name("output")
SEVERITY = {AlertLevel.NORMAL: 0, AlertLevel.CAUTION: 1, AlertLevel.WARNING: 2}


@dataclass(frozen=True)
class Timeline:
    """Poziomy alarmu po każdym nadejściu pomiarów."""

    scenario: Scenario
    ts: NDArray[np.int64]
    levels: dict[str, list[AlertLevel]]

    @property
    def hours(self) -> NDArray[np.float64]:
        return (self.ts - self.ts[0]) / HOUR_S

    def first_reach(self, node_id: str, level: int) -> float | None:
        """Godzina, w której węzeł pierwszy raz osiągnął co najmniej `level`."""
        for h, lvl in zip(self.hours, self.levels[node_id]):
            if SEVERITY.get(lvl, -1) >= level:
                return float(h)
        return None

    def peak(self, node_id: str) -> int:
        return max((SEVERITY[lvl] for lvl in self.levels[node_id] if lvl in SEVERITY), default=0)


def simulate(scenario: Scenario, config: AlertConfig) -> Timeline:
    """Woła evaluate po każdej chwili, w której przyszedł pomiar, na historii do tej chwili."""
    measurements = sorted(scenario.measurements, key=lambda m: m["ts"])
    all_ts = [m["ts"] for m in measurements]
    steps = sorted(set(all_ts))
    levels: dict[str, list[AlertLevel]] = {n.node_id: [] for n in NODES}
    for now in steps:
        result = evaluate(measurements[: bisect_right(all_ts, now)], NODES, config, now=now)
        for node_id, level in result.items():
            levels[node_id].append(level)
    return Timeline(scenario, np.array(steps, dtype=np.int64), levels)


def check(timeline: Timeline) -> list[str]:
    """Lista niespełnionych oczekiwań; pusta = PASS."""
    exp = timeline.scenario.expectation
    if exp is None:
        return []
    problems: list[str] = []
    for node_id, series in timeline.levels.items():
        peak = timeline.peak(node_id)
        allowed = exp.max_level[node_id]
        if peak > allowed:
            when = timeline.first_reach(node_id, allowed + 1)
            problems.append(f"{node_id}: poziom {peak} (dopuszczalny {allowed}), od {_fmt_h(when)}")
        had_fault = AlertLevel.FAULT in series
        if had_fault and node_id not in exp.fault:
            problems.append(f"{node_id}: nieoczekiwany FAULT")
        if not had_fault and node_id in exp.fault:
            problems.append(f"{node_id}: brak oczekiwanego FAULT")
    for node_id, (level, within_h) in exp.reach.items():
        first = timeline.first_reach(node_id, level)
        if first is None or first > within_h:
            problems.append(
                f"{node_id}: poziom {level} po {_fmt_h(first)}, oczekiwano do {_fmt_h(within_h)}"
            )
    for node_id, level in exp.final.items():
        last = timeline.levels[node_id][-1]
        if last is not level:
            problems.append(f"{node_id}: na końcu {last.name}, oczekiwano {level.name}")
    return problems


def _fmt_h(hours: float | None) -> str:
    if hours is None:
        return "nigdy"
    minutes = round(hours * 60)
    return f"{minutes // 60} h {minutes % 60:02d} min"


def _status(timeline: Timeline, problems: list[str]) -> str:
    if timeline.scenario.expectation is None:
        return "INFO"
    return "FAIL" if problems else "PASS"


def print_summary(results: list[tuple[Timeline, list[str]]]) -> None:
    header = f"{'scenariusz':<20} {'wynik':<6} {'max n1/n2/ref':<14} {'pierwszy poziom 1':<36} pierwszy poziom 2"
    print(header)
    print("-" * (len(header) + 20))
    for timeline, problems in results:
        peaks = "/".join(str(timeline.peak(n.node_id)) for n in NODES)
        if any(AlertLevel.FAULT in timeline.levels[n.node_id] for n in NODES):
            peaks += " F"
        firsts = []
        for level in (1, 2):
            reached = [
                f"{n.node_id} po {_fmt_h(h)}"
                for n in NODES
                if (h := timeline.first_reach(n.node_id, level)) is not None
            ]
            firsts.append(", ".join(reached) or "—")
        print(
            f"{timeline.scenario.name:<20} {_status(timeline, problems):<6} {peaks:<14} "
            f"{firsts[0]:<36} {firsts[1]}"
        )
        for problem in problems:
            print(f"    ! {problem}")
    print()
    for timeline, _ in results:
        print(f"  {timeline.scenario.name:<20} {timeline.scenario.description}")


def write_csv(timeline: Timeline, out_dir: Path) -> Path:
    path = out_dir / f"{timeline.scenario.name}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["ts", "time_utc", "hours", *(n.node_id for n in NODES)])
        for i, (ts, h) in enumerate(zip(timeline.ts, timeline.hours)):
            time_utc = datetime.fromtimestamp(int(ts), timezone.utc).isoformat()
            levels = [timeline.levels[n.node_id][i].value for n in NODES]
            writer.writerow([int(ts), time_utc, f"{h:.3f}", *levels])
    return path


def _raw_toward_sink(
    scenario: Scenario, node_id: str, alpha_deg: float, config: AlertConfig
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """Surowa (niefiltrowana, bez odjęcia referencji) zmiana kąta w stronę leja, do wykresu."""
    series = sorted((m for m in scenario.measurements if m["node_id"] == node_id), key=lambda m: m["ts"])
    ts = np.array([m["ts"] for m in series])
    dx = np.array([m["theta_x"] for m in series])
    dy = np.array([m["theta_y"] for m in series])
    dx -= baseline(dx, config.baseline_n)
    dy -= baseline(dy, config.baseline_n)
    d, _ = project_to_sink(dx, dy, alpha_deg)
    return ts, d


def plot(timeline: Timeline, config: AlertConfig, out_dir: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    scenario = timeline.scenario
    t_start = timeline.ts[0]
    fig, (ax_angle, ax_level) = plt.subplots(2, 1, figsize=(10, 6), sharex=True, height_ratios=[3, 2])

    for node in NODES:
        ts, d = _raw_toward_sink(scenario, node.node_id, node.alpha_deg, config)
        label = f"{node.node_id} (oś X)" if node.is_reference else node.node_id
        ax_angle.plot((ts - t_start) / HOUR_S, d, lw=1, label=label)
    ax_angle.axhline(config.angle_threshold_deg, color="grey", ls="--", lw=1, label="próg")
    ax_angle.set_ylabel("zmiana w stronę leja [°]\n(surowa)")
    ax_angle.legend(loc="upper left", fontsize=8)
    ax_angle.set_title(f"{scenario.name}: {scenario.description}", fontsize=10)

    plot_value = {**SEVERITY, AlertLevel.FAULT: -1}
    for offset, node in zip((-0.06, 0.0, 0.06), NODES):
        values = [plot_value[lvl] + offset for lvl in timeline.levels[node.node_id]]
        ax_level.step(timeline.hours, values, where="post", lw=1.5, label=node.node_id)
    ax_level.set_yticks([-1, 0, 1, 2], ["FAULT", "0", "1", "2"])
    ax_level.set_ylim(-1.4, 2.4)
    ax_level.set_ylabel("poziom alarmu")
    ax_level.set_xlabel("czas od startu [h]")
    ax_level.legend(loc="upper left", fontsize=8)
    for ax in (ax_angle, ax_level):
        ax.grid(alpha=0.3)

    fig.tight_layout()
    path = out_dir / f"{scenario.name}.png"
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--scenario", action="append", help="nazwa scenariusza (domyślnie wszystkie)")
    parser.add_argument("--hours", type=float, default=24.0, help="długość symulacji (domyślnie 24)")
    parser.add_argument("--seed", type=int, default=1, help="ziarno szumu (domyślnie 1)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR, help="katalog na CSV i PNG")
    parser.add_argument("--no-plot", action="store_true", help="bez wykresów (nie wymaga matplotlib)")
    args = parser.parse_args(argv)
    # Konsola Windows domyślnie nie używa UTF-8, a opisy mają polskie znaki
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    config = load_config()
    scenarios = build_scenarios(config, hours=args.hours, seed=args.seed)
    if args.scenario:
        known = {s.name for s in scenarios}
        unknown = set(args.scenario) - known
        if unknown:
            parser.error(f"nieznane scenariusze: {sorted(unknown)}; dostępne: {sorted(known)}")
        scenarios = [s for s in scenarios if s.name in args.scenario]

    args.out.mkdir(parents=True, exist_ok=True)
    results = []
    for scenario in scenarios:
        timeline = simulate(scenario, config)
        results.append((timeline, check(timeline)))
        write_csv(timeline, args.out)
        if not args.no_plot:
            plot(timeline, config, args.out)

    print_summary(results)
    print(f"\nCSV{'' if args.no_plot else ' i PNG'}: {args.out}")
    return 1 if any(_status(t, p) == "FAIL" for t, p in results) else 0


if __name__ == "__main__":
    sys.exit(main())
