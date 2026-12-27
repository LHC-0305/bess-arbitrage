"""DSCR 偿债塑形模块（debt_sculpting.py）单元测试。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bess_arbitrage.debt_sculpting import (
    SculptingParams,
    run_debt_sculpting_analysis,
    simulate_debt_schedule,
    solve_max_loan_principal,
)
from bess_arbitrage.financing import FinancingParams, compute_financing_report
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def project_result():
    cfg = get_preset("two_charge_two_discharge").to_config()
    return simulate_project(cfg, keep_hourly=False)


def test_exact_parity_with_native_financing_report_all_columns(project_result):
    """无宽限期时，本模块复刻的等额本息/等额本金在全部共享数值列与指标上与原生逐元一致。"""
    p = FinancingParams(
        loan_ratio=0.65,
        loan_annual_rate=0.045,
        loan_term_years=8,
        tax_free_years=1,
        tax_half_years=2,
        depreciation_years=10,
    )
    sp = SculptingParams(grace_period_years=0, sculpt_end_year=8)
    shared_cols = [
        "税前经营现金流(元)",
        "期初贷款余额(元)",
        "偿还本金(元)",
        "支付利息(元)",
        "本息合计(元)",
        "期末贷款余额(元)",
        "折旧额(元)",
        "期末账面净值(元)",
        "全投资应税所得EBIT(元)",
        "全投资弥补亏损(元)",
        "全投资企业所得税(元)",
        "股东应税所得(息税后)(元)",
        "股东弥补亏损(元)",
        "股东口径所得税(元)",
        "期末未弥补亏损池(元)",
        "全投资税后现金流(元)",
        "资本金现金流(元)",
        "可偿债现金流CFADS(元)",
    ]
    for method in ("equal_payment", "equal_principal"):
        native = compute_financing_report(project_result, replace(p, repayment_method=method))
        ours = simulate_debt_schedule(project_result, p, sp, method=method)
        diff = np.max(np.abs(native.schedule_df[shared_cols].to_numpy() - ours["schedule_df"][shared_cols].to_numpy()))
        assert diff < 1e-6, f"{method} 共享列最大偏差 {diff}"

        native_dscr = native.schedule_df["偿债备付率DSCR"].to_numpy(dtype=float)
        ours_dscr = ours["schedule_df"]["偿债备付率DSCR"].to_numpy(dtype=float)
        np.testing.assert_allclose(ours_dscr, native_dscr, rtol=0, atol=1e-10, equal_nan=True)

        for k in ("equity_irr", "equity_npv_yuan", "unlevered_after_tax_irr", "total_interest_yuan", "min_dscr"):
            assert ours["metrics"][k] == pytest.approx(float(native.metrics[k]), abs=1e-8), f"{method} {k}"
        assert abs(float(ours["metrics"]["equity_profit_bridge_residual_yuan"])) < 1e-6
        assert abs(float(ours["metrics"]["principal_repay_diff_yuan"])) < 1e-6


def test_sculpt_interior_dscr_equals_target_and_grace_only_interest(project_result):
    """宽限期只付息（本金=0）；非宽限内点还本年（未触零余额上限）DSCR 精确等于 target_dscr；合同到期清零。"""
    target = 1.25
    sp = SculptingParams(target_dscr=target, grace_period_years=2, sculpt_end_year=9)
    p = FinancingParams(loan_annual_rate=0.048)
    loan = 400_000.0
    out = simulate_debt_schedule(project_result, p, sp, loan_principal_yuan=loan, method="sculpt")
    df = out["schedule_df"]

    grace = df.iloc[:2]
    assert np.allclose(grace["偿还本金(元)"], 0.0, atol=1e-9)
    assert np.allclose(grace["支付利息(元)"], loan * p.loan_annual_rate, atol=1e-6)

    seq = df["运行年"].to_numpy()
    b_start = df["期初贷款余额(元)"].to_numpy()
    prin = df["偿还本金(元)"].to_numpy()
    interior_mask = (seq > 2) & (seq < 9) & (prin < b_start - 1e-3)
    if np.any(interior_mask):
        dscr_in = df["偿债备付率DSCR"].to_numpy()[interior_mask]
        np.testing.assert_allclose(dscr_in, target, rtol=0, atol=1e-9)

    # 手算恒等式逐年核对：P_t = min(B_start, max(0, CFADS/target - I_t))（除宽限与到期结清年）
    cfads = df["可偿债现金流CFADS(元)"].to_numpy()
    intr = df["支付利息(元)"].to_numpy()
    for i in range(len(df)):
        s = i + 1
        if b_start[i] <= 1e-9:
            assert prin[i] == 0.0
        elif s <= 2:
            expected = 0.0
            assert abs(prin[i] - expected) < 1e-6
        elif s < 9:
            expected = min(b_start[i], max(0.0, cfads[i] / target - intr[i]))
            assert abs(prin[i] - expected) < 1e-6
        assert abs(df["期末贷款余额(元)"].iloc[i] - max(0.0, b_start[i] - prin[i])) < 1e-6

    # 到期不欠贷：最后一期结清全部本金
    assert abs(float(df["期末贷款余额(元)"].iloc[-1])) < 1e-6
    assert abs(float(df["偿还本金(元)"].sum()) - loan) < 1e-6
    assert abs(float(out["metrics"]["equity_profit_bridge_residual_yuan"])) < 1e-6


def test_max_loan_monotonicity_boundary_and_ltv_cap(project_result):
    """DSCR 约束区内 target_dscr 越高、利率越高 L_max 越小；L_max 处期末刚好还清且最小 DSCR 恰为目标值。"""
    p1 = FinancingParams(loan_annual_rate=0.045)
    p2 = FinancingParams(loan_annual_rate=0.060)
    sp_loose = SculptingParams(
        target_dscr=1.30, grace_period_years=1, sculpt_end_year=5, ltv_cap_ratio=0.90
    )
    sp_tight = SculptingParams(
        target_dscr=1.60, grace_period_years=1, sculpt_end_year=5, ltv_cap_ratio=0.90
    )
    cap_hi = 0.90 * float(project_result.metrics["capex_total_yuan"])

    l_loose = solve_max_loan_principal(project_result, p1, sp_loose, method="sculpt")
    l_tight = solve_max_loan_principal(project_result, p1, sp_tight, method="sculpt")
    l_high_r = solve_max_loan_principal(project_result, p2, sp_tight, method="sculpt")
    assert l_loose < cap_hi - 1.0, "5 年短期限下 L_max 应小于 LTV 上限（进入 DSCR 现金流约束区）"
    assert l_tight < l_loose - 1.0
    assert l_high_r < l_tight - 1.0

    # 在 L_max 处不放气球款：第 5 年末贷款余额归零（容差 1e-3 元），且最小还本期 DSCR == target_dscr
    out_max = simulate_debt_schedule(
        project_result, p1, sp_tight, loan_principal_yuan=l_tight, method="sculpt", force_payoff_at_end=False
    )
    assert float(out_max["schedule_df"]["期末贷款余额(元)"].iloc[4]) <= 1e-3
    assert float(out_max["metrics"]["min_amort_dscr"]) == pytest.approx(sp_tight.target_dscr, abs=1e-5)
    assert abs(float(out_max["metrics"]["balloon_total_yuan"])) < 1e-9

    # 微超 L_max 后，第 5 年末将剩余未清本金（超过 1 元）或宽限期 ICR 跌破底线
    m_over = simulate_debt_schedule(
        project_result, p1, sp_tight, loan_principal_yuan=l_tight + 10_000.0, method="sculpt", force_payoff_at_end=False
    )
    assert float(m_over["schedule_df"]["期末贷款余额(元)"].iloc[4]) > 1.0

    # LTV 上限单独约束生效：把 ltv_cap_ratio 卡到 0.2，L_max 恰等于 0.2*CAPEX
    sp_low_ltv = replace(sp_tight, ltv_cap_ratio=0.2)
    l_low_ltv = solve_max_loan_principal(project_result, p1, sp_low_ltv, method="sculpt")
    assert l_low_ltv == pytest.approx(0.2 * float(project_result.metrics["capex_total_yuan"]), rel=1e-9)


def test_zero_loan_equals_unlevered_and_run_analysis_shapes(project_result):
    """零贷款时无利息无还本，资本金 IRR = 全投资税后 IRR；run 分析输出表结构完整、口径自洽。"""
    p = FinancingParams(loan_ratio=0.7)
    sp = SculptingParams(target_dscr=1.3, grace_period_years=1, sculpt_end_year=8)
    zero_out = simulate_debt_schedule(project_result, p, sp, loan_principal_yuan=0.0, method="sculpt")
    assert zero_out["metrics"]["min_dscr"] is None
    assert abs(float(zero_out["metrics"]["total_interest_yuan"])) < 1e-9
    assert float(zero_out["metrics"]["equity_irr"]) == pytest.approx(
        float(zero_out["metrics"]["unlevered_after_tax_irr"]), abs=1e-12
    )

    res = run_debt_sculpting_analysis(project_result, params=p, sculpt_params=sp)
    assert len(res.comparison_df) == 3
    assert set(res.comparison_df["贷款本金(元)"].round(6)) == {round(res.common_loan_principal_yuan, 6)}
    assert res.summary["max_loan_equal_payment_yuan"] <= res.summary["ltv_cap_loan_yuan"] + 1e-6
    assert res.summary["max_loan_sculpt_yuan"] <= res.summary["ltv_cap_loan_yuan"] + 1e-6
    assert len(res.schedule_df) == 3 * len(project_result.yearly)
    assert isinstance(res.summary["max_loan_gain_vs_best_standard_yuan"], float)


def test_invalid_params_raise():
    with pytest.raises(ValueError):
        SculptingParams(target_dscr=0.9)
    with pytest.raises(ValueError):
        SculptingParams(grace_min_interest_cover=0.8)
    with pytest.raises(ValueError):
        SculptingParams(ltv_cap_ratio=0.95)
    with pytest.raises(ValueError):
        SculptingParams(grace_period_years=-1)
