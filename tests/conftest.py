"""共享 pytest fixtures。"""

from __future__ import annotations

import pytest

from bess_arbitrage.hand_check import build_hand_check_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def preset1_config():
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def preset1_lp_result(preset1_config):
    return simulate_project(preset1_config, keep_hourly=True, max_workers=2)


@pytest.fixture(scope="module")
def preset1_rule_result(preset1_config):
    cfg = preset1_config.clone_with(dispatch={"strategy": "rule"})
    return simulate_project(cfg, keep_hourly=True, max_workers=1)


@pytest.fixture(scope="module")
def hand_config():
    return build_hand_check_config("lp")


@pytest.fixture(scope="module")
def hand_result(hand_config):
    return simulate_project(hand_config, keep_hourly=True, max_workers=1)
