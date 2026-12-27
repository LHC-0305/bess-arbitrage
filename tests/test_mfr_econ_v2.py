"""MFR-Econ v2 精确包络调节器的解析手算、物理保护、消融与非预见单元测试。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from bess_arbitrage.causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    generate_causal_price_process,
)
from bess_arbitrage.mfr_econ_v2 import MFREconConfig, compute_mfr_econ_action
from bess_arbitrage.mfr_governor import MFRConfig, run_mfr_guarded_rollout
from bess_arbitrage.snap_guard import run_snap_guard_rollout
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def phys_and_cfg():
    cfg = get_preset("two_charge_two_discharge").to_config()
    phys = BatteryPhysics.from_config(cfg, 1.0)
    return phys, cfg


def test_econ_config_validation() -> None:
    with pytest.raises(ValueError):
        MFREconConfig(lookahead_hours=0.0)
    with pytest.raises(ValueError):
        MFREconConfig(min_excess_kwh=-1.0)
    with pytest.raises(ValueError):
        MFREconConfig(defer_da_charge_period_ratio=1.2)


def test_disabled_and_within_envelope_passthrough(phys_and_cfg) -> None:
    phys, _ = phys_and_cfg
    b_da = np.zeros(100)
    b_da[5:9] = 100.0  # 未来累计内部充电 400 kWh
    # enabled=False 原样返回
    off = compute_mfr_econ_action(50.0, 0.0, e_now=850.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys, econ_cfg=MFREconConfig(enabled=False))
    assert off["intervened"] is False and off["c_kwh"] == 50.0 and off["d_kwh"] == 0.0
    # e_now=400 远低于安全上限 e_max-400（本例 phys.e_max 为 900 时 u_safe=500），原请求充 50 不越界
    on = compute_mfr_econ_action(50.0, 0.0, e_now=400.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys, econ_cfg=MFREconConfig())
    assert on["intervened"] is False and on["c_kwh"] == 50.0


def test_v2_no_intervention_when_existing_discharge_already_fits(phys_and_cfg) -> None:
    """核心区别：原请求本身就在放电且动作后不越界时，v2 原样放行不强行加码（区别于 v1 线性斜率要求）。"""
    phys, _ = phys_and_cfg
    b_da = np.zeros(100)
    b_da[1:4] = 100.0  # 未来需预留 300 kWh 内部空间，u_safe = e_max - 300
    u_safe = float(phys.e_max) - 300.0
    e_now = u_safe + 40.0  # 动作前虽高于 u_safe，但本步计划放电足够多
    # 内部净释放需 > 40 kWh 即落到 u_safe 以下；取交流放电 80 kWh（受 phys 功率限制时取较小值）
    d_req = min(float(phys.p_slot_e), 90.0)
    de_req = -d_req / phys.eta_d
    out = compute_mfr_econ_action(0.0, d_req, e_now=e_now, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys)
    if e_now + de_req - u_safe <= 2.0:
        assert out["intervened"] is False and out["d_kwh"] == pytest.approx(d_req)


def test_limit_charge_first_without_unnecessary_discharge(phys_and_cfg) -> None:
    """只需少充一点即可回到包络时，绝不清零充电反放，输出严格互斥且回到目标包络内。"""
    phys, _ = phys_and_cfg
    b_da = np.zeros(100)
    b_da[1:5] = 120.0  # 未来累计充电 480 kWh，u_safe 较低
    u_safe = float(phys.e_max) - 480.0
    e_now = u_safe - 10.0  # 当前距上界只剩 10 kWh 内部空间
    c_req = 100.0  # 原请求交流充电 100 kWh，超出空间
    out = compute_mfr_econ_action(c_req, 0.0, e_now=e_now, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys)
    assert out["action_type"] == "limit_charge" and out["intervened"] is True
    assert out["d_kwh"] == pytest.approx(0.0)
    assert 0.0 <= out["c_kwh"] < c_req
    # 削减后 e_now + η_c*c_out 应不超过 u_safe + 0.5*min_excess + 1e-6
    e_end = e_now + phys.eta_c * out["c_kwh"]
    assert e_end <= u_safe + 0.5 * 2.0 + 1e-6


def test_pre_discharge_caps_by_soc_budget_and_power(phys_and_cfg) -> None:
    phys, _ = phys_and_cfg
    b_da = np.zeros(100)
    b_da[2:6] = 150.0  # 未来计划强充电导致安全包络很低
    u_safe = float(phys.e_max) - 600.0
    e_now = min(float(phys.e_max), max(float(phys.e_min) + 150.0, u_safe + 250.0))
    # 日放电剩余配额仅 12 kWh（daily_dis_budget - used - rem = 12）
    used = float(phys.daily_dis_budget) - 12.0
    out = compute_mfr_econ_action(0.0, 0.0, e_now=e_now, used_dis_day_kwh=used, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys)
    assert out["action_type"] == "pre_discharge"
    assert out["d_kwh"] <= 12.0 + 1e-9 and out["d_kwh"] <= float(phys.p_slot_e) + 1e-9
    # SOC 下限约束测试：e_now 贴 e_min
    e_low = float(phys.e_min) + 1.0
    out_low = compute_mfr_econ_action(0.0, 0.0, e_now=e_low, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys)
    assert out_low["d_kwh"] <= 1.0 * float(phys.eta_d) + 1e-9


def test_mutual_exclusion_and_power_cap_random_inputs(phys_and_cfg) -> None:
    phys, _ = phys_and_cfg
    rng = np.random.default_rng(12345)
    b_da = rng.normal(15.0, 120.0, size=200)
    for t in range(0, 150, 7):
        out = compute_mfr_econ_action(
            float(rng.uniform(0, 600)), float(rng.uniform(0, 600)),
            e_now=float(rng.uniform(phys.e_min, phys.e_max)), used_dis_day_kwh=float(rng.uniform(0, 500)),
            rem_da_dis_kwh=float(rng.uniform(0, 500)), t=t, b_da=b_da, phys=phys,
        )
        assert out["c_kwh"] >= 0.0 and out["d_kwh"] >= 0.0
        assert min(out["c_kwh"], out["d_kwh"]) <= 1e-12
        assert max(out["c_kwh"], out["d_kwh"]) <= float(phys.p_slot_e) + 1e-9


def test_defer_ratio_sensitivity_in_da_charge_period(phys_and_cfg) -> None:
    phys, _ = phys_and_cfg
    b_da = np.zeros(100)
    b_da[0] = 120.0  # 当前步是日前净充电时段
    b_da[3:7] = [200.0, 200.0, 150.0, 100.0]
    d0 = compute_mfr_econ_action(100.0, 0.0, e_now=820.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys, econ_cfg=MFREconConfig(defer_da_charge_period_ratio=0.0))
    d1 = compute_mfr_econ_action(100.0, 0.0, e_now=820.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0, t=0, b_da=b_da, phys=phys, econ_cfg=MFREconConfig(defer_da_charge_period_ratio=1.0))
    assert d0["d_kwh"] > d1["d_kwh"] + 1.0


def _market_cfg() -> CausalMarketConfig:
    return CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)


def test_closed_loop_disabled_equivalence_to_safe_zero_diff(phys_and_cfg) -> None:
    _, cfg = phys_and_cfg
    data = generate_causal_price_process(days=5, dt_hours=1.0, seed=51001, volatility=8.0)
    r_safe = run_snap_guard_rollout(cfg, data, strategy="deliver_safe", cfg=_market_cfg(), base_seed=9051001)
    r_v1_off = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(enabled=False), cfg=_market_cfg(), base_seed=9051001)
    r_v2_off = run_mfr_guarded_rollout(cfg, data, mfr_v2_cfg=MFREconConfig(enabled=False), cfg=_market_cfg(), base_seed=9051001)
    assert np.max(np.abs(r_v1_off["daily_net_yuan"] - r_safe["daily_net_yuan"])) == pytest.approx(0.0, abs=1e-9)
    assert np.max(np.abs(r_v2_off["daily_net_yuan"] - r_safe["daily_net_yuan"])) == pytest.approx(0.0, abs=1e-9)


def test_closed_loop_v2_physical_settlement_and_mode_counts(phys_and_cfg) -> None:
    _, cfg = phys_and_cfg
    data = generate_causal_price_process(days=6, dt_hours=1.0, seed=830034, volatility=12.0)
    out = run_mfr_guarded_rollout(cfg, data, mfr_v2_cfg=MFREconConfig(), cfg=_market_cfg(), base_seed=888000 + 830034)
    s = out["summary"]
    assert s["strategy"] == "deliver_safe_mfr_econ" and s["mfr_version"] == "econ_v2"
    assert s["max_soc_violation_kwh"] < 1e-6
    assert s["max_power_violation_kwh"] < 1e-6
    assert s["simultaneous_charge_discharge_kwh"] < 1e-6
    assert s["max_daily_budget_violation_kwh"] < 1e-6
    assert s["settlement_identity_residual_yuan"] < 1e-6
    assert s["mfr_limit_charge_hours"] + s["mfr_pre_discharge_hours"] == s["mfr_intervened_hours"]
    # 默认 v1 标签保持不变
    out_v1 = run_mfr_guarded_rollout(cfg, data, mfr_cfg=MFRConfig(), cfg=_market_cfg(), base_seed=888000 + 830034)
    assert out_v1["strategy"] == "deliver_safe_mfr" and out_v1["summary"]["mfr_version"] == "v1"


def test_non_anticipation_v2_future_rt_tamper_strict_zero(phys_and_cfg) -> None:
    _, cfg = phys_and_cfg
    cm = _market_cfg()
    data = generate_causal_price_process(days=6, dt_hours=1.0, seed=51009, volatility=10.0)
    cut = 50
    ra = run_mfr_guarded_rollout(cfg, data, mfr_v2_cfg=MFREconConfig(), cfg=cm, base_seed=9902)
    p_alt = np.asarray(data.p_rt).copy()
    rng = np.random.default_rng(777)
    p_alt[cut + 1 :] += rng.normal(0.0, 18.0, size=p_alt.size - cut - 1) - 6.0
    rb = run_mfr_guarded_rollout(cfg, replace(data, p_rt=p_alt), mfr_v2_cfg=MFREconConfig(), cfg=cm, base_seed=9902)
    assert float(np.max(np.abs(ra["c_real"][: cut + 1] - rb["c_real"][: cut + 1]))) == 0.0
    assert float(np.max(np.abs(ra["d_real"][: cut + 1] - rb["d_real"][: cut + 1]))) == 0.0
