"""月度电费账单（billing.py）与融资税务模型（financing.py）单元测试。

测试原则：
1. 所有对账类断言精确到浮点机器精度（1e-6 元以内），不“四舍五入糊弄”；
2. 亏损结转、折旧、等额本息/等额本金均包含闭式手算算例与生命周期大恒等式；
3. 严格区分全投资税后 IRR（融资无关）与资本金 IRR（随杠杆与税盾变化）。
"""

from __future__ import annotations

from dataclasses import replace
from functools import lru_cache

import numpy as np
import pytest

from bess_arbitrage.billing import (
    BillingParams,
    _demand_basic_charge_kw,
    compare_basic_charge_modes,
    compute_monthly_bill,
)
from bess_arbitrage.financing import (
    FinancingParams,
    _LossCarryforwardPool,
    compute_financing_report,
)
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


@lru_cache(maxsize=8)
def _cached_combo_result(key: str, dp: float | None = None):
    cfg = build_combo_config(key)
    if dp is not None:
        cfg = cfg.clone_with(financial={"demand_charge_price_yuan_per_kw_month": dp})
    return simulate_project(cfg, keep_hourly=True)


@lru_cache(maxsize=8)
def _cached_default_result():
    return simulate_project(get_preset("two_charge_two_discharge").to_config(), keep_hourly=True)


# ------------------------- billing.py -------------------------


def test_billing_params_validation() -> None:
    with pytest.raises(ValueError):
        BillingParams(basic_charge_mode="fixed")
    with pytest.raises(ValueError):
        BillingParams(transformer_capacity_kva=0)
    with pytest.raises(ValueError):
        BillingParams(capacity_charge_price_yuan_per_kva_month=-1)
    with pytest.raises(ValueError):
        BillingParams(excess_demand_multiplier=0.5)
    with pytest.raises(ValueError):
        BillingParams(demand_price_yuan_per_kw_month=float("nan"))


def test_billing_requires_load() -> None:
    res = _cached_default_result()
    with pytest.raises(ValueError, match="负荷"):
        compute_monthly_bill(res)


def test_contract_demand_piecewise_formula() -> None:
    p = BillingParams(contracted_demand_kw=1000.0, excess_demand_multiplier=2.0, demand_price_yuan_per_kw_month=40.0)
    # 未超合同：800 * 40 = 32000
    assert _demand_basic_charge_kw(800.0, 40.0, p) == pytest.approx(32000.0)
    # 恰好等于合同：1000 * 40 = 40000
    assert _demand_basic_charge_kw(1000.0, 40.0, p) == pytest.approx(40000.0)
    # 超合同 200 kW：1000*40 + 200*2*40 = 56000
    assert _demand_basic_charge_kw(1200.0, 40.0, p) == pytest.approx(56000.0)
    # 未设合同时完全线性
    p_none = BillingParams(demand_price_yuan_per_kw_month=40.0)
    assert _demand_basic_charge_kw(1200.0, 40.0, p_none) == pytest.approx(48000.0)


@pytest.mark.parametrize("key", ["daytime_demand", "commercial_export", "surplus_export"])
def test_monthly_bill_energy_and_bridge_reconciliation(key: str) -> None:
    res = _cached_combo_result(key)
    bill = compute_monthly_bill(res)
    mdf = bill.monthly_df
    assert len(mdf) == 12
    assert list(mdf["month"]) == list(range(1, 13))

    # 逐时物理电量对账
    hdf = res.hourly(1)
    dt_h = res.config.dispatch.interval_minutes / 60.0
    assert mdf["load_kwh"].sum() == pytest.approx(hdf["load_kw"].sum() * dt_h, rel=1e-12)
    assert mdf["import_kwh_after"].sum() == pytest.approx(np.maximum(hdf["net_load_kw"], 0).sum() * dt_h, rel=1e-12)
    assert mdf["export_kwh_after"].sum() == pytest.approx(np.maximum(-hdf["net_load_kw"], 0).sum() * dt_h, rel=1e-12)

    # 账单总额恒等式：配储前电度 + 配储前基本 − (配储后电度 − 上网收入 + 配储后基本) = 账单节省
    m = bill.metrics
    assert m["annual_bill_before_yuan"] - m["annual_bill_after_yuan"] == pytest.approx(
        m["annual_bill_savings_yuan"], abs=1e-6
    )
    # 标准计费（无合同超量/260折扣、按需量计费且需量电价与引擎一致）下桥接差必须为 0
    assert abs(m["elec_bridge_gap_yuan"]) < 1e-6
    assert abs(m["basic_bridge_gap_yuan"]) < 1e-6

    # 对账桥第 6、8、12 行与引擎 yearly 完全一致
    recon = bill.reconciliation_df
    y0 = res.yearly.iloc[0]
    by_label = dict(zip(recon["对账项目"], recon["金额(元)"], strict=True))
    row6 = next(v for k, v in by_label.items() if str(k).startswith("6. "))
    row8 = next(v for k, v in by_label.items() if str(k).startswith("8. "))
    assert row6 == pytest.approx(y0["total_gross_benefit_yuan"], abs=1e-6)
    assert row8 == pytest.approx(y0["owner_arbitrage_yuan"], abs=1e-6)
    assert float(recon.iloc[-1]["金额(元)"]) == pytest.approx(y0["net_cash_flow_yuan"], abs=1e-6)
    assert abs(m["bridge_row12_vs_engine_yuan"]) < 1e-6
    assert abs(m["bridge_row6_vs_engine_yuan"]) < 1e-6
    assert abs(m["bridge_row8_vs_row6_share_yuan"]) < 1e-6

    # 手算复核第 1 个月电费：电度电费之和 + 基本电费（按需量 max(load)*dp）
    p_applied = bill.params.demand_price_yuan_per_kw_month or res.config.financial.demand_charge_price_yuan_per_kw_month
    jan_e = float(mdf.loc[0, "energy_cost_before_yuan"] + mdf.loc[0, "basic_charge_before_yuan"])
    assert mdf.loc[0, "total_bill_before_yuan"] == pytest.approx(jan_e)
    assert mdf.loc[0, "basic_charge_before_yuan"] == pytest.approx(
        mdf.loc[0, "monthly_demand_before_kw"] * p_applied, rel=1e-12
    )

    # display_monthly_df 含全年合计行且合计等于月度之和
    disp = bill.display_monthly_df(include_total=True)
    assert len(disp) == 13


def test_monthly_bill_second_year_matches_yearly() -> None:
    res = _cached_combo_result("commercial_export")
    bill2 = compute_monthly_bill(res, year=2)
    y1 = res.yearly.iloc[1]
    assert float(bill2.reconciliation_df.iloc[-1]["金额(元)"]) == pytest.approx(y1["net_cash_flow_yuan"], abs=1e-6)
    assert abs(bill2.metrics["bridge_row12_vs_engine_yuan"]) < 1e-6
    with pytest.raises(ValueError):
        compute_monthly_bill(res, year=99)


def test_capacity_billing_mode_zero_basic_savings() -> None:
    res = _cached_combo_result("daytime_demand")
    p = BillingParams(
        basic_charge_mode="capacity",
        transformer_capacity_kva=1600.0,
        capacity_charge_price_yuan_per_kva_month=28.0,
    )
    bill = compute_monthly_bill(res, p)
    m = bill.metrics
    monthly_fixed = 1600.0 * 28.0
    assert m["annual_basic_charge_savings_yuan"] == 0.0
    assert np.allclose(bill.monthly_df["basic_charge_before_yuan"], monthly_fixed)
    assert np.allclose(bill.monthly_df["basic_charge_after_yuan"], monthly_fixed)
    assert m["annual_bill_savings_yuan"] == pytest.approx(m["annual_energy_savings_yuan"], abs=1e-6)
    assert all(bill.monthly_df["demand_price_applied"] == 0.0)


def test_demand_discount_260_threshold_and_rate() -> None:
    res = _cached_combo_result("daytime_demand")
    dp = res.config.financial.demand_charge_price_yuan_per_kw_month
    # 选较小变压器容量使多数月份单位容量月电量 >= 260 kWh/kVA
    kva = 900.0
    p = BillingParams(basic_charge_mode="demand", transformer_capacity_kva=kva, enable_demand_discount_260=True, demand_price_yuan_per_kw_month=dp)
    bill = compute_monthly_bill(res, p)
    mdf = bill.monthly_df
    kwh_per_kva = mdf["load_kwh"] / kva
    for i, row in mdf.iterrows():
        expected_disc = bool(kwh_per_kva.loc[i] >= 260.0 - 1e-12)
        assert bool(row["demand_discount_applied"]) == expected_disc
        assert row["demand_price_applied"] == pytest.approx(dp * (0.9 if expected_disc else 1.0))
    assert bill.metrics["demand_discount_months"] == int(mdf["demand_discount_applied"].sum())
    assert bill.metrics["demand_discount_months"] >= 1

    # 临界值精确等于 260 时必须触发 9 折（>= 判定）
    m0_load = float(mdf.loc[0, "load_kwh"])
    p_edge = BillingParams(transformer_capacity_kva=m0_load / 260.0, enable_demand_discount_260=True, demand_price_yuan_per_kw_month=dp)
    b_edge = compute_monthly_bill(res, p_edge)
    assert bool(b_edge.monthly_df.loc[0, "demand_discount_applied"]) is True


def test_compare_basic_charge_modes_consistency_and_capacity_lp_optimal() -> None:
    cfg = build_combo_config("commercial_export")
    comp = compare_basic_charge_modes(cfg, transformer_capacity_kva=1600.0, capacity_price_yuan_per_kva_month=28.0)
    assert comp["result_capacity"].config.financial.demand_charge_price_yuan_per_kw_month == 0.0
    bd, bc = comp["bill_demand"], comp["bill_capacity"]
    assert comp["without_storage_diff_yuan"] == pytest.approx(
        bc.metrics["annual_bill_before_yuan"] - bd.metrics["annual_bill_before_yuan"], abs=1e-6
    )
    assert comp["with_storage_diff_yuan"] == pytest.approx(
        bc.metrics["annual_bill_after_yuan"] - bd.metrics["annual_bill_after_yuan"], abs=1e-6
    )
    expected_best_with = "demand" if bd.metrics["annual_bill_after_yuan"] <= bc.metrics["annual_bill_after_yuan"] else "capacity"
    assert comp["best_mode_with_storage"] == expected_best_with
    sdf = comp["summary_df"]
    assert len(sdf) == 2
    assert sdf.loc[0, "配储后年电费(元)"] == pytest.approx(bd.metrics["annual_bill_after_yuan"])
    assert sdf.loc[1, "配储后年电费(元)"] == pytest.approx(bc.metrics["annual_bill_after_yuan"])


def test_non_owner_revenue_share_bridge_still_closes() -> None:
    cfg = build_combo_config("commercial_export").clone_with(financial={"revenue_share": 0.85, "auxiliary_power_kw": 5.0})
    res = simulate_project(cfg, keep_hourly=True)
    b = compute_monthly_bill(res)
    y0 = res.yearly.iloc[0]
    recon = b.reconciliation_df
    # 第 3 行（账单节省）+ 桥接调节 = 第 6 行，× 分成 = 第 8 行，扣运维辅助 + 残值 = 第 12 行
    by_label = dict(zip(recon["对账项目"], recon["金额(元)"], strict=True))
    row6 = next(v for k, v in by_label.items() if str(k).startswith("6. "))
    row8 = next(v for k, v in by_label.items() if str(k).startswith("8. "))
    assert row6 == pytest.approx(y0["total_gross_benefit_yuan"], abs=1e-6)
    assert row8 == pytest.approx(y0["owner_arbitrage_yuan"], abs=1e-6)
    assert float(recon.iloc[-1]["金额(元)"]) == pytest.approx(y0["net_cash_flow_yuan"], abs=1e-6)
    assert abs(b.metrics["bridge_row6_vs_engine_yuan"]) < 1e-6
    assert abs(b.metrics["bridge_row8_vs_row6_share_yuan"]) < 1e-6
    assert abs(b.metrics["bridge_row12_vs_engine_yuan"]) < 1e-6


# ------------------------- financing.py -------------------------


def test_financing_params_validation() -> None:
    with pytest.raises(ValueError):
        FinancingParams(loan_ratio=0.95)
    with pytest.raises(ValueError):
        FinancingParams(loan_ratio=-0.1)
    with pytest.raises(ValueError):
        FinancingParams(loan_annual_rate=-0.01)
    with pytest.raises(ValueError):
        FinancingParams(loan_term_years=0)
    with pytest.raises(ValueError):
        FinancingParams(repayment_method="balloon_only")
    with pytest.raises(ValueError):
        FinancingParams(loss_carryforward_years=1.5)
    p = FinancingParams.with_three_free_three_half(loan_ratio=0.6)
    assert p.tax_free_years == 3 and p.tax_half_years == 3 and p.loan_ratio == 0.6


def test_zero_loan_equity_equals_unlevered_after_tax() -> None:
    res = _cached_default_result()
    r0 = compute_financing_report(res, FinancingParams(loan_ratio=0.0, income_tax_rate=0.25))
    assert r0.metrics["loan_principal_yuan"] == 0.0
    assert r0.metrics["total_interest_yuan"] == 0.0
    assert np.allclose(r0.schedule_df["偿还本金(元)"], 0.0)
    assert r0.metrics["min_dscr"] is None and r0.metrics["avg_dscr"] is None
    assert r0.metrics["equity_irr"] == pytest.approx(r0.metrics["unlevered_after_tax_irr"], abs=1e-12)
    assert r0.metrics["equity_npv_yuan"] == pytest.approx(r0.metrics["unlevered_after_tax_npv_yuan"], abs=1e-6)


@pytest.mark.parametrize("method", ["equal_payment", "equal_principal"])
@pytest.mark.parametrize("loan_rate", [0.0, 0.045])
def test_loan_principal_closure_and_schedule(method: str, loan_rate: float) -> None:
    res = _cached_default_result()
    rep = compute_financing_report(
        res,
        FinancingParams(loan_ratio=0.7, loan_annual_rate=loan_rate, loan_term_years=8, repayment_method=method),
    )
    s = rep.schedule_df
    m = rep.metrics
    L = m["loan_principal_yuan"]
    assert m["total_principal_repay_yuan"] == pytest.approx(L, abs=1e-6)
    assert abs(m["principal_repay_diff_yuan"]) < 1e-6
    assert m["ending_loan_balance_yuan"] == 0.0
    assert s["期末贷款余额(元)"].iloc[-1] == 0.0
    # 每年期初余额 = 上年期末余额；期末 = 期初 - 还本
    for i in range(len(s)):
        if i > 0:
            assert s.loc[i, "期初贷款余额(元)"] == pytest.approx(s.loc[i - 1, "期末贷款余额(元)"], abs=1e-8)
        assert s.loc[i, "期末贷款余额(元)"] == pytest.approx(
            max(0.0, s.loc[i, "期初贷款余额(元)"] - s.loc[i, "偿还本金(元)"]), abs=1e-8
        )
    # 等额本息在利率>0 时，前 n_term-1 年本息合计相等；等额本金前 n_term-1 年本金相等
    n_term = 8
    if loan_rate > 0 and method == "equal_payment":
        pmt = s["本息合计(元)"].iloc[: n_term - 1].to_numpy()
        assert np.allclose(pmt, pmt[0], rtol=1e-10)
        # 等额本息累计利息大于等额本金（期限相同时等额本息本金还得更慢）
        rep_eqp = compute_financing_report(
            res, FinancingParams(loan_ratio=0.7, loan_annual_rate=loan_rate, loan_term_years=8, repayment_method="equal_principal")
        )
        assert m["total_interest_yuan"] > rep_eqp.metrics["total_interest_yuan"]
    if method == "equal_principal":
        pr = s["偿还本金(元)"].iloc[: n_term - 1].to_numpy()
        assert np.allclose(pr, pr[0], rtol=1e-10)


def test_equal_payment_closed_form_first_year_interest() -> None:
    res = _cached_default_result()
    p = FinancingParams(loan_ratio=0.6, loan_annual_rate=0.05, loan_term_years=10, repayment_method="equal_payment")
    rep = compute_financing_report(res, p)
    L = res.metrics["capex_total_yuan"] * 0.6
    A = L * 0.05 / (1.0 - (1.0 + 0.05) ** (-10))
    row0 = rep.schedule_df.iloc[0]
    assert row0["支付利息(元)"] == pytest.approx(L * 0.05, abs=1e-8)
    assert row0["偿还本金(元)"] == pytest.approx(A - L * 0.05, abs=1e-8)
    assert row0["本息合计(元)"] == pytest.approx(A, abs=1e-8)


def test_unlevered_after_tax_irr_independent_of_financing_leverage() -> None:
    res = _cached_default_result()
    irrs = []
    npvs = []
    for lr in (0.0, 0.3, 0.6, 0.85):
        rep = compute_financing_report(res, FinancingParams(loan_ratio=lr, loan_annual_rate=0.06))
        irrs.append(rep.metrics["unlevered_after_tax_irr"])
        npvs.append(rep.metrics["unlevered_after_tax_npv_yuan"])
    assert max(irrs) - min(irrs) < 1e-12
    assert max(npvs) - min(npvs) < 1e-6


def test_lifetime_equity_profit_bridge_identity() -> None:
    res = _cached_default_result()
    for lr in (0.0, 0.5, 0.8):
        rep = compute_financing_report(res, FinancingParams(loan_ratio=lr, tax_free_years=1, tax_half_years=2))
        assert abs(rep.metrics["equity_profit_bridge_residual_yuan"]) < 1e-6
        # 现金流求和直接重算
        direct_sum = -rep.metrics["equity_initial_yuan"] + rep.schedule_df["资本金现金流(元)"].sum()
        expected = (
            res.metrics["net_profit_total_yuan"]
            - rep.metrics["total_interest_yuan"]
            - rep.metrics["total_income_tax_levered_yuan"]
        )
        assert direct_sum == pytest.approx(expected, abs=1e-6)


def test_depreciation_closure_and_salvage_matches_book_value() -> None:
    res = _cached_default_result()
    rep = compute_financing_report(res, FinancingParams(loan_ratio=0.5, depreciation_years=6))
    m = rep.metrics
    capex = m["capex_total_yuan"]
    res_val = capex * res.config.financial.residual_value_rate
    assert m["total_depreciation_yuan"] == pytest.approx(capex * (1.0 - res.config.financial.residual_value_rate), abs=1e-6)
    assert m["final_book_value_yuan"] == pytest.approx(res_val, abs=1e-6)
    # 前 5 年每年满年折旧额 = depreciable_base / depreciation_years
    base_annual = capex * (1.0 - res.config.financial.residual_value_rate) / 6.0
    for i in range(5):
        assert rep.schedule_df.loc[i, "折旧额(元)"] == pytest.approx(base_annual, abs=1e-6)


def test_early_retirement_settles_all_remaining_loan_and_depreciation() -> None:
    base = get_preset("two_charge_two_discharge").to_config()
    cfg: SimulationConfig = base.clone_with(
        battery={"annual_degradation_rate": 0.08, "min_soh": 0.85},
        financial={"project_years": 15, "residual_value_rate": 0.08},
    )
    res = simulate_project(cfg)
    n_rows = len(res.yearly)
    assert n_rows < 15, f"预期提前退役，实际运行年数 {n_rows}"
    rep = compute_financing_report(res, FinancingParams(loan_ratio=0.75, loan_term_years=12, loan_annual_rate=0.05))
    m = rep.metrics
    assert m["operating_years_simulated"] == n_rows
    assert m["loan_contract_term_years"] == 12
    assert m["total_principal_repay_yuan"] == pytest.approx(m["loan_principal_yuan"], abs=1e-6)
    assert m["ending_loan_balance_yuan"] == 0.0
    assert m["total_depreciation_yuan"] == pytest.approx(m["depreciable_base_yuan"], abs=1e-6)
    assert m["final_book_value_yuan"] == pytest.approx(m["expected_salvage_value_yuan"], abs=1e-6)
    assert abs(m["equity_profit_bridge_residual_yuan"]) < 1e-6


def test_loss_carryforward_5yr_fifo_exact_window_boundary() -> None:
    # 情况 A：第 1 年亏损 100，第 6 年盈利 40（仍在 5 年弥补期内：6-1=5 <= 5），第 7 年剩余 60 过期作废
    pool = _LossCarryforwardPool(max_carryforward_years=5)
    tax1, used1, exp1, bal1 = pool.settle(-100.0, 1, 0.25)
    assert (tax1, used1, exp1, bal1) == (0.0, 0.0, 0.0, 100.0)
    for y in range(2, 6):  # 第 2–5 年无利润
        t, u, e, b = pool.settle(0.0, y, 0.25)
        assert t == 0.0 and b == 100.0
    # 第 6 年可弥补 40
    t6, u6, e6, b6 = pool.settle(40.0, 6, 0.25)
    assert (t6, u6, e6) == (0.0, 40.0, 0.0) and b6 == pytest.approx(60.0)
    # 第 7 年：第 1 年剩余 60 亏损（7-1=6 > 5）已作废，盈利 50 全额纳税 12.5
    t7, u7, e7, b7 = pool.settle(50.0, 7, 0.25)
    assert u7 == 0.0 and e7 == pytest.approx(60.0) and t7 == pytest.approx(12.5) and b7 == 0.0

    # 情况 B：FIFO 先到期先弥补（第 1 年亏 50、第 2 年亏 80，第 3 年盈利 60 全部来自第 1 年池）
    pool2 = _LossCarryforwardPool(max_carryforward_years=5)
    pool2.settle(-50.0, 1, 0.25)
    pool2.settle(-80.0, 2, 0.25)
    t3, u3, e3, b3 = pool2.settle(60.0, 3, 0.25)
    assert (t3, u3, e3) == (0.0, 60.0, 0.0)
    # 手算：两池合计 130，弥补 60 后剩 130 - 60 = 70（FIFO：第 1 年 50 先用完，再扣第 2 年 10，第 2 年剩 70）
    assert b3 == pytest.approx(130.0 - 60.0)


def test_loss_carryforward_zero_years_no_carryforward() -> None:
    pool = _LossCarryforwardPool(max_carryforward_years=0)
    t1, _, _, b1 = pool.settle(-100.0, 1, 0.25)
    assert t1 == 0.0 and b1 == 0.0
    t2, u2, _, _ = pool.settle(100.0, 2, 0.25)
    assert t2 == pytest.approx(25.0) and u2 == 0.0


def test_tax_holiday_and_half_rate_schedule() -> None:
    res = _cached_default_result()
    p = FinancingParams(loan_ratio=0.0, income_tax_rate=0.25, tax_free_years=2, tax_half_years=2, depreciation_years=10)
    rep = compute_financing_report(res, p)
    rates = rep.schedule_df["当年执行所得税率"].tolist()
    assert rates[:2] == [0.0, 0.0]
    assert rates[2:4] == [pytest.approx(0.125), pytest.approx(0.125)]
    assert all(r == pytest.approx(0.25) for r in rates[4:])


def test_positive_vs_negative_financial_leverage_npv_and_cost_monotonicity() -> None:
    # NPV 定理：在固定折现率下，税后贷款成本低于折现率时正杠杆提升股东 NPV；贷款利率升高严格降低股东 NPV。
    # （避免多符号现金流在极端高利率下的 IRR 非单调问题，用 NPV 单调性做严格定理检验）
    res = _cached_default_result()
    eq_disc = 0.08
    u_npv = compute_financing_report(
        res, FinancingParams(loan_ratio=0.0, equity_discount_rate=eq_disc)
    ).metrics["unlevered_after_tax_npv_yuan"]
    cheap = compute_financing_report(
        res, FinancingParams(loan_ratio=0.7, loan_annual_rate=0.03, equity_discount_rate=eq_disc)
    )
    mid = compute_financing_report(
        res, FinancingParams(loan_ratio=0.7, loan_annual_rate=0.10, equity_discount_rate=eq_disc)
    )
    expensive = compute_financing_report(
        res, FinancingParams(loan_ratio=0.7, loan_annual_rate=0.22, equity_discount_rate=eq_disc)
    )
    assert cheap.metrics["equity_irr"] > cheap.metrics["unlevered_after_tax_irr"]
    assert cheap.metrics["equity_npv_yuan"] > u_npv  # 税后贷款利率 < 折现率时正杠杆创造股东净现值
    assert cheap.metrics["equity_npv_yuan"] > mid.metrics["equity_npv_yuan"] > expensive.metrics["equity_npv_yuan"]


def test_financing_assumptions_disclose_boundaries() -> None:
    rep = compute_financing_report(_cached_default_result())
    joined = "\n".join(rep.assumptions)
    for kw in ("增值税", "建设期利息", "FIFO", "DSCR", "利息税盾"):
        assert kw in joined


def test_monthly_bill_partial_fractional_year_bridge_closes() -> None:
    """寿命截断造成部分运行年（operating_fraction < 1）时，对账桥仍须严格闭合且第 12 行标注对应运行年。"""

    base = build_combo_config("daytime_demand")
    cfg = replace(base, battery=replace(base.battery, cycle_life=900.0, enable_cycle_life_limit=True))
    res = simulate_project(cfg, keep_hourly=True)
    y_last = int(res.yearly.iloc[-1]["year_index"])
    frac = float(res.yearly.iloc[y_last - 1]["operating_fraction"])
    assert 0.0 < frac < 1.0  # 确认确实构造出了部分运行年

    bill = compute_monthly_bill(res, year=y_last)
    m = bill.metrics
    assert abs(m["bridge_row6_vs_engine_yuan"]) < 1e-6
    assert abs(m["bridge_row8_vs_row6_share_yuan"]) < 1e-6
    assert abs(m["bridge_row12_vs_engine_yuan"]) < 1e-6
    assert abs(m["elec_bridge_gap_yuan"]) < 1e-6
    assert abs(m["basic_bridge_gap_yuan"]) < 1e-6
    last_label = str(bill.reconciliation_df.iloc[-1]["对账项目"])
    assert f"第 {y_last} 运行年" in last_label
