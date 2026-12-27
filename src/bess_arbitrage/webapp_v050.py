"""v0.5.0 Streamlit 第 10 顶层标签页：前沿市场、融资与尾部风险决策室。

包含五个子面板（与五个核心模块和 CLI 子命令一一对应）：
1. ``📈 现货双结算与MPC``：现货日前/实时双层结算 + 滚动 MPC（轻量秒级，打开子面板自动呈现）；
2. ``🔋 多市场收益叠加``：峰谷套利 + 需求响应 MILP 联合优化（按钮触发）；
3. ``🏦 DSCR偿债塑形``：目标 DSCR 还本塑形、原生逐元对账与最大可贷额度反推（轻量约 1.5s，自动呈现）；
4. ``⚡ 电芯增容寻优``：增容时点×比例网格与报价盈亏平衡闭式解（LP 网格重计算，按钮触发）；
5. ``🎲 Copula尾部风险``：高斯 Copula 相关尾部风险 VaR/CVaR 与尾部驱动归因（按钮触发，支持自定义 R 矩阵）。

工程约束（与 ``webapp_v040.py`` 一致）：
- 零循环依赖：不 import ``webapp``；融资参数由 ``webapp.py`` 显式传入；
- 先核心后界面：所有计算均经 ``v050_service.run_v050_module`` 调用核心模块纯函数，界面不做任何业务公式；
- 重任务按钮触发 + ``@st.cache_data``：切换子面板、下载 CSV/Excel 均直接命中缓存，绝不重复跑 LP；
- ``collect_v050_export_tables`` 仅汇总已在第 10 页算过且 ``config_json`` 与当前主配置一致的表，未运行过的模块绝不偷跑。
"""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from .charts import (
    augmentation_figure,
    config_source_label,
    copula_tail_risk_figure,
    debt_sculpting_figure,
    revenue_stacking_figure,
    spot_mpc_strategy_figure,
)
from .copula_risk import build_correlation_matrix
from .financing import FinancingParams
from .models import SimulationConfig
from .simulation import ProjectResult
from .v050_service import run_v050_module, v050_excel_tables
from .webapp_v040 import df_to_csv_utf8_bytes, format_display_df

VIEW_OPTIONS = (
    "📈 现货双结算与MPC",
    "🔋 多市场收益叠加",
    "🏦 DSCR偿债塑形",
    "⚡ 电芯增容寻优",
    "🎲 Copula尾部风险",
)


@st.cache_data(show_spinner=False)
def _cached_v5_run(config_json: str, module: str, options_json: str) -> Any:
    """按配置 JSON 与参数 JSON 缓存 v0.5 模块计算结果（跨标签页切换与导出收集共享）。"""
    cfg = SimulationConfig.from_json(config_json)
    options = json.loads(options_json)
    return run_v050_module(module, cfg, options)


def _record_and_load(
    state_key: str,
    cfg_json: str,
    module: str,
    options: dict[str, Any],
    *,
    clicked: bool,
    auto: bool = False,
) -> tuple[Any | None, dict[str, str] | None]:
    """按钮触发或自动加载逻辑：成功时把可序列化参数记入 session_state，供导出页仅按缓存收集。"""
    opt_json = json.dumps(options, sort_keys=True, ensure_ascii=False, default=list)
    if auto or clicked:
        st.session_state[state_key] = {"config_json": cfg_json, "module": module, "options_json": opt_json}
    saved = st.session_state.get(state_key)
    if not isinstance(saved, dict) or saved.get("config_json") != cfg_json or saved.get("module") != module:
        return None, None
    return _cached_v5_run(saved["config_json"], saved["module"], saved["options_json"]), saved


def _csv_buttons(prefix: str, tables: dict[str, pd.DataFrame], limit: int = 4) -> None:
    cols = st.columns(min(limit, len(tables)))
    for i, (name, df) in enumerate(list(tables.items())[:limit]):
        with cols[i % len(cols)]:
            st.download_button(
                f"下载 CSV：{name}",
                data=df_to_csv_utf8_bytes(df),
                file_name=f"v050_{prefix}_{i + 1}.csv",
                mime="text/csv",
                key=f"dl_v5_{prefix}_{i}",
                width="stretch",
            )


def _render_spot_panel(cfg: SimulationConfig, cfg_json: str) -> None:
    st.subheader("📈 独立储能现货双结算与滚动 MPC")
    st.caption(
        "面向独立储能表前现货：日前中标电量按日前价结算、实际充放与日前偏差按实时价结算，支持中长期差价合约（CfD）与偏差免考带宽/考核罚款。"
        "公平对比三策略：① 静态日前（刚性执行日前申报）；② 滚动 MPC（滚动窗口每 1h 重解，首段用已知实时价）；③ 完美预见（全局实时价 MILP 0-1 互斥理论上界）。"
    )
    c1, c2, c3, c4 = st.columns(4)
    days = c1.slider("模拟天数（天）", min_value=1, max_value=7, value=3, step=1, key="v5_spot_days")
    seed = c2.number_input("合成价格随机种子", min_value=0, max_value=9999, value=42, step=1, key="v5_spot_seed")
    volatility = c3.slider("实时价格波动强度", min_value=0.05, max_value=1.0, value=0.35, step=0.05, key="v5_spot_vol")
    horizon = c4.slider("MPC 滚动窗口（小时）", min_value=2.0, max_value=24.0, value=6.0, step=1.0, key="v5_spot_horizon")
    c5, c6, c7 = st.columns(3)
    dev_penalty = c5.number_input("偏差考核单价（元/kWh）", min_value=0.0, max_value=5.0, value=0.15, step=0.05, key="v5_spot_pen")
    dev_band_pct = c6.slider("免考核带宽（%）", min_value=0.0, max_value=30.0, value=10.0, step=1.0, key="v5_spot_band")
    lt_ratio = c7.slider("中长期合约电量占比", min_value=0.0, max_value=0.9, value=0.0, step=0.1, key="v5_spot_lt")

    st.info("当前价格来源：**合成演示现货价格**（典型光伏午间低谷/负电价与晚高峰形态叠加确定性随机扰动，非任何省份电力交易中心真实出清价）。")
    options = {
        "params": {
            "dev_band_ratio": float(dev_band_pct) / 100.0,
            "dev_penalty_yuan_per_kwh": float(dev_penalty),
            "horizon_hours": float(horizon),
            "reopt_hours": 1.0,
            "lt_contract_ratio": float(lt_ratio),
        },
        "days": int(days),
        "seed": int(seed),
        "volatility": float(volatility),
    }
    try:
        res, _ = _record_and_load("v5_spot_done", cfg_json, "spot", options, clicked=False, auto=True)
    except ValueError as exc:
        st.error(f"现货参数未通过校验：{exc}")
        return

    s = res.summary
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("滚动 MPC 净结算收益", f"{s['mpc_net_revenue_yuan']:,.2f} 元")
    k2.metric("较静态日前增量", f"{s['mpc_vs_da_gain_yuan']:+,.2f} 元")
    k3.metric("相对完美预见机会捕获率", f"{s['mpc_capture_ratio'] * 100:.2f}%" if s["mpc_capture_ratio"] is not None else "—")
    k4.metric("三层账户对账最大残差", f"{s['max_settlement_identity_residual_yuan']:.2e} 元")
    st.caption(
        f"静态日前净结算 = {s['da_net_revenue_yuan']:,.2f} 元，完美预见上界 = {s['perfect_net_revenue_yuan']:,.2f} 元；"
        f"MPC 偏差考核罚款 = {s['mpc_penalty_yuan']:,.2f} 元；最大单时段同时充放 = {s['max_simultaneous_cd_kwh']:.2e} kWh（MILP 0-1 硬互斥），SOC/功率/日放电上限最大违规 = {max(s['max_soc_violation_kwh'], s['max_power_violation_kwh'], s['max_daily_limit_violation_kwh']):.2e} kWh。"
    )
    st.plotly_chart(
        spot_mpc_strategy_figure(res, source_label="数据来源：合成演示现货价格（非交易中心出清价）+ 当前电池参数｜模型估算，以实际运行为准"),
        width="stretch",
        theme=None,
    )
    st.dataframe(
        format_display_df(res.strategy_compare_df, nd2_cols=tuple(c for c in res.strategy_compare_df.columns if "(元)" in c or "(kWh)" in c)),
        width="stretch",
    )
    with st.expander("查看逐时结算明细与日前中标计划"):
        st.dataframe(format_display_df(res.hourly_df, nd3_cols=("日前价P_DA(元/kWh)", "实时价P_RT(元/kWh)")), width="stretch", height=360)
        st.dataframe(format_display_df(res.da_schedule_df), width="stretch", height=260)
    _csv_buttons("spot", v050_excel_tables("spot", res), limit=4)
    with st.expander("模型假设与边界"):
        for a in res.assumptions:
            st.markdown(f"- {a}")


def _render_stacking_panel(cfg: SimulationConfig, cfg_json: str) -> None:
    st.subheader("🔋 多市场收益叠加 MILP（峰谷套利 + 需求响应）")
    st.caption(
        "用混合整数线性规划（HiGHS）联合决定普通套利充放电、DR 放电、中标日 0-1 变量与响应不足松弛："
        "DR 窗口充放电 0-1 硬互斥 + 中标日日前 SOC 预留大 M 约束 + 中标天数上限 max_dr_days，保守默认 DR 放电只拿补贴不重复计电价（subsidy_only）。"
    )
    c1, c2, c3, c4 = st.columns(4)
    days = c1.slider("模拟天数（天）", min_value=7, max_value=30, value=30, step=1, key="v5_stk_days")
    subsidy = c2.number_input("DR 电量补贴单价（元/kWh）", min_value=0.0, max_value=10.0, value=2.5, step=0.1, key="v5_stk_sub")
    max_dr_days = c3.number_input("最大中标 DR 天数", min_value=1, max_value=int(days), value=min(6, int(days)), step=1, key="v5_stk_maxd")
    power_frac = c4.slider("DR 中标功率比例", min_value=0.2, max_value=1.0, value=0.5, step=0.05, key="v5_stk_pfrac")
    c5, c6, c7 = st.columns(3)
    dr_start = c5.number_input("DR 窗口开始（时）", min_value=0.0, max_value=23.0, value=18.0, step=1.0, key="v5_stk_start")
    dr_end = c6.number_input("DR 窗口结束（时）", min_value=1.0, max_value=24.0, value=21.0, step=1.0, key="v5_stk_end")
    settle_mode = c7.selectbox("DR 结算模式", options=["subsidy_only", "price_plus_subsidy"], key="v5_stk_mode")

    options = {
        "params": {
            "dr_start_hour": float(dr_start),
            "dr_end_hour": float(dr_end),
            "dr_power_fraction": float(power_frac),
            "dr_subsidy_yuan_per_kwh": float(subsidy),
            "dr_settle_mode": str(settle_mode),
            "max_dr_days": int(max_dr_days),
        },
        "days": int(days),
    }
    clicked = st.button("运行多市场收益叠加 MILP（含补贴扫描与盈亏平衡二分）", key="v5_stk_run_btn", type="primary")
    if clicked:
        if not (0.0 <= dr_start < dr_end <= 24.0):
            st.error("DR 窗口须满足 0 ≤ 开始小时 < 结束小时 ≤ 24。")
            return
    try:
        if clicked:
            with st.spinner("正在求解多市场 MILP、补贴扫描曲线与 18 次二分盈亏平衡点..."):
                res, _ = _record_and_load("v5_stk_done", cfg_json, "stacking", options, clicked=True)
        else:
            res, _ = _record_and_load("v5_stk_done", cfg_json, "stacking", options, clicked=False)
    except ValueError as exc:
        st.error(f"收益叠加计算失败：{exc}")
        return

    if res is None:
        st.info("参数就绪后点击上方按钮运行（默认 30 天约数秒；运行结果自动并入「导出与复算说明」页的 Excel/CSV）。")
        return

    s = res.summary
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("叠加后总净收益", f"{s['stacked_net_revenue_yuan']:,.2f} 元")
    k2.metric("较纯套利增量净收益", f"{s['incremental_revenue_yuan']:+,.2f} 元")
    k3.metric("DR 补贴盈亏平衡点 s*", f"{s['break_even_subsidy_yuan_per_kwh']:.4f} 元/kWh" if s["break_even_subsidy_yuan_per_kwh"] is not None else "—")
    k4.metric("现金分项对账最大残差", f"{s['max_identity_residual_yuan']:.2e} 元")
    st.caption(
        f"纯峰谷套利基线净收益 = {s['base_net_revenue_yuan']:,.2f} 元；实际中标 DR 天数 = {s['dr_days_used']} 天（上限 {int(max_dr_days)}），"
        f"DR 响应放电 = {s['dr_response_kwh']:,.1f} kWh，响应不足罚款 = {s['dr_shortfall_penalty_total_yuan']:,.2f} 元，同时充放电 = {s['max_simultaneous_cd_kwh']:.2e} kWh。"
    )
    st.plotly_chart(
        revenue_stacking_figure(res, source_label=config_source_label(cfg).replace("｜模型估算结果，以实际运行为准", "") + f"｜DR补贴{subsidy:.2f}元/kWh（演示）｜模型估算"),
        width="stretch",
        theme=None,
    )
    st.dataframe(
        format_display_df(res.revenue_breakdown_df, nd2_cols=tuple(c for c in res.revenue_breakdown_df.columns if "(元)" in c)),
        width="stretch",
    )
    with st.expander("查看逐日运行台账与补贴扫描表"):
        st.dataframe(format_display_df(res.daily_df, nd2_cols=tuple(c for c in res.daily_df.columns if "(元)" in c or "(kWh)" in c)), width="stretch", height=320)
        if len(res.subsidy_curve_df):
            st.dataframe(format_display_df(res.subsidy_curve_df, nd3_cols=("DR补贴单价(元/kWh)",)), width="stretch")
    _csv_buttons("stacking", v050_excel_tables("stacking", res), limit=4)
    with st.expander("模型假设与边界"):
        for a in res.assumptions:
            st.markdown(f"- {a}")


def _render_sculpting_panel(cfg: SimulationConfig, cfg_json: str, financing_params: FinancingParams | None) -> None:
    st.subheader("🏦 DSCR 偿债塑形与最大可贷额度反推")
    st.caption(
        "行业常规还款法（等额本息/等额本金）先定还本计划再看 DSCR 是否达标；DSCR 塑形反过来贴着目标 DSCR 预算决定每年还本额。"
        "模型利用「利息只取决于期初余额、还本不可抵税」的性质按年单遍精确推进（零不动点迭代），并与原生财务引擎在无宽限期同条件下做逐元对账自检。"
    )
    fp = financing_params or FinancingParams()
    st.caption(
        f"基础融资参数沿用全局侧边栏/投融资页设置：贷款比例 {fp.loan_ratio:.0%}、年利率 {fp.loan_annual_rate:.2%}、合同期限 {fp.loan_term_years} 年、所得税 {fp.income_tax_rate:.0%}。"
    )
    c1, c2, c3, c4 = st.columns(4)
    spread = c1.selectbox("电价峰谷价差情景", options=[1.0, 0.7, 0.55, 0.45], index=0, format_func=lambda v: f"{v:.2f}×（{'基准价差' if v == 1.0 else '低价差压力，DSCR主导' if v <= 0.55 else '温和低价差'}）", key="v5_scl_spread")
    target_dscr = c2.number_input("目标 DSCR（倍）", min_value=1.0, max_value=2.5, value=1.3, step=0.05, key="v5_scl_tdscr")
    grace = c3.slider("宽限期（年，只付息）", min_value=0, max_value=3, value=0, step=1, key="v5_scl_grace")
    ltv_cap = c4.slider("最大可贷 LTV 上限比例", min_value=0.4, max_value=0.9, value=0.8, step=0.05, key="v5_scl_ltv")

    options = {
        "financing": asdict(fp),
        "sculpt": {
            "target_dscr": float(target_dscr),
            "grace_period_years": int(grace),
            "ltv_cap_ratio": float(ltv_cap),
        },
        "spread_multiplier": float(spread),
    }
    try:
        with st.spinner("正在执行偿债塑形与最大可贷额度二分反推..."):
            res, _ = _record_and_load("v5_scl_done", cfg_json, "sculpting", options, clicked=False, auto=True)
    except ValueError as exc:
        st.error(f"偿债塑形参数未通过校验：{exc}")
        return

    s = res.summary
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("同本金最小 DSCR（塑形）", f"{s['common_min_dscr_sculpt']:.4f}")
    k2.metric("同本金最小 DSCR（等额本息）", f"{s['common_min_dscr_equal_payment']:.4f}")
    k3.metric("L_max 塑形较等额本息多贷", f"{s['max_loan_gain_vs_equal_payment_yuan']:+,.0f} 元")
    k4.metric("原生财务平价最大误差", f"{s['native_parity_max_diff']:.2e}")
    st.caption(
        f"同本金公平对比基准本金 = {s['common_loan_principal_yuan']:,.2f} 元；塑形利息节约 = {s['common_interest_saved_sculpt_vs_ep_yuan']:+,.2f} 元，"
        f"还清年限由第 {s['common_last_ds_seq_ep']} 年变为第 {s['common_last_ds_seq_sculpt']} 年。"
        "提示：塑形加速去杠杆会缩短高杠杆存续期，同本金下可能出现『利息省更多但股东 IRR 略降』——决策应以 NPV、风险承受力与银行准入综合权衡。"
    )
    st.plotly_chart(
        debt_sculpting_figure(res, source_label=config_source_label(cfg) + f"｜价差倍数 {spread}｜演示融资参数"),
        width="stretch",
        theme=None,
    )
    st.markdown("**同本金公平对比表**（三者放在完全相同的初始贷款本金下比较）")
    st.dataframe(
        format_display_df(res.comparison_df, pct_cols=("资本金IRR",), nd2_cols=("贷款本金(元)", "利息总额(元)", "资本金NPV(元)", "气球款本金合计(元)"), nd4_cols=("最小DSCR", "还本期最小DSCR", "平均DSCR", "DSCR标准差")),
        width="stretch",
    )
    st.markdown("**各自约束下的最大可贷额度 L_max 反推表**")
    st.dataframe(
        format_display_df(res.max_capacity_df, nd2_cols=("最大可贷本金(元)", "对应利息总额(元)", "对应资本金NPV(元)", "相对等额本息可贷增量(元)"), nd4_cols=("最大可贷比例(占CAPEX)", "对应最小DSCR")),
        width="stretch",
    )
    with st.expander("查看逐年偿债明细"):
        st.dataframe(format_display_df(res.schedule_df, nd2_cols=("期初贷款余额(元)", "偿还本金(元)", "支付利息(元)", "本息合计(元)", "可偿债现金流CFADS(元)", "资本金现金流(元)"), nd3_cols=("偿债备付率DSCR", "利息保障倍数ICR")), width="stretch", height=360)
    _csv_buttons("sculpting", v050_excel_tables("sculpting", res), limit=4)
    with st.expander("模型假设与边界"):
        for a in res.assumptions:
            st.markdown(f"- {a}")


def _render_augmentation_panel(cfg: SimulationConfig, cfg_json: str) -> None:
    st.subheader("⚡ 电芯增容时点 × 比例寻优与报价盈亏平衡")
    st.caption(
        "物理设定为**直流侧电芯簇增容、交流 PCS 额定功率不变**：第 k 年初追加 boost×E0 新电芯，原/新电芯分别按各自衰减率独立衰减；"
        "默认同步放大簇群日循环吞吐预算与 EFC 分母（可勾选关闭做保守对照）。利用『增容 NPV 是增容单价 c_aug 的严格仿射函数』解析求盈亏平衡报价 c_aug* 并反代核验。"
    )
    max_y = max(2, int(cfg.financial.project_years))
    default_years = [y for y in (4, 6, 8) if y <= max_y]
    c1, c2, c3 = st.columns(3)
    boosts = c1.multiselect("增容比例候选", options=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8], default=[0.2, 0.4, 0.6], key="v5_aug_boosts")
    years = c2.multiselect("增容起始年 k（第 k 年初投运）", options=list(range(2, max_y + 1)), default=default_years, key="v5_aug_years")
    unit_cost = c3.number_input("增容电芯报价（元/Wh）", min_value=0.1, max_value=3.0, value=1.05, step=0.05, key="v5_aug_cost")
    scale_budget = st.checkbox("同步放大簇群日吞吐预算与 EFC 分母（默认开启；关闭则日循环预算仍按初始铭牌封顶）", value=True, key="v5_aug_scale_budget")

    options = {
        "params": {
            "boost_ratios": sorted(float(b) for b in boosts),
            "aug_start_years": sorted(int(y) for y in years),
            "unit_cost_aug_yuan_per_wh": float(unit_cost),
            "scale_daily_cycle_budget": bool(scale_budget),
        }
    }
    clicked = st.button("运行电芯增容网格寻优（全候选逐年 LP 重算）", key="v5_aug_run_btn", type="primary")
    try:
        if clicked:
            if not boosts or not years:
                st.warning("请至少选择一个增容比例和一个增容起始年份。")
                return
            with st.spinner(f"正在求解 {len(boosts) * len(years)} 个增容组合的逐年物理 LP 并计算盈亏平衡闭式解..."):
                res, _ = _record_and_load("v5_aug_done", cfg_json, "augmentation", options, clicked=True)
        else:
            res, _ = _record_and_load("v5_aug_done", cfg_json, "augmentation", options, clicked=False)
    except ValueError as exc:
        st.error(f"增容参数未通过校验：{exc}")
        return

    if res is None:
        st.info("参数就绪后点击上方按钮运行（默认 9 组合网格实测约 10 秒；未运行的增容组合不会被静默估算或外推）。")
        return

    s = res.summary
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("基线税前 NPV", f"{s['base_npv_yuan'] / 1e4:.2f} 万元")
    k2.metric("最优增容策略 ΔNPV", f"{s['best_delta_npv_yuan'] / 1e4:+.2f} 万元")
    best_irr_chg = s.get("best_delta_irr_pp")
    k3.metric("最优增容策略 IRR 变化", f"{best_irr_chg:+.2f} 个百分点" if best_irr_chg is not None else "—")
    k4.metric("最优策略增容盈亏报价 c_aug*", f"{s['best_break_even_unit_cost_yuan_per_wh']:.4f} 元/Wh" if s["best_break_even_unit_cost_yuan_per_wh"] is not None else "—")
    st.caption(
        f"NPV 最优策略：{s['best_strategy_label']}（正增益增容组合 {s['profitable_strategy_count']}/{s['candidate_strategy_count']} 个）；"
        f"增容盈亏平衡报价区间 = {s['min_break_even_unit_cost_yuan_per_wh']:.4f}–{s['max_break_even_unit_cost_yuan_per_wh']:.4f} 元/Wh，"
        f"最优解反代残差 = {s['best_break_even_residual_yuan']:.2e} 元。"
        "核心洞察：后期大额增容常出现『绝对财富 NPV 增厚，但因新资本回报率低于初始暴利而摊薄全周期 IRR』，投资排序应以 NPV 最大化优先。"
    )
    st.plotly_chart(
        augmentation_figure(res, source_label=config_source_label(cfg) + f"｜演示增容报价 {unit_cost:.2f} 元/Wh"),
        width="stretch",
        theme=None,
    )
    st.dataframe(
        format_display_df(
            res.candidates_df.drop(columns=["增容NPV最大可承受单价斜率"], errors="ignore"),
            pct_cols=("增容比例boost", "税前IRR"),
            nd2_cols=("增容投资(元)", "税前NPV(元)", "相对基线NPV增益(元)", "第5年可用容量(kWh)", "末年可用容量(kWh)"),
            nd4_cols=("增容单价(元/Wh)", "增容盈亏平衡单价c_aug*(元/Wh)", "盈亏平衡反代残差(元)"),
        ),
        width="stretch",
    )
    with st.expander("查看最优策略逐年现金流与可用容量轨迹"):
        cols_keep = ["year_index", "soh", "available_capacity_kwh", "gross_arbitrage_yuan", "net_cash_flow_yuan", "含增容年末累计折现现金流(元)"]
        st.dataframe(format_display_df(res.best_yearly_df[cols_keep], pct_cols=("soh",), nd2_cols=("available_capacity_kwh", "gross_arbitrage_yuan", "net_cash_flow_yuan", "含增容年末累计折现现金流(元)")), width="stretch")
    _csv_buttons("augmentation", v050_excel_tables("augmentation", res), limit=4)
    with st.expander("模型假设与边界"):
        for a in res.assumptions:
            st.markdown(f"- {a}")


def _render_copula_panel(cfg: SimulationConfig, cfg_json: str) -> None:
    st.subheader("🎲 高斯 Copula 相关尾部风险（VaR / CVaR 与尾部归因）")
    st.caption(
        "解决 v0.4 独立 LHS 假设『好价差会配差造价』从而稀释极端联合亏损的问题。采用分层正态得分秩重排：**两个方案的四个因子边际样本值集合逐点严格相同**，"
        "差异 100% 来自高斯 Copula 相关重排；两方案共享同一组底层正态冲击（CRN 公共随机数），是受控实验而非抽样巧合。"
    )
    c1, c2, c3 = st.columns(3)
    n_samples = c1.slider("每方案样本数 N", min_value=16, max_value=256, value=48, step=8, key="v5_cop_n")
    alpha = c2.selectbox("尾部概率 α（95% 即 α=0.05）", options=[0.05, 0.10], index=0, key="v5_cop_alpha")
    seed = c3.number_input("随机种子（CRN 共享）", min_value=0, max_value=9999, value=42, step=1, key="v5_cop_seed")

    use_custom = st.checkbox("启用自定义相关系数矩阵（默认关闭使用内置 adverse_tail 预设）", value=False, key="v5_cop_custom_toggle")
    preset_R = build_correlation_matrix("adverse_tail")
    pair_idx = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    pair_names = ["价差 × 循环预算", "价差 × 造价", "价差 × 折现偏移", "循环预算 × 造价", "循环预算 × 折现偏移", "造价 × 折现偏移"]
    custom_vals: list[float] = []
    if use_custom:
        st.markdown("调整第二方案（自定义 Copula）非对角相关系数，须保持矩阵正定：")
        cols_c = st.columns(3)
        for i, ((a_i, b_i), pname) in enumerate(zip(pair_idx, pair_names, strict=True)):
            with cols_c[i % 3]:
                v = st.number_input(
                    pname,
                    min_value=-0.95,
                    max_value=0.95,
                    value=float(round(preset_R[a_i, b_i], 2)),
                    step=0.05,
                    key=f"v5_cop_r_{a_i}_{b_i}",
                )
                custom_vals.append(float(v))

    options: dict[str, Any] = {
        "params": {"n_samples": int(n_samples), "alpha_tail": float(alpha), "seed": int(seed), "max_workers": 2},
    }
    if use_custom:
        mat = np.eye(4, dtype=float)
        for (a_i, b_i), v in zip(pair_idx, custom_vals, strict=True):
            mat[a_i, b_i] = mat[b_i, a_i] = v
        options["schemes"] = [["independent", "independent"], ["custom", mat.tolist()]]

    clicked = st.button("运行 Copula 尾部风险量化（每个样本真实重跑全生命周期 LP）", key="v5_cop_run_btn", type="primary")
    try:
        if use_custom:
            build_correlation_matrix("custom", options["schemes"][1][1])  # 提前校验正定性，不合法立刻中文报错
        if clicked:
            est_s = int(n_samples) * 2.2
            with st.spinner(f"正在运行两方案共 {int(n_samples) * 2} 条样本的全生命周期 LP（预计约 {est_s:.0f} 秒，2 核并行）..."):
                res, _ = _record_and_load("v5_cop_done", cfg_json, "copula", options, clicked=True)
        else:
            res, _ = _record_and_load("v5_cop_done", cfg_json, "copula", options, clicked=False)
    except ValueError as exc:
        st.error(f"相关矩阵或抽样参数未通过校验：{exc}")
        return

    if res is None:
        st.info(f"当前设定两方案共 {int(n_samples) * 2} 条 LP 样本（约 {int(n_samples) * 2.2} 秒）。点击上方按钮开始实跑；N=96 正式报告结果见 README。")
        return

    s = res.summary
    cd = res.comparison_df
    first_key = cd["方案键"].iloc[0]
    second_key = cd["方案键"].iloc[1] if len(cd) > 1 else first_key
    cvar_map = cd.set_index("方案键")["CVaR_95平均最差NPV(元)"].to_dict()
    neg_prob_map = cd.set_index("方案键")["NPV小于0概率"].to_dict()
    p5_map = cd.set_index("方案键")["P5分位NPV左尾门槛(元)"].to_dict()
    cvar_worsen = float(cvar_map.get(first_key, 0.0) - cvar_map.get(second_key, 0.0))

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("CVaR_95 恶化幅度（方案一−方案二）", f"{cvar_worsen / 1e4:+.2f} 万元")
    k2.metric("第二方案 P5 左尾门槛", f"{float(p5_map.get(second_key, 0.0)) / 1e4:.2f} 万元")
    k3.metric("NPV<0 概率（方案一 → 方案二）", f"{neg_prob_map.get(first_key, 0.0) * 100:.1f}% → {neg_prob_map.get(second_key, 0.0) * 100:.1f}%")
    k4.metric("边际分层最大误差", f"{s['max_marginal_stratification_error']:.2e}")

    st.caption("核心指标口径（详细公式见 README 方法节）：P5 左尾门槛为 NPV 线性插值分位数；CVaR_95 为最差 k=⌈αN⌉ 个样本的算术平均（离散 Expected Shortfall）。")
    st.plotly_chart(
        copula_tail_risk_figure(res, source_label=f"演示抽样区间与相关结构设定、N={n_samples}、α={alpha}（seed={seed}）重跑 LP｜模型估算，以实际运行为准"),
        width="stretch",
        theme=None,
    )
    show_cols = [
        "方案标签", "样本数N", "NPV均值(元)", "P5分位NPV左尾门槛(元)", "下行VaR_95相对均值(元)",
        "CVaR_95平均最差NPV(元)", "下行CVaR_95相对均值(元)", "CVaR尾部样本数k", "NPV小于0概率", "IRR低于折现率概率(含无解)",
    ]
    st.dataframe(
        format_display_df(cd[show_cols], pct_cols=("NPV小于0概率", "IRR低于折现率概率(含无解)"), nd2_cols=tuple(c for c in show_cols if "(元)" in c)),
        width="stretch",
    )
    with st.expander("查看尾部驱动归因与相关系数收敛核验"):
        st.dataframe(format_display_df(res.tail_drivers_df, nd4_cols=tuple(c for c in res.tail_drivers_df.columns if "均值" in c or "幅度" in c)), width="stretch")
        st.dataframe(format_display_df(res.correlation_df, nd4_cols=tuple(c for c in res.correlation_df.columns if "相关" in c or "Spearman" in c or "偏差" in c)), width="stretch")
    _csv_buttons("copula", v050_excel_tables("copula", res), limit=4)
    with st.expander("模型假设与边界"):
        for a in res.assumptions:
            st.markdown(f"- {a}")


def render_v050_decision_lab_tab(
    tabs,
    result: ProjectResult | None,
    is_stale: bool,
    financing_params: FinancingParams | None,
) -> None:
    """渲染第 10 顶层标签页（索引 9）。"""
    with tabs[9]:
        st.header("🛰️ 前沿市场、融资与尾部风险决策室（v0.5.0）")
        st.caption(
            "五大纯软件硬核模块：现货双结算+MPC · 多市场收益叠加 MILP · DSCR 偿债塑形与 L_max 反推 · 电芯增容寻优 · 高斯 Copula 尾部风险。"
            "全部与 CLI `spot` / `stacking` / `sculpting` / `augmentation` / `copula` 共用同一核心计算与参数中枢。"
        )
        if result is None or is_stale or cfg_is_invalid(result):
            st.warning("主配置当前无效或已过期，请先在「电价时段配置」「负荷与容量寻优」或侧边栏修正参数后再使用本页模块。")
            return

        cfg = result.config
        cfg_json = cfg.to_json()
        view = st.radio(
            "选择前沿分析模块",
            options=list(VIEW_OPTIONS),
            index=0,
            key="v5_view_selector",
            horizontal=True,
        )
        st.divider()
        if view == VIEW_OPTIONS[0]:
            _render_spot_panel(cfg, cfg_json)
            from .webapp_causal import render_causal_market_expander

            render_causal_market_expander()
        elif view == VIEW_OPTIONS[1]:
            _render_stacking_panel(cfg, cfg_json)
        elif view == VIEW_OPTIONS[2]:
            _render_sculpting_panel(cfg, cfg_json, financing_params)
        elif view == VIEW_OPTIONS[3]:
            _render_augmentation_panel(cfg, cfg_json)
        elif view == VIEW_OPTIONS[4]:
            _render_copula_panel(cfg, cfg_json)


def cfg_is_invalid(result: ProjectResult) -> bool:
    """防御性判断 result 是否为有效 ProjectResult 实例。"""
    return not isinstance(result, ProjectResult)


def collect_v050_export_tables(config_json: str) -> dict[str, pd.DataFrame]:
    """收集第 10 页已运行过且配置与当前主配置匹配的结果表（只读缓存，绝不触发新 LP）。"""
    tables: dict[str, pd.DataFrame] = {}
    for state_key in ("v5_spot_done", "v5_scl_done", "v5_stk_done", "v5_aug_done", "v5_cop_done"):
        saved = st.session_state.get(state_key)
        if not isinstance(saved, dict) or saved.get("config_json") != config_json:
            continue
        module = str(saved.get("module"))
        try:
            obj = _cached_v5_run(saved["config_json"], module, saved["options_json"])
            for name, df in v050_excel_tables(module, obj).items():
                if len(name) <= 31:
                    tables[name] = df
        except Exception:  # noqa: BLE001 - 导出页容错，不因扩展表失败阻断主报告下载
            continue
    return tables


__all__ = [
    "VIEW_OPTIONS",
    "render_v050_decision_lab_tab",
    "collect_v050_export_tables",
]
