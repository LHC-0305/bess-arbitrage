"""电芯增容寻优模块（augmentation.py）单元测试。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.augmentation import (
    AugmentationParams,
    _evaluate_aug_financials,
    effective_capacity_curve,
    run_augmentation_analysis,
)
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


def test_zero_capex_financial_wrapper_matches_native_under_cycle_life_stop():
    """财务叠加包装器在增容投资为 0 时，即使触发了循环寿命提前停运（operating_fraction<1），也与原生逐元一致。"""
    cfg = get_preset("two_charge_two_discharge").to_config().clone_with(
        battery={"enable_cycle_life_limit": True, "cycle_life": 3600.0}
    )
    native = simulate_project(cfg, keep_hourly=False)
    # 确认确实发生了寿命提前停运截断
    assert float(native.metrics["total_operating_years"]) < float(cfg.financial.project_years)
    assert float(native.yearly["operating_fraction"].iloc[-1]) < 1.0

    wrapped = _evaluate_aug_financials(
        native.operations,
        cfg,
        aug_capex_yuan=0.0,
        aug_start_year=5,
        charge_om_on_aug=True,
        salvage_aug_at_end=True,
    )
    for k in ("npv_yuan", "irr", "static_payback_years", "discounted_payback_years", "net_profit_total_yuan"):
        assert float(wrapped["metrics"][k]) == pytest.approx(float(native.metrics[k]), abs=1e-8)
    for col in ("om_cost_yuan", "residual_value_yuan", "net_cash_flow_yuan"):
        np.testing.assert_allclose(wrapped["yearly"][col].to_numpy(), native.yearly[col].to_numpy(), atol=1e-8)


def test_effective_capacity_curve_hand_calc_and_break_even_affine():
    """容量曲线手算锚定；c_aug 对 NPV 严格仿射；解析盈亏平衡单价反代残差 < 1e-3 元；配置指纹不变。"""
    cfg = get_preset("two_charge_two_discharge").to_config()
    fp0 = cfg.fingerprint()
    e0 = cfg.battery.nominal_capacity_kwh
    d_old = cfg.battery.annual_degradation_rate

    # 手算 y=4,5,6（k=5, boost=0.25, d_new=d_old）
    e4, ei4, s4 = effective_capacity_curve(
        4, nominal_capacity_kwh=e0, annual_degradation_rate=d_old, new_degradation_rate=d_old, boost_ratio=0.25, aug_start_year=5
    )
    e5, ei5, s5 = effective_capacity_curve(
        5, nominal_capacity_kwh=e0, annual_degradation_rate=d_old, new_degradation_rate=d_old, boost_ratio=0.25, aug_start_year=5
    )
    e6, ei6, _ = effective_capacity_curve(
        6, nominal_capacity_kwh=e0, annual_degradation_rate=d_old, new_degradation_rate=d_old, boost_ratio=0.25, aug_start_year=5
    )
    assert e4 == pytest.approx(e0 * (1 - d_old) ** 3, rel=1e-12) and ei4 == pytest.approx(e0)
    assert s4 == pytest.approx((1 - d_old) ** 3)
    assert e5 == pytest.approx(e0 * (1 - d_old) ** 4 + 0.25 * e0, rel=1e-12) and ei5 == pytest.approx(1.25 * e0)
    assert s5 == pytest.approx(e5 / ei5)
    assert e6 == pytest.approx(e0 * (1 - d_old) ** 5 + 0.25 * e0 * (1 - d_old), rel=1e-12) and ei6 == pytest.approx(1.25 * e0)

    base = simulate_project(cfg, keep_hourly=False)
    p = AugmentationParams(boost_ratios=(0.3,), aug_start_years=(5,), unit_cost_aug_yuan_per_wh=1.0)
    r1 = run_augmentation_analysis(cfg, params=p, baseline_result=base, max_workers=2)
    assert r1.summary["best_break_even_residual_yuan"] is not None
    assert abs(float(r1.summary["best_break_even_residual_yuan"])) < 1e-3
    assert cfg.fingerprint() == fp0

    # 三个不同增容单价下的 NPV 必须满足严格线性（二阶差分为 0）
    npvs = []
    for price in (0.4, 0.8, 1.2):
        pi = AugmentationParams(boost_ratios=(0.3,), aug_start_years=(5,), unit_cost_aug_yuan_per_wh=price)
        ri = run_augmentation_analysis(cfg, params=pi, baseline_result=base, max_workers=2)
        npvs.append(float(ri.summary["best_npv_yuan"]))
    assert npvs[0] > npvs[1] > npvs[2]
    slope1 = npvs[0] - npvs[1]
    slope2 = npvs[1] - npvs[2]
    assert abs(slope1 - slope2) < 1e-4, f"NPV 对 c_aug 应严格线性，斜率差 {slope1 - slope2}"


def test_augmentation_extends_life_under_min_soh_and_deterministic_repro():
    """设置 min_soh 提前退役场景：增容提高簇群综合 SOH 使项目延寿；同输入两次运行结果完全可复现。"""
    cfg = get_preset("two_charge_two_discharge").to_config().clone_with(
        battery={"annual_degradation_rate": 0.05, "min_soh": 0.85, "enable_cycle_life_limit": False},
        financial={"project_years": 10},
    )
    p = AugmentationParams(boost_ratios=(0.4,), aug_start_years=(4,), unit_cost_aug_yuan_per_wh=0.8)
    r1 = run_augmentation_analysis(cfg, params=p, max_workers=2)
    r2 = run_augmentation_analysis(cfg, params=p, max_workers=1)

    cand = r1.candidates_df
    base_row = cand.iloc[0]
    aug_row = cand[cand["增容起始年k"] == 4].iloc[0]
    # 无增容时 (0.95)^4 = 0.8145 < 0.85，第 5 年停运，基线只能运行 4 年
    assert float(base_row["实际运行年数"]) == pytest.approx(4.0, abs=1e-9)
    assert float(aug_row["实际运行年数"]) == pytest.approx(5.0, abs=1e-9)

    # 相同配置指纹下两次运行（不同内部并发数）结果必须完全一致
    assert float(aug_row["税前NPV(元)"]) == pytest.approx(
        float(r2.candidates_df[cand["增容起始年k"] == 4].iloc[0]["税前NPV(元)"]), abs=1e-6
    )


def test_invalid_augmentation_params_raise():
    with pytest.raises(ValueError):
        AugmentationParams(boost_ratios=(0.0,))
    with pytest.raises(ValueError):
        AugmentationParams(aug_start_years=(0,))
    with pytest.raises(ValueError):
        AugmentationParams(unit_cost_aug_yuan_per_wh=-0.1)
    with pytest.raises(ValueError):
        AugmentationParams(new_degradation_rate=0.5)

    cfg = get_preset("two_charge_two_discharge").to_config().clone_with(financial={"project_years": 5})
    with pytest.raises(ValueError):
        run_augmentation_analysis(cfg, params=AugmentationParams(aug_start_years=(8,), boost_ratios=(0.3,)))
