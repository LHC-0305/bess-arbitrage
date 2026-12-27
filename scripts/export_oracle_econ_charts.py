#!/usr/bin/env python3
"""导出图 72–74 高清 PNG（数据源严格来自已冻结 docs/mfr_econ_oracle_study.json）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "src"))

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.oracle_econ_charts import (  # noqa: E402
    fig_demand_oracle_gap,
    fig_mfr_econ_frontier,
    fig_mfr_econ_min_day_floor,
)


def main() -> int:
    doc = json.loads((ROOT / "docs" / "mfr_econ_oracle_study.json").read_text(encoding="utf-8"))
    assert doc["is_smoke_run"] is False, "正式图表不得使用 smoke 数据"
    figs = [
        ("72_mfr_econ_v2_efficient_frontier", fig_mfr_econ_frontier(doc)),
        ("73_mfr_econ_path_min_floor", fig_mfr_econ_min_day_floor(doc)),
        ("74_demand_oracle_gap_and_frontier", fig_demand_oracle_gap(doc)),
    ]
    written = _render_figures_to_png(figs, ROOT / "docs" / "assets")
    for p in written:
        print(f"已导出：{p.name} ({p.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
