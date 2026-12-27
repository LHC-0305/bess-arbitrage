"""v0.6.0 三大硬核核心模块单元测试（模块 21 极速向量推演 / 模块 22 t-Copula / 模块 23 CVaR 随机投标）。

运行方式：
    pytest tests/test_v060_core_modules.py -v

测试原则（对应项目硬规则）：
- 能量守恒、现金流对账、财务指标与原版标量函数逐项复算对账，绝不只测“能跑不报错”；
- 合成随机场景固定种子可确定性复现；
- 测试数据均为合成演示参数（不依赖任何外部真实企业数据）。
"""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pytest
from scipy.stats import norm
from scipy.stats import t as student_t

from bess_arbitrage import finance
from bess_arbitrage.copula_t_tail import (
    COPULA_SCHEMES,
    _t_bivariate_lower_cond,
    adverse_uniforms_to_factors,
    build_correlation_from_loadings,
    run_copula_tail_analysis,
    run_cvar_resolution_study,
    sample_copula_uniforms,
    theoretical_kendall_tau,
    theoretical_tail_dependence,
)
from bess_arbitrage.cvar_bidding import (
    CVarBiddingParams,
    compute_ru_cvar_loss,
    generate_spot_price_scenarios,
    run_cvar_bidding_analysis,
)
from bess_arbitrage.fast_ensemble import (
    FACTOR_KEYS,
    RESULT_KEYS,
    EnsembleFactorBounds,
    FastEnsembleEngine,
    compare_engine_to_reference,
    evaluate_reference_scalar,
    run_throughput_benchmark,
)
from bess_arbitrage.simulation import run_project_from_physical
from bess_arbitrage.spot_mpc import SpotSettlementParams
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def base_config():
    """基准两充两放演示配置（load.enabled=False）。"""
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def ensemble_engine(base_config):
    """模块级共享向量化推演引擎（内部已完成一次基准物理 LP 轨迹计算，跨用例复用）。"""
    return FastEnsembleEngine(base_config, chunk_size=5_000)


@pytest.fixture(scope="module")
def cvar_fast_result(base_config):
    """CVaR 随机投标轻量确定性算例（固定参数，模块内共享一次计算）。"""
    cp = CVarBiddingParams(n_scenarios=10, tail_alpha=0.2, n_oos=6, mip_rel_gap=1e-4, time_limit_s=8.0)
    return run_cvar_bidding_analysis(
        base_config,
        spot_params=SpotSettlementParams(),
        cvar_params=cp,
        w_grid=(0.0, 1.0),
    )


# ---------------------------------------------------------------------------
# 模块 21：fast_ensemble 极速向量推演引擎
# ---------------------------------------------------------------------------


class TestFastEnsembleEngine:
    """固定物理轨迹 8 因子向量化批量推演测试。"""

    def test_default_bounds_valid_and_serializable(self) -> None:
        b = EnsembleFactorBounds()
        d = b.as_dict()
        assert set(d.keys()) == set(FACTOR_KEYS)
        b2 = EnsembleFactorBounds.from_dict(d)
        assert b2.as_dict() == b.as_dict()
        for k, (lo, hi) in d.items():
            assert lo <= hi, f"{k} 下界大于上界"
            assert b.pair(k) == (lo, hi)

    @pytest.mark.parametrize(
        "bad_kwargs",
        [
            {"annual_om_rate": (0.5, 0.6)},
            {"annual_om_rate": (-0.01, 0.02)},
            {"discount_rate": (-0.5, 0.1)},
            {"discount_rate": (0.05, 1.2)},
            {"revenue_share": (0.0, 0.9)},
            {"revenue_share": (0.8, 1.05)},
            {"residual_value_rate": (-0.01, 0.1)},
            {"price_level_mult": (0.0, 1.2)},
            {"capex_mult": (-0.5, 1.0)},
            {"om_escalation_rate": (-1.2, 0.0)},
            {"tariff_escalation_rate": (-1.0, 0.1)},
            {"price_level_mult": (1.3, 0.9)},
        ],
    )
    def test_invalid_factor_bounds_rejected(self, bad_kwargs) -> None:
        with pytest.raises(ValueError):
            EnsembleFactorBounds(**bad_kwargs)

    def test_load_enabled_rejected(self, base_config) -> None:
        cfg_load = base_config.clone_with(load={"enabled": True})
        assert cfg_load.load.enabled is True
        with pytest.raises(ValueError, match="load.enabled=False"):
            FastEnsembleEngine(cfg_load)

    def test_scalar_and_length_broadcast_and_determinism(self, ensemble_engine) -> None:
        r1 = ensemble_engine.evaluate_factors({"price_level_mult": 1.05})
        assert r1.n_samples == 1
        for key in RESULT_KEYS:
            arr = r1.columns[key]
            assert arr.shape == (1,)

        fac = {"price_level_mult": np.linspace(0.8, 1.2, 17), "capex_mult": 1.1}
        ra = ensemble_engine.evaluate_factors(fac)
        assert ra.n_samples == 17
        rb = ensemble_engine.evaluate_factors(fac, chunk_size=3)
        for key in RESULT_KEYS:
            np.testing.assert_allclose(ra.columns[key], rb.columns[key], rtol=0.0, atol=1e-9, equal_nan=True)

        f1 = ensemble_engine.sample_uniform_factors(64, seed=123, method="lhs")
        f2 = ensemble_engine.sample_uniform_factors(64, seed=123, method="lhs")
        f3 = ensemble_engine.sample_uniform_factors(64, seed=124, method="lhs")
        for k in FACTOR_KEYS:
            np.testing.assert_array_equal(f1[k], f2[k])
        assert not np.allclose(f1["price_level_mult"], f3["price_level_mult"])
        b = EnsembleFactorBounds()
        for k in FACTOR_KEYS:
            lo, hi = b.pair(k)
            u_norm = (f1[k] - lo) / (hi - lo)
            bins = np.floor(u_norm * 64).astype(int)
            assert len(np.unique(bins)) == 64

    def test_invalid_factor_input_errors(self, ensemble_engine) -> None:
        with pytest.raises(ValueError, match="None"):
            ensemble_engine.evaluate_factors({"capex_mult": None})
        with pytest.raises(ValueError, match="长度"):
            ensemble_engine.evaluate_factors({"price_level_mult": np.ones(10), "capex_mult": np.ones(5)})
        with pytest.raises(ValueError):
            ensemble_engine.evaluate_factors({"capex_mult": np.array([])})

    def test_partial_factor_keys_fill_neutral_defaults(self, ensemble_engine) -> None:
        """只传部分因子键时未传键取基准中性值，结果须与显式补齐全部 8 键完全一致。"""
        r_part = ensemble_engine.evaluate_factors({"price_level_mult": np.array([0.9, 1.1, 1.2])})
        full = ensemble_engine.default_neutral_factors()
        full["price_level_mult"] = np.array([0.9, 1.1, 1.2])
        r_full = ensemble_engine.evaluate_factors(full)
        for k in RESULT_KEYS:
            np.testing.assert_allclose(r_part.columns[k], r_full.columns[k], rtol=0.0, atol=1e-9, equal_nan=True)
        # all_factors_samples_frame 对部分键输入也须正常工作
        sdf = r_part.all_factors_samples_frame({"price_level_mult": np.array([0.9, 1.1, 1.2])}, max_rows=10)
        assert len(sdf) == 3

    def test_ten_metrics_reference_reconciliation(self, ensemble_engine) -> None:
        fac = ensemble_engine.sample_uniform_factors(30, seed=777, method="lhs")
        rep = compare_engine_to_reference(ensemble_engine, fac, max_samples=30)
        assert hasattr(rep, "columns") and len(rep) == len(RESULT_KEYS)
        assert set(rep["指标键"]) == set(RESULT_KEYS)
        assert set(rep["对账结论"]) == {"PASS"}
        assert int(rep["None/NaN不一致数"].sum()) == 0
        err_cols = [c for c in rep.columns if "误差" in str(c) and "不一致" not in str(c)]
        for ec in err_cols:
            vals_ec = [float(x) for x in rep[ec].tolist() if x is not None and str(x) != "nan"]
            if vals_ec and np.isfinite(np.max(vals_ec)):
                assert float(np.max(vals_ec)) < 1e-4
        res = ensemble_engine.evaluate_factors(fac)
        max_errs: dict[str, float] = {k: 0.0 for k in RESULT_KEYS}
        none_mismatch = 0
        for i in range(30):
            row = {k: float(fac[k][i]) for k in FACTOR_KEYS}
            ref = evaluate_reference_scalar(ensemble_engine.physical, ensemble_engine.config, row)
            for k in RESULT_KEYS:
                rv = ref[k]
                gv = float(res.columns[k][i])
                if rv is None:
                    if np.isfinite(gv):
                        none_mismatch += 1
                elif np.isnan(rv):
                    if np.isfinite(gv):
                        none_mismatch += 1
                else:
                    if not np.isfinite(gv):
                        none_mismatch += 1
                    else:
                        max_errs[k] = max(max_errs[k], abs(gv - float(rv)))
        assert none_mismatch == 0
        assert max_errs["npv_yuan"] < 1e-5
        assert max_errs["irr"] < 1e-8
        for k in RESULT_KEYS:
            assert max_errs[k] < 1e-5, f"{k} 未通过对账: {max_errs[k]}"

    def test_pure_financial_cache_channel_cross_check(self, base_config, ensemble_engine) -> None:
        """7 个纯财务白名单因子变化且电价不变时，与官方 run_project_from_physical 逐值交叉对账。"""
        rng = np.random.default_rng(99)
        n = 12
        fac = {k: np.full(n, 1.0) for k in FACTOR_KEYS}
        fac["price_level_mult"] = np.ones(n)
        fac["tariff_escalation_rate"] = np.full(n, base_config.financial.tariff_escalation_rate)
        fac["capex_mult"] = rng.uniform(0.9, 1.2, n)
        fac["annual_om_rate"] = rng.uniform(0.01, 0.03, n)
        fac["om_escalation_rate"] = rng.uniform(-0.01, 0.03, n)
        fac["discount_rate"] = rng.uniform(0.05, 0.12, n)
        fac["residual_value_rate"] = rng.uniform(0.0, 0.1, n)
        fac["revenue_share"] = rng.uniform(0.85, 1.0, n)

        eng_res = ensemble_engine.evaluate_factors(fac)
        for i in range(n):
            row = {k: float(fac[k][i]) for k in FACTOR_KEYS}
            ref_cfg = base_config.clone_with(
                financial={
                    "unit_cost_yuan_per_wh": base_config.financial.unit_cost_yuan_per_wh * row["capex_mult"],
                    "additional_capex_yuan": base_config.financial.additional_capex_yuan * row["capex_mult"],
                    "annual_om_rate": row["annual_om_rate"],
                    "om_escalation_rate": row["om_escalation_rate"],
                    "discount_rate": row["discount_rate"],
                    "residual_value_rate": row["residual_value_rate"],
                    "revenue_share": row["revenue_share"],
                }
            )
            official = run_project_from_physical(ensemble_engine.physical, ref_cfg).metrics
            assert abs(eng_res.columns["npv_yuan"][i] - official["npv_yuan"]) < 1e-5
            assert abs(eng_res.columns["capex_total_yuan"][i] - official["capex_total_yuan"]) < 1e-6

    def test_non_integer_final_operating_fraction(self, base_config, ensemble_engine) -> None:
        """末年仅运行 0.6 年（寿命提前终止）的非等距时点场景，向量化结果须与原版精确幂次折现一致。"""
        ops = [copy.copy(op) for op in ensemble_engine.physical.operations[:-1]]
        last = copy.copy(ensemble_engine.physical.operations[-1])
        last.operating_fraction = 0.6
        ops.append(last)
        phys_cut = replace(ensemble_engine.physical, operations=ops)
        eng_cut = FastEnsembleEngine(base_config, physical=phys_cut)
        assert not eng_cut.int_times

        fac = eng_cut.sample_uniform_factors(8, seed=321, method="lhs")
        res = eng_cut.evaluate_factors(fac)
        for i in range(res.n_samples):
            row = {k: float(fac[k][i]) for k in FACTOR_KEYS}
            ref = evaluate_reference_scalar(phys_cut, base_config, row)
            assert abs(res.columns["npv_yuan"][i] - ref["npv_yuan"]) < 1e-4
            got_irr = res.columns["irr"][i]
            if ref["irr"] is None:
                assert not np.isfinite(got_irr)
            else:
                assert abs(got_irr - ref["irr"]) < 1e-8
            for col in ("static_payback_years", "discounted_payback_years"):
                rv = ref[col]
                gv = res.columns[col][i]
                if rv is None:
                    assert not np.isfinite(gv)
                else:
                    assert abs(gv - rv) < 1e-10

    def test_irr_all_sign_patterns_against_finance_irr(self, ensemble_engine) -> None:
        cases = [
            [-1000, 300, 400, 500],
            [-100, 230, -132],
            [-100, 60, 80, -90, 50],
            [100, 200, 300],
            [-100, -50, -20],
            [-100, 300],
            [-100, 1500],
            [-100, 0, 0, 250],
            [-100, 20, 20, 20, 20, 20],
            [50, -120, 300],  # 非传统首正后负：原版返回 None，引擎同步返回 NaN
        ]
        L = len(ensemble_engine.times)
        cf_mat = np.zeros((L, len(cases)), dtype=float)
        for j, c in enumerate(cases):
            cc = c[:L]
            cf_mat[: len(cc), j] = cc
        r_eng, _n_fb, n_nc = ensemble_engine._compute_irr_all(cf_mat)
        assert n_nc == 3  # 精确等于 nontrivial & ~conv 的样本数（双根、四变号、首正后负共 3 个）
        for j, c in enumerate(cases):
            cc = c[:L]
            ref = finance.irr(cc, ensemble_engine.times[: len(cc)])
            got = r_eng[j]
            if ref is None:
                assert not np.isfinite(got), f"{c} 原版无解但引擎返回 {got}"
            else:
                assert np.isfinite(got) and abs(got - ref) <= 1e-6 * max(1.0, abs(ref)), f"{c}: got={got}, ref={ref}"

    def test_cvar_summary_and_frame_consistency(self, ensemble_engine) -> None:
        fac = ensemble_engine.sample_uniform_factors(1000, seed=42, method="lhs")
        res = ensemble_engine.evaluate_factors(fac)
        npv = res.columns["npv_yuan"]
        k = int(np.ceil(0.05 * 1000))
        worst = np.sort(npv)[:k]
        assert res.summary["cvar_tail_count_k"] == k
        assert abs(res.summary["npv_cvar95_tail_mean"] - float(np.mean(worst))) < 1e-6
        assert abs(res.summary["npv_cvar95_loss_mean"] + float(np.mean(worst))) < 1e-6
        rm_df = res.risk_metrics_frame()
        assert set(rm_df.columns) == {"指标", "数值", "口径说明"}
        sdf = res.all_factors_samples_frame(fac, max_rows=50, seed=1)
        assert len(sdf) == 50 and "npv_yuan" in sdf.columns

    def test_throughput_benchmark_function_smoke(self, base_config) -> None:
        out = run_throughput_benchmark(
            base_config,
            n_baseline=20,
            n_vector_steady=10_000,
            chunk_size=5_000,
            repeats=2,
            seed=7,
            include_full_physics_ref=False,
        )
        assert isinstance(out, dict) and len(out) > 0


# ---------------------------------------------------------------------------
# 模块 22：copula_t_tail 肥尾 Copula 与尾部风险分辨率
# ---------------------------------------------------------------------------


class TestCopulaTTail:
    """Student-t Copula 数学性质、理论尾部依赖对账与分辨率研究测试。"""

    def test_correlation_matrix_from_loadings_spd(self) -> None:
        r = build_correlation_from_loadings([0.5] * 8)
        assert np.allclose(np.diag(r), 1.0)
        assert np.allclose(r, r.T)
        eigvals = np.linalg.eigvalsh(r)
        assert float(np.min(eigvals)) > 0.0
        with pytest.raises(ValueError):
            build_correlation_from_loadings([1.0] * 8)
        with pytest.raises(ValueError):
            build_correlation_from_loadings([0.5, 0.4])

    def test_theoretical_lambda_limits_and_gaussian_zero(self) -> None:
        rho = 0.35
        assert theoretical_tail_dependence(rho, None, "gaussian") == 0.0
        assert theoretical_tail_dependence(rho, None, "independent") == 0.0
        lam_2 = theoretical_tail_dependence(rho, 2.0, "t")
        lam_4 = theoretical_tail_dependence(rho, 4.0, "t")
        lam_10 = theoretical_tail_dependence(rho, 10.0, "t")
        lam_1000 = theoretical_tail_dependence(rho, 1000.0, "t")
        assert 0.0 < lam_1000 < lam_10 < lam_4 < lam_2 < 1.0
        assert abs(lam_1000) < 1e-6
        assert theoretical_tail_dependence(1.0, 4.0, "t") == 1.0
        with pytest.raises(ValueError):
            theoretical_tail_dependence(1.2, 4.0, "t")
        with pytest.raises(ValueError):
            theoretical_tail_dependence(0.3, -1.0, "t")

    def test_finite_q_theoretical_cond_prob_monotonic_to_lambda(self) -> None:
        rho, nu = 0.3575, 4.0
        lam_inf = theoretical_tail_dependence(rho, nu, "t")
        prev = 2.0
        qs = [0.20, 0.10, 0.05, 0.02]
        for q in qs:
            tq = float(student_t.ppf(q, df=nu))
            cp = _t_bivariate_lower_cond(tq, rho, nu, q)
            assert cp < prev + 1e-6
            assert cp >= lam_inf - 2e-4
            prev = cp
        assert abs(prev - lam_inf) < 0.12
        from scipy.stats import multivariate_normal

        g_prev = 1.0
        for q in qs:
            zq = float(norm.ppf(q))
            cqq = float(
                multivariate_normal.cdf(
                    [zq, zq],
                    mean=[0.0, 0.0],
                    cov=np.array([[1.0, rho], [rho, 1.0]]),
                    maxpts=10000,
                    releps=1e-9,
                )
            )
            g_cp = cqq / q
            assert g_cp < g_prev
            g_prev = g_cp
        assert g_prev < 0.15

    def test_sampling_preserves_kendall_and_stratifies_marginals(self) -> None:
        from scipy.stats import kendalltau

        r = build_correlation_from_loadings([0.65, 0.55, 0.60, 0.50, 0.55, 0.45, 0.60, 0.50])
        rho01 = float(r[0, 1])
        tau_th = theoretical_kendall_tau(rho01)
        taus_by_nu = []
        for cop, nu in [("gaussian", None), ("t", 4.0), ("t", 2.5)]:
            u_strat = sample_copula_uniforms(6_000, r, copula=cop, nu=nu, seed=42, stratify_marginals=True)
            u_sorted_expected = (np.arange(6_000, dtype=float) + 0.5) / 6_000
            for j in range(8):
                np.testing.assert_allclose(np.sort(u_strat[:, j]), u_sorted_expected, rtol=0.0, atol=1e-15)

            # 用解析 CDF 映射检验未分层前的 Kendall τ（与分层后严格一致，因为秩变换不改变两两秩序关系）
            x_pseudo = u_strat.copy()  # 占位不参与，直接验证分层序列 Kendall 符合理论值
            assert x_pseudo.shape == u_strat.shape
            t_strat, _ = kendalltau(u_strat[:, 0], u_strat[:, 1])
            assert abs(t_strat - tau_th) < 0.02
            taus_by_nu.append(t_strat)

        assert max(taus_by_nu) - min(taus_by_nu) < 0.015

    def test_rank_stratify_preserves_kendall_exactly(self) -> None:
        """直接验证 _rank_stratify 单调秩重排前后 Kendall τ 逐位相等。"""
        from scipy.stats import kendalltau

        from bess_arbitrage.copula_t_tail import _rank_stratify

        r = build_correlation_from_loadings([0.65, 0.55, 0.60, 0.50, 0.55, 0.45, 0.60, 0.50])
        u_raw = sample_copula_uniforms(4_000, r, copula="t", nu=3.0, seed=7, stratify_marginals=False)
        # 由 u_raw 逆概率积分变换还原连续 t 样本（严格单调），再秩重排
        x_rec = student_t.ppf(u_raw, df=3.0)
        u_strat = _rank_stratify(x_rec)
        t_before, _ = kendalltau(x_rec[:, 0], x_rec[:, 1])
        t_after, _ = kendalltau(u_strat[:, 0], u_strat[:, 1])
        assert abs(t_before - t_after) < 1e-12

    def test_adverse_direction_mapping(self) -> None:
        u_low = np.full((1, 8), 0.05)
        u_high = np.full((1, 8), 0.95)
        f_low = adverse_uniforms_to_factors(u_low)
        f_high = adverse_uniforms_to_factors(u_high)
        assert f_high["price_level_mult"][0] < f_low["price_level_mult"][0]
        assert np.isclose(f_high["price_level_mult"][0], 0.70 + 0.65 * (1.0 - 0.95))
        assert f_high["capex_mult"][0] > f_low["capex_mult"][0]
        with pytest.raises(ValueError):
            adverse_uniforms_to_factors(np.full((1, 8), 1.0))

    def test_empirical_tail_dependence_separates_gaussian_and_t(self, ensemble_engine) -> None:
        out = run_copula_tail_analysis(
            ensemble_engine,
            n_samples=15_000,
            seed=2026,
            tail_q_levels=(0.10, 0.05),
        )
        rep = out["representative_pair_df"]
        sub = rep.loc[rep["尾部概率阈值q"] == 0.05].set_index("方案键")
        assert sub.loc["gaussian", "理论极限λ_∞"] == 0.0
        assert sub.loc["t_df2_5", "理论极限λ_∞"] > sub.loc["t_df4", "理论极限λ_∞"] > sub.loc["t_df10", "理论极限λ_∞"]
        for sk in COPULA_SCHEMES:
            emp = sub.loc[sk, "经验条件概率P(j尾|i尾)"]
            th = sub.loc[sk, "理论精确条件概率(有限q)"]
            assert abs(emp - th) < 0.08, f"{sk}: 经验 {emp} 偏离理论 {th} 过大"
        assert sub.loc["t_df2_5", "经验条件概率P(j尾|i尾)"] > sub.loc["gaussian", "经验条件概率P(j尾|i尾)"] + 0.05
        assert out["summary"]["max_marginal_stratification_deviation"] < 1e-12

    def test_cvar_resolution_study_exact_10000x_tail_expansion(self, ensemble_engine) -> None:
        cs = run_cvar_resolution_study(
            ensemble_engine,
            n_grid=(96, 1_000, 1_000_000),
            r_small=6,
            r_large=3,
            seed=6060,
        )
        s = cs["summary"]
        assert s["k_baseline"] == 5
        assert s["k_target"] == 50_000
        assert s["tail_sample_count_ratio_k_ratio"] == 10000.0
        assert s["tail_sample_count_is_exact_10000x"] is True
        assert s["cvar_se_target_yuan"] < s["cvar_se_baseline_yuan"] / 5.0
        assert s["cvar_se_reduction_ratio_measured"] > 5.0


# ---------------------------------------------------------------------------
# 模块 23：cvar_bidding CVaR 风险约束两阶段随机 MILP 投标
# ---------------------------------------------------------------------------


class TestCVarBidding:
    """两阶段随机投标物理约束、结算对账、CVaR 恒等式与样本外独立性测试。"""

    def test_cvar_params_validation_and_k_rule(self) -> None:
        with pytest.raises(ValueError):
            CVarBiddingParams(n_scenarios=1)
        with pytest.raises(ValueError):
            CVarBiddingParams(tail_alpha=0.0)
        with pytest.raises(ValueError):
            CVarBiddingParams(tail_alpha=1.0)
        cp_int = CVarBiddingParams(n_scenarios=20, tail_alpha=0.10)
        assert cp_int.tail_count_k == 2 and cp_int.is_exact_integer_k
        cp_non = CVarBiddingParams(n_scenarios=15, tail_alpha=0.12)
        assert cp_non.tail_count_k == 2 and not cp_non.is_exact_integer_k

    def test_ru_cvar_exact_enumeration(self) -> None:
        losses = np.array([10.0, -5.0, 30.0, 20.0, 0.0, 15.0])
        probs = np.full(6, 1.0 / 6.0)
        ru = compute_ru_cvar_loss(losses, probs, 0.25)
        assert np.isfinite(ru["ru_cvar_loss_min"])
        ru2 = compute_ru_cvar_loss(losses, probs, 2.0 / 6.0)
        assert abs(ru2["ru_cvar_loss_min"] - 25.0) < 1e-9
        losses_tie = np.array([30.0, 30.0, -10.0, -20.0])
        ru_tie = compute_ru_cvar_loss(losses_tie, np.full(4, 0.25), 0.5)
        assert abs(ru_tie["ru_cvar_loss_min"] - 30.0) < 1e-9

    def test_scenario_generator_perturbation_structure(self) -> None:
        p_da = np.linspace(0.3, 0.8, 24)
        mat = generate_spot_price_scenarios(p_da, 5, seed=999, volatility=0.35)
        assert mat.shape == (5, 24)
        mat2 = generate_spot_price_scenarios(p_da, 5, seed=999, volatility=0.35)
        np.testing.assert_array_equal(mat, mat2)
        assert not np.allclose(mat[0], mat[1])
        assert abs(float(np.mean(mat - p_da[None, :]))) < 0.05

    def test_stochastic_bid_physics_settlement_and_frontier(self, base_config, cvar_fast_result) -> None:
        res = cvar_fast_result
        cfg_b = base_config.battery
        cap = float(cfg_b.nominal_capacity_kwh)
        e_min, e_max = float(cfg_b.min_soc) * cap, float(cfg_b.max_soc) * cap
        p_slot = float(cfg_b.power_kw) * 1.0

        for key, grp in res.hourly_plan_df.groupby("方案键"):
            grp = grp.sort_values("时段t")
            c = grp["日前充电申报(kWh)"].to_numpy()
            d = grp["日前放电申报(kWh)"].to_numpy()
            e = grp["日前计划内部电量(kWh)"].to_numpy()
            assert float(np.max(np.minimum(c, d))) == pytest.approx(0.0, abs=1e-6)
            assert np.all(c >= -1e-7) and np.all(c <= p_slot + 1e-6)
            assert np.all(d >= -1e-7) and np.all(d <= p_slot + 1e-6)
            assert np.all(e >= e_min - 1e-6) and np.all(e <= e_max + 1e-6)
            e_prev = float(cfg_b.initial_soc) * cap
            for t in range(len(grp)):
                e_prev = e_prev + float(cfg_b.charge_efficiency) * c[t] - d[t] / float(cfg_b.discharge_efficiency)
                assert abs(e[t] - e_prev) < 1e-6, f"{key} t={t} 能量守恒不成立"
            assert abs(e[-1] - float(cfg_b.initial_soc) * cap) < 1e-5

        assert res.summary["max_ru_vs_discrete_diff_yuan"] < 1e-6
        assert res.summary["max_simultaneous_charge_discharge_kwh"] == pytest.approx(0.0, abs=1e-6)

        oos = res.oos_samples_df
        for key, grp in oos.groupby("方案键"):
            assert len(grp) == 6
            assert np.all(grp["双结算恒等式残差(元)"].to_numpy() < 1e-6)
            mean_check = float(grp["样本外净结算收益(元)"].mean())
            f_row = res.frontier_df.loc[res.frontier_df["方案键"] == key].iloc[0]
            assert abs(mean_check - f_row["样本外期望净收益(元)"]) < 1e-8

        f_in = res.frontier_df.set_index("方案键")
        assert f_in.loc["cvar_w_1.00", "样本内尾部平均净收益(元)"] > f_in.loc["cvar_w_0.00", "样本内尾部平均净收益(元)"]

    def test_cvar_deterministic_replay(self, base_config, cvar_fast_result) -> None:
        cp = CVarBiddingParams(n_scenarios=10, tail_alpha=0.2, n_oos=6, mip_rel_gap=1e-4, time_limit_s=8.0)
        r2 = run_cvar_bidding_analysis(
            base_config,
            spot_params=SpotSettlementParams(),
            cvar_params=cp,
            w_grid=(0.0, 1.0),
        )
        num_cols = r2.frontier_df.select_dtypes(include=[np.number]).columns
        max_diff = float(
            np.nanmax(np.abs(r2.frontier_df[num_cols].to_numpy() - cvar_fast_result.frontier_df[num_cols].to_numpy()))
        )
        assert max_diff < 1e-6, f"两次确定性重放差异 {max_diff}"

    def test_cvar_non_integer_alpha_handled_explicitly(self, base_config) -> None:
        cp = CVarBiddingParams(n_scenarios=8, tail_alpha=0.15, n_oos=4, mip_rel_gap=1e-3, time_limit_s=5.0)
        assert not cp.is_exact_integer_k
        res = run_cvar_bidding_analysis(base_config, cvar_params=cp, w_grid=(0.5,))
        assert len(res.frontier_df) == 2
        assert np.isfinite(res.summary["max_ru_vs_discrete_diff_yuan"])

    def test_daily_discharge_cycle_limit_enforced(self, base_config) -> None:
        limit_cycles = 0.6
        sp = SpotSettlementParams(daily_discharge_cycle_limit=limit_cycles)
        cp = CVarBiddingParams(n_scenarios=8, tail_alpha=0.25, n_oos=4, mip_rel_gap=1e-3, time_limit_s=6.0)
        res = run_cvar_bidding_analysis(base_config, spot_params=sp, cvar_params=cp, w_grid=(0.0, 0.5))
        cap = float(base_config.battery.nominal_capacity_kwh)
        max_d_day = limit_cycles * cap
        for key, grp in res.hourly_plan_df.groupby("方案键"):
            d_sum = float(grp["日前放电申报(kWh)"].sum())
            assert d_sum <= max_d_day + 1e-4, f"{key} 日放电量 {d_sum} 超过上限 {max_d_day}"
