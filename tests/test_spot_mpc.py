"""现货双结算与 MPC 滚动优化模块（spot_mpc.py）单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.spot_mpc import (
    SpotSettlementParams,
    make_demo_spot_prices,
    run_spot_trading_analysis,
)
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def spot_cfg():
    cfg = get_preset("two_charge_two_discharge").to_config()
    # 本模块只读电池参数；统一配置一台 100 kWh / 50 kW 易手算电池，SOC 0–100%，初始 0%，效率 1
    return cfg.clone_with(
        battery={
            "nominal_capacity_kwh": 100.0,
            "power_kw": 50.0,
            "round_trip_efficiency": 1.0,
            "min_soc": 0.0,
            "max_soc": 1.0,
            "initial_soc": 0.0,
        }
    )


def test_hand_calculated_four_slot_arbitrage_and_identity(spot_cfg):
    """手算 4 时段：0.2 充 50 kWh×2、1.0 放 50 kWh×2，P_DA=P_RT 时三策略净收益精确为 80 元。"""
    p_da = np.array([0.2, 0.2, 1.0, 1.0])
    p_rt = np.array([0.2, 0.2, 1.0, 1.0])
    params = SpotSettlementParams(dt_hours=1.0, dev_penalty_yuan_per_kwh=0.0, mpc_consider_dev_penalty=False)
    res = run_spot_trading_analysis(spot_cfg, p_da=p_da, p_rt=p_rt, params=params)
    s = res.summary
    assert abs(s["da_net_revenue_yuan"] - 80.0) < 1e-6
    assert abs(s["perfect_net_revenue_yuan"] - 80.0) < 1e-6
    assert abs(s["mpc_net_revenue_yuan"] - 80.0) < 1e-6
    da_row = res.strategy_compare_df.loc[res.strategy_compare_df["策略键"] == "da_static"].iloc[0]
    assert abs(da_row["充电电量(kWh)"] - 100.0) < 1e-6
    assert abs(da_row["放电电量(kWh)"] - 100.0) < 1e-6
    assert abs(da_row["偏差考核罚款(元)"]) < 1e-9
    assert abs(da_row["期末内部储电量(kWh)"] - 0.0) < 1e-6


def test_dual_settlement_identity_with_extra_fee_lt_cfd_and_negative_rt(spot_cfg):
    """开启充电附加费 f、中长期 CfD 与负实时电价后，两侧结算公式仍逐策略残差 < 1e-6。"""
    p_da, p_rt = make_demo_spot_prices(days=2, seed=7, volatility=0.9, spike_strength=1.6)
    p_rt[5] = -0.45  # 强制注入负电价
    params = SpotSettlementParams(
        charge_extra_fee_yuan_per_kwh=0.04,
        lt_contract_ratio=0.3,
        lt_contract_price_yuan_per_kwh=0.42,
        dev_penalty_yuan_per_kwh=0.2,
        dev_band_ratio=0.1,
    )
    res = run_spot_trading_analysis(spot_cfg, p_da=p_da, p_rt=p_rt, params=params)
    assert res.summary["max_settlement_identity_residual_yuan"] < 1e-6
    assert res.summary["max_simultaneous_cd_kwh"] < 1e-6
    # 手算抽点复核日前侧与偏差侧之和
    df = res.hourly_df
    manual_da = float(np.sum(df["日前中标放电(kWh)"] * df["日前价P_DA(元/kWh)"] - df["日前中标充电(kWh)"] * (df["日前价P_DA(元/kWh)"] + 0.04)))
    mpc_row = res.strategy_compare_df.loc[res.strategy_compare_df["策略键"] == "mpc"].iloc[0]
    assert abs(mpc_row["日前净电量收入(元)"] - manual_da) < 1e-6
    manual_mpc_dev = float(
        np.sum(
            (df["MPC实际放电(kWh)"] - df["日前中标放电(kWh)"]) * df["实时价P_RT(元/kWh)"]
            - (df["MPC实际充电(kWh)"] - df["日前中标充电(kWh)"]) * (df["实时价P_RT(元/kWh)"] + 0.04)
        )
    )
    assert abs(mpc_row["实时偏差结算收入(元)"] - manual_mpc_dev) < 1e-6


def test_perfect_dominates_mpc_and_da_without_penalty_theorem(spot_cfg):
    """数学支配定理：免考核费时，全局 perfect LP 覆盖所有可行域，故 perfect ≥ mpc 且 perfect ≥ da_static。"""
    for seed in (1, 7, 42):
        p_da, p_rt = make_demo_spot_prices(days=3, seed=seed, volatility=0.6)
        params = SpotSettlementParams(
            dt_hours=1.0,
            dev_penalty_yuan_per_kwh=0.0,
            mpc_consider_dev_penalty=False,
            daily_discharge_cycle_limit=1.5,
            horizon_hours=8.0,
            reopt_hours=2.0,
            known_rt_hours=1.0,
        )
        res = run_spot_trading_analysis(spot_cfg, p_da=p_da, p_rt=p_rt, params=params)
        s = res.summary
        assert s["perfect_net_revenue_yuan"] >= s["mpc_net_revenue_yuan"] - 1e-6
        assert s["perfect_net_revenue_yuan"] >= s["da_net_revenue_yuan"] - 1e-6
        assert s["max_soc_violation_kwh"] < 1e-6
        assert s["max_power_violation_kwh"] < 1e-6
        assert s["max_daily_limit_violation_kwh"] < 1e-6
        assert s["max_simultaneous_cd_kwh"] < 1e-6


def test_daily_discharge_budget_across_midnight(spot_cfg):
    """日放电预算按真实日历日严格限制（每 24 小时放电量 ≤ limit × 额定容量）。"""
    p_da, p_rt = make_demo_spot_prices(days=4, dt_hours=0.5, seed=11, volatility=0.5)
    params = SpotSettlementParams(
        dt_hours=0.5,
        daily_discharge_cycle_limit=1.0,
        dev_penalty_yuan_per_kwh=0.0,
        mpc_consider_dev_penalty=False,
        horizon_hours=10.0,
        reopt_hours=1.0,
    )
    res = run_spot_trading_analysis(spot_cfg, p_da=p_da, p_rt=p_rt, params=params)
    df = res.hourly_df
    # 每日 48 个 0.5h 时段：所有策略每天交流侧放电不超过 1.0 × 100 kWh
    for col in ("日前中标放电(kWh)", "MPC实际放电(kWh)", "完美预见放电(kWh)"):
        for d in range(4):
            day_sum = df[col].iloc[d * 48 : (d + 1) * 48].sum()
            assert day_sum <= 100.0 + 1e-6
    assert res.summary["max_daily_limit_violation_kwh"] < 1e-6


def test_penalty_formula_and_consider_penalty_effect(spot_cfg):
    """偏差考核公式逐时手算可复算，且开启考核规避后 MPC 平均考核费用显著不高于不规避时（同 seed）。"""
    p_da, p_rt = make_demo_spot_prices(days=3, seed=19, volatility=0.85, spike_strength=1.5)
    base = dict(dt_hours=1.0, dev_band_ratio=0.1)
    r_off = run_spot_trading_analysis(
        spot_cfg,
        p_da=p_da,
        p_rt=p_rt,
        params=SpotSettlementParams(**base, dev_penalty_yuan_per_kwh=0.5, mpc_consider_dev_penalty=False),
    )
    r_on = run_spot_trading_analysis(
        spot_cfg,
        p_da=p_da,
        p_rt=p_rt,
        params=SpotSettlementParams(**base, dev_penalty_yuan_per_kwh=0.5, mpc_consider_dev_penalty=True),
    )
    df = r_off.hourly_df
    q_da = df["日前中标放电(kWh)"] - df["日前中标充电(kWh)"]
    q_m = df["MPC实际放电(kWh)"] - df["MPC实际充电(kWh)"]
    manual_pen = float(np.sum(np.maximum(0.0, np.abs(q_m - q_da) - 0.1 * np.abs(q_da)) * 0.5))
    mpc_row = r_off.strategy_compare_df.loc[r_off.strategy_compare_df["策略键"] == "mpc"].iloc[0]
    assert abs(mpc_row["偏差考核罚款(元)"] - manual_pen) < 1e-6
    assert r_on.summary["mpc_penalty_yuan"] <= r_off.summary["mpc_penalty_yuan"] + 1e-6


def test_reproducibility_config_fingerprint_and_invalid_inputs(spot_cfg):
    """同种子同参数 100% 可复现、不改动主配置指纹，非法参数明确抛 ValueError。"""
    fp_before = spot_cfg.fingerprint()
    r1 = run_spot_trading_analysis(spot_cfg, days=2, seed=5)
    r2 = run_spot_trading_analysis(spot_cfg, days=2, seed=5)
    assert r1.summary == r2.summary
    assert spot_cfg.fingerprint() == fp_before
    assert "合成演示" in str(r1.summary["price_source_note"])

    with pytest.raises(ValueError):
        run_spot_trading_analysis(spot_cfg, p_da=np.ones(3), p_rt=np.ones(3))
    with pytest.raises(ValueError):
        run_spot_trading_analysis(spot_cfg, p_da=np.ones(10), p_rt=np.ones(9))
    with pytest.raises(ValueError):
        SpotSettlementParams(dev_penalty_yuan_per_kwh=-0.1)
    with pytest.raises(ValueError):
        SpotSettlementParams(known_rt_hours=12.0, horizon_hours=6.0)
    with pytest.raises(ValueError):
        make_demo_spot_prices(days=0)


@pytest.mark.parametrize("pen_rate", [0.0, 0.15, 0.5, 2.0])
def test_perfect_is_global_upper_bound_under_any_penalty(spot_cfg, pen_rate):
    """硬不变量：对任意考核费率与免考带宽，精确凸分段线性上界 perfect ≥ max(MPC, 静态日前)。"""
    p_da, p_rt = make_demo_spot_prices(days=2, seed=31, volatility=0.8, spike_strength=1.8)
    res = run_spot_trading_analysis(
        spot_cfg,
        p_da=p_da,
        p_rt=p_rt,
        params=SpotSettlementParams(dev_penalty_yuan_per_kwh=pen_rate, dev_band_ratio=0.05),
    )
    s = res.summary
    assert s["perfect_net_revenue_yuan"] >= max(s["mpc_net_revenue_yuan"], s["da_net_revenue_yuan"]) - 1e-5


def test_default_battery_milp_strict_no_simultaneous_regression():
    """回归测试：非理想效率 + SOC 0.1–0.9 上限约束下，MILP 0-1 硬互斥使任意时段 min(c,d)=0（封死充放虚耗漏洞）。"""
    cfg = get_preset("two_charge_two_discharge").to_config()
    res = run_spot_trading_analysis(cfg, days=3, seed=42, volatility=0.35)
    s = res.summary
    assert s["max_simultaneous_cd_kwh"] < 1e-8
    assert s["max_strategy_total_simultaneous_kwh"] < 1e-8
    df = res.hourly_df
    for ccol, dcol in (
        ("MPC实际充电(kWh)", "MPC实际放电(kWh)"),
        ("完美预见充电(kWh)", "完美预见放电(kWh)"),
        ("日前中标充电(kWh)", "日前中标放电(kWh)"),
    ):
        overlap = np.minimum(df[ccol].to_numpy(), df[dcol].to_numpy())
        assert float(np.max(overlap)) < 1e-8
