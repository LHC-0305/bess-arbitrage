"""v0.3.0 深度扩展能力的跨模块集成与界面端到端测试（CLI / Excel / HTML / Streamlit 口径一致性）。"""

from __future__ import annotations

import io
import json
import re
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from bess_arbitrage.analytics_summary import (
    bill_summary_df,
    build_default_extended_pack,
    build_extended_tables,
    financing_summary_df,
    life_summary_df,
    policy_overview_comparison_df,
    policy_ratios_table,
    write_extended_outputs,
)
from bess_arbitrage.billing import BillingParams, compare_basic_charge_modes
from bess_arbitrage.cli import main
from bess_arbitrage.export import export_excel_bytes
from bess_arbitrage.financing import FinancingParams, compute_financing_report
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.policy_tariffs import OFFICIAL_POLICIES, policy_to_config
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.ui_state import config_from_state, state_from_config
from bess_arbitrage.webapp import _cached_html_bytes

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def load_project_result():
    return simulate_project(build_combo_config("daytime_demand"), keep_hourly=True)


class TestAnalyticsSummaryAndExports:
    def test_summary_tables_are_pure_string_columns(self, load_project_result):
        res = load_project_result
        fin = compute_financing_report(res, FinancingParams())
        from bess_arbitrage.billing import compute_monthly_bill
        from bess_arbitrage.degradation_life import analyze_project_year_life

        dfs = [
            financing_summary_df(fin, unlevered_pretax_irr=res.metrics["irr"]),
            bill_summary_df(compute_monthly_bill(res, BillingParams())),
            life_summary_df(analyze_project_year_life(res)),
        ]
        for df in dfs:
            assert list(df.columns) == ["指标名称", "数值", "口径说明"]
            assert len(df) >= 10
            for col in df.columns:
                assert df[col].map(lambda x: isinstance(x, str)).all()

        # 摘要中格式化后的资本金 IRR 与指标真实值完全一致（不重新估算）
        target_pct = f"{fin.metrics['equity_irr'] * 100:.2f}%"
        fin_df = dfs[0]
        row_irr = fin_df.loc[fin_df["指标名称"] == "资本金 IRR（股东权益口径）", "数值"].iloc[0]
        assert row_irr == target_pct

    def test_policy_comparison_and_ratios_math(self):
        b, c = 0.72, 0.11
        ov = policy_overview_comparison_df(b, c)
        assert len(ov) == 4 and set(ov["省份/地区"]) == {p.province for p in OFFICIAL_POLICIES.values()}
        for key, pol in OFFICIAL_POLICIES.items():
            tbl = policy_ratios_table(key, b, c)
            for _, row in tbl.iterrows():
                pt = row["时段类型"]
                assert row["官方浮动系数 k"] == pytest.approx(round(pol.ratios[pt], 6), abs=1e-12)
                assert row["计算电价(元/kWh)"] == pytest.approx(round(b * pol.ratios[pt] + c, 6), abs=1e-9)
            # 静态展开的年小时总和恰好 8760（平年无遗漏无重叠）
            assert sum(tbl["平年代表小时数(h)"].tolist()) == pytest.approx(8760.0)

    def test_build_extended_tables_and_excel_sheets(self, load_project_result):
        res = load_project_result
        fin, bill, life = build_default_extended_pack(res)
        tables = build_extended_tables(res, financing_report=fin, bill_result=bill, life_analysis=life, policy_key="js_2024_574")
        assert {"月度账单前后对比", "账单现金流对账桥", "投融资指标汇总", "投融资逐年明细", "雨流寿命指标", "DOD寿命分箱分布", "政策浮动系数表"} <= set(tables.keys())
        for k, df in tables.items():
            assert len(k) <= 31 and isinstance(df, pd.DataFrame) and len(df) > 0

        xbytes = export_excel_bytes(res, hourly_year=1, extra_tables=tables)
        wb = openpyxl.load_workbook(io.BytesIO(xbytes), read_only=True)
        names = set(wb.sheetnames)
        for expected in ("测算摘要", "年度经济测算", "现金流与折现", "逐时仿真明细", "月度账单前后对比", "账单现金流对账桥", "投融资指标汇总", "投融资逐年明细", "DOD寿命分箱分布"):
            assert expected in names
        # 核心逐时仿真明细列数不受扩展表影响（与旧契约一致）
        import openpyxl as _ox

        wb2 = _ox.load_workbook(io.BytesIO(xbytes))
        assert wb2["逐时仿真明细"].max_column == len(res.hourly(1).columns) + 1
        wb.close()
        wb2.close()

    def test_write_extended_outputs_and_lazy_html_bytes(self, load_project_result, tmp_path: Path):
        res = load_project_result
        fin, bill, life = build_default_extended_pack(res)
        names = write_extended_outputs(
            res, tmp_path, financing_report=fin, bill_result=bill, life_analysis=life, policy_key="sd_2026_68"
        )
        assert "report.html" in names and "financing_schedule.csv" in names and "monthly_bill_year_1.csv" in names and "rainflow_dod_bins.csv" in names
        html = (tmp_path / "report.html").read_text(encoding="utf-8")
        assert "模型指标以实际运行为准" in html
        assert "鲁发改价格函〔2026〕68号" in html  # 政策溯源文号写入 HTML
        assert re.findall(r"<script[^>]*\ssrc\s*=", html, flags=re.IGNORECASE) == []

        # 延迟 callable 包装生成相同口径的 HTML（含同一份政策卡片与相同的真实 KPI 指标值）
        cfg_json = res.config.to_json()
        fp_json = json.dumps(vars(FinancingParams()), sort_keys=True, ensure_ascii=False)
        bp_json = json.dumps(vars(BillingParams()), sort_keys=True, ensure_ascii=False)
        lazy_bytes = _cached_html_bytes(cfg_json, fp_json, bp_json, 1, 1.0, True, "sd_2026_68")
        assert isinstance(lazy_bytes, bytes) and len(lazy_bytes) > 1_000_000
        lazy_txt = lazy_bytes.decode("utf-8")
        assert "鲁发改价格函〔2026〕68号" in lazy_txt and "模型指标以实际运行为准" in lazy_txt
        # 股权 IRR 与账单年节省（万元/百分比格式）在两个报告文件中一致
        eq_irr_txt = f"{fin.metrics['equity_irr']:.2%}"
        assert eq_irr_txt in lazy_txt and eq_irr_txt in html


class TestPolicyUIStateRoundTrip:
    @pytest.mark.parametrize("pkey", sorted(OFFICIAL_POLICIES.keys()))
    def test_policy_config_roundtrips_through_streamlit_state(self, pkey):
        cfg = policy_to_config(pkey, floating_base_yuan_per_kwh=0.68, fixed_component_yuan_per_kwh=0.05)
        st_dict = state_from_config(cfg)
        cfg_back = config_from_state(st_dict)
        assert cfg_back.to_dict() == cfg.to_dict()
        if pkey == "sd_2026_68":
            assert cfg_back.dispatch.charge_labels == ("深谷", "谷")
            assert "深谷" in {r.period_type for r in cfg_back.tariff_rules}
        if pkey == "js_2024_574":
            assert cfg_back.dispatch.interval_minutes == 30


class TestCLIV030Integration:
    def test_run_outputs_html_financing_and_verify_still_passes(self, tmp_path: Path):
        out = tmp_path / "out_preset"
        rc = main(["run", "--preset", "two_charge_two_discharge", "-o", str(out), "--loan-ratio", "0.5", "--tax-free-years", "3", "--tax-half-years", "3"])
        assert rc == 0
        for fn in ("report.html", "financing_summary.csv", "financing_schedule.csv", "rainflow_dod_bins.csv", "manifest.json"):
            assert (out / fn).exists()
        manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
        for fn in ("report.html", "financing_summary.csv", "rainflow_dod_bins.csv", "manifest.json"):
            assert fn in manifest["files"]
        fin_txt = (out / "financing_summary.csv").read_text(encoding="utf-8-sig")
        assert "50.0%" in fin_txt  # 贷款比例参数已真实生效
        assert main(["verify", "--input-dir", str(out)]) == 0
        # 未启用负荷时不生成月度账单 CSV，不报错
        assert not (out / "monthly_bill_year_1.csv").exists()

    def test_run_invalid_financing_or_b_price_returns_2(self, tmp_path: Path):
        assert main(["run", "--preset", "two_charge_two_discharge", "-o", str(tmp_path / "bad1"), "--loan-ratio", "0.99"]) == 2
        assert not (tmp_path / "bad1" / "manifest.json").exists()
        assert main(["policies", "--key", "sd_2026_68", "--base-price", "0", "-o", str(tmp_path / "zero_b.json")]) == 2
        assert not (tmp_path / "zero_b.json").exists()

    def test_policies_list_export_force_and_run(self, tmp_path: Path, capsys):
        assert main(["policies"]) == 0
        assert "鲁发改价格函〔2026〕68号" in capsys.readouterr().out

        jf = tmp_path / "js_policy.json"
        assert main(["policies", "--key", "js_2024_574", "--base-price", "0.8", "--fixed-price", "0.0", "-o", str(jf)]) == 0
        cfg = SimulationConfig.from_json(jf.read_text(encoding="utf-8"))
        assert cfg.dispatch.interval_minutes == 30
        assert any(abs(r.price - 0.8 * 1.7196) < 1e-6 for r in cfg.tariff_rules)

        # 不覆盖保护
        assert main(["policies", "--key", "js_2024_574", "-o", str(jf)]) == 2
        assert main(["policies", "--key", "js_2024_574", "-o", str(jf), "--force"]) == 0

        # 总览导出 CSV
        csv_out = tmp_path / "overview.csv"
        assert main(["policies", "-o", str(csv_out)]) == 0
        assert pd.read_csv(csv_out).shape[0] == 4

        # --run 模式使用 --output 作为输出目录
        run_out = tmp_path / "pol_run"
        assert main(["policies", "--key", "gd_2021_331", "--run", "--output", str(run_out)]) == 0
        assert (run_out / "report.html").exists() and (run_out / "config.json").exists()
        assert main(["verify", "--input-dir", str(run_out)]) == 0


class TestStreamlitV030E2E:
    """共享单个 AppTest 实例串行验证第 8 页各面板、政策一键载入与计费方式比选（控制运行耗时）。"""

    @pytest.fixture(scope="class")
    def app(self):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=240)
        at.run()
        return at

    def test_01_initial_tabs_and_four_views(self, app):
        assert not app.exception
        assert len(app.tabs) == 11
        assert any(t.label == "💳 账单·投融资·寿命" for t in app.tabs)

        # 四个子视图依次切换无异常
        for view in ("🏦 投融资杠杆与税务", "💳 月度账单与计费比选", "🔋 雨流循环寿命", "🏛️ 官方政策比例库"):
            app.radio(key="adv_view_selector").set_value(view)
            app.run(timeout=240)
            assert not app.exception, (view, [e.value for e in app.exception])

        # 当前停在政策库视图：应渲染官方文号与链接
        md_all = " ".join(m.value for m in app.markdown)
        success_all = " ".join(s.value for s in app.success)
        assert any(d in (success_all + md_all) for d in ("浙发改价格〔2026〕112号", "鲁发改价格函〔2026〕68号"))
        # 投融资视图 KPI 标签校验（切回检查）
        app.radio(key="adv_view_selector").set_value("🏦 投融资杠杆与税务")
        app.run(timeout=240)
        labels = [m.label for m in app.metric]
        assert "全投资税后 IRR" in labels and "资本金 IRR（含杠杆）" in labels and "最小偿债备付率 DSCR" in labels

        # 套用三免三减半
        btn_363 = next(b for b in app.button if "套用“三免三减半”" in b.label)
        btn_363.click()
        app.run(timeout=240)
        assert not app.exception
        assert int(app.number_input(key="v3_tax_free_years").value) == 3
        assert int(app.number_input(key="v3_tax_half_years").value) == 3

    def test_02_policy_sidebar_load_and_billing_mode_compare(self, app):
        # 1) 侧边栏载入江苏现行 426 两部制默认政策（60 分钟步长、无默认尖峰深谷）；315 工业情景步长另做纯函数核验
        app.selectbox(key="official_policy_selector").set_value("js_2025_426")
        app.run()
        app.button(key="btn_load_official_policy").click()
        app.run(timeout=240)
        assert not app.exception, [e.value for e in app.exception]
        cfg_js_main = config_from_state(dict(app.session_state))
        assert cfg_js_main.dispatch.interval_minutes == 60
        assert cfg_js_main.tariff_is_official is False
        assert {r.period_type for r in cfg_js_main.tariff_rules} == {"峰", "平", "谷"}

        from bess_arbitrage.policy_tariffs import policy_to_config as _p2c

        cfg_ind315 = _p2c("js_2025_426_ind315", floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10)
        assert cfg_ind315.dispatch.interval_minutes == 30
        assert any(r.period_type == "尖峰" for r in cfg_ind315.tariff_rules)

        # 2) 载入日间工厂负荷组合，切到月度账单视图做比选
        btn_day = next(b for b in app.button if "日间工厂防逆流与需量协同" in b.label)
        btn_day.click()
        app.run(timeout=240)
        app.radio(key="adv_view_selector").set_value("💳 月度账单与计费比选")
        app.run(timeout=240)
        assert not app.exception, [e.value for e in app.exception]
        labels = [m.label for m in app.metric]
        assert "账单口径年节省电费" in labels and "对账桥最大闭合残差" in labels
        res_gap_txt = next(m.value for m in app.metric if m.label == "对账桥最大闭合残差")
        assert float(res_gap_txt.replace("元", "").strip()) < 1e-6

        app.button(key="run_basic_mode_compare_btn").click()
        app.run(timeout=300)
        assert not app.exception, [e.value for e in app.exception]
        ui_cmp = app.session_state["v3_mode_compare_summary"]
        assert isinstance(ui_cmp, pd.DataFrame) and len(ui_cmp) >= 2

        # 与纯核心函数独立重算结果完全对账（不允许界面另起一套数）
        cfg_now = SimulationConfig.from_json(app.session_state["_current_config_json"])
        core_cmp = compare_basic_charge_modes(cfg_now)
        core_df = core_cmp["summary_df"]
        assert list(ui_cmp.columns) == list(core_df.columns)
        assert len(ui_cmp) == len(core_df)
        num_cols = list(ui_cmp.select_dtypes(include="number").columns)
        assert len(num_cols) >= 4
        for col in num_cols:
            assert ui_cmp[col].to_numpy() == pytest.approx(core_df[col].to_numpy(), rel=1e-9, abs=1e-6)
