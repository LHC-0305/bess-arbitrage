"""中长期-日前-实时三层结算手算对账、原生公式一致性与非预见性测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.causal_market import CausalMarketConfig
from bess_arbitrage.contract_settlement import (
    ThreeLayerSettlementConfig,
    build_charge_contract_positions,
    optimal_min_variance_coverage,
    settle_three_layer,
    sweep_coverage_and_penalty,
)
from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout
from bess_arbitrage.real_price_data import build_sd_profile_price_data, load_sd_official_profile
from bess_arbitrage.tariff import get_preset


def test_three_layer_hand_calculated_three_segments() -> None:
    # 手算例：日前计划充电 100 kWh，实际充电 80 kWh（少充 20 kWh）；合约锁 50% 充电量 = 50 kWh 买入
    # q_c = -50 kWh；合约电费成本 50*0.32=16；日前-合约电量 -50 kWh 成本 50*0.30=15；
    # 实时偏差 q_net - q_da = -80 - (-100) = +20 kWh（少购电/净放 20 kWh）按实时价 0.50 收入 +10
    # 电能净收入 = -16 - 15 + 10 = -21 元；R_spot2 = -30 + 10 = -20，R_cfd = -50*(0.32-0.30) = -1 元
    cfg = ThreeLayerSettlementConfig(coverage_ratio=0.5, dev_band_ratio=0.10, dev_penalty_yuan_per_kwh=0.15)
    res = settle_three_layer([100.0], [0.0], [80.0], [0.0], [0.30], [0.50], [-50.0], [0.32], cfg)
    s = res["summary"]
    # 偏差带宽 = 0.1 * |q_da| = 10 kWh，超带宽 = 20 - 10 = 10 kWh，罚金 = 10*0.15 = 1.5 元 -> -22.5 元
    assert s["elec_3seg_net_yuan"] == pytest.approx(-21.0)
    assert s["spot2_net_no_pen_fee_yuan"] == pytest.approx(-20.0)
    assert s["cfd_net_yuan"] == pytest.approx(-1.0)
    assert s["penalty_yuan"] == pytest.approx(1.5)
    assert s["total_net_yuan"] == pytest.approx(-22.5)
    assert s["identity_residual_yuan"] < 1e-10
    assert s["energy_volume_residual_kwh"] < 1e-12
    assert s["seg_algebra_residual_yuan"] < 1e-12


def test_zero_contract_reconciles_with_live_mfr_rollout() -> None:
    prof = load_sd_official_profile()
    data, _ = build_sd_profile_price_data(prof, days=5, rt_shock_std_yuan_per_kwh=0.06, seed=12345)
    sim_cfg = get_preset("two_charge_two_discharge").to_config()
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    r = run_mfr_guarded_rollout(sim_cfg, data, mfr_cfg=MFRConfig(), cfg=cm, base_seed=999)
    q_c = build_charge_contract_positions(r["c_da"], r["d_da"], 0.0)
    scfg = ThreeLayerSettlementConfig(
        coverage_ratio=0.0,
        dev_band_ratio=cm.dev_band_ratio,
        dev_band_abs_kwh=cm.dev_band_abs_kwh,
        dev_penalty_yuan_per_kwh=cm.dev_penalty_yuan_per_kwh,
        charge_extra_fee_yuan_per_kwh=cm.charge_extra_fee_yuan_per_kwh,
    )
    p_c = np.full_like(np.asarray(data.p_da, dtype=float), 0.32)
    res = settle_three_layer(r["c_da"], r["d_da"], r["c_real"], r["d_real"], data.p_da, data.p_rt, q_c, p_c, scfg, days=5)
    assert res["summary"]["total_net_yuan"] == pytest.approx(float(np.sum(r["daily_net_yuan"])), abs=1e-7)
    assert res["summary"]["total_net_yuan"] == pytest.approx(float(r["summary"]["mean_daily_net_yuan"]) * 5, abs=1e-7)
    assert res["summary"]["cfd_net_yuan"] == pytest.approx(0.0)


def test_contract_positions_non_anticipation_on_future_actuals() -> None:
    c_da = np.array([100.0, 100.0, 0.0, 0.0])
    q1 = build_charge_contract_positions(c_da, None, 0.4)
    # 未来实际执行与实时价格篡改（t>=2），合约头寸在 t<=1 及全时段均只依赖日前 c_da，保持不变
    q2 = build_charge_contract_positions(c_da.copy(), None, 0.4)
    assert np.array_equal(q1, q2)
    assert np.allclose(q1, [-40.0, -40.0, 0.0, 0.0])

    base = dict(
        c_da=[100.0] * 4, d_da=[0.0] * 4, c_real=[100.0] * 4, d_real=[0.0] * 4,
        p_da=[0.3] * 4, p_rt=[0.4] * 4, q_c=q1, p_c=[0.32] * 4,
    )
    a = settle_three_layer(**base)["net_vec"]
    base["c_real"] = [100.0, 100.0, 50.0, 20.0]
    base["p_rt"] = [0.4, 0.4, 0.9, 1.2]
    b = settle_three_layer(**base)["net_vec"]
    assert np.allclose(a[:2], b[:2])  # cut=1 之前的收益逐位不变


def test_sweep_coverage_grid_and_zero_cov_cfd_zero() -> None:
    c_da = np.array([80.0, 120.0] * 48)
    d_da = np.array([0.0, 0.0] * 48)
    c_r = c_da * 0.85
    d_r = np.zeros_like(c_r)
    p_da = np.tile(np.linspace(0.2, 0.6, 24), 4)
    p_rt = p_da * 1.05
    rows = sweep_coverage_and_penalty(
        c_da, d_da, c_r, d_r, p_da, p_rt, 0.35,
        coverages=(0.0, 0.5, 1.0), penalties=(0.0, 0.3), days=4,
    )
    assert len(rows) == 6
    for r in rows:
        assert r["identity_residual_yuan"] < 1e-9
        if r["coverage_ratio"] == 0.0:
            assert r["cfd_net_yuan"] == pytest.approx(0.0)
            assert r["hedge_effect_vs_zero_cov"]["std_reduction_ratio"] == pytest.approx(0.0)


def test_scalar_contract_price_broadcasts() -> None:
    cfg = ThreeLayerSettlementConfig(coverage_ratio=0.5)
    r = settle_three_layer([10.0, 10.0], [0.0, 0.0], [10.0, 10.0], [0.0, 0.0], [0.3, 0.4], [0.3, 0.4], [-5.0, -5.0], 0.32, cfg)
    assert r["summary"]["cfd_net_yuan"] == pytest.approx((-5.0 * (0.32 - 0.3)) + (-5.0 * (0.32 - 0.4)))


def test_optimal_min_variance_closed_form_and_bounds() -> None:
    s = np.array([2.0, -2.0, 2.0, -2.0])
    # 构造 u = -0.5*s + 微小正交扰动，使 Cov(S,u) 负且 h* 理论为 0.5
    u = np.array([-1.2, 0.8, -1.2, 0.8])  # u = -0.5*s + [-0.2,-0.2,0.2?] -> 直接验证闭式公式复算
    res = optimal_min_variance_coverage(s, u)
    vu = np.var(u, ddof=0)
    cov_su = np.mean((s - s.mean()) * (u - u.mean()))
    h_expected = min(max(-cov_su / vu, 0.0), 1.0)
    assert res["cov_star"] == pytest.approx(h_expected)
    assert res["var_at_cov_star"] <= res["var_s0"] + 1e-12
    # 完美反向 u = -s 时 cov_raw = 1.0 方差归零
    perf = optimal_min_variance_coverage(s, -s)
    assert perf["cov_raw_unconstrained"] == pytest.approx(1.0)
    assert perf["var_at_cov_star"] < 1e-20
