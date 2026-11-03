#!/usr/bin/env python3
"""Odtwarza dane z symulatora krok po kroku przez logikę alarmów i porównuje wynik z prawdą.

Dane z sim/sinkhole_model.py są podawane do backend/alerts.evaluate() tak, jakby
przychodziły na RPi na żywo. Logika alarmów nie jest tu zmieniana; parametry bierze
z backend/alerts/config.yaml.

  python sim/replay_alerts.py sim/results/data_A_rain.csv
  python sim/replay_alerts.py sim/results/data_A_dry.csv --every 30

Wymaga plików nodes_*.csv i truth_*.csv obok pliku data_*.csv (tworzy je sinkhole_model.py).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from typing import Any

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from backend.alerts import AlertLevel, NodeConfig, evaluate, load_config  # noqa: E402

LEVEL_VALUE = {AlertLevel.NORMAL: 0, AlertLevel.CAUTION: 1, AlertLevel.WARNING: 2, AlertLevel.FAULT: -1}
LEVEL_NAME = {0: "NORMAL", 1: "CAUTION", 2: "WARNING", -1: "FAULT"}


def read_csv(path: str) -> list[dict[str, str]]:
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def to_measurement(row: dict[str, str]) -> dict[str, Any]:
    """Wiersz CSV -> rekord pomiaru w formacie z docs/data-format.md."""
    return {
        "node_id": row["node_id"],
        "ts": int(row["ts"]),
        "theta_x": float(row["theta_x"]),
        "theta_y": float(row["theta_y"]),
        "temp_mcp": float(row["temp_mcp"]),
        "temp_mpu": float(row["temp_mpu"]) if row["temp_mpu"] else None,
        "n_samples": int(row["n_samples"]),
    }


def fmt_day(ts: int, ts0: int) -> str:
    return f"dzień {(ts - ts0) / 86400:5.2f}"


def main() -> None:
    ap = argparse.ArgumentParser(description="Odtwarzanie danych z symulatora przez evaluate()")
    ap.add_argument("data", help="plik data_*.csv z sim/sinkhole_model.py")
    ap.add_argument("--every", type=int, default=60, help="co ile minut wywołać evaluate()")
    args = ap.parse_args()

    folder, name = os.path.split(args.data)
    tag = name.removeprefix("data_").removesuffix(".csv")
    node_rows = read_csv(os.path.join(folder, f"nodes_{tag}.csv"))
    truth = read_csv(os.path.join(folder, f"truth_{tag}.csv"))
    measurements = sorted((to_measurement(r) for r in read_csv(args.data)), key=lambda m: m["ts"])

    nodes = [NodeConfig(r["node_id"], r["is_reference"] == "True", float(r["alpha_deg"])) for r in node_rows]
    if sum(n.is_reference for n in nodes) != 1:
        sys.exit("evaluate() wymaga dokładnie jednego węzła referencyjnego: uruchom model bez --all-nodes")
    config = load_config()

    ts_all = np.array([m["ts"] for m in measurements])
    ts0 = int(ts_all[0])
    # start po pierwszym interwale, gdy każdy węzeł zdążył już coś nadać
    checkpoints = np.arange(ts0 + config.interval_s, ts_all[-1] + 1, args.every * 60)
    levels: dict[str, list[int]] = {n.node_id: [] for n in nodes}
    for now in checkpoints:
        k = int(np.searchsorted(ts_all, now, side="right"))
        for node_id, level in evaluate(measurements[:k], nodes, config, int(now)).items():
            levels[node_id].append(LEVEL_VALUE[level])

    # --- podsumowanie ---
    print(f"Plik {name}: {len(measurements)} rekordów, evaluate() co {args.every} min "
          f"({len(checkpoints)} wywołań)\n")
    print("Pierwsze wejście na poziom:")
    for node_id, values in levels.items():
        arr = np.array(values)
        firsts = [f"{LEVEL_NAME[v]} {fmt_day(int(checkpoints[np.flatnonzero(arr == v)[0]]), ts0)}"
                  for v in (1, 2, -1) if (arr == v).any()]
        print(f"  {node_id:4s}: {', '.join(firsts) or 'cały czas NORMAL'}")

    measuring = [n for n in nodes if not n.is_reference]
    print("\nPrawda (węzły pomiarowe):")
    for n in measuring:
        rows = [r for r in truth if r["node_id"] == n.node_id]
        tilt0 = float(rows[0]["true_tilt_deg"])
        moved = next((r for r in rows if float(r["true_tilt_deg"]) - tilt0 > config.angle_threshold_deg), None)
        fallen = next((r for r in rows if r["true_pile_fallen"] == "1"), None)
        print(f"  {n.node_id:4s}: nachylenie > próg ({config.angle_threshold_deg}°) od "
              f"{fmt_day(int(moved['ts']), ts0) if moved else '-'}, "
              f"pal upadł {fmt_day(int(fallen['ts']), ts0) if fallen else '-'}")

    # --- wykres ---
    fig, ax = plt.subplots(len(measuring) + 1, 1, figsize=(11, 2.6 * (len(measuring) + 1)), sharex=True)
    for i, n in enumerate(measuring):
        rows = [r for r in truth if r["node_id"] == n.node_id]
        t_d = (np.array([int(r["ts"]) for r in rows]) - ts0) / 86400
        tilt = np.array([float(r["true_tilt_deg"]) for r in rows])
        ax[i].plot(t_d, tilt - tilt[0], color="tab:red", label="prawdziwa zmiana nachylenia")
        ax[i].axhline(config.angle_threshold_deg, color="gray", ls="--", lw=0.8, label="próg")
        for r in rows:
            if r["true_collapse"] == "1":
                ax[i].axvline((int(r["ts"]) - ts0) / 86400, color="red", alpha=0.2)
        ax[i].set_ylim(-0.5, 8)
        ax[i].set_ylabel("Δθ ku lejowi [°]")
        ax[i].set_title(f"{n.node_id}: prawda (czerwone linie = obrywy w tym kierunku)")
        ax[i].legend(fontsize=8, loc="upper left")
        ax[i].grid(alpha=0.3)
    for n in measuring:
        ax[-1].step((checkpoints - ts0) / 86400, levels[n.node_id], where="post", label=n.node_id)
    ax[-1].set_yticks([-1, 0, 1, 2], ["FAULT", "NORMAL", "CAUTION", "WARNING"])
    ax[-1].set_title("Poziom alarmu z evaluate()")
    ax[-1].set_xlabel("czas [dni]")
    ax[-1].legend(fontsize=8)
    ax[-1].grid(alpha=0.3)
    fig.tight_layout()
    png = os.path.join(folder, f"alerts_{tag}.png")
    fig.savefig(png, dpi=130)

    with open(os.path.join(folder, f"alerts_{tag}.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["ts", *levels])
        for j, now in enumerate(checkpoints):
            writer.writerow([int(now)] + [LEVEL_NAME[levels[nid][j]] for nid in levels])
    print(f"\nZapisano {png} i alerts_{tag}.csv")


if __name__ == "__main__":
    main()
