#!/usr/bin/env python3
"""
Przekaznik: odbiera dane z odbiornika LoPy przez USB i wysyla je do ThingsBoard
(Raspberry Pi jako brama). Do testow bez sprzetu wlacz tryb symulacji: SIMULATE = True.

Instalacja bibliotek (w srodowisku .venv projektu):
    .venv/bin/pip install tb-mqtt-client pyserial

Uruchomienie:
    .venv/bin/python brama.py
"""
import os
import json
import time
import random

from tb_gateway_mqtt import TBGatewayMqttClient

# ----- USTAWIENIA -----
# WAZNE: tokenu NIE wpisujemy w kodzie i NIE commitujemy do repo.
# Podajemy go przez zmienna srodowiskowa przy uruchomieniu, np.:
#     TB_TOKEN=xxxxxxxx .venv/bin/python brama.py
TB_HOST  = os.environ.get("TB_HOST", "thingsboard.cloud")  # adres, pod ktorym logujesz sie w przegladarce
TOKEN    = os.environ.get("TB_TOKEN")                      # Access token bramy (ze zmiennej srodowiskowej)
PORT     = os.environ.get("TB_PORT", "/dev/ttyUSB0")       # port odbiornika LoPy (czasem /dev/ttyACM0)
BAUD     = 115200
SIMULATE = os.environ.get("TB_SIMULATE", "1") == "1"       # 1 = sztuczne dane do testow; 0 = prawdziwy LoPy
# ----------------------

if not TOKEN:
    raise SystemExit("Brak tokenu. Uruchom np.: TB_TOKEN=twoj_token .venv/bin/python brama.py")

gw = TBGatewayMqttClient(TB_HOST, username=TOKEN)
gw.connect()

_connected = set()


def publish(m: dict):
    """m musi miec klucze 'node_id' i 'ts' (sekundy) oraz dowolne pola pomiarowe."""
    dev = m["node_id"]
    if dev not in _connected:          # kazde urzadzenie zglaszamy do bramy raz
        gw.gw_connect_device(dev)
        _connected.add(dev)
    gw.gw_send_telemetry(dev, {
        "ts": m["ts"] * 1000,          # ThingsBoard oczekuje milisekund
        "values": {k: v for k, v in m.items() if k not in ("node_id", "ts")},
    })


def from_lopy_line(line: str) -> dict | None:
    """Zamienia jedna linie JSON od odbiornika na wiadomosc dla publish()."""
    if not line.startswith("{"):
        return None
    try:
        d = json.loads(line)
    except ValueError:
        return None
    return {
        "node_id": f"Wezel {d['n']}",
        "ts": int(time.time()),        # czas nadaje Pi w chwili odbioru
        "ax": d.get("ax"), "ay": d.get("ay"),
        "tm": d.get("tm"), "tg": d.get("tg"),
        "bat": d.get("bat"), "rssi": d.get("rssi"), "snr": d.get("snr"),
    }


def run_real():
    import serial
    ser = serial.Serial(PORT, BAUD, timeout=1)
    print(f"Slucham {PORT} @ {BAUD}...")
    while True:
        line = ser.readline().decode("utf-8", "ignore").strip()
        m = from_lopy_line(line)
        if m:
            publish(m)
            print("wyslano:", m["node_id"], m.get("ax"))


def run_sim():
    print("TRYB SYMULACJI - wysylam sztuczne dane co 3 s (Ctrl+C aby przerwac)")
    seq = 0
    while True:
        for n in (1, 2, 3):
            seq += 1
            m = {
                "node_id": f"Wezel {n}",
                "ts": int(time.time()),
                "ax": round(random.uniform(-1, 1), 2),
                "ay": round(random.uniform(-1, 1), 2),
                "tm": round(random.uniform(10, 14), 1),
                "bat": round(random.uniform(3.7, 4.1), 2),
            }
            publish(m)
            print("wyslano:", m["node_id"], m["ax"])
        time.sleep(3)


if __name__ == "__main__":
    try:
        run_sim() if SIMULATE else run_real()
    except KeyboardInterrupt:
        print("\nKoniec.")
    finally:
        gw.disconnect()
