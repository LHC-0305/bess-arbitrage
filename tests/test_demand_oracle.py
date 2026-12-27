"""全知需量 LP 上界、物理削峰极限与无泄漏滚动自适应目标标定单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.billing import BillingParams
from bess_arbitrage.demand_oracle import (
    DemandCalibrationConfig,
    non_anticipation_walkforward_check,
    run_demand_oracle_study,
    run_walkforward_demand_calibration,
    solve_perfect_foresight_demand_lp,
)
from bess_arbitrage.demand_shield import (
    DemandShieldConfig,
    build_demo_load_and_price,
    compute_max_demand_kw,
)
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def sim_cfg():
    return get_preset("two_charge_two_discharge").to_config()


def test_invalid_objective_mode_raises(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=3, load_preset_key="continuous_24h")
    with pytest.raises(ValueError):
        solve_perfect_foresight_demand_lp(load, price, config=sim_cfg, objective_mode="bad_mode")


def test_oracle_lp_physical_identity_and_no_bess_upper_bound(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=5, load_preset_key="daytime_factory")
    res = solve_perfect_foresight_demand_lp(load, price, dt_hours=1.0, config=sim_cfg, objective_mode="total_bill")
    assert res["lp_solver_success"] is True
    assert res["bill_identity_residual_yuan"] < 1e-9
    assert res["max_soc_violation_kwh"] < 1e-6
    assert res["max_simultaneous_cd_kwh"] < 1e-6
    # 全知 LP 最优解可以选择不放电（退化为无储能），因此重算账单不应高于无储能基线（数值容差 1 元内）
    assert res["total_bill_yuan"] <= res["no_bess_total_bill_yuan"] + 1.0
    # 独立窗口最大需量复算与返回字段一致
    peak_re = compute_max_demand_kw(res["grid_kw"], dt_hours=1.0, window_minutes=60.0, sliding=True)
    assert res["peak_max_demand_kw"] == pytest.approx(peak_re, abs=1e-9)


def test_min_peak_lp_at_or_below_baseline_and_eco_peak(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=5, load_preset_key="continuous_24h")
    r_eco = solve_perfect_foresight_demand_lp(load, price, dt_hours=1.0, config=sim_cfg, objective_mode="total_bill")
    r_min = solve_perfect_foresight_demand_lp(load, price, dt_hours=1.0, config=sim_cfg, objective_mode="min_peak")
    assert r_min["peak_max_demand_kw"] <= r_min["peak_no_bess_kw"] + 1e-6
    assert r_min["peak_max_demand_kw"] <= r_eco["peak_max_demand_kw"] + 5.0


def test_capacity_basic_mode_bill_formula(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=4, load_preset_key="commercial_evening")
    bp = BillingParams(basic_charge_mode="capacity", transformer_capacity_kva=1000.0, capacity_charge_price_yuan_per_kva_month=20.0)
    sc = DemandShieldConfig(demand_price_yuan_per_kw_month=42.0)
    res = solve_perfect_foresight_demand_lp(load, price, config=sim_cfg, shield_cfg=sc, billing_params=bp)
    assert res["basic_charge_yuan"] == pytest.approx(1000.0 * 20.0, abs=1e-6)


def test_walkforward_block_target_constant_and_ratios_in_candidates(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=18, load_preset_key="daytime_factory")
    cc = DemandCalibrationConfig(candidates=(0.85, 0.9, 0.95), default_ratio=0.9, warmup_days=5, step_days=3, lookback_days=7)
    wf = run_walkforward_demand_calibration(load, price, dt_hours=1.0, config=sim_cfg, calib_cfg=cc)
    assert wf["walkforward_bill_identity_residual_yuan"] < 1e-6
    assert set(wf["ratios_used"]).issubset(set(cc.candidates))
    for b in wf["blocks"]:
        s, e = b["block_start_idx"], b["block_end_idx"]
        seg = wf["cap_kw_series"][s:e]
        assert np.max(seg) - np.min(seg) < 1e-12  # 块内目标严格恒定
        assert b["target_cap_kw"] == pytest.approx(float(seg[0]), abs=1e-9)


def test_walkforward_non_anticipation_tamper_strict_zero(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=20, load_preset_key="continuous_24h")
    cc = DemandCalibrationConfig(warmup_days=5, step_days=3, lookback_days=7)
    # cut_step 跨过若干决策块边界，验证篡改其后负荷与电价对 <=cut_step 完全无影响
    res = non_anticipation_walkforward_check(load, price, cut_step=245, dt_hours=1.0, config=sim_cfg, calib_cfg=cc)
    assert res["max_delta_cap_kw"] == 0.0
    assert res["max_delta_c_kw"] == 0.0
    assert res["max_delta_d_kw"] == 0.0


def test_demand_oracle_study_integration_and_gap_reconciliation(sim_cfg) -> None:
    load, price, _ = build_demo_load_and_price(days=12, load_preset_key="daytime_factory")
    res = run_demand_oracle_study(load, price, dt_hours=1.0, config=sim_cfg, shield_cfg=DemandShieldConfig(target_cap_ratio=0.92, demand_price_yuan_per_kw_month=42.0))
    # 最优性缺口定义对账：因果账单 - 全知经济 LP 账单 == gap
    gap_calc = res["lock_aware_bill_yuan"] - res["oracle_eco_bill_yuan"]
    assert res["optimality_gap_bill_yuan"] == pytest.approx(gap_calc, abs=1e-9)
    assert res["physical_min_peak_kw"] <= res["lock_aware_peak_kw"] + 1.0
    expect_reach = res["default_target_cap_kw"] >= res["physical_min_peak_kw"] - 1e-3
    assert res["is_default_target_physically_reachable"] == expect_reach
    assert "演示数据" in res["data_source_note_cn"]
