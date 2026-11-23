"""Scenariusze z symulatora (tools/simulate_alerts) jako testy regresji logiki alarmów."""

import pytest

from backend.alerts import load_config
from tools.simulate_alerts.run import check, simulate
from tools.simulate_alerts.scenarios import build_scenarios

CONFIG = load_config()
# 14 h wystarcza na wszystkie oczekiwania (najpóźniejsze: poziom 2 do 12 h), a test trwa krócej
SCENARIOS = [s for s in build_scenarios(CONFIG, hours=14) if s.expectation is not None]


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_scenario_meets_expectation(scenario) -> None:
    assert check(simulate(scenario, CONFIG)) == []
