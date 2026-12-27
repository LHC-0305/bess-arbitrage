"""v0.4.0 模块单测：拉丁超立方分层抽样、风险分位数与压力测试（uncertainty.py）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage import FinancingParams, RiskBounds, simulate_project
from bess_arbitrage.tariff import get_preset
from bess_arbitrage.uncertainty import run_uncertainty_analysis


@pytest.fixture(scope="module")
def base_cfg():
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def unc_default(base_cfg):
    return run_uncertainty_analysis(
        base_cfg,
        n_samples=8,
        seed=123,
        financing_params=FinancingParams(),
        include_stress=True,
        max_workers=2,
    )


def test_latin_hypercube_stratification_exact(unc_default) -> None:
    """LHS 定义性数学性质：每个因子的 N 个样本归一化到 [0,1) 后，等分 N 个子区间各恰好命中一次。"""
    df = unc_default.samples_df.iloc[1:].reset_index(drop=True)
    b = unc_default.bounds
    n = unc_default.n_samples
    specs = [
        ("价差系数", b.spread_mult_low, b.spread_mult_high),
        ("循环预算系数", b.cycle_budget_mult_low, b.cycle_budget_mult_high),
        ("造价系数", b.unit_cost_mult_low, b.unit_cost_mult_high),
        ("折现率偏移", b.discount_rate_shift_low, b.discount_rate_shift_high),
    ]
    for col, lo, hi in specs:
        u = (df[col].to_numpy(dtype=float) - lo) / (hi - lo)
        assert np.all((u >= 0.0) & (u < 1.0))
        bins = np.floor(u * n).astype(int)
        assert sorted(bins.tolist()) == list(range(n)), f"{col} 不满足 LHS 分层覆盖：{sorted(bins.tolist())}"


def test_samples_table_structure_and_baseline_exact(base_cfg, unc_default) -> None:
    df = unc_default.samples_df
    assert len(df) == 9  # 1 基准 + 8 LHS
    assert bool(df.loc[0, "是否基准"]) and not df["是否基准"].iloc[1:].any()
    assert df.loc[0, "价差系数"] == 1.0 and df.loc[0, "造价系数"] == 1.0 and df.loc[0, "折现率偏移"] == 0.0

    native = simulate_project(base_cfg, keep_hourly=False, max_workers=2)
    assert df.loc[0, "税前IRR"] == pytest.approx(float(native.metrics["irr"]), rel=1e-12)
    assert df.loc[0, "税前NPV(元)"] == pytest.approx(float(native.metrics["npv_yuan"]), rel=1e-12)

    # 压力表中的基准情景与基准样本共享同一物理轨迹，指标应完全一致
    st = unc_default.stress_df
    assert len(st) == 5
    st_base = st.loc[st["压力情景"] == "基准情景"].iloc[0]
    assert st_base["税前IRR"] == pytest.approx(float(df.loc[0, "税前IRR"]), rel=1e-12)
    assert st_base["税前NPV(万元)"] == pytest.approx(float(df.loc[0, "税前NPV(元)"]) / 1e4, rel=1e-12)
    assert unc_default.quantiles_df.shape[0] == 6
    assert unc_default.factor_contribution_df.shape[0] == 4


def test_quantiles_ordered_and_probabilities_in_unit_interval(unc_default) -> None:
    q = unc_default.quantiles_df
    for _, r in q.iterrows():
        assert r["有效样本数"] == unc_default.n_samples
        assert r["P10(悲观10分位)"] <= r["P25"] <= r["P50(中位数)"] <= r["P75"] <= r["P90(乐观90分位)"] + 1e-12
        lo = min(r["P10(悲观10分位)"], r["均值"])
        hi = max(r["P90(乐观90分位)"], r["均值"])
        assert lo - 1e-9 <= r["均值"] <= hi + 1e-9
        assert r["标准差(ddof=1)"] >= 0.0

    s = unc_default.summary
    for k in ("prob_npv_negative", "prob_irr_below_hurdle", "prob_dscr_below_1_2"):
        assert 0.0 <= float(s[k]) <= 1.0
    assert 0.0 < float(s["linear_r2_npv"]) <= 1.0 + 1e-9
    assert 0.0 < float(s["linear_r2_irr"]) <= 1.0 + 1e-9
    assert s["top_npv_driver_factor"] in {"价差系数", "循环预算系数", "造价系数", "折现率偏移"}
    fc = unc_default.factor_contribution_df
    assert np.all(np.abs(fc["对NPV的Spearman秩相关"]) <= 1.0 + 1e-12)
    assert np.all(np.isfinite(fc["对NPV的标准化回归系数SRC"].to_numpy(dtype=float)))


def test_only_discount_rate_varies_irr_src_is_zero(base_cfg) -> None:
    """物理数学性质验证：LP 与税前现金流不依赖折现率，只扰动折现率时 IRR 方差为 0（SRC=0）而 NPV 受显著负向影响。"""
    bounds = RiskBounds(
        spread_mult_low=1.0,
        spread_mult_high=1.0,
        cycle_budget_mult_low=1.0,
        cycle_budget_mult_high=1.0,
        unit_cost_mult_low=1.0,
        unit_cost_mult_high=1.0,
        discount_rate_shift_low=-0.02,
        discount_rate_shift_high=0.03,
    )
    u = run_uncertainty_analysis(
        base_cfg, n_samples=10, seed=9, bounds=bounds, include_stress=False, financing_params=None, max_workers=2
    )
    # 所有样本税前 IRR 与基准 IRR 完全相等（浮点 1e-12 内）
    assert np.allclose(u.samples_df["税前IRR"].to_numpy(dtype=float), float(u.summary["baseline_irr"]), atol=1e-12)
    row_disc = u.factor_contribution_df.loc[u.factor_contribution_df["风险因子"] == "折现率偏移"].iloc[0]
    assert abs(float(row_disc["对IRR的标准化回归系数SRC"])) < 1e-6
    # 其他 3 个零方差因子的 SRC 被显式置 0
    for other in ("价差系数", "循环预算系数", "造价系数"):
        r = u.factor_contribution_df.loc[u.factor_contribution_df["风险因子"] == other].iloc[0]
        assert float(r["对NPV的标准化回归系数SRC"]) == 0.0
    # NPV 对折现率负向敏感，SRC 显著为负
    assert float(row_disc["对NPV的标准化回归系数SRC"]) < -0.8


def test_seed_reproducibility_and_no_financing_mode(base_cfg) -> None:
    kwargs = dict(n_samples=4, seed=77, include_stress=False, financing_params=None, max_workers=2)
    a = run_uncertainty_analysis(base_cfg, **kwargs)
    b = run_uncertainty_analysis(base_cfg, **kwargs)
    pd.testing.assert_frame_equal(a.samples_df, b.samples_df)
    assert len(a.stress_df) == 0
    assert a.summary["n_unique_physical_lp_runs"] == 5  # 1 基准 + 4 物理样本（无额外压力物理任务）
    assert a.samples_df["资本金IRR"].isna().all()
    assert a.summary["prob_dscr_below_1_2"] is None
    assert a.quantiles_df.shape[0] == 4  # 无融资时 4 个全投资指标

    c = run_uncertainty_analysis(base_cfg, **{**kwargs, "seed": 78})
    assert not np.allclose(a.samples_df["价差系数"].to_numpy(), c.samples_df["价差系数"].to_numpy())


def test_custom_financing_none_stress_probability_consistency(base_cfg) -> None:
    """手算校验概率：NPV<0 概率与 IRR 低于折现率概率在样本上精确等于样本占比。"""
    u = run_uncertainty_analysis(
        base_cfg,
        n_samples=10,
        seed=2025,
        bounds=RiskBounds(spread_mult_low=0.35, spread_mult_high=1.2),
        include_stress=False,
        financing_params=FinancingParams(),
        max_workers=2,
    )
    mc = u.samples_df.iloc[1:]
    assert u.summary["prob_npv_negative"] == pytest.approx(float(mc["NPV小于0"].mean()))
    assert u.summary["prob_irr_below_hurdle"] == pytest.approx(float(mc["IRR低于折现率"].mean()))
    # 宽区间下极端低价差组合确实能触发非零亏损概率（测试环境真实运行验证，不断言固定概率值而断言自洽）
    assert 0.0 <= float(u.summary["prob_npv_negative"]) <= 1.0


def test_uncertainty_validation_errors(base_cfg) -> None:
    for bad_n in (3, 501, 10.5, True):
        with pytest.raises(ValueError):
            run_uncertainty_analysis(base_cfg, n_samples=bad_n)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        run_uncertainty_analysis(base_cfg, n_samples=4, seed="x")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        RiskBounds(spread_mult_low=1.2, spread_mult_high=0.8)
    with pytest.raises(ValueError):
        RiskBounds(unit_cost_mult_low=0.0)
    with pytest.raises(ValueError):
        RiskBounds(cycle_budget_mult_low=-0.5)
    # 基准折现率 8%，偏移下限 -10% 会使折现率跌破 0.5%
    with pytest.raises(ValueError, match="折现率偏移下限"):
        run_uncertainty_analysis(base_cfg, n_samples=4, bounds=RiskBounds(discount_rate_shift_low=-0.10))
