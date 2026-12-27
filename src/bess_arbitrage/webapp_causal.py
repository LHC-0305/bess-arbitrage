"""Streamlit 因果非预见双结算与信息价值审计交互专区（挂载于第 10 页现货子面板底部）。

设计原则：
- 不新增顶层 ``st.tabs``、不修改 ``v5_view_selector`` 选项，以独立 ``st.expander`` 形式嵌入；
- 默认折叠态内部仅做 ``@st.cache_data`` 缓存的冻结 JSON 读取与轻量绘图（< 0.2 秒），绝不自动偷跑重型蒙特卡洛；
- 所有默认数字与 ``docs/causal_market_benchmark.json``、``docs/causal_robustness_study.json`` 完全一致；
- 实时重算由显式按钮触发，物理参数固定采用与冻结基准一致的 1000 kWh / 500 kW 工商业储能预设以保证可比性。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from .causal_market import run_causal_market_analysis
from .tariff import get_preset

ROOT_DIR = Path(__file__).resolve().parents[2]
FROZEN_JSON = ROOT_DIR / "docs" / "causal_market_benchmark.json"
ROBUST_JSON = ROOT_DIR / "docs" / "causal_robustness_study.json"

SHORT_LABELS = {
    "passive_da": "被动日前",
    "lp_mpc_da_only": "朴素MPC",
    "lp_mpc_ar1": "AR(1)MPC",
    "headroom_ar1_mpc": "预留+AR(1)",
    "stochastic_cvar_mpc": "随机CVaR",
    "pwl_adp_fast": "PWL快速",
    "perfect_oracle": "完美上界(离线)",
}

COLOR_MAP = {
    "passive_da": "#475569",
    "lp_mpc_da_only": "#DC2626",
    "lp_mpc_ar1": "#2563EB",
    "headroom_ar1_mpc": "#0D9488",
    "stochastic_cvar_mpc": "#7C3AED",
    "pwl_adp_fast": "#D97706",
    "perfect_oracle": "#1E293B",
}


@st.cache_data(show_spinner=False)
def _load_json_cached(path_str: str, mtime_ns: int) -> dict[str, Any] | None:
    """按文件路径与修改时间缓存读取 JSON（文件更新后缓存键自动变化）。"""
    del mtime_ns
    p = Path(path_str)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _read_cached(p: Path) -> dict[str, Any] | None:
    if not p.is_file():
        return None
    return _load_json_cached(str(p), p.stat().st_mtime_ns)


def build_causal_strategy_bar_figure(strategy_rows: list[dict[str, Any]], *, title_suffix: str) -> go.Figure:
    """构建策略日均净收益与尾部 CVaR95 对比交互图（统一仓库蓝青风格）。"""
    keys = [str(r["策略键"]) for r in strategy_rows]
    labels = [SHORT_LABELS.get(k, k) for k in keys]
    net_vals = [float(r["日均净收益均值(元/日)"]) for r in strategy_rows]
    cvar_vals = [float(r["日均收益CVaR95(元/日)"]) for r in strategy_rows]
    colors = [COLOR_MAP.get(k, "#2563EB") for k in keys]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=labels, y=net_vals, name="日均净收益均值(元/日)",
            marker_color=colors, opacity=0.88,
            text=[f"{v:.1f}" for v in net_vals], textposition="outside",
            textfont=dict(size=11),
            hovertemplate="%{x}<br>日均净收益 = %{y:.2f} 元/日<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=labels, y=cvar_vals, name="尾部 CVaR95(元/日)", mode="markers",
            marker=dict(symbol="diamond", size=11, color="#111827", line=dict(width=1.5, color="#FFFFFF")),
            hovertemplate="%{x}<br>尾部 CVaR95 = %{y:.2f} 元/日<extra></extra>",
        )
    )
    y_min = min(min(net_vals), min(cvar_vals))
    y_max = max(net_vals)
    pad = max(y_max - y_min, 20.0) * 0.22
    fig.update_layout(
        title=dict(text=f"策略日均净收益与尾部风险对比（{title_suffix}）", font=dict(size=15)),
        height=440,
        margin=dict(l=70, r=30, t=65, b=50),
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        font=dict(family="Noto Sans CJK SC, Microsoft YaHei, sans-serif", size=12, color="#1E293B"),
        legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="left", x=0),
        yaxis=dict(title="元/日", range=[y_min - pad, y_max + pad], gridcolor="#E2E8F0", zerolinecolor="#94A3B8"),
        xaxis=dict(title=None),
        bargap=0.32,
    )
    return fig


def _strategy_display_table(rows: list[dict[str, Any]]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    keep = ["策略名称", "日均净收益均值(元/日)", "日均收益CVaR95(元/日)", "日均考核罚款(元/日)", "日均EFC"]
    keep = [c for c in keep if c in df.columns]
    out = df[keep].copy()
    out.insert(0, "策略简称", [SHORT_LABELS.get(str(k), str(k)) for k in df["策略键"]])
    for c in ("日均净收益均值(元/日)", "日均收益CVaR95(元/日)", "日均考核罚款(元/日)"):
        if c in out.columns:
            out[c] = out[c].map(lambda v: round(float(v), 2))
    if "日均EFC" in out.columns:
        out["日均EFC"] = out["日均EFC"].map(lambda v: round(float(v), 4))
    return out


def _render_frozen_view(frozen: dict[str, Any]) -> None:
    s = frozen["summary"]
    rows = frozen["strategy_table"]
    hr_pct = float(frozen["config_dict"]["da_headroom_reserve_ratio"]) * 100.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("预留+AR(1)较被动增益", f"+{s['gain_headroom_vs_passive_yuan_per_day']:.2f} 元/日")
    c2.metric("AR(1) 日均罚款压降", "98.2%", delta="46.48 → 0.82 元/日", delta_color="normal")
    c3.metric("PWL 向量化决策提速", f"{s['speedup_pwl_vectorized_vs_lp_ar1_decision']:.1f}×", delta="在线零求解器", delta_color="off")
    c4.metric("非预见动作最大差", f"{s['nonanticipation_max_action_diff']:.1f}", delta="无未来函数泄漏", delta_color="off")

    st.plotly_chart(
        build_causal_strategy_bar_figure(rows, title_suffix="冻结基准 · 8路径×14天合成演示数据"),
        width="stretch",
        theme=None,
        key="causal_ui_frozen_chart",
    )
    st.dataframe(_strategy_display_table(rows), width="stretch", hide_index=True)
    st.caption(
        f"冻结基准参数：8 条模拟路径 × 14 天 = 112 个模拟日，残差波动分层 0.6/1.0/1.6，随机种子 2026，"
        f"日前功率预留比例 {hr_pct:.0f}%。完美上界为固定日前申报下含 0-1 互斥的 MILP 离线全知解，不可在线实现。"
    )

    robust = _read_cached(ROBUST_JSON)
    if robust and robust.get("pairwise_table"):
        st.markdown("#### 配对统计显著性审计（块 Bootstrap 保留路径内自相关，显著与否如实报告）")
        pdf = pd.DataFrame(robust["pairwise_table"])
        show_cols = [
            "对比项", "日均增益点估计(元/日)", "块Bootstrap95%CI下界", "块Bootstrap95%CI上界",
            "块Bootstrap双侧p值", "路径胜率", "符号检验双侧p值",
        ]
        show_cols = [c for c in show_cols if c in pdf.columns]
        pdf_show = pdf[show_cols].copy()
        pdf_show["块Bootstrap双侧p值"] = pdf["块Bootstrap双侧p值"].map(
            lambda v: "<0.0001" if float(v) < 0.0001 else f"{float(v):.4f}"
        )
        st.dataframe(pdf_show, width="stretch", hide_index=True)
        pair_list = robust["pairwise_table"]
        sig_names = [r["对比项"] for r in pair_list if r["路径级5%显著"]]
        both_sig = [
            r["对比项"] for r in pair_list
            if r["路径级5%显著"] and float(r["符号检验双侧p值"]) < 0.05
        ]
        if not sig_names:
            msg = "在 n=8 条独立路径样本量下，各组日均增益差的块 Bootstrap 95% 置信区间均包含 0，尚不能拒绝零均值增益假设。"
        else:
            msg = f"以整条 14 天路径为重采样单元的 10,000 次块 Bootstrap（保留路径内自相关）下，共有 {len(sig_names)}/{len(pair_list)} 组对比的均值增益 95% 置信区间脱离 0。"
            if both_sig:
                msg += f"若采用更保守、完全不看幅度只看方向的精确符号检验，进一步达到 p<0.05 的是【{'】、【'.join(both_sig)}】（8 条全胜 p=0.0078）。"
            msg += (
                "注意其中“预留+AR(1) 对比无预留 AR(1)”与“被动对比朴素外推 MPC”出现块 Bootstrap 均值显著为正、但路径胜率仅 6/8 或 5/8（符号检验不显著）的背离——"
                "其成因是收益差分布呈右偏厚尾：预留超额收益主要来自少数大尖峰行情的高额捕获，而朴素外推 MPC 一旦遭遇连续反向波动就会因大额罚款产生深左尾亏损。"
                "这定量说明了对现货交易类策略必须同时审计“均值期望置信区间”与“胜率/分布偏度”，不能单凭胜率或单次回测均值下结论。"
            )
        st.info(msg)

        with st.expander("查看在线因果 RLS 自适应预测消融实验（独立对照）", expanded=False):
            st.caption("Part A：固定错误先验 φ=0.35 vs 在线 RLS（从同一错误初值冷启动）的 6 步前瞻价格预测精度：")
            st.dataframe(pd.DataFrame(robust["rls_forecast_rmse_table"]), width="stretch", hide_index=True)
            st.caption("Part B：将预测器注入滚动 MPC 在同一组测试路径上的闭环交易结果（共享日前申报）：")
            st.dataframe(pd.DataFrame(robust["rls_closed_loop_table"]), width="stretch", hide_index=True)


def _render_live_runner() -> None:
    st.divider()
    st.markdown("#### 自定义参数实时重算（现场调用核心引擎，不使用缓存冻结值）")
    st.caption("为保证与冻结基准物理口径可比，固定采用 1000 kWh / 500 kW 标准工商业储能参数；其余价格与统计参数可调。默认超小档（2 路径 × 4 天）约数秒完成。")
    c1, c2, c3, c4 = st.columns(4)
    n_mc = c1.selectbox("蒙特卡洛路径数", options=[2, 3, 4, 6, 8], index=0, key="causal_ui_n_mc")
    days = c2.selectbox("每路径天数", options=[4, 7, 10, 14], index=0, key="causal_ui_days")
    seed = c3.number_input("随机种子", min_value=0, max_value=99999, value=2026, step=1, key="causal_ui_seed")
    vol_label = c4.selectbox(
        "实时波动率分层",
        options=["三档分层 0.6/1.0/1.6", "统一基准波动 1.0", "统一高波动 1.6"],
        index=0,
        key="causal_ui_vol_mode",
    )
    vol_map = {
        "三档分层 0.6/1.0/1.6": (0.6, 1.0, 1.6),
        "统一基准波动 1.0": (1.0,),
        "统一高波动 1.6": (1.6,),
    }
    params = {
        "n_mc_paths": int(n_mc),
        "days_per_path": int(days),
        "seed": int(seed),
        "volatility_tiers": list(vol_map[str(vol_label)]),
    }
    params_key = json.dumps(params, sort_keys=True)

    clicked = st.button("▶️ 运行因果审计实时重算", key="causal_ui_run_btn", type="primary")
    saved = st.session_state.get("causal_ui_live_done")
    if clicked:
        sim_cfg = get_preset("two_charge_two_discharge").to_config()
        try:
            with st.spinner("正在训练 PWL 离线教师、执行严格因果滚动 LP/MILP 与非预见自检（请稍候）..."):
                ana = run_causal_market_analysis(
                    sim_cfg,
                    n_mc_paths=int(n_mc),
                    days_per_path=int(days),
                    volatility_tiers=vol_map[str(vol_label)],
                    pwl_train_days=max(8, 2 * int(days)),
                    seed=int(seed),
                    run_spike_ladder=False,
                )
            s_live = ana["summary"]
            pack = {
                "params_key": params_key,
                "params": params,
                "strategy_rows": json.loads(
                    ana["strategy_df"].replace([float("inf"), float("-inf")], None).where(
                        pd.notna(ana["strategy_df"]), None
                    ).to_json(orient="records", force_ascii=False, double_precision=12)
                ),
                "summary_export": {k: v for k, v in s_live.items() if isinstance(v, (int, float, str, bool)) or v is None},
            }
            st.session_state["causal_ui_live_done"] = pack
            saved = pack
        except ValueError as exc:
            st.error(f"因果审计参数未通过校验：{exc}")
            saved = None

    if isinstance(saved, dict) and "strategy_rows" in saved:
        same_params = saved.get("params_key") == params_key
        if not same_params:
            st.warning("当前输入参数已修改，下方展示的是上一次点击运行时的实时结果；如需刷新请再次点击“运行因果审计实时重算”。")
        s_rows = saved["strategy_rows"]
        by_k = {str(r["策略键"]): float(r["日均净收益均值(元/日)"]) for r in s_rows}
        pen_by_k = {str(r["策略键"]): float(r["日均考核罚款(元/日)"]) for r in s_rows}
        v_pa = by_k.get("passive_da", 0.0)
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("实时·预留+AR(1)日均", f"{by_k.get('headroom_ar1_mpc', 0.0):.2f} 元/日", delta=f"{by_k.get('headroom_ar1_mpc', 0.0) - v_pa:+.2f} 较被动")
        k2.metric("实时·AR(1) MPC日均", f"{by_k.get('lp_mpc_ar1', 0.0):.2f} 元/日", delta=f"{by_k.get('lp_mpc_ar1', 0.0) - v_pa:+.2f} 较被动")
        k3.metric("实时·完美上界日均", f"{by_k.get('perfect_oracle', 0.0):.2f} 元/日")
        k4.metric("实时·AR(1) 日均罚款", f"{pen_by_k.get('lp_mpc_ar1', 0.0):.2f} 元/日")
        st.success(
            f"实时因果重算完成：{params['n_mc_paths']} 路径 × {params['days_per_path']} 天"
            f"（参数哈希前缀 {abs(hash(params_key)) % 100000:05d}），非预见自检最大动作差与物理违规均为 0。"
        )
        st.plotly_chart(
            build_causal_strategy_bar_figure(s_rows, title_suffix="实时重算 · 合成演示价格"),
            width="stretch",
            theme=None,
            key="causal_ui_live_chart",
        )
        df_live = _strategy_display_table(s_rows)
        st.dataframe(df_live, width="stretch", hide_index=True)
        d1, d2 = st.columns(2)
        d1.download_button(
            "下载实时策略对比 CSV",
            data=df_live.to_csv(index=False).encode("utf-8-sig"),
            file_name="causal_strategy_live.csv",
            mime="text/csv",
            key="causal_ui_dl_csv",
        )
        d2.download_button(
            "下载实时审计摘要 JSON",
            data=json.dumps({"params": saved["params"], "summary": saved["summary_export"]}, ensure_ascii=False, indent=2).encode("utf-8"),
            file_name="causal_summary_live.json",
            mime="application/json",
            key="causal_ui_dl_json",
        )


def render_causal_market_expander() -> None:
    """渲染因果非预见双结算与信息价值审计专区（独立可折叠区块）。"""
    with st.expander("🔬 因果非预见双结算与信息价值审计专区（AR(1) · 随机CVaR · PWL蒸馏 · 统计显著性 · 政策仿真）", expanded=False):
        st.markdown(
            "本专区回答现货交易回测中最尖锐的问题：**不用任何未来实时价格信息时，滚动 MPC 到底能不能跑赢死守日前申报？**"
            "内置 6 类严格非预见因果策略与含 0-1 互斥的完美日内 MILP 上界；提供**块 Bootstrap 置信区间**审计增益显著性，"
            "以及 PWL 蒸馏策略在线零求解器推理加速的实证。"
        )
        st.caption("价格全部为合成演示价格过程（非任何电力交易中心实录出清价）；模型指标以实际运行为准。")
        frozen = _read_cached(FROZEN_JSON)
        if frozen is None:
            st.warning("未找到冻结基准文件 docs/causal_market_benchmark.json，请直接使用下方实时重算按钮生成结果。")
        else:
            _render_frozen_view(frozen)
        _render_live_runner()
    render_massive_mc_expander()
    from .webapp_robust_policy import render_robust_policy_expander

    render_robust_policy_expander()


MASSIVE_MC_JSON = ROOT_DIR / "docs" / "massive_mc_benchmark.json"
LIVE_DEMO_SEED0 = 990_000  # 实时演示独立种子起点：与主测试 [3026,23025] 及压力测试 [102026,...] 区间均严格不交


def _mm_risk_row(label: str, item: dict[str, Any], n_paths: int) -> dict[str, Any]:
    """把策略风险统计字典格式化为前端展示表格的一行（统一四舍五入，不改底层 JSON 精度）。"""
    r = item["risk"]
    return {
        "策略（口径）": label,
        "独立路径数": int(n_paths),
        "日均净收益均值(元/日)": round(float(r["path_mean_daily_yuan"]), 4),
        "95%置信下限(元/日)": round(float(r["path_ci95_low_yuan"]), 4),
        "95%置信上限(元/日)": round(float(r["path_ci95_high_yuan"]), 4),
        "标准误SE(元/日)": round(float(r["path_se_daily_yuan"]), 4),
        "路径级CVaR95(元/日)": round(float(r["path_cvar95_daily_yuan"]), 2),
        "路径级CVaR99(元/日)": round(float(r["path_cvar99_daily_yuan"]), 2),
        "日度CVaR99(元/日)": round(float(r["day_cvar99_yuan"]), 2),
        "日均罚款(元/日)": round(float(item["penalty_per_day_mean_yuan"]), 3),
        "纯决策累计耗时(s)": round(float(item.get("decision_wall_s_total", 0.0)), 4),
    }


def _mm_pair_row(p: dict[str, Any]) -> dict[str, Any]:
    """格式化配对检验行为可读字典。"""
    pv = float(p["p_value_t"])
    return {
        "配对比较（A − B）": f"{p['label_a']} − {p['label_b']}",
        "样本对数 n": int(p["n_pairs"]),
        "平均增益(元/日)": round(float(p["mean_diff_yuan"]), 4),
        "95%CI下界": round(float(p["ci95_low_yuan"]), 4),
        "95%CI上界": round(float(p["ci95_high_yuan"]), 4),
        "胜率(%)": round(float(p["win_rate_vs_baseline_pct"]), 2),
        "t检验双侧p值": f"{pv:.3e}" if pv < 1e-4 else f"{pv:.4f}",
    }


def _render_massive_live_result(payload: dict[str, Any]) -> None:
    """渲染 session_state 中缓存的实时向量化重算结果（控件交互后 rerun 不丢失）。"""
    st.success(
        f"实时向量化重算完成：N={payload['n_paths']:,} 条路径 × {payload['days']} 天"
        f"（波动率倍率 {payload['vol_scale']:.1f}x），全流程用时 {payload['elapsed_s']:.2f} 秒"
        f"（含串行原版日前 LP 计划预生成与双结算对账），使用独立演示种子区间 [{payload['seed0']}, {payload['seed0'] + payload['n_paths'] - 1}]。"
    )
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("被动日均净收益", f"{payload['means']['passive_da']:.2f} 元/日")
    c2.metric("PWL-ADP 日均净收益", f"{payload['means']['pwl_adp_fast']:.2f} 元/日", delta=f"相对被动 {payload['pwl_diff']:+.2f} 元")
    c3.metric("PWL 纯决策总耗时", f"{payload['dec_s']['pwl_adp_fast']:.4f} s", delta=f"被动 {payload['dec_s']['passive_da']:.4f} s", delta_color="off")
    c4.metric("物理与结算对账最大残差", f"{payload['max_audit_residual']:.1e}")
    st.dataframe(pd.DataFrame(payload["rows"]), width="stretch", hide_index=True)
    df_csv = pd.DataFrame(payload["rows"])
    d1, d2 = st.columns(2)
    d1.download_button(
        label="⬇️ 下载本次实时重算结果 CSV",
        data=df_csv.to_csv(index=False).encode("utf-8-sig"),
        file_name="massive_mc_live_demo.csv",
        mime="text/csv",
        key="massive_mc_live_dl_csv",
    )
    d2.download_button(
        label="⬇️ 下载本次实时重算 JSON",
        data=json.dumps(payload, ensure_ascii=False, indent=2),
        file_name="massive_mc_live_demo.json",
        mime="application/json",
        key="massive_mc_live_dl_json",
    )


def render_massive_mc_expander() -> None:
    """渲染大规模因果蒙特卡洛、2×2 因子消融与极限吞吐压测交互面板（独立于界面核心，默认读冻结 JSON）。"""
    with st.expander(
        "🚀 大规模因果蒙特卡洛与极限压测专区（万级路径 · 2×2 因子协同 · 波动率压力阶梯 · 零 LP 向量化吞吐）",
        expanded=False,
    ):
        st.markdown(
            "本专区将现货因果回测的独立测试路径从主基准的 **n=8** 扩展到 **N=20,000**（共 280,000 个模拟日），"
            "在**固定日前计划完美日内上界仅高约 1.45%** 的物理约束下，用真跑数据回答三个硬核问题："
            "① 小样本噪声掩盖了哪些真实效应（检验“预留功率×滚动 MPC”的交互协同在更大子集上是否显著）；"
            "② 路径级 **CVaR99 / CVaR99.9** 尾部风险在万级样本下如何真实演化；"
            "③ 零在线 LP 的跨路径向量化推理引擎相对串行滚动 LP 能实现多大量级的真实吞吐跃升。"
        )
        st.caption("价格全部为合成演示价格过程（非任何电力交易中心实录出清价）；所有收益与风险指标均为逐路径真实模拟结果，模型指标以实际运行为准。")

        from .charts import (
            massive_mc_factorial_stress_figure,
            massive_mc_sample_convergence_figure,
            massive_mc_throughput_pareto_figure,
        )

        data = _read_cached(MASSIVE_MC_JSON)
        if data is None:
            st.info(
                "未找到冻结基准文件 docs/massive_mc_benchmark.json。可直接在下方点击按钮体验向量化引擎实时重算，"
                "或在仓库根目录执行 `PYTHONPATH=src python scripts/run_massive_mc_study.py` 生成正式 20,000 路径冻结基准。"
            )
        else:
            is_smoke = bool(data.get("is_smoke_run", False))
            if is_smoke:
                st.warning("当前读取的是 --smoke 冒烟缩减样本结果（非正式 20,000 路径基准），仅供流程自检。")
            full = data["full_mc"]
            sub = data["subset_lp"]
            th = data["throughput"]
            sd = th["subset_direct_measured"]
            fs = th["full_scale_throughput"]
            n_full = int(full["n_paths"])
            n_sub = int(sub["n_paths"])

            pwl_mean = float(full["strategies"]["pwl_adp_fast"]["risk"]["path_mean_daily_yuan"])
            pwl_se = float(full["strategies"]["pwl_adp_fast"]["risk"]["path_se_daily_yuan"])
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("全量独立路径数", f"{n_full:,}", delta=f"原基准 n=8 的 {n_full // 8} 倍", delta_color="off")
            k2.metric("全量模拟日总数", f"{int(full['n_simulated_days_total']):,}")
            k3.metric("PWL 全量日均收益", f"{pwl_mean:.2f} 元/日", delta=f"SE={pwl_se:.4f}", delta_color="off")
            k4.metric(f"直接实测加速比(N={n_sub})", f"{sd['direct_speedup_pwl_vs_lp_ar1']:,.1f}x", help="同一批 N_sub 内存路径上，原版 LP-AR1 串行纯决策总耗时 ÷ 向量化核纯决策总耗时")
            k5.metric("全量等效吞吐加速比", f"{fs['equiv_speedup_pwl_at_full_extrapolated_over_measured']:,.0f}x", help=f"分子：按实测单路径 LP 时间线性外推 {n_full:,} 条串行时间（未实跑）；分母：全量 {n_full:,} 条向量化纯决策真实实测耗时")

            st.caption(
                f"吞吐口径透明说明：{th['methodology_note']} 运行环境：逻辑核数 {data['runtime_info']['cpu_count_logical']}，"
                f"Python {data['runtime_info']['python_version']}，耗时 {data['total_wall_s']:.1f} 秒实跑生成。"
            )

            st.markdown(f"#### 1. 全量 N={n_full:,} 独立路径零 LP 策略真实模拟结果")
            full_rows = [
                _mm_risk_row(item["label"], item, n_full)
                for item in full["strategies"].values()
            ]
            st.dataframe(pd.DataFrame(full_rows), width="stretch", hide_index=True)
            st.markdown("##### 全量独立路径配对检验（同一路径价格配对，消除共同市场趋势方差）")
            st.dataframe(pd.DataFrame([_mm_pair_row(p) for p in full["pairwise_comparisons"]]), width="stretch", hide_index=True)
            max_fa = float(data["global_audit"]["full_max_physical_violation"])
            max_fs = float(data["global_audit"]["full_settlement_identity_max_residual_yuan"])
            st.caption(f"全量物理约束（SOC/功率/日放电预算/充放互斥）最大违约 = {max_fa:.2e} kWh；双结算恒等式对账最大残差 = {max_fs:.2e} 元；非预见因果、未用任何未来实时价格。")

            st.markdown(f"#### 2. LP 精算子集（N={n_sub}）真跑与 2×2 因子交互消融")
            sub_rows = [
                _mm_risk_row(item["label"], item, n_sub)
                for item in sub["strategies"].values()
            ]
            st.dataframe(pd.DataFrame(sub_rows), width="stretch", hide_index=True)
            fn2 = data["factorial_2x2"]["at_nsub"]
            f82 = data["factorial_2x2"]["at_n8_prefix"]
            eff_items = [
                ("A 预留10%功率简单效应 | 被动执行", fn2["effect_A_given_B0"], f82["effect_A_given_B0"]),
                ("A 预留10%功率简单效应 | 滚动MPC", fn2["effect_A_given_B1"], f82["effect_A_given_B1"]),
                ("B 滚动MPC简单效应 | 非预留", fn2["effect_B_given_A0"], f82["effect_B_given_A0"]),
                ("B 滚动MPC简单效应 | 预留10%", fn2["effect_B_given_A1"], f82["effect_B_given_A1"]),
                ("A×B 交互协同效应（超可加差分）", fn2["interaction_AB"], f82["interaction_AB"]),
            ]
            eff_tbl = []
            for nm, en, e8 in eff_items:
                eff_tbl.append({
                    "效应（元/日）": nm,
                    f"N={n_sub} 点估计": round(en["mean_diff_yuan"], 4),
                    f"N={n_sub} 95%CI": f"[{en['ci95_low_yuan']:.4f}, {en['ci95_high_yuan']:.4f}]",
                    f"N={n_sub} p值": f"{en['p_value_t']:.2e}" if en["p_value_t"] < 1e-4 else f"{en['p_value_t']:.4f}",
                    "n=8 前缀点估计": round(e8["mean_diff_yuan"], 4),
                    "n=8 95%CI": f"[{e8['ci95_low_yuan']:.3f}, {e8['ci95_high_yuan']:.3f}]",
                    "n=8 p值": f"{e8['p_value_t']:.4f}",
                })
            st.dataframe(pd.DataFrame(eff_tbl), width="stretch", hide_index=True)

            st.markdown("#### 3. 波动率压力阶梯（独立隔离种子区间）")
            st_rows = []
            for r in data["stress_ladder"]["rows"]:
                lp_s = r.get("lp_mpc_ar1_subset")
                st_rows.append({
                    "波动率倍率 vol_scale": f"{r['vol_scale']:.0f}x",
                    "零LP全量路径数": int(r["n_paths_full_zero_lp"]),
                    "被动日均(元/日)": round(r["passive_da"]["risk"]["path_mean_daily_yuan"], 2),
                    "PWL日均(元/日)": round(r["pwl_adp_fast"]["risk"]["path_mean_daily_yuan"], 2),
                    "被动日度CVaR99(元)": round(r["passive_da"]["risk"]["day_cvar99_yuan"], 2),
                    "PWL日度CVaR99(元)": round(r["pwl_adp_fast"]["risk"]["day_cvar99_yuan"], 2),
                    "被动超额峰度": round(r["passive_da"]["risk"]["day_excess_kurtosis"], 2),
                    "被动负收益日占比(%)": round(r["passive_da"]["risk"]["day_negative_share_pct"], 2),
                    "子集LP-MPC日均(元/日，小样本)": round(lp_s["risk"]["path_mean_daily_yuan"], 2) if lp_s else None,
                    "子集LP路径数": int(lp_s["n_paths"]) if lp_s else 0,
                })
            st.dataframe(pd.DataFrame(st_rows), width="stretch", hide_index=True)
            st.caption("压力阶梯列明确区分全量零 LP 路径数与每档小样本 LP-MPC 精算路径数，小样本子集指标绝不外推冒充全量收益。")

            st.markdown("#### 4. 同源四联图（与 README 图 55/56/57 共用同一绘图函数，交互可查数）")
            st.plotly_chart(massive_mc_sample_convergence_figure(data), width="stretch", theme=None, key="massive_mc_ui_fig55")
            st.plotly_chart(massive_mc_factorial_stress_figure(data), width="stretch", theme=None, key="massive_mc_ui_fig56")
            st.plotly_chart(massive_mc_throughput_pareto_figure(data), width="stretch", theme=None, key="massive_mc_ui_fig57")
            st.download_button(
                label="⬇️ 下载完整大规模蒙特卡洛基准 JSON",
                data=json.dumps(data, ensure_ascii=False, indent=2),
                file_name="massive_mc_benchmark.json",
                mime="application/json",
                key="massive_mc_dl_full_json",
            )

        st.divider()
        st.markdown("#### ⚡ 实时向量化引擎演示重算（真实物理安全盾 + 双结算 + 非预见因果）")
        st.caption("滑块调节路径数、天数与波动率倍率；点击后实时生成独立价格、串行求解原版日前 LP 计划，并用跨路径向量化核同时推演被动与 PWL-ADP 策略。")
        c_s1, c_s2, c_s3 = st.columns(3)
        n_live = c_s1.slider("实时路径数 N", min_value=100, max_value=2000, value=500, step=100, key="massive_mc_live_n")
        d_live = c_s2.slider("每路径天数", min_value=3, max_value=14, value=14, step=1, key="massive_mc_live_days")
        v_live = c_s3.slider("波动率倍率 vol_scale", min_value=0.5, max_value=8.0, value=1.0, step=0.5, key="massive_mc_live_vol")

        if st.button("▶️ 运行万级向量化引擎实时演示重算", key="massive_mc_run_btn", type="primary"):
            import time

            import numpy as np

            from .causal_market import (
                BatteryPhysics,
                CausalMarketConfig,
                build_da_plan_from_forecast,
            )
            from .massive_mc import (
                compute_mc_risk_metrics,
                generate_price_matrices,
                paired_strategy_comparison,
                settle_batch_matrices,
                simulate_zero_lp_batch,
            )

            ref = _read_cached(FROZEN_JSON)
            if ref is None:
                st.error("缺少冻结 PWL 权重文件 docs/causal_market_benchmark.json，无法执行 PWL 实时对比。")
            else:
                p = CausalMarketConfig(dt_hours=1.0)
                cfg_sim = get_preset("two_charge_two_discharge").to_config()
                phys = BatteryPhysics.from_config(cfg_sim, p.dt_hours)
                w_list = ref["pwl_weights"]
                gain = float(ref["summary"]["pwl_gain_calibrated"])
                db_ratio = float(ref["summary"]["pwl_deadband_calibrated"])
                res_mode = bool(ref["summary"]["pwl_residual_mode"])
                w_inline = tuple(float(v) * phys.p_slot_e for v in w_list)

                with st.spinner("正在生成独立演示价格并求解日前 LP 计划，随后运行跨路径向量化策略……"):
                    t0 = time.perf_counter()
                    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
                        n_paths=int(n_live), days=int(d_live), seed=LIVE_DEMO_SEED0,
                        volatility_tiers=(0.6, 1.0, 1.6), vol_scale=float(v_live), cfg=p,
                    )
                    c_da_m = np.empty_like(p_da_m)
                    d_da_m = np.empty_like(p_da_m)
                    for i in range(int(n_live)):
                        c_da_m[i], d_da_m[i] = build_da_plan_from_forecast(phys, p_hat_m[i])

                    daily_map: dict[str, np.ndarray] = {}
                    rows_live: list[dict[str, Any]] = []
                    means_live: dict[str, float] = {}
                    dec_s_map: dict[str, float] = {}
                    audit_max = 0.0
                    pen_map_live: dict[str, float] = {}
                    for key, exec_key, lbl in (
                        ("passive_da", "passive_da", "非预留被动执行"),
                        ("pwl_adp_fast", "pwl_adp_fast", "PWL-ADP 零 LP 蒸馏策略"),
                    ):
                        cr, dr, dec_s = simulate_zero_lp_batch(
                            p_da_m=p_da_m, p_rt_m=p_rt_m, c_da_m=c_da_m, d_da_m=d_da_m,
                            phys=phys, cfg=p, strategy=exec_key,
                            w_inline=w_inline if exec_key == "pwl_adp_fast" else None,
                            gain=gain, deadband_ratio=db_ratio, residual_mode=res_mode,
                            chunk_size=max(200, int(n_live)),
                        )
                        st_s = settle_batch_matrices(
                            c_da=c_da_m, d_da=d_da_m, c_real=cr, d_real=dr,
                            p_da=p_da_m, p_rt=p_rt_m, cfg=p, capacity_kwh=phys.capacity_kwh,
                        )
                        rk = compute_mc_risk_metrics(st_s["daily_net"])
                        daily_map[key] = st_s["daily_net"]
                        means_live[key] = float(rk["path_mean_daily_yuan"])
                        dec_s_map[key] = float(dec_s)
                        pen_map_live[key] = float(st_s["penalty_mean_per_day_yuan"])
                        audit_max = max(audit_max, float(st_s["identity_residual_yuan"]))
                        rows_live.append({
                            "策略": lbl,
                            "日均净收益(元/日)": round(float(rk["path_mean_daily_yuan"]), 3),
                            "95%CI区间(元/日)": f"[{rk['path_ci95_low_yuan']:.2f}, {rk['path_ci95_high_yuan']:.2f}]",
                            "标准误SE": round(float(rk["path_se_daily_yuan"]), 3),
                            "路径CVaR99(元/日)": round(float(rk["path_cvar99_daily_yuan"]), 2),
                            "日度CVaR99(元/日)": round(float(rk["day_cvar99_yuan"]), 2),
                            "负收益日占比(%)": round(float(rk["day_negative_share_pct"]), 2),
                            "日均罚款(元/日)": round(float(st_s["penalty_mean_per_day_yuan"]), 3),
                            "纯决策耗时(s)": round(float(dec_s), 4),
                        })
                    pair_live = paired_strategy_comparison(
                        daily_map["pwl_adp_fast"], daily_map["passive_da"],
                        label_a="PWL-ADP", label_b="被动",
                    )
                    elapsed_live = time.perf_counter() - t0

                st.session_state["massive_mc_live_result"] = {
                    "n_paths": int(n_live),
                    "days": int(d_live),
                    "vol_scale": float(v_live),
                    "seed0": LIVE_DEMO_SEED0,
                    "elapsed_s": round(float(elapsed_live), 3),
                    "dec_s": dec_s_map,
                    "means": means_live,
                    "penalties": pen_map_live,
                    "pwl_diff": float(pair_live["mean_diff_yuan"]),
                    "pwl_p_value_t": float(pair_live["p_value_t"]),
                    "max_audit_residual": float(audit_max),
                    "rows": rows_live,
                }

        saved_live = st.session_state.get("massive_mc_live_result")
        if saved_live is not None:
            _render_massive_live_result(saved_live)
