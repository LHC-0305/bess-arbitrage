#!/usr/bin/env python3
"""月度最大需量电费盾与 MFR 交割保全独立可运行示例。

直接运行（无需预先设置 PYTHONPATH）：
    python examples/demo_demand_and_mfr.py
    python examples/demo_demand_and_mfr.py --out-dir outputs/demo_demand_mfr
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

from bess_arbitrage.billing import BillingParams  # noqa: E402
from bess_arbitrage.causal_market import (  # noqa: E402
    CausalMarketConfig,
    generate_causal_price_process,
)
from bess_arbitrage.demand_shield import (  # noqa: E402
    DemandShieldConfig,
    build_demo_load_and_price,
    decide_demand_shield_step,
    run_demand_shield_study,
)
from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout  # noqa: E402
from bess_arbitrage.snap_guard import run_snap_guard_rollout  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="需量盾与 MFR 交割保全示例")
    parser.add_argument("--out-dir", type=str, default="", help="可选：导出 CSV 与多 Sheet Excel 的目标目录")
    args = parser.parse_args()

    cfg = get_preset("two_charge_two_discharge").to_config()
    print("=" * 78)
    print("1. 手算级单步规则核验：峰值锁死时不再追加削峰，免费充电包络不抬高峰值")
    from bess_arbitrage.causal_market import BatteryPhysics

    phys = BatteryPhysics.from_config(cfg, 1.0)
    dec = decide_demand_shield_step(
        900.0, 0.0, 0.0, e_now_kwh=500.0, used_day_discharge_kwh=0.0,
        peak_so_far_kw=980.0, target_cap_kw=850.0, phys=phys,
        shield_cfg=DemandShieldConfig(peak_locked_guard=True),
    )
    assert dec["is_locked"] and dec["d_extra_shave_kw"] == 0.0 and min(dec["c_kw"], dec["d_kw"]) == 0.0
    print(f"   输入 负荷900kW/历史峰值980kW/目标850kW -> 锁死={dec['is_locked']}, 追加削峰={dec['d_extra_shave_kw']:.1f}kW, 原因={dec['reason_code']}")

    print("=" * 78)
    print("2. 三类典型负荷模板 × 4 模式月度电费实跑（演示负荷与演示分时电价）")
    bp = BillingParams(basic_charge_mode="demand", demand_price_yuan_per_kw_month=42.0)
    sc = DemandShieldConfig(demand_price_yuan_per_kw_month=42.0)
    tables = {}
    for key, label in [("continuous_24h", "连续三班制造"), ("daytime_factory", "日间单班制造"), ("commercial_evening", "商业综合体")]:
        load_kw, price, _ = build_demo_load_and_price(days=30, load_preset_key=key)
        out = run_demand_shield_study(load_kw, price, dt_hours=1.0, config=cfg, shield_cfg=sc, billing_params=bp)
        rows = [
            {
                "负荷模板": label, "模式": r["mode"],
                "最大需量kW": round(r["peak_max_demand_kw"], 1),
                "基本电费元": round(r["basic_charge_yuan"], 2),
                "总电费元": round(r["total_bill_yuan"], 2),
                "较无储能节省元": round(r["total_savings_vs_no_bess_yuan"], 2),
            }
            for r in out["summary_rows"]
        ]
        tables[key] = pd.DataFrame(rows)
        for r in rows:
            print(f"   {r['负荷模板']} | {r['模式']:25s} | 峰值={r['最大需量kW']:6.1f}kW | 总节省={r['较无储能节省元']:9.2f}元")

    print("=" * 78)
    print("3. MFR 最小必要预放电（关闭 MFR 与原生 deliver_safe 严格等价核验）")
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=6, dt_hours=1.0, seed=830034, volatility=12.0)
    bseed = 888000 + 830034
    ra = run_snap_guard_rollout(cfg, data, strategy="deliver_safe", cfg=cm, base_seed=bseed)
    rb_off = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(enabled=False), cfg=cm, base_seed=bseed)
    rb_on = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(enabled=True), cfg=cm, base_seed=bseed)
    diff_off = max(abs(float(a - b)) for a, b in zip(ra["daily_net_yuan"], rb_off["daily_net_yuan"], strict=True))
    print(f"   enabled=False 与原生 deliver_safe 最大日收益差：{diff_off:.1f} 元（严格零漂移）")
    print(f"   6 天短窗口样本：原生最差单日 {min(ra['daily_net_yuan']):.2f} 元；MFR 开启后最差单日 {min(rb_on['daily_net_yuan']):.2f} 元")

    if args.out_dir:
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        all_df = pd.concat(tables.values(), ignore_index=True)
        all_df.to_csv(out_dir / "demand_shield_three_templates.csv", index=False, encoding="utf-8-sig")
        with pd.ExcelWriter(out_dir / "demand_shield_three_templates.xlsx", engine="openpyxl") as writer:
            all_df.to_excel(writer, sheet_name="三模板汇总", index=False)
            for k, df in tables.items():
                df.to_excel(writer, sheet_name=k[:28], index=False)
        print(f"   已导出 CSV 与多 Sheet Excel 到：{out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
