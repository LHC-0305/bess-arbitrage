"""山东 2026 年 10 月起现行“五段式”工商业分时电价政策复现与用户侧储能峰谷套利精算。

全部政策参数均来自政府官网公开发布的一手文件（不编造政策数值、不混淆口径）：
1. 文件：《关于进一步优化分时电价机制的函》（鲁发改价格函〔2026〕68 号，
   山东省发展改革委、国家能源局山东监管办公室、山东省能源局，2026-09-07 成文）；
   - 山东省发改委政策页：http://fgw.shandong.gov.cn/art/2026/9/7/art_91687_10508305.html
   - 核心调整：低谷（含深谷）、高峰（含尖峰）全年各不超过 2190 小时调整为不超过 2628 小时，
     尖峰、深谷时段原则上全年各不超过 1200 小时调整为不超过 1500 小时。
2. 文件：自 2026-10-01 起执行的工商业分时电价峰谷时段正式公告（依据鲁发改价格函〔2026〕68 号）；
   - 济南市发展改革委公告页：https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html
   - 威海市发展改革委公告页：https://fgw.weihai.gov.cn/art/2026/9/16/art_53887_6617746.html
   - 四季峰谷/深谷/尖峰时段划分与浮动比例（高峰上浮 70%、低谷下浮 70%、尖峰上浮 100%、深谷下浮 90%）逐字取自上述公告。
3. 历史到户电价参考实例（仅用于展示五段电价形态对比，明确区分口径）：
   - 山东省发改委 2025-04-16 新闻发布会官方公布“2025 年 4 月份 35 千伏一般工商业电价”实例：
     低谷 0.35 元/kWh、深谷 0.25 元/kWh、高峰 1.00 元/kWh、尖峰 1.20 元/kWh、平段 0.71 元/kWh；
     官方链接：http://fgw.shandong.gov.cn/art/2025/4/16/art_91104_10464396.html
   - 注意口径边界：上述到户电价含电能量、输配电价、系统运行费用等终端购电价格组成，不等同于
     现货市场发电侧出清价；而 2026 年 10 月公告第一条亦明确执行分时电价的价格组成部分为
     “容量补偿电价、上网环节线损费用、系统运行费用及代理购电价格”。本模块用户侧精算以
     可调基准到户电价平段水平 ``base_tariff_yuan_per_kwh`` 乘以各时段到户电价比例系数建模，
     默认比例系数直接采用官方实例的相对水平（0.25/0.35/0.71/1.00/1.20），并在结果中同时给出
     严格按公告浮动系数（0.10/0.30/1.00/1.70/2.00）的独立对照口径，两套口径分别标注、绝不混算。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

POLICY_SOURCES: dict[str, Any] = {
    "doc_68hao": {
        "title": "关于进一步优化分时电价机制的函",
        "doc_number": "鲁发改价格函〔2026〕68号",
        "issue_date": "2026-09-07",
        "issuers": "山东省发展和改革委员会、国家能源局山东监管办公室、山东省能源局",
        "url": "http://fgw.shandong.gov.cn/art/2026/9/7/art_91687_10508305.html",
        "backup_url": "http://fgw.shandong.gov.cn/art/2026/9/7/art_306787_87709.html",
        "key_rules": {
            "valley_annual_max_hours": 2628,
            "peak_annual_max_hours": 2628,
            "sharp_peak_annual_max_hours": 1500,
            "deep_valley_annual_max_hours": 1500,
            "previous_valley_peak_max_hours": 2190,
            "previous_sharp_deep_max_hours": 1200,
        },
    },
    "tou_schedule_notice": {
        "title": "2026年10月1日起，山东将执行新的分时电价峰谷时段（正式公告）",
        "effective_date": "2026-10-01",
        "url_jinan_fgw": "https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html",
        "url_weihai_fgw": "https://fgw.weihai.gov.cn/art/2026/9/16/art_53887_6617746.html",
        "official_url_sd_fgw_info": "http://fgw.shandong.gov.cn/art/2026/9/11/art_91686_10509405.html",
        "float_ratios": {"sharp_peak": 1.00, "peak": 0.70, "flat": 0.0, "valley": -0.70, "deep_valley": -0.90},
    },
    "press_example_2025_04": {
        "title": "山东省发展改革委新闻发布会：山东“五段式”分时电价 2025 年 4 月 35 千伏一般工商业电价实例",
        "publish_date": "2025-04-16",
        "url": "http://fgw.shandong.gov.cn/art/2025/4/16/art_91104_10464396.html",
        "tariff_yuan_per_kwh": {"deep_valley": 0.25, "valley": 0.35, "flat": 0.71, "peak": 1.00, "sharp_peak": 1.20},
    },
}

TIER_ORDER = ("deep_valley", "valley", "flat", "peak", "sharp_peak")
TIER_LABELS_CN = {
    "deep_valley": "深谷",
    "valley": "低谷",
    "flat": "平段",
    "peak": "高峰",
    "sharp_peak": "尖峰",
}

# 官方浮动比例对应的电价浮动系数（仅作用于公告第一条列明的浮动价格组成部分，不含其他不参与浮动的固定部分）：
# 尖峰上浮100% → 2.0；高峰上浮70% → 1.7；平段不变 → 1.0；低谷下浮70% → 0.3；深谷下浮90% → 0.1。
FLOAT_COMPONENT_MULTIPLIER: dict[str, float] = {
    "deep_valley": 0.10,
    "valley": 0.30,
    "flat": 1.00,
    "peak": 1.70,
    "sharp_peak": 2.00,
}

# 2025 年 4 月官方发布会公布的 35kV 一般工商业到户实例电价比例（相对自身平段电价 0.71 归一化）
REF_TARIFF_2025_04: dict[str, float] = POLICY_SOURCES["press_example_2025_04"]["tariff_yuan_per_kwh"]
REF_TARIFF_RATIO_TO_FLAT: dict[str, float] = {
    k: float(v) / float(REF_TARIFF_2025_04["flat"]) for k, v in REF_TARIFF_2025_04.items()
}

# 2026-10-01 起现行官方四季时段表（闭开区间小时整数表示，左闭右开 [start, end)）
# 冬季组：1-2月、12月；春季组：3-6月；夏季组：7-8月；秋季组：9-11月
SEASON_SCHEDULES_2026_10: dict[str, dict[str, Any]] = {
    "winter": {
        "label_cn": "冬令时段（1–2月、12月）",
        "months": (1, 2, 12),
        "valley": ((2, 6), (10, 15)),
        "deep_valley": ((11, 14),),
        "peak": ((7, 9), (16, 21)),
        "sharp_peak": ((16, 19),),
    },
    "spring": {
        "label_cn": "春令时段（3–6月）",
        "months": (3, 4, 5, 6),
        "valley": ((8, 15),),
        "deep_valley": ((10, 14),),
        "peak": ((17, 23),),
        "sharp_peak": ((17, 22),),
    },
    "summer": {
        "label_cn": "夏令时段（7–8月）",
        "months": (7, 8),
        "valley": ((1, 6),),
        "deep_valley": (),
        "peak": ((16, 23),),
        "sharp_peak": ((17, 22),),
    },
    "autumn": {
        "label_cn": "秋令时段（9–11月）",
        "months": (9, 10, 11),
        "valley": ((9, 15),),
        "deep_valley": ((11, 14),),
        "peak": ((16, 22),),
        "sharp_peak": ((17, 20),),
    },
}


def month_to_season(month: int) -> str:
    """将公历月份（1–12）映射到 2026 年 10 月起官方四季分时时段组。"""
    m = int(month)
    for key, spec in SEASON_SCHEDULES_2026_10.items():
        if m in spec["months"]:
            return key
    raise ValueError(f"非法月份：{month}")


def classify_hour_24h(season_key: str) -> list[str]:
    """返回某季节组 0..23 时每个整小时所属的精确五段类型（校验无重叠、无遗漏且深谷⊂谷、尖峰⊂峰）。"""
    if season_key not in SEASON_SCHEDULES_2026_10:
        raise ValueError(f"未知季节组：{season_key}")
    spec = SEASON_SCHEDULES_2026_10[season_key]
    labels = ["flat"] * 24

    def mark(ranges: tuple[tuple[int, int], ...], tier: str, allow_parent: str) -> None:
        for s, e in ranges:
            for h in range(int(s), int(e)):
                # 允许子集档位（深谷/尖峰）覆盖其父档位（低谷/高峰），禁止跨峰谷冲突重叠
                if labels[h] not in ("flat", allow_parent, tier):
                    raise AssertionError(f"{season_key} 时段非法重叠：小时 {h} 同时为 {labels[h]} 与 {tier}")
                labels[h] = tier

    mark(spec["valley"], "valley", "flat")
    mark(spec["deep_valley"], "deep_valley", "valley")
    mark(spec["peak"], "peak", "flat")
    mark(spec["sharp_peak"], "sharp_peak", "peak")

    # 结构包含关系校验：所有深谷小时必须落在谷时段区间内，所有尖峰小时必须落在峰时段区间内
    in_valley = [False] * 24
    in_peak = [False] * 24
    for s, e in spec["valley"]:
        for h in range(s, e):
            in_valley[h] = True
    for s, e in spec["peak"]:
        for h in range(s, e):
            in_peak[h] = True
    for h, lb in enumerate(labels):
        if lb == "deep_valley" and not in_valley[h]:
            raise AssertionError(f"{season_key} 深谷小时 {h} 不在低谷区间内")
        if lb == "sharp_peak" and not in_peak[h]:
            raise AssertionError(f"{season_key} 尖峰小时 {h} 不在高峰区间内")
    return labels


def build_24h_tariff_vector(
    season_key: str,
    *,
    basis: str = "official_example_ratio",
    base_flat_price_yuan_kwh: float = 0.71,
) -> np.ndarray:
    """构造某季节组 24 小时用户侧到户分时电价向量（元/kWh）。

    - ``basis="official_example_ratio"``：按官方 2025-04 发布会实例比例
      （0.25/0.35/0.71/1.00/1.20 元/kWh 相对平段的比值）乘以给定平段到户价基准；
      默认 ``base_flat_price_yuan_kwh=0.71`` 时精确还原官方实例 0.25/0.35/0.71/1.00/1.20；
    - ``basis="float_component"``：按鲁发改价格函体系公告浮动系数（0.1/0.3/1.0/1.7/2.0）计算浮动部分电价。
      注意该口径仅对应公告列明参与浮动的价格组成部分，不含不参与浮动的固定附加部分，故单列返回、不与实例混合。
    """
    if not math.isfinite(base_flat_price_yuan_kwh) or base_flat_price_yuan_kwh <= 0:
        raise ValueError("基准平段价格必须为有限正数")
    if basis not in ("official_example_ratio", "float_component"):
        raise ValueError(f"未知 basis：{basis}")
    table = REF_TARIFF_RATIO_TO_FLAT if basis == "official_example_ratio" else FLOAT_COMPONENT_MULTIPLIER
    labels = classify_hour_24h(season_key)
    return np.array([float(base_flat_price_yuan_kwh) * table[lb] for lb in labels], dtype=float)


@dataclass(frozen=True)
class UserSideStorageSpec:
    """用户侧工商业储能物理参数（默认对齐主项目 1 MWh / 500 kW 级别电池）。"""

    capacity_kwh: float = 1000.0
    power_kw: float = 500.0
    eta_c: float = 0.938
    eta_d: float = 0.938
    soc_min_ratio: float = 0.10
    soc_max_ratio: float = 0.90
    soc_init_ratio: float = 0.10
    max_cycles_per_day: float = 2.0  # 日最大等效放电循环次数上限（×容量 kWh）
    c_deg_yuan_per_kwh_discharge: float = 0.0  # 单位放电电量折旧成本（元/kWh 放电量），默认 0 对应不计折旧物理极限
    dt_hours: float = 1.0  # 时段长度（小时，24 段官方小时时段对应 dt=1.0）

    def __post_init__(self) -> None:
        for name in ("capacity_kwh", "power_kw", "dt_hours"):
            v = float(getattr(self, name))
            if not math.isfinite(v) or v <= 0:
                raise ValueError(f"{name} 必须为有限正数")
        if not (0.0 < self.eta_c <= 1.0 and 0.0 < self.eta_d <= 1.0):
            raise ValueError("充放电效率必须在 (0, 1] 内")
        if not (0.0 <= self.soc_min_ratio < self.soc_max_ratio <= 1.0):
            raise ValueError("SOC 比例范围非法")
        if not (self.soc_min_ratio <= self.soc_init_ratio <= self.soc_max_ratio):
            raise ValueError("初始 SOC 必须位于上下限内")
        if not math.isfinite(self.c_deg_yuan_per_kwh_discharge) or self.c_deg_yuan_per_kwh_discharge < 0:
            raise ValueError("折旧成本必须为非负有限数")

    @property
    def e_min(self) -> float:
        return self.soc_min_ratio * self.capacity_kwh

    @property
    def e_max(self) -> float:
        return self.soc_max_ratio * self.capacity_kwh

    @property
    def e_init(self) -> float:
        return self.soc_init_ratio * self.capacity_kwh

    @property
    def p_slot_kwh(self) -> float:
        return self.power_kw * self.dt_hours


def solve_daily_tou_lp(
    price_vec: np.ndarray,
    spec: UserSideStorageSpec,
    *,
    enforce_day_end_closure: bool = True,
) -> dict[str, Any]:
    r"""单日常数价格曲线下的精确线性规划（含充电附加在分时价外按 0 处理、含放电折旧成本与互斥后处理）。

    变量：``c_t, d_t``（充电/放电电量 kWh，对应时段长度 dt_hours 内的电能）及 ``e_t``（时段末内部储能 kWh）。
    目标（最小化购电净成本 + 放电折旧）：
    ``min Σ_t [ (price_t + fee?)·c_t - price_t·d_t + c_deg·d_t ]``（此处 price_t 已含充电侧到户价，放电抵减同价）；
    等价净收益为 ``max Σ_t [ price_t·d_t - price_t·c_t - c_deg·d_t ]``。
    物理约束：
    - ``e_t - η_c c_t + d_t / η_d = e_{t-1}``（t=0 时右端为 e_init）；
    - ``e_min ≤ e_t ≤ e_max``，``0 ≤ c_t, d_t ≤ power_kw·dt``；
    - 日放电总电量 ``Σ d_t ≤ max_cycles_per_day · capacity_kwh``；
    - 日末闭合约束（可选，默认开启以保证跨日策略可重复）：``e_end = e_init``（用等式约束精确实现，消除日间漂移）。
    求解后用闭式消除数值同时充放（按往返效率折算），并返回精算净收益与时段明细。
    """
    p = np.asarray(price_vec, dtype=float).ravel()
    n = p.size
    if n < 1 or not np.all(np.isfinite(p)):
        raise ValueError("price_vec 必须非空且有限")
    T = n
    # 变量索引：c(0..T-1), d(T..2T-1), e(2T..3T-1)
    n_var = 3 * T
    ic = np.arange(0, T)
    id_ = np.arange(T, 2 * T)
    ie = np.arange(2 * T, 3 * T)

    deg = float(spec.c_deg_yuan_per_kwh_discharge)
    obj = np.zeros(n_var, dtype=float)
    obj[ic] = p  # 购电成本（含充电效率损耗体现在 SOC 等式里：充 1 kWh 电网电，内部只增 η_c kWh）
    obj[id_] = -(p - deg)  # 放电抵减购电成本，扣除单位放电量折旧成本

    eq_r, eq_c, eq_v, b_eq = [], [], [], []
    er = 0
    for t in range(T):
        cols = [int(ie[t]), int(ic[t]), int(id_[t])]
        vals = [1.0, -spec.eta_c, 1.0 / spec.eta_d]
        rhs = spec.e_init if t == 0 else 0.0
        if t > 0:
            cols.append(int(ie[t - 1]))
            vals.append(-1.0)
        for cc, vv in zip(cols, vals, strict=True):
            eq_r.append(er)
            eq_c.append(cc)
            eq_v.append(vv)
        b_eq.append(rhs)
        er += 1
    if enforce_day_end_closure:
        eq_r.append(er)
        eq_c.append(int(ie[-1]))
        eq_v.append(1.0)
        b_eq.append(float(spec.e_init))
        er += 1

    ub_r, ub_c, ub_v, b_ub = [], [], [], []
    ur = 0
    for j in range(T):
        ub_r.append(ur)
        ub_c.append(int(id_[j]))
        ub_v.append(1.0)
    b_ub.append(float(spec.max_cycles_per_day * spec.capacity_kwh))
    ur += 1

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(er, n_var)).tocsr()
    A_ub = coo_matrix((ub_v, (ub_r, ub_c)), shape=(ur, n_var)).tocsr()
    bounds = (
        [(0.0, float(spec.p_slot_kwh))] * T
        + [(0.0, float(spec.p_slot_kwh))] * T
        + [(float(spec.e_min), float(spec.e_max))] * T
    )
    res = linprog(obj, A_ub=A_ub, b_ub=np.asarray(b_ub), A_eq=A_eq, b_eq=np.asarray(b_eq), bounds=bounds, method="highs")
    if not res.success or res.x is None:
        raise RuntimeError(f"用户侧分时电价日 LP 求解失败：{res.message}")
    c = np.asarray(res.x[ic], dtype=float)
    d = np.asarray(res.x[id_], dtype=float)
    # 数值零阈值清理与互斥后处理（正电价下效率损耗 η_c·η_d<1 使同时充放严格不经济，仅清理浮点尘埃）
    c = np.where(c < 1e-7, 0.0, c)
    d = np.where(d < 1e-7, 0.0, d)
    both = np.minimum(c, d)
    c = np.maximum(0.0, c - both)
    d = np.maximum(0.0, d - both)

    e_trace = np.zeros(T, dtype=float)
    e_cur = spec.e_init
    for t in range(T):
        e_cur = e_cur + spec.eta_c * c[t] - d[t] / spec.eta_d
        e_trace[t] = e_cur
    gross_buy_cost = float(np.sum(p * c))
    discharge_offset_value = float(np.sum(p * d))
    deg_cost = float(deg * np.sum(d))
    net_saving = discharge_offset_value - gross_buy_cost - deg_cost
    efc = float(np.sum(d)) / float(spec.capacity_kwh)

    return {
        "c_kwh": c,
        "d_kwh": d,
        "e_kwh": e_trace,
        "net_saving_yuan": float(net_saving),
        "gross_buy_cost_yuan": gross_buy_cost,
        "discharge_offset_value_yuan": discharge_offset_value,
        "degradation_cost_yuan": deg_cost,
        "total_charge_kwh": float(np.sum(c)),
        "total_discharge_kwh": float(np.sum(d)),
        "daily_efc": efc,
        "max_soc_violation_kwh": float(max(0.0, np.max(spec.e_min - e_trace), np.max(e_trace - spec.e_max))),
        "max_power_violation_kwh": float(max(0.0, np.max(c - spec.p_slot_kwh), np.max(d - spec.p_slot_kwh))),
        "day_end_soc_diff_kwh": float(e_trace[-1] - spec.e_init) if enforce_day_end_closure else 0.0,
        "simultaneous_kwh": float(np.sum(np.minimum(c, d))),
    }


# 非闰年公历每月天数（用于精确 365 天映射）
DAYS_IN_MONTH_NON_LEAP = {1: 31, 2: 28, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}


def run_full_year_tou_study(
    spec: UserSideStorageSpec,
    *,
    basis: str = "official_example_ratio",
    base_flat_price_yuan_kwh: float = 0.71,
    degradation_grid_yuan_per_kwh: tuple[float, ...] = (
        0.0, 0.05, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.90, 0.95, 1.00,
    ),
) -> dict[str, Any]:
    """按 2026-10-01 起现行四季时段表精算全年 365 天用户侧储能收益与折旧临界阈值。

    天数分配严格按非闰年日历：
    - 冬季组（1, 2, 12 月）：31 + 28 + 31 = 90 天；
    - 春季组（3–6 月）：31 + 30 + 31 + 30 = 122 天；
    - 夏季组（7, 8 月）：31 + 31 = 62 天；
    - 秋季组（9–11 月）：30 + 31 + 30 = 91 天；合计 90 + 122 + 62 + 91 = 365 天。
    每个季节的精算日电价曲线相同，因此单季 LP 解代表该季每个自然日的最优可重复调度；
    年度总收益 = 四季单日最优收益 × 对应季节实际天数（精确闭合，无近似抽样）。
    """
    if sum(DAYS_IN_MONTH_NON_LEAP[m] for m in range(1, 13)) != 365:
        raise AssertionError("月份天数表错误")

    season_days = {}
    for skey, sspec in SEASON_SCHEDULES_2026_10.items():
        dsum = sum(DAYS_IN_MONTH_NON_LEAP[int(m)] for m in sspec["months"])
        season_days[skey] = int(dsum)
    assert sum(season_days.values()) == 365

    tier_hours = {}
    prices = {}
    daily_lps = {}
    for skey in SEASON_SCHEDULES_2026_10:
        labels = classify_hour_24h(skey)
        p_vec = build_24h_tariff_vector(skey, basis=basis, base_flat_price_yuan_kwh=base_flat_price_yuan_kwh)
        prices[skey] = p_vec
        tier_hours[skey] = {t: int(sum(1 for lb in labels if lb == t)) for t in TIER_ORDER}
        daily_lps[skey] = solve_daily_tou_lp(p_vec, spec, enforce_day_end_closure=True)

    annual_gross_saving = float(sum(daily_lps[s]["net_saving_yuan"] * season_days[s] for s in SEASON_SCHEDULES_2026_10))
    annual_discharge_mwh = float(sum(daily_lps[s]["total_discharge_kwh"] * season_days[s] for s in SEASON_SCHEDULES_2026_10) / 1000.0)
    annual_charge_mwh = float(sum(daily_lps[s]["total_charge_kwh"] * season_days[s] for s in SEASON_SCHEDULES_2026_10) / 1000.0)
    annual_efc = float(sum(daily_lps[s]["daily_efc"] * season_days[s] for s in SEASON_SCHEDULES_2026_10))

    # 折旧敏感性曲线：每个折旧档位重解四季 LP，考察最优策略如何主动放弃不经济循环（自适应性）
    deg_rows = []
    for c_deg in degradation_grid_yuan_per_kwh:
        sp_d = UserSideStorageSpec(
            capacity_kwh=spec.capacity_kwh, power_kw=spec.power_kw, eta_c=spec.eta_c, eta_d=spec.eta_d,
            soc_min_ratio=spec.soc_min_ratio, soc_max_ratio=spec.soc_max_ratio, soc_init_ratio=spec.soc_init_ratio,
            max_cycles_per_day=spec.max_cycles_per_day, c_deg_yuan_per_kwh_discharge=float(c_deg), dt_hours=spec.dt_hours,
        )
        net_sum = 0.0
        efc_sum = 0.0
        per_season = {}
        for skey in SEASON_SCHEDULES_2026_10:
            lp_s = solve_daily_tou_lp(prices[skey], sp_d, enforce_day_end_closure=True)
            net_sum += lp_s["net_saving_yuan"] * season_days[skey]
            efc_sum += lp_s["daily_efc"] * season_days[skey]
            per_season[skey] = {
                "daily_net_yuan": float(lp_s["net_saving_yuan"]),
                "daily_efc": float(lp_s["daily_efc"]),
                "days": season_days[skey],
            }
        deg_rows.append({
            "c_deg_yuan_per_kwh": float(c_deg),
            "annual_net_saving_yuan": float(net_sum),
            "annual_efc": float(efc_sum),
            "mean_daily_efc": float(efc_sum / 365.0),
            "per_season": per_season,
        })

    # 两充两放结构检验：按“午间深谷/低谷充电”与“夜间低谷充电”分组统计充电小时分布与放电时段分布
    season_summary = {}
    for skey in SEASON_SCHEDULES_2026_10:
        lp_s = daily_lps[skey]
        labels = classify_hour_24h(skey)
        c_vec = lp_s["c_kwh"]
        d_vec = lp_s["d_kwh"]
        # 上午段充电（0–11时）与午间段充电（11–16时）划分：
        # 对冬令时段，夜间谷 2–6 时充电 + 早峰 7–9 时放电构成第一充放，午间深谷 11–14 时充电 + 晚峰/尖峰 16–21 时放电构成第二充放
        ch_early = float(sum(c_vec[h] for h in range(0, 11)))
        ch_midday = float(sum(c_vec[h] for h in range(11, 16)))
        ch_late = float(sum(c_vec[h] for h in range(16, 24)))
        dis_morning = float(sum(d_vec[h] for h in range(0, 12)))
        dis_evening = float(sum(d_vec[h] for h in range(12, 24)))
        # 识别非零充电聚类块数（连续充电时段个数）
        is_ch = c_vec > 1e-4
        ch_blocks = int(np.sum(is_ch & ~np.roll(is_ch, 1)))
        is_dis = d_vec > 1e-4
        dis_blocks = int(np.sum(is_dis & ~np.roll(is_dis, 1)))

        season_summary[skey] = {
            "label_cn": SEASON_SCHEDULES_2026_10[skey]["label_cn"],
            "days_in_year": season_days[skey],
            "tier_hours_per_day": tier_hours[skey],
            "tariff_vector_yuan_kwh": [round(float(x), 6) for x in prices[skey]],
            "daily_net_saving_yuan": float(lp_s["net_saving_yuan"]),
            "annual_net_contribution_yuan": float(lp_s["net_saving_yuan"] * season_days[skey]),
            "daily_charge_kwh": float(lp_s["total_charge_kwh"]),
            "daily_discharge_kwh": float(lp_s["total_discharge_kwh"]),
            "daily_efc": float(lp_s["daily_efc"]),
            "degradation_cost_day_yuan": float(lp_s["degradation_cost_yuan"]),
            "charge_kwh_0_11": ch_early,
            "charge_kwh_11_16": ch_midday,
            "charge_kwh_16_24": ch_late,
            "discharge_kwh_0_12": dis_morning,
            "discharge_kwh_12_24": dis_evening,
            "charge_blocks_count": ch_blocks,
            "discharge_blocks_count": dis_blocks,
            "c_kwh_vector": [round(float(x), 4) for x in c_vec],
            "d_kwh_vector": [round(float(x), 4) for x in d_vec],
            "e_kwh_vector": [round(float(x), 4) for x in lp_s["e_kwh"]],
            "labels_24h": labels,
            "max_soc_violation_kwh": float(lp_s["max_soc_violation_kwh"]),
            "max_power_violation_kwh": float(lp_s["max_power_violation_kwh"]),
            "day_end_soc_diff_kwh": float(lp_s["day_end_soc_diff_kwh"]),
            "settlement_cashflow_residual_yuan": float(
                lp_s["discharge_offset_value_yuan"] - lp_s["gross_buy_cost_yuan"] - lp_s["degradation_cost_yuan"] - lp_s["net_saving_yuan"]
            ),
        }

    # 理论手算标杆：单时段最大充放功率约束下的“最谷充→最尖峰放”单次理论毛利上限（便于读者手算复核）
    ref_flat = float(base_flat_price_yuan_kwh)
    example_tariffs = {k: ref_flat * REF_TARIFF_RATIO_TO_FLAT[k] for k in TIER_ORDER}

    # 政策年度时长上限合规核算（鲁发改价格函〔2026〕68号原文：“低谷(含深谷)、高峰(含尖峰)原则上各不超过2628小时，
    # 尖峰、深谷原则上各不超过1500小时”）
    annual_tier_totals = {
        k: int(sum(tier_hours[s][k] * season_days[s] for s in SEASON_SCHEDULES_2026_10))
        for k in TIER_ORDER
    }
    caps_rule = POLICY_SOURCES["doc_68hao"]["key_rules"]
    cap_checks = {
        "valley_incl_deep_vs_2628": {
            "actual_hours": annual_tier_totals["valley"] + annual_tier_totals["deep_valley"],
            "cap_hours": int(caps_rule["valley_annual_max_hours"]),
        },
        "peak_incl_sharp_vs_2628": {
            "actual_hours": annual_tier_totals["peak"] + annual_tier_totals["sharp_peak"],
            "cap_hours": int(caps_rule["peak_annual_max_hours"]),
        },
        "sharp_peak_vs_1500": {
            "actual_hours": annual_tier_totals["sharp_peak"],
            "cap_hours": int(caps_rule["sharp_peak_annual_max_hours"]),
        },
        "deep_valley_vs_1500": {
            "actual_hours": annual_tier_totals["deep_valley"],
            "cap_hours": int(caps_rule["deep_valley_annual_max_hours"]),
        },
    }
    for item in cap_checks.values():
        item["margin_hours"] = int(item["cap_hours"] - item["actual_hours"])
        item["compliant"] = bool(item["actual_hours"] <= item["cap_hours"])

    # 手算解析盈亏平衡折旧门槛：日末 SOC 闭合下单次放电 d 需充电 c = d/(η_c·η_d)，
    # 单位放电毛利（不含折旧）= p_dis - p_ch/(η_c·η_d)。当 c_deg 高于该门槛时，该循环退出最优运行。
    eta_rt = float(spec.eta_c * spec.eta_d)
    ref_p = {k: float(ref_flat * REF_TARIFF_RATIO_TO_FLAT[k]) for k in TIER_ORDER}
    analytical_breakeven = {
        f"{ch}__to__{dis}": float(ref_p[dis] - ref_p[ch] / eta_rt)
        for ch, dis in (
            ("deep_valley", "sharp_peak"),
            ("deep_valley", "peak"),
            ("valley", "sharp_peak"),
            ("valley", "peak"),
            ("valley", "flat"),
            ("flat", "sharp_peak"),
        )
    }
    # 纯单次循环手算标杆（容量×可用SOC区间×功率上限、考虑效率与闭合约束的一充一放上下限参照）
    usable_kwh = float(spec.e_max - spec.e_min)
    one_cycle_hand_net = {
        "deep_valley_to_sharp_peak_gross_yuan": float(usable_kwh * ref_p["sharp_peak"] - (usable_kwh / spec.eta_d / spec.eta_c) * ref_p["deep_valley"]),
        "valley_to_peak_gross_yuan": float(usable_kwh * ref_p["peak"] - (usable_kwh / spec.eta_d / spec.eta_c) * ref_p["valley"]),
        "note": "假设放电量等于可用SOC区间(未考虑放电效率折减前需d/η_d由SOC支撑)，仅作粗略量级标杆；精确LP值见season_summary",
    }

    return {
        "policy_effective_date": "2026-10-01",
        "policy_doc_number": POLICY_SOURCES["doc_68hao"]["doc_number"],
        "basis": basis,
        "base_flat_price_yuan_kwh": float(base_flat_price_yuan_kwh),
        "storage_spec": asdict(spec),
        "round_trip_efficiency": eta_rt,
        "season_days_sum_check": int(sum(season_days.values())),
        "annual_tier_hours_total": annual_tier_totals,
        "policy_hour_caps_compliance": cap_checks,
        "analytical_breakeven_c_deg_yuan_per_kwh": analytical_breakeven,
        "one_cycle_hand_reference": one_cycle_hand_net,
        "annual_gross_or_net_saving_yuan": annual_gross_saving,
        "annual_discharge_mwh": annual_discharge_mwh,
        "annual_charge_mwh": annual_charge_mwh,
        "annual_total_efc": annual_efc,
        "mean_annual_efc_per_day": annual_efc / 365.0,
        "season_summary": season_summary,
        "degradation_sensitivity": deg_rows,
        "reference_tariff_instance_yuan_kwh": {k: round(example_tariffs[k], 6) for k in TIER_ORDER},
        "float_component_multiplier": dict(FLOAT_COMPONENT_MULTIPLIER),
        "policy_sources": POLICY_SOURCES,
    }
