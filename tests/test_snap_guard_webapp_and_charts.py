"""闭式 CVaR 与 DELIVER-Guard 的图表、包导出、Streamlit 界面与示例脚本集成测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _apptest_snap_guard_entry() -> None:
    from bess_arbitrage.webapp_robust_policy import render_robust_policy_expander

    render_robust_policy_expander()


def test_new_modules_public_exports_registered_in_package_root() -> None:
    import bess_arbitrage as ba
    from bess_arbitrage import closed_form_cvar, snap_guard

    for name in closed_form_cvar.__all__:
        assert name in ba.__all__ and hasattr(ba, name), f"包根缺少导出 {name}"
    for name in snap_guard.__all__:
        assert name in ba.__all__ and hasattr(ba, name), f"包根缺少导出 {name}"


def test_closed_form_charts_match_live_solve_and_frozen_json() -> None:
    from bess_arbitrage.snap_guard_charts import (
        fig_closed_form_kink_geometry,
        fig_closed_form_speedup_benchmark,
    )

    fig63 = fig_closed_form_kink_geometry()
    assert len(fig63.data) >= 10
    star = next(t for t in fig63.data if t.name and str(t.name).startswith("闭式精确解"))
    lp_t = next(t for t in fig63.data if t.name and str(t.name).startswith("HiGHS LP 解"))
    assert abs(float(star.x[0]) - float(lp_t.x[0])) < 1e-6
    assert abs(float(star.y[0]) - float(lp_t.y[0])) < 1e-6
    assert all(np.all(np.isfinite(np.asarray(t.y, dtype=float))) for t in fig63.data if t.y is not None)

    cf_p = ROOT / "docs" / "closed_form_cvar_benchmark.json"
    if cf_p.exists():
        cf = json.loads(cf_p.read_text(encoding="utf-8"))
        fig64 = fig_closed_form_speedup_benchmark(cf)
        bar_left = fig64.data[0]
        for txt, row in zip(bar_left.text, cf["throughput"]["independent_scenarios"], strict=True):
            assert txt == f"{row['speedup_vs_serial_lp']:,.0f}×"
        assert len(fig64.data) == 3
        ext_trace = fig64.data[2]
        for t, r in zip(ext_trace.text, cf["throughput"]["shared_portfolio"], strict=True):
            if r["lp_n_measured"] >= r["B"]:
                assert t == ""
            else:
                assert "(外推)" in t


def _minimal_sg_fixture() -> dict:
    labels = {
        "passive_da": "被动日前",
        "lp_mpc_ar1": "确定性LP",
        "dev_snap_cvar": "SNAP软CVaR",
        "parb_snap": "PARB-SNAP",
        "deliver_safe": "DELIVER-Safe",
        "deliver_boost": "DELIVER-Boost",
    }

    def _st(m: float, sd: float) -> dict:
        return {
            "mean_daily_net_yuan": m, "day_to_day_std_pooled_yuan": sd, "p05_daily_net_yuan": m - 1.4 * sd,
            "bottom5pct_mean_yuan": m - 1.8 * sd, "min_single_day_yuan": m - 3.0 * sd,
        }

    tier = {
        "strategies": {k: _st(800.0 + i * 20, 50.0 + i * 40) for i, k in enumerate(labels)},
        "pooled_daily_samples_by_label": {k: [700.0 + i, 850.0 - i * 2, 900.0] for i, k in enumerate(labels)},
        "seed_list": [1, 2, 3],
    }
    return {
        "experiment_design": {"strategy_labels_cn": labels},
        "stress_ladder": {k: tier for k in ("1x", "4x", "8x", "12x")},
        "in_sample_development_8x": {"strategies": {k: _st(820.0 + i * 20, 40.0 + i * 40) for i, k in enumerate(labels)}},
    }


def test_oos_charts_data_traces_match_json_exactly() -> None:
    from bess_arbitrage.snap_guard_charts import (
        fig_deliver_guard_oos_frontier,
        fig_deliver_guard_tail_and_is_oos,
    )

    sg_p = ROOT / "docs" / "snap_guard_benchmark.json"
    if sg_p.exists():
        sg = json.loads(sg_p.read_text(encoding="utf-8"))
        if sg.get("is_smoke_run"):
            sg = _minimal_sg_fixture()
    else:
        sg = _minimal_sg_fixture()

    fig65 = fig_deliver_guard_oos_frontier(sg, tier="8x")
    strat_d = sg["stress_ladder"]["8x"]["strategies"]
    ids_order = ["passive_da", "lp_mpc_ar1", "dev_snap_cvar", "parb_snap", "deliver_safe", "deliver_boost"]
    for i, sid in enumerate(ids_order):
        tr = fig65.data[i]
        assert float(tr.x[0]) == pytest.approx(strat_d[sid]["day_to_day_std_pooled_yuan"], rel=0, abs=1e-12)
        assert float(tr.y[0]) == pytest.approx(strat_d[sid]["mean_daily_net_yuan"], rel=0, abs=1e-12)

    fig66 = fig_deliver_guard_tail_and_is_oos(sg, tier="8x")
    assert len(fig66.data) == len(ids_order) + 3
    for i in range(len(ids_order)):
        ys = np.asarray(fig66.data[i].y, dtype=float)
        assert ys.size == 60 and np.all(np.diff(ys) >= -1e-9)


def test_webapp_new_radio_subview_apptest_full_interaction() -> None:
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_function(_apptest_snap_guard_entry, default_timeout=180).run()
    assert not at.exception
    next(r for r in at.radio if r.key == "rp_subview_radio").set_value("🛡️ 闭式CVaR与DELIVER-Guard")
    at.run(timeout=180)
    assert not at.exception
    assert len(at.tabs) == 0

    next(b for b in at.button if b.key == "sg_cf_run_btn").click().run(timeout=180)
    assert not at.exception
    assert any("闭式与 HiGHS LP 对拍通过" in str(s.value) for s in at.success)

    next(r for r in at.radio if r.key == "sg_inner_view_radio").set_value("🛡️ DELIVER-Guard实时配对实验")
    at.run(timeout=180)
    assert not at.exception
    next(s for s in at.slider if s.key == "sg_live_days").set_value(3)
    next(s for s in at.slider if s.key == "sg_live_vol").set_value(4.0)
    at.run(timeout=180)
    next(b for b in at.button if b.key == "sg_run_live_btn").click().run(timeout=180)
    assert not at.exception
    succ_live = [str(s.value) for s in at.success]
    assert any("配对仿真，总墙钟" in v for v in succ_live), f"缺少配对仿真成功提示: {succ_live}"

    next(b for b in at.button if b.key == "sg_run_na_btn").click().run(timeout=180)
    assert not at.exception
    succ_na = [str(s.value) for s in at.success]
    assert any("非预见性硬审计通过" in v and "0.0" in v for v in succ_na), f"缺少非预见审计通过提示: {succ_na}"

    next(r for r in at.radio if r.key == "sg_inner_view_radio").set_value("📚 冻结盲测与闭式基准")
    at.run(timeout=120)
    assert not at.exception
    assert len(at.dataframe) >= 1


def test_demo_snap_guard_example_subprocess_succeeds() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "examples" / "demo_snap_guard.py"), "--days", "3", "--seed", "88001"],
        cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=240,
    )
    assert proc.returncode == 0, f"示例脚本失败:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "手算" in proc.stdout and "全部断言与对账检查通过" in proc.stdout


def test_readme_new_sections_tables_match_frozen_json_verbatim() -> None:
    """README 新章节 6 张自动同步表与冻结 JSON 经 frozen_report_tables 生成结果逐字符全等。"""
    from bess_arbitrage.frozen_report_tables import (
        closed_form_accuracy_markdown,
        closed_form_throughput_markdown,
        snap_guard_is_vs_oos_markdown,
        snap_guard_ladder_b5_markdown,
        snap_guard_oos_markdown,
        snap_guard_paired_markdown,
    )

    cf_p = ROOT / "docs" / "closed_form_cvar_benchmark.json"
    sg_p = ROOT / "docs" / "snap_guard_benchmark.json"
    assert cf_p.exists() and sg_p.exists(), "正式冻结基准 JSON 必须已入库"
    cf = json.loads(cf_p.read_text(encoding="utf-8"))
    sg = json.loads(sg_p.read_text(encoding="utf-8"))
    assert not cf.get("is_smoke_run") and not sg.get("is_smoke_run"), "正式 README 不得引用 smoke 基准结果"

    t = (ROOT / "README.md").read_text(encoding="utf-8")

    docs_ext = (ROOT / "docs" / "advanced_benchmarks.md").read_text(encoding="utf-8")

    def _block(tag: str) -> str:
        # 精度主表保留在 README，吞吐加速比表移入 docs/advanced_benchmarks.md；两处均强制与冻结生成一致
        src = t if (f"<!-- BEGIN:{tag} -->" in t and f"<!-- END:{tag} -->" in t) else docs_ext
        b = f"<!-- BEGIN:{tag} -->"
        e = f"<!-- END:{tag} -->"
        assert b in src and e in src, f"README 或进阶基准文档缺少表格标记 {tag}"
        return src.split(b, 1)[1].split(e, 1)[0].strip("\n")

    assert _block("CF_ACC_TABLE") == closed_form_accuracy_markdown(cf)
    assert _block("CF_SPEED_TABLE") == closed_form_throughput_markdown(cf)
    assert _block("SG_OOS_8X_TABLE") == snap_guard_oos_markdown(sg, "8x")
    assert _block("SG_PAIRED_8X_TABLE") == snap_guard_paired_markdown(sg, "8x", "parb_snap")
    assert _block("SG_LADDER_B5_TABLE") == snap_guard_ladder_b5_markdown(sg)
    assert _block("SG_IS_VS_OOS_TABLE") == snap_guard_is_vs_oos_markdown(sg)
