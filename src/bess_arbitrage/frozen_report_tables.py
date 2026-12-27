"""从冻结基准 JSON 字典直接生成 README 与文档 Markdown 结果表的纯函数（零随机、零重算）。

设计目的（反“PPT 造数”）：
1. README 中闭式求解基准与 DELIVER-Guard 独立样本外盲测的表格文本由本模块唯一生成；
2. 单元测试读取仓库内冻结 JSON 调用同名函数生成期望字符串，与 README 对应标记区块逐字符比对，
   确保文档、代码输出与图表三处数字严格同源一致；
3. 所有加速比行显式标注计时口径（全量零外推 vs 抽样外推），盲测行显式区分样本内与独立样本外。
"""

from __future__ import annotations

from typing import Any

_SG_ROW_ORDER = [
    "passive_da",
    "lp_mpc_ar1",
    "dev_snap_cvar",
    "parb_snap",
    "deliver_safe",
    "deliver_boost",
]


def _md_table(headers: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def closed_form_accuracy_markdown(cf: dict[str, Any]) -> str:
    """闭式 vs HiGHS LP 精度与凸性数值审计表。"""
    aud = cf["accuracy_and_convexity_audit"]
    rows = [
        ["随机参数闭式 vs LP 对拍题数", f"{aud['n_random_lp_problems']} 题", "覆盖不同 S、负电价/尖峰、免考核带宽、λ、α 组合"],
        ["最大目标值误差 max|J_closed − J_LP|", f"{aud['max_abs_objective_diff_vs_lp_yuan']:.3e} 元", "< 1e-7 元（实测达机器精度）"],
        ["最大决策误差 max|q_closed − q_LP|", f"{aud['max_abs_q_diff_vs_lp_kwh']:.3e} kWh", "< 1e-7 kWh（内部折点与端点均精确命中）"],
        ["凸性不等式最大违背量 max[J(θq₁+(1−θ)q₂) − θJ(q₁) − (1−θ)J(q₂)]", f"{aud['max_convexity_inequality_violation_yuan']:.3e} 元", "≤ 1e-9 元（验证目标函数凸性本身，与求解器无关）"],
    ]
    return _md_table(["审计项目", "实测结果", "判定口径"], rows)


def closed_form_throughput_markdown(cf: dict[str, Any]) -> str:
    """闭式吞吐基准两张子表（独立场景 + 共享组合，明确区分零外推与外推）。"""
    indep = cf["throughput"]["independent_scenarios"]
    shared = cf["throughput"]["shared_portfolio"]

    rows_a: list[list[str]] = []
    for r in indep:
        rows_a.append([
            f"{r['B']:,}",
            f"{r['S']:,}",
            f"{r['closed_wall_s_median'] * 1000.0:.3f}",
            f"{r['lp_equiv_full_wall_s']:.3f}",
            f"{r['speedup_vs_serial_lp']:,.1f}×",
            f"{r['lp_n_measured']:,}（全量零外推）",
        ])
    t_a = _md_table(
        ["批量问题数 B", "场景数 S", "闭式耗时中位数 (ms)", "串行 LP 耗时 (s)", "实测加速比", "LP 实跑题数"],
        rows_a,
    )

    rows_b: list[list[str]] = []
    for r in shared:
        full = r["lp_n_measured"] >= r["B"]
        basis = "全量零外推实测" if full else "抽样实测·等效外推"
        rows_b.append([
            f"{r['B']:,}",
            f"{r['S']:,}",
            f"{r['closed_wall_s_median'] * 1000.0:.3f}",
            f"{r['lp_equiv_full_wall_s']:.3f}",
            f"{r['speedup_vs_serial_lp']:,.1f}×",
            f"{r['lp_n_measured']:,} / {r['B']:,}",
            basis,
        ])
    t_b = _md_table(
        ["储能单元数 B", "共享场景数 S", "闭式总耗时中位数 (ms)", "LP 全量墙钟/等效 (s)", "加速比", "LP 实跑题数 / B", "计时口径"],
        rows_b,
    )
    return "独立场景批量问题（每题场景分布不同）：\n\n" + t_a + "\n\n共享现货场景组合报价（多储能单元共用同一价格场景分布）：\n\n" + t_b


def snap_guard_oos_markdown(sg: dict[str, Any], tier: str) -> str:
    """指定样本外档位的 6 策略严格配对结果主表（只含核心指标，全部从 JSON 读取）。"""
    strats = sg["stress_ladder"][tier]["strategies"]
    rows = []
    for sid in _SG_ROW_ORDER:
        s = strats[sid]
        star = " ★" if sid.startswith("deliver_") else ""
        rows.append([
            f"`{sid}`{star}",
            f"{s['mean_daily_net_yuan']:.2f}",
            f"{s['day_to_day_std_pooled_yuan']:.2f}",
            f"{s['p05_daily_net_yuan']:.2f}",
            f"{s['bottom5pct_mean_yuan']:.2f}",
            f"{s['min_single_day_yuan']:.2f}",
            f"{s['share_loss_days_pct']:.2f}%",
            f"{s['mean_penalty_per_day_yuan']:.2f}",
        ])
    return _md_table(
        ["策略 ID", "日均净收益 (元/日)", "日度标准差 (元)", "P5 日收益 (元/日)", "最差 5% 日均值 (元/日)", "全局最差单日 (元)", "亏损日占比", "日均罚款 (元/日)"],
        rows,
    )


def snap_guard_paired_markdown(sg: dict[str, Any], tier: str, reference: str = "parb_snap") -> str:
    """指定档位下各策略相对参考基线（默认旗舰 PARB-SNAP）的配对增量与 95% CI 表。"""
    pc = sg["stress_ladder"][tier]["paired_comparisons"][f"vs_{reference}"]
    rows = []
    for sid in _SG_ROW_ORDER:
        if sid == reference or sid not in pc:
            continue
        v = pc[sid]
        rows.append([
            f"`{sid}`",
            f"{v['paired_mean_diff_yuan_per_day']:+.2f}",
            f"[{v['paired_mean_diff_ci95_low']:+.2f}, {v['paired_mean_diff_ci95_high']:+.2f}]",
            f"{v['win_rate_path_mean_pct']:.1f}%",
            f"{v['path_p05_diff_mean_yuan']:+.2f}",
            f"{v['paired_t_pvalue']:.3e}",
        ])
    return _md_table(
        [f"对比策略（减去 {reference}）", "日均收益配对差 (元/日)", "均值差 95% Bootstrap CI (元/日)", "日均收益胜出路径占比", "P5 收益配对提升均值 (元/日)", "配对 t 检验 p 值"],
        rows,
    )


def snap_guard_ladder_b5_markdown(sg: dict[str, Any]) -> str:
    """全波动阶梯（含 12x 超极端外推档）6 策略最差 5% 日均值与日均净收益对照表。"""
    ladder = sg["stress_ladder"]
    tiers = [k for k in ("1x", "4x", "8x", "12x") if k in ladder]
    rows = []
    for sid in _SG_ROW_ORDER:
        row = [f"`{sid}`"]
        for tk in tiers:
            s = ladder[tk]["strategies"][sid]
            row.append(f"{s['bottom5pct_mean_yuan']:.2f} / {s['mean_daily_net_yuan']:.2f}")
        rows.append(row)
    headers = ["策略 ID"] + [f"{tk} 档 b5% / 日均" + ("（外推）" if tk == "12x" else "") for tk in tiers]
    return _md_table(headers, rows)


def snap_guard_is_vs_oos_markdown(sg: dict[str, Any]) -> str:
    """8x 波动下样本内开发集（N=16）与独立样本外盲测（N=48）过拟合审计对照表。"""
    ins = sg["in_sample_development_8x"]["strategies"]
    oos = sg["stress_ladder"]["8x"]["strategies"]
    rows = []
    for sid in _SG_ROW_ORDER:
        a, b = ins[sid], oos[sid]
        rows.append([
            f"`{sid}`",
            f"{a['mean_daily_net_yuan']:.2f} / {b['mean_daily_net_yuan']:.2f}",
            f"{a['p05_daily_net_yuan']:.2f} / {b['p05_daily_net_yuan']:.2f}",
            f"{a['bottom5pct_mean_yuan']:.2f} / {b['bottom5pct_mean_yuan']:.2f}",
            f"{a['min_single_day_yuan']:.2f} / {b['min_single_day_yuan']:.2f}",
        ])
    return _md_table(
        ["策略 ID", "日均净收益 样本内 / 样本外 (元)", "P5 日收益 样本内 / 样本外 (元)", "最差5%日均 样本内 / 样本外 (元)", "全局最差单日 样本内 / 样本外 (元)"],
        rows,
    )
