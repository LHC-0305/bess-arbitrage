"""v0.4.0 跨模块集成测试：公开 API、图表、Excel/HTML 导出、CLI 端到端与 verify 快照核验、Streamlit 第 9 页。"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import plotly.graph_objects as go
import pytest
from streamlit.testing.v1 import AppTest

import bess_arbitrage as ba
from bess_arbitrage.analytics_summary import build_v040_extended_tables
from bess_arbitrage.charts import (
    capacity_power_2d_sizing_figure,
    emc_dual_party_figure,
    holiday_calendar_profile_figure,
    uncertainty_risk_dashboard_figure,
    vat_grace_analysis_figure,
)
from bess_arbitrage.cli import main as cli_main
from bess_arbitrage.emc import compute_emc_analysis, default_emc_contract_suite
from bess_arbitrage.export import export_excel_bytes
from bess_arbitrage.financing import FinancingParams
from bess_arbitrage.html_report import build_html_report
from bess_arbitrage.market_calendar import (
    parse_holiday_groups_text,
    parse_monthly_base_price_table,
    parse_monthly_floats_text,
    run_monthly_policy_calendar_simulation,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tax_vat import VATTaxParams, compute_vat_tax_report
from bess_arbitrage.uncertainty import run_uncertainty_analysis
from bess_arbitrage.webapp_v040 import df_to_csv_utf8_bytes, format_display_df

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def base_res() -> ba.ProjectResult:
    cfg = ba.get_preset("two_charge_two_discharge").to_config()
    return simulate_project(cfg, keep_hourly=True)


@pytest.fixture(scope="module")
def day_res() -> ba.ProjectResult:
    return simulate_project(build_combo_config("daytime_demand"), keep_hourly=True)


@pytest.fixture(scope="module")
def small_2d() -> ba.TwoDimensionalSizingResult:
    cfg = ba.get_preset("two_charge_two_discharge").to_config()
    cp = ba.anchor_power_capex_to_config(
        cfg, pcs_unit_cost_yuan_per_w=0.22, fixed_station_cost_yuan=150_000.0
    )
    return ba.scan_capacity_power_grid(
        cfg,
        capacities_kwh=[1000.0, 2000.0],
        powers_kw=[500.0, 750.0],
        cost_params=cp,
        max_workers=2,
    )


@pytest.fixture(scope="module")
def small_unc() -> ba.UncertaintyAnalysisResult:
    cfg = ba.get_preset("two_charge_two_discharge").to_config()
    return run_uncertainty_analysis(
        cfg,
        n_samples=6,
        seed=11,
        financing_params=FinancingParams(),
        include_stress=True,
        max_workers=2,
    )


@pytest.fixture(scope="module")
def small_cal() -> ba.MarketCalendarSimulationResult:
    cfg = ba.get_preset("two_charge_two_discharge").to_config()
    return run_monthly_policy_calendar_simulation(
        cfg,
        "js_2024_574",
        [0.60] * 12,
        [0.10] * 12,
        holiday_groups={"春节": ["2025-01-28", "2025-01-29"]},
        keep_hourly=True,
        max_workers=2,
    )


def test_v040_public_api_and_version() -> None:
    assert tuple(int(p) for p in ba.__version__.split(".")[:2]) >= (
        0,
        1,
    )  # v0.1.x 公开 API 在当前版本规则下持续保留
    names = [
        "PowerCapexParams",
        "TwoDimensionalSizingResult",
        "anchor_power_capex_to_config",
        "scan_capacity_power_grid",
        "EMCContractParams",
        "EMCAnalysisResult",
        "compute_emc_analysis",
        "compute_emc_investor_financing",
        "compare_emc_contracts",
        "default_emc_contract_suite",
        "VATTaxParams",
        "VATTaxReport",
        "compute_vat_tax_report",
        "compare_vat_and_grace_scenarios",
        "RiskBounds",
        "UncertaintyAnalysisResult",
        "run_uncertainty_analysis",
        "MarketCalendarSimulationResult",
        "run_monthly_policy_calendar_simulation",
        "replay_market_calendar_simulation",
        "parse_monthly_base_price_table",
        "monthly_base_price_csv_template",
    ]
    for name in names:
        assert hasattr(ba, name), f"包根缺少公开 API：{name}"
        assert name in ba.__all__, f"{name} 未列入 __all__"


def test_v040_five_figures_traces_and_serialization(
    base_res, day_res, small_2d, small_unc, small_cal
) -> None:
    cp = ba.anchor_power_capex_to_config(
        base_res.config, pcs_unit_cost_yuan_per_w=0.22, fixed_station_cost_yuan=150_000.0
    )
    assert abs(cp.capex_yuan(1000.0, 500.0) - base_res.metrics["capex_total_yuan"]) < 1e-4

    vat_reports = {
        "off": compute_vat_tax_report(
            base_res, FinancingParams(), VATTaxParams(vat_enabled=False), grace_period_years=0
        ),
        "on": compute_vat_tax_report(
            base_res, FinancingParams(), VATTaxParams(), grace_period_years=0
        ),
        "g1": compute_vat_tax_report(
            base_res, FinancingParams(), VATTaxParams(), grace_period_years=1
        ),
    }
    emc = compute_emc_analysis(day_res, default_emc_contract_suite()[0])
    from bess_arbitrage.emc import compare_emc_contracts

    cmp_df = compare_emc_contracts(day_res, default_emc_contract_suite())

    figs = [
        capacity_power_2d_sizing_figure(small_2d),
        emc_dual_party_figure(emc, cmp_df),
        vat_grace_analysis_figure(vat_reports),
        uncertainty_risk_dashboard_figure(small_unc),
        holiday_calendar_profile_figure(small_cal),
    ]
    min_traces = [2, 4, 2, 7, 3]
    for f, min_t in zip(figs, min_traces, strict=True):
        assert isinstance(f, go.Figure)
        assert len(f.data) >= min_t
        txt = f.to_json()
        assert (
            len(txt) > 500
            and f.layout.title
            and f.layout.title.text
            and len(str(f.layout.title.text)) > 8
        )


def test_v040_extended_tables_excel_and_html(
    base_res, day_res, small_2d, small_unc, small_cal
) -> None:
    # 默认轻量模式：无负荷配置生成 2 张 VAT 表；开启负荷配置生成 5 张（2 VAT + 3 EMC）
    t_base = build_v040_extended_tables(base_res, financing_params=FinancingParams())
    assert set(t_base) == {"VAT与宽限期情景对比", "VAT留抵抵扣逐年明细"}
    t_day = build_v040_extended_tables(
        day_res,
        financing_params=FinancingParams(),
        sizing_2d_result=small_2d,
        uncertainty_result=small_unc,
        calendar_result=small_cal,
    )
    assert (
        "EMC合同模式对比" in t_day
        and "二维容量功率寻优" in t_day
        and "风险分位数统计" in t_day
        and "节假日覆盖审计表" in t_day
    )
    for k, df in t_day.items():
        assert len(k) <= 31 and isinstance(df, pd.DataFrame) and len(df) > 0

    xlsx = export_excel_bytes(day_res, extra_tables=t_day)
    wb = openpyxl.load_workbook(io.BytesIO(xlsx))
    for s in ("VAT与宽限期情景对比", "EMC合同模式对比", "二维容量功率寻优", "风险分位数统计"):
        assert s in wb.sheetnames, f"Excel 缺少 v0.4 扩展 Sheet：{s}"

    html_str = build_html_report(
        day_res,
        financing_report=ba.compute_financing_report(day_res, FinancingParams()),
        extra_tables={"VAT与宽限期情景对比": t_day["VAT与宽限期情景对比"]},
        extra_notes=["v0.4 集成测试附加说明"],
    )
    assert "VAT与宽限期情景对比" in html_str and "v0.4 集成测试附加说明" in html_str


def test_text_parsers_and_display_helpers_and_example_csvs() -> None:
    assert parse_monthly_floats_text(
        "0.61，0.62, 0.60 0.59;0.58,0.57,0.56,0.55,0.60,0.63,0.64,0.65"
    ) == pytest.approx([0.61, 0.62, 0.60, 0.59, 0.58, 0.57, 0.56, 0.55, 0.60, 0.63, 0.64, 0.65])
    with pytest.raises(ValueError, match="12"):
        parse_monthly_floats_text("0.6,0.6,0.6")
    with pytest.raises(ValueError, match="数值"):
        parse_monthly_floats_text("a,b,c,d,e,f,g,h,i,j,k,l")

    g = parse_holiday_groups_text("春节：2025-01-28, 2025-01-29\n\n五一: 2025-05-01")
    assert g == {"春节": ["2025-01-28", "2025-01-29"], "五一": ["2025-05-01"]}
    assert parse_holiday_groups_text("   \n") == {}
    with pytest.raises(ValueError, match="冒号"):
        parse_holiday_groups_text("春节 2025-01-28")

    # examples 中配套 CSV 直接可被核心解析器与 CLI 解析器读取
    b_df = parse_monthly_base_price_table(
        (ROOT / "examples" / "monthly_base_price_demo.csv").read_bytes()
    )
    assert len(b_df) == 12 and "演示" in b_df["数据来源说明"].iloc[0]
    hol_df = pd.read_csv(ROOT / "examples" / "holiday_dates_demo.csv")
    assert {"假期组", "日期"}.issubset(hol_df.columns) and len(hol_df) == 20
    assert hol_df["数据来源说明"].str.contains("演示").all()

    raw = pd.DataFrame({"IRR": [0.25, None], "DSCR": [1.85, np.nan], "备注": ["正常", None]})
    fmt = format_display_df(raw, pct_cols=("IRR",), nd2_cols=("DSCR",))
    assert (
        list(fmt["IRR"]) == ["25.00%", "—"]
        and list(fmt["DSCR"]) == ["1.85", "—"]
        and list(fmt["备注"]) == ["正常", "—"]
    )
    b = df_to_csv_utf8_bytes(raw)
    assert b.startswith(b"\xef\xbb\xbf")


def _run_cli_subprocess(args: list[str]) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    return subprocess.run(
        [sys.executable, "-m", "bess_arbitrage", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
    )


def test_cli_risk_end_to_end_and_verify(tmp_path: Path) -> None:
    out = tmp_path / "risk"
    p = _run_cli_subprocess(
        ["risk", "--samples", "4", "--seed", "5", "--no-stress", "-o", str(out)]
    )
    assert p.returncode == 0, f"risk 失败：\n{p.stdout}\n{p.stderr}"
    samples = pd.read_csv(out / "risk_samples.csv")
    assert len(samples) == 5 and int(samples["是否基准"].sum()) == 1
    for fname in (
        "risk_quantiles.csv",
        "risk_factors.csv",
        "risk_summary.json",
        "risk_dashboard.html",
        "report.xlsx",
        "report.md",
        "config.json",
        "metrics.json",
    ):
        assert (out / fname).is_file() and (out / fname).stat().st_size > 0, f"缺少导出文件 {fname}"
    html = (out / "risk_dashboard.html").read_text(encoding="utf-8")
    assert "plotly" in html.lower()

    v = _run_cli_subprocess(["verify", "--input-dir", str(out)])
    assert v.returncode == 0 and "PASS" in v.stdout, (
        f"risk 输出目录 verify 失败：\n{v.stdout}\n{v.stderr}"
    )


def test_cli_sizing_2d_end_to_end(tmp_path: Path) -> None:
    out = tmp_path / "sizing2d"
    p = _run_cli_subprocess(
        ["sizing", "--capacities", "1000,2000", "--powers", "500,750,1000", "-o", str(out)]
    )
    assert p.returncode == 0, f"sizing --powers 失败：\n{p.stdout}\n{p.stderr}"
    df = pd.read_csv(out / "sizing_2d_capacity_power.csv")
    assert len(df) == 6 and "PCS分离NPV(元)" in df.columns
    summary = json.loads((out / "sizing_2d_summary.json").read_text(encoding="utf-8"))
    assert "mismatch_npv_loss_yuan" in summary and summary["mismatch_npv_loss_yuan"] >= -1e-6
    wb = openpyxl.load_workbook(out / "sizing_2d_report.xlsx")
    assert "二维容量功率寻优" in wb.sheetnames


def test_cli_policies_calendar_snapshot_verify_and_tamper(tmp_path: Path) -> None:
    out = tmp_path / "cal_zj"
    p = _run_cli_subprocess(
        [
            "policies",
            "--key",
            "zj_2026_112",
            "--monthly-base-csv",
            str(ROOT / "examples" / "monthly_base_price_demo.csv"),
            "--holiday-csv",
            str(ROOT / "examples" / "holiday_dates_demo.csv"),
            "-o",
            str(out),
        ]
    )
    assert p.returncode == 0, f"policies 日历模式失败：\n{p.stdout}\n{p.stderr}"
    audit = pd.read_csv(out / "calendar_override_audit.csv")
    skipped = pd.read_csv(out / "calendar_skipped_dates.csv")
    # 演示 CSV 春节8天 + 五一5天 + 国庆7天共 20 天；浙江仅前三天覆盖 → 覆盖 3+3+3=9 天，跳过 5+2+4=11 天
    assert audit["覆盖日期"].nunique() == 9, f"覆盖天数异常：{len(audit)}"
    assert len(skipped) == 11, f"跳过天数异常：{len(skipped)}"
    assert (out / "calendar_snapshot.json").is_file() and (
        out / "calendar_base_config.json"
    ).is_file()

    v_ok = _run_cli_subprocess(["verify", "--input-dir", str(out)])
    assert v_ok.returncode == 0 and "PASS" in v_ok.stdout, (
        f"日历快照 verify 未通过：\n{v_ok.stdout}\n{v_ok.stderr}"
    )

    # 篡改 metrics.json 中 NPV 增加 1 万元，verify 必须返回退出码 3
    m = json.loads((out / "metrics.json").read_text(encoding="utf-8"))
    m["npv_yuan"] = float(m["npv_yuan"]) + 10_000.0
    (out / "metrics.json").write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    v_bad = _run_cli_subprocess(["verify", "--input-dir", str(out)])
    assert v_bad.returncode == 3 and "FAIL" in v_bad.stdout, f"篡改未被拦截：\n{v_bad.stdout}"


def test_cli_sd_holiday_guard_and_risk_bad_args_return_code_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli_main(
        [
            "policies",
            "--key",
            "sd_2026_68",
            "--holiday-text",
            "春节: 2025-01-28",
            "-o",
            str(tmp_path / "sd"),
        ]
    )
    captured = capsys.readouterr()
    assert rc == 2 and "无节假日深谷条款" in captured.err

    rc2 = cli_main(["risk", "--samples", "2", "-o", str(tmp_path / "bad_risk")])
    captured2 = capsys.readouterr()
    assert rc2 == 2 and "至少为 4" in captured2.err


def test_streamlit_tab9_switching_and_light_panels_apptest() -> None:
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=120).run()
    assert not at.exception
    assert len(at.tabs) == 11
    radio = at.radio(key="v4_view_selector")
    opts = list(radio.options)
    for label in (
        "📐 二维容量功率寻优",
        "🤝 EMC 双主体合同",
        "🧾 增值税留抵与宽限期",
        "🎲 风险量化与压力测试",
        "📅 月度基数与节假日历",
    ):
        assert label in opts
    # 初始默认即为二维子面板（轻量未运行态），控件就绪
    assert not at.exception

    at.radio(key="v4_view_selector").set_value("🧾 增值税留抵与宽限期").run()
    assert not at.exception
    eq_pool = [m.value for m in at.metric if m.label == "设备期初进项留抵池"]
    assert eq_pool == ["12.080 万元"], f"VAT 期初留抵卡片值异常：{eq_pool}"

    at.radio(key="v4_view_selector").set_value("🤝 EMC 双主体合同").run()
    assert not at.exception
    assert any("守恒对账通过" in s.value for s in at.success)
    at.radio(key="v4_emc_mode").set_value("fixed_rent").run()
    assert not at.exception
