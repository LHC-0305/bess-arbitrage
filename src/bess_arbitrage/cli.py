"""命令行入口。

支持子命令（前 6 个保持与 v0.1/v0.2 公开契约完全兼容）：
- ``presets``：列出内置电价预设（全部为演示数据）。
- ``init``：按预设生成 JSON 配置模板（默认不覆盖已有文件，``--force`` 强制覆盖）。
- ``run``：单次测算并导出 Excel / Markdown / 离线交互 HTML / JSON / CSV / manifest.json 全套结果，
  默认附带投融资税后/资本金分析、负荷场景月度账单对账（启用负荷时）与首年 ASTM 雨流寿命明细；
- ``sensitivity``：单因素（或双因素）敏感性分析，导出整洁 CSV。
- ``sizing``：容量 × 放电时长配比寻优扫描，导出 ``sizing_scan.csv``。
- ``verify``：读取已有输出目录中的 ``config.json`` 与 ``metrics.json`` 重新计算并逐项核验一致（30 项指标契约不变）。
- ``policies``：查询或导出官方分时电价政策比例模板（支持 ``--run`` 测算，以及月度浮动基数 ``--monthly-base-csv``、
  官方节假日深谷 ``--holiday-csv``/``--holiday-text`` 与计划停产日历 ``--shutdown-dates`` 扩展测算）；
- ``risk``：拉丁超立方（LHS）参数不确定性传播与复合极端压力测试，导出分位数/样本/因子 SRC 与交互 HTML 风险图；
- ``spot`` / ``stacking`` / ``sculpting`` / ``augmentation`` / ``copula``（v0.5.0 新增五个进阶子命令）：
  分别对应独立储能现货双结算+MPC、多市场收益叠加 MILP、DSCR 偿债塑形、电芯增容寻优、高斯 Copula 尾部风险；
  五个子命令均额外落盘 ``v050_snapshot.json``，支持 ``bess-arbitrage verify --input-dir <目录>`` 按模块原始入参重放，
  逐项核对经济标量、全部结果表 SHA-256 摘要与主配置 SHA-256 指纹（PASS 退出码 0、篡改/不一致退出码 3、缺文件退出码 1）。

直接 ``python -m bess_arbitrage`` 需要安装包（``pip install -e .``）或设置 ``PYTHONPATH=src``。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from . import __version__
from .advanced_sizing import anchor_power_capex_to_config, scan_capacity_power_grid
from .analytics_summary import (
    build_default_extended_pack,
    build_extended_tables,
    build_v040_extended_tables,
    build_v050_extended_tables,
    financing_summary_df,
    policy_overview_comparison_df,
    write_extended_outputs,
)
from .charts import (
    augmentation_figure,
    copula_tail_risk_figure,
    debt_sculpting_figure,
    revenue_stacking_figure,
    spot_mpc_strategy_figure,
    uncertainty_risk_dashboard_figure,
)
from .exceptions import ConfigValidationError, DispatchError
from .export import (
    build_markdown_report,
    config_to_json_bytes,
    export_excel_bytes,
    export_hourly_csv,
    export_monthly_demand_csv,
    export_yearly_csv,
)
from .financing import REPAYMENT_METHODS, FinancingParams
from .labels import METRIC_META, format_metric, metrics_dataframe
from .load_profile import LOAD_PRESETS, get_load_preset
from .market_calendar import (
    parse_holiday_groups_text,
    parse_monthly_base_price_table,
    replay_market_calendar_simulation,
    run_monthly_policy_calendar_simulation,
)
from .models import SimulationConfig
from .policy_tariffs import ALL_POLICIES, OFFICIAL_POLICIES, get_official_policy, policy_to_config
from .sensitivity import (
    FACTOR_META,
    SUPPORTED_FACTORS,
    default_factor_values,
    one_way_sensitivity,
    two_way_sensitivity,
)
from .simulation import simulate_project
from .sizing import best_sizing_rows, sizing_scan
from .tariff import PRESET_TARIFFS, get_preset
from .uncertainty import RiskBounds, run_uncertainty_analysis
from .v050_service import (
    MODULE_LABELS,
    V050_SNAPSHOT_FILENAME,
    build_v050_snapshot,
    replay_v050_snapshot,
    run_v050_module,
    v050_excel_tables,
)
from .v050_service import json_safe as _v050_json_safe
from .v060_service import (
    V060_CSV_FILENAMES,
    V060_MODULE_LABELS,
    V060_SNAPSHOT_FILENAME,
    build_v060_snapshot,
    replay_v060_snapshot,
    run_v060_module,
    v060_excel_tables,
)
from .v060_service import json_safe as _v060_json_safe

_RUN_SENSITIVITY_FACTORS = ("spread", "unit_cost", "degradation")


def _parse_float_list(text: str, arg_name: str) -> list[float]:
    """解析命令行逗号分隔的浮点列表，报错时给出可读中文提示。"""
    try:
        vals = [float(x.strip()) for x in str(text).replace("，", ",").split(",") if x.strip()]
    except ValueError as exc:
        raise ValueError(f"参数 --{arg_name} 格式错误，应为逗号分隔数字，收到：{text!r}") from exc
    if not vals:
        raise ValueError(f"参数 --{arg_name} 不能为空")
    return vals


def _resolve_config(args: argparse.Namespace) -> SimulationConfig:
    """根据 --config 或 --preset 加载基础配置，并应用可选命令行覆盖。"""
    if getattr(args, "config", None):
        p = Path(args.config)
        cfg = SimulationConfig.from_json(p.read_text(encoding="utf-8"))
    else:
        preset_key = getattr(args, "preset", None) or "two_charge_two_discharge"
        cfg = get_preset(preset_key).to_config()
    overrides: dict = {}
    if getattr(args, "capacity", None) is not None:
        overrides.setdefault("battery", {})["nominal_capacity_kwh"] = float(args.capacity)
    if getattr(args, "power", None) is not None:
        overrides.setdefault("battery", {})["power_kw"] = float(args.power)
    if getattr(args, "strategy", None) is not None:
        overrides.setdefault("dispatch", {})["strategy"] = args.strategy
    if getattr(args, "interval", None) is not None:
        overrides.setdefault("dispatch", {})["interval_minutes"] = int(args.interval)
    if overrides:
        cfg = cfg.clone_with(**overrides)
    return cfg


def _fmt_years(v) -> str:
    return f"{float(v):.2f} 年" if v is not None else "—（测算期内未回收）"


def _fmt_pct(v) -> str:
    return f"{float(v):.2%}" if v is not None else "—（无解）"


def _format_summary_console(result) -> str:
    """生成控制台可读摘要（关键行与 README 展示格式完全一致）。"""
    m = result.metrics
    cfg = result.config
    lines = [
        f"项目：{cfg.project_name}",
        f"电价说明：{cfg.tariff_source_note}",
        f"初始总投资 CAPEX：{m['capex_total_yuan'] / 1e4:.2f} 万元",
        f"首年毛套利收益：{m['first_year_gross_arbitrage_yuan'] / 1e4:.2f} 万元"
        f"（首年净现金流 {m['first_year_net_cash_flow_yuan'] / 1e4:.2f} 万元）",
        f"全投资税前 IRR：{_fmt_pct(m['irr'])}",
        f"净现值 NPV：{m['npv_yuan'] / 1e4:.2f} 万元",
        f"静态回收期：{_fmt_years(m['static_payback_years'])} ｜ 动态回收期：{_fmt_years(m['discounted_payback_years'])}",
        f"首年等效循环次数：{m['first_year_equivalent_cycles']:.1f} 次（累计 {m['total_equivalent_cycles']:.0f} 次）",
    ]
    if cfg.load.enabled or m.get("first_year_demand_savings_yuan"):
        lines.extend(
            [
                f"首年需量电费节省：{m['first_year_demand_savings_yuan'] / 1e4:.2f} 万元",
                f"首年总毛收益（电能套利+需量节省）：{m['first_year_total_gross_benefit_yuan'] / 1e4:.2f} 万元",
                f"首年放电自用比例：{_fmt_pct(m['first_year_self_use_ratio'])}",
            ]
        )
    lines.append(f"配置指纹 SHA-256：{result.config_hash or cfg.fingerprint()}")
    if result.stopped_reason:
        lines.append(f"提前停止说明：{result.stopped_reason}")
    for w in result.warnings:
        lines.append(f"[风险提示] {w}")
    return "\n".join(lines)


def _cmd_presets(_args: argparse.Namespace) -> int:
    print("内置电价预设（全部为教学演示电价 / 演示数据，非官方现行电价）：")
    for p in PRESET_TARIFFS.values():
        print(f"- {p.key}：{p.label}")
        print(f"    {p.description}")
        print(f"    来源说明：{p.source_note}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    out = Path(args.output)
    if out.exists() and not args.force:
        print(f"错误：配置文件 {out} 已存在，如需覆盖请添加 --force", file=sys.stderr)
        return 2
    cfg = get_preset(args.preset).to_config()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(cfg.to_json(indent=2) + "\n", encoding="utf-8")
    print(f"已生成 {args.preset} 配置模板：{out.resolve()}")
    return 0


def _financing_from_args(args: argparse.Namespace) -> FinancingParams:
    """根据 ``run`` 子命令 CLI 参数构造 ``FinancingParams``（非法值抛出 ValueError）。"""
    return FinancingParams(
        loan_ratio=float(args.loan_ratio),
        loan_annual_rate=float(args.loan_rate),
        loan_term_years=int(args.loan_term),
        repayment_method=str(args.loan_method),
        income_tax_rate=float(args.income_tax_rate),
        tax_free_years=int(args.tax_free_years),
        tax_half_years=int(args.tax_half_years),
        depreciation_years=int(args.depreciation_years),
    )


def run_simulation_and_export(
    cfg: SimulationConfig,
    *,
    output_dir: str | Path = "outputs/run",
    spread_multiplier: float = 1.0,
    with_sensitivity: bool = False,
    financing_params: FinancingParams | None = None,
    dod_exponent: float = 1.0,
    policy_key: str | None = None,
) -> tuple[object, list[str]]:
    """运行完整仿真并导出主报告与 v0.3.0 扩展报告文件，返回 ``(result, 写入文件列表)``。

    - 主契约文件（``config.json``、``metrics.json``、``manifest.json``、``report.xlsx``、``report.md`` 等）保持原格式；
    - 新增 ``report.html``（单文件离线交互报告）与 ``financing_*.csv``、启用负荷时的 ``monthly_bill_year_1.csv``
      与 ``bill_reconciliation.csv``、``rainflow_*.csv``；
    - ``verify`` 契约完全不受影响。
    """
    from .simulation import simulate_project

    result = simulate_project(cfg, spread_multiplier=spread_multiplier)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sens_tables: dict[str, pd.DataFrame] = {}
    if with_sensitivity:
        for factor in _RUN_SENSITIVITY_FACTORS:
            label = FACTOR_META[factor][0]
            print(f"正在计算单因素敏感性：{label} ...")
            vals = default_factor_values(cfg, factor)
            df = one_way_sensitivity(cfg, factor, vals)
            df.to_csv(out_dir / f"sensitivity_{factor}.csv", index=False, encoding="utf-8-sig")
            sens_tables[factor] = df

    fin_rep, bill_res, life_res = build_default_extended_pack(
        result, financing_params=financing_params, dod_exponent=dod_exponent
    )
    extra_tables = build_extended_tables(
        result,
        financing_report=fin_rep,
        bill_result=bill_res,
        life_analysis=life_res,
        policy_key=policy_key,
    )

    (out_dir / "config.json").write_bytes(config_to_json_bytes(cfg))
    (out_dir / "metrics.json").write_text(
        json.dumps(result.metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "report.md").write_text(
        build_markdown_report(result, sensitivity_tables=sens_tables or None), encoding="utf-8"
    )
    (out_dir / "report.xlsx").write_bytes(
        export_excel_bytes(
            result,
            sensitivity_tables=sens_tables or None,
            hourly_year=1,
            extra_tables=extra_tables,
        )
    )
    metrics_dataframe(result.metrics).to_csv(out_dir / "summary_metrics.csv", index=False, encoding="utf-8-sig")
    (out_dir / "yearly_cashflow.csv").write_bytes(export_yearly_csv(result))
    result.cashflow.to_csv(out_dir / "cashflow_discounting.csv", index=False, encoding="utf-8-sig")
    if result.operations and result.operations[0].intervals is not None:
        (out_dir / "hourly_year_1.csv").write_bytes(export_hourly_csv(result, year=1))
        if cfg.load.enabled:
            (out_dir / "monthly_demand_year_1.csv").write_bytes(export_monthly_demand_csv(result, year=1))

    extra_written = write_extended_outputs(
        result,
        out_dir,
        financing_report=fin_rep,
        bill_result=bill_res,
        life_analysis=life_res,
        policy_key=policy_key,
    )

    files_list = sorted({p.name for p in out_dir.iterdir() if p.is_file()} | {"manifest.json"})
    manifest = {
        "schema_version": 1,
        "tool_name": "bess-arbitrage",
        "tool_version": __version__,
        "config_sha256": result.config_hash or cfg.fingerprint(),
        "spread_multiplier": float(spread_multiplier),
        "strategy": cfg.dispatch.strategy,
        "interval_minutes": int(cfg.dispatch.interval_minutes),
        "calendar_year": int(cfg.dispatch.calendar_year),
        "source_note": cfg.tariff_source_note,
        "files": files_list,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return result, extra_written


def _cmd_run(args: argparse.Namespace) -> int:
    cfg = _resolve_config(args)
    try:
        fp = _financing_from_args(args)
    except ValueError as exc:
        print(f"错误：投融资参数不合法：{exc}", file=sys.stderr)
        return 2

    result, extra_written = run_simulation_and_export(
        cfg,
        output_dir=args.output_dir,
        spread_multiplier=float(args.spread_multiplier),
        with_sensitivity=bool(args.with_sensitivity),
        financing_params=fp,
        dod_exponent=float(args.dod_exponent),
    )
    print(_format_summary_console(result))
    fin_path = Path(args.output_dir) / "financing_summary.csv"
    if fin_path.exists():
        print("\n扩展投融资摘要（演示贷款/所得税参数，可经 --loan-ratio 等参数调整）：")
        print(pd.read_csv(fin_path).to_string(index=False))
    print(f"\n全部结果已导出至目录：{Path(args.output_dir).resolve()}")
    print(f"离线交互报告（双击即可用浏览器打开，可用浏览器另存为 PDF）：{(Path(args.output_dir) / 'report.html').resolve()}")
    print(f"复算核验：bess-arbitrage verify --input-dir \"{args.output_dir}\"（未安装本地包时加 PYTHONPATH=src）")
    return 0


def _cmd_policies_impl(args: argparse.Namespace, *, mode: str) -> int:
    b_val = float(args.base_price)
    c_val = float(args.fixed_price)
    if not args.key:
        df = policy_overview_comparison_df(b_val, c_val)
        print("官方分时电价政策比例模板总览（比例 k 来自官方文件；年时段小时为 2025 平年静态规则统计，未展开节假日临时深谷）：")
        ov_view = pd.DataFrame(
            {
                "政策key": list(OFFICIAL_POLICIES.keys()),
                "省份": df["省份/地区"],
                "政策文号": df["政策文号"],
                "执行日期": df["执行日期"],
                "尖峰k": df["尖峰系数"].map(lambda v: "—" if pd.isna(v) or float(v) == 0 else f"{float(v):g}"),
                "峰k": df["高峰系数"].map(lambda v: f"{float(v):g}"),
                "平k": df["平段系数"].map(lambda v: f"{float(v):g}"),
                "谷k": df["低谷系数"].map(lambda v: f"{float(v):g}"),
                "深谷k": df["深谷系数"].map(lambda v: "—" if pd.isna(v) else f"{float(v):g}"),
                "尖峰h": df["尖峰年小时(h)"].map(lambda v: int(v)),
                "深谷h": df["深谷年小时(h)"].map(lambda v: int(v)),
                "步长min": df["政策时间网格(分钟)"],
            }
        )
        pd.set_option("display.width", 240)
        pd.set_option("display.unicode.east_asian_width", True)
        print(ov_view.to_string(index=False))
        if args.output:
            out_p = Path(args.output)
            if out_p.exists() and not args.force:
                print(f"错误：文件已存在 {out_p}（使用 --force 覆盖）", file=sys.stderr)
                return 2
            out_p.parent.mkdir(parents=True, exist_ok=True)
            df.to_csv(out_p, index=False, encoding="utf-8-sig")
            print(f"\n政策对比总表已写入：{out_p.resolve()}")
        for key in OFFICIAL_POLICIES:
            pol = get_official_policy(key)
            print(f"- {pol.province} [{key}] {pol.document_number}（{pol.effective_date} 起）：{pol.source_urls[0]}")
        print("提示：“—”表示该政策常规时段无尖峰或无深谷系数；加 --output overview.csv 导出完整 17 列 CSV；加 --key <政策key> --run 可直接一键测算。")
        return 0

    pol = get_official_policy(args.key)
    try:
        cfg = policy_to_config(
            args.key,
            floating_base_yuan_per_kwh=b_val,
            fixed_component_yuan_per_kwh=c_val,
        )
        if args.strategy is not None:
            cfg = cfg.clone_with(dispatch={"strategy": args.strategy})
    except (ValueError, KeyError) as exc:
        print(f"错误：政策模板参数不合法：{exc}", file=sys.stderr)
        return 2

    if mode == "run":
        try:
            fp = _financing_from_args(args)
        except ValueError as exc:
            print(f"错误：投融资参数不合法：{exc}", file=sys.stderr)
            return 2
        result, _ = run_simulation_and_export(
            cfg,
            output_dir=args.output_dir,
            spread_multiplier=float(args.spread_multiplier),
            with_sensitivity=bool(args.with_sensitivity),
            financing_params=fp,
            policy_key=args.key,
        )
        print(_format_summary_console(result))
        print(f"\n已按【{pol.province} {pol.document_number}】比例模板完成测算，结果目录：{Path(args.output_dir).resolve()}")
        print("注：绝对电价由您设定的参与浮动基数 B 与固定分量 C 计算；工程正式测算请填入当地当月官方公告电价构成。")
        return 0

    rules_df = pd.DataFrame(
        [
            {"时段类型": r.period_type, "开始": r.start, "结束": r.end, "电价(元/kWh)": r.price, "月份": r.months}
            for r in cfg.tariff_rules
        ]
    )
    print(f"政策：{pol.province} ｜ {pol.document_number} ｜ {pol.title}")
    print(f"执行日期：{pol.effective_date} ｜ 效力状态：{pol.validity_status}")
    print(f"官方来源：{pol.source_urls[0]}")
    print(f"浮动基数口径：{pol.base_float_note}")
    print(f"当前演示计算参数：参与浮动平段基数 B = {b_val:.3f} 元/kWh，不参与浮动固定分量 C = {c_val:.3f} 元/kWh（绝对电价 = B×k + C）")
    print(f"静态简化披露：{pol.simplifications_note}")
    print(rules_df.to_string(index=False))

    if args.output:
        out_p = Path(args.output)
        if out_p.exists() and not args.force:
            print(f"\n错误：文件已存在 {out_p}（使用 --force 覆盖）", file=sys.stderr)
            return 2
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_bytes(config_to_json_bytes(cfg))
        print(f"\n政策模板配置已写入：{out_p.resolve()}")
        print(f"可直接测算：bess-arbitrage run --config {out_p} -o outputs/{args.key}_run")
    else:
        print("\n提示：加 --output 导出 JSON 配置，或加 --run -o <输出目录> 直接完成仿真与报告导出。")
    return 0


def _cmd_sensitivity(args: argparse.Namespace) -> int:
    cfg = _resolve_config(args)
    if args.two_way:
        parts = [s.strip() for s in args.two_way.replace("，", ",").split(",") if s.strip()]
        if len(parts) != 2 or parts[0] == parts[1]:
            raise ValueError(f"--two-way 需要两个不同的敏感因子，如 spread,unit_cost，收到 {args.two_way!r}")
        r_fac, c_fac = parts
        r_vals = (
            _parse_float_list(args.x_values, "x-values")
            if args.x_values
            else default_factor_values(cfg, r_fac)
        )
        c_vals = (
            _parse_float_list(args.y_values, "y-values")
            if args.y_values
            else default_factor_values(cfg, c_fac)
        )
        df = two_way_sensitivity(cfg, r_fac, r_vals, c_fac, c_vals)
        out = Path(args.output)
        if out.suffix.lower() != ".csv":
            out = out / f"two_way_{r_fac}_vs_{c_fac}.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False, encoding="utf-8-sig")
        pd.set_option("display.unicode.east_asian_width", True)
        print(df.to_string(index=False))
        print(f"\n双因素敏感性 CSV 已保存：{out.resolve()}")
        return 0

    factor = args.factor
    values = _parse_float_list(args.values, "values") if args.values else None
    print(f"正在计算单因素敏感性：{FACTOR_META[factor][0]} ...")
    df = one_way_sensitivity(cfg, factor, values)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False, encoding="utf-8-sig")
    pd.set_option("display.unicode.east_asian_width", True)
    print(df.to_string(index=False))
    print(f"\n敏感性 CSV 已保存：{out.resolve()}")
    return 0


def _cmd_sizing_2d(args: argparse.Namespace, cfg: SimulationConfig) -> int:
    """当 ``sizing --powers`` 指定时，执行电池 kWh × PCS kW 二维独立计价全 LP 网格寻优。"""
    caps = _parse_float_list(args.capacities, "capacities") if args.capacities else [500.0, 1000.0, 1500.0, 2000.0]
    pws = _parse_float_list(args.powers, "powers")
    fixed_yuan = float(args.fixed_station_wan) * 1e4
    pcs_w = float(args.pcs_unit_cost)
    if args.no_anchor_power_cost:
        from .advanced_sizing import PowerCapexParams

        cp = PowerCapexParams(battery_unit_cost_yuan_per_wh=0.79, pcs_unit_cost_yuan_per_w=pcs_w, fixed_station_cost_yuan=fixed_yuan)
    else:
        cp = anchor_power_capex_to_config(cfg, pcs_unit_cost_yuan_per_w=pcs_w, fixed_station_cost_yuan=fixed_yuan)
    print(f"正在进行容量×功率二维全 LP 寻优（{len(caps)}×{len(pws)} = {len(caps) * len(pws)} 个候选，电池 {cp.battery_unit_cost_yuan_per_wh:.4f} 元/Wh + PCS {pcs_w:.2f} 元/W）...")
    sc = scan_capacity_power_grid(cfg, capacities_kwh=caps, powers_kw=pws, cost_params=cp, max_workers=2)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "sizing_2d_capacity_power.csv"
    sc.grid_df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    (out_dir / "sizing_2d_summary.json").write_text(json.dumps(_json_safe(sc.metrics), ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "sizing_config.json").write_bytes(config_to_json_bytes(cfg))
    res0 = simulate_project(cfg, keep_hourly=False)
    extra_tables = build_v040_extended_tables(res0, financing_params=_financing_from_args(args) if hasattr(args, "loan_ratio") else None, include_default_vat_emc=False)
    extra_tables["二维容量功率寻优"] = sc.grid_df
    (out_dir / "sizing_2d_report.xlsx").write_bytes(export_excel_bytes(res0, extra_tables=extra_tables))

    m = sc.metrics
    pd.set_option("display.width", 240)
    pd.set_option("display.unicode.east_asian_width", True)
    view = sc.grid_df.sort_values("PCS分离NPV(元)", ascending=False).copy()
    view["PCS分离总投资(万元)"] = view["PCS分离总投资(元)"] / 1e4
    view["纯线性总投资(万元)"] = view["纯线性总投资(元)"] / 1e4
    view["PCS分离NPV(万元)"] = view["PCS分离NPV(元)"] / 1e4
    view["纯线性NPV(万元)"] = view["纯线性NPV(元)"] / 1e4
    view["PCS分离IRR"] = view["PCS分离IRR"].map(lambda x: f"{float(x) * 100:.2f}%" if pd.notna(x) else "—")
    show_cols = ["容量(kWh)", "功率(kW)", "储能时长(h)", "PCS分离总投资(万元)", "纯线性总投资(万元)", "PCS分离NPV(万元)", "纯线性NPV(万元)", "PCS分离IRR", "CAPEX-NPV_Pareto前沿"]
    print(view[show_cols].to_string(index=False))
    print(
        f"\nPCS 分离最优：({m['best_pcs_capacity_kwh']:,.0f} kWh, {m['best_pcs_power_kw']:,.0f} kW)，NPV={m['best_pcs_npv_yuan'] / 1e4:.2f} 万元；"
        f"\n纯线性选出：({m['best_linear_criterion_capacity_kwh']:,.0f} kWh, {m['best_linear_criterion_power_kw']:,.0f} kW)，映射 PCS 成本下 NPV={m['linear_choice_pcs_cost_npv_yuan'] / 1e4:.2f} 万元；"
        f"\n最优点是否迁移：{m['optimal_point_shifted']}，错配机会成本 = {m['mismatch_npv_loss_yuan']:,.2f} 元（{m['mismatch_npv_loss_yuan'] / 1e4:.2f} 万元）。"
    )
    print(f"\n二维寻优结果已导出至：{out_dir.resolve()}")
    return 0


def _cmd_sizing(args: argparse.Namespace) -> int:
    cfg = _resolve_config(args)
    if getattr(args, "powers", None):
        return _cmd_sizing_2d(args, cfg)
    caps = _parse_float_list(args.capacities, "capacities") if args.capacities else None
    durs = _parse_float_list(args.durations, "durations") if args.durations else None
    print("正在进行容量 × 放电时长配比寻优（逐候选完整全年逐时仿真）...")
    df = sizing_scan(cfg, capacities_kwh=caps, duration_hours=durs)
    best = best_sizing_rows(df)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "sizing_scan.csv"
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")
    (out_dir / "sizing_config.json").write_bytes(config_to_json_bytes(cfg))

    view = df[
        [
            "nominal_capacity_kwh",
            "duration_hours",
            "power_kw",
            "capex_total_yuan",
            "irr",
            "npv_yuan",
            "static_payback_years",
            "first_year_equivalent_cycles",
            "is_baseline",
        ]
    ].copy()
    view["capex_total_yuan"] = view["capex_total_yuan"] / 1e4
    view["npv_yuan"] = view["npv_yuan"] / 1e4
    view = view.rename(
        columns={
            "nominal_capacity_kwh": "容量(kWh)",
            "duration_hours": "时长(h)",
            "power_kw": "功率(kW)",
            "capex_total_yuan": "总投资(万元)",
            "irr": "IRR",
            "npv_yuan": "NPV(万元)",
            "static_payback_years": "静态回收期(年)",
            "first_year_equivalent_cycles": "首年EFC",
            "is_baseline": "是否基准",
        }
    )
    pd.set_option("display.unicode.east_asian_width", True)
    view["容量(kWh)"] = view["容量(kWh)"].map(lambda x: f"{x:,.0f}")
    view["时长(h)"] = view["时长(h)"].map(lambda x: f"{x:g}")
    view["功率(kW)"] = view["功率(kW)"].map(lambda x: f"{x:,.0f}")
    view["总投资(万元)"] = view["总投资(万元)"].map(lambda x: f"{x:,.2f}")
    view["IRR"] = view["IRR"].map(lambda x: f"{x * 100:.2f}%" if pd.notna(x) else "无有效解")
    view["NPV(万元)"] = view["NPV(万元)"].map(lambda x: f"{x:,.2f}")
    view["静态回收期(年)"] = view["静态回收期(年)"].map(lambda x: f"{x:.2f}" if pd.notna(x) else "未回收")
    view["首年EFC"] = view["首年EFC"].map(lambda x: f"{x:,.1f}")
    print(view.to_string(index=False))
    for tag, label in (("best_by_npv", "NPV 最优"), ("best_by_irr", "IRR 最优")):
        row = best[tag]
        if row is not None:
            print(
                f"\n[{label}] 容量 {row['nominal_capacity_kwh']:,.0f} kWh × {row['duration_hours']:.2f} h "
                f"(功率 {row['power_kw']:,.0f} kW)：IRR={_fmt_pct(row['irr'] if pd.notna(row['irr']) else None)}，"
                f"NPV={row['npv_yuan'] / 1e4:,.2f} 万元"
            )
    print(f"\n配比寻优明细已保存：{csv_path.resolve()}")
    return 0


def _values_close(a, b, rel_tol: float = 1e-9, abs_tol: float = 1e-6) -> tuple[bool, float | None]:
    """比较两个指标值：支持 None、数值、布尔，返回 ``(是否一致, 绝对误差)``。"""
    if a is None and b is None:
        return True, 0.0
    if a is None or b is None:
        return False, None
    if isinstance(a, bool) or isinstance(b, bool):
        same = bool(a) == bool(b)
        return same, (0.0 if same else 1.0)
    try:
        fa, fb = float(a), float(b)
    except (TypeError, ValueError):
        return a == b, None
    if math.isnan(fa) and math.isnan(fb):
        return True, 0.0
    diff = abs(fa - fb)
    return (diff <= abs_tol + rel_tol * abs(fb)), diff


def _fmt_num_or_none(val) -> str:
    if val is None:
        return "None"
    if isinstance(val, bool):
        return str(val)
    if isinstance(val, (int, float)):
        return f"{float(val):.12g}"
    return str(val)


def verify_reproducibility(
    config: SimulationConfig,
    saved_metrics: dict,
    *,
    spread_multiplier: float = 1.0,
    expected_config_hash: str | None = None,
    rel_tol: float = 1e-9,
    abs_tol: float = 1e-6,
) -> tuple[bool, pd.DataFrame, list[str]]:
    """读取配置与存档指标重算，返回 ``(是否全部通过, 逐项对比表, 额外问题列表)``。

    纯函数接口，方便 Web 界面、单元测试与 CLI 共用同一核验逻辑。反篡改覆盖：
    1. 指标值变化或 ``None`` 状态变化；2. 存档缺少模型已输出的指标键；3. 配置 SHA-256 指纹不匹配。
    """
    result = simulate_project(config, spread_multiplier=spread_multiplier, keep_hourly=False)
    recalc = result.metrics
    rows = []
    mismatches = 0
    for key, old_val in saved_metrics.items():
        new_val = recalc.get(key, None)
        ok, diff = _values_close(old_val, new_val, rel_tol=rel_tol, abs_tol=abs_tol)
        if not ok:
            mismatches += 1
        name, unit, fmt, _ = METRIC_META.get(key, (key, "", "num", ""))
        if fmt == "pct":
            scale, unit_label = 100.0, ("百分点" if unit == "%" else unit)
        elif fmt in ("wan", "kwh_wan"):
            scale, unit_label = 1e-4, unit
        else:
            scale, unit_label = 1.0, unit
        if old_val is not None and isinstance(old_val, (int, float)) and not isinstance(old_val, bool) and key in METRIC_META:
            old_disp = format_metric(key, float(old_val))
            new_disp = format_metric(key, float(new_val)) if new_val is not None else "None"
        else:
            old_disp = _fmt_num_or_none(old_val)
            new_disp = _fmt_num_or_none(new_val)
        diff_disp = "—" if diff is None else f"{diff * scale:.3e}"
        rows.append(
            {
                "指标键": key,
                "指标名称": name,
                "误差单位": unit_label,
                "存档值": old_disp,
                "重算值": new_disp,
                "绝对误差": diff_disp,
                "结果": "PASS" if ok else "MISMATCH",
            }
        )
    extra_issues: list[str] = []
    missing_keys = sorted(set(recalc.keys()) - set(saved_metrics.keys()))
    if missing_keys:
        extra_issues.append(f"存档 metrics.json 缺少 {len(missing_keys)} 个模型指标键：{missing_keys}")
        mismatches += len(missing_keys)
    if expected_config_hash:
        actual_hash = config.fingerprint()
        if actual_hash != expected_config_hash:
            extra_issues.append(
                f"配置指纹不一致：manifest 记录 {expected_config_hash}，当前 config.json 计算为 {actual_hash}"
            )
            mismatches += 1
    df = pd.DataFrame(rows)
    return mismatches == 0, df, extra_issues



def _verify_calendar_bundle(args: argparse.Namespace, saved: dict) -> int:
    """对 ``policies`` 月度基数/节假日日历导出目录做快照重放复算（而非静态电价仿真）。"""
    in_dir = Path(args.input_dir)
    snap = json.loads((in_dir / "calendar_snapshot.json").read_text(encoding="utf-8"))
    base_p = Path(args.config) if args.config else (in_dir / "calendar_base_config.json")
    base_cfg = SimulationConfig.from_json(base_p.read_text(encoding="utf-8"))
    replayed = replay_market_calendar_simulation(snap, base_cfg, keep_hourly=False)
    recalc = replayed.result.metrics
    rel_tol, abs_tol = float(args.rel_tol), float(args.abs_tol)
    rows = []
    mismatches = 0
    for key, old_val in saved.items():
        new_val = recalc.get(key)
        ok, diff = _values_close(old_val, new_val, rel_tol=rel_tol, abs_tol=abs_tol)
        if not ok:
            mismatches += 1
        name, unit, fmt, _ = METRIC_META.get(key, (key, "", "num", ""))
        scale = 100.0 if fmt == "pct" else (1e-4 if fmt in ("wan", "kwh_wan") else 1.0)
        unit_label = ("百分点" if unit == "%" else unit) if fmt == "pct" else unit
        if old_val is not None and isinstance(old_val, (int, float)) and not isinstance(old_val, bool) and key in METRIC_META:
            old_disp = format_metric(key, float(old_val))
            new_disp = format_metric(key, float(new_val)) if new_val is not None else "None"
        else:
            old_disp = _fmt_num_or_none(old_val)
            new_disp = _fmt_num_or_none(new_val)
        diff_disp = "—" if diff is None else f"{diff * scale:.3e}"
        rows.append({"指标名称": name, "误差单位": unit_label, "存档值": old_disp, "重算值": new_disp, "绝对误差": diff_disp, "结果": "PASS" if ok else "MISMATCH"})
    missing = sorted(set(recalc.keys()) - set(saved.keys()))
    extra_issues: list[str] = []
    if missing:
        extra_issues.append(f"存档 metrics.json 缺少 {len(missing)} 个模型指标键：{missing}")
        mismatches += len(missing)
    # 输入指纹核对：重放输入指纹必须与导出目录 manifest 记录一致
    manifest_p = in_dir / "manifest.json"
    if manifest_p.exists() and not args.ignore_manifest:
        man = json.loads(manifest_p.read_text(encoding="utf-8"))
        expected_fp = man.get("calendar_input_fingerprint")
        if expected_fp and expected_fp != replayed.input_fingerprint:
            mismatches += 1
            extra_issues.append(f"日历输入指纹不一致：manifest={expected_fp}，重放计算={replayed.input_fingerprint}")

    df = pd.DataFrame(rows)
    pd.set_option("display.width", 200)
    pd.set_option("display.unicode.east_asian_width", True)
    print("=" * 96)
    print("月度浮动基数 + 节假日覆盖日历结果快照重放核验（bess-arbitrage verify）")
    print(f"快照文件：{(in_dir / 'calendar_snapshot.json').resolve()}")
    print(f"日历输入指纹：{replayed.input_fingerprint}")
    print(f"相对容差：{rel_tol} ｜ 绝对容差：{abs_tol}")
    print("=" * 96)
    print(df.to_string(index=False))
    for iss in extra_issues:
        print(f"\n[FAIL] {iss}")
    print("\n" + "=" * 96)
    if mismatches == 0:
        print(f"核验结论：PASS —— 快照重放共 {len(df)} 项指标全部在容差内精确复现，日历输入指纹一致。")
        return 0
    print(f"核验结论：FAIL —— {int((df['结果'] != 'PASS').sum())} 项指标不一致、{len(extra_issues)} 项指纹/清单异常。")
    return 3


def _cmd_verify(args: argparse.Namespace) -> int:
    config_path = Path(args.config) if args.config else None
    metrics_path = Path(args.metrics) if args.metrics else None
    manifest_path = Path(args.manifest) if args.manifest else None
    if args.input_dir:
        in_dir = Path(args.input_dir)
        config_path = config_path or (in_dir / "config.json")
        metrics_path = metrics_path or (in_dir / "metrics.json")
        manifest_path = manifest_path or (in_dir / "manifest.json")

    v06_mode = bool(args.input_dir and (Path(args.input_dir) / V060_SNAPSHOT_FILENAME).is_file() and not args.config)
    if v06_mode:
        in_dir = Path(args.input_dir)
        if not (in_dir / "config.json").is_file():
            print(f"错误：{in_dir} 缺少 config.json，无法执行 v0.6 快照重放核验", file=sys.stderr)
            return 1
        try:
            snap6 = json.loads((in_dir / V060_SNAPSHOT_FILENAME).read_text(encoding="utf-8"))
            cfg6 = SimulationConfig.from_json((in_dir / "config.json").read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError, KeyError, OSError) as exc:
            print(f"错误：解析 v0.6 快照或配置失败：{exc}", file=sys.stderr)
            return 1
        ok6, df6, issues6 = replay_v060_snapshot(
            snap6, cfg6, rel_tol=float(args.rel_tol), abs_tol=float(args.abs_tol)
        )
        pd.set_option("display.max_rows", 300)
        pd.set_option("display.width", 240)
        pd.set_option("display.unicode.east_asian_width", True)
        print("=" * 96)
        print(f"v0.6 进阶模块快照重放核验（bess-arbitrage verify）—— 模块：{snap6.get('module_label', snap6.get('module'))}")
        print(f"快照文件：{(in_dir / V060_SNAPSHOT_FILENAME).resolve()}")
        print(f"核验策略：{snap6.get('verification_policy', 'strict_hash')}")
        print("=" * 96)
        print(df6.to_string(index=False))
        for iss in issues6:
            print(f"\n[FAIL] {iss}")
        print("\n" + "=" * 96)
        if ok6:
            policy_desc = (
                "标量指标、全部结果表 SHA-256 摘要与配置指纹全部一致"
                if snap6.get("verification_policy", "strict_hash") == "strict_hash"
                else "标量指标（MILP 合理容差）、MILP 物理与结算硬不变量与配置指纹全部一致"
            )
            print(f"核验结论：PASS —— {policy_desc}（共 {len(df6)} 项核验）。")
            return 0
        print(f"核验结论：FAIL —— 共 {int((df6['结果'] != 'PASS').sum())} 项不一致，请检查是否篡改或模型参数变动。")
        return 3

    v05_mode = bool(args.input_dir and (Path(args.input_dir) / V050_SNAPSHOT_FILENAME).is_file() and not args.config)
    if v05_mode:
        in_dir = Path(args.input_dir)
        if not (in_dir / "config.json").is_file():
            print(f"错误：{in_dir} 缺少 config.json，无法执行 v0.5 快照重放核验", file=sys.stderr)
            return 1
        try:
            snap = json.loads((in_dir / V050_SNAPSHOT_FILENAME).read_text(encoding="utf-8"))
            v05_cfg = SimulationConfig.from_json((in_dir / "config.json").read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError, KeyError) as exc:
            print(f"错误：解析 v0.5 快照或配置失败：{exc}", file=sys.stderr)
            return 1
        ok5, df5, issues5 = replay_v050_snapshot(
            snap, v05_cfg, rel_tol=float(args.rel_tol), abs_tol=float(args.abs_tol)
        )
        pd.set_option("display.max_rows", 300)
        pd.set_option("display.width", 240)
        pd.set_option("display.unicode.east_asian_width", True)
        print("=" * 96)
        print(f"v0.5 进阶模块确定性快照重放核验（bess-arbitrage verify）—— 模块：{snap.get('module_label', snap.get('module'))}")
        print(f"快照文件：{(in_dir / V050_SNAPSHOT_FILENAME).resolve()}")
        print("=" * 96)
        print(df5.to_string(index=False))
        for iss in issues5:
            print(f"\n[FAIL] {iss}")
        print("\n" + "=" * 96)
        if ok5:
            print(f"核验结论：PASS —— 标量指标、全部结果表 SHA-256 摘要与配置指纹（共 {len(df5)} 项）全部一致。")
            return 0
        print(f"核验结论：FAIL —— 共 {int((df5['结果'] != 'PASS').sum())} 项不一致，请检查是否篡改或模型参数变动。")
        return 3

    cal_mode = bool(args.input_dir and (Path(args.input_dir) / "calendar_snapshot.json").exists() and not args.config)
    if cal_mode:
        if metrics_path is None or not metrics_path.exists():
            print("错误：找不到 metrics.json，请检查 --input-dir", file=sys.stderr)
            return 1
        saved = json.loads(metrics_path.read_text(encoding="utf-8"))
        return _verify_calendar_bundle(args, saved)

    if config_path is None or metrics_path is None or not config_path.exists() or not metrics_path.exists():
        print("错误：找不到 config.json 或 metrics.json，请检查 --input-dir 或显式指定 --config / --metrics", file=sys.stderr)
        return 1

    try:
        cfg = SimulationConfig.from_json(config_path.read_text(encoding="utf-8"))
        saved = json.loads(metrics_path.read_text(encoding="utf-8"))
    except (ValueError, KeyError) as exc:
        print(f"错误：读取配置或指标文件失败：{exc}", file=sys.stderr)
        return 1

    spread = float(args.spread_multiplier)
    expected_hash = None
    if args.input_dir and manifest_path and manifest_path.exists() and not args.ignore_manifest:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            spread = float(manifest.get("spread_multiplier", spread))
            expected_hash = manifest.get("config_sha256")
        except (json.JSONDecodeError, ValueError) as exc:
            print(f"错误：manifest.json 解析失败：{exc}", file=sys.stderr)
            return 1

    ok, df, issues = verify_reproducibility(
        cfg,
        saved,
        spread_multiplier=spread,
        expected_config_hash=expected_hash,
        rel_tol=float(args.rel_tol),
        abs_tol=float(args.abs_tol),
    )
    pd.set_option("display.max_rows", 200)
    pd.set_option("display.max_columns", 10)
    pd.set_option("display.width", 200)
    pd.set_option("display.unicode.east_asian_width", True)
    print("=" * 96)
    print("配置指纹与结果复算核验（bess-arbitrage verify）")
    print(f"配置文件：{config_path.resolve()}")
    print(f"配置指纹：{cfg.fingerprint()}")
    print(f"价差倍数：{spread} ｜ 相对容差：{args.rel_tol} ｜ 绝对容差：{args.abs_tol}")
    print("=" * 96)
    print(df[["指标名称", "误差单位", "存档值", "重算值", "绝对误差", "结果"]].to_string(index=False))
    for issue in issues:
        print(f"\n[FAIL] {issue}")
    print("\n" + "=" * 96)
    if ok:
        print(f"核验结论：PASS —— 共 {len(df)} 项指标全部在容差内复现，配置指纹一致。")
        return 0
    n_bad = int((df["结果"] != "PASS").sum())
    print(f"核验结论：FAIL —— {n_bad} 项指标不一致、{len(issues)} 项指纹/清单异常。详见上方 MISMATCH 行。")
    return 3




def _df_pipe_md(df: pd.DataFrame) -> str:
    """纯 Python 生成 Markdown 表格（不依赖可选包 tabulate，保证干净 requirements 环境可用）。"""
    headers = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for _, row in df.iterrows():
        cells = []
        for v in row.tolist():
            if v is None or (isinstance(v, float) and math.isnan(v)):
                cells.append("—")
            elif isinstance(v, float):
                cells.append(f"{v:.6g}")
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _json_safe(obj):
    """将 numpy 标量/布尔递归转换为原生 JSON 可序列化类型。"""
    import numpy as np

    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.bool_, bool)):
        return bool(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating, float)):
        v = float(obj)
        return None if (math.isnan(v) or math.isinf(v)) else v
    return obj


def _cmd_risk(args: argparse.Namespace) -> int:
    """拉丁超立方风险量化与复合压力测试子命令：真实重跑全部物理 LP 并导出可复算结果。"""
    cfg = _resolve_config(args)
    fp = _financing_from_args(args)
    bounds = RiskBounds(
        spread_mult_low=float(args.spread_low),
        spread_mult_high=float(args.spread_high),
        cycle_budget_mult_low=float(args.cycle_low),
        cycle_budget_mult_high=float(args.cycle_high),
        unit_cost_mult_low=float(args.capex_low),
        unit_cost_mult_high=float(args.capex_high),
        discount_rate_shift_low=float(args.disc_shift_low) / 100.0,
        discount_rate_shift_high=float(args.disc_shift_high) / 100.0,
    )
    n_samples = int(args.samples)
    if n_samples < 4:
        raise ValueError("--samples 至少为 4（样本过少时无法稳定计算相关系数与 SRC）")
    print(f"正在执行 LHS 拉丁超立方风险量化（N={n_samples}，seed={args.seed}），每个样本真实重跑全生命周期 LP 调度与 SOH 衰减...")
    unc = run_uncertainty_analysis(
        cfg,
        n_samples=n_samples,
        seed=int(args.seed),
        bounds=bounds,
        financing_params=fp,
        include_stress=not args.no_stress,
        max_workers=2,
    )
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    unc.samples_df.to_csv(out_dir / "risk_samples.csv", index=False, encoding="utf-8-sig")
    unc.quantiles_df.to_csv(out_dir / "risk_quantiles.csv", index=False, encoding="utf-8-sig")
    unc.factor_contribution_df.to_csv(out_dir / "risk_factors.csv", index=False, encoding="utf-8-sig")
    if len(unc.stress_df):
        unc.stress_df.to_csv(out_dir / "risk_stress.csv", index=False, encoding="utf-8-sig")
    (out_dir / "risk_summary.json").write_text(json.dumps(_json_safe(unc.summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 同步写入基准 config.json / metrics.json / manifest.json，使输出目录可直接用 verify --input-dir 复算基准
    res0 = simulate_project(cfg, keep_hourly=False)
    (out_dir / "config.json").write_bytes(config_to_json_bytes(cfg))
    (out_dir / "metrics.json").write_text(json.dumps(_json_safe(res0.metrics), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tool_name": "bess-arbitrage",
                "tool_version": __version__,
                "config_sha256": cfg.fingerprint(),
                "spread_multiplier": 1.0,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    extra = build_v040_extended_tables(res0, financing_params=fp, uncertainty_result=unc, include_default_vat_emc=False)
    (out_dir / "report.xlsx").write_bytes(export_excel_bytes(res0, extra_tables=extra))
    md_base = build_markdown_report(res0)
    md_risk = (
        md_base
        + "\n\n## 附：拉丁超立方风险量化与压力测试（演示抽样区间，真实重跑 LP）\n\n"
        + _df_pipe_md(unc.quantiles_df)
        + "\n"
        + (_df_pipe_md(unc.stress_df) + "\n" if len(unc.stress_df) else "")
    )
    (out_dir / "report.md").write_text(md_risk, encoding="utf-8")
    fig = uncertainty_risk_dashboard_figure(unc)
    fig.write_html(str(out_dir / "risk_dashboard.html"), include_plotlyjs="inline", full_html=True)

    pd.set_option("display.width", 240)
    pd.set_option("display.unicode.east_asian_width", True)
    print("\n=== 分位数统计 ===")
    print(unc.quantiles_df.to_string(index=False))
    if len(unc.stress_df):
        print("\n=== 复合压力测试 ===")
        print(unc.stress_df.to_string(index=False))
    print("\n=== 因子敏感性贡献 ===")
    print(unc.factor_contribution_df.to_string(index=False))
    s = unc.summary
    print(
        f"\n样本 NPV<0 概率 = {float(s['prob_npv_negative']) * 100:.2f}%，IRR 低于折现率概率 = {float(s['prob_irr_below_hurdle']) * 100:.2f}%"
        + (f"，最小 DSCR<1.2 概率 = {float(s['prob_dscr_below_1_2']) * 100:.2f}%" if s.get("prob_dscr_below_1_2") is not None else "")
        + f"。共重跑 {s['n_unique_physical_lp_runs']} 个去重物理情景。"
    )
    print(f"\n风险分析结果已导出至：{out_dir.resolve()}（含 risk_dashboard.html 交互图，可用 verify --input-dir 复算基准）")
    return 0


def _read_holiday_csv_groups(csv_path: str) -> dict[str, list[str]]:
    p = Path(csv_path)
    if not p.exists():
        raise ValueError(f"--holiday-csv 文件不存在：{p}")
    df = pd.read_csv(p, dtype=str)
    if "假期组" not in df.columns or "日期" not in df.columns:
        raise ValueError(f"--holiday-csv 必须包含『假期组』与『日期』两列，当前列名：{list(df.columns)}")
    out: dict[str, list[str]] = {}
    for _, row in df.iterrows():
        g = str(row["假期组"]).strip()
        d = str(row["日期"]).strip()
        if not g or g.lower() == "nan" or not d or d.lower() == "nan":
            continue
        out.setdefault(g, []).append(d)
    return out


def _cmd_policies_calendar(args: argparse.Namespace) -> int:
    """policies 的月度浮动基数 + 官方节假日深谷 + 计划停产负荷日历扩展模式。"""
    if not args.key:
        raise ValueError("使用月度基数/节假日/停产日历参数时必须指定 --key <政策key>")
    pol = get_official_policy(args.key)
    b_val, c_val = float(args.base_price), float(args.fixed_price)
    b_list, c_list = [b_val] * 12, [c_val] * 12
    if args.monthly_base_csv:
        p_csv = Path(args.monthly_base_csv)
        if not p_csv.exists():
            raise ValueError(f"--monthly-base-csv 文件不存在：{p_csv}")
        df_b = parse_monthly_base_price_table(p_csv.read_bytes())
        b_list = [float(v) for v in df_b["参与浮动基数B(元/kWh)"].tolist()]
        c_list = [float(v) for v in df_b["不参与浮动固定分量C(元/kWh)"].tolist()]

    base_cfg = policy_to_config(
        args.key,
        floating_base_yuan_per_kwh=b_val,
        fixed_component_yuan_per_kwh=c_val,
    )
    if args.strategy is not None:
        base_cfg = base_cfg.clone_with(dispatch={"strategy": args.strategy})
    fp = _financing_from_args(args)

    groups: dict[str, list[str]] = {}
    if args.holiday_csv:
        groups.update(_read_holiday_csv_groups(args.holiday_csv))
    if args.holiday_text:
        for g, ds in parse_holiday_groups_text(args.holiday_text).items():
            groups.setdefault(g, []).extend(ds)
    non_empty_groups = {k: v for k, v in groups.items() if v}

    shutdown_dates: tuple[str, ...] = ()
    if args.shutdown_dates:
        shutdown_dates = tuple(sorted({x.strip() for x in args.shutdown_dates.replace("，", ",").split(",") if x.strip()}))

    eff_base = base_cfg
    if shutdown_dates and not base_cfg.load.enabled:
        lp = get_load_preset(args.shutdown_load_preset)
        base_ld = asdict(base_cfg.load)
        base_ld.update(
            {
                "enabled": True,
                "source_type": "preset",
                "preset_key": lp.key,
                "workday_24h_kw": tuple(float(x) for x in lp.workday_24h_kw),
                "weekend_24h_kw": tuple(float(x) for x in lp.weekend_24h_kw),
                "annual_hourly_kw": (),
                "source_note": str(lp.source_note),
            }
        )
        eff_base = base_cfg.clone_with(load=base_ld)

    mc = run_monthly_policy_calendar_simulation(
        eff_base,
        args.key,
        b_list,
        c_list,
        holiday_groups=non_empty_groups if non_empty_groups else None,
        shutdown_dates=shutdown_dates,
        shutdown_load_factor=float(args.shutdown_factor),
        keep_hourly=False,
        max_workers=2,
    )
    replayed = replay_market_calendar_simulation(mc.snapshot, mc.result.config, keep_hourly=False)
    fp_ok = replayed.input_fingerprint == mc.input_fingerprint
    npv_diff = abs(float(replayed.result.metrics["npv_yuan"]) - float(mc.result.metrics["npv_yuan"]))

    out_dir = Path(args.policy_output) if args.policy_output else Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "calendar_base_config.json").write_bytes(config_to_json_bytes(eff_base))
    (out_dir / "metrics.json").write_text(json.dumps(_json_safe(mc.result.metrics), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tool_name": "bess-arbitrage",
                "tool_version": __version__,
                "mode": "monthly_holiday_calendar",
                "calendar_input_fingerprint": mc.input_fingerprint,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    mc.final_price_series.to_csv(out_dir / "calendar_price_series.csv", encoding="utf-8-sig")
    mc.override_audit_df.to_csv(out_dir / "calendar_override_audit.csv", index=False, encoding="utf-8-sig")
    mc.skipped_holiday_dates_df.to_csv(out_dir / "calendar_skipped_dates.csv", index=False, encoding="utf-8-sig")
    (out_dir / "calendar_snapshot.json").write_text(json.dumps(mc.snapshot, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    (out_dir / "replay_check.json").write_text(
        json.dumps({"fingerprint_match": fp_ok, "npv_diff_yuan": npv_diff, "input_fingerprint": mc.input_fingerprint}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    export_yearly_csv_bytes = export_yearly_csv(mc.result)
    (out_dir / "yearly_cashflow.csv").write_bytes(export_yearly_csv_bytes)
    extra_t = build_v040_extended_tables(mc.result, financing_params=fp, calendar_result=mc, include_default_vat_emc=False)
    (out_dir / "report.xlsx").write_bytes(export_excel_bytes(mc.result, extra_tables=extra_t))
    (out_dir / "report.md").write_text(build_markdown_report(mc.result), encoding="utf-8")
    from .financing import compute_financing_report

    fin_rep = compute_financing_report(mc.result, fp)
    fin_summary = financing_summary_df(fin_rep)
    fin_summary.to_csv(out_dir / "financing_summary.csv", index=False, encoding="utf-8-sig")

    print(_format_summary_console(mc.result))
    s = mc.summary
    print(
        f"\n月度基数+日历扩展摘要：政策 {pol.province} {pol.document_number}（原生步长 {s['interval_minutes']} 分钟）\n"
        f"  深谷小时：静态 {s['static_deep_valley_hours']:.0f} h → 覆盖后 {s['final_deep_valley_hours']:.0f} h（新增 {s['added_deep_valley_hours']:.0f} h）\n"
        f"  节假日覆盖 {s['override_covered_date_count']} 天，按规则跳过 {s['skipped_holiday_date_count']} 天\n"
        f"  快照重放核验：输入指纹一致 = {fp_ok}，NPV 重放差 = {npv_diff:.4f} 元\n"
        f"  月度基数性质：{'导入 CSV（请确认来源）' if args.monthly_base_csv else '命令行给定常数基数（演示数据）'}；节假日日期为显式输入\n"
        f"  结果目录：{out_dir.resolve()}（可直接运行 verify --input-dir 复算）"
    )
    if not fp_ok or npv_diff > 1e-6:
        print("错误：快照重放未能精确复现，请检查环境一致性。", file=sys.stderr)
        return 3
    return 0

def _add_financing_args(sp: argparse.ArgumentParser) -> None:
    """为需要投融资扩展测算的子命令挂载统一的融资/税务参数选项。"""
    sp.add_argument("--loan-ratio", type=float, default=0.70, help="银行贷款占初始总投资比例（默认 0.70，设 0 则无杠杆）")
    sp.add_argument("--loan-rate", type=float, default=0.045, help="贷款年利率（默认 0.045 即 4.5%%）")
    sp.add_argument("--loan-term", type=int, default=8, help="贷款合同期限（年，默认 8；提前退役末年自动结清剩余本金）")
    sp.add_argument("--loan-method", choices=list(REPAYMENT_METHODS), default="equal_payment", help="还款方式：equal_payment 等额本息 / equal_principal 等额本金")
    sp.add_argument("--income-tax-rate", type=float, default=0.25, help="企业所得税基准税率（默认 0.25）")
    sp.add_argument("--tax-free-years", type=int, default=0, help="免征所得税运行年数（默认 0；三免三减半传 3）")
    sp.add_argument("--tax-half-years", type=int, default=0, help="紧随免征期后的减半征收年数（默认 0；三免三减半传 3）")
    sp.add_argument("--depreciation-years", type=int, default=10, help="直线折旧年限（默认 10 年，末年保证账面净值等于残值）")
    sp.add_argument("--dod-exponent", type=float, default=1.0, help="雨流寿命幂指数 k（默认 1.0 纯吞吐量口径；k>1 体现浅充浅放非线性延寿）")


def _dispatch_policies(args: argparse.Namespace) -> int:
    cal_requested = bool(
        getattr(args, "monthly_base_csv", None)
        or getattr(args, "holiday_csv", None)
        or getattr(args, "holiday_text", None)
        or getattr(args, "shutdown_dates", None)
    )
    if cal_requested:
        return _cmd_policies_calendar(args)
    # 统一 --output：非 --run 模式下映射为 policy_output；--run 模式下若用户显式传了非默认 output-dir 用 output_dir，否则若指定了非 csv 的 --output 可映射为 output_dir
    if args.run:
        if args.policy_output:
            args.output_dir = args.policy_output
        return _cmd_policies_run(args)
    args.output = args.policy_output
    return _cmd_policies_list_or_export(args)


def _cmd_policies_run(args: argparse.Namespace) -> int:
    return _cmd_policies_impl(args, mode="run")


def _cmd_policies_list_or_export(args: argparse.Namespace) -> int:
    return _cmd_policies_impl(args, mode="export")




_V050_CSV_FILENAMES: dict[str, dict[str, str]] = {
    "spot": {
        "现货三策略对比": "spot_strategy_compare.csv",
        "现货逐时结算明细": "spot_hourly.csv",
        "现货日前中标计划": "spot_da_schedule.csv",
    },
    "stacking": {
        "多市场收益分项对账": "stacking_revenue_breakdown.csv",
        "多市场逐日台账": "stacking_daily.csv",
        "DR补贴扫描曲线": "stacking_subsidy_curve.csv",
    },
    "sculpting": {
        "DSCR同本金公平对比": "sculpting_comparison.csv",
        "最大可贷额度反推": "sculpting_max_loan.csv",
        "偿债计划逐年明细": "sculpting_schedule.csv",
    },
    "augmentation": {
        "电芯增容方案对比": "augmentation_candidates.csv",
        "增容可用容量轨迹": "augmentation_profile.csv",
        "增容报价盈亏曲线": "augmentation_break_even_curve.csv",
    },
    "copula": {
        "Copula风险指标对比": "copula_comparison.csv",
        "Copula全量样本明细": "copula_samples.csv",
        "Copula尾部驱动归因": "copula_tail_drivers.csv",
        "Copula相关性核验": "copula_correlation.csv",
    },
}


def _v050_figure_for(module: str, result_obj, cfg: SimulationConfig, options: dict, source_label: str):
    """为 v0.5 模块构造导出用 HTML 交互图（核心结果不变，只渲染图表对象）。"""
    lbl = source_label + "｜模型估算，以实际运行为准"
    if module == "spot":
        return spot_mpc_strategy_figure(result_obj, source_label=lbl)
    if module == "stacking":
        return revenue_stacking_figure(result_obj, source_label=lbl)
    if module == "sculpting":
        return debt_sculpting_figure(result_obj, source_label=lbl)
    if module == "augmentation":
        return augmentation_figure(result_obj, source_label=lbl)
    if module == "copula":
        return copula_tail_risk_figure(result_obj, source_label=lbl)
    raise ValueError(f"未知模块：{module}")


def _run_v050_cli(module: str, args: argparse.Namespace, options: dict, *, source_label: str) -> int:
    """v0.5 五个进阶子命令的统一执行与落盘逻辑。"""
    cfg = _resolve_config(args)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    label = MODULE_LABELS[module]
    print(f"正在执行 v0.5 模块：{label} ...", flush=True)
    result_obj = run_v050_module(module, cfg, options)

    tables = v050_excel_tables(module, result_obj)
    extra_kwargs = {
        "spot_result": result_obj if module == "spot" else None,
        "stacking_result": result_obj if module == "stacking" else None,
        "sculpting_result": result_obj if module == "sculpting" else None,
        "augmentation_result": result_obj if module == "augmentation" else None,
        "copula_result": result_obj if module == "copula" else None,
    }
    export_tables = build_v050_extended_tables(**extra_kwargs)

    for sheet_name, fname in _V050_CSV_FILENAMES[module].items():
        if sheet_name in tables:
            tables[sheet_name].to_csv(out_dir / fname, index=False, encoding="utf-8-sig")
    for sheet_name, df in export_tables.items():
        if sheet_name not in tables:
            # 核心摘要键值表导出固定文件名 CSV（幂等覆盖，重复导出到同一目录不累积副本）
            df.to_csv(out_dir / f"{module}_kv_summary.csv", index=False, encoding="utf-8-sig")

    (out_dir / f"{module}_summary.json").write_text(
        json.dumps(_v050_json_safe(result_obj.summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    snapshot = build_v050_snapshot(module, cfg, options, result_obj)
    (out_dir / V050_SNAPSHOT_FILENAME).write_text(
        json.dumps(_v050_json_safe(snapshot), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    # 同步写基准 config/metrics/manifest（同时支持传统基准 verify 与模块快照 verify）
    base_spread = float(options.get("spread_multiplier", 1.0)) if module == "sculpting" else 1.0
    res0 = simulate_project(cfg, spread_multiplier=base_spread, keep_hourly=False)
    (out_dir / "config.json").write_bytes(config_to_json_bytes(cfg))
    (out_dir / "metrics.json").write_text(
        json.dumps(_json_safe(res0.metrics), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tool_name": "bess-arbitrage",
                "tool_version": __version__,
                "config_sha256": cfg.fingerprint(),
                "spread_multiplier": base_spread,
                "v050_module": module,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (out_dir / "report.xlsx").write_bytes(export_excel_bytes(res0, extra_tables=export_tables))
    md_parts = [
        build_markdown_report(res0),
        f"\n\n## 附：{label}（v0.5.0 实跑结果）\n",
        "> 来源说明：" + source_label + "（演示/合成数据均已标注，模型指标以实际运行为准）。\n",
    ]
    for k, df in tables.items():
        if k.endswith("核心摘要"):
            continue
        show_df = df.head(40)
        md_parts.append(f"\n### {k}\n\n" + _df_pipe_md(show_df) + "\n")
    md_parts.append("\n### 模型假设与边界\n")
    for a in getattr(result_obj, "assumptions", []) or []:
        md_parts.append(f"- {a}\n")
    md_parts.append(
        f"\n> 复算核验：在仓库环境执行 `bess-arbitrage verify --input-dir {out_dir}` 可按存档入参原样重放本模块并核验表级 SHA-256 与配置指纹。\n"
    )
    (out_dir / "report.md").write_text("".join(md_parts), encoding="utf-8")

    fig = _v050_figure_for(module, result_obj, cfg, options, source_label)
    fig.write_html(str(out_dir / f"{module}_dashboard.html"), include_plotlyjs="inline", full_html=True)

    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 20)
    pd.set_option("display.unicode.east_asian_width", True)
    print(f"\n=== {label} 核心结果 ===")
    first_table = next(iter(tables.values()))
    print(first_table.head(15).to_string(index=False))
    print(f"\n结果已导出至：{out_dir.resolve()}（含 Excel/Markdown/CSV/JSON/交互HTML/{V050_SNAPSHOT_FILENAME}）")
    print(f"模块级复算命令：python -m bess_arbitrage verify --input-dir {out_dir}")
    return 0


def _cmd_spot(args: argparse.Namespace) -> int:
    from .spot_mpc import SpotSettlementParams

    days = int(args.days)
    p_da = p_rt = None
    source_note = None
    sp = SpotSettlementParams(
        dt_hours=float(args.dt_hours),
        dev_band_ratio=float(args.dev_band_pct) / 100.0,
        dev_penalty_yuan_per_kwh=float(args.dev_penalty),
        horizon_hours=float(args.horizon_hours),
        reopt_hours=float(args.reopt_hours),
        lt_contract_ratio=float(args.lt_ratio),
    )
    if args.prices_csv:
        csv_p = Path(args.prices_csv)
        if not csv_p.is_file():
            raise ValueError(f"--prices-csv 文件不存在：{csv_p}")
        df_p = pd.read_csv(csv_p)
        if {"p_da", "p_rt"}.issubset(df_p.columns):
            arr_da = df_p["p_da"].to_numpy(dtype=float)
            arr_rt = df_p["p_rt"].to_numpy(dtype=float)
        elif len(df_p.columns) >= 2:
            arr_da = df_p.iloc[:, 0].to_numpy(dtype=float)
            arr_rt = df_p.iloc[:, 1].to_numpy(dtype=float)
        else:
            raise ValueError("价格 CSV 需至少包含两列（p_da 与 p_rt，或前两列数值）")
        steps_per_day = int(round(24.0 / sp.dt_hours))
        if len(arr_da) < 4 or len(arr_da) != len(arr_rt) or len(arr_da) % steps_per_day != 0:
            raise ValueError(f"自定义价格行数 {len(arr_da)} 必须为每天步数 {steps_per_day} 的整数倍且 >= 4")
        p_da = [float(x) for x in arr_da.tolist()]
        p_rt = [float(x) for x in arr_rt.tolist()]
        days = len(p_da) // steps_per_day
        source_note = f"用户自定义现货价格 CSV（{csv_p.name}，未核验官方出处，按用户提供序列计算）"
    options = {
        "params": asdict(sp),
        "days": days,
        "seed": int(args.seed),
        "volatility": float(args.volatility),
        "source_note": source_note,
    }
    if p_da is not None:
        options["p_da"] = p_da
        options["p_rt"] = p_rt
    lbl = source_note or f"合成演示现货价格（seed={args.seed}, 波动率={args.volatility}，非电力交易中心真实出清价）"
    rc = _run_v050_cli("spot", args, options, source_label=lbl)
    if not getattr(args, "causal_audit", False):
        return rc

    # 可选：严格非预见双结算与信息价值审计（独立子目录 causal_audit，原 7 文件与快照核验完全不变）
    from .causal_market import CausalMarketConfig, run_causal_market_analysis
    from .tariff import get_preset as _get_preset

    c_cfg = CausalMarketConfig(
        dt_hours=float(args.dt_hours),
        dev_band_ratio=float(args.dev_band_pct) / 100.0,
        dev_penalty_yuan_per_kwh=float(args.dev_penalty),
        horizon_hours=float(args.horizon_hours),
        reopt_hours=float(args.reopt_hours),
    )
    base_cfg = _get_preset("two_charge_two_discharge").to_config()
    print("\n=== 严格非预见双结算与信息价值审计（合成演示价格过程，非真实出清价） ===")
    print(
        f"参数：路径数={int(args.causal_paths)}，每路径天数={int(args.causal_days)}，"
        f"考核费率={c_cfg.dev_penalty_yuan_per_kwh} 元/kWh，免考带宽={args.dev_band_pct}%"
    )
    ana = run_causal_market_analysis(
        base_cfg,
        n_mc_paths=int(args.causal_paths),
        days_per_path=int(args.causal_days),
        cfg=c_cfg,
        pwl_train_days=min(12, max(6, int(args.causal_days))),
        seed=int(args.seed),
        run_spike_ladder=not bool(getattr(args, "causal_no_ladder", False)),
    )
    out_causal = Path(args.output_dir) / "causal_audit"
    out_causal.mkdir(parents=True, exist_ok=True)
    ana["strategy_df"].to_csv(out_causal / "causal_strategy_summary.csv", index=False, encoding="utf-8-sig")
    ana["bridge_df"].to_csv(out_causal / "causal_value_bridge.csv", index=False, encoding="utf-8-sig")
    ana["tier_df"].to_csv(out_causal / "causal_volatility_tiers.csv", index=False, encoding="utf-8-sig")
    if len(ana["spike_ladder_df"]) > 0:
        ana["spike_ladder_df"].to_csv(out_causal / "causal_spike_ladder.csv", index=False, encoding="utf-8-sig")
    (out_causal / "causal_benchmark.json").write_text(
        json.dumps(
            {
                "summary": ana["summary"],
                "config": ana["config_dict"],
                "assumptions": ana["assumptions"],
                "strategy_table": json.loads(ana["strategy_df"].to_json(orient="records", force_ascii=False)),
                "bridge_table": json.loads(ana["bridge_df"].to_json(orient="records", force_ascii=False)),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    sdf = ana["strategy_df"]
    print(sdf[["策略键", "日均净收益均值(元/日)", "日均考核罚款(元/日)", "日均收益CVaR95(元/日)"]].round(3).to_string(index=False))
    cs = ana["summary"]
    print(
        f"非预见自检最大动作差 = {cs['nonanticipation_max_action_diff']:.2e}，"
        f"物理最大残差 = {cs['max_physical_violation']:.2e}，"
        f"桥闭合残差 = {cs['bridge_closure_residual_yuan']:.2e} 元，"
        f"同申报上界最小裕度 = {cs['same_da_perfect_min_slack_yuan']:.3f} 元"
    )
    print(f"因果审计结果已额外导出至：{out_causal.resolve()}")
    return rc


def _cmd_stacking(args: argparse.Namespace) -> int:
    from .revenue_stacking import StackingParams

    fixed_txt = str(args.fixed_dr_days or "").strip()
    fixed_days: list[int] = []
    if fixed_txt:
        fixed_days = [int(x.strip()) for x in fixed_txt.replace("，", ",").split(",") if x.strip()]
        for d in fixed_days:
            if d < 1 or d > int(args.days):
                raise ValueError(f"--fixed-dr-days 日序号 {d} 超出 1..{int(args.days)} 范围")
    sp = StackingParams(
        dr_start_hour=float(args.dr_start),
        dr_end_hour=float(args.dr_end),
        dr_power_fraction=float(args.dr_power_frac),
        dr_subsidy_yuan_per_kwh=float(args.dr_subsidy),
        dr_settle_mode=str(args.dr_mode),
        max_dr_days=int(args.max_dr_days),
        fixed_dr_days=tuple(sorted(set(fixed_days))),
    )
    options = {"params": asdict(sp), "days": int(args.days)}
    lbl = f"{args.days} 天主配置分时演示电价（若来自非官方预设属演示数据）与演示 DR 补贴 {sp.dr_subsidy_yuan_per_kwh} 元/kWh（可命令行调整）"
    return _run_v050_cli("stacking", args, options, source_label=lbl)


def _cmd_sculpting(args: argparse.Namespace) -> int:
    from .debt_sculpting import SculptingParams

    fp = _financing_from_args(args)
    sp = SculptingParams(
        target_dscr=float(args.target_dscr),
        grace_period_years=int(args.grace_years),
        sculpt_end_year=int(args.sculpt_end_year) if args.sculpt_end_year is not None else None,
        ltv_cap_ratio=float(args.ltv_cap),
    )
    spread = float(args.spread_multiplier)
    if spread <= 0:
        raise ValueError("--spread-multiplier 必须为正数")
    options = {
        "financing": asdict(fp),
        "sculpt": asdict(sp),
        "comparison_loan_ratio": float(args.comparison_loan_ratio) if args.comparison_loan_ratio is not None else None,
        "spread_multiplier": spread,
    }
    lbl = f"主配置分时电价（价差倍数 {spread}，演示数据）+ 贷款 {fp.loan_ratio:.0%}、年利率 {fp.loan_annual_rate:.2%}、期限 {fp.loan_term_years} 年演示融资参数"
    return _run_v050_cli("sculpting", args, options, source_label=lbl)


def _cmd_augmentation(args: argparse.Namespace) -> int:
    from .augmentation import AugmentationParams

    boosts = _parse_float_list(args.boost_ratios, "--boost-ratios")
    years_raw = _parse_float_list(args.aug_years, "--aug-years")
    years = tuple(int(round(y)) for y in years_raw)
    if not boosts or not years or any(b <= 0 for b in boosts):
        raise ValueError("--boost-ratios 与 --aug-years 不能为空且增容比例须 > 0")
    ap = AugmentationParams(
        boost_ratios=tuple(boosts),
        aug_start_years=years,
        new_degradation_rate=float(args.new_degradation) if args.new_degradation is not None else None,
        unit_cost_aug_yuan_per_wh=float(args.aug_cost),
        charge_om_on_aug=not bool(args.no_charge_om),
        salvage_aug_at_end=not bool(args.no_salvage),
        scale_daily_cycle_budget=not bool(args.fixed_cycle_budget),
    )
    options = {"params": asdict(ap)}
    lbl = f"主配置分时演示电价与全生命周期 LP 重算，演示增容单价 {ap.unit_cost_aug_yuan_per_wh} 元/Wh（非官方报价）"
    return _run_v050_cli("augmentation", args, options, source_label=lbl)


def _cmd_copula(args: argparse.Namespace) -> int:
    from .copula_risk import CopulaRiskParams

    b = RiskBounds(
        spread_mult_low=float(args.spread_low),
        spread_mult_high=float(args.spread_high),
        cycle_budget_mult_low=float(args.cycle_low),
        cycle_budget_mult_high=float(args.cycle_high),
        unit_cost_mult_low=float(args.capex_low),
        unit_cost_mult_high=float(args.capex_high),
        discount_rate_shift_low=float(args.disc_shift_low) / 100.0,
        discount_rate_shift_high=float(args.disc_shift_high) / 100.0,
    )
    cp = CopulaRiskParams(
        n_samples=int(args.samples),
        alpha_tail=float(args.alpha),
        seed=int(args.seed),
        max_workers=2,
    )
    options = {"params": asdict(cp), "bounds": asdict(b)}
    lbl = (
        f"演示抽样区间 {b.spread_mult_low}–{b.spread_mult_high} 等四因子与预设高斯 Copula 相关结构，"
        f"N={cp.n_samples}、α={cp.alpha_tail}、seed={cp.seed} 真实重跑 LP（相关性矩阵为设定压力结构，非历史统计估计）"
    )
    return _run_v050_cli("copula", args, options, source_label=lbl)


def _v060_figure_for(module: str, result_obj, cfg: SimulationConfig, source_label: str):
    """为 v0.6 三个模块构造 Plotly 交互图对象（与 README 图 40–42 同源函数）。"""
    from .charts import (
        cvar_bidding_frontier_figure,
        fast_ensemble_dashboard_figure,
        tcopula_tail_figure,
    )

    lbl = source_label + "｜模型估算，以实际运行为准"
    if module == "ensemble":
        wall_sum = None
        curve_df = None
        if isinstance(getattr(result_obj, "wallclock_benchmark_df", None), pd.DataFrame) and len(result_obj.wallclock_benchmark_df) > 0:
            curve_df = result_obj.wallclock_benchmark_df
            wall_sum = {
                "scalar_reference_throughput_scen_per_s": float(result_obj.summary.get("wallclock_scalar_throughput_scen_per_s", 0.0)),
                "steady_vector_throughput_scen_per_s": float(result_obj.summary.get("wallclock_vector_throughput_scen_per_s", 0.0)),
                "steady_throughput_speedup_vs_scalar_ref": float(result_obj.summary.get("wallclock_speedup_vs_scalar_ref", 0.0)),
            }
        return fast_ensemble_dashboard_figure(
            result_obj,
            wallclock_summary=wall_sum,
            throughput_curve_df=curve_df,
            discount_rate=float(cfg.financial.discount_rate),
            source_label=lbl,
        )
    if module == "tcopula":
        return tcopula_tail_figure(result_obj, source_label=lbl)
    if module == "cvar_bid":
        return cvar_bidding_frontier_figure(result_obj, source_label=lbl)
    raise ValueError(f"未知 v0.6 模块：{module}")


def _run_v060_cli(module: str, args: argparse.Namespace, options: dict, *, source_label: str) -> int:
    """v0.6 三个进阶子命令的统一执行与落盘逻辑（全部支持 verify --input-dir 模块快照核验）。"""
    cfg = _resolve_config(args)
    if module == "ensemble" and cfg.load.enabled:
        print(
            "错误：极速向量推演引擎基于固定物理充放电轨迹的电价/CAPEX 线性缩放等价性，要求 config.load.enabled=False。"
            "请使用纯分时电价配置或关闭负荷模拟。",
            file=sys.stderr,
        )
        return 2
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    label = V060_MODULE_LABELS[module]
    print(f"正在执行 v0.6 模块：{label} ...", flush=True)
    result_obj = run_v060_module(module, cfg, options)

    tables = v060_excel_tables(module, result_obj)
    export_tables = dict(tables)
    if module == "ensemble" and isinstance(result_obj.wallclock_benchmark_df, pd.DataFrame) and len(result_obj.wallclock_benchmark_df) > 0:
        export_tables["墙钟吞吐基准(不入快照)"] = result_obj.wallclock_benchmark_df
        result_obj.wallclock_benchmark_df.to_csv(out_dir / "ensemble_wallclock_benchmark.csv", index=False, encoding="utf-8-sig")

    written_csvs: list[str] = []
    for sheet_name, fname in V060_CSV_FILENAMES[module].items():
        if sheet_name in tables and len(tables[sheet_name]) > 0:
            tables[sheet_name].to_csv(out_dir / fname, index=False, encoding="utf-8-sig")
            written_csvs.append(fname)
    for sheet_name, df in tables.items():
        if sheet_name.endswith("核心摘要"):
            df.to_csv(out_dir / f"{module}_kv_summary.csv", index=False, encoding="utf-8-sig")
            written_csvs.append(f"{module}_kv_summary.csv")

    (out_dir / f"{module}_summary.json").write_text(
        json.dumps(_v060_json_safe(result_obj.summary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    snapshot = build_v060_snapshot(module, cfg, options, result_obj)
    (out_dir / V060_SNAPSHOT_FILENAME).write_text(
        json.dumps(_v060_json_safe(snapshot), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    res0 = simulate_project(cfg, spread_multiplier=1.0, keep_hourly=False)
    (out_dir / "config.json").write_bytes(config_to_json_bytes(cfg))
    (out_dir / "metrics.json").write_text(
        json.dumps(_json_safe(res0.metrics), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out_dir / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "tool_name": "bess-arbitrage",
                "tool_version": __version__,
                "config_sha256": cfg.fingerprint(),
                "spread_multiplier": 1.0,
                "v060_module": module,
                "v060_snapshot_file": V060_SNAPSHOT_FILENAME,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    (out_dir / "report.xlsx").write_bytes(export_excel_bytes(res0, extra_tables=export_tables))
    md_parts = [
        build_markdown_report(res0),
        f"\n\n## 附：{label}（v0.6.0 实跑结果）\n",
        "> 来源说明：" + source_label + "（演示/合成数据均已标注，模型指标以实际运行为准）。\n",
    ]
    for k, df in tables.items():
        if k.endswith("核心摘要"):
            continue
        n_head = 12 if len(df) > 80 else 40
        md_parts.append(f"\n### {k}（前 {min(len(df), n_head)} 行预览，完整见 Excel/CSV）\n\n" + _df_pipe_md(df.head(n_head)) + "\n")
    md_parts.append("\n### 模型假设与边界\n")
    for a in getattr(result_obj, "assumptions", []) or []:
        md_parts.append(f"- {a}\n")
    if module == "ensemble" and result_obj.wallclock_benchmark_df is not None and len(result_obj.wallclock_benchmark_df) > 0:
        md_parts.append("\n### 墙钟吞吐性能实测（随机器负载波动，不纳入 verify 快照逐位核验）\n\n")
        md_parts.append(_df_pipe_md(result_obj.wallclock_benchmark_df) + "\n")
    policy = snapshot.get("verification_policy", "strict_hash")
    verify_desc = (
        "重放全部结果表逐位 SHA-256 摘要、标量指标与配置指纹"
        if policy == "strict_hash"
        else "重放标量指标（MILP 合理容差）、MILP 物理与结算硬不变量与配置指纹"
    )
    md_parts.append(
        f"\n> 复算核验：在仓库环境执行 `python -m bess_arbitrage verify --input-dir {out_dir}` 可按存档入参原样重放本模块并核验{verify_desc}（退出码 0=PASS，3=不一致，1=文件缺失）。\n"
    )
    (out_dir / "report.md").write_text("".join(md_parts), encoding="utf-8")

    fig = _v060_figure_for(module, result_obj, cfg, source_label)
    fig.write_html(str(out_dir / f"{module}_dashboard.html"), include_plotlyjs="inline", full_html=True)

    pd.set_option("display.width", 240)
    pd.set_option("display.max_columns", 20)
    pd.set_option("display.unicode.east_asian_width", True)
    print(f"\n=== {label} 核心结果 ===")
    first_table = next(iter(tables.values()))
    print(first_table.head(12).to_string(index=False))
    print(f"\n结果已导出至：{out_dir.resolve()}")
    print(f"包含文件：report.xlsx、report.md、{module}_dashboard.html、{V060_SNAPSHOT_FILENAME}、{module}_summary.json、config.json、metrics.json、manifest.json 及 CSV：{', '.join(written_csvs)}")
    print(f"模块级复算命令：python -m bess_arbitrage verify --input-dir {out_dir}")
    return 0


def _cmd_ensemble(args: argparse.Namespace) -> int:
    from .fast_ensemble import EnsembleFactorBounds

    bounds_kw: dict = {}
    if args.bounds_json:
        try:
            bounds_kw = json.loads(args.bounds_json)
        except json.JSONDecodeError as exc:
            raise ValueError(f"--bounds-json 不是合法 JSON：{exc}") from exc
        if not isinstance(bounds_kw, dict):
            raise ValueError("--bounds-json 必须是 JSON 对象（键为 EnsembleFactorBounds 字段名）")
    b0 = EnsembleFactorBounds.from_dict(bounds_kw) if bounds_kw else EnsembleFactorBounds()
    overrides: dict[str, tuple[float, float]] = {}
    for fkey, v_lo, v_hi in (
        ("price_level_mult", args.price_low, args.price_high),
        ("capex_mult", args.capex_low, args.capex_high),
    ):
        d_lo, d_hi = b0.pair(fkey)
        if v_lo is not None or v_hi is not None:
            overrides[fkey] = (float(d_lo if v_lo is None else v_lo), float(d_hi if v_hi is None else v_hi))
    merged_kw = {k: v for k, v in bounds_kw.items() if k in {f for f in b0.as_dict()}}
    merged_kw.update(overrides)
    b = EnsembleFactorBounds.from_dict(merged_kw) if merged_kw else None
    options = {
        "n_samples": int(args.samples),
        "seed": int(args.seed),
        "method": str(args.method),
        "chunk_size": int(args.chunk_size),
        "ref_check_samples": int(args.ref_check_samples),
        "preview_rows": int(args.preview_rows),
        "run_benchmark": bool(args.benchmark),
        "bench_n_baseline": int(args.bench_n_baseline),
        "bench_n_steady": int(args.bench_steady_n),
        "bench_repeats": int(args.bench_repeats),
        "bench_seed": int(args.seed),
        "bounds": None if b is None else b.as_dict(),
    }
    lbl = (
        f"固定物理轨迹下 8 因子向量化推演（{options['method'].upper()}，N={options['n_samples']:,}，seed={options['seed']}）"
        "，价格与 CAPEX 因子线性缩放严格等价于原版 evaluate_financials（非随机抽样 LP 重算）"
    )
    return _run_v060_cli("ensemble", args, options, source_label=lbl)


def _cmd_tcopula(args: argparse.Namespace) -> int:
    from .copula_t_tail import DEFAULT_ADVERSE_LOADINGS

    schemes = tuple(s.strip() for s in str(args.schemes).split(",") if s.strip()) if args.schemes else None
    loadings = tuple(float(x) for x in _parse_float_list(args.loadings, "--loadings")) if args.loadings else list(DEFAULT_ADVERSE_LOADINGS)
    if len(loadings) != 8:
        raise ValueError(f"--loadings 必须给 8 个因子载荷，收到 {len(loadings)} 个")
    grid = tuple(int(round(x)) for x in _parse_float_list(args.resolution_grid, "--resolution-grid")) if args.resolution_grid else (96, 200, 1_000, 5_000, 20_000, 100_000, 1_000_000)
    if 96 not in grid or 1_000_000 not in grid:
        raise ValueError("--resolution-grid 必须包含 96 与 1,000,000 以构成严格的 10,000× 尾部样本扩容（k: 5 → 50,000）")
    options = {
        "n_samples": int(args.samples),
        "seed": int(args.seed),
        "schemes": list(schemes) if schemes else None,
        "loadings": list(loadings),
        "tail_q_levels": [float(x) for x in _parse_float_list(args.tail_q_levels, "--tail-q-levels")],
        "include_resolution": not bool(args.no_resolution),
        "resolution_grid": list(grid),
        "resolution_r_small": int(args.resolution_r_small),
        "resolution_r_large": int(args.resolution_r_large),
        "resolution_seed": int(args.resolution_seed),
        "scatter_n": int(args.scatter_n),
    }
    lbl = (
        f"Student-t/高斯/独立 Copula 尾部相依对比（N={options['n_samples']:,}/方案，seed={options['seed']}，CRN 共享正态冲击 + 分层秩重排保持边际精确一致）"
        + (" + CVaR 尾部样本 10,000× 扩容收敛研究" if options["include_resolution"] else "（未开启尾部扩容实验）")
        + "；相关载荷为设定演示压力结构，非历史统计拟合"
    )
    return _run_v060_cli("tcopula", args, options, source_label=lbl)


def _cmd_cvar_bid(args: argparse.Namespace) -> int:
    from .cvar_bidding import CVarBiddingParams
    from .spot_mpc import SpotSettlementParams

    w_grid = tuple(float(x) for x in _parse_float_list(args.w_grid, "--w-grid")) if args.w_grid else (0.0, 0.25, 0.5, 0.75, 0.95)
    cp = CVarBiddingParams(
        n_scenarios=int(args.train_scenarios),
        tail_alpha=float(args.tail_alpha),
        volatility=float(args.volatility),
        spike_strength=float(args.spike_strength),
        price_seed=int(args.price_seed),
        scenario_seed=int(args.seed),
        oos_seed=int(args.oos_seed),
        n_oos=int(args.oos_scenarios),
        enforce_end_soc_floor_e_init=not bool(args.no_end_soc_floor),
        mip_rel_gap=float(args.mip_gap),
        time_limit_s=(None if float(args.time_limit) <= 0 else float(args.time_limit)),
    )
    sp = SpotSettlementParams(
        dev_penalty_yuan_per_kwh=float(args.dev_penalty),
        dev_band_ratio=float(args.dev_band_pct) / 100.0,
    )
    options = {
        "spot_params": asdict(sp),
        "cvar_params": asdict(cp),
        "w_grid": list(w_grid),
        "p_da": None,
        "source_note": None,
    }
    lbl = (
        f"Mean-CVaR 两阶段随机 MILP（训练场景 S={cp.n_scenarios}，尾部概率比例 tail_alpha={cp.tail_alpha} 即置信度 {100 * (1 - cp.tail_alpha):.0f}%，"
        f"权重 w={list(w_grid)}，独立样本外场景 S'={cp.n_oos}）；所有方案后处理统一经 _settle_one_strategy 精确结算"
    )
    return _run_v060_cli("cvar_bid", args, options, source_label=lbl)


def _cmd_adaptive_reopt(args: argparse.Namespace) -> int:
    """执行自适应重调度策略包络引擎（离线极点建库 → 精度对账 → 吞吐实测 → 情景 NPV 与双层保本筛查）。"""
    from .adaptive_envelope import run_adaptive_envelope_analysis

    cfg = _resolve_config(args)
    if cfg.load.enabled:
        raise ValueError(
            "自适应策略包络引擎要求 load.enabled=False（不含负荷需量协同重排）；请使用 --preset 纯分时配置或关闭负荷模拟。"
        )
    print(
        "正在执行自适应重调度策略包络引擎（离线极点 LP 建库 + 子模精选 + 百万级矩阵重排 + MILP 真值抽样对账）...",
        flush=True,
    )
    out = run_adaptive_envelope_analysis(
        cfg,
        group_mode=args.group_mode,
        k_keep=int(args.k_keep),
        n_train=int(args.n_train),
        n_samples=int(args.n_samples),
        n_test_per_group=int(args.n_test_per_group),
        n_scen_throughput=int(args.n_scen_throughput),
        n_lp_reps=int(args.n_lp_reps),
        seed=int(args.seed),
    )
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    tables = {
        "核心KPI": out["kpi_df"],
        "NPV风险对比": out["npv_compare_df"],
        "样本外对账明细": out["reconciliation_df"],
        "双层保本筛查": out["screening_kpi_df"],
        "代表日支柱策略": out["strategy_detail_df"],
    }
    csv_names = {
        "核心KPI": "adaptive_kpi.csv",
        "NPV风险对比": "adaptive_npv_compare.csv",
        "样本外对账明细": "adaptive_reconciliation.csv",
        "双层保本筛查": "adaptive_screening_kpi.csv",
        "代表日支柱策略": "adaptive_strategy_detail.csv",
    }
    for sheet, df in tables.items():
        df.to_csv(out_dir / csv_names[sheet], index=False, encoding="utf-8-sig")
    xlsx_path = out_dir / "adaptive_envelope_report.xlsx"
    with pd.ExcelWriter(xlsx_path, engine="openpyxl") as writer:
        for sheet, df in tables.items():
            df.to_excel(writer, sheet_name=sheet[:31], index=False)

    s = out["summary"]
    summary_payload = {
        "module": "adaptive_reopt",
        "version": __version__,
        "config_source": "preset:two_charge_two_discharge" if getattr(args, "preset", None) else f"config:{args.config}",
        "price_source_note": "基准电价为配置内分时电价；价格形态扰动为合成演示参数（非交易中心实录数据）",
        "baseline_note": s["speedup_baseline_note"],
        "cli_params": {
            "group_mode": args.group_mode,
            "k_keep": int(args.k_keep),
            "n_train": int(args.n_train),
            "n_samples": int(args.n_samples),
            "n_test_per_group": int(args.n_test_per_group),
            "n_scen_throughput": int(args.n_scen_throughput),
            "n_lp_reps": int(args.n_lp_reps),
            "seed": int(args.seed),
        },
        "summary": s,
        "npv_compare": out["npv_compare_df"].to_dict(orient="records"),
        "files": [*csv_names.values(), xlsx_path.name],
    }
    (out_dir / "adaptive_envelope_summary.json").write_text(
        json.dumps(summary_payload, ensure_ascii=False, indent=2, default=float), encoding="utf-8"
    )

    print("\n========== 自适应重调度策略包络引擎 · 核心实测结果 ==========")
    print(f"价格口径：{summary_payload['price_source_note']}")
    print(f"加速比基线：{s['speedup_baseline_note']}")
    print(f"同粒度重排实测加速比：{s['bench_speedup_vs_lp_same_granularity']:,.2f}× "
          f"（包络 {s['bench_envelope_min_of_3_wall_seconds']:.4f}s / LP 基线串行外推 {s['bench_extrapolated_lp_serial_hours_for_n']:.4f}h）")
    print(f"保守下界核验：样本外下界违例 {s['lower_bound_violation_count']} 次，物理约束最大违例 {s['max_physical_violation']:.2e}")
    print(f"常规独立测试包络缺口：均值 {s['std_mean_gap_pct']:.2f}% / 中位 {s['std_median_gap_pct']:.2f}% "
          f"（全候选池均值 {s['std_full_pool_mean_gap_pct']:.2f}%）；压力测试均值 {s['stress_mean_gap_pct']:.2f}%")
    print(f"固定轨迹失真：常规 MAPE {s['std_fixed_mape_pct']:.2f}% / 压力 MAPE {s['stress_fixed_mape_pct']:.2f}%")
    print(f"15 年 NPV 均值：自适应重排 {s['port_npv_env_mean_yuan']:,.2f} 元 vs 固定轨迹 {s['port_npv_fix_mean_yuan']:,.2f} 元 "
          f"（重排灵活性增益 {s['port_npv_flexibility_gain_yuan']:+,.2f} 元）")
    print(f"双层保本筛查（合成压力演示）：包络免 LP 通过率 {s['scr_env_exempt_lp_prob_pct']:.3f}%，"
          f"临界 LP 复核救回保本率 {s['scr_critical_lp_rescued_prob_pct']}%，认证误保本 {s['scr_certified_lp_crosscheck_false_count']} 次")
    print("\n--- 核心 KPI 表 ---")
    print(out["kpi_df"].to_string(index=False))
    print(f"\n结果已导出至目录：{out_dir.resolve()}（含 {len(csv_names)} 个 CSV、{xlsx_path.name} 与 adaptive_envelope_summary.json）")

    if bool(getattr(args, "beam_recompose", False)):
        from .beam_recompose import run_fragment_beam_analysis

        print("\n正在追加执行片段重组束搜索高精度精调基准（可选开关 --beam-recompose）...", flush=True)
        b_out = run_fragment_beam_analysis(
            cfg,
            group_mode=args.group_mode,
            k_keep=int(args.k_keep),
            n_train=int(args.n_train),
            n_test_per_group=int(args.n_test_per_group),
            n_blocks=int(args.beam_n_blocks),
            n_buckets=int(args.beam_n_buckets),
            k_per_bucket=int(args.beam_k_per_bucket),
            n_npv_samples=int(args.beam_npv_samples),
            include_npv=not bool(args.beam_skip_npv),
            include_pareto_sweep=True,
            seed=int(args.seed),
        )
        b_csv_map = {
            "核心KPI": "adaptive_beam_recompose_kpi.csv",
            "精度延迟帕累托": "adaptive_beam_recompose_pareto.csv",
            "样本外对账明细": "adaptive_beam_recompose_samples.csv",
        }
        b_tables = {
            "核心KPI": b_out["kpi_df"],
            "精度延迟帕累托": b_out["pareto_df"],
            "样本外对账明细": b_out["reconciliation_df"],
        }
        if not b_out["npv_compare_df"].empty:
            b_tables["NPV风险对比"] = b_out["npv_compare_df"]
            b_csv_map["NPV风险对比"] = "adaptive_beam_recompose_npv.csv"
        for sheet, df in b_tables.items():
            df.to_csv(out_dir / b_csv_map[sheet], index=False, encoding="utf-8-sig")
        b_xlsx_path = out_dir / "adaptive_beam_recompose_report.xlsx"
        with pd.ExcelWriter(b_xlsx_path, engine="openpyxl") as writer:
            for sheet, df in b_tables.items():
                df.to_excel(writer, sheet_name=sheet[:31], index=False)

        bs = b_out["summary"]
        b_json_payload = {
            "module": "adaptive_reopt_beam_recompose",
            "version": __version__,
            "price_source_note": "基准电价为配置内分时电价；价格形态扰动为合成演示参数（非交易中心实录数据）",
            "baseline_note": bs["speedup_baseline_note"],
            "summary": bs,
            "npv_compare": b_out["npv_compare_df"].to_dict(orient="records") if not b_out["npv_compare_df"].empty else [],
            "files": [*b_csv_map.values(), b_xlsx_path.name],
        }
        b_json_name = "adaptive_beam_recompose_summary.json"
        (out_dir / b_json_name).write_text(
            json.dumps(b_json_payload, ensure_ascii=False, indent=2, default=float), encoding="utf-8"
        )
        print("\n========== 片段重组束搜索高精度精调 · 实测结果 ==========")
        print(f"物理与定理核验：下界违例 {bs['lower_bound_violation_count']} 次，低于纯包络 {bs['below_envelope_count']} 次，"
              f"物理最大残差 {bs['max_physical_violation']:.2e}")
        print(f"常规缺口（MILP 金标准）：纯包络均值 {bs['std_env_mean_gap_pct']:.2f}% → 束搜索均值 {bs['std_beam_mean_gap_pct']:.2f}% "
              f"/ 中位 {bs['std_beam_median_gap_pct']:.3f}%（全候选池均值 {bs['std_full_pool_mean_gap_pct']:.2f}%）")
        print(f"压力缺口：纯包络均值 {bs['stress_env_mean_gap_pct']:.2f}% → 束搜索均值 {bs['stress_beam_mean_gap_pct']:.2f}% "
              f"/ 中位 {bs['stress_beam_median_gap_pct']:.3f}%")
        print(f"单代表日在线实测：束搜索 {bs['beam_ms_per_day']:.4f} ms vs MILP {bs['milp_ms_per_day']:.4f} ms "
              f"（加速 {bs['beam_speedup_vs_milp']:,.2f}×） vs LP 正则 {bs['lp_ms_per_day']:.4f} ms")
        if bs["include_npv"]:
            print(f"年度 NPV 均值：纯包络 {bs['npv_env_mean_yuan']:,.2f} 元 → 束搜索 {bs['npv_beam_mean_yuan']:,.2f} 元 "
                  f"（配对增益 {bs['npv_beam_gain_vs_env_yuan']:+,.2f} 元，胜出比例 {bs['npv_beam_win_vs_env_prob_pct']:.2f}%；"
                  f"CVaR95 增益 {bs['npv_beam_cvar95_gain_vs_env_yuan']:+,.2f} 元）")
        print(f"片段束搜索独立结果已导出至：{out_dir.resolve()}（新增 {len(b_csv_map)} 个 CSV、{b_xlsx_path.name} 与 {b_json_name}）")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bess-arbitrage",
        description="工商业储能峰谷套利测算 CLI（LP/规则策略、负荷防逆流与需量协同、IRR/NPV、敏感性、配比寻优与复算核验）",
    )
    sub = p.add_subparsers(dest="command", required=True)

    def add_common(sp: argparse.ArgumentParser, default_preset: str | None = "two_charge_two_discharge") -> None:
        src = sp.add_mutually_exclusive_group()
        src.add_argument(
            "--preset",
            default=default_preset,
            help=f"内置电价预设 key，可选：{list(PRESET_TARIFFS)}",
        )
        src.add_argument("--config", help="自定义配置 JSON 文件路径（与 --preset 互斥）")
        sp.add_argument("--capacity", type=float, default=None, help="覆盖额定容量 kWh")
        sp.add_argument("--power", type=float, default=None, help="覆盖额定功率 kW")
        sp.add_argument("--strategy", choices=["lp", "rule"], default=None, help="调度策略")
        sp.add_argument("--interval", type=int, choices=[15, 30, 60], default=None, help="时间步长（分钟）")

    pre_p = sub.add_parser("presets", help="列出内置电价预设（均为演示数据）")
    pre_p.set_defaults(func=_cmd_presets)

    init_p = sub.add_parser("init", help="生成指定预设的 JSON 配置模板（默认不覆盖已有文件）")
    init_p.add_argument("--preset", default="two_charge_two_discharge", choices=list(PRESET_TARIFFS), help="预设 key")
    init_p.add_argument("--output", "-o", default="my_config.json", help="输出 JSON 文件路径（默认 my_config.json）")
    init_p.add_argument("--force", action="store_true", help="允许覆盖已存在的同名配置文件")
    init_p.set_defaults(func=_cmd_init)

    run_p = sub.add_parser("run", help="运行一次测算并导出 report.xlsx/report.md/JSON/CSV/manifest.json 全套报告")
    add_common(run_p)
    run_p.add_argument("--spread-multiplier", type=float, default=1.0, help="电价峰谷价差倍数（默认 1.0）")
    run_p.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/run", help="结果输出目录（默认 outputs/run）")
    run_p.add_argument("--sensitivity", "--with-sensitivity", action="store_true", dest="with_sensitivity", help="同时计算 spread/unit_cost/degradation 三大单因素敏感性并写入 Excel/Markdown/CSV")
    _add_financing_args(run_p)
    run_p.set_defaults(func=_cmd_run)

    sen_p = sub.add_parser("sensitivity", help="计算单因素（默认）或双因素敏感性并导出 CSV")
    add_common(sen_p)
    sen_p.add_argument("--factor", default="spread", choices=list(SUPPORTED_FACTORS), help=f"单因素因子名，可选 {SUPPORTED_FACTORS}")
    sen_p.add_argument("--values", default=None, help="自定义取值列表，如 0.8,1.0,1.2；缺省自动生成围绕基准的 5 个采样点")
    sen_p.add_argument("--two-way", default=None, help="双因素模式：两个因子用逗号分隔，例如 spread,unit_cost")
    sen_p.add_argument("--x-values", default=None, help="双因素 row_factor（前者）取值列表")
    sen_p.add_argument("--y-values", default=None, help="双因素 col_factor（后者）取值列表")
    sen_p.add_argument("--output", "-o", default="outputs/sensitivity.csv", help="输出 CSV 文件路径（默认 outputs/sensitivity.csv）")
    sen_p.set_defaults(func=_cmd_sensitivity)

    sz_p = sub.add_parser("sizing", help="容量 × 放电时长配比寻优扫描，导出 sizing_scan.csv")
    add_common(sz_p)
    sz_p.add_argument("--capacities", default=None, help="候选额定容量 kWh 列表，如 500,750,1000,1500,2000")
    sz_p.add_argument("--durations", default=None, help="候选放电时长 h 列表，如 1,1.5,2,3")
    sz_p.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/sizing", help="输出目录（默认 outputs/sizing）")
    sz_p.add_argument("--powers", default=None, help="可选：改为容量(kWh)×功率(kW)二维寻优的 PCS 功率候选列表（如 250,500,750,1000），此时用 PCS 分离成本独立计价")
    sz_p.add_argument("--pcs-unit-cost", type=float, default=0.22, help="二维模式 PCS 单价（元/W，默认 0.22，演示）")
    sz_p.add_argument("--fixed-station-wan", type=float, default=15.0, help="二维模式固定场站并网投资（万元，默认 15，演示）")
    sz_p.add_argument("--no-anchor-power-cost", action="store_true", help="二维模式不锚定基准总投资，直接用电池 0.79 元/Wh 固定假设")
    sz_p.set_defaults(func=_cmd_sizing)

    ver_p = sub.add_parser("verify", help="读取导出目录的 config.json/metrics.json 重算并核验一致（退出码 0=通过，3=不一致，1=文件缺失）")
    ver_p.add_argument("--input-dir", help="bess-arbitrage run 的输出目录（含 config.json、metrics.json、manifest.json）")
    ver_p.add_argument("--config", default=None, help="配置文件路径（可与 --input-dir 组合覆盖）")
    ver_p.add_argument("--metrics", default=None, help="metrics.json 路径")
    ver_p.add_argument("--manifest", default=None, help="manifest.json 路径")
    ver_p.add_argument("--ignore-manifest", action="store_true", help="忽略 manifest.json 中的价差倍数与配置指纹")
    ver_p.add_argument("--spread-multiplier", type=float, default=1.0, help="价差倍数（未提供 manifest 时生效）")
    ver_p.add_argument("--rel-tol", type=float, default=1e-9, help="相对容差（默认 1e-9）")
    ver_p.add_argument("--abs-tol", type=float, default=1e-6, help="绝对容差（默认 1e-6）")
    ver_p.set_defaults(func=_cmd_verify)

    pol_p = sub.add_parser("policies", help="查询官方分时电价政策比例模板、导出 JSON 或直接测算（官方时段比例 + 可设演示基准价）")
    pol_p.add_argument("--key", default=None, choices=sorted(ALL_POLICIES.keys()), help="政策模板 key（含 4 省现行、4 省对照、315 工业情景与历史对照）；不指定则列出 4 省政策总览")
    pol_p.add_argument("--base-price", type=float, default=0.60, help="参与浮动的平段基数电价 B（元/kWh，演示默认 0.60，非官方当月代理购电价）")
    pol_p.add_argument("--fixed-price", type=float, default=0.10, help="不参与浮动的固定电价分量 C（元/kWh，演示默认 0.10）")
    pol_p.add_argument("--strategy", choices=["lp", "rule"], default=None, help="载入政策后使用的调度策略（默认继承 lp）")
    pol_p.add_argument("-o", "--output", dest="policy_output", metavar="PATH", default=None, help="导出 JSON 配置路径（或总览模式导出对比 CSV）；--run 模式下表示结果目录")
    pol_p.add_argument("--force", action="store_true", help="允许覆盖已存在的导出配置/CSV 文件")
    pol_p.add_argument("--run", action="store_true", help="直接使用所选政策模板运行完整仿真并导出全部报告（需配合 --key）")
    pol_p.add_argument("--output-dir", default="outputs/policy_run", help="--run 模式下的结果输出目录（默认 outputs/policy_run）")
    pol_p.add_argument("--spread-multiplier", type=float, default=1.0, help="--run 模式电价峰谷价差倍数（默认 1.0）")
    pol_p.add_argument("--sensitivity", "--with-sensitivity", action="store_true", dest="with_sensitivity", help="--run 模式同时计算三大单因素敏感性")
    _add_financing_args(pol_p)
    pol_p.add_argument("--monthly-base-csv", default=None, help="可选：12 个月 B_m/C_m 基数 CSV（列同 --output 模板），传入后自动执行月度浮动日历测算")
    pol_p.add_argument("--holiday-csv", default=None, help="可选：节假日放假日期 CSV（须含『假期组,日期』两列），按官方政策原文规则自动覆盖并审计跳过日期")
    pol_p.add_argument("--holiday-text", default=None, help="可选：直接命令行给定节假日分组文本，如 '春节: 2025-01-28, 2025-01-29'（可多行）")
    pol_p.add_argument("--shutdown-dates", default=None, help="可选：计划停产日期逗号列表（如 2025-01-28,2025-01-29），叠加保安负荷日历")
    pol_p.add_argument("--shutdown-factor", type=float, default=0.15, help="停产日保安负荷保留比例（默认 0.15）")
    pol_p.add_argument("--shutdown-load-preset", choices=list(LOAD_PRESETS.keys()), default="daytime_factory", help="当基础配置无负荷且指定 --shutdown-dates 时附加的演示负荷预设")
    pol_p.set_defaults(func=_dispatch_policies)

    risk_p = sub.add_parser("risk", help="拉丁超立方（LHS）参数不确定性传播与极端复合压力测试，导出分位数/因子SRC/样本CSV与交互HTML图")
    add_common(risk_p)
    risk_p.add_argument("--samples", type=int, default=24, help="LHS 随机样本数 N（默认 24，不含基准与压力情景）")
    risk_p.add_argument("--seed", type=int, default=42, help="随机种子（默认 42，保证同参数同结果可复现）")
    risk_p.add_argument("--spread-low", type=float, default=0.70, help="峰谷价差系数抽样下界（默认 0.70）")
    risk_p.add_argument("--spread-high", type=float, default=1.25, help="峰谷价差系数抽样上界（默认 1.25）")
    risk_p.add_argument("--cycle-low", type=float, default=0.70, help="年度循环预算系数抽样下界（默认 0.70）")
    risk_p.add_argument("--cycle-high", type=float, default=1.10, help="年度循环预算系数抽样上界（默认 1.10）")
    risk_p.add_argument("--capex-low", type=float, default=0.90, help="初始造价系数抽样下界（默认 0.90）")
    risk_p.add_argument("--capex-high", type=float, default=1.12, help="初始造价系数抽样上界（默认 1.12）")
    risk_p.add_argument("--disc-shift-low", type=float, default=-2.0, help="折现率偏移抽样下界（百分点，默认 -2.0）")
    risk_p.add_argument("--disc-shift-high", type=float, default=3.0, help="折现率偏移抽样上界（百分点，默认 3.0）")
    risk_p.add_argument("--no-stress", action="store_true", help="不额外计算 5 组复合压力测试情景")
    risk_p.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/risk", help="结果输出目录（默认 outputs/risk）")
    _add_financing_args(risk_p)
    risk_p.set_defaults(func=_cmd_risk)

    # v0.5.0 五个进阶子命令（核心纯 Python 重放，输出目录均支持 verify --input-dir 模块快照核验）
    sp_spot = sub.add_parser("spot", help="独立储能现货双结算（日前+实时偏差+中长期CfD）与滚动 MPC 三策略对比")
    add_common(sp_spot)
    sp_spot.add_argument("--days", type=int, default=3, help="模拟天数（默认 3，生成合成演示现货序列）")
    sp_spot.add_argument("--dt-hours", type=float, default=1.0, help="现货结算步长小时（默认 1.0）")
    sp_spot.add_argument("--seed", type=int, default=42, help="合成现货随机种子（默认 42）")
    sp_spot.add_argument("--volatility", type=float, default=0.35, help="合成实时价格相对日前价波动强度（默认 0.35）")
    sp_spot.add_argument("--dev-penalty", type=float, default=0.15, help="超出免考带宽部分的偏差考核单价 元/kWh（默认 0.15，演示）")
    sp_spot.add_argument("--dev-band-pct", type=float, default=10.0, help="免考核带宽比例（百分数，默认 10.0 即 ±10%%）")
    sp_spot.add_argument("--horizon-hours", type=float, default=6.0, help="MPC 滚动窗口长度（小时，默认 6.0）")
    sp_spot.add_argument("--reopt-hours", type=float, default=1.0, help="MPC 重优化间隔（小时，默认 1.0）")
    sp_spot.add_argument("--lt-ratio", type=float, default=0.0, help="中长期合约电量占比（默认 0.0）")
    sp_spot.add_argument("--prices-csv", default=None, help="可选自定义价格 CSV（列 p_da,p_rt 或前两数值列，行数为整天的整数倍）")
    sp_spot.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/spot", help="结果输出目录")
    sp_spot.add_argument("--causal-audit", action="store_true", help="额外在 causal_audit/ 子目录运行严格非预见双结算与信息价值审计（不影响原 7 文件导出与快照核验）")
    sp_spot.add_argument("--causal-paths", type=int, default=6, help="因果审计独立价格路径数（默认 6）")
    sp_spot.add_argument("--causal-days", type=int, default=10, help="因果审计每路径模拟天数（默认 10）")
    sp_spot.add_argument("--causal-no-ladder", action="store_true", help="因果审计中跳过尖峰强度阶梯扫描以缩短运行时间")
    sp_spot.set_defaults(func=_cmd_spot)

    sp_stk = sub.add_parser("stacking", help="多市场收益叠加 MILP（峰谷套利 + 需求响应补贴/容量费、硬互斥与 DR 补贴盈亏平衡）")
    add_common(sp_stk)
    sp_stk.add_argument("--days", type=int, default=30, help="模拟天数（默认 30）")
    sp_stk.add_argument("--dr-subsidy", type=float, default=2.5, help="DR 响应电量补贴单价 元/kWh（默认 2.5，演示）")
    sp_stk.add_argument("--dr-start", type=float, default=18.0, help="DR 窗口开始小时（默认 18.0）")
    sp_stk.add_argument("--dr-end", type=float, default=21.0, help="DR 窗口结束小时（默认 21.0）")
    sp_stk.add_argument("--dr-power-frac", type=float, default=0.5, help="DR 中标响应功率占额定功率比例（默认 0.5）")
    sp_stk.add_argument("--max-dr-days", type=int, default=6, help="窗口内最大可中标 DR 天数上限（默认 6）")
    sp_stk.add_argument("--dr-mode", choices=["subsidy_only", "price_plus_subsidy"], default="subsidy_only", help="DR 放电结算模式（默认 subsidy_only 保守不重复计电价）")
    sp_stk.add_argument("--fixed-dr-days", default="", help="可选强制参与 DR 的日序号列表（如 2,5,9；留空表示自愿投标非强制）")
    sp_stk.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/stacking", help="结果输出目录")
    sp_stk.set_defaults(func=_cmd_stacking)

    sp_scl = sub.add_parser("sculpting", help="DSCR 偿债塑形、与原生等额本息/本金逐元对账及最大可贷额度反推")
    add_common(sp_scl)
    _add_financing_args(sp_scl)
    sp_scl.add_argument("--spread-multiplier", type=float, default=1.0, help="峰谷价差倍数（默认 1.0；设 0.55 进入低价差 DSCR 主导情景）")
    sp_scl.add_argument("--target-dscr", type=float, default=1.30, help="目标 DSCR（默认 1.30）")
    sp_scl.add_argument("--grace-years", type=int, default=0, help="宽限期年数（默认 0，只付息不还本；与原生对比基准起点一致）")
    sp_scl.add_argument("--sculpt-end-year", type=int, default=None, help="塑形计划还完年序（默认取贷款期限与运行年数较小者）")
    sp_scl.add_argument("--ltv-cap", type=float, default=0.80, help="最大可贷额度反推的 LTV 上限比例（默认 0.80）")
    sp_scl.add_argument("--comparison-loan-ratio", type=float, default=None, help="同本金公平对比的贷款比例（默认 min(loan_ratio, ltv_cap)）")
    sp_scl.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/sculpting", help="结果输出目录")
    sp_scl.set_defaults(func=_cmd_sculpting)

    sp_aug = sub.add_parser("augmentation", help="电芯增容「时点×比例」寻优、簇群 SOH 延寿与增容报价盈亏平衡解析解")
    add_common(sp_aug)
    sp_aug.add_argument("--boost-ratios", default="0.2,0.4,0.6", help="增容比例列表（默认 0.2,0.4,0.6）")
    sp_aug.add_argument("--aug-years", default="4,6,8", help="增容起始年份 k 列表（第 k 年初投运，默认 4,6,8）")
    sp_aug.add_argument("--aug-cost", type=float, default=1.05, help="增容电芯单价 元/Wh（默认 1.05，演示）")
    sp_aug.add_argument("--new-degradation", type=float, default=None, help="新电芯年衰减率（默认 None 沿用主配置衰减率）")
    sp_aug.add_argument("--no-charge-om", action="store_true", help="增容资产不额外计年度运维费")
    sp_aug.add_argument("--no-salvage", action="store_true", help="末年不计增容资产残值")
    sp_aug.add_argument("--fixed-cycle-budget", action="store_true", help="保持原铭牌日循环吞吐预算不随电芯簇扩容放大")
    sp_aug.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/augmentation", help="结果输出目录")
    sp_aug.set_defaults(func=_cmd_augmentation)

    sp_cop = sub.add_parser("copula", help="高斯 Copula 相关尾部风险（边际严格保持 CRN 受控对比）与 CVaR/VaR 尾部归因")
    add_common(sp_cop)
    sp_cop.add_argument("--samples", type=int, default=96, help="样本数 N（默认 96，与 README AUTO_COPULA_RISK 自动表完全一致）")
    sp_cop.add_argument("--alpha", type=float, default=0.05, help="尾部概率水平 α（默认 0.05 对应 95%% VaR/CVaR）")
    sp_cop.add_argument("--seed", type=int, default=42, help="随机种子（默认 42，公共随机数 CRN 受控对比）")
    sp_cop.add_argument("--spread-low", type=float, default=0.70, help="价差系数下界（默认 0.70）")
    sp_cop.add_argument("--spread-high", type=float, default=1.25, help="价差系数上界（默认 1.25）")
    sp_cop.add_argument("--cycle-low", type=float, default=0.70, help="循环预算系数下界（默认 0.70）")
    sp_cop.add_argument("--cycle-high", type=float, default=1.10, help="循环预算系数上界（默认 1.10）")
    sp_cop.add_argument("--capex-low", type=float, default=0.90, help="造价系数下界（默认 0.90）")
    sp_cop.add_argument("--capex-high", type=float, default=1.12, help="造价系数上界（默认 1.12）")
    sp_cop.add_argument("--disc-shift-low", type=float, default=-2.0, help="折现率偏移下界百分点（默认 -2.0）")
    sp_cop.add_argument("--disc-shift-high", type=float, default=3.0, help="折现率偏移上界百分点（默认 3.0）")
    sp_cop.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/copula", help="结果输出目录")
    sp_cop.set_defaults(func=_cmd_copula)

    # v0.6.0 三个硬核子命令（全部输出 config/metrics/manifest 与 v060_snapshot.json，支持 verify --input-dir 重放核验）
    sp_ens = sub.add_parser("ensemble", help="极速向量化情景推演引擎（8因子全指标，严格等价原版财务函数并实测吞吐）")
    add_common(sp_ens)
    sp_ens.add_argument("--samples", type=int, default=100_000, help="LHS/iid 抽样情景数 N（默认 100,000）")
    sp_ens.add_argument("--seed", type=int, default=2026, help="随机种子（默认 2026，保证同参数完全可复现）")
    sp_ens.add_argument("--method", choices=["lhs", "iid"], default="lhs", help="抽样方式：lhs 拉丁超立方分层（默认）或 iid 独立同分布")
    sp_ens.add_argument("--chunk-size", type=int, default=50_000, help="向量化分块大小（默认 50,000，控制峰值内存）")
    sp_ens.add_argument("--ref-check-samples", type=int, default=24, help="调用原版 evaluate_financials 逐样本对账的样本数（默认 24）")
    sp_ens.add_argument("--preview-rows", type=int, default=2000, help="样本预览明细导出最大行数（默认 2,000）")
    sp_ens.add_argument("--price-low", type=float, default=None, help="可选：电价水平乘数下界（默认 0.70）")
    sp_ens.add_argument("--price-high", type=float, default=None, help="可选：电价水平乘数上界（默认 1.35）")
    sp_ens.add_argument("--capex-low", type=float, default=None, help="可选：初始投资倍数下界（默认 0.85）")
    sp_ens.add_argument("--capex-high", type=float, default=None, help="可选：初始投资倍数上界（默认 1.25）")
    sp_ens.add_argument("--bounds-json", default=None, help="可选：EnsembleFactorBounds 字段 JSON 字符串，覆盖任意因子区间")
    sp_ens.add_argument("--benchmark", action="store_true", help="额外执行墙钟吞吐基准（单独导出 ensemble_wallclock_benchmark.csv，不纳入快照哈希）")
    sp_ens.add_argument("--bench-n-baseline", type=int, default=200, help="吞吐基准原版标量抽样数（默认 200）")
    sp_ens.add_argument("--bench-steady-n", type=int, default=1_000_000, help="吞吐基准百万级稳态样本规模（默认 1,000,000）")
    sp_ens.add_argument("--bench-repeats", type=int, default=3, help="吞吐基准重复测量次数取中位数（默认 3）")
    sp_ens.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/ensemble", help="结果输出目录")
    sp_ens.set_defaults(func=_cmd_ensemble)

    sp_tc = sub.add_parser("tcopula", help="Student-t 肥尾 Copula 尾部相依与 CVaR 尾部样本 10,000× 扩容收敛研究")
    add_common(sp_tc)
    sp_tc.add_argument("--samples", type=int, default=50_000, help="每个 Copula 方案样本数 N（默认 50,000）")
    sp_tc.add_argument("--seed", type=int, default=2026, help="随机种子（默认 2026）")
    sp_tc.add_argument("--schemes", default="independent,gaussian,t_df10,t_df4,t_df2_5", help="逗号分隔的方案键（默认 5 方案：independent,gaussian,t_df10,t_df4,t_df2_5）")
    sp_tc.add_argument("--loadings", default=None, help="可选：8 个逗号分隔的相关载荷（默认预设不利共振载荷）")
    sp_tc.add_argument("--tail-q-levels", default="0.20,0.10,0.05,0.02,0.01", help="尾部概率阈值 q 列表（默认 0.20,0.10,0.05,0.02,0.01）")
    sp_tc.add_argument("--no-resolution", action="store_true", help="关闭默认的 CVaR 尾部样本 10,000× 扩容收敛实验以加速运行")
    sp_tc.add_argument("--resolution-grid", default="96,200,1000,5000,20000,100000,1000000", help="扩容实验样本量网格（须含 96 与 1000000）")
    sp_tc.add_argument("--resolution-r-small", type=int, default=40, help="小样本 N 的独立重复次数 R_small（默认 40）")
    sp_tc.add_argument("--resolution-r-large", type=int, default=40, help="大样本 N 的独立重复次数 R_large（默认 40，与小样本统一保证 SE 可比）")
    sp_tc.add_argument("--resolution-seed", default=6060, type=int, help="扩容实验随机种子（默认 6060）")
    sp_tc.add_argument("--scatter-n", type=int, default=3000, help="可视化散点子样本数（默认 3,000，独立于主 N）")
    sp_tc.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/tcopula", help="结果输出目录")
    sp_tc.set_defaults(func=_cmd_tcopula)

    sp_cb = sub.add_parser("cvar-bid", help="Mean-CVaR 风险约束两阶段随机 MILP 现货投标与独立样本外回测")
    add_common(sp_cb)
    sp_cb.add_argument("--w-grid", default="0.0,0.25,0.5,0.75,0.95", help="风险厌恶权重 w 列表（默认 0.0,0.25,0.5,0.75,0.95）")
    sp_cb.add_argument("--train-scenarios", type=int, default=20, help="样本内训练场景数 S（默认 20）")
    sp_cb.add_argument("--oos-scenarios", type=int, default=20, help="独立样本外回测场景数（默认 20）")
    sp_cb.add_argument("--tail-alpha", type=float, default=0.10, help="尾部概率比例 tail_alpha（默认 0.10 即最差 10%% 场景，等价 CVaR 置信度 90%%）")
    sp_cb.add_argument("--volatility", type=float, default=0.35, help="实时电价 AR(1) 扰动波动强度（默认 0.35）")
    sp_cb.add_argument("--spike-strength", type=float, default=1.0, help="现货价格尖峰强度系数（默认 1.0）")
    sp_cb.add_argument("--price-seed", type=int, default=42, help="日前价格形态随机种子（默认 42）")
    sp_cb.add_argument("--seed", type=int, default=1000, help="样本内训练场景随机种子 scenario_seed（默认 1000）")
    sp_cb.add_argument("--oos-seed", type=int, default=50_000, help="样本外场景随机种子 oos_seed（默认 50000，独立于训练流）")
    sp_cb.add_argument("--dev-penalty", type=float, default=0.15, help="超免考带宽偏差考核单价 元/kWh（默认 0.15，演示）")
    sp_cb.add_argument("--dev-band-pct", type=float, default=10.0, help="免考核带宽比例百分数（默认 10.0 即 ±10%%）")
    sp_cb.add_argument("--mip-gap", type=float, default=1e-4, help="MILP 求解相对间隙上限 mip_rel_gap（默认 0.0001）")
    sp_cb.add_argument("--time-limit", type=float, default=15.0, help="单方案 MILP 求解时限（秒，默认 15；<=0 表示不限时）")
    sp_cb.add_argument("--no-end-soc-floor", action="store_true", help="允许样本外实时响应将期末储电下限放宽至 SOC 下限（默认不低于 e_init 防短视掏空）")
    sp_cb.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/cvar_bid", help="结果输出目录")
    sp_cb.set_defaults(func=_cmd_cvar_bid)

    sp_env = sub.add_parser(
        "adaptive-reopt",
        help="自适应 LP 重调度策略包络引擎（万倍级矩阵重排、MILP 真值保守下界与双层保本认证）",
    )
    add_common(sp_env)
    sp_env.add_argument("--group-mode", choices=["season", "month"], default="season", help="代表日分组方式（默认 season 4 个季节）")
    sp_env.add_argument("--k-keep", type=int, default=28, help="每组精选支柱策略数（含闲置保底策略，默认 28）")
    sp_env.add_argument("--n-train", type=int, default=400, help="每个唯一基准曲线额外随机训练先导 LP 条数（默认 400）")
    sp_env.add_argument("--n-samples", type=int, default=100_000, help="年度情景蒙特卡洛样本数（默认 100000）")
    sp_env.add_argument("--n-test-per-group", type=int, default=50, help="每个代表日组常规独立测试样本数（默认 50）")
    sp_env.add_argument("--n-scen-throughput", type=int, default=1_000_000, help="吞吐基准累计包络重排评估情景数（默认 1000000）")
    sp_env.add_argument("--n-lp-reps", type=int, default=240, help="吞吐基准 LP 基线抽样求解次数规模（默认 240）")
    sp_env.add_argument("--seed", type=int, default=2026, help="主随机种子（默认 2026）")
    sp_env.add_argument("--beam-recompose", action="store_true", help="追加执行片段重组束搜索高精度精调基准（默认关闭，开启时额外导出独立结果文件）")
    sp_env.add_argument("--beam-n-blocks", type=int, default=8, help="片段束搜索时间分块数（默认 8，对 24h 逐时模型即 3 小时/块）")
    sp_env.add_argument("--beam-n-buckets", type=int, default=128, help="片段束搜索 SOC 状态合并桶数（默认 128）")
    sp_env.add_argument("--beam-k-per-bucket", type=int, default=1, help="片段束搜索每个 SOC 桶保留的最大状态数（默认 1）")
    sp_env.add_argument("--beam-npv-samples", type=int, default=10_000, help="片段束搜索年度 NPV 配对情景数（默认 10000）")
    sp_env.add_argument("--beam-skip-npv", action="store_true", help="片段束搜索跳过年度 NPV 情景映射，仅做精度与速度对账")
    sp_env.add_argument("--output", "--output-dir", "-o", dest="output_dir", default="outputs/adaptive_envelope", help="结果输出目录")
    sp_env.set_defaults(func=_cmd_adaptive_reopt)
    return p


def main(argv: list[str] | None = None) -> int:
    """命令行主入口。返回退出码（0 成功；1 复算输入文件缺失；2 配置/参数错误；3 verify 复算不一致）。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ConfigValidationError, DispatchError, ValueError, OSError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
