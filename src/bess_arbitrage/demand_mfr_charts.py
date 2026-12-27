"""月度需量盾与 MFR 交割保全研究专属 Plotly 图表模块（图 68–70）。

设计规范：
1. 所有指标与曲线均来自传入的实跑结果字典（或冻结 JSON），不在绘图函数内硬编码任何性能结论；
2. 全中文标注、与图 63–66 一致的配色与中文字体回退；
3. 底部脚注固定注明合成/典型模板演示数据性质，明确“非特定企业实测负荷、模型指标以实际运行为准”。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from bess_arbitrage.snap_guard_charts import (
    _C_BLUE,
    _C_GOLD,
    _C_GRAY,
    _C_ORANGE,
    _C_PURPLE,
    _C_RED,
    _C_SKY,
    _C_TEAL,
    _finalize,
)

_FOOTER_DS = (
    "数据性质：典型工商业负荷模板与演示分时电价（演示数据，非特定企业实测负荷或官方核定电价）｜"
    "按需量计费与526号文折扣同 billing.py 口径对账｜模型指标以实际运行为准"
)
_FOOTER_MFR = (
    "数据性质：固定随机种子合成现货价格过程（演示数据，非历史实录出清电价）｜特定病理路径根因解剖与同种子严格配对｜模型指标以实际运行为准"
)

_MODE_COLOR = {
    "no_bess": _C_GRAY,
    "bess_unmanaged": _C_ORANGE,
    "bess_naive_demand": _C_SKY,
    "bess_lock_aware_demand": _C_TEAL,
}
_MODE_SHORT = {
    "no_bess": "无储能基线",
    "bess_unmanaged": "纯套利",
    "bess_naive_demand": "盲目削峰",
    "bess_lock_aware_demand": "锁死感知需量盾",
}
_TEMPLATE_CN = {
    "daytime_factory": "日间单班制造",
    "continuous_24h": "连续三班制造",
    "commercial_evening": "商业综合体",
}


def fig_demand_shield_three_templates(ds_doc: dict[str, Any]) -> go.Figure:
    """图 68：连续三班抬峰/削峰过程曲线 + 三负荷模板 4 模式月度总节省与最大需量对比。"""
    preset_order = ["continuous_24h", "daytime_factory", "commercial_evening"]
    present = [k for k in preset_order if k in ds_doc["by_preset"]]
    cont = ds_doc["by_preset"]["continuous_24h"]
    target_cap = float(cont["params_snapshot"]["target_cap_kw"])

    fig = make_subplots(
        rows=2,
        cols=2,
        row_heights=[0.46, 0.54],
        column_widths=[0.54, 0.46],
        specs=[[{"colspan": 2}, None], [{}, {}]],
        subplot_titles=(
            "① 连续三班制造第 1 天关口功率曲线（纯套利抬峰 vs 需量盾压峰）",
            "② 三类负荷模板月度总节省（相对无储能基线，元/月）",
            "③ 三类负荷模板月最大计费需量（kW，越低越省基本电费）",
        ),
        horizontal_spacing=0.11,
        vertical_spacing=0.19,
    )

    # 子图①：第 1 天 24h 关口功率曲线
    hours = np.arange(24)
    f0 = cont["daily_first_day_frames"]["no_bess"]
    fig.add_trace(
        go.Scatter(
            x=hours, y=f0["load_kw"], mode="lines+markers", name="企业原始负荷",
            line=dict(color="#333333", width=2.4, dash="dash"), marker=dict(size=5),
        ),
        row=1, col=1,
    )
    for mode in ("bess_unmanaged", "bess_naive_demand", "bess_lock_aware_demand"):
        fr = cont["daily_first_day_frames"][mode]
        fig.add_trace(
            go.Scatter(
                x=hours, y=fr["grid_kw"], mode="lines", name=_MODE_SHORT[mode],
                line=dict(color=_MODE_COLOR[mode], width=2.4),
            ),
            row=1, col=1,
        )
    fig.add_hline(
        y=target_cap, line_dash="dot", line_color=_C_RED, row=1, col=1,
        annotation_text=f"目标需量上限 {target_cap:.1f} kW", annotation_font_size=11,
    )

    # 子图②③：三模板对比
    modes = ["no_bess", "bess_unmanaged", "bess_naive_demand", "bess_lock_aware_demand"]
    for mode in modes:
        sav, pk, labels = [], [], []
        for pk_key in present:
            rows = {r["mode"]: r for r in ds_doc["by_preset"][pk_key]["summary_rows"]}
            labels.append(_TEMPLATE_CN.get(pk_key, pk_key))
            sav.append(float(rows[mode]["total_savings_vs_no_bess_yuan"]))
            pk.append(float(rows[mode]["peak_max_demand_kw"]))
        fig.add_trace(
            go.Bar(
                x=labels, y=sav, name=_MODE_SHORT[mode], legendgroup=mode, showlegend=False,
                marker_color=_MODE_COLOR[mode], text=[f"{v:,.0f}" for v in sav], textposition="outside", textfont_size=10,
            ),
            row=2, col=1,
        )
        fig.add_trace(
            go.Bar(
                x=labels, y=pk, name=_MODE_SHORT[mode], legendgroup=mode, showlegend=False,
                marker_color=_MODE_COLOR[mode], text=[f"{v:,.0f}" for v in pk], textposition="outside", textfont_size=10,
            ),
            row=2, col=2,
        )
    # 在底部补充一张模式图例说明（用不可见 marker 不行，直接通过顶部 legendgroup 关联前4条；首4条在 row1 已显示前4项）
    fig.update_xaxes(title_text="小时（h）", row=1, col=1)
    fig.update_yaxes(title_text="关口功率（kW）", row=1, col=1)
    fig.update_yaxes(title_text="月度总节省（元/月）", row=2, col=1)
    fig.update_yaxes(title_text="月最大需量（kW）", row=2, col=2)
    fig.update_layout(barmode="group", bargap=0.28, bargroupgap=0.08)

    _finalize(
        fig,
        "图 68｜月度最大需量电费盾：典型负荷抬峰病理、锁死感知机制与三类模板实跑对比",
        width=1360, height=1100, footer=_FOOTER_DS,
        margin_l=95, margin_r=65, margin_t=165, margin_b=265, legend_y_px=82.0, legend_size=12,
    )
    # 显式固定底部图例为单行水平排列，避免自动折行覆盖底行分类标签
    fig.update_layout(legend=dict(orientation="h", x=0.0, xanchor="left", y=-0.135, yanchor="top", font=dict(size=12)))
    return fig


def fig_mfr_root_cause_repair(mfr_case: dict[str, Any]) -> go.Figure:
    """图 69：12x 最差病理路径 seed=830034 的 SOC 越顶欠交割机理与 MFR 最小预放电修复对比。"""
    t0, t1 = int(mfr_case["window_start_h"]), int(mfr_case["window_end_h"])
    t_range = np.arange(t0, t1) - float(mfr_case["worst_day_start_h"])
    e_a = mfr_case["soc_base_window"]
    e_b = mfr_case["soc_mfr_window"]
    dn_a = mfr_case["daily_net_base"]
    dn_m = mfr_case["daily_net_mfr"]
    days = np.arange(1, len(dn_a) + 1)

    fig = make_subplots(
        rows=2, cols=1, row_heights=[0.52, 0.48],
        subplot_titles=(
            f"① 最差单日相邻时段 SOC 轨迹（t={t0}..{t1 - 1}h；横轴 0 点 = 第 {int(mfr_case['worst_day_start_h']) // 24 + 1} 个自然日开始）",
            "② 28 天逐日净收益严格配对（原策略最差单日谷底 vs MFR 预放电后）",
        ),
        vertical_spacing=0.2,
    )
    fig.add_trace(
        go.Scatter(x=t_range, y=e_a, mode="lines", name="原生 deliver_safe SOC",
                   line=dict(color=_C_BLUE, width=2.6)),
        row=1, col=1,
    )
    fig.add_trace(
        go.Scatter(x=t_range, y=e_b, mode="lines", name="MFR 调节后 SOC",
                   line=dict(color=_C_TEAL, width=2.6, dash="dot")),
        row=1, col=1,
    )
    fig.add_hline(y=900.0, line_dash="dash", line_color=_C_RED, row=1, col=1,
                  annotation_text="SOC 物理上限 900 kWh（满电无法消纳日前计划充电）", annotation_font_size=11)
    fig.add_vrect(x0=0, x1=24, fillcolor="rgba(201,64,64,0.06)", line_width=0, row=1, col=1)

    worst_d = int(np.argmin(dn_a)) + 1
    fig.add_trace(
        go.Bar(x=days, y=dn_a, name="原生 deliver_safe 日净收益", marker_color=_C_BLUE, opacity=0.78),
        row=2, col=1,
    )
    fig.add_trace(
        go.Bar(x=days, y=dn_m, name="MFR 交割保全日净收益", marker_color=_C_TEAL, opacity=0.85),
        row=2, col=1,
    )
    fig.add_vline(x=worst_d, line_dash="dash", line_color=_C_RED, row=2, col=1)

    fig.update_xaxes(title_text="相对最差自然日 0 点的小时偏移（小时；0 至 24 为该最差自然日）", row=1, col=1)
    fig.update_yaxes(title_text="内部剩余电量 SOC（kWh）", row=1, col=1)
    fig.update_xaxes(title_text="自然日序号（天）", dtick=2, row=2, col=1)
    fig.update_yaxes(title_text="当日净收益（元/日）", row=2, col=1)
    fig.update_layout(barmode="group", bargap=0.2)

    _finalize(
        fig,
        f"图 69｜MFR 最小必要预放电机理实证：最差路径根因（种子 {mfr_case['seed']}，12x 波动）与修复对账",
        width=1320, height=980, footer=_FOOTER_MFR,
        margin_l=105, margin_r=65, margin_t=160, margin_b=165, legend_y_px=80.0, legend_size=12,
    )
    return fig


def fig_blind_study_v2_n192(blind: dict[str, Any]) -> go.Figure:
    """图 70：N=192 全新种子独立盲测 8x/12x 风险收益象限与配对均值差 CI95 森林图。"""
    labels_map = {
        "passive_da": "被动日前基线",
        "parb_snap": "PARB-SNAP 风控MPC",
        "deliver_safe": "DELIVER-Safe",
        "deliver_boost": "DELIVER-Boost",
        "deliver_safe_mfr": "Safe + MFR 预放电",
    }
    colors = {
        "passive_da": _C_GRAY,
        "parb_snap": _C_PURPLE,
        "deliver_safe": _C_BLUE,
        "deliver_boost": _C_ORANGE,
        "deliver_safe_mfr": _C_TEAL,
    }
    tiers = [k for k in ("8x", "12x") if k in blind["stress_ladder"]]
    fig = make_subplots(
        rows=2,
        cols=max(1, len(tiers)),
        row_heights=[0.55, 0.45],
        subplot_titles=tuple(
            [f"① {t} 波动档风险—收益象限（横轴日均收益 / 纵轴 b5% 尾部均值）" for t in tiers]
            + ["② 各策略相对 PARB-SNAP 的路径日均差值与 Bootstrap 95% CI"]
        ),
        vertical_spacing=0.2,
    )
    for j, t_name in enumerate(tiers, start=1):
        st = blind["stress_ladder"][t_name]["strategies"]
        for lb, stats in st.items():
            fig.add_trace(
                go.Scatter(
                    x=[stats["pooled_mean_yuan_per_day"]], y=[stats["pooled_b5pct_yuan"]],
                    mode="markers+text", name=labels_map.get(lb, lb), legendgroup=lb,
                    marker=dict(size=15, color=colors.get(lb, _C_GOLD), line=dict(color="white", width=1.5)),
                    text=[labels_map.get(lb, lb)], textposition=("bottom center" if lb in ("deliver_safe_mfr", "parb_snap") else "top center"), textfont_size=11,
                    showlegend=(j == 1),
                ),
                row=1, col=j,
            )
        fig.update_xaxes(title_text="合并日均净收益（元/日）", range=[820, 1100] if t_name == "12x" else [800, 935], row=1, col=j)
        fig.update_yaxes(title_text="尾部最差 5% 日均值 b5%（元/日）", row=1, col=j)

    # 森林图：相对 parb_snap 的配对日均差 CI（以 12x 档为主；若只有 8x 则用第一档）
    main_tier = "12x" if "12x" in tiers else tiers[0]
    pc = blind["stress_ladder"][main_tier]["paired_comparisons"]["vs_parb_snap"]
    y_labels = []
    for lb, row_p in pc.items():
        y_labels.append(labels_map.get(lb, lb))
        mid = float(row_p["paired_mean_diff_yuan_per_day"])
        lo = float(row_p["paired_mean_diff_ci95_low"])
        hi = float(row_p["paired_mean_diff_ci95_high"])
        sig = bool(row_p["mean_diff_significant_95pct"])
        fig.add_trace(
            go.Scatter(
                x=[mid], y=[labels_map.get(lb, lb)], mode="markers",
                error_x=dict(type="data", symmetric=False, array=[hi - mid], arrayminus=[mid - lo], thickness=2, width=6),
                marker=dict(size=11, color=_C_RED if sig else _C_BLUE, symbol="square"),
                showlegend=False,
                text=[f"{mid:+.1f} 元/日 (95%CI: {lo:+.1f} ~ {hi:+.1f})"],
                hovertemplate="%{text}<extra></extra>",
            ),
            row=2, col=1,
        )
    fig.add_vline(x=0.0, line_dash="dash", line_color="#444", row=2, col=1)
    fig.update_xaxes(title_text=f"{main_tier} 档路径日均收益差相对 PARB-SNAP（元/日；红方块=95% CI 不跨 0）", row=2, col=1)

    n_paths = int(blind["stress_ladder"][tiers[0]]["n_paths"])
    _finalize(
        fig,
        f"图 70｜4 倍样本独立盲测（N={n_paths} 条全新种子路径 × 28 天，种子区间与开发集零重叠）风险—收益与配对显著性",
        width=1380, height=1040, footer=_FOOTER_MFR,
        margin_l=155, margin_r=70, margin_t=165, margin_b=175, legend_y_px=86.0, legend_size=11,
    )
    return fig
