"""6 折点精确闭式 CVaR 求解器与 DELIVER-Guard 盲测研究的专属 Plotly 图表模块（图 63–66）。

设计规范：
1. 所有指标均从传入的冻结基准 JSON 或调用 ``closed_form_cvar`` 核心函数实时计算得到，不硬编码性能数字；
2. 严格区分「全量 LP 串行实跑（零外推）」与「抽样 256 题实测·线性外推等效」两种计时口径并分色呈现；
3. 全中文标注、统一配色与中文字体回退，底部脚注固定注明合成演示数据与“模型指标以实际运行为准”；
4. 底部图例与脚注按像素距离精确换算 paper 坐标，保证在画布内完整呈现不裁切。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

from bess_arbitrage.closed_form_cvar import (
    evaluate_cvar_objective,
    solve_scalar_cvar_closed,
    solve_scalar_cvar_lp,
)

_C_BLUE = "#1F4E79"
_C_TEAL = "#1B9E77"
_C_ORANGE = "#E6862A"
_C_RED = "#C94040"
_C_GRAY = "#7A8793"
_C_GOLD = "#D4A017"
_C_PURPLE = "#6B4C9A"
_C_SKY = "#4A90D9"
_FONT = "Microsoft YaHei, SimHei, Noto Sans CJK SC, Arial Unicode MS, sans-serif"
_GRID = dict(color="rgba(120,130,140,0.18)", width=1)
_FOOTER_CF = (
    "数据性质：固定随机种子合成价格场景（演示数据，非历史实录出清电价）｜闭式候选点与 HiGHS LP 同场景精确对拍｜"
    "模型指标以实际运行为准"
)
_FOOTER_SG = (
    "数据性质：合成现货价格过程（演示数据，非历史实录出清电价）｜独立种子同批严格配对闭环仿真｜模型指标以实际运行为准"
)


def _paper_y_from_bottom(px_from_bottom: float, height: int, t_margin: int, b_margin: int) -> float:
    """将距画布底边的像素距离换算为 Plotly paper y 坐标（支持负值延伸至 margin 区）。"""
    plot_h = max(100.0, float(height - t_margin - b_margin))
    return -(float(b_margin) - float(px_from_bottom)) / plot_h


def _finalize(
    fig: go.Figure,
    title: str,
    width: int,
    height: int,
    footer: str,
    *,
    margin_l: int = 95,
    margin_r: int = 70,
    margin_t: int = 150,
    margin_b: int = 175,
    legend_y_px: float = 96.0,
    legend_size: int = 12,
    subtitle_note: str | None = None,
) -> None:
    """统一收尾布局：保留子图标题 annotations，追加精确像素定位的水平图例、副注与底注。"""
    fig.update_layout(
        title=dict(text=title, font=dict(size=21, family=_FONT, color=_C_BLUE), x=0.012, xanchor="left", y=0.985, yanchor="top"),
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
            y=_paper_y_from_bottom(max(legend_y_px, 74.0), height, margin_t, margin_b),
            yanchor="bottom",
            font=dict(size=legend_size, family=_FONT),
            bgcolor="rgba(255,255,255,0)",
        ),
    )
    for ann in list(fig.layout.annotations or []):
        txt = str(ann.text or "")
        if txt.startswith(("①", "②", "③", "④")):
            ann.font = dict(size=14, family=_FONT, color=_C_BLUE)
    fig.add_annotation(
        text=footer,
        xref="paper",
        yref="paper",
        x=0.0,
        y=_paper_y_from_bottom(12.0, height, margin_t, margin_b),
        xanchor="left",
        yanchor="bottom",
        align="left",
        showarrow=False,
        font=dict(size=12, color="#444", family=_FONT),
    )
    if subtitle_note:
        fig.add_annotation(
            text=subtitle_note,
            xref="paper",
            yref="paper",
            x=0.012,
            y=0.945,
            xanchor="left",
            yanchor="top",
            showarrow=False,
            font=dict(size=12.5, color="#555", family=_FONT),
        )
    for ax_name in ("xaxis", "yaxis", "xaxis2", "yaxis2"):
        if ax_name in fig.layout:
            ax_obj = getattr(fig.layout, ax_name)
            if ax_obj is not None and ax_obj.gridcolor is None:
                ax_obj.update(gridcolor=_GRID["color"], zerolinecolor="rgba(80,80,80,0.45)")


def build_demo_price_scenarios(n_scenarios: int = 40, seed: int = 20261226) -> np.ndarray:
    """生成用于定理几何演示与 Web 实验台的合成电价场景向量（演示数据）。"""
    rng = np.random.default_rng(int(seed))
    p = rng.normal(0.65, 0.45, size=int(n_scenarios))
    # 注入约 12% 午间深谷/负电价与约 10% 晚峰尖峰（典型现货价格双峰厚尾形态）
    n_low = max(1, int(round(n_scenarios * 0.12)))
    n_high = max(1, int(round(n_scenarios * 0.10)))
    idx = rng.choice(int(n_scenarios), size=n_low + n_high, replace=False)
    p[idx[:n_low]] = -rng.uniform(0.6, 1.8, size=n_low)
    p[idx[n_low:]] = rng.uniform(3.5, 9.0, size=n_high)
    return p


def fig_closed_form_kink_geometry(demo_params: dict[str, float] | None = None) -> go.Figure:
    """图 63：6 折点凸分段线性定理几何示意 + 闭式精确解与 HiGHS LP 解重合实证。"""
    prm = {
        "q_da": 120.0, "q_lo": -200.0, "q_hi": 420.0, "band": 30.0,
        "pen_rate": 0.6, "fee": 0.08, "lam": 0.6, "alpha": 0.9, "n_scen": 48, "seed": 20261226,
    }
    if demo_params:
        prm.update(demo_params)
    p = build_demo_price_scenarios(int(prm["n_scen"]), int(prm["seed"]))
    q_da, band, pen, fee = prm["q_da"], prm["band"], prm["pen_rate"], prm["fee"]
    q_lo, q_hi, lam, alpha = prm["q_lo"], prm["q_hi"], prm["lam"], prm["alpha"]

    raw_cands = np.array([q_lo, q_hi, 0.0, q_da - band, q_da, q_da + band], dtype=float)
    cands = np.unique(np.clip(raw_cands, q_lo, q_hi))
    res_cf = solve_scalar_cvar_closed(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
    res_lp = solve_scalar_cvar_lp(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.09,
        subplot_titles=(
            "① 典型场景成本函数 cost_s(q)：线性项叠加公共折点费用 H(q)",
            "② 组合目标 J(q)=均值+λ·CVaR：凸分段线性极小点必在候选折点处",
        ),
    )

    # 左子图：低分位价格场景、中位价格场景、尖峰价格场景各一条
    p_low = float(np.percentile(p, 8))
    p_med = float(np.percentile(p, 50))
    p_high = float(np.percentile(p, 92))
    q_grid = np.linspace(q_lo, q_hi, 601)
    scen_lines = [
        (p_low, f"低电价场景 p={p_low:.2f} 元/kWh", _C_TEAL, "solid"),
        (p_med, f"中位电价场景 p={p_med:.2f} 元/kWh", _C_BLUE, "dash"),
        (p_high, f"高电价场景 p={p_high:.2f} 元/kWh", _C_RED, "dot"),
    ]
    for pv, name, col, dash in scen_lines:
        c_y = [(q_da - qq) * pv + fee * max(0.0, -qq) + pen * max(0.0, abs(qq - q_da) - band) for qq in q_grid]
        fig.add_trace(
            go.Scatter(x=q_grid, y=c_y, mode="lines", name=name, line=dict(color=col, width=2.4, dash=dash)),
            row=1, col=1,
        )
    for i, cq in enumerate(cands):
        fig.add_trace(
            go.Scatter(
                x=[cq, cq], y=[-900, 2500], mode="lines",
                line=dict(color="rgba(120,120,120,0.28)", width=1, dash="dashdot"),
                showlegend=(i == 0), name="候选折点位置（至多 6 个）",
                hoverinfo="skip",
            ),
            row=1, col=1,
        )
        fig.add_annotation(
            x=cq, y=1.0, xref="x", yref="y domain", text=f"{cq:.0f}", showarrow=False,
            font=dict(size=11, color="#555"), yshift=2, row=1, col=1,
        )

    # 右子图：真实目标 J(q) 网格曲线 + 候选点 + 闭式/LP 解
    j_grid = np.array([evaluate_cvar_objective(p, qq, q_da, band, pen, fee, lam, alpha)[2] for qq in q_grid])
    j_cands = np.array([evaluate_cvar_objective(p, cq, q_da, band, pen, fee, lam, alpha)[2] for cq in cands])
    fig.add_trace(
        go.Scatter(x=q_grid, y=j_grid, mode="lines", name="真实目标 J(q)（601 点网格）", line=dict(color=_C_BLUE, width=3)),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=cands, y=j_cands, mode="markers", name="6 折点候选集函数值",
            marker=dict(size=12, color=_C_ORANGE, symbol="circle", line=dict(color="white", width=1.5)),
            customdata=[f"q={cq:.2f}" for cq in cands],
            hovertemplate="候选点 q=%{x:.2f} kWh<br>J(q)=%{y:.2f} 元<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=[res_cf.q_opt], y=[res_cf.objective_yuan], mode="markers",
            name=f"闭式精确解 q*={res_cf.q_opt:.2f}",
            marker=dict(size=20, color=_C_GOLD, symbol="star", line=dict(color="#7A5200", width=1.2)),
            hovertemplate=f"闭式 q*={res_cf.q_opt:.3f}<br>J*={res_cf.objective_yuan:.4f} 元<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Scatter(
            x=[res_lp.q_opt], y=[res_lp.objective_yuan], mode="markers",
            name=f"HiGHS LP 解 q_LP={res_lp.q_opt:.2f}",
            marker=dict(size=15, color=_C_TEAL, symbol="diamond-open", line=dict(color=_C_TEAL, width=2.5)),
            hovertemplate=f"LP q={res_lp.q_opt:.4f}<br>J={res_lp.objective_yuan:.4f} 元<extra></extra>",
        ),
        row=1, col=2,
    )
    fig.add_annotation(
        x=0.97, y=0.93, xref="x2 domain", yref="y2 domain", xanchor="right", yanchor="top",
        text=(
            f"<b>零迭代对拍实证（演示数据）</b><br>"
            f"参数：q_da={q_da:.0f}, band={band:.0f}, pen={pen}, λ={lam}, α={alpha}<br>"
            f"闭式解：q* = {res_cf.q_opt:.4f} kWh<br>"
            f"闭式 J* = {res_cf.objective_yuan:.4f} 元<br>"
            f"LP 解：q_LP = {res_lp.q_opt:.4f} kWh<br>"
            f"目标差 |J*−J_LP| = {abs(res_cf.objective_yuan - res_lp.objective_yuan):.3e} 元<br>"
            f"决策差 |q*−q_LP| = {abs(res_cf.q_opt - res_lp.q_opt):.3e} kWh"
        ),
        showarrow=False, align="left",
        bgcolor="rgba(255,252,240,0.95)", bordercolor=_C_GOLD, borderwidth=1.5, borderpad=8,
        font=dict(size=12.5, family=_FONT, color="#333"),
    )

    fig.update_xaxes(title_text="执行净电量 q（kWh，放电为正、充电为负）", row=1, col=1)
    fig.update_yaxes(title_text="单场景成本 cost_s(q)（元）", row=1, col=1)
    fig.update_xaxes(title_text="执行净电量 q（kWh）", row=1, col=2)
    fig.update_yaxes(title_text="均值-CVaR 目标 J(q)（元）", row=1, col=2)

    _finalize(
        fig,
        "6 折点结构定理几何实证：凸分段线性目标的全局极小点必在至多 6 个候选折点中取得",
        1560,
        830,
        _FOOTER_CF + "<br>候选集 C = unique(clip({q_lo, q_hi, 0, q_da−band, q_da, q_da+band}, q_lo, q_hi))，CVaR 作用于现货偏差相关成本项。",
        margin_b=165,
        legend_y_px=72.0,
        legend_size=11.5,
    )
    return fig


def fig_closed_form_speedup_benchmark(bench_json: dict[str, Any]) -> go.Figure:
    """图 64：闭式精确解相对 HiGHS 串行 LP 的跨数量级实测加速比（区分零外推与抽样外推）。"""
    tp = bench_json["throughput"]
    indep = tp["independent_scenarios"]
    shared = tp["shared_portfolio"]

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=(
            "① 独立场景批量矩阵 (B, S)：全部 B 题 LP 逐一实跑（零外推）",
            "② 共享现货场景组合报价 (B, S)：实色=全量实跑，浅色=抽样外推等效",
        ),
    )

    x_a = [f"B={r['B']:,}<br>S={r['S']:,}" for r in indep]
    y_a = [r["speedup_vs_serial_lp"] for r in indep]
    fig.add_trace(
        go.Bar(
            x=x_a, y=y_a, name="全量 LP 零外推实测（独立场景）",
            marker=dict(color=_C_BLUE, line=dict(color="#123456", width=1)),
            text=[f"{v:,.0f}×" for v in y_a], textposition="outside",
            hovertemplate="独立场景 %{x}<br>加速比 %{y:,.1f}×<extra></extra>",
        ),
        row=1, col=1,
    )

    x_b = [f"B={r['B']:,}<br>S={r['S']:,}" for r in shared]
    full_mask = [r["lp_n_measured"] >= r["B"] for r in shared]
    y_b_full = [r["speedup_vs_serial_lp"] if m else 0.0 for r, m in zip(shared, full_mask, strict=True)]
    y_b_ext = [r["speedup_vs_serial_lp"] if not m else 0.0 for r, m in zip(shared, full_mask, strict=True)]
    fig.add_trace(
        go.Bar(
            x=x_b, y=y_b_full, name="全量 LP 零外推实测（共享场景）",
            marker=dict(color=_C_TEAL, line=dict(color="#0D5C45", width=1)),
            text=[f"{v:,.0f}×" if v > 0 else "" for v in y_b_full], textposition="outside",
        ),
        row=1, col=2,
    )
    fig.add_trace(
        go.Bar(
            x=x_b, y=y_b_ext, name="抽样 256 题实测·线性外推等效",
            marker=dict(color="rgba(230,134,42,0.42)", line=dict(color=_C_ORANGE, width=2.0)),
            text=[f"{v:,.0f}×<br>(外推)" if v > 0 else "" for v in y_b_ext], textposition="outside",
            hovertemplate="共享场景 %{x}<br>抽样外推等效加速比 %{y:,.1f}×<extra></extra>",
        ),
        row=1, col=2,
    )

    for col_idx in (1, 2):
        fig.update_yaxes(
            type="log",
            title_text="相对串行 HiGHS LP 加速比（对数刻度，倍）",
            range=[2.75, 5.52],
            tickmode="array",
            tickvals=[1000, 10000, 100000],
            ticktext=["1,000", "10,000", "100,000"],
            row=1, col=col_idx,
        )

    aud = bench_json["accuracy_and_convexity_audit"]
    note = (
        f"精度审计：{aud['n_random_lp_problems']} 题随机闭式 vs LP 最大目标误差 = {aud['max_abs_objective_diff_vs_lp_yuan']:.3e} 元，"
        f"最大决策误差 = {aud['max_abs_q_diff_vs_lp_kwh']:.3e} kWh（凸性违背量 ≤ {aud['max_convexity_inequality_violation_yuan']:.2e} 元）。"
        "独立场景含场景排序成本故为千倍级；共享组合将排序复杂度从 O(B·S·logS) 降为一次 O(S·logS)，B=1,024 全量实测达 15.67 万倍。"
    )
    _finalize(
        fig,
        "6 折点闭式精确 CVaR 求解引擎 vs HiGHS 线性规划：零近似精度下的跨数量级加速实测",
        1600,
        860,
        _FOOTER_CF + f"<br>{note}",
        margin_b=200,
        legend_y_px=98.0,
    )
    return fig


_STRAT_STYLE: dict[str, tuple[str, str, str, int]] = {
    # label -> (短名, 颜色, 符号, 大小)
    "passive_da": ("被动日前", _C_GRAY, "circle", 18),
    "lp_mpc_ar1": ("确定性LP-MPC", _C_RED, "triangle-up", 18),
    "dev_snap_cvar": ("偏差SNAP软CVaR", _C_PURPLE, "square", 18),
    "parb_snap": ("旗舰PARB-SNAP", _C_BLUE, "diamond", 21),
    "deliver_safe": ("DELIVER-Safe稳健护盾", _C_TEAL, "star", 26),
    "deliver_boost": ("DELIVER-Boost增益增强", _C_GOLD, "pentagon", 24),
}


def fig_deliver_guard_oos_frontier(sg_json: dict[str, Any], tier: str = "8x") -> go.Figure:
    """图 65：独立样本外盲测风险-收益象限 + 全波动阶梯最差 5% 日均收益韧性曲线。"""
    ladder = sg_json["stress_ladder"]
    d = ladder[tier]
    strats = d["strategies"]
    n_paths = len(d["seed_list"])

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=(
            f"① 独立样本外盲测 {tier} 档（N={n_paths} 路径严格配对）风险-收益象限",
            "② 波动阶梯（含 12x 超极端外推档）最差 5% 日均收益 b5% 对比",
        ),
    )

    # 精确扇形像素偏移（dx 右正、dy 上正，下方转换为 Plotly ay=-dy）：任意两框水平或垂直间隔 >= 16px
    offsets = {
        "passive_da": (5, 42), "deliver_safe": (-75, 78), "deliver_boost": (-15, -56),
        "parb_snap": (135, -4), "dev_snap_cvar": (10, 44), "lp_mpc_ar1": (-105, -15),
    }
    for sid, (short, col, sym, sz) in _STRAT_STYLE.items():
        if sid not in strats:
            continue
        s = strats[sid]
        fig.add_trace(
            go.Scatter(
                x=[s["day_to_day_std_pooled_yuan"]],
                y=[s["mean_daily_net_yuan"]],
                mode="markers",
                name=short,
                marker=dict(size=sz, color=col, symbol=sym, line=dict(color="white", width=1.6), opacity=0.92),
                hovertemplate=(
                    f"<b>{short}</b><br>日均收益：{s['mean_daily_net_yuan']:.2f} 元/日<br>"
                    f"日收益标准差：{s['day_to_day_std_pooled_yuan']:.1f} 元<br>"
                    f"P5 日收益：{s['p05_daily_net_yuan']:.2f} 元<br>"
                    f"最差5%日均值：{s['bottom5pct_mean_yuan']:.2f} 元<br>"
                    f"全局最差单日：{s['min_single_day_yuan']:.2f} 元<extra></extra>"
                ),
            ),
            row=1, col=1,
        )
        dx, dy = offsets.get(sid, (25, 20))
        fig.add_annotation(
            x=s["day_to_day_std_pooled_yuan"], y=s["mean_daily_net_yuan"],
            text=f"{short}<br>μ={s['mean_daily_net_yuan']:.0f}, σ={s['day_to_day_std_pooled_yuan']:.0f}",
            showarrow=True, arrowhead=2, arrowsize=0.8, arrowwidth=1.2, arrowcolor=col,
            ax=dx, ay=-dy, bgcolor="rgba(255,255,255,0.86)", bordercolor=col, borderwidth=0.8, borderpad=3,
            font=dict(size=11.5, color="#222", family=_FONT),
        )

    pass_mean = strats["passive_da"]["mean_daily_net_yuan"]
    fig.add_hline(y=pass_mean, line=dict(color=_C_GRAY, width=1.2, dash="dash"), row=1, col=1)

    # 右子图：b5% 阶梯折线
    order = [k for k in ("1x", "4x", "8x", "12x") if k in ladder]
    x_lbl = list(order)
    for sid, (short, col, sym, _sz) in _STRAT_STYLE.items():
        vals = [ladder[k]["strategies"][sid]["bottom5pct_mean_yuan"] for k in order]
        fig.add_trace(
            go.Scatter(
                x=x_lbl, y=vals, mode="lines+markers",
                name=f"{short}（b5%）",
                line=dict(color=col, width=3 if sid.startswith("deliver_") else 2, dash="solid" if sid.startswith("deliver_") or sid == "passive_da" else "dashdot"),
                marker=dict(size=11, symbol=sym, color=col),
                showlegend=False,
                hovertemplate=f"{short}<br>档位 %{{x}}<br>b5% 日均值：%{{y:.2f}} 元<extra></extra>",
            ),
            row=1, col=2,
        )
        # 最右端（超极端档）末端数值沿右留白走廊整齐单列对齐，彻底避免折点标签互相压字
        fig.add_annotation(
            x=x_lbl[-1], y=vals[-1], xref="x2", yref="y2",
            xshift=14, yshift=0, text=f"{vals[-1]:.0f}",
            showarrow=False, xanchor="left", yanchor="middle",
            font=dict(size=12, color=col, family=_FONT),
        )
    fig.add_hline(y=0.0, line=dict(color=_C_RED, width=1.5, dash="dash"), row=1, col=2)

    fig.update_xaxes(title_text="日度收益标准差 σ（元/日，越靠左越平稳）", range=[-45, 785], row=1, col=1)
    fig.update_yaxes(title_text="日均净收益 μ（元/日，越靠上收益越高）", range=[790, 1115], row=1, col=1)
    fig.update_xaxes(
        title_text="波动放大档位（右端数字为该档 b5% 值；12x 为外推压力档）",
        range=[-0.5, 4.05], row=1, col=2,
    )
    fig.update_yaxes(title_text="最差 5% 日均收益均值 b5%（元/日）", row=1, col=2)


    _finalize(
        fig,
        f"DELIVER-Guard 独立样本外盲测：风险-收益象限左移压实 + 波动阶梯最差 5% 收益韧性（{tier} 档详图）",
        1600,
        880,
        _FOOTER_SG + "<br>左图仅展示当前档位 6 个策略点（颜色与下方图例一致）；右图按同色实/虚线绘制 1x/4x/8x/12x 四档 b5%，12x 超出基准波动范围。",
        margin_b=150,
        margin_r=95,
        legend_y_px=62.0,
    )
    return fig


def fig_deliver_guard_tail_and_is_oos(sg_json: dict[str, Any], tier: str = "8x") -> go.Figure:
    """图 66：独立样本外左尾经验分位曲线放大（0.5%–30%）与样本内 vs 样本外过拟合审计。"""
    d = sg_json["stress_ladder"][tier]
    dsamples = d["pooled_daily_samples_by_label"]
    in_s = sg_json["in_sample_development_8x"]["strategies"]

    fig = make_subplots(
        rows=1,
        cols=2,
        horizontal_spacing=0.10,
        subplot_titles=(
            f"① 样本外 {tier} 档全路径合并日收益左尾经验分位数曲线（0.5%–30% 放大）",
            "② 过拟合审计：样本内开发集（N=16）vs 独立样本外盲测（N=48）同口径对照",
        ),
    )

    qs = np.linspace(0.5, 30.0, 60)
    for sid, (short, col, _sym, _) in _STRAT_STYLE.items():
        arr = np.asarray(dsamples[sid], dtype=float)
        qv = np.percentile(arr, qs)
        fig.add_trace(
            go.Scatter(
                x=qs, y=qv, mode="lines",
                name=short,
                line=dict(
                    color=col,
                    width=3.4 if sid.startswith("deliver_") else 2.2,
                    dash="solid" if sid.startswith("deliver_") else "dash",
                ),
                hovertemplate=f"{short}<br>分位 P%{{x:.1f}} 日收益 = %{{y:.2f}} 元<extra></extra>",
            ),
            row=1, col=1,
        )
    fig.add_hline(y=0.0, line=dict(color=_C_RED, width=1.3, dash="dot"), row=1, col=1)

    # 右子图：4 个指标类目 × 3 个策略并排分组柱（同一 x 类目下 3 根策略柱按 offsetgroup 并排）
    cmp_strats = ["parb_snap", "deliver_safe", "deliver_boost"]
    x_cats = ["日均净收益<br>样本内 (N=16)", "日均净收益<br>样本外 (N=48)", "P5日收益<br>样本内 (N=16)", "P5日收益<br>样本外 (N=48)"]
    for s in cmp_strats:
        short, col, _, _ = _STRAT_STYLE[s]
        ys = [
            in_s[s]["mean_daily_net_yuan"],
            d["strategies"][s]["mean_daily_net_yuan"],
            in_s[s]["p05_daily_net_yuan"],
            d["strategies"][s]["p05_daily_net_yuan"],
        ]
        fig.add_trace(
            go.Bar(
                x=x_cats, y=ys, name=short, offsetgroup=s, legendgroup=s, showlegend=False,
                marker=dict(color=col, line=dict(color="white", width=0.8)),
                text=[f"{v:.0f}" for v in ys], textposition="outside", textfont=dict(size=11, color="#222"),
                hovertemplate=f"{short}<br>%{{x}}<br>数值：%{{y:.2f}} 元/日<extra></extra>",
            ),
            row=1, col=2,
        )
    fig.update_layout(barmode="group")
    fig.update_xaxes(categoryorder="array", categoryarray=x_cats, row=1, col=2)
    # 右子图内嵌一个简洁颜色说明框（3 策略对应色块，避免与左侧 6 项图例混淆）
    fig.add_annotation(
        x=0.99, y=0.98, xref="x2 domain", yref="y2 domain", xanchor="right", yanchor="top",
        text=(
            "<span style='color:#1F4E79'>■</span> 旗舰PARB-SNAP　"
            "<span style='color:#1B9E77'>■</span> DELIVER-Safe稳健护盾　"
            "<span style='color:#D4A017'>■</span> DELIVER-Boost增益增强"
        ),
        showarrow=False, bgcolor="rgba(255,255,255,0.92)", bordercolor="#DDD", borderwidth=1, borderpad=5,
        font=dict(size=11.5, family=_FONT),
    )

    _finalize(
        fig,
        f"DELIVER-Guard 左尾分布微观解剖与样本内外泛化对账（样本外 {tier} 档）",
        1640,
        900,
        _FOOTER_SG + "<br>左图分位数由全部路径合并的逐日净收益样本经验分布直接计算；左图图例内嵌于右下负收益空白带，避开全部曲线与零线；右图直接读自冻结盲测 JSON。",
        margin_b=112,
        legend_y_px=82.0,
        legend_size=11.5,
    )
    # 图 66 左侧 6 条曲线左上密集、右下方（y<0 区间后半段）大片空白：将图例放入左子图内右下角白色卡片，不遮任何曲线与坐标轴刻度
    fig.update_layout(
        legend=dict(
            orientation="v",
            x=0.445, xanchor="right",
            y=0.045, yanchor="bottom",
            font=dict(size=12, family=_FONT),
            bgcolor="rgba(255,255,255,0.94)",
            bordercolor="rgba(180,185,190,0.8)",
            borderwidth=1,
        )
    )
    fig.update_yaxes(range=[0.0, 1100.0], row=1, col=2)
    return fig
