#!/usr/bin/env python3
"""生成因果非预见双结算与信息价值审计的正式冻结基准 ``docs/causal_market_benchmark.json``。

复现说明（硬规则：真实第一、数字口径一致）：
- 本脚本直接调用核心模块 ``bess_arbitrage.causal_market.run_causal_market_analysis``，不硬编码任何模型输出；
- 所有策略共用同一组合成演示价格路径（种子 2026，非电力交易中心实录出清价）；
- README 因果专题、图 52/53、Streamlit 默认面板均从该冻结 JSON 读取同一组数字，确保口径 100% 一致；
- 完整运行耗时约 90 秒（4 核 CPU，含 6 因果策略 + 同申报完美上界 + PWL 离线教师训练/校准 + 3 档尖峰阶梯 + 非预见自检）。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/run_causal_benchmark.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage.causal_market import CausalMarketConfig, run_causal_market_analysis  # noqa: E402
from bess_arbitrage.tariff import get_preset  # noqa: E402

OUT_PATH = ROOT / "docs" / "causal_market_benchmark.json"


def _records(df: pd.DataFrame) -> list[dict]:
    clean = df.replace([np.inf, -np.inf], np.nan).where(pd.notna(df), None)
    return json.loads(clean.to_json(orient="records", force_ascii=False, double_precision=15))


def main() -> int:
    cfg = get_preset("two_charge_two_discharge").to_config()
    c_cfg = CausalMarketConfig()
    t0 = time.perf_counter()
    ana = run_causal_market_analysis(
        cfg,
        n_mc_paths=8,
        days_per_path=14,
        cfg=c_cfg,
        pwl_train_days=12,
        seed=2026,
        run_spike_ladder=True,
        spike_ladder_paths=6,
        spike_ladder_days=10,
    )
    elapsed = time.perf_counter() - t0
    payload = {
        "benchmark_version": "1.0",
        "generated_elapsed_wall_s": float(elapsed),
        "command": "PYTHONPATH=src python scripts/run_causal_benchmark.py",
        "config_args": {
            "n_mc_paths": 8, "days_per_path": 14, "pwl_train_days": 12, "seed": 2026,
            "run_spike_ladder": True, "spike_ladder_paths": 6, "spike_ladder_days": 10,
        },
        "price_source_note": ana["summary"]["price_source_note"],
        "summary": ana["summary"],
        "config_dict": ana["config_dict"],
        "assumptions": ana["assumptions"],
        "pwl_weights": [float(x) for x in ana["pwl_weights"]],
        "strategy_table": _records(ana["strategy_df"]),
        "bridge_table": _records(ana["bridge_df"]),
        "tier_table": _records(ana["tier_df"]),
        "spike_ladder_table": _records(ana["spike_ladder_df"]),
        "pwl_calibration_table": _records(ana["pwl_calibration_df"]),
        "showcase_detail_sample": _records(ana["detail_df"].head(192)) if ana["detail_df"] is not None else [],
    }
    tmp = OUT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(OUT_PATH)
    s = ana["summary"]
    print(f"[OK] 已写入 {OUT_PATH.relative_to(ROOT)}（耗时 {elapsed:.2f}s）")
    print(f"非预见最大动作差={s['nonanticipation_max_action_diff']}，物理最大违约={s['max_physical_violation']}，桥闭合残差={s['bridge_closure_residual_yuan']} 元")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
