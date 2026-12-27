"""储能电站直流侧电芯增容（Augmentation）时点×比例寻优与增容报价盈亏平衡模块（v0.5.0）。

行业背景与物理建模
------------------
电化学储能投运后，电芯容量随循环与日历年衰减。为了维持全生命周期收益、延缓跌破 SOH 门槛退役或延长有效放电时长，
业主通常在第 ``k`` 年年初追加一批新电芯簇（直流侧 Augmentation，行业常称「补电/增容/扩容不改 PCS」）。

本模块采用**新旧电池簇加性并联模型**，严格区分「电芯侧直流容量」与「PCS 交流额定功率」：
- 原电池簇铭牌容量 ``E0 = config.battery.nominal_capacity_kwh`` 按原年衰减率 ``d_old`` 继续衰减：
  ``E_old(y) = E0 · (1 − d_old)^(y−1)``；
- 第 ``k`` 年年初新增 ``boost_ratio`` 倍初始铭牌的新电芯簇（新增电芯装机铭牌 ``E_add_nom = E0 · boost_ratio``），
  新电芯投运当年（``y = k``）龄期为 0（SOH=100%），随后按新电芯衰减率 ``d_new`` 衰减：
  ``E_new(y) = E0 · boost_ratio · (1 − d_new)^(y−k)``（仅 ``y ≥ k`` 非零）；
- 第 ``y`` 年电芯侧可用能量 ``E_avail(y) = E_old(y) + E_new(y)``；
- 电芯侧总装机铭牌 ``E_inst(y) = E0``（``y < k``）或 ``E0 · (1 + boost_ratio)``（``y ≥ k``），
  簇群综合 SOH ``soh_fleet(y) = E_avail(y) / E_inst(y)``；
- **PCS 交流功率保持不变**（仍为 ``b.power_kw``）：调用原生 ``simulate_year_dispatch`` 并传入扩展后的
  ``available_capacity_kwh = E_avail(y)``，原生 LP 中 SOC 上下界 ``e_min/e_max`` 与初始电量按 ``E_avail`` 缩放，
  而充放电功率上限 ``p_max_energy = b.power_kw · Δt`` 不变——即「功率不变、容量/时长增加」；
- **日吞吐预算同步扩展**：为了让新增电芯簇按其自身额定循环能力参与调度（而不是被原铭牌日循环电量上限卡死），
  对增容年份的物理调度配置使用 ``cfg_y = config.clone_with(battery={"nominal_capacity_kwh": E_inst(y)})``，
  使原生 ``daily_budget_batt = max_cycles_per_day × nominal_capacity_kwh`` 与 ``equivalent_cycles`` 分母同时基于当前簇群铭牌，
  物理与统计口径自洽（此时 ``yearly['soh']`` 表示簇群综合 SOH，不高于 1）。当 ``boost_ratio=0`` 时 ``cfg_y = config``，
  直接走原生 ``run_physical_simulation``，与主模型**逐元 100% 一致**。

财务口径（全投资税前，与主模型 evaluate_financials 完全同源）
------------------------------------------------------------
- 原系统 CAPEX ``capex = f.capex_total_yuan(E0)`` 仍在 ``t = 0`` 投入，原系统运维费按原生公式计；
- 调用原生 ``evaluate_financials(operations_aug, config)`` 计算增容后各年物理运营现金流，保证需量节省、负荷自用/上网、
  电价年递增、收益分成、辅助用电、运维通胀等所有规则与主模型完全一致；
- 增容资产 CAPEX：``C_aug = E0 · boost_ratio · 1000 · c_aug``（``c_aug`` 单位 **元/Wh**，与主模型 ``unit_cost_yuan_per_wh`` 同单位），
  在第 ``k`` 年**年初**一次性支付，折现时点 ``t_aug = k − 1.0`` 年；
- 增容资产运维费（``charge_om_on_aug=True`` 默认开启）：自第 ``k`` 个运行年起按 ``C_aug · f.annual_om_rate · (1+f.om_escalation_rate)^(y−1) · frac`` 计；
- 增容资产期末残值（末年）：``C_aug · f.residual_value_rate``（与原系统残值率一致）；
- 将同一折现时点上的现金流净额合并（例如第 ``k−1`` 年年末运营现金流与第 ``k`` 年年初增容 CAPEX 均发生在 ``t = k−1``），
  再调用原生 ``finance.npv`` / ``finance.irr`` / ``finance.payback_period`` 计算指标。

增容报价盈亏平衡单价 ``c_aug*`` 的解析闭式解（无需迭代逼近）
----------------------------------------------------------
对给定的增容策略 ``(k, boost_ratio)``，物理调度序列 ``operations_aug`` 完全由电价与物理约束决定，**与增容单价 ``c_aug`` 无关**。
而 ``C_aug`` 以及增容 O&M、增容残值全部与 ``c_aug`` 成**严格正比**，因此项目全投资税前 NPV 是 ``c_aug`` 的一元一次仿射函数：
``NPV(c_aug) = NPV(0) + slope_NPV · c_aug``，其中 ``slope_NPV = dNPV / d(c_aug) < 0`` 由单位单价（1 元/Wh）对应的增量现金流序列的现值精确给出。
令 ``NPV(c_aug*) = NPV_base`` 直接解得：
``c_aug* = (NPV_base − NPV(0)) / slope_NPV``。
模块同时用原生 NPV 在 ``c_aug*`` 处实际反代核验残差（通常 < 1e-8 元），保证闭式解与实际现金流重算一致。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .dispatch import simulate_year_dispatch
from .finance import irr, npv, payback_period
from .load_profile import build_load_series
from .models import SimulationConfig
from .simulation import (
    ProjectResult,
    YearOperations,
    evaluate_financials,
    simulate_project,
)
from .tariff import build_price_series, scale_price_spread


@dataclass(frozen=True)
class AugmentationParams:
    """电芯增容寻优参数（独立数据类，不进入 SimulationConfig 指纹）。"""

    boost_ratios: tuple[float, ...] = (0.2, 0.4, 0.6)
    aug_start_years: tuple[int, ...] = (4, 6, 8)
    new_degradation_rate: float | None = None
    unit_cost_aug_yuan_per_wh: float = 1.05
    charge_om_on_aug: bool = True
    salvage_aug_at_end: bool = True
    scale_daily_cycle_budget: bool = True

    def __post_init__(self) -> None:
        if not self.boost_ratios:
            raise ValueError("boost_ratios 不能为空")
        if not self.aug_start_years:
            raise ValueError("aug_start_years 不能为空")
        for b in self.boost_ratios:
            if not np.isfinite(b) or not (0.0 < float(b) <= 2.0):
                raise ValueError(f"boost_ratios 每项须在 (0, 2.0] 内，收到：{b}")
        for k in self.aug_start_years:
            if isinstance(k, bool) or int(k) != k or int(k) < 1:
                raise ValueError(f"aug_start_years 每项必须为 ≥1 的整数（增容起始运行年，1-based），收到：{k}")
        if self.new_degradation_rate is not None and (
            not np.isfinite(self.new_degradation_rate)
            or not (0.0 <= float(self.new_degradation_rate) < 0.3)
        ):
            raise ValueError("new_degradation_rate 须在 [0, 0.3) 内或为 None（默认沿用原电池衰减率）")
        if not np.isfinite(self.unit_cost_aug_yuan_per_wh) or self.unit_cost_aug_yuan_per_wh < 0.0:
            raise ValueError("unit_cost_aug_yuan_per_wh 必须为非负有限数（元/Wh）")


@dataclass
class AugmentationResult:
    """电芯增容寻优完整输出。"""

    params: AugmentationParams
    baseline_metrics: dict[str, Any]
    summary: dict[str, Any]
    candidates_df: pd.DataFrame
    profile_df: pd.DataFrame
    best_yearly_df: pd.DataFrame
    break_even_curve_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def effective_capacity_curve(
    year: int,
    *,
    nominal_capacity_kwh: float,
    annual_degradation_rate: float,
    new_degradation_rate: float,
    boost_ratio: float,
    aug_start_year: int,
) -> tuple[float, float, float]:
    """计算第 ``year`` 运行年（1-based 运行年序号）的 ``(可用能量kWh, 电芯总铭牌kWh, 簇群综合SOH)``。"""
    e0 = float(nominal_capacity_kwh)
    e_old = e0 * ((1.0 - annual_degradation_rate) ** (year - 1))
    if boost_ratio > 0.0 and year >= int(aug_start_year):
        k = int(aug_start_year)
        e_inst = e0 * (1.0 + boost_ratio)
        e_new = e0 * boost_ratio * ((1.0 - new_degradation_rate) ** (year - k))
        e_avail = e_old + e_new
    else:
        e_inst = e0
        e_avail = e_old
    return float(e_avail), float(e_inst), float(e_avail / e_inst)


def _evaluate_aug_financials(
    operations: list[YearOperations],
    config: SimulationConfig,
    *,
    aug_capex_yuan: float,
    aug_start_year: int,
    charge_om_on_aug: bool,
    salvage_aug_at_end: bool,
) -> dict[str, Any]:
    """先调用原生 ``evaluate_financials`` 得物理运营财务表，再精确叠加增容资产的 CAPEX/O&M/残值现金流。"""
    f = config.financial
    ev = evaluate_financials(operations, config)
    yearly = ev.yearly.copy()
    times_map: dict[float, float] = {0.0: -float(ev.metrics["capex_total_yuan"])}

    for idx, row in yearly.iterrows():
        y = int(row["operating_year"])
        frac = float(row["operating_fraction"])
        t_y = float(row["time_years"])
        net_cf = float(row["net_cash_flow_yuan"])

        if aug_capex_yuan != 0.0 and y >= int(aug_start_year) and charge_om_on_aug:
            extra_om = aug_capex_yuan * f.annual_om_rate * ((1.0 + f.om_escalation_rate) ** (y - 1)) * frac
            yearly.loc[idx, "om_cost_yuan"] = float(row["om_cost_yuan"]) + extra_om
            net_cf -= extra_om

        if aug_capex_yuan != 0.0 and salvage_aug_at_end and idx == yearly.index[-1]:
            extra_salvage = aug_capex_yuan * f.residual_value_rate
            yearly.loc[idx, "residual_value_yuan"] = float(row["residual_value_yuan"]) + extra_salvage
            net_cf += extra_salvage
            yearly.loc[idx, "net_cash_flow_yuan"] = net_cf
        else:
            yearly.loc[idx, "net_cash_flow_yuan"] = net_cf

        times_map[t_y] = times_map.get(t_y, 0.0) + net_cf

    if aug_capex_yuan != 0.0:
        t_aug = float(int(aug_start_year) - 1)
        times_map[t_aug] = times_map.get(t_aug, 0.0) - aug_capex_yuan

    times_sorted = sorted(times_map.keys())
    times_arr = np.array(times_sorted, dtype=float)
    cfs_arr = np.array([times_map[t] for t in times_sorted], dtype=float)
    disc_rate = float(f.discount_rate)

    metrics = dict(ev.metrics)
    metrics.update(
        {
            "npv_yuan": float(npv(disc_rate, cfs_arr, times_arr)),
            "irr": irr(cfs_arr, times_arr),
            "static_payback_years": payback_period(cfs_arr, times_arr, 0.0),
            "discounted_payback_years": payback_period(cfs_arr, times_arr, disc_rate),
            "net_profit_total_yuan": float(np.sum(cfs_arr)),
            "aug_capex_yuan": float(aug_capex_yuan),
        }
    )
    cashflow_df = pd.DataFrame(
        {
            "time_years": times_arr,
            "cash_flow_yuan": cfs_arr,
            "cumulative_cf_yuan": np.cumsum(cfs_arr),
            "cumulative_discounted_cf_yuan": np.cumsum(cfs_arr * np.power(1.0 + disc_rate, -times_arr)),
        }
    )
    return {"yearly": yearly, "cashflow": cashflow_df, "metrics": metrics, "times": times_arr, "cfs": cfs_arr}


def _break_even_from_yearly(
    yearly_base_om: pd.DataFrame,
    *,
    npv_base: float,
    npv_at_zero_c_aug: float,
    e0_kwh: float,
    boost_ratio: float,
    aug_start_year: int,
    config: SimulationConfig,
    charge_om_on_aug: bool,
    salvage_aug_at_end: bool,
) -> tuple[float | None, float]:
    """基于未扣增容费用的 ``yearly`` 表解析求 ``c_aug*``（元/Wh）及 NPV 对 ``c_aug`` 的斜率（元/(元/Wh)）。"""
    f = config.financial
    per_unit_capex = e0_kwh * boost_ratio * 1000.0  # 1 元/Wh 时对应的增容投资额（元）
    unit_flows: dict[float, float] = {float(int(aug_start_year) - 1): -per_unit_capex}

    for idx, row in yearly_base_om.iterrows():
        y = int(row["operating_year"])
        frac = float(row["operating_fraction"])
        t_y = float(row["time_years"])
        df_cf = 0.0
        if y >= int(aug_start_year) and charge_om_on_aug:
            df_cf -= per_unit_capex * f.annual_om_rate * ((1.0 + f.om_escalation_rate) ** (y - 1)) * frac
        if salvage_aug_at_end and idx == yearly_base_om.index[-1]:
            df_cf += per_unit_capex * f.residual_value_rate
        unit_flows[t_y] = unit_flows.get(t_y, 0.0) + df_cf

    ts = np.array(sorted(unit_flows.keys()), dtype=float)
    cfs = np.array([unit_flows[t] for t in ts], dtype=float)
    slope_npv = float(npv(f.discount_rate, cfs, ts))
    if slope_npv >= -1e-9:
        return None, slope_npv
    c_star = float((npv_base - npv_at_zero_c_aug) / slope_npv)
    if not np.isfinite(c_star):
        return None, slope_npv
    return max(0.0, c_star), slope_npv


def run_augmentation_analysis(
    config: SimulationConfig,
    *,
    params: AugmentationParams | None = None,
    baseline_result: ProjectResult | None = None,
    max_workers: int = 2,
) -> AugmentationResult:
    """运行电芯增容「时点 × 增容比例」组合寻优与增容报价盈亏平衡分析。

    默认网格为 ``3 种增容比例 × 3 个起始年份 = 9 种增容策略 + 不增容基线``。
    采用「外层策略串行/并行 + 年内任务统一并行」的扁平任务池（避免 2 核机器上的嵌套线程超订），
    并复用 ``y < k`` 年份的基线物理结果以减少 LP 求解次数。
    """
    p = params or AugmentationParams()
    b = config.battery
    f = config.financial

    # 基线结果：优先复用传入的 baseline_result（需与 config 同源），否则跑原生仿真
    base_res = baseline_result if baseline_result is not None else simulate_project(config, keep_hourly=False)
    base_ops: list[YearOperations] = [
        op
        if op.intervals is None
        else YearOperations(
            year=op.year,
            soh=op.soh,
            available_capacity_kwh=op.available_capacity_kwh,
            summary=op.summary,
            operating_fraction=op.operating_fraction,
            intervals=None,
        )
        for op in base_res.operations
    ]
    base_by_year = {op.year: op for op in base_ops}
    npv_base = float(base_res.metrics["npv_yuan"])
    irr_base = base_res.metrics["irr"]

    tariff_base = build_price_series(
        config.tariff_rules,
        calendar_year=config.dispatch.calendar_year,
        interval_minutes=config.dispatch.interval_minutes,
    )
    scaled_base_prices = scale_price_spread(tariff_base, 1.0)
    load_kw_all: np.ndarray | None = None
    if config.load.enabled:
        ls = build_load_series(
            config.load,
            tariff_base.index,
            interval_minutes=config.dispatch.interval_minutes,
            calendar_year=config.dispatch.calendar_year,
        )
        if ls is not None:
            load_kw_all = np.asarray(ls.to_numpy(dtype=float), dtype=float)
            load_kw_all.setflags(write=False)

    d_new = float(b.annual_degradation_rate) if p.new_degradation_rate is None else float(p.new_degradation_rate)
    e0 = float(b.nominal_capacity_kwh)

    combos: list[tuple[float, int]] = sorted(
        {(float(br), int(k)) for br in p.boost_ratios for k in p.aug_start_years if int(k) <= int(f.project_years)}
    )
    if not combos:
        raise ValueError("所有增容起始年份均超出项目运行年限 project_years")

    # 扁平任务列表：所有组合在 y >= k 的运行年各对应一个独立 LP 任务（不同 k 的同一年容量相同、衰减率相同，可跨组合去重缓存！）
    # 关键去重：年份 y 的增容物理参数只取决于 (y, 是否已投增容)，而 E_avail(y) 对给定 (y, k, br) 确定；
    # 对相同 (br, k) 的不同年份不能合并，但对不同 k 若 y < k 不跑 LP；我们按 (round(e_avail,8), round(e_inst,8), y) 去重并行 LP。
    task_map: dict[tuple[int, float, float], tuple[int, float, float, float]] = {}
    combo_cap_specs: dict[tuple[float, int], list[tuple[int, float, float, float, float]]] = {}
    for br, k in combos:
        specs: list[tuple[int, float, float, float, float]] = []
        for y in range(1, int(f.project_years) + 1):
            e_avail, e_inst, soh_fleet = effective_capacity_curve(
                y,
                nominal_capacity_kwh=e0,
                annual_degradation_rate=float(b.annual_degradation_rate),
                new_degradation_rate=d_new,
                boost_ratio=br,
                aug_start_year=k,
            )
            if b.min_soh > 0 and soh_fleet < b.min_soh - 1e-12:
                break
            specs.append((y, e_avail, e_inst, soh_fleet, y - 1.0))
            if y >= k:
                key = (y, round(e_avail, 8), round(e_inst, 8) if p.scale_daily_cycle_budget else round(e0, 8))
                task_map[key] = (y, e_avail, e_inst if p.scale_daily_cycle_budget else e0, soh_fleet)
        combo_cap_specs[(br, k)] = specs

    def _run_lp_task(item: tuple[tuple[int, float, float], tuple[int, float, float, float]]) -> tuple[tuple[int, float, float], dict[str, float]]:
        key, (y, e_avail, e_inst_norm, _soh) = item
        esc = (1.0 + f.tariff_escalation_rate) ** (y - 1)
        year_prices = (scaled_base_prices * esc).to_numpy(dtype=float)
        cfg_y = config if abs(e_inst_norm - e0) < 1e-9 else config.clone_with(battery={"nominal_capacity_kwh": e_inst_norm})
        res = simulate_year_dispatch(
            year=y,
            tariff_df=tariff_base,
            year_prices=year_prices,
            config=cfg_y,
            available_capacity_kwh=e_avail,
            load_kw=load_kw_all,
        )
        return key, res.summary

    task_items = sorted(task_map.items(), key=lambda kv: kv[0][0])
    workers = max(1, min(int(max_workers), 4, len(task_items) or 1))
    if workers > 1 and len(task_items) > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            solved_summaries = dict(ex.map(_run_lp_task, task_items))
    else:
        solved_summaries = dict(_run_lp_task(it) for it in task_items)

    def _build_ops_for(br: float, k: int) -> list[YearOperations]:
        raw_ops: list[YearOperations] = []
        for (y, e_avail, e_inst, soh_fleet, _) in combo_cap_specs[(br, k)]:
            if y < k and y not in base_by_year:
                # 基线在第 k 年之前已经因 min_soh 或循环寿命停运：停运后才安装的增容无意义，跳过该组合
                return []
            if y < k and y in base_by_year:
                ob = base_by_year[y]
                raw_ops.append(
                    YearOperations(
                        year=y,
                        soh=float(ob.soh),
                        available_capacity_kwh=float(ob.available_capacity_kwh),
                        summary=dict(ob.summary),
                        operating_fraction=1.0,
                        intervals=None,
                    )
                )
            else:
                e_inst_norm = e_inst if p.scale_daily_cycle_budget else e0
                tkey = (y, round(e_avail, 8), round(e_inst_norm, 8))
                if tkey not in solved_summaries:
                    continue
                raw_ops.append(
                    YearOperations(
                        year=y,
                        soh=float(soh_fleet),
                        available_capacity_kwh=float(e_avail),
                        summary=dict(solved_summaries[tkey]),
                        operating_fraction=1.0,
                        intervals=None,
                    )
                )
        if not b.enable_cycle_life_limit:
            return raw_ops
        out_ops: list[YearOperations] = []
        cum_efc = 0.0
        for op in raw_ops:
            y_efc = float(op.summary["equivalent_cycles"])
            rem = max(0.0, b.cycle_life - cum_efc)
            if rem <= 1e-9:
                break
            if y_efc > rem + 1e-12 and y_efc > 0:
                out_ops.append(
                    YearOperations(
                        year=op.year,
                        soh=op.soh,
                        available_capacity_kwh=op.available_capacity_kwh,
                        summary=op.summary,
                        operating_fraction=max(0.0, min(1.0, rem / y_efc)),
                        intervals=None,
                    )
                )
                break
            out_ops.append(op)
            cum_efc += y_efc
            if cum_efc >= b.cycle_life - 1e-6:
                break
        return out_ops

    rows: list[dict[str, Any]] = []
    # 不增容基线行
    rows.append(
        {
            "方案类型": "不增容基线",
            "增容起始年k": 0,
            "增容比例boost": 0.0,
            "新增额定容量(kWh)": 0.0,
            "第5年可用容量(kWh)": float(base_res.yearly.iloc[min(4, len(base_res.yearly) - 1)]["available_capacity_kwh"])
            if len(base_res.yearly)
            else 0.0,
            "末年可用容量(kWh)": float(base_res.yearly.iloc[-1]["available_capacity_kwh"]) if len(base_res.yearly) else 0.0,
            "实际运行年数": float(base_res.metrics["total_operating_years"]),
            "增容投资(元)": 0.0,
            "全周期放电量(kWh)": float(base_res.metrics["total_discharge_grid_kwh"]),
            "税前NPV(元)": npv_base,
            "相对基线NPV增益(元)": 0.0,
            "税前IRR": irr_base,
            "IRR变化(百分点)": 0.0,
            "静态回收期(年)": base_res.metrics["static_payback_years"],
            "增容单价(元/Wh)": 0.0,
            "增容盈亏平衡单价c_aug*(元/Wh)": None,
            "当前报价低于盈亏平衡": None,
            "增容NPV最大可承受单价斜率": None,
        }
    )

    # 缓存每个策略零增容单价下的评估结果，用于快速响应 c_aug 变化与画报价曲线
    strategy_cache: dict[tuple[float, int], dict[str, Any]] = {}
    for br, k in combos:
        ops_aug = _build_ops_for(br, k)
        if not ops_aug:
            continue
        fin_zero = _evaluate_aug_financials(
            ops_aug,
            config,
            aug_capex_yuan=0.0,
            aug_start_year=k,
            charge_om_on_aug=False,
            salvage_aug_at_end=False,
        )
        npv_zero_price = float(fin_zero["metrics"]["npv_yuan"])
        c_star, slope_npv = _break_even_from_yearly(
            fin_zero["yearly"],
            npv_base=npv_base,
            npv_at_zero_c_aug=npv_zero_price,
            e0_kwh=e0,
            boost_ratio=br,
            aug_start_year=k,
            config=config,
            charge_om_on_aug=bool(p.charge_om_on_aug),
            salvage_aug_at_end=bool(p.salvage_aug_at_end),
        )
        c_aug_capex = e0 * br * 1000.0 * p.unit_cost_aug_yuan_per_wh
        fin_cur = _evaluate_aug_financials(
            ops_aug,
            config,
            aug_capex_yuan=c_aug_capex,
            aug_start_year=k,
            charge_om_on_aug=bool(p.charge_om_on_aug),
            salvage_aug_at_end=bool(p.salvage_aug_at_end),
        )
        # 闭式解反代核验：直接重算 NPV(c_aug*) 与 npv_base 的差
        be_residual: float | None = None
        if c_star is not None:
            fin_be = _evaluate_aug_financials(
                ops_aug,
                config,
                aug_capex_yuan=c_aug_capex * 0.0 + e0 * br * 1000.0 * c_star,
                aug_start_year=k,
                charge_om_on_aug=bool(p.charge_om_on_aug),
                salvage_aug_at_end=bool(p.salvage_aug_at_end),
            )
            be_residual = float(fin_be["metrics"]["npv_yuan"]) - npv_base

        strategy_cache[(br, k)] = {
            "fin_cur": fin_cur,
            "fin_zero": fin_zero,
            "c_star": c_star,
            "slope_npv": slope_npv,
            "ops": ops_aug,
            "be_residual": be_residual,
        }

        m = fin_cur["metrics"]
        npv_cur = float(m["npv_yuan"])
        irr_cur = m["irr"]
        yr5 = [op.available_capacity_kwh for op in ops_aug if op.year == 5]
        e_yr5 = float(yr5[0]) if yr5 else float(ops_aug[min(4, len(ops_aug) - 1)].available_capacity_kwh)

        rows.append(
            {
                "方案类型": f"第{k}年初增容{br:.0%}",
                "增容起始年k": int(k),
                "增容比例boost": float(br),
                "新增额定容量(kWh)": float(e0 * br),
                "第5年可用容量(kWh)": e_yr5,
                "末年可用容量(kWh)": float(ops_aug[-1].available_capacity_kwh),
                "实际运行年数": float(m["total_operating_years"]),
                "增容投资(元)": float(c_aug_capex),
                "全周期放电量(kWh)": float(m["total_discharge_grid_kwh"]),
                "税前NPV(元)": npv_cur,
                "相对基线NPV增益(元)": npv_cur - npv_base,
                "税前IRR": irr_cur,
                "IRR变化(百分点)": ((float(irr_cur) - float(irr_base)) * 100.0) if (irr_cur is not None and irr_base is not None) else None,
                "静态回收期(年)": m["static_payback_years"],
                "增容单价(元/Wh)": float(p.unit_cost_aug_yuan_per_wh),
                "增容盈亏平衡单价c_aug*(元/Wh)": c_star,
                "当前报价低于盈亏平衡": (bool(c_star is not None and p.unit_cost_aug_yuan_per_wh < c_star) if c_star is not None else (bool(npv_zero_price > npv_base) if c_star is None else False)),
                "增容NPV最大可承受单价斜率": float(slope_npv),
                "盈亏平衡反代残差(元)": be_residual,
                "零增容单价时NPV(元)": npv_zero_price,
            }
        )

    cand_df = pd.DataFrame(rows)
    aug_only = cand_df[cand_df["增容起始年k"] > 0].copy()
    if len(aug_only):
        best_idx = aug_only["相对基线NPV增益(元)"].idxmax()
        best_row = cand_df.loc[best_idx]
        best_br = float(best_row["增容比例boost"])
        best_k = int(best_row["增容起始年k"])
        best_info = strategy_cache[(best_br, best_k)]
    else:
        best_br, best_k = 0.0, 0
        best_row = cand_df.iloc[0]
        best_info = None

    # 新增/衰减容量曲线（所有策略逐年对比）
    prof_rows: list[dict[str, Any]] = []
    for y in range(1, int(f.project_years) + 1):
        soh_old = (1.0 - float(b.annual_degradation_rate)) ** (y - 1)
        r_p: dict[str, Any] = {
            "运行年": y,
            "不增容基线可用容量(kWh)": float(e0 * soh_old),
            "不增容基线SOH": float(soh_old),
        }
        for (br, k) in combos:
            e_avail, _ei, soh_f = effective_capacity_curve(
                y,
                nominal_capacity_kwh=e0,
                annual_degradation_rate=float(b.annual_degradation_rate),
                new_degradation_rate=d_new,
                boost_ratio=br,
                aug_start_year=k,
            )
            r_p[f"第{k}年初+{br:.0%}_容量"] = e_avail
            r_p[f"第{k}年初+{br:.0%}_簇群SOH"] = soh_f
        prof_rows.append(r_p)
    profile_df = pd.DataFrame(prof_rows)

    # 最优策略（按用户给定单价下 NPV 增益最高）的增容单价扫描曲线与累计现金流曲线
    curve_rows: list[dict[str, Any]] = []
    if best_info is not None and best_br > 0:
        c_star_b = best_info["c_star"]
        pts = sorted(
            set(
                [round(x, 3) for x in np.linspace(0.0, max(2.0, p.unit_cost_aug_yuan_per_wh * 2.0), 11)]
                + ([round(c_star_b, 6)] if c_star_b is not None and c_star_b >= 0 else [])
                + [round(p.unit_cost_aug_yuan_per_wh, 6)]
            )
        )
        for cv in pts:
            npv_cv = float(best_info["fin_zero"]["metrics"]["npv_yuan"]) + float(best_info["slope_npv"]) * cv
            curve_rows.append({"增容单价c_aug(元/Wh)": float(cv), "最优策略NPV(元)": npv_cv, "相对基线NPV增益(元)": npv_cv - npv_base})
    be_curve_df = pd.DataFrame(curve_rows)

    if best_info is not None:
        best_yearly = best_info["fin_cur"]["yearly"].copy()
    else:
        best_yearly = base_res.yearly.copy()

    be_vals = [v for v in aug_only["增容盈亏平衡单价c_aug*(元/Wh)"].dropna().tolist() if np.isfinite(v)]
    n_profitable = int(np.sum(aug_only["相对基线NPV增益(元)"] > 1e-6)) if len(aug_only) else 0
    summary: dict[str, Any] = {
        "base_npv_yuan": npv_base,
        "base_irr": irr_base,
        "base_static_payback_years": base_res.metrics["static_payback_years"],
        "unit_cost_aug_yuan_per_wh": float(p.unit_cost_aug_yuan_per_wh),
        "candidate_strategy_count": int(len(aug_only)),
        "profitable_strategy_count": n_profitable,
        "best_strategy_label": str(best_row["方案类型"]),
        "best_boost_ratio": float(best_br),
        "best_aug_start_year": int(best_k),
        "best_npv_yuan": float(best_row["税前NPV(元)"]),
        "best_delta_npv_yuan": float(best_row["相对基线NPV增益(元)"]),
        "best_irr": best_row["税前IRR"],
        "best_delta_irr_pp": float(best_row["IRR变化(百分点)"]) if best_row["IRR变化(百分点)"] is not None else None,
        "best_break_even_unit_cost_yuan_per_wh": best_info["c_star"] if best_info is not None else None,
        "best_break_even_residual_yuan": best_info["be_residual"] if best_info is not None else None,
        "min_break_even_unit_cost_yuan_per_wh": min(be_vals) if be_vals else None,
        "max_break_even_unit_cost_yuan_per_wh": max(be_vals) if be_vals else None,
        "new_degradation_rate_used": float(d_new),
    }

    # 将最优策略的逐年可用容量并入 best_yearly 便于导出核对
    if best_info is not None:
        best_yearly["增容后可用容量核对(kWh)"] = [float(op.available_capacity_kwh) for op in best_info["ops"]]
        best_yearly["含增容年末累计未折现现金流(元)"] = _cumulative_at_yearly_times(best_info["fin_cur"]["cashflow"], best_yearly["time_years"])
        best_yearly["含增容年末累计折现现金流(元)"] = _cumulative_disc_at_yearly_times(
            best_info["fin_cur"]["cashflow"], best_yearly["time_years"], float(f.discount_rate)
        )

    assumptions = [
        "物理模型为直流侧电芯增容（扩容不改 PCS）：新增电芯簇在第 k 年年初并联接入，交流额定功率仍为主配置 power_kw，SOC 能量上下界按扩展后可用能量 E_avail 缩放，实现「同功率、更长放电时长」。",
        "默认 scale_daily_cycle_budget=True：新增电芯按自身装机铭牌扩展簇群日循环吞吐预算（max_cycles_per_day × 簇群铭牌容量），EFC 与簇群 SOH 均以当前簇群总铭牌 E_inst 归一；若置 False 则沿用初始铭牌日吞吐上限（更保守，新增电量仅体现时段/峰价优化）。",
        "增容资产 CAPEX 在 t = k−1.0 年（第 k 个运行年年初）一次性投入，与第 k−1 年年末运营现金流发生在同一折现时点并合并净额计算 IRR/NPV/回收期；口径为全投资税前（与主模型默认一致）。",
        "增容资产运维默认按主模型 annual_om_rate 与 om_escalation_rate 从第 k 年起计提（可用 charge_om_on_aug 关闭），末年残值率与原系统 residual_value_rate 相同（可用 salvage_aug_at_end 关闭）；厂用电功率口径保持不变。",
        "盈亏平衡增容单价 c_aug* 利用 NPV(c_aug) 对单价严格仿射的性质由解析公式 c_aug* = (NPV_base − NPV(0)) / slope_NPV 精确求得，并在模块内用现金流重算反代核验（残差通常 < 1e-8 元）。",
        "所有价格若使用内置分时电价预设或合成现货序列均为模型演示数据；增容报价单位为元/Wh（1 kWh = 1000 Wh），结果仅作技术经济测算参考，不构成采购报价建议。",
    ]

    return AugmentationResult(
        params=p,
        baseline_metrics=dict(base_res.metrics),
        summary=summary,
        candidates_df=cand_df,
        profile_df=profile_df,
        best_yearly_df=best_yearly,
        break_even_curve_df=be_curve_df,
        assumptions=assumptions,
    )


def _cumulative_at_yearly_times(cashflow_df: pd.DataFrame, yearly_times: pd.Series) -> list[float]:
    ts = cashflow_df["time_years"].to_numpy(dtype=float)
    cf = cashflow_df["cash_flow_yuan"].to_numpy(dtype=float)
    out: list[float] = []
    for t in yearly_times.to_numpy(dtype=float):
        out.append(float(np.sum(cf[ts <= t + 1e-9])))
    return out


def _cumulative_disc_at_yearly_times(cashflow_df: pd.DataFrame, yearly_times: pd.Series, disc_rate: float) -> list[float]:
    ts = cashflow_df["time_years"].to_numpy(dtype=float)
    dcf = cashflow_df["cash_flow_yuan"].to_numpy(dtype=float) * np.power(1.0 + disc_rate, -ts)
    out: list[float] = []
    for t in yearly_times.to_numpy(dtype=float):
        out.append(float(np.sum(dcf[ts <= t + 1e-9])))
    return out
