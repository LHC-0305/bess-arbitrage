"""v0.4.0 模块单测：PCS 功率独立计价与二维容量×功率寻优（advanced_sizing.py）。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage import (
    PowerCapexParams,
    anchor_power_capex_to_config,
    scan_capacity_power_grid,
    simulate_project,
)
from bess_arbitrage.advanced_sizing import default_capacity_power_grid
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def base_cfg():
    """标准两充两放 10 年预设配置（IRR 28.90% 族）。"""
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def base_result(base_cfg):
    return simulate_project(base_cfg, keep_hourly=False, max_workers=2)


@pytest.fixture(scope="module")
def scan_3x3(base_cfg):
    """模块级缓存一次 3×3=9 候选二维扫描（默认成本参数），全文件测试共享，避免重复 LP。"""
    return scan_capacity_power_grid(
        base_cfg,
        capacities_kwh=[500.0, 1000.0, 2000.0],
        powers_kw=[250.0, 500.0, 1000.0],
        max_workers=2,
    )


def test_power_capex_default_anchor_hand_calc() -> None:
    """默认参数在 (1000 kWh, 500 kW) 锚定 85 万元；其他点手算分项严格可复算。"""
    cp = PowerCapexParams()
    bd_ref = cp.cost_breakdown_yuan(1000.0, 500.0)
    assert bd_ref["battery_capex_yuan"] == pytest.approx(600_000.0)
    assert bd_ref["pcs_capex_yuan"] == pytest.approx(120_000.0)
    assert bd_ref["fixed_station_yuan"] == pytest.approx(130_000.0)
    assert bd_ref["total_capex_yuan"] == pytest.approx(850_000.0)
    assert cp.capex_yuan(1000.0, 500.0) == pytest.approx(850_000.0)

    # (2000, 1000)：电池 120 万 + PCS 24 万 + 固定 13 万 = 157 万元（注意纯线性 0.85 元/Wh 会算成 170 万）
    assert cp.capex_yuan(2000.0, 1000.0) == pytest.approx(1_200_000.0 + 240_000.0 + 130_000.0)


def test_power_capex_custom_breakdown_and_validation() -> None:
    cp = PowerCapexParams(battery_unit_cost_yuan_per_wh=0.5, pcs_unit_cost_yuan_per_w=0.3, fixed_station_cost_yuan=50_000.0)
    assert cp.capex_yuan(800.0, 400.0) == pytest.approx(800 * 1000 * 0.5 + 400 * 1000 * 0.3 + 50_000.0)
    for bad in (-0.01, float("nan"), 99.0):
        with pytest.raises(ValueError):
            PowerCapexParams(battery_unit_cost_yuan_per_wh=bad)
    with pytest.raises(ValueError):
        PowerCapexParams(battery_unit_cost_yuan_per_wh=0.0, pcs_unit_cost_yuan_per_w=0.0, fixed_station_cost_yuan=0.0)
    for e, p in ((0.0, 500.0), (500.0, -1.0), (float("inf"), 100.0)):
        with pytest.raises(ValueError):
            cp.capex_yuan(e, p)


def test_default_grid_and_shape(base_cfg, scan_3x3) -> None:
    caps, pws = default_capacity_power_grid(base_cfg)
    assert caps == [500.0, 1000.0, 1500.0, 2000.0]
    assert pws == [250.0, 500.0, 750.0, 1000.0]
    df = scan_3x3.grid_df
    assert len(df) == 9
    assert set(df["容量(kWh)"].unique()) == {500.0, 1000.0, 2000.0}
    assert set(df["功率(kW)"].unique()) == {250.0, 500.0, 1000.0}
    assert scan_3x3.metrics["n_candidates"] == 9
    assert scan_3x3.metrics["equivalent_linear_unit_cost_yuan_per_wh"] == pytest.approx(0.85)


def test_reference_point_matches_equivalent_linear_cost_native(base_cfg, scan_3x3) -> None:
    """锚定点 (1000, 500) 上 PCS 分离与纯线性口径总投资均为 85 万，两者 NPV 相等且等于该等效线性单价的原生测算。"""
    df = scan_3x3.grid_df
    ref = df.loc[(df["容量(kWh)"] == 1000.0) & (df["功率(kW)"] == 500.0)].iloc[0]
    assert ref["PCS分离总投资(元)"] == pytest.approx(850_000.0, rel=1e-12)
    assert ref["纯线性总投资(元)"] == pytest.approx(850_000.0, rel=1e-12)
    cfg_eq = base_cfg.clone_with(financial={"unit_cost_yuan_per_wh": 0.85, "additional_capex_yuan": 0.0})
    nat_eq = simulate_project(cfg_eq, keep_hourly=False, max_workers=2)
    assert ref["PCS分离NPV(元)"] == pytest.approx(float(nat_eq.metrics["npv_yuan"]), rel=1e-11)
    assert ref["纯线性NPV(元)"] == pytest.approx(float(nat_eq.metrics["npv_yuan"]), rel=1e-11)
    assert ref["PCS分离IRR"] == pytest.approx(float(nat_eq.metrics["irr"]), rel=1e-11)


def test_anchor_power_capex_to_config_matches_main_baseline(base_cfg, base_result) -> None:
    """锚定工具反解出的电池单价在 (1000,500) 处总投资=105 万元，二维寻优锚定点 IRR/NPV 与主基准分毫不差。"""
    cp = anchor_power_capex_to_config(base_cfg)
    assert cp.pcs_unit_cost_yuan_per_w == pytest.approx(0.22)
    assert cp.fixed_station_cost_yuan == pytest.approx(150_000.0)
    assert cp.battery_unit_cost_yuan_per_wh == pytest.approx(0.79, abs=1e-9)
    assert cp.capex_yuan(1000.0, 500.0) == pytest.approx(float(base_result.metrics["capex_total_yuan"]), abs=0.01)

    r = scan_capacity_power_grid(base_cfg, capacities_kwh=[1000.0], powers_kw=[500.0], cost_params=cp, max_workers=1)
    ref = r.grid_df.iloc[0]
    assert ref["PCS分离总投资(元)"] == pytest.approx(float(base_result.metrics["capex_total_yuan"]), abs=0.01)
    assert ref["PCS分离NPV(元)"] == pytest.approx(float(base_result.metrics["npv_yuan"]), rel=1e-12)
    assert ref["PCS分离IRR"] == pytest.approx(float(base_result.metrics["irr"]), rel=1e-12)
    assert r.metrics["mismatch_npv_loss_yuan"] == pytest.approx(0.0, abs=1e-6)
    with pytest.raises(ValueError, match="请调小固定投资"):
        anchor_power_capex_to_config(base_cfg, fixed_station_cost_yuan=2_000_000.0)


def test_dual_capex_columns_and_npv_gap_identity(scan_3x3) -> None:
    """纯线性 CAPEX 严格为 850 元/kWh，NPV 差列等于两口径 NPV 直接相减。"""
    df = scan_3x3.grid_df
    assert np.allclose(df["纯线性总投资(元)"], df["容量(kWh)"] * 850.0, rtol=1e-12)
    diff = df["PCS分离NPV(元)"] - df["纯线性NPV(元)"]
    assert np.max(np.abs(diff - df["NPV口径差_分离减线性(元)"])) < 1e-6
    # 基准点以外的非 0.5C 时长点，两口径 CAPEX 至少在一处不同（若所有点 E/P 都为 0.5 除外）
    assert np.any(np.abs(df["PCS分离总投资(元)"] - df["纯线性总投资(元)"]) > 1.0)


def test_optima_and_mismatch_loss_properties(scan_3x3) -> None:
    df = scan_3x3.grid_df
    m = scan_3x3.metrics
    assert m["best_pcs_npv_yuan"] == pytest.approx(float(df["PCS分离NPV(元)"].max()), rel=1e-12)
    best_lin_row = df.loc[df["纯线性_NPV最优"]]
    assert len(best_lin_row) == 1
    assert float(best_lin_row.iloc[0]["纯线性NPV(元)"]) == pytest.approx(float(df["纯线性NPV(元)"].max()), rel=1e-12)
    assert int(df["PCS分离_NPV最优"].sum()) == 1
    # 错配损失数学上恒 >= 0（最优点的定义保证：max NPV_pcs >= NPV_pcs(线性最优点)）
    assert m["mismatch_npv_loss_yuan"] >= -1e-6
    assert m["mismatch_npv_loss_yuan"] == pytest.approx(
        m["best_pcs_npv_yuan"] - m["linear_choice_pcs_cost_npv_yuan"], rel=1e-12
    )
    expected_shifted = (
        abs(scan_3x3.best_pcs_npv["capacity_kwh"] - scan_3x3.best_linear_npv["capacity_kwh"]) > 1e-9
        or abs(scan_3x3.best_pcs_npv["power_kw"] - scan_3x3.best_linear_npv["power_kw"]) > 1e-9
    )
    assert m["optimal_point_shifted"] is expected_shifted


def test_pareto_frontier_brute_force_non_dominated(scan_3x3) -> None:
    """独立暴力非劣判定核验 Pareto 标记，且 NPV 最大点必定在非劣前沿上。"""
    df = scan_3x3.grid_df
    capex = df["PCS分离总投资(元)"].to_numpy()
    npv_v = df["PCS分离NPV(元)"].to_numpy()
    flags = df["CAPEX-NPV_Pareto前沿"].tolist()
    assert sum(flags) == scan_3x3.metrics["pareto_frontier_count"]
    for i in range(len(df)):
        dom = any(
            i != j and capex[j] <= capex[i] + 1e-6 and npv_v[j] >= npv_v[i] - 1e-6 and (capex[j] < capex[i] - 1e-6 or npv_v[j] > npv_v[i] + 1e-6)
            for j in range(len(df))
        )
        assert flags[i] == (not dom)
    assert bool(df.loc[df["PCS分离_NPV最优"], "CAPEX-NPV_Pareto前沿"].iloc[0])


def test_capex_strictly_monotonic_in_power_and_capacity(base_cfg) -> None:
    """纯代数验证：功率或容量任一维增大，PCS 分离 CAPEX 严格递增（固定场站不变）。"""
    r = scan_capacity_power_grid(
        base_cfg,
        capacities_kwh=[800.0, 1200.0],
        powers_kw=[300.0, 600.0, 900.0],
        cost_params=PowerCapexParams(battery_unit_cost_yuan_per_wh=0.5, pcs_unit_cost_yuan_per_w=0.4, fixed_station_cost_yuan=100_000.0),
        max_workers=2,
    )
    df = r.grid_df
    for e in (800.0, 1200.0):
        sub = df.loc[df["容量(kWh)"] == e].sort_values("功率(kW)")
        assert np.all(np.diff(sub["PCS分离总投资(元)"].to_numpy()) > 0)
    for p in (300.0, 600.0, 900.0):
        sub = df.loc[df["功率(kW)"] == p].sort_values("容量(kWh)")
        assert np.all(np.diff(sub["PCS分离总投资(元)"].to_numpy()) > 0)
    assert r.metrics["equivalent_linear_unit_cost_yuan_per_wh"] == pytest.approx(
        r.cost_params.capex_yuan(1000.0, 500.0) / 1_000_000.0
    )


def test_grid_input_validation(base_cfg) -> None:
    with pytest.raises(ValueError):
        scan_capacity_power_grid(base_cfg, capacities_kwh=[], powers_kw=[500.0])
    with pytest.raises(ValueError):
        scan_capacity_power_grid(base_cfg, capacities_kwh=[1000.0, 1000.0], powers_kw=[500.0])
    with pytest.raises(ValueError):
        scan_capacity_power_grid(base_cfg, capacities_kwh=[-100.0], powers_kw=[500.0])
    with pytest.raises(ValueError):
        scan_capacity_power_grid(base_cfg, capacities_kwh=[float("nan")], powers_kw=[500.0])
    with pytest.raises(ValueError):
        scan_capacity_power_grid(base_cfg, capacities_kwh=list(range(1, 12)), powers_kw=list(range(1, 12)))
