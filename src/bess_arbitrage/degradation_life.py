"""电池 SOC 序列雨流计数（ASTM E1049-85）与基于放电深度（DOD）的循环寿命损耗评估。

为什么储能测算需要雨流计数？
--------------------------
传统测算直接用年放电量除以标称容量估算“等效循环次数（EFC）”，默认所有循环寿命损耗只与总吞吐量成正比；
而电芯老化实际受 **单次循环放电深度 DOD** 显著影响（高 DOD 深充深放与浅充浅放的单位吞吐老化速率不同），
且跨日残余充放电片段会使真实循环幅值分布与简单吞吐量折算存在差异。
国际公认的循环计数方法是 **ASTM E1049-85 雨流计数法（Rainflow Cycle Counting）**：从 SOC（%）时间序列中识别
交替的峰谷反转点，按三点判据提取每个迟滞循环的幅值（对应 DOD）与循环次数（整循环计 1、半循环计 0.5）。

寿命模型口径与诚实边界
----------------------
- **雨流计数本身**严格遵循 ASTM E1049-85，不含任何经验假设；
  本实现已对齐权威开源实现 ``iamlikeme/rainflow``（PyPI v3.3.0，https://github.com/iamlikeme/rainflow ）测试套件中的
  标准参考序列（含精确 range、mean、count 与起止索引）以及 ASTM E1049-85 基准算例，测试见 ``tests/test_degradation_life.py``。
- **DOD—循环寿命映射**采用可配置的幂律经验模型（电芯行业常用经验形式，非特定电芯厂实测数据）：

  ``N_life(DOD) = N_ref × (DOD / DOD_ref) ^ (−k)``

  其中 ``N_ref`` 默认取电池配置 ``cycle_life``（100% DOD 标称循环寿命），``DOD_ref = 1.0``，幂指数 ``k``（``dod_exponent``）默认 **1.0**。
  - 当 ``k = 1`` 时，``1 / N(DOD) = DOD / N_ref``，累积损伤精确退化为与总吞吐量成正比（纯吞吐量线性损耗），
    此时 ``Σ damage = Σ(count × DOD) / N_ref`` 可手算闭式核验；
  - 当 ``k > 1`` 时，浅充浅放相对深充深放的寿命优势被非线性放大（在固定 100% DOD 锚点 ``N(1)=N_ref`` 下，DOD 越小其寿命提升倍数 ``DOD^(−k)`` 越大，体现“浅充浅放延寿”效应）；
  - ``k`` 与 ``N_ref`` 均为**演示寿命模型参数**，工程应用中必须替换为电芯厂商规格书或实测 DOD-循环寿命曲线数据。
- **Miner 线性累积损伤**：``D = Σ_i (n_i / N(DOD_i))``（``n_i`` 为第 ``i`` 个提取循环的次数 0.5 或 1，``D = 1`` 代表耗尽该模型定义的循环寿命基准）。
  本模块不修改引擎原有逐年 SOH 衰减与现金流公式，而是提供独立的**物理寿命机理评估视角**供独立交叉诊断与技术评估。

数学守恒性质（单元测试严格断言）
------------------------------
对含 ``m`` 个严格交替反转点（``m ≥ 2``）的序列，ASTM 雨流计数满足精确闭合恒等式：
``Σ_i count_i == (m − 1) / 2``（即半循环总数严格守恒，不丢循环、不多计循环）。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .simulation import ProjectResult

CYCLE_COLUMNS = [
    "range",
    "amplitude",
    "mean",
    "count",
    "dod",
    "life_cycles_at_dod",
    "damage",
    "start_index",
    "end_index",
]


def extract_reversals(series: Sequence[float]) -> list[tuple[int, float]]:
    """从时间序列提取严格交替的局部峰谷反转点 ``(原始索引, 数值)``。

    - 连续相等值（平台段/零导数点）被忽略，保证重复采样点不改变循环计数结果；
    - 同向单调延伸段只保留最极端的峰值或谷值（如 ``[1, 2, 3]`` 的反转点为 ``(0, 1.0)`` 与 ``(2, 3.0)``）。

    Raises:
        ValueError: 序列中包含非有限数（NaN 或无穷值）。
    """
    rev: list[tuple[int, float]] = []
    for i, raw in enumerate(series):
        x = float(raw)
        if not math.isfinite(x):
            raise ValueError(f"SOC/载荷序列第 {i} 个元素非有限数：{raw!r}")
        if not rev:
            rev.append((i, x))
            continue
        if x == rev[-1][1]:
            continue
        if len(rev) >= 2:
            d_prev = rev[-1][1] - rev[-2][1]
            d_cur = x - rev[-1][1]
            if (d_prev > 0 and d_cur > 0) or (d_prev < 0 and d_cur < 0):
                rev[-1] = (i, x)
                continue
        rev.append((i, x))
    return rev


def cycle_life_at_dod(
    dod: float,
    *,
    ref_cycle_life: float = 6000.0,
    ref_dod: float = 1.0,
    dod_exponent: float = 1.0,
) -> float:
    """幂律循环寿命模型闭式函数 ``N(DOD) = N_ref × (DOD / DOD_ref) ^ (−k)``。

    Args:
        dod: 放电深度（须大于 0，通常 (0, 1]）。
        ref_cycle_life: 参考放电深度 ``DOD_ref`` 下的循环寿命次数（正数）。
        ref_dod: 参考放电深度（默认 1.0 即 100% DOD）。
        dod_exponent: 寿命幂指数 ``k``（默认 1.0；``k > 1`` 表示高 DOD 加速老化）。
    """
    if dod <= 0 or ref_cycle_life <= 0 or ref_dod <= 0 or dod_exponent <= 0:
        raise ValueError("dod、ref_cycle_life、ref_dod、dod_exponent 均必须为正数")
    return float(ref_cycle_life * ((float(dod) / ref_dod) ** (-float(dod_exponent))))


def rainflow_extract_cycles(
    series: Sequence[float],
    *,
    ref_cycle_life: float = 6000.0,
    dod_exponent: float = 1.0,
) -> pd.DataFrame:
    """执行标准 ASTM E1049-85 雨流计数，返回每个提取循环的幅值、均值、次数与寿命指标。

    输入为任意时序（对电池寿命分析传入 SOC 百分数 0–100 序列，内部自动压缩为严格交替反转点）。
    循环 ``range`` 为峰谷全幅差；若输入为 SOC（%），则放电深度 ``dod = range / 100``（限制在 (0, 1] 区间）。
    """
    rev = extract_reversals(series)
    if len(rev) < 2:
        return pd.DataFrame(columns=CYCLE_COLUMNS)
    if ref_cycle_life <= 0 or dod_exponent <= 0:
        raise ValueError("ref_cycle_life 与 dod_exponent 必须大于 0")

    st: list[tuple[int, float]] = []
    out: list[tuple[float, float, float, int, int]] = []  # (range, mean, count, start_idx, end_idx)
    z_idx, _ = rev[0]

    for item in rev:
        st.append(item)
        while len(st) >= 3:
            x_range = abs(st[-1][1] - st[-2][1])  # 最新一段 X
            y_range = abs(st[-2][1] - st[-3][1])  # 前一相邻段 Y
            if x_range < y_range - 1e-12:
                break
            mean_val = 0.5 * (st[-3][1] + st[-2][1])
            if st[-3][0] == z_idx:
                out.append((y_range, mean_val, 0.5, st[-3][0], st[-2][0]))
                st.pop(0)
                if st:
                    z_idx = st[0][0]
            else:
                out.append((y_range, mean_val, 1.0, st[-3][0], st[-2][0]))
                last_item = st[-1]
                st = st[:-3] + [last_item]  # 删除 Y 段两端点 st[-3]、st[-2]，保留更早栈元素与最新点 st[-1]

    # 序列结束时，栈内残余发散段均计为 0.5 循环
    for i in range(len(st) - 1):
        a_idx, a_val = st[i]
        b_idx, b_val = st[i + 1]
        out.append((abs(b_val - a_val), 0.5 * (a_val + b_val), 0.5, a_idx, b_idx))

    rows: list[dict[str, float | int]] = []
    for rng, mean_val, count, i_s, i_e in out:
        dod = min(1.0, max(0.0, rng / 100.0))
        n_life = cycle_life_at_dod(max(dod, 1e-12), ref_cycle_life=ref_cycle_life, dod_exponent=dod_exponent)
        rows.append(
            {
                "range": float(rng),
                "amplitude": float(rng / 2.0),
                "mean": float(mean_val),
                "count": float(count),
                "dod": float(dod),
                "life_cycles_at_dod": float(n_life),
                "damage": float(count / n_life),
                "start_index": int(i_s),
                "end_index": int(i_e),
            }
        )
    return pd.DataFrame(rows, columns=CYCLE_COLUMNS)


@dataclass
class LifeAnalysisResult:
    """单条 SOC 序列的雨流与寿命损耗分析结果。"""

    series_label: str
    nominal_capacity_kwh: float
    ref_cycle_life: float
    dod_exponent: float
    cycles_df: pd.DataFrame
    dod_bins_df: pd.DataFrame
    metrics: dict[str, float | None]


def analyze_soc_life(
    soc_pct_series: Sequence[float],
    nominal_capacity_kwh: float,
    *,
    ref_cycle_life: float = 6000.0,
    dod_exponent: float = 1.0,
    series_label: str = "储能策略",
    engine_equivalent_cycles: float | None = None,
) -> LifeAnalysisResult:
    """对首年（或指定年）SOC 百分数序列做雨流计数、DOD 分布直方图分箱与 Miner 寿命损伤汇总。

    Args:
        soc_pct_series: SOC 百分数序列（0–100）。
        nominal_capacity_kwh: 标称额定容量（kWh），用于把 DOD 折算为电量吞吐。
        ref_cycle_life: 100% DOD 下参考循环寿命（默认建议取 ``config.battery.cycle_life``）。
        dod_exponent: DOD 寿命幂指数 ``k``（默认 1.0 纯吞吐量口径，可手算核验）。
        series_label: 序列名称标签（如 ``"LP 策略"``、``"规则策略"``）。
        engine_equivalent_cycles: 可选，引擎自身按年放电吞吐量折算的等效循环次数，用于对比两者口径差异。

    Returns:
        ``LifeAnalysisResult``，含循环明细表、10 档 DOD 分布表与指标字典。
    """
    cycles = rainflow_extract_cycles(soc_pct_series, ref_cycle_life=ref_cycle_life, dod_exponent=dod_exponent)
    n_rev = len(extract_reversals(soc_pct_series))
    cap = float(nominal_capacity_kwh)

    total_cycles = float(cycles["count"].sum()) if len(cycles) else 0.0
    dod_eq_cycles = float((cycles["count"] * cycles["dod"]).sum()) if len(cycles) else 0.0
    total_damage = float(cycles["damage"].sum()) if len(cycles) else 0.0
    weighted_dod = float((cycles["count"] * cycles["dod"]).sum() / total_cycles) if total_cycles > 0 else 0.0

    bins = np.linspace(0.0, 1.0, 11)
    labels = [f"{int(round(i * 10))}–{int(round((i + 1) * 10))}%" for i in range(10)]
    if len(cycles):
        cat = pd.cut(cycles["dod"], bins=bins, labels=labels, include_lowest=True, right=True)
        grouped = cycles.groupby(cat, observed=False).agg(
            full_cycle_equivalents=("count", "sum"),
            damage_contribution=("damage", "sum"),
        )
        grouped.index = labels
        grouped = grouped.reset_index().rename(
            columns={
                "index": "DOD区间",
                "full_cycle_equivalents": "全循环当量次数",
                "damage_contribution": "寿命损伤贡献",
            }
        )
    else:
        grouped = pd.DataFrame(
            {"DOD区间": labels, "全循环当量次数": [0.0] * 10, "寿命损伤贡献": [0.0] * 10}
        )
    grouped["DOD区间"] = labels

    efc_rel_diff_pct: float | None = None
    if engine_equivalent_cycles is not None and engine_equivalent_cycles > 1e-12:
        efc_rel_diff_pct = (dod_eq_cycles - engine_equivalent_cycles) / engine_equivalent_cycles * 100.0

    throughput_mwh = dod_eq_cycles * cap / 1000.0
    expected_closure = float((n_rev - 1) / 2.0) if n_rev >= 2 else 0.0
    metrics: dict[str, float | None] = {
        "reversal_count": float(n_rev),
        "rainflow_total_cycles": total_cycles,
        "expected_closure_cycles": expected_closure,
        "closure_residual": float(total_cycles - expected_closure),
        "rainflow_dod_equivalent_cycles": dod_eq_cycles,
        "dod_weighted_avg": weighted_dod,
        "miner_life_damage": total_damage,
        "estimated_cycle_life_years": (1.0 / total_damage) if total_damage > 1e-12 else None,
        "throughput_equivalent_mwh": throughput_mwh,
        "life_damage_per_mwh_throughput": (total_damage / throughput_mwh) if throughput_mwh > 1e-12 else 0.0,
        "engine_equivalent_cycles": float(engine_equivalent_cycles) if engine_equivalent_cycles is not None else None,
        "rainflow_vs_engine_efc_diff_pct": efc_rel_diff_pct,
    }
    return LifeAnalysisResult(
        series_label=series_label,
        nominal_capacity_kwh=cap,
        ref_cycle_life=float(ref_cycle_life),
        dod_exponent=float(dod_exponent),
        cycles_df=cycles,
        dod_bins_df=grouped,
        metrics=metrics,
    )


def analyze_project_year_life(
    result: ProjectResult,
    *,
    year: int = 1,
    dod_exponent: float = 1.0,
    series_label: str | None = None,
) -> LifeAnalysisResult:
    """从 ``ProjectResult`` 提取指定运行年的逐时 ``soc_pct`` 序列并执行雨流寿命分析。"""
    df = result.hourly(year)
    if df.empty:
        raise ValueError(f"结果中无第 {year} 年逐时曲线，请使用 keep_hourly=True 运行仿真")
    cfg = result.config
    efc = float(result.yearly.iloc[year - 1]["equivalent_cycles"]) if year - 1 < len(result.yearly) else None
    label = series_label or ("LP 策略" if cfg.dispatch.strategy == "lp" else "规则策略")
    return analyze_soc_life(
        df["soc_pct"].to_numpy(dtype=float),
        cfg.battery.nominal_capacity_kwh,
        ref_cycle_life=float(cfg.battery.cycle_life),
        dod_exponent=dod_exponent,
        series_label=label,
        engine_equivalent_cycles=efc,
    )
