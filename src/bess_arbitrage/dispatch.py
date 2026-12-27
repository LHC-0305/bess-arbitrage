"""储能与电网之间的充放电仿真引擎。

支持两种策略：
1. ``lp``：基于 SciPy HiGHS 的全年线性规划（LP）。未启用负荷曲线时使用精简 3N 变量快速路径；
   启用负荷曲线（``config.load.enabled=True``）时使用扩展稀疏 LP（支持自用/上网双通道、防逆流、
   关口最大购电功率约束，以及可选的月度最大需量电费协同优化）。
2. ``rule``：透明的“按时段标签低充高放”规则策略，带前瞻价格门槛与 SOC/日循环约束；
   启用负荷时同样严格受防逆流与关口最大购电功率约束，但不按需量电费目标做前瞻优化（作为朴素对照基线）。

重要口径说明：
- c_t、d_t 均为**电网计量点（交流侧）**在该时间步内交换的电量（kWh）。
- 电池储能电量变化：充电增加 ``η_c * c_t``，放电减少 ``d_t / η_d``。
- 1 次等效满充循环（EFC）定义为：电池侧累计放电电量 = 1 倍**额定容量** nominal_capacity_kwh。
- 放电收益拆分：自用放电量 ds_t（≤ 负荷电量，按分时电价抵扣电费）+ 余电上网电量 de_t
  （仅允许上网时非零，按 ``feed_in_tariff_yuan_per_kwh`` 结算），两者之和严格等于总放电量 d_t。
- 需量电费节省：``Σ_月 (基线月最大负荷 − 储能后月最大净负荷) × demand_charge_price``，
  与电能套利毛收益分开列示；LP 在目标函数内协同优化二者，规则策略不主动优化需量。
- 调度磨损成本 wear_cost 与最低净收益门槛仅用于引导充放电时机，**不会**在现金流中重复扣减
  （电池老化已通过逐年 SOH 可用容量折减体现，避免重复计算）。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from .exceptions import DispatchError
from .load_profile import build_load_series
from .models import SimulationConfig


@dataclass
class YearDispatchResult:
    """单个运行年的逐时（或 15/30 分钟）仿真结果。"""

    year: int
    available_capacity_kwh: float
    intervals: pd.DataFrame
    summary: dict[str, float]


def _anti_simul_penalty(price: np.ndarray, eta_c: float, eta_d: float) -> float:
    """计算保证 LP 最优解严格无同时充放电的放电吞吐微正则（元/kWh 交流侧放电）。

    数学依据：对同一时段同时减少 ``δc`` 充电与 ``RTE·δc`` 放电（``RTE = η_c·η_d``，电池储能变化不变），
    按 ``ds``（自用）占比 ``f_s ∈ [0, 1]`` 线性展开后目标变化 ``ΔZ/δc`` 是 ``f_s`` 的仿射函数。
    两个端点 ``f_s = 0``（上网）与 ``f_s = 1``（自用）的增量均严格小于 0 的充分条件为：
    - ``f_s = 1``：``-price_t·(1-RTE) - RTE·pen_total - 1e-6 < 0``。取最小电价 ``min_p`` 与下界保护：
      ``pen_anti_simul = max(0, -min_p·(1/RTE - 1)) + 1e-5`` 时，``RTE·pen_total ≥ -min_p·(1-RTE) + RTE·1e-5``，
      立得端点 ``≤ -RTE·1e-5 - 1e-6 < 0``；
    - ``f_s = 0``：在非负荷模式下若 ``price_t ≥ 0`` 则 ``-price_t + RTE·feed - RTE·pen_total < 0``（无上网 ``feed`` 项）；
      负荷模式下上网变量 ``de`` 仅在 ``price_t ≥ feed_in_price ≥ 0`` 时段开放，同理严格小于 0。

    该微正则仅作用于 LP 求解目标以消除“利用电池损耗吞吐电量赚取负电价补贴”的非 PCS 物理行为，
    财务结算严格按真实分时电价与上网电价计算，不含此正则项。
    """
    rte = eta_c * eta_d
    min_price = float(np.min(price)) if len(price) else 0.0
    return max(0.0, -min_price * (1.0 / rte - 1.0)) + 1e-5


def _build_lp_matrices(
    price: np.ndarray,
    n_days_index: np.ndarray,
    n_days: int,
    eta_c: float,
    eta_d: float,
    p_max_energy: float,
    e_min: float,
    e_max: float,
    s_init: float,
    obj_penalty: float,
    daily_battery_budget_kwh: float,
) -> tuple:
    """构造精简稀疏 LP 矩阵（未启用负荷曲线时的快速路径，3N 个变量）。"""
    n = len(price)
    size = 3 * n

    # 等式约束：SOC 递推（N 行）+ 年度首尾 SOC 闭合（1 行）
    t_idx = np.arange(n)
    prev_t = np.maximum(t_idx - 1, 0)

    dyn_rows = np.repeat(t_idx, 4)
    dyn_cols = np.empty(4 * n, dtype=np.int64)
    dyn_vals = np.empty(4 * n, dtype=float)

    dyn_cols[0::4] = 2 * n + t_idx
    dyn_vals[0::4] = 1.0  # s_t

    dyn_cols[1::4] = 2 * n + prev_t
    dyn_vals[1::4] = -1.0  # -s_{t-1}（t=0 时系数置 0，改由 b_eq[0]=s_init 提供）
    dyn_vals[1] = 0.0

    dyn_cols[2::4] = t_idx
    dyn_vals[2::4] = -eta_c  # -η_c * c_t

    dyn_cols[3::4] = n + t_idx
    dyn_vals[3::4] = 1.0 / eta_d  # +d_t / η_d

    eq_rows = np.concatenate([dyn_rows, [n]])
    eq_cols = np.concatenate([dyn_cols, [3 * n - 1]])  # 最后一个 s_{n-1}
    eq_vals = np.concatenate([dyn_vals, [1.0]])
    a_eq = coo_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n + 1, size)).tocsc()

    b_eq = np.zeros(n + 1, dtype=float)
    b_eq[0] = s_init
    b_eq[n] = s_init

    # 不等式约束：每个自然日电池侧放电电量不超过日循环预算
    ub_rows = n_days_index
    ub_cols = n + t_idx
    ub_vals = np.full(n, 1.0 / eta_d, dtype=float)
    a_ub = coo_matrix((ub_vals, (ub_rows, ub_cols)), shape=(n_days, size)).tocsc()
    b_ub = np.full(n_days, daily_battery_budget_kwh, dtype=float)

    # 目标函数（最小化成本 = -利润 + 防对倒微正则，财务结算不含正则项）
    pen_total = max(0.0, obj_penalty) + _anti_simul_penalty(price, eta_c, eta_d)
    c_vec = np.zeros(size, dtype=float)
    c_vec[:n] = price + 1e-6
    c_vec[n : 2 * n] = -price + pen_total

    lb = np.concatenate([np.zeros(2 * n, dtype=float), np.full(n, e_min, dtype=float)])
    ub = np.concatenate([np.full(2 * n, p_max_energy, dtype=float), np.full(n, e_max, dtype=float)])
    bounds = np.column_stack([lb, ub])
    return c_vec, a_ub, b_ub, a_eq, b_eq, bounds


def _build_lp_matrices_extended(
    *,
    price: np.ndarray,
    month_index: np.ndarray,
    n_months: int,
    n_days_index: np.ndarray,
    n_days: int,
    eta_c: float,
    eta_d: float,
    dt_h: float,
    p_max_energy: float,
    e_min: float,
    e_max: float,
    s_init: float,
    obj_penalty: float,
    daily_battery_budget_kwh: float,
    load_kw: np.ndarray,
    allow_export: bool,
    feed_in_price: float,
    max_grid_import_kw: float,
    demand_price: float,
) -> tuple:
    """构造负荷/需量协同的扩展稀疏 LP 矩阵（向量化构建，无 Python 双重循环）。

    变量布局（总维度 ``N = 4n + n_m``，仅在需量电价 > 0 时 ``n_m > 0``，此处 ``n_m = n_months``）：
    - ``[0, n)``：电网侧充电电量 ``c_t``（kWh），上界 ``P_max·Δt``；
    - ``[n, 2n)``：自用放电电量 ``ds_t``（kWh），上界 ``min(P_max·Δt, load_t·Δt)``；
    - ``[2n, 3n)``：余电上网电量 ``de_t``（kWh），上界 ``P_max·Δt``（若不允许上网则上界为 0）；
    - ``[3n, 4n)``：时段末电池储能 ``s_t``（kWh），范围 ``[e_min, e_max]``；
    - ``[4n, 4n+n_m)``：各月最大关口净负荷需量 ``M_m``（kW，下界 0）。
    """
    n = len(price)
    n_m = n_months if demand_price > 0.0 else 0
    size = 4 * n + n_m
    idx_ds = n
    idx_de = 2 * n
    idx_s = 3 * n
    idx_m = 4 * n

    # 1. 等式约束：SOC 递推（n 行，每行 5 个非零元）+ 年末闭合（1 行）
    t_idx = np.arange(n)
    prev_t = np.maximum(t_idx - 1, 0)
    dyn_rows = np.repeat(t_idx, 5)
    dyn_cols = np.empty(5 * n, dtype=np.int64)
    dyn_vals = np.empty(5 * n, dtype=float)

    dyn_cols[0::5] = idx_s + t_idx
    dyn_vals[0::5] = 1.0  # +s_t
    dyn_cols[1::5] = idx_s + prev_t
    dyn_vals[1::5] = -1.0  # -s_{t-1}
    dyn_vals[1] = 0.0  # t=0 时由 b_eq[0]=s_init 提供初值
    dyn_cols[2::5] = t_idx
    dyn_vals[2::5] = -eta_c  # -η_c·c_t
    dyn_cols[3::5] = idx_ds + t_idx
    dyn_vals[3::5] = 1.0 / eta_d  # +ds_t/η_d
    dyn_cols[4::5] = idx_de + t_idx
    dyn_vals[4::5] = 1.0 / eta_d  # +de_t/η_d

    eq_rows = np.concatenate([dyn_rows, [n]])
    eq_cols = np.concatenate([dyn_cols, [idx_s + n - 1]])
    eq_vals = np.concatenate([dyn_vals, [1.0]])
    a_eq = coo_matrix((eq_vals, (eq_rows, eq_cols)), shape=(n + 1, size)).tocsc()
    b_eq = np.zeros(n + 1, dtype=float)
    b_eq[0] = s_init
    b_eq[n] = s_init

    # 2. 不等式约束分块拼接（注意同一约束行的多个变量列对应相同的行号）
    ub_rows_parts: list[np.ndarray] = []
    ub_cols_parts: list[np.ndarray] = []
    ub_vals_parts: list[np.ndarray] = []
    b_ub_parts: list[np.ndarray] = []
    row_offset = 0

    # (a) 每日电池侧放电预算：Σ (ds_t + de_t)/η_d ≤ daily_budget_batt
    ub_rows_parts.extend([n_days_index, n_days_index])
    ub_cols_parts.extend([idx_ds + t_idx, idx_de + t_idx])
    ub_vals_parts.extend([np.full(n, 1.0 / eta_d), np.full(n, 1.0 / eta_d)])
    b_ub_parts.append(np.full(n_days, daily_battery_budget_kwh))
    row_offset += n_days

    # (b) 总交流放电功率上限（自用 + 上网 不超过 PCS 额定功率）：ds_t + de_t ≤ P_max·Δt
    ub_rows_parts.extend([row_offset + t_idx, row_offset + t_idx])
    ub_cols_parts.extend([idx_ds + t_idx, idx_de + t_idx])
    ub_vals_parts.extend([np.ones(n), np.ones(n)])
    b_ub_parts.append(np.full(n, p_max_energy))
    row_offset += n

    # (c) 关口最大购电功率约束（可选）：load_t + (c_t − ds_t − de_t)/Δt ≤ max_grid_import_kw
    if max_grid_import_kw > 0.0:
        ub_rows_parts.extend([row_offset + t_idx] * 3)
        ub_cols_parts.extend([t_idx, idx_ds + t_idx, idx_de + t_idx])
        ub_vals_parts.extend([np.ones(n), -np.ones(n), -np.ones(n)])
        b_ub_parts.append(max_grid_import_kw * dt_h - load_kw * dt_h)
        row_offset += n

    # (d) 月度最大需量约束（可选）：M_m ≥ load_t + (c_t − ds_t − de_t)/Δt
    # 变形为能量单位：c_t − ds_t − de_t − Δt·M_m ≤ −load_t·Δt（每个时段一行）
    if demand_price > 0.0 and n_m > 0:
        ub_rows_parts.extend([row_offset + t_idx] * 4)
        ub_cols_parts.extend([t_idx, idx_ds + t_idx, idx_de + t_idx, idx_m + month_index])
        ub_vals_parts.extend([np.ones(n), -np.ones(n), -np.ones(n), np.full(n, -dt_h)])
        b_ub_parts.append(-load_kw * dt_h)
        row_offset += n

    a_ub = coo_matrix(
        (
            np.concatenate(ub_vals_parts),
            (np.concatenate(ub_rows_parts), np.concatenate(ub_cols_parts)),
        ),
        shape=(row_offset, size),
    ).tocsc()
    b_ub = np.concatenate(b_ub_parts)

    # 3. 目标函数（最小化总成本 = −(电能毛收益 + 需量节省) + 门槛/磨损/防对倒微正则引导项）
    # 防同时充放吞吐微正则（严格推导见 _anti_simul_penalty）：使 LP 最优解本身天然无同时充放电
    pen_total = max(0.0, obj_penalty) + _anti_simul_penalty(price, eta_c, eta_d)

    c_vec = np.zeros(size, dtype=float)
    c_vec[:n] = price + 1e-6
    c_vec[idx_ds : idx_ds + n] = -price + pen_total
    c_vec[idx_de : idx_de + n] = -feed_in_price + pen_total
    if n_m > 0:
        c_vec[idx_m:] = demand_price

    lb = np.concatenate(
        [
            np.zeros(3 * n, dtype=float),
            np.full(n, e_min, dtype=float),
            np.zeros(n_m, dtype=float),
        ]
    )
    ub_self = np.minimum(p_max_energy, load_kw * dt_h)
    # 自用优先上网保护：仅在零售购电价不低于上网电价的时段允许余电上网，杜绝“低价购电同刻转售上网”
    ub_exp = (
        np.where(price >= feed_in_price - 1e-12, p_max_energy, 0.0)
        if allow_export
        else np.zeros(n, dtype=float)
    )
    ub = np.concatenate(
        [
            np.full(n, p_max_energy, dtype=float),
            ub_self,
            ub_exp,
            np.full(n, e_max, dtype=float),
            np.full(n_m, np.inf, dtype=float),
        ]
    )
    bounds = np.column_stack([lb, ub])
    return c_vec, a_ub, b_ub, a_eq, b_eq, bounds


def _eliminate_simultaneous(
    charge: np.ndarray, discharge: np.ndarray, rte: float
) -> tuple[np.ndarray, np.ndarray]:
    """消除同一时段同时充放电，并保持电池储能变化 ``η_c·Δc = Δd/η_d`` 不变。

    推导：减少电网充电量 dc，同时减少电网放电量 dd = dc × η_c × η_d = dc × RTE，
    则电池侧净储能变化 ``η_c·dc - dd/η_d = 0``，SOC 轨迹不变。
    """
    c = np.maximum(charge.copy(), 0.0)
    d = np.maximum(discharge.copy(), 0.0)
    mask = (c > 1e-9) & (d > 1e-9)
    if np.any(mask):
        dc = np.minimum(c[mask], d[mask] / rte)
        c[mask] -= dc
        d[mask] -= dc * rte
    # 清理极小数值残差
    c[np.abs(c) < 1e-12] = 0.0
    d[np.abs(d) < 1e-12] = 0.0
    return c, d


def _split_discharge_for_revenue(
    discharge: np.ndarray,
    year_prices: np.ndarray,
    load_kw: np.ndarray,
    p_max_energy: float,
    dt_h: float,
    allow_export: bool,
    feed_in_price: float,
) -> tuple[np.ndarray, np.ndarray]:
    """把总交流侧放电电量拆为自用（ds）与上网（de），保证 ``ds + de == discharge``（供规则策略使用）。

    - 自用上限 ``min(P_max·Δt, load_t·Δt)``，自用优先消纳，超出负荷且允许上网的部分记为余电上网 ``de``；
    - 规则策略在调度层已保证：防逆流（``allow_export=False``）或 ``price_t < feed_in_price`` 时段放电不超过
      自用上限，因此上述时段上网电量严格为 0；LP 路径直接传入 LP 最优 ``ds/de`` 解（见 ``_finalize_result``）。
    """
    del year_prices, feed_in_price  # 拆分仅依赖自用容量上限，价格差异已在 LP/规则可行域约束中体现
    if not allow_export:
        return discharge, np.zeros_like(discharge)
    cap_self = np.minimum(p_max_energy, load_kw * dt_h)
    ds = np.minimum(discharge, cap_self)
    ds = np.where(discharge - ds < 1e-7, discharge, ds)
    de = discharge - ds
    return ds, de


def _build_intervals_frame(
    tariff_df: pd.DataFrame,
    year_prices: np.ndarray,
    charge_grid: np.ndarray,
    discharge_grid: np.ndarray,
    soc_end_kwh: np.ndarray,
    soc_start_kwh: np.ndarray,
    available_capacity_kwh: float,
    dt_h: float,
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "price": year_prices,
            "period_type": tariff_df["period_type"].to_numpy(),
            "charge_grid_kwh": charge_grid,
            "discharge_grid_kwh": discharge_grid,
            "charge_power_kw": charge_grid / dt_h,
            "discharge_power_kw": discharge_grid / dt_h,
            "net_grid_power_kw": (charge_grid - discharge_grid) / dt_h,
            "soc_start_kwh": soc_start_kwh,
            "soc_kwh": soc_end_kwh,
            "soc_pct": soc_end_kwh / available_capacity_kwh * 100.0,
        },
        index=tariff_df.index,
    )


def _build_summary(
    *,
    charge_grid: np.ndarray,
    discharge_grid: np.ndarray,
    charge_cost: float,
    discharge_revenue: float,
    soc_settlement: float,
    aux_cost: float,
    nominal_capacity_kwh: float,
    soc_start_kwh: float,
    soc_end_kwh: float,
    eta_c: float,
    eta_d: float,
    extra: dict[str, float] | None = None,
) -> dict[str, float]:
    charge_total = float(np.sum(charge_grid))
    discharge_total = float(np.sum(discharge_grid))
    batt_charge = charge_total * eta_c
    batt_discharge = discharge_total / eta_d
    summary = {
        "charge_grid_kwh": charge_total,
        "discharge_grid_kwh": discharge_total,
        "batt_charge_kwh": batt_charge,
        "batt_discharge_kwh": batt_discharge,
        "charge_cost_yuan": charge_cost,
        "discharge_revenue_yuan": discharge_revenue,
        "soc_settlement_yuan": float(soc_settlement),
        "gross_arbitrage_yuan": discharge_revenue - charge_cost + soc_settlement,
        "aux_cost_yuan": float(aux_cost),
        "avg_charge_price_yuan_per_kwh": charge_cost / charge_total if charge_total > 1e-9 else 0.0,
        "avg_discharge_price_yuan_per_kwh": discharge_revenue / discharge_total if discharge_total > 1e-9 else 0.0,
        "equivalent_cycles": batt_discharge / nominal_capacity_kwh,
        "soc_start_kwh": float(soc_start_kwh),
        "soc_end_kwh": float(soc_end_kwh),
        "nominal_capacity_kwh": float(nominal_capacity_kwh),
    }
    if extra:
        summary.update(extra)
    return summary


def _finalize_result(
    *,
    year: int,
    tariff_df: pd.DataFrame,
    year_prices: np.ndarray,
    charge: np.ndarray,
    discharge: np.ndarray,
    soc_end: np.ndarray,
    soc_start: np.ndarray,
    available_capacity_kwh: float,
    config: SimulationConfig,
    load_kw: np.ndarray | None,
    soc_settlement: float,
    extra: dict[str, float] | None = None,
    ds_direct: np.ndarray | None = None,
    de_direct: np.ndarray | None = None,
) -> YearDispatchResult:
    """统一组装 LP 与规则的逐时明细和汇总指标，保证两策略的电量、收益、需量口径完全一致。"""
    b = config.battery
    f = config.financial
    dt_h = config.dispatch.interval_minutes / 60.0
    eta_c = b.charge_efficiency
    eta_d = b.discharge_efficiency

    charge_cost = float(np.dot(charge, year_prices))
    aux_cost = float(np.sum(f.auxiliary_power_kw * dt_h * year_prices))
    intervals = _build_intervals_frame(
        tariff_df=tariff_df,
        year_prices=year_prices,
        charge_grid=charge,
        discharge_grid=discharge,
        soc_end_kwh=soc_end,
        soc_start_kwh=soc_start,
        available_capacity_kwh=available_capacity_kwh,
        dt_h=dt_h,
    )

    merged_extra: dict[str, float] = {
        "min_soc_pct": float(np.min(soc_end / available_capacity_kwh * 100.0)),
        "max_soc_pct": float(np.max(soc_end / available_capacity_kwh * 100.0)),
        "max_daily_efc": float(
            intervals.groupby(intervals.index.date)["discharge_grid_kwh"].sum().max()
            / eta_d
            / b.nominal_capacity_kwh
        ),
        "demand_savings_yuan": 0.0,
    }
    if extra:
        merged_extra.update(extra)

    discharge_revenue = float(np.dot(discharge, year_prices))
    if load_kw is not None:
        l_cfg = config.load
        if ds_direct is not None and de_direct is not None:
            d_self = np.asarray(ds_direct, dtype=float)
            d_export = np.asarray(de_direct, dtype=float)
        else:
            d_self, d_export = _split_discharge_for_revenue(
                discharge=discharge,
                year_prices=year_prices,
                load_kw=load_kw,
                p_max_energy=b.power_kw * dt_h,
                dt_h=dt_h,
                allow_export=l_cfg.allow_grid_export,
                feed_in_price=l_cfg.feed_in_tariff_yuan_per_kwh,
            )
        self_use_rev = float(np.dot(d_self, year_prices))
        feed_in_rev = float(np.sum(d_export) * l_cfg.feed_in_tariff_yuan_per_kwh)
        discharge_revenue = self_use_rev + feed_in_rev

        net_load_kw = load_kw + (charge - discharge) / dt_h
        intervals["load_kw"] = load_kw
        intervals["net_load_kw"] = net_load_kw
        intervals["self_use_discharge_kwh"] = d_self
        intervals["export_discharge_kwh"] = d_export

        months = tariff_df.index.month.to_numpy()
        baseline_demand_cost = 0.0
        actual_demand_cost = 0.0
        for m in np.unique(months):
            mask = months == m
            baseline_demand_cost += float(np.max(load_kw[mask])) * f.demand_charge_price_yuan_per_kw_month
            actual_demand_cost += max(0.0, float(np.max(net_load_kw[mask]))) * f.demand_charge_price_yuan_per_kw_month
        demand_savings = baseline_demand_cost - actual_demand_cost
        discharge_total = float(np.sum(discharge))
        merged_extra.update(
            {
                "demand_savings_yuan": float(demand_savings),
                "self_use_discharge_kwh": float(np.sum(d_self)),
                "export_discharge_kwh": float(np.sum(d_export)),
                "self_use_revenue_yuan": self_use_rev,
                "feed_in_revenue_yuan": feed_in_rev,
                "self_use_ratio": float(np.sum(d_self) / discharge_total) if discharge_total > 1e-9 else 0.0,
                "baseline_annual_max_load_kw": float(np.max(load_kw)),
                "max_net_load_kw": float(np.max(net_load_kw)),
            }
        )

    summary = _build_summary(
        charge_grid=charge,
        discharge_grid=discharge,
        charge_cost=charge_cost,
        discharge_revenue=discharge_revenue,
        soc_settlement=soc_settlement,
        aux_cost=aux_cost,
        nominal_capacity_kwh=b.nominal_capacity_kwh,
        soc_start_kwh=float(soc_start[0]) if len(soc_start) else 0.0,
        soc_end_kwh=float(soc_end[-1]) if len(soc_end) else 0.0,
        eta_c=eta_c,
        eta_d=eta_d,
        extra=merged_extra,
    )
    return YearDispatchResult(year=year, available_capacity_kwh=available_capacity_kwh, intervals=intervals, summary=summary)


def _resolve_load_kw(config: SimulationConfig, tariff_df: pd.DataFrame, load_kw: np.ndarray | None) -> np.ndarray | None:
    if not config.load.enabled:
        return None
    if load_kw is not None:
        return np.asarray(load_kw, dtype=float)
    series = build_load_series(
        config.load,
        tariff_df.index,
        interval_minutes=config.dispatch.interval_minutes,
        calendar_year=config.dispatch.calendar_year,
    )
    return None if series is None else series.to_numpy(dtype=float)


def simulate_year_lp(
    year: int,
    tariff_df: pd.DataFrame,
    year_prices: np.ndarray,
    config: SimulationConfig,
    available_capacity_kwh: float,
    *,
    load_kw: np.ndarray | None = None,
) -> YearDispatchResult:
    """单年 LP 最优充放电仿真（年度首尾 SOC 闭合，可选负荷/防逆流/需量协同）。"""
    b = config.battery
    f = config.financial
    d = config.dispatch
    load_arr = _resolve_load_kw(config, tariff_df, load_kw)

    n = len(tariff_df)
    dt_h = d.interval_minutes / 60.0
    eta_c = b.charge_efficiency
    eta_d = b.discharge_efficiency
    rte = b.round_trip_efficiency

    e_min = b.min_soc * available_capacity_kwh
    e_max = b.max_soc * available_capacity_kwh
    s_init = b.initial_soc * available_capacity_kwh
    p_max_energy = b.power_kw * dt_h
    daily_budget_batt = d.max_cycles_per_day * b.nominal_capacity_kwh

    dates = tariff_df.index.date
    day_codes, unique_days = pd.factorize(dates, sort=False)
    n_days = len(unique_days)

    obj_penalty = f.wear_cost_yuan_per_kwh + d.min_spread_threshold
    ds_lp_sol: np.ndarray | None = None

    if load_arr is None:
        matrices = _build_lp_matrices(
            price=year_prices,
            n_days_index=np.asarray(day_codes, dtype=np.int64),
            n_days=n_days,
            eta_c=eta_c,
            eta_d=eta_d,
            p_max_energy=p_max_energy,
            e_min=e_min,
            e_max=e_max,
            s_init=s_init,
            obj_penalty=obj_penalty,
            daily_battery_budget_kwh=daily_budget_batt,
        )
        c_vec, a_ub, b_ub, a_eq, b_eq, bounds = matrices
        res = linprog(c_vec, A_ub=a_ub, b_ub=b_ub, A_eq=a_eq, b_eq=b_eq, bounds=bounds, method="highs")
        if not res.success or res.x is None:
            raise DispatchError(
                f"第 {year} 年 LP 求解失败（状态码 {res.status}）：{res.message}。"
                "请检查功率、SOC 区间、效率与循环约束设置"
            )
        raw_c, raw_d = res.x[:n], res.x[n : 2 * n]
    else:
        month_codes, unique_months = pd.factorize(tariff_df.index.month, sort=True)
        c_vec, a_ub, b_ub, a_eq, b_eq, bounds = _build_lp_matrices_extended(
            price=year_prices,
            month_index=np.asarray(month_codes, dtype=np.int64),
            n_months=len(unique_months),
            n_days_index=np.asarray(day_codes, dtype=np.int64),
            n_days=n_days,
            eta_c=eta_c,
            eta_d=eta_d,
            dt_h=dt_h,
            p_max_energy=p_max_energy,
            e_min=e_min,
            e_max=e_max,
            s_init=s_init,
            obj_penalty=obj_penalty,
            daily_battery_budget_kwh=daily_budget_batt,
            load_kw=load_arr,
            allow_export=config.load.allow_grid_export,
            feed_in_price=config.load.feed_in_tariff_yuan_per_kwh,
            max_grid_import_kw=config.load.max_grid_import_kw,
            demand_price=f.demand_charge_price_yuan_per_kw_month,
        )
        res = linprog(
            c_vec,
            A_ub=a_ub,
            b_ub=b_ub,
            A_eq=a_eq,
            b_eq=b_eq,
            bounds=bounds,
            method="highs",
            options={"primal_feasibility_tolerance": 1e-9, "dual_feasibility_tolerance": 1e-9},
        )
        if not res.success or res.x is None:
            limit_hint = (
                f"；当前关口最大购电功率上限为 {config.load.max_grid_import_kw:.1f} kW，"
                "可能低于部分时段企业原始负荷且超出储能最大放电可削减能力"
                if config.load.max_grid_import_kw > 0
                else ""
            )
            raise DispatchError(
                f"第 {year} 年 LP 求解失败（状态码 {res.status}）：{res.message}{limit_hint}。"
                "请检查负荷曲线、最大购电功率上限、SOC 区间、功率与循环约束的可行性。"
            )
        raw_c = res.x[:n]
        ds_lp_sol = res.x[n : 2 * n]
        de_lp_sol = res.x[2 * n : 3 * n]
        raw_d = ds_lp_sol + de_lp_sol

    simultaneous_before = int(np.sum((raw_c > 1e-6) & (raw_d > 1e-6)))
    c, dis = _eliminate_simultaneous(raw_c, raw_d, rte)
    ds_pass = np.minimum(np.maximum(ds_lp_sol, 0.0), dis) if ds_lp_sol is not None else None
    de_pass = (dis - ds_pass) if ds_pass is not None else None

    soc_delta = eta_c * c - dis / eta_d
    soc_end = s_init + np.cumsum(soc_delta)
    soc_start_series = np.concatenate([[s_init], soc_end[:-1]])

    return _finalize_result(
        year=year,
        tariff_df=tariff_df,
        year_prices=year_prices,
        charge=c,
        discharge=dis,
        soc_end=soc_end,
        soc_start=soc_start_series,
        available_capacity_kwh=available_capacity_kwh,
        config=config,
        load_kw=load_arr,
        soc_settlement=0.0,
        extra={"simultaneous_intervals_solver_raw": float(simultaneous_before)},
        ds_direct=ds_pass,
        de_direct=de_pass,
    )


def simulate_year_rule(
    year: int,
    tariff_df: pd.DataFrame,
    year_prices: np.ndarray,
    config: SimulationConfig,
    available_capacity_kwh: float,
    *,
    load_kw: np.ndarray | None = None,
) -> YearDispatchResult:
    """规则策略（按时段标签低充高放 + 前瞻净价差门槛 + SOC/日循环/负荷防逆流/购电上限约束）。"""
    b = config.battery
    f = config.financial
    d = config.dispatch
    load_arr = _resolve_load_kw(config, tariff_df, load_kw)

    n = len(tariff_df)
    dt_h = d.interval_minutes / 60.0
    eta_c = b.charge_efficiency
    eta_d = b.discharge_efficiency
    rte = b.round_trip_efficiency

    e_min = b.min_soc * available_capacity_kwh
    e_max = b.max_soc * available_capacity_kwh
    s_init = b.initial_soc * available_capacity_kwh
    s = s_init
    p_max_energy = b.power_kw * dt_h
    day_budget_batt = d.max_cycles_per_day * b.nominal_capacity_kwh

    lookahead_steps = max(1, round(d.lookahead_hours * 60 / d.interval_minutes))
    # 周期边界（np.roll）使年末与年初首尾相接，与年度闭合假设一致
    future_max = year_prices.copy()
    past_min = year_prices.copy()
    for k in range(1, lookahead_steps + 1):
        future_max = np.maximum(future_max, np.roll(year_prices, -k))
        past_min = np.minimum(past_min, np.roll(year_prices, k))

    labels = tariff_df["period_type"].to_numpy()
    dates = tariff_df.index.date
    charge_set = set(d.charge_labels)
    discharge_set = set(d.discharge_labels)
    threshold = d.min_spread_threshold + f.wear_cost_yuan_per_kwh
    max_imp_kw = config.load.max_grid_import_kw if load_arr is not None else 0.0
    allow_export = config.load.allow_grid_export if load_arr is not None else False
    feed_in_p = config.load.feed_in_tariff_yuan_per_kwh if load_arr is not None else 0.0

    c_arr = np.zeros(n, dtype=float)
    d_arr = np.zeros(n, dtype=float)
    soc_end_arr = np.zeros(n, dtype=float)
    soc_start_arr = np.zeros(n, dtype=float)

    current_day = None
    day_batt_discharged = 0.0

    for t in range(n):
        if dates[t] != current_day:
            current_day = dates[t]
            day_batt_discharged = 0.0

        soc_start_arr[t] = s
        label = labels[t]
        c_t = 0.0
        d_t = 0.0

        if label in charge_set:
            # 单位电网侧放电的预期净价差：未来最高放电电价 - 当前充电成本（折算到每 kWh 电网放电）
            expected_margin = future_max[t] - year_prices[t] / rte
            if expected_margin >= threshold and s < e_max - 1e-12:
                charge_room_kwh = (
                    max(0.0, max_imp_kw * dt_h - load_arr[t] * dt_h) if max_imp_kw > 0.0 else p_max_energy
                )
                c_t = min(p_max_energy, (e_max - s) / eta_c, charge_room_kwh)
                c_t = max(0.0, c_t)
                s += eta_c * c_t

        elif label in discharge_set:
            # 当前放电电价相对过去低谷充电成本的净价差
            expected_margin = year_prices[t] - past_min[t] / rte
            remaining_budget = max(0.0, day_budget_batt - day_batt_discharged)
            if load_arr is None:
                load_dis_cap_kwh = p_max_energy
            elif allow_export and year_prices[t] >= feed_in_p - 1e-12:
                load_dis_cap_kwh = p_max_energy
            else:
                load_dis_cap_kwh = min(p_max_energy, load_arr[t] * dt_h)
            if expected_margin >= threshold and s > e_min + 1e-12 and remaining_budget > 1e-12:
                d_t = min(load_dis_cap_kwh, (s - e_min) * eta_d, remaining_budget * eta_d)
                d_t = max(0.0, d_t)
                s -= d_t / eta_d
                day_batt_discharged += d_t / eta_d

        c_arr[t] = c_t
        d_arr[t] = d_t
        soc_end_arr[t] = s

    # 年末 SOC 结算：将年末与年初的储能差额按谷段参考电价结算，避免把“吃掉初始库存电量”算作套利收益
    valley_mask = labels == "谷"
    ref_price = float(np.mean(year_prices[valley_mask])) if np.any(valley_mask) else float(np.min(year_prices))
    s_end = float(s)
    delta_s = s_end - s_init
    if delta_s < -1e-9:
        soc_settlement = -(abs(delta_s) / eta_c) * ref_price  # 补足缺口所需购电成本
    elif delta_s > 1e-9:
        soc_settlement = delta_s * eta_d * ref_price  # 富余库存放电变现价值
    else:
        soc_settlement = 0.0

    return _finalize_result(
        year=year,
        tariff_df=tariff_df,
        year_prices=year_prices,
        charge=c_arr,
        discharge=d_arr,
        soc_end=soc_end_arr,
        soc_start=soc_start_arr,
        available_capacity_kwh=available_capacity_kwh,
        config=config,
        load_kw=load_arr,
        soc_settlement=soc_settlement,
    )


def simulate_year_dispatch(
    year: int,
    tariff_df: pd.DataFrame,
    year_prices: np.ndarray,
    config: SimulationConfig,
    available_capacity_kwh: float,
    *,
    load_kw: np.ndarray | None = None,
) -> YearDispatchResult:
    """按配置中的策略分发到 LP 或规则仿真。"""
    strategy = config.dispatch.strategy
    if strategy == "lp":
        return simulate_year_lp(year, tariff_df, year_prices, config, available_capacity_kwh, load_kw=load_kw)
    if strategy == "rule":
        return simulate_year_rule(year, tariff_df, year_prices, config, available_capacity_kwh, load_kw=load_kw)
    raise DispatchError(f"未知调度策略：{strategy!r}")
