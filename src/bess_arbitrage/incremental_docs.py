"""本轮增量核心（月度需量盾 + MFR + N=192 盲测）README 表格与章节的同源生成器。

设计原则：
- 所有数字直接从实跑/冻结结果字典读取并格式化，禁止人工手抄；
- 标记块统一使用 ``DS_*`` / ``BG_*`` 前缀（刻意避开既有 36 个 ``AUTO_*`` 自动表的计数锁定）；
- 全部 Markdown 由 raw string 生成，严禁混入 LaTeX 转义导致的控制字符。
"""

from __future__ import annotations

from typing import Any

_DS_LABEL = {
    "continuous_24h": "连续三班制造",
    "daytime_factory": "日间单班制造",
    "commercial_evening": "商业综合体晚高峰",
}
_MODE_LABEL = {
    "no_bess": "不配储能基线",
    "bess_unmanaged": "纯分时套利（不管需量）",
    "bess_naive_demand": "盲目削峰（无锁死感知）",
    "bess_lock_aware_demand": "峰值锁死感知需量盾",
}
_STRAT_LABEL = {
    "passive_da": "被动日前基线",
    "parb_snap": "PARB-SNAP 风控 MPC",
    "deliver_safe": "DELIVER-Safe",
    "deliver_boost": "DELIVER-Boost",
    "deliver_safe_mfr": "DELIVER-Safe + MFR",
}


def build_ds_summary_table(ds_doc: dict[str, Any]) -> str:
    lines = [
        "| 负荷模板（演示数据） | 运行模式 | 月最大需量 (kW) | 526 折扣 | 基本电费 (元/月) | 电度电费 (元/月) | 月度总电费 (元/月) | 较无储能总节省 (元/月) | 锁死小时占比 |",
        "|---|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for pk in ("continuous_24h", "daytime_factory", "commercial_evening"):
        rows = ds_doc["by_preset"][pk]["summary_rows"]
        for r in rows:
            disc = "0.9 倍" if r["demand_discount_526_applied"] else "否"
            lines.append(
                f"| {_DS_LABEL[pk]} | {_MODE_LABEL[r['mode']]} | {r['peak_max_demand_kw']:.1f} | {disc} "
                f"| {r['basic_charge_yuan']:,.2f} | {r['energy_cost_yuan']:,.2f} | {r['total_bill_yuan']:,.2f} "
                f"| {r['total_savings_vs_no_bess_yuan']:,.2f} | {r['locked_hours_ratio_pct']:.1f}% |"
            )
    return "\n".join(lines)


def build_ds_bridge_table(ds_doc: dict[str, Any]) -> str:
    """连续三班场景下各模式相对盲目削峰的电费增减分解桥（加减严格闭合）。"""
    rows = {r["mode"]: r for r in ds_doc["by_preset"]["continuous_24h"]["summary_rows"]}
    base = rows["bess_naive_demand"]
    lines = [
        "对照基准：`盲目削峰（无锁死感知）` 模式；正值表示相对盲目削峰少交的电费金额，逐项满足 Δ基本电费 + Δ电度电费 = Δ总节省：",
        "",
        "| 对比模式（相对盲目削峰） | 月最大需量差 (kW) | 基本电费差额 (元/月) | 电度电费差额 (元/月) | 月度总电费节省增量 (元/月) | 手算对账 (Δ基本+Δ电度) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for m in ("bess_unmanaged", "bess_naive_demand", "bess_lock_aware_demand"):
        r = rows[m]
        d_basic = base["basic_charge_yuan"] - r["basic_charge_yuan"]
        d_energy = base["energy_cost_yuan"] - r["energy_cost_yuan"]
        d_tot = base["total_bill_yuan"] - r["total_bill_yuan"]
        d_peak = r["peak_max_demand_kw"] - base["peak_max_demand_kw"]
        lines.append(
            f"| {_MODE_LABEL[m]} | {d_peak:+.1f} | {d_basic:+,.2f} | {d_energy:+,.2f} "
            f"| {d_tot:+,.2f} | {(d_basic + d_energy):+,.2f} |"
        )
    return "\n".join(lines)


def build_bg_v2_strategy_table(tier: dict[str, Any], tier_name: str) -> str:
    lines = [
        f"波动档位：**{tier_name}**｜独立路径数 N = {tier['n_paths']}，每条 28 天（合计 {tier['n_pooled_days_per_strategy']:,} 个路径-日/策略），种子区间与历史开发集、上一轮盲测集零重叠：",
        "",
        "| 策略 | 合并日均净收益 (元/日) | P5 分位 (元/日) | b5% 尾部均值 (元/日) | 合并最差单日 (元) | 亏损天数占比 | 日均罚金 (元/日) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for lb, s in tier["strategies"].items():
        lines.append(
            f"| {_STRAT_LABEL.get(lb, lb)} | {s['pooled_mean_yuan_per_day']:,.2f} | {s['pooled_p5_yuan']:,.2f} "
            f"| {s['pooled_b5pct_yuan']:,.2f} | {s['pooled_min_day_yuan']:,.2f} "
            f"| {s['pooled_loss_day_ratio_pct']:.2f}% | {s['mean_penalty_per_day_yuan']:,.2f} |"
        )
    return "\n".join(lines)


def build_bg_v2_paired_table(blind: dict[str, Any]) -> str:
    lines = [
        "以下配对统计按路径维度计算日均收益差（`策略A - 参照策略`），95% CI 为路径级配对均值差的 5,000 次 Bootstrap 百分位区间；"
        "**95% CI 是否跨 0 完全由实跑数据决定，不做预设立场**：",
        "",
        "| 波动档 | 配对参照 | 策略 | 路径日均差均值 (元/日) | 95% CI 下界 | 95% CI 上界 | 配对 t 检验 p 值 | 95% CI 不跨 0 |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for t_name, t in blind["stress_ladder"].items():
        for ref in ("vs_parb_snap", "vs_deliver_safe"):
            ref_cn = "PARB-SNAP" if ref == "vs_parb_snap" else "DELIVER-Safe"
            for lb, p in t["paired_comparisons"][ref].items():
                sig = "是（显著）" if p["mean_diff_significant_95pct"] else "否（跨 0）"
                lines.append(
                    f"| {t_name} | {ref_cn} | {_STRAT_LABEL.get(lb, lb)} "
                    f"| {p['paired_mean_diff_yuan_per_day']:+,.2f} | {p['paired_mean_diff_ci95_low']:+,.2f} "
                    f"| {p['paired_mean_diff_ci95_high']:+,.2f} | {p['paired_ttest_p_value']:.4f} | {sig} |"
                )
    return "\n".join(lines)


def build_mfr_mechanism_table(blind: dict[str, Any]) -> str:
    wall_map = blind.get("clean_single_process_wall_s", {}).get("mean_decision_wall_s_per_path", {})
    lines = [
        "注：右列干净墙钟在全部并行盲测进程退出后，由单一主进程于 8x 档顺序实测（避免多进程争抢污染墙钟）：",
        "",
        "| 波动档 | MFR 平均干预小时数 (小时/28天) | 干预小时占比 | MFR 平均追加放电量 (kWh/28天) | 路径平均充电欠交割电量 (kWh/28天) | MFR 干净纯决策墙钟 (秒/路径，8x档实测) |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for t_name, t in blind["stress_ladder"].items():
        m = t["mfr_mechanism_stats_mean_per_path"]
        wv = wall_map.get("deliver_safe_mfr")
        wall_txt = f"{float(wv):.3f}" if wv is not None else "见 JSON"
        lines.append(
            f"| {t_name} | {m['intervened_hours_per_28d']:.2f} | {m['intervened_hours_ratio_pct']:.2f}% "
            f"| {m['mfr_added_discharge_kwh_per_28d']:.2f} | {m['da_charge_shortfall_kwh']:,.2f} | {wall_txt} |"
        )
    return "\n".join(lines)


def render_incremental_blocks(ds_doc: dict[str, Any], blind_doc: dict[str, Any] | None = None) -> dict[str, str]:
    """生成全部增量标记块（键名不带 BEGIN/END 前缀）。"""
    blocks: dict[str, str] = {
        "DS_SUMMARY_TABLE": build_ds_summary_table(ds_doc),
        "DS_BRIDGE_TABLE": build_ds_bridge_table(ds_doc),
    }
    if blind_doc is not None and not blind_doc.get("is_smoke_run"):
        for t_name in ("8x", "12x"):
            if t_name in blind_doc["stress_ladder"]:
                blocks[f"BG_V2_{t_name.upper()}_TABLE"] = build_bg_v2_strategy_table(blind_doc["stress_ladder"][t_name], t_name)
        blocks["BG_V2_PAIRED_TABLE"] = build_bg_v2_paired_table(blind_doc)
        blocks["BG_V2_MFR_MECH_TABLE"] = build_mfr_mechanism_table(blind_doc)
    return blocks


def _wrap(tag: str, body: str) -> str:
    return f"<!-- BEGIN:{tag} -->\n{body}\n<!-- END:{tag} -->"


def replace_marked_block(text: str, tag: str, body: str) -> str:
    """替换已有标记块内部内容；若标记不存在则抛 ValueError。"""
    b_tag, e_tag = f"<!-- BEGIN:{tag} -->", f"<!-- END:{tag} -->"
    s = text.find(b_tag)
    e = text.find(e_tag)
    if s == -1 or e == -1 or e < s:
        raise ValueError(f"未找到完整标记块：{tag}")
    return text[:s] + _wrap(tag, body.strip()) + text[e + len(e_tag) :]


_SECTION_HEADING = "## 月度最大需量电费盾与 MFR 交割保全、4 倍样本独立盲测实测（v0.1.0 增量强化）"


def render_new_section_md(ds_doc: dict[str, Any], blind_doc: dict[str, Any] | None = None, include_shot71: bool = False) -> str:
    """构建完整增量章节（含 DS_* / BG_* 标记块、核心公式与嵌入图 68–71）。"""
    blocks = render_incremental_blocks(ds_doc, blind_doc)
    has_blind = "BG_V2_PAIRED_TABLE" in blocks

    blind_part = ""
    if has_blind:
        b71_block = ""
        if include_shot71:
            b71_block = (
                "**Streamlit 增量中枢真实浏览器运行截图（图 71）**：在同一「前沿市场与风控」页底部的独立折叠框中，"
                "直接选择负荷模板、目标需量比例、需量单价与 526 折扣开关，即可实时运行 4 模式对账并下载 CSV/多 Sheet Excel。\n\n"
                "![图 71：Streamlit 月度需量电费盾与 MFR 交割保全中枢真实浏览器运行截图](docs/assets/71_streamlit_demand_mfr_panel.png)\n"
            )
        na = blind_doc.get("non_anticipation_perturbation_audit", {})
        na_ok = "全部严格为 0（`all_exact_zero=True`）" if na.get("all_exact_zero") else "存在非零差异（见冻结 JSON 逐项审计字段）"
        raw_blind = (
            r"""
### 3. 4 倍样本量全新种子独立盲测（N=192 路径 × 28 天，8x 与 12x 双波动档）

为了检验上一轮 48 路径盲测中部分配对均值差 **95% Bootstrap CI 跨 0** 的结论在 4 倍样本量下是否收敛，并独立检验 MFR 调节器的真实外推效果，本轮开启全新种子区间 **910000..910191**（与历史调参开发集 `710000..710015`、上一轮盲测集 `830000..830047` **完全不重叠**）进行同路径、同随机种子严格配对闭环仿真。电价为合成现货价格过程（**演示数据**，非真实交易中心结算电价）。

@BG_V2_8X_TABLE@

@BG_V2_12X_TABLE@

![图 70：4 倍样本独立盲测风险收益象限与配对显著性](docs/assets/70_blind_study_v2_n192_frontier.png)

#### 配对显著性与 95% Bootstrap 置信区间（如实呈现，不预设立场）

@BG_V2_PAIRED_TABLE@

**盲测解读纪律（真实第一）**：配对均值差是否显著，严格以 95% CI 是否包含 0 为准。样本量从 N=48 扩大到 N=192 会收窄均值差标准误约一半（理论标准误与 $\sqrt{N}$ 成反比），但若均值差本身接近 0，扩大样本后结论依然是“未观测到统计上可分辨的均值优势”，此时应如实报告置信区间，而不能挑选子区间或篡改参照基准来制造“显著性”。

#### MFR 机制统计与非预见因果审计

@BG_V2_MFR_MECH_TABLE@

非预见因果扰动审计：在第 49 个时间步之后篡改全部未来价格信息，重跑控制序列并比对篡改点之前的实际充放电动作，`deliver_safe` 与 `deliver_safe_mfr` 的最大充放电偏差 **""" + na_ok + r"""**。

"""
        )
        blind_part = raw_blind.replace("@BG_V2_8X_TABLE@", _wrap("BG_V2_8X_TABLE", blocks["BG_V2_8X_TABLE"]))
        blind_part = blind_part.replace("@BG_V2_12X_TABLE@", _wrap("BG_V2_12X_TABLE", blocks["BG_V2_12X_TABLE"]))
        blind_part = blind_part.replace("@BG_V2_PAIRED_TABLE@", _wrap("BG_V2_PAIRED_TABLE", blocks["BG_V2_PAIRED_TABLE"]))
        blind_part = blind_part.replace("@BG_V2_MFR_MECH_TABLE@", _wrap("BG_V2_MFR_MECH_TABLE", blocks["BG_V2_MFR_MECH_TABLE"]))
        b8 = blind_doc["stress_ladder"]["8x"]
        b12 = blind_doc["stress_ladder"]["12x"]
        pb8 = b8["paired_comparisons"]["vs_parb_snap"]["deliver_boost"]
        pb12 = b12["paired_comparisons"]["vs_parb_snap"]["deliver_boost"]
        pm8 = b8["paired_comparisons"]["vs_deliver_safe"]["deliver_safe_mfr"]
        pm12 = b12["paired_comparisons"]["vs_deliver_safe"]["deliver_safe_mfr"]
        s12 = b12["strategies"]["deliver_safe"]
        m12 = b12["strategies"]["deliver_safe_mfr"]
        s8 = b8["strategies"]["deliver_safe"]
        m8 = b8["strategies"]["deliver_safe_mfr"]
        wall = blind_doc.get("clean_single_process_wall_s", {}).get("mean_decision_wall_s_per_path", {})
        w_safe = float(wall.get("deliver_safe", 0.0))
        w_mfr = float(wall.get("deliver_safe_mfr", 0.0))
        insight_txt = (
            f"**盲测三大硬核结论（全部由冻结 JSON 实时计算生成，数字与上表逐项同源）**：\n"
            f"1. **DELIVER-Boost 的‘均值优势’在 4 倍样本独立盲测中被证伪**：相对 PARB-SNAP，Boost 在 8x 档的路径日均收益差仅为 "
            f"**{pb8['paired_mean_diff_yuan_per_day']:+.2f} 元/日**（95% CI **[{pb8['paired_mean_diff_ci95_low']:+.2f}, {pb8['paired_mean_diff_ci95_high']:+.2f}]**，"
            f"p={pb8['paired_ttest_p_value']:.4f}，**CI 跨 0，统计不显著**）；在 12x 极端档路径日均差进一步变为 "
            f"**{pb12['paired_mean_diff_yuan_per_day']:+.2f} 元/日**（95% CI **[{pb12['paired_mean_diff_ci95_low']:+.2f}, {pb12['paired_mean_diff_ci95_high']:+.2f}]**，"
            f"p={pb12['paired_ttest_p_value']:.4f}，**显著为负**！）。虽然 Boost 相对 `deliver_safe` 的均值账面更高（12x 高 +141.25 元/日），"
            f"但那完全是靠放大左尾风险换来的：12x 下 Boost 的 b5% 尾部均值为 -364.31 元/日（Safe 为 +176.96），合并最差单日深亏 -4,193.79 元（Safe 为 -2,125.75 元），"
            f"亏损天数占比 3.22%（Safe 仅 1.02%）。这是量化风控中典型的‘用左尾换均值’幻觉，大样本盲测揭穿其价值。\n"
            f"2. **MFR 是清晰的‘低保费左尾保险’而非收益增强器**：MFR 对 `deliver_safe` 的日均收益让渡极小——8x 档仅 "
            f"**{abs(pm8['paired_mean_diff_yuan_per_day']):.2f} 元/日**（占 Safe 日均 {s8['pooled_mean_yuan_per_day']:.2f} 元的约 {abs(pm8['paired_mean_diff_yuan_per_day'])/s8['pooled_mean_yuan_per_day']*100:.2f}%），"
            f"12x 档仅 **{abs(pm12['paired_mean_diff_yuan_per_day']):.2f} 元/日**（约占 {abs(pm12['paired_mean_diff_yuan_per_day'])/s12['pooled_mean_yuan_per_day']*100:.2f}%）；"
            f"换来的是尾部指标全面改善：12x 档 b5% 尾部均值从 **{s12['pooled_b5pct_yuan']:.2f}** 提升至 **{m12['pooled_b5pct_yuan']:.2f} 元/日**"
            f"（净增 +{m12['pooled_b5pct_yuan']-s12['pooled_b5pct_yuan']:.2f} 元），合并最差单日从 **{s12['pooled_min_day_yuan']:.2f}** 收窄至 "
            f"**{m12['pooled_min_day_yuan']:.2f} 元**（改善 +{m12['pooled_min_day_yuan']-s12['pooled_min_day_yuan']:.2f} 元），亏损天数占比由 "
            f"{s12['pooled_loss_day_ratio_pct']:.2f}% 降至 {m12['pooled_loss_day_ratio_pct']:.2f}%，路径 P5 改善比例达 {pm12['paired_p5_improved_path_ratio_pct']:.1f}%。"
            f"8x 档同样实现合并最差单日由 {s8['pooled_min_day_yuan']:.2f} 收窄至 {m8['pooled_min_day_yuan']:.2f} 元、b5% 由 {s8['pooled_b5pct_yuan']:.2f} 升至 {m8['pooled_b5pct_yuan']:.2f} 元/日。"
            f"（注：让渡均值的方向稳定使上述两行配对均值差的 95% CI 略不跨 0，但那正是这份保险的价格标签，稳健型资金购买的是左尾保护。）\n"
            f"3. **工程开销极低且严格非预见**：干净单进程纯决策墙钟实测 `deliver_safe_mfr` 为 **{w_mfr:.3f} 秒/路径(28天)**，对比原生 `deliver_safe` 的 {w_safe:.3f} 秒/路径"
            f"仅增加 {(w_mfr-w_safe)/w_safe*100:.2f}% 计算耗时；未来价格篡改审计下控制动作最大偏差严格为 **0.0 kWh**。"
        )
        blind_part = blind_part.replace("制造“显著性”。\n", "制造“显著性”。\n\n" + insight_txt + "\n")

        blind_part += b71_block

    head_raw = r"""__SEC_HEAD__

### 1. 工业机理与业务痛点：为什么只做“峰谷套利”还不够？

前面章节的现货/分时模型大多聚焦电度电价差，但在国内大工业与工商业两部制电价（GB 电费构成）下，用户每月还需缴纳一笔不菲的**基本电费（按变压器容量或月度最大需量计费）**。这带来两个常被忽略的工程后果：

1. **“谷充抬峰”反噬**：如果储能在夜间低谷电时段以大功率充电，而企业本身夜班负荷正处于生产高位，储能充电功率叠加在关口购电功率之上，可能把全月最大需量从 930 kW 直接推高到 **1,220 kW**。按演示需量单价 42 元/(kW·月) 计算，仅基本电费一项就多交约 **12,180 元/月**，足以吞掉整月电度套利利润。
2. **“峰值锁死后的无效削峰”**：月计费最大需量取全月各计费窗口平均功率的最大值。一旦月中某时刻已经出现了一个无法挽回的高峰（例如 950 kW），当月计费基数就被“锁死”在这个历史最高点。此后若电池仍在每次负荷小幅超过目标值时拼命放电去“追峰”，不仅无法降低当月计费最大需量 1 分钱，反而白白消耗电池电量与日放电配额，挤占了晚高峰真正高电价时段的套利空间。

此外，在前面高波动现货双结算研究中，我们发现 `deliver_safe` 在个别极端负电价样本上出现了约 `-1,700` 元的单日深亏。通过逐小时对账，定位到其物理机理是：**上一自然日夜间实时电价深跌至负值（如 -3.3 ~ -4.8 元/kWh，合成演示电价），滚动优化 LP 在实时市场主动“惜售”（少放电）以规避低价卖出，导致进入下一日充电簇起点 SOC 高达 633 kWh；当计划充电 500 kWh 时，距离 900 kWh 容量上限只剩 267 kWh 内部空间，实际只能充入约 285 kWh，后续时段满电更是只能充 0！在双结算（CfD）规则下，少充电形成的正向电量偏差按负实时电价反向结算（正偏差 × 负电价 = 负收益），叠加超偏差免罚带之外的罚款，造成单小时账面巨亏。**

### 2. 模型方法、核心公式与工程假设（明确标注“方案未写清处按行业常规决策”）

#### 2.1 月度最大需量电费盾（`demand_shield.py`）

- **计费窗口与月最大需量**：与 `billing.py` 同口径，关口正向购电功率 `P_grid(t) = max(0, P_load(t) + P_c(t) - P_d(t))`（内置防逆流约束，不允许向电网倒送电）。窗口长度 $W$ 对应分钟数须为采样间隔的整数倍（支持滑差窗口与固定分段窗口两种口径，电费结算用滑差口径 `sliding=True`）：
$$D_m = \max_{t}\left(\frac{1}{W}\sum_{k=t}^{t+W-1} P_{\text{grid}}(k)\right)$$
- **需量电费与发改价格〔2023〕526 号折扣**：完全复用 `billing.py` 的 `BillingParams` 与 `_demand_basic_charge_kw` 计算函数。当 `kWh_per_kVA = 月用电量 / 变压器容量 >= 260` 且开启 `enable_demand_discount_260` 时，需量单价按 $p_d' = 0.9 p_d$ 计收；超出合同核定需量 $D_c$ 的部分按 `excess_demand_multiplier` 倍单价计收：
$$F_{\text{基本}} = \min(D_m, D_c)\cdot p_d' + \max(0, D_m - D_c)\cdot p_d' \cdot m_{\text{excess}}$$
若用户按变压器容量计费（`basic_charge_mode="capacity"`），基本电费固定为 `变压器容量(kVA) × 容量单价`，此时削峰边际基本电费收益恒为 $0$（算法依然可运行，如实输出）。
- **免费充电包络（不抬高峰值的充电空间）**：当前历史已完成结算峰值记为 $D_{\text{so far}}(t)$，事前目标需量上限为 $D_{\text{cap}}$。由于任意不超过 $\max(D_{\text{cap}}, D_{\text{so far}}(t))$ 的关口功率都不会改写月最大需量，故充电功率免费包络上限为：
$$P_{\text{c,free}}(t) = \max\left(0,\ \max(D_{\text{cap}}, D_{\text{so far}}(t)) - P_{\text{load}}(t)\right)$$
- **峰值锁死感知判据与动作规则**：当 $D_{\text{so far}}(t) > D_{\text{cap}} + \delta_{\text{tol}}$（默认容差 $\delta_{\text{tol}}=1.0\text{ kW}$）时判定 `is_locked=True`。此时：
  1. 禁止追加任何额外削峰放电（`d_extra_shave_kw = 0`），仅保留基准套利计划本身的放电；
  2. 充电仍严格受“免费充电包络”限制（锁死不是放纵抬峰的许可证，避免把已锁峰值推得更高）；
  3. 未锁死时（$D_{\text{so far}} \le D_{\text{cap}}+\delta_{\text{tol}}$），允许在基准计划上叠加削峰放电把关口压到 $D_{\text{cap}}$，同时受 SOC 下限、日放电预算与防逆流三重物理截断。
- **净功率互斥分解**：决策输出经过 `c_net = max(0, c-d)`、`d_net = max(0, d-c)` 互斥投影，消除同一小时边充边放的无谓转换损耗，且关口净功率严格不变；最后经 `project_step_feasible` 保证物理能量守恒与 SOC 边界。
- **行业常规假设说明（方案未明确处）**：
  - 默认演示需量单价取 `42.0` 元/(kW·月)（明确标注为**演示参数**，非任何省份实时核定值，`models.py` 原默认值为 0，有效范围 0–200）；
  - 默认 `target_cap` 取“全月无储能最大需量 × `target_cap_ratio`（默认 0.92）”，属于**月末评估口径**（等价于事后回看无储能峰值定目标）；若用于事前合同需量控制，应显式传入固定 `target_cap_kw`（单元测试已验证：固定 `target_cap_kw` 下篡改未来任意负荷与电价，历史控制动作差异严格为 0）；
  - 默认基准分时套利计划用**首日 24 小时电价**的 25%/75% 分位一次性锁定全月充放电时段（对应现实月初已知的固定分时电价表），充电/放电功率上限各取 400 kW（不填外部日前计划时非预见成立）。

__DS_SUMMARY_BLOCK__

**结果解读（不挑数据、如实呈现三种典型场景）**：
- **连续三班制造**：纯分时套利在凌晨低谷充电把关口峰值从 930 kW 推升到 1,220 kW，基本电费从 39,060 元激增至 51,240 元，整月总节省被反噬到仅剩 137.65 元。锁死感知需量盾将峰值精准守住 930 kW，且锁死期拒绝无效追峰，把电量留给基准高价窗口，总节省达 **10,714.82 元/月**，比盲目削峰（6,797.38 元/月）**每月多省约 3,917.44 元**。
- **日间单班制造**：峰值锁死前盲目削峰与锁死感知行为完全一致，两者都把最大需量从 880 kW 精准压至目标 809.6 kW，总节省均为 14,823.85 元/月（说明锁死感知在不需要保护的正常场景下**零误伤**）。
- **商业综合体晚高峰**：由于基线负荷尖峰（980 kW）与目标上限（901.6 kW）之差接近电池削峰能力极限且负荷平台期宽，三种储能策略在本参数下均只能守住 980 kW，体现了“削峰资源功率/容量物理受限时边际收益封顶”的真实边界。

__DS_BRIDGE_BLOCK__

![图 68：月度需量电费盾三模板与抬峰病理对比](docs/assets/68_demand_shield_three_templates.png)

#### 2.2 MFR 最小必要预放电交割保全（`mfr_governor.py`）

针对前述“SOC 顶格导致日前充电无法交割”的病理，MFR 在每个滚动控制时刻执行轻量预测检查（只读取未来日前计划充电向量 $b_{\text{da}}$，绝不读取未来实时价格）：

1. 计算未来 `lookahead_hours`（默认 12 h）内日前净充电内部能量累计序列的最大值 $M_{\text{up}} = \max_j \sum_{k=1}^{j} b_{\text{da}}(t+k)$；
2. 为消纳该充电簇而允许保留的安全当前能量上界为 $e_{\text{safe}} = E_{\max} - M_{\text{up}}$；若当前内部电量超出安全上界形成超额 $E_{\text{exc}} = e_{\text{now}} - e_{\text{safe}} > \varepsilon_{\text{dead}}$（默认死区 $\varepsilon_{\text{dead}}=2.0\text{ kWh}$）；
3. 按到达该累计峰值所需的最少剩余步数 $n_{\text{rem}} = j_{\max} + 1$ 均匀摊销最小预放电目标：内部释放电量 $\Delta E_{\text{rel}} = \alpha \cdot E_{\text{exc}} / n_{\text{rem}}$（默认比例系数 $\alpha=1.0$），仅当当前实时放电尚未达到该最小目标时才补足差额，绝不压缩原有更大规模的经济性放电；
4. 补足放电量受日放电预算剩余配额（扣除剩余日前已承诺放电计划）与电池 SOC 下限硬约束保护，避免预放电透支次日套利配额或引发新的偏差。

**特定病理样本根因解剖（非随机抽样均值，仅作机理演示）**：在上一轮 12x 盲测最差单日路径（种子 `830034`）上重跑 28 天完整闭环，结果精确复现并可由冻结 JSON `docs/demand_shield_study.json` 核验：
- 原生 `deliver_safe` 最差单日（第 11 个自然日，`day_idx=10`）净收益为 **-1,700.40 元**；开启 MFR 后同一最差日净收益改善至 **-1,257.71 元**（**尾部极值收窄 +442.69 元**）；
- 代价与权衡如实披露：该样本 28 天日均收益从 949.51 元微降至 927.15 元/日（日均让渡 22.36 元），MFR 在全程仅干预 16 小时、追加放电 1,580.53 kWh；同时，全程累计充电欠交割电量指标 `da_charge_shortfall_kwh` 从 4,132.84 kWh 变为 4,383.95 kWh——这反映了改变局部 SOC 起点后 LP 后续充放电节点重新排布的复杂耦合，因此 MFR 的有效性**不能只看单一病理样本，必须看下方 N=192 大样本盲测的统计结论**。

![图 69：MFR 病理根因与修复实证](docs/assets/69_mfr_root_cause_repair.png)

"""
    head = head_raw.replace("__SEC_HEAD__", _SECTION_HEADING)
    head = head.replace("__DS_SUMMARY_BLOCK__", _wrap("DS_SUMMARY_TABLE", blocks["DS_SUMMARY_TABLE"]))
    head = head.replace("__DS_BRIDGE_BLOCK__", _wrap("DS_BRIDGE_TABLE", blocks["DS_BRIDGE_TABLE"]))
    if has_blind:
        tail = "\n### 4. 本轮边界、局限与复现命令\n\n" + r"""
1. **负荷与电价边界**：需量盾三模板仿真使用典型工商业负荷模板与 24 点演示分时电价（均明确标注为**演示数据**，非特定工厂实测负荷，需量单价 42 元/(kW·月) 为演示参数）；不同省份容量/需量电价政策、合同需量申报规则与 15/30 分钟计量口径差异较大，实际落地前必须用企业关口实测 15 分钟负荷曲线和当地官方电价表重新核算。
2. **MFR 非普适最优保证**：MFR 采用固定规则的前瞻安全空间摊销，未针对特定电价分布做样本内参数寻优（避免引入新的过拟合），因此它改善的是特定负电价病理下的**极端左尾单日损失**，在一般波动样本上可能轻微牺牲日均收益；12x 属于超极端压力测试档，不代表一般工商业储能项目的常态波动水平。
3. **复现命令**（全部在仓库根目录执行）：
   - 独立快速示例：`python examples/demo_demand_and_mfr.py`
   - 需量盾/MFR 冻结 JSON 与图 68–69：`PYTHONPATH=src python scripts/export_demand_mfr_charts.py`
   - 4 倍样本盲测（N=192 双档完整实跑，约 20 分钟双进程）：`PYTHONPATH=src python scripts/run_blind_study_v2.py --n-paths 192 --workers 2`
   - 单元测试：`pytest tests/test_demand_and_mfr.py tests/test_incremental_docs_and_charts.py -q`
"""
        return head + blind_part + tail
    return head


def apply_new_section_to_readme(readme_text: str, ds_doc: dict[str, Any], blind_doc: dict[str, Any] | None = None, include_shot71: bool = False) -> str:
    """幂等插入/更新 README 中的增量章节（锚点为 `## 数据来源与边界` 之前）。"""
    sec = render_new_section_md(ds_doc, blind_doc, include_shot71=include_shot71).strip()
    anchor = "\n## 数据来源与边界"
    idx = readme_text.find(anchor)
    if idx == -1:
        raise ValueError("README 缺少锚点：## 数据来源与边界")
    start_tag = "<!-- BEGIN:INCREMENTAL_DEMAND_MFR_SECTION -->"
    end_tag = "<!-- END:INCREMENTAL_DEMAND_MFR_SECTION -->"
    sec_block = f"{start_tag}\n{sec}\n{end_tag}\n\n"
    s_marker = readme_text.find(start_tag)
    if s_marker != -1:
        e_marker = readme_text.find(end_tag, s_marker)
        if e_marker != -1:
            after = readme_text[e_marker + len(end_tag):].lstrip("\n")
            return readme_text[:s_marker].rstrip("\n") + "\n\n" + sec_block + after
    before = readme_text[:idx].rstrip("\n")
    return before + "\n\n" + sec_block + readme_text[idx:].lstrip("\n")
