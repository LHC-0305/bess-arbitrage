"""内部英文字段到中文展示标签的映射与格式化，供界面、Excel、报告与 CLI 共用。"""

from __future__ import annotations

from typing import Any

import pandas as pd

YEARLY_COLUMN_LABELS = {
    "year_index": "运行年序号",
    "operating_year": "对应配置运行年",
    "time_years": "现金流折现时点(年)",
    "operating_fraction": "当年运行比例",
    "soh": "容量保持率SOH",
    "available_capacity_kwh": "可用容量(kWh)",
    "charge_grid_kwh": "电网侧充电量(kWh)",
    "discharge_grid_kwh": "电网侧放电量(kWh)",
    "charge_cost_yuan": "充电购电成本(元)",
    "discharge_revenue_yuan": "放电替代电费收益(元)",
    "soc_settlement_yuan": "年末SOC库存结算(元)",
    "gross_arbitrage_yuan": "电能套利毛收益(元)",
    "demand_savings_yuan": "需量电费节省(元)",
    "total_gross_benefit_yuan": "总毛收益_电能加需量(元)",
    "owner_arbitrage_yuan": "测算主体分成收益(元)",
    "aux_cost_yuan": "辅助用电成本(元)",
    "om_cost_yuan": "运维成本(元)",
    "residual_value_yuan": "期末残值(元)",
    "net_cash_flow_yuan": "当年净现金流(元)",
    "equivalent_cycles": "当年等效循环次数",
    "cumulative_equivalent_cycles": "累计等效循环次数",
    "avg_charge_price_yuan_per_kwh": "加权平均充电电价(元/kWh)",
    "avg_discharge_price_yuan_per_kwh": "加权平均放电电价(元/kWh)",
}

CASHFLOW_COLUMN_LABELS = {
    "period": "期数",
    "time_years": "折现时点(年)",
    "description": "说明",
    "cash_flow_yuan": "净现金流(元)",
    "discount_factor": "折现因子",
    "discounted_cf_yuan": "折现净现金流(元)",
    "cumulative_cf_yuan": "累计净现金流(元)",
    "cumulative_discounted_cf_yuan": "累计折现净现金流(元)",
}

INTERVAL_COLUMN_LABELS = {
    "price": "电价(元/kWh)",
    "period_type": "时段类型",
    "charge_grid_kwh": "充电量_电网侧(kWh)",
    "discharge_grid_kwh": "放电量_电网侧(kWh)",
    "charge_power_kw": "充电功率(kW)",
    "discharge_power_kw": "放电功率(kW)",
    "net_grid_power_kw": "储能净交换功率_充正放负(kW)",
    "soc_start_kwh": "时段初储能电量(kWh)",
    "soc_kwh": "时段末储能电量(kWh)",
    "soc_pct": "SOC(%)",
    "load_kw": "企业原始负荷(kW)",
    "net_load_kw": "配储能后关口净负荷(kW)",
    "self_use_discharge_kwh": "自用放电量_抵扣电费(kWh)",
    "export_discharge_kwh": "余电上网电量(kWh)",
}

# metric_key: (中文名, 单位, 格式类型, 口径说明)
METRIC_META: dict[str, tuple[str, str, str, str]] = {
    "capex_total_yuan": ("初始总投资 CAPEX", "万元", "wan", "容量×1000×系统单价 + 其他初始投资"),
    "irr": ("全投资税前内部收益率 IRR", "%", "pct", "使全周期净现值 NPV=0 的折现率（不扣除分成外税费/融资）"),
    "npv_yuan": ("净现值 NPV", "万元", "wan", "按设定折现率折现的各期净现金流之和（含第0年投资）"),
    "static_payback_years": ("静态投资回收期", "年", "years", "累计未折现现金流回正时间，年内按线性插值"),
    "discounted_payback_years": ("动态投资回收期", "年", "years", "累计折现现金流回正时间（采用设定折现率）"),
    "profitability_index": ("盈利指数 PI", "倍", "ratio", "(NPV + 初始投资) / 初始投资"),
    "first_year_discharge_revenue_yuan": ("首年放电总收益(自用+上网)", "万元", "wan", "自用放电量×分时电价 + 上网电量×上网电价（未开负荷时全为自用抵扣）"),
    "first_year_charge_cost_yuan": ("首年充电购电成本", "万元", "wan", "Σ 电网侧充电量 × 对应时段电价"),
    "first_year_gross_arbitrage_yuan": ("首年电能套利毛收益", "万元", "wan", "放电总收益 − 充电成本 + 年末SOC库存结算（未含需量节省）"),
    "first_year_demand_savings_yuan": ("首年需量电费节省", "万元", "wan", "Σ_月 (基线月最大负荷 − 储能后月最大净负荷) × 需量电价"),
    "first_year_total_gross_benefit_yuan": ("首年总毛收益(含需量)", "万元", "wan", "电能套利毛收益 + 需量电费节省"),
    "first_year_om_yuan": ("首年运维成本", "万元", "wan", "初始总投资 × 年运维费率"),
    "first_year_aux_cost_yuan": ("首年辅助用电成本", "万元", "wan", "辅助功率持续运行按各时段电价购电的费用"),
    "first_year_net_cash_flow_yuan": ("首年净现金流", "万元", "wan", "总毛收益×分成比例 − 辅助用电 − 运维成本"),
    "first_year_self_use_ratio": ("首年放电自用比例", "%", "pct", "自用放电量 / 总放电量（开启负荷曲线时适用）"),
    "first_year_self_use_discharge_kwh": ("首年自用放电量", "万kWh", "kwh_wan", "用于抵扣企业购电的放电电量"),
    "first_year_export_discharge_kwh": ("首年余电上网电量", "万kWh", "kwh_wan", "反送电网按上网电价结算的放电电量"),
    "first_year_equivalent_cycles": ("首年等效循环次数 EFC", "次/年", "num1", "电池侧放电电量 / 额定容量"),
    "avg_annual_equivalent_cycles": ("运行期年均等效循环次数", "次/年", "num1", "累计 EFC / 实际运行总年数"),
    "total_operating_years": ("实际累计运行年限", "年", "num1", "受寿命阈值影响时可能小于设定测算年限"),
    "operating_years_count": ("计入的运行年份数", "个", "int", "计入现金流的年度条目数量"),
    "first_year_soh": ("首年容量保持率 SOH", "%", "pct100", "(1 − 年衰减率)^(1−1)"),
    "final_soh": ("末个运行年容量保持率 SOH", "%", "pct100", "(1 − 年衰减率)^(最后运行年−1)"),
    "total_charge_grid_kwh": ("全周期电网侧充电量", "万kWh", "kwh_wan", "各运行年电网侧充电电量累计"),
    "total_discharge_grid_kwh": ("全周期电网侧放电量", "万kWh", "kwh_wan", "各运行年电网侧放电电量累计"),
    "total_equivalent_cycles": ("全周期累计等效循环次数", "次", "int_comma", "用于对照电池额定循环寿命"),
    "total_demand_savings_yuan": ("全周期需量电费节省", "万元", "wan", "各运行年需量电费节省之和（末年按当年运行比例折算）"),
    "net_profit_total_yuan": ("全周期累计净收益（含初始投资）", "万元", "wan", "未折现口径：Σ 全部现金流（含第0年投资）"),
    "actual_ac_round_trip_efficiency": ("实际交流侧充放电量比", "%", "pct", "电网侧总放电量 / 电网侧总充电量"),
    "first_year_avg_price_spread_yuan_per_kwh": ("首年加权充放电均价差", "元/kWh", "price", "首年放电加权均价 − 充电加权均价"),
}


def format_metric(metric_key: str, value: Any) -> str:
    """将指标值格式化为带千分位或百分号的中文界面字符串。"""
    if value is None:
        return "未回收" if "payback" in metric_key else ("无有效解" if metric_key == "irr" else "—")
    _, unit, fmt, _ = METRIC_META.get(metric_key, (metric_key, "", "raw", ""))
    v = float(value)
    if fmt == "wan":
        return f"{v / 1e4:,.2f}"
    if fmt == "pct":
        return f"{v * 100:.2f}%"
    if fmt == "pct100":
        return f"{v * 100:.2f}%"
    if fmt == "years":
        return f"{v:.2f} 年"
    if fmt == "num1":
        return f"{v:,.1f}"
    if fmt == "ratio":
        return f"{v:.3f}"
    if fmt == "int":
        return f"{int(round(v))}"
    if fmt == "int_comma":
        return f"{v:,.0f}"
    if fmt == "kwh_wan":
        return f"{v / 1e4:,.2f}"
    if fmt == "price":
        return f"{v:.3f}"
    return f"{v:,.3f} {unit}".strip()


def metrics_dataframe(metrics: dict[str, Any], keys: list[str] | None = None) -> pd.DataFrame:
    """生成包含原始数值、单位与说明的指标表（便于 Excel 二次计算）。"""
    selected = keys or list(METRIC_META.keys())
    rows = []
    for key in selected:
        if key not in METRIC_META:
            continue
        name, unit, fmt, desc = METRIC_META[key]
        raw = metrics.get(key)
        val: float | int | None = None
        if raw is not None:
            if fmt == "wan" or fmt == "kwh_wan":
                val = float(raw) / 1e4
            elif fmt in {"pct", "pct100"}:
                val = float(raw) * 100.0
            else:
                val = float(raw)
        rows.append({"指标编码": key, "指标名称": name, "数值": val, "单位": unit, "口径说明": desc})
    return pd.DataFrame(rows)
