#!/usr/bin/env python3
"""Bramka Raspberry Pi: odbiornik LoPy (USB) -> ThingsBoard Cloud (Gateway API)."""

from __future__ import annotations

import os
import re
import time
import random
import logging

from tb_gateway_mqtt import TBGatewayMqttClient

# ----- KONFIGURACJA -----

TB_HOST = os.environ.get("TB_HOST", "mqtt.eu.thingsboard.cloud")
TOKEN = os.environ.get("TB_TOKEN")

PORT = os.environ.get("TB_PORT", "/dev/ttyUSB0")
BAUD = 115200

SIMULATE = os.environ.get("TB_SIMULATE", "1") == "1"

# TODO: docelowo ramka z LoPy powinna zawierać numer węzła (np. "n=3"),
#       żeby bramka mogła obsłużyć wiele węzłów. Na razie ramka nie ma
#       identyfikatora, więc nazwę węzła bierzemy z konfiguracji.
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

# Linia pomiaru, np.:
# #2 ax=-0.322 ay=-0.802 az=-0.157 |g|=0.878 | roll=-101.08 pitch=21.49 tilt=100.30 | zmiana=109.88
# Po "=" mogą wystąpić spacje, liczby mogą być ujemne.
def _num(name: str) -> str:
    """Liczba (może być ujemna) z dowolną liczbą spacji przed nią."""
    return rf"\s*(?P<{name}>-?\d+(?:\.\d+)?)"


LINE_RE = re.compile(
    r"^#(?P<seq>\d+)\s+"
    r"ax=" + _num("ax") + r"\s+"
    r"ay=" + _num("ay") + r"\s+"
    r"az=" + _num("az") + r"\s+"
    r"\|g\|=" + _num("g") + r"\s*\|\s*"
    r"roll=" + _num("roll") + r"\s+"
    r"pitch=" + _num("pitch") + r"\s+"
    r"tilt=" + _num("tilt") + r"\s*\|\s*"
    r"zmiana=" + _num("zmiana") + r"\s*$"
)

FLOAT_FIELDS = ("ax", "ay", "az", "g", "roll", "pitch", "tilt", "zmiana")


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
    """Zamienia linię pomiaru z LoPy na słownik telemetrii.

    Zwraca None dla linii, które nie są pomiarem (start, WHO_AM_I, puste...).
    """
    match = LINE_RE.match(line)
    if not match:
        return None

    try:
        m = {k: float(match.group(k)) for k in FLOAT_FIELDS}
        m["seq"] = int(match.group("seq"))  # numer pobudki, NIE numer węzła
    except (ValueError, TypeError) as e:
        log.warning("Blad parsowania linii %r: %s", line, e)
        return None

    m["node_id"] = NODE
    # Węzeł nie ma zegara - znacznik czasu nadajemy w chwili odbioru (ms).
    m["ts"] = int(time.time() * 1000)
    return m


def run_real():
    import serial

    last_seq = None

    while True:
        try:
            with serial.Serial(PORT, BAUD, timeout=1) as ser:
                log.info("Slucham %s @ %d...", PORT, BAUD)

                while True:
                    line = ser.readline().decode("utf-8", "ignore").strip()
                    if not line:
                        continue

                    log.debug("Odebrano: %s", line)
                    m = from_lopy_line(line)

                    if m is None:
                        # Linie startowe / diagnostyczne - pomijamy.
                        if line.startswith("#"):
                            log.warning("Nie rozpoznano linii pomiaru: %r", line)
                        continue

                    log.info("Odebrano pomiar: %s", line)
                    if last_seq is not None and m["seq"] > last_seq + 1:
                        log.warning("Zgubione pomiary: seq %d -> %d",
                                    last_seq, m["seq"])
                    last_seq = m["seq"]

                    try:
                        publish(m)
                        log.info("Wyslano: %s seq=%d zmiana=%.2f",
                                 m["node_id"], m["seq"], m["zmiana"])
                    except Exception:
                        log.exception("Blad wysylki do ThingsBoard")

        except serial.SerialException as e:
            log.error("Blad portu %s: %s. Ponowna proba za %d s.",
                      PORT, e, RECONNECT_DELAY)
            time.sleep(RECONNECT_DELAY)


def run_sim():
    log.info("TRYB SYMULACJI - dane co 3 sekundy (wezel: %s)", NODE)
    seq = 0

    while True:
        seq += 1
        ax = round(random.uniform(-1, 1), 3)
        ay = round(random.uniform(-1, 1), 3)
        az = round(random.uniform(-1, 1), 3)

        m = {
            "node_id": NODE,
            "ts": int(time.time() * 1000),
            "ax": ax,
            "ay": ay,
            "az": az,
            "g": round((ax ** 2 + ay ** 2 + az ** 2) ** 0.5, 3),
            "roll": round(random.uniform(-180, 180), 2),
            "pitch": round(random.uniform(-90, 90), 2),
            "tilt": round(random.uniform(0, 180), 2),
            "zmiana": round(random.uniform(0, 5), 2),
            "seq": seq,
        }

        try:
            publish(m)
            log.info("Wyslano: %s seq=%d zmiana=%.2f",
                     m["node_id"], m["seq"], m["zmiana"])
        except Exception:
            log.exception("Blad wysylki do ThingsBoard")

        time.sleep(3)


if __name__ == "__main__":
    try:
        run_sim() if SIMULATE else run_real()

    except KeyboardInterrupt:
        log.info("Koniec.")

    finally:
        gw.disconnect()
