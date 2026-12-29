"""v0.3.0 新增分析能力的中文汇总表与多格式导出胶水层（纯函数，不依赖 Streamlit）。

将 ``billing``（月度账单与计费方式比选）、``financing``（融资杠杆、折旧与所得税）、
``policy_tariffs``（官方政策比例库）、``degradation_life``（ASTM 雨流寿命）与 ``html_report``（离线交互报告）
的输出统一整理为可直接展示的 ``DataFrame``、可并入 Excel 多 Sheet 的扩展表字典，以及 CLI 一键落盘的扩展文件集合。

所有指标值均直接格式化自对应结果对象的真实浮点字段，不做任何二次估算或编造。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .billing import BillingParams, MonthlyBillResult, compute_monthly_bill
from .degradation_life import LifeAnalysisResult, analyze_project_year_life
from .financing import (
    REPAYMENT_METHOD_LABELS,
    FinancingParams,
    FinancingReport,
    compute_financing_report,
)
from .html_report import build_html_report
from .policy_tariffs import (
    ALL_POLICIES,
    OFFICIAL_POLICIES,
    get_official_policy,
    policy_annual_hours,
    policy_to_config,
)
from .simulation import ProjectResult


def _str_table(rows: list[tuple[Any, Any, Any]]) -> pd.DataFrame:
    """构造三列摘要表，强制三列均为纯字符串，避免 Arrow 序列化混合类型告警。"""
    df = pd.DataFrame(rows, columns=["指标名称", "数值", "口径说明"])
    for col in df.columns:
        df[col] = df[col].astype(str)
    return df


def _s(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not np.isfinite(v):
        return "—"
    return f"{v:,.{digits}f}"


def _pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        v = float(value)
    except (TypeError, ValueError):
        return "—"
    if not np.isfinite(v):
        return "—"
    return f"{v * 100.0:.{digits}f}%"


def financing_summary_df(rep: FinancingReport, *, unlevered_pretax_irr: float | None = None) -> pd.DataFrame:
    """投融资与税务核心指标的中文摘要表（指标 / 数值 / 口径说明）。"""
    m = rep.metrics
    p = rep.params
    rows = [
        ("全投资税前 IRR（主模型原口径）", _pct(unlevered_pretax_irr) if unlevered_pretax_irr is not None else "见测算总览", "不含融资杠杆、折旧与所得税，直接取主模型税前口径"),
        ("全投资税后 IRR（融资无关 FCFF）", _pct(m["unlevered_after_tax_irr"]), "应税所得不扣利息，不含利息税盾；不受贷款比例影响"),
        ("全投资税后 NPV（元）", _s(m["unlevered_after_tax_npv_yuan"]), f"按主模型折现率折现；NPV（万元）= {_s(m['unlevered_after_tax_npv_yuan'] / 1e4)}"),
        ("全投资税后静态回收期（年）", _s(m["unlevered_after_tax_static_payback_years"]), "基于全投资税后现金流插值"),
        ("全投资税后动态回收期（年）", _s(m["unlevered_after_tax_discounted_payback_years"]), "折现后现金流插值"),
        ("资本金 IRR（股东权益口径）", _pct(m["equity_irr"]), f"贷款比例 {p.loan_ratio * 100:.1f}%、年利率 {p.loan_annual_rate * 100:.2f}%、{p.loan_term_years} 年{REPAYMENT_METHOD_LABELS[p.repayment_method]}"),
        ("资本金 NPV（元）", _s(m["equity_npv_yuan"]), f"按资本金折现率 {_pct(m['equity_discount_rate_used'])}；万元 = {_s(m['equity_npv_yuan'] / 1e4)}"),
        ("资本金静态 / 动态回收期（年）", f"{_s(m['equity_static_payback_years'])} / {_s(m['equity_discounted_payback_years'])}", "股东自筹出资现金流的未折现/折现回收期"),
        ("资本金 IRR 相对全投资税后 IRR 差（百分点）", _s(m["equity_minus_unlevered_irr_pct_points"]), "正数表示正杠杆放大股东收益率，负数表示负杠杆"),
        ("期初自筹资本金（元）", _s(m["equity_initial_yuan"]), "CAPEX × (1 − 贷款比例)"),
        ("银行贷款本金（元）", _s(m["loan_principal_yuan"]), "CAPEX × 贷款比例"),
        ("累计偿还本金（元）", _s(m["total_principal_repay_yuan"]), "应与贷款本金严格相等"),
        ("还本闭合残差（元）", f"{m['principal_repay_diff_yuan']:.2e}", "累计还本 − 贷款本金（浮点精度内为 0）"),
        ("累计支付利息（元）", _s(m["total_interest_yuan"]), "建设期利息简化不计，运营期按年初余额计息"),
        ("全投资口径企业所得税合计（元）", _s(m["total_income_tax_unlevered_yuan"]), "含 FIFO 亏损结转与税收优惠期"),
        ("股东（杠杆）口径企业所得税合计（元）", _s(m["total_income_tax_levered_yuan"]), "息税前利润扣除利息后的应税所得计税"),
        ("最小偿债备付率 DSCR", _s(m["min_dscr"]) if m["min_dscr"] is not None else "—（无贷款本息支出）", "CFADS / 本息合计；DSCR<1 代表当年经营可偿债现金流不足以覆盖本息"),
        ("平均偿债备付率 DSCR", _s(m["avg_dscr"]) if m["avg_dscr"] is not None else "—", "仅统计本息合计 > 0 的年份"),
        ("DSCR < 1.0 / < 1.2 年份数", f"{m['dscr_below_1_years']} / {m['dscr_below_1_2_years']}", "银行授信常用风控参考线 1.2（仅为参考）"),
        ("股东累计净收益（含期初出资）", _s(m["lifetime_equity_net_profit_yuan"]), "= 全投资税前累计净收益 − 利息总额 − 股东口径所得税总额"),
        ("大恒等式闭合残差（元）", f"{m['equity_profit_bridge_residual_yuan']:.2e}", "股东累计净现金流直接求和 − 右侧推导式（精确闭合）"),
        ("折旧与残值闭合说明", f"累计折旧 {_s(m['total_depreciation_yuan'])} 元；期末账面净值 {_s(m['final_book_value_yuan'])} 元", f"期末账面净值 = 残值收入 {_s(m['expected_salvage_value_yuan'])} 元（不产生处置损益税简化口径）"),
    ]
    return _str_table(rows)


def bill_summary_df(bill: MonthlyBillResult) -> pd.DataFrame:
    """月度账单核心指标中文摘要表。"""
    m = bill.metrics
    p = bill.params
    mode_cn = "按需量计费" if p.basic_charge_mode == "demand" else "按变压器容量计费"
    rows = [
        ("计费方式", mode_cn, f"变压器合同容量 {p.transformer_capacity_kva:,.0f} kVA"),
        ("配储前年总电费（元）", _s(m["annual_bill_before_yuan"]), f"万元：{_s(m['annual_bill_before_yuan'] / 1e4)}"),
        ("配储后年净电费（元）", _s(m["annual_bill_after_yuan"]), f"已扣除余电上网收入；万元：{_s(m['annual_bill_after_yuan'] / 1e4)}"),
        ("账单口径年节省电费（元）", _s(m["annual_bill_savings_yuan"]), f"直接等于 12 个月账单节省之和；万元：{_s(m['annual_bill_savings_yuan'] / 1e4)}"),
        ("账单节费率（%）", _s(m["annual_bill_savings_pct"]), "账单年节省 / 配储前年总电费 × 100%"),
        ("其中：电度电费净节省（元）", _s(m["annual_energy_savings_yuan"]), "配储前电度电费 − 配储后购电电费 + 上网收入"),
        ("其中：基本电费净节省（元）", _s(m["annual_basic_charge_savings_yuan"]), "配储前基本电费 − 配储后基本电费（负值表示基本电费增加）"),
        ("年内最大需量削减量（kW）", _s(m["max_demand_reduction_kw"]), "年内最大需量（配储前月峰值最大值 − 配储后月峰值最大值）；负值为充电抬峰"),
        ("享需量折扣月份数（个）", int(m["demand_discount_months"]), f"月每 kVA 用电量阈值 {p.demand_discount_threshold_kwh_per_kva:.0f} kWh，折扣系数 {p.demand_discount_factor:.2f}"),
        ("电度桥接调节项（元）", f"{m['elec_bridge_gap_yuan']:.4f}", "标准防逆流/自用优先且无 SOC 库存结算变化时为 0"),
        ("需量桥接调节项（元）", f"{m['basic_bridge_gap_yuan']:.4f}", "按需量计费且无合同分段/折扣附加规则时为 0"),
        ("对账桥到引擎净现金流最大误差（元）", f"{max(abs(m['bridge_row6_vs_engine_yuan']), abs(m['bridge_row8_vs_row6_share_yuan']), abs(m['bridge_row12_vs_engine_yuan'])):.2e}", "第 6、8、12 行对账项与引擎 yearly 的最大绝对偏差"),
    ]
    return _str_table(rows)


def life_summary_df(life: LifeAnalysisResult) -> pd.DataFrame:
    """雨流寿命核心指标中文摘要表。"""
    m = life.metrics
    rows = [
            ("分析序列标签", life.series_label, f"标称容量 {life.nominal_capacity_kwh:,.1f} kWh"),
            ("SOC 反转点个数", int(m["reversal_count"]), "剔除平台点与同向非极值点后的严格交替峰谷点数"),
            ("提取半/整循环合计（次）", _s(m["rainflow_total_cycles"]), "半循环计 0.5、整循环计 1"),
            ("循环次数守恒残差", f"{m['closure_residual']:.2e}", "Σ count − (反转点数−1)/2，理论严格为 0"),
            ("雨流 DOD 加权等效循环（次）", _s(m["rainflow_dod_equivalent_cycles"]), "Σ(count × DOD)，按 DOD 折算的 100% DOD 满充放循环数"),
            ("引擎自身 EFC 口径（次）", _s(m["engine_equivalent_cycles"]), "引擎按年放电吞吐量 / 标称容量（首年口径）计算"),
            ("雨流与引擎 EFC 相对差（%）", _s(m["rainflow_vs_engine_efc_diff_pct"]), "非 0 主要来自跨日残余半循环与起始 SOC 片段差异"),
            ("循环加权平均放电深度 DOD", _pct(m["dod_weighted_avg"]), "Σ(count × DOD) / Σ(count)"),
            ("参考循环寿命 N_ref（次）", _s(life.ref_cycle_life, 0), "取电池 100% DOD 标称循环寿命 cycle_life（演示参数）"),
            ("寿命幂指数 k（dod_exponent）", _s(life.dod_exponent), "N(DOD)=N_ref×(DOD)^(-k)；k=1 时退化为纯吞吐量线性寿命"),
            ("Miner 累计寿命损伤 D", f"{m['miner_life_damage']:.6f}", "Σ(count / N(DOD))；D=1 对应耗尽参考循环寿命基准"),
            ("按首年速率外推的循环寿命参考年数", _s(m["estimated_cycle_life_years"], 1), "仅按首年损伤速率线性外推，未计日历老化，非电芯质保承诺"),
            ("折算吞吐量（MWh，DC侧容量口径）", _s(m["throughput_equivalent_mwh"]), "雨流等效循环 × 标称容量 / 1000"),
    ]
    return _str_table(rows)


def policy_ratios_table(policy_key: str, b_float: float, c_fixed: float) -> pd.DataFrame:
    """单个官方政策的浮动系数与按当前 B/C 参数计算的代表绝对电价表。"""
    pol = get_official_policy(policy_key)
    hours = policy_annual_hours(policy_key)
    order = ["尖峰", "峰", "平", "谷", "深谷"]
    rows = []
    for ptype in order:
        if ptype not in pol.ratios:
            continue
        k = pol.ratios[ptype]
        p_abs = round(b_float * k + c_fixed, 6)
        note = "平段基准" if abs(k - 1.0) < 1e-12 else (f"上浮 {(k - 1) * 100:.2f}%" if k > 1 else f"下浮 {(1 - k) * 100:.2f}%")
        if policy_key == "js_2024_574" and ptype == "深谷":
            note += "（仅节假日）"
        rows.append(
            {
                "时段类型": ptype,
                "官方浮动系数 k": round(k, 6),
                "相对基数关系": note,
                "计算电价(元/kWh)": p_abs,
                "平年代表小时数(h)": hours.get(ptype, 0.0),
            }
        )
    return pd.DataFrame(rows)


def policy_overview_comparison_df(b_float: float = 0.60, c_fixed: float = 0.10) -> pd.DataFrame:
    """4 省官方分时政策横向对比总表（比例系数与全年时段小时数均为真实计算值）。"""
    rows = []
    for key, pol in OFFICIAL_POLICIES.items():
        h = policy_annual_hours(key, calendar_year=2025)
        r = pol.ratios
        rows.append(
            {
                "省份/地区": pol.province,
                "政策文号": pol.document_number,
                "执行日期": pol.effective_date,
                "尖峰系数": round(r.get("尖峰", 0.0), 5),
                "高峰系数": round(r["峰"], 5),
                "平段系数": round(r["平"], 5),
                "低谷系数": round(r["谷"], 5),
                "深谷系数": round(r["深谷"], 5) if "深谷" in r else float("nan"),
                "尖峰电价(演示基数)(元/kWh)": round(b_float * r["尖峰"] + c_fixed, 4) if "尖峰" in r else float("nan"),
                "高峰电价(演示基数)(元/kWh)": round(b_float * r["峰"] + c_fixed, 4),
                "低谷电价(演示基数)(元/kWh)": round(b_float * r["谷"] + c_fixed, 4),
                "深谷电价(演示基数)(元/kWh)": round(b_float * r["深谷"] + c_fixed, 4) if "深谷" in r else float("nan"),
                "尖峰年小时(h)": h.get("尖峰", 0.0),
                "深谷年小时(h)": h.get("深谷", 0.0),
                "峰总年小时(h)": h.get("峰", 0.0) + h.get("尖峰", 0.0),
                "谷总年小时(h)": h.get("谷", 0.0) + h.get("深谷", 0.0),
                "政策时间网格(分钟)": pol.slot_minutes,
            }
        )
    return pd.DataFrame(rows)


def build_extended_tables(
    result: ProjectResult,
    *,
    financing_report: FinancingReport | None = None,
    bill_result: MonthlyBillResult | None = None,
    mode_comparison: dict[str, Any] | None = None,
    life_analysis: LifeAnalysisResult | None = None,
    policy_key: str | None = None,
    policy_b: float = 0.60,
    policy_c: float = 0.10,
) -> dict[str, pd.DataFrame]:
    """汇总需要并入 Excel 多 Sheet 与 HTML 附加表的扩展中文表字典（Sheet 名均 < 31 字符）。"""
    tables: dict[str, pd.DataFrame] = {}
    if bill_result is not None:
        tables["月度账单前后对比"] = bill_result.display_monthly_df(include_total=True)
        tables["账单现金流对账桥"] = bill_result.reconciliation_df
        tables["账单核心指标"] = bill_summary_df(bill_result)
    if mode_comparison is not None and "summary_df" in mode_comparison:
        tables["计费方式比选"] = mode_comparison["summary_df"]
    if financing_report is not None:
        tables["投融资指标汇总"] = financing_summary_df(financing_report, unlevered_pretax_irr=result.metrics.get("irr"))
        tables["投融资逐年明细"] = financing_report.schedule_df
    if life_analysis is not None:
        tables["雨流寿命指标"] = life_summary_df(life_analysis)
        tables["DOD寿命分箱分布"] = life_analysis.dod_bins_df
    if policy_key is not None and policy_key in ALL_POLICIES:
        tables["政策浮动系数表"] = policy_ratios_table(policy_key, policy_b, policy_c)
    return tables


def build_default_extended_pack(
    result: ProjectResult,
    *,
    bill_params: BillingParams | None = None,
    financing_params: FinancingParams | None = None,
    dod_exponent: float = 1.0,
) -> tuple[FinancingReport, MonthlyBillResult | None, LifeAnalysisResult | None]:
    """给定 ``ProjectResult`` 计算默认扩展包（投融资 + 负荷场景月度账单 + 首年雨流寿命）。

    若 ``result`` 未保留逐时明细（``keep_hourly=False``），则跳过依赖逐时 ``soc_pct`` 的雨流分析并返回 ``None``。
    """
    fin = compute_financing_report(result, financing_params)
    bill: MonthlyBillResult | None = None
    if result.config.load.enabled:
        bill = compute_monthly_bill(result, bill_params, year=1)
    life: LifeAnalysisResult | None = None
    try:
        life = analyze_project_year_life(result, year=1, dod_exponent=dod_exponent)
    except (KeyError, ValueError):
        life = None
    return fin, bill, life


def write_extended_outputs(
    result: ProjectResult,
    out_dir: str | Path,
    *,
    financing_report: FinancingReport | None = None,
    bill_result: MonthlyBillResult | None = None,
    life_analysis: LifeAnalysisResult | None = None,
    policy_key: str | None = None,
) -> list[str]:
    """把扩展结果写入指定目录（HTML 离线报告 + 财务/账单/雨流 CSV），返回写入的文件名列表。

    本函数不覆盖主引擎的 ``config.json``、``metrics.json``、``manifest.json``，仅在 CLI ``run`` 或外部脚本
    生成主报告后追加扩展交付物，避免破坏 ``verify`` 指纹契约。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    policy = get_official_policy(policy_key) if policy_key else None
    html_str = build_html_report(
        result,
        financing_report=financing_report,
        bill_result=bill_result,
        life_analysis=life_analysis,
        policy=policy,
    )
    (out / "report.html").write_text(html_str, encoding="utf-8")
    written.append("report.html")

    if financing_report is not None:
        financing_report.schedule_df.to_csv(out / "financing_schedule.csv", index=False, encoding="utf-8-sig")
        financing_summary_df(financing_report).to_csv(out / "financing_summary.csv", index=False, encoding="utf-8-sig")
        written.extend(["financing_schedule.csv", "financing_summary.csv"])

    if bill_result is not None:
        bill_result.display_monthly_df(include_total=True).to_csv(out / "monthly_bill_year_1.csv", index=False, encoding="utf-8-sig")
        bill_result.reconciliation_df.to_csv(out / "bill_reconciliation.csv", index=False, encoding="utf-8-sig")
        written.extend(["monthly_bill_year_1.csv", "bill_reconciliation.csv"])

    if life_analysis is not None:
        life_analysis.dod_bins_df.to_csv(out / "rainflow_dod_bins.csv", index=False, encoding="utf-8-sig")
        life_analysis.cycles_df.to_csv(out / "rainflow_cycles_detail.csv", index=False, encoding="utf-8-sig")
        written.extend(["rainflow_dod_bins.csv", "rainflow_cycles_detail.csv"])

    return written


def policy_config_json_bytes(
    policy_key: str,
    *,
    floating_base_yuan_per_kwh: float = 0.60,
    fixed_component_yuan_per_kwh: float = 0.10,
    strategy: str | None = None,
) -> bytes:
    """生成官方政策模板配置 JSON 字节（供外部脚本或 CLI 直接导出）。"""
    from .tariff import get_preset

    base = get_preset("two_charge_two_discharge").to_config()
    if strategy is not None:
        base = base.clone_with(dispatch={"strategy": strategy})
    cfg = policy_to_config(
        policy_key,
        base,
        floating_base_yuan_per_kwh=floating_base_yuan_per_kwh,
        fixed_component_yuan_per_kwh=fixed_component_yuan_per_kwh,
    )
    return (cfg.to_json() + "\n").encode("utf-8")


def build_v040_extended_tables(
    result: ProjectResult,
    *,
    financing_params: FinancingParams | None = None,
    emc_result: Any | None = None,
    emc_compare_df: pd.DataFrame | None = None,
    sizing_2d_result: Any | None = None,
    uncertainty_result: Any | None = None,
    calendar_result: Any | None = None,
    include_default_vat_emc: bool = True,
) -> dict[str, pd.DataFrame]:
    """汇总 v0.4.0 新增分析结果的中文表字典，供 Excel 多 Sheet 与离线 HTML 报告 ``extra_tables`` 使用。

    设计原则（防止导出卡顿）：
    - VAT 留抵与宽限期情景对比为纯财务现金流重算（毫秒级），默认直接基于 ``result`` 生成；
    - EMC 默认 4 合同对比只复用 ``result`` 已有逐时序列计算电表账单节省，不触发额外 LP，启用负荷时默认生成；
    - 二维寻优网格、LHS 风险量化、节假日覆盖模拟属于重计算任务，仅在用户已在界面第 9 页运行过并显式传入
      对应结果对象（或 CLI 指定参数）时才并入导出，绝不在用户点击下载时悄悄重跑几十次 LP。

    Args:
        result: 基准测算结果（用于即时生成 VAT/EMC 扩展表）。
        financing_params: 贷款、折旧与所得税参数（与投融资页口径保持一致；None 时用 ``FinancingParams()``）。
        emc_result: 当前选定合同计算结果 ``EMCAnalysisResult``（可选）。
        emc_compare_df: EMC 多合同对比表（可选；未提供但启用负荷时自动生成默认 4 组）。
        sizing_2d_result: ``TwoDimensionalSizingResult``（可选）。
        uncertainty_result: ``UncertaintyAnalysisResult``（可选）。
        calendar_result: ``MarketCalendarSimulationResult``（可选）。
        include_default_vat_emc: 是否在未提供对象时生成默认 VAT 对比表与默认 EMC 对比表（默认 True）。

    Returns:
        键为中文 Sheet 名（均小于 31 字符）、值为整洁中文 DataFrame 的字典。
    """
    from .emc import compute_emc_analysis
    from .tax_vat import VATTaxParams, compare_vat_and_grace_scenarios, compute_vat_tax_report

    fp = financing_params or FinancingParams()
    tables: dict[str, pd.DataFrame] = {}

    if include_default_vat_emc or emc_compare_df is not None or emc_result is not None:
        tables["VAT与宽限期情景对比"] = compare_vat_and_grace_scenarios(result, financing_params=fp)
        vat_default = compute_vat_tax_report(
            result, fp, VATTaxParams(vat_enabled=True), grace_period_years=0
        )
        tables["VAT留抵抵扣逐年明细"] = vat_default.schedule_df

    if result.config.load.enabled and (include_default_vat_emc or emc_compare_df is not None or emc_result is not None):
        if emc_compare_df is not None:
            tables["EMC合同模式对比"] = emc_compare_df
        else:
            from .emc import compare_emc_contracts

            tables["EMC合同模式对比"] = compare_emc_contracts(result)
        target_emc = emc_result if emc_result is not None else compute_emc_analysis(result, None)
        tables["EMC选定合同逐年分配"] = target_emc.schedule_df
        # 对账桥单独成表，便于审计人员核对双方守恒残差与主模型桥接差
        tables["EMC对账核验摘要"] = pd.DataFrame(
            [(k, float(v)) for k, v in target_emc.reconciliation.items() if isinstance(v, (int, float))],
            columns=["对账指标键名", "数值(元)"],
        )

    if emc_result is not None and emc_compare_df is not None and not result.config.load.enabled:
        # 显式传入了 EMC 结果但当前基准配置未启用负荷：依然导出手动算出的结果，不报错丢失用户计算
        tables["EMC选定合同逐年分配"] = emc_result.schedule_df

    if sizing_2d_result is not None:
        tables["二维容量功率寻优"] = sizing_2d_result.grid_df
        m2 = sizing_2d_result.metrics
        tables["二维寻优核心摘要"] = pd.DataFrame(
            [
                ("候选网格总数", m2["n_candidates"]),
                ("基准点参考总投资(元)", m2["reference_capex_yuan"]),
                ("PCS分离口径最优容量(kWh)", m2["best_pcs_capacity_kwh"]),
                ("PCS分离口径最优功率(kW)", m2["best_pcs_power_kw"]),
                ("纯线性口径最优容量(kWh)", m2["best_linear_criterion_capacity_kwh"]),
                ("纯线性口径最优功率(kW)", m2["best_linear_criterion_power_kw"]),
                ("最优点是否迁移", int(bool(m2["optimal_point_shifted"]))),
                ("纯线性最优映射到PCS成本NPV(元)", m2["linear_choice_pcs_cost_npv_yuan"]),
                ("纯线性最优错配机会成本(元)", m2["mismatch_npv_loss_yuan"]),
                ("CAPEX-NPV_Pareto有效点数", m2["pareto_frontier_count"]),
            ],
            columns=["二维寻优指标", "数值"],
        )

    if uncertainty_result is not None:
        tables["风险LHS样本明细"] = uncertainty_result.samples_df
        tables["风险分位数统计"] = uncertainty_result.quantiles_df
        if len(uncertainty_result.stress_df) > 0:
            tables["极端压力测试情景"] = uncertainty_result.stress_df
        tables["风险因子贡献度"] = uncertainty_result.factor_contribution_df

    if calendar_result is not None:
        if len(calendar_result.override_audit_df) > 0:
            tables["节假日覆盖审计表"] = calendar_result.override_audit_df
        if len(calendar_result.skipped_holiday_dates_df) > 0:
            tables["节假日跳过审计表"] = calendar_result.skipped_holiday_dates_df
        tables["日历模拟核心摘要"] = pd.DataFrame(
            [(str(k), v) for k, v in calendar_result.summary.items()], columns=["指标键名", "数值"]
        )
    return tables


def build_v050_extended_tables(
    *,
    spot_result=None,
    stacking_result=None,
    sculpting_result=None,
    augmentation_result=None,
    copula_result=None,
) -> dict[str, pd.DataFrame]:
    """汇总 v0.5.0 新增五大模块结果的中文表字典，供 Excel 多 Sheet 与离线 HTML 报告附带。

    与 ``build_v040_extended_tables`` 一致的设计原则：仅在显式传入已算出的结果对象时才生成对应表，
    绝不在导出报告时偷偷触发未运行过的 LP / 风险重抽样。所有 Sheet 名均小于 31 字符。
    """
    from .v050_service import v050_excel_tables

    tables: dict[str, pd.DataFrame] = {}
    for module, obj in (
        ("spot", spot_result),
        ("stacking", stacking_result),
        ("sculpting", sculpting_result),
        ("augmentation", augmentation_result),
        ("copula", copula_result),
    ):
        if obj is not None:
            for k, df in v050_excel_tables(module, obj).items():
                if len(k) > 31:
                    raise ValueError(f"Excel Sheet 名超长（>31 字符）：{k}")
                tables[k] = df
    return tables
