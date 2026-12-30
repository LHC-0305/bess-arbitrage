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
    ALL_POLICIES,
    COMPARISON_POLICIES,
    HISTORICAL_POLICIES,
    INDUSTRIAL_315_POLICIES,
    OFFICIAL_POLICIES,
    SINGLE_PART_POLICIES,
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
        if p.key == "js_2025_426":
            assert p.effective_date == "2025-06-01" and "现行有效" in p.validity_status
            assert p.ratios == {"峰": 1.8, "平": 1.0, "谷": 0.35}
            assert "尖峰" not in p.ratios and "深谷" not in p.ratios  # 默认两部制模板不叠加限315kVA+的尖深谷
        else:
            assert "现行有效" in p.validity_status
        assert len(p.source_urls) >= 2
        for u in p.source_urls:
            assert u.startswith(("http://", "https://"))
        assert len(p.simplifications_note) >= 10
        # 所有来源链接中至少一条 gov.cn 官方域名（各省发改/政府站）
        assert any("gov.cn" in u for u in p.source_urls)


    # 政策库分层完整性：4 省现行基准与对照库/315工业库/历史库互不混用
    assert set(ALL_POLICIES) == (
        set(OFFICIAL_POLICIES) | set(INDUSTRIAL_315_POLICIES) | set(COMPARISON_POLICIES) | set(HISTORICAL_POLICIES)
        | set(SINGLE_PART_POLICIES)
    )
    assert len(ALL_POLICIES) == (
        len(OFFICIAL_POLICIES) + len(INDUSTRIAL_315_POLICIES) + len(COMPARISON_POLICIES) + len(HISTORICAL_POLICIES) + len(SINGLE_PART_POLICIES)
    )
    assert set(COMPARISON_POLICIES) == {"bj_2023_11", "jibei_2025_1275", "sx_2025_1034", "xj_2023_11"}
    assert set(INDUSTRIAL_315_POLICIES) == {"js_2025_426_ind315"}
    assert "js_2024_574" in HISTORICAL_POLICIES and "js_2024_574" not in OFFICIAL_POLICIES
    assert HISTORICAL_POLICIES["js_2024_574"].ratios["谷"] == pytest.approx(0.4185)
    assert HISTORICAL_POLICIES["js_2024_574"].ratios["深谷"] == pytest.approx(0.3348)
    for k in ALL_POLICIES:
        h = policy_annual_hours(k, calendar_year=2025)
        assert h["合计"] == pytest.approx(8760.0), f"{k} 时段展开小时数未铺满全年"
        assert sum(v for kk, v in h.items() if kk != "合计") == pytest.approx(8760.0)
        assert get_official_policy(k).key == k

    # 江苏 426 现行时段半点抽查（春秋平段跨午夜至次日2点、午间谷11-13）
    assert _period_at("js_2025_426", 7, "13:30") == "平"
    assert _period_at("js_2025_426", 7, "14:30") == "峰"
    assert _period_at("js_2025_426", 7, "11:30") == "谷"
    assert _period_at("js_2025_426", 7, "21:30") == "峰"
    assert _period_at("js_2025_426", 7, "22:30") == "平"
    assert _period_at("js_2025_426", 4, "01:30") == "平"
    assert _period_at("js_2025_426", 4, "02:30") == "谷"
    assert _period_at("js_2025_426", 4, "11:30") == "谷"
    assert _period_at("js_2025_426", 4, "14:30") == "平"
    assert _period_at("js_2025_426", 4, "15:30") == "峰"

    # 江苏 315kVA+ 专属尖峰情景（尖峰2.16、深谷0.28、10:00-14:00假期窗口）
    ind = get_official_policy("js_2025_426_ind315")
    assert ind.ratios["尖峰"] == pytest.approx(2.16) and ind.ratios["深谷"] == pytest.approx(0.28)
    assert _period_at("js_2025_426_ind315", 7, "14:00") == "尖峰"
    assert _period_at("js_2025_426_ind315", 7, "20:00") == "尖峰"
    assert _period_at("js_2025_426_ind315", 1, "18:30") == "尖峰"
    assert _period_at("js_2025_426_ind315", 12, "19:30") == "尖峰"
    assert "10:00" in str(ind.reference_checks["deep_valley_window"])

    # 四省已核对照政策时段与比例抽查
    bj = get_official_policy("bj_2023_11")
    assert bj.ratios["峰"] == pytest.approx(1.6) and bj.ratios["谷"] == pytest.approx(0.4) and bj.ratios["尖峰"] == pytest.approx(1.92)
    assert _period_at("bj_2023_11", 7, "11:30") == "尖峰"
    assert _period_at("bj_2023_11", 7, "16:30") == "尖峰"
    assert _period_at("bj_2023_11", 1, "19:30") == "尖峰"
    assert _period_at("bj_2023_11", 4, "12:30") == "峰"

    jb = get_official_policy("jibei_2025_1275")
    assert jb.slot_minutes == 30 and jb.effective_date == "2026-06-01"
    assert jb.ratios["尖峰"] == pytest.approx(2.04) and jb.ratios["深谷"] == pytest.approx(0.24)
    assert _period_at("jibei_2025_1275", 7, "18:00") == "尖峰"
    assert _period_at("jibei_2025_1275", 1, "13:00") == "深谷"
    assert _period_at("jibei_2025_1275", 2, "13:00") == "深谷"
    assert _period_at("jibei_2025_1275", 4, "13:00") == "谷"
    assert _period_at("jibei_2025_1275", 4, "18:00") == "峰"

    sx = get_official_policy("sx_2025_1034")
    assert sx.ratios["峰"] == pytest.approx(1.7) and sx.ratios["谷"] == pytest.approx(0.3) and sx.ratios["尖峰"] == pytest.approx(1.9)
    assert _period_at("sx_2025_1034", 7, "19:30") == "尖峰"
    assert _period_at("sx_2025_1034", 1, "18:30") == "尖峰"
    assert _period_at("sx_2025_1034", 4, "12:00") == "谷"
    assert _period_at("sx_2025_1034", 4, "20:00") == "峰"

    xj = get_official_policy("xj_2023_11")
    assert xj.ratios["尖峰"] == pytest.approx(2.0) and xj.ratios["深谷"] == pytest.approx(0.1)
    assert _period_at("xj_2023_11", 7, "21:30") == "尖峰"
    assert _period_at("xj_2023_11", 11, "19:30") == "尖峰"
    assert _period_at("xj_2023_11", 6, "14:30") == "深谷"
    assert _period_at("xj_2023_11", 5, "05:30") == "谷"
    # 五省可选模板护栏断言（追加到现有测试函数内，保持测试总数不变）
    from bess_arbitrage import province_templates as P

    assert set(P.PROVINCE_TEMPLATE_KEYS) == {"sh_50", "zj_112", "gd_331", "sd_68", "ln_441"}
    for k, tpl in P.PROVINCE_TEMPLATES.items():
        for fld in ("province", "doc_no", "effective_from", "effective_to", "regulatory_period_version",
                    "user_identity", "user_class", "voltage_level", "season_months", "holiday_rule",
                    "segments", "floating_components", "capacity_charge", "source_url", "source_level", "verified", "schema_version"):
            assert fld in tpl and tpl[fld] is not None, (k, fld)
        assert tpl["capacity_charge"]["participates_in_tou_float"] is False
        assert set(tpl["floating_components"].keys()) == {
            "agency_price", "line_loss", "transmission_energy", "system_op", "capacity_compensation", "fund"
        }
        for m in range(1, 13):
            slots = P.expand_half_hour_slots(k, m, user_class_group=tpl["user_class_groups"][0])
            assert len(slots) == 48
            assert slots[0][0] == "00:00" and slots[-1][1] == "24:00"
            for idx, (s1, e1, _, _) in enumerate(slots):
                if idx < 47:
                    assert e1 == slots[idx + 1][0], (k, m, s1, e1, slots[idx + 1])

    # 上海单一制无平段
    for m in range(1, 13):
        s_slots = P.expand_half_hour_slots("sh_50", m, user_class_group="single_part")
        assert {x[2] for x in s_slots} == {"峰", "谷"}

    # 浙江不双计：输配不浮动，代理购电价只加一次
    zj_c = {"agency_price": 0.4, "line_loss": 0.01, "transmission_energy": 0.2, "system_op": 0.05, "fund": 0.03}
    zj_r = P.compute_prices_from_components("zj_112", zj_c, "峰")
    assert abs(zj_r["base_float"] - (0.4 + 0.01 + 0.05)) < 1e-12
    assert abs(zj_r["non_float"] - (0.2 + 0.03)) < 1e-12
    assert abs(zj_r["flat_price"] - (zj_r["non_float"] + zj_r["base_float"])) < 1e-12

    # 上海快照两行回归（容差 1e-4，non_float 守恒且残差项注明只作校验）
    sh_snap = P.PROVINCE_TEMPLATES["sh_50"]["snapshot_samples_2025_03"]
    assert "列名未确认" in sh_snap["other_non_float_note"]
    sh_c = {
        "agency_price": sh_snap["agency_base_yuan_per_kwh"],
        "transmission_energy": sh_snap["transmission_energy_yuan_per_kwh"],
        "fund": sh_snap["fund_yuan_per_kwh"],
        "other_non_float": sh_snap["other_non_float_yuan_per_kwh"],
    }
    nf_seen = set()
    for row in sh_snap["rows"]:
        for pt, pub in (("平", row["published_flat_yuan"]), ("峰", row["published_peak_yuan"]), ("谷", row["published_valley_yuan"])):
            res = P.compute_prices_from_components("sh_50", sh_c, pt, user_identity=row["user_identity"], month=3)
            assert abs(res["period_price"] - pub) <= 1e-4, (row["user_identity"], pt, res["period_price"], pub)
        nf_seen.add(round(P.compute_prices_from_components("sh_50", sh_c, "平", user_identity=row["user_identity"], month=3)["non_float"], 10))
    assert len(nf_seen) == 1 and abs(next(iter(nf_seen)) - 0.0752) < 1e-12

    # 辽宁快照八行回归（容差 1e-6，制度浮动基数不被快照改写）
    ln_tpl = P.PROVINCE_TEMPLATES["ln_441"]
    assert ln_tpl["template_status"] == "experimental" and ln_tpl["verified"] is False and ln_tpl["base_conflict_unresolved"] is True
    assert ln_tpl["floating_components"]["transmission_energy"] is True
    ln_snap = ln_tpl["snapshot_2026_12"]
    assert ln_snap["snapshot_month"] == "2026-12" and ln_snap["source_level"] == "层级B"
    meta_ln = {"snapshot_month": "2026-12", "source_level": "层级B"}
    for row in ln_snap["rows"]:
        lc = {x: row[x] for x in ("agency_price", "line_loss", "transmission_energy", "system_op", "fund")}
        for pt, pk in (("平", "flat_price"), ("峰", "published_peak_yuan"), ("谷", "published_valley_yuan"), ("尖峰", "published_tip_yuan")):
            res = P.compute_prices_from_components("ln_441", lc, pt, use_snapshot_base=True, snapshot_meta=meta_ln)
            assert abs(res["period_price"] - row[pk]) <= 1e-6, (row["voltage_level"], pt, res["period_price"], row[pk])
        pk_v = P.compute_prices_from_components("ln_441", lc, "峰", use_snapshot_base=True, snapshot_meta=meta_ln)["period_price"]
        vl_v = P.compute_prices_from_components("ln_441", lc, "谷", use_snapshot_base=True, snapshot_meta=meta_ln)["period_price"]
        assert abs((pk_v - vl_v) - 0.301044) < 1e-6

    # 节假日/高温覆盖护栏
    assert all(x[2] != "深谷" for x in P.apply_special_overrides("sh_50", 5, holiday_deep_valley=True, is_large_industrial=False))
    assert sum(1 for x in P.apply_special_overrides("sh_50", 5, holiday_deep_valley=True, is_large_industrial=True) if x[2] == "深谷") == 16
    assert sum(1 for x in P.apply_special_overrides("zj_112", 7, holiday_deep_valley=True) if x[2] == "深谷") == 12
    assert sum(1 for x in P.apply_special_overrides("gd_331", 5, is_high_temp=True) if x[2] == "尖峰") == 6
    assert sum(1 for x in P.apply_special_overrides("gd_331", 5, is_high_temp=False) if x[2] == "尖峰") == 0

    # 深圳套广东拦截（E-03 ⑦ 实证直接针对该断言块）
    for bad_call in (
        lambda: P.get_province_template("gd_331", city="深圳"),
        lambda: P.get_province_template("gd_331", city="深圳市"),
        lambda: P.compute_prices_from_components("gd_331", {"agency_price": 0.5, "transmission_energy": 0.2}, "峰", city="深圳", month=7),
        lambda: P.compute_prices_from_components("gd_331", {"agency_price": 0.5, "transmission_energy": 0.2}, "峰", city="深圳市", month=7),
    ):
        with pytest.raises(ValueError):
            bad_call()

    # 直接交易身份拦截与未知身份报错
    with pytest.raises(ValueError):
        P.compute_prices_from_components("gd_331", {"agency_price": 0.5}, "峰", user_identity="direct_market", month=7)
    with pytest.raises(ValueError):
        P.get_province_template("gd_331", user_identity="not_a_valid_identity")

    # 广东征求意见稿无参数泄漏：模板只保留 draft_lineage 文本线索，无 draft_params/ratios 字段
    assert "draft_params" not in P.PROVINCE_TEMPLATES["gd_331"] and "draft_ratios" not in P.PROVINCE_TEMPLATES["gd_331"]
    assert P.PROVINCE_TEMPLATES["gd_331"]["ratios"] == {"尖峰": 2.125, "峰": 1.7, "平": 1.0, "谷": 0.38}

    # 江苏默认与头条 anti-drift（比例与默认基数锁）
    js_pol = OFFICIAL_POLICIES["js_2025_426"]
    assert js_pol.ratios == {"峰": 1.8, "平": 1.0, "谷": 0.35}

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


    # 公开储能参数基准与江苏 426 头条一致性校验（绑定 storage_benchmarks.py 与 NREL ATB 2025 中心）
    from bess_arbitrage.models import BatteryParams
    from bess_arbitrage.storage_benchmarks import (
        CNESA_2025_10_COST_TIERS,
        NREL_ATB_2025_RTE,
        RTE_SENSITIVITY_POINTS,
        evaluate_capex_tier_sensitivity,
        evaluate_rte_sensitivity,
        nrel_atb_default_battery_params,
        throughput_warranty_check,
    )
    from bess_arbitrage.tariff import get_preset

    assert BatteryParams().round_trip_efficiency == pytest.approx(0.85)
    assert nrel_atb_default_battery_params().round_trip_efficiency == NREL_ATB_2025_RTE == pytest.approx(0.85)
    assert get_preset("two_charge_two_discharge").to_config().battery.round_trip_efficiency == pytest.approx(0.88)

    rte_rows = evaluate_rte_sensitivity("js_2025_426")
    assert [round(r["rte_pct"], 2) for r in rte_rows] == [82.21, 85.0, 89.23, 92.5]
    assert tuple(r["rte"] for r in rte_rows) == RTE_SENSITIVITY_POINTS
    assert all(rte_rows[i]["npv_wan"] < rte_rows[i + 1]["npv_wan"] for i in range(len(rte_rows) - 1))
    assert all(rte_rows[i]["irr_pct"] < rte_rows[i + 1]["irr_pct"] for i in range(len(rte_rows) - 1))

    center_row = next(r for r in rte_rows if abs(r["rte"] - 0.85) < 1e-9)
    base_cfg = get_preset("two_charge_two_discharge").to_config()
    cfg_js85 = policy_to_config(
        "js_2025_426", base_cfg, floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10
    ).clone_with(battery={"round_trip_efficiency": 0.85})
    sim_js85 = simulate_project(cfg_js85, keep_hourly=False)
    assert center_row["npv_yuan"] == pytest.approx(sim_js85.metrics["npv_yuan"], rel=1e-9, abs=1e-4)
    assert center_row["avg_charge_price_yuan_per_kwh"] == pytest.approx(round(0.60 * 0.35 + 0.10, 4), abs=1e-3)

    assert CNESA_2025_10_COST_TIERS["system_device"]["4h_mean_cny_per_kwh"] < CNESA_2025_10_COST_TIERS["epc_turnkey"]["4h_mean_cny_per_kwh"]
    cap_rows = evaluate_capex_tier_sensitivity("js_2025_426")
    assert len(cap_rows) == 5 and cap_rows[0]["npv_wan"] > cap_rows[2]["npv_wan"]
    base_cap = next(r for r in cap_rows if r["unit_capex_cny_per_kwh"] == 1050.0)
    assert base_cap["npv_wan"] == pytest.approx(round(sim_js85.metrics["npv_yuan"] / 1e4, 4), abs=1e-3)

    tw_ok = throughput_warranty_check(annual_cycles=299, life_years=15)
    assert tw_ok["total_efc"] == pytest.approx(4485.0) and tw_ok["within_rated_cycle_life"] is True
    assert throughput_warranty_check(annual_cycles=600, life_years=15)["within_rated_cycle_life"] is False
    with pytest.raises(ValueError):
        throughput_warranty_check(annual_cycles=0)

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
        ("js_2025_426", "daytime_demand"),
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


def test_jiangsu_single_part_templates_ratios_and_independence():
    """江苏 426 单一制独立模板：官方浮动比例、购电价格基数与不叠加尖峰深谷边界。"""
    from bess_arbitrage.policy_tariffs import build_policy_type_grid

    assert len(OFFICIAL_POLICIES) == 4
    assert all(k not in OFFICIAL_POLICIES for k in SINGLE_PART_POLICIES)
    g100 = get_official_policy("js_2025_426_single_ge100")
    l100 = get_official_policy("js_2025_426_single_lt100")
    assert g100.ratios["峰"] == pytest.approx(1.7) and g100.ratios["谷"] == pytest.approx(0.35)
    assert l100.ratios["峰"] == pytest.approx(1.6) and l100.ratios["谷"] == pytest.approx(0.35)
    assert "用户购电价格作为平段电价" in g100.base_float_note
    assert "尖峰" not in g100.ratios and "深谷" not in l100.ratios
    grid_ge = build_policy_type_grid(g100)
    # 夏冬 14:00-22:00 为峰（1.7），22:00 后回归平段（不叠加尖峰），11:00-13:00 为谷（0.35）
    assert grid_ge[7][14] == ("峰", pytest.approx(1.7))
    assert grid_ge[7][22][1] == pytest.approx(1.0)
    assert grid_ge[7][11][1] == pytest.approx(0.35)
    grid_lt = build_policy_type_grid(l100)
    assert grid_lt[3][16][1] == pytest.approx(1.6)
    cfg = policy_to_config("js_2025_426_single_lt100")
    assert cfg.dispatch.interval_minutes == 60 and cfg.tariff_is_official is False
