#!/usr/bin/env python3
"""从正式冻结 JSON 渲染图 76–79 PNG 到 docs/assets/。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.joint_frontier_charts import (  # noqa: E402
    fig_demand_reachability_bars,
    fig_is_budget_premium_plane,
    fig_oos_selected_vs_default,
    fig_spread_multiplier_robustness,
)


def main() -> int:
    doc = json.loads((ROOT / "docs" / "joint_frontier_study.json").read_text(encoding="utf-8"))
    if doc.get("is_smoke_run"):
        raise SystemExit("拒绝从 smoke 文档导出正式 README 图")
    figs = [
        ("76_joint_is_budget_plane", fig_is_budget_premium_plane(doc)),
        ("77_joint_oos_selected_vs_default", fig_oos_selected_vs_default(doc)),
        ("78_joint_spread_robustness", fig_spread_multiplier_robustness(doc)),
        ("79_joint_demand_reachability", fig_demand_reachability_bars(doc)),
    ]
    paths = _render_figures_to_png(figs, ROOT / "docs" / "assets")
    for p in paths:
        print(f"已导出：{p.name} ({p.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
