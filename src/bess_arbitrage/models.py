"""核心参数数据模型、单位约定、校验与 JSON 序列化。

单位约定（全项目统一，避免常见换算错误）：
- 电量：kWh；功率：kW；时间步长：分钟。
- 电价：元/kWh；系统单价：元/Wh（1 元/Wh = 1000 元/kWh）。
- 金额内部一律使用“元”（元），仅在界面和报告展示时换算为“万元”。
- 额定容量 nominal_capacity_kwh 指电池额定能量；额定功率 power_kw 指交流侧（并网计量点）功率。
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from ._parse import format_hhmm, parse_days, parse_hhmm, parse_months
from .exceptions import ConfigValidationError, TariffValidationError


def _require_finite(name: str, value: float) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigValidationError(f"{name} 必须是数值，收到：{value!r}") from exc
    if not math.isfinite(v):
        raise ConfigValidationError(f"{name} 必须是有限数值，收到：{value!r}")
    return v


def _check_unknown_keys(data: dict[str, Any], allowed: set[str], section: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigValidationError(f"{section} 包含未识别的字段：{', '.join(unknown)}")


@dataclass(frozen=True)
class TariffRule:
    """一条分时电价规则。

    - ``start`` / ``end``：HH:MM；支持跨午夜（如 23:00–07:00）。开始与结束相同视为非法，
      全天请写 ``00:00``–``24:00``。
    - ``months``：``all`` 或 ``1,2,12`` / ``6-9``。
    - ``days``：``all`` / ``workday`` / ``weekend`` 或 ``1-5``（1=周一，7=周日）。
    """

    period_type: str
    start: str
    end: str
    price: float
    months: str = "all"
    days: str = "all"

    def __post_init__(self) -> None:
        if not isinstance(self.period_type, str) or not self.period_type.strip():
            raise TariffValidationError("时段类型 period_type 不能为空（如 谷 / 平 / 峰 / 尖峰）")
        object.__setattr__(self, "period_type", self.period_type.strip())

        try:
            start_min = parse_hhmm(self.start, is_end=False)
            end_min = parse_hhmm(self.end, is_end=True)
            if start_min == end_min:
                raise ValueError(
                    f"开始与结束时间相同（{self.start}–{self.end}）无法判断含义；"
                    "如需全天请使用 00:00–24:00"
                )
            # 规范化为 HH:MM（保留 24:00）
            s_fmt = format_hhmm(start_min)
            e_fmt = format_hhmm(end_min)
            object.__setattr__(self, "start", s_fmt)
            object.__setattr__(self, "end", e_fmt)
            parse_months(self.months)
            parse_days(self.days)
        except ValueError as exc:
            raise TariffValidationError(f"电价规则 [{self.period_type}]：{exc}") from exc

        price = _require_finite("电价 price", self.price)
        if not (-10.0 <= price <= 50.0):
            raise TariffValidationError(
                f"电价 {price} 超出合理范围 [-10, 50] 元/kWh，请检查单位是否误用了元/MWh"
            )
        object.__setattr__(self, "price", price)
        object.__setattr__(self, "months", str(self.months).strip())
        object.__setattr__(self, "days", str(self.days).strip())

    @property
    def start_minute(self) -> int:
        return parse_hhmm(self.start, is_end=False)

    @property
    def end_minute(self) -> int:
        return parse_hhmm(self.end, is_end=True)


@dataclass(frozen=True)
class BatteryParams:
    """电池与运行边界参数。"""

    nominal_capacity_kwh: float = 1000.0
    power_kw: float = 500.0
    round_trip_efficiency: float = 0.85  # NREL ATB 2025 规划中心基准（显式教学预设保留各自演示值）
    min_soc: float = 0.10
    max_soc: float = 0.90
    initial_soc: float = 0.10
    annual_degradation_rate: float = 0.02  # 演示假设（非有来源年率）；公开锚点见 lfp_anchors.py
    min_soh: float = 0.0
    cycle_life: int = 6000
    enable_cycle_life_limit: bool = False

    def __post_init__(self) -> None:
        fields_to_check = [
            "nominal_capacity_kwh",
            "power_kw",
            "round_trip_efficiency",
            "min_soc",
            "max_soc",
            "initial_soc",
            "annual_degradation_rate",
            "min_soh",
        ]
        for name in fields_to_check:
            object.__setattr__(self, name, _require_finite(name, getattr(self, name)))

        if self.nominal_capacity_kwh <= 0:
            raise ConfigValidationError("额定容量 nominal_capacity_kwh 必须大于 0")
        if self.power_kw <= 0:
            raise ConfigValidationError("额定功率 power_kw 必须大于 0")
        if not (0 < self.round_trip_efficiency <= 1.0):
            raise ConfigValidationError("往返效率 round_trip_efficiency 必须在 (0, 1] 区间内")
        if not (0 <= self.min_soc < self.max_soc <= 1):
            raise ConfigValidationError("SOC 上下限需满足 0 ≤ min_soc < max_soc ≤ 1")
        if not (self.min_soc <= self.initial_soc <= self.max_soc):
            raise ConfigValidationError(
                f"初始 SOC（{self.initial_soc:.2f}）必须位于 [{self.min_soc:.2f}, {self.max_soc:.2f}] 内，"
                "否则无法保证年度首尾 SOC 闭合可行"
            )
        if not (0 <= self.annual_degradation_rate < 0.5):
            raise ConfigValidationError("年衰减率 annual_degradation_rate 须在 [0, 0.5) 之间")
        if not (0 <= self.min_soh < 1):
            raise ConfigValidationError("最低 SOH 退役阈值 min_soh 须在 [0, 1) 之间（0 表示不启用）")
        if isinstance(self.cycle_life, bool) or int(self.cycle_life) != self.cycle_life or self.cycle_life <= 0:
            raise ConfigValidationError("额定循环寿命 cycle_life 必须是正整数")
        object.__setattr__(self, "cycle_life", int(self.cycle_life))
        object.__setattr__(self, "enable_cycle_life_limit", bool(self.enable_cycle_life_limit))

    @property
    def charge_efficiency(self) -> float:
        """充电效率（按往返效率对称开方：η_c = √η_rt）。"""
        return math.sqrt(self.round_trip_efficiency)

    @property
    def discharge_efficiency(self) -> float:
        """放电效率（η_d = √η_rt）。"""
        return math.sqrt(self.round_trip_efficiency)


@dataclass(frozen=True)
class FinancialParams:
    """全投资税前口径的财务参数（内部金额单位：元）。"""

    unit_cost_yuan_per_wh: float = 0.85
    project_years: int = 12
    additional_capex_yuan: float = 0.0
    annual_om_rate: float = 0.015
    om_escalation_rate: float = 0.0
    tariff_escalation_rate: float = 0.0
    discount_rate: float = 0.08
    residual_value_rate: float = 0.05
    auxiliary_power_kw: float = 0.0
    revenue_share: float = 1.0
    wear_cost_yuan_per_kwh: float = 0.0
    demand_charge_price_yuan_per_kw_month: float = 0.0

    def __post_init__(self) -> None:
        for f in (
            "unit_cost_yuan_per_wh",
            "additional_capex_yuan",
            "annual_om_rate",
            "om_escalation_rate",
            "tariff_escalation_rate",
            "discount_rate",
            "residual_value_rate",
            "auxiliary_power_kw",
            "revenue_share",
            "wear_cost_yuan_per_kwh",
            "demand_charge_price_yuan_per_kw_month",
        ):
            object.__setattr__(self, f, _require_finite(f, getattr(self, f)))

        if not (0 <= self.unit_cost_yuan_per_wh <= 20):
            raise ConfigValidationError("系统单价 unit_cost_yuan_per_wh 须在 [0, 20] 元/Wh 之间")
        if (
            isinstance(self.project_years, bool)
            or int(self.project_years) != self.project_years
            or not (1 <= int(self.project_years) <= 50)
        ):
            raise ConfigValidationError("测算年限 project_years 必须是 1–50 之间的整数")
        object.__setattr__(self, "project_years", int(self.project_years))
        if self.additional_capex_yuan < 0:
            raise ConfigValidationError("其他初始投资 additional_capex_yuan 不能为负")
        if not (0 <= self.annual_om_rate < 0.5):
            raise ConfigValidationError("年运维费率 annual_om_rate 须在 [0, 0.5) 之间")
        if not (-0.5 < self.discount_rate <= 1.0):
            raise ConfigValidationError("折现率 discount_rate 须在 (-0.5, 1.0] 之间")
        if not (0 <= self.residual_value_rate <= 1):
            raise ConfigValidationError("期末残值率 residual_value_rate 须在 [0, 1] 之间")
        if self.auxiliary_power_kw < 0:
            raise ConfigValidationError("辅助用电功率 auxiliary_power_kw 不能为负")
        if not (0 < self.revenue_share <= 1):
            raise ConfigValidationError("收益分成比例 revenue_share 须在 (0, 1] 之间")
        if self.wear_cost_yuan_per_kwh < 0:
            raise ConfigValidationError("调度磨损成本 wear_cost_yuan_per_kwh 不能为负")
        if not (0 <= self.demand_charge_price_yuan_per_kw_month <= 200):
            raise ConfigValidationError(
                "按需量计费电价 demand_charge_price_yuan_per_kw_month 须在 [0, 200] 元/(kW·月) 之间（0 表示不计需量电费）"
            )
        for name, val in (("运维费年增长", self.om_escalation_rate), ("电价年增长", self.tariff_escalation_rate)):
            if not (-0.5 <= val <= 0.5):
                raise ConfigValidationError(f"{name}须在 [-0.5, 0.5] 之间，当前为 {val}")

    def capex_total_yuan(self, nominal_capacity_kwh: float) -> float:
        """初始总投资 = 容量(kWh)×1000×单价(元/Wh) + 其他初始投资。"""
        return nominal_capacity_kwh * 1000.0 * self.unit_cost_yuan_per_wh + self.additional_capex_yuan


@dataclass(frozen=True)
class DispatchConfig:
    """充放电调度与时间网格参数。"""

    strategy: str = "lp"
    max_cycles_per_day: float = 2.0
    min_spread_threshold: float = 0.0
    charge_labels: tuple[str, ...] = ("谷",)
    discharge_labels: tuple[str, ...] = ("峰", "尖峰")
    lookahead_hours: int = 12
    interval_minutes: int = 60
    calendar_year: int = 2025

    def __post_init__(self) -> None:
        if self.strategy not in {"lp", "rule"}:
            raise ConfigValidationError(f"调度策略 strategy 仅支持 'lp' 或 'rule'，收到：{self.strategy!r}")

        max_cycles = _require_finite("每日最大等效循环次数", self.max_cycles_per_day)
        if not (0 < max_cycles <= 10):
            raise ConfigValidationError("每日最大等效循环次数须在 (0, 10] 之间")
        threshold = _require_finite("最低净收益门槛", self.min_spread_threshold)
        if threshold < 0:
            raise ConfigValidationError("最低净收益门槛 min_spread_threshold 不能为负")
        object.__setattr__(self, "max_cycles_per_day", max_cycles)
        object.__setattr__(self, "min_spread_threshold", threshold)

        charge_labels = tuple(str(x).strip() for x in self.charge_labels if str(x).strip())
        discharge_labels = tuple(str(x).strip() for x in self.discharge_labels if str(x).strip())
        if not charge_labels or not discharge_labels:
            raise ConfigValidationError("充电时段标签与放电时段标签均不能为空")
        overlap = set(charge_labels) & set(discharge_labels)
        if overlap:
            raise ConfigValidationError(
                f"充电时段标签与放电时段标签存在重叠：{sorted(overlap)}，请分开设置"
            )
        object.__setattr__(self, "charge_labels", charge_labels)
        object.__setattr__(self, "discharge_labels", discharge_labels)

        if self.interval_minutes not in {15, 30, 60}:
            raise ConfigValidationError("时间步长 interval_minutes 目前支持 15、30 或 60 分钟")
        if not (1 <= int(self.lookahead_hours) <= 168):
            raise ConfigValidationError("规则策略前瞻时长 lookahead_hours 须在 1–168 小时之间")
        if not (2000 <= int(self.calendar_year) <= 2100):
            raise ConfigValidationError("仿真日历年 calendar_year 须在 2000–2100 之间")
        object.__setattr__(self, "lookahead_hours", int(self.lookahead_hours))
        object.__setattr__(self, "calendar_year", int(self.calendar_year))


@dataclass(frozen=True)
class LoadConfig:
    """企业原始用电负荷（kW，不含储能充放电）与防逆流/余电上网边界参数。

    口径说明：
    - ``load_kw`` 指不配储能时企业在并网计量点处的原有净用电负荷（不含储能辅助用电）。
      模型中的储能辅助用电（``auxiliary_power_kw``）仍单独按电价计入辅助电费，不参与防逆流抵扣，属保守口径。
    - ``allow_grid_export=False``（默认，严格防逆流）：储能交流侧放电功率不超过企业负荷，即 ``d_t ≤ load_t·Δt``。
    - ``allow_grid_export=True``：放电分为自用（``d_self ≤ load_t·Δt``，按分时电价抵扣电费）与
      余电上网（``d_export``，按 ``feed_in_tariff_yuan_per_kwh`` 结算售电收入）。
      自用优先上网保护：仅当某时段零售购电价不低于上网电价（``price_t ≥ feed_in_price``）时允许余电上网；
      若 ``price_t < feed_in_price``（如人为设置过高上网电价或现货负电价时段），该时段放电以自用消纳为限，
      以避免时段内恒定功率假设下出现“同刻低价买电、高价转售上网”的非物理交易。
    - ``max_grid_import_kw > 0``：变压器/关口购电功率硬约束 ``load_t + P_ch,t − P_dis,t ≤ max_grid_import_kw``。
    - 序列自包含存储在 JSON 配置中（支持 24 点典型日或 8760/8784 点全年逐时曲线），保证导入 JSON 后 100% 复现。
    """

    enabled: bool = False
    source_type: str = "preset"
    preset_key: str = "daytime_factory"
    workday_24h_kw: tuple[float, ...] = ()
    weekend_24h_kw: tuple[float, ...] = ()
    annual_hourly_kw: tuple[float, ...] = ()
    source_note: str = "典型工商业负荷模板（演示数据，非特定企业实测负荷）"
    allow_grid_export: bool = False
    feed_in_tariff_yuan_per_kwh: float = 0.0
    max_grid_import_kw: float = 0.0

    def __post_init__(self) -> None:
        st_type = str(self.source_type).strip()
        if st_type not in {"preset", "typical_24h", "annual_hourly"}:
            raise ConfigValidationError(
                f"负荷来源类型 source_type 仅支持 'preset' / 'typical_24h' / 'annual_hourly'，收到：{st_type!r}"
            )
        object.__setattr__(self, "source_type", st_type)
        object.__setattr__(self, "enabled", bool(self.enabled))
        object.__setattr__(self, "allow_grid_export", bool(self.allow_grid_export))
        object.__setattr__(self, "preset_key", str(self.preset_key).strip())
        object.__setattr__(self, "source_note", str(self.source_note).strip() or "企业负荷曲线（未注明来源）")

        feed_in = _require_finite("余电上网电价", self.feed_in_tariff_yuan_per_kwh)
        if not (0.0 <= feed_in <= 5.0):
            raise ConfigValidationError(f"余电上网电价须在 [0, 5] 元/kWh 之间，收到：{feed_in}")
        object.__setattr__(self, "feed_in_tariff_yuan_per_kwh", feed_in)

        max_imp = _require_finite("最大购电功率上限", self.max_grid_import_kw)
        if max_imp < 0:
            raise ConfigValidationError("最大购电功率上限 max_grid_import_kw 不能为负（0 表示不限制）")
        object.__setattr__(self, "max_grid_import_kw", max_imp)

        def _clean_array(name: str, raw: object) -> tuple[float, ...]:
            if raw is None:
                return ()
            if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
                raise ConfigValidationError(f"{name} 必须是数值列表或元组")
            arr = tuple(_require_finite(name, v) for v in raw)
            if any(v < 0 for v in arr):
                raise ConfigValidationError(
                    f"{name} 包含负值：负荷口径为企业关口用电功率，须 ≥ 0（若含分布式光伏请先折算为关口净负荷）"
                )
            return arr

        wd = _clean_array("workday_24h_kw", self.workday_24h_kw)
        we = _clean_array("weekend_24h_kw", self.weekend_24h_kw)
        ann = _clean_array("annual_hourly_kw", self.annual_hourly_kw)

        # 规范化：仅保留当前来源类型生效的序列，保证 state / JSON 往返完全相等
        if st_type == "typical_24h":
            if len(wd) != 24 or len(we) != 24:
                raise ConfigValidationError(
                    "使用 typical_24h 典型日负荷时，workday_24h_kw 与 weekend_24h_kw 均须恰好包含 24 个小时功率值（kW）"
                )
            ann = ()
        elif st_type == "annual_hourly":
            if len(ann) not in {8760, 8784}:
                raise ConfigValidationError(
                    f"annual_hourly 全年负荷序列长度须为 8760（平年）或 8784（闰年）小时，当前为 {len(ann)}"
                )
            wd = ()
            we = ()
        else:
            wd = ()
            we = ()
            ann = ()
            from .load_profile import LOAD_PRESETS

            if self.preset_key not in LOAD_PRESETS:
                raise ConfigValidationError(
                    f"未知内置负荷模板 {self.preset_key!r}，可选：{list(LOAD_PRESETS.keys())}"
                )

        object.__setattr__(self, "workday_24h_kw", wd)
        object.__setattr__(self, "weekend_24h_kw", we)
        object.__setattr__(self, "annual_hourly_kw", ann)


@dataclass(frozen=True)
class SimulationConfig:
    """一次完整测算的全部输入，可直接序列化为 JSON 进行分享与复现。"""

    battery: BatteryParams = field(default_factory=BatteryParams)
    financial: FinancialParams = field(default_factory=FinancialParams)
    dispatch: DispatchConfig = field(default_factory=DispatchConfig)
    load: LoadConfig = field(default_factory=LoadConfig)
    tariff_rules: tuple[TariffRule, ...] = ()
    project_name: str = "工商业储能峰谷套利测算"
    tariff_source_note: str = "内置教学演示电价，非特定地区官方现行电价"
    tariff_is_official: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.battery, dict):
            object.__setattr__(self, "battery", BatteryParams(**self.battery))
        if isinstance(self.financial, dict):
            object.__setattr__(self, "financial", FinancialParams(**self.financial))
        if isinstance(self.dispatch, dict):
            object.__setattr__(self, "dispatch", DispatchConfig(**self.dispatch))
        if isinstance(self.load, dict):
            object.__setattr__(self, "load", LoadConfig(**self.load))

        rules: list[TariffRule] = []
        for item in self.tariff_rules:
            rules.append(TariffRule(**item) if isinstance(item, dict) else item)
        if not rules:
            raise ConfigValidationError("电价时段规则 tariff_rules 不能为空")
        if not all(isinstance(r, TariffRule) for r in rules):
            raise ConfigValidationError("tariff_rules 中每一项都必须是 TariffRule 或对应字典")
        object.__setattr__(self, "tariff_rules", tuple(rules))

        if not str(self.project_name).strip():
            raise ConfigValidationError("项目名称 project_name 不能为空")
        object.__setattr__(self, "project_name", str(self.project_name).strip())
        object.__setattr__(self, "tariff_source_note", str(self.tariff_source_note))
        object.__setattr__(self, "tariff_is_official", bool(self.tariff_is_official))
        if self.financial.demand_charge_price_yuan_per_kw_month > 0 and not self.load.enabled:
            raise ConfigValidationError(
                "设置需量电价（demand_charge_price_yuan_per_kw_month > 0）时需先开启企业负荷曲线（load.enabled=True），"
                "否则缺少无储能基线最大需量，无法计算需量电费节省"
            )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["tariff_rules"] = [asdict(r) for r in self.tariff_rules]
        data["dispatch"]["charge_labels"] = list(self.dispatch.charge_labels)
        data["dispatch"]["discharge_labels"] = list(self.dispatch.discharge_labels)
        return data

    def fingerprint(self) -> str:
        """返回完整配置的 SHA-256 指纹（64 位十六进制，规范化 JSON 键顺序后计算）。"""
        canonical = json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SimulationConfig:
        if not isinstance(data, dict):
            raise ConfigValidationError("配置 JSON 顶层必须是对象（字典）")
        allowed = {
            "battery",
            "financial",
            "dispatch",
            "load",
            "tariff_rules",
            "project_name",
            "tariff_source_note",
            "tariff_is_official",
        }
        _check_unknown_keys(data, allowed, "配置")
        kwargs: dict[str, Any] = {}
        for section, model in (
            ("battery", BatteryParams),
            ("financial", FinancialParams),
            ("dispatch", DispatchConfig),
            ("load", LoadConfig),
        ):
            if section in data:
                if not isinstance(data[section], dict):
                    raise ConfigValidationError(f"{section} 必须是对象（字典）")
                sub = dict(data[section])
                _check_unknown_keys(sub, set(model.__dataclass_fields__), section)
                kwargs[section] = model(**sub)
        if "tariff_rules" in data:
            rules = data["tariff_rules"]
            if not isinstance(rules, list):
                raise ConfigValidationError("tariff_rules 必须是数组")
            parsed_rules = []
            for i, r in enumerate(rules, start=1):
                if not isinstance(r, dict):
                    raise ConfigValidationError(f"第 {i} 条电价规则必须是对象")
                _check_unknown_keys(r, set(TariffRule.__dataclass_fields__), f"第 {i} 条电价规则")
                try:
                    parsed_rules.append(TariffRule(**r))
                except ConfigValidationError as exc:
                    raise ConfigValidationError(f"第 {i} 条电价规则有误：{exc}") from exc
            kwargs["tariff_rules"] = tuple(parsed_rules)
        for key in ("project_name", "tariff_source_note", "tariff_is_official"):
            if key in data:
                kwargs[key] = data[key]
        return cls(**kwargs)

    @classmethod
    def from_json(cls, text: str) -> SimulationConfig:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigValidationError(f"JSON 格式错误：{exc}") from exc
        return cls.from_dict(data)

    def clone_with(
        self,
        *,
        battery: dict[str, Any] | None = None,
        financial: dict[str, Any] | None = None,
        dispatch: dict[str, Any] | None = None,
        load: dict[str, Any] | None = None,
        tariff_rules: tuple[TariffRule, ...] | list[TariffRule] | None = None,
        project_name: str | None = None,
        tariff_source_note: str | None = None,
        tariff_is_official: bool | None = None,
    ) -> SimulationConfig:
        """返回替换部分参数后的新配置（不修改原对象，并自动触发全部校验）。"""
        return replace(
            self,
            battery=replace(self.battery, **(battery or {})),
            financial=replace(self.financial, **(financial or {})),
            dispatch=replace(self.dispatch, **(dispatch or {})),
            load=replace(self.load, **(load or {})),
            tariff_rules=tuple(tariff_rules) if tariff_rules is not None else self.tariff_rules,
            project_name=self.project_name if project_name is None else project_name,
            tariff_source_note=(
                self.tariff_source_note if tariff_source_note is None else tariff_source_note
            ),
            tariff_is_official=(
                self.tariff_is_official if tariff_is_official is None else tariff_is_official
            ),
        )
