"""DELIVER-Guard 多层防御风控策略引擎（snap_guard.py）单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    generate_causal_price_process,
    settle_two_settlement,
)
from bess_arbitrage.snap_guard import (
    SnapGuardConfig,
    apply_corridor_to_power,
    compute_corridor_delta_e_bounds,
    compute_nav_alpha,
    get_snap_guard_preset,
    list_snap_guard_strategies,
    non_anticipation_snap_guard_check,
    run_snap_guard_rollout,
)
from bess_arbitrage.tariff import get_preset


def _fast_inputs(days: int = 5, seed: int = 830101, vol: float = 8.0):
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=12, dev_penalty_yuan_per_kwh=0.15
    )
    data = generate_causal_price_process(days=days, dt_hours=1.0, seed=seed, volatility=vol)
    return cfg_main, cfg_m, data


def test_presets_registered_and_valid():
    names = list_snap_guard_strategies()
    assert set(names) == {"deliver_safe", "deliver_boost"}
    safe = get_snap_guard_preset("deliver_safe")
    boost = get_snap_guard_preset("deliver_boost")
    assert safe.parb_enabled is True and safe.alpha_stop_yuan == 100.0
    assert boost.parb_enabled is False and boost.risk_aversion_lambda == 0.25
    with pytest.raises(ValueError):
        get_snap_guard_preset("not_a_mode")


def test_corridor_pure_function_deliverability_invariant():
    """数学定理级不变量测试：只要起点在安全走廊内且走廊上下界非冲突，沿纯日前轨迹走不越界。

    反向验证：若当前 SOC 高于安全上限 e_hi_safe，则 de_upper 必为 0（绝不继续净充电加码），
    且算法绝不强迫在负电价下放电（区间允许 ΔE = 0 静止不动）。
    """
    rng = np.random.default_rng(42)
    e_min, e_max = 100.0, 900.0
    for _ in range(500):
        K = int(rng.integers(1, 16))
        # 随机构造日前净内部能量增量序列（包含正充电与负放电）
        b_seq = rng.uniform(-180.0, 180.0, size=K)
        de_lo, de_up, e_lo_safe, e_hi_safe = compute_corridor_delta_e_bounds(
            400.0, b_seq, e_min=e_min, e_max=e_max
        )
        # 对任意落在非冲突区间 [max(e_min, e_lo_safe), min(e_max, e_hi_safe)] 内的起点验证不变量
        s_lo = max(e_min, e_lo_safe)
        s_hi = min(e_max, e_hi_safe)
        if s_lo <= s_hi and de_lo <= de_up:
            for e_start in (s_lo, 0.5 * (s_lo + s_hi), s_hi):
                d_lo_c, d_up_c, _, _ = compute_corridor_delta_e_bounds(
                    e_start, b_seq, e_min=e_min, e_max=e_max
                )
                for frac in (0.0, 0.5, 1.0):
                    de = d_lo_c + frac * (d_up_c - d_lo_c)
                    e_after = e_start + de
                    # 沿纯日前轨迹推演后续 K 步 SOC
                    e_track = e_after + np.cumsum(b_seq)
                    assert np.all(e_track <= e_max + 1e-9)
                    assert np.all(e_track >= e_min - 1e-9)

    # 超出上限时禁止净充电且不强迫放电
    de_lo, de_up, _, e_hi_safe = compute_corridor_delta_e_bounds(
        e_now=850.0, b_da_after=[100.0, 100.0, 100.0], e_min=e_min, e_max=e_max
    )
    assert e_hi_safe == 600.0
    assert de_up == 0.0 and de_lo <= 0.0  # 只允许放电或静止（含 ΔE=0），禁止净充电
    assert de_lo <= 0.0 <= de_up


def test_apply_corridor_to_power_never_forces_sell_at_loss_and_stays_physical():
    """高 SOC 时大额充电请求被裁剪为零充电，且不要求净放电；返回功率非负不互斥。"""
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    phys = BatteryPhysics.from_config(cfg_main, 1.0)
    # 未来 3 小时日前各充 300 内部电量 -> m_up=900 -> e_hi_safe = 900 - 900 = 0（极端紧缩）
    c_adj, d_adj, clipped = apply_corridor_to_power(
        400.0, 0.0, e_now=500.0, b_da_after=[300.0, 300.0, 300.0], phys=phys
    )
    assert clipped is True
    assert c_adj == pytest.approx(0.0, abs=1e-12)
    assert d_adj == pytest.approx(0.0, abs=1e-12)


def test_nav_alpha_identity_and_inventory_pricing():
    """NAV Alpha 在库存相同时等于现金流差，库存不同时按交流可变现价值折算。"""
    # 库存相同：直接等于现金流差
    assert compute_nav_alpha(950.0, 830.0, e_act=300.0, e_pass=300.0, eta_d=0.9, p_rt_now=-1.5) == pytest.approx(120.0)
    # 多囤 90 kWh 内部电量，放电效率 0.9 则相当于 100 kWh 交流电；现价 -2.0 元/kWh 时库存估值 -200 元
    val = compute_nav_alpha(100.0, 50.0, e_act=390.0, e_pass=300.0, eta_d=0.9, p_rt_now=-2.0)
    assert val == pytest.approx(50.0 - 200.0)
    with pytest.raises(ValueError):
        compute_nav_alpha(0.0, 0.0, e_act=0.0, e_pass=0.0, eta_d=0.0, p_rt_now=1.0)


@pytest.mark.parametrize("strategy", ["deliver_safe", "deliver_boost"])
def test_physics_and_cashflow_reconciliation(strategy):
    """物理安全（SOC、功率、零同时充放、日放电配额）与双结算现金流逐日对账恒等。"""
    cfg_main, cfg_m, data = _fast_inputs(days=6, seed=830102)
    res = run_snap_guard_rollout(cfg_main, data, strategy=strategy, cfg=cfg_m, base_seed=1234)
    sm = res["summary"]
    c_r, d_r = res["c_real"], res["d_real"]
    phys = BatteryPhysics.from_config(cfg_main, cfg_m.dt_hours)
    e_trace = phys.s_init + np.cumsum(phys.eta_c * c_r - d_r / phys.eta_d)
    assert np.all(e_trace >= phys.e_min - 1e-6)
    assert np.all(e_trace <= phys.e_max + 1e-6)
    assert np.all(c_r <= phys.p_slot_e + 1e-6)
    assert np.all(d_r <= phys.p_slot_e + 1e-6)
    assert float(np.max(np.minimum(c_r, d_r))) <= 1e-9
    for d in range(data.days):
        sl = slice(d * cfg_m.steps_per_day, (d + 1) * cfg_m.steps_per_day)
        assert float(np.sum(d_r[sl])) <= phys.daily_dis_budget + 1e-6
    # 双结算恒等式与逐时独立公式对账
    st = settle_two_settlement(
        d_da=res["d_da"], c_da=res["c_da"], d_real=c_r * 0 + d_r,
        c_real=c_r, p_da=data.p_da, p_rt=data.p_rt, cfg=cfg_m,
    )
    assert abs(st["identity_residual_yuan"]) < 1e-8
    assert sm["max_soc_violation_kwh"] <= 1e-9
    assert sm["max_power_violation_kwh"] <= 1e-9
    assert sm["max_daily_budget_violation_kwh"] <= 1e-9
    assert sm["simultaneous_charge_discharge_kwh"] <= 1e-9

    q_da = res["d_da"] - res["c_da"]
    band = cfg_m.dev_band_ratio * np.abs(q_da) + cfg_m.dev_band_abs_kwh
    pen_vec = np.maximum(0.0, np.abs((d_r - c_r) - q_da) - band) * cfg_m.dev_penalty_yuan_per_kwh
    net_vec = (d_r - c_r) * data.p_rt - q_da * (data.p_rt - data.p_da) - cfg_m.charge_extra_fee_yuan_per_kwh * c_r - pen_vec
    spd = cfg_m.steps_per_day
    daily_manual = np.array([net_vec[d * spd : (d + 1) * spd].sum() for d in range(data.days)])
    assert np.max(np.abs(daily_manual - res["daily_net_yuan"])) < 1e-8
    assert abs(float(daily_manual.sum()) - float(st["r_net_settlement_yuan"])) < 1e-8


@pytest.mark.parametrize("strategy", ["deliver_safe", "deliver_boost"])
def test_non_anticipation_perturbation_exact_zero(strategy):
    """篡改 cut_step 之后的全部未来实时价格，历史充放动作必须严格逐位不变。"""
    cfg_main, cfg_m, data = _fast_inputs(days=5, seed=830103)
    for cut in (25, 73):
        out = non_anticipation_snap_guard_check(
            cfg_main, data, strategy=strategy, cut_step=cut, cfg=cfg_m, base_seed=909
        )
        assert out["max_delta_c_real_kwh"] == 0.0
        assert out["max_delta_d_real_kwh"] == 0.0


def test_seed_reproducibility_and_different_seeds_differ():
    """相同种子完全可复现，不同种子产生不同路径收益。"""
    cfg_main, cfg_m, _ = _fast_inputs(days=4)
    d1 = generate_causal_price_process(days=4, dt_hours=1.0, seed=830201, volatility=8.0)
    d2 = generate_causal_price_process(days=4, dt_hours=1.0, seed=830202, volatility=8.0)
    r1 = run_snap_guard_rollout(cfg_main, d1, strategy="deliver_safe", cfg=cfg_m, base_seed=555)
    r1_again = run_snap_guard_rollout(cfg_main, d1, strategy="deliver_safe", cfg=cfg_m, base_seed=555)
    r2 = run_snap_guard_rollout(cfg_main, d2, strategy="deliver_safe", cfg=cfg_m, base_seed=555)
    assert np.array_equal(r1["daily_net_yuan"], r1_again["daily_net_yuan"])
    assert np.array_equal(r1["c_real"], r1_again["c_real"])
    assert not np.allclose(r1["daily_net_yuan"], r2["daily_net_yuan"])


def test_custom_guard_config_overrides_preset():
    """自定义配置可覆盖预设，关闭熔断和走廊后行为变化且不报错。"""
    cfg_main, cfg_m, data = _fast_inputs(days=4, seed=830104)
    gc_off = SnapGuardConfig(
        n_scenarios=8, risk_aversion_lambda=0.2, parb_enabled=False,
        corridor_enabled=False, quota_protect_enabled=False, alpha_stop_yuan=None,
    )
    res = run_snap_guard_rollout(
        cfg_main, data, strategy="deliver_boost", guard_cfg=gc_off, cfg=cfg_m, base_seed=99
    )
    assert res["summary"]["tripped_days"] == 0
    assert res["summary"]["corridor_clipped_hours"] == 0
    assert np.all(np.isfinite(res["daily_net_yuan"]))


def test_invalid_guard_config_raises():
    with pytest.raises(ValueError):
        SnapGuardConfig(n_scenarios=1)
    with pytest.raises(ValueError):
        SnapGuardConfig(alpha_stop_yuan=-10.0)
    with pytest.raises(ValueError):
        SnapGuardConfig(catch_up_hours=0.0)
