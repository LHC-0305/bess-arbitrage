#!/usr/bin/env python3
"""从 ``docs/massive_mc_benchmark.json`` 同源渲染图 55 / 56 / 57 高分辨率 PNG（2x 像素密度）。

不调用 ``update_readme_tables``，不重算任何既有基准，仅读取已冻结的大规模蒙特卡洛 JSON。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/export_massive_mc_charts.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT / "src"), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from export_readme_charts import _render_figures_to_png  # noqa: E402

from bess_arbitrage.charts import (  # noqa: E402
    massive_mc_factorial_stress_figure,
    massive_mc_sample_convergence_figure,
    massive_mc_throughput_pareto_figure,
)

JSON_PATH = ROOT / "docs" / "massive_mc_benchmark.json"
OUT_DIR = ROOT / "docs" / "assets"


def main() -> int:
    """读取冻结 JSON 并导出 3 张四联图 PNG。"""
    if not JSON_PATH.is_file():
        raise SystemExit(f"未找到 {JSON_PATH}，请先运行 python scripts/run_massive_mc_study.py")
    report = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    figs = [
        ("55_massive_mc_sample_convergence", massive_mc_sample_convergence_figure(report)),
        ("56_massive_mc_factorial_stress", massive_mc_factorial_stress_figure(report)),
        ("57_massive_mc_throughput_pareto", massive_mc_throughput_pareto_figure(report)),
    ]
    written = _render_figures_to_png(figs, OUT_DIR)
    for p in written:
        print(f"[OK] {p.relative_to(ROOT)} ({p.stat().st_size / 1024:.1f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
