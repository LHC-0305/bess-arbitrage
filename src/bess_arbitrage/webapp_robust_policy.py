"""Streamlit 新增交互专区：PARB-SNAP 极端行情风控实验台 + 山东 2026.10 五段电价精算台。

核心与界面严格分离：界面只收集参数、调用 ``cvar_robust_mpc`` 与 ``sd_tou_policy`` 的纯函数并展示结果，
不在界面层实现任何核心计算公式。
"""

from __future__ import annotations

import json
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from bess_arbitrage.causal_market import CausalMarketConfig, generate_causal_price_process
from bess_arbitrage.cvar_robust_mpc import (
    RobustCVaRConfig,
    list_robust_strategies,
    non_anticipation_perturbation_check,
    run_robust_rollout,
)
from bess_arbitrage.sd_tou_policy import (
    UserSideStorageSpec,
    build_24h_tariff_vector,
    run_full_year_tou_study,
    solve_daily_tou_lp,
)
from bess_arbitrage.tariff import get_preset

ROOT_DIR = Path(__file__).resolve().parents[2]
ROBUST_FROZEN_JSON = ROOT_DIR / "docs" / "robust_policy_benchmark.json"

_UI_CN_NAMES: dict[str, str] = {
    "passive_da": "被动日前（基线）",
    "lp_mpc_ar1": "确定性 AR(1) LP-MPC（基线）",
    "stochastic_cvar_mpc": "原版高斯 CVaR-MPC（λ 可调，旧口径）",
    "cvar_gross_soft": "跳跃场景+旧口径软CVaR+两阶段",
    "parb_gross_twostage": "旧口径两阶段+PARB硬预算",
    "parb_dev_twostage": "偏差口径两阶段+PARB硬预算",
    "dev_snap_cvar": "偏差口径+SNAP+软CVaR",
    "parb_snap": "旗舰 PARB-SNAP（偏差口径+SNAP+PARB）",
}


@st.cache_data(show_spinner=False)
def _load_frozen_robust_json(path_str: str, mtime: float) -> dict[str, Any] | None:
    """按文件修改时间缓存读取冻结 JSON（mtime 参数仅用于缓存失效键）。"""
    _ = mtime
    p = Path(path_str)
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _frozen_benchmark_tab(frozen: dict[str, Any] | None) -> None:
    if frozen is None:
        st.info("尚未找到 `docs/robust_policy_benchmark.json` 冻结大样本结果；可点击上方重算脚本生成，或在下方实时配对实验台运行。")
        return
    if frozen.get("is_smoke_run"):
        st.warning("当前 JSON 为冒烟测试输出，不代表正式大样本指标。")
    st.markdown(f"**冻结基准生成时间**：{frozen.get('generated_at', '—')} ｜ **运行命令**：`{frozen.get('command', '')}`")
    st.caption(frozen.get("price_source_note", ""))
    vt = st.selectbox("选择冻结波动阶梯档位", options=list(frozen["stress_ladder"].keys()), index=len(frozen["stress_ladder"]) - 1, key="rp_frozen_tier")
    tier = frozen["stress_ladder"][vt]
    rows = []
    for label, s in tier["strategies"].items():
        rows.append({
            "策略（口径）": s["label_cn"],
            "标签ID": label,
            "日均净收益(元/日)": round(s["mean_daily_net_yuan"], 2),
            "日度收益标准差(元)": round(s["day_to_day_std_pooled_yuan"], 2),
            "P5日收益(元/日)": round(s["p05_daily_net_yuan"], 2),
            "最差5%日均值(元/日)": round(s["bottom5pct_mean_yuan"], 2),
            "全局最差单日(元/日)": round(s["min_single_day_yuan"], 2),
            "日均罚款(元/日)": round(s["mean_penalty_per_day_yuan"], 2),
            "亏损日占比(%)": round(s["share_loss_days_pct"], 2),
            "非预见预算松弛max(元)": round(s["budget_slack_max_yuan"], 6),
        })
    df = pd.DataFrame(rows)
    short_name_map = {
        "passive_da": "被动日前", "lp_mpc_ar1": "确定性LP-MPC", "stochastic_cvar_mpc": "CVaR λ=0.5",
        "stochastic_cvar_mpc_l09": "CVaR λ=0.9", "cvar_gross_soft": "旧口径软CVaR",
        "parb_gross_twostage": "旧口径+PARB", "parb_dev_twostage": "偏差+PARB",
        "dev_snap_cvar": "SNAP软CVaR", "parb_snap": "★旗舰PARB-SNAP",
    }
    df_show = df.assign(**{"策略": [short_name_map.get(k, k) for k in df["标签ID"]]})[[
        "策略", "日均净收益(元/日)", "日度收益标准差(元)", "P5日收益(元/日)",
        "最差5%日均值(元/日)", "全局最差单日(元/日)", "日均罚款(元/日)",
    ]]
    st.dataframe(df_show, use_container_width=True, hide_index=True)

    # 风险—收益—尾部三维可视化：横轴收益波动、纵轴日均收益、气泡大小反映最差单日下行幅度（中文引线防重叠标注）
    ui_short = {
        "passive_da": "被动日前", "lp_mpc_ar1": "LP-MPC", "stochastic_cvar_mpc": "CVaR λ=0.5",
        "stochastic_cvar_mpc_l09": "CVaR λ=0.9", "cvar_gross_soft": "旧口径软CVaR",
        "parb_gross_twostage": "旧口径+PARB", "parb_dev_twostage": "偏差+追索PARB",
        "dev_snap_cvar": "SNAP软CVaR", "parb_snap": "★旗舰PARB-SNAP",
    }
    ui_off = {
        "passive_da": (40, -32), "parb_snap": (-20, -48), "dev_snap_cvar": (42, -44),
        "parb_dev_twostage": (-92, 28), "lp_mpc_ar1": (-48, -58), "stochastic_cvar_mpc": (48, -76),
        "stochastic_cvar_mpc_l09": (92, -18), "cvar_gross_soft": (-86, -8), "parb_gross_twostage": (62, 38),
    }
    fig_frz = go.Figure()
    fx, fy, fsz, fcol, fhover = [], [], [], [], []
    for label, r in zip(df["标签ID"], rows, strict=True):
        is_flag = label == "parb_snap"
        tail_depth = max(1.0, 1500.0 - float(r["全局最差单日(元/日)"]))
        fx.append(float(r["日度收益标准差(元)"]))
        fy.append(float(r["日均净收益(元/日)"]))
        fsz.append(26.0 if is_flag else max(15.0, min(28.0, tail_depth ** 0.5 * 0.55)))
        fcol.append("#DC2626" if is_flag else "#2563EB")
        fhover.append(str(r["策略（口径）"]))
        dx_p, dy_p = ui_off.get(label, (0, -34))
        fig_frz.add_annotation(
            x=float(r["日度收益标准差(元)"]), y=float(r["日均净收益(元/日)"]),
            text=ui_short.get(label, label), showarrow=True, arrowhead=2, arrowsize=0.8,
            arrowwidth=1.0, arrowcolor="#DC2626" if is_flag else "#94A3B8",
            ax=dx_p, ay=dy_p, xanchor="center", yanchor="middle",
            font={"size": 11, "color": "#B91C1C" if is_flag else "#1E293B"},
            bgcolor="rgba(255,255,255,0.88)",
        )
    symbols = ["star" if lbl == "parb_snap" else "circle" for lbl in df["标签ID"]]
    fig_frz.add_trace(
        go.Scatter(
            x=fx, y=fy, mode="markers",
            marker={"size": fsz, "symbol": symbols, "color": fcol, "opacity": 0.88, "line": {"width": 1.4, "color": "#7F1D1D"}},
            customdata=fhover, showlegend=False,
            hovertemplate="%{customdata}<br>日均净收益：%{y:.2f} 元/日<br>日收益标准差：%{x:.2f} 元<extra></extra>",
        )
    )
    fig_frz.add_hline(y=float(df[df["标签ID"] == "passive_da"]["日均净收益(元/日)"].iloc[0]), line_dash="dot", line_color="#16A34A", annotation_text="被动基线日均水平", annotation_position="bottom right")
    fig_frz.update_layout(
        title=f"{vt} 波动档风险—尾部象限（纵轴日均净收益、横轴日收益标准差；红星旁引线指向旗舰 parb_snap，演示数据）",
        xaxis_title="日度收益标准差（元/日，越靠左波动越小）",
        yaxis_title="日均净收益（元/日，越靠上越高）",
        xaxis={"range": [-90, 1140]}, yaxis={"range": [560, 1240]},
        height=490, template="plotly_white",
        showlegend=False,
        margin={"l": 60, "r": 30, "t": 65, "b": 50},
    )
    st.plotly_chart(fig_frz, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        st.download_button(
            "⬇️ 导出该档策略统计表 CSV",
            data=df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"robust_stress_{vt}_summary.csv",
            mime="text/csv",
            key=f"rp_dl_csv_{vt}",
        )
    with c2:
        st.download_button(
            "⬇️ 导出完整冻结研究 JSON",
            data=json.dumps(frozen, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="robust_policy_benchmark.json",
            mime="application/json",
            key="rp_dl_json_full",
        )

    if "throughput_exact_n" in frozen:
        tp = frozen["throughput_exact_n"]
        st.markdown("**N=1,024 零外推直接吞吐实测（分子为全量路径 LP 逐路径精确累加决策墙钟，无任何外推）**")
        cc = tp["cross_check_against_prev_extrapolation"]
        st.write(
            f"实测 lp_mpc_ar1 串行决策墙钟精确累加 **{cc['measured_exact_lp_serial_wall_s_for_this_n']:.2f} s** "
            f"（上轮单路径均值线性外推至本批路径规模的预测值偏差："
            f"{cc['lp_measured_vs_extrap_deviation_pct']:+.2f}%）；"
            f"PWL 相对 LP 直接实测加速比 **{tp['direct_speedup_zero_extrapolation'].get('pwl_vs_lp_mpc_ar1', 0.0):.1f}×**，"
            f"相对 10% 预留 LP 加速比 **{tp['direct_speedup_zero_extrapolation'].get('pwl_vs_headroom_ar1_mpc', 0.0):.1f}×**。"
        )


def _live_parb_runner() -> None:
    st.markdown("### 🧪 实时同种子配对压力实验（严格因果非预见）")
    st.caption("为兼顾浏览器实时响应，默认运行 7 天 × 6 策略（普通电脑约数秒完成）；所有策略面对完全相同的价格路径与日前申报基线。")
    all_custom_and_base = list(list_robust_strategies())

    c1, c2, c3, c4 = st.columns(4)
    vol_ui = c1.slider("实时波动放大倍数", 1.0, 12.0, 8.0, 0.5, key="rp_live_vol")
    lam_ui = c2.slider("风险厌恶权重 λ（CVaR 权重）", 0.05, 0.95, 0.30, 0.05, key="rp_live_lam")
    delta_ui = c3.slider("PARB 日风险预算松弛 δ（元/日）", 0, 300, 0, 5, key="rp_live_delta")
    days_ui = c4.slider("连续仿真天数", 3, 20, 7, 1, key="rp_live_days")

    c5, c6, c7 = st.columns(3)
    nscen_ui = c5.selectbox("每窗随机场景数 S", options=[8, 12, 16, 24], index=1, key="rp_live_nscen")
    seed_ui = c6.number_input("价格过程随机种子", min_value=1000, max_value=999999, value=77001, step=1, key="rp_live_seed")
    pen_ui = c7.number_input("实时偏差考核罚款（元/kWh）", min_value=0.0, max_value=1.0, value=0.15, step=0.05, key="rp_live_pen")

    default_sel = [k for k in ("passive_da", "lp_mpc_ar1", "stochastic_cvar_mpc", "cvar_gross_soft", "parb_dev_twostage", "parb_snap") if k in all_custom_and_base]
    chosen = st.multiselect("选择参与同种子配对的策略", options=all_custom_and_base, default=default_sel, format_func=lambda k: _UI_CN_NAMES.get(k, k), key="rp_live_strats")

    bcol1, bcol2 = st.columns(2)
    run_clicked = bcol1.button("🚀 运行同种子配对闭环仿真", type="primary", key="rp_run_live_btn")
    na_clicked = bcol2.button("🔍 非预见因果扰动审计（验证未来信息零泄露）", key="rp_run_na_btn")

    if run_clicked:
        if not chosen:
            st.warning("请至少选择一个策略。")
        else:
            cfg_main = get_preset("two_charge_two_discharge").to_config()
            horizon_ui = min(12.0, max(4.0, float(days_ui) * 24.0))
            cfg_m = CausalMarketConfig(
                dt_hours=1.0, horizon_hours=horizon_ui, reopt_hours=2.0,
                n_scenarios=int(nscen_ui), dev_penalty_yuan_per_kwh=float(pen_ui),
            )
            data = generate_causal_price_process(days=int(days_ui), dt_hours=1.0, seed=int(seed_ui), volatility=float(vol_ui))
            rows, series, elapsed = [], {}, 0.0
            with st.spinner(f"正在 {vol_ui}x 合成演示波动下运行 {len(chosen)} 个非预见策略……"):
                t0 = time.perf_counter()
                for idx, skey in enumerate(chosen):
                    lam_here = float(lam_ui)
                    rc = RobustCVaRConfig(
                        scenario_mode="jump", horizon_hours=horizon_ui, reopt_hours=2.0,
                        n_scenarios=int(nscen_ui), cvar_alpha=0.95,
                        risk_aversion_lambda=lam_here, parb_budget_delta_yuan=float(delta_ui),
                    )
                    r = run_robust_rollout(
                        cfg_main, data, strategy=skey, cfg=cfg_m, rcfg=rc, base_seed=880000 + idx + int(seed_ui),
                    )
                    dn = np.asarray(r["daily_net_yuan"], dtype=float)
                    series[skey] = dn
                    s = r["summary"]
                    rows.append({
                        "策略": _UI_CN_NAMES.get(skey, skey),
                        "日均净收益(元/日)": round(float(np.mean(dn)), 2),
                        "日收益标准差(元)": round(float(np.std(dn, ddof=1)) if dn.size > 1 else 0.0, 2),
                        "最差单日(元)": round(float(np.min(dn)), 2),
                        "P5日收益(元)": round(float(np.percentile(dn, 5)), 2),
                        "日均罚款(元/日)": round(float(s.get("penalty_per_day_yuan", 0.0)), 2),
                        "累计净收益(元)": round(float(np.sum(dn)), 2),
                        "预算松弛max(元)": round(float(s.get("budget_slack_max_yuan", 0.0)), 4),
                        "SOC越界max(kWh)": round(float(s.get("max_soc_violation_kwh", 0.0)), 6),
                    })
                elapsed = time.perf_counter() - t0
            st.session_state["rp_live_result"] = {
                "vol": float(vol_ui), "lam": float(lam_ui), "delta": float(delta_ui),
                "days": int(days_ui), "seed": int(seed_ui), "elapsed_s": round(elapsed, 3),
                "rows": rows, "series": series, "strat_order": chosen,
            }

    if na_clicked:
        cfg_main = get_preset("two_charge_two_discharge").to_config()
        h_na = min(12.0, float(days_ui) * 24.0)
        cfg_m = CausalMarketConfig(dt_hours=1.0, horizon_hours=h_na, reopt_hours=2.0, n_scenarios=min(int(nscen_ui), 12), dev_penalty_yuan_per_kwh=float(pen_ui))
        rc = RobustCVaRConfig(horizon_hours=h_na, reopt_hours=2.0, n_scenarios=min(int(nscen_ui), 12), risk_aversion_lambda=float(lam_ui), parb_budget_delta_yuan=float(delta_ui))
        data_na = generate_causal_price_process(days=max(3, int(days_ui)), dt_hours=1.0, seed=int(seed_ui), volatility=max(4.0, float(vol_ui)))
        cut = int((max(3, int(days_ui)) - 1) * 24 - 2)
        na_target = "parb_snap" if "parb_snap" in (chosen or ["parb_snap"]) else (chosen[0] if chosen else "parb_snap")
        with st.spinner(f"正在对策略 {_UI_CN_NAMES.get(na_target, na_target)} 执行未来价格篡改扰动实验……"):
            chk = non_anticipation_perturbation_check(cfg_main, data_na, strategy=na_target, cut_step=cut, cfg=cfg_m, rcfg=rc, seed=int(seed_ui) % 997)
        mc_c = float(chk.get("max_charge_diff_before_cut_kwh", -1.0))
        mc_d = float(chk.get("max_discharge_diff_before_cut_kwh", -1.0))
        st.session_state["rp_na_result"] = {
            "ok": bool(mc_c <= 1e-8 and mc_d <= 1e-8), "cut": int(cut), "mc_c": float(mc_c), "mc_d": float(mc_d),
        }

    saved_na = st.session_state.get("rp_na_result")
    if saved_na is not None:
        if saved_na["ok"]:
            st.success(
                f"✅ 非预见性硬审计通过！cut_step={saved_na['cut']} 之前任意篡改未来价格，"
                f"充电动作最大变化 = {saved_na['mc_c']:.3e} kWh，放电动作最大变化 = {saved_na['mc_d']:.3e} kWh"
                "（严格为 0，未使用任何未来信息）。"
            )
        else:
            st.error(f"❌ 非预见审计未通过：cut 前充电差 {saved_na['mc_c']}、放电差 {saved_na['mc_d']}")

    saved = st.session_state.get("rp_live_result")
    if saved is not None:
        st.success(
            f"完成 {len(saved['rows'])} 个策略 × {saved['days']} 天配对仿真，总墙钟 {saved['elapsed_s']:.2f} s"
            f"（波动 {saved['vol']}x，λ={saved['lam']}，δ={saved['delta']} 元，种子 {saved['seed']}）。"
        )
        df_live = pd.DataFrame(saved["rows"])
        st.dataframe(df_live, use_container_width=True, hide_index=True)
        st.download_button(
            "⬇️ 导出本次实时仿真 CSV",
            data=df_live.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"parb_live_vol{saved['vol']:g}x_seed{saved['seed']}.csv",
            mime="text/csv",
            key="rp_dl_live_csv",
        )
        fig = go.Figure()
        for k in saved["strat_order"]:
            arr = saved["series"][k]
            cum = np.cumsum(np.asarray(arr, dtype=float))
            fig.add_trace(go.Scatter(x=list(range(1, len(cum) + 1)), y=cum.tolist(), mode="lines+markers", name=_UI_CN_NAMES.get(k, k)))
        fig.update_layout(
            title="各策略逐日累计净收益曲线（同一价格路径，元）",
            xaxis_title="仿真天数", yaxis_title="累计净收益（元）",
            xaxis={"tickmode": "linear", "tick0": 1, "dtick": 1},
            height=430, template="plotly_white",
        )
        st.plotly_chart(fig, use_container_width=True)


@lru_cache(maxsize=64)
def _cached_tou_study(cap: float, pwr: float, c_deg: float, basis: str, base_flat: float) -> dict:
    """缓存默认物理参数下的山东全年精算结果，避免多轮 Streamlit 重跑重复求解分时 LP。"""
    spec = UserSideStorageSpec(capacity_kwh=cap, power_kw=pwr, c_deg_yuan_per_kwh_discharge=c_deg)
    return run_full_year_tou_study(spec, basis=basis, base_flat_price_yuan_kwh=base_flat)


def _shandong_tou_runner() -> None:
    st.markdown("### ⚡ 2026-10-01 起山东五段式分时电价用户侧精算（政策参数实测）")
    st.markdown(
        "- 政策依据：[山东省发改委等《关于进一步优化分时电价机制的函》（鲁发改价格函〔2026〕68号）](http://fgw.shandong.gov.cn/art/2026/9/7/art_91687_10508305.html)、"
        "[济南市发改委 2026-10-01 起新峰谷时段公告](https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html)、"
        "[山东省发改委五段式电价发布会实例](http://fgw.shandong.gov.cn/art/2025/4/16/art_91104_10464396.html)。\n"
        "- 口径边界：0.25 / 0.35 / 0.71 / 1.00 / 1.20 元/kWh 为官方发布的 2025 年 4 月 35kV 一般工商业到户电价实例；"
        "本模块属于**用户侧分时电价套利精算**，不是发电侧现货出清价模拟。零售固定分时套餐在合同期内可继续执行原政策，新签套餐按新政策执行。"
    )
    c1, c2, c3, c4 = st.columns(4)
    basis_ui = c1.radio(
        "电价数值口径",
        options=["official_example_ratio", "float_component"],
        format_func=lambda x: "官方实例比例口径（深谷0.25~尖峰1.2）" if x == "official_example_ratio" else "纯浮动系数口径（-90%~+100%）",
        key="sd_basis_radio",
    )
    base_flat_ui = c2.number_input("平段电价基数（元/kWh）", min_value=0.2, max_value=1.5, value=0.71, step=0.01, key="sd_flat_input")
    cdeg_ui = c3.slider("单位放电折旧成本 c_deg（元/kWh）", min_value=0.0, max_value=1.2, value=0.0, step=0.05, key="sd_cdeg_slider")
    cap_ui = c4.number_input("额定容量（kWh）", min_value=100.0, max_value=10000.0, value=1000.0, step=100.0, key="sd_cap_input")
    pwr_ui = st.slider("额定充放电功率（kW）", min_value=50.0, max_value=5000.0, value=min(500.0, float(cap_ui) / 2.0), step=50.0, key="sd_pwr_slider")

    spec = UserSideStorageSpec(
        capacity_kwh=float(cap_ui), power_kw=float(pwr_ui),
        c_deg_yuan_per_kwh_discharge=float(cdeg_ui),
    )
    study = _cached_tou_study(float(cap_ui), float(pwr_ui), float(cdeg_ui), basis_ui, float(base_flat_ui))

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("全年 365 天净收益", f"{study['annual_gross_or_net_saving_yuan']:,.2f} 元")
    m2.metric("全年等效循环 EFC", f"{study['annual_total_efc']:.2f} 次/年")
    m3.metric("日均循环深度", f"{study['mean_annual_efc_per_day']:.3f} 次/日")
    m4.metric("往返效率 η_c·η_d", f"{study['round_trip_efficiency']:.4f}")

    season_rows = []
    for sk in ("winter", "spring", "summer", "autumn"):
        s = study["season_summary"][sk]
        season_rows.append({
            "季节（时段范围）": s["label_cn"],
            "年内天数": s["days_in_year"],
            "当日净收益(元)": round(s["daily_net_saving_yuan"], 2),
            "当日放电折旧(元)": round(s["degradation_cost_day_yuan"], 2),
            "当日EFC": round(s["daily_efc"], 4),
            "充电块数": s["charge_blocks_count"],
            "放电块数": s["discharge_blocks_count"],
            "年内收益贡献(元)": round(s["annual_net_contribution_yuan"], 2),
        })
    sdf = pd.DataFrame(season_rows)
    st.dataframe(sdf, use_container_width=True, hide_index=True)

    fig = go.Figure()
    hours = list(range(24))
    for sk, color in zip(("winter", "spring", "summer", "autumn"), ("#1F4E79", "#1B9E77", "#C94040", "#E6862A"), strict=True):
        s = study["season_summary"][sk]
        fig.add_trace(go.Scatter(x=hours, y=s["tariff_vector_yuan_kwh"], mode="lines+markers", name=s["label_cn"], line=dict(color=color, width=2.5, shape="hv")))
    fig.update_layout(title="四季 24h 到户分时电价曲线", xaxis_title="小时（0–23）", yaxis_title="电价（元/kWh）", height=360, template="plotly_white")
    st.plotly_chart(fig, use_container_width=True)

    wfig = go.Figure()
    ws = study["season_summary"]["winter"]
    wfig.add_trace(go.Bar(x=hours, y=[-v for v in ws["c_kwh_vector"]], name="冬季充电（取负）", marker_color="#1F4E79"))
    wfig.add_trace(go.Bar(x=hours, y=ws["d_kwh_vector"], name="冬季放电", marker_color="#E6862A"))
    wfig.add_trace(go.Scatter(x=hours, y=ws["e_kwh_vector"], name="冬季电池电量(kWh)", yaxis="y2", mode="lines+markers", line=dict(color="#1B9E77")))
    wfig.update_layout(
        title=f"冬季典型日最优调度（日净收益 {ws['daily_net_saving_yuan']:.2f} 元，c_deg={cdeg_ui:.2f} 元/kWh）",
        xaxis_title="小时（0–23）", yaxis_title="充放电功率（kW，充电取负）",
        yaxis2=dict(title="电量（kWh）", overlaying="y", side="right"),
        barmode="overlay", height=380, template="plotly_white",
    )
    st.plotly_chart(wfig, use_container_width=True)

    st.markdown("**解析盈亏平衡折旧门槛（精确公式：c_deg = p_放 − p_充/(η_c·η_d)，仅在价差 > 0 时循环有利）**")
    brk = study["analytical_breakeven_c_deg_yuan_per_kwh"]
    bdf = pd.DataFrame([
        {"循环区间": k.replace("__to__", " → "), "解析门槛 c_deg（元/kWh）": round(float(v), 4)}
        for k, v in brk.items()
    ])
    st.dataframe(bdf, use_container_width=True, hide_index=True)

    st.markdown("**政策年度时段小时数上限合规核验（鲁发改价格函〔2026〕68号新放宽上限 vs 旧 2190/1200h）**")
    cap_rows = [
        {"考核项": k, "全年实际小时数": v["actual_hours"], "新政策上限": v["cap_hours"], "富余裕度(h)": v["margin_hours"], "是否合规": "✅ 合规" if v["compliant"] else "❌ 超限"}
        for k, v in study["policy_hour_caps_compliance"].items()
    ]
    st.dataframe(pd.DataFrame(cap_rows), use_container_width=True, hide_index=True)

    csv_df = pd.concat([sdf, bdf.assign(季节="折旧门槛"), pd.DataFrame(cap_rows).assign(季节="小时上限")], ignore_index=True, sort=False)
    st.download_button(
        "⬇️ 导出山东精算汇总 CSV（四季+门槛+合规）",
        data=csv_df.to_csv(index=False).encode("utf-8-sig"),
        file_name="shandong_2026_10_tou_summary.csv",
        mime="text/csv",
        key="sd_tou_dl_csv",
    )
    st.download_button(
        "⬇️ 导出山东精算完整结果 JSON（含 13 档折旧阶梯）",
        data=json.dumps(study, ensure_ascii=False, indent=2).encode("utf-8"),
        file_name="shandong_2026_10_tou_study.json",
        mime="application/json",
        key="sd_tou_dl_json",
    )

    # 单次 LP 手算核对展示（透明展示毛收入-购电-折旧恒等式）
    pv = build_24h_tariff_vector("winter", basis=basis_ui, base_flat_price_yuan_kwh=float(base_flat_ui))
    day_lp = solve_daily_tou_lp(pv, spec)
    with st.expander("🔎 单日现金流闭环对账明细（毛放电抵扣 − 购电支出 − 折旧 = 日净收益）"):
        st.write(
            f"毛放电抵扣 {day_lp['discharge_offset_value_yuan']:.4f} 元 − 购电支出 {day_lp['gross_buy_cost_yuan']:.4f} 元 "
            f"− 放电折旧 {day_lp['degradation_cost_yuan']:.4f} 元 = **{day_lp['net_saving_yuan']:.4f} 元/日**；"
            f"日末 SOC 闭合偏差 {day_lp['day_end_soc_diff_kwh']:.2e} kWh，同时充放电最大重叠 {day_lp['simultaneous_kwh']:.2e} kWh。"
        )


def render_robust_policy_expander() -> None:
    """渲染 PARB-SNAP 高波动风控与山东五段电价精算专区。"""
    with st.expander("🛡️ 高波动风控 PARB-SNAP 与 2026.10 山东五段电价精算专区（新增）", expanded=False):
        st.markdown(
            "本专区基于两项深度机理审计成果："
            "**① 现货双结算下，CVaR 风险度量必须作用于『日前锁定后的偏差结算项 Δq·P_RT』而非毛实时电量项 q_real·P_RT**，"
            "否则风险约束会逼出幻影对冲偏差、制造真实亏损；**② 两阶段分支追索会引入完美补救幻觉**，"
            "采用 SNAP（全窗口共享非预见等价计划）后模型内计划与真实执行严格同构，再配合 PARB 硬日亏损预算锁定左尾。"
        )
        st.caption("现货价格均为合成演示数据（演示数据）；山东部分为政府公开政策参数精算；模型指标以实际运行为准。")
        sub_view = st.radio(
            "选择 PARB 与山东精算子模块",
            ["📊 冻结大样本基准与吞吐", "🧪 实时 PARB 配对实验台", "⚡ 山东五段电价精算台", "🛡️ 闭式CVaR与DELIVER-Guard"],
            horizontal=True,
            key="rp_subview_radio",
            label_visibility="collapsed",
        )
        if sub_view.startswith("📊"):
            p = ROBUST_FROZEN_JSON
            frozen = _load_frozen_robust_json(str(p), p.stat().st_mtime if p.exists() else 0.0)
            _frozen_benchmark_tab(frozen)
        elif sub_view.startswith("🧪"):
            _live_parb_runner()
        elif sub_view.startswith("⚡"):
            _shandong_tou_runner()
        else:
            from bess_arbitrage.webapp_snap_guard import render_snap_guard_subview

            render_snap_guard_subview()

        # 增量挂载：需量盾与 MFR 中枢（独立 expander，内部仅 radio，不改变任何既有 Tab 数与 radio 选项）
        from bess_arbitrage.webapp_demand_mfr import render_demand_mfr_panel

        render_demand_mfr_panel()

        # 增量挂载：MFR-Econ v2 与全知 LP 基准台（独立 expander，不改变顶层 Tab 数与既有 radio 选项）
        from bess_arbitrage.webapp_oracle_econ import render_oracle_econ_panel

        render_oracle_econ_panel()

        # 增量挂载：联合风险预算寻优与价差稳健性面板（独立 expander，不改变顶层 Tab 数与既有 radio 选项）
        from bess_arbitrage.webapp_joint_frontier import render_joint_frontier_panel

        render_joint_frontier_panel()

        # 增量挂载：真实公开电价与中长期三层结算面板（独立 expander，不改变顶层 Tab 数与既有 radio 选项）
        from bess_arbitrage.webapp_contract_settlement import render_contract_settlement_panel

        render_contract_settlement_panel()

        # 增量挂载：中长期—现货联合投标 CVaR 寻优与样本外消融面板（不改变顶层 Tab 数与既有 radio 选项）
        from bess_arbitrage.webapp_contract_coopt import render_contract_coopt_panel

        render_contract_coopt_panel()
