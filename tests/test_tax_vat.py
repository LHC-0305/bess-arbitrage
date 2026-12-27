"""v0.4.0 模块单测：增值税留抵抵扣、附加税费与贷款宽限期（tax_vat.py）。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage import FinancingParams, compute_financing_report, simulate_project
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.tariff import get_preset
from bess_arbitrage.tax_vat import (
    VATTaxParams,
    compare_vat_and_grace_scenarios,
    compute_vat_tax_report,
)


@pytest.fixture(scope="module")
def base_res():
    cfg = get_preset("two_charge_two_discharge").to_config()
    return simulate_project(cfg, keep_hourly=False, max_workers=2)


@pytest.fixture(scope="module")
def daytime_res():
    cfg = build_combo_config("daytime_demand")
    return simulate_project(cfg, keep_hourly=False, max_workers=2)


@pytest.fixture(scope="module")
def vat_base_rep(base_res):
    return compute_vat_tax_report(base_res, FinancingParams(), VATTaxParams(), grace_period_years=0)


def test_equipment_input_vat_hand_calc_and_depreciation_base(base_res, vat_base_rep) -> None:
    m = vat_base_rep.metrics
    capex = float(base_res.metrics["capex_total_yuan"])  # 1,050,000 元
    expected_ex = capex / 1.13
    expected_in_vat = capex - expected_ex
    assert m["capex_ex_vat_yuan"] == pytest.approx(expected_ex, rel=1e-12)
    assert m["equipment_input_vat_yuan"] == pytest.approx(expected_in_vat, rel=1e-12)
    assert m["equipment_input_vat_yuan"] == pytest.approx(120_796.46017699116, rel=1e-9)

    # 折旧基数 = 不含税原值 × (1 − 残值率)，首年期初留抵 = 设备进项税额
    s0 = vat_base_rep.schedule_df.iloc[0]
    assert s0["期初留抵税额(元)"] == pytest.approx(expected_in_vat, rel=1e-12)
    assert s0["不含税固定资产原值(元)"] == pytest.approx(expected_ex, rel=1e-12)
    assert m["total_depreciation_yuan"] == pytest.approx(expected_ex * (1.0 - base_res.config.financial.residual_value_rate), abs=1e-6)


def test_monthly_annual_vat_pool_recurrence_and_surcharge(vat_base_rep) -> None:
    sdf = vat_base_rep.schedule_df
    v = vat_base_rep.vat_params
    for i, r in sdf.iterrows():
        expected_paid = max(0.0, float(r["销项增值税(元)"]) - (float(r["期初留抵税额(元)"]) + float(r["当期进项增值税合计(元)"])))
        assert float(r["实缴增值税(元)"]) == pytest.approx(expected_paid, abs=1e-6)
        expected_end = max(0.0, float(r["期初留抵税额(元)"]) + float(r["当期进项增值税合计(元)"]) - float(r["销项增值税(元)"]))
        assert float(r["期末留抵税额(元)"]) == pytest.approx(expected_end, abs=1e-6)
        assert float(r["附加税费(元)"]) == pytest.approx(float(r["实缴增值税(元)"]) * v.surcharge_rate_on_vat_paid, abs=1e-6)
        if i > 0:
            assert float(r["期初留抵税额(元)"]) == pytest.approx(float(sdf.iloc[i - 1]["期末留抵税额(元)"]), abs=1e-6)
        if r["实缴增值税(元)"] == 0:
            assert r["附加税费(元)"] == 0.0
    # 设备留抵充足时前若干年实缴 VAT 应为 0（留抵抵扣期真实存在）
    assert int((sdf["实缴增值税(元)"] == 0).sum()) >= 1
    # 销项减当期进项再减负的留抵变动恒等：实缴 VAT 合计 <= 销项合计
    assert vat_base_rep.metrics["total_vat_paid_yuan"] <= vat_base_rep.metrics["total_output_vat_yuan"] + 1e-6


@pytest.mark.parametrize("vat_on", [True, False])
@pytest.mark.parametrize("g", [0, 1, 2])
@pytest.mark.parametrize("method", ["equal_payment", "equal_principal"])
@pytest.mark.parametrize("refund", [False, True])
def test_all_accounting_identities_24_combinations(daytime_res, vat_on, g, method, refund) -> None:
    fp = FinancingParams(repayment_method=method)
    rep = compute_vat_tax_report(
        daytime_res, fp, VATTaxParams(vat_enabled=vat_on), grace_period_years=g, refund_ending_credit=refund
    )
    m = rep.metrics
    assert abs(m["vat_lifetime_identity_residual_yuan"]) < 1e-5
    assert m["vat_cash_to_accrual_max_annual_residual_yuan"] < 1e-5
    assert abs(m["equity_cash_bridge_residual_yuan"]) < 1e-5
    assert m["total_principal_repay_yuan"] == pytest.approx(m["loan_principal_yuan"], abs=1e-5)
    assert m["ending_loan_balance_yuan"] == pytest.approx(0.0, abs=1e-6)


def test_vat_disabled_and_zero_grace_matches_native_financing_exactly(base_res, daytime_res) -> None:
    fp = FinancingParams()
    for res in (base_res, daytime_res):
        native = compute_financing_report(res, fp)
        off = compute_vat_tax_report(res, fp, VATTaxParams(vat_enabled=False), grace_period_years=0)
        m = off.metrics
        assert m["unlevered_vat_irr"] == pytest.approx(float(native.metrics["unlevered_after_tax_irr"]), rel=1e-12)
        assert m["equity_vat_irr"] == pytest.approx(float(native.metrics["equity_irr"]), rel=1e-12)
        assert m["unlevered_vat_npv_yuan"] == pytest.approx(float(native.metrics["unlevered_after_tax_npv_yuan"]), rel=1e-12)
        assert m["equity_vat_npv_yuan"] == pytest.approx(float(native.metrics["equity_npv_yuan"]), rel=1e-12)
        assert m["total_interest_yuan"] == pytest.approx(float(native.metrics["total_interest_yuan"]), abs=1e-6)
        assert m["total_income_tax_unlevered_yuan"] == pytest.approx(float(native.metrics["total_income_tax_unlevered_yuan"]), abs=1e-6)
        assert m["total_income_tax_levered_yuan"] == pytest.approx(float(native.metrics["total_income_tax_levered_yuan"]), abs=1e-6)
        assert m["min_dscr"] == pytest.approx(float(native.metrics["min_dscr"]), rel=1e-10)
        assert np.allclose(
            off.schedule_df["全投资税后含VAT现金流(元)"].to_numpy(),
            native.schedule_df["全投资税后现金流(元)"].to_numpy(),
            atol=1e-6,
        )


def test_grace_period_principal_zero_and_interest_hand_calc(base_res) -> None:
    fp = FinancingParams(loan_term_years=8, repayment_method="equal_payment")
    g = 2
    rep = compute_vat_tax_report(base_res, fp, VATTaxParams(), grace_period_years=g)
    sdf = rep.schedule_df
    loan = float(rep.metrics["loan_principal_yuan"])
    for i in range(g):
        r = sdf.iloc[i]
        assert r["偿还本金(元)"] == 0.0
        expected_int = loan * fp.loan_annual_rate
        assert r["支付利息(元)"] == pytest.approx(expected_int, abs=1e-6)
        assert r["本息合计(元)"] == pytest.approx(expected_int, abs=1e-6)
        assert r["期末贷款余额(元)"] == pytest.approx(loan, abs=1e-6)
    # 第 g+1 年剩余期限 N_d - g = 6 年等额本息，手算年还款额
    n_amort = fp.loan_term_years - g
    ann = loan * fp.loan_annual_rate / (1.0 - (1.0 + fp.loan_annual_rate) ** (-n_amort))
    r3 = sdf.iloc[g]
    assert r3["偿还本金(元)"] == pytest.approx(ann - r3["支付利息(元)"], abs=1e-6)
    assert rep.metrics["amortization_years_after_grace"] == n_amort


def test_economic_monotonicity_of_grace_and_equipment_vat(base_res) -> None:
    fp = FinancingParams()
    r0 = compute_vat_tax_report(base_res, fp, VATTaxParams(), grace_period_years=0).metrics
    r1 = compute_vat_tax_report(base_res, fp, VATTaxParams(), grace_period_years=1).metrics
    r2 = compute_vat_tax_report(base_res, fp, VATTaxParams(), grace_period_years=2).metrics
    # 宽限期拉长 -> 总利息严格增加；首年股东现金流因少还本金而改善；最小 DSCR 不高于无宽限期
    assert r2["total_interest_yuan"] > r1["total_interest_yuan"] > r0["total_interest_yuan"]
    assert r2["equity_vat_static_payback_years"] is not None
    # 设备增值税率提高 -> 期初设备留抵进项税增加、不含税固定资产原值与折旧基数下降
    m10 = compute_vat_tax_report(base_res, fp, VATTaxParams(equipment_vat_rate=0.10)).metrics
    m13 = compute_vat_tax_report(base_res, fp, VATTaxParams(equipment_vat_rate=0.13)).metrics
    assert m13["equipment_input_vat_yuan"] > m10["equipment_input_vat_yuan"]
    assert m13["capex_ex_vat_yuan"] < m10["capex_ex_vat_yuan"]
    assert m13["total_depreciation_yuan"] < m10["total_depreciation_yuan"]


def test_refund_ending_credit_clears_pool_and_improves_cash(base_res) -> None:
    no_ref = compute_vat_tax_report(base_res, grace_period_years=0, refund_ending_credit=False)
    yes_ref = compute_vat_tax_report(base_res, grace_period_years=0, refund_ending_credit=True)
    assert yes_ref.metrics["ending_vat_credit_pool_yuan"] == pytest.approx(0.0, abs=1e-9)
    diff_sum = float(sum(yes_ref.schedule_df["资本金现金流含VAT(元)"])) - float(sum(no_ref.schedule_df["资本金现金流含VAT(元)"]))
    expected_pool_end = float(no_ref.metrics["ending_vat_credit_pool_yuan"])
    assert diff_sum == pytest.approx(expected_pool_end, abs=1e-6)
    # 期末留抵较少时（通常为 0，因全周期销项远大于进项），残差仍须严格闭合
    assert abs(yes_ref.metrics["vat_lifetime_identity_residual_yuan"]) < 1e-5


def test_zero_vat_rates_reduce_to_no_vat_amounts(base_res) -> None:
    fp = FinancingParams()
    z = compute_vat_tax_report(
        base_res,
        fp,
        VATTaxParams(equipment_vat_rate=0.0, power_vat_rate=0.0, om_vat_rate=0.0, surcharge_rate_on_vat_paid=0.0),
        grace_period_years=0,
    ).metrics
    off = compute_vat_tax_report(base_res, fp, VATTaxParams(vat_enabled=False), grace_period_years=0).metrics
    assert z["unlevered_vat_irr"] == pytest.approx(off["unlevered_vat_irr"], rel=1e-12)
    assert z["equity_vat_irr"] == pytest.approx(off["equity_vat_irr"], rel=1e-12)


def test_vat_param_validation_errors(base_res) -> None:
    for bad_g in (-1, 8, 9, 1.5, True):
        with pytest.raises(ValueError):
            compute_vat_tax_report(base_res, FinancingParams(loan_term_years=8), VATTaxParams(), grace_period_years=bad_g)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        VATTaxParams(power_vat_rate=-0.01)
    with pytest.raises(ValueError):
        VATTaxParams(equipment_vat_rate=0.6)
    with pytest.raises(ValueError):
        VATTaxParams(surcharge_rate_on_vat_paid=1.2)
    with pytest.raises(ValueError):
        VATTaxParams(vat_enabled="yes")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        compute_vat_tax_report(base_res, None, VATTaxParams(), refund_ending_credit="no")  # type: ignore[arg-type]


def test_compare_vat_and_grace_scenarios_table(base_res) -> None:
    df = compare_vat_and_grace_scenarios(base_res)
    assert len(df) == 4
    assert np.all(np.abs(df["会计勾稽残差(元)"].to_numpy(dtype=float)) < 1e-5)
    # 宽限期越长资本金 IRR 在正收益项目上越高
    assert df.loc[3, "资本金IRR"] > df.loc[2, "资本金IRR"] > df.loc[1, "资本金IRR"]
    # 第 0 行（无 VAT 无宽限期）与原融资报告资本金 IRR 完全一致
    native = compute_financing_report(base_res, FinancingParams())
    assert df.loc[0, "资本金IRR"] == pytest.approx(float(native.metrics["equity_irr"]), rel=1e-12)
