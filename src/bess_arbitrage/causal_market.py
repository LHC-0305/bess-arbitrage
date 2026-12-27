r"""非预见性因果双结算交易与信息价值审计引擎（Causal Two-Settlement Market Engine）。
解决传统储能收益测算中最致命的方法论缺陷——**上帝视角（Perfect Foresight Bias，开天眼）**：
绝大多数回测把全天未来真实电价直接交给优化器求解，得出的收益隐含了“早上就知道晚上真实尖峰电价”
的未来函数。本模块把所有策略放进**严格因果信息集 F_t**（t 时刻只能使用 <= t 的已观测实时电价、
已公布的日前电价、已锁定的日前中标计划、当前真实 SOC 与剩余放电预算）中逐时推进：
1. **双阶段信息结构**：日前中标曲线 (c_da, d_da) 由 D-1 日前价格预测 P_DA_hat 制定并锁定；日前电价 P_DA
   公布后对 D 日整天已知（中国集中式现货惯例）；日内仅未来实时电价 P_RT(t+h) 未知。
2. **双结算与免考带宽考核**：日前成交按 P_DA 结算，实时执行与日前净电量之差按 P_RT 结算，超出免考带宽部分
   收取考核单价；结算采用独立双账户公式与三层账户等价式交叉对账（残差应 < 1e-9 元）。
3. **六类在线因果策略 + 一个联合自由申报完美预见全局上界**：
   - ``passive_da``：刚性执行日前中标计划（仅经物理安全盾保底）；
   - ``lp_mpc_da_only``：直接用日前价当未来实时价预测的滚动确定性 LP-MPC（对标行业朴素预测）；
   - ``lp_mpc_ar1``：用 AR(1) 残差自回归预测修正未来实时价的滚动确定性 LP-MPC（仍严格只用历史观测）；
   - ``headroom_ar1_mpc``：日前申报预留 ``da_headroom_reserve_ratio`` 功率裕度 + 日内 AR(1) 残差满功率 MPC（解锁实时尖峰功率上限）；
   - ``stochastic_cvar_mpc``：两阶段非预见随机场景树 + CVaR 风险厌恶滚动 LP（第一阶段动作全场景共享）；
   - ``pwl_adp_fast``：PWL-ADP（分段线性基函数）离线蒸馏策略，在线纯内联算术 + 解析安全盾，**绝不调用求解器**；
   - ``perfect_oracle``：事后已知全部真实 P_DA 与 P_RT 的**固定日前申报下完美日内执行** MILP 上界
     （在锁定的日前申报曲线下以 0-1 互斥 MILP 求全局最优充放，严格支配相同申报的所有因果策略，不可在线实现）。
4. **价格过程声明**：默认 ``generate_causal_price_process`` 生成的是**合成演示数据**（基于典型现货峰谷形态、
   AR(1) 实时偏差与随机稀疏尖峰参数），非任何电力交易中心实录出清价，也非真实统计误差拟合结果。

模型指标以实际运行输出为准；所有财务收益均为全投资税前口径下的日内现货净结算收益（未叠加所得税、
中长期年度财务费用与其他市场收益叠加）。
"""

from __future__ import annotations

import math
import time
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix

from . import spot_mpc as _spot_mpc
from .dispatch import _eliminate_simultaneous
from .exceptions import DispatchError
from .models import SimulationConfig

CAUSAL_MARKET_SOURCE_LABEL = (
    "数据来源：合成演示现货价格过程（典型峰谷形态 + AR(1) 实时偏差 + 随机尖峰，非交易中心实录出清价）｜"
    "严格非预见滚动执行，模型实测结果"
)

STRATEGY_LABELS: dict[str, str] = {
    "passive_da": "刚性日前申报执行（被动基线）",
    "lp_mpc_da_only": "滚动 LP-MPC（日前价作预测，无残差校正）",
    "lp_mpc_ar1": "滚动 LP-MPC（AR(1) 残差因果预测）",
    "headroom_ar1_mpc": "日前功率预留 + AR(1) 因果 MPC",
    "stochastic_cvar_mpc": "随机场景树 + CVaR 滚动 LP-MPC",
    "pwl_adp_fast": "PWL-ADP 残差蒸馏安全盾策略（零在线求解器）",
}

CAUSAL_STRATEGY_KEYS: tuple[str, ...] = (
    "passive_da",
    "lp_mpc_da_only",
    "lp_mpc_ar1",
    "headroom_ar1_mpc",
    "stochastic_cvar_mpc",
    "pwl_adp_fast",
)


@dataclass(frozen=True)
class CausalMarketConfig:
    """因果双结算仿真与优化参数（独立配置，不修改主模型 SimulationConfig 指纹）。"""

    dt_hours: float = 1.0
    horizon_hours: float = 24.0
    reopt_hours: float = 1.0
    charge_extra_fee_yuan_per_kwh: float = 0.0
    dev_band_ratio: float = 0.10
    dev_band_abs_kwh: float = 0.0
    dev_penalty_yuan_per_kwh: float = 0.15

    # 以下为合成价格随机过程参数（合成演示参数，非真实市场统计估计值）
    rt_ar1_phi: float = 0.86
    rt_residual_std: float = 0.075
    rt_spike_prob: float = 0.02
    rt_spike_magnitude: float = 0.45
    rt_dip_prob: float = 0.015
    rt_dip_magnitude: float = 0.35
    da_price_noise_std: float = 0.025

    # 随机场景树与风险厌恶参数
    n_scenarios: int = 16
    cvar_alpha: float = 0.95
    risk_aversion_lambda: float = 0.5

    # 末端 SOC 管理（防止窗口末端短视放空及跨日漂移）
    terminal_value_ratio: float = 0.85
    end_soc_band_ratio: float = 0.04
    terminal_soc_penalty_yuan_per_kwh: float = 2.5

    # 日前申报功率裕度预留（解锁日内实时尖峰上调功率）
    da_headroom_reserve_ratio: float = 0.10

    # PWL-ADP 经济死区（抑制噪声微动作触发非光滑考核罚款与效率损耗）
    pwl_deadband_ratio: float = 0.02
    pwl_cal_days: int = 10

    def __post_init__(self) -> None:
        nonneg = (
            "charge_extra_fee_yuan_per_kwh",
            "dev_band_ratio",
            "dev_band_abs_kwh",
            "dev_penalty_yuan_per_kwh",
            "rt_residual_std",
            "rt_spike_prob",
            "rt_spike_magnitude",
            "rt_dip_prob",
            "rt_dip_magnitude",
            "da_price_noise_std",
            "terminal_value_ratio",
            "end_soc_band_ratio",
            "terminal_soc_penalty_yuan_per_kwh",
            "pwl_deadband_ratio",
        )
        for name in nonneg:
            v = float(getattr(self, name))
            if not math.isfinite(v) or v < 0:
                raise ValueError(f"{name} 必须为有限非负数，收到 {v}")
        for name in ("dt_hours", "horizon_hours", "reopt_hours"):
            v = float(getattr(self, name))
            if not math.isfinite(v) or v <= 0 or v > 24.0:
                raise ValueError(f"{name} 必须在 (0, 24] 内，收到 {v}")
        ratio = 24.0 / float(self.dt_hours)
        if abs(ratio - round(ratio)) > 1e-9:
            raise ValueError(f"dt_hours={self.dt_hours} 必须整除 24 小时")
        if not (0.0 <= float(self.rt_ar1_phi) < 1.0):
            raise ValueError("rt_ar1_phi 必须在 [0, 1) 内以保证 AR(1) 平稳性")
        if float(self.rt_spike_prob) > 1.0 or float(self.rt_dip_prob) > 1.0:
            raise ValueError("尖峰/深跌概率必须在 [0, 1] 内")
        if isinstance(self.n_scenarios, bool) or int(self.n_scenarios) != self.n_scenarios or int(self.n_scenarios) < 1:
            raise ValueError("n_scenarios 必须为 ≥1 的整数")
        if not (0.0 < float(self.cvar_alpha) < 1.0):
            raise ValueError("cvar_alpha 必须在 (0, 1) 内")
        if not (0.0 <= float(self.risk_aversion_lambda) <= 1.0):
            raise ValueError("risk_aversion_lambda 必须在 [0, 1] 内")
        if not (0.0 <= float(self.da_headroom_reserve_ratio) < 0.9):
            raise ValueError("da_headroom_reserve_ratio 必须在 [0, 0.9) 内")
        if float(self.pwl_deadband_ratio) >= 1.0:
            raise ValueError("pwl_deadband_ratio 必须小于 1.0")
        if isinstance(self.pwl_cal_days, bool) or int(self.pwl_cal_days) != self.pwl_cal_days or int(self.pwl_cal_days) < 0:
            raise ValueError("pwl_cal_days 必须为 ≥0 的整数")

    @property
    def steps_per_day(self) -> int:
        return int(round(24.0 / float(self.dt_hours)))

    @property
    def horizon_n(self) -> int:
        return max(1, int(round(self.horizon_hours / self.dt_hours)))

    @property
    def reopt_n(self) -> int:
        return max(1, int(round(self.reopt_hours / self.dt_hours)))

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PriceProcessData:
    """一段合成演示现货价格实现（``p_da`` 出清后整天已知，``p_rt`` 仅按时间推进逐个揭示）。"""

    p_da: np.ndarray
    p_rt: np.ndarray
    p_da_hat: np.ndarray
    seed: int
    days: int
    source_note: str = "合成演示现货价格过程（非交易中心实录数据）"
@dataclass(frozen=True)
class BatteryPhysics:
    """电池物理常数封装（从 SimulationConfig 读取并校验）。"""
    capacity_kwh: float
    power_kw: float
    eta_c: float
    eta_d: float
    e_min: float
    e_max: float
    s_init: float
    daily_dis_budget: float
    dt_hours: float

    @property
    def p_slot_e(self) -> float:
        """单时段最大充放电电量上限（kWh）。"""
        return self.power_kw * self.dt_hours

    @property
    def rte(self) -> float:
        """往返效率 eta_c * eta_d。"""
        return self.eta_c * self.eta_d

    @classmethod
    def from_config(cls, config: SimulationConfig, dt_hours: float) -> BatteryPhysics:
        """从主配置电池参数与日最大循环次数构造物理常数。"""
        b = config.battery
        cap = float(b.nominal_capacity_kwh)
        e_min = float(b.min_soc) * cap
        e_max = float(b.max_soc) * cap
        s_init = float(b.initial_soc) * cap
        s_init = min(max(s_init, e_min), e_max)
        return cls(
            capacity_kwh=cap,
            power_kw=float(b.power_kw),
            eta_c=float(b.charge_efficiency),
            eta_d=float(b.discharge_efficiency),
            e_min=e_min,
            e_max=e_max,
            s_init=s_init,
            daily_dis_budget=float(config.dispatch.max_cycles_per_day) * cap,
            dt_hours=float(dt_hours),
        )


def make_base_spot_shape(n: int, dt_hours: float) -> np.ndarray:
    """典型现货日内基准形态（元/kWh）：早峰、午间光伏低谷（含负电价）、晚高峰。"""
    if n < 1:
        raise ValueError("n 必须 ≥ 1")
    steps_per_day = int(round(24.0 / dt_hours))
    hours = (np.arange(n, dtype=float) % steps_per_day) * dt_hours
    morning_peak = 0.34 * np.exp(-((hours - 8.0) ** 2) / (2.0 * 1.2**2))
    solar_dip = -0.30 * np.exp(-((hours - 12.5) ** 2) / (2.0 * 2.0**2))
    evening_peak = 0.62 * np.exp(-((hours - 19.5) ** 2) / (2.0 * 1.6**2))
    return 0.36 + morning_peak + solar_dip + evening_peak


def generate_causal_price_process(
    *,
    days: int = 30,
    dt_hours: float = 1.0,
    seed: int = 2026,
    volatility: float = 1.0,
    cfg: CausalMarketConfig | None = None,
) -> PriceProcessData:
    r"""生成可复现的合成演示 ``(P_DA, P_RT, P_DA_hat)`` 序列（``P_DA_hat`` 为 D-1 申报预测价）。

    - ``P_DA(t)``：日前出清价（执行日已公布整天已知），含日水平偏移与日前噪声；
    - ``P_DA_hat(t)``：申报时刻的价格预测，含平滑相关预测误差（日前申报真实难点来源）；
    - ``P_RT(t) = P_DA(t) + ΔP(t)``，``ΔP`` 为 AR(1) 自相关残差并叠加稀疏晚高峰正尖峰与午间深跌。
    """
    p = cfg or CausalMarketConfig(dt_hours=dt_hours)
    if isinstance(days, bool) or int(days) != days or int(days) < 1:
        raise ValueError("days 必须为正整数")
    if not math.isfinite(volatility) or volatility < 0:
        raise ValueError("volatility 必须为有限非负数")
    if abs(24.0 / dt_hours - round(24.0 / dt_hours)) > 1e-9:
        raise ValueError("dt_hours 必须整除 24")
    days = int(days)
    spd = int(round(24.0 / dt_hours))
    n = days * spd
    rng = np.random.default_rng(int(seed))
    base = make_base_spot_shape(n, dt_hours)
    hours = (np.arange(n, dtype=float) % spd) * dt_hours

    day_shift = rng.normal(0.0, 0.035, size=days)
    p_da = base + np.repeat(day_shift, spd) + rng.normal(0.0, p.da_price_noise_std, size=n)

    # 申报预测误差：AR(1) 平滑偏差（导致日前计划在部分时段错配真实出清）
    raw_err = rng.normal(0.0, 1.0, size=n)
    smooth_err = np.empty(n, dtype=float)
    cur = float(raw_err[0])
    rho_da = 0.90
    for t in range(n):
        cur = rho_da * cur + math.sqrt(1.0 - rho_da**2) * float(raw_err[t])
        smooth_err[t] = cur
    p_da_hat = base + np.repeat(day_shift, spd) * 0.55 + 0.026 * smooth_err

    # 实时偏差：AR(1) + 稀疏晚高峰正尖峰与午间深跌
    innov = rng.normal(0.0, 1.0, size=n) * p.rt_residual_std * volatility
    delta = np.zeros(n, dtype=float)
    delta[0] = innov[0] / math.sqrt(max(1e-9, 1.0 - p.rt_ar1_phi**2))
    for t in range(1, n):
        delta[t] = p.rt_ar1_phi * delta[t - 1] + innov[t]

    u = rng.random(n)
    peak_weight = np.exp(-((hours - 19.5) ** 2) / (2.0 * 1.8**2)) + 0.35 * np.exp(-((hours - 8.0) ** 2) / (2.0 * 1.2**2))
    spikes = (
        (u < p.rt_spike_prob * np.clip(peak_weight, 0.15, 1.6))
        * rng.uniform(0.5, 1.5, size=n)
        * p.rt_spike_magnitude
        * volatility
    )
    noon_weight = np.exp(-((hours - 12.5) ** 2) / (2.0 * 1.8**2))
    dips = (
        (u > 1.0 - p.rt_dip_prob)
        * rng.uniform(0.5, 1.4, size=n)
        * p.rt_dip_magnitude
        * volatility
        * noon_weight
    )

    p_rt = p_da + delta + spikes - dips
    return PriceProcessData(
        p_da=np.round(p_da, 6),
        p_rt=np.round(p_rt, 6),
        p_da_hat=np.round(p_da_hat, 6),
        seed=int(seed),
        days=days,
    )


class CausalAR1Predictor:
    r"""严格因果的 AR(1) 残差实时电价预测器（接口层面物理隔离未来真实价格）。

    内部仅保存已按顺序观测的历史残差列表与已公布的日前电价序列（日前出清价在日内整天已知）。
    ``forecast(t_now, horizon)`` 第 0 步输出已观测 ``P_RT_obs(t)``，``h>=1`` 输出 ``P_DA(t+h) + phi^h · (P_RT_obs(t) − P_DA(t))``。
    接口不接收完整未来实时价数组，任何未来实时价泄漏在调用签名层面即不可能发生。
    """

    def __init__(self, p_da_published: np.ndarray, phi: float, *, use_ar1: bool = True) -> None:
        arr = np.asarray(p_da_published, dtype=np.float64).ravel()
        if arr.size < 1 or not np.all(np.isfinite(arr)):
            raise ValueError("已公布日前价格必须为非空有限数组")
        if not (0.0 <= phi < 1.0):
            raise ValueError("phi 必须在 [0, 1) 内")
        self._p_da = arr.copy()
        self.phi = float(phi)
        self.use_ar1 = bool(use_ar1)
        self._resid_hist: list[float] = []
        self.last_observed_t: int = -1

    def observe(self, t: int, p_rt_observed: float) -> None:
        """按时间严格递增顺序录入 ``t`` 时刻已揭示的真实实时电价。"""
        t_int = int(t)
        if t_int != self.last_observed_t + 1:
            raise ValueError(f"因果观测必须严格按顺序推进：期望 t={self.last_observed_t + 1}，收到 t={t_int}")
        if t_int < 0 or t_int >= self._p_da.size:
            raise ValueError(f"观测下标越界：t={t_int}")
        val = float(p_rt_observed)
        if not math.isfinite(val):
            raise ValueError("观测实时价格必须为有限数")
        self._resid_hist.append(val - float(self._p_da[t_int]))
        self.last_observed_t = t_int

    def current_realized_residual(self) -> float:
        if not self._resid_hist:
            raise RuntimeError("尚未观测任何实时价格")
        return float(self._resid_hist[-1])

    def forecast(self, t_now: int, horizon: int) -> np.ndarray:
        r"""预测 ``[t_now, t_now + horizon)`` 实时价格（超出总长部分按末端日前价截断）。

        第 0 步（当前时段）实时价已被观测，属于已知事实而非预测：``P_RT_hat(t) = P_RT_obs(t)``；
        第 ``h >= 1`` 步 ``use_ar1=True`` 时为 ``P_DA(t+h) + phi^h·ΔP_obs(t)``，``use_ar1=False`` 时为 ``P_DA(t+h)``。
        """
        if int(t_now) != self.last_observed_t:
            raise ValueError(f"预测要求已观测至 t_now={t_now}，当前已观测至 {self.last_observed_t}")
        h_len = int(horizon)
        if h_len < 1:
            raise ValueError("horizon 必须 ≥ 1")
        idx = np.minimum(int(t_now) + np.arange(h_len), self._p_da.size - 1)
        p_da_fut = self._p_da[idx]
        d_now = self.current_realized_residual()
        if self.use_ar1:
            hs = np.arange(h_len, dtype=float)
            out = p_da_fut + np.power(self.phi, hs) * d_now
        else:
            out = p_da_fut.astype(float, copy=True)
        out[0] = float(self._p_da[int(t_now)]) + d_now
        return out


class OnlineRLSAR1Predictor:
    r"""严格因果的在线递归最小二乘（RLS）自适应 AR(1) 残差预测器。

    与 :class:`CausalAR1Predictor` 接口完全兼容（``observe(t, p_rt)`` / ``forecast(t_now, horizon)``），
    可无缝注入 ``run_causal_rollout(..., custom_ar1_predictor=...)`` 驱动 ``lp_mpc_ar1`` / ``headroom_ar1_mpc``。
    设计要点：
    - 只根据已按序录入的残差历史 :math:`e_t = P_{\mathrm{RT}}[t] - P_{\mathrm{DA}}[t]` 在线更新自相关估计
      :math:`\hat{\phi}_t`（一维线性回归 :math:`e_t = \phi \, e_{t-1} + \varepsilon_t` 的带遗忘因子 RLS 解）；
    - 参数投影到 ``[phi_min, phi_max]`` 保证预测协方差稳定与均值回归特性，先验精度 ``prior_precision`` 防止冷启动初期过拟合；
    - 严格非预见：内部只存已观测残差序列，绝不接触未来 ``P_RT`` 或未来 ``phi_hat``；支持读取 ``phi_history``
      供离线审计每一步当时所使用的在线参数。
    """

    def __init__(
        self,
        p_da_published: np.ndarray,
        phi_init: float = 0.5,
        *,
        forgetting_factor: float = 0.985,
        prior_precision: float = 0.5,
        phi_min: float = 0.0,
        phi_max: float = 0.98,
    ) -> None:
        arr = np.asarray(p_da_published, dtype=np.float64).ravel()
        if arr.size < 1 or not np.all(np.isfinite(arr)):
            raise ValueError("已公布日前价格必须为非空有限数组")
        if not (0.0 <= float(phi_init) < 1.0):
            raise ValueError("phi_init 必须在 [0, 1) 内")
        if not (0.5 <= float(forgetting_factor) <= 1.0):
            raise ValueError("forgetting_factor 必须在 [0.5, 1.0] 内")
        if not math.isfinite(prior_precision) or prior_precision < 0.0:
            raise ValueError("prior_precision 必须为非负有限数")
        if not (0.0 <= phi_min < phi_max < 1.0):
            raise ValueError("要求 0 <= phi_min < phi_max < 1")
        self._p_da = arr.copy()
        self.phi = float(phi_init)
        self.forgetting_factor = float(forgetting_factor)
        self.phi_min = float(phi_min)
        self.phi_max = float(phi_max)
        # RLS 信息矩阵逆（标量 P 矩阵）：由先验精度初始化，避免初始几步大步乱跳
        self._p_mat = 1.0 / max(float(prior_precision), 1e-6) if prior_precision > 0 else 10.0
        self._p_mat = min(max(self._p_mat, 1e-6), 20.0)
        self._prev_resid: float | None = None
        self._resid_hist: list[float] = []
        self.phi_history: list[float] = []
        self.last_observed_t: int = -1

    def observe(self, t: int, p_rt_observed: float) -> None:
        """按时间严格递增顺序录入 ``t`` 时刻已揭示实时电价并在线更新一次 RLS 自相关估计。"""
        t_int = int(t)
        if t_int != self.last_observed_t + 1:
            raise ValueError(f"因果观测必须严格按顺序推进：期望 t={self.last_observed_t + 1}，收到 t={t_int}")
        if t_int < 0 or t_int >= self._p_da.size:
            raise ValueError(f"观测下标越界：t={t_int}")
        val = float(p_rt_observed)
        if not math.isfinite(val):
            raise ValueError("观测实时价格必须为有限数")
        e_t = val - float(self._p_da[t_int])
        self._resid_hist.append(e_t)
        if self._prev_resid is not None:
            x = float(self._prev_resid)
            # 仅在回归量信噪足够时更新，避免 e_{t-1}≈0 时噪声放大
            if abs(x) > 1e-4:
                lam = self.forgetting_factor
                denom = lam + x * self._p_mat * x
                k = (self._p_mat * x) / max(denom, 1e-12)
                innov = e_t - self.phi * x
                self.phi = float(min(max(self.phi + k * innov, self.phi_min), self.phi_max))
                self._p_mat = max(1e-6, (self._p_mat - k * x * self._p_mat) / lam)
        self._prev_resid = e_t
        self.last_observed_t = t_int
        self.phi_history.append(self.phi)

    def current_realized_residual(self) -> float:
        if not self._resid_hist:
            raise RuntimeError("尚未观测任何实时价格")
        return float(self._resid_hist[-1])

    def forecast(self, t_now: int, horizon: int) -> np.ndarray:
        """仅用截至 ``t_now`` 的已观测信息预测未来 ``horizon`` 个时段实时价。"""
        if int(t_now) != self.last_observed_t:
            raise ValueError(f"必须先观测至当前时刻 t_now={t_now}（当前 last_observed_t={self.last_observed_t}）")
        if horizon < 1:
            raise ValueError("horizon 必须 ≥1")
        t_int = int(t_now)
        h_idx = np.arange(int(horizon), dtype=int)
        idx = np.minimum(t_int + h_idx, self._p_da.size - 1)
        out = self._p_da[idx].copy()
        e_now = self.current_realized_residual()
        if e_now != 0.0:
            powers = np.power(self.phi, h_idx, dtype=np.float64)
            out = out + powers * e_now
        out[0] = float(self._p_da[t_int] + e_now)
        return out


def settle_two_settlement(
    *,
    d_da: np.ndarray,
    c_da: np.ndarray,
    d_real: np.ndarray,
    c_real: np.ndarray,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    cfg: CausalMarketConfig,
) -> dict[str, float]:
    r"""独立双结算核算并与 v0.5 现货结算器交叉对账（残差 < 1e-9 元）。

    - 日前账户 ``R_DA = Σ(d_da·P_DA - c_da·(P_DA + f))``；
    - 实时偏差账户 ``R_dev = Σ((d_real-d_da)·P_RT - (c_real-c_da)·(P_RT + f))``；
    - 考核费 ``Penalty = Σ max(0, |q_real - q_da| - band) · penalty_rate``；
    - 独立等价式 ``R_equiv = Σ(q_real·P_RT - q_da·(P_RT - P_DA)) - f·Σc_real - Penalty``。
    """
    arrs = [np.asarray(a, dtype=float).ravel() for a in (d_da, c_da, d_real, c_real, p_da, p_rt)]
    n = arrs[0].size
    if n == 0 or any(a.size != n for a in arrs):
        raise ValueError("结算输入数组必须非空且等长")
    d_da, c_da, d_real, c_real, p_da, p_rt = arrs
    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    q_da = d_da - c_da
    q_real = d_real - c_real

    r_da = float(np.sum(d_da * p_da - c_da * (p_da + f)))
    r_dev = float(np.sum((d_real - d_da) * p_rt - (c_real - c_da) * (p_rt + f)))
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    excess = np.maximum(0.0, np.abs(q_real - q_da) - band)
    penalty = float(np.sum(excess * float(cfg.dev_penalty_yuan_per_kwh)))
    r_net = r_da + r_dev - penalty

    r_equiv = float(np.sum(q_real * p_rt - q_da * (p_rt - p_da)) - f * np.sum(c_real)) - penalty
    identity_res = abs(r_net - r_equiv)

    cross = _spot_mpc._settle_one_strategy(
        d_da=d_da, c_da=c_da, d_real=d_real, c_real=c_real,
        p_da=p_da, p_rt=p_rt, e_lt=np.zeros(n), p_lt=np.zeros(n),
        params=_spot_mpc.SpotSettlementParams(
            dt_hours=float(cfg.dt_hours),
            charge_extra_fee_yuan_per_kwh=f,
            dev_band_ratio=float(cfg.dev_band_ratio),
            dev_penalty_yuan_per_kwh=float(cfg.dev_penalty_yuan_per_kwh),
            dev_band_abs_kwh=float(cfg.dev_band_abs_kwh),
        ),
    )
    cross_diff = abs(r_net - float(cross["r_net_settlement_yuan"]))
    return {
        "r_da_yuan": r_da,
        "r_dev_yuan": r_dev,
        "r_before_penalty_yuan": r_da + r_dev,
        "penalty_yuan": penalty,
        "r_net_settlement_yuan": r_net,
        "excess_dev_kwh": float(np.sum(excess)),
        "identity_residual_yuan": max(identity_res, cross_diff),
        "r_equiv_crosscheck_yuan": r_equiv,
    }


def project_step_feasible(
    c_req: float,
    d_req: float,
    *,
    e_now: float,
    used_dis_day_kwh: float,
    phys: BatteryPhysics,
) -> tuple[float, float]:
    r"""精确解析物理安全盾：将任意期望净动作投影为严格物理可行的 ``(c, d)``。

    保证：同时充放为零、功率不超限、SOC 严格位于 ``[e_min, e_max]``、日放电预算不超限、
    充放电电量非负。纯闭式算术，无迭代、无求解器。
    """
    vals = (c_req, d_req, e_now, used_dis_day_kwh)
    if not all(math.isfinite(float(v)) for v in vals):
        raise ValueError("安全盾输入必须为有限数")
    p_max = phys.p_slot_e
    max_c_energy = max(0.0, min(p_max, max(0.0, (phys.e_max - e_now - 1e-9) / phys.eta_c)))
    max_d_energy = max(0.0, min(
        p_max,
        max(0.0, (e_now - phys.e_min - 1e-9) * phys.eta_d),
        max(0.0, phys.daily_dis_budget - used_dis_day_kwh),
    ))
    net_intent = float(d_req) - float(c_req)
    if abs(net_intent) < 1e-12:
        return 0.0, 0.0
    if net_intent > 0.0:
        d_out = max(0.0, min(net_intent, max_d_energy))
        return 0.0, (0.0 if d_out < 1e-11 else float(d_out))
    c_in = max(0.0, min(-net_intent, max_c_energy))
    return (0.0 if c_in < 1e-11 else float(c_in)), 0.0


def _solve_single_day_price_lp(phys: BatteryPhysics, price: np.ndarray, extra_fee: float) -> tuple[np.ndarray, np.ndarray]:
    """单日闭合 SOC 的纯价格套利 LP（日末精确回到 s_init）。"""
    T = len(price)
    p_max = phys.p_slot_e
    n_var = 3 * T
    obj = np.zeros(n_var)
    obj[:T] = price + extra_fee + 1e-6
    obj[T : 2 * T] = -price

    eq_r, eq_c, eq_v, b_eq = [], [], [], []
    for t in range(T):
        eq_r.extend([t, t, t])
        eq_c.extend([t, T + t, 2 * T + t])
        eq_v.extend([-phys.eta_c, 1.0 / phys.eta_d, 1.0])
        if t > 0:
            eq_r.append(t)
            eq_c.append(2 * T + t - 1)
            eq_v.append(-1.0)
            b_eq.append(0.0)
        else:
            b_eq.append(phys.s_init)
    eq_r.append(T)
    eq_c.append(3 * T - 1)
    eq_v.append(1.0)
    b_eq.append(phys.s_init)

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(T + 1, n_var)).tocsr()
    A_ub = coo_matrix(([1.0] * T, ([0] * T, [T + t for t in range(T)])), shape=(1, n_var)).tocsr()
    bounds = [(0.0, p_max)] * (2 * T) + [(phys.e_min, phys.e_max)] * T
    res = linprog(obj, A_ub=A_ub, b_ub=[phys.daily_dis_budget], A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")
    if not res.success or res.x is None:
        raise DispatchError(f"日前申报计划 LP 求解失败：{res.message}")
    return np.asarray(res.x[:T], dtype=float), np.asarray(res.x[T : 2 * T], dtype=float)


def build_da_plan_from_forecast(
    phys: BatteryPhysics,
    p_da_hat: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """基于日前价格预测 ``p_da_hat`` 制定日前中标充放电计划（按自然日独立闭合）。"""
    p_da_hat = np.asarray(p_da_hat, dtype=np.float64).ravel()
    n = p_da_hat.size
    spd = int(round(24.0 / phys.dt_hours))
    c_da = np.zeros(n, dtype=float)
    d_da = np.zeros(n, dtype=float)
    for s in range(0, n, spd):
        e = min(n, s + spd)
        c_w, d_w = _solve_single_day_price_lp(phys, p_da_hat[s:e], extra_fee=0.0)
        c_w, d_w = _eliminate_simultaneous(c_w, d_w, phys.rte)
        c_da[s:e] = c_w
        d_da[s:e] = d_w
    return c_da, d_da


def solve_window_deterministic_lp(
    *,
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    p_charge_pred: np.ndarray,
    p_dis_pred: np.ndarray,
    e_start: float,
    used_dis_day_kwh: float,
    q_da_win: np.ndarray,
    is_day_end_in_window: bool,
    end_soc_target: float,
    terminal_value_per_internal_kwh: float,
) -> tuple[np.ndarray, np.ndarray]:
    r"""滚动窗口确定性双结算 LP（含偏差免考带宽 L1 惩罚与软末端 SOC 管理）。

    目标（最小化，省略与决策无关常数）：
    - 非日末窗口：``Σ [-(p_dis)d + (p_chg + f)c + pen·h] - v_term·e_{W-1}``；
    - 覆盖日末窗口：``Σ [-(p_dis)d + (p_chg + f)c + pen·h] + pen_soc·(u_hi + u_lo)``，
      其中软末端约束 ``e_{W-1} - u_hi + u_lo = end_soc_target``、``u_hi, u_lo ≥ 0``。

    软末端约束保证零动作 ``(c,d) = (0,0)`` 恒为可行解，从数学上消除短剩余窗口功率不足导致不可行的问题。
    """
    pc = np.asarray(p_charge_pred, dtype=float).ravel()
    pd = np.asarray(p_dis_pred, dtype=float).ravel()
    q_da = np.asarray(q_da_win, dtype=float).ravel()
    W = pc.size
    if W < 1 or pd.size != W or q_da.size != W:
        raise ValueError("窗口价格与日前计划长度必须一致且 ≥1")
    if not (np.all(np.isfinite(pc)) and np.all(np.isfinite(pd)) and np.all(np.isfinite(q_da))):
        raise ValueError("窗口价格与计划必须全部为有限数")
    if not math.isfinite(float(e_start)) or not (phys.e_min - 1e-6 <= float(e_start) <= phys.e_max + 1e-6):
        raise ValueError(f"窗口初始 SOC {e_start} 超出允许区间 [{phys.e_min}, {phys.e_max}]")

    use_pen = float(cfg.dev_penalty_yuan_per_kwh) > 0
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    pen_term = float(cfg.terminal_soc_penalty_yuan_per_kwh)

    n_base = 3 * W
    n_h = W if use_pen else 0
    n_u = 2 if is_day_end_in_window else 0
    n_var = n_base + n_h + n_u
    idx_c = np.arange(W)
    idx_d = np.arange(W, 2 * W)
    idx_e = np.arange(2 * W, 3 * W)
    idx_h = np.arange(3 * W, 3 * W + n_h)
    idx_uh = 3 * W + n_h
    idx_ul = 3 * W + n_h + 1

    obj = np.zeros(n_var, dtype=float)
    obj[idx_c] = pc + float(cfg.charge_extra_fee_yuan_per_kwh) + 1e-7
    obj[idx_d] = -pd
    if use_pen:
        obj[idx_h] = pen_rate
    if is_day_end_in_window:
        obj[idx_uh] = pen_term
        obj[idx_ul] = pen_term
    elif terminal_value_per_internal_kwh != 0.0:
        obj[idx_e[-1]] -= float(terminal_value_per_internal_kwh)

    eq_r, eq_c, eq_v, b_eq = [], [], [], []
    for t in range(W):
        eq_r.extend([t, t, t])
        eq_c.extend([int(idx_c[t]), int(idx_d[t]), int(idx_e[t])])
        eq_v.extend([-phys.eta_c, 1.0 / phys.eta_d, 1.0])
        if t == 0:
            b_eq.append(float(e_start))
        else:
            eq_r.append(t)
            eq_c.append(int(idx_e[t - 1]))
            eq_v.append(-1.0)
            b_eq.append(0.0)
    n_eq = W
    if is_day_end_in_window:
        eq_r.extend([n_eq, n_eq, n_eq])
        eq_c.extend([int(idx_e[-1]), idx_uh, idx_ul])
        eq_v.extend([1.0, -1.0, 1.0])
        b_eq.append(float(end_soc_target))
        n_eq += 1

    ub_r, ub_c, ub_v = [0] * W, [int(idx_d[t]) for t in range(W)], [1.0] * W
    b_ub: list[float] = [max(0.0, float(phys.daily_dis_budget - used_dis_day_kwh))]
    r = 1
    if use_pen:
        for t in range(W):
            ub_r.extend([r, r, r])
            ub_c.extend([int(idx_d[t]), int(idx_c[t]), int(idx_h[t])])
            ub_v.extend([1.0, -1.0, -1.0])
            b_ub.append(float(q_da[t] + band[t]))
            r += 1
            ub_r.extend([r, r, r])
            ub_c.extend([int(idx_d[t]), int(idx_c[t]), int(idx_h[t])])
            ub_v.extend([-1.0, 1.0, -1.0])
            b_ub.append(float(band[t] - q_da[t]))
            r += 1

    lb = np.concatenate([np.zeros(2 * W), np.full(W, phys.e_min), np.zeros(n_h + n_u)])
    ub = np.concatenate([np.full(2 * W, phys.p_slot_e), np.full(W, phys.e_max), np.full(n_h + n_u, np.inf)])

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(n_eq, n_var)).tocsr()
    A_ub = coo_matrix((ub_v, (ub_r, ub_c)), shape=(r, n_var)).tocsr()
    res = linprog(
        obj, A_ub=A_ub, b_ub=np.asarray(b_ub, dtype=float),
        A_eq=A_eq, b_eq=np.asarray(b_eq, dtype=float),
        bounds=list(zip(lb.tolist(), ub.tolist(), strict=True)), method="highs",
    )
    if not res.success or res.x is None:
        raise DispatchError(f"滚动确定性窗口 LP 求解失败：{res.message}")
    return np.asarray(res.x[idx_c], dtype=float), np.asarray(res.x[idx_d], dtype=float)


def solve_stochastic_window_lp(
    *,
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    scen_charge_pred: np.ndarray,
    scen_dis_pred: np.ndarray,
    e_start: float,
    used_dis_day_kwh: float,
    q_da_win: np.ndarray,
    is_day_end_in_window: bool,
    end_soc_target: float,
    terminal_value_per_internal_kwh: float,
    first_stage_n: int,
) -> tuple[np.ndarray, np.ndarray]:
    r"""两阶段非预见随机场景树滚动 LP（含 CVaR 风险厌恶，纯线性规划，Rockafellar-Uryasev 线性化）。

    - 前 ``first_stage_n`` 步 ``c1, d1, e1, h1`` 在**所有场景共享同一组变量**（非预见性由变量复用精确实现）；
    - 后续追索步按场景分支，SOC 从共享第一阶段末端状态严格衔接，末端软松弛 ``u_hi_s, u_lo_s`` 亦按场景分支；
    - ``cost_s`` 为场景净成本（可正可负，下界严格为 ``-∞``），``η`` 为 VaR 阈值（下界 ``-∞``），``ζ_s ≥ 0``：
      ``min (1-λ)/S · Σ_s cost_s + λ · [η + 1/((1-α)S) · Σ_s ζ_s]``，``ζ_s ≥ cost_s − η``。

    返回长度为 ``first_stage_n`` 的第一阶段动作 ``(c1, d1)``。
    当 ``S == 1`` 且 ``risk_aversion_lambda == 0`` 时，返回结果与确定性 LP 前 ``first_stage_n`` 步严格一致。
    """
    sp = np.asarray(scen_charge_pred, dtype=float)
    sd = np.asarray(scen_dis_pred, dtype=float)
    q_da = np.asarray(q_da_win, dtype=float).ravel()
    if sp.ndim != 2 or sd.shape != sp.shape or sp.shape[1] != q_da.size or q_da.size < 1:
        raise ValueError("随机场景价格维度必须为 (S, W) 且与 q_da_win 对齐")
    if not np.all(np.isfinite(sp)) or not np.all(np.isfinite(sd)):
        raise ValueError("随机场景价格必须全部有限")
    S, W = sp.shape
    m = int(first_stage_n)
    if m < 1 or m > W:
        raise ValueError("first_stage_n 必须在 [1, W] 内")
    n2 = W - m

    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    pen_term = float(cfg.terminal_soc_penalty_yuan_per_kwh)
    use_pen = pen_rate > 0
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    p_max = phys.p_slot_e
    v_term_eff = 0.0 if is_day_end_in_window else float(terminal_value_per_internal_kwh)
    n_u_s = 2 if is_day_end_in_window else 0

    pos = 0
    c1 = np.arange(pos, pos + m)
    pos += m
    d1 = np.arange(pos, pos + m)
    pos += m
    e1 = np.arange(pos, pos + m)
    pos += m
    h1 = np.arange(pos, pos + (m if use_pen else 0))
    pos += m if use_pen else 0

    n2s = n2 * S
    c2 = np.arange(pos, pos + n2s)
    pos += n2s
    d2 = np.arange(pos, pos + n2s)
    pos += n2s
    e2 = np.arange(pos, pos + n2s)
    pos += n2s
    h2 = np.arange(pos, pos + (n2s if use_pen else 0))
    pos += n2s if use_pen else 0
    u_s = np.arange(pos, pos + n_u_s * S).reshape(S, n_u_s) if n_u_s else np.zeros((S, 0), dtype=int)
    pos += n_u_s * S

    cost_idx = np.arange(pos, pos + S)
    pos += S
    eta_idx = pos
    pos += 1
    zeta_idx = np.arange(pos, pos + S)
    pos += S
    n_var = pos

    lam = float(cfg.risk_aversion_lambda)
    alpha = float(cfg.cvar_alpha)
    obj = np.zeros(n_var, dtype=float)
    obj[cost_idx] = (1.0 - lam) / S
    obj[eta_idx] = lam
    obj[zeta_idx] = lam / ((1.0 - alpha) * S)

    eq_r, eq_c, eq_v, b_eq = [], [], [], []
    eq_row = 0

    def add_eq(cols: list[int], vals: list[float], rhs: float) -> None:
        nonlocal eq_row
        for cc, vv in zip(cols, vals, strict=True):
            eq_r.append(eq_row)
            eq_c.append(int(cc))
            eq_v.append(float(vv))
        b_eq.append(float(rhs))
        eq_row += 1

    for t in range(m):
        cols = [int(c1[t]), int(d1[t]), int(e1[t])]
        vals = [-phys.eta_c, 1.0 / phys.eta_d, 1.0]
        rhs = float(e_start)
        if t > 0:
            cols.append(int(e1[t - 1]))
            vals.append(-1.0)
            rhs = 0.0
        add_eq(cols, vals, rhs)

    for s in range(S):
        for j in range(n2):
            cc = int(c2[s * n2 + j])
            dd = int(d2[s * n2 + j])
            ee = int(e2[s * n2 + j])
            cols = [cc, dd, ee]
            vals = [-phys.eta_c, 1.0 / phys.eta_d, 1.0]
            cols.append(int(e1[m - 1]) if j == 0 else int(e2[s * n2 + j - 1]))
            vals.append(-1.0)
            add_eq(cols, vals, 0.0)

        end_e = int(e1[-1]) if m == W else int(e2[s * n2 + (n2 - 1)])
        if is_day_end_in_window:
            uh, ul = int(u_s[s, 0]), int(u_s[s, 1])
            add_eq([end_e, uh, ul], [1.0, -1.0, 1.0], float(end_soc_target))
        else:
            uh = ul = -1

        # cost_s - Σ[(sp+f)c - sp·d + pen·h] - pen_term·(u_hi+u_lo) + v_term_eff·e_end = 0
        c_cols = [int(cost_idx[s])]
        c_vals = [1.0]
        for j in range(m):
            c_cols.extend([int(c1[j]), int(d1[j])])
            c_vals.extend([float(-(sp[s, j] + f)), float(sp[s, j])])
            if use_pen:
                c_cols.append(int(h1[j]))
                c_vals.append(-pen_rate)
        for j in range(n2):
            t_glob = m + j
            c_cols.extend([int(c2[s * n2 + j]), int(d2[s * n2 + j])])
            c_vals.extend([float(-(sp[s, t_glob] + f)), float(sp[s, t_glob])])
            if use_pen:
                c_cols.append(int(h2[s * n2 + j]))
                c_vals.append(-pen_rate)
        if is_day_end_in_window:
            c_cols.extend([uh, ul])
            c_vals.extend([-pen_term, -pen_term])
        elif v_term_eff != 0.0:
            c_cols.append(end_e)
            c_vals.append(float(v_term_eff))
        add_eq(c_cols, c_vals, 0.0)

    ub_r, ub_c, ub_v, b_ub = [], [], [], []
    ub_row = 0

    def add_ub(cols: list[int], vals: list[float], rhs: float) -> None:
        nonlocal ub_row
        for cc, vv in zip(cols, vals, strict=True):
            ub_r.append(ub_row)
            ub_c.append(int(cc))
            ub_v.append(float(vv))
        b_ub.append(float(rhs))
        ub_row += 1

    add_ub([int(d1[j]) for j in range(m)], [1.0] * m, max(0.0, float(phys.daily_dis_budget - used_dis_day_kwh)))
    for s in range(S):
        d_cols = [int(d1[j]) for j in range(m)] + [int(d2[s * n2 + j]) for j in range(n2)]
        add_ub(d_cols, [1.0] * (m + n2), max(0.0, float(phys.daily_dis_budget - used_dis_day_kwh)))

    if use_pen:
        for j in range(m):
            add_ub([int(d1[j]), int(c1[j]), int(h1[j])], [1.0, -1.0, -1.0], float(q_da[j] + band[j]))
            add_ub([int(d1[j]), int(c1[j]), int(h1[j])], [-1.0, 1.0, -1.0], float(band[j] - q_da[j]))
        for s in range(S):
            for j in range(n2):
                t_glob = m + j
                hh = int(h2[s * n2 + j])
                dd = int(d2[s * n2 + j])
                cc = int(c2[s * n2 + j])
                add_ub([dd, cc, hh], [1.0, -1.0, -1.0], float(q_da[t_glob] + band[t_glob]))
                add_ub([dd, cc, hh], [-1.0, 1.0, -1.0], float(band[t_glob] - q_da[t_glob]))

    for s in range(S):
        add_ub([int(cost_idx[s]), int(eta_idx), int(zeta_idx[s])], [1.0, -1.0, -1.0], 0.0)

    lb = np.zeros(n_var, dtype=float)
    ub = np.full(n_var, np.inf, dtype=float)
    for arr in (c1, d1, c2, d2):
        ub[arr] = p_max
    for arr in (e1, e2):
        lb[arr] = phys.e_min
        ub[arr] = phys.e_max
    # 关键：场景净成本 cost_s 与 VaR 阈值 η 允许为负（净收益场景成本 < 0）
    lb[cost_idx] = -np.inf
    lb[eta_idx] = -np.inf

    A_eq = coo_matrix((eq_v, (eq_r, eq_c)), shape=(eq_row, n_var)).tocsr()
    A_ub = coo_matrix((ub_v, (ub_r, ub_c)), shape=(ub_row, n_var)).tocsr()
    res = linprog(
        obj, A_ub=A_ub, b_ub=np.asarray(b_ub, dtype=float),
        A_eq=A_eq, b_eq=np.asarray(b_eq, dtype=float),
        bounds=list(zip(lb.tolist(), ub.tolist(), strict=True)), method="highs",
    )
    if not res.success or res.x is None:
        raise DispatchError(f"随机场景树滚动 LP 求解失败：{res.message}")
    return np.asarray(res.x[c1], dtype=float), np.asarray(res.x[d1], dtype=float)


def sample_causal_price_scenarios(
    *,
    p_da: np.ndarray,
    t_now: int,
    p_rt_obs_now: float,
    w_end: int,
    cfg: CausalMarketConfig,
    base_seed: int,
) -> np.ndarray:
    """生成 ``(S, w_end - t_now)`` 条件实时价格场景（种子只由 ``(base_seed, t_now)`` 决定，严格非预见）。"""
    s_n = int(cfg.n_scenarios)
    w_len = int(w_end) - int(t_now)
    if w_len < 1:
        raise ValueError("w_end 必须大于 t_now")
    rng = np.random.default_rng(int(base_seed) * 1_000_003 + int(t_now) * 97 + 17)
    d_now = float(p_rt_obs_now) - float(p_da[t_now])
    p_da_win = np.asarray(p_da, dtype=float)[t_now:w_end]
    out = np.empty((s_n, w_len), dtype=float)
    out[:, 0] = float(p_rt_obs_now)
    if w_len > 1:
        prev_dev = np.full(s_n, d_now, dtype=float)
        for h in range(1, w_len):
            eps = rng.normal(0.0, float(cfg.rt_residual_std), size=s_n)
            dev = cfg.rt_ar1_phi * prev_dev + eps
            prev_dev = dev
            out[:, h] = p_da_win[h] + dev
    return out


def solve_perfect_foresight_joint_milp(
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    *,
    mip_rel_gap: float = 1e-9,
    time_limit_s: float = 120.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[str, float]]:
    r"""联合优化日前申报 ``(c_da, d_da)`` 与实时执行 ``(c_r, d_r)`` 的全知双结算严格全局上界 MILP（精确建模）。

    双结算目标（净收益最大化等价于最小化下式）：
        ``J = Σ[q_da·(P_RT − P_DA) + c_r·(P_RT + f) − d_r·P_RT + pen_rate·e_pen_t]``
    其中 ``q_da = d_da − c_da``，``q_real = d_r − c_r``。

    **为什么必须使用显式 0-1 变量精确建模（非凸松弛陷阱警示）**：
    免考带为 ``β·|q_da| + b_0``。若只写 ``e_pen ≥ |q_real − q_da| − β·|q_da| − b_0`` 而不对日前申报
    加 0-1 互斥与 ``|q_da|`` 的双侧 Big-M 锚定，由于目标在**最小化** ``e_pen``，优化器会同时放大
    ``c_da`` 与 ``d_da``（如同时申报充 500、放 500，净申报为 0），把免考带人为撑大以伪造零罚款。
    本函数采用**无任何松弛近似的精确 MILP**：
    1. 日前互斥 0-1 ``y_da ∈ {0,1}``（1 表示充电模式）：``c_da ≤ P_max·y_da, d_da ≤ P_max·(1−y_da)``；
    2. ``w_da = |q_da|`` 的 Big-M 精确等式建模（``y_da=1`` 时 ``w_da=c_da``，``y_da=0`` 时 ``w_da=d_da``，
       上下界同时夹紧，``w_da`` 既不会偏小也不会偏大）：
       ``w_da − c_da ≤ M(1−y_da), w_da − c_da ≥ −M(1−y_da)`` 且 ``w_da − d_da ≤ M·y_da, w_da − d_da ≥ −M·y_da``；
    3. 实时充放互斥 0-1 ``z_r ∈ {0,1}``：``c_r ≤ P_max·z_r, d_r ≤ P_max·(1−z_r)``；
    4. 超额偏差 ``e_pen`` 的两条凸下界线性不等式（最小化目标自动将其压至精确等式）：
       ``e_pen ≥ (q_real − q_da) − β·w_da − b_0`` 与 ``e_pen ≥ (q_da − q_real) − β·w_da − b_0``。

    HiGHS 返回的 ``mip_dual_bound``（``J`` 的全局最小下界）取负即给出所有因果策略收益组合的**严格数学上界**。
    函数内自检 ``linearization_consistency_yuan = |(-J) − R_net(重算)|``（最优解上应 < 1e-4 元）以及
    ``dual_bound_net_yuan >= R_net``。

    **重要市场机制警示（虚拟收敛投标套利 / Virtual Bidding Arbitrage）**：
    即便上述建模 100% 精确，当免考带外考核费率（如 0.15 元/kWh）低于时段 ``|P_DA − P_RT|`` 价差时，
    允许自由申报的全知上界仍会出现“日前申报大额电量、实时不按该计划物理充放而在金融账户平仓”的
    收敛投标（Virtual Bidding）套利收益（日前卖高价、实时低价买回）。因此本引擎物理储能正式基准上界采用
    固定申报完美日内执行口径（``joint_bidding_oracle=False``）；本函数用于市场规则与偏差考核政策仿真
    （如验证提高考核费率如何抑制虚报套利），其收益不应直接解读为工商业物理储能运营收益。
    """
    p_rt = np.asarray(p_rt, dtype=float).ravel()
    p_da = np.asarray(p_da, dtype=float).ravel()
    n = p_rt.size
    spd = int(round(24.0 / phys.dt_hours))
    if n != p_da.size or n < spd or n % spd != 0:
        raise ValueError("p_da 与 p_rt 长度需一致且为整数天")
    p_max = phys.p_slot_e
    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    beta = float(cfg.dev_band_ratio)
    b_abs = float(cfg.dev_band_abs_kwh)

    # 变量布局（8n）：c_da, d_da, c_r, d_r, e_soc, z_r(0-1), y_da(0-1), e_pen(>=0)，外加 w_da（共 9n）
    cd_i = np.arange(n)
    dd_i = np.arange(n, 2 * n)
    cr_i = np.arange(2 * n, 3 * n)
    dr_i = np.arange(3 * n, 4 * n)
    es_i = np.arange(4 * n, 5 * n)
    zr_i = np.arange(5 * n, 6 * n)
    yd_i = np.arange(6 * n, 7 * n)
    ep_i = np.arange(7 * n, 8 * n)
    wd_i = np.arange(8 * n, 9 * n)
    n_var = 9 * n

    # 最小化成本 J（最大化净收益 R_net 的相反数）：
    # -R_net 中日前部分：q_da*(p_da - p_rt) 取负 -> c_da: +(p_da - p_rt)? 验算：
    # R = Σ[d_da*p_da - c_da*p_da + q_real*p_rt - q_da*p_rt - f*c_r] - pen
    #   = Σ[(d_da - c_da)*(p_da - p_rt) + d_r*p_rt - c_r*(p_rt + f)] - pen
    # => J = -R = Σ[c_da*(p_da - p_rt) - d_da*(p_da - p_rt) + c_r*(p_rt + f) - d_r*p_rt + pen*e_pen]
    obj = np.zeros(n_var, dtype=float)
    obj[cd_i] = p_da - p_rt
    obj[dd_i] = -(p_da - p_rt)
    obj[cr_i] = p_rt + f
    obj[dr_i] = -p_rt
    obj[ep_i] = pen_rate

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    lb_con: list[float] = []
    ub_con: list[float] = []
    r_cnt = 0

    def add_con(c_list: list[int], v_list: list[float], lo: float, hi: float) -> None:
        nonlocal r_cnt
        for cc, vv in zip(c_list, v_list, strict=True):
            rows.append(r_cnt)
            cols.append(int(cc))
            vals.append(float(vv))
        lb_con.append(float(lo))
        ub_con.append(float(hi))
        r_cnt += 1

    # 实际执行 SOC 递推（es[t] 为第 t 步末 SOC）
    for t in range(n):
        if t == 0:
            add_con(
                [int(es_i[0]), int(cr_i[0]), int(dr_i[0])],
                [1.0, -phys.eta_c, 1.0 / phys.eta_d],
                phys.s_init, phys.s_init,
            )
        else:
            add_con(
                [int(es_i[t]), int(es_i[t - 1]), int(cr_i[t]), int(dr_i[t])],
                [1.0, -1.0, -phys.eta_c, 1.0 / phys.eta_d],
                0.0, 0.0,
            )

    # 日实际放电预算 & 日日前申报放电预算
    for s in range(0, n, spd):
        e = min(n, s + spd)
        add_con([int(dr_i[j]) for j in range(s, e)], [1.0] * (e - s), 0.0, phys.daily_dis_budget)
        add_con([int(dd_i[j]) for j in range(s, e)], [1.0] * (e - s), 0.0, phys.daily_dis_budget)

    # 实时 0-1 互斥（zr=1 充电模式）与日前 0-1 互斥（yd=1 充电模式）
    for t in range(n):
        add_con([int(cr_i[t]), int(zr_i[t])], [1.0, -p_max], -np.inf, 0.0)
        add_con([int(dr_i[t]), int(zr_i[t])], [1.0, p_max], -np.inf, p_max)
        add_con([int(cd_i[t]), int(yd_i[t])], [1.0, -p_max], -np.inf, 0.0)
        add_con([int(dd_i[t]), int(yd_i[t])], [1.0, p_max], -np.inf, p_max)

        # w_da = |q_da| 精确 Big-M 双侧夹紧（q_da 绝对值上界 M = p_max）：
        # yd=1（充电，d_da=0） => w_da = c_da = |q_da|
        # yd=0（放电，c_da=0） => w_da = d_da = |q_da|
        # yd=1 时：w_da = c_da；yd=0 时：w_da = d_da（Big-M 双侧精确夹紧，M = p_max）
        # (1) w_da - c_da + M*yd <= M
        add_con([int(wd_i[t]), int(cd_i[t]), int(yd_i[t])], [1.0, -1.0, p_max], -np.inf, p_max)
        # (2) -w_da + c_da - M*yd <= M
        add_con([int(wd_i[t]), int(cd_i[t]), int(yd_i[t])], [-1.0, 1.0, -p_max], -np.inf, p_max)
        # (3) w_da - d_da - M*yd <= 0
        add_con([int(wd_i[t]), int(dd_i[t]), int(yd_i[t])], [1.0, -1.0, -p_max], -np.inf, 0.0)
        # (4) -w_da + d_da - M*yd <= 0
        add_con([int(wd_i[t]), int(dd_i[t]), int(yd_i[t])], [-1.0, 1.0, -p_max], -np.inf, 0.0)

    # 超额偏差 e_pen 精确线性化（q_real - q_da <= e_pen + β*w_da + b_0 及反向）
    for t in range(n):
        # (d_r - c_r) - (d_da - c_da) - β*w_da - e_pen <= b_0
        add_con(
            [int(dr_i[t]), int(cr_i[t]), int(dd_i[t]), int(cd_i[t]), int(wd_i[t]), int(ep_i[t])],
            [1.0, -1.0, -1.0, 1.0, -beta, -1.0],
            -np.inf, b_abs,
        )
        # (d_da - c_da) - (d_r - c_r) - β*w_da - e_pen <= b_0
        add_con(
            [int(dr_i[t]), int(cr_i[t]), int(dd_i[t]), int(cd_i[t]), int(wd_i[t]), int(ep_i[t])],
            [-1.0, 1.0, 1.0, -1.0, -beta, -1.0],
            -np.inf, b_abs,
        )

    A = coo_matrix((vals, (rows, cols)), shape=(r_cnt, n_var)).tocsr()
    v_lb = np.concatenate([
        np.zeros(4 * n), np.full(n, phys.e_min), np.zeros(3 * n), np.zeros(n)
    ])
    v_ub = np.concatenate([
        np.full(4 * n, p_max), np.full(n, phys.e_max), np.ones(2 * n), np.full(n, np.inf), np.full(n, p_max)
    ])
    integrality = np.zeros(n_var, dtype=int)
    integrality[zr_i] = 1
    integrality[yd_i] = 1

    res = milp(
        c=obj,
        integrality=integrality,
        bounds=Bounds(v_lb, v_ub),
        constraints=LinearConstraint(A, np.asarray(lb_con, dtype=float), np.asarray(ub_con, dtype=float)),
        options={"mip_rel_gap": float(mip_rel_gap), "time_limit": float(time_limit_s)},
    )
    if not res.success or res.x is None:
        raise DispatchError(f"联合完美预见 MILP 求解失败：{res.message}")

    cd_clean = np.asarray(res.x[cd_i], dtype=float).copy()
    dd_clean = np.asarray(res.x[dd_i], dtype=float).copy()
    cd_clean[np.abs(cd_clean) < 1e-7] = 0.0
    dd_clean[np.abs(dd_clean) < 1e-7] = 0.0

    c_m = np.asarray(res.x[cr_i], dtype=float).copy()
    d_m = np.asarray(res.x[dr_i], dtype=float).copy()
    c_clean = np.zeros(n, dtype=float)
    d_clean = np.zeros(n, dtype=float)
    e_now = phys.s_init
    used_day = 0.0
    for t in range(n):
        if t % spd == 0:
            used_day = 0.0
        ce, de = project_step_feasible(float(c_m[t]), float(d_m[t]), e_now=e_now, used_dis_day_kwh=used_day, phys=phys)
        c_clean[t], d_clean[t] = ce, de
        e_now = e_now + phys.eta_c * ce - de / phys.eta_d
        used_day += de

    st = settle_two_settlement(
        d_da=dd_clean, c_da=cd_clean, d_real=d_clean, c_real=c_clean, p_da=p_da, p_rt=p_rt, cfg=cfg
    )
    obj_val = float(res.fun)
    # 最优解上 J = -R_net（容差仅含 MILP 数值精度）；若对偶界与实测因 1e-7 清微电量存在极微小差，取严格外推保护
    st["milp_obj_cost_yuan"] = obj_val
    st["linearization_consistency_yuan"] = abs((-obj_val) - float(st["r_net_settlement_yuan"]))
    mip_dual = getattr(res, "mip_dual_bound", None)
    dual_net = (-float(mip_dual)) if mip_dual is not None and math.isfinite(float(mip_dual)) else st["r_net_settlement_yuan"]
    st["dual_bound_net_yuan"] = float(max(dual_net, st["r_net_settlement_yuan"]))
    gap_val = getattr(res, "mip_gap", None)
    st["mip_gap"] = float(gap_val) if gap_val is not None else abs(obj_val - (-dual_net)) / max(1.0, abs(obj_val))
    return cd_clean, dd_clean, c_clean, d_clean, st


def solve_perfect_foresight_lp(
    phys: BatteryPhysics,
    cfg: CausalMarketConfig,
    p_da: np.ndarray,
    p_rt: np.ndarray,
    c_da: np.ndarray,
    d_da: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    r"""事后完美预见全局双结算 MILP 严格上界（不可在线实现，仅作信息价值天花板）。

    显式引入 0-1 互斥变量 ``z_t ∈ {0,1}``：``c_t ≤ P_max·z_t``、``d_t ≤ P_max·(1 − z_t)``，
    从物理根源杜绝负电价时段“同时充放空转腾 SOC 骗补贴”的非物理行为。

    上界严格性证明（MIP 对偶界）：令最小化目标 ``J = Σ[(P_RT+f)c − P_RT·d + pen·h]``，``C_DA = Σ q_da·(P_DA − P_RT)``，
    则任意可行轨迹真实双结算净收益满足精确恒等式 ``R_net = C_DA − J``。HiGHS 返回的 ``mip_dual_bound``（J 的全局下界 LB）
    给出 ``J_any ≥ LB``，故任意因果策略收益恒满足 ``R_net_any ≤ C_DA − LB``（``dual_bound_net_yuan``）。

    为避免浮点毛刺破坏 ``c·d = 0``，对 MILP 原始解先清理 ``<1e-7`` 微电量，再经解析安全盾投影后独立结算。
    """
    p_rt = np.asarray(p_rt, dtype=float).ravel()
    p_da = np.asarray(p_da, dtype=float).ravel()
    d_da_a = np.asarray(d_da, dtype=float).ravel()
    c_da_a = np.asarray(c_da, dtype=float).ravel()
    N = p_rt.size
    spd = int(round(24.0 / phys.dt_hours))
    p_max = phys.p_slot_e
    f = float(cfg.charge_extra_fee_yuan_per_kwh)
    pen_rate = float(cfg.dev_penalty_yuan_per_kwh)
    use_pen = pen_rate > 0

    n_base = 4 * N
    n_h = N if use_pen else 0
    n_var = n_base + n_h
    c_idx = np.arange(N)
    d_idx = np.arange(N, 2 * N)
    e_idx = np.arange(2 * N, 3 * N)
    z_idx = np.arange(3 * N, 4 * N)
    h_idx = np.arange(4 * N, 4 * N + n_h)

    obj = np.zeros(n_var, dtype=float)
    obj[c_idx] = p_rt + f
    obj[d_idx] = -p_rt
    if use_pen:
        obj[h_idx] = pen_rate

    rows: list[int] = []
    cols: list[int] = []
    vals: list[float] = []
    lb_con: list[float] = []
    ub_con: list[float] = []
    r = 0

    def add_con(c_list: list[int], v_list: list[float], lo: float, hi: float) -> None:
        nonlocal r
        for cc, vv in zip(c_list, v_list, strict=True):
            rows.append(r)
            cols.append(int(cc))
            vals.append(float(vv))
        lb_con.append(float(lo))
        ub_con.append(float(hi))
        r += 1

    for t in range(N):
        cl = [int(c_idx[t]), int(d_idx[t]), int(e_idx[t])]
        vl = [-phys.eta_c, 1.0 / phys.eta_d, 1.0]
        rhs = phys.s_init if t == 0 else 0.0
        if t > 0:
            cl.append(int(e_idx[t - 1]))
            vl.append(-1.0)
        add_con(cl, vl, rhs, rhs)

    for s in range(0, N, spd):
        e = min(N, s + spd)
        add_con([int(d_idx[j]) for j in range(s, e)], [1.0] * (e - s), 0.0, phys.daily_dis_budget)

    for t in range(N):
        add_con([int(c_idx[t]), int(z_idx[t])], [1.0, -p_max], -np.inf, 0.0)
        add_con([int(d_idx[t]), int(z_idx[t])], [1.0, p_max], -np.inf, p_max)

    q_da = d_da_a - c_da_a
    band = float(cfg.dev_band_ratio) * np.abs(q_da) + float(cfg.dev_band_abs_kwh)
    if use_pen:
        for t in range(N):
            add_con([int(d_idx[t]), int(c_idx[t]), int(h_idx[t])], [1.0, -1.0, -1.0], -np.inf, float(q_da[t] + band[t]))
            add_con([int(d_idx[t]), int(c_idx[t]), int(h_idx[t])], [-1.0, 1.0, -1.0], -np.inf, float(band[t] - q_da[t]))

    A = coo_matrix((vals, (rows, cols)), shape=(r, n_var)).tocsr()
    v_lb = np.concatenate([np.zeros(2 * N), np.full(N, phys.e_min), np.zeros(N), np.zeros(n_h)])
    v_ub = np.concatenate([np.full(2 * N, p_max), np.full(N, phys.e_max), np.ones(N), np.full(n_h, np.inf)])
    integrality = np.zeros(n_var, dtype=int)
    integrality[z_idx] = 1

    res = milp(
        c=obj,
        integrality=integrality,
        bounds=Bounds(v_lb, v_ub),
        constraints=LinearConstraint(A, np.asarray(lb_con, dtype=float), np.asarray(ub_con, dtype=float)),
        options={"mip_rel_gap": 1e-9, "time_limit": 120.0},
    )
    if not res.success or res.x is None:
        raise DispatchError(f"完美预见 MILP 求解失败：{res.message}")

    c_m = np.asarray(res.x[c_idx], dtype=float).copy()
    d_m = np.asarray(res.x[d_idx], dtype=float).copy()
    c_m[np.abs(c_m) < 1e-7] = 0.0
    d_m[np.abs(d_m) < 1e-7] = 0.0
    c_clean = np.zeros(N, dtype=float)
    d_clean = np.zeros(N, dtype=float)
    e_now = phys.s_init
    used_day = 0.0
    for t in range(N):
        if t % spd == 0:
            used_day = 0.0
        ce, de = project_step_feasible(float(c_m[t]), float(d_m[t]), e_now=e_now, used_dis_day_kwh=used_day, phys=phys)
        c_clean[t], d_clean[t] = ce, de
        e_now = e_now + phys.eta_c * ce - de / phys.eta_d
        used_day += de

    st = settle_two_settlement(d_da=d_da_a, c_da=c_da_a, d_real=d_clean, c_real=c_clean, p_da=p_da, p_rt=p_rt, cfg=cfg)
    c_da_const = float(np.sum(q_da * (p_da - p_rt)))
    mip_dual = getattr(res, "mip_dual_bound", None)
    dual_net = c_da_const - float(mip_dual) if mip_dual is not None and math.isfinite(float(mip_dual)) else float(st["r_net_settlement_yuan"])
    st["dual_bound_net_yuan"] = float(max(dual_net, st["r_net_settlement_yuan"]))
    st["mip_gap"] = float(getattr(res, "mip_gap", 0.0) or 0.0)
    st["milp_obj_cost_yuan"] = float(res.fun)
    st["c_da_offset_yuan"] = c_da_const
    return c_clean, d_clean, st


# ---------------------------------------------------------------------------
# PWL-ADP（分段线性基函数近似动态规划）+ 经济死区门控蒸馏策略：在线零求解器 + 跨路径向量化
# 单一事实来源（SSOT）：特征统一由 build_pwl_raw_feature 生成，在线动作统一由 pwl_action_to_net_q 映射，
# 训练/验证校准/正式回测统一调用 run_causal_rollout 与 settle_two_settlement，零手写分叉。
# ---------------------------------------------------------------------------

PWL_BASE_FEATURE_NAMES: tuple[str, ...] = (
    "const",
    "soc_rel",
    "q_da_norm",
    "z_win",
    "up_potential",
    "dn_potential",
    "rank_pct",
    "rem_day_frac",
    "used_dis_frac",
    "sin_hour",
    "cos_hour",
    "fb_spread",
    "t_peak_prox",
    "t_val_prox",
    "spread_win",
    "rem_dis_frac",
    "soc_spread_prod",
)


def build_pwl_raw_feature(
    *,
    e_now: float,
    used_dis_day_kwh: float,
    rem_day_frac: float,
    slot_hour: float,
    q_da_now: float,
    pred_win: np.ndarray,
    phys: BatteryPhysics,
    p_scale: float = 0.5,
) -> dict[str, float]:
    r"""构造 PWL-ADP 的 17 个纯因果无量纲特征（训练、推理、校准与向量化唯一来源）。

    除 SOC、日前计划与预算状态外，显式包含价格窗口的**时间顺序结构**特征：
    ``fb_spread``（前段均价 − 后段均价，指示先高后低还是先低后高）、
    ``t_peak_prox`` / ``t_val_prox``（峰/谷临近度，越接近当前时刻越趋近 1）、
    ``spread_win``（窗口预测最大波幅）及其与 SOC 的交互项 ``soc_spread_prod``。
    """
    pred = np.asarray(pred_win, dtype=float)
    if pred.size == 0:
        raise ValueError("pred_win 不能为空")
    w_len = int(pred.size)
    p_mean = float(np.mean(pred))
    p_max_w = float(np.max(pred))
    p_min_w = float(np.min(pred))
    p0 = float(pred[0])
    third = max(1, w_len // 3)
    fb_spread = (float(np.mean(pred[:third])) - float(np.mean(pred[-third:]))) / p_scale
    denom_w = max(1, w_len - 1)
    t_peak_prox = 1.0 - float(np.argmax(pred)) / denom_w if w_len > 1 else 1.0
    t_val_prox = 1.0 - float(np.argmin(pred)) / denom_w if w_len > 1 else 1.0
    spread_win = (p_max_w - p_min_w) / p_scale
    budget = phys.daily_dis_budget
    used_frac = min(1.0, max(0.0, float(used_dis_day_kwh)) / budget) if budget > 1e-12 else 0.0
    soc_rel = (float(e_now) - phys.s_init) / (phys.e_max - phys.e_min)
    return {
        "const": 1.0,
        "soc_rel": soc_rel,
        "q_da_norm": float(q_da_now) / phys.p_slot_e,
        "z_win": (p0 - p_mean) / p_scale,
        "up_potential": (p_max_w - p0) / p_scale,
        "dn_potential": (p0 - p_min_w) / p_scale,
        "rank_pct": float(np.mean(pred <= p0)),
        "rem_day_frac": min(1.0, max(0.0, float(rem_day_frac))),
        "used_dis_frac": used_frac,
        "sin_hour": math.sin(2.0 * math.pi * float(slot_hour) / 24.0),
        "cos_hour": math.cos(2.0 * math.pi * float(slot_hour) / 24.0),
        "fb_spread": fb_spread,
        "t_peak_prox": t_peak_prox,
        "t_val_prox": t_val_prox,
        "spread_win": spread_win,
        "rem_dis_frac": 1.0 - used_frac,
        "soc_spread_prod": soc_rel * spread_win,
    }


def pwl_hinge_sources(raw: dict[str, float]) -> tuple[float, ...]:
    """返回 6 个 hinge 展开的源变量（内联点积与向量化矩阵严格同序）。"""
    return (
        raw["soc_rel"],
        raw["z_win"],
        raw["fb_spread"],
        raw["spread_win"],
        raw["soc_rel"] * raw["fb_spread"],
        raw["q_da_norm"],
    )


def pwl_phi_from_raw(raw: dict[str, float]) -> np.ndarray:
    """将原始特征字典展开为 ``PWLADPPolicy.N_FEATURES = 47`` 维基向量（17 基特征 + 6×5 hinge）。"""
    knots = PWLADPPolicy.HINGE_KNOTS
    feats = [float(raw[k]) for k in PWL_BASE_FEATURE_NAMES]
    for val in pwl_hinge_sources(raw):
        v = max(-2.0, min(2.0, float(val)))
        for k in knots:
            feats.append(max(0.0, v - k))
    return np.asarray(feats, dtype=np.float64)


def causal_ar1_window_np(p_da_win: np.ndarray, p_da_now: float, p_rt_now: float, phi: float) -> np.ndarray:
    """按 ``P_DA(t+h) + phi^h·(P_RT_obs(t) − P_DA(t))`` 生成因果预测窗口（h=0 精确等于当前观测价）。"""
    arr = np.asarray(p_da_win, dtype=float)
    hs = np.arange(arr.size, dtype=float)
    return arr + np.power(phi, hs) * (float(p_rt_now) - float(p_da_now))


class PWLADPPolicy:
    r"""PWL-ADP + 经济死区门控蒸馏策略（在线零 LP/MILP 求解器）。

    默认采用**残差策略学习（``residual_mode=True``）**：不以总净电量 ``q`` 为目标（其中日前计划
    ``q_da`` 占目标方差 >99%，会淹没教师主动偏离信号），而是直接拟合教师相对日前申报的偏离量
    ``Δq_teacher = q_teacher - q_da``；在线以 ``q_hat = q_da + gain·Δq_hat(s)`` 重构动作。
    增益 ``gain`` 与死区比例 ``deadband_ratio`` 仅在独立验证价格种子上通过闭环回测以
    ``均值 - 0.5×标准误`` 稳健准则选出，测试路径绝不参与训练与选参。
    """

    HINGE_KNOTS: tuple[float, ...] = (-0.6, -0.25, 0.0, 0.25, 0.6)
    DEADBAND_CANDIDATES: tuple[float, ...] = (0.0, 0.005, 0.01, 0.02, 0.03, 0.05, 0.08)
    GAIN_CANDIDATES: tuple[float, ...] = (0.5, 1.0, 1.5, 2.5, 4.0, 6.0)
    N_FEATURES: int = 47

    def __init__(self, ridge_alpha: float = 1.0, *, residual_mode: bool = True) -> None:
        if ridge_alpha <= 0 or not math.isfinite(ridge_alpha):
            raise ValueError("ridge_alpha 必须为正有限数")
        self.ridge_alpha = float(ridge_alpha)
        self.residual_mode = bool(residual_mode)
        self.gain = 1.0
        self.deadband_ratio = 0.0
        self.deadband_calibration: list[dict[str, float]] = []
        self.train_feature_r2: float = float("nan")
        self.weights: np.ndarray | None = None

    def fit(
        self,
        features_raw: list[dict[str, float]],
        targets_q_kwh: np.ndarray,
        phys: BatteryPhysics,
        q_da_kwh: np.ndarray | None = None,
    ) -> None:
        """拟合教师净电量目标；残差模式下内部自动扣除 ``q_da_kwh`` 学习偏离量 ``Δq``。"""
        if not features_raw:
            raise ValueError("训练特征不能为空")
        X = np.vstack([pwl_phi_from_raw(d) for d in features_raw])
        y_q = np.asarray(targets_q_kwh, dtype=np.float64).ravel()
        if X.shape[0] != y_q.size:
            raise ValueError("特征行数与目标数量不一致")
        if self.residual_mode:
            if q_da_kwh is None:
                raise ValueError("residual_mode=True 时必须提供对应的日前净电量 q_da_kwh")
            q_da_arr = np.asarray(q_da_kwh, dtype=np.float64).ravel()
            if q_da_arr.size != y_q.size:
                raise ValueError("q_da_kwh 长度必须与目标数量一致")
            y = (y_q - q_da_arr) / phys.p_slot_e
        else:
            y = y_q / phys.p_slot_e
        reg = self.ridge_alpha * np.eye(X.shape[1], dtype=np.float64)
        reg[0, 0] = 1e-8
        self.weights = np.linalg.solve(X.T @ X + reg, X.T @ y)
        pred = X @ self.weights
        ss_res = float(np.sum((y - pred) ** 2))
        ss_tot = float(np.sum((y - float(np.mean(y))) ** 2))
        self.train_feature_r2 = (1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else 1.0

    def predict_raw_hat_kwh(self, raw: dict[str, float], phys: BatteryPhysics) -> float:
        """预测原始模型输出（残差模式下为未乘增益的 ``Δq_hat``，直接模式下为 ``q_hat``，单位 kWh）。"""
        if self.weights is None:
            raise RuntimeError("PWLADPPolicy 尚未拟合训练")
        return float(np.dot(pwl_phi_from_raw(raw), self.weights)) * phys.p_slot_e

    def weights_list(self, phys: BatteryPhysics) -> tuple[float, ...]:
        """返回已乘 ``p_slot_e`` 的纯 Python tuple 权重（供内联点积直接输出 kWh）。"""
        if self.weights is None:
            raise RuntimeError("PWLADPPolicy 尚未拟合训练")
        return tuple(float(v) for v in (self.weights * phys.p_slot_e))


def predict_net_q_inline(raw: dict[str, float], w: tuple[float, ...]) -> float:
    """纯 Python 标量内联点积（零 numpy 数组分配），与 pwl_phi_from_raw 列序严格一致。"""
    acc = (
        w[0] * raw.get("const", 1.0) + w[1] * raw["soc_rel"] + w[2] * raw["q_da_norm"]
        + w[3] * raw["z_win"] + w[4] * raw["up_potential"] + w[5] * raw["dn_potential"]
        + w[6] * raw["rank_pct"] + w[7] * raw["rem_day_frac"] + w[8] * raw["used_dis_frac"]
        + w[9] * raw["sin_hour"] + w[10] * raw["cos_hour"] + w[11] * raw["fb_spread"]
        + w[12] * raw["t_peak_prox"] + w[13] * raw["t_val_prox"] + w[14] * raw["spread_win"]
        + w[15] * raw["rem_dis_frac"] + w[16] * raw["soc_spread_prod"]
    )
    knots = (-0.6, -0.25, 0.0, 0.25, 0.6)
    sources = pwl_hinge_sources(raw)
    col = 17
    for val in sources:
        v = -2.0 if val < -2.0 else (2.0 if val > 2.0 else val)
        for k in knots:
            h = v - k
            if h > 0.0:
                acc += w[col] * h
            col += 1
    return acc


def pwl_action_to_net_q(
    pred_hat_kwh: float,
    q_da_now: float,
    *,
    residual_mode: bool,
    gain: float,
    deadband_kwh: float,
) -> float:
    r"""统一闭式在线动作映射：残差重构/直接预测 + 经济死区门控（标量与向量化严格同式）。

    - 残差模式（``residual_mode=True``）：拟议偏移 ``Δq = gain · pred_hat``；
    - 直接模式（``residual_mode=False``）：拟议偏移 ``Δq = pred_hat - q_da_now``；
    - 死区门控：若 ``|Δq| <= deadband_kwh``，坚守日前申报 ``q_da_now``，否则执行 ``q_da_now + Δq``。
    """
    dq = float(gain) * float(pred_hat_kwh) if residual_mode else (float(pred_hat_kwh) - float(q_da_now))
    if abs(dq) <= float(deadband_kwh):
        return float(q_da_now)
    return float(q_da_now) + dq


def run_causal_rollout(
    config: SimulationConfig,
    data: PriceProcessData,
    *,
    strategy: str,
    c_da: np.ndarray | None = None,
    d_da: np.ndarray | None = None,
    cfg: CausalMarketConfig | None = None,
    pwl_policy: PWLADPPolicy | None = None,
    base_seed: int = 2026,
    return_detail: bool = True,
    joint_bidding_oracle: bool = False,
    headroom_reserve_ratio: float | None = None,
    custom_ar1_predictor: Any | None = None,
) -> dict[str, Any]:
    r"""在给定价格实现上严格按时间因果推进执行指定策略并核算双结算净收益与物理指标。

    除 ``perfect_oracle`` 外，所有策略只通过标量 ``p_rt_obs_now = p_rt[t]`` 读取当前已揭示价格，
    绝不读取 ``p_rt[t+1:]``；返回结果中额外给出 ``decision_wall_s``（纯滚动在线决策段墙钟耗时，
    不含日前计划预生成与事后向量化结算）供公平的同口径速度对比。
    """
    p = cfg or CausalMarketConfig()
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    p_da = np.asarray(data.p_da, dtype=float).ravel()
    p_rt = np.asarray(data.p_rt, dtype=float).ravel()
    p_da_hat = np.asarray(data.p_da_hat, dtype=float).ravel()
    n = p_rt.size
    spd = p.steps_per_day
    if n != p_da.size or n != p_da_hat.size or n < spd:
        raise ValueError("价格序列长度不一致或不足一天")
    if c_da is None or d_da is None:
        if headroom_reserve_ratio is not None:
            res_ratio = float(headroom_reserve_ratio)
        else:
            res_ratio = float(p.da_headroom_reserve_ratio) if strategy == "headroom_ar1_mpc" else 0.0
        phys_da = replace(phys, power_kw=phys.power_kw * (1.0 - res_ratio)) if res_ratio > 0.0 else phys
        c_da, d_da = build_da_plan_from_forecast(phys_da, p_da_hat)
    c_da = np.asarray(c_da, dtype=float).ravel()
    d_da = np.asarray(d_da, dtype=float).ravel()
    if c_da.size != n or d_da.size != n:
        raise ValueError("日前充放电计划长度必须与价格序列一致")

    valid_keys = set(CAUSAL_STRATEGY_KEYS) | {"perfect_oracle"}
    if strategy not in valid_keys:
        raise ValueError(f"未知策略 {strategy}，可选：{sorted(valid_keys)}")
    if strategy == "pwl_adp_fast" and pwl_policy is None:
        raise ValueError("运行 pwl_adp_fast 必须传入已训练的 pwl_policy")

    t_start_all = time.perf_counter()
    if strategy == "perfect_oracle":
        if joint_bidding_oracle:
            c_da, d_da, c_real, d_real, st = solve_perfect_foresight_joint_milp(phys, p, p_da, p_rt)
        else:
            c_real, d_real, st = solve_perfect_foresight_lp(phys, p, p_da, p_rt, c_da, d_da)
        wall_all = time.perf_counter() - t_start_all
        pred_trace = np.full(n, np.nan, dtype=float)
        out_or = _package_rollout(
            phys, p, data, strategy, c_da, d_da, c_real, d_real, pred_trace,
            st, wall_all, time.perf_counter() - t_start_all, return_detail=return_detail,
        )
        out_or["summary"]["oracle_dual_bound_net_yuan"] = float(st["dual_bound_net_yuan"])
        out_or["summary"]["oracle_mip_gap"] = float(st["mip_gap"])
        return out_or

    c_real = np.zeros(n, dtype=float)
    d_real = np.zeros(n, dtype=float)
    pred_trace = np.full(n, np.nan, dtype=float)
    plan_c = np.zeros(n, dtype=float)
    plan_d = np.zeros(n, dtype=float)
    predictor_ar1 = (
        custom_ar1_predictor if custom_ar1_predictor is not None
        else CausalAR1Predictor(p_da, p.rt_ar1_phi, use_ar1=True)
    )
    predictor_da = CausalAR1Predictor(p_da, p.rt_ar1_phi, use_ar1=False)
    p_scale = 0.5

    w_inline = pwl_policy.weights_list(phys) if pwl_policy is not None else ()
    pwl_gain = float(pwl_policy.gain) if pwl_policy is not None else 1.0
    pwl_db_kwh = (float(pwl_policy.deadband_ratio) * phys.p_slot_e) if pwl_policy is not None else 0.0
    pwl_residual = bool(pwl_policy.residual_mode) if pwl_policy is not None else True

    t_dec0 = time.perf_counter()
    e_now = phys.s_init
    used_day = 0.0
    for t in range(n):
        slot = t % spd
        if slot == 0:
            used_day = 0.0

        p_rt_obs_now = float(p_rt[t])  # 只读取当前时刻标量！
        predictor_ar1.observe(t, p_rt_obs_now)
        predictor_da.observe(t, p_rt_obs_now)

        if strategy == "passive_da":
            c_req, d_req = float(c_da[t]), float(d_da[t])
            pred_trace[t] = p_rt_obs_now
        elif strategy == "pwl_adp_fast":
            day_end_excl = (t // spd + 1) * spd
            w_end = min(day_end_excl, n, t + p.horizon_n)
            pred_win = causal_ar1_window_np(p_da[t:w_end], p_da[t], p_rt_obs_now, p.rt_ar1_phi)
            q_da_now = float(d_da[t] - c_da[t])
            raw = build_pwl_raw_feature(
                e_now=e_now, used_dis_day_kwh=used_day, rem_day_frac=(spd - slot) / spd,
                slot_hour=slot * p.dt_hours, q_da_now=q_da_now, pred_win=pred_win, phys=phys, p_scale=p_scale,
            )
            pred_hat = predict_net_q_inline(raw, w_inline)
            q_net = pwl_action_to_net_q(
                pred_hat, q_da_now, residual_mode=pwl_residual, gain=pwl_gain, deadband_kwh=pwl_db_kwh
            )
            pred_trace[t] = float(pred_win[0])
            if q_net > 0.0:
                c_req, d_req = 0.0, q_net
            else:
                c_req, d_req = -q_net, 0.0
        else:
            if slot % p.reopt_n == 0:
                day_end_excl = min(n, (t // spd + 1) * spd)
                w_end = min(day_end_excl, t + p.horizon_n)
                w_len = w_end - t
                exec_n = min(p.reopt_n, w_len)
                is_day_end = w_end == day_end_excl
                q_da_win = d_da[t:w_end] - c_da[t:w_end]
                p_pred_for_vt = predictor_da.forecast(t, w_len) if strategy == "lp_mpc_da_only" else predictor_ar1.forecast(t, w_len)
                v_term = float(p.terminal_value_ratio) * max(0.0, float(np.max(p_pred_for_vt))) * phys.eta_d
                end_target = phys.s_init

                if strategy == "lp_mpc_da_only":
                    p_pred = predictor_da.forecast(t, w_len)
                    cw, dw = solve_window_deterministic_lp(
                        phys=phys, cfg=p, p_charge_pred=p_pred, p_dis_pred=p_pred,
                        e_start=e_now, used_dis_day_kwh=used_day, q_da_win=q_da_win,
                        is_day_end_in_window=is_day_end, end_soc_target=end_target,
                        terminal_value_per_internal_kwh=v_term,
                    )
                elif strategy in ("lp_mpc_ar1", "headroom_ar1_mpc"):
                    p_pred = predictor_ar1.forecast(t, w_len)
                    cw, dw = solve_window_deterministic_lp(
                        phys=phys, cfg=p, p_charge_pred=p_pred, p_dis_pred=p_pred,
                        e_start=e_now, used_dis_day_kwh=used_day, q_da_win=q_da_win,
                        is_day_end_in_window=is_day_end, end_soc_target=end_target,
                        terminal_value_per_internal_kwh=v_term,
                    )
                elif strategy == "stochastic_cvar_mpc":
                    sc_mat = sample_causal_price_scenarios(
                        p_da=p_da, t_now=t, p_rt_obs_now=p_rt_obs_now, w_end=w_end,
                        cfg=p, base_seed=base_seed,
                    )
                    cw, dw = solve_stochastic_window_lp(
                        phys=phys, cfg=p, scen_charge_pred=sc_mat, scen_dis_pred=sc_mat,
                        e_start=e_now, used_dis_day_kwh=used_day, q_da_win=q_da_win,
                        is_day_end_in_window=is_day_end, end_soc_target=end_target,
                        terminal_value_per_internal_kwh=v_term, first_stage_n=exec_n,
                    )
                else:
                    raise ValueError(f"未实现的滚动策略：{strategy}")
                plan_c[t : t + exec_n] = cw[:exec_n]
                plan_d[t : t + exec_n] = dw[:exec_n]

            c_req, d_req = float(plan_c[t]), float(plan_d[t])
            pred_trace[t] = float(predictor_ar1.forecast(t, 1)[0])

        c_exec, d_exec = project_step_feasible(
            c_req, d_req, e_now=e_now, used_dis_day_kwh=used_day, phys=phys
        )
        c_real[t] = c_exec
        d_real[t] = d_exec
        e_now = e_now + phys.eta_c * c_exec - d_exec / phys.eta_d
        used_day += d_exec

    decision_wall_s = time.perf_counter() - t_dec0
    st = settle_two_settlement(d_da=d_da, c_da=c_da, d_real=d_real, c_real=c_real, p_da=p_da, p_rt=p_rt, cfg=p)
    wall_all = time.perf_counter() - t_start_all
    return _package_rollout(
        phys, p, data, strategy, c_da, d_da, c_real, d_real, pred_trace,
        st, wall_all, decision_wall_s, return_detail=return_detail,
    )


def _package_rollout(
    phys: BatteryPhysics,
    p: CausalMarketConfig,
    data: PriceProcessData,
    strategy: str,
    c_da: np.ndarray,
    d_da: np.ndarray,
    c_real: np.ndarray,
    d_real: np.ndarray,
    pred_trace: np.ndarray,
    st: dict[str, float],
    wall_all_s: float,
    decision_wall_s: float,
    *,
    return_detail: bool,
) -> dict[str, Any]:
    soc_delta = phys.eta_c * c_real - d_real / phys.eta_d
    e_trace = phys.s_init + np.cumsum(soc_delta)
    n = len(c_real)
    spd = p.steps_per_day
    # 严格逐时重积分验证能量守恒
    e_cur = phys.s_init
    e_check = np.empty(n, dtype=float)
    max_soc_viol = 0.0
    max_power_viol = 0.0
    max_daily_viol = 0.0
    for t in range(n):
        e_cur = e_cur + phys.eta_c * float(c_real[t]) - float(d_real[t]) / phys.eta_d
        e_check[t] = e_cur
        max_soc_viol = max(max_soc_viol, phys.e_min - e_cur, e_cur - phys.e_max)
        max_power_viol = max(max_power_viol, float(c_real[t]) - phys.p_slot_e, float(d_real[t]) - phys.p_slot_e)
        if t % spd == spd - 1 or t == n - 1:
            day_s = (t // spd) * spd
            max_daily_viol = max(max_daily_viol, float(np.sum(d_real[day_s : t + 1])) - phys.daily_dis_budget)
    max_soc_viol = max(0.0, max_soc_viol)
    simul_kwh = float(np.sum(np.minimum(np.maximum(c_real, 0.0), np.maximum(d_real, 0.0))))
    energy_balance_res = float(np.max(np.abs(e_trace - e_check)))

    # 逐日净收益序列（供跨策略配对与 NPV/风险统计）
    daily_net = np.zeros(data.days, dtype=float)
    q_da = d_da - c_da
    band = float(p.dev_band_ratio) * np.abs(q_da) + float(p.dev_band_abs_kwh)
    f = float(p.charge_extra_fee_yuan_per_kwh)
    pen_vec = np.maximum(0.0, np.abs((d_real - c_real) - q_da) - band) * float(p.dev_penalty_yuan_per_kwh)
    net_vec = (d_real - c_real) * data.p_rt - q_da * (data.p_rt - data.p_da) - f * c_real - pen_vec
    daily_net = np.array([float(np.sum(net_vec[d * spd : min(n, (d + 1) * spd)])) for d in range(data.days)], dtype=float)
    daily_net_sum_gap = abs(float(np.sum(daily_net)) - float(st["r_net_settlement_yuan"]))

    summary = {
        "strategy": strategy,
        "label": STRATEGY_LABELS.get(strategy, "完美预见上界（离线 LP 不可在线实现）"),
        "net_revenue_yuan": float(st["r_net_settlement_yuan"]),
        "mean_daily_net_yuan": float(np.mean(daily_net)),
        "r_da_yuan": float(st["r_da_yuan"]),
        "r_dev_yuan": float(st["r_dev_yuan"]),
        "penalty_yuan": float(st["penalty_yuan"]),
        "excess_dev_kwh": float(st["excess_dev_kwh"]),
        "total_charge_kwh": float(np.sum(c_real)),
        "total_discharge_kwh": float(np.sum(d_real)),
        "mean_daily_efc": float(np.mean([
            np.sum(d_real[d * spd : min(n, (d + 1) * spd)]) / phys.capacity_kwh for d in range(data.days)
        ])),
        "max_soc_violation_kwh": float(max_soc_viol),
        "max_power_violation_kwh": float(max(0.0, max_power_viol)),
        "max_daily_budget_violation_kwh": float(max(0.0, max_daily_viol)),
        "simultaneous_cd_kwh": simul_kwh,
        "soc_recursion_residual_kwh": max(energy_balance_res, daily_net_sum_gap),
        "settlement_identity_residual_yuan": float(st["identity_residual_yuan"]),
        "final_soc_kwh": float(e_trace[-1]),
        "wall_all_s": float(wall_all_s),
        "decision_wall_s": float(decision_wall_s),
        "ms_per_day_decision": float(decision_wall_s * 1000.0 / data.days),
    }
    detail_df = pd.DataFrame()
    if return_detail:
        detail_df = pd.DataFrame(
            {
                "step": np.arange(n, dtype=int),
                "day": np.arange(n, dtype=int) // spd,
                "slot": np.arange(n, dtype=int) % spd,
                "hour": (np.arange(n, dtype=int) % spd) * p.dt_hours,
                "p_da": data.p_da,
                "p_rt": data.p_rt,
                "p_da_hat": data.p_da_hat,
                "p_pred_first": pred_trace,
                "c_da": c_da,
                "d_da": d_da,
                "c_real": c_real,
                "d_real": d_real,
                "q_da": d_da - c_da,
                "q_real": d_real - c_real,
                "soc_end_kwh": e_trace,
                "penalty_yuan": pen_vec,
                "net_revenue_step_yuan": net_vec,
            }
        )
    return {"summary": summary, "detail_df": detail_df, "daily_net": daily_net, "c_real": c_real, "d_real": d_real}


def run_pwl_vectorized_paths(
    config: SimulationConfig,
    paths: list[PriceProcessData],
    c_da_list: list[np.ndarray],
    d_da_list: list[np.ndarray],
    phys: BatteryPhysics,
    p: CausalMarketConfig,
    w_inline: tuple[float, ...],
    deadband_ratio: float = 0.0,
    *,
    residual_mode: bool = True,
    gain: float = 1.0,
) -> tuple[np.ndarray, float]:
    r"""跨路径向量化执行 PWL-ADP 策略（同时推进 N 条独立路径，在线零求解器）。

    时刻 ``t`` 所有 N 条路径各自的真实 SOC 与当前观测实时价组成向量做矩阵特征计算，
    特征列序与 ``build_pwl_raw_feature`` / ``pwl_phi_from_raw`` 完全一致，动作经与
    ``pwl_action_to_net_q`` 相同的死区闭式映射及向量化物理安全盾。
    返回 ``(N, n_steps)`` 实际净放电电量矩阵与纯决策段墙钟耗时秒。
    """
    n_paths = len(paths)
    if n_paths == 0:
        raise ValueError("paths 不能为空")
    n_steps = len(paths[0].p_rt)
    spd = p.steps_per_day
    p_da_mat = np.vstack([x.p_da for x in paths])
    p_rt_mat = np.vstack([x.p_rt for x in paths])
    c_da_mat = np.vstack(c_da_list)
    d_da_mat = np.vstack(d_da_list)

    e_now = np.full(n_paths, phys.s_init, dtype=float)
    used_day = np.zeros(n_paths, dtype=float)
    q_real_out = np.zeros((n_paths, n_steps), dtype=float)
    p_scale = 0.5
    w = np.asarray(w_inline, dtype=float)
    db_kwh = float(deadband_ratio) * phys.p_slot_e

    t0 = time.perf_counter()
    phi_mat = np.zeros((n_paths, PWLADPPolicy.N_FEATURES), dtype=float)
    for t in range(n_steps):
        slot = t % spd
        if slot == 0:
            used_day[:] = 0.0
        p_now = p_rt_mat[:, t]
        day_end = min(n_steps, (t // spd + 1) * spd)
        w_end = min(day_end, t + p.horizon_n)
        w_len = w_end - t
        p_da_win = p_da_mat[:, t:w_end]
        hs = np.arange(w_len, dtype=float)
        decay = np.power(p.rt_ar1_phi, hs)[None, :]
        pred_win = p_da_win + decay * (p_now - p_da_mat[:, t])[:, None]
        p0 = pred_win[:, 0]
        p_mean = np.mean(pred_win, axis=1)
        p_max_w = np.max(pred_win, axis=1)
        p_min_w = np.min(pred_win, axis=1)
        rank_pct = np.mean(pred_win <= p0[:, None], axis=1)
        third = max(1, w_len // 3)
        fb_spread = (np.mean(pred_win[:, :third], axis=1) - np.mean(pred_win[:, -third:], axis=1)) / p_scale
        denom_w = max(1, w_len - 1)
        t_peak_prox = 1.0 - np.argmax(pred_win, axis=1) / denom_w if w_len > 1 else np.ones(n_paths)
        t_val_prox = 1.0 - np.argmin(pred_win, axis=1) / denom_w if w_len > 1 else np.ones(n_paths)
        spread_win = (p_max_w - p_min_w) / p_scale

        soc_rel = (e_now - phys.s_init) / (phys.e_max - phys.e_min)
        used_frac = np.minimum(1.0, used_day / phys.daily_dis_budget)
        phi_mat[:, 0] = 1.0
        phi_mat[:, 1] = soc_rel
        phi_mat[:, 2] = (d_da_mat[:, t] - c_da_mat[:, t]) / phys.p_slot_e
        phi_mat[:, 3] = (p0 - p_mean) / p_scale
        phi_mat[:, 4] = (p_max_w - p0) / p_scale
        phi_mat[:, 5] = (p0 - p_min_w) / p_scale
        phi_mat[:, 6] = rank_pct
        phi_mat[:, 7] = (spd - slot) / spd
        phi_mat[:, 8] = used_frac
        ang = 2.0 * math.pi * (slot * p.dt_hours) / 24.0
        phi_mat[:, 9] = math.sin(ang)
        phi_mat[:, 10] = math.cos(ang)
        phi_mat[:, 11] = fb_spread
        phi_mat[:, 12] = t_peak_prox
        phi_mat[:, 13] = t_val_prox
        phi_mat[:, 14] = spread_win
        phi_mat[:, 15] = 1.0 - used_frac
        phi_mat[:, 16] = soc_rel * spread_win

        h_src = (phi_mat[:, 1], phi_mat[:, 3], phi_mat[:, 11], phi_mat[:, 14], soc_rel * fb_spread, phi_mat[:, 2])
        col = 17
        for src in h_src:
            v = np.clip(src, -2.0, 2.0)
            phi_mat[:, col] = np.maximum(0.0, v + 0.6)
            phi_mat[:, col + 1] = np.maximum(0.0, v + 0.25)
            phi_mat[:, col + 2] = np.maximum(0.0, v)
            phi_mat[:, col + 3] = np.maximum(0.0, v - 0.25)
            phi_mat[:, col + 4] = np.maximum(0.0, v - 0.6)
            col += 5

        pred_hat_mat = phi_mat @ w
        q_da_vec = d_da_mat[:, t] - c_da_mat[:, t]
        dq_vec = float(gain) * pred_hat_mat if residual_mode else (pred_hat_mat - q_da_vec)
        q_des = np.where(np.abs(dq_vec) <= db_kwh, q_da_vec, q_da_vec + dq_vec)

        d_pos = np.maximum(0.0, q_des)
        c_pos = np.maximum(0.0, -q_des)
        max_c = np.maximum(0.0, np.minimum(phys.p_slot_e, np.maximum(0.0, (phys.e_max - e_now - 1e-9) / phys.eta_c)))
        max_d = np.maximum(0.0, np.minimum(
            phys.p_slot_e,
            np.minimum(np.maximum(0.0, (e_now - phys.e_min - 1e-9) * phys.eta_d), np.maximum(0.0, phys.daily_dis_budget - used_day)),
        ))
        c_vec = np.minimum(c_pos, max_c)
        d_vec = np.minimum(d_pos, max_d)
        c_vec[c_vec < 1e-11] = 0.0
        d_vec[d_vec < 1e-11] = 0.0
        c_vec += 0.0
        d_vec += 0.0
        q_real_out[:, t] = d_vec - c_vec
        e_now = e_now + phys.eta_c * c_vec - d_vec / phys.eta_d
        used_day += d_vec

    dt_wall = time.perf_counter() - t0
    return q_real_out, dt_wall


def train_pwl_adp_policy(
    config: SimulationConfig,
    *,
    train_days: int = 18,
    seed: int = 101,
    cfg: CausalMarketConfig | None = None,
    volatility: float = 1.0,
    ridge_alpha: float = 2.0,
    residual_mode: bool = True,
) -> PWLADPPolicy:
    r"""离线训练 PWL-ADP 策略：多波动率教师蒸馏 + 独立验证集二维 ``(gain, deadband)`` 闭环校准。

    - 残差模式（默认 ``residual_mode=True``）学习教师偏离 ``Δq = q_teacher - q_da``，避免日前计划方差淹没；
    - 默认（``volatility=1.0``）采用三波动率混合教师分布（``0.7×``、``1.5×``、``1.2×`` 各 ``train_days`` 天）；
      ``volatility != 1.0`` 时仅生成单一指定波动率序列；
    - 当 ``cfg.pwl_cal_days > 0`` 时，在独立验证种子（``seed+777/778/779``，波动率 ``0.7/1.2/1.6``，各 ``pwl_cal_days`` 天）
      上**直接调用正式引擎 ``run_causal_rollout``** 对候选 ``(gain, deadband_ratio)`` 网格做闭环回测，
      按稳健目标 ``日均净收益均值 - 0.5 × 日均净收益标准误`` 选参并记录 ``policy.deadband_calibration`` 曲线。
    训练与验证价格种子均与测试路径种子严格分离，离线耗时单独统计、绝不计入在线决策耗时。
    """
    p = cfg or CausalMarketConfig()
    phys = BatteryPhysics.from_config(config, p.dt_hours)
    if abs(float(volatility) - 1.0) < 1e-12:
        gen_specs = ((int(seed), 0.7), (int(seed) + 1, 1.5), (int(seed) + 2, 1.2))
    else:
        gen_specs = ((int(seed), float(volatility)),)

    feat_list: list[dict[str, float]] = []
    y_q: list[float] = []
    y_qda: list[float] = []
    pol = PWLADPPolicy(ridge_alpha=ridge_alpha, residual_mode=residual_mode)
    spd = p.steps_per_day

    for run_seed, vol in gen_specs:
        data = generate_causal_price_process(
            days=train_days, dt_hours=p.dt_hours, seed=run_seed, volatility=vol, cfg=p
        )
        c_da, d_da = build_da_plan_from_forecast(phys, data.p_da_hat)
        teacher = run_causal_rollout(
            config, data, strategy="lp_mpc_ar1", c_da=c_da, d_da=d_da, cfg=p, return_detail=True
        )
        detail: pd.DataFrame = teacher["detail_df"]
        e_prev = phys.s_init
        used_day = 0.0
        for t in range(len(data.p_rt)):
            slot = t % spd
            if slot == 0:
                used_day = 0.0
            w_end = min(len(data.p_rt), (t // spd + 1) * spd, t + p.horizon_n)
            pred_win = causal_ar1_window_np(data.p_da[t:w_end], data.p_da[t], data.p_rt[t], p.rt_ar1_phi)
            raw = build_pwl_raw_feature(
                e_now=e_prev,
                used_dis_day_kwh=used_day,
                rem_day_frac=(spd - slot) / spd,
                slot_hour=slot * p.dt_hours,
                q_da_now=float(d_da[t] - c_da[t]),
                pred_win=pred_win,
                phys=phys,
            )
            feat_list.append(raw)
            c_exec = float(detail.loc[t, "c_real"])
            d_exec = float(detail.loc[t, "d_real"])
            y_q.append(d_exec - c_exec)
            y_qda.append(float(d_da[t] - c_da[t]))
            e_prev = e_prev + phys.eta_c * c_exec - d_exec / phys.eta_d
            used_day += d_exec

    pol.fit(feat_list, np.asarray(y_q, dtype=float), phys, q_da_kwh=np.asarray(y_qda, dtype=float))
    pol.gain = 1.0
    pol.deadband_ratio = float(p.pwl_deadband_ratio)
    pol.deadband_calibration = []

    if int(p.pwl_cal_days) > 0 and abs(float(volatility) - 1.0) < 1e-12:
        cal_paths: list[tuple[PriceProcessData, np.ndarray, np.ndarray]] = []
        for c_seed, c_vol in ((int(seed) + 777, 0.7), (int(seed) + 778, 1.2), (int(seed) + 779, 1.6)):
            d_cal = generate_causal_price_process(
                days=int(p.pwl_cal_days), dt_hours=p.dt_hours, seed=c_seed, volatility=c_vol, cfg=p
            )
            cc_da, cd_da = build_da_plan_from_forecast(phys, d_cal.p_da_hat)
            cal_paths.append((d_cal, cc_da, cd_da))

        gain_grid = PWLADPPolicy.GAIN_CANDIDATES if residual_mode else (1.0,)
        table: list[dict[str, float]] = []
        best_score = -float("inf")
        best_gain, best_db = 1.0, float(p.pwl_deadband_ratio)
        for g_cand in gain_grid:
            for db_cand in PWLADPPolicy.DEADBAND_CANDIDATES:
                pol.gain = float(g_cand)
                pol.deadband_ratio = float(db_cand)
                day_nets: list[float] = []
                pen_total = 0.0
                n_days_total = 0
                for d_cal, cc_da, cd_da in cal_paths:
                    r_c = run_causal_rollout(
                        config, d_cal, strategy="pwl_adp_fast", c_da=cc_da, d_da=cd_da,
                        cfg=p, pwl_policy=pol, return_detail=False,
                    )
                    day_nets.extend(float(v) for v in r_c["daily_net"])
                    pen_total += float(r_c["summary"]["penalty_yuan"])
                    n_days_total += len(r_c["daily_net"])
                arr_day = np.asarray(day_nets, dtype=float)
                mean_day = float(np.mean(arr_day))
                se_day = float(np.std(arr_day, ddof=1)) / math.sqrt(len(arr_day)) if len(arr_day) > 1 else 0.0
                mean_pen = pen_total / max(1, n_days_total)
                score = mean_day - 0.5 * se_day
                table.append({
                    "gain": float(g_cand),
                    "deadband_ratio": float(db_cand),
                    "val_mean_daily_yuan": mean_day,
                    "val_mean_daily_penalty_yuan": mean_pen,
                    "val_daily_se_yuan": se_day,
                    "val_robust_score": score,
                })
                if score > best_score + 1e-9:
                    best_score = score
                    best_gain, best_db = float(g_cand), float(db_cand)

        pol.gain = best_gain
        pol.deadband_ratio = best_db
        pol.deadband_calibration = table
    return pol


def _cvar95_loss_of_returns(arr: np.ndarray, alpha: float = 0.95) -> float:
    """收益的下侧 CVaR（最差 (1-α) 尾部收益均值；越小越差、越负越危险）。"""
    a = np.asarray(arr, dtype=float).ravel()
    q = float(np.quantile(a, 1.0 - alpha))
    tail = a[a <= q + 1e-12]
    return float(np.mean(tail)) if tail.size else float(q)


def run_causal_market_analysis(
    config: SimulationConfig,
    *,
    n_mc_paths: int = 16,
    days_per_path: int = 20,
    dt_hours: float = 1.0,
    volatility_tiers: tuple[float, ...] = (0.6, 1.0, 1.6),
    cfg: CausalMarketConfig | None = None,
    pwl_train_days: int = 18,
    seed: int = 2026,
    strategies: tuple[str, ...] = CAUSAL_STRATEGY_KEYS,
    run_spike_ladder: bool = True,
    spike_ladder_paths: int = 4,
    spike_ladder_days: int = 12,
    spike_magnitudes: tuple[float, ...] = (0.45, 0.90, 1.50),
) -> dict[str, Any]:
    r"""全量蒙特卡洛因果现货交易与信息价值审计分析入口（CLI / Streamlit / 示例统一调用）。

    所有因果策略（含日前功率预留策略各自的申报计划）与完美预见上界都在**完全相同的一组随机实时价格路径集**
    上评估，输出同路径配对指标、二维信息价值分解（日内操作柔性价值 vs 日前申报博弈价值）、增益瀑布桥、
    尖峰强度阶梯表与严格非预见自检。
    """
    base_cfg = cfg or CausalMarketConfig(dt_hours=dt_hours)
    if dt_hours != base_cfg.dt_hours and cfg is not None:
        raise ValueError("显式传入 cfg 时 dt_hours 参数须与 cfg.dt_hours 一致")
    p = CausalMarketConfig(**{**base_cfg.as_dict(), "dt_hours": float(dt_hours)})
    if n_mc_paths < 2 or days_per_path < 1:
        raise ValueError("n_mc_paths 须 ≥2 且 days_per_path 须 ≥1")
    for s in strategies:
        if s not in CAUSAL_STRATEGY_KEYS:
            raise ValueError(f"strategies 含未知因果策略：{s}")

    phys = BatteryPhysics.from_config(config, p.dt_hours)
    spd = p.steps_per_day

    # 1. 离线训练 PWL-ADP 蒸馏策略（训练与验证种子均与测试种子严格分离）
    t_tr0 = time.perf_counter()
    pwl_policy = train_pwl_adp_policy(
        config, train_days=pwl_train_days, seed=int(seed) + 5000, cfg=p, volatility=1.0, residual_mode=True
    )
    train_wall_s = time.perf_counter() - t_tr0

    # 2. 公共测试价格路径集（分层覆盖低/基准/高波动三档）
    tiers = tuple(float(v) for v in volatility_tiers)
    vols_path = [tiers[i % len(tiers)] for i in range(n_mc_paths)]
    paths = [
        generate_causal_price_process(
            days=days_per_path, dt_hours=p.dt_hours, seed=int(seed) + 1000 + i,
            volatility=vols_path[i], cfg=p,
        )
        for i in range(n_mc_paths)
    ]
    c_da_list, d_da_list = [], []
    for data in paths:
        c_da_p, d_da_p = build_da_plan_from_forecast(phys, data.p_da_hat)
        c_da_list.append(c_da_p)
        d_da_list.append(d_da_p)

    # 3. 各因果策略逐路径闭环执行（headroom 策略内部自生成预留功率申报计划）
    per_strat_rolls: dict[str, list[dict[str, Any]]] = {}
    strat_summary_rows: list[dict[str, Any]] = []
    strat_net_matrices: dict[str, np.ndarray] = {}
    for key in strategies:
        t_s0 = time.perf_counter()
        rolls = [
            run_causal_rollout(
                config, paths[i], strategy=key,
                c_da=(None if key == "headroom_ar1_mpc" else c_da_list[i]),
                d_da=(None if key == "headroom_ar1_mpc" else d_da_list[i]),
                cfg=p, pwl_policy=pwl_policy if key == "pwl_adp_fast" else None,
                base_seed=int(seed) + 77, return_detail=True,
            )
            for i in range(n_mc_paths)
        ]
        loop_wall = time.perf_counter() - t_s0
        per_strat_rolls[key] = rolls
        path_totals = np.array([r["summary"]["net_revenue_yuan"] for r in rolls], dtype=float)
        daily_rates = np.array([r["summary"]["mean_daily_net_yuan"] for r in rolls], dtype=float)
        strat_net_matrices[key] = path_totals
        decision_s_sum = float(sum(r["summary"]["decision_wall_s"] for r in rolls))
        strat_summary_rows.append(
            _build_strat_row(
                key, path_totals, daily_rates, rolls, loop_wall, decision_s_sum, days_per_path, n_mc_paths
            )
        )

    # 4. 物理储能完美预见上界（固定日前申报下仅优化日内实时执行，含 0-1 互斥）
    oracle_rolls = [
        run_causal_rollout(
            config, paths[i], strategy="perfect_oracle",
            c_da=c_da_list[i], d_da=d_da_list[i],
            cfg=p, joint_bidding_oracle=False, return_detail=True,
        )
        for i in range(n_mc_paths)
    ]
    oracle_totals = np.array([r["summary"]["net_revenue_yuan"] for r in oracle_rolls], dtype=float)
    oracle_daily = np.array([r["summary"]["mean_daily_net_yuan"] for r in oracle_rolls], dtype=float)
    strat_summary_rows.append(
        _build_strat_row(
            "perfect_oracle", oracle_totals, oracle_daily, oracle_rolls,
            float(sum(r["summary"]["wall_all_s"] for r in oracle_rolls)),
            float(sum(r["summary"]["wall_all_s"] for r in oracle_rolls)),
            days_per_path, n_mc_paths,
        )
    )
    summary_df = pd.DataFrame(strat_summary_rows)

    # 4b. 同申报支配审计：对每个因果策略，在其**自身实际采用的完整日前申报曲线**上求全知日内执行 MILP 上界，
    # 验证该策略总净收益绝不超过“拥有完全相同日前申报计划的完美日内执行者”（对所有策略无一例外严格成立）
    same_da_min_slack = float("inf")
    for k_s in strategies:
        for i in range(n_mc_paths):
            r_info = per_strat_rolls[k_s][i]
            if k_s == "headroom_ar1_mpc":
                phys_da_k = replace(phys, power_kw=phys.power_kw * (1.0 - float(p.da_headroom_reserve_ratio)))
                ck_da, dk_da = build_da_plan_from_forecast(phys_da_k, paths[i].p_da_hat)
            else:
                ck_da, dk_da = c_da_list[i], d_da_list[i]
            _, _, st_same = solve_perfect_foresight_lp(
                phys, p, paths[i].p_da, paths[i].p_rt, ck_da, dk_da
            )
            slack = float(st_same["r_net_settlement_yuan"]) - float(r_info["summary"]["net_revenue_yuan"])
            same_da_min_slack = min(same_da_min_slack, slack)
    if not strategies:
        same_da_min_slack = 0.0

    # 5. 跨路径向量化 PWL-ADP 吞吐与数值等价核验
    q_vec, vec_wall_s = run_pwl_vectorized_paths(
        config, paths, c_da_list, d_da_list, phys, p, pwl_policy.weights_list(phys),
        deadband_ratio=pwl_policy.deadband_ratio, residual_mode=pwl_policy.residual_mode, gain=pwl_policy.gain,
    )
    vec_diff_max = 0.0
    if "pwl_adp_fast" in per_strat_rolls:
        for i in range(n_mc_paths):
            c_s, d_s = per_strat_rolls["pwl_adp_fast"][i]["c_real"], per_strat_rolls["pwl_adp_fast"][i]["d_real"]
            q_scalar = d_s - c_s
            vec_diff_max = max(vec_diff_max, float(np.max(np.abs(q_vec[i] - q_scalar))))

    # 6. 分波动率档位收益对比表
    tier_rows: list[dict[str, Any]] = []
    for tv in tiers:
        idxs = [i for i, v in enumerate(vols_path) if abs(v - tv) < 1e-9]
        row_t: dict[str, Any] = {"波动档位（合成演示参数）": f"vol={tv:.2f}", "路径数": len(idxs)}
        for key in strategies:
            row_t[f"{STRATEGY_LABELS[key]}(日均元)"] = float(np.mean([
                per_strat_rolls[key][i]["summary"]["mean_daily_net_yuan"] for i in idxs
            ])) if idxs else float("nan")
        row_t["完美预见上界(日均元)"] = float(np.mean([oracle_daily[i] for i in idxs])) if idxs else float("nan")
        tier_rows.append(row_t)
    tier_df = pd.DataFrame(tier_rows)

    # 7. 信息价值增益瀑布桥（链式精确闭合，从现实被动基线直达联合全局上界）
    daily_means: dict[str, float] = {}
    for k in strategies:
        daily_means[k] = float(np.mean([r["summary"]["mean_daily_net_yuan"] for r in per_strat_rolls[k]]))
    daily_means["perfect_oracle"] = float(np.mean(oracle_daily))

    v_pa = daily_means.get("passive_da", next(iter(daily_means.values())))
    # 链式桥节点按固定四段业务因果顺序排列，子集运行缺项时自动跳过并严格闭合
    chain_spec = [
        ("lp_mpc_da_only", "日前价外推MPC\n净收益", "朴素MPC\n偏差惩罚反噬"),
        ("lp_mpc_ar1", "AR(1)因果MPC\n净收益", "AR(1)残差预测\n信息修正增益"),
        ("headroom_ar1_mpc", "预留+AR(1)MPC\n净收益", "10%功率预留\n协同增益"),
    ]
    bridge_steps: list[tuple[str, float, str]] = [("刚性日前执行\n被动基线", v_pa, "total")]
    prev_v = v_pa
    last_v = v_pa
    for k, lbl, dlbl in chain_spec:
        if k in daily_means:
            vk = daily_means[k]
            bridge_steps.append((dlbl, vk - prev_v, "delta"))
            bridge_steps.append((lbl, vk, "subtotal"))
            prev_v = vk
            last_v = vk
    bridge_steps.append(("剩余上帝视角\n信息余量", daily_means["perfect_oracle"] - prev_v, "delta"))
    bridge_steps.append(("完美预见日内\n物理上界", daily_means["perfect_oracle"], "total"))
    last_v = daily_means["perfect_oracle"]

    bridge_rows: list[dict[str, Any]] = []
    running = 0.0
    for name, val, kind in bridge_steps:
        if kind in ("total", "subtotal"):
            running = float(val)
            y_base, y_h = 0.0, float(val)
        else:
            y_base = running
            running += float(val)
            y_h = running - y_base
        bridge_rows.append({
            "节点": name, "类型": kind, "数值": float(val),
            "柱底": float(y_base), "柱高": float(y_h), "累计终点": float(running),
        })
    bridge_df = pd.DataFrame(bridge_rows)
    bridge_closure_res = abs(bridge_rows[-1]["累计终点"] - last_v)

    # 8. 尖峰强度阶梯实验（验证被动水平锁定、上界抬升与预留策略弹性）
    spike_rows: list[dict[str, Any]] = []
    if spike_ladder_paths < 1 or spike_ladder_days < 1:
        raise ValueError("spike_ladder_paths 与 spike_ladder_days 须 ≥1")
    if run_spike_ladder:
        lad_keys = tuple(
            k for k in ("passive_da", "lp_mpc_da_only", "lp_mpc_ar1", "headroom_ar1_mpc") if k in strategies
        )
        for sm in spike_magnitudes:
            dip_s = float(p.rt_dip_magnitude)  # 控制单一变量：深跌参数保持基准不变，仅扫描尖峰幅度
            p_s = CausalMarketConfig(**{
                **p.as_dict(), "rt_spike_magnitude": float(sm), "rt_dip_magnitude": dip_s,
            })
            l_paths = [
                generate_causal_price_process(
                    days=int(spike_ladder_days), dt_hours=p.dt_hours,
                    seed=int(seed) + 3000 + k, volatility=1.2, cfg=p_s,
                )
                for k in range(int(spike_ladder_paths))
            ]
            cc_l, cd_l = [], []
            for d_l in l_paths:
                a_c, a_d = build_da_plan_from_forecast(phys, d_l.p_da_hat)
                cc_l.append(a_c)
                cd_l.append(a_d)
            s_row: dict[str, Any] = {
                "尖峰幅度参数(合成)": float(sm),
                "深跌幅度参数(合成)": float(dip_s),
                "实测最低实时价(元/kWh)": float(min(np.min(d.p_rt) for d in l_paths)),
                "实测最高实时价(元/kWh)": float(max(np.max(d.p_rt) for d in l_paths)),
            }
            m_map: dict[str, float] = {}
            for k_l in lad_keys:
                r_l = [
                    run_causal_rollout(
                        config, l_paths[i], strategy=k_l,
                        c_da=(None if k_l == "headroom_ar1_mpc" else cc_l[i]),
                        d_da=(None if k_l == "headroom_ar1_mpc" else cd_l[i]),
                        cfg=p_s, return_detail=False,
                    )["summary"]
                    for i in range(len(l_paths))
                ]
                md_l = float(np.mean([x["mean_daily_net_yuan"] for x in r_l]))
                m_map[k_l] = md_l
                short_name = {
                    "passive_da": "被动日前日均(元)",
                    "lp_mpc_da_only": "日前价外推MPC日均(元)",
                    "lp_mpc_ar1": "AR1无预留MPC日均(元)",
                    "headroom_ar1_mpc": "预留+AR1日均(元)",
                }[k_l]
                s_row[short_name] = md_l
            ro_l = [
                run_causal_rollout(
                    config, l_paths[i], strategy="perfect_oracle", c_da=cc_l[i], d_da=cd_l[i], cfg=p_s,
                    joint_bidding_oracle=False, return_detail=False,
                )["summary"]
                for i in range(len(l_paths))
            ]
            or_l_md = float(np.mean([x["mean_daily_net_yuan"] for x in ro_l]))
            s_row["完美预见上界日均(元)"] = or_l_md
            mp_l = m_map.get("passive_da", 0.0)
            s_row["被动较上界差距(元/日)"] = or_l_md - mp_l
            if "headroom_ar1_mpc" in m_map:
                s_row["预留+AR1较被动增益(元/日)"] = m_map["headroom_ar1_mpc"] - mp_l
            if "lp_mpc_ar1" in m_map:
                s_row["AR1无预留较被动增益(元/日)"] = m_map["lp_mpc_ar1"] - mp_l
            spike_rows.append(s_row)
    spike_df = pd.DataFrame(spike_rows)

    # 9. 上界支配性硬校验与核心指标汇总
    # 固定基准申报上界支配所有共享该基准申报的因果策略；headroom 改变日前申报，由同申报上界逐路径支配
    shared_da_keys = [k for k in strategies if k != "headroom_ar1_mpc"]
    min_oracle_margin = float(min(
        oracle_totals[i] - float(strat_net_matrices[k][i])
        for k in shared_da_keys for i in range(n_mc_paths)
    )) if shared_da_keys else 0.0
    dual_bounds_per_path = np.array(
        [r["summary"]["oracle_dual_bound_net_yuan"] for r in oracle_rolls], dtype=float
    )
    min_dual_margin = float(min(
        dual_bounds_per_path[i] - float(strat_net_matrices[k][i])
        for k in shared_da_keys for i in range(n_mc_paths)
    )) if shared_da_keys else 0.0
    all_rolls = [r for k in strategies for r in per_strat_rolls[k]] + oracle_rolls
    max_phys_viol = max(
        max(
            r["summary"]["max_soc_violation_kwh"],
            r["summary"]["max_power_violation_kwh"],
            r["summary"]["max_daily_budget_violation_kwh"],
            r["summary"]["simultaneous_cd_kwh"],
        )
        for r in all_rolls
    )
    max_id_res = max(r["summary"]["settlement_identity_residual_yuan"] for r in all_rolls)
    max_eb_res = max(r["summary"]["soc_recursion_residual_kwh"] for r in all_rolls)

    speed_ref_key = "lp_mpc_ar1" if "lp_mpc_ar1" in per_strat_rolls else (strategies[0] if strategies else None)
    lp_ar1_dec_total = float(
        sum(r["summary"]["decision_wall_s"] for r in per_strat_rolls[speed_ref_key])
    ) if speed_ref_key else 0.0
    pwl_dec_total_serial = float(
        sum(r["summary"]["decision_wall_s"] for r in per_strat_rolls["pwl_adp_fast"])
    ) if "pwl_adp_fast" in per_strat_rolls else 0.0
    speedup_pwl_serial_vs_lp = lp_ar1_dec_total / pwl_dec_total_serial if pwl_dec_total_serial > 0 else 0.0
    speedup_pwl_vec_vs_lp = lp_ar1_dec_total / vec_wall_s if vec_wall_s > 0 else 0.0

    v_or = daily_means["perfect_oracle"]
    summary: dict[str, Any] = {
        "n_mc_paths": int(n_mc_paths),
        "days_per_path": int(days_per_path),
        "total_days_evaluated": int(n_mc_paths * days_per_path),
        "total_decision_steps_per_strategy": int(n_mc_paths * days_per_path * spd),
        "dt_hours": float(p.dt_hours),
        "volatility_tiers": list(tiers),
        "seed": int(seed),
        "price_source_note": CAUSAL_MARKET_SOURCE_LABEL,
        "pwl_train_days": int(pwl_train_days),
        "pwl_train_wall_s": float(train_wall_s),
        "pwl_train_r2": float(pwl_policy.train_feature_r2),
        "pwl_residual_mode": bool(pwl_policy.residual_mode),
        "pwl_gain_calibrated": float(pwl_policy.gain),
        "pwl_deadband_calibrated": float(pwl_policy.deadband_ratio),
        "v_passive_mean_daily_yuan": daily_means.get("passive_da", float("nan")),
        "v_lp_da_only_mean_daily_yuan": daily_means.get("lp_mpc_da_only", float("nan")),
        "v_lp_ar1_mean_daily_yuan": daily_means.get("lp_mpc_ar1", float("nan")),
        "v_headroom_mean_daily_yuan": daily_means.get("headroom_ar1_mpc", float("nan")),
        "v_stoch_mean_daily_yuan": daily_means.get("stochastic_cvar_mpc", float("nan")),
        "v_pwl_mean_daily_yuan": daily_means.get("pwl_adp_fast", float("nan")),
        "v_oracle_mean_daily_yuan": v_or,
        "oracle_dual_bound_mean_daily_yuan": float(np.mean(dual_bounds_per_path / days_per_path)),
        "oracle_max_mip_gap": float(max(r["summary"]["oracle_mip_gap"] for r in oracle_rolls)),
        "same_da_perfect_min_slack_yuan": float(same_da_min_slack),
        "gain_ar1_vs_passive_yuan_per_day": daily_means.get("lp_mpc_ar1", float("nan")) - daily_means.get("passive_da", float("nan")),
        "gain_ar1_vs_daonly_yuan_per_day": daily_means.get("lp_mpc_ar1", float("nan")) - daily_means.get("lp_mpc_da_only", float("nan")),
        "gain_headroom_vs_passive_yuan_per_day": daily_means.get("headroom_ar1_mpc", float("nan")) - daily_means.get("passive_da", float("nan")),
        "gain_headroom_vs_ar1_yuan_per_day": daily_means.get("headroom_ar1_mpc", float("nan")) - daily_means.get("lp_mpc_ar1", float("nan")),
        "gain_pwl_vs_passive_yuan_per_day": daily_means.get("pwl_adp_fast", float("nan")) - daily_means.get("passive_da", float("nan")),
        "win_ar1_vs_passive_pct": float(np.mean([
            per_strat_rolls["lp_mpc_ar1"][i]["summary"]["mean_daily_net_yuan"] > per_strat_rolls["passive_da"][i]["summary"]["mean_daily_net_yuan"]
            for i in range(n_mc_paths)
        ]) * 100.0) if ("lp_mpc_ar1" in per_strat_rolls and "passive_da" in per_strat_rolls) else float("nan"),
        "win_headroom_vs_passive_pct": float(np.mean([
            per_strat_rolls["headroom_ar1_mpc"][i]["summary"]["mean_daily_net_yuan"] > per_strat_rolls["passive_da"][i]["summary"]["mean_daily_net_yuan"]
            for i in range(n_mc_paths)
        ]) * 100.0) if ("headroom_ar1_mpc" in per_strat_rolls and "passive_da" in per_strat_rolls) else float("nan"),
        "win_ar1_vs_daonly_pct": float(np.mean([
            per_strat_rolls["lp_mpc_ar1"][i]["summary"]["mean_daily_net_yuan"] > per_strat_rolls["lp_mpc_da_only"][i]["summary"]["mean_daily_net_yuan"]
            for i in range(n_mc_paths)
        ]) * 100.0) if ("lp_mpc_ar1" in per_strat_rolls and "lp_mpc_da_only" in per_strat_rolls) else float("nan"),
        "intraday_flexibility_value_yuan_per_day": v_or - daily_means.get("passive_da", float("nan")),
        "capture_ratio_lp_ar1_from_passive": ((daily_means["lp_mpc_ar1"] - daily_means["passive_da"]) / (v_or - daily_means["passive_da"])) if ("lp_mpc_ar1" in daily_means and "passive_da" in daily_means and abs(v_or - daily_means.get("passive_da", 0.0)) > 1e-9) else float("nan"),
        "capture_ratio_headroom_from_passive": ((daily_means["headroom_ar1_mpc"] - daily_means["passive_da"]) / (v_or - daily_means["passive_da"])) if ("headroom_ar1_mpc" in daily_means and "passive_da" in daily_means and abs(v_or - daily_means.get("passive_da", 0.0)) > 1e-9) else float("nan"),
        "bridge_closure_residual_yuan": float(bridge_closure_res),
        "oracle_min_margin_vs_causal_yuan": min_oracle_margin,
        "oracle_min_dual_margin_vs_causal_yuan": float(min_dual_margin),
        "max_physical_violation": float(max_phys_viol),
        "max_settlement_identity_residual_yuan": float(max_id_res),
        "max_soc_recursion_residual_kwh": float(max_eb_res),
        "pwl_vec_vs_serial_max_q_diff_kwh": float(vec_diff_max),
        "lp_ar1_decision_total_wall_s": float(lp_ar1_dec_total),
        "pwl_serial_decision_total_wall_s": float(pwl_dec_total_serial),
        "pwl_vectorized_decision_wall_s": float(vec_wall_s),
        "speedup_pwl_serial_vs_lp_ar1_decision": float(speedup_pwl_serial_vs_lp),
        "speedup_pwl_vectorized_vs_lp_ar1_decision": float(speedup_pwl_vec_vs_lp),
        "lp_ar1_ms_per_day_decision": float(np.mean([r["summary"]["ms_per_day_decision"] for r in per_strat_rolls["lp_mpc_ar1"]])) if "lp_mpc_ar1" in per_strat_rolls else float("nan"),
        "pwl_ms_per_day_decision_serial": float(np.mean([r["summary"]["ms_per_day_decision"] for r in per_strat_rolls["pwl_adp_fast"]])) if "pwl_adp_fast" in per_strat_rolls else float("nan"),
        "pwl_ms_per_day_vectorized_amortized": float(vec_wall_s * 1000.0 / (n_mc_paths * days_per_path)),
        "spike_ladder_enabled": bool(run_spike_ladder),
    }

    ref_roll = per_strat_rolls.get("passive_da") or per_strat_rolls.get(strategies[0] if strategies else "")
    cmp_key = "headroom_ar1_mpc" if "headroom_ar1_mpc" in per_strat_rolls else ("lp_mpc_ar1" if "lp_mpc_ar1" in per_strat_rolls else (strategies[0] if strategies else None))
    diffs = []
    for i in range(n_mc_paths):
        base_v = ref_roll[i]["summary"]["net_revenue_yuan"] if ref_roll else 0.0
        top_v = per_strat_rolls[cmp_key][i]["summary"]["net_revenue_yuan"] if cmp_key else base_v
        diffs.append((top_v - base_v, i))
    best_i = max(diffs, key=lambda x: x[0])[1]
    summary["showcase_path_index"] = int(best_i)
    summary["showcase_path_volatility"] = float(vols_path[best_i])
    detail_merged = _build_showcase_detail(phys, p, paths[best_i], per_strat_rolls, best_i, spd)

    nonanticipation_max_diff = run_nonanticipation_self_check(
        config, days=10, dt_hours=p.dt_hours, cut_step=120, cfg=p, pwl_policy=pwl_policy, seed=int(seed) + 909
    )
    summary["nonanticipation_max_action_diff"] = float(nonanticipation_max_diff)

    assumptions = [
        "所有价格序列均为合成演示数据（典型峰谷基线 + 日前申报误差 + AR(1) 实时残差 + 稀疏尖峰/深跌），非任何省份电力交易中心实录出清价，参数非真实市场统计估计值。",
        "双结算与免考带考核：日前净电量 q_da = d_da - c_da 按 P_DA 结算，偏差 (q_real - q_da) 按 P_RT 结算，超出免考带 β|q_da| + b_0 的部分按考核单价计费；充电附加费单列并与等价式及 spot_mpc 三方对账。",
        "信息集假设：日前预测 P_DA_hat 在 D-1 已知并据此锁定日前申报计划；日前出清价 P_DA 于 D 日运行前公布（D 日整天已知），日内仅未来实时价 P_RT(t+h) 未知；因果策略每步只读取当前时刻标量 P_RT[t]，非预见自检篡改未来 P_RT 验证前段动作零差异。",
        "滚动窗口截断于当日 24:00（horizon_hours 默认 24），日末 SOC 采用高惩罚软约束（保证零动作可行、避免短视末端）与非日末窗口终端电量价值项；所有策略动作均经解析物理安全盾，严格满足 SOC、功率、日放电预算与充放互斥。",
        "日前功率预留策略（headroom_ar1_mpc）在日前申报阶段将可申报功率上限设为 P_max×(1−da_headroom_reserve_ratio)（默认预留 10%），剩余功率裕度交由日内 AR(1) 残差 MPC 按实时已观测价格自主释放；其日前申报计划与基准计划不同，双结算考核按各自实际日前申报 q_da 独立核算。",
        "完美预见上界采用物理储能口径：在基准日前申报曲线下、事后已知全天真实 P_RT 并以 0-1 互斥 MILP 全局优化日内充放（mip_rel_gap=1e-9），MIP 对偶下界给出严格上界；同时逐策略验证同申报支配（每个因果策略收益均不超过其自身申报曲线下全知日内 MILP 上界，same_da_perfect_min_slack_yuan ≥ -1e-3）。另提供 joint_bidding_oracle 联合申报研究函数，揭示考核费率过低时日前虚报+实时反向平仓的虚拟投标套利机制，该口径不计入正式物理收益基准。",
        "PWL-ADP 策略采用残差蒸馏（学习目标为教师偏移 Δq 而非含大基量的 q）+ 47 维物理时间结构 hinge 特征 + 经济死区门控；增益与死区仅在独立验证种子上闭环校准，测试集不参与选参。实测教师偏离可解释度有限（R²_Δ 较小），蒸馏学生的真实定位是以零在线求解器的高速近似日前计划执行，而非夸大超额收益。",
        "财务口径为现货交易净结算收益（全投资税前，未计投资回收、所得税或容量/辅助服务叠加）；完美预见上界含事后全信息，现实不可在线实现，仅作信息价值审计天花板；模型指标以实际运行为准。",
    ]

    return {
        "summary": summary,
        "strategy_df": summary_df,
        "bridge_df": bridge_df,
        "tier_df": tier_df,
        "spike_ladder_df": spike_df,
        "detail_df": detail_merged,
        "pwl_calibration_df": pd.DataFrame(pwl_policy.deadband_calibration),
        "assumptions": assumptions,
        "config_dict": p.as_dict(),
        "pwl_weights": None if pwl_policy.weights is None else pwl_policy.weights.tolist(),
    }





def _build_strat_row(
    key: str,
    path_totals: np.ndarray,
    daily_rates: np.ndarray,
    rolls: list[dict[str, Any]],
    loop_wall: float,
    decision_s_sum: float,
    days_per_path: int,
    n_mc_paths: int,
) -> dict[str, Any]:
    daily_flat = np.concatenate([r["daily_net"] for r in rolls]) if rolls[0]["daily_net"].size else np.array([0.0])
    return {
        "策略键": key,
        "策略名称": STRATEGY_LABELS.get(key, "完美预见上界（离线不可实现）"),
        "路径数": n_mc_paths,
        "每路径天数": days_per_path,
        "路径总净收益均值(元)": float(np.mean(path_totals)),
        "日均净收益均值(元/日)": float(np.mean(daily_rates)),
        "日均净收益中位数(元/日)": float(np.median(daily_rates)),
        "日均净收益P5(元/日)": float(np.quantile(daily_rates, 0.05)),
        "日均收益CVaR95(元/日)": _cvar95_loss_of_returns(daily_rates, 0.95),
        "日度净收益P5(全部日)": float(np.quantile(daily_flat, 0.05)),
        "日度收益CVaR95(全部日)": _cvar95_loss_of_returns(daily_flat, 0.95),
        "日均考核罚款(元/日)": float(np.mean([r["summary"]["penalty_yuan"] / days_per_path for r in rolls])),
        "日均EFC": float(np.mean([r["summary"]["mean_daily_efc"] for r in rolls])),
        "纯决策累计耗时(s)": float(decision_s_sum),
        "全流程累计耗时(s)": float(loop_wall),
        "平均每路径耗时(ms)": float(loop_wall * 1000.0 / n_mc_paths),
        "物理最大残差": float(max(
            max(r["summary"]["max_soc_violation_kwh"], r["summary"]["max_power_violation_kwh"],
                r["summary"]["max_daily_budget_violation_kwh"], r["summary"]["simultaneous_cd_kwh"])
            for r in rolls
        )),
    }


def _build_showcase_detail(
    phys: BatteryPhysics,
    p: CausalMarketConfig,
    data: PriceProcessData,
    per_strat_rolls: dict[str, list[dict[str, Any]]],
    path_i: int,
    spd: int,
) -> pd.DataFrame:
    """构建代表路径前 5 天的逐时展示明细（含各策略净电量、SOC 与累计净结算收益，兼容策略子集）。"""
    base_key = "lp_mpc_ar1" if "lp_mpc_ar1" in per_strat_rolls else next(iter(per_strat_rolls))
    show_len = min(len(data.p_rt), 5 * spd)
    df = per_strat_rolls[base_key][path_i]["detail_df"].iloc[:show_len].copy()

    f = float(p.charge_extra_fee_yuan_per_kwh)
    p_da = df["p_da"].to_numpy()
    p_rt = df["p_rt"].to_numpy()
    pen_rate = float(p.dev_penalty_yuan_per_kwh)

    col_alias = {
        "passive_da": "passive",
        "lp_mpc_da_only": "da_only",
        "lp_mpc_ar1": "ar1",
        "headroom_ar1_mpc": "headroom",
        "stochastic_cvar_mpc": "stoch",
        "pwl_adp_fast": "pwl",
    }
    for k, short in col_alias.items():
        if k not in per_strat_rolls:
            continue
        det_k = per_strat_rolls[k][path_i]["detail_df"].iloc[:show_len]
        q_da_k = det_k["q_da"].to_numpy()
        band_k = float(p.dev_band_ratio) * np.abs(q_da_k) + float(p.dev_band_abs_kwh)
        c_k = per_strat_rolls[k][path_i]["c_real"][:show_len]
        d_k = per_strat_rolls[k][path_i]["d_real"][:show_len]
        q_k = d_k - c_k
        net_k = q_k * p_rt - q_da_k * (p_rt - p_da) - f * c_k - np.maximum(0.0, np.abs(q_k - q_da_k) - band_k) * pen_rate
        df[f"c_{short}"] = c_k
        df[f"d_{short}"] = d_k
        df[f"soc_{short}"] = phys.s_init + np.cumsum(phys.eta_c * c_k - d_k / phys.eta_d)
        df[f"net_{short}"] = net_k
        df[f"cum_net_{short}"] = np.cumsum(net_k)
    if "cum_net_ar1" not in df.columns:
        df["cum_net_ar1"] = df.get("cum_net_passive", pd.Series(np.zeros(show_len), index=df.index))
    return df


def run_nonanticipation_self_check(
    config: SimulationConfig,
    *,
    days: int = 10,
    dt_hours: float = 1.0,
    cut_step: int = 120,
    cfg: CausalMarketConfig | None = None,
    pwl_policy: PWLADPPolicy | None = None,
    seed: int = 909,
) -> float:
    r"""非预见性数学不变量自检：篡改 t_cut 之后的真实实时价格，验证前半段动作逐位不变。

    对全部六类因果策略分别独立运行两次（第二次仅将 ``p_rt[cut_step:]`` 替换为大幅异变价格，
    ``p_da`` 保持不变——日前价在 D 日整天已知不属于未来实时泄漏），返回前 ``cut_step`` 步
    ``(c_real, d_real)`` 跨全部策略的最大绝对差异。严格非预见实现应返回 ``0.0``。
    """
    p = cfg or CausalMarketConfig(dt_hours=dt_hours)
    if cut_step <= 0 or cut_step >= days * p.steps_per_day:
        raise ValueError("cut_step 必须在 (0, 总步数) 内")
    d1 = generate_causal_price_process(days=days, dt_hours=p.dt_hours, seed=int(seed), volatility=1.0, cfg=p)
    d2_p_rt = d1.p_rt.copy()
    # 大幅篡改未来真实实时价（±3 元/kWh 量级剧烈变化）
    alt = np.linspace(3.0, -3.0, len(d2_p_rt) - cut_step)
    d2_p_rt[cut_step:] = d2_p_rt[cut_step:] + alt
    d2 = PriceProcessData(p_da=d1.p_da.copy(), p_rt=d2_p_rt, p_da_hat=d1.p_da_hat.copy(), seed=d1.seed, days=d1.days)

    phys = BatteryPhysics.from_config(config, p.dt_hours)
    c_da, d_da = build_da_plan_from_forecast(phys, d1.p_da_hat)
    pol = pwl_policy
    if pol is None:
        # 轻量构造一个固定权重策略用于自检（无需重新训练，只验证决策非预见性）
        pol = PWLADPPolicy()
        pol.weights = np.linspace(0.2, -0.3, PWLADPPolicy.N_FEATURES, dtype=float)

    max_diff = 0.0
    for key in CAUSAL_STRATEGY_KEYS:
        cc_in = None if key == "headroom_ar1_mpc" else c_da
        dd_in = None if key == "headroom_ar1_mpc" else d_da
        r1 = run_causal_rollout(config, d1, strategy=key, c_da=cc_in, d_da=dd_in, cfg=p, pwl_policy=pol, base_seed=seed, return_detail=False)
        r2 = run_causal_rollout(config, d2, strategy=key, c_da=cc_in, d_da=dd_in, cfg=p, pwl_policy=pol, base_seed=seed, return_detail=False)
        diff_c = float(np.max(np.abs(r1["c_real"][:cut_step] - r2["c_real"][:cut_step])))
        diff_d = float(np.max(np.abs(r1["d_real"][:cut_step] - r2["d_real"][:cut_step])))
        max_diff = max(max_diff, diff_c, diff_d)
    return max_diff

