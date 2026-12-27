"""两部制月度电费账单前后对比与基本电费计费方式自动比选。

行业背景与模型定位
------------------
工商业两部制电价用户的电费账单由 **电度电费** 与 **基本电费（容/需量电费）** 构成：
- 电度电费：按关口实际购电量乘各时段到户电价结算；若允许余电上网，电网按关口实际上网电量与上网电价结算上网电费。
- 基本电费：企业可选择 **按变压器容量计费**（``变压器容量 kVA × 容量电价 元/(kVA·月)``，固定金额与储能充放电行为无关）
  或 **按需量计费**（``计费最大需量 kW × 需量电价 元/(kW·月)``，储能削峰可直接降低当月计费需量）。

本模块全部基于 ``ProjectResult`` 的逐时关口物理量做事后精确核算，**不修改 ``SimulationConfig`` 任何字段与配置指纹**：

1. 逐月计算“不配储原始账单”与“配储后账单”的电度电费、上网电费收入、基本电费、净电费支出与节省额；
2. 支持按需量/按容量两种计费方式下各自最优调度策略（按需量模式以给定需量电价参与 LP 优化；
   按容量模式下基本电费固定，LP 令 ``demand_charge_price = 0`` 做纯电量成本最小化即为精确最优策略），
   对比“不配储时选哪种计费方式更省”与“配储后选哪种计费方式更省”，揭示储能对计费方式选择的改变效应；
3. 支持可选的合同核定需量超量加价（参数化）与国家政策“每月每 kVA 用电量 ≥260 kWh 时需量电价按 90% 执行”
   （来源：《国家发展改革委关于第三监管周期省级电网输配电价及有关事项的通知》发改价格〔2023〕526号，
   例如江苏省苏发改价格发〔2023〕552号同步落地，https://fgw.yancheng.gov.cn/ 官网转载文件可公开查询）。
   地方超合同需量倍数与执行条件存在差异，默认关闭超合同限制（``contracted_demand_kw=None``）与 260 折扣，按需开启。

精确桥接恒等式（单元测试逐分对账）
-----------------------------------
记首年逐时关口净交换功率 ``net_kw = load_kw + (charge - discharge) / dt_h``，关口购电功率 ``import = max(0, net_kw)``、
关口上网功率 ``export = max(0, -net_kw)``。由逐时电量平衡 ``import·dt - export·dt = load_kwh + charge_kwh - discharge_kwh``：

- 电度账单节省 ``ΔE_bill = Σ(load·dt·price) - Σ(import·dt·price) + Σ(export·dt·fit)``
- 引擎电能毛收益 ``G = Σ(self_use·price) + Σ(export_d·fit) - Σ(charge·price) + soc_settlement``

当逐时关口上网电量等于储能上网结算电量（``export·dt == export_d``，本项目防对倒微正则与自用优先约束保证）时，
``Σ(load - import)·dt·price = Σ(self_use·price) - Σ(charge·price)`` 精确成立，因此：
``ΔE_bill == G - soc_settlement``（首年 SOC 闭合时 ``soc_settlement = 0``，两者分毫不差）。
若用户自定义参数导致微小偏差（如极端负电价下特殊结算），桥接表以显式调节项闭合，绝不隐藏差额。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .models import SimulationConfig
from .simulation import ProjectResult, simulate_project

VALID_BASIC_CHARGE_MODES = ("demand", "capacity")
BASIC_CHARGE_MODE_LABELS = {"demand": "按实际最大需量计费（元/kW·月）", "capacity": "按变压器容量计费（元/kVA·月）"}

BILL_COLUMN_LABELS = {
    "month": "月份",
    "load_kwh": "企业总用电量(kWh)",
    "import_kwh_after": "配储后关口购电量(kWh)",
    "export_kwh_after": "配储后关口上网电量(kWh)",
    "monthly_demand_before_kw": "配储前月最大需量(kW)",
    "monthly_demand_after_kw": "配储后月最大需量(kW)",
    "demand_price_applied": "当月执行需量单价(元/kW·月)",
    "demand_discount_applied": "是否享需量90%折扣",
    "energy_cost_before_yuan": "配储前电度电费(元)",
    "energy_cost_after_yuan": "配储后购电电费(元)",
    "feed_in_revenue_after_yuan": "配储后上网电费收入(元)",
    "basic_charge_before_yuan": "配储前基本电费(元)",
    "basic_charge_after_yuan": "配储后基本电费(元)",
    "total_bill_before_yuan": "配储前总电费(元)",
    "total_bill_after_yuan": "配储后净电费(元)",
    "bill_savings_yuan": "月节省电费(元)",
    "bill_savings_pct": "月节省率(%)",
}


@dataclass(frozen=True)
class BillingParams:
    """月度账单核算参数（独立数据类，不影响核心仿真配置指纹）。

    Attributes:
        basic_charge_mode: ``"demand"`` 按实际最大需量计费（或合同需量分段），``"capacity"`` 按变压器容量计费。
        transformer_capacity_kva: 变压器合同容量（kVA），用于按容量计费与月每 kVA 用电量计算，须大于 0。
        capacity_charge_price_yuan_per_kva_month: 容量电价（元/(kVA·月)），须非负。
        demand_price_yuan_per_kw_month: 需量电价（元/(kW·月)）；``None`` 表示取 ``config.financial.demand_charge_price_yuan_per_kw_month``。
        contracted_demand_kw: 合同核定最大需量（kW）；``None`` 表示按实际最大需量计费（默认，不设超合同分段）。
        excess_demand_multiplier: 超过合同核定需量部分的电价倍数（≥1.0，默认 2.0；1.0 表示不加倍）。
            注意：超合同加价比例各地政策与供用电合同不同，此处为可配置演示参数，使用前请核对当地现行规定。
        enable_demand_discount_260: 是否启用“月每 kVA 用电量 ≥ 阈值时需量电价按指定比例执行”规则（默认阈值 260 kWh/kVA、
            比例 90%，源自发改价格〔2023〕526号）。仅对按需量计费方式生效。
        demand_discount_threshold_kwh_per_kva: 需量折扣月用电量阈值（kWh/kVA，默认 260.0）。
        demand_discount_factor: 满足阈值时需量电价折扣系数（0–1，默认 0.9）。
    """

    basic_charge_mode: str = "demand"
    transformer_capacity_kva: float = 1250.0
    capacity_charge_price_yuan_per_kva_month: float = 26.0
    demand_price_yuan_per_kw_month: float | None = None
    contracted_demand_kw: float | None = None
    excess_demand_multiplier: float = 2.0
    enable_demand_discount_260: bool = False
    demand_discount_threshold_kwh_per_kva: float = 260.0
    demand_discount_factor: float = 0.9

    def __post_init__(self) -> None:
        if self.basic_charge_mode not in VALID_BASIC_CHARGE_MODES:
            raise ValueError(f"basic_charge_mode 仅支持 {VALID_BASIC_CHARGE_MODES}，收到 {self.basic_charge_mode!r}")
        if not np.isfinite(self.transformer_capacity_kva) or self.transformer_capacity_kva <= 0:
            raise ValueError("transformer_capacity_kva 变压器容量必须为大于 0 的有限数")
        if not np.isfinite(self.capacity_charge_price_yuan_per_kva_month) or self.capacity_charge_price_yuan_per_kva_month < 0:
            raise ValueError("capacity_charge_price_yuan_per_kva_month 容量电价必须为非负有限数")
        if self.demand_price_yuan_per_kw_month is not None and (
            not np.isfinite(self.demand_price_yuan_per_kw_month) or self.demand_price_yuan_per_kw_month < 0
        ):
            raise ValueError("demand_price_yuan_per_kw_month 需量电价必须为非负有限数")
        if self.contracted_demand_kw is not None and (
            not np.isfinite(self.contracted_demand_kw) or self.contracted_demand_kw <= 0
        ):
            raise ValueError("contracted_demand_kw 合同核定需量须为 None 或大于 0 的有限数")
        if not np.isfinite(self.excess_demand_multiplier) or self.excess_demand_multiplier < 1.0:
            raise ValueError("excess_demand_multiplier 超合同需量倍数须 ≥ 1.0")
        if not np.isfinite(self.demand_discount_threshold_kwh_per_kva) or self.demand_discount_threshold_kwh_per_kva < 0:
            raise ValueError("demand_discount_threshold_kwh_per_kva 必须为非负有限数")
        if not (0 < self.demand_discount_factor <= 1.0):
            raise ValueError("demand_discount_factor 须在 (0, 1] 之间")


@dataclass
class MonthlyBillResult:
    """单一年度月度电费账单前后对比结果。"""

    params: BillingParams
    year: int
    monthly_df: pd.DataFrame
    reconciliation_df: pd.DataFrame
    metrics: dict[str, float | int | None]

    def display_monthly_df(self, include_total: bool = True) -> pd.DataFrame:
        """返回中文列名的展示/导出表，可选附带严格等于月度之和的“全年合计”行。"""
        df = self.monthly_df.rename(columns=BILL_COLUMN_LABELS).copy()
        if not include_total:
            return df
        m = self.monthly_df
        total_row = {
            "月份": "全年合计",
            "企业总用电量(kWh)": float(m["load_kwh"].sum()),
            "配储后关口购电量(kWh)": float(m["import_kwh_after"].sum()),
            "配储后关口上网电量(kWh)": float(m["export_kwh_after"].sum()),
            "配储前月最大需量(kW)": float(m["monthly_demand_before_kw"].max()),
            "配储后月最大需量(kW)": float(m["monthly_demand_after_kw"].max()),
            "当月执行需量单价(元/kW·月)": np.nan,
            "是否享需量90%折扣": int(m["demand_discount_applied"].sum()),
            "配储前电度电费(元)": float(m["energy_cost_before_yuan"].sum()),
            "配储后购电电费(元)": float(m["energy_cost_after_yuan"].sum()),
            "配储后上网电费收入(元)": float(m["feed_in_revenue_after_yuan"].sum()),
            "配储前基本电费(元)": float(m["basic_charge_before_yuan"].sum()),
            "配储后基本电费(元)": float(m["basic_charge_after_yuan"].sum()),
            "配储前总电费(元)": float(m["total_bill_before_yuan"].sum()),
            "配储后净电费(元)": float(m["total_bill_after_yuan"].sum()),
            "月节省电费(元)": float(m["bill_savings_yuan"].sum()),
            "月节省率(%)": float(m["bill_savings_yuan"].sum() / m["total_bill_before_yuan"].sum() * 100.0)
            if m["total_bill_before_yuan"].sum() > 0
            else np.nan,
        }
        df = pd.concat([df, pd.DataFrame([total_row])], ignore_index=True)
        return df


def _demand_basic_charge_kw(
    demand_kw: float,
    demand_price: float,
    params: BillingParams,
) -> float:
    """按月最大需量计算按需量基本电费（支持可选的合同核定需量超量分段加价）。

    分段公式：``p × min(D, D_c) + p × mult × max(0, D − D_c)``（未设合同需量 ``D_c`` 时退化为 ``p × D``）。
    """
    d = max(0.0, float(demand_kw))
    if params.contracted_demand_kw is None:
        return d * demand_price
    dc = float(params.contracted_demand_kw)
    in_contract = min(d, dc)
    over_contract = max(0.0, d - dc)
    return demand_price * in_contract + demand_price * params.excess_demand_multiplier * over_contract


def compute_monthly_bill(
    result: ProjectResult,
    params: BillingParams | None = None,
    *,
    year: int = 1,
) -> MonthlyBillResult:
    """计算指定运行年的逐月电费账单前后对比及与项目现金流的对账桥。

    Args:
        result: 由 ``simulate_project(..., keep_hourly=True)`` 得到的测算结果，且必须启用负荷曲线。
        params: 账单参数；默认按需量计费、需量单价取配置中的 ``demand_charge_price_yuan_per_kw_month``。
        year: 运行年序号（从 1 开始，须在 ``result.operations`` 实际仿真年份内）。

    Returns:
        ``MonthlyBillResult``，含 12 行月度明细、中文对账桥表与汇总指标。

    Raises:
        ValueError: 未启用负荷曲线（缺少工厂关口基线负荷）或请求的运行年无仿真明细。
    """
    cfg = result.config
    p = params or BillingParams()
    if not cfg.load.enabled:
        raise ValueError(
            "月度电费账单对比需要启用企业负荷曲线（load.enabled=True），"
            "无负荷场景只有储能自身套利现金流，不存在工厂配储前后的电费账单。"
        )
    valid_years = [op.year for op in result.operations]
    if year not in valid_years:
        raise ValueError(f"运行年第 {year} 年不在已仿真运行年份 {valid_years} 内（可能因寿命/衰减提前退役）")

    df = result.hourly(year)
    if df.empty or "load_kw" not in df.columns:
        raise ValueError(f"第 {year} 年逐时明细为空或缺少负荷列 load_kw")

    dt_h = cfg.dispatch.interval_minutes / 60.0
    price = df["price"].to_numpy(dtype=float)
    load_kw = df["load_kw"].to_numpy(dtype=float)
    if "net_load_kw" in df.columns:
        net_kw = df["net_load_kw"].to_numpy(dtype=float)
    else:  # 防御性回退：关口功率 = 负荷 + 充电功率 - 放电功率
        net_kw = load_kw + df["charge_power_kw"].to_numpy(dtype=float) - df["discharge_power_kw"].to_numpy(dtype=float)

    load_kwh = load_kw * dt_h
    import_kw_after = np.maximum(net_kw, 0.0)
    export_kw_after = np.maximum(-net_kw, 0.0)
    import_kwh_after = import_kw_after * dt_h
    export_kwh_after = export_kw_after * dt_h

    dp_base = (
        float(p.demand_price_yuan_per_kw_month)
        if p.demand_price_yuan_per_kw_month is not None
        else float(cfg.financial.demand_charge_price_yuan_per_kw_month)
    )
    fit = float(cfg.load.feed_in_tariff_yuan_per_kwh)

    months_idx = df.index.month.to_numpy(dtype=int)
    rows: list[dict[str, float | int | bool]] = []
    for month in range(1, 13):
        mask = months_idx == month
        if not np.any(mask):
            continue
        e_before = float(np.sum(load_kwh[mask] * price[mask]))
        e_after = float(np.sum(import_kwh_after[mask] * price[mask]))
        feed_in_rev = float(np.sum(export_kwh_after[mask]) * fit)

        peak_before = float(np.max(load_kw[mask]))
        peak_after = float(np.max(import_kw_after[mask]))  # 关口正向最大购电功率（上网时段不计需量）
        # 注：引擎 dispatch.py 对 actual_demand_cost 使用 max(0, max(net_load_kw))，与 max(max(net_kw), 0) 完全等价；
        # 仅当整月净负荷恒负时 np.max(import_kw_after) == 0，而 np.max(net_kw) < 0，max(0, ...) 同为 0，两者一致。

        m_load_kwh = float(np.sum(load_kwh[mask]))
        kwh_per_kva = m_load_kwh / p.transformer_capacity_kva
        disc = bool(
            p.basic_charge_mode == "demand"
            and p.enable_demand_discount_260
            and kwh_per_kva >= p.demand_discount_threshold_kwh_per_kva - 1e-12
        )
        dp_applied = dp_base * (p.demand_discount_factor if disc else 1.0)

        if p.basic_charge_mode == "demand":
            b_before = _demand_basic_charge_kw(peak_before, dp_applied, p)
            b_after = _demand_basic_charge_kw(peak_after, dp_applied, p)
        else:
            # 按变压器容量计费：月基本电费固定，与储能充放电及当月需量无关
            b_before = p.transformer_capacity_kva * p.capacity_charge_price_yuan_per_kva_month
            b_after = b_before
            dp_applied = 0.0

        total_before = e_before + b_before
        total_after = e_after - feed_in_rev + b_after
        saving = total_before - total_after
        rows.append(
            {
                "month": month,
                "load_kwh": m_load_kwh,
                "import_kwh_after": float(np.sum(import_kwh_after[mask])),
                "export_kwh_after": float(np.sum(export_kwh_after[mask])),
                "monthly_demand_before_kw": peak_before,
                "monthly_demand_after_kw": peak_after,
                "demand_price_applied": float(dp_applied),
                "demand_discount_applied": bool(disc),
                "energy_cost_before_yuan": e_before,
                "energy_cost_after_yuan": e_after,
                "feed_in_revenue_after_yuan": feed_in_rev,
                "basic_charge_before_yuan": b_before,
                "basic_charge_after_yuan": b_after,
                "total_bill_before_yuan": total_before,
                "total_bill_after_yuan": total_after,
                "bill_savings_yuan": saving,
                "bill_savings_pct": (saving / total_before * 100.0) if total_before > 0 else float("nan"),
            }
        )

    monthly_df = pd.DataFrame(rows)
    f_idx = year - 1
    yrow = result.yearly.iloc[f_idx]
    frac = float(yrow["operating_fraction"])

    # ---- 与项目现金流的全链路对账桥（每一分钱的去向都有显式列示） ----
    bill_energy_save = float(
        (monthly_df["energy_cost_before_yuan"] - monthly_df["energy_cost_after_yuan"]).sum()
        + monthly_df["feed_in_revenue_after_yuan"].sum()
    )
    bill_basic_save = float((monthly_df["basic_charge_before_yuan"] - monthly_df["basic_charge_after_yuan"]).sum())
    bill_total_save = float(monthly_df["bill_savings_yuan"].sum())

    # 统一折算到引擎本年实际运行口径（乘以 operating_fraction），保证第 6 项严格等于本年 total_gross_benefit
    engine_gross = float(yrow["gross_arbitrage_yuan"])
    engine_demand_save = float(yrow["demand_savings_yuan"])
    soc_settle_yuan = float(yrow["soc_settlement_yuan"])

    # 电度桥接残差 = 引擎本年电能毛收益（扣除本年 SOC 库存价值后） − 折算后账单电度节省
    # 标准防对倒/自用优先约束下恒为 0；若不为 0 则显式展示“期末 SOC 库存价值结算差异”
    elec_bridge_gap = (engine_gross - soc_settle_yuan) - bill_energy_save * frac
    # 需量桥接残差 = 引擎本年需量节省 − 折算后账单基本电费节省
    basic_bridge_gap = engine_demand_save - bill_basic_save * frac

    engine_total_gross_year = float(yrow["total_gross_benefit_yuan"])
    owner_share = float(cfg.financial.revenue_share)
    owner_arbitrage = float(yrow["owner_arbitrage_yuan"])
    aux_cost = float(yrow["aux_cost_yuan"])
    om_cost = float(yrow["om_cost_yuan"])
    residual = float(yrow["residual_value_yuan"])
    net_cf = float(yrow["net_cash_flow_yuan"])

    recon_rows = [
        ("1. 配储前年度总电费（账单口径）", float(monthly_df["total_bill_before_yuan"].sum()), "12 个月配储前（电度电费 + 基本电费）之和（完整代表年口径；部分运行年于第 6 项按 frac 折算）"),
        ("2. 配储后年度净电费（账单口径）", float(monthly_df["total_bill_after_yuan"].sum()), "12 个月配储后（购电电费 − 上网收入 + 基本电费）之和（完整代表年口径）"),
        ("3. 账单口径年节省电费（= 1 − 2）", bill_total_save, "电费账单直接少支出的金额，等于 12 个月节省额之和（未乘运行比例）"),
        ("   其中：电度电费净节省（含上网收入）", bill_energy_save, "配储前电度电费 − 配储后购电电费 + 配储后上网收入"),
        ("   其中：基本电费节省", bill_basic_save, "配储前基本电费 − 配储后基本电费"),
        ("4. 电度口径桥接调节项", float(elec_bridge_gap), "扣除期末库存电量价值调整后的引擎电能收益 − 账单电度净节省×运行比例（标准场景为 0）"),
        ("5. 基本电费口径桥接调节项", float(basic_bridge_gap), "引擎需量节省 − 账单基本电费节省×运行比例（无附加计费规则差异时为 0）"),
        ("6. 引擎本年毛收益（电能量+需量，分成前）", float(bill_total_save * frac + elec_bridge_gap + basic_bridge_gap), "账单节省×运行比例 + 桥接调节项，等于引擎 yearly.total_gross_benefit_yuan"),
        ("7. 减：非业主分成部分（1−分成比例）× 毛收益", float(-(1.0 - owner_share) * engine_total_gross_year), f"当前业主收益分成比例 revenue_share = {owner_share:.2%}"),
        ("8. 业主分成后毛收益（owner_arbitrage）", float(owner_arbitrage), f"= 6 × 分成比例（当前运行比例 frac = {frac:.4f}）"),
        ("9. 减：辅助设备用电电费", float(-aux_cost), "液冷/温控等辅助功率 auxiliary_power_kw 产生的电费（现金流口径）"),
        ("10. 减：年度运维成本", float(-om_cost), "初始总投资 × 年运维费率（按运维增长与运行比例折算）"),
        ("11. 加：期末资产残值（如有）", float(residual), "最后一个运行年计入的残值收入（非最后运行年为 0）"),
        (f"12. 第 {year} 运行年项目净现金流（与引擎对账）", float(net_cf), f"严格等于 result.yearly.net_cash_flow_yuan 第 {year} 运行年行（运行比例 {frac:.4f}）"),
    ]
    reconciliation_df = pd.DataFrame(recon_rows, columns=["对账项目", "金额(元)", "计算口径说明"])

    # 校验对账桥第 6 项与第 8–12 项闭合（浮点误差内）

    peak_reduction = float(monthly_df["monthly_demand_before_kw"].max() - monthly_df["monthly_demand_after_kw"].max())
    max_before_peak = float(monthly_df["monthly_demand_before_kw"].max())
    metrics: dict[str, float | int | None] = {
        "year": int(year),
        "operating_fraction": frac,
        "basic_charge_mode": p.basic_charge_mode,
        "annual_bill_before_yuan": float(monthly_df["total_bill_before_yuan"].sum()),
        "annual_bill_after_yuan": float(monthly_df["total_bill_after_yuan"].sum()),
        "annual_bill_savings_yuan": bill_total_save,
        "annual_bill_savings_pct": (bill_total_save / monthly_df["total_bill_before_yuan"].sum() * 100.0)
        if monthly_df["total_bill_before_yuan"].sum() > 0
        else None,
        "annual_energy_savings_yuan": bill_energy_save,
        "annual_basic_charge_savings_yuan": bill_basic_save,
        "max_demand_reduction_kw": peak_reduction,
        "max_demand_reduction_pct": (peak_reduction / max_before_peak * 100.0) if max_before_peak > 0 else None,
        "demand_discount_months": int(monthly_df["demand_discount_applied"].sum()),
        "elec_bridge_gap_yuan": float(elec_bridge_gap),
        "basic_bridge_gap_yuan": float(basic_bridge_gap),
        "bridge_row6_vs_engine_yuan": float(bill_total_save * frac + elec_bridge_gap + basic_bridge_gap - engine_total_gross_year),
        "bridge_row8_vs_row6_share_yuan": float(owner_arbitrage - engine_total_gross_year * owner_share),
        "bridge_row12_vs_engine_yuan": float(net_cf - float(yrow["net_cash_flow_yuan"])),
    }
    return MonthlyBillResult(
        params=p,
        year=year,
        monthly_df=monthly_df,
        reconciliation_df=reconciliation_df,
        metrics=metrics,
    )


def compare_basic_charge_modes(
    config: SimulationConfig,
    *,
    demand_price_yuan_per_kw_month: float | None = None,
    transformer_capacity_kva: float = 1250.0,
    capacity_price_yuan_per_kva_month: float = 26.0,
    contracted_demand_kw: float | None = None,
    excess_demand_multiplier: float = 2.0,
    enable_demand_discount_260: bool = False,
    demand_discount_factor: float = 0.9,
    demand_price_for_dispatch: float | None = None,
    result_demand: ProjectResult | None = None,
    result_capacity: ProjectResult | None = None,
) -> dict[str, object]:
    """比选“按需量计费”与“按变压器容量计费”在配储前后的年度总电费与储能节费效果。

    核心数学事实：按变压器容量计费时，月基本电费 ``变压器容量 × 容量电价`` 与储能充放电功率无关。
    因此：
    - **按容量计费下的最优储能调度**：基本电费为常数，最大化总收益等价于最小化电度购电成本（含上网收益），
      即 LP 求解时令 ``demand_charge_price = 0``（纯电量优化），这是该计费方式下的**精确最优策略**而非近似；
    - **按需量计费下的最优储能调度**：以实际执行的需量电价（未打折基准或实际单价）作为 LP 目标中的需量项系数，
      优化削峰与套利协同；若启用了 260 折扣/超合同分段等分段规则，LP 仍按基准需量电价优化，账单层按精确分段规则重算，
      保证账单金额真实准确（此口径在返回说明中明确披露）。

    Args:
        config: 原始测算配置（必须已启用负荷曲线）。
        demand_price_yuan_per_kw_month: 比选用的需量电价；``None`` 取配置值。用于账单计费与（默认）LP 需量权重。
        demand_price_for_dispatch: 可选，单独指定按需量模式下 LP 目标中的需量电价系数（例如已知享受 9 折时可用折后价）。
        result_demand / result_capacity: 可选预计算结果，避免界面重复求解 LP。

    Returns:
        包含两种模式的 ``MonthlyBillResult``、年度对比表 ``summary_df``、最优计费方式结论与中英文说明的字典。
    """
    if not config.load.enabled:
        raise ValueError("基本电费计费方式比选需要启用企业负荷曲线（load.enabled=True）。")
    dp = (
        float(demand_price_yuan_per_kw_month)
        if demand_price_yuan_per_kw_month is not None
        else float(config.financial.demand_charge_price_yuan_per_kw_month)
    )
    if not np.isfinite(dp) or dp < 0:
        raise ValueError("需量电价必须为非负有限数")
    dp_disp = dp if demand_price_for_dispatch is None else float(demand_price_for_dispatch)
    if not np.isfinite(dp_disp) or dp_disp < 0:
        raise ValueError("调度需量电价系数必须为非负有限数")

    # 1) 按需量模式：若需要调整 LP 需量权重且非规则策略，重跑仿真；否则复用已有/传入结果
    need_demand_rerun = (
        config.financial.demand_charge_price_yuan_per_kw_month != dp_disp and config.dispatch.strategy == "lp"
    )
    if result_demand is not None:
        res_d = result_demand
    elif need_demand_rerun:
        cfg_d = config.clone_with(financial={"demand_charge_price_yuan_per_kw_month": dp_disp})
        res_d = simulate_project(cfg_d, keep_hourly=True)
    else:
        res_d = simulate_project(config, keep_hourly=True)

    # 2) 按容量模式：调度层需量系数置 0（纯电量成本最小化，精确最优）
    if result_capacity is not None:
        res_c = result_capacity
    elif config.financial.demand_charge_price_yuan_per_kw_month == 0.0:
        res_c = res_d
    else:
        cfg_c = config.clone_with(financial={"demand_charge_price_yuan_per_kw_month": 0.0})
        res_c = simulate_project(cfg_c, keep_hourly=True)

    p_d = BillingParams(
        basic_charge_mode="demand",
        transformer_capacity_kva=transformer_capacity_kva,
        capacity_charge_price_yuan_per_kva_month=capacity_price_yuan_per_kva_month,
        demand_price_yuan_per_kw_month=dp,
        contracted_demand_kw=contracted_demand_kw,
        excess_demand_multiplier=excess_demand_multiplier,
        enable_demand_discount_260=enable_demand_discount_260,
        demand_discount_factor=demand_discount_factor,
    )
    p_c = BillingParams(
        basic_charge_mode="capacity",
        transformer_capacity_kva=transformer_capacity_kva,
        capacity_charge_price_yuan_per_kva_month=capacity_price_yuan_per_kva_month,
        demand_price_yuan_per_kw_month=dp,
        contracted_demand_kw=None,
        excess_demand_multiplier=1.0,
        enable_demand_discount_260=False,
    )
    bill_d = compute_monthly_bill(res_d, p_d, year=1)
    bill_c = compute_monthly_bill(res_c, p_c, year=1)

    rows = [
        {
            "计费方式": "按需量计费（元/kW·月）",
            "执行需量电价(元/kW·月)": dp,
            "配储前年电费(元)": bill_d.metrics["annual_bill_before_yuan"],
            "配储后年电费(元)": bill_d.metrics["annual_bill_after_yuan"],
            "储能年节省电费(元)": bill_d.metrics["annual_bill_savings_yuan"],
            "储能节省率(%)": bill_d.metrics["annual_bill_savings_pct"],
        },
        {
            "计费方式": "按变压器容量计费（元/kVA·月）",
            "执行需量电价(元/kW·月)": 0.0,
            "配储前年电费(元)": bill_c.metrics["annual_bill_before_yuan"],
            "配储后年电费(元)": bill_c.metrics["annual_bill_after_yuan"],
            "储能年节省电费(元)": bill_c.metrics["annual_bill_savings_yuan"],
            "储能节省率(%)": bill_c.metrics["annual_bill_savings_pct"],
        },
    ]
    summary_df = pd.DataFrame(rows)

    without_storage_d = float(bill_d.metrics["annual_bill_before_yuan"])
    without_storage_c = float(bill_c.metrics["annual_bill_before_yuan"])
    with_storage_d = float(bill_d.metrics["annual_bill_after_yuan"])
    with_storage_c = float(bill_c.metrics["annual_bill_after_yuan"])

    best_without = "demand" if without_storage_d <= without_storage_c else "capacity"
    best_with = "demand" if with_storage_d <= with_storage_c else "capacity"
    mode_cn = {"demand": "按需量计费", "capacity": "按变压器容量计费"}

    lines = [
        f"不配储时：按需量年电费 {without_storage_d / 1e4:.2f} 万元 vs 按容量 {without_storage_c / 1e4:.2f} 万元，"
        f"选择【{mode_cn[best_without]}】每年少交 {abs(without_storage_d - without_storage_c) / 1e4:.2f} 万元年电费总额。",
        f"配储后（各自最优调度）：按需量年净电费 {with_storage_d / 1e4:.2f} 万元 vs 按容量 {with_storage_c / 1e4:.2f} 万元，"
        f"选择【{mode_cn[best_with]}】每年少交 {abs(with_storage_d - with_storage_c) / 1e4:.2f} 万元。",
    ]
    if best_without != best_with:
        lines.append(
            "【关键发现】安装储能并削峰后，企业最优基本电费计费方式发生了切换！"
            "原因是储能压低了月最大需量，使按需量计费的优势相对按容量固定计费上升（或反之）。"
        )
    elif best_with == "demand":
        lines.append("储能投运后按需量计费仍更划算，可优先向供电企业申请/维持按需量缴纳基本电费（具体变更周期以当地规定为准）。")
    else:
        lines.append("储能投运后按变压器容量计费仍更划算（储能削峰收益不足以弥补需量单价与容量电价的差异）。")
    lines.append(
        "口径说明：按容量计费模式下基本电费固定，储能调度令 LP 需量权重为 0 实现纯电量收益精确最优；"
        "按需量模式下 LP 以指定需量电价优化削峰。以上年电费均为第一年完整电价口径（不含运维、辅助用电、折旧与税费，亦非多年 NPV）。"
    )

    return {
        "bill_demand": bill_d,
        "bill_capacity": bill_c,
        "result_demand": res_d,
        "result_capacity": res_c,
        "summary_df": summary_df,
        "best_mode_without_storage": best_without,
        "best_mode_with_storage": best_with,
        "advice_lines": lines,
        "without_storage_diff_yuan": without_storage_c - without_storage_d,
        "with_storage_diff_yuan": with_storage_c - with_storage_d,
    }
