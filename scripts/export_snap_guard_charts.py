#!/usr/bin/env python3
"""导出闭式 CVaR 与 DELIVER-Guard 样本外盲测专属结果图（图 63–66 PNG）。

运行方式（仓库根目录，需已生成 docs/snap_guard_benchmark.json 与 docs/closed_form_cvar_benchmark.json）：
    PYTHONPATH=src python scripts/export_snap_guard_charts.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.snap_guard_charts import (  # noqa: E402
    fig_closed_form_kink_geometry,
    fig_closed_form_speedup_benchmark,
    fig_deliver_guard_oos_frontier,
    fig_deliver_guard_tail_and_is_oos,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="导出闭式 CVaR 与 DELIVER-Guard 图表（图 63–66）")
    parser.add_argument("--out-dir", default="docs/assets")
    args = parser.parse_args()

    cf_path = ROOT / "docs" / "closed_form_cvar_benchmark.json"
    sg_path = ROOT / "docs" / "snap_guard_benchmark.json"
    if not cf_path.exists() or not sg_path.exists():
        raise SystemExit("请先运行 scripts/run_closed_form_benchmark.py 与 scripts/run_snap_guard_study.py 生成冻结 JSON")
    cf = json.loads(cf_path.read_text(encoding="utf-8"))
    sg = json.loads(sg_path.read_text(encoding="utf-8"))
    if cf.get("is_smoke_run") or sg.get("is_smoke_run"):
        raise SystemExit("冻结 JSON 标记为冒烟测试运行，禁止用于正式 README 结果图导出")

    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir = out_dir.resolve()

    tier = "8x" if "8x" in sg["stress_ladder"] else next(iter(sg["stress_ladder"]))
    figs = [
        ("63_closed_form_kink_geometry", fig_closed_form_kink_geometry()),
        ("64_closed_form_speedup_benchmark", fig_closed_form_speedup_benchmark(cf)),
        ("65_deliver_guard_oos_frontier", fig_deliver_guard_oos_frontier(sg, tier=tier)),
        ("66_deliver_guard_tail_and_is_oos", fig_deliver_guard_tail_and_is_oos(sg, tier=tier)),
    ]
    written = _render_figures_to_png(figs, out_dir)
    for p in written:
        if p.stat().st_size < 20_000:
            raise SystemExit(f"导出 PNG 文件过小（疑似渲染异常）：{p.name} ({p.stat().st_size} B)")
        print(f"已导出：{p.name}（{p.stat().st_size:,} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
