import numpy as np
import pytest

from backend.alerts.filters import angle_baseline, baseline, ewma, rolling_median, wrap180


def test_baseline_uses_only_first_n_values() -> None:
    assert baseline([1.0, 3.0, 2.0, 100.0, 100.0], n=3) == 2.0


def test_baseline_requires_n_values() -> None:
    with pytest.raises(ValueError):
        baseline([1.0, 2.0], n=3)


def test_rolling_median_removes_single_spike() -> None:
    out = rolling_median([0.0, 0.0, 0.0, 9.0, 0.0, 0.0], window=5)
    np.testing.assert_allclose(out, 0.0)


def test_rolling_median_is_causal_with_short_start_window() -> None:
    np.testing.assert_allclose(rolling_median([1.0, 3.0, 5.0], window=5), [1.0, 2.0, 3.0])


def test_rolling_median_matches_naive_window() -> None:
    values = np.random.default_rng(0).normal(size=50)
    expected = [np.median(values[max(0, i - 4) : i + 1]) for i in range(values.size)]
    np.testing.assert_allclose(rolling_median(values, window=5), expected)


def test_rolling_median_shorter_than_window() -> None:
    np.testing.assert_allclose(rolling_median([2.0, 4.0], window=5), [2.0, 3.0])


def test_ewma() -> None:
    np.testing.assert_allclose(ewma([0.0, 1.0, 1.0], alpha=0.5), [0.0, 0.5, 0.75])


def test_ewma_empty() -> None:
    assert ewma([], alpha=0.5).size == 0


def test_wrap180_crosses_plus_minus_180() -> None:
    np.testing.assert_allclose(wrap180([358.0, -358.0, 10.0, 180.0, -180.0, 540.0]), [-2.0, 2.0, 10.0, 180.0, 180.0, 180.0])


def test_angle_baseline_near_180() -> None:
    assert abs(wrap180(np.array([angle_baseline([179.99, -179.99, 179.99, -179.99], n=4) - 180.0]))[0]) < 0.02


def test_angle_baseline_matches_median_away_from_180() -> None:
    assert angle_baseline([1.0, 3.0, 2.0, 100.0], n=3) == 2.0
