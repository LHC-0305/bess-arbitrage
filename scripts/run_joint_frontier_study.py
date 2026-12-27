#!/usr/bin/env python3
"""运行联合风险预算寻优、独立样本外盲测与多价差倍率稳健性研究（支持断点续跑）。

阶段顺序（严禁颠倒，确保样本内选参冻结在前、样本外盲测在后）：
    1) --phase is        样本内种子 970000..970015（N=16）网格评估，结果逐个落盘 checkpoint
    2) --phase freeze    汇总样本内结果，按保费预算词典序冻结选参表（写持久冻结 JSON）
    3) --phase oos       样本外盲测全新种子 980000..980031（N=32）严格配对评估
    4) --phase spread    价差倍率 m∈{0.7,1.0,1.4} 稳健性实验（全新种子 990000..990023，N=24，12x）
    5) --phase demand    物理可达性感知的月度需量目标比例筛选（确定性演示模板）
    6) --phase assemble  非预见性终检并组装正式冻结文档 docs/joint_frontier_study.json

所有价格与负荷均为合成/演示数据；现货默认参数复现口径与 scripts/run_mfr_econ_oracle_study.py 完全一致。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CKPT_DIR = Path(os.environ.get("JOINT_CKPT_DIR", str(ROOT / ".cache" / "joint_ckpt")))
FROZEN_IS_PATH = Path(os.environ.get("JOINT_FROZEN_IS_PATH", str(ROOT / "docs" / "joint_is_frozen_selection.json")))
OUT_DOC = ROOT / "docs" / "joint_frontier_study.json"

IS_SEED_START, IS_N = 970000, 16
OOS_SEED_START, OOS_N = 980000, 32
SPREAD_SEED_START, SPREAD_N = 990000, 24
DAYS = 28
BUDGETS = (0.0, 10.0, 25.0)
SPREAD_MULTS = (0.7, 1.0, 1.4)


def _worker_spot(task: tuple[str, str, float, int, float]) -> dict[str, Any]:
    """单路径单策略评估：task = (tag, strat_key, vol, seed, spread_mult)。"""
    tag, skey, vol, seed, sm = task

    from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
    from bess_arbitrage.joint_frontier_opt import (
        apply_spread_multiplier,
        default_spot_candidate_grid,
        econ_cfg_from_key,
    )
    from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout
    from bess_arbitrage.snap_guard import run_snap_guard_rollout
    from bess_arbitrage.tariff import get_preset

    grid = default_spot_candidate_grid()
    kind = grid[skey]["kind"]
    cfg = get_preset("two_charge_two_discharge").to_config()
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=DAYS, dt_hours=1.0, seed=int(seed), volatility=float(vol))
    if float(sm) != 1.0:
        data = apply_spread_multiplier(data, float(sm))
    bseed = 888000 + int(seed)
    if kind == "safe":
        r = run_snap_guard_rollout(cfg, data, strategy="deliver_safe", cfg=cm, base_seed=bseed)
    elif kind == "mfr_v1":
        r = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(), cfg=cm, base_seed=bseed)
    else:
        ec = econ_cfg_from_key(skey, grid)
        r = run_mfr_guarded_rollout(cfg, data, mfr_v2_cfg=ec, cfg=cm, base_seed=bseed)
    s = r["summary"]
    sf_kwh = float(s["da_charge_shortfall_kwh"]) if "da_charge_shortfall_kwh" in s else float(np.sum(np.maximum(0.0, np.asarray(r["c_da"], dtype=float) - np.asarray(r["c_real"], dtype=float))))
    dn = [float(v) for v in np.asarray(r["daily_net_yuan"], dtype=float).tolist()]
    out = {
        "tag": tag,
        "strategy_key": skey,
        "volatility": float(vol),
        "seed": int(seed),
        "spread_mult": float(sm),
        "mean_daily_yuan": float(np.mean(dn)),
        "min_daily_yuan": float(np.min(dn)),
        "daily_net_list": dn,
        "da_charge_shortfall_kwh": sf_kwh,
        "intervened_hours": float(s.get("mfr_intervened_hours", 0.0)),
        "limit_charge_hours": float(s.get("mfr_limit_charge_hours", 0.0)),
        "pre_discharge_hours": float(s.get("mfr_pre_discharge_hours", 0.0)),
        "identity_res_abs_max": float(abs(s.get("settlement_identity_residual_yuan", 0.0))),
    }
    p = _ckpt_path(tag, skey, vol, seed, sm)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return out


def _ckpt_path(tag: str, skey: str, vol: float, seed: int, sm: float) -> Path:
    CKPT_DIR.mkdir(parents=True, exist_ok=True)
    return CKPT_DIR / f"{tag}__{skey}__v{vol:g}__s{int(seed)}__m{sm:g}.json"


def _list_done(tasks: list[tuple[str, str, float, int, float]]) -> list[tuple[str, str, float, int, float]]:
    return [t for t in tasks if _ckpt_path(*t).is_file()]


def _load_done_map(tasks: list[tuple[str, str, float, int, float]]) -> dict[tuple[str, str, float, int, float], dict[str, Any]]:
    out = {}
    for t in tasks:
        p = _ckpt_path(*t)
        if p.is_file():
            try:
                out[t] = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return out


def run_checkpoint_phase(tasks: list[tuple[str, str, float, int, float]], budget_s: float, workers: int = 2) -> dict[str, Any]:
    """运行未完成的 checkpoint 任务；达到时间预算后不再领新任务并等待在跑任务收尾落盘。"""
    t0 = time.time()
    done_map = _load_done_map(tasks)
    todo = [t for t in tasks if t not in done_map]
    submitted = 0
    completed_this_run = 0
    if todo:
        with ProcessPoolExecutor(max_workers=int(workers)) as ex:
            futs = set()
            idx = 0
            # 初始填满 worker 队列（多发少量以防首批慢任务卡死）
            while idx < len(todo) and submitted < workers * 4:
                futs.add(ex.submit(_worker_spot, todo[idx]))
                idx += 1
                submitted += 1
            while futs:
                    # 使用 wait 超时返回集合，便于按预算控时
                import concurrent.futures as cf

                done_f, futs = cf.wait(futs, timeout=5.0, return_when=cf.FIRST_COMPLETED)
                if not done_f and (time.time() - t0) > budget_s:
                    break
                for f in done_f:
                    f.result()
                    completed_this_run += 1
                # 预算内继续补交任务；接近预算上限则停止补交
                while idx < len(todo) and (time.time() - t0) < budget_s and len(futs) < workers * 4:
                    futs.add(ex.submit(_worker_spot, todo[idx]))
                    idx += 1
                    submitted += 1
                if (time.time() - t0) > budget_s:
                    # 等当前在跑任务自然完成（通常 <= 5 秒），不再补交
                    done_rest, _ = cf.wait(futs, timeout=60.0, return_when=cf.ALL_COMPLETED)
                    for f in done_rest:
                        try:
                            f.result()
                            completed_this_run += 1
                        except Exception:
                            pass
                    break
    all_done = _list_done(tasks)
    return {
        "total_tasks": len(tasks),
        "done_before_run": len(done_map),
        "completed_new": completed_this_run,
        "done_total_now": len(all_done),
        "remaining": len(tasks) - len(all_done),
        "wall_s": round(time.time() - t0, 2),
    }


def _is_tasks() -> list[tuple[str, str, float, int, float]]:
    from bess_arbitrage.joint_frontier_opt import default_spot_candidate_grid

    keys = list(default_spot_candidate_grid().keys())
    return [("is", k, vol, IS_SEED_START + i, 1.0) for vol in (8.0, 12.0) for k in keys for i in range(IS_N)]


def _oos_strategy_keys(frozen_is: dict[str, Any]) -> list[str]:
    keys = ["safe", "mfr_v1", "v2_l12_d2"]
    for vol in ("8.0", "12.0"):
        for b in ("10.0", "25.0"):
            sk = frozen_is["selected_by_budget"][vol][b]["selected_key"]
            if sk not in keys:
                keys.append(sk)
    return keys


def _oos_tasks(frozen_is: dict[str, Any]) -> list[tuple[str, str, float, int, float]]:
    keys = _oos_strategy_keys(frozen_is)
    return [("oos", k, vol, OOS_SEED_START + i, 1.0) for vol in (8.0, 12.0) for k in keys for i in range(OOS_N)]


def _spread_strategy_keys() -> list[str]:
    return ["safe", "mfr_v1", "v2_l12_d2", "v2_l12_d0"]


def _spread_tasks() -> list[tuple[str, str, float, int, float]]:
    return [("spread", k, 12.0, SPREAD_SEED_START + i, m) for m in SPREAD_MULTS for k in _spread_strategy_keys() for i in range(SPREAD_N)]


def freeze_is_selection() -> dict[str, Any]:
    from bess_arbitrage.joint_frontier_opt import (
        default_spot_candidate_grid,
        select_config_under_premium_budget,
        summarize_spot_strategy_runs,
    )

    tasks = _is_tasks()
    done_map = _load_done_map(tasks)
    if len(done_map) != len(tasks):
        raise SystemExit(f"样本内任务未全部完成：{len(done_map)}/{len(tasks)}")
    grid = default_spot_candidate_grid()
    by_vol: dict[str, Any] = {}
    sel_by_budget: dict[str, Any] = {}
    from bess_arbitrage.joint_frontier_opt import compute_pareto_frontier

    pf_by_vol: dict[str, list[str]] = {}
    for vol in (8.0, 12.0):
        vkey = f"{float(vol)}"
        vrows = []
        for k in grid:
            rows = [done_map[("is", k, vol, IS_SEED_START + i, 1.0)] for i in range(IS_N)]
            s = summarize_spot_strategy_runs(rows)
            vrows.append({
                "key": k,
                "label": grid[k]["label"],
                "mean_daily_yuan": s["cross_path_mean_daily_yuan"],
                "mean_charge_shortfall_kwh": s["mean_da_charge_shortfall_kwh"],
                "mean_min_day_yuan": s["mean_of_path_min_daily_yuan"],
                "mean_of_pooled_b5_yuan": s["pooled_b5_mean_yuan"],
            })
        by_vol[vkey] = vrows
        pf_by_vol[vkey] = compute_pareto_frontier(vrows)
        sel_by_budget[vkey] = {}
        for b in BUDGETS:
            sel_by_budget[vkey][f"{float(b)}"] = select_config_under_premium_budget(vrows, baseline_key="safe", budget_yuan_per_day=b, shortfall_tol_kwh=1.0)
    frozen = {
        "stage": "in_sample_selection_frozen",
        "is_smoke_run": False,
        "is_seed_start": IS_SEED_START,
        "is_seed_end": IS_SEED_START + IS_N - 1,
        "is_n_paths": IS_N,
        "days_per_path": DAYS,
        "budgets_yuan_per_day": list(BUDGETS),
        "selection_rule": "相对 safe 日均收益预算约束下，词典序先最小化欠交割（1.0 kWh 容差并列），再最大化路径平均最差日收益，最后按 key 字典序兜底。",
        "frozen_at_unix": time.time(),
        "is_summary_table_by_vol": by_vol,
        "pareto_frontier_by_vol": pf_by_vol,
        "selected_by_budget": sel_by_budget,
    }
    FROZEN_IS_PATH.parent.mkdir(parents=True, exist_ok=True)
    FROZEN_IS_PATH.write_text(json.dumps(frozen, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"frozen": str(FROZEN_IS_PATH), "selected": {v: {b: d["selected_key"] for b, d in sel_by_budget[v].items()} for v in sel_by_budget}}, ensure_ascii=False))
    return frozen


def run_demand_part(cfg_sim: Any) -> dict[str, Any]:
    from bess_arbitrage.demand_shield import (
        DemandShieldConfig,
        build_demo_load_and_price,
        run_demand_shield_study,
    )
    from bess_arbitrage.joint_frontier_opt import (
        evaluate_demand_ratio_reachability,
        select_demand_ratio_by_policy,
    )

    prev = json.loads((ROOT / "docs" / "mfr_econ_oracle_study.json").read_text(encoding="utf-8"))["demand_oracle"]["by_preset"]
    ratios = [0.80, 0.85, 0.88, 0.90, 0.92, 0.95, 1.0]
    out: dict[str, Any] = {"demand_price_yuan_per_kw_month": 42.0, "discount_526_enabled": False, "ratios_grid": ratios, "by_preset": {}}
    for pk in ("continuous_24h", "daytime_factory", "commercial_evening"):
        load, price, _ = build_demo_load_and_price(days=30, load_preset_key=pk)
        rows_detail = []
        no_bess_bill = None
        no_bess_sliding_peak = None
        for r in ratios:
            sh_cfg = DemandShieldConfig(target_cap_ratio=float(r), demand_price_yuan_per_kw_month=42.0)
            res = run_demand_shield_study(load, price, dt_hours=1.0, config=cfg_sim, shield_cfg=sh_cfg)
            srows = {sr["mode"]: sr for sr in res["summary_rows"]}
            if no_bess_bill is None:
                no_bess_bill = float(srows["no_bess"]["total_bill_yuan"])
                no_bess_sliding_peak = float(srows["no_bess"]["peak_max_demand_kw"])
            row = srows["bess_lock_aware_demand"]
            saving = no_bess_bill - float(row["total_bill_yuan"])
            rows_detail.append({
                "ratio": float(r),
                "target_cap_kw": float(row["target_cap_kw"]),
                "lock_aware_peak_kw": float(row["peak_max_demand_kw"]),
                "lock_aware_savings_yuan": saving,
                "bill_identity_residual_yuan": float(row["bill_identity_residual_yuan"]),
                "peak_reduced_below_no_bess": bool(float(row["peak_max_demand_kw"]) < float(no_bess_sliding_peak) - 1e-6),
            })
        pk_info = prev[pk]
        reach = evaluate_demand_ratio_reachability(ratios, peak_no_bess_kw=float(no_bess_sliding_peak), phys_min_peak_kw=float(pk_info["physical_min_peak_kw"]))
        reachable_set = {d["ratio"] for d in rows_detail if d["ratio"] in set(reach["reachable_ratios"])}
        r_pool = [d for d in rows_detail if d["ratio"] in reachable_set]
        # 可达集内月节省最高者（节省差 < 1e-6 并列时取目标比例更低即削峰更深者）
        best_r = min(r_pool, key=lambda d: (-d["lock_aware_savings_yuan"], d["ratio"])) if r_pool else None
        default_row = next(d for d in rows_detail if abs(d["ratio"] - 0.92) < 1e-9)
        out["by_preset"][pk] = {
            "reachability": reach,
            "ratio_simulation_details": rows_detail,
            "best_reachable_ratio": best_r["ratio"] if best_r else None,
            "best_reachable_savings_yuan": best_r["lock_aware_savings_yuan"] if best_r else None,
            "default_092_savings_yuan": default_row["lock_aware_savings_yuan"],
            "default_092_target_cap_kw": default_row["target_cap_kw"],
            "savings_advantage_vs_default_yuan": (best_r["lock_aware_savings_yuan"] - default_row["lock_aware_savings_yuan"]) if best_r else 0.0,
            "policy_max_savings_reachable": select_demand_ratio_by_policy(rows_detail, reachable_ratios=reach["reachable_ratios"], policy_mode="max_savings_reachable"),
            "policy_verified_peak_reduction": select_demand_ratio_by_policy(rows_detail, reachable_ratios=reach["reachable_ratios"], policy_mode="verified_peak_reduction"),
        }
    return out


def assemble_final_doc() -> dict[str, Any]:
    from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
    from bess_arbitrage.joint_frontier_opt import paired_bootstrap_ci, summarize_spot_strategy_runs
    from bess_arbitrage.mfr_governor import run_mfr_guarded_rollout
    from bess_arbitrage.tariff import get_preset

    frozen_is = json.loads(FROZEN_IS_PATH.read_text(encoding="utf-8"))
    oos_tasks = _oos_tasks(frozen_is)
    spread_tasks = _spread_tasks()
    is_tasks = _is_tasks()
    for name, tasks in (("is", is_tasks), ("oos", oos_tasks), ("spread", spread_tasks)):
        dm = _load_done_map(tasks)
        if len(dm) != len(tasks):
            raise SystemExit(f"{name} 任务未全部完成，当前 {len(dm)}/{len(tasks)}")

    grid_note = "合成现货价格过程（非真实交易中心结算数据，演示数据）"
    # OOS 汇总
    oos_done = _load_done_map(oos_tasks)
    oos_keys = _oos_strategy_keys(frozen_is)
    oos_out: dict[str, Any] = {
        "seed_start": OOS_SEED_START, "seed_end": OOS_SEED_START + OOS_N - 1, "n_paths": OOS_N, "days_per_path": DAYS,
        "evaluated_strategy_keys": oos_keys, "data_note_cn": grid_note, "by_vol": {},
    }
    for vol in (8.0, 12.0):
        vk = f"{vol}"
        by_s = {}
        daily_matrix = {}
        for k in oos_keys:
            rows = [oos_done[("oos", k, vol, OOS_SEED_START + i, 1.0)] for i in range(OOS_N)]
            s = summarize_spot_strategy_runs(rows)
            s["strategy_label"] = frozen_is["is_summary_table_by_vol"][vk][[x["key"] for x in frozen_is["is_summary_table_by_vol"][vk]].index(k)]["label"]
            by_s[k] = s
            daily_matrix[k] = np.mean([r["daily_net_list"] for r in rows], axis=0)
        default_s = by_s["v2_l12_d2"]
        for k in oos_keys:
            s = by_s[k]
            s["shortfall_reduction_vs_safe_pct"] = (1.0 - s["mean_da_charge_shortfall_kwh"] / by_s["safe"]["mean_da_charge_shortfall_kwh"]) * 100.0
            # 跨路径日均收益配对差（该策略 - 默认 v2）：按同 seed 逐路径日均差做 bootstrap
            if k != "v2_l12_d2":
                diffs = []
                for i in range(OOS_N):
                    a = oos_done[("oos", k, vol, OOS_SEED_START + i, 1.0)]["mean_daily_yuan"]
                    b = oos_done[("oos", "v2_l12_d2", vol, OOS_SEED_START + i, 1.0)]["mean_daily_yuan"]
                    diffs.append(a - b)
                ci = paired_bootstrap_ci(diffs)
                s["paired_daily_diff_vs_default_v2_yuan"] = float(np.mean(diffs))
                s["paired_daily_diff_vs_default_v2_ci95"] = ci
                sfs = [oos_done[("oos", k, vol, OOS_SEED_START + i, 1.0)]["da_charge_shortfall_kwh"] - oos_done[("oos", "v2_l12_d2", vol, OOS_SEED_START + i, 1.0)]["da_charge_shortfall_kwh"] for i in range(OOS_N)]
                s["paired_shortfall_diff_vs_default_v2_kwh"] = float(np.mean(sfs))
        # 标出各预算档冻结选中策略
        budget_sel_keys = {b: frozen_is["selected_by_budget"][vk][b]["selected_key"] for b in ("0.0", "10.0", "25.0")}
        oos_out["by_vol"][vk] = {"strategies": by_s, "budget_selected_keys_from_is": budget_sel_keys, "safe_default_v2_daily_mean_diff_note": default_s["cross_path_mean_daily_yuan"] - by_s["safe"]["cross_path_mean_daily_yuan"]}

    # 价差倍率稳健性
    sp_done = _load_done_map(spread_tasks)
    sp_out: dict[str, Any] = {"seed_start": SPREAD_SEED_START, "seed_end": SPREAD_SEED_START + SPREAD_N - 1, "n_paths": SPREAD_N, "days_per_path": DAYS, "volatility": 12.0, "spread_multipliers": list(SPREAD_MULTS), "strategies": _spread_strategy_keys(), "data_note_cn": "价差倍率围绕各自均值锚定拉伸（演示数据变换），非负截断关闭、负电价保留", "by_multiplier": {}}
    for m in SPREAD_MULTS:
        mk = f"{m}"
        ms = {}
        for k in _spread_strategy_keys():
            rows = [sp_done[("spread", k, 12.0, SPREAD_SEED_START + i, m)] for i in range(SPREAD_N)]
            s = summarize_spot_strategy_runs(rows)
            s["shortfall_reduction_vs_safe_pct"] = (1.0 - s["mean_da_charge_shortfall_kwh"] / (ms["safe"]["mean_da_charge_shortfall_kwh"] if "safe" in ms else summarize_spot_strategy_runs([sp_done[("spread", "safe", 12.0, SPREAD_SEED_START + i, m)] for i in range(SPREAD_N)])["mean_da_charge_shortfall_kwh"])) * 100.0 if k != "safe" else 0.0
            ms[k] = s
        # 修正 safe 占位顺序问题：先算 safe
        safe_sf = summarize_spot_strategy_runs([sp_done[("spread", "safe", 12.0, SPREAD_SEED_START + i, m)] for i in range(SPREAD_N)])["mean_da_charge_shortfall_kwh"]
        for k in ms:
            ms[k]["shortfall_reduction_vs_safe_pct"] = (1.0 - ms[k]["mean_da_charge_shortfall_kwh"] / safe_sf) * 100.0
        sp_out["by_multiplier"][mk] = {"strategies": ms, "safe_daily_mean_yuan": ms["safe"]["cross_path_mean_daily_yuan"], "v2_default_daily_premium_vs_safe_yuan": ms["safe"]["cross_path_mean_daily_yuan"] - ms["v2_l12_d2"]["cross_path_mean_daily_yuan"]}

    # 非预见性终检（篡改 cut_step 之后的实时价，验证 v2_l12_d0 与冻结 B10 选中策略在切点前动作严格不变）
    cfg_sim = get_preset("two_charge_two_discharge").to_config()
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=14, dt_hours=1.0, seed=980000, volatility=12.0)
    prt_mod = data.p_rt.copy()
    cut = 240
    prt_mod[cut + 1:] += 5.0
    from dataclasses import replace
    data_mod = replace(data, p_rt=prt_mod)
    from bess_arbitrage.joint_frontier_opt import econ_cfg_from_key
    na_checks = {}
    for k in sorted({"v2_l12_d0", frozen_is["selected_by_budget"]["12.0"]["10.0"]["selected_key"]}):
        if not k.startswith("v2_"):
            continue
        ec = econ_cfg_from_key(k)
        ra = run_mfr_guarded_rollout(cfg_sim, data, mfr_v2_cfg=ec, cfg=cm, base_seed=888000 + 980000)
        rb = run_mfr_guarded_rollout(cfg_sim, data_mod, mfr_v2_cfg=ec, cfg=cm, base_seed=888000 + 980000)
        diff = max(float(np.max(np.abs(ra["c_real"][:cut + 1] - rb["c_real"][:cut + 1]))), float(np.max(np.abs(ra["d_real"][:cut + 1] - rb["d_real"][:cut + 1]))))
        na_checks[k] = {"max_abs_diff_kwh_before_cut": diff, "cut_step": cut}
    doc = {
        "study_name": "joint_frontier_opt_and_spread_robustness",
        "version": "0.6.0",
        "is_smoke_run": False,
        "generated_at_unix": time.time(),
        "data_nature_cn": "全部现货为固定种子合成过程、负荷为模板演示数据（非历史实录或特定企业实测）；需量单价 42 元/(kW·月) 为演示参数。模型指标以实际运行为准。",
        "in_sample_selection_frozen": frozen_is,
        "out_of_sample_blind": oos_out,
        "spread_robustness": sp_out,
        "demand_reachability_selection": run_demand_part(cfg_sim),
        "non_anticipation_audit": {"checks": na_checks, "all_exact_zero": all(v["max_abs_diff_kwh_before_cut"] == 0.0 for v in na_checks.values())},
    }
    OUT_DOC.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 正式冻结文档已写入 {OUT_DOC}，is_smoke_run={doc['is_smoke_run']}")
    return doc


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase", required=True, choices=["is", "freeze", "oos", "spread", "assemble"])
    ap.add_argument("--budget-s", type=float, default=145.0)
    args = ap.parse_args()
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    os.environ.setdefault("MKL_NUM_THREADS", "1")
    if args.phase == "freeze":
        freeze_is_selection()
        return 0
    if args.phase == "assemble":
        assemble_final_doc()
        return 0
    if args.phase == "is":
        tasks = _is_tasks()
    elif args.phase == "oos":
        if not FROZEN_IS_PATH.is_file():
            raise SystemExit("请先运行 --phase freeze 冻结样本内选参结果")
        frozen_is = json.loads(FROZEN_IS_PATH.read_text(encoding="utf-8"))
        tasks = _oos_tasks(frozen_is)
    else:
        tasks = _spread_tasks()
    st = run_checkpoint_phase(tasks, budget_s=float(args.budget_s))
    print(json.dumps({"phase": args.phase, **st}, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
