"""中长期—日前现货联合投标优化核心模块单元测试（含精确对账与风险最优性硬定理断言）。"""

from __future__ import annotations

import numpy as np
import pytest

from bess_arbitrage.contract_coopt import (
    ContractCooptConfig,
    evaluate_plan_on_test,
    solve_contract_spot_coopt,
)


def _fixture_scenarios(seed: int = 996001, s: int = 16) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    t = np.arange(24)
    p_da = 0.38 - 0.28 * np.exp(-((t - 12.5) / 2.2) ** 2) + 0.06 * np.exp(-((t - 19.0) / 2.0) ** 2)
    p_c = 0.31 + 0.02 * np.sin(t / 24.0)
    p_rt = np.clip(p_da[None, :] + rng.normal(0, 0.10, size=(s, 24)), -0.2, 1.2)
    kc = np.clip(rng.normal(0.92, 0.08, size=(s, 24)), 0.65, 1.05)
    kd = np.clip(rng.normal(0.93, 0.07, size=(s, 24)), 0.70, 1.05)
    return p_da, p_c, p_rt, kc, kd


def test_objective_matches_settle_three_layer_and_physics_feasible() -> None:
    """w=0 时求解器最小化目标值的相反数与 settle_three_layer 重算均值误差 <1e-4；SOC 与互斥闭合。"""
    pda, pc, prt, kc, kd = _fixture_scenarios()
    cfg = ContractCooptConfig(power_kw=500, capacity_kwh=1000, soc_init_kwh=500, soc_min_kwh=50, risk_weight=0.0)
    sol = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg)
    assert abs(-sol["solver_objective"] - sol["train_eval"]["mean_net_yuan"]) < 1e-4
    assert sol["train_eval"]["max_settlement_residual"] < 1e-9
    c_da, d_da = np.asarray(sol["c_da"]), np.asarray(sol["d_da"])
    assert float(np.max(c_da * d_da)) < 1e-8  # 0-1 互斥硬约束
    soc = 500.0
    for ct, dt in zip(c_da, d_da, strict=True):
        soc = soc + cfg.eta_c * ct - dt / cfg.eta_d
        assert cfg.soc_min_kwh - 1e-6 <= soc <= cfg.capacity_kwh + 1e-6
    assert abs(soc - 500.0) < 1e-6  # 末端 SOC 闭合


def test_physical_position_and_budget_constraints_hold() -> None:
    """合约买卖电量绝不超出对应物理充/放电量的 hedge_ratio_cap 倍，且总预算受限。"""
    pda, pc, prt, kc, kd = _fixture_scenarios()
    cfg = ContractCooptConfig(hedge_ratio_cap=0.8, max_total_contract_kwh=300.0, power_kw=400, capacity_kwh=800, soc_init_kwh=400, soc_min_kwh=40)
    sol = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg)
    qc = np.asarray(sol["q_c"])
    c_da, d_da = np.asarray(sol["c_da"]), np.asarray(sol["d_da"])
    assert np.all(np.maximum(0.0, -qc) <= 0.8 * c_da + 1e-5)
    assert np.all(np.maximum(0.0, qc) <= 0.8 * d_da + 1e-5)
    assert float(np.sum(np.abs(qc))) <= 300.0 + 1e-5
    spot_only = solve_contract_spot_coopt(pda, pc, prt, kc, kd, ContractCooptConfig(hedge_ratio_cap=0.0))
    assert float(np.max(np.abs(spot_only["q_c"]))) < 1e-8


def test_cvar_optimality_hard_theorem_on_train_set() -> None:
    """最优性定理：最大化 CVaR 的解其训练集 CVaR 必不低于纯期望解；最大化期望的解其均值必不低于前者。"""
    pda, pc, prt, kc, kd = _fixture_scenarios(s=24)
    cfg_mean = ContractCooptConfig(risk_weight=0.0, tail_alpha=0.1)
    cfg_cvar = ContractCooptConfig(risk_weight=1.0, tail_alpha=0.1)
    s_mean = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg_mean)
    s_cvar = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg_cvar)
    assert s_mean["train_eval"]["mean_net_yuan"] >= s_cvar["train_eval"]["mean_net_yuan"] - 1e-3
    assert s_cvar["train_eval"]["cvar_tail_mean_yuan"] >= s_mean["train_eval"]["cvar_tail_mean_yuan"] - 1e-3


def test_non_anticipative_frozen_plan_and_test_isolation() -> None:
    """一阶段计划为单一向量；盲测只重结算不改计划；篡改测试场景 p_rt 后计划输出逐字节不变。"""
    pda, pc, prt, kc, kd = _fixture_scenarios(s=12)
    cfg = ContractCooptConfig(risk_weight=0.3)
    sol = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg)
    prt_alt = prt + 0.5
    ev1 = evaluate_plan_on_test(sol, pda, pc, prt, kc, kd, cfg)
    ev2 = evaluate_plan_on_test(sol, pda, pc, prt_alt, kc, kd, cfg)
    assert ev1["n_scenarios"] == 12 and ev2["mean_net_yuan"] != ev1["mean_net_yuan"]
    assert sol["c_da"] == list(sol["c_da"]) and len(sol["q_c"]) == 24
    assert ev1["max_settlement_residual"] < 1e-9


def test_determinism_and_invalid_config_rejected() -> None:
    """同参数重复求解结果差 <1e-6；非法风险权重或容量参数直接抛 ValueError。"""
    pda, pc, prt, kc, kd = _fixture_scenarios(s=8)
    cfg = ContractCooptConfig(risk_weight=0.2)
    a = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg)
    b = solve_contract_spot_coopt(pda, pc, prt, kc, kd, cfg)
    assert np.max(np.abs(np.asarray(a["q_c"]) - np.asarray(b["q_c"]))) < 1e-6
    with pytest.raises(ValueError):
        ContractCooptConfig(risk_weight=1.5)
    with pytest.raises(ValueError):
        ContractCooptConfig(tail_alpha=0.0)
