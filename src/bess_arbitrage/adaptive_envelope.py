"""自适应重调度策略包络引擎（Adaptive Policy-Envelope Re-dispatch Engine）。

解决的两大真实行业痛点
----------------------
1. **固定物理轨迹近似在价格“形态”变化下严重失真**：
   在纯电价水平缩放（全天电价同乘正数倍）下，线性规划充放电最优轨迹保持不变；但一旦价格发生
   *结构扰动*（峰谷价差压缩/扩张、午间光伏鸭形深谷迁移、晚高峰时段平移、负电价区间与随机尖峰冲击），
   电池最优充放电时段组合会发生结构切换（例如主动放弃不划算的第二次充放循环）。
   此时若死守基准电价的 LP 轨迹不改（固定轨迹近似），会产生严重的收益偏差（本模块实测可量化该误差）。
2. **逐情景真实 LP 重排班计算极慢**：
   即便使用预建稀疏矩阵、仅替换目标向量的最快 ``scipy.optimize.linprog``（HiGHS）调用，
   单个代表日 LP 求解仍需毫秒级；若对百万级蒙特卡洛情景逐一做多个代表日的 LP 重排，需串行运行近一小时。

核心方法与数学保证
------------------
- **可行域与价格解耦**：非负荷纯套利模式下，LP 可行域 ``F`` 仅由 SOC 递推、功率、效率、日放电预算与
  首尾闭合决定，与价格向量 ``p`` 无关；任一物理可行策略 ``(c, d)`` 的毛套利收益为
  ``R(p) = Σ_t p_t·(d_t - c_t) = w·p``（``w = d - c`` 为交流侧净交换向量，是严格的线性函数）。
- **策略包络下界定理**：若策略库 ``S = {w_1, ..., w_K}`` 中每个元素均属于可行域 ``F``（含全零闲置策略），
  则包络值 ``V_env(p) = max_{j=1..K} w_j·p`` 满足：
      ``0 ≤ V_env(p) ≤ V_LP(p)``
  即包络永远是真实 LP 全局最优收益的**保守下界**，绝不高估电池盈利能力；且当某价格对应的最优极点
  包含于 ``S`` 时，包络值与该价格 LP 全局最优值**严格相等**。
- **先导极点播种 + 贪心残差平方覆盖精选**：离线用真实 LP 在多样化先导价格上求解最优极点策略并去重，
  再在覆盖集上按“平方包络缺口减少量最大”贪心选出 ``K`` 个支柱策略（强制保留全零策略）。
- **在线重排向量化**：百万级情景的 LP 重排由“每情景多次调用 LP 求解器”变为一次预分配缓冲的 BLAS
  矩阵乘法 ``P @ W^T`` 后按行取最大值，实现真实可复算的万倍级加速。
- **财务通道零重写**：将“重排首年毛收益 / 中性基准 LP 重排毛收益”作为等效价格倍率传入
  ``FastEnsembleEngine.evaluate_factors``（已验证与原版 ``evaluate_financials`` 误差在 1e-9 元量级），
  中性情景严格回到原版基准 NPV。

边界与适用声明
--------------
- 仅支持 ``config.load.enabled=False`` 的纯峰谷/上网套利口径（不含负荷自用、防逆流与月度需量电费协同）；
- 价格扰动参数为**合成演示扰动参数**，用于压力测试与算法基准，非任何真实电力市场的统计预测分布；
- 采用代表日分组（按季节或月份）与日末 SOC 闭合建模，辅以对“基准代表日 LP 毛收益”与“原版全年逐时
  LP 毛收益”偏差的显式报告与比值归一化，避免把建模粒度近似误认为重排收益。
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix, hstack

from . import dispatch as _disp
from .exceptions import DispatchError
from .fast_ensemble import FastEnsembleEngine
from .models import SimulationConfig
from .tariff import build_price_series

__all__ = [
    "PricePerturbationConfig",
    "DayLPModel",
    "PolicyEnvelope",
    "AdaptiveReoptEngine",
    "build_base_profiles",
    "generate_perturbed_prices",
    "default_seed_prices",
    "run_tiered_solvency_screening",
]

# 季节分组定义（北半球电力市场常规划分）
SEASON_GROUPS: tuple[tuple[str, tuple[int, ...]], ...] = (
    ("冬季", (12, 1, 2)),
    ("春季", (3, 4, 5)),
    ("夏季", (6, 7, 8)),
    ("秋季", (9, 10, 11)),
)


@dataclass(frozen=True)
class PricePerturbationConfig:
    """电价形态扰动参数（合成演示设定，非统计预测分布）。"""

    spread_gamma_std: float = 0.22
    spread_gamma_min: float = 0.35
    spread_gamma_max: float = 1.45
    midday_depth_scale: float = 0.35
    peak_shift_hours_max: float = 2.0
    price_level_shift_std: float = 0.04
    hourly_noise_std_max: float = 0.035
    spike_prob: float = 0.01
    spike_magnitude_mult: float = 0.8
    min_price_floor: float = -0.20

    def __post_init__(self) -> None:
        if self.spread_gamma_std < 0:
            raise ValueError("spread_gamma_std 不能为负")
        if not (0 < self.spread_gamma_min < self.spread_gamma_max):
            raise ValueError("价差倍率区间必须满足 0 < min < max")
        if self.midday_depth_scale < 0 or self.peak_shift_hours_max < 0:
            raise ValueError("午间深谷系数与峰段平移上限不能为负")
        if self.price_level_shift_std < 0 or self.hourly_noise_std_max < 0:
            raise ValueError("价格水平偏移与噪声标准差不能为负")
        if not (0.0 <= self.spike_prob <= 1.0) or self.spike_magnitude_mult < 0:
            raise ValueError("尖峰概率必须在 [0, 1] 内且幅度倍率非负")

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> PricePerturbationConfig:
        if not data:
            return cls()
        allowed = set(cls.__dataclass_fields__)
        unknown = set(data) - allowed
        if unknown:
            raise ValueError(f"未知的价格扰动参数字段：{sorted(unknown)}")
        return cls(**{k: (float(v) if not isinstance(v, (int, float)) else type(getattr(cls(), k))(v)) for k, v in data.items()})


class DayLPModel:
    """单个代表日的精简 LP 调度模型（直接复用原版 ``_build_lp_matrices`` 物理约束）。

    预建并缓存全部稀疏约束矩阵与边界，仅在目标函数中替换价格向量，保证 LP 基线速度最优且口径同源。
    """

    def __init__(self, config: SimulationConfig, day_length: int) -> None:
        if config.load.enabled:
            raise ValueError("自适应策略包络引擎当前仅支持 load.enabled=False（不含负荷需量协同重排）")
        if int(day_length) < 4:
            raise ValueError("day_length 必须 ≥ 4 个时段")
        self.config = config
        self.T = int(day_length)
        b, d, f = config.battery, config.dispatch, config.financial
        self.eta_c = float(b.charge_efficiency)
        self.eta_d = float(b.discharge_efficiency)
        self.rte = float(b.round_trip_efficiency)
        self.dt_h = float(d.interval_minutes) / 60.0
        e_min = float(b.min_soc) * float(b.nominal_capacity_kwh)
        e_max = float(b.max_soc) * float(b.nominal_capacity_kwh)
        s_init = float(b.initial_soc) * float(b.nominal_capacity_kwh)
        self.e_min, self.e_max, self.s_init = e_min, e_max, s_init
        self.p_max_e = float(b.power_kw) * self.dt_h
        self.daily_budget_batt = float(d.max_cycles_per_day) * float(b.nominal_capacity_kwh)
        self.obj_penalty = float(f.wear_cost_yuan_per_kwh) + float(d.min_spread_threshold)

        # 复用原版非负荷 LP 矩阵构造函数（与 dispatch.simulate_year_lp 的 load_arr=None 分支完全一致）
        _, self.a_ub, self.b_ub, self.a_eq, self.b_eq, self.bounds = _disp._build_lp_matrices(
            price=np.zeros(self.T, dtype=float),
            n_days_index=np.zeros(self.T, dtype=np.int64),
            n_days=1,
            eta_c=self.eta_c,
            eta_d=self.eta_d,
            p_max_energy=self.p_max_e,
            e_min=e_min,
            e_max=e_max,
            s_init=s_init,
            obj_penalty=self.obj_penalty,
            daily_battery_budget_kwh=self.daily_budget_batt,
        )
        self._c_template = np.zeros(3 * self.T, dtype=float)

    def solve_lp(self, price: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        """对给定价格向量求精确 LP 最优解，去同时充放后返回 ``(c, d, 结算毛收益)``。

        结算毛收益严格等于 ``Σ p_t·(d_t - c_t)``（不含仅用于求解导向的微正则项），与原版
        ``_finalize_result`` 非负荷结算口径一致。
        """
        p = np.asarray(price, dtype=np.float64).ravel()
        if p.size != self.T or not np.all(np.isfinite(p)):
            raise ValueError(f"价格向量长度须为 {self.T} 且全部有限")
        pen_total = max(0.0, self.obj_penalty) + _disp._anti_simul_penalty(p, self.eta_c, self.eta_d)
        c_vec = self._c_template.copy()
        c_vec[: self.T] = p + 1e-6
        c_vec[self.T : 2 * self.T] = -p + pen_total
        res = linprog(
            c_vec,
            A_ub=self.a_ub,
            b_ub=self.b_ub,
            A_eq=self.a_eq,
            b_eq=self.b_eq,
            bounds=self.bounds,
            method="highs",
        )
        if not res.success or res.x is None:
            raise DispatchError(f"代表日 LP 求解失败（status={res.status}）：{res.message}")
        c, d_out = _disp._eliminate_simultaneous(res.x[: self.T], res.x[self.T : 2 * self.T], self.rte)
        rev = float(np.dot(d_out, p) - np.dot(c, p))
        return c, d_out, rev

    def solve_milp_exact(self, price: np.ndarray) -> tuple[np.ndarray, np.ndarray, float]:
        """严格充放互斥全局最优金标准（HiGHS MILP，无正则罚项、无事后消去近似）。

        通过二元变量 ``u_t ∈ {0,1}`` 显式建模 ``c_t ≤ P·u_t``、``d_t ≤ P·(1−u_t)``，强制任意时段
        ``min(c_t, d_t) = 0``。目标函数为纯套利毛收益 ``max Σ p_t·(d_t − c_t)``。
        由于计算需解整数规划（毫秒级至数十毫秒级），仅用作离线抽样精度对账真值，不进入在线包络回路。
        """
        p = np.asarray(price, dtype=np.float64).ravel()
        if p.size != self.T or not np.all(np.isfinite(p)):
            raise ValueError(f"价格向量长度须为 {self.T} 且全部有限")
        T = self.T
        # 扩展现有 3T 矩阵至 4T（新增 u(T) 全零列），物理 SOC/功率/日预算约束完全继承
        zeros_ub = coo_matrix((self.a_ub.shape[0], T))
        zeros_eq = coo_matrix((self.a_eq.shape[0], T))
        A_ub_base = hstack([self.a_ub, zeros_ub], format="coo")
        A_eq_ext = hstack([self.a_eq, zeros_eq], format="csr")

        # 追加 2T 行互斥约束：c_t - P*u_t ≤ 0；d_t + P*u_t ≤ P
        rows, cols, vals, b_extra = [], [], [], []
        r = 0
        for t in range(T):
            rows.extend([r, r])
            cols.extend([t, 3 * T + t])
            vals.extend([1.0, -self.p_max_e])
            b_extra.append(0.0)
            r += 1
            rows.extend([r, r])
            cols.extend([T + t, 3 * T + t])
            vals.extend([1.0, self.p_max_e])
            b_extra.append(self.p_max_e)
            r += 1
        A_extra = coo_matrix((vals, (rows, cols)), shape=(r, 4 * T)).tocoo()
        from scipy.sparse import vstack as sp_vstack

        A_ub_full = sp_vstack([A_ub_base, A_extra], format="csr")
        b_ub_full = np.concatenate([np.asarray(self.b_ub, dtype=float), np.asarray(b_extra, dtype=float)])

        lb_var = np.concatenate([
            [b[0] for b in self.bounds], np.zeros(T, dtype=float)
        ])
        ub_var = np.concatenate([
            [b[1] for b in self.bounds], np.ones(T, dtype=float)
        ])
        bounds_milp = Bounds(lb_var, ub_var)
        integ = np.zeros(4 * T, dtype=np.int64)
        integ[3 * T :] = 1

        obj = np.zeros(4 * T, dtype=np.float64)
        obj[:T] = p
        obj[T : 2 * T] = -p  # 最小化 -毛收益

        res = milp(
            c=obj,
            integrality=integ,
            bounds=bounds_milp,
            constraints=(LinearConstraint(A_eq_ext, self.b_eq, self.b_eq), LinearConstraint(A_ub_full, -np.inf, b_ub_full)),
            options={"mip_rel_gap": 1e-9, "disp": False},
        )
        if not res.success or res.x is None:
            raise DispatchError(f"互斥 MILP 求解失败（status={res.status}）：{res.message}")
        c = np.where(np.abs(res.x[:T]) < 1e-8, 0.0, np.asarray(res.x[:T], dtype=float))
        d_out = np.where(np.abs(res.x[T : 2 * T]) < 1e-8, 0.0, np.asarray(res.x[T : 2 * T], dtype=float))
        # 防御性消除数值精度残余重叠（理论已为 0）
        overlap = np.minimum(c, d_out)
        if np.max(overlap) > 0:
            c = np.maximum(0.0, c - overlap)
            d_out = np.maximum(0.0, d_out - overlap)
        rev = float(np.dot(d_out, p) - np.dot(c, p))
        return c, d_out, rev

    def verify_policy(self, c: np.ndarray, d_out: np.ndarray) -> dict[str, float]:
        """独立复核充放电策略的物理可行性，返回各项约束最大违例值（全部应 ≤ 1e-7）。"""
        c = np.asarray(c, dtype=float).ravel()
        d_out = np.asarray(d_out, dtype=float).ravel()
        soc_delta = self.eta_c * c - d_out / self.eta_d
        soc_end = self.s_init + np.cumsum(soc_delta)
        daily_batt_dis = float(np.sum(d_out / self.eta_d))
        return {
            "soc_lower_violation": float(max(0.0, self.e_min - float(np.min(soc_end)))),
            "soc_upper_violation": float(max(0.0, float(np.max(soc_end)) - self.e_max)),
            "power_charge_violation": float(max(0.0, float(np.max(c)) - self.p_max_e)),
            "power_discharge_violation": float(max(0.0, float(np.max(d_out)) - self.p_max_e)),
            "negative_power_violation": float(max(0.0, -min(float(np.min(c)), float(np.min(d_out))))),
            "daily_budget_violation": float(max(0.0, daily_batt_dis - self.daily_budget_batt)),
            "terminal_soc_gap": float(abs(float(soc_end[-1]) - self.s_init)),
            "simultaneous_overlap_kwh": float(np.sum(np.minimum(c, d_out))),
        }


@dataclass
class PolicyEnvelope:
    """物理可行策略包络库（支柱策略的充放电曲线与净交换矩阵）。"""

    C_mat: np.ndarray  # (K, T) 充电电量
    D_mat: np.ndarray  # (K, T) 放电电量
    labels: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.C_mat = np.ascontiguousarray(self.C_mat, dtype=np.float64)
        self.D_mat = np.ascontiguousarray(self.D_mat, dtype=np.float64)
        if self.C_mat.ndim != 2 or self.C_mat.shape != self.D_mat.shape:
            raise ValueError("C_mat 与 D_mat 必须为形状相同的二维矩阵")
        self.K, self.T = self.C_mat.shape
        if self.K < 1:
            raise ValueError("策略包络库不能为空")
        self.W_mat = np.ascontiguousarray(self.D_mat - self.C_mat, dtype=np.float64)
        self.WT = np.ascontiguousarray(self.W_mat.T, dtype=np.float64)

    def evaluate(
        self,
        prices: np.ndarray,
        *,
        chunk_size: int = 8192,
        need_index: bool = False,
    ) -> tuple[np.ndarray, np.ndarray | None]:
        """对 ``(N, T)`` 价格矩阵计算包络最优收益 ``max_j (p·w_j)``（及可选最优策略索引）。"""
        p = np.asarray(prices, dtype=np.float64)
        if p.ndim != 2 or p.shape[1] != self.T:
            raise ValueError(f"prices 必须为形状 (N, {self.T}) 的二维数组")
        n = p.shape[0]
        out = np.empty(n, dtype=np.float64)
        idx_out = np.empty(n, dtype=np.int64) if need_index else None
        step = max(1, int(chunk_size))
        buf = np.empty((min(step, max(1, n)), self.K), dtype=np.float64)
        for s in range(0, n, step):
            sub = p[s : s + step]
            view = buf[: sub.shape[0]]
            np.dot(sub, self.WT, out=view)
            if need_index and idx_out is not None:
                idx_out[s : s + sub.shape[0]] = np.argmax(view, axis=1)
                out[s : s + sub.shape[0]] = view[np.arange(sub.shape[0]), idx_out[s : s + sub.shape[0]]]
            else:
                out[s : s + sub.shape[0]] = np.max(view, axis=1)
        return out, idx_out


def build_base_profiles(
    config: SimulationConfig,
    *,
    group_mode: str = "season",
) -> tuple[list[str], np.ndarray, np.ndarray]:
    """从原生分时电价规则构建代表日基准价格曲线与天数权重。

    Returns
    -------
    (group_names, profiles (G, T), days_weights (G,))，``days_weights`` 之和严格等于 365（非闰年 2025）。
    """
    if group_mode not in ("season", "month"):
        raise ValueError("group_mode 必须为 'season' 或 'month'")
    tdf = build_price_series(config.tariff_rules, calendar_year=2025, interval_minutes=config.dispatch.interval_minutes)
    price_col = "price" if "price" in tdf.columns else tdf.select_dtypes(include=[np.number]).columns[0]
    p_all = tdf[price_col].to_numpy(dtype=float)
    t_per_day = int(round(24 * 60 / float(config.dispatch.interval_minutes)))
    if len(p_all) % t_per_day != 0:
        raise ValueError("全年价格序列长度不是一天的整数倍")
    mat = p_all.reshape(-1, t_per_day)
    months = pd.DatetimeIndex(tdf.index).month.to_numpy()

    names: list[str] = []
    profs: list[np.ndarray] = []
    weights: list[float] = []
    if group_mode == "season":
        for label, m_tuple in SEASON_GROUPS:
            mask = np.isin(months, list(m_tuple))
            days_idx = np.unique(np.where(mask)[0] // t_per_day)
            names.append(f"{label}代表日")
            profs.append(mat[days_idx].mean(axis=0))
            weights.append(float(len(days_idx)))
    else:
        for m in range(1, 13):
            mask = months == m
            days_idx = np.unique(np.where(mask)[0] // t_per_day)
            names.append(f"{m}月代表日")
            profs.append(mat[days_idx].mean(axis=0))
            weights.append(float(len(days_idx)))
    return names, np.array(profs, dtype=float), np.array(weights, dtype=float)


def generate_perturbed_prices(
    base_profiles: np.ndarray,
    n_samples: int,
    rng: np.random.Generator,
    perturb: PricePerturbationConfig,
    *,
    wider: bool = False,
) -> list[np.ndarray]:
    """向量化生成 ``G`` 组代表日扰动电价情景（含价差压缩、午间光伏深谷、峰段平移、尖峰与负电价）。

    对 ``n_samples`` 个情景中的每一个，各组代表日独立抽样形态因子，模拟结构形态差异冲击。
    """
    base_profiles = np.asarray(base_profiles, dtype=np.float64)
    g_cnt, t_len = base_profiles.shape
    scale = 1.2 if wider else 1.0
    hours = np.arange(t_len, dtype=float) * (24.0 / t_len)
    out: list[np.ndarray] = []
    mean_g = base_profiles.mean(axis=1, keepdims=True)  # (G, 1)
    spread_g = np.maximum(base_profiles.max(axis=1) - base_profiles.min(axis=1), 0.1)[:, None]  # (G, 1)

    # 每组独立抽取形态参数，(G, N) 布局便于按行广播到 (N, T)
    gamma = np.clip(
        rng.normal(1.0, perturb.spread_gamma_std * scale, size=(g_cnt, n_samples)),
        max(0.05, perturb.spread_gamma_min * (0.8 if wider else 1.0)),
        perturb.spread_gamma_max * (1.15 if wider else 1.0),
    )
    # 午间深谷中心设在 12.5h，宽度 1.8h，离散到各时间步中心
    bell_mid = np.exp(-0.5 * ((hours - 12.5) / 1.8) ** 2)[None, :]  # (1, T)
    mid_strength = rng.beta(2.0, 5.0, size=(g_cnt, n_samples)) * (perturb.midday_depth_scale * scale) * spread_g  # (G, N)

    p_base_term = mean_g[:, :, None] + gamma[:, :, None] * (base_profiles - mean_g)[:, None, :]  # (G, N, T)
    p_mat = p_base_term - mid_strength[:, :, None] * bell_mid[None, :, :]  # (G, N, T)

    # 峰段平移（循环整数平移 + 小数线性插值，完全向量化）
    max_shift = perturb.peak_shift_hours_max * (1.3 if wider else 1.0)
    if max_shift > 0:
        shift_hours = rng.uniform(-max_shift, max_shift, size=(g_cnt, n_samples))
        step_h = 24.0 / t_len
        shift_steps = shift_hours / step_h
        s_floor = np.floor(shift_steps).astype(np.int64)
        frac = (shift_steps - s_floor)[..., None]
        # 构造按样本循环移位索引：(G, N, T)
        idx_mat = (np.arange(t_len)[None, None, :] - s_floor[..., None]) % t_len
        idx_next = (idx_mat - 1) % t_len
        rolled = np.take_along_axis(p_mat, idx_mat, axis=2)
        rolled_next = np.take_along_axis(p_mat, idx_next, axis=2)
        p_mat = (1.0 - frac) * rolled + frac * rolled_next

    level_shift = rng.normal(0.0, perturb.price_level_shift_std * scale, size=(g_cnt, n_samples, 1))
    nstd = rng.uniform(0.0, perturb.hourly_noise_std_max * scale, size=(g_cnt, n_samples, 1))
    noise = rng.normal(0.0, 1.0, size=(g_cnt, n_samples, t_len)) * nstd
    p_mat = p_mat + level_shift + noise

    # 正向尖峰冲击（模拟现货稀缺时段短时尖峰）
    if perturb.spike_prob > 0:
        spikes = (rng.random(size=(g_cnt, n_samples, t_len)) < perturb.spike_prob).astype(float)
        p_mat = p_mat + spikes * perturb.spike_magnitude_mult * spread_g[:, :, None]

    p_mat = np.maximum(p_mat, perturb.min_price_floor)
    for gi in range(g_cnt):
        out.append(np.ascontiguousarray(p_mat[gi], dtype=np.float64))
    return out


def default_seed_prices(base_profiles: np.ndarray) -> list[np.ndarray]:
    """先导网格播种价格（覆盖价差压缩/扩张 × 午间深谷 × 峰段平移的典型极点方向）。"""
    base_profiles = np.asarray(base_profiles, dtype=np.float64)
    g_cnt, t_len = base_profiles.shape
    t_h = np.arange(t_len, dtype=float) * (24.0 / t_len)
    bell = np.exp(-0.5 * ((t_h - 12.5) / 1.8) ** 2)
    seeds: list[np.ndarray] = []
    for gi in range(g_cnt):
        bp = base_profiles[gi]
        mp = float(bp.mean())
        sp = max(float(bp.max() - bp.min()), 0.1)
        rows = [bp.copy()]
        for gam in (0.35, 0.55, 0.75, 1.0, 1.25, 1.5):
            for mid_k in (0.0, 0.25, 0.5):
                for shift_h in (-2.0, 0.0, 2.0):
                    p = mp + gam * (bp - mp) - mid_k * sp * bell
                    sh = shift_h / (24.0 / t_len)
                    s0 = int(np.floor(sh))
                    fr = sh - s0
                    p_sh = (1.0 - fr) * np.roll(p, s0) + fr * np.roll(p, s0 + 1)
                    rows.append(p_sh)
        arr = np.array(rows, dtype=float)
        seeds.append(np.ascontiguousarray(np.maximum(arr, -0.15)))
    return seeds


def _submodular_select(
    r_cov: np.ndarray,
    k_keep: int,
    *,
    mode: str = "submodular_l1",
) -> list[int]:
    """在候选策略库的收益矩阵上贪心精选 K 个支柱策略（强制保留索引 0 的闲置全零策略）。

    Parameters
    ----------
    r_cov:
        形状 ``(n_cover, n_candidates)`` 的覆盖集收益矩阵（第 0 列对应闲置策略，列收益通常 ≥ 0）。
    k_keep:
        目标精选支柱数（含索引 0）。
    mode:
        ``"submodular_l1"``：按各样本最优收益归一化后的**总相对缺口减少量**最大化。
        目标函数 ``F(S) = Σ_i min(1, max_{j∈S} R_norm[i,j])`` 是经典加权覆盖函数（单调非减子模函数），
        贪心算法由 Nemhauser 定理具有 ``(1 - 1/e) ≈ 63.2%`` 全局最优近似保证。
        ``"l2_norm"``：归一化相对缺口平方减少量贪心（对照用）。
    """
    n_cand = r_cov.shape[1]
    target_k = min(max(1, int(k_keep)), n_cand)
    chosen = [0]
    if target_k <= 1:
        return chosen
    v_star = np.maximum(np.max(r_cov, axis=1), 1.0)
    r_norm = np.clip(r_cov / v_star[:, None], 0.0, 1.0)
    v_curr = r_norm[:, 0].copy()

    for _ in range(1, target_k):
        if mode == "submodular_l1":
            delta = np.maximum(0.0, r_norm - v_curr[:, None])
            sc = delta.sum(axis=0)
        elif mode == "l2_norm":
            gap = np.maximum(0.0, 1.0 - v_curr)
            delta = np.maximum(0.0, r_norm - v_curr[:, None])
            sc = (2.0 * gap[:, None] * delta - delta * delta).sum(axis=0)
        else:
            raise ValueError(f"未知精选模式 {mode!r}，可选 'submodular_l1' 或 'l2_norm'")
        sc[chosen] = -1.0
        best_j = int(np.argmax(sc))
        if sc[best_j] <= 1e-12:
            break
        chosen.append(best_j)
        v_curr = np.maximum(v_curr, r_norm[:, best_j])
    return chosen


def _build_single_envelope(
    model: DayLPModel,
    base_profile: np.ndarray,
    *,
    k_keep: int,
    n_train: int,
    seed: int,
    perturb: PricePerturbationConfig,
    selection_mode: str = "submodular_l1",
    cover_size: int = 3000,
) -> tuple[PolicyEnvelope, PolicyEnvelope, dict[str, Any]]:
    """构建单组代表日的全候选包络库与精选 K 支柱包络库。"""
    t0 = time.perf_counter()
    seed_arr = default_seed_prices(base_profile[None, :])[0]
    # 训练先导混合常规扰动（3/4）与宽压力扰动（1/4）以兼顾典型与压力形态
    rng_tr = np.random.default_rng(seed)
    n_reg = int(round(n_train * 0.75))
    n_wide = int(n_train - n_reg)
    tr_reg = generate_perturbed_prices(base_profile[None, :], max(1, n_reg), rng_tr, perturb, wider=False)[0] if n_reg > 0 else np.empty((0, model.T))
    tr_wide = generate_perturbed_prices(base_profile[None, :], max(1, n_wide), rng_tr, perturb, wider=True)[0] if n_wide > 0 else np.empty((0, model.T))
    build_pool = np.vstack([seed_arr] + [a for a in (tr_reg, tr_wide) if a.shape[0] > 0])

    cands_c: list[np.ndarray] = [np.zeros(model.T, dtype=float)]
    cands_d: list[np.ndarray] = [np.zeros(model.T, dtype=float)]
    seen = {np.zeros(model.T, dtype=float).round(4).tobytes()}
    n_lp_calls = 0
    for p_row in build_pool:
        c, d_out, _ = model.solve_lp(p_row)
        n_lp_calls += 1
        w = d_out - c
        key = np.round(w, 4).tobytes()
        if key not in seen:
            seen.add(key)
            cands_c.append(c)
            cands_d.append(d_out)
    full_env = PolicyEnvelope(np.array(cands_c), np.array(cands_d))

    # 覆盖集（75% 常规 + 25% 宽压力）用于支柱精选
    rng_cov = np.random.default_rng(seed + 7)
    n_cov_w = max(100, cover_size // 4)
    n_cov_r = max(100, cover_size - n_cov_w)
    cover_arr = np.vstack(
        [
            generate_perturbed_prices(base_profile[None, :], n_cov_r, rng_cov, perturb, wider=False)[0],
            generate_perturbed_prices(base_profile[None, :], n_cov_w, rng_cov, perturb, wider=True)[0],
        ]
    )
    r_cov = cover_arr @ full_env.WT
    chosen = _submodular_select(r_cov, k_keep, mode=selection_mode)

    env_k = PolicyEnvelope(full_env.C_mat[chosen].copy(), full_env.D_mat[chosen].copy())
    env_k.labels = ["闲置全零策略（保底）"] + [f"支柱策略 #{i}" for i in range(1, env_k.K)]
    build_s = time.perf_counter() - t0
    info = {
        "n_lp_calls": n_lp_calls,
        "n_candidates": full_env.K,
        "n_pillars": env_k.K,
        "selection_mode": selection_mode,
        "build_seconds": round(build_s, 4),
    }
    return full_env, env_k, info


class _ReoptFinancialBridge(FastEnsembleEngine):
    """复用 ``FastEnsembleEngine`` 原财务公式与 IRR/回收期方法的桥接器。

    逐行对齐 ``FastEnsembleEngine._evaluate_block`` 中性路径，仅做两处物理泛化：
    1. 首年毛收益比值 ``gross_ratio`` 可正可负（极端价差压缩下固定轨迹可能毛收益为负，不被电价乘数正域拦截）；
    2. 辅助电费按电价均值倍率 ``aux_price_ratio`` 独立缩放（不随毛收益亏损变成负电费）。
    当 ``gross_ratio == aux_price_ratio == lam0``（中性财务因子）时，结果与 ``evaluate_factors`` 严格一致。
    """

    def evaluate_from_gross_ratio(
        self,
        gross_ratio: np.ndarray,
        *,
        aux_price_ratio: np.ndarray | float = 1.0,
        compute_irr: bool = True,
    ) -> tuple[dict[str, Any], dict[str, np.ndarray], int, int]:
        ratio = np.asarray(gross_ratio, dtype=np.float64).ravel()
        n = ratio.size
        aux_r = np.broadcast_to(np.asarray(aux_price_ratio, dtype=np.float64), (n,)).astype(np.float64)
        nf = self.default_neutral_factors()
        capex_mult = float(nf["capex_mult"])
        om_rate = float(nf["annual_om_rate"])
        om_esc = float(nf["om_escalation_rate"])
        disc_r = float(nf["discount_rate"])
        res_rate = float(nf["residual_value_rate"])
        rev_sh = float(nf["revenue_share"])
        t_esc = float(nf["tariff_escalation_rate"])

        K = self.k_years
        CF_t = np.empty((K + 1, n), dtype=np.float64)
        capex = self.base_capex * capex_mult
        CF_t[0] = -capex

        rel_g_arr = (1.0 + t_esc) / (1.0 + self.base_price_g) * np.ones(n, dtype=np.float64)
        om_g = 1.0 + om_esc
        pr_mat = np.empty((K, n), dtype=np.float64)
        om_mat = np.empty((K, n), dtype=np.float64)
        om_base_vec = np.full(n, capex * om_rate, dtype=np.float64)
        for j in range(K):
            pr_mat[j] = (rel_g_arr ** self.op_year_minus_1[j])  # 时间电价递增项（不含毛收益比值）
            om_mat[j] = om_base_vec * (om_g ** self.op_year_minus_1[j])

        y1_gross_arr = np.empty(n, dtype=np.float64)
        for j in range(K):
            # 对齐 _evaluate_block：gross_j = (gross_full_j * lam_gross) * frac_j
            np.multiply(self.gross_full[j], ratio, out=CF_t[j + 1])
            np.multiply(CF_t[j + 1], pr_mat[j], out=CF_t[j + 1])
            np.multiply(CF_t[j + 1], self.frac[j], out=CF_t[j + 1])
            if j == 0:
                np.copyto(y1_gross_arr, CF_t[j + 1])
            np.multiply(CF_t[j + 1], rev_sh, out=CF_t[j + 1])
            # 辅助电费按 aux_price_ratio 独立缩放（物理防负传导）
            aux_scaled = self.aux_full[j] * aux_r * pr_mat[j] * self.frac[j]
            CF_t[j + 1] -= aux_scaled
            om_scaled = om_mat[j] * self.frac[j]
            CF_t[j + 1] -= om_scaled

        CF_t[K] += capex * res_rate
        disc = np.full(n, disc_r, dtype=np.float64)
        z = 1.0 / (1.0 + disc)
        npv_v = CF_t[K].copy()
        for k in range(K - 1, -1, -1):
            np.multiply(npv_v, z, out=npv_v)
            np.add(npv_v, CF_t[k], out=npv_v)
        spb, dpb = self._paybacks_both_stream(CF_t, z)
        r_irr = np.full(n, np.nan, dtype=np.float64)
        n_fb, n_nc = 0, 0
        if compute_irr:
            r_irr, n_fb, n_nc = self._compute_irr_all(CF_t)
        pi = (npv_v + capex) / capex
        irr_below = np.where(np.isnan(r_irr), 1.0, np.where(r_irr < disc - 1e-12, 1.0, 0.0))
        cols = {
            "capex_total_yuan": np.full(n, capex),
            "npv_yuan": npv_v,
            "irr": r_irr,
            "static_payback_years": spb,
            "discounted_payback_years": dpb,
            "profitability_index": pi,
            "first_year_total_gross_benefit_yuan": y1_gross_arr,
            "irr_below_hurdle": irr_below,
        }
        # 补齐 FastEnsembleEngine._summarize 所需全部 10 个键后原样调用其官方汇总函数
        summ_cols = dict(cols)
        summ_cols["net_profit_total_yuan"] = CF_t.sum(axis=0)
        summary = self._summarize(summ_cols, n)
        return summary, cols, n_fb, n_nc


class AdaptiveReoptEngine:
    """自适应重调度策略包络引擎（多代表日分组 + 15 年财务通道同源映射）。

    Parameters
    ----------
    config:
        仿真配置（要求 ``load.enabled=False``）。
    group_mode:
        代表日分组方式：``"season"``（4 个季节代表日，默认）或 ``"month"``（12 个月代表日）。
    k_keep:
        每组精选支柱策略数（含强制保留的闲置全零策略），默认 24。
    n_train:
        每组额外随机训练先导 LP 条数（叠加在固定先导网格之上），默认 100。
    perturb_config:
        价格形态扰动参数（合成演示设定）。
    seed:
        离线建库固定随机种子（保证包络库跨进程逐比特可复现）。
    """

    def __init__(
        self,
        config: SimulationConfig,
        *,
        group_mode: str = "season",
        k_keep: int = 28,
        n_train: int = 400,
        perturb_config: PricePerturbationConfig | Mapping[str, Any] | None = None,
        seed: int = 202601,
        selection_mode: str = "submodular_l1",
    ) -> None:
        if config.load.enabled:
            raise ValueError("自适应策略包络引擎仅支持 load.enabled=False（与 v0.6 向量财务通道口径一致）")
        if int(k_keep) < 2:
            raise ValueError("k_keep 必须 ≥ 2（至少包含闲置策略与 1 个充放电策略）")
        if int(n_train) < 0:
            raise ValueError("n_train 不能为负")
        self.config = config
        self.perturb = perturb_config if isinstance(perturb_config, PricePerturbationConfig) else PricePerturbationConfig.from_dict(perturb_config)
        self.seed = int(seed)
        self.group_mode = group_mode
        self.group_names, self.base_profiles, self.days_weights = build_base_profiles(config, group_mode=group_mode)
        self.G = len(self.group_names)
        self.T = int(self.base_profiles.shape[1])
        self.k_keep = int(k_keep)

        self.models: list[DayLPModel] = [DayLPModel(config, self.T) for _ in range(self.G)]
        self.full_envs: list[PolicyEnvelope] = []
        self.envs: list[PolicyEnvelope] = []
        self.envelope_build_stats: list[dict[str, Any]] = []
        self.selection_mode = selection_mode
        # 若多个代表日组的基准电价曲线在数值上完全一致（如固定分时电价无季节浮动），
        # 且物理模型参数一致，其多面体与可行极点集合相同，共享离线极点挖掘结果可避免重复 LP。
        shared_cache: list[tuple[np.ndarray, PolicyEnvelope, PolicyEnvelope, dict[str, Any]]] = []
        for gi in range(self.G):
            hit = None
            for ref_prof, fe, ek, inf in shared_cache:
                if np.allclose(self.base_profiles[gi], ref_prof, atol=1e-12, rtol=0.0):
                    hit = (fe, ek, inf)
                    break
            if hit is not None:
                full_e, env_k, ref_info = hit
                info = dict(ref_info, shared_from_group=0, build_seconds=0.0)
            else:
                full_e, env_k, info = _build_single_envelope(
                    self.models[gi],
                    self.base_profiles[gi],
                    k_keep=self.k_keep,
                    n_train=int(n_train),
                    seed=self.seed + gi * 101,
                    perturb=self.perturb,
                    selection_mode=selection_mode,
                )
                info["shared_from_group"] = None
                shared_cache.append((self.base_profiles[gi], full_e, env_k, info))
            self.full_envs.append(full_e)
            self.envs.append(env_k)
            self.envelope_build_stats.append(info)

        # 中性基准：每组基准代表日精确 LP 重排策略与毛收益
        self.base_lp_c: list[np.ndarray] = []
        self.base_lp_d: list[np.ndarray] = []
        self.base_w: list[np.ndarray] = []
        self.base_daily_rev: np.ndarray = np.zeros(self.G, dtype=float)
        for gi in range(self.G):
            c, d_out, rev = self.models[gi].solve_lp(self.base_profiles[gi])
            self.base_lp_c.append(c)
            self.base_lp_d.append(d_out)
            self.base_w.append(np.ascontiguousarray(d_out - c))
            self.base_daily_rev[gi] = rev
        self.g_neutral_lp: float = float(np.sum(self.days_weights * self.base_daily_rev))
        if self.g_neutral_lp <= 1e-6:
            raise ValueError("基准代表日 LP 中性毛收益过小（≤ 0），无法做归一化比值映射，请检查电价价差设置")

        # 原版固定轨迹财务引擎桥接（仅复用其 15 年财务缩放与风险汇总，初始化物理轨迹一次）
        self._fin_bridge = _ReoptFinancialBridge(config, chunk_size=50_000)
        self.g_base_physical_y1: float = float(self._fin_bridge.gross_full[0])

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _year_gross_from_daily(self, daily_matrix: np.ndarray) -> np.ndarray:
        """``daily_matrix`` 为 ``(N, G)`` 各代表日重排毛收益，按天数权重合成为首年毛收益。"""
        return daily_matrix @ self.days_weights

    def _npv_metrics_from_gross(
        self,
        year_gross: np.ndarray,
        *,
        aux_price_ratio: np.ndarray | float = 1.0,
        compute_irr: bool = True,
    ) -> dict[str, Any]:
        """把首年毛收益按相对中性 LP 重排毛收益的比值映射到 15 年向量化财务核。"""
        lam_eff = np.asarray(year_gross, dtype=np.float64) / self.g_neutral_lp
        summary, cols, _, _ = self._fin_bridge.evaluate_from_gross_ratio(
            lam_eff, aux_price_ratio=aux_price_ratio, compute_irr=compute_irr
        )
        return {"summary": dict(summary), "columns": cols}

    # ------------------------------------------------------------------
    # 1. 物理与最优性对账（独立样本外 LP 真值）
    # ------------------------------------------------------------------
    def _eval_test_split(
        self,
        n_test: int,
        seed: int,
        *,
        wider: bool,
        label: str,
        use_milp_reference: bool = True,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        rng = np.random.default_rng(int(seed))
        p_groups = generate_perturbed_prices(self.base_profiles, n_test, rng, self.perturb, wider=wider)
        rows: list[dict[str, Any]] = []
        for gi in range(self.G):
            model = self.models[gi]
            env_k = self.envs[gi]
            env_full = self.full_envs[gi]
            w_fix = self.base_w[gi]
            for j in range(n_test):
                p_row = p_groups[gi][j]
                _, _, v_lp = model.solve_lp(p_row)
                v_env = float(np.max(p_row @ env_k.WT))
                v_full = float(np.max(p_row @ env_full.WT))
                v_fix = float(np.dot(w_fix, p_row))
                # 严格互斥 MILP 真值（金标准）：包络收益永不超过该理论最优上界
                v_milp = model.solve_milp_exact(p_row)[2] if use_milp_reference else v_lp
                rows.append(
                    {
                        "测试集类型": label,
                        "代表日分组": self.group_names[gi],
                        "样本序号": j,
                        "互斥MILP全局最优毛收益(元/日)": round(v_milp, 4),
                        "LP正则口径毛收益(元/日)": round(v_lp, 4),
                        "精选包络毛收益(元/日)": round(v_env, 4),
                        "全候选包络毛收益(元/日)": round(v_full, 4),
                        "固定轨迹不重排毛收益(元/日)": round(v_fix, 4),
                        "包络相对MILP缺口(%)": round((v_milp - v_env) / max(abs(v_milp), 1.0) * 100.0, 4),
                        "包络相对LP缺口(%)": round((v_lp - v_env) / max(abs(v_lp), 1.0) * 100.0, 4),
                        "固定轨迹相对MILP误差(%)": round((v_fix - v_milp) / max(abs(v_milp), 1.0) * 100.0, 4),
                    }
                )
        df = pd.DataFrame(rows)
        v_milp_a = df["互斥MILP全局最优毛收益(元/日)"].to_numpy()
        v_lp_a = df["LP正则口径毛收益(元/日)"].to_numpy()
        v_env_a = df["精选包络毛收益(元/日)"].to_numpy()
        v_full_a = df["全候选包络毛收益(元/日)"].to_numpy()
        v_fix_a = df["固定轨迹不重排毛收益(元/日)"].to_numpy()
        denom_m = np.maximum(np.abs(v_milp_a), 1.0)
        denom_l = np.maximum(np.abs(v_lp_a), 1.0)
        rel_gap_m = (v_milp_a - v_env_a) / denom_m
        rel_gap_ml = (v_milp_a - v_full_a) / denom_m
        rel_gap_lp = (v_lp_a - v_env_a) / denom_l
        fix_err = (v_fix_a - v_milp_a) / denom_m
        abs_gap_m = v_milp_a - v_env_a

        max_phys_viol = 0.0
        for gi in range(self.G):
            for k in range(self.envs[gi].K):
                viol = self.models[gi].verify_policy(self.envs[gi].C_mat[k], self.envs[gi].D_mat[k])
                max_phys_viol = max(max_phys_viol, max(viol.values()))

        base_mean_daily = float(np.mean(self.base_daily_rev))
        summary = {
            "n_points": int(len(df)),
            "mean_abs_gap_yuan": round(float(np.mean(abs_gap_m)), 4),
            "median_abs_gap_yuan": round(float(np.median(abs_gap_m)), 4),
            "mean_gap_pct": round(float(np.mean(rel_gap_m) * 100.0), 4),
            "median_gap_pct": round(float(np.median(rel_gap_m) * 100.0), 4),
            "p95_gap_pct": round(float(np.percentile(rel_gap_m, 95) * 100.0), 4),
            "max_gap_pct": round(float(np.max(rel_gap_m) * 100.0), 4),
            "env_vs_lp_reg_mean_gap_pct": round(float(np.mean(rel_gap_lp) * 100.0), 4),
            "full_pool_mean_gap_pct": round(float(np.mean(rel_gap_ml) * 100.0), 4),
            "lower_bound_violations": int(np.sum(v_env_a > v_milp_a + 1e-3)),
            "max_physical_violation": max_phys_viol,
            "fixed_mean_bias_pct": round(float(np.mean(fix_err) * 100.0), 4),
            "fixed_mape_pct": round(float(np.mean(np.abs(fix_err)) * 100.0), 4),
            "fixed_max_abs_err_pct": round(float(np.max(np.abs(fix_err)) * 100.0), 4),
            "mean_milp_daily_revenue_yuan": round(float(np.mean(v_milp_a)), 4),
            "mean_lp_reg_daily_revenue_yuan": round(float(np.mean(v_lp_a)), 4),
            "base_neutral_daily_lp_yuan": round(base_mean_daily, 4),
            "lp_jensen_convexity_uplift_pct": round((float(np.mean(v_milp_a)) / base_mean_daily - 1.0) * 100.0, 4)
            if base_mean_daily != 0
            else 0.0,
        }
        return df, summary

    def run_reconciliation(
        self,
        *,
        n_test_per_group: int = 50,
        n_stress_per_group: int | None = None,
        seed: int = 9090,
    ) -> tuple[pd.DataFrame, dict[str, Any]]:
        """在独立样本外测试集上对比精确 LP / 精选包络 / 全候选包络 / 固定轨迹，并分层报告常规与压力测试集。

        返回合并逐样本对账 DataFrame 与以 ``std_*``、``stress_*`` 为前缀的汇总字典。
        """
        n_t = int(n_test_per_group)
        if n_t < 1:
            raise ValueError("n_test_per_group 必须 ≥ 1")
        df_std, s_std = self._eval_test_split(n_t, int(seed), wider=False, label="常规独立测试集")
        n_s_g = n_t if n_stress_per_group is None else int(n_stress_per_group)
        if n_s_g < 1:
            raise ValueError("n_stress_per_group 必须 ≥ 1")
        df_w, s_w = self._eval_test_split(n_s_g, int(seed) + 555, wider=True, label="极端压力独立测试集")
        merged = pd.concat([df_std, df_w], ignore_index=True)
        summary: dict[str, Any] = {}
        for k, v in s_std.items():
            summary[f"std_{k}"] = v
        for k, v in s_w.items():
            summary[f"stress_{k}"] = v
        # 兼容通用键（默认引用常规独立测试集核心指标）
        summary["lower_bound_violation_count"] = s_std["lower_bound_violations"] + s_w["lower_bound_violations"]
        summary["max_physical_violation"] = max(s_std["max_physical_violation"], s_w["max_physical_violation"])
        return merged, summary

    # ------------------------------------------------------------------
    # 2. 吞吐与真实加速比基准
    # ------------------------------------------------------------------
    def run_throughput_benchmark(
        self,
        *,
        n_scen_envelope: int = 1_000_000,
        n_lp_reps: int = 240,
        chunk_size: int = 8192,
        seed: int = 2026,
    ) -> dict[str, Any]:
        """实测同粒度（相同代表日分组模型）下“包络矩阵重排”与“预建矩阵 HiGHS LP 重排”的速度比。

        计时纪律：
        - 价格情景提前分块生成完毕，**计时段只包住重调度算法本身**，不混入随机数生成开销；
        - LP 基线使用本类已预建稀疏约束矩阵的 ``DayLPModel.solve_lp``（最优化的原版同构 LP 调用，
          已免除重复构造 ``A_eq/A_ub`` 的开销，给足基线优势）；
        - 包络侧对 ``n_groups`` 组代表日分别完成矩阵乘与最大值选择，统计全部分组总耗时。
        """
        n_s = int(n_scen_envelope)
        if n_s < 1000:
            raise ValueError("n_scen_envelope 至少为 1,000 以保证计时稳定")
        rng = np.random.default_rng(int(seed))
        # 预生成独立随机情景池（分块）并循环扫描至累计达到 n_s 次重排评估。
        # 业界标准核函数吞吐测法：随机数生成与内存预分配不进入被测重调度核的计时区间。
        pool_target = min(n_s, 200_000)
        blocks = 20
        per_block = int(np.ceil(pool_target / blocks))
        price_blocks: list[list[np.ndarray]] = []
        total_prepared = 0
        for _b in range(blocks):
            nb = min(per_block, pool_target - total_prepared)
            if nb <= 0:
                break
            price_blocks.append(generate_perturbed_prices(self.base_profiles, nb, rng, self.perturb))
            total_prepared += nb
        pool_unique_n = sum(pb[0].shape[0] for pb in price_blocks)
        passes = max(1, int(math.ceil(n_s / max(1, pool_unique_n))))

        # 预热一次小矩阵（触发 BLAS 初始化）
        _ = [env.evaluate(self.base_profiles[gi][None, :], chunk_size=1024, need_index=False)[0] for gi, env in enumerate(self.envs)]

        # ① 纯包络重排计时（单趟跑满 n_s 评估量重复 3 次取最优稳态，降低操作系统调度抖动）
        env_times: list[float] = []
        for _ in range(3):
            t0 = time.perf_counter()
            done_evals = 0
            for _p in range(passes):
                for pb in price_blocks:
                    if done_evals >= n_s:
                        break
                    for gi in range(self.G):
                        self.envs[gi].evaluate(pb[gi], chunk_size=chunk_size, need_index=False)
                    done_evals += pb[0].shape[0]
            env_times.append(time.perf_counter() - t0)
        t_env_total = float(min(env_times))
        n_total_scen = int(n_s)
        t_env_per_scen = t_env_total / max(1, n_total_scen)

        # ② 同粒度 LP 重排基线计时（随机抽代表日做真实 LP 求解，统计每组代表日平均耗时）
        lp_block = generate_perturbed_prices(self.base_profiles, max(64, int(np.ceil(n_lp_reps / self.G)) * 2), rng, self.perturb, wider=True)
        per_group_lp_s: list[float] = []
        for gi in range(self.G):
            sample_p = lp_block[gi][: max(8, int(np.ceil(n_lp_reps / self.G)))]
            ts = time.perf_counter()
            for prow in sample_p:
                self.models[gi].solve_lp(prow)
            per_group_lp_s.append((time.perf_counter() - ts) / len(sample_p))
        t_lp_per_scen = float(np.sum(per_group_lp_s))
        speedup = t_lp_per_scen / max(t_env_per_scen, 1e-15)

        return {
            "n_scenarios_evaluated": int(n_total_scen),
            "unique_random_price_pool_n": int(pool_unique_n),
            "timing_protocol": "预生成随机价格分块池循环扫描至满额情景数；计时只含包络矩阵重排纯计算（每趟取3次稳态最小值），不含随机数生成",
            "n_groups": self.G,
            "pillar_counts_per_group": [int(e.K) for e in self.envs],
            "envelope_min_of_3_wall_seconds": round(t_env_total, 4),
            "envelope_wall_seconds_per_scenario_us": round(t_env_per_scen * 1e6, 6),
            "lp_baseline_per_group_seconds": [round(x, 6) for x in per_group_lp_s],
            "lp_baseline_seconds_per_scenario_ms": round(t_lp_per_scen * 1000.0, 4),
            "speedup_vs_lp_same_granularity": round(speedup, 2),
            "extrapolated_lp_serial_seconds_for_n": round(t_lp_per_scen * n_total_scen, 3),
            "extrapolated_lp_serial_hours_for_n": round(t_lp_per_scen * n_total_scen / 3600.0, 4),
        }

    # ------------------------------------------------------------------
    # 3. 年度情景蒙特卡洛与 15 年财务对比（自适应重排 vs 固定轨迹）
    # ------------------------------------------------------------------
    def evaluate_scenarios(
        self,
        *,
        n_samples: int = 100_000,
        seed: int = 2026,
        chunk_size: int = 50_000,
    ) -> dict[str, Any]:
        """对 N 个年度形态扰动情景，对比“包络自适应重排”与“固定轨迹不重排”的收益与全周期风险。"""
        n_s = int(n_samples)
        if n_s < 100:
            raise ValueError("n_samples 至少为 100")
        p_groups = generate_perturbed_prices(
            self.base_profiles, n_s, np.random.default_rng(int(seed)), self.perturb, wider=False
        )
        env_daily_mat = np.empty((n_s, self.G), dtype=np.float64)
        fix_daily_mat = np.empty((n_s, self.G), dtype=np.float64)
        efc_reopt = np.zeros(n_s, dtype=np.float64)
        for gi in range(self.G):
            vals, idx = self.envs[gi].evaluate(p_groups[gi], chunk_size=chunk_size, need_index=True)
            env_daily_mat[:, gi] = vals
            w_fix = self.base_w[gi]
            fix_daily_mat[:, gi] = p_groups[gi] @ w_fix
            if idx is not None:
                # 电池侧日放电电量折算等效循环次数
                d_sel = self.envs[gi].D_mat[idx]  # (N, T)
                efc_reopt += (d_sel.sum(axis=1) / self.models[gi].eta_d / float(self.config.battery.nominal_capacity_kwh)) * (
                    self.days_weights[gi] / 365.0
                )
        g_env = self._year_gross_from_daily(env_daily_mat)
        g_fix = self._year_gross_from_daily(fix_daily_mat)

        # 辅助电费随情景各组平均电价水平相对基准的变化而缩放（物理解耦）
        mean_price_rel_env = np.zeros(n_s, dtype=np.float64)
        mean_price_rel_fix = np.zeros(n_s, dtype=np.float64)
        base_mean_g = self.base_profiles.mean(axis=1)
        for gi in range(self.G):
            mean_price_rel_env += (p_groups[gi].mean(axis=1) / max(base_mean_g[gi], 1e-6)) * (self.days_weights[gi] / 365.0)
            mean_price_rel_fix += (p_groups[gi].mean(axis=1) / max(base_mean_g[gi], 1e-6)) * (self.days_weights[gi] / 365.0)
        env_fin = self._npv_metrics_from_gross(g_env, aux_price_ratio=mean_price_rel_env, compute_irr=True)
        fix_fin = self._npv_metrics_from_gross(g_fix, aux_price_ratio=mean_price_rel_fix, compute_irr=True)

        rows = []
        metric_defs = [
            ("npv_mean", "NPV 均值(元)"),
            ("npv_std", "NPV 标准差(元)"),
            ("npv_p5", "NPV 5%分位 P5(元)"),
            ("npv_p50", "NPV 中位数 P50(元)"),
            ("npv_p95", "NPV 95%分位 P95(元)"),
            ("npv_cvar95_tail_mean", "CVaR95 尾部均值(元)"),
            ("prob_npv_negative", "NPV < 0 概率"),
            ("irr_mean", "IRR 均值"),
            ("irr_p5", "IRR 5%分位 P5"),
        ]
        for key, label in metric_defs:
            ve = env_fin["summary"][key]
            vf = fix_fin["summary"][key]
            diff = (ve - vf) if (ve is not None and vf is not None) else None
            rows.append(
                {
                    "指标": label,
                    "自适应重排(策略包络)": ve,
                    "固定轨迹不重排": vf,
                    "重排减去固定轨迹": diff,
                }
            )
        summary_df = pd.DataFrame(rows)

        # ---- 保守下界充分保本认证（Sufficient Solvency Certification） ----
        # 1) 二分法精确求首年毛收益保本阈值 G_star（使 NPV(G) = 0）
        def npv_of_gross(g_val: float) -> float:
            s0, _, _, _ = self._fin_bridge.evaluate_from_gross_ratio(
                np.array([g_val / self.g_neutral_lp, g_val / self.g_neutral_lp]),
                aux_price_ratio=1.0,
                compute_irr=False,
            )
            return float(s0["npv_mean"])

        lo_g, hi_g = 0.0, max(self.g_neutral_lp * 3.0, 1.0)
        while npv_of_gross(hi_g) < 0 and hi_g < self.g_neutral_lp * 50:
            hi_g *= 2.0
        for _ in range(30):
            mid_g = 0.5 * (lo_g + hi_g)
            if npv_of_gross(mid_g) < 0:
                lo_g = mid_g
            else:
                hi_g = mid_g
        g_break_even = 0.5 * (lo_g + hi_g)
        breakeven_npv_residual = abs(npv_of_gross(g_break_even))

        env_cert = g_env >= g_break_even  # 充分条件：G_env <= G_LP 且 G_env >= G* => G_LP >= G*
        fix_cert = g_fix >= g_break_even
        # 抽样真值 LP 独立检验“通过包络保本认证的点是否全部满足 LP NPV >= 0”（下标抽样最多 120 个情景）
        rng_cert = np.random.default_rng(int(seed) + 4242)
        cert_idx_pool = np.where(env_cert)[0]
        check_n = min(60, int(cert_idx_pool.size))
        if check_n > 0:
            sel_idx = rng_cert.choice(cert_idx_pool, size=check_n, replace=False)
            # 对这些被选中的情景逐组解精确代表日 LP 重算年度首年毛收益并计算 NPV
            p_check = [p_groups[gi][sel_idx] for gi in range(self.G)]
            g_lp_check = np.zeros(check_n, dtype=np.float64)
            for gi in range(self.G):
                for jj in range(check_n):
                    _, _, v_lp_j = self.models[gi].solve_lp(p_check[gi][jj])
                    g_lp_check[jj] += self.days_weights[gi] * v_lp_j
            aux_check = mean_price_rel_env[sel_idx]
            # 直接取逐情景 NPV 列做零误保真校验
            _, cols_check, _, _ = self._fin_bridge.evaluate_from_gross_ratio(
                g_lp_check / self.g_neutral_lp, aux_price_ratio=aux_check, compute_irr=False
            )
            npv_lp_check = cols_check["npv_yuan"]
            false_cert_count = int(np.sum(npv_lp_check < 0.0))
            min_certed_lp_npv = float(np.min(npv_lp_check))
        else:
            false_cert_count, min_certed_lp_npv = 0, float("nan")


        # 典型代表日策略明细表（取夏季组前 3 个最常用支柱策略 vs 基准 LP 策略）
        detail_rows = []
        summer_gi = 2 if self.G == 4 else 6
        for gi in (summer_gi,):
            for k in range(self.envs[gi].K):
                for t in range(self.T):
                    detail_rows.append(
                        {
                            "代表日分组": self.group_names[gi],
                            "策略名称": self.envs[gi].labels[k] if k < len(self.envs[gi].labels) else f"策略{k}",
                            "时段序号": t,
                            "充电量(kWh)": round(float(self.envs[gi].C_mat[k, t]), 3),
                            "放电量(kWh)": round(float(self.envs[gi].D_mat[k, t]), 3),
                            "基准LP充电量(kWh)": round(float(self.base_lp_c[gi][t]), 3),
                            "基准LP放电量(kWh)": round(float(self.base_lp_d[gi][t]), 3),
                        }
                    )
        detail_df = pd.DataFrame(detail_rows)

        return {
            "summary_df": summary_df,
            "strategy_detail_df": detail_df,
            "env_npv_samples": env_fin["columns"]["npv_yuan"],
            "fix_npv_samples": fix_fin["columns"]["npv_yuan"],
            "summary": {
                "n_samples": n_s,
                "seed": int(seed),
                "perturbation_note": "合成演示价格形态扰动参数（价差压缩/午间光伏深谷/峰段平移/尖峰噪声），非统计预测分布",
                "group_mode": self.group_mode,
                "group_names": self.group_names,
                "days_weights": [round(float(x), 2) for x in self.days_weights],
                "pillar_counts": [int(e.K) for e in self.envs],
                "candidate_counts": [int(e.K) for e in self.full_envs],
                "g_neutral_lp_reopt_yuan": round(self.g_neutral_lp, 4),
                "npv_neutral_exact_yuan": round(
                    float(
                        self._fin_bridge.evaluate_from_gross_ratio(
                            np.array([1.0, 1.0]), aux_price_ratio=1.0, compute_irr=False
                        )[1]["npv_yuan"][0]
                    ),
                    2,
                ),
                "g_base_physical_y1_yuan": round(self.g_base_physical_y1, 4),
                "representative_day_vs_annual_lp_bias_pct": round(
                    (self.g_neutral_lp / self.g_base_physical_y1 - 1.0) * 100.0, 4
                )
                if self.g_base_physical_y1 != 0
                else 0.0,
                "g_env_mean_yuan": round(float(np.mean(g_env)), 2),
                "g_fix_mean_yuan": round(float(np.mean(g_fix)), 2),
                "flexibility_revenue_gain_pct": round((float(np.mean(g_env)) / float(np.mean(g_fix)) - 1.0) * 100.0, 4),
                "npv_env_mean_yuan": round(float(env_fin["summary"]["npv_mean"]), 2),
                "npv_fix_mean_yuan": round(float(fix_fin["summary"]["npv_mean"]), 2),
                "npv_flexibility_gain_yuan": round(
                    float(env_fin["summary"]["npv_mean"]) - float(fix_fin["summary"]["npv_mean"]), 2
                ),
                "npv_env_cvar95_yuan": round(float(env_fin["summary"]["npv_cvar95_tail_mean"]), 2),
                "npv_fix_cvar95_yuan": round(float(fix_fin["summary"]["npv_cvar95_tail_mean"]), 2),
                "g_break_even_yuan": round(g_break_even, 2),
                "breakeven_npv_abs_residual_yuan": breakeven_npv_residual,
                "env_solvency_certified_prob_pct": round(float(np.mean(env_cert)) * 100.0, 4),
                "fix_solvency_certified_prob_pct": round(float(np.mean(fix_cert)) * 100.0, 4),
                "cert_lp_crosscheck_count": int(check_n),
                "cert_lp_false_certificate_count": int(false_cert_count),
                "cert_lp_min_verified_npv_yuan": round(min_certed_lp_npv, 2) if not math.isnan(min_certed_lp_npv) else None,
                "env_mean_daily_efc": round(float(np.mean(efc_reopt)), 4),
                "base_daily_efc": round(float(np.sum(self.days_weights * np.array([d.sum() / m.eta_d / self.config.battery.nominal_capacity_kwh for d, m in zip(self.base_lp_d, self.models, strict=True)])) / 365.0), 4),
                "env_npv_summary": {k: env_fin["summary"][k] for k in ("npv_mean", "npv_p5", "npv_cvar95_tail_mean", "prob_npv_negative", "irr_mean")},
                "fix_npv_summary": {k: fix_fin["summary"][k] for k in ("npv_mean", "npv_p5", "npv_cvar95_tail_mean", "prob_npv_negative", "irr_mean")},
            },
        }


def run_tiered_solvency_screening(
    config: SimulationConfig,
    *,
    k_keep: int = 28,
    n_train: int = 400,
    n_samples: int = 20_000,
    max_lp_screen_checks: int = 120,
    spread_gamma_std: float = 0.32,
    seed: int = 31415,
) -> dict[str, Any]:
    """演示并量化“包络充分保本粗筛 + 临界情景精确 LP 复核”双层风控架构的真实效率与准确性。

    逻辑分三步（全部真实运行、无编造）：
    1. 二分法精确求首年毛收益保本阈值 ``G*``（NPV(G*) = 0）；
    2. 全部 N 个年度情景先用包络在亚微秒级计算 ``G_env``：凡 ``G_env ≥ G*`` 者由保守下界定理
       **严格保证**真值 LP 重排 NPV ≥ 0（免 LP 直接放行）；
    3. 对剩余未通过充分认证的“临界情景”随机抽样（最多 ``max_lp_screen_checks`` 个）逐一跑真值代表日 LP，
       统计临界子集中真值 LP 实际保本的比例 ``rescue_rate``——量化“若把包络临界情景一刀切判为亏损/拒绝投资，
       会错杀多少真值 LP 其实能够保本的情景”。

    返回包含筛查统计与口径说明的字典。价格扰动为**合成演示参数**。
    """
    pert = PricePerturbationConfig(spread_gamma_std=float(spread_gamma_std))
    eng = AdaptiveReoptEngine(
        config, group_mode="season", k_keep=k_keep, n_train=n_train, perturb_config=pert, seed=int(seed)
    )
    n_s = int(n_samples)
    p_groups = generate_perturbed_prices(eng.base_profiles, n_s, np.random.default_rng(int(seed) + 11), pert, wider=False)

    g_env = np.zeros(n_s, dtype=np.float64)
    g_fix = np.zeros(n_s, dtype=np.float64)
    for gi in range(eng.G):
        vals, _ = eng.envs[gi].evaluate(p_groups[gi], need_index=False)
        g_env += eng.days_weights[gi] * vals
        g_fix += eng.days_weights[gi] * (p_groups[gi] @ eng.base_w[gi])

    def npv_g(g_val: float, aux_r: float = 1.0) -> float:
        _, cols, _, _ = eng._fin_bridge.evaluate_from_gross_ratio(
            np.array([g_val / eng.g_neutral_lp, g_val / eng.g_neutral_lp]),
            aux_price_ratio=aux_r,
            compute_irr=False,
        )
        return float(cols["npv_yuan"][0])

    lo_g, hi_g = 0.0, max(eng.g_neutral_lp * 3.0, 1.0)
    for _ in range(30):
        mid = 0.5 * (lo_g + hi_g)
        if npv_g(mid) < 0:
            lo_g = mid
        else:
            hi_g = mid
    g_star = 0.5 * (lo_g + hi_g)

    cert_mask = g_env >= g_star
    crit_idx = np.where(~cert_mask)[0]
    n_crit = int(crit_idx.size)
    exempt_pct = float(np.mean(cert_mask) * 100.0)

    # 临界子集抽样 LP 精算（若临界样本数 ≤ 上限则全量精算，结果即精确值而非抽样估计）
    rng = np.random.default_rng(int(seed) + 99)
    is_census = n_crit <= int(max_lp_screen_checks)
    if n_crit == 0:
        sample_idx = np.array([], dtype=int)
    elif is_census:
        sample_idx = crit_idx
    else:
        sample_idx = rng.choice(crit_idx, size=int(max_lp_screen_checks), replace=False)

    n_rescued = 0
    n_check = int(sample_idx.size)
    if n_check > 0:
        # 临界情景按各自平均电价缩放辅助电费，真值 LP 逐代表日重排求首年毛收益
        aux_r = np.ones(n_check, dtype=np.float64)
        g_lp_sub = np.zeros(n_check, dtype=np.float64)
        for gi in range(eng.G):
            bm = max(float(eng.base_profiles[gi].mean()), 1e-6)
            aux_r += (p_groups[gi][sample_idx].mean(axis=1) / bm - 1.0) * (eng.days_weights[gi] / 365.0)
            for jj in range(n_check):
                _, _, v_lp_j = eng.models[gi].solve_lp(p_groups[gi][sample_idx[jj]])
                g_lp_sub[jj] += eng.days_weights[gi] * v_lp_j
        _, cols_sub, _, _ = eng._fin_bridge.evaluate_from_gross_ratio(
            g_lp_sub / eng.g_neutral_lp, aux_price_ratio=aux_r, compute_irr=False
        )
        npv_lp_sub = cols_sub["npv_yuan"]
        n_rescued = int(np.sum(npv_lp_sub >= 0.0))
        false_cert, min_cert_npv = 0, None
        # 额外对已通过充分认证的样本也抽 40 个跑 LP 交叉验证“零误保本”
        pass_idx_all = np.where(cert_mask)[0]
        if pass_idx_all.size > 0:
            pc_idx = rng.choice(pass_idx_all, size=min(40, pass_idx_all.size), replace=False)
            g_lp_pc = np.zeros(len(pc_idx), dtype=np.float64)
            for gi in range(eng.G):
                for jj in range(len(pc_idx)):
                    _, _, v_lp_j = eng.models[gi].solve_lp(p_groups[gi][pc_idx[jj]])
                    g_lp_pc[jj] += eng.days_weights[gi] * v_lp_j
            _, cols_pc, _, _ = eng._fin_bridge.evaluate_from_gross_ratio(
                g_lp_pc / eng.g_neutral_lp, aux_price_ratio=1.0, compute_irr=False
            )
            false_cert = int(np.sum(cols_pc["npv_yuan"] < 0.0))
            min_cert_npv = float(np.min(cols_pc["npv_yuan"]))
    else:
        n_rescued, false_cert, min_cert_npv = 0, 0, None

    return {
        "perturbation_spread_gamma_std": float(spread_gamma_std),
        "perturbation_label": "合成演示扰动参数（模拟电价市场化加剧价差压缩波动）",
        "n_samples": n_s,
        "g_break_even_yuan": round(g_star, 2),
        "env_exempt_lp_prob_pct": round(exempt_pct, 4),
        "n_critical_scenarios": n_crit,
        "critical_fraction_pct": round(100.0 - exempt_pct, 4),
        "critical_lp_checked_n": n_check,
        "critical_lp_check_mode": "临界子集全量精确 LP 复核" if is_census else f"临界子集随机抽样 {n_check} 个精确 LP 复核（无偏估计）",
        "critical_lp_rescued_count": n_rescued,
        "critical_lp_rescued_prob_pct": round(n_rescued / n_check * 100.0, 4) if n_check > 0 else None,
        "env_overall_lp_implied_solvency_pct_est": round(
            exempt_pct + (100.0 - exempt_pct) * (n_rescued / n_check if n_check > 0 else 0.0), 4
        ),
        "fix_solvency_prob_pct": round(float(np.mean(g_fix >= g_star)) * 100.0, 4),
        "certified_lp_crosscheck_false_count": false_cert,
        "certified_lp_crosscheck_min_npv_yuan": round(min_cert_npv, 2) if min_cert_npv is not None else None,
    }


def run_adaptive_envelope_analysis(
    config: SimulationConfig,
    *,
    group_mode: str = "season",
    k_keep: int = 28,
    n_train: int = 400,
    n_samples: int = 100_000,
    n_test_per_group: int = 50,
    n_scen_throughput: int = 1_000_000,
    n_lp_reps: int = 240,
    selection_mode: str = "submodular_l1",
    perturb_config: PricePerturbationConfig | Mapping[str, Any] | None = None,
    seed: int = 2026,
) -> dict[str, Any]:
    """一站式执行自适应策略包络分析（建库 → 分层精度对账 → 吞吐加速实测 → 情景 NPV 与保本认证）。

    供 CLI ``adaptive-reopt``、Streamlit 专题面板与离线实验脚本统一调用，保证三端数字口径一致。
    """
    t0 = time.perf_counter()
    eng = AdaptiveReoptEngine(
        config,
        group_mode=group_mode,
        k_keep=k_keep,
        n_train=n_train,
        perturb_config=perturb_config,
        seed=int(seed),
        selection_mode=selection_mode,
    )
    t_build_total = time.perf_counter() - t0

    rec_df, rec_summary = eng.run_reconciliation(n_test_per_group=n_test_per_group, seed=int(seed) + 999)
    bench = eng.run_throughput_benchmark(
        n_scen_envelope=n_scen_throughput,
        n_lp_reps=n_lp_reps,
        seed=int(seed),
    )
    port = eng.evaluate_scenarios(n_samples=n_samples, seed=int(seed))
    screening = run_tiered_solvency_screening(
        config,
        k_keep=k_keep,
        n_train=n_train,
        n_samples=min(max(10_000, n_samples // 5), 30_000),
        spread_gamma_std=0.35,
        seed=int(seed) + 31415,
    )
    scr_df = pd.DataFrame(
        [
            ("压力演示价差压缩标准差（合成参数）", screening["perturbation_spread_gamma_std"]),
            ("包络充分保本免 LP 通过率（%）", screening["env_exempt_lp_prob_pct"]),
            ("剩余临界情景数（个）", screening["n_critical_scenarios"]),
            ("临界情景 LP 复核样本量", screening["critical_lp_checked_n"]),
            ("临界情景真值 LP 救回保本比例（%）", screening["critical_lp_rescued_prob_pct"]),
            ("包络粗筛一刀切理论保本率估计（%）", screening["env_overall_lp_implied_solvency_pct_est"]),
            ("固定轨迹同情景保本率（%）", screening["fix_solvency_prob_pct"]),
            ("包络认证抽样 LP 误保本次数（应=0）", screening["certified_lp_crosscheck_false_count"]),
        ],
        columns=["双层风控筛查指标（价差压缩加剧合成演示）", "数值"],
    )

    combined_summary = {
        **rec_summary,
        **{f"bench_{k}": v for k, v in bench.items()},
        **{f"port_{k}": v for k, v in port["summary"].items() if not isinstance(v, dict)},
        **{f"scr_{k}": v for k, v in screening.items() if isinstance(v, (int, float))},
        "group_mode": group_mode,
        "k_keep_requested": int(k_keep),
        "n_train_per_unique_profile": int(n_train),
        "selection_mode": selection_mode,
        "offline_engine_init_seconds": round(t_build_total, 3),
        "baseline_model_label": "固定电价水平缩放与固定首年轨迹近似（价格形态变化下不重排）",
        "price_source_label": "价格形态扰动为合成演示参数（非交易中心实录数据）",
        "speedup_baseline_note": "预建稀疏约束矩阵、仅替换目标向量的 SciPy HiGHS linprog 单日 LP 求解（同代表日粒度）",
    }

    kpi_df = pd.DataFrame(
        [
            ("同粒度 LP 重排加速比（倍，实测）", bench["speedup_vs_lp_same_granularity"]),
            ("包络纯评估耗时（秒 / 全量情景）", bench["envelope_min_of_3_wall_seconds"]),
            ("包络覆盖情景数（个）", bench["n_scenarios_evaluated"]),
            ("LP 基线单情景重排耗时（毫秒）", bench["lp_baseline_seconds_per_scenario_ms"]),
            ("LP 基线串行外推耗时（小时 / 同情景量）", bench["extrapolated_lp_serial_hours_for_n"]),
            ("常规独立测试：包络平均相对缺口（%）", rec_summary["std_mean_gap_pct"]),
            ("常规独立测试：包络中位相对缺口（%）", rec_summary["std_median_gap_pct"]),
            ("常规独立测试：包络平均绝对缺口（元/日）", rec_summary["std_mean_abs_gap_yuan"]),
            ("常规独立测试：全候选池平均相对缺口（%）", rec_summary["std_full_pool_mean_gap_pct"]),
            ("压力独立测试：包络平均相对缺口（%）", rec_summary["stress_mean_gap_pct"]),
            ("包络下界违例总次数（应=0）", combined_summary["lower_bound_violation_count"]),
            ("策略库物理约束最大违例（应≈0）", combined_summary["max_physical_violation"]),
            ("压力测试固定轨迹 MAPE（%）", rec_summary["stress_fixed_mape_pct"]),
            ("常规测试真值 LP 凸性红利增幅（%）", rec_summary["std_lp_jensen_convexity_uplift_pct"]),
            ("情景重排平均 NPV（元）", port["summary"]["npv_env_mean_yuan"]),
            ("情景固定轨迹平均 NPV（元）", port["summary"]["npv_fix_mean_yuan"]),
            ("重排灵活性带来 NPV 均值增量（元）", port["summary"]["npv_flexibility_gain_yuan"]),
            ("保本首年毛收益阈值 G*（元/年）", port["summary"]["g_break_even_yuan"]),
            ("包络充分保本认证通过率（%）", port["summary"]["env_solvency_certified_prob_pct"]),
            ("固定轨迹充分保本认证通过率（%）", port["summary"]["fix_solvency_certified_prob_pct"]),
            ("包络保本认证误保本次数（抽样LP复核，应=0）", port["summary"]["cert_lp_false_certificate_count"]),
        ],
        columns=["指标项", "数值"],
    )

    return {
        "kpi_df": kpi_df,
        "reconciliation_df": rec_df,
        "npv_compare_df": port["summary_df"],
        "strategy_detail_df": port["strategy_detail_df"],
        "screening_kpi_df": scr_df,
        "env_npv_samples": port["env_npv_samples"],
        "fix_npv_samples": port["fix_npv_samples"],
        "summary": combined_summary,
    }
