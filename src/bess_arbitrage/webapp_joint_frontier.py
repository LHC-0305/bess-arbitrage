"""Streamlit 增量面板：联合风险预算寻优、独立盲测与价差/需量稳健性研究展示台。"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from bess_arbitrage.joint_frontier_opt import select_config_under_premium_budget

ROOT = Path(__file__).resolve().parents[2]


def _load_doc() -> dict[str, Any] | None:
    p = ROOT / "docs" / "joint_frontier_study.json"
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if not d.get("is_smoke_run", True) else None
    except Exception:
        return None


def _to_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets.items():
            df.to_excel(w, sheet_name=name[:31], index=False)
    return buf.getvalue()


def render_joint_frontier_panel() -> None:
    with st.expander("🎯 保费预算词典序寻优与价差结构稳健性基准台（v0.6.0 联合强化研究）", expanded=True):
        st.caption(
            "样本内种子 970000..970015（N=16）与盲测全新种子 980000..980031（N=32）、价差实验种子 990000..990023（N=24）严格分离；"
            "全部为合成/演示数据，模型指标以实际运行为准。"
        )
        doc = _load_doc()
        if doc is None:
            st.warning("未找到正式冻结 JSON（docs/joint_frontier_study.json）。")
            return
        sub = st.radio(
            "选择联合寻优视图",
            ["📊 冻结盲测与价差/需量结果", "🎚️ 实时保费预算滑块选参演示"],
            horizontal=True,
            key="jf_subview_radio",
        )
        oos = doc["out_of_sample_blind"]
        if sub.startswith("📊"):
            rows_oos = []
            for k in oos["evaluated_strategy_keys"]:
                s8 = oos["by_vol"]["8.0"]["strategies"][k]
                s12 = oos["by_vol"]["12.0"]["strategies"][k]
                rows_oos.append({"策略": k, "8x日均(元)": round(s8["cross_path_mean_daily_yuan"], 2), "8x欠交割(kWh)": round(s8["mean_da_charge_shortfall_kwh"], 1),
                                 "12x日均(元)": round(s12["cross_path_mean_daily_yuan"], 2), "12x欠交割(kWh)": round(s12["mean_da_charge_shortfall_kwh"], 1)})
            df_oos = pd.DataFrame(rows_oos)
            s12d = oos["by_vol"]["12.0"]["strategies"]["v2_l12_d2"]
            safe12 = oos["by_vol"]["12.0"]["strategies"]["safe"]
            m1, m2, m3 = st.columns(3)
            m1.metric("12x 默认v2 欠交割压降", f"{s12d['shortfall_reduction_vs_safe_pct']:.1f}%", delta=f"{s12d['mean_da_charge_shortfall_kwh']:.1f} vs {safe12['mean_da_charge_shortfall_kwh']:.1f} kWh")
            m2.metric("12x 零死区 vs 默认v2 日均差", f"{oos['by_vol']['12.0']['strategies']['v2_l12_d0']['paired_daily_diff_vs_default_v2_yuan']:.2f} 元", delta="调参增益极小（如实报告）", delta_color="off")
            m3.metric("非预见性篡改终检", "差值 0.0 kWh" if doc["non_anticipation_audit"]["all_exact_zero"] else "异常")
            st.dataframe(df_oos, width="stretch", hide_index=True)

            sp = doc["spread_robustness"]["by_multiplier"]
            df_sp = pd.DataFrame([{"价差倍率": f"×{m}", "v2日均保费(元/日)": round(sp[f"{m}"]["v2_default_daily_premium_vs_safe_yuan"], 2),
                                   "v2欠交割压降率(%)": round(sp[f"{m}"]["strategies"]["v2_l12_d2"]["shortfall_reduction_vs_safe_pct"], 1)} for m in (0.7, 1.0, 1.4)])
            st.markdown("**峰谷价差倍率重塑下 v2 保费与压降率稳健性（12x 波动）**")
            st.dataframe(df_sp, width="stretch", hide_index=True)
            st.success("已加载正式冻结联合寻优结果（is_smoke_run=False）：样本内选参先于样本外盲测冻结，样本内选参结果与参数映射全部可追溯。")
            c1, c2 = st.columns(2)
            with c1:
                st.download_button("下载盲测对比 CSV", df_oos.to_csv(index=False).encode("utf-8-sig"), "joint_oos_summary.csv", "text/csv", key="jf_dl_csv")
            with c2:
                st.download_button("下载联合寻优 Excel", _to_excel_bytes({"盲测对比": df_oos, "价差稳健性": df_sp}), "joint_frontier_study.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="jf_dl_xlsx")
        else:
            st.markdown("直接读取**已冻结的样本内均值表**按预算实时重跑词典序选参规则（毫秒级纯函数计算、不重跑仿真）。")
            vol_sel = st.selectbox("波动档位", ["8.0", "12.0"], key="jf_vol_sel")
            b = st.slider("日保费预算 B（元/日，相对 Safe 日均让渡上限）", 0.0, 80.0, 10.0, 1.0, key="jf_budget_slider")
            vrows = doc["in_sample_selection_frozen"]["is_summary_table_by_vol"][vol_sel]
            sel = select_config_under_premium_budget(vrows, baseline_key="safe", budget_yuan_per_day=float(b))
            df_v = pd.DataFrame([{"key": r["key"], "日均收益(元)": round(r["mean_daily_yuan"], 2), "欠交割(kWh)": round(r["mean_charge_shortfall_kwh"], 1), "是否在预算内": "是" if r["mean_daily_yuan"] >= sel["mean_daily_floor_yuan"] - 1e-9 else "否"} for r in vrows])
            st.dataframe(df_v, width="stretch", hide_index=True)
            st.info(f"当前预算 B={b:.1f} 元/日 → 词典序唯一选中：**{sel['selected_key']}**，欠交割 {sel['selected_shortfall_kwh']:.1f} kWh，实际日均保费 {sel['achieved_premium_vs_baseline_yuan_per_day']:.2f} 元/日（预算遵守={sel['budget_respected']}）")
