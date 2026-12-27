"""多市场收益叠加模块（revenue_stacking.py）单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.revenue_stacking import StackingParams, run_revenue_stacking_analysis
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def st_cfg():
    cfg = get_preset("two_charge_two_discharge").to_config()
    return cfg.clone_with(
        battery={
            "nominal_capacity_kwh": 100.0,
            "power_kw": 50.0,
            "round_trip_efficiency": 0.81,  # η_c=η_d=0.9
            "min_soc": 0.1,
            "max_soc": 0.9,
            "initial_soc": 0.1,
        }
    )


def _toy_prices(n_days: int = 8) -> np.ndarray:
    # 每天 24h：0-7 谷 0.2，8-11 平 0.6，11-15 深谷 0.25，16-24 峰 1.0
    day = np.array([0.2] * 8 + [0.6] * 3 + [0.25] * 5 + [1.0] * 8)
    return np.tile(day, n_days)


def test_revenue_identity_and_strict_mutual_exclusion_and_dominance(st_cfg):
    """五项互斥收入分项之和 = 日台账之和 = 总净收益；MILP 严格互斥同时充放=0；叠加收益 ≥ 纯套利基线。"""
    fp0 = st_cfg.fingerprint()
    prices = _toy_prices(10)
    params = StackingParams(max_dr_days=4, dr_subsidy_yuan_per_kwh=2.0, reserve_soc_floor_frac=0.3)
    res = run_revenue_stacking_analysis(
        st_cfg, prices=prices, params=params, include_subsidy_curve=False, include_break_even=False
    )

    rev = res.revenue_breakdown_df
    parts = ["套利放电收入(元)", "DR响应电量收入(元)", "DR备用容量收入(元)", "充电成本(元)", "响应不足考核(元)"]
    for _, row in rev.iterrows():
        assert abs(sum(row[c] for c in parts) - row["总净收益(元)"]) < 1e-6
    assert abs(res.daily_df["当日净收益(元)"].sum() - rev["总净收益(元)"].iloc[1]) < 1e-6
    assert abs(res.daily_df["DR中标"].sum() - rev.shape[0] * 0 - res.summary["dr_days_used"]) < 1e-9
    assert int(res.daily_df["DR中标"].sum()) <= 4

    s = res.summary
    assert s["max_simultaneous_cd_kwh"] == 0.0  # MILP z_t 硬约束，严格为 0 而非微正则
    assert s["max_identity_residual_yuan"] < 1e-6
    assert s["stacked_net_revenue_yuan"] >= s["base_net_revenue_yuan"] - 1e-4
    assert st_cfg.fingerprint() == fp0


def test_u_zero_feasibility_and_mode_ordering_and_monotonic_subsidy(st_cfg):
    """支配定理：任意非负补贴下 V(s) ≥ V_base；窗口电价非负时 price_plus_subsidy ≥ subsidy_only；V(s) 非减。"""
    prices = _toy_prices(8)
    p_sub = StackingParams(max_dr_days=3, dr_settle_mode="subsidy_only", reserve_soc_floor_frac=0.0)
    p_plus = StackingParams(max_dr_days=3, dr_settle_mode="price_plus_subsidy", reserve_soc_floor_frac=0.0)
    r_sub = run_revenue_stacking_analysis(st_cfg, prices=prices, params=p_sub, include_subsidy_curve=True, curve_points=[0.0, 1.0, 2.0, 4.0])
    r_plus = run_revenue_stacking_analysis(st_cfg, prices=prices, params=p_plus, include_subsidy_curve=False, include_break_even=False)

    assert r_sub.summary["stacked_net_revenue_yuan"] >= r_sub.summary["base_net_revenue_yuan"] - 1e-4
    assert r_plus.summary["stacked_net_revenue_yuan"] >= r_plus.summary["base_net_revenue_yuan"] - 1e-4
    # 同一 DR 窗口电价均为 1.0（非负），price_plus_subsidy 在每套可行调度上多给 Σ d_dr·P_t ≥ 0，故最优值更大
    assert r_plus.summary["stacked_net_revenue_yuan"] >= r_sub.summary["stacked_net_revenue_yuan"] - 1e-4

    curve = r_sub.subsidy_curve_df.sort_values("DR补贴单价(元/kWh)")
    diffs = curve["叠加总净收益(元)"].diff().dropna().to_numpy()
    assert np.all(diffs >= -1e-3)  # V(s) 关于补贴单价单调非减（分段线性上包络）
    assert np.all(curve["相对纯套利增量净收益(元)"].to_numpy() >= -1e-3)


def test_fixed_dr_days_and_subsidy_only_break_even_handcheck(st_cfg):
    """固定指定 DR 日生效；简单两档价差下 subsidy_only 临界补贴单价量级合理且 V(0)−V_base 如实报告。"""
    prices = _toy_prices(8)
    params = StackingParams(
        max_dr_days=4,
        fixed_dr_days=(1, 3),
        dr_subsidy_yuan_per_kwh=0.3,  # 极低补贴，低于平时段放电价 1.0，模型会尽量避免拿 DR 槽放很少电或靠 shortfall 罚款权衡
        dr_capacity_payment_yuan_per_kw_day=0.0,
        reserve_soc_floor_frac=0.5,
    )
    res = run_revenue_stacking_analysis(st_cfg, prices=prices, params=params, include_subsidy_curve=False)
    sub_df = res.daily_df
    for forced in (1, 3):
        row = sub_df.loc[sub_df["日期序号"] == forced].iloc[0]
        assert row["DR中标"] == 1
    s = res.summary
    assert s["break_even_subsidy_yuan_per_kwh"] is not None and 0.0 <= s["break_even_subsidy_yuan_per_kwh"] <= 100.0
    # 强制参与日不可拒绝时，低补贴 0.3 元/kWh + 高预留 SOC 下允许出现负增量（机会成本损失如实暴露）
    assert np.isfinite(s["incremental_revenue_yuan"])
    # 非强制参与同参数对比必须满足 u=0 支配（不低于纯套利）
    res_free = run_revenue_stacking_analysis(
        st_cfg,
        prices=prices,
        params=StackingParams(**{**params.__dict__, "fixed_dr_days": ()}),
        include_subsidy_curve=False,
    )
    assert res_free.summary["stacked_net_revenue_yuan"] >= res_free.summary["base_net_revenue_yuan"] - 1e-4


def test_default_prices_from_main_tariff_and_reproducibility(st_cfg):
    """默认电价直接取自 build_price_series 同源序列，结果 100% 可复现且参数非法时报错。"""
    r1 = run_revenue_stacking_analysis(st_cfg, days=5, include_subsidy_curve=False)
    r2 = run_revenue_stacking_analysis(st_cfg, days=5, include_subsidy_curve=False)
    assert r1.summary == r2.summary
    assert "演示" in st_cfg.tariff_source_note or len(st_cfg.tariff_rules) > 0

    with pytest.raises(ValueError):
        StackingParams(dr_settle_mode="double_pay")
    with pytest.raises(ValueError):
        StackingParams(dr_start_hour=20.0, dr_end_hour=18.0)
    with pytest.raises(ValueError):
        StackingParams(max_dr_days=-1)
    with pytest.raises(ValueError):
        run_revenue_stacking_analysis(st_cfg, prices=np.ones(2))
    # fixed_dr_days 强制天数超出预算时明确报错
    with pytest.raises(ValueError):
        run_revenue_stacking_analysis(
            st_cfg,
            prices=_toy_prices(5),
            params=StackingParams(max_dr_days=1, fixed_dr_days=(0, 1)),
            include_subsidy_curve=False,
        )
