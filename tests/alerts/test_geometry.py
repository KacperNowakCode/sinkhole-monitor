import numpy as np

from backend.alerts.geometry import is_toward_sink, project_to_sink


def test_projection_along_x_axis() -> None:
    d, m = project_to_sink([1.0], [0.0], alpha_deg=0.0)
    np.testing.assert_allclose(d, [1.0])
    np.testing.assert_allclose(m, [1.0])


def test_projection_with_sink_along_y_axis() -> None:
    d, m = project_to_sink([0.0, 1.0], [2.0, 0.0], alpha_deg=90.0)
    np.testing.assert_allclose(d, [2.0, 0.0], atol=1e-12)
    np.testing.assert_allclose(m, [2.0, 1.0])


def test_toward_sink_requires_threshold_and_direction() -> None:
    # d     m     wynik
    # 1.0   1.0   True  (czysto w stronę leja)
    # 0.3   0.3   False (poniżej progu)
    # 0.6   1.0   False (d/m = 0.6, za dużo ruchu w bok)
    # -1.0  1.0   False (od leja)
    flags = is_toward_sink([1.0, 0.3, 0.6, -1.0], [1.0, 0.3, 1.0, 1.0], 0.5, 0.7)
    assert flags.tolist() == [True, False, False, False]
