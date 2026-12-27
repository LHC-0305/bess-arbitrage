"""MFR（Minimum Feasibility Recovery，最小可行性恢复）日前交割保全调节器。

背景与根因（真实盲测单点溯源结论）
--------------------------------
在上一轮 N=48 的 12x 超极端盲测中，``deliver_safe`` 最差单日达到 ``-1,700.40`` 元（路径种子 830034 第 10 天）。
逐小时物理与账务复算表明，该亏损并非来自随机算法噪声，而是一个确定性的控制结构缝隙：

1. 第 9 天 20 时日前计划放电 ``500 kWh``，但 LP 内核因当时实时电价为负（``-3.32``）主动“惜售”，
   实际放电为 ``0``，使电池内部能量停留在 ``633.0 kWh``；
2. 原生 ``apply_corridor_to_power`` 走廊计算当前充电上限使用 ``max(0.0, e_hi_safe - e_now)``。
   该 ``max(0, ...)`` 只允许“不再充电”，不会在当前状态已高于下一步安全走廊上界时
   **强制放电拉回**（电池保持 ``c=0, d=0`` 静止不动），导致 21–23 时电池 SOC 一直未下降；
3. 第 10 天 0 时电池起点能量 ``633.0 kWh``，距内部上限 ``900 kWh`` 仅剩 ``267 kWh`` 物理空间，
   日前计划充电 ``500 kWh`` 实际只能充入 ``284.6 kWh``（``267 / η_c``），1 时计划充 ``353 kWh`` 实际充入 ``0``；
4. 差价合约（CfD）双结算恒等式为 ``π_t = q_da·p_da + (q_real - q_da)·p_rt - penalty``。
   深度负实时价（``-3.75``、``-4.80`` 元/kWh）下，未按计划充入的正偏差电量 ``Δq > 0``
   产生巨额负向偏差结算（仅 1 时单小时偏差结算达 ``-1,693.2`` 元，罚款 ``47.6`` 元）。

MFR 设计原则：最小干预、均匀预放电、配额不透支
-------------------------------------------
MFR 不重写原 LP 内核，只在原生 DELIVER-Guard 闭环（PARB 优化 + 原生走廊 + NAV 熔断 + 配额保护）之上，
叠加一层“参考调节器（Reference Governor）”式的最小预放电层：

- 从当前时刻 ``t+1`` 起的前瞻窗口内（**只读取已公布的日前计划能量增量 ``b_da``，绝不读取任何未来实时价格**），
  计算日前计划内部能量前缀和最大值 ``M_up``（即完成未来最大连续净充电需求所需的预留内部空间）；
- 对应安全内部能量上限 ``U_safe = E_max - M_up``。若当前真实内部能量 ``e_now`` 超出该安全上限 ``E_exc = e_now - U_safe``
  （且超出幅度大于 ``min_excess_kwh`` 死区，避免数值抖动频繁干预），设距离该前缀和峰值时段的剩余步数为 ``n_rem = imax + 1``，
  则当前步的**最小必要内部能量净释放量**定义为均匀线性摊销：

  ``ΔE_release_min = ramp_fraction · E_exc / n_rem``。

- 仅当 LP 请求动作的内部能量净增量高于 ``-ΔE_release_min``（即释放不足）时，才将本步动作修正为放电
  ``d_target = ΔE_release_min · η_d``，并严格满足三重物理与计划保护上限：
  (a) 单步最大充放功率 ``P_slot_e``；
  (b) 当前真实 SOC 下物理可放出的交流电量 ``(e_now - E_min) · η_d``；
  (c) **剩余日前放电计划配额保护** ``max(0, daily_dis_budget - used_day - rem_da_dis)``，
      确保 MFR 预放电绝不透支后续日前放电计划所需的电量配额与物理可行性。

诚实边界声明
------------
MFR 消除的是“日前充电物理欠交割”（SOC 顶死导致想充充不进），但提前放电本身在负实时电价下也可能产生偏差成本。
因此本模块同时输出欠交割电量指标（``da_charge_shortfall_kwh`` 等）与真实现金流结算指标，
其在 8x/12x 盲测下的收益与尾部风险变化完全以 ``scripts/run_blind_study_v2.py`` 实跑结果为准，不预设必涨结论。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from bess_arbitrage.causal_market import (
    BatteryPhysics,
    CausalAR1Predictor,
    CausalMarketConfig,
    PriceProcessData,
    build_da_plan_from_forecast,
    project_step_feasible,
    settle_two_settlement,
)
from bess_arbitrage.cvar_robust_mpc import (
    RobustCVaRConfig,
    generate_adaptive_scenarios,
    solve_snap_window_lp,
)
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.snap_guard import (
    SnapGuardConfig,
    apply_corridor_to_power,
    compute_nav_alpha,
    get_snap_guard_preset,
)


@dataclass(frozen=True)
class MFRConfig:
    """MFR 最小预放电调节器配置参数。

    Attributes:
        enabled: 是否启用 MFR 预放电层（False 时本模块闭环退化为原生 DELIVER-Guard，可用于严格消融对账）。
        lookahead_hours: 日前计划前瞻窗口长度（小时），只读取已公布日前计划，不使用未来实时价。
        min_excess_kwh: 触发干预的最小内部能量超出死区（kWh），防止浮点微小超出引发频繁微动作。
        ramp_fraction: 均匀预放电分摊系数（默认 1.0 为线性匀速回归；越大回归越激进）。
    """

    enabled: bool = True
    lookahead_hours: float = 12.0
    min_excess_kwh: float = 2.0
    ramp_fraction: float = 1.0

    def __post_init__(self) -> None:
        if self.lookahead_hours < 0.0:
            raise ValueError("lookahead_hours 不能为负")
        if self.min_excess_kwh < 0.0:
            raise ValueError("min_excess_kwh 不能为负")
        if not (0.0 < self.ramp_fraction <= 4.0):
            raise ValueError("ramp_fraction 必须位于 (0, 4] 内")


def compute_mfr_discharge_action(
    c_req: float,
    d_req: float,
    *,
    e_now: float,
    used_dis_day_kwh: float,
    rem_da_dis_kwh: float,
    t: int,
    b_da: np.ndarray,
    phys: BatteryPhysics,
    dt_hours: float = 1.0,
    mfr_cfg: MFRConfig | None = None,
) -> tuple[float, float, bool, float]:
    """纯函数计算 MFR 最小必要预放电修正（非预见、只依赖日前计划与当前状态）。

    参数
    ----
    c_req, d_req : 当前步 LP 请求的交流侧充/放电电量（kWh，在 ``dt_hours=1`` 时数值等于功率 kW）。
    e_now : 当前真实内部储电量（kWh）。
    used_dis_day_kwh : 当日已实际放电电量（kWh）。
    rem_da_dis_kwh : 当日剩余时段（不含当前步）的日前计划放电量之和（kWh），用于配额保护。
    t : 当前时段索引。
    b_da : 全时段日前计划对应的内部能量净增量数组 ``η_c·c_da - d_da/η_d``。
    phys : 电池物理参数对象（含容量、SOC 上下限、功率与效率）。
    dt_hours : 单时段小时长度。
    mfr_cfg : MFR 参数配置，``None`` 时使用默认 ``MFRConfig()``。

    返回
    ----
    ``(c_adj, d_adj, intervened, excess_kwh_before)``：修正后的充/放电量、是否触发干预、干预前能量超出量（kWh）。
    """
    mc = mfr_cfg or MFRConfig()
    if not mc.enabled or mc.lookahead_hours <= 0.0:
        return float(c_req), float(d_req), False, 0.0

    arr = np.asarray(b_da, dtype=float).ravel()
    n_total = arr.size
    n_look = max(1, int(round(mc.lookahead_hours / float(dt_hours))))
    k_end = min(n_total, int(t) + 1 + n_look)
    b_seg = arr[int(t) + 1 : k_end]
    if b_seg.size == 0:
        return float(c_req), float(d_req), False, 0.0

    cb = np.cumsum(b_seg)
    imax = int(np.argmax(cb))
    m_up = float(max(0.0, cb[imax]))
    u_safe = float(phys.e_max - m_up)
    e_excess = max(0.0, float(e_now) - u_safe)
    if e_excess <= mc.min_excess_kwh:
        return float(c_req), float(d_req), False, e_excess

    # 当前步到前缀和峰值时段之间的可调整步数（含当前步，imin+1 对应小时偏移数）
    n_rem = max(1, imax + 1)
    de_release_min = float(mc.ramp_fraction) * e_excess / float(n_rem)

    eta_c = float(phys.eta_c)
    eta_d = float(phys.eta_d)
    de_req = eta_c * float(c_req) - float(d_req) / eta_d
    # 当前请求的内部净减少量 d_req/eta_d - eta_c*c_req 已不低于最小目标时无需干预
    if -de_req >= de_release_min - 1e-9:
        return float(c_req), float(d_req), False, e_excess

    # 需要收敛到纯放电动作，交流侧放电电量目标 = 内部净减少量 × η_d
    d_target = de_release_min * eta_d
    d_soc_cap = max(0.0, float(e_now) - float(phys.e_min)) * eta_d
    d_budget_cap = max(
        0.0,
        float(phys.daily_dis_budget) - float(used_dis_day_kwh) - max(0.0, float(rem_da_dis_kwh)),
    )
    d_out = min(float(phys.p_slot_e), d_target, d_soc_cap, d_budget_cap)
    if d_out <= 1e-9:
        return float(c_req), float(d_req), False, e_excess
    # 若最小配额/空间限制导致本步无法达到目标净减少，但仍能释放部分电量且优于原请求，则仅在实际提升释放量时干预
    de_new_release = d_out / eta_d
    if de_new_release <= (-de_req) + 1e-9:
        return float(c_req), float(d_req), False, e_excess
    return 0.0, float(d_out), True, e_excess


def run_mfr_guarded_rollout(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    mfr_cfg: MFRConfig | None = None,
    mfr_v2_cfg: Any = None,
    guard_cfg: SnapGuardConfig | None = None,
    cfg: CausalMarketConfig | None = None,
    base_seed: int = 2026,
) -> dict[str, Any]:
    """因果闭环执行「原生 DELIVER-Safe 完整多层防御 + MFR 预放电层」策略。

    保持与 ``snap_guard.run_snap_guard_rollout`` 顶层键完全同构，并额外输出日前计划欠交割电量与 MFR 干预统计。
    ``mfr_cfg.enabled=False`` 时与原生 ``deliver_safe`` 使用相同的随机种子与场景生成参数，可做严格配对消融实验。
    """
    mc = mfr_cfg or MFRConfig()
    gc = guard_cfg or get_snap_guard_preset("deliver_safe")
    p_base = cfg or CausalMarketConfig(
        dt_hours=1.0,
        horizon_hours=12.0,
        reopt_hours=2.0,
        n_scenarios=32,
        dev_penalty_yuan_per_kwh=0.15,
    )
    p = replace(p_base, n_scenarios=int(gc.n_scenarios))
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    p_da = np.asarray(data.p_da, dtype=float).ravel()
    p_rt = np.asarray(data.p_rt, dtype=float).ravel()
    n = p_rt.size
    spd = p.steps_per_day
    dt = float(p.dt_hours)

    c_da, d_da = build_da_plan_from_forecast(phys, data.p_da_hat)
    c_da = np.asarray(c_da, dtype=float).ravel()
    d_da = np.asarray(d_da, dtype=float).ravel()
    q_da = d_da - c_da
    b_da = phys.eta_c * c_da - d_da / phys.eta_d
    da_price_day_mean = np.array(
        [float(np.mean(p_da[d * spd : (d + 1) * spd])) for d in range(data.days)], dtype=float
    )

    horizon_n = max(1, int(round(float(p.horizon_hours) / dt)))
    reopt_n = max(1, int(round(float(p.reopt_hours) / dt)))
    corr_n = max(1, int(round(float(gc.corridor_hours) / dt)))
    f_fee = float(p.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(p.dev_penalty_yuan_per_kwh)

    inner_rcfg = RobustCVaRConfig(
        scenario_mode="jump",
        horizon_hours=p.horizon_hours,
        reopt_hours=p.reopt_hours,
        n_scenarios=int(gc.n_scenarios),
        cvar_alpha=float(gc.cvar_alpha),
        risk_aversion_lambda=float(gc.risk_aversion_lambda),
        parb_enabled=bool(gc.parb_enabled),
        parb_budget_delta_yuan=float(gc.parb_budget_delta_yuan),
        cost_basis="deviation",
    )

    c_real = np.zeros(n, dtype=float)
    d_real = np.zeros(n, dtype=float)
    plan_c = np.zeros(n, dtype=float)
    plan_d = np.zeros(n, dtype=float)
    mfr_active = np.zeros(n, dtype=bool)
    mfr_added_dis_kwh = np.zeros(n, dtype=float)
    mfr_mode_counts = {"limit_charge": 0, "pre_discharge": 0}

    e_now = phys.s_init
    e_pass = phys.s_init
    r_day_cum = 0.0
    r_pass_cum = 0.0
    used_day = 0.0
    used_day_pass = 0.0
    cur_day_tripped = False

    predictor_ar1 = CausalAR1Predictor(p_da, p.rt_ar1_phi, use_ar1=True)
    t_dec0 = time.perf_counter()

    for t in range(n):
        slot = t % spd
        day_idx = t // spd
        if slot == 0:
            used_day = 0.0
            r_day_cum = 0.0
            cur_day_tripped = False
            e_pass = phys.s_init
            r_pass_cum = 0.0
            used_day_pass = 0.0

        p_rt_obs_now = float(p_rt[t])
        predictor_ar1.observe(t, p_rt_obs_now)
        band_t = float(p.dev_band_ratio) * abs(q_da[t]) + float(p.dev_band_abs_kwh)

        if gc.alpha_stop_yuan is not None and not cur_day_tripped:
            econ_alpha = compute_nav_alpha(
                r_day_cum,
                r_pass_cum,
                e_act=e_now,
                e_pass=e_pass,
                eta_d=phys.eta_d,
                p_rt_now=p_rt_obs_now,
            )
            if econ_alpha <= -float(gc.alpha_stop_yuan):
                cur_day_tripped = True

        if cur_day_tripped:
            c_req = max(0.0, -float(q_da[t]))
            d_req = max(0.0, float(q_da[t]))
            gap_e = e_pass - e_now
            p_avg_ref = da_price_day_mean[day_idx]
            if gap_e > 1.0 and p_rt_obs_now <= p_avg_ref + float(gc.catch_price_tol_yuan):
                c_add = min(phys.p_slot_e, c_req + gap_e / phys.eta_c / float(gc.catch_up_hours))
                c_req = max(c_req, c_add)
                d_req = 0.0
            elif gap_e < -1.0 and p_rt_obs_now >= p_avg_ref - float(gc.catch_price_tol_yuan):
                d_add = min(phys.p_slot_e, d_req + (-gap_e) * phys.eta_d / float(gc.catch_up_hours))
                d_req = max(d_req, d_add)
                c_req = 0.0
        else:
            if t % reopt_n == 0:
                day_end_excl = min(n, (t // spd + 1) * spd)
                w_end = min(day_end_excl, t + horizon_n)
                w_len = w_end - t
                exec_n = min(reopt_n, w_len)
                sc_mat, _info = generate_adaptive_scenarios(
                    p_da=p_da,
                    t_now=t,
                    p_rt_obs=p_rt[: t + 1],
                    w_end=w_end,
                    cfg=p,
                    rcfg=inner_rcfg,
                    base_seed=base_seed,
                )
                p_pred = predictor_ar1.forecast(t, w_len)
                v_term = (
                    float(inner_rcfg.terminal_value_ratio)
                    * max(0.0, float(np.max(p_pred)))
                    * phys.eta_d
                )
                lp_out = solve_snap_window_lp(
                    phys=phys,
                    cfg=p,
                    rcfg=inner_rcfg,
                    scen_price=sc_mat,
                    e_start=e_now,
                    used_dis_day_kwh=used_day,
                    q_da_win=q_da[t:w_end],
                    is_day_end_in_window=w_end == day_end_excl,
                    end_soc_target=phys.s_init,
                    terminal_value_per_internal_kwh=v_term,
                )
                plan_c[t : t + exec_n] = lp_out["c_win"][:exec_n]
                plan_d[t : t + exec_n] = lp_out["d_win"][:exec_n]

            c_req = float(plan_c[t])
            d_req = float(plan_d[t])

            if gc.corridor_enabled and gc.corridor_hours > 0.0:
                k_end = min(n, t + corr_n)
                b_after = b_da[t + 1 : k_end + 1] if k_end > t else np.empty(0, dtype=float)
                c_req, d_req, _ = apply_corridor_to_power(
                    c_req, d_req, e_now=e_now, b_da_after=b_after, phys=phys
                )

            if gc.quota_protect_enabled:
                day_end_excl = min(n, (t // spd + 1) * spd)
                rem_da_dis = (
                    float(np.sum(d_da[t + 1 : day_end_excl])) if day_end_excl > t + 1 else 0.0
                )
                d_quota_cap = max(0.0, phys.daily_dis_budget - used_day - rem_da_dis)
                if d_req > d_quota_cap + 1e-9:
                    d_req = d_quota_cap

        # MFR 最小预放电层：在原生走廊/配额之后、物理安全投影之前插入（只读已公布日前计划）
        # 后向兼容说明：mfr_v2_cfg is None 时严格走原 v1 分支；显式传入 MFREconConfig 时改走 v2 精确包络分支。
        if mfr_v2_cfg is not None and getattr(mfr_v2_cfg, "enabled", True) and not cur_day_tripped:
            from bess_arbitrage.mfr_econ_v2 import compute_mfr_econ_action

            day_end_excl = min(n, (t // spd + 1) * spd)
            rem_da_dis = float(np.sum(d_da[t + 1 : day_end_excl])) if day_end_excl > t + 1 else 0.0
            c_before_mfr, d_before_mfr = c_req, d_req
            v2_dec = compute_mfr_econ_action(
                c_req,
                d_req,
                e_now=e_now,
                used_dis_day_kwh=used_day,
                rem_da_dis_kwh=rem_da_dis,
                t=t,
                b_da=b_da,
                phys=phys,
                dt_hours=dt,
                econ_cfg=mfr_v2_cfg,
            )
            c_req, d_req = float(v2_dec["c_kwh"]), float(v2_dec["d_kwh"])
            if v2_dec["intervened"]:
                mfr_active[t] = True
                mfr_added_dis_kwh[t] = max(0.0, d_req - d_before_mfr) + max(0.0, c_before_mfr - c_req)
                atype = str(v2_dec["action_type"])
                if atype in mfr_mode_counts:
                    mfr_mode_counts[atype] += 1
        elif mfr_v2_cfg is None and mc.enabled and not cur_day_tripped:
            day_end_excl = min(n, (t // spd + 1) * spd)
            rem_da_dis = float(np.sum(d_da[t + 1 : day_end_excl])) if day_end_excl > t + 1 else 0.0
            c_before_mfr, d_before_mfr = c_req, d_req
            c_req, d_req, did_mfr, _ = compute_mfr_discharge_action(
                c_req,
                d_req,
                e_now=e_now,
                used_dis_day_kwh=used_day,
                rem_da_dis_kwh=rem_da_dis,
                t=t,
                b_da=b_da,
                phys=phys,
                dt_hours=dt,
                mfr_cfg=mc,
            )
            if did_mfr:
                mfr_active[t] = True
                mfr_added_dis_kwh[t] = max(0.0, d_req - d_before_mfr) + max(0.0, c_before_mfr - c_req)

        c_exec, d_exec = project_step_feasible(
            c_req, d_req, e_now=e_now, used_dis_day_kwh=used_day, phys=phys
        )
        c_real[t] = c_exec
        d_real[t] = d_exec
        e_now = e_now + phys.eta_c * c_exec - d_exec / phys.eta_d
        used_day += d_exec

        pen_t = max(0.0, abs((d_exec - c_exec) - q_da[t]) - band_t) * pen_rate
        net_t = (
            (d_exec - c_exec) * p_rt_obs_now
            - q_da[t] * (p_rt_obs_now - float(p_da[t]))
            - f_fee * c_exec
            - pen_t
        )
        r_day_cum += net_t

        cp_ex, dp_ex = project_step_feasible(
            max(0.0, -float(q_da[t])),
            max(0.0, float(q_da[t])),
            e_now=e_pass,
            used_dis_day_kwh=used_day_pass,
            phys=phys,
        )
        pen_p = max(0.0, abs((dp_ex - cp_ex) - q_da[t]) - band_t) * pen_rate
        net_p = (
            (dp_ex - cp_ex) * p_rt_obs_now
            - q_da[t] * (p_rt_obs_now - float(p_da[t]))
            - f_fee * cp_ex
            - pen_p
        )
        e_pass = e_pass + phys.eta_c * cp_ex - dp_ex / phys.eta_d
        used_day_pass += dp_ex
        r_pass_cum += net_p

    decision_wall_s = time.perf_counter() - t_dec0
    st = settle_two_settlement(
        d_da=d_da, c_da=c_da, d_real=d_real, c_real=c_real, p_da=p_da, p_rt=p_rt, cfg=p
    )

    e_trace = phys.s_init + np.cumsum(phys.eta_c * c_real - d_real / phys.eta_d)
    max_soc_viol = float(max(0.0, np.max(phys.e_min - e_trace), np.max(e_trace - phys.e_max)))
    max_power_viol = float(max(0.0, np.max(c_real - phys.p_slot_e), np.max(d_real - phys.p_slot_e)))
    simul_kwh = float(np.sum(np.minimum(np.maximum(c_real, 0.0), np.maximum(d_real, 0.0))))

    band_arr = float(p.dev_band_ratio) * np.abs(q_da) + float(p.dev_band_abs_kwh)
    pen_vec = np.maximum(0.0, np.abs((d_real - c_real) - q_da) - band_arr) * pen_rate
    net_vec = (
        (d_real - c_real) * p_rt
        - q_da * (p_rt - p_da)
        - f_fee * c_real
        - pen_vec
    )
    daily_net = net_vec.reshape(data.days, spd).sum(axis=1)
    cum = np.cumsum(daily_net)
    peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
    max_dd = float(np.max(peak - cum)) if cum.size else 0.0
    max_budget_viol = float(
        max(
            0.0,
            max(
                float(np.sum(d_real[d * spd : (d + 1) * spd])) - phys.daily_dis_budget
                for d in range(data.days)
            ),
        )
    )

    is_v2 = mfr_v2_cfg is not None
    summary_out: dict[str, Any] = {
        "strategy": "deliver_safe_mfr_econ" if is_v2 else "deliver_safe_mfr",
        "strategy_label": "DELIVER-Safe + MFR-Econ 精确包络调节" if is_v2 else "DELIVER-Safe + MFR 最小预放电交割保全",
        "mean_daily_net_yuan": float(np.mean(daily_net)),
        "total_net_yuan": float(st["r_net_settlement_yuan"]),
        "net_revenue_yuan": float(st["r_net_settlement_yuan"]),
        "penalty_yuan": float(st["penalty_yuan"]),
        "penalty_per_day_yuan": float(st["penalty_yuan"]) / float(data.days),
        "max_daily_drawdown_yuan": max_dd,
        "identity_residual_yuan": float(st["identity_residual_yuan"]),
        "settlement_identity_residual_yuan": float(st["identity_residual_yuan"]),
        "max_soc_violation_kwh": max_soc_viol,
        "max_power_violation_kwh": max_power_viol,
        "simultaneous_charge_discharge_kwh": simul_kwh,
        "mean_daily_efc": float(
            np.mean([np.sum(d_real[d * spd : (d + 1) * spd]) / phys.capacity_kwh for d in range(data.days)])
        ),
        "max_daily_budget_violation_kwh": max_budget_viol,
        "decision_wall_s": float(decision_wall_s),
        "mfr_intervened_hours": int(np.sum(mfr_active)),
        "mfr_intervened_ratio": float(np.sum(mfr_active)) / float(n),
        "mfr_added_discharge_kwh": float(np.sum(mfr_added_dis_kwh)),
        "da_charge_shortfall_kwh": float(np.sum(np.maximum(0.0, c_da - c_real))),
        "da_discharge_shortfall_kwh": float(np.sum(np.maximum(0.0, d_da - d_real))),
        "mfr_config": (dict(mfr_v2_cfg.__dict__) if hasattr(mfr_v2_cfg, "__dict__") else {}) if is_v2 else asdict(mc),
        "mfr_version": "econ_v2" if is_v2 else "v1",
        "mfr_limit_charge_hours": int(mfr_mode_counts["limit_charge"]),
        "mfr_pre_discharge_hours": int(mfr_mode_counts["pre_discharge"]),
        "base_guard_config": asdict(gc),
    }
    return {
        "strategy": "deliver_safe_mfr_econ" if is_v2 else "deliver_safe_mfr",
        "c_da": c_da,
        "d_da": d_da,
        "c_real": c_real,
        "d_real": d_real,
        "daily_net_yuan": daily_net,
        "summary": summary_out,
    }


def non_anticipation_mfr_check(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    cut_step: int,
    mfr_cfg: MFRConfig | None = None,
    cfg: CausalMarketConfig | None = None,
    base_seed: int = 909,
) -> dict[str, float]:
    """非预见性篡改审计：篡改 ``cut_step+1`` 之后全部实时价格，验证 ``<= cut_step`` 动作逐位不变。"""
    if cut_step < 0 or cut_step >= data.p_rt.size - 1:
        raise ValueError(f"cut_step 必须位于 [0, N-2] 内，收到 {cut_step}")
    out_a = run_mfr_guarded_rollout(
        config, data, mfr_cfg=mfr_cfg, cfg=cfg, base_seed=base_seed
    )
    p_rt_alt = np.asarray(data.p_rt, dtype=float).copy()
    rng = np.random.default_rng(base_seed + cut_step + 12345)
    p_rt_alt[cut_step + 1 :] += rng.normal(0.0, 8.0, size=p_rt_alt.size - cut_step - 1) + 5.0
    data_alt = replace(data, p_rt=p_rt_alt)
    out_b = run_mfr_guarded_rollout(
        config, data_alt, mfr_cfg=mfr_cfg, cfg=cfg, base_seed=base_seed
    )
    dc = float(np.max(np.abs(out_a["c_real"][: cut_step + 1] - out_b["c_real"][: cut_step + 1])))
    dd = float(np.max(np.abs(out_a["d_real"][: cut_step + 1] - out_b["d_real"][: cut_step + 1])))
    return {
        "cut_step": float(cut_step),
        "max_delta_c_real_kwh": dc,
        "max_delta_d_real_kwh": dd,
        "max_abs_diff_kwh": max(dc, dd),
    }
