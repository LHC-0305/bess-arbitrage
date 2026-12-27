"""真实公开电价数据适配器与离线快照加载（纯函数、离线可复现、来源可核验）。

本模块严格区分三类数据口径，绝不混淆：
1. **纯真实公开价格**：直接来自公开快照（国网山东 2026 年 3 月官方“明白纸”24 时点
   日前/实时/中长期月均价，或捷克 OTE 日前市场连续 28 天逐小时出清电价）。
2. **真实剖面 + 显式参数化实时扰动（半合成演示序列）**：日前价格与日前预测仍采用
   真实公开价格，仅对实时价格 ``p_rt`` 叠加用户显式给定标准差的随机扰动，并在
   ``source_note`` 与元数据中明确标注 ``is_synthetic_rt=True``。
3. **访客截断数据的完整性保护**：解析第三方网页接口时若检测到 ``truncated=True``
   （例如仅返回前 12 行），默认抛出 ``ValueError`` 拒绝将残缺曲线冒充完整日曲线。
"""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from bess_arbitrage.causal_market import PriceProcessData

REPO_ROOT = Path(__file__).resolve().parents[2]
SD_SNAPSHOT_PATH = REPO_ROOT / "examples" / "data" / "sd_official_profile_202603.json"
OTE_CSV_PATH = REPO_ROOT / "examples" / "data" / "ote_dayahead_hourly_20260601_20260628.csv"
OTE_META_PATH = REPO_ROOT / "examples" / "data" / "ote_dayahead_hourly_20260601_20260628.meta.json"


def sha256_bytes(raw: bytes) -> str:
    """计算字节序列的 SHA-256 十六进制摘要。"""
    return hashlib.sha256(raw).hexdigest()


@dataclass(frozen=True)
class RealPriceSeries:
    """一段带来源与口径元数据的价格序列（内部保留原始单位精度，按需换算）。"""

    name: str
    provider: str
    source_url: str
    native_unit: str
    labels: list[str]
    values_native: list[float]
    is_real_public: bool
    meta: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if len(self.labels) != len(self.values_native):
            raise ValueError("labels 与 values_native 长度不一致")
        arr = np.asarray(self.values_native, dtype=float)
        if arr.size == 0 or not np.all(np.isfinite(arr)):
            raise ValueError("价格序列不能为空且所有元素必须为有限数值")

    def values_yuan_per_kwh(self, fx_cny_per_unit: float = 1.0) -> np.ndarray:
        """换算为“元/kWh”：若原单位是“/MWh”，先乘汇率再除以 1000。

        ``fx_cny_per_unit`` 对人民币原值（CNY/MWh）默认 1.0；对外币（如 EUR/MWh）
        为调用方明确指定的建模换算汇率参数，不代表实时外汇牌价。
        """
        arr = np.asarray(self.values_native, dtype=float)
        return arr * float(fx_cny_per_unit) / 1000.0


def load_sd_official_profile(path: str | Path | None = None) -> dict[str, Any]:
    """离线加载国网山东 2026 年 3 月官方“明白纸”24 时点真实均价剖面。

    返回包含 ``da_mwh``、``rt_mwh``、``lt_mwh``（单位元/MWh 的 numpy 数组）、
    换算后元/kWh 曲线、市场费用标准（元/MWh）与完整来源元数据的字典。
    时段标签严格按原图印刷行序（"1:00".."24:00" 对应下标 0..23），不做人造平移。
    """
    p = Path(path) if path is not None else SD_SNAPSHOT_PATH
    if not p.is_file():
        raise FileNotFoundError(f"未找到山东官方电价离线快照：{p}")
    d = json.loads(p.read_text(encoding="utf-8"))
    da = np.asarray(d["dayahead_yuan_per_mwh"], dtype=float)
    rt = np.asarray(d["realtime_yuan_per_mwh"], dtype=float)
    lt = np.asarray(d["mid_long_term_yuan_per_mwh"], dtype=float)
    for name, arr in (("dayahead", da), ("realtime", rt), ("mid_long_term", lt)):
        if arr.shape != (24,) or not np.all(np.isfinite(arr)):
            raise ValueError(f"{name} 曲线必须为长度 24 的有限数列")
    return {
        "name": d["dataset_name"],
        "provider": d["provider"],
        "source_url": d["repost_url"],
        "native_unit": d["native_unit"],
        "labels": list(d["period_labels"]),
        "da_mwh": da,
        "rt_mwh": rt,
        "lt_mwh": lt,
        "da_yuan_kwh": da / 1000.0,
        "rt_yuan_kwh": rt / 1000.0,
        "lt_yuan_kwh": lt / 1000.0,
        "market_fee_standards_yuan_per_mwh": dict(d["market_fee_standards_yuan_per_mwh"]),
        "other_official_reference_yuan_per_mwh": dict(d["other_official_reference_yuan_per_mwh"]),
        "label_discrepancy_note": d["official_label_discrepancy_note"],
        "price_basis_note": d["price_basis_note"],
        "is_real_public": True,
        "is_daily_series": False,
    }


def parse_ote_hourly_csv(
    csv_text: str,
    expected_start_date: str,
    expected_days: int,
) -> tuple[list[str], np.ndarray]:
    """解析捷克 OTE 小时日前电价 CSV 文本并执行严格完整性与连续性校验。

    要求列包含 ``date,time_from,time_to,price_eur_mwh``；从 ``expected_start_date``
    起恰好 ``expected_days`` 个连续自然日、每日 ``time_from`` 为 00:00..23:00 共 24 行，
    价格允许负值（负电价是现货真实特征）但不得出现非数值或无穷大。
    """
    rows = list(csv.DictReader(csv_text.splitlines()))
    expected_n = int(expected_days) * 24
    if len(rows) != expected_n:
        raise ValueError(f"OTE 行数不符：期望 {expected_n}（{expected_days} 天×24），实际 {len(rows)}")
    d0 = date.fromisoformat(expected_start_date)
    labels: list[str] = []
    vals: list[float] = []
    for day_i in range(int(expected_days)):
        cur = (d0 + timedelta(days=day_i)).isoformat()
        day_rows = rows[day_i * 24 : (day_i + 1) * 24]
        for h, r in enumerate(day_rows):
            if r["date"] != cur:
                raise ValueError(f"第 {day_i} 天日期不连续：期望 {cur}，实际 {r['date']}")
            hh = f"{h:02d}:00"
            if r["time_from"] != hh:
                raise ValueError(f"{cur} 时段缺失或乱序：期望 {hh}，实际 {r['time_from']}")
            try:
                v = float(r["price_eur_mwh"])
            except ValueError as exc:
                raise ValueError(f"非法电价数值：{r['price_eur_mwh']}") from exc
            if not np.isfinite(v):
                raise ValueError(f"非有限电价：{v}")
            labels.append(f"{cur} {hh}")
            vals.append(v)
    arr = np.asarray(vals, dtype=float)
    return labels, arr


def load_ote_hourly_snapshot(
    csv_path: str | Path | None = None,
    meta_path: str | Path | None = None,
    fx_cny_per_eur: float = 7.8,
) -> RealPriceSeries:
    """离线加载捷克 OTE 连续 28 天真实逐小时日前电价（自动校验快照文件 SHA-256）。"""
    cp = Path(csv_path) if csv_path is not None else OTE_CSV_PATH
    mp = Path(meta_path) if meta_path is not None else OTE_META_PATH
    if not cp.is_file() or not mp.is_file():
        raise FileNotFoundError(f"OTE 快照或元数据缺失：{cp} / {mp}")
    meta = json.loads(mp.read_text(encoding="utf-8"))
    digest = sha256_bytes(cp.read_bytes())
    if digest != meta["snapshot_file_sha256"]:
        raise ValueError(f"OTE 快照文件 SHA-256 校验失败：期望 {meta['snapshot_file_sha256']}，实测 {digest}")
    labels, eur_mwh = parse_ote_hourly_csv(cp.read_text(encoding="utf-8"), "2026-06-01", 28)
    series_meta = dict(meta)
    series_meta["fx_cny_per_eur_assumption"] = float(fx_cny_per_eur)
    series_meta["fx_note_cn"] = (
        f"EUR/MWh 折算元/kWh 采用显式固定建模汇率参数 fx={float(fx_cny_per_eur)} 元/EUR（非实时汇率牌价），"
        "仅用于将外币价格量纲映射到人民币储能测算尺度；原始 EUR/MWh 序列保持不变。"
    )
    return RealPriceSeries(
        name=meta["dataset_name"],
        provider=meta["provider"],
        source_url=meta["source_url"],
        native_unit="EUR/MWh",
        labels=labels,
        values_native=[float(v) for v in eur_mwh],
        is_real_public=True,
        meta=series_meta,
    )


def parse_eleciq_spot_payload(payload: dict[str, Any], allow_truncated: bool = False) -> RealPriceSeries:
    """解析 ElecIQ ``/api/energy/spot`` 响应，默认拒绝被权限截断的不完整序列。

    实测访客层 ``meta.access.rowLimit=12`` 仅返回每天 00:15–03:00 共 12 个点，不能冒充
    全天 96 点曲线。若 ``allow_truncated=True``，也会在 ``meta`` 中显式写入截断警告。
    """
    if "data" not in payload or "meta" not in payload:
        raise ValueError("ElecIQ 响应缺少 data 或 meta 顶层键")
    acc = payload["meta"].get("access", {})
    if acc.get("truncated") and not allow_truncated:
        raise ValueError(
            f"ElecIQ 返回被截断（visibleRows={acc.get('visibleRows')}, totalRows={acc.get('totalRows')}），"
            "拒绝用残缺曲线代表完整日；离线回测请改用官方完整快照。"
        )
    pts = payload["data"]["points"]
    labels = [f"{p['tradeDate']} {p['time']}" for p in pts]
    vals = [float(p["dayAhead"]) for p in pts]
    meta = {
        "source": payload["meta"].get("source"),
        "observedAt": payload["meta"].get("observedAt"),
        "verifiedAt": payload["meta"].get("verifiedAt"),
        "truncated": bool(acc.get("truncated", False)),
        "realtime_native_mwh": [float(p["realTime"]) for p in pts],
    }
    return RealPriceSeries(
        name="ElecIQ 现货日前价格（接口片段）",
        provider="ElecIQ（山东日前实时价格）",
        source_url="https://www.eleciq.com/api/energy/spot",
        native_unit="CNY/MWh",
        labels=labels,
        values_native=vals,
        is_real_public=True,
        meta=meta,
    )


def build_sd_profile_price_data(
    profile: dict[str, Any],
    days: int = 28,
    rt_shock_std_yuan_per_kwh: float = 0.0,
    seed: int = 20261228,
) -> tuple[PriceProcessData, dict[str, Any]]:
    """把官方真实月均分时剖面转换为现有因果现货引擎兼容的 ``PriceProcessData``。

    - ``p_da`` 与 ``p_da_hat`` 均取官方真实日前均价曲线（元/kWh）按日重复（日前出清价 D-1 已知）。
    - ``rt_shock_std_yuan_per_kwh=0``（基准档）：``p_rt`` 取官方真实实时均价曲线按日重复，
      **日前、实时、中长期三条价格输入全部为官方真实均价，不含任何随机扰动**。
    - ``rt_shock_std_yuan_per_kwh>0``：在真实实时均价上叠加 AR(1) 零均值高斯扰动（phi=0.6），
      属于明确标注的**半合成实时扰动情景**（``is_synthetic_rt=True``）。
    """
    days_i = int(days)
    spd = 24
    n = days_i * spd
    da1 = np.asarray(profile["da_yuan_kwh"], dtype=float)
    rt1 = np.asarray(profile["rt_yuan_kwh"], dtype=float)
    p_da = np.tile(da1, days_i)
    p_da_hat = p_da.copy()
    rng = np.random.default_rng(int(seed))
    p_rt = np.tile(rt1, days_i).copy()
    std_v = float(rt_shock_std_yuan_per_kwh)
    if std_v > 0.0:
        eps = rng.normal(0.0, std_v, size=n)
        shock = np.zeros(n, dtype=float)
        shock[0] = eps[0]
        for t in range(1, n):
            shock[t] = 0.6 * shock[t - 1] + eps[t]
        p_rt = p_rt + shock
        note = (
            f"半合成演示序列：日前价采用国网山东2026年3月真实月均分时日前均价，"
            f"实时价=官方真实实时月均价+AR(1)零均值扰动(std={std_v}元/kWh, phi=0.6, seed={seed})，非逐日实录。"
        )
    else:
        note = (
            "纯真实官方月均价剖面（零随机扰动）：日前/实时价格分别为国网山东2026年3月官方24时点"
            "月均价曲线按日重复；非逐日连续历史实录。"
        )
    data = PriceProcessData(
        p_da=p_da,
        p_rt=p_rt,
        p_da_hat=p_da_hat,
        seed=int(seed),
        days=days_i,
        source_note=note,
    )
    info = {
        "is_synthetic_rt": bool(std_v > 0.0),
        "rt_shock_std_yuan_per_kwh": std_v,
        "ar1_phi": 0.6 if std_v > 0.0 else None,
        "seed": int(seed),
        "days": days_i,
        "dt_hours": 1.0,
        "source_note": note,
        "source_url": profile["source_url"],
    }
    return data, info


def build_ote_price_data(
    ote: RealPriceSeries,
    fx_cny_per_eur: float = 7.8,
    rt_rel_spread_std: float = 0.0,
    seed: int = 20261229,
) -> tuple[PriceProcessData, dict[str, Any]]:
    """把 OTE 真实连续 28 天逐小时日前价格映射为仿真价格序列。

    - ``p_da`` 与 ``p_da_hat`` 直接使用 OTE 真实逐小时日前价按 ``fx/1000`` 折算为元/kWh，
      672 小时逐时变化、含真实负电价。
    - 当 ``rt_rel_spread_std=0`` 时取 ``p_rt = p_da``（日前价格完全实现的无实时偏差基准情景）。
    - 当 ``rt_rel_spread_std>0`` 时，实时价按 ``p_rt = p_da * (1 + 0.6*AR1 + 噪声)`` 形式构造
      （截断保证乘子非负以避免符号扭曲，或等价叠加尺度噪声），明确标记为**演示实时偏差假设**。
    """
    da_eur = np.asarray(ote.values_native, dtype=float)
    if da_eur.size % 24 != 0:
        raise ValueError("OTE 序列长度必须为 24 的整数倍")
    days_i = da_eur.size // 24
    p_da = da_eur * float(fx_cny_per_eur) / 1000.0
    p_da_hat = p_da.copy()
    std_r = float(rt_rel_spread_std)
    if std_r > 0.0:
        rng = np.random.default_rng(int(seed))
        n = p_da.size
        eps = rng.normal(0.0, std_r, size=n)
        z = np.zeros(n, dtype=float)
        z[0] = eps[0]
        for t in range(1, n):
            z[t] = 0.6 * z[t - 1] + eps[t]
        # 偏差乘子限制在 [0.2, 3.0] 内防止负价差翻转失真，保持日前均价尺度
        mult = np.clip(1.0 + z, 0.2, 3.0)
        p_rt = p_da * mult
        note = (
            f"混合演示序列：日前价格为捷克 OTE 2026-06-01..06-28 真实逐小时日前出清价"
            f"（EUR/MWh×{fx_cny_per_eur}/1000 折算元/kWh，含真实负电价）；实时价格未包含在公开快照中，"
            f"按日前价乘截断AR(1)偏差因子(标准差参数={std_r}, seed={seed})演示生成，非实时市场实录。"
        )
    else:
        p_rt = p_da.copy()
        note = (
            f"纯真实日前电价实现基准（p_rt=p_da）：价格全部来自捷克 OTE 2026-06-01..06-28 真实逐小时日前价，"
            f"按固定建模汇率参数 {fx_cny_per_eur} 元/EUR 折算元/kWh；假设实时偏差为 0 作对照基准。"
        )
    data = PriceProcessData(
        p_da=p_da,
        p_rt=p_rt,
        p_da_hat=p_da_hat,
        seed=int(seed),
        days=days_i,
        source_note=note,
    )
    info = {
        "is_synthetic_rt": bool(std_r > 0.0),
        "rt_rel_spread_std": std_r,
        "fx_cny_per_eur_assumption": float(fx_cny_per_eur),
        "seed": int(seed),
        "days": days_i,
        "dt_hours": 1.0,
        "native_price_mean_eur_mwh": float(np.mean(da_eur)),
        "native_price_min_eur_mwh": float(np.min(da_eur)),
        "native_price_max_eur_mwh": float(np.max(da_eur)),
        "mean_daily_spread_yuan_per_kwh": float(
            np.mean([np.max(p_da[d * 24 : (d + 1) * 24]) - np.min(p_da[d * 24 : (d + 1) * 24]) for d in range(days_i)])
        ),
        "source_note": note,
        "source_url": ote.source_url,
    }
    return data, info


def apply_da_level_shock(
    base: PriceProcessData,
    level_std_yuan_per_kwh: float,
    seed: int,
) -> tuple[PriceProcessData, dict[str, Any]]:
    """叠加日前出清价“日际整体水平偏移”（日前预测价 ``p_da_hat`` 保持不含未来冲击）。

    机制说明：日前申报计划 ``q_da`` 基于事前预测价 ``p_da_hat`` 制定；出清后按实际日前价
    ``p_da`` 结算，因此 ``p_da`` 的日际整体偏移会直接冲击未锁合约的电量收益。
    同一天 24 小时加同一偏移 ``delta_d``，不改变当日日内峰谷形状，便于手算复算::
        delta_d ~ N(0, level_std^2),  p_da[d,h] = base.p_da[d,h] + delta_d[d]
    """
    std_v = float(level_std_yuan_per_kwh)
    if std_v < 0.0:
        raise ValueError("level_std_yuan_per_kwh 不得为负")
    n = base.p_da.size
    days = int(base.days)
    spd = n // days
    rng = np.random.default_rng(int(seed))
    delta_day = rng.normal(0.0, std_v, size=days) if std_v > 0 else np.zeros(days)
    delta_vec = np.repeat(delta_day, spd)
    p_da_new = np.asarray(base.p_da, dtype=float) + delta_vec
    pdata = PriceProcessData(
        p_da=p_da_new,
        p_rt=np.asarray(base.p_rt, dtype=float).copy(),
        p_da_hat=np.asarray(base.p_da_hat, dtype=float).copy(),
        seed=int(seed),
        days=days,
        source_note=(
            f"半合成日前冲击情景：日前预测价保持国网山东真实月均价剖面（事前预测），实际日前结算价叠加"
            f"日际整体水平冲击 N(0, {std_v}^2) 元/kWh（seed={seed}），用于量化日前出清价波动与中长期锁价对冲效果。"
        ),
    )
    return pdata, {
        "level_std_yuan_per_kwh": std_v,
        "seed": int(seed),
        "delta_day_min": float(np.min(delta_day)),
        "delta_day_max": float(np.max(delta_day)),
        "delta_day_std_actual": float(np.std(delta_day, ddof=0)),
        "forecast_p_da_hat_uncontaminated": True,
    }
