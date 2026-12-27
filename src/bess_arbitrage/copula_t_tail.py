"""Student-t 肥尾 Copula 尾部风险建模、尾部依赖系数理论对账与 CVaR 分辨率研究（v0.6.0 模块 22）。

核心动机
--------
1. 高斯 Copula 的一个著名理论缺陷：只要相关系数 ``|ρ| < 1``，其**上下尾尾部依赖系数恒为 0**，
   即 ``lim_{q→0} P(U_j < q | U_i < q) = 0``——在渐近极端尾部，两个资产/因子终将“各走各的”。
   但电力市场极端价格波动、供应链冲击、极端天气导致的成本共振在肥尾数据中往往呈现**非零尾部相依**。
2. Student-t Copula（自由度 ``ν``）属于椭圆分布族，与高斯 Copula 有**完全相同的 Kendall's τ**
   ``τ = (2/π)·arcsin(ρ)``（单调秩相关不随 ν 改变），但具有对称非零尾部依赖系数：
   ``λ_L = λ_U = 2 · t_{ν+1, CDF}( -sqrt((ν+1)(1-ρ)/(1+ρ)) )``（ρ<1）。
   因此在**控制 Kendall τ 完全相同**的前提下对比 Gaussian 与 t（不同 ν），能把“肥尾联动”这一个变量干净剥离出来。
3. 借助模块 21 ``FastEnsembleEngine`` 的百万级/秒吞吐，本模块把 NPV 风险评估样本量推到 ``N = 10^6``，
   使 95% CVaR 的尾部平均样本数从 ``N=96`` 时的 ``k=5`` 提升到 ``k=50,000``（**恰好 10,000 倍**），
   并用多次独立 Monte Carlo 重复试验实测 CVaR 估计标准误的收敛曲线。

方向约定（无符号歧义）
----------------------
本模块采样得到的 Copula 均匀变量 ``u_j ∈ (0,1)`` **统一定义为“第 j 个因子的不利分位”**（``u_j`` 越大越不利）：
- 对“值越大 NPV 越好”的正效应因子（电价乘数、残值率、收益分成、电价增长率）：``x_j = lo + (hi-lo)·(1-u_j)``；
- 对“值越大 NPV 越差”的负效应因子（CAPEX 倍数、运维费率、运维增长率、折现率）：``x_j = lo + (hi-lo)·u_j``。
因此不利联合尾部就是 ``u_j`` 的**上尾**（``u_j > 1-q``，如 q=0.05 时 ``u_j > 0.95``）。
由 Student-t 对称性，上尾条件概率 ``P(u_j > 1-q | u_i > 1-q)`` 与标准公式对应的下尾条件概率 ``P(U_j < q | U_i < q)`` 完全相等。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import kendalltau, norm
from scipy.stats import t as student_t

from .fast_ensemble import (
    FACTOR_KEYS,
    FACTOR_LABELS,
    FACTOR_POSITIVE_FOR_NPV,
    EnsembleFactorBounds,
    FastEnsembleEngine,
)

COPULA_SCHEMES: dict[str, str] = {
    "independent": "独立分层抽样",
    "gaussian": "高斯 Copula",
    "t_df10": "Student-t Copula (ν=10)",
    "t_df4": "Student-t Copula (ν=4)",
    "t_df2_5": "Student-t Copula (ν=2.5)",
}

SCHEME_DF_MAP: dict[str, float | None] = {
    "independent": None,
    "gaussian": None,
    "t_df10": 10.0,
    "t_df4": 4.0,
    "t_df2_5": 2.5,
}

# 默认“不利分位”载荷：R_ij = a_i * a_j（i≠j），R_ii = 1。
# 单因子相关模型 R = diag(1-a²) + a aᵀ 在 |a_i|<1 时严格正定。
# 演示情景设定的中等正相关结构（非实证拟合参数，README 明确声明）。
DEFAULT_ADVERSE_LOADINGS: tuple[float, ...] = (0.65, 0.55, 0.60, 0.50, 0.55, 0.45, 0.60, 0.50)


def build_correlation_from_loadings(loadings: tuple[float, ...] | list[float] | np.ndarray) -> np.ndarray:
    """由单因子载荷向量 ``a`` 构造严格正定相关矩阵 ``R = diag(1-a²) + a aᵀ``。

    Parameters
    ----------
    loadings:
        长度等于因子数（8）且每个元素绝对值小于 1 的载荷序列。

    Returns
    -------
    np.ndarray
        ``(8, 8)`` 对称正定相关矩阵（对角线为 1，``R_ij = a_i*a_j``）。
    """
    a = np.asarray(loadings, dtype=float).ravel()
    if a.size != len(FACTOR_KEYS):
        raise ValueError(f"载荷向量长度须为 {len(FACTOR_KEYS)}，收到 {a.size}")
    if np.any(~np.isfinite(a)) or np.any(np.abs(a) >= 1.0):
        raise ValueError("载荷绝对值必须小于 1 且为有限数（保证相关矩阵正定且对角为 1）")
    r_mat = np.outer(a, a)
    np.fill_diagonal(r_mat, 1.0)
    return r_mat


def theoretical_tail_dependence(rho: float, nu: float | None, copula: str = "t") -> float:
    """计算二元 Student-t / 高斯 Copula 的理论尾部依赖系数 ``λ``。

    Parameters
    ----------
    rho:
        Copula 相关系数 ``ρ``（要求 ``-1 < rho <= 1``）。
    nu:
        Student-t 自由度 ``ν``（``t`` 族要求 ``nu > 0``）。
    copula:
        ``'t'`` 或 ``'gaussian'``（``'independent'`` 在 ``rho=0`` 时返回 0.0）。

    Returns
    -------
    float
        理论尾部依赖系数 λ ∈ [0, 1]。高斯在 ``rho < 1`` 时返回精确 0.0。
    """
    if not (-1.0 < float(rho) <= 1.0):
        raise ValueError("rho 须在 (-1, 1] 内")
    if copula == "independent":
        return 0.0
    if rho >= 1.0 - 1e-15:
        return 1.0
    if copula == "gaussian":
        # 高斯 Copula 理论极限：任意 |ρ|<1 均有 λ = 0
        return 0.0
    if copula != "t":
        raise ValueError(f"未知 copula 族：{copula}")
    if nu is None or float(nu) <= 0.0:
        raise ValueError("Student-t 自由度 ν 必须大于 0")
    nu_f = float(nu)
    arg = -np.sqrt((nu_f + 1.0) * (1.0 - rho) / (1.0 + rho))
    lam = 2.0 * float(student_t.cdf(arg, df=nu_f + 1.0))
    return min(1.0, max(0.0, lam))


def theoretical_kendall_tau(rho: float) -> float:
    """椭圆分布族（高斯与 Student-t 通用）理论 Kendall's τ：``2/π · arcsin(ρ)``。"""
    return float(2.0 / np.pi * np.arcsin(float(rho)))


def sample_copula_uniforms(
    n_samples: int,
    r_matrix: np.ndarray,
    *,
    copula: str = "t",
    nu: float | None = 4.0,
    seed: int = 42,
    stratify_marginals: bool = True,
) -> np.ndarray:
    """采样 ``N × 8`` 的 Copula 均匀变量（每列严格或近似 Uniform(0,1)）。

    生成机制
    --------
    - ``gaussian``：``Z = E @ Lᵀ``（多元标准正态，``L`` 为 ``R`` 的 Cholesky 因子），``U = Φ(Z)``；
    - ``t``：多元 t 的精确生成式 ``X = Z / sqrt(S)``，其中 ``Z`` 为与 ``R`` 相关的多元正态，
      ``S ~ χ²_ν / ν`` **按行独立抽样、与 Z 独立，同一行所有维度共享同一个尺度 S**
      （椭圆对称结构的核心——若给每列独立卡方就会破坏椭圆结构，单测用 Kendall τ 与经验协方差核验）；
    - ``independent``：直接生成独立 Latin 分层均匀序列（``R`` 忽略或须为单位阵）。

    当 ``stratify_marginals=True`` 时，对每列按秩次重排到精确中点分层序列 ``(k+0.5)/N``：
    秩重排是严格单调递增变换，**完全保持任意两列间的 Kendall's τ 不变**，同时把分层最大偏差压到精确 0。
    """
    n = int(n_samples)
    d = int(r_matrix.shape[0])
    if n <= 1:
        raise ValueError("n_samples 必须大于 1")
    if r_matrix.shape != (d, d) or d != len(FACTOR_KEYS):
        raise ValueError(f"相关矩阵形状须为 ({len(FACTOR_KEYS)}, {len(FACTOR_KEYS)})")
    rng = np.random.default_rng(int(seed))

    if copula == "independent":
        # 独立分层：每列一个独立随机置换的中点序列
        u_base = (np.arange(n, dtype=float) + 0.5) / n
        u_mat = np.empty((n, d), dtype=float)
        for j in range(d):
            u_mat[:, j] = u_base[rng.permutation(n)]
        return u_mat

    r_sym = 0.5 * (r_matrix + r_matrix.T)
    eigvals, eigvecs = np.linalg.eigh(r_sym)
    eigvals_clip = np.clip(eigvals, 1e-12, None)
    # 对称正定平方根 R^{1/2} = V diag(sqrt(λ)) Vᵀ，保证 Z = E @ R_half.T 的协方差为 R
    r_half = (eigvecs * np.sqrt(eigvals_clip)) @ eigvecs.T
    e_norm = rng.standard_normal((n, d))
    z_mat = e_norm @ r_half.T

    if copula == "gaussian":
        x_mat = z_mat
        if stratify_marginals:
            return _rank_stratify(x_mat)
        u_out = norm.cdf(x_mat)
        np.clip(u_out, 1e-12, 1.0 - 1e-12, out=u_out)
        return u_out

    if copula == "t":
        if nu is None or float(nu) <= 0.0:
            raise ValueError("Student-t Copula 自由度 ν 必须为正数")
        nu_f = float(nu)
        # 按行独立抽取 χ²_ν / ν 尺度，与 Z 独立
        scale = rng.chisquare(nu_f, size=n) / nu_f
        x_mat = z_mat / np.sqrt(scale)[:, None]
        if stratify_marginals:
            return _rank_stratify(x_mat)
        u_out = student_t.cdf(x_mat, df=nu_f)
        np.clip(u_out, 1e-12, 1.0 - 1e-12, out=u_out)
        return u_out

    raise ValueError(f"未知 copula 类型：{copula}（支持 'gaussian' / 't' / 'independent'）")


def _rank_stratify(x_mat: np.ndarray) -> np.ndarray:
    """对每一列独立做秩重排映射到精确中点分层序列 ``(r+0.5)/N``（保持全部秩次与 Kendall τ）。"""
    n, d = x_mat.shape
    u_sorted = (np.arange(n, dtype=float) + 0.5) / n
    u_out = np.empty((n, d), dtype=float)
    for j in range(d):
        order = np.argsort(x_mat[:, j], kind="mergesort")
        u_out[order, j] = u_sorted
    return u_out


def adverse_uniforms_to_factors(
    u_mat: np.ndarray,
    bounds: EnsembleFactorBounds | None = None,
) -> dict[str, np.ndarray]:
    """将“不利分位” ``u_j``（越大越不利）按因子正负效应方向映射回原始物理/财务因子区间。

    分层序列映射后：``x_j`` 也满足精确的分层边界（正效应因子按 ``1-u_j`` 映射后分层位置镜像），
    便于直接在批量引擎中评估。
    """
    u = np.asarray(u_mat, dtype=float)
    if u.ndim != 2 or u.shape[1] != len(FACTOR_KEYS):
        raise ValueError(f"u_mat 形状须为 (N, {len(FACTOR_KEYS)})")
    if np.any(u <= 0.0) or np.any(u >= 1.0):
        raise ValueError("Copula 均匀变量须严格落在 (0, 1) 开区间内")
    b = bounds or EnsembleFactorBounds()
    out: dict[str, np.ndarray] = {}
    for j, key in enumerate(FACTOR_KEYS):
        lo, hi = b.pair(key)
        uj = u[:, j]
        # u 越大越不利：正效应因子取值随 u 增大而减小（frac = 1-u），负效应因子取值随 u 增大而增大（frac = u）
        frac_in_interval = (1.0 - uj) if FACTOR_POSITIVE_FOR_NPV[key] else uj
        out[key] = lo + (hi - lo) * frac_in_interval
    return out


def _empirical_upper_tail_prob(u_mat: np.ndarray, i: int, j: int, q: float) -> float:
    """计算 ``P(u_j > 1-q | u_i > 1-q)``（``u`` 为不利分位，故 ``u > 1-q`` 为不利极端尾部）。"""
    cond_i = u_mat[:, i] > (1.0 - q)
    denom = int(np.sum(cond_i))
    if denom == 0:
        return 0.0
    both = cond_i & (u_mat[:, j] > (1.0 - q))
    return float(np.sum(both)) / float(denom)


def run_copula_tail_analysis(
    engine: FastEnsembleEngine,
    *,
    n_samples: int = 50_000,
    seed: int = 2026,
    bounds: EnsembleFactorBounds | None = None,
    loadings: tuple[float, ...] | list[float] | np.ndarray = DEFAULT_ADVERSE_LOADINGS,
    schemes: tuple[str, ...] | list[str] | None = None,
    tail_q_levels: tuple[float, ...] = (0.20, 0.10, 0.05, 0.02, 0.01),
    compute_kendall: bool = True,
) -> dict[str, Any]:
    """运行多方案 Copula 尾部风险对比分析（基于固定物理轨迹快速批量推演引擎）。

    Parameters
    ----------
    engine:
        模块 21 ``FastEnsembleEngine`` 实例。
    n_samples:
        每个方案评估的样本数（默认 50,000；模块支持到 1,000,000）。
    seed:
        随机种子（高斯与全部 t 方案共享同一组标准正态 ``E`` 的 CRN 公共随机数种子，保证公平对比）。
    bounds:
        8 因子区间边界；缺省用 ``EnsembleFactorBounds()``。
    loadings:
        不利分位空间载荷向量（构造 ``R``，gaussian 与所有 t 方案共享同一个 ``R``）。
    schemes:
        参与对比的方案键子集；缺省为 ``COPULA_SCHEMES`` 全部 5 个方案。
    tail_q_levels:
        尾部概率阈值序列 ``q``（``u > 1-q`` 为尾部事件）。
    compute_kendall:
        是否计算经验 Kendall's τ（大样本时使用抽样前 20,000 样本加速，同时记录实际计算样本量）。

    Returns
    -------
    dict
        包含 ``summary``、``risk_summary_df``、``tail_dependence_df``、``representative_pair_df``、
        ``kendall_df``、``marginal_df``、``npv_quantiles_df``、``npv_samples_preview`` 等。
    """
    b = bounds or EnsembleFactorBounds()
    n = int(n_samples)
    if n < 100:
        raise ValueError("n_samples 至少为 100（保证 CVaR 尾部统计有意义）")
    scheme_keys = list(schemes) if schemes is not None else list(COPULA_SCHEMES.keys())
    for sk in scheme_keys:
        if sk not in COPULA_SCHEMES:
            raise ValueError(f"未知方案：{sk}，可选 {list(COPULA_SCHEMES)}")

    r_adv = build_correlation_from_loadings(loadings)
    r_off_diag = r_adv[~np.eye(len(FACTOR_KEYS), dtype=bool)]
    rho_mean = float(np.mean(r_off_diag))
    tau_theory_mean = theoretical_kendall_tau(rho_mean)

    risk_rows: list[dict[str, Any]] = []
    tail_rows: list[dict[str, Any]] = []
    pair_rows: list[dict[str, Any]] = []
    kendall_rows: list[dict[str, Any]] = []
    marginal_rows: list[dict[str, Any]] = []
    q_rows: list[dict[str, Any]] = []
    npv_store: dict[str, np.ndarray] = {}
    u_store: dict[str, np.ndarray] = {}

    # 指定代表因子对：电价乘数（index 0）与初始投资倍数（index 1）在“不利分位”空间同向不利
    rep_i, rep_j = 0, 1
    kendall_n = min(n, 20_000)

    for sk in scheme_keys:
        nu = SCHEME_DF_MAP[sk]
        fam = "t" if nu is not None else ("gaussian" if sk == "gaussian" else "independent")
        u_mat = sample_copula_uniforms(
            n,
            r_adv,
            copula=fam,
            nu=nu,
            seed=int(seed) + 17,  # 统一基础种子：CRN 保证 gaussian 与各 t 共享同一个 E 与抽样秩
        )
        factors_mat = adverse_uniforms_to_factors(u_mat, b)
        res = engine.evaluate_factors(factors_mat)
        npv = res.columns["npv_yuan"]
        npv_store[sk] = npv
        u_store[sk] = u_mat

        s = res.summary
        risk_rows.append(
            {
                "方案键": sk,
                "方案名称": COPULA_SCHEMES[sk],
                "样本量N": n,
                "NPV均值(元)": s["npv_mean"],
                "NPV标准差(元)": s["npv_std"],
                "NPV_P5(元)": s["npv_p5"],
                "NPV_P1(元)": float(np.percentile(npv, 1)),
                "CVaR95尾部平均NPV(元)": s["npv_cvar95_tail_mean"],
                "CVaR95较独立方案恶化将后算": 0.0,  # 占位后回填
                "NPV小于0概率": s["prob_npv_negative"],
                "IRR低于折现率概率": s["prob_irr_below_hurdle"],
                "CVaR尾部样本数k": s["cvar_tail_count_k"],
            }
        )
        q_rows.append(
            {
                "方案名称": COPULA_SCHEMES[sk],
                "P5分位数(元)": s["npv_p5"],
                "P1分位数(元)": float(np.percentile(npv, 1)),
                "最小NPV(元)": float(np.min(npv)),
                "CVaR95尾部平均NPV(元)": s["npv_cvar95_tail_mean"],
            }
        )

        # 尾部依赖：全因子对（28 对）在 q 阈值下的理论 λ 与经验上尾条件概率
        for q in tail_q_levels:
            emp_list = []
            for i in range(len(FACTOR_KEYS)):
                for j in range(i + 1, len(FACTOR_KEYS)):
                    rho_ij = float(r_adv[i, j])
                    emp_p = _empirical_upper_tail_prob(u_mat, i, j, q)
                    emp_list.append(emp_p)
                    if (i, j) == (rep_i, rep_j):
                        th_lam = (
                            0.0
                            if sk in ("independent", "gaussian")
                            else theoretical_tail_dependence(rho_ij, nu, "t")
                        )
                        pair_rows.append(
                            {
                                "方案键": sk,
                                "方案名称": COPULA_SCHEMES[sk],
                                "尾部概率阈值q": float(q),
                                "代表因子对": f"{FACTOR_LABELS[FACTOR_KEYS[i]]} × {FACTOR_LABELS[FACTOR_KEYS[j]]}",
                                "理论尾部依赖λ": th_lam,
                                "经验条件概率P(j尾|i尾)": emp_p,
                                "理论极限λ_∞": th_lam,
                            }
                        )
            emp_arr = np.asarray(emp_list)
            # 对每对因子按各自真实 rho_ij 计算精确理论 λ 并求均值
            lam_exact_mean = float(
                np.mean(
                    [
                        theoretical_tail_dependence(float(r_adv[i, j]), nu, "t" if nu is not None else "gaussian")
                        if sk != "independent"
                        else 0.0
                        for i in range(len(FACTOR_KEYS))
                        for j in range(i + 1, len(FACTOR_KEYS))
                    ]
                )
            )
            tail_rows.append(
                {
                    "方案键": sk,
                    "方案名称": COPULA_SCHEMES[sk],
                    "尾部概率q": float(q),
                    "阈值(不利分位u)": float(1.0 - q),
                    "平均理论λ(按28对各自ρ)": lam_exact_mean,
                    "平均经验条件概率(28对均值)": float(np.mean(emp_arr)),
                    "条件概率标准差(跨28对)": float(np.std(emp_arr)),
                    "代表对经验条件概率": _empirical_upper_tail_prob(u_mat, rep_i, rep_j, q),
                    "代表对理论λ_ρ12": theoretical_tail_dependence(float(r_adv[rep_i, rep_j]), nu, "t" if nu is not None else "gaussian") if sk != "independent" else 0.0,
                }
            )


        # 边际分层核验：每列排序后与中点分层序列的最大偏差
        u_sorted_ref = (np.arange(n, dtype=float) + 0.5) / n
        for j, fkey in enumerate(FACTOR_KEYS):
            col_sorted = np.sort(u_mat[:, j])
            max_strat_dev = float(np.max(np.abs(col_sorted - u_sorted_ref)))
            marginal_rows.append(
                {
                    "方案键": sk,
                    "因子键": fkey,
                    "因子名称": FACTOR_LABELS[fkey],
                    "样本均值u(期望0.5)": float(np.mean(u_mat[:, j])),
                    "分层最大偏差": max_strat_dev,
                }
            )

        if compute_kendall:
            um = u_mat[:kendall_n]
            taus = []
            for i in range(len(FACTOR_KEYS)):
                for j in range(i + 1, len(FACTOR_KEYS)):
                    t_emp, _ = kendalltau(um[:, i], um[:, j])
                    rho_ij = float(r_adv[i, j]) if sk != "independent" else 0.0
                    taus.append(float(t_emp))
                    if (i, j) in ((0, 1), (2, 3), (0, 4)):
                        kendall_rows.append(
                            {
                                "方案键": sk,
                                "方案名称": COPULA_SCHEMES[sk],
                                "因子对": f"{FACTOR_LABELS[FACTOR_KEYS[i]]} × {FACTOR_LABELS[FACTOR_KEYS[j]]}",
                                "理论相关系数ρ": rho_ij,
                                "理论Kendall_tau": theoretical_kendall_tau(rho_ij),
                                "经验Kendall_tau": float(t_emp),
                                "Kendall绝对偏差": abs(float(t_emp) - theoretical_kendall_tau(rho_ij)),
                                "Kendall计算样本量": kendall_n,
                            }
                        )
            # 计算全部 28 对的平均绝对 Kendall 偏差
            taus_pair_err = []
            p_idx = 0
            for i in range(len(FACTOR_KEYS)):
                for j in range(i + 1, len(FACTOR_KEYS)):
                    rho_ij = float(r_adv[i, j]) if sk != "independent" else 0.0
                    taus_pair_err.append(abs(taus[p_idx] - theoretical_kendall_tau(rho_ij)))
                    p_idx += 1
            kendall_rows.append(
                {
                    "方案键": sk,
                    "方案名称": COPULA_SCHEMES[sk] + "（28对汇总）",
                    "因子对": "全部28对平均",
                    "理论相关系数ρ": rho_mean if sk != "independent" else 0.0,
                    "理论Kendall_tau": tau_theory_mean if sk != "independent" else 0.0,
                    "经验Kendall_tau": float(np.mean(taus)),
                    "Kendall绝对偏差": float(np.mean(taus_pair_err)),
                    "Kendall计算样本量": kendall_n,
                }
            )

    # 回填 CVaR 相对独立方案的恶化额（独立方案 CVaR - 本方案 CVaR：正值代表肥尾/相关导致尾部恶化）
    summary_map = {row["方案键"]: row for row in risk_rows}
    base_cvar = summary_map.get("independent", risk_rows[0])["CVaR95尾部平均NPV(元)"]
    for row in risk_rows:
        row["CVaR95尾部平均NPV(元)"] = float(row["CVaR95尾部平均NPV(元)"])
        # 直接用数值键重建干净列名
        row["CVaR95相对独立变化(元,负为恶化)"] = float(row["CVaR95尾部平均NPV(元)"] - base_cvar)
        del row["CVaR95较独立方案恶化将后算"]

    # 有限 q 下理论条件概率精确值：对 t / 高斯，P(U_j < q | U_i < q) = C(q,q)/q。
    # 高斯可用二元正态积分（bivariate_normal_cdf via scipy.stats.multivariate_normal.cdf 高精度非随机求积），
    # 这里补充进代表对表的“精确理论条件概率”列（替代近似 λ_∞ 数值列），使理论-经验偏差随 q 单调收敛可严格核验。
    from scipy.stats import multivariate_normal

    for pr in pair_rows:
        sk = pr["方案键"]
        q = pr["尾部概率阈值q"]
        rho12 = float(r_adv[rep_i, rep_j])
        nu = SCHEME_DF_MAP[sk]
        if sk == "independent":
            th_cond = q  # 独立时 P(U_j < q | U_i < q) = q；上尾 P(u_j>1-q|u_i>1-q) = q 相同
        elif sk == "gaussian":
            cov = np.array([[1.0, rho12], [rho12, 1.0]])
            from scipy.stats import norm as _norm
            zq = float(_norm.ppf(q))
            # 使用 scipy 数值积分计算标准二元正态象限概率（高精度确定性求积）
            cqq = float(multivariate_normal.cdf([zq, zq], mean=[0.0, 0.0], cov=cov, maxpts=10000, releps=1e-10, abseps=1e-12))
            th_cond = cqq / q
        else:
            # 二元 Student-t 的 C(q,q) = P(X1 < t_q, X2 < t_q)，t_q = t_{ν}^{-1}(q)
            from scipy.stats import t as _st

            tq = float(_st.ppf(q, df=float(nu)))
            # 对 ν 自由度多元 t：用一维积分精确计算 P(T1<tq, T2<tq)：
            # X = Z / sqrt(W)，P(Z1/sqrt(W)<tq, Z2/sqrt(W)<tq) = ∫_0^∞ φ(w) 条件概率（数值 Gauss-Laguerre 积分，确定性高精度）
            th_cond = _t_bivariate_lower_cond(tq, rho12, float(nu), q)
        pr["理论精确条件概率(有限q)"] = th_cond
        pr["经验-理论条件概率差"] = pr["经验条件概率P(j尾|i尾)"] - th_cond

    summary_out = {
        "n_samples": n,
        "seed": int(seed),
        "schemes": scheme_keys,
        "rho_mean_offdiag": rho_mean,
        "tau_theory_mean": tau_theory_mean,
        "rep_pair_rho": float(r_adv[rep_i, rep_j]),
        "rep_pair_lambda_gaussian": 0.0,
        "rep_pair_lambda_t_df10": theoretical_tail_dependence(float(r_adv[rep_i, rep_j]), 10.0, "t"),
        "rep_pair_lambda_t_df4": theoretical_tail_dependence(float(r_adv[rep_i, rep_j]), 4.0, "t"),
        "rep_pair_lambda_t_df2_5": theoretical_tail_dependence(float(r_adv[rep_i, rep_j]), 2.5, "t"),
        "independent_cvar95_tail_mean": float(base_cvar),
    }
    # 补充关键对比：高斯 vs t(ν=2.5) 的 CVaR95 与 NPV<0 概率差异
    if "gaussian" in summary_map and "t_df2_5" in summary_map:
        summary_out["t_df2_5_minus_gaussian_cvar_yuan"] = float(
            summary_map["t_df2_5"]["CVaR95尾部平均NPV(元)"] - summary_map["gaussian"]["CVaR95尾部平均NPV(元)"]
        )
        summary_out["t_df2_5_minus_gaussian_p5_yuan"] = float(
            summary_map["t_df2_5"]["NPV_P5(元)"] - summary_map["gaussian"]["NPV_P5(元)"]
        )

    # 各方案边际分层误差最大值（所有方案边际分层偏差应严格为 0.0，体现 LHS 秩重排性质）
    marginal_df = pd.DataFrame(marginal_rows)
    summary_out["max_marginal_stratification_deviation"] = float(marginal_df["分层最大偏差"].max())
    kendall_df = pd.DataFrame(kendall_rows)
    summary_out["max_kendall_abs_deviation"] = float(kendall_df["Kendall绝对偏差"].max()) if not kendall_df.empty else 0.0

    return {
        "summary": summary_out,
        "risk_summary_df": pd.DataFrame(risk_rows),
        "tail_dependence_df": pd.DataFrame(tail_rows),
        "representative_pair_df": pd.DataFrame(pair_rows),
        "kendall_df": kendall_df,
        "marginal_df": marginal_df,
        "npv_quantiles_df": pd.DataFrame(q_rows),
        "assumptions": [
            "演示情景设定：8 因子区间与相关载荷均为教学/压力测试设定，非历史市场实证拟合参数。",
            "高斯 Copula 与 Student-t Copula 共享完全相同的相关系数矩阵 R 与公共随机数流 E（CRN），仅改变 Copula 肥尾族与自由度 ν。",
            "椭圆 Copula 理论 Kendall τ = (2/π)arcsin(ρ) 与 ν 无关；t 分布对称，故上尾条件概率 P(u_j>1-q|u_i>1-q) 与标准下尾 P(U_j<q|U_i<q) 理论值相等。",
            "各方案 u_j 采用秩重排精确中点分层（LHS），使边缘分层最大偏差严格为 0，且严格保持 Kendall τ 不变；上尾为不利共振方向。",
            "风险指标基于固定物理轨迹推演（不重新优化 LP）；CVaR95 采用最差 ceil(0.05N) 个样本均值口径。",
        ],
    }


def _t_bivariate_lower_cond(tq: float, rho: float, nu: float, q: float) -> float:
    """用 SciPy ``multivariate_t.cdf`` 精确计算二元 Student-t 在分位 ``q`` 处的下尾条件概率 ``C(q,q)/q``。

    Sklar 定理下，自由度 ``ν``、尺度相关矩阵 ``R`` 的多元 t 分布其 Copula 为 ``C(u,v) = F_{t_ν,R}(t_ν^{-1}(u), t_ν^{-1}(v))``，
    故 ``P(U_j < q | U_i < q) = C(q,q)/q = F_{t_ν,R}(t_q, t_q) / q``。固定 QMC 随机种子保证重复调用严格确定。
    """
    from scipy.stats import multivariate_t

    shape = np.array([[1.0, float(rho)], [float(rho), 1.0]])
    try:
        cqq = float(
            multivariate_t.cdf(
                [float(tq), float(tq)],
                loc=[0.0, 0.0],
                shape=shape,
                df=float(nu),
                maxpts=200_000,
                epsrel=1e-9,
                epsabs=1e-12,
                rng=np.random.default_rng(202601),
            )
        )
    except TypeError:
        # 兼容旧版 SciPy（参数名 random_state / maxpts 位置）
        cqq = float(
            multivariate_t.cdf(
                [float(tq), float(tq)],
                loc=[0.0, 0.0],
                shape=shape,
                df=float(nu),
                maxpts=200_000,
                random_state=202601,
            )
        )
    # 数值保护
    return min(1.0, max(0.0, cqq / q))


def run_cvar_resolution_study(
    engine: FastEnsembleEngine,
    *,
    n_grid: tuple[int, ...] = (96, 200, 1_000, 5_000, 20_000, 100_000, 1_000_000),
    r_small: int = 40,
    r_large: int = 40,
    large_n_threshold: int = 100_000,
    alpha_tail: float = 0.05,
    seed: int = 6060,
    bounds: EnsembleFactorBounds | None = None,
    loadings: tuple[float, ...] | list[float] | np.ndarray = DEFAULT_ADVERSE_LOADINGS,
    copula: str = "t",
    nu: float = 4.0,
) -> dict[str, Any]:
    """实测 CVaR 尾部估计随样本量与尾部样本数 ``k`` 扩大的收敛规律（含 10,000× 尾部样本扩容）。

    设计要点
    --------
    - 对每个样本规模 ``N``，独立抽取 ``R`` 次样本（互不重复抽样序列），每次计算离散 CVaR：
      最差 ``k = ceil(alpha_tail × N)`` 个样本 NPV 的均值 ``CVaR_hat_r``；
    - 这 ``R`` 个独立估计的样本标准差 ``std(CVaR_hat)`` 就是 **CVaR 估计量的真实 Monte Carlo 标准误实测值**，
      不依赖正态近似假设，不编造理论误差棒；
    - 对比 v0.5 默认规模 ``N=96``（``k = ceil(0.05×96) = 5``）与 ``N=1,000,000``（``k=50,000``）：
      尾部样本数比 ``50,000 / 5 = 10,000.0``（**严格 10,000 倍**）。

    Parameters
    ----------
    engine:
        模块 21 批量推演引擎。
    n_grid:
        样本规模网格（须包含用于对比基线与目标规模）。
    r_small / r_large:
        小于 / 大于等于 ``large_n_threshold`` 的规模各自的独立重复次数；默认均为 ``40``（全网格统一 R=40），
        确保不同 N 的标准误 SE 在完全相同重复次数下严格可比（避免小 R 导致标准误本身估计失真）。
    alpha_tail:
        尾部概率比例（默认 0.05 对应 CVaR95）。
    seed:
        基础随机种子（每次重复用 ``seed + r`` 保证确定性可复现且各重复相互独立）。
    copula / nu:
        抽样使用的 Copula 族与自由度（默认 Student-t ν=4，亦可传 ``gaussian``）。

    Returns
    -------
    dict
        ``convergence_df``（各 N 的实测 k、CVaR 重复均值、标准误、分位区间）、``summary``、``assumptions``。
    """
    if not (0.0 < float(alpha_tail) < 1.0):
        raise ValueError("alpha_tail 须在 (0, 1) 内")
    b = bounds or EnsembleFactorBounds()
    r_adv = build_correlation_from_loadings(loadings)
    fam = "gaussian" if copula == "gaussian" else "t"

    rows: list[dict[str, Any]] = []
    for n_i, n_val in enumerate(n_grid):
        nv = int(n_val)
        k_tail = int(np.ceil(alpha_tail * nv))
        r_rep = int(r_large) if nv >= int(large_n_threshold) else int(r_small)
        est_list: list[float] = []
        mean_est_list: list[float] = []
        p5_est_list: list[float] = []
        for r_idx in range(r_rep):
            u_mat = sample_copula_uniforms(
                nv,
                r_adv,
                copula=fam,
                nu=nu,
                seed=int(seed) + 100_003 * (n_i + 1) + 97 * r_idx,
                stratify_marginals=True,
            )
            facs = adverse_uniforms_to_factors(u_mat, b)
            # compute_irr=False 加速纯 NPV 尾部估计（CVaR 定义只依赖 NPV，口径完全一致并在假设中说明）
            res = engine.evaluate_factors(facs, compute_irr=False)
            npv = res.columns["npv_yuan"]
            worst = np.partition(npv, k_tail - 1)[:k_tail]
            est_list.append(float(np.mean(worst)))
            mean_est_list.append(float(np.mean(npv)))
            p5_est_list.append(float(np.percentile(npv, 5.0)))

        est_arr = np.asarray(est_list, dtype=float)
        se_cvar = float(np.std(est_arr, ddof=1)) if r_rep > 1 else 0.0
        rows.append(
            {
                "样本量N": nv,
                "独立重复次数R": r_rep,
                "CVaR尾部样本数k": k_tail,
                "N与k比值(N/k)": float(nv) / float(k_tail),
                "CVaR重复估计均值(元)": float(np.mean(est_arr)),
                "CVaR实测标准误SE(元)": se_cvar,
                "CVaR估计P5(元)": float(np.percentile(est_arr, 5)),
                "CVaR估计P95(元)": float(np.percentile(est_arr, 95)),
                "CVaR的90%区间宽度(元)": float(np.percentile(est_arr, 95) - np.percentile(est_arr, 5)),
                "NPV总体均值估计(元)": float(np.mean(mean_est_list)),
                "P5估计的重复标准差(元)": float(np.std(p5_est_list, ddof=1)) if r_rep > 1 else 0.0,
            }
        )

    conv_df = pd.DataFrame(rows)
    first_row = conv_df.iloc[0]
    million_rows = conv_df.loc[conv_df["样本量N"] == 1_000_000]
    target_row = million_rows.iloc[0] if not million_rows.empty else conv_df.iloc[-1]

    k_ref = int(first_row["CVaR尾部样本数k"])
    k_tgt = int(target_row["CVaR尾部样本数k"])
    k_ratio = k_tgt / float(k_ref)
    se_ref = float(first_row["CVaR实测标准误SE(元)"])
    se_tgt = float(target_row["CVaR实测标准误SE(元)"])
    se_ratio = se_ref / se_tgt if se_tgt > 0.0 else float("inf")

    summary_out = {
        "n_baseline": int(first_row["样本量N"]),
        "k_baseline": k_ref,
        "n_target": int(target_row["样本量N"]),
        "k_target": k_tgt,
        "tail_sample_count_ratio_k_ratio": k_ratio,  # 严格 10,000.0（当 k 从 5 到 50,000 时）
        "tail_sample_count_is_exact_10000x": bool(abs(k_ratio - 10000.0) < 1e-12),
        "n_expansion_ratio": float(target_row["样本量N"]) / float(first_row["样本量N"]),
        "cvar_se_baseline_yuan": se_ref,
        "cvar_se_target_yuan": se_tgt,
        "cvar_se_reduction_ratio_measured": se_ratio,
        "cvar_mean_at_baseline_yuan": float(first_row["CVaR重复估计均值(元)"]),
        "cvar_mean_at_target_yuan": float(target_row["CVaR重复估计均值(元)"]),
        "cvar_mean_bias_abs_baseline_vs_target_yuan": abs(float(first_row["CVaR重复估计均值(元)"]) - float(target_row["CVaR重复估计均值(元)"])),
        "copula_family": copula,
        "nu": float(nu) if fam == "t" else None,
    }

    return {
        "convergence_df": conv_df,
        "summary": summary_out,
        "assumptions": [
            "CVaR 采用离散最差 k=ceil(alpha_tail·N) 个样本 NPV 均值口径（与模块 summary 完全一致）。",
            "CVaR 标准误为该 N 下 R 次相互独立 Monte Carlo 重复的 CVaR 估计值样本标准差（ddof=1）实测值，非理论公式编造。",
            "各次重复的随机种子确定性派生（seed 固定可完整复现整张表）；本实验只评估 NPV，故引擎关闭 IRR 计算以节省耗时，NPV 数值与开启 IRR 时逐位一致。",
            "抽样使用 Student-t 肥尾 Copula（默认 ν=4）与固定不利相关载荷矩阵，模拟真实肥尾环境下 CVaR 估计的难度。",
        ],
    }
