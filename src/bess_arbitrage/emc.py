"""EMC（合同能源管理）双主体现金流拆分与合同模式比较模块（v0.4.0 新增）。

现实工商业储能并非都由用能企业自掏腰包投资：大量项目由第三方节能服务公司（投资方 / 项目公司）出资建设，
通过与用能业主签订 EMC 合同分享节能效益。本模块在电表真实账单层（复用 ``billing.compute_monthly_bill``）之上，
将“配储带来的账单毛节省蛋糕”在投资方与业主之间按合同规则拆分，并严格满足双方收益守恒。

1. 电表侧蛋糕定义（避免重复扣减充电电费）
------------------------------------------
记某运行年 ``y`` 的电表侧总账单节省（配储前电网账单 − 配储后电网账单，含电度电费与基本电费变化，并按该运行年
运行比例 ``frac`` 折算）为 ``S_bill,y``。业主直接对电网少交 ``S_bill,y`` 电费，然后按合同向投资方支付一笔
净合同结算款 ``P_y``。双方当年经营净收益（计残值前）分别为：

- 业主当年净收益：``OwnerNet_y = S_bill,y − P_y``；
- 投资方当年税前经营净现金流：``InvOpCF_y = P_y − Aux_y − OM_y``（投资方承担运维 OM 与辅助用电 Aux）。

因此 **严格守恒恒等式**（结构性恒成立，测试按 ``1e-6`` 元断言）：
``OwnerNet_y + InvOpCF_y = S_bill,y − Aux_y − OM_y``。

末年的期末残值归设备所有权人（投资方）所有。第 0 年投资方投入主模型设备总投资 ``CAPEX``；若业主为配合项目
额外自担改造投入 ``OwnerCapex_extra``（如厂区并网柜改造），业主第 0 年现金流为 ``−OwnerCapex_extra``。

2. 三种主流 EMC 合同模式
------------------------
设电度账单节省为 ``S_energy``、基本（需量/容量）电费节省为 ``S_basic``，分享基数为
``S_base = S_energy + (S_basic 若 share_demand_savings=True 否则 0)``：

- ``discount_price``（折扣电价/折扣节能型）：``P_y = discount_ratio × S_base_y``。
  例如 85 折即 ``discount_ratio=0.85``：纳入分享的节能收益中 85% 归投资方、15% 作为电价折扣优惠留给业主；
  若 ``share_demand_savings=False``，基本电费节省全部归业主独享（很多业主谈判时的核心诉求）。
- ``revenue_share``（节能效益固定分成型）：``P_y = investor_share_ratio × S_base_y``。
  例如 ``investor_share_ratio=0.90`` 即“90/10 分成”（投资方拿 90%，业主留 10%）。
- ``fixed_rent``（固定租金/保底租金型）：业主收取固定租金 ``Rent_y``（默认不随运行比例折算），账单毛节省
  扣除租金后的部分全部转付给投资方：``P_y = S_bill,y − Rent_y``，于是 ``OwnerNet_y = Rent_y``（业主旱涝保收），
  投资方承担全部电费收益波动（当收益不足以覆盖租金时 ``P_y`` 可为负，即投资方倒贴租金，模型如实反映）。

口径说明：EMC 合同参数本身即为双方收益分配规则，因此本模块使用电表侧未按 ``financial.revenue_share`` 折减的
真实账单毛节省 ``S_bill,y`` 作为分配蛋糕，结果不随 ``config.financial.revenue_share`` 变化（避免双重分成）。
若账单层存在附加计费规则与引擎需量简化项之间的桥接差，会通过 ``bridge_gap_total_yuan`` 显式披露对账差额。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from bess_arbitrage.billing import BillingParams, compute_monthly_bill
from bess_arbitrage.finance import irr, npv, payback_period
from bess_arbitrage.financing import FinancingParams, FinancingReport, compute_financing_report
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import ProjectResult, simulate_project

EMC_CONTRACT_MODES = ("discount_price", "revenue_share", "fixed_rent")

EMC_MODE_LABELS = {
    "discount_price": "折扣电价/折扣节能",
    "revenue_share": "节能效益分成",
    "fixed_rent": "固定租金保底",
}


@dataclass(frozen=True)
class EMCContractParams:
    """EMC 合同条款参数（投资方视角与业主视角共用）。"""

    contract_mode: str = "discount_price"
    discount_ratio: float = 0.85
    investor_share_ratio: float = 0.90
    annual_fixed_rent_yuan: float = 20_000.0
    rent_prorated_by_operating_fraction: bool = False
    share_demand_savings: bool = True
    owner_additional_capex_yuan: float = 0.0
    owner_discount_rate: float = 0.06
    billing_params: BillingParams | None = None

    def __post_init__(self) -> None:
        if self.contract_mode not in EMC_CONTRACT_MODES:
            raise ValueError(f"contract_mode 必须为 {EMC_CONTRACT_MODES} 之一，收到：{self.contract_mode!r}")
        for name, v in (
            ("discount_ratio", self.discount_ratio),
            ("investor_share_ratio", self.investor_share_ratio),
        ):
            if not np.isfinite(float(v)) or not (0.0 <= float(v) <= 1.0):
                raise ValueError(f"{name} 须在 [0, 1] 之间，收到：{v!r}")
        if not np.isfinite(float(self.annual_fixed_rent_yuan)) or float(self.annual_fixed_rent_yuan) < 0:
            raise ValueError(f"annual_fixed_rent_yuan 须为非负有限数，收到：{self.annual_fixed_rent_yuan!r}")
        if self.annual_fixed_rent_yuan > 1e8:
            raise ValueError("annual_fixed_rent_yuan 不能超过 1 亿元/年（请检查单位是否误填为元而非万元）")
        if not np.isfinite(float(self.owner_additional_capex_yuan)) or float(self.owner_additional_capex_yuan) < 0:
            raise ValueError("owner_additional_capex_yuan 须为非负有限数")
        if not np.isfinite(float(self.owner_discount_rate)) or not (0.0 <= float(self.owner_discount_rate) <= 0.5):
            raise ValueError(f"owner_discount_rate 须在 [0, 0.5] 之间，收到：{self.owner_discount_rate!r}")
        if self.billing_params is not None and not isinstance(self.billing_params, BillingParams):
            raise ValueError("billing_params 必须为 BillingParams 实例或 None")

    def short_label(self) -> str:
        """返回适合图表与对比表的简洁中文标签。"""
        if self.contract_mode == "discount_price":
            base = f"{self.discount_ratio * 100:g}折电价"
        elif self.contract_mode == "revenue_share":
            base = f"{self.investor_share_ratio:.0%}分成"
        else:
            base = f"租金{self.annual_fixed_rent_yuan / 1e4:g}万/年"
        if self.contract_mode != "fixed_rent":
            base += "(需量独享)" if not self.share_demand_savings else "(需量共享)"
        return base


@dataclass
class EMCAnalysisResult:
    """单一 EMC 合同下的双方逐年现金流与汇总指标。"""

    contract_params: EMCContractParams
    contract_label: str
    schedule_df: pd.DataFrame
    investor_metrics: dict[str, float | int | None]
    owner_metrics: dict[str, float | int | None]
    reconciliation: dict[str, float]
    assumptions: list[str] = field(default_factory=list)


def default_emc_contract_suite(demand_price: float = 42.0) -> tuple[EMCContractParams, ...]:
    """返回 4 组典型工商业 EMC 合同对比预设（演示参数，用于横向对比合同结构对双方收益的影响）。"""
    bp = BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=demand_price)
    return (
        EMCContractParams(contract_mode="discount_price", discount_ratio=0.85, share_demand_savings=False, billing_params=bp),
        EMCContractParams(contract_mode="discount_price", discount_ratio=0.85, share_demand_savings=True, billing_params=bp),
        EMCContractParams(contract_mode="revenue_share", investor_share_ratio=0.90, share_demand_savings=True, billing_params=bp),
        EMCContractParams(contract_mode="fixed_rent", annual_fixed_rent_yuan=30_000.0, billing_params=bp),
    )


def _compute_single_year_payment(
    p: EMCContractParams, s_bill: float, s_base: float
) -> tuple[float, float]:
    """返回 ``(业主应付合同净结算款 P_y, 业主当年实收固定租金)``。

    对前两种模式业主实收固定租金为 0；固定租金模式下 ``P_y = s_bill − rent``。
    """
    if p.contract_mode == "discount_price":
        return float(p.discount_ratio * s_base), 0.0
    if p.contract_mode == "revenue_share":
        return float(p.investor_share_ratio * s_base), 0.0
    return float(s_bill), 0.0  # fixed_rent 分支在调用处计算含折算租金后覆盖


def compute_emc_analysis(
    result: ProjectResult,
    params: EMCContractParams | None = None,
    *,
    auto_resimulate: bool = True,
) -> EMCAnalysisResult:
    """计算单一 EMC 合同下投资方与用能业主的逐年现金流、财务指标与守恒对账。

    Args:
        result: 已完成测算的 ``ProjectResult``，须开启负荷 ``load.enabled=True``（无企业负荷则不存在业主电费账单）。
        params: EMC 合同条款参数；默认 ``EMCContractParams()``。
        auto_resimulate: 若输入结果未保留逐时曲线（``keep_hourly=False``）且需要计算月度账单，是否自动按相同
            配置重跑一次保留逐时曲线的仿真（默认 True；确定性引擎保证数值与原结果一致）。

    Returns:
        ``EMCAnalysisResult``，包含逐年双方现金流表、投资方与业主各自指标、对账残差与口径假设。
    """
    p = params or EMCContractParams()
    cfg: SimulationConfig = result.config
    if not cfg.load.enabled:
        raise ValueError("EMC 合同测算要求开启企业负荷（load.enabled=True），否则不存在电网电费账单节省蛋糕")

    need_hourly = any(op.intervals is None for op in result.operations)
    work_result = result
    if need_hourly:
        if not auto_resimulate:
            raise ValueError("输入 ProjectResult 未保留逐时数据（keep_hourly=False），无法计算月度账单；请设 auto_resimulate=True")
        work_result = simulate_project(
            cfg, spread_multiplier=result.spread_multiplier, keep_hourly=True
        )

    bp = p.billing_params or BillingParams(demand_price_yuan_per_kw_month=cfg.financial.demand_charge_price_yuan_per_kw_month or None)
    capex = float(work_result.metrics["capex_total_yuan"])
    disc_rate = float(cfg.financial.discount_rate)
    n_rows = len(work_result.yearly)

    times = [0.0]
    cfs_owner = [-float(p.owner_additional_capex_yuan)]
    cfs_inv = [-capex]
    records: list[dict[str, float | int]] = []

    sum_s_bill = 0.0
    sum_engine_gross = 0.0
    max_conservation_abs_err = 0.0

    for _, row in work_result.yearly.iterrows():
        year_label = int(row["year_index"])
        frac = float(row["operating_fraction"])
        t_year = float(row["time_years"])
        bill = compute_monthly_bill(work_result, bp, year=year_label)

        # 业主在电网侧真实少交的账单（按运行比例折算到当年实际运行期）
        s_bill = float(bill.metrics["annual_bill_savings_yuan"]) * frac
        s_energy = float(bill.metrics["annual_energy_savings_yuan"]) * frac
        s_basic = float(bill.metrics["annual_basic_charge_savings_yuan"]) * frac

        if p.contract_mode == "fixed_rent":
            s_base = s_bill
            rent = float(p.annual_fixed_rent_yuan) * (frac if p.rent_prorated_by_operating_fraction else 1.0)
            payment = s_bill - rent
        else:
            rent = 0.0
            s_base = s_energy + (s_basic if p.share_demand_savings else 0.0)
            payment, _ = _compute_single_year_payment(p, s_bill, s_base)

        s_exclusive = s_bill - s_base
        owner_net = s_bill - payment  # 业主当年经营净收益（= 少交电费 − 付合同款）
        investor_income = payment  # 投资方当年合同结算收入
        om = float(row["om_cost_yuan"])
        aux = float(row["aux_cost_yuan"])
        residual = float(row["residual_value_yuan"])
        inv_op_cf = investor_income - aux - om
        inv_full_cf = inv_op_cf + residual

        times.append(t_year)
        cfs_owner.append(owner_net)
        cfs_inv.append(inv_full_cf)

        cons_err = abs((owner_net + inv_op_cf) - (s_bill - aux - om))
        max_conservation_abs_err = max(max_conservation_abs_err, cons_err)
        sum_s_bill += s_bill
        sum_engine_gross += float(row["total_gross_benefit_yuan"])

        records.append(
            {
                "运行年": year_label,
                "折现时点(年)": t_year,
                "运行比例": frac,
                "电表账单毛节省(元)": s_bill,
                "分享基数节省(元)": s_base,
                "业主独享节省(元)": s_exclusive,
                "业主应付合同结算款(元)": payment,
                "业主实收固定租金(元)": rent,
                "业主当年净收益(元)": owner_net,
                "业主侧当年现金流(元)": owner_net,
                "投资方合同结算收入(元)": investor_income,
                "辅助电费(元)": aux,
                "运维成本(元)": om,
                "期末残值(元)": residual,
                "投资方税前经营净现金流(元)": inv_op_cf,
                "投资方全投资税前现金流(元)": inv_full_cf,
                "双方经营净收益合计(元)": owner_net + inv_op_cf,
            }
        )

    schedule_df = pd.DataFrame(records)

    # 业主 IRR：若期初投入为 0 且现金流不全部为正/无变号，finance.irr 返回 None（无有限 IRR 意义）
    o_irr = irr(cfs_owner, times)
    o_npv = npv(float(p.owner_discount_rate), cfs_owner, times)
    o_spb = payback_period(cfs_owner, times, discount_rate=0.0)
    owner_initial = float(p.owner_additional_capex_yuan)
    owner_total_net = float(sum(cfs_owner))  # 含第 0 年 −owner_initial
    owner_irr_note = (
        "业主期初配套投入为 0，属于零初始投入净收益流，IRR 无经济定义（不存在资金占用），应看累计净收益与业主 NPV。"
        if owner_initial <= 1e-9
        else "业主 IRR 以业主额外配套投入为期初现金流计算。"
    )
    if owner_initial > 1e-9 and o_irr is None:
        owner_irr_note = "业主配套投入下现金流全周期未回正或无有效正根，IRR 返回 None。"

    owner_metrics: dict[str, float | int | None] = {
        "owner_additional_capex_yuan": owner_initial,
        "owner_year1_net_benefit_yuan": float(cfs_owner[1]) if len(cfs_owner) > 1 else 0.0,
        "owner_lifetime_net_benefit_yuan": owner_total_net,
        "owner_total_bill_savings_yuan": sum_s_bill,
        "owner_npv_yuan": float(o_npv),
        "owner_irr": None if o_irr is None else float(o_irr),
        "owner_static_payback_years": None if o_spb is None else float(o_spb),
        "owner_discount_rate": float(p.owner_discount_rate),
        "owner_irr_note": owner_irr_note,
    }

    inv_irr = irr(cfs_inv, times)
    inv_npv = npv(disc_rate, cfs_inv, times)
    inv_spb = payback_period(cfs_inv, times, discount_rate=0.0)
    inv_dpb = payback_period(cfs_inv, times, discount_rate=disc_rate)
    inv_lifetime_net = float(sum(cfs_inv))
    investor_metrics: dict[str, float | int | None] = {
        "investor_capex_yuan": capex,
        "investor_year1_income_yuan": float(schedule_df["投资方合同结算收入(元)"].iloc[0]) if n_rows else 0.0,
        "investor_year1_net_cash_flow_yuan": float(cfs_inv[1]) if len(cfs_inv) > 1 else 0.0,
        "investor_lifetime_net_profit_yuan": inv_lifetime_net,
        "investor_irr": None if inv_irr is None else float(inv_irr),
        "investor_npv_yuan": float(inv_npv),
        "investor_static_payback_years": None if inv_spb is None else float(inv_spb),
        "investor_discounted_payback_years": None if inv_dpb is None else float(inv_dpb),
        "investor_discount_rate": disc_rate,
    }

    # 双方全周期净收益（含各自期初投入）对账：应等于“账单节省累计 − 运维 − 辅助 + 残值 − 投资方CAPEX − 业主额外CAPEX”
    rhs_total = (
        sum_s_bill
        - float(work_result.yearly["aux_cost_yuan"].sum())
        - float(work_result.yearly["om_cost_yuan"].sum())
        + float(work_result.yearly["residual_value_yuan"].sum())
        - capex
        - owner_initial
    )
    lhs_total = owner_total_net + inv_lifetime_net
    total_cons_residual = lhs_total - rhs_total

    # 与主引擎税前净收益的桥接对账（业主在电表少交的账单 vs 引擎毛收益桥接差）
    bridge_gap_sum = sum_s_bill - sum_engine_gross
    engine_pretax_profit_at_full_share = (
        -capex
        + float((work_result.yearly["total_gross_benefit_yuan"] - work_result.yearly["aux_cost_yuan"] - work_result.yearly["om_cost_yuan"]).sum())
        + float(work_result.yearly["residual_value_yuan"].sum())
    )
    engine_to_both_bridge_residual = (lhs_total - engine_pretax_profit_at_full_share) - bridge_gap_sum

    reconciliation = {
        "owner_plus_investor_lifetime_net_yuan": lhs_total,
        "rhs_total_identity_yuan": rhs_total,
        "total_conservation_residual_yuan": total_cons_residual,
        "max_annual_conservation_abs_error_yuan": max_conservation_abs_err,
        "bill_savings_minus_engine_gross_yuan": bridge_gap_sum,
        "engine_pretax_net_profit_at_full_share_yuan": engine_pretax_profit_at_full_share,
        "bridge_reconciliation_residual_yuan": engine_to_both_bridge_residual,
    }

    assumptions = [
        f"合同模式：{EMC_MODE_LABELS[p.contract_mode]}（{p.short_label()}）；蛋糕基数为电表侧真实总账单节省（未按 config.financial.revenue_share 二次折减）。",
        "业主年净收益 = 业主少交电网电费 − 业主付投资方合同净结算款；投资方年税前经营净现金流 = 合同结算收入 − 辅助电费 − 运维成本。",
        "双方经营净收益相加严格等于『账单节省 − 辅助电费 − 运维』；期末残值归投资方（设备所有权人）；若业主有额外并网改造配套投入，在业主第 0 年单独扣减。",
        f"业主 NPV 采用业主折现率 {p.owner_discount_rate:.2%}，投资方 IRR/NPV 采用项目财务折现率 {disc_rate:.2%}；双方 IRR 折现时点与主引擎一致（含部分运行年精确时点）。",
    ]
    if abs(bridge_gap_sum) > 1e-4:
        assumptions.append(
            f"注意：本算例账单层精确基本电费（如合同需量/容量计费规则）与引擎简化需量项累计桥接差为 {bridge_gap_sum:,.2f} 元，"
            "已在 reconciliation 中显式列出，双方蛋糕采用对业主真实发生的电表账单节省。"
        )

    return EMCAnalysisResult(
        contract_params=p,
        contract_label=p.short_label(),
        schedule_df=schedule_df,
        investor_metrics=investor_metrics,
        owner_metrics=owner_metrics,
        reconciliation=reconciliation,
        assumptions=assumptions,
    )


def compute_emc_investor_financing(
    result: ProjectResult,
    emc_result: EMCAnalysisResult,
    financing_params: FinancingParams | None = None,
) -> FinancingReport:
    """把 EMC 投资方合同现金流映射进 ``ProjectResult`` 视图，复用原生融资税务引擎计算投资方杠杆指标。

    设备所有权与折旧归属投资方，故可折旧资产原值、贷款余额基数仍为主模型设备总投资 ``CAPEX``；
    投资方每年合同结算收入（税前）替换视图中的 ``owner_arbitrage_yuan``，使融资引擎的 ``cf_op = 收入 − 辅助 − 运维``
    精确等于投资方税前经营净现金流。返回原生 ``FinancingReport``（含资本金 IRR、利息、所得税与 DSCR）。
    """
    schedule = emc_result.schedule_df
    ydf = result.yearly.copy()
    if len(ydf) != len(schedule):
        raise ValueError("emc_result 与 result 的运行年数不一致，请使用同一仿真结果生成 EMC 分析")
    ydf["owner_arbitrage_yuan"] = schedule["投资方合同结算收入(元)"].to_numpy(dtype=float)
    ydf["net_cash_flow_yuan"] = schedule["投资方全投资税前现金流(元)"].to_numpy(dtype=float)

    m = dict(result.metrics)
    capex = float(m["capex_total_yuan"])
    m["net_profit_total_yuan"] = float(-capex + ydf["net_cash_flow_yuan"].sum())
    m["npv_yuan"] = float(emc_result.investor_metrics["investor_npv_yuan"])
    irr_val = emc_result.investor_metrics["investor_irr"]
    m["irr"] = irr_val

    view = replace(result, yearly=ydf, metrics=m)
    return compute_financing_report(view, financing_params or FinancingParams())


def compare_emc_contracts(
    result: ProjectResult,
    contracts: Sequence[EMCContractParams] | None = None,
) -> pd.DataFrame:
    """横向对比多组 EMC 合同下投资方与业主的财务表现及守恒残差（返回中文对比表）。"""
    suite = tuple(contracts) if contracts is not None else default_emc_contract_suite(
        demand_price=float(result.config.financial.demand_charge_price_yuan_per_kw_month or 42.0)
    )
    rows: list[dict[str, object]] = []
    for c in suite:
        emc = compute_emc_analysis(result, c)
        im, om, rc = emc.investor_metrics, emc.owner_metrics, emc.reconciliation
        inv_irr = im["investor_irr"]
        o_irr = om["owner_irr"]
        rows.append(
            {
                "合同模式": emc.contract_label,
                "业主首年净收益(万元)": float(om["owner_year1_net_benefit_yuan"]) / 1e4,
                "业主全周期净收益(万元)": float(om["owner_lifetime_net_benefit_yuan"]) / 1e4,
                "业主NPV(万元)": float(om["owner_npv_yuan"]) / 1e4,
                "业主IRR": None if o_irr is None else float(o_irr),
                "投资方首年合同收入(万元)": float(im["investor_year1_income_yuan"]) / 1e4,
                "投资方税前IRR": None if inv_irr is None else float(inv_irr),
                "投资方NPV(万元)": float(im["investor_npv_yuan"]) / 1e4,
                "投资方静态回收(年)": im["investor_static_payback_years"],
                "双方合计净收益(万元)": float(rc["owner_plus_investor_lifetime_net_yuan"]) / 1e4,
                "守恒对账残差(元)": float(rc["total_conservation_residual_yuan"]),
            }
        )
    return pd.DataFrame(rows)
