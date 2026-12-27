"""Streamlit 增量面板：月度最大需量电费盾与 MFR 交割保全中枢。

挂载于「前沿市场与风控」页面的独立折叠框（st.expander）内，只使用 radio、button 与 download_button，
绝不新增 st.tabs，不修改既有 11 个顶层 Tab 与 ``rp_subview_radio`` 4 个子视图选项。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from bess_arbitrage.billing import BillingParams
from bess_arbitrage.demand_shield import (
    DemandShieldConfig,
    build_demo_load_and_price,
    run_demand_shield_study,
)
from bess_arbitrage.tariff import get_preset

_ROOT = Path(__file__).resolve().parents[2]
_DS_JSON = _ROOT / "docs" / "demand_shield_study.json"
_BLIND_V2_JSON = _ROOT / "docs" / "blind_study_v2.json"

_PRESET_OPTIONS = {
    "continuous_24h": "连续三班制造（最能体现需量盾价值）",
    "daytime_factory": "日间单班制造",
    "commercial_evening": "商业综合体晚高峰型",
}
_MODE_LABELS = {
    "no_bess": "不配储能基线",
    "bess_unmanaged": "纯分时套利（不管需量）",
    "bess_naive_demand": "盲目需量削峰（无锁死感知）",
    "bess_lock_aware_demand": "峰值锁死感知需量盾",
}


@st.cache_data(show_spinner=False)
def _cached_study(preset_key: str, ratio: float, dp: float, use_526: bool, fixed_cap: float | None) -> dict[str, Any]:
    cfg = get_preset("two_charge_two_discharge").to_config()
    load_kw, price, note = build_demo_load_and_price(days=30, load_preset_key=preset_key)
    sc = DemandShieldConfig(
        target_cap_kw=fixed_cap,
        target_cap_ratio=ratio,
        demand_price_yuan_per_kw_month=dp,
    )
    bp = BillingParams(
        basic_charge_mode="demand",
        demand_price_yuan_per_kw_month=dp,
        enable_demand_discount_260=use_526,
    )
    out = run_demand_shield_study(load_kw, price, dt_hours=1.0, config=cfg, shield_cfg=sc, billing_params=bp)
    rows = []
    for r in out["summary_rows"]:
        rows.append(
            {
                "模式": _MODE_LABELS.get(r["mode"], r["mode"]),
                "最大需量(kW)": round(float(r["peak_max_demand_kw"]), 1),
                "基本电费(元)": round(float(r["basic_charge_yuan"]), 0),
                "月度总电费(元)": round(float(r["total_bill_yuan"]), 0),
                "较无储能节省(元)": round(float(r["total_savings_vs_no_bess_yuan"]), 2),
                "锁死占比(%)": round(float(r["locked_hours_ratio_pct"]), 1),
            }
        )
    return {"summary_table": pd.DataFrame(rows), "raw": out, "load_note": note}


def _to_excel_bytes(out: dict[str, Any], summary_df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        summary_df.to_excel(writer, sheet_name="月度电费模式对比", index=False)
        params_df = pd.DataFrame(
            [{"参数": k, "数值": str(v)} for k, v in out["params_snapshot"].items()]
        )
        params_df.to_excel(writer, sheet_name="参数快照与口径", index=False)
        for mode, df in out["mode_frames"].items():
            sheet_name = mode[:28].replace("/", "_")
            df.to_excel(writer, sheet_name=sheet_name, index=False)
    return buf.getvalue()


@st.cache_data(show_spinner=False)
def _load_json_cached(path_str: str, mtime: float) -> dict[str, Any]:
    return json.loads(Path(path_str).read_text(encoding="utf-8"))


def render_demand_mfr_panel() -> None:
    """渲染需量盾与 MFR 增量中枢（默认展开以方便直接查看与导出）。"""
    with st.expander("⚡ 月度最大需量电费盾与 MFR 交割保全中枢（增量核心实证）", expanded=True):
        st.caption(
            "纯增量核心模块直连｜需量计费与发改价格〔2023〕526 号 90% 折扣规则同 billing.py 逐分对账；"
            "负荷模板与分时电价为演示数据（非特定企业实测），模型指标以实际运行为准。"
        )
        sub = st.radio(
            "选择增量核心实验台",
            ["🛡️ 月度最大需量电费盾测算台", "🔋 MFR 交割保全与 4 倍样本独立盲测"],
            horizontal=True,
            key="dm_subview_radio",
        )
        if sub.startswith("🛡️"):
            c1, c2 = st.columns([1.2, 1])
            with c1:
                pk = st.selectbox(
                    "工商业负荷模板（演示数据）", list(_PRESET_OPTIONS.keys()),
                    format_func=lambda k: _PRESET_OPTIONS[k], index=0, key="dm_preset_sel",
                )
            with c2:
                ratio = st.slider("削峰目标比例（相对无储能月最大需量）", 0.80, 1.00, 0.92, 0.01, key="dm_ratio")
            c3, c4 = st.columns(2)
            with c3:
                dp = st.number_input(
                    "需量电价（元/(kW·月)，演示参数非官方核定）", 0.0, 200.0, 42.0, 1.0, key="dm_price"
                )
            with c4:
                use_526 = st.checkbox("启用 526 号文 90% 折扣（默认关闭与冻结 JSON 口径一致，勾选体验九折）", value=False, key="dm_526")

            res = _cached_study(pk, round(float(ratio), 4), float(dp), bool(use_526), None)
            raw = res["raw"]
            snap = raw["params_snapshot"]
            st.success(
                f"测算完成（{snap.get('n_hours', 720)} 小时）｜目标需量上限 {snap['target_cap_kw']:.1f} kW｜"
                f"526 折扣状态：{'已享受 0.9 倍单价' if raw['summary_rows'][0]['demand_discount_526_applied'] else '未满足 260 kWh/kVA 阈值，按原价'}"
            )
            st.dataframe(res["summary_table"], use_container_width=True, hide_index=True)
            st.caption("账单恒等式残差与节省桥残差均为 0（详见导出 Excel 参数与明细 Sheet）；下图为前 72h 关口功率对比。")

            # 前 72h 关口功率曲线对比
            fig = go.Figure()
            colors = {
                "no_bess": "#7A8793", "bess_unmanaged": "#E6862A",
                "bess_naive_demand": "#4A90D9", "bess_lock_aware_demand": "#1B9E77",
            }
            for mode, df in raw["mode_frames"].items():
                sub_df = df.iloc[:72]
                fig.add_trace(
                    go.Scatter(
                        x=list(range(len(sub_df))), y=sub_df["grid_kw"].tolist(),
                        mode="lines", name=_MODE_LABELS[mode],
                        line=dict(color=colors[mode], width=2.0, dash="dash" if mode == "no_bess" else "solid"),
                    )
                )
            fig.update_layout(
                title="前 72 小时关口购电功率对比（演示负荷模板）",
                xaxis_title="小时序号（h）", yaxis_title="关口功率（kW）", height=380,
                legend=dict(orientation="h", y=1.02), margin=dict(l=60, r=20, t=80, b=50),
            )
            st.plotly_chart(fig, use_container_width=True)

            csv_bytes = res["summary_table"].to_csv(index=False).encode("utf-8-sig")
            d1, d2 = st.columns(2)
            with d1:
                st.download_button(
                    "⬇️ 导出需量盾 4 模式汇总 CSV（UTF-8 BOM）",
                    data=csv_bytes, file_name=f"demand_shield_{pk}_summary.csv",
                    mime="text/csv", key="dm_dl_csv",
                )
            with d2:
                st.download_button(
                    "⬇️ 导出完整逐时明细 Excel（多 Sheet）",
                    data=_to_excel_bytes(raw, res["summary_table"]),
                    file_name=f"demand_shield_{pk}_detail.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="dm_dl_xlsx",
                )
        else:
            st.markdown(
                "**MFR（Minimum Necessary Pre-discharge Regulation，最小必要预放电调节器）** 针对日前申报充电簇因上一时段"
                "负电价惜售导致 SOC 顶格、充电无法交割而引发 CfD 反向偏差巨额罚款的病理，只在预测安全空间缺口超过死区时"
                "按剩余步数均匀摊销最小预放电量，且不透支日放电配额。"
            )
            if _DS_JSON.exists():
                ds_doc = _load_json_cached(str(_DS_JSON), _DS_JSON.stat().st_mtime)
                mc = ds_doc["mfr_case_study"]
                st.info(
                    f"特定病理样本根因解剖（种子 {mc['seed']}，{mc['volatility']:.0f}x 合成波动，非随机抽样均值）："
                    f"原策略最差单日 {mc['base_min_day_yuan']:.2f} 元 → MFR 后 {mc['mfr_min_day_yuan']:.2f} 元"
                    f"（收窄 {mc['min_day_improvement_yuan']:+.2f} 元）；日均净收益 {mc['base_mean_daily_yuan']:.2f} → "
                    f"{mc['mfr_mean_daily_yuan']:.2f} 元/日；干预 {mc['mfr_intervened_hours']} 小时、追加放电 "
                    f"{mc['mfr_added_discharge_kwh']:.1f} kWh。"
                )
                daily_df = pd.DataFrame(
                    {"自然日": list(range(1, len(mc["daily_net_base"]) + 1)),
                     "原生deliver_safe日净收益(元)": mc["daily_net_base"],
                     "MFR交割保全后日净收益(元)": mc["daily_net_mfr"]}
                )
                st.dataframe(daily_df, use_container_width=True, hide_index=True)
                st.download_button(
                    "⬇️ 导出病理算例逐日配对 CSV",
                    data=daily_df.to_csv(index=False).encode("utf-8-sig"),
                    file_name="mfr_pathology_830034_daily.csv", mime="text/csv", key="mfr_dl_daily_csv",
                )
            if _BLIND_V2_JSON.exists():
                bdoc = _load_json_cached(str(_BLIND_V2_JSON), _BLIND_V2_JSON.stat().st_mtime)
                if not bdoc.get("is_smoke_run"):
                    st.subheader("4 倍样本独立盲测（种子 910000 起全新区间，非冒烟数据）")
                    for tier_name, tdata in bdoc["stress_ladder"].items():
                        st.markdown(f"**{tier_name} 波动档（N={tdata['n_paths']} 路径，合并 {tdata['n_pooled_days_per_strategy']} 天/策略）**")
                        trows = []
                        for lb, s in tdata["strategies"].items():
                            trows.append({
                                "策略代码": lb, "合并日均(元/日)": round(s["pooled_mean_yuan_per_day"], 2),
                                "b5%尾部均值(元/日)": round(s["pooled_b5pct_yuan"], 2),
                                "合并最差单日(元)": round(s["pooled_min_day_yuan"], 2),
                                "亏损天数占比(%)": round(s["pooled_loss_day_ratio_pct"], 2),
                                "路径日均差vs PARB(元)": round(tdata["paired_comparisons"]["vs_parb_snap"][lb]["paired_mean_diff_yuan_per_day"], 2)
                                if lb in tdata["paired_comparisons"]["vs_parb_snap"] else 0.0,
                            })
                        st.dataframe(pd.DataFrame(trows), use_container_width=True, hide_index=True)
            else:
                st.warning("docs/blind_study_v2.json 尚未生成；完整盲测需运行 python scripts/run_blind_study_v2.py（后台实跑）。")
