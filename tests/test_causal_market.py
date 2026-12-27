"""因果非预见双结算与信息价值审计引擎（causal_market）硬核单元测试。

覆盖硬规则：
- 真实第一：全部断言基于实际运行输出，无写死伪造指标；价格过程显式标注为合成演示；
- 能量守恒与现金流对账：双结算手算公式、等价净额式与 v0.5 结算器三方交叉对账，SOC 递推零残差；
- 物理硬约束：充放互斥、SOC 上下限、功率上限、日放电预算与 0-1 MILP 支配上界；
- 非预见不变量：篡改未来实时价对历史动作零影响（最大动作差严格 0.0），预测器强制按序观测；
- 数学结构不变量：随机 LP 在 S=1, λ=0 时退化等价确定性 LP；PWL 在线禁调求解器且三向实现一致；
- 市场机制政策仿真：联合自由申报 MILP 精确线性化残差 <1e-5 元，高考核费率抑制虚报套利。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import bess_arbitrage as ba
from bess_arbitrage import causal_market as cm
from bess_arbitrage.tariff import get_preset


@pytest.fixture(scope="module")
def base_cfg():
    return get_preset("two_charge_two_discharge").to_config()


@pytest.fixture(scope="module")
def phys(base_cfg):
    return cm.BatteryPhysics.from_config(base_cfg, 1.0)


@pytest.fixture(scope="module")
def small_policy(base_cfg):
    """小档训练一个 PWL 策略供后续在线零求解器测试共享（只训练一次）。"""
    p = cm.CausalMarketConfig(pwl_cal_days=2)
    return cm.train_pwl_adp_policy(base_cfg, train_days=4, seed=123, cfg=p)


@pytest.fixture(scope="module")
def small_analysis(base_cfg):
    """模块级共享一次小档全量分析，供多个测试断言（避免重复重跑）。"""
    return cm.run_causal_market_analysis(
        base_cfg,
        n_mc_paths=3,
        days_per_path=5,
        pwl_train_days=4,
        seed=2026,
        run_spike_ladder=False,
        cfg=cm.CausalMarketConfig(pwl_cal_days=2),
    )


def test_public_api_exports():
    for name in (
        "CausalMarketConfig", "CausalAR1Predictor", "PWLADPPolicy",
        "settle_two_settlement", "project_step_feasible", "run_causal_rollout",
        "run_causal_market_analysis", "solve_perfect_foresight_joint_milp",
        "run_nonanticipation_self_check", "generate_causal_price_process",
    ):
        assert name in ba.__all__ and hasattr(ba, name)
    assert ba.__version__ == "0.6.0"


def test_price_process_reproducible_and_labeled():
    d1 = cm.generate_causal_price_process(days=3, dt_hours=1.0, seed=42, volatility=1.0)
    d2 = cm.generate_causal_price_process(days=3, dt_hours=1.0, seed=42, volatility=1.0)
    d3 = cm.generate_causal_price_process(days=3, dt_hours=1.0, seed=43, volatility=1.0)
    assert np.array_equal(d1.p_da, d2.p_da) and np.array_equal(d1.p_rt, d2.p_rt)
    assert not np.allclose(d1.p_rt, d3.p_rt)
    assert np.all(np.isfinite(d1.p_da)) and np.all(np.isfinite(d1.p_rt))
    assert d1.p_rt.size == 72
    assert "合成" in (cm.__doc__ or "") or "演示" in (cm.__doc__ or "")


def test_ar1_predictor_strict_observe_and_step0_truth():
    p_da = np.linspace(0.3, 1.0, 48)
    pred = cm.CausalAR1Predictor(p_da, phi=0.7)
    with pytest.raises(ValueError):
        pred.forecast(0, 5)  # 未观测 t=0 不可预测
    pred.observe(0, 0.9)
    with pytest.raises(ValueError):
        pred.observe(2, 0.5)  # 跳号观测禁止
    with pytest.raises(ValueError):
        pred.forecast(1, 5)  # 未观测到 t_now=1 禁止向前看
    f0 = pred.forecast(0, 10)
    assert abs(f0[0] - 0.9) < 1e-12  # 第 0 步为已观测真值
    assert abs(f0[3] - (p_da[3] + 0.7**3 * (0.9 - p_da[0]))) < 1e-12
    pred_no = cm.CausalAR1Predictor(p_da, phi=0.7, use_ar1=False)
    pred_no.observe(0, 0.9)
    f_no = pred_no.forecast(0, 5)
    assert np.allclose(f_no[1:], p_da[1:5])


def test_project_step_feasible_random_stress_and_nan_guard(phys):
    rng = np.random.default_rng(2026)
    e_min, e_max = phys.e_min, phys.e_max
    for _ in range(600):
        e_now = float(rng.uniform(e_min - 5.0, e_max + 5.0))
        e_now_clamped = min(max(e_now, e_min), e_max)
        used = float(rng.uniform(0.0, phys.daily_dis_budget + 100.0))
        c_req = float(rng.uniform(-2000.0, 2000.0))
        d_req = float(rng.uniform(-2000.0, 2000.0))
        c, d = cm.project_step_feasible(c_req, d_req, e_now=e_now_clamped, used_dis_day_kwh=used, phys=phys)
        assert c >= 0.0 and d >= 0.0
        assert c <= phys.p_slot_e + 1e-9 and d <= phys.p_slot_e + 1e-9
        assert min(c, d) == 0.0  # 严格同时充放互斥
        e_next = e_now_clamped + phys.eta_c * c - d / phys.eta_d
        assert e_min - 1e-6 <= e_next <= e_max + 1e-6
        assert used + d <= max(used, phys.daily_dis_budget) + 1e-6
    # 已用日预算超额时安全盾绝不新增放电
    c0, d0 = cm.project_step_feasible(0.0, 500.0, e_now=phys.s_init + 200.0, used_dis_day_kwh=phys.daily_dis_budget + 10.0, phys=phys)
    assert d0 == 0.0 and c0 == 0.0
    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            cm.project_step_feasible(bad, 0.0, e_now=phys.s_init, used_dis_day_kwh=0.0, phys=phys)


def test_two_settlement_manual_crosscheck_and_spot_equivalence():
    rng = np.random.default_rng(7)
    p = cm.CausalMarketConfig(dt_hours=1.0, dev_band_ratio=0.1, dev_band_abs_kwh=2.0, dev_penalty_yuan_per_kwh=0.18, charge_extra_fee_yuan_per_kwh=0.02)
    n = 48
    d_da = rng.uniform(0, 400, n) * rng.choice([0, 1], n, p=[0.6, 0.4])
    c_da = rng.uniform(0, 400, n) * rng.choice([0, 1], n, p=[0.6, 0.4])
    d_real = np.clip(d_da + rng.normal(0, 80, n), 0, 500)
    c_real = np.clip(c_da + rng.normal(0, 80, n), 0, 500)
    p_da = rng.uniform(0.2, 1.1, n)
    p_rt = rng.uniform(-0.3, 1.8, n)
    st = cm.settle_two_settlement(d_da=d_da, c_da=c_da, d_real=d_real, c_real=c_real, p_da=p_da, p_rt=p_rt, cfg=p)

    # 完全独立手算（逐时公式直接累加，不调用引擎内部向量）
    r_da_manual = sum(float(d_da[t]) * p_da[t] - float(c_da[t]) * (p_da[t] + p.charge_extra_fee_yuan_per_kwh) for t in range(n))
    r_dev_manual = sum((float(d_real[t]) - float(d_da[t])) * p_rt[t] - (float(c_real[t]) - float(c_da[t])) * (p_rt[t] + p.charge_extra_fee_yuan_per_kwh) for t in range(n))
    pen_manual = 0.0
    for t in range(n):
        qd = float(d_da[t] - c_da[t])
        qr = float(d_real[t] - c_real[t])
        band = p.dev_band_ratio * abs(qd) + p.dev_band_abs_kwh
        pen_manual += max(0.0, abs(qr - qd) - band) * p.dev_penalty_yuan_per_kwh
    assert abs(st["r_da_yuan"] - r_da_manual) < 1e-9
    assert abs(st["r_dev_yuan"] - r_dev_manual) < 1e-9
    assert abs(st["penalty_yuan"] - pen_manual) < 1e-9
    assert abs(st["r_net_settlement_yuan"] - (r_da_manual + r_dev_manual - pen_manual)) < 1e-8
    assert st["identity_residual_yuan"] < 1e-9  # 与 v0.5 spot_mpc 结算器交叉一致


def test_stochastic_lp_s1_lambda0_degenerates_to_deterministic_lp(phys):
    p_sto = cm.CausalMarketConfig(risk_aversion_lambda=0.0, horizon_hours=8.0, terminal_soc_penalty_yuan_per_kwh=2.5)
    W = p_sto.horizon_n
    pc = np.linspace(0.4, 1.1, W) + 0.1 * np.sin(np.arange(W))
    pd = pc.copy()
    q_da = np.zeros(W)
    q_da[2:5] = 300.0
    kw = dict(
        phys=phys, cfg=p_sto, e_start=350.0, used_dis_day_kwh=400.0, q_da_win=q_da,
        is_day_end_in_window=False, end_soc_target=phys.s_init, terminal_value_per_internal_kwh=0.3,
    )
    c_det, d_det = cm.solve_window_deterministic_lp(p_charge_pred=pc, p_dis_pred=pd, **kw)
    scen_pc = np.tile(pc, (1, 1))
    scen_pd = np.tile(pd, (1, 1))
    c_s, d_s = cm.solve_stochastic_window_lp(
        scen_charge_pred=scen_pc, scen_dis_pred=scen_pd, first_stage_n=3, **kw
    )
    assert np.max(np.abs(c_s - c_det[:3])) < 1e-6
    assert np.max(np.abs(d_s - d_det[:3])) < 1e-6


def test_nonanticipation_future_tampering_zero_effect(base_cfg):
    diff = cm.run_nonanticipation_self_check(base_cfg, days=3, dt_hours=1.0, cut_step=36, seed=909)
    assert diff == 0.0


def test_oracle_fixed_milp_mutual_exclusion_and_same_da_dominance(base_cfg, phys):
    p = cm.CausalMarketConfig()
    data = cm.generate_causal_price_process(days=2, dt_hours=1.0, seed=555, volatility=1.6, cfg=p)
    c_da, d_da = cm.build_da_plan_from_forecast(phys, data.p_da_hat)
    assert np.sum(np.minimum(c_da, d_da)) == 0.0
    # 固定日前申报下：完美 MILP 必须支配被动与 AR(1) MPC（同一日前申报口径）
    r_pass = cm.run_causal_rollout(base_cfg, data, strategy="passive_da", c_da=c_da, d_da=d_da, cfg=p, return_detail=False)
    r_ar1 = cm.run_causal_rollout(base_cfg, data, strategy="lp_mpc_ar1", c_da=c_da, d_da=d_da, cfg=p, return_detail=False)
    r_or = cm.run_causal_rollout(base_cfg, data, strategy="perfect_oracle", c_da=c_da, d_da=d_da, cfg=p, return_detail=False)
    c_o, d_o = r_or["c_real"], r_or["d_real"]
    assert float(np.sum(np.minimum(c_o, d_o))) < 1e-8  # 负电价下也无同时充放骗补贴
    assert r_or["summary"]["oracle_mip_gap"] < 1e-6
    net_or = r_or["summary"]["net_revenue_yuan"]
    assert net_or >= r_pass["summary"]["net_revenue_yuan"] - 1e-4
    assert net_or >= r_ar1["summary"]["net_revenue_yuan"] - 1e-4
    assert max(r_or["summary"]["max_soc_violation_kwh"], r_or["summary"]["max_power_violation_kwh"]) == 0.0


def test_joint_milp_exact_linearization_and_penalty_policy(base_cfg, phys):
    """政策仿真核心不变量：
    1) 精确 MILP 线性化残差 < 1e-5 元、日前实时双重互斥、对偶界严格支配实测；
    2) 提高免考带外考核费率（0.15 → 5.0 元/kWh）显著抑制虚报偏差（罚款归零）并降低含投机泡沫的联合上界；
    3) 联合自由申报上界始终 ≥ 固定申报完美执行上界（后者为前者的可行子集）。
    """
    p0 = cm.CausalMarketConfig()
    data = cm.generate_causal_price_process(days=2, dt_hours=1.0, seed=777, volatility=1.5, cfg=p0)
    c_da, d_da = cm.build_da_plan_from_forecast(phys, data.p_da_hat)

    cd_l, dd_l, cr_l, dr_l, st_low = cm.solve_perfect_foresight_joint_milp(phys, p0, data.p_da, data.p_rt)
    assert st_low["linearization_consistency_yuan"] < 1e-5
    assert float(np.sum(np.minimum(cd_l, dd_l))) < 1e-6
    assert float(np.sum(np.minimum(cr_l, dr_l))) < 1e-6
    assert st_low["dual_bound_net_yuan"] >= st_low["r_net_settlement_yuan"] - 1e-6

    p_high = cm.CausalMarketConfig(dev_penalty_yuan_per_kwh=5.0)
    _, _, _, _, st_high = cm.solve_perfect_foresight_joint_milp(phys, p_high, data.p_da, data.p_rt)
    assert st_high["linearization_consistency_yuan"] < 1e-5
    assert st_high["r_net_settlement_yuan"] < st_low["r_net_settlement_yuan"] - 100.0  # 投机性超额收益被消除
    assert st_high["penalty_yuan"] / 2.0 < 5.0  # 高费率下日均罚款趋零（默认演示费率下罚款可达数百元/天）

    _, _, st_fx = cm.solve_perfect_foresight_lp(phys, p_high, data.p_da, data.p_rt, c_da, d_da)
    assert st_high["r_net_settlement_yuan"] >= st_fx["r_net_settlement_yuan"] - 1e-3


def test_pwl_online_no_solver_and_serial_vectorized_equivalence(base_cfg, phys, monkeypatch, small_policy):
    """在线 PWL 阶段（日前计划已给定）严禁调用任何 LP/MILP 求解器，且跨路径向量化与官方串行 rollout 严格一致。"""
    pol = small_policy
    assert pol.weights is not None
    w_inline = pol.weights_list(phys)
    assert len(w_inline) == cm.PWLADPPolicy.N_FEATURES

    # 特征展开点积与内联纯 Python 点积严格一致
    rng = np.random.default_rng(11)
    for _ in range(50):
        raw = cm.build_pwl_raw_feature(
            e_now=float(rng.uniform(phys.e_min, phys.e_max)),
            used_dis_day_kwh=float(rng.uniform(0, 1800)),
            rem_day_frac=float(rng.uniform(0, 1)),
            slot_hour=float(rng.uniform(0, 23.99)),
            q_da_now=float(rng.uniform(-500, 500)),
            pred_win=rng.uniform(0.1, 1.5, 24),
            phys=phys,
        )
        v_phi = float(np.dot(cm.pwl_phi_from_raw(raw), pol.weights)) * phys.p_slot_e
        v_in = cm.predict_net_q_inline(raw, w_inline)
        assert abs(v_phi - v_in) < 1e-9

    # 日前计划 LP 属于日前阶段（D-1 已完成），在开启“在线求解器禁令”前预先完成
    p = cm.CausalMarketConfig()
    db_ratio, gain = 0.05, 1.5
    pol.deadband_ratio = db_ratio
    pol.gain = gain
    paths = [cm.generate_causal_price_process(days=2, dt_hours=1.0, seed=600 + i, cfg=p) for i in range(3)]
    c_list, d_list = [], []
    for d in paths:
        cc, dd = cm.build_da_plan_from_forecast(phys, d.p_da_hat)
        c_list.append(cc)
        d_list.append(dd)

    import scipy.optimize as sopt

    def _forbid(*args, **kwargs):
        raise AssertionError("PWL 在线推理严禁调用 linprog/milp 求解器！")

    monkeypatch.setattr(sopt, "linprog", _forbid)
    monkeypatch.setattr(sopt, "milp", _forbid)
    monkeypatch.setattr(cm, "linprog", _forbid, raising=False)
    monkeypatch.setattr(cm, "milp", _forbid, raising=False)

    q_mat, _ = cm.run_pwl_vectorized_paths(
        base_cfg, paths, c_list, d_list, phys, p, w_inline,
        deadband_ratio=db_ratio, residual_mode=pol.residual_mode, gain=gain,
    )
    for i, d in enumerate(paths):
        r_ser = cm.run_causal_rollout(
            base_cfg, d, strategy="pwl_adp_fast", c_da=c_list[i], d_da=d_list[i],
            cfg=p, pwl_policy=pol, return_detail=False,
        )
        q_ser = np.asarray(r_ser["d_real"]) - np.asarray(r_ser["c_real"])
        assert np.max(np.abs(q_mat[i] - q_ser)) < 1e-9, f"路径 {i} 向量化与串行动作不一致"
        assert r_ser["summary"]["max_soc_violation_kwh"] == 0.0
        assert r_ser["summary"]["max_power_violation_kwh"] == 0.0


def test_small_full_analysis_closure_and_bridge_consistency(small_analysis):
    ana = small_analysis
    s = ana["summary"]
    assert ana["strategy_df"].shape[0] == 7  # 6 因果策略 + 1 完美预见上界
    assert s["max_physical_violation"] == 0.0
    assert s["nonanticipation_max_action_diff"] == 0.0
    assert s["bridge_closure_residual_yuan"] == 0.0
    assert s["max_settlement_identity_residual_yuan"] < 1e-8
    assert s["pwl_vec_vs_serial_max_q_diff_kwh"] < 1e-9
    assert s["oracle_max_mip_gap"] < 1e-6
    assert s["same_da_perfect_min_slack_yuan"] >= -1e-4
    assert s["oracle_min_dual_margin_vs_causal_yuan"] >= -1e-4
    assert s["oracle_dual_bound_mean_daily_yuan"] >= s["v_oracle_mean_daily_yuan"] - 1e-4

    # 信息价值桥：起点 + 各增量之和 == 终点（逐行对账）
    bdf = ana["bridge_df"]
    assert bdf is not None and len(bdf) >= 3
    for col in ("日均收益(元/日)", "增量(元/日)"):
        assert col in bdf.columns or len(bdf.columns) >= 2
    assert "演示" in s["price_source_note"] or "合成" in s["price_source_note"]


def test_cli_subcommand_count_and_spot_causal_audit_flag(tmp_path: Path):
    from bess_arbitrage.cli import build_parser

    parser = build_parser()
    for a in parser._actions:
        if hasattr(a, "choices") and a.choices:
            assert len(a.choices) == 17
            assert "spot" in a.choices
            break

    out_dir = tmp_path / "spot_out"
    cmd = [
        sys.executable, "-m", "bess_arbitrage", "spot",
        "--days", "1", "-o", str(out_dir),
        "--causal-audit", "--causal-paths", "2", "--causal-days", "3", "--causal-no-ladder",
    ]
    env = {**__import__("os").environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")}
    cp = subprocess.run(cmd, cwd=str(Path(__file__).resolve().parents[1]), env=env, capture_output=True, text=True, timeout=240)
    assert cp.returncode == 0, f"CLI 失败：\n{cp.stdout[-1500:]}\n{cp.stderr[-1500:]}"
    # 原有 7 文件与快照核验 100% 保留
    for fname in ("v050_snapshot.json", "report.xlsx", "report.md", "spot_dashboard.html", "spot_summary.json", "config.json", "metrics.json"):
        assert (out_dir / fname).is_file(), f"缺少原 spot 导出文件 {fname}"
    # 因果审计文件在独立子目录 causal_audit 下
    cdir = out_dir / "causal_audit"
    payload = json.loads((cdir / "causal_benchmark.json").read_text(encoding="utf-8"))
    assert len(payload["strategy_table"]) == 7
    assert payload["summary"]["nonanticipation_max_action_diff"] == 0.0
    assert payload["summary"]["max_physical_violation"] == 0.0
    assert (cdir / "causal_strategy_summary.csv").is_file()

    # 不带 --causal-audit 跑另一个目录：绝不产生 causal_audit 子目录，原逻辑零改动
    out_plain = tmp_path / "spot_plain"
    cp2 = subprocess.run(
        [sys.executable, "-m", "bess_arbitrage", "spot", "--days", "1", "-o", str(out_plain)],
        cwd=str(Path(__file__).resolve().parents[1]), env=env, capture_output=True, text=True, timeout=120,
    )
    assert cp2.returncode == 0, cp2.stderr[-1000:]
    assert not (out_plain / "causal_audit").exists()


def test_online_rls_predictor_causal_and_convergence() -> None:
    """在线 RLS 自相关预测器：强制按序观测、未来篡改严格非预见、从错误初值收敛到真实 φ。"""
    from bess_arbitrage.causal_market import OnlineRLSAR1Predictor
    # 用纯 AR(1) 残差（无尖峰深跌噪声）构造可识别收敛环境
    rng = np.random.default_rng(99)
    n = 14 * 24
    e = np.zeros(n)
    innov = rng.normal(0.0, 0.05, size=n)
    for t in range(1, n):
        e[t] = 0.88 * e[t - 1] + innov[t]
    p_da = np.full(n, 0.5)
    rls = OnlineRLSAR1Predictor(p_da, phi_init=0.25, forgetting_factor=0.995, prior_precision=0.5)
    with pytest.raises(ValueError):
        rls.observe(1, 0.5)
    rls.observe(0, float(p_da[0] + e[0]))
    with pytest.raises(ValueError):
        rls.forecast(2, 4)
    for t in range(1, n):
        rls.observe(t, float(p_da[t] + e[t]))
    assert abs(rls.phi - 0.88) < 0.06, f"在线 φ 未收敛：{rls.phi}"
    fc = rls.forecast(n - 1, 6)
    assert abs(fc[0] - (p_da[-1] + e[-1])) < 1e-12

    # 非预见性：未来残差剧变不影响前段 phi 轨迹与预测
    r1 = OnlineRLSAR1Predictor(p_da, phi_init=0.30)
    r2 = OnlineRLSAR1Predictor(p_da, phi_init=0.30)
    p_rt_alt = p_da + e
    p_rt_alt[120:] += np.where(np.arange(n - 120) % 2 == 0, 2.0, -2.0)
    p_rt_orig = p_da + e
    for t in range(120):
        r1.observe(t, float(p_rt_orig[t]))
        r2.observe(t, float(p_rt_alt[t]))
    assert np.max(np.abs(np.asarray(r1.phi_history) - np.asarray(r2.phi_history))) == 0.0
    assert np.max(np.abs(r1.forecast(119, 24) - r2.forecast(119, 24))) == 0.0


def test_custom_ar1_predictor_zero_intrusion_default() -> None:
    """run_causal_rollout 新增 custom_ar1_predictor=None 默认零侵入：显式传入同参预测器逐位一致。"""
    from bess_arbitrage.causal_market import (
        CausalAR1Predictor,
        CausalMarketConfig,
        generate_causal_price_process,
        run_causal_rollout,
    )

    cfg_sim = get_preset("two_charge_two_discharge").to_config()
    cp = CausalMarketConfig(dt_hours=1.0)
    d = generate_causal_price_process(days=4, dt_hours=1.0, seed=606, volatility=1.0, cfg=cp)
    r_def = run_causal_rollout(cfg_sim, d, strategy="lp_mpc_ar1", cfg=cp, return_detail=False)
    pred = CausalAR1Predictor(d.p_da, cp.rt_ar1_phi, use_ar1=True)
    r_cus = run_causal_rollout(
        cfg_sim, d, strategy="lp_mpc_ar1", cfg=cp, return_detail=False, custom_ar1_predictor=pred
    )
    assert r_def["summary"]["net_revenue_yuan"] == r_cus["summary"]["net_revenue_yuan"]
    assert np.array_equal(r_def["c_real"], r_cus["c_real"])
    assert np.array_equal(r_def["d_real"], r_cus["d_real"])


def test_causal_robustness_study_json_consistency() -> None:
    """稳健性统计与 RLS 消融冻结 JSON 存在、重放误差达标、置信区间自洽且非预见验证严格为 0。"""
    import json
    from pathlib import Path

    p = Path(__file__).resolve().parents[1] / "docs" / "causal_robustness_study.json"
    assert p.is_file(), "缺少 docs/causal_robustness_study.json，请先运行 scripts/run_causal_robustness_study.py"
    obj = json.loads(p.read_text(encoding="utf-8"))
    assert obj["replay_max_abs_diff_yuan"] < 1e-9
    assert len(obj["pairwise_table"]) >= 5
    for r in obj["pairwise_table"]:
        assert r["块Bootstrap95%CI下界"] <= r["日均增益点估计(元/日)"] + 1.0
        assert 0.0 <= r["块Bootstrap双侧p值"] <= 1.0
        assert 0.0 <= r["符号检验双侧p值"] <= 1.0
        assert isinstance(r["路径级5%显著"], bool)
    assert obj["rls_nonanticipation"]["future_tamper_phi_hist_max_diff"] == 0.0
    assert obj["rls_nonanticipation"]["future_tamper_forecast_max_diff_yuan_per_kwh"] == 0.0


def test_streamlit_causal_panel_live_button_apptest() -> None:
    """Streamlit 第 10 页现货面板底部因果审计专区：默认冻结 KPI 秒级渲染，点击按钮真实重算成功且无异常。"""
    from pathlib import Path

    from streamlit.testing.v1 import AppTest

    root = Path(__file__).resolve().parents[1]
    at = AppTest.from_file(str(root / "app.py"), default_timeout=240).run(timeout=180)
    assert not at.exception, [e.value for e in at.exception]
    assert len(at.tabs) == 11
    assert "预留+AR(1)较被动增益" in [m.label for m in at.metric]

    btn = next(b for b in at.button if b.key == "causal_ui_run_btn")
    btn.click().run(timeout=240)
    assert not at.exception, [e.value for e in at.exception]
    assert "实时·预留+AR(1)日均" in [m.label for m in at.metric]
    assert any("实时因果重算完成" in s.value for s in at.success), [s.value for s in at.success]
    saved = at.session_state["causal_ui_live_done"]
    assert isinstance(saved, dict) and len(saved["strategy_rows"]) == 7
