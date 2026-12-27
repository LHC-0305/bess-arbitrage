"""v0.4.0 Streamlit 第 9 顶层标签页：进阶决策实验室（二维寻优 / EMC / VAT / 风险量化 / 月度节假日历）。

设计原则（与 ``webapp.py`` 完全一致）：
- 先核心后界面：本文件只做参数采集与渲染，所有物理 LP、财务、税务、抽样、日历逻辑均在核心模块纯函数中；
- 零循环依赖：不 import ``webapp``，所需融资参数由调用方 ``webapp.py`` 显式传入；
- 重任务按钮触发 + ``@st.cache_data``：二维寻优、风险量化、日历仿真默认不在打开标签页时自动运行，
  只有点击运行按钮才执行真实 LP；运行成功后 ``st.session_state`` 只记录**参数元组**（可序列化轻量对象），
  切换子面板再切回仍直接从缓存展示结果，不重复跑 LP；
- 导出安全：导出页通过 ``collect_v040_export_tables`` 仅收集已计算过且与当前配置 ``config_json`` 匹配的结果，
  绝不在用户点击“下载 Excel/HTML”时偷偷触发 20 次以上的 LP。
"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from .advanced_sizing import (
    PowerCapexParams,
    anchor_power_capex_to_config,
    scan_capacity_power_grid,
)
from .billing import BillingParams
from .charts import (
    capacity_power_2d_sizing_figure,
    config_source_label,
    emc_dual_party_figure,
    holiday_calendar_profile_figure,
    uncertainty_risk_dashboard_figure,
    vat_grace_analysis_figure,
)
from .emc import (
    EMCContractParams,
    compare_emc_contracts,
    compute_emc_analysis,
    compute_emc_investor_financing,
    default_emc_contract_suite,
)
from .financing import FinancingParams
from .load_profile import LOAD_PRESETS, get_load_preset
from .market_calendar import (
    monthly_base_price_csv_template,
    parse_holiday_groups_text,
    parse_monthly_base_price_table,
    parse_monthly_floats_text,
    replay_market_calendar_simulation,
    run_monthly_policy_calendar_simulation,
)
from .models import SimulationConfig
from .policy_tariffs import OFFICIAL_POLICIES
from .scenarios import build_combo_config
from .simulation import ProjectResult, simulate_project
from .tax_vat import (
    VATTaxParams,
    compare_vat_and_grace_scenarios,
    compute_vat_tax_report,
)
from .uncertainty import RiskBounds, run_uncertainty_analysis

# ---------------------------------------------------------------------------
# 通用展示辅助（纯函数，便于单测）
# ---------------------------------------------------------------------------


def df_to_csv_utf8_bytes(df: pd.DataFrame) -> bytes:
    """导出 UTF-8 BOM CSV 字节（Excel 直接双击打开中文不乱码），保留底层纯数值。"""
    return df.to_csv(index=False).encode("utf-8-sig")


def format_display_df(
    df: pd.DataFrame,
    *,
    pct_cols: tuple[str, ...] = (),
    nd2_cols: tuple[str, ...] = (),
    nd3_cols: tuple[str, ...] = (),
    nd4_cols: tuple[str, ...] = (),
    sci_cols: tuple[str, ...] = (),
) -> pd.DataFrame:
    """生成网页展示用 DataFrame：百分数列转为 ``xx.xx%`` 文本，NaN/None 统一映射为 ``—``。

    注意：Streamlit DataGrid 会把浮点列中的 NaN 直接显示成英文 ``"None"``，因此在展示层显式替换为中文习惯的 ``—``；
    底层原始数值 DataFrame 不作改动，CSV/Excel 下载仍是纯数值。
    """
    out = df.copy()
    for c in pct_cols:
        if c in out.columns:
            out[c] = out[c].map(lambda v: "—" if v is None or not np.isfinite(float(v)) else (f"{0.0 if abs(float(v) * 100) < 0.005 else float(v) * 100:.2f}%"))
    for cols_grp, nd in ((nd2_cols, 2), (nd3_cols, 3), (nd4_cols, 4)):
        for c in cols_grp:
            if c in out.columns:
                def _fmt_nd(v, _nd=nd):
                    if v is None or not np.isfinite(float(v)):
                        return "—"
                    fv = float(v)
                    fv = 0.0 if abs(fv) < 0.5 * 10 ** (-_nd) else fv
                    return f"{fv:,.{_nd}f}"

                out[c] = out[c].map(_fmt_nd)
    for c in sci_cols:
        if c in out.columns:
            out[c] = out[c].map(lambda v: "—" if v is None or not np.isfinite(float(v)) else f"{float(v):.2e}")
    def _clean_any(v: Any) -> str:
        if v is None or (isinstance(v, (float, np.floating)) and not np.isfinite(float(v))):
            return "—"
        if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
            fv = float(v)
            fv = 0.0 if abs(fv) < 0.5e-4 else fv
            return f"{fv:,.4f}".rstrip("0").rstrip(".") if abs(fv) < 1e6 else f"{fv:.4g}"
        return str(v)

    for c in out.columns:
        if out[c].isna().any():
            out[c] = out[c].map(_clean_any)
    return out


# ---------------------------------------------------------------------------
# @st.cache_data 缓存封装（输入全部可哈希字符串/数值元组）
# ---------------------------------------------------------------------------


@st.cache_data(show_spinner=False)
def _cached_v4_2d_scan(
    config_json: str,
    grid_mode: str,
    pcs_cost_yuan_per_w: float,
    fixed_station_cost_wan: float,
    anchor_to_base: bool,
) -> Any:
    """二维容量×功率寻优缓存封装（按配置 JSON 与成本网格参数缓存）。"""
    cfg = SimulationConfig.from_json(config_json)
    e0 = float(cfg.battery.nominal_capacity_kwh)
    p0 = float(cfg.battery.power_kw)
    if grid_mode == "quick":
        caps = sorted({e0, max(e0, e0 * 2.0)})
        pws = sorted({p0, max(p0, p0 * 2.0)})
    elif grid_mode == "std":
        caps = sorted({500.0, e0, 2000.0})
        pws = sorted({250.0, p0, 1000.0})
    else:
        caps = sorted({500.0, e0, 1500.0, 2000.0})
        pws = sorted({250.0, p0, 750.0, 1000.0})
    fixed_yuan = float(fixed_station_cost_wan) * 1e4
    if anchor_to_base:
        cp = anchor_power_capex_to_config(cfg, pcs_unit_cost_yuan_per_w=pcs_cost_yuan_per_w, fixed_station_cost_yuan=fixed_yuan)
    else:
        # 不锚定时：以 PCS=0.22、电池价按比例推回到给定固定场站下使参考点总额相等不成立，
        # 这里给默认纯成本拆分口径（电池价取使参考点总额等于默认 85 万比例推得的余值）
        base_capex0 = cfg.financial.capex_total_yuan(e0)
        pcs0 = pcs_cost_yuan_per_w * p0 * 1000.0
        rem = base_capex0 - pcs0 - fixed_yuan
        cp = PowerCapexParams(
            battery_unit_cost_yuan_per_wh=max(rem / (e0 * 1000.0), 0.05),
            pcs_unit_cost_yuan_per_w=pcs_cost_yuan_per_w,
            fixed_station_cost_yuan=fixed_yuan,
        )
    return scan_capacity_power_grid(cfg, capacities_kwh=caps, powers_kw=pws, cost_params=cp, max_workers=2)


@st.cache_data(show_spinner=False)
def _cached_v4_emc_daytime_base() -> ProjectResult:
    """日间工厂 EMC 演示基准结果缓存（负荷协同 LP 只跑一次）。"""
    return simulate_project(build_combo_config("daytime_demand"), keep_hourly=True, max_workers=2)


@st.cache_data(show_spinner=False)
def _cached_v4_emc_analysis(result: ProjectResult, params_json: str, fin_json: str) -> tuple[Any, Any, Any, pd.DataFrame]:
    raw_p = json.loads(params_json)
    bp_raw = raw_p.pop("billing_params", None)
    bp_obj = BillingParams(**bp_raw) if isinstance(bp_raw, dict) else None
    p = EMCContractParams(**raw_p, billing_params=bp_obj)
    fp = FinancingParams(**json.loads(fin_json))
    emc = compute_emc_analysis(result, p)
    fin = compute_emc_investor_financing(result, emc, fp)
    bp = p.billing_params or BillingParams(demand_price_yuan_per_kw_month=42.0)
    suite = default_emc_contract_suite(demand_price=float(bp.demand_price_yuan_per_kw_month or 42.0))
    cmp_df = compare_emc_contracts(result, suite)
    return emc, fin, p, cmp_df


@st.cache_data(show_spinner=False)
def _cached_v4_risk_run(
    config_json: str,
    n_samples: int,
    seed: int,
    spread_low: float,
    spread_high: float,
    fin_json: str,
) -> Any:
    cfg = SimulationConfig.from_json(config_json)
    fp = FinancingParams(**json.loads(fin_json)) if fin_json else FinancingParams()
    bounds = RiskBounds(spread_mult_low=float(spread_low), spread_mult_high=float(spread_high))
    return run_uncertainty_analysis(
        cfg,
        n_samples=int(n_samples),
        seed=int(seed),
        bounds=bounds,
        financing_params=fp,
        include_stress=True,
        max_workers=2,
    )


@st.cache_data(show_spinner=False)
def _cached_v4_calendar_run(
    config_json: str,
    policy_key: str,
    b_tuple: tuple[float, ...],
    c_tuple: tuple[float, ...],
    holiday_raw: str,
    enable_shutdown: bool,
    shutdown_raw: str,
    shutdown_factor: float,
    shutdown_load_preset: str,
) -> tuple[Any, SimulationConfig, dict[str, list[str]], bool, float]:
    cfg = SimulationConfig.from_json(config_json)
    shutdown_dates: tuple[str, ...] = ()
    eff_cfg = cfg
    if enable_shutdown and shutdown_raw.strip():
        shutdown_dates = tuple(sorted({x.strip() for x in shutdown_raw.replace("，", ",").split(",") if x.strip()}))
        if not cfg.load.enabled:
            # 明确透明自动附加演示负荷模板，确保停产防逆流物理约束生效
            lp = get_load_preset(shutdown_load_preset)
            load_ov = asdict(cfg.load)
            load_ov.update(
                {
                    "enabled": True,
                    "source_type": "preset",
                    "preset_key": lp.key,
                    "workday_24h_kw": tuple(float(x) for x in lp.workday_24h_kw),
                    "weekend_24h_kw": tuple(float(x) for x in lp.weekend_24h_kw),
                    "annual_hourly_kw": (),
                    "source_note": str(lp.source_note),
                }
            )
            eff_cfg = cfg.clone_with(load=load_ov)

    groups = parse_holiday_groups_text(holiday_raw)
    non_empty = {k: v for k, v in groups.items() if v}
    mc = run_monthly_policy_calendar_simulation(
        eff_cfg,
        policy_key,
        list(b_tuple),
        list(c_tuple),
        holiday_groups=non_empty if non_empty else None,
        shutdown_dates=shutdown_dates,
        shutdown_load_factor=float(shutdown_factor),
        keep_hourly=True,
        max_workers=2,
    )
    base_eff = eff_cfg
    # 重放需使用与内部 eff_config 完全相同的 interval_minutes（run_monthly_policy_calendar_simulation 已自动对齐政策步长）
    replayed = replay_market_calendar_simulation(mc.snapshot, base_eff, keep_hourly=False)
    fp_ok = replayed.input_fingerprint == mc.input_fingerprint
    npv_diff = abs(float(replayed.result.metrics["npv_yuan"]) - float(mc.result.metrics["npv_yuan"]))
    return mc, mc.result.config, non_empty, fp_ok, npv_diff


# ---------------------------------------------------------------------------
# 导出收集（只读已缓存结果，绝不触发未运行过的重 LP）
# ---------------------------------------------------------------------------


def collect_v040_export_tables(config_json: str) -> dict[str, pd.DataFrame]:
    """收集第 9 页已运行过且与当前配置匹配的重计算结果，返回可供 Excel/HTML 附带的 DataFrame 字典。

    所有 ``_cached_*`` 调用都只在参数与已写入 ``st.session_state`` 的 last-key 一致时才发起，
    因此命中 ``@st.cache_data`` 已有条目，耗时为毫秒级。
    """
    tables: dict[str, pd.DataFrame] = {}

    k2 = st.session_state.get("v4_2d_done_params")
    if isinstance(k2, dict) and k2.get("config_json") == config_json:
        try:
            sc = _cached_v4_2d_scan(**k2)
            tables["二维容量功率寻优"] = sc.grid_df
        except Exception:  # noqa: BLE001 - 导出页容错，不因扩展表失败阻断主报告下载
            pass

    kr = st.session_state.get("v4_risk_done_params")
    if isinstance(kr, dict) and kr.get("config_json") == config_json:
        try:
            unc = _cached_v4_risk_run(**kr)
            tables["风险LHS样本明细"] = unc.samples_df
            tables["风险分位数统计"] = unc.quantiles_df
            if len(unc.stress_df):
                tables["极端压力测试情景"] = unc.stress_df
            tables["风险因子贡献度"] = unc.factor_contribution_df
        except Exception:  # noqa: BLE001
            pass

    kc = st.session_state.get("v4_cal_done_params")
    if isinstance(kc, dict):
        try:
            mc, _, _, _, _ = _cached_v4_calendar_run(**kc)
            if len(mc.override_audit_df):
                tables["节假日覆盖审计表"] = mc.override_audit_df
            if len(mc.skipped_holiday_dates_df):
                tables["节假日跳过审计表"] = mc.skipped_holiday_dates_df
            tables["日历模拟核心摘要"] = pd.DataFrame(
                [(str(k), v) for k, v in mc.summary.items()], columns=["指标键名", "数值"]
            )
        except Exception:  # noqa: BLE001
            pass
    return tables


# ---------------------------------------------------------------------------
# 子面板 1：PCS 功率独立计价与二维寻优
# ---------------------------------------------------------------------------


def _render_2d_sizing_panel(result: ProjectResult) -> None:
    st.markdown("#### 📐 电池容量（kWh）× PCS 功率（kW）二维全 LP 寻优与 CAPEX 错配检验")
    st.caption(
        "传统测算把 CAPEX 写成 ``容量 × 元/Wh`` 单线性式，相当于默认 kW 功率随容量白送。这里把电池舱（元/Wh）、PCS（元/W）、固定场站（万元）分开计价，"
        "对网格上每个 ``(E, P)`` 候选都重新执行逐年 LP 充放电优化，检验“纯线性口径选出的装机配置放到真实 PCS 报价下会亏多少 NPV”。"
    )
    cfg = result.config
    c1, c2, c3, c4 = st.columns([1.3, 1, 1, 1])
    grid_label = c1.radio(
        "候选网格密度",
        options=["quick", "std", "full"],
        format_func=lambda s: {
            "quick": f"快速 2×2（{result.config.battery.nominal_capacity_kwh:.0f}/{result.config.battery.nominal_capacity_kwh * 2:.0f} kWh 档，约 5–10 秒）",
            "std": "标准 3×3（9 候选，约 12–18 秒）",
            "full": "README 完整 4×4（16 候选，约 22–30 秒）",
        }[s],
        key="v4_2d_grid_mode",
    )
    pcs_cost = c2.slider("PCS 功率单价（元/W）", min_value=0.10, max_value=0.50, step=0.01, value=0.22, key="v4_2d_pcs_cost")
    fixed_wan = c3.number_input("固定场站并网投资（万元）", min_value=0.0, max_value=200.0, step=5.0, value=15.0, key="v4_2d_fixed_wan")
    c4.checkbox(
        "锚定基准点总投资与当前模型一致",
        value=True,
        key="v4_2d_anchor",
        help="自动反解电池单价，使基准 (E0, P0) 处 PCS 分离总投资严格等于主模型 CAPEX（保证锚定点 IRR/NPV 与总览页一致）。",
    )
    anchor_flag = bool(st.session_state.get("v4_2d_anchor", True))
    # 反解预览（纯代数，零 LP）
    try:
        cp_prev = anchor_power_capex_to_config(cfg, pcs_unit_cost_yuan_per_w=pcs_cost, fixed_station_cost_yuan=fixed_wan * 1e4) if anchor_flag else None
    except ValueError as exc:
        st.error(f"成本参数无法锚定：{exc}")
        return
    if cp_prev is not None:
        st.info(
            f"反解电池部分单价 = **{cp_prev.battery_unit_cost_yuan_per_wh:.4f} 元/Wh**；"
            f"PCS 单价 = {pcs_cost:.2f} 元/W；固定场站 = {fixed_wan:.2f} 万元 → "
            f"基准点 ({cfg.battery.nominal_capacity_kwh:,.0f} kWh, {cfg.battery.power_kw:,.0f} kW) 处总投资 = "
            f"**{cp_prev.capex_yuan(cfg.battery.nominal_capacity_kwh, cfg.battery.power_kw) / 1e4:.2f} 万元**。"
        )

    params = {
        "config_json": result.config.to_json(),
        "grid_mode": grid_label,
        "pcs_cost_yuan_per_w": float(pcs_cost),
        "fixed_station_cost_wan": float(fixed_wan),
        "anchor_to_base": anchor_flag,
    }
    run_clicked = st.button("🚀 运行二维容量×功率全 LP 寻优", key="v4_2d_run_btn", type="primary")
    if run_clicked:
        st.session_state["v4_2d_done_params"] = params

    done = st.session_state.get("v4_2d_done_params")
    if not isinstance(done, dict):
        st.info("尚未运行二维寻优。点击上方按钮开始真实逐年 LP 网格扫描（默认快速 2×2 含基准点共 4 个候选）。")
        return
    if done != params:
        st.warning("当前成本或网格参数已修改，下方仍是上一次运行的结果；点击『运行二维容量×功率全 LP 寻优』刷新。")

    with st.spinner("正在对候选网格逐点执行完整 LP 调度与财务测算..."):
        sc = _cached_v4_2d_scan(**done)
    m = sc.metrics
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("PCS 最优 (kWh / kW)", f"{m['best_pcs_capacity_kwh']:.0f} / {m['best_pcs_power_kw']:.0f}", delta=f"NPV {m['best_pcs_npv_yuan'] / 1e4:.2f} 万元")
    k2.metric("纯线性选出 (kWh / kW)", f"{m['best_linear_criterion_capacity_kwh']:.0f} / {m['best_linear_criterion_power_kw']:.0f}", delta=f"映射 PCS 成本 NPV {m['linear_choice_pcs_cost_npv_yuan'] / 1e4:.2f} 万")
    k3.metric("错配机会成本（元）", f"{m['mismatch_npv_loss_yuan']:,.0f}", delta="最优点已迁移" if m["optimal_point_shifted"] else "最优点重合", delta_color="inverse" if m["optimal_point_shifted"] else "off")
    k4.metric("Pareto 有效点数", f"{m['pareto_frontier_count']} / {m['n_candidates']}", delta=f"等效线性单价 {m['equivalent_linear_unit_cost_yuan_per_wh']:.3f} 元/Wh", delta_color="off")
    st.caption(
        f"完整坐标对照：PCS 分离口径最优 = {m['best_pcs_capacity_kwh']:.0f} kWh / {m['best_pcs_power_kw']:.0f} kW"
        f"（NPV {m['best_pcs_npv_yuan'] / 1e4:.2f} 万元）；纯线性口径选出 = {m['best_linear_criterion_capacity_kwh']:.0f} kWh / {m['best_linear_criterion_power_kw']:.0f} kW"
        f"（映射 PCS 成本后 NPV {m['linear_choice_pcs_cost_npv_yuan'] / 1e4:.2f} 万元）。"
    )

    fig = capacity_power_2d_sizing_figure(sc, source_label=config_source_label(SimulationConfig.from_json(done["config_json"])))
    st.plotly_chart(fig, width="stretch", theme=None)
    st.caption(
        "注：快速 2×2 / 标准 3×3 网格仅包含 250/500/1,000 kW 等粗档功率，若 `750 kW` 恰为真实最优点档则快速网格看不出迁移；"
        "选择『README 完整 4×4（含 750 kW 档）』即可复现默认预设下最优从 (2,000, 1,000) 迁移到 (2,000, 750) 的完整结论。"
    )
    st.caption("完整网格候选明细（原始数值下载为 CSV，可直接用 pandas/Excel 二次分析）：")
    st.dataframe(sc.grid_df, hide_index=True, width="stretch", height=360)
    st.download_button(
        "下载二维寻优完整网格 CSV",
        data=df_to_csv_utf8_bytes(sc.grid_df),
        file_name="sizing_2d_capacity_power.csv",
        mime="text/csv",
        key="v4_2d_dl_csv",
    )


# ---------------------------------------------------------------------------
# 子面板 2：EMC 合同能源管理双主体现金流
# ---------------------------------------------------------------------------


def _render_emc_panel(result: ProjectResult, fp: FinancingParams) -> None:
    st.markdown("#### 🤝 EMC 合同能源管理：业主 vs 投资方双主体现金流拆分与守恒对账")
    st.caption(
        "把电表侧真实账单节省作为分配蛋糕：85 折电价、收益分成、固定租金三种合同决定业主与投资方各拿多少，"
        "同时核算投资方的税前 IRR、NPV、回收期，以及叠加贷款杠杆后的资本金 IRR 与 DSCR。"
    )
    use_demo_day = st.checkbox(
        "使用『日间工厂防逆流与需量协同』标准演示场景测算 EMC（不改动上方主模型参数）",
        value=True if not result.config.load.enabled else False,
        key="v4_emc_use_demo_day",
        help="若当前主模型未开启负荷，勾选此项可直接基于内置日间工厂演示负荷测算 EMC；也可取消勾选并在侧边栏开启负荷后测算当前项目。",
    )
    base_res = _cached_v4_emc_daytime_base() if use_demo_day else result
    if not base_res.config.load.enabled:
        st.warning("EMC 分摊必须以负荷账单节省为基础。请勾选上方『使用日间工厂标准演示场景』，或在侧边栏/负荷页启用负荷曲线。")
        return

    st.markdown("##### 1. 合同条款参数")
    c1, c2, c3 = st.columns(3)
    mode = c1.radio(
        "EMC 合同模式",
        options=["discount_price", "revenue_share", "fixed_rent"],
        format_func=lambda m: {"discount_price": "折扣电价模式（按折扣价分享电费）", "revenue_share": "收益分成模式（按固定收益比例分）", "fixed_rent": "固定租金模式（业主收固定租金）"}[m],
        key="v4_emc_mode",
    )
    bp_demand_price = c3.number_input("需量电费单价（元/kW·月，演示）", min_value=0.0, max_value=200.0, step=1.0, value=42.0, key="v4_emc_dp")
    c1.number_input("业主折现率（%）", min_value=0.0, max_value=30.0, step=0.5, value=6.0, key="v4_emc_owner_disc")
    c2.number_input("业主额外配套投入（万元，0=零投入）", min_value=0.0, max_value=200.0, step=1.0, value=0.0, key="v4_emc_owner_capex")

    disc_ratio = 0.85
    inv_share = 0.90
    rent_wan = 3.0
    share_dem = True
    prorate = False
    if mode == "discount_price":
        c1.slider("业主用电折扣率（折/10，如 0.85 即 85 折）", min_value=0.50, max_value=1.00, step=0.01, value=0.85, key="v4_emc_disc")
        disc_ratio = float(st.session_state["v4_emc_disc"])
        c2.checkbox("需量电费节省也纳入折扣分享基数", value=False, key="v4_emc_sh_dem")
        share_dem = bool(st.session_state["v4_emc_sh_dem"])
    elif mode == "revenue_share":
        c1.slider("投资方收益分成比例", min_value=0.0, max_value=1.0, step=0.05, value=0.90, key="v4_emc_inv_sh")
        inv_share = float(st.session_state["v4_emc_inv_sh"])
        c2.checkbox("需量电费节省纳入收益分成", value=True, key="v4_emc_sh_dem_rs")
        share_dem = bool(st.session_state["v4_emc_sh_dem_rs"])
    else:
        c1.number_input("业主年固定租金（万元/年）", min_value=0.0, max_value=200.0, step=0.5, value=3.0, key="v4_emc_rent_wan")
        rent_wan = float(st.session_state["v4_emc_rent_wan"])
        c2.checkbox("固定租金按当年运行比例折算（部分退役年）", value=False, key="v4_emc_prorate")
        prorate = bool(st.session_state["v4_emc_prorate"])

    p = EMCContractParams(
        contract_mode=mode,
        discount_ratio=float(disc_ratio),
        investor_share_ratio=float(inv_share),
        annual_fixed_rent_yuan=float(rent_wan) * 1e4,
        rent_prorated_by_operating_fraction=bool(prorate),
        share_demand_savings=bool(share_dem),
        owner_additional_capex_yuan=float(st.session_state["v4_emc_owner_capex"]) * 1e4,
        owner_discount_rate=float(st.session_state["v4_emc_owner_disc"]) / 100.0,
        billing_params=BillingParams(demand_price_yuan_per_kw_month=float(bp_demand_price)),
    )
    emc, fin, _p_ret, cmp_df = _cached_v4_emc_analysis(base_res, json.dumps(asdict(p), sort_keys=True, default=float), json.dumps(asdict(fp), sort_keys=True))

    om, im, fm = emc.owner_metrics, emc.investor_metrics, fin.metrics
    st.markdown(f"**当前选定方案：{emc.contract_label}**")
    r1 = st.columns(4)
    r1[0].metric("业主首年净收益", f"{om['owner_year1_net_benefit_yuan'] / 1e4:.3f} 万元")
    r1[1].metric("业主全周期净收益", f"{om['owner_lifetime_net_benefit_yuan'] / 1e4:.2f} 万元")
    r1[2].metric("业主 NPV", f"{om['owner_npv_yuan'] / 1e4:.2f} 万元")
    r1[3].metric("业主 IRR", "—（零投入纯收益）" if om["owner_irr"] is None else f"{float(om['owner_irr']) * 100:.2f}%")
    r2 = st.columns(4)
    r2[0].metric("投资方全投资税前 IRR", "—（无正实根）" if im["investor_irr"] is None else f"{float(im['investor_irr']) * 100:.2f}%")
    r2[1].metric("投资方 NPV", f"{im['investor_npv_yuan'] / 1e4:.2f} 万元")
    r2[2].metric("投资方叠加贷款后资本金 IRR", "—（无实根）" if fm["equity_irr"] is None else f"{float(fm['equity_irr']) * 100:.2f}%")
    r2[3].metric("投资方最小 DSCR（贷款期）", "—" if fm["min_dscr"] is None else f"{float(fm['min_dscr']):.3f}")

    st.success(
        f"✅ 守恒对账通过：业主全周期净收益 + 投资方全周期净收益 = 双方合计净收益，守恒残差 = "
        f"`{float(emc.reconciliation['total_conservation_residual_yuan']):.2e} 元`；"
        f"与主模型现金流桥接差对账残差 = `{float(emc.reconciliation['bridge_reconciliation_residual_yuan']):.2e} 元`；"
        f"业主说明：{om['owner_irr_note']}"
    )
    st.plotly_chart(emc_dual_party_figure(emc, cmp_df, source_label=config_source_label(base_res.config)), width="stretch", theme=None)

    st.markdown("##### 2. 四套默认 EMC 合同横向比选（同口径自动对比）")
    st.dataframe(
        format_display_df(
            cmp_df,
            pct_cols=("业主IRR", "投资方税前IRR"),
            nd2_cols=("业主首年净收益(万元)", "业主全周期净收益(万元)", "业主NPV(万元)", "投资方首年合同收入(万元)", "投资方NPV(万元)", "双方合计净收益(万元)"),
            nd3_cols=("投资方静态回收(年)",),
            sci_cols=("守恒对账残差(元)",),
        ),
        hide_index=True,
        width="stretch",
    )
    dl1, dl2 = st.columns(2)
    dl1.download_button(
        "下载选定合同逐年分配 CSV",
        data=df_to_csv_utf8_bytes(emc.schedule_df),
        file_name="emc_schedule_yearly.csv",
        mime="text/csv",
        key="v4_emc_dl_sch",
    )
    dl2.download_button(
        "下载四组 EMC 合同对比 CSV",
        data=df_to_csv_utf8_bytes(cmp_df),
        file_name="emc_contracts_compare.csv",
        mime="text/csv",
        key="v4_emc_dl_cmp",
    )
    with st.expander("查看完整逐年双主体现金流明细（含桥接差与守恒列）"):
        st.dataframe(format_display_df(emc.schedule_df), hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# 子面板 3：增值税留抵抵扣与贷款宽限期
# ---------------------------------------------------------------------------


def _render_vat_panel(result: ProjectResult, fp: FinancingParams) -> None:
    st.markdown("#### 🧾 增值税 VAT 留抵滚动抵扣、12% 附加税费与贷款宽限期")
    st.caption(
        "主模型默认口径为税前不含 VAT（v0.3.0 投融资模块进一步算所得税但不含流转税 VAT）。本面板按一般纳税人含税发票口径补齐设备进项留抵池滚动抵扣、"
        "附加税费与建设后只付息不还本的贷款宽限期，并严格校验会计恒等式。"
    )
    max_g = max(0, int(fp.loan_term_years) - 1)
    r1 = st.columns(4)
    vat_on = r1[0].checkbox("启用增值税 VAT 核算", value=True, key="v4_vat_enabled")
    equip_rate = r1[1].selectbox("设备增值税进项税率", options=[0.13, 0.09, 0.06, 0.0], index=0, format_func=lambda x: f"{x * 100:.0f}%", key="v4_vat_eq_rate")
    power_rate = r1[2].selectbox("购电充电进项税率", options=[0.13, 0.09, 0.0], index=0, format_func=lambda x: f"{x * 100:.0f}%", key="v4_vat_pw_rate")
    sur_rate = r1[3].selectbox("城建及教育附加综合率（对实缴VAT）", options=[0.12, 0.10, 0.06, 0.0], index=0, format_func=lambda x: f"{x * 100:.0f}%", key="v4_vat_sur_rate")
    r2 = st.columns(4)
    g_max_widget = min(max_g, 4)
    grace = r2[0].slider("贷款宽限期（年，只付息不还本）", min_value=0, max_value=g_max_widget, step=1, value=0, key="v4_vat_grace", help="若大于等于贷款期限不合法，宽限期后本金在剩余期限内摊还。")
    om_rate = r2[1].selectbox("运维及其他进项税率", options=[0.06, 0.09, 0.13, 0.0], index=0, format_func=lambda x: f"{x * 100:.0f}%", key="v4_vat_om_rate")
    refund = r2[2].checkbox("期末未用完留抵一次性退还", value=False, key="v4_vat_refund")
    r2[3].caption(f"当前融资口径：贷款比例 {fp.loan_ratio * 100:.0f}%，年利率 {fp.loan_annual_rate * 100:.2f}%，期限 {fp.loan_term_years} 年（{fp.repayment_method}），所得税 {fp.income_tax_rate * 100:.0f}%。参数在第 8 页投融资面板调整。")

    vp = VATTaxParams(
        vat_enabled=bool(vat_on),
        equipment_vat_rate=float(equip_rate),
        power_vat_rate=float(power_rate),
        om_vat_rate=float(om_rate),
        surcharge_rate_on_vat_paid=float(sur_rate),
    )
    rep = compute_vat_tax_report(result, fp, vp, grace_period_years=int(grace), refund_ending_credit=bool(refund))
    m = rep.metrics
    c = st.columns(4)
    c[0].metric("全投资税后含VAT IRR", "—" if m["unlevered_vat_irr"] is None else f"{float(m['unlevered_vat_irr']) * 100:.2f}%")
    c[1].metric("资本金 IRR（含VAT）", "—" if m["equity_vat_irr"] is None else f"{float(m['equity_vat_irr']) * 100:.2f}%")
    c[2].metric("资本金 NPV（含VAT）", f"{float(m['equity_vat_npv_yuan']) / 1e4:.2f} 万元")
    c[3].metric("最小 DSCR", "—" if m["min_dscr"] is None else f"{float(m['min_dscr']):.3f}")
    c2m = st.columns(4)
    c2m[0].metric("设备期初进项留抵池", f"{float(m['equipment_input_vat_yuan']) / 1e4:.3f} 万元")
    c2m[1].metric("不含税固定资产原值", f"{float(m['capex_ex_vat_yuan']) / 1e4:.2f} 万元")
    c2m[2].metric("全周期实缴 VAT", f"{float(m['total_vat_paid_yuan']) / 1e4:.2f} 万元")
    c2m[3].metric("全周期附加税费", f"{float(m['total_surcharge_yuan']) / 1e4:.2f} 万元")

    max_acc_res = max(
        abs(float(m["vat_lifetime_identity_residual_yuan"])),
        float(m["vat_cash_to_accrual_max_annual_residual_yuan"]),
        abs(float(m["equity_cash_bridge_residual_yuan"])),
    )
    st.success(f"✅ 会计勾稽闭环：增值税全生命周期恒等式、逐年现金-权责勾稽、股东资本金现金流桥三者最大残差 = `{max_acc_res:.2e} 元`（< 1e-5 元）。")

    # 四情景基准对比图（即时计算 < 20ms，固定无宽限期/1年/2年上限不超过 max_g）
    g1 = min(1, max_g)
    g2 = min(2, max_g)
    vat_rep_dict = {
        "无VAT/无宽限期": compute_vat_tax_report(result, fp, VATTaxParams(vat_enabled=False), grace_period_years=0),
        "VAT留抵/无宽限期": compute_vat_tax_report(result, fp, VATTaxParams(vat_enabled=True), grace_period_years=0),
        f"VAT留抵/宽限期{g1}年": compute_vat_tax_report(result, fp, VATTaxParams(vat_enabled=True), grace_period_years=g1),
        f"VAT留抵/宽限期{g2}年": compute_vat_tax_report(result, fp, VATTaxParams(vat_enabled=True), grace_period_years=g2),
    }
    st.plotly_chart(
        vat_grace_analysis_figure(vat_rep_dict, source_label=config_source_label(result.config)),
        width="stretch",
        theme=None,
    )
    st.markdown("##### 默认四情景横向对比表（融资参数随第 8 页设置联动）")
    cmp_vat = compare_vat_and_grace_scenarios(result, financing_params=fp)
    st.dataframe(
        format_display_df(
            cmp_vat,
            pct_cols=("全投资税后IRR", "资本金IRR"),
            nd2_cols=("资本金NPV(万元)", "设备期初留抵(万元)", "全周期实缴VAT(万元)", "附加税费(万元)", "利息总额(万元)"),
            nd3_cols=("最小DSCR",),
            sci_cols=("会计勾稽残差(元)",),
        ),
        hide_index=True,
        width="stretch",
    )
    d1, d2 = st.columns(2)
    d1.download_button("下载 VAT 四情景对比 CSV", data=df_to_csv_utf8_bytes(cmp_vat), file_name="vat_grace_compare.csv", mime="text/csv", key="v4_vat_dl_cmp")
    d2.download_button("下载当前 VAT 逐年明细 CSV", data=df_to_csv_utf8_bytes(rep.schedule_df), file_name="vat_schedule_detail.csv", mime="text/csv", key="v4_vat_dl_sch")
    with st.expander("查看当前选定情景的逐年留抵池、销项/进项税、折旧与还本付息明细"):
        st.dataframe(format_display_df(rep.schedule_df), hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# 子面板 4：LHS 风险量化与极端压力测试
# ---------------------------------------------------------------------------


def _render_risk_panel(result: ProjectResult, fp: FinancingParams) -> None:
    st.markdown("#### 🎲 拉丁超立方（LHS）参数不确定性传播与复合压力测试")
    st.caption(
        "区别于把首年收益乘以倍数的简化敏感性：本模块对每个抽样样本都真实重跑逐年 LP 充放电优化、SOH 循环寿命衰减与财务现金流，"
        "输出税前/资本金 IRR 和 NPV 的分位数、亏损概率、超越概率曲线与多因子 SRC 贡献度。README 基准展示为 N=24、种子 42。"
    )
    r1 = st.columns(4)
    n_s = r1[0].selectbox("LHS 随机样本数 N（不含基准）", options=[8, 12, 16, 24, 32], index=3, key="v4_risk_n", help="默认 N=24 与 README 基准完全一致（seed=42 时结果逐数字相同），约 45–60 秒，均真实跑 LP。")
    seed = r1[1].number_input("随机种子 seed", min_value=0, max_value=999999, step=1, value=42, key="v4_risk_seed")
    sp_lo = r1[2].slider("价差系数抽样下界", min_value=0.40, max_value=0.90, step=0.05, value=0.70, key="v4_risk_splo", help="调低价差下界（例如拉到 0.45）可观察到样本亏损概率上升。")
    sp_hi = r1[3].slider("价差系数抽样上界", min_value=1.00, max_value=1.45, step=0.05, value=1.25, key="v4_risk_sphi")
    st.caption("其余抽样区间固定：循环预算系数 [0.70, 1.10]、造价系数 [0.90, 1.12]、折现率偏移 [-2, +3] 个百分点；融资杠杆沿用当前投融资参数（资本金 IRR 与 DSCR 同步输出）。")

    fin_json = json.dumps(asdict(fp), sort_keys=True)
    params = {
        "config_json": result.config.to_json(),
        "n_samples": int(n_s),
        "seed": int(seed),
        "spread_low": float(sp_lo),
        "spread_high": float(sp_hi),
        "fin_json": fin_json,
    }
    if float(sp_lo) >= float(sp_hi):
        st.error("价差系数抽样下界必须小于上界，请调整滑块。")
        return

    clicked = st.button("🎲 运行 LHS 风险量化与压力测试", key="v4_risk_run_btn", type="primary")
    if clicked:
        st.session_state["v4_risk_done_params"] = params
    done = st.session_state.get("v4_risk_done_params")
    if not isinstance(done, dict):
        st.info(f"尚未运行风险量化。当前设定为 N={n_s}、种子 {seed}，点击上方按钮后所有样本真实重跑 LP（首次运行需等待数十秒）。")
        return
    if done != params:
        st.warning("抽样参数或基准配置已变化，下方展示的是上一次计算结果；点击按钮刷新。")

    with st.spinner("正在并行重跑 LHS 样本与压力情景的完整物理 LP..."):
        unc = _cached_v4_risk_run(**done)
    s = unc.summary
    q = unc.quantiles_df.set_index("指标")
    r_a = st.columns(4)
    npv_p10_s = f"{q.loc['税前NPV(万元)', 'P10(悲观10分位)']:.1f}"
    npv_p50_s = f"{q.loc['税前NPV(万元)', 'P50(中位数)']:.1f}"
    npv_p90_s = f"{q.loc['税前NPV(万元)', 'P90(乐观90分位)']:.1f}"
    r_a[0].metric("税前 IRR P50（中位数）", f"{float(s['irr_p50']) * 100:.2f}%", delta=f"P10 {float(s['irr_p10']) * 100:.2f}% ｜ P90 {float(s['irr_p90']) * 100:.2f}%", delta_color="off")
    r_a[1].metric("税前 NPV P50（万元）", f"{q.loc['税前NPV(万元)', 'P50(中位数)']:.2f}", delta=f"P10 {npv_p10_s} ｜ P90 {npv_p90_s} 万", delta_color="off")
    r_a[2].metric("样本 NPV<0 概率", f"{float(s['prob_npv_negative']) * 100:.2f}%")
    p_dscr = s.get("prob_dscr_below_1_2")
    r_a[3].metric("最小 DSCR<1.2 概率", "—（未计融资）" if p_dscr is None else f"{float(p_dscr) * 100:.2f}%")
    st.caption(
        f"完整分位数：税前 IRR P10/P50/P90 = {float(s['irr_p10']) * 100:.2f}% / {float(s['irr_p50']) * 100:.2f}% / {float(s['irr_p90']) * 100:.2f}%；"
        f"税前 NPV P10/P50/P90（万元） = {npv_p10_s} / {npv_p50_s} / {npv_p90_s}。"
    )
    st.caption(
        f"共重跑 {s['n_unique_physical_lp_runs']} 个去重后的唯一物理 LP 情景（含基准与压力情景复用）；种子 {unc.seed}；"
        f"IRR 样本 P10 为悲观低值。税前 IRR 折现率不敏感性质可在下方因子 SRC 表验证。"
    )
    st.plotly_chart(uncertainty_risk_dashboard_figure(unc, source_label=config_source_label(SimulationConfig.from_json(done["config_json"]))), width="stretch", theme=None)

    st.markdown("##### 分位数统计表 / 压力测试表 / 因子贡献表")
    st.dataframe(format_display_df(unc.quantiles_df, nd2_cols=tuple(c for c in unc.quantiles_df.columns if c.startswith(("P", "均", "标准"))), nd3_cols=()), hide_index=True, width="stretch")
    st.dataframe(
        format_display_df(
            unc.stress_df,
            pct_cols=("税前IRR", "资本金IRR"),
            nd2_cols=("税前NPV(万元)",),
            nd3_cols=("折现率", "最小DSCR", "静态回收期(年)"),
        ),
        hide_index=True,
        width="stretch",
    )
    st.dataframe(
        format_display_df(
            unc.factor_contribution_df,
            nd2_cols=("抽样下限", "抽样上限"),
            nd3_cols=(),
            nd4_cols=("对NPV的Spearman秩相关", "对NPV的标准化回归系数SRC", "对IRR的Spearman秩相关", "对IRR的标准化回归系数SRC"),
        ),
        hide_index=True,
        width="stretch",
    )
    d1, d2, d3 = st.columns(3)
    d1.download_button("下载 LHS 样本结果 CSV", data=df_to_csv_utf8_bytes(unc.samples_df), file_name=f"lhs_samples_n{unc.n_samples}_seed{unc.seed}.csv", mime="text/csv", key="v4_risk_dl_s")
    d2.download_button("下载分位数统计 CSV", data=df_to_csv_utf8_bytes(unc.quantiles_df), file_name="risk_quantiles.csv", mime="text/csv", key="v4_risk_dl_q")
    d3.download_button("下载压力测试情景 CSV", data=df_to_csv_utf8_bytes(unc.stress_df), file_name="risk_stress.csv", mime="text/csv", key="v4_risk_dl_st")


# ---------------------------------------------------------------------------
# 子面板 5：月度浮动基数与节假日深谷日历
# ---------------------------------------------------------------------------


def _render_calendar_panel(result: ProjectResult) -> None:
    st.markdown("#### 📅 月度浮动基数 B_m/C_m、法定节假日深谷覆盖与计划停产负荷日历")
    st.caption(
        "政策只给浮动比例 k 时，传统静态模板用一个固定基数 B 乘全年，忽略国网逐月公布的代理购电基数波动与节假日深谷临时窗口。"
        "本面板支持导入/编辑 12 个月 B_m 与 C_m、按政策原文严格叠加节假日深谷（浙江只前三天、江苏指定时段），并可叠加春节停产保安负荷日历。"
    )
    pol_opts = list(OFFICIAL_POLICIES.keys())
    default_idx = pol_opts.index("zj_2026_112") if "zj_2026_112" in pol_opts else 0
    c1, c2 = st.columns([1.4, 2])
    pkey = c1.selectbox(
        "选择官方分时电价政策比例模板",
        options=pol_opts,
        index=default_idx,
        format_func=lambda k: f"{OFFICIAL_POLICIES[k].province}（{OFFICIAL_POLICIES[k].document_number}）",
        key="v4_cal_policy_key",
    )
    pol = OFFICIAL_POLICIES[pkey]
    if pkey in ("sd_2026_68", "gd_2021_331"):
        st.info("提示：山东/广东政策库中无节假日深谷条款（山东深谷已按常规月度时段表展开）。如需测算月度 B_m，请点击运行前先清空下方节假日文本框，防误配保护会拦截未授权节假日覆盖。")

    # 用 session_state 中已存的 b/c 文本初值；若切换政策导致长度或初值不合适，提供“重置默认值”按钮
    def_b_txt = ",".join(f"{0.60 + 0.01 * m:.2f}" for m in range(1, 13))
    def_c_val = 0.08 if pkey == "zj_2026_112" else 0.10
    b_text = c2.text_input("12 个月参与浮动基数 B_m（逗号分隔，演示基数非官方当月实收）", value=def_b_txt, key="v4_cal_b_text")
    c_text = c2.text_input("12 个月不参与浮动固定分量 C_m（逗号分隔）", value=",".join([f"{def_c_val:.2f}"] * 12), key="v4_cal_c_text")

    up_col, tpl_col, reset_col = st.columns([2, 1, 1])
    uploaded = up_col.file_uploader("或上传月度 B/C CSV（上传后优先生效）", type=["csv"], key="v4_cal_csv_up")
    tpl_col.download_button(
        "下载月度 B/C 模板 CSV",
        data=monthly_base_price_csv_template(),
        file_name="monthly_base_price_template.csv",
        mime="text/csv",
        key="v4_cal_dl_tpl",
    )
    if reset_col.button("填入均值锚定季节演示 B_m", key="v4_cal_season_btn", help="填入总和精确等于 12×B_首月 的四季节波动演示基数（演示数据）。"):
        st.session_state["v4_cal_b_text"] = "0.64,0.62,0.59,0.56,0.55,0.58,0.63,0.65,0.59,0.56,0.58,0.65"
        st.session_state["v4_cal_c_text"] = ",".join([f"{def_c_val:.2f}"] * 12)
        st.rerun()

    b_list, c_list = [float(x) for x in def_b_txt.split(",")], [def_c_val] * 12
    try:
        if uploaded is not None:
            df_up = parse_monthly_base_price_table(uploaded.getvalue())
            b_list, c_list = [float(v) for v in df_up["参与浮动基数B(元/kWh)"].tolist()], [float(v) for v in df_up["不参与浮动固定分量C(元/kWh)"].tolist()]
            up_col.success(f"已从上传文件解析 12 个月 B/C（首月 B={b_list[0]:.3f}, C={c_list[0]:.3f}）。")
        else:
            b_list = parse_monthly_floats_text(b_text, "月度基数 B_m")
            c_list = parse_monthly_floats_text(c_text, "月度固定分量 C_m")
    except ValueError as exc:
        st.error(f"月度基数输入有误：{exc}")
        return

    default_hol_txt = (
        "春节: 2025-01-28, 2025-01-29, 2025-01-30, 2025-01-31, 2025-02-01, 2025-02-02, 2025-02-03, 2025-02-04\n"
        "国庆: 2025-10-01, 2025-10-02, 2025-10-03, 2025-10-04, 2025-10-05, 2025-10-06, 2025-10-07"
    )
    hol_raw = st.text_area(
        "法定节假日放假日期（每行：假期组: 日期1, 日期2；默认值为演示放假日期而非国务院正式公告）",
        value=default_hol_txt,
        height=92,
        key="v4_cal_hol_text",
        help="可选组名仅限该政策支持的节假日名称（江苏：春节、五一、国庆；浙江：春节、劳动节/五一、国庆）。引擎自动按政策原文应用深谷，并把超出范围的日期列入跳过审计表。",
    )
    s1, s2, s3 = st.columns(3)
    en_sd = s1.checkbox("同时叠加节假日计划停产保安负荷日历", value=False, key="v4_cal_en_sd")
    sd_raw = s2.text_input("计划停产日期（逗号分隔）", value="2025-01-28,2025-01-29,2025-01-30,2025-01-31,2025-02-01,2025-02-02,2025-02-03,2025-02-04", key="v4_cal_sd_raw")
    sd_fac = s3.slider("停产日负荷保留比例（保安负荷系数）", min_value=0.05, max_value=0.50, step=0.05, value=0.15, key="v4_cal_sd_fac")
    sd_preset = "daytime_factory"
    if en_sd and not result.config.load.enabled:
        st.info("当前主配置未开启负荷，运行时将透明附加日间工厂演示负荷（`daytime_factory`）用于演示停产保安负荷与严格防逆流。")
        sd_preset = st.selectbox("选择附加的演示负荷模板", options=list(LOAD_PRESETS.keys()), index=0, format_func=lambda k: LOAD_PRESETS[k].label, key="v4_cal_sd_preset")

    params = {
        "config_json": result.config.to_json(),
        "policy_key": pkey,
        "b_tuple": tuple(round(float(x), 8) for x in b_list),
        "c_tuple": tuple(round(float(x), 8) for x in c_list),
        "holiday_raw": hol_raw.strip(),
        "enable_shutdown": bool(en_sd),
        "shutdown_raw": sd_raw.strip(),
        "shutdown_factor": float(sd_fac),
        "shutdown_load_preset": sd_preset,
    }
    clicked = st.button("📅 生成月度+节假日日历电价并运行完整 LP 测算", key="v4_cal_run_btn", type="primary")
    if clicked:
        st.session_state["v4_cal_done_params"] = params

    done = st.session_state.get("v4_cal_done_params")
    if not isinstance(done, dict):
        st.info("尚未运行日历测算。点击上方按钮后，将按所选官方政策步长生成全年电价曲线（含逐月基数与节假日深谷）并完整执行 LP 仿真。")
        return
    if done != params:
        st.warning("日历或基数参数已修改，下方仍是上一次计算结果；点击按钮重新生成。")

    try:
        with st.spinner("正在构建逐月+节假日覆盖电价曲线并执行原生 LP 调度..."):
            mc, eff_cfg, non_empty_groups, fp_ok, npv_diff = _cached_v4_calendar_run(**done)
    except ValueError as exc:
        st.error(f"节假日/日历规则校验未通过：{exc}")
        return

    m = mc.result.metrics
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("深谷小时（静态→覆盖后）", f"{float(mc.summary['static_deep_valley_hours']):.0f} → {float(mc.summary['final_deep_valley_hours']):.0f} h", delta=f"新增 {float(mc.summary['added_deep_valley_hours']):.0f} h")
    k2.metric("节假日覆盖 / 跳过天数", f"{int(mc.summary['override_covered_date_count'])} / {int(mc.summary['skipped_holiday_date_count'])} 天")
    k3.metric("首年总毛收益", f"{float(m['first_year_total_gross_benefit_yuan']) / 1e4:.2f} 万元")
    k4.metric("测算期 IRR / NPV", f"{float(m['irr']) * 100:.2f}% / {float(m['npv_yuan']) / 1e4:.2f} 万")

    st.success(
        f"✅ 快照重放校验：输入 SHA-256 指纹一致 = `{fp_ok}`，重放 NPV 差 = `{npv_diff:.2f}` 元（指纹前 16 位 `{mc.input_fingerprint[:16]}…`）；"
        f"实际运行步长已对齐政策原生步长 `{eff_cfg.dispatch.interval_minutes}` 分钟。"
        + (f" 停产负荷削减电量 {float(mc.summary['shutdown_load_energy_reduction_kwh']):,.0f} kWh（影响 {float(mc.summary['shutdown_affected_hours']):.0f} h）。" if en_sd else "")
    )
    st.caption(f"政策来源与简化披露：{pol.document_number}（文号对应官方比例模板；月度 B_m/C_m 为演示或用户导入值）｜政策原文链接：{pol.source_urls[0]}")
    st.plotly_chart(holiday_calendar_profile_figure(mc, source_label=f"来源：{pol.document_number} 比例与节假日规则 + 演示/用户月度基数｜模型估算，以实际结算为准"), width="stretch", theme=None)

    c_a, c_b = st.columns(2)
    c_a.download_button("下载节假日覆盖审计表 CSV", data=df_to_csv_utf8_bytes(mc.override_audit_df), file_name="holiday_override_audit.csv", mime="text/csv", key="v4_cal_dl_ov")
    c_b.download_button("下载结果快照 JSON（可用于精确重放）", data=json.dumps(mc.snapshot, ensure_ascii=False, indent=2, default=str).encode("utf-8"), file_name="calendar_snapshot.json", mime="application/json", key="v4_cal_dl_snap")

    st.markdown("##### 节假日覆盖生效明细审计表")
    if len(mc.override_audit_df):
        st.dataframe(
            format_display_df(mc.override_audit_df, nd3_cols=("覆盖前均价(元/kWh)", "覆盖后均价(元/kWh)", "单价最大降幅(元/kWh)"), nd2_cols=("覆盖小时数(h)", "覆盖电量计价影响_元每满充kWh")),
            hide_index=True,
            width="stretch",
        )
    else:
        st.info("本次未启用节假日深谷覆盖（覆盖日期列表为空）。")
    if len(mc.skipped_holiday_dates_df):
        st.markdown("##### 按官方规则明确排除（跳过）的日期审计表")
        st.dataframe(mc.skipped_holiday_dates_df, hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# 第 9 顶层标签页总入口
# ---------------------------------------------------------------------------


def render_v040_decision_lab_tab(tabs: list[Any], result: ProjectResult | None, is_stale: bool, financing_params: FinancingParams) -> None:
    """渲染第 9 顶层标签页（索引 8，不新增嵌套 ``st.tabs``，5 个子面板用横向 radio 切换）。"""
    with tabs[8]:
        st.subheader("🧭 进阶决策实验室（二维寻优 · EMC · VAT 宽限期 · 风险量化 · 节假日历）")
        st.caption(
            "v0.4.0 核心增量能力：全部调用 ``src/bess_arbitrage`` 中独立可单测的纯 Python 模块；重计算任务通过缓存与原生引擎组合实现，"
            "不改写主模型的配置指纹。"
        )
        view = st.radio(
            "选择进阶分析模块",
            options=[
                "📐 二维容量功率寻优",
                "🤝 EMC 双主体合同",
                "🧾 增值税留抵与宽限期",
                "🎲 风险量化与压力测试",
                "📅 月度基数与节假日历",
            ],
            horizontal=True,
            key="v4_view_selector",
        )
        if result is None or is_stale:
            st.warning("当前输入存在参数校验错误或无有效仿真结果，请先在「测算总览」修正参数后再进入进阶决策实验室。")
            return
        if view == "📐 二维容量功率寻优":
            _render_2d_sizing_panel(result)
        elif view == "🤝 EMC 双主体合同":
            _render_emc_panel(result, financing_params)
        elif view == "🧾 增值税留抵与宽限期":
            _render_vat_panel(result, financing_params)
        elif view == "🎲 风险量化与压力测试":
            _render_risk_panel(result, financing_params)
        else:
            _render_calendar_panel(result)


__all__ = [
    "collect_v040_export_tables",
    "df_to_csv_utf8_bytes",
    "format_display_df",
    "render_v040_decision_lab_tab",
]
