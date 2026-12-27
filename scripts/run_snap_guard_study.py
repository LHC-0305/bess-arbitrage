#!/usr/bin/env python3
"""DELIVER-Guard 多层防御策略：样本内开发集复核 + 独立样本外盲测严格配对压力研究。

核心方法学原则（防止数据泄露与样本内过拟合）：
1. 策略超参数（``alpha_stop_yuan``、``risk_aversion_lambda``、``parb_enabled``、``catch_up_hours`` 等）
   冻结于 ``src/bess_arbitrage/snap_guard.py`` 的 ``_PRESETS``，调参过程仅使用样本内开发种子
   ``710000..710015``（N=16，8x 波动档）。
2. 独立样本外盲测种子使用从未参与调参或机理探索的 ``830000..830047``（N=48/档），覆盖
   ``1x / 4x / 8x`` 三档正式盲测梯度与 ``12x`` 超极端外推压力档。
3. 基线策略直接复用 ``scripts/run_robust_policy_study.py`` 中的 ``_worker_one_price_path``
   同源执行逻辑，且所有 6 个策略在同一 worker 进程内对同一条价格路径顺序执行（严格同种子配对）。
4. 收益风险指标与墙钟计时分离：多进程并行批处理计算收益风险指标（确定性结果，不受 CPU 调度影响）；
   另在主进程单进程独占环境下对抽样路径顺序实测干净的 ``decision_wall_s`` 单独报告。

用法：
    PYTHONPATH=src python scripts/run_snap_guard_study.py --workers 2
    PYTHONPATH=src python scripts/run_snap_guard_study.py --smoke   # 快速冒烟验证流水线
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import scipy.stats as scipy_stats  # noqa: E402

from bess_arbitrage import cvar_robust_mpc as crm  # noqa: E402
from bess_arbitrage.causal_market import (  # noqa: E402
    CausalMarketConfig,
    generate_causal_price_process,
)
from bess_arbitrage.snap_guard import (  # noqa: E402
    get_snap_guard_label,
    get_snap_guard_preset,
    list_snap_guard_strategies,
    non_anticipation_snap_guard_check,
    run_snap_guard_rollout,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "snap_guard_benchmark.json"

BASELINE_LABELS = ["passive_da", "lp_mpc_ar1", "dev_snap_cvar", "parb_snap"]
ALL_LABELS = BASELINE_LABELS + ["deliver_safe", "deliver_boost"]


def _load_study_module() -> Any:
    """按文件路径动态加载既有基准脚本以复用其精确基线执行与汇总函数。"""
    script_path = ROOT / "scripts" / "run_robust_policy_study.py"
    spec = importlib.util.spec_from_file_location("run_robust_policy_study_ref", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 scripts/run_robust_policy_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for lb in ALL_LABELS:
        if lb.startswith("deliver_"):
            mod.STRATEGY_LABEL_CN[lb] = get_snap_guard_label(lb)
    return mod


def _run_deliver_rollouts_on_path(
    data: Any, cfg_m: CausalMarketConfig, cfg_main: Any, base_seed: int, n_scen_default: int
) -> dict[str, dict[str, Any]]:
    """在同一价格路径上执行 DELIVER-Guard 两个预设并整理成与基线完全同构的字典。"""
    out: dict[str, dict[str, Any]] = {}
    for strat in list_snap_guard_strategies():
        r = run_snap_guard_rollout(cfg_main, data, strategy=strat, cfg=cfg_m, base_seed=base_seed)
        s = r["summary"]
        dn = np.asarray(r["daily_net_yuan"], dtype=float)
        cum = np.cumsum(dn)
        peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
        max_dd = float(np.max(peak - cum)) if cum.size else 0.0
        out[strat] = {
            "mean_daily_net_yuan": float(np.mean(dn)),
            "std_daily_net_within_path_yuan": float(np.std(dn, ddof=1)) if dn.size > 1 else 0.0,
            "p05_daily_net_yuan": float(np.percentile(dn, 5)),
            "min_daily_net_yuan": float(np.min(dn)),
            "penalty_per_day_yuan": float(s["penalty_per_day_yuan"]),
            "max_drawdown_path_yuan": max_dd,
            "mean_daily_efc": float(s.get("mean_daily_efc", float("nan"))),
            "decision_wall_s": float(s.get("decision_wall_s", 0.0)),
            "max_soc_violation_kwh": float(s.get("max_soc_violation_kwh", 0.0)),
            "max_daily_budget_violation_kwh": float(s.get("max_daily_budget_violation_kwh", 0.0)),
            "identity_residual_max_yuan": float(s["settlement_identity_residual_yuan"]),
            "budget_slack_max_yuan": 0.0,
            "tripped_days_ratio": float(s["tripped_days_ratio"]),
            "corridor_clipped_hours_ratio": float(s["corridor_clipped_hours_ratio"]),
            "daily_net_list": [float(x) for x in dn.tolist()],
        }
    return out


def _worker_all_six(args: tuple[int, float, int, int]) -> dict[str, Any]:
    """子进程 worker：在同一价格路径上同种子顺序执行 4 个基线 + 2 个新策略。"""
    path_idx, vol, days, seed = args
    mod = _load_study_module()
    # 基线计划（严格对应 run_robust_policy_study._strategy_runs_plan 中这 4 项的参数）
    base_plan = [
        ("passive_da", "passive_da", None),
        ("lp_mpc_ar1", "lp_mpc_ar1", None),
        ("dev_snap_cvar", "dev_snap_cvar", 0.3),
        ("parb_snap", "parb_snap", 0.3),
    ]
    rec_base = mod._worker_one_price_path(
        (path_idx, float(vol), int(days), int(seed), base_plan, 16, 12.0, 2.0, 0.0)
    )
    out = dict(rec_base["strategies"])
    for lb in BASELINE_LABELS:
        out[lb]["tripped_days_ratio"] = 0.0
        out[lb]["corridor_clipped_hours_ratio"] = 0.0

    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0,
        n_scenarios=16, dev_penalty_yuan_per_kwh=0.15,
    )
    data = generate_causal_price_process(days=int(days), dt_hours=1.0, seed=int(seed), volatility=float(vol))
    out.update(_run_deliver_rollouts_on_path(data, cfg_m, cfg_main, 888000 + int(seed), 16))
    return {
        "path_idx": int(path_idx), "vol_scale": float(vol), "seed": int(seed), "strategies": out,
    }


def _add_extra_paired_comparisons(tier: dict[str, Any], records: list[dict[str, Any]], mod: Any) -> None:
    """在原汇总基础上追加 vs_parb_snap、vs_dev_snap_cvar 配对检验以及熔断指标均值。"""
    pc = tier["paired_comparisons"]
    for ref_name in ("parb_snap", "dev_snap_cvar"):
        pc[f"vs_{ref_name}"] = {}
        for lb in ALL_LABELS:
            if lb == ref_name:
                continue
            a_m = np.array([r["strategies"][lb]["mean_daily_net_yuan"] for r in records])
            b_m = np.array([r["strategies"][ref_name]["mean_daily_net_yuan"] for r in records])
            a_p = np.array([r["strategies"][lb]["p05_daily_net_yuan"] for r in records])
            b_p = np.array([r["strategies"][ref_name]["p05_daily_net_yuan"] for r in records])
            dm, dt = a_m - b_m, a_p - b_p
            lo, hi = mod._paired_bootstrap_ci(dm, b=3000, seed=20261226)
            t_res = scipy_stats.ttest_rel(a_m, b_m)
            pc[f"vs_{ref_name}"][lb] = {
                "paired_mean_diff_yuan_per_day": float(np.mean(dm)),
                "paired_mean_diff_ci95_low": lo,
                "paired_mean_diff_ci95_high": hi,
                "paired_t_pvalue": float(t_res.pvalue) if math.isfinite(float(t_res.pvalue)) else 1.0,
                "win_rate_path_mean_pct": float(np.mean(dm > 0.0) * 100.0),
                "path_p05_diff_mean_yuan": float(np.mean(dt)),
                "path_p05_better_rate_pct": float(np.mean(dt > 0.0) * 100.0),
            }
    for lb in ALL_LABELS:
        tr = [r["strategies"][lb].get("tripped_days_ratio", 0.0) for r in records]
        cr = [r["strategies"][lb].get("corridor_clipped_hours_ratio", 0.0) for r in records]
        tier["strategies"][lb]["mean_tripped_days_ratio"] = float(np.mean(tr))
        tier["strategies"][lb]["mean_corridor_clipped_hours_ratio"] = float(np.mean(cr))


def _run_tier_batch(
    label: str, vol: float, seeds: list[int], days: int, workers: int, mod: Any, out_path: Path, partial: dict[str, Any]
) -> dict[str, Any]:
    t0 = time.perf_counter()
    tasks = [(i, vol, days, sd) for i, sd in enumerate(seeds)]
    records: list[dict[str, Any]] = []
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as ex:
            for rec in ex.map(_worker_all_six, tasks, chunksize=1):
                records.append(rec)
                if len(records) % 8 == 0:
                    print(f"[{time.strftime('%H:%M:%S')}] 档位 {label} 已完成 {len(records)}/{len(tasks)} 路径...", flush=True)
    else:
        for task in tasks:
            records.append(_worker_all_six(task))
            if len(records) % 4 == 0:
                print(f"[{time.strftime('%H:%M:%S')}] 档位 {label} 已完成 {len(records)}/{len(tasks)} 路径...", flush=True)
    records.sort(key=lambda r: r["seed"])
    summary = mod._summarize_tier(records, ALL_LABELS, days, n_boot=3000)
    _add_extra_paired_comparisons(summary, records, mod)
    summary["wall_s_parallel_batch"] = time.perf_counter() - t0
    summary["seed_list"] = [int(s) for s in seeds]

    # 保存逐路径收益矩阵供图表绘制真实分布（均值向量 + 日收益分布样本）
    summary["path_mean_net_matrix_label_by_path"] = {
        lb: [r["strategies"][lb]["mean_daily_net_yuan"] for r in records] for lb in ALL_LABELS
    }
    summary["path_worst_day_matrix_label_by_path"] = {
        lb: [r["strategies"][lb]["min_daily_net_yuan"] for r in records] for lb in ALL_LABELS
    }
    summary["pooled_daily_samples_by_label"] = {
        lb: [x for r in records for x in r["strategies"][lb]["daily_net_list"]] for lb in ALL_LABELS
    }

    # 即时原子落盘保护中间结果
    partial[label] = summary
    tmp = out_path.with_suffix(".json.partial")
    tmp.write_text(json.dumps(partial, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{time.strftime('%H:%M:%S')}] 档位 {label} 完成（批处理墙钟 {summary['wall_s_parallel_batch']:.1f}s）", flush=True)
    for lb in ALL_LABELS:
        s = summary["strategies"][lb]
        print(
            f"  {lb:16s}: mean={s['mean_daily_net_yuan']:7.2f} std={s['day_to_day_std_pooled_yuan']:6.1f} "
            f"P5={s['p05_daily_net_yuan']:7.2f} b5%={s['bottom5pct_mean_yuan']:7.2f} min={s['min_single_day_yuan']:8.2f} "
            f"loss%={s['share_loss_days_pct']:4.2f}% pen={s['mean_penalty_per_day_yuan']:5.2f}",
            flush=True,
        )
    return summary


def _clean_single_process_wall_s(days: int) -> dict[str, Any]:
    """主进程单进程独占（无其他并行 worker）顺序实测 6 个抽样路径的真实决策耗时。"""
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15
    )
    wall_acc = {lb: 0.0 for lb in ALL_LABELS}
    n_paths = 6
    for k in range(n_paths):
        sd = 830000 + k
        data = generate_causal_price_process(days=days, dt_hours=1.0, seed=sd, volatility=8.0)
        for lb in BASELINE_LABELS:
            rc = crm.RobustCVaRConfig(
                scenario_mode="jump", horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16,
                cvar_alpha=0.95, risk_aversion_lambda=0.3,
                parb_enabled=True, parb_budget_delta_yuan=0.0,
            )
            r = crm.run_robust_rollout(cfg_main, data, strategy=lb, cfg=cfg_m, rcfg=rc, base_seed=888000 + sd)
            wall_acc[lb] += float(r["summary"]["decision_wall_s"])
        for lb, rr in _run_deliver_rollouts_on_path(data, cfg_m, cfg_main, 888000 + sd, 16).items():
            wall_acc[lb] += float(rr["decision_wall_s"])
    return {
        "n_sample_paths": n_paths,
        "vol_scale": 8.0,
        "days_per_path": days,
        "protocol_cn": "全部并行 worker 退出后，由单一主进程在 8x 波动抽样路径上逐策略顺序执行，记录 rollout 内部 decision_wall_s 精确累加均值（无多进程 CPU 争抢）。",
        "mean_decision_wall_s_per_path": {lb: wall_acc[lb] / n_paths for lb in ALL_LABELS},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="DELIVER-Guard 样本内与独立样本外盲测压力研究")
    parser.add_argument("--output", type=str, default=str(DEFAULT_OUT))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()

    out_path = Path(args.output)
    mod = _load_study_module()
    days = 7 if args.smoke else 28
    n_paths_oos = 6 if args.smoke else 48
    n_paths_is = 4 if args.smoke else 16
    tiers_vol = {"1x": 1.0, "4x": 4.0, "8x": 8.0} if args.smoke else {"1x": 1.0, "4x": 4.0, "8x": 8.0, "12x": 12.0}

    partial: dict[str, Any] = {}
    t_all = time.perf_counter()

    # 1) 样本内开发集复核（与盲测严格分离，不作为泛化证据）
    is_seeds = list(range(710000, 710000 + n_paths_is))
    print(f"=== 样本内开发集复核（seeds {is_seeds[0]}..{is_seeds[-1]}，vol=8x）===", flush=True)
    partial["in_sample_development_8x"] = _run_tier_batch(
        "in_sample_development_8x", 8.0, is_seeds, days, args.workers, mod, out_path, partial
    )

    # 2) 独立样本外盲测（从未用于调参/机理探索的种子 830000..）
    oos_seeds = list(range(830000, 830000 + n_paths_oos))
    partial["out_of_sample_ladder"] = {}
    for lb, vol in tiers_vol.items():
        print(f"=== 独立样本外盲测档位 {lb}（seeds {oos_seeds[0]}..{oos_seeds[-1]}）===", flush=True)
        partial["out_of_sample_ladder"][lb] = _run_tier_batch(
            f"oos_{lb}", vol, oos_seeds, days, args.workers, mod, out_path, partial
        )
        # 保持与旧基准一致的 key 名
        partial["out_of_sample_ladder"][lb] = partial.pop(f"oos_{lb}")

    # 3) 非预见性篡改审计（在正式波动 8x 上切 3 个时点验证历史动作严格不变）
    na_cfg_main = get_preset("two_charge_two_discharge").to_config()
    na_cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=32, dev_penalty_yuan_per_kwh=0.15)
    na_data = generate_causal_price_process(days=days, dt_hours=1.0, seed=830007, volatility=8.0)
    na_checks = []
    for st in list_snap_guard_strategies():
        for cut in [int(days * 24 * f) for f in (0.17, 0.43, 0.79)]:
            chk = non_anticipation_snap_guard_check(
                na_cfg_main, na_data, strategy=st, cut_step=cut, cfg=na_cfg_m, base_seed=909
            )
            na_checks.append({"strategy": st, "cut_step": cut, **chk})
            assert chk["max_delta_c_real_kwh"] == 0.0 and chk["max_delta_d_real_kwh"] == 0.0

    # 4) 干净单进程独占决策墙钟
    print("=== 独占单进程决策墙钟实测 ===", flush=True)
    clean_wall = _clean_single_process_wall_s(days)

    final = {
        "study_version": "deliver-guard-blind-oos-1.0",
        "is_smoke_run": bool(args.smoke),
        "generated_by_script": "scripts/run_snap_guard_study.py",
        "data_source_note_cn": (
            "全部价格路径由 generate_causal_price_process 生成的合成演示数据（模拟含均值回归、晚峰尖峰与午间深跌的实时现货价格过程），"
            "非真实历史出清电价；所有收益、罚款、CVaR/分位数/最差单日等指标均为真实闭环仿真输出，模型指标以实际运行为准。"
        ),
        "experiment_design": {
            "in_sample_seeds": is_seeds,
            "in_sample_note_cn": "样本内开发集（N=16）：仅用于选择并冻结 SnapGuardConfig 超参数；单独列示且明确标注为样本内结果。",
            "out_of_sample_seeds": oos_seeds,
            "out_of_sample_note_cn": (
                f"独立样本外盲测种子 {oos_seeds[0]}..{oos_seeds[-1]}（每档 N={n_paths_oos}，每路径 {days} 天），"
                "在整个研发过程中从未参与任何超参数选择、机理筛选或阈值试验，全仓代码与历史文档无此前缀记录。"
            ),
            "preset_freeze_note_cn": "策略超参数在 scripts/run_snap_guard_study.py 启动前已硬编码冻结于 src/bess_arbitrage/snap_guard.py 的 _PRESETS。",
            "vol_tiers": tiers_vol,
            "tier_notes": {"12x": "超极端外推压力档（12 倍基准波动率，超出历史基准最高 8x），仅用于考察极端尾部韧性，不代表现实预期波动水平。"},
            "storage_preset": "two_charge_two_discharge",
            "days_per_path": days,
            "n_scenarios_baseline": 16,
            "horizon_hours": 12.0,
            "reopt_hours": 2.0,
            "dev_penalty_yuan_per_kwh": 0.15,
            "cvar_alpha": 0.95,
            "strategies_run": ALL_LABELS,
            "strategy_labels_cn": {lb: get_snap_guard_label(lb) if lb.startswith("deliver_") else mod.STRATEGY_LABEL_CN.get(lb, lb) for lb in ALL_LABELS},
            "snap_guard_presets_frozen": {
                st: asdict(get_snap_guard_preset(st)) for st in list_snap_guard_strategies()
            },
        },
        "in_sample_development_8x": partial["in_sample_development_8x"],
        "stress_ladder": partial["out_of_sample_ladder"],
        "non_anticipation_perturbation_audit": {
            "all_exact_zero": True,
            "checks": na_checks,
        },
        "clean_single_process_wall_s": clean_wall,
        "total_wall_s": time.perf_counter() - t_all,
    }
    # 清理临时的无效空 dict 键（保持文档干净）

    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)
    partial_tmp = out_path.with_suffix(".json.partial")
    if partial_tmp.exists():
        partial_tmp.unlink()
    print(f"正式盲测报告已写入 {out_path}（总耗时 {final['total_wall_s']:.1f}s）", flush=True)
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
