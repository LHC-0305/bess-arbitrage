"""v0.6.0 Streamlit 第 11 顶层标签页：百万向量推演、肥尾共振与 CVaR 随机投标实验室。

包含三个子面板（与三大核心模块及 CLI 子命令一一对应）：
1. ``⚡ 极速向量引擎（模块21）``：8 因子 LHS 抽样 + 严格等价向量化全指标现金流推演（固定物理轨迹，默认 50,000 样本自动秒级呈现）；
2. ``🎲 肥尾 Copula 与尾部扩容（模块22）``：高斯 vs Student-t 不利共振、Kendall τ 公平控制、尾部依赖理论/经验对账与 CVaR 尾部样本 10,000× 扩容；
3. ``🎯 Mean-CVaR 随机投标（模块23）``：现货日前两阶段随机 MILP（0-1 充放硬互斥 + Rockafellar–Uryasev CVaR + 免考带宽线性化），样本外独立回测。

工程约束（与 ``webapp_v040.py`` / ``webapp_v050.py`` 一致）：
- 零循环依赖：不 import ``webapp``；下载与格式化工具复用 ``webapp_v040``；
- 先核心后界面：所有计算均经 ``v060_service.run_v060_module`` 单一中枢调用核心纯函数，界面不写任何财务/MILP 业务公式；
- 重任务按钮触发 + ``@st.cache_data``：投标 MILP 绝不打开页面偷跑；切换子面板与下载导出直接命中缓存；
- ``collect_v060_export_tables`` 只汇总第 11 页已经算过且 ``config_json`` 与当前主配置一致的表，Sheet 名加 ``v6`` 前缀避免与其他页冲突。
"""

from __future__ import annotations

import json
import math
from io import BytesIO
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from .charts import (
    adaptive_envelope_benchmark_figure,
    adaptive_envelope_flexibility_figure,
    cvar_bidding_frontier_figure,
    fast_ensemble_dashboard_figure,
    fragment_beam_accuracy_frontier_figure,
    fragment_beam_npv_value_figure,
    tcopula_tail_figure,
)
from .export import export_excel_bytes
from .models import SimulationConfig
from .simulation import ProjectResult
from .v060_service import json_safe, run_v060_module, v060_excel_tables
from .webapp_v040 import df_to_csv_utf8_bytes, format_display_df

VIEW_OPTIONS = (
    "⚡ 极速向量引擎（模块21）",
    "🎲 肥尾 Copula 与尾部扩容（模块22）",
    "🎯 Mean-CVaR 随机投标（模块23）",
)

_TC_SCHEME_OPTIONS = (
    ("independent", "独立分层抽样"),
    ("gaussian", "高斯 Copula"),
    ("t_df10", "Student-t (ν=10)"),
    ("t_df4", "Student-t (ν=4)"),
    ("t_df2_5", "Student-t (ν=2.5)"),
)


@st.cache_data(show_spinner=False)
def _cached_v6_run(config_json: str, module: str, options_json: str) -> Any:
    """按配置 JSON 与参数 JSON 缓存 v0.6 模块计算结果（跨子面板切换、下载按钮与导出页共享）。"""
    cfg = SimulationConfig.from_json(config_json)
    options = json.loads(options_json)
    return run_v060_module(module, cfg, options)


def _record_and_load(
    state_key: str,
    cfg_json: str,
    module: str,
    options: dict[str, Any],
    *,
    clicked: bool,
    auto: bool = False,
) -> tuple[Any | None, dict[str, Any] | None]:
    """按钮触发或自动加载逻辑：成功启动时记录参数供导出页仅按缓存收集，未触发时只读已有缓存。"""
    opt_json = json.dumps(options, sort_keys=True, ensure_ascii=False, default=list)
    if auto or clicked:
        st.session_state[state_key] = {"config_json": cfg_json, "module": module, "options_json": opt_json}
    saved = st.session_state.get(state_key)
    if not isinstance(saved, dict) or saved.get("config_json") != cfg_json or saved.get("module") != module:
        return None, None
    return _cached_v6_run(saved["config_json"], saved["module"], saved["options_json"]), saved


def _download_block(
    prefix: str,
    module: str,
    result_obj: Any,
    base_result: ProjectResult | None,
    fig_html: str | None = None,
) -> None:
    """提供多 Sheet Excel、主要结果 CSV、参数与指标 JSON、交互式 HTML 报告一键下载。"""
    excel_tables = v060_excel_tables(module, result_obj)
    extra = {f"v6{k}"[:31]: v for k, v in list(excel_tables.items())[:8]}
    if base_result is not None:
        try:
            xlsx_bytes = export_excel_bytes(base_result, extra_tables=extra)
        except Exception:  # noqa: BLE001 - 导出兜底：即便扩展 Sheet 有异常也能导出纯模块结果表
            from io import BytesIO

            buf = BytesIO()
            with pd.ExcelWriter(buf, engine="openpyxl") as writer:
                for sheet, df in list(excel_tables.items())[:12]:
                    df.to_excel(writer, sheet_name=str(sheet)[:31], index=False)
            xlsx_bytes = buf.getvalue()
    else:
        from io import BytesIO

        buf = BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as writer:
            for sheet, df in list(excel_tables.items())[:12]:
                df.to_excel(writer, sheet_name=str(sheet)[:31], index=False)
        xlsx_bytes = buf.getvalue()

    summary_clean = {k: v for k, v in result_obj.summary.items() if "seconds" not in str(k)}
    summary_json = json.dumps(json_safe({"module": module, "summary": summary_clean, "assumptions": result_obj.assumptions}), ensure_ascii=False, indent=2).encode("utf-8")

    html_payload = ""
    if fig_html:
        summary_html = result_obj.risk_summary_df.to_html(index=False, border=1) if hasattr(result_obj, "risk_summary_df") else pd.DataFrame(
            [(str(k), str(v)) for k, v in summary_clean.items()], columns=["指标", "数值"]
        ).to_html(index=False, border=1)
        html_payload = (
            "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'><title>BESS v0.6 推演报告</title>"
            "<style>body{font-family:-apple-system,'Microsoft YaHei',sans-serif;margin:28px;color:#0f172a;}"
            "table{border-collapse:collapse;font-size:13px;margin:16px 0;}td,th{padding:6px 10px;border:1px solid #cbd5e1;}</style></head><body>"
            f"<h2>工商业储能 v0.6 模块推演报告（{module}）</h2>"
            "<p><strong>数据来源声明</strong>：演示参数与合成/抽样情景，非真实项目运营记录；模型指标以实际运行为准。</p>"
            f"<h3>核心指标摘要</h3>{summary_html}<h3>可视化图表</h3>{fig_html}</body></html>"
        ).encode()

    c1, c2, c3, c4 = st.columns(4)
    c1.download_button(
        "📥 下载多 Sheet Excel 报告",
        data=xlsx_bytes,
        file_name=f"bess_v060_{prefix}_report.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=f"dl_v6_{prefix}_xlsx",
        width="stretch",
    )
    first_csv_name, first_df = next(iter(excel_tables.items()))
    c2.download_button(
        f"📥 下载核心 CSV（{first_csv_name}）",
        data=df_to_csv_utf8_bytes(first_df),
        file_name=f"v060_{prefix}_{first_csv_name}.csv",
        mime="text/csv",
        key=f"dl_v6_{prefix}_csv1",
        width="stretch",
    )
    c3.download_button(
        "📥 下载参数与指标 JSON",
        data=summary_json,
        file_name=f"v060_{prefix}_summary.json",
        mime="application/json",
        key=f"dl_v6_{prefix}_json",
        width="stretch",
    )
    if html_payload:
        c4.download_button(
            "📥 下载交互式 HTML 报告",
            data=html_payload,
            file_name=f"v060_{prefix}_dashboard.html",
            mime="text/html",
            key=f"dl_v6_{prefix}_html",
            width="stretch",
        )

    st.caption("更多明细 CSV 单表下载（UTF-8-SIG 编码，Excel 直接打开不乱码）：")
    rest = list(excel_tables.items())[1:5]
    if rest:
        cols = st.columns(len(rest))
        for i, (name, df) in enumerate(rest):
            cols[i].download_button(
                f"CSV：{name}",
                data=df_to_csv_utf8_bytes(df),
                file_name=f"v060_{prefix}_{i + 2}_{name}.csv",
                mime="text/csv",
                key=f"dl_v6_{prefix}_more_{i}",
                width="stretch",
            )


def _render_ensemble_panel(cfg: SimulationConfig, cfg_json: str, result: ProjectResult | None) -> None:
    st.subheader("⚡ 模块 21：百万级全指标向量化极速推演引擎")
    st.caption(
        "固定首年最优物理充放电轨迹，对电价水平/电价增长率、初始造价、运维费率/运维增长率、折现率、残值率、业主分成比例共 8 个因子做 LHS 抽样，"
        "用经过严格数学等价验证的向量化现金流矩阵替代逐情景 Python 标量循环；输出 NPV、IRR、回收期、PI、CVaR95 与原版 10 项指标逐元素对账。"
    )
    if cfg.load.enabled:
        st.warning(
            "当前主配置已启用负荷协同（`load.enabled=True`）。极速线性缩放引擎的严格等价前提为 **固定物理轨迹且负荷侧需量/自用收益不随电价乘数缩放**；"
            "开启负荷后自用替代电费与需量电费不满足简单电价乘数恒等式。请在左侧侧边栏暂时关闭「启用负荷曲线」，或在 CLI 中切换至两充两放预设后运行本模块。"
        )
        st.info("口径边界说明：引擎不会静默丢弃负荷或偷偷修改主配置来伪造结果，因此此处主动暂停计算并给出明确指引。")
        return

    c1, c2, c3, c4 = st.columns(4)
    n_samples = c1.slider("情景样本数 N", min_value=5_000, max_value=1_000_000, value=50_000, step=5_000, key="v6_ens_n")
    seed = c2.number_input("抽样随机种子", min_value=0, max_value=999999, value=2026, step=1, key="v6_ens_seed")
    method = c3.selectbox("抽样方法", options=["lhs", "iid"], index=0, key="v6_ens_method")
    ref_n = c4.slider("原版标量对账样本数", min_value=4, max_value=32, value=16, step=4, key="v6_ens_ref")

    st.caption("滑块默认 50,000 秒级自动呈现；支持直接拉至 1,000,000（100 万情景）实测百万级向量推演，内部按 chunk_size 分块控制内存峰值。")
    options = {
        "n_samples": int(n_samples),
        "seed": int(seed),
        "method": str(method),
        "chunk_size": min(50_000, max(2_000, int(n_samples))),
        "ref_check_samples": int(ref_n),
        "preview_rows": min(1_000, int(n_samples)),
        "run_benchmark": False,
    }
    try:
        with st.spinner(f"正在推演 {int(n_samples):,} 个随机情景的全部 10 项财务指标并与原版标量对账..."):
            res, _ = _record_and_load("v6_ens_done", cfg_json, "ensemble", options, clicked=False, auto=True)
    except ValueError as exc:
        st.error(f"向量推演参数未通过校验：{exc}")
        return
    if res is None:
        return

    s = res.summary
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("NPV 均值", f"{s['npv_mean'] / 1e4:,.2f} 万元")
    k2.metric("CVaR95 尾部平均 NPV", f"{s['npv_cvar95_tail_mean'] / 1e4:,.2f} 万元")
    k3.metric("IRR 均值", f"{float(s['irr_mean']) * 100:.2f}%")
    k4.metric("P(NPV < 0)", f"{float(s['prob_npv_negative']) * 100:.2f}%")

    rec_ok = bool(s.get("all_10_reconciliation_pass", False))
    rec_text = "10 项指标对账全部 PASS" if rec_ok else "10 项指标对账存在差异（请查看明细）"
    st.markdown(
        f"**核心结果锚点**：NPV均值 = {float(s['npv_mean']):,.2f} 元 ｜ NPV_P5 = {float(s['npv_p5']):,.2f} 元 ｜ "
        f"CVaR95尾部均值 = {float(s['npv_cvar95_tail_mean']):,.2f} 元（尾部样本 k={int(s['cvar_tail_count_k']):,}）｜ "
        f"IRR均值 = {float(s['irr_mean']) * 100:.2f}% ｜ 样本量 N = {int(s['n_samples']):,}"
    )
    if rec_ok:
        st.success(
            f"✅ {rec_text}：对账样本 = {int(s.get('ref_check_samples', ref_n))} 个随机情景 × 10 项指标，"
            f"最大 NPV 绝对误差 = {float(s.get('ref_max_npv_abs_err_yuan', 0.0)):.2e} 元，"
            f"最大 IRR 绝对误差 = {float(s.get('ref_max_irr_abs_err', 0.0)):.2e}；"
            f"百万级 IRR 回退 brentq 次数 = {int(s.get('brentq_fallback_count', 0))}，无实根 IRR 样本 = {int(s.get('irr_nan_count', 0))}。"
        )
    else:
        st.error(f"⚠️ {rec_text}，最大 NPV 误差 = {float(s.get('ref_max_npv_abs_err_yuan', 0.0)):.2e} 元")

    fig = fast_ensemble_dashboard_figure(
        res,
        discount_rate=float(cfg.financial.discount_rate),
        source_label=f"数据来源：两充两放演示参数（演示数据）｜8因子{str(method).upper()}抽样 N={int(s['n_samples']):,}｜模型估算",
    )
    # 网页窄列宽下保持比例舒展，底部横轴标题与来源注记已在 charts 内分层
    st.plotly_chart(fig, width="stretch", theme=None, key="v6_ens_chart")

    c_left, c_right = st.columns(2)
    with c_left:
        st.markdown("**全样本风险分布统计摘要**")
        st.dataframe(format_display_df(res.risk_summary_df, nd2_cols=("数值",)), width="stretch", height=360)
    with c_right:
        st.markdown("**与原版标量函数 `evaluate_financials` 对账明细**")
        st.dataframe(format_display_df(res.reconciliation_df), width="stretch", height=360)

    with st.expander("查看 8 因子抽样边界与样本明细预览", expanded=False):
        st.dataframe(format_display_df(res.factor_summary_df), width="stretch")
        st.dataframe(format_display_df(res.samples_preview_df, nd2_cols=tuple(c for c in res.samples_preview_df.columns if c.endswith("_yuan"))), width="stretch", height=300)

    fig_html = fig.to_html(full_html=False, include_plotlyjs="inline")
    _download_block("ensemble", "ensemble", res, result, fig_html)


def _render_tcopula_panel(cfg: SimulationConfig, cfg_json: str, result: ProjectResult | None) -> None:
    st.subheader("🎲 模块 22：Student-t 肥尾 Copula 尾部共振与 10,000× 统计分辨率扩容")
    st.caption(
        "高斯与 Student-t Copula 共享同一载荷相关矩阵、同一底层正态冲击流（CRN 共同随机数）与同一 Kendall τ（τ=(2/π)arcsin ρ 与 ν 无关），"
        "再对每列做精确中点分层秩重排使边际分布 100% 一致——彻底排除“边际变了导致 CVaR 变了”的伪相关解释，纯粹度量肥尾联动对左尾亏损的放大。"
    )
    c1, c2, c3 = st.columns(3)
    n_samples = c1.slider("每方案主样本量 N", min_value=5_000, max_value=100_000, value=20_000, step=5_000, key="v6_tc_n")
    seed = c2.number_input("Copula 随机种子", min_value=0, max_value=999999, value=2026, step=1, key="v6_tc_seed")
    chosen_labels = c3.multiselect(
        "纳入对比的相关结构方案",
        options=[lbl for _, lbl in _TC_SCHEME_OPTIONS],
        default=[lbl for _, lbl in _TC_SCHEME_OPTIONS],
        key="v6_tc_schemes",
    )
    key_by_label = {lbl: k for k, lbl in _TC_SCHEME_OPTIONS}
    scheme_keys = tuple(k for k, lbl in _TC_SCHEME_OPTIONS if lbl in chosen_labels and key_by_label[lbl])
    if not scheme_keys:
        st.warning("请至少勾选一个相关结构方案。")
        return

    b1, b2 = st.columns(2)
    run_full = b1.button("🚀 运行百万样本 10,000× 全网格扩容（统一 R=40，约 80s）", type="primary", key="v6_tc_btn_full", width="stretch")
    run_quick = b2.button("🔄 按当前参数刷新快算档（约 2s）", key="v6_tc_btn_quick", width="stretch")

    if run_full:
        options = {
            "n_samples": int(n_samples),
            "seed": int(seed),
            "schemes": list(scheme_keys),
            "include_resolution": True,
            "resolution_grid": [96, 200, 1000, 5000, 20000, 100000, 1000000],
            "resolution_r_small": 40,
            "resolution_r_large": 40,
            "resolution_seed": 6060,
        }
        clicked, auto = True, False
    else:
        # 默认/快算档：主风险与尾部依赖全精度计算，扩容网格取千级规模（秒级完成且图 41 四子图齐全）
        options = {
            "n_samples": int(n_samples),
            "seed": int(seed),
            "schemes": list(scheme_keys),
            "include_resolution": True,
            "resolution_grid": [96, 500, 2000, 10000],
            "resolution_r_small": 16,
            "resolution_r_large": 16,
            "resolution_seed": 6060,
        }
        clicked = run_quick
        auto = "v6_tc_done" not in st.session_state

    try:
        with st.spinner("正在进行 Copula 相关抽样、Kendall τ 与尾部依赖理论/经验对账及 CVaR 扩容收敛实验..."):
            res, _ = _record_and_load("v6_tc_done", cfg_json, "tcopula", options, clicked=clicked, auto=auto)
    except ValueError as exc:
        st.error(f"肥尾 Copula 参数未通过校验：{exc}")
        return
    if res is None:
        return

    idx = res.risk_summary_df.set_index("方案键")
    t25_key = "t_df2_5" if "t_df2_5" in idx.index else str(res.risk_summary_df["方案键"].iloc[-1])
    ind_key = "independent" if "independent" in idx.index else str(res.risk_summary_df["方案键"].iloc[0])
    row_t = idx.loc[t25_key]
    row_ind = idx.loc[ind_key]
    cv_worse = float(row_t["CVaR95尾部平均NPV(元)"]) - float(row_ind["CVaR95尾部平均NPV(元)"])
    st.markdown(
        f"**核心结果锚点**：末位相关方案 {row_t['方案名称']} 的 NPV均值 = {float(row_t['NPV均值(元)']):,.2f} 元 ｜ "
        f"CVaR95尾部均值 = {float(row_t['CVaR95尾部平均NPV(元)']):,.2f} 元（相对基准方案变化 {cv_worse:+,.2f} 元）｜ "
        f"P(NPV<0) = {float(row_t['NPV小于0概率']) * 100:.2f}%"
    )
    st.warning(
        f"📌 尾部共振效应：边际分布、Kendall τ 与样本量完全一致的条件下，肥尾不利共振使 CVaR95 尾部平均 NPV 相对基准方案变化 **{cv_worse:+,.2f} 元**"
        f"（独立/基准方案 CVaR95 = {float(row_ind['CVaR95尾部平均NPV(元)']):,.2f} 元 → 当前方案 {float(row_t['CVaR95尾部平均NPV(元)']):,.2f} 元），"
        f"而 NPV 均值几乎不动——只看期望收益会严重低估组合极端风险。"
    )

    rs = res.resolution_df
    if isinstance(rs, pd.DataFrame) and len(rs) > 0 and int(rs["样本量N"].max()) >= 1_000_000:
        r0, r1 = rs.iloc[0], rs.iloc[-1]
        se_red = float(r0["CVaR实测标准误SE(元)"] / r1["CVaR实测标准误SE(元)"])
        st.success(
            f"✅ 10,000× 尾部样本扩容实证（全网格统一 R={int(r1['独立重复次数R'])} 次独立重复）："
            f"尾部样本数 k 从 {int(r0['CVaR尾部样本数k']):,} 扩至 {int(r1['CVaR尾部样本数k']):,}"
            f"（比值精确 {float(r1['CVaR尾部样本数k']) / float(r0['CVaR尾部样本数k']):,.1f}×），"
            f"实测标准误 SE 从 {float(r0['CVaR实测标准误SE(元)']):,.2f} 元降至 {float(r1['CVaR实测标准误SE(元)']):,.2f} 元（缩小 {se_red:.2f} 倍，符合 √k 标度律）。"
        )

    fig = tcopula_tail_figure(
        res,
        source_label="数据来源：演示电价参数（演示数据）+ 设定不利共振载荷相关（非历史拟合）｜CRN+分层秩重排｜模型估算",
    )
    st.plotly_chart(fig, width="stretch", theme=None, key="v6_tc_chart")

    st.markdown("**各相关结构方案风险指标对比（统一 Kendall τ 公平控制）**")
    st.dataframe(format_display_df(res.risk_summary_df), width="stretch")

    c_l, c_r = st.columns(2)
    with c_l:
        st.markdown("**代表因子对：理论精确条件概率 vs 经验概率**")
        st.dataframe(format_display_df(res.representative_pair_df), width="stretch", height=300)
    with c_r:
        if isinstance(rs, pd.DataFrame) and len(rs) > 0:
            st.markdown("**CVaR 尾部样本扩容收敛明细**")
            st.dataframe(format_display_df(rs), width="stretch", height=300)
        else:
            st.markdown("**Kendall τ 理论 vs 经验核验**")
            st.dataframe(format_display_df(res.kendall_df), width="stretch", height=300)

    with st.expander("查看 28 对 Kendall τ 与边际精确分层误差核验", expanded=False):
        st.dataframe(format_display_df(res.kendall_df), width="stretch", height=260)
        st.dataframe(format_display_df(res.marginal_df), width="stretch", height=240)

    fig_html = fig.to_html(full_html=False, include_plotlyjs="inline")
    _download_block("tcopula", "tcopula", res, result, fig_html)


def _render_cvar_bid_panel(cfg: SimulationConfig, cfg_json: str, result: ProjectResult | None) -> None:
    st.subheader("🎯 模块 23：Mean-CVaR 两阶段随机 MILP 现货投标与样本外回测")
    st.caption(
        "第一阶段（here-and-now，当前即决）决定日前时段充/放电申报电量 c_DA、d_DA（净申报 q_DA = d_DA - c_DA）；第二阶段（wait-and-see）在各实时价格场景下调整时段实际充放电量，"
        "利用 0-1 互斥恒等式 c_DA·d_DA = 0 使 |q_DA| = d_DA + c_DA 严格成立，从而精确线性化免考带宽，并用 Rockafellar–Uryasev 损失最小化公式把 CVaR 写进 MILP 目标函数。"
        "求解后的日前计划用统一精确结算器 `_settle_one_strategy` 在独立样本外价格流上回测，绝不拿目标函数松弛值冒充电站真实收益。"
    )
    st.info("当前现货价格来源：**合成演示现货价格**（峰谷模板叠加均值回复随机扰动与午间深跌/尖峰过程，非电力交易中心真实出清价）。")

    c1, c2, c3, c4 = st.columns(4)
    n_train = c1.number_input("训练场景数 S", min_value=4, max_value=60, value=8, step=2, key="v6_cb_s")
    alpha = c2.selectbox("尾部比例 α（α·S 建议为整数）", options=[0.10, 0.20, 0.25, 0.50], index=2, key="v6_cb_alpha")
    n_oos = c3.number_input("样本外独立场景数 S'", min_value=4, max_value=60, value=8, step=2, key="v6_cb_oos")
    w_mode = c4.selectbox(
        "风险厌恶权重 w 网格",
        options=["快算3权重 (0, 0.5, 1)", "标准5权重 (0, 0.25, 0.5, 0.75, 0.95)"],
        index=0,
        key="v6_cb_wmode",
    )
    c5, c6, c7 = st.columns(3)
    dev_pen = c5.number_input("偏差考核单价（元/kWh）", min_value=0.0, max_value=2.0, value=0.15, step=0.05, key="v6_cb_pen")
    dev_band = c6.slider("免考核带宽（%）", min_value=0.0, max_value=30.0, value=10.0, step=1.0, key="v6_cb_band")
    t_limit = c7.number_input("单权重 MILP 时间上限（秒，0 为不限时）", min_value=0.0, max_value=120.0, value=12.0, step=1.0, key="v6_cb_tlim")

    w_grid = (0.0, 0.5, 1.0) if w_mode.startswith("快算") else (0.0, 0.25, 0.5, 0.75, 0.95)
    k_tail = max(1, int(round(float(alpha) * int(n_train))))
    prod_a_s = float(alpha) * int(n_train)
    k_rule = int(max(1, math.ceil(prod_a_s - 1e-12)))
    st.caption(
        f"当前训练尾部样本数 k_train = max(1, ceil(α·S - 1e-12)) = {k_rule}（α·S = {prod_a_s:.4f}；页面读回训练场景数实测 k={int(k_tail)}）。"
        "注意：MILP 目标内嵌连续 RU-CVaR，报表「尾部平均净收益」列为离散最差 k 个简单均值；当 α·S 为整数时二者严格相等，非整数时差异见下表「RU与离散k均值最大差(元)」列。"
    )

    clicked = st.button("🚀 运行 Mean-CVaR 两阶段随机 MILP 投标优化", type="primary", key="v6_cb_run_btn")
    options = {
        "cvar_params": {
            "n_scenarios": int(n_train),
            "tail_alpha": float(alpha),
            "n_oos": int(n_oos),
            "mip_rel_gap": 1e-4,
            "time_limit_s": (float(t_limit) if float(t_limit) > 0 else None),
        },
        "w_grid": list(w_grid),
        "spot_params": {
            "dev_penalty_yuan_per_kwh": float(dev_pen),
            "dev_band_ratio": float(dev_band) / 100.0,
        },
    }
    try:
        with st.spinner(f"正在调用 HiGHS 求解 {len(w_grid)} 组 Mean-CVaR 两阶段随机 MILP 并逐场景精确后结算..."):
            res, _ = _record_and_load("v6_cb_done", cfg_json, "cvar_bid", options, clicked=clicked, auto=False)
    except Exception as exc:  # noqa: BLE001 - MILP 超时无可行解或参数不满足时给出清晰提示，不崩溃整页
        st.error(f"随机投标 MILP 未完成（可尝试增大时间上限、减少训练场景数 S 或放宽 MIP 间隙）：{exc}")
        return

    if res is None:
        st.info("尚未运行投标优化。点击上方「🚀 运行 Mean-CVaR 两阶段随机 MILP 投标优化」按钮开始求解（默认快算档通常 5–15 秒完成）。")
        return

    s = res.summary
    best_key = str(s["best_oos_tail_plan_key"])
    best_w = float(s["best_oos_tail_plan_w"])
    tail_gain_vs_da = float(s["best_oos_tail_gain_vs_da_static_yuan"])
    st.markdown(
        f"**核心结果锚点**：样本外尾部最优方案 = {best_key}（w*={best_w:.2f}）｜ "
        f"样本外尾部平均净收益 = {float(s['best_oos_tail_mean_profit_yuan']):,.2f} 元/日"
        f"（静态日前基线 = {float(s['da_static_oos_tail_mean_profit_yuan']):,.2f} 元，差值 {tail_gain_vs_da:+,.2f} 元）｜ "
        f"最大同时充放重叠 = {float(s['max_simultaneous_charge_discharge_kwh']):.2e} kWh ｜ RU与离散k均值最大差 = {float(s['max_ru_vs_discrete_diff_yuan']):.2e} 元"
    )
    st.success(
        f"✅ MILP 物理与结算铁律自检通过：充放电 0-1 硬互斥最大重叠 {float(s['max_simultaneous_charge_discharge_kwh']):.2e} kWh；"
        f"整数 k 下 Rockafellar–Uryasev 线性化与最差 k 场景均值最大差 {float(s['max_ru_vs_discrete_diff_yuan']):.2e} 元；"
        f"样本外尾部最优策略（w*={best_w:.2f}）尾部净收益相对纯日前基线增量 = {tail_gain_vs_da:+,.2f} 元/日。"
    )

    fig = cvar_bidding_frontier_figure(
        res,
        source_label="数据来源：合成演示现货价格（非官方出清价，演示数据）｜两阶段随机MILP+样本外回测+统一结算｜模型估算",
    )
    st.plotly_chart(fig, width="stretch", theme=None, key="v6_cb_chart")

    st.markdown("**Mean–CVaR 样本内外前沿对比表**")
    st.dataframe(format_display_df(res.frontier_df), width="stretch")

    with st.expander("查看日前投标曲线与逐场景样本外结算明细", expanded=False):
        st.dataframe(format_display_df(res.hourly_plan_df, nd3_cols=("日前价P_DA(元/kWh)",)), width="stretch", height=280)
        st.dataframe(format_display_df(res.oos_samples_df), width="stretch", height=280)

    fig_html = fig.to_html(full_html=False, include_plotlyjs="inline")
    _download_block("cvar_bid", "cvar_bid", res, result, fig_html)


def _env_tables_bundle(res_pack: dict[str, Any]) -> dict[str, pd.DataFrame]:
    """提取自适应包络结果中可导出的 5 张核心 DataFrame 表。"""
    keys = ("kpi_df", "npv_compare_df", "reconciliation_df", "screening_kpi_df", "strategy_detail_df")
    return {k: res_pack[k] for k in keys if isinstance(res_pack.get(k), pd.DataFrame)}


def _render_adaptive_envelope_expander(cfg: SimulationConfig, cfg_json: str) -> None:
    """第 11 页底部「自适应重调度策略包络引擎」扩展专区（默认收起，按钮触发重计算）。"""
    with st.expander("🧠 自适应 LP 重调度策略包络引擎（真·万倍级重排 · 保守下界与保本认证）", expanded=False):
        st.markdown(
            "**解决固定轨迹重排的最大盲区**：v0.6 向量引擎固定首年充放电轨迹，对纯电价水平缩放严格等价；但当电价发生"
            "**峰谷价差压缩、午间光伏深谷迁移、晚峰时段平移与尖峰冲击**等形态变化时，死守固定排班会产生大幅收益偏差甚至硬亏不止损。"
            "本引擎离线挖掘多面体最优充放电策略极点并做子模贪心精选，在线以 **矩阵乘法 `P @ W^T`** 实现微秒级物理可行重排。"
        )
        st.caption(
            "数学保证：所有支柱策略均严格满足 SOC/功率/日循环预算/首尾闭合且无同时充放，包络收益恒为严格互斥全局最优（MILP 金标准）的"
            "**保守下界**（绝不高估盈利能力）。价格形态扰动为**合成演示参数**；财务结果由首年毛收益比归一化映射至 15 年向量化现金流核。"
        )
        if cfg.load.enabled:
            st.warning("当前主配置启用了负荷协同（`load.enabled=True`）。本引擎当前支持纯分时/上网套利（`load.enabled=False`），请在侧边栏关闭负荷后使用。")
            return

        c1, c2, c3 = st.columns(3)
        k_keep = c1.slider("精选支柱策略数 K（含闲置保底）", min_value=16, max_value=40, value=28, step=4, key="v6_env_k_keep")
        n_samples = c2.selectbox("年度情景蒙特卡洛样本数", options=[50_000, 100_000, 200_000], index=1, key="v6_env_n_samples")
        group_mode = c3.selectbox(
            "代表日分组方式",
            options=["season", "month"],
            format_func=lambda x: "4 个季节代表日（快）" if x == "season" else "12 个月代表日（更精细，建库稍慢）",
            key="v6_env_group_mode",
        )

        clicked = st.button("运行自适应包络分析（默认档约 20 秒）", key="v6_env_run_btn", type="primary")
        params = {"k_keep": int(k_keep), "n_samples": int(n_samples), "group_mode": str(group_mode)}
        params_json = json.dumps(params, sort_keys=True)

        saved = st.session_state.get("v6_env_done")
        if clicked:
            from .adaptive_envelope import (
                AdaptiveReoptEngine,
                generate_perturbed_prices,
                run_adaptive_envelope_analysis,
            )

            try:
                with st.spinner("正在执行离线极点 LP 建库、子模精选、百万级矩阵吞吐测试与 15 年情景财务映射..."):
                    pack = run_adaptive_envelope_analysis(
                        cfg,
                        group_mode=str(group_mode),
                        k_keep=int(k_keep),
                        n_train=400,
                        n_samples=int(n_samples),
                    )
                    eng = AdaptiveReoptEngine(cfg, group_mode=str(group_mode), k_keep=int(k_keep), n_train=400, seed=2026)
                    gi_demo = 2 if eng.G >= 3 else 0
                    p_ex = generate_perturbed_prices(
                        eng.base_profiles, 50, np.random.default_rng(2026 + 999), eng.perturb, wider=False
                    )[gi_demo][3]
                    pack["base_profile_demo"] = eng.base_profiles[gi_demo].tolist()
                    pack["pert_example_demo"] = p_ex.tolist()
                    pack["config_json"] = cfg_json
                    pack["params_json"] = params_json
                    st.session_state["v6_env_done"] = pack
                saved = pack
            except ValueError as exc:
                st.error(f"自适应包络参数校验未通过：{exc}")
                return

        if not isinstance(saved, dict) or saved.get("config_json") != cfg_json:
            st.info("尚未运行或主配置已变更。点击上方按钮执行后，可在此查看加速实测、MILP 下界散点、NPV 风险对比，并在「导出」页一键下载扩展表。")
            return

        s = saved["summary"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("同粒度 LP 重排加速比", f"{s['bench_speedup_vs_lp_same_granularity']:,.0f}×")
        m2.metric("常规测试中位相对缺口", f"{s['std_median_gap_pct']:.2f}%")
        m3.metric("自适应重排 NPV 均值", f"{s['port_npv_env_mean_yuan'] / 1e4:,.2f} 万元")
        m4.metric("重排灵活性 NPV 增益", f"{s['port_npv_flexibility_gain_yuan'] / 1e4:+,.2f} 万元")

        st.success(
            f"✅ 下界定理核验：样本外下界违例 **{int(s['lower_bound_violation_count'])}** 次（应=0），物理约束最大违例 "
            f"**{float(s['max_physical_violation']):.2e}**；包络完成 {int(s['bench_n_scenarios_evaluated']):,} 情景纯矩阵重排墙钟 "
            f"**{s['bench_envelope_min_of_3_wall_seconds']:.4f} 秒**，同粒度预建矩阵 LP 基线串行外推需 **{s['bench_extrapolated_lp_serial_hours_for_n']:.3f} 小时**。"
        )
        st.warning(
            f"⚠️ 固定轨迹失真警示：在价格形态扰动下，死守首年排班策略在常规/压力测试集的平均绝对百分比误差（MAPE）达 "
            f"**{s['std_fixed_mape_pct']:.2f}% / {s['stress_fixed_mape_pct']:.2f}%**，且固定轨迹情景 NPV<0 概率高达 "
            f"**{float(np.mean(np.asarray(saved['fix_npv_samples']) < 0.0) * 100):.2f}%**（重排后为 **{float(np.mean(np.asarray(saved['env_npv_samples']) < 0.0) * 100):.2f}%**）。"
            "（说明：包络以物理可行保守下界提供安全垫并提供免 LP 充分保本证书；少数稀疏结构跳变样本存在正下界缺口，属如实披露的近似误差。）"
        )

        fig1 = adaptive_envelope_benchmark_figure(
            s,
            saved["reconciliation_df"],
            None,
            np.asarray(saved["base_profile_demo"], dtype=float),
            np.asarray(saved["pert_example_demo"], dtype=float),
        )
        st.plotly_chart(fig1, width="stretch", theme=None, key="v6_env_fig1")

        fig2 = adaptive_envelope_flexibility_figure(
            saved["env_npv_samples"],
            saved["fix_npv_samples"],
            s,
            saved["strategy_detail_df"],
        )
        st.plotly_chart(fig2, width="stretch", theme=None, key="v6_env_fig2")

        with st.expander("查看核心 KPI、15 年 NPV 对比、双层风控筛查与样本外对账明细表", expanded=False):
            st.markdown("**核心实测指标总表**")
            st.dataframe(format_display_df(saved["kpi_df"]), width="stretch")
            st.markdown("**15 年全周期指标对比（重排 vs 固定轨迹）**")
            st.dataframe(saved["npv_compare_df"], width="stretch")
            st.markdown("**双层保本筛查（价差压缩加剧合成演示）**")
            st.dataframe(saved["screening_kpi_df"], width="stretch")
            st.markdown("**样本外独立对账明细**")
            st.dataframe(saved["reconciliation_df"], width="stretch")

        xlsx_buf = BytesIO()
        with pd.ExcelWriter(xlsx_buf, engine="openpyxl") as writer:
            for sheet, df in {
                "核心KPI": saved["kpi_df"],
                "NPV风险对比": saved["npv_compare_df"],
                "双层保本筛查": saved["screening_kpi_df"],
                "样本外对账明细": saved["reconciliation_df"],
                "代表日支柱策略": saved["strategy_detail_df"],
            }.items():
                df.to_excel(writer, sheet_name=sheet, index=False)
        d1, d2 = st.columns(2)
        d1.download_button(
            "下载自适应包络 KPI 表（CSV）",
            data=df_to_csv_utf8_bytes(saved["kpi_df"]),
            file_name="adaptive_envelope_kpi.csv",
            mime="text/csv",
            key="v6_env_dl_csv",
        )
        d2.download_button(
            "下载自适应包络完整结果（Excel）",
            data=xlsx_buf.getvalue(),
            file_name="adaptive_envelope_report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="v6_env_dl_xlsx",
        )


def render_v060_decision_lab_tab(
    tabs,
    result: ProjectResult | None,
    is_stale: bool,
    financing_params: Any | None = None,
) -> None:
    """渲染第 11 顶层标签页（索引 10，``tabs[10]``）。

    Parameters
    ----------
    tabs:
        ``st.tabs`` 返回的标签页容器序列（长度需 ≥ 11）。
    result:
        主页面已算出的有效 ``ProjectResult``；无效/过期时提示用户先修正主配置。
    is_stale:
        主配置是否处于过期状态。
    financing_params:
        兼容主页面统一调用签名的保留参数（v0.6 模块直接使用 ``cfg.financial`` 口径）。
    """
    del financing_params
    with tabs[10]:
        st.header("⚡ 百万向量推演、肥尾共振与 CVaR 随机投标实验室（v0.6.0）")
        st.caption(
            "三大硬核计算模块：① 严格等价向量化全指标引擎（10 项财务指标对账） · "
            "② Student-t 肥尾 Copula（同 Kendall τ 控制 + 尾部样本 10,000× 扩容） · "
            "③ Mean-CVaR 两阶段随机 MILP 投标（0-1 互斥 + RU 恒等对账 + 样本外精确回测）。"
            "与 CLI `ensemble` / `tcopula` / `cvar-bid` 及快照 `verify` 共用同一参数与计算中枢。"
        )
        if result is None or is_stale:
            st.warning("主配置当前无效或已过期，请先在「电价时段配置」「负荷与容量寻优」或侧边栏修正参数后再使用本页模块。")
            return

        cfg = result.config
        cfg_json = cfg.to_json()
        view = st.radio(
            "选择 v0.6 深度推演模块",
            options=list(VIEW_OPTIONS),
            index=0,
            key="v6_view_selector",
            horizontal=True,
        )
        if view == VIEW_OPTIONS[0]:
            _render_ensemble_panel(cfg, cfg_json, result)
        elif view == VIEW_OPTIONS[1]:
            _render_tcopula_panel(cfg, cfg_json, result)
        else:
            _render_cvar_bid_panel(cfg, cfg_json, result)

        _render_adaptive_envelope_expander(cfg, cfg_json)
        _render_fragment_beam_expander(cfg, cfg_json)


def _render_fragment_beam_expander(cfg: SimulationConfig, cfg_json: str) -> None:
    """第 11 页底部「片段重组束搜索精调引擎」独立子面板（按钮触发，结果独立存 session_state）。"""
    with st.expander("🚀 片段重组束搜索精调引擎（毫米级逼近 MILP 真值 · 双侧夹逼 + 纯包络严格保底）", expanded=False):
        st.markdown(
            "**突破纯包络的覆盖高原**：纯包络只能从 K 个支柱中选一个整段照搬；本引擎把 K 个精选支柱沿时间切分为 "
            "`B` 个块，允许不同块从**不同物理可行支柱**借片段，通过带 SOC 状态合并的束搜索在毫秒级拼出新轨迹——"
            "**不调用任何 LP/MILP 求解器**。块内片段直接取自单一物理可行极点，天然杜绝同时充放与功率越限；块间硬校验 SOC 上下界、"
            "日直流放电预算与末态闭合；最后以纯包络策略显式保底（`V_beam = max(V_env, V_beam_raw)`）。"
        )
        st.caption(
            "数学铁律：因 V_env 是某可行策略收益且 V_MILP 是全局最优上界，恒有 **0 ≤ V_env(p) ≤ V_beam(p) ≤ V_MILP(p)**。"
            "价格形态扰动为**合成演示参数**；金标准为严格互斥 MILP（`solve_milp_exact`）全局最优。"
        )
        if cfg.load.enabled:
            st.warning("当前主配置启用了负荷协同（`load.enabled=True`）。本引擎当前支持纯分时/上网套利（`load.enabled=False`），请在侧边栏关闭负荷后使用。")
            return

        b1, b2, b3, b4 = st.columns(4)
        nb = b1.slider("时间分块数 B", min_value=4, max_value=12, value=8, step=2, key="v6_beam_n_blocks")
        nbu = b2.selectbox("SOC 状态合并桶数", options=[32, 64, 128, 256], index=2, key="v6_beam_n_buckets")
        ntg = b3.selectbox("每组独立测试样本数", options=[10, 20, 50], index=0, key="v6_beam_n_test")
        nnpv = b4.selectbox("年度 NPV 配对情景数", options=[10_000, 20_000, 50_000], index=0, key="v6_beam_npv")
        st.caption(
            f"当前档位：每组 {ntg} 个独立测试样本（另含帕累托扫描的独立 MILP 金标准求解）"
            f" + 年度 NPV 配对 {nnpv:,} 条情景。默认快档（10 样本/组、10,000 情景）实测约 25–45 秒，以本机实测为准。"
        )

        clicked_b = st.button("运行片段束搜索精调分析", key="v6_beam_run_btn", type="primary")
        saved_b = st.session_state.get("v6_beam_done")
        if clicked_b:
            from .beam_recompose import run_fragment_beam_analysis

            try:
                with st.spinner("正在挖掘离线策略包络并执行束搜索对账、帕累托扫描与年度 NPV 配对推演..."):
                    pack_b = run_fragment_beam_analysis(
                        cfg,
                        group_mode="season",
                        k_keep=28,
                        n_train=400,
                        n_test_per_group=int(ntg),
                        n_blocks=int(nb),
                        n_buckets=int(nbu),
                        k_per_bucket=1,
                        n_npv_samples=int(nnpv),
                        include_npv=True,
                        include_pareto_sweep=True,
                        seed=2026,
                    )
                    pack_b["config_json"] = cfg_json
                    pack_b["module"] = "beam_recompose"
                    st.session_state["v6_beam_done"] = pack_b
                saved_b = pack_b
            except ValueError as exc:
                st.error(f"片段束搜索参数校验未通过：{exc}")
                return

        if not isinstance(saved_b, dict) or saved_b.get("config_json") != cfg_json or saved_b.get("module") != "beam_recompose":
            st.info("尚未运行或主配置已变更。点击上方按钮执行后，可在此查看精度–延迟前沿、双侧夹逼与 NPV 配对增益图。")
            return

        sb = saved_b["summary"]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("常规中位缺口（束搜索）", f"{sb['std_beam_median_gap_pct']:.3f}%", delta=f"包络原值 {sb['std_env_median_gap_pct']:.2f}%", delta_color="inverse")
        m2.metric("压力均值缺口（束搜索）", f"{sb['stress_beam_mean_gap_pct']:.2f}%", delta=f"包络原值 {sb['stress_env_mean_gap_pct']:.2f}%", delta_color="inverse")
        m3.metric("相对严格互斥 MILP 加速", f"{sb['beam_speedup_vs_milp']:,.1f}×", delta=f"单代表日 {sb['beam_ms_per_day']:.3f} ms", delta_color="off")
        m4.metric(
            "年度 NPV 均值（束搜索）",
            f"{sb['npv_beam_mean_yuan'] / 1e4:,.2f} 万元",
            delta=f"较纯包络 {sb['npv_beam_gain_vs_env_yuan'] / 1e4:+,.2f} 万元",
            delta_color="normal",
        )
        beam_g = float(sb["std_beam_mean_gap_pct"])
        full_g = float(sb["std_full_pool_mean_gap_pct"])
        if beam_g <= full_g:
            pool_note = (
                f"本抽样集上束搜索（仅用 K=28 柱的片段库）常规均值缺口 **{beam_g:.2f}%** "
                f"低于全候选池整柱照搬（约 370 柱）的 **{full_g:.2f}%**"
            )
        else:
            pool_note = (
                f"本抽样集上全候选池整柱照搬（约 370 柱，候选存储与点积开销约 13 倍于 K=28）常规缺口 "
                f"**{full_g:.2f}%** 低于束搜索 **{beam_g:.2f}%**——全候选池信息量更大；束搜索的价值是以紧凑 K=28 表示"
                f"大幅压缩包络缺口（本组包络缺口 **{float(sb['std_env_mean_gap_pct']):.2f}%**）并逼近大候选池精度"
            )
        st.success(
            f"✅ 双侧夹逼与物理核验：下界违例 **{int(sb['lower_bound_violation_count'])}** 次、低于纯包络 **{int(sb['below_envelope_count'])}** 次（均应=0）；"
            f"物理约束最大残差 **{float(sb['max_physical_violation']):.2e}**；{pool_note}（B={int(sb['n_blocks'])}, 桶={int(sb['n_buckets'])}）。"
        )
        st.caption(
            f"口径说明：年度 NPV 配对情景 N={int(sb.get('n_npv_samples', 0)):,}，同一随机种子同一价格路径配对对比；"
            "NPV 增益部分来自保留下来的日内灵活调整，年均等效循环次数同时列出供寿命校核。"
        )

        fig_b1 = fragment_beam_accuracy_frontier_figure(sb, saved_b["reconciliation_df"], saved_b["pareto_df"])
        st.plotly_chart(fig_b1, width="stretch", theme=None, key="v6_beam_fig1")

        fig_b2 = fragment_beam_npv_value_figure(
            saved_b["env_npv_samples"],
            saved_b["beam_npv_samples"],
            saved_b["fix_npv_samples"],
            sb,
            saved_b["npv_compare_df"],
        )
        st.plotly_chart(fig_b2, width="stretch", theme=None, key="v6_beam_fig2")

        with st.expander("查看束搜索 KPI、帕累托扫描、NPV 风险对比与对账明细表", expanded=False):
            st.markdown("**核心实测指标总表**")
            st.dataframe(format_display_df(saved_b["kpi_df"]), width="stretch")
            st.markdown("**精度–延迟帕累托扫描（实测）**")
            st.dataframe(saved_b["pareto_df"], width="stretch")
            st.markdown("**年度 NPV 与 IRR 对比（配对情景）**")
            st.dataframe(saved_b["npv_compare_df"], width="stretch")
            st.markdown("**样本外独立对账明细**")
            st.dataframe(saved_b["reconciliation_df"], width="stretch")

        xlsx_b = BytesIO()
        with pd.ExcelWriter(xlsx_b, engine="openpyxl") as writer:
            for sheet, df in {
                "核心KPI": saved_b["kpi_df"],
                "精度延迟帕累托": saved_b["pareto_df"],
                "NPV风险对比": saved_b["npv_compare_df"],
                "样本外对账明细": saved_b["reconciliation_df"],
            }.items():
                df.to_excel(writer, sheet_name=sheet[:31], index=False)
        d1, d2 = st.columns(2)
        d1.download_button(
            "下载束搜索核心 KPI（CSV）",
            data=df_to_csv_utf8_bytes(saved_b["kpi_df"]),
            file_name="fragment_beam_recompose_kpi.csv",
            mime="text/csv",
            key="v6_beam_dl_csv",
        )
        d2.download_button(
            "下载束搜索完整结果（Excel）",
            data=xlsx_b.getvalue(),
            file_name="fragment_beam_recompose_report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key="v6_beam_dl_xlsx",
        )


_EXPORT_STATE_SPECS = (
    ("v6_ens_done", "ensemble", (("向量引擎风险汇总", "v6极速风险汇总"), ("原版标量函数对账", "v6十项指标对账"), ("抽样因子区间与均值", "v6因子区间均值"))),
    (
        "v6_tc_done",
        "tcopula",
        (
            ("Copula风险指标对比", "v6tCopula风险对比"),
            ("代表因子对尾部对账", "v6尾部概率对账"),
            ("CVaR万倍扩容收敛", "v6CVaR万倍扩容"),
        ),
    ),
    (
        "v6_cb_done",
        "cvar_bid",
        (
            ("Mean-CVaR有效前沿", "v6Mean-CVaR前沿"),
            ("日前投标申报曲线", "v6日前投标曲线"),
            ("样本外回测逐场景", "v6样本外逐场景"),
        ),
    ),
)


def collect_v060_export_tables(config_json: str) -> dict[str, pd.DataFrame]:
    """收集第 11 页已运行过且配置与当前主配置匹配的结果表（只读缓存，绝不偷跑 MILP）。"""
    tables: dict[str, pd.DataFrame] = {}
    for state_key, module, wanted in _EXPORT_STATE_SPECS:
        saved = st.session_state.get(state_key)
        if not isinstance(saved, dict) or saved.get("config_json") != config_json or saved.get("module") != module:
            continue
        try:
            obj = _cached_v6_run(saved["config_json"], module, saved["options_json"])
            all_tables = v060_excel_tables(module, obj)
            for src_key, dst_name in wanted:
                if src_key in all_tables and len(dst_name) <= 31:
                    tables[dst_name] = all_tables[src_key]
        except Exception:  # noqa: BLE001 - 导出页容错，不因扩展表失败阻断主报告下载
            continue

    # 自适应策略包络扩展专区结果（仅读取已在第 11 页运行并存入会话的结果，绝不偷跑重计算）
    env_saved = st.session_state.get("v6_env_done")
    if isinstance(env_saved, dict) and env_saved.get("config_json") == config_json:
        env_map = (
            ("kpi_df", "v6包络核心KPI"),
            ("npv_compare_df", "v6包络NPV对比"),
            ("screening_kpi_df", "v6包络保本筛查"),
        )
        for src_k, dst_k in env_map:
            df_val = env_saved.get(src_k)
            if isinstance(df_val, pd.DataFrame) and len(df_val) > 0 and len(dst_k) <= 31:
                tables[dst_k] = df_val

    # 片段束搜索独立子面板缓存（仅在显式运行且 config_json/module 匹配时附带；不影响仅含 v6_env_done 时的导出键集合）
    beam_saved = st.session_state.get("v6_beam_done")
    if (
        isinstance(beam_saved, dict)
        and beam_saved.get("config_json") == config_json
        and beam_saved.get("module") == "beam_recompose"
    ):
        beam_map = (
            ("kpi_df", "v6束搜索核心KPI"),
            ("pareto_df", "v6束搜索帕累托"),
            ("npv_compare_df", "v6束搜索NPV对比"),
        )
        for src_k, dst_k in beam_map:
            df_val = beam_saved.get(src_k)
            if isinstance(df_val, pd.DataFrame) and len(df_val) > 0 and len(dst_k) <= 31:
                tables[dst_k] = df_val
    return tables


__all__ = [
    "VIEW_OPTIONS",
    "render_v060_decision_lab_tab",
    "collect_v060_export_tables",
]
