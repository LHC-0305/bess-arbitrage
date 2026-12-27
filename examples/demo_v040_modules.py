#!/usr/bin/env python3
"""v0.4.0 五大深度决策模块可运行示例脚本（Python API 直调，不依赖 Streamlit）。

运行方式（在仓库根目录执行）：
    # 未 pip install 时先加 PYTHONPATH=src；已 pip install -e . 可直接运行
    PYTHONPATH=src python examples/demo_v040_modules.py

所有示例参数（成本单价、贷款比例、月度基数 B_m、放假日期等）除明确注明的官方政策比例外均为**演示参数**；
脚本内所有数字均由本机实时调用模型计算输出，无手填指标。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from bess_arbitrage import (  # noqa: E402
    EMCContractParams,
    FinancingParams,
    VATTaxParams,
    anchor_power_capex_to_config,
    compare_emc_contracts,
    compute_emc_analysis,
    compute_vat_tax_report,
    default_emc_contract_suite,
    get_preset,
    run_monthly_policy_calendar_simulation,
    run_uncertainty_analysis,
    scan_capacity_power_grid,
    simulate_project,
)


def demo_sizing_2d() -> None:
    """示例 1：锚定基准总投资的 PCS 分离计价二维寻优（8 候选小网格快速演示）。"""
    print("\n" + "=" * 78)
    print("示例 1：电池容量 × PCS 功率二维寻优（PCS 分离计价 vs 纯线性口径）")
    print("=" * 78)
    cfg = get_preset("two_charge_two_discharge").to_config()
    cp = anchor_power_capex_to_config(cfg, pcs_unit_cost_yuan_per_w=0.22, fixed_station_cost_yuan=150_000.0)
    scan = scan_capacity_power_grid(
        cfg,
        capacities_kwh=[1000.0, 2000.0],
        powers_kw=[250.0, 500.0, 750.0, 1000.0],
        cost_params=cp,
        max_workers=2,
    )
    m = scan.metrics
    print(f"锚定成本参数：电池 {cp.battery_unit_cost_yuan_per_wh:.4f} 元/Wh，PCS {cp.pcs_unit_cost_yuan_per_w:.2f} 元/W，固定场站 {cp.fixed_station_cost_yuan / 1e4:.2f} 万元")
    print(f"锚定点 (1000, 500) 总投资 = {cp.capex_yuan(1000, 500) / 1e4:.2f} 万元（与主模型基准 CAPEX 精确一致）")
    print(f"PCS 分离最优：(E={m['best_pcs_capacity_kwh']:.0f}, P={m['best_pcs_power_kw']:.0f})，NPV = {m['best_pcs_npv_yuan'] / 1e4:.2f} 万元")
    print(f"纯线性选出  ：(E={m['best_linear_criterion_capacity_kwh']:.0f}, P={m['best_linear_criterion_power_kw']:.0f})")
    print(f"最优点是否迁移：{m['optimal_point_shifted']}，错配机会成本 = {m['mismatch_npv_loss_yuan']:,.2f} 元")


def demo_emc() -> None:
    """示例 2：EMC 三种合同模式双主体现金流与蛋糕守恒核验（日间工厂演示场景）。"""
    print("\n" + "=" * 78)
    print("示例 2：EMC 合同能源管理双主体分配与守恒核验（演示场景）")
    print("=" * 78)
    from bess_arbitrage.scenarios import build_combo_config

    cfg_day = build_combo_config("daytime_demand")
    res_day = simulate_project(cfg_day, keep_hourly=True)
    suite = default_emc_contract_suite(demand_price=42.0)
    cmp_df = compare_emc_contracts(res_day, suite)
    print(cmp_df[["合同模式", "业主首年净收益(万元)", "业主NPV(万元)", "投资方税前IRR", "双方合计净收益(万元)", "守恒对账残差(元)"]].to_string(index=False))

    emc_0 = compute_emc_analysis(res_day, EMCContractParams(contract_mode="discount_price", discount_ratio=0.85, share_demand_savings=False))
    print(f"业主 IRR（零配套投入）返回 None 的说明：{emc_0.owner_metrics['owner_irr_note']}")


def demo_vat() -> None:
    """示例 3：增值税留抵抵扣与贷款宽限期情景对比（预设 1）。"""
    print("\n" + "=" * 78)
    print("示例 3：增值税 VAT 留抵池与贷款宽限期（预设 1，含税投资演示）")
    print("=" * 78)
    cfg = get_preset("two_charge_two_discharge").to_config()
    res = simulate_project(cfg, keep_hourly=True)
    fp = FinancingParams()
    vp = VATTaxParams()
    scenarios = [
        ("原口径(无VAT, 宽限期0年)", VATTaxParams(vat_enabled=False), 0),
        ("VAT留抵(宽限期0年)", vp, 0),
        ("VAT留抵(宽限期1年)", vp, 1),
        ("VAT留抵(宽限期2年)", vp, 2),
    ]
    for name, v_p, g in scenarios:
        rep = compute_vat_tax_report(res, fp, v_p, grace_period_years=g)
        m = rep.metrics
        eq_irr = m["equity_vat_irr"]
        dscr = m["min_dscr"]
        print(
            f"{name:<26s} 全投资税后IRR={m['unlevered_vat_irr'] * 100:6.2f}%  "
            f"资本金IRR={(eq_irr * 100 if eq_irr is not None else float('nan')):6.2f}%  "
            f"最小DSCR={(f'{dscr:.2f}' if dscr is not None else '—'):>5s}  "
            f"设备期初留抵={m['equipment_input_vat_yuan'] / 1e4:.4f} 万元"
        )


def demo_risk(n_samples: int = 12) -> None:
    """示例 4：拉丁超立方风险量化与压力测试（每个样本真实重跑 LP）。"""
    print("\n" + "=" * 78)
    print(f"示例 4：LHS 参数不确定性传播与压力测试（N={n_samples}, seed=42）")
    print("=" * 78)
    cfg = get_preset("two_charge_two_discharge").to_config()
    unc = run_uncertainty_analysis(cfg, n_samples=n_samples, seed=42, financing_params=FinancingParams(), include_stress=True, max_workers=2)
    s = unc.summary
    print(f"税前 IRR P10/P50/P90 = {s['irr_p10'] * 100:.2f}% / {s['irr_p50'] * 100:.2f}% / {s['irr_p90'] * 100:.2f}%")
    print(f"样本 NPV<0 概率 = {s['prob_npv_negative']:.2%}（注：仅反映设定抽样箱体，请看下方复合压力测试）")
    cols = ["压力情景", "税前IRR", "税前NPV(万元)", "最小DSCR"]
    print(unc.stress_df[cols].to_string(index=False))


def demo_calendar() -> None:
    """示例 5：江苏月度浮动基数 B_m 与春节节假日深谷覆盖、快照重放。"""
    print("\n" + "=" * 78)
    print("示例 5：月度浮动基数 B_m + 节假日深谷日历覆盖（江苏 574 号文比例）")
    print("=" * 78)
    cfg = get_preset("two_charge_two_discharge").to_config()
    b_m = [0.64, 0.62, 0.59, 0.56, 0.55, 0.58, 0.63, 0.65, 0.59, 0.56, 0.58, 0.65]  # 演示月度基数（均值精确 0.60）
    mc = run_monthly_policy_calendar_simulation(
        cfg,
        "js_2024_574",
        b_m,
        [0.10] * 12,
        holiday_groups={"春节": ["2025-01-28", "2025-01-29", "2025-01-30"]},
        keep_hourly=False,
        max_workers=2,
    )
    s = mc.summary
    print(f"静态深谷 {s['static_deep_valley_hours']:.0f} h → 覆盖后深谷 {s['final_deep_valley_hours']:.0f} h；首年毛收益 {s['first_year_gross_yuan'] / 1e4:.2f} 万元；IRR {s['irr'] * 100:.2f}%")
    print(f"输入 SHA-256 指纹：{mc.input_fingerprint}（可用 replay_market_calendar_simulation 精确重放）")


def main() -> int:
    """顺序执行全部 5 个示例并输出真实计算摘要。"""
    demo_sizing_2d()
    demo_emc()
    demo_vat()
    demo_risk(n_samples=12)
    demo_calendar()
    print("\n全部 v0.4.0 示例运行完成。模型指标以实际运行为准，非投资建议。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
