"""Prototyp z jednym czujnikiem: bez referencji, alarm przy przechyle w dowolnym kierunku."""

import pytest
from helpers import BASELINE_N, INTERVAL_S, T0, TOTAL, calm, series, step

from backend.alerts import AlertConfig, AlertLevel, NodeConfig, evaluate, load_config

N = AlertLevel.NORMAL
C = AlertLevel.CAUTION
F = AlertLevel.FAULT
SINGLE = [NodeConfig("n1", is_reference=False, alpha_deg=None)]


@pytest.fixture
def config() -> AlertConfig:
    return load_config()


def level(config: AlertConfig, dx: list[float], dy: list[float], now: int | None = None) -> AlertLevel:
    now = now if now is not None else T0 + (len(dx) - 1) * INTERVAL_S
    return evaluate(series("n1", dx, dy), SINGLE, config, now)["n1"]


def test_calm_is_normal(config: AlertConfig) -> None:
    assert level(config, calm(), calm(phase=2)) is N


@pytest.mark.parametrize(
    ("dx", "dy"),
    [
        pytest.param(step(1.5), calm(phase=2), id="+x"),
        pytest.param(step(-1.5), calm(phase=2), id="-x"),
        pytest.param(calm(), step(-1.5, phase=2), id="-y"),
        pytest.param(step(0.5), step(0.5, phase=2), id="diagonal-0.71deg"),
    ],
)
def test_tilt_in_any_direction_is_caution(config: AlertConfig, dx: list[float], dy: list[float]) -> None:
    assert level(config, dx, dy) is C


def test_small_tilt_is_normal(config: AlertConfig) -> None:
    assert level(config, step(0.3), calm(phase=2)) is N


def test_single_spike_is_normal(config: AlertConfig) -> None:
    dx = calm()
    dx[-1] += 5.0
    assert level(config, dx, calm(phase=2)) is N


def test_normalization_period_is_normal(config: AlertConfig) -> None:
    # Mniej niż N pomiarów: baza jeszcze nie istnieje, nawet duże wartości nie alarmują
    n = BASELINE_N - 1
    assert level(config, [30.0] * n, [30.0] * n) is N


def test_stopped_sending_is_fault(config: AlertConfig) -> None:
    now = T0 + (TOTAL + 10) * INTERVAL_S
    assert level(config, step(1.5), calm(phase=2), now=now) is F


def test_no_data_is_fault(config: AlertConfig) -> None:
    assert evaluate([], SINGLE, config, T0)["n1"] is F


@pytest.mark.parametrize(("after", "expected"), [(0.42, C), (0.20, N)], ids=["holds", "clears"])
def test_hysteresis(config: AlertConfig, after: float, expected: AlertLevel) -> None:
    values = [0.0] * BASELINE_N + [1.5] * 10 + [after] * 20
    dx = [v + n for v, n in zip(values, calm(len(values)))]
    assert level(config, dx, calm(len(values), phase=2)) is expected
