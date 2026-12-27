"""能量守恒、功率约束、SOC 递推与现金流独立对账测试（逐行/逐年硬核验）。"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage.charts import (
    cashflow_figure,
    config_source_label,
    daily_dispatch_figure,
    strategy_compare_daily_figure,
    tornado_figure,
)
from bess_arbitrage.finance import npv
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.sensitivity import build_tornado_table, one_way_sensitivity
from bess_arbitrage.simulation import ProjectResult, simulate_project

EXAMPLES_DIR = Path(__file__).resolve().parents[1] / "examples"
EXAMPLE_FILES = [
    "demo_two_charge_two_discharge.json",
    "demo_cross_midnight.json",
    "demo_weekday_weekend.json",
    "hand_check_case.json",
]


def _load_config(name: str) -> SimulationConfig:
    return SimulationConfig.from_json((EXAMPLES_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def preset_results() -> dict[str, ProjectResult]:
    return {
        name: simulate_project(_load_config(name), keep_hourly=True)
        for name in EXAMPLE_FILES
    }


@pytest.mark.parametrize("fname", EXAMPLE_FILES)
def test_hourly_energy_balance_soc_recursion_and_bounds(fname: str) -> None:
    """逐行核验储能 SOC 动力学守恒：Δs_t = η_c·c_grid,t − d_grid,t/η_d，且 SOC 链条连续、不越界。"""
    cfg = _load_config(fname)
    b, f = cfg.battery, cfg.financial
    eta_c = b.charge_efficiency
    eta_d = b.discharge_efficiency
    res = simulate_project(cfg, keep_hourly=True)

    for year in range(1, res.metrics["operating_years_count"] + 1):
        df = res.hourly(year)
        assert len(df) > 0
        soh = (1.0 - b.annual_degradation_rate) ** (year - 1)
        avail = b.nominal_capacity_kwh * soh
        soc_min, soc_max = b.min_soc * avail, b.max_soc * avail

        soc_change_expected = (
            eta_c * df["charge_grid_kwh"].to_numpy()
            - df["discharge_grid_kwh"].to_numpy() / eta_d
        )
        soc_change_actual = df["soc_kwh"].to_numpy() - df["soc_start_kwh"].to_numpy()
        np.testing.assert_allclose(soc_change_actual, soc_change_expected, atol=1e-7, rtol=0)

        # 相邻小时末 SOC 必须等于下一小时初 SOC（无凭空电量跳变）
        np.testing.assert_allclose(
            df["soc_kwh"].to_numpy()[:-1],
            df["soc_start_kwh"].to_numpy()[1:],
            atol=1e-7,
            rtol=0,
        )
        assert (df["soc_kwh"].to_numpy() >= soc_min - 1e-6).all()
        assert (df["soc_kwh"].to_numpy() <= soc_max + 1e-6).all()
        assert (df["soc_start_kwh"].to_numpy() >= soc_min - 1e-6).all()
        assert (df["soc_start_kwh"].to_numpy() <= soc_max + 1e-6).all()

        # 功率上限与同时充放禁止（统一折回 1h 功率口径比较）
        dt_h = cfg.dispatch.interval_minutes / 60.0
        assert (df["charge_power_kw"].to_numpy() <= b.power_kw + 1e-6).all()
        assert (df["discharge_power_kw"].to_numpy() <= b.power_kw + 1e-6).all()
        simultaneous = (df["charge_power_kw"] > 1e-9) & (df["discharge_power_kw"] > 1e-9)
        assert not simultaneous.any(), f"{fname} 第{year}年出现同时充放电"
        assert dt_h > 0 and f.capex_total_yuan(b.nominal_capacity_kwh) > 0


def test_lp_closed_year_ac_round_trip_efficiency() -> None:
    """LP 日闭合策略下，完整运行年电网侧放电量 / 充电量 应等于往返效率 RTE（容差 1e-3）。"""
    cfg = _load_config("demo_two_charge_two_discharge.json").clone_with(
        dispatch={"strategy": "lp"}
    )
    res = simulate_project(cfg, keep_hourly=True)
    df = res.hourly(1)
    # 验证首末 SOC 闭合（第 1 年首尾电池库存一致）
    assert abs(df["soc_kwh"].iloc[-1] - df["soc_start_kwh"].iloc[0]) < 1e-5
    total_c = df["charge_grid_kwh"].sum()
    total_d = df["discharge_grid_kwh"].sum()
    assert total_d / total_c == pytest.approx(cfg.battery.round_trip_efficiency, rel=1e-3)
    # 交叉验证指标接口中的实测往返效率
    assert res.metrics["actual_ac_round_trip_efficiency"] == pytest.approx(total_d / total_c)


@pytest.mark.parametrize("fname", EXAMPLE_FILES)
def test_cashflow_statement_and_metrics_independent_reconciliation(
    fname: str,
) -> None:
    """独立重写现金流公式逐项对账：收益构成、运维、折现系数、累计现金流、NPV/IRR/回收期。"""
    cfg = _load_config(fname)
    b, f = cfg.battery, cfg.financial
    res = simulate_project(cfg, keep_hourly=False)
    capex = f.capex_total_yuan(b.nominal_capacity_kwh)
    assert res.metrics["capex_total_yuan"] == pytest.approx(capex, rel=1e-12)
    assert len(res.cashflow) == len(res.yearly) + 1
    assert res.cashflow["cash_flow_yuan"].iloc[0] == pytest.approx(-capex, rel=1e-12)

    expected_cfs = [-capex]
    expected_times = [0.0]
    for row in res.yearly.itertuples():
        # 首年内部毛利 = 放电收入 - 充电成本 + SOC 结算
        full_gross_check = row.discharge_revenue_yuan - row.charge_cost_yuan + row.soc_settlement_yuan
        assert full_gross_check == pytest.approx(row.gross_arbitrage_yuan, rel=1e-9, abs=1e-6)

        om_expect = (
            capex
            * f.annual_om_rate
            * ((1.0 + f.om_escalation_rate) ** (row.operating_year - 1))
            * row.operating_fraction
        )
        assert om_expect == pytest.approx(row.om_cost_yuan, rel=1e-9, abs=1e-6)

        net_cf = (
            row.gross_arbitrage_yuan * f.revenue_share
            - row.aux_cost_yuan
            - row.om_cost_yuan
            + row.residual_value_yuan
        )
        assert net_cf == pytest.approx(row.net_cash_flow_yuan, rel=1e-9, abs=1e-6)
        t_expected = (row.operating_year - 1) + row.operating_fraction
        assert row.time_years == pytest.approx(t_expected, abs=1e-9)
        expected_cfs.append(net_cf)
        expected_times.append(t_expected)

    # 残值只在最后一个运行年计入
    assert res.yearly["residual_value_yuan"].iloc[:-1].abs().sum() == pytest.approx(0.0, abs=1e-9)
    assert res.yearly["residual_value_yuan"].iloc[-1] == pytest.approx(capex * f.residual_value_rate)

    cfs_arr = np.array(expected_cfs)
    times_arr = np.array(expected_times)
    np.testing.assert_allclose(res.cashflow["cash_flow_yuan"].to_numpy(), cfs_arr, rtol=1e-10)
    np.testing.assert_allclose(
        res.cashflow["cumulative_cf_yuan"].to_numpy(), np.cumsum(cfs_arr), rtol=1e-10
    )
    disc = (1.0 + f.discount_rate) ** (-times_arr)
    np.testing.assert_allclose(res.cashflow["discount_factor"].to_numpy(), disc, rtol=1e-10)
    assert res.metrics["npv_yuan"] == pytest.approx(np.sum(cfs_arr * disc), rel=1e-10)

    # 用现金流表最后一行累计净现值反推 NPV，必须与 metrics["npv_yuan"] 完全吻合
    assert res.cashflow["cumulative_discounted_cf_yuan"].iloc[-1] == pytest.approx(
        res.metrics["npv_yuan"], rel=1e-10
    )

    # IRR 定义复核：以 IRR 为折现率代回 NPV 函数结果应接近 0（非平凡负号流除外）
    irr_val = res.metrics["irr"]
    if irr_val is not None and res.metrics["npv_yuan"] is not None and res.metrics["npv_yuan"] > 0:
        assert -1.0 < irr_val
        assert abs(npv(irr_val, cfs_arr, times_arr)) < 1.0  # 100万元级 CAPEX 下残差小于 1 元


def test_life_limit_partial_year_cashflow_fraction_scaling() -> None:
    """开启循环寿命上限触发部分运行年时，变动收益/运维/EFC 按 frac 比例折算、折现时点为小数时点。"""
    base = _load_config("demo_two_charge_two_discharge.json")
    # 限制 cycle_life=1200 EFC，首年 584 EFC，第 2 年约 572 EFC，第 3 年只运行残余约 44 EFC
    cfg = base.clone_with(
        battery={
            "cycle_life": 1200,
            "enable_cycle_life_limit": True,
            "annual_degradation_rate": 0.02,
        },
        financial={"project_years": 10},
    )
    res = simulate_project(cfg, keep_hourly=True)
    assert res.stopped_reason is not None
    last_row = res.yearly.iloc[-1]
    frac = float(last_row["operating_fraction"])
    assert 0.0 < frac < 1.0
    assert res.yearly["operating_fraction"].iloc[:-1].tolist() == pytest.approx([1.0] * (len(res.yearly) - 1))

    # 累计 EFC 恰好停在额定循环寿命上限附近（不超过标称值 + 数值容差）
    assert last_row["cumulative_equivalent_cycles"] <= 1200.0 + 1e-6
    assert last_row["cumulative_equivalent_cycles"] == pytest.approx(1200.0, abs=1e-6)
    prev_cum = float(res.yearly["cumulative_equivalent_cycles"].iloc[-2])
    assert last_row["equivalent_cycles"] == pytest.approx(1200.0 - prev_cum, abs=1e-6)

    # 财务行严格等于完整运行年物理汇总 × frac
    op = [o for o in res.operations if o.year == int(last_row["operating_year"])][0]
    assert op.operating_fraction == pytest.approx(frac)
    assert last_row["gross_arbitrage_yuan"] == pytest.approx(op.summary["gross_arbitrage_yuan"] * frac, rel=1e-9)
    assert last_row["charge_cost_yuan"] == pytest.approx(op.summary["charge_cost_yuan"] * frac, rel=1e-9)
    assert last_row["discharge_revenue_yuan"] == pytest.approx(op.summary["discharge_revenue_yuan"] * frac, rel=1e-9)
    assert last_row["om_cost_yuan"] == pytest.approx(
        1_050_000.0 * 0.015 * ((1.0 + res.config.financial.om_escalation_rate) ** (op.year - 1)) * frac,
        rel=1e-9,
    )
    expected_t = (int(last_row["operating_year"]) - 1) + frac
    assert last_row["time_years"] == pytest.approx(expected_t, abs=1e-9)
    assert last_row["net_cash_flow_yuan"] == pytest.approx(
        last_row["owner_arbitrage_yuan"]
        - last_row["aux_cost_yuan"]
        - last_row["om_cost_yuan"]
        + last_row["residual_value_yuan"],
        rel=1e-9,
    )

    # 内部保存的完整年逐时明细自身仍严格满足逐行 SOC 能量守恒（不按 frac 物理删行、财务按比例折算）
    df_last = res.hourly(int(last_row["operating_year"]))
    eta_c, eta_d = cfg.battery.charge_efficiency, cfg.battery.discharge_efficiency
    expected_dsoc = eta_c * df_last["charge_grid_kwh"] - df_last["discharge_grid_kwh"] / eta_d
    np.testing.assert_allclose(df_last["soc_kwh"] - df_last["soc_start_kwh"], expected_dsoc, atol=1e-7)


def test_charts_style_source_labels_and_strategy_compare(preset_results: dict[str, ProjectResult]) -> None:
    """所有图表统一中文字体与主题、来源注释包含“演示数据”，策略对比图可序列化且不含重叠负值异常。"""
    res = preset_results["demo_two_charge_two_discharge.json"]
    cfg = res.config
    rule_res = simulate_project(cfg.clone_with(dispatch={"strategy": "rule"}), keep_hourly=True)
    src_label = config_source_label(cfg)
    assert "演示数据" in src_label

    y1 = res.hourly(1)
    figs = [
        daily_dispatch_figure(y1, y1.index[0].date(), cfg.battery.min_soc, cfg.battery.max_soc, source_label=src_label),
        cashflow_figure(res, source_label=src_label),
        strategy_compare_daily_figure(res, rule_res, "2025-07-15", source_label=src_label),
    ]
    sens_df = one_way_sensitivity(cfg.clone_with(financial={"project_years": 3}), "spread", [0.8, 1.0, 1.2])
    torn = build_tornado_table({"spread": sens_df}, metric="irr")
    # build_tornado_table 的 low/high 取该组首尾值，单因素 3 点表也可正常生成
    figs.append(tornado_figure(torn, metric="irr", source_label=src_label))

    for fig in figs:
        assert fig.layout.font.family is not None and "Noto Sans CJK SC" in fig.layout.font.family
        assert fig.layout.template is not None
        ann_texts = " ".join(a.text or "" for a in (fig.layout.annotations or ()))
        assert "演示数据" in ann_texts
        assert len(fig.data) >= 1
        # Plotly JSON 序列化必须成功（Streamlit/浏览器渲染前置条件）
        serialized = fig.to_plotly_json()
        assert isinstance(serialized, dict) and "data" in serialized


def test_charts_compare_dates_pandas_timestamp(preset_results: dict[str, ProjectResult]) -> None:
    """策略对比图支持 str / date / Timestamp 类型日期输入。"""
    res = preset_results["demo_two_charge_two_discharge.json"]
    rule_res = simulate_project(res.config.clone_with(dispatch={"strategy": "rule"}), keep_hourly=True)
    f1 = strategy_compare_daily_figure(res, rule_res, "2025-07-15")
    f2 = strategy_compare_daily_figure(res, rule_res, pd.Timestamp("2025-07-15"))
    assert len(f1.data) == len(f2.data)


def test_daily_dispatch_chart_date_axis_not_corrupted_by_dummy_traces(
    preset_results: dict[str, ProjectResult],
) -> None:
    """防回归：典型日图的电价曲线不能因假 trace 被挤出 x 轴范围（曾因 x=[None] 导致 xaxis 缩为 [-1, 6]）。"""
    res = preset_results["demo_two_charge_two_discharge.json"]
    y1 = res.hourly(1)
    fig = daily_dispatch_figure(y1, "2025-07-15", 0.1, 0.9, source_label="数据来源：演示数据")
    price_traces = [t for t in fig.data if t.name == "电价(元/kWh)"]
    assert len(price_traces) == 1
    assert len(price_traces[0].x) == 24
    assert all(x is not None for x in price_traces[0].x)
    assert fig.layout.xaxis.type == "date"
    # 所有 trace 的 x 非空数据均落在目标日期内
    for tr in fig.data:
        xs = [x for x in (tr.x if tr.x is not None else ()) if x is not None]
        if not xs:
            continue
        for x in xs:
            assert pd.Timestamp(x).date().isoformat() in ("2025-07-15", "2025-07-16")


def test_strategy_compare_bar_legend_semantics(preset_results: dict[str, ProjectResult]) -> None:
    """净充放功率有正有负，柱状图图例必须写“净充放功率”而不能写成“净充电功率”。"""
    res = preset_results["demo_two_charge_two_discharge.json"]
    rule_res = simulate_project(res.config.clone_with(dispatch={"strategy": "rule"}), keep_hourly=True)
    fig = strategy_compare_daily_figure(res, rule_res, "2025-07-15")
    names = [t.name for t in fig.data if t.type == "bar"]
    assert any("LP 净充放功率" in n for n in names)
    assert any("规则净充放功率" in n for n in names)
    assert all("净充电功率" not in n for n in names)


def test_price_yaxis_shows_negative_price_below_zero_reference() -> None:
    """现货负电价预设的电价曲线在子图纵轴上必须完整露出负值，不被 0 下界裁切。"""
    from bess_arbitrage.charts import (
        daily_dispatch_figure,
        load_netload_dispatch_figure,
        sizing_scan_figure,
    )
    from bess_arbitrage.scenarios import build_combo_config

    cfg_spot = build_combo_config("spot_negative")
    res_spot = simulate_project(cfg_spot, keep_hourly=True)
    df = res_spot.hourly(1)
    fig = daily_dispatch_figure(df, "2025-07-15", cfg_spot.battery.min_soc, cfg_spot.battery.max_soc)
    assert fig.layout.yaxis.range[0] < -0.08
    assert fig.layout.yaxis.range[1] > 1.32
    assert fig.layout.yaxis.dtick is not None and fig.layout.yaxis.dtick > 0

    cfg_day = build_combo_config("daytime_demand")
    res_day = simulate_project(cfg_day, keep_hourly=True)
    fig_l = load_netload_dispatch_figure(res_day.hourly(1), "2025-07-15")
    assert fig_l.layout.yaxis.range[0] >= 0.0

    # 寻优图应为分组柱状图（bar 类型）且左右面板数据柱成对排布，不出现互相覆盖的折线
    from bess_arbitrage.sizing import sizing_scan

    df_sz = sizing_scan(cfg_day, capacities_kwh=[500.0, 1000.0], duration_hours=[1.0, 2.0], max_workers=1)
    fig_sz = sizing_scan_figure(df_sz, source_label="数据来源：演示数据")
    bar_traces = [t for t in fig_sz.data if t.type == "bar"]
    assert len(bar_traces) == 4  # 2 个时长 × 2 个子图
    assert fig_sz.layout.barmode == "group"
    assert all(t.xaxis in ("x", "x2") for t in bar_traces)


def test_single_plot_source_annotation_has_fixed_pixel_clearance() -> None:
    """典型负荷预览等矮单图的来源标注必须固定在绘图区底边下方 64px（不随图高缩小压横轴标题）。"""
    from bess_arbitrage.charts import typical_load_preview_figure

    wd = [100.0] * 8 + [800.0] * 8 + [200.0] * 8
    we = [120.0] * 24
    fig = typical_load_preview_figure(wd, we)
    assert fig.layout.margin.b >= 112
    h = float(fig.layout.height)
    t = float(fig.layout.margin.t)
    b = float(fig.layout.margin.b)
    ph = h - t - b
    ann = [a for a in fig.layout.annotations if str(a.text).startswith("数据来源")][-1]
    offset_px = -float(ann.y) * ph
    assert abs(offset_px - 64.0) < 1e-6
