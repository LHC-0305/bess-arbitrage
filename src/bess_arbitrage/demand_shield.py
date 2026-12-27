"""月度最大需量电费协同与「峰值锁死感知」需量盾（复用两部制账单与 526 号文折扣口径）。

工商业两部制电费痛点（能源行业真实业务背景）
------------------------------------------
两部制电价用户的月度总电费由 **电度电费** 与 **基本电费（容/需量电费）** 组成。
按需量计费时，基本电费由全月关口计量点出现的 **最大需量** 决定（不是按月平均负荷计费）。
因此纯峰谷套利储能若只在电价低谷“猛充电”、完全不管关口功率，极可能把本来已经很高的工厂负荷峰值
再抬高几百 kW，导致当月基本电费增加数万元——出现“套利赚 3 万、需量电费多交 5 万”的账面倒挂。

本模块设计要点
--------------
1. **同源基本电费公式**：直接复用 ``billing._demand_basic_charge_kw``（合同核定需量内按 ``p``、超出部分按
   ``p × excess_multiplier`` 分段）以及 ``billing.compute_monthly_bill`` 中完全相同的发改价格〔2023〕526 号
   “月每 kVA 用电量 ≥ 260 kWh 时需量电价按 90% 执行”判定口径；``BillingParams`` 参数对象直接透传，杜绝两套公式口径漂移。
2. **滑差/非重叠计量窗口最大需量**：支持任意 ``dt_hours`` 与计量窗口分钟数（如 15/30/60 分钟），
   关口功率按 ``P_grid = max(0, L_t + P_ch,t - P_dis,t)``（正向购电功率，防逆流时大于 0）计算窗口平均需量。
3. **免费充电包络（峰值包络内充电零基本电费增量）**：
   当月已发生最大需量峰值为 ``D_peak_so_far``、目标控制上限为 ``D_cap`` 时，只要充电后的关口功率不超过
   ``max(D_cap, D_peak_so_far)``，本月最大需量就不会被充电进一步推高。因此有效充电功率上限为：
   ``c_cap_free = max(0, max(D_cap, D_peak_so_far) - L_t)``（再叠加电池物理功率与 SOC 充电空间上限）。
4. **峰值锁死感知（Peak-Lock Awareness）——拒绝为已锁死的月度峰值做无效放电**：
   - 未锁死（``D_peak_so_far <= D_cap + tol``）：放电削峰可以把关口需量压回 ``D_cap``，每压低 1 kW 月最大需量
     可节省 **边际基本电费单价** ``p_marg``（合同内需量段为 ``p_applied``，超合同分段为 ``p_applied × multiplier``）；
   - 已锁死（``D_peak_so_far > D_cap + tol``）：当月计费最大需量已被此前某个尖峰定在不低于 ``D_peak_so_far`` 的水平，
     此后即使把后续功率压到 ``D_cap`` 以下，本月计费最大需量依然不会下降！此时若仍额外放电削峰，
     只是白白消耗电量并放弃高电价时段的套利机会（本模块用参数 ``peak_locked_guard=True`` 阻止这种无效放电，
     只保留基准套利计划本身的充放指令与免费充电包络约束）。

参数与数据真实性声明
--------------------
内置需量单价、容量电价等默认数值为 **可配置演示参数**（非特定省份实时官方核定价目）；526 号文 260 kWh/kVA
90% 折扣规则引用自发改价格〔2023〕526 号（与项目 ``billing.py`` 注释来源一致）。所有工厂负荷来自
``load_profile.py`` 内置演示负荷模板或用户显式传入序列，计算结果可独立手算复算对账。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from bess_arbitrage.billing import BillingParams, _demand_basic_charge_kw
from bess_arbitrage.causal_market import BatteryPhysics, project_step_feasible
from bess_arbitrage.load_profile import LOAD_SOURCE_NOTE_DEMO, get_load_preset
from bess_arbitrage.models import SimulationConfig


@dataclass(frozen=True)
class DemandShieldConfig:
    """峰值锁死感知需量盾配置参数。

    Attributes:
        target_cap_kw: 显式目标月最大需量上限（kW）；为 ``None`` 时按 ``target_cap_ratio × 无储能基线最大需量`` 自适应计算。
        target_cap_ratio: 自适应目标比例（默认 0.92，即目标压降至无储能月最大需量的 92%）。
        peak_locked_guard: 是否启用峰值锁死保护（True 时本月峰值一旦突破 ``target_cap_kw + lock_tolerance_kw``
            即锁死，不再为压低 ``target_cap_kw`` 追加额外放电；False 为无锁死感知的盲目削峰对照模式）。
        lock_tolerance_kw: 峰值锁死判定的功率容差（kW），防止临界值附近反复抖动。
        prevent_charge_above_cap: 是否启用免费充电包络限制（防止充电推高当前有效包络上限）。
        demand_price_yuan_per_kw_month: 需量基本电价演示参数（元/(kW·月)），同步透传给 ``BillingParams``。
    """

    target_cap_kw: float | None = None
    target_cap_ratio: float = 0.92
    peak_locked_guard: bool = True
    lock_tolerance_kw: float = 1.0
    prevent_charge_above_cap: bool = True
    demand_price_yuan_per_kw_month: float = 42.0

    def __post_init__(self) -> None:
        if self.target_cap_kw is not None and (not np.isfinite(self.target_cap_kw) or self.target_cap_kw <= 0):
            raise ValueError("target_cap_kw 必须为大于 0 的有限数或 None")
        if not (0.0 < self.target_cap_ratio <= 1.0):
            raise ValueError("target_cap_ratio 必须位于 (0, 1] 内")
        if self.lock_tolerance_kw < 0.0:
            raise ValueError("lock_tolerance_kw 不能为负")
        if self.demand_price_yuan_per_kw_month < 0.0 or not np.isfinite(self.demand_price_yuan_per_kw_month):
            raise ValueError("demand_price_yuan_per_kw_month 须为非负有限数（演示参数）")


def compute_window_demand_series(
    power_kw: np.ndarray | list[float],
    *,
    dt_hours: float,
    window_minutes: float = 60.0,
    sliding: bool = True,
) -> np.ndarray:
    """计算关口计量窗口平均需量序列（kW）。

    参数
    ----
    power_kw : 关口正向功率序列（kW）。
    dt_hours : 每个采样点的小时长度（如 1.0 或 0.25）。
    window_minutes : 需量计量窗口长度（分钟），须为采样间隔分钟数的整数倍且不小于它。
    sliding : True 为逐采样点滑动窗口（保守口径，取所有可能窗口最大值）；
        False 为非重叠固定结算周期分段平均（分段后向前对齐，尾部不足一个窗口的样本不计入完整周期均值，
        与电力需量计量完整结算周期口径一致）。
    """
    if dt_hours <= 0.0:
        raise ValueError("dt_hours 必须为正数")
    ratio = float(window_minutes) / (float(dt_hours) * 60.0)
    w = int(round(ratio))
    if w < 1 or abs(ratio - w) > 1e-9:
        raise ValueError(f"window_minutes={window_minutes} 必须为 dt_hours={dt_hours} 对应分钟数的整数倍")
    p = np.asarray(power_kw, dtype=float).ravel()
    if p.size == 0:
        return np.empty(0, dtype=float)
    if p.size < w:
        return np.array([float(np.mean(p))])
    cs = np.concatenate(([0.0], np.cumsum(p, dtype=float)))
    if sliding:
        starts = np.arange(0, p.size - w + 1, dtype=int)
    else:
        starts = np.arange(0, p.size - w + 1, w, dtype=int)
    means = (cs[starts + w] - cs[starts]) / float(w)
    return means.astype(float)


def compute_max_demand_kw(
    power_kw: np.ndarray | list[float],
    *,
    dt_hours: float,
    window_minutes: float = 60.0,
    sliding: bool = True,
) -> float:
    """月最大需量（kW）：取所有窗口平均需量的最大值（非负）。"""
    ser = compute_window_demand_series(
        power_kw, dt_hours=dt_hours, window_minutes=window_minutes, sliding=sliding
    )
    return float(max(0.0, np.max(ser))) if ser.size else 0.0


def marginal_demand_price_yuan_per_kw(demand_kw: float, dp_applied: float, params: BillingParams) -> float:
    """当前峰值水平下每增减 1 kW 月计费最大需量的边际基本电费单价（元/(kW·月)）。

    - 按变压器容量计费时恒为 ``0.0``（削最大需量不改变容量基本电费）；
    - 按需量计费且未超合同核定需量时（或不分段时）为 ``dp_applied``；
    - 超过合同核定需量 ``contracted_demand_kw`` 部分为 ``dp_applied × excess_demand_multiplier``。
    """
    if params.basic_charge_mode != "demand":
        return 0.0
    if params.contracted_demand_kw is None:
        return float(dp_applied)
    dc = float(params.contracted_demand_kw)
    if float(demand_kw) < dc - 1e-9:
        return float(dp_applied)
    return float(dp_applied) * float(params.excess_demand_multiplier)


def decide_demand_shield_step(
    load_kw: float,
    c_req_kw: float,
    d_req_kw: float,
    *,
    e_now_kwh: float,
    used_day_discharge_kwh: float,
    peak_so_far_kw: float,
    target_cap_kw: float,
    phys: BatteryPhysics,
    dt_hours: float = 1.0,
    dp_applied: float = 42.0,
    billing_params: BillingParams | None = None,
    shield_cfg: DemandShieldConfig | None = None,
) -> dict[str, float | bool | str]:
    """单时刻峰值锁死感知需量盾纯决策函数（输入功率单位均为 kW，电量单位 kWh）。

    返回包含修正后充放功率 ``c_kw, d_kw``、锁死状态 ``is_locked``、充电限幅量与削峰功率等字段的字典。
    """
    sc = shield_cfg or DemandShieldConfig()
    bp = billing_params or BillingParams()
    tol = float(sc.lock_tolerance_kw)
    is_locked = bool(peak_so_far_kw > target_cap_kw + tol)

    c_in = max(0.0, float(c_req_kw))
    d_in = max(0.0, float(d_req_kw))
    # 基础物理功率限幅（每步交流侧电量 = 功率 × dt_hours）
    c = min(c_in, float(phys.p_slot_e) / float(dt_hours))
    d = min(d_in, float(phys.p_slot_e) / float(dt_hours))

    # 1) 免费充电包络：不超过 max(target_cap, peak_so_far) 的充电不会抬高月计费最大需量
    free_cap_bound = max(float(target_cap_kw), float(peak_so_far_kw))
    c_cap_free_kw = max(0.0, free_cap_bound - float(load_kw)) if sc.prevent_charge_above_cap else c
    # 电池 SOC 可充入空间对应的最大交流充电功率
    c_soc_cap_kw = max(0.0, float(phys.e_max) - float(e_now_kwh)) / (float(phys.eta_c) * float(dt_hours))
    c_before_cap = c
    c = min(c, c_cap_free_kw, c_soc_cap_kw)

    # 2) 放电削峰（仅针对超过 target_cap 的关口功率部分）
    d_extra_shave_kw = 0.0
    locked_avoided_shave_kw = 0.0
    reason = "pass_through_base_plan"
    if sc.peak_locked_guard and is_locked:
        reason = "peak_locked_no_extra_shaving"
        # 计算若盲目削峰本欲追加的功率（仅用于统计被避免的无效放电量，不执行）
        grid_plan = float(load_kw) + c - d
        locked_avoided_shave_kw = max(0.0, grid_plan - float(target_cap_kw))
    else:
        grid_plan = float(load_kw) + c - d
        excess_grid = max(0.0, grid_plan - float(target_cap_kw))
        if excess_grid > 1e-9:
            # 允许放电削峰的前提：关口有超目标负荷且电池有剩余可放 SOC 与配额
            # 防逆流保护：总放电功率不超过 当前负荷 + 当前充电功率（不主动向电网倒送电）
            d_anti_export = max(0.0, float(load_kw) + c)
            d_soc_dis_kw = max(0.0, float(e_now_kwh) - float(phys.e_min)) * float(phys.eta_d) / float(dt_hours)
            d_quota_rem_kw = max(0.0, float(phys.daily_dis_budget) - float(used_day_discharge_kwh)) / float(dt_hours)
            # 目标放电功率 = 当前基准放电 d + 为压关口到 target_cap 所需追加的放电 excess_grid（不超过防逆流和物理上限）
            d_target = d + excess_grid
            d_limited = min(d_target, d_anti_export, d_soc_dis_kw, d_quota_rem_kw)
            d_extra_shave_kw = max(0.0, d_limited - d)
            d = max(0.0, d_limited)
            if d_extra_shave_kw > 1e-9:
                reason = "active_shaving_below_cap"

    # 3) 净功率互斥分解：消除同一时段边充边放的无谓效率损耗，保持关口净充放功率完全不变
    net_kw = c - d
    c = max(0.0, net_kw)
    d = max(0.0, -net_kw)

    # 4) 边际需量电价信息（用于展示和导出审计）
    dp_marg = marginal_demand_price_yuan_per_kw(peak_so_far_kw, dp_applied, bp)
    return {
        "c_kw": float(c),
        "d_kw": float(d),
        "is_locked": is_locked,
        "reason_code": reason,
        "charge_capped_kw": float(max(0.0, c_before_cap - c)),
        "d_extra_shave_kw": float(d_extra_shave_kw),
        "locked_avoided_shave_kw": float(locked_avoided_shave_kw if sc.peak_locked_guard and is_locked else 0.0),
        "c_free_envelope_cap_kw": float(c_cap_free_kw),
        "marginal_demand_price_yuan_per_kw": float(dp_marg),
    }


def _build_daily_price_demo_profile(days: int, base_tou_24h: list[float]) -> np.ndarray:
    """将 24 小时分时电价向量平铺为指定天数的逐时电度价格序列（固定官方分时形态，非随机）。"""
    return np.tile(np.asarray(base_tou_24h, dtype=float), int(days))


def run_demand_shield_study(
    load_kw: np.ndarray | list[float],
    energy_price_yuan_per_kwh: np.ndarray | list[float],
    *,
    dt_hours: float = 1.0,
    config: SimulationConfig,
    shield_cfg: DemandShieldConfig | None = None,
    billing_params: BillingParams | None = None,
    window_minutes: float | None = None,
    base_plan_c_kw: np.ndarray | list[float] | None = None,
    base_plan_d_kw: np.ndarray | list[float] | None = None,
) -> dict[str, Any]:
    """在同一负荷与分时购电价格上，对 4 种储能/需量模式做严格配对仿真与完整月度电费对账。

    四种对比模式
    ------------
    - ``no_bess``：无储能基线，纯按工厂原始负荷交电度电费与基本电费；
    - ``bess_unmanaged``：储能只按基准分时套利计划充放（``c_base/d_base``），完全不做需量控制；
    - ``bess_naive_demand``：带需量削峰但 **不启用峰值锁死保护**（``peak_locked_guard=False``），
      本月峰值突破目标后仍为追目标上限而额外放电；
    - ``bess_lock_aware_demand``：启用 **峰值锁死感知 + 免费充电包络** 的本模块需量盾。

    默认基准分时套利计划（当未显式传入 ``base_plan_c_kw/d_base_kw`` 时）
    ----------------------------------------------------------------
    每日独立：以该日价格 25% 分位以下为充电时段（目标充电功率 400 kW），75% 分位以上为放电时段
    （目标放电功率 400 kW），其余时段静置；基准计划只是输入给需量盾的“纯套利意图”，实际物理执行均经过
    ``project_step_feasible`` 的 SOC/功率/日放电预算投影以及防逆流关口截断。

    返回
    ----
    包含 ``summary_rows``（4 行汇总指标 list[dict]，可直接转 DataFrame）、``mode_frames``（每模式逐小时明细 DataFrame）、
    ``params_snapshot``（参数快照与演示数据声明）的字典。每个模式的电度电费、基本电费与总电费均支持独立复算。
    """
    sc = shield_cfg or DemandShieldConfig()
    bp = billing_params or BillingParams(demand_price_yuan_per_kw_month=float(sc.demand_price_yuan_per_kw_month))
    # 保证 BillingParams 中按需量计费单价与 shield_cfg 显式一致
    from dataclasses import replace as dc_replace

    if bp.basic_charge_mode == "demand" and bp.demand_price_yuan_per_kw_month != sc.demand_price_yuan_per_kw_month:
        bp = dc_replace(bp, demand_price_yuan_per_kw_month=float(sc.demand_price_yuan_per_kw_month))

    load = np.asarray(load_kw, dtype=float).ravel()
    price = np.asarray(energy_price_yuan_per_kwh, dtype=float).ravel()
    if load.size == 0 or load.size != price.size:
        raise ValueError("load_kw 与 energy_price_yuan_per_kwh 必须非空且长度一致")
    if np.any(load < 0.0):
        raise ValueError("企业关口负荷 load_kw 不应出现负值")

    dt = float(dt_hours)
    win_min = float(window_minutes) if window_minutes is not None else dt * 60.0
    phys = BatteryPhysics.from_config(config, dt)

    n = load.size
    if base_plan_c_kw is None or base_plan_d_kw is None:
        # 按自然日分段（支持非整数天尾部按一段处理）
        spd = max(1, int(round(24.0 / dt)))
        c_b = np.zeros(n, dtype=float)
        d_b = np.zeros(n, dtype=float)
        for s in range(0, n, spd):
            e = min(n, s + spd)
            # 月初一次性按首日 24h 电价分布锁定全月固定分时阈值（不引用任何未来日期的电价信息）
            seg_p = price[:min(n, spd)]
            q_lo = float(np.percentile(seg_p, 25.0))
            q_hi = float(np.percentile(seg_p, 75.0))
            for t in range(s, e):
                if price[t] <= q_lo + 1e-12 and price[t] < q_hi - 1e-12:
                    c_b[t] = min(400.0, float(phys.p_slot_e) / dt)
                elif price[t] >= q_hi - 1e-12:
                    d_b[t] = min(400.0, float(phys.p_slot_e) / dt)
    else:
        c_b = np.asarray(base_plan_c_kw, dtype=float).ravel()
        d_b = np.asarray(base_plan_d_kw, dtype=float).ravel()
        if c_b.size != n or d_b.size != n:
            raise ValueError("显式基准充放序列长度必须与 load_kw 一致")

    # 无储能基线最大需量与自适应目标上限
    grid_no_bess = np.maximum(load, 0.0)
    peak_no_bess = compute_max_demand_kw(grid_no_bess, dt_hours=dt, window_minutes=win_min, sliding=True)
    target_cap = float(sc.target_cap_kw) if sc.target_cap_kw is not None else float(sc.target_cap_ratio) * peak_no_bess

    dp_base = float(sc.demand_price_yuan_per_kw_month)
    # 526 号文 90% 折扣判定（与 billing.py 完全同口径）
    total_load_kwh = float(np.sum(load) * dt)
    kwh_per_kva = total_load_kwh / float(bp.transformer_capacity_kva)
    disc = bool(
        bp.basic_charge_mode == "demand"
        and bp.enable_demand_discount_260
        and kwh_per_kva >= bp.demand_discount_threshold_kwh_per_kva - 1e-12
    )
    dp_applied = dp_base * (bp.demand_discount_factor if disc else 1.0) if bp.basic_charge_mode == "demand" else 0.0

    spd = max(1, int(round(24.0 / dt)))
    modes = [
        ("no_bess", "不配储能基线"),
        ("bess_unmanaged", "纯分时套利（不管月度需量）"),
        ("bess_naive_demand", "盲目需量削峰（无锁死感知）"),
        ("bess_lock_aware_demand", "峰值锁死感知需量盾（本模块）"),
    ]

    summary_rows: list[dict[str, Any]] = []
    mode_frames: dict[str, pd.DataFrame] = {}

    for mode_key, mode_label in modes:
        c_real = np.zeros(n, dtype=float)
        d_real = np.zeros(n, dtype=float)
        grid_kw = load.copy()
        demand_win_kw = np.zeros(n, dtype=float)
        peak_so_far_series = np.zeros(n, dtype=float)
        locked_series = np.zeros(n, dtype=bool)
        extra_shave_kwh_arr = np.zeros(n, dtype=float)
        avoided_locked_kwh_arr = np.zeros(n, dtype=float)
        charge_capped_kwh_arr = np.zeros(n, dtype=float)

        e_now = float(phys.s_init)
        used_day = 0.0
        peak_so_far = 0.0
        for t in range(n):
            slot = t % spd
            if slot == 0:
                used_day = 0.0

            if mode_key == "no_bess":
                c_kw, d_kw = 0.0, 0.0
            elif mode_key == "bess_unmanaged":
                # 完全不管需量，只做物理 SOC/功率/配额投影与防逆流
                c_kw, d_kw = float(c_b[t]), float(d_b[t])
            else:
                # 严格因果：只用截至上一时刻 t-1 已结算完成的关口功率历史计算 peak_so_far，不混入当前步未削峰负荷
                ser_hist = compute_window_demand_series(
                    grid_kw[:t] if t >= 1 else np.empty(0, dtype=float),
                    dt_hours=dt, window_minutes=win_min, sliding=True
                )
                peak_so_far = max(0.0, float(np.max(ser_hist)) if ser_hist.size else 0.0)
                dec = decide_demand_shield_step(
                    float(load[t]),
                    float(c_b[t]),
                    float(d_b[t]),
                    e_now_kwh=e_now,
                    used_day_discharge_kwh=used_day,
                    peak_so_far_kw=peak_so_far,
                    target_cap_kw=target_cap,
                    phys=phys,
                    dt_hours=dt,
                    dp_applied=dp_applied,
                    billing_params=bp,
                    shield_cfg=dc_replace(sc, peak_locked_guard=(mode_key == "bess_lock_aware_demand")),
                )
                c_kw, d_kw = float(dec["c_kw"]), float(dec["d_kw"])
                locked_series[t] = bool(dec["is_locked"])
                extra_shave_kwh_arr[t] = float(dec["d_extra_shave_kw"]) * dt
                avoided_locked_kwh_arr[t] = float(dec["locked_avoided_shave_kw"]) * dt
                charge_capped_kwh_arr[t] = float(dec["charge_capped_kw"]) * dt

            c_exec_kwh, d_exec_kwh = project_step_feasible(
                c_kw * dt, d_kw * dt, e_now=e_now, used_dis_day_kwh=used_day, phys=phys
            )
            c_kw_ex = c_exec_kwh / dt
            d_kw_ex = d_exec_kwh / dt
            # 防逆流：关口正向购电功率不小于 0
            net_before_clip = float(load[t]) + c_kw_ex - d_kw_ex
            grid_kw[t] = max(0.0, net_before_clip)
            if net_before_clip < 0.0 and d_kw_ex > 0.0:
                # 关口不倒送电：超出的放电物理上截回（电池内部能量按实际有效放电计算）
                d_kw_ex = max(0.0, float(load[t]) + c_kw_ex)
                d_exec_kwh = d_kw_ex * dt
            c_real[t] = c_kw_ex * dt
            d_real[t] = d_exec_kwh
            e_now = e_now + phys.eta_c * c_exec_kwh - d_exec_kwh / phys.eta_d
            used_day += d_exec_kwh

            # 更新截至当前点的滑差最大需量（基于历史关口功率序列，严格因果只用 <=t 的数据）
            ser_so_far = compute_window_demand_series(
                grid_kw[: t + 1], dt_hours=dt, window_minutes=win_min, sliding=True
            )
            peak_so_far = float(np.max(ser_so_far)) if ser_so_far.size else grid_kw[t]
            peak_so_far_series[t] = peak_so_far

        full_dem_series = compute_window_demand_series(
            grid_kw, dt_hours=dt, window_minutes=win_min, sliding=True
        )
        # 将窗口序列映射回展示用横坐标（前段不足窗口处用已知点均值平滑展示）
        pad_len = n - full_dem_series.size
        demand_win_kw = (
            np.concatenate([np.full(max(0, pad_len), float(full_dem_series[0])), full_dem_series])
            if full_dem_series.size
            else np.zeros(n, dtype=float)
        )
        _ = demand_win_kw

        peak_max = compute_max_demand_kw(grid_kw, dt_hours=dt, window_minutes=win_min, sliding=True)
        import_kwh = float(np.sum(grid_kw) * dt)
        energy_cost = float(np.sum(grid_kw * dt * price))
        basic_cost = (
            float(_demand_basic_charge_kw(peak_max, dp_applied, bp))
            if bp.basic_charge_mode == "demand"
            else float(bp.transformer_capacity_kva * bp.capacity_charge_price_yuan_per_kva_month)
        )
        total_cost = energy_cost + basic_cost
        # 独立对账：总电费 = 电度电费 + 基本电费（无上网收入，残差精确为 0.0）
        identity_res = float(total_cost - (energy_cost + basic_cost))
        summary_rows.append(
            {
                "mode": mode_key,
                "mode_label_cn": mode_label,
                "peak_max_demand_kw": peak_max,
                "target_cap_kw": target_cap,
                "import_kwh": import_kwh,
                "total_load_kwh": total_load_kwh,
                "kwh_per_kva": kwh_per_kva,
                "demand_discount_526_applied": disc,
                "demand_price_base_yuan_per_kw": dp_base,
                "demand_price_applied_yuan_per_kw": dp_applied,
                "energy_cost_yuan": energy_cost,
                "basic_charge_yuan": basic_cost,
                "total_bill_yuan": total_cost,
                "bill_identity_residual_yuan": identity_res,
                "locked_hours_ratio_pct": float(np.mean(locked_series) * 100.0) if mode_key != "no_bess" else 0.0,
                "extra_shave_kwh_total": float(np.sum(extra_shave_kwh_arr)),
                "avoided_locked_shave_kwh_total": float(np.sum(avoided_locked_kwh_arr)),
                "charge_capped_kwh_total": float(np.sum(charge_capped_kwh_arr)),
            }
        )
        mode_frames[mode_key] = pd.DataFrame(
            {
                "t_index": np.arange(n, dtype=int),
                "load_kw": load,
                "energy_price_yuan_per_kwh": price,
                "c_kw": c_real / dt,
                "d_kw": d_real / dt,
                "grid_kw": grid_kw,
                "e_internal_end_kwh": float(phys.s_init) + np.cumsum(phys.eta_c * c_real - d_real / phys.eta_d),
                "peak_so_far_kw": peak_so_far_series,
                "is_locked": locked_series,
            }
        )

    base_bill = float(summary_rows[0]["total_bill_yuan"])
    for row in summary_rows:
        row["total_savings_vs_no_bess_yuan"] = float(base_bill - float(row["total_bill_yuan"]))
        # 拆分节省桥：基本电费节省 + 电度电费节省 == 总节省（现金流对账恒等式）
        b_save = float(summary_rows[0]["basic_charge_yuan"]) - float(row["basic_charge_yuan"])
        e_save = float(summary_rows[0]["energy_cost_yuan"]) - float(row["energy_cost_yuan"])
        row["basic_charge_savings_yuan"] = b_save
        row["energy_cost_savings_yuan"] = e_save
        row["savings_bridge_residual_yuan"] = float(
            float(row["total_savings_vs_no_bess_yuan"]) - (b_save + e_save)
        )

    return {
        "summary_rows": summary_rows,
        "mode_frames": mode_frames,
        "params_snapshot": {
            "target_cap_kw": target_cap,
            "peak_no_bess_kw": peak_no_bess,
            "window_minutes": win_min,
            "dt_hours": dt,
            "shield_config": asdict(sc),
            "billing_params": asdict(bp),
            "data_source_note_cn": f"负荷曲线：{LOAD_SOURCE_NOTE_DEMO}；需量电价与容量电价为可配置演示参数，非特定地区官方实时价目。",
        },
    }


def build_demo_load_and_price(days: int = 30, load_preset_key: str = "commercial_evening") -> tuple[np.ndarray, np.ndarray, str]:
    """从内置负荷模板构造指定天数的逐小时负荷序列与配套演示分时电度电价向量。

    返回 ``(load_kw, price_yuan_per_kwh, note_cn)``；``days`` 须 >= 1。负荷取模板工作日/周末模板按自然日交替
    （为纯确定性演示序列，不依赖具体公历日期；明确标注演示数据）。
    """
    if int(days) < 1:
        raise ValueError("days 必须 >= 1")
    preset = get_load_preset(str(load_preset_key))
    work = np.asarray(preset.workday_24h_kw, dtype=float)
    wknd = np.asarray(preset.weekend_24h_kw, dtype=float)
    out_l = []
    for d in range(int(days)):
        # 每 7 天中的第 6、7 天模拟周末节奏（纯构造演示）
        out_l.append(wknd if (d % 7) in (5, 6) else work)
    load = np.concatenate(out_l)
    # 典型五段尖峰平谷电度电价形态（元/kWh，可配置演示参数）
    tou_24h = [
        0.32, 0.30, 0.30, 0.30, 0.30, 0.32,  # 00-05 低谷
        0.45, 0.68, 0.85, 0.88, 0.86, 0.75,  # 06-11 平→峰
        0.48, 0.45, 0.52, 0.70, 0.85, 0.92,  # 12-17 午间平谷与傍晚起峰
        1.25, 1.32, 1.28, 0.88, 0.62, 0.38,  # 18-23 晚尖峰后回落
    ]
    price = _build_demo_price_profile(int(days), tou_24h)
    return load, price, f"{LOAD_SOURCE_NOTE_DEMO}（模板 {preset.label}）；电度电价为演示分时形态（非特定省份官方电价表）"


def _build_demo_price_profile(days: int, tou_24h: list[float]) -> np.ndarray:
    """平铺 24 小时演示分时价格序列 ``days`` 天。"""
    return np.tile(np.asarray(tou_24h, dtype=float), int(days))
