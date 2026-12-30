# BESS Peak–Valley Arbitrage & Three-Layer Spot/Contract Settlement

> Concise English overview of the flagship Python project (`version 0.2.0` (compatible with the initial 0.1.0 API)). The full Chinese documentation, all auto-verified tables, and 85 rendered PNG charts are in [README.md](README.md). **All model metrics are taken from actual code runs ("模型指标以实际运行为准").**

## What the project does
A pure-Python, solver-driven techno-economic toolkit for commercial & industrial (C&I) battery energy storage systems (BESS):
- **Core dispatch & sizing**: HiGHS LP (8760/8784 hourly and 15/30-min resolution) vs rule-based schedules with transformer import/export limits, anti-backflow, behind-the-meter load curves, demand charges, and capacity × duration optimization.
- **Official TOU policy library**: four verified current provincial tariff templates in `OFFICIAL_POLICIES` (Shandong 68, Zhejiang 112, Guangdong 331, and **Jiangsu 426** effective 2025-06-01 with valley 1.80/peak-off ratios `1.80/1.0/0.35`), with separate 315 kVA+ industrial spot-valley templates (`js_2025_426_ind315`), four provincial comparison templates (`COMPARISON_POLICIES`) and historical `js_2024_574` archived in `HISTORICAL_POLICIES`. Default `BatteryParams` round-trip efficiency center follows NREL ATB 2025 at **0.85**.
- **Financial & asset layer**: monthly bill bridge, VAT carry-forward credits, loan amortization, tax holidays, DSCR debt sculpting, rainflow fatigue lifetime, EMC contract modes.
- **Advanced market & risk layer**: spot MPC with binary charge/discharge exclusion, multi-market revenue stacking MILP, tail-risk Copula & CVaR stress, non-anticipative causal evaluation, demand-shield MFR regulators, and the newly added **three-layer (mid/long-term contract + day-ahead + real-time imbalance) settlement and minimum-variance hedging engine**.

## Real public price data (offline, SHA-256 verified)
1. **State Grid Shandong official monthly profile** (March 2026 market "clear sheet"): 24-point day-ahead / real-time / mid-long-term average prices in `examples/data/sd_official_profile_202603.json`. Day-ahead spread is **438.032 CNY/MWh** (`432.661 - (-5.371)`). Note: the official text cites 12:00 as the minimum hour whereas the published table prints `-5.371` on row `13:00`; this repository preserves the exact table row labels and documents the discrepancy openly. **Source-tier disclosure (unverified snapshot, `used_in_model=false`):** transcribed from a Sina Finance repost page (`https://finance.sina.com.cn/wm/2026-04-21/doc-inhvhezh5013291.shtml`), not a direct official grid-portal URL; listed as `待核验` in `docs/data_sources.json` for topic experiments only, not the default baseline.
2. **OTE (Czech power exchange) real hourly day-ahead prices**: 28 consecutive days (`2026-06-01` to `2026-06-28`, 672 hours) in `examples/data/ote_dayahead_hourly_20260601_20260628.csv`, selected by a pre-fixed calendar rule. Native range **-45.87 to 624.06 EUR/MWh** (including real negative prices). Fixed modeling FX parameter `7.8 CNY/EUR` is an explicit modeling assumption, not a live FX quote. **Source-tier disclosure (unverified mirror, `used_in_model=false`):** taken from a third-party GitHub mirror CSV (not direct OTE official API output); listed as `待核验` in `docs/data_sources.json`, excluded from the default baseline.

## New settlement & hedging findings (actual study output)
Three-segment cash flow obeys the exact identity
`R_3seg = sum[q_da*p_da + (q_net-q_da)*p_rt] + sum[q_c*(p_c-p_da)] = R_spot2 + R_CfD`,
with maximum reconciliation residual **`7.28e-12 CNY`** and zero non-anticipation violation (`0.0 CNY`).

- **Negative basis lock-in**: charging occurs in midday solar troughs where spot prices are very low. Locking charging volume at the higher mid/long-term average contract price reduces average daily net revenue from **325.75** (`cov=0`) to **189.74 CNY/day** (`cov=1`) on the pure official profile.
- **Where price risk actually comes from**: if day-ahead schedules are met without shortfall, `q_net = q_da` and profit becomes mathematically decoupled from real-time price noise (daily std = 0.00 across 24 seeds).
- **Over-hedging & closed-form minimum-variance hedge**: under a day-ahead price-level shock (std 0.10 CNY/kWh, explicit synthetic scenario), locking gross charging energy over-hedges the net energy exposure. The closed-form solution `cov* = clip(-Cov(S,u)/Var(u), 0, 1)` converges to **0.12** across all 24 seeds, whereas a naive `cov=0.5` blows up daily revenue std from **9.97** to **31.58 CNY**.

## Run in 60 seconds
```bash
pip install -r requirements.txt
pytest -q
streamlit run app.py
# Re-run the offline three-layer contract study (~76s, deterministic):
PYTHONPATH=src python scripts/run_contract_real_price_study.py
```

## Data honesty & boundaries
Demo tariff presets, synthetic load templates, and synthetic perturbation scenarios are explicitly labeled (`演示数据` / `is_synthetic_rt=True`). Monthly average profiles are not 31-day time series. This repository is for engineering and educational research, not investment advice. MIT License.

<!-- BEGIN:COOPT_EXT_SECTION -->
## Endogenous Mid/Long-Term Contract + Spot Co-Optimization (Two-Stage Stochastic MILP)

`contract_coopt.py` promotes the charging contract position from an exogenous coverage ratio to a **first-stage MILP decision variable**, optimized jointly with day-ahead charge/discharge under CVaR (Rockafellar–Uryasev linearization), physical position caps, no naked contract selling by default, and settlement-grade cross-checking against `settle_three_layer`.

- Official Shandong basis (contract price above midday spot trough): naive 50% locking drops daily mean profit to 261.14 CNY. The joint CVaR optimizer endogenously selects **0 kWh of contracts**, keeping mean profit at 340.35 CNY (pure spot 339.55) while cutting out-of-sample std from 29.28 to **16.30 CNY (-44.3%)** and lifting tail CVaR to **309.83 CNY**.
- Negotiated 8% discount ablation (parameter assumption, not an official quote): joint CVaR uses the full contract budget to reach **372.56 CNY/day**, vs 274.27 for naive 50% locking.
- Interactive Streamlit panel with live MILP re-solving sliders, figures 86-90, and `examples/demo_contract_coopt.py` (all stochastic perturbations explicitly labeled as semi-synthetic).
