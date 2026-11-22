"""Zakłada w ThingsBoard konfigurację logiki alarmów dla jednego zapadliska.

Idempotentny: obiekty są wyszukiwane po nazwie i aktualizowane, a nie tworzone ponownie.

    python -m thingsboard.configure --site test [--dry-run] [--inactivity-s 900]

--site test   asset „Zapadlisko TEST” i trzy testowe węzły jako assety (plan ma limit 5 urządzeń,
              wszystkie zajęte); `active` węzłów testowych ustawia się ręcznie, co pozwala testować FAULT
--site prod   asset „Zapadlisko” i istniejące urządzenia Wezel 1–3 (nie są tworzone)

Na prawdziwych węzłach zapisywany jest tylko atrybut serwerowy `inactivityTimeout`; telemetria,
profile i inne atrybuty (np. `level`) zostają nietknięte.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from backend.alerts import AlertConfig, load_config

from .tbclient import TbError, ThingsBoard

SCRIPT_PATH = Path(__file__).with_name("site_level.tbel")
ROLLING_LIMIT = 40
# ThingsBoard nie liczy pola, gdy argument TS_ROLLING nie ma żadnej wartości w oknie („Required arguments
# are missing”); długie okno sprawia, że chwilowo milczący węzeł nie blokuje obliczeń dla pozostałych
ROLLING_WINDOW_MS = 30 * 24 * 3600 * 1000

SITES: dict[str, dict[str, Any]] = {
    "test": {
        "asset": "Zapadlisko TEST",
        "nodes": {"n1": "TEST Wezel 1", "n2": "TEST Wezel 2", "ref": "TEST Wezel 3"},
        "node_kind": "asset",
    },
    "prod": {
        "asset": "Zapadlisko",
        "nodes": {"n1": "Wezel 1", "n2": "Wezel 2", "ref": "Wezel 3"},
        "node_kind": "device",
    },
}
ASSET_TYPE = "Zapadlisko"
TEST_NODE_TYPE = "Wezel TEST"

# Mapowanie telemetrii na osie θx/θy. TYMCZASOWE: do potwierdzenia z firmware i fizycznym przechyleniem.
AXIS_KEYS = {"x": "pitch", "y": "roll"}
MAPPING_STATUS = "tymczasowe: pitch→θx, roll→θy, ref = Wezel 3"

CF_LEVEL = "Poziom alarmu zapadliska"
CF_ALARM_TILT = "Ruch w stronę leja"
CF_ALARM_FAULT = "Brak danych z węzła"


def entity(entity_type: str, entity_id: str) -> dict[str, str]:
    return {"entityType": entity_type, "id": entity_id}


def find_by_name(tb: ThingsBoard, kind: str, name: str) -> dict[str, Any] | None:
    page = tb.get(f"/api/tenant/{kind}s", pageSize=100, page=0, textSearch=name)
    return next((e for e in page["data"] if e["name"] == name), None)


class Configurator:
    def __init__(self, tb: ThingsBoard, dry_run: bool) -> None:
        self.tb = tb
        self.dry_run = dry_run

    def write(self, description: str, method: str, path: str, body: Any = None, **query: Any) -> Any:
        print(f"  {'[dry-run] ' if self.dry_run else ''}{description}")
        if self.dry_run:
            return None
        return self.tb.request(method, path, body=body, query=query or None)

    def ensure_asset(self, name: str, asset_type: str) -> dict[str, str]:
        found = find_by_name(self.tb, "asset", name)
        if found:
            print(f"  asset „{name}” istnieje")
            return found["id"]
        created = self.write(f"utworzenie assetu „{name}”", "POST", "/api/asset", {"name": name, "type": asset_type})
        return created["id"] if created else entity("ASSET", f"<nowy:{name}>")

    def existing_device(self, name: str) -> dict[str, str]:
        found = find_by_name(self.tb, "device", name)
        if not found:
            raise SystemExit(f"Brak urządzenia „{name}”; urządzenia nie są tworzone przez ten skrypt")
        print(f"  urządzenie „{name}” istnieje")
        return found["id"]

    def ensure_relation(self, asset_id: dict[str, str], node_id: dict[str, str], label: str) -> None:
        if not self.dry_run and not asset_id["id"].startswith("<") and not node_id["id"].startswith("<"):
            try:
                self.tb.get(
                    "/api/relation", fromId=asset_id["id"], fromType="ASSET", relationType="Contains",
                    toId=node_id["id"], toType=node_id["entityType"],
                )
                print(f"  relacja Contains → {label} istnieje")
                return
            except TbError as e:
                if e.status != 404:
                    raise
        self.write(
            f"relacja Contains → {label}", "POST", "/api/relation",
            {"from": asset_id, "to": node_id, "type": "Contains", "typeGroup": "COMMON"},
        )

    def server_attribute(self, entity_id: dict[str, str], key: str) -> Any:
        if entity_id["id"].startswith("<"):
            return None
        values = self.tb.get(
            f"/api/plugins/telemetry/{entity_id['entityType']}/{entity_id['id']}/values/attributes/SERVER_SCOPE",
            keys=key,
        )
        return values[0]["value"] if values else None

    def save_attributes(self, entity_id: dict[str, str], data: dict[str, Any], label: str) -> None:
        self.write(
            f"atrybuty serwerowe {label}: {', '.join(data)}", "POST",
            f"/api/plugins/telemetry/{entity_id['entityType']}/{entity_id['id']}/attributes/SERVER_SCOPE",
            data,
        )

    def ensure_calculated_field(
        self, entity_id: dict[str, str], name: str, cf_type: str, configuration: dict[str, Any]
    ) -> None:
        # W 4.4 reguły alarmów (typ ALARM) mają własne endpointy i nie są na liście pól obliczeniowych
        base = "/api/alarm/rule" if cf_type == "ALARM" else "/api/calculatedField"
        list_path = "/api/alarm/rules" if cf_type == "ALARM" else "/api/calculatedField"
        existing = None
        if not entity_id["id"].startswith("<"):
            page = self.tb.get(f"{list_path}/{entity_id['entityType']}/{entity_id['id']}", pageSize=100, page=0)
            existing = next((cf for cf in page["data"] if cf["name"] == name), None)
        body: dict[str, Any] = {
            "entityId": entity_id,
            "type": cf_type,
            "name": name,
            "debugSettings": {"failuresEnabled": True, "allEnabled": False},
            "configuration": configuration,
        }
        if existing:
            body["id"] = existing["id"]
            body["version"] = existing.get("version")
        self.write(f"{'aktualizacja' if existing else 'utworzenie'} pola obliczeniowego „{name}” ({cf_type})",
                   "POST", base, body)


def default_alert_config(config: AlertConfig, existing: Any) -> dict[str, Any]:
    """Parametry z config.yaml; bazy θ₀ i alpha z istniejącego atrybutu są zachowywane."""
    if isinstance(existing, str):
        existing = json.loads(existing)
    old_nodes = (existing or {}).get("nodes", {})
    nodes = {}
    for role in ("n1", "n2", "ref"):
        old = old_nodes.get(role, {})
        nodes[role] = {
            "alpha_deg": old.get("alpha_deg", 0.0),
            "baseline_x": old.get("baseline_x"),
            "baseline_y": old.get("baseline_y"),
        }
    return {
        "median_window": config.median_window,
        "ewma_alpha": config.ewma_alpha,
        "angle_threshold_deg": config.angle_threshold_deg,
        "confirm_count": config.confirm_count,
        "direction_ratio": config.direction_ratio,
        "mapping_status": MAPPING_STATUS,
        "nodes": nodes,
    }


def active_argument(node_id: dict[str, str]) -> dict[str, Any]:
    return {
        "refEntityId": node_id,
        "refEntityKey": {"key": "active", "type": "ATTRIBUTE", "scope": "SERVER_SCOPE"},
        "defaultValue": "true",
    }


def level_field_config(nodes: dict[str, dict[str, str]]) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "alert_config": {"refEntityKey": {"key": "alert_config", "type": "ATTRIBUTE", "scope": "SERVER_SCOPE"}},
    }
    for role, node_id in nodes.items():
        for axis, key in AXIS_KEYS.items():
            arguments[f"{role}_{axis}"] = {
                "refEntityId": node_id,
                "refEntityKey": {"key": key, "type": "TS_ROLLING"},
                "limit": ROLLING_LIMIT,
                "timeWindow": ROLLING_WINDOW_MS,
            }
        arguments[f"{role}_active"] = active_argument(node_id)
    return {
        "type": "SCRIPT",
        "arguments": arguments,
        "expression": SCRIPT_PATH.read_text(encoding="utf-8"),
        "output": {
            "type": "TIME_SERIES",
            # processCfs: wynik ma uruchamiać reguły alarmów, które czytają site_level i fault
            "strategy": {"type": "IMMEDIATE", "saveTimeSeries": True, "saveLatest": True,
                         "sendWsUpdate": True, "processCfs": True},
        },
    }


def tbel_rule(expression: str) -> dict[str, Any]:
    return {"condition": {"type": "SIMPLE", "expression": {"type": "TBEL", "expression": expression}}}


def alarm_config(
    arguments: dict[str, Any], create_rules: dict[str, str], clear_expression: str
) -> dict[str, Any]:
    return {
        "type": "ALARM",
        "arguments": arguments,
        "createRules": {severity: tbel_rule(expr) for severity, expr in create_rules.items()},
        "clearRule": tbel_rule(clear_expression),
        "propagate": False,
    }


def configure(tb: ThingsBoard, site: str, inactivity_s: int, dry_run: bool) -> None:
    spec = SITES[site]
    c = Configurator(tb, dry_run)
    config = load_config()

    print(f"Asset i węzły ({site}):")
    asset_id = c.ensure_asset(spec["asset"], ASSET_TYPE)
    if spec["node_kind"] == "asset":
        nodes = {role: c.ensure_asset(name, TEST_NODE_TYPE) for role, name in spec["nodes"].items()}
    else:
        nodes = {role: c.existing_device(name) for role, name in spec["nodes"].items()}
    for role, node_id in nodes.items():
        c.ensure_relation(asset_id, node_id, spec["nodes"][role])

    print("Atrybuty:")
    existing = None if dry_run else c.server_attribute(asset_id, "alert_config")
    c.save_attributes(asset_id, {"alert_config": default_alert_config(config, existing)}, spec["asset"])
    for role, node_id in nodes.items():
        if spec["node_kind"] == "asset":
            # Assety nie mają stanu aktywności; w teście `active` ustawia się ręcznie
            if dry_run or c.server_attribute(node_id, "active") is None:
                c.save_attributes(node_id, {"active": True}, spec["nodes"][role])
        else:
            c.save_attributes(node_id, {"inactivityTimeout": inactivity_s * 1000}, spec["nodes"][role])

    print("Pola obliczeniowe:")
    c.ensure_calculated_field(asset_id, CF_LEVEL, "SCRIPT", level_field_config(nodes))
    site_level = {"site_level": {"refEntityKey": {"key": "site_level", "type": "TS_LATEST"}, "defaultValue": "0"}}
    c.ensure_calculated_field(
        asset_id, CF_ALARM_TILT, "ALARM",
        alarm_config(site_level, {"MAJOR": "return site_level >= 2;", "WARNING": "return site_level >= 1;"},
                     "return site_level < 1;"),
    )
    # FAULT bezpośrednio z `active` węzłów, a nie z wyniku pola poziomów: to pole nie liczy się,
    # gdy węzły milczą, czyli właśnie wtedy, gdy ten alarm jest potrzebny
    inactive = " || ".join(f"{role}_active == false" for role in nodes)
    c.ensure_calculated_field(
        asset_id, CF_ALARM_FAULT, "ALARM",
        alarm_config({f"{role}_active": active_argument(node_id) for role, node_id in nodes.items()},
                     {"MINOR": f"return {inactive};"}, f"return !({inactive});"),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--site", choices=sorted(SITES), required=True)
    parser.add_argument("--dry-run", action="store_true", help="tylko pokaż, co zostałoby zapisane")
    parser.add_argument("--inactivity-s", type=int, help="inactivityTimeout węzłów [s] (domyślnie 3 interwały)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    config = load_config()
    inactivity_s = args.inactivity_s or config.fault_missed_intervals * config.interval_s
    try:
        configure(ThingsBoard(), args.site, inactivity_s, args.dry_run)
    except TbError as e:
        print(f"Błąd ThingsBoard: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
