"""Streamlit Web 界面主模块（v0.3.0，8 个顶层标签页）。

运行方式：
    streamlit run app.py

工程说明：
- **先核心后界面**：本模块只负责参数采集、调用 ``bess_arbitrage`` 核心纯函数与图表渲染，所有计算逻辑均在核心模块中；
- **物理 / 财务缓存解耦**：``_cached_physical`` 按物理参数 JSON 缓存逐时充放电仿真（物理参数不变时，改单价、运维费、折现率等
  纯财务参数直接走 ``run_project_from_physical`` 的快速财务重算，毫秒级返回）；
- **输入先于计算**：先渲染所有输入类标签页容器（电价、负荷、高级参数），再构造 ``SimulationConfig`` 并仿真，最后填充结果标签页，
  确保当次刷新即可看到最新结果，无滞后与状态回写陷阱；
- **容错回退**：参数非法（如 SOC 上下限交叉、典型日非 24 点、关口购电上限低于基础负荷导致 LP 不可行等）时展示中文原因，
  并保留上一次有效结果展示，方便用户定位修正。
"""

from __future__ import annotations

import calendar as cal_mod
import json
from collections.abc import Mapping
from dataclasses import asdict
from dataclasses import replace as dc_replace
from datetime import date, timedelta
from functools import partial
from typing import Any

import pandas as pd
import streamlit as st

from .analytics_summary import (
    build_extended_tables,
    build_v040_extended_tables,
    financing_summary_df,
    life_summary_df,
    policy_overview_comparison_df,
    policy_ratios_table,
)
from .billing import BillingParams, compare_basic_charge_modes, compute_monthly_bill
from .charts import (
    DEFAULT_DEMO_SOURCE_LABEL,
    cashflow_figure,
    config_source_label,
    daily_dispatch_figure,
    dod_life_distribution_figure,
    equity_jcurve_figure,
    heatmap_figure,
    load_netload_dispatch_figure,
    monthly_bill_comparison_figure,
    monthly_demand_figure,
    one_way_sensitivity_figure,
    seasonal_power_heatmap_figure,
    sizing_scan_figure,
    source_label_from_note,
    strategy_compare_daily_figure,
    tariff_preview_figure,
    tornado_figure,
    typical_load_preview_figure,
    yearly_degradation_figure,
)
from .degradation_life import analyze_project_year_life
from .exceptions import ConfigValidationError, DispatchError, TariffValidationError
from .export import (
    DISCLAIMER_TEXT,
    build_markdown_report,
    config_to_json_bytes,
    export_excel_bytes,
    export_hourly_csv,
    export_monthly_demand_csv,
    export_repro_bundle_zip_bytes,
    export_yearly_csv,
)
from .financing import (
    REPAYMENT_METHOD_LABELS,
    REPAYMENT_METHODS,
    FinancingParams,
    compute_financing_report,
)
from .hand_check import (
    build_hand_check_config,
    build_load_hand_check_config,
    expected_hand_check_values,
    expected_load_hand_check_values,
)
from .html_report import build_html_report, report_download_filename
from .labels import INTERVAL_COLUMN_LABELS
from .load_profile import (
    LOAD_PRESETS,
    annual_load_from_csv_bytes,
    build_demo_annual_hourly,
    build_monthly_demand_table,
    typical_load_from_csv_bytes,
    typical_load_from_dataframe,
    typical_load_to_csv_bytes,
)
from .models import SimulationConfig
from .policy_tariffs import OFFICIAL_POLICIES, get_official_policy, policy_to_config
from .scenarios import COMBO_SCENARIOS, build_combo_config, get_combo_spec
from .sensitivity import (
    FACTOR_META,
    baseline_factor_value,
    build_tornado_table,
    default_factor_values,
    one_way_sensitivity,
    pivot_sensitivity,
    two_way_sensitivity,
)
from .simulation import (
    PhysicalRun,
    ProjectResult,
    physical_cache_key,
    run_physical_simulation,
    run_project_from_physical,
    simulate_project,
)
from .sizing import best_sizing_rows, sizing_scan
from .tariff import (
    PRESET_TARIFFS,
    build_price_series,
    get_preset,
    rules_from_csv_bytes,
    rules_to_csv_bytes,
    rules_to_dataframe,
)
from .ui_state import LOAD_SOURCE_LABELS, STRATEGY_LABELS, config_from_state, state_from_config
from .webapp_v040 import collect_v040_export_tables, render_v040_decision_lab_tab
from .webapp_v050 import collect_v050_export_tables, render_v050_decision_lab_tab
from .webapp_v060 import collect_v060_export_tables, render_v060_decision_lab_tab

DEFAULT_PRESET_KEY = "two_charge_two_discharge"

PERCENT_METRICS_HELP = {
    "irr": "使全周期净现值 NPV=0 的折现率。模型为全投资税前口径，未计所得税、增值税及贷款利息。",
    "npv_yuan": "NPV = -CAPEX + Σ CF_t/(1+r)^t。NPV>0 表示项目收益超过设定折现率要求。",
    "static_payback_years": "累计未折现现金流回正的时间（年），按年内均匀发生做线性插值；未回正显示“未回收”。",
    "discounted_payback_years": "累计折现现金流回正的时间（年），考虑了资金时间价值。",
    "first_year_gross_arbitrage_yuan": "首年 Σ(自用抵扣电费+上网电费) − Σ(购电充电成本)（未含需量节省，未扣运维成本）。",
}


# ---------------------------------------------------------------------------
# 缓存函数（按 JSON 字符串缓存，避免自定义 dataclass 哈希差异）
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def _cached_physical(physical_key_json: str) -> PhysicalRun:
    """按纯物理参数 JSON 缓存物理充放电仿真。"""
    payload = json.loads(physical_key_json)
    cfg = SimulationConfig.from_dict(payload["physical_config"])
    return run_physical_simulation(cfg, spread_multiplier=float(payload.get("spread_multiplier", 1.0)))


@st.cache_data(show_spinner=False)
def _cached_simulate(config_json: str, keep_hourly: bool = True) -> ProjectResult:
    """完整项目测算（内部复用物理缓存，纯财务参数变化时跳过 LP 重解）。"""
    config = SimulationConfig.from_json(config_json)
    phys = _cached_physical(physical_cache_key(config))
    res = run_project_from_physical(phys, config)
    if not keep_hourly:
        ops_light = [dc_replace(op, intervals=None) for op in res.operations]
        res = dc_replace(res, operations=ops_light)
    return res


@st.cache_data(show_spinner=False)
def _cached_one_way(config_json: str, factor: str, values: tuple[float, ...]) -> pd.DataFrame:
    config = SimulationConfig.from_json(config_json)
    return one_way_sensitivity(config, factor, list(values))


@st.cache_data(show_spinner=False)
def _cached_two_way(
    config_json: str,
    row_factor: str,
    row_values: tuple[float, ...],
    col_factor: str,
    col_values: tuple[float, ...],
) -> pd.DataFrame:
    config = SimulationConfig.from_json(config_json)
    return two_way_sensitivity(config, row_factor, list(row_values), col_factor, list(col_values))


@st.cache_data(show_spinner=False)
def _cached_strategy_compare(config_json: str) -> pd.DataFrame:
    base = SimulationConfig.from_json(config_json)
    rows = []
    for strategy in ("lp", "rule"):
        cfg = base.clone_with(dispatch={"strategy": strategy})
        res = _cached_simulate(cfg.to_json(), keep_hourly=False)
        rows.append(
            {
                "strategy": strategy,
                "策略": STRATEGY_LABELS[strategy],
                "首年毛套利收益(万元)": res.metrics["first_year_gross_arbitrage_yuan"] / 1e4,
                "首年需量节省(万元)": (res.metrics.get("first_year_demand_savings_yuan") or 0.0) / 1e4,
                "首年总毛收益(万元)": (
                    res.metrics.get("first_year_total_gross_benefit_yuan")
                    or res.metrics["first_year_gross_arbitrage_yuan"]
                )
                / 1e4,
                "首年净现金流(万元)": res.metrics["first_year_net_cash_flow_yuan"] / 1e4,
                "IRR(%)": res.metrics["irr"] * 100 if res.metrics["irr"] is not None else None,
                "NPV(万元)": res.metrics["npv_yuan"] / 1e4,
                "静态回收期(年)": res.metrics["static_payback_years"],
                "首年EFC(次)": res.metrics["first_year_equivalent_cycles"],
            }
        )
    return pd.DataFrame(rows)


@st.cache_data(show_spinner=False)
def _cached_sizing(
    config_json: str,
    capacities: tuple[float, ...],
    durations: tuple[float, ...],
    max_workers: int,
) -> pd.DataFrame:
    config = SimulationConfig.from_json(config_json)
    return sizing_scan(config, capacities, durations, max_workers=max(1, int(max_workers)))


@st.cache_data(show_spinner=False)
def _cached_excel(
    config_json: str,
    sens_tables: tuple[tuple[str, pd.DataFrame], ...] | None = None,
    extra_tables: tuple[tuple[str, pd.DataFrame], ...] | None = None,
) -> bytes:
    res = _cached_simulate(config_json, keep_hourly=True)
    tables = dict(sens_tables) if sens_tables else None
    extras = dict(extra_tables) if extra_tables else None
    return export_excel_bytes(res, tables, extra_tables=extras)


@st.cache_data(show_spinner=False)
def _cached_hourly_csv(config_json: str, year: int) -> bytes:
    res = _cached_simulate(config_json, keep_hourly=True)
    return export_hourly_csv(res, year)


@st.cache_data(show_spinner=False)
def _cached_repro_zip(config_json: str, spread_multiplier: float = 1.0) -> bytes:
    cfg = SimulationConfig.from_json(config_json)
    res = simulate_project(cfg, keep_hourly=False, spread_multiplier=spread_multiplier)
    return export_repro_bundle_zip_bytes(res)


@st.cache_data(show_spinner=False)
def _cached_financing(config_json: str, fin_params_json: str) -> Any:
    res = _cached_simulate(config_json, keep_hourly=True)
    fp = FinancingParams(**json.loads(fin_params_json))
    return compute_financing_report(res, fp)


@st.cache_data(show_spinner=False)
def _cached_bill(config_json: str, bill_params_json: str) -> Any:
    res = _cached_simulate(config_json, keep_hourly=True)
    bp = BillingParams(**json.loads(bill_params_json))
    return compute_monthly_bill(res, bp, year=1)


@st.cache_data(show_spinner=False)
def _cached_mode_compare(config_json: str, compare_kwargs_json: str) -> dict[str, Any]:
    cfg = SimulationConfig.from_json(config_json)
    raw = compare_basic_charge_modes(cfg, **json.loads(compare_kwargs_json))
    # 只缓存轻量可序列化摘要，避免把两份完整 ProjectResult 放入缓存
    return {
        "summary_df": raw["summary_df"],
        "advice_lines": list(raw["advice_lines"]),
        "without_storage_diff_yuan": float(raw["without_storage_diff_yuan"]),
        "with_storage_diff_yuan": float(raw["with_storage_diff_yuan"]),
        "best_mode_without_storage": str(raw["best_mode_without_storage"]),
        "best_mode_with_storage": str(raw["best_mode_with_storage"]),
    }


@st.cache_data(show_spinner=False)
def _cached_life(config_json: str, year: int, dod_exponent: float) -> Any:
    res = _cached_simulate(config_json, keep_hourly=True)
    return analyze_project_year_life(res, year=year, dod_exponent=dod_exponent)


@st.cache_data(show_spinner=False)
def _cached_html_bytes(
    config_json: str,
    fin_params_json: str,
    bill_params_json: str,
    life_year: int,
    dod_exponent: float,
    include_bill: bool,
    policy_key: str | None = None,
    extra_tables: dict[str, pd.DataFrame] | None = None,
) -> bytes:
    """供 download_button 延迟调用的离线 HTML 报告生成（仅在用户点击下载时执行）。"""
    res = _cached_simulate(config_json, keep_hourly=True)
    fp = FinancingParams(**json.loads(fin_params_json))
    bp = BillingParams(**json.loads(bill_params_json))
    fin_rep = compute_financing_report(res, fp)
    bill_res = compute_monthly_bill(res, bp, year=1) if (include_bill and res.config.load.enabled) else None
    try:
        life_res = analyze_project_year_life(res, year=life_year, dod_exponent=dod_exponent)
    except (KeyError, ValueError):
        life_res = None
    pol_obj = get_official_policy(policy_key) if policy_key and policy_key in OFFICIAL_POLICIES else None
    html_str = build_html_report(res, financing_report=fin_rep, bill_result=bill_res, life_analysis=life_res, policy=pol_obj, extra_tables=extra_tables)
    return html_str.encode("utf-8")


# ---------------------------------------------------------------------------
# 会话状态与回调（回调在脚本主体重跑前执行，修改控件状态合法）
# ---------------------------------------------------------------------------
def _ensure_state() -> None:
    if "_bess_initialized" not in st.session_state:
        default_cfg = get_preset(DEFAULT_PRESET_KEY).to_config()
        for key, value in state_from_config(default_cfg).items():
            st.session_state[key] = value
        st.session_state["preset_selector"] = DEFAULT_PRESET_KEY
        st.session_state["editor_version"] = 0
        st.session_state["load_editor_version"] = 0
        st.session_state["_bess_initialized"] = True
    st.session_state.setdefault("load_editor_version", 0)
    st.session_state.setdefault("official_policy_selector", next(iter(OFFICIAL_POLICIES)))
    st.session_state.setdefault("official_policy_base_price", 0.60)
    st.session_state.setdefault("official_policy_fixed_price", 0.10)
    st.session_state.setdefault("pol_lib_key", next(iter(OFFICIAL_POLICIES)))
    st.session_state.setdefault("pol_lib_b", 0.60)
    st.session_state.setdefault("pol_lib_c", 0.10)
    st.session_state.setdefault(
        "sz_caps_text",
        ", ".join(f"{round(float(st.session_state.get('b_cap_kwh', 1000.0)) * m):g}" for m in (0.5, 0.75, 1.0, 1.5, 2.0)),
    )
    st.session_state.setdefault("sz_durs_text", "1, 2, 4")


def _apply_config(cfg: SimulationConfig, message: str, level: str = "success", reset_editor: bool = True) -> None:
    for key, value in state_from_config(cfg).items():
        st.session_state[key] = value
    if reset_editor:
        st.session_state["editor_version"] = int(st.session_state.get("editor_version", 0)) + 1
        st.session_state["load_editor_version"] = int(st.session_state.get("load_editor_version", 0)) + 1
    st.session_state["config_feedback"] = (level, message)


def _cb_load_preset() -> None:
    key = st.session_state.get("preset_selector", DEFAULT_PRESET_KEY)
    cfg = get_preset(key).to_config()
    _apply_config(cfg, f"已载入示例场景：{get_preset(key).label}（非官方演示电价）")
    st.session_state["preset_selector"] = key


def _apply_official_policy(pkey: str, b_val: float, c_val: float) -> None:
    """把官方政策模板应用到当前有效配置（保留电池、负荷与财务参数），并写入反馈。"""
    base_cfg: SimulationConfig | None = None
    for candidate in (st.session_state.get("_current_config_json"), st.session_state.get("last_valid_config_json")):
        if isinstance(candidate, str) and candidate:
            try:
                base_cfg = SimulationConfig.from_json(candidate)
                break
            except (ValueError, KeyError):
                continue
    if base_cfg is None:
        base_cfg = get_preset(DEFAULT_PRESET_KEY).to_config()
    try:
        cfg = policy_to_config(
            pkey,
            base_cfg,
            floating_base_yuan_per_kwh=float(b_val),
            fixed_component_yuan_per_kwh=float(c_val),
        )
    except (ValueError, KeyError) as exc:
        st.session_state["config_feedback"] = ("warning", f"官方政策模板载入失败：{exc}")
        return
    pol = get_official_policy(pkey)
    msg = (
        f"已载入【{pol.province} {pol.document_number}】官方时段与浮动比例模板（执行日期 {pol.effective_date}，步长 {cfg.dispatch.interval_minutes} 分钟，规则 {len(cfg.tariff_rules)} 条）。"
        f"绝对电价按 B={float(b_val):.3f}、C={float(c_val):.3f} 计算（演示基准参数，非官方当月代理购电价）；请按当地当月官方公告核对后修改 B/C。官方来源：{pol.source_urls[0]}"
    )
    _apply_config(cfg, msg, level="success")
    st.session_state["active_policy_key"] = pkey


def _cb_load_official_policy() -> None:
    """侧边栏官方政策载入回调。"""
    _apply_official_policy(
        str(st.session_state.get("official_policy_selector", next(iter(OFFICIAL_POLICIES)))),
        float(st.session_state.get("official_policy_base_price", 0.60)),
        float(st.session_state.get("official_policy_fixed_price", 0.10)),
    )


def _cb_load_lib_policy() -> None:
    """政策比例库页载入回调。"""
    _apply_official_policy(
        str(st.session_state.get("pol_lib_key", next(iter(OFFICIAL_POLICIES)))),
        float(st.session_state.get("pol_lib_b", 0.60)),
        float(st.session_state.get("pol_lib_c", 0.10)),
    )


def _cb_three_free_three_half() -> None:
    st.session_state["v3_tax_free_years"] = 3
    st.session_state["v3_tax_half_years"] = 3


def _financing_params_from_state(state: Mapping[str, Any]) -> FinancingParams:
    """从界面 state 读取投融资参数（非法中间态回退默认参数，保证导出页不崩溃）。"""
    try:
        return FinancingParams(
            loan_ratio=float(state.get("v3_loan_ratio_pct", 70.0)) / 100.0,
            loan_annual_rate=float(state.get("v3_loan_rate_pct", 4.5)) / 100.0,
            loan_term_years=int(state.get("v3_loan_term", 8)),
            repayment_method=str(state.get("v3_loan_method", "equal_payment")),
            income_tax_rate=float(state.get("v3_income_tax_pct", 25.0)) / 100.0,
            tax_free_years=int(state.get("v3_tax_free_years", 0)),
            tax_half_years=int(state.get("v3_tax_half_years", 0)),
            depreciation_years=int(state.get("v3_depreciation_years", 10)),
        )
    except (ValueError, TypeError):
        return FinancingParams()


def _billing_params_from_state(state: Mapping[str, Any], cfg: SimulationConfig) -> BillingParams:
    """从界面 state 读取月度账单参数（非法中间态回退安全默认值）。"""
    try:
        mode = str(state.get("v3_basic_mode", "demand"))
        if mode not in ("demand", "capacity"):
            mode = "demand"
        contracted = float(state.get("v3_contracted_demand_kw", 1000.0)) if state.get("v3_use_contracted_demand", False) else None
        return BillingParams(
            basic_charge_mode=mode,
            transformer_capacity_kva=max(10.0, float(state.get("v3_transformer_kva", 1250.0))),
            capacity_charge_price_yuan_per_kva_month=max(0.0, float(state.get("v3_capacity_price", 26.0))),
            demand_price_yuan_per_kw_month=None,  # 默认跟随主模型需量电价（f_demand_price）
            contracted_demand_kw=contracted,
            excess_demand_multiplier=max(1.0, float(state.get("v3_excess_mult", 2.0))),
            enable_demand_discount_260=bool(state.get("v3_demand_discount_260", False)),
            demand_discount_factor=min(1.0, max(0.1, float(state.get("v3_demand_discount_factor", 0.9)))),
        )
    except (ValueError, TypeError):
        return BillingParams()


def _cb_load_combo(combo_key: str) -> None:
    """一键载入预设的“电价 + 负荷 + 财务”组合演示场景（统一由 scenarios 模块构建，均为演示数据）。"""
    try:
        spec = get_combo_spec(combo_key)
        cfg = build_combo_config(combo_key)
    except KeyError:
        st.session_state["config_feedback"] = ("warning", f"未知组合场景：{combo_key}")
        return
    _apply_config(cfg, f"已载入组合场景：{spec.label}（{spec.description}）")
    st.session_state["preset_selector"] = spec.preset_key


def _cb_import_json() -> None:
    uploaded = st.session_state.get("json_uploader")
    if uploaded is None:
        st.session_state["config_feedback"] = ("warning", "请先选择要导入的 JSON 配置文件。")
        return
    try:
        cfg = SimulationConfig.from_json(uploaded.getvalue().decode("utf-8"))
        _apply_config(cfg, f"成功导入配置：{cfg.project_name}（指纹 {cfg.fingerprint()[:12]}…）")
    except Exception as exc:  # noqa: BLE001 - 界面导入需给出友好错误而不崩溃
        st.session_state["config_feedback"] = ("error", f"JSON 配置导入失败：{exc}")


def _cb_import_csv() -> None:
    uploaded = st.session_state.get("csv_uploader")
    if uploaded is None:
        st.session_state["config_feedback"] = ("warning", "请先选择要导入的 CSV 电价文件。")
        return
    try:
        rules = rules_from_csv_bytes(uploaded.getvalue())
        rules_df = rules_to_dataframe(rules)
        st.session_state["rules_df"] = rules_df
        st.session_state["tariff_source_note"] = f"用户导入 CSV 电价文件：{uploaded.name}（请核对来源与时效）"
        st.session_state["tariff_is_official"] = False
        st.session_state["editor_version"] = int(st.session_state.get("editor_version", 0)) + 1
        st.session_state["config_feedback"] = ("success", f"成功导入 {len(rules)} 条电价规则（{uploaded.name}）。")
    except Exception as exc:  # noqa: BLE001
        st.session_state["config_feedback"] = ("error", f"CSV 电价导入失败：{exc}")


def _cb_import_typical_load_csv() -> None:
    uploaded = st.session_state.get("typical_load_csv_uploader")
    if uploaded is None:
        st.session_state["load_upload_feedback"] = ("warning", "请先选择典型日 CSV 文件。")
        return
    try:
        wd, we = typical_load_from_csv_bytes(uploaded.getvalue())
        st.session_state["l_typical_df"] = pd.DataFrame(
            {"hour": list(range(24)), "workday_kw": list(wd), "weekend_kw": list(we)}
        )
        st.session_state["load_editor_version"] = int(st.session_state.get("load_editor_version", 0)) + 1
        st.session_state["l_source_note"] = f"用户导入典型日负荷 CSV（{uploaded.name}，来源请自行核实）"
        st.session_state["load_upload_feedback"] = (
            "success",
            f"成功导入典型日负荷 CSV：{uploaded.name}（工作日峰值 {max(wd):.0f} kW，周末峰值 {max(we):.0f} kW）。",
        )
    except Exception as exc:  # noqa: BLE001
        st.session_state["load_upload_feedback"] = ("error", f"典型日负荷 CSV 导入失败：{exc}")


def _cb_import_annual_load_csv() -> None:
    uploaded = st.session_state.get("annual_load_csv_uploader")
    if uploaded is None:
        st.session_state["load_upload_feedback"] = ("warning", "请先选择全年逐时负荷 CSV 文件。")
        return
    year = int(st.session_state.get("d_calendar_year", 2025))
    expected = 8784 if cal_mod.isleap(year) else 8760
    try:
        vals = annual_load_from_csv_bytes(uploaded.getvalue(), expected_hours=expected)
        st.session_state["l_annual_load_kw"] = vals
        st.session_state["l_source_note"] = f"用户导入全年逐时负荷 CSV（{uploaded.name}，需自行确认实测来源与时效）"
        st.session_state["load_upload_feedback"] = (
            "success",
            f"成功导入 {len(vals)} 点全年逐时负荷（{year} 年）：峰值 {max(vals):,.0f} kW，均值 {sum(vals) / len(vals):,.1f} kW。",
        )
    except Exception as exc:  # noqa: BLE001
        st.session_state["load_upload_feedback"] = ("error", f"全年负荷 CSV 导入失败：{exc}")


def _cb_demo_annual_load() -> None:
    pkey = str(st.session_state.get("l_preset_key", "commercial_evening"))
    if pkey not in LOAD_PRESETS:
        pkey = "commercial_evening"
        st.session_state["l_preset_key"] = pkey
    year = int(st.session_state.get("d_calendar_year", 2025))
    vals, note = build_demo_annual_hourly(pkey, year, 60)
    st.session_state["l_annual_load_kw"] = vals
    st.session_state["l_source_note"] = note
    st.session_state["load_upload_feedback"] = (
        "success",
        f"已生成 {len(vals)} 点确定性演示全年负荷（{LOAD_PRESETS[pkey].label}，含夏季空调季节系数，非实测数据）。",
    )


# ---------------------------------------------------------------------------
# 参数控件渲染
# ---------------------------------------------------------------------------
def _render_sidebar() -> None:
    st.sidebar.title("🔋 储能峰谷测算")
    st.sidebar.caption("工商业储能 · 逐时仿真 · 财务测算 · 负荷与需量协同")
    st.sidebar.subheader("示例场景与配置导入")

    preset_options = list(PRESET_TARIFFS.keys())
    st.sidebar.selectbox(
        "内置电价演示场景（非官方电价）",
        options=preset_options,
        format_func=lambda k: PRESET_TARIFFS[k].label,
        key="preset_selector",
    )
    st.sidebar.button("载入所选示例场景", on_click=_cb_load_preset, width="stretch")

    st.sidebar.caption("进阶组合场景（电价 + 负荷 + 财务一键联动，均为演示数据）：")
    for spec in COMBO_SCENARIOS:
        st.sidebar.button(
            spec.button_label,
            on_click=_cb_load_combo,
            args=(spec.key,),
            width="stretch",
            help=spec.description,
        )

    with st.sidebar.expander("🏛️ 官方分时电价政策模板（4 省现行）", expanded=False):
        st.caption("时段划分与浮动比例源自官方政策文件；绝对电价由下方基数计算（默认值为演示参数，非官方当月代理购电价）。")
        ordered_pol_keys = [k for k in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2024_574") if k in OFFICIAL_POLICIES]
        st.selectbox(
            "选择省份官方政策",
            options=ordered_pol_keys,
            format_func=lambda k: f"{OFFICIAL_POLICIES[k].province}（{OFFICIAL_POLICIES[k].document_number}）",
            key="official_policy_selector",
        )
        st.number_input(
            "参与浮动平段基数 B（元/kWh）",
            min_value=0.0,
            max_value=5.0,
            step=0.05,
            format="%.3f",
            key="official_policy_base_price",
            help="填入当地当月官方公告参与浮动的平段基数电价。默认 0.600 为演示参数。",
        )
        st.number_input(
            "不浮动固定电价分量 C（元/kWh）",
            min_value=0.0,
            max_value=2.0,
            step=0.01,
            format="%.3f",
            key="official_policy_fixed_price",
            help="按公式 P = B×k + C 计算。若 B 直接填到户平段电价（如山东口径），C 建议填 0；若 B 填代理购电价格基数，C 可填输配电价+政府基金等固定部分（演示默认 0.10）。",
        )
        st.button("载入官方政策时段与比例", key="btn_load_official_policy", on_click=_cb_load_official_policy, width="stretch")
        st.caption("载入保留当前电池/负荷/投资参数，自动匹配时间步长（江苏 30 分钟，其余 60 分钟）与充放电标签。")

    with st.sidebar.expander("导入 / 导出 JSON 配置", expanded=False):
        st.file_uploader("上传项目 JSON 配置", type=["json"], key="json_uploader")
        st.button("应用上传的 JSON 配置", on_click=_cb_import_json, width="stretch")

    feedback = st.session_state.get("config_feedback")
    if feedback:
        level, msg = feedback
        getattr(st.sidebar, level, st.sidebar.info)(msg)

    st.sidebar.divider()
    st.sidebar.subheader("核心参数（实时联动）")
    st.sidebar.text_input("项目名称", key="project_name")
    st.sidebar.number_input("额定容量（kWh）", min_value=10.0, max_value=1_000_000.0, step=50.0, key="b_cap_kwh")
    st.sidebar.number_input("额定功率（交流侧 kW）", min_value=1.0, max_value=500_000.0, step=10.0, key="b_power_kw")
    st.sidebar.slider("往返效率 RTE（%）", min_value=50.0, max_value=100.0, step=0.5, key="b_rte_pct")
    st.sidebar.number_input(
        "系统单价（元/Wh）",
        min_value=0.0,
        max_value=20.0,
        step=0.05,
        format="%.3f",
        key="f_unit_cost",
        help="1 元/Wh = 1000 元/kWh。例如 1 MWh（1000 kWh）单价 1.0 元/Wh 对应设备系统投资 100 万元。纯财务参数，改动后自动复用物理仿真缓存。",
    )
    st.sidebar.slider("年容量衰减率（%）", min_value=0.0, max_value=10.0, step=0.1, key="b_annual_deg_pct")
    st.sidebar.slider("每日最大等效循环次数", min_value=0.1, max_value=5.0, step=0.1, key="d_max_cycles_day")
    st.sidebar.slider("测算年限（年）", min_value=1, max_value=30, step=1, key="f_project_years")
    st.sidebar.slider("折现率（%）", min_value=0.0, max_value=20.0, step=0.5, key="f_discount_pct")
    st.sidebar.radio(
        "调度策略",
        options=["lp", "rule"],
        format_func=lambda k: STRATEGY_LABELS[k],
        key="d_strategy",
        help="LP 在全年前瞻优化充放电时机；规则策略按设定的充放电时段标签低充高放，适合对照与手算。",
    )
    st.sidebar.selectbox(
        "仿真时间步长",
        options=[60, 30, 15],
        format_func=lambda m: f"{m} 分钟（{'逐时' if m == 60 else '更细颗粒度'}）",
        key="d_interval_minutes",
        help="若电价时段包含 10:30 等半小时边界，或负荷为 15/30 分钟颗粒，请选择对应步长。",
    )
    st.sidebar.divider()
    st.sidebar.caption(DISCLAIMER_TEXT)


def _render_tariff_tab(tabs: list[Any]) -> pd.DataFrame:
    with tabs[3]:
        st.subheader("分时电价（TOU）时段配置")
        st.caption(
            "支持跨午夜（如 23:00–07:00）、分月份（如 6-8 月尖峰电价）、工作日/周末差异，以及现货/深谷负电价（price < 0）。"
            "所有时刻在当前仿真步长下必须**无重叠、无遗漏**覆盖，否则系统会指出具体冲突时刻。"
        )

        c1, c2 = st.columns([3, 1])
        with c1:
            st.text_input(
                "电价来源说明（会写入 Excel/Markdown 报告与 JSON 配置）",
                key="tariff_source_note",
                placeholder="建议填写公告名称、文号、发布日期与链接",
            )
        with c2:
            st.checkbox(
                "已按官方公告核对",
                key="tariff_is_official",
                help="勾选后报告将标注为“用户声明官方来源”，请自行确保电价数值与执行日期准确。",
            )

        st.file_uploader("导入电价 CSV（支持中英文表头，UTF-8 或 GBK 编码）", type=["csv"], key="csv_uploader")

        b_up, b_cur, b_tpl = st.columns(3)
        b_up.button("导入 CSV 替换电价表", on_click=_cb_import_csv, width="stretch")

        editor_key = f"tariff_editor_{int(st.session_state.get('editor_version', 0))}"
        edited_df = st.data_editor(
            st.session_state["rules_df"],
            key=editor_key,
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            column_config={
                "period_type": st.column_config.TextColumn(
                    "时段类型", help="如 尖峰 / 峰 / 平 / 谷 / 深谷，自定义标签亦可（需同步高级参数中的充放电标签）", required=True
                ),
                "start": st.column_config.TextColumn("开始时间", help="HH:MM，如 00:00", required=True),
                "end": st.column_config.TextColumn("结束时间", help="HH:MM，支持 24:00 或跨午夜 07:00", required=True),
                "price": st.column_config.NumberColumn("电价（元/kWh）", min_value=-5.0, max_value=20.0, step=0.01, format="%.3f", required=True),
                "months": st.column_config.TextColumn("适用月份", help="all 或 1,2,12 或 6-9", default="all"),
                "days": st.column_config.TextColumn("适用星期", help="all / workday / weekend 或 1-5（1=周一）", default="all"),
            },
        )

        try:
            from .tariff import dataframe_to_rules

            current_rules = dataframe_to_rules(edited_df)
            cur_csv_bytes = rules_to_csv_bytes(current_rules)
            cur_label = "下载当前电价 CSV"
            rules_error: TariffValidationError | None = None
        except TariffValidationError as exc:
            current_rules = None
            cur_csv_bytes = rules_to_csv_bytes(get_preset(DEFAULT_PRESET_KEY).rules)
            cur_label = "下载电价 CSV（默认示例）"
            rules_error = exc

        b_cur.download_button(
            cur_label,
            data=cur_csv_bytes,
            file_name="tariff_rules.csv",
            mime="text/csv",
            width="stretch",
        )
        b_tpl.download_button(
            "下载通用模板 CSV",
            data=rules_to_csv_bytes(get_preset(DEFAULT_PRESET_KEY).rules),
            file_name="tariff_template.csv",
            mime="text/csv",
            width="stretch",
        )

        if rules_error is not None or current_rules is None:
            st.error(f"❌ 电价规则表内容有误：{rules_error}")
            return edited_df

        try:
            cal_year = int(st.session_state.get("d_calendar_year", 2025))
            interval = int(st.session_state.get("d_interval_minutes", 60))
            ts_df = build_price_series(current_rules, cal_year, interval)
            neg_hours = int((ts_df["price"] < 0).sum())
            extra_msg = f"；其中负电价时段 {neg_hours:,} 个（合计 {neg_hours * interval / 60:.0f} 小时）" if neg_hours else ""
            st.success(
                f"✅ 电价覆盖校验通过：{ts_df.index[0].year} 年共 {len(ts_df):,} 个仿真时段，"
                f"24 小时无空缺、无重叠{extra_msg}。"
            )
            m_col, _ = st.columns([1, 3])
            month = m_col.selectbox("预览月份", options=list(range(1, 13)), key="tariff_preview_month")
            src_label = source_label_from_note(
                str(st.session_state.get("tariff_source_note", "")),
                bool(st.session_state.get("tariff_is_official", False)),
            )
            st.plotly_chart(tariff_preview_figure(ts_df, month, source_label=src_label), width="stretch", theme=None)
        except (TariffValidationError, ConfigValidationError) as exc:
            st.error(f"❌ 电价规则覆盖校验未通过：{exc}")

        return edited_df


def _render_advanced_inputs(tabs: list[Any]) -> None:
    with tabs[5]:
        st.subheader("高级运行与财务参数")
        st.caption("以下参数均可留用默认值；修改后页面顶部会自动校验并重新测算（纯财务参数复用物理缓存，响应极快）。")

        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("**电池与 SOC 边界**")
            st.number_input("最低 SOC（%）", min_value=0.0, max_value=95.0, step=1.0, key="b_min_soc_pct")
            st.number_input("最高 SOC（%）", min_value=5.0, max_value=100.0, step=1.0, key="b_max_soc_pct")
            st.number_input(
                "初始 SOC（%）",
                min_value=0.0,
                max_value=100.0,
                step=1.0,
                key="b_initial_soc_pct",
                help="LP 策略要求年度首尾 SOC 回到该值，因此初始 SOC 需在 SOC 上下限之间。",
            )
            st.number_input(
                "最低 SOH 退役阈值（%，0=不启用）",
                min_value=0.0,
                max_value=99.0,
                step=1.0,
                key="b_min_soh_pct",
                help="当某年年初 SOH 低于该阈值时，项目停止运行，后续年份不再产生现金流。",
            )
            st.number_input("额定循环寿命（次）", min_value=100, max_value=30000, step=100, key="b_cycle_life")
            st.checkbox(
                "按额定循环寿命限制运行（超出时按比例截断末年现金流）",
                key="b_enable_cycle_life",
            )

        with c2:
            st.markdown("**成本、税务简化与分成口径**")
            st.number_input("其他初始投资（万元）", min_value=0.0, max_value=100000.0, step=1.0, key="f_additional_capex_wan")
            st.slider("年运维费率（% 初始投资）", min_value=0.0, max_value=10.0, step=0.1, key="f_om_rate_pct")
            st.slider("运维费年增长率（%）", min_value=-10.0, max_value=20.0, step=0.5, key="f_om_escalation_pct")
            st.slider("电价年增长率（%）", min_value=-10.0, max_value=20.0, step=0.5, key="f_tariff_escalation_pct")
            st.slider("期末残值率（% 初始投资）", min_value=0.0, max_value=100.0, step=1.0, key="f_residual_pct")
            st.number_input(
                "辅助用电功率（kW，持续运行）",
                min_value=0.0,
                max_value=500.0,
                step=0.5,
                key="f_aux_kw",
                help="如液冷温控、BMS、照明等固定耗电功率，按各时段电价计入购电成本。",
            )
            st.slider("净收益归测算主体比例（%）", min_value=1.0, max_value=100.0, step=1.0, key="f_revenue_share_pct")
            st.number_input(
                "调度磨损成本（元/kWh 电网放电）",
                min_value=0.0,
                max_value=2.0,
                step=0.01,
                key="f_wear_cost",
                help="进入 LP 目标函数与规则最低收益门槛，引导减少微利充放；现金流中不重复扣减（寿命老化已由 SOH 衰减体现）。",
            )
            st.caption("最大需量电价（元/(kW·月)）请在「🏭 负荷与容量寻优」标签页设置（需启用负荷曲线）。")

        with c3:
            st.markdown("**规则策略与仿真日历**")
            st.number_input(
                "最低净收益门槛（元/kWh 电网放电）",
                min_value=0.0,
                max_value=2.0,
                step=0.01,
                key="d_min_threshold",
                help="低于该净收益预期的充放组合将被跳过。",
            )
            st.text_input("充电时段标签（逗号分隔）", key="d_charge_labels_text", help="负电价/深谷场景请把“深谷”一并填入，例如：谷,深谷")
            st.text_input("放电时段标签（逗号分隔）", key="d_discharge_labels_text")
            st.slider("规则策略前瞻窗口（小时）", min_value=1, max_value=48, step=1, key="d_lookahead_hours")
            st.number_input("仿真日历年份", min_value=2000, max_value=2100, step=1, key="d_calendar_year")


# ---------------------------------------------------------------------------
# 负荷曲线与容量配比寻优输入区
# ---------------------------------------------------------------------------
def _parse_float_list(raw: str, name: str) -> list[float]:
    parts = [p.strip() for p in str(raw).replace("，", ",").split(",") if p.strip()]
    if not parts:
        raise ValueError(f"{name}列表不能为空，请用逗号分隔填写数值。")
    try:
        vals = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"{name}列表包含无法识别的数值：{raw}") from exc
    return vals


def _render_load_inputs(tabs: list[Any], valid_config: SimulationConfig | None) -> pd.DataFrame | None:
    """渲染企业负荷曲线、防逆流、需量电价与容量配比寻优的输入控件，返回典型日编辑表。"""
    edited_typical_df: pd.DataFrame | None = None
    with tabs[4]:
        st.subheader("企业负荷曲线、防逆流与需量管理")
        st.markdown(
            "开启后模型同时优化**电量套利**与**关口最大需量**：\n"
            "- **严格防逆流（默认）**：储能放电功率不得超过同一时段企业原始负荷，自用部分按零售电价抵扣电费。\n"
            "- **余电上网（勾选后）**：超出企业自用负荷的放电量按上网电价结算（如煤电基准价 / 市场化上网电价）。\n"
            "- **需量电费节省**：按 `Σ月(基线最大净负荷 − 配储能后最大净负荷) × 需量电价` 计入收益；若储能谷段集中充电抬高当月最大净负荷，"
            "该项为**负值**，模型如实计入并提示，不人为美化。"
        )

        l_enabled = st.checkbox("启用企业负荷曲线与关口功率约束", key="l_enabled")
        c_src, c_pre = st.columns(2)
        l_src_type = c_src.selectbox(
            "负荷来源方式",
            options=list(LOAD_SOURCE_LABELS.keys()),
            format_func=lambda k: LOAD_SOURCE_LABELS[k],
            key="l_source_type",
        )
        l_preset_key = c_pre.selectbox(
            "内置典型负荷模板",
            options=list(LOAD_PRESETS.keys()),
            format_func=lambda k: LOAD_PRESETS[k].label,
            key="l_preset_key",
            disabled=(l_src_type != "preset"),
            help="三个模板分别为日间单班制造、24h 连续三班制造、商业综合体晚高峰，均为合成演示曲线。",
        )

        st.checkbox(
            "允许余电反送电网（上网电量按上网电价结算）；不勾选则严格防逆流",
            key="l_allow_export",
            disabled=not l_enabled,
        )
        n1, n2, n3 = st.columns(3)
        n1.number_input(
            "余电上网电价（元/kWh）",
            min_value=0.0,
            max_value=3.0,
            step=0.01,
            format="%.3f",
            key="l_feed_in_price",
            disabled=(not l_enabled or not st.session_state.get("l_allow_export", False)),
            help="建议填当地燃煤发电基准价或市场化上网结算价（请核对当地政策，勿直接照搬演示值）。",
        )
        n2.number_input(
            "关口最大购电功率上限（kW，0=不限制）",
            min_value=0.0,
            max_value=10_000_000.0,
            step=50.0,
            key="l_max_import_kw",
            disabled=not l_enabled,
            help="对应变压器容量约束下的最大允许关口取电功率（含企业自身负荷 + 储能充电功率）。若设得比基础负荷还低导致无解，系统会给出中文不可行提示。",
        )
        n3.number_input(
            "基本电费-最大需量电价（元/(kW·月)，0=不计）",
            min_value=0.0,
            max_value=200.0,
            step=1.0,
            key="f_demand_price",
            disabled=not l_enabled,
            help="国内两部制电价最大需量电价各省差异较大（常见约 30–50 元/(kW·月)，请以当地最新公告为准，此处默认 0 不预置未核实数值）。",
        )
        st.text_input(
            "负荷来源说明（写入配置指纹、图表底标与导出报告）",
            key="l_source_note",
            disabled=not l_enabled,
        )

        if l_enabled:
            if l_src_type == "preset":
                p = LOAD_PRESETS[l_preset_key]
                st.caption(f"模板说明：{p.description} ｜ 来源属性：{p.source_note}")
                st.plotly_chart(
                    typical_load_preview_figure(
                        list(p.workday_24h_kw),
                        list(p.weekend_24h_kw),
                        source_label=f"数据来源：演示数据（{p.label}，非特定企业实测负荷）｜模型估算",
                    ),
                    width="stretch",
                    theme=None,
                )
            elif l_src_type == "typical_24h":
                st.caption("在下表中直接编辑 24 个整点的负荷（kW），hour 列固定 0–23；也可下载 CSV 模板编辑后上传。")
                c_dl, c_up, c_btn = st.columns([1, 2, 1])
                default_df = st.session_state.get("l_typical_df")
                if not isinstance(default_df, pd.DataFrame) or len(default_df) != 24:
                    default_df = pd.DataFrame({"hour": list(range(24)), "workday_kw": [300.0] * 24, "weekend_kw": [180.0] * 24})
                c_dl.download_button(
                    "下载典型日 CSV 模板",
                    data=typical_load_to_csv_bytes(
                        tuple(float(x) for x in default_df["workday_kw"]),
                        tuple(float(x) for x in default_df["weekend_kw"]),
                    ),
                    file_name="typical_load_24h.csv",
                    mime="text/csv",
                    width="stretch",
                )
                c_up.file_uploader("上传典型日 CSV", type=["csv"], key="typical_load_csv_uploader", label_visibility="collapsed")
                c_btn.button("导入典型日 CSV", on_click=_cb_import_typical_load_csv, width="stretch")

                editor_lkey = f"load_typical_editor_{int(st.session_state.get('load_editor_version', 0))}"
                edited_typical_df = st.data_editor(
                    default_df,
                    key=editor_lkey,
                    hide_index=True,
                    num_rows="fixed",
                    width="stretch",
                    height=300,
                    column_config={
                        "hour": st.column_config.NumberColumn("小时（0–23）", min_value=0, max_value=23, step=1, required=True),
                        "workday_kw": st.column_config.NumberColumn("工作日负荷（kW）", min_value=0.0, max_value=1_000_000.0, step=10.0, required=True),
                        "weekend_kw": st.column_config.NumberColumn("周末负荷（kW）", min_value=0.0, max_value=1_000_000.0, step=10.0, required=True),
                    },
                )
                st.session_state["l_typical_df"] = edited_typical_df
                fb = st.session_state.get("load_upload_feedback")
                if fb:
                    getattr(st, fb[0], st.info)(fb[1])
                try:
                    wd, we = typical_load_from_dataframe(edited_typical_df)
                    st.plotly_chart(
                        typical_load_preview_figure(
                            list(wd),
                            list(we),
                            source_label=f"数据来源：{st.session_state.get('l_source_note') or '自定义典型日负荷（演示数据）'}",
                        ),
                        width="stretch",
                        theme=None,
                    )
                except ConfigValidationError as exc:
                    st.error(f"❌ 典型日负荷表校验未通过：{exc}")
            else:  # annual_hourly
                year = int(st.session_state.get("d_calendar_year", 2025))
                expected = 8784 if cal_mod.isleap(year) else 8760
                st.caption(
                    f"上传单列负荷功率 CSV（表头支持「负荷(kW) / load_kw / power_kw」等），需严格 {expected} 行对应 {year} 年逐小时"
                    f"（闰年 8784 点、平年 8760 点）；若含时间戳列会校验整点等间隔单调递增。"
                )
                a1, a2 = st.columns([2, 1])
                a1.file_uploader("上传全年负荷 CSV", type=["csv"], key="annual_load_csv_uploader", label_visibility="collapsed")
                a2.button("导入全年 CSV", on_click=_cb_import_annual_load_csv, width="stretch")
                st.button(
                    "没有 CSV？一键生成确定性演示全年负荷",
                    on_click=_cb_demo_annual_load,
                    help="用当前选中的内置负荷模板按全年日历确定性展开并叠加夏季系数生成，仅作功能演示。",
                )
                fb = st.session_state.get("load_upload_feedback")
                if fb:
                    getattr(st, fb[0], st.info)(fb[1])
                ann = st.session_state.get("l_annual_load_kw") or ()
                if len(ann) in (8760, 8784):
                    s = pd.Series(ann, dtype=float)
                    dts = pd.date_range(f"{year}-01-01", periods=len(s), freq="1h")
                    df_tmp = pd.DataFrame({"v": s.to_numpy(), "hour": dts.hour, "is_we": (dts.dayofweek >= 5).to_numpy()})
                    wd_avg = df_tmp.loc[~df_tmp["is_we"]].groupby("hour")["v"].mean().reindex(range(24)).tolist()
                    we_avg = df_tmp.loc[df_tmp["is_we"]].groupby("hour")["v"].mean().reindex(range(24)).tolist()
                    st.caption(f"当前已就绪全年序列：{len(ann):,} 点，峰值 {max(ann):,.0f} kW，年均功率 {sum(ann) / len(ann):,.1f} kW。下图为全年平均日曲线：")
                    st.plotly_chart(
                        typical_load_preview_figure(
                            [float(x) for x in wd_avg],
                            [float(x) for x in we_avg],
                            source_label=f"数据来源：{st.session_state.get('l_source_note') or '用户导入全年负荷'}（全年按小时均值）",
                        ),
                        width="stretch",
                        theme=None,
                    )
                else:
                    st.info("尚未载入全年序列，请上传 CSV 或点击上方「一键生成确定性演示全年负荷」。")
        else:
            st.info("当前未启用负荷曲线：按传统纯电价套利口径测算（全额放电按分时电价结算，不计需量电费变化）。")

        # 容量 × 时长配比寻优控件（同一顶层标签页内，用分隔区块而非嵌套 st.tabs）
        st.divider()
        st.markdown("### 🔍 容量 × 放电时长配比寻优（Sizing Scan）")
        st.markdown(
            "行业常见痛点是「容量配多大、2h 还是 4h」。这里对每组候选 `(额定容量 E, 放电时长 T)` 设 `额定功率 P = E / T`，"
            "**逐组完整运行全周期逐年逐时仿真**（非按比例外推），比较 NPV、IRR、静态回收期与单位容量 NPV。"
            "自动补入当前侧栏的基准方案用于对照。若启用了负荷曲线，候选方案也在各自的关口与自用约束下重算物理仿真。"
        )
        sz1, sz2, sz3 = st.columns([2, 2, 1])
        caps_txt = sz1.text_input("候选额定容量列表（kWh，逗号分隔）", key="sz_caps_text")
        durs_txt = sz2.text_input("候选放电时长列表（小时，逗号分隔，如 1, 2, 4）", key="sz_durs_text")
        workers = int(sz3.number_input("并行线程数", min_value=1, max_value=8, value=2, step=1, key="sz_workers_widget"))

        run_sz = st.button("运行容量配比寻优", type="primary", key="run_sizing_btn")
        if run_sz:
            try:
                caps = _parse_float_list(caps_txt, "额定容量")
                durs = _parse_float_list(durs_txt, "放电时长")
                if any(c <= 0 for c in caps) or any(d <= 0 for d in durs):
                    raise ValueError("候选容量与放电时长都必须大于 0。")
                if len(caps) * len(durs) > 60:
                    raise ValueError("单次寻优候选网格最多 60 个点（请减少列表长度以免耗时过长）。")
            except ValueError as exc:
                st.error(f"寻优参数有误：{exc}")
            else:
                if valid_config is None:
                    st.error("当前配置未通过校验，请先修正页面顶部的参数错误后再运行配比寻优。")
                else:
                    with st.spinner("正在逐组执行全周期仿真（候选较多时请稍候，完成后会自动缓存）..."):
                        df_sz = _cached_sizing(
                            valid_config.to_json(),
                            tuple(sorted(set(caps))),
                            tuple(sorted(set(durs))),
                            workers,
                        )
                    st.session_state["sizing_df"] = df_sz
                    st.session_state["sizing_source_label"] = config_source_label(valid_config)
                    st.session_state["sizing_config_json"] = valid_config.to_json()

    return edited_typical_df


def _render_sizing_results_section(tabs: list[Any], result: ProjectResult | None, is_stale: bool) -> None:
    """在负荷标签页底部展示最近一次容量配比寻优结果。"""
    df_sz = st.session_state.get("sizing_df")
    if df_sz is None or not isinstance(df_sz, pd.DataFrame) or df_sz.empty:
        return
    with tabs[4]:
        st.divider()
        st.markdown("#### 📋 容量配比寻优结果（NPV 最优 ≠ IRR 最优，行业决策必看）")
        snap_json = st.session_state.get("sizing_config_json")
        cur_json = result.config.to_json() if (result is not None and not is_stale) else None
        if snap_json and cur_json and snap_json != cur_json:
            st.warning("提示：以下寻优表对应上次点击「运行容量配比寻优」时的参数快照，与当前侧栏参数可能不同。")
        best = best_sizing_rows(df_sz)
        b_base, b_npv, b_irr = st.columns(3)
        r_base = best["baseline"]
        r_npv = best["best_by_npv"]
        r_irr = best["best_by_irr"]
        b_base.metric(
            "基准方案（对照）",
            f"{r_base['nominal_capacity_kwh']:.0f} kWh / {r_base['duration_hours']:g}h",
            delta=f"NPV {r_base['npv_yuan'] / 1e4:,.2f} 万元",
            delta_color="off",
        )
        b_npv.metric(
            "NPV 最优配比",
            f"{r_npv['nominal_capacity_kwh']:.0f} kWh / {r_npv['duration_hours']:g}h",
            delta=f"NPV {r_npv['npv_yuan'] / 1e4:,.2f} 万元（IRR {r_npv['irr'] * 100:.2f}%）" if pd.notna(r_npv["irr"]) else f"NPV {r_npv['npv_yuan'] / 1e4:,.2f} 万元",
        )
        b_irr.metric(
            "IRR 最优配比",
            f"{r_irr['nominal_capacity_kwh']:.0f} kWh / {r_irr['duration_hours']:g}h",
            delta=f"IRR {r_irr['irr'] * 100:.2f}%（NPV {r_irr['npv_yuan'] / 1e4:,.2f} 万元）" if pd.notna(r_irr["irr"]) else "IRR 无有效解",
        )

        src_lbl = st.session_state.get("sizing_source_label") or (config_source_label(result.config) if result is not None else DEFAULT_DEMO_SOURCE_LABEL)
        st.plotly_chart(sizing_scan_figure(df_sz, source_label=src_lbl), width="stretch", theme=None)

        show = df_sz.copy()
        show["容量(kWh)"] = show["nominal_capacity_kwh"].round(0)
        show["时长(h)"] = show["duration_hours"].map(lambda v: f"{v:g}")
        show["功率(kW)"] = show["power_kw"].round(0) if "power_kw" in show.columns else (show["nominal_capacity_kwh"] / show["duration_hours"]).round(0)
        show["倍率C"] = show["c_rate"].round(2)
        show["总投资(万元)"] = (show["capex_total_yuan"] / 1e4).round(2)
        show["NPV(万元)"] = (show["npv_yuan"] / 1e4).round(2)
        show["IRR(%)"] = show["irr"].map(lambda v: round(float(v) * 100, 2) if pd.notna(v) else None)
        show["静态回收(年)"] = show["static_payback_years"].round(2)
        show["首年EFC"] = show["first_year_equivalent_cycles"].round(1)
        st.dataframe(
            show[["容量(kWh)", "时长(h)", "功率(kW)", "倍率C", "总投资(万元)", "NPV(万元)", "IRR(%)", "静态回收(年)", "首年EFC", "is_baseline"]].rename(
                columns={"is_baseline": "是否基准"}
            ),
            hide_index=True,
            width="stretch",
        )


# ---------------------------------------------------------------------------
# 策略对比与结果标签页渲染
# ---------------------------------------------------------------------------
def _render_strategy_compare_section(
    tabs: list[Any], config: SimulationConfig | None, is_stale: bool
) -> None:
    with tabs[5]:
        st.divider()
        st.markdown("### 策略对比：LP 经济最优 vs 规则低充高放")
        st.caption("基于当前有效参数，在同一电价、同一负荷约束与财务边界下比较两种调度策略。")
        cfg_json = config.to_json() if (config is not None and not is_stale) else None
        if st.button("运行 LP vs 规则策略对比", type="secondary"):
            if not cfg_json:
                st.warning("请先修正当前参数错误后再运行策略对比。")
            else:
                st.session_state["strategy_compare_json"] = cfg_json

        cmp_json = st.session_state.get("strategy_compare_json")
        if cmp_json:
            if cfg_json and cmp_json != cfg_json:
                st.info("参数在对比后发生了变化，点击上方按钮可基于最新参数重新对比。")
            with st.spinner("正在求解 LP 与规则策略..."):
                cmp_df = _cached_strategy_compare(cmp_json)
            st.dataframe(
                cmp_df.drop(columns=["strategy"]).round(3),
                hide_index=True,
                width="stretch",
            )
            lp_row = cmp_df.loc[cmp_df["strategy"] == "lp"].iloc[0]
            rule_row = cmp_df.loc[cmp_df["strategy"] == "rule"].iloc[0]
            diff_wan = float(lp_row["首年毛套利收益(万元)"] - rule_row["首年毛套利收益(万元)"])
            st.success(
                f"LP 相对规则策略首年毛套利收益多 **{diff_wan:+.2f} 万元**。"
                "典型原因：规则策略按时间顺序遇到峰段就放，可能提前在普通峰段放空而错过更贵的尖峰，且在负荷场景下规则策略"
                "谷段集中充电更易抬高当月最大需量；LP 统筹全年前瞻电价与关口功率约束，把有限电量分配给单位综合收益最高的时段。"
            )
            base_cfg = SimulationConfig.from_json(cmp_json)
            lp_cfg_json = base_cfg.clone_with(dispatch={"strategy": "lp"}).to_json()
            rule_cfg_json = base_cfg.clone_with(dispatch={"strategy": "rule"}).to_json()
            lp_res = _cached_simulate(lp_cfg_json, keep_hourly=True)
            rule_res = _cached_simulate(rule_cfg_json, keep_hourly=True)
            avail_dates = sorted(set(lp_res.hourly(1).index.date.tolist()))
            default_date = pd.Timestamp(f"{base_cfg.dispatch.calendar_year}-07-15").date()
            idx_date = avail_dates.index(default_date) if default_date in avail_dates else 0
            chosen_day = st.selectbox(
                "查看典型日对比曲线",
                options=avail_dates,
                index=idx_date,
                format_func=lambda d: d.isoformat(),
                key="cmp_chart_date",
            )
            st.plotly_chart(
                strategy_compare_daily_figure(
                    lp_res, rule_res, chosen_day, source_label=config_source_label(lp_res.config)
                ),
                width="stretch",
                theme=None,
            )


def _render_overview_tab(tabs: list[Any], result: ProjectResult, is_stale: bool, spread_multiplier_note: str) -> None:
    with tabs[0]:
        m = result.metrics
        cfg = result.config
        if is_stale:
            st.warning("⚠️ 当前存在未通过校验的输入参数。下方展示的是**上一次有效配置**的测算结果。")

        st.subheader("核心财务与收益指标")
        r1 = st.columns(4)
        r1[0].metric("首年毛套利收益", f"{m['first_year_gross_arbitrage_yuan'] / 1e4:,.2f} 万元", help=PERCENT_METRICS_HELP["first_year_gross_arbitrage_yuan"], border=True)
        irr_val = m["irr"]
        r1[1].metric("全投资税前 IRR", f"{irr_val * 100:.2f}%" if irr_val is not None else "无有效解", help=PERCENT_METRICS_HELP["irr"], border=True)
        r1[2].metric("净现值 NPV", f"{m['npv_yuan'] / 1e4:,.2f} 万元", help=PERCENT_METRICS_HELP["npv_yuan"], border=True)
        pb_val = m["static_payback_years"]
        r1[3].metric("静态回收期", f"{pb_val:.2f} 年" if pb_val is not None else "未回收", help=PERCENT_METRICS_HELP["static_payback_years"], border=True)

        r2 = st.columns(4)
        r2[0].metric("初始总投资 CAPEX", f"{m['capex_total_yuan'] / 1e4:,.2f} 万元", border=True)
        dpb = m["discounted_payback_years"]
        r2[1].metric("动态回收期", f"{dpb:.2f} 年" if dpb is not None else "未回收", help=PERCENT_METRICS_HELP["discounted_payback_years"], border=True)
        r2[2].metric("首年净现金流", f"{m['first_year_net_cash_flow_yuan'] / 1e4:,.2f} 万元", help="扣除运维、辅助用电后的首年净现金流入（含需量节省与分成，残值计入末年）。", border=True)
        efc_val = m.get("first_year_equivalent_cycles")
        r2[3].metric("首年等效循环 EFC", f"{efc_val:,.1f} 次" if efc_val is not None else "—", help="按额定容量折算：电池侧放电电量 / 额定容量（DOD=0.8 时每天满 2 次满幅循环对应 1.6 EFC/天）。", border=True)

        if cfg.load.enabled:
            d_sav = m.get("first_year_demand_savings_yuan") or 0.0
            tot_g = m.get("first_year_total_gross_benefit_yuan", m["first_year_gross_arbitrage_yuan"])
            su_ratio = m.get("first_year_self_use_ratio")
            sur = st.columns(4)
            sur[0].metric("首年需量电费节省", f"{d_sav / 1e4:,.2f} 万元", delta="为负说明抬高了月峰值需量" if d_sav < -0.01 else ("按需量电价计" if cfg.financial.demand_charge_price_yuan_per_kw_month > 0 else "需量电价设为 0"), delta_color="normal" if d_sav >= 0 else "inverse", border=True)
            sur[1].metric("首年总毛收益（含需量）", f"{tot_g / 1e4:,.2f} 万元", help="电量套利毛收益 + 需量电费节省，进入现金流与净现金流核算。", border=True)
            sur[2].metric("首年放电自用比例", f"{su_ratio * 100:.1f}%" if su_ratio is not None else "—", help="自用放电量 / 总放电电量（交流侧）。剩余部分若允许上网则按上网电价结算。", border=True)
            lmode = "允许余电上网" if cfg.load.allow_grid_export else "严格防逆流"
            cap_imp = f"，关口上限 {cfg.load.max_grid_import_kw:.0f} kW" if cfg.load.max_grid_import_kw > 0 else ""
            sur[3].metric("关口运行模式", lmode, delta=f"{cfg.load.source_type} 负荷{cap_imp}", delta_color="off", border=True)

        st.caption(spread_multiplier_note)
        st.caption(f"配置指纹 SHA-256：`{result.config_hash[:16]}…`（完整 64 位指纹见导出报告，可用于复现核验）")
        for w in result.warnings:
            st.warning(f"风险提示：{w}")
        if result.stopped_reason:
            st.info(f"寿命/阈值停止说明：{result.stopped_reason}")

        st.plotly_chart(
            cashflow_figure(result, source_label=config_source_label(result.config)),
            width="stretch",
            theme=None,
        )

        c_left, c_right = st.columns([3, 2])
        with c_left:
            st.plotly_chart(
                yearly_degradation_figure(result, source_label=config_source_label(result.config)),
                width="stretch",
                theme=None,
            )
        with c_right:
            st.markdown("#### 测算解读（基于当前模型结果）")
            eff = m.get("actual_ac_round_trip_efficiency")
            spread = m.get("first_year_avg_price_spread_yuan_per_kwh")
            total_efc = m.get("total_equivalent_cycles") or 0.0
            share_life = total_efc / cfg.battery.cycle_life * 100 if cfg.battery.cycle_life else 0
            disc_rate = cfg.financial.discount_rate * 100
            insights: list[str] = []
            if spread is not None:
                eff_txt = f"{eff * 100:.1f}%" if eff is not None else "—（首年未充放）"
                insights.append(
                    f"首年加权充电均价与放电均价之差为 **{spread:.3f} 元/kWh**；模型交流侧实际充放电量比为 **{eff_txt}**（设定 RTE={cfg.battery.round_trip_efficiency:.0%}）。"
                )
            else:
                insights.append("首年未发生有效充放电（如全天电价平坦且低于充放门槛），模型如实给出零收益而不虚增循环。")
            insights.append(
                f"全周期累计等效循环约 **{total_efc:,.0f} 次**，相当于额定循环寿命（{cfg.battery.cycle_life:,} 次）的 **{share_life:.1f}%**。"
            )
            f_soh = m.get("final_soh")
            if m.get("total_operating_years") is not None and f_soh is not None:
                insights.append(f"模型有效运行年限约 **{m['total_operating_years']:.2f} 年**，末年 SOH 约为 **{f_soh:.2%}**。")
            else:
                insights.append("项目未进入有效运行期（可能因 SOH 低于退役阈值等），现金流仅含第 0 期初始投资。")
            if irr_val is not None:
                diff = irr_val * 100 - disc_rate
                insights.append(f"IRR 相对设定折现率（{disc_rate:.1f}%）的超额收益约 **{diff:+.2f} 个百分点**。")
            for text in insights:
                st.markdown(f"- {text}")

        with st.expander("查看逐年详细测算表", expanded=False):
            ydf = result.yearly.copy()
            ydf["gross_wan"] = ydf["gross_arbitrage_yuan"] / 1e4
            ydf["demand_wan"] = ydf["demand_savings_yuan"] / 1e4 if "demand_savings_yuan" in ydf.columns else 0.0
            ydf["om_wan"] = ydf["om_cost_yuan"] / 1e4
            ydf["net_cf_wan"] = ydf["net_cash_flow_yuan"] / 1e4
            cols_y = [
                ("year_index", "运行年"),
                ("soh", "SOH(%)"),
                ("available_capacity_kwh", "可用容量(kWh)"),
                ("charge_grid_kwh", "充电量(kWh,交流侧)"),
                ("discharge_grid_kwh", "放电量(kWh,交流侧)"),
                ("gross_wan", "电量毛收益(万元)"),
                ("demand_wan", "需量节省(万元)"),
                ("om_wan", "运维成本(万元)"),
                ("net_cf_wan", "净现金流(万元)"),
                ("equivalent_cycles", "当年EFC(次)"),
            ]
            brief = ydf[[c for c, _ in cols_y if c in ydf.columns]].rename(columns=dict(cols_y))
            brief["SOH(%)"] = brief["SOH(%)"] * 100
            st.dataframe(brief.round(2), hide_index=True, width="stretch")


def _first_workday_of_june(year: int) -> date:
    d = date(year, 6, 15)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def _render_curves_tab(tabs: list[Any], result: ProjectResult) -> None:
    with tabs[1]:
        cfg = result.config
        st.subheader("充放电功率、电价、SOC 与关口负荷曲线")
        ops = [op for op in result.operations if op.intervals is not None]
        if not ops:
            st.info("当前结果未保留逐时仿真明细，请调整参数重新运行。")
            return

        year_map = {f"第 {op.year} 运行年（SOH={op.soh:.1%}，可用容量 {op.available_capacity_kwh:,.0f} kWh）": op.year for op in ops}
        cal_year = cfg.dispatch.calendar_year
        c1, c2 = st.columns(2)
        selected_label = c1.selectbox("选择运行年份", options=list(year_map.keys()), key="curve_year_label")
        target_year = year_map[selected_label]

        min_d = date(cal_year, 1, 1)
        max_d = date(cal_year, 12, 31)
        default_d = _first_workday_of_june(cal_year)
        cur_d = st.session_state.get("curve_date_input", default_d)
        if not isinstance(cur_d, date) or not (min_d <= cur_d <= max_d):
            st.session_state["curve_date_input"] = default_d

        target_date = c2.date_input("选择具体日期（建议选工作日观察削峰填谷）", min_value=min_d, max_value=max_d, key="curve_date_input")
        intervals = result.hourly(target_year)
        day_df = intervals.loc[intervals.index.date == target_date]
        if day_df.empty:
            st.warning("所选日期无数据。")
            return

        day_charge = float(day_df["charge_grid_kwh"].sum())
        day_discharge = float(day_df["discharge_grid_kwh"].sum())
        day_gross = float((day_df["discharge_grid_kwh"] * day_df["price"]).sum() - (day_df["charge_grid_kwh"] * day_df["price"]).sum())
        day_end_soc_pct = float(day_df["soc_pct"].iloc[-1])

        if cfg.load.enabled and "load_kw" in day_df.columns:
            st.markdown(f"#### 关口负荷视角：原始负荷 vs 净负荷削峰填谷与自用/上网拆分（{target_date}）")
            l1, l2, l3, l4 = st.columns(4)
            base_peak = float(day_df["load_kw"].max())
            net_peak = float(day_df["net_load_kw"].max())
            su_kwh = float(day_df["self_use_discharge_kwh"].sum()) if "self_use_discharge_kwh" in day_df.columns else 0.0
            ex_kwh = float(day_df["export_discharge_kwh"].sum()) if "export_discharge_kwh" in day_df.columns else 0.0
            su_share = su_kwh / (su_kwh + ex_kwh) * 100 if (su_kwh + ex_kwh) > 1e-6 else 0.0
            l1.metric("当日企业原始最大负荷", f"{base_peak:,.1f} kW", border=True)
            l2.metric("配储能后最大关口净负荷", f"{net_peak:,.1f} kW", delta=f"{net_peak - base_peak:+.1f} kW 相对基线", delta_color="inverse" if net_peak > base_peak else "normal", border=True)
            l3.metric("当日自用 / 上网放电", f"{su_kwh:,.0f} / {ex_kwh:,.0f} kWh", border=True)
            l4.metric("当日放电自用占比", f"{su_share:.1f}%", border=True)
            st.plotly_chart(
                load_netload_dispatch_figure(
                    intervals,
                    target_date,
                    source_label=config_source_label(cfg),
                    max_grid_import_kw=cfg.load.max_grid_import_kw,
                    allow_export=cfg.load.allow_grid_export,
                ),
                width="stretch",
                theme=None,
            )
            st.divider()

        st.markdown("#### 传统电量视角：充放电功率、电价与 SOC")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("当日充电量（电网侧）", f"{day_charge:,.1f} kWh", border=True)
        m2.metric("当日放电量（电网侧）", f"{day_discharge:,.1f} kWh", border=True)
        m3.metric("当日电量毛收益（按时段电价）", f"{day_gross:,.2f} 元", border=True)
        m4.metric("当日结束 SOC", f"{day_end_soc_pct:.1f}%", border=True)

        b = cfg.battery
        st.plotly_chart(
            daily_dispatch_figure(
                intervals, target_date, b.min_soc, b.max_soc, source_label=config_source_label(cfg)
            ),
            width="stretch",
            theme=None,
        )

        if cfg.load.enabled and cfg.financial.demand_charge_price_yuan_per_kw_month >= 0:
            mdf = build_monthly_demand_table(intervals, cfg.financial.demand_charge_price_yuan_per_kw_month)
            st.markdown("#### 全年月度最大需量与基本电费对账")
            st.plotly_chart(
                monthly_demand_figure(
                    mdf,
                    source_label=config_source_label(cfg),
                    demand_price_yuan_per_kw_month=cfg.financial.demand_charge_price_yuan_per_kw_month,
                ),
                width="stretch",
                theme=None,
            )
            tot_demand_save = float(mdf["demand_savings_yuan"].sum())
            y_row = result.yearly.loc[result.yearly["year_index"] == target_year]
            ann_demand_save = float(y_row["demand_savings_yuan"].iloc[0]) if len(y_row) else float("nan")
            st.caption(
                f"对账：逐月 `(基线月最大净负荷 − 配储后月最大净负荷) × 需量电价` 求和 = **{tot_demand_save:,.2f} 元**，"
                f"年度汇总表第 {target_year} 运行年 `demand_savings_yuan` = **{ann_demand_save:,.2f} 元**。"
            )
            with st.expander("查看月度最大需量明细表", expanded=False):
                st.dataframe(mdf.round(2), hide_index=True, width="stretch")

        st.markdown("#### 全年季节性充放电分布（月 × 小时平均功率）")
        h1, h2 = st.columns(2)
        h1.plotly_chart(
            seasonal_power_heatmap_figure(intervals, "charge", source_label=config_source_label(cfg)),
            width="stretch",
            theme=None,
        )
        h2.plotly_chart(
            seasonal_power_heatmap_figure(intervals, "discharge", source_label=config_source_label(cfg)),
            width="stretch",
            theme=None,
        )

        with st.expander("查看当日逐时数据明细", expanded=False):
            base_cols = ["timestamp", "price", "period_type", "charge_power_kw", "discharge_power_kw", "soc_pct"]
            extra_cols = [c for c in ("load_kw", "net_load_kw", "self_use_discharge_kwh", "export_discharge_kwh") if c in day_df.columns]
            show = day_df.reset_index()[base_cols + extra_cols].rename(columns=INTERVAL_COLUMN_LABELS)
            st.dataframe(show.round(3), hide_index=True, width="stretch", height=420)
            st.download_button(
                f"下载 {target_date} 逐时明细 CSV",
                data=day_df.to_csv(encoding="utf-8-sig").encode("utf-8"),
                file_name=f"dispatch_{target_date.isoformat()}.csv",
                mime="text/csv",
            )


def _format_sens_table(df: pd.DataFrame) -> pd.DataFrame:
    out = df[["value", "is_baseline", "irr", "npv_yuan", "static_payback_years", "first_year_gross_arbitrage_yuan"]].copy()
    out["irr_pct"] = out["irr"].apply(lambda v: round(v * 100, 2) if pd.notna(v) else None)
    out["npv_wan"] = (out["npv_yuan"] / 1e4).round(2)
    out["pb"] = out["static_payback_years"].round(2)
    out["gross_wan"] = (out["first_year_gross_arbitrage_yuan"] / 1e4).round(2)
    return out[["value", "is_baseline", "irr_pct", "npv_wan", "pb", "gross_wan"]].rename(
        columns={
            "value": "因素取值",
            "is_baseline": "是否基准",
            "irr_pct": "IRR(%)",
            "npv_wan": "NPV(万元)",
            "pb": "静态回收期(年)",
            "gross_wan": "首年毛收益(万元)",
        }
    )


def _render_sensitivity_tab(tabs: list[Any], config: SimulationConfig | None) -> None:
    with tabs[2]:
        st.subheader("敏感性分析（价差 / 单价 / 衰减）")
        st.markdown(
            "- **峰谷价差倍数**：以谷段均价为基准缩放溢价，公式 `p'(t) = p_谷均 + k × (p(t) − p_谷均)`，"
            "`k=1` 不变，`k=1.2` 峰谷溢价扩大 20%。\n"
            "- **系统单价**：直接改变 CAPEX、运维费与残值，通过精确财务重算快速获得（复用物理缓存，无需重新解 LP）。\n"
            "- **年衰减率**：改变逐年可用容量 `SOH_y = (1-d)^(y-1)`，每年重新做充放电优化。"
        )

        metric_choice = st.radio(
            "图表纵轴指标",
            options=["irr", "npv_yuan", "static_payback_years"],
            format_func=lambda k: {"irr": "IRR（%）", "npv_yuan": "NPV（万元）", "static_payback_years": "静态回收期（年）"}[k],
            horizontal=True,
            key="sens_metric_choice",
        )

        b1, b2 = st.columns([2, 1])
        run_core = b1.button("运行三大核心敏感性（价差 / 单价 / 衰减）", type="primary")
        extra_factors = b2.multiselect(
            "附加因素（可选）",
            options=["efficiency", "cycles_per_day"],
            format_func=lambda k: FACTOR_META[k][0],
            key="sens_extra_factors",
        )

        if run_core:
            if config is None:
                st.error("当前配置存在参数错误，请先修正后再运行敏感性分析。")
            else:
                cfg_json = config.to_json()
                factors = ["spread", "unit_cost", "degradation", *extra_factors]
                tables: dict[str, pd.DataFrame] = {}
                prog = st.progress(0.0, text="准备计算敏感性...")
                for i, factor in enumerate(factors):
                    prog.progress(i / len(factors), text=f"正在计算：{FACTOR_META[factor][0]} ...")
                    values = tuple(default_factor_values(config, factor, count=5))
                    tables[factor] = _cached_one_way(cfg_json, factor, values)
                prog.progress(1.0, text="敏感性计算完成")
                st.session_state["sens_results"] = tables
                st.session_state["sens_config_json"] = cfg_json
                st.session_state["sens_source_label"] = config_source_label(config)
                prog.empty()

        tables = st.session_state.get("sens_results")
        if tables:
            if config is None or st.session_state.get("sens_config_json") != config.to_json():
                st.warning("提示：当前页面参数已变化，以下敏感性图表对应的是上次点击运行时保存的参数快照。")
            sens_src = st.session_state.get("sens_source_label") or (config_source_label(config) if config is not None else DEFAULT_DEMO_SOURCE_LABEL)
            st.plotly_chart(
                tornado_figure(
                    build_tornado_table(tables, metric=metric_choice), metric=metric_choice, source_label=sens_src
                ),
                width="stretch",
                theme=None,
            )

            for factor, df in tables.items():
                bval = baseline_factor_value(config, factor) if config is not None else (df.loc[df["is_baseline"], "value"].iloc[0] if df["is_baseline"].any() else "—")
                st.markdown(f"#### {FACTOR_META[factor][0]}（基准值：{bval}）")
                c_left, c_right = st.columns([3, 2])
                c_left.plotly_chart(
                    one_way_sensitivity_figure(
                        df, factor, metric=metric_choice, source_label=sens_src
                    ),
                    width="stretch",
                    theme=None,
                )
                c_right.dataframe(_format_sens_table(df), hide_index=True, width="stretch")
        else:
            st.info("点击上方按钮开始计算敏感性。已缓存的组合再次查看无需重复求解。")

        st.divider()
        st.markdown("#### 双因素敏感性热力图")
        factor_names = list(FACTOR_META.keys())
        hc1, hc2, hc3, hc4 = st.columns(4)
        row_f = hc1.selectbox("行因素", options=factor_names, index=0, format_func=lambda k: FACTOR_META[k][0], key="heatmap_row_factor")
        col_options = [f for f in factor_names if f != row_f]
        col_f = hc2.selectbox("列因素", options=col_options, index=col_options.index("unit_cost") if "unit_cost" in col_options else 0, format_func=lambda k: FACTOR_META[k][0], key="heatmap_col_factor")
        grid_n = hc3.selectbox("每轴采样点数", options=[3, 4, 5], index=1, key="heatmap_grid_n")
        hm_metric = hc4.selectbox("热力图指标", options=["irr", "npv_yuan", "static_payback_years"], format_func=lambda k: {"irr": "IRR", "npv_yuan": "NPV(万元)", "static_payback_years": "静态回收期(年)"}[k], key="heatmap_metric")

        if st.button("计算双因素热力图"):
            if config is None:
                st.error("请先修正参数错误。")
            else:
                cfg_json = config.to_json()
                r_vals = tuple(default_factor_values(config, row_f, count=int(grid_n)))
                c_vals = tuple(default_factor_values(config, col_f, count=int(grid_n)))
                with st.spinner(f"正在计算 {FACTOR_META[row_f][0]} × {FACTOR_META[col_f][0]} 双因素网格..."):
                    tidy = _cached_two_way(cfg_json, row_f, r_vals, col_f, c_vals)
                    st.session_state["heatmap_tidy"] = tidy
                    st.session_state["heatmap_meta"] = (row_f, col_f, cfg_json)
                    st.session_state["heatmap_source_label"] = config_source_label(config)

        hm_tidy = st.session_state.get("heatmap_tidy")
        if hm_tidy is not None:
            r_f, c_f, hm_cfg_json = st.session_state["heatmap_meta"]
            if config is not None and hm_cfg_json != config.to_json():
                st.caption("注：该热力图为上次参数快照计算结果。")
            pivot = pivot_sensitivity(hm_tidy, metric=hm_metric)
            st.plotly_chart(
                heatmap_figure(
                    pivot,
                    FACTOR_META[r_f][0],
                    FACTOR_META[c_f][0],
                    metric=hm_metric,
                    source_label=st.session_state.get("heatmap_source_label") or (config_source_label(config) if config is not None else DEFAULT_DEMO_SOURCE_LABEL),
                ),
                width="stretch",
                theme=None,
            )


def _render_load_hand_check_block() -> None:
    """手算算例 2 独立对账表（全部数字取自闭式理论函数与模型实测，零硬编模型值）。"""
    st.markdown("##### 手算算例 2：恒定企业负荷 20 kW + 严格防逆流（验证自用受限与防逆流年损失）")
    st.caption(
        "100 kWh / 50 kW，RTE=0.64（η_c=η_d=0.8），SOC 10%–90%（下限 10 kWh）；谷段 00:00–01:00 电价 0.20、平段 0.70、"
        "峰段 12:00–13:00 电价 1.00 元/kWh；企业全天恒定负荷 20 kW、禁止上网。谷段仅 1 小时，电网侧最多充 50 kW×1h=50 kWh"
        "（电池侧 +40 kWh，SOC 由 10 升至 50 kWh），可放出 (50−10)×0.8 = 32 kWh；受防逆流约束峰段最多放 20 kWh，其余 12 kWh 在平段 0.70 元/kWh 释放。"
    )
    hc_cfg2 = build_load_hand_check_config(load_enabled=True)
    hc_exp2 = expected_load_hand_check_values(2025)
    hc_res2 = _cached_simulate(hc_cfg2.to_json(), keep_hourly=True)
    hc_off_cfg = build_load_hand_check_config(load_enabled=False)
    hc_off_res = _cached_simulate(hc_off_cfg.to_json(), keep_hourly=False)

    m2 = hc_res2.metrics
    y1 = hc_res2.yearly.iloc[0]
    h1 = hc_res2.hourly(1).loc["2025-01-01"]

    compare2 = pd.DataFrame(
        [
            ("每日电网侧充电量（kWh）", "50 kW × 1h（谷段时长） = 50", hc_exp2["grid_charge_per_day_kwh"], float(y1["charge_grid_kwh"]) / 365.0),
            ("充后电池 SOC（kWh）", "初始 10 + 50×0.8 = 50", hc_exp2["soc_after_charge_kwh"], float(h1["soc_kwh"].max())),
            ("每日交流侧放电量（kWh）", "(50−10)×0.8 = 32", hc_exp2["grid_discharge_per_day_kwh"], float(y1["discharge_grid_kwh"]) / 365.0),
            ("首年充电购电成本（元）", "50×0.20×365 = 3,650.00", hc_exp2["charge_cost_per_day_yuan"] * 365.0, float(m2["first_year_charge_cost_yuan"])),
            ("首年放电抵扣电费（元）", "(20×1.00 + 12×0.70)×365 = 10,366.00", hc_exp2["discharge_revenue_per_day_yuan"] * 365.0, float(m2["first_year_discharge_revenue_yuan"])),
            ("首年毛套利收益（元）", "18.4×365 = 6,716.00", hc_exp2["annual_gross_yuan"], float(m2["first_year_gross_arbitrage_yuan"])),
            ("年末 SOC 闭合（kWh）", "回到下限 10.0 kWh", hc_exp2["soc_end_of_year_kwh"], float(h1["soc_kwh"].iloc[-1])),
            (
                "防逆流导致的年收益损失（元）",
                "无负荷约束年收益 8030 − 防逆流 6716 = 1314.00",
                hc_exp2["annual_load_loss_yuan"],
                float(hc_off_res.metrics["first_year_gross_arbitrage_yuan"]) - float(m2["first_year_gross_arbitrage_yuan"]),
            ),
        ],
        columns=["复核项目", "手算公式", "理论值", "模型输出值"],
    )
    st.dataframe(compare2.round(6), hide_index=True, width="stretch")
    max_err2 = max(abs(row["理论值"] - row["模型输出值"]) for _, row in compare2.iterrows())
    if max_err2 < 1e-6:
        st.success(f"✅ 手算算例 2 输出与独立手算公式完全一致（最大绝对误差 {max_err2:.2e}），防逆流年机会损失精确为 1,314.00 元。")
    else:
        st.warning(f"手算算例 2 数值偏差提示：最大绝对误差 {max_err2:.2e}。")
    with st.expander("查看手算算例 2 的 JSON 配置（可下载到本地复算）", expanded=False):
        st.code(hc_cfg2.to_json(), language="json")
        st.download_button(
            "下载手算算例 2 JSON",
            data=config_to_json_bytes(hc_cfg2),
            file_name="hand_check_load_case.json",
            mime="application/json",
        )



def _render_v030_deep_analysis_tab(tabs: list[Any], result: ProjectResult | None, is_stale: bool) -> None:
    """第 8 个顶层标签页：账单对账/计费比选、投融资杠杆与税务、ASTM 雨流寿命、官方政策比例库。

    工程约束：
    - 不新增嵌套 ``st.tabs``（顶层 ``app_test.tabs`` 数量恒等于 8），用横向单选切换 4 个子面板，只渲染当前选中面板；
    - 所有计算走核心模块纯函数与 ``@st.cache_data`` 缓存，界面只做参数组装与展示；
    - 主模型 IRR/NPV 与 ``config_hash`` 不受本页参数影响，扩展口径在说明文字中明确标注。
    """
    with tabs[7]:
        st.subheader("💳 账单对账 · 投融资杠杆 · 雨流寿命 · 官方政策库")
        st.caption(
            "v0.3.0 扩展分析能力。本节融资、所得税、基本电费计费方式与雨流寿命参数均为独立后处理参数（演示默认值），"
            "不会改写主模型的税前 IRR/NPV 与配置 SHA-256 指纹。"
        )
        if result is None or is_stale:
            st.warning("当前输入存在校验错误或尚未得到有效仿真结果，请先在「测算总览」修正参数后再查看扩展分析。")
            return

        cfg = result.config
        cfg_json = cfg.to_json()
        view = st.radio(
            "选择扩展分析模块",
            options=["🏦 投融资杠杆与税务", "💳 月度账单与计费比选", "🔋 雨流循环寿命", "🏛️ 官方政策比例库"],
            horizontal=True,
            key="adv_view_selector",
        )

        # 始终缓存一份当前投融资摘要写入 session_state，方便任何入口导出 Excel 时口径一致
        fin_p = _financing_params_from_state(st.session_state)
        fin_json = json.dumps(asdict(fin_p), sort_keys=True, ensure_ascii=False)
        fin_rep = _cached_financing(cfg_json, fin_json)
        st.session_state["adv_financing_json"] = fin_json

        if view == "🏦 投融资杠杆与税务":
            st.markdown("##### 1. 贷款结构与所得税参数（演示参数，工程应用请按银行授信与税法口径调整）")
            r1 = st.columns(4)
            r1[0].slider("贷款比例（%）", min_value=0.0, max_value=85.0, step=5.0, value=70.0, key="v3_loan_ratio_pct", help="银行贷款占初始 CAPEX 的比例；0% 表示全部自有资金。")
            r1[1].slider("贷款年利率（%）", min_value=0.0, max_value=12.0, step=0.1, value=4.5, key="v3_loan_rate_pct")
            r1[2].number_input("贷款期限（年）", min_value=1, max_value=25, step=1, value=8, key="v3_loan_term", help="若电池因 SOH 衰减提前退役或超过合同期末，剩余本金自动在当年全部结清。")
            r1[3].selectbox(
                "还款方式",
                options=list(REPAYMENT_METHODS),
                format_func=lambda m: REPAYMENT_METHOD_LABELS[m],
                key="v3_loan_method",
            )
            r2 = st.columns([1, 1, 1, 1, 1.3])
            r2[0].number_input("企业所得税基准税率（%）", min_value=0.0, max_value=40.0, step=1.0, value=25.0, key="v3_income_tax_pct")
            r2[1].number_input("免征所得税年数", min_value=0, max_value=10, step=1, value=0, key="v3_tax_free_years")
            r2[2].number_input("减半征收年数", min_value=0, max_value=10, step=1, value=0, key="v3_tax_half_years")
            r2[3].number_input("折旧年限（年）", min_value=1, max_value=25, step=1, value=10, key="v3_depreciation_years")
            r2[4].button("套用“三免三减半”预设", on_click=_cb_three_free_three_half, width="stretch")

            fp = _financing_params_from_state(st.session_state)
            try:
                fin_rep = _cached_financing(cfg_json, json.dumps(asdict(fp), sort_keys=True, ensure_ascii=False))
            except ValueError as exc:
                st.error(f"投融资参数无效：{exc}")
                return

            m = fin_rep.metrics
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("全投资税后 IRR", f"{m['unlevered_after_tax_irr'] * 100:.2f}%" if m["unlevered_after_tax_irr"] is not None else "无实根", help="融资无关口径（FCFF），不含利息税盾；对照主模型税前 IRR。")
            k2.metric("资本金 IRR（含杠杆）", f"{m['equity_irr'] * 100:.2f}%" if m["equity_irr"] is not None else "无实根", help=f"贷款 {fp.loan_ratio*100:.0f}%、利率 {fp.loan_annual_rate*100:.2f}%、{fp.loan_term_years} 年{REPAYMENT_METHOD_LABELS[fp.repayment_method]}。")
            k3.metric("最小偿债备付率 DSCR", f"{m['min_dscr']:.2f}" if m["min_dscr"] is not None else "—（无贷款）", help="CFADS / 本息支出；低于 1 表示当年经营可偿债现金流不足以还本付息。")
            k4.metric("累计利息支出", f"{m['total_interest_yuan'] / 1e4:,.2f} 万元", help=f"贷款本金 {m['loan_principal_yuan'] / 1e4:,.2f} 万元，自筹资本金 {m['equity_initial_yuan'] / 1e4:,.2f} 万元。")

            main_pretax_irr = result.metrics.get("irr")
            main_txt = f"{main_pretax_irr * 100:.2f}%" if main_pretax_irr is not None else "—"
            lev_txt = "无实根" if m["equity_irr"] is None else f"资本金 IRR 较全投资税后 IRR {'高' if m['equity_minus_unlevered_irr_pct_points'] >= 0 else '低'} {abs(m['equity_minus_unlevered_irr_pct_points']):.2f} 个百分点"
            st.info(
                f"口径对照：主模型全投资税前 IRR = {main_txt} → 扣除折旧抵税后的企业所得税后为全投资税后 IRR = "
                f"{m['unlevered_after_tax_irr'] * 100 if m['unlevered_after_tax_irr'] is not None else float('nan'):.2f}% → 叠加债务杠杆与利息税盾后为资本金 IRR = "
                f"{m['equity_irr'] * 100 if m['equity_irr'] is not None else float('nan'):.2f}%（{lev_txt}）。"
                f"会计大恒等式：股东累计净收益 = 全投资税前累计净收益 − 利息总额 − 股东口径所得税（闭合残差 {m['equity_profit_bridge_residual_yuan']:.1e} 元）。"
            )
            st.caption("注：折旧采用直线法、残值率取主模型残值率，最后一个实际运行年补足剩余未提折旧使期末账面净值等于残值；亏损按 FIFO 结转弥补（默认最长 5 年），亏损本身不产生现金退税。")

            st.plotly_chart(
                equity_jcurve_figure(
                    fin_rep.schedule_df,
                    m["equity_initial_yuan"],
                    equity_irr=m["equity_irr"],
                    source_label="数据来源：投融资扩展模型输出（贷款与税率参数为演示值）｜模型估算，以实际运行为准",
                ),
                width="stretch",
                theme=None,
            )
            c_left, c_right = st.columns([1, 1.25])
            with c_left:
                st.markdown("**投融资核心指标汇总**")
                st.dataframe(
                    financing_summary_df(fin_rep, unlevered_pretax_irr=main_pretax_irr),
                    hide_index=True,
                    width="stretch",
                )
            with c_right:
                st.markdown("**还本付息、所得税与现金流逐年计划**")
                show_cols = [
                    "运行年", "期初贷款余额(元)", "偿还本金(元)", "支付利息(元)", "本息合计(元)",
                    "期末贷款余额(元)", "折旧额(元)", "全投资企业所得税(元)", "股东口径所得税(元)",
                    "资本金现金流(元)", "偿债备付率DSCR",
                ]
                st.dataframe(fin_rep.schedule_df[show_cols], hide_index=True, width="stretch")

        elif view == "💳 月度账单与计费比选":
            st.markdown("##### 1. 月度电费账单拆解与对账桥（启用负荷时可用）")
            if not cfg.load.enabled:
                st.info(
                    "月度电费账单与「按需量 vs 按容量」基本电费比选依赖企业逐时负荷曲线（当前未启用负荷，主模型不计需量收益）。"
                    "请前往「🏭 负荷与容量寻优」勾选启用负荷曲线，或直接在侧边栏点击「日间工厂防逆流与需量协同」一键载入演示场景后回到本页。"
                )
            else:
                b_row1 = st.columns(4)
                b_row1[0].selectbox(
                    "基本电费计费方式",
                    options=["demand", "capacity"],
                    format_func=lambda m: "按需量计费" if m == "demand" else "按变压器容量计费",
                    key="v3_basic_mode",
                )
                b_row1[1].number_input("变压器合同容量（kVA）", min_value=50.0, max_value=200000.0, step=50.0, value=1250.0, key="v3_transformer_kva")
                b_row1[2].number_input("按容量计费单价（元/kVA·月）", min_value=0.0, max_value=200.0, step=1.0, value=26.0, key="v3_capacity_price")
                b_row1[3].metric(
                    "主模型需量电价",
                    f"{cfg.financial.demand_charge_price_yuan_per_kw_month:.2f} 元/kW·月",
                    help="按需量计费默认直接采用主模型中的需量电价（可在高级参数中调整），确保账单与主模型口径一致。",
                )
                b_row2 = st.columns(4)
                b_row2[0].checkbox("启用合同核定需量上限", value=False, key="v3_use_contracted_demand", help="启用后，实际最大需量超过核定值的部分按倍率加价（对应合同最大需量超限计费规则）。")
                b_row2[1].number_input("合同核定需量（kW）", min_value=10.0, max_value=100000.0, step=10.0, value=1000.0, key="v3_contracted_demand_kw", disabled=not st.session_state.get("v3_use_contracted_demand", False))
                b_row2[2].number_input("超核定部分倍率", min_value=1.0, max_value=5.0, step=0.1, value=2.0, key="v3_excess_mult", disabled=not st.session_state.get("v3_use_contracted_demand", False))
                b_row2[3].checkbox("启用 260 kWh/kVA 需量折扣", value=False, key="v3_demand_discount_260", help="行业政策常见激励：月每 kVA 用电量达到阈值（如 260 kWh）时，需量电价按折扣系数（如 0.9）执行。政策适用性以当地现行文件为准。")

                bp = _billing_params_from_state(st.session_state, cfg)
                bp_json = json.dumps(asdict(bp), sort_keys=True, ensure_ascii=False)
                try:
                    bill_res = _cached_bill(cfg_json, bp_json)
                except ValueError as exc:
                    st.error(f"账单参数无效：{exc}")
                    return

                bm = bill_res.metrics
                bk1, bk2, bk3, bk4 = st.columns(4)
                bk1.metric("账单口径年节省电费", f"{bm['annual_bill_savings_yuan'] / 1e4:,.2f} 万元", delta=f"节费率 {bm['annual_bill_savings_pct']:.2f}%")
                bk2.metric("其中：电度电费净节省", f"{bm['annual_energy_savings_yuan'] / 1e4:,.2f} 万元")
                bk3.metric("其中：基本电费净节省", f"{bm['annual_basic_charge_savings_yuan'] / 1e4:,.2f} 万元", delta=f"计费方式：{'按需量' if bp.basic_charge_mode == 'demand' else '按容量'}", delta_color="off")
                max_gap = max(
                    abs(bm["bridge_row6_vs_engine_yuan"]),
                    abs(bm["bridge_row8_vs_row6_share_yuan"]),
                    abs(bm["bridge_row12_vs_engine_yuan"]),
                )
                bk4.metric("对账桥最大闭合残差", f"{max_gap:.2e} 元", delta="闭合 PASS" if max_gap < 1e-4 else "需检查", delta_color="normal" if max_gap < 1e-4 else "inverse")

                st.plotly_chart(
                    monthly_bill_comparison_figure(
                        bill_res.monthly_df,
                        source_label="数据来源：基于仿真逐时关口功率与企业负荷按电价规则逐格计算｜负荷与电价为当前配置口径",
                        mode_label="按需量计费" if bp.basic_charge_mode == "demand" else "按变压器容量计费",
                    ),
                    width="stretch",
                    theme=None,
                )
                st.markdown("**逐月配储前后电费明细（万元/元，含合计行）**")
                st.dataframe(bill_res.display_monthly_df(include_total=True), hide_index=True, width="stretch")
                with st.expander("查看「账单 → 引擎毛收益 → 业主净现金流」14 行精确对账桥", expanded=True):
                    st.dataframe(bill_res.reconciliation_df, hide_index=True, width="stretch")
                    st.caption(
                        "若「基本电费净节省」与主模型「首年需量电费节省」不同，通常是因为合同核定需量分段加价、260 kWh/kVA 折扣或计费容量方式不同；"
                        "对账桥已把全部差额显式列为调整项并闭合到引擎净现金流，不存在黑箱残差。"
                    )

                st.markdown("##### 2. 「按需量计费 vs 按变压器容量计费」最优比选（各自重新优化充放电策略）")
                st.caption("将分别执行按需量、按容量两套最优 LP 调度并计算配储前基线电费。按需量调度计入需量电价，按容量模式下调度需量权重设为 0（基本电费固定，纯电量收益精确最优）。")
                cmp_kwargs = {
                    "transformer_capacity_kva": bp.transformer_capacity_kva,
                    "capacity_price_yuan_per_kva_month": bp.capacity_charge_price_yuan_per_kva_month,
                    "contracted_demand_kw": bp.contracted_demand_kw,
                    "excess_demand_multiplier": bp.excess_demand_multiplier,
                    "enable_demand_discount_260": bp.enable_demand_discount_260,
                    "demand_discount_factor": bp.demand_discount_factor,
                }
                if st.button("运行两种基本电费计费方式比选", key="run_basic_mode_compare_btn", type="secondary"):
                    with st.spinner("正在运行按需量 / 按容量两套 LP 调度与账单比选（首次约数秒，完成后自动缓存）..."):
                        cmp_res = _cached_mode_compare(cfg_json, json.dumps(cmp_kwargs, sort_keys=True))
                    st.session_state["v3_mode_compare_summary"] = cmp_res["summary_df"]
                    for line in cmp_res["advice_lines"]:
                        st.markdown(f"- {line}")
                if isinstance(st.session_state.get("v3_mode_compare_summary"), pd.DataFrame) and not st.session_state.get("_current_is_stale", False):
                    st.dataframe(st.session_state["v3_mode_compare_summary"], hide_index=True, width="stretch")

        elif view == "🔋 雨流循环寿命":
            st.markdown("##### ASTM E1049-85 标准雨流循环计数与 Miner 疲劳累积损伤分析")
            years = [op.year for op in result.operations]
            lc1, lc2, lc3 = st.columns([1, 1.4, 2.6])
            life_yr = lc1.selectbox("分析运行年", options=years, key="v3_life_year") if years else 1
            lc2.slider("寿命幂指数 k（DOD 敏感度）", min_value=1.0, max_value=2.5, step=0.1, value=1.0, key="v3_dod_exponent", help="N(DOD) = N_ref × DOD^(-k)。k=1 为纯吞吐量线性寿命；k>1 表示浅循环相对于深循环具有更高寿命倍数（更浅充放单次损伤更低）。")
            lc3.caption("口径说明：本模块对首年/所选年逐时 SOC 序列做标准雨流计数，是独立的循环级寿命诊断工具；主模型的 SOH 仍按年容量衰减率线性演进（未把 Miner 损伤重复折算进主模型现金流）。")

            dod_k = float(st.session_state.get("v3_dod_exponent", 1.0))
            try:
                life_res = _cached_life(cfg_json, int(life_yr), dod_k)
            except (KeyError, ValueError) as exc:
                st.warning(f"该运行年无可用逐时 SOC 明细：{exc}")
                return
            lm = life_res.metrics
            lk1, lk2, lk3, lk4 = st.columns(4)
            lk1.metric("雨流 DOD 加权等效循环", f"{lm['rainflow_dod_equivalent_cycles']:.2f} 次", help="Σ(count × DOD)，满充满放等效口径。")
            lk2.metric("主引擎 EFC 对照", f"{lm['engine_equivalent_cycles']:.2f} 次", help=f"相对差 {lm['rainflow_vs_engine_efc_diff_pct']:.2f}%（主要来自跨日残余半循环与年初 SOC 片段）。")
            lk3.metric("循环加权平均 DOD", f"{lm['dod_weighted_avg'] * 100:.2f}%")
            lk4.metric("Miner 寿命损伤 D", f"{lm['miner_life_damage']:.5f}", help=f"D=1 对应参考循环寿命耗尽；按首年速率外推参考年数 {lm['estimated_cycle_life_years']:.1f} 年（未计日历老化）。")

            st.plotly_chart(
                dod_life_distribution_figure(
                    life_res.dod_bins_df,
                    miner_life_damage=lm["miner_life_damage"],
                    dod_exponent=dod_k,
                    source_label=f"数据来源：第 {int(life_yr)} 运行年逐时 SOC 的 ASTM 雨流计数｜N_ref={life_res.ref_cycle_life:.0f} 次为电池参数，寿命倍率公式为模型假设",
                ),
                width="stretch",
                theme=None,
            )
            c_l, c_r = st.columns([1, 1.2])
            with c_l:
                st.markdown("**DOD 分箱统计与寿命损伤分布**")
                st.dataframe(life_res.dod_bins_df, hide_index=True, width="stretch")
                st.dataframe(life_summary_df(life_res), hide_index=True, width="stretch")
            with c_r:
                st.markdown("**雨流循环明细（前 300 条，完整明细可经 CSV/Excel 导出）**")
                st.dataframe(life_res.cycles_df.head(300), hide_index=True, width="stretch")

        else:  # 🏛️ 官方政策比例库
            st.markdown("##### 1. 四省现行分时电价政策浮动比例与年时段小时对比")
            st.caption("比例系数 k 与时段划分来自政府公开政策文件（官方原文链接见下方）；绝对电价按 P = B × k + C 计算，其中 B、C 为可自定义的演示基准参数，非官方当月代理购电价。")
            p_c1, p_c2, _ = st.columns([1, 1, 2])
            p_c1.number_input("演示参与浮动基数 B（元/kWh）", min_value=0.0, max_value=5.0, step=0.05, format="%.3f", key="pol_lib_b")
            p_c2.number_input("演示固定分量 C（元/kWh）", min_value=0.0, max_value=2.0, step=0.01, format="%.3f", key="pol_lib_c")
            pb = float(st.session_state.get("pol_lib_b", 0.60))
            pc = float(st.session_state.get("pol_lib_c", 0.10))
            ov_compact_cols = [
                "省份/地区", "政策文号", "执行日期", "尖峰系数", "高峰系数", "平段系数",
                "低谷系数", "深谷系数", "尖峰年小时(h)", "深谷年小时(h)", "政策时间网格(分钟)",
            ]
            ov_view = policy_overview_comparison_df(pb, pc).loc[:, ov_compact_cols].copy()
            # Streamlit 1.69 会把数值 NaN 渲染成英文 None 占位字，UI 表格显式映射为行业通用的“—”
            ov_view["深谷系数"] = ov_view["深谷系数"].map(lambda v: "—" if pd.isna(v) else f"{float(v):g}")
            st.dataframe(ov_view, hide_index=True, width="stretch")
            st.caption("注：“—”表示该政策无常规深谷浮动系数；尖峰/深谷年小时按 2025 平年常规静态时段表统计（未展开节假日临时深谷），所有比例系数均来自上方政策文件。")

            st.markdown("##### 2. 单个政策详情与一键载入")
            d1, d2 = st.columns([2, 1])
            d1.selectbox(
                "查看政策详情",
                options=[k for k in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2024_574") if k in OFFICIAL_POLICIES],
                format_func=lambda k: f"{OFFICIAL_POLICIES[k].province} — {OFFICIAL_POLICIES[k].document_number}",
                key="pol_lib_key",
            )
            d2.button("将此政策载入当前测算", key="btn_load_lib_policy", on_click=_cb_load_lib_policy, type="primary", width="stretch")

            sel_key = str(st.session_state.get("pol_lib_key", "sd_2026_68"))
            pol = get_official_policy(sel_key)
            st.success(f"{pol.province} ｜ 文号：{pol.document_number} ｜ 政策名称：{pol.title} ｜ 执行日期：{pol.effective_date} ｜ 效力状态：{pol.validity_status}")
            st.write(f"**浮动基数官方口径**：{pol.base_float_note}")
            st.write(f"**静态展开简化说明**：{pol.simplifications_note}")
            st.write(f"**适用范围说明**：{pol.scope_note}")
            urls_md = " ｜ ".join(f"[官方原文/说明链接 {i + 1}]({u})" for i, u in enumerate(pol.source_urls))
            st.markdown(f"**官方来源**：{urls_md}")
            t_l, t_r = st.columns([1, 1.15])
            with t_l:
                st.markdown("**浮动系数与代表电价**")
                _ratio_tbl = policy_ratios_table(sel_key, pb, pc)
                _ratio_cols = ["时段类型", "官方浮动系数 k", "相对基数关系", "计算电价(元/kWh)"]
                st.dataframe(_ratio_tbl.loc[:, _ratio_cols], hide_index=True, width="stretch")
            with t_r:
                st.markdown("**当前配置电价规则表（若已载入该政策可直接核对）**")
                st.dataframe(
                    pd.DataFrame(
                        [{"时段类型": r.period_type, "开始": r.start, "结束": r.end, "电价(元/kWh)": r.price, "适用月份": r.months} for r in cfg.tariff_rules]
                    ),
                    hide_index=True,
                    width="stretch",
                )



def _render_export_tab(tabs: list[Any], result: ProjectResult | None, config: SimulationConfig | None) -> None:
    with tabs[6]:
        st.subheader("报告下载、复算包与在线复现核验")
        st.caption("所有导出文件均包含电价与负荷来源说明、完整 SHA-256 配置指纹与模型口径免责声明；JSON 配置可完整还原全部参数。")

        if result is not None and config is not None and not st.session_state.get("_current_is_stale", False):
            r_cfg = result.config
            cfg_json = r_cfg.to_json()
            tables: dict[str, pd.DataFrame] = {}
            if st.session_state.get("sens_config_json") == cfg_json and st.session_state.get("sens_results"):
                tables = st.session_state["sens_results"]

            extra_tables: dict[str, pd.DataFrame] = {}
            if st.session_state.get("sizing_config_json") == cfg_json and isinstance(st.session_state.get("sizing_df"), pd.DataFrame):
                extra_tables["容量配比寻优"] = st.session_state["sizing_df"]
            if st.session_state.get("strategy_compare_json") == cfg_json:
                extra_tables["LP与规则对比"] = _cached_strategy_compare(cfg_json).drop(columns=["strategy"])

            # v0.3.0：自动把投融资、月度账单（启用负荷时）、雨流寿命等指标与明细并入 Excel 多 Sheet
            exp_fp = _financing_params_from_state(st.session_state)
            exp_fin_json = json.dumps(asdict(exp_fp), sort_keys=True, ensure_ascii=False)
            exp_fin_rep = _cached_financing(cfg_json, exp_fin_json)
            exp_bp = _billing_params_from_state(st.session_state, r_cfg)
            exp_bp_json = json.dumps(asdict(exp_bp), sort_keys=True, ensure_ascii=False)
            exp_bill_res = _cached_bill(cfg_json, exp_bp_json) if r_cfg.load.enabled else None
            exp_years = [op.year for op in result.operations]
            raw_life_yr = int(st.session_state.get("v3_life_year", exp_years[0] if exp_years else 1))
            exp_life_yr = raw_life_yr if raw_life_yr in exp_years else (exp_years[0] if exp_years else 1)
            exp_dod_k = float(st.session_state.get("v3_dod_exponent", 1.0))
            exp_life_res = _cached_life(cfg_json, exp_life_yr, exp_dod_k) if exp_years else None
            exp_policy_key = next(
                (pk for pk, po in OFFICIAL_POLICIES.items() if po.document_number in (r_cfg.tariff_source_note or "")),
                None,
            )
            extra_tables.update(
                build_extended_tables(
                    result,
                    financing_report=exp_fin_rep,
                    bill_result=exp_bill_res,
                    life_analysis=exp_life_res,
                )
            )

            # v0.4.0：默认附带 VAT 留抵/宽限期与 EMC 对比（轻量现金流计算）；第 9 页已运行过的重计算对象只从缓存并入，绝不重跑 LP
            v040_defaults = build_v040_extended_tables(result, financing_params=exp_fp, include_default_vat_emc=True)
            extra_tables.update(v040_defaults)
            v040_session_tables = collect_v040_export_tables(cfg_json)
            extra_tables.update(v040_session_tables)
            v050_session_tables = collect_v050_export_tables(cfg_json)
            extra_tables.update(v050_session_tables)
            extra_tables.update(collect_v060_export_tables(cfg_json))
            html_keep_keys = (
                "VAT与宽限期情景对比", "EMC合同模式对比", "二维容量功率寻优", "风险分位数统计", "极端压力测试情景", "节假日覆盖审计表",
                "现货三策略对比", "多市场收益分项对账", "DSCR同本金公平对比", "电芯增容方案对比", "Copula风险指标对比",
            )
            html_extra_tables = {k: v for k, v in extra_tables.items() if k in html_keep_keys}

            sens_tuple = tuple(sorted(tables.items())) if tables else None
            extra_tuple = tuple(sorted(extra_tables.items())) if extra_tables else None
            with st.spinner("正在准备导出文件..."):
                excel_bytes = _cached_excel(cfg_json, sens_tuple, extra_tuple)

            d1, d2, d3 = st.columns(3)
            d1.download_button(
                "下载 Excel 完整测算报告（.xlsx）",
                data=excel_bytes,
                file_name=f"{r_cfg.project_name}_测算报告.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                width="stretch",
            )
            md_bytes = build_markdown_report(result, tables or None).encode("utf-8")
            d2.download_button(
                "下载 Markdown 分析报告（.md）",
                data=md_bytes,
                file_name=f"{r_cfg.project_name}_报告.md",
                mime="text/markdown",
                width="stretch",
            )
            d3.download_button(
                "下载完整参数配置（config.json）",
                data=config_to_json_bytes(r_cfg),
                file_name="config.json",
                mime="application/json",
                width="stretch",
            )

            d4, d5, d6 = st.columns(3)
            years = [op.year for op in result.operations]
            if years:
                export_year = d4.selectbox("逐时明细年份", options=years, key="export_hourly_year")
                d4.download_button(
                    f"下载第 {export_year} 年逐时明细 CSV",
                    data=_cached_hourly_csv(cfg_json, int(export_year)),
                    file_name=f"hourly_year_{export_year}.csv",
                    mime="text/csv",
                    width="stretch",
                )
            else:
                d4.info("项目未进入运行年，无逐时明细。")
            d5.download_button(
                "下载逐年经济测算 CSV",
                data=export_yearly_csv(result),
                file_name="yearly_cashflow.csv",
                mime="text/csv",
                width="stretch",
            )
            d6.download_button(
                "下载指标存档 metrics.json",
                data=(json.dumps(result.metrics, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                file_name="metrics.json",
                mime="application/json",
                width="stretch",
                help="配合 config.json 可在命令行运行 bess-arbitrage verify --config config.json --metrics metrics.json 核验。",
            )
            if r_cfg.load.enabled and years:
                st.download_button(
                    "下载首年月度最大需量对账 CSV",
                    data=export_monthly_demand_csv(result, year=1),
                    file_name="monthly_demand_year_1.csv",
                    mime="text/csv",
                )

            st.markdown("##### 🌐 离线交互报告（单文件 HTML，支持浏览器打印为 PDF）")
            h_col, note_col = st.columns([1, 2])
            h_col.download_button(
                "下载离线交互分析报告（HTML）",
                data=partial(_cached_html_bytes, cfg_json, exp_fin_json, exp_bp_json, exp_life_yr, exp_dod_k, bool(r_cfg.load.enabled), exp_policy_key, html_extra_tables),
                file_name=report_download_filename(r_cfg.project_name),
                mime="text/html",
                type="primary",
                width="stretch",
                help="点击下载时才在后台生成完整 HTML（内嵌 Plotly 交互图、月度账单、投融资、雨流寿命全部内容），不依赖任何外部 CDN。",
            )
            note_col.info(
                "PDF 导出方法：下载 HTML 后用 Chrome / Edge 双击打开 → 按 Ctrl+P（Mac 为 ⌘P）→ 目标打印机选「另存为 PDF」→ 布局选「横向」。"
                "报告内置 A4 横向打印分页与卡片/表格防断行样式，无需在服务器部署浏览器内核。"
            )

            st.markdown("##### 📦 一键可复现结果包（复现性承诺的工程化落地）")
            st.caption(
                "下载 ZIP 解压后包含 `config.json`、`metrics.json`、`manifest.json`（含配置 SHA-256 指纹）、`report.md`、`report.xlsx`、"
                "`yearly_cashflow.csv` 与复算说明。在仓库环境运行 `bess-arbitrage verify --input-dir <解压目录>`，退出码 0 即证明结果可精确复现、未被篡改。"
            )
            z1, z2 = st.columns([1, 2])
            z1.download_button(
                "下载完整复算包 ZIP",
                data=_cached_repro_zip(cfg_json, result.spread_multiplier),
                file_name="bess_reproducibility_bundle.zip",
                mime="application/zip",
                type="primary",
                width="stretch",
            )
            manifest_json = json.dumps(
                {
                    "schema_version": 1,
                    "tool_name": "bess-arbitrage",
                    "config_sha256": result.config_hash,
                    "spread_multiplier": result.spread_multiplier,
                    "strategy": r_cfg.dispatch.strategy,
                    "interval_minutes": r_cfg.dispatch.interval_minutes,
                    "calendar_year": r_cfg.dispatch.calendar_year,
                },
                ensure_ascii=False,
                indent=2,
            )
            z2.code(manifest_json, language="json")
            if tables or extra_tables:
                v4_hint = "（含 v0.4.0 增值税留抵/宽限期与 EMC 合同对比"
                if v040_session_tables or v050_session_tables:
                    v4_hint += "，及第 9 页"
                    if v050_session_tables:
                        v4_hint += "、第 10 页"
                    v4_hint += "已运行的进阶实验缓存结果）。"
                else:
                    v4_hint += "）。"
                st.success(f"Excel 报告已附带当前参数下的 {len(tables)} 组敏感性表与 {len(extra_tables)} 组扩展对比表{v4_hint}")
        else:
            st.warning("当前参数存在校验错误或尚无有效测算结果，请先修正参数后再下载完整报告。")

        st.divider()
        st.markdown("#### 🔍 在线复现核验（上传 metrics.json 与当前配置逐项比对）")
        st.caption(
            "上传你本地或同事发给你的 `metrics.json`（配合当前页面已导入的 `config.json` 参数），页面会重新完整仿真并比对全部数值指标，"
            "任何细微篡改或参数差异都会标红列出。"
        )
        if result is not None and not st.session_state.get("_current_is_stale", False):
            vf_col, vb_col = st.columns([3, 1])
            uploaded_metrics = vf_col.file_uploader("上传 metrics.json", type=["json"], key="verify_metrics_uploader", label_visibility="collapsed")
            run_v = vb_col.button("开始核验", key="run_verify_btn", width="stretch")
            if run_v:
                if uploaded_metrics is None:
                    st.warning("请先选择要核验的 metrics.json 文件。")
                else:
                    from .cli import verify_reproducibility

                    try:
                        saved_metrics = json.loads(uploaded_metrics.getvalue().decode("utf-8"))
                        if not isinstance(saved_metrics, dict):
                            raise ValueError("metrics.json 根节点必须是 JSON 对象。")
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                        st.error(f"metrics.json 文件解析失败：{exc}")
                    else:
                        ok, vdf, extra_issues = verify_reproducibility(
                            result.config,
                            saved_metrics,
                            spread_multiplier=result.spread_multiplier,
                            expected_config_hash=None,
                        )
                        if ok:
                            st.success(f"✅ 在线复现核验通过：共核对 {len(vdf)} 项数值指标，全部与当前参数重算结果一致（容差内）。")
                        else:
                            st.error("❌ 在线复现核验未通过：存档指标与当前配置重算结果不一致，详见下方差异项（请检查是否换了电价、容量或财务参数）。")
                        st.dataframe(vdf, hide_index=True, width="stretch")
                        for issue in extra_issues:
                            st.warning(f"附加核验提示：{issue}")
        else:
            st.info("当前参数未通过校验，修正后可使用在线核验。")

        st.divider()
        st.markdown("#### 🧮 手算复核示例（验证模型公式与数值精度）")
        st.caption("两个标准算例不依赖任何黑箱参数，你可以用计算器独立验算下列每一项，检验程序结果是否分毫不差。")
        hc_cfg = build_hand_check_config("lp")
        hc_exp = expected_hand_check_values(2025)
        hc_res = _cached_simulate(hc_cfg.to_json(), keep_hourly=False)
        hc_m = hc_res.metrics

        compare_df = pd.DataFrame(
            [
                ("每日电网侧充电量（kWh）", "30 kW × 1h = 30", hc_exp["grid_charge_per_day_kwh"], hc_res.yearly.iloc[0]["charge_grid_kwh"] / 365),
                ("每日电网侧放电量（kWh）", "30×0.9×0.9 = 24.3", hc_exp["grid_discharge_per_day_kwh"], hc_res.yearly.iloc[0]["discharge_grid_kwh"] / 365),
                ("每日毛套利收益（元）", "24.3×1.0 − 30×0.2 = 18.3", hc_exp["gross_per_day_yuan"], (hc_m["first_year_gross_arbitrage_yuan"] / 365)),
                ("首年毛套利收益（元）", "18.3 × 365 = 6679.5", hc_exp["annual_gross_yuan"], hc_m["first_year_gross_arbitrage_yuan"]),
                ("全投资 IRR（%）", "6679.5 / 5000 − 1 = 33.59%", hc_exp["irr"] * 100, hc_m["irr"] * 100),
                ("NPV@10%（元）", "−5000 + 6679.5 / 1.1", hc_exp["npv_10pct_yuan"], hc_m["npv_yuan"]),
            ],
            columns=["复核项目", "手算公式", "理论值", "模型输出值"],
        )
        st.dataframe(compare_df.round(6), hide_index=True, width="stretch")

        max_err = max(abs(row["理论值"] - row["模型输出值"]) for _, row in compare_df.iterrows())
        if max_err < 1e-6:
            st.success(f"✅ 模型输出与独立手算公式完全一致（最大绝对误差 {max_err:.2e}）。")
        else:
            st.warning(f"数值偏差提示：最大绝对误差 {max_err:.2e}。")

        with st.expander("查看手算复核示例 1 的 JSON 配置（可下载到本地复算）", expanded=False):
            st.code(hc_cfg.to_json(), language="json")
            st.download_button(
                "下载手算复核算例 JSON",
                data=config_to_json_bytes(hc_cfg),
                file_name="hand_check_case.json",
                mime="application/json",
            )

        _render_load_hand_check_block()

        st.markdown("#### 当前参数 JSON 快照")
        if config is not None:
            st.code(config.to_json(), language="json")


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def main() -> None:
    st.set_page_config(
        page_title="工商业储能峰谷套利测算工具",
        page_icon="🔋",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    _ensure_state()

    st.markdown(
        """
        <style>
        .block-container {padding-top: 1.6rem; padding-bottom: 3rem;}
        div[data-testid="stMetric"] {background: #FFFFFF;}
        </style>
        """,
        unsafe_allow_html=True,
    )

    _render_sidebar()

    st.title("🔋 工商业储能峰谷套利测算工具")
    st.caption("逐时充放电仿真 · LP 经济最优 / 规则双策略 · 负荷防逆流与需量协同 · 多维敏感性与可复现报告 · 二维寻优/EMC/VAT · 现货MPC/收益叠加/偿债塑形/增容/Copula · 百万向量推演/肥尾t共振/CVaR随机投标")

    tabs = st.tabs(
        [
            "📊 测算总览",
            "⚡ 充放电与关口曲线",
            "📈 敏感性分析",
            "💰 电价时段配置",
            "🏭 负荷与容量寻优",
            "🛠️ 高级参数与策略对比",
            "📦 导出与复算说明",
            "💳 账单·投融资·寿命",
            "🧭 进阶决策实验室",
            "🛰️ 前沿市场与风控",
            "⚡ v0.6 极速推演与CVaR",
        ]
    )
    # 先渲染所有输入类标签页（Python 执行顺序保证输入值当次生效，视觉标签页顺序仍保持上面定义）
    edited_rules_df = _render_tariff_tab(tabs)
    _render_advanced_inputs(tabs)

    # 先构建不含负荷编辑表差异的配置供负荷页预校验；随后合并负荷编辑表得到最终配置
    preliminary_state: Mapping[str, Any] = {**dict(st.session_state), "rules_df": edited_rules_df}
    try:
        pre_cfg = config_from_state(preliminary_state)
    except Exception:  # noqa: BLE001
        pre_cfg = None

    edited_typical_df = _render_load_inputs(tabs, pre_cfg)

    state_for_config: dict[str, Any] = {**dict(st.session_state), "rules_df": edited_rules_df}
    if edited_typical_df is not None:
        state_for_config["l_typical_df"] = edited_typical_df

    config: SimulationConfig | None = None
    result: ProjectResult | None = None
    error_message: str | None = None
    is_stale = False

    try:
        config = config_from_state(state_for_config)
        cfg_json = config.to_json()
        st.session_state["_current_config_json"] = cfg_json
        result = _cached_simulate(cfg_json, keep_hourly=True)
        st.session_state["last_valid_result"] = result
        st.session_state["last_valid_config_json"] = cfg_json
    except (ConfigValidationError, TariffValidationError, DispatchError, ValueError, KeyError) as exc:
        error_message = str(exc)
        st.session_state["_current_config_json"] = None
        last_result = st.session_state.get("last_valid_result")
        if isinstance(last_result, ProjectResult):
            result = last_result
            is_stale = True

    st.session_state["_current_is_stale"] = is_stale

    if error_message:
        st.error(f"当前输入参数未通过校验：{error_message}")
    if config is not None and not is_stale:
        t_note = config.tariff_source_note
        if config.tariff_is_official:
            st.info(f"电价来源（用户声明已核对官方公告）：{t_note} ｜ 测算收益以实际项目运行为准。")
        else:
            st.info(f"当前电价性质：演示数据（教学演示电价或自定义示例，非官方实时电价）｜ 来源说明：{t_note}")
        if config.load.enabled:
            st.info(f"负荷口径：{LOAD_SOURCE_LABELS.get(config.load.source_type, config.load.source_type)}（{config.load.source_note}）｜模式：{'允许余电上网' if config.load.allow_grid_export else '严格防逆流'}（负荷与电价默认均为演示数据，工程应用请替换为企业实测负荷与当地官方电价）")

    if result is not None:
        spread_note = (
            f"仿真策略：{STRATEGY_LABELS[result.config.dispatch.strategy]} ｜ 时间步长：{result.config.dispatch.interval_minutes} 分钟 ｜ "
            f"仿真日历年：{result.config.dispatch.calendar_year} 年（各运行年共用该代表日历展开时段电价）。"
        )
        _render_overview_tab(tabs, result, is_stale, spread_note)
        _render_curves_tab(tabs, result)
    else:
        for idx in (0, 1):
            with tabs[idx]:
                st.warning("暂无有效测算结果，请先在「电价时段配置」「负荷与容量寻优」或侧边栏修正参数错误。")
                st.code(error_message or "未知错误")

    _render_sizing_results_section(tabs, result, is_stale)
    _render_strategy_compare_section(tabs, config, is_stale)
    _render_sensitivity_tab(tabs, config if not is_stale else None)
    _render_v030_deep_analysis_tab(tabs, None if is_stale else result, is_stale)
    _render_export_tab(tabs, None if is_stale else result, config if not is_stale else None)
    render_v040_decision_lab_tab(tabs, None if is_stale else result, is_stale, _financing_params_from_state(st.session_state))
    render_v050_decision_lab_tab(tabs, None if is_stale else result, is_stale, _financing_params_from_state(st.session_state))
    render_v060_decision_lab_tab(tabs, None if is_stale else result, is_stale)


__all__ = ["main", "DEFAULT_PRESET_KEY"]
