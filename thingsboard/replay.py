"""Test end-to-end na środowisku testowym: scenariusze symulatora jako telemetria czujnika testowego.

Działa tylko na asset „Zapadlisko TEST” z czujnikiem „TEST Wezel 1” (asset), założonym wcześniej przez
`python -m thingsboard.configure --site test`.

    python -m thingsboard.replay [--scenario NAZWA ...] [--hours 14] [--stride 6] [--fault-test]

Dla każdego scenariusza: czyści telemetrię czujnika, wyniki i bazę, ustawia normalizację od pierwszego
pomiaru, potem wysyła pomiary n1 paczkami (co `stride` pomiarów, przesunięte tak, by kończyły się „teraz”)
i po każdej paczce porównuje level_n1 z ThingsBoard z backend.alerts.evaluate. Na końcu sprawdza, czy
baza policzona przez ThingsBoard ma tę samą wartość co w Pythonie.

--fault-test  zamiast scenariuszy: przełącza atrybut `active` czujnika i sprawdza FAULT oraz alarm
              „Brak danych z czujnika”.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from backend.alerts import AlertConfig, evaluate, load_config
from tools.simulate_alerts.scenarios import Scenario, build_scenarios

from .check_parity import SENSOR, alert_config, expected_baselines, level_code, sensor_series
from .configure import AXIS_KEYS, CF_BASELINE, CF_LEVEL, SITES, find_by_name
from .tbclient import ThingsBoard

OUTPUT_KEYS = "level_n1,site_level,fault,normalized,d_n1"


class TestSite:
    def __init__(self, tb: ThingsBoard) -> None:
        self.tb = tb
        spec = SITES["test"]
        site = find_by_name(tb, "asset", spec["asset"])
        sensor = find_by_name(tb, "asset", spec["sensor"])
        if not site or not sensor:
            raise SystemExit("Brak środowiska testowego; uruchom: python -m thingsboard.configure --site test")
        self.site_id = site["id"]
        self.sensor_id = sensor["id"]

    def path(self, entity_id: dict[str, str], suffix: str) -> str:
        return f"/api/plugins/telemetry/{entity_id['entityType']}/{entity_id['id']}/{suffix}"

    def outputs(self) -> dict[str, Any]:
        return self.tb.get(self.path(self.site_id, "values/timeseries"), keys=OUTPUT_KEYS) or {}

    def output_ts(self) -> int | None:
        out = self.outputs()
        return out["site_level"][0]["ts"] if out.get("site_level") else None

    def wait_for_new_output(self, previous_ts: int | None, timeout_s: float = 30.0) -> dict[str, Any]:
        """Czeka, aż pole obliczeniowe przeliczy się po nowych danych i przestanie się zmieniać.
        Wynik ma znacznik czasu obliczenia, a nie pomiaru, więc liczy się tylko jego zmiana."""
        deadline = time.time() + timeout_s
        last_seen = None
        while time.time() < deadline:
            time.sleep(1.0)
            ts = self.output_ts()
            if ts is not None and ts != previous_ts and ts == last_seen:
                return {k: v[0]["value"] for k, v in self.outputs().items() if v}
            last_seen = ts
        raise TimeoutError("pole obliczeniowe nie przeliczyło się w zadanym czasie")

    def set_attributes(self, entity_id: dict[str, str], data: dict[str, Any]) -> None:
        self.tb.post(self.path(entity_id, "attributes/SERVER_SCOPE"), data)

    def reset(self, cfg: dict[str, Any]) -> None:
        """Czyści dane czujnika, wyniki i bazę, ustawia alert_config, zeruje stan pól obliczeniowych."""
        self.tb.delete(self.path(self.sensor_id, "timeseries/delete"),
                       keys=",".join(AXIS_KEYS.values()), deleteAllDataForKeys="true")
        self.set_attributes(self.sensor_id, {"active": True})
        self.tb.delete(self.path(self.site_id, "timeseries/delete"), keys=OUTPUT_KEYS, deleteAllDataForKeys="true")
        self.tb.delete(self.path(self.site_id, "SERVER_SCOPE"), keys="baselines")
        self.set_attributes(self.site_id, {"alert_config": cfg})
        # Ponowny zapis pól obliczeniowych odtwarza ich stan (okna argumentów) z bazy, już bez starych danych
        page = self.tb.get(f"/api/calculatedField/ASSET/{self.site_id['id']}", pageSize=100, page=0)
        for name in (CF_BASELINE, CF_LEVEL):
            self.tb.post("/api/calculatedField", next(cf for cf in page["data"] if cf["name"] == name))
        time.sleep(2.0)

    def baselines(self) -> dict[str, Any]:
        values = self.tb.get(self.path(self.site_id, "values/attributes/SERVER_SCOPE"), keys="baselines")
        return values[0]["value"] if values else {}

    def post_measurements(self, rows: list[dict[str, Any]]) -> None:
        if rows:
            self.tb.post(self.path(self.sensor_id, "timeseries/ANY"), rows)

    def alarms_since(self, start_ms: int) -> list[str]:
        page = self.tb.get(f"/api/alarm/ASSET/{self.site_id['id']}", pageSize=50, page=0, startTime=start_ms)
        return [f"{a['type']} ({a['severity']}, {a['status']})" for a in page["data"]]


def replay_scenario(site: TestSite, scenario: Scenario, config: AlertConfig, stride: int) -> int:
    measurements = sensor_series(scenario)
    start_ms = int(time.time() * 1000)
    # Przesunięcie: ostatni pomiar minutę przed „teraz”; cały scenariusz mieści się w oknie argumentów
    offset_ms = start_ms - 60_000 - measurements[-1]["ts"] * 1000
    # Normalizacja od pierwszego pomiaru scenariusza; bazę liczy samo pole „Normalizacja węzłów”
    cfg = alert_config(config, scenario, offset_ms)
    site.reset(cfg)

    steps = [m["ts"] for m in measurements]
    checkpoints = steps[config.baseline_n - 1 :: stride]
    if checkpoints[-1] != steps[-1]:
        checkpoints.append(steps[-1])

    sent_until = -1
    mismatches = 0
    previous_ts = site.output_ts()
    for checkpoint in checkpoints:
        site.post_measurements([
            {"ts": m["ts"] * 1000 + offset_ms, "values": {AXIS_KEYS["x"]: m["theta_x"], AXIS_KEYS["y"]: m["theta_y"]}}
            for m in measurements if sent_until < m["ts"] <= checkpoint
        ])
        sent_until = checkpoint
        out = site.wait_for_new_output(previous_ts)
        previous_ts = site.output_ts()

        history = [m for m in measurements if m["ts"] <= checkpoint]
        expected = level_code(evaluate(history, [SENSOR], config, checkpoint)["n1"])
        if int(out["level_n1"]) != expected:
            mismatches += 1
            hours = (checkpoint - measurements[0]["ts"]) / 3600
            print(f"    {hours:5.1f} h: Python {expected}, ThingsBoard {int(out['level_n1'])}")

    # Bazę policzoną przez ThingsBoard porównujemy z Pythonem (angle_baseline)
    got = site.baselines().get("n1")
    exp = expected_baselines(config, scenario, cfg)["n1"]
    if not got or any(abs(got[k] - exp[k]) > 1e-9 for k in ("x", "y")):
        mismatches += 1
        print(f"    baza: ThingsBoard {got}, Python {exp}")

    alarms = site.alarms_since(start_ms)
    print(f"{scenario.name:<20} {len(checkpoints):>3} punktów kontrolnych, różnic: {mismatches}; "
          f"alarmy: {', '.join(alarms) or 'brak'}")
    return mismatches


def fault_test(site: TestSite, config: AlertConfig) -> int:
    """FAULT z atrybutu `active`: czujnik milknie, potem wraca."""
    scenario = next(s for s in build_scenarios(config, hours=3) if s.name == "calm")
    replay_scenario(site, scenario, config, stride=12)
    steps = [
        ("czujnik nieaktywny", False, {"level_n1": -1, "fault": 1}),
        ("czujnik znów aktywny", True, {"level_n1": 0, "fault": 0}),
    ]
    start_ms = int(time.time() * 1000)
    failures = 0
    for label, active, expected in steps:
        previous_ts = site.output_ts()
        site.set_attributes(site.sensor_id, {"active": active})
        out = site.wait_for_new_output(previous_ts)
        actual = {k: int(out[k]) for k in expected}
        ok = actual == expected
        failures += not ok
        print(f"  {label:<24} {'OK' if ok else 'BŁĄD'}  {actual}")
    time.sleep(2.0)
    print(f"  alarmy: {', '.join(site.alarms_since(start_ms)) or 'brak'}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--scenario", action="append", help="nazwa scenariusza (domyślnie wszystkie)")
    parser.add_argument("--hours", type=float, default=14.0, help="długość scenariuszy (domyślnie 14)")
    parser.add_argument("--stride", type=int, default=6, help="pomiarów na paczkę (domyślnie 6 = 30 min)")
    parser.add_argument("--fault-test", action="store_true", help="test FAULT zamiast scenariuszy")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    config = load_config()
    site = TestSite(ThingsBoard())
    if args.fault_test:
        return 1 if fault_test(site, config) else 0

    scenarios = build_scenarios(config, hours=args.hours)
    if args.scenario:
        scenarios = [s for s in scenarios if s.name in args.scenario]
    total = sum(replay_scenario(site, s, config, args.stride) for s in scenarios)
    print(f"\nRazem różnic: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
