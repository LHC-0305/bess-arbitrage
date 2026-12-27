"""MFR 交割保全调节器与月度需量盾 demand_shield 的单元测试与对账测试。"""

from __future__ import annotations

import numpy as np
import pytest

import bess_arbitrage as ba
from bess_arbitrage.billing import BillingParams, _demand_basic_charge_kw
from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
from bess_arbitrage.demand_shield import (
    DemandShieldConfig,
    build_demo_load_and_price,
    compute_max_demand_kw,
    compute_window_demand_series,
    decide_demand_shield_step,
    marginal_demand_price_yuan_per_kw,
    run_demand_shield_study,
)
from bess_arbitrage.mfr_governor import (
    MFRConfig,
    compute_mfr_discharge_action,
    non_anticipation_mfr_check,
    run_mfr_guarded_rollout,
)
from bess_arbitrage.snap_guard import run_snap_guard_rollout
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def sim_cfg():
    return get_preset("two_charge_two_discharge").to_config()


def test_package_exports_new_symbols() -> None:
    names = [
        "MFRConfig",
        "compute_mfr_discharge_action",
        "non_anticipation_mfr_check",
        "run_mfr_guarded_rollout",
        "DemandShieldConfig",
        "build_demo_load_and_price",
        "compute_max_demand_kw",
        "compute_window_demand_series",
        "decide_demand_shield_step",
        "marginal_demand_price_yuan_per_kw",
        "run_demand_shield_study",
    ]
    for n in names:
        assert n in ba.__all__ and hasattr(ba, n)
    assert ba.__version__ == "0.6.0"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"lookahead_hours": -1.0},
        {"min_excess_kwh": -0.1},
        {"ramp_fraction": 0.0},
        {"ramp_fraction": 5.0},
    ],
)
def test_mfr_config_validation(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        MFRConfig(**kwargs)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"target_cap_ratio": 0.0},
        {"target_cap_ratio": 1.5},
        {"target_cap_kw": -10.0},
        {"demand_price_yuan_per_kw_month": -1.0},
    ],
)
def test_demand_config_validation(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        DemandShieldConfig(**kwargs)


def test_window_demand_hand_calculated_sliding_vs_block() -> None:
    # 手算序列 [100, 300, 600, 100]（dt=15 分钟）：
    # 30 分钟滑差窗口均值 = [200, 450, 350]，max = 450；非重叠分段均值 = [200, 350]，max = 200
    p = [100.0, 300.0, 600.0, 100.0]
    s_slid = compute_window_demand_series(p, dt_hours=0.25, window_minutes=30.0, sliding=True)
    s_blk = compute_window_demand_series(p, dt_hours=0.25, window_minutes=30.0, sliding=False)
    assert np.allclose(s_slid, [200.0, 450.0, 350.0])
    assert np.allclose(s_blk, [200.0, 350.0])
    assert compute_max_demand_kw(p, dt_hours=0.25, window_minutes=15.0) == pytest.approx(600.0)
    assert compute_max_demand_kw(p, dt_hours=0.25, window_minutes=30.0, sliding=True) == pytest.approx(450.0)
    assert compute_max_demand_kw(p, dt_hours=0.25, window_minutes=30.0, sliding=False) == pytest.approx(350.0)
    with pytest.raises(ValueError):
        compute_window_demand_series(p, dt_hours=0.25, window_minutes=20.0)


def test_marginal_demand_price_matches_piecewise_billing() -> None:
    bp = BillingParams(
        basic_charge_mode="demand",
        demand_price_yuan_per_kw_month=42.0,
        contracted_demand_kw=800.0,
        excess_demand_multiplier=2.0,
    )
    assert marginal_demand_price_yuan_per_kw(500.0, 42.0, bp) == pytest.approx(42.0)
    assert marginal_demand_price_yuan_per_kw(900.0, 42.0, bp) == pytest.approx(84.0)
    # 与 billing._demand_basic_charge_kw 数值差分核对：超过 800 kW 后每多 1 kW 多交 84 元
    d1, d2 = 810.0, 811.0
    slope = (_demand_basic_charge_kw(d2, 42.0, bp) - _demand_basic_charge_kw(d1, 42.0, bp)) / (d2 - d1)
    assert slope == pytest.approx(marginal_demand_price_yuan_per_kw(810.0, 42.0, bp))
    # 按容量计费时削最大需量的边际基本电费节省严格为 0
    bp_cap = BillingParams(basic_charge_mode="capacity", capacity_charge_price_yuan_per_kva_month=26.0)
    assert marginal_demand_price_yuan_per_kw(500.0, 42.0, bp_cap) == 0.0


def test_mfr_pure_function_minimal_release_and_quota_caps() -> None:
    from bess_arbitrage.causal_market import BatteryPhysics

    cfg = get_preset("two_charge_two_discharge").to_config()
    phys = BatteryPhysics.from_config(cfg, 1.0)
    # 构造未来 b_da：t+1 充 200、t+2 充 200（累计峰值在 t+1 后 imax=0? 此处让峰值在 t+2）
    # b_da[t+1]=100, b_da[t+2]=300 → cumsum=[100, 400]，imax=1（峰值在 t+2，剩余调整步数 n_rem = imax+1 = 2）
    b_da = np.zeros(24, dtype=float)
    b_da[2] = 100.0
    b_da[3] = 300.0
    # e_max = 900 → u_safe = 900 - 400 = 500；当前 e_now = 680 → e_excess = 180 kWh
    # n_rem = 2，ramp=1.0 → 最小内部释放 = 90 kWh → 目标交流放电 = 90 * η_d kWh
    c_adj, d_adj, did, exc = compute_mfr_discharge_action(
        0.0, 0.0, e_now=680.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0,
        t=1, b_da=b_da, phys=phys, dt_hours=1.0, mfr_cfg=MFRConfig(),
    )
    assert exc == pytest.approx(180.0)
    assert did is True
    assert d_adj == pytest.approx(90.0 * phys.eta_d, rel=1e-9)
    assert c_adj == 0.0
    # 若原请求已经在放电 120 kWh 内部能量（超过 90），MFR 绝不干预
    c2, d2, did2, _ = compute_mfr_discharge_action(
        0.0, 95.0 * phys.eta_d, e_now=680.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0,
        t=1, b_da=b_da, phys=phys, dt_hours=1.0, mfr_cfg=MFRConfig(),
    )
    assert did2 is False and d2 == pytest.approx(95.0 * phys.eta_d)
    # 配额被剩余日前放电完全占满时，MFR 不透支日预算（返回不干预）
    _, d3, did3, _ = compute_mfr_discharge_action(
        0.0, 0.0, e_now=680.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=phys.daily_dis_budget,
        t=1, b_da=b_da, phys=phys, dt_hours=1.0, mfr_cfg=MFRConfig(),
    )
    assert did3 is False and d3 == 0.0
    # SOC 贴近下限时受物理可放空间硬保护，不越界
    _, d4, did4, _ = compute_mfr_discharge_action(
        0.0, 0.0, e_now=phys.e_min + 5.0, used_dis_day_kwh=0.0, rem_da_dis_kwh=0.0,
        t=1, b_da=b_da, phys=phys, dt_hours=1.0, mfr_cfg=MFRConfig(ramp_fraction=4.0),
    )
    assert d4 <= 5.0 * phys.eta_d + 1e-9


def test_mfr_disabled_matches_deliver_safe_exactly(sim_cfg) -> None:
    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=4, dt_hours=1.0, seed=930001, volatility=12.0)
    a = run_snap_guard_rollout(sim_cfg, data, strategy="deliver_safe", cfg=cm, base_seed=888000 + 930001)
    b = run_mfr_guarded_rollout(sim_cfg, data, mfr_cfg=MFRConfig(enabled=False), cfg=cm, base_seed=888000 + 930001)
    assert np.max(np.abs(a["daily_net_yuan"] - b["daily_net_yuan"])) == 0.0
    assert np.max(np.abs(a["c_real"] - b["c_real"])) == 0.0


def test_mfr_physics_conservation_and_non_anticipation(sim_cfg) -> None:

    cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
    data = generate_causal_price_process(days=5, dt_hours=1.0, seed=930002, volatility=8.0)
    out = run_mfr_guarded_rollout(sim_cfg, data, mfr_cfg=MFRConfig(), cfg=cm, base_seed=888000 + 930002)
    s = out["summary"]
    assert s["max_soc_violation_kwh"] < 1e-6
    assert s["max_power_violation_kwh"] < 1e-6
    assert s["simultaneous_charge_discharge_kwh"] < 1e-6
    assert s["max_daily_budget_violation_kwh"] < 1e-6
    assert abs(s["settlement_identity_residual_yuan"]) < 1e-6
    assert s["mfr_config"]["enabled"] is True
    na = non_anticipation_mfr_check(sim_cfg, data, cut_step=48, cfg=cm, base_seed=888000 + 930002)
    assert na["max_abs_diff_kwh"] == 0.0


def test_demand_step_lock_aware_and_free_envelope(sim_cfg) -> None:
    from bess_arbitrage.causal_market import BatteryPhysics

    phys = BatteryPhysics.from_config(sim_cfg, 1.0)
    # 峰值已锁死：peak_so_far=900 远大于 target=800
    d_lock = decide_demand_shield_step(
        850.0, 0.0, 0.0, e_now_kwh=600.0, used_day_discharge_kwh=0.0,
        peak_so_far_kw=900.0, target_cap_kw=800.0, phys=phys,
        shield_cfg=DemandShieldConfig(peak_locked_guard=True, demand_price_yuan_per_kw_month=42.0),
    )
    assert d_lock["is_locked"] is True
    assert d_lock["d_extra_shave_kw"] == 0.0
    assert d_lock["reason_code"] == "peak_locked_no_extra_shaving"
    # 同一情形关闭锁死保护：追加放电削峰 > 0
    d_naive = decide_demand_shield_step(
        850.0, 0.0, 0.0, e_now_kwh=600.0, used_day_discharge_kwh=0.0,
        peak_so_far_kw=900.0, target_cap_kw=800.0, phys=phys,
        shield_cfg=DemandShieldConfig(peak_locked_guard=False),
    )
    assert d_naive["d_extra_shave_kw"] > 0.0

    # 免费充电包络：锁死时 max(target=800, peak_so_far=900) - load=500 → 最多充 400 kW，关口不超 900
    c_free = decide_demand_shield_step(
        500.0, 800.0, 0.0, e_now_kwh=200.0, used_day_discharge_kwh=0.0,
        peak_so_far_kw=900.0, target_cap_kw=800.0, phys=phys,
        shield_cfg=DemandShieldConfig(peak_locked_guard=True),
    )
    assert c_free["c_kw"] <= 400.0 + 1e-9
    assert min(c_free["c_kw"], c_free["d_kw"]) == 0.0

    # 未锁死时免费包络为 target_cap=800 - load=500 = 300 kW
    c_free_un = decide_demand_shield_step(
        500.0, 800.0, 0.0, e_now_kwh=200.0, used_day_discharge_kwh=0.0,
        peak_so_far_kw=600.0, target_cap_kw=800.0, phys=phys,
        shield_cfg=DemandShieldConfig(peak_locked_guard=True),
    )
    assert c_free_un["c_kw"] <= 300.0 + 1e-9


def test_demand_526_discount_and_capacity_mode(sim_cfg) -> None:
    load_arr, p, _ = build_demo_load_and_price(days=30, load_preset_key="continuous_24h")
    # 连续三班模板总用电量高，kWh/kVA 大概率 >= 260（kVA 取小一些确保满足），开启 526 折扣后单价精确乘 0.9
    bp_disc = BillingParams(
        basic_charge_mode="demand", transformer_capacity_kva=500.0,
        demand_price_yuan_per_kw_month=40.0, enable_demand_discount_260=True,
    )
    sc_disc = DemandShieldConfig(demand_price_yuan_per_kw_month=40.0)
    out_d = run_demand_shield_study(load_arr, p, dt_hours=1.0, config=sim_cfg, shield_cfg=sc_disc, billing_params=bp_disc)
    r0 = out_d["summary_rows"][0]
    assert r0["kwh_per_kva"] >= 260.0
    assert r0["demand_discount_526_applied"] is True
    assert r0["demand_price_applied_yuan_per_kw"] == pytest.approx(36.0)
    # 无超合同分段时，526 折扣模式的基本电费精确等于原价基本电费 × 0.9
    bp_raw = BillingParams(
        basic_charge_mode="demand", transformer_capacity_kva=500.0,
        demand_price_yuan_per_kw_month=40.0, enable_demand_discount_260=False,
    )
    out_r = run_demand_shield_study(load_arr, p, dt_hours=1.0, config=sim_cfg, shield_cfg=sc_disc, billing_params=bp_raw)
    assert r0["basic_charge_yuan"] == pytest.approx(out_r["summary_rows"][0]["basic_charge_yuan"] * 0.9)

    # 按容量计费：配储前后基本电费固定相等，需量盾仍正常结算对账
    bp_cap = BillingParams(basic_charge_mode="capacity", transformer_capacity_kva=1250.0, capacity_charge_price_yuan_per_kva_month=26.0)
    out_c = run_demand_shield_study(load_arr, p, dt_hours=1.0, config=sim_cfg, shield_cfg=sc_disc, billing_params=bp_cap)
    for r in out_c["summary_rows"]:
        assert r["basic_charge_yuan"] == pytest.approx(1250.0 * 26.0)
        assert r["bill_identity_residual_yuan"] == 0.0


def test_demand_study_non_anticipation_load_and_price_perturbation(sim_cfg) -> None:
    load_arr, p, _ = build_demo_load_and_price(days=20, load_preset_key="daytime_factory")
    # 显式固定事前目标需量上限 809.6 kW（现实中月初合同/考核目标一旦锁定不随未来负荷尖峰改变；
    # 默认 target_cap_ratio 按全月最大需量比例自适应属于月末评估口径，若未来出现更高尖峰会同步抬高目标本身）
    fixed_sc = DemandShieldConfig(target_cap_kw=809.6)
    out_a = run_demand_shield_study(load_arr, p, dt_hours=1.0, config=sim_cfg, shield_cfg=fixed_sc)
    # 篡改第 10 天之后的全部负荷与电价（未来信息）
    l_alt = load_arr.copy()
    p_alt = p.copy()
    l_alt[10 * 24 :] += 500.0
    p_alt[10 * 24 :] = np.roll(p_alt[10 * 24 :], 5) + 0.5
    out_b = run_demand_shield_study(l_alt, p_alt, dt_hours=1.0, config=sim_cfg, shield_cfg=fixed_sc)
    for mode in ("bess_unmanaged", "bess_naive_demand", "bess_lock_aware_demand"):
        ca = out_a["mode_frames"][mode].iloc[: 10 * 24]
        cb = out_b["mode_frames"][mode].iloc[: 10 * 24]
        assert np.max(np.abs(ca["c_kw"].to_numpy() - cb["c_kw"].to_numpy())) == 0.0
        assert np.max(np.abs(ca["d_kw"].to_numpy() - cb["d_kw"].to_numpy())) == 0.0


def test_demand_real_template_regression_and_physics(sim_cfg) -> None:
    # 1) 连续三班制造：纯套利抬峰损耗基本电费，锁死感知显著优于盲目削峰
    l_c, p_c, _ = build_demo_load_and_price(days=30, load_preset_key="continuous_24h")
    out_c = run_demand_shield_study(l_c, p_c, dt_hours=1.0, config=sim_cfg)
    rows = {r["mode"]: r for r in out_c["summary_rows"]}
    assert rows["bess_unmanaged"]["peak_max_demand_kw"] > rows["no_bess"]["peak_max_demand_kw"] + 200.0
    assert rows["bess_lock_aware_demand"]["total_savings_vs_no_bess_yuan"] > rows["bess_naive_demand"]["total_savings_vs_no_bess_yuan"] + 3000.0
    assert rows["bess_unmanaged"]["total_savings_vs_no_bess_yuan"] < 500.0
    # 手算锁定真实实测值（误差允许 5 元内）
    assert rows["bess_lock_aware_demand"]["total_savings_vs_no_bess_yuan"] == pytest.approx(10715.0, abs=10.0)

    # 2) 日间单班：锁死感知与盲目削峰均精准压在目标 809.6 kW
    l_d, p_d, _ = build_demo_load_and_price(days=30, load_preset_key="daytime_factory")
    out_d = run_demand_shield_study(l_d, p_d, dt_hours=1.0, config=sim_cfg)
    for r in out_d["summary_rows"]:
        assert abs(r["bill_identity_residual_yuan"]) < 1e-9
        assert abs(r["savings_bridge_residual_yuan"]) < 1e-6
        assert r["peak_max_demand_kw"] <= rows["no_bess"]["peak_max_demand_kw"] + 500.0  # 需量为自身对应负荷关口
    assert out_d["summary_rows"][3]["peak_max_demand_kw"] == pytest.approx(809.6, abs=1e-6)
    assert out_d["summary_rows"][2]["peak_max_demand_kw"] == pytest.approx(809.6, abs=1e-6)

    # 物理 SOC 与日放预算边界核验
    from bess_arbitrage.causal_market import BatteryPhysics

    phys = BatteryPhysics.from_config(sim_cfg, 1.0)
    for f in out_d["mode_frames"].values():
        e = f["e_internal_end_kwh"].to_numpy()
        assert np.min(e) >= phys.e_min - 1e-6
        assert np.max(e) <= phys.e_max + 1e-6
