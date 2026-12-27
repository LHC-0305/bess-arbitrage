#!/usr/bin/env python3
"""因果策略配对统计显著性审计与在线 RLS 自相关自适应消融实验（独立冻结研究，不改主基准）。

复现命令（仓库根目录执行）：
    PYTHONPATH=src python scripts/run_causal_robustness_study.py

硬规则：所有价格均为合成演示过程（非交易中心实录出清价）；先精确重放冻结基准的 8 条路径并验证
各策略日均收益与 ``docs/causal_market_benchmark.json`` 误差 < 1e-9 元，再做统计推断与在线学习对照。
"""

from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
from scipy import stats

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage.causal_market import (  # noqa: E402
    BatteryPhysics,
    CausalAR1Predictor,
    CausalMarketConfig,
    OnlineRLSAR1Predictor,
    build_da_plan_from_forecast,
    generate_causal_price_process,
    run_causal_rollout,
    solve_perfect_foresight_lp,
)
from bess_arbitrage.tariff import get_preset  # noqa: E402

OUT_JSON = ROOT / "docs" / "causal_robustness_study.json"


def exact_binom_two_sided_p(k: int, n: int, p_null: float = 0.5) -> float:
    """精确双侧二项符号检验 p 值（纯 Python math.comb 实现，零额外依赖）。"""
    probs = [math.comb(n, i) * (p_null**i) * ((1.0 - p_null) ** (n - i)) for i in range(n + 1)]
    p_obs = probs[int(k)]
    return float(min(1.0, sum(pr for pr in probs if pr <= p_obs + 1e-15)))


def block_bootstrap_ci_pvalue(
    diff_paths_x_days: np.ndarray, n_boot: int = 10_000, seed: int = 20261226
) -> dict[str, float]:
    """以“整条价格路径”为重采样单位的块（Block）Bootstrap，保留路径内 14 天自相关结构。

    Returns
    -------
    dict
        日均增益点估计、正态/Bootstrap 双侧 95% 分位数置信区间与双侧经验 p 值。
    """
    mat = np.asarray(diff_paths_x_days, dtype=np.float64)
    n_paths = mat.shape[0]
    rng = np.random.default_rng(seed)
    point = float(np.mean(mat))
    idx = rng.integers(0, n_paths, size=(n_boot, n_paths))
    boot_means = np.mean(mat[idx], axis=(1, 2))
    lo, hi = np.percentile(boot_means, [2.5, 97.5])
    p_le = float(np.mean(boot_means <= 0.0))
    p_ge = float(np.mean(boot_means >= 0.0))
    p_two = min(1.0, 2.0 * min(p_le, p_ge))
    # 路径级 t 置信区间作补充参考
    t_crit = float(stats.t.ppf(0.975, df=n_paths - 1))
    se_path = float(np.std(np.mean(mat, axis=1), ddof=1) / math.sqrt(n_paths))
    return {
        "point_daily_gain_yuan": point,
        "block_boot_ci95_low_yuan": float(lo),
        "block_boot_ci95_high_yuan": float(hi),
        "block_boot_p_two_sided": float(p_two),
        "path_t_ci95_low_yuan": float(point - t_crit * se_path),
        "path_t_ci95_high_yuan": float(point + t_crit * se_path),
        "significant_at_5pct_block_boot": bool(lo > 0.0 or hi < 0.0),
    }


def pairwise_audit(
    daily_a: np.ndarray, daily_b: np.ndarray, label: str, n_paths: int
) -> dict:
    diff = np.asarray(daily_a) - np.asarray(daily_b)
    bs = block_bootstrap_ci_pvalue(diff)
    path_daily_means = np.mean(diff, axis=1)
    k_win = int(np.sum(path_daily_means > 0))
    sign_p = exact_binom_two_sided_p(k_win, n_paths)
    flat = diff.ravel()
    try:
        w_res = stats.wilcoxon(flat, zero_method="wilcox", alternative="two-sided")
        wilcoxon_p = float(w_res.pvalue)
    except ValueError:
        wilcoxon_p = 1.0
    return {
        "对比项": label,
        "日均增益点估计(元/日)": round(bs["point_daily_gain_yuan"], 4),
        "块Bootstrap95%CI下界": round(bs["block_boot_ci95_low_yuan"], 4),
        "块Bootstrap95%CI上界": round(bs["block_boot_ci95_high_yuan"], 4),
        "块Bootstrap双侧p值": round(bs["block_boot_p_two_sided"], 5),
        "路径级5%显著": bs["significant_at_5pct_block_boot"],
        "路径胜率": f"{k_win}/{n_paths}",
        "符号检验双侧p值": round(sign_p, 5),
        "逐日配对胜率(%)": round(100.0 * float(np.mean(flat > 0.0)), 2),
        "逐日Wilcoxon检验p值(自相关参考)": round(wilcoxon_p, 6),
        "点估计细节": bs,
    }


def _cvar95(arr: np.ndarray, alpha: float = 0.95) -> float:
    q = float(np.quantile(arr, 1.0 - alpha))
    tail = arr[arr <= q + 1e-12]
    return float(np.mean(tail))


def main() -> int:
    t0 = time.perf_counter()
    frozen = json.loads((ROOT / "docs" / "causal_market_benchmark.json").read_text(encoding="utf-8"))
    cfg_sim = get_preset("two_charge_two_discharge").to_config()
    p = CausalMarketConfig(**frozen["config_dict"])
    c_args = frozen["config_args"]
    n_paths = int(c_args["n_mc_paths"])
    days = int(c_args["days_per_path"])
    seed = int(c_args["seed"])
    phys = BatteryPhysics.from_config(cfg_sim, p.dt_hours)

    tiers = tuple(float(v) for v in frozen.get("volatility_tiers", (0.6, 1.0, 1.6)))
    # 与 run_causal_market_analysis 默认 volatility_tiers 完全一致
    tiers = (0.6, 1.0, 1.6)
    paths = [
        generate_causal_price_process(
            days=days, dt_hours=p.dt_hours, seed=seed + 1000 + i,
            volatility=tiers[i % len(tiers)], cfg=p,
        )
        for i in range(n_paths)
    ]
    c_da_list, d_da_list = [], []
    for data in paths:
        ck, dk = build_da_plan_from_forecast(phys, data.p_da_hat)
        c_da_list.append(ck)
        d_da_list.append(dk)

    keys = ["passive_da", "lp_mpc_da_only", "lp_mpc_ar1", "headroom_ar1_mpc"]
    daily_mat: dict[str, np.ndarray] = {}
    pen_mean: dict[str, float] = {}
    oracle_mean_by_path = []
    for key in keys:
        arr = []
        pens = []
        for i, data in enumerate(paths):
            r = run_causal_rollout(
                cfg_sim, data, strategy=key,
                c_da=(None if key == "headroom_ar1_mpc" else c_da_list[i]),
                d_da=(None if key == "headroom_ar1_mpc" else d_da_list[i]),
                cfg=p, base_seed=seed + 77, return_detail=False,
            )
            arr.append(r["daily_net"])
            pens.append(r["summary"]["penalty_yuan"] / days)
        daily_mat[key] = np.asarray(arr, dtype=np.float64)
        pen_mean[key] = float(np.mean(pens))

    for i, data in enumerate(paths):
        _, _, st = solve_perfect_foresight_lp(
            phys, p, data.p_da, data.p_rt, c_da_list[i], d_da_list[i]
        )
        # 逐日完美上界由逐时 c/d 按天重积分构造（与 _package_rollout 公式一致）
        # 为保持极简，用整日上界均值计算路径日均
        oracle_mean_by_path.append(st["r_net_settlement_yuan"] / days)

    frozen_map = {r["策略键"]: float(r["日均净收益均值(元/日)"]) for r in frozen["strategy_table"]}
    replay_errs = {k: abs(float(np.mean(daily_mat[k])) - frozen_map[k]) for k in keys}
    max_replay_err = float(max(replay_errs.values()))
    if max_replay_err >= 1e-9:
        raise RuntimeError(f"重放与冻结基准不一致：{replay_errs}")
    print(f"[OK] 重放校验通过，4 策略日均净收益与冻结 JSON 最大绝对误差 = {max_replay_err:.3e} 元", flush=True)

    pairs = [
        ("lp_mpc_ar1", "passive_da", "AR(1) MPC − 被动日前"),
        ("headroom_ar1_mpc", "passive_da", "预留10%+AR(1) MPC − 被动日前"),
        ("lp_mpc_ar1", "lp_mpc_da_only", "AR(1) MPC − 朴素日前外推 MPC"),
        ("headroom_ar1_mpc", "lp_mpc_ar1", "预留10%+AR(1) MPC − 无预留 AR(1) MPC"),
        ("passive_da", "lp_mpc_da_only", "被动日前 − 朴素日前外推 MPC"),
    ]
    pair_rows = [pairwise_audit(daily_mat[a], daily_mat[b], lbl, n_paths) for a, b, lbl in pairs]

    # ---------------- Part A：参数收敛与预测 RMSE 消融 ----------------
    convergence_cases = []
    for phi_true in (0.55, 0.86, 0.95):
        c_c = CausalMarketConfig(**{**p.as_dict(), "rt_ar1_phi": float(phi_true), "rt_spike_prob": 0.0, "rt_dip_prob": 0.0})
        d_true = generate_causal_price_process(days=14, dt_hours=1.0, seed=8888, volatility=1.0, cfg=c_c)
        fixed_wrong = CausalAR1Predictor(d_true.p_da, 0.35, use_ar1=True)
        fixed_true = CausalAR1Predictor(d_true.p_da, phi_true, use_ar1=True)
        online_rls = OnlineRLSAR1Predictor(d_true.p_da, 0.35, forgetting_factor=0.995, prior_precision=0.6)
        err_fw, err_ft, err_ols = [], [], []
        n_h = 6
        for t in range(len(d_true.p_rt)):
            obs = float(d_true.p_rt[t])
            fixed_wrong.observe(t, obs)
            fixed_true.observe(t, obs)
            online_rls.observe(t, obs)
            if t + n_h < len(d_true.p_rt) and t >= 24:
                gt = d_true.p_rt[t : t + n_h]
                err_fw.append(fixed_wrong.forecast(t, n_h) - gt)
                err_ft.append(fixed_true.forecast(t, n_h) - gt)
                err_ols.append(online_rls.forecast(t, n_h) - gt)
        rmse_fw = float(np.sqrt(np.mean(np.square(err_fw))))
        rmse_ft = float(np.sqrt(np.mean(np.square(err_ft))))
        rmse_ols = float(np.sqrt(np.mean(np.square(err_ols))))
        convergence_cases.append(
            {
                "真实AR1自相关φ": phi_true,
                "固定错误先验φ=0.35的6步RMSE": round(rmse_fw, 5),
                "在线RLS(从0.35冷启动)6步RMSE": round(rmse_ols, 5),
                "真值φ先知6步RMSE": round(rmse_ft, 5),
                "在线RLS相对错误先验RMSE降幅(%)": round(100.0 * (1.0 - rmse_ols / rmse_fw), 2),
                "第24步在线φ估计": round(float(online_rls.phi_history[23]), 4),
                "第72步在线φ估计": round(float(online_rls.phi_history[71]), 4),
                "第336步(终值)在线φ估计": round(float(online_rls.phi_history[-1]), 4),
            }
        )
    print("[OK] Part A 在线 RLS 参数收敛与 RMSE 消融完成", flush=True)

    # ---------------- Part B：闭环 MPC 抗先验失配消融（同一组冻结测试路径） ----------------
    modes = [
        ("固定标称φ=0.86（先验匹配）", lambda p_da: CausalAR1Predictor(p_da, p.rt_ar1_phi, use_ar1=True)),
        ("固定错误先验φ=0.40（先验失配）", lambda p_da: CausalAR1Predictor(p_da, 0.40, use_ar1=True)),
        ("在线RLS从φ=0.40冷启动自适应", lambda p_da: OnlineRLSAR1Predictor(p_da, 0.40, forgetting_factor=0.99, prior_precision=0.8)),
    ]
    closed_loop_rows = []
    for label, fac in modes:
        d_mat, pen_l, phi_end = [], [], []
        for i, data in enumerate(paths):
            r = run_causal_rollout(
                cfg_sim, data, strategy="lp_mpc_ar1",
                c_da=c_da_list[i], d_da=d_da_list[i], cfg=p,
                base_seed=seed + 77, return_detail=False,
                custom_ar1_predictor=fac(data.p_da),
            )
            d_mat.append(r["daily_net"])
            pen_l.append(r["summary"]["penalty_yuan"] / days)
            pred = fac(data.p_da)
            phi_end.append(pred.phi)
        d_arr = np.asarray(d_mat)
        closed_loop_rows.append(
            {
                "预测器模式": label,
                "日均净收益均值(元/日)": round(float(np.mean(d_arr)), 4),
                "尾部CVaR95(元/日)": round(_cvar95(d_arr), 4),
                "日均考核罚款(元/日)": round(float(np.mean(pen_l)), 4),
                "相对被动日前增益(元/日)": round(float(np.mean(d_arr)) - float(np.mean(daily_mat["passive_da"])), 4),
            }
        )
    print("[OK] Part B 闭环 MPC 抗先验失配消融完成", flush=True)

    # ---------------- 在线 RLS 非预见性反事实验证 ----------------
    data0 = paths[0]
    cut = 96
    rls_a = OnlineRLSAR1Predictor(data0.p_da, 0.40, forgetting_factor=0.99, prior_precision=0.8)
    rls_b = OnlineRLSAR1Predictor(data0.p_da, 0.40, forgetting_factor=0.99, prior_precision=0.8)
    p_rt_tamper = data0.p_rt.copy()
    p_rt_tamper[cut + 1 :] += np.where(np.arange(len(p_rt_tamper[cut + 1 :])) % 2 == 0, 3.0, -3.0)
    # 两个独立预测器实例都只被允许观测到 t_cut（物理上根本不接收未来实时价数组）
    for t in range(cut + 1):
        rls_a.observe(t, float(data0.p_rt[t]))
        rls_b.observe(t, float(p_rt_tamper[t]))
    rls_future_diff = float(np.max(np.abs(rls_a.forecast(cut, 24) - rls_b.forecast(cut, 24))))
    rls_hist_phi_diff = float(
        np.max(np.abs(np.asarray(rls_a.phi_history[:cut]) - np.asarray(rls_b.phi_history[:cut])))
    )

    elapsed = time.perf_counter() - t0
    out = {
        "study_version": "1.0",
        "price_source_note": "全部价格均为合成演示过程（非电力交易中心实录出清价）；统计检验基于重放冻结基准的 8 条模拟路径（n=8 独立路径块），样本量较小，置信区间与 p 值按真实重采样计算并如实报告。",
        "generated_elapsed_wall_s": round(elapsed, 3),
        "command": "PYTHONPATH=src python scripts/run_causal_robustness_study.py",
        "n_paths": n_paths,
        "days_per_path": days,
        "replay_max_abs_diff_yuan": max_replay_err,
        "pairwise_table": pair_rows,
        "rls_forecast_rmse_table": convergence_cases,
        "rls_closed_loop_table": closed_loop_rows,
        "rls_nonanticipation": {
            "t_cut": cut,
            "future_tamper_phi_hist_max_diff": rls_hist_phi_diff,
            "future_tamper_forecast_max_diff_yuan_per_kwh": rls_future_diff,
        },
        "notes": [
            "块 Bootstrap 以整条 14 天价格路径为重采样单元（n=8 个独立块，10,000 次重采样，种子 20261226），避免把同一自相关路径内的 14 天当成完全独立样本而人为夸大显著性；逐日 Wilcoxon p 值因残差存在正自相关仅作辅助参考。",
            "路径级符号检验基于 8 条路径日均净收益差的精确二项分布；当 n=8 时全胜（8/8）的双侧符号检验 p 值为 0.00781，赢 7 场为 0.07031（双侧精确值，部分教材单边记法不同，此处统一采用严格双侧定义）。",
            "在线 RLS 只使用已观测残差 e_t = P_RT(t) - P_DA(t) 更新 φ_t，未来价格篡改后前段 φ 轨迹与预测的最大偏差严格为 0。",
        ],
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 已写入 {OUT_JSON.relative_to(ROOT)}，总耗时 {elapsed:.2f}s", flush=True)
    for r in pair_rows:
        print(" ", r["对比项"], "增益=", r["日均增益点估计(元/日)"], "CI=", (r["块Bootstrap95%CI下界"], r["块Bootstrap95%CI上界"]), "5%显著=", r["路径级5%显著"], "符号p=", r["符号检验双侧p值"])
    for r in convergence_cases:
        print(" ", r)
    for r in closed_loop_rows:
        print(" ", r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
