"""PCS 功率独立计价 CAPEX 与「容量 × 功率」二维全仿真寻优模块（v0.4.0 新增）。

解决主模型及 v0.2/v0.3 容量寻优中的一个重要工程简化：``CAPEX = 容量(kWh) × 单位成本(元/Wh)`` 默认了
功率（PCS，kW）成本随容量等比例变化，等价于“加大功率不要钱”。真实储能电站初始投资由三部分组成：

1. 电池直流侧投资：``C_batt = E(kWh) × 1000 × 电池单价(元/Wh)``；
2. PCS 交流功率变换设备投资：``C_pcs = P(kW) × 1000 × PCS单价(元/W)``；
3. 升压并网、EMS、土建安装等固定场站投资 ``C_fixed``（元/站）。

因此总投资为 ``CAPEX(E, P) = C_batt + C_pcs + C_fixed``。本模块对每个候选 ``(E, P)`` 组合直接调用
原生物理引擎 ``run_physical_simulation`` 完整求解各年 LP/规则调度，绝不使用线性插值替代；随后通过
``run_project_from_physical`` 在同一物理调度轨迹上精确评估两种成本口径：

- PCS 分离计价口径：每个候选点真实按 ``CAPEX(E, P)`` 计设备投资、运维费与残值；
- 纯 kWh 线性计价反事实口径：按“基准参考点总投资相同”的等效单价 ``u_lin = CAPEX(E0, P0) / (E0×1000)``
  对所有候选点只按 kWh 线性计价（即传统模型会看到的收益），复用同一份 ``PhysicalRun`` 毫秒级精确重算，
  零额外 LP 求解。

由此可量化：若决策者按传统纯 kWh 模型选定容量与功率，而工程结算必须支付 PCS 功率成本时，会遭受多少
NPV 错配损失（``best_pcs_cost_npv - npv_of_linear_choice_under_pcs_cost``），以及 Pareto 非劣容量功率前沿。
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import (
    PhysicalRun,
    run_physical_simulation,
    run_project_from_physical,
)

MAX_GRID_CANDIDATES = 100


@dataclass(frozen=True)
class PowerCapexParams:
    """电池容量、PCS 功率与固定场站三部分独立初始成本参数。

    Attributes:
        battery_unit_cost_yuan_per_wh: 电池直流侧单位容量成本（元/Wh），默认 0.60（演示参数）。
        pcs_unit_cost_yuan_per_w: PCS 单位功率成本（元/W），默认 0.24（演示参数）。
        fixed_station_cost_yuan: 升压并网、EMS、土建安装等固定场站投资（元/站），默认 130,000（演示参数）。
            按默认参数，在基准点 E=1000 kWh、P=500 kW 处总投资 = 60 万 + 12 万 + 13 万 = 85.00 万元，
            与主模型 0.85 元/Wh × 1000 kWh 的初始总投资完全锚定。
    """

    battery_unit_cost_yuan_per_wh: float = 0.60
    pcs_unit_cost_yuan_per_w: float = 0.24
    fixed_station_cost_yuan: float = 130_000.0

    def __post_init__(self) -> None:
        for name, val, upper in (
            ("battery_unit_cost_yuan_per_wh", self.battery_unit_cost_yuan_per_wh, 10.0),
            ("pcs_unit_cost_yuan_per_w", self.pcs_unit_cost_yuan_per_w, 20.0),
            ("fixed_station_cost_yuan", self.fixed_station_cost_yuan, 1e9),
        ):
            v = float(val)
            if not np.isfinite(v) or v < 0 or v > upper:
                raise ValueError(f"{name} 须为 [0, {upper:g}] 内的有限数值，收到：{val!r}")
        if self.battery_unit_cost_yuan_per_wh + self.pcs_unit_cost_yuan_per_w <= 0 and self.fixed_station_cost_yuan <= 0:
            raise ValueError("三部分成本不能同时为 0（否则 CAPEX 为 0，IRR/NPV 无经济意义）")

    def capex_yuan(self, capacity_kwh: float, power_kw: float) -> float:
        """计算给定容量(kWh)与功率(kW)下的初始总投资（元）。"""
        e = float(capacity_kwh)
        p = float(power_kw)
        if not np.isfinite(e) or e <= 0 or not np.isfinite(p) or p <= 0:
            raise ValueError(f"容量与功率必须为正有限数，收到 E={capacity_kwh!r}, P={power_kw!r}")
        _ = (e, p)  # 合法性校验由 cost_breakdown_yuan 内部统一执行
        return self.cost_breakdown_yuan(capacity_kwh, power_kw)["total_capex_yuan"]

    def cost_breakdown_yuan(self, capacity_kwh: float, power_kw: float) -> dict[str, float]:
        """返回电池、PCS、固定场站分项及合计初始投资（元）。"""
        e = float(capacity_kwh)
        p = float(power_kw)
        if not np.isfinite(e) or e <= 0 or not np.isfinite(p) or p <= 0:
            raise ValueError(f"容量与功率必须为正有限数，收到 E={capacity_kwh!r}, P={power_kw!r}")
        c_batt = e * 1000.0 * float(self.battery_unit_cost_yuan_per_wh)
        c_pcs = p * 1000.0 * float(self.pcs_unit_cost_yuan_per_w)
        c_fix = float(self.fixed_station_cost_yuan)
        return {
            "battery_capex_yuan": c_batt,
            "pcs_capex_yuan": c_pcs,
            "fixed_station_yuan": c_fix,
            "total_capex_yuan": c_batt + c_pcs + c_fix,
        }


def default_capacity_power_grid(config: SimulationConfig) -> tuple[list[float], list[float]]:
    """围绕基准配置容量与功率生成默认 4×4 候选网格（升序去重且严格为正）。"""
    base_e = float(config.battery.nominal_capacity_kwh)
    base_p = float(config.battery.power_kw)
    caps = sorted({float(round(base_e * ratio, 4)) for ratio in (0.5, 1.0, 1.5, 2.0) if base_e * ratio > 0})
    pws = sorted({float(round(base_p * ratio, 4)) for ratio in (0.5, 1.0, 1.5, 2.0) if base_p * ratio > 0})
    return caps, pws


@dataclass
class TwoDimensionalSizingResult:
    """二维容量×功率寻优完整输出。"""

    cost_params: PowerCapexParams
    equivalent_linear_unit_cost: float
    grid_df: pd.DataFrame
    best_pcs_npv: dict[str, float]
    best_linear_npv: dict[str, float]
    metrics: dict[str, float | int | bool | None]
    assumptions: list[str] = field(default_factory=list)


def _validate_positive_grid(values: Sequence[float], name: str) -> list[float]:
    vals = [float(v) for v in values]
    if not vals:
        raise ValueError(f"{name} 候选列表不能为空")
    if len(vals) > 30:
        raise ValueError(f"{name} 候选数量过多（{len(vals)} > 30），请控制单维网格规模")
    for v in vals:
        if not np.isfinite(v) or v <= 0:
            raise ValueError(f"{name} 候选值必须全部为正有限数，收到：{v!r}")
    if len(set(vals)) != len(vals):
        raise ValueError(f"{name} 候选列表存在重复值：{vals}")
    return sorted(vals)


def anchor_power_capex_to_config(
    config: SimulationConfig,
    *,
    pcs_unit_cost_yuan_per_w: float = 0.22,
    fixed_station_cost_yuan: float = 150_000.0,
) -> PowerCapexParams:
    """构造在基准配置 ``(E0, P0)`` 处总投资严格等于原配置总投资的 PCS 分离成本参数。

    用途：消除“寻优页基准点总投资”与“测算总览页基准 CAPEX”不一致的问题。给定行业常见 PCS 单价
    （默认 0.22 元/W）与固定场站投资（默认 15 万元），反解电芯/电池舱单价，使得：

        电池单价 × E0 × 1000 + PCS 单价 × P0 × 1000 + 固定场站投资 = config.financial.capex_total_yuan(E0)。

    例：预设一 ``E0=1000 kWh, P0=500 kW``、基准总投资 105 万元，取 PCS=0.22 元/W（PCS 成本 11 万元）时，
    电池单价反解为 ``(1050000 − 110000 − 150000) / 1000000 = 0.79 元/Wh``，锚定点 IRR 与主模型完全一致。

    Args:
        config: 基准仿真配置（用于读取 E0、P0 与总投资口径）。
        pcs_unit_cost_yuan_per_w: PCS 额定功率单价（元/W），建议区间 0.15–0.35。
        fixed_station_cost_yuan: 固定场站、并网及土建投资（元），与容量/功率无关。

    Returns:
        ``PowerCapexParams``，保证在基准 ``(E0, P0)`` 点处总投资与 ``config`` 原生 CAPEX 完全相等。

    Raises:
        ValueError: 当固定投资与 PCS 成本之和超过基准总投资（导致反解出的电池单价非正）时抛出，并给出调整建议。
    """
    e0 = float(config.battery.nominal_capacity_kwh)
    p0 = float(config.battery.power_kw)
    target_total = float(config.financial.capex_total_yuan(e0))
    pcs_cost = float(pcs_unit_cost_yuan_per_w) * p0 * 1000.0
    rem = target_total - pcs_cost - float(fixed_station_cost_yuan)
    battery_unit_cost = rem / (e0 * 1000.0)
    if battery_unit_cost <= 0.0:
        raise ValueError(
            f"固定场站投资({fixed_station_cost_yuan:,.0f}元) + PCS成本({pcs_cost:,.0f}元) 已 ≥ 基准总投资({target_total:,.0f}元)，"
            "请调小固定投资或 PCS 单价后再锚定。"
        )
    # 保留 10 位小数消除反解浮点尾差（对总价影响 < 0.01 元）
    cp = PowerCapexParams(
        battery_unit_cost_yuan_per_wh=round(battery_unit_cost, 10),
        pcs_unit_cost_yuan_per_w=float(pcs_unit_cost_yuan_per_w),
        fixed_station_cost_yuan=float(fixed_station_cost_yuan),
    )
    return cp


def scan_capacity_power_grid(
    config: SimulationConfig,
    capacities_kwh: Sequence[float] | None = None,
    powers_kw: Sequence[float] | None = None,
    *,
    cost_params: PowerCapexParams | None = None,
    max_workers: int | None = 2,
) -> TwoDimensionalSizingResult:
    """执行「容量(kWh) × 功率(kW)」二维笛卡尔网格全仿真寻优及双成本口径反事实对比。

    Args:
        config: 基准仿真配置（提供电价、负荷、电池效率/衰减、财务费率与项目年限等条件）。
        capacities_kwh: 候选额定容量序列（kWh）；默认取基准容量的 0.5/1.0/1.5/2.0 倍四档。
        powers_kw: 候选额定功率序列（kW）；默认取基准功率的 0.5/1.0/1.5/2.0 倍四档。
        cost_params: PCS 分离成本参数；默认 ``PowerCapexParams()``（在 1000kWh/500kW 锚定 85 万元）。
        max_workers: 外层候选并行进程线程数（内层单年求解固定单线程，避免 2 核机器超订），建议 1 或 2。

    Returns:
        ``TwoDimensionalSizingResult``，含逐候选指标、双口径最优解、Pareto 前沿与错配损失指标。
    """
    cp = cost_params or PowerCapexParams()
    default_caps, default_pws = default_capacity_power_grid(config)
    caps = _validate_positive_grid(capacities_kwh if capacities_kwh is not None else default_caps, "容量(kWh)")
    pws = _validate_positive_grid(powers_kw if powers_kw is not None else default_pws, "功率(kW)")
    if len(caps) * len(pws) > MAX_GRID_CANDIDATES:
        raise ValueError(f"二维网格候选总数 {len(caps) * len(pws)} 超过上限 {MAX_GRID_CANDIDATES}，请缩减网格")

    # 锚定基准配置的 (E0, P0) 使纯 kWh 线性计价口径在参考点与 PCS 分离口径 CAPEX 完全一致
    base_e = float(config.battery.nominal_capacity_kwh)
    base_p = float(config.battery.power_kw)
    ref_capex = cp.capex_yuan(base_e, base_p)
    linear_unit_cost = ref_capex / (base_e * 1000.0)

    pairs = [(e, p) for e in caps for p in pws]

    def _build_configs(e: float, p: float) -> tuple[SimulationConfig, SimulationConfig, dict[str, float]]:
        breakdown = cp.cost_breakdown_yuan(e, p)
        pcs_capex = breakdown["total_capex_yuan"]
        pcs_unit_cost = pcs_capex / (e * 1000.0)
        # 清零 additional_capex_yuan，由精确 unit_cost_yuan_per_wh 承载全部 CAPEX(E, P)
        common_batt = {"nominal_capacity_kwh": e, "power_kw": p}
        cfg_pcs = config.clone_with(
            battery=common_batt,
            financial={"unit_cost_yuan_per_wh": pcs_unit_cost, "additional_capex_yuan": 0.0},
        )
        cfg_lin = config.clone_with(
            battery=common_batt,
            financial={"unit_cost_yuan_per_wh": linear_unit_cost, "additional_capex_yuan": 0.0},
        )
        return cfg_pcs, cfg_lin, breakdown

    pair_configs = [_build_configs(e, p) for e, p in pairs]

    # 内层 max_workers=1 顺序解各运行年，外层并行处理候选组合，匹配 2 核 CPU 最优吞吐
    def _run_one_physical(idx: int) -> PhysicalRun:
        cfg_pcs = pair_configs[idx][0]
        return run_physical_simulation(cfg_pcs, spread_multiplier=1.0, keep_hourly=False, max_workers=1)

    workers = max(1, min(int(max_workers or 1), 4, os.cpu_count() or 2, len(pairs)))
    if workers > 1 and len(pairs) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            physicals = list(executor.map(_run_one_physical, range(len(pairs))))
    else:
        physicals = [_run_one_physical(i) for i in range(len(pairs))]

    rows: list[dict[str, object]] = []
    for (e, p), (cfg_pcs, cfg_lin, breakdown), phys in zip(pairs, pair_configs, physicals, strict=True):
        res_pcs = run_project_from_physical(phys, cfg_pcs)
        res_lin = run_project_from_physical(phys, cfg_lin)
        capex_pcs = float(res_pcs.metrics["capex_total_yuan"])
        capex_lin = float(res_lin.metrics["capex_total_yuan"])
        # 精确自检：映射后的引擎 CAPEX 必须与三部分求和一致（浮点相对误差 < 1e-12）
        if not np.isclose(capex_pcs, breakdown["total_capex_yuan"], rtol=1e-12, atol=1e-6):
            raise RuntimeError(f"CAPEX 映射自检失败：E={e}, P={p}, 引擎={capex_pcs}, 公式={breakdown['total_capex_yuan']}")
        m_p = res_pcs.metrics
        m_l = res_lin.metrics
        rows.append(
            {
                "容量(kWh)": e,
                "功率(kW)": p,
                "储能时长(h)": e / p,
                "功率倍率(C)": p / e,
                "电池投资(元)": breakdown["battery_capex_yuan"],
                "PCS投资(元)": breakdown["pcs_capex_yuan"],
                "固定场站投资(元)": breakdown["fixed_station_yuan"],
                "PCS分离总投资(元)": capex_pcs,
                "纯线性总投资(元)": capex_lin,
                "首年毛收益(元)": float(m_p["first_year_total_gross_benefit_yuan"]),
                "首年等效循环(次)": float(m_p["first_year_equivalent_cycles"]),
                "PCS分离NPV(元)": float(m_p["npv_yuan"]),
                "PCS分离IRR": m_p["irr"],
                "PCS分离静态回收(年)": m_p["static_payback_years"],
                "纯线性NPV(元)": float(m_l["npv_yuan"]),
                "纯线性IRR": m_l["irr"],
                "纯线性静态回收(年)": m_l["static_payback_years"],
                "NPV口径差_分离减线性(元)": float(m_p["npv_yuan"]) - float(m_l["npv_yuan"]),
            }
        )

    grid_df = pd.DataFrame(rows)
    idx_pcs_best = int(grid_df["PCS分离NPV(元)"].idxmax())
    idx_lin_best = int(grid_df["纯线性NPV(元)"].idxmax())
    grid_df["PCS分离_NPV最优"] = False
    grid_df.loc[idx_pcs_best, "PCS分离_NPV最优"] = True
    grid_df["纯线性_NPV最优"] = False
    grid_df.loc[idx_lin_best, "纯线性_NPV最优"] = True

    # Pareto 非劣前沿：不存在另一点 CAPEX 不更高且 NPV 不更低（至少一项严格更优）
    capex_vals = grid_df["PCS分离总投资(元)"].to_numpy(dtype=float)
    npv_vals = grid_df["PCS分离NPV(元)"].to_numpy(dtype=float)
    pareto_flags = []
    for i in range(len(grid_df)):
        dominated = False
        for j in range(len(grid_df)):
            if i == j:
                continue
            no_worse = capex_vals[j] <= capex_vals[i] + 1e-6 and npv_vals[j] >= npv_vals[i] - 1e-6
            strictly_better = capex_vals[j] < capex_vals[i] - 1e-6 or npv_vals[j] > npv_vals[i] + 1e-6
            if no_worse and strictly_better:
                dominated = True
                break
        pareto_flags.append(not dominated)
    grid_df["CAPEX-NPV_Pareto前沿"] = pareto_flags

    best_p = grid_df.loc[idx_pcs_best]
    best_l = grid_df.loc[idx_lin_best]
    # 若按纯线性模型选出的 (E*, P*) 方案，实际发生 PCS 分离 CAPEX，可获得的 NPV
    npv_if_linear_choice_under_pcs_cost = float(best_l["PCS分离NPV(元)"])
    npv_best_pcs = float(best_p["PCS分离NPV(元)"])
    mismatch_loss = npv_best_pcs - npv_if_linear_choice_under_pcs_cost

    best_pcs_npv = {
        "capacity_kwh": float(best_p["容量(kWh)"]),
        "power_kw": float(best_p["功率(kW)"]),
        "duration_h": float(best_p["储能时长(h)"]),
        "capex_yuan": float(best_p["PCS分离总投资(元)"]),
        "npv_yuan": npv_best_pcs,
        "irr": None if pd.isna(best_p["PCS分离IRR"]) else float(best_p["PCS分离IRR"]),
    }
    best_linear_npv = {
        "capacity_kwh": float(best_l["容量(kWh)"]),
        "power_kw": float(best_l["功率(kW)"]),
        "duration_h": float(best_l["储能时长(h)"]),
        "linear_capex_yuan": float(best_l["纯线性总投资(元)"]),
        "pcs_capex_yuan": float(best_l["PCS分离总投资(元)"]),
        "npv_under_linear_yuan": float(best_l["纯线性NPV(元)"]),
        "npv_under_pcs_cost_yuan": npv_if_linear_choice_under_pcs_cost,
        "irr_under_pcs_cost": None if pd.isna(best_l["PCS分离IRR"]) else float(best_l["PCS分离IRR"]),
    }

    metrics: dict[str, float | int | bool | None] = {
        "n_candidates": len(grid_df),
        "equivalent_linear_unit_cost_yuan_per_wh": linear_unit_cost,
        "reference_capex_yuan": ref_capex,
        "best_pcs_npv_yuan": npv_best_pcs,
        "best_pcs_capacity_kwh": best_pcs_npv["capacity_kwh"],
        "best_pcs_power_kw": best_pcs_npv["power_kw"],
        "best_linear_criterion_capacity_kwh": best_linear_npv["capacity_kwh"],
        "best_linear_criterion_power_kw": best_linear_npv["power_kw"],
        "optimal_point_shifted": (
            abs(best_pcs_npv["capacity_kwh"] - best_linear_npv["capacity_kwh"]) > 1e-9
            or abs(best_pcs_npv["power_kw"] - best_linear_npv["power_kw"]) > 1e-9
        ),
        "linear_choice_pcs_cost_npv_yuan": npv_if_linear_choice_under_pcs_cost,
        "mismatch_npv_loss_yuan": mismatch_loss,
        "pareto_frontier_count": int(sum(pareto_flags)),
    }

    assumptions = [
        f"PCS 分离成本口径：电池 {cp.battery_unit_cost_yuan_per_wh:.4f} 元/Wh、PCS {cp.pcs_unit_cost_yuan_per_w:.4f} 元/W、固定场站 {cp.fixed_station_cost_yuan:,.2f} 元（演示参数，非特定厂家报价）。",
        f"纯线性计价反事实口径：单价锚定基准点 (E0={base_e:g} kWh, P0={base_p:g} kW) 的总投资 {ref_capex:,.2f} 元，等效单价 {linear_unit_cost:.6f} 元/Wh，对所有候选点按 kWh 线性计 CAPEX。",
        "每个 (E, P) 候选点均完整重跑各运行年原生 LP/规则调度（无插值近似）；同一物理轨迹通过 run_project_from_physical 精确复算两种财务口径，运维费与期末残值均随各口径总投资自动重算。",
        "错配损失 mismatch_npv_loss_yuan = PCS 成本下最优 NPV − 「纯线性口径选出的最优点在 PCS 成本下的真实 NPV」，衡量忽视 PCS 功率成本的机会成本（若最优点重合则可为 0）。",
    ]
    return TwoDimensionalSizingResult(
        cost_params=cp,
        equivalent_linear_unit_cost=linear_unit_cost,
        grid_df=grid_df,
        best_pcs_npv=best_pcs_npv,
        best_linear_npv=best_linear_npv,
        metrics=metrics,
        assumptions=assumptions,
    )
