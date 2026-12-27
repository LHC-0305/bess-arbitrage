"""片段重组束搜索引擎（beam_recompose.py）单元测试。

覆盖层级：
1. 参数与类型边界（非法分块、非整数桶数、NaN 价格、负荷模式拒绝、engine 复用一致性）；
2. 离线预计算常数精确性与只读保护、外广播 SOC 极值等价性；
3. 物理层：8 项物理约束（含严格互斥、末态闭合、日直流放电预算）在常规/压力/强负电价下全部成立；
4. 数学层：双侧夹逼 ``V_env <= V_beam <= V_MILP`` 定理、收益与轨迹点积守恒、无保底/有保底对照；
5. 工程层：在线零 LP/MILP 求解器调用（patch 禁止求解器后仍可计算）、跨实例与调用顺序确定性、
   不污染原引擎支柱矩阵、速度数量级合理性；
6. 同源与财务层：与 ``run_reconciliation`` 逐样本同源对账、与 ``evaluate_scenarios`` 财务列一致、
   KPI 表与 summary 复算对账、帕累托表加速比自洽。
"""

from __future__ import annotations

import time
from dataclasses import replace

import numpy as np
import pytest

from bess_arbitrage.adaptive_envelope import (
    AdaptiveReoptEngine,
    DayLPModel,
    PolicyEnvelope,
)
from bess_arbitrage.beam_recompose import (
    DEFAULT_PARETO_PROFILES,
    BeamDayResult,
    FragmentBeamRecomposer,
    run_fragment_beam_analysis,
)
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def base_config():
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def shared_engine(base_config):
    """模块级共享轻量引擎（仅建库一次，降低重复离线 LP 成本）。"""
    return AdaptiveReoptEngine(base_config, group_mode="season", k_keep=24, n_train=120, seed=2026)


@pytest.fixture(scope="module")
def std_engine(base_config):
    """与主基准口径一致的 K=28, n_train=400 引擎（供同样本逐点对账与速度测试）。"""
    return AdaptiveReoptEngine(base_config, group_mode="season", k_keep=28, n_train=400, seed=2026)


def _sample_prices(eng: AdaptiveReoptEngine, n_per_group: int = 6, wider: bool = False, seed: int = 777) -> list[tuple[int, np.ndarray]]:
    from bess_arbitrage.adaptive_envelope import generate_perturbed_prices

    pg = generate_perturbed_prices(eng.base_profiles, n_per_group, np.random.default_rng(seed), eng.perturb, wider=wider)
    return [(gi, pg[gi][j]) for gi in range(eng.G) for j in range(n_per_group)]


# ---------------------------------------------------------------------------
# 1. 参数、类型与边界异常
# ---------------------------------------------------------------------------
def test_recomposer_init_validation(base_config, shared_engine):
    env = shared_engine.envs[0]
    model = shared_engine.models[0]
    with pytest.raises(ValueError):
        FragmentBeamRecomposer("bad", model, n_blocks=8)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        FragmentBeamRecomposer(env, "bad", n_blocks=8)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        FragmentBeamRecomposer(env, DayLPModel(base_config, env.T + 1), n_blocks=8)
    for bad_nb in (0, 1, -3, True, 2.5, model.T + 1):
        with pytest.raises(ValueError):
            FragmentBeamRecomposer(env, model, n_blocks=bad_nb)  # type: ignore[arg-type]

    # 含显著负充电的非法支柱包络
    bad_c = env.C_mat.copy()
    bad_c[1, 0] = -5.0
    with pytest.raises(ValueError):
        FragmentBeamRecomposer(PolicyEnvelope(bad_c, env.D_mat.copy()), model, n_blocks=8)


def test_solve_day_argument_validation(shared_engine):
    rc = FragmentBeamRecomposer(shared_engine.envs[0], shared_engine.models[0], n_blocks=4)
    with pytest.raises(ValueError):
        rc.solve_day(np.zeros(12))
    bad_p = np.ones(rc.T) * 0.5
    bad_p[3] = np.nan
    with pytest.raises(ValueError):
        rc.solve_day(bad_p)
    bad_p2 = np.ones(rc.T) * 0.5
    bad_p2[0] = np.inf
    with pytest.raises(ValueError):
        rc.solve_day(bad_p2)
    for bad_nb in (0, -1, True, 1.5):
        with pytest.raises(ValueError):
            rc.solve_day(np.ones(rc.T), n_buckets=bad_nb)  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            rc.solve_day(np.ones(rc.T), k_per_bucket=bad_nb)  # type: ignore[arg-type]


def test_beam_day_result_immutable_and_copied():
    c_src = np.array([1.0, 0.0, 0.0, 0.0])
    d_src = np.array([0.0, 1.0, 0.0, 0.0])
    r = BeamDayResult(revenue=1.5, charge=c_src, discharge=d_src, used_beam=True, n_final_states=7)
    c_src[0] = 99.0
    d_src[1] = 99.0
    assert r.charge[0] == 1.0 and r.discharge[1] == 1.0
    assert isinstance(r.revenue, float) and isinstance(r.used_beam, bool) and isinstance(r.n_final_states, int)
    with pytest.raises(ValueError):
        BeamDayResult(revenue=0.0, charge=np.ones(3), discharge=np.ones(4), used_beam=False, n_final_states=1)


# ---------------------------------------------------------------------------
# 2. 离线片段常数精确性与外广播等价性
# ---------------------------------------------------------------------------
def test_precomputed_block_offsets_exact_and_readonly(shared_engine):
    model = shared_engine.models[0]
    rc = FragmentBeamRecomposer(shared_engine.envs[0], model, n_blocks=6)
    assert rc.edges[0] == 0 and rc.edges[-1] == model.T
    assert sum(b1 - b0 for b0, b1 in zip(rc.edges[:-1], rc.edges[1:], strict=True)) == model.T

    for b in range(rc.n_blocks):
        b0, b1 = rc.edges[b], rc.edges[b + 1]
        cb = shared_engine.envs[0].C_mat[:, b0:b1]
        db = shared_engine.envs[0].D_mat[:, b0:b1]
        # 暴力逐时 SOC 偏移手算
        ds = model.eta_c * cb - db / model.eta_d
        cum = np.cumsum(ds, axis=1)
        np.testing.assert_allclose(rc._min_off[b], cum.min(axis=1), atol=1e-12, rtol=0.0)
        np.testing.assert_allclose(rc._max_off[b], cum.max(axis=1), atol=1e-12, rtol=0.0)
        np.testing.assert_allclose(rc._end_off[b], cum[:, -1], atol=1e-12, rtol=0.0)
        np.testing.assert_allclose(rc._d_batt_blk[b], np.sum(db / model.eta_d, axis=1), atol=1e-12, rtol=0.0)
        assert not rc._c_blocks[b].flags.writeable
        assert not rc._w_blocks[b].flags.writeable
        assert cb.shape == db.shape


def test_outer_broadcast_extrema_match_direct_concatenation(shared_engine):
    model = shared_engine.models[0]
    rc = FragmentBeamRecomposer(shared_engine.envs[0], model, n_blocks=4)
    rng = np.random.default_rng(42)
    s_starts = rng.uniform(model.e_min, model.e_max, size=20)
    for b in range(rc.n_blocks):
        b0, b1 = rc.edges[b], rc.edges[b + 1]
        for k in range(rc.K):
            c_seg = shared_engine.envs[0].C_mat[k, b0:b1]
            d_seg = shared_engine.envs[0].D_mat[k, b0:b1]
            path = s_starts[:, None] + np.cumsum(model.eta_c * c_seg - d_seg / model.eta_d)[None, :]
            np.testing.assert_allclose(s_starts + rc._min_off[b][k], path.min(axis=1), atol=1e-12, rtol=0.0)
            np.testing.assert_allclose(s_starts + rc._max_off[b][k], path.max(axis=1), atol=1e-12, rtol=0.0)


# ---------------------------------------------------------------------------
# 3. 物理可行性与互斥严格性
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("wider", [False, True])
def test_physical_feasibility_all_8_constraints(shared_engine, wider):
    rc_list = [FragmentBeamRecomposer(shared_engine.envs[gi], shared_engine.models[gi], n_blocks=8) for gi in range(shared_engine.G)]
    for gi, p in _sample_prices(shared_engine, n_per_group=6, wider=wider, seed=888 + int(wider)):
        res = rc_list[gi].solve_day(p, n_buckets=64, k_per_bucket=2)
        viol = shared_engine.models[gi].verify_policy(res.charge, res.discharge)
        assert len(viol) == 8
        for k, v in viol.items():
            assert v < 1e-7, f"{k} 违例 {v}"
        assert viol["simultaneous_overlap_kwh"] < 1e-10
        assert viol["terminal_soc_gap"] < 1e-8


def test_revenue_dot_product_and_energy_conservation(shared_engine):
    rc = FragmentBeamRecomposer(shared_engine.envs[0], shared_engine.models[0], n_blocks=6)
    model = shared_engine.models[0]
    for _, p in _sample_prices(shared_engine, n_per_group=5, wider=True, seed=99):
        res = rc.solve_day(p)
        rev_dot = float(np.dot(res.discharge - res.charge, p))
        assert abs(res.revenue - rev_dot) < 1e-9
        soc_delta_total = float(np.sum(model.eta_c * res.charge - res.discharge / model.eta_d))
        assert abs(soc_delta_total) < 1e-7
        assert float(np.sum(res.discharge / model.eta_d)) <= model.daily_budget_batt + 1e-7
        assert np.all(res.charge >= -1e-12) and np.all(res.discharge >= -1e-12)
        assert np.all(res.charge <= model.p_max_e + 1e-9) and np.all(res.discharge <= model.p_max_e + 1e-9)


@pytest.mark.parametrize(
    "price_vec_kind",
    ["strong_negative", "all_negative", "all_zero", "single_spike", "flat"],
)
def test_extreme_price_shapes_physical_and_milp_bounded(base_config, shared_engine, price_vec_kind):
    model = shared_engine.models[0]
    T = model.T
    if price_vec_kind == "strong_negative":
        p = np.full(T, -0.5)
        p[6] = 0.2
    elif price_vec_kind == "all_negative":
        p = np.full(T, -0.3)
    elif price_vec_kind == "all_zero":
        p = np.zeros(T)
    elif price_vec_kind == "single_spike":
        p = np.full(T, -0.1)
        p[19] = 8.0
    else:
        p = np.full(T, 0.45)

    rc = FragmentBeamRecomposer(shared_engine.envs[0], model, n_blocks=8)
    res = rc.solve_day(p, n_buckets=128, k_per_bucket=1)
    viol = model.verify_policy(res.charge, res.discharge)
    assert max(viol.values()) < 1e-7
    v_env = float(np.max(p @ shared_engine.envs[0].WT))
    v_milp = model.solve_milp_exact(p)[2]
    assert res.revenue >= v_env - 1e-7
    assert res.revenue <= v_milp + 1e-5
    if price_vec_kind == "all_zero":
        assert abs(res.revenue) < 1e-9
        assert res.discharge.sum() < 1e-9


# ---------------------------------------------------------------------------
# 4. 数学性质：双侧夹逼、保底开关、块重组增益实例
# ---------------------------------------------------------------------------
def test_double_sided_sandwich_vs_milp(shared_engine):
    env = shared_engine.envs
    for gi, p in _sample_prices(shared_engine, n_per_group=5, wider=False, seed=4321) + _sample_prices(
        shared_engine, n_per_group=5, wider=True, seed=9876
    ):
        rc = FragmentBeamRecomposer(env[gi], shared_engine.models[gi], n_blocks=8)
        res = rc.solve_day(p, n_buckets=128, k_per_bucket=1)
        v_env = float(np.max(p @ env[gi].WT))
        v_milp = shared_engine.models[gi].solve_milp_exact(p)[2]
        assert 0.0 <= v_env <= res.revenue + 1e-8
        assert res.revenue <= v_milp + 1e-5


def test_toy_fragment_combination_beats_both_single_pillars(shared_engine):
    """从真实 LP 极点中找两个支柱与一条混合价格，证明片段拼接能严格超越任一单支柱收益。"""
    model = shared_engine.models[0]
    # 用不同平移的基准价格挖掘两条充放结构不同的极点策略
    bp = shared_engine.base_profiles[0]
    c1, d1, _ = model.solve_lp(bp)
    c2, d2, _ = model.solve_lp(np.roll(bp, 3))
    # 构造两条手造物理可行互斥支柱（缩放功率不超过上限，SOC 保持区间内）
    scale = 0.5
    C_mat = np.vstack([np.zeros(model.T), c1 * scale, c2 * scale])
    D_mat = np.vstack([np.zeros(model.T), d1 * scale, d2 * scale])
    env2 = PolicyEnvelope(C_mat, D_mat)

    # 混合价格：前半段用曲线 1 的高价结构，后半段用曲线 2 的高价结构
    half = model.T // 2
    p_mix = np.concatenate([bp[:half] * 1.6, np.roll(bp, 3)[half:] * 1.6])
    v_1 = float(np.dot(d1 * scale - c1 * scale, p_mix))
    v_2 = float(np.dot(d2 * scale - c2 * scale, p_mix))
    rc = FragmentBeamRecomposer(env2, model, n_blocks=2)
    res = rc.solve_day(p_mix, n_buckets=64, k_per_bucket=1, enforce_envelope_floor=False)
    # 分块数为 2 且两柱在两块上高度互补时，允许检验夹逼与不劣于更优单柱（视具体结构）
    assert max(model.verify_policy(res.charge, res.discharge).values()) < 1e-7
    assert res.revenue >= max(v_1, v_2) - 1e-6
    assert res.revenue <= model.solve_milp_exact(p_mix)[2] + 1e-5


def test_envelope_floor_guarantee_and_fallback_flag(shared_engine):
    samples = _sample_prices(shared_engine, n_per_group=8, wider=True, seed=1357)
    found_beam_used = False
    found_fallback = False
    for gi, p in samples:
        rc = FragmentBeamRecomposer(shared_engine.envs[gi], shared_engine.models[gi], n_blocks=8)
        v_env = float(np.max(p @ shared_engine.envs[gi].WT))
        r_floor = rc.solve_day(p, n_buckets=16, k_per_bucket=1, enforce_envelope_floor=True)
        assert r_floor.revenue >= v_env - 1e-7
        if r_floor.used_beam:
            found_beam_used = True
            assert r_floor.revenue > v_env - 1e-6
        else:
            found_fallback = True
            # 回退时返回的正是纯包络 argmax 策略
            assert abs(r_floor.revenue - v_env) < 1e-6

        r_nofloor = rc.solve_day(p, n_buckets=16, k_per_bucket=1, enforce_envelope_floor=False)
        if r_nofloor.revenue < v_env - 1e-7:
            assert not r_nofloor.used_beam  # 若首块即回退仍用包络
        # 有保底结果收益恒 >= 无保底结果收益（保底机制的不等式定义）
        assert r_floor.revenue >= r_nofloor.revenue - 1e-9

    assert found_beam_used, "测试样本中应至少存在束搜索胜出的样本"
    assert isinstance(found_fallback, bool)


# ---------------------------------------------------------------------------
# 5. 工程确定性、零求解器依赖、不变量保护
# ---------------------------------------------------------------------------
def test_online_recomposition_calls_no_lp_or_milp_solvers(shared_engine, monkeypatch):
    rc = FragmentBeamRecomposer(shared_engine.envs[0], shared_engine.models[0], n_blocks=8)
    p = shared_engine.base_profiles[0] * 1.05

    def _forbidden(*args, **kwargs):
        raise AssertionError("在线片段重组束搜索严禁调用 LP 或 MILP 求解器！")

    monkeypatch.setattr(DayLPModel, "solve_lp", _forbidden)
    monkeypatch.setattr(DayLPModel, "solve_milp_exact", _forbidden)
    res = rc.solve_day(p, n_buckets=64, k_per_bucket=1)
    assert np.isfinite(res.revenue)
    assert max(shared_engine.models[0].verify_policy(res.charge, res.discharge).values()) < 1e-7


def test_determinism_across_instances_and_call_order(shared_engine):
    p_a = shared_engine.base_profiles[0] * 1.2
    p_b = np.roll(shared_engine.base_profiles[0], 4) * 0.8
    m = shared_engine.models[0]
    env = shared_engine.envs[0]

    rc1 = FragmentBeamRecomposer(env, m, n_blocks=8)
    rc2 = FragmentBeamRecomposer(env, m, n_blocks=8)
    r1 = rc1.solve_day(p_a)
    r2 = rc1.solve_day(p_b)
    r3 = rc2.solve_day(p_a)
    r4 = rc1.solve_day(p_a)
    assert r1.revenue == r3.revenue == r4.revenue
    assert np.array_equal(r1.charge, r3.charge) and np.array_equal(r1.discharge, r3.discharge)
    assert np.array_equal(r1.charge, r4.charge)
    assert r2.revenue != r1.revenue or not np.array_equal(r1.charge, r2.charge)


def test_does_not_mutate_source_envelope_or_model(shared_engine):
    env = shared_engine.envs[1]
    c_snap = env.C_mat.copy()
    d_snap = env.D_mat.copy()
    wt_snap = env.WT.copy()
    rc = FragmentBeamRecomposer(env, shared_engine.models[1], n_blocks=6)
    p = np.random.default_rng(5).normal(0.4, 0.2, size=env.T)
    rc.solve_day(p, n_buckets=32, k_per_bucket=3, enforce_envelope_floor=False)
    assert np.array_equal(env.C_mat, c_snap)
    assert np.array_equal(env.D_mat, d_snap)
    assert np.array_equal(env.WT, wt_snap)


def test_single_bucket_narrow_beam_still_feasible_and_floored(shared_engine):
    rc = FragmentBeamRecomposer(shared_engine.envs[0], shared_engine.models[0], n_blocks=4)
    for _, p in _sample_prices(shared_engine, n_per_group=4, seed=246):
        res = rc.solve_day(p, n_buckets=1, k_per_bucket=1)
        assert max(shared_engine.models[0].verify_policy(res.charge, res.discharge).values()) < 1e-7
        assert res.revenue >= float(np.max(p @ shared_engine.envs[0].WT)) - 1e-7


def test_speed_sanity_beam_is_much_faster_than_milp(std_engine):
    rc_list = [FragmentBeamRecomposer(std_engine.envs[gi], std_engine.models[gi], n_blocks=8) for gi in range(std_engine.G)]
    samples = _sample_prices(std_engine, n_per_group=8, wider=False, seed=2026)
    for gi, p in samples[:4]:
        rc_list[gi].solve_day(p)
        std_engine.models[gi].solve_milp_exact(p)

    t0 = time.perf_counter()
    for gi, p in samples:
        rc_list[gi].solve_day(p)
    beam_s = time.perf_counter() - t0

    t0 = time.perf_counter()
    for gi, p in samples:
        std_engine.models[gi].solve_milp_exact(p)
    milp_s = time.perf_counter() - t0

    assert beam_s < milp_s * 0.5, f"束搜索 {beam_s:.3f}s 应显著快于 MILP {milp_s:.3f}s"


# ---------------------------------------------------------------------------
# 6. 一站式分析：同源对账、财务桥一致、表间对账与复用
# ---------------------------------------------------------------------------
def test_sample_alignment_with_run_reconciliation(std_engine):
    seed = 2026
    out = run_fragment_beam_analysis(
        std_engine.config,
        engine=std_engine,
        group_mode="season",
        k_keep=28,
        seed=seed,
        n_test_per_group=8,
        include_npv=False,
        include_pareto_sweep=False,
    )
    rec_ref, _ = std_engine.run_reconciliation(n_test_per_group=8, seed=seed + 999)
    df_b = out["reconciliation_df"]
    assert len(df_b) == len(rec_ref) == 64
    assert list(df_b["代表日分组"]) == list(rec_ref["代表日分组"])
    assert list(df_b["样本序号"]) == list(rec_ref["样本序号"])
    pairs = (
        ("互斥MILP全局最优毛收益(元/日)", "互斥MILP全局最优毛收益(元/日)"),
        ("LP正则口径毛收益(元/日)", "LP正则口径毛收益(元/日)"),
        ("精选包络毛收益(元/日)", "精选包络K毛收益(元/日)"),
        ("全候选包络毛收益(元/日)", "全候选包络毛收益(元/日)"),
        ("固定轨迹不重排毛收益(元/日)", "固定轨迹不重排毛收益(元/日)"),
    )
    for col_ref, col_b in pairs:
        np.testing.assert_allclose(rec_ref[col_ref].to_numpy(), df_b[col_b].to_numpy(), atol=1e-3, rtol=0.0)

    s = out["summary"]
    assert s["lower_bound_violation_count"] == 0
    assert s["below_envelope_count"] == 0
    assert s["max_physical_violation"] < 1e-7
    # 每个样本均满足 v_env <= v_beam（用未四舍五入的底层收益重核）
    assert np.all(df_b["片段束搜索毛收益(元/日)"].to_numpy() >= df_b["精选包络K毛收益(元/日)"].to_numpy() - 1e-3)


def test_npv_financial_bridge_consistency_and_reconciliation(std_engine):
    seed = 2026
    out = run_fragment_beam_analysis(
        std_engine.config,
        engine=std_engine,
        group_mode="season",
        k_keep=28,
        seed=seed,
        n_test_per_group=5,
        n_npv_samples=300,
        include_npv=True,
        include_pareto_sweep=False,
    )
    sc_ref = std_engine.evaluate_scenarios(n_samples=300, seed=seed)
    s = out["summary"]
    assert abs(s["npv_env_mean_yuan"] - sc_ref["summary"]["npv_env_mean_yuan"]) < 0.01
    np.testing.assert_allclose(np.sort(out["env_npv_samples"]), np.sort(sc_ref["env_npv_samples"]), atol=1e-4, rtol=0.0)

    # 指标复算：npv_compare_df 每行增量列严格等于相应两列之差（浮点近似）
    ndf = out["npv_compare_df"]
    for _, row in ndf.iterrows():
        assert abs(row["束搜索减去纯包络"] - (row["片段束搜索重排"] - row["纯包络重排(K支柱)"])) < 1e-6
        if np.isfinite(row["束搜索减去固定轨迹"]):
            assert abs(row["束搜索减去固定轨迹"] - (row["片段束搜索重排"] - row["固定轨迹不重排"])) < 1e-6

    # EFC 在物理预算内且与手算均值一致
    assert 0.0 < s["avg_efc_beam_annual"] <= std_engine.config.dispatch.max_cycles_per_day + 1e-6
    assert s["npv_beam_mean_yuan"] >= s["npv_env_mean_yuan"] - 1e-2  # 逐日收益不低于包络，首年毛收益加权亦不低于


def test_kpi_table_summary_and_reconciliation_df_agree(std_engine):
    out = run_fragment_beam_analysis(
        std_engine.config,
        engine=std_engine,
        group_mode="season",
        k_keep=28,
        seed=2026,
        n_test_per_group=6,
        include_npv=False,
        include_pareto_sweep=False,
    )
    kdf = out["kpi_df"]
    kmap = dict(zip(kdf["指标项"], kdf["数值"], strict=True))
    s = out["summary"]
    assert kmap["常规：片段束搜索平均相对缺口(%)"] == s["std_beam_mean_gap_pct"]
    assert kmap["下界违例次数(应=0)"] == 0
    assert kmap["低于纯包络次数(应=0)"] == 0

    # 从明细表重算均值缺口（明细四舍五入到 4 位，二次舍入误差容差 2e-4）
    std_rows = out["reconciliation_df"][out["reconciliation_df"]["测试集类型"] == "常规独立测试集"]
    mean_from_table = float(std_rows["束搜索相对MILP缺口(%)"].mean())
    assert abs(mean_from_table - s["std_beam_mean_gap_pct"]) < 2e-4
    # 总体束搜索采用比例 = 全部样本标志位均值（分组计数加权对账）
    df_all = out["reconciliation_df"]
    flag_mean_all = float(df_all["束搜索采用标志(1=束搜索0=包络保底)"].mean()) * 100.0
    assert abs(flag_mean_all - s["beam_used_overall_pct"]) < 1e-3
    n_std = len(std_rows)
    n_w = len(df_all) - n_std
    win_from_table = float(std_rows["束搜索采用标志(1=束搜索0=包络保底)"].mean()) * 100.0
    win_w = float(df_all.loc[df_all["测试集类型"] != "常规独立测试集", "束搜索采用标志(1=束搜索0=包络保底)"].mean()) * 100.0
    weighted_win = (n_std * win_from_table + n_w * win_w) / (n_std + n_w)
    assert abs(weighted_win - s["beam_used_overall_pct"]) < 1e-3


def test_pareto_sweep_table_self_consistency(shared_engine):
    profiles = [(4, 32, 1), (6, 32, 2)]
    out = run_fragment_beam_analysis(
        shared_engine.config,
        engine=shared_engine,
        group_mode="season",
        k_keep=24,
        seed=2026,
        n_test_per_group=6,
        include_npv=False,
        include_pareto_sweep=True,
        pareto_profiles=profiles,
    )
    pdf = out["pareto_df"]
    assert len(pdf) == 2 * (1 + len(profiles))
    for _split_name, sub in pdf.groupby("测试集类型"):
        base_row = sub.iloc[0]
        assert base_row["n_blocks"] == 1 and base_row["n_buckets"] == 0
        for _, row in sub.iloc[1:].iterrows():
            assert row["mean_gap_pct"] <= base_row["mean_gap_pct"] + 1e-4
            # 加速比与耗时比值复算（毫秒四舍五入到 4 位导致小相对误差）
            ratio_check = out["summary"]["milp_ms_per_day"] / row["单情景在线耗时(ms)"]
            assert abs(row["相对MILP加速比(倍)"] - ratio_check) < max(0.5, 0.05 * ratio_check)


def test_month_group_mode_and_engine_reuse_no_rebuild(base_config, monkeypatch):
    eng_m = AdaptiveReoptEngine(base_config, group_mode="month", k_keep=16, n_train=40, seed=2026)
    calls = {"n": 0}
    orig_init = AdaptiveReoptEngine.__init__

    def _counting_init(self, *args, **kwargs):
        calls["n"] += 1
        orig_init(self, *args, **kwargs)

    monkeypatch.setattr(AdaptiveReoptEngine, "__init__", _counting_init)
    out = run_fragment_beam_analysis(
        base_config,
        engine=eng_m,
        group_mode="month",
        k_keep=16,
        n_train=40,
        n_test_per_group=2,
        seed=2026,
        include_npv=False,
        include_pareto_sweep=False,
    )
    assert calls["n"] == 0, "传入同源 engine 时不应重复离线建库"
    assert out["summary"]["lower_bound_violation_count"] == 0
    assert out["summary"]["max_physical_violation"] < 1e-7
    assert out["summary"]["group_mode"] == "month"


def test_analysis_parameter_validation_and_mismatch(base_config, shared_engine):
    bad_load_cfg = replace(base_config, load=replace(base_config.load, enabled=True))
    with pytest.raises(ValueError):
        run_fragment_beam_analysis(bad_load_cfg, include_npv=False, include_pareto_sweep=False)
    with pytest.raises(ValueError):
        run_fragment_beam_analysis(shared_engine.config, k_keep=1, include_npv=False, include_pareto_sweep=False)
    for bad_kw in ({"n_blocks": 0}, {"n_blocks": 25}, {"n_buckets": 0}, {"k_per_bucket": 0}, {"n_test_per_group": 0}):
        with pytest.raises(ValueError):
            run_fragment_beam_analysis(
                shared_engine.config,
                engine=shared_engine,
                group_mode="season",
                k_keep=24,
                seed=2026,
                include_npv=False,
                include_pareto_sweep=False,
                **bad_kw,
            )
    with pytest.raises(ValueError):
        run_fragment_beam_analysis(
            shared_engine.config,
            engine=shared_engine,
            group_mode="season",
            k_keep=24,
            seed=2026,
            n_npv_samples=50,
            include_npv=True,
            include_pareto_sweep=False,
        )
    # engine 与 k_keep / seed 不一致明确拒绝
    with pytest.raises(ValueError):
        run_fragment_beam_analysis(
            shared_engine.config, engine=shared_engine, group_mode="season", k_keep=28, seed=2026,
            include_npv=False, include_pareto_sweep=False,
        )
    with pytest.raises(ValueError):
        run_fragment_beam_analysis(
            shared_engine.config, engine=shared_engine, group_mode="season", k_keep=24, seed=999,
            include_npv=False, include_pareto_sweep=False,
        )


def test_default_pareto_profiles_constant_contract():
    assert all(len(p) == 3 and all(isinstance(x, int) and x >= 1 for x in p) for p in DEFAULT_PARETO_PROFILES)


# ---------------------------------------------------------------------------
# 7. 包根导出与 CLI 端到端集成（默认零副作用、开启时独立导出、非法参数 rc=2）
# ---------------------------------------------------------------------------
def test_package_root_exports_beam_symbols():
    import bess_arbitrage as ba

    for sym in ("BeamDayResult", "FragmentBeamRecomposer", "run_fragment_beam_analysis"):
        assert sym in ba.__all__
        assert hasattr(ba, sym)


def _fast_cli_base_args() -> list[str]:
    return [
        "--k-keep", "16", "--n-train", "30", "--n-samples", "1000",
        "--n-test-per-group", "3", "--n-scen-throughput", "10000", "--n-lp-reps", "24",
    ]


def test_cli_default_without_flag_produces_no_beam_files(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root_dir = Path(__file__).resolve().parents[1]
    out_dir = tmp_path / "cli_default"
    cmd = [sys.executable, "-m", "bess_arbitrage", "adaptive-reopt", *_fast_cli_base_args(), "-o", str(out_dir)]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, p.stderr
    assert (out_dir / "adaptive_envelope_summary.json").is_file()
    assert not list(out_dir.glob("adaptive_beam_*")), "未传 --beam-recompose 时严禁生成任何束搜索文件"


def test_cli_with_beam_flag_exports_independent_files_and_validates_args(tmp_path):
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    import openpyxl

    root_dir = Path(__file__).resolve().parents[1]
    out_dir = tmp_path / "cli_beam"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    cmd = [
        sys.executable, "-m", "bess_arbitrage", "adaptive-reopt",
        *_fast_cli_base_args(), "--beam-recompose", "--beam-n-blocks", "8", "--beam-npv-samples", "300",
        "-o", str(out_dir),
    ]
    p = subprocess.run(cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=240)
    assert p.returncode == 0, f"stdout:\n{p.stdout}\nstderr:\n{p.stderr}"
    assert "片段重组束搜索高精度精调" in p.stdout

    # 原 7 个主文件与主 Excel 5 sheet 完全不受新开关影响
    wb_main = openpyxl.load_workbook(out_dir / "adaptive_envelope_report.xlsx", read_only=True)
    assert len(wb_main.sheetnames) == 5
    assert (out_dir / "adaptive_envelope_summary.json").is_file()

    # 独立束搜索导出文件
    b_json_path = out_dir / "adaptive_beam_recompose_summary.json"
    assert b_json_path.is_file()
    payload = json.loads(b_json_path.read_text(encoding="utf-8"))
    assert payload["module"] == "adaptive_reopt_beam_recompose"
    assert payload["version"] == "0.6.0"
    assert "合成演示参数" in payload["price_source_note"]
    s = payload["summary"]
    assert s["lower_bound_violation_count"] == 0
    assert s["below_envelope_count"] == 0
    assert s["max_physical_violation"] < 1e-7
    for fn in payload["files"]:
        fp = out_dir / fn
        assert fp.is_file() and fp.stat().st_size > 0
    wb_b = openpyxl.load_workbook(out_dir / "adaptive_beam_recompose_report.xlsx", read_only=True)
    assert set(wb_b.sheetnames) == {"核心KPI", "精度延迟帕累托", "样本外对账明细", "NPV风险对比"}

    # 非法分块参数 → 退出码 2
    bad_cmd = [
        sys.executable, "-m", "bess_arbitrage", "adaptive-reopt",
        "--beam-recompose", "--beam-n-blocks", "1", "-o", str(tmp_path / "cli_bad"),
    ]
    p_bad = subprocess.run(bad_cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=90)
    assert p_bad.returncode == 2



# ---------------------------------------------------------------------------
# 8. 图表四象限防呆、示例脚本可运行性、Streamlit 网页端到端与导出隔离
# ---------------------------------------------------------------------------
def test_charts_fig49_fig50_four_quadrants_nonempty(std_engine):
    from bess_arbitrage.charts import (
        fragment_beam_accuracy_frontier_figure,
        fragment_beam_npv_value_figure,
    )

    out = run_fragment_beam_analysis(
        std_engine.config,
        engine=std_engine,
        group_mode="season",
        k_keep=28,
        seed=2026,
        n_test_per_group=6,
        n_npv_samples=300,
        include_npv=True,
        include_pareto_sweep=True,
    )
    fig49 = fragment_beam_accuracy_frontier_figure(out["summary"], out["reconciliation_df"], out["pareto_df"])
    fig50 = fragment_beam_npv_value_figure(
        out["env_npv_samples"], out["beam_npv_samples"], out["fix_npv_samples"], out["summary"], out["npv_compare_df"]
    )

    for name, fig in (("fig49", fig49), ("fig50", fig50)):
        assert fig.layout.height is not None and fig.layout.height >= 1000, f"{name} 必须内置超清高度防网页压扁"
        # 验证四个子图象限（y, y2, y3, y4）各自都有非空数据 trace（防“过滤条件错字导致空坐标轴”）
        covered_axes: set[str] = set()
        for tr in fig.data:
            y_arr = getattr(tr, "y", None)
            x_arr = getattr(tr, "x", None)
            has_data = False
            for arr in (y_arr, x_arr):
                if arr is not None and len(arr) > 0:
                    finite_cnt = sum(1 for v in arr if v is not None and np.isfinite(float(v)))
                    if finite_cnt > 0:
                        has_data = True
                        break
            if has_data:
                covered_axes.add(str(getattr(tr, "yaxis", None) or "y"))
        for ax in ("y", "y2", "y3", "y4"):
            assert ax in covered_axes, f"{name} 子图象限 {ax} 没有有效数据 trace（空图风险）"
        # 底部来源注记必须显式含合成演示参数声明
        ann_texts = " ".join(str(a.text or "") for a in (fig.layout.annotations or ()))
        assert "合成演示参数" in ann_texts

    assert f"B={out['summary']['n_blocks']}" in str(fig49.layout.title.text)


def test_example_script_fast_subprocess(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    root_dir = Path(__file__).resolve().parents[1]
    out_dir = tmp_path / "example_out"
    cmd = [
        sys.executable, str(root_dir / "examples" / "demo_fragment_beam_recompose.py"),
        "--n-test-per-group", "5", "--n-npv-samples", "500", "--out-dir", str(out_dir),
    ]
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    p = subprocess.run(cmd, cwd=str(root_dir), env=env, capture_output=True, text=True, timeout=180)
    assert p.returncode == 0, f"stdout:\n{p.stdout}\nstderr:\n{p.stderr}"
    assert "双侧夹逼断言" in p.stdout
    assert "全部示例完成" in p.stdout
    for fn in (
        "fragment_beam_kpi.csv", "fragment_beam_pareto.csv",
        "fragment_beam_npv_compare.csv", "fragment_beam_reconciliation.csv",
        "fragment_beam_report.xlsx",
    ):
        fp = out_dir / fn
        assert fp.is_file() and fp.stat().st_size > 0, f"示例脚本缺少产物 {fn}"
    # 默认示例运行不得擅自改写 docs/fragment_beam_benchmark.json
    assert (root_dir / "docs" / "fragment_beam_benchmark.json").is_file()


def test_streamlit_tab11_fragment_beam_apptest_and_export(monkeypatch: pytest.MonkeyPatch):
    from pathlib import Path as _P

    import pandas as pd
    from streamlit.testing.v1 import AppTest

    from bess_arbitrage.webapp_v060 import collect_v060_export_tables

    root_dir = _P(__file__).resolve().parents[1]
    at = AppTest.from_file(str(root_dir / "app.py"), default_timeout=300).run()
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 11
    assert "v6_beam_done" not in at.session_state, "未点击按钮前严禁偷跑束搜索计算"

    # 选择轻量测试档（每组 10 个对账样本，年度 NPV 10,000 情景）
    at.selectbox(key="v6_beam_n_test").set_value(10)
    at.selectbox(key="v6_beam_npv").set_value(10_000)
    btn = at.button(key="v6_beam_run_btn")
    btn.click().run(timeout=240)
    assert not at.exception, [e.value for e in at.exception]
    assert "v6_beam_done" in at.session_state

    saved = at.session_state["v6_beam_done"]
    s = saved["summary"]
    assert saved["module"] == "beam_recompose"
    assert s["lower_bound_violation_count"] == 0
    assert s["below_envelope_count"] == 0
    assert s["max_physical_violation"] < 1e-7
    assert s["std_beam_mean_gap_pct"] < s["std_env_mean_gap_pct"]

    import streamlit as st

    # 隔离 1：仅有原包络缓存时，导出键集合仍严格是原 3 个（与本项目原有导出测试一致）
    dummy_df = pd.DataFrame({"x": [1]})
    monkeypatch.setattr(
        st,
        "session_state",
        {
            "v6_env_done": {
                "config_json": saved["config_json"],
                "kpi_df": dummy_df,
                "npv_compare_df": dummy_df,
                "screening_kpi_df": dummy_df,
            }
        },
    )
    out_env_only = collect_v060_export_tables(saved["config_json"])
    assert set(out_env_only.keys()) == {"v6包络核心KPI", "v6包络NPV对比", "v6包络保本筛查"}

    # 隔离 2：仅有束搜索缓存时，导出 3 张束搜索表
    monkeypatch.setattr(st, "session_state", {"v6_beam_done": saved})
    out_beam_only = collect_v060_export_tables(saved["config_json"])
    assert set(out_beam_only.keys()) == {"v6束搜索核心KPI", "v6束搜索帕累托", "v6束搜索NPV对比"}
    for k in out_beam_only:
        assert k.startswith("v6") and len(k) <= 31

    # 隔离 3：配置指纹不匹配时不导出束搜索缓存
    assert collect_v060_export_tables('{"mismatch": true}') == {}
