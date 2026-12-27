#!/usr/bin/env python3
"""从冻结基准 JSON 导出图 59–61 至 docs/assets/（供 README 第 9 节嵌入）。

前置条件：先运行 ``PYTHONPATH=src python scripts/run_robust_policy_study.py`` 生成冻结基准 JSON。
本脚本只做读 JSON → Plotly 渲染导出，不重算模型，保证 README 数字与 JSON、图与 JSON 三方一致。
"""

from __future__ import annotations

import argparse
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

from bess_arbitrage.robust_policy_charts import (  # noqa: E402
    fig_parbsnap_ablation_frontier,
    fig_parbsnap_stress_ladder,
    fig_shandong_tou_2026_10,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 PARB/SNAP 与山东五段电价研究图表（图59–61）")
    parser.add_argument("--benchmark", type=str, default="docs/robust_policy_benchmark.json")
    parser.add_argument("--out-dir", type=str, default="docs/assets")
    args = parser.parse_args()

    bpath = Path(args.benchmark)
    if not bpath.is_absolute():
        bpath = ROOT / bpath
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir = out_dir.resolve()  # _render_figures_to_png 要求绝对路径

    report = json.loads(bpath.read_text(encoding="utf-8"))
    if report.get("is_smoke_run"):
        raise SystemExit("检测到冒烟测试 JSON（is_smoke_run=True），拒绝用于导出正式 README 图表，请先运行正式研究！")

    figs = [
        ("59_parbsnap_stress_ladder", fig_parbsnap_stress_ladder(report)),
        ("60_parbsnap_ablation_frontier", fig_parbsnap_ablation_frontier(report)),
        ("61_shandong_2026_10_tou_study", fig_shandong_tou_2026_10(report["shandong_tou_2026_10"]["official_example_ratio_basis"])),
    ]
    written = _render_figures_to_png(figs, out_dir)
    for p in written:
        print(f"已导出：{p.name}（{p.stat().st_size:,} 字节）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
