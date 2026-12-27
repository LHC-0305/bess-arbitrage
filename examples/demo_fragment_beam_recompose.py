#!/usr/bin/env python3
"""片段重组束搜索精调引擎可运行示例（纯 Python API，不依赖 Streamlit）。

运行方式（在仓库根目录执行）：
    # 1. 快速演示（默认，约 15–20 秒完成三个递进示例）
    PYTHONPATH=src python examples/demo_fragment_beam_recompose.py

    # 2. 完整冻结基准模式（与 README 图 49/50、docs/fragment_beam_benchmark.json 同参数口径）
    PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png

    # 3. 自定义参数并导出 CSV/Excel 到指定目录（默认写入 outputs/fragment_beam_demo，已被 .gitignore 忽略）
    PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --n-test-per-group 20 --n-npv-samples 5000

数据性质声明：
- 电池物理参数、分时电价与财务参数取自仓库内置 `two_charge_two_discharge` 预设（**演示数据**，非官方现行电价）。
- 电价形态扰动全部为**合成演示参数**（价差压缩、午间光伏深谷迁移、峰段平移、尖峰冲击等），
  仅用于在可复现压力下检验算法的物理可行性、双侧夹逼性质与精度–延迟权衡，不是交易中心实录统计。
- 金标准为严格互斥 MILP（`solve_milp_exact`）全局最优。所有指标均由本机实时计算，脚本不预填性能指标。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import numpy as np  # noqa: E402

import bess_arbitrage  # noqa: E402
from bess_arbitrage import (  # noqa: E402
    AdaptiveReoptEngine,
    FragmentBeamRecomposer,
    run_fragment_beam_analysis,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402


def _print_kv(title: str, items: list[tuple[str, str]]) -> None:
    print(f"\n--- {title} ---")
    width = max(len(k) for k, _ in items)
    for k, v in items:
        print(f"  {k:<{width}} : {v}")


def demo_single_day(cfg, seed: int = 2026) -> None:
    """示例 1：单日手工可复算演示（纯包络点积 vs 片段束搜索 vs MILP，含能量与物理对账）。"""
    eng = AdaptiveReoptEngine(cfg, group_mode="season", k_keep=28, n_train=400, seed=seed)
    gi = 1  # 春季代表日
    model = eng.models[gi]
    env = eng.envs[gi]
    # 取一条确定性合成价格曲线：将基准曲线前 8 小时压低谷价、午间制造深谷、晚峰平移 2 小时
    p = np.roll(eng.base_profiles[gi].copy(), 2)
    p[10:15] = np.maximum(0.02, p[10:15] * 0.18)

    rc = FragmentBeamRecomposer(env, model, n_blocks=8)
    res_env = env.evaluate(p[None, :], need_index=True)
    idx = int(res_env[1][0])
    c_env, d_env = env.C_mat[idx], env.D_mat[idx]
    v_env = float(np.dot(p, d_env - c_env))

    res = rc.solve_day(p, n_buckets=128, k_per_bucket=1)
    c_m, d_m, v_m = model.solve_milp_exact(p)
    v_dot = float(np.dot(p, res.discharge - res.charge))

    print("\n" + "=" * 88)
    print("示例 1：单日轨迹级对账（展示片段束搜索如何在微毫秒级逼近 MILP 全局最优）")
    print("=" * 88)
    _print_kv(
        "单日收益与对账（元/日）",
        [
            ("纯包络 K=28 整柱照搬", f"{v_env:,.4f}"),
            ("片段束搜索 (B=8, 桶=128)", f"{res.revenue:,.4f}"),
            ("束搜索轨迹直接点积 p·(d-c)", f"{v_dot:,.4f}（与上差 {abs(res.revenue - v_dot):.2e}）"),
            ("严格互斥 MILP 全局最优", f"{v_m:,.4f}"),
            ("纯包络相对 MILP 缺口", f"{(v_m - v_env) / max(v_m, 1.0) * 100:.4f}%"),
            ("束搜索相对 MILP 缺口", f"{(v_m - res.revenue) / max(v_m, 1.0) * 100:.4f}%"),
            ("是否启用束搜索轨迹 (used_beam)", f"{res.used_beam}（终态合并状态数 {res.n_final_states}）"),
        ],
    )
    v_beam_phys = model.verify_policy(res.charge, res.discharge)
    v_env_phys = model.verify_policy(c_env, d_env)
    _print_kv(
        "物理约束残差核验（均应 < 1e-9，模拟下界 < 1e-7）",
        [
            ("束搜索 8 项物理约束最大残差", f"{max(v_beam_phys.values()):.3e}"),
            ("束搜索同时充放重叠量 (kWh)", f"{v_beam_phys['simultaneous_overlap_kwh']:.3e}"),
            ("束搜索末态 SOC 偏差 (kWh)", f"{v_beam_phys['terminal_soc_gap']:.3e}"),
            ("纯包络 8 项物理约束最大残差", f"{max(v_env_phys.values()):.3e}"),
            ("MILP 8 项物理约束最大残差", f"{max(model.verify_policy(c_m, d_m).values()):.3e}"),
            ("双侧夹逼断言 V_env <= V_beam <= V_MILP", f"{v_env - 1e-6 <= res.revenue <= v_m + 1e-5}"),
        ],
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="片段重组束搜索精调引擎可复算示例")
    parser.add_argument("--full", action="store_true", help="运行与 README 冻结基准一致的完整档（每组 50 样本、NPV 10,000 情景）")
    parser.add_argument("--n-test-per-group", type=int, default=None, help="每个代表日常规/压力各测试样本数（快档默认 12，全量默认 50）")
    parser.add_argument("--n-npv-samples", type=int, default=None, help="年度 NPV 配对情景数（快档默认 2,000，全量默认 10,000）")
    parser.add_argument("--n-blocks", type=int, default=8, help="时间分块数 B（默认 8）")
    parser.add_argument("--n-buckets", type=int, default=128, help="SOC 合并桶数（默认 128）")
    parser.add_argument("--k-per-bucket", type=int, default=1, help="每桶保留状态数 k（默认 1）")
    parser.add_argument("--seed", type=int, default=2026, help="随机种子（默认 2026）")
    parser.add_argument("--skip-demo1", action="store_true", help="跳过示例 1 的单日建库演示")
    parser.add_argument("--out-dir", default=str(ROOT / "outputs" / "fragment_beam_demo"), help="CSV/Excel/JSON 导出目录")
    parser.add_argument("--update-docs", action="store_true", help="将全量基准写入 docs/fragment_beam_benchmark.json")
    parser.add_argument("--render-png", action="store_true", help="渲染图 49/50 PNG 到 docs/assets/（需 Playwright + Chromium）")
    args = parser.parse_args(argv)

    t_start = time.perf_counter()
    cfg = get_preset("two_charge_two_discharge").to_config()

    if not args.skip_demo1:
        demo_single_day(cfg, seed=int(args.seed))

    n_test = int(args.n_test_per_group) if args.n_test_per_group is not None else (50 if args.full else 12)
    n_npv = int(args.n_npv_samples) if args.n_npv_samples is not None else (10_000 if args.full else 2_000)

    print("\n" + "=" * 88)
    print("示例 2 & 3：样本外精度–延迟对账 + 年度 NPV 同情景配对财务桥" + ("（完整冻结基准档）" if args.full else "（快速演示档）"))
    print("=" * 88)
    out = run_fragment_beam_analysis(
        cfg,
        group_mode="season",
        k_keep=28,
        n_train=400,
        n_test_per_group=n_test,
        n_blocks=int(args.n_blocks),
        n_buckets=int(args.n_buckets),
        k_per_bucket=int(args.k_per_bucket),
        n_npv_samples=n_npv,
        include_npv=True,
        include_pareto_sweep=True,
        seed=int(args.seed),
    )
    s = out["summary"]
    _print_kv(
        "精度与物理定理实测",
        [
            ("常规缺口均值（包络 → 束搜索）", f"{s['std_env_mean_gap_pct']:.4f}% → {s['std_beam_mean_gap_pct']:.4f}%"),
            ("常规缺口中位（包络 → 束搜索）", f"{s['std_env_median_gap_pct']:.4f}% → {s['std_beam_median_gap_pct']:.4f}%"),
            ("常规全候选池(~370柱)平均缺口", f"{s['std_full_pool_mean_gap_pct']:.4f}%"),
            ("压力缺口均值（包络 → 束搜索）", f"{s['stress_env_mean_gap_pct']:.4f}% → {s['stress_beam_mean_gap_pct']:.4f}%"),
            ("压力缺口中位（包络 → 束搜索）", f"{s['stress_env_median_gap_pct']:.4f}% → {s['stress_beam_median_gap_pct']:.4f}%"),
            ("下界违例 / 低于纯包络次数", f"{s['lower_bound_violation_count']} / {s['below_envelope_count']}（均必须为 0）"),
            ("物理约束最大残差", f"{s['max_physical_violation']:.3e}"),
        ],
    )
    _print_kv(
        "单代表日在线耗时与加速比（实测）",
        [
            ("片段束搜索单情景耗时", f"{s['beam_ms_per_day']:.4f} ms"),
            ("纯包络点积单情景耗时", f"{s['env_ms_per_day']:.4f} ms"),
            ("预建矩阵 LP 单情景耗时", f"{s['lp_ms_per_day']:.4f} ms"),
            ("严格互斥 MILP 单情景耗时", f"{s['milp_ms_per_day']:.4f} ms"),
            ("束搜索相对 MILP / LP 加速比", f"{s['beam_speedup_vs_milp']:,.2f}× / {s['beam_speedup_vs_lp']:,.2f}×"),
        ],
    )
    _print_kv(
        "年度 NPV 配对财务指标（同价格路径配对）",
        [
            ("NPV 均值：包络 → 束搜索", f"{s['npv_env_mean_yuan']:,.2f} → {s['npv_beam_mean_yuan']:,.2f} 元（{s['npv_beam_gain_vs_env_yuan']:+,.2f} 元）"),
            ("相对固定轨迹的 NPV 增益", f"{s['npv_beam_gain_vs_fix_yuan']:+,.2f} 元"),
            ("NPV P5 增益（束搜索 - 包络）", f"{s['npv_beam_p5_gain_vs_env_yuan']:+,.2f} 元"),
            ("CVaR95 尾部均值增益", f"{s['npv_beam_cvar95_gain_vs_env_yuan']:+,.2f} 元"),
            ("NPV 胜出比例（束搜索 > 包络）", f"{s['npv_beam_win_vs_env_prob_pct']:.4f}%"),
            ("日均 EFC：固定 / 包络 / 束搜索", f"{s['avg_efc_fix_annual']:.4f} / {s['avg_efc_env_annual']:.4f} / {s['avg_efc_beam_annual']:.4f} 次/日"),
        ],
    )

    # 导出到 --out-dir（不触碰 docs，除非显式 --update-docs）
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out["kpi_df"].to_csv(out_dir / "fragment_beam_kpi.csv", index=False, encoding="utf-8-sig")
    out["pareto_df"].to_csv(out_dir / "fragment_beam_pareto.csv", index=False, encoding="utf-8-sig")
    out["npv_compare_df"].to_csv(out_dir / "fragment_beam_npv_compare.csv", index=False, encoding="utf-8-sig")
    out["reconciliation_df"].to_csv(out_dir / "fragment_beam_reconciliation.csv", index=False, encoding="utf-8-sig")
    import pandas as pd

    with pd.ExcelWriter(out_dir / "fragment_beam_report.xlsx", engine="openpyxl") as writer:
        for sheet, df in {
            "核心KPI": out["kpi_df"],
            "精度延迟帕累托": out["pareto_df"],
            "NPV风险对比": out["npv_compare_df"],
            "样本外对账明细": out["reconciliation_df"],
        }.items():
            df.to_excel(writer, sheet_name=sheet[:31], index=False)

    if args.update_docs and args.full:
        doc_json_path = ROOT / "docs" / "fragment_beam_benchmark.json"
        payload = {
            "meta": {
                "script": "PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png",
                "version": bess_arbitrage.__version__,
                "config_preset": "two_charge_two_discharge",
                "load_enabled": bool(cfg.load.enabled),
                "python_version": platform.python_version(),
                "machine_logical_cpus": os.cpu_count(),
                "numpy_version": np.__version__,
                "price_source_note": "电价形态扰动为合成演示参数（非交易中心实录电价）；基准电价为配置内演示分时电价",
                "gold_standard_note": s["gold_standard_note"],
                "speedup_baseline_note": s["speedup_baseline_note"],
                "note": "所有数值均为一次完整运行的真实输出；reconciliation_table 自包含全部样本外明细，可直接复算 summary。",
                "total_wall_seconds_excluding_png": round(time.perf_counter() - t_start, 3),
            },
            "summary": s,
            "kpi_table": json.loads(out["kpi_df"].to_json(orient="records", force_ascii=False)),
            "pareto_table": json.loads(out["pareto_df"].to_json(orient="records", force_ascii=False)),
            "npv_compare_table": json.loads(out["npv_compare_df"].to_json(orient="records", force_ascii=False)),
            "reconciliation_table": json.loads(out["reconciliation_df"].to_json(orient="records", force_ascii=False)),
            "figures_written": [
                "docs/assets/49_fragment_beam_frontier.png",
                "docs/assets/50_fragment_beam_npv_value.png",
            ],
        }
        doc_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\n[冻结基准 JSON 已写入] {doc_json_path}")

    fig49 = None
    fig50 = None
    if args.render_png or args.full:
        from bess_arbitrage.charts import (
            fragment_beam_accuracy_frontier_figure,
            fragment_beam_npv_value_figure,
        )

        fig49 = fragment_beam_accuracy_frontier_figure(s, out["reconciliation_df"], out["pareto_df"])
        fig50 = fragment_beam_npv_value_figure(
            out["env_npv_samples"], out["beam_npv_samples"], out["fix_npv_samples"], s, out["npv_compare_df"]
        )

    if args.render_png and fig49 is not None and fig50 is not None:
        sys.path.insert(0, str(ROOT / "scripts"))
        from export_readme_charts import _render_figures_to_png

        written = _render_figures_to_png(
            [("49_fragment_beam_frontier", fig49), ("50_fragment_beam_npv_value", fig50)],
            ROOT / "docs" / "assets",
        )
        for fp in written:
            print(f"[PNG 已生成] {fp} ({fp.stat().st_size:,} 字节)")

    assert s["lower_bound_violation_count"] == 0, "下界违例必须为 0"
    assert s["below_envelope_count"] == 0, "低于纯包络次数必须为 0"
    assert s["max_physical_violation"] < 1e-7, "物理约束最大残差必须 < 1e-7"
    print(f"\n全部示例完成，总墙钟耗时 {time.perf_counter() - t_start:.2f} 秒。结果文件目录：{out_dir.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
