"""分时电价（TOU）规则展开、校验、预设示例与价差调整。

内置预设均明确标注为“教学演示电价”，不冒充任何地区官方现行电价。
若用于真实项目，请根据当地发改委/电网企业最新公告录入规则，并在 ``tariff_source_note``
中填写公告名称、文号或链接。
"""

from __future__ import annotations

from dataclasses import dataclass
from io import StringIO
from typing import Any

import numpy as np
import pandas as pd

from ._parse import parse_days, parse_hhmm, parse_months
from .exceptions import TariffValidationError
from .models import BatteryParams, DispatchConfig, FinancialParams, SimulationConfig, TariffRule

CSV_COLUMN_ALIASES = {
    "period_type": "period_type",
    "时段类型": "period_type",
    "时段": "period_type",
    "时段名称": "period_type",
    "类型": "period_type",
    "start": "start",
    "开始时间": "start",
    "开始": "start",
    "end": "end",
    "结束时间": "end",
    "结束": "end",
    "price": "price",
    "电价": "price",
    "电价(元/kwh)": "price",
    "电价（元/kwh）": "price",
    "电价（元/kWh）": "price",
    "月份": "months",
    "months": "months",
    "星期": "days",
    "星期类型": "days",
    "日期类型": "days",
    "days": "days",
}

CSV_EXPORT_COLUMNS = {
    "period_type": "时段类型",
    "start": "开始时间",
    "end": "结束时间",
    "price": "电价",
    "months": "月份",
    "days": "星期",
}


@dataclass(frozen=True)
class TariffPreset:
    """内置演示场景预设：包含电价规则与建议运行参数。"""

    key: str
    label: str
    description: str
    source_note: str
    rules: tuple[TariffRule, ...]
    battery: dict[str, Any]
    financial: dict[str, Any]
    dispatch: dict[str, Any]
    is_official: bool = False

    def to_config(self, project_name: str | None = None) -> SimulationConfig:
        return SimulationConfig(
            battery=BatteryParams(**self.battery),
            financial=FinancialParams(**self.financial),
            dispatch=DispatchConfig(**self.dispatch),
            tariff_rules=self.rules,
            project_name=project_name or f"{self.label}（示例）",
            tariff_source_note=self.source_note,
            tariff_is_official=self.is_official,
        )


PRESET_TARIFFS: dict[str, TariffPreset] = {
    "two_charge_two_discharge": TariffPreset(
        key="two_charge_two_discharge",
        label="两充两放 · 午间光伏低谷示例",
        description=(
            "凌晨低谷充电→早高峰放电→午间光伏低谷补电→晚尖峰放电，"
            "展示 LP 对多窗口、多优先级电价的自动择优能力。"
        ),
        source_note="教学演示电价（演示数据，非特定地区官方现行电价），仅用于模型演示与算法验证",
        rules=(
            TariffRule("谷", "00:00", "07:00", 0.34),
            TariffRule("平", "07:00", "08:00", 0.66),
            TariffRule("峰", "08:00", "11:00", 0.98),
            TariffRule("谷", "11:00", "14:00", 0.38),
            TariffRule("平", "14:00", "17:00", 0.66),
            TariffRule("峰", "17:00", "19:00", 0.98),
            TariffRule("尖峰", "19:00", "21:00", 1.16),
            TariffRule("平", "21:00", "24:00", 0.66),
        ),
        battery={
            "nominal_capacity_kwh": 1000.0,
            "power_kw": 500.0,
            "round_trip_efficiency": 0.88,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.02,
        },
        financial={
            "unit_cost_yuan_per_wh": 1.05,
            "project_years": 10,
            "annual_om_rate": 0.015,
            "discount_rate": 0.08,
        },
        dispatch={"strategy": "lp", "max_cycles_per_day": 2.0, "interval_minutes": 60},
    ),
    "cross_midnight_single_cycle": TariffPreset(
        key="cross_midnight_single_cycle",
        label="跨午夜谷段 · 一充一放示例",
        description="谷段横跨午夜（23:00–次日07:00），检验跨日连续 SOC 与电价展开是否正确。",
        source_note="教学演示电价（演示数据，非特定地区官方现行电价），跨午夜时段用于边界测试",
        rules=(
            TariffRule("谷", "23:00", "07:00", 0.35),
            TariffRule("平", "07:00", "10:00", 0.68),
            TariffRule("峰", "10:00", "15:00", 1.08),
            TariffRule("平", "15:00", "23:00", 0.68),
        ),
        battery={
            "nominal_capacity_kwh": 1000.0,
            "power_kw": 500.0,
            "round_trip_efficiency": 0.88,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.02,
        },
        financial={"unit_cost_yuan_per_wh": 0.85, "annual_om_rate": 0.015, "discount_rate": 0.08},
        dispatch={"strategy": "lp", "max_cycles_per_day": 1.0, "interval_minutes": 60},
    ),
    "weekday_weekend_diff": TariffPreset(
        key="weekday_weekend_diff",
        label="工作日/周末差异示例",
        description=(
            "工作日执行尖峰-谷电价，周末仅执行单一平段电价；"
            "用于验证日期类型过滤与“无利不充放”的经济性判断。"
        ),
        source_note="教学演示电价（演示数据，非特定地区官方现行电价），展示工作日与周末差异化时段",
        rules=(
            TariffRule("谷", "00:00", "06:00", 0.34, days="workday"),
            TariffRule("平", "06:00", "09:00", 0.68, days="workday"),
            TariffRule("峰", "09:00", "12:00", 1.10, days="workday"),
            TariffRule("平", "12:00", "17:00", 0.68, days="workday"),
            TariffRule("尖峰", "17:00", "20:00", 1.28, days="workday"),
            TariffRule("平", "20:00", "24:00", 0.68, days="workday"),
            TariffRule("平", "00:00", "24:00", 0.62, days="weekend"),
        ),
        battery={
            "nominal_capacity_kwh": 1000.0,
            "power_kw": 500.0,
            "round_trip_efficiency": 0.88,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.02,
        },
        financial={"unit_cost_yuan_per_wh": 0.85, "annual_om_rate": 0.015, "discount_rate": 0.08},
        dispatch={"strategy": "lp", "max_cycles_per_day": 1.5, "interval_minutes": 60},
    ),
    "spot_negative_price": TariffPreset(
        key="spot_negative_price",
        label="现货午间负电价形态示例（深谷 -0.08 元/kWh）",
        description=(
            "模拟高比例光伏省份现货市场午间深谷甚至负电价、晚高峰尖峰的形态："
            "凌晨谷 0.30、午间“深谷” -0.08、晚尖峰 1.32。LP 会自动比较凌晨谷与午间负电价的真实成本，"
            "验证负电价下充电成本为负（购电获得补偿）时的调度与现金流逻辑。"
        ),
        source_note=(
            "教学演示电价（演示数据，模拟现货午间负电价形态，非具体省份官方现货出清结果；"
            "负电价结算仅为数学口径演示，实际以当地现货结算规则为准）"
        ),
        rules=(
            TariffRule("谷", "00:00", "06:00", 0.30),
            TariffRule("平", "06:00", "09:00", 0.58),
            TariffRule("深谷", "09:00", "15:00", -0.08),
            TariffRule("平", "15:00", "18:00", 0.62),
            TariffRule("尖峰", "18:00", "21:00", 1.32),
            TariffRule("平", "21:00", "24:00", 0.58),
        ),
        battery={
            "nominal_capacity_kwh": 1000.0,
            "power_kw": 500.0,
            "round_trip_efficiency": 0.88,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.02,
        },
        financial={
            "unit_cost_yuan_per_wh": 1.0,
            "project_years": 10,
            "annual_om_rate": 0.015,
            "discount_rate": 0.08,
        },
        dispatch={"strategy": "lp", "max_cycles_per_day": 2.0, "interval_minutes": 60},
    ),
}


def list_presets() -> list[TariffPreset]:
    return list(PRESET_TARIFFS.values())


def get_preset(key: str) -> TariffPreset:
    if key not in PRESET_TARIFFS:
        raise KeyError(f"未知预设 {key!r}，可选：{list(PRESET_TARIFFS)}")
    return PRESET_TARIFFS[key]


def rules_to_dataframe(rules: tuple[TariffRule, ...] | list[TariffRule]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "period_type": r.period_type,
                "start": r.start,
                "end": r.end,
                "price": float(r.price),
                "months": r.months,
                "days": r.days,
            }
            for r in rules
        ],
        columns=["period_type", "start", "end", "price", "months", "days"],
    )


def dataframe_to_rules(df: pd.DataFrame) -> tuple[TariffRule, ...]:
    """把界面编辑器或 CSV 读入的 DataFrame 转为经过校验的规则元组。

    完全空白的行会被忽略；部分填写的行会给出具体行号错误，避免静默漏算。
    """
    if df is None or len(df) == 0:
        raise TariffValidationError("电价规则表为空，请至少添加一条规则")

    normalized = df.rename(columns={c: CSV_COLUMN_ALIASES.get(str(c).strip(), str(c).strip()) for c in df.columns})
    # 丢弃 DataFrame 自带的索引列
    normalized = normalized.loc[:, [c for c in normalized.columns if not str(c).startswith("Unnamed")]]

    core_cols = ["period_type", "start", "end", "price"]
    missing_cols = [c for c in core_cols if c not in normalized.columns]
    if missing_cols:
        raise TariffValidationError(f"电价表缺少必需列：{missing_cols}（支持中英文表头）")

    rules: list[TariffRule] = []
    for pos, (_, row) in enumerate(normalized.iterrows(), start=1):
        values = {k: row[k] if k in row else None for k in ("period_type", "start", "end", "price", "months", "days")}
        is_blank = all(
            v is None or (isinstance(v, float) and np.isnan(v)) or str(v).strip() == ""
            for v in values.values()
        )
        if is_blank:
            continue

        missing_core = [
            k
            for k in core_cols
            if values[k] is None or (isinstance(values[k], float) and np.isnan(values[k])) or str(values[k]).strip() == ""
        ]
        if missing_core:
            raise TariffValidationError(f"电价表第 {pos} 行未填写完整，缺少：{missing_core}")

        months = "all" if values["months"] is None or str(values["months"]).strip() in {"", "nan"} else str(values["months"]).strip()
        days = "all" if values["days"] is None or str(values["days"]).strip() in {"", "nan"} else str(values["days"]).strip()
        try:
            rules.append(
                TariffRule(
                    period_type=str(values["period_type"]),
                    start=str(values["start"]).strip(),
                    end=str(values["end"]).strip(),
                    price=float(values["price"]),
                    months=months,
                    days=days,
                )
            )
        except (TariffValidationError, ValueError) as exc:
            raise TariffValidationError(f"电价表第 {pos} 行有误：{exc}") from exc

    if not rules:
        raise TariffValidationError("未找到有效的电价规则行")
    return tuple(rules)


def rules_to_csv_bytes(rules: tuple[TariffRule, ...] | list[TariffRule]) -> bytes:
    df = rules_to_dataframe(rules).rename(columns=CSV_EXPORT_COLUMNS)
    return df.to_csv(index=False).encode("utf-8-sig")


def rules_from_csv_bytes(data: bytes) -> tuple[TariffRule, ...]:
    last_error: Exception | None = None
    text = ""
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError as exc:
            last_error = exc
    else:
        raise TariffValidationError(f"CSV 文件编码无法识别（请使用 UTF-8 或 GBK）：{last_error}")

    try:
        df = pd.read_csv(StringIO(text), dtype={"start": str, "end": str, "months": str, "days": str})
    except Exception as exc:
        raise TariffValidationError(f"CSV 解析失败：{exc}") from exc
    return dataframe_to_rules(df)


def build_price_series(
    rules: tuple[TariffRule, ...] | list[TariffRule],
    calendar_year: int = 2025,
    interval_minutes: int = 60,
) -> pd.DataFrame:
    """将分时电价规则展开为全年时间序列，并严格校验无空缺、无重叠。

    返回 DataFrame（索引为 ``timestamp``，列为 ``price``、``period_type``）。
    跨午夜时段（如 23:00–07:00）会拆为当日 [23:00, 24:00) 与次日 [00:00, 07:00)。
    """
    if interval_minutes not in {15, 30, 60}:
        raise TariffValidationError("interval_minutes 仅支持 15、30 或 60")

    for i, r in enumerate(rules, start=1):
        s_min = parse_hhmm(r.start, is_end=False)
        e_min = parse_hhmm(r.end, is_end=True)
        if s_min % interval_minutes != 0 or e_min % interval_minutes != 0:
            raise TariffValidationError(
                f"规则 {i}（{r.period_type} {r.start}–{r.end}）的时刻未对齐到 {interval_minutes} 分钟步长，"
                f"请将仿真步长调小（如 {interval_minutes // 2} 分钟）或调整时刻"
            )

    timestamps = pd.date_range(
        start=f"{calendar_year}-01-01 00:00",
        end=f"{calendar_year + 1}-01-01 00:00",
        freq=f"{interval_minutes}min",
        inclusive="left",
    )
    tod_minutes = (timestamps.hour * 60 + timestamps.minute).to_numpy()
    month_values = timestamps.month.to_numpy()
    iso_weekday_values = (timestamps.weekday + 1).to_numpy()

    count = np.zeros(len(timestamps), dtype=np.int32)
    price = np.full(len(timestamps), np.nan, dtype=float)
    labels = np.full(len(timestamps), "", dtype=object)
    masks: list[np.ndarray] = []

    for r in rules:
        s_min = parse_hhmm(r.start, is_end=False)
        e_min = parse_hhmm(r.end, is_end=True)
        if s_min < e_min:
            tod_mask = (tod_minutes >= s_min) & (tod_minutes < e_min)
        else:
            # 跨午夜：例如 23:00(1380)–07:00(420)，或 22:00–00:00(e_min=0)
            tod_mask = (tod_minutes >= s_min) | (tod_minutes < e_min)

        mask = tod_mask & np.isin(month_values, list(parse_months(r.months))) & np.isin(
            iso_weekday_values, list(parse_days(r.days))
        )
        masks.append(mask)
        count[mask] += 1
        price[mask] = r.price
        labels[mask] = r.period_type

    gap_idx = np.flatnonzero(count == 0)
    overlap_idx = np.flatnonzero(count > 1)

    if len(gap_idx) > 0 or len(overlap_idx) > 0:
        parts: list[str] = []
        if len(gap_idx) > 0:
            examples = ", ".join(str(timestamps[i]) for i in gap_idx[:5])
            parts.append(
                f"有 {len(gap_idx)} 个时间点未被任何规则覆盖（示例：{examples}）。"
                "请检查月份(months)、星期(days)组合是否遗漏，全天规则可写 00:00–24:00"
            )
        if len(overlap_idx) > 0:
            first = overlap_idx[0]
            matched_rules = [
                f"第{j + 1}条[{rules[j].period_type} {rules[j].start}-{rules[j].end}]"
                for j, m in enumerate(masks)
                if m[first]
            ]
            examples = ", ".join(str(timestamps[i]) for i in overlap_idx[:5])
            parts.append(
                f"有 {len(overlap_idx)} 个时间点被多条规则重复覆盖（示例：{examples}）。"
                f"首个冲突时刻 {timestamps[first]} 同时命中：{'、'.join(matched_rules)}"
            )
        raise TariffValidationError("；".join(parts))

    return pd.DataFrame(
        {"price": price, "period_type": labels},
        index=timestamps.rename("timestamp"),
    )


def valley_reference_price(tariff_df: pd.DataFrame) -> float:
    """谷段参考电价：优先取 ``period_type == '谷'`` 的简单均值，无“谷”标签时取最低电价。"""
    valley = tariff_df.loc[tariff_df["period_type"] == "谷", "price"]
    if len(valley) > 0:
        return float(valley.mean())
    return float(tariff_df["price"].min())


def scale_price_spread(tariff_df: pd.DataFrame, factor: float) -> pd.Series:
    """按“峰谷价差倍数”调整电价曲线，返回新的价格 Series（不修改原表）。

    公式：``p'(t) = p_ref + factor × (p(t) - p_ref)``，其中 ``p_ref`` 为谷段参考电价。

    - ``factor = 1``：电价完全不变；
    - ``factor = 1.2``：各时段相对谷段均价的溢价扩大 20%，谷段均价保持不变；
    - ``factor = 0``：全天电价恒等于谷段均价，峰谷价差为 0。
    """
    factor = float(factor)
    if not np.isfinite(factor) or factor < 0:
        raise ValueError(f"价差倍数必须是非负有限数值，收到：{factor!r}")
    ref = valley_reference_price(tariff_df)
    return ref + factor * (tariff_df["price"] - ref)
