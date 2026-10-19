from pathlib import Path

import pytest

from backend.alerts.config import DEFAULT_CONFIG_PATH, AlertConfig, load_config


def test_default_config_loads() -> None:
    config = load_config()
    assert isinstance(config, AlertConfig)
    assert config.median_window == 5
    assert config.confirm_count == 3


def test_missing_key_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_text("baseline_n: 10\n", encoding="utf-8")
    with pytest.raises(ValueError, match="missing keys"):
        load_config(path)


def test_invalid_value_is_rejected(tmp_path: Path) -> None:
    text = DEFAULT_CONFIG_PATH.read_text(encoding="utf-8")
    path = tmp_path / "config.yaml"
    path.write_text(text.replace("ewma_alpha: 0.3", "ewma_alpha: 1.5"), encoding="utf-8")
    with pytest.raises(ValueError, match="ewma_alpha"):
        load_config(path)
