#!/usr/bin/env python3
"""示例：PARB-SNAP 极端行情风控对照与 2026.10 山东五段分时电价精算快速演示。

无需 ``PYTHONPATH`` 即可直接运行（脚本自动将仓库 ``src/`` 注入路径）：
    python examples/demo_robust_policy.py            # 默认 quick 模式（约 20–40 秒）
    python examples/demo_robust_policy.py --mode full  # full 模式（更多策略与 14 天）

数据性质说明：现货价格为合成演示价格过程（演示数据），非任何电力交易中心历史出清价；
山东电价部分为政府公开政策参数与官方发布到户电价实例精算。模型指标以实际运行为准。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process  # noqa: E402
from bess_arbitrage.cvar_robust_mpc import (  # noqa: E402
    RobustCVaRConfig,
    non_anticipation_perturbation_check,
    run_robust_rollout,
)
from bess_arbitrage.sd_tou_policy import UserSideStorageSpec, run_full_year_tou_study  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="PARB-SNAP 与山东五段电价快速演示")
    parser.add_argument("--mode", choices=["quick", "full"], default="quick")
    args = parser.parse_args()

    days = 7 if args.mode == "quick" else 14
    vol = 8.0
    seed = 77001
    print("=" * 78)
    print(f"【演示数据】合成现货价格过程：波动放大 {vol}x，连续 {days} 天，随机种子 {seed}（非历史实录出清电价）")
    print("=" * 78)

    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=12, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=days, dt_hours=1.0, seed=seed, volatility=vol)

    strat_list = (
        ["passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc", "parb_gross_twostage", "parb_snap"]
        if args.mode == "quick"
        else ["passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc", "stochastic_cvar_mpc_l09", "cvar_gross_soft", "parb_gross_twostage", "parb_dev_twostage", "dev_snap_cvar", "parb_snap"]
    )
    print(f"{'策略ID':<26} {'日均净收益':>12} {'日标准差':>10} {'最差单日':>12} {'日均罚款':>10} {'预算松弛max':>12}")
    print("-" * 96)
    for idx, sid in enumerate(strat_list):
        real_sid = "stochastic_cvar_mpc" if sid == "stochastic_cvar_mpc_l09" else sid
        lam = 0.9 if sid == "stochastic_cvar_mpc_l09" else (0.5 if sid == "stochastic_cvar_mpc" else 0.3)
        rc = RobustCVaRConfig(horizon_hours=12.0, reopt_hours=2.0, n_scenarios=12, risk_aversion_lambda=lam, parb_budget_delta_yuan=0.0)
        r = run_robust_rollout(cfg_main, data, strategy=real_sid, cfg=cfg_m, rcfg=rc, base_seed=880000 + idx + seed)
        dn = r["daily_net_yuan"]
        s = r["summary"]
        import numpy as np

        print(
            f"{sid:<26} {np.mean(dn):>12.2f} {np.std(dn, ddof=1):>10.2f} {np.min(dn):>12.2f} "
            f"{s.get('penalty_per_day_yuan', 0.0):>10.2f} {s.get('budget_slack_max_yuan', 0.0):>12.2e}"
        )

    print("\n--- 非预见因果硬审计（篡改 cutoff 后全部实时价格，检验 cutoff 前动作是否完全不变）---")
    rc_na = RobustCVaRConfig(horizon_hours=10.0, reopt_hours=2.0, n_scenarios=8, risk_aversion_lambda=0.3)
    cfg_na = CausalMarketConfig(dt_hours=1.0, horizon_hours=10.0, reopt_hours=2.0, n_scenarios=8, dev_penalty_yuan_per_kwh=0.15)
    chk = non_anticipation_perturbation_check(cfg_main, data, strategy="parb_snap", cut_step=72, cfg=cfg_na, rcfg=rc_na, seed=123)
    print(f"cut_step={chk['cut_step']} 前最大充电变化 = {chk['max_charge_diff_before_cut_kwh']:.3e} kWh，最大放电变化 = {chk['max_discharge_diff_before_cut_kwh']:.3e} kWh")
    assert chk["max_charge_diff_before_cut_kwh"] == 0.0 and chk["max_discharge_diff_before_cut_kwh"] == 0.0

    print("\n" + "=" * 78)
    print("【政策参数精算】2026-10-01 起山东五段式分时电价全年 365 天精算（鲁发改价格函〔2026〕68号时段）")
    print("=" * 78)
    for basis, desc in (("official_example_ratio", "官方实例比例口径（深谷0.25/谷0.35/平0.71/峰1.00/尖峰1.20）"), ("float_component", "浮动系数口径（-90%/-70%/0/+70%/+100%）")):
        st = run_full_year_tou_study(UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0), basis=basis)
        print(f"\n口径：{desc}")
        for sk in ("winter", "spring", "summer", "autumn"):
            ss = st["season_summary"][sk]
            print(f"  {ss['label_cn']:<22} 天数={ss['days_in_year']:>3}，日净收益={ss['daily_net_saving_yuan']:>9.2f} 元，日EFC={ss['daily_efc']:.4f}，充/放块数={ss['charge_blocks_count']}/{ss['discharge_blocks_count']}")
        print(f"  全年净收益合计 = {st['annual_gross_or_net_saving_yuan']:.2f} 元，全年 EFC = {st['annual_total_efc']:.2f} 次")
        brk = st["analytical_breakeven_c_deg_yuan_per_kwh"]
        print(f"  解析折旧门槛：深谷→尖峰 = {brk['deep_valley__to__sharp_peak']:.4f}，深谷→峰 = {brk['deep_valley__to__peak']:.4f}，谷→峰 = {brk['valley__to__peak']:.4f} 元/kWh")
    print("\n提示：模型指标以实际运行为准。完整大样本结果请运行 PYTHONPATH=src python scripts/run_robust_policy_study.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
