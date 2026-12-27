"""片段重组束搜索引擎（Fragment-Recomposition Beam Search Engine）。

定位与自适应策略包络引擎的关系
------------------------------
``adaptive_envelope.py`` 解决的是**微秒级极速离散选择**（在 K 个物理可行支柱策略中直接
``argmax`` 选 1 个完整策略，百万情景纯矩阵乘加速可达万倍级）。但受线性规划基本定理约束，
固定极点离散选择的残余缺口来自“稀有价格形态下的最优极点未进入精选集”（缺口高原现象）。

本模块在不增加在线 LP/MILP 求解器调用的前提下，引入**第二级亚毫秒级精调层**：把 K 个支柱策略
沿时间轴切成 ``n_blocks`` 个连续时段块，用**保电量多样性的状态网格合并束搜索**在线重新拼装
局部充放电片段，将 K 个基策略的表示空间从 ``K`` 条完整轨迹指数级扩展至最多 ``K ** n_blocks``
条候选轨迹（默认 K=28、n_blocks=8 时组合空间约 ``3.7e11`` 种拼接），而存储与离线建库成本不变。

物理可行性与保守下界的严格数学保证
----------------------------------
设 ``DayLPModel`` 的 7 条线性物理约束（SOC 上下限、充放电功率上限、非负性、日直流放电预算、
末态 SOC 闭合）与 1 条互斥约束（``min(c_t, d_t) = 0``）共同定义可行域 ``F_MILP``。

1. **块内继承互斥与功率上限**：每个时间块的充放电子向量直接原样取自某一个物理可行支柱策略，
   不在块内做跨策略线性叠加，因此块内任意时刻恒有 ``min(c_t, d_t) ≈ 0`` 且功率不超上限。
2. **块间时间与状态严格连续**：搜索过程中每块起点 SOC 等于上一块末 SOC，不做任何状态跳变。
3. **硬约束逐块过滤（零近似）**：每个候选延伸必须同时满足块内各小时末 SOC 处于 ``[e_min, e_max]``、
   累计直流放电预算 ``sum(d / eta_d) <= daily_budget``；最后一块额外强制 ``|SOC_end - SOC_0| <= 1e-8``
   闭合约束（远严于测试阈值 ``1e-7``）。
4. **纯包络显式保底（双侧夹逼）**：默认 ``enforce_envelope_floor=True``，仅当束搜索拼接出的完整
   策略点积毛收益严格高于纯包络 ``argmax`` 收益时才采纳束搜索轨迹，否则原样采用纯包络最优策略。
   因此输出策略 ``(c*, d*)`` 严格属于 ``F_MILP``，且满足双侧夹逼：
       ``0 <= V_env(p) <= V_beam(p) <= V_MILP(p)``。

速度工程（无随机性、无第三方求解器依赖）
----------------------------------------
- **离线片段常数预计算**：预先计算每个支柱在每块的净交换矩阵 ``W_blk``、SOC 偏移序列的块内
  最小/最大偏移量 ``min_off/max_off``、末态偏移 ``end_off`` 与直流放电预算消耗 ``d_batt_blk``。
  由于 SOC 递推对 ``(c, d)`` 线性，任意父状态拼接片段 k 后的块内 SOC 极值只需常数平移
  ``s_cur[s] + min_off[k]``（纯外广播），**在线零 ``np.cumsum``、零片段大矩阵物化**。
- **确定性 ``np.maximum.at`` 状态网格合并**：把候选末态 SOC 映射到 ``n_buckets`` 个均匀区间桶，
  每桶用固定轮次的桶内最大值保留法选出前 ``k_per_bucket`` 个累计毛收益最高的候选（同值取最小索引，
  无随机数发生器，跨平台逐比特确定）。
- **零外部依赖**：仅依赖 ``numpy``、标准库与项目既有 ``DayLPModel`` / ``PolicyEnvelope``。

边界声明
--------
- 仅支持 ``config.load.enabled=False`` 纯套利口径；负荷与需量协同不在本引擎范围内；
- 测试与情景价格扰动均为**合成演示参数**（非电力交易中心实录统计预测）；
- 年度 NPV 映射复用 ``AdaptiveReoptEngine`` 的同源财务桥（首年毛收益比归一化 + 辅助电费比例缩放），
  财务口径与纯包络完全一致，差异仅来自首年重排毛收益轨迹不同。
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from .adaptive_envelope import (
    AdaptiveReoptEngine,
    DayLPModel,
    PolicyEnvelope,
    PricePerturbationConfig,
    generate_perturbed_prices,
)
from .models import SimulationConfig

__all__ = [
    "BeamDayResult",
    "FragmentBeamRecomposer",
    "DEFAULT_PARETO_PROFILES",
    "run_fragment_beam_analysis",
]

# 精度—延迟帕累托扫描默认档位：(n_blocks, n_buckets, k_per_bucket)
# 不将 n_blocks=24 碎小时拼接放入默认档：实测其跨块剪枝短视误差累积、胜出占比显著回落（详见 methodology 第 14 章）
DEFAULT_PARETO_PROFILES: tuple[tuple[int, int, int], ...] = (
    (4, 64, 2),
    (6, 64, 2),
    (8, 128, 1),
    (12, 128, 1),
)

# 硬约束过滤浮点容差（均远小于单元测试物理阈值 1e-7）
_SOC_TOL = 1e-9
_BUDGET_TOL = 1e-9
_CLOSE_TOL = 1e-8


@dataclass(frozen=True)
class BeamDayResult:
    """单代表日片段重组束搜索结果。

    Attributes
    ----------
    revenue:
        交流侧结算毛收益 ``sum(p_t * (d_t - c_t))``（元），与返回充放电轨迹严格点积一致。
    charge:
        充电电量序列 ``(T,)``（时段电量单位，与 ``DayLPModel`` 完全一致）。
    discharge:
        放电电量序列 ``(T,)``，满足严格充放互斥。
    used_beam:
        ``True`` 表示最终采用了束搜索片段重组策略；``False`` 表示采用了纯包络保底策略。
    n_final_states:
        最后一块末态闭合筛选后保留的候选状态数（触发首块无可行解回退时为 0）。
    """

    revenue: float
    charge: np.ndarray
    discharge: np.ndarray
    used_beam: bool
    n_final_states: int

    def __post_init__(self) -> None:
        c = np.array(self.charge, dtype=np.float64, copy=True).ravel()
        d = np.array(self.discharge, dtype=np.float64, copy=True).ravel()
        if c.shape != d.shape or c.size == 0:
            raise ValueError("BeamDayResult 的 charge 与 discharge 必须为非空等长向量")
        object.__setattr__(self, "charge", c)
        object.__setattr__(self, "discharge", d)
        object.__setattr__(self, "revenue", float(self.revenue))
        object.__setattr__(self, "used_beam", bool(self.used_beam))
        object.__setattr__(self, "n_final_states", int(self.n_final_states))


def _check_positive_int(name: str, value: Any, *, minimum: int = 1) -> int:
    """严格整数参数校验（拒绝 bool、浮点与过小整数），抛出 ValueError 供 CLI 统一转退出码 2。"""
    if isinstance(value, bool) or not isinstance(value, (int, np.integer)):
        raise ValueError(f"{name} 必须为整数（当前值 {value!r}）")
    iv = int(value)
    if iv < minimum:
        raise ValueError(f"{name} 必须 ≥ {minimum}（当前值 {iv}）")
    return iv


class FragmentBeamRecomposer:
    """基于 K 个物理可行支柱策略片段的确定性状态网格束搜索重组器（单个代表日分组一份）。

    Parameters
    ----------
    env:
        精选支柱策略包络（要求每个支柱本身物理可行且互斥，第 0 行通常为全零闲置保底策略）。
    model:
        对应代表日的物理模型（提供效率、SOC 边界、功率上限与日放电预算，与 LP/MILP 完全同源）。
    n_blocks:
        时间分块数，必须满足 ``2 <= n_blocks <= T`` 且各块非空（默认 8，对 24h 逐时模型即 3 小时/块）。
    """

    def __init__(self, env: PolicyEnvelope, model: DayLPModel, *, n_blocks: int = 8) -> None:
        if not isinstance(env, PolicyEnvelope):
            raise ValueError("env 必须为 PolicyEnvelope 实例")
        if not isinstance(model, DayLPModel):
            raise ValueError("model 必须为 DayLPModel 实例")
        if env.T != model.T:
            raise ValueError(f"包络维度 T={env.T} 与物理模型 day_length={model.T} 不一致")
        nb = _check_positive_int("n_blocks", n_blocks, minimum=2)
        if nb > model.T:
            raise ValueError(f"n_blocks={nb} 不能超过时段数 T={model.T}")
        edges = np.rint(np.arange(nb + 1, dtype=np.float64) * (model.T / nb)).astype(np.int64)
        edges[0], edges[-1] = 0, model.T
        if np.any(np.diff(edges) < 1):
            raise ValueError("时间分块产生空块，请减小 n_blocks")
        if float(np.min(env.C_mat)) < -1e-9 or float(np.min(env.D_mat)) < -1e-9:
            raise ValueError("支柱策略包络包含显著负充放电功率，非法输入")

        self.env = env
        self.model = model
        self.n_blocks = nb
        self.T = model.T
        self.K = env.K
        self.edges: tuple[int, ...] = tuple(int(x) for x in edges)
        self.span: float = max(model.e_max - model.e_min, 1e-12)

        # 离线片段常数预计算（全部只读，绝不修改原 env 与 model 的任何数据）
        self._c_blocks: list[np.ndarray] = []
        self._d_blocks: list[np.ndarray] = []
        self._w_blocks: list[np.ndarray] = []
        self._min_off: list[np.ndarray] = []
        self._max_off: list[np.ndarray] = []
        self._end_off: list[np.ndarray] = []
        self._d_batt_blk: list[np.ndarray] = []
        for b in range(nb):
            b0, b1 = int(edges[b]), int(edges[b + 1])
            cb = np.array(env.C_mat[:, b0:b1], dtype=np.float64, order="C", copy=True)
            db = np.array(env.D_mat[:, b0:b1], dtype=np.float64, order="C", copy=True)
            wb = np.ascontiguousarray(db - cb)
            ds = model.eta_c * cb - db / model.eta_d
            cum = np.cumsum(ds, axis=1)
            min_off = np.array(cum.min(axis=1), dtype=np.float64, copy=True)
            max_off = np.array(cum.max(axis=1), dtype=np.float64, copy=True)
            end_off = np.array(cum[:, -1], dtype=np.float64, copy=True)
            d_batt = np.array(np.sum(db / model.eta_d, axis=1), dtype=np.float64, copy=True)
            for arr in (cb, db, wb, min_off, max_off, end_off, d_batt):
                arr.flags.writeable = False
            self._c_blocks.append(cb)
            self._d_blocks.append(db)
            self._w_blocks.append(wb)
            self._min_off.append(min_off)
            self._max_off.append(max_off)
            self._end_off.append(end_off)
            self._d_batt_blk.append(d_batt)

    def _envelope_fallback(self, p: np.ndarray, j_env: int, n_states: int = 0) -> BeamDayResult:
        c_out = self.env.C_mat[j_env].copy()
        d_out = self.env.D_mat[j_env].copy()
        rev = float(np.dot(d_out - c_out, p))
        return BeamDayResult(revenue=rev, charge=c_out, discharge=d_out, used_beam=False, n_final_states=n_states)

    def solve_day(
        self,
        price: np.ndarray,
        *,
        n_buckets: int = 128,
        k_per_bucket: int = 1,
        enforce_envelope_floor: bool = True,
    ) -> BeamDayResult:
        """对单条代表日电价向量执行片段重组束搜索，返回严格物理可行的充放电策略与结算毛收益。

        Parameters
        ----------
        price:
            长度为 ``T`` 的有限电价向量（元/kWh）。
        n_buckets:
            SOC 状态合并的均匀区间桶数量（默认 128）。
        k_per_bucket:
            每个 SOC 桶内按累计毛收益保留的最大状态数（默认 1，即经典动态规划单代表剪枝）。
        enforce_envelope_floor:
            默认 ``True`` 启用纯包络严格保底（保证 ``V_beam >= V_env``）；设为 ``False`` 可对照
            实验观察无保底的裸束搜索表现（若首块即无可行拼接仍回退包络防异常）。
        """
        nbu = _check_positive_int("n_buckets", n_buckets, minimum=1)
        kpb = _check_positive_int("k_per_bucket", k_per_bucket, minimum=1)
        p = np.asarray(price, dtype=np.float64).ravel()
        if p.size != self.T or not np.all(np.isfinite(p)):
            raise ValueError(f"price 必须为长度 {self.T} 的全有限向量")

        scores_env = p @ self.env.WT
        j_env = int(np.argmax(scores_env))
        v_env = float(scores_env[j_env])

        s_cur = np.array([self.model.s_init], dtype=np.float64)
        d_cum = np.array([0.0], dtype=np.float64)
        v_cum = np.array([0.0], dtype=np.float64)
        parents_all: list[np.ndarray] = []
        choices_all: list[np.ndarray] = []
        e_min, e_max = self.model.e_min, self.model.e_max

        for b in range(self.n_blocks):
            b0, b1 = self.edges[b], self.edges[b + 1]
            s_end_m = s_cur[:, None] + self._end_off[b][None, :]
            s_lo_m = s_cur[:, None] + self._min_off[b][None, :]
            s_hi_m = s_cur[:, None] + self._max_off[b][None, :]
            d_new_m = d_cum[:, None] + self._d_batt_blk[b][None, :]
            v_new_m = v_cum[:, None] + (self._w_blocks[b] @ p[b0:b1])[None, :]

            ok_m = (
                (s_lo_m >= e_min - _SOC_TOL)
                & (s_hi_m <= e_max + _SOC_TOL)
                & (d_new_m <= self.model.daily_budget_batt + _BUDGET_TOL)
            )
            if b == self.n_blocks - 1:
                ok_m &= np.abs(s_end_m - self.model.s_init) <= _CLOSE_TOL

            ok_flat = ok_m.ravel()
            if not np.any(ok_flat):
                return self._envelope_fallback(p, j_env, n_states=0)

            v_flat = v_new_m.ravel()
            s_end_flat = s_end_m.ravel()
            valid_flat_idx = np.flatnonzero(ok_flat)
            v_valid = v_flat[valid_flat_idx]
            s_valid = s_end_flat[valid_flat_idx]
            gid = np.clip(((s_valid - e_min) / self.span * nbu).astype(np.int64), 0, nbu - 1)

            # 固定 k_per_bucket 轮桶内最大值保留（同分并列仅取最小下标，完全确定性）
            chosen_local: list[np.ndarray] = []
            alive = np.ones(v_valid.shape[0], dtype=bool)
            for _ in range(kpb):
                if not np.any(alive):
                    break
                max_v = np.full(nbu, -np.inf, dtype=np.float64)
                np.maximum.at(max_v, gid[alive], v_valid[alive])
                is_peak = alive & (v_valid >= max_v[gid])
                peak_idx = np.flatnonzero(is_peak)
                _, first_pos = np.unique(gid[peak_idx], return_index=True)
                keep_idx = peak_idx[first_pos]
                chosen_local.append(keep_idx)
                alive[keep_idx] = False
            loc_sel = np.concatenate(chosen_local)
            flat_sel = valid_flat_idx[loc_sel]

            s_cur = s_end_flat[flat_sel]
            d_cum = d_new_m.ravel()[flat_sel]
            v_cum = v_flat[flat_sel]
            parents_all.append((flat_sel // self.K).astype(np.int64))
            choices_all.append((flat_sel % self.K).astype(np.int64))

        n_states_final = int(v_cum.shape[0])
        cur = int(np.argmax(v_cum))
        c_full = np.empty(self.T, dtype=np.float64)
        d_full = np.empty(self.T, dtype=np.float64)
        for b in range(self.n_blocks - 1, -1, -1):
            b0, b1 = self.edges[b], self.edges[b + 1]
            ks = int(choices_all[b][cur])
            c_full[b0:b1] = self._c_blocks[b][ks]
            d_full[b0:b1] = self._d_blocks[b][ks]
            cur = int(parents_all[b][cur])

        rev_beam = float(np.dot(d_full - c_full, p))
        if enforce_envelope_floor and rev_beam <= v_env:
            return self._envelope_fallback(p, j_env, n_states=n_states_final)
        return BeamDayResult(revenue=rev_beam, charge=c_full, discharge=d_full, used_beam=True, n_final_states=n_states_final)


def _gap_stats(v_pred: np.ndarray, v_ref: np.ndarray) -> dict[str, float]:
    """计算相对严格互斥真值 ``v_ref`` 的缺口百分比统计（分母 max(|v_ref|, 1.0)，与原包络口径一致）。"""
    den = np.maximum(np.abs(v_ref), 1.0)
    rel = (v_ref - v_pred) / den * 100.0
    abs_gap = v_ref - v_pred
    return {
        "mean_gap_pct": round(float(np.mean(rel)), 4),
        "median_gap_pct": round(float(np.median(rel)), 4),
        "p95_gap_pct": round(float(np.percentile(rel, 95)), 4),
        "max_gap_pct": round(float(np.max(rel)), 4),
        "mean_abs_gap_yuan": round(float(np.mean(abs_gap)), 4),
    }


def run_fragment_beam_analysis(
    config: SimulationConfig,
    *,
    group_mode: str = "season",
    k_keep: int = 28,
    n_train: int = 400,
    n_test_per_group: int = 50,
    n_stress_per_group: int | None = None,
    n_blocks: int = 8,
    n_buckets: int = 128,
    k_per_bucket: int = 1,
    n_npv_samples: int = 10_000,
    include_npv: bool = True,
    include_pareto_sweep: bool = True,
    pareto_profiles: list[tuple[int, int, int]] | None = None,
    seed: int = 2026,
    perturb_config: PricePerturbationConfig | Mapping[str, Any] | None = None,
    engine: AdaptiveReoptEngine | None = None,
) -> dict[str, Any]:
    """一站式执行片段重组束搜索分析（与包络同源样本对账 + 精度—延迟帕累托扫描 + 配对年度 NPV 风险对比）。

    样本口径承诺
    ------------
    常规独立测试集使用 ``np.random.default_rng(seed + 999)``、压力独立测试集使用
    ``np.random.default_rng(seed + 999 + 555)`` 调用 ``generate_perturbed_prices``，与
    ``AdaptiveReoptEngine.run_reconciliation(n_test_per_group=..., seed=seed + 999)`` 生成的价格样本
    **逐点完全一致**；纯包络、全候选池、LP 正则与 MILP 列均按同一公式计算，可直接逐行对账。
    年度 NPV 财务通道直接复用引擎 ``_npv_metrics_from_gross``（同源 ``FastEnsembleEngine`` 缩放），
    在 ``include_npv=True`` 时保证“纯包络重排”列与 ``eng.evaluate_scenarios(n_samples=..., seed=seed)``
    的对应指标完全一致。

    公平计时协议
    ------------
    各方法（纯包络点积、束搜索精调、LP 正则、严格互斥 MILP）分别在独立循环中计时（含少量样本预热），
    避免交叉调用缓存污染；加速比为“同一批测试价格样本上 MILP/LP 平均单代表日墙钟 ÷ 对应方法平均单代表日墙钟”。
    不同机器负载下的实时加速比会有正常波动；精度缺口与财务指标在固定种子下严格确定、逐比特可复现。
    """
    if config.load.enabled:
        raise ValueError("片段重组束搜索仅支持 load.enabled=False（与自适应包络纯套利口径一致）")
    k_keep = _check_positive_int("k_keep", k_keep, minimum=2)
    if isinstance(n_train, bool) or not isinstance(n_train, (int, np.integer)) or int(n_train) < 0:
        raise ValueError("n_train 必须为非负整数")
    n_train = int(n_train)
    n_t = _check_positive_int("n_test_per_group", n_test_per_group, minimum=1)
    n_w = n_t if n_stress_per_group is None else _check_positive_int("n_stress_per_group", n_stress_per_group, minimum=1)
    nbu = _check_positive_int("n_buckets", n_buckets, minimum=1)
    kpb = _check_positive_int("k_per_bucket", k_per_bucket, minimum=1)
    include_npv = bool(include_npv)
    include_pareto_sweep = bool(include_pareto_sweep)
    if include_npv:
        n_npv_samples = _check_positive_int("n_npv_samples", n_npv_samples, minimum=100)
    seed = int(seed)

    if engine is not None:
        if not isinstance(engine, AdaptiveReoptEngine):
            raise ValueError("engine 必须为 AdaptiveReoptEngine 实例或 None")
        if engine.group_mode != group_mode or engine.k_keep != k_keep:
            raise ValueError("传入的 engine 与 group_mode / k_keep 参数不一致，请保持同源配置")
        if int(getattr(engine, "seed", seed)) != seed:
            raise ValueError("传入的 engine.seed 与 seed 参数不一致，请使用相同 seed 建库或省略 engine 参数")
        eng = engine
    else:
        eng = AdaptiveReoptEngine(
            config,
            group_mode=group_mode,
            k_keep=k_keep,
            n_train=n_train,
            perturb_config=perturb_config,
            seed=seed,
        )

    nb_main = _check_positive_int("n_blocks", n_blocks, minimum=2)
    recomposers: list[FragmentBeamRecomposer] = [
        FragmentBeamRecomposer(eng.envs[gi], eng.models[gi], n_blocks=nb_main) for gi in range(eng.G)
    ]
    nom_cap = float(config.battery.nominal_capacity_kwh)
    eta_d = float(eng.models[0].eta_d)

    # 1) 生成与 run_reconciliation 完全同源的样本外价格
    seed_std = seed + 999
    p_std_groups = generate_perturbed_prices(eng.base_profiles, n_t, np.random.default_rng(seed_std), eng.perturb, wider=False)
    p_w_groups = generate_perturbed_prices(eng.base_profiles, n_w, np.random.default_rng(seed_std + 555), eng.perturb, wider=True)
    samples_std = [(gi, p_std_groups[gi][j]) for gi in range(eng.G) for j in range(n_t)]
    samples_w = [(gi, p_w_groups[gi][j]) for gi in range(eng.G) for j in range(n_w)]
    all_samples = samples_std + samples_w

    # 各方法独立循环预热与计时（避免交叉缓存污染）
    warm = all_samples[: min(12, len(all_samples))]
    for gi, p in warm:
        eng.envs[gi].evaluate(p[None, :], need_index=True)
        recomposers[gi].solve_day(p, n_buckets=nbu, k_per_bucket=kpb)
        eng.models[gi].solve_lp(p)
        eng.models[gi].solve_milp_exact(p)

    t0 = time.perf_counter()
    for gi, p in all_samples:
        eng.envs[gi].evaluate(p[None, :], need_index=True)
    env_wall = time.perf_counter() - t0

    t0 = time.perf_counter()
    beam_rows_cache: list[tuple[np.ndarray, np.ndarray, bool]] = []
    for gi, p in all_samples:
        res_b = recomposers[gi].solve_day(p, n_buckets=nbu, k_per_bucket=kpb, enforce_envelope_floor=True)
        beam_rows_cache.append((res_b.charge, res_b.discharge, res_b.used_beam))
    beam_wall = time.perf_counter() - t0

    t0 = time.perf_counter()
    lp_revs: list[float] = []
    for gi, p in all_samples:
        lp_revs.append(eng.models[gi].solve_lp(p)[2])
    lp_wall = time.perf_counter() - t0

    t0 = time.perf_counter()
    milp_res_list = [eng.models[gi].solve_milp_exact(p) for gi, p in all_samples]
    milp_wall = time.perf_counter() - t0

    n_all = len(all_samples)
    env_ms = env_wall / n_all * 1000.0
    beam_ms = beam_wall / n_all * 1000.0
    lp_ms = lp_wall / n_all * 1000.0
    milp_ms = milp_wall / n_all * 1000.0

    # 汇总逐样本对账明细
    rows: list[dict[str, Any]] = []
    max_phys_viol = 0.0
    lb_viol = 0
    below_env_cnt = 0
    n_beam_used = 0
    v_milp_all: list[float] = []
    v_env_all: list[float] = []
    v_beam_all: list[float] = []
    v_full_all: list[float] = []
    v_fix_all: list[float] = []
    v_label_list: list[str] = []

    offset = 0
    for label, split_samples, split_size in (
        ("常规独立测试集", samples_std, n_t),
        ("极端压力独立测试集", samples_w, n_w),
    ):
        for local_idx, (gi, p) in enumerate(split_samples):
            idx_global = offset + local_idx
            j_in_group = local_idx % split_size
            model = eng.models[gi]
            env_k = eng.envs[gi]
            _, dm, v_m = milp_res_list[idx_global]
            v_lp = lp_revs[idx_global]
            v_env, idx_arr = env_k.evaluate(p[None, :], need_index=True)
            assert idx_arr is not None
            j_e = int(idx_arr[0])
            v_env_f = float(v_env[0])
            v_full = float(np.max(p @ eng.full_envs[gi].WT))
            v_fix = float(np.dot(eng.base_w[gi], p))

            cb, db, used_b = beam_rows_cache[idx_global]
            vb = float(np.dot(db - cb, p))
            viol = model.verify_policy(cb, db)
            max_phys_viol = max(max_phys_viol, max(viol.values()))
            if vb > v_m + 1e-6:
                lb_viol += 1
            if vb < v_env_f - 1e-7:
                below_env_cnt += 1
            n_beam_used += int(used_b)

            efc_m = float(np.sum(dm) / eta_d / nom_cap)
            efc_e = float(np.sum(env_k.D_mat[j_e]) / eta_d / nom_cap)
            efc_b = float(np.sum(db) / eta_d / nom_cap)

            v_milp_all.append(v_m)
            v_env_all.append(v_env_f)
            v_beam_all.append(vb)
            v_full_all.append(v_full)
            v_fix_all.append(v_fix)
            v_label_list.append(label)

            den = max(abs(v_m), 1.0)
            rows.append(
                {
                    "测试集类型": label,
                    "代表日分组": eng.group_names[gi],
                    "样本序号": j_in_group,
                    "互斥MILP全局最优毛收益(元/日)": round(v_m, 4),
                    "LP正则口径毛收益(元/日)": round(v_lp, 4),
                    "精选包络K毛收益(元/日)": round(v_env_f, 4),
                    "片段束搜索毛收益(元/日)": round(vb, 4),
                    "全候选包络毛收益(元/日)": round(v_full, 4),
                    "固定轨迹不重排毛收益(元/日)": round(v_fix, 4),
                    "纯包络相对MILP缺口(%)": round((v_m - v_env_f) / den * 100.0, 4),
                    "束搜索相对MILP缺口(%)": round((v_m - vb) / den * 100.0, 4),
                    "全候选池相对MILP缺口(%)": round((v_m - v_full) / den * 100.0, 4),
                    "固定轨迹相对MILP误差(%)": round((v_fix - v_m) / den * 100.0, 4),
                    "束搜索-纯包络日毛收益增益(元)": round(vb - v_env_f, 4),
                    "束搜索采用标志(1=束搜索0=包络保底)": int(used_b),
                    "纯包络EFC(次/日)": round(efc_e, 4),
                    "束搜索EFC(次/日)": round(efc_b, 4),
                    "MILP真值EFC(次/日)": round(efc_m, 4),
                }
            )
        offset += len(split_samples)

    rec_df = pd.DataFrame(rows)

    def _subset_stats(mask_label: str) -> dict[str, Any]:
        idxs = np.array([i for i, lb in enumerate(v_label_list) if lb == mask_label], dtype=np.int64)
        vm = np.array(v_milp_all)[idxs]
        ve = np.array(v_env_all)[idxs]
        vb = np.array(v_beam_all)[idxs]
        vf_full = np.array(v_full_all)[idxs]
        vf_fix = np.array(v_fix_all)[idxs]
        sub_df = rec_df.iloc[idxs]
        s_e = _gap_stats(ve, vm)
        s_b = _gap_stats(vb, vm)
        s_full = _gap_stats(vf_full, vm)
        fix_err = (vf_fix - vm) / np.maximum(np.abs(vm), 1.0) * 100.0
        return {
            "env": s_e,
            "beam": s_b,
            "full": s_full,
            "fix_mape_pct": round(float(np.mean(np.abs(fix_err))), 4),
            "beam_win_vs_env_pct": round(float(np.mean(vb > ve + 1e-7)) * 100.0, 4),
            "env_mean_efc": round(float(sub_df["纯包络EFC(次/日)"].mean()), 4),
            "beam_mean_efc": round(float(sub_df["束搜索EFC(次/日)"].mean()), 4),
            "milp_mean_efc": round(float(sub_df["MILP真值EFC(次/日)"].mean()), 4),
        }

    st_std = _subset_stats("常规独立测试集")
    st_w = _subset_stats("极端压力独立测试集")

    # 2) 精度—延迟帕累托扫描（同一批样本、同一基线分母）
    pareto_rows: list[dict[str, Any]] = []
    if include_pareto_sweep:
        profiles = list(pareto_profiles) if pareto_profiles is not None else list(DEFAULT_PARETO_PROFILES)
        n_std = len(samples_std)
        split_ranges = (
            ("常规独立测试集", samples_std, slice(0, n_std)),
            ("极端压力独立测试集", samples_w, slice(n_std, n_all)),
        )
        for sp_name, sp_samples, sl in split_ranges:
            vm_sp = np.array(v_milp_all[sl])
            ve_sp = np.array(v_env_all[sl])
            efc_e_col = rec_df.iloc[sl]["纯包络EFC(次/日)"].to_numpy()
            pareto_rows.append(
                {
                    "方法档位": f"极速纯包络点积（K={k_keep}）",
                    "n_blocks": 1,
                    "n_buckets": 0,
                    "k_per_bucket": 0,
                    "测试集类型": sp_name,
                    **_gap_stats(ve_sp, vm_sp),
                    "日均EFC(次/日)": round(float(np.mean(efc_e_col)), 4),
                    "单情景在线耗时(ms)": round(env_ms, 6),
                    "相对MILP加速比(倍)": round(milp_ms / max(env_ms, 1e-9), 2),
                    "相对LP加速比(倍)": round(lp_ms / max(env_ms, 1e-9), 2),
                }
            )
            for prof in profiles:
                if len(prof) != 3:
                    raise ValueError("pareto_profiles 每一项必须为 (n_blocks, n_buckets, k_per_bucket) 三元组")
                nb_p = _check_positive_int("pareto n_blocks", prof[0], minimum=2)
                nbu_p = _check_positive_int("pareto n_buckets", prof[1], minimum=1)
                kpb_p = _check_positive_int("pareto k_per_bucket", prof[2], minimum=1)
                rc_list = [FragmentBeamRecomposer(eng.envs[gi], eng.models[gi], n_blocks=nb_p) for gi in range(eng.G)]
                for gi, p in sp_samples[: min(8, len(sp_samples))]:
                    rc_list[gi].solve_day(p, n_buckets=nbu_p, k_per_bucket=kpb_p)
                t_p0 = time.perf_counter()
                vp_list, efc_p_list = [], []
                for gi, p in sp_samples:
                    rb = rc_list[gi].solve_day(p, n_buckets=nbu_p, k_per_bucket=kpb_p)
                    vp_list.append(rb.revenue)
                    efc_p_list.append(float(np.sum(rb.discharge)) / eta_d / nom_cap)
                t_pw = time.perf_counter() - t_p0
                ms_p = t_pw / len(sp_samples) * 1000.0
                pareto_rows.append(
                    {
                        "方法档位": f"片段束搜索（B={nb_p},桶={nbu_p},k={kpb_p}）",
                        "n_blocks": nb_p,
                        "n_buckets": nbu_p,
                        "k_per_bucket": kpb_p,
                        "测试集类型": sp_name,
                        **_gap_stats(np.array(vp_list), vm_sp),
                        "日均EFC(次/日)": round(float(np.mean(efc_p_list)), 4),
                        "单情景在线耗时(ms)": round(ms_p, 4),
                        "相对MILP加速比(倍)": round(milp_ms / max(ms_p, 1e-9), 2),
                        "相对LP加速比(倍)": round(lp_ms / max(ms_p, 1e-9), 2),
                    }
                )
    pareto_df = pd.DataFrame(pareto_rows)

    # 3) 年度 NPV 配对情景对比（财务桥与包络完全同源）
    npv_compare_df = pd.DataFrame()
    summary: dict[str, Any] = {
        "group_mode": group_mode,
        "k_keep": k_keep,
        "n_train": int(n_train),
        "n_blocks": nb_main,
        "n_buckets": nbu,
        "k_per_bucket": kpb,
        "n_test_per_group": n_t,
        "n_stress_per_group": n_w,
        "seed": seed,
        "std_n_points": len(samples_std),
        "stress_n_points": len(samples_w),
        "std_env_mean_gap_pct": st_std["env"]["mean_gap_pct"],
        "std_env_median_gap_pct": st_std["env"]["median_gap_pct"],
        "std_full_pool_mean_gap_pct": st_std["full"]["mean_gap_pct"],
        "std_beam_mean_gap_pct": st_std["beam"]["mean_gap_pct"],
        "std_beam_median_gap_pct": st_std["beam"]["median_gap_pct"],
        "std_beam_p95_gap_pct": st_std["beam"]["p95_gap_pct"],
        "std_beam_max_gap_pct": st_std["beam"]["max_gap_pct"],
        "std_beam_mean_abs_gap_yuan": st_std["beam"]["mean_abs_gap_yuan"],
        "std_beam_win_vs_env_pct": st_std["beam_win_vs_env_pct"],
        "std_fix_mape_pct": st_std["fix_mape_pct"],
        "std_env_mean_efc": st_std["env_mean_efc"],
        "std_beam_mean_efc": st_std["beam_mean_efc"],
        "std_milp_mean_efc": st_std["milp_mean_efc"],
        "stress_env_mean_gap_pct": st_w["env"]["mean_gap_pct"],
        "stress_env_median_gap_pct": st_w["env"]["median_gap_pct"],
        "stress_full_pool_mean_gap_pct": st_w["full"]["mean_gap_pct"],
        "stress_beam_mean_gap_pct": st_w["beam"]["mean_gap_pct"],
        "stress_beam_median_gap_pct": st_w["beam"]["median_gap_pct"],
        "stress_beam_p95_gap_pct": st_w["beam"]["p95_gap_pct"],
        "stress_beam_max_gap_pct": st_w["beam"]["max_gap_pct"],
        "stress_beam_win_vs_env_pct": st_w["beam_win_vs_env_pct"],
        "stress_fix_mape_pct": st_w["fix_mape_pct"],
        "stress_env_mean_efc": st_w["env_mean_efc"],
        "stress_beam_mean_efc": st_w["beam_mean_efc"],
        "stress_milp_mean_efc": st_w["milp_mean_efc"],
        "lower_bound_violation_count": int(lb_viol),
        "below_envelope_count": int(below_env_cnt),
        "max_physical_violation": float(max_phys_viol),
        "beam_used_overall_pct": round(n_beam_used / n_all * 100.0, 4),
        "env_ms_per_day": round(env_ms, 6),
        "beam_ms_per_day": round(beam_ms, 4),
        "lp_ms_per_day": round(lp_ms, 4),
        "milp_ms_per_day": round(milp_ms, 4),
        "beam_speedup_vs_milp": round(milp_ms / max(beam_ms, 1e-9), 2),
        "beam_speedup_vs_lp": round(lp_ms / max(beam_ms, 1e-9), 2),
        "env_speedup_vs_milp": round(milp_ms / max(env_ms, 1e-9), 2),
        "include_npv": include_npv,
        "n_npv_samples": int(n_npv_samples) if include_npv else 0,
        "price_source_label": "价格形态扰动为合成演示参数（非电力交易中心实录数据）",
        "baseline_model_label": "严格充放互斥 MILP（HiGHS，mip_rel_gap=1e-9）为收益金标准；LP 正则口径单列对照",
        "speedup_baseline_note": "同一批测试价格样本在独立循环中实测的单代表日平均墙钟耗时之比（非外推估算）",
        "gold_standard_note": "严格互斥 MILP（solve_milp_exact，0-1 充放互斥变量）全局最优解；纯包络与束搜索收益均不超过 MILP 最优值",
    }

    env_npv_samples = np.empty(0, dtype=np.float64)
    beam_npv_samples = np.empty(0, dtype=np.float64)
    fix_npv_samples = np.empty(0, dtype=np.float64)

    if include_npv:
        p_npv_groups = generate_perturbed_prices(
            eng.base_profiles, n_npv_samples, np.random.default_rng(seed), eng.perturb, wider=False
        )
        env_daily = np.empty((n_npv_samples, eng.G), dtype=np.float64)
        beam_daily = np.empty((n_npv_samples, eng.G), dtype=np.float64)
        fix_daily = np.empty((n_npv_samples, eng.G), dtype=np.float64)
        efc_env_mat = np.empty((n_npv_samples, eng.G), dtype=np.float64)
        efc_beam_mat = np.empty((n_npv_samples, eng.G), dtype=np.float64)
        for gi in range(eng.G):
            vals, idx = eng.envs[gi].evaluate(p_npv_groups[gi], need_index=True)
            assert idx is not None
            env_daily[:, gi] = vals
            fix_daily[:, gi] = p_npv_groups[gi] @ eng.base_w[gi]
            efc_env_mat[:, gi] = eng.envs[gi].D_mat[idx].sum(axis=1) / eta_d / nom_cap
            # 片段束搜索逐日求解（只累计日毛收益与日直流放电预算 EFC，不缓存大轨迹矩阵）
            for s in range(n_npv_samples):
                rb = recomposers[gi].solve_day(p_npv_groups[gi][s], n_buckets=nbu, k_per_bucket=kpb)
                beam_daily[s, gi] = rb.revenue
                efc_beam_mat[s, gi] = float(np.sum(rb.discharge)) / eta_d / nom_cap

        w_days = eng.days_weights / 365.0
        avg_efc_env_y = float((efc_env_mat @ w_days).mean())
        avg_efc_beam_y = float((efc_beam_mat @ w_days).mean())
        fix_daily_efc_mean = float(
            sum(
                (float(np.sum(eng.base_lp_d[gi])) / eta_d / nom_cap) * (eng.days_weights[gi] / 365.0)
                for gi in range(eng.G)
            )
        )

        g_env = eng._year_gross_from_daily(env_daily)
        g_beam = eng._year_gross_from_daily(beam_daily)
        g_fix = eng._year_gross_from_daily(fix_daily)
        mean_rel = np.zeros(n_npv_samples, dtype=np.float64)
        for gi in range(eng.G):
            mean_rel += (p_npv_groups[gi].mean(axis=1) / max(eng.base_profiles[gi].mean(), 1e-6)) * (eng.days_weights[gi] / 365.0)

        fin_e = eng._npv_metrics_from_gross(g_env, aux_price_ratio=mean_rel, compute_irr=True)["summary"]
        fin_b = eng._npv_metrics_from_gross(g_beam, aux_price_ratio=mean_rel, compute_irr=True)["summary"]
        fin_f = eng._npv_metrics_from_gross(g_fix, aux_price_ratio=mean_rel, compute_irr=True)["summary"]

        env_npv_samples = np.asarray(
            eng._npv_metrics_from_gross(g_env, aux_price_ratio=mean_rel, compute_irr=False)["columns"]["npv_yuan"],
            dtype=np.float64,
        )
        beam_npv_samples = np.asarray(
            eng._npv_metrics_from_gross(g_beam, aux_price_ratio=mean_rel, compute_irr=False)["columns"]["npv_yuan"],
            dtype=np.float64,
        )
        fix_npv_samples = np.asarray(
            eng._npv_metrics_from_gross(g_fix, aux_price_ratio=mean_rel, compute_irr=False)["columns"]["npv_yuan"],
            dtype=np.float64,
        )

        metric_defs = [
            ("npv_mean", "NPV 均值(元)"),
            ("npv_std", "NPV 标准差(元)"),
            ("npv_p5", "NPV 5%分位 P5(元)"),
            ("npv_p50", "NPV 中位数 P50(元)"),
            ("npv_p95", "NPV 95%分位 P95(元)"),
            ("npv_cvar95_tail_mean", "CVaR95 尾部均值(元)"),
            ("prob_npv_negative", "NPV < 0 概率"),
            ("irr_mean", "IRR 均值"),
            ("irr_p5", "IRR 5%分位 P5"),
        ]
        npv_rows: list[dict[str, Any]] = []
        for key, label in metric_defs:
            ve, vb, vf = fin_e[key], fin_b[key], fin_f[key]
            npv_rows.append(
                {
                    "指标": label,
                    "固定轨迹不重排": vf,
                    "纯包络重排(K支柱)": ve,
                    "片段束搜索重排": vb,
                    "束搜索减去纯包络": (vb - ve) if (vb is not None and ve is not None) else None,
                    "束搜索减去固定轨迹": (vb - vf) if (vb is not None and vf is not None) else None,
                }
            )
        npv_rows.append(
            {
                "指标": "年均等效循环次数 EFC(次/年折算日均)",
                "固定轨迹不重排": fix_daily_efc_mean,
                "纯包络重排(K支柱)": avg_efc_env_y,
                "片段束搜索重排": avg_efc_beam_y,
                "束搜索减去纯包络": avg_efc_beam_y - avg_efc_env_y,
                "束搜索减去固定轨迹": avg_efc_beam_y - fix_daily_efc_mean,
            }
        )
        npv_compare_df = pd.DataFrame(npv_rows)

        diff_npv = beam_npv_samples - env_npv_samples
        summary.update(
            {
                "npv_fix_mean_yuan": round(float(fin_f["npv_mean"]), 2),
                "npv_env_mean_yuan": round(float(fin_e["npv_mean"]), 2),
                "npv_beam_mean_yuan": round(float(fin_b["npv_mean"]), 2),
                "npv_beam_gain_vs_env_yuan": round(float(fin_b["npv_mean"] - fin_e["npv_mean"]), 2),
                "npv_beam_gain_vs_fix_yuan": round(float(fin_b["npv_mean"] - fin_f["npv_mean"]), 2),
                "npv_env_p5_yuan": round(float(fin_e["npv_p5"]), 2),
                "npv_beam_p5_yuan": round(float(fin_b["npv_p5"]), 2),
                "npv_beam_p5_gain_vs_env_yuan": round(float(fin_b["npv_p5"] - fin_e["npv_p5"]), 2),
                "npv_env_cvar95_yuan": round(float(fin_e["npv_cvar95_tail_mean"]), 2),
                "npv_beam_cvar95_yuan": round(float(fin_b["npv_cvar95_tail_mean"]), 2),
                "npv_beam_cvar95_gain_vs_env_yuan": round(float(fin_b["npv_cvar95_tail_mean"] - fin_e["npv_cvar95_tail_mean"]), 2),
                "npv_env_prob_negative": float(fin_e["prob_npv_negative"]),
                "npv_beam_prob_negative": float(fin_b["prob_npv_negative"]),
                "npv_fix_prob_negative": float(fin_f["prob_npv_negative"]),
                "npv_beam_win_vs_env_prob_pct": round(float(np.mean(diff_npv > 1e-6)) * 100.0, 4),
                "npv_pair_mean_diff_yuan": round(float(np.mean(diff_npv)), 2),
                "npv_pair_median_diff_yuan": round(float(np.median(diff_npv)), 2),
                "npv_pair_p95_diff_yuan": round(float(np.percentile(diff_npv, 95)), 2),
                "avg_efc_env_annual": round(avg_efc_env_y, 4),
                "avg_efc_beam_annual": round(avg_efc_beam_y, 4),
                "avg_efc_fix_annual": round(fix_daily_efc_mean, 4),
            }
        )

    kpi_defs = [
        ("常规：纯包络 K 平均相对缺口(%)", summary["std_env_mean_gap_pct"]),
        ("常规：片段束搜索平均相对缺口(%)", summary["std_beam_mean_gap_pct"]),
        ("常规：片段束搜索中位相对缺口(%)", summary["std_beam_median_gap_pct"]),
        ("常规：全候选池平均相对缺口(%)", summary["std_full_pool_mean_gap_pct"]),
        ("压力：纯包络 K 平均相对缺口(%)", summary["stress_env_mean_gap_pct"]),
        ("压力：片段束搜索平均相对缺口(%)", summary["stress_beam_mean_gap_pct"]),
        ("压力：片段束搜索中位相对缺口(%)", summary["stress_beam_median_gap_pct"]),
        ("片段束搜索相对 MILP 加速比(倍)", summary["beam_speedup_vs_milp"]),
        ("片段束搜索单代表日在线耗时(ms)", summary["beam_ms_per_day"]),
        ("纯包络点积单代表日在线耗时(ms)", summary["env_ms_per_day"]),
        ("下界违例次数(应=0)", summary["lower_bound_violation_count"]),
        ("低于纯包络次数(应=0)", summary["below_envelope_count"]),
        ("策略物理约束最大残差(应≈0)", summary["max_physical_violation"]),
    ]
    if include_npv:
        kpi_defs.extend(
            [
                ("年度 NPV 均值：纯包络(元)", summary["npv_env_mean_yuan"]),
                ("年度 NPV 均值：片段束搜索(元)", summary["npv_beam_mean_yuan"]),
                ("年度 NPV 均值增益(束搜索-纯包络,元)", summary["npv_beam_gain_vs_env_yuan"]),
                ("CVaR95 尾部均值增益(束搜索-纯包络,元)", summary["npv_beam_cvar95_gain_vs_env_yuan"]),
                ("年度情景 NPV 胜出比例(%)", summary["npv_beam_win_vs_env_prob_pct"]),
            ]
        )
    kpi_df = pd.DataFrame(kpi_defs, columns=["指标项", "数值"])

    return {
        "kpi_df": kpi_df,
        "reconciliation_df": rec_df,
        "pareto_df": pareto_df,
        "npv_compare_df": npv_compare_df,
        "summary": summary,
        "env_npv_samples": env_npv_samples,
        "beam_npv_samples": beam_npv_samples,
        "fix_npv_samples": fix_npv_samples,
    }
