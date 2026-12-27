"""v0.5.0 五大进阶模块的统一编排、导出表汇总与确定性快照重放中枢（纯 Python，无 Streamlit 依赖）。

为什么单独设 ``v050_service.py``
--------------------------------
CLI 子命令、Streamlit 第 10 标签页、examples 示例脚本与 ``verify --input-dir`` 快照核验需要调用完全相同的参数装配与结果重算逻辑。
若在各入口分别手写组装参数，极易出现「网页算的是一个口径、CLI 或 verify 重放的是另一个口径」的漂移。
本模块提供单一事实源（Single Source of Truth）：
- ``run_v050_module(module, config, options)``：按可 JSON 序列化的 ``options`` 字典执行对应核心模块纯函数；
- ``v050_excel_tables(module, result)``：把模块结果映射为中文 Sheet 名（均 < 31 字符）的整洁 DataFrame 字典；
- ``build_v050_snapshot`` / ``replay_v050_snapshot``：把精确入参（含现货价格序列与叠加电价序列）落盘为 ``v050_snapshot.json``，
  重放时同时核对：① 主配置 SHA-256 指纹；② 核心经济标量逐项重算差值；③ 全部结果表的规范化 CSV SHA-256 摘要（任何单元格改动均可被拦截）。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, fields
from datetime import timedelta
from typing import Any

import numpy as np
import pandas as pd

from .augmentation import AugmentationParams, run_augmentation_analysis
from .copula_risk import CopulaRiskParams, run_copula_risk_analysis
from .debt_sculpting import SculptingParams, run_debt_sculpting_analysis
from .financing import FinancingParams
from .models import SimulationConfig
from .revenue_stacking import StackingParams, run_revenue_stacking_analysis
from .simulation import ProjectResult, simulate_project
from .spot_mpc import SpotSettlementParams, run_spot_trading_analysis
from .uncertainty import RiskBounds

MODULE_LABELS: dict[str, str] = {
    "spot": "独立储能现货双结算与滚动 MPC",
    "stacking": "多市场收益叠加 MILP（峰谷套利+需求响应）",
    "sculpting": "DSCR 偿债塑形与最大可贷额度反推",
    "augmentation": "电芯增容时点×比例寻优与报价盈亏平衡",
    "copula": "高斯 Copula 相关尾部风险 VaR/CVaR 与归因",
}

V050_SNAPSHOT_FILENAME = "v050_snapshot.json"


def json_safe(obj: Any) -> Any:
    """递归把 numpy 标量、元组、不可序列化数值转换为标准 JSON 类型（NaN/Inf → None）。"""
    import math

    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        fv = float(obj)
        return None if (math.isnan(fv) or math.isinf(fv)) else fv
    return obj


def _dataclass_kwargs(cls: type, d: dict[str, Any] | None) -> dict[str, Any]:
    """只保留 dataclass 已声明字段的键，避免多余参数触发 TypeError。"""
    if not d:
        return {}
    valid = {f.name for f in fields(cls)}
    unknown = sorted(set(d) - valid)
    if unknown:
        raise ValueError(f"{cls.__name__} 收到未知参数字段：{unknown}，可选：{sorted(valid)}")
    return dict(d)


def default_stacking_prices(config: SimulationConfig, days: int, dt_hours: float = 1.0) -> np.ndarray:
    """与 ``run_revenue_stacking_analysis`` 默认取价逻辑逐行一致的前 ``days`` 天分时电价数组。"""
    from .tariff import build_price_series

    base_df = build_price_series(config.tariff_rules, config.dispatch.calendar_year, config.dispatch.interval_minutes)
    start_ts = base_df.index[0]
    target_idx = pd.date_range(
        start_ts,
        start_ts + timedelta(hours=float(days) * 24.0),
        freq=timedelta(hours=float(dt_hours)),
        inclusive="left",
    )
    return base_df["price"].reindex(target_idx, method="ffill").to_numpy(dtype=float)


def run_v050_module(
    module: str,
    config: SimulationConfig,
    options: dict[str, Any] | None = None,
    *,
    baseline_result: ProjectResult | None = None,
    progress_callback=None,
) -> Any:
    """按可序列化 ``options`` 字典执行指定 v0.5 模块并返回对应结果对象（核心与界面完全解耦）。"""
    opts = dict(options or {})
    if module == "spot":
        p_dict = _dataclass_kwargs(SpotSettlementParams, opts.get("params"))
        sp = SpotSettlementParams(**p_dict)
        p_da = opts.get("p_da")
        p_rt = opts.get("p_rt")
        return run_spot_trading_analysis(
            config,
            p_da=None if p_da is None else np.asarray(p_da, dtype=float),
            p_rt=None if p_rt is None else np.asarray(p_rt, dtype=float),
            params=sp,
            days=int(opts.get("days", 3)),
            seed=int(opts.get("seed", 42)),
            volatility=float(opts.get("volatility", 0.35)),
            source_note=opts.get("source_note"),
        )

    if module == "stacking":
        p_dict = _dataclass_kwargs(StackingParams, opts.get("params"))
        if "fixed_dr_days" in p_dict and p_dict["fixed_dr_days"] is not None:
            p_dict["fixed_dr_days"] = tuple(int(x) for x in p_dict["fixed_dr_days"])
        sp = StackingParams(**p_dict)
        prices = opts.get("prices")
        days = int(opts.get("days", 30))
        p_arr = default_stacking_prices(config, days, sp.dt_hours) if prices is None else np.asarray(prices, dtype=float)
        return run_revenue_stacking_analysis(
            config,
            prices=p_arr,
            params=sp,
            days=days,
            include_subsidy_curve=bool(opts.get("include_subsidy_curve", True)),
            include_break_even=bool(opts.get("include_break_even", True)),
        )

    if module == "sculpting":
        fp = FinancingParams(**_dataclass_kwargs(FinancingParams, opts.get("financing")))
        sp = SculptingParams(**_dataclass_kwargs(SculptingParams, opts.get("sculpt")))
        spread = float(opts.get("spread_multiplier", 1.0))
        base_res = baseline_result if baseline_result is not None else simulate_project(
            config, spread_multiplier=spread, keep_hourly=False
        )
        # 若外部传入的 baseline_result 的 spread 与 options 不一致，优先保证可重放一致性：调用方须传同口径 baseline
        return run_debt_sculpting_analysis(
            base_res,
            params=fp,
            sculpt_params=sp,
            comparison_loan_ratio=opts.get("comparison_loan_ratio"),
        )

    if module == "augmentation":
        p_dict = _dataclass_kwargs(AugmentationParams, opts.get("params"))
        if "boost_ratios" in p_dict and p_dict["boost_ratios"] is not None:
            p_dict["boost_ratios"] = tuple(float(x) for x in p_dict["boost_ratios"])
        if "aug_start_years" in p_dict and p_dict["aug_start_years"] is not None:
            p_dict["aug_start_years"] = tuple(int(x) for x in p_dict["aug_start_years"])
        ap = AugmentationParams(**p_dict)
        return run_augmentation_analysis(
            config,
            params=ap,
            baseline_result=baseline_result,
            max_workers=2,
        )

    if module == "copula":
        p = CopulaRiskParams(**_dataclass_kwargs(CopulaRiskParams, opts.get("params")))
        b = RiskBounds(**_dataclass_kwargs(RiskBounds, opts.get("bounds")))
        schemes = opts.get("schemes")
        schemes_arg = None
        if schemes is not None:
            schemes_arg = [(str(item[0]), item[1]) for item in schemes]
        return run_copula_risk_analysis(
            config,
            bounds=b,
            params=p,
            schemes=schemes_arg,
            progress_callback=progress_callback,
        )

    raise ValueError(f"未知 v0.5 模块名：{module}，可选 {sorted(MODULE_LABELS)}")


def _kv_summary_df(summary: dict[str, Any]) -> pd.DataFrame:
    rows = [(str(k), v) for k, v in summary.items() if isinstance(v, (int, float, str, bool)) or v is None]
    return pd.DataFrame(rows, columns=["指标键名", "数值"])


def v050_excel_tables(module: str, result_obj: Any) -> dict[str, pd.DataFrame]:
    """返回模块对应的中文 DataFrame 字典（键名均不超过 Excel 31 字符限制，可直接写 Excel 与 HTML）。"""
    if module == "spot":
        return {
            "现货三策略对比": result_obj.strategy_compare_df,
            "现货逐时结算明细": result_obj.hourly_df,
            "现货日前中标计划": result_obj.da_schedule_df,
            "现货核心摘要": _kv_summary_df(result_obj.summary),
        }
    if module == "stacking":
        tables = {
            "多市场收益分项对账": result_obj.revenue_breakdown_df,
            "多市场逐日台账": result_obj.daily_df,
            "收益叠加核心摘要": _kv_summary_df(result_obj.summary),
        }
        if len(result_obj.subsidy_curve_df):
            tables["DR补贴扫描曲线"] = result_obj.subsidy_curve_df
        return tables
    if module == "sculpting":
        return {
            "DSCR同本金公平对比": result_obj.comparison_df,
            "最大可贷额度反推": result_obj.max_capacity_df,
            "偿债计划逐年明细": result_obj.schedule_df,
            "偿债塑形核心摘要": _kv_summary_df(result_obj.summary),
        }
    if module == "augmentation":
        return {
            "电芯增容方案对比": result_obj.candidates_df,
            "增容可用容量轨迹": result_obj.profile_df,
            "最优增容逐年现金流": result_obj.best_yearly_df,
            "增容报价盈亏曲线": result_obj.break_even_curve_df,
            "增容寻优核心摘要": _kv_summary_df(result_obj.summary),
        }
    if module == "copula":
        return {
            "Copula风险指标对比": result_obj.comparison_df,
            "Copula尾部驱动归因": result_obj.tail_drivers_df,
            "Copula相关性核验": result_obj.correlation_df,
            "Copula边际分层核验": result_obj.marginal_df,
            "Copula全量样本明细": result_obj.samples_df,
            "Copula风险核心摘要": _kv_summary_df(result_obj.summary),
        }
    raise ValueError(f"未知 v0.5 模块名：{module}")


def extract_v050_verify_metrics(module: str, result_obj: Any) -> dict[str, float | None]:
    """抽取用于人类可读 diff 表格展示的稳定核心经济标量（完整单元格防篡改另由表 SHA-256 摘要兜底）。"""
    s = result_obj.summary
    if module == "spot":
        keys = (
            "da_net_revenue_yuan",
            "mpc_net_revenue_yuan",
            "perfect_net_revenue_yuan",
            "mpc_vs_da_gain_yuan",
            "mpc_capture_ratio",
            "mpc_penalty_yuan",
        )
        return {k: s.get(k) for k in keys}
    if module == "stacking":
        keys = (
            "base_net_revenue_yuan",
            "stacked_net_revenue_yuan",
            "incremental_revenue_yuan",
            "dr_days_used",
            "dr_response_kwh",
            "break_even_subsidy_yuan_per_kwh",
        )
        return {k: s.get(k) for k in keys}
    if module == "sculpting":
        keys = (
            "common_loan_principal_yuan",
            "common_min_dscr_equal_payment",
            "common_min_dscr_sculpt",
            "max_loan_equal_payment_yuan",
            "max_loan_equal_principal_yuan",
            "max_loan_sculpt_yuan",
            "max_loan_gain_vs_best_standard_yuan",
        )
        return {k: s.get(k) for k in keys}
    if module == "augmentation":
        keys = (
            "base_npv_yuan",
            "base_irr",
            "best_npv_yuan",
            "best_delta_npv_yuan",
            "best_break_even_unit_cost_yuan_per_wh",
            "profitable_strategy_count",
        )
        return {k: s.get(k) for k in keys}
    if module == "copula":
        out: dict[str, float | None] = {}
        for skey, row in s.get("schemes", {}).items():
            out[f"{skey}.NPV均值(元)"] = row.get("NPV均值(元)")
            out[f"{skey}.P5分位NPV左尾门槛(元)"] = row.get("P5分位NPV左尾门槛(元)")
            out[f"{skey}.CVaR_95平均最差NPV(元)"] = row.get("CVaR_95平均最差NPV(元)")
            out[f"{skey}.NPV小于0概率"] = row.get("NPV小于0概率")
        if "cvar_worsening_yuan" in s:
            out["cvar_worsening_yuan"] = s["cvar_worsening_yuan"]
        return out
    raise ValueError(f"未知 v0.5 模块名：{module}")


def df_canonical_sha256(df: pd.DataFrame) -> str:
    """结果 DataFrame 规范化 SHA-256：浮点统一四舍五入到小数后 9 位再转 CSV 文本，屏蔽 -0.0 与打印格式噪音。"""
    canon = df.round(9) if len(df.columns) else df
    text = canon.to_csv(index=False, lineterminator="\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _self_contained_options(module: str, config: SimulationConfig, options: dict[str, Any], result_obj: Any) -> dict[str, Any]:
    """生成自带全部精确输入序列的快照 options（现货与叠加价格显式写入快照，杜绝外部价格文件变更导致的重放漂移）。"""
    opts = json.loads(json.dumps(json_safe(options), ensure_ascii=False))
    if module == "spot":
        h = result_obj.hourly_df
        opts["p_da"] = [float(x) for x in h["日前价P_DA(元/kWh)"].tolist()]
        opts["p_rt"] = [float(x) for x in h["实时价P_RT(元/kWh)"].tolist()]
        if opts.get("source_note") is None:
            opts["source_note"] = result_obj.price_source_note
    elif module == "stacking" and opts.get("prices") is None:
        sp_dict = opts.get("params") or {}
        dt_h = float(sp_dict.get("dt_hours", 1.0))
        days = int(opts.get("days", 30))
        opts["prices"] = [float(x) for x in default_stacking_prices(config, days, dt_h)]
    return opts


def build_v050_snapshot(
    module: str,
    config: SimulationConfig,
    options: dict[str, Any],
    result_obj: Any,
) -> dict[str, Any]:
    """构造 ``v050_snapshot.json`` 可序列化字典（包含精确价格序列、配置指纹、标量存档值与全部表摘要）。"""
    from . import __version__

    opts = _self_contained_options(module, config, options, result_obj)

    tables = v050_excel_tables(module, result_obj)
    digests = {name: df_canonical_sha256(df) for name, df in tables.items()}
    return {
        "schema_version": 1,
        "tool_name": "bess-arbitrage",
        "tool_version": __version__,
        "module": module,
        "module_label": MODULE_LABELS.get(module, module),
        "config_sha256": config.fingerprint(),
        "options": opts,
        "verify_metrics": json_safe(extract_v050_verify_metrics(module, result_obj)),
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


def replay_v050_snapshot(
    snapshot: dict[str, Any],
    config: SimulationConfig,
    *,
    rel_tol: float = 1e-9,
    abs_tol: float = 1e-6,
) -> tuple[bool, pd.DataFrame, list[str]]:
    """按存档快照重放模块并逐项核验：返回 ``(是否全部通过, 逐项对比表, 额外指纹/表摘要问题列表)``。"""
    module = str(snapshot.get("module", ""))
    if module not in MODULE_LABELS:
        return False, pd.DataFrame(), [f"快照 module 字段无效：{module}"]

    options = snapshot.get("options") or {}
    result_obj = run_v050_module(module, config, options)
    recalc_metrics = extract_v050_verify_metrics(module, result_obj)
    saved_metrics = snapshot.get("verify_metrics") or {}

    rows: list[dict[str, Any]] = []
    mismatches = 0
    all_keys = sorted(set(saved_metrics.keys()) | set(recalc_metrics.keys()))
    for k in all_keys:
        old_v = saved_metrics.get(k)
        new_v = recalc_metrics.get(k)
        ok, diff = _close_enough(old_v, new_v, rel_tol, abs_tol)
        if not ok:
            mismatches += 1
        rows.append(
            {
                "核验项": f"标量:{k}",
                "存档值": "None" if old_v is None else f"{float(old_v):.10g}",
                "重算值": "None" if new_v is None else f"{float(new_v):.10g}",
                "绝对误差": "—" if diff is None else f"{diff:.3e}",
                "结果": "PASS" if ok else "MISMATCH",
            }
        )

    issues: list[str] = []
    exp_hash = snapshot.get("config_sha256")
    actual_hash = config.fingerprint()
    cfg_ok = (exp_hash == actual_hash) if exp_hash else True
    rows.append(
        {
            "核验项": "配置SHA-256指纹",
            "存档值": str(exp_hash or "未记录")[:16] + "…",
            "重算值": actual_hash[:16] + "…",
            "绝对误差": "0" if cfg_ok else "指纹不符",
            "结果": "PASS" if cfg_ok else "MISMATCH",
        }
    )
    if not cfg_ok:
        mismatches += 1
        issues.append(f"配置指纹不一致：快照记录 {exp_hash}，当前 config.json 为 {actual_hash}")

    tables_now = v050_excel_tables(module, result_obj)
    saved_digests = snapshot.get("table_sha256") or {}
    for name, df_now in tables_now.items():
        d_now = df_canonical_sha256(df_now)
        d_old = saved_digests.get(name)
        ok = (d_old == d_now) if d_old is not None else False
        rows.append(
            {
                "核验项": f"整表摘要:{name}",
                "存档值": (str(d_old)[:12] + "…") if d_old else "缺失",
                "重算值": d_now[:12] + "…",
                "绝对误差": "0" if ok else "表内容哈希不符",
                "结果": "PASS" if ok else "MISMATCH",
            }
        )
        if not ok:
            mismatches += 1
            issues.append(f"结果表《{name}》内容 SHA-256 与存档不符（存在单元格篡改或模型口径漂移）")

    return mismatches == 0, pd.DataFrame(rows), issues


def default_v050_options(module: str, *, spread_multiplier: float = 1.0, grace_period_years: int = 0) -> dict[str, Any]:
    """返回与各 CLI 子命令默认参数完全一致的 options 字典（单一事实源）。

    README 自动表、示例脚本、测试可直接复用本函数，保证 ``python -m bess_arbitrage <子命令>``（不带额外参数）
    与 README 自动表逐位同源；CLI parser 默认值与本函数的一致性由集成测试逐字段断言。
    """
    if module == "spot":
        return {
            "params": asdict(SpotSettlementParams()),
            "days": 3,
            "seed": 42,
            "volatility": 0.35,
            "dt_hours": 1.0,
        }
    if module == "stacking":
        return {"params": asdict(StackingParams()), "days": 30}
    if module == "sculpting":
        sp = asdict(SculptingParams())
        sp["grace_period_years"] = int(grace_period_years)
        return {
            "financing": asdict(FinancingParams()),
            "sculpt": sp,
            "comparison_loan_ratio": None,
            "spread_multiplier": float(spread_multiplier),
        }
    if module == "augmentation":
        return {"params": asdict(AugmentationParams())}
    if module == "copula":
        rb = RiskBounds()
        return {"params": asdict(CopulaRiskParams()), "bounds": asdict(rb)}
    raise ValueError(f"未知的 v0.5 模块：{module!r}")
