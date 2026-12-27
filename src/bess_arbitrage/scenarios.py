"""进阶组合演示场景唯一真源（电价 + 负荷 + 财务参数联动）。

设计目的：
- Streamlit 侧边栏一键组合按钮、`examples/*.json` 示例文件、README 自动表格与测试均从本模块构建配置，
  杜绝界面参数、导出 JSON 与文档结果不一致。
- 所有场景均为演示设定（非特定省份官方电价或特定企业实测负荷），负荷与电价来源说明均显式含“演示数据”。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .load_profile import LOAD_PRESETS
from .models import SimulationConfig
from .tariff import get_preset


def daytime_anti_export_demand_config() -> SimulationConfig:
    """日间单班工厂 + 严格防逆流 + 需量协同组合场景。"""
    preset = LOAD_PRESETS["daytime_factory"]
    return get_preset("two_charge_two_discharge").to_config().clone_with(
        project_name="日间工厂防逆流与需量协同（演示）",
        financial={"demand_charge_price_yuan_per_kw_month": 42.0, "unit_cost_yuan_per_wh": 0.85},
        load={
            "enabled": True,
            "source_type": "preset",
            "preset_key": "daytime_factory",
            "source_note": preset.source_note,
            "allow_grid_export": False,
            "feed_in_tariff_yuan_per_kwh": 0.0,
            "max_grid_import_kw": 950.0,
        },
        dispatch={"max_cycles_per_day": 2.0},
    )


def spot_negative_combo_config() -> SimulationConfig:
    """现货午间负电价深谷充电组合场景（非负荷理想电价口径，另支持叠加负荷测试）。"""
    return (
        get_preset("spot_negative_price")
        .to_config()
        .clone_with(
            project_name="现货午间负电价深谷充电（演示）",
            dispatch={"charge_labels": ("谷", "深谷"), "discharge_labels": ("峰", "尖峰")},
        )
    )


def commercial_export_demand_config() -> SimulationConfig:
    """商业综合体晚高峰自用与余电上网 + 需量协同组合场景。"""
    preset = LOAD_PRESETS["commercial_evening"]
    return get_preset("two_charge_two_discharge").to_config().clone_with(
        project_name="商业综合体自用上网协同（演示）",
        financial={"demand_charge_price_yuan_per_kw_month": 45.0, "unit_cost_yuan_per_wh": 0.85},
        load={
            "enabled": True,
            "source_type": "preset",
            "preset_key": "commercial_evening",
            "source_note": preset.source_note,
            "allow_grid_export": True,
            "feed_in_tariff_yuan_per_kwh": 0.30,
            "max_grid_import_kw": 1150.0,
        },
    )


def surplus_export_demo_config() -> SimulationConfig:
    """日间工厂大容量配比下的非平凡自用/余电上网拆分演示场景。"""
    preset = LOAD_PRESETS["daytime_factory"]
    return get_preset("two_charge_two_discharge").to_config().clone_with(
        project_name="日间工厂大容量余电上网拆分（演示）",
        battery={"nominal_capacity_kwh": 3000.0, "power_kw": 1500.0},
        financial={"demand_charge_price_yuan_per_kw_month": 42.0, "unit_cost_yuan_per_wh": 0.85},
        load={
            "enabled": True,
            "source_type": "preset",
            "preset_key": "daytime_factory",
            "source_note": preset.source_note,
            "allow_grid_export": True,
            "feed_in_tariff_yuan_per_kwh": 0.45,
            "max_grid_import_kw": 1200.0,
        },
        dispatch={"max_cycles_per_day": 2.0},
    )


@dataclass(frozen=True)
class ComboScenarioSpec:
    """组合演示场景元数据与构建函数。"""

    key: str
    label: str
    button_label: str
    description: str
    preset_key: str
    filename: str
    builder: Callable[[], SimulationConfig]


COMBO_SCENARIOS: tuple[ComboScenarioSpec, ...] = (
    ComboScenarioSpec(
        key="daytime_demand",
        label="日间工厂防逆流与需量协同",
        button_label="🏭 日间工厂防逆流与需量协同",
        description=(
            "日间单班工厂（晚尖峰负荷仅 180–210 kW）+ 严格防逆流 + 关口购电上限 950 kW + 需量电价 42 元/(kW·月)、"
            "单价 0.85 元/Wh。展示两充两放午谷充电抬高峰段关口净负荷时，需量节省可能为负的边际权衡。"
        ),
        preset_key="two_charge_two_discharge",
        filename="demo_daytime_anti_export_demand.json",
        builder=daytime_anti_export_demand_config,
    ),
    ComboScenarioSpec(
        key="spot_negative",
        label="现货午间负电价深谷充电",
        button_label="☀️ 现货午间负电价深谷充电",
        description=(
            "09:00–15:00 午间深谷电价 -0.08 元/kWh、18:00–21:00 尖峰 1.32 元/kWh、容量 1000 kWh/500 kW、"
            "单价 1.0 元/Wh。展示 LP 自动在负电价深谷充电、早平段与晚尖峰两次放电的双循环结构。"
        ),
        preset_key="spot_negative_price",
        filename="demo_spot_negative_price.json",
        builder=spot_negative_combo_config,
    ),
    ComboScenarioSpec(
        key="commercial_export",
        label="商业综合体自用与余电上网",
        button_label="🏬 商业综合体自用与余电上网",
        description=(
            "商业综合体晚间负荷高峰（18–21 点 920–960 kW）+ 允许余电上网（0.30 元/kWh，关口上限 1150 kW）+ "
            "需量电价 45 元/(kW·月)、单价 0.85 元/Wh。展示晚峰负荷匹配带来正向需量节省（约 +5.29 万元/年）。"
        ),
        preset_key="two_charge_two_discharge",
        filename="demo_commercial_export_demand.json",
        builder=commercial_export_demand_config,
    ),
    ComboScenarioSpec(
        key="surplus_export",
        label="大容量余电上网拆分",
        button_label="🔌 大容量余电上网拆分演示",
        description=(
            "日间工厂配 3000 kWh/1500 kW 大容量储能，晚峰负荷小消纳不完，允许上网电价 0.45 元/kWh（高于午间谷电往返度电成本），"
            "展示自用率 88.86%、上网电量约 15.72 万 kWh 的非平凡拆分，以及相比严格防逆流的纯增量收益。"
        ),
        preset_key="two_charge_two_discharge",
        filename="demo_daytime_surplus_export.json",
        builder=surplus_export_demo_config,
    ),
)

_COMBO_BY_KEY = {s.key: s for s in COMBO_SCENARIOS}


def get_combo_spec(key: str) -> ComboScenarioSpec:
    """按组合场景键获取元数据。"""
    if key not in _COMBO_BY_KEY:
        raise KeyError(f"未知组合场景键：{key!r}，可选：{sorted(_COMBO_BY_KEY)}")
    return _COMBO_BY_KEY[key]


def build_combo_config(key: str) -> SimulationConfig:
    """构建指定组合场景的完整配置（每次返回全新实例，便于安全修改）。"""
    return get_combo_spec(key).builder()
