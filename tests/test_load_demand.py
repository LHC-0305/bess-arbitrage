"""负荷曲线、防逆流/余电上网、关口功率上限、月度最大需量与负电价的单元测试。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from bess_arbitrage.exceptions import ConfigValidationError, DispatchError
from bess_arbitrage.hand_check import build_load_hand_check_config, expected_load_hand_check_values
from bess_arbitrage.load_profile import (
    LOAD_PRESETS,
    annual_load_from_csv_bytes,
    build_load_series,
    build_monthly_demand_table,
    get_load_preset,
    typical_load_from_csv_bytes,
    typical_load_to_csv_bytes,
    typical_load_to_dataframe,
)
from bess_arbitrage.models import LoadConfig, SimulationConfig, TariffRule
from bess_arbitrage.simulation import (
    evaluate_financials,
    physical_cache_key,
    run_physical_simulation,
    run_project_from_physical,
    simulate_project,
)
from bess_arbitrage.tariff import build_price_series, get_preset, scale_price_spread


def _base_cfg(**overrides) -> SimulationConfig:
    cfg = get_preset("two_charge_two_discharge").to_config().clone_with(
        financial={"project_years": 2},
        battery={"enable_cycle_life_limit": False, "min_soh": 0.0},
        dispatch={"strategy": "lp", "interval_minutes": 60},
    )
    return cfg.clone_with(**overrides) if overrides else cfg


class TestLoadConfigAndSeries:
    def test_load_config_defaults_and_inactive_cleanup(self):
        lc = LoadConfig(preset_key="daytime_factory", workday_24h_kw=tuple(range(1, 25)))
        assert lc.enabled is False
        # 非激活来源的序列自动清空，避免脏数据影响指纹
        assert lc.workday_24h_kw == ()
        assert LoadConfig(enabled=True, source_type="preset", preset_key="daytime_factory").enabled is True

    def test_load_config_validation_rejects_bad_inputs(self):
        with pytest.raises(ConfigValidationError):
            LoadConfig(source_type="unknown_mode")
        with pytest.raises(ConfigValidationError):
            LoadConfig(source_type="typical_24h", workday_24h_kw=(100.0,) * 23, weekend_24h_kw=(100.0,) * 24)
        with pytest.raises(ConfigValidationError):
            LoadConfig(source_type="typical_24h", workday_24h_kw=(-5.0,) + (100.0,) * 23, weekend_24h_kw=(100.0,) * 24)
        with pytest.raises(ConfigValidationError):
            LoadConfig(source_type="annual_hourly", annual_hourly_kw=(100.0,) * 100)
        with pytest.raises(ConfigValidationError):
            LoadConfig(source_type="preset", preset_key="not_a_load_preset")
        with pytest.raises(ConfigValidationError):
            LoadConfig(feed_in_tariff_yuan_per_kwh=-0.5)

    def test_demand_price_requires_load_enabled(self):
        with pytest.raises(ConfigValidationError):
            _base_cfg(financial={"project_years": 2, "demand_charge_price_yuan_per_kw_month": 40.0})
        with pytest.raises(ConfigValidationError):
            _base_cfg(financial={"demand_charge_price_yuan_per_kw_month": 250.0})

    def test_config_json_roundtrip_and_fingerprint(self):
        cfg = _base_cfg(
            load={
                "enabled": True,
                "source_type": "typical_24h",
                "workday_24h_kw": tuple(float(200 + h * 10) for h in range(24)),
                "weekend_24h_kw": tuple(float(150 + h * 5) for h in range(24)),
                "allow_grid_export": True,
                "feed_in_tariff_yuan_per_kwh": 0.32,
                "max_grid_import_kw": 900.0,
                "source_note": "用户自定义典型日负荷（演示数据）",
            },
            financial={"project_years": 2, "demand_charge_price_yuan_per_kw_month": 38.0},
        )
        restored = SimulationConfig.from_json(cfg.to_json())
        assert restored.to_dict() == cfg.to_dict()
        assert restored.fingerprint() == cfg.fingerprint()
        fp = cfg.fingerprint()
        assert len(fp) == 64 and all(ch in "0123456789abcdef" for ch in fp)
        # 改纯财务参数也会改变完整配置指纹（指纹对应完整配置而非仅物理参数）
        cfg2 = cfg.clone_with(financial={"unit_cost_yuan_per_wh": 1.23})
        assert cfg2.fingerprint() != fp
        assert cfg.clone_with().fingerprint() == fp

    def test_build_load_series_calendar_alignment_and_interval(self):
        tz_cfg = LoadConfig(enabled=True, source_type="preset", preset_key="daytime_factory")
        s60 = build_load_series(tz_cfg, None, 60, 2025)
        assert isinstance(s60, pd.Series) and len(s60) == 8760
        preset = get_load_preset("daytime_factory")
        # 2025-01-06 是周一（工作日），2025-01-11 是周六（周末）
        mon = s60.loc["2025-01-06"]
        sat = s60.loc["2025-01-11"]
        assert float(mon.iloc[19]) == pytest.approx(preset.workday_24h_kw[19])
        assert float(sat.iloc[19]) == pytest.approx(preset.weekend_24h_kw[19])
        assert all(float(mon.iloc[h]) == pytest.approx(preset.workday_24h_kw[h]) for h in range(24))

        # 闰年 2024 与 15/30 分钟步长点数
        assert len(build_load_series(tz_cfg, None, 60, 2024)) == 8784
        assert len(build_load_series(tz_cfg, None, 15, 2025)) == 35040
        assert len(build_load_series(tz_cfg, None, 30, 2025)) == 17520

        # annual_hourly 按整点重复展开（15 分钟步长前 4 个点完全相同）
        ann = np.linspace(100.0, 300.0, 8760)
        ac = LoadConfig(enabled=True, source_type="annual_hourly", annual_hourly_kw=tuple(ann.tolist()))
        s15 = build_load_series(ac, None, 15, 2025)
        assert np.allclose(s15.iloc[:4].to_numpy(), ann[0])
        assert np.allclose(s15.iloc[4:8].to_numpy(), ann[1])

        assert build_load_series(LoadConfig(enabled=False), None, 60, 2025) is None

    def test_load_csv_templates_and_gbk_support(self):
        w = tuple(100.0 + h for h in range(24))
        e = tuple(80.0 + h for h in range(24))
        raw = typical_load_to_csv_bytes(w, e)
        w2, e2 = typical_load_from_csv_bytes(raw)
        assert np.allclose(w2, w) and np.allclose(e2, e)

        # 英文列名 + 倒序 hour + GBK 编码均可解析
        df = typical_load_to_dataframe(w, e)
        df_rev = df.iloc[::-1].rename(columns={"hour": "小时", "workday_kw": "工作日负荷(kW)", "weekend_kw": "周末负荷(kW)"})
        w3, e3 = typical_load_from_csv_bytes(df_rev.to_csv(index=False).encode("gbk"))
        assert np.allclose(w3, w) and np.allclose(e3, e)

        # 缺小时与负负荷拒绝
        with pytest.raises(ConfigValidationError):
            typical_load_from_csv_bytes(df.iloc[:23].to_csv(index=False).encode("utf-8"))
        bad = df.copy()
        bad.loc[0, "workday_kw"] = -1.0
        with pytest.raises(ConfigValidationError):
            typical_load_from_csv_bytes(bad.to_csv(index=False).encode("utf-8"))

    def test_annual_load_csv_validation(self):
        ann = np.full(8760, 500.0)
        csv_ok = pd.DataFrame({"负荷(kW)": ann}).to_csv(index=False).encode("utf-8-sig")
        arr = annual_load_from_csv_bytes(csv_ok, expected_hours=8760)
        assert len(arr) == 8760 and np.allclose(arr, 500.0)

        csv_bad_len = pd.DataFrame({"负荷(kW)": ann[:8000]}).to_csv(index=False).encode("utf-8")
        with pytest.raises(ConfigValidationError):
            annual_load_from_csv_bytes(csv_bad_len, expected_hours=8760)

        # 带时间戳列时校验严格等间隔
        ts = pd.date_range("2025-01-01", periods=8760, freq="h")
        ts_bad = list(ts)
        ts_bad[500] = pd.Timestamp("2025-01-01 00:30:00")  # 非单调/不等间隔时间戳
        df_bad_ts = pd.DataFrame({"timestamp": ts_bad, "负荷(kW)": ann[:8760]})
        with pytest.raises(ConfigValidationError):
            annual_load_from_csv_bytes(df_bad_ts.to_csv(index=False).encode("utf-8"), expected_hours=8760)


class TestMonthlyDemandAndHandCheck2:
    def test_monthly_demand_table_manual_check(self):
        idx = pd.to_datetime(["2025-01-10 10:00", "2025-01-11 10:00", "2025-02-01 10:00"])
        df = pd.DataFrame(
            {
                "load_kw": [650.0, 600.0, 400.0],
                "charge_power_kw": [100.0, 0.0, 200.0],  # 1月 650kW 被充到 750kW（需量上升！）；2月 400kW 被充到 600kW
                "discharge_power_kw": [0.0, 200.0, 0.0],  # 1月另一时刻 600-200=400kW；故1月最大净负荷=max(750, 400)=750kW
            },
            index=idx,
        )
        t = build_monthly_demand_table(df, demand_price_yuan_per_kw_month=40.0)
        assert list(t["month"]) == [1, 2]
        assert t.iloc[0]["baseline_max_demand_kw"] == pytest.approx(650.0)
        assert t.iloc[0]["storage_max_demand_kw"] == pytest.approx(750.0)
        assert t.iloc[0]["demand_savings_yuan"] == pytest.approx((650.0 - 750.0) * 40.0)  # -4000 元（充电抬峰惩罚）
        assert t.iloc[1]["demand_savings_yuan"] == pytest.approx((400.0 - 600.0) * 40.0)  # -8000 元

    def test_hand_check_case2_closed_form_lp(self):
        exp = expected_load_hand_check_values(2025)
        cfg = build_load_hand_check_config(load_enabled=True)
        res = simulate_project(cfg)
        m = res.metrics
        assert m["first_year_gross_arbitrage_yuan"] == pytest.approx(exp["annual_gross_yuan"], abs=1e-6)
        assert m["first_year_charge_cost_yuan"] == pytest.approx(exp["annual_charge_grid_kwh"] * 0.2, abs=1e-6)
        h = res.hourly(1)
        # 12:00 尖峰时段严格受 20 kW 负荷防逆流约束，放电恰为 20 kWh
        at_12 = h.loc["2025-01-01 12:00:00"]
        assert float(at_12["discharge_grid_kwh"]) == pytest.approx(exp["discharge_at_peak_kwh"], abs=1e-6)
        assert float(at_12["discharge_power_kw"]) <= float(at_12["load_kw"]) + 1e-6
        assert h["net_load_kw"].min() >= -1e-7
        assert h["soc_kwh"].iloc[-1] == pytest.approx(exp["soc_end_of_year_kwh"], abs=1e-6)

        # 不启用负荷约束的理想情况对账，以及防逆流年损失
        cfg_free = build_load_hand_check_config(load_enabled=False)
        res_free = simulate_project(cfg_free)
        assert res_free.metrics["first_year_gross_arbitrage_yuan"] == pytest.approx(exp["unconstrained_annual_gross_yuan"], abs=1e-6)
        assert res_free.metrics["first_year_gross_arbitrage_yuan"] - res.metrics["first_year_gross_arbitrage_yuan"] == pytest.approx(
            exp["annual_load_loss_yuan"], abs=1e-6
        )

    @pytest.mark.parametrize(
        "load_kw,should_fail",
        [
            (np.full(8760, 300.0), True),   # 负荷持续 300 kW，关口上限仅 100 kW，电池最大放电 50 kW，任何时刻都不可行
            (np.full(8760, 80.0), False),   # 负荷 80 kW，储能最大放电 50 kW 可削到 30 kW < 100 kW，可行
        ],
    )
    def test_max_grid_import_infeasible_and_feasible(self, load_kw, should_fail):
        cfg = _base_cfg(
            load={
                "enabled": True,
                "source_type": "annual_hourly",
                "annual_hourly_kw": tuple(load_kw.tolist()),
                "max_grid_import_kw": 100.0,
                "allow_grid_export": False,
                "source_note": "单元测试合成负荷（演示数据）",
            }
        )
        # 50 kW / 100 kWh 电池，负荷 300 kW、关口上限 100 kW -> LP 不可行并给出中文提示
        # 注意：必须用直接 8760 小时全高负荷使储能SOC耗尽后仍不可行（电池可短时放电到80kWh可用，300-50=250仍>100故从第0分钟就不可行）
        if should_fail:
            with pytest.raises(DispatchError, match="关口最大购电功率上限"):
                simulate_project(cfg)
        else:
            res = simulate_project(cfg)
            h = res.hourly(1)
            assert float(h["net_load_kw"].max()) <= 100.0 + 1e-4


class TestPhysicalConstraintsAndLPOptimality:
    @pytest.mark.parametrize("preset_key", list(LOAD_PRESETS))
    @pytest.mark.parametrize(
        "scenario",
        [
            {"allow_grid_export": False, "demand": 0.0, "max_import": 0.0},
            {"allow_grid_export": True, "demand": 42.0, "max_import": 0.0},
            {"allow_grid_export": False, "demand": 42.0, "max_import": 1300.0},
        ],
    )
    def test_lp_and_rule_physical_and_cashflow_reconciliation(self, preset_key, scenario):
        cfg = _base_cfg().clone_with(
            financial={
                "wear_cost_yuan_per_kwh": 0.0,  # 纯经济目标最优性对比
                "project_years": 2,
                "demand_charge_price_yuan_per_kw_month": scenario["demand"],
            },
            dispatch={"strategy": "lp", "min_spread_threshold": 0.0, "max_cycles_per_day": 2.0},
            load={
                "enabled": True,
                "source_type": "preset",
                "preset_key": preset_key,
                "allow_grid_export": scenario["allow_grid_export"],
                "feed_in_tariff_yuan_per_kwh": 0.32 if scenario["allow_grid_export"] else 0.0,
                "max_grid_import_kw": scenario["max_import"],
                "source_note": f"{preset_key} 演示负荷模板",
            },
        )
        res_lp = simulate_project(cfg)
        res_rule = simulate_project(cfg.clone_with(dispatch={"strategy": "rule"}))
        eta_c = cfg.battery.charge_efficiency
        eta_d = cfg.battery.discharge_efficiency
        dt_h = cfg.dispatch.interval_minutes / 60.0
        e_nom = cfg.battery.nominal_capacity_kwh

        for res in (res_lp, res_rule):
            for op in res.operations:
                assert op.intervals is not None
                h = op.intervals
                # 1) 电池储能守恒
                assert np.allclose(h["soc_kwh"] - h["soc_start_kwh"], eta_c * h["charge_grid_kwh"] - h["discharge_grid_kwh"] / eta_d, atol=1e-6)
                # 2) 功率与 SOC 上下限
                assert h["charge_grid_kwh"].max() <= cfg.battery.power_kw * dt_h + 1e-6
                assert h["discharge_grid_kwh"].max() <= cfg.battery.power_kw * dt_h + 1e-6
                assert h["soc_pct"].min() >= cfg.battery.min_soc * 100 - 1e-5
                assert h["soc_pct"].max() <= cfg.battery.max_soc * 100 + 1e-5
                # 3) 消除后无同时充放电
                assert float(np.minimum(h["charge_power_kw"], h["discharge_power_kw"]).max()) <= 1e-7
                # 4) 关口净负荷功率平衡：net_load = load + charge_p - discharge_p
                assert np.allclose(h["net_load_kw"], h["load_kw"] + h["charge_power_kw"] - h["discharge_power_kw"], atol=1e-6)
                # 5) 自用 + 上网 = 总放电
                assert np.allclose(h["self_use_discharge_kwh"] + h["export_discharge_kwh"], h["discharge_grid_kwh"], atol=1e-6)
                assert float((h["self_use_discharge_kwh"] - h["load_kw"] * dt_h).max()) <= 1e-6
                # 6) 防逆流与关口功率上限
                if not scenario["allow_grid_export"]:
                    assert float((h["discharge_power_kw"] - h["load_kw"]).max()) <= 1e-6
                    assert float(h["net_load_kw"].min()) >= -1e-6
                    assert float(h["export_discharge_kwh"].sum()) <= 1e-6
                if scenario["max_import"] > 0:
                    assert float(h["net_load_kw"].max()) <= scenario["max_import"] + 1e-4

                # 7) 日 EFC 预算（按额定容量 E_nom 折算，注意 DOD 0.8 时一天物理 2 满充放只耗 1.6 EFC）
                daily_efc = h.groupby(h.index.date)["discharge_grid_kwh"].apply(lambda s: s.sum() / eta_d / e_nom)
                assert float(daily_efc.max()) <= cfg.dispatch.max_cycles_per_day + 1e-6

            # 8) 年度需量对账：月度表求和 == yearly 需量节省列（首年全部运行且比例为1）
            mdf = build_monthly_demand_table(res.hourly(1), cfg.financial.demand_charge_price_yuan_per_kw_month)
            assert float(mdf["demand_savings_yuan"].sum()) == pytest.approx(
                float(res.yearly["demand_savings_yuan"].iloc[0]), rel=1e-9, abs=1e-6
            )
            # 9) 年度总毛收益 = 电能套利毛收益 + 需量节省；净现金流对账（第 1 年 running_fraction=1）
            y1 = res.yearly.iloc[0]
            assert y1["total_gross_benefit_yuan"] == pytest.approx(y1["gross_arbitrage_yuan"] + y1["demand_savings_yuan"], abs=1e-6)
            expected_ncf = (
                y1["total_gross_benefit_yuan"] * cfg.financial.revenue_share
                - y1["aux_cost_yuan"]
                - y1["om_cost_yuan"]
            )
            assert y1["net_cash_flow_yuan"] == pytest.approx(expected_ncf, abs=1e-6)

        # 10) 全局最优性：wear_cost=0 且 min_spread_threshold=0 时，规则调度是 LP 可行解，LP 首年总毛收益应 ≥ 规则
        # （允许 1.0 元以内差异，因为扩展 LP 对充电变量加了 1e-6 元/kWh 的微小防抖动正则项）
        lp_y1_total = float(res_lp.yearly["total_gross_benefit_yuan"].iloc[0])
        rule_y1_total = float(res_rule.yearly["total_gross_benefit_yuan"].iloc[0])
        assert lp_y1_total >= rule_y1_total - 1.0

        # 11) 加负荷约束后的 LP 首年电能收益不高于无负荷约束的理想上界（同策略下约束集合是子集）
        if scenario["max_import"] == 0:
            cfg_free = cfg.clone_with(load={"enabled": False}, financial={"demand_charge_price_yuan_per_kw_month": 0.0})
            res_free = simulate_project(cfg_free)
            # 无负荷约束时默认全自用无上限，电能套利收益上限不低于严格防逆流收益（防逆流模式）
            if not scenario["allow_grid_export"]:
                assert float(res_free.yearly["gross_arbitrage_yuan"].iloc[0]) >= float(res_lp.yearly["gross_arbitrage_yuan"].iloc[0]) - 1.0

    def test_rule_respects_load_constraints_without_lp(self):
        cfg = _base_cfg(
            dispatch={"strategy": "rule", "interval_minutes": 60},
            load={"enabled": True, "source_type": "preset", "preset_key": "commercial_evening", "allow_grid_export": False, "source_note": "演示负荷"},
            financial={"project_years": 1, "demand_charge_price_yuan_per_kw_month": 0.0},
        )
        res = simulate_project(cfg)
        h = res.hourly(1)
        assert float((h["discharge_power_kw"] - h["load_kw"]).max()) <= 1e-6
        assert float(h["net_load_kw"].min()) >= -1e-6

    def test_fine_interval_30min_with_load_energy_balance(self):
        cfg = _base_cfg(
            dispatch={"strategy": "lp", "interval_minutes": 30},
            load={"enabled": True, "source_type": "preset", "preset_key": "daytime_factory", "allow_grid_export": True, "feed_in_tariff_yuan_per_kwh": 0.25, "source_note": "演示负荷"},
            financial={"project_years": 1, "demand_charge_price_yuan_per_kw_month": 30.0},
        )
        res = simulate_project(cfg)
        assert len(res.hourly(1)) == 17520
        h = res.hourly(1)
        eta_c, eta_d = cfg.battery.charge_efficiency, cfg.battery.discharge_efficiency
        assert np.allclose(h["soc_kwh"] - h["soc_start_kwh"], eta_c * h["charge_grid_kwh"] - h["discharge_grid_kwh"] / eta_d, atol=1e-6)
        assert float((h["self_use_discharge_kwh"] + h["export_discharge_kwh"] - h["discharge_grid_kwh"]).abs().max()) < 1e-6


class TestNegativePriceAndPhysicalCache:
    def test_negative_price_preset_dispatch_behavior(self):
        preset = get_preset("spot_negative_price")
        assert preset.is_official is False and "演示数据" in preset.source_note
        assert len(preset.rules) >= 5
        cfg = preset.to_config()  # 使用预设默认 10 年测算期（深谷 -0.08 至尖峰 1.32 形态下 10 年 IRR 为正）
        res = simulate_project(cfg)
        assert res.metrics["irr"] is not None and res.metrics["irr"] > 0
        # 负电价时段充电电价确实为负：核对平均充电电价为正但低谷电价表本身含负值，且存在按负电价充电的区间
        h = res.hourly(1)
        neg_mask = h["price"] < 0
        assert bool(neg_mask.any()), "负电价预设全年应包含负电价时段"
        assert float(h.loc[neg_mask, "charge_grid_kwh"].sum()) > 0, "LP 应主动在负电价时段充电（购电获得补偿）"
        assert float(h["price"].min()) < 0

        # 价差缩放 factor=0 时全平价 -> 无套利价差，且不会崩
        df0 = build_price_series(cfg.tariff_rules, 2025, 60)
        scaled = scale_price_spread(df0, 0.0)
        assert np.allclose(scaled.to_numpy(), scaled.to_numpy()[0])

    def test_physical_cache_equivalence_for_pure_financial_params(self):
        cfg = _base_cfg(
            financial={"project_years": 4, "demand_charge_price_yuan_per_kw_month": 42.0},
            load={"enabled": True, "source_type": "preset", "preset_key": "daytime_factory", "allow_grid_export": True, "feed_in_tariff_yuan_per_kwh": 0.35, "source_note": "演示负荷"},
        )
        physical = run_physical_simulation(cfg)
        fin_overrides = {
            "unit_cost_yuan_per_wh": 0.92,
            "annual_om_rate": 0.022,
            "om_escalation_rate": 0.03,
            "discount_rate": 0.105,
            "residual_value_rate": 0.07,
            "revenue_share": 0.85,
            "additional_capex_yuan": 50000.0,
        }
        cfg_new_fin = cfg.clone_with(financial=fin_overrides)
        from_cache = run_project_from_physical(physical, cfg_new_fin)
        full_run = simulate_project(cfg_new_fin, keep_hourly=True)

        pd.testing.assert_frame_equal(from_cache.yearly, full_run.yearly)
        pd.testing.assert_frame_equal(from_cache.cashflow, full_run.cashflow)
        assert from_cache.warnings == full_run.warnings
        assert from_cache.config_hash == cfg_new_fin.fingerprint()
        for k, v in full_run.metrics.items():
            if v is None:
                assert from_cache.metrics[k] is None
            else:
                assert from_cache.metrics[k] == pytest.approx(v, rel=1e-12, abs=1e-9), f"指标 {k} 不一致"


class TestEdgeCasesRobustness:
    def test_evaluate_financials_empty_years_keeps_schema(self):
        cfg = _base_cfg()
        fe = evaluate_financials([], cfg)
        ydf, cdf, metrics = fe.yearly, fe.cashflow, fe.metrics
        assert len(ydf) == 0 and list(ydf.columns) != []
        assert "demand_savings_yuan" in ydf.columns and "total_gross_benefit_yuan" in ydf.columns
        assert list(cdf.columns) == ["period", "time_years", "description", "cash_flow_yuan", "discount_factor", "discounted_cf_yuan", "cumulative_cf_yuan", "cumulative_discounted_cf_yuan"]
        assert metrics["irr"] is None and metrics["first_year_soh"] is None and metrics["final_soh"] is None
        # cashflow 仅含第 0 年初始投资支出
        assert len(cdf) == 1 and float(cdf["cash_flow_yuan"].iloc[0]) == -metrics["capex_total_yuan"]

    def test_flat_price_zero_dispatch_no_division_error(self):
        # 平电价（价差为 0）导致无正套利空间 -> 全年零充放 -> 实际往返效率应为 None 而非除零
        cfg = _base_cfg(tariff_rules=(TariffRule("平", "00:00", "24:00", 0.6),))
        res = simulate_project(cfg)
        assert res.metrics["actual_ac_round_trip_efficiency"] is None
        assert float(res.yearly["charge_grid_kwh"].sum()) == pytest.approx(0.0, abs=1e-6)
        assert float(res.yearly["discharge_grid_kwh"].sum()) == pytest.approx(0.0, abs=1e-6)
        # 即便全年零充放，首年净现金流仍应准确等于分成后 0 − 辅助用电 − 运维（不为 NaN）
        assert np.isfinite(res.metrics["first_year_net_cash_flow_yuan"])



class TestPhysicalCacheKeySafety:
    def test_only_pure_financial_whitelist_changes_not_physical_key(self):
        cfg = _base_cfg(
            financial={"project_years": 3, "demand_charge_price_yuan_per_kw_month": 35.0},
            load={"enabled": True, "source_type": "preset", "preset_key": "daytime_factory", "allow_grid_export": False, "source_note": "演示负荷"},
        )
        k0 = physical_cache_key(cfg, 1.0)
        # 7 个白名单纯财务参数变化 -> 物理键不变
        k_fin = physical_cache_key(
            cfg.clone_with(financial={"unit_cost_yuan_per_wh": 1.5, "discount_rate": 0.12, "revenue_share": 0.8, "additional_capex_yuan": 99999.0}),
            1.0,
        )
        assert k_fin == k0
        # 虽属 financial 分组但影响物理 summary 或 LP 的字段变化 -> 物理键必须变！
        for bad_override in (
            {"auxiliary_power_kw": 5.0},
            {"tariff_escalation_rate": 0.03},
            {"wear_cost_yuan_per_kwh": 0.05},
            {"demand_charge_price_yuan_per_kw_month": 50.0},
            {"project_years": 5},
        ):
            assert physical_cache_key(cfg.clone_with(financial=bad_override), 1.0) != k0, f"漏剔除风险：{bad_override}"
        # 价差倍数与电池/负荷参数变化也改变物理键
        assert physical_cache_key(cfg, 1.1) != k0
        assert physical_cache_key(cfg.clone_with(load={"max_grid_import_kw": 600.0}), 1.0) != k0

        # 缓存复用物理结果在改变需量电价时必须重算物理（demand_savings 不同，正确性由物理键区分保证）
        phys = run_physical_simulation(cfg)
        r_cached = run_project_from_physical(phys, cfg.clone_with(financial={"unit_cost_yuan_per_wh": 1.4, "discount_rate": 0.11}))
        r_full = simulate_project(cfg.clone_with(financial={"unit_cost_yuan_per_wh": 1.4, "discount_rate": 0.11}))
        assert r_cached.metrics["irr"] == pytest.approx(r_full.metrics["irr"], rel=1e-12)


def test_physical_cache_key_roundtrip_and_financial_reuse() -> None:
    """回归测试：physical_cache_key 的 physical_config 可被 SimulationConfig.from_dict 合法重建，且物理缓存复算财务结果与直接仿真完全一致。"""
    import json

    from bess_arbitrage.simulation import (
        physical_cache_key,
        run_physical_simulation,
        run_project_from_physical,
        simulate_project,
    )

    base = get_preset("two_charge_two_discharge").to_config().clone_with(
        financial={"project_years": 3},
        load={"enabled": True, "preset_key": "commercial_evening", "allow_grid_export": True, "feed_in_tariff_yuan_per_kwh": 0.28},
    )
    key1 = physical_cache_key(base)
    payload = json.loads(key1)
    rebuilt = SimulationConfig.from_dict(payload["physical_config"])
    phys = run_physical_simulation(rebuilt, spread_multiplier=payload["spread_multiplier"])

    # 修改 7 项白名单纯财务参数，缓存键不变，直接复用 phys 与全量 simulate_project 结果完全一致
    fin_changed = {
        "unit_cost_yuan_per_wh": 1.37,
        "annual_om_rate": 0.023,
        "om_escalation_rate": 0.02,
        "discount_rate": 0.11,
        "residual_value_rate": 0.04,
        "revenue_share": 0.82,
        "additional_capex_yuan": 120000.0,
    }
    cfg2 = base.clone_with(financial=fin_changed)
    assert physical_cache_key(cfg2) == key1
    from_cache = run_project_from_physical(phys, cfg2)
    direct = simulate_project(cfg2, keep_hourly=False, max_workers=1)
    for k, v in direct.metrics.items():
        if isinstance(v, (int, float)) and v is not None:
            assert from_cache.metrics[k] == pytest.approx(v, rel=1e-10, abs=1e-6), k
        else:
            assert from_cache.metrics[k] == v, k
    pd.testing.assert_frame_equal(from_cache.yearly, direct.yearly)
    pd.testing.assert_frame_equal(from_cache.cashflow, direct.cashflow)
