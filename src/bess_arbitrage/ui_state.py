"""界面控件状态与 ``SimulationConfig`` 之间的纯函数转换。

将百分比、万元等界面友好单位在此统一换算为模型内部单位（小数、元），
使这部分逻辑脱离 Streamlit 运行时即可编写单元测试。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

import pandas as pd

from .load_profile import get_load_preset, typical_load_from_dataframe, typical_load_to_dataframe
from .models import SimulationConfig
from .tariff import dataframe_to_rules, rules_to_dataframe

STRATEGY_LABELS = {
    "lp": "LP 经济最优（线性规划）",
    "rule": "规则策略（低充高放）",
}

LOAD_SOURCE_LABELS = {
    "preset": "内置典型负荷模板（演示数据）",
    "typical_24h": "自定义典型日 24 点（工作日/周末）",
    "annual_hourly": "导入全年逐时负荷 CSV（8760 / 8784 点）",
}


def _split_labels(text: str) -> tuple[str, ...]:
    parts = [p.strip() for p in re.split(r"[,，、/|\s]+", str(text)) if p.strip()]
    return tuple(parts)


def state_from_config(config: SimulationConfig) -> dict[str, Any]:
    """把配置对象转换为扁平的 Streamlit session_state 初始字典（含负荷与需量参数）。"""
    b, f, d, ld = config.battery, config.financial, config.dispatch, config.load
    rules_df = rules_to_dataframe(config.tariff_rules)
    if ld.source_type == "typical_24h" and len(ld.workday_24h_kw) == 24:
        typical_df = typical_load_to_dataframe(ld.workday_24h_kw, ld.weekend_24h_kw)
    else:
        # 编辑器展示用：非 typical_24h 模式下预填对应模板的 24 点，便于用户切到自定义模式时直接编辑。
        # 传回 config 时 LoadConfig 会自动清空非激活来源的序列，因此 to_dict 往返仍严格相等。
        p = get_load_preset(ld.preset_key if ld.preset_key else "daytime_factory")
        typical_df = typical_load_to_dataframe(p.workday_24h_kw, p.weekend_24h_kw)
    return {
        "project_name": config.project_name,
        "tariff_source_note": config.tariff_source_note,
        "tariff_is_official": config.tariff_is_official,
        "rules_df": rules_df,
        "_rules_df_json": rules_df.to_json(orient="records"),
        "b_cap_kwh": float(b.nominal_capacity_kwh),
        "b_power_kw": float(b.power_kw),
        "b_rte_pct": float(round(b.round_trip_efficiency * 100, 4)),
        "b_min_soc_pct": float(round(b.min_soc * 100, 4)),
        "b_max_soc_pct": float(round(b.max_soc * 100, 4)),
        "b_initial_soc_pct": float(round(b.initial_soc * 100, 4)),
        "b_annual_deg_pct": float(round(b.annual_degradation_rate * 100, 4)),
        "b_min_soh_pct": float(round(b.min_soh * 100, 4)),
        "b_cycle_life": int(b.cycle_life),
        "b_enable_cycle_life": bool(b.enable_cycle_life_limit),
        "f_unit_cost": float(f.unit_cost_yuan_per_wh),
        "f_project_years": int(f.project_years),
        "f_additional_capex_wan": float(f.additional_capex_yuan / 1e4),
        "f_om_rate_pct": float(round(f.annual_om_rate * 100, 4)),
        "f_om_escalation_pct": float(round(f.om_escalation_rate * 100, 4)),
        "f_tariff_escalation_pct": float(round(f.tariff_escalation_rate * 100, 4)),
        "f_discount_pct": float(round(f.discount_rate * 100, 4)),
        "f_residual_pct": float(round(f.residual_value_rate * 100, 4)),
        "f_aux_kw": float(f.auxiliary_power_kw),
        "f_revenue_share_pct": float(round(f.revenue_share * 100, 4)),
        "f_wear_cost": float(f.wear_cost_yuan_per_kwh),
        "f_demand_price": float(f.demand_charge_price_yuan_per_kw_month),
        "d_strategy": d.strategy,
        "d_max_cycles_day": float(d.max_cycles_per_day),
        "d_min_threshold": float(d.min_spread_threshold),
        "d_charge_labels_text": ",".join(d.charge_labels),
        "d_discharge_labels_text": ",".join(d.discharge_labels),
        "d_lookahead_hours": int(d.lookahead_hours),
        "d_interval_minutes": int(d.interval_minutes),
        "d_calendar_year": int(d.calendar_year),
        "l_enabled": bool(ld.enabled),
        "l_source_type": str(ld.source_type),
        "l_preset_key": str(ld.preset_key or "daytime_factory"),
        "l_typical_df": typical_df,
        "l_annual_load_kw": tuple(float(x) for x in ld.annual_hourly_kw),
        "l_source_note": str(ld.source_note),
        "l_allow_export": bool(ld.allow_grid_export),
        "l_feed_in_price": float(ld.feed_in_tariff_yuan_per_kwh),
        "l_max_import_kw": float(ld.max_grid_import_kw),
    }


def _typical_pairs_for_state(state: Mapping[str, Any], source_type: str) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """提取典型日 24 点；仅在 typical_24h 激活时严格校验，其余模式给编辑器安全默认值。"""
    raw_df = state.get("l_typical_df")
    if source_type != "typical_24h":
        if isinstance(raw_df, pd.DataFrame) and {"workday_kw", "weekend_kw"}.issubset(raw_df.columns) and len(raw_df) == 24:
            return (
                tuple(float(x) for x in raw_df["workday_kw"]),
                tuple(float(x) for x in raw_df["weekend_kw"]),
            )
        p = get_load_preset(str(state.get("l_preset_key") or "daytime_factory"))
        return p.workday_24h_kw, p.weekend_24h_kw
    if raw_df is None:
        raise ValueError("典型日负荷表为空，请填写 24 小时工作日与周末负荷（kW）")
    df = raw_df.copy() if isinstance(raw_df, pd.DataFrame) else pd.DataFrame(raw_df)
    return typical_load_from_dataframe(df)


def config_from_state(state: Mapping[str, Any]) -> SimulationConfig:
    """从 session_state 映射构造并校验 ``SimulationConfig``（非法输入抛出带中文说明的异常）。"""
    rules = dataframe_to_rules(state["rules_df"])
    l_source_type = str(state.get("l_source_type", "preset"))
    wd, we = _typical_pairs_for_state(state, l_source_type)
    ann = tuple(float(x) for x in (state.get("l_annual_load_kw") or ()))
    return SimulationConfig(
        project_name=str(state["project_name"]),
        tariff_source_note=str(state["tariff_source_note"]),
        tariff_is_official=bool(state["tariff_is_official"]),
        tariff_rules=rules,
        battery={
            "nominal_capacity_kwh": float(state["b_cap_kwh"]),
            "power_kw": float(state["b_power_kw"]),
            "round_trip_efficiency": float(state["b_rte_pct"]) / 100.0,
            "min_soc": float(state["b_min_soc_pct"]) / 100.0,
            "max_soc": float(state["b_max_soc_pct"]) / 100.0,
            "initial_soc": float(state["b_initial_soc_pct"]) / 100.0,
            "annual_degradation_rate": float(state["b_annual_deg_pct"]) / 100.0,
            "min_soh": float(state["b_min_soh_pct"]) / 100.0,
            "cycle_life": int(state["b_cycle_life"]),
            "enable_cycle_life_limit": bool(state["b_enable_cycle_life"]),
        },
        financial={
            "unit_cost_yuan_per_wh": float(state["f_unit_cost"]),
            "project_years": int(state["f_project_years"]),
            "additional_capex_yuan": float(state["f_additional_capex_wan"]) * 1e4,
            "annual_om_rate": float(state["f_om_rate_pct"]) / 100.0,
            "om_escalation_rate": float(state["f_om_escalation_pct"]) / 100.0,
            "tariff_escalation_rate": float(state["f_tariff_escalation_pct"]) / 100.0,
            "discount_rate": float(state["f_discount_pct"]) / 100.0,
            "residual_value_rate": float(state["f_residual_pct"]) / 100.0,
            "auxiliary_power_kw": float(state["f_aux_kw"]),
            "revenue_share": float(state["f_revenue_share_pct"]) / 100.0,
            "wear_cost_yuan_per_kwh": float(state["f_wear_cost"]),
            "demand_charge_price_yuan_per_kw_month": float(state.get("f_demand_price", 0.0) or 0.0),
        },
        dispatch={
            "strategy": str(state["d_strategy"]),
            "max_cycles_per_day": float(state["d_max_cycles_day"]),
            "min_spread_threshold": float(state["d_min_threshold"]),
            "charge_labels": _split_labels(state["d_charge_labels_text"]),
            "discharge_labels": _split_labels(state["d_discharge_labels_text"]),
            "lookahead_hours": int(state["d_lookahead_hours"]),
            "interval_minutes": int(state["d_interval_minutes"]),
            "calendar_year": int(state["d_calendar_year"]),
        },
        load={
            "enabled": bool(state.get("l_enabled", False)),
            "source_type": l_source_type,
            "preset_key": str(state.get("l_preset_key", "daytime_factory")),
            "workday_24h_kw": wd,
            "weekend_24h_kw": we,
            "annual_hourly_kw": ann,
            "source_note": str(state.get("l_source_note") or "企业负荷曲线（未注明来源）"),
            "allow_grid_export": bool(state.get("l_allow_export", False)),
            "feed_in_tariff_yuan_per_kwh": float(state.get("l_feed_in_price", 0.0) or 0.0),
            "max_grid_import_kw": float(state.get("l_max_import_kw", 0.0) or 0.0),
        },
    )
