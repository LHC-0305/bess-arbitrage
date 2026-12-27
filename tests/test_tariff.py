"""分时电价展开、时段解析、覆盖诊断与价差缩放测试。"""

import pandas as pd
import pytest

from bess_arbitrage._parse import format_hhmm, parse_days, parse_hhmm, parse_months
from bess_arbitrage.exceptions import TariffValidationError
from bess_arbitrage.models import TariffRule
from bess_arbitrage.tariff import (
    PRESET_TARIFFS,
    build_price_series,
    dataframe_to_rules,
    rules_from_csv_bytes,
    rules_to_csv_bytes,
    rules_to_dataframe,
    scale_price_spread,
    valley_reference_price,
)


def test_parse_hhmm_and_format():
    assert parse_hhmm("00:00") == 0
    assert parse_hhmm("23:30") == 1410
    assert parse_hhmm("24:00", is_end=True) == 1440
    assert format_hhmm(1440) == "24:00"
    with pytest.raises(ValueError):
        parse_hhmm("24:00", is_end=False)
    with pytest.raises(ValueError):
        parse_hhmm("08:60")
    with pytest.raises(ValueError):
        parse_hhmm("8点")


def test_parse_months_variants_and_errors():
    assert parse_months("all") == frozenset(range(1, 13))
    assert parse_months("1,2,12") == frozenset({1, 2, 12})
    assert parse_months("6-8，12") == frozenset({6, 7, 8, 12})
    with pytest.raises(ValueError):
        parse_months("13")
    with pytest.raises(ValueError):
        parse_months("9-6")


def test_parse_days_variants_and_errors():
    assert parse_days("workday") == frozenset({1, 2, 3, 4, 5})
    assert parse_days("周末") == frozenset({6, 7})
    assert parse_days("1-5") == frozenset({1, 2, 3, 4, 5})
    with pytest.raises(ValueError):
        parse_days("8")
    with pytest.raises(ValueError):
        parse_days("0")


def test_tariff_rule_time_canonicalization_and_same_time_rejected():
    r = TariffRule("谷", "23:00", "00:00", 0.3)
    assert r.end == "00:00"
    with pytest.raises(TariffValidationError):
        TariffRule("谷", "08:00", "08:00", 0.3)
    with pytest.raises(TariffValidationError):
        TariffRule("", "00:00", "06:00", 0.3)


def test_cross_midnight_expansion_hours_and_labels():
    rules = [
        TariffRule("谷", "23:00", "07:00", 0.35),
        TariffRule("其他", "07:00", "23:00", 0.7),
    ]
    df = build_price_series(rules, calendar_year=2025, interval_minutes=60)
    assert len(df) == 8760
    jan1 = df.loc["2025-01-01"]
    assert jan1.loc["2025-01-01 06:00", "period_type"] == "谷"
    assert jan1.loc["2025-01-01 07:00", "period_type"] == "其他"
    assert jan1.loc["2025-01-01 23:00", "period_type"] == "谷"
    assert jan1.loc["2025-01-01 00:00", "period_type"] == "谷"
    assert (jan1["period_type"] == "谷").sum() == 8

    # 22:00 到次日 00:00 只覆盖 22:00 与 23:00 两个小时
    df2 = build_price_series(
        [TariffRule("谷", "22:00", "00:00", 0.3), TariffRule("平", "00:00", "22:00", 0.8)],
        calendar_year=2025,
    )
    assert (df2["period_type"] == "谷").sum() == 2 * 365
    assert df2.loc["2025-03-01 23:00", "period_type"] == "谷"
    assert df2.loc["2025-03-02 00:00", "period_type"] == "平"


def test_gap_detection_reports_uncovered_timestamps():
    # 只覆盖 00:00–12:00，缺少 12:00–24:00
    with pytest.raises(TariffValidationError, match="未被任何规则覆盖") as exc_info:
        build_price_series([TariffRule("谷", "00:00", "12:00", 0.3)], calendar_year=2025)
    assert "2025-01-01 12:00:00" in str(exc_info.value)


def test_overlap_detection_names_conflicting_rules():
    rules = [
        TariffRule("谷", "00:00", "08:00", 0.3),
        TariffRule("峰", "07:00", "20:00", 1.0),  # 与规则1在 07:00–08:00 重叠
        TariffRule("平", "20:00", "24:00", 0.6),  # 仍漏掉 08:00 之前的部分？这里补上 08–20 已覆盖，平 20-24 全覆盖剩余
        TariffRule("平", "23:00", "24:00", 0.5),
    ]
    # 23:00–24:00 也被规则 2/4 重叠，保证报错含具体命中规则编号
    with pytest.raises(TariffValidationError, match="重复覆盖") as exc_info:
        build_price_series(rules, calendar_year=2025)
    msg = str(exc_info.value)
    assert "首个冲突时刻" in msg
    assert "第1条" in msg and "第2条" in msg


def test_month_filter_and_weekend_partition():
    rules = [
        TariffRule("谷", "00:00", "24:00", 0.4, months="1-6"),
        TariffRule("峰", "00:00", "24:00", 0.9, months="7-12"),
    ]
    df = build_price_series(rules, calendar_year=2025)
    assert (df.loc["2025-06-30", "price"] == 0.4).all()
    assert (df.loc["2025-07-01", "price"] == 0.9).all()
    assert (df["price"] == 0.9).sum() == 184 * 24  # 7-12 月共 184 天

    for preset in PRESET_TARIFFS.values():
        ts = build_price_series(preset.rules, 2025, 60)
        assert len(ts) == 8760
        assert preset.is_official is False
        assert preset.source_note  # 来源说明非空


def test_half_hour_boundary_requires_smaller_step():
    rules = [
        TariffRule("谷", "00:00", "10:30", 0.3),
        TariffRule("峰", "10:30", "24:00", 0.9),
    ]
    with pytest.raises(TariffValidationError, match="步长"):
        build_price_series(rules, interval_minutes=60)
    df30 = build_price_series(rules, interval_minutes=30)
    assert len(df30) == 17520
    assert df30.loc["2025-01-01 10:00", "period_type"] == "谷"
    assert df30.loc["2025-01-01 10:30", "period_type"] == "峰"


def test_scale_price_spread_properties():
    rules = [TariffRule("谷", "00:00", "08:00", 0.4), TariffRule("峰", "08:00", "24:00", 1.0)]
    df = build_price_series(rules, calendar_year=2025)
    ref = valley_reference_price(df)
    assert ref == pytest.approx(0.4)

    p1 = scale_price_spread(df, 1.0)
    assert (p1 == df["price"]).all()

    p2 = scale_price_spread(df, 2.0)
    valley_p2 = p2.loc[df["period_type"] == "谷"]
    assert valley_p2.mean() == pytest.approx(ref)  # 谷段均价不变
    peak_p2 = p2.loc[df["period_type"] == "峰"].iloc[0]
    assert peak_p2 == pytest.approx(ref + 2.0 * (1.0 - ref))  # 溢价翻倍

    p0 = scale_price_spread(df, 0.0)
    assert (abs(p0 - ref) < 1e-12).all()
    with pytest.raises(ValueError):
        scale_price_spread(df, -0.1)


def test_dataframe_to_rules_handles_blank_and_partial_rows():
    df = pd.DataFrame(
        [
            {"period_type": "谷", "start": "00:00", "end": "08:00", "price": 0.3, "months": None, "days": None},
            {"period_type": None, "start": None, "end": None, "price": None, "months": None, "days": None},
        ]
    )
    rules = dataframe_to_rules(df)
    assert len(rules) == 1
    assert rules[0].months == "all"

    bad = pd.DataFrame([{"period_type": "谷", "start": "00:00", "end": "08:00", "price": None}])
    with pytest.raises(TariffValidationError, match="第 1 行"):
        dataframe_to_rules(bad)


def test_csv_round_trip_and_gbk_support():
    rules = PRESET_TARIFFS["weekday_weekend_diff"].rules
    b = rules_to_csv_bytes(rules)
    assert b.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    parsed = rules_from_csv_bytes(b)
    assert parsed == rules

    # 模拟 Excel 在中文 Windows 上另存为 GBK 编码
    df_cn = rules_to_dataframe(rules).rename(
        columns={"period_type": "时段类型", "start": "开始时间", "end": "结束时间", "price": "电价", "months": "月份", "days": "星期"}
    )
    gbk_bytes = df_cn.to_csv(index=False).encode("gbk")
    parsed_gbk = rules_from_csv_bytes(gbk_bytes)
    assert parsed_gbk == rules
