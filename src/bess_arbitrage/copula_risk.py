"""储能项目高斯 Copula 相关尾部风险与 CVaR 压力归因模块（v0.5.0）。

为什么独立 LHS 会低估储能项目的尾部风险
----------------------------------------
v0.4 的不确定性模块采用**独立拉丁超立方抽样（LHS）**，假设 4 个核心风险因子相互独立：
价差系数 ``s``、循环预算系数 ``c``、造价系数 ``u``、折现率偏移 ``d``。
但在真实能源市场中，这些因素往往呈现「坏事情一起发生」的**下尾共振（尾部相关）**：
- 电价差收窄时电网常同时收紧充放调用/循环预算（``s`` 与 ``c`` 正相关）；
- 行业扩张期或抢装潮中，价差收窄与系统造价超支/非电成本上升并存（``s`` 与 ``u`` 负相关）；
- 电价政策收紧往往与融资成本/风险溢价上行同步（``s`` 与 ``d`` 负相关），通胀期设备造价与利率同涨（``u`` 与 ``d`` 正相关）。
在独立假设下，样本点被均匀撒在各因子的「好坏对冲区」（好价差配差循环、差造价配好价差），
导致联合极端不利象限的样本密度被人为稀释，**5% 左尾 NPV 与 CVaR（条件风险价值/期望损失）被系统性乐观化**。

模型方法：高斯 Copula + 分层正态得分秩重排（Iman–Conover 型边际保持映射）
----------------------------------------------------------------------
1. 预生成长度 ``N`` 的精确分层均匀分位点 ``u_sorted = (0.5, 1.5, …, N−0.5)/N``。
   每个因子列样本都取自**完全相同的值集合** ``x_low + (x_high − x_low)·u_sorted``——因此不同相关矩阵方案之间
   **每个因子的边际经验分布严格 100% 相同（零边际抽样误差）**。
2. 生成 ``N×4`` 独立标准正态冲击矩阵 ``E``，以目标相关矩阵 ``R`` 的 Cholesky 因子 ``L`` 相关化：``Z = E·Lᵀ``。
   ``R = I`` 时各列独立，其秩次服从均匀随机置换，方法精确退化为标准独立 LHS。
3. **秩重排**：按 ``Z[:, j]`` 的大小顺序，把排序好的 ``u_sorted`` 依次赋给秩次位置得到均匀分位矩阵 ``U``。
   ``U[:, j]`` 的排序后值精确等于 ``u_sorted``（差 < 1e-12），而列间配对结构服从高斯 Copula。
   理论上，高斯 Copula 隐含线性相关系数 ``R_ij`` 与渐近 Spearman 秩相关系数的关系为
   ``ρ_Spearman,∞ = (6/π)·arcsin(R_ij / 2)``，模块同时输出经验 Pearson、经验 Spearman 与理论 Spearman 供核对。

公共随机数（CRN, Common Random Numbers）受控对比设计
----------------------------------------------------
所有待对比的相关方案（如 ``independent`` vs ``adverse_tail``）在相同 ``seed`` 下**共享同一份底层独立正态矩阵 ``E``**
和同一个 ``u_sorted`` 序列，仅相关矩阵 ``R`` 不同，从而保证：不同方案间收益指标分布的差异**纯粹来自相关性结构的变化**，
而不掺杂随机数流跳变带来的蒙特卡洛噪音（标准方差缩减/受控实验技术）。

尾部风险指标精确定义（统一 α = 0.05，即 95% 置信水平）
-----------------------------------------------------
记某方案 N 个样本的全投资税前 NPV 为 ``NPV_1 … NPV_N``，升序排列后记为 ``x_(1) ≤ x_(2) ≤ … ≤ x_(N)``，令 ``k = ⌈α·N⌉``：
- ``P5 分位 NPV``（左尾门槛，元）：``np.quantile(NPV, α)``（线性插值；若该值为负，表示 5% 最差情景已亏损）；
- ``下行风险 VaR_α（相对均值口径，元）``：``E[NPV] − P5分位NPV``，恒 ≥ 0，表示平均收益向左尾门槛下滑的幅度；
  同时报告相对零基准的损失阈值 ``max(0, −P5分位NPV)``（当项目 NPV 均值远大于 0 时前者更便于跨方案横向比较）；
- ``CVaR_α（期望短缺 ES，平均最差 NPV，元）``：最差 ``k = ⌈αN⌉`` 个样本的算术平均值 ``(1/k)·Σ_{i=1}^{k} x_(i)``；
- ``下行风险 CVaR_α（相对均值差额，元）``：``E[NPV] − CVaR_α``，恒 ≥ 0，越大说明尾部灾难的平均深度越深，为核心增信/风控对比指标。
IRR 统计口径与 v0.4 ``uncertainty.py`` 严格一致：``IRR低于折现率概率`` 把 IRR 无解（全周期未回本）计为「低于折现率」（分子含无解样本），
同时单独报告 ``IRR无解样本数``，``IRR均值/P5`` 基于非无解样本计算并明确披露分母。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .models import SimulationConfig
from .simulation import PhysicalRun, run_physical_simulation, run_project_from_physical
from .uncertainty import RiskBounds

FACTOR_KEYS = ("spread_mult", "cycle_budget_mult", "unit_cost_mult", "discount_rate_shift")
FACTOR_LABELS = {
    "spread_mult": "价差系数",
    "cycle_budget_mult": "循环预算系数",
    "unit_cost_mult": "造价系数",
    "discount_rate_shift": "折现率偏移",
}
PRESET_LABELS = {
    "independent": "独立 LHS 假设（ρ=0）",
    "adverse_tail": "尾部不利共振 Copula（预设）",
    "custom": "自定义相关矩阵 Copula",
}

# 单因子宏观压力载荷向量：依次对应 (价差系数, 循环预算系数, 造价系数, 折现率偏移)。
# 载荷符号使宏观逆风因子 G 增大时：价差↓、循环预算↓、造价↑、折现率↑（全部指向 NPV 恶化方向）。
# 相关矩阵 R = a·aᵀ + diag(1 − a_i²) 在数学上严格正定。
ADVERSE_LOADINGS = (-0.80, -0.70, 0.70, 0.50)


@dataclass(frozen=True)
class CopulaRiskParams:
    """Copula 风险量化参数（独立数据类，不进入 SimulationConfig 指纹）。"""

    n_samples: int = 96
    alpha_tail: float = 0.05
    seed: int = 42
    max_workers: int = 2

    def __post_init__(self) -> None:
        if isinstance(self.n_samples, bool) or int(self.n_samples) != self.n_samples or int(self.n_samples) < 5:
            raise ValueError("n_samples 必须为 ≥ 5 的整数（正式报告建议 ≥ 48，推荐 96 以获得稳定尾部估计）")
        if not np.isfinite(self.alpha_tail) or not (0.0 < float(self.alpha_tail) <= 0.2):
            raise ValueError("alpha_tail 须在 (0, 0.2] 内（默认 0.05 对应 95% VaR/CVaR）")
        if isinstance(self.max_workers, bool) or int(self.max_workers) != self.max_workers or int(self.max_workers) < 1:
            raise ValueError("max_workers 必须为 ≥ 1 的整数")


@dataclass
class CopulaRiskResult:
    """Copula 相关尾部风险分析完整输出。"""

    params: CopulaRiskParams
    bounds: RiskBounds
    summary: dict[str, Any]
    comparison_df: pd.DataFrame
    tail_drivers_df: pd.DataFrame
    correlation_df: pd.DataFrame
    marginal_df: pd.DataFrame
    samples_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def build_correlation_matrix(
    preset: str = "adverse_tail",
    custom_matrix: Sequence[Sequence[float]] | np.ndarray | None = None,
) -> np.ndarray:
    """构造并校验 4×4 高斯 Copula 相关矩阵（对称、对角为 1、Cholesky 正定）。

    Args:
        preset: ``"independent"``（单位阵）、``"adverse_tail"``（单因子宏观逆风预设）或 ``"custom"``。
        custom_matrix: 当 ``preset='custom'`` 或直接传入非 None 时使用的 4×4 自定义矩阵。
    """
    if custom_matrix is not None or preset == "custom":
        if custom_matrix is None:
            raise ValueError("preset='custom' 时必须提供 custom_matrix")
        r = np.asarray(custom_matrix, dtype=float)
        if r.shape != (4, 4):
            raise ValueError(f"custom_matrix 形状必须为 (4, 4)，收到：{r.shape}")
    elif preset == "independent":
        return np.eye(4, dtype=float)
    elif preset == "adverse_tail":
        a = np.asarray(ADVERSE_LOADINGS, dtype=float)
        r = np.outer(a, a)
        np.fill_diagonal(r, 1.0)
        return r
    else:
        raise ValueError(f"未知 preset：{preset}，可选 'independent' / 'adverse_tail' / 'custom'")

    if not np.all(np.isfinite(r)):
        raise ValueError("相关矩阵必须全部为有限数")
    if not np.allclose(r, r.T, atol=1e-10, rtol=0.0):
        raise ValueError("相关矩阵必须对称（R == R.T）")
    if not np.allclose(np.diag(r), 1.0, atol=1e-10, rtol=0.0):
        raise ValueError("相关矩阵对角元素必须为 1")
    if np.any(np.abs(r) > 1.0 + 1e-12):
        raise ValueError("相关系数绝对值不能超过 1")
    try:
        np.linalg.cholesky(r)
    except np.linalg.LinAlgError as exc:
        raise ValueError("相关矩阵非正定（Cholesky 分解失败），请检查各因子相关组合是否自洽") from exc
    return r


def sample_copula_factors(
    *,
    corr_matrix: np.ndarray | Sequence[Sequence[float]],
    bounds: RiskBounds,
    n_samples: int,
    seed: int = 42,
    e_shocks: np.ndarray | None = None,
) -> tuple[pd.DataFrame, np.ndarray]:
    """按高斯 Copula 分层正态得分秩重排法生成长度为 ``n_samples`` 的四因子样本表。

    Args:
        corr_matrix: 4×4 正定相关矩阵（顺序：价差、循环预算、造价、折现率偏移）。
        bounds: 风险因子上下界（复用 v0.4 ``RiskBounds``，映射区间与 ``uncertainty.py`` 一致）。
        n_samples: 样本数 N。
        seed: 随机种子（当未显式传入 ``e_shocks`` 时用于生成独立正态冲击）。
        e_shocks: 可选传入共享的 ``(N, 4)`` 独立标准正态矩阵（公共随机数 CRN 受控对比时使用）。

    Returns:
        ``(样本 DataFrame, 用于重排的 Z_corr 矩阵)``。样本 DataFrame 列名为英文因子键 + ``样本序号``。
    """
    r = np.asarray(corr_matrix, dtype=float)
    # 复用对称/正定校验逻辑（允许直接传 np.ndarray）
    build_correlation_matrix(preset="custom", custom_matrix=r)
    n = int(n_samples)
    if n < 2:
        raise ValueError("n_samples 须 ≥ 2")

    if e_shocks is None:
        rng = np.random.default_rng(int(seed))
        e = rng.standard_normal((n, 4))
    else:
        e = np.asarray(e_shocks, dtype=float)
        if e.shape != (n, 4):
            raise ValueError(f"e_shocks 形状必须为 ({n}, 4)，收到：{e.shape}")
    chol = np.linalg.cholesky(r)
    z_corr = e @ chol.T

    # 精确分层均匀分位点，每个因子列都重排同一组值（保证边际值集合严格相同、无并列秩）
    u_sorted = (np.arange(n, dtype=float) + 0.5) / float(n)
    u_mat = np.empty((n, 4), dtype=float)
    for j in range(4):
        order = np.argsort(z_corr[:, j], kind="mergesort")
        u_mat[order, j] = u_sorted

    b = bounds
    lows = np.array(
        [b.spread_mult_low, b.cycle_budget_mult_low, b.unit_cost_mult_low, b.discount_rate_shift_low],
        dtype=float,
    )
    highs = np.array(
        [b.spread_mult_high, b.cycle_budget_mult_high, b.unit_cost_mult_high, b.discount_rate_shift_high],
        dtype=float,
    )
    x = lows[None, :] + (highs - lows)[None, :] * u_mat

    df = pd.DataFrame(x, columns=list(FACTOR_KEYS))
    df.insert(0, "样本序号", np.arange(1, n + 1, dtype=int))
    return df, z_corr


def theoretical_spearman_from_gaussian(rho: float) -> float:
    """高斯 Copula 隐含线性相关 ``rho`` 对应的渐近 Spearman 秩相关 ``6/π · arcsin(rho/2)``。"""
    return float((6.0 / np.pi) * np.arcsin(float(rho) / 2.0))


def _tail_stats(npvs: np.ndarray, alpha: float) -> dict[str, float | int]:
    arr = np.asarray(npvs, dtype=float)
    n = len(arr)
    k = max(1, int(np.ceil(alpha * n)))
    sorted_arr = np.sort(arr)
    mean_v = float(np.mean(arr))
    p5 = float(np.quantile(arr, alpha))
    cvar_worst = float(np.mean(sorted_arr[:k]))
    var_loss_zero = max(0.0, -p5)
    return {
        "NPV均值(元)": mean_v,
        "NPV标准差(元)": float(np.std(arr, ddof=1)) if n > 1 else 0.0,
        "NPV中位数(元)": float(np.median(arr)),
        "P5分位NPV左尾门槛(元)": p5,
        "下行VaR_95相对均值(元)": mean_v - p5,
        "NPV亏损VaR_95相对零(元)": var_loss_zero,
        "CVaR_95平均最差NPV(元)": cvar_worst,
        "下行CVaR_95相对均值(元)": mean_v - cvar_worst,
        "CVaR尾部样本数k": int(k),
        "NPV小于0概率": float(np.mean(arr < 0.0)),
    }


def run_copula_risk_analysis(
    config: SimulationConfig,
    *,
    bounds: RiskBounds | None = None,
    params: CopulaRiskParams | None = None,
    schemes: Sequence[tuple[str, str | np.ndarray | Sequence[Sequence[float]]]] | None = None,
    progress_callback: Callable[[int, int], None] | None = None,
) -> CopulaRiskResult:
    """运行高斯 Copula 相关尾部风险对比分析（默认对比独立 LHS 与尾部不利共振 Copula）。

    Args:
        config: 主配置（不修改其指纹；物理与财务因子缩放规则与 v0.4 ``uncertainty.py`` 100% 一致）。
        bounds: 风险因子上下界（``RiskBounds``）。
        params: 样本数、尾部比例 α、随机种子与并行线程参数。
        schemes: 参与对比的方案列表，每项为 ``(方案键, preset名 或 4×4相关矩阵)``，例如：
            ``[("independent", "independent"), ("adverse_tail", "adverse_tail"), ("custom1", custom_R)]``。
            方案键的展示名：若为内置键则用 ``PRESET_LABELS``，自定义键直接用该键字符串。默认两方案对比。
        progress_callback: 可选进度回调 ``callback(done_count, total_count)``，在主线程中按物理任务完成实时调用。

    Returns:
        ``CopulaRiskResult``，包含方案对比表、尾部因子归因表、相关系数核验表、边际分层核验表与全量样本明细。
    """
    p = params or CopulaRiskParams()
    b = bounds or RiskBounds()
    base_disc = float(config.financial.discount_rate)
    if base_disc + float(b.discount_rate_shift_low) <= 0.005:
        raise ValueError(
            f"折现率偏移下限过低：基准折现率 {base_disc:.2%} + 下限 {b.discount_rate_shift_low:.2%} 必须 > 0.5%"
        )

    if schemes is None:
        scheme_specs: list[tuple[str, Any]] = [("independent", "independent"), ("adverse_tail", "adverse_tail")]
    else:
        if len(schemes) == 0:
            raise ValueError("schemes 不能为空列表")
        scheme_specs = list(schemes)

    # 1. 公共随机数：所有方案共享同一个标准正态冲击矩阵 E（保证受控实验，差异只来自 R）
    rng = np.random.default_rng(int(p.seed))
    e_shared = rng.standard_normal((int(p.n_samples), 4))

    scheme_mats: list[tuple[str, str, np.ndarray]] = []  # (key, label, R)
    for key, spec in scheme_specs:
        if isinstance(spec, str):
            mat = build_correlation_matrix(preset=spec)
            label = PRESET_LABELS.get(spec, spec)
        else:
            mat = build_correlation_matrix(preset="custom", custom_matrix=spec)
            label = PRESET_LABELS.get(key, key)
        scheme_mats.append((key, label, mat))

    scheme_factor_dfs: dict[str, pd.DataFrame] = {}
    phys_keys: dict[tuple[float, float], tuple[float, float]] = {}
    for key, _label, mat in scheme_mats:
        sdf, _z = sample_copula_factors(
            corr_matrix=mat, bounds=b, n_samples=int(p.n_samples), seed=int(p.seed), e_shocks=e_shared
        )
        scheme_factor_dfs[key] = sdf
        for s_m, c_m in zip(sdf["spread_mult"].to_numpy(), sdf["cycle_budget_mult"].to_numpy(), strict=True):
            rk = (round(float(s_m), 12), round(float(c_m), 12))
            # 物理计算严格使用样本原始精确浮点值，避免舍入键作为输入造成微元级口径偏差
            if rk not in phys_keys:
                phys_keys[rk] = (float(s_m), float(c_m))

    unique_phys_list = list(phys_keys.items())
    base_cycles = float(config.dispatch.max_cycles_per_day)
    base_unit_cost = float(config.financial.unit_cost_yuan_per_wh)
    base_add_capex = float(config.financial.additional_capex_yuan)

    # 2. 统一并行执行所有唯一物理情景（外层并发 inner LP 年份并行，经基准测试在 2 核机上吞吐量最高）
    workers = max(1, min(int(p.max_workers), 4, len(unique_phys_list) or 1))

    def _phys_job(item_pc: tuple[tuple[float, float], tuple[float, float]]) -> tuple[tuple[float, float], PhysicalRun]:
        key_pc, (s_mult, c_mult) = item_pc
        cfg_p = config.clone_with(dispatch={"max_cycles_per_day": base_cycles * c_mult})
        phys = run_physical_simulation(cfg_p, spread_multiplier=s_mult, keep_hourly=False, max_workers=2)
        return key_pc, phys

    phys_map: dict[tuple[float, float], PhysicalRun] = {}
    total_tasks = len(unique_phys_list)
    if workers > 1 and total_tasks > 1:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(_phys_job, pk) for pk in unique_phys_list]
            done_cnt = 0
            for fut in as_completed(futs):
                k_done, phys_done = fut.result()
                phys_map[k_done] = phys_done
                done_cnt += 1
                if progress_callback is not None:
                    progress_callback(done_cnt, total_tasks)
    else:
        for i, pk in enumerate(unique_phys_list, start=1):
            k_done, phys_done = _phys_job(pk)
            phys_map[k_done] = phys_done
            if progress_callback is not None:
                progress_callback(i, total_tasks)

    def _evaluate_one(s_m: float, c_m: float, u_m: float, d_s: float) -> dict[str, float | None]:
        disc = base_disc + d_s
        cfg_f = config.clone_with(
            dispatch={"max_cycles_per_day": base_cycles * c_m},
            financial={
                "unit_cost_yuan_per_wh": base_unit_cost * u_m,
                "additional_capex_yuan": base_add_capex * u_m,
                "discount_rate": disc,
            },
        )
        phys = phys_map[(round(s_m, 12), round(c_m, 12))]
        res = run_project_from_physical(phys, cfg_f)
        m = res.metrics
        irr_v = m["irr"]
        spb_v = m["static_payback_years"]
        disc_used = disc
        below_hurdle = 1.0 if (irr_v is None or float(irr_v) < disc_used - 1e-12) else 0.0
        return {
            "irr": None if irr_v is None else float(irr_v),
            "npv_yuan": float(m["npv_yuan"]),
            "static_payback": None if spb_v is None else float(spb_v),
            "discount_rate_used": disc_used,
            "irr_below_hurdle": below_hurdle,
        }

    all_sample_rows: list[dict[str, Any]] = []
    comp_rows: list[dict[str, Any]] = []
    driver_rows: list[dict[str, Any]] = []
    corr_rows: list[dict[str, Any]] = []
    marginal_rows: list[dict[str, Any]] = []
    summary_by_scheme: dict[str, Any] = {}
    u_sorted_ref = (np.arange(int(p.n_samples), dtype=float) + 0.5) / float(p.n_samples)

    for key, label, mat in scheme_mats:
        sdf = scheme_factor_dfs[key].copy()
        evals = [
            _evaluate_one(
                float(r["spread_mult"]),
                float(r["cycle_budget_mult"]),
                float(r["unit_cost_mult"]),
                float(r["discount_rate_shift"]),
            )
            for _, r in sdf.iterrows()
        ]
        for i, ev in enumerate(evals):
            r_fac = sdf.iloc[i]
            all_sample_rows.append(
                {
                    "方案键": key,
                    "方案标签": label,
                    "样本序号": int(r_fac["样本序号"]),
                    "价差系数": float(r_fac["spread_mult"]),
                    "循环预算系数": float(r_fac["cycle_budget_mult"]),
                    "造价系数": float(r_fac["unit_cost_mult"]),
                    "折现率偏移": float(r_fac["discount_rate_shift"]),
                    "折现率": float(ev["discount_rate_used"]),
                    "税前NPV(元)": ev["npv_yuan"],
                    "税前IRR": ev["irr"],
                    "静态回收期(年)": ev["static_payback"],
                    "NPV小于0": bool(float(ev["npv_yuan"]) < 0.0),
                    "IRR低于折现率(含无解)": bool(ev["irr_below_hurdle"] > 0.5),
                }
            )

        npvs = np.array([ev["npv_yuan"] for ev in evals], dtype=float)
        tstats = _tail_stats(npvs, float(p.alpha_tail))
        irrs_valid = np.array([float(ev["irr"]) for ev in evals if ev["irr"] is not None and np.isfinite(ev["irr"])], dtype=float)
        irr_none_cnt = int(len(evals) - len(irrs_valid))
        irr_below_prob = float(np.mean([ev["irr_below_hurdle"] for ev in evals]))

        comp_row: dict[str, Any] = {
            "方案键": key,
            "方案标签": label,
            "样本数N": int(p.n_samples),
            **tstats,
            "IRR均值(有效样本)": float(np.mean(irrs_valid)) if len(irrs_valid) else None,
            "IRR_P5分位(有效样本)": float(np.quantile(irrs_valid, float(p.alpha_tail))) if len(irrs_valid) else None,
            "IRR无解样本数": irr_none_cnt,
            "IRR低于折现率概率(含无解)": irr_below_prob,
        }
        comp_rows.append(comp_row)
        summary_by_scheme[key] = dict(comp_row)

        # 尾部驱动因子归因：最差 k 个 NPV 样本的平均因子取值 vs 全体均值
        k_tail = int(tstats["CVaR尾部样本数k"])
        worst_idx = np.argsort(npvs, kind="mergesort")[:k_tail]
        for fk, flabel in FACTOR_LABELS.items():
            vals_all = sdf[fk].to_numpy(dtype=float)
            vals_tail = vals_all[worst_idx]
            overall_mean = float(np.mean(vals_all))
            tail_mean = float(np.mean(vals_tail))
            driver_rows.append(
                {
                    "方案键": key,
                    "方案标签": label,
                    "因子": flabel,
                    "全体样本均值": overall_mean,
                    f"最差{k_tail}样本均值": tail_mean,
                    "尾部偏离幅度(尾部均值−全体均值)": tail_mean - overall_mean,
                }
            )

        # 相关系数核验与边际分层核验
        cols = list(FACTOR_KEYS)
        emp_pearson = sdf[cols].corr(method="pearson").to_numpy(dtype=float)
        emp_spearman = sdf[cols].corr(method="spearman").to_numpy(dtype=float)
        for i in range(4):
            for j in range(i + 1, 4):
                rho_t = float(mat[i, j])
                corr_rows.append(
                    {
                        "方案键": key,
                        "方案标签": label,
                        "因子对": f"{FACTOR_LABELS[cols[i]]} × {FACTOR_LABELS[cols[j]]}",
                        "目标隐含线性相关R_ij": rho_t,
                        "理论渐近Spearman(6/π·arcsin(R/2))": theoretical_spearman_from_gaussian(rho_t),
                        "经验Pearson相关系数": float(emp_pearson[i, j]),
                        "经验Spearman秩相关系数": float(emp_spearman[i, j]),
                        "Spearman偏差(经验−理论)": float(emp_spearman[i, j]) - theoretical_spearman_from_gaussian(rho_t),
                    }
                )
        for fk, flabel in FACTOR_LABELS.items():
            v = sdf[fk].to_numpy(dtype=float)
            lo_b = float(dict(zip(FACTOR_KEYS, (
                b.spread_mult_low, b.cycle_budget_mult_low, b.unit_cost_mult_low, b.discount_rate_shift_low
            ), strict=True))[fk])
            hi_b = float(dict(zip(FACTOR_KEYS, (
                b.spread_mult_high, b.cycle_budget_mult_high, b.unit_cost_mult_high, b.discount_rate_shift_high
            ), strict=True))[fk])
            u_from_x = np.sort((v - lo_b) / (hi_b - lo_b))
            max_strat_err = float(np.max(np.abs(u_from_x - u_sorted_ref)))
            marginal_rows.append(
                {
                    "方案键": key,
                    "方案标签": label,
                    "因子": flabel,
                    "样本最小值": float(np.min(v)),
                    "样本最大值": float(np.max(v)),
                    "边际分层最大误差(相对区间宽度)": max_strat_err,
                }
            )

    comp_df = pd.DataFrame(comp_rows)
    summary: dict[str, Any] = {
        "n_samples": int(p.n_samples),
        "alpha_tail": float(p.alpha_tail),
        "seed": int(p.seed),
        "scheme_count": len(scheme_mats),
        "schemes": summary_by_scheme,
    }
    if "independent" in summary_by_scheme and "adverse_tail" in summary_by_scheme:
        ind = summary_by_scheme["independent"]
        adv = summary_by_scheme["adverse_tail"]
        summary.update(
            {
                "independent_cvar_worst_npv_yuan": float(ind["CVaR_95平均最差NPV(元)"]),
                "adverse_cvar_worst_npv_yuan": float(adv["CVaR_95平均最差NPV(元)"]),
                "cvar_worsening_yuan": float(ind["CVaR_95平均最差NPV(元)"] - adv["CVaR_95平均最差NPV(元)"]),
                "cvar_worsening_pct_of_npv_std": (
                    float((ind["CVaR_95平均最差NPV(元)"] - adv["CVaR_95平均最差NPV(元)"]) / ind["NPV标准差(元)"])
                    if float(ind["NPV标准差(元)"]) > 1e-9
                    else None
                ),
                "independent_downside_cvar_rel_mean_yuan": float(ind["下行CVaR_95相对均值(元)"]),
                "adverse_downside_cvar_rel_mean_yuan": float(adv["下行CVaR_95相对均值(元)"]),
                "downside_cvar_rel_mean_worsening_yuan": float(
                    adv["下行CVaR_95相对均值(元)"] - ind["下行CVaR_95相对均值(元)"]
                ),
                "independent_npv_negative_prob": float(ind["NPV小于0概率"]),
                "adverse_npv_negative_prob": float(adv["NPV小于0概率"]),
                "independent_irr_below_prob": float(ind["IRR低于折现率概率(含无解)"]),
                "adverse_irr_below_prob": float(adv["IRR低于折现率概率(含无解)"]),
            }
        )
    # 汇总核验指标：边际分层最大误差（应 < 1e-12）
    summary["max_marginal_stratification_error"] = float(
        pd.DataFrame(marginal_rows)["边际分层最大误差(相对区间宽度)"].max()
    )

    assumptions = [
        "四个风险因子的缩放方式与 v0.4 uncertainty.py 完全一致：价差系数乘初始分时电价价差、循环预算系数乘 max_cycles_per_day、造价系数同时乘 unit_cost_yuan_per_wh 与 additional_capex_yuan、折现率偏移直接加减到基准折现率上。",
        "高斯 Copula 采用 Iman–Conover 型分层正态得分秩重排：各方案每个因子的边际样本值集合严格相同（分层均匀），因此方案间 NPV/CVaR 差异纯粹来自相关结构重排而非边际抽样波动；R=I 时退化为标准独立 LHS。",
        "公共随机数（CRN）设计：各方案共享同一组独立标准正态冲击矩阵 E，保证受控实验对比；相关系数 R 为隐含线性相关系数，对应渐近 Spearman 秩相关为 (6/π)·arcsin(R/2)。",
        "adverse_tail 预设由单因子宏观逆风载荷 (−0.80, −0.70, +0.70, +0.50) 生成，保证相关矩阵正定；它描述价差收窄、调用受限、造价超支、融资成本上行同向发生的宏观压力情景，属于模型设定的压力结构而非对真实市场相关系数的统计估计。",
        "CVaR_95 采用离散 Expected Shortfall 精确定义：NPV 升序排列后最差 k=⌈0.05·N⌉ 个样本的算术平均；同时报告相对均值下行口径（均值−P5 或 均值−CVaR）与相对零亏损阈值，消除 VaR 正负号歧义。",
        "IRR 低于折现率概率与 v0.4 一致将 IRR 无解（全周期未回本）计入分子，另单独报告 IRR 无解样本数；IRR 均值与 P5 分位基于有解样本计算。",
        "所有结果基于内置分时电价预设或合成价格序列与随机相关结构实跑得出（价格若为非官方预设属演示数据），模型指标以实际运行为准，不构成投资建议。",
    ]

    return CopulaRiskResult(
        params=p,
        bounds=b,
        summary=summary,
        comparison_df=comp_df,
        tail_drivers_df=pd.DataFrame(driver_rows),
        correlation_df=pd.DataFrame(corr_rows),
        marginal_df=pd.DataFrame(marginal_rows),
        samples_df=pd.DataFrame(all_sample_rows),
        assumptions=assumptions,
    )
