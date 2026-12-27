"""储能项目 DSCR 偿债塑形与最大可贷额度反推模块（v0.5.0）。

解决的行业问题
--------------
银行给储能项目放贷时，核心风控指标不是静态 IRR，而是**偿债备付率** ``DSCR_t = CFADS_t / DS_t``。
传统等额本息/等额本金每年本息支出 DS_t 固定（或递减），而储能运营期经营现金流 CFADS_t 受电池衰减、
电价退坡、运维通胀与所得税「三免三减半」优惠期退出影响，常常前高后低或先低后高，导致：
- 现金流弱的年份 DSCR 触碰银行红线（常见 1.2–1.3），即使全周期赚钱也会违约；
- 若按全周期最小 DSCR 一刀切压贷款比例，又低估了项目真实可承受的债务容量。

DSCR 偿债塑形（Debt Sculpting）让每年还本付息预算反向贴合偿债能力：
在非宽限、未还清的还本年度 ``t``，给定目标 DSCR ``target_dscr``，令计划本息预算
``DS_budget_t = CFADS_t / target_dscr``，当年计划还本额
``P_t = min(B_{t-1}, max(0, DS_budget_t - I_t))``，其中利息 ``I_t = r · B_{t-1}`` 只取决于期初本金 ``B_{t-1}``。

为什么可以单遍 O(T) 精确求解（无需迭代近似）
----------------------------------------------
在所得税与亏损结转模型中，**利息可税前扣除但还本不可税前扣除**。因此第 t 年股东所得税
``tax_l,t`` 只取决于：① 当年息税前利润 ``ebit_t``（由物理运营与折旧决定，与还款计划无关）；
② 当年利息 ``I_t = r·B_{t-1}``（只取决于期初余额）；③ 年初亏损结转池状态（只取决于第 1..t−1 年已确定的税额）。
三者均不依赖当年还本额 ``P_t``。所以按年份从 1 到 T 顺序推进：先算利息 → 调原生
``_LossCarryforwardPool.settle`` 精确结所得税并更新池 → 得 ``CFADS_t = cf_op,t - tax_l,t`` → 算当年还本
``P_t`` → 更新期末本金与账面折旧。整个过程**零不动点迭代、零近似误差**，与原生 ``compute_financing_report``
对任意给定还款序列的税务结果逐元一致（单元测试内置原生等额本息/等额本金全列对账断言）。

最大可贷额度 ``L_max`` 的定义（分还款机制给出严格现金流含义）
--------------------------------------------------------------
- **DSCR 塑形**：按目标 DSCR 预算 ``DS_budget_t = CFADS_t / target_dscr`` 还本且**不放超额气球款**时，
  在计划还本期末（``sculpt_end_year``，或合同期末/最后运行年）能把全部本金还清（期末余额 ≤ 1e-3 元），
  且宽限期满足利息保障倍数 ``ICR_t = CFADS_t / I_t ≥ grace_min_interest_cover``。
  此时每一个内点还本年的 ``DSCR_t`` 自动精确等于 ``target_dscr``（在贷款提前还完的年份由于 ``P_t ≤ 预算`` 只会更高），
  边界 ``L_max`` 对应「恰好在 ``sculpt_end_year`` 按目标 DSCR 还清的隐含现值本金」（含利息税盾内生反馈）。
- **等额本息 / 等额本金**：原生固定还款计划（含合同末年/退役末年强制结清）下，所有有本息支出年份的
  ``DSCR_t ≥ target_dscr``，即固定还款计划不能有任何一年跌破红线。
在贷款比例上限 ``ltv_cap_ratio`` 约束下（``0 < ltv_cap_ratio ≤ 0.9``），用 50 次二分求最大可贷本金。
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from .finance import irr, npv, payback_period
from .financing import (
    FinancingParams,
    _LossCarryforwardPool,
    compute_financing_report,
)
from .simulation import ProjectResult

METHOD_LABELS = {
    "equal_payment": "等额本息",
    "equal_principal": "等额本金",
    "sculpt": "DSCR 塑形",
}


@dataclass(frozen=True)
class SculptingParams:
    """DSCR 偿债塑形参数（独立数据类，不进入 SimulationConfig 或 FinancingParams）。"""

    target_dscr: float = 1.30
    grace_period_years: int = 0
    sculpt_end_year: int | None = None
    ltv_cap_ratio: float = 0.80
    grace_min_interest_cover: float = 1.05

    def __post_init__(self) -> None:
        if not np.isfinite(self.target_dscr) or self.target_dscr < 1.0:
            raise ValueError("target_dscr 必须为 ≥ 1.0 的有限数（如 1.3 表示目标偿债备付率 1.3）")
        if (
            isinstance(self.grace_period_years, bool)
            or int(self.grace_period_years) != self.grace_period_years
            or not (0 <= int(self.grace_period_years) <= 40)
        ):
            raise ValueError("grace_period_years 必须为 0–40 之间的整数")
        if self.sculpt_end_year is not None and (
            isinstance(self.sculpt_end_year, bool)
            or int(self.sculpt_end_year) != self.sculpt_end_year
            or int(self.sculpt_end_year) < 1
            or int(self.sculpt_end_year) > 50
        ):
            raise ValueError("sculpt_end_year 必须为 None 或 1–50 之间的整数")
        if not np.isfinite(self.ltv_cap_ratio) or not (0.0 < self.ltv_cap_ratio <= 0.9):
            raise ValueError("ltv_cap_ratio 须在 (0, 0.9] 内（银行抵押贷款率上限）")
        if not np.isfinite(self.grace_min_interest_cover) or self.grace_min_interest_cover < 1.0:
            raise ValueError("grace_min_interest_cover 必须为 ≥ 1.0 的有限数（宽限期利息保障倍数底线）")


@dataclass
class DebtSculptingResult:
    """DSCR 偿债塑形完整输出。"""

    params: FinancingParams
    sculpt_params: SculptingParams
    common_loan_principal_yuan: float
    summary: dict[str, Any]
    comparison_df: pd.DataFrame
    max_capacity_df: pd.DataFrame
    schedule_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def _effective_tax_rate(p: FinancingParams, seq: int) -> float:
    """与原生 financing.py L271–276 完全一致的当年适用所得税税率。"""
    if seq <= p.tax_free_years:
        return 0.0
    if seq <= p.tax_free_years + p.tax_half_years:
        return p.income_tax_rate * 0.5
    return p.income_tax_rate


def simulate_debt_schedule(
    result: ProjectResult,
    params: FinancingParams | None = None,
    sculpt_params: SculptingParams | None = None,
    *,
    loan_principal_yuan: float | None = None,
    method: str = "sculpt",
    force_payoff_at_end: bool = True,
) -> dict[str, Any]:
    """按指定还款方式与贷款本金逐元复算债务计划、所得税（含亏损池）、CFADS、DSCR 与资本金现金流。

    ``method='equal_payment'`` / ``'equal_principal'`` 时完全复刻原生 ``compute_financing_report``
    的无宽限期计划与末年/合同末年结清规则；``method='sculpt'`` 时应用宽限期 + DSCR 目标预算还本，
    并在 ``seq == sculpt_end_year`` 或最后一个运行年按 ``force_payoff_at_end`` 决定是否到期气球结清。

    Returns:
        字典，含 ``schedule_df``、与原生同键名的 ``metrics``（附加 DSCR 标准差等塑形专项指标）。
    """
    if method not in METHOD_LABELS:
        raise ValueError(f"method 须为 {tuple(METHOD_LABELS)} 之一，收到：{method}")
    p = params or FinancingParams()
    sp = sculpt_params or SculptingParams()
    f = result.config.financial
    ydf = result.yearly
    n_rows = len(ydf)
    capex = float(result.metrics["capex_total_yuan"])
    residual_rate = float(f.residual_value_rate)
    depreciable_base = capex * (1.0 - residual_rate)

    loan_principal = float(p.loan_ratio * capex if loan_principal_yuan is None else loan_principal_yuan)
    if not np.isfinite(loan_principal) or loan_principal < 0.0 or loan_principal > capex + 1e-6:
        raise ValueError(f"loan_principal_yuan 须在 [0, CAPEX={capex:.2f}] 内，收到：{loan_principal}")
    loan_principal = min(loan_principal, capex)
    equity_initial = capex - loan_principal
    r_loan = float(p.loan_annual_rate)
    n_term = int(p.loan_term_years)

    end_seq = (
        min(n_term, n_rows)
        if sp.sculpt_end_year is None
        else min(int(sp.sculpt_end_year), n_rows)
    )
    grace_years = int(sp.grace_period_years)

    if method == "equal_payment" and loan_principal > 0:
        annual_payment_const = (
            loan_principal * r_loan / (1.0 - (1.0 + r_loan) ** (-n_term))
            if r_loan > 0
            else loan_principal / n_term
        )
    else:
        annual_payment_const = loan_principal / n_term if loan_principal > 0 else 0.0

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
    last_debt_seq = 0

    for i, row in ydf.iterrows():
        seq = i + 1  # 第几个实际运行年（1-based）
        frac = float(row["operating_fraction"])
        owner_rev = float(row["owner_arbitrage_yuan"])
        aux = float(row["aux_cost_yuan"])
        om = float(row["om_cost_yuan"])
        residual = float(row["residual_value_yuan"])
        t_year = float(row["time_years"])
        times.append(t_year)

        # 税前经营现金流与原生 net_cash_flow_yuan 扣除残值后完全一致
        cf_op = owner_rev - aux - om

        b_start = max(0.0, balance)
        if b_start <= 1e-9:
            b_start = 0.0
            interest = 0.0
        else:
            interest = b_start * r_loan

        # 折旧与账面价值（与原生 financing.py L263–268 完全一致）
        if seq < n_rows:
            dep = min(base_annual_dep * frac, max(0.0, depreciable_base - cum_dep)) if seq <= int(p.depreciation_years) else 0.0
        else:
            dep = max(0.0, depreciable_base - cum_dep)
        cum_dep += dep
        book_value_end = max(0.0, capex - cum_dep)
        eff_rate = _effective_tax_rate(p, seq)
        ebit = cf_op - dep

        # 关键：tax_l 只取决于 ebit - interest 与年初池状态，与当年还本 P_t 无关，因此可直接精确结一次税
        tax_u, loss_u, exp_u, pool_u_end = pool_unlevered.settle(ebit, seq, eff_rate)
        taxable_l = ebit - interest
        tax_l, loss_l, exp_l, pool_l_end = pool_levered.settle(taxable_l, seq, eff_rate)
        cfads = cf_op - tax_l

        balloon = 0.0
        if b_start <= 1e-9:
            principal_pay = 0.0
        elif method == "equal_payment":
            if seq == n_rows or seq >= n_term:
                principal_pay = b_start
            else:
                principal_pay = min(max(0.0, annual_payment_const - interest), b_start)
        elif method == "equal_principal":
            if seq == n_rows or seq >= n_term:
                principal_pay = b_start
            else:
                principal_pay = min(loan_principal / n_term, b_start)
        else:
            if seq <= grace_years:
                principal_pay = 0.0
            else:
                ds_budget = cfads / sp.target_dscr
                budget_principal = min(b_start, max(0.0, ds_budget - interest))
                principal_pay = budget_principal
                if (seq == end_seq or seq == n_rows) and force_payoff_at_end:
                    principal_pay = b_start
                    balloon = max(0.0, principal_pay - budget_principal)
        b_end = max(0.0, b_start - principal_pay)

        ds = principal_pay + interest
        if b_start > 1e-9:
            last_debt_seq = seq
        cf_u_year = cf_op - tax_u + residual
        cf_eq_year = cf_op - tax_l - ds + residual
        cfs_unlevered.append(cf_u_year)
        cfs_equity.append(cf_eq_year)
        dscr = (cfads / ds) if ds > 1e-6 else None
        icr = (cfads / interest) if interest > 1e-6 else None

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
                "本息合计(元)": ds,
                "其中气球款本金(元)": balloon,
                "期末贷款余额(元)": b_end,
                "折旧额(元)": dep,
                "期末账面净值(元)": book_value_end,
                "全投资应税所得EBIT(元)": ebit,
                "全投资弥补亏损(元)": loss_u,
                "全投资企业所得税(元)": tax_u,
                "股东应税所得(息税后)(元)": taxable_l,
                "股东弥补亏损(元)": loss_l,
                "股东口径所得税(元)": tax_l,
                "当年执行所得税率": eff_rate,
                "期末未弥补亏损池(元)": pool_l_end,
                "全投资税后现金流(元)": cf_u_year,
                "资本金现金流(元)": cf_eq_year,
                "可偿债现金流CFADS(元)": cfads,
                "偿债备付率DSCR": dscr,
                "利息保障倍数ICR": icr,
            }
        )
        balance = b_end

    schedule_df = pd.DataFrame(records)
    total_principal_repay = float(schedule_df["偿还本金(元)"].sum()) if n_rows else 0.0
    total_interest = float(schedule_df["支付利息(元)"].sum()) if n_rows else 0.0
    total_tax_u = float(schedule_df["全投资企业所得税(元)"].sum()) if n_rows else 0.0
    total_tax_l = float(schedule_df["股东口径所得税(元)"].sum()) if n_rows else 0.0

    lifetime_equity_cf_sum = float(sum(cfs_equity))
    pretax_net_profit_total = float(result.metrics["net_profit_total_yuan"])
    bridge_residual = lifetime_equity_cf_sum - (pretax_net_profit_total - total_interest - total_tax_l)

    # DSCR 统计口径（与原生一致：剔除已还清贷款、本息为 0 的年份）
    dscr_series = np.array(
        [float(v) for v in schedule_df["偿债备付率DSCR"].tolist() if v is not None and np.isfinite(v)],
        dtype=float,
    )
    min_dscr = float(np.min(dscr_series)) if len(dscr_series) else None
    avg_dscr = float(np.mean(dscr_series)) if len(dscr_series) else None
    std_dscr = float(np.std(dscr_series, ddof=0)) if len(dscr_series) else None
    cv_dscr = (std_dscr / avg_dscr) if (std_dscr is not None and avg_dscr and avg_dscr > 0) else None

    # 按宽限期/还本期拆分的约束达标核验（用于 L_max 二分判定）
    icr_amort_mask = np.ones(len(schedule_df), dtype=bool)
    if method == "sculpt" and grace_years > 0 and len(schedule_df):
        seq_arr = np.arange(1, len(schedule_df) + 1)
        icr_amort_mask = seq_arr > grace_years
        grace_icr_vals = [
            float(v)
            for v, in_grace, ds in zip(
                schedule_df["利息保障倍数ICR"].tolist(),
                ~icr_amort_mask,
                schedule_df["本息合计(元)"].tolist(),
                strict=True,
            )
            if in_grace and ds > 1e-6 and v is not None
        ]
        min_grace_icr = min(grace_icr_vals) if grace_icr_vals else None
    else:
        min_grace_icr = None

    amort_dscr_vals = [
        float(v)
        for v, keep in zip(schedule_df["偿债备付率DSCR"].tolist(), icr_amort_mask, strict=True)
        if keep and v is not None and np.isfinite(v)
    ]
    min_amort_dscr = min(amort_dscr_vals) if amort_dscr_vals else None

    u_irr = irr(cfs_unlevered, times)
    e_irr = irr(cfs_equity, times)
    metrics: dict[str, float | int | None] = {
        "capex_total_yuan": capex,
        "loan_principal_yuan": loan_principal,
        "equity_initial_yuan": equity_initial,
        "total_principal_repay_yuan": total_principal_repay,
        "principal_repay_diff_yuan": total_principal_repay - loan_principal,
        "total_interest_yuan": total_interest,
        "total_income_tax_unlevered_yuan": total_tax_u,
        "total_income_tax_levered_yuan": total_tax_l,
        "unlevered_after_tax_irr": u_irr,
        "unlevered_after_tax_npv_yuan": float(npv(disc_rate, cfs_unlevered, times)),
        "equity_irr": e_irr,
        "equity_npv_yuan": float(npv(eq_disc_rate, cfs_equity, times)),
        "equity_static_payback_years": payback_period(cfs_equity, times, 0.0),
        "equity_discount_rate_used": eq_disc_rate,
        "min_dscr": min_dscr,
        "avg_dscr": avg_dscr,
        "std_dscr": std_dscr,
        "cv_dscr": cv_dscr,
        "min_amort_dscr": min_amort_dscr,
        "min_grace_icr": min_grace_icr,
        "dscr_below_target_years": int(np.sum(dscr_series < sp.target_dscr - 1e-6)) if len(dscr_series) else 0,
        "dscr_below_1_years": int(np.sum(dscr_series < 1.0 - 1e-12)) if len(dscr_series) else 0,
        "dscr_below_1_2_years": int(np.sum(dscr_series < 1.2 - 1e-12)) if len(dscr_series) else 0,
        "balloon_total_yuan": float(schedule_df["其中气球款本金(元)"].sum()) if n_rows else 0.0,
        "lifetime_equity_net_profit_yuan": lifetime_equity_cf_sum,
        "equity_profit_bridge_residual_yuan": float(bridge_residual),
        "ending_loan_balance_yuan": float(balance),
        "last_debt_service_seq": int(last_debt_seq),
        "max_annual_debt_service_yuan": float(schedule_df["本息合计(元)"].max()) if n_rows else 0.0,
    }
    return {"schedule_df": schedule_df, "metrics": metrics}


def _meets_coverage(
    m: dict[str, float | int | None],
    sp: SculptingParams,
    *,
    method: str = "sculpt",
    n_rows: int | None = None,
) -> bool:
    """授信可行域判定（用于 L_max 二分，针对各还款方式自身的现金流结构定义）：

    - ``sculpt``：按目标 DSCR 预算还本且**不允许超额气球款**（``force_payoff_at_end=False``）时，
      在 ``sculpt_end_year``（或最后运行年）末能把本金全部还清（期末余额 ≤ 1e-3 元），同时宽限期 ICR 达标。
      此时所有内点还本年的 DSCR 自动精确等于 ``target_dscr``。
    - ``equal_payment`` / ``equal_principal``：原生固定还本计划（含合同末年/退役年强制结清）下，
      所有有本息支出的年份均满足 ``DSCR ≥ target_dscr``。
    """
    min_grace_icr = m["min_grace_icr"]
    if min_grace_icr is not None and float(min_grace_icr) < sp.grace_min_interest_cover - 1e-6:
        return False
    if method == "sculpt":
        # simulate_debt_schedule 以 force_payoff_at_end=False 调用时，ending_loan_balance_yuan 即模拟期末余额；
        # 若 sculpt_end_year 小于总运行年，需看 sculpt_end_year 对应的期末余额而非项目全周期末余额
        bal_end_sculpt = m.get("balance_at_sculpt_end_yuan", m["ending_loan_balance_yuan"])
        return float(bal_end_sculpt) <= 1e-3
    _ = n_rows
    min_dscr = m["min_dscr"]
    return min_dscr is None or float(min_dscr) >= sp.target_dscr - 1e-6


def solve_max_loan_principal(
    result: ProjectResult,
    params: FinancingParams | None = None,
    sculpt_params: SculptingParams | None = None,
    *,
    method: str = "sculpt",
    n_bisect: int = 50,
) -> float:
    """二分反推给定还款方式在各自目标 DSCR/ICR 约束下、且不超过 LTV 上限的最大贷款本金（元）。"""
    p = params or FinancingParams()
    sp = sculpt_params or SculptingParams()
    capex = float(result.metrics["capex_total_yuan"])
    hi = capex * float(sp.ltv_cap_ratio)
    n_rows = len(result.yearly)

    def feasible(loan: float) -> bool:
        out = simulate_debt_schedule(
            result,
            p,
            sp,
            loan_principal_yuan=loan,
            method=method,
            force_payoff_at_end=(method != "sculpt"),
        )
        m = out["metrics"]
        if method == "sculpt":
            end_seq = min(int(sp.sculpt_end_year), n_rows) if sp.sculpt_end_year is not None else min(int(p.loan_term_years), n_rows)
            m["balance_at_sculpt_end_yuan"] = float(out["schedule_df"]["期末贷款余额(元)"].iloc[end_seq - 1])
        return _meets_coverage(m, sp, method=method, n_rows=n_rows)

    if hi <= 0.0 or not feasible(hi):
        if not feasible(0.0):
            raise RuntimeError("零贷款边界仍不可行，请检查项目现金流输入")
        lo = 0.0
        for _ in range(max(1, int(n_bisect))):
            mid = 0.5 * (lo + hi)
            if feasible(mid):
                lo = mid
            else:
                hi = mid
        return float(lo)
    # 上界本身即满足约束：说明 L_max 被 LTV 抵押率上限（而非 DSCR 现金流）卡住
    return float(hi)


def run_debt_sculpting_analysis(
    result: ProjectResult,
    *,
    params: FinancingParams | None = None,
    sculpt_params: SculptingParams | None = None,
    comparison_loan_ratio: float | None = None,
) -> DebtSculptingResult:
    """运行完整的 DSCR 偿债塑形与最大可贷额度对比分析。

    输出两张互补视角的核心表（说明「不同本金规模下直接对比 DSCR 的口径差异」）：
    1. **同本金公平对比表**（``comparison_df``）：三种还款方式都放在同一贷款本金 ``L_common`` 下比较，
       ``L_common`` 默认取 ``min(ltv_cap_ratio·CAPEX, 原生贷款比例·CAPEX)``，可用 ``comparison_loan_ratio`` 指定；
    2. **各自最大可贷能力表**（``max_capacity_df``）：在各自满足 ``target_dscr`` 与宽限期 ICR 约束下，
       分别二分求出等额本息、等额本金、DSCR 塑形的最大可贷本金 ``L_max`` 及对应资本金 IRR/NPV。

    Args:
        result: 主模型 ``simulate_project`` 输出。
        params: 原生融资税务参数（提供利率、税率优惠、折旧年限、亏损结转年限、资本金折现率等）。
        sculpt_params: 塑形目标参数。
        comparison_loan_ratio: 同本金对比时指定的贷款占 CAPEX 比例；默认取 min(LTV 上限, 原生 loan_ratio)。
    """
    p = params or FinancingParams()
    sp = sculpt_params or SculptingParams()
    capex = float(result.metrics["capex_total_yuan"])

    # 原生方法校验：loan_ratio 字段只用于默认同本金参考，不限制二分求得的 L_0（simulate_debt_schedule 单独传本金）
    l_common = (
        float(min(sp.ltv_cap_ratio, p.loan_ratio) * capex)
        if comparison_loan_ratio is None
        else float(comparison_loan_ratio * capex)
    )
    l_common = min(max(0.0, l_common), capex)

    end_seq_default = (
        min(int(sp.sculpt_end_year), len(result.yearly))
        if sp.sculpt_end_year is not None
        else min(int(p.loan_term_years), len(result.yearly))
    )
    comp_rows: list[dict[str, Any]] = []
    schedules: dict[str, pd.DataFrame] = {}
    native_checks: dict[str, float] = {}

    for method in ("equal_payment", "equal_principal", "sculpt"):
        out = simulate_debt_schedule(
            result, p, sp, loan_principal_yuan=l_common, method=method, force_payoff_at_end=True
        )
        m = out["metrics"]
        schedules[method] = out["schedule_df"]
        row: dict[str, Any] = {
            "还款方式": METHOD_LABELS[method],
            "合同/目标还本期限(年)": int(end_seq_default if method == "sculpt" else p.loan_term_years),
            "贷款本金(元)": m["loan_principal_yuan"],
            "初始资本金(元)": m["equity_initial_yuan"],
            "最小DSCR": m["min_dscr"],
            "还本期最小DSCR": m["min_amort_dscr"],
            "平均DSCR": m["avg_dscr"],
            "DSCR标准差": m["std_dscr"],
            "DSCR变异系数": m["cv_dscr"],
            "宽限期最小ICR": m["min_grace_icr"],
            f"DSCR<{sp.target_dscr:.2f}年数": m["dscr_below_target_years"],
            "气球款本金合计(元)": m["balloon_total_yuan"],
            "利息总额(元)": m["total_interest_yuan"],
            "股东所得税总额(元)": m["total_income_tax_levered_yuan"],
            "最后付息还本年序": m["last_debt_service_seq"],
            "资本金IRR": m["equity_irr"],
            "资本金NPV(元)": m["equity_npv_yuan"],
            "资本金静态回收期(年)": m["equity_static_payback_years"],
            "利润桥残差(元)": m["equity_profit_bridge_residual_yuan"],
        }
        comp_rows.append(row)

        # 原生交叉核验：无宽限且合同期末年一致时，原生 FinancingReport 的指标应与我们的复算逐元一致
        if method in ("equal_payment", "equal_principal") and int(sp.grace_period_years) == 0:
            native_p = replace(p, loan_ratio=(l_common / capex if capex > 0 else 0.0), repayment_method=method)
            native_rep = compute_financing_report(result, native_p)
            eq_irr_n = native_rep.metrics["equity_irr"]
            e_irr_self = m["equity_irr"]
            diff_irr = (
                abs(float(eq_irr_n) - float(e_irr_self))
                if (eq_irr_n is not None and e_irr_self is not None)
                else 0.0
            )
            diff_int = abs(float(native_rep.metrics["total_interest_yuan"]) - float(m["total_interest_yuan"]))
            native_checks[f"{method}_equity_irr_diff"] = diff_irr
            native_checks[f"{method}_interest_diff_yuan"] = diff_int

    comp_df = pd.DataFrame(comp_rows)

    # 各自最大可贷额度（满足统一覆盖约束 + LTV 上限）
    cap_rows: list[dict[str, Any]] = []
    max_loans: dict[str, float] = {}
    for method in ("equal_payment", "equal_principal", "sculpt"):
        l_max = solve_max_loan_principal(result, p, sp, method=method)
        max_loans[method] = l_max
        out_m = simulate_debt_schedule(
            result, p, sp, loan_principal_yuan=l_max, method=method, force_payoff_at_end=True
        )["metrics"]
        # 约束瓶颈识别：把 LTV 上限放宽到 0.90 后再求一次 L_max；若 L_max 随之上升说明原结果卡在 LTV 上限
        l_max_at_90 = solve_max_loan_principal(
            result, p, replace(sp, ltv_cap_ratio=0.9), method=method
        )
        if l_max >= sp.ltv_cap_ratio * capex - max(1.0, 1e-6 * capex):
            bound_reason = "已达 LTV 上限"
        elif l_max_at_90 > l_max + max(1.0, 1e-5 * capex):
            bound_reason = "已达 LTV 上限"
        else:
            bound_reason = "受 DSCR/ICR 覆盖约束"

        cap_rows.append(
            {
                "还款方式": METHOD_LABELS[method],
                "合同/目标还本期限(年)": int(end_seq_default if method == "sculpt" else p.loan_term_years),
                "最大可贷本金(元)": l_max,
                "最大可贷比例(占CAPEX)": l_max / capex if capex > 0 else 0.0,
                "对应初始资本金(元)": capex - l_max,
                "约束瓶颈": bound_reason,
                "对应最小DSCR": out_m["min_dscr"],
                "对应DSCR标准差": out_m["std_dscr"],
                "对应利息总额(元)": out_m["total_interest_yuan"],
                "对应资本金IRR": out_m["equity_irr"],
                "对应资本金NPV(元)": out_m["equity_npv_yuan"],
                "相对等额本息可贷增量(元)": 0.0,
            }
        )
    # 修正「相对等额本息增量」在循环顺序下的引用（统一在循环后填）
    l_max_ep = max_loans["equal_payment"]
    for r in cap_rows:
        r["相对等额本息可贷增量(元)"] = float(r["最大可贷本金(元)"]) - l_max_ep
    cap_df = pd.DataFrame(cap_rows)

    # 合并三种方案逐年计划用于绘图与对账
    merged_sched: pd.DataFrame | None = None
    for method, df_m in schedules.items():
        label = METHOD_LABELS[method]
        sub = df_m[
            [
                "运行年",
                "期初贷款余额(元)",
                "偿还本金(元)",
                "支付利息(元)",
                "本息合计(元)",
                "可偿债现金流CFADS(元)",
                "偿债备付率DSCR",
                "利息保障倍数ICR",
                "资本金现金流(元)",
            ]
        ].copy()
        sub.insert(0, "还款方式", label)
        merged_sched = sub if merged_sched is None else pd.concat([merged_sched, sub], ignore_index=True)
    assert merged_sched is not None

    r_sculpt_common = comp_df.loc[comp_df["还款方式"] == "DSCR 塑形"].iloc[0]
    r_ep_common = comp_df.loc[comp_df["还款方式"] == "等额本息"].iloc[0]
    l_sculpt_max = max_loans["sculpt"]
    l_ep_max = max_loans["equal_payment"]
    l_std_max_best = max(max_loans["equal_payment"], max_loans["equal_principal"])

    summary: dict[str, Any] = {
        "target_dscr": float(sp.target_dscr),
        "grace_period_years": int(sp.grace_period_years),
        "sculpt_end_seq": int(min(sp.sculpt_end_year, len(result.yearly)) if sp.sculpt_end_year is not None else min(p.loan_term_years, len(result.yearly))),
        "ltv_cap_ratio": float(sp.ltv_cap_ratio),
        "ltv_cap_loan_yuan": float(sp.ltv_cap_ratio * capex),
        "common_loan_principal_yuan": float(l_common),
        "common_min_dscr_equal_payment": r_ep_common["最小DSCR"],
        "common_min_dscr_sculpt": r_sculpt_common["最小DSCR"],
        "common_dscr_std_equal_payment": r_ep_common["DSCR标准差"],
        "common_dscr_std_sculpt": r_sculpt_common["DSCR标准差"],
        "common_equity_irr_equal_payment": r_ep_common["资本金IRR"],
        "common_equity_irr_sculpt": r_sculpt_common["资本金IRR"],
        "common_equity_npv_sculpt_minus_ep_yuan": float(r_sculpt_common["资本金NPV(元)"] - r_ep_common["资本金NPV(元)"]),
        "common_interest_saved_sculpt_vs_ep_yuan": float(r_ep_common["利息总额(元)"] - r_sculpt_common["利息总额(元)"]),
        "common_last_ds_seq_ep": int(r_ep_common["最后付息还本年序"]),
        "common_last_ds_seq_sculpt": int(r_sculpt_common["最后付息还本年序"]),
        "common_payoff_years_shortened_vs_ep": int(r_ep_common["最后付息还本年序"] - r_sculpt_common["最后付息还本年序"]),
        "max_loan_equal_payment_yuan": float(l_ep_max),
        "max_loan_equal_principal_yuan": float(max_loans["equal_principal"]),
        "max_loan_sculpt_yuan": float(l_sculpt_max),
        "max_loan_gain_vs_best_standard_yuan": float(l_sculpt_max - l_std_max_best),
        "max_loan_gain_vs_equal_payment_yuan": float(l_sculpt_max - l_ep_max),
        "max_loan_ratio_sculpt": float(l_sculpt_max / capex if capex > 0 else 0.0),
        "native_parity_max_diff": float(max(native_checks.values())) if native_checks else 0.0,
        **{f"parity_{k}": float(v) for k, v in native_checks.items()},
    }

    assumptions = [
        "税务与折旧 100% 复用原生 financing.py 口径：直线折旧（末年补足残值）、三免三减半优惠税率、FIFO 亏损向后结转池；所得税按年扣除可抵税利息（还本不可抵税）。",
        "宽限期仅适用于 DSCR 塑形方案（原生 FinancingParams 无宽限期字段）：宽限期内不还本只付息，要求利息保障倍数 ICR=CFADS/利息 ≥ grace_min_interest_cover；原生等额本息/等额本金按原生规则无宽限期。",
        "最大可贷额度 L_max 口径：受 ltv_cap_ratio×CAPEX 上限约束；DSCR 塑形要求不依赖超额气球款、仅靠 CFADS/target_dscr 预算在 sculpt_end_year 前还清全部本金且宽限期 ICR ≥ 底线（边界处内点还本年 DSCR 恰等于 target_dscr）；等额本息/本金要求原生固定还款计划所有付息还本年 DSCR ≥ target_dscr。DSCR = (税前经营现金流 − 股东所得税)/本息合计，不含残值。",
        "同本金对比表将三种还款方式置于同一本金下比较 DSCR 形态与资本金收益，消除「因借钱少所以 DSCR 高」的混淆；最大可贷能力表则回答银行最多愿意借多少。",
        "与原生 financing.py 一致采用不含增值税（VAT）的简化税务口径，未单独计进项留抵；以上仅为项目融资结构测算参考，不构成银行授信承诺或税务意见。",
    ]

    return DebtSculptingResult(
        params=p,
        sculpt_params=sp,
        common_loan_principal_yuan=float(l_common),
        summary=summary,
        comparison_df=comp_df,
        max_capacity_df=cap_df,
        schedule_df=merged_sched,
        assumptions=assumptions,
    )
