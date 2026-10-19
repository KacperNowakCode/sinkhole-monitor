import pytest
from helpers import BASELINE_N, NODES, NOW, calm, series, step, toward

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
