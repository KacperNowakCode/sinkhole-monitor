"""Wczytywanie parametrów logiki alarmów z config.yaml."""

from __future__ import annotations

from dataclasses import dataclass, fields
from pathlib import Path

import yaml

DEFAULT_CONFIG_PATH = Path(__file__).with_name("config.yaml")


@dataclass(frozen=True)
class AlertConfig:
    baseline_n: int
    median_window: int
    ewma_alpha: float
    angle_threshold_deg: float
    confirm_count: int
    direction_ratio: float
    hysteresis_ratio: float
    interval_s: int
    fault_missed_intervals: int

    def __post_init__(self) -> None:
        if self.baseline_n < 1:
            raise ValueError("baseline_n must be >= 1")
        if self.median_window < 1:
            raise ValueError("median_window must be >= 1")
        if not 0 < self.ewma_alpha <= 1:
            raise ValueError("ewma_alpha must be in (0, 1]")
        if self.angle_threshold_deg <= 0:
            raise ValueError("angle_threshold_deg must be > 0")
        if self.confirm_count < 1:
            raise ValueError("confirm_count must be >= 1")
        if not 0 < self.direction_ratio <= 1:
            raise ValueError("direction_ratio must be in (0, 1]")
        if not 0 < self.hysteresis_ratio <= 1:
            raise ValueError("hysteresis_ratio must be in (0, 1]")
        if self.interval_s <= 0:
            raise ValueError("interval_s must be > 0")
        if self.fault_missed_intervals < 1:
            raise ValueError("fault_missed_intervals must be >= 1")


def load_config(path: Path | str | None = None) -> AlertConfig:
    """Wczytuje config.yaml (domyślnie ten obok modułu) i sprawdza komplet kluczy."""
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    with config_path.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    if not isinstance(raw, dict):
        raise ValueError(f"{config_path}: expected a mapping of parameters")

    expected = {f.name for f in fields(AlertConfig)}
    missing = expected - raw.keys()
    unknown = raw.keys() - expected
    if missing or unknown:
        raise ValueError(
            f"{config_path}: missing keys {sorted(missing)}, unknown keys {sorted(unknown)}"
        )
    return AlertConfig(**raw)
