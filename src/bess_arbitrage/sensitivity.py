"""敏感性分析：单因素曲线、双因素热力图与龙卷风图数据。

设计要点：
- 系统单价（元/Wh）只影响 CAPEX、运维费与残值，不改变最优充放电策略。因此单价敏感性通过
  ``evaluate_financials`` 直接复用已完成的逐年物理仿真结果，属于**精确重算**而非近似缩放。
- 价差倍数通过 ``scale_price_spread`` 作用于电价曲线，需要重新调度求解，各情景间相互独立，
  采用受控线程池并行计算（内部单年仿真不再嵌套开线程，避免 CPU 过度争抢）。
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import numpy as np
import pandas as pd

from .models import SimulationConfig
from .simulation import evaluate_financials, simulate_project

SUPPORTED_FACTORS = ("spread", "unit_cost", "degradation", "efficiency", "cycles_per_day")

FACTOR_META: dict[str, tuple[str, str]] = {
    "spread": ("峰谷价差倍数", "倍"),
    "unit_cost": ("系统单价", "元/Wh"),
    "degradation": ("年容量衰减率", "小数"),
    "efficiency": ("往返效率 RTE", "小数"),
    "cycles_per_day": ("每日最大等效循环次数", "次/天"),
}

_RESULT_COLUMNS = [
    "factor",
    "value",
    "is_baseline",
    "capex_total_yuan",
    "irr",
    "npv_yuan",
    "static_payback_years",
    "discounted_payback_years",
    "first_year_gross_arbitrage_yuan",
    "first_year_net_cash_flow_yuan",
    "avg_annual_equivalent_cycles",
]


def _check_factor(factor: str) -> None:
    if factor not in SUPPORTED_FACTORS:
        raise ValueError(f"不支持的敏感性因素 {factor!r}，可选：{SUPPORTED_FACTORS}")


def baseline_factor_value(config: SimulationConfig, factor: str) -> float:
    """返回某因素在当前配置中的基准值。"""
    _check_factor(factor)
    if factor == "spread":
        return 1.0
    if factor == "unit_cost":
        return config.financial.unit_cost_yuan_per_wh
    if factor == "degradation":
        return config.battery.annual_degradation_rate
    if factor == "efficiency":
        return config.battery.round_trip_efficiency
    return config.dispatch.max_cycles_per_day


def default_factor_values(config: SimulationConfig, factor: str, count: int = 5) -> list[float]:
    """围绕基准值生成默认敏感性采样点（尽量包含基准值）。"""
    _check_factor(factor)
    if count < 3:
        raise ValueError("采样点数 count 至少为 3")
    base = baseline_factor_value(config, factor)
    if factor == "spread":
        values = np.clip(1.0 + np.linspace(-0.4, 0.4, count), 0.0, None)
        decimals = 4
    elif factor == "unit_cost":
        values = base * np.linspace(0.8, 1.2, count)
        decimals = 4
    elif factor == "degradation":
        values = np.clip(base + np.linspace(-0.02, 0.02, count), 0.0, 0.4)
        decimals = 5
    elif factor == "efficiency":
        values = np.clip(base + np.linspace(-0.05, 0.05, count), 0.3, 1.0)
        decimals = 5
    else:
        values = np.clip(base + np.linspace(-1.0, 1.0, count), 0.1, 10.0)
        decimals = 4

    rounded = [round(float(v), decimals) for v in values]
    mid = count // 2
    if count % 2 == 1 and not any(np.isclose(v, base, rtol=1e-9, atol=1e-9) for v in rounded):
        rounded[mid] = round(base, decimals)
    return sorted(set(rounded))


def _validate_factor_values(factor: str, values: list[float]) -> list[float]:
    if not values:
        raise ValueError("敏感性取值列表 values 不能为空")
    cleaned = sorted({round(float(v), 10) for v in values})
    for v in cleaned:
        if not np.isfinite(v):
            raise ValueError(f"因素 {factor} 包含非有限数值：{v}")
        if factor in {"spread", "unit_cost"} and v < 0:
            raise ValueError(f"因素 {factor} 不能为负：{v}")
        if factor == "degradation" and not (0 <= v < 0.5):
            raise ValueError(f"衰减率须在 [0, 0.5) 之间，收到 {v}")
        if factor == "efficiency" and not (0 < v <= 1.0):
            raise ValueError(f"往返效率须在 (0, 1] 之间，收到 {v}")
        if factor == "cycles_per_day" and not (0 < v <= 10.0):
            raise ValueError(f"每日最大循环次数须在 (0, 10] 之间，收到 {v}")
    return cleaned


def _config_for_factor(config: SimulationConfig, factor: str, value: float) -> SimulationConfig:
    if factor == "unit_cost":
        return config.clone_with(financial={"unit_cost_yuan_per_wh": value})
    if factor == "degradation":
        return config.clone_with(battery={"annual_degradation_rate": value})
    if factor == "efficiency":
        return config.clone_with(battery={"round_trip_efficiency": value})
    if factor == "cycles_per_day":
        return config.clone_with(dispatch={"max_cycles_per_day": value})
    return config


def _simulate_factor_value(config: SimulationConfig, factor: str, value: float) -> dict[str, Any]:
    cfg = _config_for_factor(config, factor, value)
    spread = value if factor == "spread" else 1.0
    res = simulate_project(cfg, spread_multiplier=spread, keep_hourly=False, max_workers=1)
    return res.metrics


def _metrics_row(factor: str, value: float, baseline: float, m: dict[str, Any]) -> dict[str, Any]:
    return {
        "factor": factor,
        "value": float(value),
        "is_baseline": bool(np.isclose(value, baseline, rtol=1e-7, atol=1e-9)),
        "capex_total_yuan": m["capex_total_yuan"],
        "irr": m["irr"],
        "npv_yuan": m["npv_yuan"],
        "static_payback_years": m["static_payback_years"],
        "discounted_payback_years": m["discounted_payback_years"],
        "first_year_gross_arbitrage_yuan": m["first_year_gross_arbitrage_yuan"],
        "first_year_net_cash_flow_yuan": m["first_year_net_cash_flow_yuan"],
        "avg_annual_equivalent_cycles": m["avg_annual_equivalent_cycles"],
    }


def one_way_sensitivity(
    config: SimulationConfig,
    factor: str,
    values: list[float] | tuple[float, ...] | None = None,
) -> pd.DataFrame:
    """单因素敏感性分析，返回按因素取值升序排列的整洁数据表。"""
    _check_factor(factor)
    vals = _validate_factor_values(
        factor, list(values) if values is not None else default_factor_values(config, factor)
    )
    base = baseline_factor_value(config, factor)

    if factor == "unit_cost":
        # 单价不改变物理调度，只改变 CAPEX、O&M 与残值：一次仿真，多次精确财务重算
        base_res = simulate_project(config, keep_hourly=False, max_workers=1)
        rows = []
        for v in vals:
            cfg_v = _config_for_factor(config, factor, v)
            ev = evaluate_financials(base_res.operations, cfg_v)
            rows.append(_metrics_row(factor, v, base, ev.metrics))
        return pd.DataFrame(rows, columns=_RESULT_COLUMNS)

    with ThreadPoolExecutor(max_workers=min(2, len(vals))) as executor:
        metrics_list = list(executor.map(lambda v: _simulate_factor_value(config, factor, v), vals))

    rows = [_metrics_row(factor, v, base, m) for v, m in zip(vals, metrics_list, strict=True)]
    return pd.DataFrame(rows, columns=_RESULT_COLUMNS)


def two_way_sensitivity(
    config: SimulationConfig,
    row_factor: str,
    row_values: list[float] | tuple[float, ...],
    col_factor: str,
    col_values: list[float] | tuple[float, ...],
) -> pd.DataFrame:
    """双因素敏感性分析，返回整洁表（含 row_value、col_value 及各财务指标列）。"""
    _check_factor(row_factor)
    _check_factor(col_factor)
    if row_factor == col_factor:
        raise ValueError("双因素敏感性分析的两个因素不能相同")
    r_vals = _validate_factor_values(row_factor, list(row_values))
    c_vals = _validate_factor_values(col_factor, list(col_values))
    r_base = baseline_factor_value(config, row_factor)
    c_base = baseline_factor_value(config, col_factor)

    rows: list[dict[str, Any]] = []

    def append_row(rv: float, cv: float, m: dict[str, Any]) -> None:
        rows.append(
            {
                "row_factor": row_factor,
                "col_factor": col_factor,
                "row_value": rv,
                "col_value": cv,
                "is_baseline": bool(
                    np.isclose(rv, r_base, rtol=1e-7, atol=1e-9)
                    and np.isclose(cv, c_base, rtol=1e-7, atol=1e-9)
                ),
                "irr": m["irr"],
                "npv_yuan": m["npv_yuan"],
                "static_payback_years": m["static_payback_years"],
                "discounted_payback_years": m["discounted_payback_years"],
            }
        )

    if row_factor == "unit_cost" or col_factor == "unit_cost":
        non_cost_factor = col_factor if row_factor == "unit_cost" else row_factor
        non_cost_vals = c_vals if row_factor == "unit_cost" else r_vals

        def job(ncv: float) -> list[tuple[float, float, dict[str, Any]]]:
            fixed_cfg = _config_for_factor(config, non_cost_factor, ncv)
            spread = ncv if non_cost_factor == "spread" else 1.0
            base_res = simulate_project(fixed_cfg, spread_multiplier=spread, keep_hourly=False, max_workers=1)
            local: list[tuple[float, float, dict[str, Any]]] = []
            unit_cost_vals = r_vals if row_factor == "unit_cost" else c_vals
            for ucv in unit_cost_vals:
                cfg_u = base_res.config.clone_with(financial={"unit_cost_yuan_per_wh": ucv})
                ev = evaluate_financials(base_res.operations, cfg_u)
                rv, cv = (ucv, ncv) if row_factor == "unit_cost" else (ncv, ucv)
                local.append((rv, cv, ev.metrics))
            return local

        with ThreadPoolExecutor(max_workers=min(2, len(non_cost_vals))) as executor:
            nested = list(executor.map(job, non_cost_vals))
        for group in nested:
            for rv, cv, m in group:
                append_row(rv, cv, m)
    else:
        combos = [(rv, cv) for rv in r_vals for cv in c_vals]

        def sim_job(pair: tuple[float, float]) -> tuple[float, float, dict[str, Any]]:
            rv, cv = pair
            cfg = _config_for_factor(config, row_factor, rv)
            cfg = _config_for_factor(cfg, col_factor, cv)
            spread = rv if row_factor == "spread" else (cv if col_factor == "spread" else 1.0)
            res = simulate_project(cfg, spread_multiplier=spread, keep_hourly=False, max_workers=1)
            return rv, cv, res.metrics

        with ThreadPoolExecutor(max_workers=min(2, len(combos))) as executor:
            for rv, cv, m in executor.map(sim_job, combos):
                append_row(rv, cv, m)

    out = pd.DataFrame(rows)
    return out.sort_values(["row_value", "col_value"]).reset_index(drop=True)


def pivot_sensitivity(tidy_df: pd.DataFrame, metric: str = "irr") -> pd.DataFrame:
    """把 ``two_way_sensitivity`` 的整洁结果透视成热力图矩阵（行 row_value，列 col_value）。"""
    if metric not in {"irr", "npv_yuan", "static_payback_years", "discounted_payback_years"}:
        raise ValueError(f"不支持的透视指标：{metric}")
    pivot = tidy_df.pivot(index="row_value", columns="col_value", values=metric)
    return pivot.sort_index().sort_index(axis=1)


def build_tornado_table(
    one_way_results: dict[str, pd.DataFrame],
    metric: str = "irr",
) -> pd.DataFrame:
    """汇总多个单因素结果生成龙卷风图数据，按影响幅度排序（绘图自下而上由大到小）。"""
    rows: list[dict[str, Any]] = []
    for factor, df in one_way_results.items():
        _check_factor(factor)
        valid = df.dropna(subset=[metric])
        if valid.empty:
            continue
        base_rows = df.loc[df["is_baseline"], metric].dropna()
        baseline_val = float(base_rows.iloc[0]) if len(base_rows) else float(valid[metric].mean())
        low = float(valid[metric].min())
        high = float(valid[metric].max())
        label, _ = FACTOR_META[factor]
        rows.append(
            {
                "factor": factor,
                "label": label,
                "low": low,
                "high": high,
                "baseline": baseline_val,
                "swing": abs(high - low),
            }
        )
    if not rows:
        return pd.DataFrame(columns=["factor", "label", "low", "high", "baseline", "swing"])
    return pd.DataFrame(rows).sort_values("swing", ascending=True).reset_index(drop=True)
