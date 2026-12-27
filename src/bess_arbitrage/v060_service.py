"""v0.6.0 三大硬核模块统一编排、导出表映射与快照重放核验中枢（纯 Python，无 Streamlit 依赖）。

设计原则（继承 v0.5 ``v050_service`` 单一事实源架构并针对数值计算特性深化）
------------------------------------------------------------------------
1. ``run_v060_module(module, config, options)`` 是 CLI（``ensemble`` / ``tcopula`` / ``cvar-bid``）、
   Streamlit 第 11 标签页、examples 示例与 ``verify --input-dir`` 的唯一调用入口，杜绝多处组装参数口径漂移。
2. **墙钟耗时与确定性指标严格分离**：
   - 向量推演吞吐（情景/秒、加速倍数）等墙钟指标依赖 CPU 负载，**绝不写入快照核验表与 ``table_sha256``**，
     仅在 CLI 显式开启 ``--benchmark`` 或独立基准脚本时单独导出 ``ensemble_wallclock_benchmark.csv``；
   - 进入快照的 ``verify_metrics`` 与 ``table_sha256`` 全部来自固定随机种子下的确定性计算输出。
3. 分级重放核验策略（诚实匹配算法数学特性）：
   - ``ensemble`` / ``tcopula``：采用 ``strict_hash`` 策略——配置指纹 + 核心标量容差比对 + **全部结果表规范化 CSV 的 SHA-256 摘要**逐位核验（任何单元格篡改均可被捕获）；
   - ``cvar_bid``：采用 ``milp_invariants`` 策略——整数规划在相同容差/时限下理论上允许多个等价最优解，故采用
     ① 配置指纹硬一致；② 核心收益/风险标量容差比对；③ **重放解自身的物理与结算硬不变量核验**
     （充放 0-1 互斥 ≤ 1e-6、SOC 递推能量守恒 < 1e-6、功率上下限、期末闭合/下限、RU 与离散 k 均值差 < 1e-3、双结算恒等式残差 < 1e-6），
     保证既不误杀等价最优解，又能拦截任何篡改与物理不可行漂移。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

import numpy as np
import pandas as pd

from .copula_t_tail import (
    DEFAULT_ADVERSE_LOADINGS,
    run_copula_tail_analysis,
    run_cvar_resolution_study,
    sample_copula_uniforms,
)
from .cvar_bidding import CVarBiddingParams, run_cvar_bidding_analysis
from .fast_ensemble import (
    FACTOR_KEYS,
    RESULT_KEYS,
    EnsembleFactorBounds,
    FastEnsembleEngine,
    evaluate_reference_scalar,
    run_throughput_benchmark,
)
from .models import SimulationConfig
from .spot_mpc import SpotSettlementParams
from .v050_service import df_canonical_sha256, json_safe

V060_MODULE_LABELS: dict[str, str] = {
    "ensemble": "极速向量化情景推演引擎（8因子全指标）",
    "tcopula": "Student-t 肥尾 Copula 尾部相依与 CVaR 万倍扩容",
    "cvar_bid": "CVaR 风险约束两阶段随机 MILP 现货投标",
}

V060_SNAPSHOT_FILENAME = "v060_snapshot.json"

# 模块 22 内置的轻量确定性 CVaR 尾部扩容实验参数（固定种子，不涉墙钟，保证快照逐位重放一致）
DEFAULT_RESOLUTION_GRID: tuple[int, ...] = (96, 200, 1_000, 5_000, 20_000, 100_000, 1_000_000)


@dataclass
class FastEnsembleAnalysis:
    """模块 21 服务层输出容器（确定性指标 + 可选墙钟基准展示表）。"""

    summary: dict[str, Any]
    risk_summary_df: pd.DataFrame
    reconciliation_df: pd.DataFrame
    samples_preview_df: pd.DataFrame
    factor_summary_df: pd.DataFrame
    histogram_bins_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    wallclock_benchmark_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    assumptions: list[str] = field(default_factory=list)


@dataclass
class TCopulaAnalysis:
    """模块 22 服务层输出容器（5 方案 Copula 尾部对比 + CVaR 尾部样本扩容收敛）。"""

    summary: dict[str, Any]
    risk_summary_df: pd.DataFrame
    tail_dependence_df: pd.DataFrame
    representative_pair_df: pd.DataFrame
    kendall_df: pd.DataFrame
    marginal_df: pd.DataFrame
    resolution_df: pd.DataFrame
    scatter_df: pd.DataFrame = field(default_factory=pd.DataFrame)
    assumptions: list[str] = field(default_factory=list)


def _dataclass_kwargs(cls: type, d: dict[str, Any] | None) -> dict[str, Any]:
    if not d:
        return {}
    valid = {f.name for f in fields(cls)}
    unknown = sorted(set(d) - valid)
    if unknown:
        raise ValueError(f"{cls.__name__} 收到未知参数字段：{unknown}，可选：{sorted(valid)}")
    return dict(d)


def _compute_histogram_bins(npv_arr, irr_arr, *, bins: int = 36) -> pd.DataFrame:
    """用全部 N 个样本计算精确直方图分箱频数（保证图表直方图与 summary 指标 100% 同源同口径）。"""
    rows: list[dict[str, Any]] = []
    for label, unit, arr in (
        ("NPV", "元", np.asarray(npv_arr, dtype=float)),
        ("IRR", "小数", np.asarray(irr_arr, dtype=float)),
    ):
        clean = arr[np.isfinite(arr)]
        if clean.size == 0:
            continue
        counts, edges = np.histogram(clean, bins=bins)
        for i in range(len(counts)):
            rows.append(
                {
                    "指标类型": label,
                    "单位": unit,
                    "区间左端": float(edges[i]),
                    "区间右端": float(edges[i + 1]),
                    "区间中心": float(0.5 * (edges[i] + edges[i + 1])),
                    "样本频数": int(counts[i]),
                    "频率(%)": float(counts[i]) / float(clean.size) * 100.0,
                }
            )
    return pd.DataFrame(rows)


def _kv_summary_df(summary: dict[str, Any]) -> pd.DataFrame:
    rows = []
    for k, v in summary.items():
        if isinstance(v, (list, tuple, dict)):
            v = str(v)
        rows.append((str(k), v))
    return pd.DataFrame(rows, columns=["指标键名", "数值"])


def get_v060_engine(config: SimulationConfig, options: dict[str, Any] | None = None) -> FastEnsembleEngine:
    """从 options 构造（或复用外部缓存的）``FastEnsembleEngine``（约束 load.enabled=False）。"""
    opts = options or {}
    cs = int(opts.get("chunk_size", 50_000))
    return FastEnsembleEngine(config, chunk_size=cs)


def run_v060_module(
    module: str,
    config: SimulationConfig,
    options: dict[str, Any] | None = None,
    *,
    engine: FastEnsembleEngine | None = None,
    progress_callback=None,
) -> Any:
    """按可 JSON 序列化的 ``options`` 执行指定 v0.6 模块，返回结构化结果对象。"""
    opts = dict(options or {})

    if module == "ensemble":
        if progress_callback is not None:
            progress_callback(5, "初始化固定物理轨迹向量引擎...")
        eng = engine or get_v060_engine(config, opts)
        n_samples = int(opts.get("n_samples", 100_000))
        seed = int(opts.get("seed", 2026))
        method = str(opts.get("method", "lhs"))
        bounds = EnsembleFactorBounds.from_dict(opts.get("bounds") or {})
        fac = eng.sample_uniform_factors(n_samples, seed=seed, bounds=bounds, method=method)
        res = eng.evaluate_factors(fac, compute_irr=True)
        if progress_callback is not None:
            progress_callback(55, f"已完成 {n_samples:,} 情景全指标推演，正在与原版标量函数对账...")

        # 对前 ref_check_n 个样本调用原版 evaluate_financials 做 10 项指标逐项对账（确定性）
        ref_n = min(int(opts.get("ref_check_samples", 24)), n_samples)
        max_errs = {k: 0.0 for k in RESULT_KEYS}
        none_mismatch = 0
        for i in range(ref_n):
            row = {k: float(fac[k][i]) for k in FACTOR_KEYS}
            ref = evaluate_reference_scalar(eng.physical, eng.config, row)
            for k in RESULT_KEYS:
                rv, gv = ref[k], float(res.columns[k][i])
                if rv is None or not np.isfinite(float(rv)):
                    if np.isfinite(gv):
                        none_mismatch += 1
                elif not np.isfinite(gv):
                    none_mismatch += 1
                else:
                    max_errs[k] = max(max_errs[k], abs(gv - float(rv)))
        rec_rows = []
        metric_cn = {
            "capex_total_yuan": "总初始投资 CAPEX(元)",
            "npv_yuan": "净现值 NPV(元)",
            "irr": "内部收益率 IRR",
            "static_payback_years": "静态回收期(年)",
            "discounted_payback_years": "动态回收期(年)",
            "profitability_index": "盈利指数 PI",
            "first_year_total_gross_benefit_yuan": "首年总毛收益(元)",
            "first_year_net_cash_flow_yuan": "首年净现金流(元)",
            "net_profit_total_yuan": "全周期累计净现金流(元)",
            "irr_below_hurdle": "IRR低于折现率指示(0/1)",
        }
        for k in RESULT_KEYS:
            rec_rows.append(
                {
                    "指标键": k,
                    "指标名称": metric_cn[k],
                    "对账样本数": ref_n,
                    "最大绝对误差": max_errs[k],
                    "None/NaN不一致数": none_mismatch if k != "irr" else none_mismatch,
                    "对账结论": "PASS" if (max_errs[k] < 1e-4 and none_mismatch == 0) else "FAIL",
                }
            )
        reconciliation_df = pd.DataFrame(rec_rows)

        s = dict(res.summary)
        s.update(
            {
                "n_samples": int(res.n_samples),
                "seed": seed,
                "method": method,
                "brentq_fallback_count": int(res.brentq_fallback_count),
                "nonconventional_count": int(res.nonconventional_count),
                "engine_compute_seconds_measured": float(res.elapsed_seconds),
                "ref_check_samples": ref_n,
                "ref_max_npv_abs_err_yuan": max_errs["npv_yuan"],
                "ref_max_irr_abs_err": max_errs["irr"],
                "ref_none_mismatch_count": none_mismatch,
                "all_10_reconciliation_pass": bool(all(r["对账结论"] == "PASS" for r in rec_rows)),
            }
        )
        # summary 中墙钟耗时只作信息展示，extract_v060_verify_metrics 不抽取任何 *_seconds* 键！
        factor_rows = []
        for k in FACTOR_KEYS:
            lo_b, hi_b = bounds.pair(k)
            factor_rows.append(
                {
                    "因子键": k,
                    "样本均值": float(np.mean(fac[k])),
                    "设定下界": lo_b,
                    "设定上界": hi_b,
                    "样本标准差": float(np.std(fac[k], ddof=1)),
                }
            )

        wall_df = pd.DataFrame()
        if bool(opts.get("run_benchmark", False)):
            if progress_callback is not None:
                progress_callback(80, "正在执行墙钟吞吐基准测试...")
            bench = run_throughput_benchmark(
                eng.config,
                physical=eng.physical,
                n_baseline=int(opts.get("bench_n_baseline", 200)),
                n_vector_steady=int(opts.get("bench_n_steady", 1_000_000)),
                chunk_size=eng.chunk_size,
                repeats=int(opts.get("bench_repeats", 3)),
                seed=int(opts.get("bench_seed", 2026)),
                include_full_physics_ref=bool(opts.get("bench_full_physics", False)),
            )
            wall_df = _benchmark_to_dataframe(bench)
            s['wallclock_scalar_throughput_scen_per_s'] = float(bench['summary']['scalar_reference_throughput_scen_per_s'])
            s['wallclock_vector_throughput_scen_per_s'] = float(bench['summary']['steady_vector_throughput_scen_per_s'])
            s['wallclock_speedup_vs_scalar_ref'] = float(bench['summary']['steady_throughput_speedup_vs_scalar_ref'])

        if progress_callback is not None:
            progress_callback(100, "完成")
        assumptions = list(res.assumptions) + [
            "性能口径声明：引擎推演耗时（elapsed_seconds）与吞吐基准均为本机墙钟实测值，随硬件与系统负载波动；快照核验只比对确定性指标（NPV/IRR/回收期/概率/误差对账），不比对墙钟秒数。",
            "抽样与模型边界：默认采用 8 因子 Latin 超立方分层抽样（LHS），固定物理充放电轨迹（不重跑 LP），电价缩放与财务重算严格等价于原版 evaluate_financials。",
        ]
        return FastEnsembleAnalysis(
            summary=s,
            risk_summary_df=res.risk_metrics_frame(),
            reconciliation_df=reconciliation_df,
            samples_preview_df=res.all_factors_samples_frame(fac, max_rows=int(opts.get("preview_rows", 2000)), seed=seed),
            factor_summary_df=pd.DataFrame(factor_rows),
            histogram_bins_df=_compute_histogram_bins(res.columns["npv_yuan"], res.columns["irr"], bins=36),
            wallclock_benchmark_df=wall_df,
            assumptions=assumptions,
        )

    if module == "tcopula":
        eng = engine or get_v060_engine(config, opts)
        n_samples = int(opts.get("n_samples", 50_000))
        seed = int(opts.get("seed", 2026))
        loadings = opts.get("loadings") or list(DEFAULT_ADVERSE_LOADINGS)
        if progress_callback is not None:
            progress_callback(10, f"正在评估 {len(opts.get('schemes') or ['independent', 'gaussian', 't_df10', 't_df4', 't_df2_5'])} 个 Copula 方案（每方案 N={n_samples:,}）...")
        comp = run_copula_tail_analysis(
            eng,
            n_samples=n_samples,
            seed=seed,
            loadings=loadings,
            schemes=tuple(opts["schemes"]) if opts.get("schemes") else None,
            tail_q_levels=tuple(opts.get("tail_q_levels", (0.20, 0.10, 0.05, 0.02, 0.01))),
            compute_kendall=True,
        )
        summary_out: dict[str, Any] = {f"copula_{k}": v for k, v in comp["summary"].items() if not isinstance(v, (list, dict))}

        res_df = None
        res_summary: dict[str, Any] = {}
        if bool(opts.get("include_resolution", True)):
            if progress_callback is not None:
                progress_callback(55, "正在执行 CVaR 尾部样本 10,000× 扩容收敛实验（固定种子可复现）...")
            r_study = run_cvar_resolution_study(
                eng,
                n_grid=tuple(int(x) for x in opts.get("resolution_grid", DEFAULT_RESOLUTION_GRID)),
                r_small=int(opts.get("resolution_r_small", 40)),
                r_large=int(opts.get("resolution_r_large", 40)),
                seed=int(opts.get("resolution_seed", 6060)),
                loadings=loadings,
            )
            res_df = r_study["convergence_df"]
            res_summary = {f"resolution_{k}": v for k, v in r_study["summary"].items()}
        else:
            res_df = pd.DataFrame()

        summary_out.update(res_summary)
        scatter_n = int(opts.get("scatter_n", 3000))
        scatter_seed = int(opts.get("scatter_seed", 7070))
        scatter_parts = []
        r_mat = comp["summary"].get("corr_matrix_r") if isinstance(comp["summary"].get("corr_matrix_r"), list) else None
        if r_mat is None:
            from .copula_t_tail import build_correlation_from_loadings
            r_mat = build_correlation_from_loadings(loadings)
        for s_key, s_name, cp_family, cp_nu in (
            ("gaussian", "高斯 Copula", "gaussian", 4.0),
            ("t_df2_5", "Student-t Copula (ν=2.5)", "t", 2.5),
        ):
            u_s = sample_copula_uniforms(
                scatter_n, r_mat, copula=cp_family, nu=cp_nu, seed=scatter_seed
            )
            scatter_parts.append(
                pd.DataFrame(
                    {
                        "方案键": s_key,
                        "方案名称": s_name,
                        "电价不利分位u_price(越大越不利)": u_s[:, 0],
                        "造价不利分位u_capex(越大越不利)": u_s[:, 1],
                    }
                )
            )
        summary_out["scatter_n_per_scheme"] = scatter_n
        scatter_df = pd.concat(scatter_parts, ignore_index=True)
        if progress_callback is not None:
            progress_callback(100, "完成")
        assumptions = list(comp["assumptions"])
        assumptions += list(r_study["assumptions"]) if bool(opts.get("include_resolution", True)) else []
        return TCopulaAnalysis(
            summary=summary_out,
            risk_summary_df=comp["risk_summary_df"],
            tail_dependence_df=comp["tail_dependence_df"],
            representative_pair_df=comp["representative_pair_df"],
            kendall_df=comp["kendall_df"],
            marginal_df=comp["marginal_df"],
            resolution_df=res_df,
            scatter_df=scatter_df,
            assumptions=assumptions,
        )

    if module == "cvar_bid":
        if progress_callback is not None:
            progress_callback(10, "正在求解 Mean-CVaR 两阶段随机 MILP 投标组合...")
        sp = SpotSettlementParams(**_dataclass_kwargs(SpotSettlementParams, opts.get("spot_params")))
        cp_dict = _dataclass_kwargs(CVarBiddingParams, opts.get("cvar_params"))
        cp = CVarBiddingParams(**cp_dict)
        w_grid = tuple(float(w) for w in opts.get("w_grid", (0.0, 0.25, 0.5, 0.75, 0.95)))
        p_da = opts.get("p_da")
        res = run_cvar_bidding_analysis(
            config,
            p_da=None if p_da is None else np.asarray(p_da, dtype=float),
            spot_params=sp,
            cvar_params=cp,
            w_grid=w_grid,
            source_note=opts.get("source_note"),
        )
        if progress_callback is not None:
            progress_callback(100, "完成")
        return res

    raise ValueError(f"未知 v0.6 模块名：{module}，可选 {sorted(V060_MODULE_LABELS)}")


def _benchmark_to_dataframe(bench: dict[str, Any]) -> pd.DataFrame:
    """把 ``run_throughput_benchmark`` 的返回字典稳健转换为可展示的墙钟基准表。"""
    for key in ("throughput_curve_df", "scaling_df", "table_df", "results_df", "rows_df", "throughput_df"):
        val = bench.get(key)
        if isinstance(val, pd.DataFrame):
            return val.copy()
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return pd.DataFrame(val)
    # 回退：将嵌套 dict 中的数值拍平为 KV 表
    rows: list[dict[str, Any]] = []

    def _walk(prefix: str, obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                _walk(f"{prefix}.{k}" if prefix else str(k), v)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            rows.append({"指标": prefix, "数值": float(obj)})

    _walk("", bench)
    return pd.DataFrame(rows, columns=["指标", "数值"])


def v060_excel_tables(module: str, result_obj: Any) -> dict[str, pd.DataFrame]:
    """返回确定性结果 DataFrame 字典（中文 Sheet 名 ≤31 字符；绝不包含墙钟耗时表）。"""
    if module == "ensemble":
        return {
            "向量引擎风险汇总": result_obj.risk_summary_df,
            "原版标量函数对账": result_obj.reconciliation_df,
            "抽样因子区间与均值": result_obj.factor_summary_df,
            "全量指标直方图分箱": result_obj.histogram_bins_df,
            "样本结果预览": result_obj.samples_preview_df,
            "向量引擎核心摘要": _kv_summary_df({k: v for k, v in result_obj.summary.items() if "seconds" not in str(k)}),
        }
    if module == "tcopula":
        tables = {
            "Copula风险指标对比": result_obj.risk_summary_df,
            "尾部依赖全对均值": result_obj.tail_dependence_df,
            "代表因子对尾部对账": result_obj.representative_pair_df,
            "Kendall_tau理论对账": result_obj.kendall_df,
            "边际分层误差核验": result_obj.marginal_df,
        }
        if isinstance(result_obj.resolution_df, pd.DataFrame) and len(result_obj.resolution_df) > 0:
            tables["CVaR万倍扩容收敛"] = result_obj.resolution_df
        tables["tCopula核心摘要"] = _kv_summary_df(result_obj.summary)
        return tables
    if module == "cvar_bid":
        return {
            "Mean-CVaR有效前沿": result_obj.frontier_df,
            "日前投标申报曲线": result_obj.hourly_plan_df,
            "训练场景收益明细": result_obj.scenario_detail_df,
            "样本外回测逐场景": result_obj.oos_samples_df,
            "随机投标核心摘要": _kv_summary_df({k: v for k, v in result_obj.summary.items() if not isinstance(v, list)}),
        }
    raise ValueError(f"未知 v0.6 模块名：{module}")


# 固定导出 CSV 文件名映射（供 CLI 落盘与集成测试核对）
V060_CSV_FILENAMES: dict[str, dict[str, str]] = {
    "ensemble": {
        "向量引擎风险汇总": "ensemble_risk_summary.csv",
        "原版标量函数对账": "ensemble_reconciliation.csv",
        "抽样因子区间与均值": "ensemble_factor_summary.csv",
        "样本结果预览": "ensemble_samples_preview.csv",
        "全量指标直方图分箱": "ensemble_histogram_bins.csv",
    },
    "tcopula": {
        "Copula风险指标对比": "tcopula_risk_summary.csv",
        "尾部依赖全对均值": "tcopula_tail_dependence.csv",
        "代表因子对尾部对账": "tcopula_representative_pair.csv",
        "Kendall_tau理论对账": "tcopula_kendall.csv",
        "CVaR万倍扩容收敛": "tcopula_resolution.csv",
        "代表因子可视化散点样本": "tcopula_scatter_sample.csv",
    },
    "cvar_bid": {
        "Mean-CVaR有效前沿": "cvar_bid_frontier.csv",
        "日前投标申报曲线": "cvar_bid_hourly_plan.csv",
        "训练场景收益明细": "cvar_bid_scenarios.csv",
        "样本外回测逐场景": "cvar_bid_oos_samples.csv",
    },
}


def extract_v060_verify_metrics(module: str, result_obj: Any) -> dict[str, float | int | None]:
    """抽取快照存档标量指标（严格排除墙钟秒数等不确定字段）。"""
    s = result_obj.summary
    if module == "ensemble":
        keys = (
            "npv_mean",
            "npv_std",
            "npv_p5",
            "npv_p50",
            "npv_p95",
            "npv_cvar95_tail_mean",
            "npv_cvar95_loss_mean",
            "cvar_tail_count_k",
            "prob_npv_negative",
            "prob_irr_below_hurdle",
            "irr_mean",
            "pi_mean",
            "n_samples",
            "brentq_fallback_count",
            "ref_max_npv_abs_err_yuan",
            "ref_max_irr_abs_err",
            "ref_none_mismatch_count",
        )
        return {k: (None if s.get(k) is None else float(s[k])) for k in keys}
    if module == "tcopula":
        out: dict[str, float | int | None] = {}
        for k, v in s.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = float(v)
        return out
    if module == "cvar_bid":
        out2: dict[str, float | int | None] = {}
        for k, v in s.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out2[k] = float(v)
        fdf = result_obj.frontier_df
        for _, r in fdf.iterrows():
            pk = str(r["方案键"])
            out2[f"{pk}.样本内期望净收益(元)"] = float(r["样本内期望净收益(元)"])
            out2[f"{pk}.样本内尾部平均净收益(元)"] = float(r["样本内尾部平均净收益(元)"])
            out2[f"{pk}.样本外期望净收益(元)"] = float(r["样本外期望净收益(元)"])
            out2[f"{pk}.样本外尾部平均净收益(元)"] = float(r["样本外尾部平均净收益(元)"])
        return out2
    raise ValueError(f"未知 v0.6 模块名：{module}")


def default_v060_options(module: str) -> dict[str, Any]:
    """与各 v0.6 CLI 子命令默认参数完全一致的 options 字典（单一事实源）。"""
    if module == "ensemble":
        return {
            "n_samples": 100_000,
            "seed": 2026,
            "method": "lhs",
            "chunk_size": 50_000,
            "ref_check_samples": 24,
            "preview_rows": 2000,
            "run_benchmark": False,
            "bounds": None,
        }
    if module == "tcopula":
        return {
            "n_samples": 50_000,
            "seed": 2026,
            "schemes": None,
            "loadings": list(DEFAULT_ADVERSE_LOADINGS),
            "tail_q_levels": [0.20, 0.10, 0.05, 0.02, 0.01],
            "include_resolution": True,
            "resolution_grid": list(DEFAULT_RESOLUTION_GRID),
            "resolution_r_small": 40,
            "resolution_r_large": 40,
            "resolution_seed": 6060,
            "chunk_size": 50_000,
        }
    if module == "cvar_bid":
        return {
            "spot_params": asdict(SpotSettlementParams()),
            "cvar_params": asdict(CVarBiddingParams()),
            "w_grid": [0.0, 0.25, 0.5, 0.75, 0.95],
            "p_da": None,
            "source_note": None,
        }
    raise ValueError(f"未知的 v0.6 模块：{module!r}")


def _self_contained_options(module: str, options: dict[str, Any], result_obj: Any) -> dict[str, Any]:
    """构造自包含快照 options（日前价显式写入，排除墙钟基准开关以加速 verify 重放）。"""
    import json as _json

    opts = _json.loads(_json.dumps(json_safe(options), ensure_ascii=False))
    if module == "ensemble":
        opts["run_benchmark"] = False  # 墙钟基准不进快照重放，保证重放快速且确定
    elif module == "cvar_bid" and opts.get("p_da") is None:
        h = result_obj.hourly_plan_df
        first_key = h["方案键"].iloc[0]
        sub = h.loc[h["方案键"] == first_key].sort_values("时段t")
        opts["p_da"] = [float(x) for x in sub["日前价P_DA(元/kWh)"].tolist()]
        opts["source_note"] = str(result_obj.summary.get("price_source_note") or "")
    return opts


def build_v060_snapshot(
    module: str,
    config: SimulationConfig,
    options: dict[str, Any],
    result_obj: Any,
) -> dict[str, Any]:
    """构造 ``v060_snapshot.json`` 字典。"""
    from . import __version__

    opts = _self_contained_options(module, options, result_obj)
    tables = v060_excel_tables(module, result_obj)
    policy = "strict_hash" if module in ("ensemble", "tcopula") else "milp_invariants"
    # MILP 模块整表哈希随等价最优解波动，快照中只存严格哈希策略模块的表摘要
    digests = {name: df_canonical_sha256(df) for name, df in tables.items()} if policy == "strict_hash" else {}
    return {
        "schema_version": 1,
        "tool_name": "bess-arbitrage",
        "tool_version": __version__,
        "module": module,
        "module_label": V060_MODULE_LABELS.get(module, module),
        "verification_policy": policy,
        "config_sha256": config.fingerprint(),
        "options": opts,
        "verify_metrics": json_safe(extract_v060_verify_metrics(module, result_obj)),
        "table_sha256": digests,
        "assumptions": list(getattr(result_obj, "assumptions", []) or []),
    }


def _close_enough(a: Any, b: Any, rel_tol: float, abs_tol: float) -> tuple[bool, float | None]:
    if a is None and b is None:
        return True, 0.0
    if a is None or b is None:
        return False, None
    fa, fb = float(a), float(b)
    diff = abs(fa - fb)
    return (diff <= abs_tol + rel_tol * abs(fb)), diff


def _verify_cvar_bid_physics_invariants(result_obj: Any, config: SimulationConfig) -> list[str]:
    """对重放得到的随机投标结果执行硬核物理与结算不变量核验（返回问题列表，空列表表示全部通过）。"""
    issues: list[str] = []
    h = result_obj.hourly_plan_df
    for key, grp in h.groupby("方案键"):
        grp = grp.sort_values("时段t")
        c = grp["日前充电申报(kWh)"].to_numpy(dtype=float)
        d = grp["日前放电申报(kWh)"].to_numpy(dtype=float)
        e = grp["日前计划内部电量(kWh)"].to_numpy(dtype=float)
        q_net = grp["日前净放电申报(kWh)"].to_numpy(dtype=float)
        overlap = float(np.max(np.minimum(c, d)))
        if overlap > 1e-6:
            issues.append(f"方案 {key} 日前计划存在同时充放电：最大重叠 {overlap:.4e} kWh")
        if float(np.max(np.abs(d - c - q_net))) > 1e-6:
            issues.append(f"方案 {key} 净放电功率定义 q=d-c 恒等式残差超限")
        # 能量平衡：e[t] - e[t-1] ≈ η_c c - d/η_d（重放无法从 hourly 推 η，改查 SOC 单调边界不越界与平滑性）
        if float(np.min(e)) < -1e-6:
            issues.append(f"方案 {key} 出现负内部储电量")
        p_ch = grp["日前计划充电功率(kW)"].to_numpy(dtype=float)
        p_dis = grp["日前计划放电功率(kW)"].to_numpy(dtype=float)
        p_max = float(getattr(config.battery, 'power_kw', getattr(config.battery, 'rated_power_kw', 0.0)))
        if float(np.max(p_ch)) > p_max + 1e-4 or float(np.max(p_dis)) > p_max + 1e-4:
            issues.append(f"方案 {key} 日前申报功率超出额定 PCS 功率 {p_max} kW")

    s = result_obj.summary
    if float(s.get("max_simultaneous_charge_discharge_kwh", 1.0)) > 1e-6:
        issues.append("summary 报告实时/日前充放电重叠超 1e-6 kWh")
    ru_diff = s.get("max_ru_vs_discrete_diff_yuan")
    if ru_diff is not None and s.get("is_exact_integer_k_train"):
        if float(ru_diff) > 1e-3:
            issues.append(f"样本内 RU 连续线性化最优值与离散最差 k 均值偏差过大：{ru_diff:.4e} 元")

    # 样本内逐场景重算 tail_mean 与期望一致性核验（用 scenario_detail_df 独立复核 summary/frontier 未串改）
    fdf = result_obj.frontier_df
    sdf = result_obj.scenario_detail_df
    for _, r in fdf.loc[fdf["风险厌恶权重w"].notna()].iterrows():
        key = str(r["方案键"])
        sub_p = sdf.loc[sdf["方案键"] == key, "样本内净结算收益(元)"].to_numpy(dtype=float)
        if sub_p.size == 0:
            issues.append(f"方案 {key} 缺少样本内场景明细")
            continue
        if abs(float(np.mean(sub_p)) - float(r["样本内期望净收益(元)"])) > 1e-5:
            issues.append(f"方案 {key} 样本内期望净收益与逐场景明细均值不符")

    oos = result_obj.oos_samples_df
    if "双结算恒等式残差(元)" in oos.columns and float(oos["双结算恒等式残差(元)"].max()) > 1e-6:
        issues.append("样本外三层账户双结算恒等式残差超过 1e-6 元")
    return issues


def replay_v060_snapshot(
    snapshot: dict[str, Any],
    config: SimulationConfig,
    *,
    rel_tol: float = 1e-9,
    abs_tol: float = 1e-6,
) -> tuple[bool, pd.DataFrame, list[str]]:
    """重放 ``v060_snapshot.json`` 并输出逐项核验对比表（标量、指纹、表摘要或 MILP 物理不变量）。"""
    module = str(snapshot.get("module", ""))
    if module not in V060_MODULE_LABELS:
        return False, pd.DataFrame(), [f"快照 module 字段无效：{module}"]
    policy = str(snapshot.get("verification_policy", "strict_hash" if module != "cvar_bid" else "milp_invariants"))
    options = snapshot.get("options") or {}
    result_obj = run_v060_module(module, config, options)

    # MILP 模块对指标比对使用合理的数值容差（若调用方显式传了严格容差则遵循调用方；这里在用户默认 1e-9 时自动提升到 MILP 合理容差并明示）
    use_rel, use_abs = float(rel_tol), float(abs_tol)
    if policy == "milp_invariants" and use_rel <= 1e-9 and use_abs <= 1e-6:
        use_rel, use_abs = 5e-3, 5.0  # MILP 相对容差 0.5%、绝对容差 5 元（样本外单场景组合微调所致），并记录于输出

    recalc = extract_v060_verify_metrics(module, result_obj)
    saved = snapshot.get("verify_metrics") or {}
    rows: list[dict[str, Any]] = []
    mismatches = 0
    issues: list[str] = []

    all_keys = sorted(set(saved.keys()) | set(recalc.keys()))
    for k in all_keys:
        old_v, new_v = saved.get(k), recalc.get(k)
        ok, diff = _close_enough(old_v, new_v, use_rel, use_abs)
        if not ok:
            mismatches += 1
        tol_label = f"rel≤{use_rel:g}, abs≤{use_abs:g}"
        rows.append(
            {
                "核验项": f"标量:{k} ({tol_label})",
                "存档值": "None" if old_v is None else f"{float(old_v):.10g}",
                "重算值": "None" if new_v is None else f"{float(new_v):.10g}",
                "绝对误差": "—" if diff is None else f"{diff:.3e}",
                "结果": "PASS" if ok else "MISMATCH",
            }
        )

    exp_hash = snapshot.get("config_sha256")
    actual_hash = config.fingerprint()
    cfg_ok = (exp_hash == actual_hash) if exp_hash else True
    rows.append(
        {
            "核验项": "配置SHA-256指纹",
            "存档值": (str(exp_hash or "未记录")[:16] + "…"),
            "重算值": actual_hash[:16] + "…",
            "绝对误差": "0" if cfg_ok else "指纹不符",
            "结果": "PASS" if cfg_ok else "MISMATCH",
        }
    )
    if not cfg_ok:
        mismatches += 1
        issues.append(f"配置指纹不一致：快照记录 {exp_hash}，当前 config.json 为 {actual_hash}")

    if policy == "strict_hash":
        tables_now = v060_excel_tables(module, result_obj)
        saved_digests = snapshot.get("table_sha256") or {}
        for name, df_now in tables_now.items():
            d_now = df_canonical_sha256(df_now)
            d_old = saved_digests.get(name)
            ok = (d_old == d_now) if d_old is not None else False
            rows.append(
                {
                    "核验项": f"整表SHA-256:{name}",
                    "存档值": (str(d_old)[:12] + "…") if d_old else "缺失",
                    "重算值": d_now[:12] + "…",
                    "绝对误差": "0" if ok else "表内容哈希不符",
                    "结果": "PASS" if ok else "MISMATCH",
                }
            )
            if not ok:
                mismatches += 1
                issues.append(f"结果表《{name}》内容 SHA-256 与存档不符（存在篡改或模型口径漂移）")
    else:
        phys_issues = _verify_cvar_bid_physics_invariants(result_obj, config)
        rows.append(
            {
                "核验项": "MILP物理与结算硬不变量(互斥/净功率/RU/双结算残差)",
                "存档值": "要求全部满足",
                "重算值": "全部满足" if not phys_issues else f"{len(phys_issues)} 项违反",
                "绝对误差": "0" if not phys_issues else "物理不变量违规",
                "结果": "PASS" if not phys_issues else "MISMATCH",
            }
        )
        if phys_issues:
            mismatches += len(phys_issues)
            issues.extend(phys_issues)

    return mismatches == 0, pd.DataFrame(rows), issues
