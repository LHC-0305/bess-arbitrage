"""测算结果导出：Excel 多工作表报告、CSV、Markdown 报告与 JSON 配置。"""

from __future__ import annotations

import json
import re
import zipfile
from io import BytesIO

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .labels import (
    CASHFLOW_COLUMN_LABELS,
    INTERVAL_COLUMN_LABELS,
    METRIC_META,
    YEARLY_COLUMN_LABELS,
    format_metric,
    metrics_dataframe,
)
from .load_profile import build_monthly_demand_table
from .models import SimulationConfig
from .simulation import ProjectResult
from .tariff import CSV_EXPORT_COLUMNS, rules_to_dataframe

DISCLAIMER_TEXT = (
    "重要声明：本测算结果为模型估算值，仅供方案比选与学习研究参考。内置电价均为演示数据（教学演示示例，"
    "非特定地区官方现行电价）；实际电价请以当地发改委及电网企业最新公告为准，模型指标以实际运行为准，"
    "实际收益以项目真实运行与结算为准。"
)

_HEADER_FILL = PatternFill(start_color="0E7C66", end_color="0E7C66", fill_type="solid")
_HEADER_FONT = Font(color="FFFFFF", bold=True)
_TITLE_FONT = Font(size=16, bold=True, color="0F3D33")
_WARN_FONT = Font(color="B45309", bold=True)


def _safe_sheet_name(name: str, used: set[str]) -> str:
    clean = re.sub(r"[\\/*?\[\]:]", "_", str(name))[:28].strip() or "Sheet"
    candidate = clean
    idx = 2
    while candidate in used:
        suffix = f"_{idx}"
        candidate = clean[: 31 - len(suffix)] + suffix
        idx += 1
    used.add(candidate)
    return candidate


def _style_sheet(ws, header_row: int) -> None:
    max_col = ws.max_column
    if max_col <= 0:
        return
    for cell in ws[header_row]:
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # 估算列宽（中文字符按 2 个字符宽度估算），抽样前 300 行避免超慢
    sample_end = min(ws.max_row, header_row + 300)
    for col_idx in range(1, max_col + 1):
        max_width = 8
        for row_idx in range(max(1, header_row), sample_end + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is None:
                continue
            text = f"{val:,.2f}" if isinstance(val, float) else str(val)
            width = sum(2 if ord(ch) > 127 else 1 for ch in text)
            max_width = max(max_width, min(width + 2, 46))
        ws.column_dimensions[get_column_letter(col_idx)].width = max_width

    # 数值格式美化
    for row_idx in range(header_row + 1, ws.max_row + 1):
        for col_idx in range(1, max_col + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            if isinstance(cell.value, float):
                header_text = str(ws.cell(row=header_row, column=col_idx).value or "")
                if "SOH" in header_text or "保持率" in header_text or "比例" in header_text:
                    cell.number_format = "0.00%"
                elif "因子" in header_text:
                    cell.number_format = "0.0000"
                else:
                    cell.number_format = "#,##0.00"


def _config_params_frame(config: SimulationConfig) -> pd.DataFrame:
    b, f, d = config.battery, config.financial, config.dispatch
    rows = [
        ("项目信息", "项目名称", config.project_name, ""),
        ("项目信息", "电价来源说明", config.tariff_source_note, ""),
        ("项目信息", "是否官方电价标注", "是（用户声明）" if config.tariff_is_official else "否（演示或自定义电价）", ""),
        ("电池参数", "额定容量 nominal_capacity_kwh", b.nominal_capacity_kwh, "kWh"),
        ("电池参数", "额定功率（交流侧） power_kw", b.power_kw, "kW"),
        ("电池参数", "往返效率 round_trip_efficiency", b.round_trip_efficiency, "小数"),
        ("电池参数", "最低 SOC min_soc", b.min_soc, "小数"),
        ("电池参数", "最高 SOC max_soc", b.max_soc, "小数"),
        ("电池参数", "初始 SOC initial_soc", b.initial_soc, "小数"),
        ("电池参数", "年容量衰减率 annual_degradation_rate", b.annual_degradation_rate, "小数"),
        ("电池参数", "最低 SOH 退役阈值 min_soh", b.min_soh, "0为不启用"),
        ("电池参数", "额定循环寿命 cycle_life", b.cycle_life, "次"),
        ("电池参数", "启用循环寿命限制", b.enable_cycle_life_limit, "布尔"),
        ("财务参数", "系统单价 unit_cost_yuan_per_wh", f.unit_cost_yuan_per_wh, "元/Wh"),
        ("财务参数", "测算年限 project_years", f.project_years, "年"),
        ("财务参数", "其他初始投资 additional_capex_yuan", f.additional_capex_yuan, "元"),
        ("财务参数", "年运维费率 annual_om_rate", f.annual_om_rate, "占初始CAPEX比例"),
        ("财务参数", "运维费年增长率 om_escalation_rate", f.om_escalation_rate, "小数"),
        ("财务参数", "电价年增长率 tariff_escalation_rate", f.tariff_escalation_rate, "小数"),
        ("财务参数", "折现率 discount_rate", f.discount_rate, "小数"),
        ("财务参数", "期末残值率 residual_value_rate", f.residual_value_rate, "占初始CAPEX比例"),
        ("财务参数", "辅助用电功率 auxiliary_power_kw", f.auxiliary_power_kw, "kW"),
        ("财务参数", "净收益分成比例 revenue_share", f.revenue_share, "小数"),
        ("财务参数", "按需量计费电价 demand_charge_price_yuan_per_kw_month", f.demand_charge_price_yuan_per_kw_month, "元/(kW·月)，0为不计需量"),
        ("调度参数", "调度策略 strategy", d.strategy, "lp=线性规划 / rule=规则"),
        ("调度参数", "每日最大等效循环次数 max_cycles_per_day", d.max_cycles_per_day, "按额定容量折算"),
        ("调度参数", "最低净收益门槛 min_spread_threshold", d.min_spread_threshold, "元/kWh电网放电"),
        ("调度参数", "充电时段标签 charge_labels", "/".join(d.charge_labels), "规则策略使用"),
        ("调度参数", "放电时段标签 discharge_labels", "/".join(d.discharge_labels), "规则策略使用"),
        ("调度参数", "前瞻时长 lookahead_hours", d.lookahead_hours, "小时（规则策略）"),
        ("调度参数", "时间步长 interval_minutes", d.interval_minutes, "分钟"),
        ("调度参数", "仿真日历年 calendar_year", d.calendar_year, "年"),
        ("派生指标", "初始总投资 CAPEX", f.capex_total_yuan(b.nominal_capacity_kwh), "元"),
        ("派生指标", "充电效率 η_c = √RTE", b.charge_efficiency, "小数"),
        ("派生指标", "放电效率 η_d = √RTE", b.discharge_efficiency, "小数"),
        ("负荷与防逆流", "启用企业负荷曲线 load.enabled", config.load.enabled, "布尔"),
        ("负荷与防逆流", "负荷来源类型 source_type", config.load.source_type, "preset/typical_24h/annual_hourly"),
        ("负荷与防逆流", "负荷来源说明", config.load.source_note if config.load.enabled else "未启用负荷曲线", ""),
        ("负荷与防逆流", "允许余电上网 allow_grid_export", config.load.allow_grid_export, "False=严格防逆流"),
        ("负荷与防逆流", "余电上网电价 feed_in_tariff_yuan_per_kwh", config.load.feed_in_tariff_yuan_per_kwh, "元/kWh"),
        ("负荷与防逆流", "关口最大购电功率上限 max_grid_import_kw", config.load.max_grid_import_kw, "kW，0为不限制"),
        ("复现标识", "配置指纹（SHA-256）", config.fingerprint(), "规范化JSON的SHA-256"),
    ]
    return pd.DataFrame(rows, columns=["参数分组", "参数名称", "取值", "单位/说明"])


def export_excel_bytes(
    result: ProjectResult,
    sensitivity_tables: dict[str, pd.DataFrame] | None = None,
    hourly_year: int | None = None,
    extra_tables: dict[str, pd.DataFrame] | None = None,
) -> bytes:
    """生成带格式的多 Sheet Excel 测算报告，返回文件字节。

    - 启用负荷曲线时自动附加“月度最大需量对账”工作表（首运行年）；
    - ``extra_tables`` 可传入额外的对比表（如容量配比寻优、策略对比、手算对账表），自动并入独立工作表。
    """
    buffer = BytesIO()
    header_rows: dict[str, int] = {}

    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        # 1. 测算摘要
        summary_df = metrics_dataframe(result.metrics)
        summary_startrow = 6  # Excel 第 7 行是表头
        summary_df.to_excel(writer, sheet_name="测算摘要", index=False, startrow=summary_startrow)
        header_rows["测算摘要"] = summary_startrow + 1
        ws_sum = writer.sheets["测算摘要"]
        ws_sum["A1"] = f"{result.config.project_name} — 峰谷套利测算摘要"
        ws_sum["A1"].font = _TITLE_FONT
        ws_sum["A2"] = f"电价来源说明：{result.config.tariff_source_note}"
        ws_sum["A3"] = DISCLAIMER_TEXT
        ws_sum["A3"].font = _WARN_FONT
        ws_sum["A3"].alignment = Alignment(wrap_text=True, vertical="top")
        ws_sum.merge_cells(start_row=3, start_column=1, end_row=4, end_column=5)
        ws_sum["A5"] = f"调度策略：{result.config.dispatch.strategy.upper()} ｜ 价差倍数：{result.spread_multiplier:.3f} ｜ 仿真日历年：{result.config.dispatch.calendar_year}"
        ws_sum["A6"] = f"配置指纹（SHA-256）：{(result.config_hash or result.config.fingerprint())[:16]}…（完整值见“参数配置”表）"

        # 2. 参数配置
        params_df = _config_params_frame(result.config)
        params_df.to_excel(writer, sheet_name="参数配置", index=False, startrow=2)
        header_rows["参数配置"] = 3
        ws_p = writer.sheets["参数配置"]
        ws_p["A1"] = f"完整配置指纹（SHA-256）：{result.config_hash or result.config.fingerprint()}"
        ws_p["A1"].font = Font(bold=True)

        # 3. 电价规则
        rules_df = rules_to_dataframe(result.config.tariff_rules).rename(columns=CSV_EXPORT_COLUMNS)
        rules_df.to_excel(writer, sheet_name="电价时段规则", index=False, startrow=2)
        header_rows["电价时段规则"] = 3
        writer.sheets["电价时段规则"]["A1"] = f"电价来源：{result.config.tariff_source_note}"
        writer.sheets["电价时段规则"]["A1"].font = _WARN_FONT

        # 4. 年度经济测算
        result.yearly.rename(columns=YEARLY_COLUMN_LABELS).to_excel(
            writer, sheet_name="年度经济测算", index=False
        )
        header_rows["年度经济测算"] = 1

        # 5. 现金流与折现
        result.cashflow.rename(columns=CASHFLOW_COLUMN_LABELS).to_excel(
            writer, sheet_name="现金流与折现", index=False
        )
        header_rows["现金流与折现"] = 1

        # 6. 逐时仿真明细（若开启负荷曲线，附带月度需量对账表）
        try:
            hourly = result.hourly(hourly_year)
            hourly.rename(columns=INTERVAL_COLUMN_LABELS).to_excel(
                writer, sheet_name="逐时仿真明细", index=True, index_label="时间戳"
            )
            header_rows["逐时仿真明细"] = 1
            if "load_kw" in hourly.columns:
                mdf = build_monthly_demand_table(hourly, result.config.financial.demand_charge_price_yuan_per_kw_month)
                mdf = mdf.rename(
                    columns={
                        "month": "月份",
                        "baseline_max_demand_kw": "无储能基线最大需量(kW)",
                        "storage_max_demand_kw": "配储能后最大需量(kW)",
                        "peak_reduction_kw": "月度最大需量削减(kW)",
                        "demand_savings_yuan": "月度需量电费节省(元)",
                    }
                )
                mdf.to_excel(writer, sheet_name="月度最大需量对账", index=False, startrow=2)
                header_rows["月度最大需量对账"] = 3
                ws_m = writer.sheets["月度最大需量对账"]
                run_yr = int(hourly_year or (result.operations[0].year if result.operations else 1))
                ws_m["A1"] = (
                    f"第 {run_yr} 运行年；需量电价 = {result.config.financial.demand_charge_price_yuan_per_kw_month:.2f} 元/(kW·月)；"
                    "月度节省为负代表充电抬高了当月最大需量"
                )
                ws_m["A1"].font = _WARN_FONT
        except KeyError:
            pass

        # 7. 敏感性分析与附加对比表（可选，多 Sheet）
        used_names = set(writer.sheets.keys())
        combined_extra: dict[str, pd.DataFrame] = {}
        for k, v in (sensitivity_tables or {}).items():
            combined_extra[f"敏感性_{k}"] = v
        for k, v in (extra_tables or {}).items():
            combined_extra[k] = v
        for name, df in combined_extra.items():
            if df is None or len(df) == 0:
                continue
            sheet = _safe_sheet_name(name, used_names)
            df.to_excel(writer, sheet_name=sheet, index=False)
            header_rows[sheet] = 1

        for sheet_name, header_row in header_rows.items():
            _style_sheet(writer.sheets[sheet_name], header_row)
        for ws in writer.sheets.values():
            ws.freeze_panes = f"A{header_rows.get(ws.title, 1) + 1}"

    return buffer.getvalue()


def export_hourly_csv(result: ProjectResult, year: int | None = None) -> bytes:
    """导出指定运行年的逐时明细 CSV（UTF-8 BOM，可直接用 Excel 打开）。"""
    df = result.hourly(year).copy()
    df.index.name = "timestamp"
    return df.rename(columns=INTERVAL_COLUMN_LABELS).to_csv(index=True).encode("utf-8-sig")


def export_monthly_demand_csv(result: ProjectResult, year: int | None = None) -> bytes:
    """导出首运行年（或指定运行年）的月度最大需量对账 CSV（UTF-8 BOM）。"""
    hourly = result.hourly(year)
    mdf = build_monthly_demand_table(hourly, result.config.financial.demand_charge_price_yuan_per_kw_month)
    mdf = mdf.rename(
        columns={
            "month": "月份",
            "baseline_max_demand_kw": "无储能基线最大需量(kW)",
            "storage_max_demand_kw": "配储能后最大需量(kW)",
            "peak_reduction_kw": "月度最大需量削减(kW)",
            "demand_savings_yuan": "月度需量电费节省(元)",
        }
    )
    return mdf.to_csv(index=False).encode("utf-8-sig")


def export_yearly_csv(result: ProjectResult) -> bytes:
    """导出逐年经济测算汇总 CSV（UTF-8 BOM）。"""
    df = result.yearly.rename(columns=YEARLY_COLUMN_LABELS)
    return df.to_csv(index=False).encode("utf-8-sig")


def config_to_json_bytes(config: SimulationConfig) -> bytes:
    return config.to_json(indent=2).encode("utf-8")


def _df_to_markdown(df: pd.DataFrame, max_rows: int | None = None) -> str:
    """不依赖第三方 tabulate 的简易 Markdown 表格生成器。"""
    view = df if max_rows is None else df.head(max_rows)
    cols = [str(c) for c in view.columns]
    lines = ["| " + " | ".join(cols) + " |", "| " + " | ".join(["---"] * len(cols)) + " |"]
    for _, row in view.iterrows():
        cells = []
        for val in row:
            if val is None or (isinstance(val, float) and pd.isna(val)):
                cells.append("—")
            elif isinstance(val, float):
                cells.append(f"{val:,.4f}".rstrip("0").rstrip(".") if abs(val) < 100 else f"{val:,.2f}")
            else:
                cells.append(str(val).replace("|", "\\|"))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def build_markdown_report(
    result: ProjectResult,
    sensitivity_tables: dict[str, pd.DataFrame] | None = None,
) -> str:
    """生成结构完整、可直接提交的 Markdown 测算报告。"""
    cfg = result.config
    b, f, d = cfg.battery, cfg.financial, cfg.dispatch
    m = result.metrics

    kpi_keys = [
        "capex_total_yuan",
        "irr",
        "npv_yuan",
        "static_payback_years",
        "discounted_payback_years",
        "first_year_gross_arbitrage_yuan",
    ]
    if cfg.load.enabled or f.demand_charge_price_yuan_per_kw_month > 0:
        kpi_keys.extend(
            ["first_year_demand_savings_yuan", "first_year_total_gross_benefit_yuan", "first_year_self_use_ratio"]
        )
    kpi_keys.extend(
        [
            "first_year_net_cash_flow_yuan",
            "first_year_equivalent_cycles",
            "total_equivalent_cycles",
            "actual_ac_round_trip_efficiency",
            "total_operating_years",
        ]
    )
    kpi_rows = []
    for key in kpi_keys:
        name, unit, _, desc = METRIC_META[key]
        kpi_rows.append(
            {
                "指标": f"{name}（{unit}）",
                "结果": format_metric(key, m[key]),
                "口径说明": desc,
            }
        )

    brief_cols = [
        "year_index",
        "soh",
        "charge_grid_kwh",
        "discharge_grid_kwh",
        "gross_arbitrage_yuan",
    ]
    if f.demand_charge_price_yuan_per_kw_month > 0:
        brief_cols.append("demand_savings_yuan")
    brief_cols.extend(["om_cost_yuan", "net_cash_flow_yuan", "equivalent_cycles"])
    yearly_brief = result.yearly[brief_cols].copy()
    yearly_brief["charge_grid_kwh"] = yearly_brief["charge_grid_kwh"] / 1e4
    yearly_brief["discharge_grid_kwh"] = yearly_brief["discharge_grid_kwh"] / 1e4
    money_cols = ["gross_arbitrage_yuan", "om_cost_yuan", "net_cash_flow_yuan"]
    rename_map = {
        "year_index": "运行年",
        "soh": "SOH",
        "charge_grid_kwh": "充电量(万kWh)",
        "discharge_grid_kwh": "放电量(万kWh)",
        "gross_arbitrage_yuan": "电能套利毛收益(万元)",
        "demand_savings_yuan": "需量电费节省(万元)",
        "om_cost_yuan": "运维成本(万元)",
        "net_cash_flow_yuan": "净现金流(万元)",
        "equivalent_cycles": "等效循环(次)",
    }
    if "demand_savings_yuan" in brief_cols:
        money_cols.append("demand_savings_yuan")
    for col in money_cols:
        yearly_brief[col] = yearly_brief[col] / 1e4
    yearly_brief = yearly_brief.rename(columns=rename_map)

    params_md = pd.DataFrame(
        [
            {"参数": "额定容量 / 额定功率", "取值": f"{b.nominal_capacity_kwh:,.0f} kWh / {b.power_kw:,.0f} kW"},
            {"参数": "往返效率（η_c=η_d=√RTE）", "取值": f"{b.round_trip_efficiency:.2%}"},
            {"参数": "SOC 运行区间 / 初始 SOC", "取值": f"{b.min_soc:.0%}–{b.max_soc:.0%} / {b.initial_soc:.0%}"},
            {"参数": "年容量衰减率", "取值": f"{b.annual_degradation_rate:.2%}"},
            {"参数": "系统单价", "取值": f"{f.unit_cost_yuan_per_wh:.3f} 元/Wh"},
            {"参数": "年运维费率 / 折现率", "取值": f"{f.annual_om_rate:.2%} / {f.discount_rate:.2%}"},
            {"参数": "测算年限 / 仿真日历年", "取值": f"{f.project_years} 年 / {d.calendar_year} 年"},
            {"参数": "调度策略", "取值": "线性规划经济最优（LP）" if d.strategy == "lp" else "规则策略（低充高放）"},
            {"参数": "每日最大等效循环次数", "取值": f"{d.max_cycles_per_day:.2f}（按额定容量折算）"},
            {"参数": "时间步长", "取值": f"{d.interval_minutes} 分钟"},
        ]
    )

    full_hash = result.config_hash or cfg.fingerprint()
    lines = [
        f"# {cfg.project_name} — 工商业储能峰谷套利测算报告",
        "",
        f"> **{DISCLAIMER_TEXT}**",
        "",
        f"- 电价来源说明：{cfg.tariff_source_note}",
        f"- 电价官方性质标注：{'用户声明为官方政策电价（请自行核对时效）' if cfg.tariff_is_official else '教学演示或用户自定义电价（非官方背书）'}",
        f"- 调度策略：{'线性规划（LP）' if d.strategy == 'lp' else '规则策略'} ｜ 价差倍数：{result.spread_multiplier:.3f}",
        f"- 配置指纹（SHA-256）：`{full_hash}`",
        "",
        "## 1. 核心测算结论",
        "",
        _df_to_markdown(pd.DataFrame(kpi_rows)),
        "",
        "## 2. 关键输入参数",
        "",
        _df_to_markdown(params_md),
        "",
        "## 3. 分时电价规则",
        "",
        _df_to_markdown(rules_to_dataframe(cfg.tariff_rules)),
        "",
        "## 4. 逐年运行与现金流",
        "",
        _df_to_markdown(yearly_brief),
        "",
        "## 5. 口径与模型方法摘要",
        "",
        "- 计量口径：充电量与放电量均为电网交流侧计量点电量。未启用负荷曲线时按“储能放电均可抵扣分时电费”测算；开启负荷曲线后，自用放电抵扣分时电费、余电上网按上网电价结算（严格防逆流时上网电量为 0）。",
        "- 效率拆分：往返效率 RTE 对称开方得到 η_c = η_d = √RTE；电池储能变化 = η_c·充电电量 − 放电电量/η_d。",
        "- 容量衰减：第 y 年 SOH = (1 − 年衰减率)^(y−1)，当年可用容量 = 额定容量 × SOH。",
        "- 循环定义：1 次等效循环（EFC）= 电池侧放电电量达到 1 倍额定容量（注意 DOD 为 80% 时每天 2 次满充满放对应 1.6 EFC/天）。",
        "- 需量节省（可选）：Σ_月 (基线月最大负荷 − 储能后月最大净负荷) × 按需量计费电价；与电能套利毛收益相加构成总毛收益，按同一分成比例计入现金流。",
        "- 现金流口径：全投资、税前、不含融资杠杆；期末残值 = 初始总投资 × 残值率（计入最后一个运行年）；规则策略额外计入年末 SOC 库存结算，避免将初始电池库存消耗计为利润。",
        "- LP 目标函数使用磨损成本与最低净收益门槛引导调度，不在现金流中重复扣减电池老化成本（老化已由 SOH 折减体现）；启用需量电价时 LP 同时最小化月度最大需量变量 M_m 以最大化总毛收益。",
    ]

    if cfg.load.enabled:
        if result.operations and result.operations[0].intervals is not None:
            mdf = build_monthly_demand_table(
                result.operations[0].intervals, f.demand_charge_price_yuan_per_kw_month
            ).rename(
                columns={
                    "month": "月份",
                    "baseline_max_demand_kw": "基线最大需量(kW)",
                    "storage_max_demand_kw": "储能后最大需量(kW)",
                    "peak_reduction_kw": "最大需量削减(kW)",
                    "demand_savings_yuan": "月度需量节省(元)",
                }
            )
            mdf["月度需量节省(元)"] = mdf["月度需量节省(元)"].round(2)
            lines.extend(
                [
                    "",
                    "### 首运行年月度最大需量对账（开启负荷曲线）",
                    "",
                    f"- 负荷来源：{cfg.load.source_note}",
                    f"- 消纳模式：{'允许余电上网（上网电价 ' + format(cfg.load.feed_in_tariff_yuan_per_kwh, '.3f') + ' 元/kWh）' if cfg.load.allow_grid_export else '严格防逆流（不向电网反送电）'}",
                    f"- 关口最大购电功率上限：{cfg.load.max_grid_import_kw:.1f} kW（0 表示不限制）",
                    "",
                    _df_to_markdown(mdf),
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "### 负荷与需量说明（开启负荷曲线）",
                    "",
                    f"- 负荷来源：{cfg.load.source_note}；负荷约束已作用于各运行年仿真（当前未保留逐时明细，故不展开月度需量表）。",
                ]
            )

    if result.stopped_reason:
        lines.extend(["", f"**寿命/阈值停止说明**：{result.stopped_reason}"])
    if result.warnings:
        lines.extend(["", "## 6. 风险提示与模型警告", ""])
        lines.extend(f"- {w}" for w in result.warnings)

    if sensitivity_tables:
        lines.extend(["", "## 7. 敏感性分析结果", ""])
        for name, df in sensitivity_tables.items():
            lines.extend([f"### {name}", "", _df_to_markdown(df), ""])

    lines.extend(
        [
            "",
            "---",
            "*由 bess-arbitrage 生成。模型方法详见仓库 `docs/methodology.md`。*",
            "",
        ]
    )
    return "\n".join(lines)


def build_manifest_dict(result: ProjectResult) -> dict:
    """构造配置与结果指纹清单（供 CLI 与 Web ZIP 复算包共用同一格式）。"""
    from . import __version__

    cfg = result.config
    return {
        "schema_version": 1,
        "tool_name": "bess-arbitrage",
        "tool_version": __version__,
        "config_sha256": result.config_hash or cfg.fingerprint(),
        "spread_multiplier": float(result.spread_multiplier),
        "strategy": cfg.dispatch.strategy,
        "interval_minutes": int(cfg.dispatch.interval_minutes),
        "calendar_year": int(cfg.dispatch.calendar_year),
        "source_note": cfg.tariff_source_note,
    }


def export_repro_bundle_zip_bytes(result: ProjectResult) -> bytes:
    """打包可复现 ZIP（config.json / metrics.json / manifest.json / report.md / report.xlsx / yearly_cashflow.csv）。

    用户解压后在终端执行 ``bess-arbitrage verify --input-dir <解压目录>`` 即可一键核验结果未被篡改、
    可完整复现。目录内额外附带 README_复算说明.txt 引导非技术读者。
    """
    manifest = build_manifest_dict(result)
    files: dict[str, bytes] = {
        "config.json": config_to_json_bytes(result.config),
        "metrics.json": (json.dumps(result.metrics, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
        "yearly_cashflow.csv": export_yearly_csv(result),
        "report.md": build_markdown_report(result).encode("utf-8"),
        "report.xlsx": export_excel_bytes(result, hourly_year=1),
    }
    manifest["files"] = sorted(files.keys())
    files["manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    files["README_复算说明.txt"] = (
        "本压缩包为 bess-arbitrage 可复现测算结果包。\n"
        "1. 安装依赖后（或仓库内 pip install -e .），在终端运行：\n"
        "   bess-arbitrage verify --input-dir <本目录>\n"
        "   未安装本地包时，在仓库根目录运行：PYTHONPATH=src python -m bess_arbitrage verify --input-dir <本目录>\n"
        "2. verify 会读取 config.json 重新完整仿真，并与 metrics.json 逐项比对，同时核对 manifest.json 中的 SHA-256 配置指纹。\n"
        f"3. {DISCLAIMER_TEXT}\n"
    ).encode()
    buf = BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()
