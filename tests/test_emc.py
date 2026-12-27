"""v0.4.0 模块单测：EMC 双主体现金流拆分与守恒对账（emc.py）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage import (
    BillingParams,
    FinancingParams,
    compute_financing_report,
    compute_monthly_bill,
    simulate_project,
)
from bess_arbitrage.emc import (
    EMCContractParams,
    compare_emc_contracts,
    compute_emc_analysis,
    compute_emc_investor_financing,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def day_result():
    cfg = build_combo_config("daytime_demand").clone_with(financial={"revenue_share": 1.0})
    return simulate_project(cfg, keep_hourly=True, max_workers=2)


def _bill_parts(res, year: int) -> tuple[float, float, float, float]:
    b = compute_monthly_bill(res, BillingParams(demand_price_yuan_per_kw_month=42.0), year=year)
    frac = float(res.yearly.iloc[year - 1]["operating_fraction"])
    s_total = float(b.metrics["annual_bill_savings_yuan"]) * frac
    s_e = float(b.metrics["annual_energy_savings_yuan"]) * frac
    s_b = float(b.metrics["annual_basic_charge_savings_yuan"]) * frac
    return s_total, s_e, s_b, frac


def test_discount_price_demand_exclusive_hand_calc(day_result) -> None:
    """85 折且需量独享：业主首年净收益 = 基本电费节省 + 15%×电度节省。"""
    p = EMCContractParams(contract_mode="discount_price", discount_ratio=0.85, share_demand_savings=False)
    emc = compute_emc_analysis(day_result, p)
    s_total, s_e, s_b, _ = _bill_parts(day_result, 1)
    expected_owner_y1 = s_b + 0.15 * s_e
    assert emc.owner_metrics["owner_year1_net_benefit_yuan"] == pytest.approx(expected_owner_y1, abs=1e-6)
    assert emc.investor_metrics["investor_year1_income_yuan"] == pytest.approx(0.85 * s_e, abs=1e-6)
    r1 = emc.schedule_df.iloc[0]
    assert r1["业主独享节省(元)"] == pytest.approx(s_b, abs=1e-6)
    assert abs(emc.reconciliation["total_conservation_residual_yuan"]) < 1e-6
    assert s_total > 0


def test_discount_price_all_shared_hand_calc(day_result) -> None:
    """85 折且需量纳入分享：业主净收益 = 15%×总账单节省，投资方合同收入 = 85%×总账单节省。"""
    p = EMCContractParams(contract_mode="discount_price", discount_ratio=0.85, share_demand_savings=True)
    emc = compute_emc_analysis(day_result, p)
    s_total, s_e, s_b, _ = _bill_parts(day_result, 1)
    assert emc.owner_metrics["owner_year1_net_benefit_yuan"] == pytest.approx(0.15 * (s_e + s_b), abs=1e-6)
    assert emc.investor_metrics["investor_year1_income_yuan"] == pytest.approx(0.85 * (s_e + s_b), abs=1e-6)


def test_revenue_share_hand_calc_and_boundary_ratios(day_result) -> None:
    s_total, s_e, s_b, _ = _bill_parts(day_result, 1)
    # 90% 投资方分成（含需量）
    emc = compute_emc_analysis(day_result, EMCContractParams(contract_mode="revenue_share", investor_share_ratio=0.90))
    assert emc.investor_metrics["investor_year1_income_yuan"] == pytest.approx(0.90 * s_total, abs=1e-6)
    assert emc.owner_metrics["owner_year1_net_benefit_yuan"] == pytest.approx(0.10 * s_total, abs=1e-6)

    # 极端边界：比例 = 0（投资方分文不取，业主独享全部账单节省）
    emc0 = compute_emc_analysis(day_result, EMCContractParams(contract_mode="revenue_share", investor_share_ratio=0.0))
    assert emc0.investor_metrics["investor_year1_income_yuan"] == pytest.approx(0.0, abs=1e-6)
    assert emc0.owner_metrics["owner_year1_net_benefit_yuan"] == pytest.approx(s_total, abs=1e-6)
    # 投资方只有期初投入、运维支出与末期残值：全周期净收益与 NPV 必为负；若现金流末年残值>运维产生一次变号，实根 IRR 必为负
    assert emc0.investor_metrics["investor_npv_yuan"] < 0.0
    assert emc0.investor_metrics["investor_lifetime_net_profit_yuan"] < 0.0
    irr0 = emc0.investor_metrics["investor_irr"]
    assert irr0 is None or float(irr0) < 0.0

    # 极端边界：比例 = 1（业主分成比例为 0 时业主净收益为 0）
    emc1 = compute_emc_analysis(day_result, EMCContractParams(contract_mode="revenue_share", investor_share_ratio=1.0))
    assert abs(float(emc1.owner_metrics["owner_year1_net_benefit_yuan"])) < 1e-6
    assert abs(emc1.reconciliation["total_conservation_residual_yuan"]) < 1e-6


def test_fixed_rent_owner_guaranteed_and_investor_absorbs_risk(day_result) -> None:
    """固定租金 3 万/年：业主每年旱涝保收拿 3 万，租金不随运行比例折算开关各自验证。"""
    for prorate in (False, True):
        p = EMCContractParams(
            contract_mode="fixed_rent", annual_fixed_rent_yuan=30_000.0, rent_prorated_by_operating_fraction=prorate
        )
        emc = compute_emc_analysis(day_result, p)
        sdf = emc.schedule_df
        # 日间工厂全部运行年 frac=1
        assert np.allclose(sdf["业主当年净收益(元)"], 30_000.0, atol=1e-6)
        assert np.allclose(sdf["业主实收固定租金(元)"], 30_000.0, atol=1e-6)
        assert np.allclose(sdf["投资方合同结算收入(元)"], sdf["电表账单毛节省(元)"] - 30_000.0, atol=1e-6)
        assert emc.owner_metrics["owner_lifetime_net_benefit_yuan"] == pytest.approx(
            30_000.0 * len(sdf), abs=1e-5
        )
        assert abs(emc.reconciliation["total_conservation_residual_yuan"]) < 1e-6


def test_zero_additional_owner_capex_irr_none_note(day_result) -> None:
    emc = compute_emc_analysis(day_result, EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=25_000.0))
    om = emc.owner_metrics
    assert om["owner_irr"] is None
    assert "零初始投入" in str(om["owner_irr_note"])
    assert om["owner_npv_yuan"] > 0
    assert om["owner_lifetime_net_benefit_yuan"] == pytest.approx(25_000.0 * len(emc.schedule_df), abs=1e-5)


def test_owner_additional_capex_exact_npv_shift_and_irr(day_result) -> None:
    """业主额外配套投入只发生在 t=0，因此业主 NPV 精确减少该投入额，且 IRR 变为可计算的有限正值。"""
    p0 = EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=30_000.0, owner_additional_capex_yuan=0.0)
    p1 = EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=30_000.0, owner_additional_capex_yuan=60_000.0)
    e0 = compute_emc_analysis(day_result, p0)
    e1 = compute_emc_analysis(day_result, p1)
    assert e0.owner_metrics["owner_npv_yuan"] - e1.owner_metrics["owner_npv_yuan"] == pytest.approx(60_000.0, abs=1e-6)
    o_irr = e1.owner_metrics["owner_irr"]
    assert o_irr is not None and isinstance(o_irr, float)
    assert 0.0 < float(o_irr) < 1.0
    # 业主累计净收益也精确减少 6 万元
    assert e0.owner_metrics["owner_lifetime_net_benefit_yuan"] - e1.owner_metrics["owner_lifetime_net_benefit_yuan"] == pytest.approx(60_000.0, abs=1e-6)


def test_owner_discount_rate_monotonic_npv(day_result) -> None:
    lo = compute_emc_analysis(day_result, EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=20_000.0, owner_discount_rate=0.03))
    hi = compute_emc_analysis(day_result, EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=20_000.0, owner_discount_rate=0.12))
    assert lo.owner_metrics["owner_npv_yuan"] > hi.owner_metrics["owner_npv_yuan"] > 0


def test_invariance_to_config_revenue_share(day_result) -> None:
    cfg_half = day_result.config.clone_with(financial={"revenue_share": 0.5})
    res_half = simulate_project(cfg_half, keep_hourly=True, max_workers=2)
    for mode in ("discount_price", "revenue_share", "fixed_rent"):
        p = EMCContractParams(contract_mode=mode)
        e1 = compute_emc_analysis(day_result, p)
        e2 = compute_emc_analysis(res_half, p)
        pd.testing.assert_frame_equal(e1.schedule_df, e2.schedule_df)


def test_full_share_financing_view_matches_native_report(day_result) -> None:
    """合同支付恰好等于引擎毛收益（无账单桥差时）时，EMC 投资方融资视图与原生融资报告分毫不差。"""
    p = EMCContractParams(contract_mode="revenue_share", investor_share_ratio=1.0, share_demand_savings=True)
    emc = compute_emc_analysis(day_result, p)
    fp = FinancingParams()
    fin_emc = compute_emc_investor_financing(day_result, emc, fp)
    fin_nat = compute_financing_report(day_result, fp)
    for k_e, k_n in (
        ("equity_irr", "equity_irr"),
        ("unlevered_after_tax_irr", "unlevered_after_tax_irr"),
        ("equity_npv_yuan", "equity_npv_yuan"),
        ("total_interest_yuan", "total_interest_yuan"),
        ("total_income_tax_levered_yuan", "total_income_tax_levered_yuan"),
        ("min_dscr", "min_dscr"),
    ):
        assert fin_emc.metrics[k_e] == pytest.approx(float(fin_nat.metrics[k_n]), rel=1e-10, abs=1e-6)
    assert abs(float(fin_emc.metrics["equity_profit_bridge_residual_yuan"])) < 1e-5
    assert abs(float(emc.reconciliation["bridge_reconciliation_residual_yuan"])) < 1e-5


def test_conservation_across_all_modes_and_resimulate(day_result) -> None:
    no_hourly_res = simulate_project(day_result.config, keep_hourly=False, max_workers=2)
    with pytest.raises(ValueError, match="keep_hourly=False"):
        compute_emc_analysis(no_hourly_res, auto_resimulate=False)

    for mode in ("discount_price", "revenue_share", "fixed_rent"):
        p = EMCContractParams(contract_mode=mode)
        ref = compute_emc_analysis(day_result, p)
        auto = compute_emc_analysis(no_hourly_res, p, auto_resimulate=True)
        pd.testing.assert_frame_equal(ref.schedule_df, auto.schedule_df)
        assert abs(auto.reconciliation["total_conservation_residual_yuan"]) < 1e-6
        assert abs(auto.reconciliation["bridge_reconciliation_residual_yuan"]) < 1e-6


def test_compare_emc_contracts_table(day_result) -> None:
    df = compare_emc_contracts(day_result)
    assert len(df) == 4
    assert np.all(np.abs(df["守恒对账残差(元)"].to_numpy(dtype=float)) < 1e-5)
    # 固定租金模式业主收益恒定 3 万/年 -> 业主 NPV 高于低折扣需量独享等场景按数值核对
    fixed_row = df.loc[df["合同模式"].str.contains("租金")].iloc[0]
    assert fixed_row["业主首年净收益(万元)"] == pytest.approx(3.0, abs=1e-9)
    # 所有模式双方合计净收益完全相等（同一块蛋糕只是分法不同）
    assert np.allclose(df["双方合计净收益(万元)"].to_numpy(), df["双方合计净收益(万元)"].iloc[0], atol=1e-9)


def test_emc_requires_load_enabled() -> None:
    cfg = get_preset("two_charge_two_discharge").to_config()
    res = simulate_project(cfg, keep_hourly=True, max_workers=1)
    with pytest.raises(ValueError, match="load.enabled=True"):
        compute_emc_analysis(res)


def test_emc_param_validation() -> None:
    with pytest.raises(ValueError):
        EMCContractParams(contract_mode="unknown")
    for bad in (-0.1, 1.5, float("nan")):
        with pytest.raises(ValueError):
            EMCContractParams(discount_ratio=bad)
        with pytest.raises(ValueError):
            EMCContractParams(investor_share_ratio=bad)
    with pytest.raises(ValueError):
        EMCContractParams(annual_fixed_rent_yuan=-1.0)
    with pytest.raises(ValueError):
        EMCContractParams(annual_fixed_rent_yuan=2e8)
    with pytest.raises(ValueError):
        EMCContractParams(owner_additional_capex_yuan=-1.0)
    with pytest.raises(ValueError):
        EMCContractParams(owner_discount_rate=0.6)
    with pytest.raises(ValueError):
        EMCContractParams(billing_params="not_a_billing_params")  # type: ignore[arg-type]
