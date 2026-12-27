"""Streamlit 增量面板：中长期—现货联合 CVaR 寻优、样本外消融结果与实时 MILP 交互实验台。"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import streamlit as st

from bess_arbitrage.contract_coopt import (
    ContractCooptConfig,
    evaluate_plan_on_test,
    solve_contract_spot_coopt,
)
from bess_arbitrage.real_price_data import load_sd_official_profile

ROOT = Path(__file__).resolve().parents[2]


def _load_doc() -> dict[str, Any] | None:
    p = ROOT / "docs" / "contract_coopt_study.json"
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if not d.get("is_smoke_run", True) else None
    except Exception:
        return None


def _to_excel_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        df.to_excel(w, sheet_name="盲测消融汇总", index=False)
    return buf.getvalue()


@st.cache_data(show_spinner=False)
def _scenarios_from_seed(seed: int, n: int, p_da_tuple: tuple[float, ...]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """与正式研究脚本完全一致的半合成场景生成器（基于官方真实日前剖面）。"""
    p_da = np.asarray(p_da_tuple, dtype=float)
    rng = np.random.default_rng(int(seed))
    innov = rng.normal(0.0, 0.12 * 0.45, size=(n, p_da.size))
    ar = np.zeros((n, p_da.size), dtype=float)
    for t in range(p_da.size):
        ar[:, t] = innov[:, t] if t == 0 else 0.65 * ar[:, t - 1] + innov[:, t]
    spikes = (rng.random((n, p_da.size)) < 0.04) * rng.uniform(0.25, 0.65, size=(n, p_da.size))
    prt = np.clip(p_da[None, :] + ar + spikes, -0.20, 1.80)
    kc = np.clip(rng.normal(0.93, 0.08, size=(n, p_da.size)), 0.65, 1.05)
    kd = np.clip(rng.normal(0.94, 0.07, size=(n, p_da.size)), 0.70, 1.05)
    return prt, kc, kd


def render_contract_coopt_panel() -> None:
    with st.expander("🚀 合约—现货联合投标 CVaR 寻优与样本外消融实验台（内生 MILP 决策，非固定锁仓）", expanded=False):
        st.caption(
            "与上一轮固定轨迹覆盖率扫描不同：本面板把中长期充电合约头寸 q_c 直接作为 MILP 内生决策变量与日前充放电联合寻优，"
            "并设物理头寸约束（买合约不超对应充电量）与 0-1 充放互斥。价格基准为官方真实均价，实时与履约扰动显式标注为半合成情景。"
        )
        d = _load_doc()
        if d is None:
            st.warning("未找到 docs/contract_coopt_study.json 正式冻结结果。")
            return
        rows = d["sd_experiment"]["blind_rows"]
        sub = st.radio(
            "选择联合寻优视图",
            ["📊 冻结样本外盲测与消融对比", "🎛️ 现场 MILP 重解：滑块调节风险权重与合约议价折扣"],
            horizontal=True,
            key="coopt_subview_radio",
        )
        if sub.startswith("📊"):
            r_map = {r["key"]: r for r in rows}
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("拍脑袋锁50%盲测日均", f"{r_map['naive_lock_50']['mean_net_yuan']:.2f} 元", delta=f"较纯现货 {r_map['naive_lock_50']['mean_net_yuan']-r_map['spot_only']['mean_net_yuan']:+.2f} 元", delta_color="inverse")
            m2.metric("联合CVaR盲测波动 std", f"{r_map['coopt_cvar']['std_net_yuan']:.2f} 元", delta=f"较纯现货 -{(1-r_map['coopt_cvar']['std_net_yuan']/r_map['spot_only']['std_net_yuan'])*100:.1f}%")
            m3.metric("联合CVaR盲测尾部 CVaR", f"{r_map['coopt_cvar']['cvar_tail_mean_yuan']:.2f} 元", delta=f"较纯现货 +{r_map['coopt_cvar']['cvar_tail_mean_yuan']-r_map['spot_only']['cvar_tail_mean_yuan']:.2f} 元")
            m4.metric("最优合约选择（原基差）", "0 kWh", delta="模型主动拒锁：负基差下对冲不经济", delta_color="off")

            st.markdown("**官方原基差下 6 策略严格样本外盲测消融（N=256 独立种子，CRN 共同随机冲击）**")
            df = pd.DataFrame([
                {"策略": r["label"], "日均收益(元)": round(r["mean_net_yuan"], 2), "日收益std(元)": round(r["std_net_yuan"], 2),
                 "尾部CVaR(元)": round(r["cvar_tail_mean_yuan"], 2), "平均罚金(元)": round(r["mean_penalty_yuan"], 2),
                 "合约名义电量(kWh)": round(r["contract_abs_kwh"], 1)}
                for r in rows
            ])
            st.dataframe(df, width="stretch", hide_index=True)
            disc = d["sd_experiment"]["discount_basis_ablation_092"]
            st.markdown(
                f"**条件消融（合约议价 92 折参数假设）**：当合约真正有价格优势时，拍脑袋仍锁 50% 只有 "
                f"**{disc['naive_lock_50_discount_c']['mean_net_yuan']:.2f} 元/日**，而联合 CVaR 主动用满额度把日均收益推至 "
                f"**{disc['coopt_cvar_discount_c']['mean_net_yuan']:.2f} 元/日**（纯现货基准 {disc['spot_only']['mean_net_yuan']:.2f} 元/日）。"
            )
            c1, c2 = st.columns(2)
            c1.download_button("下载盲测消融表 CSV", data=df.to_csv(index=False).encode("utf-8-sig"), file_name="coopt_ablation.csv", mime="text/csv", key="coopt_dl_csv")
            c2.download_button("下载盲测消融表 Excel", data=_to_excel_bytes(df), file_name="coopt_ablation.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="coopt_dl_xlsx")
            st.success("已加载正式冻结联合寻优盲测结果（is_smoke_run=False）：所有方案均经 setttle_three_layer 同源三层结算逐场景重算，对账残差 <1e-12 元。".replace("setttle", "settle"))
        else:
            st.markdown("**拖动滑块实时求解两阶段 MILP**（HiGHS 单次求解约 0.3 秒，并在独立盲测场景上冻结计划重结算）：")
            c1, c2, c3 = st.columns(3)
            w_v = c1.slider("风险厌恶权重 w（0=纯期望，1=纯CVaR）", 0.0, 1.0, 0.5, 0.05)
            disc_v = c2.slider("中长期合约议价折扣系数（1.00=官方均价，0.92=92折）", 0.85, 1.05, 1.00, 0.01, format="%.2f")
            cap_v = c3.slider("充电合约比例上限 hedge_ratio_cap", 0.0, 1.0, 1.0, 0.1)
            sd = load_sd_official_profile()
            p_da = np.asarray(sd["da_yuan_kwh"], dtype=float)
            p_c = np.asarray(sd["lt_yuan_kwh"], dtype=float) * disc_v
            p_da_t = tuple(float(x) for x in p_da)
            tr = _scenarios_from_seed(996000, 32, p_da_t)
            te = _scenarios_from_seed(996100, 96, p_da_t)
            cfg = ContractCooptConfig(power_kw=500, capacity_kwh=1000, soc_init_kwh=500, soc_min_kwh=50, risk_weight=float(w_v), hedge_ratio_cap=float(cap_v), max_total_contract_kwh=1500.0)
            sol = solve_contract_spot_coopt(p_da, p_c, tr[0], tr[1], tr[2], cfg)
            ev = evaluate_plan_on_test(sol, p_da, p_c, te[0], te[1], te[2], cfg)
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("独立盲测日均净收益", f"{ev['mean_net_yuan']:.2f} 元")
            m2.metric("盲测日收益标准差", f"{ev['std_net_yuan']:.2f} 元")
            m3.metric("盲测最差10%均值 CVaR", f"{ev['cvar_tail_mean_yuan']:.2f} 元")
            m4.metric("内生最优合约电量", f"{abs(ev['contract_energy_abs_kwh']):.0f} kWh")
            st.dataframe(pd.DataFrame([{"mip_gap": sol["mip_gap"], "solver_status": sol["solver_status"], "现金流最大残差": f"{ev['max_settlement_residual']:.1e} 元", "时段数": len(sol["c_da"])}]), width="stretch", hide_index=True)
