"""敏感性分析单调性、基准点对齐、精确复用、双因素透视测试。"""

import pytest

from bess_arbitrage.sensitivity import (
    baseline_factor_value,
    build_tornado_table,
    default_factor_values,
    one_way_sensitivity,
    pivot_sensitivity,
    two_way_sensitivity,
)
from bess_arbitrage.simulation import simulate_project


@pytest.fixture(scope="module")
def sens_small_config(preset1_config):
    return preset1_config.clone_with(financial={"project_years": 3})


def test_spread_monotonicity_and_baseline_alignment(sens_small_config):
    base = simulate_project(sens_small_config, keep_hourly=False, max_workers=2)
    vals = [0.6, 0.8, 1.0, 1.2, 1.4]
    tbl = one_way_sensitivity(sens_small_config, "spread", vals)
    assert tbl["value"].tolist() == vals
    assert tbl["irr"].is_monotonic_increasing
    assert tbl["npv_yuan"].is_monotonic_increasing
    assert tbl["first_year_gross_arbitrage_yuan"].is_monotonic_increasing

    row_base = tbl.loc[tbl["is_baseline"]].iloc[0]
    assert row_base["value"] == pytest.approx(1.0)
    assert row_base["irr"] == pytest.approx(base.metrics["irr"], rel=1e-12)
    assert row_base["npv_yuan"] == pytest.approx(base.metrics["npv_yuan"], rel=1e-9)


def test_unit_cost_monotonic_and_exact_reuse(sens_small_config):
    vals = [0.85, 1.0, 1.25]
    tbl = one_way_sensitivity(sens_small_config, "unit_cost", vals)
    assert tbl["irr"].is_monotonic_decreasing
    assert tbl["npv_yuan"].is_monotonic_decreasing
    assert tbl["first_year_gross_arbitrage_yuan"].nunique() == 1

    for _, row in tbl.iterrows():
        direct_cfg = sens_small_config.clone_with(
            financial={"unit_cost_yuan_per_wh": float(row["value"])}
        )
        direct = simulate_project(direct_cfg, keep_hourly=False, max_workers=1)
        assert row["irr"] == pytest.approx(direct.metrics["irr"], rel=1e-11)
        assert row["npv_yuan"] == pytest.approx(direct.metrics["npv_yuan"], rel=1e-9)


def test_degradation_monotonicity(sens_small_config):
    tbl = one_way_sensitivity(sens_small_config, "degradation", [0.0, 0.02, 0.04])
    assert tbl["irr"].is_monotonic_decreasing
    assert tbl["npv_yuan"].is_monotonic_decreasing
    # LFP 锚点端点敏感性带接口校验（追加到现有测试函数内，不新增测试函数）
    from bess_arbitrage.lfp_anchors import build_lfp_sensitivity_cases, demo_lfp_anchor_comparison

    cases = build_lfp_sensitivity_cases()
    assert [c["case_id"] for c in cases] == [
        "sandia_efc_low_endpoint", "sandia_efc_high_endpoint",
        "pnnl_calendar_life_16y_endpoint", "atb_system_life_15y_endpoint",
        "blast_pack_life_derate_20pct_endpoint", "blast_pack_life_derate_30pct_endpoint",
    ]
    assert [c["endpoint_value"] for c in cases[:4]] == [2500, 9000, 16, 15]
    assert [c["endpoint_value"] for c in cases[4:]] == [12.8, 11.2]
    for c in cases:
        assert c["source_label"] and c["condition"] and c["used_in_model"] is False
        assert "annual_degradation_rate" not in c and "blog_annual_rate" not in c
    cmp_res = demo_lfp_anchor_comparison(0.02, 6000)
    assert cmp_res["demo_annual_rate"] == 0.02 and cmp_res["demo_cycle_life_efc_setting"] == 6000
    assert cmp_res["setting_cycle_life_within_sandia_range"] is True


def test_tornado_table_sorted(sens_small_config):
    one_way_results = {
        "spread": one_way_sensitivity(sens_small_config, "spread", [0.8, 1.0, 1.2]),
        "unit_cost": one_way_sensitivity(sens_small_config, "unit_cost", [0.95, 1.05, 1.15]),
    }
    tornado = build_tornado_table(one_way_results, metric="irr")
    assert list(tornado.columns) == [
        "factor",
        "label",
        "low",
        "high",
        "baseline",
        "swing",
    ]
    assert tornado["swing"].is_monotonic_increasing  # 自下而上由大到小绘制


def test_two_way_sensitivity_and_pivot(sens_small_config):
    # two_way_sensitivity(config, row_factor, row_values, col_factor, col_values)
    tidy = two_way_sensitivity(
        sens_small_config, "spread", [0.8, 1.0, 1.3], "unit_cost", [0.9, 1.2]
    )
    assert len(tidy) == 6
    assert set(tidy["row_value"].unique()) == {0.8, 1.0, 1.3}
    assert set(tidy["col_value"].unique()) == {0.9, 1.2}

    piv = pivot_sensitivity(tidy, "npv_yuan")
    assert piv.shape == (3, 2)
    sub = tidy.loc[(tidy["row_value"] == 1.3) & (tidy["col_value"] == 0.9)].iloc[0]
    assert piv.loc[1.3, 0.9] == pytest.approx(sub["npv_yuan"])

    spot_cfg = sens_small_config.clone_with(financial={"unit_cost_yuan_per_wh": 0.9})
    spot = simulate_project(spot_cfg, spread_multiplier=1.3, keep_hourly=False, max_workers=1)
    assert piv.loc[1.3, 0.9] == pytest.approx(spot.metrics["npv_yuan"], rel=1e-9)

    with pytest.raises(ValueError, match="不能相同"):
        two_way_sensitivity(sens_small_config, "spread", [0.8], "spread", [1.0])
    with pytest.raises(ValueError, match="不支持的敏感性因素"):
        one_way_sensitivity(sens_small_config, "unknown_factor", [1.0])


def test_default_factor_values_centered(sens_small_config):
    for factor in ("spread", "unit_cost", "degradation"):
        vals = default_factor_values(sens_small_config, factor, count=5)
        assert len(vals) == 5
        assert vals[0] < vals[-1]
        base = baseline_factor_value(sens_small_config, factor)
        assert any(abs(v - base) <= max(1e-4, abs(base) * 1e-3) for v in vals)
