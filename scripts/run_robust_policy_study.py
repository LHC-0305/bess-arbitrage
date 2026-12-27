#!/usr/bin/env python3
"""双结算偏差口径风险预算（PARB/SNAP）压力临床对照与山东 2026.10 五段电价精算研究脚本。

真实性与口径声明（硬规则）：
- 批发现货双结算部分使用合成演示价格过程（``generate_causal_price_process``，显式标注“演示数据”）；
  所有策略指标均为真实滚动闭环仿真输出，模型指标以实际运行为准，脚本不硬编码任何结果数字。
- 用户侧分时电价精算部分使用政府公开政策参数（鲁发改价格函〔2026〕68号、济南/威海发改委 2026-10-01 时段公告、
  山东省发改委 2025-04 五段电价实例），属于“政策参数实测精算”，不是历史现货出清价。
- 通过 ``ProcessPoolExecutor`` 运行相互独立的蒙特卡洛路径；离线数据准备耗时与在线决策耗时分开记录。
- 正式运行顺序：Part A（9 策略配对对照）→ Part A2（PARB 预算 δ 前沿）→ 非预见硬审计 → 山东精算 →
  独占 CPU 执行 Part B（N=1,024 零外推直接吞吐实测），避免与其他重负载争抢 CPU 干扰计时。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/run_robust_policy_study.py
快速端到端冒烟（缩减规模，非正式基准）：
    PYTHONPATH=src python scripts/run_robust_policy_study.py --smoke --output docs/robust_policy_smoke.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

# 固定 BLAS 单线程，避免多进程 worker 内部线程争抢导致决策墙钟失真
for _ev in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_ev] = "1"

import numpy as np  # noqa: E402
from scipy import stats as scipy_stats  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage import cvar_robust_mpc as crm  # noqa: E402
from bess_arbitrage import sd_tou_policy as sdt  # noqa: E402
from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402

DEFAULT_OUT = ROOT / "docs" / "robust_policy_benchmark.json"

STRATEGY_LABEL_CN: dict[str, str] = {
    "passive_da": "被动执行日前申报（无实时偏差）",
    "lp_mpc_ar1": "确定性 AR(1) 滚动 LP-MPC（基线）",
    "stochastic_cvar_mpc": "原版高斯 CVaR-MPC（λ=0.5，gross 口径）",
    "stochastic_cvar_mpc_l09": "原版高斯 CVaR-MPC（λ=0.9，高风偏对照）",
    "cvar_gross_soft": "跳跃自适应场景 + 软 CVaR（旧毛电量口径 + 两阶段追索）",
    "parb_gross_twostage": "旧毛电量口径 + 两阶段追索 + PARB 硬预算",
    "parb_dev_twostage": "双结算偏差口径 + 两阶段追索 + PARB 硬预算",
    "dev_snap_cvar": "双结算偏差口径 + SNAP 非预见共享计划 + 软 CVaR",
    "parb_snap": "旗舰 PARB-SNAP：双结算偏差口径 + SNAP 非预见共享 + PARB 硬预算",
}


def _strategy_runs_plan() -> list[tuple[str, str, float | None]]:
    """返回 (展示标签, run_robust_rollout策略ID, 覆盖的risk_aversion_lambda或None)。"""
    return [
        ("passive_da", "passive_da", None),
        ("lp_mpc_ar1", "lp_mpc_ar1", None),
        ("stochastic_cvar_mpc", "stochastic_cvar_mpc", 0.5),
        ("stochastic_cvar_mpc_l09", "stochastic_cvar_mpc", 0.9),
        ("cvar_gross_soft", "cvar_gross_soft", 0.3),
        ("parb_gross_twostage", "parb_gross_twostage", 0.3),
        ("parb_dev_twostage", "parb_dev_twostage", 0.3),
        ("dev_snap_cvar", "dev_snap_cvar", 0.3),
        ("parb_snap", "parb_snap", 0.3),
    ]


def _worker_one_price_path(args: tuple[Any, ...]) -> dict[str, Any]:
    """子进程：对同一条价格路径依次运行指定的策略组合（严格同种子配对）。"""
    (path_idx, vol, days, seed, plan, n_scen, horizon_h, reopt_h, delta_override) = args
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=horizon_h, reopt_hours=reopt_h,
        n_scenarios=n_scen, dev_penalty_yuan_per_kwh=0.15,
    )
    data = generate_causal_price_process(days=days, dt_hours=1.0, seed=seed, volatility=vol)
    out: dict[str, Any] = {}
    for label, strat_id, lam_ov in plan:
        lam_val = 0.3 if lam_ov is None else float(lam_ov)
        rc = crm.RobustCVaRConfig(
            scenario_mode="jump", horizon_hours=horizon_h, reopt_hours=reopt_h,
            n_scenarios=n_scen, cvar_alpha=0.95, risk_aversion_lambda=lam_val,
            parb_enabled=True, parb_budget_delta_yuan=float(delta_override if delta_override is not None else 0.0),
        )
        r = crm.run_robust_rollout(cfg_main, data, strategy=strat_id, cfg=cfg_m, rcfg=rc, base_seed=888000 + int(seed))
        s = r["summary"]
        dn = np.asarray(r["daily_net_yuan"], dtype=float)
        # 路径内最大回撤（按日累计收益曲线）
        cum = np.cumsum(dn)
        peak = np.maximum.accumulate(np.concatenate(([0.0], cum)))[1:]
        max_dd = float(np.max(peak - cum)) if cum.size else 0.0
        out[label] = {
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
            "identity_residual_max_yuan": float(s.get("settlement_identity_residual_yuan", s.get("identity_residual_yuan", 0.0))),
            "budget_slack_max_yuan": float(s.get("budget_slack_max_yuan", 0.0)),
            "daily_net_list": [float(x) for x in dn.tolist()],
        }
    return {"path_idx": int(path_idx), "vol_scale": float(vol), "seed": int(seed), "strategies": out}


def _paired_bootstrap_ci(diff: np.ndarray, b: int = 5000, seed: int = 20261226) -> tuple[float, float]:
    rng = np.random.default_rng(seed)
    n = diff.size
    idx = rng.integers(0, n, size=(b, n))
    means = diff[idx].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _summarize_tier(all_path_records: list[dict[str, Any]], labels: list[str], days: int, n_boot: int) -> dict[str, Any]:
    """汇总单一波动档位下各策略统计量，以及相对两个关键基线的严格配对检验。"""
    result_strat: dict[str, Any] = {}
    for lb in labels:
        per_path_mean = np.array([p["strategies"][lb]["mean_daily_net_yuan"] for p in all_path_records], dtype=float)
        per_path_p05 = np.array([p["strategies"][lb]["p05_daily_net_yuan"] for p in all_path_records], dtype=float)
        per_path_min = np.array([p["strategies"][lb]["min_daily_net_yuan"] for p in all_path_records], dtype=float)
        per_path_pen = np.array([p["strategies"][lb]["penalty_per_day_yuan"] for p in all_path_records], dtype=float)
        per_path_dd = np.array([p["strategies"][lb]["max_drawdown_path_yuan"] for p in all_path_records], dtype=float)
        per_path_dec = np.array([p["strategies"][lb]["decision_wall_s"] for p in all_path_records], dtype=float)
        per_path_slack = np.array([p["strategies"][lb]["budget_slack_max_yuan"] for p in all_path_records], dtype=float)
        days_all = np.concatenate([[float(x) for x in p["strategies"][lb]["daily_net_list"]] for p in all_path_records])
        k_tail = max(1, int(math.ceil(0.05 * days_all.size)))
        worst_days = np.sort(days_all)[:k_tail]
        result_strat[lb] = {
            "label_cn": STRATEGY_LABEL_CN.get(lb, lb),
            "n_paths": len(all_path_records),
            "days_per_path": days,
            "n_path_days_total": int(days_all.size),
            "mean_daily_net_yuan": float(np.mean(days_all)),
            "path_mean_std_across_paths_yuan": float(np.std(per_path_mean, ddof=1)) if per_path_mean.size > 1 else 0.0,
            "day_to_day_std_pooled_yuan": float(np.std(days_all, ddof=1)),
            "p05_daily_net_yuan": float(np.percentile(days_all, 5)),
            "p50_daily_net_yuan": float(np.percentile(days_all, 50)),
            "bottom5pct_mean_yuan": float(np.mean(worst_days)),
            "min_single_day_yuan": float(np.min(days_all)),
            "mean_path_worst_day_yuan": float(np.mean(per_path_min)),
            "mean_path_p05_day_yuan": float(np.mean(per_path_p05)),
            "mean_penalty_per_day_yuan": float(np.mean(per_path_pen)),
            "mean_max_drawdown_per_path_yuan": float(np.mean(per_path_dd)),
            "mean_decision_wall_s_per_path": float(np.mean(per_path_dec)),
            "budget_slack_max_yuan": float(np.max(per_path_slack)),
            "max_soc_violation_kwh": float(max(p["strategies"][lb]["max_soc_violation_kwh"] for p in all_path_records)),
            "max_daily_budget_violation_kwh": float(max(p["strategies"][lb]["max_daily_budget_violation_kwh"] for p in all_path_records)),
            "identity_residual_max_yuan": float(max(p["strategies"][lb]["identity_residual_max_yuan"] for p in all_path_records)),
            "share_loss_days_pct": float(np.mean(days_all < 0.0) * 100.0),
        }

    comparisons: dict[str, Any] = {}
    for ref_name in ("passive_da", "lp_mpc_ar1"):
        comparisons[f"vs_{ref_name}"] = {}
        for lb in labels:
            if lb == ref_name:
                continue
            a_mean = np.array([p["strategies"][lb]["mean_daily_net_yuan"] for p in all_path_records])
            b_mean = np.array([p["strategies"][ref_name]["mean_daily_net_yuan"] for p in all_path_records])
            d_mean = a_mean - b_mean
            a_tail = np.array([p["strategies"][lb]["p05_daily_net_yuan"] for p in all_path_records])
            b_tail = np.array([p["strategies"][ref_name]["p05_daily_net_yuan"] for p in all_path_records])
            d_tail = a_tail - b_tail
            lo_m, hi_m = _paired_bootstrap_ci(d_mean, b=n_boot)
            t_res = scipy_stats.ttest_rel(a_mean, b_mean)
            comparisons[f"vs_{ref_name}"][lb] = {
                "paired_mean_diff_yuan_per_day": float(np.mean(d_mean)),
                "paired_mean_diff_ci95_low": lo_m,
                "paired_mean_diff_ci95_high": hi_m,
                "paired_t_pvalue": float(t_res.pvalue) if math.isfinite(float(t_res.pvalue)) else 1.0,
                "win_rate_path_mean_pct": float(np.mean(d_mean > 0.0) * 100.0),
                "path_p05_diff_mean_yuan": float(np.mean(d_tail)),
                "path_p05_better_rate_pct": float(np.mean(d_tail > 0.0) * 100.0),
            }
    return {"strategies": result_strat, "paired_comparisons": comparisons}


def _atomic_write_json(path: Path, obj: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def build_cross_check_block(tp: dict[str, Any], ref_m: dict[str, Any]) -> dict[str, Any]:
    """纯派生交叉检验块：仅根据已实测分子与第 8 节冻结外推值计算，不修改任何实测耗时数字。"""
    ft = ref_m["throughput"]["full_scale_throughput"]
    n_tp = int(tp["n_paths"])
    n_ref_full = int(ref_m["throughput"]["full_scale_throughput"]["n_paths"])
    prev_extrap_s = float(ft["equiv_lp_ar1_serial_wall_s_extrapolated"])
    prev_extrap_headroom_s = float(ft["equiv_headroom_mpc_serial_hours_extrapolated"]) * 3600.0
    lp_s_meas = float(tp["serial_lp_exact_accumulation"]["lp_mpc_ar1"]["serial_decision_wall_s_exact_sum"])
    hr_s_meas = float(tp["serial_lp_exact_accumulation"]["headroom_ar1_mpc"]["serial_decision_wall_s_exact_sum"])
    lp_s_extrap_scaled = prev_extrap_s * (n_tp / n_ref_full)
    hr_s_extrap_scaled = prev_extrap_headroom_s * (n_tp / n_ref_full)
    return {
        "n_ref_full": n_ref_full,
        "prev_extrapolated_lp_wall_s_at_full": prev_extrap_s,
        "prev_extrapolated_headroom_wall_s_at_full": prev_extrap_headroom_s,
        "prev_extrapolated_headroom_source_field": "equiv_headroom_mpc_serial_hours_extrapolated * 3600",
        "scaled_extrap_lp_serial_wall_s_for_this_n": lp_s_extrap_scaled,
        "measured_exact_lp_serial_wall_s_for_this_n": lp_s_meas,
        "lp_measured_vs_extrap_deviation_pct": (lp_s_meas / lp_s_extrap_scaled - 1.0) * 100.0,
        "scaled_extrap_headroom_serial_wall_s_for_this_n": hr_s_extrap_scaled,
        "measured_exact_headroom_serial_wall_s_for_this_n": hr_s_meas,
        "headroom_measured_vs_extrap_deviation_pct": (hr_s_meas / max(1e-9, hr_s_extrap_scaled) - 1.0) * 100.0,
        "note_cn": "上两轮外推分子均按 N_sub=128 单路径均值线性外推至 N=20,000；本表仅将外推分子按 n_tp/20000 等比缩放做参照，实测分子为逐路径 decision_wall_s 精确累加真值（零外推）。",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PARB/SNAP 风控随机 MPC 压力研究与山东五段电价精算")
    parser.add_argument("--output", type=str, default=str(DEFAULT_OUT))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--smoke", action="store_true", help="小规模冒烟测试（非正式基准）")
    parser.add_argument("--skip-throughput", action="store_true", help="跳过 N=1024 吞吐部分（仅调试对照组时使用）")
    args = parser.parse_args(argv)

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    ckpt_path = out_path.with_name(out_path.stem + "_checkpoint.json")

    def log(msg: str) -> None:
        print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    t_start = time.perf_counter()
    cfg_main = get_preset("two_charge_two_discharge").to_config()

    if args.smoke:
        vol_tiers = (1.0, 8.0)
        n_paths, days, n_scen = 3, 5, 8
        horizon_h, reopt_h = 10.0, 2.0
        seed0 = 650000
        delta_grid = (0.0, 50.0)
        n_tp = 4
        days_tp = 3
        n_boot = 500
    else:
        vol_tiers = (1.0, 4.0, 8.0)
        n_paths, days, n_scen = 48, 28, 16
        horizon_h, reopt_h = 12.0, 2.0
        seed0 = 610000
        delta_grid = (0.0, 25.0, 50.0, 100.0, 200.0)
        n_tp = 1024
        days_tp = 14
        n_boot = 5000

    out: dict[str, Any] = {
        "benchmark_version": "0.6.0-parb-sd",
        "is_smoke_run": bool(args.smoke),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "command": "PYTHONPATH=src python scripts/run_robust_policy_study.py" + (" --smoke" if args.smoke else ""),
        "price_source_note": "批发现货部分为合成演示价格过程（演示数据），非真实历史出清电价；模型指标以实际运行为准。用户侧分时部分为政府公开政策参数精算。",
        "config": {
            "vol_tiers": list(vol_tiers), "n_paths_per_tier": n_paths, "days_per_path": days,
            "n_scenarios": n_scen, "horizon_hours": horizon_h, "reopt_hours": 2.0,
            "dev_penalty_yuan_per_kwh": 0.15, "cvar_alpha": 0.95, "custom_lambda": 0.3,
            "parb_delta_main": 0.0, "seed_start": seed0, "delta_grid": list(delta_grid),
            "storage_preset": "two_charge_two_discharge", "n_workers": int(args.workers),
        },
        "strategy_label_cn": STRATEGY_LABEL_CN,
        "runtime_info": {
            "python_version": platform.python_version(),
            "cpu_count_logical": os.cpu_count(),
            "platform": platform.platform(),
        },
        "stress_ladder": {},
    }

    plan = _strategy_runs_plan()
    labels = [x[0] for x in plan]
    workers = max(1, int(args.workers))

    # ---------- Part A：9 策略压力阶梯严格配对对照 ----------
    for vol in vol_tiers:
        log(f"Part A 启动：vol={vol}x，N={n_paths} 路径 × {days} 天 × {len(labels)} 策略（严格同种子配对）")
        t0 = time.perf_counter()
        tasks = [
            (i, float(vol), days, seed0 + i, plan, n_scen, horizon_h, reopt_h, 0.0)
            for i in range(n_paths)
        ]
        records: list[dict[str, Any]] = []
        if workers == 1:
            for k, rec in enumerate(tasks, start=1):
                records.append(_worker_one_price_path(rec))
                if k % 4 == 0 or k == n_paths:
                    log(f"  vol={vol}x 进度 {k}/{n_paths}（累计用时 {time.perf_counter()-t0:.1f}s）")
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                for k, rec in enumerate(pool.map(_worker_one_price_path, tasks), start=1):
                    records.append(rec)
                    if k % 4 == 0 or k == n_paths:
                        log(f"  vol={vol}x 进度 {k}/{n_paths}（累计用时 {time.perf_counter()-t0:.1f}s）")
        records.sort(key=lambda r: int(r["path_idx"]))
        summary_tier = _summarize_tier(records, labels, days, n_boot)
        summary_tier["wall_s_parallel_batch"] = float(time.perf_counter() - t0)
        # 仅保留精简汇总与种子列表（不存全部 32,256 日明细以控制 JSON 体积，保留路径级均值向量供复算）
        summary_tier["seed_list"] = [int(r["seed"]) for r in records]
        summary_tier["path_mean_net_matrix_label_by_path"] = {
            lb: [float(p["strategies"][lb]["mean_daily_net_yuan"]) for p in records] for lb in labels
        }
        summary_tier["path_worst_day_matrix_label_by_path"] = {
            lb: [float(p["strategies"][lb]["min_daily_net_yuan"]) for p in records] for lb in labels
        }
        out["stress_ladder"][f"{vol:g}x"] = summary_tier
        _atomic_write_json(ckpt_path, out)
        lp_m = summary_tier["strategies"]["lp_mpc_ar1"]["mean_daily_net_yuan"]
        ps = summary_tier["strategies"]["parb_snap"]
        log(f"  vol={vol}x 完成（墙钟 {summary_tier['wall_s_parallel_batch']:.1f}s）：LP均值={lp_m:.2f}，PARB-SNAP均值={ps['mean_daily_net_yuan']:.2f}，最差单日={ps['min_single_day_yuan']:.2f}")

    # ---------- Part A2：PARB 硬预算 δ 敏感性前沿（同前 min(24, n_paths) 种子严格配对） ----------
    delta_summary: dict[str, Any] = {}
    n_delta_paths = min(24, n_paths)
    for vol in (4.0, 8.0):
        if vol not in vol_tiers and not args.smoke:
            continue
        vol_key = f"{vol:g}x"
        delta_summary[vol_key] = {}
        for delta in delta_grid:
            # delta == 0 在 n_delta_paths == n_paths 时直接复用主研究前 N 条，但为保证严格同子集重跑轻量批次
            plan_delta = [("parb_snap", "parb_snap", 0.3)]
            tasks = [
                (i, float(vol), days, seed0 + i, plan_delta, n_scen, horizon_h, reopt_h, float(delta))
                for i in range(n_delta_paths)
            ]
            t0 = time.perf_counter()
            if workers == 1:
                recs = [_worker_one_price_path(t) for t in tasks]
            else:
                with ProcessPoolExecutor(max_workers=workers) as pool:
                    recs = list(pool.map(_worker_one_price_path, tasks))
            means = np.array([r["strategies"]["parb_snap"]["mean_daily_net_yuan"] for r in recs])
            p05s = np.array([r["strategies"]["parb_snap"]["p05_daily_net_yuan"] for r in recs])
            mins = np.array([r["strategies"]["parb_snap"]["min_daily_net_yuan"] for r in recs])
            pens = np.array([r["strategies"]["parb_snap"]["penalty_per_day_yuan"] for r in recs])
            slacks = np.array([r["strategies"]["parb_snap"]["budget_slack_max_yuan"] for r in recs])
            delta_summary[vol_key][f"{delta:g}"] = {
                "parb_budget_delta_yuan": float(delta),
                "n_paths": n_delta_paths,
                "mean_daily_net_yuan": float(np.mean(means)),
                "mean_path_p05_yuan": float(np.mean(p05s)),
                "mean_path_worst_day_yuan": float(np.mean(mins)),
                "min_single_day_yuan": float(np.min(mins)),
                "mean_penalty_per_day_yuan": float(np.mean(pens)),
                "budget_slack_max_yuan": float(np.max(slacks)),
                "wall_s": float(time.perf_counter() - t0),
            }
        log(f"Part A2 δ 前沿 {vol_key} 完成：" + ", ".join(f"δ={d}: 均值 {v['mean_daily_net_yuan']:.1f}" for d, v in delta_summary[vol_key].items()))
    out["parb_delta_frontier"] = delta_summary

    # ---------- Part C：非预见因果硬审计（篡改未来实时价，检验 cutoff 前动作 0 差异） ----------
    log("Part C：执行非预见因果硬审计（5 个新自定义策略）")
    data_na = generate_causal_price_process(days=4, dt_hours=1.0, seed=660001, volatility=6.0)
    cfg_na = CausalMarketConfig(dt_hours=1.0, horizon_hours=10.0, reopt_hours=2.0, n_scenarios=8, dev_penalty_yuan_per_kwh=0.15)
    rc_na = crm.RobustCVaRConfig(horizon_hours=10.0, reopt_hours=2.0, n_scenarios=8, risk_aversion_lambda=0.3)
    na_checks = {}
    for strat in ("cvar_gross_soft", "parb_gross_twostage", "parb_dev_twostage", "dev_snap_cvar", "parb_snap"):
        chk = crm.non_anticipation_perturbation_check(cfg_main, data_na, strategy=strat, cut_step=49, cfg=cfg_na, rcfg=rc_na, seed=909)
        na_checks[strat] = chk
    out["non_anticipation_audit"] = na_checks

    # ---------- Part D：山东 2026-10-01 起五段式分时电价全年精算（政策参数实测） ----------
    log("Part D：山东五段式分时电价四季精算与折旧门槛敏感性（双口径分别计算不混算）")
    spec_deg0 = sdt.UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0)
    sd_ratio = sdt.run_full_year_tou_study(spec_deg0, basis="official_example_ratio")
    sd_float = sdt.run_full_year_tou_study(spec_deg0, basis="float_component")
    out["shandong_tou_2026_10"] = {
        "official_example_ratio_basis": sd_ratio,
        "float_component_basis": sd_float,
        "disclaimer_cn": (
            "电价数值为政府公开政策参数与官方发布的到户电价实例（2025年4月），用于回归工商业用户侧峰谷套利本源测算；"
            "并非现货市场发电侧出清电价。按山东市场规则，直接参与市场交易主体按市场价格结算，电网代理购电用户执行分时电价机制。"
        ),
    }
    _atomic_write_json(ckpt_path, out)

    # ---------- Part B：独占 CPU 执行 N=1,024 零外推直接吞吐实测 ----------
    if not args.skip_throughput:
        log(f"Part B：开始独占 CPU 运行 N={n_tp} 路径精确累加串行决策墙钟与零外推吞吐实测（请稍候）")
        ref_m = json.loads((ROOT / "docs" / "massive_mc_benchmark.json").read_text(encoding="utf-8"))
        ref_c = json.loads((ROOT / "docs" / "causal_market_benchmark.json").read_text(encoding="utf-8"))
        s_ref = ref_c["summary"]
        vol_tiers_main = tuple(float(x) for x in ref_m["config_args"]["volatility_tiers"])
        tp = crm.run_exact_n1024_throughput_study(
            cfg_main,
            pwl_weights=ref_c["pwl_weights"],
            pwl_gain=float(s_ref["pwl_gain_calibrated"]),
            pwl_deadband_ratio=float(s_ref["pwl_deadband_calibrated"]),
            pwl_residual_mode=bool(s_ref["pwl_residual_mode"]),
            n_paths=n_tp, days=days_tp, seed_start=320000,
            volatility_tiers=vol_tiers_main, hr_reserve_ratio=0.10, n_workers=workers,
            lp_strategy_keys=("lp_mpc_ar1", "headroom_ar1_mpc"),
        )
        tp["cross_check_against_prev_extrapolation"] = build_cross_check_block(tp, ref_m)
        out["throughput_exact_n"] = tp
        log(f"Part B 完成：lp_mpc_ar1 N={n_tp} 精确累加串行决策墙钟={tp['serial_lp_exact_accumulation']['lp_mpc_ar1']['serial_decision_wall_s_exact_sum']:.2f}s，PWL 直接加速比={tp['direct_speedup_zero_extrapolation'].get('pwl_vs_lp_mpc_ar1', 0.0):.1f}x")

    out["total_wall_s"] = float(time.perf_counter() - t_start)
    out["generated_at_finished"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _atomic_write_json(out_path, out)
    if ckpt_path.exists() and not args.smoke:
        ckpt_path.unlink()
    log(f"全部研究完成！总墙钟 {out['total_wall_s']:.1f}s，结果已写入 {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
