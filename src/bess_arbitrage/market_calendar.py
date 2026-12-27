"""月度浮动基数序列 B_m/C_m、显式节假日深谷日历与计划停产负荷覆盖模块（v0.4.0 新增）。

官方分时电价文件通常给出浮动比例 ``k`` 与浮动方式 ``P = B·k + C``，但“参与浮动平段基数 B（代理购电价格等）”
在实务中**逐月公告、逐月变化**，且部分省份（江苏、浙江）专门规定了**特定法定节假日窗口的深谷电价**。
v0.3.0 的静态政策模板只支持全月统一的常数 B、C，且按政策原文披露未展开节假日深谷（江苏静态深谷 0h、浙江静态深谷 0h）。
本模块把这两块拼图补齐，且**只在用户显式给定日期时生效**，绝不编造默认放假日期或默认每月电价：

1. 月度浮动基数序列 ``B_m, C_m``（m = 1…12）
------------------------------------------
对官方政策 ``policy_key``，以 ``floating_base=1, fixed_component=0`` 调用 ``build_policy_rules`` 得到 ``price`` 字段恰为
比例系数 ``k`` 的规则集，再经原生 ``build_price_series`` 展开为完整代表年（``calendar_year``，默认 2025）带
工作日/周末（``days``）与半点步长区分的 ``(timestamp, period_type, k_t)`` 网格。随后逐点按所属月份 ``m`` 计算：

``price_t = round(B_{month(t)} × k_t + C_{month(t)}, 6)``

采用与 ``build_policy_rules`` 完全相同的 Python 标量 ``round(..., 6)`` 舍入。因此当 12 个月 ``B_m ≡ B, C_m ≡ C``
为常数且无覆盖时，本模块生成的电价曲线与原生 ``build_price_series(policy_to_config 的 rules)`` **逐元素精确相等**
（最大误差为 0），保证可复算锚定。

2. 显式节假日深谷窗口覆盖（最小干预原则）
----------------------------------------
严格依据 ``policy_tariffs.OFFICIAL_POLICIES`` 中政策原文披露（``simplifications_note`` 与 ``reference_checks``）：

- 江苏（``js_2024_574``，苏发改价格发〔2024〕574号）：春节、“五一”、国庆节 ``11:00–15:00`` 执行深谷
  （深谷系数 ``0.3348``，与 ``reference_checks['holiday_deep_valley_ratio']`` 一致）。只把给定假期日期的这 4 小时
  覆盖为深谷，其余小时保持官方常规时段不变，不臆测节假日其他时段是否浮动。
- 浙江（``zj_2026_112``，浙发改价格〔2026〕112号）：原文规定**春节、劳动节和国庆节假期前三天**
  ``9:00–15:00`` 深谷（系数 ``0.2``）。本模块对每组显式传入的放假日期按升序排序后，**仅对前三天日期**应用
  ``9:00–15:00`` 深谷覆盖，第 4 天及以后日期明确列入 ``skipped_dates_df`` 审计表说明“超出假期前三天范围，不适用”。
- 山东（``sd_2026_68``）与广东（``gd_2021_331``）政策库中无节假日深谷条款（山东深谷已在常规月度时段表展开），
  调用官方节假日覆盖助手时抛清晰 ``ValueError``，防止误配置。

覆盖引擎 ``apply_price_window_overrides`` 支持任意用户自定义 ``PriceWindowOverride``（固定价 ``price`` 或浮动比例
``ratio`` 二选一），强制校验：日期属于代表年、窗口边界与 ``interval_minutes`` 网格整除对齐、**不同覆盖之间不允许
重叠占用同一时刻**（发现重叠抛错并列示例，绝不让优先级黑箱吞掉配置错误）。覆盖后同步更新 ``price`` 与 ``period_type``
列，使 LP 按新电价优化、规则策略按新的时段标签触发。

3. 计划停产/检修负荷日历覆盖
--------------------------
对给定具体停产日期列表 ``shutdown_dates`` 与保安负荷比例 ``shutdown_load_factor ∈ [0, 1]``（如春节停产保留 15%
负荷），将负荷曲线中这些日期的功率乘以该系数，储能 LP 在防逆流与需量约束下会对“白天负荷骤降”做出真实物理响应
（午间充电受低负荷防逆流限制），而非简单把最终收益乘以折扣。

4. 原生仿真执行与可追溯复现
--------------------------
通过内部 ``_run_single_year`` 与 ``PhysicalRun`` / ``run_project_from_physical`` 驱动原生引擎完成多年 SOH 衰减、
可选循环寿命截断与财务现金流计算（当输入曲线与原规则展开一致且无负荷覆盖时，与 ``simulate_project`` 全指标
1e-10 精度一致）。由于覆盖参数不在 ``TariffRule`` 中，结果对象额外携带完整输入快照 ``snapshot`` 与 SHA-256
指纹 ``input_fingerprint``，并在 ``result.warnings`` 追加说明；调用 ``replay_market_calendar_simulation`` 可凭快照
100% 重放同一结果。所有日期均作用于配置 ``dispatch.calendar_year`` 代表年模板并在各运行年重复应用（与原生代表年机制一致）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from io import StringIO

import numpy as np
import pandas as pd

from bess_arbitrage.dispatch import build_load_series
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.policy_tariffs import build_policy_rules, get_official_policy
from bess_arbitrage.simulation import (
    PhysicalRun,
    ProjectResult,
    YearOperations,
    _run_single_year,
    run_project_from_physical,
)
from bess_arbitrage.tariff import build_price_series, parse_hhmm, scale_price_spread

MONTHLY_BASE_COLUMNS = ("月份", "参与浮动基数B(元/kWh)", "不参与浮动固定分量C(元/kWh)", "数据来源说明")

_GROUP_ALIASES = {
    "春节": "春节",
    "除夕": "春节",
    "劳动节": "五一",
    "五一": "五一",
    "五一劳动节": "五一",
    "五一假期": "五一",
    "国庆": "国庆",
    "国庆节": "国庆",
    "国庆假期": "国庆",
}


@dataclass(frozen=True)
class PriceWindowOverride:
    """单组显式日期 + 指定时间窗口的电价覆盖规则。

    Attributes:
        label: 覆盖批次名称（用于审计表追溯）。
        dates: 显式公历日期元组，格式 ``YYYY-MM-DD``，不可为空、不可重复。
        start: 开始时间 ``HH:MM``（须与网格步长整除对齐）。
        end: 结束时间 ``HH:MM``（半开区间 ``[start, end)``，须 ``start < end``，不跨午夜）。
        period_type: 覆盖后的时段标签（如 ``深谷``），同步写入 ``period_type`` 列供规则策略识别。
        ratio: 浮动比例系数（与 ``price`` 二选一）；给定后按每个覆盖日期所属月份的 ``B_m, C_m`` 计算价格。
        price: 固定覆盖电价（元/kWh，与 ``ratio`` 二选一）。
    """

    label: str
    dates: tuple[str, ...]
    start: str
    end: str
    period_type: str = "深谷"
    ratio: float | None = None
    price: float | None = None

    def __post_init__(self) -> None:
        if not self.label or not isinstance(self.label, str):
            raise ValueError("PriceWindowOverride.label 必须为非空字符串")
        ds = tuple(str(d) for d in self.dates)
        if not ds:
            raise ValueError(f"覆盖规则[{self.label}]的日期列表不能为空")
        if len(set(ds)) != len(ds):
            raise ValueError(f"覆盖规则[{self.label}]的日期列表存在重复日期：{ds}")
        for d in ds:
            try:
                ts = pd.Timestamp(d)
            except Exception as exc:
                raise ValueError(f"覆盖规则[{self.label}]含非法日期 {d!r}") from exc
            if ts.strftime("%Y-%m-%d") != d:
                raise ValueError(f"覆盖日期须为标准 YYYY-MM-DD 格式，收到：{d!r}")
        object.__setattr__(self, "dates", ds)
        s_min = parse_hhmm(self.start)
        e_min = parse_hhmm(self.end, is_end=True)
        if not (0 <= s_min < e_min <= 1440):
            raise ValueError(f"覆盖规则[{self.label}]时间窗口须满足 0 <= start < end <= 24:00（暂不支持跨午夜），收到 {self.start}–{self.end}")
        if (self.ratio is None) == (self.price is None):
            raise ValueError(f"覆盖规则[{self.label}]的 ratio 与 price 必须且只能提供一个")
        if self.ratio is not None and (not np.isfinite(float(self.ratio)) or float(self.ratio) < 0):
            raise ValueError(f"覆盖规则[{self.label}]的 ratio 必须为非负有限数")
        if self.price is not None and not np.isfinite(float(self.price)):
            raise ValueError(f"覆盖规则[{self.label}]的 price 必须为有限数")


@dataclass
class HolidayDeepValleyPlan:
    """官方节假日深谷覆盖规划（含将生效的覆盖规则与明确排除日期的审计表）。"""

    policy_key: str
    overrides: tuple[PriceWindowOverride, ...]
    applied_dates_df: pd.DataFrame
    skipped_dates_df: pd.DataFrame


@dataclass
class MarketCalendarSimulationResult:
    """月度基数 + 日历覆盖仿真结果与可复现快照。"""

    result: ProjectResult
    base_price_series: pd.DataFrame
    final_price_series: pd.DataFrame
    override_audit_df: pd.DataFrame
    skipped_holiday_dates_df: pd.DataFrame
    snapshot: dict[str, object]
    input_fingerprint: str
    summary: dict[str, float | int | str]


def _validate_12_months(values: Sequence[float], name: str, lo: float, hi: float) -> list[float]:
    vals = [float(v) for v in values]
    if len(vals) != 12:
        raise ValueError(f"{name} 必须恰好包含 12 个月数值（1–12 月），收到长度 {len(vals)}")
    for i, v in enumerate(vals, start=1):
        if not np.isfinite(v) or not (lo <= v <= hi):
            raise ValueError(f"{name} 第 {i} 月数值须在 [{lo}, {hi}] 内，收到 {v!r}")
    return vals


def monthly_base_price_csv_template() -> bytes:
    """生成 12 个月浮动基数 B_m 与固定分量 C_m 的 CSV 导入模板（UTF-8 BOM，含演示数据标注）。"""
    rows = []
    for m in range(1, 13):
        # 演示波动形态：夏季/冬季基数略高，仅作导入格式演示，非真实公告电价
        demo_b = round(0.60 + 0.04 * np.cos((m - 7) / 12.0 * 2.0 * np.pi), 4)
        rows.append(
            {
                "月份": m,
                "参与浮动基数B(元/kWh)": demo_b,
                "不参与浮动固定分量C(元/kWh)": 0.10,
                "数据来源说明": "演示数据（季节波动形态演示），工程测算请替换为当地供电公司当月代理购电公告值",
            }
        )
    df = pd.DataFrame(rows, columns=list(MONTHLY_BASE_COLUMNS))
    return df.to_csv(index=False).encode("utf-8-sig")


def parse_monthly_base_price_table(data: bytes | str | pd.DataFrame) -> pd.DataFrame:
    """解析 12 个月 B/C 数据表（支持 CSV 字节、CSV 文本或 DataFrame），校验完整性并返回标准中文列序表。

    支持列名：``月份``/``month``；``参与浮动基数B(元/kWh)``/``B``/``b``；``不参与浮动固定分量C(元/kWh)``/``C``/``c``。
    """
    if isinstance(data, pd.DataFrame):
        raw = data.copy()
    else:
        text = data.decode("utf-8-sig") if isinstance(data, bytes) else str(data).lstrip("﻿")
        raw = pd.read_csv(StringIO(text))

    col_lookup = {str(c).strip().lower(): c for c in raw.columns}

    def _find(cands: tuple[str, ...]) -> object:
        for c in cands:
            if c.lower() in col_lookup:
                return col_lookup[c.lower()]
        raise ValueError(f"月度基数表缺少必需列（可接受列名：{cands}），现有列：{list(raw.columns)}")

    cm = _find(("月份", "month", "月"))
    cb = _find(("参与浮动基数B(元/kWh)", "B", "b", "floating_base", "base_b"))
    cc = _find(("不参与浮动固定分量C(元/kWh)", "C", "c", "fixed_component", "fixed_c"))
    cs = None
    for cand in ("数据来源说明", "备注", "source_note", "note"):
        if cand.lower() in col_lookup:
            cs = col_lookup[cand.lower()]
            break

    out = pd.DataFrame()
    try:
        months_float = pd.to_numeric(raw[cm], errors="raise").to_numpy(dtype=float)
    except Exception as exc:
        raise ValueError("月份列必须为 1–12 的整数") from exc
    if any(not np.isfinite(v) or abs(v - round(v)) > 1e-9 for v in months_float):
        raise ValueError("月份列必须为 1–12 的整数")
    months = [int(round(v)) for v in months_float]
    if sorted(months) != list(range(1, 13)) or len(months) != 12:
        raise ValueError(f"月份列必须恰好完整包含 1–12 各一次，收到：{sorted(months)}")
    out["月份"] = months
    try:
        out["参与浮动基数B(元/kWh)"] = pd.to_numeric(raw[cb], errors="raise").to_numpy(dtype=float)
        out["不参与浮动固定分量C(元/kWh)"] = pd.to_numeric(raw[cc], errors="raise").to_numpy(dtype=float)
    except Exception as exc:
        raise ValueError("B 列与 C 列必须为数值") from exc
    out["数据来源说明"] = raw[cs].astype(str).tolist() if cs is not None else ["用户导入月度基数（请自行核实公告来源）"] * 12
    out = out.sort_values("月份").reset_index(drop=True)
    _validate_12_months(out["参与浮动基数B(元/kWh)"].tolist(), "参与浮动基数B", 1e-6, 50.0)
    _validate_12_months(out["不参与浮动固定分量C(元/kWh)"].tolist(), "不参与浮动固定分量C", 0.0, 20.0)
    return out[list(MONTHLY_BASE_COLUMNS)]


def monthly_values_from_table(df: pd.DataFrame) -> tuple[list[float], list[float]]:
    """从标准月度基数表提取 ``(B_1..B_12, C_1..C_12)`` 两个长度为 12 的列表。"""
    std = parse_monthly_base_price_table(df)
    return std["参与浮动基数B(元/kWh)"].tolist(), std["不参与浮动固定分量C(元/kWh)"].tolist()


def build_monthly_policy_price_series(
    policy_key: str,
    monthly_b: Sequence[float],
    monthly_c: Sequence[float],
    *,
    calendar_year: int = 2025,
) -> pd.DataFrame:
    """按官方比例 ``k_t`` 与逐月 ``B_m, C_m`` 构建完整代表年分时电价序列。

    Returns:
        以 ``timestamp`` 为索引、含 ``price`` 与 ``period_type`` 两列的 DataFrame（长度 ``8760×60/interval``）。
    """
    pol = get_official_policy(policy_key)
    b_list = _validate_12_months(monthly_b, "monthly_b", 1e-6, 50.0)
    c_list = _validate_12_months(monthly_c, "monthly_c", 0.0, 20.0)
    interval = int(pol.slot_minutes)

    # 1.0*k + 0.0 round 6 位小数后严格等于官方比例系数 k（官方 k 最多 5 位小数）
    ratio_rules = build_policy_rules(
        policy_key, floating_base_yuan_per_kwh=1.0, fixed_component_yuan_per_kwh=0.0
    )
    ratio_grid = build_price_series(ratio_rules, calendar_year=int(calendar_year), interval_minutes=interval)
    ratios = ratio_grid["price"].tolist()
    months_arr = ratio_grid.index.month
    prices = [
        float(round(b_list[int(m) - 1] * float(k) + c_list[int(m) - 1], 6))
        for m, k in zip(months_arr, ratios, strict=True)
    ]
    return pd.DataFrame(
        {"price": prices, "period_type": ratio_grid["period_type"].to_numpy()},
        index=ratio_grid.index,
    )


def apply_price_window_overrides(
    base_price_series: pd.DataFrame,
    overrides: Sequence[PriceWindowOverride],
    *,
    interval_minutes: int,
    monthly_b: Sequence[float] | None = None,
    monthly_c: Sequence[float] | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """将显式日期窗口覆盖应用到代表年电价序列上，并输出逐（规则 × 日期）覆盖审计表。

    任何两条覆盖规则若覆盖同一时间点即抛出 ``ValueError`` 并列出冲突时刻示例，绝不隐式覆盖。
    """
    if "price" not in base_price_series.columns or "period_type" not in base_price_series.columns:
        raise ValueError("base_price_series 必须包含 price 与 period_type 两列")
    df = base_price_series.copy()
    idx = df.index
    if not isinstance(idx, pd.DatetimeIndex) or len(idx) == 0:
        raise ValueError("base_price_series 索引必须为非空 DatetimeIndex")
    if not idx.is_unique or not idx.is_monotonic_increasing:
        raise ValueError("base_price_series 索引必须唯一且单调递增")
    years = set(int(y) for y in idx.year)
    if len(years) != 1:
        raise ValueError(f"base_price_series 必须只包含单一代表年份，实际含年份：{sorted(years)}")
    cal_year = next(iter(years))

    step = int(interval_minutes)
    if step <= 0 or 1440 % step != 0:
        raise ValueError(f"interval_minutes 必须为 1440 的正整数因子，收到 {step}")

    if monthly_b is not None or monthly_c is not None:
        if monthly_b is None or monthly_c is None:
            raise ValueError("若提供月度基数参数，monthly_b 与 monthly_c 必须同时提供")
        b_list = _validate_12_months(monthly_b, "monthly_b", 1e-6, 50.0)
        c_list = _validate_12_months(monthly_c, "monthly_c", 0.0, 20.0)
    else:
        b_list = None
        c_list = None

    date_strings = idx.strftime("%Y-%m-%d").to_numpy()
    slot_of_day = ((idx.hour * 60 + idx.minute) // step).to_numpy(dtype=int)
    minute_of_day = (idx.hour * 60 + idx.minute).to_numpy(dtype=int)
    occupied = np.zeros(len(df), dtype=bool)
    modified = False

    audit_rows: list[dict[str, object]] = []
    for ov in overrides:
        if not isinstance(ov, PriceWindowOverride):
            raise ValueError(f"overrides 元素必须为 PriceWindowOverride，收到 {type(ov)}")
        s_min = parse_hhmm(ov.start)
        e_min = parse_hhmm(ov.end, is_end=True)
        if s_min % step != 0 or e_min % step != 0:
            raise ValueError(f"覆盖规则[{ov.label}]起止时间 {ov.start}–{ov.end} 未与 {step} 分钟网格步长整除对齐")
        if minute_of_day[0] % step != 0:
            raise ValueError("电价序列时间戳未与网格步长对齐")

        start_slot = s_min // step
        end_slot = e_min // step
        time_mask = (slot_of_day >= start_slot) & (slot_of_day < end_slot)
        if not np.any(time_mask):
            raise ValueError(f"覆盖规则[{ov.label}]窗口 {ov.start}–{ov.end} 未匹配到任何时间点")

        for d in ov.dates:
            d_ts = pd.Timestamp(d)
            if int(d_ts.year) != cal_year:
                raise ValueError(f"覆盖日期 {d} 不属于代表年份 {cal_year}（请检查日期年份或调整 calendar_year）")
            mask = (date_strings == d) & time_mask
            n_hit = int(mask.sum())
            expected_hits = (e_min - s_min) // step
            if n_hit != expected_hits:
                raise ValueError(f"日期 {d} 在 {ov.start}–{ov.end} 匹配槽数 {n_hit} 与预期 {expected_hits} 不符（可能非完整日）")
            conflict = mask & occupied
            if np.any(conflict):
                ex = [str(t) for t in idx[conflict][:3]]
                raise ValueError(f"覆盖规则[{ov.label}]在日期 {d} 与其他覆盖规则重叠冲突（示例时刻：{ex}）")

            old_prices = df.loc[mask, "price"].to_numpy(dtype=float)
            if ov.price is not None:
                new_prices = np.full(n_hit, float(ov.price), dtype=float)
            else:
                if b_list is None or c_list is None:
                    raise ValueError(f"覆盖规则[{ov.label}]使用 ratio={ov.ratio} 时，必须传入 monthly_b 与 monthly_c")
                m = int(d_ts.month)
                new_prices = np.asarray(
                    [float(round(b_list[m - 1] * float(ov.ratio) + c_list[m - 1], 6)) for _ in range(n_hit)],
                    dtype=float,
                )

            df.loc[mask, "price"] = new_prices
            df.loc[mask, "period_type"] = str(ov.period_type)
            occupied |= mask
            modified = True

            hours_covered = n_hit * step / 60.0
            mean_before = float(np.mean(old_prices))
            mean_after = float(np.mean(new_prices))
            audit_rows.append(
                {
                    "覆盖批次": ov.label,
                    "覆盖日期": d,
                    "开始": ov.start,
                    "结束": ov.end,
                    "覆盖后时段标签": str(ov.period_type),
                    "覆盖槽数": n_hit,
                    "覆盖小时数(h)": hours_covered,
                    "覆盖前均价(元/kWh)": mean_before,
                    "覆盖后均价(元/kWh)": mean_after,
                    "单价最大降幅(元/kWh)": float(np.max(old_prices - new_prices)),
                    "覆盖电量计价影响_元每满充kWh": float(np.sum(old_prices - new_prices)) * (step / 60.0),
                }
            )

    audit_df = pd.DataFrame(audit_rows)
    if not modified:
        # 无覆盖时也保持类型与列序与原表完全一致
        return base_price_series.copy(), audit_df
    return df, audit_df


def plan_official_holiday_deep_valley(
    policy_key: str,
    holiday_groups: Mapping[str, Sequence[str]],
) -> HolidayDeepValleyPlan:
    """按官方政策原文规划节假日深谷覆盖日期（江苏全假期指定窗口，浙江仅每组假期前三天）。

    政策未规定节假日深谷的省份或传入不在适用范围内的假期组名时抛 ``ValueError``（附支持组名清单）。
    """
    if policy_key not in ("js_2024_574", "zj_2026_112"):
        raise ValueError(
            f"政策 {policy_key} 在官方政策库中无节假日深谷条款（山东常规深谷已在月度时段表展开，广东无常规节假日深谷条款），请勿误配置。"
        )
    if not holiday_groups:
        return HolidayDeepValleyPlan(policy_key, (), pd.DataFrame(), pd.DataFrame())

    grouped: dict[str, set[str]] = {"春节": set(), "五一": set(), "国庆": set()}
    for raw_name, dates in holiday_groups.items():
        canon = _GROUP_ALIASES.get(str(raw_name).strip())
        if canon is None:
            raise ValueError(
                f"假期名称 {raw_name!r} 不在政策节假日深谷适用范围内。江苏/浙江仅支持春节、五一（劳动节）、国庆（国庆节）三组。"
            )
        if isinstance(dates, str):
            raise ValueError(f"假期[{raw_name}]的日期应为字符串序列（如 ['2025-01-28', ...]），不能直接传单个字符串")
        for d in dates:
            s = str(d).strip()
            try:
                ts = pd.Timestamp(s)
            except Exception as exc:
                raise ValueError(f"非法放假日期 {s!r}") from exc
            if ts.strftime("%Y-%m-%d") != s:
                raise ValueError(f"放假日期须为标准 YYYY-MM-DD 格式，收到 {s!r}")
            grouped[canon].add(s)

    # 同一日期不允许出现在两个不同法定假期组中
    all_dates_list = sorted(d for s in grouped.values() for d in s)
    if len(all_dates_list) != len(set(all_dates_list)):
        seen: set[str] = set()
        dup = [d for d in all_dates_list if (d in seen or seen.add(d))]  # type: ignore[func-returns-value]
        raise ValueError(f"同一日期被重复分配到多个假期组：{sorted(set(dup))[:5]}")

    pol = get_official_policy(policy_key)
    deep_ratio = float(pol.ratios["深谷"])
    overrides: list[PriceWindowOverride] = []
    applied_rows: list[dict[str, object]] = []
    skipped_rows: list[dict[str, object]] = []

    group_display = {"春节": "春节", "五一": "五一劳动节", "国庆": "国庆节"}
    for canon in ("春节", "五一", "国庆"):
        ds = sorted(grouped[canon])
        if not ds:
            continue
        if policy_key == "js_2024_574":
            chosen = ds
            skipped: list[str] = []
            start_s, end_s = "11:00", "15:00"
            rule_text = "江苏574号文：春节、五一、国庆节 11:00–15:00 深谷（全部给定日期适用）"
        else:
            chosen = ds[:3]
            skipped = ds[3:]
            start_s, end_s = "09:00", "15:00"
            rule_text = "浙江112号文：春节、劳动节和国庆节假期前三天 9:00–15:00 深谷（仅每组前三天适用）"

        label = f"{group_display[canon]}深谷覆盖"
        if chosen:
            overrides.append(
                PriceWindowOverride(
                    label=label,
                    dates=tuple(chosen),
                    start=start_s,
                    end=end_s,
                    period_type="深谷",
                    ratio=deep_ratio,
                )
            )
            for d in chosen:
                applied_rows.append(
                    {
                        "假期组": group_display[canon],
                        "日期": d,
                        "窗口": f"{start_s}–{end_s}",
                        "深谷系数": deep_ratio,
                        "依据": rule_text,
                    }
                )
        for d in skipped:
            skipped_rows.append(
                {
                    "假期组": group_display[canon],
                    "日期": d,
                    "原因": f"该日期位于{group_display[canon]}排序后第 {ds.index(d) + 1} 天，超出官方规定的『假期前三天』范围，不执行节假日深谷（保留常规分时电价）",
                }
            )

    return HolidayDeepValleyPlan(
        policy_key=policy_key,
        overrides=tuple(overrides),
        applied_dates_df=pd.DataFrame(applied_rows),
        skipped_dates_df=pd.DataFrame(skipped_rows),
    )


def apply_shutdown_load_calendar(
    load_kw: np.ndarray,
    index: pd.DatetimeIndex,
    shutdown_dates: Sequence[str],
    shutdown_factor: float,
    *,
    interval_minutes: int,
) -> tuple[np.ndarray, dict[str, float]]:
    """对给定停产日期列表中的负荷乘以保安负荷系数，返回新负荷数组与电量削减统计。"""
    arr = np.asarray(load_kw, dtype=float).copy()
    if arr.shape[0] != len(index):
        raise ValueError(f"负荷数组长度 {arr.shape[0]} 与时间索引长度 {len(index)} 不一致")
    factor = float(shutdown_factor)
    if not np.isfinite(factor) or not (0.0 <= factor <= 1.0):
        raise ValueError(f"shutdown_factor（保安负荷比例）须在 [0, 1] 内，收到 {shutdown_factor!r}")

    clean_dates = sorted({str(d).strip() for d in shutdown_dates})
    for d in clean_dates:
        try:
            ts = pd.Timestamp(d)
        except Exception as exc:
            raise ValueError(f"非法停产日期 {d!r}") from exc
        if ts.strftime("%Y-%m-%d") != d:
            raise ValueError(f"停产日期须为 YYYY-MM-DD 格式，收到 {d!r}")
        years = set(int(y) for y in index.year)
        if int(ts.year) not in years:
            raise ValueError(f"停产日期 {d} 不在负荷序列年份 {sorted(years)} 内")

    stats = {
        "shutdown_days_matched": 0,
        "shutdown_affected_hours": 0.0,
        "shutdown_load_energy_reduction_kwh": 0.0,
    }
    if not clean_dates:
        return arr, stats

    date_str = index.strftime("%Y-%m-%d").to_numpy()
    date_set = set(clean_dates)
    mask = np.asarray([ds in date_set for ds in date_str], dtype=bool)
    hours_per_interval = float(interval_minutes) / 60.0
    before_energy = float(arr[mask].sum()) * hours_per_interval
    arr[mask] = arr[mask] * factor
    after_energy = float(arr[mask].sum()) * hours_per_interval

    stats["shutdown_days_matched"] = len(clean_dates)
    stats["shutdown_affected_hours"] = float(mask.sum()) * hours_per_interval
    stats["shutdown_load_energy_reduction_kwh"] = before_energy - after_energy
    return arr, stats


def _run_custom_physical(
    config: SimulationConfig,
    custom_base_tariff: pd.DataFrame,
    load_kw_all: np.ndarray | None,
    *,
    keep_hourly: bool,
    max_workers: int | None,
) -> PhysicalRun:
    """在给定自定义代表年电价表与负荷数组上执行原生单年引擎（复刻原生 SOH 与循环寿命截断规则）。"""
    b = config.battery
    f = config.financial
    # 各运行年电价与代表年曲线一致（无年度价格缩放参数时 spread_multiplier 保持 1.0，原生 tarif_escalation 在 _run_single_year 内部处理）
    scaled_prices = scale_price_spread(custom_base_tariff, 1.0)
    if load_kw_all is not None:
        load_kw_all = np.asarray(load_kw_all, dtype=float).copy()
        load_kw_all.setflags(write=False)

    candidate_years: list[tuple[int, float]] = []
    stopped_reason: str | None = None
    for year in range(1, f.project_years + 1):
        soh = (1.0 - b.annual_degradation_rate) ** (year - 1)
        if b.min_soh > 0 and soh < b.min_soh - 1e-12:
            stopped_reason = (
                f"第 {year} 年可用容量保持率 SOH 降至 {soh:.2%}，低于最低 SOH 运行阈值 {b.min_soh:.2%}，提前停止运行。"
            )
            break
        candidate_years.append((year, soh))

    operations: list[YearOperations] = []
    if not b.enable_cycle_life_limit:
        workers = (
            max_workers
            if max_workers is not None
            else min(4, os.cpu_count() or 2, max(1, len(candidate_years)))
        )
        if workers > 1 and len(candidate_years) > 1:
            with ThreadPoolExecutor(max_workers=workers) as executor:
                operations = list(
                    executor.map(
                        lambda item: _run_single_year(
                            item[0], item[1], custom_base_tariff, scaled_prices, config, keep_hourly, load_kw_all
                        ),
                        candidate_years,
                    )
                )
        else:
            operations = [
                _run_single_year(y, soh, custom_base_tariff, scaled_prices, config, keep_hourly, load_kw_all)
                for y, soh in candidate_years
            ]
    else:
        cumulative_efc = 0.0
        for y, soh in candidate_years:
            op = _run_single_year(y, soh, custom_base_tariff, scaled_prices, config, keep_hourly, load_kw_all)
            year_efc = op.summary["equivalent_cycles"]
            remaining_efc = max(0.0, b.cycle_life - cumulative_efc)
            if remaining_efc <= 1e-9:
                stopped_reason = f"第 {y} 年前累计等效循环次数已达额定循环寿命 {b.cycle_life} 次，停止运行。"
                break
            if year_efc > remaining_efc + 1e-12 and year_efc > 0:
                fraction = max(0.0, min(1.0, remaining_efc / year_efc))
                op.operating_fraction = fraction
                operations.append(op)
                cumulative_efc += year_efc * fraction
                stopped_reason = (
                    f"第 {y} 年运行约 {fraction:.2f} 年后，累计等效循环次数达到额定循环寿命 "
                    f"{b.cycle_life} 次，触发寿命退役。"
                )
                break
            operations.append(op)
            cumulative_efc += year_efc
            if cumulative_efc >= b.cycle_life - 1e-6:
                stopped_reason = f"第 {y} 年末累计等效循环次数达到额定循环寿命 {b.cycle_life} 次。"
                break

    return PhysicalRun(
        operations=operations,
        base_tariff=custom_base_tariff,
        spread_multiplier=1.0,
        stopped_reason=stopped_reason,
    )


def simulate_with_custom_calendar(
    config: SimulationConfig,
    custom_price_series: pd.DataFrame,
    *,
    shutdown_dates: Sequence[str] = (),
    shutdown_load_factor: float = 0.15,
    keep_hourly: bool = True,
    max_workers: int | None = None,
    trace_note: str | None = None,
) -> tuple[ProjectResult, dict[str, float]]:
    """在自定义代表年电价序列（及可选计划停产负荷）上运行原生多年仿真。

    返回 ``(ProjectResult, 停产负荷统计字典)``。``ProjectResult.base_tariff`` 为最终使用的自定义电价表，
    ``result.hourly(year)['price']`` 亦为该自定义电价，可直接用于逐时分析与账单核对。
    """
    interval = int(config.dispatch.interval_minutes)
    cal_year = int(config.dispatch.calendar_year)
    ref_index = build_price_series(config.tariff_rules, calendar_year=cal_year, interval_minutes=interval).index
    if len(custom_price_series) != len(ref_index) or not np.array_equal(custom_price_series.index.values, ref_index.values):
        raise ValueError("自定义电价序列的时间索引必须与配置代表年完整展开索引完全一致（长度与时间戳逐一相等）")
    if "price" not in custom_price_series.columns or "period_type" not in custom_price_series.columns:
        raise ValueError("自定义电价序列必须包含 price 与 period_type 两列")
    if not np.all(np.isfinite(custom_price_series["price"].to_numpy(dtype=float))):
        raise ValueError("自定义电价序列包含非有限电价")

    base_tariff = custom_price_series.copy()
    base_tariff.index = ref_index

    load_kw_all: np.ndarray | None = None
    shutdown_stats = {
        "shutdown_days_matched": 0,
        "shutdown_affected_hours": 0.0,
        "shutdown_load_energy_reduction_kwh": 0.0,
    }
    if config.load.enabled:
        load_series = build_load_series(
            config.load,
            base_tariff.index,
            interval_minutes=interval,
            calendar_year=cal_year,
        )
        if load_series is not None:
            arr = np.asarray(load_series.to_numpy(dtype=float), dtype=float)
            if len(shutdown_dates) > 0:
                arr, shutdown_stats = apply_shutdown_load_calendar(
                    arr, base_tariff.index, shutdown_dates, shutdown_load_factor, interval_minutes=interval
                )
            load_kw_all = arr
    elif len(shutdown_dates) > 0:
        raise ValueError("配置了停产日期 shutdown_dates，但当前配置未开启负荷 load.enabled=True，停产日历无作用对象")

    physical = _run_custom_physical(
        config, base_tariff, load_kw_all, keep_hourly=keep_hourly, max_workers=max_workers
    )
    res = run_project_from_physical(physical, config)
    notes = list(res.warnings)
    notes.append(
        trace_note
        or "本项目运行了外部自定义电价/日历覆盖层（simulate_with_custom_calendar）：电价取 result.base_tariff 与逐时 price，"
        "直接以 config.tariff_rules 重跑不会自动包含未写入 tariff_rules 的外部覆盖参数。"
    )
    res = replace(res, warnings=notes)
    return res, shutdown_stats


def run_monthly_policy_calendar_simulation(
    base_config: SimulationConfig,
    policy_key: str,
    monthly_b: Sequence[float],
    monthly_c: Sequence[float],
    *,
    holiday_groups: Mapping[str, Sequence[str]] | None = None,
    extra_overrides: Sequence[PriceWindowOverride] = (),
    shutdown_dates: Sequence[str] = (),
    shutdown_load_factor: float = 0.15,
    source_note: str = "演示月度基数（非官方当月实收代理购电价）",
    keep_hourly: bool = True,
    max_workers: int | None = None,
) -> MarketCalendarSimulationResult:
    """一站式执行「官方时段系数 + 月度 B_m/C_m + 显式节假日深谷 + 计划停产日历」仿真。

    生成完整可复现快照 ``snapshot`` 与 SHA-256 指纹 ``input_fingerprint``，供报告导出与重放。
    """
    pol = get_official_policy(policy_key)
    b_list = _validate_12_months(monthly_b, "monthly_b", 1e-6, 50.0)
    c_list = _validate_12_months(monthly_c, "monthly_c", 0.0, 20.0)
    cal_year = int(base_config.dispatch.calendar_year)
    if int(pol.slot_minutes) != int(base_config.dispatch.interval_minutes):
        # 自动对齐到政策原生步长（如江苏 30 分钟），避免错配步长报错，同时在快照中披露
        eff_config = base_config.clone_with(dispatch={"interval_minutes": int(pol.slot_minutes)})
    else:
        eff_config = base_config

    base_price = build_monthly_policy_price_series(policy_key, b_list, c_list, calendar_year=cal_year)
    interval = int(pol.slot_minutes)

    skipped_df = pd.DataFrame()
    hol_overrides: list[PriceWindowOverride] = []
    if holiday_groups:
        plan = plan_official_holiday_deep_valley(policy_key, holiday_groups)
        hol_overrides = list(plan.overrides)
        skipped_df = plan.skipped_dates_df

    all_overrides = list(hol_overrides) + list(extra_overrides)
    final_price, audit_df = apply_price_window_overrides(
        base_price,
        all_overrides,
        interval_minutes=interval,
        monthly_b=b_list,
        monthly_c=c_list,
    )

    # 若用户开启了小时级电价来源说明，用明确口径替换并保留非官方基数披露
    eff_config = eff_config.clone_with(
        tariff_source_note=(
            f"{pol.short_label}官方浮动比例 + 用户输入月度 B_m/C_m（{source_note}）"
            + (f"，叠加 {len(all_overrides)} 组显式日期窗口覆盖" if all_overrides else "，无节假日深谷覆盖")
            + f"，按 {cal_year} 代表年日历展开"
        )
    )

    note = (
        f"[日历覆盖可追溯指纹] 已应用 policy={policy_key} 月度基数与窗口覆盖层；"
        "重放请调用 run_monthly_policy_calendar_simulation（结果对象未直接改写 tariff_rules 列表）。"
    )
    res, sd_stats = simulate_with_custom_calendar(
        eff_config,
        final_price,
        shutdown_dates=shutdown_dates,
        shutdown_load_factor=shutdown_load_factor,
        keep_hourly=keep_hourly,
        max_workers=max_workers,
        trace_note=note,
    )
    # 使返回结果的 base_tariff 显式带有 period_type 与 price，且 ProjectResult 保留完整口径警告

    snapshot: dict[str, object] = {
        "policy_key": policy_key,
        "monthly_b": b_list,
        "monthly_c": c_list,
        "calendar_year": cal_year,
        "interval_minutes": interval,
        "holiday_groups": {str(k): sorted(str(x) for x in v) for k, v in (holiday_groups or {}).items()},
        "extra_overrides": [asdict(o) for o in extra_overrides],
        "shutdown_dates": sorted(str(d) for d in shutdown_dates),
        "shutdown_load_factor": float(shutdown_load_factor),
        "source_note": source_note,
        "base_config_fingerprint": eff_config.fingerprint(),
    }
    canonical = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
    fingerprint = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    snapshot["input_fingerprint"] = fingerprint

    deep_valley_hours = float(
        ((final_price["period_type"] == "深谷") * (interval / 60.0)).sum()
    )
    static_deep_hours = float(((base_price["period_type"] == "深谷") * (interval / 60.0)).sum())
    extra_deep_hours = deep_valley_hours - static_deep_hours

    summary: dict[str, float | int | str] = {
        "policy_key": policy_key,
        "province": pol.province,
        "document_number": pol.document_number,
        "interval_minutes": interval,
        "override_rule_count": len(all_overrides),
        "override_covered_date_count": int(audit_df["覆盖日期"].nunique()) if len(audit_df) else 0,
        "static_deep_valley_hours": static_deep_hours,
        "final_deep_valley_hours": deep_valley_hours,
        "added_deep_valley_hours": extra_deep_hours,
        "skipped_holiday_date_count": len(skipped_df),
        "irr": float(res.metrics["irr"]) if res.metrics["irr"] is not None else float("nan"),
        "npv_yuan": float(res.metrics["npv_yuan"]),
        "first_year_gross_yuan": float(res.metrics["first_year_total_gross_benefit_yuan"]),
        "first_year_equivalent_cycles": float(res.metrics["first_year_equivalent_cycles"]),
        "input_fingerprint": fingerprint,
        **sd_stats,
    }
    return MarketCalendarSimulationResult(
        result=res,
        base_price_series=base_price,
        final_price_series=final_price,
        override_audit_df=audit_df,
        skipped_holiday_dates_df=skipped_df,
        snapshot=snapshot,
        input_fingerprint=fingerprint,
        summary=summary,
    )


def replay_market_calendar_simulation(
    snapshot: Mapping[str, object],
    base_config: SimulationConfig,
    *,
    keep_hourly: bool = True,
) -> MarketCalendarSimulationResult:
    """凭 ``snapshot`` 与同一 ``base_config`` 精确重放月度基数与日历覆盖仿真，并核对输入指纹。"""
    extra_raw = snapshot.get("extra_overrides", [])
    extra = [
        PriceWindowOverride(
            label=str(d["label"]),
            dates=tuple(d["dates"]),
            start=str(d["start"]),
            end=str(d["end"]),
            period_type=str(d["period_type"]),
            ratio=(None if d.get("ratio") is None else float(d["ratio"])),
            price=(None if d.get("price") is None else float(d["price"])),
        )
        for d in extra_raw  # type: ignore[union-attr]
    ]
    hol_raw = snapshot.get("holiday_groups", {})
    hol_groups = {str(k): list(v) for k, v in dict(hol_raw).items()} if hol_raw else None  # type: ignore[arg-type]
    out = run_monthly_policy_calendar_simulation(
        base_config,
        str(snapshot["policy_key"]),
        list(snapshot["monthly_b"]),  # type: ignore[arg-type]
        list(snapshot["monthly_c"]),  # type: ignore[arg-type]
        holiday_groups=hol_groups,
        extra_overrides=extra,
        shutdown_dates=list(snapshot.get("shutdown_dates", [])),  # type: ignore[arg-type]
        shutdown_load_factor=float(snapshot.get("shutdown_load_factor", 0.15)),  # type: ignore[arg-type]
        source_note=str(snapshot.get("source_note", "演示月度基数（非官方当月实收代理购电价）")),
        keep_hourly=keep_hourly,
        max_workers=None,
    )
    expected_fp = str(snapshot.get("input_fingerprint", ""))
    if expected_fp and out.input_fingerprint != expected_fp:
        raise RuntimeError("重放输入指纹与快照记录不一致（请确认 base_config 与生成快照时一致）")
    exp_base_fp = str(snapshot.get("base_config_fingerprint", ""))
    if exp_base_fp and str(out.snapshot["base_config_fingerprint"]) != exp_base_fp:
        raise RuntimeError("重放基础配置指纹与快照记录不一致（请传入与生成快照时相同的 base_config）")
    return out


def parse_monthly_floats_text(raw: str, name: str = "参数") -> list[float]:
    """解析逗号（中英文）、空格或分号分隔的 12 个月浮点数文本（供界面与命令行共用）。"""
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"{name} 输入不能为空，请填写 12 个月数值（用逗号分隔）。")
    s = raw.strip()
    for ch in ("，", ",", "；", ";", "、", "\t", "\n", "\r"):
        s = s.replace(ch, " ")
    parts = s.split()
    vals: list[float] = []
    for p in parts:
        try:
            vals.append(float(p))
        except ValueError as exc:
            raise ValueError(f"{name} 含有无法解析的数值：{p!r}") from exc
    if len(vals) != 12:
        raise ValueError(f"{name} 必须恰好包含 12 个月数值，当前解析到 {len(vals)} 个。")
    if any(not math.isfinite(v) for v in vals):
        raise ValueError(f"{name} 不能包含 NaN 或无穷大。")
    return vals


def parse_holiday_groups_text(raw: str) -> dict[str, list[str]]:
    """解析多行节假日文本，每行形如 ``假期组: 日期1, 日期2``（支持中英文冒号与逗号）。

    空行自动忽略；组名后日期可为空则跳过该组；同一日期在不同组重复由 ``plan_official_holiday_deep_valley`` 统一校验。
    """
    groups: dict[str, list[str]] = {}
    if raw is None or not str(raw).strip():
        return groups
    for lineno, line in enumerate(str(raw).splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        sep = ":" if ":" in line else ("：" if "：" in line else None)
        if sep is None:
            raise ValueError(f"节假日文本第 {lineno} 行缺少冒号分隔符，正确格式如：春节: 2025-01-28, 2025-01-29")
        name, rest = line.split(sep, 1)
        name = name.strip()
        if not name:
            raise ValueError(f"节假日文本第 {lineno} 行假期组名不能为空。")
        dates = [d.strip() for d in rest.replace("，", ",").split(",") if d.strip()]
        if name in groups:
            groups[name].extend(dates)
        else:
            groups[name] = dates
    return groups
