"""Streamlit 增量面板：MFR-Econ v2 独立盲测展示与全知 LP / 滚动自适应需量基准台。

默认子视图直接读取冻结 `docs/mfr_econ_oracle_study.json` 渲染（口径与 README 表格 100% 一致、秒开）；
实时试算子视图支持滑块调参重跑，提供 CSV 与多 Sheet Excel 导出。独立挂载在「前沿市场与风控」内层，
不改变顶层 11 个 Tab、`dm_subview_radio` 或 `rp_subview_radio` 的选项结构。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]


def _load_frozen_doc() -> dict[str, Any] | None:
    p = ROOT / "docs" / "mfr_econ_oracle_study.json"
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if not d.get("is_smoke_run", True) else None
    except Exception:
        return None


def _mfr_summary_df(doc: dict[str, Any]) -> pd.DataFrame:
    rows = []
    label_map = {"safe": "原生 DELIVER-Safe", "mfr_v1": "MFR v1", "mfr_econ_v2": "MFR-Econ v2"}
    for vk in ("8x", "12x"):
        vs = doc["mfr_econ_blind"]["by_vol"][vk]
        for k, lab in label_map.items():
            s = vs[k]
            rows.append(
                {
                    "波动档": vk,
                    "策略": lab,
                    "日均收益(元/日)": round(s["cross_path_mean_daily_yuan"], 2),
                    "合并最差单日(元)": round(s["pooled_min_daily_yuan"], 2),
                    "充电欠交割(kWh)": round(s["mean_da_charge_shortfall_kwh"], 1),
                    "干预h/28天": round(s["mean_intervened_hours_per_28d"], 1),
                }
            )
    return pd.DataFrame(rows)


def _oracle_df(doc: dict[str, Any]) -> pd.DataFrame:
    by_pre = doc["demand_oracle"]["by_preset"]
    rows = []
    for pk, cn in (("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")):
        d = by_pre[pk]
        rows.append(
            {
                "模板(演示数据)": cn,
                "锁死盾节省(元)": round(d["lock_aware_savings_yuan"], 2),
                "全知LP节省(元)": round(d["oracle_eco_savings_yuan"], 2),
                "捕获率(%)": round(d["causal_to_oracle_savings_capture_pct"], 2),
                "物理最低峰(kW)": round(d["physical_min_peak_kw"], 1),
                "默认目标可达": "是" if d["is_default_target_physically_reachable"] else "否",
            }
        )
    return pd.DataFrame(rows)


def _to_excel_bytes(sheets: dict[str, pd.DataFrame]) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        for name, df in sheets.items():
            df.to_excel(writer, sheet_name=name[:31], index=False)
    return buf.getvalue()


def render_oracle_econ_panel() -> None:
    """渲染 MFR-Econ v2 与全知 LP 增量面板（默认展开便于直接浏览）。"""
    with st.expander("🧭 MFR-Econ v2 与全知 LP 需量基准台（v0.6.0 增量独立盲测实证）", expanded=True):
        st.caption(
            "全新种子 960000..960047（与既往开发/盲测集零重叠）严格配对｜负荷与现货价为合成/演示数据，需量单价为演示参数；"
            "模型指标以实际运行为准。"
        )
        sub = st.radio(
            "选择增量研究视图",
            ["📊 独立盲测与全知 LP 冻结结果", "🔬 实时参数试算台（合成/演示数据）"],
            horizontal=True,
            key="oe_subview_radio",
        )
        doc = _load_frozen_doc()
        if sub.startswith("📊"):
            if doc is None:
                st.warning("未找到正式冻结 JSON（docs/mfr_econ_oracle_study.json），请先运行 scripts/run_mfr_econ_oracle_study.py。")
                return
            df_mfr = _mfr_summary_df(doc)
            df_or = _oracle_df(doc)
            b12 = doc["mfr_econ_blind"]["by_vol"]["12x"]
            v2_12 = b12["mfr_econ_v2"]
            safe_12 = b12["safe"]
            m1, m2, m3 = st.columns(3)
            m1.metric("12x 档 v2 最差单日", f"{v2_12['pooled_min_daily_yuan']:.2f} 元", delta=f"较 Safe 少亏 {v2_12['pooled_min_daily_yuan'] - safe_12['pooled_min_daily_yuan']:.2f} 元")
            m2.metric("12x 档 v2 充电欠交割", f"{v2_12['mean_da_charge_shortfall_kwh']:.1f} kWh", delta=f"{(v2_12['mean_da_charge_shortfall_kwh'] / safe_12['mean_da_charge_shortfall_kwh'] - 1.0) * 100:.1f}%")
            p12 = b12["paired_econ_v2_vs_safe"]
            m3.metric("12x 档 v2 日均保费", f"{p12['mean_daily_diff_yuan']:.2f} 元/日", delta="负值代表日均让渡保费", delta_color="off")
            st.dataframe(df_mfr, width="stretch", hide_index=True)
            st.markdown("**全知最优 LP 上界 vs 因果需量盾 vs 物理最低峰（演示负荷/电价）**")
            st.dataframe(df_or, width="stretch", hide_index=True)
            st.success(
                f"已加载正式冻结结果（非 smoke）：盲测种子 {doc['mfr_econ_blind']['seed_start']}..{doc['mfr_econ_blind']['seed_end']}，"
                f"非预见审计 all_exact_zero={doc['mfr_econ_blind']['non_anticipation']['all_exact_zero']}。"
            )
            c_exp1, c_exp2 = st.columns(2)
            with c_exp1:
                st.download_button("下载盲测对比 CSV（UTF-8 BOM）", df_mfr.to_csv(index=False).encode("utf-8-sig"), "mfr_econ_v2_blind_summary.csv", "text/csv", key="oe_dl_csv")
            with c_exp2:
                st.download_button("下载完整结果 Excel（多 Sheet）", _to_excel_bytes({"MFR盲测对比": df_mfr, "全知LP需量基准": df_or}), "mfr_econ_oracle_summary.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="oe_dl_xlsx")
        else:
            from bess_arbitrage.causal_market import (
                CausalMarketConfig,
                generate_causal_price_process,
            )
            from bess_arbitrage.demand_oracle import run_demand_oracle_study
            from bess_arbitrage.demand_shield import DemandShieldConfig, build_demo_load_and_price
            from bess_arbitrage.mfr_econ_v2 import MFREconConfig
            from bess_arbitrage.mfr_governor import run_mfr_guarded_rollout
            from bess_arbitrage.snap_guard import run_snap_guard_rollout
            from bess_arbitrage.tariff import get_preset

            mode = st.selectbox("实时试算类型", ["现货 MFR v1 vs v2 单路径对拍（8 天快速演示）", "月度需量盾与全知 LP 最优性缺口试算"], key="oe_live_mode")
            cfg_sim = get_preset("two_charge_two_discharge").to_config()
            if mode.startswith("现货"):
                vol = st.slider("现货波动倍数（合成演示）", 4.0, 16.0, 12.0, 0.5, key="oe_vol")
                seed = int(st.number_input("路径种子（整数）", min_value=100000, max_value=9999999, value=970001, step=1, key="oe_seed"))
                lk = st.slider("MFR-Econ v2 前瞻小时", 6.0, 24.0, 12.0, 1.0, key="oe_lk")
                data = generate_causal_price_process(days=8, dt_hours=1.0, seed=seed, volatility=float(vol))
                cm = CausalMarketConfig(dt_hours=1.0, horizon_hours=12.0, reopt_hours=2.0, n_scenarios=16, dev_penalty_yuan_per_kwh=0.15)
                r_s = run_snap_guard_rollout(cfg_sim, data, strategy="deliver_safe", cfg=cm, base_seed=888000 + seed)
                r_1 = run_mfr_guarded_rollout(cfg_sim, data, mfr_cfg=None, cfg=cm, base_seed=888000 + seed)
                r_2 = run_mfr_guarded_rollout(cfg_sim, data, mfr_v2_cfg=MFREconConfig(lookahead_hours=float(lk)), cfg=cm, base_seed=888000 + seed)
                rows = []
                for lab, r in (("原生 Safe", r_s), ("MFR v1", r_1), ("MFR-Econ v2", r_2)):
                    dn = r["daily_net_yuan"]
                    rows.append({"策略": lab, "日均收益(元)": round(float(dn.mean()), 2), "最差日(元)": round(float(dn.min()), 2),
                                 "欠交割(kWh)": round(float(r["summary"].get("da_charge_shortfall_kwh", (r["c_da"] - r["c_real"]).clip(min=0).sum())), 1)})
                df_live = pd.DataFrame(rows)
                st.dataframe(df_live, width="stretch", hide_index=True)
                st.download_button("导出实时试算 CSV", df_live.to_csv(index=False).encode("utf-8-sig"), "mfr_econ_live.csv", "text/csv", key="oe_live_csv")
            else:
                pk = st.selectbox("演示负荷模板", ["continuous_24h", "daytime_factory", "commercial_evening"], key="oe_lp_pk")
                ratio = st.slider("需量目标比例", 0.80, 1.00, 0.92, 0.01, key="oe_lp_ratio")
                load, price, _ = build_demo_load_and_price(days=30, load_preset_key=pk)
                res = run_demand_oracle_study(load, price, config=cfg_sim, shield_cfg=DemandShieldConfig(target_cap_ratio=float(ratio), demand_price_yuan_per_kw_month=42.0))
                df_lp = pd.DataFrame([{
                    "锁死盾节省(元)": round(res["lock_aware_savings_yuan"], 2),
                    "全知LP节省(元)": round(res["oracle_eco_savings_yuan"], 2),
                    "捕获率(%)": round(res["causal_to_oracle_savings_capture_pct"], 2),
                    "目标物理可达": "是" if res["is_default_target_physically_reachable"] else "否",
                }])
                st.dataframe(df_lp, width="stretch", hide_index=True)
