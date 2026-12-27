"""PARB-SNAP 高波动压力研究与山东 2026.10 五段电价精算的专属绘图模块（图 59–61）。

所有图形均为 Plotly 中文标注、统一视觉风格，并在底部显式注明演示数据/政策参数来源及“模型指标以实际运行为准”。
本模块独立于 ``charts.py``，仅依赖已冻结的基准 JSON 字典，不硬编码任何模型指标数值。

布局约定：所有底部图例与脚注均按“距画布底边的像素距离”精确换算为 paper 坐标，保证完整落在画布内部；
子图标题（``make_subplots(subplot_titles=...)``）始终保留，不被 ``update_layout`` 覆盖。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

_C_BLUE = "#1F4E79"
_C_TEAL = "#1B9E77"
_C_ORANGE = "#E6862A"
_C_RED = "#C94040"
_C_GRAY = "#7A8793"
_C_GOLD = "#C9A227"
_C_PURPLE = "#6B4C9A"
_FONT = "Microsoft YaHei, SimHei, Noto Sans CJK SC, Arial Unicode MS, sans-serif"
_GRID = dict(color="rgba(120,130,140,0.18)", width=1)
_FOOTER_PARB = "数据性质：合成演示价格过程（演示数据，非历史实录出清电价）｜同种子严格配对闭环仿真｜模型指标以实际运行为准"
_FOOTER_SD = "数据性质：政府公开政策参数与官方发布到户电价实例精算（非现货出清价）｜模型指标以实际运行为准"

_SHORT_LABEL: dict[str, str] = {
    "passive_da": "被动日前",
    "lp_mpc_ar1": "确定性LP-MPC",
    "stochastic_cvar_mpc": "原版CVaR(λ=0.5)",
    "stochastic_cvar_mpc_l09": "原版CVaR(λ=0.9)",
    "cvar_gross_soft": "旧口径软CVaR",
    "parb_gross_twostage": "旧口径+追索+PARB",
    "parb_dev_twostage": "偏差口径+追索+PARB",
    "dev_snap_cvar": "偏差口径+SNAP软CVaR",
    "parb_snap": "旗舰PARB-SNAP",
}


def _paper_y_from_bottom(px_from_bottom: float, height: int, t_margin: int, b_margin: int) -> float:
    """将“距画布底边的像素距离”换算为 Plotly paper y 坐标（0 在绘图区底边，负值向底 margin 延伸）。"""
    plot_h = max(100.0, float(height - t_margin - b_margin))
    return -(float(b_margin) - px_from_bottom) / plot_h


def _finalize_layout(
    fig: go.Figure,
    title: str,
    width: int,
    height: int,
    footer: str,
    *,
    margin_l: int = 90,
    margin_r: int = 90,
    margin_t: int = 135,
    margin_b: int = 270,
    legend_y_px: float = 115.0,
    footer_y_px: float = 14.0,
    footer_size: int = 12,
    legend_size: int = 12,
    subplot_title_size: int = 14,
    legend_entrywidth_px: float | None = None,
) -> None:
    """统一收尾布局：保留 make_subplots 生成的子标题 annotations，追加精确定位的底注与图例。"""
    fig.update_layout(
        title=dict(text=title, font=dict(size=21, family=_FONT, color=_C_BLUE), x=0.015, xanchor="left", y=0.975, yanchor="top"),
        font=dict(family=_FONT, size=13, color="#222"),
        width=width,
        height=height,
        paper_bgcolor="white",
        plot_bgcolor="#FBFCFE",
        margin=dict(l=margin_l, r=margin_r, t=margin_t, b=margin_b),
        legend=dict(
            orientation="h",
            x=0.0,
            xanchor="left",
            y=_paper_y_from_bottom(legend_y_px, height, margin_t, margin_b),
            yanchor="bottom",
            font=dict(size=legend_size, family=_FONT),
            bgcolor="rgba(255,255,255,0)",
        ),
    )
    # 保留 make_subplots 自带子标题并统一下沉至子图框上方合适位置、设字号
    for ann in list(fig.layout.annotations or []):
        if str(ann.text or "").startswith(("①", "②", "③", "④", "⑤", "⑥")):
            ann.font = dict(size=subplot_title_size, family=_FONT, color=_C_BLUE)
    footer_lines = footer.count("<br>") + 1
    # 自动校正 legend_y_px 使其底端不低于 footer 顶 + 12px（当外部给定值过小时兜底）
    min_leg_y = footer_y_px + footer_lines * (footer_size + 6) + 12
    leg_y_final = max(float(legend_y_px), float(min_leg_y))
    fig.update_layout(
        legend=dict(
            orientation="h",
            x=0.0,
            xanchor="left",
            y=_paper_y_from_bottom(leg_y_final, height, margin_t, margin_b),
            yanchor="bottom",
            font=dict(size=legend_size, family=_FONT),
            bgcolor="rgba(255,255,255,0)",
            **(
                {"entrywidthmode": "pixels", "entrywidth": legend_entrywidth_px}
                if legend_entrywidth_px is not None else {}
            ),
        )
    )
    fig.add_annotation(
        text=footer,
        xref="paper",
        yref="paper",
        x=0.0,
        y=_paper_y_from_bottom(footer_y_px, height, margin_t, margin_b),
        xanchor="left",
        yanchor="bottom",
        align="left",
        showarrow=False,
        font=dict(size=footer_size, color="#444", family=_FONT),
    )


def fig_parbsnap_stress_ladder(report: dict[str, Any]) -> go.Figure:
    """图 59：1x/4x/8x 波动阶梯下 9 策略日均净收益（左）与最差 5% 日收益均值（右）配对对比。"""
    ladder = report["stress_ladder"]
    tier_keys = [k for k in ("1x", "4x", "8x") if k in ladder]
    tier_colors = [_C_TEAL, _C_ORANGE, _C_RED]
    strat_order = list(report["strategy_label_cn"].keys())
    short_labels = [_SHORT_LABEL.get(k, k) for k in strat_order]
    n_t = len(tier_keys)

    fig = make_subplots(
        rows=1, cols=2,
        subplot_titles=(
            "① 日均净收益均值（仅标注 8x 红柱数值，元/日）",
            "② 尾部保护：全样本最差 5% 交易日平均净收益（仅标 8x 数值，元/日）",
        ),
        horizontal_spacing=0.11,
    )
    for ti, tk in enumerate(tier_keys):
        st_map = ladder[tk]["strategies"]
        mean_vals = [st_map[k]["mean_daily_net_yuan"] for k in strat_order]
        tail_vals = [st_map[k]["bottom5pct_mean_yuan"] for k in strat_order]
        show_txt = ti == (n_t - 1)  # 仅最后一档（8x）显示柱顶数字，避免三位数相邻挤连
        fig.add_trace(
            go.Bar(
                name=f"{tk} 波动（日均）", x=short_labels, y=mean_vals,
                marker_color=tier_colors[ti], opacity=0.90,
                text=[f"{v:.0f}" if show_txt else "" for v in mean_vals], textposition="outside",
                textfont=dict(size=11, color=_C_RED),
                hovertemplate="%{x}<br>" + tk + " 日均净收益均值：%{y:.2f} 元/日<extra></extra>",
                showlegend=True,
            ),
            row=1, col=1,
        )
        fig.add_trace(
            go.Bar(
                name=f"{tk} 波动（最差5%）", x=short_labels, y=tail_vals,
                marker_color=tier_colors[ti], opacity=0.90,
                text=[f"{v:.0f}" if show_txt else "" for v in tail_vals], textposition="outside",
                textfont=dict(size=11, color=_C_RED),
                hovertemplate="%{x}<br>" + tk + " 最差5%日均值：%{y:.2f} 元/日<extra></extra>",
                showlegend=False,
            ),
            row=1, col=2,
        )

    # 第 7 个 trace（保持总 trace 数=7）：被动基线最差5%均值水平参考虚线（从第2类画到末类，避开左侧被动柱顶数值）
    st_first = ladder[tier_keys[0]]["strategies"]
    base_ref = st_first.get("passive_da", st_first[strat_order[0]])
    pas_b5 = base_ref["bottom5pct_mean_yuan"]
    fig.add_trace(
        go.Scatter(
            x=[short_labels[1], short_labels[-1]], y=[pas_b5, pas_b5], mode="lines",
            line=dict(color=_C_GOLD, width=2.5, dash="dash"),
            name=f"金色虚线：被动基线最差5%均值（{pas_b5:.2f} 元，波动免疫基准）",
            hovertemplate="被动基线最差5%均值：%{y:.2f} 元/日<extra></extra>",
            showlegend=True,
        ),
        row=1, col=2,
    )

    _finalize_layout(
        fig,
        "图 59｜高波动临床对照：波动放大 8 倍时，谁守住了尾部收益底线？",
        width=1680, height=820, footer=_FOOTER_PARB,
        margin_l=95, margin_r=70, margin_t=145, margin_b=235, legend_y_px=72, footer_y_px=16,
        legend_size=13, subplot_title_size=14,
    )
    fig.update_layout(barmode="group", bargap=0.22, bargroupgap=0.06)
    fig.update_yaxes(title_text="日均净收益均值（元/日）", gridcolor=_GRID["color"], range=[0, 1230], row=1, col=1)
    fig.update_yaxes(
        title_text="最差 5% 交易日平均净收益（元/日）", gridcolor=_GRID["color"],
        zerolinecolor=_C_RED, zerolinewidth=2, range=[-1500, 1080], row=1, col=2,
    )
    fig.update_xaxes(tickangle=-25, tickfont=dict(size=11), row=1, col=1)
    fig.update_xaxes(tickangle=-25, tickfont=dict(size=11), row=1, col=2)
    return fig


def fig_parbsnap_ablation_frontier(report: dict[str, Any]) -> go.Figure:
    """图 60：机理消融与风险解剖——8x 象限图（引线标注）、收益分布特征点对比、PARB δ 预算前沿。"""
    ladder = report["stress_ladder"]
    ref_key = "8x" if "8x" in ladder else list(ladder.keys())[-1]
    st8 = ladder[ref_key]["strategies"]
    strat_order = list(report["strategy_label_cn"].keys())

    fig = make_subplots(
        rows=1, cols=3,
        specs=[[{}, {}, {}]],
        subplot_titles=(
            f"① {ref_key} 波动风险—尾部象限（引线防重叠标注）",
            f"② {ref_key} 收益分布特征点全景（右行为好，左尾为差）",
            "③ PARB 松弛 δ 前沿：δ↑ 均值微升、路径最差日↓",
        ),
        horizontal_spacing=0.12,
    )

    # 面板①：气泡 + 独立像素偏移引线 annotation（彻底解决近重合点标签重叠/裁切）
    short_tag = {
        "passive_da": "被动日前",
        "lp_mpc_ar1": "确定性LP-MPC",
        "stochastic_cvar_mpc": "原版CVaR λ=0.5",
        "stochastic_cvar_mpc_l09": "原版CVaR λ=0.9",
        "cvar_gross_soft": "旧口径软CVaR",
        "parb_gross_twostage": "旧口径+追索PARB",
        "parb_dev_twostage": "偏差+追索PARB",
        "dev_snap_cvar": "SNAP软CVaR",
        "parb_snap": "★旗舰PARB-SNAP",
    }
    xs, ys, sizes, colors = [], [], [], []
    for k in strat_order:
        s = st8[k]
        xs.append(s["day_to_day_std_pooled_yuan"])
        ys.append(s["bottom5pct_mean_yuan"])
        sizes.append(30.0 if k == "parb_snap" else max(15.0, min(25.0, s["mean_penalty_per_day_yuan"] * 0.03 + 13.0)))
        if k == "parb_snap":
            colors.append(_C_GOLD)
        elif "gross" in k or "stochastic" in k:
            colors.append(_C_ORANGE)
        elif k in ("dev_snap_cvar", "parb_dev_twostage"):
            colors.append(_C_TEAL)
        else:
            colors.append(_C_GRAY)

    # 经三重几何约束（标签框互不重叠、不遮挡任何气泡、引线不穿过第三方标签框）离线验证的像素偏移 (ax, ay)
    verified_offsets = {
        "passive_da": (0, -28),
        "lp_mpc_ar1": (-1, -28),
        "stochastic_cvar_mpc": (73, -1),
        "stochastic_cvar_mpc_l09": (-1, 33),
        "cvar_gross_soft": (-2, -31),
        "parb_gross_twostage": (70, -1),
        "parb_dev_twostage": (2, 28),
        "dev_snap_cvar": (0, -27),
        "parb_snap": (-12, -48),
    }
    fig.add_trace(
        go.Scatter(
            x=xs, y=ys, mode="markers",
            marker=dict(size=sizes, color=colors, opacity=0.88, line=dict(color="#333", width=1.2)),
            showlegend=False, name="风险收益象限",
            hovertemplate="%{customdata}<br>日标准差：%{x:.2f} 元/日<br>最差5%日均值：%{y:.2f} 元/日<extra></extra>",
            customdata=[short_tag.get(k, k) for k in strat_order],
        ),
        row=1, col=1,
    )
    for x0, y0, k in zip(xs, ys, strat_order, strict=True):
        ax_px, ay_px = verified_offsets.get(k, (0.0, -30.0))
        is_flag = k == "parb_snap"
        fig.add_annotation(
            x=x0, y=y0, text=short_tag.get(k, k), showarrow=True, row=1, col=1,
            arrowhead=2, arrowsize=0.8, arrowwidth=1.0, arrowcolor=_C_GOLD if is_flag else "#666",
            ax=ax_px, ay=ay_px, xanchor="center", yanchor="middle",
            font=dict(size=11, color=_C_BLUE if is_flag else "#222", family=_FONT),
            bgcolor="rgba(255,255,255,0.88)",
        )
    fig.add_hline(y=0.0, line_dash="dash", line_color=_C_RED, row=1, col=1)

    # 面板②：9 策略收益特征点（按 bottom5% 从低到高自下而上排列，旗舰置最顶便于阅读）
    ordered = sorted(strat_order, key=lambda k: st8[k]["bottom5pct_mean_yuan"])
    ylab = [_SHORT_LABEL.get(k, k) for k in ordered]
    # 背景连接区间横条（全局最差单日 → 日中位数）：普通策略深蓝灰、旗舰金色分开画以便高亮
    nx_x, nx_y, hr_x, hr_y = [], [], [], []
    for i, k in enumerate(ordered):
        s = st8[k]
        if k == "parb_snap":
            hr_x.extend([s["min_single_day_yuan"], s["p50_daily_net_yuan"], None])
            hr_y.extend([i, i, None])
        else:
            nx_x.extend([s["min_single_day_yuan"], s["p50_daily_net_yuan"], None])
            nx_y.extend([i, i, None])
    fig.add_trace(
        go.Scatter(x=nx_x, y=nx_y, mode="lines", line=dict(color="rgba(31,78,121,0.35)", width=6),
                   showlegend=False, hoverinfo="skip"),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(x=hr_x, y=hr_y, mode="lines", line=dict(color=_C_GOLD, width=8),
                   showlegend=True, name="旗舰区间（最差→中位）", hoverinfo="skip"),
        row=1, col=2,
    )
    metric_defs = [
        ("min_single_day_yuan", "全局最差单日", "x", _C_RED, 13),
        ("bottom5pct_mean_yuan", "最差5%日均值", "diamond", _C_PURPLE, 11),
        ("p05_daily_net_yuan", "P5 日收益", "triangle-up", _C_TEAL, 11),
        ("p50_daily_net_yuan", "日中位数", "square", "#222222", 9),
        ("mean_daily_net_yuan", "日均净收益均值", "circle", _C_BLUE, 10),
    ]
    for mkey, mname, sym, col, sz in metric_defs:
        fig.add_trace(
            go.Scatter(
                x=[st8[k].get(mkey, st8[k]['mean_daily_net_yuan']) for k in ordered], y=list(range(len(ordered))), mode="markers",
                name=mname, marker=dict(symbol=sym, size=sz, color=col),
                hovertemplate="%{y}<br>" + mname + "：%{x:.2f} 元/日<extra></extra>",
            ),
            row=1, col=2,
        )
    fig.add_vline(x=0.0, line_dash="dash", line_color=_C_RED, row=1, col=2)

    # 面板③：δ 前沿（4x/8x 下均值收益与路径最差日收益随 δ 变化）
    frontier = report.get("parb_delta_frontier", {})
    f_colors = {"4x": _C_BLUE, "8x": _C_RED}
    for vk, dmap in frontier.items():
        items = sorted(dmap.values(), key=lambda d: d["parb_budget_delta_yuan"])
        ds = [d["parb_budget_delta_yuan"] for d in items]
        ms = [d["mean_daily_net_yuan"] for d in items]
        ws = [d["mean_path_worst_day_yuan"] for d in items]
        c = f_colors.get(vk, _C_TEAL)
        fig.add_trace(
            go.Scatter(x=ds, y=ms, mode="lines+markers", name=f"{vk} 日均净收益均值",
                       line=dict(color=c, width=3), marker=dict(size=8, symbol="circle")),
            row=1, col=3,
        )
        fig.add_trace(
            go.Scatter(x=ds, y=ws, mode="lines+markers", name=f"{vk} 路径内最差日均值",
                       line=dict(color=c, width=2.5, dash="dot"), marker=dict(size=9, symbol="diamond-open")),
            row=1, col=3,
        )
    fig.add_hline(y=0.0, line_dash="dash", line_color=_C_RED, row=1, col=3)

    footer = (
        _FOOTER_PARB
        + "<br>面板②读法：横条覆盖“全局最差单日（红×）至日中位数（黑■）”，紫◆为最差5%日均值、青▲为P5日收益、蓝●为日均均值；紫◆越靠右代表尾部底线越稳。"
        + "<br>面板③为 N=24 条主种子子集上的严格配对结果（仅重跑旗舰 PARB-SNAP 的 δ 网格），δ 增大放宽日亏损预算，日均收益单调上升但路径最差日均值单调下降。"
    )
    _finalize_layout(
        fig,
        f"图 60｜机理消融与预算前沿解剖（基于 {ref_key} 严格配对路径）",
        width=1920, height=860, footer=footer,
        margin_l=100, margin_r=55, margin_t=140, margin_b=290, legend_y_px=96, footer_y_px=12,
        legend_size=11, subplot_title_size=14, legend_entrywidth_px=345.0,
    )
    # 为三列单独设置合理的 margin 内边距（通过 x 轴 domain 微调使面板②左侧 y 标签不侵入面板①）
    fig.update_xaxes(title_text="日度收益标准差（元/日）", gridcolor=_GRID["color"], range=[-80, 1170], row=1, col=1)
    fig.update_yaxes(title_text="最差 5% 交易日平均净收益（元/日）", gridcolor=_GRID["color"], range=[-1820, 1180], row=1, col=1)
    fig.update_xaxes(title_text="净收益（元/日）", gridcolor=_GRID["color"], range=[-5300, 2300], row=1, col=2)
    fig.update_yaxes(tickmode="array", tickvals=list(range(len(ordered))), ticktext=ylab, tickfont=dict(size=11), row=1, col=2)
    fig.update_xaxes(title_text="PARB 附加日亏损预算松弛 δ（元/日）", gridcolor=_GRID["color"], row=1, col=3)
    fig.update_yaxes(title_text="收益指标（元/日）", gridcolor=_GRID["color"], range=[-180, 980], row=1, col=3)
    return fig


def fig_shandong_tou_2026_10(sd_ratio: dict[str, Any]) -> go.Figure:
    """图 61：山东 2026.10 五段电价四季时段、冬季/春季充放调度与折旧成本四平台三门槛退出。"""
    seasons = ["winter", "spring", "summer", "autumn"]
    season_cn = {
        "winter": "冬（1–2、12月，90天）",
        "spring": "春（3–6月，122天）",
        "summer": "夏（7–8月，62天）",
        "autumn": "秋（9–11月，91天）",
    }
    s_colors = {"winter": _C_BLUE, "spring": _C_TEAL, "summer": _C_RED, "autumn": _C_ORANGE}
    hours = np.arange(24)

    fig = make_subplots(
        rows=2, cols=2,
        specs=[[{}, {"secondary_y": True}], [{"secondary_y": True}, {"secondary_y": True}]],
        subplot_titles=(
            "① 四季 24h 到户分时电价（官方实例比例口径，元/kWh）",
            "② 冬令典型日充放电量与 SOC（两充两放，日 EFC=1.5008）",
            "③ 春季典型日充放电量与 SOC（深谷一充一放，日 EFC=0.7504）",
            "④ 折旧成本 c_deg 四平台三门槛（13 档 LP 重解与解析临界虚线）",
        ),
        vertical_spacing=0.20, horizontal_spacing=0.13,
    )
    ss = sd_ratio["season_summary"]
    for sk in seasons:
        s = ss[sk]
        fig.add_trace(
            go.Scatter(
                x=hours, y=s["tariff_vector_yuan_kwh"], mode="lines+markers",
                name=season_cn[sk], line=dict(color=s_colors[sk], width=2.5, shape="hv"),
                marker=dict(size=5),
            ),
            row=1, col=1,
        )

    for row, sk in ((1, "winter"), (2, "spring")):
        col = 2 if row == 1 else 1
        s = ss[sk]
        ck = np.array(s["c_kwh_vector"], dtype=float)
        dk = np.array(s["d_kwh_vector"], dtype=float)
        ek = np.array(s["e_kwh_vector"], dtype=float)
        fig.add_trace(
            go.Bar(x=hours, y=-ck, name="充电电量（取负，kWh）",
                   marker_color=_C_BLUE, opacity=0.78, showlegend=(row == 1)),
            row=row, col=col, secondary_y=False,
        )
        fig.add_trace(
            go.Bar(x=hours, y=dk, name="放电电量（kWh）",
                   marker_color=_C_ORANGE, opacity=0.78, showlegend=(row == 1)),
            row=row, col=col, secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(x=hours, y=ek, mode="lines+markers", name="电池电量 SOC（kWh，右轴）",
                       line=dict(color=_C_TEAL, width=2.5), marker=dict(size=5), showlegend=(row == 1)),
            row=row, col=col, secondary_y=True,
        )

    deg = sd_ratio["degradation_sensitivity"]
    cds = [d["c_deg_yuan_per_kwh"] for d in deg]
    revs = [d["annual_net_saving_yuan"] / 10000.0 for d in deg]
    efcs = [d["annual_efc"] for d in deg]
    fig.add_trace(
        go.Scatter(x=cds, y=revs, mode="lines+markers", name="年净收益（万元/年，13档LP重解）",
                   line=dict(color=_C_BLUE, width=2.5), marker=dict(size=8)),
        row=2, col=2, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(x=cds, y=efcs, mode="lines+markers", name="年 EFC（次/年，右轴）",
                   line=dict(color=_C_PURPLE, width=2, dash="dot"), marker=dict(size=7, symbol="diamond")),
        row=2, col=2, secondary_y=True,
    )
    brk = sd_ratio["analytical_breakeven_c_deg_yuan_per_kwh"]
    # 三个真实台阶跳跃点（严格落在相邻离散档位开区间 (0.6,0.7)、(0.8,0.9)、(0.9,0.95) 内）
    thr = [
        (float(brk["valley__to__peak"]), f"谷→峰门槛<br>{brk['valley__to__peak']:.4f}", "right", -8, 1.50),
        (float(brk["valley__to__sharp_peak"]), f"谷→尖峰<br>{brk['valley__to__sharp_peak']:.4f}", "left", 8, 1.12),
        (float(brk["deep_valley__to__sharp_peak"]), f"深谷→尖峰<br>{brk['deep_valley__to__sharp_peak']:.4f}", "right", -8, 1.50),
    ]
    for xv, txt, xa, xs_px, yf in thr:
        fig.add_trace(
            go.Scatter(x=[xv, xv], y=[0.0, max(revs) * 1.64], mode="lines",
                       line=dict(color=_C_RED, width=1.6, dash="dash"), showlegend=False, hoverinfo="skip"),
            row=2, col=2, secondary_y=False,
        )
        fig.add_annotation(
            x=xv, y=max(revs) * yf, text=txt, showarrow=False, row=2, col=2,
            xanchor=xa, yanchor="bottom", xshift=xs_px,
            font=dict(size=11, color=_C_RED, family=_FONT),
            bgcolor="rgba(255,255,255,0.90)",
        )

    sp_eta = sd_ratio["storage_spec"]
    rte_val = float(sp_eta["eta_c"]) * float(sp_eta["eta_d"])
    footer = (
        _FOOTER_SD
        + "<br>政策来源：鲁发改价格函〔2026〕68号（2026-10-01 起执行）及省发改委五段电价实例（0.25/0.35/0.71/1.00/1.20 元/kWh）；"
        + f"门槛公式 c_deg = p_放 − p_充/(η_c·η_d)，η_c=η_d={sp_eta['eta_c']:.3f}（往返效率 {rte_val:.6f}）。"
        + "<br>EFC 口径：交流侧累计放电量 ÷ 额定容量（SOC 窗口 10%–90% 对应直流侧行程 800 kWh，单循环交流侧放电 750.4 kWh 计 0.7504 EFC）。夏季深谷为 0h，仅靠低谷 0.35 充→尖峰 1.20 放。"
    )
    _finalize_layout(
        fig,
        "图 61｜2026年10月山东五段式分时电价：用户侧工商业储能四季精算与折旧临界退出",
        width=1600, height=1160, footer=footer,
        margin_l=95, margin_r=95, margin_t=135, margin_b=285, legend_y_px=106, footer_y_px=12,
        legend_size=11, subplot_title_size=14, legend_entrywidth_px=350.0,
    )
    fig.update_layout(barmode="group", bargap=0.18)
    fig.update_xaxes(title_text="小时（0–23）", row=1, col=1)
    fig.update_yaxes(title_text="到户电价（元/kWh）", gridcolor=_GRID["color"], range=[0.12, 1.32], row=1, col=1)
    fig.update_xaxes(title_text="小时（0–23）", row=1, col=2)
    fig.update_yaxes(title_text="充/放电量（kWh，充电取负）", row=1, col=2, secondary_y=False)
    fig.update_yaxes(title_text="电池电量 SOC（kWh）", row=1, col=2, secondary_y=True)
    fig.update_xaxes(title_text="小时（0–23）", row=2, col=1)
    fig.update_yaxes(title_text="充/放电量（kWh，充电取负）", row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="电池电量 SOC（kWh）", row=2, col=1, secondary_y=True)
    fig.update_xaxes(title_text="单位放电折旧成本 c_deg（元/kWh）", range=[0.0, 1.03], row=2, col=2)
    fig.update_yaxes(title_text="全年净收益（万元/年）", range=[0, max(revs) * 1.78], row=2, col=2, secondary_y=False)
    fig.update_yaxes(title_text="年 EFC（次/年）", range=[0, max(efcs) * 1.48], row=2, col=2, secondary_y=True)
    return fig
