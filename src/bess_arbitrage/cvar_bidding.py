"""CVaR 风险约束两阶段随机 MILP 现货日前投标与 Mean-CVaR 有效前沿（v0.6.0 模块 23）。

现实痛点与建模思想
------------------
现货市场中，储能电站在**日前阶段**申报次日充放电计划 ``q_DA = d_DA − c_DA`` 时，**日前出清价 ``P_DA`` 已知**，
但**实时价格 ``P_RT`` 尚未揭晓**（存在 AR(1) 波动、午间光伏深跌、晚高峰稀缺尖峰等强不确定性）。
传统确定性投标（只按日前价优化）或单一场景优化忽视“极端实时价格场景下的尾部亏损”。
本模块构建**两阶段随机混合整数线性规划（Two-Stage Stochastic MILP）**：

- **第一阶段（非预期决策 Here-and-Now）**：日前申报充放电 ``c_DA, d_DA`` 及充放电 0-1 硬互斥状态 ``u_DA``，
  所有实时场景共享同一套日前申报曲线（严格满足非预期性 Non-Anticipativity），且日前计划本身物理可行（SOC 递推、末端闭合）；
- **第二阶段（追索决策 Wait-and-See）**：每个价格场景 ``s`` 实现后，实时充放电 ``c_{s,t}, d_{s,t}`` 按该场景
  实时价格、偏差免考带宽与考核单价做物理可行调整（0-1 互斥 + SOC 递推 + 期末电量下限防掏空库存）；
- **结算精确一致性**：场景净收益 ``Π_s`` 完全采用 ``spot_mpc._settle_one_strategy`` 的日前全电量 + 实时偏差
  双结算公式；偏差免考带宽 ``band_t = r_band·|q_DA,t| + b_abs`` 中含决策变量 ``|q_DA,t|``，
  利用 0-1 硬互斥下 ``c_DA·d_DA = 0`` 推出**严格恒等式 ``|q_DA,t| = d_DA,t + c_DA,t``**（无近似线性化），
  从而使 MILP 内部目标系数与外部独立结算函数逐分逐厘一致（单元测试强制残差 ``< 1e-6`` 元）。
- **Rockafellar–Uryasev CVaR 线性化**（``tail_alpha`` 统一定义为**尾部概率比例**，如 ``0.10`` 表示最差 10% 场景，
  等价于置信水平 ``90%`` 的 CVaR）：
  ``CVaR_tail_loss = min_ζ [ ζ + (1/tail_alpha)·Σ_s p_s·u_s ]``，s.t. ``u_s ≥ L_s − ζ, u_s ≥ 0``（损失 ``L_s = −Π_s``）。
  当 ``n_scenarios × tail_alpha = k`` 为精确整数时，RU 最优值与“最差 k 个场景平均损失”**严格相等**（含并列值亦成立）。
- **Mean–CVaR 多目标与有效前沿**：最小化 ``(1−w)·E[L] + w·CVaR_tail_loss``（``w ∈ [0,1]``，``w`` 越大越厌恶尾部风险）。
  扫描 ``w`` 网格得到**样本内**与**独立样本外（Out-of-Sample）**的期望净收益–尾部平均净收益有效前沿，
  并与纯日前价静态计划 ``da_static`` 基线在**同一样本外响应规则**下公平对比。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .models import SimulationConfig
from .spot_mpc import (
    SpotSettlementParams,
    _settle_one_strategy,
    _solve_spot_lp,
    make_demo_spot_prices,
)

CVAR_BID_MODULE_NOTE = "CVaR 风险约束两阶段随机 MILP 现货投标（价格序列为合成演示数据，非真实交易中心实录）"


@dataclass(frozen=True)
class CVarBiddingParams:
    """CVaR 随机投标参数（独立数据类，不进入主配置指纹）。"""

    n_scenarios: int = 20
    tail_alpha: float = 0.10
    volatility: float = 0.35
    spike_strength: float = 1.0
    price_seed: int = 42
    scenario_seed: int = 1000
    oos_seed: int = 50_000
    n_oos: int = 20
    enforce_end_soc_floor_e_init: bool = True
    mip_rel_gap: float = 1e-4
    time_limit_s: float | None = 15.0

    def __post_init__(self) -> None:
        if isinstance(self.n_scenarios, bool) or int(self.n_scenarios) < 2:
            raise ValueError("n_scenarios 必须为 ≥2 的整数")
        if not (0.0 < float(self.tail_alpha) < 1.0):
            raise ValueError("tail_alpha（尾部概率比例）必须在 (0, 1) 开区间内")
        if not np.isfinite(self.volatility) or self.volatility < 0:
            raise ValueError("volatility 必须为非负有限数")
        if not np.isfinite(self.spike_strength) or self.spike_strength < 0:
            raise ValueError("spike_strength 必须为非负有限数")
        if isinstance(self.n_oos, bool) or int(self.n_oos) < 1:
            raise ValueError("n_oos 必须为 ≥1 的整数")
        if not (0.0 <= float(self.mip_rel_gap) <= 1.0):
            raise ValueError("mip_rel_gap 须在 [0, 1] 内")
        if self.time_limit_s is not None and (not np.isfinite(self.time_limit_s) or self.time_limit_s <= 0):
            raise ValueError("time_limit_s 若指定须为正有限数")

    @property
    def tail_count_k(self) -> int:
        """尾部样本数 ``k = ceil(n_scenarios · tail_alpha)``（用于样本内离散尾部平均口径）。"""
        return int(np.ceil(int(self.n_scenarios) * float(self.tail_alpha) - 1e-12))

    @property
    def is_exact_integer_k(self) -> bool:
        """判断 ``n_scenarios × tail_alpha`` 是否为精确整数（决定 RU 连续线性化与离散排序口径是否严格相等）。"""
        prod = int(self.n_scenarios) * float(self.tail_alpha)
        return abs(prod - round(prod)) < 1e-9


def generate_spot_price_scenarios(
    p_da_base: np.ndarray,
    n_scenarios: int,
    *,
    dt_hours: float = 1.0,
    seed: int = 1000,
    volatility: float = 0.35,
    spike_strength: float = 1.0,
) -> np.ndarray:
    """在**已知固定日前价曲线 ``P_DA``** 基础上生成 ``N × T`` 个实时价格场景。

    物理口径：日前申报时刻日前出清价 ``P_DA`` 已公布（确定已知），不确定性仅来自实时出清价偏差
    ``ε_t = P_RT,t − P_DA,t``（AR(1) 自相关噪声 + 午间深跌 + 晚高峰尖峰）。
    复用 ``make_demo_spot_prices`` 生成 ``(da_draw, rt_draw)`` 后取纯扰动差 ``rt_draw − da_draw``
    （该差值精确抵消 ``make_demo_spot_prices`` 的日间水平偏移 ``day_level``，只保留纯扰动项），
    叠加到固定 ``p_da_base`` 上得到 ``P_RT_s = P_DA + ε_s``。
    """
    n = int(n_scenarios)
    t_len = int(len(p_da_base))
    if n < 1 or t_len < 1:
        raise ValueError("场景数与价格序列长度必须为正")
    out = np.empty((n, t_len), dtype=float)
    for s in range(n):
        da_d, rt_d = make_demo_spot_prices(
            days=1,
            dt_hours=float(dt_hours),
            seed=int(seed) + s,
            volatility=float(volatility),
            spike_strength=float(spike_strength),
        )
        if len(da_d) != t_len:
            raise ValueError(f"P_DA 长度 {t_len} 与一天时段数 {len(da_d)}（dt_hours={dt_hours}）不一致")
        eps = rt_d - da_d
        out[s, :] = p_da_base + eps
    return out


def build_da_static_plan(
    config: SimulationConfig,
    p_da: np.ndarray,
    params: SpotSettlementParams | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """求解纯日前价格最优的确定性计划 ``da_static``（日前末端 SOC 闭合回初始，0-1 互斥）。"""
    b = config.battery
    p = params or SpotSettlementParams()
    cap = float(b.nominal_capacity_kwh)
    e_min, e_max = float(b.min_soc) * cap, float(b.max_soc) * cap
    e_init = float(b.initial_soc) * cap
    f = float(p.charge_extra_fee_yuan_per_kwh)
    T = len(p_da)
    day_indices = np.floor((np.arange(T, dtype=float) * p.dt_hours) / 24.0 + 1e-12).astype(int)
    groups = [np.where(day_indices == dn)[0] for dn in np.unique(day_indices)]
    bud = float(p.daily_discharge_cycle_limit) * cap if p.daily_discharge_cycle_limit is not None else 1e18
    budgets = [bud] * len(groups)
    return _solve_spot_lp(
        np.asarray(p_da, dtype=float) + f,
        np.asarray(p_da, dtype=float),
        dt_hours=p.dt_hours,
        p_kw=b.power_kw,
        eta_c=b.charge_efficiency,
        eta_d=b.discharge_efficiency,
        e_min=e_min,
        e_max=e_max,
        e_init=e_init,
        end_soc_target=e_init,
        end_soc_floor=None,
        terminal_value_per_kwh_internal=0.0,
        day_groups=groups,
        day_budgets=budgets,
    )


def _solve_two_stage_cvar_milp(
    p_da: np.ndarray,
    p_rt_scenarios: np.ndarray,
    *,
    capacity_kwh: float,
    p_kw: float,
    e_min: float,
    e_max: float,
    e_init: float,
    eta_c: float,
    eta_d: float,
    spot_params: SpotSettlementParams,
    cvar_params: CVarBiddingParams,
    risk_weight: float,
) -> dict[str, Any]:
    """求解单权重 ``w`` 的两阶段随机 MILP，返回物理轨迹与真实结算结果（后处理不读目标松弛变量）。"""
    T = int(len(p_da))
    S = int(p_rt_scenarios.shape[0])
    dt = float(spot_params.dt_hours)
    p_slot = float(p_kw) * dt
    f = float(spot_params.charge_extra_fee_yuan_per_kwh)
    pen = float(spot_params.dev_penalty_yuan_per_kwh)
    r_band = float(spot_params.dev_band_ratio)
    b_abs = float(spot_params.dev_band_abs_kwh)
    alpha_t = float(cvar_params.tail_alpha)
    w = float(risk_weight)
    if not (0.0 <= w <= 1.0):
        raise ValueError("risk_weight w 必须在 [0, 1] 内")
    probs = np.full(S, 1.0 / S, dtype=float)

    # 变量索引分配：
    # 一阶段：c_DA [0,T), d_DA [T,2T), e_DA [2T,3T), u_DA [3T,4T)
    # 每场景 s（步长 5T）：c_s, d_s, e_s, h_s, u_s
    # 尾部：ζ (zeta_idx), u_cvar_0..u_cvar_{S-1}
    base_da = 0
    n_da_var = 4 * T
    scen_stride = 5 * T
    s_base = n_da_var
    zeta_idx = n_da_var + S * scen_stride
    u_cvar_base = zeta_idx + 1
    n_var = u_cvar_base + S

    c_da = base_da + np.arange(0, T)
    d_da = base_da + np.arange(T, 2 * T)
    e_da = base_da + np.arange(2 * T, 3 * T)
    u_da = base_da + np.arange(3 * T, 4 * T)

    # 预计算目标向量（最小化 (1-w)E[L] + w·CVaR_loss，其中 L_s = -Π_s）
    obj = np.zeros(n_var, dtype=float)
    # 先构造每个场景收益向量 π_s 的线性映射（稀疏三元组）
    # profit_cols[s] = (cols, vals)
    profit_cols: list[tuple[np.ndarray, np.ndarray]] = []

    for s in range(S):
        sb = s_base + s * scen_stride
        c_s = sb + np.arange(0, T)
        d_s = sb + np.arange(T, 2 * T)
        h_s = sb + np.arange(3 * T, 4 * T)
        prt = p_rt_scenarios[s]
        # Π_s = Σ [ (P_DA - P_RT)*d_DA + (P_RT - P_DA)*c_DA + P_RT*d_s - (P_RT+f)*c_s - pen*h_s ]
        cols = np.concatenate([d_da, c_da, d_s, c_s, h_s])
        vals = np.concatenate([p_da - prt, prt - p_da, prt, -(prt + f), np.full(T, -pen)])
        profit_cols.append((cols, vals))
        # 最小化目标中的期望损失项：-(1-w)*p_s * Π_s
        np.add.at(obj, cols, -(1.0 - w) * probs[s] * vals)

    obj[zeta_idx] = w
    for s in range(S):
        obj[u_cvar_base + s] = w * probs[s] / alpha_t

    # 等式约束（SOC 递推与一阶段末端闭合）
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq: list[float] = []
    r_eq = 0

    def _add_soc_chain(c_idx: np.ndarray, d_idx: np.ndarray, e_idx: np.ndarray) -> None:
        nonlocal r_eq
        for t in range(T):
            eq_rows.extend([r_eq, r_eq, r_eq])
            eq_cols.extend([int(e_idx[t]), int(c_idx[t]), int(d_idx[t])])
            eq_vals.extend([1.0, -eta_c, 1.0 / eta_d])
            if t > 0:
                eq_rows.append(r_eq)
                eq_cols.append(int(e_idx[t - 1]))
                eq_vals.append(-1.0)
                b_eq.append(0.0)
            else:
                b_eq.append(float(e_init))
            r_eq += 1

    _add_soc_chain(c_da, d_da, e_da)
    # 日前申报末端严格闭合 e_DA[T-1] = e_init
    eq_rows.append(r_eq)
    eq_cols.append(int(e_da[T - 1]))
    eq_vals.append(1.0)
    b_eq.append(float(e_init))
    r_eq += 1

    for s in range(S):
        sb = s_base + s * scen_stride
        _add_soc_chain(sb + np.arange(0, T), sb + np.arange(T, 2 * T), sb + np.arange(2 * T, 3 * T))

    # 不等式约束
    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    b_ub: list[float] = []
    r_ub = 0

    def _put_ub(cols_: list[int] | np.ndarray, vals_: list[float], rhs: float) -> None:
        nonlocal r_ub
        for cc, vv in zip(cols_, vals_, strict=True):
            ub_rows.append(r_ub)
            ub_cols.append(int(cc))
            ub_vals.append(float(vv))
        b_ub.append(float(rhs))
        r_ub += 1

    # 一阶段互斥
    for t in range(T):
        _put_ub([c_da[t], u_da[t]], [1.0, -p_slot], 0.0)
        _put_ub([d_da[t], u_da[t]], [1.0, p_slot], p_slot)

    e_end_floor = float(e_init) if cvar_params.enforce_end_soc_floor_e_init else float(e_min)

    # 日历日分组（支持可选日放电循环预算，单位与 spot_mpc 一致：次数 × 额定容量 kWh）
    day_indices = np.floor((np.arange(T, dtype=float) * dt) / 24.0 + 1e-12).astype(int)
    day_grps = [np.where(day_indices == dn)[0] for dn in np.unique(day_indices)]
    daily_bud = (
        float(spot_params.daily_discharge_cycle_limit) * float(capacity_kwh)
        if spot_params.daily_discharge_cycle_limit is not None
        else None
    )
    if daily_bud is not None:
        for grp in day_grps:
            _put_ub([d_da[int(t)] for t in grp], [1.0] * len(grp), max(0.0, daily_bud))

    for s in range(S):
        sb = s_base + s * scen_stride
        c_s = sb + np.arange(0, T)
        d_s = sb + np.arange(T, 2 * T)
        e_s = sb + np.arange(2 * T, 3 * T)
        h_s = sb + np.arange(3 * T, 4 * T)
        u_s = sb + np.arange(4 * T, 5 * T)

        # 期末储电下限：-e_s[T-1] <= -e_end_floor
        _put_ub([e_s[T - 1]], [-1.0], -e_end_floor)
        # 互斥
        for t in range(T):
            _put_ub([c_s[t], u_s[t]], [1.0, -p_slot], 0.0)
            _put_ub([d_s[t], u_s[t]], [1.0, p_slot], p_slot)
            # 免考带宽 h 精确线性化（利用 c_DA·d_DA = 0 恒等式 |q_DA| = d_DA + c_DA）：
            # (a) q_s - q_DA - band <= h ⟺
            #     d_s - c_s - d_DA + c_DA - r_band*(d_DA + c_DA) - h <= b_abs
            #     => d_s - c_s - (1+r_band)*d_DA + (1-r_band)*c_DA - h <= b_abs
            _put_ub(
                [d_s[t], c_s[t], d_da[t], c_da[t], h_s[t]],
                [1.0, -1.0, -(1.0 + r_band), (1.0 - r_band), -1.0],
                b_abs,
            )
            # (b) -(q_s - q_DA) - band <= h ⟺
            #     -d_s + c_s + d_DA - c_DA - r_band*(d_DA + c_DA) - h <= b_abs
            _put_ub(
                [d_s[t], c_s[t], d_da[t], c_da[t], h_s[t]],
                [-1.0, 1.0, (1.0 - r_band), -(1.0 + r_band), -1.0],
                b_abs,
            )

        if daily_bud is not None:
            for grp in day_grps:
                _put_ub([d_s[int(t)] for t in grp], [1.0] * len(grp), max(0.0, daily_bud))

        # CVaR 约束：L_s - ζ - ν_s <= 0（ν_s 即下方索引 u_cvar_base+s 的变量；区别于上面互斥二进制变量 u_s），其中 L_s = -Π_s
        cols_p, vals_p = profit_cols[s]
        cv_cols = list(cols_p) + [zeta_idx, u_cvar_base + s]
        cv_vals = list(-vals_p) + [-1.0, -1.0]
        _put_ub(cv_cols, cv_vals, 0.0)


    rows_all = r_eq + r_ub
    row_idx = np.concatenate([np.asarray(eq_rows, dtype=int), np.asarray(ub_rows, dtype=int) + r_eq])
    col_idx = np.concatenate([np.asarray(eq_cols, dtype=int), np.asarray(ub_cols, dtype=int)])
    vals_all = np.concatenate([np.asarray(eq_vals, dtype=float), np.asarray(ub_vals, dtype=float)])
    a_mat = coo_matrix((vals_all, (row_idx, col_idx)), shape=(rows_all, n_var)).tocsr()
    lb_con = np.concatenate([np.asarray(b_eq, dtype=float), np.full(r_ub, -np.inf)])
    ub_con = np.concatenate([np.asarray(b_eq, dtype=float), np.asarray(b_ub, dtype=float)])

    # 变量上下界
    lb_var = np.full(n_var, -np.inf, dtype=float)
    ub_var = np.full(n_var, np.inf, dtype=float)
    integrality = np.zeros(n_var, dtype=np.int64)

    lb_var[c_da] = 0.0
    ub_var[c_da] = p_slot
    lb_var[d_da] = 0.0
    ub_var[d_da] = p_slot
    lb_var[e_da] = e_min
    ub_var[e_da] = e_max
    lb_var[u_da] = 0.0
    ub_var[u_da] = 1.0
    integrality[u_da] = 1

    for s in range(S):
        sb = s_base + s * scen_stride
        cs = sb + np.arange(0, T)
        ds = sb + np.arange(T, 2 * T)
        es = sb + np.arange(2 * T, 3 * T)
        hs = sb + np.arange(3 * T, 4 * T)
        us = sb + np.arange(4 * T, 5 * T)
        lb_var[cs] = 0.0
        ub_var[cs] = p_slot
        lb_var[ds] = 0.0
        ub_var[ds] = p_slot
        lb_var[es] = e_min
        ub_var[es] = e_max
        lb_var[hs] = 0.0
        ub_var[hs] = np.inf
        lb_var[us] = 0.0
        ub_var[us] = 1.0
        integrality[us] = 1
    # ζ 取充分大有限边界 [-1e7, 1e7]（避免无界列数值病态，同时远大于任何合理日前亏损绝对值）
    lb_var[zeta_idx] = -1e7
    ub_var[zeta_idx] = 1e7
    lb_var[u_cvar_base:] = 0.0
    ub_var[u_cvar_base:] = np.inf

    options: dict[str, Any] = {"mip_rel_gap": float(cvar_params.mip_rel_gap), "disp": False}
    if cvar_params.time_limit_s is not None:
        options["time_limit"] = float(cvar_params.time_limit_s)

    res = milp(
        c=obj,
        integrality=integrality,
        bounds=Bounds(lb_var, ub_var),
        constraints=LinearConstraint(a_mat, lb_con, ub_con),
        options=options,
    )
    if res.x is None or (not res.success and int(res.status) != 1):
        raise RuntimeError(f"两阶段 CVaR 随机 MILP 求解失败（status={res.status}）：{res.message}")

    x = np.asarray(res.x, dtype=float)
    sol_c_da = np.where(np.abs(x[c_da]) < 1e-8, 0.0, x[c_da])
    sol_d_da = np.where(np.abs(x[d_da]) < 1e-8, 0.0, x[d_da])
    c_da_sol, d_da_sol = _clean_overlap(sol_c_da, sol_d_da)

    c_real_mat = np.zeros((S, T), dtype=float)
    d_real_mat = np.zeros((S, T), dtype=float)
    e_real_mat = np.zeros((S, T), dtype=float)
    profit_vec = np.zeros(S, dtype=float)
    penalty_vec = np.zeros(S, dtype=float)
    max_settle_diff = 0.0
    e_lt = np.zeros(T, dtype=float)
    p_lt = np.zeros(T, dtype=float)

    for s in range(S):
        sb = s_base + s * scen_stride
        cs_raw = np.where(np.abs(x[sb : sb + T]) < 1e-8, 0.0, x[sb : sb + T])
        ds_raw = np.where(np.abs(x[sb + T : sb + 2 * T]) < 1e-8, 0.0, x[sb + T : sb + 2 * T])
        cs, ds = _clean_overlap(cs_raw, ds_raw)
        es = np.empty(T, dtype=float)
        e_cur = float(e_init)
        for t in range(T):
            e_cur = min(e_max, max(e_min, e_cur + eta_c * cs[t] - ds[t] / eta_d))
            es[t] = e_cur
        c_real_mat[s] = cs
        d_real_mat[s] = ds
        e_real_mat[s] = es
        st = _settle_one_strategy(
            d_da=d_da_sol,
            c_da=c_da_sol,
            d_real=ds,
            c_real=cs,
            p_da=p_da,
            p_rt=p_rt_scenarios[s],
            e_lt=e_lt,
            p_lt=p_lt,
            params=spot_params,
        )
        profit_vec[s] = float(st["r_net_settlement_yuan"])
        penalty_vec[s] = float(st["penalty_yuan"])
        max_settle_diff = max(max_settle_diff, abs(st["identity_residual_yuan"]))

    # 日放电预算硬裁剪后同样清理自洽（由外层带 cap 的版本负责精确约束，这里只做内部后处理记录）
    return {
        "c_da": c_da_sol,
        "d_da": d_da_sol,
        "c_real": c_real_mat,
        "d_real": d_real_mat,
        "e_real": e_real_mat,
        "profit_vec": profit_vec,
        "penalty_vec": penalty_vec,
        "solver_success": bool(res.success),
        "solver_status": int(res.status),
        "solver_message": str(res.message),
        "solver_mip_gap": float(getattr(res, "mip_gap", 0.0) or 0.0),
        "obj_value_min": float(res.fun) if res.fun is not None else float("nan"),
        "settlement_identity_max_residual": max_settle_diff,
    }


def _clean_overlap(c_arr: np.ndarray, d_arr: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """清理 MILP 数值容差级的同时充放微小重叠并保证非负（与 spot_mpc 后处理一致）。"""
    c_out = np.maximum(0.0, np.asarray(c_arr, dtype=float).copy())
    d_out = np.maximum(0.0, np.asarray(d_arr, dtype=float).copy())
    overlap = np.minimum(c_out, d_out)
    c_out = np.where(c_out < 1e-7, 0.0, c_out - overlap)
    d_out = np.where(d_out < 1e-7, 0.0, d_out - overlap)
    c_out = np.maximum(0.0, c_out)
    d_out = np.maximum(0.0, d_out)
    return c_out, d_out


def compute_ru_cvar_loss(losses: np.ndarray, probs: np.ndarray, tail_alpha: float) -> dict[str, float | int | bool]:
    """Rockafellar–Uryasev 离散 CVaR 独立核验（最小化 ``ζ + (1/α_tail) Σ p_s (L_s - ζ)+``）。

    对离散经验分布，最优 ``ζ*`` 必可取在经验分位点 ``L_(⌈(1-α_tail)·?⌉)`` ——
    准确地说对应排序损失升序第 ``S - ceil(...)`` 个序统计量；这里用解析候选集 ``{L_s}`` 精确枚举取最小
    （凸分段线性函数的分段点必在所有 ``L_s`` 处，因此枚举 ``{L_s}`` 给出的就是**精确全局最小值**，无任何网格近似！），
    并与升序尾部积分插值公式对照。
    """
    l_arr = np.asarray(losses, dtype=float).ravel()
    p_arr = np.asarray(probs, dtype=float).ravel()
    if l_arr.size == 0 or l_arr.shape != p_arr.shape:
        raise ValueError("losses 与 probs 必须等长非空")
    a = float(tail_alpha)
    if not (0.0 < a < 1.0):
        raise ValueError("tail_alpha 必须在 (0, 1) 内")
    cands = np.unique(l_arr)
    vals = cands + (1.0 / a) * np.sum(p_arr[None, :] * np.maximum(0.0, l_arr[None, :] - cands[:, None]), axis=1)
    best_i = int(np.argmin(vals))
    ru_min = float(vals[best_i])
    zeta_star = float(cands[best_i])
    return {
        "ru_cvar_loss_min": ru_min,
        "zeta_star": zeta_star,
        "n_candidates_evaluated": int(len(cands)),
    }


def evaluate_plan_oos(
    config: SimulationConfig,
    p_da: np.ndarray,
    p_rt_oos: np.ndarray,
    c_da: np.ndarray,
    d_da: np.ndarray,
    spot_params: SpotSettlementParams,
    *,
    end_soc_floor: float,
) -> pd.DataFrame:
    """对给定固定日前申报 ``(c_da, d_da)`` 在独立样本外实时价格场景下做实时最优响应回测并精确结算。

    样本外响应规则对所有投标方案**完全相同**：已知该场景实时价序列 ``P_RT``，以 ``da_q_ref = q_DA``、
    免考带宽 ``band = r_band·|q_DA| + b_abs`` 和考核费率 ``pen`` 调用与 v0.5 一致的 ``_solve_spot_lp``
    求实时充放电轨迹（0-1 互斥硬约束 + 期末 SOC 下限），再用 ``_settle_one_strategy`` 做三层账户对账结算。
    """
    b = config.battery
    cap = float(b.nominal_capacity_kwh)
    e_min, e_max = float(b.min_soc) * cap, float(b.max_soc) * cap
    f = float(spot_params.charge_extra_fee_yuan_per_kwh)
    pen = float(spot_params.dev_penalty_yuan_per_kwh)
    q_da = d_da - c_da
    band = spot_params.dev_band_ratio * np.abs(q_da) + spot_params.dev_band_abs_kwh

    rows: list[dict[str, float | int]] = []
    for n_idx in range(len(p_rt_oos)):
        prt = p_rt_oos[n_idx]
        c_r, d_r, _e_r = _solve_spot_lp(
            prt + f,
            prt,
            dt_hours=spot_params.dt_hours,
            p_kw=b.power_kw,
            eta_c=b.charge_efficiency,
            eta_d=b.discharge_efficiency,
            e_min=e_min,
            e_max=e_max,
            e_init=float(b.initial_soc) * cap,
            end_soc_target=None,
            end_soc_floor=end_soc_floor,
            terminal_value_per_kwh_internal=0.0,
            da_q_ref=q_da if pen > 0 else None,
            band_ref=band if pen > 0 else None,
            dev_penalty_obj=pen,
        )
        st = _settle_one_strategy(
            d_da=d_da,
            c_da=c_da,
            d_real=d_r,
            c_real=c_r,
            p_da=p_da,
            p_rt=prt,
            e_lt=np.zeros(len(p_da), dtype=float),
            p_lt=np.zeros(len(p_da), dtype=float),
            params=spot_params,
        )
        rows.append(
            {
                "场景序号": n_idx,
                "样本外净结算收益(元)": st["r_net_settlement_yuan"],
                "日前全电量收益(元)": st["r_da_yuan"],
                "实时偏差结算收益(元)": st["r_dev_yuan"],
                "偏差考核罚款(元)": st["penalty_yuan"],
                "超带宽偏差电量(kWh)": st["excess_dev_kwh"],
                "双结算恒等式残差(元)": st["identity_residual_yuan"],
            }
        )
    return pd.DataFrame(rows)


def summarize_profit_vector(profit_arr: np.ndarray, tail_alpha: float) -> dict[str, float | int]:
    """汇总净收益样本序列的核心统计量（尾部平均净收益采用离散最差 ``k=ceil(α·n)`` 个样本均值）。"""
    arr = np.asarray(profit_arr, dtype=float).ravel()
    n = int(arr.size)
    k = int(max(1, int(np.ceil(float(tail_alpha) * n - 1e-12))))
    srt = np.sort(arr)  # 升序：最小（最差）收益在前
    tail_mean_profit = float(np.mean(srt[:k]))
    return {
        "n": n,
        "k_tail": k,
        "mean_profit": float(np.mean(arr)),
        "std_profit": float(np.std(arr, ddof=0)),
        "p5_profit": float(np.percentile(arr, 5.0)),
        "worst_profit": float(np.min(arr)),
        "tail_mean_profit": tail_mean_profit,
        "cvar_loss_tail_mean": -tail_mean_profit,
        "prob_profit_negative": float(np.mean(arr < 0.0)),
    }


@dataclass
class CVarBiddingResult:
    """CVaR 随机投标有效前沿结果容器。"""

    summary: dict[str, Any]
    frontier_df: pd.DataFrame
    hourly_plan_df: pd.DataFrame
    scenario_detail_df: pd.DataFrame
    oos_samples_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """返回字典视图（便于服务层导出）。"""
        return {
            "summary": self.summary,
            "frontier_df": self.frontier_df,
            "hourly_plan_df": self.hourly_plan_df,
            "scenario_detail_df": self.scenario_detail_df,
            "oos_samples_df": self.oos_samples_df,
            "assumptions": self.assumptions,
        }


def run_cvar_bidding_analysis(
    config: SimulationConfig,
    *,
    p_da: np.ndarray | None = None,
    spot_params: SpotSettlementParams | None = None,
    cvar_params: CVarBiddingParams | None = None,
    w_grid: tuple[float, ...] | list[float] = (0.0, 0.25, 0.5, 0.75, 0.95),
    source_note: str | None = None,
) -> CVarBiddingResult:
    """运行 Mean–CVaR 两阶段随机 MILP 投标优化与样本内/外有效前沿分析。

    Parameters
    ----------
    config:
        主仿真配置（仅读取额定容量、额定功率、充放电效率、SOC 上下限与初始 SOC，不修改配置指纹）。
    p_da:
        可选已知日前出清价序列（元/kWh）；缺省使用 ``make_demo_spot_prices(days=1, seed=price_seed)`` 的合成演示日前价。
    spot_params:
        双结算与偏差考核参数（复用 ``spot_mpc.SpotSettlementParams``）。
    cvar_params:
        随机场景数、尾部概率 ``tail_alpha``、样本外场景数 ``n_oos`` 等参数。
    w_grid:
        风险厌恶权重扫描网格 ``w ∈ [0,1]``（``w=0`` 为风险中性期望收益最大，``w`` 越大越厌恶尾部）。
        默认上限取 ``0.95`` 而非 ``1.00``：保留 5% 期望权重可打破纯尾部目标下非尾部场景零权重的对称退化，
        使 MILP 全部快速收敛至 ``optimal``（用户显式传入 ``1.0`` 仍完全支持，并有 ``time_limit_s`` 兜底）。
    source_note:
        自定义日前价来源说明；默认显式声明为合成演示数据。
    """
    if not w_grid:
        raise ValueError("w_grid 不能为空")
    w_list = [float(w) for w in w_grid]
    for w in w_list:
        if not (0.0 <= w <= 1.0):
            raise ValueError(f"风险厌恶权重 w 必须在 [0,1] 内，收到 {w}")

    sp = spot_params or SpotSettlementParams()
    cp = cvar_params or CVarBiddingParams()
    b = config.battery
    cap = float(b.nominal_capacity_kwh)
    e_min, e_max = float(b.min_soc) * cap, float(b.max_soc) * cap
    e_init = float(b.initial_soc) * cap

    if p_da is None:
        p_da_arr, _ = make_demo_spot_prices(
            days=1, dt_hours=sp.dt_hours, seed=cp.price_seed, volatility=0.35
        )
        note = source_note or CVAR_BID_MODULE_NOTE
    else:
        p_da_arr = np.asarray(p_da, dtype=float).ravel()
        note = source_note or "调用方传入日前价格序列（来源由调用方负责标注）"
    t_len = int(len(p_da_arr))
    if t_len < 4 or not np.all(np.isfinite(p_da_arr)):
        raise ValueError("日前价格序列长度须 ≥4 且全为有限数")

    # 训练场景与独立样本外场景（互不重叠的确定性种子流）
    rt_train = generate_spot_price_scenarios(
        p_da_arr,
        cp.n_scenarios,
        dt_hours=sp.dt_hours,
        seed=cp.scenario_seed,
        volatility=cp.volatility,
        spike_strength=cp.spike_strength,
    )
    rt_oos = generate_spot_price_scenarios(
        p_da_arr,
        cp.n_oos,
        dt_hours=sp.dt_hours,
        seed=cp.oos_seed,
        volatility=cp.volatility,
        spike_strength=cp.spike_strength,
    )

    # 基线：纯日前价最优静态计划 da_static
    c_da_base, d_da_base, _ = build_da_static_plan(config, p_da_arr, sp)
    end_floor = e_init if cp.enforce_end_soc_floor_e_init else e_min

    # 基线样本内表现（用与所有方案相同的样本外响应规则在训练场景上评估，另附“刚性执行日前计划”收益）
    base_in_sample_df = evaluate_plan_oos(config, p_da_arr, rt_train, c_da_base, d_da_base, sp, end_soc_floor=end_floor)
    base_oos_df = evaluate_plan_oos(config, p_da_arr, rt_oos, c_da_base, d_da_base, sp, end_soc_floor=end_floor)
    base_in_stat = summarize_profit_vector(base_in_sample_df["样本外净结算收益(元)"].to_numpy(), cp.tail_alpha)
    base_oos_stat = summarize_profit_vector(base_oos_df["样本外净结算收益(元)"].to_numpy(), cp.tail_alpha)
    # 刚性执行（零偏差）净收益（日前结算收益扣充电附加费已在 r_da 内）
    q_zero_dev_profit = float(
        _settle_one_strategy(
            d_da=d_da_base,
            c_da=c_da_base,
            d_real=d_da_base,
            c_real=c_da_base,
            p_da=p_da_arr,
            p_rt=p_da_arr,
            e_lt=np.zeros(t_len, dtype=float),
            p_lt=np.zeros(t_len, dtype=float),
            params=sp,
        )["r_net_settlement_yuan"]
    )

    frontier_rows: list[dict[str, Any]] = []
    scen_detail_rows: list[dict[str, Any]] = []
    oos_detail_rows: list[dict[str, Any]] = []
    hourly_dfs: list[pd.DataFrame] = []
    best_oos_row: dict[str, Any] | None = None

    # 加入基线行（w 标记为 None，策略类型标记为 da_static）
    frontier_rows.append(
        {
            "方案键": "da_static",
            "方案名称": "纯日前价静态计划 (da_static)",
            "风险厌恶权重w": np.nan,
            "样本内期望净收益(元)": base_in_stat["mean_profit"],
            "样本内尾部平均净收益(元)": base_in_stat["tail_mean_profit"],
            "样本内最坏场景净收益(元)": base_in_stat["worst_profit"],
            "样本内考核罚款均值(元)": float(base_in_sample_df["偏差考核罚款(元)"].mean()),
            "样本外期望净收益(元)": base_oos_stat["mean_profit"],
            "样本外尾部平均净收益(元)": base_oos_stat["tail_mean_profit"],
            "样本外最坏场景净收益(元)": base_oos_stat["worst_profit"],
            "样本外P5净收益(元)": base_oos_stat["p5_profit"],
            "样本外净收益标准差(元)": base_oos_stat["std_profit"],
            "样本外亏损概率": base_oos_stat["prob_profit_negative"],
            "样本外考核罚款均值(元)": float(base_oos_df["偏差考核罚款(元)"].mean()),
            "充放同时重叠最大值(kWh)": float(np.max(np.minimum(c_da_base, d_da_base))),
            "RU与离散k均值最大差(元)": 0.0,
            "MIP间隙": 0.0,
            "求解状态": "ok",
        }
    )
    for rec in base_oos_df.to_dict("records"):
        oos_detail_rows.append({"方案键": "da_static", "风险厌恶权重w": np.nan, **rec})

    for w in w_list:
        sol = _solve_two_stage_cvar_milp(
            p_da_arr,
            rt_train,
            capacity_kwh=cap,
            p_kw=b.power_kw,
            e_min=e_min,
            e_max=e_max,
            e_init=e_init,
            eta_c=b.charge_efficiency,
            eta_d=b.discharge_efficiency,
            spot_params=sp,
            cvar_params=cp,
            risk_weight=w,
        )
        c_da_w = sol["c_da"]
        d_da_w = sol["d_da"]
        profit_in = np.asarray(sol["profit_vec"], dtype=float)
        stat_in = summarize_profit_vector(profit_in, cp.tail_alpha)

        # RU 独立对账：L_s = -Π_s（等概率 p_s = 1/S）
        probs = np.full(len(profit_in), 1.0 / len(profit_in))
        ru = compute_ru_cvar_loss(-profit_in, probs, cp.tail_alpha)
        ru_vs_discrete_diff = abs((-float(ru["ru_cvar_loss_min"])) - stat_in["tail_mean_profit"])

        # 样本外回测（与 da_static 完全相同的响应规则）
        oos_df = evaluate_plan_oos(config, p_da_arr, rt_oos, c_da_w, d_da_w, sp, end_soc_floor=end_floor)
        stat_oos = summarize_profit_vector(oos_df["样本外净结算收益(元)"].to_numpy(), cp.tail_alpha)

        q_da_w = d_da_w - c_da_w
        label = f"随机投标 w={w:.2f}"
        key = f"cvar_w_{w:.2f}"

        # 日前计划 SOC 轨迹核验
        e_da_arr = np.empty(t_len, dtype=float)
        e_c = e_init
        for t in range(t_len):
            e_c = min(e_max, max(e_min, e_c + b.charge_efficiency * c_da_w[t] - d_da_w[t] / b.discharge_efficiency))
            e_da_arr[t] = e_c

        hourly_dfs.append(
            pd.DataFrame(
                {
                    "方案键": key,
                    "风险厌恶权重w": w,
                    "时段t": np.arange(t_len, dtype=int),
                    "日前价P_DA(元/kWh)": p_da_arr,
                    "日前充电申报(kWh)": c_da_w,
                    "日前放电申报(kWh)": d_da_w,
                    "日前净放电申报(kWh)": q_da_w,
                    "日前计划内部电量(kWh)": e_da_arr,
                    "日前计划充电功率(kW)": c_da_w / sp.dt_hours,
                    "日前计划放电功率(kW)": d_da_w / sp.dt_hours,
                    "日前计划SOC(%)": 100.0 * e_da_arr / cap,
                }
            )
        )

        for s_idx in range(len(profit_in)):
            scen_detail_rows.append(
                {
                    "方案键": key,
                    "风险厌恶权重w": w,
                    "训练场景序号": s_idx,
                    "样本内净结算收益(元)": float(profit_in[s_idx]),
                    "样本内考核罚款(元)": float(sol["penalty_vec"][s_idx]),
                    "是否属于最差k尾部": bool(profit_in[s_idx] <= np.sort(profit_in)[cp.tail_count_k - 1]),
                }
            )
        for rec in oos_df.to_dict("records"):
            oos_detail_rows.append({"方案键": key, "风险厌恶权重w": w, **rec})

        row_out = {
            "方案键": key,
            "方案名称": label,
            "风险厌恶权重w": float(w),
            "样本内期望净收益(元)": stat_in["mean_profit"],
            "样本内尾部平均净收益(元)": stat_in["tail_mean_profit"],
            "样本内最坏场景净收益(元)": stat_in["worst_profit"],
            "样本内考核罚款均值(元)": float(np.mean(sol["penalty_vec"])),
            "样本外期望净收益(元)": stat_oos["mean_profit"],
            "样本外尾部平均净收益(元)": stat_oos["tail_mean_profit"],
            "样本外最坏场景净收益(元)": stat_oos["worst_profit"],
            "样本外P5净收益(元)": stat_oos["p5_profit"],
            "样本外净收益标准差(元)": stat_oos["std_profit"],
            "样本外亏损概率": stat_oos["prob_profit_negative"],
            "样本外考核罚款均值(元)": float(oos_df["偏差考核罚款(元)"].mean()),
            "充放同时重叠最大值(kWh)": float(max(np.max(np.minimum(c_da_w, d_da_w)), np.max(np.minimum(sol["c_real"], sol["d_real"])))),
            "RU与离散k均值最大差(元)": float(ru_vs_discrete_diff),
            "MIP间隙": float(sol["solver_mip_gap"]),
            "求解状态": "optimal" if sol["solver_success"] else f"status_{sol['solver_status']}",
        }
        frontier_rows.append(row_out)
        if best_oos_row is None or (
            row_out["样本外尾部平均净收益(元)"],
            row_out["样本外期望净收益(元)"],
        ) > (
            best_oos_row["样本外尾部平均净收益(元)"],
            best_oos_row["样本外期望净收益(元)"],
        ):
            best_oos_row = row_out

    frontier_df = pd.DataFrame(frontier_rows)
    # 将静态日前基线 da_static 的日前申报轨迹也纳入 hourly_plan_df（保证所有 frontier 方案均可导出曲线）
    e_base_arr = np.empty(t_len, dtype=float)
    e_cb = e_init
    for t in range(t_len):
        e_cb = e_cb + b.charge_efficiency * c_da_base[t] - d_da_base[t] / b.discharge_efficiency
        e_base_arr[t] = e_cb
    q_da_base = d_da_base - c_da_base
    hourly_dfs.append(
        pd.DataFrame(
            {
                "方案键": "da_static",
                "风险厌恶权重w": np.nan,
                "时段t": np.arange(t_len, dtype=int),
                "日前价P_DA(元/kWh)": p_da_arr,
                "日前充电申报(kWh)": c_da_base,
                "日前放电申报(kWh)": d_da_base,
                "日前净放电申报(kWh)": q_da_base,
                "日前计划内部电量(kWh)": e_base_arr,
                "日前计划充电功率(kW)": c_da_base / sp.dt_hours,
                "日前计划放电功率(kW)": d_da_base / sp.dt_hours,
                "日前计划SOC(%)": 100.0 * e_base_arr / cap,
            }
        )
    )

    hourly_plan_df = pd.concat(hourly_dfs, ignore_index=True)
    scenario_detail_df = pd.DataFrame(scen_detail_rows)
    oos_samples_df = pd.DataFrame(oos_detail_rows)

    cvar_rows_only = frontier_df.loc[frontier_df["风险厌恶权重w"].notna()]
    w0_row = cvar_rows_only.loc[cvar_rows_only["风险厌恶权重w"] == min(w_list)].iloc[0]
    w1_row = cvar_rows_only.loc[cvar_rows_only["风险厌恶权重w"] == max(w_list)].iloc[0]
    assert best_oos_row is not None

    summary: dict[str, Any] = {
        "n_scenarios_train": int(cp.n_scenarios),
        "n_scenarios_oos": int(cp.n_oos),
        "tail_alpha": float(cp.tail_alpha),
        "tail_count_k_train": int(cp.tail_count_k),
        "tail_count_k_oos": int(max(1, int(np.ceil(cp.tail_alpha * cp.n_oos - 1e-12)))),
        "is_exact_integer_k_train": bool(cp.is_exact_integer_k),
        "w_grid": w_list,
        "max_ru_vs_discrete_diff_yuan": float(cvar_rows_only["RU与离散k均值最大差(元)"].max()),
        "max_simultaneous_charge_discharge_kwh": float(frontier_df["充放同时重叠最大值(kWh)"].max()),
        "da_static_rigid_da_profit_yuan": q_zero_dev_profit,
        "da_static_oos_mean_profit_yuan": float(frontier_df.loc[frontier_df["方案键"] == "da_static", "样本外期望净收益(元)"].iloc[0]),
        "da_static_oos_tail_mean_profit_yuan": float(frontier_df.loc[frontier_df["方案键"] == "da_static", "样本外尾部平均净收益(元)"].iloc[0]),
        "cvar_min_w_oos_mean_profit_yuan": float(w0_row["样本外期望净收益(元)"]),
        "cvar_min_w_oos_tail_mean_profit_yuan": float(w0_row["样本外尾部平均净收益(元)"]),
        "cvar_max_w_oos_mean_profit_yuan": float(w1_row["样本外期望净收益(元)"]),
        "cvar_max_w_oos_tail_mean_profit_yuan": float(w1_row["样本外尾部平均净收益(元)"]),
        "best_oos_tail_plan_key": str(best_oos_row["方案键"]),
        "best_oos_tail_plan_w": float(best_oos_row["风险厌恶权重w"]) if pd.notna(best_oos_row["风险厌恶权重w"]) else None,
        "best_oos_tail_mean_profit_yuan": float(best_oos_row["样本外尾部平均净收益(元)"]),
        "best_oos_mean_profit_yuan": float(best_oos_row["样本外期望净收益(元)"]),
        "best_oos_tail_gain_vs_da_static_yuan": float(
            best_oos_row["样本外尾部平均净收益(元)"]
            - frontier_df.loc[frontier_df["方案键"] == "da_static", "样本外尾部平均净收益(元)"].iloc[0]
        ),
        "best_oos_mean_gain_vs_da_static_yuan": float(
            best_oos_row["样本外期望净收益(元)"]
            - frontier_df.loc[frontier_df["方案键"] == "da_static", "样本外期望净收益(元)"].iloc[0]
        ),
        "price_source_note": note,
    }

    assumptions = [
        "价格数据声明：日前与实时价格默认由 make_demo_spot_prices 生成，属于合成演示数据，非任何电力交易中心真实出清价格。",
        "已知信息结构：投标时刻日前价 P_DA 已知且固定，不确定性仅来自实时价偏差 ε = P_RT − P_DA（AR(1)+午间深跌+晚高峰尖峰）；第一阶段日前申报在所有场景共享（严格非预期性）。",
        "结算口径：双结算（日前全电量+实时偏差）与对称免考带宽偏差考核完全复用 spot_mpc._settle_one_strategy；免考带宽绝对值项利用 0-1 充放互斥下 |q_DA| = d_DA + c_DA 严格线性化。",
        "CVaR 参数口径：tail_alpha 为尾部概率比例（如 0.10 = 最差 10% 场景，等价置信度 90% 的 CVaR）；后处理所有样本内/外指标均由决策变量重算结算，不读取松弛变量。",
        f"离散尾部平均口径：样本内/外尾部平均净收益均取升序最差 ceil(tail_alpha×N) 个场景均值（当前样本内 k={cp.tail_count_k}）；当 N×tail_alpha 非整数时，RU 连续插值最优值与离散 ceil 均值存在经典细微口径差（表中 RU 对账列如实列出差值）。",
        f"样本外响应规则一致性：所有方案（含 da_static 基线）在样本外均按已知实时价以 _solve_spot_lp 做实时最优调整响应，期末内部电量下限 e_end_floor={'e_init（不掏空初始库存）' if cp.enforce_end_soc_floor_e_init else 'e_min'}；另单独列出刚性执行日前计划（零偏差）净收益作为参照。",
        "模型边界：采用固定充放电效率、不计电池退化成本与容量衰减、无网络约束的单节点价格接受者模型；样本内优化与样本外回测分离（种子流独立），有效前沿形状与最优 w 以实际运行结果为准，不预设单调结论。",
    ]

    return CVarBiddingResult(
        summary=summary,
        frontier_df=frontier_df,
        hourly_plan_df=hourly_plan_df,
        scenario_detail_df=scenario_detail_df,
        oos_samples_df=oos_samples_df,
        assumptions=assumptions,
    )
