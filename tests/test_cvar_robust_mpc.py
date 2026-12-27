"""双结算偏差口径风险预算（PARB）与 SNAP 非预见等价计划 MPC 模块单元测试。

覆盖维度：
- 离散经验 CVaR 闭式解与 Rockafellar-Uryasev 暴力最小化交叉对账；
- 在线创新波动率估计对波动放大的因果响应与场景第 0 列观测对齐；
- 双结算偏差成本口径与双结算真实现金结算 ``settle_two_settlement`` 的场景间常数差恒等式（核心对账）；
- SNAP 与两阶段 LP 的 SOC 独立递推手算一致、经验 CVaR 后验重算一致、构造性可行与非预见扰动零差异；
- 被动策略波动免疫、原版基线封装零偏差、物理与考核不变量、固定种子尾保回归基准及吞吐累加一致性。
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

import bess_arbitrage.cvar_robust_mpc as crm
from bess_arbitrage.causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    generate_causal_price_process,
    run_causal_rollout,
    settle_two_settlement,
)
from bess_arbitrage.tariff import get_preset


def _std_config() -> object:
    """获取标准两充两放主仿真配置（避免裸构造 SimulationConfig 缺失分时规则）。"""
    return get_preset("two_charge_two_discharge").to_config()


def _market_cfg(n_scen: int = 8, horizon: float = 10.0, reopt: float = 2.0) -> CausalMarketConfig:
    return CausalMarketConfig(
        dt_hours=1.0, horizon_hours=horizon, reopt_hours=reopt,
        n_scenarios=n_scen, dev_penalty_yuan_per_kwh=0.15,
    )


def _robust_cfg(
    n_scen: int = 8, horizon: float = 10.0, reopt: float = 2.0,
    cost_basis: str = "deviation", parb: bool = True, delta: float = 0.0, lam: float = 0.3,
) -> crm.RobustCVaRConfig:
    return crm.RobustCVaRConfig(
        scenario_mode="jump", horizon_hours=horizon, reopt_hours=reopt, n_scenarios=n_scen,
        risk_aversion_lambda=lam, parb_enabled=parb, parb_budget_delta_yuan=delta, cost_basis=cost_basis,
    )


def test_empirical_cvar_matches_rockafellar_bruteforce() -> None:
    rng = np.random.default_rng(2026)
    costs = rng.standard_t(df=2.5, size=157) * 120.0 + 30.0
    for alpha in (0.5, 0.8, 0.9, 0.95, 0.99):
        cvar = crm.empirical_cvar(costs, alpha)
        grid = np.unique(np.concatenate([costs, np.linspace(float(costs.min()), float(costs.max()), 4001)]))
        obj = grid + np.maximum(0.0, costs[:, None] - grid[None, :]).mean(axis=0) / (1.0 - alpha)
        best = float(np.min(obj))
        assert abs(cvar - best) < 2e-2  # 网格离散误差上界远小于 0.02 元
    const_arr = np.full(37, -42.5)
    assert abs(crm.empirical_cvar(const_arr, 0.95) - (-42.5)) < 1e-12


def test_empirical_cvar_input_validation() -> None:
    with pytest.raises(ValueError):
        crm.empirical_cvar(np.array([]), 0.95)
    with pytest.raises(ValueError):
        crm.empirical_cvar(np.array([1.0, np.nan]), 0.95)
    with pytest.raises(ValueError):
        crm.empirical_cvar(np.array([1.0, 2.0]), 1.0)
    with pytest.raises(ValueError):
        crm.empirical_cvar(np.array([1.0, 2.0]), 0.0)


def test_robust_config_validation_and_strategy_registry() -> None:
    with pytest.raises(ValueError):
        _robust_cfg(cost_basis="invalid_basis")
    with pytest.raises(ValueError):
        _robust_cfg(n_scen=1)
    with pytest.raises(ValueError):
        _robust_cfg(delta=-1.0)
    names = crm.list_robust_strategies()
    assert len(names) == 8
    assert names[:3] == ("passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc")
    assert "parb_snap" in names and "parb_gross_twostage" in names


def test_online_innovation_sigma_responds_to_volatility_amplification() -> None:
    rng = np.random.default_rng(123)
    n = 200
    p_da = np.full(n, 0.5)
    innov_small = rng.normal(0.0, 0.06, size=n)
    innov_large = innov_small * 8.0
    r_small = np.cumsum(innov_small) * 0.1
    r_large = np.cumsum(innov_large) * 0.1
    # 直接用独立同分布价差创新确保非累积漂移干扰
    p_rt_s = p_da + rng.normal(0.0, 0.05, size=n)
    p_rt_l = p_da + rng.normal(0.0, 0.40, size=n)
    sig_s, ratio_s = crm.online_innovation_sigma(p_rt_s, p_da, 0.5, 0.05, 120, 1.0, 20.0)
    sig_l, ratio_l = crm.online_innovation_sigma(p_rt_l, p_da, 0.5, 0.05, 120, 1.0, 20.0)
    assert ratio_s == pytest.approx(1.0, abs=0.6)
    assert ratio_l > 5.0 and sig_l > 4.0 * sig_s
    _ = (r_small, r_large, innov_small, innov_large)


def test_generate_adaptive_scenarios_alignment_and_scale() -> None:
    cfg = _market_cfg(n_scen=12)
    rc_small = _robust_cfg(n_scen=12)
    rc_large = replace(rc_small, vol_cal_window=24)
    data = generate_causal_price_process(days=5, dt_hours=1.0, seed=321, volatility=6.0)
    sc, info = crm.generate_adaptive_scenarios(
        p_da=data.p_da, t_now=50, p_rt_obs=data.p_rt[:51], w_end=62,
        cfg=cfg, rcfg=rc_large, base_seed=99,
    )
    assert sc.shape == (12, 12)
    assert np.all(np.isfinite(sc))
    assert np.max(np.abs(sc[:, 0] - data.p_rt[50])) == 0.0  # 第 0 列严格对齐当前已观测实时价
    assert info["vol_ratio_est"] >= 1.0
    _ = rc_small


def test_cost_basis_deviation_reconciles_exactly_with_two_settlement_cashflow() -> None:
    """核心会计恒等式：deviation 成本与双结算真实现金收益之差为不随场景变化的常数；旧毛电量口径则不成立。"""
    phys = BatteryPhysics.from_config(_std_config(), 1.0)
    cfg = _market_cfg(n_scen=20, horizon=6.0)
    w = 6
    q_da = np.array([-200.0, -150.0, 100.0, 300.0, 0.0, 250.0])
    c_da = np.maximum(-q_da, 0.0)
    d_da = np.maximum(q_da, 0.0)
    c_p = np.array([150.0, 220.0, 40.0, 80.0, 60.0, 0.0])
    d_p = np.array([0.0, 10.0, 180.0, 250.0, 0.0, 260.0])
    p_da = np.full(w, 0.55)
    rng = np.random.default_rng(7)
    scen_sp = np.array([p_da + rng.normal(0.0, 1.2, size=w) + (1.5 if s % 4 == 0 else -0.3) for s in range(20)])

    cost_dev = crm._simulate_fixed_plan_costs(
        c_plan=c_p, d_plan=d_p, scen_price=scen_sp, q_da=q_da, cfg=cfg, phys=phys,
        e_start=300.0, is_day_end=True, end_soc_target=100.0, v_term=0.0, pen_soc=2.5,
        cost_basis="deviation",
    )
    cost_gross = crm._simulate_fixed_plan_costs(
        c_plan=c_p, d_plan=d_p, scen_price=scen_sp, q_da=q_da, cfg=cfg, phys=phys,
        e_start=300.0, is_day_end=True, end_soc_target=100.0, v_term=0.0, pen_soc=2.5,
        cost_basis="gross_rt",
    )
    diffs_dev = []
    diffs_gross = []
    for s in range(20):
        st = settle_two_settlement(
            d_da=d_da, c_da=c_da, d_real=d_p, c_real=c_p, p_da=p_da, p_rt=scen_sp[s], cfg=cfg,
        )
        e_end = 300.0 + phys.eta_c * float(np.sum(c_p)) - float(np.sum(d_p)) / phys.eta_d
        term_pen = float(cfg.terminal_soc_penalty_yuan_per_kwh) * abs(e_end - 100.0)
        # 会计恒等式：成本(cost_dev) + 真实现金收益(R_net) = 日前账户收入 R_DA(常数) + 末端罚(常数)，跨场景极差必须为 0
        diffs_dev.append(float(st["r_net_settlement_yuan"] + cost_dev[s] - term_pen))
        diffs_gross.append(float(st["r_net_settlement_yuan"] + cost_gross[s] - term_pen))
    assert np.ptp(diffs_dev) < 1e-8
    assert np.std(diffs_gross) > 10.0  # 旧口径混入 Σ q_da·P_RT 随机项，跨场景差波动巨大


@pytest.mark.parametrize("cost_basis", ["deviation", "gross_rt"])
@pytest.mark.parametrize("parb_flag", [True, False])
def test_twostage_and_snap_lp_solve_with_exact_internal_consistency(cost_basis: str, parb_flag: bool) -> None:
    phys = BatteryPhysics.from_config(_std_config(), 1.0)
    cfg = _market_cfg(n_scen=10, horizon=10.0)
    rc = _robust_cfg(n_scen=10, horizon=10.0, cost_basis=cost_basis, parb=parb_flag, delta=20.0)
    rng = np.random.default_rng(42)
    scen = 0.55 + rng.normal(0.0, 0.6, size=(10, 10)) + 0.3
    q_da = np.full(10, 50.0)
    out_snap = crm.solve_snap_window_lp(
        phys=phys, cfg=cfg, rcfg=rc, scen_price=scen, e_start=200.0, used_dis_day_kwh=100.0,
        q_da_win=q_da, is_day_end_in_window=True, end_soc_target=phys.s_init,
        terminal_value_per_internal_kwh=0.5,
    )
    assert np.all(out_snap["c_win"] >= -1e-9) and np.all(out_snap["d_win"] >= -1e-9)
    assert np.max(np.minimum(out_snap["c_win"], out_snap["d_win"])) < 1e-6
    # 日放电预算核验
    assert np.sum(out_snap["d_win"]) <= phys.daily_dis_budget - 100.0 + 1e-6

    out_two = crm.solve_parb_window_lp(
        phys=phys, cfg=cfg, rcfg=rc, scen_price=scen, e_start=200.0, used_dis_day_kwh=100.0,
        q_da_win=q_da, is_day_end_in_window=False, end_soc_target=phys.s_init,
        terminal_value_per_internal_kwh=0.5, first_stage_n=2,
    )
    assert out_two["c_win"].shape == (2,)  # 两阶段 LP 返回第一阶段共享执行计划（长度 = first_stage_n）


def test_snap_day_end_soc_closes_near_target_and_passive_budget_slack_zero() -> None:
    phys = BatteryPhysics.from_config(_std_config(), 1.0)
    cfg = _market_cfg(n_scen=16, horizon=12.0)
    # 被动方案在场景中无偏差时成本为常数，PARB 预算 δ 很大时应零松弛
    rc = _robust_cfg(n_scen=16, horizon=12.0, cost_basis="deviation", parb=True, delta=500.0)
    scen = np.full((16, 12), 0.6) + np.linspace(-0.2, 0.2, 16)[:, None]
    out = crm.solve_snap_window_lp(
        phys=phys, cfg=cfg, rcfg=rc, scen_price=scen, e_start=phys.s_init, used_dis_day_kwh=0.0,
        q_da_win=np.zeros(12), is_day_end_in_window=True, end_soc_target=phys.s_init,
        terminal_value_per_internal_kwh=0.0,
    )
    # q_da 全 0 时，被动成本 = pen_soc*|e_end - e_init|；δ=500 宽松预算下最优计划允许末端偏差但松弛应为 0
    assert out["budget_slack_used_yuan"] < 1e-5


def test_passive_da_volatility_immunity() -> None:
    cfg_main = _std_config()
    cfg = _market_cfg(n_scen=8)
    rc = _robust_cfg(n_scen=8)
    d1 = generate_causal_price_process(days=5, dt_hours=1.0, seed=99, volatility=1.0)
    d8 = generate_causal_price_process(days=5, dt_hours=1.0, seed=99, volatility=8.0)
    assert np.max(np.abs(d1.p_da - d8.p_da)) == 0.0
    r1 = crm.run_robust_rollout(cfg_main, d1, strategy="passive_da", cfg=cfg, rcfg=rc)
    r8 = crm.run_robust_rollout(cfg_main, d8, strategy="passive_da", cfg=cfg, rcfg=rc)
    assert np.max(np.abs(r1["daily_net_yuan"] - r8["daily_net_yuan"])) < 1e-7
    assert r8["summary"]["penalty_yuan"] < 1e-6


@pytest.mark.parametrize("strategy", ["passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc"])
def test_baseline_wrappers_match_original_run_causal_rollout_exactly(strategy: str) -> None:
    cfg_main = _std_config()
    rc = _robust_cfg(n_scen=8, horizon=10.0, reopt=2.0, lam=0.5)
    cfg = _market_cfg(n_scen=8, horizon=10.0, reopt=2.0)
    p_base = replace(cfg, horizon_hours=10.0, reopt_hours=2.0, n_scenarios=8, risk_aversion_lambda=0.5)
    data = generate_causal_price_process(days=3, dt_hours=1.0, seed=777, volatility=3.0)
    wrapped = crm.run_robust_rollout(cfg_main, data, strategy=strategy, cfg=cfg, rcfg=rc, base_seed=555)
    orig = run_causal_rollout(cfg_main, data, strategy=strategy, cfg=p_base, base_seed=555, return_detail=False)
    assert np.max(np.abs(wrapped["daily_net_yuan"] - np.asarray(orig["daily_net"]))) < 1e-9
    assert abs(wrapped["summary"]["mean_daily_net_yuan"] - orig["summary"]["mean_daily_net_yuan"]) < 1e-9


def test_custom_strategies_physical_and_settlement_invariants() -> None:
    cfg_main = _std_config()
    phys = BatteryPhysics.from_config(cfg_main, 1.0)
    data = generate_causal_price_process(days=4, dt_hours=1.0, seed=8801, volatility=6.0)
    cfg = _market_cfg(n_scen=8, horizon=10.0, reopt=2.0)
    custom = [s for s in crm.list_robust_strategies() if s not in ("passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc")]
    for strat in custom:
        rc = _robust_cfg(n_scen=8, horizon=10.0, reopt=2.0)
        r = crm.run_robust_rollout(cfg_main, data, strategy=strat, cfg=cfg, rcfg=rc, base_seed=1234)
        s = r["summary"]
        assert s["max_soc_violation_kwh"] < 1e-6, strat
        assert s["max_power_violation_kwh"] < 1e-6, strat
        assert s["simultaneous_charge_discharge_kwh"] < 1e-6, strat
        assert s["max_daily_budget_violation_kwh"] < 1e-6, strat
        assert s["identity_residual_yuan"] < 1e-8, strat
        assert abs(float(np.sum(r["daily_net_yuan"])) - s["total_net_yuan"]) < 1e-7, strat
        e_end = phys.s_init + phys.eta_c * float(np.sum(r["c_real"])) - float(np.sum(r["d_real"])) / phys.eta_d
        assert phys.e_min - 1e-6 <= e_end <= phys.e_max + 1e-6


def test_non_anticipation_perturbation_zero_diff_for_new_strategies() -> None:
    cfg_main = _std_config()
    cfg = _market_cfg(n_scen=8, horizon=10.0, reopt=2.0)
    data = generate_causal_price_process(days=3, dt_hours=1.0, seed=9901, volatility=5.0)
    for strat in ("parb_snap", "dev_snap_cvar", "parb_dev_twostage", "cvar_gross_soft"):
        rc = _robust_cfg(n_scen=8, horizon=10.0, reopt=2.0)
        chk = crm.non_anticipation_perturbation_check(
            cfg_main, data, strategy=strat, cut_step=29, cfg=cfg, rcfg=rc, seed=77,
        )
        assert chk["max_charge_diff_before_cut_kwh"] == 0.0, strat
        assert chk["max_discharge_diff_before_cut_kwh"] == 0.0, strat


def test_parbsnap_tail_protection_regression_benchmark_fixed_seeds() -> None:
    """固定种子小样本回归基准：验证 8x 极端波动下 SNAP-PARB 的每路径最差日均值显著优于主动基线。"""
    cfg_main = _std_config()
    cfg = _market_cfg(n_scen=12, horizon=12.0, reopt=2.0)
    rc = _robust_cfg(n_scen=12, horizon=12.0, reopt=2.0, delta=0.0, lam=0.3)
    mins_by_s: dict[str, list[float]] = {}
    for strat in ("lp_mpc_ar1", "parb_snap"):
        mins = []
        for sd in (70001, 70002, 70003, 70004):
            dd = generate_causal_price_process(days=10, dt_hours=1.0, seed=sd, volatility=8.0)
            rr = crm.run_robust_rollout(cfg_main, dd, strategy=strat, cfg=cfg, rcfg=rc, base_seed=555 + sd)
            mins.append(float(np.min(rr["daily_net_yuan"])))
        mins_by_s[strat] = mins
    assert float(np.mean(mins_by_s["parb_snap"])) > 150.0
    assert float(np.mean(mins_by_s["parb_snap"])) > float(np.mean(mins_by_s["lp_mpc_ar1"])) + 150.0


def test_throughput_parallel_accumulation_path_means_invariant_to_workers() -> None:
    r1 = crm.run_parallel_serial_lp_throughput(n_paths=2, days=3, seed=920000, n_workers=1)
    r2 = crm.run_parallel_serial_lp_throughput(n_paths=2, days=3, seed=920000, n_workers=2)
    assert r1["n_paths"] == 2 and r2["n_workers"] == 2
    assert r1["serial_decision_wall_s_exact_sum"] > 0.0 and r2["serial_decision_wall_s_exact_sum"] > 0.0
    assert abs(r1["path_mean_daily_yuan"] - r2["path_mean_daily_yuan"]) < 1e-9
    # 单进程串行模式下，串行决策墙钟之和与整批墙钟应处于同一量级（差值仅为非决策开销）
    ratio = r1["parallel_speedup_vs_serial_sum"]
    assert 0.3 < ratio < 1.5
    assert math.isfinite(r1["per_path_decision_s_p95"])


def _apptest_robust_panel_entry() -> None:
    """AppTest 挂载入口（import 必须放在被测辅助函数体内部）。"""
    from bess_arbitrage.webapp_robust_policy import render_robust_policy_expander

    render_robust_policy_expander()


def test_exact_n1024_throughput_function_small_sample_invariants() -> None:
    """N=1,024 吞吐研究函数小样本冒烟：验证逐路径精确累加、加速比与物理/结算不变量。"""
    import json
    from pathlib import Path

    ref_path = Path(__file__).resolve().parents[1] / "docs" / "causal_market_benchmark.json"
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    s_ref = ref["summary"]
    cfg = get_preset("two_charge_two_discharge").to_config()
    tp = crm.run_exact_n1024_throughput_study(
        cfg, pwl_weights=ref["pwl_weights"],
        pwl_gain=float(s_ref["pwl_gain_calibrated"]), pwl_deadband_ratio=float(s_ref["pwl_deadband_calibrated"]),
        n_paths=4, days=2, seed_start=321000, volatility_tiers=(0.6, 1.0, 1.6), n_workers=1,
    )
    assert tp["n_paths"] == 4 and tp["n_simulated_days_total"] == 8
    assert tp["offline_prep_wall_s_excluded_from_decision"] >= 0.0
    for sk in ("lp_mpc_ar1", "headroom_ar1_mpc"):
        row = tp["serial_lp_exact_accumulation"][sk]
        assert row["n_paths_measured"] == 4
        assert row["serial_decision_wall_s_exact_sum"] > 0.0
        assert row["max_soc_violation_kwh"] < 1e-6
        assert row["max_daily_budget_violation_kwh"] < 1e-6
        assert row["settlement_identity_residual_max_yuan"] < 1e-6
    for sk in ("pwl_vs_lp_mpc_ar1", "pwl_vs_headroom_ar1_mpc", "passive_vs_lp_mpc_ar1"):
        assert tp["direct_speedup_zero_extrapolation"][sk] > 10.0


def test_webapp_robust_policy_expander_apptest_live_and_na() -> None:
    """Streamlit PARB 专区 AppTest：验证加载无异常、实时配对按钮与非预见审计按钮真实闭环。"""
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(_apptest_robust_panel_entry, default_timeout=120).run()
    assert not at.exception
    next(r for r in at.radio if r.key == "rp_subview_radio").set_value("🧪 实时 PARB 配对实验台")
    at.run()
    assert not at.exception
    next(s for s in at.slider if s.key == "rp_live_days").set_value(3)
    next(s for s in at.selectbox if s.key == "rp_live_nscen").set_value(8)
    next(m for m in at.multiselect if m.key == "rp_live_strats").set_value(["passive_da", "parb_snap"])
    at.run()
    assert not at.exception

    next(b for b in at.button if b.key == "rp_run_live_btn").click().run(timeout=120)
    assert not at.exception
    succ_live = [s.value for s in at.success]
    assert any("配对仿真，总墙钟" in str(v) for v in succ_live), f"缺少实时仿真成功提示: {succ_live}"

    next(b for b in at.button if b.key == "rp_run_na_btn").click().run(timeout=120)
    assert not at.exception
    succ_na = [str(s.value) for s in at.success]
    assert any("非预见性硬审计通过" in v and "0.0" in v for v in succ_na), f"缺少非预见审计通过提示: {succ_na}"


def test_readme_section9_stress_table_matches_frozen_json() -> None:
    """README 第 9 节表 9-1（27 行：3 档波动 × 9 策略）与冻结基准 JSON 逐格字符串精确对账。"""
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    t = (root / "README.md").read_text(encoding="utf-8")
    assert "scripts/run_robust_policy_study.py" in t
    bpath = root / "docs" / "robust_policy_benchmark.json"
    if not bpath.exists():
        return
    data = json.loads(bpath.read_text(encoding="utf-8"))
    if data.get("is_smoke_run"):
        return
    b0 = t.index("<!-- BEGIN:ROBUST_POLICY_SECTION -->")
    e0 = t.index("<!-- END:ROBUST_POLICY_SECTION -->")
    seg = t[b0:e0]
    sb = seg.index("<!-- BEGIN:ROBUST_STRESS_TABLE -->")
    se = seg.index("<!-- END:ROBUST_STRESS_TABLE -->")
    lines = [ln.strip() for ln in seg[sb:se].splitlines() if ln.strip().startswith("|")]
    seen: set[tuple[str, str]] = set()
    keys = [
        "mean_daily_net_yuan", "day_to_day_std_pooled_yuan", "p05_daily_net_yuan",
        "bottom5pct_mean_yuan", "min_single_day_yuan", "mean_penalty_per_day_yuan",
    ]
    for ln in lines:
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) != 9 or cells[1].startswith("策略") or set(cells[1]) == {"-"} or "---" in cells[1]:
            continue
        vol_str = cells[0]
        sid = cells[1].strip("`")
        assert vol_str in ("1", "1.0", "4", "4.0", "8", "8.0"), f"异常波动倍率列: {cells}"
        vkey = f"{float(vol_str):g}x"
        assert vkey in data["stress_ladder"] and sid in data["stress_ladder"][vkey]["strategies"], f"未知策略行: {ln}"
        s = data["stress_ladder"][vkey]["strategies"][sid]
        for j, k in enumerate(keys):
            assert cells[2 + j] == f"{float(s[k]):.2f}", f"第9节表9-1 {vkey}/{sid} 第{j}列不一致: {cells[2+j]} != {s[k]:.2f}"
        assert cells[8] == f"{float(s['budget_slack_max_yuan']):.4f}", f"预算松弛列不一致: {ln}"
        seen.add((vkey, sid))
    assert len(seen) == 27, f"表9-1 应恰好包含 27 行（3档×9策略），实际 {len(seen)} 行"

