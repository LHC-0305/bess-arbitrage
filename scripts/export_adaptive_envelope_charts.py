#!/usr/bin/env python3
"""导出 README 图 46 / 图 47（自适应重调度策略包络引擎）并固化真实实验基准 JSON。

复现方式（在项目根目录执行）：
    python scripts/export_adaptive_envelope_charts.py

说明：
- 全部指标（加速比、MILP 真值下界缺口、NPV/CVaR 增益、双层保本筛查）均由当前代码现场实测产生；
- K 支柱数扫描利用子模贪心选择的前缀一致性（前 K 次选择即对应 K 支柱精选结果），在同一批独立测试价格与
  同一批吞吐测试价格块上受控评估，避免随机样本差异污染精度–速度权衡曲线；
- PNG 通过 Playwright + Chromium 渲染（不依赖 Kaleido）。
"""

from __future__ import annotations

import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from bess_arbitrage.adaptive_envelope import (  # noqa: E402
    PolicyEnvelope,
    _submodular_select,
    generate_perturbed_prices,
    run_adaptive_envelope_analysis,
)
from bess_arbitrage.charts import (  # noqa: E402
    adaptive_envelope_benchmark_figure,
    adaptive_envelope_flexibility_figure,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402

ASSETS_DIR = ROOT / "docs" / "assets"
OUT_JSON = ROOT / "docs" / "adaptive_envelope_benchmark.json"


def compute_controlled_k_sweep(
    eng,
    *,
    k_values: list[int],
    n_test_per_group: int,
    test_seed: int,
    lp_seconds_per_scen: float,
) -> pd.DataFrame:
    """在统一测试集与统一吞吐基准下，受控测量各支柱数 K 的缺口与加速比。"""
    # ① 独立测试集 MILP 真值（一次求值，供所有 K 共享比较）
    p_std_groups = generate_perturbed_prices(
        eng.base_profiles, n_test_per_group, np.random.default_rng(int(test_seed)), eng.perturb, wider=False
    )
    v_milp_list: list[np.ndarray] = []
    for gi in range(eng.G):
        v_milp_list.append(
            np.array([eng.models[gi].solve_milp_exact(p_row)[2] for p_row in p_std_groups[gi]], dtype=float)
        )

    # ② 吞吐评估共享的随机价格块（固定预生成，保证 K 间吞吐差异只来自矩阵宽度 K）
    rng_tp = np.random.default_rng(2026)
    tp_blocks = [generate_perturbed_prices(eng.base_profiles, 50_000, rng_tp, eng.perturb) for _ in range(4)]
    # 预热 BLAS
    for gi in range(eng.G):
        eng.envs[gi].evaluate(tp_blocks[0][gi][:1024])

    # 覆盖集用于子模贪心前缀精选（与 _build_single_envelope 口径一致：75% 常规 + 25% 宽压力）
    rng_cov = np.random.default_rng(eng.seed + 7)
    cover_arr = np.vstack(
        [
            generate_perturbed_prices(eng.base_profiles[:1], 2250, rng_cov, eng.perturb, wider=False)[0],
            generate_perturbed_prices(eng.base_profiles[:1], 750, rng_cov, eng.perturb, wider=True)[0],
        ]
    )

    rows: list[dict[str, float | int]] = []
    max_k = max(k_values)
    for gi_ref in (0,):  # 各组基准 profile 一致时共享同一极点库
        full_env = eng.full_envs[gi_ref]
        r_cov = cover_arr @ full_env.WT
        chosen_order = _submodular_select(r_cov, max_k, mode=eng.selection_mode)

        for k in k_values:
            idx_sel = chosen_order[: min(k, len(chosen_order))]
            env_k = PolicyEnvelope(full_env.C_mat[idx_sel].copy(), full_env.D_mat[idx_sel].copy())
            # 包络精度（对全部 G 组测试集合并求相对缺口均值）
            all_rel = []
            for gi in range(eng.G):
                v_env_g = np.max(p_std_groups[gi] @ env_k.WT, axis=1)
                vm = np.maximum(np.abs(v_milp_list[gi]), 1.0)
                all_rel.append((v_milp_list[gi] - v_env_g) / vm)
            mean_gap_pct = float(np.mean(np.concatenate(all_rel)) * 100.0)

            # 包络纯矩阵重排墙钟（同一价格块扫至累计 1,000,000 次情景评估，取 3 次最小值）
            env_times = []
            for _ in range(3):
                t0 = time.perf_counter()
                done = 0
                while done < 1_000_000:
                    for pb in tp_blocks:
                        if done >= 1_000_000:
                            break
                        for gi in range(eng.G):
                            env_k.evaluate(pb[gi], need_index=False)
                        done += pb[0].shape[0]
                env_times.append(time.perf_counter() - t0)
            t_env_per_scen = min(env_times) / 1_000_000.0
            speedup = lp_seconds_per_scen / max(t_env_per_scen, 1e-15)
            rows.append(
                {
                    "支柱策略数K": int(env_k.K),
                    "平均相对缺口(%)": round(mean_gap_pct, 4),
                    "实测加速比(倍)": round(speedup, 2),
                    "单情景包络耗时(µs)": round(t_env_per_scen * 1e6, 4),
                }
            )
    return pd.DataFrame(rows)


def main() -> int:
    from export_readme_charts import _render_figures_to_png

    cfg = get_preset("two_charge_two_discharge").to_config()
    t_start = time.perf_counter()
    out = run_adaptive_envelope_analysis(
        cfg,
        group_mode="season",
        k_keep=28,
        n_train=400,
        n_samples=100_000,
        n_test_per_group=50,
        n_scen_throughput=1_000_000,
        n_lp_reps=240,
        seed=2026,
    )
    summary = out["summary"]

    # 重建同参数引擎（用于共享 base_profiles / full_envs 做受控 K 扫描，不重复解 MILP）
    from bess_arbitrage.adaptive_envelope import AdaptiveReoptEngine

    eng = AdaptiveReoptEngine(cfg, group_mode="season", k_keep=28, n_train=400, seed=2026)
    pareto_df = compute_controlled_k_sweep(
        eng,
        k_values=[12, 16, 20, 24, 28, 32, 40, 48],
        n_test_per_group=50,
        test_seed=2026 + 999,
        lp_seconds_per_scen=summary["bench_lp_baseline_seconds_per_scenario_ms"] / 1000.0,
    )

    # 取一条常规测试集（第 1 组夏季代表日第 3 个样本）作为形态扰动示意曲线
    p_ex = generate_perturbed_prices(eng.base_profiles, 50, np.random.default_rng(2026 + 999), eng.perturb, wider=False)[2][3]

    fig46 = adaptive_envelope_benchmark_figure(
        summary,
        out["reconciliation_df"],
        pareto_df,
        eng.base_profiles[2],
        p_ex,
    )
    fig46.update_layout(width=1440)

    fig47 = adaptive_envelope_flexibility_figure(
        out["env_npv_samples"],
        out["fix_npv_samples"],
        summary,
        out["strategy_detail_df"],
    )
    fig47.update_layout(width=1440)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    written = _render_figures_to_png(
        [
            ("46_adaptive_envelope_engine", fig46),
            ("47_reopt_flexibility_value", fig47),
        ],
        ASSETS_DIR,
    )

    payload = {
        "meta": {
            "script": "scripts/export_adaptive_envelope_charts.py",
            "config_preset": "two_charge_two_discharge",
            "load_enabled": bool(cfg.load.enabled),
            "python_version": platform.python_version(),
            "machine_logical_cpus": __import__("os").cpu_count(),
            "note": "价格形态扰动为合成演示参数；吞吐加速比为本机同粒度预建矩阵 LP 基线实测值，随机器负载波动",
            "total_script_wall_seconds": round(time.perf_counter() - t_start, 2),
        },
        "summary": summary,
        "kpi_table": out["kpi_df"].to_dict(orient="records"),
        "npv_compare_table": json.loads(out["npv_compare_df"].to_json(orient="records", force_ascii=False)),
        "screening_kpi_table": json.loads(out["screening_kpi_df"].to_json(orient="records", force_ascii=False)),
        "k_sweep_table": json.loads(pareto_df.to_json(orient="records", force_ascii=False)),
        "figures_written": [str(p.name) for p in written],
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[JSON] 已固化基准数据：{OUT_JSON.relative_to(ROOT)}")
    print(f"加速比 = {summary['bench_speedup_vs_lp_same_granularity']:,}× | 包络纯矩阵墙钟 = {summary['bench_envelope_min_of_3_wall_seconds']:.4f}s | LP 基线外推 = {summary['bench_extrapolated_lp_serial_hours_for_n']:.4f} 小时")
    print(f"常规独立测试缺口 mean={summary['std_mean_gap_pct']:.2f}% / median={summary['std_median_gap_pct']:.2f}%，下界违例={summary['lower_bound_violation_count']}")
    print(f"压力独立测试缺口 mean={summary['stress_mean_gap_pct']:.2f}%，固定轨迹 MAPE 压力={summary['stress_fixed_mape_pct']:.2f}%")
    print(f"NPV 均值：重排 {summary['port_npv_env_mean_yuan']:,.2f} 元 vs 固定轨迹 {summary['port_npv_fix_mean_yuan']:,.2f} 元（增益 {summary['port_npv_flexibility_gain_yuan']:+,.2f} 元）")
    print("\nK 扫描表：\n", pareto_df.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
