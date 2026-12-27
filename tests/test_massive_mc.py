"""大规模因果蒙特卡洛、2×2 消融与零 LP 向量化吞吐模块的单元测试与对账审计。

覆盖维度：
- 与原版逐路径生成器、串行 ``run_causal_rollout`` 的逐位/1e-9 一致性；
- 前 8 条路径与冻结主基准收益（被动与 PWL）误差 < 1e-9 复算；
- 物理安全盾 10,000 组随机输入对标量原版等价性、能量守恒与双结算对账；
- 非预见因果扰动不变性（篡改 cutoff 后价格，cutoff 前动作逐位完全相等）；
- 风险统计量、CVaR、最大回撤、配对检验与 2×2 因子交互效应的解析手算核对；
- 种子区间隔离、双结算被动波动免疫与主动策略尾部暴露性质、Streamlit AppTest 按钮闭环与交付文件完整性。
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy import stats as scipy_stats

from bess_arbitrage.causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    PriceProcessData,
    build_da_plan_from_forecast,
    generate_causal_price_process,
    project_step_feasible,
    run_causal_rollout,
)
from bess_arbitrage.charts import (
    massive_mc_factorial_stress_figure,
    massive_mc_sample_convergence_figure,
    massive_mc_throughput_pareto_figure,
)
from bess_arbitrage.massive_mc import (
    MassiveMCConfig,
    build_pwl_policy_from_arrays,
    compute_mc_risk_metrics,
    factorial_2x2_analysis,
    generate_price_matrices,
    paired_strategy_comparison,
    project_batch_feasible,
    settle_batch_matrices,
    simulate_zero_lp_batch,
)
from bess_arbitrage.tariff import get_preset

ROOT = Path(__file__).resolve().parents[1]
MASSIVE_JSON_PATH = ROOT / "docs" / "massive_mc_benchmark.json"
FROZEN_JSON_PATH = ROOT / "docs" / "causal_market_benchmark.json"


@pytest.fixture(scope="module")
def base_ctx() -> dict[str, Any]:
    cfg_sim = get_preset("two_charge_two_discharge").to_config()
    p = CausalMarketConfig(dt_hours=1.0)
    phys = BatteryPhysics.from_config(cfg_sim, p.dt_hours)
    frozen = json.loads(FROZEN_JSON_PATH.read_text(encoding="utf-8"))
    return {"cfg_sim": cfg_sim, "p": p, "phys": phys, "frozen": frozen}


@pytest.fixture(scope="module")
def massive_json() -> dict[str, Any]:
    assert MASSIVE_JSON_PATH.is_file(), "缺少冻结文件 docs/massive_mc_benchmark.json，请先运行 scripts/run_massive_mc_study.py"
    return json.loads(MASSIVE_JSON_PATH.read_text(encoding="utf-8"))


def test_price_matrices_bitwise_equal_generator_and_config_validation(base_ctx: dict[str, Any]) -> None:
    p = base_ctx["p"]
    tiers = (0.6, 1.0, 1.6)
    seed0 = 3026
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=9, days=14, seed=seed0, volatility_tiers=tiers, cfg=p
    )
    for i in range(9):
        d = generate_causal_price_process(days=14, dt_hours=1.0, seed=seed0 + i, volatility=tiers[i % 3], cfg=p)
        assert np.array_equal(p_da_m[i], d.p_da)
        assert np.array_equal(p_rt_m[i], d.p_rt)
        assert np.array_equal(p_hat_m[i], d.p_da_hat)

    mc = MassiveMCConfig()
    mc.validate()
    assert mc.main_test_seed_bounds() == (3026, 23025)
    with pytest.raises(ValueError):
        MassiveMCConfig(n_paths_full=4).validate()
    with pytest.raises(ValueError):
        MassiveMCConfig(hr_reserve_ratio=1.2).validate()


def test_batch_passive_and_pwl_match_serial_rollout(base_ctx: dict[str, Any]) -> None:
    cfg_sim, p, phys = base_ctx["cfg_sim"], base_ctx["p"], base_ctx["phys"]
    frozen = base_ctx["frozen"]
    n_p, days = 3, 4
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=n_p, days=days, seed=88200, volatility_tiers=(0.6, 1.0, 1.6), cfg=p
    )
    c_da = np.zeros_like(p_da_m)
    d_da = np.zeros_like(p_da_m)
    for i in range(n_p):
        c_da[i], d_da[i] = build_da_plan_from_forecast(phys, p_hat_m[i])

    pol = build_pwl_policy_from_arrays(
        frozen["pwl_weights"], gain=1.5, deadband_ratio=0.08, residual_mode=True
    )
    w_inline = tuple(float(v) * phys.p_slot_e for v in frozen["pwl_weights"])

    for strat, w_in in (("passive_da", None), ("pwl_adp_fast", w_inline)):
        cr, dr, dec_s = simulate_zero_lp_batch(
            p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
            strategy=strat, w_inline=w_in, gain=1.5, deadband_ratio=0.08, residual_mode=True, chunk_size=2,
        )
        assert dec_s > 0.0
        for i in range(n_p):
            data = PriceProcessData(p_da=p_da_m[i], p_rt=p_rt_m[i], p_da_hat=p_hat_m[i], seed=88200 + i, days=days)
            ref = run_causal_rollout(
                cfg_sim, data, strategy=strat, c_da=c_da[i], d_da=d_da[i], cfg=p,
                pwl_policy=pol if strat == "pwl_adp_fast" else None, return_detail=False,
            )
            assert np.max(np.abs(cr[i] - ref["c_real"])) < 1e-9
            assert np.max(np.abs(dr[i] - ref["d_real"])) < 1e-9


def test_first8_reconciliation_with_frozen_main_benchmark(base_ctx: dict[str, Any]) -> None:
    p, phys, frozen = base_ctx["p"], base_ctx["phys"], base_ctx["frozen"]
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=8, days=14, seed=3026, volatility_tiers=(0.6, 1.0, 1.6), cfg=p
    )
    c_da = np.zeros_like(p_da_m)
    d_da = np.zeros_like(p_da_m)
    for i in range(8):
        c_da[i], d_da[i] = build_da_plan_from_forecast(phys, p_hat_m[i])
    w_inline = tuple(float(v) * phys.p_slot_e for v in frozen["pwl_weights"])

    cr_p, dr_p, _ = simulate_zero_lp_batch(
        p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p, strategy="passive_da",
    )
    cr_w, dr_w, _ = simulate_zero_lp_batch(
        p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
        strategy="pwl_adp_fast", w_inline=w_inline, gain=1.5, deadband_ratio=0.08, residual_mode=True,
    )
    st_p = settle_batch_matrices(
        c_da=c_da, d_da=d_da, c_real=cr_p, d_real=dr_p, p_da=p_da_m, p_rt=p_rt_m, cfg=p, capacity_kwh=phys.capacity_kwh
    )
    st_w = settle_batch_matrices(
        c_da=c_da, d_da=d_da, c_real=cr_w, d_real=dr_w, p_da=p_da_m, p_rt=p_rt_m, cfg=p, capacity_kwh=phys.capacity_kwh
    )
    ref_means = {r["策略键"]: float(r["日均净收益均值(元/日)"]) for r in frozen["strategy_table"]}
    assert abs(float(np.mean(st_p["daily_net"])) - ref_means["passive_da"]) < 1e-9
    assert abs(float(np.mean(st_w["daily_net"])) - ref_means["pwl_adp_fast"]) < 1e-9


def test_safety_shield_equivalence_energy_conservation_and_settlement(base_ctx: dict[str, Any]) -> None:
    p, phys = base_ctx["p"], base_ctx["phys"]
    rng = np.random.default_rng(12345)
    max_shield_diff = 0.0
    for _ in range(50):
        e_arr = rng.uniform(phys.e_min - 5.0, phys.e_max + 5.0, size=200)
        u_arr = rng.uniform(0.0, phys.daily_dis_budget * 1.2, size=200)
        c_req = rng.normal(0.0, 600.0, size=200)
        d_req = rng.normal(0.0, 600.0, size=200)
        cb, db = project_batch_feasible(c_req, d_req, e_arr, u_arr, phys)
        for k in range(200):
            cs, ds = project_step_feasible(
                float(c_req[k]), float(d_req[k]),
                e_now=float(e_arr[k]), used_dis_day_kwh=float(u_arr[k]), phys=phys,
            )
            max_shield_diff = max(max_shield_diff, abs(cb[k] - cs), abs(db[k] - ds))
    assert max_shield_diff < 1e-12

    # 模拟批量输出的能量守恒、充放互斥与双结算恒等式独立复算
    n_p, days = 6, 3
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=n_p, days=days, seed=91000, volatility_tiers=(0.6, 1.0, 1.6), cfg=p
    )
    c_da = np.zeros_like(p_da_m)
    d_da = np.zeros_like(p_da_m)
    for i in range(n_p):
        c_da[i], d_da[i] = build_da_plan_from_forecast(phys, p_hat_m[i])
    w_inline = tuple(float(v) * phys.p_slot_e for v in base_ctx["frozen"]["pwl_weights"])
    cr, dr, _ = simulate_zero_lp_batch(
        p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
        strategy="pwl_adp_fast", w_inline=w_inline, gain=1.5, deadband_ratio=0.08,
    )
    assert np.max(np.minimum(cr, dr)) == 0.0
    assert np.max(cr) <= phys.p_slot_e + 1e-9
    assert np.max(dr) <= phys.p_slot_e + 1e-9

    e_trace = np.zeros_like(cr)
    e_prev = phys.s_init
    for t in range(cr.shape[1]):
        e_now = e_prev + phys.eta_c * cr[:, t] - dr[:, t] / phys.eta_d
        assert np.all(e_now >= phys.e_min - 1e-9)
        assert np.all(e_now <= phys.e_max + 1e-9)
        e_trace[:, t] = e_now
        e_prev = e_now
    for d in range(days):
        seg = slice(d * p.steps_per_day, (d + 1) * p.steps_per_day)
        assert np.all(np.sum(dr[:, seg], axis=1) <= phys.daily_dis_budget + 1e-9)

    st = settle_batch_matrices(
        c_da=c_da, d_da=d_da, c_real=cr, d_real=dr, p_da=p_da_m, p_rt=p_rt_m, cfg=p, capacity_kwh=phys.capacity_kwh
    )
    assert st["identity_residual_yuan"] < 1e-9
    assert st["daily_sum_residual_yuan"] < 1e-9
    path_totals = np.sum(st["daily_net"], axis=1)
    assert abs(float(np.mean(path_totals)) - st["r_net_total_per_path_mean_yuan"]) < 1e-6
    assert abs(float(np.mean(st["daily_net"])) * days - st["r_net_total_per_path_mean_yuan"]) < 1e-6


def test_non_anticipation_future_price_tamper_bitwise_invariance(base_ctx: dict[str, Any]) -> None:
    p, phys = base_ctx["p"], base_ctx["phys"]
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=5, days=4, seed=94500, volatility_tiers=(0.6, 1.0, 1.6), cfg=p
    )
    c_da = np.zeros_like(p_da_m)
    d_da = np.zeros_like(p_da_m)
    for i in range(5):
        c_da[i], d_da[i] = build_da_plan_from_forecast(phys, p_hat_m[i])
    w_inline = tuple(float(v) * phys.p_slot_e for v in base_ctx["frozen"]["pwl_weights"])
    cutoff = 47
    rng = np.random.default_rng(999)
    p_rt_tampered = p_rt_m.copy()
    p_rt_tampered[:, cutoff:] += rng.uniform(-50.0, 50.0, size=p_rt_m[:, cutoff:].shape)

    for strat in ("passive_da", "pwl_adp_fast"):
        c1, d1, _ = simulate_zero_lp_batch(
            p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
            strategy=strat, w_inline=w_inline, gain=1.5, deadband_ratio=0.08,
        )
        c2, d2, _ = simulate_zero_lp_batch(
            p_da_m=p_da_m, p_rt_m=p_rt_tampered, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
            strategy=strat, w_inline=w_inline, gain=1.5, deadband_ratio=0.08,
        )
        assert np.array_equal(c1[:, :cutoff], c2[:, :cutoff]), f"{strat} 在 cutoff 前存在未来信息泄漏"
        assert np.array_equal(d1[:, :cutoff], d2[:, :cutoff]), f"{strat} 在 cutoff 前存在未来信息泄漏"


def test_risk_metrics_cvar_ci_and_drawdown_hand_calculation() -> None:
    # 100 条路径 × 2 天：前 95 条日均=100，第 96~99 条日均=0，第 100 条日均=-100
    daily_net = np.zeros((100, 2), dtype=float)
    daily_net[:95, :] = 100.0
    daily_net[95:99, :] = 0.0
    daily_net[99, :] = -100.0
    rk = compute_mc_risk_metrics(daily_net)
    assert math.isclose(rk["path_mean_daily_yuan"], 94.0, abs_tol=1e-12)
    assert math.isclose(rk["path_cvar95_daily_yuan"], -20.0, abs_tol=1e-12)  # 最差 5 条：(-100+0*4)/5
    assert math.isclose(rk["path_cvar99_daily_yuan"], -100.0, abs_tol=1e-12)  # 最差 1 条
    assert rk["path_cvar95_tail_paths"] == 5
    assert rk["path_cvar99_tail_paths"] == 1

    pm = daily_net.mean(axis=1)
    se_hand = float(np.std(pm, ddof=1) / math.sqrt(100))
    tcrit = float(scipy_stats.t.ppf(0.975, df=99))
    assert math.isclose(rk["path_se_daily_yuan"], se_hand, rel_tol=1e-12)
    assert math.isclose(rk["path_ci95_low_yuan"], 94.0 - tcrit * se_hand, rel_tol=1e-12)
    assert math.isclose(rk["path_ci95_high_yuan"], 94.0 + tcrit * se_hand, rel_tol=1e-12)

    # 单路径累计曲线 [0, 10, 30, -20, 10] -> 最大回撤精确 50 元
    rk_dd = compute_mc_risk_metrics(np.array([[10.0, 20.0, -50.0, 30.0]]))
    assert math.isclose(rk_dd["max_drawdown_mean_yuan"], 50.0, abs_tol=1e-12)
    assert math.isclose(rk_dd["max_drawdown_max_yuan"], 50.0, abs_tol=1e-12)


def test_paired_and_factorial_2x2_analytic_formulas() -> None:
    rng = np.random.default_rng(2024)
    eps = rng.normal(0.0, 2.0, size=50)
    base = np.column_stack([100.0 + eps, 100.0 + eps])
    d00 = base
    d10 = base - 10.0            # 预留功率单独效应 -10
    d01 = base + 1.0             # MPC 在非预留下效应 +1
    d11 = base - 4.0             # 预留(-10) + MPC在预留下效应(+6) -> -4，超可加交互 = +5
    fac = factorial_2x2_analysis(d_a0_b0=d00, d_a1_b0=d10, d_a0_b1=d01, d_a1_b1=d11)
    assert math.isclose(fac["effect_A_given_B0"]["mean_diff_yuan"], -10.0, abs_tol=1e-12)
    assert math.isclose(fac["effect_B_given_A0"]["mean_diff_yuan"], 1.0, abs_tol=1e-12)
    assert math.isclose(fac["effect_B_given_A1"]["mean_diff_yuan"], 6.0, abs_tol=1e-12)
    assert math.isclose(fac["interaction_AB"]["mean_diff_yuan"], 5.0, abs_tol=1e-12)
    assert fac["interaction_AB"]["se_diff_yuan"] < 1e-12

    # 非恒定配对差时 SE 公式核对
    noise = rng.normal(0.0, 1.0, size=(50, 1))  # 每条路径共享同一噪声列，广播至两列保证配对差严格非零方差
    d_a = base + noise
    d_b = base
    pc = paired_strategy_comparison(d_a, d_b, label_a="A", label_b="B")
    diff_arr = d_a.mean(axis=1) - d_b.mean(axis=1)
    assert math.isclose(pc["mean_diff_yuan"], float(np.mean(diff_arr)), rel_tol=1e-12)
    assert math.isclose(pc["se_diff_yuan"], float(np.std(diff_arr, ddof=1) / math.sqrt(50)), rel_tol=1e-12)

    # 零方差非零均值边界：不产生 inf/NaN
    pc_const = paired_strategy_comparison(base + 3.0, base, label_a="A+3", label_b="B")
    assert math.isclose(pc_const["mean_diff_yuan"], 3.0, abs_tol=1e-12)
    assert pc_const["se_diff_yuan"] == 0.0
    assert math.isfinite(pc_const["t_stat"])
    assert math.isfinite(pc_const["p_value_t"]) and pc_const["p_value_t"] == 0.0


def test_seed_range_isolation_and_path_independence() -> None:
    mc = MassiveMCConfig()
    lo, hi = mc.main_test_seed_bounds()
    assert (lo, hi) == (3026, 23025)
    for idx, _ in enumerate(mc.stress_vol_scales):
        s_start = mc.stress_seed_for_scale(idx)
        s_end = s_start + mc.stress_paths_per_scale - 1
        assert s_start > hi or s_end < lo
        if idx > 0:
            prev_end = mc.stress_seed_for_scale(idx - 1) + mc.stress_paths_per_scale - 1
            assert s_start > prev_end

    p = CausalMarketConfig(dt_hours=1.0)
    _, p_rt_m, _ = generate_price_matrices(n_paths=16, days=5, seed=3026, volatility_tiers=(0.6, 1.0, 1.6), cfg=p)
    for i in range(16):
        for j in range(i + 1, 16):
            assert not np.array_equal(p_rt_m[i], p_rt_m[j])


def test_vol_scale_passive_immunity_and_active_tail_exposure(base_ctx: dict[str, Any]) -> None:
    """双结算规律：被动 q_real≡q_da 对实时波动严格免疫；主动 PWL 在波动放大下承担离散度与罚款暴露。"""
    p, phys = base_ctx["p"], base_ctx["phys"]
    n, days = 80, 7
    p_da1, p_rt1, p_hat1 = generate_price_matrices(
        n_paths=n, days=days, seed=55000, volatility_tiers=(0.6, 1.0, 1.6), vol_scale=1.0, cfg=p
    )
    p_da8, p_rt8, p_hat8 = generate_price_matrices(
        n_paths=n, days=days, seed=55000, volatility_tiers=(0.6, 1.0, 1.6), vol_scale=8.0, cfg=p
    )
    assert np.allclose(p_da1, p_da8, atol=1e-9)
    std_rt1 = float(np.std(p_rt1 - p_da1))
    std_rt8 = float(np.std(p_rt8 - p_da8))
    assert std_rt8 > std_rt1 * 4.0

    c_da = np.zeros_like(p_da1)
    d_da = np.zeros_like(p_da1)
    for i in range(n):
        c_da[i], d_da[i] = build_da_plan_from_forecast(phys, p_hat1[i])
    w_inline = tuple(float(v) * phys.p_slot_e for v in base_ctx["frozen"]["pwl_weights"])

    # 被动执行：动作只依赖日前计划，实时波动放大不改变充放功率（逐位相等）与结算净收益
    cr1, dr1, _ = simulate_zero_lp_batch(
        p_da_m=p_da1, p_rt_m=p_rt1, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p, strategy="passive_da",
    )
    cr8, dr8, _ = simulate_zero_lp_batch(
        p_da_m=p_da8, p_rt_m=p_rt8, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p, strategy="passive_da",
    )
    assert np.array_equal(cr1, cr8) and np.array_equal(dr1, dr8)
    st_pa1 = settle_batch_matrices(
        c_da=c_da, d_da=d_da, c_real=cr1, d_real=dr1, p_da=p_da1, p_rt=p_rt1, cfg=p, capacity_kwh=phys.capacity_kwh
    )
    st_pa8 = settle_batch_matrices(
        c_da=c_da, d_da=d_da, c_real=cr8, d_real=dr8, p_da=p_da8, p_rt=p_rt8, cfg=p, capacity_kwh=phys.capacity_kwh
    )
    assert np.max(np.abs(st_pa1["daily_net"] - st_pa8["daily_net"])) < 1e-6

    # 主动偏离策略 PWL：实时波动放大后日收益离散度、左尾风险暴露与偏差考核罚款显著上升
    pw_rk, pw_pen = [], []
    for p_da_u, p_rt_u in ((p_da1, p_rt1), (p_da8, p_rt8)):
        cr, dr, _ = simulate_zero_lp_batch(
            p_da_m=p_da_u, p_rt_m=p_rt_u, c_da_m=c_da, d_da_m=d_da, phys=phys, cfg=p,
            strategy="pwl_adp_fast", w_inline=w_inline, gain=1.5, deadband_ratio=0.08, residual_mode=True,
        )
        st_s = settle_batch_matrices(
            c_da=c_da, d_da=d_da, c_real=cr, d_real=dr, p_da=p_da_u, p_rt=p_rt_u, cfg=p, capacity_kwh=phys.capacity_kwh
        )
        pw_rk.append(compute_mc_risk_metrics(st_s["daily_net"]))
        pw_pen.append(float(st_s["penalty_mean_per_day_yuan"]))

    assert pw_rk[1]["day_std_yuan"] > pw_rk[0]["day_std_yuan"] * 2.0
    assert pw_rk[1]["day_cvar95_yuan"] < pw_rk[0]["day_cvar95_yuan"]
    assert pw_pen[1] > pw_pen[0] * 3.0


def test_small_real_2x2_rollout_matches_handwritten_math(base_ctx: dict[str, Any]) -> None:
    cfg_sim, p, phys = base_ctx["cfg_sim"], base_ctx["p"], base_ctx["phys"]
    phys_hr = replace(phys, power_kw=phys.power_kw * 0.9)
    days, n_p = 3, 4
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=n_p, days=days, seed=96000, volatility_tiers=(1.0,), cfg=p
    )
    mats = {}
    for name, phr, exec_strat in (
        ("d00", phys, "passive_da"),
        ("d10", phys_hr, "passive_da"),
        ("d01", phys, "lp_mpc_ar1"),
        ("d11", phys_hr, "headroom_ar1_mpc"),
    ):
        rows = []
        for i in range(n_p):
            c_d, d_d = build_da_plan_from_forecast(phr, p_hat_m[i])
            data = PriceProcessData(p_da=p_da_m[i], p_rt=p_rt_m[i], p_da_hat=p_hat_m[i], seed=96000 + i, days=days)
            r = run_causal_rollout(
                cfg_sim, data, strategy=exec_strat, c_da=c_d, d_da=d_d, cfg=p, return_detail=False
            )
            rows.append(r["daily_net"])
        mats[name] = np.asarray(rows)

    fac = factorial_2x2_analysis(d_a0_b0=mats["d00"], d_a1_b0=mats["d10"], d_a0_b1=mats["d01"], d_a1_b1=mats["d11"])
    m00, m10, m01, m11 = (mats[k].mean(axis=1) for k in ("d00", "d10", "d01", "d11"))
    assert math.isclose(fac["cell_means_yuan"]["A0_B0_非预留被动"], float(np.mean(m00)), rel_tol=1e-12)
    assert math.isclose(fac["interaction_AB"]["mean_diff_yuan"], float(np.mean((m11 - m01) - (m10 - m00))), rel_tol=1e-12)
    assert fac["interaction_AB"]["n_pairs"] == n_p


def test_direct_vs_equivalent_throughput_formulas_self_consistent(massive_json: dict[str, Any]) -> None:
    th = massive_json["throughput"]
    sd = th["subset_direct_measured"]
    fs = th["full_scale_throughput"]
    n_sub = int(sd["n_paths"])
    n_full = int(fs["n_paths"])

    assert sd["lp_ar1_serial_decision_wall_s_measured"] > 0.0
    assert sd["pwl_vectorized_decision_wall_s_measured"] > 0.0
    assert sd["direct_speedup_pwl_vs_lp_ar1"] > 100.0, "零 LP 向量化相对串行在线 LP 的同批直接加速比应显著大于 100 倍"

    lp_per_path = sd["lp_ar1_serial_decision_wall_s_measured"] / n_sub
    equiv_expected_s = lp_per_path * n_full
    assert math.isclose(fs["equiv_lp_ar1_serial_wall_s_extrapolated"], equiv_expected_s, rel_tol=1e-12)
    assert math.isclose(
        fs["equiv_speedup_pwl_at_full_extrapolated_over_measured"],
        fs["equiv_lp_ar1_serial_wall_s_extrapolated"] / fs["pwl_vectorized_full_measured_wall_s"],
        rel_tol=1e-12,
    )
    assert math.isclose(
        sd["direct_speedup_pwl_vs_lp_ar1"],
        sd["lp_ar1_serial_decision_wall_s_measured"] / sd["pwl_vectorized_decision_wall_s_measured"],
        rel_tol=1e-12,
    )


def test_streamlit_massive_mc_expander_live_button_apptest(base_ctx: dict[str, Any]) -> None:
    del base_ctx
    from streamlit.testing.v1 import AppTest

    def _mini_page() -> None:
        from bess_arbitrage.webapp_causal import render_massive_mc_expander

        render_massive_mc_expander()

    at = AppTest.from_function(_mini_page, default_timeout=120).run(timeout=90)
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 0

    sl_n = next(s for s in at.slider if s.key == "massive_mc_live_n")
    sl_d = next(s for s in at.slider if s.key == "massive_mc_live_days")
    sl_n.set_value(100)
    sl_d.set_value(3)
    btn = next(b for b in at.button if b.key == "massive_mc_run_btn")
    btn.click().run(timeout=120)
    assert not at.exception, [e.value for e in at.exception]
    assert any("实时向量化重算完成" in s.value for s in at.success), [s.value for s in at.success]
    saved = at.session_state["massive_mc_live_result"]
    assert saved["n_paths"] == 100 and saved["days"] == 3
    assert saved["max_audit_residual"] < 1e-9


def test_massive_json_schema_full_scale_and_global_reconciliation(massive_json: dict[str, Any]) -> None:
    assert not massive_json.get("is_smoke_run", False), "交付冻结基准必须是正式全量运行，不能是 --smoke"
    assert massive_json["full_mc"]["n_paths"] == 20_000
    assert massive_json["full_mc"]["days_per_path"] == 14
    assert massive_json["full_mc"]["n_simulated_days_total"] == 280_000
    assert massive_json["subset_lp"]["n_paths"] == 128
    assert massive_json["seed_isolation"]["ranges_disjoint"] is True

    chk = massive_json["full_mc"]["frozen_benchmark_prefix_check"]
    assert chk["passive_abs_diff_vs_frozen"] < 1e-9
    assert chk["pwl_abs_diff_vs_frozen"] < 1e-9

    ga = massive_json["global_audit"]
    assert ga["full_max_physical_violation"] < 1e-9
    assert ga["full_settlement_identity_max_residual_yuan"] < 1e-9
    assert ga["subset_max_physical_residual"] < 1e-9
    assert ga["subset_settlement_identity_max_residual_yuan"] < 1e-9
    assert ga["pwl_serial_vs_vectorized_max_daily_diff_yuan"] < 1e-9

    # 递归校验 JSON 中所有浮点数有限（无 NaN / Infinity）
    def _walk(obj: Any) -> None:
        if isinstance(obj, float):
            assert math.isfinite(obj), f"JSON 含非有限浮点数 {obj}"
        elif isinstance(obj, dict):
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)

    _walk(massive_json)


def test_massive_plots_build_figures_with_source_note(massive_json: dict[str, Any]) -> None:
    import plotly.graph_objects as go

    for fn in (massive_mc_sample_convergence_figure, massive_mc_factorial_stress_figure, massive_mc_throughput_pareto_figure):
        fig = fn(massive_json)
        assert isinstance(fig, go.Figure)
        assert len(fig.data) >= 4
        texts = [str(a.text or "") for a in (fig.layout.annotations or ())]
        assert any("演示数据" in t for t in texts), f"{fn.__name__} 缺少演示数据来源标注"


def test_massive_assets_png_magic_size_and_readme_embeds() -> None:
    expected = [
        "55_massive_mc_sample_convergence.png",
        "56_massive_mc_factorial_stress.png",
        "57_massive_mc_throughput_pareto.png",
        "58_streamlit_massive_mc.png",
    ]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for name in expected:
        p = ROOT / "docs" / "assets" / name
        assert p.is_file(), f"缺少图片资产 {name}"
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20 * 1024, f"{name} 体积异常过小 ({len(raw)} 字节)"
        assert f"docs/assets/{name}" in readme, f"README 未嵌入 {name}"


def test_massive_seed_ranges_and_json_pairs_consistency(massive_json: dict[str, Any]) -> None:
    # 全量配对比较中的均值必须等于全量表内对应策略均值（口径 100% 同源）
    strat = massive_json["full_mc"]["strategies"]
    for p in massive_json["full_mc"]["pairwise_comparisons"]:
        assert math.isclose(p["mean_diff_yuan"], p["mean_a_yuan"] - p["mean_b_yuan"], rel_tol=1e-9, abs_tol=1e-9)
        assert math.isfinite(p["mean_diff_yuan"])
        assert 0.0 <= p["win_rate_vs_baseline_pct"] <= 100.0
        assert 0.0 <= p["p_value_t"] <= 1.0

    hr_pair = next(p for p in massive_json["full_mc"]["pairwise_comparisons"] if "预留10%功率被动" in p["label_a"])
    assert math.isclose(hr_pair["mean_a_yuan"], strat["passive_da_hr10"]["risk"]["path_mean_daily_yuan"], rel_tol=1e-12)
    assert math.isclose(hr_pair["mean_b_yuan"], strat["passive_da"]["risk"]["path_mean_daily_yuan"], rel_tol=1e-12)

    pa_mean = strat["passive_da"]["risk"]["path_mean_daily_yuan"]
    pwl_mean = strat["pwl_adp_fast"]["risk"]["path_mean_daily_yuan"]
    pair_pw = next(p for p in massive_json["full_mc"]["pairwise_comparisons"] if "PWL" in p["label_a"])
    assert math.isclose(pair_pw["mean_b_yuan"], pa_mean, rel_tol=1e-12)
    assert math.isclose(pair_pw["mean_a_yuan"], pwl_mean, rel_tol=1e-12)
    assert math.isclose(pair_pw["mean_diff_yuan"], pwl_mean - pa_mean, rel_tol=1e-9)


def test_new_source_and_readme_no_secrets_abs_paths_or_controls() -> None:
    # 用字符串拼接构造敏感片段，避免测试自身字面命中
    needles = [
        "/" + "home" + "/" + "user" + "/",
        "sk" + "-",
        "AK" + "IA",
        "密码" + "=",
    ]
    targets = [
        ROOT / "src" / "bess_arbitrage" / "massive_mc.py",
        ROOT / "src" / "bess_arbitrage" / "webapp_causal.py",
        ROOT / "scripts" / "run_massive_mc_study.py",
        ROOT / "scripts" / "export_massive_mc_charts.py",
        ROOT / "scripts" / "capture_massive_mc_screenshot.py",
        ROOT / "tests" / "test_massive_mc.py",
        ROOT / "README.md",
    ]
    if MASSIVE_JSON_PATH.is_file():
        targets.append(MASSIVE_JSON_PATH)
    for p in targets:
        txt = p.read_text(encoding="utf-8")
        for nd in needles:
            assert nd not in txt, f"{p.name} 含敏感或本机路径片段 {nd!r}"
        bad_ctrl = [ch for ch in txt if ord(ch) < 32 and ch not in "\n\r\t"]
        assert not bad_ctrl, f"{p.name} 含非法控制字符"
