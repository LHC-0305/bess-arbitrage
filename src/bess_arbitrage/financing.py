"""储能项目融资杠杆、折旧抵税、亏损结转企业所得税与双口径现金流测算。

本模块在既有全投资税前模型之上提供专业的投融资后处理分析，**不修改 ``SimulationConfig`` 字段与指纹**，
直接消费 ``ProjectResult.yearly`` 中引擎已核算的逐年收益与成本，保证口径一致、数字可手算复算。

1. 基础经营现金流对齐（严格对账）
---------------------------------
记引擎第 ``y`` 个运行年的业主分成毛收益 ``owner_arbitrage_yuan``、辅助用电成本 ``aux_cost_yuan``、运维成本 ``om_cost_yuan``、
期末残值 ``residual_value_yuan``（仅最后一个运行年非零）。则：

- 不含残值的项目税前经营现金流 ``CF_op_y = owner_arbitrage_yuan − aux_cost_yuan − om_cost_yuan``；
- 与 ``result.yearly.net_cash_flow_yuan`` 满足精确关系 ``net_cash_flow_yuan = CF_op_y + residual_value_yuan``。
- 当年应税所得（企业所得税口径）``TI_y = CF_op_y − Dep_y (− Interest_y)``（息税前列支折旧，股东口径再扣利息）。

2. 贷款还本付息计划（支持等额本息 / 等额本金）
------------------------------------------
- 第 0 时点一次性放款 ``L = CAPEX × loan_ratio``、企业自筹资本金 ``E_0 = CAPEX − L``；贷款自第 1 个运行年末开始还本付息，
  简化假设无建设期利息资本化与宽限期（在假设清单中明示）。
- 等额本息年还款额闭式公式（``r`` 为年贷款利率、``n`` 为合同贷款年限）：
  ``A = L × r / (1 − (1+r)^(−n))``（当 ``r = 0`` 时 ``A = L / n``）。
- 等额本金每年计划还本 ``L / n``，利息按年初贷款余额 ``B_{t-1} × r`` 计算。
- **退役结清规则**：若电池寿命/最低 SOH 限制导致实际运行年数少于合同贷款年限，则在最后一个实际运行年一次性清偿
  全部剩余本金及当年利息，保证 ``Σ 偿还本金 = L`` 精确成立、项目停运后不再遗留债务。

3. 直线折旧与企业所得税（含 5 年亏损结转 FIFO 与税收优惠期）
--------------------------------------------------------
- 应计提折旧总额 ``D_base = CAPEX × (1 − residual_value_rate)``（残值与引擎末年残值收入一致），
  计划每年计提 ``D_base / depreciation_years``（乘以当年运行比例 ``operating_fraction``）。
  若发生提前退役等导致折旧未提足，在最后一个运行年补提剩余全部未提折旧，确保 ``累计折旧 == D_base``、
  期末账面净值 ``= CAPEX × residual_value_rate == 残值收入``，从而残值回收不产生额外资产处置损益税（简化口径）。
- 亏损向后结转采用先进先出（FIFO）逐笔弥补，默认弥补期 ``loss_carryforward_years = 5`` 年（符合企业所得税法常规 5 年结转规则；
  第 ``v`` 年发生的亏损可在第 ``v+1, …, v+5`` 个运行年内弥补，第 ``v+6`` 年起未弥补部分自动到期作废）。
  当年应纳税所得额为正时先用最早到期亏损弥补再乘当年适用税率计税；亏损当年不计提负所得税（不即期退税）。
- 税收优惠参数 ``tax_free_years``（免征年数）与 ``tax_half_years``（紧随其后的减半征收年数）支持自定义或“三免三减半”预设，
  是否适用税收优惠由企业自行核实资质，默认均为 0（不预设有优惠）。
- **不含增值税（VAT）简化口径**：与主模型税前口径一致，未单独模拟设备进项税抵扣、销项税及附加税费。

4. 融资无关的全投资税后口径与资本金口径（严格区分）
-------------------------------------------------
- **全投资税后（FCFF，融资无关）**：计算所得税时**不扣利息**（税盾归属融资而非项目资产本身），
  ``FCFF_after_tax_y = CF_op_y − Tax_unlevered_y + Residual_y``，``t=0`` 现金流为 ``−CAPEX``。
  因此全投资税后 IRR/NPV 与 ``loan_ratio`` 无关（可在单元测试中改变贷款比例验证全投资税后 IRR 不变！）。
- **资本金（股东权益）**：``EquityCF_y = CF_op_y − Tax_levered_y − Principal_y − Interest_y + Residual_y``，
  ``t=0`` 现金流为 ``−(CAPEX − L)``。
- **偿债备付率 DSCR**：``DSCR_y = CFADS_y / DebtService_y``，其中可偿债现金流 ``CFADS_y = CF_op_y − Tax_levered_y``
  （标准口径不含期末处置残值），``DebtService_y = Principal_y + Interest_y``；仅在 ``DebtService_y > 0`` 的年份统计最小/平均 DSCR。

股东累计净收益大恒等式（由还本合计 = L 严格推出）：
``Σ_{t=0}^{T} EquityCF_t = 全投资税前累计净收益 − 贷款利息总额 − 企业所得税(杠杆口径)总额``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .finance import irr, npv, payback_period
from .simulation import ProjectResult

REPAYMENT_METHODS = ("equal_payment", "equal_principal")
REPAYMENT_METHOD_LABELS = {"equal_payment": "等额本息", "equal_principal": "等额本金"}


@dataclass(frozen=True)
class FinancingParams:
    """融资、折旧与所得税参数（独立数据类，不进入物理配置指纹）。"""

    loan_ratio: float = 0.7
    loan_annual_rate: float = 0.045
    loan_term_years: int = 8
    repayment_method: str = "equal_payment"
    income_tax_rate: float = 0.25
    tax_free_years: int = 0
    tax_half_years: int = 0
    depreciation_years: int = 10
    loss_carryforward_years: int = 5
    equity_discount_rate: float | None = None

    def __post_init__(self) -> None:
        for name in ("loan_ratio", "loan_annual_rate", "income_tax_rate"):
            val = getattr(self, name)
            if not np.isfinite(val):
                raise ValueError(f"{name} 必须为有限数")
        if not (0.0 <= self.loan_ratio <= 0.9):
            raise ValueError("loan_ratio 贷款比例须在 [0, 0.9] 之间（如 0.7 表示 70% 银行贷款）")
        if not (0.0 <= self.loan_annual_rate <= 0.3):
            raise ValueError("loan_annual_rate 贷款年利率须在 [0, 0.3] 之间")
        if not (0.0 <= self.income_tax_rate <= 0.5):
            raise ValueError("income_tax_rate 企业所得税率须在 [0, 0.5] 之间")
        for name in ("loan_term_years", "depreciation_years"):
            v = getattr(self, name)
            if isinstance(v, bool) or int(v) != v or int(v) < 1 or int(v) > 50:
                raise ValueError(f"{name} 必须为 1–50 之间的整数")
        for name in ("tax_free_years", "tax_half_years", "loss_carryforward_years"):
            v = getattr(self, name)
            if isinstance(v, bool) or int(v) != v or int(v) < 0 or int(v) > 50:
                raise ValueError(f"{name} 必须为 0–50 之间的整数")
        if self.repayment_method not in REPAYMENT_METHODS:
            raise ValueError(f"repayment_method 仅支持 {REPAYMENT_METHODS}")
        if self.equity_discount_rate is not None and (
            not np.isfinite(self.equity_discount_rate) or self.equity_discount_rate <= -1.0
        ):
            raise ValueError("equity_discount_rate 必须大于 -1 或为 None（默认取主模型折现率）")

    @classmethod
    def with_three_free_three_half(cls, **kwargs: Any) -> FinancingParams:
        """构建“三免三减半”企业所得税优惠期参数预设（前 3 个运行年免征、第 4–6 个运行年减半）。

        注意：仅为税务优惠测算参数预设，是否适用须由项目公司根据当期有效税收法规与自身资质核实。
        """
        kwargs.setdefault("tax_free_years", 3)
        kwargs.setdefault("tax_half_years", 3)
        return cls(**kwargs)


class _LossCarryforwardPool:
    """FIFO 亏损结转弥补池（按运行年序号 ``y = 1, 2, …`` 记录每笔亏损的发生年份与剩余额度）。"""

    def __init__(self, max_carryforward_years: int) -> None:
        self.max_years = int(max_carryforward_years)
        self.buckets: list[list[float]] = []  # [vintage_year, remaining_loss]

    def settle(self, taxable_before_loss: float, year_seq: int, effective_tax_rate: float) -> tuple[float, float, float, float]:
        """结算单一年度所得税，返回 ``(所得税额, 当年弥补亏损额, 当年过期作废亏损额, 期末未弥补亏损池余额)``。"""
        expired = 0.0
        if self.max_years > 0:
            alive: list[list[float]] = []
            for vintage, amount in self.buckets:
                # 第 vintage 年亏损可弥补第 vintage+1 … vintage+max_years 年（恰好 max_years 个纳税年度）
                if year_seq - vintage > self.max_years:
                    expired += amount
                elif amount > 1e-12:
                    alive.append([vintage, amount])
            self.buckets = alive
        else:
            expired = sum(b[1] for b in self.buckets)
            self.buckets = []

        used_loss = 0.0
        net_taxable = max(0.0, float(taxable_before_loss))
        if taxable_before_loss < 0 and self.max_years > 0:
            loss_amt = -float(taxable_before_loss)
            self.buckets.append([year_seq, loss_amt])
        elif taxable_before_loss < 0 and self.max_years == 0:
            pass  # 不允许亏损结转时，当年亏损不作后续抵扣（仍计入当年亏损净额口径用于信息展示，不入池）

        if net_taxable > 0 and self.buckets:
            remaining_income = net_taxable
            new_buckets: list[list[float]] = []
            for vintage, amount in self.buckets:
                if remaining_income <= 1e-12 or amount <= 1e-12:
                    if amount > 1e-12:
                        new_buckets.append([vintage, amount])
                    continue
                take = min(remaining_income, amount)
                used_loss += take
                remaining_income -= take
                if amount - take > 1e-12:
                    new_buckets.append([vintage, amount - take])
            self.buckets = new_buckets
            net_taxable = max(0.0, remaining_income)

        tax = max(0.0, net_taxable) * effective_tax_rate
        pool_end = sum(b[1] for b in self.buckets)
        return float(tax), float(used_loss), float(expired), float(pool_end)


@dataclass
class FinancingReport:
    """投融资与税务测算完整输出。"""

    params: FinancingParams
    metrics: dict[str, float | int | None]
    schedule_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def compute_financing_report(
    result: ProjectResult,
    params: FinancingParams | None = None,
) -> FinancingReport:
    """计算还本付息计划、折旧摊销、企业所得税、全投资税后与资本金双口径 IRR/NPV 及 DSCR。

    Args:
        result: 已完成测算的 ``ProjectResult``（不要求保留逐时曲线，``yearly`` 与 ``metrics`` 已足够）。
        params: 融资税务参数；默认 70% 贷款、年利率 4.5%、8 年等额本息、25% 所得税、10 年直线折旧、5 年亏损结转。
            若希望默认无杠杆结果，可显式传入 ``FinancingParams(loan_ratio=0.0)``。

    Returns:
        ``FinancingReport``，包含指标字典、逐年财务明细表与中文模型假设清单。
    """
    p = params or FinancingParams()
    f = result.config.financial
    ydf = result.yearly
    n_rows = len(ydf)
    capex = float(result.metrics["capex_total_yuan"])
    residual_rate = float(f.residual_value_rate)
    depreciable_base = capex * (1.0 - residual_rate)

    loan_principal = capex * p.loan_ratio
    equity_initial = capex - loan_principal
    r_loan = float(p.loan_annual_rate)
    n_term = int(p.loan_term_years)
    if p.repayment_method == "equal_payment":
        annual_payment_const = loan_principal * r_loan / (1.0 - (1.0 + r_loan) ** (-n_term)) if r_loan > 0 else loan_principal / n_term
    else:
        annual_payment_const = loan_principal / n_term  # 等额本金计划年还本额

    base_annual_dep = depreciable_base / int(p.depreciation_years)
    disc_rate = float(f.discount_rate)
    eq_disc_rate = disc_rate if p.equity_discount_rate is None else float(p.equity_discount_rate)

    pool_unlevered = _LossCarryforwardPool(p.loss_carryforward_years)
    pool_levered = _LossCarryforwardPool(p.loss_carryforward_years)

    balance = loan_principal
    cum_dep = 0.0
    records: list[dict[str, float | int | None]] = []
    times = [0.0]
    cfs_unlevered = [-capex]
    cfs_equity = [-equity_initial]

    for i, row in ydf.iterrows():
        seq = i + 1  # 第几个实际运行年（1-based）
        frac = float(row["operating_fraction"])
        owner_rev = float(row["owner_arbitrage_yuan"])
        aux = float(row["aux_cost_yuan"])
        om = float(row["om_cost_yuan"])
        residual = float(row["residual_value_yuan"])
        t_year = float(row["time_years"])
        times.append(t_year)

        # 税前经营现金流必须与引擎 net_cash_flow_yuan 扣除残值后完全一致
        cf_op = owner_rev - aux - om

        # 还本付息
        b_start = max(0.0, balance)
        interest = b_start * r_loan
        if b_start <= 1e-9:
            principal_pay = 0.0
            interest = 0.0
            debt_service = 0.0
            b_end = 0.0
        elif seq == n_rows or seq >= n_term:
            # 最后一个实际运行年或已到合同末年：结清全部剩余本金（消除尾差并保证退役不欠贷）
            principal_pay = b_start
            debt_service = principal_pay + interest
            b_end = 0.0
        else:
            if p.repayment_method == "equal_payment":
                principal_pay = max(0.0, annual_payment_const - interest)
            else:
                principal_pay = loan_principal / n_term
            principal_pay = min(principal_pay, b_start)
            debt_service = principal_pay + interest
            b_end = max(0.0, b_start - principal_pay)
        balance = b_end

        # 直线折旧（末年补提未提足部分，保证残值=账面净值）
        if seq < n_rows:
            dep = min(base_annual_dep * frac, max(0.0, depreciable_base - cum_dep)) if seq <= int(p.depreciation_years) else 0.0
        else:
            dep = max(0.0, depreciable_base - cum_dep)
        cum_dep += dep
        book_value_end = max(0.0, capex - cum_dep)

        # 当年适用所得税税率（按第 1 个运行年起算优惠期）
        if seq <= p.tax_free_years:
            eff_rate = 0.0
        elif seq <= p.tax_free_years + p.tax_half_years:
            eff_rate = p.income_tax_rate * 0.5
        else:
            eff_rate = p.income_tax_rate

        ebit = cf_op - dep
        tax_u, loss_u, exp_u, pool_u_end = pool_unlevered.settle(ebit, seq, eff_rate)
        taxable_levered = ebit - interest
        tax_l, loss_l, exp_l, pool_l_end = pool_levered.settle(taxable_levered, seq, eff_rate)

        cf_u_year = cf_op - tax_u + residual
        cf_eq_year = cf_op - tax_l - principal_pay - interest + residual
        cfs_unlevered.append(cf_u_year)
        cfs_equity.append(cf_eq_year)

        cfads = cf_op - tax_l
        dscr = (cfads / debt_service) if debt_service > 1e-6 else None

        records.append(
            {
                "运行年": int(row["year_index"]),
                "折现时点(年)": t_year,
                "运行比例": frac,
                "税前经营现金流(元)": cf_op,
                "期末残值(元)": residual,
                "期初贷款余额(元)": b_start,
                "偿还本金(元)": principal_pay,
                "支付利息(元)": interest,
                "本息合计(元)": debt_service,
                "期末贷款余额(元)": b_end,
                "折旧额(元)": dep,
                "期末账面净值(元)": book_value_end,
                "全投资应税所得EBIT(元)": ebit,
                "全投资弥补亏损(元)": loss_u,
                "全投资企业所得税(元)": tax_u,
                "股东应税所得(息税后)(元)": taxable_levered,
                "股东弥补亏损(元)": loss_l,
                "股东口径所得税(元)": tax_l,
                "当年执行所得税率": eff_rate,
                "期末未弥补亏损池(元)": pool_l_end,
                "全投资税后现金流(元)": cf_u_year,
                "资本金现金流(元)": cf_eq_year,
                "可偿债现金流CFADS(元)": cfads,
                "偿债备付率DSCR": dscr,
                "过期作废亏损_全投资(元)": exp_u,
                "过期作废亏损_股东(元)": exp_l,
            }
        )

    schedule_df = pd.DataFrame(records)
    total_principal_repay = float(schedule_df["偿还本金(元)"].sum()) if n_rows else 0.0
    total_interest = float(schedule_df["支付利息(元)"].sum()) if n_rows else 0.0
    total_tax_u = float(schedule_df["全投资企业所得税(元)"].sum()) if n_rows else 0.0
    total_tax_l = float(schedule_df["股东口径所得税(元)"].sum()) if n_rows else 0.0
    total_dep = float(schedule_df["折旧额(元)"].sum()) if n_rows else 0.0

    # 大恒等式核验：股东累计净现金流 = 全投资税前净收益 − 利息总额 − 股东口径所得税总额
    lifetime_equity_cf_sum = float(sum(cfs_equity))
    pretax_net_profit_total = float(result.metrics["net_profit_total_yuan"])
    equity_bridge_rhs = pretax_net_profit_total - total_interest - total_tax_l
    bridge_residual = lifetime_equity_cf_sum - equity_bridge_rhs

    dscr_series = [float(v) for v in schedule_df["偿债备付率DSCR"].tolist() if v is not None and np.isfinite(v)]
    min_dscr = min(dscr_series) if dscr_series else None
    avg_dscr = (sum(dscr_series) / len(dscr_series)) if dscr_series else None
    dscr_below_1_years = sum(1 for v in dscr_series if v < 1.0 - 1e-12)
    dscr_below_12_years = sum(1 for v in dscr_series if v < 1.2 - 1e-12)

    u_irr = irr(cfs_unlevered, times)
    e_irr = irr(cfs_equity, times)
    spread_pct_points = (e_irr - u_irr) * 100.0 if (u_irr is not None and e_irr is not None) else None

    # 折旧闭合残差：累计折旧应等于 CAPEX × (1−残值率)，末年账面净值等于残值收入
    final_book_value = float(schedule_df["期末账面净值(元)"].iloc[-1]) if n_rows else capex
    expected_salvage = capex * residual_rate

    metrics: dict[str, float | int | None] = {
        "capex_total_yuan": capex,
        "loan_principal_yuan": loan_principal,
        "equity_initial_yuan": equity_initial,
        "total_principal_repay_yuan": total_principal_repay,
        "principal_repay_diff_yuan": total_principal_repay - loan_principal,
        "total_interest_yuan": total_interest,
        "depreciable_base_yuan": depreciable_base,
        "total_depreciation_yuan": total_dep,
        "final_book_value_yuan": final_book_value,
        "expected_salvage_value_yuan": expected_salvage,
        "total_income_tax_unlevered_yuan": total_tax_u,
        "total_income_tax_levered_yuan": total_tax_l,
        "unlevered_after_tax_irr": u_irr,
        "unlevered_after_tax_npv_yuan": float(npv(disc_rate, cfs_unlevered, times)),
        "unlevered_after_tax_static_payback_years": payback_period(cfs_unlevered, times, 0.0),
        "unlevered_after_tax_discounted_payback_years": payback_period(cfs_unlevered, times, disc_rate),
        "equity_irr": e_irr,
        "equity_npv_yuan": float(npv(eq_disc_rate, cfs_equity, times)),
        "equity_static_payback_years": payback_period(cfs_equity, times, 0.0),
        "equity_discounted_payback_years": payback_period(cfs_equity, times, eq_disc_rate),
        "equity_discount_rate_used": eq_disc_rate,
        "equity_minus_unlevered_irr_pct_points": spread_pct_points,
        "min_dscr": min_dscr,
        "avg_dscr": avg_dscr,
        "dscr_below_1_years": int(dscr_below_1_years),
        "dscr_below_1_2_years": int(dscr_below_12_years),
        "lifetime_equity_net_profit_yuan": lifetime_equity_cf_sum,
        "equity_profit_bridge_residual_yuan": float(bridge_residual),
        "ending_loan_balance_yuan": float(balance),
        "operating_years_simulated": int(n_rows),
        "loan_contract_term_years": int(n_term),
    }

    assumptions = [
        "现金流口径：与主模型一致的不含增值税（VAT）简化口径，未单独模拟设备进项税抵扣、销项税及附加税费；折旧与所得税仅为测算参考，不构成税务意见。",
        "放款与还款时点：贷款于第 0 时点一次性发放（L = CAPEX × 贷款比例），自第 1 个运行年末开始按年还本付息，简化假设建设期利息为 0、无宽限期。",
        "退役结清规则：若因循环寿命或最低 SOH 阈值提前停运，最后一个运行年一次性偿还全部剩余贷款本金及当年利息，确保累计还本等于贷款本金、停运后无遗留债务。",
        "折旧与残值口径：直线折旧基数为 CAPEX × (1 − 残值率)，按折旧年限均匀计提（乘以当年运行比例）；末年补足未提折旧使账面净值恰等于残值收入，故残值回收不产生额外处置损益税（简化假设）。",
        "亏损结转口径：企业所得税采用 FIFO（先到期先弥补）向后结转，默认弥补期 5 年（第 v 年亏损可弥补第 v+1 至 v+max_years 年所得，过期未用部分自动作废）；当年亏损不产生即期退税；亏损先冲减应纳税所得额后乘当年适用税率。",
        "税收优惠口径：tax_free_years 免征期与 tax_half_years 减半征收期均从第 1 个运行年起连续计算，是否满足国家税收优惠条件需企业自行核实。",
        "双 IRR 口径区分：全投资税后 IRR 计算应税所得时不扣利息（不含利息税盾），因此与贷款比例无关；资本金 IRR 考虑利息抵税与还本付息杠杆效应，折现率采用资本金折现率（默认同主模型折现率）。",
        "DSCR 口径：DSCR = (税前经营现金流 − 当年企业所得税) / (当年还本 + 付息)，分子不含期末资产处置残值；已还清贷款的年份分母为 0，不参与最小/平均 DSCR 统计。",
    ]
    return FinancingReport(params=p, metrics=metrics, schedule_df=schedule_df, assumptions=assumptions)
