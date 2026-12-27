"""企业负荷曲线来源、内置典型负荷模板（演示数据）、CSV 导入与月度最大需量对账。

本模块不依赖 Streamlit，纯 pandas / numpy 实现，供核心引擎、CLI、网页与测试共用。
所有内置负荷模板均为人工构造的**演示数据**，不代表任何特定企业的实测负荷。
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass

import numpy as np
import pandas as pd

from .exceptions import ConfigValidationError
from .models import LoadConfig

LOAD_SOURCE_NOTE_DEMO = "典型工商业负荷模板（演示数据，非特定企业实测负荷）"


@dataclass(frozen=True)
class LoadPreset:
    """典型企业负荷模板（24 点逐小时功率，单位 kW）。"""

    key: str
    label: str
    description: str
    workday_24h_kw: tuple[float, ...]
    weekend_24h_kw: tuple[float, ...]
    source_note: str = LOAD_SOURCE_NOTE_DEMO

    def __post_init__(self) -> None:
        if len(self.workday_24h_kw) != 24 or len(self.weekend_24h_kw) != 24:
            raise ValueError(f"负荷模板 {self.key} 的工作日与周末曲线必须各有 24 个功率点")


# 内置负荷模板：全部为教学演示构造数据（非实测、非统计公报）
LOAD_PRESETS: dict[str, LoadPreset] = {
    "daytime_factory": LoadPreset(
        key="daytime_factory",
        label="日间单班制造负荷（晚高峰负荷低，防逆流敏感）",
        description="工作日 08:00–18:00 生产负荷约 560–880 kW，午休回落；晚尖峰 19–21 点负荷仅 180–210 kW，晚间大容量放电易触发防逆流上限。",
        workday_24h_kw=(
            # 00–05
            120.0, 118.0, 115.0, 115.0, 118.0, 125.0,
            # 06–11
            180.0, 320.0, 720.0, 840.0, 880.0, 860.0,
            # 12–17
            560.0, 700.0, 850.0, 880.0, 860.0, 780.0,
            # 18–23
            420.0, 210.0, 180.0, 160.0, 140.0, 125.0,
        ),
        weekend_24h_kw=(
            # 00–05
            100.0, 100.0, 98.0, 98.0, 100.0, 105.0,
            # 06–11
            115.0, 140.0, 220.0, 300.0, 320.0, 310.0,
            # 12–17
            220.0, 240.0, 290.0, 300.0, 280.0, 240.0,
            # 18–23
            180.0, 130.0, 120.0, 110.0, 105.0, 100.0,
        ),
    ),
    "continuous_24h": LoadPreset(
        key="continuous_24h",
        label="24 小时连续三班制造负荷（全天平稳高负荷）",
        description="全天负荷稳定在 800–930 kW，储能放电基本均可被企业自用消纳，防逆流约束影响较小。",
        workday_24h_kw=(
            # 00–05
            820.0, 810.0, 800.0, 800.0, 810.0, 820.0,
            # 06–11
            840.0, 860.0, 900.0, 920.0, 930.0, 910.0,
            # 12–17
            880.0, 890.0, 910.0, 920.0, 910.0, 890.0,
            # 18–23
            880.0, 870.0, 860.0, 850.0, 840.0, 830.0,
        ),
        weekend_24h_kw=(
            # 00–05
            700.0, 690.0, 690.0, 690.0, 700.0, 710.0,
            # 06–11
            720.0, 740.0, 770.0, 780.0, 790.0, 780.0,
            # 12–17
            760.0, 770.0, 780.0, 790.0, 780.0, 770.0,
            # 18–23
            750.0, 740.0, 730.0, 720.0, 710.0, 700.0,
        ),
    ),
    "commercial_evening": LoadPreset(
        key="commercial_evening",
        label="商业综合体负荷（晚间高峰型，需量协同典型）",
        description="10:00–22:00 商业与空调负荷较高，18:00–21:00 达日内峰值约 920–960 kW，凌晨低谷约 145–170 kW；谷充需防范抬高月度最大需量。",
        workday_24h_kw=(
            # 00–05
            160.0, 150.0, 145.0, 145.0, 150.0, 170.0,
            # 06–11
            220.0, 300.0, 420.0, 520.0, 620.0, 700.0,
            # 12–17
            760.0, 740.0, 720.0, 740.0, 780.0, 840.0,
            # 18–23
            920.0, 960.0, 940.0, 860.0, 640.0, 320.0,
        ),
        weekend_24h_kw=(
            # 00–05
            150.0, 140.0, 135.0, 135.0, 140.0, 150.0,
            # 06–11
            180.0, 240.0, 360.0, 480.0, 600.0, 720.0,
            # 12–17
            800.0, 780.0, 760.0, 780.0, 820.0, 880.0,
            # 18–23
            940.0, 980.0, 950.0, 880.0, 700.0, 380.0,
        ),
    ),
}

_COLUMN_ALIASES_LOAD = {
    "load_kw": ["load_kw", "负荷(kW)", "负荷（kW）", "负荷功率(kW)", "负荷功率", "负荷", "功率(kW)", "power_kw"],
}
_COLUMN_ALIASES_TYPICAL = {
    "hour": ["hour", "小时", "时刻", "时点"],
    "workday_kw": ["workday_kw", "工作日负荷(kW)", "工作日负荷（kW）", "工作日负荷", "workday", "工作日"],
    "weekend_kw": ["weekend_kw", "周末负荷(kW)", "周末负荷（kW）", "周末负荷", "weekend", "周末"],
}


def get_load_preset(key: str) -> LoadPreset:
    """按 key 获取内置负荷模板，不存在时给出中文可选列表错误。"""
    preset = LOAD_PRESETS.get(str(key))
    if preset is None:
        raise ConfigValidationError(f"未知内置负荷模板 {key!r}，可选：{list(LOAD_PRESETS.keys())}")
    return preset


def load_series_description(load_cfg: LoadConfig) -> str:
    """返回当前负荷来源的可读中文说明（含演示数据标注）。"""
    if not load_cfg.enabled:
        return "未接入企业负荷曲线（默认不考虑负荷消纳约束与需量电费）"
    if load_cfg.source_type == "preset":
        return get_load_preset(load_cfg.preset_key).source_note
    if load_cfg.source_type == "typical_24h":
        return load_cfg.source_note or "用户自定义典型日负荷（演示数据或用户提供数据）"
    return load_cfg.source_note or "用户导入全年逐时负荷数据"


def build_load_series(
    load_cfg: LoadConfig,
    tariff_index: pd.DatetimeIndex | None = None,
    interval_minutes: int = 60,
    calendar_year: int = 2025,
) -> pd.Series | None:
    """根据负荷配置与时间轴生成对齐的企业原始负荷序列（kW）。

    - ``preset`` / ``typical_24h``：按日期星期属性取工作日或周末 24 点功率，小时内分段恒定功率（15/30/60 分钟步长严格成立）。
    - ``annual_hourly``：长度为 8760（平年）或 8784（闰年）的小时功率序列，在小时内部按等功率延展到更细的仿真步长。
    """
    if not load_cfg.enabled:
        return None
    if interval_minutes not in {15, 30, 60}:
        raise ConfigValidationError(f"interval_minutes 须为 15/30/60，收到 {interval_minutes}")
    if tariff_index is None:
        n_hours_year = 8784 if calendar.isleap(int(calendar_year)) else 8760
        tariff_index = pd.date_range(
            start=f"{int(calendar_year)}-01-01 00:00:00",
            periods=n_hours_year * (60 // interval_minutes),
            freq=f"{interval_minutes}min",
        )

    if load_cfg.source_type in {"preset", "typical_24h"}:
        if load_cfg.source_type == "preset":
            preset = get_load_preset(load_cfg.preset_key)
            wd = np.asarray(preset.workday_24h_kw, dtype=float)
            we = np.asarray(preset.weekend_24h_kw, dtype=float)
        else:
            wd = np.asarray(load_cfg.workday_24h_kw, dtype=float)
            we = np.asarray(load_cfg.weekend_24h_kw, dtype=float)
            if len(wd) != 24 or len(we) != 24:
                raise ConfigValidationError("典型日负荷的工作日和周末序列均须恰好 24 个功率点")

        is_weekend = (np.asarray(tariff_index.dayofweek) >= 5)
        hours = np.asarray(tariff_index.hour)
        kw = np.where(is_weekend, we[hours], wd[hours]).astype(float)
        return pd.Series(kw, index=tariff_index, name="load_kw", dtype=float)

    # annual_hourly：长度必须严格等于该日历年总小时数
    expected_hours = 8784 if calendar.isleap(int(calendar_year)) else 8760
    ann = np.asarray(load_cfg.annual_hourly_kw, dtype=float)
    if len(ann) != expected_hours:
        raise ConfigValidationError(
            f"全年负荷序列长度 {len(ann)} 与仿真年份 {calendar_year} 的小时数 {expected_hours} 不一致"
        )
    if len(tariff_index) != expected_hours * (60 // interval_minutes):
        # 预览某一天的短窗口索引时，按当天是第几天切出对应的 24 小时片段
        day_start = tariff_index[0].normalize()
        day_offset = (day_start - pd.Timestamp(f"{calendar_year}-01-01")).days
        hours_per_step = 60 // interval_minutes
        start_step = day_offset * 24 * hours_per_step
        end_step = start_step + len(tariff_index)
        if day_offset < 0 or end_step > expected_hours * hours_per_step:
            raise ConfigValidationError("负荷预览时间轴超出配置仿真年份范围")
        full_repeated = np.repeat(ann, hours_per_step)
        kw = full_repeated[start_step:end_step].astype(float)
        return pd.Series(kw, index=tariff_index, name="load_kw", dtype=float)

    full_repeated = np.repeat(ann, 60 // interval_minutes).astype(float)
    return pd.Series(full_repeated, index=tariff_index, name="load_kw", dtype=float)


def typical_load_to_dataframe(workday_24h_kw: tuple[float, ...] | list[float], weekend_24h_kw: tuple[float, ...] | list[float]) -> pd.DataFrame:
    """构造 24 行典型负荷编辑表（英文内部列名，界面与导出时再转中文）。"""
    return pd.DataFrame(
        {
            "hour": list(range(24)),
            "workday_kw": [float(v) for v in workday_24h_kw],
            "weekend_kw": [float(v) for v in weekend_24h_kw],
        }
    )


def _read_csv_bytes(data: bytes) -> pd.DataFrame:
    if not data or not data.strip():
        raise ConfigValidationError("上传的 CSV 文件为空")
    last_err: Exception | None = None
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            text = data.decode(enc)
            df = pd.read_csv(pd.io.common.StringIO(text))
            if df.empty:
                raise ConfigValidationError("CSV 中没有数据行")
            return df
        except UnicodeDecodeError as exc:
            last_err = exc
            continue
    raise ConfigValidationError("CSV 编码无法识别（请使用 UTF-8 或 GBK 编码保存）") from last_err


def _resolve_column(df: pd.DataFrame, aliases: list[str], label: str) -> str:
    cleaned = {str(c).strip(): c for c in df.columns}
    for alias in aliases:
        if alias in cleaned:
            return cleaned[alias]
    raise ConfigValidationError(f"CSV 缺少{label}列（可识别列名：{', '.join(aliases)}）")


def typical_load_from_dataframe(df: pd.DataFrame) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """把 24 行典型负荷表校验并转换为 (工作日24元组, 周末24元组)，支持按 hour 列重排顺序。"""
    if df is None or len(df) == 0:
        raise ConfigValidationError("典型负荷表为空")
    try:
        wd_col = _resolve_column(df, _COLUMN_ALIASES_TYPICAL["workday_kw"], "工作日负荷")
        we_col = _resolve_column(df, _COLUMN_ALIASES_TYPICAL["weekend_kw"], "周末负荷")
        hour_col = None
        for alias in _COLUMN_ALIASES_TYPICAL["hour"]:
            matched = [c for c in df.columns if str(c).strip() == alias]
            if matched:
                hour_col = matched[0]
                break
    except ConfigValidationError:
        raise

    try:
        wd = pd.to_numeric(df[wd_col], errors="raise").to_numpy(dtype=float)
        we = pd.to_numeric(df[we_col], errors="raise").to_numpy(dtype=float)
    except Exception as exc:
        raise ConfigValidationError(f"负荷列包含非数值内容：{exc}") from exc
    if len(df) != 24:
        raise ConfigValidationError(f"典型负荷表须恰好包含 24 行（0–23 时），当前为 {len(df)} 行")

    if hour_col is not None and not df[hour_col].isna().all():
        try:
            hours = pd.to_numeric(df[hour_col], errors="raise").to_numpy(dtype=float)
        except Exception as exc:
            raise ConfigValidationError("小时列必须为 0–23 的整数") from exc
        if not np.all(np.isfinite(hours)) or sorted(hours.tolist()) != list(range(24)):
            raise ConfigValidationError("小时列必须恰好包含 0 到 23 且不重复")
        order = np.argsort(hours)
        wd = wd[order]
        we = we[order]

    for name, arr in (("工作日负荷", wd), ("周末负荷", we)):
        if not np.all(np.isfinite(arr)):
            raise ConfigValidationError(f"{name}存在空值或非有限数值")
        if np.any(arr < 0):
            raise ConfigValidationError(f"{name}存在负值，负荷功率须 ≥ 0 kW")
    return tuple(float(v) for v in wd), tuple(float(v) for v in we)


def typical_load_to_csv_bytes(workday_24h_kw: tuple[float, ...], weekend_24h_kw: tuple[float, ...]) -> bytes:
    """导出 24 点典型负荷 CSV（UTF-8 BOM，中文列头，Excel 直接双击不乱码）。"""
    wd, we = typical_load_from_dataframe(typical_load_to_dataframe(workday_24h_kw, weekend_24h_kw))
    df = pd.DataFrame({"小时": list(range(24)), "工作日负荷(kW)": wd, "周末负荷(kW)": we})
    return df.to_csv(index=False).encode("utf-8-sig")


def typical_load_from_csv_bytes(data: bytes) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """从 CSV 字节解析 24 点典型工作日/周末负荷曲线。"""
    df = _read_csv_bytes(data)
    return typical_load_from_dataframe(df)


def annual_load_from_csv_bytes(data: bytes, expected_hours: int) -> tuple[float, ...]:
    """从 CSV 字节解析全年逐小时负荷（平年 8760 / 闰年 8784 行），忽略可选的时间戳列。

    时间对齐约定：CSV 行顺序即 1 月 1 日 00:00 起按小时顺序排列；若含时间戳列，额外校验首末行时间间隔。
    """
    df = _read_csv_bytes(data)
    col = _resolve_column(df, _COLUMN_ALIASES_LOAD["load_kw"], "负荷功率")
    series = df[col]
    if len(series) != expected_hours:
        raise ConfigValidationError(
            f"全年负荷 CSV 须包含 {expected_hours} 行小时数据（平年 8760、闰年 8784），当前为 {len(series)} 行"
        )
    try:
        arr = pd.to_numeric(series, errors="raise").to_numpy(dtype=float)
    except Exception as exc:
        raise ConfigValidationError(f"负荷列包含非数值内容：{exc}") from exc
    if not np.all(np.isfinite(arr)):
        raise ConfigValidationError("负荷列存在空值、NaN 或无穷大")
    if np.any(arr < 0):
        bad_row = int(np.argmax(arr < 0)) + 1
        raise ConfigValidationError(f"负荷列第 {bad_row} 行存在负值；关口用电负荷须 ≥ 0（含光伏请先折算净负荷）")

    ts_cols = [c for c in df.columns if str(c).strip() in {"timestamp", "时间", "时间戳", "datetime", "日期时间"}]
    if ts_cols:
        ts = pd.DatetimeIndex(pd.to_datetime(df[ts_cols[0]], errors="coerce"))
        if ts.isna().any():
            raise ConfigValidationError("时间戳列存在无法解析的时间格式，请使用 'YYYY-MM-DD HH:MM:SS'")
        actual_offset = (ts - ts[0]).total_seconds() / 3600.0
        expected_offset = np.arange(expected_hours, dtype=float)
        if not np.allclose(actual_offset, expected_offset, atol=1e-6):
            # 只要首行对应当年 1 月 1 日 00:00 且逐小时连续即可（年份可与仿真年份不同，按行顺序对齐）
            year = int(ts[0].year)
            ref_index = pd.date_range(f"{year}-01-01 00:00", periods=expected_hours, freq="h")
            if not ((ts - ref_index) == pd.Timedelta(0)).all():
                raise ConfigValidationError("时间戳列不是从 1 月 1 日 00:00 开始的连续逐小时序列")
    return tuple(float(v) for v in arr)


def build_monthly_demand_table(intervals: pd.DataFrame, demand_price_yuan_per_kw_month: float) -> pd.DataFrame:
    """根据某运行年逐时明细计算月度最大需量对账表（kW 与 元/月）。

    - ``baseline_max_demand_kw``：不配储能时当月 ``max(load_kw)``；
    - ``storage_max_demand_kw``：配储能后当月 ``max(net_load_kw)``（其中 ``net_load_kw = load_kw + 充电功率 - 放电功率``）；
    - ``peak_reduction_kw``：基线最大需量 − 储能后最大需量（削峰为正值）；
    - ``demand_savings_yuan``：``(基线最大需量 - 储能后最大需量) × 需量电价``（若谷充抬高最大需量则为负值）。
    """
    required = {"load_kw", "charge_power_kw", "discharge_power_kw"}
    missing = required - set(intervals.columns)
    if missing:
        raise ConfigValidationError(f"月度需量对账缺少明细列：{sorted(missing)}（需先开启负荷曲线）")

    df = intervals.copy()
    if not isinstance(df.index, pd.DatetimeIndex):
        raise ConfigValidationError("intervals 索引必须是 DatetimeIndex")
    net_col = (
        df["net_load_kw"]
        if "net_load_kw" in df.columns
        else df["load_kw"] + df["charge_power_kw"] - df["discharge_power_kw"]
    )
    work = pd.DataFrame(
        {
            "month": df.index.month,
            "baseline": df["load_kw"].astype(float),
            "actual": net_col.astype(float),
        }
    )
    price = float(demand_price_yuan_per_kw_month)
    rows: list[dict[str, float | int]] = []
    for month, grp in work.groupby("month"):
        b_max = float(grp["baseline"].max())
        a_max = float(max(0.0, grp["actual"].max()))
        rows.append(
            {
                "month": int(month),
                "baseline_max_demand_kw": b_max,
                "storage_max_demand_kw": a_max,
                "peak_reduction_kw": b_max - a_max,
                "demand_savings_yuan": (b_max - a_max) * price,
            }
        )
    return pd.DataFrame(rows).sort_values("month").reset_index(drop=True)


def build_demo_annual_hourly(
    preset_key: str,
    calendar_year: int = 2025,
    interval_minutes: int = 60,
) -> tuple[tuple[float, ...], str]:
    """由内置典型日模板确定性展开全年负荷序列（叠加固定季节系数），返回 ``(序列, 来源说明)``。

    明确属于**演示数据**（非任何企业实测负荷）：每个自然日按工作日/周末取对应 24 点模板，
    再乘以确定性季节系数 ``1 + 0.18 * exp(-((month - 7.5) / 1.6)^2)`` 模拟夏季空调负荷抬升。
    """
    from .models import ConfigValidationError

    if interval_minutes <= 0 or 60 % int(interval_minutes) != 0:
        raise ConfigValidationError("interval_minutes 必须是 60 的正整数因子（如 15、30、60）。")
    preset = get_load_preset(preset_key)
    step_minutes = int(interval_minutes)
    idx = pd.date_range(
        start=f"{int(calendar_year)}-01-01 00:00:00",
        end=f"{int(calendar_year) + 1}-01-01 00:00:00",
        freq=f"{step_minutes}min",
        inclusive="left",
    )
    wd = np.asarray(preset.workday_24h_kw, dtype=float)
    we = np.asarray(preset.weekend_24h_kw, dtype=float)
    hours = np.asarray(idx.hour, dtype=int)
    dow = np.asarray(idx.dayofweek, dtype=int)
    base = np.where(dow >= 5, we[hours], wd[hours])
    months = np.asarray(idx.month, dtype=float)
    seasonal = 1.0 + 0.18 * np.exp(-((months - 7.5) / 1.6) ** 2)
    series = np.round(base * seasonal, 4)
    note = (
        f"演示数据：由{preset.label}模板确定性展开并叠加夏季空调季节系数生成（非实测，{int(calendar_year)}年）"
    )
    return tuple(float(x) for x in series), note
