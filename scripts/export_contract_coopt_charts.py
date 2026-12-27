#!/usr/bin/env python3
"""从正式冻结 JSON 导出图 86–89 到 docs/assets/（离线可复现）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.contract_coopt_charts import build_coopt_figures  # noqa: E402


def main() -> int:
    doc = json.loads((ROOT / "docs" / "contract_coopt_study.json").read_text(encoding="utf-8"))
    if doc.get("is_smoke_run"):
        raise SystemExit("拒绝从 smoke 文档导出正式图")
    figs = build_coopt_figures(ROOT)
    paths = _render_figures_to_png(list(figs.items()), ROOT / "docs" / "assets")
    for p in paths:
        print(f"已导出：{p.name} ({p.stat().st_size:,} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
