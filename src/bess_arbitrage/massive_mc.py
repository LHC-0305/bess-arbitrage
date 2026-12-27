"""大规模因果蒙特卡洛、2×2 因子消融与极限吞吐压测引擎（独立于 Streamlit 界面的纯计算核心）。

设计背景与边界（真实第一，拒绝夸大）：
1. 在固定日前中标计划 ``q_da`` 与给定偏差免考带/考核费率下，日内柔性收益存在严格的物理与信息上界。
   主基准（8 条独立路径）被动基线日均约 825.91 元/日，共享申报的完美日内上界约 837.90 元/日，
   全部日内因果策略的可分配余量仅约 12 元/日（约 1.45%）。因此任何宣称“日内策略收益率提升百倍”
   的说法都违背上界约束；本模块不编造高收益新策略，而是把规模与统计分辨力推向新量级。
2. 样本规模跃升：默认将独立测试路径从主基准的 ``n=8`` 扩展到 ``N=20,000``（2,500 倍独立样本路径，
   共 280,000 个模拟日），使均值标准误按 ``1/sqrt(N)`` 缩小 50 倍，并首次使路径级 ``CVaR99``（最差
   200 条独立路径均值）与 ``CVaR99.9``（最差 20 条独立路径均值）具备真实样本支撑。
   前 8 条路径严格复用主基准种子规则（``seed+1000+i``，波动率按 ``tiers`` 循环），与冻结基准逐位同源。
3. 种子严格隔离：主测试种子区间为 ``[seed+1000, seed+1000+n_paths_full-1]``（默认 ``[3026, 23025]``），
   压力测试价格种子使用独立大偏移区间 ``seed+stress_seed_offset+...``（默认 ``102026`` 起），与主测试
   路径种子零交集；全量零 LP 策略仅使用冻结 PWL 权重或被动规则，不在测试集上拟合或调参。
4. 真跑与外推严格分离：所有收益、罚款、CVaR 指标均为真实逐路径模拟输出，绝不外推收益。
   吞吐对比区分两个口径并显式标注：(a) 同一批 N_sub 条内存路径上原版 ``run_causal_rollout`` 纯决策
   耗时与批量向量化纯决策耗时的**直接实测加速比**；(b) 以 N_sub 实测 LP 单路径耗时线性外推 20,000 条
   串行 LP 所需时间（未实跑数小时 LP，明确标记 ``extrapolated``）除以全量 20,000 条向量化实测耗时
   得到的**同任务等效吞吐加速比**。

价格数据性质：``generate_causal_price_process`` 生成的合成随机过程属于**演示数据**（非官方出清价、
非历史真实行情），模型指标以实际运行为准。
"""

from __future__ import annotations

import math
import os
import platform
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import scipy
from scipy import stats as scipy_stats

from .causal_market import (
    BatteryPhysics,
    CausalMarketConfig,
    PriceProcessData,
    PWLADPPolicy,
    build_da_plan_from_forecast,
    generate_causal_price_process,
    run_causal_rollout,
)
from .models import SimulationConfig

MASSIVE_MC_VERSION = "massive-mc-1.0.0"
MASSIVE_DATA_SOURCE_NOTE = (
    "演示数据：generate_causal_price_process 合成随机价格过程（含 AR(1) 残差与稀疏尖峰/深跌），"
    "非官方出清价、非历史真实行情；所有收益与风险指标为真实逐路径模拟结果"
)

FULL_ZERO_LP_LABELS: dict[str, str] = {
    "passive_da": "非预留日前申报 + 被动执行（基准基线）",
    "passive_da_hr10": "预留10%功率日前申报 + 被动执行（反事实对照）",
    "pwl_adp_fast": "PWL-ADP 残差蒸馏策略（零 LP 在线推理）",
}

SUBSET_LABELS: dict[str, str] = {
    "passive_da": "非预留日前申报 + 被动执行",
    "passive_da_hr10": "预留10%功率申报 + 被动执行",
    "lp_mpc_ar1": "滚动 LP-MPC（AR(1) 残差因果预测）",
    "headroom_ar1_mpc": "日前预留10%功率 + AR(1) 滚动 LP-MPC",
    "pwl_adp_fast": "PWL-ADP 残差蒸馏策略（零 LP）",
    "perfect_oracle": "共享日前计划完美日内上界（不可在线实现）",
}


@dataclass(frozen=True)
class MassiveMCConfig:
    """大规模蒙特卡洛与压力测试参数配置（所有默认值可通过参数覆盖并写入结果 JSON）。"""

    seed: int = 2026
    n_paths_full: int = 20_000
    days_per_path: int = 14
    n_subset_lp: int = 128
    volatility_tiers: tuple[float, ...] = (0.6, 1.0, 1.6)
    hr_reserve_ratio: float = 0.1
    stress_vol_scales: tuple[float, ...] = (1.0, 2.0, 4.0, 8.0)
    stress_paths_per_scale: int = 4_000
    stress_lp_paths_per_scale: int = 32
    batch_chunk_size: int = 2_000
    da_chunk_size: int = 200
    n_workers: int = 2
    stress_seed_offset: int = 100_000

    def validate(self) -> None:
        """校验参数范围，非法时抛出 ``ValueError``。"""
        if self.n_paths_full < 8 or int(self.n_paths_full) != self.n_paths_full:
            raise ValueError("n_paths_full 必须为不小于 8 的整数（至少覆盖前 8 条冻结对照）")
        if self.days_per_path < 1 or int(self.days_per_path) != self.days_per_path:
            raise ValueError("days_per_path 必须为正整数")
        if self.n_subset_lp < 8 or self.n_subset_lp > self.n_paths_full:
            raise ValueError("n_subset_lp 必须位于 [8, n_paths_full] 区间内")
        if self.stress_paths_per_scale < 1 or self.stress_lp_paths_per_scale < 0:
            raise ValueError("压力测试路径数必须非负且全量档至少为 1")
        if self.stress_lp_paths_per_scale > self.stress_paths_per_scale:
            raise ValueError("每档 LP 精算路径数不能超过该档全量路径数")
        if not self.volatility_tiers or any(v <= 0 for v in self.volatility_tiers):
            raise ValueError("volatility_tiers 必须为非空正数元组")
        if not 0.0 <= self.hr_reserve_ratio < 1.0:
            raise ValueError("hr_reserve_ratio 必须位于 [0, 1) 区间")
        if self.batch_chunk_size < 1 or self.da_chunk_size < 1 or self.n_workers < 1:
            raise ValueError("batch_chunk_size、da_chunk_size 与 n_workers 必须为正整数")

    def stress_seed_for_scale(self, scale_idx: int) -> int:
        """返回第 ``scale_idx`` 个压力档位的基础种子（与主测试种子区间严格隔离）。"""
        return int(self.seed) + int(self.stress_seed_offset) + int(scale_idx) * 50_000

    def main_test_seed_bounds(self) -> tuple[int, int]:
        """主测试路径种子闭区间 ``[seed+1000, seed+1000+n_paths_full-1]``。"""
        lo = int(self.seed) + 1000
        return lo, lo + int(self.n_paths_full) - 1


def _da_plan_chunk_worker(
    args: tuple[BatteryPhysics, np.ndarray],
) -> tuple[np.ndarray, np.ndarray]:
    """进程池 worker：对一批日前预测价切片调用原版 ``build_da_plan_from_forecast``。"""
    phys_da, p_da_hat_chunk = args
    n_local = p_da_hat_chunk.shape[0]
    c_list: list[np.ndarray] = []
    d_list: list[np.ndarray] = []
    for i in range(n_local):
        c_row, d_row = build_da_plan_from_forecast(phys_da, p_da_hat_chunk[i])
        c_list.append(c_row)
        d_list.append(d_row)
    return np.vstack(c_list), np.vstack(d_list)


def build_da_matrices_parallel(
    phys_da: BatteryPhysics,
    p_da_hat_m: np.ndarray,
    *,
    n_workers: int = 2,
    chunk_size: int = 200,
) -> tuple[np.ndarray, np.ndarray, float]:
    """并行批量计算日前中标计划矩阵（内部逐行调用原版 LP 计划函数，零近似）。

    返回 ``(c_da_m, d_da_m, wall_s)``；``wall_s`` 为离线数据准备墙钟耗时，不计入在线决策耗时。
    """
    p_da_hat_m = np.asarray(p_da_hat_m, dtype=np.float64)
    if p_da_hat_m.ndim != 2 or p_da_hat_m.shape[0] < 1 or p_da_hat_m.shape[1] < 1:
        raise ValueError("p_da_hat_m 必须为形状 (n_paths, n_steps) 的非空二维矩阵")
    n_paths = p_da_hat_m.shape[0]
    chunks = [
        (phys_da, p_da_hat_m[s : min(n_paths, s + chunk_size)])
        for s in range(0, n_paths, chunk_size)
    ]
    t0 = time.perf_counter()
    c_out = np.empty_like(p_da_hat_m)
    d_out = np.empty_like(p_da_hat_m)
    if n_workers <= 1 or len(chunks) == 1:
        results = [_da_plan_chunk_worker(ch) for ch in chunks]
    else:
        with ProcessPoolExecutor(max_workers=int(n_workers)) as pool:
            results = list(pool.map(_da_plan_chunk_worker, chunks))
    pos = 0
    for c_part, d_part in results:
        m = c_part.shape[0]
        c_out[pos : pos + m] = c_part
        d_out[pos : pos + m] = d_part
        pos += m
    wall_s = time.perf_counter() - t0
    return c_out, d_out, wall_s


def generate_price_matrices(
    *,
    n_paths: int,
    days: int,
    seed: int,
    volatility_tiers: tuple[float, ...],
    vol_scale: float = 1.0,
    cfg: CausalMarketConfig | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """逐条调用原版生成器并堆叠为矩阵，保证与单路径生成器逐位一致（第 i 条种子为 seed+i）。"""
    if n_paths < 1 or days < 1:
        raise ValueError("n_paths 与 days 必须为正整数")
    if not math.isfinite(vol_scale) or vol_scale <= 0:
        raise ValueError("vol_scale 必须为有限正数")
    p = cfg or CausalMarketConfig()
    n_steps = days * p.steps_per_day
    p_da_m = np.empty((n_paths, n_steps), dtype=np.float64)
    p_rt_m = np.empty((n_paths, n_steps), dtype=np.float64)
    p_hat_m = np.empty((n_paths, n_steps), dtype=np.float64)
    n_tiers = len(volatility_tiers)
    for i in range(n_paths):
        vol = float(volatility_tiers[i % n_tiers]) * float(vol_scale)
        d = generate_causal_price_process(
            days=days, dt_hours=p.dt_hours, seed=int(seed) + i, volatility=vol, cfg=p
        )
        p_da_m[i] = d.p_da
        p_rt_m[i] = d.p_rt
        p_hat_m[i] = d.p_da_hat
    return p_da_m, p_rt_m, p_hat_m


def project_batch_feasible(
    c_req: np.ndarray,
    d_req: np.ndarray,
    e_now: np.ndarray,
    used_dis_day: np.ndarray,
    phys: BatteryPhysics,
) -> tuple[np.ndarray, np.ndarray]:
    r"""向量化解析物理安全盾，与 ``project_step_feasible`` 标量逻辑逐项严格等价。

    输出满足：充放互斥（``c*d=0``）、``0<=c,d<=P_slot``、SOC 位于 ``[e_min, e_max]``、
    当日累计放电不超过 ``daily_dis_budget``。全部闭式算术、零迭代、零求解器。
    """
    p_max = float(phys.p_slot_e)
    max_c = np.minimum(p_max, np.maximum(0.0, (phys.e_max - e_now - 1e-9) / phys.eta_c))
    max_d = np.minimum(
        p_max,
        np.minimum(
            np.maximum(0.0, (e_now - phys.e_min - 1e-9) * phys.eta_d),
            np.maximum(0.0, phys.daily_dis_budget - used_dis_day),
        ),
    )
    net_intent = d_req - c_req
    is_dis = net_intent > 1e-12
    is_chg = net_intent < -1e-12
    d_out = np.where(is_dis, np.minimum(np.maximum(0.0, net_intent), max_d), 0.0)
    c_out = np.where(is_chg, np.minimum(np.maximum(0.0, -net_intent), max_c), 0.0)
    c_out = np.where(c_out < 1e-11, 0.0, c_out)
    d_out = np.where(d_out < 1e-11, 0.0, d_out)
    return c_out, d_out


def settle_batch_matrices(
    *,
    c_da: np.ndarray,
    d_da: np.ndarray,
    c_real: np.ndarray,
    d_real: np.ndarray,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    cfg: CausalMarketConfig,
    capacity_kwh: float,
) -> dict[str, Any]:
    """二维矩阵版双结算核算（与 ``settle_two_settlement`` 同公式）并计算逐日净收益。

    同时独立计算日前账户 + 实时偏差账户双账户求和式与等价净电量式，返回最大对账残差。
    """
    q_da = d_da - c_da
    q_real = d_real - c_real
    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    excess = np.maximum(0.0, np.abs(q_real - q_da) - band)
    pen_m = excess * float(cfg.dev_penalty_yuan_per_kwh)

    r_da_m = d_da * p_da - c_da * (p_da + f)
    r_dev_m = (d_real - d_da) * p_rt - (c_real - c_da) * (p_rt + f)
    net_m = r_da_m + r_dev_m - pen_m
    net_equiv_m = q_real * p_rt - q_da * (p_rt - p_da) - f * c_real - pen_m
    identity_res = float(np.max(np.abs(net_m - net_equiv_m)))

    n_steps = p_rt.shape[1]
    spd = int(round(24.0 / cfg.dt_hours))
    days = n_steps // spd
    daily_net = net_m.reshape(net_m.shape[0], days, spd).sum(axis=2)
    total_by_day = daily_net.sum(axis=1)
    total_sum_res = float(np.max(np.abs(total_by_day - net_m.sum(axis=1))))
    return {
        "daily_net": daily_net,
        "penalty_per_day_path": pen_m.reshape(net_m.shape[0], days, spd).sum(axis=2),
        "penalty_mean_per_day_yuan": float(np.mean(pen_m) * spd),
        "mean_daily_efc": float(np.mean(np.sum(d_real.reshape(d_real.shape[0], days, spd), axis=2) / float(capacity_kwh))),
        "r_net_total_per_path_mean_yuan": float(np.mean(net_m.sum(axis=1))),
        "identity_residual_yuan": identity_res,
        "daily_sum_residual_yuan": total_sum_res,
    }


def simulate_zero_lp_batch(
    *,
    p_da_m: np.ndarray,
    p_rt_m: np.ndarray,
    c_da_m: np.ndarray,
    d_da_m: np.ndarray,
    phys: BatteryPhysics,
    cfg: CausalMarketConfig | None = None,
    strategy: str = "passive_da",
    w_inline: tuple[float, ...] | list[float] | None = None,
    gain: float = 1.0,
    deadband_ratio: float = 0.0,
    residual_mode: bool = True,
    chunk_size: int = 2_000,
) -> tuple[np.ndarray, np.ndarray, float]:
    """分块跨路径全向量化执行零在线 LP 策略，返回 ``(c_real_m, d_real_m, decision_wall_s)``。

    - ``passive_da``：执行输入日前计划（经物理安全盾逐时校验）；
    - ``pwl_adp_fast``：47 维 PWL hinge 特征 + 死区闭式映射，与 ``run_causal_rollout(strategy='pwl_adp_fast')``
      使用完全相同的公式与物理投影规则；输入仅含当日已公布日前价格与截至当前时刻已揭示实时价，严格因果。
    ``decision_wall_s`` 仅统计动作计算循环墙钟（输出矩阵在计时前预分配，双结算事后核算在计时后进行），
    与主基准 ``run_causal_rollout`` 的 ``decision_wall_s`` 口径完全一致。
    """
    p = cfg or CausalMarketConfig()
    if strategy not in ("passive_da", "pwl_adp_fast"):
        raise ValueError(f"simulate_zero_lp_batch 不支持策略 {strategy}")
    n_paths, n_steps = p_rt_m.shape
    if p_da_m.shape != (n_paths, n_steps) or c_da_m.shape != (n_paths, n_steps):
        raise ValueError("输入价格与日前计划矩阵形状必须一致")
    if strategy == "pwl_adp_fast" and w_inline is None:
        raise ValueError("运行 pwl_adp_fast 必须提供 w_inline 权重")

    c_real_m = np.empty((n_paths, n_steps), dtype=np.float64)
    d_real_m = np.empty((n_paths, n_steps), dtype=np.float64)
    spd = p.steps_per_day
    dt_hours = float(phys.dt_hours)
    w_arr = np.asarray(w_inline, dtype=np.float64) if w_inline is not None else None
    db_kwh = float(deadband_ratio) * phys.p_slot_e
    p_scale = 0.5
    inv_p_scale = 1.0 / p_scale
    phi_powers = np.power(p.rt_ar1_phi, np.arange(p.horizon_n + 2, dtype=np.float64))
    angles = 2.0 * math.pi * (np.arange(spd, dtype=np.float64) * dt_hours) / 24.0
    sin_table = np.sin(angles)
    cos_table = np.cos(angles)
    rem_frac_table = (spd - np.arange(spd, dtype=np.float64)) / spd
    s_span = float(phys.e_max - phys.e_min)
    inv_p_slot = 1.0 / float(phys.p_slot_e)
    max_win = min(p.horizon_n + 1, n_steps)
    # 将输入转为时间主序 (T, B) 连续内存布局并开启计时器前准备：此处仅预分配输出矩阵；
    # 计时区间【包含】输入转置连续化拷贝，确保吞吐数字口径最保守、最经得起外部复算审计。
    decision_wall_s = 0.0
    for s0 in range(0, n_paths, chunk_size):
        s1 = min(n_paths, s0 + chunk_size)
        b_size = s1 - s0
        t_dec0 = time.perf_counter()
        p_da_t = np.ascontiguousarray(p_da_m[s0:s1].T)
        q_da_t = np.ascontiguousarray((d_da_m[s0:s1] - c_da_m[s0:s1]).T)
        c_out_t = np.empty((n_steps, b_size), dtype=np.float64)
        d_out_t = np.empty((n_steps, b_size), dtype=np.float64)

        if strategy == "passive_da":
            c_da_t = np.ascontiguousarray(c_da_m[s0:s1].T)
            d_da_t = np.ascontiguousarray(d_da_m[s0:s1].T)
            e_now = np.full(b_size, phys.s_init, dtype=np.float64)
            used_day = np.zeros(b_size, dtype=np.float64)
            for t in range(n_steps):
                if t % spd == 0:
                    used_day.fill(0.0)
                c_v, d_v = project_batch_feasible(c_da_t[t], d_da_t[t], e_now, used_day, phys)
                e_now = e_now + phys.eta_c * c_v - d_v / phys.eta_d
                used_day = used_day + d_v
                c_out_t[t] = c_v
                d_out_t[t] = d_v
        else:
            assert w_arr is not None
            p_rt_t = np.ascontiguousarray(p_rt_m[s0:s1].T)
            e_now = np.full(b_size, phys.s_init, dtype=np.float64)
            used_day = np.zeros(b_size, dtype=np.float64)
            # (特征维, 路径维) 布局：每个特征行连续存储，w @ phi 直接流式乘加，消除跨步写入惩罚
            phi = np.empty((47, b_size), dtype=np.float64)
            src6 = np.empty((6, b_size), dtype=np.float64)
            pw_buf = np.empty((max_win, b_size), dtype=np.float64)
            for t in range(n_steps):
                slot = t % spd
                if slot == 0:
                    used_day.fill(0.0)
                day_end = min(n_steps, (t // spd + 1) * spd)
                w_end = min(day_end, t + p.horizon_n, t + phi_powers.size)
                w_len = w_end - t
                pw = pw_buf[:w_len]
                r_now = p_rt_t[t] - p_da_t[t]
                np.multiply(phi_powers[:w_len, None], r_now[None, :], out=pw)
                pw += p_da_t[t:w_end]

                p0 = pw[0]
                p_max_w = np.max(pw, axis=0)
                p_min_w = np.min(pw, axis=0)
                soc_rel = (e_now - phys.s_init) / s_span
                used_frac = np.minimum(1.0, used_day / phys.daily_dis_budget)
                q_da_vec = q_da_t[t]

                phi[0] = 1.0
                phi[1] = soc_rel
                phi[2] = q_da_vec * inv_p_slot
                phi[3] = (p0 - pw.mean(axis=0)) * inv_p_scale
                phi[4] = (p_max_w - p0) * inv_p_scale
                phi[5] = (p0 - p_min_w) * inv_p_scale
                phi[6] = np.mean(pw <= p0[None, :], axis=0)
                phi[7] = rem_frac_table[slot]
                phi[8] = used_frac
                phi[9] = sin_table[slot]
                phi[10] = cos_table[slot]
                third = max(1, w_len // 3)
                phi[11] = (pw[:third].mean(axis=0) - pw[w_len - third :].mean(axis=0)) * inv_p_scale
                phi[12] = 1.0 - np.argmax(pw, axis=0) / max(1, w_len - 1)
                phi[13] = 1.0 - np.argmin(pw, axis=0) / max(1, w_len - 1)
                spread_win = (p_max_w - p_min_w) * inv_p_scale
                phi[14] = spread_win
                phi[15] = 1.0 - used_frac
                phi[16] = soc_rel * spread_win

                src6[0] = phi[1]
                src6[1] = phi[3]
                src6[2] = phi[11]
                src6[3] = phi[14]
                src6[4] = soc_rel * phi[11]
                src6[5] = phi[2]
                np.clip(src6, -2.0, 2.0, out=src6)
                # 每行连续写入 30 个 hinge 列（对应原 47 维特征索引 17..46）
                pos = 17
                for r_idx in range(6):
                    v_src = src6[r_idx]
                    phi[pos] = np.maximum(0.0, v_src + 0.6)
                    phi[pos + 1] = np.maximum(0.0, v_src + 0.25)
                    phi[pos + 2] = np.maximum(0.0, v_src)
                    phi[pos + 3] = np.maximum(0.0, v_src - 0.25)
                    phi[pos + 4] = np.maximum(0.0, v_src - 0.6)
                    pos += 5

                pred_hat = w_arr @ phi
                dq_vec = float(gain) * pred_hat if residual_mode else (pred_hat - q_da_vec)
                q_des = np.where(np.abs(dq_vec) <= db_kwh, q_da_vec, q_da_vec + dq_vec)
                c_v, d_v = project_batch_feasible(
                    np.maximum(0.0, -q_des), np.maximum(0.0, q_des), e_now, used_day, phys
                )
                e_now = e_now + phys.eta_c * c_v - d_v / phys.eta_d
                used_day = used_day + d_v
                c_out_t[t] = c_v
                d_out_t[t] = d_v

        # 将时间主序动作写回调用方矩阵（也在计时内，彻底不留隐藏开销）
        c_real_m[s0:s1] = c_out_t.T
        d_real_m[s0:s1] = d_out_t.T
        decision_wall_s += time.perf_counter() - t_dec0
    return c_real_m, d_real_m, decision_wall_s


def _tail_cvar_sorted(sorted_vals: np.ndarray, tail_ratio: float) -> tuple[float, int]:
    """按下侧尾部比例 ``tail_ratio`` 取排序后最差 ``k = max(1, ceil(n*tail_ratio))`` 个样本均值。"""
    n = sorted_vals.size
    k = min(n, max(1, int(math.ceil(n * tail_ratio - 1e-12))))
    return float(np.mean(sorted_vals[:k])), k


def compute_mc_risk_metrics(daily_net: np.ndarray) -> dict[str, float | int]:
    """计算基于独立路径的蒙特卡洛收益、置信区间、尾部 CVaR 与最大回撤指标。

    统计口径（严格避免同路径内自相关造成伪重复样本伪精度）：
    - 均值、标准误与 95% Student-t 置信区间均在 ``N`` 条独立路径的“路径日均收益”序列上计算；
    - 路径级 CVaR95 / CVaR99 / CVaR99.9 分别为最差 ``ceil(0.05N)`` / ``ceil(0.01N)`` /
      ``ceil(0.001N)`` 条路径（至少 1 条）路径日均收益的均值；
    - 同时补充全部 ``N×days`` 个模拟日的混合分布日度 P5/P1、日度 CVaR95/CVaR99、负收益日占比、
      偏度与超额峰度（偏度与峰度仅作分布形态描述，不用于独立样本置信区间）。
    """
    arr = np.asarray(daily_net, dtype=np.float64)
    if arr.ndim != 2 or arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError("daily_net 必须为非空二维数组 (n_paths, days)")
    if not np.all(np.isfinite(arr)):
        raise ValueError("daily_net 包含非有限数值")
    n_paths, days = arr.shape
    pm = arr.mean(axis=1)
    pm_sorted = np.sort(pm)
    mean_pm = float(np.mean(pm))
    std_pm = float(np.std(pm, ddof=1)) if n_paths > 1 else 0.0
    se_pm = std_pm / math.sqrt(n_paths) if n_paths > 1 else 0.0
    tcrit = float(scipy_stats.t.ppf(0.975, df=n_paths - 1)) if n_paths > 1 else float("inf")
    cvar95, k95 = _tail_cvar_sorted(pm_sorted, 0.05)
    cvar99, k99 = _tail_cvar_sorted(pm_sorted, 0.01)
    cvar999, k999 = _tail_cvar_sorted(pm_sorted, 0.001)

    flat = arr.ravel()
    flat_sorted = np.sort(flat)
    day_cvar95, _ = _tail_cvar_sorted(flat_sorted, 0.05)
    day_cvar99, _ = _tail_cvar_sorted(flat_sorted, 0.01)

    cum = np.concatenate([np.zeros((n_paths, 1), dtype=np.float64), np.cumsum(arr, axis=1)], axis=1)
    run_max = np.maximum.accumulate(cum, axis=1)
    max_dd = np.max(run_max - cum, axis=1)

    return {
        "n_paths": int(n_paths),
        "days_per_path": int(days),
        "n_simulated_days": int(n_paths * days),
        "path_mean_daily_yuan": mean_pm,
        "path_std_daily_yuan": std_pm,
        "path_se_daily_yuan": float(se_pm),
        "path_ci95_low_yuan": float(mean_pm - tcrit * se_pm),
        "path_ci95_high_yuan": float(mean_pm + tcrit * se_pm),
        "path_ci95_half_width_yuan": float(tcrit * se_pm),
        "path_median_daily_yuan": float(np.median(pm)),
        "path_p05_daily_yuan": float(np.quantile(pm, 0.05)),
        "path_p01_daily_yuan": float(np.quantile(pm, 0.01)),
        "path_cvar95_daily_yuan": float(cvar95),
        "path_cvar95_tail_paths": int(k95),
        "path_cvar99_daily_yuan": float(cvar99),
        "path_cvar99_tail_paths": int(k99),
        "path_cvar999_daily_yuan": float(cvar999),
        "path_cvar999_tail_paths": int(k999),
        "day_mean_yuan": float(np.mean(flat)),
        "day_std_yuan": float(np.std(flat, ddof=1)) if flat.size > 1 else 0.0,
        "day_p05_yuan": float(np.quantile(flat, 0.05)),
        "day_p01_yuan": float(np.quantile(flat, 0.01)),
        "day_cvar95_yuan": float(day_cvar95),
        "day_cvar99_yuan": float(day_cvar99),
        "day_negative_share_pct": float(np.mean(flat < 0.0) * 100.0),
        "day_skewness": float(scipy_stats.skew(flat, bias=False)) if flat.size > 2 else 0.0,
        "day_excess_kurtosis": float(scipy_stats.kurtosis(flat, fisher=True, bias=False)) if flat.size > 3 else 0.0,
        "max_drawdown_mean_yuan": float(np.mean(max_dd)),
        "max_drawdown_p95_yuan": float(np.quantile(max_dd, 0.95)),
        "max_drawdown_p99_yuan": float(np.quantile(max_dd, 0.99)),
        "max_drawdown_max_yuan": float(np.max(max_dd)),
    }


def _one_sample_stats(x: np.ndarray, name: str) -> dict[str, Any]:
    """对配对差数组做单样本 t 检验、Student-t 置信区间与精确二项符号检验。"""
    arr = np.asarray(x, dtype=np.float64).ravel()
    n = arr.size
    mean_x = float(np.mean(arr))
    std_x = float(np.std(arr, ddof=1)) if n > 1 else 0.0
    se_x = std_x / math.sqrt(n) if n > 1 else 0.0
    tcrit = float(scipy_stats.t.ppf(0.975, df=n - 1)) if n > 1 else float("inf")
    if se_x > 1e-15:
        t_stat = mean_x / se_x
    else:
        t_stat = 0.0 if abs(mean_x) < 1e-12 else math.copysign(1e12, mean_x)
    p_t = float(2.0 * scipy_stats.t.sf(abs(t_stat), df=n - 1))
    n_pos = int(np.sum(arr > 1e-9))
    sign_p = float(scipy_stats.binomtest(n_pos, n, p=0.5, alternative="two-sided").pvalue) if n > 0 else 1.0
    if np.all(np.abs(arr) < 1e-9):
        wilcoxon_p = 1.0
    else:
        try:
            wilcoxon_p = float(scipy_stats.wilcoxon(arr, zero_method="wilcox").pvalue)
        except ValueError:
            wilcoxon_p = float("nan")
    return {
        "name": name,
        "n_pairs": int(n),
        "mean_diff_yuan": mean_x,
        "se_diff_yuan": float(se_x),
        "ci95_low_yuan": float(mean_x - tcrit * se_x),
        "ci95_high_yuan": float(mean_x + tcrit * se_x),
        "t_stat": float(t_stat),
        "p_value_t": p_t,
        "win_rate_vs_baseline_pct": float(np.mean(arr > 0.0) * 100.0),
        "sign_test_p_value": sign_p,
        "wilcoxon_p_value": wilcoxon_p,
    }


def paired_strategy_comparison(
    daily_a: np.ndarray,
    daily_b: np.ndarray,
    *,
    label_a: str,
    label_b: str,
) -> dict[str, Any]:
    """比较策略 A 相对基线 B 的逐路径日均收益配对差（``mean_a - mean_b``）及统计显著性。"""
    a = np.asarray(daily_a, dtype=np.float64)
    b = np.asarray(daily_b, dtype=np.float64)
    if a.shape != b.shape or a.ndim != 2:
        raise ValueError("配对比较要求两个策略的 daily_net 形状一致且为二维矩阵")
    out = _one_sample_stats(a.mean(axis=1) - b.mean(axis=1), f"{label_a} − {label_b}")
    out["mean_a_yuan"] = float(np.mean(a.mean(axis=1)))
    out["mean_b_yuan"] = float(np.mean(b.mean(axis=1)))
    out["label_a"] = label_a
    out["label_b"] = label_b
    return out


def factorial_2x2_analysis(
    *,
    d_a0_b0: np.ndarray,
    d_a1_b0: np.ndarray,
    d_a0_b1: np.ndarray,
    d_a1_b1: np.ndarray,
) -> dict[str, Any]:
    r"""2×2 因子消融实验：分解“日前功率预留”与“日内滚动 LP-MPC”的主效应及交互协同效应。

    因子定义：
    - 因子 A（日前申报功率预留）：``A0`` 非预留（100% 功率申报），``A1`` 预留 10%（90% 功率申报）；
    - 因子 B（日内滚动控制）：``B0`` 被动执行日前计划，``B1`` AR(1) 滚动 LP-MPC。
    交互效应定义为超可加差分（双差分 DID 形式）：
        ``I = (m_A1_B1 − m_A0_B1) − (m_A1_B0 − m_A0_B0)``
    ``I > 0`` 表示两者结合产生了超出各自独立效应之和的协同增益。所有效应均在独立路径配对差序列上计算。
    """
    m00 = np.asarray(d_a0_b0, dtype=np.float64).mean(axis=1)
    m10 = np.asarray(d_a1_b0, dtype=np.float64).mean(axis=1)
    m01 = np.asarray(d_a0_b1, dtype=np.float64).mean(axis=1)
    m11 = np.asarray(d_a1_b1, dtype=np.float64).mean(axis=1)
    if not (m00.shape == m10.shape == m01.shape == m11.shape):
        raise ValueError("2×2 因子实验四个单元必须包含相同数量的配对路径")

    eff_a_given_b0 = _one_sample_stats(m10 - m00, "A 预留功率简单效应 | B0 被动")
    eff_a_given_b1 = _one_sample_stats(m11 - m01, "A 预留功率简单效应 | B1 滚动MPC")
    eff_b_given_a0 = _one_sample_stats(m01 - m00, "B 日内MPC简单效应 | A0 非预留")
    eff_b_given_a1 = _one_sample_stats(m11 - m10, "B 日内MPC简单效应 | A1 预留10%")
    eff_a_main = _one_sample_stats(0.5 * ((m10 - m00) + (m11 - m01)), "A 预留功率平均主效应")
    eff_b_main = _one_sample_stats(0.5 * ((m01 - m00) + (m11 - m10)), "B 日内MPC平均主效应")
    interaction = _one_sample_stats((m11 - m01) - (m10 - m00), "A×B 交互协同效应（超可加差分）")
    return {
        "cell_means_yuan": {
            "A0_B0_非预留被动": float(np.mean(m00)),
            "A1_B0_预留被动": float(np.mean(m10)),
            "A0_B1_非预留MPC": float(np.mean(m01)),
            "A1_B1_预留MPC": float(np.mean(m11)),
        },
        "effect_A_given_B0": eff_a_given_b0,
        "effect_A_given_B1": eff_a_given_b1,
        "effect_B_given_A0": eff_b_given_a0,
        "effect_B_given_A1": eff_b_given_a1,
        "effect_A_main": eff_a_main,
        "effect_B_main": eff_b_main,
        "interaction_AB": interaction,
    }


def build_pwl_policy_from_arrays(
    weights: list[float] | np.ndarray,
    *,
    gain: float,
    deadband_ratio: float,
    residual_mode: bool = True,
) -> PWLADPPolicy:
    """从冻结权重数组重建可直接传给 ``run_causal_rollout`` 的 ``PWLADPPolicy`` 实例。

    注意：``PWLADPPolicy.weights`` 存储未乘 ``p_slot_e`` 的原始权重（``weights_list(phys)`` 内部乘功率）。
    """
    w_arr = np.asarray(weights, dtype=np.float64).ravel()
    if w_arr.size != PWLADPPolicy.N_FEATURES:
        raise ValueError(f"PWL 权重维度必须为 {PWLADPPolicy.N_FEATURES}，实际为 {w_arr.size}")
    pol = PWLADPPolicy(ridge_alpha=1.0, residual_mode=bool(residual_mode))
    pol.weights = w_arr.copy()
    pol.gain = float(gain)
    pol.deadband_ratio = float(deadband_ratio)
    return pol


def _lp_rollout_task(payload: tuple[Any, ...]) -> dict[str, Any]:
    """进程池 worker：单条路径调用原版 ``run_causal_rollout`` 并返回精简结果。"""
    (
        report_key,
        path_idx,
        config,
        p_da_row,
        p_rt_row,
        p_hat_row,
        c_da_row,
        d_da_row,
        exec_strategy,
        p,
        pwl_policy,
        days,
        base_seed,
    ) = payload
    data = PriceProcessData(
        p_da=p_da_row, p_rt=p_rt_row, p_da_hat=p_hat_row, seed=int(base_seed) + path_idx, days=int(days)
    )
    res = run_causal_rollout(
        config,
        data,
        strategy=exec_strategy,
        c_da=c_da_row,
        d_da=d_da_row,
        cfg=p,
        pwl_policy=pwl_policy,
        base_seed=int(base_seed),
        return_detail=False,
    )
    s = res["summary"]
    return {
        "report_key": report_key,
        "path_idx": int(path_idx),
        "daily_net": np.asarray(res["daily_net"], dtype=np.float64),
        "penalty_yuan": float(s["penalty_yuan"]),
        "decision_wall_s": float(s["decision_wall_s"]),
        "mean_daily_efc": float(s["mean_daily_efc"]),
        "max_soc_violation_kwh": float(s["max_soc_violation_kwh"]),
        "max_power_violation_kwh": float(s["max_power_violation_kwh"]),
        "max_daily_budget_violation_kwh": float(s["max_daily_budget_violation_kwh"]),
        "simultaneous_cd_kwh": float(s["simultaneous_cd_kwh"]),
        "soc_recursion_residual_kwh": float(s["soc_recursion_residual_kwh"]),
        "settlement_identity_residual_yuan": float(s["settlement_identity_residual_yuan"]),
    }


def _pack_serial_summaries(results: list[dict[str, Any]], days: int) -> dict[str, Any]:
    """把按路径索引排列的 ``_lp_rollout_task`` 结果汇总为统计与物理审计字典。"""
    results_sorted = sorted(results, key=lambda r: r["path_idx"])
    daily_mat = np.vstack([r["daily_net"] for r in results_sorted])
    risk = compute_mc_risk_metrics(daily_mat)
    dec_times = np.array([r["decision_wall_s"] for r in results_sorted], dtype=np.float64)
    pen_per_day = np.array([r["penalty_yuan"] / days for r in results_sorted], dtype=np.float64)
    efc = np.array([r["mean_daily_efc"] for r in results_sorted], dtype=np.float64)
    phys_max = max(
        max(
            r["max_soc_violation_kwh"],
            r["max_power_violation_kwh"],
            r["max_daily_budget_violation_kwh"],
            r["simultaneous_cd_kwh"],
            r["soc_recursion_residual_kwh"],
        )
        for r in results_sorted
    )
    settle_max = max(r["settlement_identity_residual_yuan"] for r in results_sorted)
    return {
        "risk": risk,
        "daily_net_paths": daily_mat.mean(axis=1).tolist(),
        "penalty_per_day_mean_yuan": float(np.mean(pen_per_day)),
        "mean_daily_efc": float(np.mean(efc)),
        "decision_wall_s_total": float(np.sum(dec_times)),
        "ms_per_day_decision": float(np.mean(dec_times) / days * 1000.0),
        "max_physical_residual": float(phys_max),
        "settlement_identity_max_residual_yuan": float(settle_max),
        "daily_net_matrix_for_internal": daily_mat,  # 内部配对用，最终写 JSON 前剔除
    }


def _zero_lp_physics_audit(
    c_real: np.ndarray,
    d_real: np.ndarray,
    phys: BatteryPhysics,
    spd: int,
    identity_res: float,
) -> dict[str, float]:
    """对批量模拟输出独立重积分验证能量守恒、SOC 边界、功率、日放电预算与互斥约束。"""
    b_size, n_steps = c_real.shape
    e_cur = np.full(b_size, phys.s_init, dtype=np.float64)
    max_soc_viol = 0.0
    max_pow_viol = 0.0
    max_day_viol = 0.0
    max_simul = 0.0
    for t in range(n_steps):
        e_cur = e_cur + phys.eta_c * c_real[:, t] - d_real[:, t] / phys.eta_d
        max_soc_viol = max(max_soc_viol, float(np.max(np.maximum(0.0, phys.e_min - e_cur))), float(np.max(np.maximum(0.0, e_cur - phys.e_max))))
        max_pow_viol = max(max_pow_viol, float(np.max(np.maximum(0.0, c_real[:, t] - phys.p_slot_e))), float(np.max(np.maximum(0.0, d_real[:, t] - phys.p_slot_e))))
        max_simul = max(max_simul, float(np.max(np.minimum(np.maximum(0.0, c_real[:, t]), np.maximum(0.0, d_real[:, t])))))
        if (t + 1) % spd == 0 or t == n_steps - 1:
            day_s = (t // spd) * spd
            max_day_viol = max(max_day_viol, float(np.max(np.maximum(0.0, np.sum(d_real[:, day_s : t + 1], axis=1) - phys.daily_dis_budget))))
    max_viol = max(max_soc_viol, max_pow_viol, max_day_viol, max_simul)
    return {
        "max_soc_violation_kwh": max_soc_viol,
        "max_power_violation_kwh": max_pow_viol,
        "max_daily_budget_violation_kwh": max_day_viol,
        "simultaneous_cd_max_kwh": max_simul,
        "max_physical_violation": max_viol,
        "settlement_identity_residual_yuan": identity_res,
    }


def _peak_rss_mb() -> float:
    """读取当前进程峰值常驻内存（MB），兼容 Linux（ru_maxrss 为 KB）与 macOS（为 Bytes）。"""
    try:
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return float(rss / (1024.0 * 1024.0) if platform.system() == "Darwin" else rss / 1024.0)
    except Exception:
        return float("nan")


def run_massive_mc_study(
    config: SimulationConfig,
    *,
    pwl_weights: list[float] | tuple[float, ...],
    pwl_gain: float = 1.5,
    pwl_deadband_ratio: float = 0.08,
    pwl_residual_mode: bool = True,
    pwl_reference_daily_mean_yuan: float | None = None,
    passive_reference_daily_mean_yuan: float | None = None,
    mc_cfg: MassiveMCConfig | None = None,
    progress_cb: Any | None = None,
) -> dict[str, Any]:
    """执行完整的大规模蒙特卡洛、2×2 消融、波动率压力阶梯与吞吐基准研究并返回可序列化字典。

    全部收益与风险数字均为真实模拟输出；离线数据准备（价格序列与日前 LP 计划）耗时单独记录，
    在线决策纯耗时单独计时。传入的冻结 PWL 权重来自主基准训练（与测试路径种子隔离）。
    """
    mc = mc_cfg or MassiveMCConfig()
    mc.validate()
    p = CausalMarketConfig(dt_hours=1.0)
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    from dataclasses import replace

    phys_hr = (
        replace(phys, power_kw=phys.power_kw * (1.0 - mc.hr_reserve_ratio))
        if mc.hr_reserve_ratio > 0.0
        else phys
    )
    spd = p.steps_per_day

    def log(msg: str) -> None:
        if progress_cb is not None:
            progress_cb(msg)
        else:
            print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)

    t_all0 = time.perf_counter()
    out: dict[str, Any] = {
        "benchmark_version": MASSIVE_MC_VERSION,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "command": "python scripts/run_massive_mc_study.py",
        "price_source_note": MASSIVE_DATA_SOURCE_NOTE,
        "config_args": asdict(mc),
        "runtime_info": {
            "python_version": platform.python_version(),
            "scipy_version": scipy.__version__,
            "cpu_count_logical": os.cpu_count(),
            "platform_system": platform.system(),
            "platform_machine": platform.machine(),
        },
        "seed_isolation": {
            "main_test_seed_range": list(mc.main_test_seed_bounds()),
            "stress_seed_first_scale": int(mc.stress_seed_for_scale(0)),
            "ranges_disjoint": bool(
                mc.stress_seed_for_scale(0) > mc.main_test_seed_bounds()[1]
            ),
            "note": "冻结 PWL 权重训练种子为主基准 seed+5000 体系（不在主测试种子区间内）；压力测试使用 stress_seed_offset 大偏移种子区间",
        },
    }

    # ---------- 1. 主测试全量价格矩阵与非预留/预留日前计划 ----------
    log(f"步骤 1/5：生成 {mc.n_paths_full:,} 条独立主测试价格路径（种子 {mc.main_test_seed_bounds()[0]}..{mc.main_test_seed_bounds()[1]}）")
    t0 = time.perf_counter()
    test_seed0 = mc.main_test_seed_bounds()[0]
    p_da_m, p_rt_m, p_hat_m = generate_price_matrices(
        n_paths=mc.n_paths_full,
        days=mc.days_per_path,
        seed=test_seed0,
        volatility_tiers=mc.volatility_tiers,
        cfg=p,
    )
    price_gen_s = time.perf_counter() - t0
    log(f"价格矩阵生成完成：{price_gen_s:.2f}s；并行计算非预留日前计划 LP（原版 build_da_plan_from_forecast）")
    c_da_m, d_da_m, da_wall_base = build_da_matrices_parallel(
        phys, p_hat_m, n_workers=mc.n_workers, chunk_size=mc.da_chunk_size
    )
    log(f"非预留日前计划完成：{da_wall_base:.2f}s；并行计算预留 {mc.hr_reserve_ratio*100:.0f}% 功率日前计划 LP")
    c_hr_m, d_hr_m, da_wall_hr = build_da_matrices_parallel(
        phys_hr, p_hat_m, n_workers=mc.n_workers, chunk_size=mc.da_chunk_size
    )
    log(f"预留日前计划完成：{da_wall_hr:.2f}s；开始全量 {mc.n_paths_full:,} 条零 LP 策略向量化模拟")

    # ---------- 2. 全量零 LP 策略模拟（分块纯决策计时） ----------
    full_keys = ["passive_da", "passive_da_hr10", "pwl_adp_fast"]
    w_inline = tuple(float(v) * phys.p_slot_e for v in pwl_weights)
    full_daily_map: dict[str, np.ndarray] = {}
    full_results: dict[str, Any] = {}
    for key in full_keys:
        use_hr = key == "passive_da_hr10"
        exec_key = "pwl_adp_fast" if key == "pwl_adp_fast" else "passive_da"
        ck_use, dk_use = (c_hr_m, d_hr_m) if use_hr else (c_da_m, d_da_m)
        c_real, d_real, dec_s = simulate_zero_lp_batch(
            p_da_m=p_da_m,
            p_rt_m=p_rt_m,
            c_da_m=ck_use,
            d_da_m=dk_use,
            phys=phys,
            cfg=p,
            strategy=exec_key,
            w_inline=w_inline if exec_key == "pwl_adp_fast" else None,
            gain=pwl_gain,
            deadband_ratio=pwl_deadband_ratio,
            residual_mode=pwl_residual_mode,
            chunk_size=mc.batch_chunk_size,
        )
        st_settle = settle_batch_matrices(
            c_da=ck_use, d_da=dk_use, c_real=c_real, d_real=d_real, p_da=p_da_m, p_rt=p_rt_m, cfg=p, capacity_kwh=phys.capacity_kwh
        )
        daily_net = st_settle["daily_net"]
        risk = compute_mc_risk_metrics(daily_net)
        audit = _zero_lp_physics_audit(c_real, d_real, phys, spd, float(st_settle["identity_residual_yuan"]))
        full_daily_map[key] = daily_net
        full_results[key] = {
            "label": FULL_ZERO_LP_LABELS[key],
            "execution_scope": "full_all_paths_measured",
            "risk": risk,
            "penalty_per_day_mean_yuan": float(st_settle["penalty_mean_per_day_yuan"]),
            "mean_daily_efc": float(st_settle["mean_daily_efc"]),
            "decision_wall_s_total": float(dec_s),
            "ms_per_day_decision": float(dec_s * 1000.0 / (mc.n_paths_full * mc.days_per_path)),
            "physics_audit": audit,
        }
        log(
            f"全量策略 {key} 完成：日均={risk['path_mean_daily_yuan']:.4f} 元/日，"
            f"SE={risk['path_se_daily_yuan']:.4f}，纯决策总耗时={dec_s:.4f}s"
        )

    # 前 8 条嵌套子集与冻结主基准的一致性核验（必须 < 1e-9）
    first8_passive_mean = float(np.mean(full_daily_map["passive_da"][:8]))
    first8_pwl_mean = float(np.mean(full_daily_map["pwl_adp_fast"][:8]))
    ref_checks = {
        "first8_passive_mean_yuan": first8_passive_mean,
        "first8_pwl_mean_yuan": first8_pwl_mean,
        "passive_abs_diff_vs_frozen": (
            abs(first8_passive_mean - passive_reference_daily_mean_yuan)
            if passive_reference_daily_mean_yuan is not None else None
        ),
        "pwl_abs_diff_vs_frozen": (
            abs(first8_pwl_mean - pwl_reference_daily_mean_yuan)
            if pwl_reference_daily_mean_yuan is not None else None
        ),
    }
    log(f"前 8 条与冻结基准一致性核验：{ref_checks}")

    full_pairwise = [
        paired_strategy_comparison(
            full_daily_map["pwl_adp_fast"], full_daily_map["passive_da"],
            label_a="PWL-ADP 残差蒸馏策略", label_b="非预留被动基线",
        ),
        paired_strategy_comparison(
            full_daily_map["passive_da_hr10"], full_daily_map["passive_da"],
            label_a="预留10%功率被动执行", label_b="非预留被动基线",
        ),
        paired_strategy_comparison(
            full_daily_map["passive_da_hr10"], full_daily_map["pwl_adp_fast"],
            label_a="预留10%功率被动执行", label_b="PWL-ADP 残差蒸馏策略",
        ),
    ]
    out["full_mc"] = {
        "n_paths": int(mc.n_paths_full),
        "days_per_path": int(mc.days_per_path),
        "n_simulated_days_total": int(mc.n_paths_full * mc.days_per_path),
        "strategies": full_results,
        "pairwise_comparisons": full_pairwise,
        "frozen_benchmark_prefix_check": ref_checks,
        "sample_size_vs_n8": int(mc.n_paths_full // 8),
        "se_shrink_factor_theoretical_vs_n8": float(math.sqrt(mc.n_paths_full / 8.0)),
        "price_generation_wall_s": float(price_gen_s),
        "da_lp_base_wall_s": float(da_wall_base),
        "da_lp_hr_wall_s": float(da_wall_hr),
    }

    # ---------- 3. N_sub 子集全 LP 策略真跑（原版 run_causal_rollout） ----------
    n_sub = int(mc.n_subset_lp)
    log(f"步骤 2/5：在 N_sub={n_sub} 条嵌套子集路径上真跑原版 LP-MPC 与完美日内上界（进程数 {mc.n_workers}）")
    pwl_pol = build_pwl_policy_from_arrays(
        pwl_weights, gain=pwl_gain, deadband_ratio=pwl_deadband_ratio, residual_mode=pwl_residual_mode
    )
    subset_specs = [
        ("passive_da", "passive_da", False, None),
        ("passive_da_hr10", "passive_da", True, None),
        ("lp_mpc_ar1", "lp_mpc_ar1", False, None),
        ("headroom_ar1_mpc", "headroom_ar1_mpc", True, None),
        ("pwl_adp_fast", "pwl_adp_fast", False, pwl_pol),
        ("perfect_oracle", "perfect_oracle", False, None),
    ]
    tasks: list[tuple[Any, ...]] = []
    for rep_key, exec_strat, use_hr, pol_obj in subset_specs:
        ck_use, dk_use = (c_hr_m, d_hr_m) if use_hr else (c_da_m, d_da_m)
        for i in range(n_sub):
            tasks.append((
                rep_key, i, config,
                p_da_m[i], p_rt_m[i], p_hat_m[i],
                ck_use[i], dk_use[i],
                exec_strat, p, pol_obj, mc.days_per_path, test_seed0,
            ))
    t_sub0 = time.perf_counter()
    if mc.n_workers > 1:
        with ProcessPoolExecutor(max_workers=mc.n_workers) as pool:
            raw_sub_results = list(pool.map(_lp_rollout_task, tasks, chunksize=4))
    else:
        raw_sub_results = [_lp_rollout_task(t) for t in tasks]
    subset_wall_s = time.perf_counter() - t_sub0

    by_key: dict[str, list[dict[str, Any]]] = {spec[0]: [] for spec in subset_specs}
    for r in raw_sub_results:
        by_key[r["report_key"]].append(r)
    sub_summaries = {k: _pack_serial_summaries(v, mc.days_per_path) for k, v in by_key.items()}
    sub_daily_map = {k: np.asarray(v["daily_net_matrix_for_internal"], dtype=np.float64) for k, v in sub_summaries.items()}

    # 用串行 PWL 子集核验向量化 PWL 在同一路径上的收益一致性
    c_vec_sub, d_vec_sub, pwl_vec_dec_128 = simulate_zero_lp_batch(
        p_da_m=p_da_m[:n_sub], p_rt_m=p_rt_m[:n_sub], c_da_m=c_da_m[:n_sub], d_da_m=d_da_m[:n_sub],
        phys=phys, cfg=p, strategy="pwl_adp_fast", w_inline=w_inline,
        gain=pwl_gain, deadband_ratio=pwl_deadband_ratio, residual_mode=pwl_residual_mode,
        chunk_size=mc.batch_chunk_size,
    )
    st_vec_sub = settle_batch_matrices(
        c_da=c_da_m[:n_sub], d_da=d_da_m[:n_sub], c_real=c_vec_sub, d_real=d_vec_sub,
        p_da=p_da_m[:n_sub], p_rt=p_rt_m[:n_sub], cfg=p, capacity_kwh=phys.capacity_kwh,
    )
    pwl_serial_vs_vec_max_diff = float(np.max(np.abs(st_vec_sub["daily_net"] - sub_daily_map["pwl_adp_fast"])))

    # 同批 N_sub 内存路径上被动向量化纯决策耗时（直接同路径数对比）
    _, _, pass_vec_dec_128 = simulate_zero_lp_batch(
        p_da_m=p_da_m[:n_sub], p_rt_m=p_rt_m[:n_sub], c_da_m=c_da_m[:n_sub], d_da_m=d_da_m[:n_sub],
        phys=phys, cfg=p, strategy="passive_da", chunk_size=mc.batch_chunk_size,
    )
    # 多次重复测量消除计时量化噪声，取最小稳定纯决策耗时作为吞吐基准值
    rep_pass_times, rep_pwl_times = [], []
    for _ in range(5):
        _, _, t_pass = simulate_zero_lp_batch(
            p_da_m=p_da_m[:n_sub], p_rt_m=p_rt_m[:n_sub], c_da_m=c_da_m[:n_sub], d_da_m=d_da_m[:n_sub],
            phys=phys, cfg=p, strategy="passive_da", chunk_size=mc.batch_chunk_size,
        )
        _, _, t_pwl = simulate_zero_lp_batch(
            p_da_m=p_da_m[:n_sub], p_rt_m=p_rt_m[:n_sub], c_da_m=c_da_m[:n_sub], d_da_m=d_da_m[:n_sub],
            phys=phys, cfg=p, strategy="pwl_adp_fast", w_inline=w_inline,
            gain=pwl_gain, deadband_ratio=pwl_deadband_ratio, residual_mode=pwl_residual_mode,
            chunk_size=mc.batch_chunk_size,
        )
        rep_pass_times.append(t_pass)
        rep_pwl_times.append(t_pwl)
    pass_vec_best_128 = min(rep_pass_times)
    pwl_vec_best_128 = min(rep_pwl_times)

    sub_strategies_json: dict[str, Any] = {}
    for key, _, _, _ in subset_specs:
        item = dict(sub_summaries[key])
        item.pop("daily_net_matrix_for_internal", None)
        item["label"] = SUBSET_LABELS[key]
        item["execution_scope"] = f"subset_n{n_sub}_serial_measured"
        sub_strategies_json[key] = item
        log(
            f"子集策略 {key}（n={n_sub}）完成：日均={item['risk']['path_mean_daily_yuan']:.4f}，"
            f"SE={item['risk']['path_se_daily_yuan']:.4f}，累计纯决策={item['decision_wall_s_total']:.2f}s"
        )

    pair_specs = [
        ("lp_mpc_ar1", "passive_da"),
        ("headroom_ar1_mpc", "passive_da"),
        ("headroom_ar1_mpc", "lp_mpc_ar1"),
        ("pwl_adp_fast", "passive_da"),
    ]
    subset_pairs_nsub = [
        paired_strategy_comparison(sub_daily_map[a], sub_daily_map[b], label_a=SUBSET_LABELS[a], label_b=SUBSET_LABELS[b])
        for a, b in pair_specs
    ]
    subset_pairs_n8 = [
        paired_strategy_comparison(sub_daily_map[a][:8], sub_daily_map[b][:8], label_a=SUBSET_LABELS[a] + "(前8条)", label_b=SUBSET_LABELS[b] + "(前8条)")
        for a, b in pair_specs
    ]

    first8_sub = {
        key: {
            "mean_daily_yuan": float(np.mean(sub_daily_map[key][:8])),
            "penalty_per_day_yuan": float(np.mean([
                r["penalty_yuan"] / mc.days_per_path for r in by_key[key] if r["path_idx"] < 8
            ])),
        }
        for key, _, _, _ in subset_specs
    }
    out["subset_lp"] = {
        "n_paths": int(n_sub),
        "days_per_path": int(mc.days_per_path),
        "is_nested_prefix_of_full": True,
        "total_parallel_wall_s": float(subset_wall_s),
        "strategies": sub_strategies_json,
        "first8_subset_means": first8_sub,
        "pairwise_at_nsub": subset_pairs_nsub,
        "pairwise_at_n8_prefix": subset_pairs_n8,
        "pwl_serial_vs_vectorized_max_daily_diff_yuan": pwl_serial_vs_vec_max_diff,
    }

    # ---------- 4. 2×2 因子消融（n=8 前缀 vs N_sub 子集） ----------
    log("步骤 3/5：计算 2×2 因子消融（n=8 vs N_sub）交互协同效应与置信区间")
    fact_nsub = factorial_2x2_analysis(
        d_a0_b0=sub_daily_map["passive_da"],
        d_a1_b0=sub_daily_map["passive_da_hr10"],
        d_a0_b1=sub_daily_map["lp_mpc_ar1"],
        d_a1_b1=sub_daily_map["headroom_ar1_mpc"],
    )
    fact_n8 = factorial_2x2_analysis(
        d_a0_b0=sub_daily_map["passive_da"][:8],
        d_a1_b0=sub_daily_map["passive_da_hr10"][:8],
        d_a0_b1=sub_daily_map["lp_mpc_ar1"][:8],
        d_a1_b1=sub_daily_map["headroom_ar1_mpc"][:8],
    )
    # 被动主效应可在全量 N=20,000 上精确配对（非预留被动 vs 预留被动）
    passive_hr_full_effect = paired_strategy_comparison(
        full_daily_map["passive_da_hr10"], full_daily_map["passive_da"],
        label_a="预留10%被动（全量）", label_b="非预留被动（全量）",
    )
    out["factorial_2x2"] = {
        "at_n8_prefix": fact_n8,
        "at_nsub": fact_nsub,
        "passive_reserve_main_effect_at_full_n": passive_hr_full_effect,
    }

    # ---------- 5. 波动率压力阶梯（全量零 LP + 每档子集 LP-MPC 真跑） ----------
    log(f"步骤 4/5：运行波动率压力阶梯（vol_scale={mc.stress_vol_scales}，每档全量 {mc.stress_paths_per_scale:,} 条）")
    stress_rows: list[dict[str, Any]] = []
    for sc_idx, scale in enumerate(mc.stress_vol_scales):
        s_seed = mc.stress_seed_for_scale(sc_idx)
        sp_da, sp_rt, sp_hat = generate_price_matrices(
            n_paths=mc.stress_paths_per_scale,
            days=mc.days_per_path,
            seed=s_seed,
            volatility_tiers=mc.volatility_tiers,
            vol_scale=float(scale),
            cfg=p,
        )
        sc_c_da, sc_d_da, sc_da_s = build_da_matrices_parallel(
            phys, sp_hat, n_workers=mc.n_workers, chunk_size=mc.da_chunk_size
        )
        row: dict[str, Any] = {
            "vol_scale": float(scale),
            "n_paths_full_zero_lp": int(mc.stress_paths_per_scale),
            "seed_start": int(s_seed),
            "da_wall_s": float(sc_da_s),
        }
        for key, exec_key in (("passive_da", "passive_da"), ("pwl_adp_fast", "pwl_adp_fast")):
            cr, dr, dec_s = simulate_zero_lp_batch(
                p_da_m=sp_da, p_rt_m=sp_rt, c_da_m=sc_c_da, d_da_m=sc_d_da, phys=phys, cfg=p,
                strategy=exec_key, w_inline=w_inline if exec_key == "pwl_adp_fast" else None,
                gain=pwl_gain, deadband_ratio=pwl_deadband_ratio, residual_mode=pwl_residual_mode,
                chunk_size=mc.batch_chunk_size,
            )
            st_s = settle_batch_matrices(c_da=sc_c_da, d_da=sc_d_da, c_real=cr, d_real=dr, p_da=sp_da, p_rt=sp_rt, cfg=p, capacity_kwh=phys.capacity_kwh)
            row[key] = {
                "risk": compute_mc_risk_metrics(st_s["daily_net"]),
                "penalty_per_day_mean_yuan": float(st_s["penalty_mean_per_day_yuan"]),
                "decision_wall_s": float(dec_s),
            }

        n_lp_sc = int(mc.stress_lp_paths_per_scale)
        if n_lp_sc > 0:
            sc_tasks: list[tuple[Any, ...]] = []
            for i in range(n_lp_sc):
                sc_tasks.append((
                    "lp_mpc_ar1_stress", i, config, sp_da[i], sp_rt[i], sp_hat[i], sc_c_da[i], sc_d_da[i],
                    "lp_mpc_ar1", p, None, mc.days_per_path, s_seed,
                ))
                sc_tasks.append((
                    "passive_da_stress", i, config, sp_da[i], sp_rt[i], sp_hat[i], sc_c_da[i], sc_d_da[i],
                    "passive_da", p, None, mc.days_per_path, s_seed,
                ))
            if mc.n_workers > 1:
                with ProcessPoolExecutor(max_workers=mc.n_workers) as pool:
                    sc_raw = list(pool.map(_lp_rollout_task, sc_tasks, chunksize=2))
            else:
                sc_raw = [_lp_rollout_task(t) for t in sc_tasks]
            lp_list = [r for r in sc_raw if r["report_key"] == "lp_mpc_ar1_stress"]
            pa_list = [r for r in sc_raw if r["report_key"] == "passive_da_stress"]
            lp_sum = _pack_serial_summaries(lp_list, mc.days_per_path)
            pa_sum = _pack_serial_summaries(pa_list, mc.days_per_path)
            lp_d = np.asarray(lp_sum["daily_net_matrix_for_internal"])
            pa_d = np.asarray(pa_sum["daily_net_matrix_for_internal"])
            pair_sc = paired_strategy_comparison(lp_d, pa_d, label_a="AR1-LP-MPC(子集)", label_b="非预留被动(同子集)")
            row["lp_mpc_ar1_subset"] = {
                "n_paths": int(n_lp_sc),
                "execution_scope": f"subset_{n_lp_sc}_paths_serial_measured",
                "risk": lp_sum["risk"],
                "penalty_per_day_mean_yuan": lp_sum["penalty_per_day_mean_yuan"],
                "decision_wall_s_total": lp_sum["decision_wall_s_total"],
                "paired_vs_passive_same_subset": pair_sc,
            }
            log(
                f"压力档 vol_scale={scale}x 完成：被动日均={row['passive_da']['risk']['path_mean_daily_yuan']:.2f}，"
                f"日度CVaR99={row['passive_da']['risk']['day_cvar99_yuan']:.2f}；子集LP日均={row['lp_mpc_ar1_subset']['risk']['path_mean_daily_yuan']:.2f} vs 同子集被动={pa_d.mean():.2f}"
            )
        stress_rows.append(row)
    out["stress_ladder"] = {
        "note": "vol_scale 放大原版生成器的 AR(1) 残差、晚高峰尖峰与午间深跌幅度（volatility 参数同比缩放），日前价格基准形状不变",
        "tiers_base": list(mc.volatility_tiers),
        "rows": stress_rows,
    }

    # ---------- 6. 吞吐性能基准与双口径加速比汇总 ----------
    log("步骤 5/5：汇总吞吐压测双口径加速比与物理/结算审计指标")
    lp_ar1_dec_total_128 = float(sub_strategies_json["lp_mpc_ar1"]["decision_wall_s_total"])
    hr_mpc_dec_total_128 = float(sub_strategies_json["headroom_ar1_mpc"]["decision_wall_s_total"])
    lp_ar1_s_per_path = lp_ar1_dec_total_128 / float(n_sub)
    hr_s_per_path = hr_mpc_dec_total_128 / float(n_sub)
    # 使用全量 20,000 首次实测值与 5 次重复最小值中的代表性实测值（报告主全量实测值 + 128 子集最小值）
    pwl_full_s = float(full_results["pwl_adp_fast"]["decision_wall_s_total"])
    pass_full_s = float(full_results["passive_da"]["decision_wall_s_total"])
    equiv_lp_full_s = lp_ar1_s_per_path * float(mc.n_paths_full)
    equiv_hr_full_s = hr_s_per_path * float(mc.n_paths_full)

    out["throughput"] = {
        "methodology_note": (
            "所有耗时均为本机 time.perf_counter() 实测的纯在线决策段耗时（不含日前计划预生成、价格生成与事后结算，"
            "与 run_causal_rollout 的 decision_wall_s 口径一致）。直接实测加速比在完全相同 N_sub 条内存路径上比较原版"
            "串行 LP 引擎纯决策累计耗时与向量化核纯决策耗时；等效同任务吞吐加速比的分子为按 N_sub 实测单路径 LP 决策"
            "时间线性外推跑满 N_full 条所需时间（未实跑数小时 LP），分母为 N_full 条向量化核的真实实测耗时。"
        ),
        "subset_direct_measured": {
            "n_paths": int(n_sub),
            "lp_ar1_serial_decision_wall_s_measured": lp_ar1_dec_total_128,
            "headroom_mpc_serial_decision_wall_s_measured": hr_mpc_dec_total_128,
            "pwl_vectorized_decision_wall_s_measured": float(pwl_vec_best_128),
            "passive_vectorized_decision_wall_s_measured": float(pass_vec_best_128),
            "direct_speedup_pwl_vs_lp_ar1": float(lp_ar1_dec_total_128 / pwl_vec_best_128) if pwl_vec_best_128 > 0 else float("inf"),
            "direct_speedup_passive_vs_lp_ar1": float(lp_ar1_dec_total_128 / pass_vec_best_128) if pass_vec_best_128 > 0 else float("inf"),
            "direct_speedup_pwl_vs_headroom_mpc": float(hr_mpc_dec_total_128 / pwl_vec_best_128) if pwl_vec_best_128 > 0 else float("inf"),
        },
        "full_scale_throughput": {
            "n_paths": int(mc.n_paths_full),
            "n_simulated_days": int(mc.n_paths_full * mc.days_per_path),
            "pwl_vectorized_full_measured_wall_s": pwl_full_s,
            "passive_vectorized_full_measured_wall_s": pass_full_s,
            "equiv_lp_ar1_serial_wall_s_extrapolated": float(equiv_lp_full_s),
            "equiv_lp_ar1_serial_hours_extrapolated": float(equiv_lp_full_s / 3600.0),
            "equiv_headroom_mpc_serial_hours_extrapolated": float(equiv_hr_full_s / 3600.0),
            "equiv_speedup_pwl_at_full_extrapolated_over_measured": float(equiv_lp_full_s / pwl_full_s) if pwl_full_s > 0 else float("inf"),
            "equiv_speedup_passive_at_full_extrapolated_over_measured": float(equiv_lp_full_s / pass_full_s) if pass_full_s > 0 else float("inf"),
        },
        "process_peak_rss_mb_at_end": _peak_rss_mb(),
    }

    # 全局物理与结算对账核验汇总
    max_phys_full = max(full_results[k]["physics_audit"]["max_physical_violation"] for k in full_keys)
    max_settle_full = max(full_results[k]["physics_audit"]["settlement_identity_residual_yuan"] for k in full_keys)
    max_phys_sub = max(sub_strategies_json[k]["max_physical_residual"] for k, _, _, _ in subset_specs)
    max_settle_sub = max(sub_strategies_json[k]["settlement_identity_max_residual_yuan"] for k, _, _, _ in subset_specs)
    out["global_audit"] = {
        "full_max_physical_violation": float(max_phys_full),
        "full_settlement_identity_max_residual_yuan": float(max_settle_full),
        "subset_max_physical_residual": float(max_phys_sub),
        "subset_settlement_identity_max_residual_yuan": float(max_settle_sub),
        "pwl_serial_vs_vectorized_max_daily_diff_yuan": pwl_serial_vs_vec_max_diff,
    }
    out["total_wall_s"] = float(time.perf_counter() - t_all0)
    log(f"全部大规模研究完成！总耗时 {out['total_wall_s']:.1f}s，全局审计：{out['global_audit']}")
    return out


__all__ = [
    "MASSIVE_MC_VERSION",
    "MASSIVE_DATA_SOURCE_NOTE",
    "MassiveMCConfig",
    "generate_price_matrices",
    "build_da_matrices_parallel",
    "project_batch_feasible",
    "settle_batch_matrices",
    "simulate_zero_lp_batch",
    "compute_mc_risk_metrics",
    "paired_strategy_comparison",
    "factorial_2x2_analysis",
    "build_pwl_policy_from_arrays",
    "run_massive_mc_study",
]
