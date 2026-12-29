"""公开储能参数锚点、RTE 敏感性带、三层造价口径与吞吐寿命校核。

口径纪律（与来源清单 ``docs/data_sources.json`` 一一对应）：
1. 默认往返效率中心采用 NREL ATB 2025 公用事业级规划基准 ``0.85``（交流侧 RTE 85%、日历寿命 15 年）；
   ``BatteryParams.round_trip_efficiency`` 数据类默认值已设为 0.85。既有显式教学预设仍保留各自写死的演示参数，
   以免篡改历史对照实验快照。
2. 存量统计效率（89.23% 转换效率、82.21% 电网侧综合效率）为行业转载口径，包含站用电与退役衰减机组，
   仅作敏感性下沿/对照参考（标待核验、``used_in_model=false``），不替代新机规划 RTE 中心；92.5% 为厂商产品白皮书
   特定 4h 最优工况上沿（另注早期版本 89.5% 口径差异），仅作上沿情景。
3. 造价严格分三层：设备/交钥匙层（美元计价）≠ 系统设备中标层 ≠ EPC 全口径中标层；交付范围不同不可混作同一造价。
4. 衰减参数为显式演示参数；禁止以效率衰减率冒充容量衰减率、禁止把厂商零衰减宣传当默认基准。
   年循环次数 × 年限对应累计吞吐量，须与电芯循环寿命 / 质保吞吐包线独立校核（中电联转载 299 次/年仅作锚点示例，待核验）。
"""

from __future__ import annotations

from typing import Any

from .models import BatteryParams
from .policy_tariffs import get_official_policy, policy_to_config
from .simulation import simulate_project
from .tariff import get_preset

# NREL ATB 2025（官方原页已核：https://atb.nrel.gov/electricity/2025/utility-scale_battery_storage）
NREL_ATB_2025_RTE = 0.85
NREL_ATB_2025_LIFE_YEARS = 15.0
NREL_ATB_2025_FOM_PCT = 0.04

# RTE 敏感性带（中心 85%，其余为口径受限参考点，全部不直接改默认基准）
RTE_SENSITIVITY_POINTS = (0.8221, 0.85, 0.8923, 0.925)

# CNESA 2025-10 月度中标均价（2025-11-07 发布，官方原页已核，元/kWh）
CNESA_2025_10_COST_TIERS = {
    "system_device": {
        "layer_note": "储能系统设备中标价（不含全部土建/并网 EPC 工程费用）",
        "2h_mean_cny_per_kwh": 576.7,
        "2h_low_cny_per_kwh": 499.75,
        "2h_high_cny_per_kwh": 710.2,
        "4h_mean_cny_per_kwh": 601.7,
        "4h_low_cny_per_kwh": 411.8,
        "4h_high_cny_per_kwh": 830.0,
        "boundary_note": "2025-10 月度统计；4h 均价含构网型项目溢价；仅作设备系统层参照，不直接替换 EPC 总投资。",
    },
    "epc_turnkey": {
        "layer_note": "储能 EPC 全口径中标价（设计、采购、施工及并网交付）",
        "2h_mean_cny_per_kwh": 1061.9,
        "2h_low_cny_per_kwh": 512.1,
        "2h_high_cny_per_kwh": 1573.7,
        "4h_mean_cny_per_kwh": 791.4,
        "4h_low_cny_per_kwh": 573.9,
        "4h_high_cny_per_kwh": 993.8,
        "boundary_note": "2025-10 月度统计，中国全口径 EPC 主力敏感性区间；与系统设备价之差主要源于交付范围。",
    },
}

BNEF_2026_EQUIPMENT_ANCHORS = {
    "china_turnkey_equipment_usd_per_kwh": 75.0,
    "global_turnkey_usd_per_kwh": 109.0,
    "china_4h_2036_forecast_usd_per_kwh": 48.0,
    "boundary_note": "BNEF 2026-12-09 年度调研：交钥匙属设备/集成层口径（美元/kWh），非完整 EPC；2036 的 48 为远期预测情景，仅作参照。",
}

CEC_REPOST_ANCHORS = {
    "conversion_eff_repost": 0.8923,
    "grid_side_comprehensive_eff_repost": 0.8221,
    "annual_cycles_repost": 299,
    "source_level_note": "中电联统计经中国能源新闻网转载，未核中电联官网原报告；仅作敏感性参考锚点（待核验，不进基准）。",
}

DEFAULT_CNY_PER_USD_ILLUSTRATIVE = 7.10


def nrel_atb_default_battery_params(**overrides: Any) -> BatteryParams:
    """按 NREL ATB 2025 规划中心构建默认电池参数（RTE=0.85；容量/功率等未指定项取数据类默认）。"""
    params = BatteryParams()
    data = {
        "nominal_capacity_kwh": params.nominal_capacity_kwh,
        "power_kw": params.power_kw,
        "round_trip_efficiency": NREL_ATB_2025_RTE,
        "min_soc": params.min_soc,
        "max_soc": params.max_soc,
        "initial_soc": params.initial_soc,
        "annual_degradation_rate": params.annual_degradation_rate,
        "min_soh": params.min_soh,
        "cycle_life": params.cycle_life,
        "enable_cycle_life_limit": params.enable_cycle_life_limit,
    }
    data.update(overrides)
    return BatteryParams(**data)


def evaluate_rte_sensitivity(
    policy_key: str = "js_2025_426",
    *,
    rte_points: tuple[float, ...] = RTE_SENSITIVITY_POINTS,
    floating_base_yuan_per_kwh: float = 0.60,
    fixed_component_yuan_per_kwh: float = 0.10,
) -> list[dict[str, Any]]:
    """在指定政策比例模板下实跑 LP 模型，计算不同往返效率（RTE）锚点的收益与 IRR 敏感性。

    各效率点的物理口径说明随返回值一并给出：82.21% 为电网侧存量综合统计口径参考（待核验转载）、
    85% 为 NREL ATB 2025 规划中心、89.23% 为存量转换效率统计参考（待核验转载）、92.5% 为厂商 4h 产品白皮书上沿。
    """
    base_cfg = get_preset("two_charge_two_discharge").to_config()
    pol = get_official_policy(policy_key)
    notes = {
        0.8221: "电网侧存量综合效率参考（转载待核验，含站用电口径）",
        0.85: "NREL ATB 2025 规划中心（已核官方页，默认基准中心）",
        0.8923: "存量转换效率统计参考（转载待核验，非新机额定 RTE）",
        0.925: "厂商 4h 产品白皮书峰值上沿（最优工况，早期版本曾标其他数值）",
    }
    rows: list[dict[str, Any]] = []
    for rte in rte_points:
        cfg = policy_to_config(
            policy_key,
            base_cfg,
            floating_base_yuan_per_kwh=floating_base_yuan_per_kwh,
            fixed_component_yuan_per_kwh=fixed_component_yuan_per_kwh,
        )
        cfg = cfg.clone_with(battery={"round_trip_efficiency": float(rte)})
        res = simulate_project(cfg, keep_hourly=False)
        m = res.metrics
        y = res.yearly.iloc[0]
        rows.append(
            {
                "policy_key": policy_key,
                "document_number": pol.document_number,
                "rte": float(rte),
                "rte_pct": round(float(rte) * 100.0, 2),
                "scope_note": notes.get(round(float(rte), 4), "自定义效率敏感性点"),
                "npv_yuan": float(m["npv_yuan"]),
                "npv_wan": round(float(m["npv_yuan"]) / 1e4, 4),
                "irr": float(m["irr"]),
                "irr_pct": round(float(m["irr"]) * 100.0, 4),
                "first_year_gross_wan": round(float(m["first_year_total_gross_benefit_yuan"]) / 1e4, 4),
                "avg_charge_price_yuan_per_kwh": round(float(y["avg_charge_price_yuan_per_kwh"]), 4),
                "avg_discharge_price_yuan_per_kwh": round(float(y["avg_discharge_price_yuan_per_kwh"]), 4),
                "first_year_efc": round(float(m["first_year_equivalent_cycles"]), 2),
            }
        )
    return rows


def evaluate_capex_tier_sensitivity(
    policy_key: str = "js_2025_426",
    *,
    tier_values_cny_per_kwh: tuple[tuple[str, float], ...] = (
        ("CNESA 4h 系统下沿（仅设备层，非全口径投资）", 411.8),
        ("CNESA 4h 系统均价（仅设备层参照）", 601.7),
        ("CNESA 4h EPC 均价（全口径参照）", 791.4),
        ("演示基准系统单价锚点（教学预设 1050 元/kWh）", 1050.0),
        ("CNESA 2h EPC 均价（跨时长对照）", 1061.9),
    ),
    floating_base_yuan_per_kwh: float = 0.60,
    fixed_component_yuan_per_kwh: float = 0.10,
    rte: float = NREL_ATB_2025_RTE,
) -> list[dict[str, Any]]:
    """对同一政策与 RTE（默认 NREL 85%）切换系统/全投资单位造价（元/kWh 容量）后的 NPV/IRR 分层敏感性。

    说明：教学预设原默认全投资 CAPEX 按模型实际 capex_total_yuan 折算单价，此处仅替换
    ``capex_system_yuan_per_kwh``（或预设实际造价字段），其他财务参数保持不变；设备层价格直接充当全口径造价
    仅作“口径误用对比演示”，提醒使用者设备价 ≠ EPC 全口径投资。
    """
    from dataclasses import fields

    base_cfg = get_preset("two_charge_two_discharge").to_config()
    # 计算教学预设当前隐含的 kWh 单价（总初始投资 / 标称容量）
    base_capex_total = float(base_cfg.financial.capex_total_yuan(base_cfg.battery.nominal_capacity_kwh))
    base_unit_capex = base_capex_total / base_cfg.battery.nominal_capacity_kwh

    rows: list[dict[str, Any]] = []
    for label, unit_cny_kwh in tier_values_cny_per_kwh:
        # 等比缩放所有与容量/功率挂钩的初始造价参数，保证不同预设结构下造价口径一致可调
        target_total = float(unit_cny_kwh) * float(base_cfg.battery.nominal_capacity_kwh)
        scale = target_total / base_capex_total
        f_data = {}
        for f in fields(type(base_cfg.financial)):
            val = getattr(base_cfg.financial, f.name)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and ("capex" in f.name or "cost" in f.name and "om" not in f.name):
                if val > 0 and ("yuan" in f.name or "capex" in f.name):
                    f_data[f.name] = val * scale
        cfg = policy_to_config(
            policy_key,
            base_cfg,
            floating_base_yuan_per_kwh=floating_base_yuan_per_kwh,
            fixed_component_yuan_per_kwh=fixed_component_yuan_per_kwh,
        )
        cfg = cfg.clone_with(
            battery={"round_trip_efficiency": float(rte)},
            financial=f_data,
        )
        res = simulate_project(cfg, keep_hourly=False)
        m = res.metrics
        rows.append(
            {
                "label": label,
                "unit_capex_cny_per_kwh": float(unit_cny_kwh),
                "preset_baseline_unit_capex_cny_per_kwh": round(base_unit_capex, 2),
                "rte": float(rte),
                "initial_capex_wan": round(float(m["capex_total_yuan"]) / 1e4, 4),
                "npv_wan": round(float(m["npv_yuan"]) / 1e4, 4),
                "irr_pct": round(float(m["irr"]) * 100.0, 4) if m["irr"] is not None else None,
                "static_payback_years": round(float(m["static_payback_years"]), 4) if m["static_payback_years"] is not None else None,
            }
        )
    return rows


def throughput_warranty_check(
    annual_cycles: float = 299.0,
    life_years: float = NREL_ATB_2025_LIFE_YEARS,
    nominal_capacity_kwh: float = 1000.0,
    rated_cycle_life: int = 6000,
    do_d: float = 0.90,
    warrantied_throughput_mwh: float | None = None,
) -> dict[str, Any]:
    """校核“年循环次数 × 使用年限”对应的累计充放电吞吐量是否落在循环寿命/质保包线内。

    - ``annual_cycles``：每年等效满充满放次数（EFC），例如中电联转载存量锚点约 299 次/年（待核验转载，仅作示例输入）；
    - ``rated_cycle_life``：电芯/系统额定循环寿命次数（如模型默认演示 6,000 次，属演示参数标签）；
    - ``warrantied_throughput_mwh``：可选，厂家质保书规定的寿命期累计吞吐上限（MWh，按放电或充放合计须在调用方明确），
      不传时仅以额定循环寿命折算的参考吞吐上限作对比；
    - 本函数只做吞吐包线算术校核，**不把容量衰减率强制设为 0**，也不把效率衰减率当容量衰减率。
    """
    if annual_cycles <= 0 or life_years <= 0 or nominal_capacity_kwh <= 0 or not (0 < do_d <= 1.0):
        raise ValueError("年循环次数、年限、容量与 DoD 必须为正且 DoD 位于 (0,1]")
    total_efc = float(annual_cycles) * float(life_years)
    # 单次 EFC 在指定 DoD 下的内部能量吞吐（MWh）
    total_throughput_mwh = total_efc * (nominal_capacity_kwh * do_d / 1000.0)
    rated_life_throughput_mwh = float(rated_cycle_life) * (nominal_capacity_kwh * do_d / 1000.0)
    max_years_within_rated_cycles = float(rated_cycle_life) / float(annual_cycles)
    warranty_limit_check = None
    if warrantied_throughput_mwh is not None:
        if warrantied_throughput_mwh <= 0:
            raise ValueError("warrantied_throughput_mwh 须为正数")
        warranty_limit_check = {
            "warrantied_throughput_mwh": float(warrantied_throughput_mwh),
            "within_warranty_throughput": bool(total_throughput_mwh <= warrantied_throughput_mwh),
            "headroom_ratio": round(float(warrantied_throughput_mwh) / total_throughput_mwh, 4),
        }
    return {
        "annual_cycles": float(annual_cycles),
        "life_years": float(life_years),
        "total_efc": round(total_efc, 2),
        "nominal_capacity_kwh": float(nominal_capacity_kwh),
        "dod": float(do_d),
        "total_throughput_mwh": round(total_throughput_mwh, 2),
        "rated_cycle_life": int(rated_cycle_life),
        "rated_life_reference_throughput_mwh": round(rated_life_throughput_mwh, 2),
        "within_rated_cycle_life": bool(total_efc <= rated_cycle_life),
        "max_years_within_rated_cycles": round(max_years_within_rated_cycles, 2),
        "warranty_limit_check": warranty_limit_check,
        "note": "纯吞吐算术校核，不含日历衰减拟合；299 次/年为转载待核验锚点，循环寿命 6000 次为模型演示参数。",
    }
