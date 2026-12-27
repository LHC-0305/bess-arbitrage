"""财务指标公式单元测试（纯数学已知解对照）。"""

import numpy as np
import pytest

from bess_arbitrage.finance import irr, npv, payback_period, profitability_index


def test_npv_simple_known_value():
    # -100 + 110/1.1 = 0
    assert npv(0.10, [-100, 110]) == pytest.approx(0.0, abs=1e-12)
    # r=0 时 NPV 等于现金流之和
    assert npv(0.0, [-100, 40, 40, 40]) == pytest.approx(20.0)


def test_irr_one_period_exact():
    assert irr([-100, 110]) == pytest.approx(0.10, rel=1e-12)


def test_irr_two_period_quadratic_root():
    # -100 + 60/(1+r) + 60/(1+r)^2 = 0
    # 令 x = 1/(1+r)：6x^2 + 6x - 10 = 0 => x = (-6 + sqrt(276)) / 12
    x = (-6.0 + np.sqrt(276.0)) / 12.0
    expected_r = 1.0 / x - 1.0
    r = irr([-100, 60, 60])
    assert r is not None
    assert r == pytest.approx(expected_r, rel=1e-10)
    assert npv(r, [-100, 60, 60]) == pytest.approx(0.0, abs=1e-9)


def test_irr_negative_root_and_no_real_root():
    # [-100, 40, 40] 折现率在负区间存在实根：40/(1+r) + 40/(1+r)^2 = 100 -> r ≈ -13.6675%
    # 含义：虽然未折现累计现金流 -20 元未回本，但当要求收益率低至 -13.67% 时现值恰好打平
    r_neg = irr([-100, 40, 40])
    assert r_neg is not None and -1.0 < r_neg < 0.0
    assert npv(r_neg, [-100, 40, 40]) == pytest.approx(0.0, abs=1e-9)
    assert payback_period([-100, 40, 40]) is None  # 静态回收期仍未回收，两者口径不冲突

    # 真正无实数根的非传统现金流：[-100, 100, -30]，判别式 100^2 - 4*100*30 = -2000 < 0
    assert irr([-100, 100, -30]) is None


def test_irr_multiple_roots_returns_lowest_scanned():
    # 经典教科书多重 IRR 算例：[-100, 230, -132]，在 r=10% 和 r=20% 处 NPV 均为 0
    assert npv(0.10, [-100, 230, -132]) == pytest.approx(0.0, abs=1e-12)
    assert npv(0.20, [-100, 230, -132]) == pytest.approx(0.0, abs=1e-12)
    r_found = irr([-100, 230, -132])
    assert r_found is not None
    assert r_found == pytest.approx(0.10, rel=1e-6)


def test_irr_fractional_times():
    # 单期但发生在 t=2 时点：100*(1+r)^2 = 121 => r = 10%
    r = irr([-100, 121], times=[0.0, 2.0])
    assert r == pytest.approx(0.10, rel=1e-10)


def test_payback_linear_interpolation():
    # 第 2 年末累计 -20，第 3 年净现金流 +40 -> 2 + 20/40 = 2.5 年
    assert payback_period([-100, 40, 40, 40]) == pytest.approx(2.5)
    assert payback_period([-100, 120]) == pytest.approx(100 / 120)


def test_payback_never_recovered_and_immediate():
    assert payback_period([-100, 10, 10]) is None
    assert payback_period([50, 60]) == 0.0


def test_discounted_payback_zero_rate_equals_static():
    cfs = [-1000, 300, 300, 400, 500]
    assert payback_period(cfs, discount_rate=0.0) == pytest.approx(
        payback_period([-1000, 300, 300, 400, 500], discount_rate=0.0)
    )
    dpb = payback_period(cfs, discount_rate=0.08)
    spb = payback_period(cfs, discount_rate=0.0)
    assert dpb is not None and spb is not None
    assert dpb > spb  # 折现后回收更慢


def test_payback_non_uniform_times():
    # t=0: -100, t=0.5: +60, t=1.0: +60 -> 累计在 0.5 时为 -40，区间 [0.5, 1.0] 内插值
    # frac = 40 / (20 - (-40))?? 注意 i=1 时 cumulative=[-100, -40] 未回正；i=2 时 cum=20
    # ts[1]=0.5, ts[2]=1.0, frac = 40/60 -> 0.5 + (2/3)*0.5 = 0.833333...
    pb = payback_period([-100, 60, 60], times=[0.0, 0.5, 1.0])
    assert pb == pytest.approx(0.5 + 40.0 / 60.0 * 0.5)


def test_npv_invalid_inputs_raise():
    with pytest.raises(ValueError):
        npv(-1.0, [-100, 110])
    with pytest.raises(ValueError):
        npv(0.1, [-100, 110], times=[0.0, 1.0, 2.0])
    with pytest.raises(ValueError):
        npv(0.1, [-100, 110, 110], times=[0.0, 2.0, 1.0])


def test_profitability_index():
    assert profitability_index(50.0, 100.0) == pytest.approx(1.5)
    assert profitability_index(50.0, 0.0) is None
