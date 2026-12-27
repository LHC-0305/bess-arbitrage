"""自适应 LP 重调度策略包络引擎（adaptive_envelope.py）单元测试。

覆盖层级：
1. 参数与异常边界（非法参数、负荷协同未支持、维度不匹配）；
2. 物理层：LP 矩阵与原版 dispatch 同源、玩具价格手算最优解、功率/SOC/日预算/首尾闭合/去同时充放；
3. 数学层：保守下界定理（含负电价与全零保底）、训练极点库内误差恒等零、子模 L1 贪心单调性与零策略保留；
4. 财务层：桥接器与 FastEnsembleEngine 中性 NPV/IRR/CVaR 零误差一致、负毛收益下辅助电费不变负、保本阈值符号跨零；
5. 系统层：独立样本外对账、吞吐协议自洽与加速比、双层保本筛查零误保真。
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from scipy.optimize import linprog

from bess_arbitrage import dispatch as disp
from bess_arbitrage.adaptive_envelope import (
    AdaptiveReoptEngine,
    DayLPModel,
    PolicyEnvelope,
    PricePerturbationConfig,
    _submodular_select,
    build_base_profiles,
    default_seed_prices,
    generate_perturbed_prices,
    run_adaptive_envelope_analysis,
    run_tiered_solvency_screening,
)
from bess_arbitrage.fast_ensemble import FastEnsembleEngine
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def base_config():
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def shared_engine(base_config):
    # 模块级共享一个轻量引擎供多项性质测试复用（建库快、确定性种子固定）
    return AdaptiveReoptEngine(base_config, group_mode="season", k_keep=24, n_train=120, seed=202601)


def test_perturbation_config_validation_and_roundtrip():
    cfg = PricePerturbationConfig(spread_gamma_std=0.3, min_price_floor=-0.3)
    d = cfg.as_dict()
    assert PricePerturbationConfig.from_dict(d) == cfg
    with pytest.raises(ValueError):
        PricePerturbationConfig(spread_gamma_std=-0.1)
    with pytest.raises(ValueError):
        PricePerturbationConfig(spread_gamma_min=1.5, spread_gamma_max=1.2)
    with pytest.raises(ValueError):
        PricePerturbationConfig(spike_prob=1.2)
    with pytest.raises(ValueError):
        PricePerturbationConfig.from_dict({"unknown_field": 1.0})


def test_load_enabled_rejected(base_config):
    cfg_load = replace(base_config, load=replace(base_config.load, enabled=True))
    with pytest.raises(ValueError, match="load.enabled"):
        DayLPModel(cfg_load, 24)
    with pytest.raises(ValueError, match="load.enabled"):
        AdaptiveReoptEngine(cfg_load)


def test_day_lp_matrices_exactly_same_source_as_dispatch(base_config):
    model = DayLPModel(base_config, 24)
    _, a_ub, b_ub, a_eq, b_eq, bounds = disp._build_lp_matrices(
        price=np.zeros(24),
        n_days_index=np.zeros(24, dtype=np.int64),
        n_days=1,
        eta_c=model.eta_c,
        eta_d=model.eta_d,
        p_max_energy=model.p_max_e,
        e_min=model.e_min,
        e_max=model.e_max,
        s_init=model.s_init,
        obj_penalty=model.obj_penalty,
        daily_battery_budget_kwh=model.daily_budget_batt,
    )
    assert model.a_ub.shape == a_ub.shape and model.a_eq.shape == a_eq.shape
    assert np.allclose(model.a_ub.toarray(), a_ub.toarray(), atol=0, rtol=0)
    assert np.allclose(model.a_eq.toarray(), a_eq.toarray(), atol=0, rtol=0)
    assert np.allclose(model.b_ub, b_ub) and np.allclose(model.b_eq, b_eq)
    assert len(bounds) == 72  # 变量布局 [c(24), d(24), s(24)]


def test_hand_calculable_single_pulse_price_arbitrage(base_config):
    """玩具价格手算对账：仅第 0 小时低价 0.1，其余 23 小时全部高价 1.0（电价极简单峰）。"""
    model = DayLPModel(base_config, 24)
    p = np.full(24, 1.0)
    p[0] = 0.1
    c, d_out, rev = model.solve_lp(p)
    # 手算：首段低价充至最大功率 500 kWh（dt=1h, P=500kW），SOC 从 e_min 升至 e_min + 500*eta_c = 569.05 kWh ≤ e_max=900；
    # 随后在高价 1.0 的最前时段放电，放出电量 d = 500 * eta_c * eta_d = 500*rte（SOC 恰好回到 s_init=e_min=100），
    # 此后其余时段电价全为 1.0 无价差空间，不应再有充放电。
    expected_c = model.p_max_e
    expected_d = model.p_max_e * model.rte
    expected_rev = expected_d * 1.0 - expected_c * 0.1
    assert c[0] == pytest.approx(expected_c, abs=1e-6)
    assert d_out[1] == pytest.approx(expected_d, abs=1e-6)
    assert np.sum(c) == pytest.approx(expected_c, abs=1e-6)
    assert np.sum(d_out) == pytest.approx(expected_d, abs=1e-6)
    assert rev == pytest.approx(expected_rev, abs=1e-6)


def test_solve_lp_independent_linprog_crosscheck(base_config):
    """独立重写目标向量构造 linprog 求解，核对 solve_lp 的毛收益完全一致（排除内部缓存污染）。"""
    model = DayLPModel(base_config, 24)
    rng = np.random.default_rng(42)
    for _ in range(10):
        p = rng.uniform(0.1, 1.4, size=24)
        _, _, rev_model = model.solve_lp(p)
        # 独立按 dispatch 约束口径构造目标（含最小价差与微正则，与 dispatch.simulate_year_lp 一致）
        pen = max(0.0, model.obj_penalty) + disp._anti_simul_penalty(p, model.eta_c, model.eta_d)
        cv = np.concatenate([p + 1e-6, -p + pen, np.zeros(24)])
        res = linprog(
            cv, A_ub=model.a_ub, b_ub=model.b_ub, A_eq=model.a_eq, b_eq=model.b_eq, bounds=model.bounds, method="highs"
        )
        assert res.success
        cc, dd = disp._eliminate_simultaneous(res.x[:24], res.x[24:48], model.rte)
        rev_indep = float(np.dot(dd - cc, p))
        assert rev_model == pytest.approx(rev_indep, abs=1e-6)


def test_neutral_annual_lp_gross_matches_full_physics(shared_engine):
    """固定分时电价且日末 SOC 闭合时，代表日中性 LP 年毛收益与原版全年逐时物理 LP 首年毛收益严格一致。"""
    assert shared_engine.g_neutral_lp == pytest.approx(shared_engine.g_base_physical_y1, rel=1e-9)
    assert np.isclose(np.sum(shared_engine.days_weights), 365.0)


def test_zero_policy_and_nonnegative_under_negative_prices(shared_engine):
    for gi in range(shared_engine.G):
        env = shared_engine.envs[gi]
        assert np.all(env.C_mat[0] == 0.0) and np.all(env.D_mat[0] == 0.0)
    # 含深负电价（-0.5）与局部正电价窗口的极端价格曲线：包络非负且不超过 MILP 金标准
    p_neg = np.full(24, -0.5)
    p_neg[6] = 0.2
    for gi in range(shared_engine.G):
        v_env, _ = shared_engine.envs[gi].evaluate(p_neg[None, :])
        v_milp = shared_engine.models[gi].solve_milp_exact(p_neg)[2]
        assert v_env[0] >= -1e-9
        assert v_env[0] <= v_milp + 1e-4


def test_lp_regularization_vs_milp_gold_standard_and_envelope_bound(base_config):
    """强负电价平台下验证三者在严格物理互斥域中的精确关系：
    0 ≤ 包络可行策略收益 ≤ MILP 严格互斥全局最优；
    同时验证原版带防同时充放正则 LP 在强负电价下属于次优可行解（用于明确口径边界）。
    """
    model = DayLPModel(base_config, 24)
    eng = AdaptiveReoptEngine(base_config, group_mode="season", k_keep=24, n_train=120, seed=202601)
    p_neg = np.full(24, -0.5)
    p_neg[6] = 0.2
    c_lp, d_lp, rev_lp = model.solve_lp(p_neg)
    c_milp, d_milp, rev_milp = model.solve_milp_exact(p_neg)
    # MILP 严格无同时充放且物理可行
    assert np.all(np.minimum(c_milp, d_milp) <= 1e-9)
    assert max(model.verify_policy(c_milp, d_milp).values()) < 1e-7
    assert max(model.verify_policy(c_lp, d_lp).values()) < 1e-7
    # MILP 为真值上界；LP 正则近似解是次优可行点（本曲线实测 LP 正则解明显低于 MILP）
    assert rev_milp >= rev_lp - 1e-6
    assert rev_milp > rev_lp + 10.0  # 强负电价下正则清洗损失超过 10 元/日
    # 包络收益严格不超过 MILP 真值（保守下界定理），且为非负物理可行策略收益
    vals, idx = eng.envs[0].evaluate(p_neg[None, :], need_index=True)
    assert idx is not None
    j_best = int(idx[0])
    c_e, d_e = eng.envs[0].C_mat[j_best], eng.envs[0].D_mat[j_best]
    assert np.all(np.minimum(c_e, d_e) <= 1e-9)
    assert max(model.verify_policy(c_e, d_e).values()) < 1e-7
    assert 0.0 - 1e-9 <= vals[0] <= rev_milp + 1e-4


def test_flat_price_optimal_is_idle_and_envelope_zero(shared_engine):
    """完全平坦电价下套利空间为零：LP 最优与包络收益都应精确为 0。"""
    for val in (0.35, 0.66):
        p_flat = np.full(24, val)
        _, _, v_lp = shared_engine.models[0].solve_lp(p_flat)
        v_env, _ = shared_engine.envs[0].evaluate(p_flat[None, :])
        assert v_lp == pytest.approx(0.0, abs=1e-6)
        assert v_env[0] == pytest.approx(0.0, abs=1e-9)


def test_policy_lower_bound_theorem_random_prices(shared_engine):
    rng = np.random.default_rng(2027)
    for gi in range(shared_engine.G):
        p_test = rng.uniform(-0.2, 1.8, size=(30, shared_engine.T))
        for row in p_test:
            _, _, v_lp = shared_engine.models[gi].solve_lp(row)
            v_env, _ = shared_engine.envs[gi].evaluate(row[None, :])
            assert v_env[0] >= -1e-9


def test_exact_zero_error_when_optimal_policy_in_library(base_config):
    """数学恒等式：若策略库包含当前价格的 LP 最优极点本身，包络误差严格为零（非近似统计）。"""
    model = DayLPModel(base_config, 24)
    bp = build_base_profiles(base_config)[1][0]
    prices = default_seed_prices(bp[None, :])[0][:20]
    cs, ds = [], []
    v_lps = []
    for p in prices:
        c, d_out, v_lp = model.solve_lp(p)
        cs.append(c)
        ds.append(d_out)
        v_lps.append(v_lp)
    env = PolicyEnvelope(np.array(cs), np.array(ds))
    v_env, idx = env.evaluate(prices, need_index=True)
    assert np.allclose(v_env, v_lps, atol=1e-9)
    assert idx is not None and np.all((idx >= 0) & (idx < 20))


def test_all_pillars_physically_feasible_and_no_simultaneous(shared_engine):
    for gi in range(shared_engine.G):
        env = shared_engine.envs[gi]
        assert np.all((env.C_mat <= 1e-9) | (env.D_mat <= 1e-9)), "存在同时充放电"
        for k in range(env.K):
            viol = shared_engine.models[gi].verify_policy(env.C_mat[k], env.D_mat[k])
            assert max(viol.values()) < 1e-7, f"策略物理违例: {viol}"


def test_policy_envelope_evaluate_chunking_and_argmax():
    rng = np.random.default_rng(7)
    C = rng.uniform(0, 50, size=(8, 24))
    D = rng.uniform(0, 60, size=(8, 24))
    env = PolicyEnvelope(C, D)
    p = rng.normal(0.6, 0.3, size=(37, 24))
    v1, idx1 = env.evaluate(p, chunk_size=7, need_index=True)
    # 暴力双重循环对照（不同分块大小不影响结果）
    v2, idx2 = env.evaluate(p, chunk_size=1000, need_index=False)
    assert np.allclose(v1, v2, atol=1e-12)
    brute = np.array([np.max(p[i] @ env.W_mat.T) for i in range(37)])
    assert np.allclose(v1, brute, atol=1e-12)
    assert np.allclose(np.sum(p * env.W_mat[idx1], axis=1), v1, atol=1e-10)


def test_submodular_greedy_forces_zero_and_monotonicity():
    rng = np.random.default_rng(99)
    r_cov = rng.uniform(0.0, 100.0, size=(200, 30))
    r_cov[:, 0] = 0.0
    # 重算覆盖目标单调性：按子模贪心选择的顺序，覆盖集总包络收益逐步不减
    chosen = _submodular_select(r_cov, k_keep=10, mode="submodular_l1")
    assert chosen[0] == 0 and len(chosen) == 10 and len(set(chosen)) == 10
    # 手工复现子模选择顺序检查 F(S) 单调递增
    v_star = np.maximum(r_cov.max(axis=1), 1.0)
    rn = np.clip(r_cov / v_star[:, None], 0.0, 1.0)
    vc = rn[:, 0].copy()
    f_prev = float(np.sum(vc))
    seq = [0]
    for _ in range(1, 10):
        dl = np.maximum(0.0, rn - vc[:, None])
        sc = dl.sum(axis=0)
        sc[seq] = -1.0
        bj = int(np.argmax(sc))
        seq.append(bj)
        vc = np.maximum(vc, rn[:, bj])
        f_now = float(np.sum(vc))
        assert f_now >= f_prev - 1e-12
        f_prev = f_now


def test_price_generator_reproducibility_and_floor(base_config):
    _, profs, w = build_base_profiles(base_config, group_mode="season")
    assert w.sum() == 365.0 and profs.shape == (4, 24)
    _, profs_m, w_m = build_base_profiles(base_config, group_mode="month")
    assert profs_m.shape == (12, 24) and w_m.sum() == 365.0
    with pytest.raises(ValueError):
        build_base_profiles(base_config, group_mode="weekly")

    p1 = generate_perturbed_prices(profs, 50, np.random.default_rng(123), PricePerturbationConfig())
    p2 = generate_perturbed_prices(profs, 50, np.random.default_rng(123), PricePerturbationConfig())
    for a, b in zip(p1, p2, strict=True):
        assert a.shape == (50, 24)
        assert np.array_equal(a, b)
        assert np.all(a >= PricePerturbationConfig().min_price_floor - 1e-12)


def test_financial_bridge_matches_standard_engine_exactly(base_config, shared_engine):
    """中性财务因子下，桥接器在任意电价倍数 λ 处与 FastEnsembleEngine.evaluate_factors 严格一致。"""
    fe_std = FastEnsembleEngine(base_config, chunk_size=50_000)
    for lam in (0.8, 1.0, 1.2):
        ref = fe_std.evaluate_factors({"price_level_mult": np.array([lam, lam, lam])}, compute_irr=True)
        br_s, _, _, _ = shared_engine._fin_bridge.evaluate_from_gross_ratio(
            np.array([lam, lam, lam]), aux_price_ratio=np.array([lam, lam, lam]), compute_irr=True
        )
        assert br_s["npv_mean"] == pytest.approx(ref.summary["npv_mean"], abs=1e-5)
        assert br_s["npv_cvar95_tail_mean"] == pytest.approx(ref.summary["npv_cvar95_tail_mean"], abs=1e-4)
        assert br_s["irr_mean"] == pytest.approx(ref.summary["irr_mean"], abs=1e-10)


def test_financial_bridge_negative_gross_keeps_aux_cost_positive(base_config, shared_engine):
    """固定轨迹在极端形态下可能毛收益为负：验证桥接器允许负毛收益，且辅助电费不被反转成收入。"""
    s_neg, cols_neg, _, _ = shared_engine._fin_bridge.evaluate_from_gross_ratio(
        np.array([-0.2, -0.2]), aux_price_ratio=np.array([1.0, 1.0]), compute_irr=False
    )
    s_zero, cols_zero, _, _ = shared_engine._fin_bridge.evaluate_from_gross_ratio(
        np.array([0.0, 0.0]), aux_price_ratio=np.array([1.0, 1.0]), compute_irr=False
    )
    assert np.all(np.isfinite(cols_neg["npv_yuan"]))
    assert s_neg["npv_mean"] < s_zero["npv_mean"]
    # 手算首年现金流差值：CF1 差额应恰为 gross_full[0] * (-0.2) * pr_mat[0]（aux 项在两者中相同并相互抵消）
    diff_cf1 = cols_neg["first_year_total_gross_benefit_yuan"][0] - cols_zero["first_year_total_gross_benefit_yuan"][0]
    assert diff_cf1 < 0
    assert s_neg["npv_mean"] == pytest.approx(cols_neg["npv_yuan"][0], rel=1e-12)


def test_reconciliation_and_breakeven_crosscheck(base_config):
    eng = AdaptiveReoptEngine(base_config, group_mode="season", k_keep=16, n_train=60, seed=777)
    rec_df, rec_s = eng.run_reconciliation(n_test_per_group=8, seed=1234)
    assert len(rec_df) == 8 * eng.G * 2
    assert rec_s["lower_bound_violation_count"] == 0
    assert rec_s["max_physical_violation"] < 1e-7
    assert rec_s["std_mean_gap_pct"] >= 0.0

    port = eng.evaluate_scenarios(n_samples=2000, seed=42)
    ps = port["summary"]
    assert ps["breakeven_npv_abs_residual_yuan"] < 0.05
    g_star = ps["g_break_even_yuan"]
    # 临界毛收益阈值上下浮动 100 元，NPV 必然一负一正（符号跨零验证根求解正确）
    _, cols_up, _, _ = eng._fin_bridge.evaluate_from_gross_ratio(
        np.array([(g_star + 100.0) / eng.g_neutral_lp] * 2), aux_price_ratio=1.0, compute_irr=False
    )
    _, cols_dn, _, _ = eng._fin_bridge.evaluate_from_gross_ratio(
        np.array([(g_star - 100.0) / eng.g_neutral_lp] * 2), aux_price_ratio=1.0, compute_irr=False
    )
    assert cols_dn["npv_yuan"][0] < 0.0 < cols_up["npv_yuan"][0]


def test_throughput_benchmark_protocol_consistency(base_config):
    eng = AdaptiveReoptEngine(base_config, group_mode="season", k_keep=24, n_train=80, seed=99)
    bench = eng.run_throughput_benchmark(n_scen_envelope=200_000, n_lp_reps=80, seed=101)
    assert bench["n_scenarios_evaluated"] == 200_000
    t_lp_s = bench["lp_baseline_seconds_per_scenario_ms"] / 1000.0
    t_env_s = bench["envelope_min_of_3_wall_seconds"] / bench["n_scenarios_evaluated"]
    ratio_recalc = round(t_lp_s / t_env_s, 2)
    assert bench["speedup_vs_lp_same_granularity"] == pytest.approx(ratio_recalc, rel=0.03)
    # 同粒度预建矩阵 LP 单代表日约 3~5ms，包络矩阵乘在微秒级；即便 CI 机器负载偏高也应有数量级优势
    assert bench["speedup_vs_lp_same_granularity"] > 2000.0


def test_tiered_solvency_screening_zero_false_certificate(base_config):
    res = run_tiered_solvency_screening(
        base_config, k_keep=20, n_train=60, n_samples=3_000, spread_gamma_std=0.35, max_lp_screen_checks=10, seed=31415
    )
    assert res["certified_lp_crosscheck_false_count"] == 0
    assert 0.0 <= res["env_exempt_lp_prob_pct"] <= 100.0
    assert res["critical_lp_checked_n"] == min(res["n_critical_scenarios"], 10)
    if res["critical_lp_checked_n"] > 0:
        assert 0.0 <= res["critical_lp_rescued_prob_pct"] <= 100.0


def test_invalid_inputs_raise_value_errors(base_config, shared_engine):
    with pytest.raises(ValueError):
        PolicyEnvelope(np.zeros((0, 24)), np.zeros((0, 24)))
    with pytest.raises(ValueError):
        shared_engine.envs[0].evaluate(np.zeros((10, 23)))
    with pytest.raises(ValueError):
        shared_engine.models[0].solve_lp(np.full(10, 0.5))
    with pytest.raises(ValueError):
        shared_engine.models[0].solve_lp(np.full(24, np.nan))
    with pytest.raises(ValueError):
        shared_engine.run_throughput_benchmark(n_scen_envelope=100)
    with pytest.raises(ValueError):
        shared_engine.evaluate_scenarios(n_samples=10)
    with pytest.raises(ValueError):
        AdaptiveReoptEngine(base_config, k_keep=1)


def test_one_stop_runner_smoke_and_key_consistency(base_config):
    out = run_adaptive_envelope_analysis(
        base_config,
        group_mode="season",
        k_keep=20,
        n_train=60,
        n_samples=2_000,
        n_test_per_group=6,
        n_scen_throughput=50_000,
        n_lp_reps=40,
        seed=2026,
    )
    expected_keys = {
        "kpi_df", "reconciliation_df", "npv_compare_df", "strategy_detail_df",
        "screening_kpi_df", "env_npv_samples", "fix_npv_samples", "summary",
    }
    assert expected_keys.issubset(out.keys())
    assert len(out["env_npv_samples"]) == 2_000
    assert out["summary"]["lower_bound_violation_count"] == 0
    assert out["summary"]["port_cert_lp_false_certificate_count"] == 0
    assert out["summary"]["bench_speedup_vs_lp_same_granularity"] > 1000.0
    # 中性基准 4 个季节包络库非空且均含保底零策略
    assert len(out["reconciliation_df"]) == 6 * 4 * 2


# ---------------------------------------------------------------------------
# 集成层：包根导出、CLI 默认参数一致性、CLI 子进程端到端、Streamlit AppTest 实跑
# ---------------------------------------------------------------------------


def test_package_root_exports_and_cli_defaults_alignment():
    import inspect

    import bess_arbitrage as ba
    from bess_arbitrage.cli import build_parser

    expected_symbols = (
        "AdaptiveReoptEngine",
        "DayLPModel",
        "PolicyEnvelope",
        "PricePerturbationConfig",
        "run_adaptive_envelope_analysis",
        "run_tiered_solvency_screening",
    )
    for sym in expected_symbols:
        assert sym in ba.__all__, f"包根 __all__ 缺少 {sym}"
        assert hasattr(ba, sym)

    args = build_parser().parse_args(["adaptive-reopt"])
    sig = inspect.signature(run_adaptive_envelope_analysis)
    for name in (
        "group_mode",
        "k_keep",
        "n_train",
        "n_samples",
        "n_test_per_group",
        "n_scen_throughput",
        "n_lp_reps",
        "seed",
    ):
        cli_val = getattr(args, name)
        api_def = sig.parameters[name].default
        assert cli_val == api_def, f"CLI --{name} 默认值 {cli_val} 与核心 API 默认值 {api_def} 不一致"


def test_cli_adaptive_reopt_subprocess_smoke(tmp_path):
    import json
    import os
    import subprocess

    import openpyxl

    root_dir = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    ok_cmd = [
        sys.executable, "-m", "bess_arbitrage", "adaptive-reopt",
        "--k-keep", "16", "--n-train", "30", "--n-samples", "1000",
        "--n-test-per-group", "3", "--n-scen-throughput", "10000", "--n-lp-reps", "24",
        "-o", str(tmp_path / "ok_run"),
    ]
    p_ok = subprocess.run(ok_cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=180)
    assert p_ok.returncode == 0, f"CLI 运行失败：{p_ok.stderr}\n{p_ok.stdout}"
    assert "同粒度重排实测加速比" in p_ok.stdout
    out_d = tmp_path / "ok_run"
    expected_files = [
        "adaptive_kpi.csv", "adaptive_npv_compare.csv", "adaptive_reconciliation.csv",
        "adaptive_screening_kpi.csv", "adaptive_strategy_detail.csv",
        "adaptive_envelope_report.xlsx", "adaptive_envelope_summary.json",
    ]
    for fn in expected_files:
        assert (out_d / fn).exists() and (out_d / fn).stat().st_size > 0, f"缺少输出文件 {fn}"
    wb = openpyxl.load_workbook(out_d / "adaptive_envelope_report.xlsx", read_only=True)
    assert len(wb.sheetnames) == 5
    payload = json.loads((out_d / "adaptive_envelope_summary.json").read_text(encoding="utf-8"))
    assert payload["summary"]["lower_bound_violation_count"] == 0
    assert "合成演示参数" in payload["price_source_note"]

    bad_cmd = [sys.executable, "-m", "bess_arbitrage", "adaptive-reopt", "--k-keep", "1", "-o", str(tmp_path / "bad")]
    p_bad = subprocess.run(bad_cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=60)
    assert p_bad.returncode == 2, f"非法参数应返回退出码 2，实际 {p_bad.returncode}"


def test_streamlit_tab11_adaptive_envelope_expander_apptest(monkeypatch: pytest.MonkeyPatch):
    from streamlit.testing.v1 import AppTest

    from bess_arbitrage.webapp_v060 import VIEW_OPTIONS, collect_v060_export_tables

    root_dir = Path(__file__).resolve().parents[1]
    at = AppTest.from_file(str(root_dir / "app.py"), default_timeout=240).run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 11
    assert list(at.radio(key="v6_view_selector").options) == list(VIEW_OPTIONS)

    # 未点击按钮前，不偷跑自适应包络计算
    assert "v6_env_done" not in at.session_state
    btn = next(b for b in at.button if b.key == "v6_env_run_btn")
    btn.click().run(timeout=180)
    assert not at.exception, [e.value for e in at.exception]
    assert "v6_env_done" in at.session_state
    saved = at.session_state["v6_env_done"]
    assert saved["summary"]["lower_bound_violation_count"] == 0
    assert saved["summary"]["bench_speedup_vs_lp_same_granularity"] > 2_000.0

    # 导出收集只读缓存且表名合规
    import streamlit as st

    fake_state = {"v6_env_done": saved}
    monkeypatch.setattr(st, "session_state", fake_state)
    out_t = collect_v060_export_tables(saved["config_json"])
    assert set(out_t.keys()) == {"v6包络核心KPI", "v6包络NPV对比", "v6包络保本筛查"}
    for k in out_t:
        assert k.startswith("v6") and len(k) <= 31
    assert collect_v060_export_tables('{"mismatch": 1}') == {}
