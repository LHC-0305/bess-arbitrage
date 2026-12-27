"""储能容量 × 放电时长（额定功率）配比寻优（Sizing Scan）。

核心思想：对每一个候选 ``(额定容量 E, 放电时长 T)`` 组合，额定功率 ``P = E / T``，
**完整重跑全年逐时仿真与全周期现金流**（不能按比例外推，因为 SOC 窗口、功率上限、日循环预算、
防逆流负荷上限、月度需量削减上限和容量电价都会随 E、P 非线性变化）。

输出两组典型最优点供工程决策参考：
- ``best_by_npv``：全投资税前净现值 NPV 最大的方案（股东价值最大化，通常偏好较大规模）；
- ``best_by_irr``：全投资税前 IRR 最大的方案（资金使用效率优先，常出现在较小规模）。
若两点不重合，直观展示边际收益递减带来的“IRR 最优 ≠ NPV 最优”规律。
"""

from __future__ import annotations

import math
import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from .exceptions import ConfigValidationError
from .models import SimulationConfig
from .simulation import simulate_project

SIZING_COLUMNS: tuple[str, ...] = (
    "candidate_index",
    "nominal_capacity_kwh",
    "power_kw",
    "duration_hours",
    "c_rate",
    "capex_total_yuan",
    "irr",
    "npv_yuan",
    "static_payback_years",
    "discounted_payback_years",
    "first_year_gross_arbitrage_yuan",
    "first_year_demand_savings_yuan",
    "first_year_net_cash_flow_yuan",
    "first_year_equivalent_cycles",
    "npv_per_kwh_yuan",
    "is_baseline",
)


def _clean_positive_list(name: str, values: Sequence[float] | None, defaults: Sequence[float]) -> list[float]:
    seq = list(values) if values is not None else list(defaults)
    if not seq:
        raise ConfigValidationError(f"{name} 候选列表不能为空")
    cleaned: list[float] = []
    for v in seq:
        fv = float(v)
        if not math.isfinite(fv) or fv <= 0:
            raise ConfigValidationError(f"{name} 中每个取值都必须是正数，收到：{v!r}")
        if fv not in cleaned:
            cleaned.append(fv)
    return cleaned


def default_sizing_grid(config: SimulationConfig) -> tuple[list[float], list[float]]:
    """基于基准容量生成默认候选容量列表与放电时长列表（小时）。"""
    e0 = float(config.battery.nominal_capacity_kwh)
    t0 = e0 / float(config.battery.power_kw)
    # 容量围绕基准 [0.5, 0.75, 1.0, 1.5, 2.0] 倍，取整到 1 kWh 以上美观值
    caps = sorted({round(e0 * m, 3) for m in (0.5, 0.75, 1.0, 1.5, 2.0)})
    # 时长围绕基准 [0.5T, 0.75T, 1.0T, 1.5T]（例如 2h 系统 -> 1h / 1.5h / 2h / 3h）
    durations = sorted({round(t0 * m, 4) for m in (0.5, 0.75, 1.0, 1.5)})
    return caps, durations


def sizing_scan(
    config: SimulationConfig,
    capacities_kwh: Sequence[float] | None = None,
    duration_hours: Sequence[float] | None = None,
    *,
    max_workers: int | None = None,
) -> pd.DataFrame:
    """扫描候选容量与放电时长组合，返回逐候选完整仿真指标表。

    参数：
    - ``config``：基准配置（候选通过 ``clone_with`` 替换 ``battery.nominal_capacity_kwh`` 与 ``battery.power_kw``）。
      初始投资 CAPEX 随容量（`E×1000×单价`）变化，运维与残值按各自 CAPEX 重新计算；
      循环寿命与日历 SOH 参数沿用基准配置。
    - ``capacities_kwh``：候选额定容量（kWh）列表；不填时使用 ``default_sizing_grid``。
    - ``duration_hours``：候选额定放电时长 T（h，P = E/T）列表；不填时使用 ``default_sizing_grid``。
    - ``max_workers``：外层候选并行度（默认取 CPU 核数与 4 的较小值；内层单配置强制 ``max_workers=1`` 防嵌套过量线程）。

    注：若候选 ``(E_base, P_base)`` 不在网格内，会自动把基准配置补进第一行并标记 ``is_baseline=True``，
    方便与最优点直接对比。
    """
    caps = _clean_positive_list("额定容量 capacities_kwh", capacities_kwh, default_sizing_grid(config)[0])
    durs = _clean_positive_list("放电时长 duration_hours", duration_hours, default_sizing_grid(config)[1])

    e0 = float(config.battery.nominal_capacity_kwh)
    p0 = float(config.battery.power_kw)

    combos: list[tuple[float, float, bool]] = [(e0, p0, True)]
    for e in caps:
        for t in durs:
            p = e / t
            if abs(e - e0) < 1e-9 and abs(p - p0) < 1e-9:
                continue
            combos.append((e, p, False))

    def _run_one(item: tuple[int, tuple[float, float, bool]]) -> dict:
        idx, (e, p, is_base) = item
        dur = e / p
        if is_base:
            cfg_i = config
        else:
            # BatteryParams 允许 power_kw 正数，需限制极端不合理的数值由模型自身校验
            cfg_i = config.clone_with(battery={"nominal_capacity_kwh": e, "power_kw": p})
        res = simulate_project(cfg_i, keep_hourly=False, max_workers=1)
        m = res.metrics
        return {
            "candidate_index": idx,
            "nominal_capacity_kwh": e,
            "power_kw": p,
            "duration_hours": dur,
            "c_rate": p / e,
            "capex_total_yuan": float(m["capex_total_yuan"]),
            "irr": float(m["irr"]) if m["irr"] is not None else np.nan,
            "npv_yuan": float(m["npv_yuan"]) if m["npv_yuan"] is not None else np.nan,
            "static_payback_years": float(m["static_payback_years"]) if m["static_payback_years"] is not None else np.nan,
            "discounted_payback_years": float(m["discounted_payback_years"]) if m["discounted_payback_years"] is not None else np.nan,
            "first_year_gross_arbitrage_yuan": float(m["first_year_gross_arbitrage_yuan"]),
            "first_year_demand_savings_yuan": float(m["first_year_demand_savings_yuan"]),
            "first_year_net_cash_flow_yuan": float(m["first_year_net_cash_flow_yuan"]),
            "first_year_equivalent_cycles": float(m["first_year_equivalent_cycles"]),
            "npv_per_kwh_yuan": float(m["npv_yuan"]) / e if m["npv_yuan"] is not None else np.nan,
            "is_baseline": is_base,
        }

    workers = max_workers if max_workers is not None else min(2, os.cpu_count() or 2)
    if workers > 1 and len(combos) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            rows = list(executor.map(_run_one, list(enumerate(combos))))
    else:
        rows = [_run_one(item) for item in enumerate(combos)]

    return pd.DataFrame(rows, columns=list(SIZING_COLUMNS))


def best_sizing_rows(df: pd.DataFrame) -> dict[str, pd.Series | None]:
    """从配比扫描结果表中提取基准方案、NPV 最优方案与 IRR 最优方案（平局取 CAPEX 较小者）。"""
    if df is None or len(df) == 0:
        return {"baseline": None, "best_by_npv": None, "best_by_irr": None}
    base = df.loc[df["is_baseline"]]
    base_row = base.iloc[0] if len(base) else df.iloc[0]

    valid_npv = df.dropna(subset=["npv_yuan"]).sort_values(["npv_yuan", "capex_total_yuan"], ascending=[False, True])
    valid_irr = df.dropna(subset=["irr"]).sort_values(["irr", "capex_total_yuan"], ascending=[False, True])
    return {
        "baseline": base_row,
        "best_by_npv": valid_npv.iloc[0] if len(valid_npv) else None,
        "best_by_irr": valid_irr.iloc[0] if len(valid_irr) else None,
    }
