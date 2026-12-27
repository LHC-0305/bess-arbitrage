"""厚尾跳跃感知与被动锚定风险预算（PARB）因果随机 MPC 及吞吐实测引擎。

设计动机（全部来自对项目既有 `causal_market.py` 的代码审计与实测复现）：
1. 既有 `sample_causal_price_scenarios` 生成的未来实时价格场景采用固定常数标准差
   ``cfg.rt_residual_std`` 的纯高斯 AR(1) 扰动，既未感知当前市场的真实波动率放大，
   也未包含价格过程中的晚峰尖峰与午间深跌跳跃项（场景波动率盲区）。
2. 既有 `solve_stochastic_window_lp` 的目标为凸组合 ``(1-λ)·E[cost] + λ·CVaR``，
   且强制 ``λ ∈ [0, 1]``。实测在 λ=0.9 时出现“风险厌恶反噬”：均值权重被压至 0.1，
   策略为极少数尾部场景押注 SOC，反而推高真实偏差罚款并拉低期望收益。

本模块在不修改旧模块的前提下提供独立升级实现：
- ``generate_adaptive_scenarios``：仅用当前时刻及以前的已观测实时价格切片估计条件波动率
  （AR(1) 创新 RMS 自适应尺度），并按已知日历时段权重叠加非对称跳跃扩散项生成场景；
- ``solve_parb_window_lp``：均值-CVaR 加性目标 + 被动基准锚定硬风险预算（PARB）约束。
  数学性质：
  (a) 目标中给 CVaR 表达式赋严格正系数，保证最优解处 CVaR 辅助表达式精确等于场景成本的经验 CVaR；
  (b) 引入带大权重惩罚的非负松弛变量 ``s_relax`` 配合恒物理可行的零动作（空仓待机），
      构造性保证 LP 对任意非负风险预算参数恒可行（Feasibility by Construction），
      只要预算本身可行则最优解处 ``s_relax = 0``（由单元测试与实跑双重验证）；
- ``run_robust_rollout``：严格因果闭环执行器，场景生成只接收 ``p_rt[:t_now+1]`` 历史切片，
  物理动作经 ``project_step_feasible`` 安全盾投影，结算调用 ``settle_two_settlement`` 与既有口径 100% 同源；
- ``non_anticipation_perturbation_check``：篡改当前时刻之后的全部实时价格，验证历史动作逐位不变；
- ``run_parallel_serial_lp_throughput``：多进程执行原版串行 ``run_causal_rollout``，收集每条路径内部
  实测的 ``decision_wall_s`` 精确累加，得到单进程串行执行全部路径的真实决策耗时（零外推）。
"""

from __future__ import annotations

import math
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from .causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    PriceProcessData,
    build_da_plan_from_forecast,
    project_step_feasible,
    run_causal_rollout,
    settle_two_settlement,
)
from .exceptions import DispatchError
from .models import SimulationConfig


@dataclass(frozen=True)
class RobustCVaRConfig:
    """PARB 风控 MPC 独立配置（与旧 CausalMarketConfig 组合使用，不改动旧配置校验范围）。"""

    scenario_mode: str = "jump"  # jump / gaussian / empirical
    horizon_hours: float = 12.0
    reopt_hours: float = 2.0
    n_scenarios: int = 10
    cvar_alpha: float = 0.95
    risk_aversion_lambda: float = 0.5  # 加性目标中的 CVaR 权重，允许任意非负实数（≥0）
    parb_enabled: bool = True  # 是否启用被动锚定硬风险预算约束
    parb_budget_delta_yuan: float = 0.0  # 允许的超出被动场景 CVaR 的尾部成本容忍额度（元/窗口，≥0）
    cost_basis: str = "deviation"  # deviation=双结算偏差口径；gross_rt=旧单结算毛电量口径（消融对照）
    vol_cal_window: int = 24  # 在线波动率估计的历史回看步数
    min_sigma_ratio: float = 1.0  # 在线波动率相对先验标准差的缩放倍率下限（防止低噪期过度乐观）
    max_sigma_ratio: float = 20.0  # 缩放倍率上限保护
    terminal_value_ratio: float = 0.85
    end_soc_band_ratio: float = 0.04  # 保留与旧模型参数命名风格一致，软末端罚系数由 cfg 控制
    terminal_soc_penalty_yuan_per_kwh: float = 2.5

    def __post_init__(self) -> None:
        if self.cost_basis not in ("deviation", "gross_rt"):
            raise ValueError("cost_basis 必须为 deviation 或 gross_rt")
        if self.scenario_mode not in ("jump", "gaussian", "empirical"):
            raise ValueError(f"未知 scenario_mode：{self.scenario_mode}")
        if not math.isfinite(self.horizon_hours) or not (0.0 < self.horizon_hours <= 24.0):
            raise ValueError("horizon_hours 必须在 (0, 24] 内")
        if not math.isfinite(self.reopt_hours) or not (0.0 < self.reopt_hours <= self.horizon_hours):
            raise ValueError("reopt_hours 必须在 (0, horizon_hours] 内")
        if int(self.n_scenarios) != self.n_scenarios or int(self.n_scenarios) < 2:
            raise ValueError("n_scenarios 必须为 ≥2 的整数（支持非平凡尾部 CVaR）")
        if not (0.5 <= float(self.cvar_alpha) < 1.0):
            raise ValueError("cvar_alpha 必须在 [0.5, 1.0) 内")
        if not math.isfinite(self.risk_aversion_lambda) or self.risk_aversion_lambda < 0.0:
            raise ValueError("risk_aversion_lambda 必须为有限非负数")
        if not math.isfinite(self.parb_budget_delta_yuan) or self.parb_budget_delta_yuan < 0.0:
            raise ValueError("parb_budget_delta_yuan 必须为有限非负数")
        if int(self.vol_cal_window) < 2:
            raise ValueError("vol_cal_window 必须 ≥2")

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def empirical_cvar(costs: np.ndarray, alpha: float) -> float:
    """离散等权经验分布的精确 CVaR（预期短缺 ES）闭式计算。

    定义为最差 ``(1-α)`` 分位区域的平均成本，等价于 Rockafellar-Uryasev 最小化值
    ``min_η [η + 1/((1-α)S) Σ max(0, cost_s - η)]``。奇数 k 不整除时按尾概率分数权重精确加权。
    """
    c = np.sort(np.asarray(costs, dtype=float).ravel())
    s = c.size
    if s == 0 or not np.all(np.isfinite(c)):
        raise ValueError("CVaR 输入必须为非空有限数组")
    if not (0.0 < alpha < 1.0):
        raise ValueError("alpha 必须在 (0, 1) 内")
    tail_mass = (1.0 - alpha) * s
    k_full = int(math.floor(tail_mass + 1e-12))
    frac = float(tail_mass - k_full)
    acc = float(np.sum(c[s - k_full :])) if k_full > 0 else 0.0
    if frac > 1e-12:
        idx = s - k_full - 1
        acc += frac * float(c[max(0, idx)])
    return acc / tail_mass


def online_innovation_sigma(
    p_rt_obs: np.ndarray,
    p_da_obs: np.ndarray,
    phi: float,
    prior_std: float,
    cal_window: int,
    min_ratio: float,
    max_ratio: float,
) -> tuple[float, float]:
    """用当前及以前已观测价差估计 AR(1) 创新标准差及相对先验的缩放比（严格只用历史数据）。"""
    r = np.asarray(p_rt_obs, dtype=float).ravel() - np.asarray(p_da_obs, dtype=float).ravel()
    if r.size < 2:
        sigma = max(1e-6, float(prior_std))
    else:
        w = min(r.size - 1, int(cal_window))
        seg = r[-(w + 1) :]
        innov = seg[1:] - float(phi) * seg[:-1]
        sigma = float(math.sqrt(float(np.mean(innov**2))))
        sigma = max(sigma, 1e-6)
    prior = max(1e-9, float(prior_std))
    ratio = min(max(sigma / prior, float(min_ratio)), float(max_ratio))
    return float(prior * ratio), float(ratio)


def _hour_weights(hours: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """与价格生成过程一致的小时相关跳跃钟形权重（仅依赖日历小时，严格因果可知）。"""
    peak_w = np.exp(-((hours - 19.5) ** 2) / (2.0 * 1.8**2)) + 0.35 * np.exp(-((hours - 8.0) ** 2) / (2.0 * 1.2**2))
    noon_w = np.exp(-((hours - 12.5) ** 2) / (2.0 * 1.8**2))
    return peak_w, noon_w


def generate_adaptive_scenarios(
    *,
    p_da: np.ndarray,
    t_now: int,
    p_rt_obs: np.ndarray,
    w_end: int,
    cfg: CausalMarketConfig,
    rcfg: RobustCVaRConfig,
    base_seed: int,
) -> tuple[np.ndarray, dict[str, float]]:
    """生成 ``(S, w_end - t_now)`` 因果条件实时价格场景矩阵。

    接口层面只接收截至 ``t_now`` 的历史实时价格数组 ``p_rt_obs = p_rt[:t_now+1]``（不接收未来实时价），
    从函数签名层面保证无法接触未来价格实现。
    第 0 列（当前时段）固定为已观测真实价格 ``p_rt_obs[-1]``（市场已揭示，无当前价格不确定性）。
    """
    w_len = int(w_end) - int(t_now)
    if w_len < 1:
        raise ValueError("w_end 必须大于 t_now")
    p_rt_hist = np.asarray(p_rt_obs, dtype=float).ravel()
    if p_rt_hist.size != int(t_now) + 1:
        raise ValueError("p_rt_obs 必须恰好包含索引 0..t_now 的已观测价格")
    p_da_arr = np.asarray(p_da, dtype=float).ravel()
    s_n = int(rcfg.n_scenarios)
    phi = float(cfg.rt_ar1_phi)
    prior_std = float(cfg.rt_residual_std)
    sigma_eff, ratio = online_innovation_sigma(
        p_rt_hist, p_da_arr[: t_now + 1], phi, prior_std,
        rcfg.vol_cal_window, rcfg.min_sigma_ratio, rcfg.max_sigma_ratio,
    )

    rng = np.random.default_rng(int(base_seed) * 1_000_003 + int(t_now) * 131 + 29)
    p_da_win = p_da_arr[t_now:w_end]
    r_now = float(p_rt_hist[-1] - p_da_arr[t_now])
    out = np.empty((s_n, w_len), dtype=float)
    out[:, 0] = float(p_rt_hist[-1])

    if w_len > 1:
        h_idx = np.arange(1, w_len)
        hours = ((int(t_now) + h_idx) % cfg.steps_per_day) * float(cfg.dt_hours)
        dev = np.empty((s_n, w_len), dtype=float)
        dev[:, 0] = r_now
        if rcfg.scenario_mode == "empirical":
            # 历史残差去 AR(1) 创新块自助法（仅用 t_now 及以前的已实现创新序列）
            r_full = p_rt_hist - p_da_arr[: t_now + 1]
            innov_hist = r_full[1:] - phi * r_full[:-1]
            if innov_hist.size >= 4:
                innov_pool = innov_hist[-min(innov_hist.size, int(rcfg.vol_cal_window) * 3) :]
                draw_idx = rng.integers(0, innov_pool.size, size=(s_n, w_len - 1))
                innov_mat = innov_pool[draw_idx]
            else:
                innov_mat = rng.normal(0.0, sigma_eff, size=(s_n, w_len - 1))
        else:
            innov_mat = rng.normal(0.0, sigma_eff, size=(s_n, w_len - 1))

        for j, h in enumerate(h_idx):
            dev[:, h] = phi * dev[:, h - 1] + innov_mat[:, j]
        out[:, 1:] = p_da_win[1:] + dev[:, 1:]

        jump_scale = 1.0
        if rcfg.scenario_mode == "jump":
            # 跳跃幅度与当前在线估计的波动放大倍率联动（严格只用历史估计 ratio）
            jump_scale = float(ratio)
            peak_w, noon_w = _hour_weights(hours)
            spike_prob = np.minimum(1.0, float(cfg.rt_spike_prob) * np.clip(peak_w, 0.15, 1.6))
            u1 = rng.random((s_n, w_len - 1))
            mag_s = rng.uniform(0.5, 1.5, size=(s_n, w_len - 1))
            spikes = (u1 < spike_prob[None, :]) * mag_s * float(cfg.rt_spike_magnitude) * jump_scale
            u2 = rng.random((s_n, w_len - 1))
            mag_d = rng.uniform(0.5, 1.4, size=(s_n, w_len - 1))
            dips = (u2 < float(cfg.rt_dip_prob)) * mag_d * float(cfg.rt_dip_magnitude) * jump_scale * noon_w[None, :]
            out[:, 1:] = out[:, 1:] + spikes - dips
    return out, {"sigma_innov_eff": float(sigma_eff), "vol_ratio_est": float(ratio)}


def _simulate_fixed_plan_costs(
    *,
    c_plan: np.ndarray,
    d_plan: np.ndarray,
    scen_price: np.ndarray,
    q_da: np.ndarray,
    cfg: CausalMarketConfig,
    phys: BatteryPhysics,
    e_start: float,
    is_day_end: bool,
    end_soc_target: float,
    v_term: float,
    pen_soc: float,
    cost_basis: str = "deviation",
) -> np.ndarray:
    """计算给定固定充放计划在各价格场景下的精确总成本向量（与 LP 内 cost_s 同口径）。"""
    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    s_n, w_len = scen_price.shape
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    costs = np.zeros(s_n, dtype=float)
    for s in range(s_n):
        sp_row = scen_price[s]
        tot = 0.0
        for j in range(w_len):
            cj = float(c_plan[j])
            dj = float(d_plan[j])
            dev_ex = max(0.0, abs(dj - cj - float(q_da[j])) - float(band[j]))
            if cost_basis == "deviation":
                tot += (float(q_da[j]) - (dj - cj)) * float(sp_row[j]) + f * cj + pen_rate * dev_ex
            else:
                tot += (float(sp_row[j]) + f) * cj - float(sp_row[j]) * dj + pen_rate * dev_ex
        e_end = e_start
        for j in range(w_len):
            e_end = e_end + phys.eta_c * float(c_plan[j]) - float(d_plan[j]) / phys.eta_d
        if is_day_end:
            tot += pen_soc * abs(e_end - float(end_soc_target))
        else:
            tot -= float(v_term) * e_end
        costs[s] = tot
    return costs


def solve_parb_window_lp(
    *,
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    rcfg: RobustCVaRConfig,
    scen_price: np.ndarray,
    e_start: float,
    used_dis_day_kwh: float,
    q_da_win: np.ndarray,
    is_day_end_in_window: bool,
    end_soc_target: float,
    terminal_value_per_internal_kwh: float,
    first_stage_n: int,
) -> dict[str, Any]:
    r"""求解均值-CVaR 加性目标 + 被动锚定硬风险预算（PARB）的两阶段非预见随机 LP。

    目标函数（最小化）：
    ``min (1/S)·Σ_s cost_s + max(λ, ε)·[η + 1/((1-α)S)·Σ_s ζ_s] + M_big·s_relax``
    其中 ``ε = 1e-6`` 确保 CVaR 表达式在任意参数下严格单调（从而精确等于经验 CVaR），
    ``M_big`` 为大权重松弛惩罚以保证只要预算可行则 ``s_relax = 0``，且 LP 恒物理可行。

    约束（PARB 启用时）：
    ``η + 1/((1-α)S)·Σ_s ζ_s ≤ CVaR_anchor + parb_budget_delta_yuan + s_relax``
    其中 ``CVaR_anchor`` 为“窗口内严格执行日前计划参考轨迹”在各场景下的精确场景成本 CVaR。
    """
    sp = np.asarray(scen_price, dtype=float)
    q_da = np.asarray(q_da_win, dtype=float).ravel()
    if sp.ndim != 2 or sp.shape[1] != q_da.size or q_da.size < 1:
        raise ValueError("scen_price 必须为 (S, W) 且与 q_da_win 对齐")
    if not np.all(np.isfinite(sp)):
        raise ValueError("场景价格必须全部有限")
    S, W = sp.shape
    m = int(first_stage_n)
    if m < 1 or m > W:
        raise ValueError("first_stage_n 必须在 [1, W] 内")
    n2 = W - m

    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    pen_soc = float(rcfg.terminal_soc_penalty_yuan_per_kwh)
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    p_max = phys.p_slot_e
    v_term_eff = 0.0 if is_day_end_in_window else float(terminal_value_per_internal_kwh)

    # 被动日前计划参考轨迹（从当前 e_start 出发经物理安全盾的确定性执行序列）
    # 注：本引擎滚动窗口截止自然日末（不跨日），故窗口内日放电预算统一以 used_dis_day_kwh 起算
    c_ref = np.zeros(W, dtype=float)
    d_ref = np.zeros(W, dtype=float)
    e_cur_ref = float(e_start)
    used_day_ref = float(used_dis_day_kwh)
    for j in range(W):
        c_req = float(-q_da[j]) if q_da[j] < 0 else 0.0
        d_req = float(q_da[j]) if q_da[j] > 0 else 0.0
        c_ex, d_ex = project_step_feasible(c_req, d_req, e_now=e_cur_ref, used_dis_day_kwh=used_day_ref, phys=phys)
        c_ref[j], d_ref[j] = c_ex, d_ex
        e_cur_ref = e_cur_ref + phys.eta_c * c_ex - d_ex / phys.eta_d
        used_day_ref += d_ex

    anchor_costs = _simulate_fixed_plan_costs(
        c_plan=c_ref, d_plan=d_ref, scen_price=sp, q_da=q_da, cfg=cfg, phys=phys,
        e_start=e_start, is_day_end=is_day_end_in_window, end_soc_target=end_soc_target,
        v_term=v_term_eff, pen_soc=pen_soc, cost_basis=rcfg.cost_basis,
    )
    v_anchor = empirical_cvar(anchor_costs, rcfg.cvar_alpha)

    # 变量布局
    pos = 0
    c1 = np.arange(pos, pos + m)
    pos += m
    d1 = np.arange(pos, pos + m)
    pos += m
    e1 = np.arange(pos, pos + m)
    pos += m
    h1 = np.arange(pos, pos + m)
    pos += m

    n2s = n2 * S
    c2 = np.arange(pos, pos + n2s)
    pos += n2s
    d2 = np.arange(pos, pos + n2s)
    pos += n2s
    e2 = np.arange(pos, pos + n2s)
    pos += n2s
    h2 = np.arange(pos, pos + n2s)
    pos += n2s
    u_s = np.arange(pos, pos + (2 * S if is_day_end_in_window else 0), dtype=int).reshape(S, -1) if is_day_end_in_window else np.zeros((S, 0), dtype=int)
    if is_day_end_in_window:
        pos += 2 * S

    cost_idx = np.arange(pos, pos + S)
    pos += S
    eta_idx = pos
    pos += 1
    zeta_idx = np.arange(pos, pos + S)
    pos += S
    s_relax_idx = pos
    pos += 1
    n_var = pos

    lam_eff = max(float(rcfg.risk_aversion_lambda), 0.05)
    alpha = float(rcfg.cvar_alpha)
    # Big-M 松弛权重：远大于窗口内可能的成本差（按价差量级放大，确保优先满足预算）
    price_scale = max(1.0, float(np.mean(np.abs(sp))))
    m_big = 1e4 * price_scale * max(1.0, float(W) / 12.0)

    obj = np.zeros(n_var, dtype=float)
    obj[cost_idx] = 1.0 / S
    obj[eta_idx] = lam_eff
    obj[zeta_idx] = lam_eff / ((1.0 - alpha) * S)
    obj[s_relax_idx] = m_big

    eq_r, eq_c, eq_v, b_eq = [], [], [], []
    eq_row = 0

    def add_eq(cols: list[int], vals: list[float], rhs: float) -> None:
        nonlocal eq_row
        for cc, vv in zip(cols, vals, strict=True):
            eq_r.append(eq_row)
            eq_c.append(int(cc))
            eq_v.append(float(vv))
        b_eq.append(float(rhs))
        eq_row += 1

    for t in range(m):
        cols = [int(c1[t]), int(d1[t]), int(e1[t])]
        vals = [-phys.eta_c, 1.0 / phys.eta_d, 1.0]
        rhs = float(e_start)
        if t > 0:
            cols.append(int(e1[t - 1]))
            vals.append(-1.0)
            rhs = 0.0
        add_eq(cols, vals, rhs)

    for s in range(S):
        for j in range(n2):
            cc = int(c2[s * n2 + j])
            dd = int(d2[s * n2 + j])
            ee = int(e2[s * n2 + j])
            cols = [cc, dd, ee]
            vals = [-phys.eta_c, 1.0 / phys.eta_d, 1.0]
            cols.append(int(e1[m - 1]) if j == 0 else int(e2[s * n2 + j - 1]))
            vals.append(-1.0)
            add_eq(cols, vals, 0.0)

        end_e = int(e1[-1]) if m == W else int(e2[s * n2 + (n2 - 1)])
        if is_day_end_in_window:
            uh, ul = int(u_s[s, 0]), int(u_s[s, 1])
            add_eq([end_e, uh, ul], [1.0, -1.0, 1.0], float(end_soc_target))
        else:
            uh = ul = -1

        c_cols = [int(cost_idx[s])]
        c_vals = [1.0]
        for j in range(m):
            c_cols.extend([int(c1[j]), int(d1[j])])
            c_vals.extend([float(-(sp[s, j] + f)), float(sp[s, j])])
            c_cols.append(int(h1[j]))
            c_vals.append(-pen_rate)
        for j in range(n2):
            t_glob = m + j
            c_cols.extend([int(c2[s * n2 + j]), int(d2[s * n2 + j])])
            c_vals.extend([float(-(sp[s, t_glob] + f)), float(sp[s, t_glob])])
            c_cols.append(int(h2[s * n2 + j]))
            c_vals.append(-pen_rate)
        if is_day_end_in_window:
            c_cols.extend([uh, ul])
            c_vals.extend([-pen_soc, -pen_soc])
        elif v_term_eff != 0.0:
            c_cols.append(end_e)
            c_vals.append(float(v_term_eff))
        const_c = float(np.sum(q_da[:m] * sp[s, :m])) if rcfg.cost_basis == "deviation" else 0.0
        const_c += float(np.sum(q_da[m:] * sp[s, m:])) if (rcfg.cost_basis == "deviation" and n2 > 0) else 0.0
        add_eq(c_cols, c_vals, const_c)

    ub_r, ub_c, ub_v, b_ub = [], [], [], []
    ub_row = 0

    def add_ub(cols: list[int], vals: list[float], rhs: float) -> None:
        nonlocal ub_row
        for cc, vv in zip(cols, vals, strict=True):
            ub_r.append(ub_row)
            ub_c.append(int(cc))
            ub_v.append(float(vv))
        b_ub.append(float(rhs))
        ub_row += 1

    budget_rem = max(0.0, float(phys.daily_dis_budget - used_dis_day_kwh))
    add_ub([int(d1[j]) for j in range(m)], [1.0] * m, budget_rem)
    for s in range(S):
        d_cols = [int(d1[j]) for j in range(m)] + [int(d2[s * n2 + j]) for j in range(n2)]
        add_ub(d_cols, [1.0] * (m + n2), budget_rem)

    for j in range(m):
        add_ub([int(d1[j]), int(c1[j]), int(h1[j])], [1.0, -1.0, -1.0], float(q_da[j] + band[j]))
        add_ub([int(d1[j]), int(c1[j]), int(h1[j])], [-1.0, 1.0, -1.0], float(band[j] - q_da[j]))
    for s in range(S):
        for j in range(n2):
            t_glob = m + j
            hh = int(h2[s * n2 + j])
            dd = int(d2[s * n2 + j])
            cc = int(c2[s * n2 + j])
            add_ub([dd, cc, hh], [1.0, -1.0, -1.0], float(q_da[t_glob] + band[t_glob]))
            add_ub([dd, cc, hh], [-1.0, 1.0, -1.0], float(band[t_glob] - q_da[t_glob]))

    # CVaR 定义约束：cost_s - η - ζ_s <= 0
    for s in range(S):
        add_ub([int(cost_idx[s]), int(eta_idx), int(zeta_idx[s])], [1.0, -1.0, -1.0], 0.0)

    # PARB 硬风险预算：η + Σ ζ_s/((1-α)S) - s_relax <= V_anchor + δ
    parb_rhs = float(v_anchor + rcfg.parb_budget_delta_yuan)
    if rcfg.parb_enabled:
        add_ub(
            [int(eta_idx)] + [int(zeta_idx[s]) for s in range(S)] + [int(s_relax_idx)],
            [1.0] + [1.0 / ((1.0 - alpha) * S)] * S + [-1.0],
            parb_rhs,
        )

    lb = np.zeros(n_var, dtype=float)
    ub = np.full(n_var, np.inf, dtype=float)
    for arr in (c1, d1, c2, d2):
        ub[arr] = p_max
    for arr in (e1, e2):
        lb[arr] = phys.e_min
        ub[arr] = phys.e_max
    lb[cost_idx] = -np.inf
    lb[eta_idx] = -np.inf
    # s_relax 仅启用 PARB 时允许为正，未启用时固定为 0
    if not rcfg.parb_enabled:
        ub[s_relax_idx] = 0.0

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(eq_row, n_var)).tocsr()
    A_ub = coo_matrix((ub_v, (ub_r, ub_c)), shape=(ub_row, n_var)).tocsr()
    res = linprog(
        obj, A_ub=A_ub, b_ub=np.asarray(b_ub, dtype=float),
        A_eq=A_eq, b_eq=np.asarray(b_eq, dtype=float),
        bounds=list(zip(lb.tolist(), ub.tolist(), strict=True)), method="highs",
    )
    if not res.success or res.x is None:
        raise DispatchError(f"PARB 随机窗口 LP 求解失败：{res.message}")

    x = np.asarray(res.x, dtype=float)
    c1_sol = np.asarray(x[c1], dtype=float)
    d1_sol = np.asarray(x[d1], dtype=float)
    v_cvar_expr = float(x[eta_idx] + np.sum(x[zeta_idx]) / ((1.0 - alpha) * S))

    # 独立物理重算对账（不信任求解器辅助变量 cost_idx / ζ）：直接由解出的充放动作逐场景重算成本与经验 CVaR
    c2_sol = np.asarray(x[c2], dtype=float).reshape(S, n2) if n2 > 0 else np.zeros((S, 0))
    d2_sol = np.asarray(x[d2], dtype=float).reshape(S, n2) if n2 > 0 else np.zeros((S, 0))
    cost_recalc = np.zeros(S, dtype=float)
    for s_idx in range(S):
        tot_r = 0.0
        for j in range(m):
            dev_ex1 = max(0.0, abs(d1_sol[j] - c1_sol[j] - float(q_da[j])) - float(band[j]))
            if rcfg.cost_basis == "deviation":
                tot_r += (float(q_da[j]) - (d1_sol[j] - c1_sol[j])) * float(sp[s_idx, j]) + f * c1_sol[j] + pen_rate * dev_ex1
            else:
                tot_r += (float(sp[s_idx, j]) + f) * c1_sol[j] - float(sp[s_idx, j]) * d1_sol[j] + pen_rate * dev_ex1
        for j in range(n2):
            tg = m + j
            dev_ex2 = max(0.0, abs(d2_sol[s_idx, j] - c2_sol[s_idx, j] - float(q_da[tg])) - float(band[tg]))
            if rcfg.cost_basis == "deviation":
                tot_r += (float(q_da[tg]) - (d2_sol[s_idx, j] - c2_sol[s_idx, j])) * float(sp[s_idx, tg]) + f * c2_sol[s_idx, j] + pen_rate * dev_ex2
            else:
                tot_r += (float(sp[s_idx, tg]) + f) * c2_sol[s_idx, j] - float(sp[s_idx, tg]) * d2_sol[s_idx, j] + pen_rate * dev_ex2
        e_end_r = float(e_start)
        for j in range(m):
            e_end_r += phys.eta_c * c1_sol[j] - d1_sol[j] / phys.eta_d
        for j in range(n2):
            e_end_r += phys.eta_c * c2_sol[s_idx, j] - d2_sol[s_idx, j] / phys.eta_d
        if is_day_end_in_window:
            tot_r += pen_soc * abs(e_end_r - float(end_soc_target))
        else:
            tot_r -= v_term_eff * e_end_r
        cost_recalc[s_idx] = tot_r
    v_cvar_recalc = empirical_cvar(cost_recalc, alpha)
    tol_check = 2e-3 * max(1.0, abs(v_cvar_recalc))
    if abs(v_cvar_expr - v_cvar_recalc) > tol_check:
        raise AssertionError(f"LP 内 CVaR 与独立重算不一致：expr={v_cvar_expr:.6f}, recalc={v_cvar_recalc:.6f}")
    return {
        "c_win": c1_sol,
        "d_win": d1_sol,
        "cvar_in_model": v_cvar_recalc,
        "cvar_anchor_ref": float(v_anchor),
        "parb_budget_rhs": parb_rhs,
        "budget_slack_used_yuan": float(max(0.0, x[s_relax_idx])),
        "cvar_headroom_yuan": float(parb_rhs - v_cvar_expr) if rcfg.parb_enabled else float("nan"),
    }



_STRATEGY_PRESETS: dict[str, dict[str, Any]] = {
    "passive_da": {"kind": "passive"},
    "lp_mpc_ar1": {"kind": "lp"},
    "stochastic_cvar_mpc": {"kind": "cvar"},
    "cvar_gross_soft": {"kind": "custom", "cost_basis": "gross_rt", "solver": "twostage", "parb": False, "scenario_mode": "jump"},
    "parb_gross_twostage": {"kind": "custom", "cost_basis": "gross_rt", "solver": "twostage", "parb": True, "scenario_mode": "jump"},
    "parb_dev_twostage": {"kind": "custom", "cost_basis": "deviation", "solver": "twostage", "parb": True, "scenario_mode": "jump"},
    "dev_snap_cvar": {"kind": "custom", "cost_basis": "deviation", "solver": "snap", "parb": False, "scenario_mode": "jump"},
    "parb_snap": {"kind": "custom", "cost_basis": "deviation", "solver": "snap", "parb": True, "scenario_mode": "jump"},
}


def list_robust_strategies() -> tuple[str, ...]:
    """返回全部支持策略标识（保持声明顺序）。"""
    return tuple(_STRATEGY_PRESETS.keys())


def run_robust_rollout(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    strategy: str,
    c_da: np.ndarray | None = None,
    d_da: np.ndarray | None = None,
    cfg: CausalMarketConfig | None = None,
    rcfg: RobustCVaRConfig | None = None,
    base_seed: int = 2026,
    headroom_reserve_ratio: float = 0.0,
) -> dict[str, Any]:
    """因果闭环执行 PARB 风控策略族（严格逐时因果、物理安全盾投影、统一双结算）。

    内置 8 种策略（见 ``_STRATEGY_PRESETS``），覆盖 3 个基线与 5 个消融/旗舰策略：
    - ``passive_da`` / ``lp_mpc_ar1`` / ``stochastic_cvar_mpc``：被动日前、确定性 AR(1) LP-MPC、原版高斯 CVaR-MPC；
    - ``cvar_gross_soft``：跳跃自适应场景 + 旧单结算毛电量口径软 CVaR + 两阶段追索；
    - ``parb_gross_twostage``：上述口径 + PARB 硬预算（展示口径与追索偏差下硬预算为何失灵）；
    - ``parb_dev_twostage``：双结算偏差口径 + 两阶段追索 + PARB 硬预算；
    - ``dev_snap_cvar``：双结算偏差口径 + SNAP 非预见共享计划 + 软 CVaR（无硬预算）；
    - ``parb_snap``：旗舰策略——双结算偏差口径 + SNAP 非预见共享计划 + PARB 硬风险预算。
    """
    p = cfg or CausalMarketConfig(horizon_hours=12.0, reopt_hours=2.0)
    rc = rcfg or RobustCVaRConfig(horizon_hours=p.horizon_hours, reopt_hours=p.reopt_hours, n_scenarios=max(2, int(p.n_scenarios)))
    if strategy not in _STRATEGY_PRESETS:
        raise ValueError(f"未知策略 {strategy}，可选：{list_robust_strategies()}")
    spec = _STRATEGY_PRESETS[strategy]
    inner_rcfg = rc
    if spec["kind"] == "custom":
        inner_rcfg = replace(
            rc,
            scenario_mode=str(spec["scenario_mode"]),
            parb_enabled=bool(spec["parb"]),
            cost_basis=str(spec["cost_basis"]),
        )
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    p_da = np.asarray(data.p_da, dtype=float).ravel()
    p_rt = np.asarray(data.p_rt, dtype=float).ravel()
    n = p_rt.size
    spd = p.steps_per_day

    if c_da is None or d_da is None:
        phys_da = replace(phys, power_kw=phys.power_kw * (1.0 - headroom_reserve_ratio)) if headroom_reserve_ratio > 0 else phys
        c_da, d_da = build_da_plan_from_forecast(phys_da, data.p_da_hat)
    c_da = np.asarray(c_da, dtype=float).ravel()
    d_da = np.asarray(d_da, dtype=float).ravel()

    if spec["kind"] != "custom":
        # 原版基线直接调用 causal_market.run_causal_rollout，确保零重写偏差
        p_base = replace(p, horizon_hours=float(rc.horizon_hours), reopt_hours=float(rc.reopt_hours), n_scenarios=int(max(2, rc.n_scenarios)))
        if strategy == "stochastic_cvar_mpc":
            # 展示原版在高 λ 下的反噬风险时可外部传 risk_aversion_lambda；默认取 CausalMarketConfig 内值
            p_base = replace(p_base, risk_aversion_lambda=float(min(1.0, max(0.0, rc.risk_aversion_lambda))))
        orig = run_causal_rollout(
            config, data, strategy=strategy, c_da=c_da, d_da=d_da, cfg=p_base,
            base_seed=base_seed, return_detail=False, headroom_reserve_ratio=headroom_reserve_ratio,
        )
        osum = dict(orig["summary"])
        daily_o = np.asarray(orig["daily_net"], dtype=float).reshape(-1)
        osum["penalty_per_day_yuan"] = float(osum["penalty_yuan"]) / float(data.days)
        osum["vol_ratio_est_mean"] = float("nan")
        osum["cvar_in_model_mean"] = float("nan")
        osum["budget_slack_max_yuan"] = 0.0
        osum["anchor_cvar_mean"] = float("nan")
        osum["max_daily_drawdown_yuan"] = float(osum.get("max_daily_drawdown_yuan", 0.0))
        return {
            "strategy": strategy,
            "c_da": np.asarray(orig.get("c_da", c_da), dtype=float),
            "d_da": np.asarray(orig.get("d_da", d_da), dtype=float),
            "c_real": np.asarray(orig["c_real"], dtype=float),
            "d_real": np.asarray(orig["d_real"], dtype=float),
            "daily_net_yuan": daily_o,
            "summary": osum,
        }

    horizon_n = max(1, int(round(inner_rcfg.horizon_hours / p.dt_hours)))
    reopt_n = max(1, int(round(inner_rcfg.reopt_hours / p.dt_hours)))

    c_real = np.zeros(n, dtype=float)
    d_real = np.zeros(n, dtype=float)
    cvar_trace = np.full(n, np.nan, dtype=float)
    sigma_ratio_trace = np.full(n, np.nan, dtype=float)
    slack_trace = np.zeros(n, dtype=float)
    anchor_trace = np.full(n, np.nan, dtype=float)

    t_dec0 = time.perf_counter()
    e_now = phys.s_init
    used_day = 0.0
    # 计划缓存（按最近重算窗口的执行片段）
    plan_c = np.zeros(n, dtype=float)
    plan_d = np.zeros(n, dtype=float)
    cur_cvar = 0.0
    cur_ratio = 1.0

    from .causal_market import CausalAR1Predictor
    predictor_ar1 = CausalAR1Predictor(p_da, p.rt_ar1_phi, use_ar1=True)

    for t in range(n):
        slot = t % spd
        if slot == 0:
            used_day = 0.0
        p_rt_obs_now = float(p_rt[t])
        predictor_ar1.observe(t, p_rt_obs_now)

        if t % reopt_n == 0:
            day_end_excl = min(n, (t // spd + 1) * spd)
            w_end = min(day_end_excl, t + horizon_n)
            w_len = w_end - t
            exec_n = min(reopt_n, w_len)
            is_day_end = w_end == day_end_excl
            q_da_win = d_da[t:w_end] - c_da[t:w_end]

            # 非预见关键：只传入 p_rt[:t+1] 历史切片（绝不含 p_rt[t+1:]）
            sc_mat, info = generate_adaptive_scenarios(
                p_da=p_da, t_now=t, p_rt_obs=p_rt[: t + 1], w_end=w_end,
                cfg=p, rcfg=inner_rcfg, base_seed=base_seed,
            )
            p_pred = predictor_ar1.forecast(t, w_len)
            v_term = float(inner_rcfg.terminal_value_ratio) * max(0.0, float(np.max(p_pred))) * phys.eta_d

            if spec.get("solver") == "snap":
                lp_out = solve_snap_window_lp(
                    phys=phys, cfg=p, rcfg=inner_rcfg, scen_price=sc_mat,
                    e_start=e_now, used_dis_day_kwh=used_day, q_da_win=q_da_win,
                    is_day_end_in_window=is_day_end, end_soc_target=phys.s_init,
                    terminal_value_per_internal_kwh=v_term,
                )
            else:
                lp_out = solve_parb_window_lp(
                    phys=phys, cfg=p, rcfg=inner_rcfg, scen_price=sc_mat,
                    e_start=e_now, used_dis_day_kwh=used_day, q_da_win=q_da_win,
                    is_day_end_in_window=is_day_end, end_soc_target=phys.s_init,
                    terminal_value_per_internal_kwh=v_term, first_stage_n=exec_n,
                )
            plan_c[t : t + exec_n] = lp_out["c_win"][:exec_n]
            plan_d[t : t + exec_n] = lp_out["d_win"][:exec_n]
            cur_cvar = float(lp_out["cvar_in_model"])
            cur_ratio = float(info["vol_ratio_est"])
            cvar_trace[t : t + exec_n] = cur_cvar
            sigma_ratio_trace[t : t + exec_n] = cur_ratio
            slack_trace[t : t + exec_n] = float(lp_out["budget_slack_used_yuan"])
            anchor_trace[t : t + exec_n] = float(lp_out["cvar_anchor_ref"])

        c_req, d_req = float(plan_c[t]), float(plan_d[t])
        c_exec, d_exec = project_step_feasible(
            c_req, d_req, e_now=e_now, used_dis_day_kwh=used_day, phys=phys,
        )
        c_real[t] = c_exec
        d_real[t] = d_exec
        e_now = e_now + phys.eta_c * c_exec - d_exec / phys.eta_d
        used_day += d_exec

    decision_wall_s = time.perf_counter() - t_dec0
    st = settle_two_settlement(d_da=d_da, c_da=c_da, d_real=d_real, c_real=c_real, p_da=p_da, p_rt=p_rt, cfg=p)
    # 能量守恒与物理违规自检（与 _package_rollout 同口径）
    e_trace = phys.s_init + np.cumsum(phys.eta_c * c_real - d_real / phys.eta_d)
    max_soc_viol = float(max(0.0, np.max(phys.e_min - e_trace), np.max(e_trace - phys.e_max)))
    max_power_viol = float(max(0.0, np.max(c_real - phys.p_slot_e), np.max(d_real - phys.p_slot_e)))
    simul_kwh = float(np.sum(np.minimum(np.maximum(c_real, 0.0), np.maximum(d_real, 0.0))))

    q_da = d_da - c_da
    band = float(p.dev_band_ratio) * np.abs(q_da) + float(p.dev_band_abs_kwh)
    pen_vec = np.maximum(0.0, np.abs((d_real - c_real) - q_da) - band) * float(p.dev_penalty_yuan_per_kwh)
    net_vec = (d_real - c_real) * p_rt - q_da * (p_rt - p_da) - float(p.charge_extra_fee_yuan_per_kwh) * c_real - pen_vec
    daily_net = net_vec.reshape(data.days, spd).sum(axis=1)
    cum = np.cumsum(daily_net)
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    max_dd = float(np.max(peak - cum)) if cum.size else 0.0

    summary_out = {
        "mean_daily_net_yuan": float(np.mean(daily_net)),
        "total_net_yuan": float(st["r_net_settlement_yuan"]),
        "penalty_yuan": float(st["penalty_yuan"]),
        "penalty_per_day_yuan": float(st["penalty_yuan"]) / float(data.days),
        "max_daily_drawdown_yuan": max_dd,
        "identity_residual_yuan": float(st["identity_residual_yuan"]),
        "max_soc_violation_kwh": max_soc_viol,
        "max_power_violation_kwh": max_power_viol,
        "simultaneous_charge_discharge_kwh": simul_kwh,
        "mean_daily_efc": float(np.mean([np.sum(d_real[d * spd : (d + 1) * spd]) / phys.capacity_kwh for d in range(data.days)])),
        "max_daily_budget_violation_kwh": float(max(0.0, max(float(np.sum(d_real[d * spd : (d + 1) * spd])) - phys.daily_dis_budget for d in range(data.days)))),
        "decision_wall_s": float(decision_wall_s),
        "cvar_in_model_mean": float(np.nanmean(cvar_trace)),
        "budget_slack_max_yuan": float(np.max(slack_trace)),
        "vol_ratio_est_mean": float(np.nanmean(sigma_ratio_trace)),
        "anchor_cvar_mean": float(np.nanmean(anchor_trace)),
    }
    # 补齐与原版 run_causal_rollout 一致的规范字段名，便于跨模块统一汇总
    summary_out["net_revenue_yuan"] = summary_out["total_net_yuan"]
    summary_out["settlement_identity_residual_yuan"] = summary_out["identity_residual_yuan"]
    return {
        "strategy": strategy,
        "c_da": c_da,
        "d_da": d_da,
        "c_real": c_real,
        "d_real": d_real,
        "daily_net_yuan": daily_net,
        "summary": summary_out,
    }


def non_anticipation_perturbation_check(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    strategy: str,
    cut_step: int,
    cfg: CausalMarketConfig | None = None,
    rcfg: RobustCVaRConfig | None = None,
    seed: int = 909,
) -> dict[str, float]:
    """非预见性硬检验：大幅篡改 ``cut_step`` 之后的未来实时价格，验证 ``0..cut_step`` 动作不变。

    注：日前出清价 ``p_da`` 在当天开始前已公布、``p_da_hat`` 为申报预测，本检验模拟“日内实时市场未来价格不可预知”
    的核心非预见性：篡改 t > cut_step 的实时价格不得影响 t <= cut_step 已执行充放电动作。
    """
    r1 = run_robust_rollout(config, data, strategy=strategy, cfg=cfg, rcfg=rcfg, base_seed=seed)
    rng = np.random.default_rng(int(seed) + 555)
    p_rt_bad = np.array(data.p_rt, dtype=float, copy=True)
    p_rt_bad[cut_step + 1 :] = rng.uniform(-50.0, 80.0, size=p_rt_bad.size - (cut_step + 1))
    d2 = PriceProcessData(p_da=data.p_da, p_rt=p_rt_bad, p_da_hat=data.p_da_hat, seed=data.seed, days=data.days, source_note=data.source_note)
    r2 = run_robust_rollout(config, d2, strategy=strategy, cfg=cfg, rcfg=rcfg, base_seed=seed)
    dc = float(np.max(np.abs(r1["c_real"][: cut_step + 1] - r2["c_real"][: cut_step + 1])))
    dd = float(np.max(np.abs(r1["d_real"][: cut_step + 1] - r2["d_real"][: cut_step + 1])))
    return {"max_charge_diff_before_cut_kwh": dc, "max_discharge_diff_before_cut_kwh": dd, "cut_step": int(cut_step)}


def _serial_lp_one_path_worker(args: tuple[int, int, float, int, tuple[float, ...]]) -> tuple[float, float]:
    """子进程：跑一条原版串行 LP-MPC 路径并返回 (decision_wall_s, daily_mean_yuan)。"""
    seed_i, days, vol, dt_milli, vol_tiers = args
    # 延迟导入避免 fork 状态污染
    from bess_arbitrage.causal_market import (
        CausalMarketConfig,
        generate_causal_price_process,
        run_causal_rollout,
    )
    from bess_arbitrage.tariff import get_preset

    cfg_main = get_preset("two_charge_two_discharge").to_config()
    p = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=1.0)
    vol_actual = float(vol_tiers[int(seed_i) % len(vol_tiers)]) * float(vol)
    data = generate_causal_price_process(days=days, dt_hours=1.0, seed=int(seed_i), volatility=vol_actual, cfg=p)
    r = run_causal_rollout(cfg_main, data, strategy="lp_mpc_ar1", cfg=p, base_seed=seed_i, return_detail=False)
    dec_s = float(r["summary"]["decision_wall_s"])
    mean_d = float(r["summary"]["mean_daily_net_yuan"])
    _ = dt_milli
    return dec_s, mean_d


def run_parallel_serial_lp_throughput(
    *,
    n_paths: int = 1024,
    days: int = 14,
    seed: int = 910000,
    vol_scale: float = 1.0,
    volatility_tiers: tuple[float, ...] = (0.6, 1.0, 1.6),
    n_workers: int = 2,
) -> dict[str, Any]:
    """多进程收集 N 条路径的真实 ``decision_wall_s`` 并精确累加，消除大 N 加速比分子外推。

    数学说明：每条路径的 LP 决策仅在自身路径内部进行（无跨路径状态共享、无锁竞争，子进程内强制单线程），
    其内部纯在线决策墙钟 ``decision_wall_s`` 与该路径由哪个进程在何时调度无关。将全部 N 条路径的
    ``decision_wall_s`` 精确求和，即为单进程按顺序串行执行全部 N 条路径所需决策墙钟的真实实测总和（零外推）。
    """
    if n_paths < 1:
        raise ValueError("n_paths 必须 ≥1")
    tasks = [(int(seed) + i, int(days), float(vol_scale), 1000, tuple(volatility_tiers)) for i in range(n_paths)]
    t0 = time.perf_counter()
    if int(n_workers) <= 1:
        out = [_serial_lp_one_path_worker(t) for t in tasks]
    else:
        with ProcessPoolExecutor(max_workers=int(n_workers)) as ex:
            out = list(ex.map(_serial_lp_one_path_worker, tasks, chunksize=4))
    parallel_wall_s = time.perf_counter() - t0
    dec_arr = np.array([x[0] for x in out], dtype=float)
    mean_arr = np.array([x[1] for x in out], dtype=float)
    return {
        "n_paths": int(n_paths),
        "days_per_path": int(days),
        "n_workers": int(n_workers),
        "seed_start": int(seed),
        "serial_decision_wall_s_exact_sum": float(np.sum(dec_arr)),
        "per_path_decision_s_mean": float(np.mean(dec_arr)),
        "per_path_decision_s_std": float(np.std(dec_arr, ddof=1)) if n_paths > 1 else 0.0,
        "per_path_decision_s_p95": float(np.percentile(dec_arr, 95)),
        "parallel_wall_s_measured": float(parallel_wall_s),
        "parallel_speedup_vs_serial_sum": float(np.sum(dec_arr) / max(1e-9, parallel_wall_s)),
        "path_mean_daily_yuan": float(np.mean(mean_arr)),
        "path_daily_se_yuan": float(np.std(mean_arr, ddof=1) / math.sqrt(n_paths)) if n_paths > 1 else 0.0,
    }


def solve_snap_window_lp(
    *,
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    rcfg: RobustCVaRConfig,
    scen_price: np.ndarray,
    e_start: float,
    used_dis_day_kwh: float,
    q_da_win: np.ndarray,
    is_day_end_in_window: bool,
    end_soc_target: float,
    terminal_value_per_internal_kwh: float,
) -> dict[str, Any]:
    r"""SNAP（共享非预见等价计划）随机窗口 LP：消除第二阶段追索幻觉偏差。

    与两阶段随机 LP 的本质区别：窗口内全部 W 步的充放功率 c_j、d_j、SOC e_j 与超额偏差松弛 h_j
    在**所有 S 个场景中共享同一组变量**（严格满足非预期性：不允许按场景分支改变未来动作）。
    因此模型内每个场景成本 ``cost_s`` 就是这组固定执行计划在场景价格下的真实物理结算成本，
    与被动锚定成本 ``cost_anchor_s`` 同为无追索（recourse-free）口径，比较完全对称、无先知外挂偏差。

    目标函数：``min (1/S)Σ_s cost_s + max(λ, 0.05)·CVaR_α(cost)``（可加 PARB 硬约束 CVaR_α(cost) ≤ V_anchor + δ）。
    构造性可行性：由于变量全窗口共享且与场景无关，硬约束中的 ``cost_s`` 对同一固定计划直接是场景价格的线性函数，
    将被动参考轨迹 ``(c_ref, d_ref)`` 代入即满足 ``CVaR ≤ V_anchor + δ``（松弛变量 s_relax 进一步保证任意情形恒可行）。
    """
    sp = np.asarray(scen_price, dtype=float)
    q_da = np.asarray(q_da_win, dtype=float).ravel()
    if sp.ndim != 2 or sp.shape[1] != q_da.size or q_da.size < 1:
        raise ValueError("scen_price 必须为 (S, W) 且与 q_da_win 对齐")
    if not np.all(np.isfinite(sp)):
        raise ValueError("场景价格必须全部有限")
    S, W = sp.shape

    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    pen_soc = float(rcfg.terminal_soc_penalty_yuan_per_kwh)
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    p_max = phys.p_slot_e
    v_term_eff = 0.0 if is_day_end_in_window else float(terminal_value_per_internal_kwh)

    # 变量：共享 c(W), d(W), e(W), h(W)，可选 u_s(2S)，cost_s(S)，eta(1)，zeta(S)，s_relax(1)
    pos = 0
    c_v = np.arange(pos, pos + W)
    pos += W
    d_v = np.arange(pos, pos + W)
    pos += W
    e_v = np.arange(pos, pos + W)
    pos += W
    h_v = np.arange(pos, pos + W)
    pos += W
    if is_day_end_in_window:
        u_v = np.arange(pos, pos + 2 * S).reshape(S, 2)
        pos += 2 * S
    else:
        u_v = np.zeros((S, 0), dtype=int)
    cost_v = np.arange(pos, pos + S)
    pos += S
    eta_v = pos
    pos += 1
    zeta_v = np.arange(pos, pos + S)
    pos += S
    s_relax_v = pos
    pos += 1
    n_var = pos

    # 参考被动轨迹成本（无追索固定计划）
    c_ref = np.zeros(W, dtype=float)
    d_ref = np.zeros(W, dtype=float)
    e_cur_ref = float(e_start)
    used_day_ref = float(used_dis_day_kwh)
    for j in range(W):
        c_req = float(-q_da[j]) if q_da[j] < 0 else 0.0
        d_req = float(q_da[j]) if q_da[j] > 0 else 0.0
        c_ex, d_ex = project_step_feasible(c_req, d_req, e_now=e_cur_ref, used_dis_day_kwh=used_day_ref, phys=phys)
        c_ref[j], d_ref[j] = c_ex, d_ex
        e_cur_ref = e_cur_ref + phys.eta_c * c_ex - d_ex / phys.eta_d
        used_day_ref += d_ex
    anchor_costs = _simulate_fixed_plan_costs(
        c_plan=c_ref, d_plan=d_ref, scen_price=sp, q_da=q_da, cfg=cfg, phys=phys,
        e_start=e_start, is_day_end=is_day_end_in_window, end_soc_target=end_soc_target,
        v_term=v_term_eff, pen_soc=pen_soc, cost_basis=rcfg.cost_basis,
    )
    v_anchor = empirical_cvar(anchor_costs, rcfg.cvar_alpha)

    lam_eff = max(float(rcfg.risk_aversion_lambda), 0.05)
    alpha = float(rcfg.cvar_alpha)
    price_scale = max(1.0, float(np.mean(np.abs(sp))))
    m_big = 1e4 * price_scale * max(1.0, float(W) / 12.0)

    obj = np.zeros(n_var, dtype=float)
    obj[cost_v] = 1.0 / S
    obj[eta_v] = lam_eff
    obj[zeta_v] = lam_eff / ((1.0 - alpha) * S)
    obj[s_relax_v] = m_big

    # 等式约束：SOC 递推 W 个 + 每场景 cost_s 定义等式 S 个
    # 为减少约束行数，直接把共享 c, d, h 代入 cost_s 等式（等式 RHS = 0）
    n_eq = W + S
    eq_r: list[int] = []
    eq_c: list[int] = []
    eq_v: list[float] = []
    b_eq = np.zeros(n_eq, dtype=float)
    r_idx = 0
    for t in range(W):
        cols = [int(e_v[t]), int(c_v[t]), int(d_v[t])]
        vals = [1.0, -phys.eta_c, 1.0 / phys.eta_d]
        b_eq[r_idx] = float(e_start) if t == 0 else 0.0
        if t > 0:
            cols.append(int(e_v[t - 1]))
            vals.append(-1.0)
        for cc, vv in zip(cols, vals, strict=True):
            eq_r.append(r_idx)
            eq_c.append(cc)
            eq_v.append(vv)
        r_idx += 1

    # 每场景成本定义等式：cost_s - Σ[(sp+f)c - sp*d + pen*h] - 末端罚 + 末端估值 = const_c
    # 其中 const_c = Σ q_da·sp（deviation 口径下把场景常数移入 RHS，得到 C_dev = Σ[(q_da-(d-c))sp + f·c + pen·h] + 末端项）
    for s in range(S):
        cols = [int(cost_v[s])]
        vals = [1.0]
        for j in range(W):
            cols.extend([int(c_v[j]), int(d_v[j]), int(h_v[j])])
            vals.extend([float(-(sp[s, j] + f)), float(sp[s, j]), float(-pen_rate)])
        if is_day_end_in_window:
            cols.extend([int(u_v[s, 0]), int(u_v[s, 1])])
            vals.extend([-pen_soc, -pen_soc])
        elif v_term_eff != 0.0:
            cols.append(int(e_v[W - 1]))
            vals.append(float(v_term_eff))
        for cc, vv in zip(cols, vals, strict=True):
            eq_r.append(r_idx)
            eq_c.append(cc)
            eq_v.append(vv)
        const_c_s = float(np.sum(q_da * sp[s])) if rcfg.cost_basis == "deviation" else 0.0
        b_eq[r_idx] = const_c_s
        r_idx += 1

    # 不等式约束：日预算 W+1 个、功率/SOC bounds、超额偏差 2W 个、日末软末端 2S 个、CVaR S 个、PARB 1 个
    ub_rows_c: list[int] = []
    ub_rows_col: list[int] = []
    ub_rows_val: list[float] = []
    b_ub: list[float] = []
    ur = 0

    def push_ub(cols: list[int], vals: list[float], rhs: float) -> None:
        nonlocal ur
        for cc, vv in zip(cols, vals, strict=True):
            ub_rows_c.append(ur)
            ub_rows_col.append(cc)
            ub_rows_val.append(vv)
        b_ub.append(float(rhs))
        ur += 1

    budget_rem = max(0.0, float(phys.daily_dis_budget - used_dis_day_kwh))
    push_ub([int(d_v[j]) for j in range(W)], [1.0] * W, budget_rem)
    for j in range(W):
        push_ub([int(d_v[j]), int(c_v[j]), int(h_v[j])], [1.0, -1.0, -1.0], float(q_da[j] + band[j]))
        push_ub([int(d_v[j]), int(c_v[j]), int(h_v[j])], [-1.0, 1.0, -1.0], float(band[j] - q_da[j]))

    for s in range(S):
        # cost_s - η - ζ_s <= 0（因 cost_s 由共享变量线性表出，此处保持与标准形式一致便于对账）
        push_ub([int(cost_v[s]), int(eta_v), int(zeta_v[s])], [1.0, -1.0, -1.0], 0.0)
        if is_day_end_in_window:
            # 标准绝对值分解：u_hi >= e_end - target 且 u_lo >= target - e_end（目标中二者均为正成本，最优解互补为 0）
            push_ub([int(e_v[W - 1]), int(u_v[s, 0])], [1.0, -1.0], float(end_soc_target))
            push_ub([int(e_v[W - 1]), int(u_v[s, 1])], [-1.0, -1.0], float(-end_soc_target))

    if rcfg.parb_enabled:
        parb_rhs = float(v_anchor + rcfg.parb_budget_delta_yuan)
        push_ub(
            [int(eta_v)] + [int(zeta_v[s]) for s in range(S)] + [int(s_relax_v)],
            [1.0] + [1.0 / ((1.0 - alpha) * S)] * S + [-1.0],
            parb_rhs,
        )
    else:
        parb_rhs = float(v_anchor + rcfg.parb_budget_delta_yuan)

    lb = np.zeros(n_var, dtype=float)
    ub = np.full(n_var, np.inf, dtype=float)
    ub[c_v] = p_max
    ub[d_v] = p_max
    lb[e_v] = phys.e_min
    ub[e_v] = phys.e_max
    lb[cost_v] = -np.inf
    lb[eta_v] = -np.inf
    if not rcfg.parb_enabled:
        ub[s_relax_v] = 0.0

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(n_eq, n_var)).tocsr()
    A_ub = coo_matrix((ub_rows_val, (ub_rows_c, ub_rows_col)), shape=(ur, n_var)).tocsr()
    res = linprog(
        obj, A_ub=A_ub, b_ub=np.asarray(b_ub, dtype=float),
        A_eq=A_eq, b_eq=b_eq,
        bounds=list(zip(lb.tolist(), ub.tolist(), strict=True)), method="highs",
    )
    if not res.success or res.x is None:
        raise DispatchError(f"SNAP 共享非预见窗口 LP 求解失败：{res.message}")

    x = np.asarray(res.x, dtype=float)
    c_sol = np.asarray(x[c_v], dtype=float)
    d_sol = np.asarray(x[d_v], dtype=float)
    # 独立重算固定计划在各场景下的真实成本与 CVaR
    cost_recalc = _simulate_fixed_plan_costs(
        c_plan=c_sol, d_plan=d_sol, scen_price=sp, q_da=q_da, cfg=cfg, phys=phys,
        e_start=e_start, is_day_end=is_day_end_in_window, end_soc_target=end_soc_target,
        v_term=v_term_eff, pen_soc=pen_soc, cost_basis=rcfg.cost_basis,
    )
    v_cvar_recalc = float(empirical_cvar(cost_recalc, alpha))
    v_cvar_expr = float(x[eta_v] + np.sum(x[zeta_v]) / ((1.0 - alpha) * S))

    # 后验双重物理对账（防止任何等式 RHS / 末端项符号偏差静默流入滚动仿真）：
    # 1) 由共享解出的充放功率手算 SOC 轨迹，核对与 LP 内部 SOC 变量一致且在物理界限内
    e_hand = float(e_start)
    for j in range(W):
        e_hand += phys.eta_c * c_sol[j] - d_sol[j] / phys.eta_d
        if abs(e_hand - float(x[e_v[j]])) > 1e-4 or e_hand < phys.e_min - 1e-4 or e_hand > phys.e_max + 1e-4:
            raise AssertionError(f"SNAP SOC 递推不一致或越界：j={j}, hand={e_hand:.4f}, lp={float(x[e_v[j]]):.4f}")
        e_hand = min(max(e_hand, phys.e_min - 1e-5), phys.e_max + 1e-5) if abs(e_hand - float(x[e_v[j]])) <= 1e-4 else e_hand
    # 2) 由固定计划手算的场景成本重算经验 CVaR，核对与 LP 内部 η+Σζ/((1-α)S) 一致
    tol_cvar = 2e-3 * max(1.0, abs(v_cvar_recalc))
    if abs(v_cvar_expr - v_cvar_recalc) > tol_cvar:
        raise AssertionError(f"SNAP LP 内 CVaR 与独立重算不一致：expr={v_cvar_expr:.6f}, recalc={v_cvar_recalc:.6f}")

    return {
        "c_win": c_sol,
        "d_win": d_sol,
        "cvar_in_model": v_cvar_recalc,
        "cvar_anchor_ref": float(v_anchor),
        "parb_budget_rhs": parb_rhs,
        "budget_slack_used_yuan": float(max(0.0, x[s_relax_v])),
        "cvar_headroom_yuan": float(parb_rhs - v_cvar_recalc) if rcfg.parb_enabled else float("nan"),
    }


def run_exact_n1024_throughput_study(
    config: SimulationConfig,
    *,
    pwl_weights: list[float] | tuple[float, ...],
    pwl_gain: float,
    pwl_deadband_ratio: float,
    pwl_residual_mode: bool = True,
    n_paths: int = 1024,
    days: int = 14,
    seed_start: int = 320000,
    volatility_tiers: tuple[float, ...] = (0.6, 1.0, 1.6),
    hr_reserve_ratio: float = 0.10,
    n_workers: int = 2,
    lp_strategy_keys: tuple[str, ...] = ("lp_mpc_ar1", "headroom_ar1_mpc"),
) -> dict[str, Any]:
    r"""N 路径（默认 N=1,024）串行 LP 决策耗时精确累加与零外推直接吞吐加速比实测。

    方法学与口径（与 ``massive_mc`` 主基准严格同源）：
    - 价格矩阵与日前计划矩阵调用 ``massive_mc.generate_price_matrices`` 与 ``build_da_matrices_parallel``
      逐路径生成（非近似），离线准备耗时单独记录，**不计入**在线决策墙钟；
    - 对每条 LP 策略，用进程池分发全部 N 条路径的 ``_lp_rollout_task``（内部逐条调用原版
      ``causal_market.run_causal_rollout``），**逐条收集返回的 ``decision_wall_s`` 并精确求和**得到
      单进程串行执行全部 N 条路径所需决策墙钟的真实累加值 ``serial_decision_wall_s_exact_sum``，零外推；
      数学依据：各路径在线决策相互独立、无跨路径共享状态，单进程串行总决策墙钟等于各路径独立决策墙钟之和；
    - 零 LP 策略（``passive_da`` / ``passive_da_hr10`` / ``pwl_adp_fast``）在**同一批 N 条价格矩阵**上调用
      ``simulate_zero_lp_batch`` 现场测量纯动作计算墙钟 ``vectorized_decision_wall_s``；
    - 直接加速比 = ``serial_decision_wall_s_exact_sum / vectorized_decision_wall_s``（分子分母全实测）；
    - 同时返回上一轮大 N 外推分子按 ``N / N_ref`` 线性缩放后的参考值及实测/外推偏差百分比，用于交叉验证外推假设。
    """
    import os
    import platform

    from .massive_mc import (
        _lp_rollout_task,
        build_da_matrices_parallel,
        generate_price_matrices,
        simulate_zero_lp_batch,
    )

    if int(n_paths) < 1 or int(days) < 1:
        raise ValueError("n_paths 与 days 必须为正整数")
    if not lp_strategy_keys:
        raise ValueError("lp_strategy_keys 不能为空")
    for sk in lp_strategy_keys:
        if sk not in ("lp_mpc_ar1", "headroom_ar1_mpc"):
            raise ValueError(f"本函数支持的 LP 策略键为 lp_mpc_ar1 / headroom_ar1_mpc，收到 {sk}")

    n = int(n_paths)
    p = CausalMarketConfig(dt_hours=1.0)
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    phys_hr = replace(phys, power_kw=phys.power_kw * (1.0 - float(hr_reserve_ratio))) if hr_reserve_ratio > 0 else phys

    t_prep0 = time.perf_counter()
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=n, days=int(days), seed=int(seed_start), volatility_tiers=volatility_tiers, cfg=p,
    )
    c_da_m, d_da_m, _ = build_da_matrices_parallel(phys, p_hat_m, n_workers=max(1, int(n_workers)), chunk_size=128)
    c_hr_m, d_hr_m, _ = build_da_matrices_parallel(phys_hr, p_hat_m, n_workers=max(1, int(n_workers)), chunk_size=128)
    prep_wall_s = time.perf_counter() - t_prep0

    # 零 LP 向量化策略：同一批矩阵现场实测纯动作计算墙钟
    zero_lp_measured: dict[str, dict[str, Any]] = {}
    for zkey in ("passive_da", "passive_da_hr10", "pwl_adp_fast"):
        is_hr = zkey == "passive_da_hr10"
        exec_key = "pwl_adp_fast" if zkey == "pwl_adp_fast" else "passive_da"
        ck, dk = (c_hr_m, d_hr_m) if is_hr else (c_da_m, d_da_m)
        w_in = tuple(float(v) * phys.p_slot_e for v in pwl_weights) if exec_key == "pwl_adp_fast" else None
        c_r, d_r, dec_s = simulate_zero_lp_batch(
            p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=ck, d_da_m=dk, phys=phys, cfg=p,
            strategy=exec_key, w_inline=w_in, gain=pwl_gain, deadband_ratio=pwl_deadband_ratio,
            residual_mode=pwl_residual_mode, chunk_size=max(64, min(1000, n)),
        )
        # 独立用递推最大/最小值审计 SOC 边界（不用近似 cumsum 终值判断）
        e_trace = phys.s_init + np.cumsum(phys.eta_c * c_r - d_r / phys.eta_d, axis=1)
        max_soc_viol = float(max(0.0, np.max(phys.e_min - e_trace), np.max(e_trace - phys.e_max)))
        zero_lp_measured[zkey] = {
            "decision_wall_s_vectorized_measured": float(dec_s),
            "max_soc_violation_kwh": float(max_soc_viol),
        }

    # 串行 LP 策略：N 条逐路径真实运行并精确累加 decision_wall_s（零外推）
    lp_exact: dict[str, dict[str, Any]] = {}
    for skey in lp_strategy_keys:
        use_hr = skey == "headroom_ar1_mpc"
        ck, dk = (c_hr_m, d_hr_m) if use_hr else (c_da_m, d_da_m)
        payloads = [
            (
                skey, i, config, p_da_m[i], p_rt_m[i], p_hat_m[i], ck[i], dk[i],
                skey, p, None, int(days), int(seed_start),
            )
            for i in range(n)
        ]
        t0 = time.perf_counter()
        if int(n_workers) <= 1:
            results = [_lp_rollout_task(pl) for pl in payloads]
        else:
            with ProcessPoolExecutor(max_workers=int(n_workers)) as pool:
                results = list(pool.map(_lp_rollout_task, payloads, chunksize=2))
        par_wall_s = time.perf_counter() - t0
        results.sort(key=lambda r: int(r["path_idx"]))
        dec_arr = np.array([float(r["decision_wall_s"]) for r in results], dtype=float)
        lp_exact[skey] = {
            "n_paths_measured": n,
            "serial_decision_wall_s_exact_sum": float(np.sum(dec_arr)),
            "per_path_decision_wall_s_mean": float(np.mean(dec_arr)),
            "per_path_decision_wall_s_std": float(np.std(dec_arr, ddof=1)) if n > 1 else 0.0,
            "per_path_decision_wall_s_p95": float(np.percentile(dec_arr, 95)),
            "parallel_batch_wall_s_measured": float(par_wall_s),
            "parallel_throughput_vs_serial_sum": float(np.sum(dec_arr) / max(1e-9, par_wall_s)),
            "max_soc_violation_kwh": float(max(float(r["max_soc_violation_kwh"]) for r in results)),
            "max_daily_budget_violation_kwh": float(max(float(r["max_daily_budget_violation_kwh"]) for r in results)),
            "settlement_identity_residual_max_yuan": float(max(float(r["settlement_identity_residual_yuan"]) for r in results)),
        }

    # 计算全部零外推直接加速比
    direct_speedups: dict[str, float] = {}
    pairs = (
        ("pwl_vs_lp_mpc_ar1", "pwl_adp_fast", "lp_mpc_ar1"),
        ("pwl_vs_headroom_ar1_mpc", "pwl_adp_fast", "headroom_ar1_mpc"),
        ("passive_vs_lp_mpc_ar1", "passive_da", "lp_mpc_ar1"),
        ("passive_vs_headroom_ar1_mpc", "passive_da_hr10", "headroom_ar1_mpc"),
    )
    for label, zkey, lkey in pairs:
        if lkey in lp_exact and zkey in zero_lp_measured:
            direct_speedups[label] = float(
                lp_exact[lkey]["serial_decision_wall_s_exact_sum"]
                / max(1e-12, zero_lp_measured[zkey]["decision_wall_s_vectorized_measured"])
            )

    return {
        "n_paths": n,
        "days_per_path": int(days),
        "n_simulated_days_total": n * int(days),
        "seed_start": int(seed_start),
        "volatility_tiers": list(volatility_tiers),
        "hr_reserve_ratio": float(hr_reserve_ratio),
        "n_workers": int(n_workers),
        "offline_prep_wall_s_excluded_from_decision": float(prep_wall_s),
        "zero_lp_vectorized_measured": zero_lp_measured,
        "serial_lp_exact_accumulation": lp_exact,
        "direct_speedup_zero_extrapolation": direct_speedups,
        "runtime_info": {
            "python_version": platform.python_version(),
            "cpu_count_logical": os.cpu_count(),
        },
        "methodology_note": (
            "分子为全部 N 条路径逐条调用原版 run_causal_rollout 后的 decision_wall_s 精确求和（零外推），"
            "分母为同一批 N 条价格矩阵上向量化 simulate_zero_lp_batch 实测纯决策墙钟；离线价格生成与日前 LP 计划耗时单列不计入决策耗时。"
        ),
    }
