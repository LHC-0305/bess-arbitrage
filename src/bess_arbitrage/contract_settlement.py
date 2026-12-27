"""中长期合约 + 日前现货 + 实时偏差三层结算引擎（纯函数、可手算复算）。

约定符号（与 ``mfr_governor`` 原生结算公式完全一致）：
- ``q_da = d_da - c_da``：日前申报净放电电量（正=净上网售电，负=净购电充电），单位 kWh；
- ``q_net = d_real - c_real``：实际净放电电量；
- ``q_c``：中长期净合约电量（同号约定：正=卖出电量合约，负=买入电量合约），默认由
  ``build_charge_contract_positions`` 生成：仅对日前充电计划锁仓 ``q_c = -cov * c_da <= 0``。

三段式电能结算恒等式（收入为正，购电为负）::

    R_3seg = q_c * p_c + (q_da - q_c) * p_da + (q_net - q_da) * p_rt
           = [q_da * p_da + (q_net - q_da) * p_rt] + q_c * (p_c - p_da)
           = R_spot2 + R_cfd

电量三段分解严格满足 ``q_c + (q_da - q_c) + (q_net - q_da) = q_net``（电量守恒）。
超额偏差考核沿用现有引擎的超带宽绝对值规则（参数化近似，非某省细则逐条原文）。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np

RECONCILE_TOL_YUAN = 1e-8


@dataclass(frozen=True)
class ThreeLayerSettlementConfig:
    """三层结算参数（默认值与 CausalMarketConfig 默认考核参数保持一致）。"""

    coverage_ratio: float = 0.0
    dev_band_ratio: float = 0.10
    dev_band_abs_kwh: float = 0.0
    dev_penalty_yuan_per_kwh: float = 0.15
    charge_extra_fee_yuan_per_kwh: float = 0.0
    system_run_fee_yuan_per_kwh: float = 0.0
    lock_charge_only: bool = True

    def __post_init__(self) -> None:
        if not (0.0 <= float(self.coverage_ratio) <= 1.0):
            raise ValueError(f"中长期覆盖率 coverage_ratio 必须位于 [0, 1]，收到 {self.coverage_ratio}")
        if float(self.dev_band_ratio) < 0.0 or float(self.dev_penalty_yuan_per_kwh) < 0.0:
            raise ValueError("偏差带宽比例与考核单价不得为负")


def build_charge_contract_positions(
    c_da: np.ndarray | list[float],
    d_da: np.ndarray | list[float] | None = None,
    coverage_ratio: float = 0.0,
    lock_charge_only: bool = True,
) -> np.ndarray:
    """依据**日前计划**（事前已知）生成中长期净合约电量曲线 ``q_c``。

    默认 ``lock_charge_only=True``：仅锁定日前充电购电计划 ``q_c = -cov * max(0, c_da)``，
    不锁定放电上网电量。该函数只读取 ``c_da`` / ``d_da``，绝不读取实际执行 ``c_real`` /
    ``d_real``，因此合约头寸在日前申报后即冻结，天然满足非预见性。
    """
    cov = float(coverage_ratio)
    if not (0.0 <= cov <= 1.0):
        raise ValueError(f"coverage_ratio 需在 [0,1] 内，收到 {cov}")
    cd = np.asarray(c_da, dtype=float).ravel()
    if lock_charge_only or d_da is None:
        return -cov * np.maximum(0.0, cd)
    dd = np.asarray(d_da, dtype=float).ravel()
    if dd.size != cd.size:
        raise ValueError("c_da 与 d_da 长度不一致")
    return cov * (dd - cd)


def settle_three_layer(
    c_da: np.ndarray | list[float],
    d_da: np.ndarray | list[float],
    c_real: np.ndarray | list[float],
    d_real: np.ndarray | list[float],
    p_da: np.ndarray | list[float],
    p_rt: np.ndarray | list[float],
    q_c: np.ndarray | list[float],
    p_c: np.ndarray | list[float],
    cfg: ThreeLayerSettlementConfig | None = None,
    days: int | None = None,
) -> dict[str, Any]:
    """对给定的日前计划与实际执行轨迹执行三层结算，返回汇总与现金流对账残差。"""
    c = cfg or ThreeLayerSettlementConfig()
    arrays = {
        "c_da": np.asarray(c_da, dtype=float).ravel(),
        "d_da": np.asarray(d_da, dtype=float).ravel(),
        "c_real": np.asarray(c_real, dtype=float).ravel(),
        "d_real": np.asarray(d_real, dtype=float).ravel(),
        "p_da": np.asarray(p_da, dtype=float).ravel(),
        "p_rt": np.asarray(p_rt, dtype=float).ravel(),
        "q_c": np.asarray(q_c, dtype=float).ravel(),
        "p_c": np.asarray(p_c, dtype=float).ravel(),
    }
    n = arrays["p_da"].size
    pc_in = arrays["p_c"]
    if pc_in.size == 1:
        arrays["p_c"] = np.full(n, float(pc_in[0]), dtype=float)
    elif pc_in.size == 24 and n > 0 and n % 24 == 0:
        arrays["p_c"] = np.tile(pc_in, n // 24)
    for k, arr in arrays.items():
        if arr.size != n:
            raise ValueError(f"数组长度不一致：{k}={arr.size}，期望 {n}")
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{k} 含非有限数值")

    c_da_v, d_da_v = arrays["c_da"], arrays["d_da"]
    c_r, d_r = arrays["c_real"], arrays["d_real"]
    p_da_v, p_rt_v = arrays["p_da"], arrays["p_rt"]
    q_c_v, p_c_v = arrays["q_c"], arrays["p_c"]

    q_da = d_da_v - c_da_v
    q_net = d_r - c_r
    # 三段电量：合约电量、日前与合约之差、实际与日前之差
    q_seg_c = q_c_v
    q_seg_da = q_da - q_c_v
    q_seg_rt = q_net - q_da
    vol_res = float(np.max(np.abs(q_seg_c + q_seg_da + q_seg_rt - q_net))) if n else 0.0

    r_seg_c = q_seg_c * p_c_v
    r_seg_da = q_seg_da * p_da_v
    r_seg_rt = q_seg_rt * p_rt_v
    r_3seg_vec = r_seg_c + r_seg_da + r_seg_rt
    r_spot2_vec = q_da * p_da_v + (q_net - q_da) * p_rt_v
    r_cfd_vec = q_c_v * (p_c_v - p_da_v)

    band = float(c.dev_band_ratio) * np.abs(q_da) + float(c.dev_band_abs_kwh)
    dev_excess_kwh = np.maximum(0.0, np.abs(q_net - q_da) - band)
    pen_vec = dev_excess_kwh * float(c.dev_penalty_yuan_per_kwh)
    fee_vec = float(c.charge_extra_fee_yuan_per_kwh) * c_r + float(c.system_run_fee_yuan_per_kwh) * c_r
    net_vec = r_3seg_vec - pen_vec - fee_vec

    total_net = float(np.sum(net_vec))
    recon = float(
        abs(
            total_net
            - (
                float(np.sum(r_spot2_vec))
                + float(np.sum(r_cfd_vec))
                - float(np.sum(pen_vec))
                - float(np.sum(fee_vec))
            )
        )
    )
    seg_formula_res = float(np.max(np.abs(r_3seg_vec - (r_spot2_vec + r_cfd_vec)))) if n else 0.0

    summary: dict[str, Any] = {
        "coverage_ratio": float(c.coverage_ratio),
        "total_net_yuan": total_net,
        "cfd_net_yuan": float(np.sum(r_cfd_vec)),
        "spot2_net_no_pen_fee_yuan": float(np.sum(r_spot2_vec)),
        "elec_3seg_net_yuan": float(np.sum(r_3seg_vec)),
        "penalty_yuan": float(np.sum(pen_vec)),
        "charge_and_sys_fee_yuan": float(np.sum(fee_vec)),
        "dev_excess_total_kwh": float(np.sum(dev_excess_kwh)),
        "contract_energy_total_kwh": float(np.sum(q_c_v)),
        "identity_residual_yuan": recon,
        "energy_volume_residual_kwh": vol_res,
        "seg_algebra_residual_yuan": seg_formula_res,
        "config": asdict(c),
    }

    if days is not None and int(days) > 0 and n % int(days) == 0:
        spd = n // int(days)
        dn = net_vec.reshape(int(days), spd).sum(axis=1)
        tail_n = max(1, int(np.ceil(0.05 * int(days))))
        worst_sorted = np.sort(dn)
        summary.update(
            {
                "days": int(days),
                "mean_daily_net_yuan": float(np.mean(dn)),
                "std_daily_net_yuan": float(np.std(dn, ddof=0)),
                "min_daily_net_yuan": float(np.min(dn)),
                "p05_daily_net_yuan": float(np.percentile(dn, 5)),
                "b5_tail_mean_yuan": float(np.mean(worst_sorted[:tail_n])),
                "daily_net_yuan": [float(v) for v in dn],
            }
        )
    return {"summary": summary, "net_vec": net_vec, "r_cfd_vec": r_cfd_vec, "pen_vec": pen_vec}


def expand_contract_price_24(p_c_24: np.ndarray | list[float], n: int) -> np.ndarray:
    """把 24 时点合约价曲线（或标量常数价格）扩展为长度 n 的逐时序列。"""
    arr = np.asarray(p_c_24, dtype=float).ravel()
    if arr.size == 1:
        return np.full(int(n), float(arr[0]), dtype=float)
    if arr.size != 24 or n % 24 != 0:
        raise ValueError("p_c 曲线必须为标量或长度 24，且 n 为 24 的整数倍")
    return np.tile(arr, n // 24)


def sweep_coverage_and_penalty(
    c_da: np.ndarray,
    d_da: np.ndarray,
    c_real: np.ndarray,
    d_real: np.ndarray,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    p_c: np.ndarray | list[float] | float,
    coverages: list[float] | tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
    penalties: list[float] | tuple[float, ...] = (0.0, 0.15, 0.4),
    base_cfg: ThreeLayerSettlementConfig | None = None,
    days: int = 28,
) -> list[dict[str, Any]]:
    """在同一物理执行轨迹上批量评估（覆盖率 × 偏差考核单价）组合（纯结算重放）。"""
    base = base_cfg or ThreeLayerSettlementConfig()
    n = np.asarray(p_da).size
    p_c_full = expand_contract_price_24(p_c, n)
    if p_c_full.size != n:
        raise ValueError("p_c 长度与仿真序列长度不一致")

    rows: list[dict[str, Any]] = []
    for pen_rate in penalties:
        group_start = len(rows)
        for cov in coverages:
            q_c = build_charge_contract_positions(c_da, d_da, cov, base.lock_charge_only)
            scfg = ThreeLayerSettlementConfig(
                coverage_ratio=float(cov),
                dev_band_ratio=float(base.dev_band_ratio),
                dev_band_abs_kwh=float(base.dev_band_abs_kwh),
                dev_penalty_yuan_per_kwh=float(pen_rate),
                charge_extra_fee_yuan_per_kwh=float(base.charge_extra_fee_yuan_per_kwh),
                system_run_fee_yuan_per_kwh=float(base.system_run_fee_yuan_per_kwh),
                lock_charge_only=bool(base.lock_charge_only),
            )
            res = settle_three_layer(c_da, d_da, c_real, d_real, p_da, p_rt, q_c, p_c_full, scfg, days=days)
            s = res["summary"]
            rows.append(
                {
                    "coverage_ratio": float(cov),
                    "dev_penalty_yuan_per_kwh": float(pen_rate),
                    "mean_daily_net_yuan": float(s["mean_daily_net_yuan"]),
                    "total_net_yuan": float(s["total_net_yuan"]),
                    "std_daily_net_yuan": float(s["std_daily_net_yuan"]),
                    "min_daily_net_yuan": float(s["min_daily_net_yuan"]),
                    "p05_daily_net_yuan": float(s["p05_daily_net_yuan"]),
                    "b5_tail_mean_yuan": float(s["b5_tail_mean_yuan"]),
                    "cfd_net_yuan": float(s["cfd_net_yuan"]),
                    "penalty_yuan": float(s["penalty_yuan"]),
                    "contract_energy_total_kwh": float(s["contract_energy_total_kwh"]),
                    "identity_residual_yuan": float(s["identity_residual_yuan"]),
                    "daily_net_list": s["daily_net_yuan"],
                    "hedge_effect_vs_zero_cov": {},
                }
            )
        # 与同一考核单价下 cov=0 基准对比波动削减与尾部改善
        b0 = rows[group_start]
        std0 = max(b0["std_daily_net_yuan"], 1e-12)
        for j in range(group_start, len(rows)):
            rj = rows[j]
            rj["hedge_effect_vs_zero_cov"] = {
                "std_reduction_ratio": float(1.0 - rj["std_daily_net_yuan"] / std0) if std0 > 1e-11 else 0.0,
                "b5_improvement_yuan": float(rj["b5_tail_mean_yuan"] - b0["b5_tail_mean_yuan"]),
                "mean_daily_delta_yuan": float(rj["mean_daily_net_yuan"] - b0["mean_daily_net_yuan"]),
            }
    return rows


def optimal_min_variance_coverage(
    spot_daily_net: np.ndarray | list[float],
    unit_cov_increment_daily: np.ndarray | list[float],
    lower: float = 0.0,
    upper: float = 1.0,
) -> dict[str, float]:
    """中长期覆盖率的最小方差闭式解（OLS 对冲比率形式）。

    由结算公式可证：考核与费用项不依赖 ``cov``，总日收益对覆盖率严格线性::

        R(cov) = S + cov * u

    其中 ``S`` 为 ``cov=0`` 的日收益序列，``u`` 为覆盖率从 0 增至 1 的日收益增量。
    最小化 ``Var(R(cov)) = Var(S) + 2*cov*Cov(S,u) + cov^2*Var(u)`` 得::

        cov_raw = -Cov(S, u) / Var(u)

    截断到 ``[lower, upper]`` 后为约束最优覆盖率。若 ``Var(u)≈0`` 说明合约增量无波动，
    返回 ``cov_raw=0.0`` 并标记 ``degenerate_variance=True``。
    """
    s = np.asarray(spot_daily_net, dtype=float).ravel()
    u = np.asarray(unit_cov_increment_daily, dtype=float).ravel()
    if s.size != u.size or s.size < 2:
        raise ValueError("输入日收益序列长度必须一致且不少于 2 天")
    if not (0.0 <= lower < upper):
        raise ValueError("边界需满足 0 <= lower < upper")
    vu = float(np.var(u, ddof=0))
    cov_su = float(np.mean((s - np.mean(s)) * (u - np.mean(u))))
    degenerate = bool(vu < 1e-18)
    cov_raw = 0.0 if degenerate else float(-cov_su / vu)
    cov_star = float(min(max(cov_raw, lower), upper))
    r0 = s
    rs = s + cov_star * u
    v0 = float(np.var(r0, ddof=0))
    vs = float(np.var(rs, ddof=0))
    return {
        "cov_star": cov_star,
        "cov_raw_unconstrained": cov_raw,
        "var_s0": v0,
        "var_at_cov_star": vs,
        "var_reduction_ratio": float(1.0 - vs / v0) if v0 > 1e-18 else 0.0,
        "corr_s_u": float(cov_su / np.sqrt(max(float(np.var(s, ddof=0)) * vu, 1e-30))) if not degenerate else 0.0,
        "mean_daily_at_cov0": float(np.mean(s)),
        "mean_daily_at_cov_star": float(np.mean(rs)),
        "degenerate_variance": float(degenerate),
    }
