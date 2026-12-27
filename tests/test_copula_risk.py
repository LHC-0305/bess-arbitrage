"""高斯 Copula 尾部风险模块（copula_risk.py）单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.copula_risk import (
    FACTOR_KEYS,
    CopulaRiskParams,
    build_correlation_matrix,
    run_copula_risk_analysis,
    sample_copula_factors,
    theoretical_spearman_from_gaussian,
)
from bess_arbitrage.simulation import run_physical_simulation, run_project_from_physical
from bess_arbitrage.tariff import get_preset
from bess_arbitrage.uncertainty import RiskBounds


def test_correlation_matrix_presets_and_validation():
    r_ind = build_correlation_matrix("independent")
    np.testing.assert_allclose(r_ind, np.eye(4), atol=0)

    r_adv = build_correlation_matrix("adverse_tail")
    assert r_adv[0, 1] == pytest.approx(0.56)
    assert r_adv[0, 2] == pytest.approx(-0.56)
    assert r_adv[0, 3] == pytest.approx(-0.40)
    assert r_adv[2, 3] == pytest.approx(0.35)
    np.linalg.cholesky(r_adv)  # 必须正定

    with pytest.raises(ValueError):
        build_correlation_matrix("custom", [[1.0, 0.3], [0.3, 1.0]])  # 非 4×4
    with pytest.raises(ValueError):
        build_correlation_matrix("custom", [[1, 0.2, 0, 0], [0.1, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])  # 不对称
    with pytest.raises(ValueError):
        build_correlation_matrix("custom", [[1.1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])  # 对角非 1
    with pytest.raises(ValueError):
        # 非正定矩阵：r01=0.95, r02=0.95, r12=-0.95 违反正半定必要条件
        build_correlation_matrix("custom", [[1, 0.95, 0.95, 0], [0.95, 1, -0.95, 0], [0.95, -0.95, 1, 0], [0, 0, 0, 1]])


def test_marginal_stratification_exact_and_spearman_converges_to_theory():
    """每个因子边际分层误差 < 1e-12；N=600 时经验 Spearman 逼近理论 6/π·arcsin(R/2)；独立阵退化为独立 LHS。"""
    b = RiskBounds()
    r = build_correlation_matrix("adverse_tail")
    n = 600
    sdf, _ = sample_copula_factors(corr_matrix=r, bounds=b, n_samples=n, seed=42)
    u_ref = (np.arange(n, dtype=float) + 0.5) / float(n)

    lows = (b.spread_mult_low, b.cycle_budget_mult_low, b.unit_cost_mult_low, b.discount_rate_shift_low)
    highs = (b.spread_mult_high, b.cycle_budget_mult_high, b.unit_cost_mult_high, b.discount_rate_shift_high)
    for col, lo, hi in zip(FACTOR_KEYS, lows, highs, strict=True):
        u_rec = np.sort((sdf[col].to_numpy() - lo) / (hi - lo))
        assert np.max(np.abs(u_rec - u_ref)) < 1e-12

    emp_sp = sdf[list(FACTOR_KEYS)].corr(method="spearman").to_numpy()
    pairs_err = []
    for i in range(4):
        for j in range(i + 1, 4):
            pairs_err.append(abs(emp_sp[i, j] - theoretical_spearman_from_gaussian(r[i, j])))
    assert float(np.mean(pairs_err)) < 0.05, f"Spearman 收敛平均偏差 {np.mean(pairs_err)}"

    # 独立矩阵 R=I 时列间经验 Spearman 绝对值接近 0
    sdf_i, _ = sample_copula_factors(corr_matrix=np.eye(4), bounds=b, n_samples=n, seed=42)
    sp_ind = sdf_i[list(FACTOR_KEYS)].corr(method="spearman").to_numpy()
    off = [abs(sp_ind[i, j]) for i in range(4) for j in range(i + 1, 4)]
    assert max(off) < 0.12


@pytest.fixture(scope="module")
def copula_e2e_result():
    cfg = get_preset("two_charge_two_discharge").to_config().clone_with(financial={"project_years": 8})
    return cfg, run_copula_risk_analysis(cfg, params=CopulaRiskParams(n_samples=24, max_workers=2))


def test_copula_end_to_end_tail_worsening_and_attribution(copula_e2e_result):
    cfg, res = copula_e2e_result
    s = res.summary
    # 边际分布严格一致（CRN + 精确分层重排）
    assert s["max_marginal_stratification_error"] < 1e-12
    assert len(res.comparison_df) == 2

    # 离散 Expected Shortfall 数学性质：最差 k=⌈αN⌉ 个均值 ≤ 线性插值 P5 分位，故下行 CVaR ≥ 下行 VaR
    for _, row in res.comparison_df.iterrows():
        assert int(row["CVaR尾部样本数k"]) == 2
        assert row["CVaR_95平均最差NPV(元)"] <= row["P5分位NPV左尾门槛(元)"] + 1e-6
        assert row["下行CVaR_95相对均值(元)"] >= row["下行VaR_95相对均值(元)"] - 1e-6
        assert row["下行CVaR_95相对均值(元)"] >= -1e-6

    # 尾部不利共振下 CVaR 显著恶化，NPV<0 与 IRR 不达标概率上升
    assert s["cvar_worsening_yuan"] > 50_000.0
    assert s["adverse_npv_negative_prob"] > s["independent_npv_negative_prob"]
    assert s["adverse_irr_below_prob"] > s["independent_irr_below_prob"]

    # 尾部驱动机制验证：adverse_tail 最差 k 样本中造价系数高于总体均值（成本超支共振）
    td = res.tail_drivers_df
    cost_row = td[(td["方案键"] == "adverse_tail") & (td["因子"] == "造价系数")].iloc[0]
    spread_row = td[(td["方案键"] == "adverse_tail") & (td["因子"] == "价差系数")].iloc[0]
    dev_col = "尾部偏离幅度(尾部均值−全体均值)"
    assert float(cost_row[dev_col]) > 0.0
    assert float(spread_row[dev_col]) < 0.0


def test_sample_factor_evaluation_matches_v040_uncertainty_formula(copula_e2e_result):
    """抽查样本行：用 v0.4 uncertainty.py 原生物理/财务重算公式独立复算，NPV/IRR 与本模块输出逐元一致。"""
    cfg, res = copula_e2e_result
    sdf_ind = res.samples_df[res.samples_df["方案键"] == "independent"].head(2)
    base_cycles = float(cfg.dispatch.max_cycles_per_day)
    base_uc = float(cfg.financial.unit_cost_yuan_per_wh)
    base_add = float(cfg.financial.additional_capex_yuan)

    for _, row in sdf_ind.iterrows():
        s_m, c_m, u_m, d_s = float(row["价差系数"]), float(row["循环预算系数"]), float(row["造价系数"]), float(row["折现率偏移"])
        cfg_p = cfg.clone_with(dispatch={"max_cycles_per_day": base_cycles * c_m})
        phys = run_physical_simulation(cfg_p, spread_multiplier=s_m, keep_hourly=False, max_workers=2)
        cfg_f = cfg.clone_with(
            dispatch={"max_cycles_per_day": base_cycles * c_m},
            financial={
                "unit_cost_yuan_per_wh": base_uc * u_m,
                "additional_capex_yuan": base_add * u_m,
                "discount_rate": float(cfg.financial.discount_rate) + d_s,
            },
        )
        ref = run_project_from_physical(phys, cfg_f)
        assert float(ref.metrics["npv_yuan"]) == pytest.approx(float(row["税前NPV(元)"]), abs=1e-6)
        if ref.metrics["irr"] is not None:
            assert float(ref.metrics["irr"]) == pytest.approx(float(row["税前IRR"]), abs=1e-12)


def test_copula_invalid_params_and_bounds_raise():
    with pytest.raises(ValueError):
        CopulaRiskParams(n_samples=4)
    # k=1（最小值样本）在数学上为合法 Expected Shortfall 特例，允许用于冒烟测试
    assert CopulaRiskParams(n_samples=10, alpha_tail=0.05).n_samples == 10
    with pytest.raises(ValueError):
        CopulaRiskParams(alpha_tail=0.3)

    cfg = get_preset("two_charge_two_discharge").to_config()
    with pytest.raises(ValueError):
        run_copula_risk_analysis(
            cfg,
            bounds=RiskBounds(discount_rate_shift_low=-0.20),  # 使折现率下限跌破 0.5%，在跑 LP 前即抛错
            params=CopulaRiskParams(n_samples=8),
        )
