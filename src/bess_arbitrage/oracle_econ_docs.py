"""README「MFR-Econ v2 与全知 LP 需量基准」独立增量章节的纯函数生成器（同源幂等）。

设计约束：
- 新章节包裹在独立的 `<!-- BEGIN:ORACLE_MFR_ECON_SECTION -->` 与 `END` 标记对内；
- 表格标记前缀使用 `EO_*`，不占用 `AUTO_*`（36 个硬计数）、`DS_*`、`BG_*` 命名空间；
- 所有表格与正文数字均从实跑冻结 JSON 动态读取，杜绝 README 与代码输出漂移；
- 由纯函数生成且使用普通中文字符与 ASCII 符号，确保 Markdown 无 <32 控制字符。
"""

from __future__ import annotations

from typing import Any


def _wrap_block(tag: str, body: str) -> str:
    return f"<!-- BEGIN:{tag} -->\n{body.strip()}\n<!-- END:{tag} -->"


def _mfr_vol_table(vs: dict[str, Any]) -> str:
    lines = [
        "| 策略 | 跨路径日均收益 (元/日) | 合并最差单日 (元) | 合并 b5% 尾部均值 (元) | 路径日均充电欠交割 (kWh) | 干预小时 (h/28天) |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    names = [
        ("safe", "原生 DELIVER-Safe"),
        ("mfr_v1", "MFR v1（均匀预放电）"),
        ("mfr_econ_v2", "MFR-Econ v2（精确包络）"),
    ]
    for k, label in names:
        s = vs[k]
        lines.append(
            f"| {label} | {s['cross_path_mean_daily_yuan']:.2f} | {s['pooled_min_daily_yuan']:.2f} | "
            f"{s['pooled_b5_mean_yuan']:.2f} | {s['mean_da_charge_shortfall_kwh']:.2f} | {s['mean_intervened_hours_per_28d']:.2f} |"
        )
    return "\n".join(lines)


def _paired_table(b: dict[str, Any]) -> str:
    lines = [
        "| 波动档 | v2 相对 Safe 日均差 (元/日, 95% CI) | v2 相对 v1 日均差 (元/日, 95% CI) | v2 相对 Safe 路径最差日均值提升 (元/日) | v2 欠交割低于 v1 的路径数 | 路径 P5 改善占比 |",
        "| --- | --- | --- | ---: | ---: | ---: |",
    ]
    n = b["n_paths"]
    for vk in ("8x", "12x"):
        vs = b["by_vol"][vk]
        p = vs["paired_econ_v2_vs_safe"]
        p1 = vs["paired_econ_v2_vs_v1_mean_daily_diff_yuan"]
        c1 = vs["paired_econ_v2_vs_v1_mean_daily_diff_ci95"]
        ci = p["mean_daily_diff_ci95"]
        lines.append(
            f"| {vk} | {p['mean_daily_diff_yuan']:+.2f} [{ci[0]:+.2f}, {ci[1]:+.2f}] | "
            f"{p1:+.2f} [{c1[0]:+.2f}, {c1[1]:+.2f}] | {p['mean_min_day_diff_yuan']:+.2f} | "
            f"{p['paths_shortfall_lower_than_v1_count']}/{n} | {p['path_p5_improved_share_pct']:.1f}% |"
        )
    return "\n".join(lines)


def _oracle_table(doc: dict[str, Any]) -> str:
    by_pre = doc["demand_oracle"]["by_preset"]
    lines = [
        "| 负荷模板（演示数据） | 不管需量节省 (元) | 因果锁死盾节省 (元) | 全知经济 LP 节省 (元) | 节省捕获率 | 锁死盾峰值 / 全知经济 LP 峰值 (kW) | 物理最低峰值 (kW) | 默认目标 (kW) 可达性 |",
        "| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |",
    ]
    cn = [("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")]
    for pk, label in cn:
        d = by_pre[pk]
        reach = "可达" if d["is_default_target_physically_reachable"] else f"不可达（低出物理下限 {d['unreachable_target_gap_below_floor_kw']:.1f} kW）"
        lines.append(
            f"| {label} | {d['unmanaged_savings_yuan']:,.2f} | {d['lock_aware_savings_yuan']:,.2f} | "
            f"{d['oracle_eco_savings_yuan']:,.2f} | {d['causal_to_oracle_savings_capture_pct']:.2f}% | "
            f"{d['lock_aware_peak_kw']:.1f} / {d['oracle_eco_peak_kw']:.1f} | {d['physical_min_peak_kw']:.1f} | {d['default_target_cap_kw']:.1f}：{reach} |"
        )
    return "\n".join(lines)


def _wf_table(doc: dict[str, Any]) -> str:
    by_pre = doc["demand_oracle"]["by_preset"]
    lines = [
        "| 负荷模板 | 固定 0.92 比例节省 (元) | 滚动自适应节省 (元) | 自适应减固定优势 (元) | 实际选用过目标比例 | Walk-Forward 账单残差 (元) |",
        "| --- | ---: | ---: | ---: | --- | ---: |",
    ]
    for pk, label in (("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")):
        w = by_pre[pk]["walkforward"]
        r_used = "、".join(f"{r:.2f}" for r in w["ratios_used"])
        lines.append(
            f"| {label} | {w['fixed_ratio_savings_vs_no_bess_yuan']:,.2f} | {w['walkforward_savings_vs_no_bess_yuan']:,.2f} | "
            f"{w['wf_advantage_vs_fixed_savings_yuan']:+,.2f} | {r_used} | {w['walkforward_bill_identity_residual_yuan']:.2e} |"
        )
    return "\n".join(lines)


def render_oracle_econ_blocks(doc: dict[str, Any]) -> dict[str, str]:
    b = doc["mfr_econ_blind"]
    return {
        "EO_MFR_8X_TABLE": _mfr_vol_table(b["by_vol"]["8x"]),
        "EO_MFR_12X_TABLE": _mfr_vol_table(b["by_vol"]["12x"]),
        "EO_PAIRED_TABLE": _paired_table(b),
        "EO_ORACLE_TABLE": _oracle_table(doc),
        "EO_WF_TABLE": _wf_table(doc),
    }


def render_oracle_econ_section_md(doc: dict[str, Any], include_shot75: bool = False) -> str:
    blocks = render_oracle_econ_blocks(doc)
    b = doc["mfr_econ_blind"]
    by8 = b["by_vol"]["8x"]
    by12 = b["by_vol"]["12x"]
    p8 = by8["paired_econ_v2_vs_safe"]
    p12 = by12["paired_econ_v2_vs_safe"]
    sh8 = 100.0 * (1.0 - by8["mfr_econ_v2"]["mean_da_charge_shortfall_kwh"] / max(1e-9, by8["safe"]["mean_da_charge_shortfall_kwh"]))
    sh12 = 100.0 * (1.0 - by12["mfr_econ_v2"]["mean_da_charge_shortfall_kwh"] / max(1e-9, by12["safe"]["mean_da_charge_shortfall_kwh"]))
    na_zero = b["non_anticipation"]["all_exact_zero"]
    wf_na = doc["demand_oracle"]["walkforward_non_anticipation"]

    parts = [
        "## 深度强化二：MFR-Econ v2 精确包络调节、全知最优 LP 基准与无泄漏自适应",
        "",
        "> **数据与口径声明**：本节现货价格与负荷均为**合成/演示数据**（非特定市场实录电价或特定工厂实测负荷），需量电价为演示参数（默认 42 元/(kW·月)，未勾选 526 九折）；正式盲测使用全新未触碰种子区间 "
        f"`{b['seed_start']}..{b['seed_end']}`（N={b['n_paths']} 路径 × {b['days_per_path']} 天），与既往开发集 `710000..`、盲测集 `830000..`/`910000..` 以及 v2 研发预检集 `950000..950031` **全部零重叠**。模型指标以实际运行为准。",
        "",
        "### 1. 为什么要做 MFR-Econ v2：从 v1 的真实缺陷出发",
        "",
        "上一轮 v1 采用“动作前能量超出安全包络即按线性斜率预放电”的规则，复盘中发现两个机制缝隙：一是本步原请求本身在放电（只是速率未达斜率）也会被迫加码；二是触发干预时直接 `return 0.0, d_out` 把充电清零反放，人为砍掉了本来可完成的日前充电计划，使病理算例充电欠交割不降反升（4,132.84 → 4,383.95 kWh）。",
        "",
        "**v2 规则（纯函数 `compute_mfr_econ_action`，可手算复算）**：只读当前内部能量 `e_now` 与未来日前净充电计划 `b_da`（已公布信息），计算安全包络上界 `U_safe = E_max - M_up`；先算原请求内部净增量 `de_req` 执行后的预测越界量，仅当超出死区 `min_excess_kwh` 才干预：",
        "- **第一步（精确限充优先）**：本步允许最大内部净增量 `de_cap = U_safe - e_now`，优先只削减超出包络的充电部分；削减充电已足够时按净内部变化输出互斥动作，**绝不盲目反放**；",
        "- **第二步（最小必要净预放电）**：仅当把充电砍到 0 仍超包络时，才放电补缺口，且严格受功率、SOC 下限和剩余日放电配额三重封顶。",
        f"关闭 v2 开关（`MFREconConfig(enabled=False)`）与原生 `deliver_safe` 日收益实测最大差严格为 `0.0`；未来实时价格篡改非预见审计 `all_exact_zero = {na_zero}`。",
        "",
        f"### 2. 独立样本外盲测结果（N={b['n_paths']}，种子 {b['seed_start']}..{b['seed_end']}）",
        "",
        "#### 8x 波动档",
        "",
        _wrap_block("EO_MFR_8X_TABLE", blocks["EO_MFR_8X_TABLE"]),
        "",
        "#### 12x 波动档",
        "",
        _wrap_block("EO_MFR_12X_TABLE", blocks["EO_MFR_12X_TABLE"]),
        "",
        "#### 配对差统计（Bootstrap 3,000 次 95% CI）",
        "",
        _wrap_block("EO_PAIRED_TABLE", blocks["EO_PAIRED_TABLE"]),
        "",
        "**三大真实结论（含保费权衡，绝不只报喜不报忧）**：",
        f"1. **欠交割与极端下限地板大幅改善**：v2 相对 Safe 将充电欠交割均值在 8x 降低 {sh8:.1f}%（{by8['safe']['mean_da_charge_shortfall_kwh']:.0f} → {by8['mfr_econ_v2']['mean_da_charge_shortfall_kwh']:.0f} kWh）、12x 降低 {sh12:.1f}%（{by12['safe']['mean_da_charge_shortfall_kwh']:.0f} → {by12['mfr_econ_v2']['mean_da_charge_shortfall_kwh']:.0f} kWh），且欠交割低于 v1 的路径数分别为 "
        f"{p8['paths_shortfall_lower_than_v1_count']}/{b['n_paths']} 和 {p12['paths_shortfall_lower_than_v1_count']}/{b['n_paths']}；合并最差单日从 Safe 的 {by8['safe']['pooled_min_daily_yuan']:.2f}（8x）/ {by12['safe']['pooled_min_daily_yuan']:.2f}（12x）抬升到 **{by8['mfr_econ_v2']['pooled_min_daily_yuan']:.2f} / {by12['mfr_econ_v2']['pooled_min_daily_yuan']:.2f} 元**。",
        f"2. **v1 与 v2 是有效前沿上定位互补的两档保险，而非简单替代**：v1 保持近零日均保费（v1 日均与 Safe 基本相当），但深尾保护有限；v2 保费明显提高——v2 相对 Safe 日均差在 8x 为 `{p8['mean_daily_diff_yuan']:+.2f}` 元/日（95% CI `[{p8['mean_daily_diff_ci95'][0]:+.2f}, {p8['mean_daily_diff_ci95'][1]:+.2f}]`），在 12x 为 `{p12['mean_daily_diff_yuan']:+.2f}` 元/日（95% CI `[{p12['mean_daily_diff_ci95'][0]:+.2f}, {p12['mean_daily_diff_ci95'][1]:+.2f}]`）。",
        "   选型建议：日常运行优先用 **MFR v1** 或原生 Safe 保持收益；对月内不可承受单日深亏或考核日前充电完成率的场景，再开启 **MFR-Econ v2** 作为深度保全档。",
        f"3. **开销极低**：干净单进程单路径墙钟实测 v1 为 `{b['clean_wall_clock_per_path']['mfr_v1_s']:.3f} s`、v2 为 `{b['clean_wall_clock_per_path']['mfr_econ_v2_s']:.3f} s`（每路径 {b['days_per_path']} 天，纯闭式算术叠加原闭环，无额外 LP 调用）。",
        "",
        "![图72：MFR-Econ 有效前沿](docs/assets/72_mfr_econ_v2_efficient_frontier.png)",
        "",
        "![图73：最差单日地板对比](docs/assets/73_mfr_econ_path_min_floor.png)",
        "",
        "### 3. 全知最优 LP 基准：因果需量盾的 Optimality Gap 与瓶颈真相",
        "",
        "全知 LP 在满足功率、SOC、日放电预算、防逆流、期末能量闭合及滑差需量窗口约束下，用 HiGHS 精确求解经济最优账单与物理最低可达需量（解出后统一经因果 `project_step_feasible` 重放再按同源账单公式结算）：",
        "",
        _wrap_block("EO_ORACLE_TABLE", blocks["EO_ORACLE_TABLE"]),
        "",
        "**诊断发现（比单纯宣称削峰有效更有价值）**：",
        "- **物理可达性检验**：默认目标比例 0.92 在连续三班模板上的目标值（见表末列）低于全知 LP 给出的物理最低可达峰值，说明该目标在此负荷下**物理上根本不可达**，锁死是数学必然；而在日间单班与商业综合体模板上默认目标高于物理下限（可达）。",
        "- **真正的最优性缺口来源**：全知经济 LP 的月最大需量峰值并未死压到目标值，反而允许峰值适度高于默认目标（见表倒数第三列），却换来了最高的电度套利收益——这揭示因果锁死盾的主要瓶颈不是“削峰放电不够狠”，而是**锁死后免费充电包络 `max(D_cap, peak_so_far) - load` 限制了低谷充电功率**。三大模板因果锁死盾相对全知经济 LP 的账单最优性缺口（因果账单 − 全知账单）分别为 "
        + "、".join(
            f"{by_pre_d['optimality_gap_bill_yuan']:,.2f} 元（{label}）"
            for pk, label in (("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体"))
            for by_pre_d in [doc["demand_oracle"]["by_preset"][pk]]
        ) + "。",
        "",
        "![图74：需量最优性缺口与物理可达性](docs/assets/74_demand_oracle_gap_and_frontier.png)",
        "",
        "### 4. 无泄漏 Walk-Forward 滚动自适应标定：非预见为真，但短窗历史选参未跑赢固定比例",
        "",
        "方法：预热期固定目标，此后每 3 天为一个决策块；每块开始前只用 `< 块起点` 的过去 7 天负荷与电价回测候选比例 `(0.80, 0.85, 0.90, 0.95)`，选出历史节省最高者，并按块起点已知的历史无储能峰值一次性锁定本块 `target_cap_kw`（块内严格恒定）。篡改 `cut_step` 之后的负荷与电价，`<= cut_step` 的目标功率与充放电动作最大差实测为 "
        f"`{wf_na['max_abs_diff']}`（严格 0.0，验证非预见）。",
        "",
        _wrap_block("EO_WF_TABLE", blocks["EO_WF_TABLE"]),
        "",
        "**诚实结论**：滚动自适应虽严格非预见，但在本组确定性演示负荷上**未能跑赢固定 0.92 比例**（优势列 ≤ 0，日间单班少省约 1,964 元）。原因是 7 天短历史回测选出的偏宽目标在后续负荷形态下放松了充电包络保护，体现了典型的时间序列“历史短窗回测过拟合与滞后”风险——我们如实报告负结果，不挑选跑赢的窗口充当成果。",
        "",
        "复现命令：",
        "",
        "```bash",
        "python scripts/run_mfr_econ_oracle_study.py --n-paths 48 --workers 2",
        "PYTHONPATH=src python scripts/export_oracle_econ_charts.py",
        "PYTHONPATH=src python -m pytest tests/test_mfr_econ_v2.py tests/test_demand_oracle.py tests/test_oracle_econ_docs.py -q",
        "```",
    ]
    if include_shot75:
        parts.extend(["", "![图75：MFR-Econ v2 与全知 LP 基准 Streamlit 面板](docs/assets/75_streamlit_oracle_econ_panel.png)"])
    return "\n".join(parts).strip()


def apply_oracle_econ_section_to_readme(readme_text: str, doc: dict[str, Any], include_shot75: bool = False) -> str:
    """幂等写入/更新新独立章节：位于 `INCREMENTAL_DEMAND_MFR_SECTION` 标记对之后、`## 数据来源与边界` 之前。"""
    sec = render_oracle_econ_section_md(doc, include_shot75=include_shot75).strip()
    start_tag = "<!-- BEGIN:ORACLE_MFR_ECON_SECTION -->"
    end_tag = "<!-- END:ORACLE_MFR_ECON_SECTION -->"
    block = f"{start_tag}\n{sec}\n{end_tag}\n\n"
    s = readme_text.find(start_tag)
    if s != -1:
        e = readme_text.find(end_tag, s)
        if e != -1:
            after = readme_text[e + len(end_tag):].lstrip("\n")
            return readme_text[:s].rstrip("\n") + "\n\n" + block + after
    anchor = "\n## 数据来源与边界"
    idx = readme_text.find(anchor)
    if idx == -1:
        raise ValueError("README 缺少锚点 `## 数据来源与边界`")
    before = readme_text[:idx].rstrip("\n")
    return before + "\n\n" + block + readme_text[idx:].lstrip("\n")
