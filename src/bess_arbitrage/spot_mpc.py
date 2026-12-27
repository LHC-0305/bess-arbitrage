"""现货市场日前-实时双结算与滚动时域（MPC）储能交易优化模块（v0.5.0）。

面向独立储能电站（表前/电网侧，充电电量付现货价、放电电量收现货价）的现货交易场景，
不依赖企业负荷曲线，也不修改主模型 ``SimulationConfig`` 字段与配置指纹。

核心机制
--------
1. 价格序列：日前出清价 ``P_DA`` 与实时出清价 ``P_RT``；可选中长期差价合约（CfD）头寸 ``E_LT`` 与价格 ``P_LT``。
2. 双结算恒等式（电力现货差价合约结算的标准代数形式）：
   - 日前全电量净收入 ``R_DA = Σ (d_DA·P_DA − c_DA·P_DA)``；
   - 实时偏差电量结算 ``R_dev = Σ [(d_real − d_DA)·P_RT − (c_real − c_DA)·(P_RT + f)]``；
     （注：为保持充电附加费只按实际充电电量收取一次，日前侧充电成本也写成 ``c_DA·(P_DA+f)``，
       其等价展开后 ``f`` 项精确抵消，见下式。）
   - 中长期差价合约结算 ``R_LT = Σ E_LT·(P_LT − P_DA)``；
   - 三项合计恒等于 ``Σ [d_real·P_RT − c_real·(P_RT + f)] + Σ E_LT·P_LT + Σ (q_DA − E_LT)·(P_DA − P_RT)``，
     其中 ``q_DA = d_DA − c_DA``，``f`` 为充电度电附加费用（元/kWh）。模块同时计算两侧并记录残差，
     强制残差 ``< 1e-6`` 元。
3. 三类执行策略在同一价格实现与同一考核规则下对比：
   - ``da_static``：按日前价 LP 最优计划刚性执行（偏差恒为 0）；
   - ``mpc``：每 ``reopt_steps`` 个时段以实测 SOC 与未来窗口预测价（前 ``known_rt_steps`` 步用实时价、其后用日前价）
     重解 MILP（充放电 0-1 二进制状态硬互斥），只执行前 ``reopt_steps`` 步；支持终端 SOC 机会价值防短视、
     L1 绝对值线性化偏差考核规避、跨窗口一致的日历日放电预算；
   - ``perfect``：全窗口已知实时价 ``P_RT`` 的全局 MILP（覆盖所有非同时充放的物理可行轨迹与同一考核规则，
     其目标与最终净结算收益在常数意义下精确相反；静态日前执行轨迹与 MPC 实际执行轨迹均落在其可行域内，
     故对任意非负考核费率恒有 ``perfect_net ≥ max(mpc_net, da_static_net)``）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix, vstack

from .dispatch import _anti_simul_penalty
from .models import SimulationConfig


@dataclass(frozen=True)
class SpotSettlementParams:
    """现货结算、偏差考核与滚动 MPC 参数（独立数据类，不进入主模型配置指纹）。"""

    dt_hours: float = 1.0
    charge_extra_fee_yuan_per_kwh: float = 0.0
    dev_band_ratio: float = 0.10
    dev_penalty_yuan_per_kwh: float = 0.15
    dev_band_abs_kwh: float = 0.0
    daily_discharge_cycle_limit: float | None = None
    horizon_hours: float = 6.0
    reopt_hours: float = 1.0
    known_rt_hours: float = 1.0
    mpc_consider_dev_penalty: bool = True
    mpc_penalty_weight: float = 1.0
    lt_contract_ratio: float = 0.0
    lt_contract_price_yuan_per_kwh: float | None = None

    def __post_init__(self) -> None:
        vals = [
            self.dt_hours,
            self.charge_extra_fee_yuan_per_kwh,
            self.dev_band_ratio,
            self.dev_penalty_yuan_per_kwh,
            self.dev_band_abs_kwh,
            self.horizon_hours,
            self.reopt_hours,
            self.known_rt_hours,
            self.mpc_penalty_weight,
            self.lt_contract_ratio,
        ]
        if any(not np.isfinite(v) for v in vals):
            raise ValueError("现货结算参数必须全部为有限数")
        if not (0 < self.dt_hours <= 24.0):
            raise ValueError("dt_hours 必须在 (0, 24] 内")
        if self.charge_extra_fee_yuan_per_kwh < 0:
            raise ValueError("charge_extra_fee_yuan_per_kwh 不能为负")
        if self.dev_band_ratio < 0 or self.dev_band_abs_kwh < 0 or self.dev_penalty_yuan_per_kwh < 0:
            raise ValueError("偏差免考带宽与考核单价必须为非负数")
        if self.horizon_hours <= 0 or self.reopt_hours <= 0 or self.known_rt_hours < 0:
            raise ValueError("滚动窗口长度与重优化间隔必须为正，超短期实时价已知长度不能为负")
        if self.known_rt_hours > self.horizon_hours + 1e-12:
            raise ValueError("known_rt_hours 不能大于 horizon_hours")
        if self.mpc_penalty_weight < 0:
            raise ValueError("mpc_penalty_weight 不能为负")
        if not (0.0 <= self.lt_contract_ratio <= 1.0):
            raise ValueError("lt_contract_ratio 须在 [0, 1] 内")
        if self.lt_contract_price_yuan_per_kwh is not None and not np.isfinite(self.lt_contract_price_yuan_per_kwh):
            raise ValueError("lt_contract_price_yuan_per_kwh 须为有限数或 None")
        if self.daily_discharge_cycle_limit is not None and (
            not np.isfinite(self.daily_discharge_cycle_limit) or self.daily_discharge_cycle_limit <= 0
        ):
            raise ValueError("daily_discharge_cycle_limit 若给定必须为正有限数")


@dataclass
class SpotTradingResult:
    """现货交易策略对比与对账输出。"""

    params: SpotSettlementParams
    price_source_note: str
    summary: dict[str, float | int | str | None]
    strategy_compare_df: pd.DataFrame
    hourly_df: pd.DataFrame
    da_schedule_df: pd.DataFrame
    assumptions: list[str] = field(default_factory=list)


def make_demo_spot_prices(
    *,
    days: int = 3,
    dt_hours: float = 1.0,
    seed: int = 42,
    volatility: float = 0.35,
    spike_strength: float = 1.0,
) -> tuple[np.ndarray, np.ndarray]:
    """生成可复现的合成演示现货价格序列 ``(P_DA, P_RT)``（元/kWh）。

    重要声明：本函数输出为**合成演示数据**（基于典型光伏午间低谷/负电价与晚高峰尖峰形态叠加确定性随机扰动），
    **不是任何省份电力交易中心的真实出清价格**。调用方传入自定义数组或 CSV 时请自行注明真实来源。

    Args:
        days: 模拟天数，正整数。
        dt_hours: 时段步长（小时），如 1.0 或 0.5。
        seed: 随机种子，同参数完全可复现。
        volatility: 实时价相对日前价的扰动强度（非负）。
        spike_strength: 极端尖峰与午间深跌幅度放大系数（非负）。
    """
    if isinstance(days, bool) or int(days) != days or int(days) < 1:
        raise ValueError("days 必须为正整数")
    if not np.isfinite(dt_hours) or not (0 < dt_hours <= 24.0) or not np.isfinite(volatility) or volatility < 0:
        raise ValueError("dt_hours 须在 (0, 24] 且 volatility 为非负有限数")
    if not np.isfinite(spike_strength) or spike_strength < 0:
        raise ValueError("spike_strength 必须为非负有限数")

    steps_per_day = int(round(24.0 / dt_hours))
    n = int(days) * steps_per_day
    rng = np.random.default_rng(int(seed))
    hours = (np.arange(n, dtype=float) % steps_per_day) * (24.0 / steps_per_day)

    # 典型现货形态：早峰(7-9)、午间光伏低谷(11-15，含负电价)、晚高峰(18-21)
    morning_peak = 0.32 * np.exp(-((hours - 8.0) ** 2) / (2 * 1.1**2))
    solar_dip = -0.28 * np.exp(-((hours - 12.5) ** 2) / (2 * 2.1**2))
    evening_peak = 0.58 * np.exp(-((hours - 19.5) ** 2) / (2 * 1.5**2))
    base = 0.36 + morning_peak + solar_dip + evening_peak
    day_level = rng.normal(0.0, 0.035, size=int(days))
    da = base + np.repeat(day_level, steps_per_day)

    # 实时价：AR(1) 自相关噪声 + 午间深跌叠加 + 随机晚高峰稀缺尖峰
    innov = rng.normal(0.0, 1.0, size=n)
    ar_noise = np.zeros(n, dtype=float)
    for t in range(1, n):
        ar_noise[t] = 0.55 * ar_noise[t - 1] + innov[t]
    ar_noise *= volatility * 0.28
    noon_mask = (hours >= 11.0) & (hours <= 15.0)
    extra_noon = rng.normal(-0.10, 0.12, size=n) * noon_mask * spike_strength * max(volatility / 0.35, 0.2)
    peak_mask = (hours >= 18.0) & (hours <= 21.0)
    spike_mask = (rng.random(n) < 0.16) & peak_mask
    spikes = spike_mask * rng.uniform(0.25, 0.85, size=n) * spike_strength * max(volatility / 0.35, 0.2)
    rt = da + ar_noise + extra_noon + spikes
    return np.round(da, 6), np.round(rt, 6)


def _solve_spot_lp(
    price_c: np.ndarray,
    price_d: np.ndarray,
    *,
    dt_hours: float,
    p_kw: float,
    eta_c: float,
    eta_d: float,
    e_min: float,
    e_max: float,
    e_init: float,
    end_soc_target: float | None,
    end_soc_floor: float | None,
    terminal_value_per_kwh_internal: float,
    day_groups: list[np.ndarray] | None = None,
    day_budgets: list[float] | None = None,
    da_q_ref: np.ndarray | None = None,
    band_ref: np.ndarray | None = None,
    dev_penalty_obj: float = 0.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """求解单窗口充放电稀疏 MILP（充放电 0-1 硬互斥；价格单位：元/kWh，电量单位：kWh）。

    ``e`` 为电池内部储电量（直流侧），能量守恒 ``e[t] = e[t-1] + η_c·c[t] − d[t]/η_d``；
    ``c``、``d`` 为交流侧充放电电量，功率约束 ``0 ≤ c, d ≤ P_rated·Δt``。
    - ``end_soc_target`` 非空时施加等式 ``e[T−1] = end_soc_target``（日前闭合计划）；
    - ``end_soc_floor`` 非空且未设等式时施加不等式 ``e[T−1] ≥ end_soc_floor``；
    - 否则采用窗口末端储电量机会价值 ``λ_term``（目标函数中 ``−λ_term·e[T−1]``）；
    - ``day_groups`` 与 ``day_budgets`` 按真实日历日给出组内槽位下标与该组剩余可放电量上限（跨午夜严格对齐）；
    - 当 ``dev_penalty_obj > 0`` 且给出 ``da_q_ref``、``band_ref`` 时，用辅助变量 ``h_t`` 与两条不等式
      ``h_t ≥ δ_t − band_t``、``h_t ≥ −δ_t − band_t``、``h_t ≥ 0`` 对考核费 ``c_pen·max(0, |δ_t| − band_t)``
      做**精确凸分段线性化**（目标含正权重 ``+c_pen·h_t``，最优解处 ``h_t`` 自动取到下确界，无任何近似）。

    返回 ``(c, d, e)`` 三个长度为 T 的数组。
    """
    T = int(len(price_c))
    if T == 0 or len(price_d) != T:
        raise ValueError("LP 价格序列长度须一致且非空")
    pen = _anti_simul_penalty(np.concatenate([price_c, price_d]), eta_c, eta_d)
    use_pen = dev_penalty_obj > 0 and da_q_ref is not None and band_ref is not None
    n_h = T if use_pen else 0
    n_u = T
    n_var = 3 * T + n_h + n_u

    c = np.arange(0, T)
    d = np.arange(T, 2 * T)
    e = np.arange(2 * T, 3 * T)
    u = np.arange(3 * T + n_h, 3 * T + n_h + n_u)

    obj = np.zeros(n_var, dtype=float)
    obj[c] = price_c + pen
    obj[d] = -(price_d - pen)
    if end_soc_target is None and terminal_value_per_kwh_internal != 0.0:
        obj[e[T - 1]] -= float(terminal_value_per_kwh_internal)
    if use_pen:
        h_idx = np.arange(3 * T, 3 * T + n_h)
        obj[h_idx] = float(dev_penalty_obj)

    p_slot = float(p_kw) * float(dt_hours)

    # 等式约束：直流侧内部电量状态推进 e[t] = e[t-1] + η_c·c[t] − d[t]/η_d（及可选末端闭合）
    eq_rows: list[int] = []
    eq_cols: list[int] = []
    eq_vals: list[float] = []
    b_eq: list[float] = []
    r = 0
    for t in range(T):
        eq_rows.append(r)
        eq_cols.append(e[t])
        eq_vals.append(1.0)
        eq_rows.append(r)
        eq_cols.append(c[t])
        eq_vals.append(-eta_c)
        eq_rows.append(r)
        eq_cols.append(d[t])
        eq_vals.append(1.0 / eta_d)
        if t > 0:
            eq_rows.append(r)
            eq_cols.append(e[t - 1])
            eq_vals.append(-1.0)
            b_eq.append(0.0)
        else:
            b_eq.append(float(e_init))
        r += 1
    if end_soc_target is not None:
        eq_rows.append(r)
        eq_cols.append(e[T - 1])
        eq_vals.append(1.0)
        b_eq.append(float(end_soc_target))
        r += 1
    A_eq = coo_matrix((eq_vals, (eq_rows, eq_cols)), shape=(r, n_var)).tocsr()

    # 不等式约束：末端下限、凸分段考核 h_t、日历日放电预算、充放电 0-1 硬互斥
    ub_rows: list[int] = []
    ub_cols: list[int] = []
    ub_vals: list[float] = []
    b_ub: list[float] = []
    rr = 0
    if end_soc_target is None and end_soc_floor is not None:
        ub_rows.append(rr)
        ub_cols.append(e[T - 1])
        ub_vals.append(-1.0)
        b_ub.append(-float(end_soc_floor))
        rr += 1
    if use_pen:
        h_idx = np.arange(3 * T, 3 * T + n_h)
        for t in range(T):
            # h_t ≥ (d_t - c_t) - q_da - band  ⟺  (d_t - c_t) - h_t ≤ q_da + band
            ub_rows.extend([rr, rr, rr])
            ub_cols.extend([d[t], c[t], h_idx[t]])
            ub_vals.extend([1.0, -1.0, -1.0])
            b_ub.append(float(da_q_ref[t] + band_ref[t]))
            rr += 1
            # h_t ≥ -(d_t - c_t) + q_da - band  ⟺  -(d_t - c_t) - h_t ≤ band - q_da
            ub_rows.extend([rr, rr, rr])
            ub_cols.extend([d[t], c[t], h_idx[t]])
            ub_vals.extend([-1.0, 1.0, -1.0])
            b_ub.append(float(band_ref[t] - da_q_ref[t]))
            rr += 1
    if day_groups is not None and day_budgets is not None:
        for grp, bud in zip(day_groups, day_budgets, strict=True):
            if len(grp) == 0 or bud >= 1e15:
                continue
            for idx in grp:
                ub_rows.append(rr)
                ub_cols.append(d[int(idx)])
                ub_vals.append(1.0)
            b_ub.append(max(0.0, float(bud)))
            rr += 1
    for t in range(T):
        # c_t ≤ P_slot·u_t  ⟺  c_t − P_slot·u_t ≤ 0（u_t=0 时强制 c_t=0）
        ub_rows.extend([rr, rr])
        ub_cols.extend([c[t], u[t]])
        ub_vals.extend([1.0, -p_slot])
        b_ub.append(0.0)
        rr += 1
        # d_t ≤ P_slot·(1 − u_t)  ⟺  d_t + P_slot·u_t ≤ P_slot（u_t=1 时强制 d_t=0）
        ub_rows.extend([rr, rr])
        ub_cols.extend([d[t], u[t]])
        ub_vals.extend([1.0, p_slot])
        b_ub.append(p_slot)
        rr += 1
    A_ub = coo_matrix((ub_vals, (ub_rows, ub_cols)), shape=(rr, n_var)).tocsr()

    A_all = vstack([A_eq, A_ub], format="csr")
    eq_n = A_eq.shape[0]
    lb_con = np.concatenate([np.asarray(b_eq, dtype=float), np.full(A_ub.shape[0], -np.inf)])
    ub_con = np.concatenate([np.asarray(b_eq, dtype=float), np.asarray(b_ub, dtype=float)])
    assert lb_con.shape[0] == ub_con.shape[0] == A_all.shape[0] == eq_n + A_ub.shape[0]

    lb_var = np.concatenate([np.zeros(2 * T), np.full(T, float(e_min)), np.zeros(n_h), np.zeros(n_u)])
    ub_var = np.concatenate([np.full(2 * T, p_slot), np.full(T, float(e_max)), np.full(n_h, np.inf), np.ones(n_u)])
    integrality = np.zeros(n_var, dtype=np.int64)
    integrality[u] = 1

    res = milp(
        c=obj,
        integrality=integrality,
        bounds=Bounds(lb_var, ub_var),
        constraints=LinearConstraint(A_all, lb_con, ub_con),
        options={"mip_rel_gap": 1e-9, "disp": False},
    )
    if not res.success or res.x is None:
        raise RuntimeError(f"现货 MILP 求解失败（状态 {res.status}）：{res.message}")

    sol = np.asarray(res.x, dtype=float)
    c_arr = np.where(np.abs(sol[c]) < 1e-8, 0.0, sol[c])
    d_arr = np.where(np.abs(sol[d]) < 1e-8, 0.0, sol[d])
    # 再对数值精度级的残余重叠做一次严格清理（MILP 下本已为 0，防御性兜底保证逐时 min(c,d)=0）
    simul_overlap = np.minimum(c_arr, d_arr)
    c_arr = np.maximum(0.0, c_arr - simul_overlap)
    d_arr = np.maximum(0.0, d_arr - simul_overlap)
    # 清理后按能量平衡重新积分内部电量，确保结算与状态推进完全自洽
    e_arr = np.empty(T, dtype=float)
    e_cur = float(e_init)
    for t in range(T):
        e_cur = min(float(e_max), max(float(e_min), e_cur + eta_c * float(c_arr[t]) - float(d_arr[t]) / eta_d))
        e_arr[t] = e_cur
    return c_arr, d_arr, e_arr


def _build_day_groups(
    day_indices: np.ndarray, start: int, end: int
) -> tuple[list[np.ndarray], list[int]]:
    """返回窗口 [start, end) 内每个日历日（按出现先后）在窗口局部坐标下的槽位下标与全局日编号。"""
    sub_days = day_indices[start:end]
    groups: list[np.ndarray] = []
    day_nums: list[int] = []
    for dnum in np.unique(sub_days):
        loc = np.where(sub_days == dnum)[0]
        groups.append(loc)
        day_nums.append(int(dnum))
    return groups, day_nums


def _settle_one_strategy(
    *,
    d_da: np.ndarray,
    c_da: np.ndarray,
    d_real: np.ndarray,
    c_real: np.ndarray,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    e_lt: np.ndarray,
    p_lt: np.ndarray,
    params: SpotSettlementParams,
) -> dict[str, float]:
    """双结算 + 中长期 CfD + 对称免考带宽偏差考核，并核算代数等价式残差。"""
    f = float(params.charge_extra_fee_yuan_per_kwh)
    r_da = float(np.sum(d_da * p_da - c_da * (p_da + f)))
    r_dev = float(np.sum((d_real - d_da) * p_rt - (c_real - c_da) * (p_rt + f)))
    r_lt = float(np.sum(e_lt * (p_lt - p_da)))
    r_before_pen = r_da + r_dev + r_lt

    q_da = d_da - c_da
    q_real = d_real - c_real
    # 代数等价式（现货三层账户分解）：
    # 实时偏差敞口 (q_real − q_da)·P_RT + 纯日前现货敞口 (q_da − E_LT)·P_DA + 中长期合约电量 E_LT·P_LT − 充电附加费 f·Σc_real
    # 与 R_DA + R_dev + R_LT 逐项展开后完全相等（含 f 精确抵消），作为独立交叉对账公式。
    r_equiv = float(
        np.sum(q_real * p_rt - q_da * p_rt + (q_da - e_lt) * p_da + e_lt * p_lt) - f * np.sum(c_real)
    )
    identity_res = abs(r_before_pen - r_equiv)

    abs_dev = np.abs(q_real - q_da)
    band = params.dev_band_ratio * np.abs(q_da) + params.dev_band_abs_kwh
    excess_kwh = np.maximum(0.0, abs_dev - band)
    penalty = float(np.sum(excess_kwh * params.dev_penalty_yuan_per_kwh))
    return {
        "r_da_yuan": r_da,
        "r_dev_yuan": r_dev,
        "r_lt_cfd_yuan": r_lt,
        "r_gross_settlement_yuan": r_before_pen,
        "penalty_yuan": penalty,
        "r_net_settlement_yuan": r_before_pen - penalty,
        "r_spot_energy_rt_only_yuan": float(np.sum(d_real * p_rt - c_real * (p_rt + f))),
        "excess_dev_kwh": float(np.sum(excess_kwh)),
        "identity_residual_yuan": identity_res,
    }


def run_spot_trading_analysis(
    config: SimulationConfig,
    *,
    p_da: np.ndarray | None = None,
    p_rt: np.ndarray | None = None,
    params: SpotSettlementParams | None = None,
    days: int = 3,
    seed: int = 42,
    volatility: float = 0.35,
    source_note: str | None = None,
) -> SpotTradingResult:
    """运行现货双结算三策略对比（静态日前、滚动 MPC、完美预见上界）。

    Args:
        config: 主模型配置（仅读取电池额定容量、功率、往返效率、SOC 上下限与初始 SOC，不改配置指纹）。
        p_da, p_rt: 可选自定义日前/实时价格数组（元/kWh，等长且长度 ≥ 4）；为 None 时调用
            ``make_demo_spot_prices`` 生成**合成演示现货价格**。
        params: 现货结算与滚动参数；为 None 使用默认演示参数。
        days: 未传自定义价格时的演示天数。
        seed: 演示价格随机种子。
        volatility: 演示实时价相对日前价扰动强度。
        source_note: 自定义数据来源说明；默认在自定义序列时提示「用户传入现货价格序列」。
    """
    b = config.battery
    p = params or SpotSettlementParams()
    if p_da is None or p_rt is None:
        p_da_arr, p_rt_arr = make_demo_spot_prices(days=days, dt_hours=p.dt_hours, seed=seed, volatility=volatility)
        note = source_note or f"合成演示现货价格（days={days}, seed={seed}, 非任何省份真实出清实录）"
    else:
        p_da_arr = np.asarray(p_da, dtype=float).ravel()
        p_rt_arr = np.asarray(p_rt, dtype=float).ravel()
        note = source_note or "用户传入日前/实时现货价格序列（请在调用方注明来源）"
    T = int(len(p_da_arr))
    if T < 4 or len(p_rt_arr) != T:
        raise ValueError(f"日前与实时价格须等长且长度 ≥ 4，收到 {T} 与 {len(p_rt_arr)}")
    if not (np.all(np.isfinite(p_da_arr)) and np.all(np.isfinite(p_rt_arr))):
        raise ValueError("价格序列含 NaN 或无穷值")

    cap = float(b.nominal_capacity_kwh)
    e_min = float(b.min_soc) * cap
    e_max = float(b.max_soc) * cap
    e_init = float(b.initial_soc) * cap
    eta_c = float(b.charge_efficiency)
    eta_d = float(b.discharge_efficiency)
    f = float(p.charge_extra_fee_yuan_per_kwh)
    day_indices = np.floor((np.arange(T, dtype=float) * p.dt_hours) / 24.0 + 1e-12).astype(int)
    global_day_groups: list[np.ndarray] = []
    for dnum in np.unique(day_indices):
        global_day_groups.append(np.where(day_indices == dnum)[0])
    daily_lim = None if p.daily_discharge_cycle_limit is None else float(p.daily_discharge_cycle_limit) * cap
    full_day_budgets = [daily_lim if daily_lim is not None else 1e18] * len(global_day_groups)

    # 1. 日前全局 MILP（末端 SOC 闭合回初始，0-1 充放硬互斥）
    c_da, d_da, e_da = _solve_spot_lp(
        p_da_arr + f,
        p_da_arr,
        dt_hours=p.dt_hours,
        p_kw=b.power_kw,
        eta_c=eta_c,
        eta_d=eta_d,
        e_min=e_min,
        e_max=e_max,
        e_init=e_init,
        end_soc_target=e_init,
        end_soc_floor=None,
        terminal_value_per_kwh_internal=0.0,
        day_groups=global_day_groups,
        day_budgets=full_day_budgets,
    )

    # 2. 完美预见全局 MILP（不强制末端 SOC 等于初始，仅要求 e ≥ e_min，覆盖全部非同时充放物理可行轨迹的上界）
    c_pf, d_pf, _ = _solve_spot_lp(
        p_rt_arr + f,
        p_rt_arr,
        dt_hours=p.dt_hours,
        p_kw=b.power_kw,
        eta_c=eta_c,
        eta_d=eta_d,
        e_min=e_min,
        e_max=e_max,
        e_init=e_init,
        end_soc_target=None,
        end_soc_floor=e_min,
        terminal_value_per_kwh_internal=0.0,
        day_groups=global_day_groups,
        day_budgets=full_day_budgets,
        da_q_ref=(d_da - c_da) if p.dev_penalty_yuan_per_kwh > 0 else None,
        band_ref=(p.dev_band_ratio * np.abs(d_da - c_da) + p.dev_band_abs_kwh) if p.dev_penalty_yuan_per_kwh > 0 else None,
        dev_penalty_obj=p.dev_penalty_yuan_per_kwh,
    )

    # 中长期 CfD（金融差价头寸，不影响物理可行域）：取日前放电电量的固定比例
    e_lt = float(p.lt_contract_ratio) * d_da if p.lt_contract_ratio > 0 else np.zeros(T, dtype=float)
    p_lt_val = float(p.lt_contract_price_yuan_per_kwh) if p.lt_contract_price_yuan_per_kwh is not None else float(np.mean(p_da_arr))
    p_lt_arr = np.full(T, p_lt_val, dtype=float)

    # 3. 滚动 MPC：每 reopt_n 步重解 horizon_n 窗口，只执行前 reopt_n 步
    horizon_n = max(1, int(round(p.horizon_hours / p.dt_hours)))
    reopt_n = max(1, int(round(p.reopt_hours / p.dt_hours)))
    known_rt_n = max(0, int(round(p.known_rt_hours / p.dt_hours)))
    c_mpc = np.zeros(T, dtype=float)
    d_mpc = np.zeros(T, dtype=float)
    e_mpc_end = np.zeros(T, dtype=float)
    e_now = e_init
    l1_price = p.dev_penalty_yuan_per_kwh * p.mpc_penalty_weight if p.mpc_consider_dev_penalty else 0.0

    for start in range(0, T, reopt_n):
        w_end = min(T, start + horizon_n)
        w_len = w_end - start
        pred_price = np.array(p_da_arr[start:w_end], dtype=float, copy=True)
        k_known = min(w_len, known_rt_n)
        pred_price[:k_known] = p_rt_arr[start : start + k_known]
        term_val = float(np.mean(pred_price)) * eta_d

        grp_local, day_nums = _build_day_groups(day_indices, start, w_end)
        bud_local: list[float] = []
        for dnum in day_nums:
            if daily_lim is None:
                bud_local.append(1e18)
            else:
                # 该日历日在窗口开始时刻之前已经执行的放电量（严格保证跨重优化累计不超日上限）
                prev_mask = (day_indices[:start] == dnum)
                already = float(np.sum(d_mpc[:start][prev_mask])) if np.any(prev_mask) else 0.0
                bud_local.append(max(0.0, daily_lim - already))

        is_last_window = w_end >= T
        wc, wd, _ = _solve_spot_lp(
            pred_price + f,
            pred_price,
            dt_hours=p.dt_hours,
            p_kw=b.power_kw,
            eta_c=eta_c,
            eta_d=eta_d,
            e_min=e_min,
            e_max=e_max,
            e_init=e_now,
            end_soc_target=None,
            end_soc_floor=e_min if is_last_window else None,
            terminal_value_per_kwh_internal=0.0 if is_last_window else term_val,
            day_groups=grp_local,
            day_budgets=bud_local,
            da_q_ref=(d_da[start:w_end] - c_da[start:w_end]) if l1_price > 0 else None,
            band_ref=(
                p.dev_band_ratio * np.abs(d_da[start:w_end] - c_da[start:w_end]) + p.dev_band_abs_kwh
            ) if l1_price > 0 else None,
            dev_penalty_obj=l1_price,
        )
        exec_n = min(reopt_n, T - start)
        c_mpc[start : start + exec_n] = wc[:exec_n]
        d_mpc[start : start + exec_n] = wd[:exec_n]
        for j in range(exec_n):
            # 不做隐式钳位：MILP 本身保证 SOC 在界内，真实推进以守恒能量平衡为准
            e_now = e_now + eta_c * float(c_mpc[start + j]) - float(d_mpc[start + j]) / eta_d
            e_mpc_end[start + j] = e_now

    # 统一事后核算与物理约束校验
    records: list[dict[str, Any]] = []
    details: dict[str, dict[str, float]] = {}
    labels = [
        ("da_static", "静态日前申报执行"),
        ("mpc", f"滚动 MPC（窗口 {p.horizon_hours:g}h / 每 {p.reopt_hours:g}h 重解）"),
        ("perfect", "完美预见实时价+考核规避（全局 MILP 上界）"),
    ]
    dispatch_map = {
        "da_static": (c_da, d_da, e_da),
        "mpc": (c_mpc, d_mpc, e_mpc_end),
        "perfect": (c_pf, d_pf, None),
    }
    for key, label in labels:
        cr, dr, e_given = dispatch_map[key]
        st = _settle_one_strategy(
            d_da=d_da, c_da=c_da, d_real=dr, c_real=cr, p_da=p_da_arr, p_rt=p_rt_arr,
            e_lt=e_lt, p_lt=p_lt_arr, params=p,
        )
        assert st["identity_residual_yuan"] < 1e-6, f"双结算恒等式未闭合：{st['identity_residual_yuan']}"

        e_trace = e_init
        max_soc_viol = 0.0
        e_trace_arr = np.zeros(T, dtype=float)
        for t in range(T):
            e_trace = e_trace + eta_c * float(cr[t]) - float(dr[t]) / eta_d
            max_soc_viol = max(max_soc_viol, max(0.0, e_min - e_trace), max(0.0, e_trace - e_max))
            e_trace_arr[t] = e_trace
        if e_given is not None:
            assert float(np.max(np.abs(e_trace_arr - e_given))) < 1e-5, f"{key} 内部 SOC 状态推进不一致"

        p_slot = float(b.power_kw) * p.dt_hours
        max_power_viol = max(0.0, float(np.max(cr)) - p_slot, float(np.max(dr)) - p_slot)
        max_daily_over = 0.0
        if daily_lim is not None:
            for grp in global_day_groups:
                max_daily_over = max(max_daily_over, float(np.sum(dr[grp])) - daily_lim)

        total_dis = float(np.sum(dr))
        total_ch = float(np.sum(cr))
        slot_simul = np.minimum(np.maximum(cr, 0.0), np.maximum(dr, 0.0))
        simul_kwh = float(np.sum(slot_simul))
        max_slot_simul = float(np.max(slot_simul)) if len(slot_simul) else 0.0
        details[key] = {
            **st,
            "charge_kwh": total_ch,
            "discharge_kwh": total_dis,
            "max_soc_violation_kwh": max_soc_viol,
            "max_power_violation_kwh": max_power_viol,
            "max_daily_limit_violation_kwh": max_daily_over,
            "simultaneous_charge_discharge_kwh": simul_kwh,
            "max_single_slot_simultaneous_kwh": max_slot_simul,
            "final_e_kwh": float(e_trace_arr[-1]),
        }
        records.append(
            {
                "策略键": key,
                "执行策略": label,
                "日前净电量收入(元)": st["r_da_yuan"],
                "实时偏差结算收入(元)": st["r_dev_yuan"],
                "中长期CfD结算(元)": st["r_lt_cfd_yuan"],
                "考核前总净结算(元)": st["r_gross_settlement_yuan"],
                "偏差考核罚款(元)": st["penalty_yuan"],
                "最终净结算收益(元)": st["r_net_settlement_yuan"],
                "充电电量(kWh)": total_ch,
                "放电电量(kWh)": total_dis,
                "超免考带宽偏差电量(kWh)": st["excess_dev_kwh"],
                "期末内部储电量(kWh)": float(e_trace_arr[-1]),
            }
        )

    df_cmp = pd.DataFrame(records)
    r_da_net = details["da_static"]["r_net_settlement_yuan"]
    r_pf_net = details["perfect"]["r_net_settlement_yuan"]
    r_mpc_net = details["mpc"]["r_net_settlement_yuan"]
    denom = r_pf_net - r_da_net
    capture_ratio = (r_mpc_net - r_da_net) / denom if abs(denom) > 1e-9 else None
    # 硬不变量：perfect 最大化同一凸分段线性考核后净收益且可行域覆盖 da_static 与 mpc，故上界永不小于两者
    assert r_pf_net >= max(r_da_net, r_mpc_net) - 1e-4, (
        f"全局上界不变量违反：perfect={r_pf_net}, da={r_da_net}, mpc={r_mpc_net}"
    )

    summary: dict[str, float | int | str | None] = {
        "price_source_note": note,
        "n_intervals": T,
        "dt_hours": float(p.dt_hours),
        "p_da_mean": float(np.mean(p_da_arr)),
        "p_rt_mean": float(np.mean(p_rt_arr)),
        "p_rt_min": float(np.min(p_rt_arr)),
        "p_rt_max": float(np.max(p_rt_arr)),
        "da_net_revenue_yuan": r_da_net,
        "mpc_net_revenue_yuan": r_mpc_net,
        "perfect_net_revenue_yuan": r_pf_net,
        "mpc_vs_da_gain_yuan": r_mpc_net - r_da_net,
        "perfect_vs_da_gap_yuan": denom,
        "mpc_capture_ratio": capture_ratio,
        "mpc_penalty_yuan": details["mpc"]["penalty_yuan"],
        "perfect_penalty_yuan": details["perfect"]["penalty_yuan"],
        "da_penalty_yuan": details["da_static"]["penalty_yuan"],
        "max_settlement_identity_residual_yuan": max(d["identity_residual_yuan"] for d in details.values()),
        "max_soc_violation_kwh": max(d["max_soc_violation_kwh"] for d in details.values()),
        "max_power_violation_kwh": max(d["max_power_violation_kwh"] for d in details.values()),
        "max_daily_limit_violation_kwh": max(d["max_daily_limit_violation_kwh"] for d in details.values()),
        "max_simultaneous_cd_kwh": max(d["max_single_slot_simultaneous_kwh"] for d in details.values()),
        "max_strategy_total_simultaneous_kwh": max(d["simultaneous_charge_discharge_kwh"] for d in details.values()),
        "perfect_final_e_kwh": details["perfect"]["final_e_kwh"],
    }

    hourly_df = pd.DataFrame(
        {
            "时段序号": np.arange(T),
            "小时位置": (np.arange(T) * p.dt_hours) % 24.0,
            "日前价P_DA(元/kWh)": p_da_arr,
            "实时价P_RT(元/kWh)": p_rt_arr,
            "日前中标充电(kWh)": c_da,
            "日前中标放电(kWh)": d_da,
            "MPC实际充电(kWh)": c_mpc,
            "MPC实际放电(kWh)": d_mpc,
            "MPC期末内部电量(kWh)": e_mpc_end,
            "完美预见充电(kWh)": c_pf,
            "完美预见放电(kWh)": d_pf,
        }
    )
    da_schedule_df = pd.DataFrame(
        {
            "时段序号": np.arange(T),
            "日前充电电量(kWh)": c_da,
            "日前放电电量(kWh)": d_da,
            "日前期末内部电量(kWh)": e_da,
            "中长期合约电量(kWh)": e_lt,
            "中长期合约价(元/kWh)": p_lt_arr,
        }
    )
    assumptions = [
        "本模块面向独立储能电站（表前/电网侧）现货交易，充放电直接按现货价格结算，不叠加企业自用负荷抵扣。",
        "电量守恒按内部储电量 e[t] = e[t-1] + η_c·c_ac[t] − d_ac[t]/η_d 计算，η_c = η_d = √RTE；SOC 上下限作用于内部储电量，功率约束作用于交流侧电量 c_ac、d_ac ≤ P_rated·Δt。",
        "MPC 窗口内前 known_rt_hours 小时价格视为已知实时出清价，其后以日前价 P_DA 作为价格预测；非末日窗口末端采用机会价值 λ_term = mean(P_pred)·η_d 防窗口末端短视放空，末日窗口与 perfect 一样对末端 SOC 施加下限约束。",
        "日放电预算按全局日历日分组核算；MPC 每次滚动扣除当天已执行放电量，保证跨重优化累计放电量不超过日上限。",
        "中长期 CfD（若 lt_contract_ratio > 0）取日前放电量的固定比例作为金融差价头寸，结算为 E_LT·(P_LT − P_DA)，不改变物理充放电可行域。",
        "充放电采用 0-1 二进制变量 u_t 施加 MILP 硬互斥（c_t ≤ P_slot·u_t、d_t ≤ P_slot·(1−u_t)），杜绝满充临界时通过同时充放虚耗热损耗来缩小考核偏差的非物理行为；偏差考核 max(0, |Q_real − Q_DA| − band)·c_pen 为凸分段线性函数，perfect 与 MPC（开启考核规避时）均通过辅助变量 h_t 精确线性化纳入目标（无近似），因此 perfect 在同一考核规则下严格满足 perfect ≥ max(MPC, 静态日前)。",
        f"价格来源：{note}。模型指标以实际运行为准，非投资建议。",
    ]
    return SpotTradingResult(
        params=p,
        price_source_note=note,
        summary=summary,
        strategy_compare_df=df_cmp,
        hourly_df=hourly_df,
        da_schedule_df=da_schedule_df,
        assumptions=assumptions,
    )
