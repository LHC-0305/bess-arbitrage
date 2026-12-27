"""增值税（VAT）进销项抵扣与留抵滚动、附加税费及贷款宽限期测算模块（v0.4.0 新增）。

在 v0.3.0 ``financing.py``（简化税前所得口径）基础上，本模块针对中国工商业储能项目的真实税务与银行信贷结构，
提供两项硬核深化：

1. 增值税链条与留抵滚动（默认税率：电力 13%、设备 13%、运维服务 6%）
----------------------------------------------------------------
- 设备含税采购：若 ``capex_price_is_vat_inclusive=True``，含税总投资 ``CAPEX_含税`` 拆分为不含税固定资产原值
  ``CAPEX_净 = CAPEX_含税 / (1 + r_设备)`` 与设备进项税额 ``I_0 = CAPEX_含税 − CAPEX_净``。折旧按不含税原值
  与残值率计提（符合增值税一般纳税人专票抵扣会计处理）。
- 当期销项与进项（总额法分解，严格满足 ``含税结算收入 − 含税充电成本 = 引擎 owner_arbitrage``）：
  设业主分成比例为 ``s``，定义含税结算总收入 ``R_含税 = (放电总收入 + SOC结算 + 需量节省) × s``、
  含税充电支出 ``C_含税 = 充电成本 × s``，则代数上恒有 ``R_含税 − C_含税 = owner_arbitrage``（不依赖
  ``keep_hourly``）。分别按电力增值税率 ``r_电`` 剥离销项税 ``O = R_含税 × r_电/(1+r_电)`` 与充电进项税；
  辅助用电按 ``r_电`` 计进项；运维若视为含税报价按 ``r_运维`` 计进项（进项税率设为 0 即表示不可抵扣）。
- 留抵池滚动（按现金实缴口径）：
  ``可抵扣进项合计 = 期初留抵 + 当期进项合计``；
  ``实缴增值税 = max(0, 销项税 − 可抵扣进项合计)``；
  ``期末留抵 = max(0, 可抵扣进项合计 − 销项税)``。
  留抵税额作为税款债权资产结转以后期间抵扣，不假设提前政府现金退税；若设置 ``refund_ending_credit=True``，
  则允许在项目最后一个运行年末按账面余额结清退回剩余留抵（期末留抵归零）。
- 附加税费：城市维护建设税（7%）+ 教育费附加（3%）+ 地方教育附加（2%）合计按 **实缴增值税** 的
  ``surcharge_rate_on_vat_paid``（默认 12%）计征；实缴增值税为 0（留抵抵扣期）时附加税费自然为 0。附加税费
  在计算企业所得税时作为税金及附加税前扣除。
- 不含税企业所得税税基：``EBIT_U = 不含税结算收入 − 不含税充电成本 − 不含税辅助电费 − 不含税运维 − 附加税费 − 折旧``；
  股东（融资）口径再减利息支出（依据中国增值税规定，贷款服务进项税额不得抵扣，故利息不作进项剥离、全额税前扣除）。
  亏损结转、三免三减半优惠完全复用 ``financing._LossCarryforwardPool`` 与主模型优惠期规则。

2. 银行贷款宽限期（Grace Period，只付息不还本）
------------------------------------------------
设贷款期限 ``N_d`` 年、宽限期 ``g`` 年（``0 ≤ g < N_d``）。第 1…g 个运行年仅付利息、不还本金；自第 ``g+1``
运行年起按剩余还本期限 ``N_amort = N_d − g`` 年重新摊销剩余本金（宽限期内不还本，故进入还本期期初本金即原贷款额）：

- 等额本息：宽限期后年还款额按 ``N_amort`` 年期年金公式 ``A = L·r / (1 − (1+r)^(−N_amort))`` 重算；
- 等额本金：宽限期后每年还本金 ``L / N_amort``；
- 最后一个实际运行年或第 ``N_d`` 年强制结清全部剩余本金，确保退役不欠贷。

3. 双重会计大恒等式与退化校验
----------------------------
- 现金收付口径与权责发生制不含税口径逐年严格相等（勾稽残差 < 1e-6 元）：
  ``含税经营现金流 − 实缴VAT − 附加 − 所得税 = (不含税收入 − 不含税成本 − 附加 − 所得税) + (期初留抵 − 期末留抵)``。
  全周期求和后设备期初留抵与 ``t=0`` 含税 CAPEX 中的设备进项税项精确相消，期末未变现留抵债权在右端显式扣减。
- 资本金现金流桥：``Σ 资本金现金流 = Σ 全投资现金流 + (全投资所得税 − 股东所得税) − 利息总额 + (贷款本金 − 偿还本金合计)``
  （其中股东因利息税盾与亏损弥补差异少缴的所得税 ``全投资所得税 − 股东所得税`` 归股东所有）。
- 退化对拍保证：当 ``vat_enabled=False`` 且 ``grace_period_years=0`` 时，全部现金流、所得税、IRR、NPV 与原生
  ``financing.compute_financing_report`` 在浮点精度（1e-9 相对误差）内完全一致。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from bess_arbitrage.finance import irr, npv, payback_period
from bess_arbitrage.financing import (
    FinancingParams,
    _LossCarryforwardPool,
    compute_financing_report,
)
from bess_arbitrage.simulation import ProjectResult


@dataclass(frozen=True)
class VATTaxParams:
    """中国增值税与附加税费参数。"""

    vat_enabled: bool = True
    equipment_vat_rate: float = 0.13
    power_vat_rate: float = 0.13
    om_vat_rate: float = 0.06
    surcharge_rate_on_vat_paid: float = 0.12
    capex_price_is_vat_inclusive: bool = True
    om_cost_is_vat_inclusive: bool = True

    def __post_init__(self) -> None:
        for b_name in ("vat_enabled", "capex_price_is_vat_inclusive", "om_cost_is_vat_inclusive"):
            if not isinstance(getattr(self, b_name), bool):
                raise ValueError(f"{b_name} 必须为布尔值")
        for name, v in (
            ("equipment_vat_rate", self.equipment_vat_rate),
            ("power_vat_rate", self.power_vat_rate),
            ("om_vat_rate", self.om_vat_rate),
        ):
            if not np.isfinite(float(v)) or not (0.0 <= float(v) <= 0.5):
                raise ValueError(f"{name} 须在 [0, 0.5] 之间，收到：{v!r}")
        if not np.isfinite(float(self.surcharge_rate_on_vat_paid)) or not (
            0.0 <= float(self.surcharge_rate_on_vat_paid) <= 1.0
        ):
            raise ValueError("surcharge_rate_on_vat_paid 须在 [0, 1] 之间")


@dataclass
class VATTaxReport:
    """增值税留抵与宽限期融资税务报告。"""

    financing_params: FinancingParams
    vat_params: VATTaxParams
    grace_period_years: int
    refund_ending_credit: bool
    metrics: dict[str, float | int | None]
    schedule_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def _split_vat_inclusive(amount_incl: float, rate: float, enabled: bool) -> tuple[float, float]:
    """把含税金额拆成 ``(不含税金额, 增值税额)``；未启用增值税时原额返回、税额为 0。"""
    if not enabled:
        return float(amount_incl), 0.0
    net = float(amount_incl) / (1.0 + float(rate))
    return net, float(amount_incl) - net


def compute_vat_tax_report(
    result: ProjectResult,
    financing_params: FinancingParams | None = None,
    vat_params: VATTaxParams | None = None,
    *,
    grace_period_years: int = 0,
    refund_ending_credit: bool = False,
) -> VATTaxReport:
    """计算增值税留抵滚动、附加税费、贷款宽限期下的全投资税后与资本金现金流及双口径 IRR/NPV/DSCR。

    Args:
        result: 已完成测算的 ``ProjectResult``（只需 ``yearly`` 与 ``metrics``，无需逐时数据）。
        financing_params: 贷款比例/利率/期限/还款方式与企业所得税、折旧、亏损弥补参数。
        vat_params: 增值税及附加税费参数；默认 ``VATTaxParams()``。
        grace_period_years: 贷款宽限期（年，只付息不还本），须为整数且 ``0 <= g < loan_term_years``。
        refund_ending_credit: 是否在最后一个运行年末按账面余额退还未抵扣完的期末留抵（默认 False 保守不退）。

    Returns:
        ``VATTaxReport``，含逐年对账明细表、双口径指标、留抵与税款汇总和残差自检值。
    """
    p = financing_params or FinancingParams()
    v = vat_params or VATTaxParams()
    if isinstance(grace_period_years, bool) or not isinstance(grace_period_years, (int, np.integer)):
        raise ValueError(f"grace_period_years 必须为整数，收到：{grace_period_years!r}")
    g = int(grace_period_years)
    n_term = int(p.loan_term_years)
    if not (0 <= g < n_term):
        raise ValueError(f"宽限期须满足 0 <= grace_period_years < loan_term_years({n_term})，收到 {g}")
    if not isinstance(refund_ending_credit, bool):
        raise ValueError("refund_ending_credit 必须为布尔值")

    f = result.config.financial
    ydf = result.yearly
    n_rows = len(ydf)
    capex_incl = float(result.metrics["capex_total_yuan"])
    residual_rate = float(f.residual_value_rate)
    owner_share = float(f.revenue_share)

    # 不含税固定资产原值与设备期初留抵进项税
    if v.vat_enabled and v.capex_price_is_vat_inclusive:
        capex_dep = capex_incl / (1.0 + float(v.equipment_vat_rate))
    else:
        capex_dep = capex_incl
    equip_input_vat = capex_incl - capex_dep if v.vat_enabled else 0.0

    depreciable_base = capex_dep * (1.0 - residual_rate)
    base_annual_dep = depreciable_base / int(p.depreciation_years)

    loan_principal = capex_incl * p.loan_ratio
    equity_initial = capex_incl - loan_principal
    r_loan = float(p.loan_annual_rate)
    n_amort = n_term - g  # 宽限期后的还本年限（>= 1）
    if p.repayment_method == "equal_payment":
        post_annuity = loan_principal * r_loan / (1.0 - (1.0 + r_loan) ** (-n_amort)) if r_loan > 0 else loan_principal / n_amort
    else:
        post_annuity = loan_principal / n_amort

    disc_rate = float(f.discount_rate)
    eq_disc_rate = disc_rate if p.equity_discount_rate is None else float(p.equity_discount_rate)
    pool_un = _LossCarryforwardPool(p.loss_carryforward_years)
    pool_lev = _LossCarryforwardPool(p.loss_carryforward_years)

    balance = loan_principal
    cum_dep = 0.0
    vat_pool = equip_input_vat if v.vat_enabled else 0.0

    times = [0.0]
    cfs_u: list[float] = [-capex_incl]
    cfs_eq: list[float] = [-equity_initial]

    records: list[dict[str, float | int | None]] = []
    max_year_accrual_err = 0.0

    for i, row in ydf.iterrows():
        seq = i + 1
        frac = float(row["operating_fraction"])
        t_year = float(row["time_years"])
        owner_rev = float(row["owner_arbitrage_yuan"])
        aux = float(row["aux_cost_yuan"])
        om = float(row["om_cost_yuan"])
        residual = float(row["residual_value_yuan"])
        times.append(t_year)

        cf_op_cash = owner_rev - aux - om  # 引擎口径含税税前经营现金流

        # 总额法拆分：确保 sales_incl − charge_incl == owner_rev（主模型 owner_arbitrage）
        sales_incl = (
            float(row["discharge_revenue_yuan"])
            + float(row["soc_settlement_yuan"])
            + float(row["demand_savings_yuan"])
        ) * owner_share
        charge_incl = float(row["charge_cost_yuan"]) * owner_share
        if abs((sales_incl - charge_incl) - owner_rev) > 1e-6:
            raise RuntimeError(f"总额法分解与引擎 owner_arbitrage 不符：第 {seq} 年残差 {sales_incl - charge_incl - owner_rev}")

        sales_ex, out_vat = _split_vat_inclusive(sales_incl, v.power_vat_rate, v.vat_enabled)
        charge_ex, in_vat_charge = _split_vat_inclusive(charge_incl, v.power_vat_rate, v.vat_enabled)
        aux_ex, in_vat_aux = _split_vat_inclusive(aux, v.power_vat_rate, v.vat_enabled)
        if v.vat_enabled and v.om_cost_is_vat_inclusive:
            om_ex, in_vat_om = _split_vat_inclusive(om, v.om_vat_rate, True)
        else:
            om_ex, in_vat_om = om, 0.0
        in_vat_current = in_vat_charge + in_vat_aux + in_vat_om

        # 增值税留抵滚动与实缴增值税
        pool_start = vat_pool if v.vat_enabled else 0.0
        if v.vat_enabled:
            avail_credit = pool_start + in_vat_current
            vat_paid = max(0.0, out_vat - avail_credit)
            pool_after_operating = max(0.0, avail_credit - out_vat)
            surcharge = vat_paid * float(v.surcharge_rate_on_vat_paid)
            credit_refund = pool_after_operating if (refund_ending_credit and seq == n_rows) else 0.0
            pool_end = pool_after_operating - credit_refund
        else:
            avail_credit = 0.0
            vat_paid = 0.0
            surcharge = 0.0
            credit_refund = 0.0
            pool_end = 0.0
        vat_pool = pool_end

        # 还本付息（含宽限期只付息不还本与期末强制结清）
        b_start = max(0.0, balance)
        interest = b_start * r_loan
        if b_start <= 1e-9:
            prin = 0.0
            interest = 0.0
            ds = 0.0
            b_end = 0.0
        elif seq <= g:
            prin = 0.0
            ds = interest
            b_end = b_start
        elif seq == n_rows or seq >= n_term:
            prin = b_start
            ds = prin + interest
            b_end = 0.0
        else:
            if p.repayment_method == "equal_payment":
                prin = max(0.0, post_annuity - interest)
            else:
                prin = loan_principal / n_amort
            prin = min(prin, b_start)
            ds = prin + interest
            b_end = max(0.0, b_start - prin)
        balance = b_end

        # 折旧（末年补提尾差，保证折旧合计精确等于不含税折旧基数）
        if seq < n_rows:
            dep = min(base_annual_dep * frac, max(0.0, depreciable_base - cum_dep)) if seq <= int(p.depreciation_years) else 0.0
        else:
            dep = max(0.0, depreciable_base - cum_dep)
        cum_dep += dep
        book_value_end = max(0.0, capex_dep - cum_dep)

        if seq <= p.tax_free_years:
            eff_rate = 0.0
        elif seq <= p.tax_free_years + p.tax_half_years:
            eff_rate = p.income_tax_rate * 0.5
        else:
            eff_rate = p.income_tax_rate

        ebit_u = sales_ex - charge_ex - aux_ex - om_ex - surcharge - dep
        ebit_lev_before_loss = ebit_u - interest
        tax_u, loss_u, exp_u, pool_u_end = pool_un.settle(ebit_u, seq, eff_rate)
        tax_l, loss_l, exp_l, pool_l_end = pool_lev.settle(ebit_lev_before_loss, seq, eff_rate)

        cf_u = cf_op_cash - vat_paid - surcharge - tax_u + residual + credit_refund
        cfads = cf_op_cash - vat_paid - surcharge - tax_l
        cf_eq = cfads - prin - interest + residual + credit_refund

        # 自检：现金收付法与不含税权责发生法（含留抵池变动调整）应严格一致
        cf_u_rhs = (sales_ex - charge_ex - aux_ex - om_ex - surcharge - tax_u) + residual + (pool_start - pool_end)
        cf_eq_rhs = (sales_ex - charge_ex - aux_ex - om_ex - surcharge - tax_l - interest) + residual + (pool_start - pool_end) - prin
        max_year_accrual_err = max(max_year_accrual_err, abs(cf_u - cf_u_rhs), abs(cf_eq - cf_eq_rhs))

        cfs_u.append(cf_u)
        cfs_eq.append(cf_eq)

        records.append(
            {
                "运行年": int(row["year_index"]),
                "折现时点(年)": t_year,
                "运行比例": frac,
                "期初留抵税额(元)": pool_start,
                "含税结算总收入(元)": sales_incl,
                "销项增值税(元)": out_vat,
                "当期进项增值税合计(元)": in_vat_current,
                "本期可抵扣进项合计(元)": avail_credit,
                "实缴增值税(元)": vat_paid,
                "附加税费(元)": surcharge,
                "期末留抵税额(元)": pool_end,
                "期末留抵退税(元)": credit_refund,
                "不含税固定资产原值(元)": capex_dep,
                "折旧额(元)": dep,
                "期末账面净值(元)": book_value_end,
                "全投资不含税EBIT(元)": ebit_u,
                "期末残值(元)": residual,
                "全投资所得税(元)": tax_u,
                "全投资弥补亏损(元)": loss_u,
                "全投资过期作废亏损(元)": exp_u,
                "全投资期末未弥补亏损池(元)": pool_u_end,
                "股东口径所得税(元)": tax_l,
                "股东弥补亏损(元)": loss_l,
                "股东过期作废亏损(元)": exp_l,
                "当年执行所得税率": eff_rate,
                "期初贷款余额(元)": b_start,
                "偿还本金(元)": prin,
                "支付利息(元)": interest,
                "本息合计(元)": ds,
                "期末贷款余额(元)": b_end,
                "可偿债现金流CFADS(元)": cfads,
                "偿债备付率DSCR": (cfads / ds) if ds > 1e-6 else None,
                "全投资税后含VAT现金流(元)": cf_u,
                "资本金现金流含VAT(元)": cf_eq,
                "期末股东未弥补亏损池(元)": pool_l_end,
            }
        )

    schedule_df = pd.DataFrame(records)
    total_principal_repay = float(schedule_df["偿还本金(元)"].sum()) if n_rows else 0.0
    total_interest = float(schedule_df["支付利息(元)"].sum()) if n_rows else 0.0
    total_output_vat = float(schedule_df["销项增值税(元)"].sum()) if n_rows else 0.0
    total_current_input = float(schedule_df["当期进项增值税合计(元)"].sum()) if n_rows else 0.0
    total_vat_paid = float(schedule_df["实缴增值税(元)"].sum()) if n_rows else 0.0
    total_surcharge = float(schedule_df["附加税费(元)"].sum()) if n_rows else 0.0
    total_refund = float(schedule_df["期末留抵退税(元)"].sum()) if n_rows else 0.0
    ending_credit = float(schedule_df["期末留抵税额(元)"].iloc[-1]) if n_rows else equip_input_vat
    total_dep = float(schedule_df["折旧额(元)"].sum()) if n_rows else 0.0
    final_book = float(schedule_df["期末账面净值(元)"].iloc[-1]) if n_rows else capex_dep
    total_tax_u = float(schedule_df["全投资所得税(元)"].sum()) if n_rows else 0.0
    total_tax_l = float(schedule_df["股东口径所得税(元)"].sum()) if n_rows else 0.0

    # 全周期会计大恒等式（伸缩相消后设备期初留抵与含税CAPEX中的设备进项严格相抵）
    # 不含税息税折旧摊销前利润减附加：EBIT + 折旧 = (不含税收入 - 不含税成本 - 附加税费)
    lhs_u_sum = float(sum(cfs_u))
    margin_ex_before_surcharge_total = float(
        (schedule_df["全投资不含税EBIT(元)"] + schedule_df["折旧额(元)"]).sum()
    )
    total_residual_sum = float(ydf["residual_value_yuan"].sum())
    rhs_u_sum = (
        -capex_dep
        + margin_ex_before_surcharge_total
        - total_tax_u
        + total_residual_sum
        - ending_credit
    )
    identity_signed_residual = lhs_u_sum - rhs_u_sum

    lhs_eq_sum = float(sum(cfs_eq))
    # 资本金现金流桥：ΣCF_eq = ΣCF_U − 利息总额 + (贷款本金 − 偿还本金合计)
    equity_bridge_signed = lhs_eq_sum - (
        lhs_u_sum + (total_tax_u - total_tax_l) - total_interest + (loan_principal - total_principal_repay)
    )
    u_irr = irr(cfs_u, times)
    u_npv = npv(disc_rate, cfs_u, times)
    e_irr = irr(cfs_eq, times)
    e_npv = npv(eq_disc_rate, cfs_eq, times)

    dscr_vals = [
        float(vv) for vv in schedule_df["偿债备付率DSCR"].tolist() if vv is not None and np.isfinite(vv)
    ] if n_rows else []

    metrics: dict[str, float | int | None] = {
        "vat_enabled": int(v.vat_enabled),
        "grace_period_years": g,
        "loan_term_years": n_term,
        "amortization_years_after_grace": n_amort,
        "refund_ending_credit": int(refund_ending_credit),
        "capex_inclusive_yuan": capex_incl,
        "capex_ex_vat_yuan": capex_dep,
        "equipment_input_vat_yuan": equip_input_vat,
        "loan_principal_yuan": loan_principal,
        "equity_initial_yuan": equity_initial,
        "total_principal_repay_yuan": total_principal_repay,
        "total_interest_yuan": total_interest,
        "ending_loan_balance_yuan": float(schedule_df["期末贷款余额(元)"].iloc[-1]) if n_rows else loan_principal,
        "total_output_vat_yuan": total_output_vat,
        "total_current_input_vat_yuan": total_current_input,
        "total_vat_paid_yuan": total_vat_paid,
        "total_surcharge_yuan": total_surcharge,
        "ending_vat_credit_pool_yuan": ending_credit,
        "total_credit_refund_yuan": total_refund,
        "total_depreciation_yuan": total_dep,
        "final_book_value_yuan": final_book,
        "total_income_tax_unlevered_yuan": total_tax_u,
        "total_income_tax_levered_yuan": total_tax_l,
        "unlevered_vat_irr": None if u_irr is None else float(u_irr),
        "unlevered_vat_npv_yuan": float(u_npv),
        "unlevered_vat_static_payback_years": payback_period(cfs_u, times, discount_rate=0.0),
        "unlevered_vat_discounted_payback_years": payback_period(cfs_u, times, discount_rate=disc_rate),
        "equity_vat_irr": None if e_irr is None else float(e_irr),
        "equity_vat_npv_yuan": float(e_npv),
        "equity_vat_static_payback_years": payback_period(cfs_eq, times, discount_rate=0.0),
        "equity_vat_discounted_payback_years": payback_period(cfs_eq, times, discount_rate=eq_disc_rate),
        "min_dscr": min(dscr_vals) if dscr_vals else None,
        "avg_dscr": (sum(dscr_vals) / len(dscr_vals)) if dscr_vals else None,
        "dscr_below_1_2_years": sum(1 for x in dscr_vals if x < 1.2 - 1e-12),
        "vat_cash_to_accrual_max_annual_residual_yuan": max_year_accrual_err,
        "vat_lifetime_identity_residual_yuan": float(identity_signed_residual),
        "equity_cash_bridge_residual_yuan": float(equity_bridge_signed),
    }

    assumptions = [
        "本模块采用增值税一般纳税人总额法发票结算口径：项目公司确认含税结算总收入并计销项税，充电购电、辅助用电与（可配置）运维取得专票计进项税。",
        "设备采购进项税在 t=0 不作为当期费用扣除，而形成留抵税款债权池，在后续运行年通过抵减销项税（少缴增值税）逐步变现收回；折旧按不含税设备原值计提。",
        f"电力增值税率 {v.power_vat_rate:.1%}、设备增值税率 {v.equipment_vat_rate:.1%}、运维服务增值税率 {v.om_vat_rate:.1%}（运维是否含税报价：{v.om_cost_is_vat_inclusive}）；"
        f"城建及教育附加合计按实缴增值税的 {v.surcharge_rate_on_vat_paid:.1%} 计征，并允许在企业所得税税前扣除。",
        f"贷款宽限期 {g} 年内只付息不还本，第 {g + 1} 年起在剩余 {n_amort} 年内按所选还款方式摊销剩余本金，到期或项目末年强制结清。贷款利息进项税依法不可抵扣，利息全额在企业所得税前扣除。",
        "期末残值现金沿用主引擎 ``capex_total × residual_value_rate`` 口径（未另计处置增值税简化影响），期末未用完留抵默认不假设政府退税、仅作为未变现留抵债权列示（也可开启 refund_ending_credit 模拟期末结清退还）。",
    ]
    if not v.vat_enabled:
        assumptions.append("当前 vat_enabled=False：未计增值税及附加税费，不含税收入成本等于含税值、折旧基数等于含税 CAPEX；当 grace_period_years=0 时结果与原生 compute_financing_report 完全一致。")

    return VATTaxReport(
        financing_params=p,
        vat_params=v,
        grace_period_years=g,
        refund_ending_credit=refund_ending_credit,
        metrics=metrics,
        schedule_df=schedule_df,
        assumptions=assumptions,
    )


def compare_vat_and_grace_scenarios(
    result: ProjectResult,
    scenarios: Sequence[tuple[str, bool, int]] | None = None,
    *,
    financing_params: FinancingParams | None = None,
) -> pd.DataFrame:
    """横向对比不同 VAT 开关与贷款宽限期组合下的融资税务指标（返回中文对比表）。

    Args:
        result: 已完成测算的 ``ProjectResult``。
        scenarios: 情景元组列表 ``(情景名称, vat_enabled, grace_period_years)``；默认 4 组典型组合。
        financing_params: 融资税务参数（默认 ``FinancingParams()``）。
    """
    fp = financing_params or FinancingParams()
    suite = list(scenarios) if scenarios is not None else [
        ("原口径基准(无VAT/无宽限期)", False, 0),
        ("VAT留抵抵扣(无宽限期)", True, 0),
        ("VAT留抵抵扣+1年宽限期", True, 1),
        ("VAT留抵抵扣+2年宽限期", True, 2),
    ]
    rows: list[dict[str, object]] = []
    for label, vat_on, g in suite:
        rep = compute_vat_tax_report(
            result, fp, VATTaxParams(vat_enabled=vat_on), grace_period_years=g
        )
        m = rep.metrics
        u_irr = m["unlevered_vat_irr"]
        e_irr = m["equity_vat_irr"]
        rows.append(
            {
                "测算情景": label,
                "全投资税后IRR": None if u_irr is None else float(u_irr),
                "资本金IRR": None if e_irr is None else float(e_irr),
                "资本金NPV(万元)": float(m["equity_vat_npv_yuan"]) / 1e4,
                "设备期初留抵(万元)": float(m["equipment_input_vat_yuan"]) / 1e4,
                "全周期实缴VAT(万元)": float(m["total_vat_paid_yuan"]) / 1e4,
                "附加税费(万元)": float(m["total_surcharge_yuan"]) / 1e4,
                "利息总额(万元)": float(m["total_interest_yuan"]) / 1e4,
                "最小DSCR": m["min_dscr"],
                "会计勾稽残差(元)": float(m["vat_lifetime_identity_residual_yuan"]),
            }
        )
    df = pd.DataFrame(rows)

    # 严格交叉校验：原口径基准情景必须与原生 compute_financing_report 完全一致
    base_native = compute_financing_report(result, fp)
    if base_native.metrics["equity_irr"] is not None and df.loc[0, "资本金IRR"] is not None:
        if abs(float(base_native.metrics["equity_irr"]) - float(df.loc[0, "资本金IRR"])) > 1e-10:
            raise RuntimeError("VAT 模块关闭增值税且宽限期为 0 时未与原融资引擎对齐")
    return df
