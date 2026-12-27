#!/usr/bin/env python3
"""v0.5.0 五大前沿模块可运行示例脚本（直接调用包根公开 API，不依赖 Streamlit）。

运行方式（在仓库根目录执行）：
    # 快速演示模式（默认约 20–40 秒，使用小样本快速看清五大模块怎么调）
    PYTHONPATH=src python examples/demo_v050_modules.py
    # README 正式口径复现模式（与 README 自动表默认参数完全一致，Copula N=96 需数分钟）
    PYTHONPATH=src python examples/demo_v050_modules.py --full --out-dir outputs/demo_v05

所有现货价格、DR 补贴、增容报价、Copula 区间与相关载荷均为**合成/演示设定数据**；
脚本打印的每一个指标都由本机实时调用模型计算输出，无手填数字。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage import (  # noqa: E402
    AugmentationParams,
    CopulaRiskParams,
    FinancingParams,
    RiskBounds,
    SculptingParams,
    SpotSettlementParams,
    StackingParams,
    get_preset,
    run_augmentation_analysis,
    run_copula_risk_analysis,
    run_debt_sculpting_analysis,
    run_revenue_stacking_analysis,
    run_spot_trading_analysis,
    simulate_project,
)


def _banner(title: str) -> None:
    print("\n" + "=" * 82)
    print(title)
    print("=" * 82)


def demo_spot(cfg, *, full: bool) -> None:
    """示例 1：独立储能日前/实时双结算 + 偏差考核 + 滚动 MPC（MILP 0-1 硬互斥）。"""
    _banner("示例 1：现货双结算与滚动 MPC（MILP 硬互斥，杜绝同时充放）")
    days = 3 if full else 2
    res = run_spot_trading_analysis(cfg, params=SpotSettlementParams(), days=days, seed=42, volatility=0.35)
    s = res.summary
    p_da_mean = float(res.hourly_df["日前价P_DA(元/kWh)"].mean())
    print(f"天数={days}，日前均价 {p_da_mean:.4f} 元/kWh，实时均价 {s['p_rt_mean']:.4f} 元/kWh")
    cols = [c for c in res.strategy_compare_df.columns if any(k in c for k in ("策略", "收入", "罚款", "净结算", "收益"))][:6]
    print(res.strategy_compare_df[cols].to_string(index=False))
    print(
        f"MPC 较静态日前净增收益：{s['mpc_vs_da_gain_yuan']:+,.2f} 元；"
        f"完美预见上界改善空间：{s['perfect_vs_da_gap_yuan']:.2f} 元；"
        f"MPC 捕获率：{s['mpc_capture_ratio']:.2%}"
    )
    print(f"最大单时段同时充放：{s['max_simultaneous_cd_kwh']:.2e} kWh；最大结算恒等式残差：{s['max_settlement_identity_residual_yuan']:.2e} 元")


def demo_stacking(cfg, *, full: bool) -> None:
    """示例 2：峰谷套利与需求响应 DR 联合 MILP 收益叠加与盈亏平衡补贴。"""
    _banner("示例 2：多市场收益叠加（峰谷套利 + 需求响应 DR）")
    days = 30 if full else 7
    res = run_revenue_stacking_analysis(cfg, params=StackingParams(), days=days)
    s = res.summary
    print(res.revenue_breakdown_df.to_string(index=False))
    print(
        f"叠加净收益：{s['stacked_net_revenue_yuan']:,.2f} 元，相对纯套利净增：{s['incremental_revenue_yuan']:+,.2f} 元；"
        f"中标 DR 天数：{s['dr_days_used']} 天，DR 响应电量：{s['dr_response_kwh']:,.1f} kWh"
    )
    print(f"盈亏平衡临界补贴 s*：{s['break_even_subsidy_yuan_per_kwh']:.4f} 元/kWh（含阈值 max(1, 1e-4·V_base) 口径）")


def demo_sculpting(cfg, *, full: bool) -> None:
    """示例 3：DSCR 偿债塑形（同本金公平对比 + 基准/压力最大可贷额度）。"""
    _banner("示例 3：DSCR 偿债塑形（银行风控视角）")
    for label, spread in [("基准 1.0×", 1.0), ("压力 0.55×", 0.55)]:
        if not full and spread == 0.55:
            continue
        base_res = simulate_project(cfg, spread_multiplier=spread, keep_hourly=False)
        res = run_debt_sculpting_analysis(base_res, params=FinancingParams(), sculpt_params=SculptingParams(target_dscr=1.30))
        print(f"\n[{label}] 同本金公平对比（本金 {res.summary['common_loan_principal_yuan']:,.0f} 元）：")
        print(res.comparison_df.iloc[:, :6].to_string(index=False))
        print(
            f"最大可贷 L_max 较等额本息增益：{res.summary['max_loan_gain_vs_equal_payment_yuan']:+,.2f} 元；"
            f"原生融资平价最大误差：{res.summary['native_parity_max_diff']:.2e} 元"
        )


def demo_augmentation(cfg, *, full: bool) -> None:
    """示例 4：电芯增容时点×比例寻优与盈亏平衡报价闭式解。"""
    _banner("示例 4：电芯增容（Augmentation）时点 × 比例寻优")
    params = AugmentationParams() if full else AugmentationParams(boost_ratios=(0.2, 0.6), aug_start_years=(4, 6))
    res = run_augmentation_analysis(cfg, params=params)
    s = res.summary
    print(
        f"不增容基线 NPV={s['base_npv_yuan']:,.2f} 元 (IRR={s['base_irr']:.2%})；"
        f"{s['profitable_strategy_count']}/{s['candidate_strategy_count']} 个候选增容方案带来正 ΔNPV"
    )
    print(
        f"最优方案：{s['best_strategy_label']}（起始年={s['best_aug_start_year']}、增容比例={s['best_boost_ratio']:.0%}），"
        f"增容后 NPV={s['best_npv_yuan']:,.2f} 元，最优 ΔNPV={s['best_delta_npv_yuan']:+,.2f} 元，"
        f"IRR 变化={s['best_delta_irr_pp']:+.2f} 个百分点，c_aug*={s['best_break_even_unit_cost_yuan_per_wh']:.4f} 元/Wh"
    )


def demo_copula(cfg, *, full: bool) -> None:
    """示例 5：高斯 Copula 尾部相关风险量化（CRN 共享冲击 + 分层秩重排保持边际）。"""
    _banner("示例 5：高斯 Copula 尾部不利共振风险量化")
    n = 96 if full else 16
    res = run_copula_risk_analysis(
        cfg,
        params=CopulaRiskParams(n_samples=n, alpha_tail=0.05, seed=42, max_workers=2),
        bounds=RiskBounds(),
    )
    print(res.comparison_df[["方案标签", "样本数N", "NPV均值(元)", "P5分位NPV左尾门槛(元)", "CVaR_95平均最差NPV(元)", "CVaR尾部样本数k", "NPV小于0概率"]].to_string(index=False))
    print(f"边际分层最大误差（各因子样本多重集逐点一致）：{res.summary['max_marginal_stratification_error']:.2e}")


def main() -> None:
    parser = argparse.ArgumentParser(description="v0.5.0 五大前沿模块 Python API 示例")
    parser.add_argument("--full", action="store_true", help="使用 README 自动表完整默认参数（Copula N=96，耗时较长）")
    parser.add_argument("--out-dir", type=Path, default=None, help="可选：把各模块核心结果表导出为 CSV 到指定目录")
    args = parser.parse_args()

    cfg = get_preset("two_charge_two_discharge").to_config()
    print(f"运行模式：{'README 完整参数' if args.full else '快速小样本演示'}；基础配置：{cfg.project_name}（演示电价）")

    demo_spot(cfg, full=args.full)
    demo_stacking(cfg, full=args.full)
    demo_sculpting(cfg, full=args.full)
    demo_augmentation(cfg, full=args.full)
    demo_copula(cfg, full=args.full)

    pd.set_option("display.width", 160)
    if args.out_dir is not None:
        args.out_dir.mkdir(parents=True, exist_ok=True)
        spot_res = run_spot_trading_analysis(cfg, days=3 if args.full else 2, seed=42)
        spot_res.strategy_compare_df.to_csv(args.out_dir / "spot_strategy_compare.csv", index=False, encoding="utf-8-sig")
        run_revenue_stacking_analysis(cfg, days=30 if args.full else 7).revenue_breakdown_df.to_csv(
            args.out_dir / "stacking_revenue_breakdown.csv", index=False, encoding="utf-8-sig"
        )
        print(f"\n示例对比 CSV 已写入目录：{args.out_dir.resolve()}")
    print("提示：如需导出各模块全部 CSV/Excel/HTML 报告与快照核验文件，推荐直接使用 CLI 子命令 spot/stacking/sculpting/augmentation/copula -o <目录>。")
    print("\n全部 5 个 v0.5.0 模块示例演示完成（以上数字均为本次实时运行结果，非手填值）。")


if __name__ == "__main__":
    main()
