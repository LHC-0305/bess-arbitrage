"""v0.3.0 随机参数空间不变量（性质）测试。

与固定案例回归测试互补：使用固定随机种子 ``np.random.default_rng`` 在合法参数域内采样数百组
参数组合，验证跨模块必须永远成立的数学与会计恒等式：

- 投融资：本息偿还闭合、逐年现金流勾稽、折旧与账面残值闭合、会计大恒等式、无杠杆退化等价；
- 电费账单：月度与年度求和一致、电度+基本电费分解闭合、14 行对账桥逐项代数闭合；
- 雨流寿命：循环次数守恒 ``Σcount = (n_rev−1)/2``、半循环量子化、仿射伸缩与镜像对称、Miner 分箱守恒；
- 官方政策：24 小时与全年逐格公式 ``P = B×k + C``、静态时段类型合法集、覆盖完备性。

所有输入参数生成均固定种子，保证任何机器、任何一次运行结果完全可复现。
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage.billing import BillingParams, compute_monthly_bill
from bess_arbitrage.degradation_life import (
    analyze_soc_life,
    extract_reversals,
    rainflow_extract_cycles,
)
from bess_arbitrage.financing import REPAYMENT_METHODS, FinancingParams, compute_financing_report
from bess_arbitrage.policy_tariffs import OFFICIAL_POLICIES, build_policy_rules, policy_to_config
from bess_arbitrage.scenarios import (
    commercial_export_demand_config,
    daytime_anti_export_demand_config,
    spot_negative_combo_config,
)
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import build_price_series


@pytest.fixture(scope="module")
def fin_project_results() -> list:
    """3 个真实仿真的项目结果（无需逐时数组，模块级只算一次，供约 30 组随机融资参数复用）。"""
    cfgs = [
        daytime_anti_export_demand_config(),
        commercial_export_demand_config(),
        spot_negative_combo_config(),
    ]
    return [simulate_project(c, keep_hourly=False, max_workers=1) for c in cfgs]


@pytest.fixture(scope="module")
def bill_project_results() -> list:
    """2 个带企业负荷的真实逐时仿真结果，供随机账单参数复用。"""
    return [
        simulate_project(daytime_anti_export_demand_config(), keep_hourly=True, max_workers=1),
        simulate_project(commercial_export_demand_config(), keep_hourly=True, max_workers=1),
    ]


class TestFinancingRandomInvariants:
    """融资与税务模块随机参数空间会计恒等式。"""

    def test_random_repayment_cashflow_and_depreciation_identities(self, fin_project_results):
        rng = np.random.default_rng(20260301)
        case_count = 0
        for res in fin_project_results:
            op_years = len(res.yearly)
            for _ in range(12):
                p = FinancingParams(
                    loan_ratio=float(rng.uniform(0.0, 0.9)),
                    loan_annual_rate=float(rng.uniform(0.0, 0.12)),
                    loan_term_years=int(rng.integers(1, max(2, min(op_years, 20)) + 1)),
                    repayment_method=str(rng.choice(REPAYMENT_METHODS)),
                    income_tax_rate=float(rng.uniform(0.0, 0.35)),
                    tax_free_years=int(rng.integers(0, 5)),
                    tax_half_years=int(rng.integers(0, 5)),
                    depreciation_years=int(rng.integers(1, 21)),
                    loss_carryforward_years=int(rng.integers(0, 8)),
                    equity_discount_rate=float(rng.uniform(0.02, 0.20)) if rng.random() < 0.5 else None,
                )
                rep = compute_financing_report(res, p)
                m = rep.metrics
                s = rep.schedule_df
                case_count += 1

                # 1) 还本与余额逐年闭合：期末 = 期初 − 偿还本金 ≥ 0，下一年期初衔接上一年期末
                assert np.allclose(
                    s["期初贷款余额(元)"].to_numpy() - s["偿还本金(元)"].to_numpy(),
                    s["期末贷款余额(元)"].to_numpy(),
                    atol=1e-6,
                )
                assert (s["期末贷款余额(元)"].to_numpy() >= -1e-9).all()
                assert np.allclose(
                    s["期初贷款余额(元)"].iloc[1:].to_numpy(),
                    s["期末贷款余额(元)"].iloc[:-1].to_numpy(),
                    atol=1e-6,
                )
                assert np.allclose(
                    s["本息合计(元)"].to_numpy(),
                    s["偿还本金(元)"].to_numpy() + s["支付利息(元)"].to_numpy(),
                    atol=1e-6,
                )
                # 贷款期限不超过仿真运行年时，合同本金应在仿真期内全额还完且期末余额为 0
                assert p.loan_term_years <= op_years
                assert abs(m["principal_repay_diff_yuan"]) < 1e-4
                assert abs(m["ending_loan_balance_yuan"]) < 1e-4
                assert abs(s["偿还本金(元)"].sum() - m["loan_principal_yuan"]) < 1e-4

                # 2) 逐年现金流精确会计公式
                assert np.allclose(
                    s["全投资税后现金流(元)"].to_numpy(),
                    s["税前经营现金流(元)"].to_numpy()
                    - s["全投资企业所得税(元)"].to_numpy()
                    + s["期末残值(元)"].to_numpy(),
                    atol=1e-6,
                )
                assert np.allclose(
                    s["资本金现金流(元)"].to_numpy(),
                    s["税前经营现金流(元)"].to_numpy()
                    - s["股东口径所得税(元)"].to_numpy()
                    - s["偿还本金(元)"].to_numpy()
                    - s["支付利息(元)"].to_numpy()
                    + s["期末残值(元)"].to_numpy(),
                    atol=1e-6,
                )
                assert np.allclose(
                    s["可偿债现金流CFADS(元)"].to_numpy(),
                    s["税前经营现金流(元)"].to_numpy() - s["股东口径所得税(元)"].to_numpy(),
                    atol=1e-6,
                )
                # CFADS、DSCR 与还本付息的非线性一致性（DSCR 为 None 当且仅当本息接近 0）
                debt = s["本息合计(元)"].to_numpy()
                for idx_row in range(len(s)):
                    dsv = s["偿债备付率DSCR"].iloc[idx_row]
                    if debt[idx_row] > 1e-6:
                        assert dsv is not None and abs(dsv - s["可偿债现金流CFADS(元)"].iloc[idx_row] / debt[idx_row]) < 1e-9
                    else:
                        # DataFrame 列由 float + None 组成时 pandas 统一转为 NaN
                        assert dsv is None or pd.isna(dsv)

                # 3) 所得税非负（亏损不产生现金退税）且执行税率严格属于 {0, 税率/2, 税率} 三档之一
                assert (s["全投资企业所得税(元)"].to_numpy() >= -1e-9).all()
                assert (s["股东口径所得税(元)"].to_numpy() >= -1e-9).all()
                allowed_rates = {0.0, p.income_tax_rate * 0.5, p.income_tax_rate}
                for r_used in s["当年执行所得税率"].tolist():
                    assert any(abs(r_used - ar) < 1e-12 for ar in allowed_rates)

                # 4) 折旧与账面净值闭合：累计折旧 = 可折旧基数，期末账面净值 = 残值
                assert abs(m["total_depreciation_yuan"] - m["depreciable_base_yuan"]) < 1e-4
                assert abs(m["final_book_value_yuan"] - m["expected_salvage_value_yuan"]) < 1e-4
                cum_dep = np.cumsum(s["折旧额(元)"].to_numpy())
                assert np.allclose(s["期末账面净值(元)"].to_numpy(), np.maximum(0.0, m["capex_total_yuan"] - cum_dep), atol=1e-6)
                assert np.all(cum_dep <= m["depreciable_base_yuan"] + 1e-6)

                # 5) 会计大恒等式桥：股东全周期净收益 = 运行期资本金现金流之和 − 期初自筹出资（cfs_equity 含 t=0 的 -equity_initial）
                assert abs(m["equity_profit_bridge_residual_yuan"]) < 1e-3
                assert abs(s["资本金现金流(元)"].sum() - m["equity_initial_yuan"] - m["lifetime_equity_net_profit_yuan"]) < 1e-4
                # 6) 用明细表现金流 + 期初自筹手工折现，必须与指标中的资本金 NPV 分毫不差（证明 IRR/NPV 输入与表格同源）
                r_eq = m["equity_discount_rate_used"]
                npv_manual = -m["equity_initial_yuan"] + float(
                    (s["资本金现金流(元)"].to_numpy() / np.power(1.0 + r_eq, s["折现时点(年)"].to_numpy())).sum()
                )
                assert abs(npv_manual - m["equity_npv_yuan"]) < 1e-3

        assert case_count == 36

    def test_zero_loan_collapses_to_unlevered_and_tax_free_zero_tax(self, fin_project_results):
        for res in fin_project_results:
            # 无贷款：即使叠加税收减免，全投资税后与资本金口径现金流也完全重合
            rep0 = compute_financing_report(res, FinancingParams(loan_ratio=0.0, tax_free_years=2, tax_half_years=2))
            s0 = rep0.schedule_df
            m0 = rep0.metrics
            assert m0["loan_principal_yuan"] == pytest.approx(0.0, abs=1e-9)
            assert m0["total_interest_yuan"] == pytest.approx(0.0, abs=1e-9)
            assert m0["min_dscr"] is None
            assert np.allclose(s0["资本金现金流(元)"].to_numpy(), s0["全投资税后现金流(元)"].to_numpy(), atol=1e-6)
            assert np.allclose(s0["股东口径所得税(元)"].to_numpy(), s0["全投资企业所得税(元)"].to_numpy(), atol=1e-6)
            assert abs(m0["equity_irr"] - m0["unlevered_after_tax_irr"]) < 1e-10
            assert abs(m0["equity_npv_yuan"] - m0["unlevered_after_tax_npv_yuan"]) < 1e-4

            # 所得税率 = 0：任何贷款比例下两口径所得税均为 0
            rep_t0 = compute_financing_report(res, FinancingParams(loan_ratio=0.6, income_tax_rate=0.0))
            assert np.allclose(rep_t0.schedule_df["全投资企业所得税(元)"].to_numpy(), 0.0, atol=1e-9)
            assert np.allclose(rep_t0.schedule_df["股东口径所得税(元)"].to_numpy(), 0.0, atol=1e-9)

    def test_interest_monotonic_in_rate_and_amortization_structure(self, fin_project_results):
        res = fin_project_results[0]
        rates = [0.02, 0.035, 0.05, 0.08]
        interests_pay = []
        for r in rates:
            rep = compute_financing_report(res, FinancingParams(loan_ratio=0.7, loan_annual_rate=r, loan_term_years=8))
            interests_pay.append(rep.metrics["total_interest_yuan"])
        # 利率上升时等额本息累计利息严格单调递增
        for a, b in zip(interests_pay[:-1], interests_pay[1:], strict=True):
            assert b > a + 1.0

        # 同一正利率下，等额本金前期还本快，累计利息低于等额本息（期限 >= 2 时数学恒成立）
        rep_ep = compute_financing_report(res, FinancingParams(loan_ratio=0.7, loan_annual_rate=0.05, loan_term_years=8, repayment_method="equal_principal"))
        rep_pay = compute_financing_report(res, FinancingParams(loan_ratio=0.7, loan_annual_rate=0.05, loan_term_years=8, repayment_method="equal_payment"))
        assert 0 < rep_ep.metrics["total_interest_yuan"] < rep_pay.metrics["total_interest_yuan"]

        # 贷款合同期长于仿真寿命时（如期限 50 年、项目仅运行 op_years 年），最后仿真年强制结清全部剩余本金，退役不欠贷
        rep_long = compute_financing_report(res, FinancingParams(loan_ratio=0.8, loan_annual_rate=0.05, loan_term_years=50))
        assert abs(rep_long.metrics["ending_loan_balance_yuan"]) < 1e-6
        assert abs(rep_long.metrics["principal_repay_diff_yuan"]) < 1e-4
        assert len(rep_long.schedule_df) == len(res.yearly)

        # “三免三减半”预设参数契约
        p_3f3h = FinancingParams().with_three_free_three_half()
        assert p_3f3h.tax_free_years == 3 and p_3f3h.tax_half_years == 3
        rep_3f3h = compute_financing_report(res, p_3f3h)
        rates_arr = rep_3f3h.schedule_df["当年执行所得税率"].to_numpy()
        assert np.allclose(rates_arr[:3], 0.0)
        assert np.allclose(rates_arr[3:6], p_3f3h.income_tax_rate * 0.5)


class TestBillingRandomInvariants:
    """月度电费账单随机参数空间对账恒等式。"""

    def test_random_billing_reconciliation_closure(self, bill_project_results):
        rng = np.random.default_rng(20261225)
        cases = 0
        for res in bill_project_results:
            valid_years = [op.year for op in res.operations]
            for _ in range(8):
                mode = str(rng.choice(["demand", "capacity"]))
                p = BillingParams(
                    basic_charge_mode=mode,
                    transformer_capacity_kva=float(rng.uniform(500.0, 4000.0)),
                    capacity_charge_price_yuan_per_kva_month=float(rng.uniform(15.0, 45.0)),
                    demand_price_yuan_per_kw_month=None if rng.random() < 0.5 else float(rng.uniform(20.0, 60.0)),
                    contracted_demand_kw=None if rng.random() < 0.5 else float(rng.uniform(500.0, 1400.0)),
                    excess_demand_multiplier=float(rng.uniform(1.0, 2.5)),
                    enable_demand_discount_260=bool(rng.random() < 0.5),
                    demand_discount_threshold_kwh_per_kva=float(rng.uniform(180.0, 300.0)),
                    demand_discount_factor=float(rng.uniform(0.8, 1.0)),
                )
                yr = int(rng.choice(valid_years))
                bill = compute_monthly_bill(res, p, year=yr)
                m = bill.metrics
                df = bill.monthly_df
                rc = bill.reconciliation_df["金额(元)"].to_numpy(dtype=float)
                cases += 1

                assert len(df) == 12 and len(rc) == 14
                # 逐行与年度账单恒等式
                assert np.allclose(df["bill_savings_yuan"].to_numpy(), df["total_bill_before_yuan"].to_numpy() - df["total_bill_after_yuan"].to_numpy(), atol=1e-6)
                assert abs(m["annual_bill_before_yuan"] - m["annual_bill_after_yuan"] - m["annual_bill_savings_yuan"]) < 1e-6
                assert abs(m["annual_bill_savings_yuan"] - (m["annual_energy_savings_yuan"] + m["annual_basic_charge_savings_yuan"])) < 1e-6

                # 按容量计费时不启用 260 折扣；未勾选 260 或按容量计费时折扣月数必为 0
                if mode == "capacity" or not p.enable_demand_discount_260:
                    assert m["demand_discount_months"] == 0
                    assert not df["demand_discount_applied"].any()
                else:
                    assert 0 <= m["demand_discount_months"] <= 12
                    assert m["demand_discount_months"] == int(df["demand_discount_applied"].sum())

                # 14 行对账桥逐项代数闭合（行索引 0..13 对应第 1..12 项及 3 项下的 2 个明细行）
                assert abs(rc[0] - m["annual_bill_before_yuan"]) < 1e-6
                assert abs(rc[1] - m["annual_bill_after_yuan"]) < 1e-6
                assert abs(rc[2] - m["annual_bill_savings_yuan"]) < 1e-6
                assert abs(rc[2] - (rc[3] + rc[4])) < 1e-6
                frac = float(m["operating_fraction"])
                assert abs(rc[7] - (rc[2] * frac + rc[5] + rc[6])) < 1e-6
                assert abs(rc[7] + rc[8] - rc[9]) < 1e-4  # 分成后毛收益 = 6 + 7（非业主分成项为负）
                assert abs(rc[9] + rc[10] + rc[11] + rc[12] - rc[13]) < 1e-4  # 8+9+10+11 逐项累加 = 12 净现金流
                # 与主引擎年净现金流精确一致（同一运行年按 year_index 匹配）
                yrow = res.yearly.loc[res.yearly["year_index"] == yr].iloc[0]
                assert abs(rc[13] - float(yrow["net_cash_flow_yuan"])) < 1e-6
                assert abs(m["bridge_row12_vs_engine_yuan"]) < 1e-9

    def test_basic_charge_pricing_linear_structure(self, bill_project_results):
        res = bill_project_results[0]
        # 1) 按容量计费时：基本电费前后完全相等、基本电费节省为 0、不受需量电价数值影响
        b_cap_a = compute_monthly_bill(
            res,
            BillingParams(basic_charge_mode="capacity", transformer_capacity_kva=1600.0, capacity_charge_price_yuan_per_kva_month=28.0, demand_price_yuan_per_kw_month=30.0),
        )
        b_cap_b = compute_monthly_bill(
            res,
            BillingParams(basic_charge_mode="capacity", transformer_capacity_kva=1600.0, capacity_charge_price_yuan_per_kva_month=28.0, demand_price_yuan_per_kw_month=60.0),
        )
        assert b_cap_a.metrics["annual_basic_charge_savings_yuan"] == pytest.approx(0.0, abs=1e-9)
        assert np.allclose(b_cap_a.monthly_df["basic_charge_before_yuan"].to_numpy(), 1600.0 * 28.0, atol=1e-9)
        assert abs(b_cap_a.metrics["annual_bill_savings_yuan"] - b_cap_b.metrics["annual_bill_savings_yuan"]) < 1e-6

        # 2) 按需量计费且无合同/折扣附加规则时：基本电费随需量单价严格线性缩放，电度节省不受需量单价影响
        b_d30 = compute_monthly_bill(res, BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=30.0))
        b_d60 = compute_monthly_bill(res, BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=60.0))
        assert np.allclose(b_d60.monthly_df["basic_charge_before_yuan"].to_numpy(), 2.0 * b_d30.monthly_df["basic_charge_before_yuan"].to_numpy(), rtol=1e-12, atol=1e-6)
        assert np.allclose(b_d60.monthly_df["basic_charge_after_yuan"].to_numpy(), 2.0 * b_d30.monthly_df["basic_charge_after_yuan"].to_numpy(), rtol=1e-12, atol=1e-6)
        assert abs(b_d60.metrics["annual_energy_savings_yuan"] - b_d30.metrics["annual_energy_savings_yuan"]) < 1e-6
        assert abs(b_d60.metrics["annual_basic_charge_savings_yuan"] - 2.0 * b_d30.metrics["annual_basic_charge_savings_yuan"]) < 1e-5

        # 3) 合同核定需量放宽到极大值（不发生超核定倍率）时，应与未启用合同核定结果完全一致
        b_no_c = compute_monthly_bill(res, BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=42.0))
        b_big_c = compute_monthly_bill(res, BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=42.0, contracted_demand_kw=1e7))
        assert abs(b_no_c.metrics["annual_bill_savings_yuan"] - b_big_c.metrics["annual_bill_savings_yuan"]) < 1e-6


class TestRainflowRandomInvariants:
    """雨流计数与 Miner 损伤随机序列不变量。"""

    def _random_soc_series(self, rng: np.random.Generator, n: int) -> list[float]:
        """生成含平台段、连续随机游走和离散跳变的 SOC（0–100%）序列，覆盖工程常见形态。"""
        mode = int(rng.integers(0, 3))
        if mode == 0:
            # 离散档位随机跳变（大量平台点）
            vals = rng.choice(np.linspace(0.0, 100.0, 21), size=n)
            return vals.tolist()
        if mode == 1:
            # 带趋势的正弦叠加噪声，截断到 [0, 100]
            t = np.arange(n) * rng.uniform(0.05, 0.8)
            s = 50.0 + 35.0 * np.sin(t) + 12.0 * np.sin(2.7 * t) + rng.normal(0.0, 4.0, size=n)
            return np.clip(np.round(s, 2), 0.0, 100.0).tolist()
        # 随机阶梯停留游走（run-length 平台段）
        levels = rng.uniform(5.0, 95.0, size=max(4, n // 12))
        reps = rng.integers(1, 25, size=len(levels))
        seq = np.repeat(levels, reps)[:n]
        return np.round(seq, 3).tolist()

    def test_random_closure_quantization_and_miner_conservation(self):
        rng = np.random.default_rng(987654)
        for _ in range(40):
            n = int(rng.integers(20, 2000))
            s = self._random_soc_series(rng, n)
            cap = float(rng.uniform(200.0, 5000.0))
            n_ref = float(rng.uniform(1500.0, 12000.0))
            k = float(rng.uniform(0.6, 2.2))
            life = analyze_soc_life(s, cap, ref_cycle_life=n_ref, dod_exponent=k)
            m = life.metrics
            cdf = life.cycles_df
            bdf = life.dod_bins_df

            # 1) 循环次数守恒与半整数量子化
            assert abs(m["closure_residual"]) < 1e-12
            assert abs(2.0 * m["rainflow_total_cycles"] - round(2.0 * m["rainflow_total_cycles"])) < 1e-9
            assert m["reversal_count"] % 1 == 0

            # 2) 明细字段、S-N 寿命公式与损伤公式逐行精确成立
            assert (cdf["dod"] > 0.0).all() and (cdf["dod"] <= 1.0 + 1e-12).all()
            assert set(np.round(cdf["count"].to_numpy(), 8).tolist()) <= {0.5, 1.0}
            assert np.allclose(cdf["dod"].to_numpy(), np.minimum(1.0, cdf["range"].to_numpy() / 100.0), rtol=1e-12, atol=1e-12)
            assert np.allclose(
                cdf["life_cycles_at_dod"].to_numpy(),
                n_ref * np.power(cdf["dod"].to_numpy(), -k),
                rtol=1e-12,
            )
            assert np.allclose(cdf["damage"].to_numpy(), cdf["count"].to_numpy() / cdf["life_cycles_at_dod"].to_numpy(), rtol=1e-12)

            # 3) DOD 十分箱汇总与全局总量严格守恒
            assert abs(bdf["全循环当量次数"].sum() - m["rainflow_total_cycles"]) < 1e-9
            assert abs(bdf["寿命损伤贡献"].sum() - m["miner_life_damage"]) < 1e-9
            assert abs(m["throughput_equivalent_mwh"] - m["rainflow_dod_equivalent_cycles"] * cap / 1000.0) < 1e-9
            if m["miner_life_damage"] > 1e-12:
                assert abs(m["estimated_cycle_life_years"] - 1.0 / m["miner_life_damage"]) < 1e-12
                assert abs(m["life_damage_per_mwh_throughput"] - m["miner_life_damage"] / m["throughput_equivalent_mwh"]) < 1e-15
            else:
                assert m["estimated_cycle_life_years"] is None

            # 4) N_ref 减半则 Miner 损伤精确翻倍、外推寿命精确减半（k 与循环明细不受影响）
            life_half = analyze_soc_life(s, cap, ref_cycle_life=n_ref * 0.5, dod_exponent=k)
            assert np.allclose(life_half.cycles_df["count"].to_numpy(), cdf["count"].to_numpy(), rtol=0, atol=0)
            assert abs(life_half.metrics["miner_life_damage"] - 2.0 * m["miner_life_damage"]) < 1e-12

    def test_affine_amplitude_scaling_and_mirror_symmetry(self):
        rng = np.random.default_rng(424242)
        for _ in range(20):
            raw = self._random_soc_series(rng, int(rng.integers(60, 900)))
            arr = np.asarray(raw, dtype=float)
            # 缩放幅度因子 a ∈ (0, 1)，中心化在 50% 附近，严格不改变大小顺序与极值点结构
            a = float(rng.uniform(0.25, 0.85))
            b = 50.0 * (1.0 - a)
            scaled = np.clip(a * arr + b, 0.0, 100.0)

            base = rainflow_extract_cycles(arr)
            sc = rainflow_extract_cycles(scaled)
            assert len(base) == len(sc)
            assert np.allclose(base["count"].to_numpy(), sc["count"].to_numpy(), rtol=0, atol=0)
            assert np.allclose(sc["range"].to_numpy(), a * base["range"].to_numpy(), rtol=1e-11, atol=1e-10)

            # 镜像序列 100 - SOC：峰谷互换，提取出的幅值多重集与循环计数多重集完全相同
            mir = rainflow_extract_cycles(100.0 - arr)
            assert len(mir) == len(base)
            assert np.allclose(np.sort(mir["range"].to_numpy()), np.sort(base["range"].to_numpy()), rtol=1e-10, atol=1e-9)
            assert np.allclose(np.sort(mir["count"].to_numpy()), np.sort(base["count"].to_numpy()), rtol=0, atol=0)

    def test_degenerate_sequences_edge_cases(self):
        # 恒定 SOC：extract_reversals 仅保留 1 个起始锚点、无交替极值段，0 循环、0 损伤，寿命外推为 None
        assert extract_reversals([50.0] * 500) == [(0, 50.0)]
        flat = analyze_soc_life([50.0] * 500, 1000.0)
        assert flat.metrics["reversal_count"] == 1.0
        assert flat.metrics["rainflow_total_cycles"] == 0.0
        assert flat.metrics["miner_life_damage"] == 0.0
        assert flat.metrics["estimated_cycle_life_years"] is None

        # 单次单调 0→100%：2 个极值点（首尾），提取 1 个半循环，恰好对应 (n_rev−1)/2 = 0.5 次闭合
        ramp = analyze_soc_life([0.0, 10.0, 30.0, 60.0, 100.0], 2000.0, ref_cycle_life=5000.0, dod_exponent=1.0)
        assert ramp.metrics["reversal_count"] == 2.0
        assert ramp.metrics["rainflow_total_cycles"] == 0.5
        assert ramp.metrics["closure_residual"] == pytest.approx(0.0, abs=1e-12)
        assert ramp.metrics["rainflow_dod_equivalent_cycles"] == pytest.approx(0.5)
        # 1 个 100% DOD 半循环损伤 = 0.5 / 5000 = 0.0001 -> 外推 10,000 年（1 天 1 次的量纲解释边界演示）
        assert ramp.metrics["miner_life_damage"] == pytest.approx(0.5 / 5000.0)


class TestPolicyTariffRandomInvariants:
    """官方政策静态时段与绝对电价公式随机基数不变量。"""

    def test_random_base_price_formula_and_full_coverage(self):
        rng = np.random.default_rng(20261001)
        for key, pol in OFFICIAL_POLICIES.items():
            for _ in range(5):
                b = float(rng.uniform(0.2, 1.2))
                c = float(rng.uniform(0.0, 0.4))
                rules = build_policy_rules(key, floating_base_yuan_per_kwh=b, fixed_component_yuan_per_kwh=c)
                ts = build_price_series(rules, 2025, pol.slot_minutes)
                expected_rows = int(8760 * 60 / pol.slot_minutes)
                assert len(ts) == expected_rows
                assert ts.index.is_monotonic_increasing and ts.index.is_unique
                assert ts["price"].notna().all() and ts["period_type"].notna().all()

                # 时段类型合法且比例表中存在对应系数
                ptypes = set(ts["period_type"].astype(str).unique())
                assert ptypes <= set(pol.ratios.keys())

                k_vec = np.array([pol.ratios[str(pt)] for pt in ts["period_type"]], dtype=float)
                # build_policy_rules 对规则电价统一做 6 位小数舍入：既精确等于 round(B*k+C, 6)，舍入误差又严格 ≤ 0.5e-6
                exact_rounded = np.round(b * k_vec + c, 6)
                assert np.allclose(ts["price"].to_numpy(dtype=float), exact_rounded, rtol=0.0, atol=1e-12)
                assert np.max(np.abs(ts["price"].to_numpy(dtype=float) - (b * k_vec + c))) <= 5.0e-7 + 1e-12
                assert np.allclose(ts["price"].min(), np.round(b * float(k_vec.min()) + c, 6), atol=1e-12)
                assert np.allclose(ts["price"].max(), np.round(b * float(k_vec.max()) + c, 6), atol=1e-12)
                # 全年电价均值严格落在最低与最高时段价之间
                assert ts["price"].min() - 1e-12 <= ts["price"].mean() <= ts["price"].max() + 1e-12

            # 生成主引擎可接受的标准配置：往返 to_dict 不变，且政策时段规则电价与比例公式一致
            cfg = policy_to_config(key, floating_base_yuan_per_kwh=0.65, fixed_component_yuan_per_kwh=0.12)
            assert cfg.dispatch.interval_minutes == pol.slot_minutes
            assert cfg.to_dict()["dispatch"]["interval_minutes"] == pol.slot_minutes

    def test_base_price_bounds_rejected(self):
        for bad_b in (0.0, -0.1, 50.1):
            with pytest.raises(ValueError):
                build_policy_rules("sd_2026_68", floating_base_yuan_per_kwh=bad_b)


def _discover_all_cli_commands() -> list[str | None]:
    """从真实 CLI parser 动态发现全部子命令，保证后续新增子命令自动纳入 --help 冒烟回归。"""
    from bess_arbitrage.cli import build_parser

    parser = build_parser()
    for action in parser._actions:
        if action.choices:
            return [None, *sorted(action.choices)]
    return [None]


class TestCliHelpSmokeRegression:
    """回归防线：所有子命令与主 parser 的 --help 必须正常退出（code=0），杜绝 help 文本裸 % 转义崩溃。"""

    @pytest.mark.parametrize("cmd", _discover_all_cli_commands())
    def test_all_subcommand_help_exit_zero(self, cmd, capsys):
        from bess_arbitrage.cli import main

        argv = ([cmd] if cmd is not None else []) + ["--help"]
        with pytest.raises(SystemExit) as exc_info:
            main(argv)
        assert exc_info.value.code == 0
        assert "usage:" in capsys.readouterr().out
