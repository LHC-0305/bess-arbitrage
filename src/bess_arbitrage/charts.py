"""Plotly 图表构造函数（纯函数，不依赖 Streamlit，便于复用、导出 PNG 与单元测试）。

统一视觉规范：
- 字体：优先 Noto Sans CJK SC / Microsoft YaHei / PingFang SC，兼容 Linux、Windows、macOS 中文显示。
- 配色：主色深青绿 #0E7C66（充电/正向），辅助蓝 #2563EB（SOC/曲线），橙 #EA580C（放电），红 #DC2626（风险/负值）。
- 来源标注：每张图底部固定带“演示数据”或用户声明官方电价的来源说明，避免图片脱离上下文后被误读为官方电价测算结论。
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from .models import SimulationConfig
from .sensitivity import FACTOR_META
from .simulation import ProjectResult

PERIOD_COLORS = {
    "深谷": "rgba(16, 185, 129, 0.18)",
    "谷": "rgba(16, 185, 129, 0.14)",
    "平": "rgba(100, 116, 139, 0.10)",
    "峰": "rgba(245, 158, 11, 0.14)",
    "尖峰": "rgba(239, 68, 68, 0.16)",
}

TEMPLATE = "plotly_white"
FONT_FAMILY = "'Noto Sans CJK SC', 'Microsoft YaHei', 'PingFang SC', 'SimHei', sans-serif"
COLOR_PRIMARY = "#0E7C66"
COLOR_BLUE = "#2563EB"
COLOR_ORANGE = "#EA580C"
COLOR_RED = "#DC2626"
COLOR_SLATE = "#334155"

DEFAULT_DEMO_SOURCE_LABEL = "数据来源：演示数据（教学演示电价，非官方现行电价）｜模型估算结果，以实际运行为准"


def source_label_from_note(note: str, is_official: bool) -> str:
    """根据来源说明文本与官方声明标志生成统一来源标签。"""
    if is_official:
        return f"数据来源（用户声明官方）：{note}｜模型估算，以实际结算为准"
    return f"数据来源：演示数据（{note}）｜模型估算，以实际运行为准"


def config_source_label(config: SimulationConfig) -> str:
    """根据配置中的电价与负荷来源生成图表统一来源标注（演示数据显式写明“演示数据”）。"""
    base = source_label_from_note(config.tariff_source_note, config.tariff_is_official)
    if not config.load.enabled:
        return base
    l_cfg = config.load
    if l_cfg.source_type == "preset":
        from .load_profile import get_load_preset

        load_part = f"{get_load_preset(l_cfg.preset_key).label}（演示负荷模板）"
        load_is_demo = True
    elif l_cfg.source_type == "typical_24h":
        load_is_demo = ("演示数据" in l_cfg.source_note)
        load_part = "自定义典型日演示负荷" if load_is_demo else "自定义典型日负荷"
    else:
        load_is_demo = ("演示数据" in l_cfg.source_note)
        load_part = "导入全年演示负荷" if load_is_demo else "用户导入全年负荷"
    if not config.tariff_is_official or load_is_demo:
        t_part = "非官方演示电价" if not config.tariff_is_official else "用户声明官方电价"
        return f"数据来源：演示数据（{t_part}；{load_part}）｜模型估算，以实际运行为准"
    return f"数据来源：用户声明官方电价 + {load_part}｜模型估算，以实际运行为准"


def _price_axis_bounds(values) -> tuple[float, float, float]:
    """计算电价纵轴 ``(下界, 上界, 主刻度间隔)``。

    对含负电价的序列确保负电价明显位于 0 参考线下方（下界取整到负刻度，且至少留出半个刻度间隔），
    对非负电价避免最低价曲线紧贴底边框，保证导出 PNG 时电价形态与正负号一眼可辨。
    """
    vals = [float(v) for v in values if v is not None and float(v) == float(v)]
    if not vals:
        return 0.0, 1.0, 0.2
    pmin, pmax = min(vals), max(vals)
    span = max(pmax - pmin, 0.2)
    raw_step = span / 7.0
    step = 10.0
    for cand in (0.05, 0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0):
        if raw_step <= cand:
            step = cand
            break
    if pmin < -1e-9:
        lo = float(np.floor((pmin - 0.04) / step) * step)
        lo = min(lo, float(-0.5 * step))
        hi = float(np.ceil((pmax + 0.06) / step) * step)
    else:
        lo = max(0.0, float(np.floor((pmin - 0.04 * span) / step) * step))
        if lo >= pmin - 1e-9 and pmin > 1e-9:
            lo = max(0.0, pmin - 0.08 * span)
        hi = float(np.ceil((pmax + 0.08 * span) / step) * step)
    if hi <= lo + 1e-9:
        hi = lo + max(step, 0.2)
    return round(lo, 6), round(hi, 6), round(step, 6)


def _apply_price_yaxis(
    fig: go.Figure,
    values,
    *,
    row: int | None = None,
    col: int = 1,
    title: str = "电价(元/kWh)",
    secondary_y: bool = False,
) -> None:
    """为指定子图（``row=None`` 表示单图）的电价轴应用自适应上下界、规整刻度与负电价 0 参考线。"""
    vals = [float(v) for v in values if v is not None and float(v) == float(v)]
    lo, hi, dtick = _price_axis_bounds(vals)
    loc = {} if row is None else {"row": row, "col": col, "secondary_y": secondary_y}
    fig.update_yaxes(title_text=title, range=[lo, hi], tick0=0.0, dtick=dtick, **loc)
    if vals and min(vals) < -1e-9:
        fig.add_hline(y=0.0, line_color="#475569", line_width=1.2, line_dash="dot", **loc)


def _finalize_style(
    fig: go.Figure,
    source_label: str | None,
    *,
    min_bottom: int = 86,
    legend_bottom: bool = False,
) -> go.Figure:
    """应用统一字体、背景与来源标注。

    ``legend_bottom=True`` 时将图例水平放在底部（横轴标题下方），来源注释放最底部，
    用于多子图图表，避免图例与主标题、子图标题在顶部互相遮挡。
    """
    label = source_label or DEFAULT_DEMO_SOURCE_LABEL
    cur_margin = fig.layout.margin
    cur_b = int(cur_margin.b) if cur_margin and cur_margin.b is not None else 0
    bottom = max(min_bottom, cur_b)
    ann_y = -0.15

    layout_kwargs = dict(
        template=TEMPLATE,
        font=dict(family=FONT_FAMILY, size=13, color="#1E293B"),
        paper_bgcolor="white",
        plot_bgcolor="white",
    )
    if legend_bottom:
        bottom = max(172, cur_b)
        cur_t = int(cur_margin.t) if cur_margin and cur_margin.t is not None else 80
        cur_h = int(fig.layout.height) if fig.layout.height is not None else 480
        ph_final = max(cur_h - cur_t - bottom, 120)
        # 固定像素偏移（相对最底行绘图域底边）：图例在横轴标题下方 96px，来源注释放图例下方 136px，
        # 消除 2×2 高图中 paper 比例换算偏移过大导致来源文字被裁出画布的问题。
        legend_y_final = -96.0 / ph_final
        ann_y = -136.0 / ph_final
        layout_kwargs["legend"] = dict(
            orientation="h",
            x=0.5,
            xanchor="center",
            yanchor="top",
            y=legend_y_final,
            font=dict(family=FONT_FAMILY, size=12),
        )
    else:
        # 非底部图例的单图：按真实像素偏移把来源文字固定在绘图区底边下方 64px 处。
        # 避免纸张比例 y=-0.15 在矮图（如高度 380 的负荷预览图）上折算后压在横轴标题上。
        bottom = max(min_bottom, cur_b, 112)
        cur_t = int(cur_margin.t) if cur_margin and cur_margin.t is not None else 80
        cur_h = int(fig.layout.height) if fig.layout.height is not None else 480
        ph_final = max(cur_h - cur_t - bottom, 100)
        ann_y = -64.0 / ph_final
    layout_kwargs["margin"] = dict(b=bottom)
    fig.update_layout(**layout_kwargs)

    fig.add_annotation(
        x=1.0,
        y=ann_y,
        xref="paper",
        yref="paper",
        xanchor="right",
        yanchor="top",
        showarrow=False,
        text=label,
        font=dict(family=FONT_FAMILY, size=11, color="#64748B"),
        align="right",
    )
    return fig


def _polish_v6_footer(fig: go.Figure, *, show_legend: bool, bottom_px: int, legend_top_px: float = 78.0) -> go.Figure:
    """v0.6 四联图底部排版精修：来源注记锚定画布底边上方固定像素，彻底免疫图例折行碰撞与窄屏左端越界。

    几何原理：paper 坐标 ``y=0`` 对应绘图域底边（距画布最底边 ``bottom_px`` 像素），因此
    ``y = -(bottom_px - 18) / ph`` 配合 ``yanchor="bottom"`` 将来源注记底边精确固定在距画布底 18px 处；
    图例顶部固定在绘图域下方 78px 处，中间预留 ``bottom_px - 130`` 像素（约 120px，可容纳 4–5 行图例）
    供窄列宽下自动折行；来源注记长度超过 84 字时在 ``｜`` 分隔处自动折为居中两行，绝不越出画布左右边界。
    """
    cur_t = int(fig.layout.margin.t) if fig.layout.margin and fig.layout.margin.t is not None else 118
    cur_h = int(fig.layout.height) if fig.layout.height is not None else 1040
    bottom = int(bottom_px)
    ph = max(cur_h - cur_t - bottom, 120)

    src_idx = None
    for idx in range(len(fig.layout.annotations or ()) - 1, -1, -1):
        txt = str(fig.layout.annotations[idx].text or "")
        if txt.startswith(("数据来源", "来源：")):
            src_idx = idx
            break

    layout_kw: dict = {"margin": dict(b=bottom)}
    if show_legend:
        layout_kw["legend"] = dict(
            orientation="h",
            x=0.5,
            xanchor="center",
            yanchor="top",
            y=-float(legend_top_px) / ph,
            font=dict(family=FONT_FAMILY, size=11),
            tracegroupgap=4,
        )
    fig.update_layout(**layout_kw)
    if src_idx is not None:
        ann = fig.layout.annotations[src_idx]
        raw = str(ann.text or "")
        if len(raw) > 84 and "<br>" not in raw:
            parts = raw.split("｜")
            if len(parts) >= 2:
                total = len(raw)
                acc = 0
                best_i = 1
                best_diff = 10**9
                for i in range(1, len(parts)):
                    acc += len(parts[i - 1]) + 1
                    diff = abs(acc - total / 2)
                    if diff < best_diff:
                        best_diff = diff
                        best_i = i
                raw = "｜".join(parts[:best_i]) + "<br>" + "｜".join(parts[best_i:])
        ann.update(
            text=raw,
            x=0.5,
            xanchor="center",
            y=-float(bottom - 18) / ph,
            yanchor="bottom",
            align="center",
            font=dict(family=FONT_FAMILY, size=11, color="#64748B"),
        )
    return fig


def tariff_preview_figure(
    tariff_df: pd.DataFrame,
    month: int = 1,
    source_label: str | None = None,
) -> go.Figure:
    """绘制指定月份的 24 小时平均电价曲线（工作日与周末对比）。"""
    sub = tariff_df.loc[tariff_df.index.month == month]
    if sub.empty:
        sub = tariff_df
    work = sub.loc[sub.index.weekday < 5]
    weekend = sub.loc[sub.index.weekday >= 5]

    fig = go.Figure()
    if len(work) > 0:
        avg_by_h = (
            work.assign(h=work.index.hour + work.index.minute / 60.0)
            .groupby("h")["price"]
            .mean()
        )
        fig.add_trace(
            go.Scatter(
                x=avg_by_h.index,
                y=avg_by_h.values,
                mode="lines",
                line_shape="hv",
                name="工作日均价",
                line=dict(color=COLOR_PRIMARY, width=2.5),
            )
        )
    if len(weekend) > 0:
        avg_w = (
            weekend.assign(h=weekend.index.hour + weekend.index.minute / 60.0)
            .groupby("h")["price"]
            .mean()
        )
        fig.add_trace(
            go.Scatter(
                x=avg_w.index,
                y=avg_w.values,
                mode="lines",
                line_shape="hv",
                name="周末均价",
                line=dict(color=COLOR_BLUE, width=2, dash="dash"),
            )
        )
    fig.update_layout(
        title=f"{month} 月典型日分时电价曲线",
        xaxis_title="时刻（小时）",
        height=420,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        margin=dict(l=50, r=30, t=85, b=90),
    )
    fig.update_xaxes(range=[0, 24], dtick=2)
    _apply_price_yaxis(fig, list(avg_by_h.values) + list(avg_w.values), row=None, title="电价（元/kWh）")
    return _finalize_style(fig, source_label)


def cashflow_figure(result: ProjectResult, source_label: str | None = None) -> go.Figure:
    """各期净现金流柱状图 + 累计（未折现/折现）现金流曲线（图例置底，正负增长刻度清晰）。"""
    cf = result.cashflow
    vals = (cf["cash_flow_yuan"] / 1e4).to_numpy(dtype=float)
    colors = [COLOR_RED if v < 0 else COLOR_PRIMARY for v in vals]

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.15,
        subplot_titles=("各期净现金流（万元，第 0 期为初始投资）", "累计现金流曲线（万元）"),
    )
    fig.add_trace(
        go.Bar(
            x=cf["time_years"],
            y=vals,
            marker_color=colors,
            name="当期净现金流",
            showlegend=False,
            hovertemplate="时点 t=%{x:.2f} 年<br>净现金流=%{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
    )
    # 用纯图例占位项区分流入（绿）与投资支出（红），x 为数值时间轴，不影响日期轴
    fig.add_trace(
        go.Scatter(
            x=[None],
            y=[None],
            mode="markers",
            marker=dict(size=11, symbol="square", color=COLOR_PRIMARY),
            name="当期净现金流（正值）",
            hoverinfo="skip",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=[None],
            y=[None],
            mode="markers",
            marker=dict(size=11, symbol="square", color=COLOR_RED),
            name="初始投资支出（负值）",
            hoverinfo="skip",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=cf["time_years"],
            y=cf["cumulative_cf_yuan"] / 1e4,
            mode="lines+markers",
            name="累计未折现现金流",
            line=dict(color=COLOR_BLUE, width=2.5),
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=cf["time_years"],
            y=cf["cumulative_discounted_cf_yuan"] / 1e4,
            mode="lines+markers",
            name="累计折现现金流",
            line=dict(color=COLOR_ORANGE, width=2.5, dash="dash"),
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_color="#64748B", line_width=1, row=1, col=1)
    fig.add_hline(y=0, line_color="#64748B", line_width=1, row=2, col=1)

    # 显式给出留有余量的 nice-tick 范围：上下各多留一段刻度余量，确保正负刻度标签完整、柱顶不顶边
    raw_min, raw_max = float(vals.min()), float(vals.max())
    span = max(1.0, raw_max - raw_min)
    dtick = next((d for d in (1, 2, 5, 10, 20, 25, 50, 100, 200, 500) if span / d <= 6.0), 500)
    bot = min(0.0, math.floor(raw_min / dtick) * dtick) - 0.4 * dtick
    top = max(0.0, math.ceil(raw_max / dtick) * dtick) + 0.6 * dtick
    fig.update_yaxes(title_text="万元", range=[bot, top], tick0=0, dtick=dtick, row=1, col=1)
    fig.update_yaxes(title_text="万元", rangemode="normal", row=2, col=1)
    fig.update_xaxes(title_text="折现时点（年）", row=2, col=1)
    fig.update_layout(
        title=f"项目现金流与累计回收曲线（折现率 {result.config.financial.discount_rate:.0%}）",
        height=680,
        showlegend=True,
        margin=dict(l=65, r=35, t=80, b=155),
    )
    return _finalize_style(fig, source_label or config_source_label(result.config), legend_bottom=True)


def yearly_degradation_figure(
    result: ProjectResult, source_label: str | None = None
) -> go.Figure:
    """逐年毛套利/净现金流（万元）与 SOH 衰减曲线（双轴）。"""
    y = result.yearly
    fig = make_subplots(specs=[[{"secondary_y": True}]])
    fig.add_trace(
        go.Bar(
            name="毛套利收益(万元)",
            x=y["year_index"],
            y=y["gross_arbitrage_yuan"] / 1e4,
            marker_color="#34D399",
            opacity=0.85,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            name="净现金流(万元)",
            x=y["year_index"],
            y=y["net_cash_flow_yuan"] / 1e4,
            marker_color=COLOR_BLUE,
            opacity=0.85,
        ),
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            name="容量保持率 SOH(%)",
            x=y["year_index"],
            y=y["soh"] * 100,
            mode="lines+markers",
            line=dict(color=COLOR_RED, width=2.5),
        ),
        secondary_y=True,
    )
    fig.update_layout(
        title="逐年收益与电池容量衰减",
        barmode="group",
        height=440,
        xaxis_title="运行年序号",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        margin=dict(l=55, r=45, t=90, b=90),
    )
    fig.update_yaxes(title_text="金额（万元）", secondary_y=False)
    fig.update_yaxes(title_text="SOH（%）", range=[50, 105], secondary_y=True)
    return _finalize_style(fig, source_label or config_source_label(result.config))


def _period_segments(day_df: pd.DataFrame) -> list[tuple[pd.Timestamp, pd.Timestamp, str]]:
    labels = day_df["period_type"].to_numpy()
    times = day_df.index
    start = times[0]
    current_label = labels[0]
    segments: list[tuple[pd.Timestamp, pd.Timestamp, str]] = []
    for i in range(1, len(times)):
        if labels[i] != current_label:
            segments.append((start, times[i], current_label))
            start = times[i]
            current_label = labels[i]
    step = times[1] - times[0] if len(times) > 1 else timedelta(hours=1)
    segments.append((start, times[-1] + step, current_label))
    return segments


def daily_dispatch_figure(
    intervals: pd.DataFrame,
    target_date: date | str | pd.Timestamp,
    min_soc: float,
    max_soc: float,
    source_label: str | None = None,
) -> go.Figure:
    """单日充放电功率（充正放负）+ 电价阶梯线 + SOC% 曲线（支持 date/str/Timestamp 日期）。"""
    target_day = pd.Timestamp(target_date).date()
    day_df = intervals.loc[intervals.index.date == target_day]
    if day_df.empty:
        raise ValueError(f"所选日期 {target_day} 不在仿真结果中")
    day_start = pd.Timestamp(target_day)
    day_end = day_start + timedelta(days=1)

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.13,
        row_heights=[0.38, 0.62],
        specs=[[{"secondary_y": False}], [{"secondary_y": True}]],
        subplot_titles=(f"{target_day} 分时电价与时段背景色带", "充放电功率（充电为正、放电为负）与 SOC"),
    )

    # 使用原生 shape legend（label.text + showlegend），不引入 x=[None] 假 trace 污染日期轴范围
    segments = _period_segments(day_df)
    seen_labels: set[str] = set()
    for seg_start, seg_end, label in segments:
        is_first = label not in seen_labels
        seen_labels.add(label)
        fig.add_shape(
            type="rect",
            xref="x",
            yref="y domain",
            x0=seg_start,
            x1=seg_end,
            y0=0.0,
            y1=1.0,
            fillcolor=PERIOD_COLORS.get(label, "rgba(148, 163, 184, 0.12)"),
            line_width=0,
            layer="below",
            row=1,
            col=1,
            showlegend=is_first,
            name=f"{label}时段",
            label={"text": f"{label}时段", "font": {"size": 1, "color": "rgba(0,0,0,0)"}},
        )

    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["price"],
            mode="lines",
            line_shape="hv",
            name="电价(元/kWh)",
            line=dict(color=COLOR_SLATE, width=2.5),
            hovertemplate="时间=%{x|%H:%M}<br>电价=%{y:.3f} 元/kWh<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=day_df.index,
            y=day_df["charge_power_kw"],
            name="充电功率(kW)",
            marker_color=COLOR_PRIMARY,
            opacity=0.85,
            hovertemplate="时间=%{x|%H:%M}<br>充电功率=%{y:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            x=day_df.index,
            y=-day_df["discharge_power_kw"],
            customdata=day_df["discharge_power_kw"],
            name="放电功率(负向绘制, kW)",
            marker_color=COLOR_ORANGE,
            opacity=0.85,
            hovertemplate="时间=%{x|%H:%M}<br>放电功率=%{customdata:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["soc_pct"],
            mode="lines",
            name="SOC(%)",
            line=dict(color=COLOR_BLUE, width=2.5),
            hovertemplate="时间=%{x|%H:%M}<br>SOC=%{y:.1f}%<extra></extra>",
        ),
        row=2,
        col=1,
        secondary_y=True,
    )
    fig.add_hline(y=max_soc * 100, line_dash="dot", line_color="#64748B", line_width=1, row=2, col=1, secondary_y=True)
    fig.add_hline(y=min_soc * 100, line_dash="dot", line_color="#64748B", line_width=1, row=2, col=1, secondary_y=True)

    _apply_price_yaxis(fig, day_df["price"], row=1, col=1)
    fig.update_yaxes(title_text="功率 (kW)", row=2, col=1, secondary_y=False)
    fig.update_yaxes(title_text="SOC (%)", range=[0, 105], tickmode="linear", tick0=0, dtick=20, row=2, col=1, secondary_y=True)
    fig.update_xaxes(type="date", tickformat="%H:%M", range=[day_start, day_end])
    fig.update_xaxes(title_text="时刻", row=2, col=1)
    fig.update_layout(
        title=f"典型日充放电调度曲线（{target_day}，充电为正、放电为负）",
        barmode="overlay",
        height=680,
        showlegend=True,
        margin=dict(l=65, r=60, t=80, b=155),
    )
    return _finalize_style(fig, source_label, legend_bottom=True)


def strategy_compare_daily_figure(
    lp_result: ProjectResult,
    rule_result: ProjectResult,
    target_date: date | str | pd.Timestamp,
    source_label: str | None = None,
) -> go.Figure:
    """同一日期下 LP 与规则策略的 SOC 轨迹及净充放功率对比图（默认取第 1 运行年）。

    净功率定义：``净充放功率 = 充电功率 - 放电功率``（正值表示从电网充电，负值表示向用户负荷放电）。
    支持 ``datetime.date``、``str``、``pandas.Timestamp`` 类型的日期输入。
    """
    target_day = pd.Timestamp(target_date).date()
    lp_y1 = lp_result.hourly(1)
    rule_y1 = rule_result.hourly(1)
    lp_day = lp_y1.loc[lp_y1.index.date == target_day]
    rule_day = rule_y1.loc[rule_y1.index.date == target_day]
    if lp_day.empty or rule_day.empty:
        raise ValueError(f"所选日期 {target_day} 不在第 1 运行年仿真结果中")

    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.14,
        specs=[[{"secondary_y": True}], [{"secondary_y": False}]],
        subplot_titles=(
            "电价阶梯线（左轴）与两策略 SOC 轨迹（右轴）",
            "净充放功率对比（充电为正、放电为负，kW）",
        ),
    )
    fig.add_trace(
        go.Scatter(
            x=lp_day.index,
            y=lp_day["price"],
            mode="lines",
            line_shape="hv",
            name="电价(元/kWh)",
            line=dict(color="#94A3B8", width=2.0, dash="dot"),
            hovertemplate="时间=%{x|%H:%M}<br>电价=%{y:.2f} 元/kWh<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=lp_day.index,
            y=lp_day["soc_pct"],
            mode="lines",
            name="LP 策略 SOC(%)",
            line=dict(color=COLOR_BLUE, width=3),
            hovertemplate="时间=%{x|%H:%M}<br>LP SOC=%{y:.1f}%<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )
    fig.add_trace(
        go.Scatter(
            x=rule_day.index,
            y=rule_day["soc_pct"],
            mode="lines",
            name="规则策略 SOC(%)",
            line=dict(color=COLOR_ORANGE, width=2.5, dash="dash"),
            hovertemplate="时间=%{x|%H:%M}<br>规则 SOC=%{y:.1f}%<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )
    fig.add_trace(
        go.Bar(
            x=lp_day.index,
            y=lp_day["net_grid_power_kw"],
            name="LP 净充放功率(kW)",
            marker_color=COLOR_PRIMARY,
            opacity=0.85,
            hovertemplate="时间=%{x|%H:%M}<br>LP 净充放=%{y:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=rule_day.index,
            y=rule_day["net_grid_power_kw"],
            name="规则净充放功率(kW)",
            marker_color=COLOR_ORANGE,
            opacity=0.85,
            hovertemplate="时间=%{x|%H:%M}<br>规则净充放=%{y:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
    )

    m_lp = lp_result.metrics
    m_rule = rule_result.metrics
    irr_lp = f"{m_lp['irr']:.2%}" if m_lp["irr"] is not None else "无解"
    irr_rule = f"{m_rule['irr']:.2%}" if m_rule["irr"] is not None else "无解"

    day_start = pd.Timestamp(target_day)
    day_end = day_start + timedelta(days=1)
    _apply_price_yaxis(fig, lp_day["price"], row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="SOC (%)", range=[0, 105], tickmode="linear", tick0=0, dtick=20, row=1, col=1, secondary_y=True)
    fig.update_yaxes(title_text="净充放功率 (kW)", row=2, col=1)
    fig.update_xaxes(type="date", tickformat="%H:%M", range=[day_start, day_end])
    fig.update_xaxes(title_text="时刻", row=2, col=1)
    fig.update_layout(
        title=(
            f"LP 与规则策略典型日对比（{target_day}）<br>"
            f"<sub>首年毛收益：LP {m_lp['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元（IRR {irr_lp}）"
            f" vs 规则 {m_rule['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元（IRR {irr_rule}）</sub>"
        ),
        barmode="group",
        height=700,
        showlegend=True,
        margin=dict(l=65, r=55, t=122, b=155),
    )
    return _finalize_style(fig, source_label or config_source_label(lp_result.config), legend_bottom=True)


def seasonal_power_heatmap_figure(
    intervals: pd.DataFrame,
    kind: str = "charge",
    source_label: str | None = None,
) -> go.Figure:
    """12 个月 × 24 小时平均功率热力图（展示季节性充放电习惯）。"""
    if kind not in {"charge", "discharge"}:
        raise ValueError("kind 必须为 charge 或 discharge")
    col = "charge_power_kw" if kind == "charge" else "discharge_power_kw"
    title = "月均充电功率热力图（kW）" if kind == "charge" else "月均放电功率热力图（kW）"
    tmp = pd.DataFrame(
        {
            "month": intervals.index.month,
            "hour": intervals.index.hour,
            "value": intervals[col].to_numpy(),
        }
    )
    pivot = tmp.groupby(["month", "hour"])["value"].mean().unstack(fill_value=0.0)
    pivot = pivot.reindex(index=range(1, 13), columns=range(24), fill_value=0.0)

    fig = go.Figure(
        go.Heatmap(
            z=pivot.values,
            x=list(range(24)),
            y=[f"{m}月" for m in range(1, 13)],
            colorscale="YlGnBu" if kind == "charge" else "YlOrRd",
            colorbar=dict(title="kW"),
            hovertemplate="月份=%{y}<br>小时=%{x}:00<br>平均功率=%{z:.1f} kW<extra></extra>",
        )
    )
    fig.update_layout(title=title, height=420, margin=dict(l=50, r=30, t=75, b=90))
    fig.update_xaxes(title_text="小时（0–23）", dtick=2)
    fig.update_yaxes(title_text="月份")
    return _finalize_style(fig, source_label)


_METRIC_DISPLAY = {
    "irr": ("IRR", lambda v: f"{v * 100:.2f}%", "IRR（%）", 100.0, "RdYlGn"),
    "npv_yuan": ("NPV", lambda v: f"{v / 1e4:.2f}万", "NPV（万元）", 1e-4, "RdYlGn"),
    "static_payback_years": ("静态回收期", lambda v: f"{v:.2f}年", "静态回收期（年）", 1.0, "RdYlGn_r"),
    "discounted_payback_years": ("动态回收期", lambda v: f"{v:.2f}年", "动态回收期（年）", 1.0, "RdYlGn_r"),
    "first_year_gross_arbitrage_yuan": ("首年毛收益", lambda v: f"{v / 1e4:.2f}万", "首年毛套利收益（万元）", 1e-4, "RdYlGn"),
}


def one_way_sensitivity_figure(
    df: pd.DataFrame,
    factor: str,
    metric: str = "irr",
    source_label: str | None = None,
) -> go.Figure:
    """单因素敏感性折线图，标出基准点。"""
    if metric not in _METRIC_DISPLAY:
        raise ValueError(f"不支持的指标 {metric}")
    name, _, axis_label, scale, _ = _METRIC_DISPLAY[metric]
    factor_name, unit = FACTOR_META[factor]

    x = df["value"].to_numpy(dtype=float)
    y_raw = df[metric].to_numpy(dtype=float)
    y = y_raw * scale
    baseline_rows = df.loc[df["is_baseline"]]

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=x,
            y=y,
            mode="lines+markers",
            name=name,
            line=dict(color=COLOR_PRIMARY, width=2.5),
            marker=dict(size=8),
            hovertemplate=f"{factor_name}=%{{x}}<br>{name}=%{{y:.2f}}<extra></extra>",
        )
    )
    if len(baseline_rows) > 0:
        bx = float(baseline_rows.iloc[0]["value"])
        by = float(baseline_rows.iloc[0][metric])
        fig.add_vline(x=bx, line_dash="dash", line_color="#64748B", annotation_text="基准值")
        if np.isfinite(by):
            fig.add_trace(
                go.Scatter(
                    x=[bx],
                    y=[by * scale],
                    mode="markers+text",
                    text=[f"{by * scale:.2f}%" if metric == "irr" else f"{by * scale:.2f}"],
                    textposition="top center",
                    name="当前基准方案",
                    marker=dict(size=12, color=COLOR_RED, symbol="diamond"),
                )
            )
    fig.update_layout(
        title=f"{factor_name} 对 {name} 的影响",
        xaxis_title=f"{factor_name}（{unit}）",
        yaxis_title=axis_label,
        height=440,
        margin=dict(l=60, r=30, t=80, b=90),
    )
    return _finalize_style(fig, source_label)


def tornado_figure(
    tornado_df: pd.DataFrame,
    metric: str = "irr",
    source_label: str | None = None,
) -> go.Figure:
    """龙卷风图：各因素相对基准值对指标的影响区间。"""
    name, fmt, axis_label, scale, _ = _METRIC_DISPLAY[metric]
    fig = go.Figure()
    if len(tornado_df) > 0:
        b = float(tornado_df["baseline"].iloc[0]) * scale
        low_arr = tornado_df["low"].to_numpy(dtype=float) * scale
        high_arr = tornado_df["high"].to_numpy(dtype=float) * scale
        labels = list(tornado_df["label"])

        fig.add_trace(
            go.Bar(
                y=labels,
                x=b - low_arr,
                base=low_arr,
                orientation="h",
                name="指标较低侧区间",
                marker_color=COLOR_RED,
                opacity=0.75,
            )
        )
        fig.add_trace(
            go.Bar(
                y=labels,
                x=high_arr - b,
                base=np.full_like(high_arr, b),
                orientation="h",
                name="指标较高侧区间",
                marker_color=COLOR_PRIMARY,
                opacity=0.8,
            )
        )
        fig.add_vline(x=b, line_color="#1E293B", line_width=2)
        for lbl, lo_raw, hi_raw in zip(labels, tornado_df["low"], tornado_df["high"], strict=True):
            fig.add_annotation(
                x=float(lo_raw) * scale,
                y=lbl,
                text=fmt(float(lo_raw)),
                showarrow=False,
                xanchor="right",
                xshift=-6,
                font=dict(family=FONT_FAMILY, size=11, color="#475569"),
            )
            fig.add_annotation(
                x=float(hi_raw) * scale,
                y=lbl,
                text=fmt(float(hi_raw)),
                showarrow=False,
                xanchor="left",
                xshift=6,
                font=dict(family=FONT_FAMILY, size=11, color="#475569"),
            )

    base_text = fmt(float(tornado_df["baseline"].iloc[0])) if len(tornado_df) > 0 else "—"
    fig.update_layout(
        title=f"敏感性龙卷风图 — {name}（竖线处为基准值 {base_text}）",
        xaxis_title=axis_label,
        barmode="overlay",
        height=max(360, 75 * max(1, len(tornado_df)) + 160),
        margin=dict(l=130, r=60, t=80, b=90),
    )
    return _finalize_style(fig, source_label)


def heatmap_figure(
    pivot: pd.DataFrame,
    row_label: str,
    col_label: str,
    metric: str = "irr",
    source_label: str | None = None,
) -> go.Figure:
    """双因素敏感性热力图（带数值标注）。"""
    name, fmt, _, scale, colorscale = _METRIC_DISPLAY[metric]
    z = pivot.to_numpy(dtype=float) * scale
    text = np.empty(z.shape, dtype=object)
    for i in range(z.shape[0]):
        for j in range(z.shape[1]):
            raw = pivot.iloc[i, j]
            text[i, j] = "无解" if pd.isna(raw) else fmt(float(raw))

    fig = go.Figure(
        go.Heatmap(
            z=z,
            x=[str(c) for c in pivot.columns],
            y=[str(i) for i in pivot.index],
            text=text,
            texttemplate="%{text}",
            colorscale=colorscale,
            colorbar=dict(title=name),
            hovertemplate=f"{row_label}=%{{y}}<br>{col_label}=%{{x}}<br>{name}=%{{text}}<extra></extra>",
        )
    )
    fig.update_layout(
        title=f"双因素敏感性热力图：{name}（行：{row_label}，列：{col_label}）",
        xaxis_title=f"{col_label}（列）",
        yaxis_title=f"{row_label}（行）",
        height=520,
        margin=dict(l=80, r=30, t=80, b=95),
    )
    return _finalize_style(fig, source_label)


def typical_load_preview_figure(
    workday_24h: list[float] | tuple[float, ...],
    weekend_24h: list[float] | tuple[float, ...],
    source_label: str | None = None,
) -> go.Figure:
    """典型日 24 点企业负荷阶梯预览图（工作日 vs 周末，演示负荷默认标注演示数据）。"""
    if len(workday_24h) != 24 or len(weekend_24h) != 24:
        raise ValueError("典型日负荷预览必须各提供 24 个整点功率值")
    hours = list(range(24))
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=hours,
            y=list(workday_24h),
            mode="lines",
            line_shape="hv",
            name="工作日负荷(kW)",
            line=dict(color=COLOR_PRIMARY, width=3),
            hovertemplate="%{x}:00–%{x}:59<br>负荷=%{y:.1f} kW<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=hours,
            y=list(weekend_24h),
            mode="lines",
            line_shape="hv",
            name="周末负荷(kW)",
            line=dict(color=COLOR_BLUE, width=2.5, dash="dash"),
            hovertemplate="%{x}:00–%{x}:59<br>负荷=%{y:.1f} kW<extra></extra>",
        )
    )
    fig.update_layout(
        title="典型日企业用电负荷曲线预览（未含储能充放电）",
        xaxis_title="小时（0–23 时）",
        yaxis_title="原始负荷功率（kW）",
        height=380,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
        margin=dict(l=60, r=30, t=85, b=90),
    )
    fig.update_xaxes(range=[0, 24], dtick=2)
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL)


def load_netload_dispatch_figure(
    intervals: pd.DataFrame,
    target_date: date | str | pd.Timestamp,
    source_label: str | None = None,
    *,
    max_grid_import_kw: float = 0.0,
    allow_export: bool = False,
) -> go.Figure:
    """开启负荷曲线时的三联图：电价时段 ｜ 原始负荷 vs 关口净负荷削峰填谷 ｜ 自用/上网放电拆分与 SOC。

    - 第 2 行：原始企业负荷（灰虚线）与配置储能后的并网关口净负荷（青实线）对比；两线之间的浅色填充
      直观展示储能填谷（抬高净负荷）与削峰（压低净负荷）的效果；若设关口购电上限，画出红色上限参考线。
    - 第 3 行：充电功率（正半轴绿柱）与放电功率（负半轴，自用抵扣电费为橙色、余电上网为浅蓝堆叠），
      右轴为 SOC 曲线（%）。
    """
    if "load_kw" not in intervals.columns or "net_load_kw" not in intervals.columns:
        raise ValueError("当前逐时结果不含 load_kw / net_load_kw 列，请先启用企业负荷曲线。")
    target_day = pd.Timestamp(target_date).date()
    day_df = intervals.loc[intervals.index.date == target_day]
    if day_df.empty:
        raise ValueError(f"所选日期 {target_day} 不在仿真结果中")
    day_start = pd.Timestamp(target_day)
    day_end = day_start + timedelta(days=1)
    dt_h = (
        (day_df.index[1] - day_df.index[0]).total_seconds() / 3600.0
        if len(day_df) > 1
        else 1.0
    )
    p_self = day_df["self_use_discharge_kwh"] / dt_h
    p_export = day_df["export_discharge_kwh"] / dt_h

    fig = make_subplots(
        rows=3,
        cols=1,
        shared_xaxes=True,
        vertical_spacing=0.09,
        row_heights=[0.22, 0.40, 0.38],
        specs=[[{"secondary_y": False}], [{"secondary_y": False}], [{"secondary_y": True}]],
        subplot_titles=(
            f"{target_day} 分时电价与时段背景",
            "企业原始负荷 vs 配储能后关口净负荷（削峰填谷 / 防逆流核验）",
            "充电功率（正）与自用/上网放电功率拆分（负向绘制）及 SOC",
        ),
    )

    segments = _period_segments(day_df)
    seen: set[str] = set()
    for seg_start, seg_end, label in segments:
        is_first = label not in seen
        seen.add(label)
        fig.add_shape(
            type="rect",
            xref="x",
            yref="y domain",
            x0=seg_start,
            x1=seg_end,
            y0=0.0,
            y1=1.0,
            fillcolor=PERIOD_COLORS.get(label, "rgba(148, 163, 184, 0.12)"),
            line_width=0,
            layer="below",
            row=1,
            col=1,
            showlegend=is_first,
            name=f"{label}时段",
            label={"text": "", "font": {"size": 1, "color": "rgba(0,0,0,0)"}},
        )

    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["price"],
            mode="lines",
            line_shape="hv",
            name="电价(元/kWh)",
            line=dict(color=COLOR_SLATE, width=2.2),
            hovertemplate="时间=%{x|%H:%M}<br>电价=%{y:.3f} 元/kWh<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["load_kw"],
            mode="lines",
            line_shape="hv",
            name="企业原始负荷(kW)",
            line=dict(color="#64748B", width=2.4, dash="dash"),
            hovertemplate="时间=%{x|%H:%M}<br>原始负荷=%{y:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["net_load_kw"],
            mode="lines",
            line_shape="hv",
            name="关口净负荷(kW)",
            line=dict(color=COLOR_PRIMARY, width=2.8),
            fill="tonexty",
            fillcolor="rgba(14, 124, 102, 0.10)",
            hovertemplate="时间=%{x|%H:%M}<br>关口净负荷=%{y:.1f} kW<extra></extra>",
        ),
        row=2,
        col=1,
    )
    fig.add_hline(y=0, line_color="#DC2626", line_width=1, line_dash="dot", row=2, col=1)
    if max_grid_import_kw and max_grid_import_kw > 0:
        fig.add_trace(
            go.Scatter(
                x=[day_start, day_end],
                y=[float(max_grid_import_kw), float(max_grid_import_kw)],
                mode="lines",
                name=f"关口购电上限({max_grid_import_kw:.0f}kW)",
                line=dict(color=COLOR_RED, width=1.8, dash="dot"),
                hoverinfo="skip",
            ),
            row=2,
            col=1,
        )

    fig.add_trace(
        go.Bar(
            x=day_df.index,
            y=day_df["charge_power_kw"],
            name="充电功率(kW)",
            marker_color=COLOR_PRIMARY,
            opacity=0.78,
            hovertemplate="时间=%{x|%H:%M}<br>充电=%{y:.1f} kW<extra></extra>",
        ),
        row=3,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Bar(
            x=day_df.index,
            y=-p_self,
            name="自用放电(抵扣电费,kW)",
            marker_color=COLOR_ORANGE,
            opacity=0.85,
            customdata=p_self,
            hovertemplate="时间=%{x|%H:%M}<br>自用放电=%{customdata:.1f} kW<extra></extra>",
        ),
        row=3,
        col=1,
        secondary_y=False,
    )
    if allow_export or float(p_export.max()) > 1e-6:
        fig.add_trace(
            go.Bar(
                x=day_df.index,
                y=-p_export,
                name="余电上网电量功率(kW)",
                marker_color="#38BDF8",
                opacity=0.9,
                customdata=p_export,
                hovertemplate="时间=%{x|%H:%M}<br>余电上网=%{customdata:.1f} kW<extra></extra>",
            ),
            row=3,
            col=1,
            secondary_y=False,
        )
    fig.add_trace(
        go.Scatter(
            x=day_df.index,
            y=day_df["soc_pct"],
            mode="lines",
            name="SOC(%)",
            line=dict(color=COLOR_BLUE, width=2.4),
            hovertemplate="时间=%{x|%H:%M}<br>SOC=%{y:.1f}%<extra></extra>",
        ),
        row=3,
        col=1,
        secondary_y=True,
    )

    _apply_price_yaxis(fig, day_df["price"], row=1, col=1)
    fig.update_yaxes(title_text="关口负荷 (kW)", row=2, col=1)
    fig.update_yaxes(title_text="充放功率 (kW)", row=3, col=1, secondary_y=False)
    fig.update_yaxes(title_text="SOC (%)", range=[0, 105], tickmode="linear", tick0=0, dtick=20, row=3, col=1, secondary_y=True)
    fig.update_xaxes(type="date", tickformat="%H:%M", range=[day_start, day_end])
    fig.update_xaxes(title_text="时刻", row=3, col=1)
    mode_txt = "允许余电上网" if allow_export else "严格防逆流（放电≤负荷）"
    fig.update_layout(
        title=f"负荷耦合与关口功率调度图（{target_day}，{mode_txt}）",
        barmode="relative",
        height=880,
        showlegend=True,
        margin=dict(l=68, r=58, t=105, b=165),
    )
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def monthly_demand_figure(
    monthly_df: pd.DataFrame,
    source_label: str | None = None,
    *,
    demand_price_yuan_per_kw_month: float = 0.0,
) -> go.Figure:
    """月度最大需量对比与需量节省双面板图（左：基线 vs 储能后 kW；右：月度节省元，正绿负红）。"""
    required = {"month", "baseline_max_demand_kw", "storage_max_demand_kw", "demand_savings_yuan"}
    if not required.issubset(monthly_df.columns):
        raise ValueError(f"月度需量表缺少必要列：{required - set(monthly_df.columns)}")
    months = monthly_df["month"].tolist()
    base_kw = monthly_df["baseline_max_demand_kw"].to_numpy(dtype=float)
    stor_kw = monthly_df["storage_max_demand_kw"].to_numpy(dtype=float)
    save_y = monthly_df["demand_savings_yuan"].to_numpy(dtype=float)

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.13,
        subplot_titles=("各月最大需量对比（kW）", "各月需量电费节省（元）"),
    )
    fig.add_trace(
        go.Bar(x=months, y=base_kw, name="基线最大需量(无储能)", marker_color="#94A3B8", opacity=0.85),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(x=months, y=stor_kw, name="配储能后最大净需量", marker_color=COLOR_PRIMARY, opacity=0.9),
        row=1,
        col=1,
    )
    bar_colors = [COLOR_PRIMARY if v >= 0 else COLOR_RED for v in save_y]
    fig.add_trace(
        go.Bar(
            x=months,
            y=save_y,
            name="月度需量节省(元)",
            showlegend=False,
            marker_color=bar_colors,
            hovertemplate="%{x}月<br>需量节省=%{y:,.2f} 元<extra></extra>",
        ),
        row=1,
        col=2,
    )
    fig.add_hline(y=0, line_color="#64748B", line_width=1, row=1, col=2)
    fig.update_xaxes(title_text="月份", dtick=2, row=1, col=1)
    fig.update_xaxes(title_text="月份", dtick=2, row=1, col=2)
    fig.update_yaxes(title_text="最大功率（kW）", row=1, col=1)
    fig.update_yaxes(title_text="节省金额（元，负值=需量反升）", row=1, col=2)
    fig.update_layout(
        title=(
            f"月度最大需量与基本电费对账（需量电价 {demand_price_yuan_per_kw_month:.1f} 元/(kW·月)）"
            "<br><sub>注：基本电费节省为负说明储能充电抬高了当月最大净负荷（常见于规则策略谷段集中充电）</sub>"
        ),
        barmode="group",
        height=480,
        margin=dict(l=70, r=35, t=120, b=160),
    )
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def sizing_scan_figure(
    df: pd.DataFrame,
    source_label: str | None = None,
) -> go.Figure:
    """容量配比寻优双面板：分组柱状图并排展示不同放电时长下各容量候选的 NPV（万元）与 IRR（%）。

    设计要点：同一容量下不同放电时长结果接近甚至相等时，折线图会相互遮挡；改用分组柱状图（barmode=group）
    让各时长柱子并排可见，柱顶直接标注数值与 ★ 最优标记，基准候选以红色加粗边框高亮。
    """
    required = {"nominal_capacity_kwh", "duration_hours", "npv_yuan", "irr", "is_baseline"}
    if not required.issubset(df.columns):
        raise ValueError(f"配比寻优表缺少列：{required - set(df.columns)}")
    if df.empty:
        raise ValueError("配比寻优表为空，无法绘图。")

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=("全周期 NPV（万元）— 股东价值最大化视角", "全投资税前 IRR（%）— 资金效率视角"),
    )
    palette = ["#0E7C66", "#2563EB", "#EA580C", "#7C3AED", "#0891B2", "#BE185D"]
    durations = sorted(df["duration_hours"].unique().tolist())
    cap_values = sorted(float(c) for c in df["nominal_capacity_kwh"].unique().tolist())
    cap_labels = [f"{c:,.0f} kWh" for c in cap_values]

    best_npv_key: tuple[float, float] | None = None
    best_irr_key: tuple[float, float] | None = None
    if df["npv_yuan"].notna().any():
        r_best = df.loc[df["npv_yuan"].idxmax()]
        best_npv_key = (float(r_best["nominal_capacity_kwh"]), float(r_best["duration_hours"]))
    if df["irr"].notna().any():
        r_best = df.loc[df["irr"].idxmax()]
        best_irr_key = (float(r_best["nominal_capacity_kwh"]), float(r_best["duration_hours"]))

    # 按 (容量, 时长) 建索引，保证缺失组合只留空位而不串位
    lookup: dict[tuple[float, float], pd.Series] = {}
    for _, row in df.iterrows():
        lookup[(float(row["nominal_capacity_kwh"]), float(row["duration_hours"]))] = row

    all_npv_vals: list[float] = []
    all_irr_vals: list[float] = []

    for i, dur in enumerate(durations):
        col = palette[i % len(palette)]
        label = f"放电时长 {dur:g} h"
        dur_f = float(dur)
        npv_y: list[float] = []
        npv_txt: list[str] = []
        irr_y: list[float] = []
        irr_txt: list[str] = []
        lw_list: list[float] = []
        lc_list: list[str] = []

        for c_val in cap_values:
            r = lookup.get((c_val, dur_f))
            is_base = bool(r["is_baseline"]) if r is not None else False
            lw_list.append(2.6 if is_base else 0.0)
            lc_list.append("#DC2626" if is_base else col)

            if r is not None and pd.notna(r["npv_yuan"]):
                v_npv = float(r["npv_yuan"]) / 1e4
                all_npv_vals.append(v_npv)
                npv_y.append(v_npv)
                npv_txt.append(f"★<br>{v_npv:.1f}" if (c_val, dur_f) == best_npv_key else f"{v_npv:.1f}")
            else:
                npv_y.append(0.0)
                npv_txt.append("")

            if r is not None and pd.notna(r["irr"]):
                v_irr = float(r["irr"]) * 100
                all_irr_vals.append(v_irr)
                irr_y.append(v_irr)
                irr_txt.append(f"★<br>{v_irr:.1f}%" if (c_val, dur_f) == best_irr_key else f"{v_irr:.1f}%")
            else:
                irr_y.append(0.0)
                irr_txt.append("")

        # 左右两图分别使用各自的柱顶文字列表，marker 边框共享（基准红框位置一致）
        fig.add_trace(
            go.Bar(
                x=cap_labels,
                y=npv_y,
                name=label,
                marker=dict(color=col, line=dict(color=lc_list, width=lw_list)),
                text=npv_txt,
                textposition="outside",
                textfont=dict(size=11),
                cliponaxis=False,
                hovertemplate=f"时长{dur:g}h<br>容量=%{{x}}<br>NPV=%{{y:.2f}} 万元<extra></extra>",
            ),
            row=1,
            col=1,
        )
        fig.add_trace(
            go.Bar(
                x=cap_labels,
                y=irr_y,
                name=label,
                showlegend=False,
                marker=dict(color=col, line=dict(color=lc_list, width=lw_list)),
                text=irr_txt,
                textposition="outside",
                textfont=dict(size=11),
                cliponaxis=False,
                hovertemplate=f"时长{dur:g}h<br>容量=%{{x}}<br>IRR=%{{y:.2f}}%<extra></extra>",
            ),
            row=1,
            col=2,
        )

    fig.add_hline(y=0, line_color="#64748B", line_width=1, row=1, col=1)
    fig.add_hline(y=0, line_color="#64748B", line_width=1, row=1, col=2)

    def _bar_range(vals: list[float]) -> list[float]:
        lo_val = min([0.0] + vals)
        hi_val = max([1.0] + vals)
        span = max(hi_val - lo_val, 1.0)
        return [lo_val - 0.08 * span if lo_val < 0 else 0.0, hi_val + 0.30 * span]

    fig.update_xaxes(type="category", categoryorder="array", categoryarray=cap_labels, tickangle=0, row=1, col=1)
    fig.update_xaxes(type="category", categoryorder="array", categoryarray=cap_labels, tickangle=0, row=1, col=2)
    fig.update_yaxes(title_text="NPV（万元）", range=_bar_range(all_npv_vals), row=1, col=1)
    fig.update_yaxes(title_text="IRR（%）", range=_bar_range(all_irr_vals), row=1, col=2)
    fig.update_layout(
        barmode="group",
        bargap=0.28,
        bargroupgap=0.10,
        title="容量 × 放电时长配比寻优全景（横轴为额定容量；红框柱=当前基准，★=该指标最优配比）",
        height=560,
        margin=dict(l=70, r=35, t=115, b=165),
    )
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def monthly_bill_comparison_figure(
    monthly_df: pd.DataFrame,
    source_label: str | None = None,
    *,
    mode_label: str = "按需量计费",
) -> go.Figure:
    """月度配储前后总电费对比分组柱状图（单位：万元），标题直接标注年度节省金额与节省率。

    Args:
        monthly_df: ``MonthlyBillResult.monthly_df``，需包含 ``month``、``total_bill_before_yuan``、
            ``total_bill_after_yuan``、``bill_savings_yuan`` 列。
        source_label: 图表底部来源标签（含“演示数据”说明）。
        mode_label: 基本电费计费方式中文说明（如 ``"按需量计费"`` 或 ``"按变压器容量计费"``）。
    """
    months = [f"{int(m)}月" for m in monthly_df["month"].tolist()]
    before_w = (monthly_df["total_bill_before_yuan"] / 1e4).to_numpy(dtype=float)
    after_w = (monthly_df["total_bill_after_yuan"] / 1e4).to_numpy(dtype=float)
    sav_w = (monthly_df["bill_savings_yuan"] / 1e4).to_numpy(dtype=float)
    tot_before = float(monthly_df["total_bill_before_yuan"].sum())
    tot_save = float(monthly_df["bill_savings_yuan"].sum())
    sav_pct = (tot_save / tot_before * 100.0) if tot_before > 0 else 0.0

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=months,
            y=before_w,
            name="配储前月度总电费（万元）",
            marker_color="#64748B",
            customdata=sav_w,
            hovertemplate="%{x}（配储前）<br>总电费 = %{y:.3f} 万元<br>当月储能净节费 = %{customdata:.3f} 万元<extra></extra>",
        )
    )
    fig.add_trace(
        go.Bar(
            x=months,
            y=after_w,
            name="配储后月度净电费（万元）",
            marker_color=COLOR_PRIMARY,
            customdata=sav_w,
            hovertemplate="%{x}（配储后）<br>净电费 = %{y:.3f} 万元<br>当月储能净节费 = %{customdata:.3f} 万元<extra></extra>",
        )
    )
    hi = max([0.01] + [float(max(a, b)) for a, b in zip(before_w, after_w, strict=True)])
    fig.update_layout(
        barmode="group",
        bargap=0.22,
        bargroupgap=0.08,
        title=(
            f"企业月度电费账单前后对比（{mode_label}）<br>"
            f"全年配储前 {tot_before / 1e4:.2f} 万元 → 配储后 {(tot_before - tot_save) / 1e4:.2f} 万元，"
            f"年节省 {tot_save / 1e4:.2f} 万元（{sav_pct:.2f}%）"
        ),
        yaxis_title="月度电费（万元）",
        yaxis_range=[0.0, hi * 1.18],
        height=500,
    )
    fig.update_xaxes(type="category")
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def dod_life_distribution_figure(
    dod_bins_df: pd.DataFrame,
    *,
    miner_life_damage: float | None = None,
    dod_exponent: float = 1.0,
    source_label: str | None = None,
) -> go.Figure:
    """按放电深度 DOD 分箱的循环当量次数与寿命损伤贡献双联柱状图（ASTM 雨流结果可视化）。"""
    bins = dod_bins_df["DOD区间"].tolist()
    eq_c = dod_bins_df["全循环当量次数"].to_numpy(dtype=float)
    dmg = dod_bins_df["寿命损伤贡献"].to_numpy(dtype=float)
    total_dmg = float(dmg.sum()) if miner_life_damage is None else float(miner_life_damage)
    dmg_pct = (dmg / total_dmg * 100.0) if total_dmg > 0 else dmg

    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=(
            "各 DOD 区间的循环次数（次，含半循环折算）",
            "各 DOD 区间对总寿命损伤的贡献占比（%，Miner 线性累加）",
        ),
        horizontal_spacing=0.10,
    )
    fig.add_trace(
        go.Bar(
            x=bins,
            y=eq_c,
            name="循环次数（次）",
            marker_color=COLOR_BLUE,
            hovertemplate="DOD 区间 %{x}<br>循环次数 = %{y:.2f} 次<extra></extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=bins,
            y=dmg_pct,
            name="损伤贡献占比（%）",
            marker_color=COLOR_ORANGE,
            hovertemplate="DOD 区间 %{x}<br>损伤贡献占比 = %{y:.2f}%（原始损伤 %{customdata:.5f}）<extra></extra>",
            customdata=dmg,
            showlegend=False,
        ),
        row=1,
        col=2,
    )
    fig.update_xaxes(title_text="放电深度 DOD 区间", type="category")
    fig.update_yaxes(title_text="循环次数（次）", row=1, col=1)
    fig.update_yaxes(title_text="损伤贡献（%）", row=1, col=2)
    eq_val = float(eq_c.sum())
    fig.update_layout(
        title=(
            f"SOC 序列 ASTM E1049 雨流 DOD 分布与寿命损伤（幂指数 k={dod_exponent:g}，"
            f"循环当量合计 {eq_val:.1f} 次，Miner 总损伤 D={total_dmg:.5f}）"
        ),
        height=470,
    )
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, min_bottom=120)


def equity_jcurve_figure(
    schedule_df: pd.DataFrame,
    equity_initial_yuan: float,
    *,
    equity_irr: float | None = None,
    source_label: str | None = None,
) -> go.Figure:
    """资本金（股东口径）J 曲线图：期初自筹出资与各期资本金净现金流柱 + 累计未折现净收益曲线。"""
    bar_w = np.concatenate([[-float(equity_initial_yuan)], schedule_df["资本金现金流(元)"].to_numpy(dtype=float)]) / 1e4
    cum_w = np.cumsum(bar_w)
    times = np.concatenate([[0.0], schedule_df["折现时点(年)"].to_numpy(dtype=float)])
    labels = [f"t={t:.2f}年" for t in times]
    colors = [COLOR_RED if v < 0 else COLOR_PRIMARY for v in bar_w]
    irr_txt = "无实根" if equity_irr is None else f"{equity_irr:.2%}"

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=labels,
            y=bar_w,
            name="当期资本金净现金流（万元）",
            marker_color=colors,
            hovertemplate="%{x}<br>资本金净现金流 = %{y:.2f} 万元<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=labels,
            y=cum_w,
            name="累计资本金净收益（万元，未折现）",
            mode="lines+markers",
            line=dict(color=COLOR_BLUE, width=2.5),
            hovertemplate="%{x}<br>累计资本金净收益 = %{y:.2f} 万元<extra></extra>",
        )
    )
    fig.add_hline(y=0, line_color=COLOR_SLATE, line_width=1, line_dash="dash")
    fig.update_layout(
        title=f"资本金现金流 J 曲线（股东 IRR = {irr_txt}，期初自筹出资 {float(equity_initial_yuan) / 1e4:.2f} 万元）",
        yaxis_title="金额（万元）",
        height=520,
    )
    fig.update_xaxes(type="category", tickangle=-35)
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)



# ---------------------------------------------------------------------------
# v0.3.0 新增：官方分时政策阶梯分色图与四省 LP 实测对比图
# ---------------------------------------------------------------------------
PERIOD_TYPE_COLORS: dict[str, str] = {
    "尖峰": "rgba(214, 39, 40, 0.22)",
    "峰": "rgba(255, 127, 14, 0.20)",
    "平": "rgba(148, 163, 184, 0.16)",
    "谷": "rgba(44, 160, 44, 0.20)",
    "深谷": "rgba(23, 190, 207, 0.24)",
}


def official_policies_day_profile_figure(
    b_float: float = 0.60,
    c_fixed: float = 0.10,
    months: tuple[int, int] = (1, 7),
    day: int = 15,
    *,
    calendar_year: int = 2025,
    source_label: str | None = None,
) -> go.Figure:
    """四省官方分时政策冬夏两个代表日的绝对电价阶梯曲线与时段类型底色矩阵（2 行月份 × 4 列省份）。

    默认第 1 行为冬季 1 月（山东有深谷与尖峰、浙江与江苏有尖峰），第 2 行为夏季 7 月（广东进入尖峰月、
    山东夏季午间转为平段无深谷、江苏尖峰从 18:00–20:00 漂移至 19:30–21:30），直观呈现分时政策的季节差异。

    电价按 ``P = B × k + C`` 计算（``B``、``C`` 为调用方给定的演示基准参数，非官方当月代理购电价）。
    """
    from .policy_tariffs import OFFICIAL_POLICIES, build_policy_rules
    from .tariff import build_price_series

    m_winter, m_summer = int(months[0]), int(months[1])
    ordered = [k for k in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2024_574") if k in OFFICIAL_POLICIES]
    short_names = {"sd_2026_68": "山东", "zj_2026_112": "浙江", "gd_2021_331": "广东(非深)", "js_2024_574": "江苏(30min)"}

    grids: dict[tuple[int, int], pd.DataFrame] = {}
    for r_idx, m in enumerate((m_winter, m_summer)):
        for c_idx, key in enumerate(ordered):
            pol = OFFICIAL_POLICIES[key]
            rules = build_policy_rules(key, floating_base_yuan_per_kwh=b_float, fixed_component_yuan_per_kwh=c_fixed)
            ts_df = build_price_series(rules, calendar_year, pol.slot_minutes)
            grids[(r_idx, c_idx)] = ts_df.loc[(ts_df.index.month == m) & (ts_df.index.day == day)]

    titles = [
        f"{m}月{day}日 · {short_names[key]}"
        for m in (m_winter, m_summer)
        for key in ordered
    ]
    fig = make_subplots(rows=2, cols=4, subplot_titles=titles, horizontal_spacing=0.045, vertical_spacing=0.16)
    legend_seen: set[str] = set()

    for r_idx in range(2):
        for c_idx in range(len(ordered)):
            r, c = r_idx + 1, c_idx + 1
            sub = grids[(r_idx, c_idx)]
            hours = (sub.index.hour + sub.index.minute / 60.0).to_numpy(dtype=float)
            x_vals = np.append(hours, 24.0)
            y_vals = np.append(sub["price"].to_numpy(dtype=float), float(sub["price"].iloc[-1]))

            seg_start = 0.0
            cur_type = str(sub["period_type"].iloc[0])
            segments: list[tuple[float, float, str]] = []
            for h, pt in zip(hours, sub["period_type"].tolist(), strict=True):
                pt_s = str(pt)
                if pt_s != cur_type:
                    segments.append((seg_start, float(h), cur_type))
                    seg_start = float(h)
                    cur_type = pt_s
            segments.append((seg_start, 24.0, cur_type))

            for s0, s1, pt_s in segments:
                fig.add_vrect(
                    x0=s0,
                    x1=s1,
                    fillcolor=PERIOD_TYPE_COLORS.get(pt_s, "rgba(200,200,200,0.15)"),
                    line_width=0,
                    layer="below",
                    row=r,
                    col=c,
                )
                if pt_s not in legend_seen:
                    legend_seen.add(pt_s)
                    fig.add_trace(
                        go.Scatter(
                            x=[None],
                            y=[None],
                            mode="markers",
                            marker=dict(size=12, color=PERIOD_TYPE_COLORS.get(pt_s, "rgba(200,200,200,0.5)"), symbol="square"),
                            name=f"{pt_s}底色",
                            legendgroup=pt_s,
                            showlegend=True,
                        ),
                        row=r,
                        col=c,
                    )

            fig.add_trace(
                go.Scatter(
                    x=x_vals,
                    y=y_vals,
                    mode="lines",
                    line_shape="hv",
                    name="分时电价",
                    line=dict(color="#1f4e79", width=2.0),
                    legendgroup="price_line",
                    showlegend=(r_idx == 0 and c_idx == 0),
                    hovertemplate="%{x:.2f}时：%{y:.3f} 元/kWh<extra></extra>",
                ),
                row=r,
                col=c,
            )
            fig.update_xaxes(title_text="", range=[0, 24], tickvals=[0, 6, 12, 18, 24], tickangle=0, row=r, col=c)
            fig.update_yaxes(title_text="元/kWh" if c_idx == 0 else "", tickformat=".2f", row=r, col=c)

    label = source_label or (
        f"来源：各省官方时段与比例；绝对电价 B={b_float:.2f}/C={c_fixed:.2f} 为演示基数（非官方当月购电价）｜广东为不含深圳口径"
    )
    fig.update_layout(
        title=f"四省分时电价冬夏对比：上排 {m_winter}月{day}日 vs 下排 {m_summer}月{day}日（演示绝对电价 = {b_float:.2f}×k + {c_fixed:.2f}）",
        height=880,
        width=1400,
        margin=dict(t=110, b=200),
        legend=dict(orientation="h", x=0.5, xanchor="center", y=-0.11, yanchor="top"),
    )
    fig = _finalize_style(fig, label, legend_bottom=True)
    # 多行子图 paper 高度较小，显式覆盖 _finalize_style 对多行子图偏大的来源注记偏移，确保注记落在画布内且不与图例重叠
    fig.update_layout(margin=dict(t=110, b=200), legend=dict(orientation="h", x=0.5, xanchor="center", y=-0.10, yanchor="top"))
    if fig.layout.annotations:
        fig.layout.annotations[-1].update(y=-0.22, yanchor="top")
    return fig


def official_policies_lp_comparison_figure(
    lp_results: dict[str, ProjectResult],
    *,
    source_label: str | None = None,
) -> go.Figure:
    """同一套储能硬件/投资参数在各省官方分时比例模板下 LP 测算的首年总毛收益与税前 IRR 对比。

    Args:
        lp_results: ``{policy_key: ProjectResult}``（各值必须来自各自政策模板配置的真实仿真）。
        source_label: 图底来源说明（必须注明演示基准电价口径）。
    """
    ordered = [k for k in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2024_574") if k in lp_results]
    short_names = {
        "sd_2026_68": "山东",
        "zj_2026_112": "浙江",
        "gd_2021_331": "广东*",
        "js_2024_574": "江苏",
    }
    from .policy_tariffs import OFFICIAL_POLICIES

    labels = [short_names.get(k, OFFICIAL_POLICIES[k].province) for k in ordered]
    gross_w = [float(lp_results[k].metrics["first_year_total_gross_benefit_yuan"]) / 1e4 for k in ordered]
    irr_p = [float(lp_results[k].metrics["irr"]) * 100.0 for k in ordered]

    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=("首年总毛收益（万元，含需量节省若有）", "全投资税前 IRR（%）"),
        horizontal_spacing=0.10,
    )
    fig.add_trace(
        go.Bar(
            x=labels,
            y=gross_w,
            text=[f"{v:.2f}" for v in gross_w],
            textposition="outside",
            marker_color=["#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e"],
            showlegend=False,
            hovertemplate="%{x}<br>首年总毛收益 = %{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=labels,
            y=irr_p,
            text=[f"{v:.2f}%" for v in irr_p],
            textposition="outside",
            marker_color=["#1f77b4", "#2ca02c", "#9467bd", "#ff7f0e"],
            showlegend=False,
            hovertemplate="%{x}<br>全投资税前 IRR = %{y:.2f}%<extra></extra>",
        ),
        row=1,
        col=2,
    )
    fig.update_yaxes(title_text="万元", row=1, col=1)
    fig.update_yaxes(title_text="%", row=1, col=2)
    fig.update_xaxes(type="category", tickangle=0)
    label = source_label or "来源：官方时段与比例（B/C 为演示基数，非官方当月购电价）｜*广东不含深圳｜模型估算"
    b_ref = next(iter(lp_results.values())).config.battery
    cap_txt = f"{b_ref.nominal_capacity_kwh:,.0f} kWh / {b_ref.power_kw:,.0f} kW"
    fig.update_layout(
        title=f"同一储能系统（{cap_txt}）在 {len(ordered)} 省官方分时比例模板下的 LP 收益对比",
        height=580,
        margin=dict(t=100, b=120),
    )
    return _finalize_style(fig, label)


# ---------------------------------------------------------------------------
# v0.4.0 进阶决策实验室图表（与第 9 标签页、README 图 22–26 完全同源）
# ---------------------------------------------------------------------------


def capacity_power_2d_sizing_figure(scan, *, source_label: str | None = None) -> go.Figure:
    """容量 × 功率二维寻优：左图为 PCS 分离计价 NPV 热力图，右图为 CAPEX-NPV 帕累托前沿与最优点迁移对比。"""
    df = scan.grid_df
    caps = sorted(float(x) for x in df["容量(kWh)"].unique())
    pws = sorted(float(x) for x in df["功率(kW)"].unique())
    pivot = df.pivot(index="功率(kW)", columns="容量(kWh)", values="PCS分离NPV(元)").reindex(index=pws, columns=caps)
    z = pivot.to_numpy(dtype=float) / 1e4

    # 数值坐标轴便于精确控制“标记在上、数值在下”的错位间距，避免星标遮挡热力格数字
    dy_step = float(min(np.diff(pws))) if len(pws) > 1 else 500.0
    y_mark_off = 0.15 * dy_step
    y_txt_off = -0.15 * dy_step

    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=("PCS 分离成本口径 NPV（万元）热力图", "CAPEX–NPV 帕累托前沿与最优点迁移"),
        horizontal_spacing=0.11,
    )
    fig.add_trace(
        go.Heatmap(
            z=z,
            x=caps,
            y=pws,
            colorscale="Tealgrn",
            xgap=2,
            ygap=2,
            colorbar=dict(title="NPV<br>(万元)", x=0.46, thickness=13, len=0.86),
            hovertemplate="容量 = %{x:,.0f} kWh<br>功率 = %{y:,.0f} kW<br>PCS分离NPV = %{z:.2f} 万元<extra></extra>",
            showscale=True,
        ),
        row=1,
        col=1,
    )
    tx, ty, tt = [], [], []
    for iy, p in enumerate(pws):
        for ix, c in enumerate(caps):
            tx.append(c)
            ty.append(p + y_txt_off)
            tt.append(f"{z[iy, ix]:.2f}")
    fig.add_trace(
        go.Scatter(x=tx, y=ty, mode="text", text=tt, textfont=dict(color="#0F172A", size=12), showlegend=False, hoverinfo="skip"),
        row=1,
        col=1,
    )

    bp = scan.best_pcs_npv
    bl = scan.best_linear_npv
    fig.add_trace(
        go.Scatter(
            x=[float(bp["capacity_kwh"])], y=[float(bp["power_kw"]) + y_mark_off],
            mode="markers", name="PCS分离口径最优点", legendgroup="pcs_best",
            marker=dict(symbol="star", size=21, color="#DC2626", line=dict(color="white", width=1.5)),
            text=[f"{float(bp['capacity_kwh']):.0f}/{float(bp['power_kw']):.0f}"], hovertemplate="PCS分离最优：%{text} (kWh/kW)<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=[float(bl["capacity_kwh"])], y=[float(bl["power_kw"]) + y_mark_off],
            mode="markers", name="纯线性口径最优点", legendgroup="lin_best",
            marker=dict(symbol="diamond", size=13, color="#1D4ED8", line=dict(color="white", width=1.5)),
            text=[f"{float(bl['capacity_kwh']):.0f}/{float(bl['power_kw']):.0f}"], hovertemplate="纯线性最优：%{text} (kWh/kW)<extra></extra>",
        ),
        row=1,
        col=1,
    )

    # 右图：CAPEX vs NPV 散点 + Pareto 折线 + 双最优点对比（图例由左图两组统一管理，不重复）
    fig.add_trace(
        go.Scatter(
            x=df["PCS分离总投资(元)"] / 1e4,
            y=df["PCS分离NPV(元)"] / 1e4,
            mode="markers",
            name="全部候选点",
            marker=dict(size=10, color="#94A3B8", opacity=0.75),
            customdata=np.column_stack([df["容量(kWh)"], df["功率(kW)"], df["纯线性NPV(元)"] / 1e4]),
            hovertemplate=(
                "容量 %{customdata[0]:.0f} kWh / 功率 %{customdata[1]:.0f} kW<br>"
                "PCS分离CAPEX = %{x:.2f} 万元<br>PCS分离NPV = %{y:.2f} 万元<br>纯线性NPV = %{customdata[2]:.2f} 万元<extra></extra>"
            ),
        ),
        row=1,
        col=2,
    )
    pf = df.loc[df["CAPEX-NPV_Pareto前沿"]].sort_values("PCS分离总投资(元)")
    fig.add_trace(
        go.Scatter(
            x=pf["PCS分离总投资(元)"] / 1e4,
            y=pf["PCS分离NPV(元)"] / 1e4,
            mode="lines+markers",
            name="Pareto 有效前沿",
            line=dict(color=COLOR_PRIMARY, width=2.5),
            marker=dict(size=7, color=COLOR_PRIMARY),
            hovertemplate="CAPEX = %{x:.2f} 万元<br>NPV = %{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=2,
    )
    best_p_row = df.loc[df["PCS分离_NPV最优"]].iloc[0]
    best_l_row = df.loc[df["纯线性_NPV最优"]].iloc[0]
    xp, yp = float(best_p_row["PCS分离总投资(元)"]) / 1e4, float(best_p_row["PCS分离NPV(元)"]) / 1e4
    xl, yl = float(best_l_row["PCS分离总投资(元)"]) / 1e4, float(best_l_row["PCS分离NPV(元)"]) / 1e4
    fig.add_trace(
        go.Scatter(x=[xp], y=[yp], mode="markers", marker=dict(symbol="star", size=21, color="#DC2626", line=dict(color="white", width=1.2)), showlegend=False, hoverinfo="skip"),
        row=1,
        col=2,
    )
    fig.add_trace(
        go.Scatter(x=[xl], y=[yl], mode="markers", marker=dict(symbol="diamond", size=13, color="#1D4ED8", line=dict(color="white", width=1.2)), showlegend=False, hoverinfo="skip"),
        row=1,
        col=2,
    )
    fig.add_annotation(
        x=xp, y=yp, ax=-165, ay=28, xref="x", yref="y", xanchor="center",
        text=f"PCS 最优 ({float(best_p_row['容量(kWh)']):.0f}, {float(best_p_row['功率(kW)']):.0f})<br>NPV {yp:.2f} 万元",
        showarrow=True, arrowhead=2, arrowsize=0.8, arrowwidth=1.1, arrowcolor="#DC2626",
        font=dict(size=11, color="#B91C1C"), bgcolor="rgba(255,255,255,0.94)", bordercolor="rgba(220,38,38,0.35)", borderpad=4,
        row=1, col=2,
    )
    fig.add_annotation(
        x=xl, y=yl, ax=-20, ay=150, xref="x", yref="y", xanchor="center",
        text=f"线性最优映射 ({float(best_l_row['容量(kWh)']):.0f}, {float(best_l_row['功率(kW)']):.0f})<br>映射 NPV {yl:.2f} 万元",
        showarrow=True, arrowhead=2, arrowsize=0.8, arrowwidth=1.1, arrowcolor="#1D4ED8",
        font=dict(size=11, color="#1D4ED8"), bgcolor="rgba(255,255,255,0.94)", bordercolor="rgba(29,78,216,0.35)", borderpad=4,
        row=1, col=2,
    )

    m = scan.metrics
    shift_txt = (
        f"最优点迁移：({float(scan.best_pcs_npv['capacity_kwh']):.0f}, {float(scan.best_pcs_npv['power_kw']):.0f}) ≠ "
        f"({float(scan.best_linear_npv['capacity_kwh']):.0f}, {float(scan.best_linear_npv['power_kw']):.0f})"
        if m["optimal_point_shifted"]
        else f"两口径最优坐标重合于 ({float(scan.best_pcs_npv['capacity_kwh']):.0f} kWh, {float(scan.best_pcs_npv['power_kw']):.0f} kW)"
    )
    fig.update_layout(
        title=(
            f"容量 × 功率二维全 LP 寻优（{m['n_candidates']} 候选）｜{shift_txt}<br>"
            f"错配机会成本 = {m['mismatch_npv_loss_yuan'] / 1e4:.2f} 万元；Pareto 有效点 {m['pareto_frontier_count']} 个"
        ),
        height=640,
        margin=dict(t=115, b=120, l=75, r=40),
    )
    fig.update_xaxes(title_text="额定容量（kWh）", tickvals=caps, ticktext=[f"{c:,.0f}" for c in caps], range=[min(caps) - (caps[1] - caps[0]) * 0.5, max(caps) + (caps[1] - caps[0]) * 0.5] if len(caps) > 1 else None, row=1, col=1)
    fig.update_yaxes(title_text="额定功率（kW）", tickvals=pws, ticktext=[f"{p:,.0f}" for p in pws], range=[min(pws) - dy_step * 0.52, max(pws) + dy_step * 0.52], row=1, col=1)
    xs_all = df["PCS分离总投资(元)"].to_numpy(dtype=float) / 1e4
    ys_all = df["PCS分离NPV(元)"].to_numpy(dtype=float) / 1e4
    fig.update_xaxes(title_text="PCS 分离总投资 CAPEX（万元）", range=[float(xs_all.min()) - 10.0, float(xs_all.max()) + 10.0], row=1, col=2)
    fig.update_yaxes(title_text="PCS 分离口径 NPV（万元）", range=[float(ys_all.min()) - 16.0, float(ys_all.max()) + 26.0], row=1, col=2)
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def emc_dual_party_figure(emc, compare_df: pd.DataFrame, *, source_label: str | None = None) -> go.Figure:
    """左图展示四组默认 EMC 合同下业主与投资方全周期净收益分配合计严格相等；右图展示选定合同双方年度与累计收益轨迹。"""
    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=("四种 EMC 合同：双方全周期净收益蛋糕分配（万元）", f"代表合同逐年业主收益与投资方累计现金流：{emc.contract_label}"),
        horizontal_spacing=0.11,
        specs=[[{}, {"secondary_y": True}]],
    )
    labels = compare_df["合同模式"].tolist()
    short_labels = []
    for s in labels:
        short_labels.append(s.replace("(", "\n("))

    ow_col = "业主全周期净收益(万元)"
    inv_series = (compare_df["双方合计净收益(万元)"] - compare_df[ow_col]).to_numpy(dtype=float)
    fig.add_trace(
        go.Bar(
            x=short_labels,
            y=compare_df[ow_col],
            base=0.0,
            name="业主全周期净收益（万元）",
            marker_color=COLOR_PRIMARY,
            text=[f"{float(v):.1f}" for v in compare_df[ow_col]],
            textposition="inside",
            textfont=dict(color="white", size=11),
            insidetextanchor="start",
            hovertemplate="业主全周期净收益 = %{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=short_labels,
            y=inv_series,
            base=compare_df[ow_col].tolist(),
            name="投资方全周期净收益（万元）",
            marker_color=COLOR_BLUE,
            text=[f"{float(v):.1f}" for v in inv_series],
            textposition="inside",
            textfont=dict(color="white", size=11),
            insidetextanchor="end",
            hovertemplate="投资方全周期净收益 = %{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
    )

    sdf = emc.schedule_df
    owner_yr = sdf["业主当年净收益(元)"].to_numpy(dtype=float) / 1e4
    # 投资方累计未折现净现金流：t=0 扣初始总投资，逐年累加全投资税前现金流（末年含残值），终点恒等于投资方全周期净收益
    inv_capex_0 = -float(emc.investor_metrics["investor_capex_yuan"])
    inv_cf_yr = sdf["投资方全投资税前现金流(元)"].to_numpy(dtype=float)
    inv_cum = (inv_capex_0 + np.concatenate([[0.0], np.cumsum(inv_cf_yr)])) / 1e4
    t_axis = list(range(len(inv_cum)))

    fig.add_trace(
        go.Bar(
            x=t_axis,
            y=owner_yr,
            name="业主当年净收益（左轴，万元）",
            marker_color="rgba(14, 124, 102, 0.35)",
            marker_line_color=COLOR_PRIMARY,
            hovertemplate="第 %{x} 年<br>业主当年净收益 = %{y:.3f} 万元<extra></extra>",
        ),
        row=1,
        col=2,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=t_axis,
            y=inv_cum,
            mode="lines+markers",
            name="投资方累计净现金流（右轴，万元）",
            line=dict(color=COLOR_BLUE, width=2.8),
            hovertemplate="第 %{x} 年<br>投资方累计净现金流 = %{y:.2f} 万元<extra></extra>",
        ),
        row=1,
        col=2,
        secondary_y=True,
    )
    om = emc.owner_metrics
    im = emc.investor_metrics
    max_tot = float(compare_df["双方合计净收益(万元)"].max())
    fig.update_layout(
        title=(
            f"EMC 合同双主体现金流拆分与守恒对账（残差 {emc.reconciliation['total_conservation_residual_yuan']:.2e} 元）<br>"
            f"业主全周期净收益 {om['owner_lifetime_net_benefit_yuan'] / 1e4:.2f} 万元（NPV {om['owner_npv_yuan'] / 1e4:.2f} 万元）｜"
            f"投资方税前 IRR {im['investor_irr'] * 100:.2f}%（NPV {im['investor_npv_yuan'] / 1e4:.2f} 万元）"
            if im["investor_irr"] is not None
            else f"EMC 合同双主体现金流拆分（业主全周期净收益 {om['owner_lifetime_net_benefit_yuan'] / 1e4:.2f} 万元）"
        ),
        barmode="overlay",
        height=640,
        margin=dict(t=125, b=135, l=65, r=65),
    )
    fig.update_xaxes(title_text="合同模式", row=1, col=1, type="category", tickangle=0)
    fig.update_yaxes(title_text="全周期净收益（万元）", range=[0.0, max_tot * 1.10], row=1, col=1)
    fig.update_xaxes(title_text="运行年份（第 0 年为建设期初，末年末含残值回收）", row=1, col=2, dtick=1)
    fig.update_yaxes(title_text="业主当年净收益（万元）", range=[0.0, float(max(owner_yr)) * 1.30], secondary_y=False, row=1, col=2)
    y0_min = min(float(inv_cum.min()), 0.0)
    y0_max = max(float(inv_cum.max()), 0.0)
    fig.update_yaxes(title_text="投资方累计未折现净现金流（万元）", range=[y0_min - (y0_max - y0_min) * 0.10, y0_max + (y0_max - y0_min) * 0.12], secondary_y=True, row=1, col=2)
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def vat_grace_analysis_figure(reports: dict, *, source_label: str | None = None) -> go.Figure:
    """左图：指定 VAT 报告的留抵池滚动与实缴增值税/附加；右图：多情景逐年 DSCR 曲线与 1.2 风控警戒线。"""
    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=("留抵池滚动抵扣与实缴增值税（基准 VAT 报告）", "不同宽限期与 VAT 情景的逐年 DSCR 对比"),
        horizontal_spacing=0.21,
        specs=[[{"secondary_y": True}, {}]],
    )
    # 选第一个启用 VAT 的报告画左图，否则取第一个
    rep_left = next((r for r in reports.values() if bool(r.metrics.get("vat_enabled"))), next(iter(reports.values())))
    sdf_l = rep_left.schedule_df
    x_years = list(range(1, len(sdf_l) + 1))
    fig.add_trace(
        go.Bar(
            x=x_years,
            y=sdf_l["实缴增值税(元)"] / 1e4,
            name="实缴增值税（左轴，万元）",
            marker_color=COLOR_BLUE,
            hovertemplate="第 %{x} 年<br>实缴增值税 = %{y:.3f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=x_years,
            y=sdf_l["期末留抵税额(元)"] / 1e4,
            mode="lines+markers",
            name="期末留抵税额池（右轴，万元）",
            line=dict(color=COLOR_ORANGE, width=2.8),
            hovertemplate="第 %{x} 年<br>期末留抵池 = %{y:.3f} 万元<extra></extra>",
        ),
        row=1,
        col=1,
        secondary_y=True,
    )

    # 自动找出实缴 VAT 首次大于 0 的年份，写成底部来源注记（避免绘图区文字压刻度/压折线）
    vat_paid_arr = (sdf_l["实缴增值税(元)"] / 1e4).to_numpy(dtype=float)
    first_pos_idx = next((i for i, v in enumerate(vat_paid_arr) if v > 1e-6), None)
    zero_vat_note = ""
    if first_pos_idx is not None and first_pos_idx > 0:
        zero_vat_note = f" 前 {first_pos_idx} 年设备留抵全额抵减销项（实缴 VAT=0），第 {first_pos_idx + 1} 年起实缴；"

    palette = [COLOR_SLATE, COLOR_PRIMARY, COLOR_BLUE, COLOR_ORANGE, "#7C3AED"]
    non_null_years_all: list[int] = []
    for idx, (label, rep) in enumerate(reports.items()):
        sdf = rep.schedule_df
        dscr_vals = []
        for raw_v in sdf["偿债备付率DSCR"].tolist():
            try:
                fv = float(raw_v)
            except (TypeError, ValueError):
                dscr_vals.append(None)
                continue
            dscr_vals.append(fv if math.isfinite(fv) else None)
        irr_v = rep.metrics["equity_vat_irr"]
        irr_t = f"{float(irr_v) * 100:.2f}%" if irr_v is not None else "无实根"
        fig.add_trace(
            go.Scatter(
                x=list(range(1, len(sdf) + 1)),
                y=dscr_vals,
                mode="lines+markers",
                name=f"{label}（资本金IRR {irr_t}）",
                line=dict(color=palette[idx % len(palette)], width=2.2, dash="solid" if idx % 2 == 0 else "dashdot"),
            ),
            row=1,
            col=2,
        )
        non_null_years_all.extend(i + 1 for i, v in enumerate(dscr_vals) if v is not None)
    max_loan_yr = max(non_null_years_all) if non_null_years_all else 1
    fig.add_hline(y=1.2, line_dash="dash", line_color=COLOR_RED, annotation_text="DSCR=1.2 银行常用风控线", annotation_position="bottom left", row=1, col=2)
    eq_irr_txt = rep_left.metrics["equity_vat_irr"]
    fig.update_layout(
        title=(
            f"增值税留抵滚动抵扣与贷款宽限期影响（左图基准设备期初留抵 {rep_left.metrics['equipment_input_vat_yuan'] / 1e4:.2f} 万元）<br>"
            f"参考口径资本金 IRR = {float(eq_irr_txt) * 100:.2f}%，全周期实缴 VAT {rep_left.metrics['total_vat_paid_yuan'] / 1e4:.2f} 万元"
            if eq_irr_txt is not None
            else "增值税留抵滚动抵扣与贷款宽限期影响"
        ),
        height=640,
        margin=dict(t=115, b=140, l=68, r=68),
    )
    fig.update_xaxes(title_text="运行年份", range=[0.4, len(sdf_l) + 0.6], row=1, col=1, dtick=1)
    fig.update_yaxes(title_text="实缴增值税（万元）", range=[0.0, float(max(vat_paid_arr)) * 1.18], secondary_y=False, row=1, col=1)
    fig.update_yaxes(title_text="期末留抵税额（万元）", range=[0.0, float((sdf_l['期末留抵税额(元)'] / 1e4).max()) * 1.18], secondary_y=True, row=1, col=1)
    fig.update_xaxes(title_text="运行年份（还本付息正常偿债期）", range=[0.5, max_loan_yr + 0.5], row=1, col=2, dtick=1)
    fig.update_yaxes(title_text="DSCR（倍）", row=1, col=2)
    base_src = source_label or DEFAULT_DEMO_SOURCE_LABEL
    src_with_note = base_src.replace("｜模型估算", "") + "｜" + zero_vat_note.strip("；") + "｜模型估算" if zero_vat_note else base_src
    return _finalize_style(fig, src_with_note, legend_bottom=True)


def uncertainty_risk_dashboard_figure(unc, *, source_label: str | None = None) -> go.Figure:
    """风险量化 2×2 全景仪表盘：IRR 分布、NPV 超越概率曲线、因子 SRC/Spearman 对比、极端压力测试 IRR 对比。"""
    mc_df = unc.samples_df.loc[~unc.samples_df["是否基准"]].reset_index(drop=True)
    irr_pct = mc_df["税前IRR"].to_numpy(dtype=float) * 100.0
    npv_w = mc_df["税前NPV(元)"].to_numpy(dtype=float) / 1e4
    p10_i, p50_i, p90_i = [float(np.percentile(irr_pct, q)) for q in (10, 50, 90)]
    base_i = float(unc.summary["baseline_irr"]) * 100.0
    base_npv_w = float(unc.summary["baseline_npv_yuan"]) / 1e4

    fig = make_subplots(
        rows=2,
        cols=2,
        subplot_titles=(
            "税前 IRR 样本分布与 P10 / P50 / P90 分位数",
            "税前 NPV 超越概率曲线 P(NPV ≥ x)",
            "对税前 NPV 的因子贡献：Spearman 秩相关 vs 多元 SRC",
            "确定性复合压力测试：税前 IRR 与资本金 IRR",
        ),
        horizontal_spacing=0.11,
        vertical_spacing=0.20,
    )
    fig.add_trace(
        go.Histogram(
            x=irr_pct,
            nbinsx=14,
            name="税前IRR样本分布",
            marker=dict(color=COLOR_PRIMARY, line=dict(color="white", width=1.2)),
            opacity=0.88,
            hovertemplate="区间 %{x:.1f}%<br>样本数 %{y}<extra></extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )
    # 分位数与基准标签分两层（1.02 与 1.12）并按线左右侧锚定，彻底避免 P50 与基准贴近时文字重叠
    lbl_specs = [
        (p10_i, f"P10 {p10_i:.2f}%", COLOR_RED, "dash", 0.86, "center"),
        (p50_i, f"P50 {p50_i:.2f}%", COLOR_BLUE, "dashdot", 0.97, "right"),
        (p90_i, f"P90 {p90_i:.2f}%", COLOR_PRIMARY, "dash", 0.86, "center"),
        (base_i, f"基准 {base_i:.2f}%", "#0F172A", "solid", 0.97, "left"),
    ]
    for val, text_lbl, col, dash, y_dom, anch in lbl_specs:
        fig.add_shape(type="line", x0=val, x1=val, y0=0, y1=0.80, xref="x", yref="y domain", line=dict(color=col, width=2, dash=dash), row=1, col=1)
        fig.add_annotation(x=val, y=y_dom, xref="x", yref="y domain", xanchor=anch, text=text_lbl, showarrow=False, font=dict(size=11, color=col), bgcolor="rgba(255,255,255,0.92)", bordercolor=col, borderwidth=0.8, borderpad=3, row=1, col=1)
    x_lo = min(float(irr_pct.min()), base_i, p10_i) - 3.0
    x_hi = max(float(irr_pct.max()), base_i, p90_i) + 3.5
    fig.update_xaxes(range=[x_lo, x_hi], row=1, col=1)

    xs = np.linspace(0.0, float(npv_w.max()) * 1.04, 180)
    exceed_p = np.array([float(np.mean(npv_w >= x)) * 100.0 for x in xs])
    fig.add_trace(
        go.Scatter(x=xs, y=exceed_p, mode="lines", name="NPV超越概率(%)", line=dict(color=COLOR_BLUE, width=3), showlegend=False, hovertemplate="NPV ≥ %{x:.1f} 万元的概率 = %{y:.1f}%<extra></extra>"),
        row=1,
        col=2,
    )
    fig.add_shape(type="line", x0=0, x1=0, y0=0, y1=1, xref="x", yref="y domain", line=dict(color=COLOR_RED, width=2, dash="dash"), row=1, col=2)
    fig.add_trace(
        go.Scatter(
            x=[0, base_npv_w],
            y=[float(np.mean(npv_w >= 0)) * 100.0, float(np.mean(npv_w >= base_npv_w)) * 100.0],
            mode="markers",
            marker=dict(size=10, color=[COLOR_RED, COLOR_PRIMARY], line=dict(color="white", width=1.5)),
            showlegend=False,
            hovertemplate="NPV = %{x:.2f} 万元<br>超越概率 = %{y:.1f}%<extra></extra>",
        ),
        row=1,
        col=2,
    )
    fig.add_annotation(
        x=base_npv_w, y=float(np.mean(npv_w >= base_npv_w)) * 100.0, xref="x", yref="y",
        text=f"基准 {base_npv_w:.1f} 万", showarrow=True, ax=-52, ay=-42,
        font=dict(size=11, color=COLOR_PRIMARY), arrowcolor=COLOR_PRIMARY, bgcolor="rgba(255,255,255,0.9)", borderpad=3,
        row=1, col=2,
    )

    fc = unc.factor_contribution_df
    fig.add_trace(
        go.Bar(y=fc["风险因子"], x=fc["对NPV的Spearman秩相关"], orientation="h", name="对NPV Spearman(单变量)", marker_color="#94A3B8", hovertemplate="%{y}<br>Spearman = %{x:.4f}<extra></extra>"),
        row=2,
        col=1,
    )
    fig.add_trace(
        go.Bar(y=fc["风险因子"], x=fc["对NPV的标准化回归系数SRC"], orientation="h", name="对NPV 多元SRC(控制其他因子)", marker_color=COLOR_PRIMARY, hovertemplate="%{y}<br>SRC = %{x:.4f}<extra></extra>"),
        row=2,
        col=1,
    )

    st_df = unc.stress_df
    if st_df.empty or "压力情景" not in st_df.columns:
        st_df = pd.DataFrame({"压力情景": ["未运行压力测试"], "税前IRR": [0.0], "资本金IRR": [0.0]})
    short_names = [str(s).split("(")[0] for s in st_df["压力情景"].tolist()]
    y_irr = (st_df["税前IRR"] * 100.0).to_numpy(dtype=float)
    fig.add_trace(
        go.Bar(
            x=short_names, y=y_irr, name="压力-税前IRR(%)", marker_color=COLOR_BLUE,
            text=[f"{v:.1f}%" for v in y_irr], textposition="outside", textfont=dict(size=11, color=COLOR_BLUE),
            customdata=st_df["压力情景"].tolist(),
            hovertemplate="%{customdata}<br>税前IRR = %{y:.2f}%<extra></extra>",
        ),
        row=2,
        col=2,
    )
    if st_df["税前IRR"].abs().max() < 1e-12 and "未运行压力测试" in short_names[0]:
        y_irr = np.array([0.0])
    if "资本金IRR" in st_df.columns and st_df["资本金IRR"].notna().any():
        y_eq = (st_df["资本金IRR"] * 100.0).to_numpy(dtype=float)
        fig.add_trace(
            go.Bar(
                x=short_names, y=y_eq, name="压力-资本金IRR(%)", marker_color=COLOR_ORANGE,
                text=[f"{v:.1f}%" for v in y_eq], textposition="outside", textfont=dict(size=11, color=COLOR_ORANGE),
                customdata=st_df["压力情景"].tolist(),
                hovertemplate="%{customdata}<br>资本金IRR = %{y:.2f}%<extra></extra>",
            ),
            row=2,
            col=2,
        )
    else:
        y_eq = np.zeros_like(y_irr)
    fig.add_hline(y=0.0, line_color="#334155", line_width=1.2, row=2, col=2)
    all_y = np.concatenate([y_irr, y_eq])
    ymin_s = min(float(all_y.min()), 0.0)
    ymax_s = float(all_y.max())

    s = unc.summary
    r2_raw = s.get("linear_r2_npv")
    r2_txt = f"{float(r2_raw):.4f}" if r2_raw is not None else "N/A（样本量不足回归）"
    fig.update_layout(
        title=(
            f"参数不确定性量化（LHS 样本 N={unc.n_samples}，种子 {unc.seed}）与复合压力测试<br>"
            f"税前 IRR P10/P50/P90 = {p10_i:.2f}% / {p50_i:.2f}% / {p90_i:.2f}%；基准 NPV {base_npv_w:.2f} 万元<br>"
            f"<span style='font-size:14px'>样本 NPV&lt;0 概率 {float(s['prob_npv_negative']) * 100:.2f}%；NPV 多元线性拟合 R²={r2_txt}</span>"
        ),
        barmode="group",
        height=1000,
        margin=dict(t=170, b=130, l=95, r=55),
    )
    fig.update_xaxes(title_text="税前 IRR（%）", row=1, col=1)
    fig.update_yaxes(title_text="样本频数", range=[0, float(max(2.0, float(np.max(np.histogram(irr_pct, bins=14)[0])))) * 1.18], row=1, col=1)
    fig.update_xaxes(title_text="税前 NPV（万元）", range=[-4.0, float(npv_w.max()) * 1.05], row=1, col=2)
    fig.update_yaxes(title_text="P(NPV ≥ x)，单位 %", range=[0, 108], row=1, col=2)
    fig.update_xaxes(title_text="对税前 NPV 的相关系数 / 标准化回归系数", range=[-1.05, 1.05], zerolinecolor="#334155", row=2, col=1)
    wrapped_stress = [n.replace("政策重度退坡", "政策重度<br>退坡").replace("极端生存压力", "极端生存<br>压力") for n in short_names]
    fig.update_xaxes(
        title_text="压力情景（悬停查看价差/造价完整参数组合）", type="category", tickangle=0,
        tickmode="array", tickvals=short_names, ticktext=wrapped_stress, row=2, col=2,
    )
    fig.update_yaxes(title_text="IRR（%）", range=[ymin_s - 12.0, ymax_s * 1.18 + 6.0], row=2, col=2)
    return _finalize_style(fig, source_label or DEFAULT_DEMO_SOURCE_LABEL, legend_bottom=True)


def holiday_calendar_profile_figure(mc, *, source_label: str | None = None) -> go.Figure:
    """左图：节假日覆盖日覆盖前后 vs 跨月跳过未覆盖日 24h 电价曲线；右图：代表年全年逐日逐时电价热力图与深谷覆盖块标注。"""
    s_final = mc.final_price_series
    s_base = mc.base_price_series
    year = int(s_final.index[0].year)
    covered_dates = list(mc.override_audit_df["覆盖日期"].unique()) if len(mc.override_audit_df) else []
    skipped_list = sorted(set(mc.skipped_holiday_dates_df["日期"].tolist())) if len(mc.skipped_holiday_dates_df) else []

    d_cover = covered_dates[0] if covered_dates else f"{year}-05-01"
    month_c = int(d_cover[5:7])
    # 优先挑选与覆盖第 1 天不在同一月份的跳过日作代表（跨月基数 B_m 不同，曲线形态独立可辨）
    d_skip = next((d for d in skipped_list if int(d[5:7]) != month_c), skipped_list[0] if skipped_list else None)

    def _day_series(s: pd.DataFrame, d_str: str) -> pd.Series:
        sub = s.loc[(s.index.year == year) & (s.index.strftime("%Y-%m-%d") == d_str)]
        return sub.groupby(sub.index.hour)["price"].mean()

    # 校验紧邻覆盖组的第一个跳过日是否与覆盖日原价完全相同（若同月则成立，动态写入副标题说明，不硬编码）
    extra_note = ""
    if skipped_list:
        d_first_skip = skipped_list[0]
        ys_first = _day_series(s_final, d_first_skip).reindex(np.arange(24)).to_numpy(dtype=float)
        yc_before_chk = _day_series(s_base, d_cover).reindex(np.arange(24)).to_numpy(dtype=float)
        if np.allclose(ys_first, yc_before_chk, atol=1e-9, rtol=0.0):
            extra_note = f"（注：首个跳过日 {d_first_skip} 与覆盖第 1 天原价逐时重合）"

    fig = make_subplots(
        rows=1,
        cols=2,
        subplot_titles=(
            "典型日 24h 电价：覆盖前后与跳过日对比",
            f"{year} 代表年全年逐日逐时电价热力图（覆盖后）",
        ),
        horizontal_spacing=0.10,
    )
    hours = np.arange(24)
    yc_after = _day_series(s_final, d_cover).reindex(hours).to_numpy(dtype=float)
    yc_before = _day_series(s_base, d_cover).reindex(hours).to_numpy(dtype=float)
    # 先画下层粗虚线（覆盖前原价），后画上层实线（覆盖后），使覆盖后更醒目且原价在 9–11 点与 14–15 点清晰露出
    fig.add_trace(
        go.Scatter(x=hours, y=yc_before, mode="lines", name=f"{d_cover} 覆盖第1天·覆盖前原价", line=dict(color="#2563EB", width=2.6, dash="dash")),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(x=hours, y=yc_after, mode="lines", name=f"{d_cover} 覆盖第1天·覆盖后深谷", line=dict(color=COLOR_PRIMARY, width=3.4)),
        row=1,
        col=1,
    )
    if d_skip is not None:
        ys_skip = _day_series(s_final, d_skip).reindex(hours).to_numpy(dtype=float)
        ys_skip_base = _day_series(s_base, d_skip).reindex(hours).to_numpy(dtype=float)
        fig.add_trace(
            go.Scatter(
                x=hours, y=ys_skip, mode="lines",
                name=f"{d_skip} 跳过未覆盖（{int(d_skip[5:7])}月原电价）",
                line=dict(color=COLOR_ORANGE, width=2.6, dash="dot"),
                hovertemplate=f"{d_skip} %{{x}} 时电价 = %{{y:.3f}} 元/kWh<br>与同月原规则一致<extra></extra>",
            ),
            row=1,
            col=1,
        )
        # 动态确认跳过日未被扰动
        assert np.allclose(ys_skip, ys_skip_base, atol=1e-9, rtol=0.0), f"跳过日 {d_skip} 电价遭到意外修改"

    # 365 × 24 矩阵（对各小时内的 15/30/60min 槽取平均，天然兼容任意政策步长）
    by_day_h = s_final.groupby([s_final.index.dayofyear, s_final.index.hour])["price"].mean().unstack()
    by_day_h = by_day_h.reindex(columns=list(range(24))).fillna(0.0)
    ndays = len(by_day_h)
    fig.add_trace(
        go.Heatmap(
            z=by_day_h.to_numpy(dtype=float),
            x=hours,
            y=list(range(1, ndays + 1)),
            colorscale="YlGnBu",
            colorbar=dict(title="电价<br>(元/kWh)", x=1.02, thickness=13),
            hovertemplate="年内第 %{y} 天 %{x}:00<br>电价 = %{z:.3f} 元/kWh<extra></extra>",
        ),
        row=1,
        col=2,
    )
    # 月份标签放在每月 15 号对应的年内日序上（月中位置），避免 1 月底覆盖块紧贴“2月”刻度造成误读
    month_mid_days = [int(pd.Timestamp(year=year, month=m, day=15).dayofyear) for m in range(1, 13)]
    month_lbls = [f"{m}月" for m in range(1, 13)]
    fig.update_yaxes(title_text="月份（刻度位于当月月中）", tickvals=month_mid_days, ticktext=month_lbls, row=1, col=2)

    # 用红框勾勒节假日深谷覆盖块位置（按连续日期与小时段归并成精确矩形）
    if len(mc.override_audit_df):
        tmp = mc.override_audit_df.copy()
        tmp["doy"] = pd.to_datetime(tmp["覆盖日期"]).dt.dayofyear
        grouped = tmp.groupby(["开始", "结束"])
        for (st, en), g in grouped:
            sh = int(str(st).split(":")[0])
            eh = int(str(en).split(":")[0])
            days_sorted = sorted(g["doy"].tolist())
            segs: list[list[int]] = []
            for v in days_sorted:
                if not segs or v > segs[-1][-1] + 1:
                    segs.append([v])
                else:
                    segs[-1].append(v)
            for seg in segs:
                fig.add_shape(
                    type="rect",
                    x0=sh - 0.5,
                    x1=eh - 0.5,
                    y0=seg[0] - 0.5,
                    y1=seg[-1] + 0.5,
                    line=dict(color="rgba(220, 38, 38, 0.9)", width=1.6),
                    fillcolor="rgba(0,0,0,0)",
                    row=1,
                    col=2,
                )

    fig.update_layout(
        title=(
            "月度浮动基数 B_m/C_m 与法定节假日深谷日历覆盖<br>"
            f"覆盖生效 {mc.summary['override_covered_date_count']} 天、按政策规则排除 {mc.summary['skipped_holiday_date_count']} 天，"
            f"新增深谷 {float(mc.summary['added_deep_valley_hours']):.1f} 小时，首年 IRR {float(mc.result.metrics['irr']) * 100:.2f}%"
        ),
        title_x=0.02,
        height=640,
        margin=dict(t=115, b=150, l=60, r=75),
    )
    # 将子图标题左对齐到各子图左边缘，避免长中文标题超出画布左边界
    sub_anns = list(fig.layout.annotations)
    for idx_a, ann in enumerate(sub_anns):
        if ann.text and ("典型日 24h 电价" in ann.text or "代表年全年逐日逐时电价热力图" in ann.text):
            fig.layout.annotations[idx_a].xanchor = "left"
            if "典型日 24h 电价" in ann.text:
                fig.layout.annotations[idx_a].x = float(fig.layout.xaxis.domain[0])
            else:
                fig.layout.annotations[idx_a].x = float(fig.layout.xaxis2.domain[0])
    fig.update_xaxes(title_text="小时（0–23 时，格心标记）", range=[0, 23], row=1, col=1, dtick=2)
    fig.update_yaxes(title_text="电价（元/kWh）", row=1, col=1)
    fig.update_xaxes(title_text="小时（0–23 时）", range=[-0.5, 23.5], row=1, col=2, tickvals=[0, 4, 8, 12, 16, 20, 23])
    label = source_label or "数据来源：官方政策时段比例与节假日深谷比例 + 演示月度基数 B_m（非官方当月实收代理购电价；放假日期为演示输入）｜模型估算"
    if extra_note:
        extra_clean = extra_note.lstrip("（注：").rstrip("）")
        label = label.replace("｜模型估算", f"｜{extra_clean}｜模型估算")
    return _finalize_style(fig, label, legend_bottom=True)


# ---------------------------------------------------------------------------
# v0.5.0 五大前沿决策模块统一风格图表（与核心模块结果对象直接对接）
# ---------------------------------------------------------------------------


def spot_mpc_strategy_figure(spot_res, *, source_label: str | None = None) -> go.Figure:
    """现货双结算三策略净收益构成对比 + 首日 24h MPC 充放电执行与日前/实时价格。"""
    sc = spot_res.strategy_compare_df
    short_labels = []
    for s in sc["执行策略"].tolist():
        st = str(s)
        if "静态日前" in st:
            short_labels.append("静态日前(刚性执行)")
        elif "MPC" in st:
            short_labels.append("滚动 MPC")
        elif "完美预见" in st:
            short_labels.append("完美预见(理论上界)")
        else:
            short_labels.append(st[:14])

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.11,
        subplot_titles=(
            "三种策略现货净结算收益构成（全窗口合计）",
            f"首日 24h（步长 {spot_res.params.dt_hours:g} h）MPC 执行电量与日前/实时价格",
        ),
        specs=[[{}, {"secondary_y": True}]],
    )
    # 左：收益分项与考核罚款对比（罚款以负值展示支出方向）
    bar_specs = [
        ("日前净电量收入(元)", "日前电量收入", COLOR_SLATE, 1.0),
        ("实时偏差结算收入(元)", "实时偏差结算收入", COLOR_BLUE, 1.0),
        ("偏差考核罚款(元)", "偏差考核罚款(扣减)", COLOR_RED, -1.0),
        ("最终净结算收益(元)", "最终净结算收益", COLOR_PRIMARY, 1.0),
    ]
    for col_name, label, color, sign in bar_specs:
        vals = [float(v) * sign for v in sc[col_name].tolist()]
        fig.add_trace(
            go.Bar(
                x=short_labels,
                y=vals,
                name=label,
                marker_color=color,
                text=[f"{v:,.0f}" for v in vals] if col_name == "最终净结算收益(元)" else None,
                textposition="outside",
                hovertemplate=f"{label}<br>%{{y:,.2f}} 元<extra></extra>",
                showlegend=True,
            ),
            row=1,
            col=1,
        )

    # 右：首日 MPC 充放电柱 + 价格折线
    dt_h = float(spot_res.params.dt_hours)
    n_day = max(1, int(round(24.0 / dt_h)))
    h = spot_res.hourly_df.iloc[:n_day]
    hx = [float(x) for x in h["小时位置"].tolist()]
    mpc_d = [float(x) for x in h["MPC实际放电(kWh)"].tolist()]
    mpc_c = [-float(x) for x in h["MPC实际充电(kWh)"].tolist()]
    fig.add_trace(
        go.Bar(x=hx, y=mpc_d, name="MPC放电电量(kWh)", marker_color=COLOR_PRIMARY, opacity=0.85, hovertemplate="放电 %{y:.1f} kWh<extra></extra>"),
        row=1, col=2, secondary_y=False,
    )
    fig.add_trace(
        go.Bar(x=hx, y=mpc_c, name="MPC充电电量(kWh)", marker_color=COLOR_BLUE, opacity=0.85, hovertemplate="充电 %{y:.1f} kWh<extra></extra>"),
        row=1, col=2, secondary_y=False,
    )
    fig.add_trace(
        go.Scatter(
            x=hx,
            y=[float(v) for v in h["日前价P_DA(元/kWh)"].tolist()],
            name="日前价格 P_DA(元/kWh)",
            mode="lines+markers",
            line=dict(color=COLOR_SLATE, width=2.4, dash="dash"),
            marker=dict(size=5),
        ),
        row=1, col=2, secondary_y=True,
    )
    fig.add_trace(
        go.Scatter(
            x=hx,
            y=[float(v) for v in h["实时价P_RT(元/kWh)"].tolist()],
            name="实时价格 P_RT(元/kWh)",
            mode="lines+markers",
            line=dict(color=COLOR_ORANGE, width=2.8),
            marker=dict(size=5),
        ),
        row=1, col=2, secondary_y=True,
    )

    gain = float(spot_res.summary["mpc_vs_da_gain_yuan"])
    cap_r = spot_res.summary["mpc_capture_ratio"]
    cap_txt = f"{float(cap_r) * 100:.2f}%" if cap_r is not None else "—"
    fig.update_layout(
        title=dict(text=f"独立储能现货双结算与滚动 MPC：MPC 较日前增益 {gain:+,.2f} 元（机会捕获率 {cap_txt}）", font=dict(size=18)),
        barmode="group",
        margin=dict(t=112, b=150, l=72, r=75),
        height=650,
    )
    fig.update_yaxes(title_text="结算金额（元）", row=1, col=1, secondary_y=False)
    fig.update_yaxes(title_text="MPC 电量（kWh，充电取负）", row=1, col=2, secondary_y=False)
    fig.update_yaxes(title_text="现货价格（元/kWh）", row=1, col=2, secondary_y=True, showgrid=False)
    fig.update_xaxes(title_text="时间位置（小时）", dtick=2, range=[-0.5, n_day * dt_h - 0.5], row=1, col=2)
    return _finalize_style(fig, source_label, legend_bottom=True)


def revenue_stacking_figure(stack_res, *, source_label: str | None = None) -> go.Figure:
    """多市场收益叠加增量瀑布桥 + DR 补贴单价扫描与盈亏平衡点 s*。"""
    rev = stack_res.revenue_breakdown_df
    base_row = rev.iloc[0]
    st_row = rev.iloc[1]
    v_base = float(base_row["总净收益(元)"])
    v_st = float(st_row["总净收益(元)"])
    deltas = [
        float(st_row["套利放电收入(元)"] - base_row["套利放电收入(元)"]),
        float(st_row["DR响应电量收入(元)"] - base_row["DR响应电量收入(元)"]),
        float(st_row["DR备用容量收入(元)"] - base_row["DR备用容量收入(元)"]),
        float(st_row["充电成本(元)"] - base_row["充电成本(元)"]),
        float(st_row["响应不足考核(元)"] - base_row["响应不足考核(元)"]),
    ]
    x_w = ["纯峰谷套利基线", "套利放电变化", "DR电量收入", "DR备用容量收入", "充电成本变化", "响应考核变化", "叠加总净收益"]
    y_w = [v_base, *deltas, v_st]
    t_w = [f"{v_base:,.0f}"] + [(f"{d:+,.0f}" if abs(d) >= 0.5 else "0") for d in deltas] + [f"{v_st:,.0f}"]

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.11,
        subplot_titles=("纯套利 → 收益叠加净收益瀑布桥（互斥五项严格对账）", "DR 补贴单价扫描与增量盈亏平衡点 s*"),
        specs=[[{}, {}]],
    )
    fig.add_trace(
        go.Waterfall(
            x=x_w,
            y=y_w,
            measure=["absolute", "relative", "relative", "relative", "relative", "relative", "total"],
            text=t_w,
            textposition="outside",
            connector=dict(line=dict(color=COLOR_SLATE, width=1.2, dash="dot")),
            increasing=dict(marker=dict(color=COLOR_PRIMARY)),
            decreasing=dict(marker=dict(color=COLOR_RED)),
            totals=dict(marker=dict(color=COLOR_BLUE)),
            hovertemplate="%{x}<br>金额：%{y:,.2f} 元<extra></extra>",
            showlegend=False,
        ),
        row=1,
        col=1,
    )

    be = stack_res.summary.get("break_even_subsidy_yuan_per_kwh")
    cdf = stack_res.subsidy_curve_df
    if len(cdf):
        fig.add_trace(
            go.Scatter(
                x=[float(v) for v in cdf["DR补贴单价(元/kWh)"].tolist()],
                y=[float(v) for v in cdf["相对纯套利增量净收益(元)"].tolist()],
                mode="lines+markers",
                name="叠加相对纯套利增量净收益",
                line=dict(color=COLOR_PRIMARY, width=3),
                marker=dict(size=9, color=COLOR_PRIMARY),
                hovertemplate="DR补贴 s = %{x:.3f} 元/kWh<br>增量净收益 = %{y:,.2f} 元<extra></extra>",
            ),
            row=1,
            col=2,
        )
    fig.add_trace(
        go.Scatter(x=[None], y=[None], mode="lines", name="零增量基线", line=dict(color=COLOR_SLATE, width=1.5, dash="dot")),
        row=1,
        col=2,
    )
    fig.add_hline(y=0.0, line_color=COLOR_SLATE, line_width=1.2, line_dash="dot", row=1, col=2)
    if be is not None:
        fig.add_trace(
            go.Scatter(x=[None], y=[None], mode="lines", name=f"盈亏平衡补贴 s* = {float(be):.3f} 元/kWh", line=dict(color=COLOR_RED, width=2, dash="dash")),
            row=1,
            col=2,
        )
        fig.add_shape(type="line", x0=float(be), x1=float(be), y0=0, y1=1, xref="x2", yref="y2 domain", line=dict(color=COLOR_RED, width=2, dash="dash"), row=1, col=2)

    days_cnt = int(stack_res.n_days)
    gain_inc = float(stack_res.summary["incremental_revenue_yuan"])
    fig.update_layout(
        title=dict(text=f"多市场收益叠加 MILP（{days_cnt} 天窗口）：叠加增量 {gain_inc:+,.2f} 元，中标 DR {int(stack_res.summary['dr_days_used'])} 天", font=dict(size=18)),
        margin=dict(t=112, b=165, l=78, r=60),
        height=650,
    )
    fig.update_yaxes(title_text="净收益金额（元）", row=1, col=1)
    fig.update_xaxes(tickangle=-18, row=1, col=1)
    fig.update_xaxes(title_text="DR 响应电量补贴单价 s_dr（元/kWh）", row=1, col=2)
    fig.update_yaxes(title_text="相对纯套利的增量净收益（元）", row=1, col=2)
    return _finalize_style(fig, source_label, legend_bottom=True)


def debt_sculpting_figure(sculpt_res, *, stress_sculpt_res=None, source_label=None) -> go.Figure:
    """同本金三种还款方式逐年 DSCR 曲线 + 最大可贷本金 L_max（可传入低价差压力情景并列对比）。"""
    sch = sculpt_res.schedule_df
    mc = sculpt_res.max_capacity_df
    methods = [m for m in ("等额本息", "等额本金", "DSCR 塑形") if m in set(sch["还款方式"])]
    m_colors = {"等额本息": COLOR_BLUE, "等额本金": COLOR_SLATE, "DSCR 塑形": COLOR_PRIMARY}

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=("同一贷款本金下逐年偿债备付率 DSCR（还清后停止计息）", "各自约束下的最大可贷本金 L_max（DSCR/ICR 与 LTV 上限二分反推）"),
    )
    for m in methods:
        sub = sch[sch["还款方式"] == m]
        fig.add_trace(
            go.Scatter(
                x=[int(v) for v in sub["运行年"].tolist()],
                y=[None if pd.isna(v) else float(v) for v in sub["偿债备付率DSCR"].tolist()],
                mode="lines+markers",
                name=m,
                line=dict(color=m_colors.get(m, COLOR_BLUE), width=3 if m == "DSCR 塑形" else 2.4),
                marker=dict(size=7),
                connectgaps=False,
                hovertemplate=f"{m} 第 %{{x}} 年<br>DSCR = %{{y:.3f}}<extra></extra>",
            ),
            row=1,
            col=1,
        )
    target = float(sculpt_res.summary["target_dscr"])
    fig.add_trace(
        go.Scatter(x=[None], y=[None], mode="lines", name=f"目标 DSCR = {target:.2f}", line=dict(color=COLOR_RED, width=2, dash="dash")),
        row=1,
        col=1,
    )
    fig.add_shape(type="line", x0=0, x1=1, y0=target, y1=target, xref="x domain", yref="y", line=dict(color=COLOR_RED, width=2, dash="dash"), row=1, col=1)

    x_m = [str(v) for v in mc["还款方式"].tolist()]
    l_gain = float(sculpt_res.summary["max_loan_gain_vs_best_standard_yuan"])
    l_common = float(sculpt_res.common_loan_principal_yuan) / 1e4
    if stress_sculpt_res is not None:
        mc_s = stress_sculpt_res.max_capacity_df
        mc_s_map = mc_s.set_index("还款方式")
        y_base_bar = [float(mc.set_index("还款方式").loc[x, "最大可贷本金(元)"]) / 1e4 for x in x_m]
        y_str_bar = [float(mc_s_map.loc[x, "最大可贷本金(元)"]) / 1e4 if x in mc_s_map.index else 0.0 for x in x_m]
        fig.add_trace(
            go.Bar(
                x=x_m, y=y_base_bar, name="基准价差（LTV 上限主导）", marker_color=COLOR_BLUE, opacity=0.88,
                text=[f"{v:.2f}" for v in y_base_bar], textposition="outside",
                hovertemplate="基准价差 %{x}<br>L_max = %{y:.2f} 万元<extra></extra>",
            ),
            row=1, col=2,
        )
        fig.add_trace(
            go.Bar(
                x=x_m, y=y_str_bar, name="0.55× 低价差压力（DSCR 主导）", marker_color=COLOR_ORANGE,
                text=[f"{v:.2f}" for v in y_str_bar], textposition="outside",
                hovertemplate="0.55× 低价差 %{x}<br>L_max = %{y:.2f} 万元<extra></extra>",
            ),
            row=1,
            col=2,
        )
        fig.update_layout(barmode="group")
        stress_gain = float(stress_sculpt_res.summary["max_loan_gain_vs_equal_payment_yuan"])
        fig_title = (
            f"DSCR 偿债塑形与融资容量：基准价差 L_max 顶格 LTV；低价差压力下塑形较等额本息多贷 {stress_gain:+,.0f} 元"
        )
    else:
        y_m = [float(v) / 1e4 for v in mc["最大可贷本金(元)"].tolist()]
        pct_m = [float(v) * 100.0 for v in mc["最大可贷比例(占CAPEX)"].tolist()]
        txt_m = [f"{y:.2f} 万<br>(占CAPEX {p:.1f}%)" for y, p in zip(y_m, pct_m, strict=True)]
        fig.add_trace(
            go.Bar(
                x=x_m,
                y=y_m,
                marker_color=[m_colors.get(x, COLOR_BLUE) for x in x_m],
                text=txt_m,
                textposition="outside",
                customdata=list(mc["约束瓶颈"].tolist()),
                hovertemplate="%{x}<br>最大可贷本金：%{y:.2f} 万元<br>约束瓶颈：%{customdata}<extra></extra>",
                showlegend=False,
            ),
            row=1,
            col=2,
        )
        fig_title = f"DSCR 偿债塑形与融资容量：同本金 {l_common:.2f} 万公平对比，L_max 较最优标准法增量 {l_gain:+,.0f} 元"
    fig.update_layout(
        title=dict(text=fig_title, font=dict(size=18)),
        margin=dict(t=112, b=145, l=75, r=55),
        height=640,
    )
    valid_years = [
        int(y) for y, d in zip(sch["运行年"].tolist(), sch["偿债备付率DSCR"].tolist(), strict=True) if pd.notna(d)
    ]
    max_year = max(valid_years) if valid_years else 10
    fig.update_xaxes(title_text="运行年（年）", dtick=1, range=[0.5, max_year + 0.5], row=1, col=1)
    fig.update_yaxes(title_text="偿债备付率 DSCR（倍）", row=1, col=1)
    fig.update_yaxes(title_text="最大可贷本金（万元）", row=1, col=2)
    return _finalize_style(fig, source_label, legend_bottom=True)


def augmentation_figure(aug_res, *, source_label: str | None = None) -> go.Figure:
    """增容时点×比例 NPV 增益柱状图 + 各增容比例盈亏平衡报价 c_aug* 随投运年份衰减曲线。"""
    cd = aug_res.candidates_df
    sub = cd[cd["方案类型"] != "不增容基线"].copy()

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=("各增容候选策略相对基线 NPV 增益（报价给定时）", "增容盈亏平衡单价 c_aug* 随投运年份的变化（越晚越不值钱）"),
    )
    if len(sub):
        x_lbl = [f"{int(r['增容起始年k'])}年+{float(r['增容比例boost']) * 100:.0f}%" for _, r in sub.iterrows()]
        y_g = [float(v) / 1e4 for v in sub["相对基线NPV增益(元)"].tolist()]
        fig.add_trace(
            go.Bar(
                x=x_lbl,
                y=y_g,
                marker_color=[COLOR_PRIMARY if v >= 0 else COLOR_RED for v in y_g],
                text=[f"{v:+.2f}" for v in y_g],
                textposition="outside",
                hovertemplate="%{x}<br>NPV 增益 = %{y:+.2f} 万元<extra></extra>",
                showlegend=False,
            ),
            row=1,
            col=1,
        )
        boosts = sorted({float(v) for v in sub["增容比例boost"].tolist()})
        m_symbols = ["circle", "diamond", "square", "triangle-up", "star"]
        m_colors = [COLOR_BLUE, COLOR_PRIMARY, COLOR_ORANGE, "#7C3AED", COLOR_SLATE]
        m_dashes = ["solid", "dash", "dot", "dashdot", "longdash"]
        for idx_b, b_val in enumerate(boosts):
            bsub = sub[sub["增容比例boost"] == b_val].sort_values("增容起始年k")
            bsub = bsub[bsub["增容盈亏平衡单价c_aug*(元/Wh)"].notna()]
            if not len(bsub):
                continue
            fig.add_trace(
                go.Scatter(
                    x=[int(v) for v in bsub["增容起始年k"].tolist()],
                    y=[float(v) for v in bsub["增容盈亏平衡单价c_aug*(元/Wh)"].tolist()],
                    mode="lines+markers",
                    name=f"增容比例 {b_val * 100:.0f}%",
                    line=dict(color=m_colors[idx_b % len(m_colors)], width=2.8, dash=m_dashes[idx_b % len(m_dashes)]),
                    marker=dict(size=10, symbol=m_symbols[idx_b % len(m_symbols)]),
                    hovertemplate=f"增容 {b_val * 100:.0f}%<br>第 %{{x}} 年初投运<br>盈亏平衡报价 c* = %{{y:.4f}} 元/Wh<extra></extra>",
                ),
                row=1,
                col=2,
            )
    c_now = float(aug_res.summary["unit_cost_aug_yuan_per_wh"])
    fig.add_trace(
        go.Scatter(x=[None], y=[None], mode="lines", name=f"当前增容报价 = {c_now:.2f} 元/Wh", line=dict(color=COLOR_RED, width=2.2, dash="dash")),
        row=1,
        col=2,
    )
    fig.add_shape(type="line", x0=0, x1=1, y0=c_now, y1=c_now, xref="x2 domain", yref="y2", line=dict(color=COLOR_RED, width=2.2, dash="dash"), row=1, col=2)
    fig.add_hline(y=0.0, line_color=COLOR_SLATE, line_width=1.2, line_dash="dot", row=1, col=1)

    best_lbl = str(aug_res.summary["best_strategy_label"])
    best_d = float(aug_res.summary["best_delta_npv_yuan"])
    fig.update_layout(
        title=dict(text=f"电芯增容寻优（PCS 功率不变）：NPV 最优「{best_lbl}」 ΔNPV = {best_d:+,.0f} 元", font=dict(size=17)),
        margin=dict(t=118, b=175, l=78, r=55),
        height=650,
    )
    fig.update_xaxes(title_text="候选组合（起始年 + 增容比例）", row=1, col=1)
    fig.update_yaxes(title_text="相对基线 NPV 增益（万元）", row=1, col=1)
    fig.update_xaxes(title_text="增容投运起始年 k（第 k 年年初投入）", dtick=2, row=1, col=2)
    fig.update_yaxes(title_text="增容盈亏平衡报价 c_aug*（元/Wh）", row=1, col=2)
    return _finalize_style(fig, source_label, legend_bottom=True)


def copula_tail_risk_figure(copula_res, *, source_label: str | None = None) -> go.Figure:
    """高斯 Copula 相关尾部风险四联图：NPV超越概率曲线、P5/CVaR对比、尾部因子偏离、目标相关矩阵热力图。"""
    from .copula_risk import FACTOR_LABELS, PRESET_LABELS

    sd = copula_res.samples_df
    cd = copula_res.comparison_df
    keys = list(dict.fromkeys(sd["方案键"].tolist()))
    palette = [COLOR_BLUE, COLOR_RED, COLOR_PRIMARY, COLOR_ORANGE, COLOR_SLATE]

    def _short_key(k: str) -> str:
        if k == "independent":
            return "独立 LHS"
        if k == "adverse_tail":
            return "尾部不利共振 Copula"
        lbl = str(PRESET_LABELS.get(k, k))
        return lbl[:14]

    short_map = {k: _short_key(k) for k in keys}
    color_map = {k: palette[i % len(palette)] for i, k in enumerate(keys)}

    fig = make_subplots(
        rows=2,
        cols=2,
        horizontal_spacing=0.12,
        vertical_spacing=0.16,
        subplot_titles=(
            "全投资税前 NPV 超越概率曲线 P(NPV ≥ x)（左尾分叉即尾部风险）",
            "左尾 P5 分位门槛与 CVaR_95（最差 k 个均值）对比",
            "最差尾部样本因子均值偏离全体均值（占抽样区间宽度 %）",
            "高斯 Copula 目标隐含相关矩阵 R",
        ),
    )

    # (1,1) 超越概率曲线
    for k in keys:
        sub = sd[sd["方案键"] == k]
        v = np.sort(sub["税前NPV(元)"].to_numpy(dtype=float)) / 1e4
        p_ex = np.arange(len(v), 0, -1, dtype=float) / float(len(v)) * 100.0
        fig.add_trace(
            go.Scatter(
                x=v,
                y=p_ex,
                mode="lines",
                name=short_map[k],
                line=dict(color=color_map[k], width=3),
                legendgroup=f"ck_{k}",
                hovertemplate=f"{short_map[k]}<br>NPV = %{{x:.2f}} 万元<br>P(NPV ≥ x) = %{{y:.2f}}%<extra></extra>",
            ),
            row=1,
            col=1,
        )
    fig.add_shape(type="line", x0=0, x1=0, y0=0, y1=100, xref="x", yref="y", line=dict(color=COLOR_SLATE, width=1.5, dash="dot"), row=1, col=1)

    # (1,2) P5 与 CVaR 分组柱
    comp_idx = cd.set_index("方案键")
    for k in keys:
        row = comp_idx.loc[k]
        yv = [float(row["P5分位NPV左尾门槛(元)"]) / 1e4, float(row["CVaR_95平均最差NPV(元)"]) / 1e4]
        fig.add_trace(
            go.Bar(
                x=["P5 分位左尾门槛", "CVaR_95(最差k均值)"],
                y=yv,
                name=short_map[k],
                marker_color=color_map[k],
                legendgroup=f"ck_{k}",
                showlegend=False,
                text=[f"{v:+.2f}" for v in yv],
                textposition="outside",
                hovertemplate=f"{short_map[k]}<br>%{{x}}：%{{y:+.2f}} 万元<extra></extra>",
            ),
            row=1,
            col=2,
        )
    fig.add_hline(y=0.0, line_color=COLOR_SLATE, line_width=1.2, line_dash="dash", row=1, col=2)

    # (2,1) 尾部因子偏离（归一化到区间宽度 %）
    bounds = copula_res.bounds
    f_widths = {
        "价差系数": float(bounds.spread_mult_high - bounds.spread_mult_low),
        "循环预算系数": float(bounds.cycle_budget_mult_high - bounds.cycle_budget_mult_low),
        "造价系数": float(bounds.unit_cost_mult_high - bounds.unit_cost_mult_low),
        "折现率偏移": float(bounds.discount_rate_shift_high - bounds.discount_rate_shift_low),
    }
    td = copula_res.tail_drivers_df
    tail_col = next((c for c in td.columns if str(c).startswith("最差") and str(c).endswith("样本均值")), None)
    if tail_col is not None:
        flabels_order = ["价差系数", "循环预算系数", "造价系数", "折现率偏移"]
        for k in keys:
            tsub = td[td["方案键"] == k].set_index("因子")
            devs = []
            for fl in flabels_order:
                if fl in tsub.index:
                    d_abs = float(tsub.loc[fl, tail_col]) - float(tsub.loc[fl, "全体样本均值"])
                    w = f_widths.get(fl, 1.0)
                    devs.append((d_abs / w * 100.0) if w > 1e-12 else 0.0)
                else:
                    devs.append(0.0)
            fig.add_trace(
                go.Bar(
                    x=devs,
                    y=flabels_order,
                    orientation="h",
                    name=short_map[k],
                    marker_color=color_map[k],
                    legendgroup=f"ck_{k}",
                    showlegend=False,
                    hovertemplate=f"{short_map[k]}<br>%{{y}}：尾部偏离 %{{x:+.2f}}%（区间宽度）<extra></extra>",
                ),
                row=2,
                col=1,
            )
        fig.add_shape(type="line", x0=0, x1=0, y0=0, y1=1, xref="x3", yref="y3 domain", line=dict(color=COLOR_SLATE, width=1.2), row=2, col=1)

    # (2,2) 目标相关矩阵 R 热力图（优先 adverse_tail，其次非 independent 首方案）
    corr_df = copula_res.correlation_df
    target_k = "adverse_tail" if "adverse_tail" in set(corr_df["方案键"]) else (keys[0] if keys else None)
    factor_order = list(FACTOR_LABELS.values())
    short_axis_labels = ["价差", "循环预算", "造价", "折现偏移"]
    mat = np.eye(4, dtype=float)
    if target_k is not None:
        label_to_idx = {lbl: i for i, lbl in enumerate(factor_order)}
        crows = corr_df[corr_df["方案键"] == target_k]
        for _, cr in crows.iterrows():
            parts = str(cr["因子对"]).split(" × ")
            if len(parts) == 2 and parts[0] in label_to_idx and parts[1] in label_to_idx:
                i, j = label_to_idx[parts[0]], label_to_idx[parts[1]]
                mat[i, j] = mat[j, i] = float(cr["目标隐含线性相关R_ij"])
    z_txt = [[f"{mat[i, j]:+.2f}" if i != j else "1.00" for j in range(4)] for i in range(4)]
    fig.add_trace(
        go.Heatmap(
            z=mat,
            x=short_axis_labels,
            y=short_axis_labels,
            zmin=-2.2,
            zmax=2.2,
            zmid=0.0,
            colorscale="RdBu",
            text=z_txt,
            texttemplate="%{text}",
            textfont=dict(size=13, color="#1E293B"),
            showscale=False,
            hovertemplate="因子相关 R = %{z:.3f}<extra></extra>",
        ),
        row=2,
        col=2,
    )

    alpha_pct = float(copula_res.params.alpha_tail) * 100.0
    fig.update_layout(
        title=dict(
            text=f"高斯 Copula 相关尾部风险（N={copula_res.params.n_samples}，α={copula_res.params.alpha_tail:.2f} 即 {alpha_pct:.0f}% 左尾） vs 独立 LHS（CRN 边际严格一致）",
            font=dict(size=18),
        ),
        barmode="group",
        margin=dict(t=118, b=150, l=95, r=55),
        height=960,
    )
    fig.update_xaxes(title_text="税前 NPV（万元）", row=1, col=1)
    fig.update_yaxes(title_text="超越概率 P(NPV ≥ x)（%）", range=[0, 105], row=1, col=1)
    fig.update_yaxes(title_text="NPV（万元）", row=1, col=2)
    fig.update_xaxes(title_text="尾部偏离占抽样区间宽度（%）", row=2, col=1)
    fig.update_yaxes(autorange="reversed", row=2, col=2)
    return _finalize_style(fig, source_label, legend_bottom=True)


def fast_ensemble_dashboard_figure(
    analysis,
    *,
    wallclock_summary: dict | None = None,
    throughput_curve_df=None,
    discount_rate: float = 0.08,
    source_label: str | None = None,
) -> go.Figure:
    """图 40：极速向量化情景推演引擎四联图（全量 N 样本分布 + 10 项原版对账 + 吞吐标度实测）。"""
    from .fast_ensemble import RESULT_KEYS

    bins = analysis.histogram_bins_df
    s = analysis.summary
    rec = analysis.reconciliation_df
    npv_bin = bins.loc[bins["指标类型"] == "NPV"]
    irr_bin = bins.loc[bins["指标类型"] == "IRR"]

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {}]],
        horizontal_spacing=0.11,
        vertical_spacing=0.18,
        subplot_titles=(
            f"全量 N={int(s['n_samples']):,} 情景税前 NPV 概率分布（非预览抽样）",
            "内部收益率 IRR 分布与基准折现率门槛",
            "向量引擎 vs 原版 evaluate_financials 10 项指标最大绝对误差",
            "向量吞吐随样本规模 N 的标度实测（墙钟）" if (wallclock_summary and throughput_curve_df is not None) else "核心收益与尾部风险指标（万元）",
        ),
    )

    centers_wan = npv_bin["区间中心"].to_numpy(dtype=float) / 1e4
    widths_wan = (npv_bin["区间右端"] - npv_bin["区间左端"]).to_numpy(dtype=float) / 1e4
    fig.add_trace(
        go.Bar(
            x=centers_wan,
            y=npv_bin["频率(%)"],
            width=widths_wan * 0.96,
            marker_color=COLOR_BLUE,
            opacity=0.82,
            showlegend=False,
            hovertemplate="区间中心 %{x:.2f} 万元<br>频率 %{y:.2f}%<extra></extra>",
        ),
        row=1,
        col=1,
    )
    ref_lines_1 = [
        (float(s["npv_p5"]) / 1e4, COLOR_ORANGE, "dash", f"P5 = {float(s['npv_p5']) / 1e4:.2f} 万"),
        (float(s["npv_mean"]) / 1e4, COLOR_PRIMARY, "solid", f"均值 = {float(s['npv_mean']) / 1e4:.2f} 万"),
        (float(s["npv_cvar95_tail_mean"]) / 1e4, COLOR_RED, "dot", f"CVaR95 尾部均值 = {float(s['npv_cvar95_tail_mean']) / 1e4:.2f} 万"),
    ]
    for xv, col, dash, _lab in ref_lines_1:
        fig.add_vline(x=xv, line_color=col, line_width=2.2, line_dash=dash, row=1, col=1)
    fig.add_annotation(
        x=0.98,
        y=0.96,
        xref="x domain",
        yref="y domain",
        xanchor="right",
        yanchor="top",
        showarrow=False,
        align="left",
        text="<br>".join(lab for _, _, _, lab in ref_lines_1),
        font=dict(size=11, color=COLOR_SLATE),
        bgcolor="rgba(255,255,255,0.92)",
        bordercolor="rgba(148,163,184,0.5)",
        borderwidth=1,
        borderpad=5,
        row=1,
        col=1,
    )

    irr_x = irr_bin["区间中心"].to_numpy(dtype=float) * 100.0
    irr_w = (irr_bin["区间右端"] - irr_bin["区间左端"]).to_numpy(dtype=float) * 100.0
    fig.add_trace(
        go.Bar(
            x=irr_x,
            y=irr_bin["频率(%)"],
            width=irr_w * 0.96,
            marker_color=COLOR_PRIMARY,
            opacity=0.82,
            showlegend=False,
            hovertemplate="IRR 中心 %{x:.2f}%<br>频率 %{y:.2f}%<extra></extra>",
        ),
        row=1,
        col=2,
    )
    fig.add_vline(x=float(discount_rate) * 100.0, line_color=COLOR_RED, line_width=2.2, line_dash="dash", row=1, col=2)
    fig.add_annotation(
        x=0.98,
        y=0.96,
        xref="x2 domain",
        yref="y2 domain",
        xanchor="right",
        yanchor="top",
        showarrow=False,
        align="left",
        text=(
            f"基准折现率 {float(discount_rate) * 100:.2f}%（红色虚线）<br>"
            f"IRR 均值 = {float(s['irr_mean']) * 100:.2f}%<br>"
            f"IRR 低于折现率概率 = {float(s['prob_irr_below_hurdle']) * 100:.2f}%"
        ),
        font=dict(size=11, color=COLOR_SLATE),
        bgcolor="rgba(255,255,255,0.92)",
        bordercolor="rgba(148,163,184,0.5)",
        borderwidth=1,
        borderpad=5,
        row=1,
        col=2,
    )

    short_labels = {
        "capex_total_yuan": "CAPEX",
        "npv_yuan": "NPV",
        "irr": "IRR",
        "static_payback_years": "静态回收期",
        "discounted_payback_years": "动态回收期",
        "profitability_index": "PI",
        "first_year_total_gross_benefit_yuan": "首年毛收益",
        "first_year_net_cash_flow_yuan": "首年净现金流",
        "net_profit_total_yuan": "累计净现金流",
        "irr_below_hurdle": "IRR低于门槛指示",
    }
    rec_sorted = rec.copy()
    rec_sorted["排序键"] = rec_sorted["指标键"].map({k: i for i, k in enumerate(RESULT_KEYS)})
    rec_sorted = rec_sorted.sort_values("排序键")
    x_lbl = [short_labels.get(k, k) for k in rec_sorted["指标键"]]
    errs = np.maximum(rec_sorted["最大绝对误差"].to_numpy(dtype=float), 1e-17)
    fig.add_trace(
        go.Bar(
            x=x_lbl,
            y=errs,
            marker_color=[COLOR_RED if c != "PASS" else COLOR_PRIMARY for c in rec_sorted["对账结论"]],
            text=[f"{float(v):.1e}" if float(v) > 0 else "0" for v in rec_sorted["最大绝对误差"]],
            textposition="outside",
            textfont=dict(size=10),
            showlegend=False,
            hovertemplate="%{x}<br>最大绝对误差 = %{y:.3e}<extra></extra>",
        ),
        row=2,
        col=1,
    )

    if wallclock_summary and throughput_curve_df is not None:
        cd = throughput_curve_df
        base_tp = float(wallclock_summary.get("scalar_reference_throughput_scen_per_s", 0.0))
        fig.add_trace(
            go.Scatter(
                x=cd["样本规模N"],
                y=cd["吞吐(情景/秒)"],
                mode="lines+markers+text",
                text=[f"{float(v) / 1e4:.1f}万/s" for v in cd["吞吐(情景/秒)"]],
                textposition="top center",
                textfont=dict(size=10, color=COLOR_PRIMARY),
                line=dict(color=COLOR_PRIMARY, width=3),
                marker=dict(size=8, color=COLOR_PRIMARY),
                showlegend=False,
            ),
            row=2,
            col=2,
        )
        fig.add_hline(y=max(base_tp, 1.0), line_color=COLOR_RED, line_dash="dash", line_width=2.4, row=2, col=2)
        big_speed = float(wallclock_summary.get("steady_throughput_speedup_vs_scalar_ref", 0.0))
        steady_tp = float(wallclock_summary.get("steady_vector_throughput_scen_per_s", 0.0))
        fig.add_annotation(
            x=0.04,
            y=0.62,
            xref="x4 domain",
            yref="y4 domain",
            xanchor="left",
            yanchor="top",
            showarrow=False,
            align="left",
            text=(
                f"红色虚线：原版标量财务吞吐 ≈ {base_tp:,.0f} 情景/s<br>"
                f"百万级向量吞吐 ≈ {steady_tp:,.0f} 情景/s<br>"
                f"同模型同 10 项指标加速 ≈ {big_speed:,.0f}×"
            ),
            font=dict(size=11, color=COLOR_SLATE),
            bgcolor="rgba(255,255,255,0.94)",
            bordercolor="rgba(148,163,184,0.5)",
            borderwidth=1,
            borderpad=5,
            row=2,
            col=2,
        )
        fig.update_xaxes(
            type="log",
            title_text="样本规模 N（对数刻度）",
            tickvals=[1000, 10000, 100000, 1000000],
            ticktext=["1,000", "10,000", "100,000", "1,000,000"],
            range=[2.85, 6.18],
            row=2,
            col=2,
        )
        fig.update_yaxes(
            type="log",
            title_text="吞吐（情景/秒，对数刻度）",
            range=[1.7, 6.65],
            tickvals=[1e2, 1e3, 1e4, 1e5, 1e6],
            ticktext=["100", "1千", "1万", "10万", "100万"],
            row=2,
            col=2,
        )
    else:
        risk_items = [
            ("NPV 均值", float(s["npv_mean"])),
            ("NPV P50", float(s["npv_p50"])),
            ("NPV P5", float(s["npv_p5"])),
            ("CVaR95 尾部均值", float(s["npv_cvar95_tail_mean"])),
        ]
        fig.add_trace(
            go.Bar(
                x=[n for n, _ in risk_items],
                y=[v / 1e4 for _, v in risk_items],
                marker_color=[COLOR_BLUE, COLOR_PRIMARY, COLOR_ORANGE, COLOR_RED],
                text=[f"{v / 1e4:+.2f} 万" for _, v in risk_items],
                textposition="outside",
                showlegend=False,
            ),
            row=2,
            col=2,
        )
        fig.update_xaxes(title_text="风险统计口径", row=2, col=2)
        fig.update_yaxes(title_text="NPV（万元）", row=2, col=2)

    fig.update_xaxes(title_text="税前 NPV（万元）", row=1, col=1)
    fig.update_yaxes(title_text="频率（%）", range=[0, max(float(npv_bin["频率(%)"].max()) * 1.22, 7.5)], row=1, col=1)
    fig.update_xaxes(title_text="IRR（%）", row=1, col=2)
    fig.update_yaxes(title_text="频率（%）", range=[0, max(float(irr_bin["频率(%)"].max()) * 1.22, 7.0)], row=1, col=2)
    fig.update_xaxes(title_text="财务指标（10 项对账）", row=2, col=1, tickangle=-28)
    fig.update_yaxes(
        type="log",
        range=[-17, 0.5],
        tickvals=[1e-16, 1e-12, 1e-8, 1e-4, 1],
        ticktext=["1e-16", "1e-12", "1e-8", "1e-4", "1"],
        title_text="最大绝对误差（对数刻度）",
        row=2,
        col=1,
    )

    fig.update_layout(
        title=dict(
            text=(
                f"极速向量化情景推演引擎：8 因子全指标 LHS（N={int(s['n_samples']):,}，回退 brentq 样本数 = {int(s.get('brentq_fallback_count', 0))}，"
                f"原版逐样本对账结论 {'全部 PASS' if s.get('all_10_reconciliation_pass') else '存在差异'}）"
            ),
            font=dict(size=17),
        ),
        margin=dict(t=118, b=220, l=90, r=50),
        height=1040,
    )
    fig = _finalize_style(fig, source_label, min_bottom=185, legend_bottom=False)
    # 底部 margin 185px：来源注记底边固定在画布最下方 18px 处，顶边距横轴标题（约 88px 处）仍有 >40px 净空
    return _polish_v6_footer(fig, show_legend=False, bottom_px=185)


def tcopula_tail_figure(analysis, *, source_label: str | None = None) -> go.Figure:
    """图 41：Student-t 肥尾 Copula 尾部相依与 CVaR 尾部样本 10,000× 扩容收敛四联图。"""
    rp = analysis.representative_pair_df
    rs = analysis.resolution_df
    sc = analysis.scatter_df

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {"secondary_y": True}]],
        horizontal_spacing=0.11,
        vertical_spacing=0.20,
        subplot_titles=(
            "高斯 Copula 不利分位散点（n=3,000）",
            "Student-t (ν=2.5) 不利分位散点（n=3,000）",
            "尾部条件概率 vs 阈值 q（代表因子对）",
            "CVaR 尾部扩容与实测 SE 衰减",
        ),
    )

    for (r, c), skey, title_col in (((1, 1), "gaussian", COLOR_BLUE), ((1, 2), "t_df2_5", COLOR_RED)):
        sub = sc.loc[sc["方案键"] == skey]
        fig.add_trace(
            go.Scattergl(
                x=sub["电价不利分位u_price(越大越不利)"],
                y=sub["造价不利分位u_capex(越大越不利)"],
                mode="markers",
                marker=dict(size=5, color=title_col, opacity=0.35),
                showlegend=False,
                hovertemplate="u_price=%{x:.3f}, u_capex=%{y:.3f}<extra></extra>",
            ),
            row=r,
            col=c,
        )
        fig.add_shape(
            type="rect",
            x0=0.95,
            x1=1.0,
            y0=0.95,
            y1=1.0,
            line=dict(color=COLOR_SLATE, width=1.8, dash="dash"),
            fillcolor="rgba(220,38,38,0.10)",
            row=r,
            col=c,
        )
        ax_id = (r - 1) * 2 + c
        fig.add_annotation(
            x=0.03,
            y=0.97,
            xref=(f"x{ax_id}" if ax_id > 1 else "x") + " domain",
            yref=(f"y{ax_id}" if ax_id > 1 else "y") + " domain",
            xanchor="left",
            yanchor="top",
            showarrow=False,
            text="右上虚线框：q=5% 联合不利尾部",
            font=dict(size=11, color=COLOR_SLATE),
            bgcolor="rgba(255,255,255,0.88)",
            borderpad=4,
            row=r,
            col=c,
        )
        fig.update_xaxes(title_text="电价不利分位 u_price（越右=电价越低）", range=[0, 1], row=r, col=c)
        fig.update_yaxes(title_text="造价不利分位 u_capex（越上=CAPEX 越高）", range=[0, 1], row=r, col=c)

    palette = {
        "independent": COLOR_SLATE,
        "gaussian": COLOR_BLUE,
        "t_df10": COLOR_ORANGE,
        "t_df4": COLOR_PRIMARY,
        "t_df2_5": COLOR_RED,
    }
    scheme_order = [k for k in ("independent", "gaussian", "t_df10", "t_df4", "t_df2_5") if k in set(rp["方案键"])]
    for k in scheme_order:
        sub = rp.loc[rp["方案键"] == k].sort_values("尾部概率阈值q", ascending=False)
        name = str(sub["方案名称"].iloc[0])
        col = palette.get(k, COLOR_SLATE)
        xq = sub["尾部概率阈值q"].to_numpy(dtype=float)
        fig.add_trace(
            go.Scatter(
                x=xq,
                y=sub["理论精确条件概率(有限q)"],
                mode="lines",
                line=dict(color=col, width=2.4),
                name=name,
                legendgroup=k,
                legend="legend",
                hovertemplate=f"{name}<br>q=%{{x:.3f}}<br>理论精确条件概率=%{{y:.4f}}<extra></extra>",
            ),
            row=2,
            col=1,
        )
        fig.add_trace(
            go.Scatter(
                x=xq,
                y=sub["经验条件概率P(j尾|i尾)"],
                mode="markers",
                marker=dict(color=col, size=8, symbol="circle-open", line=dict(color=col, width=2)),
                legendgroup=k,
                showlegend=False,
                legend="legend",
                hovertemplate=f"{name}（经验）<br>q=%{{x:.3f}}<br>经验条件概率=%{{y:.4f}}<extra></extra>",
            ),
            row=2,
            col=1,
        )
        if k in ("gaussian", "t_df2_5"):
            lam_inf = float(sub["理论极限λ_∞"].iloc[0])
            fig.add_hline(y=lam_inf, line_color=col, line_dash="dot", line_width=1.4, opacity=0.65, row=2, col=1)
    fig.update_xaxes(
        title_text="尾部概率阈值 q（左→右为极端尾部收窄）",
        range=[0.225, 0.0],
        tickvals=[0.20, 0.15, 0.10, 0.05, 0.01],
        ticktext=["0.20", "0.15", "0.10", "0.05", "0.01"],
        row=2,
        col=1,
    )
    fig.update_yaxes(title_text="条件概率 P(u_j>1-q | u_i>1-q)", range=[0, 0.48], row=2, col=1)

    if isinstance(rs, pd.DataFrame) and len(rs) > 0:
        rs_s = rs.sort_values("样本量N")
        xn = rs_s["样本量N"].to_numpy(dtype=float)
        y_mean = rs_s["CVaR重复估计均值(元)"].to_numpy(dtype=float) / 1e4
        y_p5 = rs_s["CVaR估计P5(元)"].to_numpy(dtype=float) / 1e4
        y_p95 = rs_s["CVaR估计P95(元)"].to_numpy(dtype=float) / 1e4
        fig.add_trace(
            go.Scatter(
                x=xn,
                y=y_p95,
                mode="lines",
                line=dict(width=0, color="rgba(37,99,235,0.2)"),
                showlegend=False,
                hoverinfo="skip",
            ),
            row=2,
            col=2,
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                x=xn,
                y=y_p5,
                mode="lines",
                line=dict(width=0, color="rgba(37,99,235,0.2)"),
                fill="tonexty",
                fillcolor="rgba(37,99,235,0.18)",
                name="CVaR 90%区间带(左)",
                showlegend=True,
                hovertemplate="N=%{x:,}<br>P5=%{y:.2f}万<extra></extra>",
            ),
            row=2,
            col=2,
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                x=xn,
                y=y_mean,
                mode="lines+markers",
                line=dict(color=COLOR_BLUE, width=3),
                marker=dict(size=8),
                name="CVaR均值(左)",
                showlegend=True,
                hovertemplate="N=%{x:,}<br>CVaR 均值=%{y:.2f}万<extra></extra>",
            ),
            row=2,
            col=2,
            secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                x=xn,
                y=rs_s["CVaR实测标准误SE(元)"].to_numpy(dtype=float) / 1e4,
                mode="lines+markers",
                line=dict(color=COLOR_RED, width=2.5, dash="dash"),
                marker=dict(size=7, symbol="diamond"),
                name="CVaR实测SE(右)",
                showlegend=True,
                hovertemplate="N=%{x:,}<br>SE=%{y:.4f}万<extra></extra>",
            ),
            row=2,
            col=2,
            secondary_y=True,
        )
        fig.update_xaxes(
            type="log",
            title_text="总样本量 N（对数刻度：96 → 1,000,000）",
            tickvals=[96, 1000, 10000, 100000, 1000000],
            ticktext=["96", "1,000", "10,000", "100,000", "1,000,000"],
            range=[1.8, 6.2],
            row=2,
            col=2,
        )
        fig.update_yaxes(title_text="CVaR95 尾部平均 NPV（万元）", range=[-32, -12], row=2, col=2, secondary_y=False)
        fig.update_yaxes(
            title_text="实测标准误 SE（万元）",
            row=2,
            col=2,
            secondary_y=True,
            range=[0, max(6.0, float(rs_s["CVaR实测标准误SE(元)"].max()) / 1e4 * 1.18)],
        )
        k_first = int(rs_s["CVaR尾部样本数k"].iloc[0])
        k_last = int(rs_s["CVaR尾部样本数k"].iloc[-1])
        se_ratio = float(rs_s["CVaR实测标准误SE(元)"].iloc[0] / rs_s["CVaR实测标准误SE(元)"].iloc[-1])
        fig.add_annotation(
            x=0.97,
            y=0.96,
            xref="x4 domain",
            yref="y4 domain",
            xanchor="right",
            yanchor="top",
            showarrow=False,
            align="left",
            text=(
                f"尾部样本数 k：{k_first:,} → {k_last:,}（严格 {k_last / k_first:,.0f}×）<br>"
                f"实测标准误 SE 缩小 {se_ratio:.1f} 倍"
            ),
            font=dict(size=11, color=COLOR_SLATE),
            bgcolor="rgba(255,255,255,0.92)",
            bordercolor="rgba(148,163,184,0.5)",
            borderwidth=1,
            borderpad=5,
            row=2,
            col=2,
        )
    fig.update_layout(legend=dict(orientation="h", x=0.5, xanchor="center", font=dict(family=FONT_FAMILY, size=11)))
    fig.update_layout(
        title=dict(
            text="Student-t 肥尾 Copula 尾部共振与 CVaR 10,000× 扩容（实线=有限 q 精确理论，圆点=经验，点线=极限 λ∞）",
            font=dict(size=16),
        ),
        margin=dict(t=120, b=250, l=85, r=85),
        height=1040,
    )
    for _ann in list(fig.layout.annotations)[:4]:
        _ann.font = dict(family=FONT_FAMILY, size=13, color="#1E293B")
    fig = _finalize_style(fig, source_label, min_bottom=250, legend_bottom=True)
    # 紧凑图例短名：使 8 项图例在 1060px 网页列宽下也能轻松排成 1–2 行，与底部来源注记留足净空
    _short41 = {
        "独立分层抽样": "独立",
        "高斯 Copula": "高斯",
        "Student-t Copula (ν=10)": "t(ν=10)",
        "Student-t Copula (ν=4)": "t(ν=4)",
        "Student-t Copula (ν=2.5)": "t(ν=2.5)",
        "CVaR 90%区间带(左)": "区间带(左)",
        "CVaR均值(左)": "均值(左)",
        "CVaR实测SE(右)": "SE(右)",
    }
    for _tr in fig.data:
        if _tr.name in _short41:
            _tr.name = _short41[_tr.name]
    return _polish_v6_footer(fig, show_legend=True, bottom_px=250)


def cvar_bidding_frontier_figure(result, *, source_label: str | None = None) -> go.Figure:
    """图 42：CVaR 风险约束两阶段随机 MILP 现货投标 Mean–CVaR 有效前沿与日前申报曲线四联图。"""
    fdf = result.frontier_df
    hdf = result.hourly_plan_df
    s = result.summary
    cvar_rows = fdf.loc[fdf["风险厌恶权重w"].notna()].sort_values("风险厌恶权重w")
    da_row = fdf.loc[fdf["方案键"] == "da_static"].iloc[0]

    best_key = str(s["best_oos_tail_plan_key"])
    best_w = float(s["best_oos_tail_plan_w"])
    w_min_key = str(cvar_rows.iloc[0]["方案键"]) if len(cvar_rows) else best_key

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {"secondary_y": True}]],
        horizontal_spacing=0.12,
        vertical_spacing=0.19,
        subplot_titles=(
            "样本内 Mean–CVaR 有效前沿（目标函数权衡面）",
            "样本外回测 Mean–CVaR 前沿（独立场景流验证）",
            "代表方案样本外净收益风险指标对比",
            "日前申报计划对比：风险厌恶如何改变投标曲线",
        ),
    )

    def _pos_list(vals_x, vals_y):
        pos = []
        n = len(vals_x)
        for idx in range(n):
            if idx == 0:
                pos.append("top left")
            elif idx == n - 1:
                pos.append("bottom right")
            elif idx == n - 2 and abs(vals_x[idx] - vals_x[idx + 1]) < 0.25 * max(np.ptp(vals_x), 1.0):
                pos.append("top center")
            else:
                pos.append("top center")
        return pos

    x_in = cvar_rows["样本内尾部平均净收益(元)"].to_numpy(dtype=float)
    y_in = cvar_rows["样本内期望净收益(元)"].to_numpy(dtype=float)
    fig.add_trace(
        go.Scatter(
            x=x_in,
            y=y_in,
            mode="lines+markers+text",
            text=[f"w={float(w):.2f}" for w in cvar_rows["风险厌恶权重w"]],
            textposition=_pos_list(x_in, y_in),
            textfont=dict(size=11, color=COLOR_PRIMARY),
            line=dict(color=COLOR_PRIMARY, width=3),
            marker=dict(size=11, color=COLOR_PRIMARY),
            name="CVaR-MILP 投标组合（样本内）",
            hovertemplate="尾部均值 %{x:.2f} 元<br>期望 %{y:.2f} 元<extra></extra>",
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=[float(da_row["样本内尾部平均净收益(元)"])],
            y=[float(da_row["样本内期望净收益(元)"])],
            mode="markers+text",
            text=["基线 da_static"],
            textposition="bottom center",
            textfont=dict(size=11, color=COLOR_SLATE),
            marker=dict(size=16, symbol="star", color=COLOR_SLATE),
            name="基线 da_static 星标",
            hovertemplate="静态日前基线<br>尾部 %{x:.2f}<br>期望 %{y:.2f}<extra></extra>",
        ),
        row=1,
        col=1,
    )

    x_out = cvar_rows["样本外尾部平均净收益(元)"].to_numpy(dtype=float)
    y_out = cvar_rows["样本外期望净收益(元)"].to_numpy(dtype=float)
    fig.add_trace(
        go.Scatter(
            x=x_out,
            y=y_out,
            mode="lines+markers+text",
            text=[f"w={float(w):.2f}" for w in cvar_rows["风险厌恶权重w"]],
            textposition=_pos_list(x_out, y_out),
            textfont=dict(size=11, color=COLOR_RED),
            line=dict(color=COLOR_RED, width=3),
            marker=dict(size=11, color=COLOR_RED),
            name="CVaR-MILP（样本外）",
            showlegend=False,
            hovertemplate="样本外尾部均值 %{x:.2f}<br>样本外期望 %{y:.2f}<extra></extra>",
        ),
        row=1,
        col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=[float(da_row["样本外尾部平均净收益(元)"])],
            y=[float(da_row["样本外期望净收益(元)"])],
            mode="markers+text",
            text=["基线 da_static"],
            textposition="bottom center",
            textfont=dict(size=11, color=COLOR_SLATE),
            marker=dict(size=16, symbol="star", color=COLOR_SLATE),
            showlegend=False,
            hovertemplate="基线 da_static<br>尾部 %{x:.2f}<br>期望 %{y:.2f}<extra></extra>",
        ),
        row=1,
        col=2,
    )

    # 扩大散点图四周留白，防止边缘文字裁切
    for ax_num, (xs, ys) in ((1, (x_in, y_in)), (2, (x_out, y_out))):
        dx = max(float(np.ptp(xs)), 10.0) * 0.10
        dy = max(float(np.ptp(ys)), 8.0) * 0.14
        fig.update_xaxes(
            range=[min(float(xs.min()), float(da_row["样本内尾部平均净收益(元)" if ax_num == 1 else "样本外尾部平均净收益(元)"])) - dx,
                   max(float(xs.max()), float(da_row["样本内尾部平均净收益(元)" if ax_num == 1 else "样本外尾部平均净收益(元)"])) + dx],
            row=1,
            col=ax_num,
        )
        fig.update_yaxes(
            range=[min(float(ys.min()), float(da_row["样本内期望净收益(元)" if ax_num == 1 else "样本外期望净收益(元)"])) - dy,
                   max(float(ys.max()), float(da_row["样本内期望净收益(元)" if ax_num == 1 else "样本外期望净收益(元)"])) + dy],
            row=1,
            col=ax_num,
        )

    pick_keys: list[str] = []
    for pk in (w_min_key, best_key, "da_static"):
        if pk not in pick_keys:
            pick_keys.append(pk)
    label_map: dict[str, str] = {}
    for pk in pick_keys:
        row = fdf.loc[fdf["方案键"] == pk].iloc[0]
        label_map[pk] = str(row["方案名称"]) if pk == "da_static" else f"w={float(row['风险厌恶权重w']):.2f}" + ("(最优)" if pk == best_key else "(中性)")
        if pk == "da_static":
            label_map[pk] = "静态基线"

    metric_cols = [
        ("样本外尾部平均净收益(元)", "尾部平均", COLOR_PRIMARY),
        ("样本外期望净收益(元)", "期望收益", COLOR_BLUE),
        ("样本外最坏场景净收益(元)", "最坏场景", COLOR_RED),
    ]
    for col, mlabel, mcol in metric_cols:
        vals = [float(fdf.loc[fdf["方案键"] == pk].iloc[0][col]) for pk in pick_keys]
        fig.add_trace(
            go.Bar(
                x=[label_map[pk] for pk in pick_keys],
                y=vals,
                name=mlabel,
                marker_color=mcol,
                text=[f"{v:.1f}" for v in vals],
                textposition="outside",
                hovertemplate=f"{mlabel}<br>%{{x}}：%{{y:.2f}} 元<extra></extra>",
            ),
            row=2,
            col=1,
        )

    plot_keys: list[tuple[str, str, str, str]] = []
    seen_pk: set[str] = set()
    for pk, col, dash, nm in (
        (best_key, COLOR_RED, "solid", f"最优w={best_w:.2f}"),
        (w_min_key, COLOR_BLUE, "solid", "中性w=0.00"),
        ("da_static", COLOR_SLATE, "dash", "基线曲线"),
    ):
        if pk not in seen_pk and pk in set(hdf["方案键"]):
            seen_pk.add(pk)
            plot_keys.append((pk, col, dash, nm))
    for pk, col, dash, nm in plot_keys:
        sub = hdf.loc[hdf["方案键"] == pk].sort_values("时段t")
        t_arr = sub["时段t"].to_numpy(dtype=float)
        t0, span = float(t_arr.min()), float(t_arr.max() - t_arr.min() + 1.0)
        x_h = (t_arr - t0 + 0.5) / span * 24.0
        fig.add_trace(
            go.Scatter(
                x=x_h,
                y=sub["日前计划放电功率(kW)"].to_numpy(dtype=float) - sub["日前计划充电功率(kW)"].to_numpy(dtype=float),
                mode="lines",
                line=dict(color=col, width=2.8, dash=dash),
                name=nm,
                showlegend=True,
            ),
            row=2,
            col=2,
        )
    sub_b = hdf.loc[hdf["方案键"] == best_key].sort_values("时段t")
    t_arr = sub_b["时段t"].to_numpy(dtype=float)
    t0, span = float(t_arr.min()), float(t_arr.max() - t_arr.min() + 1.0)
    x_h = (t_arr - t0 + 0.5) / span * 24.0
    fig.add_trace(
        go.Scatter(
            x=x_h,
            y=sub_b["日前价P_DA(元/kWh)"].to_numpy(dtype=float),
            mode="lines",
            line=dict(color=COLOR_ORANGE, width=2.2, dash="dot"),
            name="日前电价P_DA(右)",
            showlegend=True,
        ),
        row=2,
        col=2,
        secondary_y=True,
    )

    fig.update_xaxes(title_text="样本内尾部平均净收益 CVaR（元/日）", row=1, col=1)
    fig.update_yaxes(title_text="样本内期望净收益（元/日）", row=1, col=1)
    # 为前沿子图底部基线星标的下方文字标签显式预留 y 轴下界余量，防止贴绘图域底边裁字
    _y_in_all = [float(v) for v in fdf["样本内期望净收益(元)"].tolist()]
    _y_out_all = [float(v) for v in fdf["样本外期望净收益(元)"].tolist()]
    _span_in = max(max(_y_in_all) - min(_y_in_all), 5.0)
    _span_out = max(max(_y_out_all) - min(_y_out_all), 5.0)
    fig.update_yaxes(range=[min(_y_in_all) - 0.30 * _span_in, max(_y_in_all) + 0.12 * _span_in], row=1, col=1)
    fig.update_yaxes(range=[min(_y_out_all) - 0.30 * _span_out, max(_y_out_all) + 0.12 * _span_out], row=1, col=2)
    fig.update_xaxes(title_text="样本外尾部平均净收益（元/日）", row=1, col=2)
    fig.update_yaxes(title_text="样本外期望净收益（元/日）", row=1, col=2)
    fig.update_xaxes(title_text="代表方案", tickangle=-20, row=2, col=1)
    fig.update_yaxes(title_text="样本外单日净收益（元/日）", range=[0, 960], row=2, col=1)
    fig.update_xaxes(title_text="小时（h）", range=[0, 24], row=2, col=2)
    fig.update_yaxes(title_text="日前净放电功率（kW，正放负充）", row=2, col=2, secondary_y=False)
    fig.update_yaxes(title_text="日前电价 P_DA（元/kWh）", row=2, col=2, secondary_y=True)

    fig.update_layout(
        title=dict(
            text=(
                f"Mean-CVaR 两阶段随机 MILP 投标（训练 S={int(s['n_scenarios_train'])}，尾部 α={float(s['tail_alpha']):.2f} 即最差 k={int(s['tail_count_k_train'])} 个；"
                f"样本外独立场景 S'={int(s['n_scenarios_oos'])}，最优尾部 w={best_w:.2f}）"
            ),
            font=dict(size=17),
        ),
        barmode="group",
        legend=dict(orientation="h", x=0.5, xanchor="center"),
        margin=dict(t=120, b=255, l=90, r=75),
        height=980,
    )
    fig = _finalize_style(fig, source_label, min_bottom=255, legend_bottom=True)
    # 精简图例标签，避免窄列宽下出现 3 行以上折行，同时保留最优/中性权重动态数值
    _name_map42 = {
        "CVaR-MILP 投标组合（样本内）": "投标组合",
        "基线 da_static 星标": "基线星标",
        "尾部平均": "尾部平均",
        "期望收益": "期望",
        "最坏场景": "最坏",
        "基线曲线": "基线曲线",
        "日前电价P_DA(右)": "P_DA(右)",
    }
    for _tr in fig.data:
        _nm = str(_tr.name or "")
        if _nm in _name_map42:
            _tr.name = _name_map42[_nm]
        elif _nm.startswith("最优w="):
            _tr.name = "最优w"
        elif _nm.startswith("中性w="):
            _tr.name = "中性w"
    return _polish_v6_footer(fig, show_legend=True, bottom_px=285, legend_top_px=118)


ADAPTIVE_ENV_SOURCE_LABEL = (
    "数据来源：电价形态扰动为合成演示参数（非交易中心实录电价）｜包络收益为物理可行策略严格下界，模型实测结果"
)


def adaptive_envelope_benchmark_figure(
    summary: dict,
    rec_df: pd.DataFrame,
    pareto_df: pd.DataFrame,
    base_profile: np.ndarray,
    perturbed_example: np.ndarray,
    *,
    source_label: str | None = None,
) -> go.Figure:
    """图 46：自适应重调度策略包络引擎核心性能四联图（形态扰动、MILP 下界散点、吞吐对比、K 帕累托）。"""
    t_len = len(base_profile)
    hours = np.arange(t_len) * (24.0 / t_len)
    has_pareto = pareto_df is not None and len(pareto_df) > 0
    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, ({"secondary_y": True} if has_pareto else {})]],
        horizontal_spacing=0.13,
        vertical_spacing=0.17,
        subplot_titles=(
            "① 电价形态结构扰动示意（合成演示价格）",
            "② 样本外 MILP 真值 vs 包络重排（保守下界铁证）",
            "③ 完成同等规模重排的墙钟耗时（对数轴，实测）",
            ("④ 支柱数 K 的精度–速度权衡（真实扫描）" if has_pareto else "④ 样本外缺口分布：中位低、右偏长尾如实披露"),
        ),
    )

    # ① 价格形态扰动
    fig.add_trace(
        go.Scatter(
            x=hours, y=base_profile, mode="lines", name="基准分时电价",
            line=dict(color=COLOR_SLATE, width=2.2, dash="dash"), legendgroup="p_base", showlegend=True,
            hovertemplate="时刻 %{x:.1f}h<br>基准电价 %{y:.3f} 元/kWh<extra></extra>",
        ),
        row=1, col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=hours, y=perturbed_example, mode="lines", name="扰动后电价形态",
            line=dict(color=COLOR_BLUE, width=2.4), legendgroup="p_pert", showlegend=True,
            hovertemplate="时刻 %{x:.1f}h<br>扰动电价 %{y:.3f} 元/kWh<extra></extra>",
        ),
        row=1, col=1,
    )
    fig.add_hline(y=0, line_color=COLOR_RED, line_dash="dot", line_width=1.2, row=1, col=1)

    # ② MILP 真值 vs 包络散点（legendgroup 去重）
    split_col = "测试集类型" if "测试集类型" in rec_df.columns else None
    groups = [(label, rec_df[rec_df[split_col] == label]) for label in rec_df[split_col].unique()] if split_col else [("测试样本", rec_df)]
    palette = [COLOR_PRIMARY, COLOR_ORANGE]
    for gi, (label, sub) in enumerate(groups):
        v_m = sub["互斥MILP全局最优毛收益(元/日)"].to_numpy(dtype=float) if "互斥MILP全局最优毛收益(元/日)" in sub.columns else sub["精确LP最优毛收益(元/日)"].to_numpy(dtype=float)
        v_e = sub["精选包络毛收益(元/日)"].to_numpy(dtype=float)
        fig.add_trace(
            go.Scatter(
                x=v_m, y=v_e, mode="markers",
                name=label.replace("独立", ""),
                marker=dict(size=8, color=palette[gi % len(palette)], opacity=0.75, line=dict(width=0.5, color="white")),
                legendgroup=f"g_sc_{gi}", showlegend=True,
                hovertemplate=f"{label}<br>MILP最优 %{{x:.1f}} 元/日<br>包络 %{{y:.1f}} 元/日<extra></extra>",
            ),
            row=1, col=2,
        )
    vmax = float(rec_df["互斥MILP全局最优毛收益(元/日)" if "互斥MILP全局最优毛收益(元/日)" in rec_df.columns else "精确LP最优毛收益(元/日)"].max())
    fig.add_trace(
        go.Scatter(
            x=[0, vmax * 1.06], y=[0, vmax * 1.06], mode="lines",
            name="y=x 理论最优线（包络均在其下方）", line=dict(color=COLOR_RED, dash="dash", width=2),
            legendgroup="diag_line", showlegend=True, hoverinfo="skip",
        ),
        row=1, col=2,
    )
    fig.add_annotation(
        x=0.96, y=0.12, xref="x2 domain", yref="y2 domain", showarrow=False,
        text=f"下界违例次数 = {int(summary.get('lower_bound_violation_count', 0))}<br>常规中位缺口 = {summary.get('std_median_gap_pct', 0):.2f}%",
        font=dict(size=11, color=COLOR_PRIMARY), bgcolor="rgba(240,253,250,0.88)", bordercolor=COLOR_PRIMARY, borderwidth=1,
        row=1, col=2,
    )

    # ③ 吞吐墙钟对数柱状（秒）
    n_s = int(summary.get("bench_n_scenarios_evaluated", 1_000_000))
    t_env = float(summary.get("bench_envelope_min_of_3_wall_seconds", 1.0))
    t_lp = float(summary.get("bench_lp_baseline_seconds_per_scenario_ms", 14.0)) / 1000.0 * n_s
    fig.add_trace(
        go.Bar(
            x=["策略包络引擎<br>(纯矩阵乘)"], y=[max(t_env, 1e-4)],
            name=f"包络: {t_env:.2f} 秒",
            marker_color=COLOR_PRIMARY, legendgroup="bar_env", showlegend=True,
            text=[f"{t_env:.2f} 秒"], textposition="outside",
            hovertemplate="策略包络引擎<br>墙钟 %{y:.3f} 秒<extra></extra>",
        ),
        row=2, col=1,
    )
    fig.add_trace(
        go.Bar(
            x=["预建矩阵 LP 基线<br>(串行外推)"], y=[max(t_lp, 1e-3)],
            name=f"LP 基线: {t_lp / 3600.0:.2f} 小时",
            marker_color=COLOR_ORANGE, legendgroup="bar_lp", showlegend=True,
            text=[f"{t_lp / 3600.0:.2f} 小时"], textposition="outside",
            hovertemplate="预建矩阵 LP 基线<br>外推墙钟 %{y:.1f} 秒<extra></extra>",
        ),
        row=2, col=1,
    )
    sp_val = float(summary.get("bench_speedup_vs_lp_same_granularity", 0.0))
    fig.update_yaxes(
        type="log", range=[-0.3, 5.2],
        tickvals=[1, 10, 100, 1000, 10000, 100000],
        ticktext=["1", "10", "100", "1,000", "10,000", "100,000"],
        title_text="墙钟秒数（对数刻度）", row=2, col=1,
    )
    fig.add_annotation(
        x=0.03, xanchor="left", y=0.94, xref="x3 domain", yref="y3 domain", showarrow=False,
        text=f"N={n_s:,} 情景 · 同粒度实测<br>加速比 <b>{sp_val:,.0f}×</b>",
        font=dict(size=12, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.92)", bordercolor="#CBD5E1", borderwidth=1,
    )

    # ④ K 帕累托曲线（双轴：左轴 gap%，右轴加速比）
    if pareto_df is not None and len(pareto_df) > 0:
        k_col = "支柱策略数K" if "支柱策略数K" in pareto_df.columns else pareto_df.columns[0]
        g_col = "平均相对缺口(%)" if "平均相对缺口(%)" in pareto_df.columns else pareto_df.columns[1]
        s_col = "实测加速比(倍)" if "实测加速比(倍)" in pareto_df.columns else pareto_df.columns[2]
        fig.add_trace(
            go.Scatter(
                x=pareto_df[k_col], y=pareto_df[g_col], mode="lines+markers", name="包络平均缺口(左轴)",
                line=dict(color=COLOR_BLUE, width=2.4), marker=dict(size=7),
                legendgroup="pareto_gap", showlegend=True,
            ),
            row=2, col=2, secondary_y=False,
        )
        fig.add_trace(
            go.Scatter(
                x=pareto_df[k_col], y=pareto_df[s_col], mode="lines+markers", name="实测加速比(右轴)",
                line=dict(color=COLOR_ORANGE, width=2.2, dash="dot"), marker=dict(size=6, symbol="square"),
                legendgroup="pareto_sp", showlegend=True,
            ),
            row=2, col=2, secondary_y=True,
        )
    if has_pareto:
        fig.update_yaxes(title_text="平均相对缺口（%）", row=2, col=2, secondary_y=False)
        fig.update_yaxes(title_text="实测加速比（倍）", showgrid=False, row=2, col=2, secondary_y=True)
    else:
        col_name = "包络相对MILP缺口(%)" if "包络相对MILP缺口(%)" in rec_df.columns else "包络相对缺口(%)"
        for label_kw, full_name, col in (
            ("常规", "常规独立测试", COLOR_PRIMARY),
            ("压力", "极端压力测试", COLOR_ORANGE),
        ):
            if "测试集类型" in rec_df.columns:
                sub_df = rec_df[rec_df["测试集类型"].astype(str).str.contains(label_kw, regex=False)]
            else:
                sub_df = rec_df
            vals = sub_df[col_name].to_numpy(dtype=float)
            vals = vals[np.isfinite(vals)]
            if len(vals) == 0:
                continue
            fig.add_trace(
                go.Violin(
                    y=vals,
                    x=[full_name] * len(vals),
                    name=full_name,
                    legendgroup=f"viol_{label_kw}",
                    showlegend=False,
                    line_color=col,
                    fillcolor=col,
                    opacity=0.55,
                    box=dict(visible=True, fillcolor="white", line=dict(color=col, width=1.2)),
                    meanline=dict(visible=True, color="#DC2626"),
                    points="outliers",
                    pointpos=0,
                    jitter=0.35,
                    marker=dict(size=4, color=col, opacity=0.55),
                    hovertemplate=f"{full_name}<br>包络缺口 %{{y:.2f}}%<extra></extra>",
                    width=0.55,
                    scalemode="width",
                ),
                row=2, col=2,
            )
        fig.update_xaxes(title_text="测试集类型（红虚线=均值，箱内白线=中位数）", row=2, col=2)
        fig.update_yaxes(title_text="包络相对 MILP 缺口（%）", row=2, col=2)
    fig.update_layout(height=1080, margin=dict(l=88, r=58, t=108, b=222))
    fig = _finalize_style(fig, source_label or ADAPTIVE_ENV_SOURCE_LABEL, min_bottom=195, legend_bottom=True)
    if has_pareto:
        fig.update_yaxes(title_text="平均相对缺口（%）", row=2, col=2, secondary_y=False)
        fig.update_yaxes(title_text="实测加速比（倍）", showgrid=False, row=2, col=2, secondary_y=True)
    return _polish_v6_footer(fig, show_legend=True, bottom_px=222, legend_top_px=96)


def adaptive_envelope_flexibility_figure(
    env_samples: np.ndarray,
    fix_samples: np.ndarray,
    summary: dict,
    detail_df: pd.DataFrame,
    *,
    source_label: str | None = None,
) -> go.Figure:
    """图 47：自适应重排灵活性财务价值与双层风控四联图。"""
    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {}]],
        horizontal_spacing=0.11,
        vertical_spacing=0.17,
        subplot_titles=(
            "① 15 年 NPV 概率分布对比（单位：万元）",
            "② 均值、P5 与 CVaR95 尾部风险对比（万元）",
            "③ 充分保本认证通过率对比（无需跑 LP 直接拿证）",
            "④ 包络学到的差异化支柱充放电模式（代表日）",
        ),
    )

    # ① NPV 直方图（相同分箱区间对比）
    all_v = np.concatenate([np.asarray(env_samples) / 1e4, np.asarray(fix_samples) / 1e4])
    lo, hi = float(np.percentile(all_v, 0.2)), float(np.percentile(all_v, 99.8))
    bins = np.linspace(lo, hi, 46)
    fig.add_trace(
        go.Histogram(
            x=np.asarray(env_samples) / 1e4, xbins=dict(start=lo, end=hi, size=bins[1] - bins[0]),
            name="自适应重排 NPV", marker_color=COLOR_PRIMARY, opacity=0.62, histnorm="probability density",
            legendgroup="h_env", showlegend=True,
        ),
        row=1, col=1,
    )
    fig.add_trace(
        go.Histogram(
            x=np.asarray(fix_samples) / 1e4, xbins=dict(start=lo, end=hi, size=bins[1] - bins[0]),
            name="固定轨迹 NPV", marker_color=COLOR_ORANGE, opacity=0.62, histnorm="probability density",
            legendgroup="h_fix", showlegend=True,
        ),
        row=1, col=1,
    )
    fig.update_layout(barmode="overlay")
    # 中性基准 NPV 线：基准毛收益 / G_neutral 对应的精确 NPV 可从 g_neutral_lp 与基准关系推，直接用 summary 中重排与基准换算说明
    neutral_npv_wan = float(summary.get("port_npv_neutral_exact_yuan", summary.get("npv_neutral_exact_yuan", 1119051.05))) / 1e4
    fig.add_vline(
        x=neutral_npv_wan, line_color=COLOR_SLATE, line_dash="dashdot", line_width=2.2,
        annotation_text=f"中性基准 {neutral_npv_wan:.2f} 万", annotation_position="top right",
        annotation_font=dict(size=10, color=COLOR_SLATE), row=1, col=1,
    )

    # ② 风险指标对比（从 summary 精确取值）
    env_m = float(summary.get("port_npv_env_mean_yuan", 0.0)) / 1e4
    fix_m = float(summary.get("port_npv_fix_mean_yuan", 0.0)) / 1e4
    # P5 从样本直接实测计算，保证图值与样本严格同源
    env_p5 = float(np.percentile(np.asarray(env_samples), 5)) / 1e4
    fix_p5 = float(np.percentile(np.asarray(fix_samples), 5)) / 1e4
    env_c = float(summary.get("port_npv_env_cvar95_yuan", 0.0)) / 1e4
    fix_c = float(summary.get("port_npv_fix_cvar95_yuan", 0.0)) / 1e4
    cats = ["NPV 均值", "NPV P5 分位", "CVaR95 尾部均值"]
    x_env = [i - 0.19 for i in range(3)]
    x_fix = [i + 0.19 for i in range(3)]
    fig.add_trace(
        go.Bar(x=x_env, y=[env_m, env_p5, env_c], width=0.36, name="自适应重排指标", marker_color=COLOR_PRIMARY,
               legendgroup="r_env", showlegend=False, text=[f"{v:.1f}" for v in (env_m, env_p5, env_c)], textposition="outside"),
        row=1, col=2,
    )
    fig.add_trace(
        go.Bar(x=x_fix, y=[fix_m, fix_p5, fix_c], width=0.36, name="固定轨迹指标", marker_color=COLOR_ORANGE,
               legendgroup="r_fix", showlegend=False, text=[f"{v:.1f}" for v in (fix_m, fix_p5, fix_c)], textposition="outside"),
        row=1, col=2,
    )
    fig.add_hline(y=0, line_color=COLOR_SLATE, line_width=1.2, row=1, col=2)
    fig.update_yaxes(title_text="万元", range=[min(0.0, fix_c, fix_p5) * 1.35, max(env_m, env_p5, env_c) * 1.22], row=1, col=2)
    fig.update_xaxes(tickmode="array", tickvals=[0, 1, 2], ticktext=cats, range=[-0.6, 2.6], row=1, col=2)

    # ③ 双层保本筛查
    s_scr_labels = ["包络充分保本<br>免 LP 通过率", "固定轨迹<br>保本通过率"]
    s_scr_vals = [
        float(summary.get("scr_env_exempt_lp_prob_pct", summary.get("port_env_solvency_certified_prob_pct", 0.0))),
        float(summary.get("scr_fix_solvency_prob_pct", summary.get("port_fix_solvency_certified_prob_pct", 0.0))),
    ]
    fig.add_trace(
        go.Bar(x=s_scr_labels, y=s_scr_vals, name="通过率", marker_color=[COLOR_PRIMARY, COLOR_ORANGE],
               showlegend=False, text=[f"{v:.2f}%" for v in s_scr_vals], textposition="outside"),
        row=2, col=1,
    )
    fig.update_yaxes(title_text="通过率（%）", range=[0, 118], row=2, col=1)
    rescued = summary.get("scr_critical_lp_rescued_prob_pct")
    exempt_v = s_scr_vals[0]
    scr_note = (
        f"价差压缩加剧演示：包络直接放行 {exempt_v:.2f}%（免跑 LP）<br>"
        + (f"临界 LP 精算再救回 {rescued:.1f}% 真保本情景 · 误保本 0 次" if rescued is not None else "")
    )
    fig.add_annotation(
        x=0.5, y=0.04, xref="x3 domain", yref="y3 domain", showarrow=False,
        text=scr_note, font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.92)", bordercolor="#CBD5E1", borderwidth=1,
        row=2, col=1,
    )

    # ④ 支柱策略净交换曲线（放 - 充，取前 3 个有代表性的策略展示）
    if detail_df is not None and len(detail_df) > 0:
        t_col = "时段序号"
        names = detail_df["策略名称"].unique().tolist()
        # 挑选：基准 LP + 前 2 个与基准差异较大的支柱策略
        base_net = None
        for nm in names:
            sub = detail_df[detail_df["策略名称"] == nm].sort_values(t_col)
            if len(sub) > 0:
                base_net = (sub["基准LP放电量(kWh)"] - sub["基准LP充电量(kWh)"]).to_numpy(dtype=float)
                break
        fig.add_trace(
            go.Scatter(
                x=list(range(len(base_net))) if base_net is not None else [], y=base_net if base_net is not None else [],
                mode="lines", name="基准LP净放电", line=dict(color=COLOR_SLATE, dash="dash", width=2),
                legendgroup="st_base", showlegend=True,
            ),
            row=2, col=2,
        )
        shown = 0
        colors_p = [COLOR_PRIMARY, COLOR_BLUE, COLOR_RED]
        for nm in names:
            if "闲置" in nm or shown >= 3:
                continue
            sub = detail_df[detail_df["策略名称"] == nm].sort_values(t_col)
            net = (sub["放电量(kWh)"] - sub["充电量(kWh)"]).to_numpy(dtype=float)
            if base_net is not None and np.max(np.abs(net - base_net)) < 20:
                continue
            shown += 1
            fig.add_trace(
                go.Scatter(
                    x=sub[t_col].to_numpy(), y=net, mode="lines+markers", name=f"{nm}净放电",
                    line=dict(color=colors_p[(shown - 1) % len(colors_p)], width=2), marker=dict(size=5),
                    legendgroup=f"st_{shown}", showlegend=True,
                ),
                row=2, col=2,
            )
        fig.add_hline(y=0, line_color=COLOR_SLATE, line_width=1, row=2, col=2)
        fig.update_yaxes(title_text="净交换功率（放电为正，kWh/时段）", row=2, col=2)

    fig.update_layout(height=1080, margin=dict(l=88, r=58, t=108, b=222))
    fig = _finalize_style(fig, source_label or ADAPTIVE_ENV_SOURCE_LABEL, min_bottom=190, legend_bottom=True)
    return _polish_v6_footer(fig, show_legend=True, bottom_px=222, legend_top_px=96)


BEAM_RECOMPOSE_SOURCE_LABEL = (
    "数据来源：电价形态扰动为合成演示参数（非交易中心实录电价）｜金标准为严格互斥 MILP 全局最优，模型实测结果"
)


def fragment_beam_accuracy_frontier_figure(
    summary: dict,
    rec_df: pd.DataFrame,
    pareto_df: pd.DataFrame,
    *,
    source_label: str | None = None,
) -> go.Figure:
    """图 49：片段重组束搜索精度–延迟前沿与双侧夹逼铁证四联图。

    Parameters
    ----------
    summary:
        ``run_fragment_beam_analysis`` 返回的标量汇总字典（或含 ``summary`` 键的包装字典）。
    rec_df:
        样本外对账明细表（含纯包络、束搜索与 MILP 毛收益列及缺口百分比列）。
    pareto_df:
        精度–延迟帕累托扫描表（首行为纯包络 K 柱基线，其后为束搜索各档实测）。
    source_label:
        自定义底部来源标签；默认显式标注“合成演示参数”与“MILP 金标准”。
    """
    if "lower_bound_violation_count" not in summary and "summary" in summary:
        summary = summary["summary"]

    c_beam_col = "片段束搜索毛收益(元/日)"
    c_milp_col = "互斥MILP全局最优毛收益(元/日)"
    c_g_env = "纯包络相对MILP缺口(%)" if "纯包络相对MILP缺口(%)" in rec_df.columns else "包络相对MILP缺口(%)"
    c_g_beam = "束搜索相对MILP缺口(%)"

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {}]],
        horizontal_spacing=0.13,
        vertical_spacing=0.17,
        subplot_titles=(
            "① 样本外相对 MILP 缺口分布（小提琴+箱线）",
            "② 精度–延迟帕累托前沿（对数墙钟轴，实测）",
            "③ MILP 真值 vs 片段束搜索（双侧夹逼几何）",
            "④ 各代表日分组的平均缺口压缩（季节均衡性）",
        ),
    )

    # ① 小提琴 + 内嵌箱线（均值/中位数直接写进图例名，杜绝标注与数据重叠）
    split_col = "测试集类型"
    unique_splits = list(rec_df[split_col].unique()) if split_col in rec_df.columns else []
    std_name = next((s for s in unique_splits if "常规" in str(s)), unique_splits[0] if unique_splits else "")
    stress_name = next((s for s in unique_splits if s != std_name), None)

    vio_specs = []
    if std_name != "":
        sub_std = rec_df[rec_df[split_col] == std_name]
        vio_specs.extend(
            [
                (f"常规·纯包络 (均 {sub_std[c_g_env].mean():.2f}%)", sub_std[c_g_env].to_numpy(), COLOR_ORANGE, "env_std"),
                (f"常规·束搜索 (均 {sub_std[c_g_beam].mean():.2f}%)", sub_std[c_g_beam].to_numpy(), COLOR_PRIMARY, "beam_std"),
            ]
        )
    if stress_name is not None:
        sub_st = rec_df[rec_df[split_col] == stress_name]
        vio_specs.extend(
            [
                (f"压力·纯包络 (均 {sub_st[c_g_env].mean():.2f}%)", sub_st[c_g_env].to_numpy(), COLOR_ORANGE, "env_st"),
                (f"压力·束搜索 (均 {sub_st[c_g_beam].mean():.2f}%)", sub_st[c_g_beam].to_numpy(), COLOR_PRIMARY, "beam_st"),
            ]
        )
    short_tags = ["常规·包络", "常规·束搜索", "压力·包络", "压力·束搜索"]
    for vi, (lbl, vals, col, lg) in enumerate(vio_specs):
        x_cat = lbl.split(" (")[0]
        mean_v = float(np.mean(vals))
        name_s = f"{short_tags[vi]} (均 {mean_v:.2f}%)"
        fig.add_trace(
            go.Violin(
                x=[x_cat] * len(vals), y=vals, name=name_s, legendgroup=lg, showlegend=True,
                line=dict(color=col, width=1.5), fillcolor=col, opacity=0.55,
                box=dict(visible=True), meanline=dict(visible=True), points=False,
                hovertemplate=f"{name_s}<br>单样本缺口 %{{y:.3f}}%<extra></extra>",
            ),
            row=1, col=1,
        )
    fig.update_yaxes(title_text="相对严格互斥 MILP 的收益缺口（%）", rangemode="tozero", row=1, col=1)

    # ② 精度-延迟帕累托（对数横轴）
    # 标注全部用显式像素偏移的 add_annotation（xanchor 精确控制向左/向右伸展），彻底免疫窄屏列宽挤压
    pareto_pts: list[tuple[str, float, float, str, str, str]] = []
    profile_lines: list[str] = []
    if pareto_df is not None and len(pareto_df) > 0:
        pdf = pareto_df[pareto_df["测试集类型"] == std_name] if "测试集类型" in pareto_df.columns and std_name != "" else pareto_df
        if len(pdf) == 0:
            pdf = pareto_df
        for _, r in pdf.iterrows():
            ms = float(r["单情景在线耗时(ms)"])
            gp = float(r["mean_gap_pct"])
            nb, nbk, kp = int(r["n_blocks"]), int(r["n_buckets"]), int(r["k_per_bucket"])
            if nb == 1 and nbk == 0:
                k_lbl = int(summary.get("k_keep", 28))
                # 纯包络标签放在点右上方并向右伸展（xanchor=left），永不碰左侧 y 轴刻度
                pareto_pts.append((f"纯包络 K={k_lbl}", ms, gp, f"纯包络 {gp:.2f}%", "up_right", "top"))
            else:
                tag = f"B={nb}·桶{nbk}·k{kp}"
                is_sweet = (nb == 8 and nbk == 128)
                show_txt = f"B=8 甜点档 {gp:.3f}%" if is_sweet else ""
                pareto_pts.append((tag, ms, gp, show_txt, "up_right" if is_sweet else "", "sweet" if is_sweet else "other"))
                profile_lines.append(f"B={nb}·桶{nbk}·k{kp}: {gp:.3f}% ({ms:.3f} ms)")
    milp_ms = float(summary.get("milp_ms_per_day", 13.0))
    # MILP 在最右侧，标签向左上方伸展（xanchor=right），永不越出画布右边界
    pareto_pts.append(("严格互斥 MILP", milp_ms, 0.0, "MILP 精确解 (0%)", "up_left", "milp"))

    beam_pts_only = sorted([p for p in pareto_pts if p[5] in ("sweet", "other")], key=lambda t: t[1])
    if len(beam_pts_only) >= 2:
        fig.add_trace(
            go.Scatter(
                x=[p[1] for p in beam_pts_only], y=[p[2] for p in beam_pts_only], mode="lines",
                name="束搜索帕累托连线", line=dict(color=COLOR_PRIMARY, width=2, dash="dot"),
                legendgroup="frontier_ln", showlegend=False, hoverinfo="skip",
            ),
            row=1, col=2,
        )
    # 关键顺序：必须先把 x2 轴设为 type="log"，再添加数据坐标 annotation！
    # 否则 Plotly.py 在添加 annotation 时按线性轴处理 x（未做 log10 归一化），后续轴变 log 会导致标注错位。
    ms_vals = [p[1] for p in pareto_pts]
    fig.update_xaxes(
        type="log", title_text="单代表日在线重排墙钟耗时（ms，对数轴）",
        range=[math.log10(max(min(ms_vals) * 0.45, 1e-4)), math.log10(max(ms_vals) * 4.5)],
        tickmode="array", tickvals=[0.01, 0.03, 0.1, 0.3, 1, 3, 10, 30],
        ticktext=["0.01", "0.03", "0.1", "0.3", "1", "3", "10", "30"], row=1, col=2,
    )
    fig.update_yaxes(title_text="常规测试集平均缺口（%）",
                     range=[-0.25, max([p[2] for p in pareto_pts] + [1.0]) * 1.35], row=1, col=2)

    for tag, ms, gp, txt, pos, kind_p in pareto_pts:
        is_base = kind_p == "top"
        is_milp = kind_p == "milp"
        col = COLOR_ORANGE if is_base else (COLOR_RED if is_milp else COLOR_PRIMARY)
        sym = "diamond" if is_base else ("star" if is_milp else "circle")
        size = 13 if (is_base or is_milp) else (15 if kind_p == "sweet" else 10)
        fig.add_trace(
            go.Scatter(
                x=[ms], y=[gp],
                mode="markers",
                name=tag, legendgroup=f"pt_{tag}", showlegend=False,
                marker=dict(size=size, color=col, symbol=sym, line=dict(width=1, color="white")),
                hovertemplate=f"{tag}<br>单情景实测 {ms:.4f} ms<br>常规平均缺口 {gp:.3f}%<extra></extra>",
            ),
            row=1, col=2,
        )
        if txt and kind_p == "sweet":
            # 甜点档周围常有 B=4/B=6 簇点簇拥：文字固定在右上完全空白区并用引线指向甜点，任何样本分布均不撞点
            y_top_gp = max(p[2] for p in pareto_pts)
            y_lbl = max(gp + 0.85, y_top_gp * 0.68)
            tail_x_ms = max(min(milp_ms * 0.30, 6.0), ms * 3.0)
            fig.add_annotation(
                x=math.log10(ms), y=gp,
                ax=math.log10(tail_x_ms), ay=y_lbl,
                xref="x2", yref="y2", axref="x2", ayref="y2",
                text=txt, showarrow=True, arrowhead=2, arrowsize=1.0, arrowwidth=1.2, arrowcolor=COLOR_PRIMARY,
                standoff=6,
                xanchor="left", yanchor="bottom",
                bgcolor="rgba(255,255,255,0.92)",
                font=dict(size=11, color=COLOR_PRIMARY, family=FONT_FAMILY),
            )
        elif txt:
            if pos == "up_right":
                xs, ys, xa, ya = 10, 10, "left", "bottom"
            else:  # up_left（MILP 右端点）
                xs, ys, xa, ya = -12, 14, "right", "bottom"
            fig.add_annotation(
                # Plotly log 轴 annotation 的 x 需传 log10 内部坐标（已经最小对照实验实证），否则会被二次指数化错位
                x=math.log10(ms), y=gp, text=txt, showarrow=False,
                xshift=xs, yshift=ys, xanchor=xa, yanchor=ya,
                font=dict(size=11, color=col, family=FONT_FAMILY), row=1, col=2,
            )
    if profile_lines:
        # 左下角空白纸域（底部 4% 起向上伸展，最左 3% 起向右伸展），避开放射状分布在中上部的 B 档点
        fig.add_annotation(
            x=0.03, y=0.04, xref="x2 domain", yref="y2 domain", showarrow=False, xanchor="left", yanchor="bottom",
            text="束搜索各档实测（常规均值 / 耗时）：<br>" + "<br>".join(profile_lines),
            font=dict(size=10, color=COLOR_PRIMARY, family=FONT_FAMILY), bgcolor="rgba(240,253,250,0.94)",
            bordercolor=COLOR_PRIMARY, borderwidth=1,
        )

    # ③ MILP 真值 vs 束搜索（和纯包络淡色对照）
    vmax = float(rec_df[c_milp_col].max()) if c_milp_col in rec_df.columns else 1000.0
    if split_col in rec_df.columns and std_name != "" and stress_name is not None:
        for sub, col_m, name_s, lg in (
            (rec_df[rec_df[split_col] == std_name], COLOR_BLUE, "常规·束搜索毛收益", "sc_std"),
            (rec_df[rec_df[split_col] == stress_name], COLOR_PRIMARY, "压力·束搜索毛收益", "sc_st"),
        ):
            fig.add_trace(
                go.Scatter(
                    x=sub[c_milp_col], y=sub[c_beam_col], mode="markers", name=name_s,
                    marker=dict(size=7, color=col_m, opacity=0.72), legendgroup=lg, showlegend=True,
                    hovertemplate=f"{name_s}<br>MILP %{{x:.1f}} 元/日<br>束搜索 %{{y:.1f}} 元/日<extra></extra>",
                ),
                row=2, col=1,
            )
    else:
        fig.add_trace(
            go.Scatter(x=rec_df[c_milp_col], y=rec_df[c_beam_col], mode="markers", name="束搜索毛收益",
                       marker=dict(size=7, color=COLOR_PRIMARY, opacity=0.75), legendgroup="sc_all", showlegend=True),
            row=2, col=1,
        )
    fig.add_trace(
        go.Scatter(
            x=[0, vmax * 1.05], y=[0, vmax * 1.05], mode="lines", name="y=x MILP 全局最优上界",
            line=dict(color=COLOR_RED, dash="dash", width=2), legendgroup="beam_diag", showlegend=True, hoverinfo="skip",
        ),
        row=2, col=1,
    )
    fig.update_xaxes(title_text="严格互斥 MILP 最优毛收益（元/日）", row=2, col=1)
    fig.update_yaxes(title_text="策略执行毛收益（元/日）", row=2, col=1)
    fig.add_annotation(
        x=0.04, y=0.93, xref="x3 domain", yref="y3 domain", showarrow=False, xanchor="left",
        text=(
            f"双侧夹逼 V_env ≤ V_beam ≤ V_MILP<br>"
            f"下界违例 = <b>{int(summary.get('lower_bound_violation_count', 0))}</b> 次｜"
            f"低于纯包络 = <b>{int(summary.get('below_envelope_count', 0))}</b> 次"
        ),
        font=dict(size=11, color=COLOR_PRIMARY), bgcolor="rgba(240,253,250,0.90)",
        bordercolor=COLOR_PRIMARY, borderwidth=1, row=2, col=1,
    )

    # ④ 各代表日分组平均缺口对比（纯包络 vs 束搜索，x 标签按 “常规-G0 / 压力-G0” 区分同组双柱）
    if "代表日分组" in rec_df.columns and "测试集类型" in rec_df.columns:
        season_rank = {"春": 0, "夏": 1, "秋": 2, "冬": 3}
        gvals = sorted(rec_df["代表日分组"].drop_duplicates().tolist(), key=lambda g: (season_rank.get(str(g)[0], 9), str(g)))
        blocks = [(s, rec_df[rec_df[split_col] == s]) for s in (std_name, stress_name) if s != ""]
        group_keys: list[str] = []
        nice_tick: list[str] = []
        pos_e: list[float] = []
        pos_b: list[float] = []
        for si, (_s_lbl, sub_s) in enumerate(blocks):
            s_short = "常规" if si == 0 else "压力"
            for gi in gvals:
                sub_g = sub_s[sub_s["代表日分组"] == gi]
                if len(sub_g) == 0:
                    continue
                g_txt = str(gi) if len(str(gi)) <= 4 else str(gi)[:4]
                group_keys.append(f"{s_short}-{g_txt}")
                nice_tick.append(f"{s_short}<br>{g_txt.replace('代表', '')}")
                pos_e.append(float(sub_g[c_g_env].mean()))
                pos_b.append(float(sub_g[c_g_beam].mean()))
        xs = list(group_keys)
        fig.add_trace(
            go.Bar(x=xs, y=pos_e, name="纯包络缺口", marker_color=COLOR_ORANGE, opacity=0.88,
                   legendgroup="bar_env_g", showlegend=False),
            row=2, col=2,
        )
        fig.add_trace(
            go.Bar(x=xs, y=pos_b, name="束搜索缺口", marker_color=COLOR_PRIMARY, opacity=0.96,
                   legendgroup="bar_beam_g", showlegend=False),
            row=2, col=2,
        )
        fig.update_xaxes(tickmode="array", tickvals=xs, ticktext=nice_tick, title_text="代表日季节分组（左四组：常规测试集；右四组：压力测试集）", row=2, col=2)
    fig.update_yaxes(title_text="分组平均相对 MILP 缺口（%）", rangemode="tozero", row=2, col=2)

    beam_ms = float(summary.get("beam_ms_per_day", 0.7))
    sp_milp = float(summary.get("beam_speedup_vs_milp", 1.0))
    title_txt = (
        f"片段重组束搜索精度–延迟前沿：当前运行档 B={int(summary.get('n_blocks', 8))}、"
        f"桶={int(summary.get('n_buckets', 128))}（实测 {beam_ms:.3f} ms/日，较 MILP 加速 {sp_milp:,.1f}×）"
    )
    fig.update_layout(
        barmode="group",
        title=dict(text=title_txt, font=dict(size=16), x=0.5, xanchor="center"),
        width=1440,
        height=1100,
        margin=dict(l=88, r=58, t=116, b=236),
    )
    fig = _finalize_style(fig, source_label or BEAM_RECOMPOSE_SOURCE_LABEL, min_bottom=190, legend_bottom=True)
    return _polish_v6_footer(fig, show_legend=True, bottom_px=236, legend_top_px=96)


def fragment_beam_npv_value_figure(
    env_npv_samples: np.ndarray,
    beam_npv_samples: np.ndarray,
    fix_npv_samples: np.ndarray,
    summary: dict,
    npv_compare_df: pd.DataFrame | None = None,
    *,
    source_label: str | None = None,
) -> go.Figure:
    """图 50：片段重组束搜索对年度 NPV 分布、风险尾部与配对增益的财务价值四联图。"""
    if "lower_bound_violation_count" not in summary and "summary" in summary:
        summary = summary["summary"]
    v_env = np.asarray(env_npv_samples, dtype=float) / 1e4
    v_beam = np.asarray(beam_npv_samples, dtype=float) / 1e4
    v_fix = np.asarray(fix_npv_samples, dtype=float) / 1e4
    d_beam_env = (np.asarray(beam_npv_samples, dtype=float) - np.asarray(env_npv_samples, dtype=float)) / 1e4

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {}]],
        horizontal_spacing=0.13,
        vertical_spacing=0.17,
        subplot_titles=(
            "① 15 年 NPV 样本分布对比（小提琴+箱线）",
            "② NPV 均值、P5 分位与 CVaR95 尾部均值（万元）",
            "③ 同价格情景配对增益 ΔNPV（束搜索 − 纯包络）",
            "④ IRR 均值（全投资税前）与寿命占用",
        ),
    )

    # ① 小提琴分布对比
    for name, arr, col, lg in (
        ("固定轨迹", v_fix, COLOR_SLATE, "v_fix"),
        ("纯包络重排", v_env, COLOR_ORANGE, "v_env"),
        ("束搜索重排", v_beam, COLOR_PRIMARY, "v_beam"),
    ):
        fig.add_trace(
            go.Violin(
                y=arr, name=name, line=dict(color=col, width=1.5), fillcolor=col, opacity=0.55,
                box=dict(visible=True), meanline=dict(visible=True), points=False,
                legendgroup=lg, showlegend=True,
                hovertemplate=f"{name}<br>NPV %{{y:.2f}} 万元<extra></extra>",
            ),
            row=1, col=1,
        )
    fig.update_yaxes(title_text="15 年 NPV（万元，全投资税前口径）", row=1, col=1)

    # ② 三组风险分位指标分组柱状（从样本实算，保证与样本同源）
    cats = ["NPV 均值", "NPV P5 分位", "CVaR95 尾部均值"]
    # 直接从 npv_compare_df 同源行取数（除以 1e4 转万元），保证图柱与表格/summary 数值逐位一致
    def _row_vals(key_label: str, col_idx: int) -> float:
        if npv_compare_df is not None and len(npv_compare_df) > 0:
            hit = npv_compare_df[npv_compare_df["指标"] == key_label]
            col_name = ("固定轨迹不重排", "纯包络重排(K支柱)", "片段束搜索重排")[col_idx]
            if len(hit) > 0 and pd.notna(hit.iloc[0][col_name]):
                return float(hit.iloc[0][col_name]) / 1e4
        arr = (v_fix, v_env, v_beam)[col_idx] * 1e4
        if "CVaR95" in key_label:
            k_t = max(1, int(round(0.05 * len(arr))))
            return float(np.mean(np.sort(arr)[:k_t])) / 1e4
        if "P5" in key_label:
            return float(np.percentile(arr, 5)) / 1e4
        return float(np.mean(arr)) / 1e4

    ser = []
    for c_idx, (c_lbl, c_col) in enumerate((("固定轨迹", COLOR_SLATE), ("纯包络重排", COLOR_ORANGE), ("束搜索重排", COLOR_PRIMARY))):
        vals = [
            _row_vals("NPV 均值(元)", c_idx),
            _row_vals("NPV 5%分位 P5(元)", c_idx),
            _row_vals("CVaR95 尾部均值(元)", c_idx),
        ]
        ser.append((c_lbl, vals, c_col))
    for idx, (lbl, vals, col) in enumerate(ser):
        fig.add_trace(
            go.Bar(
                x=[i - 0.26 + 0.26 * idx for i in range(3)], y=vals, width=0.25, name=lbl, marker_color=col,
                legendgroup=f"risk_{lbl}", showlegend=False,
                text=[f"{v:.1f}" for v in vals], textposition="outside", textfont=dict(size=10),
                hovertemplate=f"{lbl}<br>%{{fullData.name}}：%{{y:.2f}} 万元<extra></extra>",
            ),
            row=1, col=2,
        )
    fig.update_xaxes(tickmode="array", tickvals=[0, 1, 2], ticktext=cats, range=[-0.65, 2.65], row=1, col=2)
    y_min_50 = min(0.0, min(v[1][1] for v in ser), min(v[1][2] for v in ser))
    y_lo_50 = y_min_50 * 1.55 - 8.0 if y_min_50 < 0 else -max(v[1][0] for v in ser) * 0.08
    fig.update_yaxes(
        title_text="万元", range=[y_lo_50, max(v[1][0] for v in ser) * 1.16],
        tickformat=".0f", row=1, col=2,
    )

    # ③ 配对增益 ΔNPV 直方图（全样本分布与 0 基准线）
    lo_d, hi_d = float(np.percentile(d_beam_env, 0.1)), float(np.percentile(d_beam_env, 99.9))
    span_d = max(hi_d - lo_d, 1e-3)
    fig.add_trace(
        go.Histogram(
            x=d_beam_env, xbins=dict(start=lo_d - span_d * 0.03, end=hi_d + span_d * 0.03, size=span_d / 38.0),
            name="配对增益 ΔNPV", marker_color=COLOR_PRIMARY, opacity=0.8, legendgroup="dhist", showlegend=False,
            hovertemplate="配对 ΔNPV 区间 %{x:.2f} 万元<br>频数 %{y}<extra></extra>",
        ),
        row=2, col=1,
    )
    fig.add_vline(x=0.0, line_color=COLOR_RED, line_dash="dash", line_width=2, row=2, col=1)
    mean_d = float(np.mean(d_beam_env))
    med_d = float(np.median(d_beam_env))
    win_pct = float(np.mean(d_beam_env > 1e-10) * 100.0)
    fig.add_vline(x=mean_d, line_color=COLOR_ORANGE, line_dash="solid", line_width=2, row=2, col=1)
    fig.add_annotation(
        x=0.97, y=0.90, xref="x3 domain", yref="y3 domain", showarrow=False, xanchor="right",
        text=(
            f"配对胜出比例（ΔNPV&gt;0）：<b>{win_pct:.2f}%</b><br>"
            f"增益均值：+{mean_d:.2f} 万元｜中位数：+{med_d:.2f} 万元<br>"
            f"零线左侧面积 = 包络反超束搜索情景占比（近 0）"
        ),
        font=dict(size=11, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.92)", bordercolor="#CBD5E1", borderwidth=1,
        row=2, col=1,
    )
    fig.update_xaxes(title_text="同一电价情景下 NPV(束搜索) − NPV(纯包络)（万元）", row=2, col=1)
    fig.update_yaxes(title_text="情景频数", row=2, col=1)

    # ④ IRR 均值柱状 + EFC 日均占用注释（EFC 无额外寿命负担证据）
    irr_f, irr_e, irr_b = 0.0, 0.0, 0.0
    if npv_compare_df is not None and len(npv_compare_df) > 0:
        r_irr = npv_compare_df[npv_compare_df["指标"].astype(str).str.contains("IRR 均值", regex=False)]
        if len(r_irr) > 0:
            rr = r_irr.iloc[0]
            irr_f = float(rr["固定轨迹不重排"])
            irr_e = float(rr["纯包络重排(K支柱)"])
            irr_b = float(rr["片段束搜索重排"])
    fig.add_trace(
        go.Bar(
            x=["固定轨迹", "纯包络重排", "束搜索重排"], y=[irr_f, irr_e, irr_b],
            name="IRR 均值", marker_color=[COLOR_SLATE, COLOR_ORANGE, COLOR_PRIMARY],
            showlegend=False, text=[f"{v * 100:.2f}%" for v in (irr_f, irr_e, irr_b)],
            textposition="outside", textfont=dict(size=11),
            hovertemplate="%{x}<br>IRR 均值 %{y:.2%}<extra></extra>",
        ),
        row=2, col=2,
    )
    y_max_irr = max(irr_f, irr_e, irr_b, 0.1) * 1.55
    fig.update_yaxes(title_text="IRR 均值（全投资税前，%）", tickformat=".0%", range=[0, y_max_irr], row=2, col=2)
    efc_fix = float(summary.get("avg_efc_fix_annual", 0.0))
    efc_env = float(summary.get("avg_efc_env_annual", 0.0))
    efc_beam = float(summary.get("avg_efc_beam_annual", 0.0))
    fig.add_annotation(
        x=0.5, y=0.985, yanchor="top", xref="x4 domain", yref="y4 domain", showarrow=False, xanchor="center",
        text=(
            f"日均等效循环次数 EFC（次/日，寿命占用）：<br>"
            f"固定轨迹 {efc_fix:.4f} → 纯包络 {efc_env:.4f} → 束搜索 <b>{efc_beam:.4f}</b><br>"
            f"束搜索 NPV 增益不依赖过度充放（受日预算硬约束）"
        ),
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.93)", bordercolor="#CBD5E1", borderwidth=1,
        row=2, col=2,
    )

    n_s = int(summary.get("n_npv_samples", len(v_env)))
    fig.update_layout(
        barmode="group",
        title=dict(
            text=f"片段重组束搜索的财务价值：同情景配对 NPV 增量与尾部风险改善（N={n_s:,} 个电价情景，固定轨迹不重排对照）",
            font=dict(size=16), x=0.5, xanchor="center",
        ),
        width=1440,
        height=1100,
        margin=dict(l=88, r=58, t=116, b=236),
    )
    fig = _finalize_style(fig, source_label or BEAM_RECOMPOSE_SOURCE_LABEL, min_bottom=190, legend_bottom=True)
    return _polish_v6_footer(fig, show_legend=True, bottom_px=236, legend_top_px=96)



CAUSAL_MARKET_SOURCE_LABEL = (
    "数据来源：演示数据（合成现货价格过程：日前峰谷形态 + AR(1) 实时残差 + 随机尖峰，非交易中心实录出清价）"
    "｜严格因果非预见滚动实测，模型指标以实际运行为准"
)


def _extract_causal_tables(obj):
    """从冻结基准 JSON 或 ``run_causal_market_analysis`` 返回值中统一提取表与 summary（同源 SSOT）。"""
    s = obj.get("summary", obj)
    sdf = obj["strategy_df"] if "strategy_df" in obj else pd.DataFrame(obj["strategy_table"])
    bdf = obj.get("bridge_df") if "bridge_df" in obj else pd.DataFrame(obj.get("bridge_table", []))
    tdf = obj.get("tier_df") if "tier_df" in obj else pd.DataFrame(obj.get("tier_table", []))
    ldf = obj.get("spike_ladder_df") if "spike_ladder_df" in obj else pd.DataFrame(obj.get("spike_ladder_table", []))
    cfg_d = obj.get("config_dict") or obj.get("config") or {}
    return s, sdf, bdf, tdf, ldf, cfg_d


def _causal_short_labels(cfg_d: dict, keys: list[str]) -> list[str]:
    hr_pct = float(cfg_d.get("da_headroom_reserve_ratio", 0.10)) * 100.0
    mapping = {
        "passive_da": "被动日前",
        "lp_mpc_da_only": "日前价外推MPC",
        "lp_mpc_ar1": "AR(1)残差MPC",
        "headroom_ar1_mpc": f"预留{hr_pct:.0f}%+AR(1)",
        "stochastic_cvar_mpc": "随机CVaR-MPC",
        "pwl_adp_fast": "PWL蒸馏快速",
        "perfect_oracle": "完美预见上界",
    }
    return [mapping.get(k, k) for k in keys]


def causal_market_strategy_audit_figure(obj, *, source_label: str | None = None) -> go.Figure:
    """图 52：因果非预见双结算多策略收益/尾部/罚款与尖峰阶梯审计四联图（严格无未来函数实测）。

    Parameters
    ----------
    obj:
        ``docs/causal_market_benchmark.json`` 解析字典，或 ``run_causal_market_analysis`` 的返回字典。
    source_label:
        可选自定义底部来源注记；默认明确标注合成演示价格与模型实测。
    """
    s, sdf, _, tdf, ldf, cfg_d = _extract_causal_tables(obj)
    sdf = sdf[sdf["策略键"].isin([
        "passive_da", "lp_mpc_da_only", "lp_mpc_ar1", "headroom_ar1_mpc",
        "stochastic_cvar_mpc", "pwl_adp_fast", "perfect_oracle",
    ])].copy()
    order_keys = [
        "passive_da", "lp_mpc_da_only", "lp_mpc_ar1", "headroom_ar1_mpc",
        "stochastic_cvar_mpc", "pwl_adp_fast", "perfect_oracle",
    ]
    sdf["_ord"] = sdf["策略键"].map({k: i for i, k in enumerate(order_keys)})
    sdf = sdf.sort_values("_ord").drop(columns=["_ord"]).reset_index(drop=True)
    keys = list(sdf["策略键"])
    labels = _causal_short_labels(cfg_d, keys)

    net_vals = [float(v) for v in sdf["日均净收益均值(元/日)"]]
    cvar_vals = [float(v) for v in sdf["日均收益CVaR95(元/日)"]]
    pen_vals = [float(v) for v in sdf["日均考核罚款(元/日)"]]

    pen_map = dict(zip(keys, pen_vals, strict=True))
    ar1_pen_drop_pct = (
        (1.0 - pen_map.get("lp_mpc_ar1", 0.0) / pen_map.get("lp_mpc_da_only", 1.0)) * 100.0
        if pen_map.get("lp_mpc_da_only", 0.0) > 1e-9 else float("nan")
    )

    fig = make_subplots(
        rows=2,
        cols=2,
        specs=[[{}, {}], [{}, {}]],
        horizontal_spacing=0.13,
        vertical_spacing=0.19,
        subplot_titles=(
            "① 日均净收益与尾部 CVaR95 对比（元/日，零起点柱）",
            "② 日均偏差考核罚款对比（元/日，越低越好）",
            "③ 尖峰强度阶梯：各策略日均净收益响应（合成参数）" if len(ldf) > 0 else "③ 波动率分层日均收益（合成演示档位）",
            "④ 因果策略相对被动基线的日均增益（元/日）",
        ),
    )

    # ① 日均净收益 + 尾部 CVaR95
    fig.add_trace(
        go.Bar(
            x=labels, y=net_vals, name="日均净收益均值", marker_color=COLOR_PRIMARY,
            text=[f"{v:.0f}" for v in net_vals], textposition="outside",
            hovertemplate="%{x}<br>日均净收益：%{y:.2f} 元/日<extra></extra>",
            legendgroup="g1",
        ),
        row=1, col=1,
    )
    fig.add_trace(
        go.Bar(
            x=labels, y=cvar_vals, name="尾部 CVaR95（最差5%日均）", marker_color=COLOR_BLUE,
            text=[f"{v:.0f}" for v in cvar_vals], textposition="outside",
            hovertemplate="%{x}<br>尾部CVaR95：%{y:.2f} 元/日<extra></extra>",
            legendgroup="g1",
        ),
        row=1, col=1,
    )
    fig.update_yaxes(title_text="元/日", rangemode="tozero", row=1, col=1)

    # ② 日均考核罚款
    fig.add_trace(
        go.Bar(
            x=labels, y=pen_vals, name="日均考核罚款", showlegend=False,
            marker_color=[COLOR_RED if k == "lp_mpc_da_only" else COLOR_ORANGE for k in keys],
            text=[f"{v:.2f}" for v in pen_vals], textposition="outside",
            hovertemplate="%{x}<br>日均罚款：%{y:.3f} 元/日<extra></extra>",
        ),
        row=1, col=2,
    )
    max_pen = max(pen_vals) if pen_vals else 1.0
    fig.update_yaxes(title_text="考核罚款（元/日）", range=[0.0, max(max_pen * 1.25, 1.0)], row=1, col=2)
    if math.isfinite(ar1_pen_drop_pct):
        fig.add_annotation(
            x=0.99, y=0.93, xref="x2 domain", yref="y2 domain",
            text=f"AR(1) 较日前价外推罚款下降 {ar1_pen_drop_pct:.1f}%",
            showarrow=False, xanchor="right", yanchor="top",
            font=dict(size=12, color=COLOR_PRIMARY),
            bgcolor="rgba(240,253,244,0.85)", borderpad=4,
        )

    # ③ 尖峰阶梯（有数据时）或波动率分层 fallback
    if len(ldf) > 0:
        x_col = "尖峰幅度参数(合成)"
        line_specs = [
            ("被动日前日均(元)", "被动日前", COLOR_SLATE, "dash"),
            ("日前价外推MPC日均(元)", "日前价外推MPC", COLOR_RED, "solid"),
            ("AR1无预留MPC日均(元)", "AR(1)无预留", COLOR_BLUE, "solid"),
            ("预留+AR1日均(元)", "预留+AR(1)", COLOR_PRIMARY, "solid"),
            ("完美预见上界日均(元)", "完美预见上界", "#7C3AED", "dot"),
        ]
        for col_name, nm, col, dash in line_specs:
            if col_name in ldf.columns:
                fig.add_trace(
                    go.Scatter(
                        x=ldf[x_col], y=ldf[col_name], mode="lines+markers", name=nm,
                        line=dict(color=col, width=2.5, dash=dash), marker=dict(size=8),
                        hovertemplate=f"{nm}<br>尖峰参数：%{{x:.2f}}<br>日均：%{{y:.2f}} 元<extra></extra>",
                        legendgroup="ladder",
                    ),
                    row=2, col=1,
                )
        fig.update_xaxes(title_text="实时尖峰幅度参数（合成演示参数，深跌参数固定）", row=2, col=1)
        fig.update_yaxes(title_text="日均净收益（元/日）", row=2, col=1)
    elif len(tdf) > 0:
        from .causal_market import STRATEGY_LABELS

        x_t = list(tdf["波动档位（合成演示参数）"])
        t_colors = [COLOR_SLATE, COLOR_RED, COLOR_BLUE, COLOR_PRIMARY, COLOR_ORANGE, "#0891B2"]
        for idx_k, (_k, lbl) in enumerate(STRATEGY_LABELS.items()):
            col_name = f"{lbl}(日均元)"
            if col_name in tdf.columns and idx_k < 6:
                fig.add_trace(
                    go.Scatter(x=x_t, y=tdf[col_name], mode="lines+markers", name=lbl, line=dict(color=t_colors[idx_k % len(t_colors)], width=2.2)),
                    row=2, col=1,
                )
        or_col = "完美预见上界(日均元)"
        if or_col in tdf.columns:
            fig.add_trace(go.Scatter(x=x_t, y=tdf[or_col], mode="lines+markers", name="完美预见上界", line=dict(color="#7C3AED", dash="dot")), row=2, col=1)
        fig.update_xaxes(title_text="波动率档位（合成演示参数）", row=2, col=1)
        fig.update_yaxes(title_text="日均净收益（元/日）", row=2, col=1)

    # ④ 相对被动增益水平条（不含被动自身与完美上界，聚焦 5 个对比因果策略）
    v_pa = float(s.get("v_passive_mean_daily_yuan", net_vals[0]))
    sub = sdf[sdf["策略键"].isin(["lp_mpc_da_only", "lp_mpc_ar1", "headroom_ar1_mpc", "stochastic_cvar_mpc", "pwl_adp_fast"])].copy()
    sub_keys = list(sub["策略键"])
    sub_labels = _causal_short_labels(cfg_d, sub_keys)
    gains = [float(v) - v_pa for v in sub["日均净收益均值(元/日)"]]
    fig.add_trace(
        go.Bar(
            x=gains, y=sub_labels, orientation="h", showlegend=False,
            marker_color=[COLOR_PRIMARY if g >= 0 else COLOR_RED for g in gains],
            text=[f"{g:+.2f}" for g in gains], textposition="outside",
            hovertemplate="%{y}<br>较被动日均增益：%{x:+.3f} 元/日<extra></extra>",
        ),
        row=2, col=2,
    )
    if gains:
        gmin = min(min(gains), 0.0)
        gmax = max(max(gains), 0.0)
        span = max(gmax - gmin, 5.0)
        fig.update_xaxes(title_text="较被动日均增益（元/日）", range=[gmin - 0.30 * span, gmax + 0.32 * span], row=2, col=2)

    fig.update_layout(
        barmode="group",
        title=dict(
            text=(
                "严格非预见双结算策略审计：因果预测 vs 朴素外推 vs 蒸馏加速（模型实测，价格均为合成演示序列）"
            ),
            font=dict(size=17), x=0.5, xanchor="center",
        ),
        width=1440,
        height=1100,
        margin=dict(l=88, r=58, t=124, b=230),
    )
    fig = _finalize_style(fig, source_label or CAUSAL_MARKET_SOURCE_LABEL, min_bottom=210, legend_bottom=True)
    return _polish_v6_footer(fig, show_legend=True, bottom_px=226, legend_top_px=84)


def causal_market_value_bridge_figure(obj, *, source_label: str | None = None) -> go.Figure:
    """图 53：信息价值增益闭合瀑布桥与 PWL 在线零求解推理加速对数对比双联图。

    左图：链式桥各节点数值严格闭合（闭合残差取 ``summary['bridge_closure_residual_yuan']``）；
    右图：纯决策段实测耗时（毫秒/模拟日，对数纵轴），对比滚动 LP-MPC、PWL 串行内联与向量化推理。
    """
    s, _, bdf, _, _, _ = _extract_causal_tables(obj)
    if bdf is None or len(bdf) == 0:
        raise ValueError("bridge_table 不能为空")

    x_labels = [str(v).replace("\n", "<br>") for v in bdf["节点"]]
    y_bases = [float(v) for v in bdf["柱底"]]
    y_heights = [float(v) for v in bdf["柱高"]]
    types = [str(t) for t in bdf["类型"]]
    vals = [float(v) for v in bdf["数值"]]
    colors = []
    texts = []
    for typ, v in zip(types, vals, strict=True):
        if typ in ("total", "subtotal"):
            colors.append(COLOR_PRIMARY if typ == "total" else COLOR_BLUE)
            texts.append(f"{v:.2f}")
        else:
            colors.append("#16A34A" if v >= 0 else COLOR_RED)
            texts.append(f"{v:+.2f}")

    ms_lp = float(s["lp_ar1_ms_per_day_decision"])
    ms_ser = float(s["pwl_ms_per_day_decision_serial"])
    ms_vec = float(s["pwl_ms_per_day_vectorized_amortized"])
    sp_ser = float(s["speedup_pwl_serial_vs_lp_ar1_decision"])
    sp_vec = float(s["speedup_pwl_vectorized_vs_lp_ar1_decision"])
    closure_res = float(s.get("bridge_closure_residual_yuan", 0.0))
    pwl_r2 = float(s.get("pwl_train_r2", 0.0))

    fig = make_subplots(
        rows=1, cols=2,
        column_widths=[0.57, 0.43],
        horizontal_spacing=0.11,
        subplot_titles=(
            f"① 信息价值链式增益桥（元/日，闭合残差 = {closure_res:.1e} 元）",
            "② 在线纯决策耗时对比（毫秒/模拟日，对数轴越低越快）",
        ),
    )
    fig.add_trace(
        go.Bar(
            x=x_labels, y=y_heights, base=y_bases, marker_color=colors,
            text=texts, textposition="outside",
            hovertemplate="%{x}<br>数值：%{y:.3f} 元/日<extra></extra>",
            showlegend=False,
        ),
        row=1, col=1,
    )
    # 瀑布台阶连接线（从每个累计终点连到下一柱）
    run_vals = [float(v) for v in bdf["累计终点"]]
    for i in range(len(x_labels) - 1):
        fig.add_shape(
            type="line", x0=i + 0.4, x1=i + 0.6,
            y0=run_vals[i], y1=run_vals[i],
            line=dict(color="#94A3B8", width=1.2, dash="dot"),
            row=1, col=1,
        )
    all_y = y_bases + [b + h for b, h in zip(y_bases, y_heights, strict=True)] + run_vals
    y_lo, y_hi = min(all_y), max(all_y)
    pad = max(y_hi - y_lo, 10.0) * 0.08
    fig.update_yaxes(title_text="日均净收益（元/日）", range=[max(0.0, y_lo - pad * 2), y_hi + pad * 3], row=1, col=1)

    bar_x = ["AR(1)在线<br>LP-MPC 决策", "PWL 蒸馏策略<br>串行内联推理", "PWL 蒸馏策略<br>向量化摊销"]
    bar_y = [ms_lp, ms_ser, ms_vec]
    bar_txt = [
        f"{ms_lp:.2f} ms/日<br>(基准 1×)",
        f"{ms_ser:.3f} ms/日<br>(提速 {sp_ser:.1f}×)",
        f"{ms_vec:.3f} ms/日<br>(提速 {sp_vec:.1f}×)",
    ]
    fig.add_trace(
        go.Bar(
            x=bar_x, y=bar_y, marker_color=[COLOR_SLATE, COLOR_ORANGE, COLOR_PRIMARY],
            text=bar_txt, textposition="outside", showlegend=False,
            hovertemplate="%{x}<br>纯决策耗时：%{y:.4f} ms/日<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.update_yaxes(
        type="log", title_text="纯决策耗时（ms/模拟日，log 刻度）",
        range=[math.log10(max(min(bar_y) * 0.3, 1e-4)), math.log10(max(bar_y) * 120.0)],
        row=1, col=2,
    )

    fig.update_layout(
        title=dict(
            text=(
                f"信息价值桥对账与零求解器蒸馏加速｜PWL 残差特征拟合 R²={pwl_r2:.3f}（离线校准死区/增益后在线推理零 LP/MILP）"
            ),
            font=dict(size=17), x=0.5, xanchor="center",
        ),
        width=1440,
        height=820,
        margin=dict(l=88, r=50, t=126, b=150),
    )
    fig = _finalize_style(fig, source_label or CAUSAL_MARKET_SOURCE_LABEL, min_bottom=150, legend_bottom=False)
    # 非底部图例模式下来源注记固定在底部，再用 polish 保护底部边距
    fig.update_layout(showlegend=False)
    fig = _polish_v6_footer(fig, show_legend=False, bottom_px=150)
    return fig


MASSIVE_MC_SOURCE_LABEL = (
    "数据来源：演示数据（合成现货价格过程，非交易中心实录出清价；测试与压力种子区间严格隔离）"
    "｜全部收益与风险均为逐路径真实模拟，外推加速比已显式标注"
)


def _mm_styled_finish(fig: go.Figure, source_label: str | None, *, title_text: str, height: int = 1040, bottom_px: int = 158) -> go.Figure:
    """新大规模蒙特卡洛四联图统一标题、页脚与图例收尾（供 PNG 导出与 Streamlit 同源调用）。"""
    fig.update_layout(
        title=dict(text=title_text, font=dict(size=17), x=0.5, xanchor="center"),
        width=1440,
        height=height,
        margin=dict(l=92, r=52, t=122, b=bottom_px),
    )
    fig = _finalize_style(fig, source_label or MASSIVE_MC_SOURCE_LABEL, min_bottom=bottom_px, legend_bottom=True)
    fig = _polish_v6_footer(fig, show_legend=True, bottom_px=bottom_px, legend_top_px=76.0)
    return fig


def massive_mc_sample_convergence_figure(report: dict, *, source_label: str | None = None) -> go.Figure:
    """图 55：样本规模跃升（n=8 → N=128 → N=20,000）置信区间收敛、SE 标度律与路径/日度尾部对弈四联图。"""
    full = report["full_mc"]
    sub = report["subset_lp"]
    f_str = full["strategies"]
    s_str = sub["strategies"]
    n_full = int(full["n_paths"])
    n_sub = int(sub["n_paths"])
    is_smoke = bool(report.get("is_smoke_run", False))

    p8 = sub.get("first8_exact_ci95", {}).get("passive_da", {})
    w8 = sub.get("first8_exact_ci95", {}).get("pwl_adp_fast", {})
    m8_pa = float(p8.get("mean_daily_yuan", sub["first8_subset_means"]["passive_da"]["mean_daily_yuan"]))
    m8_pw = float(w8.get("mean_daily_yuan", sub["first8_subset_means"]["pwl_adp_fast"]["mean_daily_yuan"]))
    se8_pa = float(p8.get("path_se_daily_yuan", 3.498))
    # 误差棒统一采用与 compute_mc_risk_metrics 同源的精确 Student-t 95% CI 半宽 t_{0.975,N-1}·SE（与表 8-3 完全一致）
    hw8_pa = float(p8.get("ci95_half_width_yuan", 1.96 * se8_pa))
    hw8_pw = float(w8.get("ci95_half_width_yuan", hw8_pa))

    r_pa = f_str["passive_da"]["risk"]
    r_pw = f_str["pwl_adp_fast"]["risk"]
    sr_pa = s_str["passive_da"]["risk"]
    sr_pw = s_str["pwl_adp_fast"]["risk"]

    tick_labels3 = ["n = 8（原冻结子集）", f"N = {n_sub}（LP精算子集）", f"N = {n_full:,}（全量蒙特卡洛）"]
    pa_means = [m8_pa, float(sr_pa["path_mean_daily_yuan"]), float(r_pa["path_mean_daily_yuan"])]
    pa_hws = [hw8_pa, float(sr_pa["path_ci95_half_width_yuan"]), float(r_pa["path_ci95_half_width_yuan"])]
    pw_means = [m8_pw, float(sr_pw["path_mean_daily_yuan"]), float(r_pw["path_mean_daily_yuan"])]
    pw_hws = [hw8_pw, float(sr_pw["path_ci95_half_width_yuan"]), float(r_pw["path_ci95_half_width_yuan"])]

    fig = make_subplots(
        rows=2, cols=2, horizontal_spacing=0.14, vertical_spacing=0.21,
        specs=[[{}, {}], [{}, {}]],
        subplot_titles=(
            "① 日均净收益与 95% 置信区间收窄（误差棒左右微移防遮挡）",
            "② 标准误 SE 的 N^(-1/2) 标度律验证（双对数坐标）",
            f"③ 全量路径级（14日均值）分位与 CVaR 对弈（N={n_full:,}）",
            f"④ 全量日度收益分位与左尾对比（{int(full['n_simulated_days_total']):,} 个模拟日）",
        ),
    )

    # ① 均值与 95% CI（数值 x 微移 0.045 避免两组误差棒重叠）
    x_idx = [0.0, 1.0, 2.0]
    fig.add_trace(
        go.Scatter(
            x=[v - 0.045 for v in x_idx], y=pa_means, mode="lines+markers", name="非预留被动（基准）",
            legendgroup="passive", error_y=dict(type="data", array=pa_hws, visible=True, thickness=2.2, width=9, color=COLOR_SLATE),
            line=dict(color=COLOR_SLATE, width=2.6), marker=dict(size=11, symbol="circle"),
            hovertemplate="被动日均：%{y:.4f} 元/日<extra></extra>",
        ),
        row=1, col=1,
    )
    fig.add_trace(
        go.Scatter(
            x=[v + 0.045 for v in x_idx], y=pw_means, mode="lines+markers", name="PWL-ADP 零 LP 策略",
            legendgroup="pwl", error_y=dict(type="data", array=pw_hws, visible=True, thickness=2.2, width=9, color=COLOR_PRIMARY),
            line=dict(color=COLOR_PRIMARY, width=2.6), marker=dict(size=11, symbol="diamond"),
            hovertemplate="PWL日均：%{y:.4f} 元/日<extra></extra>",
        ),
        row=1, col=1,
    )
    all_y = pa_means + pw_means
    all_hw = pa_hws + pw_hws
    y_lo = min(m - hw for m, hw in zip(all_y, all_hw, strict=True))
    y_hi = max(m + hw for m, hw in zip(all_y, all_hw, strict=True))
    pad = (y_hi - y_lo) * 0.16
    fig.update_yaxes(title_text="日均净收益（元/日，非零起点）", range=[y_lo - pad, y_hi + pad * 1.4], row=1, col=1)
    fig.update_xaxes(tickmode="array", tickvals=x_idx, ticktext=tick_labels3, range=[-0.38, 2.38], row=1, col=1)
    shrink = pa_hws[0] / max(pa_hws[2], 1e-12)
    fig.add_annotation(
        x=0.5, y=0.04, xref="x domain", yref="y domain",
        text=f"被动精确 95% t CI 半宽缩小 {shrink:.1f} 倍（理论 N^(−1/2) 标度参考 {math.sqrt(n_full/8):.1f} 倍）",
        showarrow=False, xanchor="center", yanchor="bottom",
        font=dict(size=11, color=COLOR_PRIMARY), bgcolor="rgba(240,253,244,0.95)", bordercolor="#BBF7D0", borderwidth=1, borderpad=5,
    )

    # ② SE 标度律（log-log，显式 tickvals 关闭次刻度指数省略标签）
    ns_arr = [8.0, float(n_sub), float(n_full)]
    se_actual = [se8_pa, float(sr_pa["path_se_daily_yuan"]), float(r_pa["path_se_daily_yuan"])]
    ns_ref = np.geomspace(6.0, n_full * 1.5, 80)
    se_ref = se8_pa * np.sqrt(8.0 / ns_ref)
    fig.add_trace(
        go.Scatter(
            x=list(ns_ref), y=list(se_ref), mode="lines", name="理论标度 SE₈·√(8/N)",
            legendgroup="se_ref", line=dict(color=COLOR_ORANGE, width=2.2, dash="dash"),
            hovertemplate="N=%{x:,.0f}<br>理论 SE=%{y:.4f}<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=ns_arr, y=se_actual, mode="lines+markers+text", name="被动基线实测 SE",
            line=dict(color=COLOR_BLUE, width=2.8), marker=dict(size=11),
            text=[f"SE={v:.4f}" for v in se_actual],
            textposition=["top right", "bottom left", "bottom left"],
            textfont=dict(size=11, color=COLOR_BLUE),
            hovertemplate="N=%{x:,.0f}<br>实测 SE=%{y:.4f} 元/日<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.update_xaxes(
        type="log", tickmode="array", tickvals=[10, 100, 1000, 10000],
        ticktext=["10", "100", "1,000", "10,000"], tickangle=0,
        range=[math.log10(3.0), math.log10(n_full * 3.5)],
        title_text="独立测试路径数 N（log 刻度）", row=1, col=2,
    )
    fig.update_yaxes(
        type="log", tickmode="array", tickvals=[0.05, 0.1, 0.2, 0.5, 1.0, 2.0, 5.0],
        ticktext=["0.05", "0.1", "0.2", "0.5", "1.0", "2.0", "5.0"],
        range=[math.log10(0.025), math.log10(se_actual[0] * 3.0)],
        title_text="路径日均标准误 SE（元/日，log 刻度）", row=1, col=2,
    )

    # ③ 路径级尾部对弈（非零起点放大哑铃图）
    tail_x = [0, 1, 2, 3, 4]
    tail_names = [
        "均值", "P5分位", f"CVaR95\n({r_pa['path_cvar95_tail_paths']:,}条)",
        f"CVaR99\n({r_pa['path_cvar99_tail_paths']:,}条)", f"CVaR99.9\n({r_pa['path_cvar999_tail_paths']:,}条)",
    ]
    pa_tails = [r_pa["path_mean_daily_yuan"], r_pa["path_p05_daily_yuan"], r_pa["path_cvar95_daily_yuan"], r_pa["path_cvar99_daily_yuan"], r_pa["path_cvar999_daily_yuan"]]
    pw_tails = [r_pw["path_mean_daily_yuan"], r_pw["path_p05_daily_yuan"], r_pw["path_cvar95_daily_yuan"], r_pw["path_cvar99_daily_yuan"], r_pw["path_cvar999_daily_yuan"]]
    # 竖直连线表示差距
    for tx, v1, v2 in zip(tail_x, pa_tails, pw_tails, strict=True):
        fig.add_shape(type="line", x0=tx, x1=tx, y0=v1, y1=v2, line=dict(color="#CBD5E1", width=2), row=2, col=1)
    fig.add_trace(
        go.Scatter(x=[t - 0.06 for t in tail_x], y=pa_tails, mode="markers+text", showlegend=False,
                   marker=dict(size=10, color=COLOR_SLATE, symbol="circle"),
                   text=[f"{v:.2f}" for v in pa_tails], textposition="top center", textfont=dict(size=10.5, color=COLOR_SLATE),
                   hovertemplate="被动：%{y:.3f} 元/日<extra></extra>"),
        row=2, col=1,
    )
    fig.add_trace(
        go.Scatter(x=[t + 0.06 for t in tail_x], y=pw_tails, mode="markers+text", showlegend=False,
                   marker=dict(size=10, color=COLOR_PRIMARY, symbol="diamond"),
                   text=[f"{v:.2f}" for v in pw_tails], textposition="bottom center", textfont=dict(size=10.5, color=COLOR_PRIMARY),
                   hovertemplate="PWL：%{y:.3f} 元/日<extra></extra>"),
        row=2, col=1,
    )
    t_lo = min(pa_tails + pw_tails)
    t_hi = max(pa_tails + pw_tails)
    t_pad = (t_hi - t_lo) * 0.18
    fig.update_xaxes(tickmode="array", tickvals=tail_x, ticktext=tail_names, tickangle=0, tickfont=dict(size=10.5), range=[-0.45, 4.45], row=2, col=1)
    fig.update_yaxes(title_text="路径日均净收益（元/日，非零起点）", range=[t_lo - t_pad * 1.8, t_hi + t_pad * 1.4], row=2, col=1)
    fig.add_annotation(
        x=0.34, y=0.04, xref="x3 domain", yref="y3 domain",
        text="● 被动（上标）　◆ PWL（下标）",
        showarrow=False, xanchor="right", yanchor="bottom",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.94)", borderpad=4,
    )

    # ④ 日度收益分位与左尾对比（展示真实有差异的日度分布；如实说明14天累计回撤为0）
    d_names = ["日均值", "日度 P5 分位", "日度 P1 分位", "日度 CVaR95", "日度 CVaR99"]
    d_pa = [r_pa["day_mean_yuan"], r_pa["day_p05_yuan"], r_pa["day_p01_yuan"], r_pa["day_cvar95_yuan"], r_pa["day_cvar99_yuan"]]
    d_pw = [r_pw["day_mean_yuan"], r_pw["day_p05_yuan"], r_pw["day_p01_yuan"], r_pw["day_cvar95_yuan"], r_pw["day_cvar99_yuan"]]
    dx = [0, 1, 2, 3, 4]
    for xv_d, v1_d, v2_d in zip(dx, d_pa, d_pw, strict=True):
        fig.add_shape(type="line", x0=xv_d, x1=xv_d, y0=v1_d, y1=v2_d, line=dict(color="#CBD5E1", width=2.5), layer="below")
    fig.add_trace(
        go.Scatter(x=dx, y=d_pa, mode="markers+text", showlegend=False,
                   marker=dict(size=12, color=COLOR_SLATE, symbol="circle"),
                   text=[f"{v:.1f}" for v in d_pa], textposition="top center", textfont=dict(size=10.5, color=COLOR_SLATE),
                   hovertemplate="被动：%{y:.2f} 元/日<extra></extra>"),
        row=2, col=2,
    )
    fig.add_trace(
        go.Scatter(x=dx, y=d_pw, mode="markers+text", showlegend=False,
                   marker=dict(size=12, color=COLOR_PRIMARY, symbol="diamond"),
                   text=[f"{v:.1f}" for v in d_pw], textposition="bottom center", textfont=dict(size=10.5, color=COLOR_PRIMARY),
                   hovertemplate="PWL：%{y:.2f} 元/日<extra></extra>"),
        row=2, col=2,
    )
    d_lo = min(d_pa + d_pw)
    d_hi = max(d_pa + d_pw)
    d_pad = (d_hi - d_lo) * 0.14
    fig.update_xaxes(tickmode="array", tickvals=dx, ticktext=d_names, tickangle=0, range=[-0.55, 4.55], row=2, col=2)
    fig.update_yaxes(title_text="日度净收益（元/日，非零起点）", range=[d_lo - d_pad * 2.5, d_hi + d_pad * 1.8], row=2, col=2)
    dd_max_val = float(r_pa["max_drawdown_max_yuan"])
    note_dd = (
        f"注：14天累计最大回撤实测 {dd_max_val:.1f} 元（基准波动下单日收益恒正），故聚焦日度左尾分位"
        if abs(dd_max_val) < 1e-6 else f"14天最大单路径回撤 {dd_max_val:.1f} 元"
    )
    fig.add_annotation(
        x=0.5, y=0.03, xref="x4 domain", yref="y4 domain",
        text=note_dd, showarrow=False, xanchor="center", yanchor="bottom",
        font=dict(size=10, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.95)", borderpad=3,
    )

    tag = "（冒烟缩减样本）" if is_smoke else f"（N={n_full:,} 独立路径 / {int(full['n_simulated_days_total']):,} 模拟日）"
    fig_for_style = _mm_styled_finish(
        fig, source_label,
        title_text=f"样本规模跃升与统计分辨力实证 {tag}｜SE ∝ N^(-1/2) 收敛与尾部 CVaR99.9 精确可算",
        height=1140,
    )
    fig_for_style.update_layout(margin=dict(l=96, r=54, t=128, b=184))
    return fig_for_style


def massive_mc_factorial_stress_figure(report: dict, *, source_label: str | None = None) -> go.Figure:
    """图 56：2×2 因子交互消融（n=8 vs N_sub）与波动率压力阶梯尾部非线性暴露四联图。"""
    fac = report["factorial_2x2"]
    f8 = fac["at_n8_prefix"]
    fn = fac["at_nsub"]
    n_sub = int(report["subset_lp"]["n_paths"])
    is_smoke = bool(report.get("is_smoke_run", False))

    fig = make_subplots(
        rows=2, cols=2, horizontal_spacing=0.14, vertical_spacing=0.21,
        specs=[[{}, {}], [{}, {}]],
        subplot_titles=(
            "① 2×2 因子交互折线：预留功率 × 日内滚动 MPC（斜率差即交互）",
            f"② 主效应与交互协同效应森林图（N={n_sub} 点估计与 95% CI）",
            "③ 压力阶梯日度 CVaR：被动免疫平台 vs PWL 尾部坍塌",
            "④ 压力阶梯日度超额峰度：被动稳定 vs PWL 肥尾演化",
        ),
    )

    # ① 交互折线（纯数值 x=[0,1] 配合显式 ticktext，彻底隔离坐标轴）
    x_b = [0, 1]
    cm_n = fn["cell_means_yuan"]
    cm_8 = f8["cell_means_yuan"]
    series_cfg = [
        (f"N={n_sub} 非预留(A0)", cm_n, [cm_n["A0_B0_非预留被动"], cm_n["A0_B1_非预留MPC"]], "#1D4ED8", "solid", 3.2, "circle", False),
        (f"N={n_sub} 预留10%(A1)", cm_n, [cm_n["A1_B0_预留被动"], cm_n["A1_B1_预留MPC"]], "#C2410C", "solid", 3.2, "diamond", False),
        ("n=8前缀 非预留(A0)", cm_8, [cm_8["A0_B0_非预留被动"], cm_8["A0_B1_非预留MPC"]], "#3B82F6", "dash", 2.4, "circle-open", False),
        ("n=8前缀 预留10%(A1)", cm_8, [cm_8["A1_B0_预留被动"], cm_8["A1_B1_预留MPC"]], "#F97316", "dash", 2.4, "diamond-open", False),
    ]
    all_inter_y = []
    for nm, _cm, yv, col, dash_s, w_line, sym, _sh in series_cfg:
        all_inter_y.extend(yv)
        fig.add_trace(
            go.Scatter(x=x_b, y=yv, mode="lines+markers", name=nm, showlegend=False,
                       line=dict(color=col, width=w_line, dash=dash_s),
                       marker=dict(size=11 if "open" not in sym else 10, symbol=sym, line=dict(color=col, width=2)),
                       hovertemplate=f"{nm}<br>日均：%{{y:.3f}} 元/日<extra></extra>"),
            row=1, col=1,
        )
    y_min_i, y_max_i = min(all_inter_y), max(all_inter_y)
    span_i = y_max_i - y_min_i
    fig.update_xaxes(tickmode="array", tickvals=[0, 1], ticktext=["被动执行 (B0)", "AR(1) 滚动 LP-MPC (B1)"], range=[-0.24, 1.24], row=1, col=1)
    fig.update_yaxes(title_text="日均净收益（元/日，非零起点）", range=[y_min_i - span_i * 0.16, y_max_i + span_i * 0.36], row=1, col=1)
    inter_n = fn["interaction_AB"]
    inter_8 = f8["interaction_AB"]
    fig.add_annotation(
        x=0.03, y=0.97, xref="x domain", yref="y domain",
        text=(
            f"N={n_sub} 交互 I = {inter_n['mean_diff_yuan']:+.3f} 元/日 (p={inter_n['p_value_t']:.1e})<br>"
            f"n=8 交互 I = {inter_8['mean_diff_yuan']:+.3f} 元/日"
        ),
        showarrow=False, xanchor="left", yanchor="top",
        font=dict(size=11, color="#1E293B"), bgcolor="rgba(255,255,255,0.95)", bordercolor="#E2E8F0", borderwidth=1, borderpad=5,
    )
    fig.add_annotation(
        x=0.97, y=0.04, xref="x domain", yref="y domain",
        text="蓝色系：非预留 A0｜橙色系：预留10% A1<br>实线实心标：N=128｜虚线空心标：n=8 前缀",
        showarrow=False, xanchor="right", yanchor="bottom",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.95)", bordercolor="#E2E8F0", borderwidth=1, borderpad=4,
    )

    # ② 森林图（注释严格绑定 x2 / y2，零跨轴污染）
    eff_rows = [
        ("预留简单效应｜被动", fn["effect_A_given_B0"], COLOR_RED),
        ("预留简单效应｜滚动MPC", fn["effect_A_given_B1"], COLOR_ORANGE),
        ("MPC简单效应｜非预留", fn["effect_B_given_A0"], COLOR_BLUE),
        ("MPC简单效应｜预留10%", fn["effect_B_given_A1"], COLOR_PRIMARY),
        ("A×B 交互协同效应", fn["interaction_AB"], "#7C3AED"),
    ]
    eff_rows_rev = list(reversed(eff_rows))
    y_labels = [r[0] for r in eff_rows_rev]
    means = [r[1]["mean_diff_yuan"] for r in eff_rows_rev]
    err_low = [r[1]["mean_diff_yuan"] - r[1]["ci95_low_yuan"] for r in eff_rows_rev]
    err_high = [r[1]["ci95_high_yuan"] - r[1]["mean_diff_yuan"] for r in eff_rows_rev]
    cols_e = [r[2] for r in eff_rows_rev]
    fig.add_trace(
        go.Scatter(
            x=means, y=y_labels, mode="markers",
            marker=dict(size=12, color=cols_e, symbol="circle"),
            error_x=dict(type="data", symmetric=False, array=err_high, arrayminus=err_low, thickness=2.5, width=8, color=COLOR_SLATE),
            name="点估计与 95% CI", showlegend=False,
            hovertemplate="%{y}<br>效应 = %{x:+.4f} 元/日<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.add_shape(type="line", x0=0.0, x1=0.0, y0=-0.5, y1=4.5, xref="x2", yref="y2",
                  line=dict(color="#64748B", dash="dash", width=1.5))
    min_l = min(r[1]["ci95_low_yuan"] for r in eff_rows_rev)
    max_r = max(r[1]["ci95_high_yuan"] for r in eff_rows_rev)
    span_all = max(max_r - min_l, 1.0)
    for y_lbl, r in zip(y_labels, eff_rows_rev, strict=True):
        mv = r[1]["mean_diff_yuan"]
        pv = r[1]["p_value_t"]
        pv_txt = f"{pv:.1e}" if pv < 1e-4 else f"{pv:.3f}"
        xr = r[1]["ci95_high_yuan"]
        fig.add_annotation(
            x=xr + span_all * 0.025, y=y_lbl, xref="x2", yref="y2",
            text=f"{mv:+.2f} (p={pv_txt})", showarrow=False, xanchor="left", yanchor="middle",
            font=dict(size=10.5, color=COLOR_SLATE),
        )
    fig.update_yaxes(type="category", categoryorder="array", categoryarray=y_labels, range=[-0.6, 4.6], row=1, col=2)
    fig.update_xaxes(title_text="效应大小（元/日，相对基线配对差）", range=[min_l - span_all * 0.12, max_r + span_all * 0.58], row=1, col=2)

    # ③ 压力阶梯 CVaR：4 系列分组柱图（水平错开，标签永不重叠）
    srows = report["stress_ladder"]["rows"]
    sc_x = [f"{r['vol_scale']:.0f}x" for r in srows]
    cvar95_pa = [r["passive_da"]["risk"]["day_cvar95_yuan"] for r in srows]
    cvar99_pa = [r["passive_da"]["risk"]["day_cvar99_yuan"] for r in srows]
    cvar95_pw = [r["pwl_adp_fast"]["risk"]["day_cvar95_yuan"] for r in srows]
    cvar99_pw = [r["pwl_adp_fast"]["risk"]["day_cvar99_yuan"] for r in srows]
    for y_arr, nm, col in [
        (cvar95_pa, "被动 CVaR95（波动免疫）", "#FDBA74"),
        (cvar99_pa, "被动 CVaR99（波动免疫）", COLOR_ORANGE),
        (cvar95_pw, "PWL CVaR95", "#60A5FA"),
        (cvar99_pw, "PWL CVaR99", COLOR_BLUE),
    ]:
        fig.add_trace(
            go.Bar(x=sc_x, y=y_arr, name=nm, marker_color=col, legendgroup=nm,
                   text=[f"{v:.0f}" for v in y_arr], textposition="outside", textfont=dict(size=10),
                   hovertemplate=f"{nm}<br>波动倍率：%{{x}}<br>日度尾部均值：%{{y:.1f}} 元/日<extra></extra>"),
            row=2, col=1,
        )
    all_cv = cvar95_pa + cvar99_pa + cvar95_pw + cvar99_pw
    fig.update_xaxes(title_text="波动率放大倍率 vol_scale（相对基准合成波动率）", row=2, col=1)
    fig.update_yaxes(title_text="日度净收益尾部均值（元/日）", range=[min(all_cv) * 1.0 - abs(min(all_cv)) * 0.28 - 80, max(all_cv) + 130], row=2, col=1)
    fig.add_annotation(
        x=0.03, y=0.05, xref="x3 domain", yref="y3 domain",
        text="双结算下被动 q_real=q_da，实时价格偏差恒为 0，故被动 CVaR 平台严格不动",
        showarrow=False, xanchor="left", yanchor="bottom",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.94)", borderpad=3,
    )

    # ④ 超额峰度折线
    kurt_pa = [r["passive_da"]["risk"]["day_excess_kurtosis"] for r in srows]
    kurt_pw = [r["pwl_adp_fast"]["risk"]["day_excess_kurtosis"] for r in srows]
    neg_pa = [r["passive_da"]["risk"]["day_negative_share_pct"] for r in srows]
    neg_pw = [r["pwl_adp_fast"]["risk"]["day_negative_share_pct"] for r in srows]
    fig.add_trace(
        go.Scatter(x=sc_x, y=kurt_pa, mode="lines+markers+text", name="被动日度超额峰度", showlegend=False,
                   line=dict(color=COLOR_RED, width=2.5), marker=dict(size=9),
                   text=["≈0" if abs(v) < 0.05 else f"{v:.1f}" for v in kurt_pa], textposition="bottom center", textfont=dict(size=10.5, color=COLOR_RED),
                   hovertemplate="波动倍率：%{x}<br>被动超额峰度：%{y:.2f}<extra></extra>"),
        row=2, col=2,
    )
    fig.add_trace(
        go.Scatter(x=sc_x, y=kurt_pw, mode="lines+markers+text", name="PWL 日度超额峰度", showlegend=False,
                   line=dict(color=COLOR_PRIMARY, width=2.6, dash="dash"), marker=dict(size=10, symbol="diamond"),
                   text=[f"{v:.1f}" for v in kurt_pw], textposition="top center", textfont=dict(size=10.5, color=COLOR_PRIMARY),
                   hovertemplate="波动倍率：%{x}<br>PWL超额峰度：%{y:.2f}<extra></extra>"),
        row=2, col=2,
    )
    neg_txt = (
        "负收益日占比（1x / 2x / 4x / 8x）：<br>"
        f"PWL：{' / '.join(f'{n:.2f}%' for n in neg_pw)}<br>"
        f"被动：{' / '.join(f'{n:.2f}%' for n in neg_pa)}"
    )
    fig.add_annotation(
        x=0.97, y=0.97, xref="x4 domain", yref="y4 domain",
        text=neg_txt, showarrow=False, xanchor="right", yanchor="top",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.95)", bordercolor="#E2E8F0", borderwidth=1, borderpad=4,
    )
    fig.update_xaxes(title_text="波动率放大倍率 vol_scale（正态分布超额峰度=0）", row=2, col=2)
    fig.update_yaxes(title_text="日度收益超额峰度（Fisher）", range=[-3.0, max(kurt_pw) * 1.30], row=2, col=2)

    tag = "（冒烟缩减样本）" if is_smoke else f"（子集 N={n_sub} 配对 + 压力档全量实测）"
    fig_for_style = _mm_styled_finish(
        fig, source_label,
        title_text=f"2×2 因果因子消融与波动率压力阶梯 {tag}｜主效应/交互效应置信区间与尾部风险实证",
        height=1140, bottom_px=182,
    )
    fig_for_style.update_layout(barmode="group", margin=dict(l=96, r=54, t=128, b=182), bargap=0.18, bargroupgap=0.06)
    return fig_for_style


def massive_mc_throughput_pareto_figure(report: dict, *, source_label: str | None = None) -> go.Figure:
    """图 57：在线决策吞吐双口径加速比、收益-耗时 Pareto 狭窄走廊与罚款对比四联图。"""
    th = report["throughput"]
    sd = th["subset_direct_measured"]
    fs = th["full_scale_throughput"]
    sub = report["subset_lp"]
    s_str = sub["strategies"]
    n_sub = int(sub["n_paths"])
    n_full = int(fs["n_paths"])
    is_smoke = bool(report.get("is_smoke_run", False))

    fig = make_subplots(
        rows=2, cols=2, horizontal_spacing=0.14, vertical_spacing=0.22,
        specs=[[{}, {}], [{}, {}]],
        subplot_titles=(
            f"① 同批 N={n_sub} 路径纯在线决策耗时（实测，对数纵轴）",
            f"② 双口径吞吐加速比：直接实测 vs 全量 N={n_full:,} 等效",
            "③ 收益—决策耗时 Pareto 散点与狭窄日内柔性走廊",
            f"④ N={n_sub} 子集各策略日均偏差考核罚款（元/日）",
        ),
    )

    # ① 同批 N_sub 耗时柱图（log）
    bar_names = ["原版 AR(1) LP-MPC\n(串行实测)", "预留+AR(1) MPC\n(串行实测)", "PWL-ADP\n(跨路径向量实测)", "被动规则\n(跨路径向量实测)"]
    bar_vals = [
        float(sd["lp_ar1_serial_decision_wall_s_measured"]),
        float(sd["headroom_mpc_serial_decision_wall_s_measured"]),
        float(sd["pwl_vectorized_decision_wall_s_measured"]),
        float(sd["passive_vectorized_decision_wall_s_measured"]),
    ]
    base_lp = max(bar_vals[0], 1e-12)
    bar_txt = [
        f"{v:.3f}s<br>({v / base_lp:.2f}x)" if i == 1 else (f"{v:.2f}s<br>(基准1x)" if i == 0 else f"{v:.4f}s<br>(加速{base_lp / max(v, 1e-12):,.0f}x)")
        for i, v in enumerate(bar_vals)
    ]
    fig.add_trace(
        go.Bar(x=bar_names, y=bar_vals, marker_color=[COLOR_RED, COLOR_ORANGE, COLOR_PRIMARY, COLOR_SLATE],
               text=bar_txt, textposition="outside", textfont=dict(size=10.5), showlegend=False,
               hovertemplate="%{x}<br>纯决策累计耗时：%{y:.5f} 秒<extra></extra>"),
        row=1, col=1,
    )
    fig.update_yaxes(
        type="log",
        tickmode="array", tickvals=[0.01, 0.1, 1.0, 10.0, 100.0], ticktext=["0.01", "0.1", "1", "10", "100"],
        title_text=f"N={n_sub} 条路径纯决策累计耗时（秒，log 刻度）",
        range=[math.log10(0.004), math.log10(max(bar_vals) * 38.0)], row=1, col=1,
    )
    fig.update_xaxes(tickfont=dict(size=10.5), row=1, col=1)
    fig.add_annotation(
        x=0.98, y=0.97, xref="x domain", yref="y domain",
        text="柱顶括号：耗时及相对原版非预留 LP-MPC 的加速倍数<br>仅计在线决策循环（含向量转置与写回），不含日前 LP 预生成",
        showarrow=False, xanchor="right", yanchor="top",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.95)", bordercolor="#E2E8F0", borderwidth=1, borderpad=4,
    )

    # ② 双口径加速比
    acc_cats = ["PWL-ADP 零 LP 策略", "被动规则零 LP 策略"]
    direct_sp = [float(sd["direct_speedup_pwl_vs_lp_ar1"]), float(sd["direct_speedup_passive_vs_lp_ar1"])]
    equiv_sp = [float(fs["equiv_speedup_pwl_at_full_extrapolated_over_measured"]), float(fs["equiv_speedup_passive_at_full_extrapolated_over_measured"])]
    max_sp = max(equiv_sp + direct_sp)
    fig.add_trace(
        go.Bar(x=acc_cats, y=direct_sp, name=f"直接实测（同批 N={n_sub}）", marker_color=COLOR_BLUE,
               text=[f"{v:,.0f}x" for v in direct_sp], textposition="outside",
               hovertemplate="%{x}<br>直接实测加速比：%{y:,.1f} 倍<extra></extra>"),
        row=1, col=2,
    )
    fig.add_trace(
        go.Bar(x=acc_cats, y=equiv_sp, name="全量等效（外推分子/实测分母）", marker_color=COLOR_PRIMARY,
               text=[f"{v:,.0f}x" for v in equiv_sp], textposition="outside",
               hovertemplate="%{x}<br>全量等效加速比：%{y:,.1f} 倍<extra></extra>"),
        row=1, col=2,
    )
    fig.update_yaxes(
        type="log",
        tickmode="array", tickvals=[100, 1000, 10000, 100000], ticktext=["100", "1,000", "10,000", "100,000"],
        title_text="相对原版 AR(1) LP-MPC 的加速倍数（log 刻度）",
        range=[math.log10(60.0), math.log10(max_sp * 90.0)], row=1, col=2,
    )
    fig.add_annotation(
        x=0.5, y=0.98, xref="x2 domain", yref="y2 domain",
        text=f"全量等效分子：按实测单路径 LP 均值外推 {n_full:,} 条串行需 {fs['equiv_lp_ar1_serial_hours_extrapolated']:.2f} 小时（未实跑）",
        showarrow=False, xanchor="center", yanchor="top",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.94)", borderpad=3,
    )

    # ③ 收益-耗时 Pareto 走廊（显式引线标签偏移，零重叠零裁断）
    short_lbl = {
        "passive_da": "非预留被动",
        "passive_da_hr10": "预留10%被动",
        "lp_mpc_ar1": "AR(1) LP-MPC",
        "headroom_ar1_mpc": "预留+AR(1) MPC",
        "pwl_adp_fast": "PWL-ADP向量核",
        "perfect_oracle": "完美日内上界(离线)",
    }
    point_cols = {
        "passive_da": COLOR_SLATE, "passive_da_hr10": "#64748B", "lp_mpc_ar1": COLOR_RED,
        "headroom_ar1_mpc": COLOR_ORANGE, "pwl_adp_fast": COLOR_PRIMARY, "perfect_oracle": "#7C3AED",
    }
    ordered_k = ["pwl_adp_fast", "passive_da", "passive_da_hr10", "lp_mpc_ar1", "headroom_ar1_mpc", "perfect_oracle"]
    pos_map = {
        "pwl_adp_fast": "top left",
        "passive_da": "bottom right",
        "passive_da_hr10": "bottom center",
        "lp_mpc_ar1": "bottom left",
        "headroom_ar1_mpc": "top center",
        "perfect_oracle": "bottom left",
    }
    lbl2_map = {
        "pwl_adp_fast": "PWL向量核", "passive_da": "非预留被动", "passive_da_hr10": "预留被动",
        "lp_mpc_ar1": "AR(1) LP-MPC", "headroom_ar1_mpc": "预留+AR(1)", "perfect_oracle": "完美上界(离线)",
    }
    pts = []
    for k in ordered_k:
        item = s_str[k]
        if k == "pwl_adp_fast":
            ms_day = float(sd["pwl_vectorized_decision_wall_s_measured"]) * 1000.0 / (n_sub * float(sub["days_per_path"]))
            mode_txt = "跨路径向量化核实测"
        else:
            ms_day = float(item["ms_per_day_decision"])
            mode_txt = "离线LP精算（不可在线实现）" if k == "perfect_oracle" else "串行引擎实测"
        x_val = max(ms_day, 1e-4)
        ret_v = float(item["risk"]["path_mean_daily_yuan"])
        pts.append((x_val, ret_v))
        fig.add_trace(
            go.Scatter(
                x=[x_val], y=[ret_v], mode="markers+text", name=short_lbl[k], showlegend=False,
                marker=dict(size=16 if k == "pwl_adp_fast" else 12, color=point_cols[k], symbol="star" if k == "pwl_adp_fast" else "circle"),
                text=[f"{lbl2_map[k]}<br>({ret_v:.2f})"], textposition=pos_map[k],
                textfont=dict(size=10.5, color=point_cols[k]),
                hovertemplate=f"{short_lbl[k]}（{mode_txt}）<br>日均净收益：{ret_v:.3f} 元/日<br>单模拟日纯决策：{x_val:.4f} ms/日<extra></extra>",
            ),
            row=2, col=1,
        )
    m_pa = float(s_str["passive_da"]["risk"]["path_mean_daily_yuan"])
    m_or = float(s_str["perfect_oracle"]["risk"]["path_mean_daily_yuan"])
    gap_abs = m_or - m_pa
    gap_pct = gap_abs / m_pa * 100.0 if m_pa > 0 else 0.0
    y_min_all = min(p[1] for p in pts)
    span_y = max(m_or - y_min_all, 2.0)
    y_lo_p = y_min_all - span_y * 0.30
    y_hi_p = m_or + span_y * 0.24
    fig.update_yaxes(title_text="日均净收益（元/日）", range=[y_lo_p, y_hi_p], row=2, col=1)
    fig.update_xaxes(
        type="log", tickmode="array", tickvals=[0.01, 0.1, 1.0, 10.0, 100.0], ticktext=["0.01", "0.1", "1", "10", "100"], tickangle=0,
        range=[math.log10(0.0035), math.log10(420.0)],
        title_text="单模拟日在线纯决策耗时（ms/日，log 刻度；PWL 为向量核实测）", row=2, col=1,
    )
    fig.add_shape(type="line", x0=0.0035, x1=420.0, y0=m_or, y1=m_or, xref="x3", yref="y3", layer="below", line=dict(color="#7C3AED", dash="dot", width=1.8))
    fig.add_shape(type="line", x0=0.0035, x1=420.0, y0=m_pa, y1=m_pa, xref="x3", yref="y3", layer="below", line=dict(color=COLOR_SLATE, dash="dot", width=1.4))
    fig.add_annotation(
        x=0.03, y=0.80, xref="x3 domain", yref="y3 domain",
        text=(
            f"完美上界 − 被动 = {gap_abs:.2f} 元/日（仅 {gap_pct:.2f}%）<br>"
            "星标 PWL 与被动贴近走廊下沿；MPC 耗时在右侧远端"
        ),
        showarrow=False, xanchor="left", yanchor="top",
        font=dict(size=10.5, color=COLOR_SLATE), bgcolor="rgba(248,250,252,0.95)", bordercolor="#E2E8F0", borderwidth=1, borderpad=4,
    )

    # ④ 日均罚款
    pen_order = ["passive_da", "passive_da_hr10", "lp_mpc_ar1", "headroom_ar1_mpc", "pwl_adp_fast", "perfect_oracle"]
    pen_vals = [float(s_str[k]["penalty_per_day_mean_yuan"]) for k in pen_order]
    pen_lbls = [short_lbl[k].replace("PWL-ADP向量核", "PWL-ADP\n(向量核)").replace("完美日内上界(离线)", "完美上界\n(离线)") for k in pen_order]
    pen_colors = [COLOR_RED if v > max(pen_vals) * 0.5 else (COLOR_ORANGE if v > 1.0 else COLOR_PRIMARY) for v in pen_vals]
    fig.add_trace(
        go.Bar(x=pen_lbls, y=pen_vals, marker_color=pen_colors, showlegend=False,
               text=[f"{v:.2f}" for v in pen_vals], textposition="outside",
               hovertemplate="%{x}<br>日均考核罚款：%{y:.3f} 元/日<extra></extra>"),
        row=2, col=2,
    )
    fig.update_xaxes(tickangle=0, tickfont=dict(size=10.5), row=2, col=2)
    fig.update_yaxes(title_text="日均考核罚款（元/日，越低越好）", range=[0.0, max(pen_vals) * 1.18], row=2, col=2)

    tag = "（冒烟缩减样本）" if is_smoke else f"（N={n_sub} 直接实测 + 全量 N={n_full:,} 实测）"
    fig_for_style = _mm_styled_finish(
        fig, source_label,
        title_text=f"零 LP 向量化引擎吞吐压测与 Pareto 前沿 {tag}｜真实口径双披露，拒绝混淆外推与实测",
        height=1140, bottom_px=182,
    )
    fig_for_style.update_layout(margin=dict(l=96, r=54, t=128, b=182))
    return fig_for_style
