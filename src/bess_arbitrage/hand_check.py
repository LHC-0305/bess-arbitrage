"""可独立手算复核的标准算例（模型输出与理论公式交叉验证）。

该算例被测试套件、README、方法论文档以及网页端“手算复核”卡片共同引用，
确保任何地方给出的理论值都来自同一套独立公式而非仿真输出本身。
"""

from __future__ import annotations

from .models import LoadConfig, SimulationConfig, TariffRule


def build_hand_check_config(strategy: str = "lp") -> SimulationConfig:
    """构造精确手算算例。

    物理设计（使最优解唯一且每时段充放电功率受限/价差筛选明确）：
    - 额定容量 100 kWh，交流侧额定功率 30 kW，RTE = 0.81（η_c = η_d = 0.9）。
    - SOC 范围 10%–90%（可用储能区间 10–90 kWh，初始 SOC 10 kWh）。
    - 00:00–01:00 谷电价 0.2 元/kWh（全天唯一低价时段，受 30 kW 功率限制只能充 30 kWh）；
    - 12:00–13:00 峰电价 1.0 元/kWh（全天唯一高价时段）；
    - 其余时段电价 0.9 元/kWh：从 0.9 充电到 1.0 放电，每 kWh 电网充电赚 ``0.81×1.0 − 0.9 = −0.09`` 元，
      因此 LP 绝不会在平段充电；平段放电也不如留到 1.0 峰段划算。
    - 财务参数简化为：总投资 5000 元（其他初始投资给定、单价为 0）、无运维费、无残值、无衰减、
      测算期 1 年、折现率 10%。
    """
    return SimulationConfig(
        battery={
            "nominal_capacity_kwh": 100.0,
            "power_kw": 30.0,
            "round_trip_efficiency": 0.81,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.0,
            "min_soh": 0.0,
            "cycle_life": 6000,
            "enable_cycle_life_limit": False,
        },
        financial={
            "unit_cost_yuan_per_wh": 0.0,
            "project_years": 1,
            "additional_capex_yuan": 5000.0,
            "annual_om_rate": 0.0,
            "om_escalation_rate": 0.0,
            "tariff_escalation_rate": 0.0,
            "discount_rate": 0.10,
            "residual_value_rate": 0.0,
            "auxiliary_power_kw": 0.0,
            "revenue_share": 1.0,
            "wear_cost_yuan_per_kwh": 0.0,
        },
        dispatch={
            "strategy": strategy,
            "max_cycles_per_day": 2.0,
            "min_spread_threshold": 0.0,
            "charge_labels": ("谷",),
            "discharge_labels": ("峰",),
            "lookahead_hours": 12,
            "interval_minutes": 60,
            "calendar_year": 2025,
        },
        tariff_rules=(
            TariffRule("谷", "00:00", "01:00", 0.20),
            TariffRule("平", "01:00", "12:00", 0.90),
            TariffRule("峰", "12:00", "13:00", 1.00),
            TariffRule("平", "13:00", "24:00", 0.90),
        ),
        project_name="手算复核标准算例",
        tariff_source_note="教学构造电价（演示数据，专用于公式独立手算复核）",
        tariff_is_official=False,
    )


def expected_hand_check_values(calendar_year: int = 2025) -> dict[str, float]:
    """纯公式独立计算理论值（不调用任何仿真代码）。"""
    days = 366 if calendar_year % 4 == 0 and (calendar_year % 100 != 0 or calendar_year % 400 == 0) else 365
    eta_c = eta_d = 0.9
    grid_charge_day = 30.0  # 00:00–01:00 功率上限 30 kW × 1 h
    batt_stored_gain_day = grid_charge_day * eta_c  # 27 kWh
    grid_discharge_day = batt_stored_gain_day * eta_d  # 24.3 kWh
    charge_cost_day = grid_charge_day * 0.20  # 6.0 元
    discharge_rev_day = grid_discharge_day * 1.00  # 24.3 元
    gross_day = discharge_rev_day - charge_cost_day  # 18.3 元

    annual_charge_kwh = grid_charge_day * days
    annual_discharge_kwh = grid_discharge_day * days
    annual_charge_cost = charge_cost_day * days
    annual_discharge_rev = discharge_rev_day * days
    annual_gross = gross_day * days  # 6679.5 元/年

    capex = 5000.0
    net_cf_year1 = annual_gross  # 无运维、无残值、分成 100%
    irr = net_cf_year1 / capex - 1.0  # 0.3359
    npv_10 = -capex + net_cf_year1 / 1.1
    payback = capex / net_cf_year1

    return {
        "days": float(days),
        "grid_charge_per_day_kwh": grid_charge_day,
        "batt_stored_gain_per_day_kwh": batt_stored_gain_day,
        "grid_discharge_per_day_kwh": grid_discharge_day,
        "charge_cost_per_day_yuan": charge_cost_day,
        "discharge_revenue_per_day_yuan": discharge_rev_day,
        "gross_per_day_yuan": gross_day,
        "annual_charge_grid_kwh": annual_charge_kwh,
        "annual_discharge_grid_kwh": annual_discharge_kwh,
        "annual_charge_cost_yuan": annual_charge_cost,
        "annual_discharge_revenue_yuan": annual_discharge_rev,
        "annual_gross_yuan": annual_gross,
        "capex_yuan": capex,
        "net_cash_flow_year1_yuan": net_cf_year1,
        "irr": irr,
        "npv_10pct_yuan": npv_10,
        "static_payback_years": payback,
        "soc_after_charge_kwh": 10.0 + batt_stored_gain_day,
        "soc_end_of_year_kwh": 10.0,
    }


def build_load_hand_check_config(load_enabled: bool = True) -> SimulationConfig:
    """构造第二个可精确手算的闭式算例：防逆流对充放电量与收益的影响。

    参数（全部为教学构造的演示数据）：
    - 100 kWh / 50 kW，SOC 范围 10%–90%（初始 10 kWh），RTE = 0.64（η_c = η_d = 0.8）；
    - 电价：00:00–01:00 谷 0.20 元/kWh，01:00–12:00 与 13:00–24:00 平 0.70 元/kWh，12:00–13:00 峰 1.00 元/kWh；
    - 开启 ``load_enabled=True`` 时采用恒定 20 kW 企业负荷并严格防逆流。
    """
    return SimulationConfig(
        battery={
            "nominal_capacity_kwh": 100.0,
            "power_kw": 50.0,
            "round_trip_efficiency": 0.64,
            "min_soc": 0.10,
            "max_soc": 0.90,
            "initial_soc": 0.10,
            "annual_degradation_rate": 0.0,
            "min_soh": 0.0,
            "cycle_life": 6000,
            "enable_cycle_life_limit": False,
        },
        financial={
            "unit_cost_yuan_per_wh": 0.0,
            "additional_capex_yuan": 10000.0,
            "annual_om_rate": 0.0,
            "om_escalation_rate": 0.0,
            "tariff_escalation_rate": 0.0,
            "project_years": 1,
            "discount_rate": 0.10,
            "residual_value_rate": 0.0,
            "auxiliary_power_kw": 0.0,
            "revenue_share": 1.0,
            "wear_cost_yuan_per_kwh": 0.0,
        },
        dispatch={
            "strategy": "lp",
            "max_cycles_per_day": 2.0,
            "min_spread_threshold": 0.0,
            "charge_labels": ("谷",),
            "discharge_labels": ("峰", "平"),
            "lookahead_hours": 12,
            "interval_minutes": 60,
            "calendar_year": 2025,
        },
        load=LoadConfig(
            enabled=load_enabled,
            source_type="typical_24h",
            workday_24h_kw=tuple([20.0] * 24),
            weekend_24h_kw=tuple([20.0] * 24),
            source_note="手算复核构造恒定负荷 20 kW（演示数据）",
            allow_grid_export=False,
        ),
        tariff_rules=(
            TariffRule("谷", "00:00", "01:00", 0.20),
            TariffRule("平", "01:00", "12:00", 0.70),
            TariffRule("峰", "12:00", "13:00", 1.00),
            TariffRule("平", "13:00", "24:00", 0.70),
        ),
        project_name="手算复核标准算例2-防逆流闭式对账（演示数据）",
        tariff_source_note="教学构造电价（演示数据，专用于防逆流公式独立手算复核）",
        tariff_is_official=False,
    )


def expected_load_hand_check_values(calendar_year: int = 2025) -> dict[str, float]:
    """独立公式推导防逆流算例的理论值（不调用任何仿真或 LP 求解代码）。

    推导要点：
    1. 平段电价 0.70 高于峰段保本充电价 1.00 × RTE = 0.64，从平段充电到峰段放电每充 1 kWh 亏
       0.64 − 0.70 = −0.06 元，LP 只在谷段 00:00–01:00 充电。
    2. 谷段充电上限为功率约束 50 kW × 1h = 50 kWh，存入电池 50×0.8 = 40 kWh（SOC 从 10 升至 50 kWh，
       未触及 90 kWh 上限），可放出电网电量 50 × 0.64 = 32 kWh。全天放电消纳空间远大于 32 kWh，且谷电
       保本放电价为 0.20 / 0.64 = 0.3125 元/kWh（低于 1.00 与 0.70），故 LP 把谷电充至功率上限 50 kWh。
    3. 开启防逆流（负荷恒定 20 kW）时，12:00–13:00 峰段最多放 20 kWh（1 小时 × min(50, 20) kW），
       剩余 32 − 20 = 12 kWh 在平段（0.70 元/kWh）放出；年末 SOC 回到 10 kWh，SOC 结算为 0。
    4. 不开负荷约束时，32 kWh 全部可在峰段 12:00–13:00 放出（50 kW 功率上限不限制），日收益为 22.00 元。
    """
    cfg = build_load_hand_check_config(True)
    b, d = cfg.battery, cfg.dispatch
    dt_h = d.interval_minutes / 60.0
    eta_c, eta_d = b.charge_efficiency, b.discharge_efficiency
    s_init = b.initial_soc * b.nominal_capacity_kwh
    e_max = b.max_soc * b.nominal_capacity_kwh
    p_valley, p_flat, p_peak = 0.20, 0.70, 1.00

    c_day = min(b.power_kw * dt_h, (e_max - s_init) / eta_c)
    total_dis_grid = c_day * eta_c * eta_d
    peak_hours_per_day = 1  # 12:00–13:00
    load_kw = 20.0
    peak_cap_grid = min(b.power_kw, load_kw) * dt_h * peak_hours_per_day
    dis_at_peak = min(total_dis_grid, peak_cap_grid)
    dis_at_flat = total_dis_grid - dis_at_peak
    charge_cost_day = c_day * p_valley
    revenue_day = dis_at_peak * p_peak + dis_at_flat * p_flat
    gross_day = revenue_day - charge_cost_day

    un_dis_peak = min(b.power_kw * dt_h, total_dis_grid)
    un_gross_day = un_dis_peak * p_peak - charge_cost_day
    n_days = 366 if (calendar_year % 4 == 0 and (calendar_year % 100 != 0 or calendar_year % 400 == 0)) else 365

    return {
        "grid_charge_per_day_kwh": c_day,
        "grid_discharge_per_day_kwh": total_dis_grid,
        "discharge_at_peak_kwh": dis_at_peak,
        "discharge_at_flat_kwh": dis_at_flat,
        "charge_cost_per_day_yuan": charge_cost_day,
        "discharge_revenue_per_day_yuan": revenue_day,
        "gross_per_day_yuan": gross_day,
        "annual_charge_grid_kwh": c_day * n_days,
        "annual_discharge_grid_kwh": total_dis_grid * n_days,
        "annual_gross_yuan": gross_day * n_days,
        "unconstrained_gross_per_day_yuan": un_gross_day,
        "unconstrained_annual_gross_yuan": un_gross_day * n_days,
        "annual_load_loss_yuan": (un_gross_day - gross_day) * n_days,
        "soc_after_charge_kwh": s_init + c_day * eta_c,
        "soc_end_of_year_kwh": s_init,
    }
