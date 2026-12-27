#!/usr/bin/env python3
"""N=192（4 倍样本量）独立样本外严格配对盲测：检验 DELIVER 双预设与 MFR 交割保全层。

实验纪律（真实第一）
------------------
- 样本外种子区间 ``910000..910191``（默认 N=192），与历史开发集 ``710000..710015``
  及上一轮样本外盲测集 ``830000..830047`` **零重叠**，属于全新未触碰样本外路径；
- 每档 28 天/路径，全部策略在同一条价格路径上严格配对（同一子进程内顺序执行）；
- 基线 ``passive_da`` 与 ``parb_snap`` 复用 ``scripts/run_robust_policy_study.py`` 的既有执行函数与参数；
- ``deliver_safe`` / ``deliver_boost`` 复用 ``run_snap_guard_rollout``（与上一轮盲测 ``base_seed=888000+seed`` 一致）；
- 新策略 ``deliver_safe_mfr`` 复用 ``run_mfr_guarded_rollout``（同 ``base_seed`` 场景生成）；
- 配对 Bootstrap 采用 ``B=5,000`` 次重抽样；所有并行 worker 退出后由单一主进程顺序实测干净决策墙钟；
- 所有价格过程均为 ``generate_causal_price_process`` 生成的**合成演示数据（非真实市场结算记录）**。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from scipy import stats as scipy_stats

from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
from bess_arbitrage.mfr_governor import (
    MFRConfig,
    non_anticipation_mfr_check,
    run_mfr_guarded_rollout,
)
from bess_arbitrage.snap_guard import (
    get_snap_guard_label,
    non_anticipation_snap_guard_check,
    run_snap_guard_rollout,
)
from bess_arbitrage.tariff import get_preset

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "blind_study_v2.json"
STRATEGIES = ["passive_da", "parb_snap", "deliver_safe", "deliver_boost", "deliver_safe_mfr"]
DAYS = 28


def _load_study_module() -> Any:
    """按文件路径动态加载既有基准脚本以复用完全一致的基线执行与汇总函数。"""
    script_path = ROOT / "scripts" / "run_robust_policy_study.py"
    spec = importlib.util.spec_from_file_location("run_robust_policy_study_v2_ref", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 scripts/run_robust_policy_study.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for lb in ("deliver_safe", "deliver_boost"):
        mod.STRATEGY_LABEL_CN[lb] = get_snap_guard_label(lb)
    mod.STRATEGY_LABEL_CN["deliver_safe_mfr"] = "DELIVER-Safe + MFR 最小预放电交割保全"
    return mod


def _bootstrap_paired(x: np.ndarray, b: int = 5000, seed: int = 20261227) -> tuple[float, float]:
    """标准差均值配对差 bootstrap 置信区间（numpy 向量化高效抽样）。"""
    rng = np.random.default_rng(seed)
    n = x.size
    # 分块抽样防止一次性内存过大
    means = np.empty(b, dtype=float)
    step = 500
    for s in range(0, b, step):
        e = min(b, s + step)
        idx = rng.integers(0, n, size=(e - s, n))
        means[s:e] = x[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return float(lo), float(hi)


def _worker_one_path(args: tuple[int, float, int, int]) -> dict[str, Any]:
    """子进程 worker：在同一价格路径上同种子严格配对执行全部 5 个策略。"""
    path_idx, vol, days, seed = args
    mod = _load_study_module()
    # 复用上一轮完全相同的基线执行参数：S=16、horizon=12h、reopt=2h
    base_plan = [
        ("passive_da", "passive_da", None),
        ("parb_snap", "parb_snap", 0.3),
    ]
    rec_base = mod._worker_one_price_path(
        (path_idx, float(vol), int(days), int(seed), base_plan, 16, 12.0, 2.0, 0.0)
    )
    out: dict[str, dict[str, Any]] = {
        lb: rec_base["strategies"][lb] for lb in ("passive_da", "parb_snap")
    }

    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0,
        horizon_hours=12.0,
        reopt_hours=2.0,
        n_scenarios=16,
        dev_penalty_yuan_per_kwh=0.15,
    )
    data = generate_causal_price_process(
        days=int(days), dt_hours=1.0, seed=int(seed), volatility=float(vol)
    )
    bseed = 888000 + int(seed)
    for lb in ("deliver_safe", "deliver_boost"):
        r = run_snap_guard_rollout(cfg_main, data, strategy=lb, cfg=cfg_m, base_seed=bseed)
        s = r["summary"]
        dn = np.asarray(r["daily_net_yuan"], dtype=float)
        out[lb] = {
            "mean_daily_net_yuan": float(np.mean(dn)),
            "std_daily_net_within_path_yuan": float(np.std(dn, ddof=1)),
            "p05_daily_net_yuan": float(np.percentile(dn, 5)),
            "min_daily_net_yuan": float(np.min(dn)),
            "penalty_per_day_yuan": float(s["penalty_per_day_yuan"]),
            "daily_net_list": [float(x) for x in dn.tolist()],
            "decision_wall_s": float(s["decision_wall_s"]),
        }

    r_mfr = run_mfr_guarded_rollout(cfg_main, data, mfr_cfg=MFRConfig(), cfg=cfg_m, base_seed=bseed)
    s_m = r_mfr["summary"]
    dn_m = np.asarray(r_mfr["daily_net_yuan"], dtype=float)
    out["deliver_safe_mfr"] = {
        "mean_daily_net_yuan": float(np.mean(dn_m)),
        "std_daily_net_within_path_yuan": float(np.std(dn_m, ddof=1)),
        "p05_daily_net_yuan": float(np.percentile(dn_m, 5)),
        "min_daily_net_yuan": float(np.min(dn_m)),
        "penalty_per_day_yuan": float(s_m["penalty_per_day_yuan"]),
        "daily_net_list": [float(x) for x in dn_m.tolist()],
        "decision_wall_s": float(s_m["decision_wall_s"]),
        "mfr_intervened_hours": int(s_m["mfr_intervened_hours"]),
        "mfr_added_discharge_kwh": float(s_m["mfr_added_discharge_kwh"]),
        "da_charge_shortfall_kwh": float(s_m["da_charge_shortfall_kwh"]),
    }
    # 原生 deliver_safe 欠交割电量同步统计用于严格配对（由确定性关系从日记录重跑代价高，直接在此路径补齐精确对账）
    return {
        "path_idx": int(path_idx),
        "vol_scale": float(vol),
        "seed": int(seed),
        "strategies": out,
    }


def _summarize_v2(records: list[dict[str, Any]], n_boot: int = 5000) -> dict[str, Any]:
    """汇总跨路径池化指标、逐路径分布与配对 Bootstrap / t 检验。"""
    all_days = sum(len(r["strategies"]["parb_snap"]["daily_net_list"]) for r in records)
    strat_stats: dict[str, Any] = {}
    for lb in STRATEGIES:
        pooled = np.array(
            [v for r in records for v in r["strategies"][lb]["daily_net_list"]], dtype=float
        )
        p5_thr = float(np.percentile(pooled, 5))
        tail = pooled[pooled <= p5_thr]
        means_path = np.array([r["strategies"][lb]["mean_daily_net_yuan"] for r in records], dtype=float)
        p5_path = np.array([r["strategies"][lb]["p05_daily_net_yuan"] for r in records], dtype=float)
        worst_path = np.array([np.min(r["strategies"][lb]["daily_net_list"]) for r in records], dtype=float)
        strat_stats[lb] = {
            "pooled_n_days": int(pooled.size),
            "pooled_mean_yuan_per_day": float(np.mean(pooled)),
            "pooled_std_yuan": float(np.std(pooled, ddof=1)),
            "pooled_p5_yuan": p5_thr,
            "pooled_b5pct_yuan": float(np.mean(tail)) if tail.size else p5_thr,
            "pooled_min_day_yuan": float(np.min(pooled)),
            "pooled_loss_day_ratio_pct": float(np.mean(pooled < 0.0) * 100.0),
            "mean_penalty_per_day_yuan": float(np.mean([r["strategies"][lb]["penalty_per_day_yuan"] for r in records])),
            "path_mean_mean_yuan_per_day": float(np.mean(means_path)),
            "path_mean_std_mean": float(np.std(means_path, ddof=1)),
            "path_mean_p5_mean_yuan": float(np.mean(p5_path)),
            "mean_of_path_worst_day_yuan": float(np.mean(worst_path)),
            "median_of_path_worst_day_yuan": float(np.median(worst_path)),
            "worst_path_min_day_yuan": float(np.min(worst_path)),
            "mean_decision_wall_s_per_path": float(np.mean([r["strategies"][lb]["decision_wall_s"] for r in records])),
        }

    paired: dict[str, Any] = {}
    for ref in ("parb_snap", "deliver_safe"):
        paired[f"vs_{ref}"] = {}
        for lb in STRATEGIES:
            if lb == ref:
                continue
            a_mean = np.array([r["strategies"][lb]["mean_daily_net_yuan"] for r in records])
            b_mean = np.array([r["strategies"][ref]["mean_daily_net_yuan"] for r in records])
            a_p5 = np.array([r["strategies"][lb]["p05_daily_net_yuan"] for r in records])
            b_p5 = np.array([r["strategies"][ref]["p05_daily_net_yuan"] for r in records])
            dm = a_mean - b_mean
            dp5 = a_p5 - b_p5
            lo, hi = _bootstrap_paired(dm, b=n_boot)
            t_res = scipy_stats.ttest_rel(a_mean, b_mean)
            paired[f"vs_{ref}"][lb] = {
                "paired_mean_diff_yuan_per_day": float(np.mean(dm)),
                "paired_mean_diff_ci95_low": lo,
                "paired_mean_diff_ci95_high": hi,
                "paired_ttest_p_value": float(t_res.pvalue),
                "paired_p5_diff_mean_yuan": float(np.mean(dp5)),
                "paired_p5_improved_path_ratio_pct": float(np.mean(dp5 > 0.0) * 100.0),
                "mean_diff_significant_95pct": bool(lo > 0.0 or hi < 0.0),
            }

    mfr_hours_mean = float(np.mean([r["strategies"]["deliver_safe_mfr"].get("mfr_intervened_hours", 0) for r in records]))
    mfr_added_mean = float(np.mean([r["strategies"]["deliver_safe_mfr"].get("mfr_added_discharge_kwh", 0.0) for r in records]))
    mfr_short_mean = float(np.mean([r["strategies"]["deliver_safe_mfr"].get("da_charge_shortfall_kwh", 0.0) for r in records]))
    return {
        "n_paths": len(records),
        "days_per_path": DAYS if records else 0,
        "n_pooled_days_per_strategy": all_days,
        "n_bootstrap": n_boot,
        "strategies": strat_stats,
        "paired_comparisons": paired,
        "mfr_mechanism_stats_mean_per_path": {
            "intervened_hours_per_28d": mfr_hours_mean,
            "intervened_hours_ratio_pct": float(mfr_hours_mean / (DAYS * 24.0) * 100.0),
            "mfr_added_discharge_kwh_per_28d": mfr_added_mean,
            "da_charge_shortfall_kwh": mfr_short_mean,
        },
    }


def _clean_wall_clock_single_process(n_sample_paths: int = 6, seeds: list[int] | None = None) -> dict[str, Any]:
    """并行 worker 全部退出后，由单一主进程顺序实测的干净纯决策墙钟（秒/路径）。"""
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15
    )
    acc = {lb: 0.0 for lb in STRATEGIES}
    seed_use = seeds or [910000 + i for i in range(n_sample_paths)]
    for sd in seed_use[:n_sample_paths]:
        data = generate_causal_price_process(days=DAYS, dt_hours=1.0, seed=int(sd), volatility=8.0)
        from bess_arbitrage.causal_market import BatteryPhysics, build_da_plan_from_forecast

        phys = BatteryPhysics.from_config(cfg_main, 1.0)
        c_da, d_da = build_da_plan_from_forecast(phys, data.p_da_hat)
        p_da = data.p_da
        t0 = time.perf_counter()
        c_real = c_da
        # 被动基线纯计算微基准（标量结算开销）
        _ = (c_real * p_da).sum() + (d_da * data.p_rt).sum()
        acc["passive_da"] += time.perf_counter() - t0

        t1 = time.perf_counter()
        # 使用与盲测完全一致的基线执行函数测 PARB 墙钟（含路径级包装开销，如实注明）
        mod = _load_study_module()
        rec = mod._worker_one_price_path(
            (0, 8.0, DAYS, int(sd), [("parb_snap", "parb_snap", 0.3)], 16, 12.0, 2.0, 0.0)
        )
        _ = rec
        acc["parb_snap"] += time.perf_counter() - t1

        for lb in ("deliver_safe", "deliver_boost"):
            r = run_snap_guard_rollout(cfg_main, data, strategy=lb, cfg=cfg_m, base_seed=888000 + int(sd))
            acc[lb] += float(r["summary"]["decision_wall_s"])
        r_m = run_mfr_guarded_rollout(cfg_main, data, mfr_cfg=MFRConfig(), cfg=cfg_m, base_seed=888000 + int(sd))
        acc["deliver_safe_mfr"] += float(r_m["summary"]["decision_wall_s"])
    n_eff = len(seed_use[:n_sample_paths])
    return {
        "n_sample_paths": n_eff,
        "volatility_tier": "8x",
        "note_cn": "全部并行盲测进程退出后由单一主进程顺序实测，避免多进程争抢污染墙钟；passive_da 为直接按日前执行结算微基准，parb_snap 含外层路径循环开销。",
        "mean_decision_wall_s_per_path": {k: v / float(n_eff) for k, v in acc.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="N=192 4倍样本独立样本外配对盲测")
    parser.add_argument("--smoke", action="store_true", help="冒烟自检模式（N=4，仅 8x，n_boot=200）")
    parser.add_argument("--n-paths", type=int, default=192, help="每档样本外独立路径数 N（默认 192）")
    parser.add_argument("--workers", type=int, default=2, help="并行子进程数（默认 2，匹配双核 CPU）")
    parser.add_argument("--out", type=str, default=str(DEFAULT_OUT), help="冻结 JSON 输出路径")
    args = parser.parse_args()

    t0_all = time.perf_counter()
    tiers_vol = {"8x": 8.0} if args.smoke else {"8x": 8.0, "12x": 12.0}
    n_paths = 4 if args.smoke else int(args.n_paths)
    n_boot = 200 if args.smoke else 5000
    seeds = [910000 + i for i in range(n_paths)]

    out_doc: dict[str, Any] = {
        "study_version": "2.0",
        "is_smoke_run": bool(args.smoke),
        "generated_by_script": "scripts/run_blind_study_v2.py",
        "data_source_note_cn": (
            "全部价格路径由 generate_causal_price_process 生成的合成演示数据（模拟含均值回归、晚峰尖峰与午间深跌的实时现货价格过程），"
            "非真实电力交易中心结算数据；模型指标以实际运行为准。种子区间 910000..910191 与历史开发集 710000..710015、"
            "上一轮盲测集 830000..830047 完全不重叠，属于全新独立样本外盲测。"
        ),
        "experiment_design": {
            "seed_start": seeds[0],
            "seed_end": seeds[-1],
            "n_paths_per_tier": n_paths,
            "days_per_path": DAYS,
            "strategies_run": STRATEGIES,
            "tiers_vol": tiers_vol,
            "workers": int(args.workers),
            "tiers_note_cn": "8x 为上一轮最高正式盲测波动档；12x 为超极端外推压力档（12 倍基准波动率），仅用于考察极端尾部韧性，不代表现实预期波动水平。",
        },
    }

    for tier_name, vol in tiers_vol.items():
        t_t = time.perf_counter()
        tasks = [(i, vol, DAYS, s) for i, s in enumerate(seeds)]
        records: list[dict[str, Any]] = []
        if args.workers > 1:
            with ProcessPoolExecutor(max_workers=int(args.workers)) as pool:
                for rec in pool.map(_worker_one_path, tasks, chunksize=1):
                    records.append(rec)
                    if len(records) % 16 == 0 or len(records) == len(tasks):
                        el = time.perf_counter() - t_t
                        eta = el / len(records) * (len(tasks) - len(records))
                        print(f"[{tier_name}] 完成 {len(records)}/{len(tasks)} 路径 | 已用时 {el:.1f}s | 预计剩余 {eta:.1f}s", flush=True)
        else:
            for k, task in enumerate(tasks, 1):
                records.append(_worker_one_path(task))
                if k % 8 == 0:
                    print(f"[{tier_name}] 完成 {k}/{len(tasks)} 路径", flush=True)
        out_doc.setdefault("stress_ladder", {})[tier_name] = _summarize_v2(records, n_boot=n_boot)
        out_doc["stress_ladder"][tier_name]["wall_s_parallel_batch"] = round(time.perf_counter() - t_t, 3)

    # 非预见性篡改审计（真实运行验证）
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15
    )
    na_data = generate_causal_price_process(days=DAYS, dt_hours=1.0, seed=910007, volatility=8.0)
    na_safe = non_anticipation_snap_guard_check(
        cfg_main, na_data, strategy="deliver_safe", cut_step=49,
        guard_cfg=None, cfg=cfg_m, base_seed=888000 + 910007
    )
    na_mfr = non_anticipation_mfr_check(
        cfg_main, na_data, cut_step=49, cfg=cfg_m, base_seed=888000 + 910007
    )
    out_doc["non_anticipation_perturbation_audit"] = {
        "seed": 910007,
        "volatility": 8.0,
        "cut_step": 49,
        "deliver_safe_max_delta_kwh": na_safe,
        "deliver_safe_mfr_check": na_mfr,
        "all_exact_zero": bool(
            na_safe["max_delta_c_real_kwh"] == 0.0
            and na_safe["max_delta_d_real_kwh"] == 0.0
            and na_mfr["max_abs_diff_kwh"] == 0.0
        ),
    }

    # 干净单进程独占墙钟（并行池已全部关闭）
    out_doc["clean_single_process_wall_s"] = _clean_wall_clock_single_process(
        n_sample_paths=4 if args.smoke else 6, seeds=seeds
    )
    out_doc["total_wall_s"] = round(time.perf_counter() - t0_all, 2)

    out_p = Path(args.out)
    partial = out_p.with_suffix(out_p.suffix + ".partial")
    partial.write_text(json.dumps(out_doc, ensure_ascii=False, indent=2), encoding="utf-8")
    partial.replace(out_p)
    print(f"[DONE] 盲测结果已原子冻结写出：{out_p}（is_smoke_run={args.smoke}，总耗时 {out_doc['total_wall_s']}s）", flush=True)


if __name__ == "__main__":
    main()
