"""联合风险预算寻优与价差结构稳健性核心模块（v0.6.0 深化增量，纯函数无隐藏随机性）。

方法定位（不吹“参数越调越强”，用严格样本内/样本外隔离检验调参增益）
------------------------------------------------------------------
1. **保费预算约束下的词典序选参**（`select_config_under_premium_budget`）：
   给定日保费预算 `budget_yuan_per_day`（相对原生 Safe 基准允许的最大日均收益让渡，元/日），
   可行集为 `{c : mean_daily(c) >= mean_daily_safe - budget}`。在可行集内按**词典序**选参：
   先最小化平均日前充电欠交割（若与最优值相差不超过 `shortfall_tol_kwh` 视为并列），
   并列时再最大化跨路径平均的“路径最差单日收益”，最后按候选 `key` 字典序兜底，保证结果唯一确定。
   相比加权打分 `w1*x1 + w2*x2`，词典序没有量纲混合与隐藏权重，任何预算档的选择都可手算复核。
2. **三目标 Pareto 非支配前沿**（`compute_pareto_frontier`）：最小化 `(欠交割, -日均收益, -最差日收益)`。
3. **现货峰谷价差重塑**（`apply_spread_multiplier`）：`p' = μ + m*(p - μ)`，数学上严格保证
   任意一日的峰谷价差变为基准的 `m` 倍（`max - min` 展开约去 μ），日前预测同倍率保持自洽；
   允许负电价（电力现货真实机制）不做非负截断，如实记录负价小时占比。
4. **物理可达性感知的需量目标筛选**（`evaluate_demand_ratio_reachability`）：用全知 `min_peak` LP
   给出的物理最低峰值下限 `D_phys_min` 判断候选比例 `r` 对应的目标 `r × D_no_bess` 是否可达，
   只把物理可达比例纳入候选推荐集（闭环解决默认 0.92 在连续三班下低于物理下限的问题）。

非预见性说明：本模块本身不执行任何交易；调参流程先只在样本内种子上计算并冻结参数映射，
样本外盲测仅读取冻结后的参数表，杜绝用盲测结果反向挑参。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import numpy as np

from bess_arbitrage.causal_market import PriceProcessData
from bess_arbitrage.mfr_econ_v2 import MFREconConfig


def default_spot_candidate_grid() -> dict[str, dict[str, Any]]:
    """默认现货层候选配置字典（key -> 策略描述与 MFREconConfig 参数；None 参数代表非 v2 基线）。

    返回顺序固定，便于抽样复现与跨机器一致比对。
    """
    return {
        "safe": {"kind": "safe", "label": "原生 DELIVER-Safe", "econ_cfg": None},
        "mfr_v1": {"kind": "mfr_v1", "label": "MFR v1（均匀斜率预放电）", "econ_cfg": None},
        "v2_l12_d2": {"kind": "mfr_v2", "label": "默认 v2 (L=12h, 死区=2kWh)", "econ_cfg": {"lookahead_hours": 12.0, "min_excess_kwh": 2.0}},
        "v2_l6_d2": {"kind": "mfr_v2", "label": "短前瞻 v2 (L=6h, 死区=2kWh)", "econ_cfg": {"lookahead_hours": 6.0, "min_excess_kwh": 2.0}},
        "v2_l18_d2": {"kind": "mfr_v2", "label": "长前瞻 v2 (L=18h, 死区=2kWh)", "econ_cfg": {"lookahead_hours": 18.0, "min_excess_kwh": 2.0}},
        "v2_l12_d0": {"kind": "mfr_v2", "label": "零死区灵敏限充 (L=12h, 死区=0)", "econ_cfg": {"lookahead_hours": 12.0, "min_excess_kwh": 0.0}},
        "v2_l12_d10": {"kind": "mfr_v2", "label": "宽死区低干预 (L=12h, 死区=10kWh)", "econ_cfg": {"lookahead_hours": 12.0, "min_excess_kwh": 10.0}},
        "v2_l8_d5": {"kind": "mfr_v2", "label": "中前瞻中死区 (L=8h, 死区=5kWh)", "econ_cfg": {"lookahead_hours": 8.0, "min_excess_kwh": 5.0}},
    }


def econ_cfg_from_key(key: str, grid: dict[str, dict[str, Any]] | None = None) -> MFREconConfig | None:
    """按候选 key 构造不可变 `MFREconConfig`（非 v2 返回 None）。"""
    g = grid or default_spot_candidate_grid()
    if key not in g:
        raise KeyError(f"未知候选配置 key：{key}")
    d = g[key]["econ_cfg"]
    return None if d is None else MFREconConfig(**d)


def apply_spread_multiplier(data: PriceProcessData, multiplier: float) -> PriceProcessData:
    """将价格序列围绕各自时间均值拉伸/压缩指定倍率，保持种子与天数不变。

    Parameters:
        data : 原始价格过程数据（合成/演示或外部输入序列）。
        multiplier : 严格正的价差倍率 `m`；`m=1` 返回数值完全相等的副本。

    Returns:
        重塑后的 `PriceProcessData`（`p_da, p_rt, p_da_hat` 同步按各自均值缩放，负电价原样保留）。
    """
    m = float(multiplier)
    if not np.isfinite(m) or m <= 0.0:
        raise ValueError(f"价差倍率必须为正有限数，收到 {multiplier}")

    def _scale(arr: np.ndarray) -> np.ndarray:
        a = np.asarray(arr, dtype=float)
        mu = float(np.mean(a))
        return mu + m * (a - mu)

    return replace(
        data,
        p_da=_scale(data.p_da),
        p_rt=_scale(data.p_rt),
        p_da_hat=_scale(data.p_da_hat),
        source_note=f"{data.source_note}｜价差倍率重塑 m={m:g}（演示实验变换，均值锚定、保留负电价）",
    )


def compute_daily_spread_kw_or_price(price: np.ndarray, steps_per_day: int) -> float:
    """计算每日 `max - min` 价差的跨日平均值（用于验证价差倍率恒等关系）。"""
    a = np.asarray(price, dtype=float)
    spd = int(steps_per_day)
    if spd <= 0 or a.size % spd != 0:
        raise ValueError("序列长度必须能被 steps_per_day 整除且 spd > 0")
    mat = a.reshape(-1, spd)
    return float(np.mean(mat.max(axis=1) - mat.min(axis=1)))


def select_config_under_premium_budget(
    candidates: list[dict[str, Any]],
    *,
    baseline_key: str,
    budget_yuan_per_day: float,
    shortfall_tol_kwh: float = 1.0,
) -> dict[str, Any]:
    """保费预算约束下的唯一确定性词典序选参。

    Parameters:
        candidates : 候选统计列表，每项至少含 `key`、`mean_daily_yuan`、
            `mean_charge_shortfall_kwh`、`mean_min_day_yuan`（后者越高越好）。
        baseline_key : 保费参照基线 key（通常取 `"safe"`），其日均收益作为预算扣减起点。
        budget_yuan_per_day : 允许的最大日均收益让渡（元/日，非负）；`budget=0` 表示只允许零保费或正收益配置。
        shortfall_tol_kwh : 欠交割并列容差（kWh）：欠交割高出最低值不超过此容差时视为并列，比最差日收益。
    """
    b = float(budget_yuan_per_day)
    if not np.isfinite(b) or b < 0.0:
        raise ValueError(f"保费预算须为非负有限数，收到 {budget_yuan_per_day}")
    if shortfall_tol_kwh < 0.0:
        raise ValueError("shortfall_tol_kwh 不能为负")
    by_key = {str(c["key"]): c for c in candidates}
    if baseline_key not in by_key:
        raise KeyError(f"候选列表缺少基线 {baseline_key}")
    base_mean = float(by_key[baseline_key]["mean_daily_yuan"])
    floor_mean = base_mean - b
    feasible = [c for c in candidates if float(c["mean_daily_yuan"]) >= floor_mean - 1e-9]
    budget_feasible = bool(feasible)
    pool = feasible if feasible else list(candidates)
    min_short = min(float(c["mean_charge_shortfall_kwh"]) for c in pool)
    near_best = [c for c in pool if float(c["mean_charge_shortfall_kwh"]) <= min_short + shortfall_tol_kwh]
    chosen = min(near_best, key=lambda c: (-float(c["mean_min_day_yuan"]), float(c["mean_charge_shortfall_kwh"]), str(c["key"])))
    sel_mean = float(chosen["mean_daily_yuan"])
    return {
        "selected_key": str(chosen["key"]),
        "budget_yuan_per_day": b,
        "baseline_key": str(baseline_key),
        "baseline_mean_daily_yuan": base_mean,
        "mean_daily_floor_yuan": floor_mean,
        "selected_mean_daily_yuan": sel_mean,
        "achieved_premium_vs_baseline_yuan_per_day": base_mean - sel_mean,
        "budget_respected": bool(sel_mean >= floor_mean - 1e-9),
        "budget_had_any_feasible_candidate": budget_feasible,
        "selected_shortfall_kwh": float(chosen["mean_charge_shortfall_kwh"]),
        "selected_mean_min_day_yuan": float(chosen["mean_min_day_yuan"]),
        "n_candidates": len(candidates),
        "n_feasible": len(feasible),
        "shortfall_tol_kwh": float(shortfall_tol_kwh),
    }


def compute_pareto_frontier(candidates: list[dict[str, Any]]) -> list[str]:
    """返回三目标 `(欠交割↓, 日均收益↑, 最差日收益↑)` 的非支配候选 key 列表（字典序排列保证确定性）。"""
    keys: list[str] = []
    for i, a in enumerate(candidates):
        dominated = False
        for j, b in enumerate(candidates):
            if i == j:
                continue
            no_worse = (
                float(b["mean_charge_shortfall_kwh"]) <= float(a["mean_charge_shortfall_kwh"]) + 1e-12
                and float(b["mean_daily_yuan"]) >= float(a["mean_daily_yuan"]) - 1e-12
                and float(b["mean_min_day_yuan"]) >= float(a["mean_min_day_yuan"]) - 1e-12
            )
            strictly = (
                float(b["mean_charge_shortfall_kwh"]) < float(a["mean_charge_shortfall_kwh"]) - 1e-12
                or float(b["mean_daily_yuan"]) > float(a["mean_daily_yuan"]) + 1e-12
                or float(b["mean_min_day_yuan"]) > float(a["mean_min_day_yuan"]) + 1e-12
            )
            if no_worse and strictly:
                dominated = True
                break
        if not dominated:
            keys.append(str(a["key"]))
    return sorted(keys)


def evaluate_demand_ratio_reachability(
    ratios: list[float] | tuple[float, ...],
    *,
    peak_no_bess_kw: float,
    phys_min_peak_kw: float,
    tol_kw: float = 1e-3,
) -> dict[str, Any]:
    """判断各需量目标比例相对全知物理最低峰值是否可达，并给出可达集内最低目标比例。

    `target_cap_kw(r) = r × peak_no_bess_kw`；当 `target_cap_kw >= phys_min_peak_kw - tol_kw` 时物理可达。
    """
    d0 = float(peak_no_bess_kw)
    dmin = float(phys_min_peak_kw)
    if d0 <= 0.0 or dmin <= 0.0:
        raise ValueError("需量基准峰值与物理最低峰值必须为正数")
    details = []
    reachable = []
    unreachable = []
    for r in ratios:
        rr = float(r)
        cap = rr * d0
        ok = cap >= dmin - tol_kw
        details.append({"ratio": rr, "target_cap_kw": cap, "is_reachable": ok, "margin_above_phys_min_kw": cap - dmin})
        (reachable if ok else unreachable).append(rr)
    min_reach = min(reachable) if reachable else None
    default_ok = next((d["is_reachable"] for d in details if abs(d["ratio"] - 0.92) < 1e-9), None)
    return {
        "peak_no_bess_kw": d0,
        "phys_min_peak_kw": dmin,
        "reachable_ratios": sorted(reachable),
        "unreachable_ratios": sorted(unreachable),
        "min_reachable_ratio": min_reach,
        "default_ratio_0_92_reachable": default_ok,
        "details": details,
    }


def summarize_spot_strategy_runs(rows: list[dict[str, Any]]) -> dict[str, float]:
    """汇总同策略多路径运行统计（口径与上一轮 MFR 盲测汇总严格一致）。

    `rows` 每项含 `daily_net_list`、`da_charge_shortfall_kwh` 与可选的干预小时计数字段。
    """
    if not rows:
        raise ValueError("rows 不能为空")
    daily_means = np.asarray([float(r["mean_daily_yuan"]) for r in rows], dtype=float)
    path_mins = np.asarray([float(r["min_daily_yuan"]) for r in rows], dtype=float)
    all_days = np.concatenate([np.asarray(r["daily_net_list"], dtype=float) for r in rows])
    b5_n = max(1, int(np.ceil(all_days.size * 0.05)))
    sf = np.asarray([float(r["da_charge_shortfall_kwh"]) for r in rows], dtype=float)
    ih = np.asarray([float(r.get("intervened_hours", 0.0)) for r in rows], dtype=float)
    return {
        "n_paths": float(len(rows)),
        "cross_path_mean_daily_yuan": float(np.mean(daily_means)),
        "mean_of_path_min_daily_yuan": float(np.mean(path_mins)),
        "pooled_min_daily_yuan": float(np.min(all_days)),
        "pooled_b5_mean_yuan": float(np.mean(np.sort(all_days)[:b5_n])),
        "pooled_loss_day_ratio_pct": float(np.mean(all_days < 0.0) * 100.0),
        "mean_da_charge_shortfall_kwh": float(np.mean(sf)),
        "mean_intervened_hours_per_28d": float(np.mean(ih)),
        "mean_path_daily_yuan_std": float(np.std(daily_means, ddof=1)) if len(rows) > 1 else 0.0,
    }


def paired_bootstrap_ci(diff_values: np.ndarray | list[float], *, b: int = 3000, seed: int = 20261229) -> list[float]:
    """对配对差值序列做非参数 bootstrap 均值 95% 置信区间（固定随机种子保证可复算）。"""
    x = np.asarray(diff_values, dtype=float)
    if x.ndim != 1 or x.size == 0:
        raise ValueError("配对差值数组须为一维非空")
    rng = np.random.default_rng(int(seed))
    n = x.size
    means = np.empty(int(b), dtype=float)
    step = 500
    for s in range(0, int(b), step):
        e = min(int(b), s + step)
        idx = rng.integers(0, n, size=(e - s, n))
        means[s:e] = x[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return [float(lo), float(hi)]


def select_demand_ratio_by_policy(
    ratio_details: list[dict[str, Any]],
    *,
    reachable_ratios: list[float],
    policy_mode: str = "max_savings_reachable",
) -> dict[str, Any]:
    """从已仿真的需量比例明细中按指定口径选参（显式区分“月节省最大”与“实测压下峰值”）。

    Parameters:
        ratio_details : 每项含 `ratio`、`target_cap_kw`、`lock_aware_peak_kw`、`lock_aware_savings_yuan`、
            可选布尔 `peak_reduced_below_no_bess`（若缺省则由外部无法推断，按 False 处理并提示）。
        reachable_ratios : `evaluate_demand_ratio_reachability` 给出的物理可达比例集合。
        policy_mode : ``"max_savings_reachable"``（可达集内月节省最大）或
            ``"verified_peak_reduction"``（物理可达且实测峰值确实低于无储能滑差峰值者中月节省最大）。

    若 `verified_peak_reduction` 模式下候选为空，明确返回 `selected_ratio=None` 而不拿未压峰项冒充。
    """
    modes = ("max_savings_reachable", "verified_peak_reduction")
    if policy_mode not in modes:
        raise ValueError(f"未知 policy_mode：{policy_mode}（可选 {modes}）")
    rset = {round(float(r), 6) for r in reachable_ratios}
    pool = [d for d in ratio_details if round(float(d["ratio"]), 6) in rset]
    if policy_mode == "verified_peak_reduction":
        pool = [d for d in pool if bool(d.get("peak_reduced_below_no_bess", False))]
    if not pool:
        return {"policy_mode": policy_mode, "selected_ratio": None, "n_eligible": 0, "reason": "该口径下无符合条件的物理可达候选"}
    chosen = min(pool, key=lambda d: (-float(d["lock_aware_savings_yuan"]), float(d["ratio"])))
    return {
        "policy_mode": policy_mode,
        "selected_ratio": float(chosen["ratio"]),
        "selected_savings_yuan": float(chosen["lock_aware_savings_yuan"]),
        "selected_target_cap_kw": float(chosen["target_cap_kw"]),
        "selected_lock_aware_peak_kw": float(chosen["lock_aware_peak_kw"]),
        "n_eligible": len(pool),
        "reason": "OK",
    }
