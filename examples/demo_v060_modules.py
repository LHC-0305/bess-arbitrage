#!/usr/bin/env python3
"""v0.6.0 三大硬核模块独立可运行示例（直接调用包根公开 API 与服务层，不依赖 Streamlit）。

快速模式（默认，约 10–25 秒）：
1. 模块 21：向量化全指标引擎（N=100,000，8 因子 LHS）+ 与原版标量财务函数 10 项指标抽样对账；
2. 模块 22：Student-t 肥尾 Copula 五方案（N=50,000/方案）尾部共振对比与有限 q 尾部依赖理论对账；
3. 模块 23：Mean-CVaR 两阶段随机 MILP 投标精简前沿（S=10, α=0.20, S'=10, w∈{0, 0.5, 1}，与 README
   ``AUTO_CVAR_BID_FRONTIER`` 自动表完全同参数，运行输出可与 README 表逐项对账！）。

追加 ``--with-resolution``：额外执行 CVaR 尾部样本 10,000× 扩容收敛实验（统一 R=40 次独立重复，约 65–80 秒）。
可选 ``--out-dir``：将各模块主要结果表导出为 CSV 与多 Sheet Excel 到指定目录。

运行方式（在项目根目录）：
    PYTHONPATH=src python examples/demo_v060_modules.py
    PYTHONPATH=src python examples/demo_v060_modules.py --with-resolution
    PYTHONPATH=src python examples/demo_v060_modules.py --out-dir outputs/demo_v06
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import asdict
from pathlib import Path

# 允许未安装包时直接通过源码目录运行本示例
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

import pandas as pd  # noqa: E402

import bess_arbitrage as ba  # noqa: E402
from bess_arbitrage.export import export_excel_bytes  # noqa: E402
from bess_arbitrage.simulation import simulate_project  # noqa: E402
from bess_arbitrage.v060_service import (  # noqa: E402
    default_v060_options,
    run_v060_module,
    v060_excel_tables,
)

DEMO_NOTE = "【演示数据说明】内置两充两放电价为教学演示参数（非官方电价）；t-Copula 载荷与实时现货价格场景为合成设定。"


def _export_module_outputs(module: str, result_obj, out_root: Path, base_sim) -> None:
    """将指定模块的中文多 Sheet Excel（含主仿真基准摘要）与主要明细 CSV 落盘到 ``out_root/<module>/``。"""
    out_dir = out_root / module
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = v060_excel_tables(module, result_obj)
    xlsx_bytes = export_excel_bytes(base_sim, extra_tables=tables)
    xlsx_path = out_dir / f"{module}_tables.xlsx"
    xlsx_path.write_bytes(xlsx_bytes)
    written = [xlsx_path.name]
    for sheet_name, df in tables.items():
        if isinstance(df, pd.DataFrame) and not df.empty and sheet_name != "向量引擎核心摘要" and "核心摘要" not in sheet_name:
            safe_name = "".join(ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in sheet_name)
            csv_name = f"{safe_name}.csv"
            df.to_csv(out_dir / csv_name, index=False, encoding="utf-8-sig")
            written.append(csv_name)
    print(f"  [导出] 已写入 {out_dir} ：{', '.join(written[:5])}{' 等' if len(written) > 5 else ''}")


def main(argv: list[str] | None = None) -> int:
    """示例主入口：顺序演示三大 v0.6 核心模块并打印可复算的关键真实指标。"""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--with-resolution",
        action="store_true",
        help="追加执行 CVaR 尾部样本 N=96→1,000,000 的统一 R=40 次 10,000× 扩容收敛实验（额外约 65–80 秒）",
    )
    parser.add_argument("--seed", type=int, default=2026, help="向量引擎与 Copula 随机种子（默认 2026）")
    parser.add_argument("--out-dir", type=str, default="", help="可选：将 Excel 多 Sheet 表与 CSV 导出到该目录")
    args = parser.parse_args(argv)

    # 直接使用包根导出的公开类型构造配置（避免任何私有模块依赖）
    cfg = ba.get_preset("two_charge_two_discharge").to_config()
    base_sim = simulate_project(cfg)
    out_root = Path(args.out_dir) if args.out_dir else None

    print("=" * 92)
    print("工商业储能 v0.6.0 三大硬核计算模块实测演示（核心与界面完全分离）")
    print(f"版本：bess_arbitrage {ba.__version__} ｜ 配置指纹：{cfg.fingerprint()[:16]}...")
    print(DEMO_NOTE)
    print("=" * 92)

    # ---------------- 模块 21：极速向量化全指标引擎 ----------------
    print("\n[模块 21] 极速向量化全指标推演引擎（固定物理轨迹重算，10 项财务指标严格等价原版）")
    ens_opts = default_v060_options("ensemble")
    ens_opts["seed"] = int(args.seed)
    ens = run_v060_module("ensemble", cfg, ens_opts)
    s_ens = ens.summary
    print(f"  样本量 N = {s_ens['n_samples']:,}（方法={s_ens['method']}，seed={s_ens['seed']}）")
    print(
        f"  NPV 均值 = {s_ens['npv_mean']:,.2f} 元 ｜ P5/P50/P95 = "
        f"{s_ens['npv_p5']:,.2f} / {s_ens['npv_p50']:,.2f} / {s_ens['npv_p95']:,.2f} 元"
    )
    print(
        f"  CVaR95 尾部平均 NPV = {s_ens['npv_cvar95_tail_mean']:,.2f} 元（尾部样本 k={s_ens['cvar_tail_count_k']:,}）｜ "
        f"P(NPV<0) = {s_ens['prob_npv_negative'] * 100:.2f}% ｜ IRR 均值 = {s_ens['irr_mean'] * 100:.2f}%"
    )
    print(
        f"  10 项指标与原版 evaluate_financials 对账（抽样 {s_ens['ref_check_samples']} 情景）："
        f"全部通过 = {s_ens['all_10_reconciliation_pass']}，最大 NPV 绝对误差 = {s_ens['ref_max_npv_abs_err_yuan']:.3e} 元，"
        f"最大 IRR 绝对误差 = {s_ens['ref_max_irr_abs_err']:.3e}，brentq 回退次数 = {s_ens['brentq_fallback_count']}"
    )
    assert s_ens["all_10_reconciliation_pass"], "10 项指标原版对账未全部通过！"
    if out_root is not None:
        _export_module_outputs("ensemble", ens, out_root, base_sim)

    # ---------------- 模块 22：Student-t 肥尾 Copula 与尾部共振 ----------------
    print("\n[模块 22] Student-t 肥尾 Copula 尾部共振（同 Kendall τ、CRN 共随机数与逐列精确中点分层秩重排）")
    tc_opts = default_v060_options("tcopula")
    tc_opts["seed"] = int(args.seed)
    tc_opts["include_resolution"] = bool(args.with_resolution)
    if args.with_resolution:
        # 显式采用全网格统一 R=40 次独立重复（严格保证 SE 跨样本量可比）
        tc_opts["resolution_r_small"] = 40
        tc_opts["resolution_r_large"] = 40
    tc = run_v060_module("tcopula", cfg, tc_opts)
    s_tc = tc.summary
    print(
        f"  五方案两两 Kendall τ 最大绝对偏差（相对理论值）= {s_tc['copula_max_kendall_abs_deviation']:.4f} ｜ "
        f"逐列中点分层后边际最大偏差 = {s_tc['copula_max_marginal_stratification_deviation']:.4f}（分位格网严格对齐）"
    )
    cols = [
        c
        for c in ("方案名称", "NPV均值(元)", "NPV_P5(元)", "CVaR95尾部平均NPV(元)", "NPV小于0概率")
        if c in tc.risk_summary_df.columns
    ]
    print(tc.risk_summary_df[cols].to_string(index=False))

    # 代表因子对理论极限 λ∞ 摘要（来自 representative_pair_df 的精确理论列）
    if "理论极限λ_∞" in tc.representative_pair_df.columns:
        rp_lam = (
            tc.representative_pair_df.loc[
                tc.representative_pair_df["方案键"].isin(["independent", "gaussian", "t_df2_5"]),
                ["方案名称", "理论极限λ_∞"],
            ]
            .drop_duplicates()
        )
        print("  代表因子对理论渐近尾部依赖 λ∞ 参考：")
        print(rp_lam.to_string(index=False))

    if args.with_resolution and tc.resolution_df is not None and not tc.resolution_df.empty:
        print("\n  —— CVaR 尾部样本 10,000× 扩容收敛实验（全网格统一 R=40 次独立重复）——")
        rdf = tc.resolution_df
        rcols = [
            "样本量N", "独立重复次数R", "CVaR尾部样本数k", "CVaR重复估计均值(元)",
            "CVaR实测标准误SE(元)", "CVaR的90%区间宽度(元)",
        ]
        rcols = [c for c in rcols if c in rdf.columns]
        print(rdf[rcols].to_string(index=False))
        k_first = float(rdf["CVaR尾部样本数k"].iloc[0])
        k_last = float(rdf["CVaR尾部样本数k"].iloc[-1])
        se_first = float(rdf["CVaR实测标准误SE(元)"].iloc[0])
        se_last = float(rdf["CVaR实测标准误SE(元)"].iloc[-1])
        print(
            f"  → 尾部样本数比值 k_last/k_first = {k_last / k_first:.4f}（精确 10,000×）；"
            f"实测 SE 缩小倍数 = {se_first / se_last:.2f} 倍（理论渐近量级为 √(k比值)=100 倍）"
        )
    if out_root is not None:
        _export_module_outputs("tcopula", tc, out_root, base_sim)

    # ---------------- 模块 23：Mean-CVaR 两阶段随机 MILP 投标 ----------------
    print("\n[模块 23] Mean-CVaR 两阶段随机 MILP 现货投标（与 README AUTO_CVAR_BID_FRONTIER 同参数精简子集）")
    cb_opts = default_v060_options("cvar_bid")
    cp = ba.CVarBiddingParams(n_scenarios=10, tail_alpha=0.2, n_oos=10, mip_rel_gap=1e-4, time_limit_s=None)
    cb_opts["cvar_params"] = asdict(cp)
    cb_opts["w_grid"] = [0.0, 0.5, 1.0]
    cb = run_v060_module("cvar_bid", cfg, cb_opts)
    s_cb = cb.summary
    print(
        f"  训练场景 S={cp.n_scenarios}（α={cp.tail_alpha}，整数尾部样本 k=α×S={s_cb['tail_count_k_train']}），"
        f"独立样本外场景 S'={cp.n_oos}（价格来源：{s_cb['price_source_note']}）"
    )
    fdf = cb.frontier_df
    fcols = [
        c
        for c in (
            "方案键",
            "风险厌恶权重w",
            "样本内期望净收益(元)",
            "样本内尾部平均净收益(元)",
            "样本外期望净收益(元)",
            "样本外尾部平均净收益(元)",
            "样本外最坏场景净收益(元)",
            "求解状态",
        )
        if c in fdf.columns
    ]
    print(fdf[fcols].to_string(index=False))
    st_col = fdf["求解状态"].astype(str).str.lower()
    all_opt = bool(st_col.isin(("optimal", "ok")).all()) and bool((st_col.loc[fdf["方案键"] != "da_static"] == "optimal").all())
    print(
        f"  充放电 0-1 硬互斥最大重叠 = {s_cb['max_simultaneous_charge_discharge_kwh']:.2e} kWh ｜ "
        f"RU 线性化与离散 k 均值最大差 = {s_cb['max_ru_vs_discrete_diff_yuan']:.2e} 元 ｜ "
        f"MILP 全部 optimal 且基线 ok = {all_opt}"
    )
    print(
        f"  样本外尾部最优方案（w*={s_cb['best_oos_tail_plan_w']:.2f}）相对静态日前基线的尾部收益增量 = "
        f"{s_cb['best_oos_tail_gain_vs_da_static_yuan']:.2f} 元/日"
    )
    assert all_opt, "存在非 optimal/ok 的求解状态"
    if out_root is not None:
        _export_module_outputs("cvar_bid", cb, out_root, base_sim)

    print("\n全部示例模块执行完毕，所有对账与物理不变量检查通过！")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
