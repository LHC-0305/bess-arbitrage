#!/usr/bin/env python3
"""用真实仿真结果导出 README 高清 PNG 图表，并把实测结果表写回 README 标记区块。

设计原则（对应仓库硬规则）：
- 图表直接复用网页端 `src/bess_arbitrage/charts.py` 的函数，保证界面、代码输出、README 图表同源同风格；
- README 中全部自动结果表统一由 `readme_tables.compute_auto_tables()` 根据实时仿真生成，
  并由 `tests/test_readme_consistency.py` 调用同一函数逐字核验；
- PNG 导出通过 Playwright + Chromium 渲染 Plotly 交互图 HTML 后按 2 倍像素密度截取图形区域，
  不依赖 kaleido 与 numpy 版本绑定。仅在本地重新生成 README 图片时需要 Playwright 与 Chromium，
  普通运行工具（`pip install -r requirements.txt`）不需要安装它们。

运行方式（仓库根目录）：
    python scripts/export_readme_charts.py                  # 导出引擎结果 PNG 并更新 README 自动表格
    python scripts/export_readme_charts.py --update-readme-only  # 只更新 README 表格（无需浏览器）
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from bess_arbitrage.charts import (  # noqa: E402
    augmentation_figure,
    capacity_power_2d_sizing_figure,
    cashflow_figure,
    config_source_label,
    copula_tail_risk_figure,
    cvar_bidding_frontier_figure,
    daily_dispatch_figure,
    debt_sculpting_figure,
    dod_life_distribution_figure,
    emc_dual_party_figure,
    equity_jcurve_figure,
    fast_ensemble_dashboard_figure,
    holiday_calendar_profile_figure,
    load_netload_dispatch_figure,
    monthly_bill_comparison_figure,
    monthly_demand_figure,
    official_policies_day_profile_figure,
    official_policies_lp_comparison_figure,
    one_way_sensitivity_figure,
    revenue_stacking_figure,
    sizing_scan_figure,
    spot_mpc_strategy_figure,
    strategy_compare_daily_figure,
    tcopula_tail_figure,
    tornado_figure,
    uncertainty_risk_dashboard_figure,
    vat_grace_analysis_figure,
)
from bess_arbitrage.load_profile import build_monthly_demand_table  # noqa: E402
from bess_arbitrage.models import SimulationConfig  # noqa: E402
from bess_arbitrage.readme_tables import (  # noqa: E402
    SIZING_SCAN_CAPACITIES,
    SIZING_SCAN_DURATIONS,
    compute_auto_tables,
    compute_official_policy_lp_results,
    get_v040_chart_inputs,
    get_v050_chart_inputs,
    get_v060_chart_inputs,
)
from bess_arbitrage.scenarios import build_combo_config  # noqa: E402
from bess_arbitrage.sensitivity import build_tornado_table, one_way_sensitivity  # noqa: E402
from bess_arbitrage.simulation import simulate_project  # noqa: E402
from bess_arbitrage.sizing import sizing_scan  # noqa: E402

ASSETS_DIR = ROOT / "docs" / "assets"
README_PATH = ROOT / "README.md"
CHROMIUM_CANDIDATES = [
    "chromium",
    "chromium-browser",
    "google-chrome",
    "/usr/bin/chromium",
    "/usr/local/bin/chromium",
]


def _find_chromium() -> str | None:
    """查找本机可用的 Chromium / Chrome 可执行文件路径。"""
    for cand in CHROMIUM_CANDIDATES:
        found = shutil.which(cand) if "/" not in cand else (cand if Path(cand).is_file() else None)
        if found:
            return str(found)
    return None


def _render_figures_to_png(figures: list[tuple[str, object]], out_dir: Path) -> list[Path]:
    """把 Plotly Figure 列表渲染为 2x 像素密度的 PNG 图片。"""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit(
            "导出 PNG 需要 Playwright 与 Chromium（仅生成 README 图时需要，普通使用工具无需安装）：\n"
            "  pip install playwright\n"
            "  playwright install chromium\n"
            "若已安装系统 Chromium，也可直接复用本脚本自动查找的浏览器路径。"
        ) from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    with sync_playwright() as p:
        exec_path = _find_chromium()
        launch_kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if exec_path:
            launch_kwargs["executable_path"] = exec_path
        browser = p.chromium.launch(**launch_kwargs)
        try:
            for name, fig in figures:
                width = int(fig.layout.width or 1100)
                height = int(fig.layout.height or 560)
                fig.update_layout(width=width, height=height, autosize=False)
                html_text = fig.to_html(full_html=True, include_plotlyjs=True)
                html_path = out_dir / f"_tmp_{name}.html"
                html_path.write_text(html_text, encoding="utf-8")
                context = browser.new_context(
                    viewport={"width": width + 20, "height": height + 20},
                    device_scale_factor=2,
                )
                page = context.new_page()
                page.goto(html_path.as_uri(), wait_until="load")
                page.wait_for_selector(".plotly-graph-div", state="visible", timeout=30_000)
                page.wait_for_timeout(300)
                out_png = out_dir / f"{name}.png"
                page.locator(".plotly-graph-div").screenshot(path=str(out_png))
                context.close()
                html_path.unlink(missing_ok=True)
                written.append(out_png)
                print(f"[PNG] {out_png.relative_to(ROOT)} ({out_png.stat().st_size / 1024:.1f} KB)", flush=True)
        finally:
            browser.close()
    return written


def _replace_block(text: str, begin_tag: str, end_tag: str, new_content: str) -> str:
    start = text.find(begin_tag)
    end = text.find(end_tag)
    if start == -1 or end == -1 or end < start:
        raise SystemExit(f"README 缺少标记区块：{begin_tag} ... {end_tag}，请先放入标记后重试。")
    prefix = text[: start + len(begin_tag)]
    suffix = text[end:]
    return f"{prefix}\n{new_content}\n{suffix}"


def build_all_figures() -> list[tuple[str, object]]:
    """运行预设 1 与组合场景的真实仿真，构建 README 引擎结果图（全部中文标签与演示数据来源标注）。"""
    cfg = SimulationConfig.from_json(
        (ROOT / "examples" / "demo_two_charge_two_discharge.json").read_text(encoding="utf-8")
    )
    lp_res = simulate_project(cfg.clone_with(dispatch={"strategy": "lp"}), keep_hourly=True)
    rule_res = simulate_project(cfg.clone_with(dispatch={"strategy": "rule"}), keep_hourly=True)
    src = config_source_label(lp_res.config)

    figures: list[tuple[str, object]] = []
    fig_compare = strategy_compare_daily_figure(lp_res, rule_res, "2025-07-15", source_label=src)
    fig_compare.update_layout(width=1100, height=640)
    figures.append(("01_lp_vs_rule_typical_day", fig_compare))

    y1 = lp_res.hourly(1)
    fig_daily = daily_dispatch_figure(
        y1,
        "2025-07-15",
        lp_res.config.battery.min_soc,
        lp_res.config.battery.max_soc,
        source_label=src,
    )
    fig_daily.update_layout(width=1100, height=620)
    figures.append(("02_daily_dispatch_lp", fig_daily))

    fig_cf = cashflow_figure(lp_res, source_label=src)
    fig_cf.update_layout(width=1100, height=560)
    figures.append(("03_cashflow_payback", fig_cf))

    one_way_tables = {
        f: one_way_sensitivity(cfg, f) for f in ("spread", "unit_cost", "degradation")
    }
    torn_df = build_tornado_table(one_way_tables, metric="irr")
    fig_torn = tornado_figure(torn_df, metric="irr", source_label=src)
    fig_torn.update_layout(width=1100, height=540)
    figures.append(("04_core_factors_tornado", fig_torn))

    fig_spread = one_way_sensitivity_figure(one_way_tables["spread"], "spread", metric="irr", source_label=src)
    fig_spread.update_layout(width=1100, height=540)
    figures.append(("05_spread_sensitivity_irr", fig_spread))

    # 08：现货午间负电价典型日（展示凌晨平谷充→早平放、午间负电价充→晚尖峰放双循环）
    cfg_spot = build_combo_config("spot_negative")
    res_spot = simulate_project(cfg_spot, keep_hourly=True)
    fig_spot = daily_dispatch_figure(
        res_spot.hourly(1),
        "2025-07-15",
        cfg_spot.battery.min_soc,
        cfg_spot.battery.max_soc,
        source_label=config_source_label(cfg_spot),
    )
    fig_spot.update_layout(width=1100, height=620)
    figures.append(("08_spot_negative_dispatch", fig_spot))

    # 09：日间工厂防逆流与需量协同典型日（原始负荷 vs 关口净负荷 vs 自用放电 vs SOC）
    cfg_day = build_combo_config("daytime_demand")
    res_day = simulate_project(cfg_day, keep_hourly=True)
    fig_load = load_netload_dispatch_figure(
        res_day.hourly(1),
        "2025-07-15",
        source_label=config_source_label(cfg_day),
        max_grid_import_kw=cfg_day.load.max_grid_import_kw,
        allow_export=cfg_day.load.allow_grid_export,
    )
    fig_load.update_layout(width=1100, height=860)
    figures.append(("09_load_netload_dispatch", fig_load))

    # 10：商业综合体月度最大需量与需量电费节省（正向削峰填谷月报对账）
    cfg_com = build_combo_config("commercial_export")
    res_com = simulate_project(cfg_com, keep_hourly=True)
    mdf = build_monthly_demand_table(
        res_com.hourly(1), cfg_com.financial.demand_charge_price_yuan_per_kw_month
    )
    fig_mdem = monthly_demand_figure(
        mdf,
        source_label=config_source_label(cfg_com),
        demand_price_yuan_per_kw_month=cfg_com.financial.demand_charge_price_yuan_per_kw_month,
    )
    fig_mdem.update_layout(width=1100, height=580)
    figures.append(("10_monthly_demand_savings", fig_mdem))

    # 11：容量 × 放电时长配比寻优（网格与 AUTO_SIZING 自动表完全一致）
    sz_df = sizing_scan(
        cfg_day,
        capacities_kwh=list(SIZING_SCAN_CAPACITIES),
        duration_hours=list(SIZING_SCAN_DURATIONS),
        max_workers=2,
    )
    fig_sz = sizing_scan_figure(sz_df, source_label=config_source_label(cfg_day))
    fig_sz.update_layout(width=1160, height=560)
    figures.append(("11_sizing_scan", fig_sz))

    # 14~18：v0.3.0 账单对账、投融资 J 曲线、雨流寿命与官方政策对比图（与 README 新自动表同源）
    from bess_arbitrage.billing import BillingParams, compute_monthly_bill
    from bess_arbitrage.degradation_life import analyze_project_year_life
    from bess_arbitrage.financing import FinancingParams, compute_financing_report

    res_day_hr = simulate_project(cfg_day, keep_hourly=True)
    bill_day = compute_monthly_bill(res_day_hr, BillingParams(basic_charge_mode="demand"), year=1)
    fig_bill = monthly_bill_comparison_figure(
        bill_day.monthly_df,
        source_label="数据来源：日间工厂演示负荷 + 演示电价按需量计费（需量电价 42 元/kW·月）｜模型计算",
        mode_label="按需量计费",
    )
    fig_bill.update_layout(width=1100, height=600)
    figures.append(("14_monthly_bill_comparison", fig_bill))

    fin_day = compute_financing_report(res_day_hr, FinancingParams())
    fig_eq = equity_jcurve_figure(
        fin_day.schedule_df,
        fin_day.metrics["equity_initial_yuan"],
        equity_irr=fin_day.metrics["equity_irr"],
        source_label="数据来源：投融资扩展模型（演示贷款参数：70% 贷款、4.5% 年利率、8 年等额本息、25% 所得税）｜模型估算，以实际运行为准",
    )
    fig_eq.update_layout(width=1100, height=580)
    figures.append(("15_financing_equity_jcurve", fig_eq))

    life_day = analyze_project_year_life(res_day_hr, year=1, dod_exponent=1.0)
    fig_life = dod_life_distribution_figure(
        life_day.dod_bins_df,
        miner_life_damage=life_day.metrics["miner_life_damage"],
        dod_exponent=1.0,
        source_label="数据来源：日间工厂首年逐时 SOC 的 ASTM E1049-85 雨流计数（寿命幂指数 k=1.0 为纯吞吐量口径假设）",
    )
    fig_life.update_layout(width=1160, height=560)
    figures.append(("16_rainflow_dod_life", fig_life))

    fig_pol_prof = official_policies_day_profile_figure(b_float=0.60, c_fixed=0.10, months=(1, 7), day=15)
    fig_pol_prof.update_layout(width=1400, height=880)
    figures.append(("17_official_policies_day_profile", fig_pol_prof))

    pol_lp_results = compute_official_policy_lp_results(0.60, 0.10)
    fig_pol_lp = official_policies_lp_comparison_figure(
        pol_lp_results,
        source_label="来源：官方时段与比例（B=0.60/C=0.10 演示基数，非官方当月购电价）｜*广东不含深圳｜模型估算",
    )
    fig_pol_lp.update_layout(width=1160, height=600)
    figures.append(("18_official_policies_lp_compare", fig_pol_lp))

    # 22~26：v0.4.0 五个深度决策模块实测图（复用 get_v040_chart_inputs() 进程内缓存，与 8 张新自动表同源同对象）
    pack = get_v040_chart_inputs()
    lbl_2d = "数据来源：两充两放演示电价与财务参数（105 万锚定 CAPEX）｜全候选逐年 LP 重算，非线性外推｜模型估算"
    fig_2d = capacity_power_2d_sizing_figure(pack["two_d"], source_label=lbl_2d)
    fig_2d.update_layout(width=1320, height=640)
    figures.append(("22_capacity_power_2d_sizing", fig_2d))

    lbl_emc = "数据来源：日间工厂演示负荷 + 演示分时电价（需量单价 42 元/kW·月演示值）｜电表侧真实账单节省分配｜模型估算"
    fig_emc = emc_dual_party_figure(pack["emc"], pack["emc_compare"], source_label=lbl_emc)
    fig_emc.update_layout(width=1320, height=640)
    figures.append(("23_emc_dual_party_distribution", fig_emc))

    lbl_vat = "数据来源：预设1两充两放（总投资105万含税演示）｜设备进项13%、购电13%、运维6%、附加12%、70%贷款4.5%利率｜模型估算"
    fig_vat = vat_grace_analysis_figure(pack["vat_reports"], source_label=lbl_vat)
    fig_vat.update_layout(width=1320, height=640)
    figures.append(("24_vat_grace_dscr", fig_vat))

    lbl_risk = "数据来源：LHS 拉丁超立方抽样 N=24（seed=42，去重29个唯一物理情景）｜各样本真实重跑全年LP+寿命衰减｜演示区间模型估算"
    fig_risk = uncertainty_risk_dashboard_figure(pack["unc"], source_label=lbl_risk)
    fig_risk.update_layout(width=1400, height=1000)
    figures.append(("25_uncertainty_risk_dashboard", fig_risk))

    mc_zj = pack["calendar"]
    lbl_cal = "来源：浙江 浙发改价格〔2026〕112号 时段/深谷系数 + 演示基数 B=0.61/C=0.08、演示假期日期（仅前三天覆盖、其余跳过）｜模型估算"
    fig_cal = holiday_calendar_profile_figure(mc_zj, source_label=lbl_cal)
    fig_cal.update_layout(width=1380, height=640)
    figures.append(("26_holiday_calendar_profile", fig_cal))

    figures.extend(build_v050_figures())
    figures.extend(build_v060_figures())
    return figures


def build_v050_figures() -> list[tuple[str, object]]:
    """只构建 v0.5.0 的 30–34 号五张引擎图（内部共享一次 get_v050_chart_inputs() 计算）。

    供 ``build_all_figures()`` 汇总调用，也支持单独执行 ``--only 30,31,32,33,34`` 时避免重算 v0.4 大图。
    """
    figures: list[tuple[str, object]] = []
    # 30~34：v0.5.0 五个前沿核心模块实测图（与 6 个 v0.5 自动表共用 get_v050_chart_inputs() 同一批仿真对象）
    pack5 = get_v050_chart_inputs()
    fig_spot = spot_mpc_strategy_figure(
        pack5["spot"],
        source_label="数据来源：合成演示现货价格（日前模板+随机扰动含负电价）+ 两充两放演示参数｜MPC每1h重解｜模型估算",
    )
    fig_spot.update_layout(width=1360, height=640)
    figures.append(("30_spot_mpc_strategy", fig_spot))

    fig_stk = revenue_stacking_figure(
        pack5["stacking"],
        source_label="数据来源：两充两放演示分时电价映射30天现货窗口 + 演示DR补贴2.5元/kWh（subsidy_only）｜MILP联合优化｜模型估算",
    )
    fig_stk.update_layout(width=1360, height=640)
    figures.append(("31_revenue_stacking", fig_stk))

    fig_scl = debt_sculpting_figure(
        pack5["sculpt_base"],
        stress_sculpt_res=pack5["sculpt_stress"],
        source_label="数据来源：预设1两充两放105万含税CAPEX、70%基准贷款4.5%/8年、目标DSCR=1.30（右图叠加0.55×低价差压力）｜模型估算",
    )
    fig_scl.update_layout(width=1360, height=640)
    figures.append(("32_debt_sculpting", fig_scl))

    fig_aug = augmentation_figure(
        pack5["augmentation"],
        source_label="数据来源：预设1两充两放 + 演示增容报价1.05元/Wh、PCS 500kW功率不变｜全部9个组合逐年全LP重算｜模型估算",
    )
    fig_aug.update_layout(width=1360, height=640)
    figures.append(("33_augmentation", fig_aug))

    fig_cop = copula_tail_risk_figure(
        pack5["copula"],
        source_label="数据来源：高斯Copula分层重排 N=96/方案、α=0.05（最差k=5样本）、seed=42、CRN共享冲击｜全样本真实重跑全生命周期LP｜演示区间与设定相关结构，非统计拟合",
    )
    fig_cop.update_layout(width=1400, height=980)
    figures.append(("34_copula_tail_risk", fig_cop))
    return figures


def build_v060_figures() -> list[tuple[str, object]]:
    """只构建 v0.6.0 的 40–42 号三张引擎图（内部共享 get_v060_chart_inputs() 计算结果）。"""
    pack6 = get_v060_chart_inputs()
    cfg6 = pack6.get("config")
    disc_rate = float(cfg6.financial.discount_rate) if cfg6 is not None else 0.08

    fig40 = fast_ensemble_dashboard_figure(
        pack6["ensemble"],
        wallclock_summary=pack6["bench_summary"],
        throughput_curve_df=pack6["bench_curve_df"],
        discount_rate=disc_rate,
        source_label=(
            f"数据来源：两充两放演示电价与财务参数（演示数据）｜8因子LHS固定物理轨迹推演 N={pack6['ensemble'].summary['n_samples']:,}"
            "｜右下吞吐曲线为本机墙钟实测（随机器波动）｜模型估算"
        ),
    )
    fig40.update_layout(width=1440, height=1040)

    fig41 = tcopula_tail_figure(
        pack6["tcopula"],
        source_label=f"来源：演示数据（非历史拟合载荷共振）｜5方案各N={int(pack6['tcopula'].summary['copula_n_samples']):,}、CRN+分层秩重排｜模型估算",
    )
    fig41.update_layout(width=1440, height=1040)

    fig42 = cvar_bidding_frontier_figure(
        pack6["cvar_bid"],
        source_label=f"来源：合成演示现货价格（非官方出清价）｜训练S={int(pack6['cvar_bid'].summary['n_scenarios_train'])}、样本外S'={int(pack6['cvar_bid'].summary['n_scenarios_oos'])}｜统一结算器复核｜模型估算",
    )
    fig42.update_layout(width=1440, height=980)
    return [
        ("40_fast_ensemble_engine", fig40),
        ("41_t_copula_tail_dependence", fig41),
        ("42_cvar_bidding_frontier", fig42),
    ]


def update_readme_tables() -> None:
    """根据实时仿真结果更新 README 的全部自动表格区块。"""
    tables = compute_auto_tables()
    text = README_PATH.read_text(encoding="utf-8")
    for tag, content in tables.items():
        text = _replace_block(text, f"<!-- BEGIN:{tag} -->", f"<!-- END:{tag} -->", content)
    README_PATH.write_text(text, encoding="utf-8")
    print(f"[README] 已更新 {len(tables)} 个实测自动表格区块。", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="导出 README 真实结果 PNG 图表并同步实测结果表")
    parser.add_argument("--update-readme-only", action="store_true", help="只更新 README 表格，不导出 PNG")
    parser.add_argument("--skip-readme-update", action="store_true", help="只导出 PNG，不改写 README")
    parser.add_argument("--only", type=str, default="", help="只渲染指定编号前缀的图（如 30 或 40,42；仅选 30–34 或 40–42 时跳过重算其他版本大图），默认渲染全部 27 张引擎图")
    args = parser.parse_args()

    wanted = {s.strip() for s in args.only.split(",") if s.strip()} if args.only.strip() else set()
    v5_prefixes = {"30", "31", "32", "33", "34"}
    v6_prefixes = {"40", "41", "42"}

    def _matches(name: str) -> bool:
        return not wanted or name in wanted or name.split("_", 1)[0] in wanted

    only_v5 = bool(wanted) and all(
        w in v5_prefixes or w.split("_", 1)[0] in v5_prefixes for w in wanted
    )
    only_v6 = bool(wanted) and all(
        w in v6_prefixes or w.split("_", 1)[0] in v6_prefixes for w in wanted
    )

    causal_names = {
        "52", "53", "52_causal_market_strategy_audit", "53_causal_market_value_bridge",
    }
    if wanted and wanted.issubset(causal_names) and not args.update_readme_only:
        import json

        from bess_arbitrage.charts import (
            causal_market_strategy_audit_figure,
            causal_market_value_bridge_figure,
        )

        bench_path = ROOT / "docs" / "causal_market_benchmark.json"
        bench = json.loads(bench_path.read_text(encoding="utf-8"))
        figs_all = [
            ("52_causal_market_strategy_audit", causal_market_strategy_audit_figure(bench)),
            ("53_causal_market_value_bridge", causal_market_value_bridge_figure(bench)),
        ]
        figs_sel = [it for it in figs_all if _matches(it[0])]
        _render_figures_to_png(figs_sel, ASSETS_DIR)
        if not args.skip_readme_update:
            update_readme_tables()
        return 0

    if not args.update_readme_only:
        if only_v5:
            figures = [item for item in build_v050_figures() if _matches(item[0])]
        elif only_v6:
            figures = [item for item in build_v060_figures() if _matches(item[0])]
        else:
            figures = [item for item in build_all_figures() if _matches(item[0])]
        if not figures:
            raise SystemExit(f"--only {args.only!r} 未匹配到任何引擎图编号")
        _render_figures_to_png(figures, ASSETS_DIR)
    if not args.skip_readme_update:
        update_readme_tables()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
