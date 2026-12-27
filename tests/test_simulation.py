"""多年衰减、寿命约束、财务逐年评估、并行与可复现性、示例快照测试。"""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage.exceptions import ConfigValidationError
from bess_arbitrage.models import SimulationConfig, TariffRule
from bess_arbitrage.simulation import YearOperations, evaluate_financials, simulate_project

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def test_degradation_om_and_tariff_escalation_formulas(preset1_config):
    cfg = preset1_config.clone_with(
        battery={"annual_degradation_rate": 0.02, "min_soh": 0.0},
        financial={
            "project_years": 4,
            "annual_om_rate": 0.015,
            "om_escalation_rate": 0.05,
            "tariff_escalation_rate": 0.03,
            "revenue_share": 0.8,
            "residual_value_rate": 0.05,
        },
    )
    res = simulate_project(cfg, keep_hourly=False, max_workers=2)
    ydf = res.yearly
    capex = cfg.financial.capex_total_yuan(cfg.battery.nominal_capacity_kwh)
    assert res.metrics["capex_total_yuan"] == pytest.approx(capex)

    for i in range(4):
        expected_soh = 0.98**i
        assert ydf.loc[i, "soh"] == pytest.approx(expected_soh, rel=1e-12)
        assert ydf.loc[i, "available_capacity_kwh"] == pytest.approx(
            1000.0 * expected_soh, rel=1e-12
        )

        expected_om = capex * 0.015 * (1.05**i)
        assert ydf.loc[i, "om_cost_yuan"] == pytest.approx(expected_om, rel=1e-12)
        assert ydf.loc[i, "owner_arbitrage_yuan"] == pytest.approx(
            ydf.loc[i, "gross_arbitrage_yuan"] * 0.8, rel=1e-12
        )
        if i < 3:
            assert ydf.loc[i, "residual_value_yuan"] == 0.0
        else:
            assert ydf.loc[i, "residual_value_yuan"] == pytest.approx(capex * 0.05)

    # 电价年增长率 3% 应体现在相邻两年同一时刻的电价中
    p_y1 = res.operations[0].intervals if res.operations[0].intervals is not None else None
    assert p_y1 is None  # keep_hourly=False 时不保留明细
    # 用财务指标验证：构造关闭电池物理差异（衰减=0）的两次仿真检查充电均价涨幅
    cfg_flat_deg = cfg.clone_with(battery={"annual_degradation_rate": 0.0})
    r_flat = simulate_project(cfg_flat_deg, keep_hourly=False, max_workers=1)
    avg_cost_y1 = r_flat.yearly.loc[0, "charge_cost_yuan"] / r_flat.yearly.loc[0, "charge_grid_kwh"]
    avg_cost_y2 = r_flat.yearly.loc[1, "charge_cost_yuan"] / r_flat.yearly.loc[1, "charge_grid_kwh"]
    # 充电位置在电价同比放大时保持不变（均匀电价缩放不改变最优策略），充电均价放大 1.03 倍
    assert avg_cost_y2 / avg_cost_y1 == pytest.approx(1.03, rel=1e-6)


def test_unit_cost_reuse_matches_full_simulation(preset1_config):
    """单价敏感性复用调度结果的财务重算，必须与完整重新仿真完全一致。"""
    base = simulate_project(preset1_config, keep_hourly=True, max_workers=2)
    new_unit_cost = 1.42
    modified = preset1_config.clone_with(financial={"unit_cost_yuan_per_wh": new_unit_cost})

    fin_a = evaluate_financials(base.operations, modified)
    full_b = simulate_project(modified, keep_hourly=False, max_workers=1)

    assert fin_a.metrics["capex_total_yuan"] == pytest.approx(
        full_b.metrics["capex_total_yuan"], rel=1e-12
    )
    assert fin_a.metrics["irr"] == pytest.approx(full_b.metrics["irr"], rel=1e-11)
    assert fin_a.metrics["npv_yuan"] == pytest.approx(full_b.metrics["npv_yuan"], rel=1e-11)
    assert fin_a.metrics["static_payback_years"] == pytest.approx(
        full_b.metrics["static_payback_years"], rel=1e-11
    )
    assert isinstance(base.operations[-1], YearOperations)
    modified_capex = modified.financial.capex_total_yuan(modified.battery.nominal_capacity_kwh)
    expected_residual = modified_capex * modified.financial.residual_value_rate
    assert fin_a.yearly.iloc[-1]["residual_value_yuan"] == pytest.approx(expected_residual)


def test_cycle_life_limit_truncates_runtime():
    cfg = SimulationConfig(
        battery={
            "nominal_capacity_kwh": 100,
            "power_kw": 50,
            "round_trip_efficiency": 0.88,
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.1,
            "annual_degradation_rate": 0.0,
            "cycle_life": 300,
            "enable_cycle_life_limit": True,
        },
        financial={"project_years": 20, "unit_cost_yuan_per_wh": 0.8},
        tariff_rules=(
            TariffRule("谷", "00:00", "02:00", 0.2),
            TariffRule("峰", "02:00", "04:00", 1.2),
            TariffRule("平", "04:00", "24:00", 0.7),
        ),
    )
    res = simulate_project(cfg, keep_hourly=False, max_workers=1)
    assert res.metrics["total_operating_years"] < 20
    assert res.metrics["total_equivalent_cycles"] == pytest.approx(300.0, abs=1e-3)
    assert res.stopped_reason is not None and "寿命" in res.stopped_reason

    last_frac = res.yearly["operating_fraction"].iloc[-1]
    assert 0.0 < last_frac < 1.0
    last_full_year_efc = res.operations[-1].summary["equivalent_cycles"]
    assert res.yearly["equivalent_cycles"].iloc[-1] == pytest.approx(
        last_full_year_efc * last_frac, rel=1e-12
    )
    times = res.cashflow["time_years"].to_numpy()
    assert (np.diff(times) > 0).all()
    assert times[-1] == pytest.approx(res.metrics["total_operating_years"])


def test_min_soh_early_retirement(preset1_config):
    # 0.92^(y-1) >= 0.8 -> y=1..3 满足（0.92^3=0.778688 < 0.8），故运行 3 年
    cfg = preset1_config.clone_with(
        battery={"min_soh": 0.8, "annual_degradation_rate": 0.08},
        financial={"project_years": 15},
    )
    res = simulate_project(cfg, keep_hourly=False, max_workers=1)
    assert len(res.operations) == 3
    assert res.metrics["total_operating_years"] == pytest.approx(3.0)
    assert (res.yearly["soh"] >= 0.8).all()
    assert res.stopped_reason is not None and "最低 SOH" in res.stopped_reason


def test_cycle_life_warning_when_limit_disabled(preset1_config):
    cfg = preset1_config.clone_with(
        battery={"cycle_life": 1000, "enable_cycle_life_limit": False}
    )
    res = simulate_project(cfg, keep_hourly=False, max_workers=2)
    assert res.metrics["total_equivalent_cycles"] > 1000
    assert any("已超过额定循环寿命" in w for w in res.warnings)


def test_parallel_serial_and_determinism(preset1_config):
    r1 = simulate_project(preset1_config, keep_hourly=True, max_workers=1)
    r2 = simulate_project(preset1_config, keep_hourly=True, max_workers=3)
    pd.testing.assert_frame_equal(r1.yearly, r2.yearly)
    pd.testing.assert_frame_equal(r1.hourly(1), r2.hourly(1))
    assert r1.metrics["irr"] == r2.metrics["irr"]


def test_config_serialization_and_unknown_field_rejected(preset1_config):
    js = preset1_config.to_json()
    loaded = SimulationConfig.from_json(js)
    assert loaded.to_dict() == preset1_config.to_dict()

    d = preset1_config.to_dict()
    d["typo_field"] = 123
    with pytest.raises(ConfigValidationError, match="typo_field"):
        SimulationConfig.from_dict(d)


def test_min_soc_max_soc_validation():
    with pytest.raises(ConfigValidationError, match="SOC"):
        SimulationConfig(
            battery={"min_soc": 0.95, "max_soc": 0.8},
            tariff_rules=(TariffRule("谷", "00:00", "24:00", 0.3),),
        )


def test_examples_match_expected_summary():
    expected = json.loads((EXAMPLES / "expected_summary.json").read_text(encoding="utf-8"))
    expected_files = {
        p.name for p in EXAMPLES.glob("*.json") if p.name != "expected_summary.json"
    }
    assert set(expected.keys()) == expected_files

    for fname, exp in expected.items():
        cfg = SimulationConfig.from_json((EXAMPLES / fname).read_text(encoding="utf-8"))
        res = simulate_project(cfg, keep_hourly=False, max_workers=2)
        m = res.metrics
        for key, val in exp.items():
            if val is None:
                assert m[key] is None
            else:
                assert m[key] == pytest.approx(val, rel=1e-6), (
                    f"{fname} 指标 {key} 未复现基准快照"
                )


def test_tariff_template_csv_matches_preset1():
    from bess_arbitrage.tariff import get_preset, rules_from_csv_bytes

    raw = (EXAMPLES / "tariff_template.csv").read_bytes()
    rules = rules_from_csv_bytes(raw)
    assert rules == get_preset("two_charge_two_discharge").rules
