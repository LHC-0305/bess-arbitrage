"""不确定性量化与压力测试模块：拉丁超立方抽样（LHS）与多因子风险分解（v0.4.0 新增）。

单点测算（“价差固定 0.8 元、造价固定 0.85 元/Wh”）只能给出一个确定性答案，无法回答投资人在投委会上最关心的问题：
“未来电价政策调整导致峰谷价差收窄 30%、或者设备超支 10% 时，项目亏损（NPV<0）的概率有多大？”

本模块提供**全物理引擎重跑**的随机情景风险量化（不是对基础 IRR 乘系数的假蒙特卡洛）：

1. 抽样方法：Latin Hypercube Sampling（拉丁超立方分层抽样，``scipy.stats.qmc.LatinHypercube``）
----------------------------------------------------------------
相比纯随机抽样，LHS 把每个因子的取值区间等分为 ``N`` 个互不重叠的子区间并各抽一次后打乱配对，保证在样本量较小时
每个边际维度都均匀覆盖整个区间、无聚集空洞，且在给定随机种子 ``seed`` 下 100% 可复现。四维随机风险因子为：

- ``spread_mult``（峰谷价差系数）：作用于原生 ``scale_price_spread``，即 ``p'(t) = p_ref + k×(p(t) − p_ref)``
  （``p_ref`` 为谷段参考价，与核心敏感性分析 ``spread`` 因子完全同一公式），**变化时真实重跑 LP**；
- ``cycle_budget_mult``（日循环预算系数）：缩放 ``max_cycles_per_day``，模拟电网限充/运行策略保守程度对充放上限的
  约束，**变化时真实重跑 LP**；
- ``unit_cost_mult``（初始造价系数）：同时缩放 ``unit_cost_yuan_per_wh`` 与 ``additional_capex_yuan``，使总投资
  CAPEX 精确缩放该倍数（运维与残值随之原生联动）；
- ``discount_rate_shift``（折现率偏移）：在基准折现率上做绝对加减（如 −0.02 表示下调 2 个百分点）。

物理-财务解耦加速（精确，非近似）
--------------------------------
原生引擎 ``physical_cache_key`` 保证：价差与循环预算变化改变物理调度（必须解 LP），而造价系数与折现率变化只改变财务评价。
因此每个样本先并行执行 ``run_physical_simulation``（外层线程池每任务 ``max_workers=1`` 避免 2 核超订），
再用 ``run_project_from_physical`` 将样本自身精确的造价与折现率代入财务模块计算 IRR/NPV/回收期；若提供融资参数，
再以原生 ``compute_financing_report`` 计算该样本的资本金 IRR 与最小 DSCR（偿债备付率）。LP 求解次数等于物理场景数，
无任何插值或线性近似。

2. 风险统计与解释边界（真实第一）
--------------------------------
- 输出 P10 / P25 / P50 / P75 / P90 分位数、均值与样本标准差（ddof=1）；明确给出 NPV<0 亏损概率、IRR 低于样本折现率
  （或无有效 IRR）概率、最小 DSCR<1.2 偿债不足概率。
- 因子贡献度同时报告 **Spearman 秩相关系数**（非线性单调关系稳健度量）与 **标准化回归系数 SRC**（四因子标准化后
  多元最小二乘回归系数），并报告模型 R²——SRC 本质是线性近似解释，当 R² 明显小于 1 时说明 LP 策略切换等非线性贡献显著，
  模型如实披露 R²，不把近似分解包装成精确方差分解（Sobol 指数）。
- 另附 5 组确定性压力测试情景（乐观、基准、温和压力、政策重度退坡、极端生存压力），每个情景同样完整重跑物理仿真。
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.stats import qmc

from bess_arbitrage.financing import FinancingParams, compute_financing_report
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import (
    PhysicalRun,
    run_physical_simulation,
    run_project_from_physical,
)

RISK_FACTOR_COLUMNS = ("价差系数", "循环预算系数", "造价系数", "折现率偏移")


@dataclass(frozen=True)
class RiskBounds:
    """四维风险因子的抽样取值边界（均匀边际分布 + LHS 分层）。"""

    spread_mult_low: float = 0.70
    spread_mult_high: float = 1.25
    cycle_budget_mult_low: float = 0.70
    cycle_budget_mult_high: float = 1.10
    unit_cost_mult_low: float = 0.90
    unit_cost_mult_high: float = 1.12
    discount_rate_shift_low: float = -0.02
    discount_rate_shift_high: float = 0.03

    def __post_init__(self) -> None:
        pairs = (
            ("spread_mult", self.spread_mult_low, self.spread_mult_high),
            ("cycle_budget_mult", self.cycle_budget_mult_low, self.cycle_budget_mult_high),
            ("unit_cost_mult", self.unit_cost_mult_low, self.unit_cost_mult_high),
            ("discount_rate_shift", self.discount_rate_shift_low, self.discount_rate_shift_high),
        )
        for name, lo, hi in pairs:
            if not np.isfinite(lo) or not np.isfinite(hi) or lo > hi:
                raise ValueError(f"{name} 边界须满足有限且 low <= high，收到 [{lo!r}, {hi!r}]")
        if self.spread_mult_low < 0 or self.cycle_budget_mult_low <= 0 or self.unit_cost_mult_low <= 0:
            raise ValueError("价差系数须 >= 0，循环预算系数与造价系数须严格 > 0")


@dataclass
class UncertaintyAnalysisResult:
    """风险量化与压力测试完整输出。"""

    seed: int
    n_samples: int
    bounds: RiskBounds
    samples_df: pd.DataFrame
    quantiles_df: pd.DataFrame
    stress_df: pd.DataFrame
    factor_contribution_df: pd.DataFrame
    summary: dict[str, float | int | str | None]
    assumptions: list[str] = field(default_factory=list)


DEFAULT_STRESS_SCENARIOS: tuple[tuple[str, float, float, float, float], ...] = (
    ("乐观协同(价差+15%/造价-8%)", 1.15, 1.05, 0.92, -0.01),
    ("基准情景", 1.00, 1.00, 1.00, 0.00),
    ("温和压力(价差-15%/造价+8%)", 0.85, 0.95, 1.08, 0.01),
    ("政策重度退坡(价差-30%)", 0.70, 0.80, 1.05, 0.02),
    ("极端生存压力(价差-50%)", 0.50, 0.60, 1.15, 0.03),
)


def _safe_quantile(values: Sequence[float | None], q: float) -> float | None:
    clean = [float(v) for v in values if v is not None and np.isfinite(float(v))]
    if not clean:
        return None
    return float(np.percentile(np.asarray(clean, dtype=float), q))


def _src_and_spearman(x_df: pd.DataFrame, y_series: pd.Series) -> tuple[list[float], list[float], float | None, int]:
    """计算多元标准化回归系数 SRC、Spearman 秩相关、R² 与有效样本数。

    SRC 定义：对自变量矩阵 ``X`` 与因变量 ``y`` 分别按各自标准差（ddof=0）标准化后做最小二乘拟合
    ``y_std ≈ X_std @ beta``，``beta_j`` 即为标准化回归系数 ``SRC_j``。``R² = 1 - SS_res / SS_tot``。
    """
    data = x_df.copy()
    data["_target_"] = y_series
    clean = data.dropna(how="any")
    n_eff = len(clean)
    if n_eff < 6:
        return [0.0] * x_df.shape[1], [0.0] * x_df.shape[1], None, n_eff
    arr_x = clean[x_df.columns].to_numpy(dtype=float)
    arr_y = clean["_target_"].to_numpy(dtype=float)
    sx = arr_x.std(axis=0, ddof=0)
    sy = float(arr_y.std(ddof=0))
    safe_sx = np.where(sx > 1e-15, sx, 1.0)
    x_std = (arr_x - arr_x.mean(axis=0)) / safe_sx
    y_std = (arr_y - float(arr_y.mean())) / sy if sy > 1e-15 else np.zeros_like(arr_y)
    beta, *_ = np.linalg.lstsq(x_std, y_std, rcond=None)
    src_vals = [float(b) if sx[i] > 1e-15 and sy > 1e-15 else 0.0 for i, b in enumerate(beta)]

    if sy > 1e-15:
        yhat = x_std @ beta
        ss_res = float(np.sum((y_std - yhat) ** 2))
        ss_tot = float(np.sum(y_std**2))
        r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 1e-15 else None
    else:
        r2 = None

    spearman_vals: list[float] = []
    for i, col in enumerate(x_df.columns):
        if sx[i] <= 1e-15 or sy <= 1e-15:
            spearman_vals.append(0.0)
            continue
        corr = clean[col].corr(clean["_target_"], method="spearman")
        spearman_vals.append(0.0 if pd.isna(corr) else float(corr))
    return src_vals, spearman_vals, r2, n_eff


def run_uncertainty_analysis(
    config: SimulationConfig,
    *,
    n_samples: int = 24,
    seed: int = 42,
    bounds: RiskBounds | None = None,
    financing_params: FinancingParams | None = None,
    include_stress: bool = True,
    max_workers: int = 2,
) -> UncertaintyAnalysisResult:
    """执行拉丁超立方随机情景抽样（真实重跑物理仿真）与确定性极端压力测试。

    Args:
        config: 基准仿真配置。
        n_samples: 随机 LHS 样本数（不含第 0 行基准样本），整数且满足 ``4 <= n_samples <= 500``。
        seed: 随机种子，保证同配置同样本量同种子结果 100% 可复现。
        bounds: 四维因子取值区间参数。
        financing_params: 若提供 ``FinancingParams`` 实例，额外计算各样本的资本金 IRR 与最小 DSCR；
            若为 None（默认），则不计算杠杆融资指标（不输出 DSCR<1.2 概率，README 与界面显式传入 ``FinancingParams()``）。
        include_stress: 是否计算 5 组确定性极端压力测试情景（基准压力情景复用基准物理轨迹，零额外 LP）。
        max_workers: 外层并行物理任务数（内层 LP 每年单线程）。

    Returns:
        ``UncertaintyAnalysisResult``，含全部样本表、分位数表、压力测试表、因子贡献表与风险概率摘要。
    """
    if isinstance(n_samples, bool) or not isinstance(n_samples, (int, np.integer)):
        raise ValueError(f"n_samples 必须为整数，收到 {n_samples!r}")
    n = int(n_samples)
    if not (4 <= n <= 500):
        raise ValueError(f"n_samples 须在 [4, 500] 内，收到 {n}")
    if isinstance(seed, bool) or not isinstance(seed, (int, np.integer)):
        raise ValueError(f"seed 必须为整数，收到 {seed!r}")

    b = bounds or RiskBounds()
    base_disc = float(config.financial.discount_rate)
    if base_disc + float(b.discount_rate_shift_low) <= 0.005:
        raise ValueError(
            f"折现率偏移下限过低：基准折现率 {base_disc:.2%} + 下限 {b.discount_rate_shift_low:.2%} 必须 > 0.5%"
        )

    # 1. LHS 抽样
    lhs = qmc.LatinHypercube(d=4, seed=int(seed))
    unit = lhs.random(n=n)
    lows = np.array(
        [b.spread_mult_low, b.cycle_budget_mult_low, b.unit_cost_mult_low, b.discount_rate_shift_low], dtype=float
    )
    highs = np.array(
        [b.spread_mult_high, b.cycle_budget_mult_high, b.unit_cost_mult_high, b.discount_rate_shift_high], dtype=float
    )
    sampled = lows + unit * (highs - lows)

    # 每条待评估情景：(内部键, 样本ID, 类别标签, spread, cycles_mult, cost_mult, disc_shift)
    scenario_specs: list[tuple[int, str, float, float, float, float]] = [
        (0, "基准样本", 1.0, 1.0, 1.0, 0.0)
    ]
    for j in range(n):
        s_mult, c_mult, u_mult, d_shift = (float(x) for x in sampled[j])
        scenario_specs.append((j + 1, f"LHS-{j + 1:03d}", s_mult, c_mult, u_mult, d_shift))

    # 压力情景单独求解并在 stress_df 输出；若与已有物理轨迹相同则复用缓存
    stress_specs = list(DEFAULT_STRESS_SCENARIOS) if include_stress else []

    base_cycles = float(config.dispatch.max_cycles_per_day)
    base_unit_cost = float(config.financial.unit_cost_yuan_per_wh)
    base_add_capex = float(config.financial.additional_capex_yuan)

    # 汇总所有唯一物理任务键 (spread, cycles_mult)
    phys_keys: dict[tuple[float, float], None] = {}
    for _, _, s_mult, c_mult, _, _ in scenario_specs:
        phys_keys[(round(s_mult, 12), round(c_mult, 12))] = None
    for _, s_mult, c_mult, _, _ in stress_specs:
        phys_keys[(round(s_mult, 12), round(c_mult, 12))] = None

    unique_phys_list = list(phys_keys.keys())

    def _run_phys_task(key: tuple[float, float]) -> PhysicalRun:
        s_mult, c_mult = key
        cfg_p = config.clone_with(dispatch={"max_cycles_per_day": base_cycles * c_mult})
        return run_physical_simulation(cfg_p, spread_multiplier=s_mult, keep_hourly=False, max_workers=1)

    workers = max(1, min(int(max_workers), 4, os.cpu_count() or 2, len(unique_phys_list)))
    if workers > 1 and len(unique_phys_list) > 1:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            phys_results = list(executor.map(_run_phys_task, unique_phys_list))
    else:
        phys_results = [_run_phys_task(k) for k in unique_phys_list]
    phys_map = dict(zip(unique_phys_list, phys_results, strict=True))

    def _evaluate_spec(s_mult: float, c_mult: float, u_mult: float, d_shift: float) -> dict[str, float | None]:
        c_abs = base_cycles * c_mult
        disc = base_disc + d_shift
        cfg_f = config.clone_with(
            dispatch={"max_cycles_per_day": c_abs},
            financial={
                "unit_cost_yuan_per_wh": base_unit_cost * u_mult,
                "additional_capex_yuan": base_add_capex * u_mult,
                "discount_rate": disc,
            },
        )
        key = (round(s_mult, 12), round(c_mult, 12))
        phys = phys_map[key]
        res = run_project_from_physical(phys, cfg_f)
        m = res.metrics
        irr_v = m["irr"]
        spb_v = m["static_payback_years"]
        dpb_v = m["discounted_payback_years"]
        eq_irr: float | None = None
        min_dscr: float | None = None
        if financing_params is not None:
            fin = compute_financing_report(res, financing_params)
            eq_irr = fin.metrics["equity_irr"]
            min_dscr = fin.metrics["min_dscr"]
        return {
            "irr": None if irr_v is None else float(irr_v),
            "npv_yuan": float(m["npv_yuan"]),
            "static_payback": None if spb_v is None else float(spb_v),
            "discounted_payback": None if dpb_v is None else float(dpb_v),
            "first_year_gross_yuan": float(m["first_year_total_gross_benefit_yuan"]),
            "first_year_efc": float(m["first_year_equivalent_cycles"]),
            "discount_rate_used": disc,
            "equity_irr": eq_irr,
            "min_dscr": min_dscr,
            "npv_negative": float(m["npv_yuan"] < 0.0),
            "irr_below_hurdle": 1.0 if (irr_v is None or float(irr_v) < disc - 1e-12) else 0.0,
            "dscr_below_1_2": (None if min_dscr is None else float(min_dscr < 1.2 - 1e-12)),
        }

    # 2. 汇总样本表（第 0 行为基准样本，1..N 为 LHS 随机样本）
    sample_rows: list[dict[str, object]] = []
    for sid, label, s_m, c_m, u_m, d_s in scenario_specs:
        ev = _evaluate_spec(s_m, c_m, u_m, d_s)
        row: dict[str, object] = {
            "样本序号": sid,
            "样本标签": label,
            "是否基准": sid == 0,
            "价差系数": s_m,
            "循环预算系数": c_m,
            "造价系数": u_m,
            "折现率偏移": d_s,
            "折现率": ev["discount_rate_used"],
            "税前IRR": ev["irr"],
            "税前NPV(元)": ev["npv_yuan"],
            "静态回收期(年)": ev["static_payback"],
            "动态回收期(年)": ev["discounted_payback"],
            "首年毛收益(元)": ev["first_year_gross_yuan"],
            "首年等效循环(次)": ev["first_year_efc"],
            "NPV小于0": bool(ev["npv_negative"] > 0.5),
            "IRR低于折现率": bool(ev["irr_below_hurdle"] > 0.5),
            "资本金IRR": ev["equity_irr"],
            "最小DSCR": ev["min_dscr"],
        }
        sample_rows.append(row)
    samples_df = pd.DataFrame(sample_rows)
    mc_df = samples_df.iloc[1:].reset_index(drop=True)  # 纯随机样本统计（排除基准行）
    base_row = samples_df.iloc[0]

    # 3. 压力测试表
    stress_rows: list[dict[str, object]] = []
    for label, s_m, c_m, u_m, d_s in stress_specs:
        ev = _evaluate_spec(s_m, c_m, u_m, d_s)
        irr_v = ev["irr"]
        stress_rows.append(
            {
                "压力情景": label,
                "价差系数": s_m,
                "循环预算系数": c_m,
                "造价系数": u_m,
                "折现率偏移": d_s,
                "折现率": ev["discount_rate_used"],
                "税前IRR": irr_v,
                "是否达到基准收益率": not bool(ev["irr_below_hurdle"] > 0.5),
                "税前NPV(万元)": float(ev["npv_yuan"]) / 1e4,
                "静态回收期(年)": ev["static_payback"],
                "首年等效循环(次)": ev["first_year_efc"],
                "资本金IRR": ev["equity_irr"],
                "最小DSCR": ev["min_dscr"],
            }
        )
    stress_df = pd.DataFrame(stress_rows)

    # 4. 分位数统计（只对随机 LHS 样本计算）
    quantile_metrics = [
        ("税前IRR", mc_df["税前IRR"].tolist(), 1.0),
        ("税前NPV(万元)", mc_df["税前NPV(元)"].tolist(), 1e-4),
        ("静态回收期(年)", mc_df["静态回收期(年)"].tolist(), 1.0),
        ("动态回收期(年)", mc_df["动态回收期(年)"].tolist(), 1.0),
    ]
    if financing_params is not None:
        quantile_metrics.extend(
            [
                ("资本金IRR", mc_df["资本金IRR"].tolist(), 1.0),
                ("最小DSCR", mc_df["最小DSCR"].tolist(), 1.0),
            ]
        )
    q_rows: list[dict[str, object]] = []
    for name, vals, scale in quantile_metrics:
        clean = [float(v) * scale for v in vals if v is not None and np.isfinite(float(v))]
        arr = np.asarray(clean, dtype=float) if clean else np.asarray([np.nan])
        n_valid = len(clean)
        q_rows.append(
            {
                "指标": name,
                "有效样本数": n_valid,
                "P10(悲观10分位)": float(np.nanpercentile(arr, 10)),
                "P25": float(np.nanpercentile(arr, 25)),
                "P50(中位数)": float(np.nanpercentile(arr, 50)),
                "P75": float(np.nanpercentile(arr, 75)),
                "P90(乐观90分位)": float(np.nanpercentile(arr, 90)),
                "均值": float(np.nanmean(arr)),
                "标准差(ddof=1)": float(np.nanstd(arr, ddof=1)) if n_valid >= 2 else 0.0,
            }
        )
    quantiles_df = pd.DataFrame(q_rows)

    # 5. 因子贡献度（Spearman 秩相关 + SRC 与 R²）
    x_cols = list(RISK_FACTOR_COLUMNS)
    npv_vals_yuan = mc_df["税前NPV(元)"].astype(float)
    irr_series = pd.to_numeric(mc_df["税前IRR"], errors="coerce")
    src_npv, spear_npv, r2_npv, n_eff_npv = _src_and_spearman(mc_df[x_cols], npv_vals_yuan)
    src_irr, spear_irr, r2_irr, n_eff_irr = _src_and_spearman(mc_df[x_cols], irr_series)
    fc_rows: list[dict[str, object]] = []
    bounds_pairs = [
        (b.spread_mult_low, b.spread_mult_high),
        (b.cycle_budget_mult_low, b.cycle_budget_mult_high),
        (b.unit_cost_mult_low, b.unit_cost_mult_high),
        (b.discount_rate_shift_low, b.discount_rate_shift_high),
    ]
    for i, col in enumerate(x_cols):
        fc_rows.append(
            {
                "风险因子": col,
                "抽样下限": bounds_pairs[i][0],
                "抽样上限": bounds_pairs[i][1],
                "对NPV的Spearman秩相关": spear_npv[i],
                "对NPV的标准化回归系数SRC": src_npv[i],
                "对IRR的Spearman秩相关": spear_irr[i],
                "对IRR的标准化回归系数SRC": src_irr[i],
            }
        )
    factor_contribution_df = pd.DataFrame(fc_rows)
    top_idx = int(factor_contribution_df["对NPV的标准化回归系数SRC"].abs().idxmax())
    top_factor = str(factor_contribution_df.loc[top_idx, "风险因子"])

    n_mc = len(mc_df)
    prob_npv_neg = float(mc_df["NPV小于0"].sum() / n_mc)
    prob_irr_low = float(mc_df["IRR低于折现率"].sum() / n_mc)
    if financing_params is not None and mc_df["最小DSCR"].notna().any():
        prob_dscr_low: float | None = float(mc_df["最小DSCR"].dropna().lt(1.2 - 1e-12).sum() / mc_df["最小DSCR"].notna().sum())
    else:
        prob_dscr_low = None

    summary: dict[str, float | int | str | None] = {
        "seed": int(seed),
        "n_samples": n_mc,
        "n_unique_physical_lp_runs": len(unique_phys_list),
        "baseline_irr": None if pd.isna(base_row["税前IRR"]) else float(base_row["税前IRR"]),
        "baseline_npv_yuan": float(base_row["税前NPV(元)"]),
        "baseline_equity_irr": None if pd.isna(base_row["资本金IRR"]) else float(base_row["资本金IRR"]),
        "baseline_min_dscr": None if pd.isna(base_row["最小DSCR"]) else float(base_row["最小DSCR"]),
        "irr_p10": _safe_quantile(mc_df["税前IRR"].tolist(), 10),
        "irr_p50": _safe_quantile(mc_df["税前IRR"].tolist(), 50),
        "irr_p90": _safe_quantile(mc_df["税前IRR"].tolist(), 90),
        "npv_p10_yuan": (lambda x: None if x is None else x * 1e-4)(_safe_quantile(mc_df["税前NPV(元)"].tolist(), 10)),
        "npv_p50_yuan": (lambda x: None if x is None else x * 1e-4)(_safe_quantile(mc_df["税前NPV(元)"].tolist(), 50)),
        "npv_p90_yuan": (lambda x: None if x is None else x * 1e-4)(_safe_quantile(mc_df["税前NPV(元)"].tolist(), 90)),
        "equity_irr_p10": _safe_quantile(mc_df["资本金IRR"].tolist(), 10),
        "equity_irr_p50": _safe_quantile(mc_df["资本金IRR"].tolist(), 50),
        "equity_irr_p90": _safe_quantile(mc_df["资本金IRR"].tolist(), 90),
        "prob_npv_negative": prob_npv_neg,
        "prob_irr_below_hurdle": prob_irr_low,
        "prob_dscr_below_1_2": prob_dscr_low,
        "linear_r2_npv": r2_npv,
        "linear_r2_irr": r2_irr,
        "n_valid_irr_for_regression": n_eff_irr,
        "n_valid_npv_for_regression": n_eff_npv,
        "top_npv_driver_factor": top_factor,
    }

    assumptions = [
        "采用拉丁超立方分层抽样（scipy.stats.qmc.LatinHypercube）在四维风险因子边界内均匀分层抽样；给定 seed 可 100% 复现，样本统计分位数随 N 增大更稳定。",
        "价差系数与循环预算系数改变物理边界，逐样本真实调用原生 LP/规则引擎求解各运行年（无任何插值或线性近似）；造价系数与折现率偏移通过 run_project_from_physical 在同一物理轨迹上精确重算财务（运维与残值按各样本 CAPEX 原生联动）。",
        "价差缩放公式 p'(t) = p_ref + k×(p(t) − p_ref) 中 p_ref 为谷段参考均价（与核心敏感性 spread 因子一致）；造价系数同时作用于单位容量成本与其他初始投资，使总投资 CAPEX 精确缩放该倍数。",
        "NPV<0 概率定义为随机样本中 NPV<0 的样本占比；IRR 低于样本折现率概率将『IRR 无正实根/未回收』保守计入未达标。P10 在收益指标上代表偏悲观端（收益分布 10% 分位数），P90 代表偏乐观端。",
        "因子贡献度同时给出 Spearman 秩相关与多元标准化回归系数 SRC；SRC 为线性解释度量，R²（linear_r2_npv / linear_r2_irr）衡量线性模型解释比例，R²<1 的差额来自 LP 策略切换等非线性响应。",
    ]
    if financing_params is None:
        assumptions.append("本次未传 financing_params，未计算资本金 IRR 与 DSCR；若需评估偿债不足（DSCR<1.2）概率，请传入 FinancingParams()。")

    return UncertaintyAnalysisResult(
        seed=int(seed),
        n_samples=n_mc,
        bounds=b,
        samples_df=samples_df,
        quantiles_df=quantiles_df,
        stress_df=stress_df,
        factor_contribution_df=factor_contribution_df,
        summary=summary,
        assumptions=assumptions,
    )
