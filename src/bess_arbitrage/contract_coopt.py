"""中长期合约与日前现货联合投标优化（两阶段随机 MILP + CVaR 尾部风控 + 物理头寸约束）。

核心思想（与 ``contract_settlement.py`` 结算公式严格同源）：
- 第一阶段（日前申报时刻冻结、对全部场景共享）：日前充电电量 ``c_da``、放电电量 ``d_da``、
  SOC 递推（硬 0-1 互斥杜绝负电价同时充放）与中长期净合约头寸 ``q_c = q_sell - q_buy``。
- 第二阶段（场景 ``s``）：由给定履约率矩阵 ``kc[s,t], kd[s,t]`` 得实际电量
  ``c_real = kc*c_da``、``d_real = kd*d_da``，实时结算价 ``p_rt[s,t]`` 已知于场景中。
- 防裸投机物理头寸约束：买入合约 ``q_buy[t] <= hedge_ratio_cap * c_da[t]``、卖出合约
  ``q_sell[t] <= hedge_ratio_cap * d_da[t]``，另受总名义合约预算约束，保证中长期合约始终
  用于对冲物理充放电头寸而非脱离实体裸炒差价。
- 目标函数：``max (1-w)*E[R] + w*CVaR_alpha(R)``（下尾 CVaR 采用 Rockafellar-Uryasev 线性化），
  互斥下 ``|q_da| = c_da + d_da`` 使免考带宽严格线性，优化器内目标与事后 ``settle_three_layer``
  逐场景重算完全对账（残差达机器精度）。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

from bess_arbitrage.contract_settlement import ThreeLayerSettlementConfig, settle_three_layer


@dataclass(frozen=True)
class ContractCooptConfig:
    """联合投标优化参数（电量单位 kWh，时间步 dt_hours）。"""

    dt_hours: float = 1.0
    power_kw: float = 500.0
    capacity_kwh: float = 1000.0
    soc_min_kwh: float = 50.0
    soc_init_kwh: float = 500.0
    eta_c: float = 0.95
    eta_d: float = 0.95
    hedge_ratio_cap: float = 1.0
    allow_contract_sell: bool = False
    max_total_contract_kwh: float | None = None
    dev_band_ratio: float = 0.10
    dev_band_abs_kwh: float = 0.0
    dev_penalty_yuan_per_kwh: float = 0.15
    tail_alpha: float = 0.10
    risk_weight: float = 0.0
    charge_extra_fee_yuan_per_kwh: float = 0.0
    system_run_fee_yuan_per_kwh: float = 0.0

    def __post_init__(self) -> None:
        if self.power_kw <= 0 or self.capacity_kwh <= 0 or self.dt_hours <= 0:
            raise ValueError("功率、容量与步长必须为正")
        if not (0.0 <= self.soc_min_kwh <= self.soc_init_kwh <= self.capacity_kwh):
            raise ValueError("SOC 范围需满足 0 <= soc_min <= soc_init <= capacity")
        if not (0.0 < self.eta_c <= 1.0 and 0.0 < self.eta_d <= 1.0):
            raise ValueError("充放电效率须在 (0,1] 内")
        if self.hedge_ratio_cap < 0 or (self.max_total_contract_kwh is not None and self.max_total_contract_kwh < 0):
            raise ValueError("合约头寸比例上限与预算不得为负")
        if not (0.0 < self.tail_alpha < 1.0) or not (0.0 <= self.risk_weight <= 1.0):
            raise ValueError("tail_alpha 须在 (0,1)，risk_weight 须在 [0,1]")


def evaluate_fixed_plan_scenarios(
    c_da: np.ndarray,
    d_da: np.ndarray,
    q_c: np.ndarray,
    p_da: np.ndarray,
    p_c: np.ndarray,
    p_rt_scenarios: np.ndarray,
    kc_scenarios: np.ndarray,
    kd_scenarios: np.ndarray,
    cfg: ContractCooptConfig,
) -> dict[str, Any]:
    """冻结一阶段计划后，调用 ``settle_three_layer`` 对每条场景独立精确结算并汇总分布指标。"""
    p_da = np.asarray(p_da, dtype=float).ravel()
    p_c_arr = np.asarray(p_c, dtype=float).ravel()
    if p_c_arr.size == 1:
        p_c_arr = np.full_like(p_da, float(p_c_arr[0]))
    s_cfg = ThreeLayerSettlementConfig(
        coverage_ratio=0.0,
        dev_band_ratio=cfg.dev_band_ratio,
        dev_band_abs_kwh=cfg.dev_band_abs_kwh,
        dev_penalty_yuan_per_kwh=cfg.dev_penalty_yuan_per_kwh,
        charge_extra_fee_yuan_per_kwh=cfg.charge_extra_fee_yuan_per_kwh,
        system_run_fee_yuan_per_kwh=cfg.system_run_fee_yuan_per_kwh,
    )
    totals, pens, cfds, res_max = [], [], [], 0.0
    for s in range(len(p_rt_scenarios)):
        c_r = np.asarray(kc_scenarios[s], dtype=float) * c_da
        d_r = np.asarray(kd_scenarios[s], dtype=float) * d_da
        out = settle_three_layer(c_da, d_da, c_r, d_r, p_da, p_rt_scenarios[s], q_c, p_c_arr, s_cfg)["summary"]
        totals.append(out["total_net_yuan"])
        pens.append(out["penalty_yuan"])
        cfds.append(out["cfd_net_yuan"])
        res_max = max(res_max, out["identity_residual_yuan"], out["energy_volume_residual_kwh"])
    arr = np.asarray(totals, dtype=float)
    alpha = float(cfg.tail_alpha)
    k_tail = max(1, int(np.ceil(alpha * len(arr))))
    cvar = float(np.mean(np.sort(arr)[:k_tail]))
    return {
        "n_scenarios": int(len(arr)),
        "mean_net_yuan": float(np.mean(arr)),
        "std_net_yuan": float(np.std(arr, ddof=0)),
        "p05_net_yuan": float(np.percentile(arr, 5)),
        "min_net_yuan": float(np.min(arr)),
        "cvar_tail_mean_yuan": cvar,
        "mean_penalty_yuan": float(np.mean(pens)),
        "mean_cfd_yuan": float(np.mean(cfds)),
        "max_settlement_residual": float(res_max),
    }


def solve_contract_spot_coopt(
    p_da: np.ndarray,
    p_c: np.ndarray,
    p_rt_scenarios: np.ndarray,
    kc_scenarios: np.ndarray,
    kd_scenarios: np.ndarray,
    cfg: ContractCooptConfig | None = None,
) -> dict[str, Any]:
    """求解给定风险权重下的合约-现货两阶段随机 MILP，返回一阶段冻结计划与训练集表现。

    ``q_c = q_sell - q_buy`` 只依赖日前申报变量（第一阶段），对全部场景严格共享（非预见）。
    """
    c = cfg or ContractCooptConfig()
    pda = np.asarray(p_da, dtype=float).ravel()
    pc = np.asarray(p_c, dtype=float).ravel()
    if pc.size == 1:
        pc = np.full_like(pda, float(pc[0]))
    T = int(pda.size)
    S = int(np.asarray(p_rt_scenarios).shape[0])
    prt = np.asarray(p_rt_scenarios, dtype=float)
    kc = np.asarray(kc_scenarios, dtype=float)
    kd = np.asarray(kd_scenarios, dtype=float)
    for name, arr in (("p_rt_scenarios", prt), ("kc", kc), ("kd", kd)):
        if arr.shape != (S, T):
            raise ValueError(f"{name} 形状应为 ({S},{T})，实际 {arr.shape}")
    if not (0.0 < kc.min() and kc.max() <= 1.5 and 0.0 <= kd.min() and kd.max() <= 1.5):
        raise ValueError("履约率矩阵应在合理物理区间内")
    w = float(c.risk_weight)
    alpha = float(c.tail_alpha)
    pen = float(c.dev_penalty_yuan_per_kwh)
    fees_c = float(c.charge_extra_fee_yuan_per_kwh + c.system_run_fee_yuan_per_kwh)

    # 一阶段 6T：c, d, e, z, qb, qs；每场景 2T：hp, hn；尾部：zeta(自由), u[0..S-1](>=0)
    n_da = 6 * T
    scen_stride = 2 * T
    zeta_idx = n_da + S * scen_stride
    u_base = zeta_idx + 1
    n_var = u_base + S

    i_c = np.arange(0, T)
    i_d = np.arange(T, 2 * T)
    i_e = np.arange(2 * T, 3 * T)
    i_z = np.arange(3 * T, 4 * T)
    i_qb = np.arange(4 * T, 5 * T)
    i_qs = np.arange(5 * T, 6 * T)

    # 场景收益 R_s 对变量的稀疏线性系数列表
    profit_map: list[tuple[np.ndarray, np.ndarray]] = []
    obj = np.zeros(n_var, dtype=float)  # milp 求最小化：min (1-w)E[-R] + w*(zeta + 1/(alpha*S) sum u)
    for s in range(S):
        sb = n_da + s * scen_stride
        hp, hn = sb + np.arange(0, T), sb + np.arange(T, 2 * T)
        coef_c = -pda - (kc[s] - 1.0) * prt[s] - fees_c * kc[s]
        coef_d = pda + (kd[s] - 1.0) * prt[s]
        coef_qb = pda - pc
        coef_qs = pc - pda
        cols = np.concatenate([i_c, i_d, i_qb, i_qs, hp, hn])
        vals = np.concatenate([coef_c, coef_d, coef_qb, coef_qs, np.full(T, -pen), np.full(T, -pen)])
        profit_map.append((cols, vals))
    obj = np.zeros(n_var, dtype=float)
    for cols, vals in profit_map:
        np.add.at(obj, cols, -(1.0 - w) / S * vals)
    obj[zeta_idx] = w
    for s in range(S):
        obj[u_base + s] = w / (alpha * S)

    # 等式：SOC 递推 T 条 + 末端闭合 1 条
    er, ec, ev, b_eq = [], [], [], []
    r = 0
    for t in range(T):
        er.extend([r, r, r])
        ec.extend([int(i_e[t]), int(i_c[t]), int(i_d[t])])
        ev.extend([1.0, -c.eta_c, 1.0 / c.eta_d])
        b_eq.append(float(c.soc_init_kwh) if t == 0 else 0.0)
        if t > 0:
            er.append(r)
            ec.append(int(i_e[t - 1]))
            ev.append(-1.0)
        r += 1
    er.append(r)
    ec.append(int(i_e[T - 1]))
    ev.append(1.0)
    b_eq.append(float(c.soc_init_kwh))

    # 不等式约束（全部写成 A_ub x <= b_ub）
    ur, uc, uv, b_ub = [], [], [], []
    ru = 0

    def put_ub(cols_: list[int] | np.ndarray, vals_: list[float] | np.ndarray, rhs: float) -> None:
        nonlocal ru
        cols_l, vals_l = list(cols_), list(vals_)
        ur.extend([ru] * len(cols_l))
        uc.extend([int(x) for x in cols_l])
        uv.extend([float(v) for v in vals_l])
        b_ub.append(float(rhs))
        ru += 1

    slot_cap = float(c.power_kw) * float(c.dt_hours)
    for t in range(T):
        put_ub([i_c[t], i_z[t]], [1.0, -slot_cap], 0.0)            # c_t <= slot_cap*z_t
        put_ub([i_d[t], i_z[t]], [1.0, slot_cap], slot_cap)        # d_t <= slot_cap*(1-z_t)
        # 物理头寸约束：qb_t <= cap_ratio*c_t, qs_t <= cap_ratio*d_t
        put_ub([i_qb[t], i_c[t]], [1.0, -c.hedge_ratio_cap], 0.0)
        put_ub([i_qs[t], i_d[t]], [1.0, -c.hedge_ratio_cap], 0.0)

    if c.max_total_contract_kwh is not None:
        put_ub(np.concatenate([i_qb, i_qs]), np.ones(2 * T), float(c.max_total_contract_kwh))

    for s in range(S):
        sb = n_da + s * scen_stride
        hp, hn = sb + np.arange(0, T), sb + np.arange(T, 2 * T)
        for t in range(T):
            # q_net - q_da = (kd-1)*d_t - (kc-1)*c_t；偏差超正带宽：q_net-q_da - band - hp_t <= 0
            # 注意互斥下 |q_da| = c_t + d_t 严格成立，故 band = r_band*(c_t+d_t)+b_abs 精确线性
            band_r = float(c.dev_band_ratio)
            put_ub(
                [hp[t], i_c[t], i_d[t]],
                [-1.0, -(kc[s, t] - 1.0) - band_r, (kd[s, t] - 1.0) - band_r],
                float(c.dev_band_abs_kwh),
            )
            # 负偏差超带宽：-(q_net-q_da) - band - hn_t <= 0
            put_ub(
                [hn[t], i_c[t], i_d[t]],
                [-1.0, (kc[s, t] - 1.0) - band_r, -(kd[s, t] - 1.0) - band_r],
                float(c.dev_band_abs_kwh),
            )
        # CVaR 约束 u_s >= -R_s - zeta  <=>  -u_s - R_s - zeta <= 0（b_rhs=0）
        cols, vals = profit_map[s]
        # -R_s 的系数即 -vals；连同 -u_s 与 -zeta
        all_cols = np.concatenate([cols, [u_base + s, zeta_idx]])
        all_vals = np.concatenate([-vals, [-1.0, -1.0]])
        put_ub(all_cols, all_vals, 0.0)

    lb = np.zeros(n_var, dtype=float)
    ub = np.full(n_var, np.inf, dtype=float)
    ub[i_c] = slot_cap
    ub[i_d] = slot_cap
    lb[i_e] = float(c.soc_min_kwh)
    ub[i_e] = float(c.capacity_kwh)
    ub[i_z] = 1.0
    # 单时段合约上限放宽到物理槽容量（实际由 hedge_ratio_cap 约束进一步收紧）
    ub[i_qb] = slot_cap * max(1.0, c.hedge_ratio_cap)
    ub[i_qs] = slot_cap * max(1.0, c.hedge_ratio_cap) if c.allow_contract_sell else 0.0
    lb[zeta_idx] = -np.inf

    integrality = np.zeros(n_var, dtype=int)
    integrality[i_z] = 1
    A_eq = coo_matrix((ev, (er, ec)), shape=(len(b_eq), n_var)).tocsr()
    A_ub = coo_matrix((uv, (ur, uc)), shape=(len(b_ub), n_var)).tocsr()

    res = milp(
        c=obj,
        integrality=integrality,
        bounds=Bounds(lb, ub),
        constraints=(LinearConstraint(A_eq, np.array(b_eq), np.array(b_eq)), LinearConstraint(A_ub, -np.inf, np.array(b_ub))),
        options={"mip_rel_gap": 1e-6, "time_limit": 60.0},
    )
    if not res.success or res.x is None:
        raise RuntimeError(f"合约-现货联合 MILP 未收敛：{res.message}")

    x = res.x
    c_da, d_da = np.round(x[i_c], 8), np.round(x[i_d], 8)
    q_c = np.round(x[i_qs] - x[i_qb], 8)
    train_eval = evaluate_fixed_plan_scenarios(c_da, d_da, q_c, pda, pc, prt, kc, kd, c)
    return {
        "c_da": c_da.tolist(),
        "d_da": d_da.tolist(),
        "q_c": q_c.tolist(),
        "e_da": np.round(x[i_e], 6).tolist(),
        "solver_status": str(res.message),
        "solver_objective": float(res.fun),
        "mip_gap": float(getattr(res, "mip_gap", 0.0) or 0.0),
        "config": asdict(c),
        "train_eval": train_eval,
    }


def evaluate_plan_on_test(
    plan: dict[str, Any],
    p_da: np.ndarray,
    p_c: np.ndarray,
    p_rt_test: np.ndarray,
    kc_test: np.ndarray,
    kd_test: np.ndarray,
    cfg: ContractCooptConfig,
) -> dict[str, Any]:
    """把求解好的计划冻结后放到独立盲测场景集上重结算（不重新求解）。"""
    out = evaluate_fixed_plan_scenarios(
        np.asarray(plan["c_da"], dtype=float),
        np.asarray(plan["d_da"], dtype=float),
        np.asarray(plan["q_c"], dtype=float),
        p_da, p_c, p_rt_test, kc_test, kd_test, cfg,
    )
    out["contract_energy_abs_kwh"] = float(np.sum(np.abs(np.asarray(plan["q_c"], dtype=float))))
    out["charge_total_kwh"] = float(np.sum(plan["c_da"]))
    out["discharge_total_kwh"] = float(np.sum(plan["d_da"]))
    return out
