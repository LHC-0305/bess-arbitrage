"""联合风险预算寻优与价差稳健性纯函数单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.causal_market import generate_causal_price_process
from bess_arbitrage.joint_frontier_opt import (
    apply_spread_multiplier,
    compute_daily_spread_kw_or_price,
    compute_pareto_frontier,
    default_spot_candidate_grid,
    econ_cfg_from_key,
    evaluate_demand_ratio_reachability,
    paired_bootstrap_ci,
    select_config_under_premium_budget,
    select_demand_ratio_by_policy,
    summarize_spot_strategy_runs,
)


def _cand(key: str, mean_d: float, sf: float, min_d: float) -> dict:
    return {"key": key, "mean_daily_yuan": mean_d, "mean_charge_shortfall_kwh": sf, "mean_min_day_yuan": min_d}


def test_premium_budget_hand_calculation_and_lexicographic_tiebreak() -> None:
    base = 900.0
    cands = [
        _cand("safe", base, 2000.0, 100.0),
        _cand("cheap_low_protection", 898.0, 1500.0, 300.0),  # 保费 2 元
        _cand("mid_budget_best_min_day", 880.0, 800.5, 650.0),  # 保费 20 元，欠交割与下一项相差 0.5 <= 容差 1.0
        _cand("higher_budget_zero_sf", 860.0, 100.0, 700.0),  # 保费 40 元，超 25 预算
    ]
    s0 = select_config_under_premium_budget(cands, baseline_key="safe", budget_yuan_per_day=0.0)
    assert s0["selected_key"] == "safe" and s0["budget_respected"]
    s25 = select_config_under_premium_budget(cands, baseline_key="safe", budget_yuan_per_day=25.0, shortfall_tol_kwh=1.0)
    # 25 元预算排除 860 元候选；800.5 与最优并列在 1.0 容差内，比最差日 650 胜出
    assert s25["selected_key"] == "mid_budget_best_min_day"
    assert s25["n_feasible"] == 3 and abs(s25["achieved_premium_vs_baseline_yuan_per_day"] - 20.0) < 1e-9
    with pytest.raises(ValueError):
        select_config_under_premium_budget(cands, baseline_key="safe", budget_yuan_per_day=-1.0)


def test_pareto_frontier_non_dominated_exact() -> None:
    cands = [
        _cand("A_best_daily", 950.0, 2000.0, 100.0),
        _cand("B_balanced", 930.0, 1000.0, 500.0),
        _cand("C_best_sf", 910.0, 100.0, 700.0),
        _cand("D_dominated", 900.0, 1500.0, 400.0),  # 被 B 严格支配
    ]
    pf = compute_pareto_frontier(cands)
    assert pf == ["A_best_daily", "B_balanced", "C_best_sf"]


def test_spread_multiplier_exact_daily_spread_scaling_and_mean_invariant() -> None:
    data = generate_causal_price_process(days=5, dt_hours=1.0, seed=777777, volatility=12.0)
    s0 = compute_daily_spread_kw_or_price(data.p_rt, 24)
    for m in (0.7, 1.4):
        d2 = apply_spread_multiplier(data, m)
        s2 = compute_daily_spread_kw_or_price(d2.p_rt, 24)
        assert abs(s2 / s0 - m) < 1e-10  # 日峰谷价差严格变为 m 倍
        assert abs(float(np.mean(d2.p_rt)) - float(np.mean(data.p_rt))) < 1e-10  # 均值锚定不变
    # 负电价保留不做非负截断；非法倍率报错
    dneg = apply_spread_multiplier(data, 2.5)
    assert np.allclose(dneg.p_rt - np.mean(dneg.p_rt), 2.5 * (data.p_rt - np.mean(data.p_rt)))
    with pytest.raises(ValueError):
        apply_spread_multiplier(data, 0.0)


def test_demand_reachability_real_continuous_three_shift_numbers() -> None:
    # 上轮真实冻结参数：无储能峰 930.0 kW、物理最低峰 871.0 kW -> 0.92 对应 855.6 不可达，0.95 对应 883.5 可达
    r = evaluate_demand_ratio_reachability([0.85, 0.92, 0.95, 1.0], peak_no_bess_kw=930.0, phys_min_peak_kw=871.0)
    assert r["unreachable_ratios"] == [0.85, 0.92]
    assert r["reachable_ratios"] == [0.95, 1.0]
    assert r["min_reachable_ratio"] == 0.95
    assert r["default_ratio_0_92_reachable"] is False


def test_summary_ci_and_grid_integrity() -> None:
    rows = [
        {"mean_daily_yuan": 10.0, "min_daily_yuan": -20.0, "daily_net_list": [10.0] * 19 + [-20.0], "da_charge_shortfall_kwh": 100.0},
        {"mean_daily_yuan": 20.0, "min_daily_yuan": -10.0, "daily_net_list": [20.0] * 20, "da_charge_shortfall_kwh": 60.0},
    ]
    s = summarize_spot_strategy_runs(rows)
    assert abs(s["cross_path_mean_daily_yuan"] - 15.0) < 1e-9
    assert abs(s["mean_da_charge_shortfall_kwh"] - 80.0) < 1e-9
    assert s["pooled_min_daily_yuan"] == -20.0
    ci1 = paired_bootstrap_ci([1.0, 2.0, 3.0, 4.0])
    assert ci1 == paired_bootstrap_ci([1.0, 2.0, 3.0, 4.0]) and ci1[0] < ci1[1]
    g = default_spot_candidate_grid()
    assert econ_cfg_from_key("safe", g) is None
    assert econ_cfg_from_key("v2_l12_d0", g).min_excess_kwh == 0.0


def test_select_demand_ratio_by_policy_distinguishes_savings_from_peak_cut() -> None:
    details = [
        {"ratio": 0.8, "target_cap_kw": 784.0, "lock_aware_peak_kw": 980.0, "lock_aware_savings_yuan": 12317.65, "peak_reduced_below_no_bess": False},
        {"ratio": 0.92, "target_cap_kw": 901.6, "lock_aware_peak_kw": 980.0, "lock_aware_savings_yuan": 12317.65, "peak_reduced_below_no_bess": False},
        {"ratio": 0.95, "target_cap_kw": 931.0, "lock_aware_peak_kw": 940.0, "lock_aware_savings_yuan": 14000.0, "peak_reduced_below_no_bess": True},
    ]
    s1 = select_demand_ratio_by_policy(details, reachable_ratios=[0.8, 0.92], policy_mode="max_savings_reachable")
    assert s1["selected_ratio"] == 0.8  # 并列取更低 ratio
    # 0.95 不在 reachable 内所以被过滤，严格演示“必须同时满足可达与实测压峰”
    s2 = select_demand_ratio_by_policy(details, reachable_ratios=[0.8, 0.92], policy_mode="verified_peak_reduction")
    assert s2["selected_ratio"] is None and s2["n_eligible"] == 0
    s3 = select_demand_ratio_by_policy(details, reachable_ratios=[0.8, 0.92, 0.95], policy_mode="verified_peak_reduction")
    assert s3["selected_ratio"] == 0.95 and s3["selected_savings_yuan"] == 14000.0
    with pytest.raises(ValueError):
        select_demand_ratio_by_policy(details, reachable_ratios=[0.8], policy_mode="bad")
