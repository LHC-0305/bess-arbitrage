"""MFR-Econ v2 有效前沿与全知需量 LP 基准专属图表（图 72–74）。

数据纪律：所有坐标、标注数字、CI 均直接读取实跑冻结 JSON，不在绘图函数内编造任何性能指标；
统一中文标注与 `_finalize` 版式，底注明确合成/演示数据性质与“模型指标以实际运行为准”。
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
    _C_RED,
    _C_SKY,
    _C_TEAL,
    _finalize,
)

_FOOTER_MFR_E = (
    "数据性质：固定随机种子合成现货价格过程（演示数据，非历史实录电价）｜独立样本外全新种子与既往开发/盲测集零重叠｜模型指标以实际运行为准"
)
_FOOTER_ORACLE = (
    "数据性质：典型工商业负荷模板与演示分时电价（演示数据）｜需量单价 42 元/(kW·月) 为演示参数、未勾选 526 九折｜全知 LP 为理想信息上界非实盘承诺"
)


def fig_mfr_econ_frontier(doc: dict[str, Any]) -> go.Figure:
    """图 72：MFR-Econ 风险-收益与日前充电欠交割双维前沿（Safe / v1 / MFR-Econ v2）。"""
    blind = doc["mfr_econ_blind"]
    labels = ["原生 DELIVER-Safe", "MFR v1（均匀预放）", "MFR-Econ v2（精确包络）"]
    colors = [_C_GRAY, _C_SKY, _C_TEAL]
    keys = ["safe", "mfr_v1", "mfr_econ_v2"]
    vols = list(blind["by_vol"].keys())

    fig = make_subplots(
        rows=1, cols=3,
        subplot_titles=("跨路径日均收益（元/日）", "合并最差单日收益（元）", "路径日均充电欠交割电量（kWh/路径）"),
        horizontal_spacing=0.08,
    )
    for skey, lab, col in zip(keys, labels, colors, strict=True):
        m_means = [blind["by_vol"][vk][skey]["cross_path_mean_daily_yuan"] for vk in vols]
        mins = [blind["by_vol"][vk][skey]["pooled_min_daily_yuan"] for vk in vols]
        shorts = [blind["by_vol"][vk][skey]["mean_da_charge_shortfall_kwh"] for vk in vols]
        fig.add_trace(
            go.Bar(name=lab, x=[f"{vk} 波动" for vk in vols], y=m_means, marker_color=col, showlegend=True,
                   text=[f"{v:.1f}" for v in m_means], textposition="outside"),
            row=1, col=1,
        )
        fig.add_trace(
            go.Bar(name=lab, x=[f"{vk} 波动" for vk in vols], y=mins, marker_color=col, showlegend=False,
                   text=[f"{v:.0f}" for v in mins], textposition="outside"),
            row=1, col=2,
        )
        fig.add_trace(
            go.Bar(name=lab, x=[f"{vk} 波动" for vk in vols], y=shorts, marker_color=col, showlegend=False,
                   text=[f"{v:.0f}" for v in shorts], textposition="outside"),
            row=1, col=3,
        )
    fig.update_layout(barmode="group", bargap=0.36)
    fig.update_traces(textfont_size=11)
    fig.update_yaxes(title_text="元/日", range=[0, 1120], row=1, col=1)
    fig.update_yaxes(title_text="元（最差单谷值，越负越差）", range=[-4050, 320], zeroline=True, row=1, col=2)
    fig.update_yaxes(title_text="kWh（越低欠交割越少）", row=1, col=3)
    _finalize(
        fig,
        title=f"图 72｜MFR-Econ v2 交割保全与左尾地板前沿（独立盲测 N={blind['n_paths']} 路径×{blind['days_per_path']} 天）",
        width=1520,
        height=740,
        footer=_FOOTER_MFR_E,
        margin_b=170,
    )
    return fig


def fig_mfr_econ_min_day_floor(doc: dict[str, Any]) -> go.Figure:
    """图 73：各路径最差单日收益箱线对比（揭示 v2 的“下限地板抬升”效应）。"""
    blind = doc["mfr_econ_blind"]
    fig = go.Figure()
    names = [("safe", "原生 Safe", _C_GRAY), ("mfr_v1", "MFR v1", _C_SKY), ("mfr_econ_v2", "MFR-Econ v2", _C_TEAL)]
    # 从冻结 doc 无逐路径明细时，用 by_vol 中 mean/p05/b5/min 结构绘制区间带与代表点；若传入含明细则画全点
    vols = list(blind["by_vol"].keys())
    x_labels: list[str] = []
    for vk in vols:
        for skey, lab, col in names:
            st = blind["by_vol"][vk][skey]
            x_labels.append(f"{vk}<br>{lab.split('（')[0]}")
            y_val = st["mean_of_path_min_daily_yuan"]
            fig.add_trace(
                go.Bar(
                    name=lab, x=[f"{vk} {lab.split('（')[0]}"], y=[y_val], marker_color=col,
                    legendgroup=lab, showlegend=(vk == vols[0]),
                    text=[f"{y_val:.1f}"], textposition="outside",
                    hovertemplate=f"{vk} {lab}<br>路径平均最差日：%{{y:.2f}} 元<br>合并最低：{st['pooled_min_daily_yuan']:.2f} 元<extra></extra>",
                )
            )
    fig.add_hline(y=0.0, line_color=_C_RED, line_width=1.4)
    fig.update_yaxes(title_text="各路径 28 天中最差单日收益的跨路径平均（元/日）", range=[0, 840])
    _finalize(
        fig,
        title=f"图 73｜路径最差日收益均值对比（柱高=每路径最差单日收益的跨路径均值，N={blind['n_paths']}）",
        width=1360,
        height=720,
        footer=_FOOTER_MFR_E,
    )
    return fig


def fig_demand_oracle_gap(doc: dict[str, Any]) -> go.Figure:
    """图 74：需量盾因果节省 vs 全知 LP 上界 vs 滚动自适应，以及峰值物理可达性对比。"""
    by_pre = doc["demand_oracle"]["by_preset"]
    presets = [("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")]
    fig = make_subplots(
        rows=1, cols=2,
        subplot_titles=("月度总节省对比（元/月，相对无储能基线）", "月最大需量峰值对比（kW）：目标/物理极限/全知/因果"),
        horizontal_spacing=0.09,
    )
    groups_s = [
        ("纯套利不管需量", "unmanaged_savings_yuan", _C_ORANGE),
        ("锁死感知需量盾", "lock_aware_savings_yuan", _C_TEAL),
        ("全知经济 LP 上界", "oracle_eco_savings_yuan", _C_BLUE),
        ("滚动自适应标定", None, _C_GOLD),
    ]
    x_pre = [lbl for _, lbl in presets]
    for label, field, col in groups_s:
        vals = []
        for pk, _ in presets:
            d = by_pre[pk]
            vals.append(float(d["walkforward"]["walkforward_savings_vs_no_bess_yuan"] if field is None else d[field]))
        fig.add_trace(go.Bar(name=label, x=x_pre, y=vals, marker_color=col, text=[f"{v:,.0f}" for v in vals], textposition="outside"), row=1, col=1)

    # 右图：取各模板代表峰值（无储能基线峰值可由 oracle_eco_meta 取得；这里用各组关键峰值）
    peak_groups = [
        ("因果锁死盾峰值", [by_pre[pk]["lock_aware_peak_kw"] for pk, _ in presets], _C_SKY),
        ("全知经济 LP 峰值", [by_pre[pk]["oracle_eco_peak_kw"] for pk, _ in presets], _C_BLUE),
        ("物理极限最低峰值", [by_pre[pk]["physical_min_peak_kw"] for pk, _ in presets], _C_GRAY),
        ("默认目标 0.92 上限", [by_pre[pk]["default_target_cap_kw"] for pk, _ in presets], _C_GOLD),
    ]
    for label, vals, col in peak_groups:
        fig.add_trace(go.Bar(name=label, x=x_pre, y=vals, marker_color=col, text=[f"{v:.1f}" for v in vals], textposition="outside"), row=1, col=2)
    fig.update_layout(barmode="group")
    fig.update_yaxes(title_text="元/月", row=1, col=1)
    fig.update_yaxes(title_text="kW", row=1, col=2)
    cap_note = []
    for pk, lbl in presets:
        d = by_pre[pk]
        tag = "物理可达" if d["is_default_target_physically_reachable"] else f"低于物理下界 {d['unreachable_target_gap_below_floor_kw']:.1f} kW"
        cap_note.append(f"{lbl}默认目标{tag}")
    _ = cap_note
    fig.update_layout(bargap=0.46)
    fig.update_traces(textfont_size=11)
    fig.update_yaxes(range=[0, 34000], row=1, col=1)
    fig.update_yaxes(range=[0, 1160], row=1, col=2)
    _finalize(
        fig,
        title="图 74｜需量盾最优性缺口与物理可达性诊断（左：月度节省；右：峰值/目标 kW）",
        width=1560,
        height=800,
        footer=_FOOTER_ORACLE,
    )
    return fig
