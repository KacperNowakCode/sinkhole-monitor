"""Odtwarza scenariusze symulatora jako telemetrię testowych węzłów i porównuje poziomy z Pythonem.

Działa tylko na środowisku testowym (asset „Zapadlisko TEST”, assety TEST Wezel 1–3), założonym
wcześniej przez `python -m thingsboard.configure --site test`.

    python -m thingsboard.replay [--scenario NAZWA ...] [--hours 14] [--stride 6] [--fault-test]

Dla każdego scenariusza: czyści telemetrię węzłów testowych, ustawia bazy θ₀ w alert_config, potem
wysyła pomiary paczkami (co `stride` pomiarów, przesunięte tak, by kończyły się „teraz”) i po każdej
paczce porównuje level_n1/level_n2/level_ref z ThingsBoard z backend.alerts.evaluate.

--fault-test  zamiast scenariuszy: przełącza atrybut `active` węzłów i sprawdza FAULT oraz alarm
              „Brak danych z węzła”.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any

from backend.alerts import AlertConfig, evaluate, load_config
from tools.simulate_alerts.scenarios import NODES, Scenario, build_scenarios

from .check_parity import ROLES, alert_config, level_code
from .configure import AXIS_KEYS, CF_LEVEL, SITES, find_by_name
from .tbclient import ThingsBoard

OUTPUT_KEYS = "level_n1,level_n2,level_ref,site_level,fault,d_n1,d_n2"
# Scenariusz dropout testuje FAULT przez brak danych; w teście FAULT wynika z atrybutu `active`
SKIPPED = {"dropout"}


class TestSite:
    def __init__(self, tb: ThingsBoard) -> None:
        self.tb = tb
        spec = SITES["test"]
        site = find_by_name(tb, "asset", spec["asset"])
        if not site:
            raise SystemExit("Brak środowiska testowego; uruchom: python -m thingsboard.configure --site test")
        self.site_id = site["id"]
        self.nodes = {role: find_by_name(tb, "asset", name)["id"] for role, name in spec["nodes"].items()}

    def path(self, entity_id: dict[str, str], suffix: str) -> str:
        return f"/api/plugins/telemetry/{entity_id['entityType']}/{entity_id['id']}/{suffix}"

    def outputs(self) -> dict[str, Any]:
        return self.tb.get(self.path(self.site_id, "values/timeseries"), keys=OUTPUT_KEYS) or {}

    def output_ts(self) -> int | None:
        out = self.outputs()
        return out["site_level"][0]["ts"] if "site_level" in out else None

    def wait_for_new_output(self, previous_ts: int | None, timeout_s: float = 30.0) -> dict[str, Any]:
        """Czeka, aż pole obliczeniowe przeliczy się po nowych danych i przestanie się zmieniać."""
        deadline = time.time() + timeout_s
        last_seen = None
        while time.time() < deadline:
            time.sleep(1.0)
            ts = self.output_ts()
            if ts is not None and ts != previous_ts and ts == last_seen:
                return {k: v[0]["value"] for k, v in self.outputs().items()}
            last_seen = ts
        raise TimeoutError("pole obliczeniowe nie przeliczyło się w zadanym czasie")

    def set_attributes(self, entity_id: dict[str, str], data: dict[str, Any]) -> None:
        self.tb.post(self.path(entity_id, "attributes/SERVER_SCOPE"), data)

    def reset(self, cfg: dict[str, Any]) -> None:
        """Czyści dane węzłów testowych i wyniki, ustawia alert_config, zeruje stan pola obliczeniowego."""
        keys = ",".join(AXIS_KEYS.values())
        for node_id in self.nodes.values():
            self.tb.delete(self.path(node_id, "timeseries/delete"), keys=keys, deleteAllDataForKeys="true")
            self.set_attributes(node_id, {"active": True})
        self.tb.delete(self.path(self.site_id, "timeseries/delete"), keys=OUTPUT_KEYS, deleteAllDataForKeys="true")
        self.set_attributes(self.site_id, {"alert_config": cfg})
        # Ponowny zapis pola obliczeniowego odtwarza jego stan (okna argumentów) z bazy, już bez starych danych
        page = self.tb.get(f"/api/calculatedField/ASSET/{self.site_id['id']}", pageSize=100, page=0)
        field = next(cf for cf in page["data"] if cf["name"] == CF_LEVEL)
        self.tb.post("/api/calculatedField", field)
        time.sleep(2.0)

    def post_measurements(self, role: str, rows: list[dict[str, Any]]) -> None:
        if rows:
            self.tb.post(self.path(self.nodes[role], "timeseries/ANY"), rows)

    def alarms_since(self, start_ms: int) -> list[str]:
        page = self.tb.get(f"/api/alarm/ASSET/{self.site_id['id']}", pageSize=50, page=0, startTime=start_ms)
        return [f"{a['type']} ({a['severity']}, {a['status']})" for a in page["data"]]


def replay_scenario(site: TestSite, scenario: Scenario, config: AlertConfig, stride: int) -> int:
    measurements = sorted(scenario.measurements, key=lambda m: m["ts"])
    start_ms = int(time.time() * 1000)
    # Przesunięcie: ostatni pomiar minutę przed „teraz”, cały scenariusz mieści się w oknie argumentów (24 h)
    offset_ms = start_ms - 60_000 - measurements[-1]["ts"] * 1000
    site.reset(alert_config(config, scenario))

    steps = sorted({m["ts"] for m in measurements})
    checkpoints = steps[config.baseline_n :: stride]
    if checkpoints[-1] != steps[-1]:
        checkpoints.append(steps[-1])

    sent_until = -1
    mismatches = 0
    previous_ts = site.output_ts()
    for checkpoint in checkpoints:
        batch = [m for m in measurements if sent_until < m["ts"] <= checkpoint]
        for node in NODES:
            rows = [
                {"ts": m["ts"] * 1000 + offset_ms,
                 "values": {AXIS_KEYS["x"]: m["theta_x"], AXIS_KEYS["y"]: m["theta_y"]}}
                for m in batch if m["node_id"] == node.node_id
            ]
            site.post_measurements(ROLES[node.node_id], rows)
        sent_until = checkpoint
        out = site.wait_for_new_output(previous_ts)
        previous_ts = site.output_ts()

        history = [m for m in measurements if m["ts"] <= checkpoint]
        expected = {nid: level_code(lvl) for nid, lvl in evaluate(history, NODES, config, checkpoint).items()}
        actual = {nid: int(out[f"level_{ROLES[nid]}"]) for nid in expected}
        if actual != expected:
            mismatches += 1
            hours = (checkpoint - measurements[0]["ts"]) / 3600
            print(f"    {hours:5.1f} h: Python {expected}, ThingsBoard {actual}")

    alarms = site.alarms_since(start_ms)
    print(f"{scenario.name:<20} {len(checkpoints):>3} punktów kontrolnych, różnic: {mismatches}; "
          f"alarmy: {', '.join(alarms) or 'brak'}")
    return mismatches


def fault_test(site: TestSite, config: AlertConfig) -> int:
    """FAULT z atrybutu `active`: n2 milknie, potem referencja, potem wszystko wraca."""
    scenario = next(s for s in build_scenarios(config, hours=3) if s.name == "calm")
    replay_scenario(site, scenario, config, stride=12)
    steps = [
        ("n2 nieaktywny", {"n2": False}, {"level_n2": -1, "level_n1": 0, "fault": 1}),
        ("referencja też nieaktywna", {"ref": False}, {"level_n1": -1, "level_n2": -1, "level_ref": -1, "fault": 2}),
        ("wszystkie aktywne", {"n2": True, "ref": True}, {"level_n1": 0, "level_n2": 0, "level_ref": 0, "fault": 0}),
    ]
    start_ms = int(time.time() * 1000)
    failures = 0
    for label, changes, expected in steps:
        previous_ts = site.output_ts()
        for role, active in changes.items():
            site.set_attributes(site.nodes[role], {"active": active})
        out = site.wait_for_new_output(previous_ts)
        actual = {k: int(out[k]) for k in expected}
        ok = actual == expected
        failures += not ok
        print(f"  {label:<28} {'OK' if ok else 'BŁĄD'}  {actual}")
    time.sleep(2.0)
    print(f"  alarmy: {', '.join(site.alarms_since(start_ms)) or 'brak'}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--scenario", action="append", help="nazwa scenariusza (domyślnie wszystkie poza dropout)")
    parser.add_argument("--hours", type=float, default=14.0, help="długość scenariuszy (domyślnie 14)")
    parser.add_argument("--stride", type=int, default=6, help="pomiarów na paczkę (domyślnie 6 = 30 min)")
    parser.add_argument("--fault-test", action="store_true", help="test FAULT zamiast scenariuszy")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    config = load_config()
    site = TestSite(ThingsBoard())
    if args.fault_test:
        return 1 if fault_test(site, config) else 0

    scenarios = [s for s in build_scenarios(config, hours=args.hours) if s.name not in SKIPPED]
    if args.scenario:
        scenarios = [s for s in scenarios if s.name in args.scenario]
    total = sum(replay_scenario(site, s, config, args.stride) for s in scenarios)
    print(f"\nRazem różnic: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
