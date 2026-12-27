#!/usr/bin/env python3
"""MFR-Econ v2 独立样本外配对盲测（全新种子 960000..）与全知需量 LP / 自适应标定研究。

真实性纪律：
- 正式默认样本外种子 `960000..960047`（N=48）与开发集 `710000..`、N=48 盲测 `830000..`、N=192 盲测 `910000..`、
  以及研发期 v2 预检集 `950000..950031` 全部零重叠（预检集只作诊断参考，绝不充当盲测集）；
- 8x 与 12x 双波动率档，每条路径同价格同 `base_seed` 严格配对执行 Safe、MFR v1、MFR-Econ v2 三策略；
- 结果冻结为 `docs/mfr_econ_oracle_study.json`（正式运行 `is_smoke_run=False`），供 README 表格、图表与测试逐字符对账。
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


def _boot_ci(x: np.ndarray, b: int = 3000, seed: int = 20261228) -> list[float]:
    rng = np.random.default_rng(seed)
    n = x.size
    means = np.empty(b, dtype=float)
    step = 500
    for s in range(0, b, step):
        e = min(b, s + step)
        idx = rng.integers(0, n, size=(e - s, n))
        means[s:e] = x[idx].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return [float(lo), float(hi)]


def _worker_mfr_path(args: tuple[int, float, int]) -> dict[str, Any]:
    seed, vol, days = args
    from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
    from bess_arbitrage.mfr_econ_v2 import MFREconConfig
    from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout
    from bess_arbitrage.snap_guard import run_snap_guard_rollout
    from bess_arbitrage.tariff import get_preset

    cfg = get_preset("two_charge_two_discharge").to_config()
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=int(days), dt_hours=1.0, seed=int(seed), volatility=float(vol))
    bseed = 888000 + int(seed)
    out: dict[str, Any] = {"seed": int(seed), "volatility": float(vol)}
    rs = run_snap_guard_rollout(cfg, data, strategy="deliver_safe", cfg=cm, base_seed=bseed)
    rv1 = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(), cfg=cm, base_seed=bseed)
    rv2 = run_mfr_guarded_rollout(cfg, data, mfr_v2_cfg=MFREconConfig(), cfg=cm, base_seed=bseed)
    for key, r in (("safe", rs), ("mfr_v1", rv1), ("mfr_econ_v2", rv2)):
        s = r["summary"]
        dn = np.asarray(r["daily_net_yuan"], dtype=float)
        b5_n = max(1, int(np.ceil(dn.size * 0.05)))
        out[key] = {
            "mean_daily_yuan": float(np.mean(dn)),
            "p05_daily_yuan": float(np.percentile(dn, 5)),
            "min_daily_yuan": float(np.min(dn)),
            "b5_mean_yuan": float(np.mean(np.sort(dn)[:b5_n])),
            "loss_day_ratio": float(np.mean(dn < 0.0)),
            "da_charge_shortfall_kwh": float(s.get("da_charge_shortfall_kwh", np.sum(np.maximum(0.0, r["c_da"] - r["c_real"])))),
            "intervened_hours": int(s.get("mfr_intervened_hours", 0)),
            "limit_charge_hours": int(s.get("mfr_limit_charge_hours", 0)),
            "pre_discharge_hours": int(s.get("mfr_pre_discharge_hours", 0)),
            "max_abs_settlement_identity_residual": float(abs(s["settlement_identity_residual_yuan"])),
            "daily_net_list": [float(v) for v in dn.tolist()],
        }
    return out


def run_mfr_blind_part(n_paths: int, seed_start: int, days: int, workers: int, is_smoke: bool) -> dict[str, Any]:
    from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
    from bess_arbitrage.mfr_econ_v2 import MFREconConfig
    from bess_arbitrage.mfr_governor import run_mfr_guarded_rollout
    from bess_arbitrage.tariff import get_preset

    out: dict[str, Any] = {
        "seed_start": int(seed_start),
        "seed_end": int(seed_start) + int(n_paths) - 1,
        "n_paths": int(n_paths),
        "days_per_path": int(days),
        "is_smoke_run": bool(is_smoke),
        "data_note_cn": "合成现货价格过程（非真实市场结算记录），属于演示/合成实验数据。",
        "by_vol": {},
        "non_anticipation": {},
    }
    for vol in (8.0, 12.0):
        tasks = [(seed_start + i, vol, days) for i in range(n_paths)]
        with ProcessPoolExecutor(max_workers=max(1, int(workers))) as ex:
            rows = list(ex.map(_worker_mfr_path, tasks))
        vsum: dict[str, Any] = {}
        for skey in ("safe", "mfr_v1", "mfr_econ_v2"):
            arr_mean = np.array([r[skey]["mean_daily_yuan"] for r in rows], dtype=float)
            arr_min = np.array([r[skey]["min_daily_yuan"] for r in rows], dtype=float)
            all_daily = np.concatenate([np.asarray(r[skey]["daily_net_list"]) for r in rows])
            vsum[skey] = {
                "cross_path_mean_daily_yuan": float(np.mean(arr_mean)),
                "mean_of_path_min_daily_yuan": float(np.mean(arr_min)),
                "pooled_min_daily_yuan": float(np.min(all_daily)),
                "pooled_b5_mean_yuan": float(np.mean(np.sort(all_daily)[: max(1, int(np.ceil(all_daily.size * 0.05)))])),
                "pooled_loss_day_ratio_pct": float(np.mean(all_daily < 0.0) * 100.0),
                "mean_da_charge_shortfall_kwh": float(np.mean([r[skey]["da_charge_shortfall_kwh"] for r in rows])),
                "mean_intervened_hours_per_28d": float(np.mean([r[skey]["intervened_hours"] for r in rows])) * (28.0 / days),
                "mean_limit_charge_hours_per_28d": float(np.mean([r[skey]["limit_charge_hours"] for r in rows])) * (28.0 / days),
                "mean_pre_discharge_hours_per_28d": float(np.mean([r[skey]["pre_discharge_hours"] for r in rows])) * (28.0 / days),
                "max_settlement_identity_residual_yuan": float(max(r[skey]["max_abs_settlement_identity_residual"] for r in rows)),
            }
        m_s = np.array([r["mfr_econ_v2"]["mean_daily_yuan"] - r["safe"]["mean_daily_yuan"] for r in rows])
        m_1 = np.array([r["mfr_econ_v2"]["mean_daily_yuan"] - r["mfr_v1"]["mean_daily_yuan"] for r in rows])
        min_diff = np.array([r["mfr_econ_v2"]["min_daily_yuan"] - r["safe"]["min_daily_yuan"] for r in rows])
        sc_diff = np.array([r["mfr_econ_v2"]["da_charge_shortfall_kwh"] - r["safe"]["da_charge_shortfall_kwh"] for r in rows])
        shortfall_lower_cnt = int(sum(r["mfr_econ_v2"]["da_charge_shortfall_kwh"] < r["mfr_v1"]["da_charge_shortfall_kwh"] - 1e-6 for r in rows))
        path_p5_improve = int(sum(
            np.percentile(r["mfr_econ_v2"]["daily_net_list"], 5) > np.percentile(r["safe"]["daily_net_list"], 5)
            for r in rows
        ))
        vsum["paired_econ_v2_vs_safe"] = {
            "mean_daily_diff_yuan": float(np.mean(m_s)),
            "mean_daily_diff_ci95": _boot_ci(m_s),
            "mean_min_day_diff_yuan": float(np.mean(min_diff)),
            "mean_min_day_diff_ci95": _boot_ci(min_diff),
            "mean_shortfall_diff_kwh": float(np.mean(sc_diff)),
            "paths_shortfall_lower_than_v1_count": shortfall_lower_cnt,
            "path_p5_improved_share_pct": float(path_p5_improve / len(rows) * 100.0),
        }
        vsum["paired_econ_v2_vs_v1_mean_daily_diff_yuan"] = float(np.mean(m_1))
        vsum["paired_econ_v2_vs_v1_mean_daily_diff_ci95"] = _boot_ci(m_1)
        out["by_vol"][f"{vol:.0f}x"] = vsum

    # 单进程干净墙钟与非预见审计
    cfg = get_preset("two_charge_two_discharge").to_config()
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    d_clean = generate_causal_price_process(days=days, dt_hours=1.0, seed=seed_start, volatility=12.0)
    from bess_arbitrage.mfr_governor import MFRConfig

    t0 = time.perf_counter()
    run_mfr_guarded_rollout(cfg, d_clean, mfr_cfg=MFRConfig(), cfg=cm, base_seed=888000 + seed_start)
    t_v1 = time.perf_counter() - t0
    t0 = time.perf_counter()
    run_mfr_guarded_rollout(cfg, d_clean, mfr_v2_cfg=MFREconConfig(), cfg=cm, base_seed=888000 + seed_start)
    t_v2 = time.perf_counter() - t0

    na_diffs = []
    for ds_seed in (seed_start + 1, seed_start + 2):
        dd = generate_causal_price_process(days=min(days, 12), dt_hours=1.0, seed=ds_seed, volatility=12.0)
        cm_s = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
        from dataclasses import replace as dc_replace

        cut = min(72, dd.p_rt.size - 10)
        ra = run_mfr_guarded_rollout(cfg, dd, mfr_v2_cfg=MFREconConfig(), cfg=cm_s, base_seed=770000 + ds_seed)
        pa = np.asarray(dd.p_rt).copy()
        pa[cut + 1 :] = pa[cut + 1 :] * -1.5 + 4.0
        rb = run_mfr_guarded_rollout(cfg, dc_replace(dd, p_rt=pa), mfr_v2_cfg=MFREconConfig(), cfg=cm_s, base_seed=770000 + ds_seed)
        na_diffs.append(float(max(np.max(np.abs(ra["c_real"][: cut + 1] - rb["c_real"][: cut + 1])), np.max(np.abs(ra["d_real"][: cut + 1] - rb["d_real"][: cut + 1])))))
    out["clean_wall_clock_per_path"] = {"mfr_v1_s": float(t_v1), "mfr_econ_v2_s": float(t_v2)}
    out["non_anticipation"] = {"all_exact_zero": bool(max(na_diffs) == 0.0), "max_abs_diff_kwh": float(max(na_diffs))}
    return out


def run_demand_oracle_part() -> dict[str, Any]:
    from bess_arbitrage.demand_oracle import (
        DemandCalibrationConfig,
        non_anticipation_walkforward_check,
        run_demand_oracle_study,
    )
    from bess_arbitrage.demand_shield import DemandShieldConfig, build_demo_load_and_price
    from bess_arbitrage.tariff import get_preset

    cfg = get_preset("two_charge_two_discharge").to_config()
    by_pre: dict[str, Any] = {}
    for pk in ("continuous_24h", "daytime_factory", "commercial_evening"):
        load, price, _ = build_demo_load_and_price(days=30, load_preset_key=pk)
        by_pre[pk] = run_demand_oracle_study(
            load, price, dt_hours=1.0, config=cfg,
            shield_cfg=DemandShieldConfig(target_cap_ratio=0.92, demand_price_yuan_per_kw_month=42.0),
        )
    l24, p24, _ = build_demo_load_and_price(days=24, load_preset_key="continuous_24h")
    na_wf = non_anticipation_walkforward_check(
        l24, p24, cut_step=240, dt_hours=1.0, config=cfg,
        calib_cfg=DemandCalibrationConfig(warmup_days=5, step_days=3, lookback_days=7),
    )
    return {
        "is_smoke_run": False,
        "billing_note_cn": "负荷与电度电价为演示数据；需量电价 42 元/(kW·月) 为演示参数，默认未享受 526 九折（与需求盾冻结表口径一致）。",
        "by_preset": by_pre,
        "walkforward_non_anticipation": na_wf,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="MFR-Econ v2 样本外盲测与需量全知 LP/自适应研究")
    parser.add_argument("--n-paths", type=int, default=48)
    parser.add_argument("--seed-start", type=int, default=960000)
    parser.add_argument("--days", type=int, default=28)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--out", type=str, default=str(ROOT / "docs" / "mfr_econ_oracle_study.json"))
    args = parser.parse_args()

    t0 = time.perf_counter()
    mfr_part = run_mfr_blind_part(int(args.n_paths), int(args.seed_start), int(args.days), int(args.workers), bool(args.smoke))
    oracle_part = run_demand_oracle_part()
    payload = {
        "is_smoke_run": bool(args.smoke),
        "generated_note_cn": "MFR-Econ v2 独立盲测与全知 LP/自适应标定冻结结果；模型指标以实际运行为准。",
        "wall_total_s": float(time.perf_counter() - t0),
        "mfr_econ_blind": mfr_part,
        "demand_oracle": oracle_part,
    }
    out_p = Path(args.out)
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成并写入 {out_p.name}，总墙钟 {payload['wall_total_s']:.2f}s，is_smoke_run={payload['is_smoke_run']}")
    for vk, vs in mfr_part["by_vol"].items():
        print(vk, "v2-Safe 日均差", round(vs["paired_econ_v2_vs_safe"]["mean_daily_diff_yuan"], 3),
              "CI", [round(x, 2) for x in vs["paired_econ_v2_vs_safe"]["mean_daily_diff_ci95"]],
              "v2 最差日合并", round(vs["mfr_econ_v2"]["pooled_min_daily_yuan"], 2))


if __name__ == "__main__":
    main()
