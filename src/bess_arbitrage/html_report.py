"""自包含单文件离线 HTML 测算报告生成器（可直接双击浏览、在线分享或用浏览器“打印 → 另存为 PDF”）。

设计目标与工程特性
------------------
1. **完全离线自包含**：内联全部 CSS；第 1 张 Plotly 交互图内嵌完整 ``plotly.js``，后续图复用同一运行时（``include_plotlyjs=False``）。
   不引用任何外部 CDN 的 JS 或 CSS，双击本地 ``.html`` 文件即可完整交互浏览，无需启动 Python 或联网。
2. **核心与展示彻底解耦**：纯函数接收已算好的 ``ProjectResult`` 及可选的 ``FinancingReport``、``MonthlyBillResult``、
   ``LifeAnalysisResult``、``OfficialPolicy``，不在报告函数内重新求解 LP，毫秒级组装（仅 Plotly 序列化耗时 <0.5s）。
3. **打印/PDF 友好**：内置 ``@media print`` 规则，自动去除多余边距阴影、避免卡片与表格跨页截断、强制图表分页友好，
   浏览器 Ctrl/Cmd+P → “另存为 PDF” 即可得到排版整洁的正式 PDF 报告。
4. **数字口径一致与安全转义**：所有数值直接读取对应结果对象计算后的浮点值，不做二次模型推导；
   所有文本字段使用 ``html.escape`` 严格转义，防止自定义项目名称或来源说明中包含 ``<script>`` 等字符造成注入。
5. **诚实标注**：报告头部显著位置标注电价/负荷来源属性（演示数据或用户声明官方）、“模型指标以实际运行为准”、
   参数指纹 ``config_hash`` 与生成时间，保证报告在脱离代码上下文转发后依然可追溯。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import datetime
from html import escape as html_escape
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from .billing import MonthlyBillResult
from .charts import (
    cashflow_figure,
    config_source_label,
    daily_dispatch_figure,
    dod_life_distribution_figure,
    equity_jcurve_figure,
    load_netload_dispatch_figure,
    monthly_bill_comparison_figure,
)
from .degradation_life import LifeAnalysisResult
from .financing import FinancingReport
from .policy_tariffs import OfficialPolicy
from .simulation import ProjectResult

_CSS = """
:root {
  --primary: #0E7C66;
  --blue: #2563EB;
  --orange: #EA580C;
  --red: #DC2626;
  --ink: #0F172A;
  --muted: #475569;
  --border: #E2E8F0;
  --bg: #F8FAFC;
  --card: #FFFFFF;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 28px 20px 56px;
  font-family: 'Noto Sans CJK SC', 'Microsoft YaHei', 'PingFang SC', 'SimHei', -apple-system, sans-serif;
  background: var(--bg);
  color: var(--ink);
  line-height: 1.65;
  font-size: 14px;
}
.container { max-width: 1180px; margin: 0 auto; }
header.hero {
  background: linear-gradient(135deg, #0E7C66 0%, #115E59 100%);
  color: #fff;
  border-radius: 14px;
  padding: 26px 30px;
  margin-bottom: 22px;
}
header.hero h1 { margin: 0 0 8px; font-size: 25px; font-weight: 700; letter-spacing: 0.5px; }
header.hero .sub { opacity: 0.92; font-size: 13px; margin: 3px 0; }
.badge {
  display: inline-block;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  margin: 8px 8px 0 0;
  background: rgba(255,255,255,0.18);
  color: #fff;
}
.badge.warn { background: #FEF3C7; color: #92400E; }
section {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 22px 24px;
  margin-bottom: 20px;
}
h2 { margin: 0 0 14px; font-size: 18px; color: var(--primary); border-left: 4px solid var(--primary); padding-left: 10px; }
h3 { margin: 16px 0 8px; font-size: 15px; color: var(--ink); }
.kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin: 10px 0 4px; }
.kpi-card { background: #F8FAFC; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.kpi-card .label { color: var(--muted); font-size: 12.5px; margin-bottom: 6px; }
.kpi-card .value { font-size: 23px; font-weight: 700; color: var(--primary); line-height: 1.25; }
.kpi-card .value.blue { color: var(--blue); }
.kpi-card .value.orange { color: var(--orange); }
.kpi-card .foot { color: var(--muted); font-size: 11.5px; margin-top: 5px; }
.table-wrap { overflow-x: auto; margin: 10px 0 6px; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { border: 1px solid var(--border); padding: 6px 6px; text-align: left; vertical-align: middle; line-height: 1.35; }
th { background: #F1F5F9; font-weight: 600; color: #1E293B; white-space: normal; font-size: 11.5px; }
tr:nth-child(even) td { background: #FAFCFE; }
tr.total-row td { background: #ECFDF5; font-weight: 700; }
td.num { text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }
.note-box { background: #FFFBEB; border-left: 4px solid #F59E0B; padding: 10px 14px; border-radius: 6px; margin: 12px 0; font-size: 13px; color: #78350F; }
.info-box { background: #EFF6FF; border-left: 4px solid #2563EB; padding: 10px 14px; border-radius: 6px; margin: 12px 0; font-size: 13px; color: #1E3A8A; }
ul.tight { margin: 6px 0; padding-left: 20px; }
ul.tight li { margin-bottom: 4px; }
code.hash { background: #F1F5F9; padding: 2px 6px; border-radius: 4px; font-family: monospace; font-size: 12px; word-break: break-all; }
a { color: var(--blue); text-decoration: none; word-break: break-all; }
a:hover { text-decoration: underline; }
footer { color: var(--muted); font-size: 12px; text-align: center; margin-top: 20px; }
@media print {
  @page { size: A4 landscape; margin: 10mm; }
  body { background: #fff; padding: 0; font-size: 11px; }
  header.hero { background: #0E7C66 !important; -webkit-print-color-adjust: exact; print-color-adjust: exact; padding: 16px 20px; border-radius: 8px; }
  section { box-shadow: none; break-inside: auto; page-break-inside: auto; border-radius: 6px; padding: 14px 16px; margin-bottom: 12px; }
  .kpi-card, tr, .note-box, .info-box { break-inside: avoid; page-break-inside: avoid; }
  h2, h3 { break-after: avoid; page-break-after: avoid; }
  .table-wrap { overflow-x: visible; }
  table { font-size: 10px; }
  th, td { padding: 4px 6px; }
  .js-plotly-plot { break-inside: avoid; page-break-inside: avoid; }
}
"""


def _is_missing(val: Any) -> bool:
    if val is None:
        return True
    try:
        return bool(pd.isna(val))
    except (TypeError, ValueError):
        return False


def _fmt_num(val: Any, digits: int = 2) -> str:
    if _is_missing(val):
        return "—"
    if isinstance(val, (bool, np.bool_)):
        return "是" if bool(val) else "否"
    try:
        f = float(val)
    except (TypeError, ValueError):
        return html_escape(str(val))
    if not math.isfinite(f):
        return "—"
    return f"{f:,.{digits}f}"


def _fmt_pct(val: Any, digits: int = 2, *, fraction: bool = True) -> str:
    """百分比格式化；``fraction=True`` 表示输入为小数比率（如 0.289 输出 28.90%），否则输入已是百分数数值。"""
    if _is_missing(val):
        return "—"
    try:
        f = float(val)
    except (TypeError, ValueError):
        return html_escape(str(val))
    if not math.isfinite(f):
        return "—"
    v = f * 100.0 if fraction else f
    return f"{v:.{digits}f}%"


def _df_to_html(
    df: pd.DataFrame,
    *,
    formatters: dict[str, Callable[[Any], str]] | None = None,
    default_digits: int = 2,
    highlight_last_row: bool = False,
) -> str:
    """将 DataFrame 转成带样式 class 的安全 HTML 表格（所有文本严格转义）。"""
    formatters = formatters or {}
    parts = ['<div class="table-wrap"><table><thead><tr>']
    for col in df.columns:
        parts.append(f"<th>{html_escape(str(col))}</th>")
    parts.append("</tr></thead><tbody>")
    n_rows = len(df)
    for r_idx, (_, row) in enumerate(df.iterrows()):
        tr_cls = ' class="total-row"' if (highlight_last_row and r_idx == n_rows - 1) else ""
        parts.append(f"<tr{tr_cls}>")
        for col in df.columns:
            val = row[col]
            if col in formatters:
                cell_txt = html_escape(formatters[col](val))
                is_num = True
            elif isinstance(val, (int, float, np.integer, np.floating)) and not isinstance(val, (bool, np.bool_)):
                cell_txt = _fmt_num(val, default_digits)
                is_num = True
            else:
                cell_txt = html_escape("—" if _is_missing(val) else str(val))
                is_num = False
            td_cls = ' class="num"' if is_num else ""
            parts.append(f"<td{td_cls}>{cell_txt}</td>")
        parts.append("</tr>")
    parts.append("</tbody></table></div>")
    return "".join(parts)


def _kpi(label: str, value: str, foot: str = "", color_cls: str = "") -> str:
    cls = f"value {color_cls}".strip()
    return (
        '<div class="kpi-card">'
        f'<div class="label">{html_escape(label)}</div>'
        f'<div class="{cls}">{html_escape(value)}</div>'
        f'<div class="foot">{html_escape(foot)}</div>'
        "</div>"
    )


def _fig_html(fig: go.Figure, *, first: bool, div_id: str) -> str:
    return fig.to_html(
        full_html=False,
        include_plotlyjs=("inline" if first else False),
        config={"displaylogo": False, "responsive": True, "locale": "zh-CN"},
        div_id=div_id,
    )


def _safe_filename(name: str) -> str:
    cleaned = "".join(ch for ch in str(name) if ch not in '\\/:*?"<>|\r\n\t').strip()
    return f"{cleaned or '工商业储能'}_测算报告.html"


def report_download_filename(project_name: str) -> str:
    """返回适合浏览器下载的报告文件名（去掉文件系统非法字符）。"""
    return _safe_filename(project_name)


def build_html_report(
    result: ProjectResult,
    *,
    financing_report: FinancingReport | None = None,
    bill_result: MonthlyBillResult | None = None,
    mode_comparison: dict[str, Any] | None = None,
    life_analysis: LifeAnalysisResult | None = None,
    policy: OfficialPolicy | None = None,
    extra_tables: dict[str, pd.DataFrame] | None = None,
    extra_notes: list[str] | None = None,
    generated_at: str | None = None,
) -> str:
    """生成完整自包含离线 HTML 测算报告字符串。

    Args:
        result: 核心测算结果 ``ProjectResult``（若只传 ``result`` 也能生成完整的标准测算报告）。
        financing_report: 可选投融资测算结果（附股权 J 曲线、还本付息表、IRR/NPV/DSCR）。
        bill_result: 可选月度电费账单结果（附月度前后账单、节省电费、对账桥）。
        mode_comparison: 可选 ``compare_basic_charge_modes`` 返回字典（附按需量 vs 按容量对比摘要表）。
        life_analysis: 可选雨流寿命分析结果（附 DOD 分布图与分箱表）。
        policy: 可选官方分时政策元数据（附文号、执行日期、浮动系数、gov.cn 原文链接）。
        extra_tables: 其他需要附入报告的中文表 ``{标题: DataFrame}``。
        extra_notes: 附加说明文字列表。
        generated_at: 报告生成时间字符串（默认当前本地时间；测试传入固定值可保证输出完全可复现）。

    Returns:
        完整 HTML 文档字符串（含 ``<!DOCTYPE html>``），可直接写入 UTF-8 ``.html`` 文件或传给下载按钮。
    """
    cfg = result.config
    m = result.metrics
    b = cfg.battery
    f = cfg.financial
    d = cfg.dispatch
    ts_str = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    source_label = config_source_label(cfg)

    irr_txt = "无实根" if m["irr"] is None else _fmt_pct(m["irr"])
    parts: list[str] = [
        "<!DOCTYPE html>",
        '<html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f"<title>{html_escape(cfg.project_name)} · 工商业储能测算报告</title>",
        f"<style>{_CSS}</style></head><body><div class=\"container\">",
        '<header class="hero">',
        f"<h1>{html_escape(cfg.project_name)} · 工商业储能测算报告</h1>",
        f'<div class="sub">{html_escape(source_label)}</div>',
        f'<div class="sub">生成时间：{html_escape(ts_str)} ｜ 参数指纹 config_hash：<code class="hash" style="background:rgba(255,255,255,0.15);color:#fff">{html_escape(str(result.config_hash))}</code></div>',
        '<span class="badge warn">模型估算结果，以实际运行为准</span>',
        f'<span class="badge">{"LP 线性规划最优调度" if d.strategy == "lp" else "规则调度策略"}</span>',
        f'<span class="badge">{b.nominal_capacity_kwh:,.0f} kWh / {b.power_kw:,.0f} kW</span>',
        "</header>",
    ]

    # ---- 1. 核心测算总览 ----
    npv_w = float(m["npv_yuan"]) / 1e4
    capex_w = float(m["capex_total_yuan"]) / 1e4
    net_profit_w = float(m["net_profit_total_yuan"]) / 1e4
    pb_static = m["static_payback_years"]
    pb_disc = m["discounted_payback_years"]
    pb_s = "未回收" if pb_static is None else f"{pb_static:.2f} 年"
    pb_d = "未回收" if pb_disc is None else f"{pb_disc:.2f} 年"
    load_note = ""
    if cfg.load.enabled:
        lr = m.get("first_year_self_use_ratio")
        lr_txt = "—" if lr is None else _fmt_pct(lr)
        load_note = f"｜首年储能自用率 {lr_txt}"
    parts.append(
        "<section><h2>一、核心投资测算指标（全投资税前口径）</h2>"
        '<div class="kpi-grid">'
        + _kpi("全投资税前 IRR", irr_txt, f"折现率基准 {f.discount_rate * 100:.2f}%")
        + _kpi("净现值 NPV", f"{npv_w:,.2f} 万元", f"按 {f.discount_rate * 100:.2f}% 折现", "blue")
        + _kpi("初始总投资 CAPEX", f"{capex_w:,.2f} 万元", f"含附加投资 {f.additional_capex_yuan / 1e4:.2f} 万元")
        + _kpi("静态 / 动态回收期", f"{pb_s} / {pb_d}", "动态按折现现金流计算", "orange")
        + _kpi("首年电能量毛套利", f"{float(m['first_year_gross_arbitrage_yuan']) / 1e4:,.2f} 万元", "扣辅助与运维前，未乘分成")
        + _kpi("首年需量电费变化（正=节省）", f"{float(m['first_year_demand_savings_yuan']) / 1e4:,.2f} 万元", f"电能量+需量合计 {float(m['first_year_total_gross_benefit_yuan']) / 1e4:.2f} 万元")
        + _kpi("首年业主净现金流", f"{float(m['first_year_net_cash_flow_yuan']) / 1e4:,.2f} 万元", f"业主分成 {f.revenue_share * 100:.0f}%｜扣运维与辅助用电")
        + _kpi(f"全周期累计净收益（{f.project_years}年计划）", f"{net_profit_w:,.2f} 万元", f"实际运行 {m['total_operating_years']:.2f} 年{load_note}", "blue")
        + "</div>"
    )

    # 交互图 1：现金流
    fig_cf = cashflow_figure(result, source_label=source_label)
    parts.append('<h3>1.1 项目全周期现金流与回收曲线（交互式，可缩放/悬停查看精确数值）</h3>')
    parts.append(_fig_html(fig_cf, first=True, div_id="chart_cashflow"))
    parts.append("</section>")

    # ---- 2. 运行曲线与核心参数 ----
    parts.append("<section><h2>二、典型运行曲线与模型输入参数</h2>")
    try:
        h1 = result.hourly(1)
    except KeyError:
        h1 = pd.DataFrame()
    if not h1.empty:
        idx = h1.index
        if isinstance(idx, pd.DatetimeIndex):
            summer_mask = (idx.month == 7) & (idx.day == 15)
            target_ts = pd.Timestamp(idx[summer_mask][0]) if bool(summer_mask.any()) else pd.Timestamp(idx[0])
            target_date = target_ts.date()
            src_short = f"数据来源：{source_label}"[:180]
            if cfg.load.enabled:
                fig_d = load_netload_dispatch_figure(
                    h1,
                    target_date,
                    source_label=src_short,
                    max_grid_import_kw=float(cfg.load.max_grid_import_kw),
                    allow_export=bool(cfg.load.allow_grid_export),
                )
            else:
                fig_d = daily_dispatch_figure(h1, target_date, b.min_soc, b.max_soc, source_label=src_short)
            parts.append(f"<h3>2.1 第 1 个运行年典型日（{target_date.isoformat()}）功率、电价与 SOC 曲线</h3>")
            parts.append(_fig_html(fig_d, first=False, div_id="chart_daily"))

    param_rows = [
        ("额定容量 / 额定功率", f"{b.nominal_capacity_kwh:,.1f} kWh / {b.power_kw:,.1f} kW", f"配置放电时长 {b.nominal_capacity_kwh / b.power_kw:.2f} h"),
        ("交流侧往返效率 RTE", f"{b.round_trip_efficiency * 100:.2f}%", f"单程效率 √RTE ≈ {b.charge_efficiency:.4f}（充放对称）"),
        ("SOC 允许范围 / 初始 SOC", f"{b.min_soc * 100:.1f}% – {b.max_soc * 100:.1f}%", f"初始 SOC {b.initial_soc * 100:.1f}%"),
        ("年衰减率 / 最低运行 SOH", f"{b.annual_degradation_rate * 100:.2f}% / {b.min_soh * 100:.1f}%", f"计划运营期 {f.project_years} 年"),
        ("循环寿命上限约束", f"{'启用（N=' + str(b.cycle_life) + ' 次）' if b.enable_cycle_life_limit else '未启用（仅线性SOH衰减）'}", f"标称 100% DOD 循环寿命 {b.cycle_life} 次"),
        ("单位容量投资单价", f"{f.unit_cost_yuan_per_wh:.3f} 元/Wh", f"折合 {f.unit_cost_yuan_per_wh * 1000:.0f} 元/kWh"),
        ("附加固定投资", f"{f.additional_capex_yuan:,.0f} 元", "并网/土建/开关柜等固定成本"),
        ("年运维费率 / 运维年增长率", f"{f.annual_om_rate * 100:.2f}% / {f.om_escalation_rate * 100:.2f}%", "首年运维 = CAPEX × 年运维费率"),
        ("折现率 / 残值率", f"{f.discount_rate * 100:.2f}% / {f.residual_value_rate * 100:.1f}%", "末年计入残值收入"),
        ("业主收益分成比例", f"{f.revenue_share * 100:.2f}%", "项目总毛收益中归属业主的部分"),
        ("辅助设备功率", f"{f.auxiliary_power_kw:.2f} kW", "液冷/温控等按购电价计费"),
        ("需量电价（按需量计费）", f"{f.demand_charge_price_yuan_per_kw_month:.2f} 元/(kW·月)", "仅在负荷曲线启用时产生需量收益"),
        ("策略与时间分辨率", f"{'LP 最优' if d.strategy == 'lp' else '规则策略'}，步长 {d.interval_minutes} 分钟", f"仿真起始日历年 {d.calendar_year}，价差倍数 {result.spread_multiplier:.3f}"),
        ("企业负荷与防逆流", f"{'启用' if cfg.load.enabled else '未启用'}", (
            f"防逆流模式 {'禁止上网' if not cfg.load.allow_grid_export else '允许余电上网'}"
            f"（上网电价 {cfg.load.feed_in_tariff_yuan_per_kwh:.3f} 元/kWh），关口购电上限 {cfg.load.max_grid_import_kw:.0f} kW"
        ) if cfg.load.enabled else "无负荷纯套利口径"),
        ("电价规则条数", f"{len(cfg.tariff_rules)} 条月度/星期分时规则", "支持深谷/谷/平/峰/尖峰五级时段与跨午夜规则"),
    ]
    pdf = pd.DataFrame(param_rows, columns=["参数项", "当前取值", "口径与补充说明"])
    parts.append("<h3>2.2 核心输入参数快照（与结果严格同源）</h3>")
    parts.append(_df_to_html(pdf, default_digits=2))
    parts.append("</section>")

    # ---- 3. 逐年现金流表 ----
    parts.append("<section><h2>三、逐年收益与全投资税前现金流明细</h2>")
    ydf = result.yearly.copy()
    if len(ydf):
        disp = pd.DataFrame(
            {
                "运行年": ydf["year_index"].astype(int),
                "日历年序": ydf["operating_year"].astype(int),
                "SOH(%)": ydf["soh"] * 100.0,
                "充电量(MWh)": ydf["charge_grid_kwh"] / 1000.0,
                "放电量(MWh)": ydf["discharge_grid_kwh"] / 1000.0,
                "电能量毛收益(元)": ydf["gross_arbitrage_yuan"],
                "需量节省(元)": ydf["demand_savings_yuan"],
                "业主分成收益(元)": ydf["owner_arbitrage_yuan"],
                "辅助用电成本(元)": ydf["aux_cost_yuan"],
                "运维成本(元)": ydf["om_cost_yuan"],
                "残值(元)": ydf["residual_value_yuan"],
                "当年净现金流(元)": ydf["net_cash_flow_yuan"],
            }
        )
        parts.append(
            _df_to_html(
                disp,
                formatters={"运行年": lambda v: str(int(v)), "日历年序": lambda v: str(int(v)), "SOH(%)": lambda v: f"{v:.2f}%"},
            )
        )
    else:
        parts.append('<div class="note-box">无有效运行年份（例如循环寿命/最低 SOH 在第 1 年前即耗尽）。</div>')
    parts.append("</section>")

    # ---- 4. 月度电费账单与计费比选 ----
    if bill_result is not None:
        parts.append("<section><h2>四、月度电费账单前后对比与全链路对账</h2>")
        bm = bill_result.metrics
        mode_cn = "按需量计费" if bill_result.params.basic_charge_mode == "demand" else "按变压器容量计费"
        parts.append(
            '<div class="kpi-grid">'
            + _kpi("配储前年总电费", f"{bm['annual_bill_before_yuan'] / 1e4:,.2f} 万元", f"计费方式：{mode_cn}")
            + _kpi("配储后年净电费", f"{bm['annual_bill_after_yuan'] / 1e4:,.2f} 万元", "扣减储能放电抵扣与余电上网收入", "blue")
            + _kpi("年度节省电费（账单口径）", f"{bm['annual_bill_savings_yuan'] / 1e4:,.2f} 万元", f"节费率 {bm['annual_bill_savings_pct']:.2f}%", "orange")
            + _kpi("最大需量削减量（正=削峰，负=抬峰）", f"{bm['max_demand_reduction_kw']:+,.1f} kW", f"年内最大需量：配储前 {bill_result.monthly_df['monthly_demand_before_kw'].max():,.1f} kW → 配储后 {bill_result.monthly_df['monthly_demand_after_kw'].max():,.1f} kW")
            + "</div>"
        )
        if bm["max_demand_reduction_kw"] < 0:
            parts.append(
                f'<div class="info-box"><strong>为什么最大需量反而上升但总电费仍下降？</strong>'
                f'储能充电在部分低负荷时段叠加抬高了关口净功率峰值（年内最大需量从 {bill_result.monthly_df["monthly_demand_before_kw"].max():,.1f} kW 变为 {bill_result.monthly_df["monthly_demand_after_kw"].max():,.1f} kW，'
                f'基本电费年净变化为 {-bm["annual_basic_charge_savings_yuan"] / 1e4:+,.2f} 万元），但储能低价充电/高价放电带来的电度电费净节省达 {bm["annual_energy_savings_yuan"] / 1e4:,.2f} 万元，'
                f'两者相抵后企业年总电费仍净节省 {bm["annual_bill_savings_yuan"] / 1e4:,.2f} 万元（节省率 {bm["annual_bill_savings_pct"]:.2f}%）。'
                "这体现了 LP 在“电能量收益”与“需量电费”之间按项目总收益最大化做联合权衡，而非机械地把需量压到零增加。</div>"
            )
        fig_bill = monthly_bill_comparison_figure(bill_result.monthly_df, source_label=source_label, mode_label=mode_cn)
        parts.append(_fig_html(fig_bill, first=False, div_id="chart_monthly_bill"))
        parts.append("<h3>4.1 逐月账单明细（账单口径直接节费 = 配储前总电费 − 配储后净电费）</h3>")
        mdf = bill_result.monthly_df
        disp_b = pd.DataFrame(
            {
                "月份": mdf["month"].astype(int).astype(str) + "月",
                "购电量(MWh)": mdf["import_kwh_after"] / 1000.0,
                "上网电量(MWh)": mdf["export_kwh_after"] / 1000.0,
                "配储前最大需量(kW)": mdf["monthly_demand_before_kw"],
                "配储后最大需量(kW)": mdf["monthly_demand_after_kw"],
                "配储前电度电费(元)": mdf["energy_cost_before_yuan"],
                "配储后电度电费(元)": mdf["energy_cost_after_yuan"],
                "上网电费收入(元)": mdf["feed_in_revenue_after_yuan"],
                "配储前基本电费(元)": mdf["basic_charge_before_yuan"],
                "配储后基本电费(元)": mdf["basic_charge_after_yuan"],
                "配储前总电费(元)": mdf["total_bill_before_yuan"],
                "配储后总电费(元)": mdf["total_bill_after_yuan"],
                "当月节省电费(元)": mdf["bill_savings_yuan"],
            }
        )
        # 加合计行
        sum_cols = [c for c in disp_b.columns if c not in ("月份", "配储前最大需量(kW)", "配储后最大需量(kW)")]
        total_row: dict[str, object] = {c: "" for c in disp_b.columns}
        total_row["月份"] = "全年合计"
        for c in sum_cols:
            total_row[c] = float(disp_b[c].sum())
        total_row["配储前最大需量(kW)"] = float(mdf["monthly_demand_before_kw"].max())
        total_row["配储后最大需量(kW)"] = float(mdf["monthly_demand_after_kw"].max())
        disp_b = pd.concat([disp_b, pd.DataFrame([total_row])], ignore_index=True)
        parts.append(_df_to_html(disp_b, highlight_last_row=True))

        parts.append("<h3>4.2 电费账单到项目净现金流的全链路对账桥（每一分钱去向可追溯）</h3>")
        parts.append('<div class="note-box">提示：账单节省是企业电费单直接少花的钱（全额归用户）；项目净现金流需再考虑收益分成、辅助设备用电与运维支出、期末残值。下表“桥接调节项”在标准工况下精确为 0。</div>')
        parts.append(_df_to_html(bill_result.reconciliation_df, formatters={"金额(元)": lambda v: f"{float(v):,.2f}"}))

        if mode_comparison is not None and "summary_df" in mode_comparison:
            parts.append("<h3>4.3 “按需量计费” vs “按变压器容量计费”比选</h3>")
            parts.append(_df_to_html(mode_comparison["summary_df"]))
            advice = mode_comparison.get("advice_lines") or []
            if isinstance(advice, list) and advice:
                parts.append('<ul class="tight">' + "".join(f"<li>{html_escape(str(x))}</li>" for x in advice) + "</ul>")
        parts.append("</section>")

    # ---- 5. 投融资与税务 ----
    if financing_report is not None:
        fm = financing_report.metrics
        parts.append("<section><h2>五、项目融资杠杆、折旧所得税与双口径回报</h2>")
        parts.append(
            '<div class="kpi-grid">'
            + _kpi("全投资税后 IRR（融资无关）", _fmt_pct(fm["unlevered_after_tax_irr"]), "不含利息税盾，不随贷款比例变化")
            + _kpi("资本金 IRR（股东口径）", _fmt_pct(fm["equity_irr"]), f"贷款比例 {financing_report.params.loan_ratio * 100:.0f}%、年利率 {financing_report.params.loan_annual_rate * 100:.2f}%", "orange")
            + _kpi("资本金 NPV", f"{fm['equity_npv_yuan'] / 1e4:,.2f} 万元", f"按资本金折现率 {fm['equity_discount_rate_used'] * 100:.2f}%", "blue")
            + _kpi("期初自筹资本金", f"{fm['equity_initial_yuan'] / 1e4:,.2f} 万元", f"贷款本金 {fm['loan_principal_yuan'] / 1e4:,.2f} 万元")
            + _kpi("最小偿债备付率 DSCR", "—" if fm["min_dscr"] is None else f"{fm['min_dscr']:.2f}", f"DSCR < 1.0 年份数：{fm['dscr_below_1_years']}")
            + _kpi("贷款利息总额 / 所得税总额(股东口径)", f"{fm['total_interest_yuan'] / 1e4:,.1f} / {fm['total_income_tax_levered_yuan'] / 1e4:,.1f} 万元", f"累计还本对账误差 {fm['principal_repay_diff_yuan']:.2e} 元", "blue")
            + "</div>"
        )
        fig_eq = equity_jcurve_figure(
            financing_report.schedule_df,
            fm["equity_initial_yuan"],
            equity_irr=fm["equity_irr"],
            source_label=source_label,
        )
        parts.append("<h3>5.1 资本金现金流 J 曲线</h3>")
        parts.append(_fig_html(fig_eq, first=False, div_id="chart_equity_jcurve"))
        parts.append("<h3>5.2 逐年还本付息、折旧与企业所得税明细</h3>")
        sdf = financing_report.schedule_df
        keep_cols = [
            "运行年", "税前经营现金流(元)", "折旧额(元)", "偿还本金(元)", "支付利息(元)",
            "期末贷款余额(元)", "股东口径所得税(元)", "全投资企业所得税(元)", "资本金现金流(元)", "全投资税后现金流(元)", "偿债备付率DSCR",
        ]
        parts.append(
            _df_to_html(
                sdf[keep_cols],
                formatters={
                    "运行年": lambda v: str(int(v)),
                    "偿债备付率DSCR": lambda v: "—" if _is_missing(v) else f"{float(v):.2f}",
                },
            )
        )
        parts.append("<h3>5.3 投融资与税务模型假设清单</h3>")
        parts.append('<ul class="tight">' + "".join(f"<li>{html_escape(x)}</li>" for x in financing_report.assumptions) + "</ul>")
        parts.append("</section>")

    # ---- 6. 官方政策溯源 ----
    if policy is not None:
        parts.append("<section><h2>六、官方分时电价政策溯源与浮动比例</h2>")
        parts.append(
            '<div class="info-box">'
            f"<strong>文号：</strong>{html_escape(policy.document_number)}（{html_escape(policy.title)}）<br>"
            f"<strong>生效日期与效力：</strong>{html_escape(policy.effective_date)} 起执行｜{html_escape(policy.validity_status)}<br>"
            f"<strong>适用范围：</strong>{html_escape(policy.scope_note)}<br>"
            f"<strong>官方浮动基数口径：</strong>{html_escape(policy.base_float_note)}"
            "</div>"
        )
        ratio_rows = [
            {"时段类型": k, "浮动系数 k": v, "相对关系说明": f"平段浮动基数的 {v:.4g} 倍（{'上浮 ' + f'{(v - 1) * 100:.2f}%' if v > 1.0 else ('下浮 ' + f'{(1 - v) * 100:.2f}%' if v < 1.0 else '基准平段')}）"}
            for k, v in policy.ratios.items()
        ]
        parts.append(_df_to_html(pd.DataFrame(ratio_rows), formatters={"浮动系数 k": lambda v: f"{float(v):.5f}".rstrip("0").rstrip(".")}))
        links_html = "".join(
            f'<li><a href="{html_escape(u)}" target="_blank" rel="noopener noreferrer">{html_escape(u)}</a></li>'
            for u in policy.source_urls
        )
        parts.append("<h3>官方原文链接（gov.cn 官方域名）</h3>")
        parts.append(f'<ul class="tight">{links_html}</ul>')
        parts.append(f'<div class="note-box"><strong>静态日历简化与边界披露：</strong>{html_escape(policy.simplifications_note)}<br><strong>基准价提醒：</strong>当前报告绝对电价 = 参与浮动平段基数 × 浮动系数 + 不参与浮动固定分量；若未填入当地当月代理购电/市场化交易电价公告数值，则基准价属于演示参数。</div>')
        parts.append("</section>")

    # ---- 7. 电池循环寿命与雨流分析 ----
    if life_analysis is not None:
        lm = life_analysis.metrics
        parts.append("<section><h2>七、ASTM E1049 雨流计数与电池循环寿命机理评估</h2>")
        life_yrs = lm["estimated_cycle_life_years"]
        life_txt = "—" if life_yrs is None else f"{life_yrs:.1f} 年"
        parts.append(
            '<div class="kpi-grid">'
            + _kpi("提取循环次数合计", f"{lm['rainflow_total_cycles']:,.1f} 次", f"含半循环 0.5 计权；守恒残差 {lm['closure_residual']:.2e}", "blue")
            + _kpi("雨流 DOD 加权等效循环", f"{lm['rainflow_dod_equivalent_cycles']:,.2f} 次", f"引擎年 EFC 口径：{lm['engine_equivalent_cycles']:.2f} 次")
            + _kpi("循环加权平均放电深度 DOD", f"{lm['dod_weighted_avg'] * 100:.2f}%", f"SOC 序列反转点数 {int(lm['reversal_count'])} 个")
            + _kpi("Miner 累计寿命损伤 D", f"{lm['miner_life_damage']:.6f}", f"幂律寿命指数 k={life_analysis.dod_exponent:g}，N_ref={life_analysis.ref_cycle_life:.0f} 次", "orange")
            + _kpi("线性外推循环寿命参考年数", life_txt, "仅按首年损伤速率外推，未计日历老化，非质保承诺", "blue")
            + "</div>"
        )
        fig_dod = dod_life_distribution_figure(
            life_analysis.dod_bins_df,
            miner_life_damage=lm["miner_life_damage"],
            dod_exponent=life_analysis.dod_exponent,
            source_label=source_label,
        )
        parts.append(_fig_html(fig_dod, first=False, div_id="chart_dod"))
        parts.append("<h3>7.1 DOD 分箱循环次数与损伤明细表</h3>")
        parts.append(
            _df_to_html(
                life_analysis.dod_bins_df,
                formatters={"全循环当量次数": lambda v: f"{float(v):,.2f}", "寿命损伤贡献": lambda v: f"{float(v):.6f}"},
            )
        )
        parts.append(
            '<div class="note-box"><strong>寿命模型诚实声明：</strong>ASTM E1049-85 雨流计数本身是确定性标准算法；'
            "但幂律 DOD-寿命映射 N(DOD)=N_ref×(DOD/DOD_ref)^(−k) 属于通用经验模型参数，非特定电芯厂实测衰减曲线，"
            "且未计入日历老化（与存储 SOC/温度相关的时间退化）。工程立项请替换为电芯厂商规格书寿命矩阵或第三方实测数据。</div>"
        )
        parts.append("</section>")

    # ---- 附加表与边界说明 ----
    if extra_tables:
        parts.append("<section><h2>八、补充数据表</h2>")
        for title, tdf in extra_tables.items():
            parts.append(f"<h3>{html_escape(str(title))}</h3>")
            parts.append(_df_to_html(tdf))
        parts.append("</section>")

    notes_html = "".join(f"<li>{html_escape(x)}</li>" for x in (extra_notes or []))
    if result.warnings:
        notes_html += "".join(f"<li>引擎运行提示：{html_escape(w)}</li>" for w in result.warnings)
    if result.stopped_reason:
        notes_html += f"<li>仿真提前停止原因：{html_escape(str(result.stopped_reason))}</li>"
    parts.append("<section><h2>附：模型边界、数据来源与免责声明</h2>")
    parts.append(
        '<ul class="tight">'
        "<li><strong>数据真实性声明：</strong>模型输出全部来自实际 LP（HiGHS 求解器）或规则仿真计算；内置电价与负荷为演示数据，"
        "政策模板包含官方时段与比例但默认基准价为演示参数，不代表当地实时交易结算电价。</li>"
        "<li><strong>核心边界简化：</strong>未单独建模设备衰减的非线性 SOH 耦合（主模型采用线性 SOH 年衰减率）、"
        "变电站容量租赁、需量罚款非线性外全部按合同线性/分段参数化；主模型现金流为全投资税前不含融资口径（如附投融资模块则另列杠杆后口径），"
        "不含增值税（VAT）及增值税附加。</li>"
        "<li><strong>复现与追溯：</strong>报告内所有指标均可通过包内同名核心模块对同一 JSON 配置复算；"
        f"配置 SHA256 指纹为 <code class=\"hash\">{html_escape(str(result.config_hash))}</code>。</li>"
        + notes_html +
        "<li><strong>免责声明：</strong>本工具输出仅供技术学习、方案比选与投资初筛参考，不构成投资、法律或税务建议；"
        "模型指标以实际运行为准，实际收益受电价政策调整、电网结算规则、电池运行环境及运维水平影响。</li>"
        "</ul></section>"
        "<footer>工商业储能峰谷套利测算工具 · bess_arbitrage · 单文件离线交互报告</footer>"
        "</div></body></html>"
    )
    return "".join(parts)


def write_html_report(
    output_path: str,
    result: ProjectResult,
    **kwargs: Any,
) -> str:
    """把报告写入指定 UTF-8 ``.html`` 路径并返回写入路径字符串。"""
    content = build_html_report(result, **kwargs)
    with open(output_path, "w", encoding="utf-8") as fh:
        fh.write(content)
    return output_path
