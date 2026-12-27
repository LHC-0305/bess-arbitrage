"""单时段偏差报价均值-CVaR 优化的 6 折点精确闭式求解引擎（零迭代、零线性规划依赖）。

问题定义
--------
在现货实时偏差报价中，给定：
- 价格场景向量 ``p ∈ R^S``（离散等权经验分布，允许负电价与尖峰电价）；
- 日前已中标净电量 ``q_da``（放电为正、充电为负，单位 kWh）；
- 净执行电量物理可行区间 ``[q_lo, q_hi]``；
- 免考核偏差带宽 ``band >= 0``（kWh）、超额偏差罚款率 ``pen_rate >= 0``（元/kWh）；
- 充电附加费用 ``fee >= 0``（元/kWh）、CVaR 置信水平 ``alpha ∈ (0, 1)``、风险厌恶权重 ``lam >= 0``。

第 ``s`` 个场景下执行净电量 ``q``（放电为正、充电为负）产生的双结算偏差相关成本为：
    cost_s(q) = (q_da - q)·p_s + fee·max(0, -q) + pen_rate·max(0, |q - q_da| - band)
目标函数（与 ``cvar_robust_mpc.py`` 中加性均值-CVaR 口径严格一致）：
    J(q) = (1/S) Σ_{s=1}^S cost_s(q) + lam · CVaR_α(cost(q))
其中 ``CVaR_α`` 为离散经验上尾条件均值（支持非整数尾部样本权重，等价于 Rockafellar-Uryasev 表示）。

6 折点结构定理（Exact Six-Kink Closed-Form Theorem）
---------------------------------------------------
令公共费用项 ``H(q) = fee·max(0, -q) + pen_rate·max(0, |q - q_da| - band)``。
1. **凸性**：当 ``pen_rate >= 0``、``fee >= 0``、``lam >= 0`` 时，``H(q)`` 为凸分段线性函数，
   线性项 ``(q_da - q)·p_s`` 亦为凸函数，故每个 ``cost_s(q)`` 均为凸分段线性函数；
   离散经验上尾均值 ``CVaR_α`` 是凸函数的组合（可由 R-U 变分式 ``min_η {η + 1/((1-α)S) Σ ζ_s}``
   对各 ``η`` 取下确界保持凸性得到），凸函数的非负加权和仍凸，故 ``J(q)`` 在 ``R`` 上为**凸分段线性函数**。
2. **折点有限性**：成本中场景相关部分 ``(q_da - q)·p_s`` 是关于 ``q`` 的纯线性函数（无折点），
   全部折点仅来自所有场景共享的公共项 ``H(q)``。``H(q)`` 的折点严格包含于集合
   ``{0, q_da - band, q_da + band}``（当 ``band = 0`` 时额外加入 ``q_da`` 保证边界折点被完整覆盖，
   ``band > 0`` 时多评估一个内部点 ``q_da`` 不影响精确最小值）。
3. **极小点存在性**：凸分段线性函数在闭区间 ``[q_lo, q_hi]`` 上的全局极小值必可在
   区间端点或内部折点处取得（多面体函数极小点集为非空紧凸多面体，其顶点必属候选集）。

因此**无需任何迭代求解器**，全局精确最优解必落在至多 6 个候选点的裁剪去重集内：
    C = unique( clip({q_lo, q_hi, 0, q_da - band, q_da, q_da + band}, q_lo, q_hi) )

本模块提供三种严格同口径的实现：
- ``solve_scalar_cvar_closed``：单问题，直接评估 ``(K, S)`` 真实成本矩阵并精确排序算 CVaR（最直观参考版）；
- ``solve_batch_cvar_closed``：``B`` 个独立场景矩阵问题（各题价格分布可不同），批量 ``np.sort`` 加速；
- ``solve_portfolio_cvar_closed``：``B`` 个储能单元共享同一现货价格场景集 ``p`` 的组合报价问题，
  场景排序与尾部均值仅计算一次，单问题边际求解时间降至亚微秒级。

所有闭式结果均在本项目单元测试中与 SciPy HiGHS 线性规划精确解做随机大规模逐题对拍验证。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

__all__ = [
    "ClosedFormCVARResult",
    "solve_scalar_cvar_closed",
    "solve_batch_cvar_closed",
    "solve_portfolio_cvar_closed",
    "solve_scalar_cvar_lp",
    "scenario_costs",
    "empirical_cvar_upper",
    "evaluate_cvar_objective",
]

_METHOD_NOTE = "6 折点结构定理精确闭式解（凸分段线性极小点候选集枚举，非近似启发式）"


@dataclass(frozen=True)
class ClosedFormCVARResult:
    """单问题闭式 CVaR 报价优化结果。"""

    q_opt: float
    c_opt: float
    d_opt: float
    deviation_kwh: float
    objective_yuan: float
    mean_cost_yuan: float
    cvar_cost_yuan: float
    n_candidates: int
    method_note: str = _METHOD_NOTE


def _validate_common(
    q_lo: np.ndarray,
    q_hi: np.ndarray,
    band: np.ndarray,
    pen_rate: float,
    fee: float,
    lam: float,
    alpha: float,
) -> None:
    """公共参数合法性校验（失败抛出带明确中文信息的 ValueError）。"""
    if not (0.0 < float(alpha) < 1.0):
        raise ValueError(f"alpha 必须严格位于 (0, 1) 内，收到 {alpha}")
    if float(lam) < 0.0 or not math.isfinite(float(lam)):
        raise ValueError(f"lam 必须为非负有限实数，收到 {lam}")
    if float(pen_rate) < 0.0 or not math.isfinite(float(pen_rate)):
        raise ValueError(f"pen_rate 必须为非负有限实数，收到 {pen_rate}")
    if float(fee) < 0.0 or not math.isfinite(float(fee)):
        raise ValueError(f"fee 必须为非负有限实数，收到 {fee}")
    arrays = {"q_lo": q_lo, "q_hi": q_hi, "band": band}
    for name, arr in arrays.items():
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name} 包含非有限值（NaN 或 Inf）")
    if np.any(band < 0.0):
        raise ValueError("免考核带宽 band 不能为负数")
    if np.any(q_lo > q_hi):
        raise ValueError("净执行电量下界 q_lo 不能大于上界 q_hi")


def _tail_counts(S: int, alpha: float) -> tuple[float, int, float]:
    """返回尾部总权重质量 ``tm = (1-α)S``、整样本数 ``kf`` 与小数权重 ``fr``。"""
    tm = (1.0 - alpha) * S
    kf = int(math.floor(tm + 1e-12))
    fr = tm - kf
    return tm, kf, fr


def _empirical_cvar_last_axis(mat: np.ndarray, alpha: float) -> np.ndarray:
    """沿最后一维精确计算离散经验 CVaR（支持非整数尾部样本权重）。"""
    S = mat.shape[-1]
    tm, kf, fr = _tail_counts(S, alpha)
    srt = np.sort(mat, axis=-1)
    out = srt[..., S - kf :].sum(axis=-1) if kf > 0 else np.zeros(mat.shape[:-1], dtype=float)
    if fr > 1e-12:
        out = out + fr * srt[..., S - kf - 1]
    return out / tm


def _build_candidates(
    q_da_b: np.ndarray,
    q_lo_b: np.ndarray,
    q_hi_b: np.ndarray,
    band_b: np.ndarray,
) -> np.ndarray:
    """构造裁剪后的 ``(B, 6)`` 候选净电量矩阵。"""
    b = q_da_b.size
    raw = np.stack(
        [
            q_lo_b,
            q_hi_b,
            np.zeros(b, dtype=float),
            q_da_b - band_b,
            q_da_b,
            q_da_b + band_b,
        ],
        axis=1,
    )
    return np.clip(raw, q_lo_b[:, None], q_hi_b[:, None])


def solve_scalar_cvar_closed(
    p_prices: np.ndarray | list[float],
    q_da: float,
    q_lo: float,
    q_hi: float,
    band: float,
    pen_rate: float,
    fee: float = 0.0,
    lam: float = 0.3,
    alpha: float = 0.95,
) -> ClosedFormCVARResult:
    """求解单个均值-CVaR 偏差报价问题（零迭代精确 6 折点闭式解）。

    参数
    ----
    p_prices : 现货价格场景序列（长度 S >= 2，单位元/kWh）。
    q_da : 日前净中标电量（kWh，放电为正、充电为负）。
    q_lo, q_hi : 实时可执行净电量物理上下界（kWh，须满足 ``q_lo <= q_hi``）。
    band : 免考核偏差带宽（kWh，非负）。
    pen_rate : 超额偏差罚款率（元/kWh，非负）。
    fee : 充电附加费用（元/kWh，非负）。
    lam : CVaR 风险厌恶权重（非负；``lam=0`` 退化为期望成本最小化）。
    alpha : CVaR 置信水平，须位于 ``(0, 1)``。
    """
    p = np.asarray(p_prices, dtype=float).ravel()
    if p.size < 2 or not np.all(np.isfinite(p)):
        raise ValueError("p_prices 必须为长度 >= 2 的有限实数数组")
    q_lo_arr = np.asarray([float(q_lo)], dtype=float)
    q_hi_arr = np.asarray([float(q_hi)], dtype=float)
    band_arr = np.asarray([float(band)], dtype=float)
    _validate_common(q_lo_arr, q_hi_arr, band_arr, float(pen_rate), float(fee), float(lam), float(alpha))

    # 标量候选裁剪去重
    raw_c = [float(q_lo), float(q_hi), 0.0, float(q_da) - float(band), float(q_da), float(q_da) + float(band)]
    cands = np.unique(np.clip(np.asarray(raw_c, dtype=float), float(q_lo), float(q_hi)))
    qm = cands[:, None]
    cm = (
        (float(q_da) - qm) * p[None, :]
        + float(fee) * np.maximum(0.0, -qm)
        + float(pen_rate) * np.maximum(0.0, np.abs(qm - float(q_da)) - float(band))
    )
    mean_c = cm.mean(axis=1)
    if float(lam) > 0.0:
        cv_c = _empirical_cvar_last_axis(cm, alpha)
        j_vals = mean_c + float(lam) * cv_c
    else:
        cv_c = np.zeros_like(mean_c)
        j_vals = mean_c

    idx = int(np.argmin(j_vals))
    best_q = float(cands[idx])
    best_c = max(0.0, -best_q)
    return ClosedFormCVARResult(
        q_opt=best_q,
        c_opt=best_c,
        d_opt=max(0.0, best_q),
        deviation_kwh=best_q - float(q_da),
        objective_yuan=float(j_vals[idx]),
        mean_cost_yuan=float(mean_c[idx]),
        cvar_cost_yuan=float(cv_c[idx]),
        n_candidates=int(cands.size),
    )


def solve_batch_cvar_closed(
    P: np.ndarray,
    q_da: np.ndarray | float,
    q_lo: np.ndarray | float,
    q_hi: np.ndarray | float,
    band: np.ndarray | float,
    pen_rate: float,
    fee: float = 0.0,
    lam: float = 0.3,
    alpha: float = 0.95,
    chunk_size: int = 8192,
) -> tuple[np.ndarray, np.ndarray]:
    """批量求解 ``B`` 个独立场景分布的均值-CVaR 偏差报价问题（向量解析化简 + 精确目标重算）。

    参数
    ----
    P : 形状 ``(B, S)`` 的价格场景矩阵（若为一维 ``(S,)`` 自动视为 ``(1, S)``）。
    q_da, q_lo, q_hi, band : 标量或长度 ``B`` 数组（支持 NumPy 广播到 ``(B,)``）。
    pen_rate, fee, lam, alpha : 全局参数。
    chunk_size : 分块大小，控制临时数组内存占用。

    返回
    ----
    (j_best, best_q) : 最优目标值与最优净执行电量数组（形状均为 ``(B,)``）。
        返回的 ``j_best`` 在选中 ``best_q`` 上通过精确成本矩阵与精确经验 CVaR 计算，
        与单题版 ``solve_scalar_cvar_closed`` 的最大目标差在 ``1e-12`` 量级内。
    """
    P_arr = np.asarray(P, dtype=float)
    if P_arr.ndim == 1:
        P_arr = P_arr[None, :]
    if P_arr.ndim != 2 or P_arr.shape[1] < 2:
        raise ValueError("P 必须为形状 (B, S>=2) 的二维价格矩阵")
    if not np.all(np.isfinite(P_arr)):
        raise ValueError("P 包含 NaN 或 Inf")
    B, S = P_arr.shape
    q_da_b = np.broadcast_to(np.asarray(q_da, dtype=float), (B,))
    q_lo_b = np.broadcast_to(np.asarray(q_lo, dtype=float), (B,))
    q_hi_b = np.broadcast_to(np.asarray(q_hi, dtype=float), (B,))
    band_b = np.broadcast_to(np.asarray(band, dtype=float), (B,))
    _validate_common(q_lo_b, q_hi_b, band_b, float(pen_rate), float(fee), float(lam), float(alpha))
    if int(chunk_size) < 1:
        raise ValueError("chunk_size 必须 >= 1")

    tm, kf, fr = _tail_counts(S, alpha)
    best_q_all = np.empty(B, dtype=float)
    j_best_all = np.empty(B, dtype=float)
    step = int(chunk_size)
    for start in range(0, B, step):
        end = min(B, start + step)
        b = end - start
        Pc = P_arr[start:end]
        mu = Pc.mean(axis=1)
        if float(lam) > 0.0:
            Ps = np.sort(Pc, axis=1)
            tl = Ps[:, :kf].sum(axis=1) if kf > 0 else np.zeros(b)
            tu = Ps[:, S - kf :].sum(axis=1) if kf > 0 else np.zeros(b)
            if fr > 1e-12:
                tl = tl + fr * Ps[:, kf]
                tu = tu + fr * Ps[:, S - kf - 1]
            mu_L = tl / tm
            mu_U = tu / tm
        else:
            mu_L = np.zeros(b, dtype=float)
            mu_U = np.zeros(b, dtype=float)

        cands = _build_candidates(q_da_b[start:end], q_lo_b[start:end], q_hi_b[start:end], band_b[start:end])
        qda_c = q_da_b[start:end, None]
        diff = qda_c - cands
        H = float(fee) * np.maximum(0.0, -cands) + float(pen_rate) * np.maximum(
            0.0, np.abs(diff) - band_b[start:end, None]
        )
        # 由 CVaR 平移性质 CVaR(Y + H) = H + CVaR(Y)（H 为场景无关常数）：
        # J(q) = mean(Y) + H + lam*(H + CVaR(Y)) = diff*mu + (1+lam)*H + lam*CVaR(Y)
        J = diff * mu[:, None] + (1.0 + float(lam)) * H
        if float(lam) > 0.0:
            cv_y = np.where(cands <= qda_c, diff * mu_U[:, None], diff * mu_L[:, None])
            J = J + float(lam) * cv_y

        idx = np.argmin(J, axis=1)
        best_q = cands[np.arange(b), idx]
        best_q_all[start:end] = best_q

        # 对选中的唯一 best_q 计算精确目标值（仅 (b, S) 一次，保证报告目标值与离散经验 CVaR 严格一致）
        best_q_col = best_q[:, None]
        qda_col = q_da_b[start:end, None]
        cm_best = (
            (qda_col - best_q_col) * Pc
            + float(fee) * np.maximum(0.0, -best_q_col)
            + float(pen_rate)
            * np.maximum(0.0, np.abs(best_q_col - qda_col) - band_b[start:end, None])
        )
        mean_best = cm_best.mean(axis=1)
        if float(lam) > 0.0:
            cv_best = _empirical_cvar_last_axis(cm_best, alpha)
            j_best = mean_best + float(lam) * cv_best
        else:
            j_best = mean_best
        j_best_all[start:end] = j_best

    return j_best_all, best_q_all


def solve_portfolio_cvar_closed(
    p_shared: np.ndarray | list[float],
    q_da: np.ndarray | list[float],
    q_lo: np.ndarray | float,
    q_hi: np.ndarray | float,
    band: np.ndarray | float,
    pen_rate: float,
    fee: float = 0.0,
    lam: float = 0.3,
    alpha: float = 0.95,
) -> tuple[np.ndarray, np.ndarray]:
    """共享现货价格场景的多储能单元组合报价精确闭式求解（亚微秒级单单元边际耗时）。

    适用于同一省级现货市场中的多储能柜/多交易单元联合实时偏差报价：所有单元面对同一组价格
    场景 ``p_shared``，但各自日前中标电量 ``q_da``、功率/SOC 折算净电量上下界 ``q_lo, q_hi``
    与免考核带宽 ``band`` 不同。场景排序与尾部均值仅计算一次并全局共享，复杂度从串行 LP 的
    ``O(B · LP_cost(S))`` 降为 ``O(S log S + B)``。

    参数
    ----
    p_shared : 共享价格场景向量（长度 S >= 2）。
    q_da : 各储能单元日前净中标电量（长度 B 数组或标量）。
    q_lo, q_hi, band : 标量或长度 B 数组。
    pen_rate, fee, lam, alpha : 全局成本与风险参数。

    返回
    ----
    (j_best, best_q) : 各单元最优目标值与最优净执行电量（形状均为 ``(B,)``）。
        注：``j_best`` 通过价格上下尾均值经 CVaR 平移恒等式精确计算，与直接对成本矩阵排序
        计算的经验 CVaR 在数学上严格恒等（仅有约 1e-13 元量级的浮点求和顺序差异）。
    """
    p = np.asarray(p_shared, dtype=float).ravel()
    if p.size < 2 or not np.all(np.isfinite(p)):
        raise ValueError("p_shared 必须为长度 >= 2 的有限实数数组")
    q_da_v = np.asarray(q_da, dtype=float).ravel()
    B = q_da_v.size
    if B < 1 or not np.all(np.isfinite(q_da_v)):
        raise ValueError("q_da 必须为非空有限实数数组")
    q_lo_v = np.broadcast_to(np.asarray(q_lo, dtype=float), (B,))
    q_hi_v = np.broadcast_to(np.asarray(q_hi, dtype=float), (B,))
    band_v = np.broadcast_to(np.asarray(band, dtype=float), (B,))
    _validate_common(q_lo_v, q_hi_v, band_v, float(pen_rate), float(fee), float(lam), float(alpha))

    S = p.size
    tm, kf, fr = _tail_counts(S, alpha)
    mu = float(np.mean(p))
    if float(lam) > 0.0:
        ps = np.sort(p)
        tl = float(ps[:kf].sum()) if kf > 0 else 0.0
        tu = float(ps[S - kf :].sum()) if kf > 0 else 0.0
        if fr > 1e-12:
            tl += fr * float(ps[kf])
            tu += fr * float(ps[S - kf - 1])
        mu_L = tl / tm
        mu_U = tu / tm
    else:
        mu_L = mu_U = 0.0

    cands = _build_candidates(q_da_v, q_lo_v, q_hi_v, band_v)
    diff = q_da_v[:, None] - cands
    H = float(fee) * np.maximum(0.0, -cands) + float(pen_rate) * np.maximum(
        0.0, np.abs(diff) - band_v[:, None]
    )
    J = diff * mu + (1.0 + float(lam)) * H
    if float(lam) > 0.0:
        J = J + float(lam) * np.where(cands <= q_da_v[:, None], diff * mu_U, diff * mu_L)

    idx = np.argmin(J, axis=1)
    best_q = cands[np.arange(B), idx]
    best_h = float(fee) * np.maximum(0.0, -best_q) + float(pen_rate) * np.maximum(
        0.0, np.abs(best_q - q_da_v) - band_v
    )
    diff_b = q_da_v - best_q
    if float(lam) > 0.0:
        cv_y = np.where(best_q <= q_da_v, diff_b * mu_U, diff_b * mu_L)
        j_best = diff_b * mu + best_h + float(lam) * (best_h + cv_y)
    else:
        j_best = diff_b * mu + best_h
    return j_best, best_q


def scenario_costs(p_prices, q: float, q_da: float, band: float, pen_rate: float, fee: float = 0.0) -> np.ndarray:
    """计算给定执行净电量 ``q`` 在各场景下的双结算相关成本向量 ``(S,)``（单位：元）。"""
    p = np.asarray(p_prices, dtype=float).ravel()
    if p.size == 0 or not np.all(np.isfinite(p)):
        raise ValueError("p_prices 必须是非空有限价格序列")
    qq, qda, b, pr, fe = float(q), float(q_da), float(band), float(pen_rate), float(fee)
    return (qda - qq) * p + fe * max(0.0, -qq) + pr * max(0.0, abs(qq - qda) - b)


def empirical_cvar_upper(costs, alpha: float) -> float:
    """离散等权经验分布的上尾 CVaR（支持非整数尾部样本权重，与 R-U 表示严格等价）。"""
    c = np.asarray(costs, dtype=float).ravel()
    if c.size == 0 or not np.all(np.isfinite(c)):
        raise ValueError("costs 必须是非空有限序列")
    if not (0.0 < float(alpha) < 1.0):
        raise ValueError(f"alpha 必须位于 (0, 1) 内，收到 {alpha}")
    srt = np.sort(c)
    s_cnt = c.size
    tail_mass = (1.0 - float(alpha)) * s_cnt
    k_full = int(math.floor(tail_mass + 1e-12))
    frac = tail_mass - k_full
    total = float(srt[s_cnt - k_full :].sum()) if k_full > 0 else 0.0
    if frac > 1e-12:
        total += frac * float(srt[s_cnt - k_full - 1])
    return total / tail_mass


def evaluate_cvar_objective(
    p_prices, q: float, q_da: float, band: float, pen_rate: float,
    fee: float = 0.0, lam: float = 0.3, alpha: float = 0.95,
) -> tuple[float, float, float]:
    """计算任意给定点 ``q`` 的目标分解 ``(mean_cost_yuan, cvar_cost_yuan, objective_yuan)``。"""
    costs = scenario_costs(p_prices, q, q_da, band, pen_rate, fee)
    mc = float(np.mean(costs))
    cv = empirical_cvar_upper(costs, alpha)
    return mc, cv, mc + float(lam) * cv


def solve_scalar_cvar_lp(
    p_prices, q_da: float, q_lo: float, q_hi: float, band: float,
    pen_rate: float, fee: float = 0.0, lam: float = 0.3, alpha: float = 0.95,
) -> ClosedFormCVARResult:
    """标准 Rockafellar–Uryasev 均值-CVaR 线性规划精确参考解（SciPy HiGHS 求解器）。

    变量布局 ``x = [q, u, v, eta, z_0, ..., z_{S-1}]``：
    - ``u`` 受 ``-q - u <= 0`` 约束（即 ``u >= -q``），在目标系数 ``fee >= 0`` 下最优处精确等于 ``max(0, -q)``；
    - ``v`` 受 ``q - v <= q_da + band`` 与 ``-q - v <= band - q_da`` 约束（即 ``v >= |q - q_da| - band``），
      在目标系数 ``pen_rate >= 0`` 下最优处精确等于 ``max(0, |q - q_da| - band)``；
    - ``z_s >= max(0, cost_s(q) - eta)`` 为尾部超额损失辅助变量，``eta`` 自由；
    - 目标 ``-mean(p)*q + fee*u + pen_rate*v + lam*(eta + sum(z_s)/((1-alpha)*S))``。

    返回前使用与闭式完全相同的 ``evaluate_cvar_objective`` 离散经验尾部公式重算目标分解，
    消除辅助变量数值松弛对报告指标的影响。该函数与基准脚本中的 LP 基准公式逐位同源。
    """
    from scipy.optimize import linprog

    p = np.asarray(p_prices, dtype=float).ravel()
    if p.size == 0 or not np.all(np.isfinite(p)):
        raise ValueError("p_prices 必须是非空有限价格序列")
    q_da, q_lo, q_hi, band = float(q_da), float(q_lo), float(q_hi), float(band)
    pen_rate, fee, lam, alpha = float(pen_rate), float(fee), float(lam), float(alpha)
    _validate_common(np.array([q_lo]), np.array([q_hi]), np.array([band]), pen_rate, fee, lam, alpha)

    s_cnt = p.size
    n_var = 4 + s_cnt
    obj = np.zeros(n_var, dtype=float)
    obj[0] = -float(np.mean(p))
    obj[1] = fee
    obj[2] = pen_rate
    obj[3] = lam
    obj[4:] = lam / ((1.0 - alpha) * s_cnt)

    a_ub = np.zeros((3 + s_cnt, n_var), dtype=float)
    b_ub = np.zeros(3 + s_cnt, dtype=float)
    a_ub[0, 0], a_ub[0, 1] = -1.0, -1.0
    b_ub[0] = 0.0
    a_ub[1, 0], a_ub[1, 2] = 1.0, -1.0
    b_ub[1] = q_da + band
    a_ub[2, 0], a_ub[2, 2] = -1.0, -1.0
    b_ub[2] = band - q_da
    for s in range(s_cnt):
        r = 3 + s
        a_ub[r, 0] = -p[s]
        a_ub[r, 1] = fee
        a_ub[r, 2] = pen_rate
        a_ub[r, 3] = -1.0
        a_ub[r, 4 + s] = -1.0
        b_ub[r] = -q_da * p[s]

    bounds = [(q_lo, q_hi), (0.0, None), (0.0, None), (None, None)] + [(0.0, None)] * s_cnt
    res = linprog(obj, A_ub=a_ub, b_ub=b_ub, bounds=bounds, method="highs")
    if not res.success or res.x is None:
        raise RuntimeError(f"HiGHS LP 求解失败: {res.message}")
    q_opt = min(q_hi, max(q_lo, float(res.x[0])))
    mc, cv, j_val = evaluate_cvar_objective(p, q_opt, q_da, band, pen_rate, fee, lam, alpha)
    return ClosedFormCVARResult(
        q_opt=q_opt,
        c_opt=max(0.0, -q_opt),
        d_opt=max(0.0, q_opt),
        deviation_kwh=q_opt - q_da,
        objective_yuan=j_val,
        mean_cost_yuan=mc,
        cvar_cost_yuan=cv,
        n_candidates=0,
        method_note="HiGHS 线性规划精确参考解（标准 R-U 线性化）",
    )
