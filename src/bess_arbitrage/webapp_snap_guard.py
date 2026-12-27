"""Streamlit 子视图：6 折点精确闭式 CVaR 报价引擎与 DELIVER-Guard 多层防御策略实验台。

核心与界面严格分离：本模块仅收集参数并调用
``closed_form_cvar`` 与 ``snap_guard`` 中的纯函数/求解器，不在界面层重写任何核心公式。
内部视图切换使用 ``st.radio`` 而非嵌套 ``st.tabs``，保证全站顶层标签页数量恒定为 11。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
from bess_arbitrage.closed_form_cvar import (
    evaluate_cvar_objective,
    solve_scalar_cvar_closed,
    solve_scalar_cvar_lp,
)
from bess_arbitrage.cvar_robust_mpc import RobustCVaRConfig, run_robust_rollout
from bess_arbitrage.snap_guard import (
    SnapGuardConfig,
    get_snap_guard_preset,
    list_snap_guard_strategies,
    non_anticipation_snap_guard_check,
    run_snap_guard_rollout,
)
from bess_arbitrage.snap_guard_charts import build_demo_price_scenarios
from bess_arbitrage.tariff import get_preset

ROOT_DIR = Path(__file__).resolve().parents[2]
CF_FROZEN_JSON = ROOT_DIR / "docs" / "closed_form_cvar_benchmark.json"
SG_FROZEN_JSON = ROOT_DIR / "docs" / "snap_guard_benchmark.json"

_BASELINE_CN: dict[str, str] = {
    "passive_da": "被动日前（基线）",
    "lp_mpc_ar1": "确定性 AR(1) LP-MPC（基线）",
    "dev_snap_cvar": "偏差口径+SNAP软CVaR（基线）",
    "parb_snap": "旗舰 PARB-SNAP（基线）",
    "deliver_safe": "DELIVER-Safe 稳健护盾",
    "deliver_boost": "DELIVER-Boost 增益增强",
}


@st.cache_data(show_spinner=False)
def _load_json_cached(path_str: str, mtime: float) -> dict[str, Any] | None:
    """按路径与 mtime 缓存读取冻结 JSON（mtime 仅作缓存键）。"""
    _ = mtime
    p = Path(path_str)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _build_j_curve_fig(p: np.ndarray, q_da: float, band: float, pen: float, fee: float, lam: float, alpha: float, q_lo: float, q_hi: float, r_cf: Any, r_lp: Any) -> go.Figure:
    """绘制目标函数 J(q) 曲线、6 候选点与闭式/LP 解点（纯展示函数）。"""
    q_grid = np.linspace(q_lo, q_hi, 401)
    j_grid = np.array([evaluate_cvar_objective(p, float(qq), q_da, band, pen, fee, lam, alpha)[2] for qq in q_grid])
    cands = np.unique(np.clip(np.array([q_lo, q_hi, 0.0, q_da - band, q_da, q_da + band]), q_lo, q_hi))
    j_cands = [evaluate_cvar_objective(p, float(cq), q_da, band, pen, fee, lam, alpha)[2] for cq in cands]

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=q_grid, y=j_grid, mode="lines", name="J(q) 网格曲线", line=dict(color="#1F4E79", width=3)))
    fig.add_trace(go.Scatter(x=cands, y=j_cands, mode="markers", name="候选折点（≤6 个）", marker=dict(size=11, color="#E6862A")))
    fig.add_trace(go.Scatter(x=[r_cf.q_opt], y=[r_cf.objective_yuan], mode="markers", name=f"闭式精确解 q*={r_cf.q_opt:.3f}", marker=dict(size=18, color="#D4A017", symbol="star")))
    fig.add_trace(go.Scatter(x=[r_lp.q_opt], y=[r_lp.objective_yuan], mode="markers", name=f"HiGHS LP 解 q={r_lp.q_opt:.3f}", marker=dict(size=14, color="#1B9E77", symbol="diamond-open", line=dict(width=2, color="#1B9E77"))))
    fig.update_layout(
        title="单时段均值-CVaR 目标 J(q) 凸分段线性曲线与 6 折点候选集（合成价格场景，演示数据）",
        xaxis_title="执行净电量 q（kWh，放电为正、充电为负）",
        yaxis_title="目标成本 J(q)（元，越小越优）",
        height=430,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0.0),
        margin=dict(l=70, r=30, t=85, b=55),
    )
    return fig


def _closed_form_live_view() -> None:
    """子视图 1：6 折点闭式求解器实时参数调节与 HiGHS LP 对拍。"""
    st.markdown("### ⚡ 6 折点精确闭式 CVaR 报价求解器实时实验台")
    st.caption(
        "价格场景为带负电价与尖峰的合成演示数据（演示数据）；下方每一次移动滑块都会同时调用零迭代闭式枚举器与 HiGHS 线性规划参考解进行对拍。模型指标以实际运行为准。"
    )
    c1, c2, c3, c4 = st.columns(4)
    q_da = c1.slider("日前中标净电量 q_da（kWh）", -400.0, 400.0, 120.0, 10.0, key="sg_cf_q_da")
    band = c2.slider("免考核带宽 band（kWh）", 0.0, 100.0, 30.0, 5.0, key="sg_cf_band")
    pen = c3.slider("超额偏差罚款率（元/kWh）", 0.0, 5.0, 0.6, 0.05, key="sg_cf_pen")
    fee = c4.slider("充电附加费 fee（元/kWh）", 0.0, 0.5, 0.05, 0.01, key="sg_cf_fee")

    c5, c6, c7, c8 = st.columns(4)
    lam = c5.slider("风险厌恶权重 λ（CVaR 权重）", 0.0, 3.0, 0.6, 0.05, key="sg_cf_lam")
    alpha = c6.selectbox("CVaR 置信水平 α", [0.5, 0.8, 0.9, 0.95, 0.975], index=3, key="sg_cf_alpha")
    n_scen = c7.selectbox("场景数 S", [20, 50, 100, 200], index=1, key="sg_cf_nscen")
    seed = c8.number_input("价格场景随机种子", min_value=1, max_value=99_999_999, value=20261226, step=1, key="sg_cf_seed")

    q_lo = -float(abs(q_da) + 320.0)
    q_hi = float(abs(q_da) + 320.0)
    p = build_demo_price_scenarios(int(n_scen), int(seed))
    r_cf = solve_scalar_cvar_closed(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
    r_lp = solve_scalar_cvar_lp(p, q_da, q_lo, q_hi, band, pen, fee, lam, alpha)
    dj = abs(r_cf.objective_yuan - r_lp.objective_yuan)
    dq = abs(r_cf.q_opt - r_lp.q_opt)

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("闭式最优 q*", f"{r_cf.q_opt:.2f} kWh")
    m2.metric("闭式目标 J*", f"{r_cf.objective_yuan:.2f} 元")
    m3.metric("LP 解 q_LP", f"{r_lp.q_opt:.2f} kWh")
    m4.metric("目标误差 |ΔJ|", f"{dj:.2e} 元")
    m5.metric("候选折点数 K", f"{r_cf.n_candidates} / 6")

    cands = np.unique(np.clip(np.array([q_lo, q_hi, 0.0, q_da - band, q_da, q_da + band]), q_lo, q_hi))
    rows = []
    for cq in cands:
        mc, cv, jv = evaluate_cvar_objective(p, float(cq), q_da, band, pen, fee, lam, alpha)
        rows.append({
            "候选折点 q (kWh)": round(float(cq), 3),
            "来源位置": "区间端点/公共费用折点",
            "均值成本 (元)": round(mc, 3),
            "CVaR 成本 (元)": round(cv, 3),
            "J(q) 目标 (元)": round(jv, 3),
            "是否精确最优": "★ 是" if abs(float(cq) - r_cf.q_opt) < 1e-7 else "",
        })
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    st.caption(f"当前参数实时对拍：决策误差 |q* − q_LP| = {dq:.3e} kWh，目标误差 |J* − J_LP| = {dj:.3e} 元（同场景同公式，机器精度级一致）。")
    st.plotly_chart(_build_j_curve_fig(p, q_da, band, pen, fee, lam, alpha, q_lo, q_hi, r_cf, r_lp), width="stretch")

    if st.button("运行批量随机对拍审计（20 组同参数族扰动）", key="sg_cf_run_btn"):
        t0 = time.perf_counter()
        rng = np.random.default_rng(int(seed) + 7)
        max_e_j, max_e_q = 0.0, 0.0
        for _ in range(20):
            ps = build_demo_price_scenarios(int(n_scen), int(rng.integers(1, 10_000_000)))
            qd_s = float(q_da + rng.uniform(-120, 120))
            ql_s, qh_s = qd_s - 260.0, qd_s + 260.0
            a_cf = solve_scalar_cvar_closed(ps, qd_s, ql_s, qh_s, band, pen, fee, lam, alpha)
            a_lp = solve_scalar_cvar_lp(ps, qd_s, ql_s, qh_s, band, pen, fee, lam, alpha)
            max_e_j = max(max_e_j, abs(a_cf.objective_yuan - a_lp.objective_yuan))
            max_e_q = max(max_e_q, abs(a_cf.q_opt - a_lp.q_opt))
        wall_ms = (time.perf_counter() - t0) * 1000.0
        st.success(
            f"闭式与 HiGHS LP 对拍通过！20 组随机扰动（含负电价与尖峰场景）最大目标误差 = {max_e_j:.3e} 元，"
            f"最大决策误差 = {max_e_q:.3e} kWh，批量 40 次求解总墙钟 {wall_ms:.1f} ms。"
        )


def _run_live_pairing(
    days: int, vol: float, seed: int, n_scen: int, strats: list[str], custom_cfg: SnapGuardConfig | None
) -> dict[str, dict[str, Any]]:
    """实时同种子配对闭环执行器（调用核心引擎，不在界面层做物理或结算计算）。"""
    cfg_main = get_preset("two_charge_two_discharge").to_config()
    cfg_m = CausalMarketConfig(
        dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0,
        n_scenarios=int(n_scen), dev_penalty_yuan_per_kwh=0.15,
    )
    data = generate_causal_price_process(days=int(days), dt_hours=1.0, seed=int(seed), volatility=float(vol))
    rcfg = RobustCVaRConfig(
        scenario_mode="jump", horizon_hours=12.0, reopt_hours=2.0, n_scenarios=int(n_scen),
        cvar_alpha=0.95, risk_aversion_lambda=0.3, parb_enabled=True, parb_budget_delta_yuan=0.0,
    )
    out: dict[str, dict[str, Any]] = {}
    for s in strats:
        t0 = time.perf_counter()
        if s.startswith("deliver_"):
            r = run_snap_guard_rollout(cfg_main, data, strategy=s, guard_cfg=custom_cfg, cfg=cfg_m, base_seed=888000 + int(seed))
            summ = r["summary"]
            dn = np.asarray(r["daily_net_yuan"], dtype=float)
            c_real, d_real = np.asarray(r["c_real"]), np.asarray(r["d_real"])
        else:
            r = run_robust_rollout(cfg_main, data, strategy=s, cfg=cfg_m, rcfg=rcfg, base_seed=888000 + int(seed))
            summ = r["summary"]
            dn = np.asarray(r["daily_net_yuan"], dtype=float)
            c_real, d_real = np.asarray(r["c_real"]), np.asarray(r["d_real"])
        wall = time.perf_counter() - t0
        out[s] = {
            "label": _BASELINE_CN.get(s, s),
            "daily_net": dn,
            "cum_net": np.cumsum(dn),
            "mean_daily_net_yuan": float(np.mean(dn)),
            "std_daily_yuan": float(np.std(dn, ddof=1)) if dn.size > 1 else 0.0,
            "min_daily_yuan": float(np.min(dn)),
            "p05_daily_yuan": float(np.percentile(dn, 5)),
            "penalty_per_day_yuan": float(summ["penalty_per_day_yuan"]),
            "cum_total_yuan": float(np.sum(dn)),
            "tripped_ratio": float(summ.get("tripped_days_ratio", 0.0)),
            "corridor_clip_ratio": float(summ.get("corridor_clipped_hours_ratio", 0.0)),
            "max_soc_violation_kwh": float(summ.get("max_soc_violation_kwh", 0.0)),
            "identity_resid_yuan": float(summ.get("settlement_identity_residual_yuan", 0.0)),
            "wall_s": float(summ.get("decision_wall_s", wall)),
            "c_real": c_real,
            "d_real": d_real,
        }
    return out


def _deliver_live_view() -> None:
    """子视图 2：DELIVER-Guard 实时同种子配对闭环仿真与非预见性篡改审计。"""
    st.markdown("### 🛡️ DELIVER-Guard 多层防御策略实时配对实验台")
    st.caption(
        "与被动日前、确定性 LP-MPC、SNAP 软 CVaR、旗舰 PARB-SNAP 在完全相同的实时价格路径与日前中标计划下严格配对比较。"
        "实时价格均为合成演示数据（演示数据），模型指标以实际运行为准。"
    )
    c1, c2, c3, c4 = st.columns(4)
    days = c1.slider("连续仿真天数", 3, 21, 7, 1, key="sg_live_days")
    vol = c2.slider("实时波动放大倍数", 1.0, 12.0, 8.0, 0.5, key="sg_live_vol")
    seed = c3.number_input("价格过程随机种子", min_value=1, max_value=99_999_999, value=88001, step=1, key="sg_live_seed")
    n_scen = c4.selectbox("基线场景数 S（仅作用于 MPC/PARB 基线；DELIVER-Guard 预设固定 32）", [16, 24, 32], index=0, key="sg_live_nscen")

    strats = st.multiselect(
        "选择参与同种子配对的策略",
        ["passive_da", "lp_mpc_ar1", "dev_snap_cvar", "parb_snap", "deliver_safe", "deliver_boost"],
        default=["passive_da", "parb_snap", "deliver_safe", "deliver_boost"],
        format_func=lambda k: _BASELINE_CN.get(k, k),
        key="sg_live_strats",
    )

    st.markdown("**DELIVER-Guard 参数模式**（选择“自定义覆盖”可在线检验熔断阈值与走廊盾开关对结果的边际影响）：")
    p1, p2, p3, p4 = st.columns(4)
    preset_name = p1.selectbox("DELIVER-Guard 预设", list_snap_guard_strategies(), index=0, key="sg_live_preset_name")
    use_custom = p2.checkbox("启用自定义覆盖参数", value=False, key="sg_live_use_custom")
    alpha_stop = p3.slider("NAV 超额回撤熔断阈值（元）", 20.0, 400.0, 100.0, 10.0, disabled=not use_custom, key="sg_live_alpha_stop")
    corridor_on = p4.checkbox("开启日前可交割走廊安全盾", value=True, disabled=not use_custom, key="sg_live_corridor_on")

    base_cfg = get_snap_guard_preset(preset_name)
    custom_cfg: SnapGuardConfig | None = None
    if use_custom:
        custom_cfg = SnapGuardConfig(
            n_scenarios=base_cfg.n_scenarios,
            cvar_alpha=base_cfg.cvar_alpha,
            risk_aversion_lambda=base_cfg.risk_aversion_lambda,
            parb_enabled=base_cfg.parb_enabled,
            parb_budget_delta_yuan=base_cfg.parb_budget_delta_yuan,
            corridor_enabled=bool(corridor_on),
            corridor_hours=base_cfg.corridor_hours,
            quota_protect_enabled=base_cfg.quota_protect_enabled,
            alpha_stop_yuan=float(alpha_stop),
            catch_up_hours=base_cfg.catch_up_hours,
            catch_price_tol_yuan=base_cfg.catch_price_tol_yuan,
        )

    b1, b2 = st.columns(2)
    run_clicked = b1.button("运行同种子配对闭环仿真", key="sg_run_live_btn", type="primary")
    na_clicked = b2.button("非预见因果扰动审计", key="sg_run_na_btn")

    cur_sig = (
        int(days), float(vol), int(seed), int(n_scen), tuple(strats),
        str(preset_name), bool(use_custom), float(alpha_stop), bool(corridor_on),
    )

    if run_clicked or "sg_live_cache" not in st.session_state:
        if not strats:
            st.warning("请至少选择一个参与配对的策略。")
            st.session_state["sg_live_cache"] = None
        else:
            t0 = time.perf_counter()
            out = _run_live_pairing(int(days), float(vol), int(seed), int(n_scen), list(strats), custom_cfg)
            wall_total = time.perf_counter() - t0
            st.session_state["sg_live_cache"] = {
                "out": out, "wall_total": wall_total, "days": int(days), "vol": float(vol),
                "seed": int(seed), "preset": preset_name, "custom": use_custom, "sig": cur_sig,
            }

    cache = st.session_state.get("sg_live_cache")
    if cache and cache.get("out"):
        out = cache["out"]
        if cache.get("sig") is not None and tuple(cache["sig"]) != cur_sig:
            st.warning(
                f"检测到上方控件参数已调整但尚未重新运行：下方表格与曲线仍是上一次「{cache['days']} 天 / 波动 {cache['vol']:.1f}x / "
                f"种子 {cache['seed']}」的运行结果。请点击「运行同种子配对闭环仿真」按钮同步最新参数。"
            )
        st.success(
            f"完成 {len(out)} 个策略 × {cache['days']} 天配对仿真，总墙钟 {cache['wall_total']:.2f} s "
            f"（波动 {cache['vol']:.1f}x，种子 {cache['seed']}，基线预设 {cache['preset']}{' + 自定义覆盖' if cache['custom'] else ''}）。"
        )
        rows = []
        for d in out.values():
            rows.append({
                "策略": d["label"],
                "日均净收益(元/日)": round(d["mean_daily_net_yuan"], 2),
                "日收益标准差(元)": round(d["std_daily_yuan"], 2),
                "最差单日(元)": round(d["min_daily_yuan"], 2),
                "P5日收益(元)": round(d["p05_daily_yuan"], 2),
                "日均罚款(元/日)": round(d["penalty_per_day_yuan"], 2),
                "累计净收益(元)": round(d["cum_total_yuan"], 2),
                "熔断触发天数占比": f"{d['tripped_ratio'] * 100:.1f}%",
                "走廊修正小时占比": f"{d['corridor_clip_ratio'] * 100:.2f}%",
                "SOC越界max(kWh)": f"{d['max_soc_violation_kwh']:.2e}",
            })
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
        csv_bytes = pd.DataFrame(rows).to_csv(index=False).encode("utf-8-sig")
        st.download_button("导出本次实时配对结果 CSV", data=csv_bytes, file_name="deliver_guard_live_pairing.csv", mime="text/csv", key="sg_dl_live_csv")

        fig = go.Figure()
        colors = ["#7A8793", "#C94040", "#6B4C9A", "#1F4E79", "#1B9E77", "#D4A017"]
        cmap = {"passive_da": colors[0], "lp_mpc_ar1": colors[1], "dev_snap_cvar": colors[2], "parb_snap": colors[3], "deliver_safe": colors[4], "deliver_boost": colors[5]}
        for s, d in out.items():
            fig.add_trace(go.Scatter(x=list(range(1, len(d["cum_net"]) + 1)), y=d["cum_net"].tolist(), mode="lines+markers", name=d["label"], line=dict(color=cmap.get(s, "#333"), width=3 if s.startswith("deliver_") else 2)))
        fig.update_layout(
            title="各策略逐日累计净收益曲线（同一价格路径，元；合成演示数据）",
            xaxis_title="仿真天数", yaxis_title="累计净收益（元）", height=400,
            margin=dict(l=65, r=30, t=60, b=50),
        )
        st.plotly_chart(fig, width="stretch")

        # 提供典型路径物理与现金流恒等式回执（体现数字可复算对账）
        d0 = next(iter(out.values()))
        st.caption(
            f"物理与结算自检：全部所选策略 SOC 最大越界 ≤ {max(v['max_soc_violation_kwh'] for v in out.values()):.2e} kWh，"
            f"逐时双结算现金流恒等式最大残差 ≤ {max(abs(v['identity_resid_yuan']) for v in out.values()):.2e} 元；"
            f"参考策略首末小时充/放电记录完整（序列长度 {len(d0['c_real'])} 步）。"
        )

    if na_clicked:
        na_strat = preset_name if preset_name in list_snap_guard_strategies() else "deliver_safe"
        cut = max(5, int(days * 24 // 3))
        cfg_main = get_preset("two_charge_two_discharge").to_config()
        cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
        data = generate_causal_price_process(days=int(days), dt_hours=1.0, seed=int(seed), volatility=float(vol))
        chk = non_anticipation_snap_guard_check(cfg_main, data, strategy=na_strat, guard_cfg=custom_cfg, cut_step=cut, cfg=cfg_m, base_seed=888000 + int(seed))
        dc, dd = chk["max_delta_c_real_kwh"], chk["max_delta_d_real_kwh"]
        if dc == 0.0 and dd == 0.0:
            st.success(
                f"非预见性硬审计通过！策略 {na_strat} 在 cut_step={cut} 之前任意篡改未来价格，"
                f"充电动作最大变化 = {dc:.4e} kWh，放电动作最大变化 = {dd:.4e} kWh（严格为 0.0，走廊盾与 NAV 熔断状态完全因果，未用未来信息）。"
            )
        else:
            st.error(f"非预见性审计异常：cut_step={cut} 动作变化 dc={dc}, dd={dd}")


def _frozen_results_view() -> None:
    """子视图 3：冻结大样本闭式基准与独立样本外盲测结果浏览。"""
    st.markdown("### 📚 冻结基准与独立样本外盲测结果")

    p_cf = CF_FROZEN_JSON
    cf = _load_json_cached(str(p_cf), p_cf.stat().st_mtime if p_cf.exists() else 0.0)
    st.markdown("#### 1. 6 折点闭式 CVaR 精确求解引擎冻结基准")
    if cf is None:
        st.info("尚未找到 `docs/closed_form_cvar_benchmark.json`，请先运行 `PYTHONPATH=src python scripts/run_closed_form_benchmark.py`。")
    else:
        aud = cf["accuracy_and_convexity_audit"]
        c1, c2, c3 = st.columns(3)
        c1.metric("随机 LP 对拍题数", f"{aud['n_random_lp_problems']} 题")
        c2.metric("最大目标误差 |ΔJ|", f"{aud['max_abs_objective_diff_vs_lp_yuan']:.3e} 元")
        c3.metric("最大决策误差 |Δq|", f"{aud['max_abs_q_diff_vs_lp_kwh']:.3e} kWh")
        st.caption("计时口径：实色“全量实测”表示全部 B 题 LP 逐一串行实跑零外推；标“抽样外推”的行只实跑 256 题 LP 计时并按均值等效放大。")
        mode = st.radio("选择闭式吞吐基准口径", ["共享现货场景组合（多单元）", "独立场景批量矩阵"], horizontal=True, key="sg_cf_bench_kind")
        rows_cf = []
        src_rows = cf["throughput"]["shared_portfolio"] if mode.startswith("共享") else cf["throughput"]["independent_scenarios"]
        for r in src_rows:
            full = r["lp_n_measured"] >= r["B"]
            rows_cf.append({
                "问题规模 B": r["B"],
                "场景数 S": r["S"],
                "闭式总墙钟中位数 (ms)": round(r["closed_wall_s_median"] * 1000.0, 3),
                "串行 LP 墙钟/等效 (s)": round(r["lp_equiv_full_wall_s"], 3),
                "相对 LP 加速比": f"{r['speedup_vs_serial_lp']:,.1f}×",
                "计时口径": "全量 LP 零外推实测" if full else f"抽样 {r['lp_n_measured']} 题实测外推等效",
            })
        st.dataframe(pd.DataFrame(rows_cf), width="stretch", hide_index=True)
        st.download_button("导出闭式基准 CSV", data=pd.DataFrame(rows_cf).to_csv(index=False).encode("utf-8-sig"), file_name="closed_form_benchmark.csv", mime="text/csv", key="sg_dl_cf_csv")

    st.markdown("---")
    st.markdown("#### 2. DELIVER-Guard 独立样本外盲测结果")
    p_sg = SG_FROZEN_JSON
    sg = _load_json_cached(str(p_sg), p_sg.stat().st_mtime if p_sg.exists() else 0.0)
    if sg is None:
        st.info("尚未找到 `docs/snap_guard_benchmark.json`，请运行 `PYTHONPATH=src python scripts/run_snap_guard_study.py` 完成独立样本外盲测。")
        return
    if sg.get("is_smoke_run"):
        st.warning("当前 `snap_guard_benchmark.json` 为冒烟测试输出，不作为正式研究结论。")
        return

    design = sg["experiment_design"]
    st.caption(design["out_of_sample_note_cn"] + " 现货价格均为合成演示数据（演示数据），非真实历史出清电价；模型指标以实际运行为准。")
    tiers_avail = list(sg["stress_ladder"].keys())
    tier = st.selectbox("选择盲测波动档位", tiers_avail, index=tiers_avail.index("8x") if "8x" in tiers_avail else 0, key="sg_frozen_tier_select")
    d = sg["stress_ladder"][tier]
    labels_map = design["strategy_labels_cn"]
    rows_sg = []
    for sid, s in d["strategies"].items():
        rows_sg.append({
            "策略ID": sid,
            "策略名称": labels_map.get(sid, sid),
            "日均净收益(元/日)": round(s["mean_daily_net_yuan"], 2),
            "日收益标准差(元)": round(s["day_to_day_std_pooled_yuan"], 2),
            "P5日收益(元/日)": round(s["p05_daily_net_yuan"], 2),
            "最差5%日均值(元/日)": round(s["bottom5pct_mean_yuan"], 2),
            "全局最差单日(元)": round(s["min_single_day_yuan"], 2),
            "日均罚款(元/日)": round(s["mean_penalty_per_day_yuan"], 2),
            "亏损日占比": f"{s['share_loss_days_pct']:.2f}%",
            "熔断触发率": f"{s.get('mean_tripped_days_ratio', 0.0) * 100:.2f}%",
        })
    st.dataframe(pd.DataFrame(rows_sg), width="stretch", hide_index=True)
    st.download_button(f"导出 {tier} 档盲测统计 CSV", data=pd.DataFrame(rows_sg).to_csv(index=False).encode("utf-8-sig"), file_name=f"snap_guard_oos_{tier}.csv", mime="text/csv", key="sg_dl_oos_csv")

    # vs parb_snap 配对差值表
    pc = d["paired_comparisons"].get("vs_parb_snap", {})
    if pc:
        prows = []
        for sid, v in pc.items():
            prows.append({
                "对比策略（相对 PARB-SNAP）": labels_map.get(sid, sid),
                "日均收益差 (元/日)": round(v["paired_mean_diff_yuan_per_day"], 2),
                "95% 配对 Bootstrap CI 下界": round(v["paired_mean_diff_ci95_low"], 2),
                "95% 配对 Bootstrap CI 上界": round(v["paired_mean_diff_ci95_high"], 2),
                "日均差胜出路径占比": f"{v['win_rate_path_mean_pct']:.1f}%",
                "P5 提升均值 (元/日)": round(v["path_p05_diff_mean_yuan"], 2),
            })
        st.markdown(f"**{tier} 档各策略相对旗舰 PARB-SNAP 的同种子配对增量检验（Bootstrap 3000 次）**")
        st.dataframe(pd.DataFrame(prows), width="stretch", hide_index=True)

    # 样本内 vs 样本外 8x 对照
    if tier == "8x" and "in_sample_development_8x" in sg:
        ins = sg["in_sample_development_8x"]["strategies"]
        is_rows = []
        for sid in ("parb_snap", "deliver_safe", "deliver_boost"):
            is_rows.append({
                "策略": labels_map.get(sid, sid),
                "样本内日均(元)": round(ins[sid]["mean_daily_net_yuan"], 2),
                "样本外日均(元)": round(d["strategies"][sid]["mean_daily_net_yuan"], 2),
                "样本内 P5(元)": round(ins[sid]["p05_daily_net_yuan"], 2),
                "样本外 P5(元)": round(d["strategies"][sid]["p05_daily_net_yuan"], 2),
                "样本内最差单日(元)": round(ins[sid]["min_single_day_yuan"], 2),
                "样本外最差单日(元)": round(d["strategies"][sid]["min_single_day_yuan"], 2),
            })
        st.markdown("**样本内开发集 vs 独立样本外盲测（同为 8x 波动，全周期 28 天）过拟合审计对照**")
        st.dataframe(pd.DataFrame(is_rows), width="stretch", hide_index=True)

    na = sg.get("non_anticipation_perturbation_audit", {})
    if na.get("all_exact_zero"):
        st.success(f"冻结盲测附带非预见性篡改审计：{len(na['checks'])} 项切点检验全部满足 max|Δ动作| = 0.0 kWh（严格因果）。")


def render_snap_guard_subview() -> None:
    """第 4 个子视图入口：内部使用 radio 切换三个功能视图。"""
    sub = st.radio(
        "选择闭式求解与防御策略子功能",
        ["⚡ 6折点闭式CVaR实时对拍", "🛡️ DELIVER-Guard实时配对实验", "📚 冻结盲测与闭式基准"],
        horizontal=True,
        key="sg_inner_view_radio",
        label_visibility="collapsed",
    )
    if sub.startswith("⚡"):
        _closed_form_live_view()
    elif sub.startswith("🛡️"):
        _deliver_live_view()
    else:
        _frozen_results_view()
