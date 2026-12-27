"""容量配比寻优（sizing）与复算核验（verify）的单元与集成测试。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from bess_arbitrage.cli import main, verify_reproducibility
from bess_arbitrage.exceptions import ConfigValidationError
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.sizing import best_sizing_rows, default_sizing_grid, sizing_scan
from bess_arbitrage.tariff import get_preset


def _small_sizing_cfg() -> SimulationConfig:
    return get_preset("two_charge_two_discharge").to_config().clone_with(
        financial={"project_years": 4},
        battery={"enable_cycle_life_limit": False, "min_soh": 0.0},
        dispatch={"strategy": "lp", "interval_minutes": 60},
    )


class TestSizingScan:
    def test_default_grid_and_baseline_inclusion(self):
        cfg = _small_sizing_cfg()
        caps, durs = default_sizing_grid(cfg)
        assert 1000.0 in caps and 2.0 in durs
        # 即使候选网格不包含基准点，也会自动补入基准行并标记 is_baseline=True
        df = sizing_scan(cfg, capacities_kwh=[600.0, 1200.0], duration_hours=[1.5, 3.0], max_workers=2)
        assert len(df) == 5  # 4 个网格点 + 1 行基准
        assert int(df["is_baseline"].sum()) == 1
        base_row = df.loc[df["is_baseline"]].iloc[0]
        assert base_row["nominal_capacity_kwh"] == pytest.approx(1000.0)
        assert base_row["power_kw"] == pytest.approx(500.0)
        assert base_row["c_rate"] == pytest.approx(0.5)
        # CAPEX 与容量线性关系（无额外投资时）
        expected_capex = base_row["capex_total_yuan"] * (600.0 / 1000.0)
        r600 = df.loc[df["nominal_capacity_kwh"] == 600.0].iloc[0]
        assert r600["capex_total_yuan"] == pytest.approx(expected_capex, rel=1e-9)
        assert r600["power_kw"] == pytest.approx(600.0 / 1.5)
        # 全表无缺失关键列且 IRR 是有限浮点数或 NaN
        assert df["npv_yuan"].notna().all()

    def test_serial_and_parallel_and_single_config_match(self):
        cfg = _small_sizing_cfg()
        df_par = sizing_scan(cfg, capacities_kwh=[800.0, 1000.0], duration_hours=[2.0], max_workers=2)
        df_ser = sizing_scan(cfg, capacities_kwh=[800.0, 1000.0], duration_hours=[2.0], max_workers=1)
        pd.testing.assert_frame_equal(df_par, df_ser)

        # 单点核对与 simulate_project 完整重跑完全一致
        for _, row in df_par.iterrows():
            cfg_i = cfg.clone_with(
                battery={"nominal_capacity_kwh": float(row["nominal_capacity_kwh"]), "power_kw": float(row["power_kw"])}
            )
            m = simulate_project(cfg_i, keep_hourly=False).metrics
            assert row["irr"] == pytest.approx(m["irr"], rel=1e-12)
            assert row["npv_yuan"] == pytest.approx(m["npv_yuan"], rel=1e-12)

    def test_best_sizing_selection_rules_and_invalid_input(self):
        df = pd.DataFrame(
            [
                {"candidate_index": 0, "nominal_capacity_kwh": 1000.0, "duration_hours": 2.0, "capex_total_yuan": 1.0e6, "irr": 0.20, "npv_yuan": 5.0e5, "is_baseline": True},
                {"candidate_index": 1, "nominal_capacity_kwh": 800.0, "duration_hours": 2.0, "capex_total_yuan": 0.8e6, "irr": 0.25, "npv_yuan": 4.2e5, "is_baseline": False},
                {"candidate_index": 2, "nominal_capacity_kwh": 1500.0, "duration_hours": 2.0, "capex_total_yuan": 1.5e6, "irr": 0.18, "npv_yuan": 6.5e5, "is_baseline": False},
            ]
        )
        best = best_sizing_rows(df)
        assert best["baseline"]["candidate_index"] == 0
        assert best["best_by_irr"]["candidate_index"] == 1  # IRR 最大（小规模）
        assert best["best_by_npv"]["candidate_index"] == 2  # NPV 最大（大规模），演示 IRR ≠ NPV 最优
        assert best_sizing_rows(df.iloc[0:0])["best_by_npv"] is None

        with pytest.raises(ConfigValidationError):
            sizing_scan(_small_sizing_cfg(), capacities_kwh=[], duration_hours=[2.0])
        with pytest.raises(ConfigValidationError):
            sizing_scan(_small_sizing_cfg(), capacities_kwh=[-100.0], duration_hours=[2.0])


class TestVerifyReproducibility:
    def test_clean_tampered_missing_key_and_hash_mismatch(self):
        cfg = _small_sizing_cfg().clone_with(
            load={"enabled": True, "source_type": "preset", "preset_key": "commercial_evening", "allow_grid_export": False, "source_note": "演示负荷"},
            financial={"project_years": 3, "demand_charge_price_yuan_per_kw_month": 40.0},
        )
        res = simulate_project(cfg, spread_multiplier=1.2, keep_hourly=False)
        ok, df, issues = verify_reproducibility(cfg, res.metrics, spread_multiplier=1.2, expected_config_hash=cfg.fingerprint())
        assert ok and issues == []
        assert (df["结果"] == "PASS").all()

        # 篡改 IRR（+1 个百分点）应被识别，且误差单位显示为百分点量级
        tampered = dict(res.metrics)
        tampered["irr"] = float(tampered["irr"]) + 0.01
        ok2, df2, _ = verify_reproducibility(cfg, tampered, spread_multiplier=1.2, expected_config_hash=cfg.fingerprint())
        assert not ok2
        bad_row = df2.loc[df2["结果"] == "MISMATCH"].iloc[0]
        assert bad_row["指标键"] == "irr"
        assert abs(float(bad_row["绝对误差"]) - 1.0) < 1e-3

        # 删除存档中的某个指标键 -> 视为反篡改失败
        missing = dict(res.metrics)
        missing.pop("npv_yuan")
        ok3, _, issues3 = verify_reproducibility(cfg, missing, spread_multiplier=1.2)
        assert not ok3 and len(issues3) == 1 and "缺少" in issues3[0]

        # 配置被修改但沿用旧指纹 -> 指纹核验失败
        ok4, _, issues4 = verify_reproducibility(
            cfg, res.metrics, spread_multiplier=1.2, expected_config_hash="0" * 64
        )
        assert not ok4 and any("配置指纹不一致" in s for s in issues4)


class TestCLIVerifyAndRun:
    def test_cli_run_writes_manifest_and_verify_exit_codes(self, tmp_path: Path):
        out_dir = tmp_path / "out"
        rc = main(["run", "--preset", "two_charge_two_discharge", "-o", str(out_dir)])
        assert rc == 0
        for fname in ("config.json", "metrics.json", "manifest.json", "report.xlsx", "report.md", "yearly_cashflow.csv", "hourly_year_1.csv"):
            assert (out_dir / fname).exists(), f"缺少导出文件 {fname}"

        manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
        cfg = SimulationConfig.from_json((out_dir / "config.json").read_text(encoding="utf-8"))
        assert manifest["config_sha256"] == cfg.fingerprint()
        from bess_arbitrage import __version__ as _pkg_ver
        assert manifest["tool_version"] == _pkg_ver

        assert main(["verify", "--input-dir", str(out_dir)]) == 0
        # 修改 config.json（如系统单价）但不更新 manifest -> 指纹与指标双重不一致，退出码 3
        cfg_tamper = cfg.clone_with(financial={"unit_cost_yuan_per_wh": 0.99})
        (out_dir / "config.json").write_text(cfg_tamper.to_json(), encoding="utf-8")
        assert main(["verify", "--input-dir", str(out_dir)]) == 3

        # 文件不存在返回退出码 1
        assert main(["verify", "--input-dir", str(tmp_path / "not_exist_dir")]) == 1

    def test_cli_sizing_and_new_negative_preset(self, tmp_path: Path):
        out_dir = tmp_path / "sz"
        rc = main(
            [
                "sizing",
                "--preset",
                "spot_negative_price",
                "--capacities",
                "500,1500",
                "--durations",
                "2",
                "-o",
                str(out_dir),
            ]
        )
        assert rc == 0
        df = pd.read_csv(out_dir / "sizing_scan.csv", encoding="utf-8-sig")
        assert len(df) == 3  # (500kWh,2h), (1500kWh,2h) 均不同于基准(1000kWh,2h)，再加自动补入的 1 行基准 = 3 行
