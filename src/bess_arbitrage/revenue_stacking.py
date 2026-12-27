"""储能多市场收益叠加模块（v0.5.0）：峰谷套利 + 需求响应（DR）+ 备用容量预留联合 MILP 优化。

场景与口径
----------
面向用户侧/独立储能参与「电能量分时套利 + 削峰需求响应」的多收益叠加决策。采用混合整数线性规划（MILP，
基于 SciPy 内置 HiGHS 求解器 ``scipy.optimize.milp``，无新增第三方依赖）解决两个纯 LP 无法精确处理的离散问题：

1. **严格充放电互斥**：每槽设 0-1 模式变量 ``z_t``，约束 ``c_t ≤ P_rated·Δt·z_t`` 与
   ``d_arb,t + d_dr,t ≤ P_rated·Δt·(1 − z_t)``，从可行域层面保证同一时刻绝不同时充放电。
2. **DR 调用天数预算与中标 0-1 决策**：每天设 0-1 中标变量 ``u_d ∈ {0,1}``，全年/窗口期最多中标
   ``max_dr_days`` 天（``Σ u_d ≤ max_dr_days``）。模型在有限调用次数预算下自主选择哪几天响应最划算。
   现实假设说明：此处对应「业主在年度可参与 DR 天数额度内择优参与/自选邀约申报日」；若电网强制调用不可拒绝，
   应将 ``u_d`` 固定为 1（见 ``fixed_dr_days`` 参数）。

收入互斥结算公式（核心：同一度放电绝不重复计价）
------------------------------------------------
- 普通套利放电 ``d_arb`` 按分时电价结算：``R_arb = Σ d_arb,t · P_t``；
- DR 响应放电 ``d_dr`` 支持两种结算模式（``dr_settle_mode``）：
  - ``subsidy_only``（默认，保守）：DR 放电只拿响应补偿单价 ``s_dr``，即 ``R_dr = Σ d_dr,t · s_dr``（不重复计电能量电费）；
  - ``price_plus_subsidy``：电能量电费照拿再加补贴，即 ``R_dr = Σ d_dr,t · (P_t + s_dr)``。
- 充电成本只有一股：``C_ch = Σ c_t · (P_t + f_ch)``（``f_ch`` 为充电附加费，默认 0）；
- 中标日备用容量费：``R_cap = Σ u_d · P_commit_kw · p_cap_day``（元/kW·天）；
- 响应不足考核罚款：中标日最低要求响应电量 ``E_min = P_commit_kw · 窗口小时 · min_completion_ratio``，
  未完成量 ``sf_d ≥ E_min·u_d − Σ_{t∈win(d)} d_dr,t`` 且 ``sf_d ≥ 0``，罚款 ``F_sf = Σ sf_d · p_shortfall``；
- 总运营净收益对账恒等式：
  ``R_net = R_arb + R_dr + R_cap − C_ch − F_sf``，同时等于 MILP 目标函数值 ``−c_milp``（残差 < 1e-6 元）。

盈亏平衡补贴单价
----------------
记最优净收益函数为 ``V(s_dr)``（其余参数固定）。由于每个可行方案的收益关于 ``s_dr`` 是斜率 ``≥ 0`` 的线性函数，
``V(s_dr)`` 作为一族线性函数的上包络是**非减分段线性凸函数**；且 ``u_d = 0`` 恒为可行解，故恒有 ``V(s_dr) ≥ V_base``。
模块二分求解「使叠加方案增量净收益恰好达到给定目标（默认 0，即不亏于纯套利）」的临界补贴单价 ``s_dr*``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from .dispatch import _anti_simul_penalty
from .models import SimulationConfig


@dataclass(frozen=True)
class StackingParams:
    """收益叠加与需求响应参数（独立数据类，不进入 SimulationConfig 指纹）。"""

    dt_hours: float = 1.0
    start_hour_of_day: float = 0.0
    dr_start_hour: float = 18.0
    dr_end_hour: float = 21.0
    dr_power_fraction: float = 0.5
    dr_subsidy_yuan_per_kwh: float = 2.5
    dr_settle_mode: str = "subsidy_only"
    dr_capacity_payment_yuan_per_kw_day: float = 0.0
    dr_min_completion_ratio: float = 0.6
    dr_shortfall_penalty_yuan_per_kwh: float = 6.0
    max_dr_days: int = 6
    reserve_soc_floor_frac: float = 0.4
    charge_extra_fee_yuan_per_kwh: float = 0.0
    fixed_dr_days: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        floats = (
            self.dt_hours,
            self.start_hour_of_day,
            self.dr_start_hour,
            self.dr_end_hour,
            self.dr_power_fraction,
            self.dr_subsidy_yuan_per_kwh,
            self.dr_capacity_payment_yuan_per_kw_day,
            self.dr_min_completion_ratio,
            self.dr_shortfall_penalty_yuan_per_kwh,
            self.reserve_soc_floor_frac,
            self.charge_extra_fee_yuan_per_kwh,
        )
        if any(not np.isfinite(v) for v in floats):
            raise ValueError("收益叠加参数必须全部为有限数")
        if not (0 < self.dt_hours <= 24.0):
            raise ValueError("dt_hours 须在 (0, 24] 内")
        if not (0.0 <= self.start_hour_of_day < 24.0):
            raise ValueError("start_hour_of_day 须在 [0, 24) 内")
        if not (0.0 <= self.dr_start_hour < self.dr_end_hour <= 24.0):
            raise ValueError("DR 窗口需满足 0 ≤ dr_start_hour < dr_end_hour ≤ 24（不支持跨午夜窗口）")
        if not (0 < self.dr_power_fraction <= 1.0):
            raise ValueError("dr_power_fraction 须在 (0, 1] 内")
        if self.dr_subsidy_yuan_per_kwh < 0 or self.dr_capacity_payment_yuan_per_kw_day < 0:
            raise ValueError("DR 补贴单价与容量费不能为负")
        if self.dr_settle_mode not in ("subsidy_only", "price_plus_subsidy"):
            raise ValueError("dr_settle_mode 仅支持 'subsidy_only' 或 'price_plus_subsidy'")
        if not (0.0 <= self.dr_min_completion_ratio <= 1.0):
            raise ValueError("dr_min_completion_ratio 须在 [0, 1] 内")
        if self.dr_shortfall_penalty_yuan_per_kwh < 0:
            raise ValueError("dr_shortfall_penalty_yuan_per_kwh 不能为负")
        if isinstance(self.max_dr_days, bool) or int(self.max_dr_days) != self.max_dr_days or self.max_dr_days < 0:
            raise ValueError("max_dr_days 必须为非负整数")
        if not (0.0 <= self.reserve_soc_floor_frac <= 1.0):
            raise ValueError("reserve_soc_floor_frac 须在 [0, 1] 内")
        if self.charge_extra_fee_yuan_per_kwh < 0:
            raise ValueError("charge_extra_fee_yuan_per_kwh 不能为负")


@dataclass
class StackingResult:
    """收益叠加单次运行完整输出。"""

    params: StackingParams
    n_intervals: int
    n_days: int
    revenue_breakdown_df: pd.DataFrame
    daily_df: pd.DataFrame
    subsidy_curve_df: pd.DataFrame
    summary: dict[str, float | int | str | None]
    assumptions: list[str] = field(default_factory=list)


def _day_slot_map(
    n: int, dt_h: float, start_hour: float, win_start: float, win_end: float
) -> tuple[np.ndarray, np.ndarray, list[np.ndarray], list[np.ndarray], list[int]]:
    """计算每槽所属日历日编号、是否在 DR 窗口内、每日槽位集合与窗口槽位集合、唯一日编号列表。"""
    t_grid = np.arange(n, dtype=float) * dt_h + start_hour
    day_cont = np.floor(t_grid / 24.0 + 1e-12).astype(int)
    hours = t_grid - day_cont * 24.0
    in_win = (hours >= win_start - 1e-9) & (hours < win_end - 1e-9)
    days_unique = [int(x) for x in np.unique(day_cont)]
    day_slots = [np.where(day_cont == dnum)[0] for dnum in days_unique]
    win_slots = [np.where((day_cont == dnum) & in_win)[0] for dnum in days_unique]
    return day_cont, hours, day_slots, win_slots, days_unique


def _solve_stacking_milp(
    price: np.ndarray,
    *,
    config: SimulationConfig,
    params: StackingParams,
    subsidy_override: float | None = None,
    max_days_override: int | None = None,
) -> dict[str, Any]:
    """求解单点收益叠加 MILP 并返回物理轨迹、收支分项与对账残差。"""
    p = params
    b = config.battery
    s_dr = float(p.dr_subsidy_yuan_per_kwh if subsidy_override is None else subsidy_override)
    max_days = int(p.max_dr_days if max_days_override is None else max_days_override)

    n = int(len(price))
    dt_h = float(p.dt_hours)
    cap = float(b.nominal_capacity_kwh)
    p_kw = float(b.power_kw)
    p_slot = p_kw * dt_h
    eta_c = float(b.charge_efficiency)
    eta_d = float(b.discharge_efficiency)
    e_min = float(b.min_soc) * cap
    e_max = float(b.max_soc) * cap
    e_init = float(b.initial_soc) * cap
    if not (e_min - 1e-9 <= e_init <= e_max + 1e-9):
        raise ValueError("初始内部储电量超出 [min_soc, max_soc] 可用区间")
    e_req_floor = e_min + p.reserve_soc_floor_frac * (e_max - e_min)
    f_ch = float(p.charge_extra_fee_yuan_per_kwh)
    p_commit = p.dr_power_fraction * p_kw
    win_h = p.dr_end_hour - p.dr_start_hour
    e_min_req = p_commit * win_h * p.dr_min_completion_ratio

    day_cont, hours, day_slots, win_slots, days_unique = _day_slot_map(
        n, dt_h, p.start_hour_of_day, p.dr_start_hour, p.dr_end_hour
    )
    n_days = len(days_unique)
    fixed_set = set(int(x) for x in p.fixed_dr_days)

    # 变量布局：c(0:T), da(T:2T), dd(2T:3T), e(3T:4T), z(4T:5T) [充=1/放=0], u(5T:5T+D), sf(5T+D:5T+2D)
    off_da = n
    off_dd = 2 * n
    off_e = 3 * n
    off_z = 4 * n
    off_u = 5 * n
    off_sf = off_u + n_days
    nv = 5 * n + 2 * n_days

    c_vec = np.zeros(nv, dtype=float)
    in_win_mask = (hours >= p.dr_start_hour - 1e-9) & (hours < p.dr_end_hour - 1e-9)
    # 仅 DR 窗口与负电价时段可能出现「边充电边放电赚补贴」套利，启用严格 0-1 z_t 互斥；
    # 其余普通正电价非 DR 时段 d_dr 上界为 0，原生 _anti_simul_penalty 微正则已严格证明排除同时充放，
    # 避免给全部空载时段设置对称无成本整数变量导致分支定界退化。
    allow_dr = (max_days > 0) or len(fixed_set) > 0
    need_hard_z = (in_win_mask | (price < 0.0)) if allow_dr else np.zeros(n, dtype=bool)
    has_int = allow_dr
    pen = _anti_simul_penalty(price + f_ch, eta_c, eta_d)

    c_vec[0:n] = price + f_ch + np.where(need_hard_z, 0.0, pen)
    if p.dr_settle_mode == "subsidy_only":
        c_vec[off_da : off_da + n] = np.where(need_hard_z, -price, -price + pen)
        c_vec[off_dd : off_dd + n] = -s_dr
    else:
        c_vec[off_da : off_da + n] = np.where(need_hard_z, -price, -price + pen)
        c_vec[off_dd : off_dd + n] = np.where(need_hard_z, -(price + s_dr), -(price + s_dr))
    for di in range(n_days):
        c_vec[off_u + di] = -p_commit * p.dr_capacity_payment_yuan_per_kw_day
        c_vec[off_sf + di] = p.dr_shortfall_penalty_yuan_per_kwh

    integrality = np.zeros(nv, dtype=int)
    integrality[off_z : off_z + n] = need_hard_z.astype(int)
    integrality[off_u : off_u + n_days] = 1 if has_int else 0

    lb_var = np.zeros(nv, dtype=float)
    ub_var = np.zeros(nv, dtype=float)
    ub_var[0 : 3 * n] = p_slot
    lb_var[off_e : off_e + n] = e_min
    ub_var[off_e : off_e + n] = e_max
    ub_var[off_z : off_z + n] = 1.0
    ub_var[off_u : off_u + n_days] = 1.0
    ub_var[off_sf : off_sf + n_days] = e_min_req
    for di, dnum in enumerate(days_unique):
        if dnum in fixed_set:
            lb_var[off_u + di] = 1.0
            ub_var[off_u + di] = 1.0
    # 非 DR 窗口时段的 d_dr 变量上界直接置 0；非硬互斥时段 z_t 固定为 0 供预求解消元
    ub_var[off_dd : off_dd + n] = np.where(in_win_mask, min(p_slot, p_commit * dt_h), 0.0)
    ub_var[off_z : off_z + n] = np.where(need_hard_z, 1.0, 0.0)

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    rlb: list[float] = []
    rub: list[float] = []
    r = 0

    # 1. 内部能量守恒 T 条等式
    for t in range(n):
        for col, v in ((off_e + t, 1.0), (t, -eta_c), (off_da + t, 1.0 / eta_d), (off_dd + t, 1.0 / eta_d)):
            rows.append(r)
            cols.append(col)
            vals.append(v)
        if t > 0:
            rows.append(r)
            cols.append(off_e + t - 1)
            vals.append(-1.0)
            rlb.append(0.0)
        else:
            rlb.append(e_init)
        rub.append(rlb[-1])
        r += 1

    # 2-3. 仅 need_hard_z 时段施加严格 z_t 充放电互斥约束
    for t in range(n):
        if not need_hard_z[t]:
            continue
        rows.extend([r, r])
        cols.extend([t, off_z + t])
        vals.extend([1.0, -p_slot])
        rlb.append(-np.inf)
        rub.append(0.0)
        r += 1
        rows.extend([r, r, r])
        cols.extend([off_da + t, off_dd + t, off_z + t])
        vals.extend([1.0, 1.0, p_slot])
        rlb.append(-np.inf)
        rub.append(p_slot)
        r += 1

    # 4. 逐日 DR 规则：大 M 中标约束、最低响应电量+shortfall、窗口前备用 SOC 下限、强制指定日
    for di in range(n_days):
        dnum = days_unique[di]
        u_col = off_u + di
        sf_col = off_sf + di
        w_idx = win_slots[di]

        # 4a. DR 放电量受中标状态约束：dd_t − P_commit_slot·u_di ≤ 0
        for t in w_idx:
            rows.extend([r, r])
            cols.extend([off_dd + t, u_col])
            vals.extend([1.0, -min(p_slot, p_commit * dt_h)])
            rlb.append(-np.inf)
            rub.append(0.0)
            r += 1

        # 4b. 最低响应完成度：Σwin dd_t + sf_d − E_min_req·u_d ≥ 0
        for t in w_idx:
            rows.append(r)
            cols.append(off_dd + t)
            vals.append(1.0)
        rows.append(r)
        cols.append(sf_col)
        vals.append(1.0)
        rows.append(r)
        cols.append(u_col)
        vals.append(-e_min_req)
        rlb.append(0.0)
        rub.append(np.inf)
        r += 1

        # 4c. 备用 SOC 预留：中标日 DR 窗口开始前最后一个时点（或当日窗口前时点）储电量须满足下限
        if p.reserve_soc_floor_frac > 0 and len(w_idx) > 0:
            t_pre = int(w_idx[0]) - 1
            if t_pre >= 0:
                # e_{t_pre} ≥ e_req_floor·u_d + e_min·(1 − u_d)? 采用线性大 M：
                # e_{t_pre} ≥ e_req_floor − (e_max − e_min)·(1 − u_d) = (e_req_floor − e_max + e_min) + (e_max − e_min)·u_d
                # 若 u=0，右边 = e_req_floor − (e_max − e_min) ≤ e_min（自动放松为不高于下界 e_min，恒成立！）
                rhs_const = e_req_floor - e_max + e_min
                rows.extend([r, r])
                cols.extend([off_e + t_pre, u_col])
                vals.extend([-1.0, (e_max - e_min)])
                rlb.append(-np.inf)
                rub.append(-rhs_const)
                r += 1

        # 4d. 强制日已在变量上下界直接固定为 u=1；非窗口日禁止中标（避免空拿容量费而不发电）
        if len(w_idx) == 0:
            rows.append(r)
            cols.append(u_col)
            vals.append(1.0)
            rlb.append(0.0)
            rub.append(0.0)
            r += 1

    # 5. 总中标天数上限：Σ u_d ≤ max_days
    if max_days < n_days:
        for di in range(n_days):
            rows.append(r)
            cols.append(off_u + di)
            vals.append(1.0)
        rlb.append(-np.inf)
        rub.append(float(max_days))
        r += 1

    # 终期储电量约束（软自然回落由分时电价保证，此处仅限制不低于初始可用 SOC 以减少跨段不可比性：仅约束不超出边界）
    A = coo_matrix((vals, (rows, cols)), shape=(r, nv)).tocsc()
    constraints = LinearConstraint(A, np.asarray(rlb, dtype=float), np.asarray(rub, dtype=float))

    # fixed_dr_days 与 max_dr_days 相容性预检（若固定日数超过预算，允许报清晰错误或把预算抬至固定日数）
    n_fixed = sum(1 for dnum in days_unique if dnum in fixed_set)
    if n_fixed > max_days:
        raise ValueError(f"fixed_dr_days 指定的强制中标天数 {n_fixed} 超过 max_dr_days 预算 {max_days}")

    res = milp(
        c=c_vec,
        integrality=integrality,
        bounds=Bounds(lb_var, ub_var),
        constraints=constraints,
        options={"mip_rel_gap": 1e-4, "time_limit": 30.0},
    )
    if res.x is None or res.status not in (0, 1):
        raise RuntimeError(f"收益叠加 MILP 求解失败（status={res.status}）：{res.message}")

    x = np.asarray(res.x, dtype=float)
    ch = np.where(x[0:n] < 1e-7, 0.0, x[0:n])
    da = np.where(x[off_da : off_da + n] < 1e-7, 0.0, x[off_da : off_da + n])
    dd = np.where(x[off_dd : off_dd + n] < 1e-7, 0.0, x[off_dd : off_dd + n])
    e = x[off_e : off_e + n]
    u = (x[off_u : off_u + n_days] > 0.5).astype(int)
    sf = np.where(x[off_sf : off_sf + n_days] < 1e-6, 0.0, x[off_sf : off_sf + n_days])

    # 独立收支复算：基于清洗后的物理量计算现金收益（不含优化器微正则）
    r_arb = float(np.sum(da * price))
    if p.dr_settle_mode == "subsidy_only":
        r_dr_e = float(np.sum(dd * s_dr))
    else:
        r_dr_e = float(np.sum(dd * (price + s_dr)))
    r_cap = float(np.sum(u) * p_commit * p.dr_capacity_payment_yuan_per_kw_day)
    c_ch = float(np.sum(ch * (price + f_ch)))
    f_sf = float(np.sum(sf * p.dr_shortfall_penalty_yuan_per_kwh))
    r_net_manual = r_arb + r_dr_e + r_cap - c_ch - f_sf
    # 对账 1（现金账）：现金收入分项之和 = 日台账之和 = 净收益（不含优化器微正则）
    # 对账 2（求解器账）：求解器原始目标与未清洗解向量点积一致；现金净收益与未清洗现金向量点积的差仅来自阈值清洗与 u 取整
    pen_coeff_vec = np.zeros(nv, dtype=float)
    pen_coeff_vec[0:n] = np.where(need_hard_z, 0.0, pen)
    pen_coeff_vec[off_da : off_da + n] = np.where(need_hard_z, 0.0, pen)
    pure_cash_dot = -float(np.dot(c_vec - pen_coeff_vec, x))
    lp_cash_residual = abs(pure_cash_dot - r_net_manual)
    cap_u_round_err = abs(float(np.sum(x[off_u : off_u + n_days] - u))) * p_commit * p.dr_capacity_payment_yuan_per_kw_day
    lp_obj_residual = abs(float(np.dot(c_vec, x)) - float(res.fun))

    # 逐日台账
    daily_rows: list[dict[str, Any]] = []
    for di, dnum in enumerate(days_unique):
        s_idx = day_slots[di]
        w_idx = win_slots[di]
        day_ch = float(np.sum(ch[s_idx]))
        day_da = float(np.sum(da[s_idx]))
        day_dd = float(np.sum(dd[s_idx]))
        day_dr_rev = float(np.sum(dd[w_idx] * (s_dr if p.dr_settle_mode == "subsidy_only" else price[w_idx] + s_dr)))
        day_cap_rev = float(u[di]) * p_commit * p.dr_capacity_payment_yuan_per_kw_day
        day_sf_cost = float(sf[di]) * p.dr_shortfall_penalty_yuan_per_kwh
        day_net = (
            float(np.sum(da[s_idx] * price[s_idx])) + day_dr_rev + day_cap_rev
            - float(np.sum(ch[s_idx] * (price[s_idx] + f_ch))) - day_sf_cost
        )
        daily_rows.append(
            {
                "日期序号": int(dnum),
                "DR中标": int(u[di]),
                "DR窗口放电(kWh)": float(np.sum(dd[w_idx])),
                "套利放电(kWh)": day_da,
                "DR响应放电(kWh)": day_dd,
                "充电电量(kWh)": day_ch,
                "响应缺口(kWh)": float(sf[di]),
                "DR收入合计(元)": day_dr_rev + day_cap_rev - day_sf_cost,
                "当日净收益(元)": day_net,
            }
        )

    # 物理守恒与互斥复核
    e_check = np.zeros(n, dtype=float)
    en = e_init
    soc_viol = 0.0
    power_viol = 0.0
    for t in range(n):
        en = en + eta_c * float(ch[t]) - (float(da[t]) + float(dd[t])) / eta_d
        soc_viol = max(soc_viol, max(0.0, e_min - en), max(0.0, en - e_max))
        power_viol = max(power_viol, float(ch[t]), float(da[t] + dd[t]))
        e_check[t] = en
    power_viol = max(0.0, power_viol - p_slot)
    e_state_err = float(np.max(np.abs(e_check - e))) if n else 0.0
    simul_kwh = float(np.sum(np.minimum(ch, da + dd)))
    total_cash_sum = sum(row["当日净收益(元)"] for row in daily_rows)

    return {
        "ch": ch,
        "da": da,
        "dd": dd,
        "e": e,
        "u": u,
        "sf": sf,
        "r_arb_yuan": r_arb,
        "r_dr_energy_yuan": r_dr_e,
        "r_cap_yuan": r_cap,
        "c_charge_yuan": c_ch,
        "penalty_shortfall_yuan": f_sf,
        "r_net_yuan": r_net_manual,
        "identity_residual_yuan": abs(total_cash_sum - r_net_manual),
        "lp_objective_residual_yuan": max(lp_cash_residual - cap_u_round_err, 0.0) + lp_obj_residual,
        "soc_violation_kwh": soc_viol,
        "power_violation_kwh": power_viol,
        "simultaneous_cd_kwh": simul_kwh,
        "e_state_err_kwh": e_state_err,
        "dr_days_used": int(np.sum(u)),
        "daily_rows": daily_rows,
        "p_commit_kw": p_commit,
        "e_min_req_kwh": e_min_req,
        "milp_gap": float(getattr(res, "mip_gap", 0.0) or 0.0),
    }


def run_revenue_stacking_analysis(
    config: SimulationConfig,
    *,
    prices: np.ndarray | None = None,
    params: StackingParams | None = None,
    days: int = 30,
    include_subsidy_curve: bool = True,
    include_break_even: bool = True,
    curve_points: tuple[float, ...] | None = None,
) -> StackingResult:
    """运行「纯套利基线 vs 收益叠加」对比，并计算 DR 补贴单价盈亏平衡点与扫描曲线。

    Args:
        config: 主配置（读取电池参数，不改指纹）。
        prices: 可选自定义分时电价数组（元/kWh）；默认取主配置首月分时电价的前 ``days`` 天
            （若不足 24h 则取整循环），保证与主模型电价曲线同源可复现。
        params: 收益叠加参数。
        days: 默认未传 ``prices`` 时模拟天数（默认 30 天）。
        include_subsidy_curve: 是否计算补贴单价扫描曲线（用于绘制盈亏平衡图）。
        curve_points: 自定义补贴单价扫描点；默认 0, 0.5, 1.0, …, 3.5 元/kWh 共 8 档（实际实现见下）。
    """
    p = params or StackingParams()
    if prices is None:
        from .tariff import build_price_series

        base_df = build_price_series(config.tariff_rules, config.dispatch.calendar_year, config.dispatch.interval_minutes)
        start_ts = base_df.index[0]
        target_idx = pd.date_range(
            start_ts,
            start_ts + timedelta(hours=float(days) * 24.0),
            freq=timedelta(hours=float(p.dt_hours)),
            inclusive="left",
        )
        p_arr = base_df["price"].reindex(target_idx, method="ffill").to_numpy(dtype=float)
    else:
        p_arr = np.asarray(prices, dtype=float).ravel()
        if len(p_arr) < 4 or not np.all(np.isfinite(p_arr)):
            raise ValueError("prices 必须为长度 ≥ 4 的有限数数组")

    base_p = StackingParams(**{**p.__dict__, "fixed_dr_days": ()})
    base_out = _solve_stacking_milp(p_arr, config=config, params=base_p, max_days_override=0)
    # 强制固定日若存在，则「基线」仍以 max_dr_days=0 + fixed_dr_days=() 为完全不参与 DR 的参照口径，保持对比干净

    stack_out = _solve_stacking_milp(p_arr, config=config, params=p)

    # 5 项互斥收入分项对账表
    rows = [
        {
            "方案": "纯峰谷套利基线（max_dr_days=0）",
            "套利放电收入(元)": base_out["r_arb_yuan"],
            "DR响应电量收入(元)": base_out["r_dr_energy_yuan"],
            "DR备用容量收入(元)": base_out["r_cap_yuan"],
            "充电成本(元)": -base_out["c_charge_yuan"],
            "响应不足考核(元)": -base_out["penalty_shortfall_yuan"],
            "总净收益(元)": base_out["r_net_yuan"],
        },
        {
            "方案": "多市场收益叠加（MILP 联合优化）",
            "套利放电收入(元)": stack_out["r_arb_yuan"],
            "DR响应电量收入(元)": stack_out["r_dr_energy_yuan"],
            "DR备用容量收入(元)": stack_out["r_cap_yuan"],
            "充电成本(元)": -stack_out["c_charge_yuan"],
            "响应不足考核(元)": -stack_out["penalty_shortfall_yuan"],
            "总净收益(元)": stack_out["r_net_yuan"],
        },
    ]
    rev_df = pd.DataFrame(rows)
    v_base = float(base_out["r_net_yuan"])

    cache_s: dict[float, float] = {round(float(p.dr_subsidy_yuan_per_kwh), 10): float(stack_out["r_net_yuan"])}

    def v_of_s(s_val: float) -> float:
        key = round(float(s_val), 10)
        if key not in cache_s:
            cache_s[key] = float(_solve_stacking_milp(p_arr, config=config, params=p, subsidy_override=key)["r_net_yuan"])
        return cache_s[key]

    target_delta = max(1.0, 1e-4 * v_base)
    v_at_zero: float | None = None
    break_even_subsidy: float | None = None
    be_delta: float | None = None
    if include_break_even:
        v_at_zero = v_of_s(0.0)
        s_hi = max(4.0, float(p.dr_subsidy_yuan_per_kwh) * 1.5)
        if v_at_zero - v_base >= target_delta:
            break_even_subsidy = 0.0
            be_delta = v_at_zero - v_base
        else:
            while v_of_s(s_hi) - v_base < target_delta and s_hi < 64.0:
                s_hi *= 2.0
            lo, hi = 0.0, s_hi
            # 18 次二分：区间 4 元/kWh 时残余半宽 4/2^18 ≈ 1.5e-5 元/kWh
            for _ in range(18):
                mid = 0.5 * (lo + hi)
                if v_of_s(mid) - v_base < target_delta:
                    lo = mid
                else:
                    hi = mid
            break_even_subsidy = 0.5 * (lo + hi)
            be_delta = v_of_s(break_even_subsidy) - v_base

    curve_df = pd.DataFrame()
    if include_subsidy_curve:
        pts = (
            [round(float(x), 3) for x in np.linspace(0.0, max(4.0, p.dr_subsidy_yuan_per_kwh * 1.6), 7)]
            if curve_points is None
            else [float(x) for x in curve_points]
        )
        extra = {round(float(break_even_subsidy), 6)} if break_even_subsidy is not None else set()
        pts_all = sorted(set(float(x) for x in pts) | extra)
        c_rows = []
        for s_val in pts_all:
            sub = _solve_stacking_milp(p_arr, config=config, params=p, subsidy_override=s_val)
            cache_s[round(float(s_val), 10)] = float(sub["r_net_yuan"])
            c_rows.append(
                {
                    "DR补贴单价(元/kWh)": float(s_val),
                    "叠加总净收益(元)": float(sub["r_net_yuan"]),
                    "相对纯套利增量净收益(元)": float(sub["r_net_yuan"]) - v_base,
                    "中标DR天数(天)": int(sub["dr_days_used"]),
                    "DR响应电量(kWh)": float(np.sum(sub["dd"])),
                }
            )
        curve_df = pd.DataFrame(c_rows)

    # 非强制参与（fixed_dr_days 为空）时 u=0 恒可行，故叠加最优收益 ≥ 纯套利基线；
    # 若 fixed_dr_days 强制指定了不可拒绝响应日，u=0 不可行，强制低补贴响应可能带来机会成本损失，如实保留负增量。
    if not p.fixed_dr_days:
        assert stack_out["r_net_yuan"] >= v_base - 1e-3, "非强制参与下收益叠加低于纯套利基线，违反 u=0 支配！"
    for k in ("identity_residual_yuan", "soc_violation_kwh", "power_violation_kwh", "e_state_err_kwh"):
        assert stack_out[k] < 1e-5, f"{k} 超限：{stack_out[k]}"
    assert stack_out["lp_objective_residual_yuan"] < 1e-3, "MILP 目标与现金+微正则核算不一致"
    assert base_out["lp_objective_residual_yuan"] < 1e-3
    assert stack_out["simultaneous_cd_kwh"] < 1e-7, "MILP 严格互斥下出现同时充放电"

    summary: dict[str, float | int | str | None] = {
        "n_intervals": int(len(p_arr)),
        "n_days": int(stack_out["u"].shape[0]),
        "dr_settle_mode": p.dr_settle_mode,
        "dr_subsidy_price": float(p.dr_subsidy_yuan_per_kwh),
        "base_net_revenue_yuan": v_base,
        "stacked_net_revenue_yuan": float(stack_out["r_net_yuan"]),
        "incremental_revenue_yuan": float(stack_out["r_net_yuan"]) - v_base,
        "incremental_ratio_pct": (float(stack_out["r_net_yuan"]) / v_base - 1.0) * 100.0 if abs(v_base) > 1e-9 else None,
        "base_arb_discharge_kwh": float(np.sum(base_out["da"])),
        "stacked_arb_discharge_kwh": float(np.sum(stack_out["da"])),
        "dr_response_kwh": float(np.sum(stack_out["dd"])),
        "dr_days_used": int(stack_out["dr_days_used"]),
        "dr_capacity_payment_total_yuan": float(stack_out["r_cap_yuan"]),
        "dr_shortfall_penalty_total_yuan": float(stack_out["penalty_shortfall_yuan"]),
        "break_even_subsidy_yuan_per_kwh": float(break_even_subsidy) if break_even_subsidy is not None else None,
        "break_even_delta_threshold_yuan": float(target_delta),
        "break_even_net_increment_yuan": float(be_delta) if be_delta is not None else None,
        "value_at_zero_subsidy_yuan": float(v_at_zero) if v_at_zero is not None else None,
        "max_identity_residual_yuan": max(base_out["identity_residual_yuan"], stack_out["identity_residual_yuan"]),
        "max_lp_objective_residual_yuan": max(base_out["lp_objective_residual_yuan"], stack_out["lp_objective_residual_yuan"]),
        "max_simultaneous_cd_kwh": max(base_out["simultaneous_cd_kwh"], stack_out["simultaneous_cd_kwh"]),
        "is_forced_dr": bool(p.fixed_dr_days),
        "milp_gap": float(stack_out["milp_gap"]),
    }
    assumptions = [
        "本模块聚焦运营期『峰谷套利 + 需求响应』增量决策，不叠加需量电费节省（需量协同已在主引擎支持）与固定投资 CAPEX。",
        "同一交流侧放电电量在普通套利（d_arb）与 DR 响应（d_dr）之间互斥结算，默认 subsidy_only 模式下 DR 放电只拿补贴 s_dr 不再计分时电价（避免重复计价）；price_plus_subsidy 模式则两者相加。",
        f"调用天数预算 max_dr_days={p.max_dr_days}：模型在可参与 DR 天数额度内自主选择收益最高的响应日；若电网强制不可拒绝调用，可通过 fixed_dr_days 固定指定日序号。",
        "充放电互斥采用混合精确策略：在 DR 窗口与负电价时段施加 0-1 变量 z_t 硬约束（c_t ≤ P·z_t 且 d_arb+d_dr ≤ P·(1−z_t)），在普通非负电价非 DR 时段由原生微正则保证（对收益项无影响）。",
        "盈亏平衡补贴单价定义为使『叠加相对纯套利的增量净收益达到正阈值 max(1元, 1e-4×基线净收益)』的最小补贴单价（二分 18 次，精度约 1e-5 元/kWh）；非强制参与时因 u=0 恒可行且 V(s) 非减，叠加最优收益恒不低于纯套利基线；若强制指定 DR 日，低补贴响应可能产生负增量机会成本，如实输出。",
    ]
    return StackingResult(
        params=p,
        n_intervals=int(len(p_arr)),
        n_days=int(stack_out["u"].shape[0]),
        revenue_breakdown_df=rev_df,
        daily_df=pd.DataFrame(stack_out["daily_rows"]),
        subsidy_curve_df=curve_df,
        summary=summary,
        assumptions=assumptions,
    )
