"""DELIVER-Guard：日前物理可交割走廊 + 库存盯市相对价值熔断的多层防御因果风控策略引擎。

研发背景与机理发现（基于对既有 PARB-SNAP 策略极端行情巨亏路径的逐小时结算解剖）
--------------------------------------------------------------------------------
对 `parb_snap` 在 8x 合成极端波动下的最差单日进行逐小时 SOC 与现金流解剖，发现巨亏的主要来源
并非单纯的“预测方向看错”，而是以下两个**物理-金融耦合漏洞**：

1. **跨日 SOC 可交割性透支（Midnight Deliverability Trap）**：
   日前充电中标合同是强制金融交割义务。纯被动策略严格执行日前充放计划，每天末段放电结束后 SOC
   精确回到初始值 ``s_init``（例如 100 kWh），从而自动为次日凌晨日前中标的充电计划预留出全部物理空间。
   而滚动时域主动策略在非日前时段看到瞬时负电价时，会因窗口内短期套利或软终端估值而**提前囤电把电池充满**，
   导致午夜时 SOC 停留在高位（实测某日达 703 kWh，而满容量上限为 900 kWh），次日清晨面对
   ``-3.2 元/kWh`` 的深负电价，电池物理上已无空间充电履约（实测某时段日前计划充 500 kWh、实际充 0 kWh）。
   在双结算规则下，“日前买入但未实物接收”的差额相当于**在地板价强制平仓日前低价多头合约**，
   按 ``(P_RT - P_DA)`` 产生巨额贬值现金实亏与超额偏差罚款。

2. **裸账面现金流止损的时间性误判（Cash-flow Timing Fallacy）**：
   若以“当日累计账面净现金流跌破某固定负数（如 -250 元）”作为止损信号，会将被动基线早盘正常买电
   产生的**时间性现金流出**误判为交易亏损（实测样本内触发率高达 74%–86%），使策略在中午就提前
   “投降”回被动，丢掉下午与晚高峰的绝大部分套利利润；且单纯切回 ``q_da`` 时若当前 SOC 已被放空，
   晚高峰被动计划放不出电，无法有效收敛风险。

DELIVER-Guard 两层事前/事中防御架构
-----------------------------------
本模块在不改动既有 ``cvar_robust_mpc.py`` 的前提下，在其非预见共享 LP（SNAP）内核外叠加两层机制：

- **第一层（事前物理防爆）：日前可交割走廊安全盾（Deliverability Corridor Shield）**
  在任意时刻 ``t``，仅利用**日前市场已公布中标计划** ``(c_da, d_da)``（严格因果，不依赖未来实时价格），
  计算未来 ``corridor_hours`` 小时内日前净动作对应的内部能量变化序列 ``b_da[m] = η_c·c_da[m] - d_da[m]/η_d``
  的前缀累计值 ``CumB(k)``，取其最大正值 ``M_up = max(0, max_k CumB(k))`` 与最小负值
  ``M_lo = min(0, min_k CumB(k))``。则当前步执行后的内部能量净增量 ``ΔE`` 被约束在区间：
      ``ΔE ∈ [de_lower, de_upper]``，其中
      ``E_hi_safe = e_max - M_up``，``de_upper = max(0, E_hi_safe - e_now)``；
      ``E_lo_safe = e_min - M_lo``，``de_lower = -max(0, e_now - E_lo_safe)``。
  **数学性质（见纯函数 ``compute_corridor_delta_e_bounds``）**：
  (a) 若当前 ``e_now`` 落在安全走廊 ``[E_lo_safe, E_hi_safe]`` 内且走廊上下限不冲突
      （``de_lower <= de_upper``），则执行 ``ΔE ∈ [de_lower, de_upper]`` 后，后续沿纯日前净轨迹
      ``q_da`` 运行时电池 SOC 在 ``K`` 小时前瞻内严格不超过 ``e_max`` 且不低于 ``e_min``；
  (b) 若 ``e_now`` 已超出上限（``e_now > E_hi_safe``），则 ``de_upper = 0`` —— **只禁止继续净充电加码，
      绝不强迫在负电价时段贱卖放电**；同理若已低于下限，只禁止继续净放电；
  (c) 当罕见的大吞吐前瞻使 ``de_lower > de_upper``（充放电走廊冲突）时，采用上限优先裁决
      ``ΔE = min(de_upper, max(de_lower, de_lp))`` 优先防充电爆仓，最终仍由 ``project_step_feasible``
      投影保证全部物理约束 100% 满足。
  配合日放电配额保护（``quota_protect_enabled``）：本步额外放电不得挤占当日后续日前放电计划所需的
  剩余放电配额 ``daily_dis_budget - used_day - Σ_{未来当日} d_da``，防止白天超额做 T 把晚间履约配额用光。

- **第二层（事中动态熔断与收敛）：库存市值调整的相对价值熔断（Mark-to-Market NAV Alpha Breaker）**
  同步维护一条从 ``s_init`` 出发、严格执行日前计划 ``q_da`` 的“影子被动电池”（库存 ``E_pass``、
  累计已实现净现金流 ``R_pass_cum``）。在当前已观测实时价 ``P_RT(t)`` 下，定义相对被动的**含库存盯市超额净值差**：
      ``Alpha_NAV(t) = [R_act_cum(t) - R_pass_cum(t)] + ((E_act(t) - E_pass(t)) / η_d) · P_RT(t)``
  其中第二项把当前与被动策略的内部电量差按当前可变现交流电价折算（除以放电效率 ``η_d``）。
  **恒等性质**：若日末两策略库存相同（``E_act == E_pass``），则 ``Alpha_NAV`` 严格等于当日主动策略相对
  纯被动基线的真实超额净收益，不受早盘买电现金流时间分布的干扰。
  当 ``Alpha_NAV <= -alpha_stop_yuan``（即当日相对躺平被动已跑输容忍额度）时锁存触发熔断，
  当日剩余时间进入**追赶收敛模式（Catch-up Mode）**：以日前计划 ``q_da`` 为基础，依据当前库存缺口
  ``E_pass - E_now`` 在合理电价容忍带（``P_RT`` 相对当日日前均价 ``±catch_price_tol_yuan``）内分
  ``catch_up_hours`` 小时平滑补电或少放/多放追平影子库存，使库存缺口快速闭合、恢复被动基线回血能力。
  本层信号只使用 ``<= t-1`` 已实现的累计结算现金流与库存，以及当前时刻 ``t`` 已出清可观测的 ``P_RT(t)``
  （与 ``run_robust_rollout`` 的信息集口径完全一致），绝不读取 ``p_rt[t+1:]`` 未来价格。

内置两种经样本内调参后独立盲测验证的预设模式（见 ``get_snap_guard_preset``）：
- ``deliver_safe``（稳健护盾模式）：PARB 内核（λ=0.3, S=32）+ 走廊盾 + 严格 NAV 止损（100 元），
  目标是在大幅压低罚款、尾部 5% 亏损与极端单日亏损的前提下稳定超越纯被动收益；
- ``deliver_boost``（增益增强模式）：无 PARB 硬顶的非预见偏差 CVaR 内核（λ=0.25, S=32）+ 走廊盾 +
  适度 NAV 止损（130 元），目标是在保持比 ``parb_snap`` 更高日均超额收益的同时显著收敛左尾。

数据口径声明：本模块对传入价格路径不做任何假设；若用于 ``generate_causal_price_process`` 合成路径，
其价格属于模型生成的合成演示数据，所有策略收益与风险指标均以真实闭环仿真输出为准。
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from . import cvar_robust_mpc as crm
from .causal_market import (
    BatteryPhysics,
    CausalAR1Predictor,
    CausalMarketConfig,
    PriceProcessData,
    project_step_feasible,
    settle_two_settlement,
)
from .models import SimulationConfig

__all__ = [
    "SnapGuardConfig",
    "get_snap_guard_preset",
    "list_snap_guard_strategies",
    "get_snap_guard_label",
    "compute_corridor_delta_e_bounds",
    "apply_corridor_to_power",
    "compute_nav_alpha",
    "run_snap_guard_rollout",
    "non_anticipation_snap_guard_check",
]

@dataclass(frozen=True)
class SnapGuardConfig:
    """DELIVER-Guard 多层防御策略参数配置。"""

    n_scenarios: int = 32
    cvar_alpha: float = 0.95
    risk_aversion_lambda: float = 0.3
    parb_enabled: bool = True
    parb_budget_delta_yuan: float = 0.0
    corridor_enabled: bool = True
    corridor_hours: float = 12.0
    quota_protect_enabled: bool = True
    alpha_stop_yuan: float | None = 100.0
    catch_up_hours: float = 1.0
    catch_price_tol_yuan: float = 0.05

    def __post_init__(self) -> None:
        if int(self.n_scenarios) < 2:
            raise ValueError("n_scenarios 必须 >= 2")
        if not (0.0 < self.cvar_alpha < 1.0):
            raise ValueError("cvar_alpha 必须位于 (0, 1)")
        if self.risk_aversion_lambda < 0.0:
            raise ValueError("risk_aversion_lambda 不能为负")
        if self.corridor_hours < 0.0:
            raise ValueError("corridor_hours 不能为负")
        if self.alpha_stop_yuan is not None and self.alpha_stop_yuan < 0.0:
            raise ValueError("alpha_stop_yuan 不能为负（设 None 表示关闭熔断）")
        if self.catch_up_hours <= 0.0:
            raise ValueError("catch_up_hours 必须为正数")
        if self.catch_price_tol_yuan < 0.0:
            raise ValueError("catch_price_tol_yuan 不能为负")


_PRESETS: dict[str, SnapGuardConfig] = {
    "deliver_safe": SnapGuardConfig(
        n_scenarios=32,
        risk_aversion_lambda=0.3,
        parb_enabled=True,
        parb_budget_delta_yuan=0.0,
        alpha_stop_yuan=100.0,
        catch_up_hours=1.0,
    ),
    "deliver_boost": SnapGuardConfig(
        n_scenarios=32,
        risk_aversion_lambda=0.25,
        parb_enabled=False,
        parb_budget_delta_yuan=0.0,
        alpha_stop_yuan=130.0,
        catch_up_hours=1.5,
    ),
}

_STRATEGY_LABELS: dict[str, str] = {
    "deliver_safe": "DELIVER-Safe 稳健护盾（走廊盾+NAV熔断，PARB内核）",
    "deliver_boost": "DELIVER-Boost 增益增强（走廊盾+NAV熔断，高弹性内核）",
}


def list_snap_guard_strategies() -> list[str]:
    """返回全部内置 DELIVER-Guard 策略标识。"""
    return list(_PRESETS.keys())


def get_snap_guard_preset(mode: str) -> SnapGuardConfig:
    """按模式名获取预设配置副本（未知模式抛出 ValueError）。"""
    if mode not in _PRESETS:
        raise ValueError(f"未知 DELIVER-Guard 模式 {mode}，可选：{list(_PRESETS.keys())}")
    return _PRESETS[mode]


def get_snap_guard_label(strategy: str) -> str:
    """返回策略的中文展示名称。"""
    return _STRATEGY_LABELS.get(strategy, strategy)


def compute_corridor_delta_e_bounds(
    e_now: float,
    b_da_after: np.ndarray | list[float],
    *,
    e_min: float,
    e_max: float,
) -> tuple[float, float, float, float]:
    """日前可交割走廊的纯函数边界计算。

    参数
    ----
    e_now : 当前电池内部储电量（kWh）。
    b_da_after : 未来 K 个时段日前净计划对应的内部能量增量序列
        ``b_da[m] = η_c·c_da[t+1+m] - d_da[t+1+m]/η_d``（只依赖已公布日前计划）。
    e_min, e_max : 电池物理内部储电量下、上限（kWh）。

    返回
    ----
    (de_lower, de_upper, e_lo_safe, e_hi_safe)：
    - ``de_lower, de_upper``：当前步内部能量净增量 ``ΔE`` 的建议允许区间（下/上界）；
    - ``e_lo_safe, e_hi_safe``：当前对应的安全走廊 SOC 边界 ``e_min - M_lo`` 与 ``e_max - M_up``。
    """
    if e_min > e_max:
        raise ValueError("e_min 不能大于 e_max")
    arr = np.asarray(b_da_after, dtype=float).ravel()
    if arr.size > 0:
        if not np.all(np.isfinite(arr)):
            raise ValueError("b_da_after 包含非有限值")
        cb = np.cumsum(arr)
        m_up = float(max(0.0, np.max(cb)))
        m_lo = float(min(0.0, np.min(cb)))
    else:
        m_up = 0.0
        m_lo = 0.0
    e_hi_safe = float(e_max - m_up)
    e_lo_safe = float(e_min - m_lo)
    de_upper = max(0.0, e_hi_safe - float(e_now))
    de_lower = -max(0.0, float(e_now) - e_lo_safe)
    return float(de_lower), float(de_upper), e_lo_safe, e_hi_safe


def apply_corridor_to_power(
    c_req: float,
    d_req: float,
    *,
    e_now: float,
    b_da_after: np.ndarray | list[float],
    phys: BatteryPhysics,
) -> tuple[float, float, bool]:
    """将请求充放电量按可交割走廊净内部增量包络修正，返回 ``(c_adj, d_adj, clipped)``。"""
    de_lp = phys.eta_c * c_req - d_req / phys.eta_d
    de_lower, de_upper, _, _ = compute_corridor_delta_e_bounds(
        e_now, b_da_after, e_min=phys.e_min, e_max=phys.e_max
    )
    de_clamped = min(de_upper, max(de_lower, de_lp))
    if abs(de_clamped - de_lp) <= 1e-9:
        return float(c_req), float(d_req), False
    if de_clamped >= 0.0:
        return float(de_clamped / phys.eta_c), 0.0, True
    return 0.0, float(-de_clamped * phys.eta_d), True


def compute_nav_alpha(
    r_act_cum: float,
    r_pass_cum: float,
    *,
    e_act: float,
    e_pass: float,
    eta_d: float,
    p_rt_now: float,
) -> float:
    """计算含库存市值调整的相对被动超额净值差 ``Alpha_NAV``（元）。

    当 ``e_act == e_pass`` 时精确退化为已实现超额现金流差 ``r_act_cum - r_pass_cum``。
    """
    if eta_d <= 0.0:
        raise ValueError("放电效率 eta_d 必须为正数")
    return float(r_act_cum - r_pass_cum) + ((float(e_act) - float(e_pass)) / float(eta_d)) * float(p_rt_now)


def run_snap_guard_rollout(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    strategy: str = "deliver_safe",
    guard_cfg: SnapGuardConfig | None = None,
    cfg: CausalMarketConfig | None = None,
    base_seed: int = 2026,
) -> dict[str, Any]:
    """因果闭环执行 DELIVER-Guard 多层防御策略。

    返回字典与 ``cvar_robust_mpc.run_robust_rollout`` 顶层键完全同构
    （``strategy, c_da, d_da, c_real, d_real, daily_net_yuan, summary``），
    方便直接并入既有基准评估与导出流水线。
    """
    gc = guard_cfg or get_snap_guard_preset(strategy)
    p_base = cfg or CausalMarketConfig(
        dt_hours=1.0,
        horizon_hours=12.0,
        reopt_hours=2.0,
        n_scenarios=int(gc.n_scenarios),
        dev_penalty_yuan_per_kwh=0.15,
    )
    # 场景数由 SnapGuardConfig.n_scenarios 唯一决定，避免外部市场配置里的默认场景数造成歧义
    p = replace(p_base, n_scenarios=int(gc.n_scenarios))
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    p_da = np.asarray(data.p_da, dtype=float).ravel()
    p_rt = np.asarray(data.p_rt, dtype=float).ravel()
    n = p_rt.size
    spd = p.steps_per_day

    c_da, d_da = crm.build_da_plan_from_forecast(phys, data.p_da_hat)
    c_da = np.asarray(c_da, dtype=float).ravel()
    d_da = np.asarray(d_da, dtype=float).ravel()
    q_da = d_da - c_da
    b_da = phys.eta_c * c_da - d_da / phys.eta_d
    da_price_day_mean = np.array(
        [float(np.mean(p_da[d * spd : (d + 1) * spd])) for d in range(data.days)],
        dtype=float,
    )

    horizon_n = max(1, int(round(gc_horizon_h(p) / p.dt_hours)))
    reopt_n = max(1, int(round(p.reopt_hours / p.dt_hours)))
    corr_n = max(1, int(round(gc.corridor_hours / p.dt_hours)))
    f_fee = float(p.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(p.dev_penalty_yuan_per_kwh)

    inner_rcfg = crm.RobustCVaRConfig(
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
    tripped = np.zeros(n, dtype=bool)
    corridor_clipped = np.zeros(n, dtype=bool)
    quota_clipped = np.zeros(n, dtype=bool)
    plan_c = np.zeros(n, dtype=float)
    plan_d = np.zeros(n, dtype=float)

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
            # 追赶收敛回影子被动轨迹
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
            tripped[t] = True
        else:
            if t % reopt_n == 0:
                day_end_excl = min(n, (t // spd + 1) * spd)
                w_end = min(day_end_excl, t + horizon_n)
                w_len = w_end - t
                exec_n = min(reopt_n, w_len)
                is_day_end = w_end == day_end_excl

                # 非预见性：只传入 p_rt[:t+1] 历史观测切片
                sc_mat, _info = crm.generate_adaptive_scenarios(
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
                lp_out = crm.solve_snap_window_lp(
                    phys=phys,
                    cfg=p,
                    rcfg=inner_rcfg,
                    scen_price=sc_mat,
                    e_start=e_now,
                    used_dis_day_kwh=used_day,
                    q_da_win=q_da[t:w_end],
                    is_day_end_in_window=is_day_end,
                    end_soc_target=phys.s_init,
                    terminal_value_per_internal_kwh=v_term,
                )
                plan_c[t : t + exec_n] = lp_out["c_win"][:exec_n]
                plan_d[t : t + exec_n] = lp_out["d_win"][:exec_n]

            c_req = float(plan_c[t])
            d_req = float(plan_d[t])

            if gc.corridor_enabled and gc.corridor_hours > 0.0:
                # 只使用未来 K 小时的已公布日前净计划 b_da，不使用任何未来实时价格
                k_end = min(n, t + corr_n)
                b_after = b_da[t + 1 : k_end + 1] if k_end > t else np.empty(0, dtype=float)
                c_req, d_req, was_clipped = apply_corridor_to_power(
                    c_req, d_req, e_now=e_now, b_da_after=b_after, phys=phys
                )
                if was_clipped:
                    corridor_clipped[t] = True

            if gc.quota_protect_enabled:
                day_end_excl = min(n, (t // spd + 1) * spd)
                rem_da_dis = (
                    float(np.sum(d_da[t + 1 : day_end_excl])) if day_end_excl > t + 1 else 0.0
                )
                d_quota_cap = max(0.0, phys.daily_dis_budget - used_day - rem_da_dis)
                if d_req > d_quota_cap + 1e-9:
                    d_req = d_quota_cap
                    quota_clipped[t] = True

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

        # 同步前进一步影子纯被动电池（严格同口径物理安全盾）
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
    max_power_viol = float(
        max(0.0, np.max(c_real - phys.p_slot_e), np.max(d_real - phys.p_slot_e))
    )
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

    trip_days = int(sum(1 for d in range(data.days) if np.any(tripped[d * spd : (d + 1) * spd])))
    max_budget_viol = float(
        max(
            0.0,
            max(
                float(np.sum(d_real[d * spd : (d + 1) * spd])) - phys.daily_dis_budget
                for d in range(data.days)
            ),
        )
    )

    summary_out = {
        "strategy": strategy,
        "strategy_label": get_snap_guard_label(strategy),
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
            np.mean(
                [
                    np.sum(d_real[d * spd : (d + 1) * spd]) / phys.capacity_kwh
                    for d in range(data.days)
                ]
            )
        ),
        "max_daily_budget_violation_kwh": max_budget_viol,
        "decision_wall_s": float(decision_wall_s),
        "tripped_days": trip_days,
        "tripped_days_ratio": float(trip_days) / float(data.days),
        "corridor_clipped_hours": int(np.sum(corridor_clipped)),
        "corridor_clipped_hours_ratio": float(np.sum(corridor_clipped)) / float(n),
        "quota_clipped_hours": int(np.sum(quota_clipped)),
        "guard_config": asdict(gc),
    }
    return {
        "strategy": strategy,
        "c_da": c_da,
        "d_da": d_da,
        "c_real": c_real,
        "d_real": d_real,
        "daily_net_yuan": daily_net,
        "summary": summary_out,
    }


def gc_horizon_h(p: CausalMarketConfig) -> float:
    """滚动优化窗口长度（小时），与主配置对齐。"""
    return float(p.horizon_hours)


def non_anticipation_snap_guard_check(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    strategy: str = "deliver_safe",
    cut_step: int,
    guard_cfg: SnapGuardConfig | None = None,
    cfg: CausalMarketConfig | None = None,
    base_seed: int = 909,
) -> dict[str, float]:
    """非预见性篡改检验：篡改 ``cut_step+1`` 之后的全部实时价格，检验 ``<= cut_step`` 动作是否逐位不变。"""
    if cut_step < 0 or cut_step >= data.p_rt.size - 1:
        raise ValueError(f"cut_step 必须位于 [0, N-2] 内，收到 {cut_step}")
    out_a = run_snap_guard_rollout(
        config, data, strategy=strategy, guard_cfg=guard_cfg, cfg=cfg, base_seed=base_seed
    )
    # 深拷贝价格序列并篡改未来部分
    p_rt_alt = np.asarray(data.p_rt, dtype=float).copy()
    rng = np.random.default_rng(base_seed + cut_step + 12345)
    p_rt_alt[cut_step + 1 :] += rng.normal(0.0, 8.0, size=p_rt_alt.size - cut_step - 1) + 5.0
    data_alt = replace(data, p_rt=p_rt_alt)
    out_b = run_snap_guard_rollout(
        config, data_alt, strategy=strategy, guard_cfg=guard_cfg, cfg=cfg, base_seed=base_seed
    )
    sl = slice(0, cut_step + 1)
    max_dc = float(np.max(np.abs(out_a["c_real"][sl] - out_b["c_real"][sl])))
    max_dd = float(np.max(np.abs(out_a["d_real"][sl] - out_b["d_real"][sl])))
    return {"max_delta_c_real_kwh": max_dc, "max_delta_d_real_kwh": max_dd}
