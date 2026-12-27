"""Streamlit 界面端到端测试（AppTest 无头运行，无需浏览器）。"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def app_test():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    return at


def test_initial_render_tabs_metrics_and_handcheck(app_test):
    assert not app_test.exception
    assert len(app_test.tabs) == 11
    assert len(app_test.metric) >= 8
    # 手算复核卡片必须显示“完全一致”
    success_texts = [s.value for s in app_test.success]
    assert any("完全一致" in s for s in success_texts), f"手算卡片未通过：{success_texts}"
    assert any("手算算例 2" in s and "完全一致" in s for s in success_texts), f"手算算例 2 卡片未通过：{success_texts}"
    # 教学演示电价标注必须醒目可见
    infos = " ".join(i.value for i in app_test.info)
    warnings = " ".join(w.value for w in app_test.warning)
    assert "教学演示电价" in (infos + warnings)
    assert "演示数据" in (infos + warnings)


def test_strategy_compare_button_renders_daily_chart_and_metrics() -> None:
    """点击“运行 LP vs 规则策略对比”后必须无异常渲染对比表、结论与典型日曲线，且切换日期正常。"""
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    btn = next(b for b in at.button if "LP vs 规则策略对比" in b.label)
    btn.click()
    at.run(timeout=180)
    assert not at.exception, [e.value for e in at.exception]

    # 对比收益差必须与直接调用引擎得到的差额一致（口径一致）
    base_cfg = get_preset("two_charge_two_discharge").to_config()
    lp_res = simulate_project(base_cfg.clone_with(dispatch={"strategy": "lp"}), keep_hourly=False)
    rule_res = simulate_project(base_cfg.clone_with(dispatch={"strategy": "rule"}), keep_hourly=False)
    diff_wan = (
        lp_res.metrics["first_year_gross_arbitrage_yuan"]
        - rule_res.metrics["first_year_gross_arbitrage_yuan"]
    ) / 1e4
    assert any(f"{diff_wan:+.2f} 万元" in s.value for s in at.success)

    date_sb = next(s for s in at.selectbox if s.key == "cmp_chart_date")
    assert str(date_sb.value) == "2025-07-15"
    # 切换到另一个交易日，确保曲线重绘不报错
    date_sb.set_value("2025-01-15")
    at.run(timeout=180)
    assert not at.exception, [e.value for e in at.exception]



def test_parameter_update_preset_switch_and_invalid_fallback():
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=180)
    at.run()
    assert not at.exception

    # 单价从 1.05 提高到 1.5，IRR 应下降
    irr_before = next(m.value for m in at.metric if m.label == "全投资税前 IRR")
    unit_input = next(n for n in at.number_input if n.key == "f_unit_cost")
    unit_input.set_value(1.5)
    at.run()
    assert not at.exception
    irr_after = next(m.value for m in at.metric if m.label == "全投资税前 IRR")
    assert float(irr_after.rstrip("%")) < float(irr_before.rstrip("%"))

    # 不合法 SOC 输入：提示错误且不抛未处理异常
    for n in at.number_input:
        if n.key == "b_min_soc_pct":
            n.set_value(95.0)
        elif n.key == "b_max_soc_pct":
            n.set_value(80.0)
    at.run()
    assert not at.exception
    assert any("未通过校验" in e.value for e in at.error)

    # 载入预设 2 复位为合法输入
    sel = next(s for s in at.selectbox if s.key == "preset_selector")
    sel.set_value("cross_midnight_single_cycle")
    btn = next(b for b in at.button if "载入所选示例场景" in b.label)
    btn.click()
    at.run()
    assert not at.exception
    # 与引擎直接计算首年毛收益（万元）对齐
    cfg = get_preset("cross_midnight_single_cycle").to_config()
    res = simulate_project(cfg, keep_hourly=False, max_workers=1)
    expected_gross_wan = f"{res.metrics['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元"
    gross_metric = next(m.value for m in at.metric if m.label == "首年毛套利收益")
    assert gross_metric == expected_gross_wan


def test_combo_load_demand_negative_price_and_sizing() -> None:
    """端到端覆盖 v0.2.0 三大新场景：日间防逆流+需量协同、现货午间负电价、容量×时长配比寻优。"""
    import pandas as pd

    from bess_arbitrage.ui_state import config_from_state

    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=240)
    at.run()
    assert not at.exception, [e.value for e in at.exception]

    # 1) 一键组合场景：日间工厂防逆流 + 需量协同（应出现需量节省 KPI，且与引擎一致）
    btn_day = next(b for b in at.button if "日间工厂防逆流与需量协同" in b.label)
    btn_day.click()
    at.run(timeout=240)
    assert not at.exception, [e.value for e in at.exception]
    assert not [e for e in at.error if "未通过校验" in e.value], [e.value for e in at.error]

    st_snapshot = dict(at.session_state)
    cfg_day = config_from_state(st_snapshot)
    assert cfg_day.load.enabled and not cfg_day.load.allow_grid_export and cfg_day.load.max_grid_import_kw == 950.0
    res_day = simulate_project(cfg_day, keep_hourly=False, max_workers=1)
    gross_expected = f"{res_day.metrics['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元"
    gross_actual = next(m.value for m in at.metric if m.label == "首年毛套利收益")
    assert gross_actual == gross_expected, (gross_actual, gross_expected)
    assert any(m.label == "首年需量电费节省" for m in at.metric)

    # 2) 现货午间负电价预设
    sel = next(s for s in at.selectbox if s.key == "preset_selector")
    sel.set_value("spot_negative_price")
    btn_load = next(b for b in at.button if b.label == "载入所选示例场景")
    btn_load.click()
    at.run(timeout=240)
    assert not at.exception, [e.value for e in at.exception]
    cfg_spot = get_preset("spot_negative_price").to_config().clone_with(
        dispatch={"charge_labels": ("谷", "深谷"), "discharge_labels": ("尖峰", "峰")}
    )
    res_spot = simulate_project(cfg_spot, keep_hourly=False, max_workers=1)
    gross_spot_expected = f"{res_spot.metrics['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元"
    gross_spot_actual = next(m.value for m in at.metric if m.label == "首年毛套利收益")
    assert gross_spot_actual == gross_spot_expected, (gross_spot_actual, gross_spot_expected)
    assert any("负电价时段" in s.value for s in at.success)

    # 3) 大容量余电上网拆分演示按钮：自用率 KPI 与引擎一致（约 88.9%）
    btn_surplus = next(b for b in at.button if "大容量余电上网拆分演示" in b.label)
    btn_surplus.click().run()
    assert not at.exception
    state_now = dict(at.session_state)
    cfg_surplus = config_from_state(state_now)
    from bess_arbitrage.scenarios import build_combo_config as _build_combo
    from bess_arbitrage.simulation import simulate_project as _sim

    assert cfg_surplus.to_dict() == _build_combo("surplus_export").to_dict()
    expected_su = _sim(cfg_surplus, keep_hourly=False).metrics["first_year_self_use_ratio"] * 100
    su_metrics = [m for m in at.metric if m.label == "首年放电自用比例"]
    assert su_metrics and su_metrics[0].value == f"{expected_su:.1f}%"

    # 3) 容量配比寻优（小规模网格确保测试快速且确定）
    next(t for t in at.text_input if t.key == "sz_caps_text").set_value("600, 1200")
    next(t for t in at.text_input if t.key == "sz_durs_text").set_value("2")
    next(b for b in at.button if b.key == "run_sizing_btn").click()
    at.run(timeout=300)
    assert not at.exception, [e.value for e in at.exception]
    df_sz = at.session_state["sizing_df"]
    assert isinstance(df_sz, pd.DataFrame) and len(df_sz) >= 2
    assert any(m.label == "NPV 最优配比" for m in at.metric)
