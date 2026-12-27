#!/usr/bin/env python3
"""从正式冻结 JSON 与 OTE 离线快照导出图 81–84 到 docs/assets/。"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.contract_real_price_charts import (  # noqa: E402
    fig_basis_cost_for_certainty,
    fig_min_variance_vs_naive_hedging,
    fig_ote_real_dayahead_and_arbitrage,
    fig_sd_official_profile,
)


def main() -> int:
    doc = json.loads((ROOT / "docs" / "contract_real_price_study.json").read_text(encoding="utf-8"))
    if doc.get("is_smoke_run"):
        raise SystemExit("拒绝从 smoke 文档导出正式 README 图")
    rows = list(csv.DictReader((ROOT / "examples" / "data" / "ote_dayahead_hourly_20260601_20260628.csv").read_text(encoding="utf-8").splitlines()))
    prices = [float(r["price_eur_mwh"]) for r in rows]
    figs = [
        ("81_sd_official_real_price_profile", fig_sd_official_profile(doc)),
        ("82_min_variance_vs_naive_hedging", fig_min_variance_vs_naive_hedging(doc)),
        ("83_basis_cost_for_certainty", fig_basis_cost_for_certainty(doc)),
        ("84_ote_real_dayahead_and_arbitrage", fig_ote_real_dayahead_and_arbitrage(doc, prices)),
    ]
    paths = _render_figures_to_png(figs, ROOT / "docs" / "assets")
    for p in paths:
        print(f"已导出：{p.name} ({p.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
