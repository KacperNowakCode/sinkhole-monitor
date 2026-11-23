import pytest
from helpers import BASELINE_N, INTERVAL_S, NODES, NOW, T0, calm, series, step, toward

from backend.alerts import AlertConfig, AlertLevel, evaluate, load_config

N = AlertLevel.NORMAL
C = AlertLevel.CAUTION
W = AlertLevel.WARNING
F = AlertLevel.FAULT


@pytest.fixture
def config() -> AlertConfig:
    return load_config()


def run(config: AlertConfig, *node_series: list[dict]) -> dict[str, AlertLevel]:
    measurements = [m for s in node_series for m in s]
    return evaluate(measurements, NODES, config, now=NOW)


# 1
def test_all_calm_is_normal(config: AlertConfig) -> None:
    levels = run(config, series("n1"), series("n2"), series("ref"))
    assert levels == {"n1": N, "n2": N, "ref": N}


# 2
def test_node1_tilting_toward_sink_is_caution(config: AlertConfig) -> None:
    levels = run(config, series("n1", *toward("n1", 1.5)), series("n2"), series("ref"))
    assert levels == {"n1": C, "n2": N, "ref": N}


# 3
def test_both_nodes_tilting_toward_sink_is_warning(config: AlertConfig) -> None:
    levels = run(
        config,
        series("n1", *toward("n1", 1.5)),
        series("n2", *toward("n2", 1.0)),
        series("ref"),
    )
    assert levels == {"n1": W, "n2": W, "ref": N}


# 4
def test_common_tilt_including_reference_is_normal(config: AlertConfig) -> None:
    # Ten sam ruch w osiach X/Y każdego węzła (np. temperatura, osiadanie całego terenu)
    dx, dy = step(1.5), step(0.4, phase=2)
    levels = run(config, series("n1", dx, dy), series("n2", dx, dy), series("ref", dx, dy))
    assert levels == {"n1": N, "n2": N, "ref": N}


# 5
@pytest.mark.parametrize(
    ("dx", "dy"),
    [
        pytest.param(calm(), step(1.5, phase=2), id="sideways"),
        pytest.param(step(-1.5), calm(phase=2), id="away-from-sink"),
    ],
)
def test_tilt_not_toward_sink_is_normal(
    config: AlertConfig, dx: list[float], dy: list[float]
) -> None:
    levels = run(config, series("n1", dx, dy), series("n2"), series("ref"))
    assert levels == {"n1": N, "n2": N, "ref": N}


# 6
def test_single_spike_is_normal(config: AlertConfig) -> None:
    # Skok w ostatnim pomiarze: najgorszy przypadek, bo nie ma po nim nic do „uspokojenia”
    dx = calm()
    dx[-1] += 5.0
    levels = run(config, series("n1", dx), series("n2"), series("ref"))
    assert levels == {"n1": N, "n2": N, "ref": N}


# 7
def test_node_that_stopped_sending_is_fault(config: AlertConfig) -> None:
    stopped = series("n2")[:BASELINE_N]  # ostatni pomiar 10 interwałów przed `now`
    levels = run(config, series("n1"), stopped, series("ref"))
    assert levels == {"n1": N, "n2": F, "ref": N}


def test_node_without_any_data_is_fault(config: AlertConfig) -> None:
    levels = run(config, series("n1"), series("ref"))
    assert levels == {"n1": N, "n2": F, "ref": N}


def test_fault_does_not_block_caution_on_other_node(config: AlertConfig) -> None:
    levels = run(config, series("n1", *toward("n1", 1.5)), series("ref"))
    assert levels == {"n1": C, "n2": F, "ref": N}


def test_missing_reference_makes_all_nodes_fault(config: AlertConfig) -> None:
    levels = run(config, series("n1", *toward("n1", 1.5)), series("n2"))
    assert levels == {"n1": F, "n2": F, "ref": F}


# Histereza: poziom 1 gaśnie dopiero poniżej 70% progu (0.35° przy progu 0.5°)
def _profile(*segments: tuple[int, float]) -> list[float]:
    """Zmiana kąta odcinkami (liczba pomiarów, wartość) plus szum."""
    values = [v for count, v in segments for _ in range(count)]
    return [v + n for v, n in zip(values, calm(len(values)))]


def _run_profile(config: AlertConfig, dx: list[float]) -> dict[str, AlertLevel]:
    n = len(dx)
    measurements = [
        *series("n1", dx, calm(n, phase=2)),
        *series("n2", calm(n), calm(n, phase=2)),
        *series("ref", calm(n), calm(n, phase=2)),
    ]
    return evaluate(measurements, NODES, config, now=T0 + (n - 1) * INTERVAL_S)


@pytest.mark.parametrize(
    ("after", "expected"),
    [
        pytest.param(0.42, C, id="holds-above-70pct"),
        pytest.param(0.20, N, id="clears-below-70pct"),
    ],
)
def test_hysteresis_after_tilt(config: AlertConfig, after: float, expected: AlertLevel) -> None:
    dx = _profile((BASELINE_N, 0.0), (10, 1.5), (20, after))
    assert _run_profile(config, dx)["n1"] is expected


def test_hysteresis_does_not_raise_below_threshold(config: AlertConfig) -> None:
    dx = _profile((BASELINE_N, 0.0), (30, 0.42))
    assert _run_profile(config, dx)["n1"] is N


def test_angle_near_180_is_not_a_tilt(config: AlertConfig) -> None:
    # Oś θx krąży wokół ±180° (179.99°, −179.99°), potem węzeł przechyla się o 0.2° (poniżej progu).
    # Mediana surowych wartości dałaby bazę 0° i zmianę 179.8°, czyli fałszywy alarm
    dx = [179.99 if i % 2 else -179.99 for i in range(BASELINE_N)] + [179.8] * 10
    n = len(dx)
    measurements = [*series("n1", dx, calm(n)), *series("n2", calm(n), calm(n)), *series("ref", calm(n), calm(n))]
    levels = evaluate(measurements, NODES, config, now=T0 + (n - 1) * INTERVAL_S)
    assert levels == {"n1": N, "n2": N, "ref": N}
