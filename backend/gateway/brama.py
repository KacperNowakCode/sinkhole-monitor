#!/usr/bin/env python3
"""Bramka Raspberry Pi: odbiornik LoPy (USB) -> ThingsBoard Cloud (Gateway API).

Odbiornik wypisuje na USB jedną wiadomość JSON w linii, np.:
  {"nr": 67, "ok": true, "ax": 0.756, ..., "change": 0.05, "rssi": -15, "snr": 7.0}
  {"nr": 45, "ok": false, "error": "brak odczytu akcelerometru", "rssi": -28, "snr": 6.0}
  {"status": "missed", "misses": 2}
Wszystkie linie, które nie zaczynają się od "{", są pomijane.
"""

from __future__ import annotations

import os
import json
import time
import random
import logging

from tb_gateway_mqtt import TBGatewayMqttClient

# ----- KONFIGURACJA -----

TB_HOST = os.environ.get("TB_HOST", "mqtt.eu.thingsboard.cloud")
TOKEN = os.environ.get("TB_TOKEN")

PORT = os.environ.get("TB_PORT", "/dev/ttyACM0")
BAUD = 115200

SIMULATE = os.environ.get("TB_SIMULATE", "1") == "1"

# TODO: docelowo ramka z LoPy powinna zawierać numer węzła, żeby bramka
#       mogła obsłużyć wiele węzłów. Na razie ramka nie ma identyfikatora
#       ("nr" to numer pobudki, NIE numer węzła), więc nazwę węzła bierzemy
#       z konfiguracji.
NODE = os.environ.get("TB_NODE", "Wezel 1")

RECONNECT_DELAY = 5  # s, przerwa przed ponownym otwarciem portu USB

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("brama")

if not TOKEN:
    raise SystemExit("Brak tokenu TB_TOKEN!")

# ------------------------

gw = TBGatewayMqttClient(TB_HOST, username=TOKEN)
gw.connect()

_connected = set()

# Pola pomiaru: nazwa w JSON z LoPy -> nazwa w ThingsBoard.
# "change" wysyłamy jako "zmiana", żeby nie psuć istniejących wykresów.
MEASUREMENT_FIELDS = {
    "ax": "ax", "ay": "ay", "az": "az", "g": "g",
    "roll": "roll", "pitch": "pitch", "tilt": "tilt",
    "change": "zmiana",
}
RADIO_FIELDS = ("rssi", "snr")


def publish(m: dict):
    dev = m["node_id"]

    if dev not in _connected:
        gw.gw_connect_device(dev)
        _connected.add(dev)
        log.info("Polaczono urzadzenie: %s", dev)

    telemetry = {
        k: v for k, v in m.items()
        if k not in ("node_id", "ts") and v is not None
    }

    gw.gw_send_telemetry(dev, {
        "ts": m["ts"],
        "values": telemetry,
    })


def from_lopy_line(line: str) -> dict | None:
    """Zamienia linię JSON z odbiornika na słownik telemetrii.

    Zwraca None dla linii, które nie są wiadomością JSON (log startu,
    komunikaty "#", "Czekam na wiadomosci..." itp.) albo są uszkodzone.
    Wynik ma pole "kind": "measurement", "sensor_error" albo "missed".
    """
    if not line.startswith("{"):
        return None

    try:
        d = json.loads(line)
    except ValueError:
        log.warning("Uszkodzona linia JSON (pomijam): %r", line)
        return None

    if not isinstance(d, dict):
        return None

    # Węzeł nie ma zegara - znacznik czasu nadajemy w chwili odbioru (ms).
    m = {"node_id": NODE, "ts": int(time.time() * 1000)}

    try:
        # 3. Zgubiony pakiet: {"status": "missed", "misses": 2}
        if "status" in d:
            m["kind"] = "missed"
            m["misses"] = int(d.get("misses", 0))
            return m

        if "nr" not in d:
            log.warning("Linia JSON bez pola 'nr' (pomijam): %r", line)
            return None

        m["seq"] = int(d["nr"])  # numer pobudki, NIE numer węzła
        m["ok"] = bool(d.get("ok", False))
        for key in RADIO_FIELDS:
            if d.get(key) is not None:
                m[key] = float(d[key])

        # 1. Poprawny pomiar
        if m["ok"]:
            m["kind"] = "measurement"
            for src, dst in MEASUREMENT_FIELDS.items():
                if d.get(src) is not None:
                    m[dst] = float(d[src])
            return m

        # 2. Błąd czujnika: brak pól pomiarowych, jest opis błędu
        m["kind"] = "sensor_error"
        m["error"] = str(d.get("error", "nieznany blad czujnika"))
        return m

    except (ValueError, TypeError) as e:
        log.warning("Blad parsowania linii %r: %s", line, e)
        return None


def handle(m: dict, state: dict):
    """Loguje wiadomość, wykrywa przerwy w numeracji i wysyła do ThingsBoard."""
    kind = m.pop("kind")

    if kind == "missed":
        log.warning("Odbiornik zglasza zgubione pakiety: misses=%d", m["misses"])
    else:
        last = state.get("last_seq")
        if last is not None and m["seq"] > last + 1:
            log.warning("Przerwa w numeracji: nr %d -> %d", last, m["seq"])
        state["last_seq"] = m["seq"]

        if kind == "sensor_error":
            log.warning("Blad czujnika w wezle: nr=%d (%s)", m["seq"], m["error"])

    try:
        publish(m)
        if kind == "measurement":
            log.info("Wyslano: %s nr=%d zmiana=%s rssi=%s",
                     m["node_id"], m["seq"], m.get("zmiana"), m.get("rssi"))
        else:
            log.info("Wyslano (%s): %s", kind, m["node_id"])
    except Exception:
        log.exception("Blad wysylki do ThingsBoard")


def run_real():
    import serial

    state = {}

    while True:
        try:
            with serial.Serial(PORT, BAUD, timeout=1) as ser:
                log.info("Slucham %s @ %d...", PORT, BAUD)

                while True:
                    line = ser.readline().decode("utf-8", "replace").strip()
                    if not line:
                        continue

                    log.debug("Odebrano: %s", line)
                    m = from_lopy_line(line)
                    if m is None:
                        continue  # log startu, komunikaty "#" itp.

                    log.info("Odebrano: %s", line)
                    handle(m, state)

        except serial.SerialException as e:
            log.error("Blad portu %s: %s. Ponowna proba za %d s.",
                      PORT, e, RECONNECT_DELAY)
            time.sleep(RECONNECT_DELAY)


def run_sim():
    """Generuje linie w tym samym formacie co odbiornik i przepuszcza je przez parser."""
    log.info("TRYB SYMULACJI - dane co 3 sekundy (wezel: %s)", NODE)
    state = {}
    nr = 0

    while True:
        nr += 1
        roll = random.uniform(-180, 180)
        if random.random() < 0.05:
            d = {"status": "missed", "misses": 1}
        elif random.random() < 0.05:
            d = {"nr": nr, "ok": False, "error": "brak odczytu akcelerometru",
                 "rssi": random.randint(-60, -10), "snr": round(random.uniform(3, 9), 1)}
        else:
            ax, ay, az = (round(random.uniform(-1, 1), 3) for _ in range(3))
            d = {
                "nr": nr, "ok": True, "ax": ax, "ay": ay, "az": az,
                "g": round((ax ** 2 + ay ** 2 + az ** 2) ** 0.5, 3),
                "roll": round(roll, 2),
                "pitch": round(random.uniform(-90, 90), 2),
                "tilt": round(random.uniform(0, 180), 2),
                "change": round(random.uniform(0, 5), 2),
                "rssi": random.randint(-60, -10),
                "snr": round(random.uniform(3, 9), 1),
            }

        m = from_lopy_line(json.dumps(d))
        if m:
            handle(m, state)

        time.sleep(3)


if __name__ == "__main__":
    try:
        run_sim() if SIMULATE else run_real()

    except KeyboardInterrupt:
        log.info("Koniec.")

    finally:
        gw.disconnect()
