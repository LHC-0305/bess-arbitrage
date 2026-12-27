"""现金流财务指标：NPV、IRR、静态/动态投资回收期与盈利指数。

支持非等距现金流时间（例如触发循环寿命上限时，最后一年只运行了 0.6 年，则其折现时点为 t=9.6 年）。
所有现金流金额单位为“元”。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from scipy.optimize import brentq


def _as_arrays(
    cashflows: Sequence[float] | np.ndarray,
    times: Sequence[float] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    cfs = np.asarray(cashflows, dtype=float).ravel()
    if len(cfs) == 0:
        raise ValueError("现金流序列不能为空")
    if not np.all(np.isfinite(cfs)):
        raise ValueError("现金流序列包含 NaN 或无穷值")
    if times is None:
        ts = np.arange(len(cfs), dtype=float)
    else:
        ts = np.asarray(times, dtype=float).ravel()
        if len(ts) != len(cfs):
            raise ValueError("times 长度必须与 cashflows 一致")
        if np.any(np.diff(ts) < 0):
            raise ValueError("times 必须单调不减")
    return cfs, ts


def npv(
    rate: float,
    cashflows: Sequence[float] | np.ndarray,
    times: Sequence[float] | None = None,
) -> float:
    """净现值：``NPV(r) = Σ CF_i / (1+r)^t_i``。要求 ``rate > -1``。"""
    if rate <= -1:
        raise ValueError(f"折现率必须大于 -1，收到：{rate}")
    cfs, ts = _as_arrays(cashflows, times)
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        values = cfs * np.power(1.0 + rate, -ts)
    return float(np.sum(values))


def irr(cashflows: Sequence[float] | np.ndarray, times: Sequence[float] | None = None) -> float | None:
    """计算内部收益率 IRR（使 NPV=0 的年化折现率）。

    - 常规现金流（期初投资为负、后期净现金流非负）有唯一实数根，精确求解。
    - 非传统多次变号现金流按从低到高扫描第一个穿越零点并返回；无实数根或全同号时返回 ``None``。
    """
    cfs, ts = _as_arrays(cashflows, times)
    if not (np.any(cfs > 0) and np.any(cfs < 0)):
        return None

    # 常规现金流直接单调区间二分，快速且数值稳定
    is_conventional = cfs[0] < 0 and np.all(cfs[1:] >= 0)
    if is_conventional:
        low = -0.9999
        high = 1.0
        f_low = npv(low, cfs, ts)
        f_high = npv(high, cfs, ts)
        while f_low * f_high > 0 and high < 1e7:
            high *= 10.0
            f_high = npv(high, cfs, ts)
        if f_low * f_high > 0:
            return None
        return float(brentq(lambda r: npv(r, cfs, ts), low, high, maxiter=200, xtol=1e-12))

    # 非传统现金流：扫描符号变化区间
    grid = np.unique(
        np.concatenate(
            [
                np.linspace(-0.9999, -0.001, 120),
                np.linspace(0.0, 1.0, 120),
                np.geomspace(1.01, 1e4, 100),
            ]
        )
    )
    prev_r = float(grid[0])
    prev_f = npv(prev_r, cfs, ts)
    for r in grid[1:]:
        r_val = float(r)
        cur_f = npv(r_val, cfs, ts)
        if np.isfinite(prev_f) and np.isfinite(cur_f):
            if cur_f == 0.0:
                return r_val
            if prev_f * cur_f < 0:
                return float(brentq(lambda x: npv(x, cfs, ts), prev_r, r_val, maxiter=200))
        prev_r, prev_f = r_val, cur_f
    return None


def payback_period(
    cashflows: Sequence[float] | np.ndarray,
    times: Sequence[float] | None = None,
    discount_rate: float = 0.0,
) -> float | None:
    """投资回收期（年），采用区间内线性插值；测算期内未回收则返回 ``None``。

    对常规年末现金流（t = 0, 1, 2, ...），插值公式等价于：
    ``(回收年份序号 - 1) + 上年末未回收余额 / 当年净现金流``。
    假设年内现金流均匀发生。
    """
    if discount_rate <= -1:
        raise ValueError("折现率必须大于 -1")
    cfs, ts = _as_arrays(cashflows, times)
    flows = cfs if discount_rate == 0 else cfs * np.power(1.0 + discount_rate, -ts)
    cumulative = np.cumsum(flows)

    if cumulative[0] >= 0:
        return 0.0

    for i in range(1, len(cfs)):
        prev_cum = cumulative[i - 1]
        curr_cum = cumulative[i]
        if prev_cum < 0 <= curr_cum:
            denom = curr_cum - prev_cum
            if denom <= 0:
                continue
            frac = -prev_cum / denom
            return float(ts[i - 1] + frac * (ts[i] - ts[i - 1]))
    return None


def profitability_index(npv_value: float, capex_total: float) -> float | None:
    """盈利指数 PI = 未来净现金流现值 / 初始投资 = (NPV + CAPEX) / CAPEX。"""
    if capex_total <= 0:
        return None
    return float((npv_value + capex_total) / capex_total)
