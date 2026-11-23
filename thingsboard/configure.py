"""Zakłada w ThingsBoard konfigurację logiki alarmów dla zapadliska z jednym czujnikiem.

Idempotentny: obiekty są wyszukiwane po nazwie i aktualizowane, a nie tworzone ponownie.

    python -m thingsboard.configure --site prod [--dry-run] [--inactivity-s 900] [--renormalize]

--site test   asset „Zapadlisko TEST” i testowy czujnik jako asset „TEST Wezel 1” (plan ma limit
              5 urządzeń, wszystkie zajęte); `active` ustawia się ręcznie, co pozwala testować FAULT
--site prod   asset „Zapadlisko” i istniejące urządzenie „Wezel 1” (nie jest tworzone)
--renormalize nowa normalizacja od teraz (np. po przestawieniu czujnika)

Na urządzeniu czujnika zapisywany jest tylko atrybut serwerowy `inactivityTimeout`; telemetria,
profile i inne atrybuty (np. `level`) zostają nietknięte. Encje podpięte wcześniej do assetu, a nieobecne
w konfiguracji (np. Wezel 2 i 3), są odpinane, a dodany im `inactivityTimeout` usuwany.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from typing import Any

from backend.alerts import AlertConfig, load_config

from .check_parity import ROLLING_LIMIT, SENSOR, load_script
from .tbclient import TbError, ThingsBoard

# ThingsBoard nie liczy pola, gdy argument TS_ROLLING nie ma żadnej wartości w oknie („Required arguments
# are missing”); długie okno sprawia, że przerwa w nadawaniu nie wyłącza obliczeń na długo
ROLLING_WINDOW_MS = 30 * 24 * 3600 * 1000

SITES: dict[str, dict[str, Any]] = {
    "test": {"asset": "Zapadlisko TEST", "sensor": "TEST Wezel 1", "sensor_kind": "asset"},
    "prod": {"asset": "Zapadlisko", "sensor": "Wezel 1", "sensor_kind": "device"},
}
ASSET_TYPE = "Zapadlisko"
TEST_SENSOR_TYPE = "Wezel TEST"

# Telemetria kątów czujnika. Przy alarmie w dowolnym kierunku kolejność osi nie ma znaczenia
AXIS_KEYS = {"x": "pitch", "y": "roll"}

CF_BASELINE = "Normalizacja węzłów"
CF_LEVEL = "Poziom alarmu zapadliska"
CF_ALARM_TILT = "Przechył czujnika"
CF_ALARM_FAULT = "Brak danych z czujnika"
# Reguły z wersji dla trzech węzłów: usuwane, a ich aktywne alarmy wygaszane
OBSOLETE_ALARM_RULES = ("Ruch w stronę leja", "Brak danych z węzła")


def entity(entity_type: str, entity_id: str) -> dict[str, str]:
    return {"entityType": entity_type, "id": entity_id}


def find_by_name(tb: ThingsBoard, kind: str, name: str) -> dict[str, Any] | None:
    page = tb.get(f"/api/tenant/{kind}s", pageSize=100, page=0, textSearch=name)
    return next((e for e in page["data"] if e["name"] == name), None)


def is_new(entity_id: dict[str, str]) -> bool:
    """Encja, która w trybie --dry-run jeszcze nie istnieje."""
    return entity_id["id"].startswith("<")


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

    def related(self, asset_id: dict[str, str]) -> list[dict[str, Any]]:
        if is_new(asset_id):
            return []
        relations = self.tb.get(f"/api/relations/info/from/ASSET/{asset_id['id']}")
        return [r for r in relations if r["type"] == "Contains"]

    def ensure_relation(self, asset_id: dict[str, str], node_id: dict[str, str], label: str) -> None:
        if any(r["to"]["id"] == node_id["id"] for r in self.related(asset_id)):
            print(f"  relacja Contains → {label} istnieje")
            return
        self.write(
            f"relacja Contains → {label}", "POST", "/api/relation",
            {"from": asset_id, "to": node_id, "type": "Contains", "typeGroup": "COMMON"},
        )

    def detach_others(self, asset_id: dict[str, str], keep: dict[str, str]) -> None:
        """Odpina od assetu encje spoza konfiguracji; urządzeniom usuwa dodany przez nas inactivityTimeout."""
        for rel in self.related(asset_id):
            to = rel["to"]
            if to["id"] == keep["id"]:
                continue
            name = rel.get("toName", to["id"])
            self.write(
                f"odpięcie „{name}” od assetu", "DELETE", "/api/v2/relation",
                fromId=asset_id["id"], fromType="ASSET", relationType="Contains",
                toId=to["id"], toType=to["entityType"],
            )
            if to["entityType"] == "DEVICE" and self.server_attribute(to, "inactivityTimeout") is not None:
                self.write(f"usunięcie inactivityTimeout z „{name}”", "DELETE",
                           f"/api/plugins/telemetry/DEVICE/{to['id']}/SERVER_SCOPE", keys="inactivityTimeout")

    def server_attribute(self, entity_id: dict[str, str], key: str) -> Any:
        if is_new(entity_id):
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

    def alarm_rules(self, asset_id: dict[str, str]) -> list[dict[str, Any]]:
        if is_new(asset_id):
            return []
        return self.tb.get(f"/api/alarm/rules/ASSET/{asset_id['id']}", pageSize=100, page=0)["data"]

    def ensure_calculated_field(
        self, entity_id: dict[str, str], name: str, cf_type: str, configuration: dict[str, Any]
    ) -> None:
        # W 4.4 reguły alarmów (typ ALARM) mają własne endpointy i nie są na liście pól obliczeniowych
        if cf_type == "ALARM":
            base, candidates = "/api/alarm/rule", self.alarm_rules(entity_id)
        else:
            base = "/api/calculatedField"
            candidates = [] if is_new(entity_id) else self.tb.get(
                f"/api/calculatedField/{entity_id['entityType']}/{entity_id['id']}", pageSize=100, page=0
            )["data"]
        existing = next((cf for cf in candidates if cf["name"] == name), None)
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

    def remove_obsolete_alarm_rules(self, asset_id: dict[str, str]) -> None:
        for rule in self.alarm_rules(asset_id):
            if rule["name"] not in OBSOLETE_ALARM_RULES:
                continue
            active = self.tb.get(f"/api/alarm/ASSET/{asset_id['id']}", pageSize=100, page=0,
                                 searchStatus="ACTIVE", textSearch=rule["name"])["data"]
            for alarm in (a for a in active if a["type"] == rule["name"]):
                self.write(f"wygaszenie alarmu „{alarm['type']}”", "POST", f"/api/alarm/{alarm['id']['id']}/clear")
            self.write(f"usunięcie starej reguły alarmu „{rule['name']}”", "DELETE",
                       f"/api/alarm/rule/{rule['id']['id']}")


def default_alert_config(config: AlertConfig, existing: Any, renormalize: bool, now_ms: int) -> dict[str, Any]:
    """Parametry z config.yaml; `baseline_since` z istniejącego atrybutu jest zachowywane, chyba że
    go nie ma albo podano --renormalize (wtedy normalizacja od teraz)."""
    if isinstance(existing, str):
        existing = json.loads(existing)
    since = (existing or {}).get("nodes", {}).get("n1", {}).get("baseline_since")
    return {
        "baseline_n": config.baseline_n,
        "median_window": config.median_window,
        "ewma_alpha": config.ewma_alpha,
        "angle_threshold_deg": config.angle_threshold_deg,
        "confirm_count": config.confirm_count,
        "direction_ratio": config.direction_ratio,
        "hysteresis_ratio": config.hysteresis_ratio,
        "axes": f"θx = {AXIS_KEYS['x']}, θy = {AXIS_KEYS['y']}",
        "nodes": {
            "n1": {
                # None: alarm przy przechyle w dowolnym kierunku
                "alpha_deg": SENSOR.alpha_deg,
                "baseline_since": now_ms if since is None or renormalize else since,
            }
        },
    }


def own_attribute(key: str, default: str | None = None) -> dict[str, Any]:
    arg: dict[str, Any] = {"refEntityKey": {"key": key, "type": "ATTRIBUTE", "scope": "SERVER_SCOPE"}}
    if default is not None:
        arg["defaultValue"] = default
    return arg


def active_argument(sensor_id: dict[str, str]) -> dict[str, Any]:
    return {
        "refEntityId": sensor_id,
        "refEntityKey": {"key": "active", "type": "ATTRIBUTE", "scope": "SERVER_SCOPE"},
        "defaultValue": "true",
    }


def common_arguments(sensor_id: dict[str, str]) -> dict[str, Any]:
    args: dict[str, Any] = {
        f"n1_{axis}": {
            "refEntityId": sensor_id,
            "refEntityKey": {"key": key, "type": "TS_ROLLING"},
            "limit": ROLLING_LIMIT,
            "timeWindow": ROLLING_WINDOW_MS,
        }
        for axis, key in AXIS_KEYS.items()
    }
    args["alert_config"] = own_attribute("alert_config")
    args["baselines"] = own_attribute("baselines", "{}")
    return args


def level_field_config(sensor_id: dict[str, str]) -> dict[str, Any]:
    arguments = common_arguments(sensor_id)
    arguments["n1_active"] = active_argument(sensor_id)
    return {
        "type": "SCRIPT",
        "arguments": arguments,
        "expression": load_script("site_level.tbel"),
        "output": {
            "type": "TIME_SERIES",
            # processCfs: wynik ma uruchamiać regułę alarmu, która czyta site_level
            "strategy": {"type": "IMMEDIATE", "saveTimeSeries": True, "saveLatest": True,
                         "sendWsUpdate": True, "processCfs": True},
        },
    }


def baseline_field_config(sensor_id: dict[str, str]) -> dict[str, Any]:
    return {
        "type": "SCRIPT",
        "arguments": common_arguments(sensor_id),
        "expression": load_script("baseline.tbel"),
        "output": {
            "type": "ATTRIBUTES",
            "scope": "SERVER_SCOPE",
            # processCfs: nowa baza ma od razu przeliczyć pole poziomów
            "strategy": {"type": "IMMEDIATE", "saveAttribute": True, "sendWsUpdate": True,
                         "processCfs": True, "updateAttributesOnlyOnValueChange": True},
        },
    }


def tbel_rule(expression: str) -> dict[str, Any]:
    return {"condition": {"type": "SIMPLE", "expression": {"type": "TBEL", "expression": expression}}}


def alarm_config(arguments: dict[str, Any], create_rules: dict[str, str], clear_expression: str) -> dict[str, Any]:
    return {
        "type": "ALARM",
        "arguments": arguments,
        "createRules": {severity: tbel_rule(expr) for severity, expr in create_rules.items()},
        "clearRule": tbel_rule(clear_expression),
        "propagate": False,
    }


def configure(tb: ThingsBoard, site: str, inactivity_s: int, dry_run: bool, renormalize: bool) -> None:
    spec = SITES[site]
    c = Configurator(tb, dry_run)
    config = load_config()

    print(f"Asset i czujnik ({site}):")
    asset_id = c.ensure_asset(spec["asset"], ASSET_TYPE)
    if spec["sensor_kind"] == "asset":
        sensor_id = c.ensure_asset(spec["sensor"], TEST_SENSOR_TYPE)
    else:
        sensor_id = c.existing_device(spec["sensor"])
    c.ensure_relation(asset_id, sensor_id, spec["sensor"])
    c.detach_others(asset_id, sensor_id)

    print("Atrybuty:")
    existing = c.server_attribute(asset_id, "alert_config")
    alert_cfg = default_alert_config(config, existing, renormalize, int(time.time() * 1000))
    c.save_attributes(asset_id, {"alert_config": alert_cfg}, spec["asset"])
    since = datetime.fromtimestamp(alert_cfg["nodes"]["n1"]["baseline_since"] / 1000)
    print(f"    normalizacja od {since:%Y-%m-%d %H:%M:%S}{' (nowa)' if renormalize else ''}")
    if spec["sensor_kind"] == "asset":
        # Assety nie mają stanu aktywności; w teście `active` ustawia się ręcznie
        if c.server_attribute(sensor_id, "active") is None:
            c.save_attributes(sensor_id, {"active": True}, spec["sensor"])
    else:
        c.save_attributes(sensor_id, {"inactivityTimeout": inactivity_s * 1000}, spec["sensor"])

    print("Pola obliczeniowe i reguły alarmów:")
    c.ensure_calculated_field(asset_id, CF_BASELINE, "SCRIPT", baseline_field_config(sensor_id))
    c.ensure_calculated_field(asset_id, CF_LEVEL, "SCRIPT", level_field_config(sensor_id))
    site_level = {"site_level": {"refEntityKey": {"key": "site_level", "type": "TS_LATEST"}, "defaultValue": "0"}}
    c.ensure_calculated_field(
        asset_id, CF_ALARM_TILT, "ALARM",
        alarm_config(site_level, {"WARNING": "return site_level >= 1;"}, "return site_level < 1;"),
    )
    # FAULT bezpośrednio z `active`, a nie z pola poziomów: to pole nie liczy się, gdy brak danych
    c.ensure_calculated_field(
        asset_id, CF_ALARM_FAULT, "ALARM",
        alarm_config({"n1_active": active_argument(sensor_id)},
                     {"MINOR": "return n1_active == false;"}, "return n1_active != false;"),
    )
    c.remove_obsolete_alarm_rules(asset_id)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--site", choices=sorted(SITES), required=True)
    parser.add_argument("--dry-run", action="store_true", help="tylko pokaż, co zostałoby zapisane")
    parser.add_argument("--inactivity-s", type=int, help="inactivityTimeout czujnika [s] (domyślnie 3 interwały)")
    parser.add_argument("--renormalize", action="store_true",
                        help="nowa normalizacja od teraz (np. po przestawieniu czujnika)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    config = load_config()
    inactivity_s = args.inactivity_s or config.fault_missed_intervals * config.interval_s
    try:
        configure(ThingsBoard(), args.site, inactivity_s, args.dry_run, args.renormalize)
    except TbError as e:
        print(f"Błąd ThingsBoard: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
