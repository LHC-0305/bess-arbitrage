# 示例算例说明（Examples）

本目录所有 `.json` 文件都是完整的 `SimulationConfig` 序列化结果（含 `schema_version` 与参数默认值显式展开），可直接用于：

```bash
# 标准包安装后：bess-arbitrage run --config examples/demo_two_charge_two_discharge.json --output outputs/demo
python -m bess_arbitrage run --config examples/demo_two_charge_two_discharge.json --output outputs/demo --sensitivity
```

也可以在网页左侧边栏「导入 / 导出 JSON 配置」中上传还原；4 个 `demo_` 开头的进阶场景在网页左侧边栏有**一键组合场景按钮**，按钮逻辑与 JSON 文件同源（唯一真源在 `src/bess_arbitrage/scenarios.py`）。

> **重要声明**：本目录所有电价与负荷曲线均为**演示数据**（教学演示构造，不是任何省市的官方现行电价，也不是真实企业电表读数）。财务指标为全投资税前模型估算值，**模型指标以实际运行为准**，实际项目收益以当地最新电价政策与实际运行结算为准。

## 1. 配置算例文件清单与实测指标（LP 策略基准结果）

下表数字与根目录 `README.md` 自动表及 `expected_summary.json` 完全一致（由 `tests/test_simulation.py` 按 `rel=1e-6` 容差回归锁死）：

| 配置文件 | 场景说明（全部为演示数据） | 全投资税前 IRR | NPV | 静态回收期 | 首年电量毛收益 | 首年 EFC |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `demo_two_charge_two_discharge.json` | 两充两放 · 午间光伏低谷示例（1 MWh / 500 kW，单价 1.05 元/Wh，10 年） | 28.90% | 111.91 万元 | 3.10 年 | 36.21 万元 | 584.0 |
| `demo_cross_midnight.json` | 跨午夜谷段 · 一充一放示例（谷段 23:00–次日 07:00） | 15.76% | 35.73 万元 | 5.10 年 | 18.69 万元 | 292.0 |
| `demo_weekday_weekend.json` | 工作日/周末差异示例（工作日尖峰谷、周末单一平电价） | 22.47% | 70.22 万元 | 3.95 年 | 23.11 万元 | 391.5 |
| `hand_check_case.json` | 手算算例 1：可独立闭式手算的纯套利算例（100 kWh / 30 kW，CAPEX 5000 元） | 33.59% | 0.11 万元 | 0.75 年 | 0.67 万元 | 98.5 |
| `demo_daytime_anti_export_demand.json` | 组合场景 1：日间工厂防逆流与需量协同（1000/500，负荷模板 daytime_factory，需量 42 元/kW·月） | 29.94% | 97.32 万元 | 3.05 年 | 31.52 万元 | 573.4 |
| `demo_spot_negative_price.json` | 组合场景 2：现货午间负电价深谷充电（午间深谷 -0.08 元/kWh） | 40.52% | 173.17 万元 | 2.32 年 | 45.20 万元 | 584.0 |
| `demo_commercial_export_demand.json` | 组合场景 3：商业综合体自用与余电上网（晚高峰负荷重合，需量正向节省） | 38.46% | 139.32 万元 | 2.45 年 | 31.01 万元 | 562.5 |
| `demo_daytime_surplus_export.json` | 组合场景 4：日间工厂大容量余电上网拆分（3000/1500，上网电价 0.45 元） | 15.74% | 94.96 万元 | 4.85 年 | 66.46 万元 | 501.4 |

- `expected_summary.json`：记录上述 8 个 `.json` 各自的 6 个核心指标快照（`capex_total_yuan, irr, npv_yuan, static_payback_years, first_year_gross_arbitrage_yuan, first_year_equivalent_cycles`），测试套件要求文件名集合与目录中全部示例 JSON 严格相等，且指标在 `rel=1e-6` 内一致。
- 注意：`hand_check_case.json` 配置为 1 年期（`project_years = 1`），其 `irr = 33.59%`、`NPV = 1072.27 元` 可用闭式公式精确手算；`expected_summary.json` 中也包含它的完整精度值。

## 2. CSV 模板与演示负荷文件清单

| CSV 文件 | 列结构 | 用途与数据性质 |
| --- | --- | --- |
| `tariff_template.csv` | `时段类型,开始时间,结束时间,电价,月份,星期` | 分时电价 CSV 导入模板（UTF-8 BOM，Excel 直接编辑另存为“CSV UTF-8”即可），内容为预设 1 演示电价 |
| `load_typical_24h_template.csv` | `小时,工作日负荷(kW),周末负荷(kW)` | 典型日 24 小时负荷模板（演示数据）：可在代码中用 `typical_load_from_csv_bytes` 解析成 `(工作日24点列表, 周末24点列表)` 后注入 `LoadConfig.workday_load_kw` / `weekend_load_kw` |
| `load_annual_2025_demo.csv` | `时间,负荷(kW)`（2025 全年 8760 行，小时级，演示数据） | 全年逐时负荷导入示例：由 `build_demo_annual_hourly(2025, 60, "daytime_factory")` 生成，可用 `annual_load_from_csv_bytes(data, expected_hours=8760)` 直接解析跑通全年仿真；代码导入 60 分钟步长的 2025 日历年时严格匹配 8760 点 |

## 3. 手算算例 1 复核步骤（`hand_check_case.json`）

已知条件：
- 额定容量 100 kWh，交流侧额定功率 30 kW，往返效率 `RTE = 0.81`（故 `η_c = η_d = √0.81 = 0.9`）。
- `SOC ∈ [10%, 90%]`，初始 SOC = 10%（即储能电量初值 `s_0 = 10 kWh`）。
- 电价：`00:00–01:00` 谷段 `0.2` 元/kWh，`12:00–13:00` 峰段 `1.0` 元/kWh，其余时段均为 `0.9` 元/kWh。
- 总投资 `CAPEX = 5000 元`，无运维费、无残值、无衰减、分成比例 100%，测算期 1 年，折现率 10%，日历年 2025（365 天）。

推理过程：
1. **为什么只在 00:00 充电、只在 12:00 放电？**
   - 若在电价为 `0.9` 的平段充电，每充 `1 kWh`（电网侧）存入 `0.9 kWh`，之后放出的电网侧电量为 `0.9 × 0.9 = 0.81 kWh`。即使在最贵的 `1.0` 元/kWh 峰段放出，收入也只有 `0.81` 元，低于购电成本 `0.9` 元。因此平段充电必然亏损，最优为不充。
   - 平段放电（`0.9` 元/kWh）不如留到峰段（`1.0` 元/kWh）放电划算。因此平段不放电。
2. **每日充电量（受功率限制）**：低价时段只有 1 小时（`00:00–01:00`），功率上限 30 kW，因此电网侧充电量 `C = 30 × 1 = 30 kWh`；电池储能增加 `η_c × C = 0.9 × 30 = 27 kWh`，SOC 电量从 `10` 升至 `37 kWh`（SOC = 37%，在 10%–90% 内）。
3. **每日放电量**：把新增的 27 kWh 储能在峰段全部放出，电池储能回到 `10 kWh`（满足年度首尾闭合）。电网侧放电量 `D = 27 × η_d = 27 × 0.9 = 24.3 kWh`（放电功率 24.3 kW < 30 kW，满足功率约束）。
4. **每日与全年毛套利收益**：
   - 每日充电成本：`30 × 0.2 = 6.0 元`；每日放电收益：`24.3 × 1.0 = 24.3 元`。
   - 每日毛收益：`24.3 − 6.0 = 18.3 元`；首年毛收益：`18.3 × 365 = 6679.5 元`（首年净现金流同为 6679.5 元）。
   - 首年等效循环次数：电池侧放电 `27 × 365 = 9855 kWh / 额定容量 100 kWh = 98.55 次`。
5. **财务指标闭式解**：
   - `IRR = 6679.5 / 5000 − 1 = 0.3359`（**33.59%**）；
   - `NPV = −5000 + 6679.5 / 1.1 = 1072.272727… 元`（约 **1072.27 元**）；
   - 静态回收期 `= 5000 / 6679.5 ≈ 0.74856 年`（**约 0.75 年**）；
   - 动态回收期（折现率 10%）：`CF/(1+r) = 6072.2727 > 5000`，故动态回收期 `= 5000 × 1.1 / 6679.5 ≈ 0.82342 年`（**约 0.82 年**）。

## 4. 手算算例 2（防逆流约束）：代码函数直接调用

手算算例 2（100 kWh / 50 kW、RTE 0.64、20 kW 恒定负荷、防逆流挤占收益 **1314 元/年** 的精确推导）由 `bess_arbitrage.hand_check` 中的 `build_load_hand_check_config()` 和 `expected_load_hand_check_values()` 提供（`load_enabled=False` 关闭防逆流对照），完整推导见根目录 `README.md` 与 `tests/test_load_demand.py`。
---

## v0.4.0 新增进阶示例文件与脚本（全部明确标注演示数据）

| 文件 | 类型 | 说明与真实性质 |
| --- | --- | --- |
| `demo_v040_modules.py` | 可执行 Python 脚本 | 一键依次演示五大 v0.4 模块：① PCS 功率独立计价二维寻优（快速 3×2 小网格秒级演示 + 错配机会成本）；② EMC 三模式四合同双主体现金流与守恒对账；③ VAT 留抵滚动抵扣与 0/1/2 年宽限期对比；④ LHS 风险量化（默认 N=12 快速示例）与压力测试；⑤ 月度 $B_m$ 浮动基数 + 官方节假日深谷覆盖与快照重放验证 |
| `monthly_base_price_demo.csv` | CSV（UTF-8 带 BOM） | 12 个月参与浮动基数 $B_m$ 与固定分量 $C_m$ 表格（含 `数据来源说明` 列标注「演示浮动基数」），可直接作为 `policies --monthly-base-csv` 输入或网页上传模板样例 |
| `holiday_dates_demo.csv` | CSV（UTF-8 带 BOM） | 春节 8 天 + 五一 5 天 + 国庆 7 天共 20 行示例日期（`假期组,日期,数据来源说明`），**第三列已明确写明「演示放假日期（非国务院正式放假公告）」**；解析器只读取前两列 `假期组` 与 `日期` |

运行方式（在项目根目录执行）：

```bash
# 1. 运行五大模块 Python 演示脚本
PYTHONPATH=src python examples/demo_v040_modules.py

# 2. 用示例 CSV 直接驱动 CLI 日历扩展模式（江苏：30min 自动对齐，20 天全部 11:00-15:00 覆盖）
PYTHONPATH=src python -m bess_arbitrage policies \
  --key js_2024_574 \
  --monthly-base-csv examples/monthly_base_price_demo.csv \
  --holiday-csv examples/holiday_dates_demo.csv \
  -o outputs/cal_js_demo

# 3. 对日历导出目录做原生快照重放核验（30 项指标 + 日历输入指纹）
PYTHONPATH=src python -m bess_arbitrage verify --input-dir outputs/cal_js_demo

# 4. 若换成浙江政策（--key zj_2026_112）：模型自动只覆盖每组前三天（共 9 天），
#    其余 11 天自动写入 calendar_skipped_dates.csv 审计表，原电价分毫不动。
```

### v0.5.0 五大前沿模块示例脚本（`demo_v050_modules.py`）

| 文件 | 类型 | 说明与真实性质 |
| --- | --- | --- |
| `demo_v050_modules.py` | 可执行 Python 脚本 | 直接调用 `bess_arbitrage` 包根公开 API 演示五大 v0.5 模块：① 现货三层账户双结算与滚动 MILP MPC（三策略对比、同时充放与账户对账残差）；② 峰谷套利 + DR 收益叠加 MILP 与盈亏平衡补贴二分；③ DSCR 偿债塑形（基准与 `--full` 下 0.55× 压力）同本金公平对比；④ 电芯增容时点×比例全 LP 寻优与 `c_aug*` 报价盈亏平衡；⑤ 高斯 Copula 尾部不利共振风险（CRN 共享冲击、边际多重集不变验证）。脚本自动把 `src/` 加入 `sys.path`，未安装包也能直接跑 |

运行方式（在仓库根目录执行）：

```bash
# 1. 快速演示模式（默认，小样本约 20–40 秒跑完五个模块）
PYTHONPATH=src python examples/demo_v050_modules.py

# 2. README 完整默认参数复现模式（现货 3 天、叠加 30 天、增容 9 组、Copula N=96 两组方案，需数分钟）
PYTHONPATH=src python examples/demo_v050_modules.py --full

# 3. 可选导出示例对比 CSV 到指定目录（加 --out-dir）
PYTHONPATH=src python examples/demo_v050_modules.py --out-dir outputs/demo_v05_example

# 4. 正式单模块命令行批量导出与快照复算核验（导出 Excel / CSV / 离线 HTML / v050_snapshot.json）
PYTHONPATH=src python -m bess_arbitrage spot -o outputs/v5_spot
PYTHONPATH=src python -m bess_arbitrage verify --input-dir outputs/v5_spot
```

### v0.6.0 三大硬核模块示例脚本（`demo_v060_modules.py`）

| 脚本 | 类型 | 说明 |
| --- | --- | --- |
| `demo_v060_modules.py` | 可执行 Python 脚本 | 直接调用 `bess_arbitrage` 包根公开 API 演示三大 v0.6 模块：① 向量化引擎 N=100,000 全指标推演 + 与原版 `evaluate_financials` 的 10 项指标对账 + 百万样本单次推演计时；② Student-t 肥尾 Copula（ν=2.5）相对独立抽样在高 Kendall τ 控制下的 CVaR 恶化与理论尾部依赖 $\lambda_\infty$ 对账（可选 `--with-resolution` 跑百万样本 10,000× 尾部扩容收敛）；③ Mean-CVaR 两阶段随机 MILP 投标前沿与样本外回测（展示纯期望 $w=0$ 样本外尾部恶化、风险厌恶提升尾部收益的实证，以及 RU 与离散 $k$ 均值恒等对账） |

```bash
# 1. 快速模式（约 20–40 秒：含投标 MILP 精简网格快速求解与肥尾 Copula 主对比）
PYTHONPATH=src python examples/demo_v060_modules.py

# 2. 追加百万样本 10,000× 尾部扩容收敛实验（统一 R=40，额外约 65–80 秒）
PYTHONPATH=src python examples/demo_v060_modules.py --with-resolution
```

### 自适应重调度策略包络引擎示例脚本（`demo_adaptive_envelope.py`，v0.6.0 深度强化新增）

| 脚本 | 类型 | 说明 |
| --- | --- | --- |
| `demo_adaptive_envelope.py` | 可执行 Python 脚本 | 直接调用包根公开 API 演示三大递进环节：① 单日严格互斥 MILP 金标准 vs 带防同时充放正则的 LP（用合成强负电价曲线揭示正则消去近似会损失合法负电价补贴，并做物理约束与点积对账）；② 包络离线极点挖掘与子模精选、样本外 MILP 真值对账（验证保守下界违例数 = 0）、吞吐墙钟基准、包络非黑箱 `p·(d−c)` 点积复算；③ 年度情景 15 年 NPV 风险映射与“包络粗筛 + 临界 LP 精算”双层充分保本认证。所有价格形态扰动均明确标注为**合成演示参数** |

```bash
# 1. 快速模式（默认，约 15–25 秒跑完三个递进示例）
PYTHONPATH=src python examples/demo_adaptive_envelope.py

# 2. 完整基准模式（与 README 图 46/47 及 CLI adaptive-reopt 默认百万情景吞吐参数完全一致）
PYTHONPATH=src python examples/demo_adaptive_envelope.py --full

# 3. 导出示例对账 CSV / 摘要 JSON / 完整基准 Excel 到指定目录
PYTHONPATH=src python examples/demo_adaptive_envelope.py --out-dir outputs/demo_adaptive_example

# 4. 使用正式 CLI 第 17 个子命令批量导出 5 个 CSV + Excel + JSON
PYTHONPATH=src python -m bess_arbitrage adaptive-reopt --output-dir outputs/adaptive_envelope
```
### 片段重组束搜索精调引擎示例脚本（`demo_fragment_beam_recompose.py`，v0.6.0 后向兼容新增）

| 脚本 | 类型 | 说明 |
| --- | --- | --- |
| `demo_fragment_beam_recompose.py` | 可执行 Python 脚本 | 纯 Python API 演示三大环节：① 单日手工可复算对账（展示同一条价格下纯包络整柱照搬、片段束搜索拼接与严格互斥 MILP 的收益差、点积恒等式与 8 项物理残差）；② 常规/压力独立样本外精度与精度–延迟帕累托扫描（验证 `V_env ≤ V_beam ≤ V_MILP` 双侧夹逼与下界违例 = 0）；③ 年度 NPV 同价格路径配对财务桥（配对 NPV 增益、P5、CVaR95 与日均 EFC 寿命校核）。电价形态扰动全部为**合成演示参数** |

```bash
# 1. 快速演示（默认约 15–20 秒，写出 4 个 CSV + 1 个 Excel 到 outputs/fragment_beam_demo）
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py

# 2. 完整冻结基准档（与 README 图 49/50、docs/fragment_beam_benchmark.json 参数完全一致，不写 docs）
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --out-dir outputs/fragment_beam_full

# 3. 维护者重新生成仓库冻结基准 JSON 与图 49/50 PNG（需已安装 Playwright + Chromium）
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png

# 4. CLI 在第 17 个子命令基础上显式开启束搜索精调（默认关闭时 CLI 原 7 个输出文件与 5-sheet Excel 完全不变）
PYTHONPATH=src python -m bess_arbitrage adaptive-reopt --beam-recompose --beam-npv-samples 10000 --output-dir outputs/adaptive_beam
```

### 因果非预见双结算与信息价值审计示例：`demo_causal_market.py`

```bash
# 秒级读取冻结基准（docs/causal_market_benchmark.json）并导出策略表、价值桥与核验 JSON
PYTHONPATH=src python examples/demo_causal_market.py

# 小档实时重算（默认 3 路径 × 5 天，约 20–40 秒；全部数字现场计算，非写死）
PYTHONPATH=src python examples/demo_causal_market.py --mode quick --output outputs/causal_quick

# 正式基准全量复算（8 路径 × 14 天 + 3 档尖峰阶梯，约 90 秒）
PYTHONPATH=src python examples/demo_causal_market.py --mode full --output outputs/causal_full
```

价格序列全部为合成演示数据（非电力交易中心实录出清价），结果仅用于方法验证，模型指标以实际运行为准。

### 统计显著性与在线因果 RLS 消融复现脚本

```bash
PYTHONPATH=src python scripts/run_causal_robustness_study.py
```
约 38 秒真实运行，先精确重放冻结基准 8 路径（日均收益误差 < 1e-9 元），再输出块 Bootstrap 置信区间、精确符号检验与在线 RLS 消融至 `docs/causal_robustness_study.json`（全部为合成演示数据）。

## 本轮增量：需量盾与 MFR 交割保全示例（demo_demand_and_mfr.py）

无需设置 `PYTHONPATH`，在仓库根目录直接运行：

```bash
python examples/demo_demand_and_mfr.py
python examples/demo_demand_and_mfr.py --out-dir outputs/demo_demand_mfr
```

演示内容包括：峰值锁死单步手算规则核验、三类典型负荷模板 × 4 模式月度电费对账（含纯套利抬峰反噬与锁死感知需量盾效果）、MFR `enabled=False` 与原生 `deliver_safe` 严格零漂移等价性验证；指定 `--out-dir` 时额外导出 CSV 与多 Sheet Excel。

## 增量示例：中长期合约—现货联合 CVaR 投标优化

- `demo_contract_coopt.py`：直接 `python examples/demo_contract_coopt.py` 运行（约 2 秒，离线），基于国网山东官方月均价剖面（叠加显式标注的半合成实时与履约扰动），对比纯现货 w=0、拍脑袋锁 50% 充电合约与联合 CVaR MILP 内生寻优在独立盲测集上的均值/波动/CVaR，全部经 `settle_three_layer` 同源结算对账。
