#!/usr/bin/env python3
"""实跑并冻结月度需量盾三模板研究与 MFR 病理根因修复算例，导出图 68–70 PNG。

运行方式（项目根目录）：
    PYTHONPATH=src python scripts/export_demand_mfr_charts.py
    PYTHONPATH=src python scripts/export_demand_mfr_charts.py --only-json   # 只冻结需量盾/MFR JSON 不渲染 PNG
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from bess_arbitrage.causal_market import (  # noqa: E402
    BatteryPhysics,
    CausalMarketConfig,
    generate_causal_price_process,
)
from bess_arbitrage.demand_shield import (  # noqa: E402
    build_demo_load_and_price,
    run_demand_shield_study,
)
from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout  # noqa: E402
from bess_arbitrage.snap_guard import run_snap_guard_rollout  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402

OUT_JSON = ROOT / "docs" / "demand_shield_study.json"


def build_payload() -> dict[str, object]:
    """实跑三个典型负荷模板的 4 模式对比，以及 seed=830034 病理路径的同种子 MFR 修复对照。"""
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    by_preset: dict[str, object] = {}
    for key in ("continuous_24h", "daytime_factory", "commercial_evening"):
        load_kw, price, note = build_demo_load_and_price(days=30, load_preset_key=key)
        out = run_demand_shield_study(load_kw, price, dt_hours=1.0, config=cfg_main)
        daily_first_day = {}
        for mode, df in out["mode_frames"].items():
            sub = df.iloc[:24]
            daily_first_day[mode] = {
                "load_kw": [round(float(v), 4) for v in sub["load_kw"].tolist()],
                "grid_kw": [round(float(v), 4) for v in sub["grid_kw"].tolist()],
                "c_kw": [round(float(v), 4) for v in sub["c_kw"].tolist()],
                "d_kw": [round(float(v), 4) for v in sub["d_kw"].tolist()],
            }
        by_preset[key] = {
            "load_note": note,
            "params_snapshot": out["params_snapshot"],
            "summary_rows": out["summary_rows"],
            "daily_first_day_frames": daily_first_day,
        }

    # MFR 病理根因特定路径解剖（与上一轮 48 路径盲测 12x 最差路径同源参数复现）
    cm = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15
    )
    seed_case, vol_case = 830034, 12.0
    data = generate_causal_price_process(days=28, dt_hours=1.0, seed=seed_case, volatility=vol_case)
    bseed = 888000 + seed_case
    ra = run_snap_guard_rollout(cfg_main, data, strategy="deliver_safe", cfg=cm, base_seed=bseed)
    rb = run_mfr_guarded_rollout(cfg_main, data, mfr_cfg=MFRConfig(), cfg=cm, base_seed=bseed)
    phys = BatteryPhysics.from_config(cfg_main, 1.0)
    e_a = float(phys.s_init) + np.cumsum(phys.eta_c * ra["c_real"] - ra["d_real"] / phys.eta_d)
    e_b = float(phys.s_init) + np.cumsum(phys.eta_c * rb["c_real"] - rb["d_real"] / phys.eta_d)
    dn_a = np.asarray(ra["daily_net_yuan"], dtype=float)
    dn_b = np.asarray(rb["daily_net_yuan"], dtype=float)
    worst_idx = int(np.argmin(dn_a))
    w0 = max(0, (worst_idx - 1) * 24)
    w1 = min(28 * 24, (worst_idx + 2) * 24)
    mfr_case = {
        "seed": seed_case,
        "volatility": vol_case,
        "note": "上一轮独立盲测 12x 档逐路径最差单日最极端路径（演示/病理诊断用特定样本），仅用于机理根因解剖，非随机抽样均值",
        "base_min_day_yuan": float(np.min(dn_a)),
        "base_min_day_index_0based": worst_idx,
        "base_mean_daily_yuan": float(np.mean(dn_a)),
        "mfr_min_day_yuan": float(np.min(dn_b)),
        "mfr_mean_daily_yuan": float(np.mean(dn_b)),
        "min_day_improvement_yuan": float(np.min(dn_b) - np.min(dn_a)),
        "mfr_intervened_hours": int(rb["summary"]["mfr_intervened_hours"]),
        "mfr_added_discharge_kwh": float(rb["summary"]["mfr_added_discharge_kwh"]),
        "da_charge_shortfall_base_kwh": float(np.sum(np.maximum(0.0, ra["c_da"] - ra["c_real"]))),
"da_charge_shortfall_mfr_kwh": float(rb["summary"]["da_charge_shortfall_kwh"]),
        "window_start_h": int(w0),
        "window_end_h": int(w1),
        "worst_day_start_h": int(worst_idx * 24),
        "soc_base_window": [round(float(x), 4) for x in e_a[w0:w1].tolist()],
        "soc_mfr_window": [round(float(x), 4) for x in e_b[w0:w1].tolist()],
        "daily_net_base": [round(float(x), 4) for x in dn_a.tolist()],
        "daily_net_mfr": [round(float(x), 4) for x in dn_b.tolist()],
    }
    return {
        "version": "0.6.0",
        "is_smoke_run": False,
        "billing_and_load_note": "按需量计费基本电费、超合同分段倍率及发改价格〔2023〕526号 90% 折扣口径完全复用 billing.py；负荷为典型模板、电价为演示分时形态（演示数据）",
        "demand_price_yuan_per_kw_month_default_demo": 42.0,
        "by_preset": by_preset,
        "mfr_case_study": mfr_case,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="冻结需量盾与 MFR 算例并导出图 68–70")
    parser.add_argument("--only-json", action="store_true", help="只计算并写入 JSON 不渲染 PNG")
    args = parser.parse_args()

    payload = build_payload()
    tmp = OUT_JSON.with_suffix(".json.partial")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUT_JSON)
    mc = payload["mfr_case_study"]
    print(
        f"已写入 {OUT_JSON.name}｜连续三班锁死感知节省="
        f"{payload['by_preset']['continuous_24h']['summary_rows'][3]['total_savings_vs_no_bess_yuan']:.2f} 元｜"
        f"MFR 病理单日谷底 {mc['base_min_day_yuan']:.2f} → {mc['mfr_min_day_yuan']:.2f} 元"
    )
    if args.only_json:
        return 0

    from export_readme_charts import _render_figures_to_png

    from bess_arbitrage.demand_mfr_charts import (
        fig_blind_study_v2_n192,
        fig_demand_shield_three_templates,
        fig_mfr_root_cause_repair,
    )

    figs = [
        ("68_demand_shield_three_templates", fig_demand_shield_three_templates(payload)),
        ("69_mfr_root_cause_repair", fig_mfr_root_cause_repair(mc)),
    ]
    b2 = ROOT / "docs" / "blind_study_v2.json"
    if b2.exists():
        blind = json.loads(b2.read_text(encoding="utf-8"))
        if not blind.get("is_smoke_run"):
            figs.append(("70_blind_study_v2_n192_frontier", fig_blind_study_v2_n192(blind)))
    written = _render_figures_to_png(figs, ROOT / "docs" / "assets")
    for p in written:
        print(f"已导出 PNG：{p.name}（{p.stat().st_size:,} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
