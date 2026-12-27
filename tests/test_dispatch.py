"""充放电物理约束、LP 精确手算解、同时充放电清理与规则策略测试。"""

import numpy as np
import pytest

from bess_arbitrage.dispatch import _eliminate_simultaneous
from bess_arbitrage.hand_check import expected_hand_check_values
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


def _assert_physical_constraints(intervals, config, available_cap, cyclic=True):
    b = config.battery
    tol = 1e-4
    # SOC 边界（时段初与时段末都必须在允许区间）
    assert intervals["soc_kwh"].min() >= b.min_soc * available_cap - tol
    assert intervals["soc_kwh"].max() <= b.max_soc * available_cap + tol
    assert intervals["soc_start_kwh"].min() >= b.min_soc * available_cap - tol
    assert intervals["soc_start_kwh"].max() <= b.max_soc * available_cap + tol

    # 功率边界（电网侧）
    assert intervals["charge_power_kw"].max() <= b.power_kw + tol
    assert intervals["discharge_power_kw"].max() <= b.power_kw + tol
    assert (intervals["charge_grid_kwh"] >= -1e-12).all()
    assert (intervals["discharge_grid_kwh"] >= -1e-12).all()

    # 不同时充放电
    both = (intervals["charge_grid_kwh"] > 1e-6) & (intervals["discharge_grid_kwh"] > 1e-6)
    assert not both.any()

    # SOC 递推一致性：s_end = s_start + η_c*c - d/η_d
    expected_end = (
        intervals["soc_start_kwh"]
        + b.charge_efficiency * intervals["charge_grid_kwh"]
        - intervals["discharge_grid_kwh"] / b.discharge_efficiency
    )
    assert np.allclose(intervals["soc_kwh"], expected_end, atol=1e-6)
    # 相邻时段首尾相连
    assert np.allclose(
        intervals["soc_start_kwh"].to_numpy()[1:],
        intervals["soc_kwh"].to_numpy()[:-1],
        atol=1e-6,
    )

    if cyclic:
        assert intervals["soc_kwh"].iloc[-1] == pytest.approx(b.initial_soc * available_cap, abs=1e-5)

    # 每日电池侧放电循环预算（按额定容量 EFC 定义）
    daily_batt_discharge = (
        intervals.groupby(intervals.index.date)["discharge_grid_kwh"].sum() / b.discharge_efficiency
    )
    max_daily_efc = (daily_batt_discharge / b.nominal_capacity_kwh).max()
    assert max_daily_efc <= config.dispatch.max_cycles_per_day + 1e-6


@pytest.mark.parametrize(
    "preset_key",
    ["two_charge_two_discharge", "cross_midnight_single_cycle", "weekday_weekend_diff"],
)
@pytest.mark.parametrize("strategy", ["lp", "rule"])
def test_all_presets_physical_constraints(preset_key, strategy):
    cfg = get_preset(preset_key).to_config().clone_with(
        financial={"project_years": 1}, dispatch={"strategy": strategy}
    )
    res = simulate_project(cfg, keep_hourly=True, max_workers=1)
    op = res.operations[0]
    _assert_physical_constraints(
        op.intervals,
        cfg,
        op.available_capacity_kwh,
        cyclic=(strategy == "lp"),
    )


def test_hand_check_exact_unique_hourly_solution(hand_result):
    exp = expected_hand_check_values(2025)
    df = hand_result.hourly(1)

    # 每小时能量归属唯一验证
    assert np.allclose(df["charge_grid_kwh"].iloc[[0]].to_numpy(), 30.0, atol=1e-7)
    # 按小时聚合：00:00 每小时充 30 kWh，12:00 每小时放 24.3 kWh
    by_hour = df.groupby(df.index.hour)[["charge_grid_kwh", "discharge_grid_kwh"]].mean()
    for hour in range(24):
        exp_c = 30.0 if hour == 0 else 0.0
        exp_d = 24.3 if hour == 12 else 0.0
        assert by_hour.loc[hour, "charge_grid_kwh"] == pytest.approx(exp_c, abs=1e-7)
        assert by_hour.loc[hour, "discharge_grid_kwh"] == pytest.approx(exp_d, abs=1e-7)

    # SOC 轨迹：00:00 时段末储能 37 kWh，12:00 后回到 10 kWh
    jan1 = df.loc["2025-01-01"]
    assert jan1.loc["2025-01-01 00:00", "soc_kwh"] == pytest.approx(exp["soc_after_charge_kwh"], abs=1e-6)
    assert jan1.loc["2025-01-01 12:00", "soc_kwh"] == pytest.approx(exp["soc_end_of_year_kwh"], abs=1e-6)
    assert df["soc_kwh"].iloc[-1] == pytest.approx(exp["soc_end_of_year_kwh"], abs=1e-6)


def test_lp_no_weekend_cycling_when_price_flat():
    cfg = get_preset("weekday_weekend_diff").to_config().clone_with(financial={"project_years": 1})
    res = simulate_project(cfg, keep_hourly=True, max_workers=1)
    df = res.hourly(1)
    weekend_mask = df.index.weekday >= 5
    assert df.loc[weekend_mask, "charge_grid_kwh"].abs().max() == 0.0
    assert df.loc[weekend_mask, "discharge_grid_kwh"].abs().max() == 0.0


def test_lp_beats_or_matches_rule_on_demo_presets(preset1_lp_result, preset1_rule_result):
    lp_gross = preset1_lp_result.metrics["first_year_gross_arbitrage_yuan"]
    rule_gross = preset1_rule_result.metrics["first_year_gross_arbitrage_yuan"]
    assert lp_gross >= rule_gross - 1e-4
    # 两充两放示例中，规则策略容易在普通峰提前放空，LP 加权放电均价更高
    assert (
        preset1_lp_result.yearly.iloc[0]["avg_discharge_price_yuan_per_kwh"]
        >= preset1_rule_result.yearly.iloc[0]["avg_discharge_price_yuan_per_kwh"] - 1e-6
    )


def test_eliminate_simultaneous_preserves_soc_change():
    rng = np.random.default_rng(42)
    c_raw = rng.uniform(0, 100, size=200)
    d_raw = rng.uniform(0, 100, size=200)
    eta_c = eta_d = 0.92
    rte = eta_c * eta_d
    c, d = _eliminate_simultaneous(c_raw, d_raw, rte)

    # 无同时充放电（严格都为 0 或一者为 0）
    assert not ((c > 0) & (d > 0)).any()
    # 每个时段电池侧净储能变化完全一致
    net_before = eta_c * np.maximum(c_raw, 0) - np.maximum(d_raw, 0) / eta_d
    net_after = eta_c * c - d / eta_d
    assert np.allclose(net_before, net_after, atol=1e-10)


def test_thirty_minute_interval_lp_constraints():
    preset = get_preset("two_charge_two_discharge")
    # 将开始结束对齐到半小时网格，展示 30 分钟步长仿真
    cfg = preset.to_config().clone_with(
        financial={"project_years": 1},
        dispatch={"interval_minutes": 30},
    )
    res = simulate_project(cfg, keep_hourly=True, max_workers=1)
    assert len(res.hourly(1)) == 17520
    op = res.operations[0]
    _assert_physical_constraints(op.intervals, cfg, op.available_capacity_kwh, cyclic=True)
