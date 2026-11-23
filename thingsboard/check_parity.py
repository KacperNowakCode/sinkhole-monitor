"""Porównanie skryptów TBEL z logiką w Pythonie (backend.alerts), bez zmian w ThingsBoard.

Prototyp ma jeden czujnik (n1): bez węzła referencyjnego, alarm przy przechyle w dowolnym kierunku.

1. Normalizacja (baseline.tbel): baza θ₀ ma się pojawić dokładnie po baseline_n pomiarach, mieć
   wartość jak angle_baseline w Pythonie, nie zmieniać się później i liczyć się od nowa po zmianie
   baseline_since.
2. Poziomy (site_level.tbel): dla danych n1 ze scenariuszy symulatora buduje w kolejnych chwilach
   argumenty pola obliczeniowego i porównuje poziom z backend.alerts.evaluate.

Skrypty wykonuje serwer przez /api/calculatedField/testScript, który niczego nie tworzy ani nie zapisuje.

Uruchomienie z katalogu głównego repo:
    THINGSBOARD_URL=https://eu.thingsboard.cloud THINGSBOARD_API_KEY=... \\
        python -m thingsboard.check_parity [--scenario NAZWA ...] [--hours 14] [--stride 3]

Kod wyjścia 1, gdy cokolwiek się różni.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from backend.alerts import AlertConfig, AlertLevel, NodeConfig, evaluate, load_config
from backend.alerts.filters import angle_baseline
from tools.simulate_alerts.scenarios import Scenario, build_scenarios

from .tbclient import TbError, ThingsBoard

TB_DIR = Path(__file__).parent
ROLLING_LIMIT = 288  # tyle samo w konfiguracji pól obliczeniowych (configure.py)
SENSOR = NodeConfig("n1", is_reference=False, alpha_deg=None)


def load_script(name: str) -> str:
    """Skrypt pola obliczeniowego poprzedzony funkcjami wspólnymi (TBEL nie ma importów)."""
    common = (TB_DIR / "common.tbel").read_text(encoding="utf-8")
    return common + "\n" + (TB_DIR / name).read_text(encoding="utf-8")


def level_code(level: AlertLevel) -> int:
    return -1 if level is AlertLevel.FAULT else int(level.value)


def sensor_series(scenario: Scenario) -> list[dict[str, Any]]:
    """Pomiary czujnika: dane węzła n1 ze scenariusza symulatora."""
    return sorted((m for m in scenario.measurements if m["node_id"] == SENSOR.node_id), key=lambda m: m["ts"])


def alert_config(config: AlertConfig, scenario: Scenario, offset_ms: int = 0) -> dict[str, Any]:
    """Odpowiednik atrybutu alert_config; normalizacja od pierwszego pomiaru."""
    return {
        "baseline_n": config.baseline_n,
        "median_window": config.median_window,
        "ewma_alpha": config.ewma_alpha,
        "angle_threshold_deg": config.angle_threshold_deg,
        "confirm_count": config.confirm_count,
        "direction_ratio": config.direction_ratio,
        "hysteresis_ratio": config.hysteresis_ratio,
        "nodes": {
            "n1": {"alpha_deg": SENSOR.alpha_deg, "baseline_since": sensor_series(scenario)[0]["ts"] * 1000 + offset_ms}
        },
    }


def expected_baselines(config: AlertConfig, scenario: Scenario, cfg: dict[str, Any]) -> dict[str, Any]:
    """Baza, jaką powinno wyliczyć pole „Normalizacja węzłów” (angle_baseline jak w Pythonie)."""
    first = sensor_series(scenario)[: config.baseline_n]
    return {
        "n1": {
            "x": angle_baseline([m["theta_x"] for m in first], config.baseline_n),
            "y": angle_baseline([m["theta_y"] for m in first], config.baseline_n),
            "since": cfg["nodes"]["n1"]["baseline_since"],
            "ts": first[-1]["ts"] * 1000,
        }
    }


def single(value: Any, now: int) -> dict[str, Any]:
    return {"type": "SINGLE_VALUE", "ts": now * 1000, "value": value}


def rolling_arguments(history: list[dict[str, Any]], now: int) -> dict[str, Any]:
    window = history[-ROLLING_LIMIT:]
    return {
        f"n1_{axis}": {
            "type": "TS_ROLLING",
            "timeWindow": {"startTs": 0, "endTs": now * 1000},
            "values": [{"ts": m["ts"] * 1000, "value": m[key]} for m in window],
        }
        for axis, key in (("x", "theta_x"), ("y", "theta_y"))
    }


def level_arguments(
    history: list[dict[str, Any]], now: int, cfg: dict[str, Any], baselines: dict[str, Any], config: AlertConfig
) -> dict[str, Any]:
    """Argumenty pola poziomów w chwili `now` (ts w ms, jak w ThingsBoard)."""
    args = rolling_arguments(history, now)
    args["alert_config"] = single(cfg, now)
    args["baselines"] = single(baselines, now)
    # Odpowiednik atrybutu `active` przy inactivityTimeout = 3 interwały
    stale_after = config.fault_missed_intervals * config.interval_s
    args["n1_active"] = single(bool(history) and now - history[-1]["ts"] <= stale_after, now)
    return args


def check_normalization(scenario: Scenario, config: AlertConfig, tb: ThingsBoard) -> list[str]:
    """Normalizacja krok po kroku: przed N pomiarami nic, po N baza jak w Pythonie, potem bez zmian."""
    script = load_script("baseline.tbel")
    cfg = alert_config(config, scenario)
    expected = expected_baselines(config, scenario, cfg)["n1"]
    measurements = sensor_series(scenario)
    problems: list[str] = []
    stored: dict[str, Any] = {}
    for i in range(1, config.baseline_n + 3):
        now = measurements[i - 1]["ts"]
        args = rolling_arguments(measurements[:i], now)
        args["alert_config"] = single(cfg, now)
        args["baselines"] = single(stored, now)
        output = tb.run_script(script, args)
        if i < config.baseline_n and output:
            problems.append(f"po {i} pomiarach już zapisuje: {output}")
        elif i == config.baseline_n:
            got = output.get("baselines", {}).get("n1")
            if not got or any(abs(got[k] - expected[k]) > 1e-9 for k in ("x", "y")) or got["since"] != expected["since"]:
                problems.append(f"baza {got}, oczekiwano {expected}")
            stored = output.get("baselines", {})
        elif i > config.baseline_n and output:
            problems.append(f"po {i} pomiarach zapisuje ponownie: {output}")

    # Ponowna normalizacja: nowe baseline_since → nowa baza z pomiarów od tej chwili
    since = measurements[3]["ts"] * 1000
    cfg2 = {**cfg, "nodes": {"n1": {**cfg["nodes"]["n1"], "baseline_since": since}}}
    now = measurements[3 + config.baseline_n - 1]["ts"]
    args = rolling_arguments(measurements[: 3 + config.baseline_n], now)
    args["alert_config"] = single(cfg2, now)
    args["baselines"] = single(stored, now)
    got = tb.run_script(script, args).get("baselines", {}).get("n1")
    if not got or got["since"] != since:
        problems.append(f"ponowna normalizacja nie zadziałała: {got}")

    print(f"{'normalizacja':<20} {config.baseline_n + 3:>4} wywołań, problemów: {len(problems)}")
    for line in problems:
        print(f"    {line}")
    return problems


def check_scenario(
    scenario: Scenario, config: AlertConfig, stride: int, tb: ThingsBoard, expression: str
) -> list[str]:
    measurements = sensor_series(scenario)
    steps = [m["ts"] for m in measurements][config.baseline_n - 1 :: stride]
    cfg = alert_config(config, scenario)
    baselines = expected_baselines(config, scenario, cfg)
    mismatches: list[str] = []
    for now in steps:
        history = [m for m in measurements if m["ts"] <= now]
        expected = level_code(evaluate(history, [SENSOR], config, now)["n1"])
        output = tb.run_script(expression, level_arguments(history, now, cfg, baselines, config))
        if output["level_n1"] != expected:
            hours = (now - measurements[0]["ts"]) / 3600
            mismatches.append(f"{hours:6.2f} h: Python {expected}, TBEL {output['level_n1']}, d_n1={output.get('d_n1')}")
    print(f"{scenario.name:<20} {len(steps):>4} chwil, różnic: {len(mismatches)}")
    for line in mismatches:
        print(f"    {line}")
    return mismatches


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--scenario", action="append", help="nazwa scenariusza (domyślnie wszystkie)")
    parser.add_argument("--hours", type=float, default=14.0, help="długość scenariuszy (domyślnie 14)")
    parser.add_argument("--stride", type=int, default=3, help="co który pomiar porównywać (domyślnie 3)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    tb = ThingsBoard()
    config = load_config()
    expression = load_script("site_level.tbel")
    scenarios = build_scenarios(config, hours=args.hours)
    if args.scenario:
        scenarios = [s for s in scenarios if s.name in args.scenario]

    total = 0
    try:
        total += len(check_normalization(scenarios[0], config, tb))
        for scenario in scenarios:
            total += len(check_scenario(scenario, config, args.stride, tb, expression))
    except TbError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"\nRazem różnic: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
