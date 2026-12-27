"""ASTM E1049-85 雨流计数与循环寿命模型（degradation_life.py）单元测试。

权威标准向量来源：
- ``iamlikeme/rainflow`` v3.3.0 官方源码 ``tests/test_rainflow.py``
  （https://github.com/iamlikeme/rainflow/blob/master/tests/test_rainflow.py ）中的
  ``TEST_CASE_1``、``TEST_CASE_2``（含精确 range、mean、count 与起止索引 5 元组）；
- 以及边界小序列、重复采样不变性、随机游走半循环守恒定理 ``Σ count = (m - 1) / 2`` 属性测试。
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache

import numpy as np
import pytest

from bess_arbitrage.degradation_life import (
    analyze_project_year_life,
    analyze_soc_life,
    cycle_life_at_dod,
    extract_reversals,
    rainflow_extract_cycles,
)
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


@lru_cache(maxsize=4)
def _spot_results():
    cfg = get_preset("spot_negative_price").to_config()
    return (
        simulate_project(cfg.clone_with(dispatch={"strategy": "lp"}), keep_hourly=True),
        simulate_project(cfg.clone_with(dispatch={"strategy": "rule"}), keep_hourly=True),
    )


# ------------------------- ASTM 权威标准向量 -------------------------

TEST_CASE_1 = [-2, 1, -3, 5, -1, 3, -4, 4, -2]
EXPECTED_TC1_5TUPLE = [
    (3.0, -0.5, 0.5, 0, 1),
    (4.0, -1.0, 0.5, 1, 2),
    (4.0, 1.0, 1.0, 4, 5),
    (8.0, 1.0, 0.5, 2, 3),
    (9.0, 0.5, 0.5, 3, 6),
    (8.0, 0.0, 0.5, 6, 7),
    (6.0, 1.0, 0.5, 7, 8),
]

TEST_CASE_2 = [
    -1.5, 1.0, -3.0, 10.0, -1.0, 3.0, -8.0, 4.0, -2.0, 6.0,
    -1.0, -4.0, -8.0, 2.0, 1.0, -5.0, 0.0, 2.5, -4.0, 1.0,
    0.0, 2.0, -0.5,
]
EXPECTED_TC2_5TUPLE = [
    (2.5, -0.25, 0.5, 0, 1),
    (4.0, -1.0, 0.5, 1, 2),
    (4.0, 1.0, 1.0, 4, 5),
    (13.0, 3.5, 0.5, 2, 3),
    (6.0, 1.0, 1.0, 7, 8),
    (14.0, -1.0, 1.0, 6, 9),
    (7.0, -1.5, 1.0, 13, 15),
    (1.0, 0.5, 1.0, 19, 20),
    (18.0, 1.0, 0.5, 3, 12),
    (10.5, -2.75, 0.5, 12, 17),
    (6.5, -0.75, 0.5, 17, 18),
    (6.0, -1.0, 0.5, 18, 21),
    (2.5, 0.75, 0.5, 21, 22),
]
EXPECTED_TC2_AGG = [
    (1.0, 1.0), (2.5, 1.0), (4.0, 1.5), (6.0, 1.5), (6.5, 0.5),
    (7.0, 1.0), (10.5, 0.5), (13.0, 0.5), (14.0, 1.0), (18.0, 0.5),
]


def _as_tuples(df, digits: int = 6):
    return Counter(
        (
            round(float(r.range), digits),
            round(float(r.mean), digits),
            float(r.count),
            int(r.start_index),
            int(r.end_index),
        )
        for r in df.itertuples()
    )


def test_rainflow_astm_test_case_1_exact_match() -> None:
    df = rainflow_extract_cycles(TEST_CASE_1)
    assert _as_tuples(df) == Counter(EXPECTED_TC1_5TUPLE)
    assert df["count"].sum() == pytest.approx(sum(x[2] for x in EXPECTED_TC1_5TUPLE))


def test_rainflow_astm_test_case_2_exact_match_and_aggregate() -> None:
    df = rainflow_extract_cycles(TEST_CASE_2)
    assert _as_tuples(df) == Counter(EXPECTED_TC2_5TUPLE)
    agg: dict[float, float] = {}
    for r in df.itertuples():
        k = round(float(r.range), 6)
        agg[k] = agg.get(k, 0.0) + float(r.count)
    got_agg = [(k, round(v, 6)) for k, v in sorted(agg.items())]
    assert got_agg == EXPECTED_TC2_AGG


@pytest.mark.parametrize(
    ("seq", "expected"),
    [
        ([], []),
        ([1.0], []),
        ([0, 5], [(5.0, 2.5, 0.5, 0, 1)]),
        ([1, 2, 3], [(2.0, 2.0, 0.5, 0, 2)]),
        ([0, 5, 0], [(5.0, 2.5, 0.5, 0, 1), (5.0, 2.5, 0.5, 1, 2)]),
        ([1, 3, 1, 4, 1], None),
    ],
)
def test_rainflow_small_and_monotonic_sequences(seq, expected) -> None:
    df = rainflow_extract_cycles(seq)
    if expected is not None:
        got = [
            (round(float(r.range), 9), round(float(r.mean), 9), float(r.count), int(r.start_index), int(r.end_index))
            for r in df.itertuples()
        ]
        assert sorted(got) == sorted(expected)
    else:
        assert float(df["count"].sum()) == pytest.approx((len(extract_reversals(seq)) - 1) / 2.0)


def test_duplicate_and_repeated_samples_invariance() -> None:
    base = [-2.0, 1.0, -3.0, 5.0, -1.0, 3.0, -4.0, 4.0, -2.0]
    doubled = [x for x in base for _ in (0, 1)]  # 每个采样点重复一次 [x, x]
    d1 = rainflow_extract_cycles(base)
    d2 = rainflow_extract_cycles(doubled)
    agg1 = Counter((round(float(r.range), 9), float(r.count)) for r in d1.itertuples())
    agg2 = Counter((round(float(r.range), 9), float(r.count)) for r in d2.itertuples())
    assert agg1 == agg2
    assert float(d1["count"].sum()) == pytest.approx(4.0)  # 9 个严格交替反转点 -> (9-1)/2 = 4.0 个循环当量


def test_random_walks_closure_and_mean_invariants() -> None:
    rng = np.random.default_rng(20261225)
    for trial in range(60):
        n = int(rng.integers(2, 400))
        if trial % 3 == 0:
            series = np.round(rng.normal(50, 20, size=n), 0)  # 含大量重复平台值
        else:
            series = np.cumsum(rng.normal(0, 1, size=n)) + 50.0
        df = rainflow_extract_cycles(series)
        rev = extract_reversals(series)
        m = len(rev)
        expected_total = (m - 1) / 2.0 if m >= 2 else 0.0
        assert float(df["count"].sum()) == pytest.approx(expected_total, abs=1e-12)
        if len(df):
            assert set(df["count"].unique()).issubset({0.5, 1.0})
            assert np.all(df["range"].to_numpy() > 0)
            assert np.allclose(df["amplitude"], df["range"] / 2.0, rtol=0, atol=1e-12)
            arr = np.asarray(series, dtype=float)
            mids = 0.5 * (arr[df["start_index"].to_numpy()] + arr[df["end_index"].to_numpy()])
            assert np.allclose(df["mean"].to_numpy(), mids, rtol=0, atol=1e-12)


def test_rainflow_rejects_non_finite() -> None:
    with pytest.raises(ValueError):
        extract_reversals([0.0, float("nan"), 1.0])
    with pytest.raises(ValueError):
        extract_reversals([0.0, float("inf")])


# ------------------------- 寿命映射与 Miner 损伤 -------------------------


def test_cycle_life_power_law_closed_form() -> None:
    assert cycle_life_at_dod(1.0, ref_cycle_life=6000, dod_exponent=1.0) == 6000.0
    assert cycle_life_at_dod(0.5, ref_cycle_life=6000, dod_exponent=1.0) == 12000.0
    assert cycle_life_at_dod(0.5, ref_cycle_life=6000, dod_exponent=2.0) == 24000.0
    assert cycle_life_at_dod(0.25, ref_cycle_life=5000, ref_dod=0.5, dod_exponent=2.0) == pytest.approx(20000.0)
    with pytest.raises(ValueError):
        cycle_life_at_dod(0.0)
    with pytest.raises(ValueError):
        cycle_life_at_dod(-0.1)


def test_miner_damage_linear_throughput_identity_when_k_equals_1() -> None:
    soc = [10, 90, 50, 90, 10, 30, 100, 20, 20, 80, 40]
    la = analyze_soc_life(soc, 2000.0, ref_cycle_life=5000.0, dod_exponent=1.0)
    m = la.metrics
    assert abs(m["closure_residual"]) < 1e-12
    # k=1 时 miner_life_damage 严格等于 Σ(count*DOD)/N_ref（纯吞吐量守恒）
    expected_damage = m["rainflow_dod_equivalent_cycles"] / 5000.0
    assert m["miner_life_damage"] == pytest.approx(expected_damage, rel=1e-12)
    # 10 档 DOD 分箱守恒：循环当量之和与损伤之和必须与总计完全一致
    assert la.dod_bins_df["全循环当量次数"].sum() == pytest.approx(m["rainflow_total_cycles"], abs=1e-12)
    assert la.dod_bins_df["寿命损伤贡献"].sum() == pytest.approx(m["miner_life_damage"], abs=1e-12)
    assert len(la.dod_bins_df) == 10
    assert m["estimated_cycle_life_years"] == pytest.approx(1.0 / expected_damage, rel=1e-12)


def test_higher_dod_exponent_extends_shallow_cycle_life() -> None:
    soc = [10, 60, 10, 60, 10, 90, 10, 50]
    d1 = analyze_soc_life(soc, 1000.0, ref_cycle_life=6000.0, dod_exponent=1.0).metrics["miner_life_damage"]
    d2 = analyze_soc_life(soc, 1000.0, ref_cycle_life=6000.0, dod_exponent=2.0).metrics["miner_life_damage"]
    # N(DOD) = N_ref * DOD^(−k)：固定 DOD=1 锚点时，k 越大 DOD<1 的循环寿命 N(DOD) 越长，单次浅充浅放造成损伤越小
    assert d2 < d1


def test_analyze_project_year_life_lp_and_rule() -> None:
    res_lp, res_ru = _spot_results()
    la_lp = analyze_project_year_life(res_lp, year=1, dod_exponent=1.0)
    la_ru = analyze_project_year_life(res_ru, year=1, dod_exponent=1.0)
    assert la_lp.metrics["closure_residual"] == pytest.approx(0.0, abs=1e-12)
    assert la_ru.metrics["closure_residual"] == pytest.approx(0.0, abs=1e-12)
    # 雨流等效循环与引擎 EFC 高度接近（差异仅来自跨日边界残余半循环，< 2%）
    assert abs(la_lp.metrics["rainflow_vs_engine_efc_diff_pct"]) < 2.0
    assert abs(la_ru.metrics["rainflow_vs_engine_efc_diff_pct"]) < 2.0
    assert la_lp.metrics["rainflow_total_cycles"] > la_ru.metrics["rainflow_total_cycles"]
