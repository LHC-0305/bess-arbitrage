"""百万级向量化固定轨迹批量压力推演引擎与严格吞吐/精度对账基准（v0.6.0 模块 21）。

定位与口径（重要，务必先读）
--------------------------
1. 本模块实现的是**固定物理充放电轨迹下的 8 因子价格 / 商务 / 财务批量压力推演**：
   先由项目原版 ``run_physical_simulation`` 在基准电价下求得物理运行序列 ``operations``，
   当价格水平、电价年增长率、CAPEX、运维费率、运维年增长率、折现率、期末残值率、收益分成
   8 个因子变化时，物理充放电电量与运行比例 ``operating_fraction`` 保持不变，
   结算金额（充电电费、放电收入、SOC 余电结算、毛套利收益、辅助用电成本）随电价比例严格线性缩放，
   再代入与 ``simulation.evaluate_financials`` 完全一致的现金流与折现公式。
2. 本模块**不声称**模拟“电价改变后 LP 重新优化充放电轨迹”的结果（那是全物理重跑，
   见 ``simulation.simulate_project`` 与 ``copula_risk``）。相比全物理重跑 LP，
   固定轨迹口径剔除了重调度收益适应性，使百万级情景推演在亚秒级完成；两者边界在 README 明确区分。
3. 精确恒等依据（源码逐行核对）：
   - ``dispatch.py`` 中 ``charge_cost = dot(charge, year_prices)``、``aux_cost = sum(aux_kw*dt*year_prices)``，
     ``discharge_revenue`` 与 ``soc_settlement`` 同样按 ``year_prices`` 线性结算；当 ``load.enabled=False``
     时无自用节省/上网电价外生项，5 个货币项均随 ``year_prices`` 整体缩放系数严格同比缩放。
   - 第 ``y`` 运行年相对基准物理仿真电价 ``g_base`` 的总电价乘数为
     ``price_factor_{s,y} = λ_s · ((1 + g_{p,s}) / (1 + g_{p,base}))^(year_y - 1)``。
   - ``capex_mult`` 同时缩放 ``unit_cost_yuan_per_wh`` 与 ``additional_capex_yuan``，等价于总 CAPEX 乘 ``capex_mult``。
4. 数值内核：常规现金流采用凸函数切线性质保证的受保护 Newton 法（Horner 同步求值求导），
   非传统多次变号现金流采用与 ``finance.irr`` 同网格升序扫描 + BLAS 矩阵加速变号定位 + 向量化二分精化；
   对残差仍超容差的极个别样本回退原版 ``finance.irr`` 并如实记录回退数量。
"""

from __future__ import annotations

import copy
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import qmc

from .finance import irr as scalar_irr
from .models import SimulationConfig
from .simulation import (
    PhysicalRun,
    YearOperations,
    evaluate_financials,
    run_physical_simulation,
    run_project_from_physical,
    simulate_project,
)

# 8 个支持批量压力推演的因子键（顺序固定，供相关 Copula / 拉丁超立方共用）
FACTOR_KEYS: tuple[str, ...] = (
    "price_level_mult",
    "capex_mult",
    "annual_om_rate",
    "om_escalation_rate",
    "discount_rate",
    "residual_value_rate",
    "revenue_share",
    "tariff_escalation_rate",
)

FACTOR_LABELS: dict[str, str] = {
    "price_level_mult": "电价水平乘数",
    "capex_mult": "初始投资倍数",
    "annual_om_rate": "年运维费率",
    "om_escalation_rate": "运维费年增长率",
    "discount_rate": "折现率",
    "residual_value_rate": "期末残值率",
    "revenue_share": "业主收益分成比例",
    "tariff_escalation_rate": "电价年增长率",
}

# 因子是否随“收益增大而取值增大”（用于尾部风险方向统一对齐说明）
FACTOR_POSITIVE_FOR_NPV: dict[str, bool] = {
    "price_level_mult": True,
    "capex_mult": False,
    "annual_om_rate": False,
    "om_escalation_rate": False,
    "discount_rate": False,
    "residual_value_rate": True,
    "revenue_share": True,
    "tariff_escalation_rate": True,
}

_SUMMARY_SCALED_PRICE_FIELDS: tuple[str, ...] = (
    "charge_cost_yuan",
    "discharge_revenue_yuan",
    "soc_settlement_yuan",
    "gross_arbitrage_yuan",
    "aux_cost_yuan",
)

RESULT_KEYS: tuple[str, ...] = (
    "capex_total_yuan",
    "npv_yuan",
    "irr",
    "static_payback_years",
    "discounted_payback_years",
    "profitability_index",
    "first_year_total_gross_benefit_yuan",
    "first_year_net_cash_flow_yuan",
    "net_profit_total_yuan",
    "irr_below_hurdle",
)


@dataclass(frozen=True)
class EnsembleFactorBounds:
    """8 因子均匀抽样区间（每因子 ``(下界, 上界)``，允许 ``下界 == 上界`` 表示固定常量）。

    默认值围绕工商业储能常见波动幅度设置（演示情景设定，非统计预测区间）。
    """

    price_level_mult: tuple[float, float] = (0.70, 1.35)
    capex_mult: tuple[float, float] = (0.85, 1.25)
    annual_om_rate: tuple[float, float] = (0.010, 0.028)
    om_escalation_rate: tuple[float, float] = (-0.010, 0.040)
    discount_rate: tuple[float, float] = (0.05, 0.13)
    residual_value_rate: tuple[float, float] = (0.0, 0.12)
    revenue_share: tuple[float, float] = (0.85, 1.00)
    tariff_escalation_rate: tuple[float, float] = (-0.02, 0.04)

    def __post_init__(self) -> None:
        for key in FACTOR_KEYS:
            rng_pair = getattr(self, key)
            if len(rng_pair) != 2:
                raise ValueError(f"因子 {key} 区间须为 (low, high) 二元组")
            lo, hi = float(rng_pair[0]), float(rng_pair[1])
            if not (np.isfinite(lo) and np.isfinite(hi)) or lo > hi:
                raise ValueError(f"因子 {key} 区间非法：{rng_pair}")
        self.validate_values({
            key: np.array([getattr(self, key)[0], getattr(self, key)[1]], dtype=float)
            for key in FACTOR_KEYS
        })

    def pair(self, key: str) -> tuple[float, float]:
        """返回指定因子的 ``(下界, 上界)``。"""
        if key not in FACTOR_KEYS:
            raise KeyError(f"未知因子：{key}")
        lo, hi = getattr(self, key)
        return float(lo), float(hi)

    def as_dict(self) -> dict[str, tuple[float, float]]:
        """以字典形式返回全部 8 个因子的区间。"""
        return {k: self.pair(k) for k in FACTOR_KEYS}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EnsembleFactorBounds:
        """由字典构建区间对象（缺失字段取默认）。"""
        kwargs = {}
        for k in FACTOR_KEYS:
            if k in data and data[k] is not None:
                pair = data[k]
                kwargs[k] = (float(pair[0]), float(pair[1]))
        return cls(**kwargs)

    def validate_values(self, factors: Mapping[str, np.ndarray]) -> None:
        """校验给定因子数组不超出模型财务参数的硬合法域（超出抛 ``ValueError``）。"""
        arrays = {k: np.asarray(v, dtype=float) for k, v in factors.items() if k in FACTOR_KEYS}
        checks = [
            ("price_level_mult", 1e-6, None, True, False),
            ("capex_mult", 1e-6, None, True, False),
            ("annual_om_rate", 0.0, 0.5, True, False),
            ("discount_rate", -0.5, 1.0, False, True),
            ("residual_value_rate", 0.0, 1.0, True, True),
            ("revenue_share", 0.0, 1.0, False, True),
        ]
        for key, lo_lim, hi_lim, lo_inc, hi_inc in checks:
            if key not in arrays:
                continue
            arr = arrays[key]
            if not np.all(np.isfinite(arr)):
                raise ValueError(f"因子 {key} 含 NaN 或无穷值")
            lo_ok = (arr >= lo_lim - 1e-15) if lo_inc else (arr > lo_lim)
            ok = lo_ok if hi_lim is None else (lo_ok & ((arr <= hi_lim) if hi_inc else (arr < hi_lim)))
            if not np.all(ok):
                raise ValueError(f"因子 {key} 超出财务模型硬合法域（示例值 {arr[~ok][0]}）")
        for key in ("om_escalation_rate", "tariff_escalation_rate"):
            if key in arrays:
                arr = arrays[key]
                if not np.all(np.isfinite(arr)) or np.any(arr <= -1.0):
                    raise ValueError(f"因子 {key} 必须有限且大于 -1（保证 1+g > 0）")


@dataclass
class FastEnsembleResult:
    """向量化批量推演结果容器。

    ``columns`` 以 NumPy 一维数组保存全部样本指标（避免百万行 pandas 构造开销与巨大哈希表），
    需要导出时通过 ``to_samples_frame`` 抽取预览样本，通过 ``risk_metrics_frame`` 获取风险汇总。
    """

    n_samples: int
    columns: dict[str, np.ndarray]
    summary: dict[str, Any]
    factor_means: dict[str, float] = field(default_factory=dict)
    brentq_fallback_count: int = 0
    nonconventional_count: int = 0
    elapsed_seconds: float = 0.0
    assumptions: list[str] = field(default_factory=list)
    factor_defaults: dict[str, float] = field(default_factory=dict)

    def to_samples_frame(self, max_rows: int | None = 2000, seed: int = 42) -> pd.DataFrame:
        """将样本结果转为 DataFrame；``max_rows`` 限制时按固定种子均匀随机抽样预览（非全量）。"""
        idx = np.arange(self.n_samples)
        if max_rows is not None and self.n_samples > int(max_rows):
            rng = np.random.default_rng(int(seed))
            idx = np.sort(rng.choice(self.n_samples, size=int(max_rows), replace=False))
        data: dict[str, Any] = {"sample_index": idx.astype(np.int64)}
        for k in RESULT_KEYS:
            data[k] = self.columns[k][idx]
        return pd.DataFrame(data)

    def all_factors_samples_frame(
        self, factors: Mapping[str, Any], max_rows: int = 2000, seed: int = 42
    ) -> pd.DataFrame:
        """返回含 8 因子取值与全部指标的结果表（``max_rows`` 抽样预览，避免超大 CSV）。

        ``factors`` 可只传部分键（未传键按本次推演的 ``factor_defaults`` 补齐），标量自动广播到 ``n_samples``。
        """
        n_exp = int(self.n_samples)
        fallback_defaults = self.factor_defaults or {
            "price_level_mult": 1.0,
            "capex_mult": 1.0,
            "annual_om_rate": 0.02,
            "om_escalation_rate": 0.0,
            "discount_rate": 0.08,
            "residual_value_rate": 0.05,
            "revenue_share": 1.0,
            "tariff_escalation_rate": 0.0,
        }
        fac_std: dict[str, np.ndarray] = {}
        for k in FACTOR_KEYS:
            raw = factors[k] if k in factors else fallback_defaults[k]
            arr = np.asarray(raw, dtype=float).ravel()
            if arr.size == 1 and n_exp != 1:
                arr = np.full(n_exp, float(arr[0]), dtype=float)
            if arr.size != n_exp:
                raise ValueError(f"因子 {k} 长度 {arr.size} 与结果样本量 {n_exp} 不一致")
            fac_std[k] = arr
        base = self.to_samples_frame(max_rows=max_rows, seed=seed)
        idx = base["sample_index"].to_numpy(dtype=np.int64)
        for k in FACTOR_KEYS:
            base[k] = fac_std[k][idx]
        return base[["sample_index", *FACTOR_KEYS, *RESULT_KEYS]]

    def risk_metrics_frame(self) -> pd.DataFrame:
        """风险与分布指标表（中文指标名、数值、说明三列）。"""
        s = self.summary
        rows = [
            ("样本总数 N", self.n_samples, "固定物理轨迹批量推演情景数"),
            ("NPV 均值(元)", s["npv_mean"], "净现值算术平均"),
            ("NPV 标准差(元)", s["npv_std"], "样本标准差 ddof=1"),
            ("NPV 5% 分位数 P5(元)", s["npv_p5"], "第 5 百分位净现值"),
            ("NPV 中位数 P50(元)", s["npv_p50"], "第 50 百分位净现值"),
            ("NPV 95% 分位数 P95(元)", s["npv_p95"], "第 95 百分位净现值"),
            ("CVaR95 尾部平均净现值(元)", s["npv_cvar95_tail_mean"], "最差 ceil(0.05×N) 个样本的 NPV 均值（越大越好）"),
            ("CVaR95 尾部平均损失(元)", s["npv_cvar95_loss_mean"], "最差尾部样本的 -NPV 均值（越小越好，负值表示尾部仍净赚）"),
            ("CVaR 尾部样本数 k", s["cvar_tail_count_k"], "k = ceil(0.05 × N)"),
            ("NPV < 0 概率", s["prob_npv_negative"], "净现值为负的样本比例"),
            ("IRR < 折现率概率", s["prob_irr_below_hurdle"], "IRR 无解计入未达门槛（与 v0.4/v0.5 口径一致）"),
            ("IRR 无解样本数", s["irr_nan_count"], "无实根或非常规求根失败的样本数"),
            ("静态回收期均值(年)", s["static_payback_mean"], "测算期内回收样本的均值"),
            ("测算期内未回收比例(静态)", s["static_payback_unrecovered_ratio"], "静态回收期未在计算期出现的样本比例"),
            ("盈利指数 PI 均值", s["pi_mean"], "PI = (NPV + CAPEX) / CAPEX 的样本均值"),
        ]
        return pd.DataFrame(rows, columns=["指标", "数值", "口径说明"])


def _horner_value_and_dz(C_t: np.ndarray, r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """对整数时点 ``t = 0..K`` 现金流（转置为 ``(K+1, B)`` C 连续数组）用 Horner 同步算 NPV 与 ``dNPV/dr``。

    数学依据：令 ``z = 1/(1+r)``，``P(z) = Σ CF_j z^j``，则 ``NPV(r) = P(z)`` 且
    ``dNPV/dr = dP/dz · dz/dr = -z² · dP/dz``。
    """
    n = C_t.shape[0] - 1
    z = 1.0 / (1.0 + r)
    b = C_t[n].copy()
    a = np.zeros_like(r)
    for k in range(n - 1, -1, -1):
        a *= z
        a += b
        b *= z
        b += C_t[k]
    dnpv_dr = -a * z * z
    return b, dnpv_dr


def _vectorized_newton_irr(C_t: np.ndarray, times: np.ndarray, resid_tol_yuan: float = 1e-4, max_main_iter: int = 4) -> tuple[np.ndarray, np.ndarray]:
    """对常规现金流矩阵（``C_t`` 形状 ``(K+1, B)`` 且每列常规）批量求 IRR。

    收敛保证：对常规现金流，``NPV(r) = Σ CF_j (1+r)^(-t_j)`` 在 ``r > -1`` 上严格递减且严格凸；
    由凸函数切线位于函数图像下方可知 Newton 切线零点恒落在当前点与真根之间（不越过真根）。
    因此采用非严格闭区间 ``lo <= r_new <= hi`` 保护，已收敛样本不会被边界中点踢离真根。
    返回 ``(irr_array, still_unconverged_indices)``。
    """
    K1, B = C_t.shape
    n = K1 - 1
    int_times = bool(np.allclose(times, np.arange(K1, dtype=float), atol=1e-10, rtol=0.0))

    if int_times:
        def eval_val(r_vec: np.ndarray) -> np.ndarray:
            z = 1.0 / (1.0 + r_vec)
            acc = C_t[n].copy()
            for k in range(n - 1, -1, -1):
                acc *= z
                acc += C_t[k]
            return acc
    else:
        def eval_val(r_vec: np.ndarray) -> np.ndarray:
            df = np.power(1.0 + r_vec[:, None], -times[None, :])
            return np.einsum("ij,ij->i", np.ascontiguousarray(C_t.T), df)

    f0 = C_t.sum(axis=0)
    f05 = eval_val(np.full(B, 0.5))
    denom = f05 - f0
    r_sec = np.where(np.abs(denom) > 1e-30, -0.5 * f0 / denom, 0.05)
    r_sec = np.clip(r_sec, -0.8, 3.0)

    lo = np.maximum(r_sec - 0.45, -0.9)
    hi = r_sec + 0.45
    f_lo = eval_val(lo)
    for _ in range(24):
        need = f_lo <= 0.0
        if not np.any(need):
            break
        lo = np.where(need, 0.5 * (1.0 + lo) - 1.0, lo)
        f_lo = eval_val(lo)
    f_hi = eval_val(hi)
    for _ in range(24):
        need = f_hi > 0.0
        if not np.any(need):
            break
        hi = np.where(need, 2.0 * (1.0 + hi) - 1.0, hi)
        f_hi = eval_val(hi)

    r = np.clip(r_sec, lo, hi).copy()
    cand = np.empty_like(r)
    for _ in range(max_main_iter):
        if int_times:
            f, df = _horner_value_and_dz(C_t, r)
        else:
            dfac = np.power(1.0 + r[:, None], -times[None, :])
            cm = np.ascontiguousarray(C_t.T)
            f = np.einsum("ij,ij->i", cm, dfac)
            df = -np.einsum("ij,ij->i", cm * times[None, :], dfac) / (1.0 + r)
        pos = f > 0.0
        lo = np.where(pos, r, lo)
        hi = np.where(pos, hi, r)
        np.divide(f, df, out=cand)
        np.subtract(r, cand, out=cand)  # cand = r - f/df
        ok = (cand >= lo) & (cand <= hi) & np.isfinite(cand)
        cand_new = np.where(ok, cand, 0.5 * (lo + hi))
        r, cand = cand_new, r  # 双缓冲成对交换：两块数组各自独立持有内存，互不别名

    # 向量子集压缩精修：只对未达残差容差的少量样本继续做 Newton，避免触发大量标量 brentq 回退
    f_cur = eval_val(r)
    active = np.flatnonzero(np.abs(f_cur) > resid_tol_yuan)
    for _outer in range(4):
        if active.size == 0:
            break
        sub_t = np.ascontiguousarray(C_t[:, active])
        ra = r[active].copy()
        la = lo[active].copy()
        ha = hi[active].copy()
        for _inner in range(8):
            fa = eval_val_sub(sub_t, times, ra, int_times)
            posa = fa > 0.0
            la = np.where(posa, ra, la)
            ha = np.where(posa, ha, ra)
            if int_times:
                _, dfa = _horner_value_and_dz(sub_t, ra)
            else:
                dfac_a = np.power(1.0 + ra[:, None], -times[None, :])
                dfa = -np.einsum("ij,ij->i", np.ascontiguousarray(sub_t.T) * times[None, :], dfac_a) / (1.0 + ra)
            rna = ra - fa / np.where(np.abs(dfa) > 1e-30, dfa, -1.0)
            bada = (rna < la) | (rna > ha) | ~np.isfinite(rna)
            ra = np.where(bada, 0.5 * (la + ha), rna)
        r[active] = ra
        active = active[np.abs(eval_val_sub(sub_t, times, ra, int_times)) > resid_tol_yuan]

    still_bad = np.flatnonzero(np.abs(eval_val(r)) > resid_tol_yuan)
    return r, still_bad


def eval_val_sub(C_sub_t: np.ndarray, times: np.ndarray, r_vec: np.ndarray, int_times: bool) -> np.ndarray:
    """子集现金流的精确 NPV 求值（``C_sub_t`` 形状 ``(K+1, m)``）。"""
    if int_times:
        z = 1.0 / (1.0 + r_vec)
        acc = C_sub_t[-1].copy()
        for k in range(C_sub_t.shape[0] - 2, -1, -1):
            acc *= z
            acc += C_sub_t[k]
        return acc
    df = np.power(1.0 + r_vec[:, None], -times[None, :])
    return np.einsum("ij,ij->i", np.ascontiguousarray(C_sub_t.T), df)


class FastEnsembleEngine:
    """固定物理轨迹 8 因子向量化批量推演引擎。

    Parameters
    ----------
    config:
        基准测算配置。当前仅支持 ``config.load.enabled == False``。
    physical:
        可选的预计算 ``PhysicalRun``；缺省时内部调用 ``run_physical_simulation``（LP 基准策略）。
    chunk_size:
        单块向量化处理的最大情景数（默认 50,000，兼顾 L3 缓存驻留与峰值内存）。
    """

    def __init__(
        self,
        config: SimulationConfig,
        physical: PhysicalRun | None = None,
        *,
        chunk_size: int = 50_000,
    ) -> None:
        if config.load.enabled:
            raise ValueError("固定轨迹向量化批量引擎当前仅支持 load.enabled=False（纯上网/峰谷套利结算口径）")
        if int(chunk_size) <= 0:
            raise ValueError("chunk_size 必须为正整数")
        self.config = config
        self.physical = physical if physical is not None else run_physical_simulation(config, keep_hourly=False, max_workers=2)
        ops = self.physical.operations
        if len(ops) < 1:
            raise ValueError("physical.operations 为空，无法构建批量推演引擎")
        self.operations: list[YearOperations] = ops
        self.k_years: int = len(ops)
        self.chunk_size: int = int(chunk_size)
        self.times: np.ndarray = np.array(
            [0.0] + [(float(op.year) - 1.0) + float(op.operating_fraction) for op in ops],
            dtype=float,
        )
        self.frac: np.ndarray = np.array([float(op.operating_fraction) for op in ops], dtype=float)
        self.op_year_minus_1: np.ndarray = np.array([float(op.year) - 1.0 for op in ops], dtype=float)
        self.seq_years: bool = bool(np.array_equal(self.op_year_minus_1, np.arange(self.k_years, dtype=float)))
        self.gross_full: np.ndarray = np.array([float(op.summary["gross_arbitrage_yuan"]) for op in ops], dtype=float)
        self.aux_full: np.ndarray = np.array([float(op.summary["aux_cost_yuan"]) for op in ops], dtype=float)
        self.base_capex: float = float(config.financial.capex_total_yuan(config.battery.nominal_capacity_kwh))
        self.base_unit_cost: float = float(config.financial.unit_cost_yuan_per_wh)
        self.base_additional_capex: float = float(config.financial.additional_capex_yuan)
        self.base_price_g: float = float(config.financial.tariff_escalation_rate)
        self.int_times: bool = bool(np.allclose(self.times, np.arange(self.k_years + 1, dtype=float), atol=1e-10, rtol=0.0))
        self.dt_times: np.ndarray = np.diff(self.times)
        self.t_prev: np.ndarray = self.times[:-1]

        # 与 finance.irr 非传统分支完全一致的升序扫描网格与折现矩阵（预计算一次，BLAS dgemm 复用）
        grid = np.unique(
            np.concatenate(
                [
                    np.linspace(-0.9999, -0.001, 120),
                    np.linspace(0.0, 1.0, 120),
                    np.geomspace(1.01, 1e4, 100),
                ]
            )
        ).astype(float)
        self.irr_grid: np.ndarray = grid
        self.irr_grid_dfac: np.ndarray = np.power(1.0 + grid[:, None], -self.times[None, :])

    def default_neutral_factors(self) -> dict[str, float]:
        """返回 8 个因子的基准中性值（电价/投资乘数为 1.0，其余取基准配置的财务参数值）。"""
        f = self.config.financial
        return {
            "price_level_mult": 1.0,
            "capex_mult": 1.0,
            "annual_om_rate": float(f.annual_om_rate),
            "om_escalation_rate": float(f.om_escalation_rate),
            "discount_rate": float(f.discount_rate),
            "residual_value_rate": float(f.residual_value_rate),
            "revenue_share": float(f.revenue_share),
            "tariff_escalation_rate": float(f.tariff_escalation_rate),
        }

    def validate_factors(self, factors: Mapping[str, Any]) -> dict[str, np.ndarray]:
        """将因子字典标准化为等长一维数组字典并校验合法域。

        - 支持只传入部分因子键（未传入键自动取 ``default_neutral_factors()`` 的中性基准值）；
        - 显式传入 ``None`` 或空数组、或数组长度互相不一致时抛 ``ValueError``；
        - 标量自动广播到数组长度；全标量时返回长度为 1 的单情景数组。
        """
        defaults = self.default_neutral_factors()
        n: int | None = None
        out: dict[str, np.ndarray] = {}
        for k in FACTOR_KEYS:
            if k not in factors:
                arr = np.asarray([defaults[k]], dtype=float)
            else:
                if factors[k] is None:
                    raise ValueError(f"因子 {k}（{FACTOR_LABELS[k]}）不能为 None（如需基准中性值请省略该键）")
                arr = np.asarray(factors[k], dtype=float).ravel()
            if arr.size == 0:
                raise ValueError(f"因子 {k} 数组长度不能为 0")
            if arr.size > 1:
                if n is None:
                    n = int(arr.size)
                elif int(arr.size) != n:
                    raise ValueError(f"因子 {k} 长度 {arr.size} 与其他因子长度 {n} 不一致")
            out[k] = arr
        if n is None:
            n = 1
        for k in FACTOR_KEYS:
            if out[k].size == 1 and n > 1:
                out[k] = np.full(n, float(out[k][0]), dtype=float)
            elif out[k].size != n:
                raise ValueError(f"因子 {k} 广播后长度仍不一致")
        EnsembleFactorBounds().validate_values(out)
        return out

    def sample_uniform_factors(
        self,
        n_samples: int,
        *,
        seed: int = 42,
        bounds: EnsembleFactorBounds | None = None,
        method: str = "lhs",
    ) -> dict[str, np.ndarray]:
        """按 8 个因子的区间边界生成拉丁超立方（``method='lhs'``，默认）或独立均匀随机（``'iid'``）样本。"""
        if int(n_samples) <= 0:
            raise ValueError("n_samples 必须为正整数")
        n = int(n_samples)
        b = bounds or EnsembleFactorBounds()
        if method == "lhs":
            sampler = qmc.LatinHypercube(d=len(FACTOR_KEYS), seed=int(seed))
            u = sampler.random(n)
        elif method == "iid":
            rng = np.random.default_rng(int(seed))
            u = rng.random((n, len(FACTOR_KEYS)))
        else:
            raise ValueError("method 须为 'lhs' 或 'iid'")
        out: dict[str, np.ndarray] = {}
        for j, k in enumerate(FACTOR_KEYS):
            lo, hi = b.pair(k)
            out[k] = lo + (hi - lo) * u[:, j]
        self.validate_factors(out)
        return out

    def evaluate_factors(
        self,
        factors: Mapping[str, Any],
        *,
        chunk_size: int | None = None,
        compute_irr: bool = True,
    ) -> FastEnsembleResult:
        """批量计算全部情景的财务与风险指标（固定物理轨迹口径）。

        Parameters
        ----------
        factors:
            8 因子字典（可只传部分因子键，其余自动取中性基准值），值为标量或等长数组（标量自动广播到数组长度）。
        chunk_size:
            覆盖默认分块大小。
        compute_irr:
            是否计算 IRR（为 False 时 IRR 列填 NaN，仅用于不需要 IRR 的快速批量分布预演，主结果与基准测试始终为 True）。

        Returns
        -------
        FastEnsembleResult
            含全量 ``columns`` 数组、风险 ``summary`` 与回退计数统计。
        """
        fac = self.validate_factors(factors)
        n_total = int(fac[FACTOR_KEYS[0]].size)
        cs = int(chunk_size) if chunk_size is not None else self.chunk_size
        if cs <= 0:
            raise ValueError("chunk_size 必须为正整数")

        out_cols: dict[str, np.ndarray] = {k: np.empty(n_total, dtype=float) for k in RESULT_KEYS}
        total_fallback = 0
        total_nonconv = 0
        t_start = time.perf_counter()

        for start in range(0, n_total, cs):
            end = min(start + cs, n_total)
            sub = {k: fac[k][start:end] for k in FACTOR_KEYS}
            block_res, n_fb, n_nc = self._evaluate_block(sub, compute_irr=compute_irr)
            for k in RESULT_KEYS:
                out_cols[k][start:end] = block_res[k]
            total_fallback += n_fb
            total_nonconv += n_nc

        elapsed = time.perf_counter() - t_start
        summary = self._summarize(out_cols, n_total)
        assumptions = [
            "演示情景压力推演（非统计预测）：固定基准物理充放电轨迹与运行比例不变，仅价格与商务/财务参数批量扰动。",
            "仅支持 load.enabled=False 口径；充电电费、放电收入、SOC 结算、辅助电费随电价因子严格线性缩放。",
            "IRR 无解样本记为 NaN，在“IRR < 折现率概率”中计入未达门槛（与项目既有风险模块口径一致）。",
            "不重新优化 LP 充放电策略；若需价格变化后重调度，请使用全物理 simulate_project 或 v0.5 Copula 模块。",
        ]
        return FastEnsembleResult(
            n_samples=n_total,
            columns=out_cols,
            summary=summary,
            factor_means={k: float(np.mean(fac[k])) for k in FACTOR_KEYS},
            brentq_fallback_count=total_fallback,
            nonconventional_count=total_nonconv,
            elapsed_seconds=float(elapsed),
            assumptions=assumptions,
            factor_defaults=self.default_neutral_factors(),
        )

    def _evaluate_block(
        self,
        fac: Mapping[str, np.ndarray],
        *,
        compute_irr: bool = True,
    ) -> tuple[dict[str, np.ndarray], int, int]:
        """对单个分块（全部数组等长）计算 10 个输出指标列。"""
        B = int(fac["price_level_mult"].size)
        K = self.k_years
        CF_t = np.empty((K + 1, B), dtype=np.float64)
        capex = self.base_capex * fac["capex_mult"]
        CF_t[0] = -capex

        lam = fac["price_level_mult"]
        rel_g = (1.0 + fac["tariff_escalation_rate"]) / (1.0 + self.base_price_g)
        om_g = 1.0 + fac["om_escalation_rate"]
        om_base_vec = capex * fac["annual_om_rate"]
        rev_sh = fac["revenue_share"]
        res_rate = fac["residual_value_rate"]

        # 几何递推预生成电价相对因子与运维基数矩阵（避免逐列调用慢速超越函数 np.power）
        pr_mat = np.empty((K, B), dtype=np.float64)
        om_mat = np.empty((K, B), dtype=np.float64)
        if self.seq_years:
            for j in range(K):
                if self.op_year_minus_1[j] == 0.0:
                    np.copyto(pr_mat[j], lam)
                    np.copyto(om_mat[j], om_base_vec)
                else:
                    np.multiply(pr_mat[j - 1], rel_g, out=pr_mat[j])
                    np.multiply(om_mat[j - 1], om_g, out=om_mat[j])
        else:
            # 年份标签非连续时的防御路径：精确幂次保证 (1+g)^(op.year-1) 与原版一致
            n_exp = self.op_year_minus_1[:, None]
            pr_mat[:] = np.power(rel_g[None, :], n_exp) * lam[None, :]
            om_mat[:] = np.power(om_g[None, :], n_exp) * om_base_vec[None, :]

        y1_gross_arr = np.empty(B, dtype=np.float64)
        aux_scaled = np.empty(B, dtype=np.float64)
        for j in range(K):
            # 严格对齐 evaluate_financials L228–234 运算顺序（load.enabled=False 时 demand_savings=0）：
            #   gross_j = (gross_full_j * pr_j) * frac_j；owner_arbitrage = gross_j * rev_sh
            #   aux_j = (aux_full_j * pr_j) * frac_j；om_j = om_base_j * frac_j
            #   net_cf = owner_arbitrage - aux_j - om_j
            # 【关键】毛收益与辅助电费必须乘运行年占比 frac_j（整年 frac=1 时不可见，部分运行年漏乘会严重错配）
            np.multiply(self.gross_full[j], pr_mat[j], out=CF_t[j + 1])
            np.multiply(CF_t[j + 1], self.frac[j], out=CF_t[j + 1])
            if j == 0:
                # 首年总毛收益口径与 evaluate_financials 一致：total_gross = gross（不乘 revenue_share）
                np.copyto(y1_gross_arr, CF_t[j + 1])
            np.multiply(CF_t[j + 1], rev_sh, out=CF_t[j + 1])
            np.multiply(self.aux_full[j], pr_mat[j], out=aux_scaled)
            np.multiply(aux_scaled, self.frac[j], out=aux_scaled)
            CF_t[j + 1] -= aux_scaled
            np.multiply(om_mat[j], self.frac[j], out=aux_scaled)
            CF_t[j + 1] -= aux_scaled

        CF_t[K] += capex * res_rate

        # NPV 与折现因子
        disc = fac["discount_rate"]
        z = 1.0 / (1.0 + disc)
        if self.int_times:
            npv_v = CF_t[K].copy()
            for k in range(K - 1, -1, -1):
                np.multiply(npv_v, z, out=npv_v)
                np.add(npv_v, CF_t[k], out=npv_v)
        else:
            dfac = np.power(1.0 + disc[:, None], -self.times[None, :])
            npv_v = np.einsum("ij,ij->i", np.ascontiguousarray(CF_t.T), dfac)

        # 静态/动态回收期（单趟在线累计，精确对齐 finance.payback_period 线性插值）
        spb, dpb = self._paybacks_both_stream(CF_t, z)

        r_irr = np.full(B, np.nan, dtype=np.float64)
        n_fallback = 0
        n_nonconv = 0
        if compute_irr:
            r_irr, n_fallback, n_nonconv = self._compute_irr_all(CF_t)

        pi = (npv_v + capex) / capex
        net_profit = CF_t.sum(axis=0)  # 未折现净现金流总和 = ΣCF_t
        # IRR < 折现率概率：IRR 为 NaN（无解）计入未达标（与 copula_risk L352 一致）
        irr_below = np.where(np.isnan(r_irr), 1.0, np.where(r_irr < disc - 1e-12, 1.0, 0.0))

        y1_net_cf = (self.gross_full[0] * lam * rev_sh - self.aux_full[0] * lam) * self.frac[0] - om_mat[0] * self.frac[0]
        return (
            {
                "capex_total_yuan": capex,
                "npv_yuan": npv_v,
                "irr": r_irr,
                "static_payback_years": spb,
                "discounted_payback_years": dpb,
                "profitability_index": pi,
                "first_year_total_gross_benefit_yuan": y1_gross_arr,
                "first_year_net_cash_flow_yuan": y1_net_cf,
                "net_profit_total_yuan": net_profit,
                "irr_below_hurdle": irr_below,
            },
            n_fallback,
            n_nonconv,
        )

    def _compute_irr_all(self, CF_t: np.ndarray) -> tuple[np.ndarray, int, int]:
        """对任意现金流符号模式的 ``(K+1, B)`` 矩阵计算 IRR（返回 IRR 数组、brentq 兜底数、非传统样本数）。"""
        B = CF_t.shape[1]
        r_out = np.full(B, np.nan, dtype=np.float64)
        has_pos = np.any(CF_t > 0.0, axis=0)
        has_neg = np.any(CF_t < 0.0, axis=0)
        nontrivial = has_pos & has_neg
        conv = nontrivial & (CF_t[0] < 0.0) & np.all(CF_t[1:] >= 0.0, axis=0)
        n_nonconv = int(np.sum(nontrivial & ~conv))

        n_fallback = 0
        if np.any(conv):
            idx_c = np.flatnonzero(conv)
            sub_c = np.ascontiguousarray(CF_t[:, idx_c]) if not np.all(conv) else np.ascontiguousarray(CF_t)
            r_c, bad_idx = _vectorized_newton_irr(sub_c, self.times, resid_tol_yuan=1e-4, max_main_iter=4)
            for local_i in bad_idx:
                v = scalar_irr(np.ascontiguousarray(sub_c[:, local_i]), self.times)
                r_c[local_i] = np.nan if v is None else v
            n_fallback += int(len(bad_idx))
            r_out[idx_c] = r_c

        if n_nonconv > 0:
            idx_nc = np.flatnonzero(nontrivial & ~conv)
            sub_nc = np.ascontiguousarray(CF_t[:, idx_nc])  # shape (K+1, M)
            r_nc = self._solve_nonconventional_vectorized(sub_nc)
            r_out[idx_nc] = r_nc

        return r_out, n_fallback, n_nonconv

    def _solve_nonconventional_vectorized(self, C_sub_t: np.ndarray) -> np.ndarray:
        """非传统多次变号现金流：与 ``finance.irr`` 同网格升序首根定位 + 向量化二分精化。

        不执行 Python 标量循环；用 ``irr_grid_dfac @ C_sub_t``（BLAS dgemm）一次性算出所有网格点的 NPV，
        按升序网格顺序寻找第一个满足 ``cur_f == 0`` 或 ``prev_f * cur_f < 0`` 的网格点（与 ``finance.irr`` 扫描次序一致），
        对需要区间求解的样本做 52 轮向量化二分（区间宽压缩到 1e-15 量级）。
        """
        M = C_sub_t.shape[1]
        npv_grid = self.irr_grid_dfac @ C_sub_t  # shape (G, M)
        prev_f = npv_grid[:-1]  # (G-1, M)
        cur_f = npv_grid[1:]    # (G-1, M)
        cross = (prev_f * cur_f < 0.0) | (cur_f == 0.0)
        any_cross = np.any(cross, axis=0)
        j_first = np.argmax(cross, axis=0) + 1  # 在完整 grid 中的下标 j（对应网格点 cur_f 的下标）

        r_out = np.full(M, np.nan, dtype=np.float64)
        exact_zero = any_cross & (npv_grid[j_first, np.arange(M)] == 0.0)
        r_out[exact_zero] = self.irr_grid[j_first[exact_zero]]

        need_bisect = any_cross & ~exact_zero
        idx_b = np.flatnonzero(need_bisect)
        if idx_b.size == 0:
            return r_out

        jj = j_first[idx_b]
        lo = self.irr_grid[jj - 1].copy()
        hi = self.irr_grid[jj].copy()
        f_lo = npv_grid[jj - 1, idx_b].copy()
        # 对子集 C_b（形状 K+1, Mb）做定区间二分：f(lo) 与 f(hi) 异号由 cross 保证（cur_f != 0 且 prev*cur<0）
        Cb = C_sub_t[:, idx_b]
        n = Cb.shape[0] - 1
        int_t = self.int_times
        for _ in range(52):
            mid = 0.5 * (lo + hi)
            if int_t:
                z = 1.0 / (1.0 + mid)
                fm = Cb[n].copy()
                for k in range(n - 1, -1, -1):
                    fm *= z
                    fm += Cb[k]
            else:
                dfm = np.power(1.0 + mid[:, None], -self.times[None, :])
                fm = np.einsum("ij,ij->i", Cb.T, dfm)
            same_as_lo = (f_lo * fm) > 0.0
            lo = np.where(same_as_lo, mid, lo)
            f_lo = np.where(same_as_lo, fm, f_lo)
            hi = np.where(same_as_lo, hi, mid)
        r_out[idx_b] = 0.5 * (lo + hi)
        return r_out

    def _paybacks_both_stream(self, CF_t: np.ndarray, z_disc: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """单趟在线累计同时计算静态与动态回收期（零二维大矩阵分配，线性插值对齐原版）。"""
        K1, B = CF_t.shape
        spb = np.full(B, np.nan, dtype=np.float64)
        dpb = np.full(B, np.nan, dtype=np.float64)
        cs = CF_t[0].copy()
        cd = CF_t[0].copy()
        fs = cs >= 0.0
        fd = cs >= 0.0
        spb[fs] = 0.0
        dpb[fd] = 0.0
        ps = np.empty(B, dtype=np.float64)
        pd_ = np.empty(B, dtype=np.float64)
        wk = np.ones(B, dtype=np.float64)
        fl = np.empty(B, dtype=np.float64)

        for k in range(1, K1):
            np.copyto(ps, cs)
            np.copyto(pd_, cd)
            np.add(cs, CF_t[k], out=cs)
            if self.int_times:
                np.multiply(wk, z_disc, out=wk)
                np.multiply(CF_t[k], wk, out=fl)
            else:
                # 非整数时点直接用精确幂次（仅在部分运行年截断时触发）
                np.multiply(CF_t[k], np.power(z_disc, self.times[k]), out=fl)
            np.add(cd, fl, out=cd)

            ns = (~fs) & (ps < 0.0) & (cs >= 0.0)
            if np.any(ns):
                idx = np.flatnonzero(ns)
                den = cs[idx] - ps[idx]
                frac = -ps[idx] / np.where(den > 0.0, den, 1.0)
                spb[idx] = self.t_prev[k - 1] + frac * (self.times[k] - self.t_prev[k - 1])
                fs[idx] = True

            nd = (~fd) & (pd_ < 0.0) & (cd >= 0.0)
            if np.any(nd):
                idx = np.flatnonzero(nd)
                den = cd[idx] - pd_[idx]
                frac = -pd_[idx] / np.where(den > 0.0, den, 1.0)
                dpb[idx] = self.t_prev[k - 1] + frac * (self.times[k] - self.t_prev[k - 1])
                fd[idx] = True
        return spb, dpb

    @staticmethod
    def _summarize(cols: Mapping[str, np.ndarray], n_total: int) -> dict[str, Any]:
        """从全量指标数组计算风险汇总字典（离散 CVaR 尾部口径 ``k = ceil(0.05 N)``）。"""
        npv = np.asarray(cols["npv_yuan"], dtype=float)
        irr_arr = np.asarray(cols["irr"], dtype=float)
        spb = np.asarray(cols["static_payback_years"], dtype=float)
        alpha_tail = 0.05
        k_tail = int(max(1, np.ceil(alpha_tail * n_total)))
        worst_tail = np.partition(npv, k_tail - 1)[:k_tail]
        cvar_tail_mean = float(np.mean(worst_tail))
        irr_valid = irr_arr[np.isfinite(irr_arr)]
        spb_valid = spb[np.isfinite(spb)]
        return {
            "npv_mean": float(np.mean(npv)),
            "npv_std": float(np.std(npv, ddof=1)) if n_total > 1 else 0.0,
            "npv_p5": float(np.percentile(npv, 5)),
            "npv_p50": float(np.percentile(npv, 50)),
            "npv_p95": float(np.percentile(npv, 95)),
            "npv_cvar95_tail_mean": cvar_tail_mean,
            "npv_cvar95_loss_mean": float(-cvar_tail_mean),
            "cvar_tail_count_k": k_tail,
            "prob_npv_negative": float(np.mean(npv < 0.0)),
            "prob_irr_below_hurdle": float(np.mean(cols["irr_below_hurdle"])),
            "irr_nan_count": int(np.sum(~np.isfinite(irr_arr))),
            "irr_mean": float(np.mean(irr_valid)) if irr_valid.size else None,
            "irr_p5": float(np.percentile(irr_valid, 5)) if irr_valid.size else None,
            "static_payback_mean": float(np.mean(spb_valid)) if spb_valid.size else None,
            "static_payback_unrecovered_ratio": float(np.mean(~np.isfinite(spb))),
            "pi_mean": float(np.mean(cols["profitability_index"])),
        }


def build_reference_factor_config(config: SimulationConfig, row: Mapping[str, float]) -> SimulationConfig:
    """由单个因子字典构造原版 ``SimulationConfig``（capex_mult 同乘 unit_cost 与 additional_capex）。"""
    f = config.financial
    cm = float(row["capex_mult"])
    return config.clone_with(
        financial={
            "unit_cost_yuan_per_wh": f.unit_cost_yuan_per_wh * cm,
            "additional_capex_yuan": f.additional_capex_yuan * cm,
            "annual_om_rate": float(row["annual_om_rate"]),
            "om_escalation_rate": float(row["om_escalation_rate"]),
            "discount_rate": float(row["discount_rate"]),
            "residual_value_rate": float(row["residual_value_rate"]),
            "revenue_share": float(row["revenue_share"]),
            "tariff_escalation_rate": float(row["tariff_escalation_rate"]),
        }
    )


def evaluate_reference_scalar(
    physical: PhysicalRun,
    base_config: SimulationConfig,
    row: Mapping[str, float],
) -> dict[str, float | None]:
    """固定轨迹语义的**原版标量参考评估器**（严格同任务基线）。

    步骤与批量引擎完全等价但走项目原版代码：
    1. 对每个运行年按 ``λ_s · ((1+g_{p,s})/(1+g_{p,base}))^(year-1)`` 缩放 ``summary`` 中 5 个电价敏感金额；
    2. ``build_reference_factor_config`` 构造克隆配置；
    3. 调用**原封不动**的 ``evaluate_financials``（内部走原版 pandas、finance.irr brentq、payback_period）。
    """
    lam = float(row["price_level_mult"])
    g_p = float(row["tariff_escalation_rate"])
    base_g = float(base_config.financial.tariff_escalation_rate)
    ops_scaled: list[YearOperations] = []
    for op in physical.operations:
        ratio = lam * ((1.0 + g_p) / (1.0 + base_g)) ** (float(op.year) - 1.0)
        s_new = dict(op.summary)
        for fname in _SUMMARY_SCALED_PRICE_FIELDS:
            s_new[fname] = float(s_new[fname]) * ratio
        op_new = copy.copy(op)
        op_new.summary = s_new
        ops_scaled.append(op_new)

    cfg_f = build_reference_factor_config(base_config, row)
    metrics = evaluate_financials(ops_scaled, cfg_f).metrics
    disc = float(row["discount_rate"])
    irr_v = metrics["irr"]
    below = 1.0 if (irr_v is None or float(irr_v) < disc - 1e-12) else 0.0
    out: dict[str, float | None] = {}
    for k in RESULT_KEYS:
        if k == "irr_below_hurdle":
            out[k] = below
        else:
            v = metrics[k]
            out[k] = None if v is None else float(v)
    return out


def compare_engine_to_reference(
    engine: FastEnsembleEngine,
    factors: Mapping[str, np.ndarray],
    *,
    max_samples: int = 300,
) -> pd.DataFrame:
    """抽样前 ``max_samples`` 个情景，对比向量化引擎与原版标量参考器的逐指标绝对误差与对账结论。"""
    n = min(int(max_samples), int(np.asarray(factors[FACTOR_KEYS[0]]).size))
    sub_fac = {k: np.asarray(v)[:n] for k, v in factors.items()}
    vec = engine.evaluate_factors(sub_fac).columns

    refs: dict[str, list[float | None]] = {k: [] for k in RESULT_KEYS}
    for i in range(n):
        row_i = {k: float(sub_fac[k][i]) for k in FACTOR_KEYS}
        ref = evaluate_reference_scalar(engine.physical, engine.config, row_i)
        for k in RESULT_KEYS:
            refs[k].append(ref[k])

    labels = {
        "capex_total_yuan": "总初始投资 CAPEX(元)",
        "npv_yuan": "净现值 NPV(元)",
        "irr": "内部收益率 IRR",
        "static_payback_years": "静态回收期(年)",
        "discounted_payback_years": "动态回收期(年)",
        "profitability_index": "盈利指数 PI",
        "first_year_total_gross_benefit_yuan": "首年毛收益合计(元)",
        "first_year_net_cash_flow_yuan": "首年净现金流(元)",
        "net_profit_total_yuan": "未折现累计净收益(元)",
        "irr_below_hurdle": "IRR 低于门槛指示(0/1)",
    }
    rows = []
    for k in RESULT_KEYS:
        diffs: list[float] = []
        none_mismatch = 0
        for i in range(n):
            rv = refs[k][i]
            vv = float(vec[k][i])
            v_nan = bool(np.isnan(vv))
            if rv is None:
                if not v_nan:
                    none_mismatch += 1
            else:
                if v_nan:
                    none_mismatch += 1
                else:
                    diffs.append(abs(float(vv) - float(rv)))
        max_diff = max(diffs) if diffs else 0.0
        rows.append(
            {
                "指标键": k,
                "指标名称": labels[k],
                "对账样本数": n,
                "最大绝对误差": max_diff,
                "None/NaN不一致数": none_mismatch,
                "对账结论": "PASS" if (none_mismatch == 0 and max_diff <= 1e-5) else "CHECK",
            }
        )
    return pd.DataFrame(rows)


def run_throughput_benchmark(
    config: SimulationConfig,
    physical: PhysicalRun | None = None,
    *,
    n_baseline: int = 300,
    n_vector_steady: int = 1_000_000,
    chunk_size: int = 50_000,
    repeats: int = 5,
    seed: int = 2026,
    include_full_physics_ref: bool = True,
) -> dict[str, Any]:
    """运行多口径、可复算的真实墙钟性能基准（**注意：耗时测量值不放进逐字比对的 README 自动表**）。

    口径说明（全部公开透明，绝无“批大小混比冒充加速比”）：
    - ``throughput_vs_scalar_reference``：基线为 ``evaluate_reference_scalar``（固定轨迹 + 原版 ``evaluate_financials``），
      与本向量引擎**完全相同的模型语义与全部输出指标**，比较双方吞吐（情景/秒）之比（主指标）。
    - ``throughput_vs_run_project_from_physical``：基线为 v0.5 纯财务缓存通道 ``run_project_from_physical``
      （仅在纯财务白名单参数扰动子集上对比，双方均支持该子集），比较吞吐之比（辅助参照）。
    - ``same_n_speedup``：两边处理**完全相同 N 个情景**的直接墙钟耗时中位数之比。
    - 全物理 LP ``simulate_project`` 若启用仅作“全物理重调度成本参照”单列展示（模型口径不同，不用于加速比）。

    Returns
    -------
    dict
        包含 ``summary``、``throughput_curve_df``、``accuracy_df``、``pure_fin_accuracy_df``、``assumptions``。
    """
    t_phys0 = time.perf_counter()
    engine = FastEnsembleEngine(config, physical=physical, chunk_size=chunk_size)
    phys_build_s = time.perf_counter() - t_phys0

    bounds = EnsembleFactorBounds()

    # 1. 精度对账（8 因子通用 + 纯财务白名单子集交叉验证 run_project_from_physical）
    n_acc = min(int(n_baseline), 300)
    acc_fac = engine.sample_uniform_factors(max(n_acc, 300), seed=int(seed) + 1, bounds=bounds, method="iid")
    accuracy_df = compare_engine_to_reference(engine, acc_fac, max_samples=n_acc)

    # 纯财务 7 白名单子集：固定 price_level_mult=1、tariff_escalation_rate=base_g
    pure_fac = engine.sample_uniform_factors(n_acc, seed=int(seed) + 2, bounds=bounds, method="iid")
    pure_fac["price_level_mult"] = np.ones(n_acc)
    pure_fac["tariff_escalation_rate"] = np.full(n_acc, engine.base_price_g)
    vec_pure = engine.evaluate_factors(pure_fac).columns
    pf_err_npv = 0.0
    pf_err_irr = 0.0
    pf_t0 = time.perf_counter()
    for i in range(n_acc):
        row_i = {k: float(pure_fac[k][i]) for k in FACTOR_KEYS}
        cfg_f = build_reference_factor_config(config, row_i)
        m = run_project_from_physical(engine.physical, cfg_f).metrics
        pf_err_npv = max(pf_err_npv, abs(float(m["npv_yuan"]) - float(vec_pure["npv_yuan"][i])))
        ri = m["irr"]
        vi = float(vec_pure["irr"][i])
        if ri is None:
            pf_err_irr = max(pf_err_irr, 0.0 if np.isnan(vi) else 1.0)
        else:
            pf_err_irr = max(pf_err_irr, abs(float(ri) - vi))
    t_pure_channel_loop = time.perf_counter() - pf_t0
    pure_fin_accuracy_df = pd.DataFrame(
        [
            ("与 run_project_from_physical 最大 NPV 误差(元)", pf_err_npv),
            ("与 run_project_from_physical 最大 IRR 误差", pf_err_irr),
        ],
        columns=["对账项", "数值"],
    )

    # 2. 基线 A：原版标量参考器吞吐（repeats 次取中位数）
    base_rows: list[dict[str, float]] = []
    base_times: list[float] = []
    for r_i in range(max(1, int(repeats))):
        fac_r = engine.sample_uniform_factors(int(n_baseline), seed=int(seed) + 100 + r_i, bounds=bounds, method="iid")
        t0 = time.perf_counter()
        for i in range(int(n_baseline)):
            row_i = {k: float(fac_r[k][i]) for k in FACTOR_KEYS}
            evaluate_reference_scalar(engine.physical, config, row_i)
        dt = time.perf_counter() - t0
        base_times.append(dt)
        base_rows.append({"batch_n": float(n_baseline), "seconds": dt, "scenarios_per_second": n_baseline / dt})
    base_time_med = float(np.median(base_times))
    base_tp = float(n_baseline) / base_time_med

    # 基线 A2：run_project_from_physical 在纯财务子集上的吞吐（预热已在上面做过）
    pf_base_times: list[float] = []
    for r_i in range(max(1, int(repeats))):
        fac_r = engine.sample_uniform_factors(int(n_baseline), seed=int(seed) + 200 + r_i, bounds=bounds, method="iid")
        t0 = time.perf_counter()
        for i in range(int(n_baseline)):
            row_i = {k: float(fac_r[k][i]) for k in FACTOR_KEYS}
            cfg_f = build_reference_factor_config(config, row_i)
            run_project_from_physical(engine.physical, cfg_f)
        pf_base_times.append(time.perf_counter() - t0)
    pf_base_time_med = float(np.median(pf_base_times))
    pf_base_tp = float(n_baseline) / pf_base_time_med

    # 3. 向量化引擎多规模吞吐曲线
    curve_rows: list[dict[str, Any]] = []
    sizes = sorted({1_000, 10_000, int(chunk_size), max(2 * int(chunk_size), 100_000), int(n_vector_steady)})
    for sz in sizes:
        fac_sz = engine.sample_uniform_factors(sz, seed=int(seed) + 300 + sz % 997, bounds=bounds, method="iid")
        # 预热一次（小块预热用较小子集避免大规模双跑）——引擎本身无隐藏缓存，预热主要稳定 CPU 频率与分配器
        warm_sz = min(sz, int(chunk_size))
        engine.evaluate_factors({k: fac_sz[k][:warm_sz] for k in FACTOR_KEYS})
        t_list: list[float] = []
        n_fb = 0
        for _r_i in range(max(1, int(repeats))):
            t0 = time.perf_counter()
            res_sz = engine.evaluate_factors(fac_sz, chunk_size=int(chunk_size))
            t_list.append(time.perf_counter() - t0)
            n_fb = res_sz.brentq_fallback_count
        dt_med = float(np.median(t_list))
        tp = float(sz) / dt_med
        curve_rows.append(
            {
                "样本规模N": int(sz),
                "分块大小": int(min(chunk_size, sz)),
                "中位耗时(秒)": dt_med,
                "吞吐(情景/秒)": tp,
                "相对标量原版参考加速倍数": tp / base_tp,
                "相对纯财务缓存通道加速倍数": tp / pf_base_tp,
                "IRR回退brentq样本数": int(n_fb),
            }
        )

    # 4. 同 N 直接对拍（两边处理完全相同的 N 个情景，重复 repeats 次取中位数）
    same_fac = engine.sample_uniform_factors(int(n_baseline), seed=int(seed) + 777, bounds=bounds, method="iid")
    t_vec_same_list: list[float] = []
    t_ref_same_list: list[float] = []
    for _ in range(max(1, int(repeats))):
        t0 = time.perf_counter()
        engine.evaluate_factors(same_fac, chunk_size=int(chunk_size))
        t_vec_same_list.append(time.perf_counter() - t0)
        t0 = time.perf_counter()
        for i in range(int(n_baseline)):
            evaluate_reference_scalar(engine.physical, config, {k: float(same_fac[k][i]) for k in FACTOR_KEYS})
        t_ref_same_list.append(time.perf_counter() - t0)
    vec_same_med = float(np.median(t_vec_same_list))
    ref_same_med = float(np.median(t_ref_same_list))

    curve_df = pd.DataFrame(curve_rows)
    big_row = curve_df.loc[curve_df["样本规模N"] == int(n_vector_steady)].iloc[0]
    steady_tp = float(big_row["吞吐(情景/秒)"])
    peak_tp = float(curve_df["吞吐(情景/秒)"].max())

    full_phys_info: dict[str, Any] = {}
    if include_full_physics_ref:
        n_fp = 4
        cfg_fp = config.clone_with(dispatch={"strategy": "lp"})
        t0 = time.perf_counter()
        for _i in range(n_fp):
            simulate_project(cfg_fp, keep_hourly=False, max_workers=2)
        fp_dt = (time.perf_counter() - t0) / n_fp
        full_phys_info = {
            "full_physics_lp_per_scenario_seconds": fp_dt,
            "full_physics_lp_scenarios_per_second": 1.0 / fp_dt,
            "vector_vs_full_physics_workload_ratio": peak_tp * fp_dt,
        }

    summary = {
        "seed": int(seed),
        "repeats": int(repeats),
        "baseline_n": int(n_baseline),
        "physical_engine_prepare_seconds": float(phys_build_s),
        "scalar_reference_per_scenario_ms": base_time_med / int(n_baseline) * 1000.0,
        "scalar_reference_throughput_scen_per_s": base_tp,
        "pure_fin_channel_per_scenario_ms": pf_base_time_med / int(n_baseline) * 1000.0,
        "pure_fin_channel_throughput_scen_per_s": pf_base_tp,
        "pure_fin_channel_loop_wall_seconds_first": float(t_pure_channel_loop),
        "steady_n": int(n_vector_steady),
        "steady_vector_seconds_median": float(big_row["中位耗时(秒)"]),
        "steady_vector_throughput_scen_per_s": steady_tp,
        "steady_throughput_speedup_vs_scalar_ref": float(big_row["相对标量原版参考加速倍数"]),
        "peak_vector_throughput_scen_per_s": peak_tp,
        "peak_throughput_speedup_vs_scalar_ref": float(peak_tp / base_tp),
        "steady_throughput_speedup_vs_pure_fin": float(big_row["相对纯财务缓存通道加速倍数"]),
        "same_n": int(n_baseline),
        "same_n_vector_seconds_median": vec_same_med,
        "same_n_reference_seconds_median": ref_same_med,
        "same_n_speedup_vs_scalar_ref": ref_same_med / vec_same_med,
        "max_npv_abs_error_vs_scalar_ref": float(accuracy_df.loc[accuracy_df["指标键"] == "npv_yuan", "最大绝对误差"].iloc[0]),
        "max_irr_abs_error_vs_scalar_ref": float(accuracy_df.loc[accuracy_df["指标键"] == "irr", "最大绝对误差"].iloc[0]),
        "max_pure_fin_npv_error_vs_official_channel": float(pf_err_npv),
        **full_phys_info,
    }

    return {
        "summary": summary,
        "throughput_curve_df": curve_df,
        "accuracy_df": accuracy_df,
        "pure_fin_accuracy_df": pure_fin_accuracy_df,
        "assumptions": [
            "所有耗时均用 time.perf_counter() 实测，repeats 次取中位数；墙钟耗时随机器负载波动，故不写入逐字自动表区块。",
            "主加速比（相对标量原版参考）为严格同模型、同固定轨迹语义、同全部输出指标之比，基线调用原版 evaluate_financials。",
            "相对纯财务缓存通道加速比仅在 7 个白名单纯财务参数扰动子集对比，供了解项目已有最快通道的加速空间。",
            "全物理 LP 重调度基线（若启用）每次改变价格后重新求解年度 LP，物理轨迹会变，口径与本引擎不同，仅作工作量参照。",
            "本基准未使用多进程并行（纯单进程 NumPy/SciPy 向量运算），基线参考器同样为单进程顺序循环。",
        ],
    }
