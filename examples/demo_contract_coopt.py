#!/usr/bin/env python3
"""联合投标优化示例：官方真实均价剖面下求解“合约+现货”两阶段 MILP 并与拍脑袋锁 50% 做盲测对比。

运行方式（无需网络，约 2 秒）：
    python examples/demo_contract_coopt.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from bess_arbitrage.contract_coopt import (  # noqa: E402
    ContractCooptConfig,
    evaluate_plan_on_test,
    solve_contract_spot_coopt,
)
from bess_arbitrage.contract_settlement import build_charge_contract_positions  # noqa: E402
from bess_arbitrage.real_price_data import load_sd_official_profile  # noqa: E402


def make_scenarios(seed: int, n: int, p_da: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """构造显式半合成场景：官方日前价 + AR(1) 实时偏差与尖峰 + 充放电履约率偏离。"""
    rng = np.random.default_rng(seed)
    innov = rng.normal(0.0, 0.12 * 0.45, size=(n, p_da.size))
    ar = np.zeros((n, p_da.size))
    for t in range(p_da.size):
        ar[:, t] = innov[:, t] if t == 0 else 0.65 * ar[:, t - 1] + innov[:, t]
    spikes = (rng.random((n, p_da.size)) < 0.04) * rng.uniform(0.25, 0.65, size=(n, p_da.size))
    prt = np.clip(p_da[None, :] + ar + spikes, -0.20, 1.80)
    kc = np.clip(rng.normal(0.93, 0.08, size=(n, p_da.size)), 0.65, 1.05)
    kd = np.clip(rng.normal(0.94, 0.07, size=(n, p_da.size)), 0.70, 1.05)
    return prt, kc, kd


def main() -> None:
    sd = load_sd_official_profile()
    p_da = np.asarray(sd["da_yuan_kwh"], dtype=float)
    p_c = np.asarray(sd["lt_yuan_kwh"], dtype=float)
    tr = make_scenarios(996000, 24, p_da)
    te = make_scenarios(996100, 64, p_da)
    base = ContractCooptConfig(power_kw=500, capacity_kwh=1000, soc_init_kwh=500, soc_min_kwh=50)

    spot = solve_contract_spot_coopt(p_da, p_c, *tr, ContractCooptConfig(power_kw=500, capacity_kwh=1000, soc_init_kwh=500, soc_min_kwh=50, hedge_ratio_cap=0.0, risk_weight=0.0))
    co = solve_contract_spot_coopt(p_da, p_c, *tr, ContractCooptConfig(power_kw=500, capacity_kwh=1000, soc_init_kwh=500, soc_min_kwh=50, hedge_ratio_cap=1.0, max_total_contract_kwh=1200, risk_weight=0.5))

    print("示例（官方真实月均价 + 半合成扰动，演示用）— 独立盲测 64 场景结算结果：")
    for label, cd, dd, qc in [
        ("纯现货 w=0", spot["c_da"], spot["d_da"], [0.0] * 24),
        ("拍脑袋锁50%充电", spot["c_da"], spot["d_da"], build_charge_contract_positions(spot["c_da"], None, 0.5).tolist()),
        ("联合CVaR w=0.5", co["c_da"], co["d_da"], co["q_c"]),
    ]:
        ev = evaluate_plan_on_test({"c_da": cd, "d_da": dd, "q_c": qc}, p_da, p_c, *te, base)
        print(f"  {label:16s}: 均值 {ev['mean_net_yuan']:6.2f} 元 | std {ev['std_net_yuan']:5.2f} 元 | CVaR {ev['cvar_tail_mean_yuan']:6.2f} 元 | 合约量 {ev['contract_energy_abs_kwh']:6.1f} kWh | 残差 {ev['max_settlement_residual']:.1e}")


if __name__ == "__main__":
    main()
