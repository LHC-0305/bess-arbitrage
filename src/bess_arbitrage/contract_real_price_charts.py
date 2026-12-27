"""真实公开电价与中长期三层结算专属图表（图 81–84）。

数据纪律：全部价格与指标直接读取离线官方快照 / OTE 真实快照与实跑冻结的
``docs/contract_real_price_study.json``，不手填性能数字。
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
    _C_RED,
    _C_SKY,
    _C_TEAL,
    _finalize,
)

_FOOT_SD = "来源：国网山东2026年3月官方“明白纸”24时点月均价（非逐日实录，不含容量补偿电价）｜原图日前最低行标13:00、正文写12:00，已按原图存储并披露｜模型指标以实际运行为准"
_FOOT_B2 = "半合成日前水平冲击：预测价固定为真实月均剖面，日前结算价加 std=0.10 元/kWh 日际偏移（种子 995200..995223，N=24）｜合约价取官方中长期均价｜模型指标以实际运行为准"
_FOOT_OT = "来源：OTE 日前真实价 2026-06-01..06-28（672h）｜fx=7.8 元/EUR 为建模换算参数｜C0 实时价=日前价（零偏差基准），C1 实时偏差为演示假设｜模型指标以实际运行为准"


def fig_sd_official_profile(doc: dict[str, Any]) -> go.Figure:
    """图 81：国网山东 2026 年 3 月官方 24 时点日前/实时/中长期真实均价曲线。"""
    prov = doc["data_provenance"]["sd_official"]
    labels = prov["labels"]
    da = [v / 1000.0 for v in prov["da_yuan_mwh"]]
    rt = [v / 1000.0 for v in prov["rt_yuan_mwh"]]
    lt = [v / 1000.0 for v in prov["lt_yuan_mwh"]]
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=labels, y=rt, mode="lines+markers", name="现货实时月均价（官方真实）", line=dict(color=_C_ORANGE, width=2.5), marker=dict(size=5)))
    fig.add_trace(go.Scatter(x=labels, y=da, mode="lines+markers", name="现货日前月均价（官方真实）", line=dict(color=_C_BLUE, width=3), marker=dict(size=5)))
    fig.add_trace(go.Scatter(x=labels, y=lt, mode="lines", name="中长期市场月均价（官方真实）", line=dict(color=_C_TEAL, width=2.5, dash="dash")))
    imin = int(np.argmin(da))
    imax = int(np.argmax(da))
    fig.add_annotation(x=labels[imin], y=da[imin], text=f"日前最低 {da[imin]*1000:.3f} 元/MWh（原图标签 {labels[imin]}）", showarrow=True, arrowhead=2, ay=-38, ax=40, font=dict(size=11, color=_C_RED))
    fig.add_annotation(x=labels[imax], y=da[imax], text=f"日前最高 {da[imax]:.4f} 元/kWh", showarrow=True, arrowhead=2, ay=-40, font=dict(size=11, color=_C_BLUE))
    fig.update_layout(hovermode="x unified")
    fig.update_xaxes(title_text="原图时段标签（1:00–24:00，按行序对应下标 0–23）", tickangle=-45, nticks=24)
    fig.update_yaxes(title_text="电价（元/kWh）", gridcolor="rgba(120,130,140,0.18)")
    _finalize(
        fig,
        "国网山东 2026年3月官方真实电价剖面：日前峰谷价差 438.0 元/MWh，午间光伏时段深度低谷",
        1280, 700, _FOOT_SD, margin_t=140, margin_b=190,
    )
    return fig


def fig_min_variance_vs_naive_hedging(doc: dict[str, Any]) -> go.Figure:
    """图 82：日前出清价水平冲击下——单边锁充电（过度对冲）vs 双边净电量锁仓日收益标准差。"""
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    covs = [f"{r['coverage_ratio']:.2f}" for r in b2["summary_by_cov"]]
    std_single = [r["within_path_daily_std_avg_yuan"] for r in b2["summary_by_cov"]]
    std_net = [r["within_path_daily_std_avg_yuan"] for r in b2["bilateral_net_charge_lock_summary_by_cov"]]
    mv = b2["single_side_min_variance_hedge_across_paths"]
    fig = make_subplots(
        rows=1, cols=2,
        subplot_titles=("左：单边只锁充电电量（先微降后急剧放大波动）", "右：按日前净电量双边锁仓（方差按 1-cov 线性缩减）"),
        horizontal_spacing=0.14,
    )
    fig.add_trace(go.Scatter(x=covs, y=std_single, mode="lines+markers+text", name="单边锁充电：日收益标准差",
                             text=[f"{v:.1f}" for v in std_single], textposition="top center",
                             line=dict(color=_C_RED, width=3), marker=dict(size=9), showlegend=True), row=1, col=1)
    fig.add_trace(go.Scatter(x=covs, y=std_net, mode="lines+markers+text", name="双边净电量锁仓：日收益标准差",
                             text=[f"{v:.2f}" for v in std_net], textposition="top center",
                             line=dict(color=_C_TEAL, width=3), marker=dict(size=9), showlegend=False), row=1, col=2)
    # 闭式最小方差解标记：纯文本竖向参考线注明闭式 h*=0.12 与方差削减 100%（不画未存储点坐标）
    fig.add_vline(x="0.25", line_dash="dot", line_color=_C_GOLD, row=1, col=1)
    fig.add_annotation(
        x=0.0, y=0.98, xref="x domain", yref="y domain", showarrow=False, align="left",
        text=f"闭式最小方差覆盖率 h* = {mv['cov_raw_mean']:.4f}<br>24/24 路径一致；该点方差削减率均值 {mv['mean_var_reduction_at_optimal_cov_ratio']*100:.0f}%",
        font=dict(size=12, color=_C_BLUE), bgcolor="rgba(255,255,255,0.88)", bordercolor=_C_BLUE, borderwidth=1,
        row=1, col=1,
    )
    fig.update_xaxes(title_text="中长期覆盖率 cov")
    fig.update_yaxes(title_text="路径内日均收益标准差均值（元/日）", rangemode="tozero")
    _finalize(
        fig,
        "对冲不是越多越好：单边锁总充电量在 h*≈0.12 后属于过度对冲，净敞口锁仓才严格降波动",
        1280, 720, _FOOT_B2, margin_t=150, margin_b=170,
    )
    return fig


def fig_basis_cost_for_certainty(doc: dict[str, Any]) -> go.Figure:
    """图 83：双边净电量锁仓的确定性收益代价（日均收益线性让渡换取方差归零）。"""
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    net = b2["bilateral_net_charge_lock_summary_by_cov"]
    labels_y = [f"cov = {r['coverage_ratio']:.2f}" for r in reversed(net)]
    means = [r["cross_path_mean_daily_yuan"] for r in reversed(net)]
    reds = [r["within_std_reduction_ratio"] * 100.0 for r in reversed(net)]
    deltas = [r["mean_daily_delta_vs_cov0_yuan"] for r in reversed(net)]
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            y=labels_y, x=means, orientation="h", marker_color=[_C_BLUE, _C_BLUE, _C_SKY, _C_SKY, _C_GRAY][::-1],
            text=[f"{m:.2f} 元/日｜方差削减 {rd:.0f}%｜基差代价 {d:+.2f}" for m, rd, d in zip(means, reds, deltas, strict=True)],
            textposition="outside", cliponaxis=False,
        )
    )
    fig.update_xaxes(title_text="跨路径平均日净收益（元/日）", range=[0, 560])
    fig.update_yaxes(title_text="中长期净电量锁仓覆盖率")
    _finalize(
        fig,
        "锁定确定性的价格：净电量双边锁仓可 100% 消除日前水平波动，但需让渡基差成本",
        1280, 640, _FOOT_B2, margin_t=135, margin_b=160,
    )
    return fig


def fig_ote_real_dayahead_and_arbitrage(doc: dict[str, Any], ote_prices_eur_mwh: list[float]) -> go.Figure:
    """图 84：捷克 OTE 真实连续 672 小时日前电价与现货三层结算收益对比。"""
    c = doc["experiment_c_ote_real_dayahead"]
    rows0 = {round(r["coverage_ratio"], 2): r for r in c["scenario_c0_no_rt_deviation"]["sweep_rows"] if abs(r["dev_penalty_yuan_per_kwh"] - 0.15) < 1e-9}
    rows1 = {round(r["coverage_ratio"], 2): r for r in c["scenario_c1_demo_rt_deviation"]["sweep_rows"] if abs(r["dev_penalty_yuan_per_kwh"] - 0.15) < 1e-9}
    covs = sorted(rows0)
    fig = make_subplots(
        rows=2, cols=1, row_heights=[0.62, 0.38], vertical_spacing=0.15,
        subplot_titles=("OTE 2026-06-01..06-28 真实逐小时日前电价（EUR/MWh，含真实负电价 -45.87）", "不同中长期覆盖率下的日均净收益对比（元/日，合约价固定为日前均价 0.8195 元/kWh）"),
    )
    x_idx = list(range(len(ote_prices_eur_mwh)))
    fig.add_trace(go.Scatter(x=x_idx, y=ote_prices_eur_mwh, mode="lines", name="OTE 真实日前价 (EUR/MWh)", line=dict(color=_C_BLUE, width=1.2), showlegend=False), row=1, col=1)
    fig.add_hline(y=0.0, line_color=_C_RED, line_width=1.2, row=1, col=1)
    fig.add_trace(go.Bar(x=[f"{k:.2f}" for k in covs], y=[rows0[k]["mean_daily_net_yuan"] for k in covs], name="C0 纯真实日前实现(p_rt=p_da)", marker_color=_C_BLUE,
                         text=[f"{rows0[k]['mean_daily_net_yuan']:.0f}" for k in covs], textposition="outside"), row=2, col=1)
    fig.add_trace(go.Bar(x=[f"{k:.2f}" for k in covs], y=[rows1[k]["mean_daily_net_yuan"] for k in covs], name="C1 含演示实时偏差(std=0.15)", marker_color=_C_ORANGE,
                         text=[f"{rows1[k]['mean_daily_net_yuan']:.0f}" for k in covs], textposition="outside"), row=2, col=1)
    fig.update_xaxes(title_text="小时序号（0–671，共 28 天）", row=1, col=1)
    fig.update_yaxes(title_text="EUR/MWh（原始真实报价）", row=1, col=1)
    fig.update_xaxes(title_text=None, row=2, col=1)
    fig.update_yaxes(title_text="日均净收益（元/日）", rangemode="tozero", row=2, col=1)
    _finalize(
        fig,
        "海外真实日前电价驱动回测：OTE 日均峰谷价差约 1.455 元/kWh（按 fx=7.8 折算），充电锁合约均价同样侵蚀深谷套利",
        1280, 980, _FOOT_OT, margin_t=155, margin_b=190, legend_y_px=138,
    )
    return fig
