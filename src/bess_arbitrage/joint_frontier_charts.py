"""联合风险预算寻优与价差稳健性专属图表（图 76–79）。

数据纪律：全部坐标、柱高与标注直接读取实跑冻结 `docs/joint_frontier_study.json`，不手填性能指标；
不使用会压柱的浮在绘图区副注，物理不可达/未压峰/已压峰用固定色板区分并在图例明示。
"""

from __future__ import annotations

from typing import Any

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from bess_arbitrage.snap_guard_charts import (
    _C_BLUE,
    _C_GOLD,
    _C_GRAY,
    _C_ORANGE,
    _C_SKY,
    _C_TEAL,
    _finalize,
)

_FOOTER_OOS = (
    "数据性质：固定随机种子合成现货价格过程（演示数据）｜样本内种子 970000..970015，盲测全新种子 980000..980031（零重叠）｜模型指标以实际运行为准"
)
_FOOTER_DM = (
    "数据性质：典型工商业负荷模板与演示分时电价（演示数据）｜需量单价 42 元/(kW·月) 演示参数、未启用 526 九折｜可达基准为无储能滑差最大需量｜模型指标以实际运行为准"
)


def fig_is_budget_premium_plane(doc: dict[str, Any]) -> go.Figure:
    """图 76：样本内现货参数候选的欠交割横向对比（条末同时标注相对 Safe 日均保费）。"""
    isdoc = doc["in_sample_selection_frozen"]
    order = ["safe", "mfr_v1", "v2_l12_d2", "v2_l18_d2", "v2_l12_d0", "v2_l12_d10", "v2_l8_d5", "v2_l6_d2"]
    short_name = {
        "safe": "原生 Safe", "mfr_v1": "MFR v1", "v2_l12_d2": "v2 默认(L12/D2)", "v2_l18_d2": "v2 长前瞻(L18/D2)",
        "v2_l12_d0": "v2 零死区(L12/D0)", "v2_l12_d10": "v2 宽死区(L12/D10)", "v2_l8_d5": "v2 中(L8/D5)", "v2_l6_d2": "v2 短前瞻(L6/D2)",
    }
    vols = ["8.0", "12.0"]
    fig = make_subplots(rows=1, cols=2, subplot_titles=("8x 波动档：欠交割与保费标注", "12x 波动档：欠交割与保费标注"), horizontal_spacing=0.28)
    for col_idx, vk in enumerate(vols, start=1):
        rows = {r["key"]: r for r in isdoc["is_summary_table_by_vol"][vk]}
        ys = [short_name[k] for k in reversed(order)]
        sfs = [rows[k]["mean_charge_shortfall_kwh"] for k in reversed(order)]
        prems = [rows["safe"]["mean_daily_yuan"] - rows[k]["mean_daily_yuan"] for k in reversed(order)]
        cols = [_C_GRAY if k == "safe" else (_C_GOLD if k == "mfr_v1" else (_C_BLUE if k == "v2_l12_d2" else _C_TEAL)) for k in reversed(order)]
        texts = [f"{sf:.0f} kWh｜保费 {pr:.1f} 元/日" for sf, pr in zip(sfs, prems, strict=True)]
        fig.add_trace(go.Bar(y=ys, x=sfs, orientation="h", marker_color=cols, text=texts, textposition="outside", textfont=dict(size=11), showlegend=False), row=1, col=col_idx)
        fig.update_xaxes(title_text="日前充电欠交割（kWh/28天，越短越好）", range=[0, max(sfs) * 1.58], row=1, col=col_idx)
    _finalize(fig, f"图 76｜样本内现货候选欠交割与日均保费全景（N={isdoc['is_n_paths']} 路径×{isdoc['days_per_path']} 天）：12x 档全部 v2 保费超 25 元/日，呈明显准入门槛",
              1640, 780, _FOOTER_OOS, margin_l=195, margin_r=60, margin_t=165, margin_b=165)
    return fig


def fig_oos_selected_vs_default(doc: dict[str, Any]) -> go.Figure:
    """图 77：全新样本外盲测中基线、MFR v1、默认 v2 与样本内选出的零死区 v2 对比。"""
    oos = doc["out_of_sample_blind"]
    keys = ["safe", "mfr_v1", "v2_l12_d2", "v2_l12_d0"]
    labels = ["原生 Safe", "MFR v1", "默认 v2 (死区2)", "样本内选出零死区 (死区0)"]
    cols = [_C_GRAY, _C_GOLD, _C_BLUE, _C_TEAL]
    vols = ["8.0", "12.0"]
    fig = make_subplots(rows=1, cols=2, subplot_titles=("跨路径日均收益（元/日）", "日均充电欠交割（kWh/28天，越低越好）"), horizontal_spacing=0.1)
    for k, lab, c in zip(keys, labels, cols, strict=True):
        y1 = [oos["by_vol"][v]["strategies"][k]["cross_path_mean_daily_yuan"] for v in vols]
        y2 = [oos["by_vol"][v]["strategies"][k]["mean_da_charge_shortfall_kwh"] for v in vols]
        fig.add_trace(go.Bar(name=lab, x=["8x 波动", "12x 波动"], y=y1, marker_color=c, text=[f"{v:.2f}" for v in y1], textposition="outside"), row=1, col=1)
        fig.add_trace(go.Bar(name=lab, x=["8x 波动", "12x 波动"], y=y2, marker_color=c, showlegend=False, text=[f"{v:.1f}" for v in y2], textposition="outside"), row=1, col=2)
    fig.update_layout(bargap=0.28)
    fig.update_yaxes(title_text="元/日", range=[0, 1080], row=1, col=1)
    fig.update_yaxes(title_text="kWh / 28天", range=[0, 3450], row=1, col=2)
    _finalize(fig, f"图 77｜样本外盲测（全新种子 {oos['seed_start']}..{oos['seed_end']}，N={oos['n_paths']}×{oos['days_per_path']} 天）：微调死区收益极小，默认参数处平坦高效区",
              1520, 760, _FOOTER_OOS, margin_t=165, margin_b=175)
    return fig


def fig_spread_multiplier_robustness(doc: dict[str, Any]) -> go.Figure:
    """图 78：价差倍率 m∈{0.7, 1.0, 1.4} 下 v2 的日均保费与欠交割压降率稳健性。"""
    sp = doc["spread_robustness"]
    ms = [f"{m}" for m in sp["spread_multipliers"]]
    xs = [f"价差×{m}" for m in ms]
    premiums = [sp["by_multiplier"][m]["v2_default_daily_premium_vs_safe_yuan"] for m in ms]
    reduct = [sp["by_multiplier"][m]["strategies"]["v2_l12_d2"]["shortfall_reduction_vs_safe_pct"] for m in ms]
    fig = make_subplots(rows=1, cols=2, subplot_titles=("默认 v2 日均保费（相对 Safe 收益让渡，元/日）", "默认 v2 充电欠交割压降率（相对 Safe，%）"), horizontal_spacing=0.12)
    fig.add_trace(go.Bar(x=xs, y=premiums, marker_color=_C_ORANGE, text=[f"{v:.2f} 元" for v in premiums], textposition="outside", showlegend=False), row=1, col=1)
    fig.add_trace(go.Bar(x=xs, y=reduct, marker_color=_C_TEAL, text=[f"{v:.1f}%" for v in reduct], textposition="outside", showlegend=False), row=1, col=2)
    fig.update_layout(bargap=0.45)
    fig.update_yaxes(title_text="元/日（保费）", range=[0, max(premiums) * 1.32], row=1, col=1)
    fig.update_yaxes(title_text="欠交割压降率（%）", range=[0, 100], row=1, col=2)
    _finalize(fig, f"图 78｜峰谷价差重塑下的参数稳健性（12x 波动，全新种子 {sp['seed_start']}..{sp['seed_end']}，N={sp['n_paths']}）：价差拉宽保费上升、压降率稳定在近 60%–70%",
              1520, 760, _FOOTER_OOS, margin_t=170, margin_b=175)
    return fig


def fig_demand_reachability_bars(doc: dict[str, Any]) -> go.Figure:
    """图 79：三模板需量目标比例扫描——物理可达性、是否实际压峰与月节省。"""
    dm = doc["demand_reachability_selection"]["by_preset"]
    presets = [("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")]
    fig = make_subplots(rows=1, cols=3, subplot_titles=[cn for _, cn in presets], horizontal_spacing=0.09)
    for ci, (pk, _) in enumerate(presets, start=1):
        d = dm[pk]
        xs = [f"{r['ratio']:.2f}" for r in d["ratio_simulation_details"]]
        saves = [r["lock_aware_savings_yuan"] for r in d["ratio_simulation_details"]]
        reach_set = set(d["reachability"]["reachable_ratios"])
        cols = []
        for r in d["ratio_simulation_details"]:
            if r["ratio"] not in reach_set:
                cols.append(_C_ORANGE)  # 物理不可达
            elif r["peak_reduced_below_no_bess"]:
                cols.append(_C_TEAL)  # 可达且实测压下峰值
            else:
                cols.append(_C_SKY)  # 可达但未压下峰值
        for label, color, show in (("物理不可达", _C_ORANGE, ci == 1), ("可达且实测压低峰值", _C_TEAL, ci == 1), ("可达但未压低峰值", _C_SKY, ci == 1)):
            fig.add_trace(go.Bar(x=[None], y=[None], marker_color=color, name=label, showlegend=show), row=1, col=ci)
        fig.add_trace(go.Bar(x=xs, y=saves, marker_color=cols, showlegend=False, text=[f"{v:,.0f}" for v in saves], textposition="outside", textfont=dict(size=10)), row=1, col=ci)
        maxs = max(saves)
        fig.update_xaxes(title_text="目标比例 r（柱顶数字：月节省 元）", row=1, col=ci)
        fig.update_yaxes(title_text="月度总节省（元）" if ci == 1 else "", range=[0, maxs * 1.25], row=1, col=ci)
    fig.update_layout(bargap=0.35)
    _finalize(fig, "图 79｜需量目标比例三层诊断：物理可达集、实际锁死压峰结果与月度总节省（柱色区分状态）",
              1620, 780, _FOOTER_DM, margin_t=165, margin_b=175)
    return fig
