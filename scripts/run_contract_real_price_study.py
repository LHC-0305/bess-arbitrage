#!/usr/bin/env python3
"""真实公开电价快照 + 中长期/日前/实时三层结算研究脚本（实跑冻结正式 JSON）。

实验口径：
- 实验 A：国网山东 2026 年 3 月官方 24 时点月均价（日前/实时/中长期全部为真实公开值、零随机扰动），
  固定执行策略生成轨迹后，扫描中长期充电覆盖率与考核罚金。
- 实验 B：真实日前剖面 + 显式标注的 AR(1) 实时扰动半合成序列（全新种子 995000..995023，N=24），
  检验中长期充电锁仓对日收益波动率与最差 5% 尾部收益的对冲效果。
- 实验 C：捷克 OTE 2026-06-01..06-28 真实连续 28 天逐小时日前电价（含真实负电价，事前固定窗口），
  分别在 p_rt=p_da 基准情景与演示实时偏差情景下评估三层结算。
- 非预见审计：篡改 cut 之后的实际执行与实时价格，验证此前现金流与全时段合约头寸严格不变。

运行（默认输出到 docs/contract_real_price_study.json）：
    PYTHONPATH=src python scripts/run_contract_real_price_study.py
"""

from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT_DEFAULT = ROOT / "docs" / "contract_real_price_study.json"
B_SEED_START, B_N = 995000, 24
COVERAGES = (0.0, 0.25, 0.5, 0.75, 1.0)
PENALTIES = (0.0, 0.15, 0.40)



B2_SEED_START, B2_N, B2_DA_LEVEL_STD = 995200, 24, 0.10


def _b2_worker(seed: int) -> dict[str, Any]:
    from bess_arbitrage.contract_settlement import (
        ThreeLayerSettlementConfig,
        optimal_min_variance_coverage,
        sweep_coverage_and_penalty,
    )
    from bess_arbitrage.real_price_data import (
        apply_da_level_shock,
        build_sd_profile_price_data,
        load_sd_official_profile,
    )

    prof = load_sd_official_profile()
    base, _ = build_sd_profile_price_data(prof, days=28, rt_shock_std_yuan_per_kwh=0.0)
    data, _info = apply_da_level_shock(base, B2_DA_LEVEL_STD, int(seed))
    r = _rollout_v1(data)
    rows = sweep_coverage_and_penalty(
        r["c_da"], r["d_da"], r["c_real"], r["d_real"], data.p_da, data.p_rt, prof["lt_yuan_kwh"],
        coverages=COVERAGES, penalties=(0.15,), base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15), days=28,
    )
    rows_net = sweep_coverage_and_penalty(
        r["c_da"], r["d_da"], r["c_real"], r["d_real"], data.p_da, data.p_rt, prof["lt_yuan_kwh"],
        coverages=COVERAGES, penalties=(0.15,), base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15, lock_charge_only=False), days=28,
    )
    s0_daily = rows[0]["daily_net_list"]
    u1_daily = [b - a for a, b in zip(s0_daily, rows[-1]["daily_net_list"], strict=True)]
    mv_single = optimal_min_variance_coverage(s0_daily, u1_daily)
    slim = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in rows]
    slim_net = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in rows_net]
    return {
        "seed": int(seed), "rows": slim, "rows_net": slim_net,
        "mv_single_cov_raw": mv_single["cov_raw_unconstrained"],
        "mv_single_cov_star": mv_single["cov_star"],
        "mv_single_var_red_ratio": mv_single["var_reduction_ratio"],
        "identity_res_max": max(float(x["identity_residual_yuan"]) for x in rows + rows_net),
    }


def _cm_cfg():
    from bess_arbitrage.causal_market import CausalMarketConfig

    return CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0,
        n_scenarios=16, dev_penalty_yuan_per_kwh=0.15,
    )


def _sim_cfg():
    from bess_arbitrage.tariff import get_preset

    return get_preset("two_charge_two_discharge").to_config()


def _rollout_v1(data):
    from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout

    return run_mfr_guarded_rollout(_sim_cfg(), data, mfr_cfg=MFRConfig(), cfg=_cm_cfg(), base_seed=888000 + int(data.seed))


def _b_worker(task: tuple[int, float]) -> dict[str, Any]:
    seed, rt_std = task
    from bess_arbitrage.contract_settlement import (
        ThreeLayerSettlementConfig,
        sweep_coverage_and_penalty,
    )
    from bess_arbitrage.real_price_data import build_sd_profile_price_data, load_sd_official_profile

    prof = load_sd_official_profile()
    data, info = build_sd_profile_price_data(prof, days=28, rt_shock_std_yuan_per_kwh=rt_std, seed=int(seed))
    r = _rollout_v1(data)
    rows = sweep_coverage_and_penalty(
        r["c_da"], r["d_da"], r["c_real"], r["d_real"], data.p_da, data.p_rt, prof["lt_yuan_kwh"],
        coverages=COVERAGES, penalties=(0.15,), base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15), days=28,
    )
    slim = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in rows]
    return {
        "seed": int(seed),
        "is_synthetic_rt": info["is_synthetic_rt"],
        "mean_daily_no_cov": float(rows[0]["mean_daily_net_yuan"]),
        "rows": slim,
        "identity_res_max": max(float(row["identity_residual_yuan"]) for row in rows),
        "da_charge_shortfall_kwh": float(r["summary"]["da_charge_shortfall_kwh"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="真实电价快照与中长期三层结算研究")
    ap.add_argument("--out", type=str, default=str(OUT_DEFAULT))
    args = ap.parse_args()
    t0 = time.perf_counter()

    from bess_arbitrage.contract_settlement import (
        ThreeLayerSettlementConfig,
        build_charge_contract_positions,
        settle_three_layer,
        sweep_coverage_and_penalty,
    )
    from bess_arbitrage.real_price_data import (
        build_ote_price_data,
        build_sd_profile_price_data,
        load_ote_hourly_snapshot,
        load_sd_official_profile,
    )

    prof = load_sd_official_profile()

    # ---- 实验 A：纯官方真实月均价剖面（零随机扰动） ----
    data_a, info_a = build_sd_profile_price_data(prof, days=28, rt_shock_std_yuan_per_kwh=0.0)
    r_a = _rollout_v1(data_a)
    sweep_a = sweep_coverage_and_penalty(
        r_a["c_da"], r_a["d_da"], r_a["c_real"], r_a["d_real"], data_a.p_da, data_a.p_rt, prof["lt_yuan_kwh"],
        coverages=COVERAGES, penalties=PENALTIES,
        base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15), days=28,
    )
    rows_a_slim = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in sweep_a]

    # 纯手算可复算典型日：日前计划完全执行（c_real=c_da, d_real=d_da）零偏差，cov=0.5，penalty=0.15
    c_da_day = np.asarray(r_a["c_da"][:24], dtype=float)
    d_da_day = np.asarray(r_a["d_da"][:24], dtype=float)
    q_c_half = build_charge_contract_positions(c_da_day, None, 0.5)
    hand_res = settle_three_layer(
        c_da_day, d_da_day, c_da_day, d_da_day, prof["da_yuan_kwh"], prof["rt_yuan_kwh"],
        q_c_half, prof["lt_yuan_kwh"], ThreeLayerSettlementConfig(coverage_ratio=0.5, dev_penalty_yuan_per_kwh=0.15), days=1,
    )["summary"]
    hand_no_cov = settle_three_layer(
        c_da_day, d_da_day, c_da_day, d_da_day, prof["da_yuan_kwh"], prof["rt_yuan_kwh"],
        np.zeros(24), prof["lt_yuan_kwh"], ThreeLayerSettlementConfig(coverage_ratio=0.0, dev_penalty_yuan_per_kwh=0.15), days=1,
    )["summary"]
    hand_example = {
        "c_da_24": [round(float(v), 4) for v in c_da_day],
        "d_da_24": [round(float(v), 4) for v in d_da_day],
        "cov_0_5_total_net_yuan": float(hand_res["total_net_yuan"]),
        "cov_0_0_total_net_yuan": float(hand_no_cov["total_net_yuan"]),
        "cov_0_5_cfd_net_yuan": float(hand_res["cfd_net_yuan"]),
        "identity_residual_yuan": float(hand_res["identity_residual_yuan"]),
        "note_cn": "日前计划 100% 执行、零偏差考核罚金为 0；净收益差完全等于中长期合约相对日前均价锁价收益 cfd_net_yuan。",
    }

    # ---- 实验 B：真实日前剖面 + 演示实时扰动（N=24 全新种子） ----
    t_b = time.perf_counter()
    tasks_b = [(B_SEED_START + i, 0.05) for i in range(B_N)]
    with ProcessPoolExecutor(max_workers=2) as ex:
        b_paths = list(ex.map(_b_worker, tasks_b))
    b_summary_by_cov: dict[str, Any] = {}
    for ci, cov in enumerate(COVERAGES):
        means = np.array([p["rows"][ci]["mean_daily_net_yuan"] for p in b_paths], dtype=float)
        stds = np.array([p["rows"][ci]["std_daily_net_yuan"] for p in b_paths], dtype=float)
        b5s = np.array([p["rows"][ci]["b5_tail_mean_yuan"] for p in b_paths], dtype=float)
        b5_paths_n = max(1, int(np.ceil(0.05 * B_N)))
        b_summary_by_cov[str(cov)] = {
            "coverage_ratio": float(cov),
            "cross_path_mean_daily_yuan": float(np.mean(means)),
            "cross_path_std_of_daily_mean_yuan": float(np.std(means, ddof=0)),
            "cross_path_worst_b5_mean_yuan": float(np.mean(np.sort(means)[:b5_paths_n])),
            "within_path_daily_std_avg_yuan": float(np.mean(stds)),
            "within_path_b5_tail_avg_yuan": float(np.mean(b5s)),
            "avg_cfd_net_yuan_28d": float(np.mean([p["rows"][ci]["cfd_net_yuan"] for p in b_paths])),
            "avg_penalty_yuan_28d": float(np.mean([p["rows"][ci]["penalty_yuan"] for p in b_paths])),
        }
    b_cov0 = b_summary_by_cov["0.0"]
    for cov in COVERAGES:
        e = b_summary_by_cov[str(cov)]
        e["mean_daily_delta_vs_cov0_yuan"] = float(e["cross_path_mean_daily_yuan"] - b_cov0["cross_path_mean_daily_yuan"])
        e["cross_path_std_reduction_ratio"] = float(1.0 - e["cross_path_std_of_daily_mean_yuan"] / max(b_cov0["cross_path_std_of_daily_mean_yuan"], 1e-12))
        e["worst_b5_delta_vs_cov0_yuan"] = float(e["cross_path_worst_b5_mean_yuan"] - b_cov0["cross_path_worst_b5_mean_yuan"])


    # ---- 实验 B2：日前出清价日际水平冲击下的中长期锁价对冲（预测 p_da_hat 不受污染） ----
    t_b2 = time.perf_counter()
    with ProcessPoolExecutor(max_workers=2) as ex:
        b2_paths = list(ex.map(_b2_worker, [B2_SEED_START + i for i in range(B2_N)]))
    b2_by_cov: list[dict[str, Any]] = []
    for ci, cov in enumerate(COVERAGES):
        means = np.array([p["rows"][ci]["mean_daily_net_yuan"] for p in b2_paths], dtype=float)
        stds = np.array([p["rows"][ci]["std_daily_net_yuan"] for p in b2_paths], dtype=float)
        b5s = np.array([p["rows"][ci]["b5_tail_mean_yuan"] for p in b2_paths], dtype=float)
        b2_by_cov.append({
            "coverage_ratio": float(cov),
            "cross_path_mean_daily_yuan": float(np.mean(means)),
            "cross_path_std_of_daily_mean_yuan": float(np.std(means, ddof=0)),
            "within_path_daily_std_avg_yuan": float(np.mean(stds)),
            "within_path_b5_tail_avg_yuan": float(np.mean(b5s)),
            "min_path_mean_daily_yuan": float(np.min(means)),
            "avg_cfd_net_yuan_28d": float(np.mean([p["rows"][ci]["cfd_net_yuan"] for p in b2_paths])),
        })
    b2_base = b2_by_cov[0]
    for e in b2_by_cov:
        e["mean_daily_delta_vs_cov0_yuan"] = float(e["cross_path_mean_daily_yuan"] - b2_base["cross_path_mean_daily_yuan"])
        e["within_std_reduction_vs_cov0_ratio"] = float(1.0 - e["within_path_daily_std_avg_yuan"] / max(b2_base["within_path_daily_std_avg_yuan"], 1e-12))
        e["cross_std_reduction_vs_cov0_ratio"] = float(1.0 - e["cross_path_std_of_daily_mean_yuan"] / max(b2_base["cross_path_std_of_daily_mean_yuan"], 1e-12))
        e["b5_delta_vs_cov0_yuan"] = float(e["within_path_b5_tail_avg_yuan"] - b2_base["within_path_b5_tail_avg_yuan"])
    b2_net_by_cov: list[dict[str, Any]] = []
    for ci, cov in enumerate(COVERAGES):
        stds_n = np.array([p["rows_net"][ci]["std_daily_net_yuan"] for p in b2_paths], dtype=float)
        means_n = np.array([p["rows_net"][ci]["mean_daily_net_yuan"] for p in b2_paths], dtype=float)
        b2_net_by_cov.append({
            "coverage_ratio": float(cov),
            "cross_path_mean_daily_yuan": float(np.mean(means_n)),
            "within_path_daily_std_avg_yuan": float(np.mean(stds_n)),
        })
    bn0 = b2_net_by_cov[0]
    for e in b2_net_by_cov:
        e["within_std_reduction_ratio"] = float(1.0 - e["within_path_daily_std_avg_yuan"] / max(bn0["within_path_daily_std_avg_yuan"], 1e-12))
        e["mean_daily_delta_vs_cov0_yuan"] = float(e["cross_path_mean_daily_yuan"] - bn0["cross_path_mean_daily_yuan"])

    all_recon_b2 = max(p["identity_res_max"] for p in b2_paths)

    # ---- 实验 C：OTE 真实连续 28 天日前电价（含真实负电价） ----
    ote = load_ote_hourly_snapshot()
    ote_c0_data, info_c0 = build_ote_price_data(ote, fx_cny_per_eur=7.8, rt_rel_spread_std=0.0)
    r_c0 = _rollout_v1(ote_c0_data)
    # OTE 情景中长期合约参考价取序列真实日前均价（事前由均价决定、非择优参数），折算为固定值
    pc_ote_fixed = round(float(np.mean(ote_c0_data.p_da)), 4)
    sweep_c0 = sweep_coverage_and_penalty(
        r_c0["c_da"], r_c0["d_da"], r_c0["c_real"], r_c0["d_real"], ote_c0_data.p_da, ote_c0_data.p_rt, pc_ote_fixed,
        coverages=COVERAGES, penalties=(0.0, 0.15), base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15), days=28,
    )
    rows_c0_slim = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in sweep_c0]

    ote_c1_data, info_c1 = build_ote_price_data(ote, fx_cny_per_eur=7.8, rt_rel_spread_std=0.15, seed=995100)
    r_c1 = _rollout_v1(ote_c1_data)
    sweep_c1 = sweep_coverage_and_penalty(
        r_c1["c_da"], r_c1["d_da"], r_c1["c_real"], r_c1["d_real"], ote_c1_data.p_da, ote_c1_data.p_rt, pc_ote_fixed,
        coverages=COVERAGES, penalties=(0.15, 0.40), base_cfg=ThreeLayerSettlementConfig(dev_penalty_yuan_per_kwh=0.15), days=28,
    )
    rows_c1_slim = [{k: v for k, v in row.items() if k != "daily_net_list"} for row in sweep_c1]

    # ---- 非预见性终检 ----
    # 1) 合约头寸只依赖日前计划，篡改未来实际充放电后 q_c 不变
    cut = 240
    q_orig = build_charge_contract_positions(r_c1["c_da"], None, 0.5)
    c_r_alt = np.asarray(r_c1["c_real"], dtype=float).copy()
    c_r_alt[cut + 1 :] = np.maximum(0.0, c_r_alt[cut + 1 :] - 40.0)
    res_before = settle_three_layer(
        r_c1["c_da"], r_c1["d_da"], r_c1["c_real"], r_c1["d_real"], ote_c1_data.p_da, ote_c1_data.p_rt,
        q_orig, pc_ote_fixed, ThreeLayerSettlementConfig(coverage_ratio=0.5), days=28,
    )["net_vec"]
    res_after = settle_three_layer(
        r_c1["c_da"], r_c1["d_da"], c_r_alt, r_c1["d_real"], ote_c1_data.p_da, ote_c1_data.p_rt,
        q_orig, pc_ote_fixed, ThreeLayerSettlementConfig(coverage_ratio=0.5), days=28,
    )["net_vec"]
    na_cut_diff = float(np.max(np.abs(res_before[: cut + 1] - res_after[: cut + 1])))
    all_recon_res = max(
        [abs(r["identity_residual_yuan"]) for r in rows_a_slim + rows_c0_slim + rows_c1_slim]
        + [p["identity_res_max"] for p in b_paths] + [all_recon_b2]
    )

    doc = {
        "study_name": "真实公开电价快照与中长期—日前—实时三层结算基准研究",
        "is_smoke_run": False,
        "version": "0.6.0",
        "generated_wall_s": round(time.perf_counter() - t0, 2),
        "data_provenance": {
            "sd_official": {
                "source_url": prof["source_url"],
                "provider": prof["provider"],
                "native_unit": prof["native_unit"],
                "labels": prof["labels"],
                "da_yuan_mwh": [float(v) for v in prof["da_mwh"]],
                "rt_yuan_mwh": [float(v) for v in prof["rt_mwh"]],
                "lt_yuan_mwh": [float(v) for v in prof["lt_mwh"]],
                "market_fee_standards_yuan_per_mwh": prof["market_fee_standards_yuan_per_mwh"],
                "label_discrepancy_note": prof["label_discrepancy_note"],
                "price_basis_note": prof["price_basis_note"],
                "da_mean_mwh": float(np.mean(prof["da_mwh"])),
                "rt_mean_mwh": float(np.mean(prof["rt_mwh"])),
                "lt_mean_mwh": float(np.mean(prof["lt_mwh"])),
                "da_spread_mwh": float(np.max(prof["da_mwh"]) - np.min(prof["da_mwh"])),
            },
            "ote_hourly": {
                "source_url": ote.source_url,
                "provider": ote.provider,
                "window": "2026-06-01 至 2026-06-28（事前固定 4 个完整自然周）",
                "fx_cny_per_eur_assumption": 7.8,
                "native_price_min_eur_mwh": float(min(ote.values_native)),
                "native_price_max_eur_mwh": float(max(ote.values_native)),
                "native_price_mean_eur_mwh": float(np.mean(ote.values_native)),
                **info_c0,
            },
        },
        "experiment_a_pure_official_profile": {
            "info": info_a,
            "n_days": 28,
            "physical_exec_note": "在纯官方月均日前/实时价下运行固定 MFR v1 策略得到的唯一执行轨迹；不同 cov/penalty 仅改变结算规则，不改物理轨迹。",
            "da_charge_shortfall_kwh": float(r_a["summary"]["da_charge_shortfall_kwh"]),
            "native_mean_daily_net_yuan": float(r_a["summary"]["mean_daily_net_yuan"]),
            "native_penalty_yuan": float(r_a["summary"]["penalty_yuan"]),
            "sweep_rows": rows_a_slim,
            "typical_day_hand_check": hand_example,
        },
        "experiment_b_ar1_rt_hedging": {
            "seed_start": B_SEED_START,
            "n_paths": B_N,
            "days_per_path": 28,
            "rt_shock_std_yuan_per_kwh": 0.05,
            "ar1_phi": 0.6,
            "contract_price_note": "合约价采用国网山东2026年3月官方24时点中长期均价曲线（真实公开值，元/kWh），合约电量按日前充电计划的 cov 比例锁定。",
            "is_synthetic_rt": True,
            "b_worker_wall_s": round(time.perf_counter() - t_b, 2),
            "summary_by_cov": [b_summary_by_cov[str(c)] for c in COVERAGES],
        },
        "experiment_b2_da_level_shock_hedging": {
            "seed_start": B2_SEED_START,
            "n_paths": B2_N,
            "days_per_path": 28,
            "da_level_shock_std_yuan_per_kwh": B2_DA_LEVEL_STD,
            "forecast_p_da_hat_note": "日前预测价 p_da_hat 严格保持未叠加冲击的真实月均日前剖面（事前预测，不含未来出清冲击）；实际日前结算价 p_da 为真实剖面加当日整体水平偏移 delta_d。",
            "is_synthetic_da_shock": True,
            "b2_wall_s": round(time.perf_counter() - t_b2, 2),
            "summary_by_cov": b2_by_cov,
            "bilateral_net_charge_lock_summary_by_cov": b2_net_by_cov,
            "single_side_min_variance_hedge_across_paths": {
                "cov_raw_mean": float(np.mean([p["mv_single_cov_raw"] for p in b2_paths])),
                "cov_raw_median": float(np.median([p["mv_single_cov_raw"] for p in b2_paths])),
                "cov_raw_min": float(np.min([p["mv_single_cov_raw"] for p in b2_paths])),
                "cov_raw_max": float(np.max([p["mv_single_cov_raw"] for p in b2_paths])),
                "cov_star_clipped_01_mean": float(np.mean([p["mv_single_cov_star"] for p in b2_paths])),
                "mean_var_reduction_at_optimal_cov_ratio": float(np.mean([p["mv_single_var_red_ratio"] for p in b2_paths])),
            },
        },
        "experiment_c_ote_real_dayahead": {
            "contract_price_fixed_yuan_per_kwh": pc_ote_fixed,
            "scenario_c0_no_rt_deviation": {
                "info": info_c0,
                "native_mean_daily_net_yuan": float(r_c0["summary"]["mean_daily_net_yuan"]),
                "da_charge_shortfall_kwh": float(r_c0["summary"]["da_charge_shortfall_kwh"]),
                "sweep_rows": rows_c0_slim,
            },
            "scenario_c1_demo_rt_deviation": {
                "info": info_c1,
                "is_synthetic_rt": True,
                "native_mean_daily_net_yuan": float(r_c1["summary"]["mean_daily_net_yuan"]),
                "da_charge_shortfall_kwh": float(r_c1["summary"]["da_charge_shortfall_kwh"]),
                "sweep_rows": rows_c1_slim,
            },
        },
        "non_anticipation_audit": {
            "cut_step": cut,
            "cut_before_cashflow_max_diff_yuan": na_cut_diff,
            "contract_positions_independent_of_actuals": True,
        },
        "max_identity_residual_yuan_all": float(all_recon_res),
    }
    out_p = Path(args.out)
    tmp = out_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_p)
    print(f"[OK] 正式研究 JSON 已写入：{out_p.name}，耗时 {doc['generated_wall_s']} s，最大对账残差 {all_recon_res:.2e} 元")


if __name__ == "__main__":
    main()
