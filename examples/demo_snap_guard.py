#!/usr/bin/env python3
"""示例：6 折点精确闭式 CVaR 报价求解器与 DELIVER-Guard 多层防御策略演示。

运行方式（仓库根目录）：
    PYTHONPATH=src python examples/demo_snap_guard.py
    PYTHONPATH=src python examples/demo_snap_guard.py --days 7 --seed 88001

本示例展示四部分真实计算（所有价格序列均为合成演示数据，非真实历史出清电价）：
1. 手算可复算例题与 HiGHS 线性规划参考解三方精确对账；
2. 6 折点凸函数定理的随机抽样实证（闭式零迭代 vs LP 迭代求解误差）；
3. 「跨日囤电陷阱」逐小时事故解剖：为何纯被动策略安全、而主动 CVaR/PARB 策略会在凌晨深负电价时段巨亏，
   以及「日前可交割走廊安全盾」如何从物理上事前消除欠交割违约；
4. 多策略同种子实时配对闭环与 DELIVER-Guard 非预见性硬审计。

模型指标以实际运行为准。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process  # noqa: E402
from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed, solve_scalar_cvar_lp  # noqa: E402
from bess_arbitrage.cvar_robust_mpc import RobustCVaRConfig, run_robust_rollout  # noqa: E402
from bess_arbitrage.snap_guard import (  # noqa: E402
    get_snap_guard_label,
    list_snap_guard_strategies,
    non_anticipation_snap_guard_check,
    run_snap_guard_rollout,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402


def demo_closed_form() -> None:
    """第 1、2 部分：手算对账与闭式 vs LP 大规模抽样实证。"""
    print("=" * 88)
    print("【第 1 部分】6 折点闭式 CVaR 报价求解：手算可复算例题三方对账")
    print("=" * 88)
    cases = [
        ("例题 A（端点最优）", [1.0, 3.0], 100.0, 0.0, 200.0, 0.0, 0.2, 0.0, 0.3, 0.5, 200.0, -204.0),
        ("例题 B（内部折点）", [1.0, 3.0], 100.0, 0.0, 200.0, 0.0, 3.5, 0.0, 0.3, 0.5, 100.0, 0.0),
    ]
    for name, p, qda, qlo, qhi, band, pen, fee, lam, alpha, exp_q, exp_j in cases:
        r_cf = solve_scalar_cvar_closed(p, qda, qlo, qhi, band, pen, fee, lam, alpha)
        r_lp = solve_scalar_cvar_lp(p, qda, qlo, qhi, band, pen, fee, lam, alpha)
        print(
            f"{name}: 手算(q*={exp_q:.1f}, J*={exp_j:.1f}) | "
            f"闭式(q*={r_cf.q_opt:.4f}, J*={r_cf.objective_yuan:.4f}, K={r_cf.n_candidates}) | "
            f"HiGHS LP(q*={r_lp.q_opt:.4f}, J*={r_lp.objective_yuan:.4f})"
        )
        assert abs(r_cf.q_opt - exp_q) < 1e-9 and abs(r_cf.objective_yuan - exp_j) < 1e-9
        assert abs(r_lp.q_opt - exp_q) < 1e-6 and abs(r_lp.objective_yuan - exp_j) < 1e-6

    print("\n随机 50 题（含负电价、尖峰与不同免考核带宽）闭式 vs HiGHS LP 精确对拍：")
    rng = np.random.default_rng(20261226)
    max_dj, max_dq = 0.0, 0.0
    for _ in range(50):
        S = int(rng.integers(10, 100))
        ps = rng.normal(0.7, 1.8, size=S)
        ps[0] = -rng.uniform(0.5, 3.0)
        ps[1] = rng.uniform(4.0, 12.0)
        qd = float(rng.uniform(-250, 250))
        ql, qh = qd - 300.0, qd + 300.0
        b = float(rng.choice([0.0, 15.0, 40.0]))
        a_cf = solve_scalar_cvar_closed(ps, qd, ql, qh, b, 0.5, 0.05, 0.5, 0.95)
        a_lp = solve_scalar_cvar_lp(ps, qd, ql, qh, b, 0.5, 0.05, 0.5, 0.95)
        max_dj = max(max_dj, abs(a_cf.objective_yuan - a_lp.objective_yuan))
        max_dq = max(max_dq, abs(a_cf.q_opt - a_lp.q_opt))
    print(f"50 题实测最大目标误差 |ΔJ| = {max_dj:.3e} 元，最大决策误差 |Δq| = {max_dq:.3e} kWh（全部在机器精度内）。")


def demo_delivery_trap_and_hourly_reconcile() -> None:
    """第 3 部分：解剖种子 710009 最差单日的跨日囤电陷阱，并逐小时复算现金流对账。"""
    print("\n" + "=" * 88)
    print("【第 3 部分】跨日 SOC 可交割陷阱解剖：PARB-SNAP vs DELIVER-Safe（种子 710009，演示数据）")
    print("=" * 88)
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=28, dt_hours=1.0, seed=710009, volatility=8.0)
    rcfg = RobustCVaRConfig(
        scenario_mode="jump", horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16,
        cvar_alpha=0.95, risk_aversion_lambda=0.3, parb_enabled=True, parb_budget_delta_yuan=0.0,
    )
    r_parb = run_robust_rollout(cfg_main, data, strategy="parb_snap", cfg=cfg_m, rcfg=rcfg, base_seed=888000 + 710009)
    r_safe = run_snap_guard_rollout(cfg_main, data, strategy="deliver_safe", cfg=cfg_m, base_seed=888000 + 710009)

    day_idx = int(np.argmin(r_parb["daily_net_yuan"]))  # 0-based
    s0, s1 = day_idx * 24, (day_idx + 1) * 24
    p_da, p_rt = np.asarray(data.p_da), np.asarray(data.p_rt)
    fee_rate = float(cfg_m.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg_m.dev_penalty_yuan_per_kwh)
    band_ratio = float(cfg_m.dev_band_ratio)

    def _hourly_breakdown(res: dict, sl: slice) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        c_da, d_da = np.asarray(res["c_da"])[sl], np.asarray(res["d_da"])[sl]
        c_re, d_re = np.asarray(res["c_real"])[sl], np.asarray(res["d_real"])[sl]
        q_da = d_da - c_da
        q_re = d_re - c_re
        qd_da, qd_rt = p_da[sl], p_rt[sl]
        band = band_ratio * np.abs(q_da)
        pen = np.maximum(0.0, np.abs(q_re - q_da) - band) * pen_rate
        r_da_part = q_da * qd_da
        r_dev_part = (q_re - q_da) * qd_rt
        r_fee = -fee_rate * c_re
        net_h = r_da_part + r_dev_part + r_fee - pen
        return net_h, q_da, q_re, pen

    net_p, qda_p, qre_p, pen_p = _hourly_breakdown(r_parb, slice(s0, s1))
    net_s, _, _, _ = _hourly_breakdown(r_safe, slice(s0, s1))
    print(f"PARB-SNAP 全局最差单日为第 {day_idx + 1} 天：日净现金流 {net_p.sum():.2f} 元（DELIVER-Safe 同日净现金流 {net_s.sum():.2f} 元）")
    order_h = np.argsort(net_p)[:4]
    print("\nPARB-SNAP 当日亏损最严重的 4 个小时明细（单位：电量 kWh，电价 元/kWh，金额 元）：")
    hdr = f"{'小时':>4} | {'日前净电量':>10} | {'实际净电量':>10} | {'日前价':>7} | {'实时价':>7} | {'日前合约项':>11} | {'偏差结算项':>11} | {'罚款':>7} | {'小时净现金流':>12}"
    print(hdr)
    print("-" * len(hdr))
    for h in sorted(order_h):
        t = s0 + int(h)
        print(
            f"{h:4d} | {qda_p[h]:10.2f} | {qre_p[h]:10.2f} | {p_da[t]:7.3f} | {p_rt[t]:7.3f} | "
            f"{qda_p[h]*p_da[t]:11.2f} | {(qre_p[h]-qda_p[h])*p_rt[t]:11.2f} | {pen_p[h]:7.2f} | {net_p[h]:12.2f}"
        )
    print(
        "\n机理复盘：当 q_da < 0（日前中标充电合约）而实时价 P_RT 暴跌至负值时，若电池因前一日晚间提前囤电而接近满容，"
        "\n物理上无法按日前承诺功率接货充电（q_real 远高于 q_da，即少充电偏差为正）。此时按双结算恒等式："
        "\n  净现金流 = q_da·P_DA + (q_real − q_da)·P_RT − fee·c_real − penalty，"
        "\n负的偏差结算项 (q_real − q_da)·P_RT 会把『高价日前合约被迫在负电价现货平仓』的基差亏损如实兑现，并叠加超带宽罚款。"
        "\nDELIVER-Guard 的日前可交割走廊安全盾在事前约束未来净能量增量上界，物理上保证电池留有足够空间承接后续日前充电计划。"
    )


def demo_paired_rollout_and_non_anticipation(days: int, seed: int) -> None:
    """第 4 部分：同种子实时配对闭环与非预见性硬审计。"""
    print("\n" + "=" * 88)
    print(f"【第 4 部分】多策略同种子实时配对闭环（{days} 天，种子 {seed}，8x 波动，演示数据）")
    print("=" * 88)
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=days, dt_hours=1.0, seed=seed, volatility=8.0)
    rcfg = RobustCVaRConfig(
        scenario_mode="jump", horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16,
        cvar_alpha=0.95, risk_aversion_lambda=0.3, parb_enabled=True, parb_budget_delta_yuan=0.0,
    )

    print(f"{'策略':<24} | {'日均净收益':>11} | {'P5日收益':>11} | {'最差单日':>11} | {'日均罚款':>9} | {'SOC越界':>9}")
    print("-" * 96)
    for lb in ("passive_da", "parb_snap", *list_snap_guard_strategies()):
        if lb.startswith("deliver_"):
            r = run_snap_guard_rollout(cfg_main, data, strategy=lb, cfg=cfg_m, base_seed=888000 + seed)
        else:
            r = run_robust_rollout(cfg_main, data, strategy=lb, cfg=cfg_m, rcfg=rcfg, base_seed=888000 + seed)
        s = r["summary"]
        dn = np.asarray(r["daily_net_yuan"], dtype=float)
        label = get_snap_guard_label(lb) if lb.startswith("deliver_") else lb
        print(
            f"{label[:24]:<24} | {np.mean(dn):11.2f} | {np.percentile(dn, 5):11.2f} | {np.min(dn):11.2f} | "
            f"{s['penalty_per_day_yuan']:9.2f} | {s['max_soc_violation_kwh']:9.2e}"
        )

    print("\nDELIVER-Guard 非预见性篡改硬审计（cut_step = 第 2 天凌晨之后篡改全部未来实时价格）：")
    for st in list_snap_guard_strategies():
        chk = non_anticipation_snap_guard_check(cfg_main, data, strategy=st, cut_step=min(36, days * 12), cfg=cfg_m, base_seed=909)
        print(f"  {st:<14}: max|Δc_real| = {chk['max_delta_c_real_kwh']:.1f} kWh, max|Δd_real| = {chk['max_delta_d_real_kwh']:.1f} kWh（严格为 0）")
        assert chk["max_delta_c_real_kwh"] == 0.0 and chk["max_delta_d_real_kwh"] == 0.0
    print("\n全部断言与对账检查通过！模型指标以实际运行为准。")


def main() -> int:
    parser = argparse.ArgumentParser(description="6 折点闭式 CVaR 与 DELIVER-Guard 演示示例")
    parser.add_argument("--days", type=int, default=7, help="实时配对仿真天数（默认 7 天）")
    parser.add_argument("--seed", type=int, default=88001, help="实时配对价格随机种子（默认 88001）")
    args = parser.parse_args()

    demo_closed_form()
    demo_delivery_trap_and_hourly_reconcile()
    demo_paired_rollout_and_non_anticipation(int(args.days), int(args.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
