#!/usr/bin/env python3
"""因果非预见双结算与信息价值审计演示脚本（合成演示价格，非真实交易中心出清价）。

三种运行模式（均直接调用核心模块或读取由核心模块生成的冻结基准，不硬编码任何模型结果）：
1. ``--mode frozen``（默认，秒级）：读取 ``docs/causal_market_benchmark.json``（由 ``scripts/run_causal_benchmark.py`` 实跑生成），
   打印策略对比、信息价值桥与物理/非预见核验指标并导出 CSV；
2. ``--mode quick``（快速实跑，约 20–40 秒）：调用 ``run_causal_market_analysis`` 小档参数实时计算全部策略；
3. ``--mode full``（正式基准实跑，约 90 秒）：与冻结基准完全相同的正式参数实时复算。

运行方式（仓库根目录）：
    PYTHONPATH=src python examples/demo_causal_market.py
    PYTHONPATH=src python examples/demo_causal_market.py --mode quick --output outputs/causal_quick
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import pandas as pd  # noqa: E402

from bess_arbitrage.causal_market import CausalMarketConfig, run_causal_market_analysis  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="因果非预见双结算与信息价值审计演示（合成演示数据）")
    parser.add_argument("--mode", choices=("frozen", "quick", "full"), default="frozen", help="运行模式（默认 frozen 秒级读取冻结基准）")
    parser.add_argument("--seed", type=int, default=2026, help="价格路径随机种子（quick 模式生效，默认 2026）")
    parser.add_argument("--paths", type=int, default=3, help="quick 模式独立路径数（默认 3）")
    parser.add_argument("--days", type=int, default=5, help="quick 模式每路径天数（默认 5）")
    parser.add_argument("--output", default="outputs/causal_demo", help="导出目录（默认 outputs/causal_demo）")
    args = parser.parse_args()

    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "frozen":
        fp = ROOT / "docs" / "causal_market_benchmark.json"
        if not fp.is_file():
            raise SystemExit(f"未找到冻结基准 {fp}，请先运行 PYTHONPATH=src python scripts/run_causal_benchmark.py 或改用 --mode quick")
        bench = json.loads(fp.read_text(encoding="utf-8"))
        sdf = pd.DataFrame(bench["strategy_table"])
        bdf = pd.DataFrame(bench["bridge_table"])
        summary = bench["summary"]
        src_note = "读取 docs/causal_market_benchmark.json（由核心引擎实跑生成的冻结基准，合成演示价格）"
    else:
        cfg = get_preset("two_charge_two_discharge").to_config()
        if args.mode == "quick":
            c_cfg = CausalMarketConfig(pwl_cal_days=2)
            ana = run_causal_market_analysis(
                cfg, n_mc_paths=int(args.paths), days_per_path=int(args.days),
                cfg=c_cfg, pwl_train_days=4, seed=int(args.seed),
                run_spike_ladder=False,
            )
        else:
            ana = run_causal_market_analysis(
                cfg, n_mc_paths=8, days_per_path=14, cfg=CausalMarketConfig(),
                pwl_train_days=12, seed=2026, run_spike_ladder=True,
                spike_ladder_paths=6, spike_ladder_days=10,
            )
        sdf, bdf, summary = ana["strategy_df"], ana["bridge_df"], ana["summary"]
        src_note = f"本地实时运行（mode={args.mode}，合成演示价格序列，非交易中心实录出清价）"

    cols = ["策略键", "日均净收益均值(元/日)", "日均收益CVaR95(元/日)", "日均考核罚款(元/日)", "日均EFC"]
    print(f"\n=== 因果非预见双结算策略对比（{src_note}） ===")
    print(sdf[cols].round(4).to_string(index=False))
    print("\n=== 信息价值桥（日均口径） ===")
    print(bdf[["节点", "类型", "数值"]].round(4).to_string(index=False))
    print("\n=== 严格不变量核验 ===")
    print(f"非预见最大动作差 = {summary['nonanticipation_max_action_diff']}")
    print(f"物理最大违约残差 = {summary['max_physical_violation']}")
    print(f"桥闭合残差 = {summary['bridge_closure_residual_yuan']} 元")
    print(f"同申报上界最小裕度 = {summary['same_da_perfect_min_slack_yuan']:.4f} 元")
    print(f"PWL 串行/向量化加速比 = {summary['speedup_pwl_serial_vs_lp_ar1_decision']:.2f}× / {summary['speedup_pwl_vectorized_vs_lp_ar1_decision']:.2f}×")

    sdf.to_csv(out_dir / "causal_strategy_summary.csv", index=False, encoding="utf-8-sig")
    bdf.to_csv(out_dir / "causal_value_bridge.csv", index=False, encoding="utf-8-sig")
    (out_dir / "causal_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果已导出至：{out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
