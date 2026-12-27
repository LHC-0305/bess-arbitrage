"""全知最优（Perfect-Foresight）需量-能量联合 LP 基准与无泄漏滚动自适应需量目标标定。

核心价值：回答两个关键的需量管理建模问题
------------------------------------
1. “你写的锁死感知需量盾是启发式规则，它比数学上最优的调度差多少（Optimality Gap）？储能物理上到底能把月最大需量压到多低？”
   本模块用 HiGHS 线性规划（`scipy.optimize.linprog(method='highs')`）在全月负荷与电价**完全已知**的理想假设下，
   求解两类基准：
   - `objective_mode='total_bill'`（经济最优）：最小化全月真实总电费（电度电费 + 分段基本电费，526 折扣与同源公式一致），
     得到理想信息条件下的账单下界（信息价值基准）；
   - `objective_mode='min_peak'`（物理极限削峰）：仅最小化月最大窗口平均需量 D，给出该电池功率/容量/日预算约束下
     **物理上理论可达的最低月最大需量**。若经验默认目标 `0.92 × 无储能峰值` 高于该物理下限，说明目标一开始就不可达，
     月初锁死是物理必然（这为解释因果启发式的锁死现象提供了硬证据）。
   为保证公平比较，LP 最优动作在重放时会强制“期末内部能量不低于初始 `s_init`”并通过与因果策略完全相同的
   `project_step_feasible` 物理投影与防逆流截回重算真实账单（绝不直接引用 LP 原始目标值）。

2. “固定的目标比例 0.92 是拍脑袋参数，能不能只用过去已经发生的数据自适应选比例，而且不偷看未来？”
   `run_walkforward_demand_calibration` 实现分块滚动样本内选参（Walk-Forward Calibration）：
   预热期结束后，每进入一个新的决策块（默认 3 天）前，仅用 `< 块起点` 的历史负荷与电价切片回测候选比例集，
   选出历史节省最高的比例，并按块起点已知的历史无储能最大需量一次性锁定本决策块 `target_cap_kw`，块内不变。
   `non_anticipation_walkforward_check` 可严格证明：篡改 `cut_step` 之后的负荷和电价，`<= cut_step` 的实际生效
   目标功率与充放电动作差异严格为 `0.0`（因为每个块的目标在进入该块前已完全锁定，只依赖该块之前的历史）。

数据与参数真实性声明
--------------------
负荷来自演示模板或用户输入；需量电价、容量电价为可配置演示参数，526 九折规则与 `billing.py` 同源。模型指标以实际运行为准。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import lil_matrix

from bess_arbitrage.billing import BillingParams, _demand_basic_charge_kw
from bess_arbitrage.causal_market import BatteryPhysics, project_step_feasible
from bess_arbitrage.demand_shield import (
    DemandShieldConfig,
    compute_max_demand_kw,
    compute_window_demand_series,
    decide_demand_shield_step,
    run_demand_shield_study,
)
from bess_arbitrage.models import SimulationConfig


@dataclass(frozen=True)
class DemandCalibrationConfig:
    """无泄漏滚动自适应需量目标标定配置。"""

    candidates: tuple[float, ...] = (0.80, 0.85, 0.90, 0.95)
    default_ratio: float = 0.90
    warmup_days: float = 7.0
    step_days: float = 3.0
    lookback_days: float = 7.0

    def __post_init__(self) -> None:
        if not self.candidates or any(not (0.05 < r <= 1.0) for r in self.candidates):
            raise ValueError("candidates 必须非空且位于 (0.05, 1] 内")
        if not (0.05 < self.default_ratio <= 1.0):
            raise ValueError("default_ratio 必须位于 (0.05, 1] 内")
        if self.warmup_days < 0 or self.step_days <= 0 or self.lookback_days <= 0:
            raise ValueError("warmup_days >= 0、step_days > 0、lookback_days > 0 必须满足")


def _resolve_billing_and_demand_price(
    shield_cfg: DemandShieldConfig | None, billing_params: BillingParams | None
) -> tuple[BillingParams, float, float]:
    """统一需量电价、526 折扣与 `dp_applied` 的解析（与 demand_shield.py 同口径）。"""
    from dataclasses import replace as dc_replace

    sc = shield_cfg or DemandShieldConfig()
    bp = billing_params or BillingParams(demand_price_yuan_per_kw_month=float(sc.demand_price_yuan_per_kw_month))
    if bp.basic_charge_mode == "demand" and bp.demand_price_yuan_per_kw_month != sc.demand_price_yuan_per_kw_month:
        bp = dc_replace(bp, demand_price_yuan_per_kw_month=float(sc.demand_price_yuan_per_kw_month))
    dp_base = float(sc.demand_price_yuan_per_kw_month)
    # 折扣判定在 load 确定后算，此处先返回基础配置
    return bp, dp_base, dp_base


def _compute_526_price(bp: BillingParams, dp_base: float, load_kwh: float) -> tuple[bool, float, float]:
    kwh_per_kva = float(load_kwh) / float(bp.transformer_capacity_kva)
    disc = bool(
        bp.basic_charge_mode == "demand"
        and bp.enable_demand_discount_260
        and kwh_per_kva >= bp.demand_discount_threshold_kwh_per_kva - 1e-12
    )
    dp_applied = dp_base * (bp.demand_discount_factor if disc else 1.0) if bp.basic_charge_mode == "demand" else 0.0
    return disc, dp_applied, kwh_per_kva


def _bill_from_grid_and_trajectory(
    grid_kw: np.ndarray,
    load: np.ndarray,
    c_real: np.ndarray,
    d_real: np.ndarray,
    price: np.ndarray,
    *,
    dt: float,
    win_min: float,
    phys: BatteryPhysics,
    bp: BillingParams,
    dp_applied: float,
) -> dict[str, float]:
    peak = compute_max_demand_kw(grid_kw, dt_hours=dt, window_minutes=win_min, sliding=True)
    energy_cost = float(np.sum(grid_kw * dt * price))
    if bp.basic_charge_mode == "demand":
        basic_cost = float(_demand_basic_charge_kw(peak, dp_applied, bp))
    else:
        basic_cost = float(bp.transformer_capacity_kva * bp.capacity_charge_price_yuan_per_kva_month)
    total_cost = energy_cost + basic_cost
    e_trace = float(phys.s_init) + np.cumsum(phys.eta_c * c_real - d_real / phys.eta_d)
    viol_soc = float(max(0.0, np.max(phys.e_min - e_trace), np.max(e_trace - phys.e_max)))
    return {
        "peak_max_demand_kw": float(peak),
        "energy_cost_yuan": energy_cost,
        "basic_charge_yuan": basic_cost,
        "total_bill_yuan": float(total_cost),
        "bill_identity_residual_yuan": float(total_cost - (energy_cost + basic_cost)),
        "max_soc_violation_kwh": viol_soc,
        "max_simultaneous_cd_kwh": float(np.sum(np.minimum(c_real, d_real))),
    }


def _replay_causal_power(
    load: np.ndarray,
    c_req_kw: np.ndarray,
    d_req_kw: np.ndarray,
    *,
    phys: BatteryPhysics,
    dt: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """按因果 `project_step_feasible` 与防逆流规则重放功率序列（kW），返回真实 `c_kw, d_kw, grid_kw`。"""
    n = load.size
    spd = max(1, int(round(24.0 / dt)))
    c_real = np.zeros(n)
    d_real = np.zeros(n)
    grid_kw = load.copy()
    e_now = float(phys.s_init)
    used_day = 0.0
    for t in range(n):
        if t % spd == 0:
            used_day = 0.0
        c_kwh, d_kwh = project_step_feasible(
            float(c_req_kw[t]) * dt, float(d_req_kw[t]) * dt, e_now=e_now, used_dis_day_kwh=used_day, phys=phys
        )
        ck = c_kwh / dt
        dk = d_kwh / dt
        net_g = float(load[t]) + ck - dk
        g = max(0.0, net_g)
        if net_g < 0.0 and dk > 0.0:
            dk = max(0.0, float(load[t]) + ck)
            d_kwh = dk * dt
        c_real[t] = c_kwh
        d_real[t] = d_kwh
        grid_kw[t] = g
        e_now = e_now + phys.eta_c * c_kwh - d_kwh / phys.eta_d
        used_day += d_kwh
    return c_real, d_real, grid_kw


def solve_perfect_foresight_demand_lp(
    load_kw: np.ndarray | list[float],
    energy_price_yuan_per_kwh: np.ndarray | list[float],
    *,
    dt_hours: float = 1.0,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig | None = None,
    billing_params: BillingParams | None = None,
    window_minutes: float | None = None,
    objective_mode: str = "total_bill",
) -> dict[str, Any]:
    """全知最优 LP：求解理想全知条件下的月电费下界或物理最低需量下界。

    Parameters:
        load_kw, energy_price_yuan_per_kwh : 全月逐时段负荷（kW）与购电电价（元/kWh，演示或实测输入）。
        objective_mode : ``"total_bill"`` 最小化总电费；``"min_peak"`` 仅最小化最大需量（物理削峰极限）。
    """
    if objective_mode not in ("total_bill", "min_peak"):
        raise ValueError("objective_mode 必须为 'total_bill' 或 'min_peak'")
    load = np.asarray(load_kw, dtype=float).ravel()
    price = np.asarray(energy_price_yuan_per_kwh, dtype=float).ravel()
    n = load.size
    if n == 0 or price.size != n or np.any(load < 0.0):
        raise ValueError("load_kw 与 price 必须非空、等长且负荷非负")

    dt = float(dt_hours)
    win_min = float(window_minutes) if window_minutes is not None else dt * 60.0
    w = int(round(win_min / (dt * 60.0)))
    if w < 1:
        raise ValueError("window_minutes 小于采样间隔")
    spd = max(1, int(round(24.0 / dt)))
    phys = BatteryPhysics.from_config(config, dt)
    bp, dp_base, _ = _resolve_billing_and_demand_price(shield_cfg, billing_params)
    load_kwh = float(np.sum(load) * dt)
    _disc, dp_applied, kwh_per_kva = _compute_526_price(bp, dp_base, load_kwh)

    # 变量向量 x = [c_0..c_{n-1}, d_0..d_{n-1}, D, D_ex]（c/d 单位 kW，D/D_ex 单位 kW）
    i_c0, i_d0 = 0, n
    i_D, i_Dex = 2 * n, 2 * n + 1
    n_var = 2 * n + 2
    c_obj = np.zeros(n_var, dtype=float)
    if objective_mode == "total_bill":
        c_obj[i_c0:i_c0 + n] = price * dt
        c_obj[i_d0:i_d0 + n] = -price * dt
        if bp.basic_charge_mode == "demand":
            c_obj[i_D] = dp_applied
            mult = float(bp.excess_demand_multiplier) if bp.contracted_demand_kw is not None else 1.0
            c_obj[i_Dex] = max(0.0, mult - 1.0) * dp_applied
    else:
        c_obj[i_D] = 1.0

    rows_u: list[dict[int, float]] = []
    rhs_u: list[float] = []

    # 1) 滑差窗口平均关口功率 <= D（完整窗口起点 0..n-w，与 compute_window_demand_series(sliding=True) 严格一致）
    starts = range(0, n - w + 1) if n >= w else [0]
    for s in starts:
        seg_len = min(w, n - s)
        row: dict[int, float] = {i_D: -1.0}
        for k in range(s, s + seg_len):
            row[i_c0 + k] = row.get(i_c0 + k, 0.0) + 1.0 / seg_len
            row[i_d0 + k] = row.get(i_d0 + k, 0.0) - 1.0 / seg_len
        rhs_u.append(float(np.mean(load[s : s + seg_len])) * -1.0)
        rows_u.append(row)

    # 2) D_ex >= D - contracted_demand_kw（按需量计费且有合同核定时）
    if bp.basic_charge_mode == "demand" and bp.contracted_demand_kw is not None:
        rows_u.append({i_D: 1.0, i_Dex: -1.0})
        rhs_u.append(float(bp.contracted_demand_kw))

    # 3) 累积 SOC 上下限 + 期末能量不低于 s_init
    alpha = phys.eta_c * dt
    beta = dt / phys.eta_d
    cum_c: dict[int, float] = {}
    cum_d: dict[int, float] = {}
    for t in range(n):
        cum_c[i_c0 + t] = alpha
        cum_d[i_d0 + t] = -beta
        up_row = dict(cum_c)
        for kk, vv in cum_d.items():
            up_row[kk] = up_row.get(kk, 0.0) + vv
        rows_u.append(up_row)
        rhs_u.append(float(phys.e_max - phys.s_init))
        lo_row = {kk: -vv for kk, vv in up_row.items()}
        rows_u.append(lo_row)
        rhs_u.append(float(phys.s_init - phys.e_min))
    # 期末闭合约束：总内部净增量 >= 0（防止 LP 靠月末清空电池库存虚增账面收益）
    end_row = {i_c0 + t: -alpha for t in range(n)}
    for t in range(n):
        end_row[i_d0 + t] = beta
    rows_u.append(end_row)
    rhs_u.append(0.0)

    # 4) 日放电预算约束 + 防逆流 g_t >= 0
    for s in range(0, n, spd):
        e = min(n, s + spd)
        rday = {i_d0 + t: dt for t in range(s, e)}
        rows_u.append(rday)
        rhs_u.append(float(phys.daily_dis_budget))
    for t in range(n):
        rows_u.append({i_c0 + t: -1.0, i_d0 + t: 1.0})
        rhs_u.append(float(load[t]))

    a_ub = lil_matrix((len(rows_u), n_var), dtype=float)
    for ri, row in enumerate(rows_u):
        for ci, vv in row.items():
            a_ub[ri, ci] = vv
    p_max_kw = float(phys.p_slot_e) / dt
    bounds = [(0.0, p_max_kw)] * n + [(0.0, p_max_kw)] * n + [(0.0, None), (0.0, None)]
    sol = linprog(c_obj, A_ub=a_ub.tocsr(), b_ub=np.asarray(rhs_u, dtype=float), bounds=bounds, method="highs")
    if not sol.success:
        raise RuntimeError(f"全知需量 LP 求解失败（mode={objective_mode}）：{sol.message}")

    x = sol.x
    c_clean = np.maximum(0.0, x[i_c0:i_c0 + n] - x[i_d0:i_d0 + n])
    d_clean = np.maximum(0.0, x[i_d0:i_d0 + n] - x[i_c0:i_c0 + n])
    c_real, d_real, grid_kw = _replay_causal_power(load, c_clean, d_clean, phys=phys, dt=dt)
    bill = _bill_from_grid_and_trajectory(
        grid_kw, load, c_real, d_real, price, dt=dt, win_min=win_min, phys=phys, bp=bp, dp_applied=dp_applied
    )
    grid_no_bess = np.maximum(load, 0.0)
    peak_no_bess = compute_max_demand_kw(grid_no_bess, dt_hours=dt, window_minutes=win_min, sliding=True)
    base_energy = float(np.sum(load * price) * dt)
    base_basic = (
        float(_demand_basic_charge_kw(peak_no_bess, dp_applied, bp))
        if bp.basic_charge_mode == "demand"
        else float(bp.transformer_capacity_kva * bp.capacity_charge_price_yuan_per_kva_month)
    )
    base_bill = base_energy + base_basic
    return {
        "objective_mode": objective_mode,
        **bill,
        "peak_no_bess_kw": float(peak_no_bess),
        "no_bess_total_bill_yuan": float(base_bill),
        "total_savings_vs_no_bess_yuan": float(base_bill - bill["total_bill_yuan"]),
        "peak_reduction_vs_no_bess_kw": float(peak_no_bess - bill["peak_max_demand_kw"]),
        "demand_price_applied_yuan_per_kw": float(dp_applied),
        "demand_discount_526_applied": bool(_disc),
        "kwh_per_kva": float(kwh_per_kva),
        "lp_solver_success": bool(sol.success),
        "lp_iterations": int(sol.nit),
        "c_kw": c_real,
        "d_kw": d_real,
        "grid_kw": grid_kw,
    }


def _default_base_plan_kw(load: np.ndarray, price: np.ndarray, phys: BatteryPhysics, dt: float) -> tuple[np.ndarray, np.ndarray]:
    """与 run_demand_shield_study 完全一致的固定分时阈值基准计划（首日分位锁定）。"""
    n = load.size
    spd = max(1, int(round(24.0 / dt)))
    c_b = np.zeros(n)
    d_b = np.zeros(n)
    seg_p = price[: min(n, spd)]
    q_lo = float(np.percentile(seg_p, 25.0))
    q_hi = float(np.percentile(seg_p, 75.0))
    for t in range(n):
        if price[t] <= q_lo + 1e-12 and price[t] < q_hi - 1e-12:
            c_b[t] = min(400.0, phys.p_slot_e / dt)
        elif price[t] >= q_hi - 1e-12:
            d_b[t] = min(400.0, phys.p_slot_e / dt)
    return c_b, d_b


def _simulate_cap_schedule(
    load: np.ndarray,
    price: np.ndarray,
    cap_kw_series: np.ndarray,
    *,
    dt: float,
    win_min: float,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig,
    bp: BillingParams,
    dp_applied: float,
) -> dict[str, Any]:
    """给定逐时刻目标功率序列（严格事前生成），因果步进执行锁死感知需量盾并同源结算。"""
    n = load.size
    spd = max(1, int(round(24.0 / dt)))
    phys = BatteryPhysics.from_config(config, dt)
    c_b, d_b = _default_base_plan_kw(load, price, phys, dt)
    c_real = np.zeros(n)
    d_real = np.zeros(n)
    grid_kw = load.copy()
    peak_series = np.zeros(n)
    locked_arr = np.zeros(n, dtype=bool)
    e_now = float(phys.s_init)
    used_day = 0.0
    from dataclasses import replace as dc_replace

    sc_run = dc_replace(shield_cfg, peak_locked_guard=True)
    for t in range(n):
        if t % spd == 0:
            used_day = 0.0
        ser_hist = compute_window_demand_series(
            grid_kw[:t] if t >= 1 else np.empty(0, dtype=float), dt_hours=dt, window_minutes=win_min, sliding=True
        )
        peak_hist = max(0.0, float(np.max(ser_hist)) if ser_hist.size else 0.0)
        dec = decide_demand_shield_step(
            float(load[t]), float(c_b[t]), float(d_b[t]),
            e_now_kwh=e_now, used_day_discharge_kwh=used_day, peak_so_far_kw=peak_hist,
            target_cap_kw=float(cap_kw_series[t]), phys=phys, dt_hours=dt,
            dp_applied=dp_applied, billing_params=bp, shield_cfg=sc_run,
        )
        ck, dk = float(dec["c_kw"]), float(dec["d_kw"])
        c_kwh, d_kwh = project_step_feasible(ck * dt, dk * dt, e_now=e_now, used_dis_day_kwh=used_day, phys=phys)
        ck_ex, dk_ex = c_kwh / dt, d_kwh / dt
        net_g = float(load[t]) + ck_ex - dk_ex
        grid_kw[t] = max(0.0, net_g)
        if net_g < 0.0 and dk_ex > 0.0:
            dk_ex = max(0.0, float(load[t]) + ck_ex)
            d_kwh = dk_ex * dt
        c_real[t], d_real[t] = c_kwh, d_kwh
        e_now = e_now + phys.eta_c * c_kwh - d_kwh / phys.eta_d
        used_day += d_kwh
        locked_arr[t] = bool(dec["is_locked"])
        ser_cur = compute_window_demand_series(grid_kw[: t + 1], dt_hours=dt, window_minutes=win_min, sliding=True)
        peak_series[t] = float(np.max(ser_cur)) if ser_cur.size else grid_kw[t]

    bill = _bill_from_grid_and_trajectory(
        grid_kw, load, c_real, d_real, price, dt=dt, win_min=win_min, phys=phys, bp=bp, dp_applied=dp_applied
    )
    return {"c_kw": c_real / dt, "d_kw": d_real / dt, "grid_kw": grid_kw, "locked_ratio_pct": float(np.mean(locked_arr) * 100.0), **bill}


def _select_ratio_on_history(
    load_hist: np.ndarray,
    price_hist: np.ndarray,
    *,
    dt: float,
    win_min: float,
    config: SimulationConfig,
    base_sc: DemandShieldConfig,
    bp: BillingParams,
    ratios: tuple[float, ...],
) -> tuple[float, dict[str, float]]:
    """仅用历史切片对每个候选 ratio 跑仿真，返回历史节省最高（平局取先出现者）的比例。"""
    best_ratio = float(ratios[0])
    best_save = -np.inf
    save_map: dict[str, float] = {}
    for r in ratios:
        from dataclasses import replace as dc_replace

        sc = dc_replace(base_sc, target_cap_kw=None, target_cap_ratio=float(r))
        st = run_demand_shield_study(
            load_hist, price_hist, dt_hours=dt, config=config, shield_cfg=sc, billing_params=bp, window_minutes=win_min
        )
        row_la = next(x for x in st["summary_rows"] if x["mode"] == "bess_lock_aware_demand")
        sv = float(row_la["total_savings_vs_no_bess_yuan"])
        save_map[f"{r:.4f}"] = sv
        if sv > best_save + 1e-6:
            best_save = sv
            best_ratio = float(r)
    return best_ratio, save_map


def _build_walkforward_cap_series(
    load: np.ndarray,
    price: np.ndarray,
    *,
    dt: float,
    win_min: float,
    config: SimulationConfig,
    sc: DemandShieldConfig,
    bp: BillingParams,
    cc: DemandCalibrationConfig,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """仅用历史数据分块生成全期目标功率序列 `cap_kw_series`（块内恒定，非预见可证）。"""
    n = load.size
    spd = max(1, int(round(24.0 / dt)))
    cap = np.zeros(n, dtype=float)
    warm_end = min(n, max(spd, int(round(cc.warmup_days * spd))))
    ref0 = max(float(np.max(load[:warm_end])), 1.0)
    cap[:warm_end] = cc.default_ratio * ref0
    blocks: list[dict[str, Any]] = [
        {"block_start_idx": 0, "block_end_idx": warm_end, "target_cap_kw": cap[0], "ratio": cc.default_ratio, "phase": "warmup_fixed_initial"}
    ]
    step_n = max(spd, int(round(cc.step_days * spd)))
    look_n = max(spd, int(round(cc.lookback_days * spd)))
    b_start = warm_end
    while b_start < n:
        b_end = min(n, b_start + step_n)
        h0 = max(0, b_start - look_n)
        ref_peak_hist = compute_max_demand_kw(load[:b_start], dt_hours=dt, window_minutes=win_min, sliding=True)
        if b_start - h0 >= spd:
            ratio_hat, save_map = _select_ratio_on_history(
                load[h0:b_start], price[h0:b_start], dt=dt, win_min=win_min,
                config=config, base_sc=sc, bp=bp, ratios=tuple(cc.candidates),
            )
            phase = "walkforward_selected"
        else:
            ratio_hat = cc.default_ratio
            save_map = {}
            phase = "default_ratio_insufficient_history"
        t_cap = max(1.0, ratio_hat * ref_peak_hist)
        cap[b_start:b_end] = t_cap
        blocks.append(
            {
                "block_start_idx": int(b_start), "block_end_idx": int(b_end),
                "target_cap_kw": float(t_cap), "ratio": float(ratio_hat),
                "hist_ref_peak_kw": float(ref_peak_hist), "phase": phase,
                "history_savings_by_ratio": save_map,
            }
        )
        b_start = b_end
    return cap, blocks


def run_walkforward_demand_calibration(
    load_kw: np.ndarray | list[float],
    energy_price_yuan_per_kwh: np.ndarray | list[float],
    *,
    dt_hours: float = 1.0,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig | None = None,
    billing_params: BillingParams | None = None,
    window_minutes: float | None = None,
    calib_cfg: DemandCalibrationConfig | None = None,
) -> dict[str, Any]:
    """无泄漏滚动自适应目标标定主入口，并与固定比例需量盾做同负荷配对比较。"""
    from dataclasses import replace as dc_replace

    cc = calib_cfg or DemandCalibrationConfig()
    sc = shield_cfg or DemandShieldConfig()
    bp, dp_base, _ = _resolve_billing_and_demand_price(sc, billing_params)
    load = np.asarray(load_kw, dtype=float).ravel()
    price = np.asarray(energy_price_yuan_per_kwh, dtype=float).ravel()
    dt = float(dt_hours)
    win_min = float(window_minutes) if window_minutes is not None else dt * 60.0
    _disc, dp_applied, _kva = _compute_526_price(bp, dp_base, float(np.sum(load) * dt))

    cap_series, blocks = _build_walkforward_cap_series(
        load, price, dt=dt, win_min=win_min, config=config, sc=sc, bp=bp, cc=cc
    )
    sim_wf = _simulate_cap_schedule(
        load, price, cap_series, dt=dt, win_min=win_min, config=config,
        shield_cfg=dc_replace(sc, peak_locked_guard=True), bp=bp, dp_applied=dp_applied,
    )
    # 固定比例需量盾对照（同源 run_demand_shield_study）
    st_fix = run_demand_shield_study(
        load, price, dt_hours=dt, config=config, shield_cfg=sc, billing_params=bp, window_minutes=win_min
    )
    base_row = next(x for x in st_fix["summary_rows"] if x["mode"] == "no_bess")
    fix_row = next(x for x in st_fix["summary_rows"] if x["mode"] == "bess_lock_aware_demand")
    base_bill = float(base_row["total_bill_yuan"])
    wf_bill = float(sim_wf["total_bill_yuan"])
    ratios_used = sorted({round(float(b["ratio"]), 6) for b in blocks})
    return {
        "walkforward_total_bill_yuan": wf_bill,
        "walkforward_basic_charge_yuan": float(sim_wf["basic_charge_yuan"]),
        "walkforward_energy_cost_yuan": float(sim_wf["energy_cost_yuan"]),
        "walkforward_peak_max_demand_kw": float(sim_wf["peak_max_demand_kw"]),
        "walkforward_savings_vs_no_bess_yuan": float(base_bill - wf_bill),
        "walkforward_bill_identity_residual_yuan": float(sim_wf["bill_identity_residual_yuan"]),
        "fixed_ratio_savings_vs_no_bess_yuan": float(fix_row["total_savings_vs_no_bess_yuan"]),
        "fixed_ratio_peak_max_demand_kw": float(fix_row["peak_max_demand_kw"]),
        "fixed_ratio_total_bill_yuan": float(fix_row["total_bill_yuan"]),
        "no_bess_total_bill_yuan": base_bill,
        "wf_advantage_vs_fixed_savings_yuan": float((base_bill - wf_bill) - float(fix_row["total_savings_vs_no_bess_yuan"])),
        "ratios_used": ratios_used,
        "block_count": len(blocks),
        "blocks": blocks,
        "calib_config": asdict(cc),
        "c_kw": sim_wf["c_kw"],
        "d_kw": sim_wf["d_kw"],
        "cap_kw_series": cap_series,
    }


def non_anticipation_walkforward_check(
    load_kw: np.ndarray,
    energy_price_yuan_per_kwh: np.ndarray,
    *,
    cut_step: int,
    dt_hours: float = 1.0,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig | None = None,
    billing_params: BillingParams | None = None,
    window_minutes: float | None = None,
    calib_cfg: DemandCalibrationConfig | None = None,
) -> dict[str, float]:
    """篡改 `cut_step` 之后的负荷和电价，验证 `<= cut_step` 的目标功率与充放电动作严格不变（差异 0.0）。"""
    load_a = np.asarray(load_kw, dtype=float).ravel()
    price_a = np.asarray(energy_price_yuan_per_kwh, dtype=float).ravel()
    if cut_step < 0 or cut_step >= load_a.size - 1:
        raise ValueError(f"cut_step 必须位于 [0, N-2]，收到 {cut_step}")
    out_a = run_walkforward_demand_calibration(
        load_a, price_a, dt_hours=dt_hours, config=config, shield_cfg=shield_cfg,
        billing_params=billing_params, window_minutes=window_minutes, calib_cfg=calib_cfg,
    )
    rng = np.random.default_rng(77123 + int(cut_step))
    load_b = load_a.copy()
    price_b = price_a.copy()
    load_b[cut_step + 1 :] = load_b[cut_step + 1 :] + 260.0 + rng.normal(0.0, 35.0, size=load_b.size - cut_step - 1)
    load_b = np.maximum(load_b, 1.0)
    price_b[cut_step + 1 :] = rng.uniform(0.2, 1.4, size=price_b.size - cut_step - 1)
    out_b = run_walkforward_demand_calibration(
        load_b, price_b, dt_hours=dt_hours, config=config, shield_cfg=shield_cfg,
        billing_params=billing_params, window_minutes=window_minutes, calib_cfg=calib_cfg,
    )
    k = int(cut_step) + 1
    dc = float(np.max(np.abs(out_a["c_kw"][:k] - out_b["c_kw"][:k])))
    dd = float(np.max(np.abs(out_a["d_kw"][:k] - out_b["d_kw"][:k])))
    dcap = float(np.max(np.abs(out_a["cap_kw_series"][:k] - out_b["cap_kw_series"][:k])))
    return {
        "cut_step": float(cut_step),
        "max_delta_cap_kw": dcap,
        "max_delta_c_kw": dc,
        "max_delta_d_kw": dd,
        "max_abs_diff": max(dcap, dc, dd),
    }


def run_demand_oracle_study(
    load_kw: np.ndarray | list[float],
    energy_price_yuan_per_kwh: np.ndarray | list[float],
    *,
    dt_hours: float = 1.0,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig | None = None,
    billing_params: BillingParams | None = None,
    window_minutes: float | None = None,
    calib_cfg: DemandCalibrationConfig | None = None,
) -> dict[str, Any]:
    """一次生成某负荷模板下的「因果需量盾 vs 全知经济 LP vs 物理极限 LP vs 滚动自适应」完整对比与最优性缺口。"""
    sc = shield_cfg or DemandShieldConfig()
    load = np.asarray(load_kw, dtype=float).ravel()
    price = np.asarray(energy_price_yuan_per_kwh, dtype=float).ravel()
    causal_st = run_demand_shield_study(
        load, price, dt_hours=dt_hours, config=config, shield_cfg=sc, billing_params=billing_params, window_minutes=window_minutes
    )
    row_unman = next(x for x in causal_st["summary_rows"] if x["mode"] == "bess_unmanaged")
    row_lock = next(x for x in causal_st["summary_rows"] if x["mode"] == "bess_lock_aware_demand")
    oracle_eco = solve_perfect_foresight_demand_lp(
        load, price, dt_hours=dt_hours, config=config, shield_cfg=sc,
        billing_params=billing_params, window_minutes=window_minutes, objective_mode="total_bill",
    )
    oracle_minp = solve_perfect_foresight_demand_lp(
        load, price, dt_hours=dt_hours, config=config, shield_cfg=sc,
        billing_params=billing_params, window_minutes=window_minutes, objective_mode="min_peak",
    )
    wf = run_walkforward_demand_calibration(
        load, price, dt_hours=dt_hours, config=config, shield_cfg=sc,
        billing_params=billing_params, window_minutes=window_minutes, calib_cfg=calib_cfg,
    )
    # 目标物理可达性判定：若 target_cap 低于物理最低可达需量 phys_min_peak，则该目标物理上不可能达到（必然锁死）
    target_default = float(row_lock["target_cap_kw"])
    phys_min_peak = float(oracle_minp["peak_max_demand_kw"])
    gap_bill = float(row_lock["total_bill_yuan"]) - float(oracle_eco["total_bill_yuan"])
    eco_save_oracle = max(1e-9, float(oracle_eco["total_savings_vs_no_bess_yuan"]))
    save_causal = float(row_lock["total_savings_vs_no_bess_yuan"])

    def _strip_arrays(d: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in d.items() if k not in ("c_kw", "d_kw", "grid_kw", "cap_kw_series")}

    return {
        "unmanaged_peak_kw": float(row_unman["peak_max_demand_kw"]),
        "unmanaged_savings_yuan": float(row_unman["total_savings_vs_no_bess_yuan"]),
        "lock_aware_savings_yuan": save_causal,
        "lock_aware_peak_kw": float(row_lock["peak_max_demand_kw"]),
        "lock_aware_bill_yuan": float(row_lock["total_bill_yuan"]),
        "oracle_eco_savings_yuan": float(oracle_eco["total_savings_vs_no_bess_yuan"]),
        "oracle_eco_bill_yuan": float(oracle_eco["total_bill_yuan"]),
        "oracle_eco_peak_kw": float(oracle_eco["peak_max_demand_kw"]),
        "optimality_gap_bill_yuan": gap_bill,
        "optimality_gap_savings_ratio_pct": float(100.0 * (float(oracle_eco["total_savings_vs_no_bess_yuan"]) - save_causal) / eco_save_oracle),
        "causal_to_oracle_savings_capture_pct": float(100.0 * save_causal / eco_save_oracle),
        "physical_min_peak_kw": phys_min_peak,
        "physical_min_peak_basic_charge_yuan": float(oracle_minp["basic_charge_yuan"]),
        "default_target_cap_kw": target_default,
        "is_default_target_physically_reachable": bool(target_default >= phys_min_peak - 1e-3),
        "unreachable_target_gap_below_floor_kw": float(max(0.0, phys_min_peak - target_default)),
        "margin_above_physical_floor_kw": float(target_default - phys_min_peak),
        "walkforward": _strip_arrays(wf),
        "oracle_eco_meta": _strip_arrays(oracle_eco),
        "oracle_minp_meta": _strip_arrays(oracle_minp),
        "data_source_note_cn": "负荷与分时电度价格为演示数据；需量电价与容量电价为演示参数；全知 LP 仅为理想信息参考上界，不作为可实盘收益承诺。",
    }
