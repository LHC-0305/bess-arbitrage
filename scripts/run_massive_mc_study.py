#!/usr/bin/env python3
"""运行大规模因果蒙特卡洛、2×2 因子消融、波动率压力阶梯与吞吐压测并写入冻结 JSON。

真实性与口径声明：
- 本脚本直接调用核心模块 ``bess_arbitrage.massive_mc.run_massive_mc_study``，不在脚本内硬编码收益或指标；
- 所有策略共用同一批合成演示价格路径（默认 20,000 条独立路径 × 14 天 = 280,000 个模拟日），属于**演示数据**；
- 模型指标以实际运行为准；冻结 PWL 权重来自 ``docs/causal_market_benchmark.json``（训练种子与测试种子隔离）；
- 吞吐对比同时给出同一批 N_sub 路径的直接实测加速比，以及分子线性外推/分母全量实测的等效同任务加速比。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/run_massive_mc_study.py
快速冒烟自检（约 30~60 秒）：
    PYTHONPATH=src python scripts/run_massive_mc_study.py --smoke --output docs/massive_mc_smoke.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

# 必须在导入 numpy / scipy 之前固定 BLAS 单线程，避免 OpenMP 自旋线程争抢 CPU 干扰在线决策计时
for _env_var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_env_var] = "1"

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage.massive_mc import MassiveMCConfig, run_massive_mc_study  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "massive_mc_benchmark.json"


def main(argv: list[str] | None = None) -> int:
    """命令行入口：执行研究、原子写入 JSON 并打印核心结论摘要。"""
    parser = argparse.ArgumentParser(description="大规模因果蒙特卡洛与吞吐压测（真实模拟，演示价格过程）")
    parser.add_argument("--output", type=str, default=str(DEFAULT_OUT), help="输出 JSON 文件路径")
    parser.add_argument("--workers", type=int, default=2, help="离线日前 LP 与子集精算的进程池并行进程数")
    parser.add_argument("--smoke", action="store_true", help="使用缩减规模参数做端到端冒烟测试（非正式基准）")
    parser.add_argument("--n-full", type=int, default=None, help="覆盖全量路径数（调试用）")
    parser.add_argument("--n-sub", type=int, default=None, help="覆盖 LP 精算子集路径数（调试用）")
    args = parser.parse_args(argv)

    ref_path = ROOT / "docs" / "causal_market_benchmark.json"
    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    s_ref = ref["summary"]
    mean_by_key = {r["策略键"]: float(r["日均净收益均值(元/日)"]) for r in ref["strategy_table"]}

    if args.smoke:
        mc = MassiveMCConfig(
            n_paths_full=400,
            days_per_path=14,
            n_subset_lp=16,
            stress_vol_scales=(1.0, 4.0),
            stress_paths_per_scale=150,
            stress_lp_paths_per_scale=4,
            batch_chunk_size=1000,
            da_chunk_size=50,
            n_workers=max(1, int(args.workers)),
        )
    else:
        mc = MassiveMCConfig(n_workers=max(1, int(args.workers)))
    if args.n_full is not None:
        mc = MassiveMCConfig(**{**mc.__dict__, "n_paths_full": args.n_full})
    if args.n_sub is not None:
        mc = MassiveMCConfig(**{**mc.__dict__, "n_subset_lp": args.n_sub})

    cfg = get_preset("two_charge_two_discharge").to_config()
    report = run_massive_mc_study(
        cfg,
        pwl_weights=ref["pwl_weights"],
        pwl_gain=float(s_ref["pwl_gain_calibrated"]),
        pwl_deadband_ratio=float(s_ref["pwl_deadband_calibrated"]),
        pwl_residual_mode=bool(s_ref["pwl_residual_mode"]),
        pwl_reference_daily_mean_yuan=mean_by_key.get("pwl_adp_fast"),
        passive_reference_daily_mean_yuan=mean_by_key.get("passive_da"),
        mc_cfg=mc,
    )
    report["is_smoke_run"] = bool(args.smoke)

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)

    print("\n================ 大规模蒙特卡洛研究摘要 ================")
    print(f"输出文件：{out_path}")
    print(f"主测试路径数：{report['full_mc']['n_paths']:,}，模拟日总数：{report['full_mc']['n_simulated_days_total']:,}")
    for k, v in report["full_mc"]["strategies"].items():
        r = v["risk"]
        print(
            f"  [全量] {k}: 日均={r['path_mean_daily_yuan']:.4f} 元/日 "
            f"(95%CI [{r['path_ci95_low_yuan']:.4f}, {r['path_ci95_high_yuan']:.4f}]), "
            f"CVaR99(路径日均)={r['path_cvar99_daily_yuan']:.2f}, 日度CVaR99={r['day_cvar99_yuan']:.2f}"
        )
    th = report["throughput"]
    print(
        f"直接实测加速比（N_sub={th['subset_direct_measured']['n_paths']}）："
        f"PWL vs LP-AR1 = {th['subset_direct_measured']['direct_speedup_pwl_vs_lp_ar1']:.2f}x；"
        f"被动 vs LP-AR1 = {th['subset_direct_measured']['direct_speedup_passive_vs_lp_ar1']:.2f}x"
    )
    print(
        f"全量等效吞吐加速比（外推分子/实测分母）：PWL = "
        f"{th['full_scale_throughput']['equiv_speedup_pwl_at_full_extrapolated_over_measured']:.1f}x，"
        f"被动 = {th['full_scale_throughput']['equiv_speedup_passive_at_full_extrapolated_over_measured']:.1f}x"
    )
    print(f"全局审计：{report['global_audit']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
