"""v0.4.0 模块单测：月度浮动基数 B_m/C_m、节假日深谷覆盖与停产负荷日历（market_calendar.py）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage import OFFICIAL_POLICIES, policy_to_config, simulate_project
from bess_arbitrage.market_calendar import (
    PriceWindowOverride,
    apply_price_window_overrides,
    apply_shutdown_load_calendar,
    build_monthly_policy_price_series,
    monthly_base_price_csv_template,
    monthly_values_from_table,
    parse_monthly_base_price_table,
    plan_official_holiday_deep_valley,
    replay_market_calendar_simulation,
    run_monthly_policy_calendar_simulation,
    simulate_with_custom_calendar,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.tariff import build_price_series

# ------------------------- 纯表处理与公式一致性（毫秒级） -------------------------


def test_monthly_template_and_csv_roundtrip() -> None:
    raw = monthly_base_price_csv_template()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM 方便 Excel 直接双击不乱码
    df = parse_monthly_base_price_table(raw)
    assert len(df) == 12 and df["月份"].tolist() == list(range(1, 13))
    b, c = monthly_values_from_table(df)
    assert len(b) == 12 and len(c) == 12
    assert all(0.5 < v < 0.7 for v in b)
    # 英文短列名兼容
    df_en = df.rename(columns={"月份": "month", "参与浮动基数B(元/kWh)": "B", "不参与浮动固定分量C(元/kWh)": "C"})
    df_back = parse_monthly_base_price_table(df_en.to_csv(index=False))
    assert df_back["参与浮动基数B(元/kWh)"].tolist() == df["参与浮动基数B(元/kWh)"].tolist()


def test_monthly_table_validation_errors() -> None:
    base = parse_monthly_base_price_table(monthly_base_price_csv_template())
    with pytest.raises(ValueError, match="月份列必须恰好完整包含"):
        parse_monthly_base_price_table(base.iloc[:-1])
    bad_dup = base.copy()
    bad_dup.loc[1, "月份"] = 1
    with pytest.raises(ValueError):
        parse_monthly_base_price_table(bad_dup)
    bad_b = base.copy()
    bad_b.loc[0, "参与浮动基数B(元/kWh)"] = 0.0
    with pytest.raises(ValueError):
        parse_monthly_base_price_table(bad_b)
    with pytest.raises(ValueError, match="缺少必需列"):
        parse_monthly_base_price_table(pd.DataFrame({"month": list(range(1, 13))}))
    with pytest.raises(ValueError):
        build_monthly_policy_price_series("sd_2026_68", [0.6] * 11, [0.1] * 12)


@pytest.mark.parametrize("pkey", list(OFFICIAL_POLICIES.keys()))
def test_constant_monthly_bc_matches_native_series_exactly(pkey: str) -> None:
    """核心锚定：12 个月 B_m≡B, C_m≡C 时，逐月展开结果与原生 build_price_series 逐元素误差严格为 0。"""
    pol = OFFICIAL_POLICIES[pkey]
    b_c, c_c = 0.60, 0.10
    custom = build_monthly_policy_price_series(pkey, [b_c] * 12, [c_c] * 12, calendar_year=2025)
    native_cfg = policy_to_config(pkey, floating_base_yuan_per_kwh=b_c, fixed_component_yuan_per_kwh=c_c)
    native = build_price_series(native_cfg.tariff_rules, calendar_year=2025, interval_minutes=pol.slot_minutes)
    assert len(custom) == int(8760 * 60 // pol.slot_minutes)
    assert float(np.max(np.abs(custom["price"].to_numpy() - native["price"].to_numpy()))) == 0.0
    assert (custom["period_type"] == native["period_type"]).all()


def test_monthly_formula_hand_check_spot_rows() -> None:
    from bess_arbitrage.policy_tariffs import get_official_policy
    pol = get_official_policy("js_2024_574")
    b_m = [0.50 + 0.02 * m for m in range(1, 13)]
    c_m = [0.08 + 0.005 * m for m in range(1, 13)]
    s = build_monthly_policy_price_series("js_2024_574", b_m, c_m, calendar_year=2025)
    for ts in pd.to_datetime(["2025-01-05 01:00", "2025-01-05 12:00", "2025-07-15 19:00", "2025-12-31 23:30"]):
        row = s.loc[ts]
        m = int(ts.month)
        expected = round(b_m[m - 1] * pol.ratios[row["period_type"]] + c_m[m - 1], 6)
        assert row["price"] == expected


def test_price_window_override_dataclass_validation() -> None:
    with pytest.raises(ValueError):
        PriceWindowOverride("x", (), "11:00", "12:00", price=0.2)
    with pytest.raises(ValueError):
        PriceWindowOverride("x", ("2025-05-01", "2025-05-01"), "11:00", "12:00", price=0.2)
    for bad_d in ("2025/05/01", "2025-5-1", "not-a-date"):
        with pytest.raises(ValueError):
            PriceWindowOverride("x", (bad_d,), "11:00", "12:00", price=0.2)
    with pytest.raises(ValueError):
        PriceWindowOverride("x", ("2025-05-01",), "12:00", "11:00", price=0.2)
    with pytest.raises(ValueError):
        PriceWindowOverride("x", ("2025-05-01",), "23:00", "02:00", price=0.2)
    with pytest.raises(ValueError):
        PriceWindowOverride("x", ("2025-05-01",), "11:00", "12:00")  # 两个价格参数都没给
    with pytest.raises(ValueError):
        PriceWindowOverride("x", ("2025-05-01",), "11:00", "12:00", ratio=0.2, price=0.5)  # 两个都给了


def test_apply_overrides_half_open_adjacent_and_overlap_guard() -> None:
    base = build_monthly_policy_price_series("js_2024_574", [0.6] * 12, [0.1] * 12, calendar_year=2025)
    o1 = PriceWindowOverride("上午段", ("2025-05-01",), "11:00", "13:00", price=0.15)
    o2 = PriceWindowOverride("下午段", ("2025-05-01",), "13:00", "15:00", price=0.12)
    out, audit = apply_price_window_overrides(base, [o1, o2], interval_minutes=30)
    # 相邻半开区间 [11,13) 与 [13,15) 不重叠，应成功；各自 4 个半点槽 = 2 小时
    assert len(audit) == 2
    assert float(audit["覆盖小时数(h)"].sum()) == pytest.approx(4.0)
    assert out.loc["2025-05-01 12:30", "price"] == pytest.approx(0.15)
    assert out.loc["2025-05-01 13:00", "price"] == pytest.approx(0.12)
    assert out.loc["2025-05-01 14:30", "price"] == pytest.approx(0.12)
    assert out.loc["2025-05-01 15:00", "price"] != 0.12
    assert out.loc["2025-05-01 12:30", "period_type"] == "深谷"
    # 原对象未被原地修改
    assert base.loc["2025-05-01 12:30", "price"] != pytest.approx(0.15)

    # 部分重叠必须抛错
    with pytest.raises(ValueError, match="重叠冲突"):
        apply_price_window_overrides(base, [o1, PriceWindowOverride("冲突", ("2025-05-01",), "12:30", "14:00", price=0.1)], interval_minutes=30)
    # 非整除网格步长（11:10 在 30min 网格下不对齐）
    with pytest.raises(ValueError, match="整除对齐"):
        apply_price_window_overrides(base, [PriceWindowOverride("偏", ("2025-05-01",), "11:10", "12:00", price=0.2)], interval_minutes=30)
    # 跨年日期拒绝
    with pytest.raises(ValueError, match="不属于代表年份"):
        apply_price_window_overrides(base, [PriceWindowOverride("明年", ("2026-01-01",), "11:00", "12:00", price=0.2)], interval_minutes=30)


def test_plan_official_holiday_rules_for_jiangsu_and_zhejiang() -> None:
    groups = {
        "春节": ["2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31", "2025-02-01", "2025-02-02", "2025-02-03", "2025-02-04"],
        "五一劳动节": [f"2025-05-0{d}" for d in range(1, 6)],
        "国庆节": [f"2025-10-0{d}" for d in range(1, 8)],
    }
    js = plan_official_holiday_deep_valley("js_2024_574", groups)
    assert len(js.applied_dates_df) == 20 and len(js.skipped_dates_df) == 0
    assert all(o.ratio == pytest.approx(0.3348) for o in js.overrides)
    assert all(o.start == "11:00" and o.end == "15:00" for o in js.overrides)

    zj = plan_official_holiday_deep_valley("zj_2026_112", groups)
    # 每组前三天：3+3+3=9 天入选；第 4 天起共 (8-3)+(5-3)+(7-3)=11 天进入跳过审计表
    assert len(zj.applied_dates_df) == 9
    assert len(zj.skipped_dates_df) == 11
    assert "2025-01-31" in set(zj.skipped_dates_df["日期"])
    assert "2025-01-31" not in set(zj.applied_dates_df["日期"])
    assert all("前三天" in str(x) for x in zj.skipped_dates_df["原因"])
    assert all(o.ratio == pytest.approx(0.2) for o in zj.overrides)

    # 短于 3 天的假期输入：全部入选、跳过表为空
    zj_short = plan_official_holiday_deep_valley("zj_2026_112", {"劳动节": ["2025-05-01", "2025-05-02"]})
    assert len(zj_short.applied_dates_df) == 2 and len(zj_short.skipped_dates_df) == 0

    # 非适用假期组、无节假日深谷省份、跨组重复日期均拒绝
    with pytest.raises(ValueError, match="不在政策节假日深谷适用范围"):
        plan_official_holiday_deep_valley("zj_2026_112", {"元旦": ["2025-01-01"]})
    with pytest.raises(ValueError, match="无节假日深谷条款"):
        plan_official_holiday_deep_valley("sd_2026_68", {"春节": ["2025-01-28"]})
    with pytest.raises(ValueError, match="重复分配到多个假期组"):
        plan_official_holiday_deep_valley("js_2024_574", {"春节": ["2025-01-28"], "五一": ["2025-01-28"]})


def test_shutdown_load_calendar_pure_math_and_no_mutation() -> None:
    idx = pd.date_range("2025-01-28 00:00", periods=48, freq="h")
    arr = np.full(48, 500.0)
    arr_copy = arr.copy()
    new_arr, stats = apply_shutdown_load_calendar(arr, idx, ["2025-01-28"], 0.2, interval_minutes=60)
    # 原数组不变（不可变语义）
    assert np.array_equal(arr, arr_copy)
    assert np.all(new_arr[:24] == pytest.approx(100.0))
    assert np.all(new_arr[24:] == 500.0)
    assert stats["shutdown_days_matched"] == 1
    assert stats["shutdown_affected_hours"] == pytest.approx(24.0)
    assert stats["shutdown_load_energy_reduction_kwh"] == pytest.approx((500.0 - 100.0) * 24.0, rel=1e-12)
    with pytest.raises(ValueError):
        apply_shutdown_load_calendar(arr, idx, ["2026-01-28"], 0.2, interval_minutes=60)


# ------------------------- 原生引擎端到端与快照重放（模块级缓存） -------------------------


@pytest.fixture(scope="module")
def js_plain_and_native():
    cfg = policy_to_config("js_2024_574", floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10)
    mc = run_monthly_policy_calendar_simulation(cfg, "js_2024_574", [0.60] * 12, [0.10] * 12, keep_hourly=True)
    nat = simulate_project(cfg, keep_hourly=True, max_workers=2)
    return cfg, mc, nat


def test_constant_calendar_full_simulation_matches_simulate_project(js_plain_and_native) -> None:
    """自定义日历引擎在无覆盖、常数 B/C 时，与原生 simulate_project 财务与物理指标完全一致。"""
    cfg, mc, nat = js_plain_and_native
    m_c, m_n = mc.result.metrics, nat.metrics
    assert m_c["irr"] == pytest.approx(float(m_n["irr"]), rel=1e-12)
    assert m_c["npv_yuan"] == pytest.approx(float(m_n["npv_yuan"]), rel=1e-11)
    assert m_c["first_year_total_gross_benefit_yuan"] == pytest.approx(float(m_n["first_year_total_gross_benefit_yuan"]), rel=1e-12)
    assert mc.summary["added_deep_valley_hours"] == 0.0
    # 首年逐时 price 与 result.base_tariff 完全一致（首年 tariff_escalation 指数为 0）
    assert np.allclose(mc.result.hourly(1)["price"].to_numpy(), mc.final_price_series["price"].to_numpy(), atol=1e-9)


def test_custom_runner_matches_native_with_cycle_life_partial_year() -> None:
    """开启循环寿命截断（部分运行年）时，自定义电价执行器的逐年折算与退役时点与原生引擎一致。"""
    cfg = policy_to_config("js_2024_574", floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10).clone_with(
        battery={"cycle_life": 1200, "enable_cycle_life_limit": True}
    )
    custom_series = build_monthly_policy_price_series("js_2024_574", [0.60] * 12, [0.10] * 12, calendar_year=2025)
    res_c, _ = simulate_with_custom_calendar(cfg, custom_series, keep_hourly=True, max_workers=2)
    res_n = simulate_project(cfg, keep_hourly=True, max_workers=2)
    assert len(res_c.yearly) == len(res_n.yearly)
    assert float(res_c.yearly.iloc[-1]["operating_fraction"]) == pytest.approx(float(res_n.yearly.iloc[-1]["operating_fraction"]), abs=1e-12)
    assert float(res_c.metrics["irr"]) == pytest.approx(float(res_n.metrics["irr"]), rel=1e-12)


def test_zhejiang_end_to_end_holiday_hours_and_replay() -> None:
    base = policy_to_config("zj_2026_112", floating_base_yuan_per_kwh=0.62, fixed_component_yuan_per_kwh=0.08)
    b_m = [0.60 + 0.01 * m for m in range(1, 13)]
    c_m = [0.08] * 12
    hol = {
        "春节": [f"2025-01-{d}" for d in range(28, 32)] + [f"2025-02-0{d}" for d in range(1, 5)],  # 8 天
        "国庆": [f"2025-10-0{d}" for d in range(1, 8)],  # 7 天
    }
    mc = run_monthly_policy_calendar_simulation(base, "zj_2026_112", b_m, c_m, holiday_groups=hol)
    # 两个假期各前三天，共 6 天 × 6 小时 = 36 小时新增深谷
    assert mc.summary["added_deep_valley_hours"] == pytest.approx(36.0)
    assert mc.summary["override_covered_date_count"] == 6
    assert mc.summary["skipped_holiday_date_count"] == 9

    # 第 1 天 10:00 深谷精确为 round(B_1 × 0.2 + C_1, 6)；第 4 天 10:00 保持原电价且标签不为深谷
    expected_d1 = round(b_m[0] * 0.2 + c_m[0], 6)
    assert mc.final_price_series.loc["2025-01-28 10:00", "price"] == pytest.approx(expected_d1)
    assert mc.final_price_series.loc["2025-01-28 10:00", "period_type"] == "深谷"
    base_only = build_monthly_policy_price_series("zj_2026_112", b_m, c_m, calendar_year=2025)
    assert mc.final_price_series.loc["2025-01-31 10:00", "price"] == pytest.approx(
        float(base_only.loc["2025-01-31 10:00", "price"])
    )

    # 快照自包含指纹重放：指标精确一致；篡改参数或更换 base_config 后指纹核验必须拦截
    replayed = replay_market_calendar_simulation(mc.snapshot, base, keep_hourly=False)
    assert replayed.input_fingerprint == mc.input_fingerprint
    assert float(replayed.result.metrics["npv_yuan"]) == pytest.approx(float(mc.result.metrics["npv_yuan"]), rel=1e-12)

    tampered = dict(mc.snapshot)
    tampered["monthly_b"] = [float(x) + 0.01 for x in b_m]
    with pytest.raises(RuntimeError, match="指纹"):
        replay_market_calendar_simulation(tampered, base, keep_hourly=False)


def test_jiangsu_holiday_deep_valley_80h_and_interval_autalign() -> None:
    # 故意传入 interval=60 的基础配置，江苏政策原生步长 30min 应自动对齐
    base = policy_to_config("js_2024_574", floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10).clone_with(
        dispatch={"interval_minutes": 60}
    )
    hol = {
        "春节": [f"2025-01-{d}" for d in range(28, 32)] + [f"2025-02-0{d}" for d in range(1, 5)],
        "五一": [f"2025-05-0{d}" for d in range(1, 6)],
        "国庆": [f"2025-10-0{d}" for d in range(1, 8)],
    }
    mc = run_monthly_policy_calendar_simulation(base, "js_2024_574", [0.58] * 12, [0.09] * 12, holiday_groups=hol)
    assert mc.result.config.dispatch.interval_minutes == 30
    assert mc.summary["static_deep_valley_hours"] == pytest.approx(0.0)
    assert mc.summary["final_deep_valley_hours"] == pytest.approx(80.0)  # (8+5+7) 天 × 4h
    # 手算 2025-02-01（2 月）11:30（江苏节假日深谷 11:00-15:00 内）深谷价格 = round(0.58×0.3348 + 0.09, 6)
    expected_2m = round(0.58 * 0.3348 + 0.09, 6)
    assert mc.final_price_series.loc["2025-02-01 11:30", "price"] == pytest.approx(expected_2m)
    assert mc.final_price_series.loc["2025-02-01 11:30", "period_type"] == "深谷"
    # 10:30 不在节假日深谷时段内，保持常规时段标签
    assert mc.final_price_series.loc["2025-02-01 10:30", "period_type"] != "深谷"


def test_shutdown_calendar_on_factory_load_preserves_zero_export() -> None:
    cfg = build_combo_config("daytime_demand")
    assert cfg.load.enabled and not cfg.load.allow_grid_export
    base_s = build_price_series(cfg.tariff_rules, 2025, cfg.dispatch.interval_minutes)
    sd_dates = tuple([f"2025-01-{d}" for d in range(28, 32)] + [f"2025-02-0{d}" for d in range(1, 5)])
    res_sd, stats = simulate_with_custom_calendar(
        cfg, base_s, shutdown_dates=sd_dates, shutdown_load_factor=0.15, keep_hourly=True, max_workers=2
    )
    assert stats["shutdown_affected_hours"] == pytest.approx(8 * 24.0)
    assert stats["shutdown_load_energy_reduction_kwh"] > 0
    h = res_sd.hourly(1)
    sd_rows = h[h.index.strftime("%Y-%m-%d").isin(sd_dates)]
    # 关口净购电功率 net_load_kw 全程 >= 0（防逆流严格成立，节假日低负荷下 LP 自动压减自用放电）
    assert float(sd_rows["net_load_kw"].min()) >= -1e-6
    # 关停日负荷峰值精确降为原来的 15%（正常日峰值 880 kW -> 132 kW）
    assert float(sd_rows["load_kw"].max()) == pytest.approx(880.0 * 0.15, rel=1e-9)
    # 未关停日期负荷不受影响
    other_max = float(h.loc[~h.index.strftime("%Y-%m-%d").isin(sd_dates), "load_kw"].max())
    assert other_max == pytest.approx(880.0, rel=1e-9)

    # 未开启负荷却传停产日期应报错
    p0 = policy_to_config("sd_2026_68")
    s0 = build_price_series(p0.tariff_rules, 2025, 60)
    with pytest.raises(ValueError, match="未开启负荷"):
        simulate_with_custom_calendar(p0, s0, shutdown_dates=("2025-01-28",))
