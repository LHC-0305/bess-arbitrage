"""LP 调度解的物理与经济学不变量回归测试（防对倒微正则 + 自用优先上网保护）。

覆盖背景：
- 在现货负电价或高上网电价场景下，若仅依赖事后消除同时充放电，会使最终账单偏离 LP 最优目标；
  本模块锁定“LP 原始解即无同时充放、LP 变量结算与 finalize 完全一致”。
- “允许余电上网”的可行域必须包含“禁止余电上网”的可行域，保证允许上网的最优收益不低于禁止上网。
"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.load_profile import LOAD_PRESETS
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import PRESET_TARIFFS, get_preset


def _daytime_load_dict(**overrides) -> dict:
    p = LOAD_PRESETS["daytime_factory"]
    base = {
        "enabled": True,
        "source_type": "preset",
        "preset_key": "daytime_factory",
        "allow_grid_export": False,
        "feed_in_tariff_yuan_per_kwh": 0.0,
        "max_grid_import_kw": 1200.0,
        "source_note": p.source_note,
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("key", sorted(PRESET_TARIFFS))
def test_all_presets_lp_solution_has_zero_simultaneous_cycling(key: str) -> None:
    """四个内置电价预设（含现货负电价）下 LP 原始解即无同时充放，后处理不改变任何电量。"""
    cfg = get_preset(key).to_config().clone_with(
        financial={"project_years": 1},
        dispatch={"strategy": "lp"},
    )
    res = simulate_project(cfg, keep_hourly=True)
    h = res.hourly(1)
    simul_max = float(np.minimum(h["charge_power_kw"], h["discharge_power_kw"]).max())
    assert simul_max <= 1e-7
    assert float(res.operations[0].summary.get("simultaneous_intervals_solver_raw", 0.0)) == pytest.approx(
        0.0, abs=1e-6
    )


@pytest.mark.parametrize("strategy", ["lp", "rule"])
@pytest.mark.parametrize("feed_in", [0.30, 0.40, 0.45, 1.20])
def test_export_option_never_reduces_optimal_value_and_split_consistent(
    strategy: str, feed_in: float
) -> None:
    """允许上网（含上网价高于谷电触发自用保护阈值）总毛收益不低于严格防逆流，且自用/上网拆分自洽。"""
    base = get_preset("two_charge_two_discharge").to_config().clone_with(
        battery={"nominal_capacity_kwh": 3000.0, "power_kw": 1500.0},
        load=_daytime_load_dict(),
        financial={
            "project_years": 1,
            "unit_cost_yuan_per_wh": 0.85,
            "demand_charge_price_yuan_per_kw_month": 42.0,
        },
        dispatch={"strategy": strategy, "max_cycles_per_day": 2.0},
    )
    cfg_no = base.clone_with(
        load=_daytime_load_dict(allow_grid_export=False, feed_in_tariff_yuan_per_kwh=0.0)
    )
    cfg_yes = base.clone_with(
        load=_daytime_load_dict(allow_grid_export=True, feed_in_tariff_yuan_per_kwh=feed_in)
    )
    res_no = simulate_project(cfg_no, keep_hourly=True)
    res_yes = simulate_project(cfg_yes, keep_hourly=True)

    # LP 最优性单调不变量：开启上网的可行域包含禁止上网（de=0 恒可行），最优总毛收益不得变差
    # （容差覆盖 LP 微小防抖动正则）。注意该性质仅属于全局优化（LP）；规则策略按固定标签满功率放电，
    # 在允许低价上网时可能盲目多放贱卖或提前耗尽日循环预算而收益下降，因此不对规则强加全局单调性。
    tot_no = float(res_no.yearly["total_gross_benefit_yuan"].iloc[0])
    tot_yes = float(res_yes.yearly["total_gross_benefit_yuan"].iloc[0])
    if strategy == "lp":
        assert tot_yes >= tot_no - 2.0

    for cfg, res in ((cfg_no, res_no), (cfg_yes, res_yes)):
        h = res.hourly(1)
        dt_h = cfg.dispatch.interval_minutes / 60.0
        # 无同时充放电
        assert float(np.minimum(h["charge_power_kw"], h["discharge_power_kw"]).max()) <= 1e-7
        # 自用 + 上网 = 总交流放电，且自用不超过当期负荷
        assert np.allclose(
            h["self_use_discharge_kwh"] + h["export_discharge_kwh"],
            h["discharge_grid_kwh"],
            atol=1e-6,
        )
        assert float((h["self_use_discharge_kwh"] - h["load_kw"] * dt_h).max()) <= 1e-6
        if not cfg.load.allow_grid_export:
            assert float(h["export_discharge_kwh"].sum()) <= 1e-6
            assert float((h["discharge_power_kw"] - h["load_kw"]).max()) <= 1e-6
        else:
            # 自用优先上网保护：仅在 price >= feed_in 时段允许上网电量非零
            low_price_hours = h[h["price"] < feed_in - 1e-9]
            assert float(low_price_hours["export_discharge_kwh"].sum()) <= 1e-6

        # 现金流与电量收入严格对账：自用收入 + 上网收入 - 充电成本 = 首年电量毛收益
        su_rev = float((h["self_use_discharge_kwh"] * h["price"]).sum())
        fi_rev = float(h["export_discharge_kwh"].sum()) * cfg.load.feed_in_tariff_yuan_per_kwh
        ch_cost = float((h["charge_grid_kwh"] * h["price"]).sum())
        assert su_rev + fi_rev - ch_cost == pytest.approx(
            float(res.yearly["gross_arbitrage_yuan"].iloc[0]), rel=1e-9, abs=1e-4
        )


def test_non_trivial_export_only_when_economically_rational() -> None:
    """大容量配比下：低于午间谷电往返度电成本时不上网；高于盈亏线时纯增量上网且不挤占自用。"""
    base = get_preset("two_charge_two_discharge").to_config().clone_with(
        battery={"nominal_capacity_kwh": 3000.0, "power_kw": 1500.0},
        load=_daytime_load_dict(),
        financial={
            "project_years": 10,
            "unit_cost_yuan_per_wh": 0.85,
            "demand_charge_price_yuan_per_kw_month": 42.0,
        },
        dispatch={"max_cycles_per_day": 2.0},
    )
    res_no = simulate_project(
        base.clone_with(load=_daytime_load_dict(allow_grid_export=False)), keep_hourly=True
    )
    # 午间谷价 0.38 元/kWh，往返效率约 0.88 时度电成本约 0.43 元/kWh；0.30 上网无利可图
    res_low = simulate_project(
        base.clone_with(
            load=_daytime_load_dict(allow_grid_export=True, feed_in_tariff_yuan_per_kwh=0.30)
        ),
        keep_hourly=True,
    )
    # 0.45 高于往返度电成本：额外循环全部上网，自用不减少，总收益提升
    res_high = simulate_project(
        base.clone_with(
            load=_daytime_load_dict(allow_grid_export=True, feed_in_tariff_yuan_per_kwh=0.45)
        ),
        keep_hourly=True,
    )

    m_no, m_low, m_high = res_no.metrics, res_low.metrics, res_high.metrics
    assert m_low["first_year_export_discharge_kwh"] == pytest.approx(0.0, abs=1e-4)
    assert m_low["first_year_total_gross_benefit_yuan"] == pytest.approx(
        m_no["first_year_total_gross_benefit_yuan"], abs=1.0
    )

    assert m_high["first_year_export_discharge_kwh"] > 100_000.0
    assert m_high["first_year_self_use_ratio"] < 0.95
    # 自用消纳电量不因上网而减少（1 kWh 以内浮点容差）
    assert m_high["first_year_self_use_discharge_kwh"] >= m_no["first_year_self_use_discharge_kwh"] - 1.0
    # 上网收入为正且严格增加首年总毛收益
    h_high = res_high.hourly(1)
    expected_feed_in_rev = float(h_high["export_discharge_kwh"].sum()) * 0.45
    assert expected_feed_in_rev > 0.0
    assert m_high["first_year_total_gross_benefit_yuan"] > m_no["first_year_total_gross_benefit_yuan"] + 1_000.0


def test_anti_simul_penalty_bound_analytical_endpoints() -> None:
    """数值验证防对倒微正则推导：对正/零/负最低电价与多种 RTE，两端点目标增量均严格为负。"""
    import numpy as np

    from bess_arbitrage.dispatch import _anti_simul_penalty

    for rte in (0.64, 0.81, 0.88, 0.95):
        eta_c = eta_d = float(np.sqrt(rte))
        for min_p in (-0.5, -0.08, -0.01, 0.0, 0.2, 0.34):
            prices = np.array([min_p, min_p + 0.3, min_p + 0.8], dtype=float)
            pi_anti = _anti_simul_penalty(prices, eta_c, eta_d)
            assert pi_anti >= 1e-5 - 1e-15
            for obj_pen in (0.0, 0.05, 0.2):
                pen_total = max(0.0, obj_pen) + pi_anti
                for p_t in prices:
                    # f_s = 1（全自用端点）
                    dz_self = -p_t * (1 - rte) - rte * pen_total - 1e-6
                    assert dz_self <= -rte * 1e-5 - 1e-6 + 1e-12 < 0
                    # f_s = 0（允许上网且满足自用优先上网保护 p_t >= p_feed 的情形）
                    p_feed = p_t  # 最不利边界：p_feed 取到允许上网的上界 p_t
                    dz_exp = -p_t - 1e-6 + rte * p_feed - rte * pen_total
                    assert dz_exp <= -rte * 1e-5 - 1e-6 + 1e-12 < 0
                    # f_s = 0.5 仿射内插同样 < 0
                    dz_half = 0.5 * dz_self + 0.5 * dz_exp
                    assert dz_half < 0
