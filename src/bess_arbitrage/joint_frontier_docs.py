"""联合风险预算寻优与价差稳健性 README 独立增量章节生成器（标记 JOINT_OPT_SECTION 与 JF_* 表块）。"""

from __future__ import annotations

from typing import Any


def _wrap_table(tag: str, headers: list[str], rows: list[list[str]]) -> str:
    lines = [f"<!-- BEGIN:{tag} -->", "| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")
    lines.append(f"<!-- END:{tag} -->")
    return "\n".join(lines)


def render_joint_opt_blocks(doc: dict[str, Any]) -> dict[str, str]:
    isd = doc["in_sample_selection_frozen"]
    t_is: dict[str, str] = {}
    for vk in ("8.0", "12.0"):
        rows = isd["is_summary_table_by_vol"][vk]
        p8 = []
        for r in rows:
            prem = isd["is_summary_table_by_vol"][vk][0]["mean_daily_yuan"] - r["mean_daily_yuan"] if r["key"] == "safe" else rows[0]["mean_daily_yuan"] - r["mean_daily_yuan"]
            sel_marks = []
            for b, info in isd["selected_by_budget"][vk].items():
                if info["selected_key"] == r["key"]:
                    sel_marks.append(f"B={float(b):.0f}")
            tag_sel = ("、".join(sel_marks)) if sel_marks else "—"
            p8.append([f"`{r['key']}`", f"{r['mean_daily_yuan']:.2f}", f"{prem:.2f}", f"{r['mean_charge_shortfall_kwh']:.1f}", f"{r['mean_min_day_yuan']:.2f}", tag_sel])
        t_is[vk] = _wrap_table(f"JF_IS_{'8X' if vk.startswith('8') else '12X'}_TABLE", ["样本内候选", "日均收益(元/日)", "日均保费(元/日)", "欠交割(kWh/28天)", "路径最差日均值(元)", "被哪些预算档选中"], p8)

    oos = doc["out_of_sample_blind"]
    sp = doc["spread_robustness"]
    po = []
    for k in oos["evaluated_strategy_keys"]:
        s8 = oos["by_vol"]["8.0"]["strategies"][k]
        s12 = oos["by_vol"]["12.0"]["strategies"][k]
        d12 = s12.get("paired_daily_diff_vs_default_v2_yuan", 0.0)
        ci12 = s12.get("paired_daily_diff_vs_default_v2_ci95", [0.0, 0.0])
        ci_txt = "基线参照" if k == "v2_l12_d2" else f"{d12:+.2f} [{ci12[0]:+.2f}, {ci12[1]:+.2f}]"
        po.append([f"`{k}`", f"{s8['cross_path_mean_daily_yuan']:.2f}", f"{s8['mean_da_charge_shortfall_kwh']:.1f}（-{s8['shortfall_reduction_vs_safe_pct']:.1f}%）", f"{s12['cross_path_mean_daily_yuan']:.2f}", f"{s12['mean_da_charge_shortfall_kwh']:.1f}（-{s12['shortfall_reduction_vs_safe_pct']:.1f}%）", ci_txt])
    t_oos = _wrap_table("JF_OOS_TABLE", ["盲测策略", "8x日均(元)", "8x欠交割及降幅", "12x日均(元)", "12x欠交割及降幅", "12x相对默认v2日均差及95%CI"], po)

    sp = doc["spread_robustness"]
    ps = []
    for m in [f"{x}" for x in sp["spread_multipliers"]]:
        row = sp["by_multiplier"][m]
        for k in ("safe", "mfr_v1", "v2_l12_d2", "v2_l12_d0"):
            s = row["strategies"][k]
            ps.append([f"×{float(m):g}", f"`{k}`", f"{s['cross_path_mean_daily_yuan']:.2f}", f"{row['safe_daily_mean_yuan'] - s['cross_path_mean_daily_yuan']:.2f}", f"{s['mean_da_charge_shortfall_kwh']:.1f}", f"{s['shortfall_reduction_vs_safe_pct']:.1f}%", f"{s['pooled_b5_mean_yuan']:.2f}"])
    t_sp = _wrap_table("JF_SPREAD_TABLE", ["价差倍率", "策略", "日均收益(元/日)", "相对Safe保费(元/日)", "欠交割(kWh)", "欠交割压降率", "合并b5%尾部均值(元)"], ps)

    dm = doc["demand_reachability_selection"]["by_preset"]
    pd_rows = []
    for pk, cn in (("continuous_24h", "连续三班"), ("daytime_factory", "日间单班"), ("commercial_evening", "商业综合体")):
        d = dm[pk]
        pol1 = d["policy_max_savings_reachable"]
        pol2 = d["policy_verified_peak_reduction"]
        r2 = f"`{pol2['selected_ratio']:.2f}`（省 {pol2['selected_savings_yuan']:.2f} 元）" if pol2["selected_ratio"] is not None else "无实测压峰候选"
        pd_rows.append([cn, f"{d['reachability']['peak_no_bess_kw']:.1f}", f"{d['reachability']['phys_min_peak_kw']:.1f}", "是" if d["reachability"]["default_ratio_0_92_reachable"] else "否", f"{pol1['selected_ratio']:.2f}（省 {pol1['selected_savings_yuan']:.2f} 元）" if pol1["selected_ratio"] is not None else "—", r2])
    t_dm = _wrap_table("JF_DEMAND_TABLE", ["负荷模板(演示)", "无储能滑差峰(kW)", "全知物理最低峰(kW)", "默认0.92可达", "可达集内月节省最大口径", "可达且实测压低峰值口径"], pd_rows)
    return {"JF_IS_8X_TABLE": t_is["8.0"], "JF_IS_12X_TABLE": t_is["12.0"], "JF_OOS_TABLE": t_oos, "JF_SPREAD_TABLE": t_sp, "JF_DEMAND_TABLE": t_dm}


def render_joint_opt_section_md(doc: dict[str, Any], include_shot80: bool = False) -> str:
    blocks = render_joint_opt_blocks(doc)
    isd = doc["in_sample_selection_frozen"]
    oos = doc["out_of_sample_blind"]
    sp = doc["spread_robustness"]
    shot_md = "\n![图80 Streamlit联合寻优面板真实浏览器截图](docs/assets/80_streamlit_joint_frontier_panel.png)\n" if include_shot80 else ""
    return f"""## 深度强化三：保费预算词典序寻优、参数平台期盲测证伪与峰谷价差结构稳健性

> **本节数据性质**：现货价格全部为固定随机种子合成过程（演示数据，非交易中心历史结算记录）；负荷为典型工商业模板（演示数据），需量单价 42 元/(kW·月) 为演示参数且未启用 526 九折。模型指标以实际运行为准。

### 1. 为什么“继续调参”要先立规矩：无隐藏权重的词典序预算规则

上一轮 MFR-Econ v2（默认 `lookahead_hours=12`、`min_excess_kwh=2`）证明了用明确日均保费换尾部保护的价值，但留下一个自然追问：**v2 的参数网格里能不能调出“保费更低、欠交割也更低”的最优解？目标比例 0.92 又该如何避免拍到物理不可达的目标？** 本节拒绝用带隐藏权重的多目标打分（`w1*收益 + w2*欠交割` 混了不同量纲，极易操纵结论），改为**完全可手算复核的保费预算约束 + 词典序选参**：

1. **可行集**：给定日保费预算 \\(B\\)（元/日），候选 \\(c\\) 满足 \\(\\bar R_c \\ge \\bar R_{{\\text{{safe}}}} - B\\) 才进入可行集（\\(\\bar R\\) 为跨路径日均净收益）。
2. **词典序选优**：在可行集内先最小化平均日前充电欠交割 \\(S_c\\)（相差不超过 \\(\\tau=1.0\\ \\text{{kWh}}\\) 视为并列）；并列候选中再最大化路径平均最差单日收益；仍并列按配置 key 字典序兜底。全过程**零随机性、零隐藏权重**，对应纯函数 `select_config_under_premium_budget`（附 `compute_pareto_frontier` 三目标非支配前沿）。
3. **严格样本内/样本外隔离**：只在**样本内种子 `970000..970015`（N={isd['is_n_paths']}×{isd['days_per_path']} 天）**上评估 8 个候选并冻结选参映射，之后才在**从未触碰的盲测种子 `{oos['seed_start']}..{oos['seed_end']}`（N={oos['n_paths']}×{oos['days_per_path']} 天，与既往开发集 `710000..`、盲测集 `830000..`/`910000..`/`960000..` 及样本内全部零重叠）**上做严格配对盲测。价差稳健性实验另用全新种子 `990000..990023`。

### 2. 样本内全景：发现 12x 档 v2 的“最低保费准入门槛”

{blocks['JF_IS_8X_TABLE']}

{blocks['JF_IS_12X_TABLE']}

![图76 样本内候选欠交割与保费全景](docs/assets/76_joint_is_budget_plane.png)

样本内最清晰的经济学事实是**保费门槛而非免费午餐**：8x 档预算 \\(B=10\\) 元/日即可选入零死区 `v2_l12_d0`（样本内欠交割从 Safe 的 2,085.6 降到 872.1 kWh，实际保费约 6.74 元/日）；但在 12x 高波动档，**全部 v2 候选的日均保费都在 48.0–53.3 元/日区间，当 \\(B\\le 25\\) 元/日时没有任何 v2 能进可行集**，预算 25 元只能放进 MFR v1（欠交割仅从 3,392.9 降到 2,912.0 kWh）。此外 `L=12` 与 `L=18` 在样本内各均值上完全重合，说明包络前瞻超过 12h 后进入饱和平台。

### 3. 样本外盲测的真实回答：默认参数已处平坦高效区，微调死区增益极小（如实报告）

预算 10 元档在 8x 样本内选出了零死区变体 `v2_l12_d0`（死区 0 kWh vs 默认 2 kWh），那么它在**全新盲测种子**上相对默认 v2 到底能多赚多少？

{blocks['JF_OOS_TABLE']}

![图77 样本外盲测对比](docs/assets/77_joint_oos_selected_vs_default.png)

盲测结论非常诚实：**零死区微调在样本外几乎没有经济增益**。12x 档 `v2_l12_d0` 相对默认 v2 的欠交割仅再少 **3.6 kWh**（1,168.7 vs 1,172.4 kWh，相对 Safe 的压降率分别为 59.0% 与 58.9%），日均收益差 **-0.09 元/日**（95% CI `[-0.15, -0.03]`，方向是略微多付 0.09 元保费）；8x 档欠交割差同样仅 **-3.6 kWh**、日均差 -0.02 元（CI `[-0.06, +0.01]` 跨 0）。这说明**默认 `(L=12h, 死区=2kWh)` 已经站在平坦高效平台上**，盲目在死区上做精细调参属于无效过度优化；真正影响风险收益选择的是“开不开 v2 这档深保护（付约 50 元/日保费换欠交割压降约 60%）”，而不是死区差 2 kWh。非预见性篡改终检差严格为 `{doc['non_anticipation_audit']['checks']['v2_l12_d0']['max_abs_diff_kwh_before_cut']}` kWh。

### 4. 峰谷价差结构稳健性：价差拉宽保费单调上升，欠交割压降率稳定在近 60%–70%

用 `apply_spread_multiplier` 将价格围绕各自均值拉伸/压缩 \\(p' = \\mu + m(p - \\mu)\\)（数学上日峰谷价差严格乘 \\(m\\)、均值不变、保留负电价不做非负截断，属演示实验变换），在全新种子 `990000..990023`（12x 波动、N={sp['n_paths']}×{sp['days_per_path']} 天）上检验三档价差倍率：

{blocks['JF_SPREAD_TABLE']}

![图78 峰谷价差倍率稳健性](docs/assets/78_joint_spread_robustness.png)

结果给出明确的方向性稳健规律：默认 v2 日均保费随价差倍率从 ×0.7 → ×1.0 → ×1.4 **单调上升（25.97 → 41.90 → 51.02 元/日）**——价差越宽，被包络拦截充电的机会成本越高；但与此同时，欠交割压降率**始终稳定在 59.7%–69.4% 的高位区间**（价差 ×1.4 时合并 b5% 尾部均值从 Safe 的 -41.50 元大幅抬到 +788.90 元）。这意味着“开 v2 要付多少保费”高度依赖当地现货峰谷价差宽度，而“付了保费能换来多少交割保护”在不同价差结构下都可靠。

### 5. 物理可达性感知与需量选参三层错位（闭环修复“默认 0.92 不可达”）

用全知 `min_peak` LP 给出的物理最低峰值下限 \\(D_{{\\min}}\\) 检验 \\(r \\times D_{{\\text{{滑差}}}}\\)（注意：必须与需量盾内部 `target_cap_kw` 同源的无储能**滑差**最大需量口径对齐，不能拿瞬时最大功率口径混算），并对比两种选参口径：

{blocks['JF_DEMAND_TABLE']}

![图79 需量比例可达性与实际压峰诊断](docs/assets/79_joint_demand_reachability.png)

三类模板揭示出“**物理可达 ≠ 实际压下峰值 ≠ 月节省最大**”的三层错位：
- **连续三班**：默认 `r=0.92` 目标 855.6 kW 低于物理下限 871.0 kW（物理不可达）。修正为物理可达的比例后，可达集 `[0.95, 1.0]` 内月节省最大口径会选 `r=1.0`（10,935.17 元，比默认多省 220.35 元），但**该比例并未把峰值压到无储能滑差峰 930 kW 以下**（蓝柱），节省提升来自放宽充电包络改善分时套利；纯物理可达的 `r=0.95` 同样未压峰但比默认多省 80.01 元。
- **日间单班**：呈现极强的**非单调反直觉现象**——只有 `r=0.92`（809.6 kW）和 `r=0.95`（836.0 kW）真正压低了实测峰值（绿柱）；目标压得更狠的 `0.80`（不可达）与 `0.85/0.88/0.90`（可达）反而因锁死保护下免费充电包络受限、充电抬高导致峰值停在 880 kW，月节省跌到约 12,850 元（比 `0.92` 少约 1,970 元）。这证明**目标设得越激进并不等于削峰越有效**。
- **商业综合体**：本网格所有比例下峰值都停在 980 kW 未压下，月节省恒为 12,317.65 元。

### 6. 复现命令与已知边界

```bash
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase is --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase freeze
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase oos --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase spread --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase assemble
PYTHONPATH=src python scripts/export_joint_frontier_charts.py
PYTHONPATH=src pytest tests/test_joint_frontier_opt.py tests/test_joint_frontier_docs.py -q
```

**已知边界**：① 样本内网格 8 个离散点覆盖不到连续参数空间所有组合，预算选参结论限于所给候选集；② 价差重塑为均值锚定的确定性数学变换（演示数据），并非未来真实市场价差分布预测；③ 需量结论基于演示负荷模板与 42 元需量单价，未启用 526 折扣，换到实际分时合同或按容量计费时应重算。研究代码（复跑含约 800 次全周期滚动仿真，请预留数分钟运行时间）与全部原始冻结指标存于 `docs/joint_frontier_study.json`。
{shot_md}"""


def apply_joint_opt_section_to_readme(readme_text: str, doc: dict[str, Any], include_shot80: bool = False) -> str:
    """幂等写入/更新本独立章节：位于 `ORACLE_MFR_ECON_SECTION` 块之后、`## 数据来源与边界` 之前。"""
    sec = render_joint_opt_section_md(doc, include_shot80=include_shot80).strip()
    start_tag = "<!-- BEGIN:JOINT_OPT_SECTION -->"
    end_tag = "<!-- END:JOINT_OPT_SECTION -->"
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
    return readme_text[:idx].rstrip("\n") + "\n\n" + block + readme_text[idx:].lstrip("\n")
