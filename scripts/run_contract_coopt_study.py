#!/usr/bin/env python3
"""实跑中长期合约—日前现货联合 CVaR 投标寻优与严格样本外盲测研究并冻结 JSON（离线可复现）。"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from bess_arbitrage.contract_coopt import (
    ContractCooptConfig,
    evaluate_fixed_plan_scenarios,
    solve_contract_spot_coopt,
)
from bess_arbitrage.contract_settlement import build_charge_contract_positions
from bess_arbitrage.real_price_data import load_ote_hourly_snapshot, load_sd_official_profile

ROOT = Path(__file__).resolve().parents[1]


def _gen_sd_scenarios(n: int, seed: int, p_da: np.ndarray, std_rt: float = 0.12) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """基于官方真实日前剖面生成半合成实时价与履约率场景（显式标注 is_synthetic_rt=True）。"""
    rng = np.random.default_rng(int(seed))
    T = p_da.size
    innov = rng.normal(0.0, std_rt * 0.45, size=(n, T))
    ar = np.zeros((n, T), dtype=float)
    for t in range(T):
        ar[:, t] = innov[:, t] if t == 0 else 0.65 * ar[:, t - 1] + innov[:, t]
    # 少量极端尖峰冲击（5% 时段概率），模拟实时补电高价风险
    spikes = (rng.random((n, T)) < 0.04) * rng.uniform(0.25, 0.65, size=(n, T))
    p_rt = np.clip(p_da[None, :] + ar + spikes, -0.20, 1.80)
    kc = np.clip(rng.normal(0.93, 0.08, size=(n, T)), 0.65, 1.05)
    kd = np.clip(rng.normal(0.94, 0.07, size=(n, T)), 0.70, 1.05)
    return p_rt, kc, kd


def _metrics_with_series(plan_c: list[float] | np.ndarray, plan_d: list[float] | np.ndarray, qc: list[float] | np.ndarray,
                         p_da: np.ndarray, p_c: np.ndarray, prt: np.ndarray, kc: np.ndarray, kd: np.ndarray,
                         cfg: ContractCooptConfig) -> dict:
    from bess_arbitrage.contract_settlement import ThreeLayerSettlementConfig, settle_three_layer
    pc_arr = np.full_like(p_da, float(np.mean(p_c))) if np.asarray(p_c).size == 1 else np.asarray(p_c, dtype=float)
    scfg = ThreeLayerSettlementConfig(
        coverage_ratio=0.0, dev_band_ratio=cfg.dev_band_ratio, dev_band_abs_kwh=cfg.dev_band_abs_kwh,
        dev_penalty_yuan_per_kwh=cfg.dev_penalty_yuan_per_kwh,
        charge_extra_fee_yuan_per_kwh=cfg.charge_extra_fee_yuan_per_kwh, system_run_fee_yuan_per_kwh=cfg.system_run_fee_yuan_per_kwh,
    )
    nets, pens = [], []
    max_res = 0.0
    for s in range(len(prt)):
        cr, dr = np.asarray(kc[s]) * np.asarray(plan_c), np.asarray(kd[s]) * np.asarray(plan_d)
        r = settle_three_layer(plan_c, plan_d, cr, dr, p_da, prt[s], qc, pc_arr, scfg)["summary"]
        nets.append(r["total_net_yuan"])
        pens.append(r["penalty_yuan"])
        max_res = max(max_res, abs(r["identity_residual_yuan"]), abs(r["energy_volume_residual_kwh"]))
    arr = np.asarray(nets, dtype=float)
    k_tail = max(1, int(np.ceil(cfg.tail_alpha * len(arr))))
    return {
        "mean_net_yuan": float(arr.mean()),
        "std_net_yuan": float(arr.std(ddof=0)),
        "p05_net_yuan": float(np.percentile(arr, 5)),
        "min_net_yuan": float(arr.min()),
        "cvar_tail_mean_yuan": float(np.mean(np.sort(arr)[:k_tail])),
        "mean_penalty_yuan": float(np.mean(pens)),
                "max_settlement_residual": max_res,
        "net_series": [round(float(x), 6) for x in arr],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "contract_coopt_study.json"))
    args = ap.parse_args()
    t0 = time.perf_counter()

    sd = load_sd_official_profile()
    p_da_sd = np.asarray(sd["da_yuan_kwh"], dtype=float)
    p_c_sd = np.asarray(sd["lt_yuan_kwh"], dtype=float)
    train_prt, train_kc, train_kd = _gen_sd_scenarios(32, 996000, p_da_sd)
    test_prt, test_kc, test_kd = _gen_sd_scenarios(256, 996100, p_da_sd)

    base_cfg = dict(power_kw=500.0, capacity_kwh=1000.0, soc_init_kwh=500.0, soc_min_kwh=50.0)
    sol_spot = solve_contract_spot_coopt(p_da_sd, p_c_sd, train_prt, train_kc, train_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=0.0, risk_weight=0.0))
    sol_spot_cvar = solve_contract_spot_coopt(p_da_sd, p_c_sd, train_prt, train_kc, train_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=0.0, risk_weight=0.5))
    sol_mean = solve_contract_spot_coopt(p_da_sd, p_c_sd, train_prt, train_kc, train_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=1.0, max_total_contract_kwh=600.0, risk_weight=0.0))
    sol_cvar = solve_contract_spot_coopt(p_da_sd, p_c_sd, train_prt, train_kc, train_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=1.0, max_total_contract_kwh=600.0, risk_weight=0.5))

    plans_sd = [
        ("spot_only", "纯现货 MILP（w=0，q_c=0）", sol_spot["c_da"], sol_spot["d_da"], [0.0] * 24, 0.0),
        ("spot_only_cvar", "纯现货 MILP + CVaR（w=0.5，禁用合约）", sol_spot_cvar["c_da"], sol_spot_cvar["d_da"], [0.0] * 24, 0.5),
        ("naive_lock_50", "现货计划 + 拍脑袋锁 50% 充电合约", sol_spot["c_da"], sol_spot["d_da"], build_charge_contract_positions(sol_spot["c_da"], None, 0.5).tolist(), 0.5),
        ("naive_lock_100", "现货计划 + 拍脑袋全锁 100% 充电合约", sol_spot["c_da"], sol_spot["d_da"], build_charge_contract_positions(sol_spot["c_da"], None, 1.0).tolist(), 1.0),
        ("coopt_mean", "联合寻优（合约+现货内生，w=0）", sol_mean["c_da"], sol_mean["d_da"], sol_mean["q_c"], 0.0),
        ("coopt_cvar", "联合寻优 + CVaR 风控（w=0.5, α=0.10）", sol_cvar["c_da"], sol_cvar["d_da"], sol_cvar["q_c"], 0.5),
    ]
    res_sd_rows, res_sd_curves = [], {}
    eval_cfg = ContractCooptConfig(**base_cfg, tail_alpha=0.10)
    for key, label, cd, dd, qc, w in plans_sd:
        m = _metrics_with_series(cd, dd, qc, p_da_sd, p_c_sd, test_prt, test_kc, test_kd, eval_cfg)
        m.pop("max_settlement_residual", None)
        m.update({"key": key, "label": label, "risk_weight": w, "contract_abs_kwh": float(np.sum(np.abs(qc))),
                  "charge_kwh": float(np.sum(cd)), "discharge_kwh": float(np.sum(dd))})
        # 用正式 evaluate 函数复核残差
        chk = evaluate_fixed_plan_scenarios(np.asarray(cd), np.asarray(dd), np.asarray(qc), p_da_sd, p_c_sd, test_prt, test_kc, test_kd, eval_cfg)
        m["max_settlement_residual"] = chk["max_settlement_residual"]
        res_sd_curves[key] = m.pop("net_series")
        res_sd_rows.append(m)

    # 消融补充：议价优惠中长期合约情景（p_c*0.92 合约价折扣参数假设，模拟竞价签下更便宜的中长期合约）
    p_c_disc = 0.92 * p_c_sd
    tr_disc_prt, tr_disc_kc, tr_disc_kd = train_prt, train_kc, train_kd
    sol_disc_co = solve_contract_spot_coopt(p_da_sd, p_c_disc, tr_disc_prt, tr_disc_kc, tr_disc_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=1.0, max_total_contract_kwh=1500.0, risk_weight=0.5))
    naive_disc_qc = build_charge_contract_positions(sol_spot["c_da"], None, 0.5).tolist()
    disc_ablation = {}
    for name, cd, dd, qc in [
        ("spot_only", sol_spot["c_da"], sol_spot["d_da"], [0.0] * 24),
        ("naive_lock_50_discount_c", sol_spot["c_da"], sol_spot["d_da"], naive_disc_qc),
        ("coopt_cvar_discount_c", sol_disc_co["c_da"], sol_disc_co["d_da"], sol_disc_co["q_c"]),
    ]:
        m = _metrics_with_series(cd, dd, qc, p_da_sd, p_c_disc, test_prt, test_kc, test_kd, eval_cfg)
        m.pop("net_series")
        m["contract_abs_kwh"] = float(np.sum(np.abs(qc)))
        disc_ablation[name] = m

    # 最优性定理核验（训练集）
    cvar_hard_check = {
        "mean_w0_train_mean": sol_mean["train_eval"]["mean_net_yuan"],
        "cvar_w0_train_cvar": sol_spot["train_eval"]["cvar_tail_mean_yuan"],
        "cvar_w05_train_cvar": sol_cvar["train_eval"]["cvar_tail_mean_yuan"],
        "cvar_w05_train_mean": sol_cvar["train_eval"]["mean_net_yuan"],
    }

    # 实验 2：OTE 真实 672h。前 14 天按小时均值合成事前日前预测 p_da_hat 与中长期参考合约价 p_c，
    # 后 14 天（第 15–28 天）14 个真实日日前出清价逐日驱动盲测（p_rt=p_da 纯真实日前；另附履约冲击演示 C1）。
    ote = load_ote_hourly_snapshot()
    price_kwh = np.asarray(ote.values_native, dtype=float) / 1000.0 * 7.8  # EUR/MWh -> 元/kWh，固定建模汇率 7.8
    w1_p = price_kwh[:168].reshape(7, 24).mean(axis=0)      # 第 1 周真实小时均价 -> 中长期签约参考曲线
    w2_p = price_kwh[168:336].reshape(7, 24).mean(axis=0)   # 第 2 周真实小时均价 -> 事前日前预测参考
    days_real = price_kwh[336:672].reshape(14, 24)           # 第 3–4 周真实逐小时出清价 14 天
    o_cfg = ContractCooptConfig(**base_cfg, hedge_ratio_cap=1.0, max_total_contract_kwh=600.0, risk_weight=0.0, dev_band_ratio=0.10)
    # 训练场景：围绕 w2_p 加小幅历史波动噪声（合约价固定真实 w1_p）
    tr_ote_prt, tr_ote_kc, tr_ote_kd = _gen_sd_scenarios(24, 996500, w2_p, std_rt=0.15)
    s_ote_spot = solve_contract_spot_coopt(w2_p, w1_p, tr_ote_prt, tr_ote_kc, tr_ote_kd, ContractCooptConfig(**base_cfg, hedge_ratio_cap=0.0, risk_weight=0.0))
    s_ote_co = solve_contract_spot_coopt(w2_p, w1_p, tr_ote_prt, tr_ote_kc, tr_ote_kd, o_cfg)
    # 盲测：14 个真实日逐一作为独立日（days 维度拼成 336h 一次结算并取日均，或逐日独立结算取均值）
    # 为保持与结算口径一致，把 14 天连接成 336h 序列，k_c/k_d 纯真实 C0 下全为 1；C1 加固定种子履约率冲击（跨 336h）
    rng_c = np.random.default_rng(996600)
    kc_336 = np.clip(rng_c.normal(0.94, 0.07, size=(14, 336)), 0.7, 1.05)
    kd_336 = np.clip(rng_c.normal(0.95, 0.06, size=(14, 336)), 0.75, 1.05)
    # 纯真实日前现货驱动时，日前结算价也应为每日真实日前价 days_real 本身：
    ote_c0_pda = days_real.reshape(1, 336)
    ote_c1_pda = ote_c0_pda
    o_plans = [
        ("spot_only", s_ote_spot["c_da"], s_ote_spot["d_da"], [0.0] * 24),
        ("coopt_mean", s_ote_co["c_da"], s_ote_co["d_da"], s_ote_co["q_c"]),
    ]
    ote_out = {"p_c_contract_ref_yuan_kwh": [round(float(x), 4) for x in w1_p], "p_da_forecast_ref_yuan_kwh": [round(float(x), 4) for x in w2_p]}
    for tag, prt_use, kc_u, kd_u, is_syn in [
        ("c0_pure_real_dayahead", np.repeat(ote_c0_pda, 14, axis=0), np.ones((14, 336)), np.ones((14, 336)), False),
        ("c1_real_dayahead_plus_demo_shortfall", np.repeat(ote_c1_pda, 14, axis=0), kc_336, kd_336, True),
    ]:
        ote_out[tag] = {"is_synthetic_shortfall": is_syn}
        for key, cd, dd, qc in o_plans:
            # 将 24h 计划平铺 14 天（q_c 同步平铺），p_da 与 p_rt 均用每日真实日前出清价（日前中标电量按真实日前价结算）
            m = _metrics_with_series(cd * 14, dd * 14, qc * 14, np.asarray(ote_c0_pda[0]), np.tile(w1_p, 14), prt_use, kc_u, kd_u, o_cfg)
            total_14d = m["mean_net_yuan"]  # 14 天拼接序列一次结算：该均值即 14 天总净收益（确定性路径下 std~1e-12）
            m.pop("max_settlement_residual")
            m.pop("net_series")
            ote_out[tag][key] = {
                "total_14d_net_yuan": round(total_14d, 2),
                "mean_daily_net_yuan": round(total_14d / 14.0, 2),
                "mean_penalty_per_day_yuan": round(m["mean_penalty_yuan"] / 14.0, 2),
            }

    payload = {
        "version": "0.6.0",
        "is_smoke_run": False,
        "generated_wall_s": round(time.perf_counter() - t0, 2),
        "provenance_note": "山东实验：p_da 与 p_c 为国网山东2026年3月官方明白纸真实月均价，实时价扰动与履约率为显式标注的半合成场景；OTE实验：合约参考价取第1周真实均价、日前预测参考取第2周真实均价，盲测驱动为第3-4周共14个真实日逐小时日前出清价（纯真实日前基准 is_synthetic_shortfall=False）。模型指标以实际运行为准。",
        "seed_config": {"sd_train_seed": 996000, "sd_train_n": 32, "sd_test_seed": 996100, "sd_test_n": 256, "ote_train_seed": 996500, "ote_c1_seed": 996600},
        "sd_experiment": {
            "p_da_yuan_kwh": [round(float(x), 6) for x in p_da_sd],
            "p_c_yuan_kwh": [round(float(x), 6) for x in p_c_sd],
            "train_cvar_optimality_check": cvar_hard_check,
            "blind_rows": res_sd_rows,
            "blind_net_series": res_sd_curves,
            "discount_basis_ablation_092": disc_ablation,
            "plans": {key: {"c_da": [round(float(x), 4) for x in cd], "d_da": [round(float(x), 4) for x in dd], "q_c": [round(float(x), 4) for x in qc]} for key, _, cd, dd, qc, _ in plans_sd},
        },
        "ote_experiment": ote_out,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] 已冻结 {out}（{payload['generated_wall_s']}s）")
    for r in res_sd_rows:
        print(f"{r['key']:15s} 盲测均值={r['mean_net_yuan']:.2f} std={r['std_net_yuan']:.2f} CVaR={r['cvar_tail_mean_yuan']:.2f} 罚金={r['mean_penalty_yuan']:.2f} 合约量={r['contract_abs_kwh']:.0f} 残差={r['max_settlement_residual']:.1e}")
    print("OTE C0:", json.dumps(ote_out["c0_pure_real_dayahead"], ensure_ascii=False))
    print("OTE C1:", json.dumps(ote_out["c1_real_dayahead_plus_demo_shortfall"], ensure_ascii=False))


if __name__ == "__main__":
    raise SystemExit(main())
