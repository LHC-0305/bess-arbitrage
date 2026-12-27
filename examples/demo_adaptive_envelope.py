#!/usr/bin/env python3
"""自适应重调度策略包络引擎可运行示例（纯 Python API 调用，不依赖 Streamlit）。

运行方式（在仓库根目录执行）：
    # 1. 快速模式（默认，约 15–25 秒跑完三个递进示例）
    PYTHONPATH=src python examples/demo_adaptive_envelope.py

    # 2. 完整基准模式（与 README 图 46/47 及 CLI adaptive-reopt 默认参数完全一致：百万情景吞吐基准）
    PYTHONPATH=src python examples/demo_adaptive_envelope.py --full

    # 3. 导出示例结果 CSV 与 Excel 到指定目录
    PYTHONPATH=src python examples/demo_adaptive_envelope.py --out-dir outputs/demo_adaptive_example

数据性质声明：
- 电池物理参数、分时电价与财务参数取自仓库内置 `two_charge_two_discharge` 预设（**演示数据**，非官方现行电价）。
- 电价形态扰动（价差压缩倍率 gamma、午间光伏深谷、峰段平移、正向尖峰等）全部为**合成演示参数**，
  仅用于在可复现合成压力下检验重调度算法的物理可行性、保守下界性质与速度，不是交易中心实录统计。
- 所有指标均由本机实时运行计算，脚本不预填任何性能指标。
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

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import bess_arbitrage  # noqa: E402
from bess_arbitrage import (  # noqa: E402
    AdaptiveReoptEngine,
    DayLPModel,
    run_tiered_solvency_screening,
)
from bess_arbitrage.adaptive_envelope import (  # noqa: E402
    PricePerturbationConfig,
    build_base_profiles,
    generate_perturbed_prices,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402


def demo_day_milp_vs_lp(cfg) -> dict[str, float]:
    """示例 1：单日 MILP 严格互斥金标准 vs 带防同时充放正则的 LP，并做物理与点积对账。"""
    day_len = int(round(24 * 60 / float(cfg.dispatch.interval_minutes)))
    mdl = DayLPModel(cfg, day_len)
    _, p_base, _ = build_base_profiles(cfg)

    print("\n" + "=" * 84)
    print("示例 1：单日 MILP 严格互斥全局最优 vs 正则 LP（揭示负电价下的事后消去近似）")
    print("=" * 84)

    # 1A. 常规基准分时电价曲线：MILP、LP、直接点积收益三口径一致性
    p0 = p_base[0]
    c_lp, d_lp, rev_lp = mdl.solve_lp(p0)
    c_milp, d_milp, rev_milp = mdl.solve_milp_exact(p0)
    rev_milp_dot = float(np.dot(p0, d_milp - c_milp))
    v_lp = mdl.verify_policy(c_lp, d_lp)
    v_milp = mdl.verify_policy(c_milp, d_milp)
    v_lp_max = max(abs(float(x)) for x in v_lp.values())
    v_milp_max = max(abs(float(x)) for x in v_milp.values())

    print(f"[常规分时电价] MILP 日收益 = {rev_milp:.4f} 元，LP 日收益 = {rev_lp:.4f} 元，差值 = {rev_milp - rev_lp:.2e} 元")
    print(f"               MILP 收益点积复算残差 = {abs(rev_milp - rev_milp_dot):.2e} 元；物理最大约束残差 = {max(v_lp_max, v_milp_max):.2e}")

    # 1B. 合成强负电价极端曲线：23 小时 -0.5 元/kWh、仅第 6 小时 0.2 元/kWh
    p_neg = np.full(day_len, -0.5, dtype=float)
    p_neg[6] = 0.2
    _, _, r_lp_neg = mdl.solve_lp(p_neg)
    c_mn, d_mn, r_mn = mdl.solve_milp_exact(p_neg)
    r_mn_dot = float(np.dot(p_neg, d_mn - c_mn))
    v_mn = mdl.verify_policy(c_mn, d_mn)
    v_mn_max = max(abs(float(x)) for x in v_mn.values())
    overlap_mn = float(np.sum(np.minimum(c_mn, d_mn)))

    print(f"[合成强负电价曲线] 正则 LP 收益 = {r_lp_neg:.2f} 元；MILP 严格互斥全局最优 = {r_mn:.2f} 元（提升 {r_mn - r_lp_neg:+.2f} 元）")
    print(f"                   MILP 同时充放重叠小时电量 = {overlap_mn:.2e} kWh（严格为 0），物理最大违例 = {v_mn_max:.2e}，点积残差 = {abs(r_mn - r_mn_dot):.2e} 元")
    print("   机理说明：原版 solve_lp 为防止纯线性松弛在负电价下“同时充放套取价差补贴”，加入了防同时充放罚因子并事后消去，")
    print("   导致在强负电价极端曲线上只是互斥可行域内的次优可行解；本引擎统一采用无正则二元互斥 MILP 作为金标准对账。")

    return {
        "baseline_milp_yuan": round(rev_milp, 4),
        "baseline_lp_yuan": round(rev_lp, 4),
        "neg_price_lp_yuan": round(r_lp_neg, 2),
        "neg_price_milp_yuan": round(r_mn, 2),
        "neg_price_milp_overlap_kwh": overlap_mn,
        "neg_price_milp_max_violation": v_mn_max,
    }


def demo_envelope_fast(cfg, day_summary: dict[str, float], *, out_dir: Path | None = None) -> None:
    """示例 2（快速档）：自适应包络重排、MILP 真值抽样对账、百万级矩阵吞吐与年度情景财务映射。"""
    print("\n" + "=" * 84)
    print("示例 2（快速档）：自适应策略包络离线建库、样本外 MILP 对账、吞吐测试与年度 NPV 情景映射")
    print("=" * 84)

    pert = PricePerturbationConfig()  # 合成演示参数默认值
    eng = AdaptiveReoptEngine(cfg, group_mode="season", k_keep=24, n_train=300, perturb_config=pert, seed=2026)
    print(f"离线极点库与子模精选完成：{eng.G} 个代表日分组，精选支柱策略数 K = {eng.envs[0].K}（含全零闲置保底策略）")

    rec_df, rec_s = eng.run_reconciliation(n_test_per_group=20, seed=2026 + 999)
    print(f"\n样本外独立对账（常规/压力各 20 点/组 × {eng.G} 组，共 {len(rec_df)} 个独立样本，金标准为 MILP）：")
    print(f"  常规测试：平均相对缺口 {rec_s['std_mean_gap_pct']:.2f}% / 中位 {rec_s['std_median_gap_pct']:.2f}% / 最大 {rec_s['std_max_gap_pct']:.2f}%")
    print(f"  压力测试：平均相对缺口 {rec_s['stress_mean_gap_pct']:.2f}% / 中位 {rec_s['stress_median_gap_pct']:.2f}%")
    print(f"  固定轨迹失真 MAPE：常规 {rec_s['std_fixed_mape_pct']:.2f}% vs 压力 {rec_s['stress_fixed_mape_pct']:.2f}%")
    print(f"  下界定理核验：样本外包络收益超过 MILP 真值的违例次数 = {rec_s['lower_bound_violation_count']}（应为 0）")
    print(f"  样本外物理约束最大残差 = {rec_s['max_physical_violation']:.2e}")

    bench = eng.run_throughput_benchmark(n_scen_envelope=100_000, n_lp_reps=96, seed=2026)
    print("\n吞吐墙钟对比（公平同粒度基线 = 预建稀疏约束矩阵、仅换目标向量的 HiGHS linprog 单日 LP）：")
    print(f"  包络完成 {bench['n_scenarios_evaluated']:,} 个情景重排纯计算耗时：{bench['envelope_min_of_3_wall_seconds']:.4f} 秒（3 次取最小）")
    print(f"  LP 基线单情景耗时：{bench['lp_baseline_seconds_per_scenario_ms']:.3f} ms（4 个代表日合计）")
    print(f"  同粒度实测加速比：{bench['speedup_vs_lp_same_granularity']:,.2f}×")

    # 直接手算一次单样本包络策略，验证包络评估值确实等于某条物理可行策略的点积收益（绝非拟合黑箱）
    probe_p = generate_perturbed_prices(eng.base_profiles, 8, np.random.default_rng(7), pert, wider=False)[0]
    env_vals, idxs = eng.envs[0].evaluate(probe_p, need_index=True)
    chosen_idx = int(idxs[0]) if idxs is not None else 0
    rev_recompute = float(np.dot(probe_p[0], eng.envs[0].W_mat[chosen_idx]))
    print(f"\n包络非黑箱点积核验：包络返回 {env_vals[0]:.4f} 元 vs 选中第 {chosen_idx} 号策略手算 p·(d−c) = {rev_recompute:.4f} 元"
          f"（残差 {abs(env_vals[0] - rev_recompute):.2e} 元）")

    port = eng.evaluate_scenarios(n_samples=20_000, seed=2026)
    ps = port["summary"]
    print("\n年度 15 年财务情景映射（20,000 个合成价格形态年度情景，首年毛收益比归一化映射至现金流矩阵）：")
    print(f"  自适应重排：NPV 均值 {ps['npv_env_mean_yuan']:,.2f} 元，CVaR95 {ps['npv_env_cvar95_yuan']:,.2f} 元")
    print(f"  固定轨迹：  NPV 均值 {ps['npv_fix_mean_yuan']:,.2f} 元，CVaR95 {ps['npv_fix_cvar95_yuan']:,.2f} 元")
    print(f"  重排灵活性带来的 NPV 均值增益：{ps['npv_flexibility_gain_yuan']:+,.2f} 元")
    print(f"  毛收益保本临界线 G* = {ps['g_break_even_yuan']:,.2f} 元/年（二分 NPV=0 求解残差 {ps['breakeven_npv_abs_residual_yuan']:.4f} 元）")

    scr = run_tiered_solvency_screening(cfg, k_keep=24, n_train=300, n_samples=10_000, max_lp_screen_checks=60, spread_gamma_std=0.35, seed=2026)
    print("\n双层充分保本认证（价差压缩波动加剧合成压力演示）：")
    print(f"  包络免 LP 直接放行比例 = {scr['env_exempt_lp_prob_pct']:.2f}%，临界情景数 = {scr['n_critical_scenarios']}")
    print(f"  临界情景经精确 LP 复核后真保本比例 = {scr['critical_lp_rescued_prob_pct']:.2f}%（证明若对包络未认证者一刀切止损将错杀大量真盈利机会）")
    print(f"  已认证样本 LP 交叉核验误保本次数 = {scr['certified_lp_crosscheck_false_count']}（应为 0，源于下界定理）")

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        rec_df.to_csv(out_dir / "example_reconciliation.csv", index=False, encoding="utf-8-sig")
        summary_json = {
            "note": "本文件由 examples/demo_adaptive_envelope.py 实时计算生成；价格形态扰动均为合成演示参数。",
            "day_milp_lp": day_summary,
            "rec_summary": {k: float(v) if isinstance(v, (int, float, np.floating)) else str(v) for k, v in rec_s.items()},
            "throughput_benchmark": bench,
            "portfolio_summary": {k: v for k, v in ps.items() if isinstance(v, (int, float, str))},
            "tiered_screening": {k: v for k, v in scr.items() if isinstance(v, (int, float, str))},
        }
        (out_dir / "example_summary.json").write_text(json.dumps(summary_json, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"\n示例结果已导出至：{out_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description="自适应重调度策略包络引擎示例（合成演示参数，指标实算）")
    parser.add_argument("--full", action="store_true", help="运行与 README 主表完全一致的百万吞吐完整基准")
    parser.add_argument("--out-dir", type=str, default=None, help="可选：导出示例 CSV/JSON 的目录")
    args = parser.parse_args()

    cfg = get_preset("two_charge_two_discharge").to_config()
    print(f"【自适应策略包络引擎示例】版本 bess-arbitrage v{bess_arbitrage.__version__} | 预设：两充两放（演示数据）")
    print("声明：价格形态扰动全部为合成演示参数；包络收益是严格互斥物理可行策略收益，因此恒为 MILP 真值的保守下界。")

    s1 = demo_day_milp_vs_lp(cfg)
    out_dir = Path(args.out_dir) if args.out_dir else None

    if args.full:
        from bess_arbitrage import run_adaptive_envelope_analysis

        out = run_adaptive_envelope_analysis(cfg, group_mode="season", k_keep=28, n_train=400, n_samples=100_000, n_scen_throughput=1_000_000)
        s = out["summary"]
        print("\n【--full 完整基准结果】")
        print(f"  同粒度实测加速比 = {s['bench_speedup_vs_lp_same_granularity']:,.2f}×")
        print(f"  常规中位缺口 = {s['std_median_gap_pct']:.4f}%，压力平均缺口 = {s['stress_mean_gap_pct']:.4f}%")
        print(f"  下界违例 = {s['lower_bound_violation_count']}，物理最大违例 = {s['max_physical_violation']:.2e}")
        if out_dir is not None:
            out_dir.mkdir(parents=True, exist_ok=True)
            with pd.ExcelWriter(out_dir / "adaptive_example_full.xlsx", engine="openpyxl") as writer:
                for sheet, key in (("核心KPI", "kpi_df"), ("NPV对比", "npv_compare_df"), ("样本外对账", "reconciliation_df")):
                    out[key].to_excel(writer, sheet_name=sheet, index=False)
    else:
        demo_envelope_fast(cfg, s1, out_dir=out_dir)

    print("\n全部示例运行完毕，所有指标均来自本机实时计算。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
