"""精确 6 折点闭式 CVaR 报价求解引擎（closed_form_cvar.py）单元测试。

所有精度测试均以 SciPy HiGHS 线性规划精确解或独立手算解析值为外部基准，绝不自证自圆。
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy.optimize import linprog


def _solve_scalar_lp_ref(
    p_prices: np.ndarray,
    q_da: float,
    q_lo: float,
    q_hi: float,
    band: float,
    pen_rate: float,
    fee: float,
    lam: float,
    alpha: float,
) -> tuple[float, float]:
    """独立的 HiGHS LP 参考求解器（标准 Rockafellar-Uryasev 形式，与闭式代码零共享逻辑）。"""
    p = np.asarray(p_prices, dtype=float).ravel()
    S = p.size
    n_var = 4 + S  # [q, c, h, eta, zeta_1..zeta_S]
    obj = np.zeros(n_var)
    obj[0] = -float(np.mean(p))
    obj[1] = float(fee)
    obj[2] = float(pen_rate)
    obj[3] = float(lam)
    obj[4:] = float(lam) / ((1.0 - alpha) * S)

    A_ub, b_ub = [], []
    # c >= -q  <=>  -q - c <= 0
    row = np.zeros(n_var)
    row[0], row[1] = -1.0, -1.0
    A_ub.append(row)
    b_ub.append(0.0)
    # 超额偏差 h >= (q - q_da) - band 且 h >= -(q - q_da) - band
    row = np.zeros(n_var)
    row[0], row[2] = 1.0, -1.0
    A_ub.append(row)
    b_ub.append(q_da + band)
    row = np.zeros(n_var)
    row[0], row[2] = -1.0, -1.0
    A_ub.append(row)
    b_ub.append(band - q_da)
    # 场景成本 cost_s <= eta + zeta_s  <=>  -q*p_s + fee*c + pen_rate*h - eta - zeta_s <= -q_da*p_s
    for s in range(S):
        row = np.zeros(n_var)
        row[0], row[1], row[2], row[3], row[4 + s] = -p[s], fee, pen_rate, -1.0, -1.0
        A_ub.append(row)
        b_ub.append(-q_da * p[s])

    bounds = [(q_lo, q_hi), (0.0, None), (0.0, None), (None, None)] + [(0.0, None)] * S
    res = linprog(obj, A_ub=np.array(A_ub), b_ub=np.array(b_ub), bounds=bounds, method="highs")
    assert res.success, res.message
    q_opt = float(res.x[0])
    costs = (q_da - q_opt) * p + fee * max(0.0, -q_opt) + pen_rate * max(0.0, abs(q_opt - q_da) - band)
    mean_c = float(np.mean(costs))
    srt = np.sort(costs)
    tm = (1.0 - alpha) * S
    kf = int(math.floor(tm + 1e-12))
    fr = tm - kf
    cv = (float(srt[S - kf :].sum()) if kf > 0 else 0.0) + (fr * float(srt[S - kf - 1]) if fr > 1e-12 else 0.0)
    j_val = mean_c + lam * (cv / tm)
    return j_val, q_opt


def test_hand_calculated_example_A_interior_solution_at_upper_bound():
    """手算对账例 A：现货高于日前且罚款温和，最优为满额超额放电 q_hi=200，目标精确为 -204 元。

    取 p=[1.0, 3.0], q_da=100, q_lo=0, q_hi=200, band=0, fee=0, pen_rate=0.2, lam=0.3, alpha=0.5：
    - 当 q <= 100：cost = [(100-q)*1.2, (100-q)*3.2]，J = 2.2(100-q) + 0.3*3.2(100-q) 随 q 严格递减；
    - 当 q >= 100（令 x=q-100>=0）：cost = [-0.8x, -2.8x]，均值 -1.8x，上尾（50%）为 -0.8x，
      J = -1.8x - 0.3*0.8x = -2.04x 仍随 q 严格递减。
    故全局最优在 q*=200（x=100），cost=[-80, -280]，均值 -180，CVaR=-80，J=-180-24=-204 元。
    """
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    res = solve_scalar_cvar_closed(
        [1.0, 3.0], q_da=100.0, q_lo=0.0, q_hi=200.0, band=0.0,
        pen_rate=0.2, fee=0.0, lam=0.3, alpha=0.5,
    )
    assert res.q_opt == pytest.approx(200.0, abs=1e-12)
    assert res.objective_yuan == pytest.approx(-204.0, abs=1e-12)
    assert res.mean_cost_yuan == pytest.approx(-180.0, abs=1e-12)
    assert res.cvar_cost_yuan == pytest.approx(-80.0, abs=1e-12)


def test_hand_calculated_example_B_kink_point_at_q_da():
    """手算对账例 B：罚款极重（3.5 元/kWh）时，最优精确停在内部折点 q*=q_da=100（偏差为 0）。"""
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    res = solve_scalar_cvar_closed(
        [1.0, 3.0], q_da=100.0, q_lo=0.0, q_hi=200.0, band=0.0,
        pen_rate=3.5, fee=0.0, lam=0.3, alpha=0.5,
    )
    assert res.q_opt == pytest.approx(100.0, abs=1e-12)
    assert res.deviation_kwh == pytest.approx(0.0, abs=1e-12)
    assert res.objective_yuan == pytest.approx(0.0, abs=1e-12)


def test_fractional_tail_weight_cvar_exact():
    """手算验证非整数尾部样本权重的离散经验 CVaR（经公开闭式结果间接与直接场景核对）。"""
    from bess_arbitrage.closed_form_cvar import _empirical_cvar_last_axis

    # p=[0, 0, 10], S=3, alpha=0.6 -> 尾部质量 tm=1.2, kf=1, fr=0.2 -> (10 + 0.2*0)/1.2 = 25/3
    mat = np.array([[0.0, 0.0, 10.0]])
    cv = float(_empirical_cvar_last_axis(mat, 0.6)[0])
    assert cv == pytest.approx(10.0 / 1.2, rel=1e-14)
    # alpha=0.7 -> tm=0.9, kf=0, fr=0.9 -> 0.9*10/0.9 = 10（尾部质量不足 1 个样本，CVaR 即最大样本本身）
    cv2 = float(_empirical_cvar_last_axis(mat, 0.7)[0])
    assert cv2 == pytest.approx(10.0, abs=1e-13)


def test_fixed_bounds_degenerate_case():
    """q_lo == q_hi 时物理空间锁死，闭式解严格等于固定电量。"""
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    res = solve_scalar_cvar_closed(
        [-2.0, 0.5, 6.0], q_da=80.0, q_lo=-40.0, q_hi=-40.0,
        band=5.0, pen_rate=0.15, lam=0.5, alpha=0.95,
    )
    assert res.q_opt == -40.0
    assert res.c_opt == 40.0
    assert res.d_opt == 0.0


def test_scalar_closed_matches_highs_lp_120_random_problems():
    """120 组覆盖负电价、尖峰、零带宽、非对称上下界的随机问题与 HiGHS LP 精确对拍。"""
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    rng = np.random.default_rng(20261226)
    max_dj, max_dq = 0.0, 0.0
    for i in range(120):
        S = int(rng.integers(3, 90))
        p = rng.normal(0.5, 1.8, size=S)
        if i % 2 == 0:
            p[int(rng.integers(0, S))] = -rng.uniform(0.5, 5.0)
        if i % 3 == 0:
            p[int(rng.integers(0, S))] = rng.uniform(4.0, 15.0)
        q_da = float(rng.uniform(-400.0, 400.0))
        q_lo = float(rng.uniform(-500.0, q_da))
        q_hi = float(rng.uniform(q_da, 500.0))
        band = float(rng.choice([0.0, 5.0, 20.0, 60.0]))
        pen = float(rng.choice([0.05, 0.15, 0.6, 2.5]))
        fee = float(rng.choice([0.0, 0.02, 0.15]))
        lam = float(rng.choice([0.0, 0.1, 0.3, 1.0, 3.0]))
        alpha = float(rng.choice([0.5, 0.8, 0.9, 0.95, 0.975, 0.99]))

        j_lp, q_lp = _solve_scalar_lp_ref(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
        res = solve_scalar_cvar_closed(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
        max_dj = max(max_dj, abs(j_lp - res.objective_yuan))
        max_dq = max(max_dq, abs(q_lp - res.q_opt))
    assert max_dj < 1e-7, f"目标值最大偏差超限: {max_dj}"
    assert max_dq < 1e-6, f"决策最大偏差超限: {max_dq}"


def test_closed_solution_dominates_all_random_feasible_candidates():
    """凸函数全局最优性验证：闭式目标值绝不高于任意随机抽取的其他可行点的目标值。"""
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    rng = np.random.default_rng(31415)
    p = np.array([-1.2, -0.4, 0.3, 0.5, 0.6, 1.4, 5.0])
    q_da, q_lo, q_hi, band, pen, fee, lam, alpha = 60.0, -120.0, 150.0, 15.0, 0.2, 0.03, 0.4, 0.85
    res = solve_scalar_cvar_closed(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
    rand_q = rng.uniform(q_lo, q_hi, size=5000)
    c_rand = np.maximum(0.0, -rand_q)
    dev_ex = np.maximum(0.0, np.abs(rand_q - q_da) - band)
    from bess_arbitrage.closed_form_cvar import _empirical_cvar_last_axis
    cm_all = (q_da - rand_q)[:, None] * p[None, :] + fee * c_rand[:, None] + pen * dev_ex[:, None]
    j_exact_rand = cm_all.mean(axis=1) + lam * _empirical_cvar_last_axis(cm_all, alpha)
    assert np.all(res.objective_yuan <= j_exact_rand + 1e-9)


def test_batch_independent_matches_scalar_and_lp():
    """独立场景矩阵批量闭式解与逐题单点闭式、LP 三方一致。"""
    from bess_arbitrage.closed_form_cvar import solve_batch_cvar_closed, solve_scalar_cvar_closed

    rng = np.random.default_rng(777)
    B, S = 25, 64
    P = rng.normal(0.4, 1.5, size=(B, S))
    P[3, 0] = -3.5
    P[5, 10] = 8.0
    q_da = rng.uniform(-200, 200, size=B)
    band = rng.uniform(0, 30, size=B)
    jb, qb = solve_batch_cvar_closed(P, q_da, -350.0, 350.0, band, 0.15, 0.02, 0.3, 0.95)
    for b in range(B):
        r = solve_scalar_cvar_closed(P[b], q_da[b], -350.0, 350.0, band[b], 0.15, 0.02, 0.3, 0.95)
        jl, ql = _solve_scalar_lp_ref(P[b], float(q_da[b]), -350.0, 350.0, float(band[b]), 0.15, 0.02, 0.3, 0.95)
        assert qb[b] == pytest.approx(r.q_opt, abs=1e-9)
        assert jb[b] == pytest.approx(r.objective_yuan, abs=1e-9)
        assert qb[b] == pytest.approx(ql, abs=1e-6)
        assert jb[b] == pytest.approx(jl, abs=1e-7)


def test_portfolio_shared_matches_scalar_and_lp():
    """共享价格场景组合版与逐题单点闭式、LP 三方一致。"""
    from bess_arbitrage.closed_form_cvar import (
        solve_portfolio_cvar_closed,
        solve_scalar_cvar_closed,
    )

    rng = np.random.default_rng(888)
    S, B = 128, 30
    p = rng.normal(0.5, 2.0, size=S)
    p[0] = -4.0
    p[-1] = 9.0
    q_da = rng.uniform(-400, 400, size=B)
    q_lo = rng.uniform(-450, -200, size=B)
    q_hi = rng.uniform(200, 450, size=B)
    jb, qb = solve_portfolio_cvar_closed(p, q_da, q_lo, q_hi, 25.0, 0.15, 0.01, 0.3, 0.95)
    for b in range(B):
        r = solve_scalar_cvar_closed(p, q_da[b], q_lo[b], q_hi[b], 25.0, 0.15, 0.01, 0.3, 0.95)
        jl, ql = _solve_scalar_lp_ref(p, float(q_da[b]), float(q_lo[b]), float(q_hi[b]), 25.0, 0.15, 0.01, 0.3, 0.95)
        assert qb[b] == pytest.approx(r.q_opt, abs=1e-9)
        assert qb[b] == pytest.approx(ql, abs=1e-6)
        assert jb[b] == pytest.approx(jl, abs=1e-7)


def test_deterministic_and_pure_no_side_effect():
    """同一输入两次调用结果严格一致，且不修改调用者传入的数组。"""
    from bess_arbitrage.closed_form_cvar import solve_portfolio_cvar_closed

    p = np.array([0.1, -0.5, 0.8, 2.0])
    q_da = np.array([100.0, -50.0, 0.0])
    p_copy, q_copy = p.copy(), q_da.copy()
    a1, b1 = solve_portfolio_cvar_closed(p, q_da, -100, 100, 10.0, 0.15)
    a2, b2 = solve_portfolio_cvar_closed(p, q_da, -100, 100, 10.0, 0.15)
    assert np.array_equal(a1, a2) and np.array_equal(b1, b2)
    assert np.array_equal(p, p_copy) and np.array_equal(q_da, q_copy)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"alpha": 0.0},
        {"alpha": 1.0},
        {"lam": -0.1},
        {"pen_rate": -0.05},
        {"fee": -0.01},
        {"band": -1.0},
        {"q_lo": 100.0, "q_hi": -100.0},
    ],
)
def test_invalid_inputs_raise_value_error(kwargs):
    """非法参数必须显式抛出 ValueError，不静默返回错误结果。"""
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    params = {
        "p_prices": [0.2, 0.5, 1.1],
        "q_da": 50.0,
        "q_lo": -50.0,
        "q_hi": 50.0,
        "band": 5.0,
        "pen_rate": 0.15,
        "fee": 0.0,
        "lam": 0.3,
        "alpha": 0.95,
    }
    params.update(kwargs)
    with pytest.raises(ValueError):
        solve_scalar_cvar_closed(**params)


def test_nan_prices_raise_value_error():
    from bess_arbitrage.closed_form_cvar import solve_scalar_cvar_closed

    with pytest.raises(ValueError):
        solve_scalar_cvar_closed([0.5, float("nan"), 0.8], 0.0, -10.0, 10.0, 1.0, 0.15)
