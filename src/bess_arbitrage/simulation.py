"""项目级多年仿真编排：物理调度运行与财务评估解耦、逐年容量衰减与寿命边界。

设计亮点：
- ``run_physical_simulation`` 只负责电价展开、负荷对齐、逐年 LP/规则求解与 SOH/循环寿命边界，
  返回 ``PhysicalRun``；``evaluate_financials`` 只根据物理运行结果与财务参数计算现金流与 IRR/NPV。
- 当用户仅调整折现率、系统单价、运维费率、残值率、收益分成、附加初始投资等**纯财务参数**时，
  可直接复用 ``operations`` 调用 ``evaluate_financials`` 毫秒级精确重算，无需重跑 LP，结果与完整仿真完全一致。
"""

from __future__ import annotations

import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .dispatch import YearDispatchResult, simulate_year_dispatch
from .finance import irr, npv, payback_period, profitability_index
from .load_profile import build_load_series
from .models import SimulationConfig
from .tariff import build_price_series, scale_price_spread

YEARLY_COLUMNS: tuple[str, ...] = (
    "year_index",
    "operating_year",
    "time_years",
    "operating_fraction",
    "soh",
    "available_capacity_kwh",
    "charge_grid_kwh",
    "discharge_grid_kwh",
    "charge_cost_yuan",
    "discharge_revenue_yuan",
    "soc_settlement_yuan",
    "gross_arbitrage_yuan",
    "demand_savings_yuan",
    "total_gross_benefit_yuan",
    "owner_arbitrage_yuan",
    "aux_cost_yuan",
    "om_cost_yuan",
    "residual_value_yuan",
    "net_cash_flow_yuan",
    "equivalent_cycles",
    "cumulative_equivalent_cycles",
    "avg_charge_price_yuan_per_kwh",
    "avg_discharge_price_yuan_per_kwh",
)


@dataclass
class YearOperations:
    """单个运行年的物理运行结果（未乘以 operating_fraction 的完整年口径）。"""

    year: int
    soh: float
    available_capacity_kwh: float
    summary: dict[str, float]
    operating_fraction: float = 1.0
    intervals: pd.DataFrame | None = None


@dataclass
class PhysicalRun:
    """纯物理仿真输出（与财务折现/单价/运维参数无关，可在纯财务参数变化时直接复用）。"""

    operations: list[YearOperations]
    base_tariff: pd.DataFrame
    spread_multiplier: float
    stopped_reason: str | None = None


@dataclass
class FinancialEvaluation:
    """财务重算结果：可在不重跑调度的情况下，仅调整单价、运维费率、折现率等参数复用。"""

    yearly: pd.DataFrame
    cashflow: pd.DataFrame
    metrics: dict[str, float | int | None]


@dataclass
class ProjectResult:
    """完整项目测算结果。"""

    config: SimulationConfig
    spread_multiplier: float
    yearly: pd.DataFrame
    cashflow: pd.DataFrame
    metrics: dict[str, float | int | None]
    operations: list[YearOperations]
    base_tariff: pd.DataFrame
    warnings: list[str]
    stopped_reason: str | None = None
    config_hash: str = ""

    def hourly(self, year: int | None = None) -> pd.DataFrame:
        """获取指定运行年份（默认首个运行年）的逐时/逐时段明细。"""
        if not self.operations:
            raise KeyError("当前结果没有可展示的运行年份")
        target = self.operations[0].year if year is None else year
        for op in self.operations:
            if op.year == target and op.intervals is not None:
                return op.intervals
        available = [op.year for op in self.operations if op.intervals is not None]
        raise KeyError(f"未保留运行年 {target} 的逐时明细；可用年份：{available}")


# 已验证仅影响财务评估（CAPEX/运维/折现/分成/残值），不改变年度物理运行 summary 与 LP 目标的财务字段白名单。
# 注意：demand_charge_price_yuan_per_kw_month（进入 M_m 目标与 summary 需量节省）、auxiliary_power_kw、
# tariff_escalation_rate、wear_cost_yuan_per_kwh 均会影响物理运行 summary 或 LP 解，绝不放入本白名单。
PURE_FINANCIAL_CACHE_EXCLUDED_FIELDS: tuple[str, ...] = (
    "unit_cost_yuan_per_wh",
    "annual_om_rate",
    "om_escalation_rate",
    "discount_rate",
    "residual_value_rate",
    "revenue_share",
    "additional_capex_yuan",
)


def physical_cache_key(config: SimulationConfig, spread_multiplier: float = 1.0) -> str:
    """生成用于缓存 ``PhysicalRun`` 的确定性字符串键（剥离白名单内的纯财务字段）。

    采用白名单剔除而非黑名单保留：除 7 个纯财务参数外，其余全部参数（电池、容量、功率、效率、SOC、
    衰减、寿命、电价规则、价差倍数、电价年增长率、磨损成本、需量电价、负荷与消纳约束、仿真年限等）
    全部进入键中，从机制上杜绝“改了影响调度的参数却命中旧物理缓存”的风险。

    注意：白名单字段直接从 ``physical_config`` 字典中 **删除（pop）而非置 0**。这样当界面或外部调用方
    需要执行 ``SimulationConfig.from_dict(json.loads(key)["physical_config"])`` 重建配置来跑物理仿真时，
    缺失字段会自动取 dataclass 的合法默认值（避免把 revenue_share 置 0 触发 ``(0, 1]`` 校验异常）；
    而这 7 个字段在 ``dispatch.py`` 与 ``run_physical_simulation`` 中从不被读取，因此取值不影响物理结果。
    """
    d = config.to_dict()
    fin = dict(d.get("financial", {}))
    for field in PURE_FINANCIAL_CACHE_EXCLUDED_FIELDS:
        fin.pop(field, None)
    d["financial"] = fin
    payload = {"physical_config": d, "spread_multiplier": float(spread_multiplier)}
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def run_project_from_physical(
    physical: PhysicalRun,
    config: SimulationConfig,
) -> ProjectResult:
    """由已缓存的 ``PhysicalRun`` 与当前财务配置快速组装完整结果（不重新求解 LP）。"""
    evaluation = evaluate_financials(physical.operations, config)
    warnings = build_project_warnings(evaluation.metrics, config)
    return ProjectResult(
        config=config,
        spread_multiplier=float(physical.spread_multiplier),
        yearly=evaluation.yearly,
        cashflow=evaluation.cashflow,
        metrics=evaluation.metrics,
        operations=physical.operations,
        base_tariff=physical.base_tariff,
        warnings=warnings,
        stopped_reason=physical.stopped_reason,
        config_hash=config.fingerprint(),
    )


def _run_single_year(
    year: int,
    soh: float,
    tariff_base: pd.DataFrame,
    scaled_base_prices: pd.Series,
    config: SimulationConfig,
    keep_hourly: bool,
    load_kw: np.ndarray | None = None,
) -> YearOperations:
    available_cap = config.battery.nominal_capacity_kwh * soh
    escalation_factor = (1.0 + config.financial.tariff_escalation_rate) ** (year - 1)
    year_prices = (scaled_base_prices * escalation_factor).to_numpy(dtype=float)

    dispatch_result: YearDispatchResult = simulate_year_dispatch(
        year=year,
        tariff_df=tariff_base,
        year_prices=year_prices,
        config=config,
        available_capacity_kwh=available_cap,
        load_kw=load_kw,
    )
    return YearOperations(
        year=year,
        soh=soh,
        available_capacity_kwh=available_cap,
        summary=dispatch_result.summary,
        operating_fraction=1.0,
        intervals=dispatch_result.intervals if keep_hourly else None,
    )


def evaluate_financials(
    operations: list[YearOperations],
    config: SimulationConfig,
) -> FinancialEvaluation:
    """根据给定的逐年运行结果和财务参数计算现金流与指标（不重新仿真充放电）。

    现金流口径（全投资、税前、不含融资杠杆）：
    - 第 0 时点（t=0）：``-CAPEX``；
    - 年度总毛收益 ``total_gross_benefit = 电能套利毛收益 gross + 需量电费节省 demand_savings``；
    - 运营期净现金流 ``CF_y = total_gross_benefit × revenue_share − 辅助用电成本 − 运维成本 (+ 末年残值)``。
      当需量电价 = 0 时 ``demand_savings = 0``，上式退化为原电能套利公式，数值完全一致。
    - 部分运行年（``operating_fraction < 1``，例如触发循环寿命上限）：按实际运行比例折算当年
      变动收益（含需量节省）与运维费，折现时点为 ``(year - 1) + operating_fraction``。
    """
    b = config.battery
    f = config.financial
    capex = f.capex_total_yuan(b.nominal_capacity_kwh)

    yearly_rows: list[dict] = []
    cumulative_efc = 0.0

    for idx, op in enumerate(operations, start=1):
        frac = float(op.operating_fraction)
        s = op.summary

        charge_kwh = s["charge_grid_kwh"] * frac
        discharge_kwh = s["discharge_grid_kwh"] * frac
        charge_cost = s["charge_cost_yuan"] * frac
        discharge_rev = s["discharge_revenue_yuan"] * frac
        soc_settlement = s["soc_settlement_yuan"] * frac
        gross = s["gross_arbitrage_yuan"] * frac
        demand_savings = float(s.get("demand_savings_yuan", 0.0)) * frac
        total_gross = gross + demand_savings
        aux_cost = s["aux_cost_yuan"] * frac
        om_cost = capex * f.annual_om_rate * ((1.0 + f.om_escalation_rate) ** (op.year - 1)) * frac
        owner_arbitrage = total_gross * f.revenue_share
        net_cf = owner_arbitrage - aux_cost - om_cost
        time_years = (op.year - 1) + frac

        efc = s["equivalent_cycles"] * frac
        cumulative_efc += efc

        yearly_rows.append(
            {
                "year_index": idx,
                "operating_year": op.year,
                "time_years": time_years,
                "operating_fraction": frac,
                "soh": op.soh,
                "available_capacity_kwh": op.available_capacity_kwh,
                "charge_grid_kwh": charge_kwh,
                "discharge_grid_kwh": discharge_kwh,
                "charge_cost_yuan": charge_cost,
                "discharge_revenue_yuan": discharge_rev,
                "soc_settlement_yuan": soc_settlement,
                "gross_arbitrage_yuan": gross,
                "demand_savings_yuan": demand_savings,
                "total_gross_benefit_yuan": total_gross,
                "owner_arbitrage_yuan": owner_arbitrage,
                "aux_cost_yuan": aux_cost,
                "om_cost_yuan": om_cost,
                "residual_value_yuan": 0.0,
                "net_cash_flow_yuan": net_cf,
                "equivalent_cycles": efc,
                "cumulative_equivalent_cycles": cumulative_efc,
                "avg_charge_price_yuan_per_kwh": s["avg_charge_price_yuan_per_kwh"],
                "avg_discharge_price_yuan_per_kwh": s["avg_discharge_price_yuan_per_kwh"],
            }
        )

    yearly = pd.DataFrame(yearly_rows, columns=list(YEARLY_COLUMNS))
    residual_total = capex * f.residual_value_rate
    if len(yearly) > 0 and residual_total != 0:
        yearly.loc[yearly.index[-1], "residual_value_yuan"] = residual_total
        yearly.loc[yearly.index[-1], "net_cash_flow_yuan"] += residual_total

    times = np.concatenate([[0.0], yearly["time_years"].to_numpy(dtype=float)]) if len(yearly) else np.array([0.0])
    cfs = np.concatenate([[-capex], yearly["net_cash_flow_yuan"].to_numpy(dtype=float)]) if len(yearly) else np.array([-capex])

    discount_factors = np.power(1.0 + f.discount_rate, -times)
    discounted_cf = cfs * discount_factors
    cashflow = pd.DataFrame(
        {
            "period": np.arange(len(cfs)),
            "time_years": times,
            "description": ["初始投资 CAPEX"] + [
                f"第 {row.year_index} 运行年（t={row.time_years:.2f} 年）" for row in yearly.itertuples()
            ],
            "cash_flow_yuan": cfs,
            "discount_factor": discount_factors,
            "discounted_cf_yuan": discounted_cf,
            "cumulative_cf_yuan": np.cumsum(cfs),
            "cumulative_discounted_cf_yuan": np.cumsum(discounted_cf),
        }
    )

    npv_value = npv(f.discount_rate, cfs, times)
    irr_value = irr(cfs, times)
    static_pb = payback_period(cfs, times, 0.0)
    discounted_pb = payback_period(cfs, times, f.discount_rate)

    total_operating_years = float(yearly["operating_fraction"].sum()) if len(yearly) else 0.0
    total_charge = float(yearly["charge_grid_kwh"].sum()) if len(yearly) else 0.0
    total_discharge = float(yearly["discharge_grid_kwh"].sum()) if len(yearly) else 0.0
    total_efc = float(yearly["equivalent_cycles"].sum()) if len(yearly) else 0.0

    first_row = yearly.iloc[0].to_dict() if len(yearly) else {}
    last_row = yearly.iloc[-1].to_dict() if len(yearly) else {}
    load_on = bool(config.load.enabled and len(yearly) > 0)

    metrics: dict[str, float | int | None] = {
        "capex_total_yuan": capex,
        "irr": irr_value,
        "npv_yuan": npv_value,
        "static_payback_years": static_pb,
        "discounted_payback_years": discounted_pb,
        "profitability_index": profitability_index(npv_value, capex),
        "first_year_discharge_revenue_yuan": float(first_row.get("discharge_revenue_yuan", 0.0)),
        "first_year_charge_cost_yuan": float(first_row.get("charge_cost_yuan", 0.0)),
        "first_year_gross_arbitrage_yuan": float(first_row.get("gross_arbitrage_yuan", 0.0)),
        "first_year_demand_savings_yuan": float(first_row.get("demand_savings_yuan", 0.0)),
        "first_year_total_gross_benefit_yuan": float(first_row.get("total_gross_benefit_yuan", 0.0)),
        "first_year_om_yuan": float(first_row.get("om_cost_yuan", 0.0)),
        "first_year_aux_cost_yuan": float(first_row.get("aux_cost_yuan", 0.0)),
        "first_year_net_cash_flow_yuan": float(first_row.get("net_cash_flow_yuan", 0.0)),
        "first_year_equivalent_cycles": float(first_row.get("equivalent_cycles", 0.0)),
        "avg_annual_equivalent_cycles": total_efc / total_operating_years if total_operating_years > 0 else 0.0,
        "total_operating_years": total_operating_years,
        "operating_years_count": int(len(yearly)),
        "first_year_soh": float(first_row["soh"]) if first_row else None,
        "final_soh": float(last_row["soh"]) if last_row else None,
        "total_charge_grid_kwh": total_charge,
        "total_discharge_grid_kwh": total_discharge,
        "total_equivalent_cycles": total_efc,
        "total_demand_savings_yuan": float(yearly["demand_savings_yuan"].sum()) if len(yearly) else 0.0,
        "net_profit_total_yuan": float(np.sum(cfs)),
        "actual_ac_round_trip_efficiency": (total_discharge / total_charge) if total_charge > 1e-9 else None,
        "first_year_avg_price_spread_yuan_per_kwh": float(
            first_row.get("avg_discharge_price_yuan_per_kwh", 0.0)
            - first_row.get("avg_charge_price_yuan_per_kwh", 0.0)
        ),
        "first_year_self_use_ratio": float(operations[0].summary.get("self_use_ratio", 0.0)) if load_on else None,
        "first_year_self_use_discharge_kwh": float(operations[0].summary.get("self_use_discharge_kwh", 0.0)) if load_on else None,
        "first_year_export_discharge_kwh": float(operations[0].summary.get("export_discharge_kwh", 0.0)) if load_on else None,
    }
    return FinancialEvaluation(yearly=yearly, cashflow=cashflow, metrics=metrics)


def build_project_warnings(
    metrics: dict[str, float | int | None],
    config: SimulationConfig,
) -> list[str]:
    """根据测算指标与输入边界生成风险提示（不运行额外仿真）。"""
    warnings: list[str] = []
    b = config.battery
    f = config.financial
    total_efc = float(metrics.get("total_equivalent_cycles") or 0.0)
    if not b.enable_cycle_life_limit and total_efc > b.cycle_life:
        warnings.append(
            f"全周期累计等效循环次数约 {total_efc:,.0f} 次，已超过额定循环寿命 "
            f"{b.cycle_life:,} 次（未开启寿命限制，现金流未扣除更换成本）。"
            "建议在高级参数中开启“按额定循环寿命限制运行”。"
        )
    if metrics["irr"] is None:
        if f.capex_total_yuan(b.nominal_capacity_kwh) <= 0:
            warnings.append("初始总投资为 0，IRR 在数学上无定义，请以 NPV 与累计净收益指标评估。")
        else:
            warnings.append(
                "当前参数下无法得到有效 IRR（可能累计现金流始终未转正或现金流符号无有效穿越），"
                "建议结合价差、单价敏感性分析进一步判断项目可行性。"
            )
    elif metrics["static_payback_years"] is None:
        warnings.append("在测算期与寿命约束内，项目累计未折现现金流未能收回初始投资。")

    if config.load.enabled:
        if f.demand_charge_price_yuan_per_kw_month > 0 and config.dispatch.strategy == "rule":
            warnings.append(
                "当前为规则策略：规则仅按时段标签低充高放，不主动优化月度最大需量；谷段大功率充电可能抬高月度最大需量，"
                "导致需量节省为负（基本电费反升）。建议切换 LP 策略或点击“策略对比”查看差异。"
            )
        if (
            config.load.allow_grid_export
            and config.load.feed_in_tariff_yuan_per_kwh > 0
            and metrics.get("first_year_self_use_ratio") is not None
            and float(metrics["first_year_self_use_ratio"]) < 0.95
        ):
            warnings.append(
                f"已允许余电上网，首年放电自用比例约 {float(metrics['first_year_self_use_ratio']):.1%}；"
                f"上网电量按 {config.load.feed_in_tariff_yuan_per_kwh:.3f} 元/kWh 结算，请确认当地余电上网消纳与结算政策。"
            )
    return warnings


# 保留旧内部别名，防止历史脚本引用失效
_collect_warnings = build_project_warnings


def run_physical_simulation(
    config: SimulationConfig,
    *,
    spread_multiplier: float = 1.0,
    keep_hourly: bool = True,
    max_workers: int | None = None,
) -> PhysicalRun:
    """执行纯物理仿真（电价展开、负荷对齐、逐年充放电求解与寿命边界），不涉及折现与现金流计算。"""
    if not np.isfinite(spread_multiplier) or spread_multiplier < 0:
        raise ValueError(f"价差倍数必须为非负有限数，收到：{spread_multiplier}")

    b = config.battery
    f = config.financial

    base_tariff = build_price_series(
        config.tariff_rules,
        calendar_year=config.dispatch.calendar_year,
        interval_minutes=config.dispatch.interval_minutes,
    )
    scaled_base_prices = scale_price_spread(base_tariff, spread_multiplier)

    load_kw_all: np.ndarray | None = None
    if config.load.enabled:
        load_series = build_load_series(
            config.load,
            base_tariff.index,
            interval_minutes=config.dispatch.interval_minutes,
            calendar_year=config.dispatch.calendar_year,
        )
        if load_series is not None:
            load_kw_all = np.asarray(load_series.to_numpy(dtype=float), dtype=float)
            load_kw_all.setflags(write=False)  # 并行年求解时共享只读数组，杜绝意外原地修改

    # 1. 先按日历寿命与最低 SOH 阈值确定候选运行年份
    candidate_years: list[tuple[int, float]] = []
    stopped_reason: str | None = None
    for year in range(1, f.project_years + 1):
        soh = (1.0 - b.annual_degradation_rate) ** (year - 1)
        if b.min_soh > 0 and soh < b.min_soh - 1e-12:
            stopped_reason = (
                f"第 {year} 年可用容量保持率 SOH 降至 {soh:.2%}，低于最低 SOH 运行阈值 {b.min_soh:.2%}，提前停止运行。"
            )
            break
        candidate_years.append((year, soh))

    # 2. 执行逐年充放电仿真（未启用循环寿命截断时，各年相互独立，可并行求解）
    operations: list[YearOperations] = []
    if not b.enable_cycle_life_limit:
        workers = max_workers if max_workers is not None else min(4, os.cpu_count() or 2, max(1, len(candidate_years)))
        if workers > 1 and len(candidate_years) > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                operations = list(
                    executor.map(
                        lambda item: _run_single_year(
                            item[0], item[1], base_tariff, scaled_base_prices, config, keep_hourly, load_kw_all
                        ),
                        candidate_years,
                    )
                )
        else:
            operations = [
                _run_single_year(y, soh, base_tariff, scaled_base_prices, config, keep_hourly, load_kw_all)
                for y, soh in candidate_years
            ]
    else:
        cumulative_efc = 0.0
        for y, soh in candidate_years:
            op = _run_single_year(y, soh, base_tariff, scaled_base_prices, config, keep_hourly, load_kw_all)
            year_efc = op.summary["equivalent_cycles"]
            remaining_efc = max(0.0, b.cycle_life - cumulative_efc)
            if remaining_efc <= 1e-9:
                stopped_reason = f"第 {y} 年前累计等效循环次数已达额定循环寿命 {b.cycle_life} 次，停止运行。"
                break
            if year_efc > remaining_efc + 1e-12 and year_efc > 0:
                fraction = max(0.0, min(1.0, remaining_efc / year_efc))
                op.operating_fraction = fraction
                operations.append(op)
                cumulative_efc += year_efc * fraction
                stopped_reason = (
                    f"第 {y} 年运行约 {fraction:.2f} 年后，累计等效循环次数达到额定循环寿命 "
                    f"{b.cycle_life} 次，触发寿命退役。"
                )
                break
            operations.append(op)
            cumulative_efc += year_efc
            if cumulative_efc >= b.cycle_life - 1e-6:
                stopped_reason = f"第 {y} 年末累计等效循环次数达到额定循环寿命 {b.cycle_life} 次。"
                break

    return PhysicalRun(
        operations=operations,
        base_tariff=base_tariff,
        spread_multiplier=float(spread_multiplier),
        stopped_reason=stopped_reason,
    )


def simulate_project(
    config: SimulationConfig,
    *,
    spread_multiplier: float = 1.0,
    keep_hourly: bool = True,
    max_workers: int | None = None,
) -> ProjectResult:
    """执行完整多年仿真（纯物理仿真 ``run_physical_simulation`` + 财务评估 ``evaluate_financials``）。"""
    physical = run_physical_simulation(
        config,
        spread_multiplier=spread_multiplier,
        keep_hourly=keep_hourly,
        max_workers=max_workers,
    )
    return run_project_from_physical(physical, config)
