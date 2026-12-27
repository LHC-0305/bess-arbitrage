"""山东 2026-10-01 起五段式分时电价用户侧储能套利精算模块单元测试。

覆盖维度：
- 政府一手来源字段完整性、五档浮动系数与 2025 年 4 月官方到户实例电价向量精确性；
- 四季时段映射完备性（每日 24 小时无遗漏无冲突，深谷⊂低谷、尖峰⊂高峰子集包含关系合法）；
- 季节天数与公历非闰年 365 天精确求和、68 号文四项年度小时上限合规核算；
- 日 LP 能量守恒（SOC 闭合误差）、功率/SOC 上下限、日放电预算、无同时充放、现金流对账；
- 解析盈亏平衡折旧门槛 ``p_dis - p_ch/(η_c·η_d)`` 与 LP 阶梯退出点严格对账、无退出区间现金流斜率对账；
- 手算单循环基准与 LP 结果量级一致性、非法输入拒绝。
"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.sd_tou_policy import (
    DAYS_IN_MONTH_NON_LEAP,
    FLOAT_COMPONENT_MULTIPLIER,
    POLICY_SOURCES,
    REF_TARIFF_2025_04,
    SEASON_SCHEDULES_2026_10,
    UserSideStorageSpec,
    build_24h_tariff_vector,
    classify_hour_24h,
    month_to_season,
    run_full_year_tou_study,
    solve_daily_tou_lp,
)


def test_policy_sources_official_urls_and_doc_number() -> None:
    d = POLICY_SOURCES["doc_68hao"]
    assert d["doc_number"] == "鲁发改价格函〔2026〕68号"
    assert d["issue_date"] == "2026-09-07"
    assert d["url"].startswith("http://fgw.shandong.gov.cn/")
    assert d["backup_url"].startswith("http://fgw.shandong.gov.cn/")
    assert POLICY_SOURCES["tou_schedule_notice"]["effective_date"] == "2026-10-01"
    rules = d["key_rules"]
    assert rules["valley_annual_max_hours"] == 2628
    assert rules["peak_annual_max_hours"] == 2628
    assert rules["sharp_peak_annual_max_hours"] == 1500
    assert rules["deep_valley_annual_max_hours"] == 1500


def test_official_example_tariff_vector_and_float_multipliers() -> None:
    vec = build_24h_tariff_vector("winter", basis="official_example_ratio", base_flat_price_yuan_kwh=0.71)
    labels = classify_hour_24h("winter")
    assert len(vec) == 24
    for h in range(24):
        assert abs(float(vec[h]) - REF_TARIFF_2025_04[labels[h]]) < 1e-12
    # 浮动系数口径独立验证：高峰 1.7 倍、深谷 0.1 倍、尖峰 2.0 倍
    vec_float = build_24h_tariff_vector("winter", basis="float_component", base_flat_price_yuan_kwh=0.71)
    for h in range(24):
        assert abs(float(vec_float[h]) - 0.71 * FLOAT_COMPONENT_MULTIPLIER[labels[h]]) < 1e-12
    # 验证官方公告浮动系数与五段实例的相对比例关系差异不混算
    assert FLOAT_COMPONENT_MULTIPLIER["deep_valley"] == 0.10
    assert FLOAT_COMPONENT_MULTIPLIER["valley"] == 0.30
    assert FLOAT_COMPONENT_MULTIPLIER["sharp_peak"] == 2.00
    assert FLOAT_COMPONENT_MULTIPLIER["peak"] == 1.70


def test_season_schedule_24h_partition_and_subset_hierarchy() -> None:
    total_days_check = 0
    for skey, spec in SEASON_SCHEDULES_2026_10.items():
        labels = classify_hour_24h(skey)
        assert len(labels) == 24
        # 深谷是低谷子集、尖峰是高峰子集：低谷(含深谷)总小时 = 谷区间长度，高峰(含尖峰)总小时 = 峰区间长度
        n_valley_tot = sum(1 for x in labels if x in ("valley", "deep_valley"))
        n_peak_tot = sum(1 for x in labels if x in ("peak", "sharp_peak"))
        assert n_valley_tot == spec_hours(spec, "valley")
        assert n_peak_tot == spec_hours(spec, "peak")
        assert sum(1 for x in labels if x == "deep_valley") == spec_hours(spec, "deep_valley")
        assert sum(1 for x in labels if x == "sharp_peak") == spec_hours(spec, "sharp_peak")
        assert sum(1 for x in labels if x == "flat") == 24 - n_valley_tot - n_peak_tot
        # 子集包含关系：每个标为深谷的小时必须落在谷区间内、每个标为尖峰的小时必须落在峰区间内
        for h in range(24):
            in_valley = any(int(a) <= h < int(b) for a, b in spec["valley"])
            in_peak = any(int(a) <= h < int(b) for a, b in spec["peak"])
            if labels[h] == "deep_valley":
                assert in_valley, f"{skey} 小时 {h} 深谷不在谷区间"
            elif labels[h] == "valley":
                assert in_valley
            if labels[h] == "sharp_peak":
                assert in_peak, f"{skey} 小时 {h} 尖峰不在峰区间"
            elif labels[h] == "peak":
                assert in_peak
            # 平段与谷/峰互斥
            if labels[h] == "flat":
                assert not in_valley and not in_peak
        months = spec["months"]
        days_sum = sum(DAYS_IN_MONTH_NON_LEAP[m] for m in months)
        total_days_check += days_sum
        for m in months:
            assert month_to_season(m) == skey
    assert total_days_check == 365
    r_study = run_full_year_tou_study(UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0))
    for skey, spec in SEASON_SCHEDULES_2026_10.items():
        assert r_study["season_summary"][skey]["days_in_year"] == sum(DAYS_IN_MONTH_NON_LEAP[m] for m in spec["months"])


def spec_hours(spec: dict, tier: str) -> int:
    return sum(int(b) - int(a) for a, b in spec[tier])


def test_month_to_season_covers_12_months_and_rejects_invalid() -> None:
    for m in range(1, 13):
        assert month_to_season(m) in SEASON_SCHEDULES_2026_10
    with pytest.raises((ValueError, KeyError)):
        month_to_season(0)
    with pytest.raises((ValueError, KeyError)):
        month_to_season(13)


def test_annual_hour_caps_compliance_all_four_limits() -> None:
    r = run_full_year_tou_study(UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0))
    caps = r["policy_hour_caps_compliance"]
    assert len(caps) == 4
    for item in caps.values():
        assert item["compliant"] is True
        assert item["actual_hours"] + item["margin_hours"] == item["cap_hours"]
        assert item["actual_hours"] <= item["cap_hours"]
    # 对账具体实测值（防止误改季节表后无人察觉）
    assert caps["valley_incl_deep_vs_2628"]["actual_hours"] == 2520
    assert caps["peak_incl_sharp_vs_2628"]["actual_hours"] == 2342
    assert caps["sharp_peak_vs_1500"]["actual_hours"] == 1463
    assert caps["deep_valley_vs_1500"]["actual_hours"] == 1031


def test_daily_lp_physical_and_cashflow_invariants_across_seasons() -> None:
    spec = UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.12)
    for skey in SEASON_SCHEDULES_2026_10:
        p = build_24h_tariff_vector(skey, basis="official_example_ratio")
        out = solve_daily_tou_lp(p, spec, enforce_day_end_closure=True)
        assert abs(out["day_end_soc_diff_kwh"]) < 1e-6
        assert out["max_soc_violation_kwh"] < 1e-7
        assert out["max_power_violation_kwh"] < 1e-7
        assert out["simultaneous_kwh"] < 1e-9
        assert out["total_discharge_kwh"] <= spec.max_cycles_per_day * spec.capacity_kwh + 1e-6
        # 独立手算 SOC 递推复核
        e_hand = spec.e_init
        for t in range(24):
            e_hand = e_hand + spec.eta_c * out["c_kwh"][t] - out["d_kwh"][t] / spec.eta_d
            assert abs(e_hand - out["e_kwh"][t]) < 1e-7
            assert spec.e_min - 1e-6 <= e_hand <= spec.e_max + 1e-6
        # 现金流对账
        cf_recalc = float(np.sum(p * out["d_kwh"]) - np.sum(p * out["c_kwh"]) - 0.12 * np.sum(out["d_kwh"]))
        assert abs(cf_recalc - out["net_saving_yuan"]) < 1e-7


def test_winter_two_cycles_vs_other_seasons_one_cycle() -> None:
    spec = UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0)
    r = run_full_year_tou_study(spec)
    assert r["season_days_sum_check"] == 365
    w = r["season_summary"]["winter"]
    assert w["daily_efc"] == pytest.approx(1.5, abs=2e-3)
    for sk in ("spring", "summer", "autumn"):
        assert r["season_summary"][sk]["daily_efc"] == pytest.approx(0.75, abs=1e-3)
    # 冬季午间深谷充电量必须显著大于 0，夏季无深谷电价最低为低谷 0.35
    assert w["charge_kwh_11_16"] > 500.0
    assert min(r["season_summary"]["summer"]["tariff_vector_yuan_kwh"]) == pytest.approx(0.35)


def test_lp_matches_hand_calculated_single_cycle_bounds() -> None:
    """手算闭式对账：覆盖单小时功率上限瓶颈 + 次低价跨小时补电 + 效率损耗折算 + 日末 SOC 闭合四重耦合。"""
    p3 = np.full(24, 0.35)
    p3[2] = 0.25
    p3[18] = 1.00
    spec = UserSideStorageSpec(
        capacity_kwh=1000.0, power_kw=500.0, soc_min_ratio=0.1, soc_max_ratio=0.9,
        soc_init_ratio=0.1, max_cycles_per_day=2.0, c_deg_yuan_per_kwh_discharge=0.1,
    )
    out3 = solve_daily_tou_lp(p3, spec, enforce_day_end_closure=True)
    # 日末闭合要求总充电内部增量等于放电内部消耗：η_c·(c_2 + c_17) = d_18/η_d
    # 2 时电价最低(0.25)但单小时功率封顶 p_slot_kwh=500，剩余充电缺口 c_17 由 0.35 时段补足
    d_exact = spec.p_slot_kwh
    c_total_needed = d_exact / (spec.eta_c * spec.eta_d)
    c_2_exact = min(spec.p_slot_kwh, c_total_needed)
    c_17_exact = c_total_needed - c_2_exact
    # 0.35 放余电不如不放（闭合后 SOC 已精确回到 e_init），其余小时 c=d=0
    expected_net = (1.00 - 0.1) * d_exact - (0.25 * c_2_exact + 0.35 * c_17_exact)
    assert abs(out3["d_kwh"][18] - d_exact) < 1e-7
    assert abs(out3["c_kwh"][2] - c_2_exact) < 1e-7
    assert abs(out3["c_kwh"][17] - c_17_exact) < 1e-7
    assert abs(out3["net_saving_yuan"] - expected_net) < 1e-7


def test_degradation_cashflow_slope_and_cycle_exit_thresholds() -> None:
    spec = UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0)
    r = run_full_year_tou_study(spec)
    rows = r["degradation_sensitivity"]
    nets = [row["annual_net_saving_yuan"] for row in rows]
    efcs = [row["annual_efc"] for row in rows]
    # 单调性：折旧成本越高，最优年净收益与年 EFC 均不增
    for i in range(1, len(rows)):
        assert nets[i] <= nets[i - 1] + 1e-6
        assert efcs[i] <= efcs[i - 1] + 1e-9

    # 在无循环退出的平坦 EFC 区间，年净收益减少量严格等于 Δc_deg × 年交流侧放电量（元级对账）
    efc0 = efcs[0]
    for row in rows:
        if abs(row["annual_efc"] - efc0) < 1e-6 and row["annual_efc"] > 0:
            expected_loss = row["c_deg_yuan_per_kwh"] * (efc0 * spec.capacity_kwh)
            actual_loss = nets[0] - row["annual_net_saving_yuan"]
            assert abs(actual_loss - expected_loss) < 1e-3

    # 解析盈亏平衡门槛：超过最深谷充→最尖峰放的理论极限门槛后，LP 年收益与 EFC 必须归零
    thr_max = r["analytical_breakeven_c_deg_yuan_per_kwh"]["deep_valley__to__sharp_peak"]
    assert 0.90 < thr_max < 0.93
    for row in rows:
        if row["c_deg_yuan_per_kwh"] > thr_max + 1e-6:
            assert row["annual_net_saving_yuan"] < 1e-6
            assert row["annual_efc"] < 1e-9
        elif row["c_deg_yuan_per_kwh"] < thr_max - 0.05:
            # 显著低于终极门槛时，至少尖峰深谷循环仍在运行（年 EFC > 0）
            assert row["annual_efc"] > 0.0


def test_float_basis_full_year_study_runs_and_differs_from_ratio_basis() -> None:
    spec = UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.05)
    r_ratio = run_full_year_tou_study(spec, basis="official_example_ratio")
    r_float = run_full_year_tou_study(spec, basis="float_component")
    assert r_ratio["basis"] != r_float["basis"]
    # 浮动系数口径下深谷 0.071 与尖峰 1.42 价差更大，年收益应显著高于比例口径
    assert r_float["annual_gross_or_net_saving_yuan"] > r_ratio["annual_gross_or_net_saving_yuan"]


def _mock_stress_report_for_charts() -> dict:
    labels = [f"s{i}" for i in range(4)]
    lab_cn = {k: f"策略{i}" for i, k in enumerate(labels)}
    st_map = {}
    for i, k in enumerate(labels):
        st_map[k] = {
            "mean_daily_net_yuan": 800.0 + 10 * i,
            "day_to_day_std_pooled_yuan": 30.0 + 100 * i,
            "bottom5pct_mean_yuan": 750.0 - 50 * i,
            "min_single_day_yuan": 700.0 - 300 * i,
            "p50_daily_net_yuan": 810.0 + 10 * i,
            "mean_penalty_per_day_yuan": 2.0 * i,
        }
    st_map["parb_snap"] = st_map[labels[-1]]
    ladder = {vk: {"strategies": st_map} for vk in ("1x", "4x", "8x")}
    frontier = {"4x": {str(d): {"parb_budget_delta_yuan": float(d), "mean_daily_net_yuan": 840.0 - 0.1 * d, "mean_path_worst_day_yuan": 600.0 + 0.5 * d} for d in (0, 50, 100)},
                "8x": {str(d): {"parb_budget_delta_yuan": float(d), "mean_daily_net_yuan": 880.0 - 0.5 * d, "mean_path_worst_day_yuan": 400.0 + 1.0 * d} for d in (0, 50, 100)}}
    return {"strategy_label_cn": lab_cn, "stress_ladder": ladder, "parb_delta_frontier": frontier}


def test_robust_policy_charts_construct_cleanly() -> None:
    """独立绘图模块 3 个绘图函数构建测试（自包含，不依赖外部大研究是否已执行）。"""
    from bess_arbitrage.robust_policy_charts import (
        fig_parbsnap_ablation_frontier,
        fig_parbsnap_stress_ladder,
        fig_shandong_tou_2026_10,
    )

    rep = _mock_stress_report_for_charts()
    f1 = fig_parbsnap_stress_ladder(rep)
    f2 = fig_parbsnap_ablation_frontier(rep)
    sd = run_full_year_tou_study(UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0), basis="official_example_ratio")
    f3 = fig_shandong_tou_2026_10(sd)
    assert len(f1.data) == 7  # 3 档 × 左右 2 图 + 旗舰星标
    assert len(f2.data) > 10
    assert len(f3.data) >= 14
    for f in (f1, f2, f3):
        assert f.layout.width and f.layout.height
        assert len(f.to_dict()["data"]) > 0


def test_readme_section9_shandong_cold_recompute_consistency() -> None:
    """README 第 9 节山东四季表与 13 档折旧阶梯表与现场冷算结果逐格字符串精确一致。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    t = (root / "README.md").read_text(encoding="utf-8")
    if "<!-- BEGIN:ROBUST_POLICY_SECTION -->" not in t:
        return
    seg = t[t.index("<!-- BEGIN:ROBUST_POLICY_SECTION -->"):t.index("<!-- END:ROBUST_POLICY_SECTION -->")]
    assert "鲁发改价格函" in seg
    spec0 = UserSideStorageSpec(c_deg_yuan_per_kwh_discharge=0.0)
    r_ratio = run_full_year_tou_study(spec0, basis="official_example_ratio")
    r_float = run_full_year_tou_study(spec0, basis="float_component")

    # 1. 四季表对账
    ss_block = seg[seg.index("<!-- BEGIN:ROBUST_SD_SEASON_TABLE -->"):seg.index("<!-- END:ROBUST_SD_SEASON_TABLE -->")]
    s_seen = 0
    for ln in ss_block.splitlines():
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) < 7 or cells[0] not in ("winter", "spring", "summer", "autumn"):
            continue
        s = r_ratio["season_summary"][cells[0]]
        assert cells[1] == str(s["days_in_year"]), f"天数不一致: {ln}"
        assert cells[2] == f"{s['daily_net_saving_yuan']:.2f}", f"日净收益不一致: {ln} vs {s['daily_net_saving_yuan']:.2f}"
        assert cells[3] == f"{s['degradation_cost_day_yuan']:.2f}", f"日折旧不一致: {ln}"
        assert cells[4] == f"{s['daily_efc']:.4f}", f"日EFC不一致: {ln} vs {s['daily_efc']:.4f}"
        assert cells[5] == f"{s['charge_blocks_count']}/{s['discharge_blocks_count']}", f"充放块数不一致: {ln}"
        assert cells[6] == f"{s['annual_net_contribution_yuan']:.2f}", f"年贡献不一致: {ln}"
        s_seen += 1
    assert s_seen == 4

    # 2. 13 档折旧阶梯表对账
    dg_block = seg[seg.index("<!-- BEGIN:ROBUST_SD_DEG_TABLE -->"):seg.index("<!-- END:ROBUST_SD_DEG_TABLE -->")]
    dg_seen: set[str] = set()
    for ln in dg_block.splitlines():
        ln = ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) != 6 or cells[0] in ("c_deg", "折旧") or "---" in cells[0]:
            continue
        try:
            float(cells[0])
        except ValueError:
            continue
        match = [d for d in r_ratio["degradation_sensitivity"] if f"{d['c_deg_yuan_per_kwh']:.2f}" == cells[0]]
        assert len(match) == 1, f"未知 c_deg 网格行: {ln}"
        d = match[0]
        assert cells[1] == f"{d['annual_net_saving_yuan']:.2f}", f"年净收益不一致: {ln} vs {d['annual_net_saving_yuan']:.2f}"
        assert cells[2] == f"{d['annual_efc']:.2f}", f"年EFC不一致: {ln} vs {d['annual_efc']:.2f}"
        assert cells[3] == f"{d['per_season']['winter']['daily_net_yuan']:.2f}"
        assert cells[4] == f"{d['per_season']['spring']['daily_net_yuan']:.2f}"
        assert cells[5] == f"{d['per_season']['summer']['daily_net_yuan']:.2f}"
        dg_seen.add(cells[0])
    assert len(dg_seen) == len(r_ratio["degradation_sensitivity"])

    # 3. 解析门槛、四项小时上限、浮动系数口径年收益与零折旧比例口径年收益必须在正文中出现
    brk = r_ratio["analytical_breakeven_c_deg_yuan_per_kwh"]
    for key in ("deep_valley__to__sharp_peak", "deep_valley__to__peak", "valley__to__peak"):
        assert f"{brk[key]:.4f}" in seg, f"缺少解析门槛 {key}={brk[key]:.4f}"
    assert f"{r_ratio['annual_gross_or_net_saving_yuan']:.2f}" in seg
    assert f"{r_float['annual_gross_or_net_saving_yuan']:.2f}" in seg
    for v in r_ratio["policy_hour_caps_compliance"].values():
        assert str(v["actual_hours"]) in seg and str(v["cap_hours"]) in seg

