"""官方分时电价政策库（policy_tariffs.py）单元测试。

真实性与精度保障：
1. 校验各省文号、来源 URL（gov.cn 官方域名）、浮动系数与关键时刻点时段归属；
2. 对全年每一分钟（60 或 30 分钟步长）验证 ``build_price_series`` 与独立网格真值完全一致，绝无重叠或空档；
3. 山东官方年度小时上限、广东官方电价表（712号文附表）交叉验算、江苏 19:30 半点边界精确落格；
4. 验证浙江仅收录现行 112号（2024年 21号已废止，不得混入默认政策库）。
"""

from __future__ import annotations

from functools import lru_cache

import pytest

from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.policy_tariffs import (
    OFFICIAL_POLICIES,
    build_policy_rules,
    build_policy_type_grid,
    get_official_policy,
    list_official_policies,
    policy_annual_hours,
    policy_to_config,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import build_price_series


def _period_at(policy_key: str, month: int, hhmm: str) -> str:
    rules = build_policy_rules(policy_key)
    from bess_arbitrage.tariff import build_price_series

    df = build_price_series(rules, calendar_year=2025, interval_minutes=30)
    day = "2025-07-15" if month == 7 else f"2025-{month:02d}-15"
    ts = f"{day} {hhmm}"
    return str(df.loc[ts, "period_type"])


@lru_cache(maxsize=4)
def _cached_policy_sim(policy_key: str, scenario: str):
    cfg = policy_to_config(policy_key, build_combo_config(scenario))
    return cfg, simulate_project(cfg, keep_hourly=True)


def test_policy_library_registry_and_metadata() -> None:
    policies = list_official_policies()
    assert len(policies) == 4
    assert set(p.key for p in policies) == set(OFFICIAL_POLICIES)
    for p in policies:
        assert "〔" in p.document_number and "〕" in p.document_number
        assert p.effective_date
        if p.key == "js_2024_574":
            # 江苏 574+552 组合比例自 2025-06-01 被 426 号新比例取代，仅作历史对照预设
            assert (
                "历史" in p.validity_status
                and "2025-05-31" in p.validity_status
                and "426号" in p.validity_status
            )
        else:
            assert "现行有效" in p.validity_status
        assert len(p.source_urls) >= 2
        for u in p.source_urls:
            assert u.startswith(("http://", "https://"))
        assert len(p.simplifications_note) >= 10
        # 所有来源链接中至少一条 gov.cn 官方域名（江浙粤鲁发改委/政府站）
        assert any("gov.cn" in u for u in p.source_urls)


def test_zhejiang_uses_current_112_not_abolished_21() -> None:
    zj = get_official_policy("zj_2026_112")
    assert zj.document_number == "浙发改价格〔2026〕112号"
    assert "21号" not in zj.document_number
    assert "21号" in zj.reference_checks["abolished_document"]
    assert all("21号" not in p.document_number for p in list_official_policies())
    assert zj.ratios == {"尖峰": 2.05, "峰": 1.85, "平": 1.0, "谷": 0.4, "深谷": 0.2}


def test_unknown_policy_key_raises_keyerror() -> None:
    with pytest.raises(KeyError):
        get_official_policy("not_exist_province")


@pytest.mark.parametrize("key", list(OFFICIAL_POLICIES.keys()))
def test_full_year_price_series_matches_ground_truth_grid(key: str) -> None:
    pol = get_official_policy(key)
    grids = build_policy_type_grid(pol)
    rules = build_policy_rules(key)
    df = build_price_series(rules, calendar_year=2025, interval_minutes=pol.slot_minutes)
    expected_rows = int(8760 * 60 / pol.slot_minutes)
    assert len(df) == expected_rows
    for t, row in df.iterrows():
        slot_idx = (t.hour * 60 + t.minute) // pol.slot_minutes
        assert row["period_type"] == grids[t.month][slot_idx][0]
        expected_price = round(0.60 * grids[t.month][slot_idx][1] + 0.10, 6)
        assert abs(row["price"] - expected_price) < 1e-6

    hours = policy_annual_hours(key, calendar_year=2025)
    assert hours["合计"] == pytest.approx(8760.0, abs=1e-9)


def test_price_formula_b_float_k_plus_c_fixed() -> None:
    b_val, c_val = 0.62, 0.13
    for key, pol in OFFICIAL_POLICIES.items():
        rules = build_policy_rules(
            key, floating_base_yuan_per_kwh=b_val, fixed_component_yuan_per_kwh=c_val
        )
        for r in rules:
            k = pol.ratios[r.period_type]
            assert r.price == pytest.approx(round(b_val * k + c_val, 6), abs=1e-12)


def test_shandong_2026_hours_limits_and_spot_windows() -> None:
    pol = get_official_policy("sd_2026_68")
    assert pol.ratios == {"尖峰": 2.0, "峰": 1.7, "平": 1.0, "谷": 0.3, "深谷": 0.1}
    hours = policy_annual_hours("sd_2026_68", calendar_year=2025)
    # 精确年度小时手算：尖峰 = 90天×3h + 122天×5h + 62天×5h + 91天×3h = 270+610+310+273 = 1463h
    assert hours["尖峰"] == pytest.approx(1463.0)
    # 深谷 = 90天×3h + 122天×4h + 91天×3h = 270+488+273 = 1031h
    assert hours["深谷"] == pytest.approx(1031.0)
    limits = pol.reference_checks["annual_hour_limits"]
    assert hours["谷"] + hours["深谷"] <= limits["谷含深谷"]
    assert hours["峰"] + hours["尖峰"] <= limits["峰含尖峰"]
    assert hours["尖峰"] <= limits["尖峰"]
    assert hours["深谷"] <= limits["深谷"]

    # 时段点检：冬季（1月）、春季（4月）、夏季（7月）、秋季（10月）
    assert _period_at("sd_2026_68", 1, "11:30") == "深谷"
    assert _period_at("sd_2026_68", 1, "10:30") == "谷"
    assert _period_at("sd_2026_68", 1, "17:00") == "尖峰"
    assert _period_at("sd_2026_68", 1, "19:30") == "峰"
    assert _period_at("sd_2026_68", 1, "08:00") == "峰"
    assert _period_at("sd_2026_68", 4, "12:00") == "深谷"
    assert _period_at("sd_2026_68", 4, "18:00") == "尖峰"
    assert _period_at("sd_2026_68", 4, "22:30") == "峰"
    assert _period_at("sd_2026_68", 7, "11:00") == "平"  # 夏季无深谷
    assert _period_at("sd_2026_68", 7, "02:00") == "谷"
    assert _period_at("sd_2026_68", 7, "18:00") == "尖峰"
    assert _period_at("sd_2026_68", 10, "12:00") == "深谷"
    assert _period_at("sd_2026_68", 10, "19:00") == "尖峰"


def test_zhejiang_seasonal_spot_windows() -> None:
    assert _period_at("zj_2026_112", 3, "11:30") == "谷"
    assert _period_at("zj_2026_112", 3, "12:30") == "谷"
    assert _period_at("zj_2026_112", 3, "14:30") == "平"
    assert _period_at("zj_2026_112", 3, "17:00") == "峰"
    assert _period_at("zj_2026_112", 3, "20:00") == "峰"  # 春季无尖峰
    assert _period_at("zj_2026_112", 1, "16:30") == "峰"
    assert _period_at("zj_2026_112", 1, "18:30") == "尖峰"
    assert _period_at("zj_2026_112", 1, "21:30") == "尖峰"
    assert _period_at("zj_2026_112", 1, "22:30") == "峰"
    assert _period_at("zj_2026_112", 1, "23:30") == "平"
    assert _period_at("zj_2026_112", 1, "08:00") == "平"


def test_guangdong_ratios_spot_windows_and_official_712_crosscheck() -> None:
    pol = get_official_policy("gd_2021_331")
    assert pol.ratios == {"尖峰": 2.125, "峰": 1.7, "平": 1.0, "谷": 0.38}
    hours = policy_annual_hours("gd_2021_331")
    # 7–9 月共 92 天，每天尖峰 3h -> 276h 尖峰
    assert hours["尖峰"] == pytest.approx(276.0)

    # 7月尖峰替换峰段，3月无固定尖峰
    assert _period_at("gd_2021_331", 7, "11:30") == "尖峰"
    assert _period_at("gd_2021_331", 7, "15:30") == "尖峰"
    assert _period_at("gd_2021_331", 7, "12:30") == "平"
    assert _period_at("gd_2021_331", 7, "10:30") == "峰"
    assert _period_at("gd_2021_331", 7, "18:00") == "峰"
    assert _period_at("gd_2021_331", 7, "05:00") == "谷"
    assert _period_at("gd_2021_331", 3, "11:30") == "峰"

    # 粤发改价格函〔2025〕712号附表基数 0.453 元/kWh 官方电价交叉印证（误差来自官方四舍五入到分后四位）
    base = 0.453
    official = pol.reference_checks["official_prices_yuan"]
    assert abs(base * pol.ratios["尖峰"] - official["尖峰"]) < 1e-4
    assert abs(base * pol.ratios["峰"] - official["峰"]) < 1e-4
    assert abs(base * pol.ratios["平"] - official["平"]) < 1e-4
    assert abs(base * pol.ratios["谷"] - official["谷"]) < 1e-4


def test_jiangsu_half_hour_boundaries_and_peak_to_flat() -> None:
    pol = get_official_policy("js_2024_574")
    assert pol.slot_minutes == 30
    assert pol.ratios["峰"] == pytest.approx(1.7196)
    assert pol.ratios["谷"] == pytest.approx(0.4185)
    assert pol.ratios["尖峰"] == pytest.approx(1.7196 * 1.2)
    assert pol.reference_checks["holiday_deep_valley_ratio"] == pytest.approx(0.4185 * 0.8)

    # 7–8月：14–15尖峰、17–18峰改平、18–19:30峰、19:30–21:30尖峰、21:30–22峰
    assert _period_at("js_2024_574", 7, "09:30") == "峰"
    assert _period_at("js_2024_574", 7, "14:30") == "尖峰"
    assert _period_at("js_2024_574", 7, "16:30") == "平"
    assert _period_at("js_2024_574", 7, "17:30") == "平"  # 574号明文峰改平！
    assert _period_at("js_2024_574", 7, "18:00") == "峰"
    assert _period_at("js_2024_574", 7, "19:00") == "峰"
    assert _period_at("js_2024_574", 7, "19:30") == "尖峰"  # 19:30–21:30 半点边界精确起止！
    assert _period_at("js_2024_574", 7, "21:00") == "尖峰"
    assert _period_at("js_2024_574", 7, "21:30") == "峰"
    assert _period_at("js_2024_574", 7, "22:30") == "平"
    assert _period_at("js_2024_574", 7, "07:30") == "谷"

    # 冬季（12月、1月）18:00–20:00 尖峰
    assert _period_at("js_2024_574", 1, "18:30") == "尖峰"
    assert _period_at("js_2024_574", 1, "19:00") == "尖峰"
    assert _period_at("js_2024_574", 1, "20:30") == "峰"  # 冬季 17–22 峰


@pytest.mark.parametrize(
    ("key", "scenario"),
    [
        ("sd_2026_68", "surplus_export"),
        ("zj_2026_112", "surplus_export"),
        ("gd_2021_331", "daytime_demand"),
        ("js_2024_574", "daytime_demand"),
    ],
)
def test_policy_to_config_runs_lp_and_preserves_non_tariff_params(key: str, scenario: str) -> None:
    base = build_combo_config(scenario)
    pol = get_official_policy(key)
    cfg, res = _cached_policy_sim(key, scenario)
    assert isinstance(cfg, SimulationConfig)
    assert cfg.tariff_is_official is False  # 因含演示基准价参数，不得冒充官方绝对电价
    assert "演示基准参数" in cfg.tariff_source_note
    assert "非官方当月代理购电价" in cfg.tariff_source_note
    assert cfg.project_name.startswith(pol.province)
    pol = get_official_policy(key)
    assert pol.document_number in cfg.tariff_source_note
    assert pol.source_urls[0] in cfg.tariff_source_note
    assert cfg.dispatch.interval_minutes == pol.slot_minutes
    # 电池、负荷、财务参数必须原样保留
    assert cfg.battery == base.battery
    assert cfg.load == base.load
    assert cfg.financial == base.financial
    assert res.metrics["capex_total_yuan"] == pytest.approx(
        base.financial.capex_total_yuan(base.battery.nominal_capacity_kwh)
    )
    assert res.metrics["irr"] is not None and res.metrics["irr"] > 0
    # LP 最优物理能量守恒检查：首年放电 <= 充电且均在合理效率边界
    assert (
        0.0
        < res.metrics["actual_ac_round_trip_efficiency"]
        <= cfg.battery.round_trip_efficiency + 1e-6
    )
