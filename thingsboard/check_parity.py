"""Porównanie skryptu TBEL (site_level.tbel) z logiką w Pythonie (backend.alerts.evaluate).

Dla scenariuszy z symulatora buduje w kolejnych chwilach argumenty pola obliczeniowego
(okna ostatnich pomiarów, flagi `active`, alert_config) i wykonuje skrypt na serwerze przez
/api/calculatedField/testScript. Ten endpoint niczego nie tworzy ani nie zapisuje.

Uruchomienie z katalogu głównego repo:
    THINGSBOARD_URL=https://eu.thingsboard.cloud THINGSBOARD_API_KEY=... \\
        python -m thingsboard.check_parity [--scenario NAZWA ...] [--hours 14] [--stride 3]

Kod wyjścia 1, gdy którykolwiek poziom się różni.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np

from backend.alerts import AlertConfig, AlertLevel, evaluate, load_config
from tools.simulate_alerts.scenarios import NODES, Scenario, build_scenarios

SCRIPT_PATH = Path(__file__).with_name("site_level.tbel")
ROLLING_LIMIT = 40  # tyle samo w konfiguracji pola obliczeniowego
ROLES = {"n1": "n1", "n2": "n2", "ref": "ref"}  # node_id w symulatorze → prefiks argumentu


def level_code(level: AlertLevel) -> int:
    return -1 if level is AlertLevel.FAULT else int(level.value)


def alert_config(config: AlertConfig, scenario: Scenario) -> dict[str, Any]:
    """Odpowiednik atrybutu alert_config; baza θ₀ jak w Pythonie: mediana z pierwszych N pomiarów."""
    nodes: dict[str, Any] = {}
    for node in NODES:
        series = sorted(
            (m for m in scenario.measurements if m["node_id"] == node.node_id), key=lambda m: m["ts"]
        )[: config.baseline_n]
        nodes[ROLES[node.node_id]] = {
            "alpha_deg": node.alpha_deg,
            "baseline_x": float(np.median([m["theta_x"] for m in series])),
            "baseline_y": float(np.median([m["theta_y"] for m in series])),
        }
    return {
        "median_window": config.median_window,
        "ewma_alpha": config.ewma_alpha,
        "angle_threshold_deg": config.angle_threshold_deg,
        "confirm_count": config.confirm_count,
        "direction_ratio": config.direction_ratio,
        "nodes": nodes,
    }


def script_arguments(
    history: list[dict[str, Any]], now: int, cfg: dict[str, Any], config: AlertConfig
) -> dict[str, Any]:
    """Argumenty pola obliczeniowego w chwili `now` (ts w ms, jak w ThingsBoard)."""
    args: dict[str, Any] = {"alert_config": {"type": "SINGLE_VALUE", "ts": now * 1000, "value": cfg}}
    stale_after = config.fault_missed_intervals * config.interval_s
    for node in NODES:
        prefix = ROLES[node.node_id]
        series = [m for m in history if m["node_id"] == node.node_id][-ROLLING_LIMIT:]
        for axis, key in (("x", "theta_x"), ("y", "theta_y")):
            args[f"{prefix}_{axis}"] = {
                "type": "TS_ROLLING",
                "timeWindow": {"startTs": 0, "endTs": now * 1000},
                "values": [{"ts": m["ts"] * 1000, "value": m[key]} for m in series],
            }
        # Odpowiednik atrybutu `active` przy inactivityTimeout = 3 interwały
        active = bool(series) and now - series[-1]["ts"] <= stale_after
        args[f"{prefix}_active"] = {"type": "SINGLE_VALUE", "ts": now * 1000, "value": active}
    return args


def run_script(base_url: str, api_key: str, expression: str, arguments: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps({"expression": expression, "arguments": arguments}).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/api/calculatedField/testScript",
        data=body,
        method="POST",
        headers={"X-Authorization": f"ApiKey {api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        result = json.loads(resp.read())
    if result.get("error"):
        raise RuntimeError(f"błąd skryptu TBEL: {result['error']}")
    return json.loads(result["output"])


def check_scenario(
    scenario: Scenario, config: AlertConfig, stride: int, base_url: str, api_key: str, expression: str
) -> list[str]:
    measurements = sorted(scenario.measurements, key=lambda m: m["ts"])
    steps = sorted({m["ts"] for m in measurements})[config.baseline_n :: stride]
    cfg = alert_config(config, scenario)
    mismatches: list[str] = []
    for now in steps:
        history = [m for m in measurements if m["ts"] <= now]
        expected = {nid: level_code(lvl) for nid, lvl in evaluate(history, NODES, config, now).items()}
        output = run_script(base_url, api_key, expression, script_arguments(history, now, cfg, config))
        actual = {nid: output[f"level_{ROLES[nid]}"] for nid in expected}
        if actual != expected:
            hours = (now - measurements[0]["ts"]) / 3600
            mismatches.append(f"{hours:6.2f} h: Python {expected}, TBEL {actual}, d_n1={output.get('d_n1')}")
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

    base_url = os.environ.get("THINGSBOARD_URL")
    api_key = os.environ.get("THINGSBOARD_API_KEY")
    if not base_url or not api_key:
        parser.error("ustaw zmienne środowiskowe THINGSBOARD_URL i THINGSBOARD_API_KEY")

    config = load_config()
    expression = SCRIPT_PATH.read_text(encoding="utf-8")
    scenarios = build_scenarios(config, hours=args.hours)
    if args.scenario:
        scenarios = [s for s in scenarios if s.name in args.scenario]

    total = 0
    try:
        for scenario in scenarios:
            total += len(check_scenario(scenario, config, args.stride, base_url, api_key, expression))
    except urllib.error.HTTPError as e:
        print(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:500]}", file=sys.stderr)
        return 2
    print(f"\nRazem różnic: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
