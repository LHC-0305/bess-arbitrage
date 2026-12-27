"""导出文件读回验证、图表构造、状态映射与 CLI 子命令测试。"""

import io
import json
from datetime import date
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd
import plotly.graph_objects as go
import pytest

from bess_arbitrage.charts import (
    cashflow_figure,
    daily_dispatch_figure,
    heatmap_figure,
    one_way_sensitivity_figure,
    seasonal_power_heatmap_figure,
    tariff_preview_figure,
    yearly_degradation_figure,
)
from bess_arbitrage.cli import main
from bess_arbitrage.export import (
    DISCLAIMER_TEXT,
    build_markdown_report,
    config_to_json_bytes,
    export_excel_bytes,
    export_hourly_csv,
    export_yearly_csv,
)
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.sensitivity import one_way_sensitivity
from bess_arbitrage.ui_state import config_from_state, state_from_config

ROOT = Path(__file__).resolve().parents[1]


def test_excel_export_readable_and_complete(preset1_lp_result):
    tbl = one_way_sensitivity(preset1_lp_result.config, "unit_cost", [0.9, 1.2])
    data = export_excel_bytes(
        preset1_lp_result,
        sensitivity_tables={"unit_cost": tbl},
        hourly_year=1,
    )
    wb = openpyxl.load_workbook(io.BytesIO(data), read_only=False)
    names = set(wb.sheetnames)
    required = {
        "测算摘要",
        "参数配置",
        "电价时段规则",
        "年度经济测算",
        "现金流与折现",
        "逐时仿真明细",
        "敏感性_unit_cost",
    }
    assert required.issubset(names), f"缺少工作表：{required - names}"

    ws_sum = wb["测算摘要"]
    assert ws_sum["A2"].value is not None and "电价来源说明" in str(ws_sum["A2"].value)
    assert DISCLAIMER_TEXT in str(ws_sum["A3"].value)

    ws_hourly = wb["逐时仿真明细"]
    assert ws_hourly.max_row == 8760 + 1  # 1 行表头 + 8760 行数据
    assert ws_hourly.max_column == len(preset1_lp_result.hourly(1).columns) + 1  # 含时间戳列


def test_csv_exports_parseable(preset1_lp_result):
    raw_h = export_hourly_csv(preset1_lp_result, year=1)
    assert raw_h.startswith(b"\xef\xbb\xbf")
    df_h = pd.read_csv(io.BytesIO(raw_h), encoding="utf-8-sig")
    assert len(df_h) == 8760
    assert "充电量_电网侧(kWh)" in df_h.columns

    raw_y = export_yearly_csv(preset1_lp_result)
    df_y = pd.read_csv(io.BytesIO(raw_y), encoding="utf-8-sig")
    assert len(df_y) == len(preset1_lp_result.yearly)


def test_markdown_report_contains_disclaimer_and_metrics(preset1_lp_result):
    md = build_markdown_report(preset1_lp_result)
    assert DISCLAIMER_TEXT in md
    assert preset1_lp_result.config.tariff_source_note in md
    assert "IRR" in md and "NPV" in md
    assert "口径说明" in md


def test_config_json_bytes_roundtrip(preset1_config):
    raw = config_to_json_bytes(preset1_config)
    cfg = SimulationConfig.from_json(raw.decode("utf-8"))
    assert cfg.to_dict() == preset1_config.to_dict()


def test_ui_state_roundtrip(preset1_config):
    state = state_from_config(preset1_config)
    back = config_from_state(state)
    assert back.battery.nominal_capacity_kwh == preset1_config.battery.nominal_capacity_kwh
    assert back.battery.round_trip_efficiency == pytest.approx(
        preset1_config.battery.round_trip_efficiency
    )
    assert back.battery.min_soc == pytest.approx(preset1_config.battery.min_soc)
    assert back.financial.unit_cost_yuan_per_wh == pytest.approx(
        preset1_config.financial.unit_cost_yuan_per_wh
    )
    assert back.tariff_rules == preset1_config.tariff_rules
    assert back.tariff_source_note == preset1_config.tariff_source_note


def test_charts_construct_valid_figures(preset1_lp_result):
    cfg = preset1_lp_result.config
    intervals = preset1_lp_result.hourly(1)
    figs = [
        tariff_preview_figure(preset1_lp_result.base_tariff),
        cashflow_figure(preset1_lp_result),
        yearly_degradation_figure(preset1_lp_result),
        daily_dispatch_figure(
            intervals,
            date(2025, 1, 1),
            cfg.battery.min_soc,
            cfg.battery.max_soc,
        ),
        daily_dispatch_figure(
            intervals,
            date(2025, 1, 5),
            cfg.battery.min_soc,
            cfg.battery.max_soc,
        ),
        seasonal_power_heatmap_figure(intervals, kind="charge"),
        seasonal_power_heatmap_figure(intervals, kind="discharge"),
    ]
    tbl = one_way_sensitivity(cfg, "unit_cost", [0.9, 1.05, 1.2])
    figs.append(one_way_sensitivity_figure(tbl, "unit_cost", "irr"))

    piv = pd.DataFrame(
        [[0.08, 0.12], [np.nan, 0.15]],
        index=[0.8, 1.0],
        columns=[0.9, 1.1],
    )
    figs.append(heatmap_figure(piv, "行因素", "列因素", "irr"))

    for fig in figs:
        assert isinstance(fig, go.Figure)
        assert len(fig.data) > 0
        fig.to_dict()


def test_cli_presets_init_run_sensitivity(tmp_path, capsys):
    rc = main(["presets"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "two_charge_two_discharge" in out

    init_file = tmp_path / "cfg.json"
    assert (
        main(
            [
                "init",
                "--preset",
                "cross_midnight_single_cycle",
                "--output",
                str(init_file),
            ]
        )
        == 0
    )
    assert init_file.exists()
    assert (
        main(
            [
                "init",
                "--preset",
                "cross_midnight_single_cycle",
                "--output",
                str(init_file),
            ]
        )
        == 2
    )
    assert (
        main(
            [
                "init",
                "--preset",
                "cross_midnight_single_cycle",
                "--output",
                str(init_file),
                "--force",
            ]
        )
        == 0
    )

    hand_json = ROOT / "examples" / "hand_check_case.json"
    out_dir = tmp_path / "run_out"
    rc = main(
        ["run", "--config", str(hand_json), "--output-dir", str(out_dir), "--sensitivity"]
    )
    assert rc == 0
    for fname in (
        "report.xlsx",
        "report.md",
        "config.json",
        "metrics.json",
        "yearly_cashflow.csv",
        "hourly_year_1.csv",
        "sensitivity_spread.csv",
        "sensitivity_unit_cost.csv",
        "sensitivity_degradation.csv",
    ):
        assert (out_dir / fname).exists(), f"缺少输出文件 {fname}"
    m = json.loads((out_dir / "metrics.json").read_text(encoding="utf-8"))
    assert m["irr"] == pytest.approx(0.3359, rel=1e-9)

    sens_file = tmp_path / "sens_out" / "uc.csv"
    rc = main(
        [
            "sensitivity",
            "--preset",
            "cross_midnight_single_cycle",
            "--factor",
            "unit_cost",
            "--values",
            "0.8,0.85,0.95",
            "--output",
            str(sens_file),
        ]
    )
    assert rc == 0
    assert sens_file.exists()
    df_s = pd.read_csv(sens_file, encoding="utf-8-sig")
    assert df_s["value"].tolist() == [0.8, 0.85, 0.95]

    assert (
        main(
            [
                "run",
                "--config",
                str(tmp_path / "missing.json"),
                "--output-dir",
                str(tmp_path / "x"),
            ]
        )
        == 2
    )
    err = capsys.readouterr().err
    assert "错误" in err
