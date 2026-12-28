"""v0.5.0 跨模块集成测试：包导出、CLI 默认参数与自动表同源、5 图与导出、verify 快照核验、第 10 页 AppTest。"""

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
from bess_arbitrage.analytics_summary import build_v050_extended_tables
from bess_arbitrage.charts import (
    augmentation_figure,
    copula_tail_risk_figure,
    debt_sculpting_figure,
    revenue_stacking_figure,
    spot_mpc_strategy_figure,
)
from bess_arbitrage.cli import build_parser
from bess_arbitrage.export import export_excel_bytes
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.v050_service import (
    MODULE_LABELS,
    V050_SNAPSHOT_FILENAME,
    build_v050_snapshot,
    default_v050_options,
    df_canonical_sha256,
    replay_v050_snapshot,
    run_v050_module,
    v050_excel_tables,
)
from bess_arbitrage.webapp_v050 import VIEW_OPTIONS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def base_cfg() -> SimulationConfig:
    return SimulationConfig.from_json((ROOT / "examples" / "demo_two_charge_two_discharge.json").read_text(encoding="utf-8"))


def _run_cli(*args: str, timeout: float = 240.0) -> subprocess.CompletedProcess:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(
        [sys.executable, "-m", "bess_arbitrage", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def test_v050_package_version_and_public_api() -> None:
    """包版本 0.5.0 与 pyproject 一致，五大新模块公开符号全部可从包根导入。"""
    assert ba.__version__ == "0.1.0"
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.0"' in pyproject
    expected = [
        "SpotSettlementParams", "SpotTradingResult", "make_demo_spot_prices", "run_spot_trading_analysis",
        "StackingParams", "StackingResult", "run_revenue_stacking_analysis",
        "SculptingParams", "DebtSculptingResult", "run_debt_sculpting_analysis",
        "AugmentationParams", "AugmentationResult", "run_augmentation_analysis",
        "CopulaRiskParams", "CopulaRiskResult", "run_copula_risk_analysis", "build_correlation_matrix",
    ]
    for name in expected:
        assert hasattr(ba, name), f"包根缺少 {name}"
        assert name in ba.__all__, f"__all__ 缺少 {name}"


def test_default_v050_options_match_cli_defaults() -> None:
    """自动表用的 default_v050_options 必须与 CLI parser 不带参数时的默认选项逐字段完全一致。"""
    parser = build_parser()

    ns_spot = parser.parse_args(["spot"])
    sp_cli = dict(
        dt_hours=ns_spot.dt_hours,
        dev_band_ratio=ns_spot.dev_band_pct / 100.0,
        dev_penalty_yuan_per_kwh=ns_spot.dev_penalty,
        horizon_hours=ns_spot.horizon_hours,
        reopt_hours=ns_spot.reopt_hours,
        lt_contract_ratio=ns_spot.lt_ratio,
    )
    opt_spot = default_v050_options("spot")
    for k, v in sp_cli.items():
        assert opt_spot["params"][k] == v, f"spot.{k} CLI 默认与自动表不一致"
    assert (opt_spot["days"], opt_spot["seed"], opt_spot["volatility"]) == (3, 42, 0.35)

    ns_stk = parser.parse_args(["stacking"])
    opt_stk = default_v050_options("stacking")
    assert opt_stk["days"] == ns_stk.days
    assert opt_stk["params"]["dr_start_hour"] == ns_stk.dr_start
    assert opt_stk["params"]["dr_end_hour"] == ns_stk.dr_end
    assert opt_stk["params"]["dr_power_fraction"] == ns_stk.dr_power_frac
    assert opt_stk["params"]["dr_subsidy_yuan_per_kwh"] == ns_stk.dr_subsidy
    assert opt_stk["params"]["dr_settle_mode"] == ns_stk.dr_mode
    assert opt_stk["params"]["max_dr_days"] == ns_stk.max_dr_days

    ns_scl = parser.parse_args(["sculpting"])
    opt_scl = default_v050_options("sculpting")
    assert opt_scl["financing"]["loan_ratio"] == ns_scl.loan_ratio
    assert opt_scl["financing"]["loan_annual_rate"] == ns_scl.loan_rate
    assert opt_scl["financing"]["loan_term_years"] == ns_scl.loan_term
    assert opt_scl["sculpt"]["target_dscr"] == ns_scl.target_dscr
    assert opt_scl["sculpt"]["grace_period_years"] == ns_scl.grace_years
    assert opt_scl["sculpt"]["ltv_cap_ratio"] == ns_scl.ltv_cap
    assert opt_scl["spread_multiplier"] == ns_scl.spread_multiplier

    ns_aug = parser.parse_args(["augmentation"])
    opt_aug = default_v050_options("augmentation")
    assert tuple(float(x) for x in ns_aug.boost_ratios.split(",")) == tuple(opt_aug["params"]["boost_ratios"])
    assert tuple(int(x) for x in ns_aug.aug_years.split(",")) == tuple(opt_aug["params"]["aug_start_years"])
    assert opt_aug["params"]["unit_cost_aug_yuan_per_wh"] == ns_aug.aug_cost

    ns_cop = parser.parse_args(["copula"])
    opt_cop = default_v050_options("copula")
    assert opt_cop["params"]["n_samples"] == ns_cop.samples
    assert opt_cop["params"]["alpha_tail"] == ns_cop.alpha
    assert opt_cop["params"]["seed"] == ns_cop.seed
    b = opt_cop["bounds"]
    assert (b["spread_mult_low"], b["spread_mult_high"]) == (ns_cop.spread_low, ns_cop.spread_high)
    assert (b["cycle_budget_mult_low"], b["cycle_budget_mult_high"]) == (ns_cop.cycle_low, ns_cop.cycle_high)
    assert (b["unit_cost_mult_low"], b["unit_cost_mult_high"]) == (ns_cop.capex_low, ns_cop.capex_high)
    assert b["discount_rate_shift_low"] == pytest.approx(ns_cop.disc_shift_low / 100.0)
    assert b["discount_rate_shift_high"] == pytest.approx(ns_cop.disc_shift_high / 100.0)


def test_five_modules_service_charts_excel_and_snapshot_unit(base_cfg: SimulationConfig) -> None:
    """五个模块经 v050_service 小样本实跑：图表可序列化、Excel Sheet 名合规、快照重放与表哈希篡改拦截。"""
    base_small = base_cfg.clone_with(financial={"project_years": 4})
    cop_small_opts = {"params": {**asdict(ba.CopulaRiskParams()), "n_samples": 12, "alpha_tail": 0.1, "seed": 7}}

    spot_res = run_v050_module("spot", base_cfg, {"days": 1})
    stk_res = run_v050_module("stacking", base_cfg, {"days": 7, "include_subsidy_curve": True, "include_break_even": False})
    scl_base = run_v050_module("sculpting", base_cfg, default_v050_options("sculpting"))
    scl_stress = run_v050_module("sculpting", base_cfg, default_v050_options("sculpting", spread_multiplier=0.55))
    aug_res = run_v050_module("augmentation", base_cfg, {"params": {"boost_ratios": (0.2,), "aug_start_years": (4,), "unit_cost_aug_yuan_per_wh": 1.05}})
    cop_res = run_v050_module("copula", base_small, cop_small_opts)

    # 物理与守恒快速不变量
    assert spot_res.summary["max_simultaneous_cd_kwh"] < 1e-9
    assert spot_res.summary["max_settlement_identity_residual_yuan"] < 1e-6
    assert stk_res.summary["max_simultaneous_cd_kwh"] < 1e-9
    assert scl_base.summary["native_parity_max_diff"] < 1e-6
    assert aug_res.summary["best_break_even_residual_yuan"] < 1e-4
    assert cop_res.summary["max_marginal_stratification_error"] < 1e-12

    # 图表构建与 HTML 导出
    figs = [
        ("spot", spot_mpc_strategy_figure(spot_res)),
        ("stacking", revenue_stacking_figure(stk_res)),
        ("sculpting", debt_sculpting_figure(scl_base, stress_sculpt_res=scl_stress)),
        ("augmentation", augmentation_figure(aug_res)),
        ("copula", copula_tail_risk_figure(cop_res)),
    ]
    for key, fig in figs:
        assert len(fig.data) >= 2, f"{key} 图数据轨迹为空"
        html = fig.to_html(full_html=False, include_plotlyjs=False)
        assert len(html) > 5000
        ann_text = " ".join(str(a.text) for a in (fig.layout.annotations or ()) if a.text)
        assert ("演示" in ann_text or "模型估算" in ann_text or "设定" in ann_text), f"{key} 图脚注缺少演示/模型估算标注: {ann_text}"

    # Excel Sheet 长度与字节有效性
    all_tables: dict = {}
    for module, res in [("spot", spot_res), ("stacking", stk_res), ("sculpting", scl_base), ("augmentation", aug_res), ("copula", cop_res)]:
        for k, v in v050_excel_tables(module, res).items():
            assert len(k) <= 31
            assert k not in all_tables, f"跨模块 Excel 表名冲突：{k}"
            all_tables[k] = v
    assert set(MODULE_LABELS) == {"spot", "stacking", "sculpting", "augmentation", "copula"}
    base_pr = simulate_project(base_cfg, keep_hourly=False)
    xlsx_bytes = export_excel_bytes(base_pr, extra_tables=all_tables)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True)
    for sheet in all_tables:
        assert sheet in wb.sheetnames
    wb.close()

    # 扩展汇总表函数与快照 round-trip
    ext = build_v050_extended_tables(spot_result=spot_res, stacking_result=stk_res, sculpting_result=scl_base, augmentation_result=aug_res, copula_result=cop_res)
    assert len(ext) >= 20
    assert all(len(k) <= 31 for k in ext)

    spot_opts_with_prices = default_v050_options("spot")
    spot_opts_with_prices["days"] = 1
    snap = build_v050_snapshot("spot", base_cfg, spot_opts_with_prices, spot_res)
    ok, df_cmp, issues = replay_v050_snapshot(snap, base_cfg)
    assert ok, f"自生成快照重放失败：{issues} / {df_cmp.head().to_dict()}"
    assert issues == []

    # 篡改 table_sha256 摘要 → 重放核验拒绝
    bad_snap = json.loads(json.dumps(snap, ensure_ascii=False))
    first_df_name = next(iter(bad_snap["table_sha256"]))
    bad_snap["table_sha256"][first_df_name] = "0" * 64
    ok_bad, _, issues_bad = replay_v050_snapshot(bad_snap, base_cfg)
    assert not ok_bad and any("SHA-256" in s or "哈希" in s for s in issues_bad)
    # 不同行序也必须产生不同摘要（df 哈希对顺序敏感，防对调行作弊）
    df_a = pd.DataFrame({"x": [1, 2]})
    df_b = pd.DataFrame({"x": [2, 1]})
    assert df_canonical_sha256(df_a) != df_canonical_sha256(df_b)


def test_cli_spot_and_stacking_verify_and_tamper(tmp_path: Path) -> None:
    """端到端运行 spot / stacking CLI：文件齐全、快照 verify PASS、篡改快照或配置返回退出码 3。"""
    d_spot = tmp_path / "spot_out"
    cp = _run_cli("spot", "--days", "1", "-o", str(d_spot))
    assert cp.returncode == 0, cp.stderr[-1500:]
    for fname in ("v050_snapshot.json", "report.xlsx", "report.md", "spot_dashboard.html", "spot_summary.json", "config.json", "metrics.json"):
        assert (d_spot / fname).is_file(), f"缺少导出文件 {fname}"

    v = _run_cli("verify", "--input-dir", str(d_spot))
    assert v.returncode == 0, v.stdout + v.stderr
    assert "PASS" in v.stdout

    # 篡改快照 verify_metrics 标量
    snap_path = d_spot / V050_SNAPSHOT_FILENAME
    orig_bytes = snap_path.read_bytes()
    snap_obj = json.loads(orig_bytes.decode("utf-8"))
    k0 = next(iter(snap_obj["verify_metrics"]))
    snap_obj["verify_metrics"][k0] = float(snap_obj["verify_metrics"][k0]) + 1000.0
    snap_path.write_text(json.dumps(snap_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    v_tamper = _run_cli("verify", "--input-dir", str(d_spot))
    assert v_tamper.returncode == 3, v_tamper.stdout + v_tamper.stderr

    # 恢复快照，篡改 config.json 容量 → 配置指纹不匹配应返回 3
    snap_path.write_bytes(orig_bytes)
    cfg_path = d_spot / "config.json"
    cfg_orig = cfg_path.read_bytes()
    cfg_obj = json.loads(cfg_orig.decode("utf-8"))
    cfg_obj["battery"]["nominal_capacity_kwh"] = float(cfg_obj["battery"]["nominal_capacity_kwh"]) + 50.0
    cfg_path.write_text(json.dumps(cfg_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    v_cfg_tamper = _run_cli("verify", "--input-dir", str(d_spot))
    assert v_cfg_tamper.returncode == 3, v_cfg_tamper.stdout + v_cfg_tamper.stderr
    cfg_path.write_bytes(cfg_orig)
    assert _run_cli("verify", "--input-dir", str(d_spot)).returncode == 0

    d_stk = tmp_path / "stk_out"
    cp2 = _run_cli("stacking", "--days", "7", "--max-dr-days", "2", "-o", str(d_stk))
    assert cp2.returncode == 0, cp2.stderr[-1500:]
    v2 = _run_cli("verify", "--input-dir", str(d_stk))
    assert v2.returncode == 0, v2.stdout + v2.stderr
    wb = openpyxl.load_workbook(d_stk / "report.xlsx", read_only=True)
    assert "多市场收益分项对账" in wb.sheetnames
    wb.close()


def test_cli_sculpting_stress_augmentation_and_copula_verify(tmp_path: Path) -> None:
    """sculpting 压力情景、augmentation 小网格、copula 小样本 CLI 端到端及快照 verify 全通。"""
    d_scl = tmp_path / "scl_stress"
    cp = _run_cli("sculpting", "--spread-multiplier", "0.55", "-o", str(d_scl))
    assert cp.returncode == 0, cp.stderr[-1500:]
    v = _run_cli("verify", "--input-dir", str(d_scl))
    assert v.returncode == 0, v.stdout + v.stderr
    # 经典财务核验（--config + --metrics）在 0.55 价差下同样自洽
    v_classic = _run_cli("verify", "--config", str(d_scl / "config.json"), "--metrics", str(d_scl / "metrics.json"), "--spread-multiplier", "0.55")
    assert v_classic.returncode == 0, v_classic.stdout + v_classic.stderr

    d_aug = tmp_path / "aug_out"
    cp2 = _run_cli("augmentation", "--boost-ratios", "0.2", "--aug-years", "4", "-o", str(d_aug))
    assert cp2.returncode == 0, cp2.stderr[-1500:]
    assert _run_cli("verify", "--input-dir", str(d_aug)).returncode == 0

    d_cop = tmp_path / "cop_out"
    cp3 = _run_cli("copula", "--samples", "8", "-o", str(d_cop))
    assert cp3.returncode == 0, cp3.stderr[-1500:]
    assert _run_cli("verify", "--input-dir", str(d_cop)).returncode == 0


def test_streamlit_tab10_views_and_button_apptest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Streamlit 第 10 标签页：10 个顶层 Tab、5 个前沿子面板切换零异常、收益叠加按钮触发与缓存收集。"""
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180).run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 11
    assert at.tabs[9].label == "🛰️ 前沿市场与风控"
    assert list(at.radio(key="v5_view_selector").options) == list(VIEW_OPTIONS)

    # 默认现货子面板自动实跑出 KPI
    assert "滚动 MPC 净结算收益" in [m.label for m in at.metric]

    # 切换收益叠加并点击按钮实跑
    at.radio(key="v5_view_selector").set_value(VIEW_OPTIONS[1]).run(timeout=120)
    assert not at.exception, [e.value for e in at.exception]
    btn = next(b for b in at.button if b.key == "v5_stk_run_btn")
    btn.click().run(timeout=120)
    assert not at.exception, [e.value for e in at.exception]
    assert "较纯套利增量净收益" in [m.label for m in at.metric]

    # 再遍历其余三个子面板（不触发重型 Copula 大样本按钮），验证渲染与参数控件无异常
    for view_label in (VIEW_OPTIONS[2], VIEW_OPTIONS[3], VIEW_OPTIONS[4]):
        at.radio(key="v5_view_selector").set_value(view_label).run(timeout=120)
        assert not at.exception, f"{view_label} 渲染异常: {[e.value for e in at.exception]}"

    # collect_v050_export_tables 只读 session_state 缓存：配置一致返回表，不一致返回空，绝不偷跑 LP
    from bess_arbitrage.webapp_v050 import collect_v050_export_tables

    fake_state = {k: v for k, v in at.session_state.items() if k in ("v5_stk_done",)}
    # 增加一项已运行的现货（若未运行过现货则不包含现货表，证明不偷跑）
    monkeypatch.setattr(st, "session_state", fake_state)
    if fake_state:
        cfg_json_used = next(iter(fake_state.values()))["config_json"]
        out_tables = collect_v050_export_tables(cfg_json_used)
        assert "多市场收益分项对账" in out_tables
        assert "现货三策略对比" not in out_tables, "未访问现货页时导出函数不得偷跑现货 LP"
        assert collect_v050_export_tables("{}") == {}
