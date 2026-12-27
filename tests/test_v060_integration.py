"""v0.6.0 跨模块集成测试：包导出、CLI 默认参数一致性、快照核验与防篡改、36 自动表确定性、Excel/CSV 导出与第 11 页 AppTest。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import bess_arbitrage as ba
from bess_arbitrage import readme_tables as rt
from bess_arbitrage.charts import (
    cvar_bidding_frontier_figure,
    fast_ensemble_dashboard_figure,
    tcopula_tail_figure,
)
from bess_arbitrage.cli import build_parser
from bess_arbitrage.export import export_excel_bytes
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.v060_service import (
    V060_CSV_FILENAMES,
    V060_SNAPSHOT_FILENAME,
    build_v060_snapshot,
    default_v060_options,
    replay_v060_snapshot,
    run_v060_module,
    v060_excel_tables,
)
from bess_arbitrage.webapp_v060 import VIEW_OPTIONS, collect_v060_export_tables

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def base_cfg() -> SimulationConfig:
    """与 README 示例一致的默认两充两放演示配置（load.enabled=False）。"""
    return SimulationConfig.from_json((ROOT / "examples" / "demo_two_charge_two_discharge.json").read_text(encoding="utf-8"))


def _run_cli(*args: str, timeout: float = 300.0) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(
        [sys.executable, "-m", "bess_arbitrage", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_v060_package_version_and_public_api() -> None:
    """包版本 0.6.0 与 pyproject 一致，三大模块共 18 个公开符号全部从包根导出并注册在 __all__。"""
    assert ba.__version__ == "0.6.0"
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.6.0"' in pyproject
    expected = [
        # 模块 21（6 个）
        "EnsembleFactorBounds", "FastEnsembleEngine", "FastEnsembleResult",
        "compare_engine_to_reference", "evaluate_reference_scalar", "run_throughput_benchmark",
        # 模块 22（6 个）
        "build_correlation_from_loadings", "run_copula_tail_analysis", "run_cvar_resolution_study",
        "sample_copula_uniforms", "theoretical_kendall_tau", "theoretical_tail_dependence",
        # 模块 23（6 个）
        "CVarBiddingParams", "CVarBiddingResult", "compute_ru_cvar_loss",
        "evaluate_plan_oos", "generate_spot_price_scenarios", "run_cvar_bidding_analysis",
    ]
    assert len(expected) == 18
    for name in expected:
        assert hasattr(ba, name), f"包根缺少 {name}"
        assert name in ba.__all__, f"__all__ 缺少 {name}"


def test_default_v060_options_match_cli_and_isolation(base_cfg: SimulationConfig) -> None:
    """default_v060_options 与 CLI 默认选项对齐、深拷贝互相隔离，且 load.enabled=True 时明确拒绝而不偷改配置。"""
    parser = build_parser()

    ns_ens = parser.parse_args(["ensemble"])
    o_ens = default_v060_options("ensemble")
    assert o_ens["n_samples"] == ns_ens.samples == 100_000
    assert o_ens["seed"] == ns_ens.seed == 2026
    assert o_ens["method"] == ns_ens.method == "lhs"
    assert o_ens["chunk_size"] == ns_ens.chunk_size == 50_000
    assert o_ens["ref_check_samples"] == ns_ens.ref_check_samples == 24
    assert o_ens["preview_rows"] == ns_ens.preview_rows == 2_000
    assert o_ens["run_benchmark"] == (bool(ns_ens.benchmark)) is False

    ns_tc = parser.parse_args(["tcopula"])
    o_tc = default_v060_options("tcopula")
    assert o_tc["n_samples"] == ns_tc.samples == 50_000
    assert o_tc["include_resolution"] == (not bool(ns_tc.no_resolution)) is True
    assert o_tc["resolution_r_small"] == ns_tc.resolution_r_small == 40
    assert o_tc["resolution_r_large"] == ns_tc.resolution_r_large == 40
    assert o_tc["resolution_seed"] == ns_tc.resolution_seed == 6060
    assert o_tc["schemes"] is None  # 服务层 None 代表全部默认 5 方案
    assert ns_tc.schemes.split(",") == ["independent", "gaussian", "t_df10", "t_df4", "t_df2_5"]

    ns_cb = parser.parse_args(["cvar-bid"])
    o_cb = default_v060_options("cvar_bid")
    assert o_cb["cvar_params"]["n_scenarios"] == ns_cb.train_scenarios == 20
    assert abs(o_cb["cvar_params"]["tail_alpha"] - ns_cb.tail_alpha) < 1e-12
    assert abs(o_cb["cvar_params"]["tail_alpha"] - 0.10) < 1e-12
    assert [float(x) for x in ns_cb.w_grid.split(",")] == o_cb["w_grid"]

    # 深拷贝隔离：外部修改返回值中的嵌套 list/dict 不污染下一次默认值
    o_tc["resolution_grid"].append(999_999)
    o_tc["loadings"][0] = -999.0
    o_cb["cvar_params"]["n_scenarios"] = 999
    fresh_tc = default_v060_options("tcopula")
    fresh_cb = default_v060_options("cvar_bid")
    assert 999_999 not in fresh_tc["resolution_grid"]
    assert fresh_tc["loadings"][0] != -999.0
    assert fresh_cb["cvar_params"]["n_scenarios"] == 20

    # load.enabled=True 时服务层拒绝执行（向量引擎固定物理轨迹不含需量电费项），绝不偷改用户配置
    cfg_load = base_cfg.clone_with(load={"enabled": True})
    assert cfg_load.load.enabled is True
    with pytest.raises(ValueError):
        run_v060_module("ensemble", cfg_load, {"n_samples": 500, "ref_check_samples": 4})


def test_snapshot_replay_strict_and_milp_invariants(base_cfg: SimulationConfig) -> None:
    """strict_hash 与 milp_invariants 双策略快照核验：正常重放全通，篡改指标/配置/策略被准确拦截。"""
    # 1) 模块 21：strict_hash
    opts_ens = {"n_samples": 1500, "seed": 7, "ref_check_samples": 6, "preview_rows": 50}
    ens = run_v060_module("ensemble", base_cfg, opts_ens)
    snap_ens = build_v060_snapshot("ensemble", base_cfg, opts_ens, ens)
    assert snap_ens["verification_policy"] == "strict_hash"
    assert snap_ens["table_sha256"], "strict_hash 策略必须记录各表规范化哈希"
    ok, df_chk, issues = replay_v060_snapshot(snap_ens, base_cfg)
    assert ok and not issues, f"ensemble 重放失败: {issues}"
    assert not df_chk.empty

    # 篡改 verify_metrics 标量 → 拒绝
    bad_metric = json.loads(json.dumps(snap_ens, ensure_ascii=False))
    k0 = next(iter(bad_metric["verify_metrics"]))
    val0 = bad_metric["verify_metrics"][k0]
    if isinstance(val0, (int, float)) and not isinstance(val0, bool):
        bad_metric["verify_metrics"][k0] = float(val0) + 12345.0
        ok_m, _, _ = replay_v060_snapshot(bad_metric, base_cfg)
        assert not ok_m, "篡改 verify_metrics 后必须核验失败"

    # 篡改配置指纹对应的配置 → 拒绝
    cfg_other = base_cfg.clone_with(financial={"discount_rate": float(base_cfg.financial.discount_rate) + 0.02})
    ok_c, _, _ = replay_v060_snapshot(snap_ens, cfg_other)
    assert not ok_c, "更换折现率后配置哈希不一致，核验必须失败"

    # 2) 模块 22：小样本两方案 + 关闭扩容以加速测试，strict_hash
    opts_tc = {
        "n_samples": 1200,
        "seed": 11,
        "schemes": ["independent", "t_df2_5"],
        "tail_q_levels": [0.1, 0.05],
        "include_resolution": False,
    }
    tc = run_v060_module("tcopula", base_cfg, opts_tc)
    snap_tc = build_v060_snapshot("tcopula", base_cfg, opts_tc, tc)
    assert snap_tc["verification_policy"] == "strict_hash"
    ok_tc, _, issues_tc = replay_v060_snapshot(snap_tc, base_cfg)
    assert ok_tc and not issues_tc, f"tcopula 重放失败: {issues_tc}"

    # 3) 模块 23：milp_invariants 策略，α*S = 2 为整数
    opts_cb = default_v060_options("cvar_bid")
    # 精确十进制整数 k：α×S = 0.25×8 = 2
    opts_cb["cvar_params"] = asdict(
        ba.CVarBiddingParams(n_scenarios=8, tail_alpha=0.25, n_oos=6, mip_rel_gap=1e-4, time_limit_s=20.0)
    )
    opts_cb["w_grid"] = [0.0, 1.0]
    cb = run_v060_module("cvar_bid", base_cfg, opts_cb)
    snap_cb = build_v060_snapshot("cvar_bid", base_cfg, opts_cb, cb)
    assert snap_cb["verification_policy"] == "milp_invariants"
    assert snap_cb["table_sha256"] == {}, "MILP 策略不应绑定可能随等价最优解变化的整表哈希"
    ok_cb, _, issues_cb = replay_v060_snapshot(snap_cb, base_cfg)
    assert ok_cb and not issues_cb, f"cvar_bid milp_invariants 重放失败: {issues_cb}"

    # 篡改 cvar_bid 的 verify_metrics 核心收益 → milp_invariants 标量容差拦截
    bad_cb = json.loads(json.dumps(snap_cb, ensure_ascii=False))
    float_keys = [k for k, v in bad_cb["verify_metrics"].items() if isinstance(v, (int, float)) and abs(float(v)) > 10.0]
    assert float_keys, "cvar_bid verify_metrics 应包含可篡改检验的大额数值指标"
    bad_cb["verify_metrics"][float_keys[0]] = float(bad_cb["verify_metrics"][float_keys[0]]) * 1.5 + 100.0
    ok_cb_bad, _, _ = replay_v060_snapshot(bad_cb, base_cfg)
    assert not ok_cb_bad, "篡改 MILP 快照收益指标必须被 milp_invariants 拦截"

    # 验证图 42 与 Excel 多 Sheet 构造无异常
    fig_cb = cvar_bidding_frontier_figure(cb)
    assert fig_cb is not None and len(fig_cb.data) > 0
    tables_cb = v060_excel_tables("cvar_bid", cb)
    assert "Mean-CVaR有效前沿" in tables_cb and "训练场景收益明细" in tables_cb
    base_sim = simulate_project(base_cfg)
    xls_cb = export_excel_bytes(base_sim, extra_tables=tables_cb)
    wb = openpyxl.load_workbook(io.BytesIO(xls_cb), read_only=True)
    assert "Mean-CVaR有效前沿" in wb.sheetnames
    wb.close()


def test_cli_ensemble_and_tcopula_end_to_end_verify(tmp_path: Path) -> None:
    """CLI ensemble 与 tcopula 端到端导出、快照 verify 退出码 0/1/3 与参数非法退出码 2 全覆盖。"""
    d_ens = tmp_path / "ens_out"
    cp = _run_cli("ensemble", "--samples", "3000", "--ref-check-samples", "8", "-o", str(d_ens))
    assert cp.returncode == 0, cp.stderr[-1500:]
    for fname in (
        V060_SNAPSHOT_FILENAME, "report.xlsx", "report.md", "ensemble_dashboard.html",
        "config.json", "metrics.json",
    ):
        assert (d_ens / fname).is_file(), f"ensemble 缺少导出文件 {fname}"
    for fname in ("ensemble_risk_summary.csv", "ensemble_reconciliation.csv"):
        assert fname in V060_CSV_FILENAMES["ensemble"].values()
        assert (d_ens / fname).is_file(), f"缺少固定命名 CSV {fname}"

    v = _run_cli("verify", "--input-dir", str(d_ens))
    assert v.returncode == 0, v.stdout + v.stderr
    assert "PASS" in v.stdout

    # 篡改快照标量 → rc=3
    snap_path = d_ens / V060_SNAPSHOT_FILENAME
    orig_snap = snap_path.read_bytes()
    obj = json.loads(orig_snap.decode("utf-8"))
    numeric_keys = [k for k, val in obj["verify_metrics"].items() if isinstance(val, (int, float)) and not isinstance(val, bool)]
    assert numeric_keys
    obj["verify_metrics"][numeric_keys[0]] = float(obj["verify_metrics"][numeric_keys[0]]) + 5000.0
    snap_path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    v_bad = _run_cli("verify", "--input-dir", str(d_ens))
    assert v_bad.returncode == 3, f"篡改快照应返回退出码 3，实际 {v_bad.returncode}: {v_bad.stdout}"

    # 恢复后篡改表哈希摘要 → rc=3（strict_hash 专门拦截表级篡改）
    snap_path.write_bytes(orig_snap)
    obj2 = json.loads(orig_snap.decode("utf-8"))
    t_key = next(iter(obj2["table_sha256"]))
    obj2["table_sha256"][t_key] = "0" * 64
    snap_path.write_text(json.dumps(obj2, ensure_ascii=False), encoding="utf-8")
    assert _run_cli("verify", "--input-dir", str(d_ens)).returncode == 3
    snap_path.write_bytes(orig_snap)

    # 缺失 config.json → rc=1（输入文件缺失）
    cfg_path = d_ens / "config.json"
    cfg_orig = cfg_path.read_bytes()
    cfg_path.unlink()
    v_miss = _run_cli("verify", "--input-dir", str(d_ens))
    assert v_miss.returncode == 1, f"缺失 config.json 应返回退出码 1，实际 {v_miss.returncode}"
    cfg_path.write_bytes(cfg_orig)

    # 参数不合法（load.enabled=True 触发向量引擎边界拒绝）→ rc=2
    cfg_load = SimulationConfig.from_json(cfg_orig.decode("utf-8")).clone_with(load={"enabled": True})
    cfg_load_path = tmp_path / "cfg_load_true.json"
    cfg_load_path.write_text(cfg_load.to_json(), encoding="utf-8")
    cp_err = _run_cli("ensemble", "--config", str(cfg_load_path), "--samples", "500", "--ref-check-samples", "4", "-o", str(tmp_path / "should_fail"))
    assert cp_err.returncode == 2, f"load.enabled=True 应参数拒绝返回退出码 2，实际 {cp_err.returncode}: {cp_err.stderr}"

    # tcopula 精简双方案、关闭扩容（--no-resolution）端到端
    d_tc = tmp_path / "tc_out"
    cp_tc = _run_cli(
        "tcopula", "--samples", "1000", "--schemes", "independent,t_df2_5", "--no-resolution", "-o", str(d_tc)
    )
    assert cp_tc.returncode == 0, cp_tc.stderr[-1500:]
    assert _run_cli("verify", "--input-dir", str(d_tc)).returncode == 0


def test_cli_cvar_bid_end_to_end_verify(tmp_path: Path) -> None:
    """CLI cvar-bid 小场景 MILP 端到端导出、CSV 与快照 verify 全通。"""
    d_cb = tmp_path / "cb_out"
    cp = _run_cli(
        "cvar-bid",
        "--train-scenarios", "8",
        "--oos-scenarios", "6",
        "--tail-alpha", "0.25",
        "--w-grid", "0,1",
        "--time-limit", "20",
        "-o", str(d_cb),
    )
    assert cp.returncode == 0, cp.stderr[-1500:]
    assert (d_cb / V060_SNAPSHOT_FILENAME).is_file()
    frontier_csv = "cvar_bid_frontier.csv"
    assert frontier_csv in V060_CSV_FILENAMES["cvar_bid"].values()
    df_front = pd.read_csv(d_cb / frontier_csv, encoding="utf-8-sig")
    assert not df_front.empty and "样本外尾部平均净收益(元)" in df_front.columns

    v = _run_cli("verify", "--input-dir", str(d_cb))
    assert v.returncode == 0, v.stdout + v.stderr

    wb = openpyxl.load_workbook(d_cb / "report.xlsx", read_only=True)
    assert "Mean-CVaR有效前沿" in wb.sheetnames
    wb.close()


def test_v060_auto_tables_deterministic_and_figures(base_cfg: SimulationConfig) -> None:
    """新增 6 个自动表全部注册在 compute_auto_tables、连续两次生成逐字符一致且不含墙钟秒数项；模块 21/22 图对象可正常构建。"""
    import inspect
    src_auto = inspect.getsource(rt.compute_auto_tables)
    expected_tags = [
        "AUTO_ENSEMBLE_RECONCILIATION",
        "AUTO_ENSEMBLE_RISK",
        "AUTO_TCOPULA_SCHEMES",
        "AUTO_TCOPULA_TAIL_DEP",
        "AUTO_CVAR_RESOLUTION",
        "AUTO_CVAR_BID_FRONTIER",
    ]
    for tag in expected_tags:
        assert tag in src_auto, f"compute_auto_tables 缺少自动表注册 {tag}"
    # 用轻量参数快速验证服务层同参确定性（完整 get_v060_table_inputs 由 readme_consistency 测试做逐字比对）
    o1 = {"n_samples": 800, "seed": 99, "ref_check_samples": 4}
    r1 = run_v060_module("ensemble", base_cfg, o1)
    r2 = run_v060_module("ensemble", base_cfg, o1)
    assert r1.summary["npv_mean"] == r2.summary["npv_mean"]
    assert r1.summary["npv_cvar95_tail_mean"] == r2.summary["npv_cvar95_tail_mean"]
    md1 = rt.build_ensemble_reconciliation_markdown(r1)
    md2 = rt.build_ensemble_reconciliation_markdown(r2)
    assert md1 == md2 and "|" in md1 and "对账结论" in md1
    md_r1 = rt.build_ensemble_risk_markdown(r1)
    assert "NPV" in md_r1 and "|" in md_r1
    fig40 = fast_ensemble_dashboard_figure(r1, discount_rate=float(base_cfg.financial.discount_rate))
    assert fig40 is not None and len(fig40.data) > 0

    t_opts = {"n_samples": 600, "seed": 5, "schemes": ["independent", "gaussian"], "tail_q_levels": [0.1], "include_resolution": False}
    t_res = run_v060_module("tcopula", base_cfg, t_opts)
    fig41 = tcopula_tail_figure(t_res)
    assert fig41 is not None and len(fig41.data) > 0


def test_streamlit_tab11_three_panels_and_collect_apptest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Streamlit 第 11 页：11 个顶层 Tab、三子面板实跑无异常，导出收集只读缓存不偷跑且严格匹配配置。"""
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=240).run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 11
    assert "v0.6" in at.tabs[10].label

    # 面板 1 默认自动实跑 N=50,000 与原版 10 项指标对账 PASS
    md_all = "\n".join(m.value for m in at.markdown)
    alert_all = "\n".join(a.value for a in at.success)
    assert "核心结果锚点" in md_all
    assert "10 项指标对账全部 PASS" in alert_all
    assert list(at.radio(key="v6_view_selector").options) == list(VIEW_OPTIONS)

    # 面板 2 快算档渲染与百万扩容卡（默认自动运行精简扩容网格）
    at.radio(key="v6_view_selector").set_value(VIEW_OPTIONS[1]).run(timeout=240)
    assert not at.exception, [e.value for e in at.exception]
    hdr_tc = "\n".join(h.value for h in at.header) + "\n" + "\n".join(h.value for h in at.subheader)
    warn_tc = "\n".join(w.value for w in at.warning)
    assert "模块 22" in hdr_tc or "Student-t" in hdr_tc
    assert "尾部共振效应" in warn_tc
    # 快算档默认网格最大 N=10,000（不触发百万专属横幅），验证共振告警与扩容明细表已渲染
    assert len(at.dataframe) > 0

    # 面板 3 点击按钮触发 MILP 快算并自检通过
    at.radio(key="v6_view_selector").set_value(VIEW_OPTIONS[2]).run(timeout=120)
    assert not at.exception, [e.value for e in at.exception]
    btn = next(b for b in at.button if b.key == "v6_cb_run_btn")
    btn.click().run(timeout=180)
    assert not at.exception, [e.value for e in at.exception]
    succ_cb = "\n".join(s.value for s in at.success)
    assert "MILP 物理与结算铁律自检通过" in succ_cb

    # collect_v060_export_tables 只读 session_state 缓存：当前 config_json 匹配时返回 v6 前缀表
    keys_present = [k for k in ("v6_ens_done", "v6_tc_done", "v6_cb_done") if k in at.session_state]
    assert "v6_ens_done" in keys_present and "v6_cb_done" in keys_present
    fake_state = {k: at.session_state[k] for k in keys_present}
    cfg_json_used = fake_state["v6_ens_done"]["config_json"]
    monkeypatch.setattr(st, "session_state", fake_state)
    out_tables = collect_v060_export_tables(cfg_json_used)
    assert isinstance(out_tables, dict) and out_tables, "已运行子面板在配置一致时必须合并出扩展表"
    for tname in out_tables:
        assert tname.startswith("v6") and len(tname) <= 31, f"主导出合并表名不合规: {tname}"
    # 配置不匹配时直接返回空 dict，绝不触发重跑
    assert collect_v060_export_tables('{"different_config": true}') == {}
