# 更新日志（Changelog）

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的格式约定。

## [0.6.0] - 2026-12-27（增量强化：月度最大需量电费盾、MFR 交割保全与 N=192 独立盲测）

<!-- CHANGELOG_INCREMENTAL_DM_MFR -->

### 新增核心模块（后向兼容：版本号 `0.6.0`、CLI 子命令 17 个、Streamlit 顶层 Tab 11 个、`rp_subview_radio` 4 个选项全部保持不变）
- `src/bess_arbitrage/demand_shield.py`（月度最大需量电费盾）：
  - 按需量计费的基本电费与发改价格〔2023〕526 号 `260 kWh/kVA` 九折规则完全复用 `billing.py`（`BillingParams` 与 `_demand_basic_charge_kw`），超合同核定需量分段倍率与按容量计费（削峰边际基本电费恒为 0）分支完整支持；
  - 提出**峰值锁死感知控制律**：当历史已结算最大需量超过目标上限 `target_cap_kw`（加容差 1.0 kW）时判定峰值锁死，立即停止追加削峰放电以避免电量空耗，同时坚持**免费充电包络**（充电绝不把关口推过 `max(历史峰值, 目标上限)`）；未锁死时允许追加削峰压平关口，并实施净功率互斥分解、防逆流与 `project_step_feasible` 物理投影；
  - 内置 4 模式（无储能、纯套利、盲目削峰、锁死感知盾）三典型负荷模板对比仿真，输出账单恒等式残差与节省桥残差对账字段。
- `src/bess_arbitrage/mfr_governor.py`（MFR 最小必要预放电交割保全调节器）：
  - 针对日前充电簇因前夜负电价惜售导致 SOC 顶格、充电欠交割在 CfD 下反向结算巨亏的病理，只基于未来日前计划充电累计内部能量峰值 `M_up` 计算安全起始电量上界，超出死区（默认 2 kWh）时按剩余到达步数均匀摊销最小预放电目标，且受日放电配额（扣除剩余日前承诺放电）与 SOC 下限硬保护；
  - `MFRConfig(enabled=False)` 与原生 `run_snap_guard_rollout(strategy="deliver_safe")` 日收益与充放电轨迹**实测最大差严格为 `0.0`**；提供 `non_anticipation_mfr_check` 非预见篡改审计。
- `src/bess_arbitrage/demand_mfr_charts.py` 与 `incremental_docs.py`：图 68–70 Plotly 同源绘制函数与 README 增量章节/标记表（`DS_*`、`BG_*`）纯函数生成器（刻意避开 36 个 `AUTO_*` 表计数断言），正文盲测结论数字由冻结 JSON 动态格式化。

### 4 倍样本独立盲测（`scripts/run_blind_study_v2.py` → `docs/blind_study_v2.json`，`is_smoke_run=False`）
- 全新种子区间 `910000..910191`（N=192 路径 × 28 天，与开发集 `710000..710015` 和上一轮盲测集 `830000..830047` 零重叠），8x/12x 双档，5 策略同路径同种子配对，Bootstrap 5,000 次 CI，并行池退出后单进程干净墙钟实测，非预见审计 `all_exact_zero=True`。
- **核心科学结论**：上一轮 N=48 中 Boost 相对 PARB-SNAP 均值差 CI 跨 0 的现象在大样本下进一步明确——8x 档 `+5.22` 元/日（95% CI `[-4.18, +14.57]`，p=0.2712 跨 0）；12x 档 `-29.39` 元/日（95% CI `[-49.23, -9.35]`，p=0.0041 显著为负），证明 Boost 的账面高均值依赖放大的左尾风险。
- **MFR 实证定位（低保费左尾保险）**：干预仅占约 1.92%–1.99% 小时，日均收益让渡仅 1.87（8x）与 3.87（12x）元/日（约 0.22%–0.43%），换来 12x 档 b5% 尾部均值从 `176.96` 提升至 `262.64` 元/日、合并最差单日从 `-2,125.75` 收窄至 `-1,716.14` 元、亏损率从 `1.02%` 降至 `0.80%`；干净墙钟仅增加约 2.06%。

### 界面、示例与测试
- 新增 `src/bess_arbitrage/webapp_demand_mfr.py`：挂载于「前沿市场与风控」内层独立 expander（内部仅 `st.radio`），支持参数实时调节、默认 526 口径与冻结 JSON 严格一致、导出 UTF-8 BOM CSV 与 openpyxl 多 Sheet Excel；默认 526 未勾选时初始展示与 README 表逐分一致。
- 新增 `examples/demo_demand_and_mfr.py`（支持直接运行与 `--out-dir` 导出）、`scripts/export_demand_mfr_charts.py`、`scripts/capture_demand_mfr_screenshot.py`（Playwright 真实浏览器截图图 71，嵌入图 68–71 共 4 张新图，全库 PNG 增至 71 张）。
- 新增 `tests/test_demand_and_mfr.py`（18 项）与 `tests/test_incremental_docs_and_charts.py`（4 项），全仓测试文件从 42 个增至 **44 个**；包根导出符号从 157 个增至 **168 个**。全量 pytest 实测 **44 个测试文件、590 项全部通过（0 失败，总墙钟 1215.48 s）**，全新隔离 venv `pip install -r requirements.txt` 与 Streamlit HTTP 200 终验 `all_ok=True`（脱敏证据见 `docs/incremental_test_report.json`）。


## [0.6.0] - 2026-12-26（同版本极限强化：精确闭式 CVaR 报价引擎与 DELIVER-Guard 多层防御盲测）

### 新增核心模块（后向兼容，版本号保持 `0.6.0`，不改 `SimulationConfig` 指纹与既有 CLI 17 子命令）
- `src/bess_arbitrage/closed_form_cvar.py`：提出并严格证明**6 折点凸分段线性精确解定理**（折点仅来自公共费用项 `H(q)`，闭区间凸函数极小点必在端点或折点取得），实现零迭代精确全局最优解。提供 `solve_scalar_cvar_closed`（直接 `(K,S)` 成本矩阵精确排序求非整数尾部权重的经验 CVaR）、`solve_batch_cvar_closed`（独立场景批量矩阵）、`solve_portfolio_cvar_closed`（共享现货价格场景组合广播加速）三大闭式接口，以及标准 Rockafellar–Uryasev 线性规划精确参考解 `solve_scalar_cvar_lp`（SciPy HiGHS）与目标分解纯函数 `evaluate_cvar_objective` 等；全部接口注册至包根 `__all__`。
  - **冻结精度审计（`docs/closed_form_cvar_benchmark.json`，`is_smoke_run=False`）**：500 题随机参数闭式 vs HiGHS LP 对拍最大目标误差 `2.187e-12` 元、最大决策误差 `1.137e-13` kWh、凸性不等式最大违背量 `3.638e-12` 元（纯浮点机器精度）。
  - **冻结吞吐基准（严格区分全量零外推与抽样外推）**：独立场景批量矩阵全部 B 题 LP 逐一实跑零外推加速 **765.4×–1,386.9×**；共享现货场景组合在 `B=1,024, S=1,024` 下 1,024 题 LP 全量实跑耗时 `29.325 s` vs 闭式 `0.187 ms`（中位数），实测加速 **`156,711.4×`**（约 15.67 万倍）；`B=1,024, S=256` 全量零外推实测加速 `22,077.5×`。`B > 1,024` 的 256 题抽样外推等效行在 JSON、图表与 README 中均以独立颜色与文字显式标注，绝不混同零外推实测。
- `src/bess_arbitrage/snap_guard.py`（DELIVER-Guard）：针对现货双结算下“跨日 SOC 可交割陷阱”（前一日非日前时段深负电价贪补贴提前囤电导致电池满容、次日无法承接日前充电合约而在负电价现货市场倒贴平仓并触发超额罚款）提出两层事前+事中因果防御：
  - **第一层：日前可交割走廊安全盾**（`compute_corridor_delta_e_bounds` / `apply_corridor_to_power`）：仅用已公布日前计划内部净能量前缀和构造充要安全走廊 `[E_lo_safe, E_hi_safe]`，通过非对称 `max(0, ...)` 单侧夹紧禁止越界继续净充/放电，但绝不强迫在负电价时贱卖放电或在尖峰时高价买电，并附加日放电配额保护。
  - **第二层：库存市值调整 NAV Alpha 熔断与追赶收敛**（`compute_nav_alpha`）：同步维护纯被动影子电池，用 `(R_act - R_pass) + (E_act - E_pass)/η_d·P_RT` 消除早盘购电现金流误杀；超阈值锁存熔断后在日前均价 `±0.05` 元容忍带内平滑追赶库存缺口。
  - **两档冻结预设**：`deliver_safe`（稳健护盾）与 `deliver_boost`（增益增强），超参数仅在样本内开发种子 `710000..710015`（N=16）选定并硬编码冻结，在启动正式盲测前冻结进 `_PRESETS`。
- `src/bess_arbitrage/frozen_report_tables.py` 与 `snap_guard_charts.py`：README 新增闭式与盲测表格的唯一纯函数生成器（由 `pytest` 读取冻结 JSON 逐字符锁定），以及图 63–66 绘制函数（图 64 分色区分零外推与外推、图 65/66 散点与分位点坐标经单测断言与 JSON 逐值一致）。

### 独立样本外盲测研究与非预见审计
- 新增 `scripts/run_snap_guard_study.py`：样本内开发集复核（N=16）与独立样本外盲测（种子 `830000..830047`，从未参与调参/机理探索，1x/4x/8x 三档正式盲测 + 12x 超极端外推压力档，每档 N=48、每路径 28 天）严格同批同种子配对；6 策略（4 基线直接复用 `run_robust_policy_study.py` 同源逻辑 + 2 新预设）配对 bootstrap（3,000 次）95% CI 与配对 t 检验；含 6 个切点的非预见篡改严格 `0.0 kWh` 断言，以及并行 worker 全部退出后由单主进程独占顺序实测的干净 `decision_wall_s` 专项。结果原样冻结于 `docs/snap_guard_benchmark.json`（README 第 10 节表格全部由该 JSON 同源生成并逐字符核验）。

### 测试、示例与界面扩展
- 新增 `tests/test_closed_form_cvar.py`、`tests/test_snap_guard.py`、`tests/test_snap_guard_webapp_and_charts.py` 三个测试文件（全仓测试文件增至 **42 个**），覆盖手算对账、5000 随机点支配验证、三方 LP 一致性（公开 LP、基准脚本 LP、闭式）、走廊数学不变量随机检验、物理与现金流对账、非预见严格零变化、图表与 JSON 数值一致性、README 新表格逐字符对账、AppTest 新子视图按钮闭环与示例脚本子进程实跑。
- 新增 `examples/demo_snap_guard.py`（只含 `.py` 不改 `examples/` JSON 集合）：含手算例题、50 题随机对拍、`710009` 最差单日逐小时现金流对账解剖与实时配对闭环。
- Streamlit 第 10 页 PARB 专区 `rp_subview_radio` 追加第 4 个选项「🛡️ 闭式CVaR与DELIVER-Guard」（新模块 `webapp_snap_guard.py`，内部用 `st.radio` 而非 `st.tabs`，全站顶层 `st.tabs` 仍为 **11** 个、CLI 子命令仍为 **17** 个、`examples/*.json` 集合保持不变、原 36 个 `AUTO_*` 自动表区块零改动）。新增图 63–67（4 张引擎图 + 图 67 真实浏览器实点按钮拼接截图），仓库 PNG 总数由 **62 增至 67 张**；`docs/methodology.md` 新增第 18 章。

## [0.6.0] - 2026-12-26（PARB-SNAP 高波动风控与山东 2026.10 五段电价深度强化）

### 新增核心模块
- `src/bess_arbitrage/cvar_robust_mpc.py`：研发双结算偏差成本口径（`deviation`）与旧毛电量口径（`gross_rt`）对照开关，揭示 CVaR 风险口径非平移错位；提出 SNAP（共享非预见等价计划）消除两阶段分支追索幻觉，叠加 PARB 被动锚定日风险预算（大 M 安全阀 + 每次 LP 后 SOC/CVaR 独立重算硬断言）；支持 8 类策略声明式统一封装与 N 路径零外推逐路径精确累加吞吐研究。
- `src/bess_arbitrage/sd_tou_policy.py`：接入 2026-10-01 起山东五段分时电价（鲁发改价格函〔2026〕68号）四季时段映射、年度时段小时上限合规核验、逐日 LP 最优充放电与解析折旧门槛 `c_deg = p_dis - p_ch/(η_c·η_d)` 13 档阶梯退出精算（双电价口径分离）。
- `src/bess_arbitrage/robust_policy_charts.py` 与 `webapp_robust_policy.py`：新增图 59–61 绘制函数与 Streamlit 高波动 PARB 实验台/山东五段精算台专区。

### 测试与文档
- 新增 `tests/test_cvar_robust_mpc.py` 与 `tests/test_sd_tou_policy.py` 两个测试文件，全仓测试文件增至 39 个；新增图 59–62（含真实浏览器截图）与 `examples/demo_robust_policy.py`；README 新增第 9 节，方法论新增第 17 章。

## [0.6.0] - 2026-12-26

本版本聚焦储能投资与交易中最硬核的三道计算瓶颈——**大规模蒙特卡洛情景推演吞吐、极端肥尾不利共振度量、现货投标的尾部风险优化**，新增三大独立核心模块（`fast_ensemble.py`、`copula_t_tail.py`、`cvar_bidding.py`）。**延续不改 `SimulationConfig` 任何字段与指纹的架构原则**（`__version__` 升至 `0.6.0`，`requirements.txt` 仍为原 7 个运行依赖；MILP 继续走 SciPy `scipy.optimize.milp` 内置 HiGHS 求解器，无新增第三方依赖）。同时本版本坚持“不忽悠”原则，把业界常被混为一谈的“万倍性能/精度”拆成**同模型同指标墙钟吞吐加速、尾部样本数严格算术倍数、CVaR 统计标准误收敛**三个互相独立的可复算口径。

### 深度强化增量（同版本后向兼容扩展，版本号保持 `0.6.0`）

- **第二轮极限强化：片段重组束搜索精调引擎（`beam_recompose.py`）与纯包络双层协同**：在保持原自适应包络接口与默认行为逐字不变的前提下，新增 `BeamDayResult` / `FragmentBeamRecomposer` / `run_fragment_beam_analysis` 并注册至包根 `__all__`。
  - **机制创新与定理保证**：将 \(K=28\) 个物理可行精选支柱按时间切为 \(B\) 块（默认甜点 \(B=8\)，即 3 小时/块），在线用“离线片段常数预计算 + 外广播平移（零 `cumsum`）+ SOC 均匀网格分桶状态合并束搜索（默认 128 桶 × 每桶 k=1）+ 跨块 SOC/日直流预算/末态闭合硬过滤 + 纯包络显式点积严格保底”拼接跨支柱局部片段。块内片段直接截自单一极点，**天然严格互斥、无功率越限、无需事后消去**；在线**零 LP/MILP 求解器调用**。严格证明并逐样本实测双侧夹逼 \(0 \le V_{\mathrm{env}}(p) \le V_{\mathrm{beam}}(p) \le V_{\mathrm{MILP}}(p)\)。
  - **两个被真实实验证伪方向的公开披露**：Top-M 凸包内点插值受线性规划顶点最优性约束收益上限（实测 8 档参数常规缺口仅从 `3.1078%` 微降至 `3.0683%`）；覆盖目标离线 1-swap 交换精炼出现训练目标微升（`+0.026%–0.092%`）但独立样本外缺口反升（`3.1078% → 3.3160%`）的过拟合现象。二者均不采用，机理与数据完整写入 `docs/methodology.md` 第 14 章。
  - **冻结基准实测（全量自包含于 `docs/fragment_beam_benchmark.json`）**：常规独立测试集（200 样本，MILP 金标准）平均缺口 **`3.1078% → 1.2006%`**、中位缺口 **`1.2228% → 0.1033%`**；压力独立测试集（200 样本）平均缺口 **`4.2725% → 1.6707%`**。默认档单代表日在线耗时 `0.6663 ms`（较 MILP `13.2656 ms` 实测加速 **`19.91×`**），下界违例 **`0`**、低于纯包络 **`0`**、物理最大残差 **`2.84e-13`**。年度 10,000 合成情景同路径配对下 NPV 均值 `125.93` 万 → `131.39` 万元（净增 **`++5.46` 万元**，胜出占比 **`100.00%`**），CVaR95 尾部均值同步提升 `++4.89` 万元，日均 EFC 为 `1.6445`（低于纯包络 `1.6463`，无额外寿命透支）。
  - **CLI、界面与导出的零回归集成**：CLI 第 17 子命令 `adaptive-reopt` 新增可选开关 `--beam-recompose`（及 `--beam-n-blocks`、`--beam-n-buckets`、`--beam-k-per-bucket`、`--beam-npv-samples`、`--beam-skip-npv`），**默认关闭时原 7 个文件与 5-sheet Excel 完全不变**；开启时额外输出独立的束搜索 CSV、`adaptive_beam_recompose_report.xlsx` 与 JSON。Streamlit 第 11 页底部新增**独立**子面板「片段重组束搜索精调引擎」（按钮 `v6_beam_run_btn`、会话键 `v6_beam_done`），`collect_v060_export_tables` 仅在 `v6_beam_done` 显式存在且匹配时附加 3 张 `v6束搜索*` 表，不影响原 `v6_env_done` 导出键集合。
  - **图表、示例与测试扩容**：新增图 49（`49_fragment_beam_frontier.png`）、图 50（`50_fragment_beam_npv_value.png`）与网页真实运行截图图 51（`51_streamlit_fragment_beam.png`），PNG 总数由 `48` 扩至 **`51` 张**；新增示例 `examples/demo_fragment_beam_recompose.py`（支持快档、`--full` 冻结基准、`--update-docs` 与 `--render-png`）；新增 `tests/test_beam_recompose.py`，测试套件由 `34` 文件 `433` 项扩至 **`35` 文件 `467` 项**，36 个 `AUTO_*` README 自动表区块保持零改动。

- **新增自适应重调度策略包络引擎（`adaptive_envelope.py`）**：`PricePerturbationConfig` / `DayLPModel`（含 `solve_lp`、`solve_milp_exact` 严格 0-1 互斥 MILP 金标准、`verify_policy` 八项物理残差核验）/ `PolicyEnvelope`（预分配缓冲矩阵乘 `P @ W^T`）/ `AdaptiveReoptEngine` / `run_adaptive_envelope_analysis` / `run_tiered_solvency_screening`。
  - **解决问题**：克服 v0.6 `fast_ensemble` 固定首年充放电轨迹在电价**形态剧变**（峰谷价差压缩/午间光伏深谷加深/峰段平移/尖峰冲击）下的失真（实测固定轨迹相对 MILP 真值 MAPE 常规 `42.28%`、压力 `59.84%`）；在线自适应重排采用离线极点挖掘 + 子模 L1 归一化覆盖贪心精选（离线覆盖目标具 `(1-1/e)` 组合近似保证，精选支柱默认 K=28 含全零闲置保底策略）。
  - **保守下界定理与对账金标准升级**：包络收益严格是物理可行互斥 MILP 全局最优的下界（`0 ≤ V_env ≤ V_MILP`），样本外下界违例 0 次、物理最大违例 `2.84e-13`。实测揭示原版 `solve_lp` 因防同时充放微正则与事后消去在强负电价极端曲线（23h -0.5 元/kWh）下返回次优近似（`384.09` 元 vs 严格 MILP `477.92` 元），故统一以无正则 `solve_milp_exact` 为对账金标准并保留 LP 列对照。
  - **真实同粒度吞吐基准**：以“预建稀疏约束矩阵、仅换目标向量的 HiGHS LP 单日求解”为同粒度公平基线（单情景 4 代表日 `16.997 ms`），百万情景包络纯矩阵重排墙钟 `0.9304 s` vs LP 串行外推 `4.7215 h`，实测加速比 **`18,269.66×`**（网页实时环境实测约 15,000×–15,700×，精度与财务指标完全一致；墙钟随负载波动如实披露）。
  - **财务桥接与双层保本认证**：`_ReoptFinancialBridge` 采用首年毛收益比归一化 + 辅助电费按平均电价倍率独立缩放（中性点 NPV 与 `FastEnsembleEngine` 差精确 `0.0` 元）；实测 10 万年度合成情景下重排 NPV 均值 `125.86` 万元 vs 固定轨迹 `28.62` 万元（灵活性增益 **`+97.23` 万元**），含 Jensen 凸性红利机理披露；充分保本认证实现免 LP 放行 `99.95%`、临界 LP 精算救回 `60.0%` 真保本情景且误保本 `0` 次。
- **CLI 扩展至 17 个子命令**：新增 `adaptive-reopt`（`--group-mode`、`--k-keep`、`--n-train`、`--n-samples`、`--n-test-per-group`、`--n-scen-throughput`、`--n-lp-reps`、`--seed` 等可调，非法参数返回退出码 2），导出 5 个 UTF-8-SIG CSV、多 Sheet Excel（`adaptive_envelope_report.xlsx`）与摘要 JSON（`adaptive_envelope_summary.json`）。
- **Streamlit 第 11 页扩展专区与导出合并**：`webapp_v060.py` 在 `tabs[10]` 底部新增默认收起的「自适应 LP 重调度策略包络引擎」专区（按钮触发，绝不打开偷跑；不改 `len(at.tabs)==11` 与 `VIEW_OPTIONS` 三项约束），提供 KPI 卡、下界与风险图、明细表及 CSV/Excel 下载，并在 `collect_v060_export_tables` 中按 `config_json` 匹配只读合并 `v6包络*` 三张表。图表函数 `adaptive_envelope_benchmark_figure` / `adaptive_envelope_flexibility_figure`（图 46、47）显式内置 `height=1080` 保证网页窄列宽不挤压重叠；网页图 46 第④面板以 Violin+箱体+离群点图展示右偏长尾缺口。
- **图表、示例与测试扩容**：新增引擎图 46、47（离线独占 CPU 冻结基准出图）与真实浏览器网页运行截图 48，仓库 PNG 总数 **`45 → 48` 张（29 张引擎结果图 + 19 张真实浏览器截图）**；新增 `examples/demo_adaptive_envelope.py`（快速档与 `--full` 百万吞吐档）；测试套件由 **`33` 文件 `407` 项扩至 `34` 文件 `433` 项**（新增 `tests/test_adaptive_envelope.py` 25 项核心与 CLI/AppTest 集成测试，`test_invariants_v030.py` 动态子命令参数化增加 1 项至 28 项）；36 个 `AUTO_*` README 自动表区块零改动逐字一致。

### 新增（Added）
- **模块 21：百万级全指标向量化极速推演引擎（`fast_ensemble.py`）**：`EnsembleFactorBounds` / `FastEnsembleEngine` / `FastEnsembleResult` / `evaluate_reference_scalar` / `compare_engine_to_reference` / `run_throughput_benchmark`。
  - 固定首年最优物理充放电轨迹（`load.enabled=False` 口径），8 个财务/电价/投资不确定因子（`price_level_mult, capex_mult, annual_om_rate, om_escalation_rate, discount_rate, residual_value_rate, revenue_share, tariff_escalation_rate`）做 LHS 或 IID 抽样；
  - 推导出原版 `evaluate_financials` 中电价/CAPEX/运维/分成/残值/电价增长率的精确线性缩放与部分运行年 `frac` 比例恒等式（含非整数时点折现 `time_years`），一次性向量化计算全部 **10 项核心财务指标**（CAPEX、NPV、IRR、静/动态回收期、PI、首年毛收益、首年净现金流、累计净现金流、IRR 低于折现率指示）；
  - IRR 求解器：常规现金流采用向量化 Newton–割线混合迭代（4 轮主迭代 + 残差自适应子集压缩精修），非传统多次变号现金流采用与原版 `finance.irr` 相同的 340 点贴现因子网格首变号区间 + 52 轮二分，仅未收敛子集回退 SciPy `brentq`；
  - 内置与原版标量函数逐情景对账工具与多规模墙钟吞吐基准（严格区分“同模型同指标加速”与“相对重跑物理 LP 的不同工作量比”）。
- **模块 22：Student-t 肥尾 Copula 尾部共振与 CVaR 统计分辨率扩容（`copula_t_tail.py`）**：`build_correlation_from_loadings` / `theoretical_tail_dependence` / `theoretical_kendall_tau` / `sample_copula_uniforms` / `adverse_uniforms_to_factors` / `run_copula_tail_analysis` / `run_cvar_resolution_study`。
  - 采用 $R = aa^\top + \operatorname{diag}(1-a_i^2)$ 构造严格正定相关矩阵（$a_i \in [0,1]$ 保证正定性解析成立）；高斯与多元 Student-t（ν = 10、4、2.5）共享载荷 $a$、同一相关矩阵 $R$ 与同一组标准正态底层流（CRN 共同随机数），经 Cholesky 着色与多元 $t$ 卡方混合后逐列做**精确中点分层秩重排**，边际分位样本多重集严格等于 $(i+0.5)/N$（边际最大偏差 `0.0`）；
  - 利用椭圆分布族 Kendall $\tau = \frac{2}{\pi}\arcsin(\rho)$ 与自由度 $\nu$ 无关的性质，实现“同 Kendall $\tau$、同边际、唯一变量是尾部厚度 $\nu$”的严格受控实验；对比理论渐近上尾依赖系数 $\lambda_\infty(\rho,\nu) = 2\,t_{\nu+1}\!\left(-\sqrt{\frac{(\nu+1)(1-\rho)}{1+\rho}}\right)$ 与由 `scipy.stats.multivariate_t.cdf` 计算的高精度**有限 $q$ 精确条件概率** $C(q,q)/q$，并给出二项抽样置信带 $z = |p_{\text{emp}}-p_{\text{theo}}|/\sqrt{p(1-p)/(Nq)}$ 检验；
  - CVaR 尾部扩容收敛实验：在 Student-t ($\nu=4$) 肥尾不利结构下对比 $N=96$（$k=5$）至 $N=1{,}000{,}000$（$k=50{,}000$）共 7 档规模，默认全网格统一 $R=40$ 次独立重复估计实测标准误 $\mathrm{SE}$ 与 90% 区间，量化小样本尾部截断偏差与 $\sqrt{k}$ 统计标度律。
- **模块 23：Mean-CVaR 两阶段随机 MILP 现货投标与样本外回测（`cvar_bidding.py`）**：`CVarBiddingParams` / `CVarBiddingResult` / `generate_spot_price_scenarios` / `build_da_static_plan` / `compute_ru_cvar_loss` / `evaluate_plan_oos` / `run_cvar_bidding_analysis`。
  - 第一阶段申报日前充放电量 $c^{\text{DA}}_t, d^{\text{DA}}_t \ge 0$（0-1 二进制互斥 $u_t+v_t\le 1$），计划内部电量 $q^{\text{DA}}_t = c^{\text{DA}}_t - d^{\text{DA}}_t$（注意工程符号约定：申报放电为正时 $q^{\text{DA}}=d^{\text{DA}}-c^{\text{DA}}$ 与净放电曲线一致，全文与代码统一以放电为正、充电为负标注），免考偏差用 $q^{\text{DA}} = d^{\text{DA}}_{\text{pos}} + c^{\text{DA}}_{\text{pos}}$ 非负拆分做严格精确线性化（无需给绝对值引入松弛近似）；
  - 目标函数为 $(1-w)\,\mathbb{E}[\text{Profit}] + w\,\text{CVaR}_{\text{tail}}$（即最大化期望收益与尾部平均收益的加权组合，$w\in[0,1]$ 越大越厌恶尾部风险），CVaR 用 Rockafellar–Uryasev 辅助阈值变量 $\zeta$ 与场景超额变量 $z_s \ge \zeta - \Pi_s,\ z_s \ge 0$ 线性化；
  - 物理约束包含 SOC 递推、初始与期末储电下限（`enforce_end_soc_floor_e_init` 防期末掏空短视行为）、PCS 额定功率上限、日充放预算与 0-1 互斥；
  - 所有样本内/样本外指标均把 MILP 输出的物理轨迹送入 `spot_mpc._settle_one_strategy` 做统一三层账户精确后结算（不直接采信 MILP 目标值），并内置整数尾部样本数 $k$ 下 RU 连续值与离散升序最差 $k$ 均值恒等校验、三层账户结算恒等残差校验与样本外（独立随机种子流）回测。
- **服务层与快照核验（`v060_service.py`）**：`run_v060_module` 统一入口、`default_v060_options` 默认参数单一事实源、`v060_excel_tables` 与 `V060_CSV_FILENAMES` 映射、`build_v060_snapshot` / `replay_v060_snapshot` 快照重放。设计两级核验策略：
  - `strict_hash`（`ensemble` / `tcopula`）：配置 `fingerprint()` + 关键标量容差比对 + 所有结果 DataFrame 规范化 SHA-256 逐位比对（自包含 options 中关闭墙钟吞吐基准开关，确保跨机器重放确定）；
  - `milp_invariants`（`cvar_bid`）：MILP 在 `mip_rel_gap` 容差带内可能存在等价最优解，跨机器/求解器版本整表哈希不保证逐位一致，因此采用“合理容差标量比对（rel_tol 5e-3, abs_tol 5.0）+ 配置指纹 + 物理与财务不变量现场重算”（充放互斥 $\le 10^{-6}$、PCS 功率上限、日前计划内部电量非负、三层账户结算残差 $\le 10^{-6}$、RU 与离散 $k$ 均值差等）。
- **CLI 扩容至 16 个子命令**：新增 `ensemble`、`tcopula`、`cvar-bid` 三个子命令，支持丰富参数覆盖（样本数、种子、抽样方法、电价/造价边界或 `--bounds-json` 全 8 因子区间、`--benchmark` 吞吐基准、载荷向量、阈值序列、`--resolution-grid`、场景数、$\alpha$、波动率、尖峰强度、偏差考核、MIP 间隙与时间上限等），落盘全套 CSV/JSON/`report.xlsx`/`report.md`/`v060_snapshot.json`/离线交互 HTML 图与基准 `config.json`/`metrics.json`/`manifest.json`；`verify` 在未传 `--config` 且目录存在 `v060_snapshot.json` 时自动进入 v0.6 快照核验（通过返回 0，指标/表格哈希/配置篡改返回 3，缺 `config.json` 或快照损坏返回 1，`load.enabled=True` 跑 `ensemble` 返回 2）。
- **Streamlit 第 11 标签页「⚡ v0.6 极速推演与CVaR」（`webapp_v060.py`）**：横向单选切换 3 个子面板；向量引擎面板秒级自动运行并显示 10 项对账 PASS 卡；肥尾 Copula 面板支持快算档自动呈现与“百万样本 10,000× 全网格扩容（统一 R=40）”按钮升级；随机投标 MILP 面板纯按钮触发（绝不打开偷跑），提供快算 3 权重与标准 5 权重切换；每个子面板均提供多 Sheet Excel、UTF-8-SIG CSV、参数与指标 JSON、离线交互 HTML 报告下载；主导出页只读缓存合并 `v6` 前缀中文 Sheet。
- **图表、README 自动表与截图**：新增 `fast_ensemble_dashboard_figure`、`tcopula_tail_figure`、`cvar_bidding_frontier_figure` 三个 Plotly 四联图（图 40–42），真实浏览器截图 43–45；`export_readme_charts.py` 新增 `build_v060_figures()` 与 `--only 40,41,42` 分支（全部引擎图 24→27 张）；README 自动表由 **30 个扩充至 36 个**（全部零墙钟、固定种子确定性），PNG 总数由 39 张扩至 **45 张**（27 引擎图 + 18 真实截图）。

### 修复与方法学严谨性强化（Fixed / Hardened）
- **非整数运行年 `frac` 缩放顺序审计**：向量化引擎在推导末年只运行部分年份（$0 < \text{frac} < 1$）的现金流缩放时，明确先对完整年毛收益乘电价缩放因子再乘运行比例 $\text{frac}$（业主分成与残值按原版 `evaluate_financials` 顺序作用于缩放后金额、运维按 $\text{frac}$ 折算），杜绝漏乘 $\text{frac}$ 导致非整数运行年数万元级 NPV 偏差；以非整数运行年专项单测锁定（NPV 差 $<10^{-4}$ 元、IRR 差 $<10^{-8}$）。
- **CVaR 扩容实验统一重复次数 R=40**：早期小样本用大 R、百万样本用极小 R（如 R=4）会因标准差估计本身自由度不足而严重低估大样本 SE、虚报“SE 缩小倍数”。v0.6 定稿将 `run_cvar_resolution_study` 与默认 options / CLI 默认参数统一为 **全网格 R=40 次独立重复**，如实报告实测 SE 压缩倍数（72.03 倍，与 $\sqrt{10^4}=100$ 标度律一致），并揭示 $k=5$ 小样本 CVaR 均值相对百万样本真值虚高约 2.60 万元的系统性截断偏差。
- **投标计划曲线完整性**：`hourly_plan_df` 补入静态日前基线（`da_static`）的逐时申报与计划 SOC 行，使前沿图中所有方案（含基线）的申报曲线均可直接同源绘制。

### 深度审计修复（Post-Review Audit，版本号保持 0.6.0 向后兼容）
  - **Post-Review 收官增补（真实指标终验后同步）**：
    - 修正 README 百万样本实测段的硬件环境描述为沙箱实测值（`os.sched_getaffinity` 可用核心数 `4`、cgroup 内存上限 `8 GiB = 8,589,934,592` 字节，非早期草稿估计的 2 vCPU / 4 GiB），峰值 RSS `416.7 MB` 约占内存上限 `5.2%`；补充真实执行的独立种子 `seed=20261226` 全部 100 个 LHS 样本原版重算对账（10 项指标全部 PASS，最大 NPV 误差 `1.16×10⁻⁹` 元、IRR 误差 `3.41×10⁻¹¹`）。
    - 新增“抽样期望 `92.46 万` vs 基准确定性 `111.91 万`”三步精确对账（README 模块 21 非 AUTO 区、`methodology.md` 12.2.1）：基准点引擎误差 `6.98×10⁻¹⁰` 元、区间中心偏移 `-216,118.85` 元、Jensen 曲率效应 `+21,703.83` 元，合计 `-194,415.02` 元闭合残差 `0.0`。
    - 图表底部几何分层重构：`charts.py` 新增 `_polish_v6_footer`，图 40/41/42 图例短名映射与底部注记居中/自动折行分层，图 42 前沿 y 轴上下余量扩展消除基线星标注释裁底；网页第 11 页三处强制压高移除、来源注记精简；截图脚本视口最大高度提至 `2800` 避免底部截断；6 张图 40–45 PNG 全部重新生成并目视验收通过。
    - 全量 **407 项测试覆盖核验 407/407 PASSED（0 失败/遗漏）**：终验期间云沙箱发生基础设施整机重启导致首次单进程连续长跑中断（此前 214 项 PASSED），随后采用逐测试 fsync 落盘的 406 项原生 pytest 分片执行（净执行时长合计 `969.695 s`）与 36 表 AST 原语句 164 步无损断点冷算（累计 `522.575 s`）+ 原测试逐字符断言核验（`test_readme_consistency.py` 5 项全过），如实披露执行方式。`ruff check src tests scripts examples` 输出 `All checks passed!`。
    - 干净 venv 双方式隔离终验：`venv_a` 仅装 `requirements.txt` 后 `streamlit run app.py` 自举启动 HTTP 200 无 Traceback；`venv_b` 装 `-e .` 后 16 个子命令 `--help` 全 rc=0，`run` 导出 14 文件与 README 完全一致、`verify` PASS，README 7 行关键 stdout 逐字一致，退出码契约（0/1/2/3）实测吻合；`demo_v060_modules.py --with-resolution` 实跑 rc=0（139.18 s，18 个导出文件），尾部样本比精确 10,000×、SE 缩小 72.03 倍，所有物理与对账检查通过。

- **修正界面文案公式**：第 11 页模块 23 中尾部样本计数说明由误写的 `k=max(1, round(α·S))` 更正为代码真实公式 `k = max(1, ceil(α·S - 1e-12))`（对应 `CVarBiddingParams.tail_count_k`），补充连续 RU-CVaR 与离散整数 k 简单均值在非整数 αS 时的口径差异说明；统一日前变量单位为“时段电量（kWh）”，净功率换算注明 `c/Δt`。
- **模块 21 百万滑块补齐**：第 11 页向量引擎样本数滑块上限由 500,000 提升至 **1,000,000**（此前标题宣传“百万级”但网页最多只能拉到 50 万），内部按 `chunk_size` 分块控制内存峰值，默认仍为 50,000 秒级自动呈现。
- **修正方法文档与实现的变量/符号对齐**：`methodology.md` 12.5.2–12.5.4、README 方法 23 原先按“额外引入 $q^{\text{DA},+}, q^{\text{DA},-}$ 变量 + 最大化收益 ξ 形式”描述；经逐行核对 `_solve_two_stage_cvar_milp` 源码，更正为真实实现——复用已有互斥非负变量恒等式 $|q^{\text{DA}}| = d^{\text{DA}} + c^{\text{DA}}$、最小化损失 `(1-w)E[L] + w·CVaR_loss` 目标、$\nu_s$（`u_cvar_base+s`）非负下界、$\zeta\in[-10^7,10^7]$ 数值宽界、一阶段 `e_DA` 末端严格闭合与充电附加费 $f$ 的双结算收益线性映射，并补全源码互斥注释变量名消歧（纯注释）。
- **补齐非整数 α 实测关系**：新增 `summarize_profit_vector`（`srt[:k]` 离散均值）与 `compute_ru_cvar_loss`（连续 RU 精确断点枚举）在整数/非整数 $\alpha S$ 下的实测对照结论与文档说明。
- **图表与界面同步精修**：重绘图 40、41 PNG（采用与代码一致的图高、底部来源注记分层与图 41 短标题排版，图 40 保留同源墙钟实测吞吐数据）及重截网页第 11 页截图 43、44、45（精确裁底至 Plotly 图底 +20px、修正图高避免标题右端截断与图例截半行）。
- **README 结构信息同步至 v0.6.0**：目录树更新至 16 CLI 子命令、11 顶层标签页、45 张 PNG（27 引擎图 + 18 截图）与全部新增源码/示例文件；测试矩阵补齐全部 33 个测试文件并新增“用例数”列（由 `pytest --collect-only -q` 实测生成，合计 407 项）。

## [0.5.0] - 2026-12-26

本版本把工具从“固定分时电价下的自投自用测算 + 投委会单项目决策”推进到 **电力现货市场实战、银行项目融资风控、全生命周期资产管理与高阶相关尾部风险** 前沿战场。新增五大独立核心模块（`spot_mpc.py`、`revenue_stacking.py`、`debt_sculpting.py`、`augmentation.py`、`copula_risk.py`），**延续不改 `SimulationConfig` 指纹的模块化架构**——五个模块各自定义独立的 frozen dataclass 参数对象，通过组合原生引擎公开原语（`simulate_year_dispatch`、`simulate_project`、`run_physical_simulation`、`evaluate_financials`、`compute_financing_report`、`_LossCarryforwardPool`）完成真实物理与财务重算；运行依赖仍为 `requirements.txt` 原 7 个包（MILP 使用 SciPy 自带的 `scipy.optimize.milp` HiGHS 接口，无需安装第三方求解器）。

### 新增（Added）
- **现货双结算与滚动 MPC（`spot_mpc.py`）**：`SpotSettlementParams` / `SpotTradingResult` / `make_demo_spot_prices` / `run_spot_trading_analysis`；中长期 CfD + 日前 + 实时偏差三层账户 + 对称免考带宽考核；静态日前、滚动 MPC（窗口 `horizon_hours=6`、每 `reopt_hours=1` 重解、`known_rt_hours=1` 已知实时价、末端储电机会价值）与完美预见上界三策略对比。
- **多市场收益叠加（`revenue_stacking.py`）**：`StackingParams` / `StackingResult` / `run_revenue_stacking_analysis`；峰谷套利与 DR 联合 MILP，支持 `subsidy_only` 与 `price_plus_subsidy`、DR 功率承诺、最低完成度与缺额罚款、SOC 预留、`max_dr_days`、`fixed_dr_days`；18 次二分求解非光滑盈亏平衡补贴 $s^*$，内建非强制参与下 $V_{\text{stack}} \ge V_{\text{base}}$ 支配断言。
- **DSCR 偿债塑形（`debt_sculpting.py`）**：`SculptingParams` / `DebtSculptingResult` / `simulate_debt_schedule` / `run_debt_sculpting_analysis`；按 `CFADS / target_dscr` 预算反推还本，复用原生 `_LossCarryforwardPool` 实现单遍 O(T) 精确结税（零不动点迭代）；同本金三还款方式对比、各自 50 次二分最大可贷本金 `L_max`（含 `ltv_cap_ratio` 与宽限期 ICR 约束）与原生 `compute_financing_report` 逐元平价校验。
- **电芯增容寻优（`augmentation.py`）**：`AugmentationParams` / `AugmentationResult` / `effective_capacity_curve` / `run_augmentation_analysis`；新旧电池簇加性并联 SOH 模型（PCS 功率不变），对起始年 × 比例网格逐年全 LP 重算；解析闭式计算增容报价盈亏平衡点 `c_aug*`（零额外 LP 仿真）。
- **高斯 Copula 尾部风险量化（`copula_risk.py`）**：`CopulaRiskParams` / `CopulaRiskResult` / `build_correlation_matrix` / `sample_copula_factors` / `theoretical_spearman_from_gaussian` / `run_copula_risk_analysis`；Cholesky 着色 + 分层均匀分位点秩重排严格保持边际样本多重集不变，CRN 公共随机数受控实验；预设 `independent` 与 `adverse_tail`（$R = aa^\top + \operatorname{diag}(1-a_i^2)$ 严格正定）并支持自定义矩阵 Cholesky 正定性校验；全样本真实重跑 NPV/IRR，输出 P5、VaR（相对均值/相对零）、CVaR（$k = \max(1, \lceil \alpha N \rceil)$）及最差尾部样本因子偏离归因表。
- **包级公开 API 与服务层（`v050_service.py`）**：17+ 个 v0.5 符号统一从 `bess_arbitrage` 顶层导出（`__version__` 升至 `0.5.0`，`pyproject.toml` 同步）；提供 `run_v050_module` 统一调度、`default_v050_options` 默认参数单一事实源（与 CLI 默认值逐字段一致）、`v050_excel_tables` 中文 Sheet 导出、以及与经典 `manifest.json` 并行的 **`v050_snapshot.json` 快照构建与精确重放核验**（配置 SHA-256 + 标量容差 + DataFrame 规范化 SHA-256）。
- **CLI 扩容至 13 个子命令**：新增 `spot`、`stacking`、`sculpting`、`augmentation`、`copula` 五个子命令，导出完整 CSV 明细、多 Sheet `report.xlsx`、Markdown 报告、离线交互 HTML 图、`config.json`/`metrics.json` 与 `v050_snapshot.json`；`verify` 命令在未显式指定 `--config` 且目录存在 `v050_snapshot.json` 时自动切换为 v0.5 快照重放核验，篡改标量、篡改表格哈希或修改 `config.json` 均返回退出码 **3**，缺失/损坏快照返回退出码 **1**；附加摘要 CSV 统一固定命名 `{module}_kv_summary.csv`（幂等覆盖）。
- **Streamlit 第 10 标签页「🛰️ 前沿市场与风控」（`webapp_v050.py`）**：内部横向单选切换 5 个子面板（现货、收益叠加、DSCR 塑形、增容、Copula），重计算模块由按钮显式触发并经 `@st.cache_data` 参数指纹缓存；自定义相关矩阵非正定时给出友好中文 `st.error`；导出页只读 session_state 缓存合并已运行模块的中文 Sheet（绝不偷跑重型 LP）。
- **图表、README 与示例**：新增 5 个统一中文风格 Plotly 图函数（`spot_mpc_strategy_figure`、`revenue_stacking_figure`、`debt_sculpting_figure`、`augmentation_figure`、`copula_tail_risk_figure`），渲染图 30–34 与真实界面截图 35–39；README 自动表由 24 个扩充至 **30 个**，PNG 总数由 29 张扩至 **39 张**（24 张引擎图 + 15 张真实浏览器截图）；新增 `examples/demo_v050_modules.py` 可执行示例；`export_readme_charts.py` 新增 `--only` 过滤与 `build_v050_figures()` 独立构建入口。
- **测试加固**：新增 5 个核心模块单元测试文件与 `tests/test_v050_integration.py` 集成测试文件（`tests/test_*.py` 达 **31 个**）；`--help` 冒烟回归测试升级为从 `build_parser()` **动态发现全部 13 个子命令**（防后续新增子命令漏测裸 `%` 崩溃）。

### 修复（Fixed）—— 发布前深度对抗审计成果
- **现货模型物理漏洞根治（LP → MILP）**：审计中发现默认非理想效率（`RTE=0.88`）下，旧纯 LP + 微惩罚模型在电池临近满充边界时发生**同时充电 500 kWh 与放电 106.09 kWh** 的非物理空转——模型利用充放电热损耗在 SOC 不越上限的前提下虚增净充电流量以缩小相对日前申报的偏差罚款，微惩罚权重不足以抵消该收益。已将三策略统一求解器升级为带 0-1 二进制状态变量的 MILP 硬互斥（`mip_rel_gap=1e-9`），默认算例最大单时段同时充放精确为 `0.0`，新增默认效率回归测试防退化。
- **同时充放指标键名口径修正**：原 `summary["max_simultaneous_cd_kwh"]` 误存“全窗口重叠电量之和”，现修正为所有策略中**单时段最大重叠量**（名实相符），并新增 `max_strategy_total_simultaneous_kwh` 保存总重叠口径最大值。
- **测试盲区补齐**：`TestCliHelpSmokeRegression` 原先硬编码 9 个旧子命令导致 5 个新子命令 `--help` 未被覆盖，现改为动态发现所有子命令并实测全部退出码为 0。

## [0.4.0] - 2026-12-25

本版本从「把账算准」推进到「投委会配置与银行风控决策」：新增五大独立核心模块（PCS 功率独立计价二维寻优、EMC 双主体合同、VAT 留抵与贷款宽限期、LHS 风险量化与压力测试、月度浮动基数与节假日深谷日历）。**全部 5 个模块仅通过组合原生引擎公开原语（`run_physical_simulation` + `run_project_from_physical`、`compute_monthly_bill`、`compute_financing_report`）工作，不改动 `TariffRule` / `SimulationConfig` / `FinancialParams` 任何字段，也不改动 `financing.py` 原逻辑**——旧 `SimulationConfig` 配置指纹与已有 16 张 README 自动表零回归，运行依赖仍为 `requirements.txt` 原 7 个包。

### 新增（Added）
- **PCS 功率独立计价与容量×功率二维全 LP 寻优（`advanced_sizing.py`）**：
  - `PowerCapexParams` / `anchor_power_capex_to_config` / `TwoDimensionalSizingResult` / `scan_capacity_power_grid`：CAPEX 拆分为电池（元/Wh）× 容量（kWh）+ PCS（元/W）× 功率（kW）+ 固定场站投资（元）；锚定函数反解电池单价使参考点总投资与主配置严格一致（演示预设锚点 105.00 万元精确对应电池 0.79 元/Wh、PCS 0.22 元/W、固定 15.00 万元）。
  - 每个候选同时用 `run_physical_simulation` 真实求解物理 LP，再用 `run_project_from_physical` 分别评估 PCS 分离造价与纯线性造价两套财务口径；输出 CAPEX–NPV 非支配 Pareto 前沿、最优配置迁移标记与错配机会成本（演示完整 4×4 网格实测纯线性最优 `(2000,1000)` 映射真实 PCS 成本损失 `59,205.27` 元 NPV）。
- **EMC 合同能源管理三模式双主体现金流（`emc.py`）**：
  - `EMCContractParams`（内嵌 `BillingParams`）/ `EMCAnalysisResult` / `compute_emc_analysis` / `compute_emc_investor_financing` / `compare_emc_contracts` / `default_emc_contract_suite`：支持折扣电价（`discount_price`，可选需量节省独享或共享）、收益分成（`revenue_share`）、固定租金（`fixed_rent`）三种合同模式。
  - 分配蛋糕取电表侧 `compute_monthly_bill` 未乘 `revenue_share` 的真实账单节省，避免双重分成折减；满足 `业主净收益 + 投资方经营现金流 = 账单节省 - 辅助用电 - 运维` 严格守恒；固定租金下收益不足租金时如实出现负结算款穿透。业主零额外投入且收益为正时 IRR 明确返回 `None`（不伪造无穷大）；`compute_emc_investor_financing` 把投资方现金流接入原生融资引擎输出资本金 IRR/NPV 与最小 DSCR。
- **增值税留抵滚动抵扣、附加税费与贷款宽限期（`tax_vat.py`）**：
  - `VATTaxParams` / `VATTaxReport` / `compute_vat_tax_report` / `compare_vat_and_grace_scenarios`：支持含税/不含税设备投资拆分（默认 13% 设备进项税率下 105 万含税价对应留抵池 `120,796.46` 元）、按不含税原值计提折旧、电度销项/购电与运维进项、附加税费（默认 12% 仅按实缴 VAT 计征并所得税前扣除）、贷款利息进项不抵扣；可选末年剩余留抵退回。
  - 贷款宽限期 `grace_period_years`（`0 <= g < N_d`）支持等额本息与等额本金重摊；输出税务明细表、还本付息明细表与现金-权责双口径会计大恒等式（含留抵净变动项，实测残差 `< 1e-9` 元）。`VAT开关=False 且宽限期=0` 时与主引擎原生 `compute_financing_report` 严格一致。
- **拉丁超立方风险量化与复合压力测试（`uncertainty.py`）**：
  - `RiskBounds` / `UncertaintyAnalysisResult` / `run_uncertainty_analysis`：对价差倍数、年循环预算倍数、造价系数、折现率偏移四个因子做分层 LHS 抽样；每个样本真实重跑全年 LP 与 SOH 寿命演化（按配置参数哈希去重物理情景，多进程 `ProcessPoolExecutor` 并行加速），输出 IRR/NPV/回收期/最小 DSCR 的分位数、均值、标准差、亏损/门槛不达标/低 DSCR 概率、NPV 超越概率 S 曲线、SRC 与 Spearman 对照表及 `R²` 拟合优度，内置 5 组复合压力情景。
- **月度浮动基数与官方节假日深谷日历（`market_calendar.py`）**：
  - `MONTHLY_BASE_COLUMNS` / `parse_monthly_base_price_table` / `monthly_base_price_csv_template` / `parse_monthly_floats_text` / `parse_holiday_groups_text` / `plan_official_holiday_deep_valley` / `run_monthly_policy_calendar_simulation` / `replay_market_calendar_simulation`：支持 12 个月 $B_m/C_m$ 浮点序列或含中文列名 CSV 导入；价格按 `round(B_m * k_type + C_m, 6)` 展开（常数口径与原生 `build_price_series` 最大差 `0.0` 元/kWh）。
  - 官方节假日深谷最小干预覆盖：江苏 `js_2024_574` 在春节/五一/国庆指定日期 `11:00–15:00` 执行系数 `0.3348`；浙江 `zj_2026_112` **严格只对每组放假日期前三天** `09:00–15:00` 执行系数 `0.2`，其余日期列入跳过审计表且原分时价格一分不动；山东/广东无独立节假日深谷条款时传入节假日请求显式抛出中文 `ValueError` 防误配。支持计划停产日期保安负荷系数调整；全量快照带 SHA-256 输入指纹，支持精确重放。
- **Streamlit 第 9 大标签页「🧭 进阶决策实验室」（`webapp_v040.py`）**：
  - 顶层标签页由 8 个增至 **9 个**；第 9 页通过横向单选切换 5 个子面板（二维寻优、EMC 合同、VAT 宽限期、风险压力测试、月度基数与节假日历）。重计算面板采用按钮显式触发 + `@st.cache_data` 缓存与参数快照校验；展示层对 `None`/`NaN` 统一显示「—」并清理浮点列混入字符串导致的 Arrow 序列化警告。
  - 导出页「下载 Excel」并入实时 v0.4 扩展表（VAT 2 表 + 负荷开启时 EMC 3 表，运行过二维/风险/日历后亦自动并入对应汇总与明细表），「下载离线 HTML 报告」同步附上 v0.4 精选摘要表。
- **CLI 升级为 8 个子命令并扩展既有子命令**：
  - 新增第 8 子命令 `risk`：导出抽样明细、分位数、因子相关性、压力测试、JSON 汇总、多 Sheet `report.xlsx`、自包含离线 `risk_dashboard.html` 和基准 `config.json`/`metrics.json`（可直接 `verify`）。
  - `sizing` 新增 `--powers`、`--pcs-unit-cost`、`--fixed-station-wan`、`--no-anchor-power-cost` 参数，进入容量×功率二维寻优模式。
  - `policies` 新增 `--monthly-base-csv`、`--holiday-csv`、`--holiday-text`、`--shutdown-dates`、`--shutdown-factor`、`--shutdown-load-preset` 参数，进入月度基数与节假日历模式，导出 `calendar_snapshot.json` 与 `calendar_base_config.json`。
  - `verify` 原生支持日历快照目录（检测 `calendar_snapshot.json` 后自动走快照重放核验并比对日历输入指纹），篡改指标仍返回退出码 3；帮助文案 `--help` 全 8 组子命令退出码 0。

### 测试与文档（Testing & Documentation）
- 新增 6 个测试文件：5 个核心模块单元测试文件（合计 80 个核心单测）+ 1 个跨模块集成测试文件 `test_v040_integration.py`（覆盖公开 API、5 张新图、Excel/HTML 导出、文本解析器、三条 CLI 子进程端到端与 `verify` 篡改拦截、山东防误配退出码、第 9 页 AppTest 轻量切换）；同步更新顶层标签页数、`--help` 子命令列表与自动表数量断言。具体全量 pytest 实测条数与耗时以 README「测试与质量保障」记录为准。
- README 自动表由 16 个扩展为 **24 个**（新增二维寻优、EMC 四合同、EMC 融资、VAT 四情景、风险分位数、压力测试、月度 A/B/C 归因、节假日覆盖审计），全部由 `readme_tables.py` 实时计算并经 `test_readme_consistency.py` 逐字比对；新增第 22–26 共 5 张引擎 PNG 与第 27–29 共 3 张真实浏览器界面截图（合计 **29 张 PNG**：19 张引擎图 + 10 张截图）。
- `docs/methodology.md` 增补 v0.4 数学推导与恒等式证明，`docs/ROADMAP.md` 更新已交付勾选项。

---

## [0.3.0] - 2026-12-25

本版本围绕「账单口径对账、融资与企业所得税、官方分时政策溯源、电芯寿命机理、离线交互交付」五大方向做核心深化，新增功能全部只使用标准库与 `requirements.txt` 原有 7 个依赖（未新增任何第三方依赖），保持核心计算模块与 Streamlit 界面完全分离。

### 新增（Added）
- **月度电费账单与基本电费比选（`billing.py`）**：
  - `BillingParams` / `compute_monthly_bill`：基于 `keep_hourly=True` 且 `load.enabled=True` 的逐时结果，逐月计算配储前后电度电费、关口上网收入（`max(-net_kw,0)` 与上网电价）、基本电费与总账单；月最大需量取关口正向最大功率 `max(net_kw, 0)`，与引擎口径一致。
  - 支持按最大需量计费与按变压器容量计费两种模式；按需量模式支持合同核定需量分段加价（超合同部分按 `excess_demand_multiplier` 倍数计费）与可配置需量电价折扣规则（默认阈值 260 kWh/(kVA·月)、折扣系数 0.9，参考发改价格〔2023〕526 号，默认关闭）。
  - 设计 **14 行「账单节省 → 引擎毛收益 → 业主分成 → 项目净现金流」对账桥** `reconciliation_df`，显式列出电度口径桥接项（库存电量价值调整 `soc_settlement_yuan`）与基本电费口径桥接项（合同分段 / 260 折扣与调度层简化目标差），并通过 `bridge_row6_vs_engine_yuan` 等 3 项残差指标验证闭合。
  - `compare_basic_charge_modes`：按需量与按容量两种计费方式**各自重新运行 LP 最优调度**后再比账单（按容量时调度层基本电费增量固定，需量电价目标系数置 0 做纯电量优化），输出两种模式配储前后电费与最优推荐。
- **投融资杠杆与企业所得税模型（`financing.py`）**：
  - `FinancingParams` / `compute_financing_report`：支持等额本息与等额本金（`REPAYMENT_METHODS`），末年或最后运行年强制结清剩余本金保证零尾差；支持 0–90% 贷款比例、0–30% 年利率。
  - 直线折旧按可折旧基数 `CAPEX × (1 − residual_value_rate)` 计提，按 `operating_fraction` 折算并在最后运行年补提尾差，保证累计折旧等于可折旧基数、期末账面净值等于残值收入。
  - 独立双口径 FIFO 亏损弥补池 `_LossCarryforwardPool`（全投资口径用 EBIT = 税前经营现金流 − 折旧；股东口径用 EBIT − 利息，体现利息税盾），支持 0–50 年弥补期（默认 5 年）与过期未弥补亏损作废统计；支持所得税免征 `tax_free_years` + 减半 `tax_half_years`（附 `with_three_free_three_half()` 三免三减半快捷构造）。
  - 输出全投资税后现金流（FCFF，期初 `-CAPEX`）与资本金现金流（期初 `-自筹出资`）各自的 IRR、NPV（资本金折现率默认取主模型折现率，可用 `equity_discount_rate` 覆盖）、静/动态回收期、还本付息与折旧明细 `schedule_df`、`CFADS = 税前经营现金流 − 股东口径所得税`（分子不含处置残值）及最小/平均 DSCR、DSCR < 1 与 < 1.2 年数，并核验股东累计净现金流会计大恒等式（残差为 0）。
- **官方分时电价政策比例库（`policy_tariffs.py`）**：
  - 收录 4 个省级发改委现行公开分时电价政策（均附真实文号、执行日期、适用范围说明与政府官网原文链接）：
    - 山东省：鲁发改价格函〔2026〕68 号（2026-10-01 起，key `sd_2026_68`）
    - 浙江省：浙发改价格〔2026〕112 号（2026-07-01 起，key `zj_2026_112`）
    - 广东省（不含深圳）：粤发改价格〔2021〕331 号（2021-10-01 起，key `gd_2021_331`）
    - 江苏省：苏发改价格发〔2024〕574 号（2024-07-01 起，key `js_2024_574`，半点时段边界需 30 分钟步长）
  - `OfficialPolicy` 包含浮动系数 `ratios`、月份分组时段表 `segments`、政策说明 `scope_note` 与已知简化 `simplifications_note`；`build_policy_rules` 按 `P_t = round(B·k_type(t) + C, 6)` 展开全年分时规则，`build_price_series` 直接返回含电价与时段类型的 DataFrame；`build_policy_type_grid` 返回带 `slot_minutes` 时间步长的完整时段标签网格，全年小时严格 8760 小时覆盖。
  - `policy_to_config` 将官方政策载入现有配置（自动对齐 `dispatch.interval_minutes` 为该政策 `slot_minutes`、保留电池/负荷/财务参数），并强制保持 `tariff_is_official = False`、写入文号与基数说明——因为浮动基数 B 与固定分量 C 默认是演示值，避免误导为官方当月完整购电价。
- **雨流循环计数与寿命损伤评估（`degradation_life.py`）**：
  - 实现 ASTM E1049 四点雨流计数法 `rainflow_extract_cycles` 与反转点提取 `extract_reversals`（含起始锚点，闭合守恒关系为 `(N_rev - 1) / 2 = Σcount`），支持平台停留与跳变序列；输出每个半/整循环的幅值、均值、计数（0.5 或 1.0 量子化）、DOD（`min(1, range/100)`）、指定循环寿命与 Miner 损伤，提供 DOD 10 等分分箱统计 `dod_bins_df`。
  - 采用幂律寿命曲线 `N(DOD) = N_ref · DOD^(-k)`（`ref_cycle_life` 与 `dod_exponent` 可调），输出年 Miner 累计损伤 `D`、按首年速率线性外推的寿命参考年数 `1/D`，以及 DOD 加权等效循环次数；`analyze_project_year_life` 支持任意运行年 SOC 序列与主引擎 EFC 交叉对账。寿命模块为独立事后评估，不回写主引擎逐年 `annual_degradation_rate`。
- **自包含离线交互 HTML 报告（`html_report.py`）与扩展摘要/导出（`analytics_summary.py`）**：
  - `build_html_report` / `write_html_report` 生成单文件离线报告（首张图内嵌 `plotly.js`，其余图共享同一运行库，不依赖外网 CDN），包含核心指标卡、主现金流与策略对比图、账单对比与对账桥、资本金 J 曲线与投融资摘要、雨流 DOD 寿命图、完整免责声明与参数溯源，支持 HTML 内表格横向滚动与 `@media print` 浏览器打印/另存为 PDF，表格文本经过 HTML 转义。
  - `analytics_summary.py` 统一提供融资摘要中文表、政策比例关系表与总览对比表（缺失深谷系数为纯数值 `NaN` 以便 CSV/Excel 导出为空白，网页展示层映射为「—」）、雨流寿命摘要和扩展导出字典。
- **导出与报告集成**：
  - Excel 报告由 13 个 Sheet 扩展为最多 **19 个 Sheet**：新增 `投融资摘要`、`还本付息与税务明细`、`月度电费账单对比`、`账单现金流对账桥`、`雨流循环DOD分箱`、`雨流循环明细`（未启用负荷时自动省略 2 个账单 Sheet，保留其余扩展 Sheet）。
  - 无负荷配置 CLI `run` 导出 **14 个文件**（新增 `report.html`、`financing_summary.csv`、`financing_schedule.csv`、`rainflow_dod_bins.csv`、`rainflow_cycles_detail.csv`），启用负荷场景额外导出 `monthly_bill_year_1.csv`、`bill_reconciliation.csv` 等，共 **17 个文件**。
- **Streamlit 网页端升级为 8 大标签页 + 侧边栏官方政策模板折叠面板**：
  - 新增第 8 页「💳 账单·投融资·寿命」，通过单选控件切换 4 个子面板：`🏦 投融资杠杆与税务`（贷款/税务/折旧/折现参数滑块与三免三减半预设按钮、3 口径指标对比表、资本金 J 曲线、还本付息与 DSCR 表）、`💳 月度账单与计费比选`（计费模式、变压器容量、容量电价、合同核定需量与超量倍数、260 折扣开关、一键运行两种计费模式各自 LP 比选、对账桥与月度图）、`🔋 雨流循环寿命`（N_ref 与幂指数 k 调节、雨流 DOD 分箱图与循环明细）、`🏛️ 官方政策比例库`（4 省官方系数对比表、原文链接、当前政策系数明细与一键载入当前测算按钮）。
  - 侧边栏新增「🏛️ 官方分时电价政策模板（4 省现行）」折叠面板：选择省份、设浮动基数 B 与固定分量 C，一键载入时段比例并自动对齐时间步长。
  - 「📤 导出与复现」页新增「下载离线交互分析报告（HTML）」按钮，Excel 下载自动包含全部扩展 Sheet。
- **CLI 升级为 7 个子命令**：新增 `policies`（无参列出 4 省紧凑总览并支持 `-o/--output PATH` 导出完整 17 列 CSV；指定 `--key {sd_2026_68,zj_2026_112,gd_2021_331,js_2024_574}` 打印政策详情、来源链接与比例表，加 `--base-price`、`--fixed-price`、`--strategy`、`--run --output-dir` 可直接完整测算）；`run` 与 `policies --run` 新增 `--loan-ratio`、`--loan-rate`、`--loan-term`、`--loan-method`、`--income-tax-rate`、`--tax-free-years`、`--tax-half-years`、`--depreciation-years`、`--dod-exponent` 参数；`verify` 在发现输出目录含扩展文件时同步核验扩展投融资与寿命摘要一致性（30 项主指标核验保持 PASS 标准）。
- **测试与质量保障**：
  - 新增 7 个测试文件：`test_billing_financing.py`、`test_policy_tariffs.py`、`test_degradation_life.py`、`test_html_report.py`、`test_v030_integration.py`（含第 8 页四子面板与侧边栏政策载入的 AppTest 端到端测试）、`test_invariants_v030.py`（固定随机种子的随机参数空间性质测试与 8 组 `--help` 回归测试），并扩充原有测试。
  - README 自动表由 9 个扩展为 **16 个**（新增 4 省政策总览、4 省 LP 横评、14 行账单对账桥、计费方式比选、投融资税务三口径、雨流寿命 k 对比、需量负收益反事实权衡证明），全部由 `readme_tables.py` 实时计算并经 pytest 逐字符比对。
  - 引擎 PNG 由 9 张扩展为 **14 张**（新增 14 月度账单、15 资本金 J 曲线、16 雨流寿命、17 冬夏两月 × 4 省时段矩阵、18 四省 LP 对比），真实浏览器截图由 4 张扩展为 **7 张**（新增 19 投融资页、20 账单页、21 政策库页）。

### 修复（Fixed）
- **CLI `argparse` 帮助信息裸 `%` 格式化崩溃**：`--loan-rate` 等新增 `help` 文本含 `4.5%）` 未转义为 `%%`，导致 `run --help`、`policies --help` 直接抛 `ValueError: unsupported format character`；已统一转义并新增全部 8 组 `--help` 退出码为 0 的参数化回归测试。
- **对账桥第 12 行文案硬编码「首年」**：非首年（如 `year=2`）或寿命截断部分运行年下文案误导，改为 `第 {year} 运行年项目净现金流（与引擎对账）`，并在口径说明列明确完整代表年账单按 `operating_fraction` 折算到引擎本年口径的机制；实测 `frac = 0.5808` 部分运行年下 5 项桥接残差均为 0。
- **雨流寿命数值健壮性**：对非有限（`NaN`/`inf`）输入显式抛出 `ValueError`，避免非数值静默传播到 DOD 分箱与寿命外推；明确 `extract_reversals` 含起始锚点的口径约定并写入守恒测试。
- **Streamlit 政策总览表显示与画布截图适配**：原 17 列宽表左半屏拥挤且广东无深谷系数在 DataGrid 中把 `NaN` 渲染成英文 `None`；网页展示改为 11 个紧凑列并将缺失深谷系数映射为中文可读「—」（导出文件保持数值列 `NaN`/空白），缩短比例关系说明文本防止单元格裁切；月度账单图标题改用两行 `<br>` 换行避免窄列右端截断。
- **引擎政策图标签与来源注记重叠/裁切**：17 号图初版未展示代表性最强的山东 1 月深谷，重构为 1 月/7 月代表日 × 4 省 2×4 矩阵并显式调整底部图例与来源注记坐标防止越界裁切；18 号图斜角双行标签与底部来源注记重叠，改为单行短标签并调大底部边距。

### 测试与文档（Tests & Docs）
- 全量 `pytest` 真实通过 **`230` 项**（0 failed；具体运行耗时与依赖版本以 README「测试与自测报告」区块实测记录为准），`ruff check .` 全绿（规则 `E, F, I, W, UP, B`）。
- 数学方法论补充 `docs/methodology.md` 第 9 章（五大模块完整公式与推导）并更新第 7 章已知边界；补充相关工程 Bug 复盘分析并同步更新 `docs/ROADMAP.md`。

---

## [0.2.0] - 2026-12-25

> 本次升级将工具从“纯分时电价峰谷套利”推进到“企业负荷、防逆流、余电上网、两部制需量与现货负电价联合优化”，并重点修复了 v0.1.0 模型进入这些新场景后暴露出的同时充放后处理失真与上网单调性问题。内置电价与负荷模板仍全部为演示数据，所有示例指标均以实际运行为准。

### 新增（Added）
- **企业负荷曲线模型（`load_profile.py` / `LoadConfig`）**：
  - 3 套演示典型负荷模板：`daytime_factory`（日间单班工厂）、`continuous_24h`（连续 24h 生产）、`commercial_evening`（商业综合体晚高峰）。
  - 支持 3 种来源 `preset` / `typical` / `annual`：典型工作日/周末 24 点编辑器、典型日 CSV 导入导出（`小时,工作日负荷(kW),周末负荷(kW)`）、全年 CSV（`时间,负荷(kW)`）严格长度校验导入；一键生成确定性演示全年负荷 `build_demo_annual_hourly`（支持 15/30/60 分钟步长与闰年 8784 点）。
  - 关口最大购电功率上限 `max_grid_import_kw`（对应变压器容量/关口约束）。
- **防逆流与余电上网拆分**：自用放电不超过实时负荷；可选允许余电上网并按固定上网电价 `feed_in_tariff_yuan_per_kwh` 结算；内置**自用优先上网保护**（仅在购电价 ≥ 上网电价时段开放上网变量上界），规则策略同步该放电上限保护。
- **两部制需量电费协同优化**：扩展 LP 引入各自然月最大净需量辅助变量 `M_m` 并将需量电价 `demand_charge_price_yuan_per_kw_month` 纳入目标函数；输出首年及逐年需量节省 `demand_savings_yuan`、总毛收益 `total_gross_benefit_yuan`，提供月度需量对账表 `build_monthly_demand_table`（与年度汇总严格相等）。
- **现货午间负电价预设**：新增 `spot_negative_price` 预设（午间深谷 `-0.08` 元/kWh），支持负电价时段充电补贴计算与负电价下跨窗口充放全局寻优。
- **容量 × 放电时长配比寻优（`sizing.py`）**：候选容量 × 时长笛卡尔网格逐组克隆参数完整仿真（功率 `P = E/T`），自动标注基准并提取 NPV 最优与 IRR 最优，支持并行计算；CLI 新增 `sizing` 子命令与界面「负荷与容量寻优」页可视化。
- **4 个一键组合场景（`scenarios.py` 唯一真源）**：日间工厂防逆流与需量协同、现货午间负电价深谷充电、商业综合体自用与余电上网、大容量余电上网拆分演示。网页侧边栏按钮、导出的 `examples/demo_*.json` 与 `expected_summary.json` 完全同源；新增 `examples/load_typical_24h_template.csv` 与 `examples/load_annual_2025_demo.csv`。
- **可复现核验增强（`export.py` / `cli.py`）**：新增复现 ZIP 包导出（含配置、指标、manifest 哈希与复算说明）、CLI `verify` 子命令支持按 `manifest.json` 重算并逐项核验 30 项指标误差与配置指纹；界面「导出与复算说明」标签页支持上传历史结果在线复算核验。
- **Streamlit 界面升级至 7 个标签页**：新增「🏭 负荷与容量寻优」标签页；「⚡ 充放电与关口曲线」页在开启负荷时展示关口净负荷 KPI 与自用/上网拆分三联图及月度最大需量对账；新增 4 个图表函数（负荷-净负荷-自用/上网图、月度需量图、寻优双面板图及适配现货负电价的曲线展示）。
- **物理与财务解耦仿真（`simulation.py`）**：拆分 `run_physical_simulation` → `PhysicalRun` → `run_project_from_physical` 与全量 `simulate_project`；`physical_cache_key` 采用 7 字段纯财务白名单剔除法安全复用物理仿真结果。

### 变更（Changed）
- **LP 防同时充放机制升级（替换 v0.1.0 的“依赖正电价 + 事后砍电量”模式）**：新增 `_anti_simul_penalty(price, eta_c, eta_d)` 吞吐微正则，目标函数含非负惩罚 `pen_total = max(0, obj_penalty) + pi_anti`（仅作用于 LP 目标引导，不进现金流结算）。数学上保证正、零、负电价下原始 LP 最优解均无同时充放；保留 `_eliminate_simultaneous` 作为求解器浮点残差的防御性兜底。修复后全部内置预设 `simultaneous_intervals_solver_raw` 为 `0`。
- **LP 结算不再二次启发式拆分自用/上网**：`_finalize_result` 新增 `ds_direct / de_direct` 参数，LP 路径直接使用 LP 最优解的 `ds`、`de` 计算自用与上网收入（`_split_discharge_for_revenue` 仅用于规则策略），保证 LP 解与结算收益严格一致。
- CLI 子命令扩展为 6 个（新增 `sizing`、`verify`），`run` 输出新增 `manifest.json`；`sizing` 终端表格优化为整数千分位容量、百分比 IRR 显示；`__init__.py` 与 `pyproject.toml` 版本号同步至 `0.2.0`。

### 修复（Fixed）
- **修复上网电价提高而总收益反而下降的 LP 后处理失真 Bug**：原扩展 LP 允许同一小时 `c_t > 0` 与 `de_t > 0` 同时为正（谷段买电转手按更高上网价卖出），再经 `_eliminate_simultaneous` 砍量与启发式重拆自用/上网后严重偏离 LP 最优收益（实测上网价 0.30→0.45 时总毛收益从 31.52 万异常跌至 28.65 万）。修复后满足 LP 允许上网最优收益相对严格防逆流单调不减，并有专门测试锁死。
- **修复现货负电价下 LP 大量同时充放刷补贴问题**：原预设测试出现 475 个同时充放原始时段，靠事后砍电量扭曲调度；微正则修复后原始解零同时充放。
- **修复 `build_demo_annual_hourly` 在 pandas 2.2 下崩溃问题**：`DatetimeIndex.dayofweek` 返回 `np.ndarray` 无 `.to_numpy()` 方法，统一改为 `np.asarray` 转换并覆盖闰年/多步长测试。
- **修复 `physical_cache_key` 纯财务字段置 0 导致配置反序列化校验报错与缓存键污染问题**：改为从 `financial` 字典 `pop` 删除白名单 7 字段（缺失字段走 dataclass 合法默认值），严格保留需量电价、电价年递增率与磨损成本在缓存键中。

### 测试与文档（Tests & Docs）
- 新增 `tests/test_lp_export_invariants.py`（LP 原始解零同时充放、防对倒微正则解析端点上界数值验证、多档上网电价单调性与自用/上网守恒、非平凡上网门槛）、`tests/test_scenarios_and_csv.py`（全年负荷生成兼容性与组合场景/CSV 一致性），扩充 `tests/test_load_demand.py`（手算 2 防逆流闭式 6716/8030/1314 元对账与缓存白名单测试）及 `tests/test_webapp_apptest.py`（4 个组合按钮与容量寻优端到端点击断言）。
- README 自动核验表扩展至 **9 个区块**（新增 4 组合场景、需量电价档位对照、上网拆分对照、手算算例 2 对账、容量寻优结果），统一由 `readme_tables.compute_auto_tables()` 实时生成并由 `test_readme_consistency.py` 逐字符比对；结果图扩展至 9 张引擎 PNG + 4 张真实 Streamlit 运行截图。
- 全量测试共 `137` 项通过，`ruff check .` 全部通过。

## [0.1.0] - 2026-12-25

### 新增（Added）
- 首个开源版本：工商业储能峰谷套利测算完整核心闭环。
- 电价模型：支持跨午夜时段、`24:00`/`00:00` 午夜结束写法、月份过滤（`all` / `1,2,12` / `6-9`）、星期过滤（`all` / `workday` / `weekend` / `1-5`）；支持 `15 / 30 / 60` 分钟时间步长；全年时间戳无空缺、无重叠严格校验，报错提供缺失数、首个冲突时刻与命中规则序号。
- 双调度策略：
  - `lp`：基于 SciPy HiGHS 的全年稀疏线性规划，含日循环预算、功率上限、SOC 上下限与年度首尾 SOC 闭合约束，求解后无损消除同时充放电。
  - `rule`：基于时段标签（谷充、峰/尖峰放）+ 前瞻/历史参考价差门槛 + 日预算规则，并对年末 SOC 偏差做谷段参考电价库存结算。
- 多年模型：SOH 按 `(1-d)^(y-1)` 衰减修正可用容量，支持最低 SOH 退役阈值、额定循环寿命部分年份截断与非整数折现时点。
- 财务模型：全投资税前现金流，输出 IRR、NPV、静态/动态回收期、盈利指数 PI，支持电价增长率、运维增长率、残值率与收益分成比例。
- 敏感性分析：支持价差、系统单价、年衰减率、往返效率、日循环次数 5 个因素的单因素与双因素分析、龙卷风图；单价因素采用精确财务重算复用物理仿真。
- 交互与导出：Streamlit 六标签页可视化界面（含 LP vs 规则对比、手算复核卡片、错误输入回退保护）；多 Sheet Excel、CSV（UTF-8 BOM）、Markdown、JSON 配置导入导出。
- CLI：提供 `bess-arbitrage presets / init / run / sensitivity` 子命令及 `python -m bess_arbitrage` 入口。
- 图表与文档一致性强化：全部 Plotly 图表统一中文字体（Noto Sans CJK SC / 微软雅黑等回退链）、配色、底部来源标注（显式含“演示数据”与“模型指标以实际运行为准”）；多子图图例置底避免与子图标题遮挡；新增 LP vs 规则典型日对比图 `strategy_compare_daily_figure`（接入网页策略对比区，支持日期下拉切换）；修复 `daily_dispatch_figure` 中 `x=[None]` 假图例 trace 污染日期轴范围的问题，以及次坐标轴 SOC 刻度自动同步导致的非整数刻度。
- 声明强化：免责声明与预设电价 `source_note`、手算算例 `source_note`、网页电价提示统一显式标注“演示数据”与“模型指标以实际运行为准”；同步更新 `examples/*.json`（仅来源说明文字变化，电价数值与指标结果不变）。
- 对账与防漂移测试：新增 `tests/test_reconciliation.py`（逐行 SOC 能量守恒、AC 侧 RTE 校验、现金流独立公式对账、部分运行年 frac 折算、图表防回归）与 `tests/test_readme_consistency.py`（README 4 个自动表格区块与实时仿真逐字比对、内嵌 PNG 有效性检查、运行命令与合规检查）；新增 `src/bess_arbitrage/readme_tables.py` 纯函数与 `scripts/export_readme_charts.py`、`scripts/capture_streamlit_screenshots.py`，生成 5 张高清仿真 PNG 与 2 张真实运行截图并嵌入重构后的 README。
- 示例与质量保障：4 个示例 JSON 算例（含 3 个明确标注为教学演示的电价预设和 1 个可独立手算精确复核的标准算例）、81 项 pytest 测试、ruff 静态检查与 GitHub Actions CI。

### 因果非预见双结算与信息价值审计引擎（`causal_market.py`，同版本持续深化增补）

- **核心引擎**：新增严格非预见双结算与信息价值审计模块（`CausalMarketConfig`、`CausalAR1Predictor`、`PWLADPPolicy` 等 25 个符号注册至包根 `__all__`，`__version__` 保持 `0.6.0`，无新增第三方依赖）。内置 6 类因果策略（刚性被动日前、日前价外推朴素 MPC、AR(1) 残差 MPC、日前功率预留 + AR(1) MPC、两阶段非预见 CVaR 随机场景树 LP-MPC、PWL-ADP 蒸馏快速策略）与固定日前申报 0-1 互斥 MILP 完美预见上界。
- **市场微观结构政策仿真工具**：新增 `solve_perfect_foresight_joint_milp`（日前与实时双 0-1 互斥 + `|q_da|` Big-M 双侧精确夹紧，严格消除免考带非凸松弛套利），揭示考核费率过低时“日前虚报 + 实时金融平仓”虚拟收敛投标套利的形成条件及提高考核费率后的收敛效应。
- **集成与冻结基准**：包根导出、CLI `spot` 新增可选 `--causal-audit` 开关（默认关闭时原 7 文件与快照核验零改动；开启时输出至独立 `causal_audit/` 子目录）、`scripts/run_causal_benchmark.py` 冻结基准生成脚本、`docs/causal_market_benchmark.json`、图 52/53 与 `examples/demo_causal_market.py`。
- **真实测试**：新增 `tests/test_causal_market.py`（12 项全部通过，37.48s），并定向实跑 README 静态一致性 4 项与 `spot` 导出/包导出回归 5 项（全部通过）；全仓收集口径更新为 36 个测试文件、479 项用例。Streamlit 网页交互专区留作下一步集成。

### 因果专题深化增量：在线因果 RLS 自适应预测、块 Bootstrap 显著性审计与 Streamlit 交互专区

- **新增 `OnlineRLSAR1Predictor` 与可选注入接口**：支持带遗忘因子的在线自相关递归最小二乘更新（含先验精度正则与参数边界投影、末端索引截断与基类一致），通过 `run_causal_rollout(..., custom_ar1_predictor=...)` 无缝驱动因果 MPC（默认 `None` 时逐位零侵入，已由单测锁死）。
- **配对统计显著性研究 `scripts/run_causal_robustness_study.py`**：精确重放冻结 8 路径（日均收益误差 `< 1e-9` 元），输出以整条路径为单位的块 Bootstrap 95% CI 与双侧经验 p 值、精确二项符号检验和在线 RLS 消融，冻结于 `docs/causal_robustness_study.json`。实测揭示“均值块 Bootstrap 显著为正而路径胜率仅 5/8 或 6/8”的右偏厚尾分布现象；在线 RLS 从错误先验 φ=0.40 冷启动可挽回先验失配收益损失的绝大部分（详见 README 7.2 节精确值）。
- **Streamlit 因果交互专区上线**：新增 `src/bess_arbitrage/webapp_causal.py`，挂载于第 10 页现货子面板底部独立折叠区块（保持 11 个顶层标签页与 `v5_view_selector` 选项完全不变）；默认缓存加载冻结基准与统计表，点击按钮实时重算并支持 CSV/JSON 下载；`tests/test_causal_market.py` 扩展至 16 项并含 AppTest 按钮实跑，全仓收集规模更新为 36 个文件、483 项用例，新增网页实测图 54。
- **本轮最终终验（实测真值）**：在最终冻结代码上全量执行 36 个测试文件，**483 / 483 项全部通过（0 失败/错误，总墙钟 1189.1s）**，含 36 个 `AUTO_*` 区块实时冷算逐字符核验；全新干净 `venv` 执行 `pip install -r requirements.txt` + `pip check` 无冲突，`streamlit run app.py` 3.69s 健康检查返回 200。

<!-- BEGIN:ORACLE_MFR_ECON_EXTERNAL_DOC -->
### MFR-Econ v2 经济型调节器与全知 LP 需量基准（v0.6.0 追加研究）

- **算法升级（`mfr_econ_v2.py`）**：针对 MFR v1 干预时“把剩余充电清零反放、反而加剧欠交割”的根因缺陷，v2 采用**预测包络越界精确限充优先、仅越界残量触发最小预放电**，并对全部动作做内部净额互斥分解（只读日前计划与当前状态，严格不读实时价，非预见篡改实测差 `0.0`）。旧 `run_mfr_guarded_rollout(..., mfr_v2_cfg=None)` 默认路径严格不变。
- **正式独立盲测（全新种子 `960000..960047`，N=48 × 28 天，与既往开发/盲测集零重叠）**：在 12x 合成高波动档（演示数据）下，MFR-Econ v2 将合并最差单日从 Safe 的 `-3143.50` 元抬升至 `-356.85` 元（合并 b5% 尾部均值 `109.24` → `615.36` 元），充电欠交割均值由 `2814.27` 降至 `1163.32` kWh（降幅 `58.7%`）；代价是日均收益 `871.90` 对 `915.90` 元/日，配对日均差 **`-44.00` 元/日**——这是明确的“保费换尾部”取舍，v1 与 v2 在有效前沿上互补定位，而非 v2 全面零代价碾压。8x 档欠交割亦下降 `61.8%`。
- **全知 LP 与 Walk-Forward 基准（`demand_oracle.py`）**：构建完美预知全月负荷与电价的 HiGHS 线性规划上界（`total_bill` 经济最优与 `min_peak` 物理最低峰值双目标），重放后经 `billing.py` 同源函数重算账单。三类演示负荷模板中，默认 `0.92` 目标比例在“连续三班”模板下目标 `855.6 kW` **低于物理极限最低峰值 `871.0 kW`（物理不可达）**；因果锁死盾节省仅捕获全知经济 LP 节省的 `41.37%–56.82%`，主因是锁死后免费充电包络限制了低谷充电功率。仅用过去 7 天历史滚动选参的 Walk-Forward 严格非预见（篡改未来差 `0.0`），但样本外未能跑赢固定 `0.92`（日间单班少省 `1,964.30` 元/月），作为过拟合/滞后教训如实披露。
<!-- END:ORACLE_MFR_ECON_EXTERNAL_DOC -->

<!-- BEGIN:JOINT_FRONTIER_EXTERNAL_DOC -->
### 保费预算词典序寻优、样本外调参增益证伪与价差结构稳健性（v0.6.0 深化研究）

- **方法（`joint_frontier_opt.py`）**：提出无隐藏权重的“保费预算 B + 词典序”选参（可行集 \(\bar R_c \ge \bar R_{safe}-B\) 内先最小化欠交割、1.0 kWh 容差并列时再最大化路径平均最差日收益），并配套三目标 Pareto 非支配前沿与物理可达性感知的需量比例筛选。
- **样本内与样本外严格隔离**：样本内（全新种子 970000..970015，N=16×28 天）揭示 12x 高波动档下全部 v2 候选保费均在 48–53 元/日，形成 B≤25 预算无法跨越的准入门槛；但在全新盲测种子 980000..980031（N=32×28 天）上，8x 预算选出的零死区 `v2_l12_d0` 相对默认 v2（死区 2）欠交割仅再少 `3.6 kWh`、日均收益差 `-0.09` 元/日（12x 档，95% CI `[-0.15, -0.03]`）——**如实证明默认 `(12h, 2kWh)` 已处平坦高效区，微调死区属于无效过拟合**。
- **价差结构稳健性（全新种子 990000..990023，12x）**：价差倍率 m=0.7/1.0/1.4 下默认 v2 保费单调上升（`25.97 / 41.90 / 51.02` 元/日），但充电欠交割压降率始终稳定在 `69.4% / 63.1% / 59.7%`（演示变换，保留负电价）。
- **需量三层错位与口径纪律**：物理可达性必须以需量盾内部滑差最大需量（非瞬时最大功率）为基准判断目标可达；三模板显示“物理可达 ≠ 实际压低峰值 ≠ 月节省最大”（日间单班仅 r=0.92/0.95 实测压低峰值，更激进的 r≤0.90 反而因锁死包络受限停在 880 kW）。
<!-- END:JOINT_FRONTIER_EXTERNAL_DOC -->

---

<!-- BEGIN:CONTRACT_RP_EXTERNAL_DOC -->
## 2026.12 增量：真实公开电价快照与中长期—日前—实时三层结算研究
- 新增核心模块 `real_price_data.py`（国网山东官方明白纸 2026-03 月均价剖面、OTE 2026-06-01..06-28 真实逐小时日前 CSV 快照 SHA-256 强校验、ElecIQ 访客 12 行截断拒绝保护）与 `contract_settlement.py`（三段结算恒等式、覆盖率×考核罚金扫描、最小方差闭式覆盖率）。
- 核心实证：① 官方月均价下午间深谷充电被高价中长期合约锁贵（cov 0→1 日均收益 325.75→189.74 元）；② 无欠交割时收益与实时电价完全解耦（24 种子 std 全 0）；③ 日前整体冲击下单边锁充电存在约 8 倍净敞口的过对冲，闭式最小方差解 cov*=0.12，双边净电量锁仓使 std 按 (1-cov) 精确压缩。
- 全部结果由 `scripts/run_contract_real_price_study.py` 实跑冻结于 `docs/contract_real_price_study.json`（`is_smoke_run=False`，离线可复现；图 81–85 已嵌入 README）。结果解读时应明确“半合成实时扰动显式标注”“原图与正文标签差异不篡改”“最优对冲覆盖率须匹配净敞口（本场景实测闭式解 0.12）”。模型指标以实际运行为准。
<!-- END:CONTRACT_RP_EXTERNAL_DOC -->

<!-- BEGIN:COOPT_EXT_SECTION -->
### 中长期合约—现货两阶段随机 MILP 联合投标寻优\n新增 `contract_coopt.py`（`solve_contract_spot_coopt` / `evaluate_plan_on_test`），将充电合约头寸内生纳入第一阶段 MILP，支持物理头寸约束、默认禁裸卖合约、履约率冲击与超带宽罚金、Rockafellar–Uryasev CVaR 线性化，并与 `settle_three_layer` 零缝隙对账。\n- 官方原基差盲测（N=256 独立种子）：拍脑袋锁50%日均跌至 261.14 元；联合 CVaR 主动选 0 合约，日均 340.35 元（纯现货 339.55 元），波动 std 从 29.28 降至 16.30 元，CVaR 升至 309.83 元。
- 议价 92 折条件消融：联合 CVaR 主动用满额度，日均收益提升至 372.56 元/日，显著优于机械锁 50% 的 274.27 元/日。\n- 新增 Streamlit 现场滑块重解面板、图 86–90 与 `examples/demo_contract_coopt.py`。
<!-- END:COOPT_EXT_SECTION -->
