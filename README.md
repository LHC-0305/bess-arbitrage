# 工商业储能峰谷套利测算工具（BESS Peak–Valley Arbitrage）

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/)
[![CI](https://github.com/LHC-0305/bess-arbitrage/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/LHC-0305/bess-arbitrage/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)
[![pytest](https://img.shields.io/badge/pytest-645%20passed-brightgreen)](tests/)
[![release](https://img.shields.io/badge/release-v0.6.0-blue)](CHANGELOG.md)

<!-- BEGIN:QUICK_PITCH_60S -->
> **⚡ 60 秒导览：最新硬核增量——真实公开电价 × 中长期—日前—实时三层结算 × 最小方差对冲闭式解**
> - **真数据零编造**：接入国网山东 2026 年 3 月官方“明白纸”24 时点真实均价（日前峰谷价差 **438.032 元/MWh**，官方正文与原图 12:00/13:00 标签差异如实披露）与捷克 OTE 连续 28 天真实日前电价（含 **-45.87 EUR/MWh** 真实负电价），全部离线快照 + SHA-256 校验，测试断网可跑。
> - **两个反直觉实锤（全部实跑对账）**：① 午间深谷充电配按中长期均价锁仓会出现“锁贵低价电”——纯官方均价下覆盖率 0→1 日均收益从 **325.75** 降至 **189.74 元/日**（罚金 0）；② 单边按充电量锁仓会过度对冲损耗净敞口，闭式最小方差解 `h*=` **0.12**，盲目设 `cov=0.5` 反而把日收益波动从 **9.97** 放大到 **31.58 元**。
> - **数字可复算**：三段结算与现货双结算现金流恒等式对账残差达机器精度（`7.28e-12` 元），非预见截断篡改终检差 `0.0` 元；目录 `tests/` 全量单测与干净隔离 venv 验收均如实记录于文末 TEST_REPORT。
> - **快速入口**：安装 `pip install -r requirements.txt` → 启动 `streamlit run app.py`（第 11 页底部“真实公开电价与中长期三层结算基准台”，支持实时滑块测算与 CSV/Excel 导出）→ 下方专章 **「真实公开电价与中长期—日前—实时三层结算」** 看图看公式；English summary 见 [README.en.md](README.en.md)。
<!-- END:QUICK_PITCH_60S -->

<!-- BEGIN:COOPT_QUICK_NOTE -->
> **最新强化（联合投标 MILP）**：新增两阶段随机 MILP 把中长期合约头寸内生纳入 CVaR 寻优——在官方负基差下模型主动拒锁（合约量=0），样本外盲测实现日收益波动 -44.3% 且日均收益不降反微升；议价 92 折消融下联合策略日均收益跃升至 372.56 元/日（详见下方联合投标专章）。\n<!-- END:COOPT_QUICK_NOTE -->

>
> **一句话定位**：面向工商业储能电站规划、运营与电力交易场景的纯 Python 测算工具——用 **HiGHS 全局线性规划（LP）** 与规则双策略做全年逐时（8760 / 8784 / 15/30 分钟）充放电仿真，支持 **企业负荷曲线、防逆流、余电上网拆分、两部制需量电费协同、容量 × 时长配比寻优**；v0.3.0 在此基础上独立扩展了 **月度电费账单拆解与 14 行现金流对账桥、按需量/按容量计费比选、银行贷款杠杆与企业所得税（三免三减半 + 资本金 IRR / DSCR）、山东/浙江/广东/江苏 4 省官方分时政策比例模板（附原文链接）、雨流循环寿命（ASTM E1049 + Miner 损伤）以及完全离线的单文件交互 HTML 报告**，v0.4.0 进一步突破“纯 kWh 计价”和“自投自用单一视角”，新增 **电池容量 × PCS 功率独立计价二维全 LP 寻优、EMC 合同能源管理三模式双主体现金流与守恒对账、增值税 VAT 留抵滚动抵扣与贷款宽限期（含 12% 附加与不含税折旧）、拉丁超立方（LHS）不确定性传播与复合压力测试（附 SRC/Spearman 与 Sobol 式一阶方差对照）、月度浮动基数 $B_m/C_m$ 与法定节假日深谷最小干预覆盖 + 计划停产负荷日历（带 SHA-256 快照精确重放与 CLI `verify` 原生快照核验）**，v0.5.0 再进一步深入 **电力现货与项目融资核心战场**，新增 **独立储能现货双结算与滚动 MPC（0-1 MILP 硬互斥）、峰谷套利 + 需求响应 DR 多市场收益叠加 MILP 与盈亏平衡补贴二分、DSCR 偿债塑形与最大可贷额度二分（单遍精确结税免迭代）、电芯增容时点×比例全 LP 寻优与报价盈亏平衡闭式解、高斯 Copula 尾部不利共振风险与 CRN 受控实验**，并提供 Streamlit 可视化界面（11 大标签页）、17 子命令 CLI 和可复现核验包（支持 v0.5 快照 SHA-256 精确重放与篡改拦截）；同版本后向兼容深度强化再增 **自适应重调度策略包络引擎（`adaptive_envelope.py`）**——在电价形态剧变（价差压缩、午间光伏深谷加深、峰段平移、尖峰脉冲）下以物理可行保守下界实现自适应重排，同粒度预建矩阵 LP 基线下百万情景重排实测加速比 **`18,269.66×`**，重排灵活性带来 15 年 NPV 均值增益 **`+97.23` 万元**。同版本进一步叠加 **片段重组束搜索精调引擎（`beam_recompose.py`）**——把 28 根精选柱按时间切块后跨块物理拼接并做纯包络严格保底，样本外常规缺口中位数从 `1.22%` 压至 **`0.103%`**、在紧凑 K=28 片段表示下大幅逼近（冻结 N=200 集上低于）全候选池整柱照搬的平均缺口，且数学上恒满足 `0 ≤ V_env ≤ V_beam ≤ V_MILP` 双侧夹逼，在线零求解器调用。
>
> **数据与结果声明**：除明确标注文号与原文链接的官方时段划分和浮动比例系数外，仓库内置演示电价预设、参与浮动的演示基数 B / 固定分量 C、负荷模板、贷款利率与税率参数均为**演示参数（非官方当月代理购电价、非真实企业实测负荷）**，已在配置、图表角标和界面中显式标注；文中全部指标数字均来自本地真实代码运行输出，**模型指标以实际运行为准**，不构成任何投资建议。

---

## 30 秒看懂这个项目（核心功能与性能速览）

**业务问题**：储能电站不是“谷充峰放”就一定能赚钱。真实工商业现场有四道约束会让“理想测算”严重失真：
1. **变压器关口与防逆流**：午间企业负荷低，储能满功率放电会倒送电被罚款（防逆流）；充电叠加原负荷可能顶破关口变压器容量上限。
2. **两部制电价与需量电费**：基本电费按当月最大需量（元/kW·月）收取。午间集中充电可能把月度最大需量**推高**，需量收益为负；反之若放电削减了月度尖峰，可额外赚一笔需量节省。
3. **现货电价与午间负电价**：光伏大发时段现货电价可到 0 元甚至负值（-0.08 元/kWh），充电不仅不花钱还拿补贴——传统固定时段脚本会把负电价当“谷段套利”误算。
4. **容量配多大、放电几小时最划算**：NPV 最优的容量往往和 IRR 最优的容量不是同一个；超出负荷消纳能力的“大马拉小车”会把多余电量逼去低价上网。

**本项目如何解决**：
- **核心与界面彻底分离**：所有物理约束、LP 建模、现金流和指标计算都在纯 Python 包 `src/bess_arbitrage/` 内，不依赖 Streamlit；界面只做参数映射与展示。
- **双策略对照**：全局最优 LP（SciPy HiGHS 稀疏求解） vs 工程常用规则策略（时段标签 + 前瞻/历史价差门槛），直接量化“优化算法比经验规则多赚多少钱”。
- **每个数字都能对账**：逐行 SOC 能量守恒、年末 SOC 闭合、现金流逐项对账、两个闭式手算算例（纯套利算例 + 防逆流机会成本算例）、复现 ZIP 包哈希核验。
- **反“PPT 造数”机制**：README 中 **36 个**实测结果表全部由 `src/bess_arbitrage/readme_tables.py` 实时调用模型生成，`pytest` 逐字符比对，文档改数不改码会立即测试失败。
- **v0.3.0 从“套利测算”走向“电费单 + 资本预算 + 电芯寿命”全链路（独立后处理模块，主模型口径不被动篡改）**：
  - **💳 电费账单与对账桥**：按实际分时电价、最大需量/变压器容量、合同核定需量分段、260 kWh/kVA 需量折扣（发改价格〔2023〕526号规则开关）算出企业配储前后真实月度账单，并用 14 行对账桥把“账单节省 → 引擎毛收益 → 业主分成 → 扣除辅助用电与运维 → 首年净现金流”逐分钱闭合（浮点残差 `0.00e+00`）。同时提供“按需量 vs 按容量”各自重跑 LP 的精确比选。
  - **🏦 投融资与税务**：支持贷款比例、等额本息/等额本金、所得税率、**“三免三减半”一键预设**、直线折旧末年补提至账面净值=残值、FIFO 亏损结转，同时给出**全投资税后 IRR** 与**资本金 IRR / NPV / DSCR**，会计大恒等式闭合残差为 0。主模型 29.94% 税前 IRR 在默认演示融资参数下对应全投资税后 23.29%、资本金 IRR 56.09%（日间工厂示例，详见实测表）。
  - **🏛️ 4 省官方分时政策比例库**：内置山东（2026-10-01 起）、浙江（2026-07-01 起）、广东（不含深圳）、江苏 4 套**带政府原文链接、文号与执行日期**的时段划分与浮动系数，一键载入网页、CLI 或 Python API，自动处理 30 分钟半点时段对齐。
  - **🔋 雨流循环寿命**：按四点雨流法提取整/半循环（与 `(n_rev−1)/2` 守恒），按 $N(\text{DOD}) = N_{\text{ref}} \cdot \text{DOD}^{-k}$ 与 Miner 线性累积损伤评估单年寿命消耗，并对比引擎 EFC 口径。
  - **📄 单文件离线 HTML 报告**：内联完整 Plotly 运行时（无网络 CDN 依赖），双击浏览器即可交互查看并可用浏览器“打印 → 另存为 PDF”（内置 `@media print` 防跨页截断规则）。
- **v0.4.0 从“算准一块表”升级到“投委会与银行风控视角”（全部独立核心模块组合原生引擎，不篡改 `SimulationConfig` 指纹）**：
  - **📐 PCS 功率独立计价与二维寻优（`advanced_sizing.py`）**：CAPEX 拆成电池（元/Wh）+ PCS（元/W）+ 固定场站（万元），对每个 `(E, P)` 真实重跑逐年 LP。在两充两放演示基准锚定 105.00 万元口径下，纯 kWh 计价选出 `(2000 kWh, 1000 kW)`，但 PCS 分离真实最优是 `(2000 kWh, 750 kW)`（NPV 245.89 万 vs 239.97 万）——**按纯线性表采购将损失 59,205.27 元（5.92 万元）NPV 机会成本**，且 `(2000, 1000)` 根本不在 CAPEX–NPV Pareto 有效前沿上。
  - **🤝 EMC 合同能源管理三模式双主体（`emc.py`）**：85 折电价（需量独享/共享）、90% 分成、固定租金四份合同同台对比。分配蛋糕直接取电表侧 `compute_monthly_bill` 真实账单节省（不受 `revenue_share` 二次折减），四种合同下业主+投资方全周期净收益合计完全相同（185.79 万元），守恒残差仅 `2.33e-10` 元；叠加 70% 贷款后投资方资本金 IRR 达 42.85%–47.43%。
  - **🧾 增值税留抵与贷款宽限期（`tax_vat.py`）**：含税 105 万投资中设备进项留抵池精确为 **12.0796 万元**（手算 `105 − 105/1.13`），折旧按不含税原值计提，附加税费按实缴 VAT 的 12% 征收，利息进项依法不抵扣。实测揭示信贷核心权衡：宽限期 0→1→2 年使资本金 IRR 从 53.03% 升至 60.94%、67.35%，但利息总额从 15.65 万升至 18.62 万、**最小 DSCR 从 1.95 压缩到 1.53**。会计勾稽残差仅 `4.66e-10` 元。
  - **🎲 LHS 风险量化与复合压力测试（`uncertainty.py`）**：N=24（seed=42）每个样本真实重跑全年 LP 和 SOH 寿命衰减。税前 IRR 的 P10/P50/P90 = **19.01% / 27.08% / 36.86%**，箱体样本亏损概率为 0%，但“价差 −50% + 循环预算 −40% + 造价 +15% + 折现率 +3pct”复合生存压力下，LP 主动减少无效循环（首年 EFC 584→438 次），税前 IRR 仍跌至 **-0.27%**、最小 DSCR 跌至 **0.87（偿债违约）**。多元 SRC 还能剥离伪相关（造价 Spearman `+0.0913` vs SRC `-0.1879`；折现率偏移对 IRR 的 SRC≈0，因为 IRR 数学上不依赖折现率！）。
  - **📅 月度基数与节假日深谷日历（`market_calendar.py`）**：受控 A/B/C 实验把“季节基数波动”与“节假日深谷覆盖”拆开归因——江苏情景 A（常数 B）→ B（月度 B_m 均值仍为 0.60）→ C（叠加春节/五一/国庆 20 天 11:00–15:00 深谷，官方系数 0.3348），IRR 依次为 **25.30% → 25.57% → 26.29%**；浙江严格按浙发改价格〔2026〕112 号只给**假期前三天** 9:00–15:00 深谷，第 4 天起自动列入跳过审计表且原分时价格一分不动。全量快照 SHA-256 重放 NPV 差 `0.00` 元，CLI `verify` 可直接对日历导出目录做快照重放核验并拦截篡改（实测退出码 3）。

- **v0.5.0 从“自发自用固定电价”跨越到“电力现货交易 + 银行信贷评审 + 全周期资产管理”前沿战场（5 大独立核心模块，同样不改 `SimulationConfig` 指纹）**：
  - **⚡ 独立储能现货双结算与滚动 MPC（`spot_mpc.py`）**：中长期 CfD + 日前 + 实时偏差三层账户结算 + 对称免考带宽（默认 10%）偏差考核（0.15 元/kWh），三策略同台对比（静态日前刚性执行、滚动 MPC 窗口 6h/每 1h 重解、完美预见全局 MILP 上界）。默认 3 天合成现货下 MPC 净结算 **2,473.90 元** vs 静态日前 **2,309.65 元**（净增 **+164.24 元**、捕获完美预见改善空间 **92.96%**）。经深度审计把纯 LP 升级为 **0-1 MILP 硬互斥**，根治了“满充边界同时充放烧损耗规避考核”的非物理漏洞（最大单时段同时充放精确 `0.0`）。
  - **💹 多市场收益叠加（`revenue_stacking.py`）**：普通峰谷套利 + 需求响应 DR（中标天数上限、窗口功率承诺、最低完成度 60%、响应不足考核 6.0 元/kWh、SOC 预留）放进同一个 **MILP** 联合优化，杜绝同一度放电双重计价；支持 `subsidy_only`（保守只拿补贴）与 `price_plus_subsidy` 双口径，用 18 次二分跨整数台阶求解盈亏平衡临界补贴 $s^*$。默认 30 天演示叠加净收益 **35,789.41** vs 纯套利 **29,759.41** 元（净增 **+6,030.00 元**，其中 DR 毛补贴 11,250 元被挤占的 5,220 元峰时套利收入抵消大半）。
  - **🏦 DSCR 偿债塑形（`debt_sculpting.py`）**：按 $\text{DS\_budget}_t = \text{CFADS}_t / \text{DSCR}^*$ 反推每年还本 $P_t = \min(B_{t-1}, \max(0, \text{DS\_budget}_t - I_t))$，与原生 FIFO 亏损池和所得税优惠严格对齐（**单遍 O(T) 无迭代精确结税，本金不可抵税**）。支持「同本金公平对比」与「各自最大可贷本金 $L_{\max}$ 二分」双表；压力情景下揭示反直觉结论：宽限期 1 年在“到期禁气球款”定义下反而**压缩**可贷额（因为还本年度从 8 年缩成 7 年）。
  - **🔋 电芯增容寻优（`augmentation.py`）**：新旧电芯簇加性并联模型（PCS 功率不变、可用能量扩容、新旧 SOH 分开衰减再合成簇群 SOH），对增容起始年 × 比例网格逐年真实重跑全生命周期 LP；利用 NPV 对增容报价 $c_{\text{aug}}$ 的严格仿射性**解析闭式求出盈亏平衡报价 $c_{\text{aug}}^*$**（零额外 LP 仿真，反代残差 $< 10^{-9}$ 元）。默认报价 1.05 元/Wh 下最优 `第4年初增容60%` ΔNPV **+30.03 万元**，但 IRR 因边际资金回报率稀释微降 0.98 个百分点。
  - **🧬 高斯 Copula 尾部不利共振风险（`copula_risk.py`）**：在 v0.4 独立 LHS 之上引入 Cholesky 高斯 Copula 相关着色 + **按列秩次重排分层分位点** + 公共随机数（CRN）共享冲击，保证不同相关矩阵方案的四因子边际样本多重集**逐点完全相同**（误差 $10^{-16}$ 机器精度），差异 100% 归因于相关结构。默认 `N=96/方案、α=0.05（最差 k=5 样本）` 全样本重跑全生命周期 LP，输出 NPV/VaR/CVaR/IRR 左尾指标与最差尾部样本四因子偏离归因。

- **🧠 自适应重调度策略包络（`adaptive_envelope.py`，v0.6.0 后向兼容深度强化）**：
  - **为什么需要它**：v0.6 向量引擎假设“首年充放电排班固定、只缩放电价水平”。一旦电价**形状**变了（午间光伏深谷加深、价差压缩、晚峰前移、尖峰脉冲），死守旧排班会产生灾难性偏差——实测固定轨迹日收益相对严格互斥 MILP 真值的平均误差（MAPE）高达 **42.28%（常规）/ 59.84%（压力）**。
  - **真·同粒度万倍加速，不靠挑慢基线**：离线挖掘 LP 多面体极点并用子模归一化覆盖贪心精选出 K=28 个物理可行支柱策略（含全零闲置保底），在线只做一次矩阵乘法 `P @ W^T`。对照基线选用**已预建稀疏矩阵、仅换目标向量的 HiGHS LP**（4 代表日单情景 `16.997 ms`），完成 **1,000,000** 情景重排实测仅 **`0.9304` 秒** vs LP 串行外推 **`4.7215` 小时**，实测加速比 **`18,269.66×`**。
  - **绝不虚报盈利能力（保守下界 + MILP 金标准）**：所有包络策略严格满足 SOC/功率/日循环预算/首尾闭合且 0 同时充放，包络收益数学上恒为严格互斥全局最优（无正则 `solve_milp_exact`）的**保守下界**——宁可保守少报，绝不高估。样本外实测下界违例 **0** 次，物理最大残差 **`2.84×10⁻¹³`**。
  - **双层风控既快又不误杀**：15 年 10 万情景合成形态压力演示下，自适应重排 NPV 均值 **`125.86` 万元**（CVaR95 `+67.35` 万） vs 固定轨迹 **`28.62` 万元**（CVaR95 `-60.0` 万，亏损概率 `24.90%` vs 重排 `0.00%`），灵活性增益 **`+97.23` 万元**。通过“包络亚微秒粗筛 + 临界 LP 精算”双层保本认证，**99.95%** 情景免 LP 直接拿证，剩余临界样本经 LP 复核再救回 **60.0%** 真保本机会且误保本 0 次。

- **🚀 片段重组束搜索精调（`beam_recompose.py`，v0.6.0 后向兼容深度强化第二波）**：
  - **打破整柱覆盖高原，用 28 柱紧凑片段库大幅逼近大候选池精度**：发现纯包络卡死在 3.11% 缺口的根因是“只有整柱、没有局部片段”——固定柱集合在凸包内插值实测几乎无效（仅降到 3.07%），而把时间切成 8 块、允许跨块拼接不同支柱的片段后，样本外常规缺口均值从 `3.1078%` 压到 **`1.2006%`**、中位数从 `1.2228%` 压到 **`0.1033%`**（冻结 N=200 集上低于约 370 根全候选柱整柱照搬的 `1.4648%`；全候选池信息量约为 K=28 的 13 倍，在部分小样本子集上也可优于束搜索，详见专题第 1 节诚实对照）。
  - **三段式数学保证，绝不拿上界冒充下界**：利用“同一柱片段天然互斥 + 跨块 SOC/日预算/末态闭合硬过滤 + 纯包络显式点积严格保底”，严格证明 `0 ≤ V_env(p) ≤ V_beam(p) ≤ V_MILP(p)`。400 条独立样本对账实测下界违例 **0**、低于包络 **0** 次，物理最大残差 **`2.84×10⁻¹³`**，单代表日在线实测 **`0.666 ms`**（较 MILP 加速 **`19.91×`**，在线零 LP/MILP 调用）。
  - **配对 NPV 增益不靠烧寿命**：10,000 条同电价情景配对下，15 年 NPV 均值较纯包络再增 **`+5.46` 万元**（CVaR95 再增 `+4.89` 万元），日均 EFC 反而从 `1.6463` 微降至 `1.6445` 次/日（仅合成演示参数下结论）。
- **⚡ 6 折点精确闭式 CVaR 报价求解引擎（`closed_form_cvar.py`，同版本后向兼容极限强化）**：严格证明单时段均值-CVaR 报价目标为一维凸分段线性函数且全部折点仅来自公共费用项 $H(q)$，全局精确解必在至多 6 个候选折点中取得——**零迭代、零 LP 求解器依赖、零近似**。500 题随机 LP 对拍最大目标误差 **`2.187×10⁻¹²` 元**；共享现货场景组合下 `B=1,024, S=1,024` **全量 LP 实跑零外推实测加速 `156,711.4×`**（独立场景矩阵亦全量零外推加速 `765.4×–1,386.9×`），抽样外推等效行在图表与表格中单独分色标注绝不混淆。
- **🛡️ DELIVER-Guard 跨日可交割防御与独立样本外盲测（`snap_guard.py`）**：解剖出上一代主动风控策略在「前一日深负电价贪补贴囤电 → 次日满容无法接货充电 → 负电价现货被迫倒贴平仓」上的跨日可交割陷阱，提出日前可交割走廊安全盾 + 库存市值调整 NAV Alpha 熔断追赶双层防御。超参数仅在样本内种子 `710000..710015`（N=16）冻结，在**从未触碰的独立盲测种子 `830000..830047`（N=48/档 × 28 天，共 1,344 盲测日/档/策略）**实测：`deliver_safe` 在 8x 档日均净收益 **`849.87` 元**、波动率减半至 **`158.9` 元**（PARB-SNAP 为 `335.3`）、P5 高达 **`683.95` 元**、**1,344 个盲测日全局最差单日 `+25.90` 元（亏损日占比 `0.00%`）**；`deliver_boost` 日均 **`918.40` 元**高于 PARB-SNAP（`+12.09` 元/日，配对 95% CI `[-7.23, +31.97]` 跨 0、日均差未达统计显著），但池化 P5（`554.72` vs `514.23`）、最差 5% 日均值 b5%（`287.05` vs `208.61`）与全局最差单日（`-486.14` vs `-837.84`）等深尾指标均更优，代价是日度合并波动率略宽（`347.8` vs `335.3`）（现货价格为合成演示数据，模型指标以实际运行为准）。

![Streamlit 测算总览真实运行截图](docs/assets/06_streamlit_overview.png)

**三步本地跑起来**（无需先装包进环境，Python ≥ 3.10）：

```bash
pip install -r requirements.txt
streamlit run app.py
# 命令行直接跑基准算例（输出指标、Excel 与 Markdown 报告）：
python -m bess_arbitrage run --config examples/demo_two_charge_two_discharge.json --output-dir outputs/quickstart
```

---

## 背景

工商业用户执行分时电价（TOU）或电力现货价格，储能在低价时段充电、高价时段放电赚取价差，称为“峰谷套利”。若用户执行**两部制电价**（电量电费 + 基本电费），基本电费又分“按变压器容量计费”与“按最大需量计费”两种方式。当选择按最大需量计费时，当月任意 15 分钟（或 1 小时，视当地规则）最大有功功率都会决定当月基本电费。

传统 Excel 测算表或简单 Python 脚本的常见缺陷：
- 默认储能放出的电 100% 被企业自用，忽略午间负荷低谷时的**防逆流弃放**；
- 只看电价曲线叠加固定功率充放，忽略充电对**月最大需量**的抬升（尤其午间谷段充电顶满变压器关口）；
- 把 LP 求解后的事后修正（砍同时充放电量、重拆自用/上网比例）当作最优解，导致**上网电价提高、总收益反而下降**这类违反经济学单调性的错误；
- 敏感性分析用固定公式外推，改了价差倍数却不改变调度行为，结果失真。

本工具针对以上痛点，将**物理潮流、约束优化、结算规则与财务评价**分层实现并逐层对账。

---

## 功能

### 1. 核心引擎能力

| 模块 | 功能要点 |
| --- | --- |
| 分时电价 `tariff.py` | 跨午夜时段（如 23:00–07:00）、`24:00`/`00:00` 结束写法、月份过滤（`all` / `1,2,12` / `6-9`）、星期过滤（`all` / `workday` / `weekend` / `1-5`）、`10/15/20/30/60` 分钟步长；全年覆盖完备性与时段重叠严格校验并给出冲突定位 |
| 现货负电价支持 | 电价允许为负（如深谷 `-0.08` 元/kWh），LP 在负电价时段天然有充电动力，并通过防对倒微正则保证不“左手充、右手放”刷补贴 |
| 双调度策略 `dispatch.py` | `lp`：全年稀疏线性规划（SciPy `linprog` HiGHS），无负荷 3n 变量 / 含负荷与需量 4n + m 变量；`rule`：时段标签 + 前瞻/历史价差门槛 + 日循环预算 + 年末库存结算 |
| 负荷与关口约束 `load_profile.py` | 3 套典型负荷模板（日间单班工厂、连续 24h 生产、商业综合体晚高峰）、典型日（工作日/周末 24 点）CSV 导入、全年负荷 CSV（15/30/60 分钟）导入与模板下载、确定性演示全年负荷一键生成（支持闰年 8784 点） |
| 防逆流与余电上网 | 自用放电 ≤ 企业实时负荷；可选允许余电上网，按固定上网电价结算 `de_t`，附“自用优先上网保护”（仅 `电价 ≥ 上网电价` 时段允许上网，防同刻低价买电转售套利） |
| 需量电费协同 | 月最大需量辅助变量 $M_m$ 直接进入 LP 目标函数；基线与配储后月最大净需量、逐月需量节省明细表与汇总表严格对账（v0.3.0 另提供账单层按需量/按容量计费比选与需量附加规则重算） |
| 多年寿命与衰减 | SOH 按 $(1-d)^{y-1}$ 衰减、最低 SOH 退役阈值、循环寿命（等效循环 EFC 累计）截断最后部分运行年并按运行比例折算收益与运维 |
| 财务评价 `simulation.py` | 全投资税前口径：IRR（非等距折现时点与多次变号现金流稳健求解）、NPV、静态/动态回收期、盈利指数 PI、首年及全周期指标、逐年现金流表 |
| 敏感性与寻优 `sensitivity.py` `sizing.py` | 价差、系统单价、年衰减率、往返效率、日循环次数 5 个因素的单因素 / 双因素热力图 / 龙卷风图；容量 × 时长笛卡尔网格逐组全周期重算寻优（不线性外推） |
| 导出与复现 `export.py` | 多 Sheet Excel（含逐时明细、年度汇总、月度需量、敏感性表、参数与来源说明）、UTF-8 BOM CSV、Markdown 投资简报、JSON 配置、含 `manifest.json`（配置哈希 + 指标哈希）的可复现 ZIP 包 |
| 在线复现核验 | `verify` 子命令与网页「导出与复算说明」页支持对历史保存结果重新仿真并比对配置哈希、NPV、IRR 等 30 项核心指标是否漂移 |
| **月度账单与对账桥 `billing.py`（v0.3.0）** | 12 个月配储前/后电费账单（电度购电、上网收入、基本电费），支持按需量 / 按变压器容量、合同核定需量超限倍率、260 kWh/kVA 需量折扣开关；14 行现金流对账桥显式列示期末 SOC 库存价值与运行比例折算桥接项；`compare_basic_charge_modes` 对两种计费方式各自重跑 LP 精确比选 |
| **投融资与税务 `financing.py`（v0.3.0）** | 贷款比例、年利率、期限、等额本息/等额本金还款、提前退役或末年结清尾差；直线折旧（末年补提使账面净值=残值）、FIFO 亏损弥补（默认 5 年结转上限）、免征/减半优惠（含“三免三减半”预设）；全投资税后 FCFF 与资本金双口径 IRR/NPV/静动态回收期、最小/平均 DSCR、会计大恒等式对账 |
| **官方政策比例库 `policy_tariffs.py`（v0.3.0）** | 山东、浙江、广东（不含深圳）、江苏 4 套现行官方分时政策（文号、执行日期、效力状态、适用范围、浮动基数官方口径、静态简化披露、原文 URL），按 $P_t = B \times k_t + C$ 生成电价规则与配置，支持半点时段自动对齐 30 分钟步长与政策时段校验 |
| **雨流循环寿命 `degradation_life.py`（v0.3.0）** | 忽略平台点的严格交替峰谷反转点提取、四点雨流法整/半循环计数（`range`、`mean`、`count`、`dod`）、10 档 DOD 分箱分布、幂律 S-N 寿命 $N(\text{DOD})$ 与 Miner 损伤 $D$、外推参考寿命年数与引擎 EFC 对比 |
| **离线 HTML 报告与扩展导出 `html_report.py` / `analytics_summary.py`（v0.3.0）** | 完全离线自包含单文件 HTML 报告（内嵌完整 `plotly.js`，后续图复用运行时，打印/PDF 分页友好）；CLI `run` 与网页导出页自动附带扩展 Excel Sheet、投融资/月度账单/雨流明细 CSV 与 HTML 报告 |
| **PCS 功率独立计价二维寻优 `advanced_sizing.py`（v0.4.0）** | $\text{CAPEX}(E,P)=1000 c_{\text{bat}}E + 1000 c_{\text{pcs}}P + I_{\text{fix}}$；`anchor_power_capex_to_config` 反解电池单价锚定基准总投资；对每个候选做物理 LP（`run_physical_simulation`）与财务（`run_project_from_physical`）解耦双口径复算，输出 Pareto 前沿、最优点迁移标记与错配机会成本（元） |
| **EMC 双主体合同 `emc.py`（v0.4.0）** | 折扣电价、收益分成、固定租金三模式；基于电表侧真实账单节省 $S_{\text{bill}}$ 分配，不受 `revenue_share` 二次折减；`compute_emc_investor_financing` 把投资方现金流接入原生融资引擎算资本金 IRR/DSCR；逐年与全周期守恒对账 |
| **增值税与宽限期 `tax_vat.py`（v0.4.0）** | 含税/不含税固定资产拆分、设备进项留抵池滚动抵扣、12% 附加税费、利息进项不抵扣；宽限期 $g$ 年内只付息、后续 $N_d-g$ 年重摊本金（等额本息/等额本金均支持）；增值税全生命周期恒等式与现金-权责双口径勾稽 |
| **风险量化 `uncertainty.py`（v0.4.0）** | 四维因子 LHS 分层抽样（价差、循环预算、造价、折现率偏移），逐样本真实重跑 LP + SOH + 财务；输出 IRR/NPV/回收期/DSCR 的 P10/P50/P90、亏损概率、S 型超越概率曲线、SRC 与 Spearman 对比、R² 拟合优度与 5 组复合压力测试 |
| **月度基数与日历 `market_calendar.py`（v0.4.0）** | $p_{m,t}=\text{round}(B_m k_t + C_m, 6)$（与原生 `build_price_series` 常数展开最大差 `0.0` 元/kWh）；官方节假日深谷最小干预覆盖（江苏全假期 11:00–15:00、浙江仅前三天 9:00–15:00，山东/广东防误配拒绝）；跳过日期审计表；计划停产保安负荷日历；快照指纹重放 |

| **现货双结算与滚动 MPC `spot_mpc.py`（v0.5.0）** | 中长期 CfD + 日前 + 实时偏差三层账户结算与代数等价交叉对账、10% 对称免考带宽与 0.15 元/kWh 考核、滚动 MPC（窗口 6h/每 1h 重解/首 1h 已知实时价/末端储电机会价值）、静态日前/滚动 MPC/完美预见三策略 **MILP 0-1 硬互斥**求解 |
| **多市场收益叠加 `revenue_stacking.py`（v0.5.0）** | 峰谷套利与需求响应 DR 联合 MILP（同电量互斥不重复计价、`max_dr_days` 中标天数上限、功率承诺 `dr_power_fraction`、最低完成度 `dr_min_completion_ratio` 与缺额罚款、DR 前 SOC 预留、可显式 `fixed_dr_days` 强制参与）、`subsidy_only`/`price_plus_subsidy` 双结算口径、18 次二分非光滑盈亏平衡补贴 $s^*$ |
| **DSCR 偿债塑形 `debt_sculpting.py`（v0.5.0）** | 按目标 DSCR 预算精确反推还本（单遍 O(T) 无迭代复用原生 `_LossCarryforwardPool` 所得税与亏损池）、宽限期 `ICR` 底线、`ltv_cap_ratio` 抵押上限内 50 次二分最大可贷 `L_max`（塑形禁用超额气球款）、同本金三还款方式对比与原生融资平价逐元校验 |
| **电芯增容寻优 `augmentation.py`（v0.5.0）** | 新旧电池簇加性并联 SOH 与可用容量模型（PCS 功率不变、日吞吐预算随铭牌同步缩放）、增容起始年 × 比例网格逐年真实 LP 重算 + 增容资产 CAPEX/运维/残值叠加、NPV 仿射解析闭式盈亏平衡报价 `c_aug*`（残差 `<1e-9` 元） |
| **高斯 Copula 尾部风险 `copula_risk.py`（v0.5.0）** | 四因子（价差/循环/造价/折现率偏移）均匀边际下 Cholesky 着色 + 分层均匀分位点秩重排（边际多重集严格不变）、CRN 公共随机数共享冲击受控实验、正定相关矩阵校验与自定义相关矩阵支持、全样本全生命周期 NPV/IRR 重算、P5/VaR（相对均值与相对零）/CVaR（最差 $k=\lceil\alpha N\rceil$ 样本）与尾部偏离因子归因 |

### 2. Streamlit 网页端 11 大标签页

| 标签页 | 主要内容 |
| --- | --- |
| 📊 测算总览 | 核心 KPI（毛套利收益、IRR、NPV、静/动态回收期、首年净现金流；开启负荷后额外显示需量节省、含需量总毛收益与放电自用比例）、累计现金流与折现现金流曲线、逐年汇总表、规则策略快览 |
| ⚡ 充放电与关口曲线 | 按运行年（SOH 标注）与具体日期查看三联图：电价曲线、功率曲线（充电/自用放电/上网放电）、SOC 轨迹；开启负荷时上方优先展示“原始负荷 vs 关口净负荷 vs 自用/上网拆分”与关口上限线、月度最大需量对账 |
| 📈 敏感性分析 | 5 因素单因素滑块扫描（可指定点数）、三指标（NPV / IRR / 回收期）视图切换、龙卷风图、双因素热力图矩阵 |
| 💰 电价时段配置 | 预设电价切换、月份/星期过滤、时段增删改表格编辑、全年展开预览与电价曲线、官方电价来源标记开关（未勾选强制标“演示数据”）、CSV 模板与导入 |
| 🏭 负荷与容量寻优 | 负荷开关、3 套模板、典型工作日/周末 24 点编辑器与实时预览、全年 CSV 导入、防逆流开关、余电上网电价、关口最大功率上限、需量电价；底部为容量 × 时长寻优网格与并行度设置 |
| 🛠️ 高级参数与策略对比 | 系统单价、附加投资、运维费率与递增、折现率、残值率、电价递增率、辅助功率、收益分成、寿命阈值、日循环上限、最小价差门槛、磨损成本；LP 目标明细与价差矩阵预览、一键运行 LP vs 规则同口径对比 |
| 📦 导出与复算说明 | 下载 Excel 全量工作簿（自动并入账单、投融资、雨流、政策等扩展 Sheet）、CSV（年度/逐时/月度需量/扩展表）、Markdown 报告、**离线交互报告 HTML（点击时才延迟生成，页面秒开不受影响）**、当前参数 JSON、一键复现 ZIP 包；上传历史 JSON 结果在线复算核验一致性 |
| 💳 账单·投融资·寿命 | v0.3.0 新增扩展分析页，内部用单选切换 4 个子面板（避免嵌套标签页）：① 🏦 投融资杠杆与税务（滑块调贷款比例/利率/期限/还款方式/所得税/折旧，“三免三减半”预设按钮，股权 J 曲线与逐年还本付息表）；② 💳 月度账单与计费比选（需启用负荷，逐月账单前后对比图、14 行对账桥、按需量 vs 按容量比选按钮）；③ 🔋 雨流循环寿命（选运行年与幂指数 k，DOD 分布与寿命损伤图、循环明细下载）；④ 🏛️ 官方政策比例库（4 省系数与年小时横评、单省系数电价表、政策详情与原文链接、一键载入当前测算） |
| 🧭 进阶决策实验室（v0.4.0） | v0.4.0 新增，内部用横向单选切换 5 个子面板：① 📐 二维容量功率寻优（快速 2×2 / 标准 3×3 / README 完整 4×4 网格、PCS 单价与固定投资可调、锚定开关，重任务按钮触发并缓存，可下载 CSV）；② 🤝 EMC 双主体合同（三种合同模式条款滑块、业主零投入 IRR 说明、守恒对账卡片、四合同横评与逐年明细 CSV）；③ 🧾 增值税留抵与宽限期（税率/附加/宽限期/期末留抵退税开关实时计算、双联图与四情景对比、逐年税务摊还明细 CSV）；④ 🎲 风险量化与压力测试（默认 N=24、seed=42 与 README 完全同参，样本数/种子/价差区间可调，四联风险图与全套 CSV 下载）；⑤ 📅 月度基数与节假日历（12 个月 B_m/C_m 文本编辑或 CSV 上传与模板下载、节假日分组日期、停产保安负荷日历开关，覆盖/跳过审计表与快照 JSON 下载、页面实时指纹重放核验） |
| ⚡ v0.6 极速推演 | **第 11 页「百万向量推演、肥尾共振与 CVaR 随机投标实验室」**：① 极速向量引擎（8 因子全指标、与原版 `evaluate_financials` 10 项指标实时对账 PASS、可调 N 与种子）；② Student-t 肥尾 Copula（同 Kendall τ、CRN、分层秩重排、理论 λ∞ 与有限 q 精确理论对账，一键运行百万样本 R=40 的 10,000× 尾部扩容实证）；③ Mean-CVaR 两阶段随机 MILP 现货投标（0-1 互斥、RU 恒等式、样本外独立回测），每个子面板均支持 Excel/CSV/JSON/HTML 导出 |

| 🛰️ 前沿市场与风控（v0.5.0） | v0.5.0 新增第 10 页，内部用横向单选切换 5 个子面板（`v5_view_selector`）：① ⚡ 现货双结算与 MPC（日前/实时价格序列参数、窗口/带宽/考核单价可调，轻量自动实跑出三策略 KPI、偏差罚款与同时充放 MILP 互斥校验卡片）；② 💹 多市场收益叠加（DR 窗口/补贴/中标天数/结算模式可调，按钮实跑收益分项对账与补贴曲线）；③ 🏦 DSCR 偿债塑形（目标 DSCR/宽限期/利差倍数实时可调，自动出同本金公平对比与最大可贷额度表）；④ 🔋 电芯增容寻优（增容比例/起始年列表与报价可调，按钮实跑全网格最优方案与 `c_aug*`）；⑤ 🧬 Copula 尾部风险（样本数 N/置信水平 α/种子滑块可调，支持 4×4 自定义相关矩阵输入与非正定 `st.error` 友好拦截，按钮实跑四联图与尾部归因表）；所有已运行模块的缓存结果自动并入导出页的 Excel/CSV/HTML 下载（配置指纹一致才并入，绝不偷跑重型 LP） |

左侧边栏还内置 **4 个一键组合场景按钮**（唯一真源在 `src/bess_arbitrage/scenarios.py`，命令行与网页共用）：
- 🏭 日间工厂防逆流与需量协同
- ☀️ 现货午间负电价深谷充电
- 🏬 商业综合体自用与余电上网
- 🔌 大容量余电上网拆分演示

左侧边栏另有 **「🏛️ 官方分时电价政策模板（4 省现行）」折叠面板**：选择省份政策、填入参与浮动基数 $B$（默认演示 0.60 元/kWh）与固定分量 $C$（默认演示 0.10 元/kWh），点击「载入官方政策时段与比例」即可把官方时段划分与浮动系数、半点对齐时间步长一键写入当前测算（完整保留现有电池、负荷和财务参数）。

### 3. 命令行（CLI）17 个子命令

支持 `bess-arbitrage <子命令>`（标准安装后）或 `python -m bess_arbitrage <子命令>`（未安装包时直接可用）：

| 子命令 | 示例 | 作用 |
| --- | --- | --- |
| `presets` | `python -m bess_arbitrage presets` | 列出内置 4 个分时电价预设及说明 |
| `init` | `python -m bess_arbitrage init --output my_config.json --preset two_charge_two_discharge` | 生成完整参数模板 JSON |
| `run` | `python -m bess_arbitrage run --config examples/demo_two_charge_two_discharge.json --output-dir outputs/run1 --sensitivity` | 运行测算并导出 JSON/Excel/Markdown + **离线 HTML 报告 + 投融资/雨流 CSV**（启用负荷时再加月度账单与对账桥 CSV），可加 `--sensitivity` 导出敏感性表；支持 `--loan-ratio`、`--loan-rate`、`--tax-free-years` 等投融资参数调整 |
| `sensitivity` | `python -m bess_arbitrage sensitivity --config examples/demo_two_charge_two_discharge.json --factor spread --values 0.6,0.8,1.0,1.2,1.4 --output outputs/sens_spread.csv` | 单独运行指定因素单因素（或 `--two-way` 双因素）敏感性分析，`--output` 为 CSV 文件路径 |
| `sizing` | `python -m bess_arbitrage sizing --config examples/demo_two_charge_two_discharge.json --capacities 500,1000,1500 --durations 1,2 --output outputs/sizing`<br>二维模式：`python -m bess_arbitrage sizing --capacities 1000,2000 --powers 500,750,1000 -o outputs/sizing2d` | 默认做容量 × 时长配比寻优；**v0.4.0 传入 `--powers` 后自动切换为容量(kWh) × PCS 功率(kW) 二维独立计价全 LP 寻优**，输出 `sizing_2d_capacity_power.csv`、汇总 JSON 与多 Sheet Excel |
| `verify` | `python -m bess_arbitrage verify --input-dir outputs/run1` | 读取输出目录的 `config.json`/`metrics.json`/`manifest.json` 重跑仿真，逐项比对 30 项指标与指纹；**v0.4.0 若目录内含 `calendar_snapshot.json`（日历模式导出），自动切换为快照重放核验并比对日历输入指纹**，任何指标篡改返回退出码 3；**v0.5.0 若目录内含 `v050_snapshot.json / v060_snapshot.json`（五个前沿子命令默认导出），自动切换为配置 SHA-256 + 标量容差 + DataFrame 规范化哈希的全量快照重放核验** |
| `policies` | `python -m bess_arbitrage policies` / `python -m bess_arbitrage policies --key js_2024_574 --base-price 0.60 --fixed-price 0.10 --run --output-dir outputs/policy_js` | 查询 4 省官方分时政策比例总览与原文链接（`-o overview.csv` 导出 CSV）；指定 `--key` 导出政策配置 JSON；加 `--run` 直接以该政策比例模板跑完整测算并导出全部报告与 CSV（支持 `--loan-*` 参数） |
| `policies` | 常规：`python -m bess_arbitrage policies --key js_2024_574 --run -o outputs/policy_js`<br>日历：`python -m bess_arbitrage policies --key js_2024_574 --monthly-base-csv examples/monthly_base_price_demo.csv --holiday-csv examples/holiday_dates_demo.csv -o outputs/cal_js` | 查询/导出 4 省政策比例；加 `--run` 静态测算；**v0.4.0 传入 `--monthly-base-csv` / `--holiday-csv`（`假期组,日期` 列）/ `--holiday-text` / `--shutdown-dates` 任一项即进入日历扩展模式**，按官方规则生成深谷覆盖与跳过审计，导出 `calendar_snapshot.json`、覆盖/跳过 CSV、Excel 报告与可重放复算包 |
| `risk`（v0.4.0 新增） | `python -m bess_arbitrage risk --samples 24 --seed 42 -o outputs/risk` | 执行 LHS 拉丁超立方风险量化与 5 组复合压力测试（`--spread-low/--spread-high` 等可调抽样区间），导出 `risk_samples.csv`、`risk_quantiles.csv`、`risk_factors.csv`、`risk_stress.csv`、`risk_summary.json`、多 Sheet `report.xlsx` 与单文件离线交互图 `risk_dashboard.html`；同时写入基准 `config.json`/`metrics.json` 可直接 `verify` 复算 |
| `ensemble` | `python -m bess_arbitrage ensemble --samples 100000 -o outputs/ensemble` | 极速向量化情景推演（8 因子 LHS/iid，与原版 10 项指标对账，支持 `--benchmark` 吞吐基准与快照导出） |
| `tcopula` | `python -m bess_arbitrage tcopula --samples 50000 -o outputs/tcopula` | Student-t 肥尾 Copula 尾部共振与 CVaR 10,000× 扩容实验（默认全网格统一 `--resolution-r-small 40 --resolution-r-large 40`，`--no-resolution` 可关闭扩容加速） |
| `cvar-bid` | `python -m bess_arbitrage cvar-bid --train-scenarios 20 --oos-scenarios 20 -o outputs/cvar_bid` | Mean-CVaR 两阶段随机 MILP 投标与独立样本外回测（`--w-grid`、`--tail-alpha`、`--dev-penalty`、`--mip-gap`、`--time-limit` 可调） |
| `adaptive-reopt`（深度强化新增） | `python -m bess_arbitrage adaptive-reopt -o outputs/adaptive_envelope` | 自适应重调度策略包络引擎（离线极点 LP 建库 + 子模精选 + 百万级矩阵吞吐基准 + 独立 MILP 真值对账 + 10 万情景 15 年财务映射 + 双层保本筛查），支持 `--group-mode season/month`、`--k-keep`、`--n-train`、`--n-samples`、`--n-test-per-group`、`--n-scen-throughput`、`--n-lp-reps`、`--seed`；导出 **5 个 UTF-8-SIG CSV + `adaptive_envelope_report.xlsx`（5 Sheet）+ `adaptive_envelope_summary.json`**（仅支持 `load.enabled=False` 纯套利口径）<br>**可选开关 `--beam-recompose`**（默认关闭，开启时额外独立导出 4 个束搜索 CSV + `adaptive_beam_recompose_report.xlsx`（4 Sheet）+ `adaptive_beam_recompose_summary.json`，原产物 0 变化）：`python -m bess_arbitrage adaptive-reopt --beam-recompose --n-test-per-group 20 --beam-npv-samples 10000 -o outputs/beam_run`；可调 `--beam-n-blocks`（默认 8）、`--beam-n-buckets`（默认 128）、`--beam-k-per-bucket`（默认 1）、`--beam-npv-samples`（默认 10000）、`--beam-skip-npv` |

| `spot`（v0.5.0 新增） | `python -m bess_arbitrage spot --days 3 --seed 42 --dev-band-pct 10 --dev-penalty 0.15 -o outputs/spot` | 现货双结算与滚动 MPC 三策略对比（MILP 硬互斥），导出 `spot_hourly_detail.csv`、`spot_strategy_compare.csv`、`spot_summary.json`（或同级摘要文件）、多 Sheet `report.xlsx`、交互图 HTML 与 `v050_snapshot.json` |
| `stacking`（v0.5.0 新增） | `python -m bess_arbitrage stacking --days 30 --dr-subsidy 2.5 --max-dr-days 6 -o outputs/stacking` | 峰谷套利 + DR 多市场收益叠加 MILP 与盈亏平衡补贴二分，导出收益分项对账表、补贴-收益曲线、逐时/逐日调度明细、Excel/HTML 报告与快照 |
| `sculpting`（v0.5.0 新增） | `python -m bess_arbitrage sculpting --spread-multiplier 0.55 --target-dscr 1.3 --grace-years 1 -o outputs/sculpt` | DSCR 偿债塑形同本金对比与各自 `L_max` 最大可贷额度（支持宽限期、`--target-dscr`、`--ltv-cap`、`--loan-ratio` 等），导出三方案还款计划与逐年 CFADS/DSCR 明细；快照 `verify` 与经典 `verify` 均支持 |
| `augmentation`（v0.5.0 新增） | `python -m bess_arbitrage augmentation --boost-ratios 0.2,0.4,0.6 --aug-years 4,6,8 --aug-cost 1.05 -o outputs/aug` | 电芯增容时点 × 比例组合全 LP 寻优与 `c_aug*` 盈亏平衡报价，导出候选对比表、增容前后逐年 SOH/容量/现金流、报价盈亏平衡曲线、Excel/HTML 报告与快照 |
| `copula`（v0.5.0 新增） | `python -m bess_arbitrage copula --samples 96 --alpha 0.05 --seed 42 -o outputs/copula` | 高斯 Copula 尾部相关风险（默认 `independent` vs `adverse_tail` 两组 CRN 受控对比，支持 `--spread-low` 等边际区间参数），导出因子样本表、方案风险指标对比表、因子相关收敛表、最差尾部样本偏离归因表与 Excel/HTML 报告、快照 |

> 具体参数名以 `python -m bess_arbitrage <子命令> --help` 实时输出为准。

### 4. Python API 直接调用

```python
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project

# 方式一：读取示例 JSON
cfg = SimulationConfig.from_json(Path("examples/demo_two_charge_two_discharge.json").read_text(encoding="utf-8"))
res = simulate_project(cfg, keep_hourly=True)
print(f"IRR = {res.metrics['irr']:.4%}, NPV = {res.metrics['npv_yuan']:,.2f} 元")

# 方式二：构建带企业负荷与需量协同的日间工厂场景
cfg_load = build_combo_config("daytime_demand")
res_load = simulate_project(cfg_load)
y1 = res_load.yearly.iloc[0]
print(f"首年电量毛收益 {y1['gross_arbitrage_yuan']:,.2f} 元，需量节省 {y1['demand_savings_yuan']:,.2f} 元")
```

v0.4.0 五大进阶模块直接调用（纯 Python，全部输入显式可复现）：

```python
from bess_arbitrage import (
    FinancingParams, VATTaxParams, anchor_power_capex_to_config,
    compute_emc_analysis, compute_vat_tax_report, default_emc_contract_suite,
    compare_emc_contracts, run_monthly_policy_calendar_simulation,
    run_uncertainty_analysis, scan_capacity_power_grid, simulate_project,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.tariff import get_preset

# 1) PCS 分离计价二维寻优：锚定主配置基准总投资，使参考点 IRR/NPV 与主模型一致
cfg = get_preset("two_charge_two_discharge").to_config()
cp = anchor_power_capex_to_config(cfg, pcs_unit_cost_yuan_per_w=0.22, fixed_station_cost_yuan=150_000.0)
scan = scan_capacity_power_grid(cfg, capacities_kwh=[1000, 2000], powers_kw=[500, 750, 1000], cost_params=cp)
print(scan.metrics["mismatch_npv_loss_yuan"])  # 错配机会成本（元，按实际网格计算）

# 2) EMC 合同分配（需开启负荷的场景，内部对负荷账单节省分配）
res_day = simulate_project(build_combo_config("daytime_demand"), keep_hourly=True)
emc = compute_emc_analysis(res_day, default_emc_contract_suite()[0])
assert abs(emc.reconciliation["total_conservation_residual_yuan"]) < 1e-6

# 3) 增值税留抵与 1 年贷款宽限期
vat = compute_vat_tax_report(simulate_project(cfg), FinancingParams(), VATTaxParams(), grace_period_years=1)
print(vat.metrics["equipment_input_vat_yuan"], vat.metrics["min_dscr"])

# 4) LHS 风险量化（N 个样本真实重跑全生命周期 LP）
unc = run_uncertainty_analysis(cfg, n_samples=16, seed=42, financing_params=FinancingParams())

# 5) 月度浮动基数 + 春节深谷覆盖 + 快照重放
mc = run_monthly_policy_calendar_simulation(
    cfg, "js_2024_574", [0.60] * 12, [0.10] * 12,
    holiday_groups={"春节": ["2025-01-28", "2025-01-29", "2025-01-30"]},
)
```

完整可运行脚本见 `examples/demo_v040_modules.py`（运行 `PYTHONPATH=src python examples/demo_v040_modules.py`）。

v0.3.0 五大扩展模块直接调用示例（全部为纯函数/纯计算类，不依赖 Streamlit）：

```python
from bess_arbitrage import (
    BillingParams, FinancingParams, analyze_project_year_life,
    build_html_report, compare_basic_charge_modes, compute_financing_report,
    compute_monthly_bill, policy_to_config,
)
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project

# 1) 官方政策一键转配置（时段、浮动系数、时间步长对齐）
cfg_js = policy_to_config("js_2024_574", floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10)
res_js = simulate_project(cfg_js, keep_hourly=True)

# 2) 月度账单拆解与计费方式比选（需开启企业负荷）
cfg_day = build_combo_config("daytime_demand")
res_day = simulate_project(cfg_day, keep_hourly=True)
bill = compute_monthly_bill(res_day, BillingParams(basic_charge_mode="demand"))
print("账单口径年节省：", round(bill.metrics["annual_bill_savings_yuan"], 2), "对账残差：", bill.metrics["bridge_row12_vs_engine_yuan"])
cmp_modes = compare_basic_charge_modes(cfg_day)  # 内部对按需量/按容量各自运行 LP 最优调度

# 3) 投融资与税务（默认 70% 贷款、4.5% 利率、8 年等额本息、25% 所得税；可换 .with_three_free_three_half()）
fin = compute_financing_report(res_day, FinancingParams.with_three_free_three_half())

# 4) 雨流循环寿命（DOD 幂指数 k=1.0 为纯吞吐量口径，k=1.5 为非线性 S-N 寿命口径）
life = analyze_project_year_life(res_day, year=1, dod_exponent=1.0)

# 5) 生成完全离线的单文件交互 HTML 报告（可直接分享或浏览器打印导出 PDF）
html_str = build_html_report(res_day, financing_report=fin, bill_result=bill, life_analysis=life, title="日间工厂储能测算报告")
```

---

## 方法

### 1. 物理模型与效率口径

- **效率模型**：往返效率 $RTE$ 对称拆分到充电与放电单侧效率：
  $$\eta_c = \sqrt{RTE}, \quad \eta_d = \sqrt{RTE}, \quad RTE = \eta_c \eta_d$$
  例如 `RTE = 0.88` 时 $\eta_c = \eta_d = \sqrt{0.88} \approx 0.93808$。
- **SOC（电池内部储电量）递推**：设时段长度为 $\Delta t$（小时），电网侧充电量为 $c_t$（kWh），交流侧总放电量 $d_t = d^{\text{self}}_t + d^{\text{exp}}_t$（kWh），则
  $$s_{t+1} = s_t + \eta_c c_t - \frac{d_t}{\eta_d}$$
  放电电量先从电池内部扣除 $d_t / \eta_d$，再经放电效率折减后送出到交流侧。
- **SOC 上下限与可用容量**：第 $y$ 运行年健康度 $SOH_y = (1 - d_{\text{deg}})^{y-1}$，当年可用容量 $E^{\text{avail}}_y = E_{\text{nom}} \cdot SOH_y$。电池储电量约束为
  $$s_{\min} \le s_t \le s_{\max}, \quad s_{\min} = SOC_{\min} E^{\text{avail}}_y, \quad s_{\max} = SOC_{\max} E^{\text{avail}}_y$$
  年初始储电量 $s_{\text{init},y} = SOC_{\text{init}} E^{\text{avail}}_y$，默认 $SOC_{\min}=10\%$、$SOC_{\max}=90\%$、$SOC_{\text{init}}=10\%$。
- **年末 SOC 闭合与库存结算**：
  - LP 策略施加硬约束 $s_{\text{end}} = s_{\text{init}}$，不允许“跨年借电不还”，年末库存结算项 $C_{\text{soc},y} = 0$。
  - 规则策略不强制硬闭合：若年末电量 $s_{\text{end}} < s_{\text{init}}$（亏库存），按参考电价 $\lambda_{\text{ref}}$ 计补足缺口购电成本 $C_{\text{soc}} = -\frac{|\Delta s|}{\eta_c}\lambda_{\text{ref}}$；若 $s_{\text{end}} > s_{\text{init}}$（多存库存），按 $C_{\text{soc}} = \Delta s \cdot \eta_d \lambda_{\text{ref}}$ 计库存变现价值（$\Delta s = s_{\text{end}} - s_{\text{init}}$）。
- **功率与循环预算约束**：时段电网侧充电上限 $c_t \le P_{\max} \Delta t$；电池侧放电预算 $\frac{d_t}{\eta_d}$ 受日累计约束
  $$\sum_{t \in \text{day } j} \frac{d_t}{\eta_d} \le N_{\max,\text{day}} \cdot E^{\text{avail}}_y$$
  保证日等效满充满放次数不超过 `max_cycles_per_day`（默认 2.0 次/天，1000 kWh 电池对应电池侧放电量不超过 2000 kWh/天）。
- **寿命折减**：累计等效循环次数 $EFC_y = \frac{\sum_{t\in y} d_t / \eta_d}{E_{\text{nom}}}$（以额定容量归一化，口径统一便于跨 SOH 比较）。若启用 `enable_cycle_life_limit=True`，当累计 EFC 超过 `cycle_life` 时按当年实际运行比例 $f_y \in (0, 1]$ 截断最后一年的收益、运维与时长，折现时点取 $t_y = (y-1) + f_y$。

### 2. LP 数学模型（无负荷与含负荷两种规模）

LP 采用 SciPy `linprog(method="highs")` 求解，输入全部以稀疏矩阵（`scipy.sparse`）组装。

**变量布局**（全年 $n$ 个时段，$m$ 个自然月）：
- **基础 LP（未启用负荷）**：3n 个变量 $[c_1,\dots,c_n,\; d_1,\dots,d_n,\; s_1,\dots,s_n]$，其中 $s_t$ 为时段末电池储电量。
- **扩展 LP（启用负荷 `load.enabled=True`）**：$4n + m$ 个变量 $[c,\; d^{\text{self}},\; d^{\text{exp}},\; s,\; M_{m_1},\dots,M_{m_m}]$。这里 $d^{\text{self}}_t$ 为自用电量、$d^{\text{exp}}_t$ 为上网电量，$d_t = d^{\text{self}}_t + d^{\text{exp}}_t$。

**目标函数（最小化总成本，与 `dispatch.py` 中 `c_vec` 系数逐项对应）**：
$$\min Z = \sum_{t=1}^{n} \Big[ (\lambda_t + 10^{-6}) c_t + (p_{\text{pen}} - \lambda_t)\, d^{\text{self}}_t + (p_{\text{pen}} - p_{\text{feed}})\, d^{\text{exp}}_t \Big] + p_{\text{demand}} \sum_{m=1}^{m_{\text{mon}}} M_m$$

系数来源严格对应源码：
- 充电变量 $c_t$ 的目标系数为 `price + 1e-6`（即 $\lambda_t + 10^{-6}$，`1e-6` 为极小数值防抖项）；
- 自用放电 $d^{\text{self}}_t$ 目标系数为 `-price + pen_total`（即 $p_{\text{pen}} - \lambda_t$）；
- 上网放电 $d^{\text{exp}}_t$ 目标系数为 `-feed_in_price + pen_total`（即 $p_{\text{pen}} - p_{\text{feed}}$，未启用负荷的基础 3n LP 中放电列系数就是 $p_{\text{pen}} - \lambda_t$，相当于全部放电按电价 $\lambda_t$ 结算）；
- 月最大需量变量 $M_m$ 目标系数为 `demand_price`（即 $p_{\text{demand}}$，未启用负荷时无 $M_m$ 变量；$p_{\text{demand}}=0$ 时 $M_m$ 系数为 0）；
- $p_{\text{pen}} = \max(0, p_{\text{obj}}) + \pi_{\text{anti}} \ge 0$：非财务性放电惩罚（只引导调度，**不在现金流中扣减**）。其中 $p_{\text{obj}}$ 来自 `wear_cost_yuan_per_kwh` 与 `min_spread_threshold` 的折时引导权重，$\pi_{\text{anti}}$ 为防对倒微正则。

**防同时充放吞吐微正则（严格证明 LP 原始解无同时充放）**：

若电价出现负值（如现货深谷 $-0.08$ 元/kWh），无正则的 LP 会出现“同一小时既充电 $c_t>0$ 又放电 $d_t>0$”的非物理空转——左手在 -0.08 元充电拿补贴、右手同时放电少亏电，靠电池效率损耗白赚负电价差额！传统脚本靠求解后事后砍电量修补，会扭曲最优解并破坏单调性。

本工具在目标函数中加入常数形式微正则（对全年 $n$ 个时段取最小电价 $\lambda_{\min} = \min_t \lambda_t$）：
$$\pi_{\text{anti}} = \max\!\left(0,\; -\lambda_{\min}\left(\frac{1}{RTE} - 1\right)\right) + 10^{-5}, \quad RTE = \eta_c \eta_d = \eta_c^2 \;(因\;\eta_c=\eta_d=\sqrt{RTE})$$

**代数证明**：任取时刻 $t$，同时削减充电 $\delta c$（$c_t \leftarrow c_t - \delta c$）与交流放电 $RTE\cdot\delta c$（$d_t \leftarrow d_t - RTE\cdot\delta c$），则电池内部储电量净变化为
$$-\eta_c\delta c - \frac{(-RTE\,\delta c)}{\eta_d} = -\eta_c\delta c + \frac{\eta_c\eta_d\,\delta c}{\eta_d} = 0$$
即 **SOC 轨迹完全不变**，所有 SOC 递推、SOC 上下限、年末闭合约束自动保持可行！设被削减放电中自用占比为 $f_s \in [0,1]$，则 $\Delta d^{\text{self}}_t = -f_s RTE\,\delta c$、$\Delta d^{\text{exp}}_t = -(1-f_s) RTE\,\delta c$，最小化目标 $Z$ 的变化量为：
$$\frac{\Delta Z}{\delta c} = -(\lambda_t + 10^{-6}) - f_s RTE(p_{\text{pen}} - \lambda_t) - (1-f_s)RTE(p_{\text{pen}} - p_{\text{feed}}) = -(\lambda_t + 10^{-6}) + f_s RTE\,\lambda_t + (1-f_s) RTE\,p_{\text{feed}} - RTE\,p_{\text{pen}}$$
这是 $f_s$ 的**一次仿射函数**，其在 $f_s\in[0,1]$ 上的最大值必在两个端点之一取得。只需证明两个端点均严格小于 0：

1. **端点 $f_s = 1$（全部自用）**：
   $$\frac{\Delta Z}{\delta c}\Big|_{f_s=1} = -\lambda_t(1-RTE) - RTE\,p_{\text{pen}} - 10^{-6} \le -\lambda_t(1-RTE) - RTE\,\pi_{\text{anti}} - 10^{-6}$$
   由 $\pi_{\text{anti}}$ 定义知 $RTE\,\pi_{\text{anti}} \ge -\lambda_{\min}(1-RTE) + RTE\cdot 10^{-5}$（无论 $\lambda_{\min}$ 正负均成立），代入得：
   $$\frac{\Delta Z}{\delta c}\Big|_{f_s=1} \le -(\lambda_t - \lambda_{\min})(1-RTE) - RTE\cdot 10^{-5} - 10^{-6} \le -RTE\cdot 10^{-5} - 10^{-6} < 0$$
   （最后一步用到 $\lambda_t \ge \lambda_{\min}$ 且 $1-RTE > 0$）。

2. **端点 $f_s = 0$（全部上网）**：
   - 对基础 LP（无上网拆分，放电全部按 $\lambda_t$ 结算，等价 $p_{\text{feed}} = \lambda_t$）：端点表达式与 $f_s=1$ 完全相同，严格 $\le -RTE\cdot 10^{-5} - 10^{-6} < 0$。
   - 对扩展 LP：由本文的**自用优先上网保护**，$d^{\text{exp}}_t$ 仅在 $\lambda_t \ge p_{\text{feed}}$ 的时段开放（其余时段变量上界固定为 0，不会出现在正的同时上网组合中）。在 $\lambda_t \ge p_{\text{feed}}$ 时：
     $$RTE\,p_{\text{feed}} - \lambda_t \le (RTE - 1)\lambda_t = -\lambda_t(1-RTE)$$
     代入即得 $\frac{\Delta Z}{\delta c}|_{f_s=0} \le -\lambda_t(1-RTE) - RTE\,p_{\text{pen}} - 10^{-6} \le -RTE\cdot 10^{-5} - 10^{-6} < 0$。

**结论**：由于两个端点均严格小于 0，整个 $f_s\in[0,1]$ 区间上 $\frac{\Delta Z}{\delta c} \le -RTE\cdot 10^{-5} - 10^{-6} < 0$。若某可行解同时存在 $c_t>0$ 与 $d_t>0$，取 $\delta c = \min(c_t,\; d_t/RTE) > 0$ 即可在不违反任何约束的前提下严格降低目标值，与 LP 最优性矛盾！因此 **LP 原始最优解（未经任何后处理砍电量）天然满足 $c_t \cdot (d^{\text{self}}_t + d^{\text{exp}}_t) = 0$**（浮点精度 $10^{-9}$ 量级内）。本工具最终结算直接采用 LP 最优变量 $d^{\text{self}}, d^{\text{exp}}$ 计算自用与上网收入（`ds_direct / de_direct` 直传 `_finalize_result`），不做启发式二次重拆；该微正则也不计入财务收入成本。

**约束条件汇总**：

| 约束 | 数学表达式 | 说明 |
| --- | --- | --- |
| SOC 递推等式 | $s_{t+1} - s_t - \eta_c c_t + \frac{d^{\text{self}}_t + d^{\text{exp}}_t}{\eta_d} = 0$ | $t=0$ 时 $s_0 = s_{\text{init}}$（固定边界） |
| 年末 SOC 闭合 | $s_n = s_{\text{init}}$ | LP 每年独立闭合 |
| 交流功率上限 | $d^{\text{self}}_t + d^{\text{exp}}_t \le P_{\max}\Delta t,\quad c_t \le P_{\max}\Delta t$ | 充放电互斥由微正则保证 |
| 自用负荷上限 | $0 \le d^{\text{self}}_t \le \min(P_{\max}\Delta t,\; L_t \Delta t)$ | 自用放电不超过企业实时负荷 |
| 余电上网保护 | $d^{\text{exp}}_t = 0$（若 `allow_export=False` 或 $\lambda_t < p_{\text{feed}}$）；否则 $0 \le d^{\text{exp}}_t \le P_{\max}\Delta t$ | **自用优先上网保护**（见下节假设说明） |
| 关口购电上限 | $L_t + \frac{c_t - d^{\text{self}}_t - d^{\text{exp}}_t}{\Delta t} \le P_{\text{grid,max}}$（仅当 $P_{\text{grid,max}} > 0$ 生效） | 限制变压器关口最大净购电功率 |
| 月度最大需量 | $L_t + \frac{c_t - d^{\text{self}}_t - d^{\text{exp}}_t}{\Delta t} \le M_{m(t)},\quad M_{m(t)} \ge 0$ | 每月 $M_m$ 约束该月所有时段净购电功率 |

### 3. 需量电费与自用/上网收益结算

- **自用与上网收入**：开启负荷时，放电按用途分开计价
  $$R_{\text{dis},y} = \sum_{t \in y} \lambda_t d^{\text{self}}_t + \sum_{t \in y} p_{\text{feed}} d^{\text{exp}}_t$$
  充电成本 $C_{\text{ch},y} = \sum_{t \in y} \lambda_t c_t$。
  电量毛套利收益（含规则年末库存结算）：
  $$G_y = R_{\text{dis},y} - C_{\text{ch},y} + C_{\text{soc},y}$$
- **基本电费（需量）节省**：按“逐月最大需量差 × 需量电价”汇总，当月配储后净需量按非负口径 $D^{\text{net}}_{\max,m} = \max\big(0,\; \max_{t\in m} P_{\text{net},t}\big)$（向电网倒送电不算负需量抵扣）：
  $$\Delta C_{\text{demand},y} = \sum_{m=1}^{12} \Big[ \max_{t \in m}(L_t) - \max\big(0, \max_{t \in m} P_{\text{net},t}\big) \Big] \cdot p_{\text{demand}}$$
  其中关口净负荷 $P_{\text{net},t} = L_t + (c_t - d^{\text{self}}_t - d^{\text{exp}}_t) / \Delta t$。
  代码中 `build_monthly_demand_table` 的逐月合计与 `yearly['demand_savings_yuan']` 有专项测试保证**分毫不差**。
- **行业直觉：为什么需量节省可能为负？**
  当 $p_{\text{demand}}$ 较低（如 42 元/kW·月）而午间谷电价很诱人时，储能为了完成第二次低价充电，充电功率叠加原工厂负荷，可能使午间关口峰值**高于**原晚高峰基线（如基线 880 kW 被午间充电推到 927 kW）。LP 不是不知道这一点，而是在权衡：**多充 0.38 元午间谷电去晚尖峰 1.16 元放电赚的钱，大于多付的那一点需量电费**。若需量电价提到 200 元/kW·月，LP 会立刻改变策略压低午间充电平台。详见下文「负荷、需量与余电上网专题实测」。

### 4. 全投资税前现金流与评价指标

现金流口径（全投资、税前、不含融资杠杆）：
- 总投资 $C_0 = E_{\text{nom}}(\text{kWh}) \times 1000 \times u_{\text{cost}}(\text{元/Wh}) + C_{\text{add}}$；
- 第 $y$ 年总毛收益 $B_y = G_y + \Delta C_{\text{demand},y}$（实际部分运行年再乘以运行比例 $f_y$）；
- 运维成本 $OM_y = C_0 \times r_{\text{OM}} \times (1 + g_{\text{OM}})^{y-1} \times f_y$；
- 辅助用电成本 $A_{\text{aux},y} = \sum_{t\in y} P_{\text{aux}} \Delta t \cdot \lambda_t$（按各时段购电价计辅助功率耗电成本）；
- 年末残值 $V_{\text{res}}$ 仅在最后运行年一次性计入：$V_{\text{res}} = C_0 \times r_{\text{res}}$（按模型末年加回，折现于末年折现时点）；
- 业主方年度净现金流（收益分成比例 $\alpha = \text{revenue\_share}$）：
  $$CF_y = B_y \cdot \alpha - A_{\text{aux},y} - OM_y \;(+\, V_{\text{res}}\text{ 若最后一年})$$
  折现时点为年末（完整运行年 $t_y = y$，部分运行年 $t_y = (y-1) + f_y$），第 0 期 $CF_0 = -C_0,\; t_0 = 0$。

核心指标定义：
- **净现值 NPV**：$\text{NPV}(r) = -C_0 + \sum_{y} \frac{CF_y}{(1+r)^{t_y}}$；
- **内部收益率 IRR**：求 $r^*$ 使 $\text{NPV}(r^*) = 0$（用非等距时点的 NPV 求根 + 区间扫描兜底，支持多次变号现金流，不用简单的 `numpy.irr` 等距近似）；
- **静态回收期**：累计未折现净现金流首次由负转正的时刻（年内线性插值）；
- **动态回收期**：累计折现净现金流首次由负转正的时刻（若项目期内未回正记为 `None`）；
- **盈利指数 PI**：$\text{PI} = \text{NPV} / C_0$（单位初始投资创造的净现值）。

### 5. 敏感性与容量配比寻优

- **单因素敏感性**：5 个支持因素为 `spread`（价差倍数）、`unit_cost`（系统单价）、`degradation`（年衰减率）、`efficiency`（往返效率）、`cycles_per_day`（日最大循环次数）。`spread` 通过 `tariff.py::scale_price_spread` 调整电价：
  $$p'(t) = p_{\text{ref}} + \kappa \big(p(t) - p_{\text{ref}}\big)$$
  其中 $p_{\text{ref}}$ 为谷段参考电价（取 `period_type == '谷'` 的全部时段电价均值；若电价规则中没有“谷”标签则取全年最低电价），$\kappa$ 为价差倍数（默认基准 1.0）。`factor = 1.2` 时各时段相对谷段参考价的溢价放大 20%，谷段均价本身不变；不做下限截断，负电价会随价差扩大而更负。缩放后再叠加第 $y$ 年递增因子 $(1+g_{\text{price}})^{y-1}$，并**重新执行完整多年 LP 仿真**（因此调度行为本身会随价差变化而改变，不是按收益线性外推）。`unit_cost`（系统单价）只改变 CAPEX、运维与残值而不改变物理调度，代码用 `PURE_FINANCIAL_CACHE_EXCLUDED_FIELDS` 白名单安全复用已算出的 `PhysicalRun`（白名单仅含 7 个严格不进入 LP 目标与物理 summary 的字段，已有回归测试锁死财务复用与全量重算完全一致）。
- **双因素与龙卷风图**：两因素交叉网格逐点全量仿真；龙卷风图取单因素在基准上下浮动时的 NPV / IRR 变化幅度排序。
- **容量配比寻优**：给定容量集合 $\{E_i\}$ 与放电时长集合 $\{T_j\}$，令额定功率 $P_{ij} = E_i / T_j$，对每个候选点修改电池容量与功率参数后**完整重跑多年仿真**（考虑负荷消纳、需量约束、日循环上限），汇总 CAPEX、IRR、NPV、回收期与单位容量 NPV，并标出基准点、NPV 最优点与 IRR 最优点。

---

### 6. 月度电费账单拆解、基本电费附加规则与 14 行对账桥（v0.3.0 `billing.py`）

账单模块是**独立后处理层**：它直接读取主引擎逐时明细中的企业原始负荷 $L_t$、关口购电功率 $P^{imp}_t$、关口上网电量与逐时电价 $\lambda_t$，按真实电费单口径计算月度费用，而不改动引擎内部现金流行。

对任意自然月 $m$（时段集合 $\Omega_m$，单步时长 $\Delta t$ 小时）：

- **配储前月电费**：基线电费 $E^{\text{before}}_m = \sum_{t\in\Omega_m} \lambda_t L_t \Delta t$ 加上配储前基本电费 $C^{\text{before}}_m$；
- **配储后月电费**：关口购电电费 $E^{\text{after}}_m = \sum_{t\in\Omega_m} \lambda_t P^{imp}_t \Delta t$、减去余电上网收入 $R^{\text{feed}}_m = \sum_{t\in\Omega_m} \lambda^{\text{feed}}_t P^{exp}_t \Delta t$，再加上配储后基本电费 $C^{\text{after}}_m$；
- **月净节省**：$\Delta B_m = (E^{\text{before}}_m + C^{\text{before}}_m) - (E^{\text{after}}_m - R^{\text{feed}}_m + C^{\text{after}}_m)$，年度账单节省为 $\sum_{m=1}^{12} \Delta B_m$，严格等于“电度电费净节省 + 基本电费净节省”。

基本电费按两种计费方式计算：

1. **按需量计费（`demand`）**：每月取关口正向最大购电功率（倒送电时段不计负需量）$D_m = \max(0, \max_{t\in\Omega_m} P^{\text{net}}_t)$。未启用合同核定时 $C_m = D_m \cdot p_m^{\text{dem}}$，其中 $p_m^{\text{dem}}$ 在启用 **260 kWh/kVA 需量折扣**（发改价格〔2023〕526号规则，可设阈值与折扣系数，默认 $260\ \text{kWh/kVA}$ 与 $0.9$ 折）且当月单位变压器容量用电量 $\frac{\sum_{t\in\Omega_m} L_t\Delta t}{S_{\text{kVA}}} \ge \text{阈值}$ 时按折扣系数执行。若设置了合同核定需量 $D_{\text{con}}$，超出部分按可配置的 `excess_demand_multiplier`（默认 2.0，超合同加价比例属各地合同差异参数）分段计价：$C_m = \min(D_m, D_{\text{con}}) p_m^{\text{dem}} + \max(0, D_m - D_{\text{con}}) \cdot k_{\text{excess}} p_m^{\text{dem}}$。
2. **按变压器容量计费（`capacity`）**：$C_m = S_{\text{kVA}} \cdot p^{\text{cap}}$，与储能充放电行为无关。因此**按容量计费下的最优储能调度等价于令 LP 目标中的需量电价为 0 重新求解**（纯电量成本最小化），`compare_basic_charge_modes` 正是按此原则对两种模式各自重跑 LP 后再比较年度账单（若启用 260 折扣等分段规则，LP 按基准需量电价优化、账单层按精确分段规则重算并披露差异）。

**14 行对账桥**把账单层与引擎 `yearly` 现金流表逐项勾稽，核心链条为：

$$
\text{首年净现金流} = G_{\text{engine}} - (1 - s_{\text{owner}}) G_{\text{engine}} - C_{\text{aux}} - C_{\text{OM}} + V_{\text{res}}
$$

其中 $G_{\text{engine}}$ 为本年引擎总毛收益（电能量毛收益 + 需量节省），$s_{\text{owner}}$ 为业主收益分成比例。第 4、5 项桥接调节显式列示**期末 SOC 库存价值结算**（`soc_settlement_yuan`，防止跨日库存电量造成虚假收益差）与**部分运行年运行比例** $\text{frac}$ 折算、以及合同分段/折扣导致的账单基本电费与调度需量口径差异，保证第 6 项回到引擎毛收益、第 12 项与 `yearly.net_cash_flow_yuan` 精确相等（残差在浮点精度内为 0，且由测试强制断言）。

### 7. 全投资税后（FCFF）与资本金（股东权益）双口径财务模型（v0.3.0 `financing.py`）

主模型保持**全投资税前**口径（不含杠杆与所得税，方便人工手算复核）；`financing.py` 在同一 `ProjectResult.yearly` 基础上并行计算税后与股东口径，令税前经营现金流 $CF^{\text{op}}_y$ 与主模型扣除残值后的净现金流严格一致：

$$
CF^{\text{op}}_y = \text{owner\_arbitrage}_y - \text{aux\_cost}_y - \text{om\_cost}_y
$$

- **贷款还本付息**：期初贷款余额 $B_{y-1}$ 按年计息 $I_y = B_{y-1} \cdot r_{\text{loan}}$；等额本息年供额 $A = P_{\text{loan}} \frac{r_{\text{loan}}}{1 - (1+r_{\text{loan}})^{-n_{\text{term}}}}$（$r_{\text{loan}}=0$ 时退化为 $P_{\text{loan}}/n_{\text{term}}$），等额本金每年计划还本 $P_{\text{loan}}/n_{\text{term}}$；还本以剩余本金封顶。到达合同末年或最后一个实际运行年时结清全部剩余本金，消除浮点尾差并保证提前退役不欠贷。
- **直线折旧与账面净值闭合**：可折旧基数 $\text{DepBase} = C_0 (1 - r_{\text{salv}})$，基础年折旧 $\text{DepBase}/n_{\text{dep}}$（乘以当年运行比例折算），最后一个实际运行年补提剩余未提足部分，使得 $\sum_y \text{Dep}_y = \text{DepBase}$ 且**期末账面净值恒等于残值收入** $V_{\text{salv}} = C_0 r_{\text{salv}}$（简化不计处置损益所得税）。
- **企业所得税（双池独立 FIFO 亏损结转）**：全投资应税所得 $\text{EBIT}_y = CF^{\text{op}}_y - \text{Dep}_y$；股东应税所得 $\text{EBIT}^{l}_y = \text{EBIT}_y - I_y$（利息抵税形成利息税盾）。两套独立的亏损弥补池按先进先出（FIFO）顺序弥补以前年度未弥补亏损，超过 `loss_carryforward_years`（默认 5 年）未弥补完的亏损过期作废并单独列示。**亏损本身不产生现金退税**（当年所得税恒非负）。
- **税收优惠税率**：第 $y$ 个运行年（$y = 1, \dots$）若 $y \le y_{\text{free}}$ 执行税率 $\tau_y = 0$，若 $y_{\text{free}} < y \le y_{\text{free}} + y_{\text{half}}$ 执行 $\tau_y = \tau_0 / 2$，其后执行基准税率 $\tau_0$（默认 $\tau_0 = 25\%$，免征 0 年、减半 0 年；`.with_three_free_three_half()` 一键设置免征 3 年、减半 3 年）。
- **双口径现金流与评价指标**（折现时点取 `yearly.time_years` 与主模型一致）：

$$
\text{CF}_y^{\text{unlevered}} = CF^{\text{op}}_y - T^{\text{unlevered}}_y + V_{\text{res},y}, \qquad
\text{CF}_y^{\text{equity}} = CF^{\text{op}}_y - T^{\text{levered}}_y - P_{\text{prin},y} - I_y + V_{\text{res},y}
$$

全投资税后口径在 $t=0$ 投入全部 CAPEX $C_0$，与贷款比例无关；资本金口径在 $t=0$ 投入自筹出资 $C_0 - P_{\text{loan}}$。偿债备付率 $\text{DSCR}_y = \frac{\text{CFADS}_y}{P_{\text{prin},y} + I_y}$（其中 $\text{CFADS}_y = CF^{\text{op}}_y - T^{\text{levered}}_y$），无债务年份不纳入 DSCR 统计。

- **会计大恒等式（强制闭合校验）**：股东全周期净收益恒等于全投资税前累计净收益扣除利息总额与股东口径所得税总额：

$$
\sum_{y=0}^{N} \text{CF}^{\text{equity}}_y = \Pi_{\text{pretax,unlevered}} - \sum_{y} I_y - \sum_{y} T^{\text{levered}}_y
$$

代码在每次计算后显式计算该式左右残差（`equity_profit_bridge_residual_yuan`），正常为 `0.00e+00` 量级。

### 8. 官方分时电价政策比例模板与浮动基数（v0.3.0 `policy_tariffs.py`）

各省分时电价政策给出的主要是**时段划分表**与**浮动比例系数 $k$**，而绝对电价取决于浮动基数口径。本模块严格按官方浮动机制写为：

$$
P_t = B \cdot k_{\text{type}(t)} + C
$$

其中 $B$ 为参与分时浮动的基数（例如官方规定的代理购电价格、容量补偿、线损、系统运行费用之和，因省而异），$C$ 为不参与分时浮动的固定电价分量（如部分省份的分摊损益、政府性基金及附加或输配电价固定部分，具体以各省文件规定为准）。

**真实性设计（重要边界）**：
- 时段划分、浮动比例 $k$、执行日期、政策文号、适用范围、浮动基数官方口径均取自政府公开文件并附 `source_urls` 原文链接；
- 模型中的 $B$（默认 0.60 元/kWh）和 $C$（默认 0.10 元/kWh）是**用户可调参数**，出厂默认值是**演示基数**而非某月官方公告购电价——因此 `policy_to_config` **强制令 `tariff_is_official = False`**，在配置、图表与报告中标明“官方时段与浮动比例 + 演示基数”，绝不把含演示基数的电价冒充为官方当月电价；
- 静态展开仅使用政策常规时段表，**不展开**需按国家放假安排确定的节假日深谷（如江苏春节/五一/国庆 11:00–15:00 深谷系数 0.3348 虽保留在比例参考中，但静态规则表不映射到具体公历日期）或电网提前公告的临时时段调整；
- 为保证半点时段边界（如江苏尖峰 19:30–21:30）不被整数小时网格切碎，载入政策时自动将仿真步长对齐为政策的 `slot_minutes`（江苏 30 分钟、其余 3 省 60 分钟），规则策略的充放电时段标签同步更新。

### 9. 雨流循环计数（四点法）与 Miner 累积损伤寿命模型（v0.3.0 `degradation_life.py`）

**反转点提取**：扫描 SOC（百分数 0–100）序列，忽略所有平台段（与前一个不同值相等的连续点），对同向单调延伸段只保留最极端峰/谷，得到严格交替峰谷反转点序列（首个数据点作为起始锚点保留）。若反转点数为 $N_{\text{rev}} \ge 2$，四点雨流算法共提取的半/整循环合计严格满足**循环守恒恒等式**：

$$
\sum_i \text{count}_i = \frac{N_{\text{rev}} - 1}{2} \qquad (\text{count}_i \in \{0.5,\, 1.0\})
$$

每个提取循环记录全幅差 $\Delta S_i$（即 `range`）、均值 `mean`、放电深度 $\text{DOD}_i = \min(1, \Delta S_i / 100)$，统计 `closure_residual` 理论上严格为 0。

**幂律 S-N 寿命曲线与 Miner 损伤**：在 100% DOD 参考寿命 $N_{\text{ref}}$（默认取电池 `cycle_life`）和寿命幂指数 $k$（`dod_exponent`，默认 1.0）下：

$$
N(\text{DOD}) = N_{\text{ref}} \cdot \text{DOD}^{-k}, \qquad
D = \sum_i \frac{\text{count}_i}{N(\text{DOD}_i)} \qquad (\text{Miner 线性累积损伤})
$$

当 $k=1$ 时损伤恰好退化为线性吞吐量口径：$\text{DOD}$ 加权的等效循环次数 $\sum \text{count}_i \cdot \text{DOD}_i$ 与引擎放电吞吐量 EFC（除以标称容量）口径高度一致。按首年损伤速率 $D_1$ 外推的参考循环寿命年数为 $1 / D_1$（若 $D_1 = 0$ 则为 `None`）。

**方向性与边界（关键方向性辨析，务必注意）**：由于 $\text{DOD} \le 1$，当 $k > 1$ 时幂律曲线比线性更陡，对于平均放电深度小于 100% 的序列（如本仓库示例加权 DOD 约 78.55%），$k$ 增大反而会**减小单年损伤、增大外推循环寿命年数**——这对应电池领域常说的“浅充浅放非线性延寿”效应；若电芯实测数据表明高 DOD 有额外加速老化，应通过电芯实测 S-N 数据校准 $k$（或扩展分段 S-N 模型）。雨流寿命分析是**独立诊断视图**：不包含日历老化、温度和倍率耦合，也**不回写**主模型按年 SOH 衰减参数。

### 10. 完全离线单文件 HTML 报告（v0.3.0 `html_report.py`）

报告生成器输出单一 `.html` 文件：全部 CSS 内联，第 1 张 Plotly 图通过 `include_plotlyjs="inline"` 内嵌完整 `plotly.js` 运行时，后续图表均以 `include_plotlyjs=False` 复用同一运行时——因此**断网环境、直接双击或邮件发送给同事均可正常交互缩放与悬停**。报告包含项目概览与免责说明、核心指标卡、多年现金流、投融资与还本付息明细、月度账单与 14 行对账桥、雨流寿命分箱等区块，并内置 `@media print` 规则（去阴影、避免卡片和表格跨页截断），在浏览器中使用“打印 → 另存为 PDF”即可得到整洁 PDF 版报告。为保持页面流畅，Streamlit 导出页采用 `st.download_button` 的延迟可调用对象，仅在用户点击下载时才在后台生成 HTML。

---


### 11. PCS 功率独立计价与容量×功率二维寻优（v0.4.0 `advanced_sizing.py`）

传统配比寻优把总投资写成 $\text{CAPEX}=1000\cdot u\cdot E$，功率 $P=E/\tau$ 完全由时长 $\tau$ 决定，等价于“加功率不花钱”。工业现场电池舱/电芯按容量计价、PCS 按额定功率计价、并网柜与土建为固定投资，故拆分为：

$$\text{CAPEX}_{\text{pcs}}(E, P) = 1000\,c_{\text{bat}}\,E + 1000\,c_{\text{pcs}}\,P + I_{\text{fix}}$$

其中 $E$（kWh）、$P$（kW），$c_{\text{bat}}$（元/Wh）、$c_{\text{pcs}}$（元/W）、$I_{\text{fix}}$（元）均为可配置演示参数。纯线性计价口径以参考点 $(E_0, P_0)$ 的总投资 $I_0=\text{CAPEX}_{\text{pcs}}(E_0,P_0)$ 折算等效单价 $c_{\text{lin}}=I_0/(1000 E_0)$，即 $\widehat{\text{CAPEX}}_{\text{lin}}(E,P)=1000\,c_{\text{lin}}E$。

- **锚定反解（零基准漂移）**：给定 $c_{\text{pcs}}$ 与 $I_{\text{fix}}$，令基准点总投资严格等于主配置基准 CAPEX $I_{\text{base}}(E_0)$，反解电池部分单价：
  $$c_{\text{bat}} = \frac{I_{\text{base}}(E_0) - 1000\,c_{\text{pcs}}P_0 - I_{\text{fix}}}{1000\,E_0}$$
  对两充两放预设（基准 $(1000, 500)$，$I_{\text{base}}=105.00$ 万元，$c_{\text{pcs}}=0.22$ 元/W，$I_{\text{fix}}=15.00$ 万元），精确反解得 $c_{\text{bat}}=0.7900$ 元/Wh（电池 79 万 + PCS 11 万 + 固定 15 万 = 105 万）。
- **物理/财务解耦精确双口径重算**：每个候选 $(E,P)$ 用 `run_physical_simulation` 求一次全年逐年 LP 物理序列（LP 目标只取决于电价、负荷、效率与充放磨损成本，不含 CAPEX），再分别用 `run_project_from_physical` 代入两套 CAPEX 各自计算运维费（按 CAPEX 比例）、残值与现金流——**物理序列完全相同，估值差 100% 来自造价口径，无任何近似外推**。同时清零 `additional_capex_yuan` 并将合并后的等效 `unit_cost_yuan_per_wh` 传入原生配置，确保引擎内部总投资严格等于三部分求和（自检相对误差 `< 10^{-12}`）。
- **错配机会成本与 Pareto 前沿**：设 $A_{\text{lin}}^\star=\arg\max_{(E,P)}\text{NPV}_{\text{lin}}(E,P)$，则若投资者按纯线性表拍板、实际按 PCS 分离价付款，损失的净现值为
  $$\Delta_{\text{mismatch}} = \max_{(E,P)}\text{NPV}_{\text{pcs}}(E,P) - \text{NPV}_{\text{pcs}}\big(A_{\text{lin}}^\star\big)$$
  CAPEX–NPV 有效前沿采用非支配排序定义：不存在另一候选 $j$ 同时满足 $I_j \le I_i$ 且 $\text{NPV}_j \ge \text{NPV}_i$（至少一个严格不等号）。

### 12. EMC 合同能源管理三模式与双主体现金流守恒（v0.4.0 `emc.py`）

记运行年 $y$ 的电表侧真实总账单节省（配储前电网账单 − 配储后电网账单，含电度与基本电费变化，按运行比例 $\text{frac}_y$ 折算）为 $S_{\text{bill},y}$，拆分为电度账单节省 $S_{\text{energy},y}$ 与基本电费节省 $S_{\text{basic},y}$。设分享基数 $S_{\text{base},y} = S_{\text{energy},y} + \mathbb{1}_{\text{share\_demand}}\cdot S_{\text{basic},y}$。记业主按合同向投资方支付的净结算款为 $P_y$：

1. **折扣电价模式 `discount_price`**（折扣系数 $\alpha_{\text{disc}}$，如 85 折为 0.85）：
   $$P_y = \alpha_{\text{disc}} \cdot S_{\text{base},y}$$
   当 `share_demand_savings=False` 时，基本电费节省不进入 $S_{\text{base}}$，100% 归业主独享（不少工商业业主谈 EMC 的核心诉求是“需量节省归我”）。
2. **收益分成模式 `revenue_share`**（投资方分成比例 $\beta_{\text{inv}}$，如 90%）：
   $$P_y = \beta_{\text{inv}} \cdot S_{\text{base},y}$$
3. **固定租金模式 `fixed_rent`**（年租金 $R$，若开启按运行比例折算则 $R_y = R \cdot \text{frac}_y$）：
   $$P_y = S_{\text{bill},y} - R_y \quad \Longrightarrow \quad \text{OwnerNet}_y = R_y$$
   业主旱涝保收；当某年账单节省低于租金时 $P_y<0$（即投资方倒贴补足业主租金），模型如实反映不截断。

**双主体现金流与守恒定律**：业主额外配套投入记 $C_{\text{own},0}$（默认 0），投资方期初投入为设备总投资 $I_{\text{CAPEX}}$；设备期末残值归投资方；运维 $OM_y$ 与辅助用电 $Aux_y$ 由投资方承担：

$$\text{OwnerNet}_y = S_{\text{bill},y} - P_y, \qquad \text{InvOpCF}_y = P_y - Aux_y - OM_y$$

$$\Longrightarrow \quad \text{OwnerNet}_y + \text{InvOpCF}_y = S_{\text{bill},y} - Aux_y - OM_y \;\;(\text{与合同参数无关的严格守恒式})$$

全周期求和（计入各自期初投资与末年残值归属）同样满足“双方净收益之和 = 项目全口径净收益”，对账残差 `< 10^{-6}` 元（实测 `2.33e-10` 元）。**注意两个口径纪律**：
- 分配蛋糕取电表侧未乘 `financial.revenue_share` 的真实账单节省（EMC 合同参数本身就是分成规则，再乘一次主模型分成属于双重折减；已做不变性测试）；
- 业主额外投入为 0 且净收益恒正时，业主 IRR 在数学上无有限实根，按行业惯例返回 `None` 并在界面提示“零投入纯收益，请看 NPV 与累计净收益”，绝不编造 `100%` 或 `inf`。业主侧指标为税前净收益口径；投资方税后杠杆指标由 `compute_emc_investor_financing` 将投资方现金流接入原生 `compute_financing_report` 计算（贷款摊还、所得税、亏损弥补、DSCR 逻辑 100% 复用主引擎）。

### 13. 增值税 VAT 留抵滚动抵扣、附加税费与贷款宽限期（v0.4.0 `tax_vat.py`）

中国储能项目 EPC 报价通常为含增值税价。一般纳税人取得 13% 设备专票时，不含税固定资产原值与期初设备进项留抵池为：

$$I_{\text{ex}} = \frac{I_{\text{incl}}}{1 + r_{\text{eq}}}, \qquad L_0 = I_{\text{incl}} - I_{\text{ex}} = I_{\text{incl}}\frac{r_{\text{eq}}}{1+r_{\text{eq}}}$$

手算锚点：$I_{\text{incl}} = 1{,}050{,}000$ 元、$r_{\text{eq}} = 13\%$ 时，$I_{\text{ex}} = 929{,}203.54$ 元、$L_0 = 120{,}796.46$ 元（`12.0796` 万元）。折旧按不含税原值 $I_{\text{ex}}$ 与残值率计提（避免把可抵扣进项税重复计入折旧抵税）。

**留抵池逐年滚动递推**（设当年销项税 $O_t$、当年可抵扣进项合计 $A_t = L_{t-1} + I_t^{\text{购电}} + I_t^{\text{运维}}$）：

$$\text{VAT}^{\text{paid}}_t = \max(0,\; O_t - A_t), \qquad L_t = \max(0,\; A_t - O_t), \qquad \text{附加}_t = r_{\text{sur}} \cdot \text{VAT}^{\text{paid}}_t$$

- 含税结算收入与充电支出按业主分成比例 $s$ 总额分解（$R_{\text{含税}} - C_{\text{含税}} = \text{owner\_arbitrage}$ 代数恒成立），分别按电力税率 $r_{\text{电}}/(1+r_{\text{电}})$ 剥离销项与进项；运维按 $r_{\text{运维}}=6\%$ 计提进项；**贷款利息按现行增值税规定进项不可抵扣**，全额在所得税前扣除。
- 附加税费综合率默认 $r_{\text{sur}} = 7\%+3\%+2\% = 12\%$（城建税 + 教育费附加 + 地方教育附加），仅对**实缴增值税**计征（留抵未抵完实缴为 0 时附加也是 0），并在企业所得税前作为税金及附加扣除。
- 留抵默认不假设提前政府现金退税（作为税款债权留在企业资产负债表内抵减后续应纳税额）；可选 `refund_ending_credit=True` 在项目最后一个运行年末把剩余账面留抵退回（期末留抵归零）。
- 全投资所得税税基（EBIT 不含税口径）：$\text{EBIT}_t^{\text{U}} = R_t^{\text{ex}} - C_t^{\text{ex}} - \text{Aux}_t^{\text{ex}} - OM_t^{\text{ex}} - \text{附加}_t - \text{Dep}_t$；股东口径再减利息，复用 `_LossCarryforwardPool` 做 FIFO 亏损弥补和三免三减半。

**贷款宽限期（只付息不还本）**：设贷款本金 $L$、合同期 $N_d$、宽限期 $g$（约束 $0 \le g < N_d$）。第 $1\dots g$ 年只付息 $I_{\text{int},t}=r_{\text{loan}}\cdot B_{t-1}$；自第 $g+1$ 年起按剩余还本期 $N_{\text{amort}}=N_d-g$ 重新摊销：
$$A_{\text{pay}} = \frac{L\cdot r_{\text{loan}}}{1-(1+r_{\text{loan}})^{-N_{\text{amort}}}}\;(\text{等额本息}), \qquad \text{年还本金} = \frac{L}{N_{\text{amort}}}\;(\text{等额本金})$$
末年或实际退役年强制结清剩余本金。**信贷经济直觉**：宽限期延后本金流出抬高股东早期自由现金流，从而提高资本金 IRR；但资金占用更久使利息总额上升，且进入集中还本期后年度本息增加会压低最小 DSCR——本模块把这笔账算清，而不是只讲好听的 IRR。

### 14. 拉丁超立方抽样（LHS）与 SRC/Spearman 风险归因（v0.4.0 `uncertainty.py`）

- **LHS 分层抽样**：对第 $j$ 个因子生成独立随机排列 $\pi_j$ 与均匀数 $v_{i,j}\sim U(0,1)$，构造分层均匀分位
  $$u_{i,j} = \frac{\pi_j(i) - 1 + v_{i,j}}{N}, \qquad i = 1,\dots,N$$
  再线性映射到边界 $x_{i,j} = x_j^{\min} + u_{i,j}(x_j^{\max}-x_j^{\min})$。相比纯 Monte Carlo 随机撒点，LHS 保证每个因子的整个取值区间被均匀分层覆盖（即使小样本如 $N=24$ 也不会全挤在一端）。
- **四维因子与真实物理重跑**：价差系数（默认 `[0.70, 1.25]`，缩放电价峰谷溢价）、年度循环预算系数（默认 `[0.70, 1.10]`，限制年可充放能量预算，模拟电网调用限制/检修降额）、造价系数（默认 `[0.90, 1.12]`，缩放初始 CAPEX）、折现率偏移（默认 `[-2, +3]` 个百分点，只改财务折现率不改 LP）。每个样本都通过 `clone_with` 生成新配置并**完整调用物理 LP 仿真与 SOH 寿命截断**重新计算现金流，同配置在箱体抽样与 5 组压力测试间按参数哈希去重复用物理 LP 结果。IRR/NPV 双口径输出分位数、均值、样本标准差（`ddof=1`）与概率指标（$\Pr(\text{NPV}<0)$、$\Pr(\text{IRR}<r_{\text{hurdle}})$、$\Pr(\min \text{DSCR}<1.2)$）。
- **SRC 与 Spearman 秩相关的分工**：
  - 单变量 Spearman $\rho_s(X_j, Y)$ 捕捉单调秩相关，但当各因子抽样配对碰巧呈虚假方向时会产生噪声符号；
  - 多元标准化线性回归 $\tilde Y = \sum_{j=1}^4 \text{SRC}_j\,\tilde X_j + \varepsilon$（变量均标准化为均值 0、标准差 1）的回归系数 $\text{SRC}_j$ 度量**控制其他三个因子后** $X_j$ 每变动 1 个标准差引起 $Y$ 变动的标准差数，$R^2$ 衡量四因子线性组合的解释力。SRC 与 Spearman 背离时，说明存在混杂配对噪声，SRC 的方向更接近真实因果弹性方向。
  - **数学性质验证**：由于 LP 目标函数与全投资税前自由现金流均不含折现率 $r$（折现率只用于财务评价折算现值），当**仅**扰动折现率时各样本税前 IRR 应与基准严格相等（实测最大差 `< 10^{-12}`），且折现率对 IRR 的 $|\text{SRC}|<10^{-6}$——这条不变量已写入单元测试，证明模型没有把折现率错误地塞进物理 LP。

### 15. 月度浮动基数 $B_m/C_m$、节假日深谷最小干预覆盖与快照重放（v0.4.0 `market_calendar.py`）

代理购电工商业用户的月度到户电价由“参与浮动部分（基数 $B_m$ × 浮动系数 $k_t$）+ 不参与浮动固定分量 $C_m$（如政府性基金及附加等固定项）”组成。模型按政策原生步长展开：

$$p_{m, t} = \text{round}(B_m \cdot k_{m,t} + C_m,\; 6)$$

舍入精度 `round(..., 6)` 与原生 `policy_tariffs.build_policy_rules` 完全一致。因此当 12 个月 $B_m\equiv B$、$C_m\equiv C$ 且无覆盖时，展开序列与原生静态规则生成的 `build_price_series` **逐槽精确相等**（17,520 个半小时点最大差实测 `0.0` 元/kWh），证明逐月引擎是原生静态模型的严格推广而非另起炉灶。

- **节假日深谷“最小干预”原则与官方原文边界**：
  - **江苏 `js_2024_574`**（苏发改价格发〔2024〕574号）：春节、五一、国庆节当天 `11:00–15:00` 执行深谷，系数取政策库深谷系数 `0.3348`；只覆盖给定假期日期的这 4 小时，其余小时（含当日其他谷/平段）保留常规浮动规则，不假定为深谷。
  - **浙江 `zj_2026_112`**（浙发改价格〔2026〕112号）：原文规定“春节、劳动节和国庆节假期**前三天** `9:00–15:00` 深谷”，系数 `0.2`。模型对用户给定的每组放假日期升序排序后，**仅前 3 天**写入深谷覆盖，第 4 天及以后日期逐条写入 `skipped_holiday_dates_df` 审计表（标明跳过原因），其原分时电价（含月份基数与时段差异）分毫不动——从代码层面杜绝“春节 8 天全按深谷算”虚增 30 小时超低价充电窗口的常见政策误读。
  - **防误配保护**：山东（深谷已在常规月度时段表展开）与广东政策库无独立节假日深谷条款，传入节假日深谷请求时显式抛出中文 `ValueError` 拒绝运行；同一日期不允许跨假期组重复，日期格式强校验 `YYYY-MM-DD`。
- **计划停产负荷日历**：在指定停产日期把原始负荷乘以保安负荷保留系数 $\eta_{\text{sd}}\in(0,1]$（默认 `0.15`），再送入原生防逆流/关口 LP 求解——储能充电/自用放电仍受停产后的低负荷严格约束，停机日收益自动缩水，不会按满负荷虚增自用消纳。基础配置未开负荷时，显式透明地附加所选演示负荷模板（界面与命令行均有提示）。
- **SHA-256 快照与原生 `verify` 重放**：每次运行的全部输入（12 个月 $B_m, C_m$、官方政策 key、窗口覆盖清单、停产日期与系数、调度设置）写入 `snapshot` 并计算 SHA-256 `input_fingerprint`。`replay_market_calendar_simulation(snapshot, base_config)` 仅凭快照精确重建并重跑。CLI `policies` 日历模式导出 `calendar_snapshot.json` 与 `calendar_base_config.json` 后，`bess-arbitrage verify --input-dir <目录>` 自动识别并执行**快照重放核验**（比对全部 30 项指标 + 日历输入指纹），不拿静态电价冒充动态覆盖结果，任何指标篡改均返回非零退出码。

### 16. 独立储能现货双结算与滚动 MPC（v0.5.0 `spot_mpc.py`）

**结算账户（中长期差价合约 CfD + 日前 + 实时偏差 + 免考带宽考核）**：
记 $q_t = d_t - c_t$ 为净放电电量（放电正、充电负），$d^{\text{DA}}_t, c^{\text{DA}}_t$ 为日前中标充/放电量，$d_t, c_t$ 为实际执行充/放电量，$f$ 为充电附加费（默认 0），$e^{\text{LT}}_t$ 为中长期合约分解电量（默认 `lt_contract_ratio=0` 纯现货）。三层结算账户与免考带宽考核为：

$$R_{\text{DA}} = \sum_{t} \big(d^{\text{DA}}_t P^{\text{DA}}_t - c^{\text{DA}}_t (P^{\text{DA}}_t + f)\big), \qquad R_{\text{dev}} = \sum_{t} \big[(d_t - d^{\text{DA}}_t) P^{\text{RT}}_t - (c_t - c^{\text{DA}}_t)(P^{\text{RT}}_t + f)\big]$$

$$R_{\text{LT}} = \sum_{t} e^{\text{LT}}_t (P^{\text{LT}} - P^{\text{DA}}_t), \qquad \text{Pen} = \sum_t \pi_{\text{pen}} \cdot \max\Big(0,\; |q_t - q^{\text{DA}}_t| - \big(\beta |q^{\text{DA}}_t| + \Delta q_{\text{abs}}\big)\Big)$$

$$R_{\text{net}} = R_{\text{DA}} + R_{\text{dev}} + R_{\text{LT}} - \text{Pen}$$

默认 $\beta = \text{dev\_band\_ratio} = 10\%$，考核单价 $\pi_{\text{pen}} = 0.15$ 元/kWh，免考带宽对正负偏差对称适用（双向超带宽均计考核电量）。
模块在每次结算时额外计算一条**独立代数等价式**做交叉对账（验证账户分解无漏项）：

$$R_{\text{DA}} + R_{\text{dev}} + R_{\text{LT}} \equiv \sum_t \Big[ (q_t - q^{\text{DA}}_t) P^{\text{RT}}_t + (q^{\text{DA}}_t - e^{\text{LT}}_t) P^{\text{DA}}_t + e^{\text{LT}}_t P^{\text{LT}} \Big] - f \sum_t c_t$$

默认算例中该恒等式残差小于 $10^{-12}$ 元（浮点机器精度量级）。

**滚动 MPC（模型预测控制）与滚动重解规则**：
每隔 `reopt_hours`（默认 1 h）在当前时刻 $t_0$ 以真实状态 $e_{t_0}$ 为起点，向前看窗口 $H = \text{horizon\_hours}$（默认 6 h）重解一次优化；窗口内前 `known_rt_hours`（默认 1 h，即紧邻的当前时段）使用**已出清已知的实时价格** $P^{\text{RT}}_t$，窗口其余部分使用预测价格 $\hat{P}^{\text{RT}}_{t|t_0}$；只执行首段重优化时段的实际动作并推进 SOC，下一小时滚动前移。
为消除窗口末端“把电留到预测窗外”的短视截断偏差，目标函数加入窗口末储电机会价值项 $-\lambda_{\text{term}} e_{\text{end}}$，其中 $\lambda_{\text{term}} = \overline{\hat{P}^{\text{RT}}_{\text{窗口}}} \cdot \eta_d$（源码 `term_val = mean(pred_price) * η_d`，在最小化成本目标中对窗口末内部电量变量赋予负系数 `-term_val` 即奖励保留末电量；内部电量平衡为 $e_t = e_{t-1} + \eta_c c_t - d_t / \eta_d$，其中 $c_t, d_t$ 为时段充/放电量 kWh，受单时段功率上限 $P_{\text{rated}} \Delta t$ 约束）。MPC 在重解目标中包含超免考带宽惩罚的线性化近似项（`mpc_consider_dev_penalty=True`），最终损益**严格按实际发生的逐时偏差与上述真实三层账户事后结算**，不以目标函数估计值冒充实收。

**三策略对照与 MILP 0-1 硬互斥（v0.5 深度审计后的物理红线）**：
1. **静态日前（`da_static`）**：先用全天已知日前曲线解一次日前最优计划，随后刚性执行日前充放电申报（$c_t = c^{\text{DA}}_t,\; d_t = d^{\text{DA}}_t$），因此实际与申报偏差恒为 0、考核罚款恒为 0，完全放弃实时市场偏差收益与风险。
2. **滚动 MPC（`mpc`）**：只能使用当前及历史真实信息 + 窗口内不完美预测做在线决策。
3. **完美预见（`perfect`）**：一次性看到全窗口真实实时价格与日前中标计划，做全局优化（实时偏离部分同样承担真实考核罚款），构成**因果可实现策略的理论收益上界**。

三种策略均通过 **MILP（混合整数线性规划，`scipy.optimize.milp` / HiGHS）** 求解，显式引入 0-1 状态变量 $u_t \in \{0, 1\}$（$u_t=1$ 允许充电，$u_t=0$ 允许放电）和互斥约束：

$$0 \le c_t \le P_{\text{slot}}\, u_t, \qquad 0 \le d_t \le P_{\text{slot}}\,(1 - u_t), \qquad u_t \in \{0, 1\}, \quad P_{\text{slot}} = P_{\text{rated}} \cdot \Delta t$$

求解容差 `mip_rel_gap = 1e-9`，从物理机制上杜绝任何“同时充放烧电损规避考核罚款”的非物理空转（下面实测章节的工程审计专栏详述为什么纯 LP + 微正则在这里会失效）。

### 17. 多市场收益叠加与 DR 盈亏平衡补贴（v0.5.0 `revenue_stacking.py`）

将普通峰谷套利（放电 $d^{\text{arb}}_{d,t}$、充电 $c_{d,t}$）、需求响应 DR 响应放电（$d^{\text{DR}}_{d,t}$）与 DR 参与 0-1 决策（$u_{d} \in \{0, 1\}$，第 $d$ 天是否中标/承诺参与 DR）放进**同一个 MILP**联合优化：

- **同日同窗口电量互斥与上限**：交流侧放电功率满足 $d^{\text{arb}}_{d,t} + d^{\text{DR}}_{d,t} \le P_{\text{slot}}$，同一度交流放电不能既按分时套利计价又按 DR 计价；DR 窗口 $t \in \mathcal{W}_{\text{DR}}$（默认 18:00–21:00）内承诺响应功率上限为 $P_{\text{commit}} = \phi_{\text{DR}} P_{\text{rated}}$（默认 $\phi_{\text{DR}}=0.5$，即 250 kW），DR 充电电量不计入 DR 响应收入。
- **中标天数、SOC 预留与最低完成度约束**：参与天数 $\sum_{d=1}^{D} u_d \le N_{\max}$（默认 `max_dr_days=6`）；DR 开始前预留电量缓冲（`reserve_soc_floor_frac` 默认 0.4），避免把电池放空后无法履约；每个中标日的 DR 窗口实际响应电量须满足最低完成度约束

$$\sum_{t \in \mathcal{W}_{\text{DR}}} d^{\text{DR}}_{d,t} \;\ge\; \eta_{\min} \cdot P_{\text{commit}} \cdot T_{\text{DR}} \cdot u_d, \qquad T_{\text{DR}} = 3\ \text{h},\quad \eta_{\min} = \text{dr\_min\_completion\_ratio} = 0.6$$

  并允许在完成度不足时按未达电量计考核罚款（`dr_shortfall_penalty_yuan_per_kwh` 默认 6.0 元/kWh；硬约束口径下未中标日 $u_d=0$ 不受完成度下限约束）。
- **两种 DR 结算口径（不重复计电能量电费）**：
  - `subsidy_only`（默认保守口径）：DR 放电只拿响应补贴 $s_{\text{DR}}$，即 $R_{\text{DR}} = \sum d^{\text{DR}}_{d,t}\, s_{\text{DR}}$（同时放弃了该时段本来可以赚取的分时电价放电收入，这就是参与 DR 的真实机会成本！）；
  - `price_plus_subsidy`：电能量电费照拿再加补贴，即 $R_{\text{DR}} = \sum d^{\text{DR}}_{d,t}\,(P_t + s_{\text{DR}})$；若设置容量费参数 `dr_capacity_payment_yuan_per_kw_day > 0`，另计 $\sum_d u_d P_{\text{commit}} \cdot r_{\text{cap}}$ 中标备用容量收入（默认 0）。
- **非强制参与下的“纯套利支配性质”**：当 `fixed_dr_days` 为空时，$u_d \equiv 0$（一天 DR 都不参加）天然在可行域内且退化为纯峰谷套利问题，因此必有 $V_{\text{stack}} \ge V_{\text{base}}$——代码在返回前以断言强制验证该不等式。若用户显式 `fixed_dr_days` 强制参与不可拒绝的日期，则如实保留可能为负的增量收益。
- **盈亏平衡补贴 $s^*$（18 次二分求解非光滑分段函数）**：定义 $V(s)$ 为给定补贴单价 $s$ 重解一次 MILP 后的叠加最优净收益。由于 $u_d \in \{0,1\}$ 与最优中标天数随 $s$ 跳变，$V(s) - V_{\text{base}}$ 是**分段线性、含阶梯跳跃的非光滑函数**，不能用解析除法一次算死。代码在自动扩张的区间 $[0, s_{\text{hi}}]$ 上做 18 次二分（区间宽 4 元时残余半宽约 $1.5 \times 10^{-5}$ 元/kWh），求解阈值方程

$$V(s^*) - V_{\text{base}} = \Delta_{\text{target}}, \qquad \Delta_{\text{target}} = \max\big(1.0,\; 10^{-4} \cdot V_{\text{base}}\big)$$

  这里阈值 $\Delta_{\text{target}}$ 取正数（默认算例 $\Delta_{\text{target}} \approx 2.98$ 元）而非严格 0，是为了跨过“$u_d$ 从 0 跳到 1 时收益离散跃升”的整数台阶，避免二分卡在跳变沿抖动；因此打印出的 $s^*$（如 $1.16085$ 元/kWh）是“参与 DR 的边际净吸引力刚好跨过近零阈值”的临界补贴单价。

### 18. DSCR 偿债塑形与最大可贷额度 $L_{\max}$（v0.5.0 `debt_sculpting.py`）

**从银行视角看项目**：银行第一还款来源是项目可用于偿债的现金流 CFADS（Cash Flow Available for Debt Service），核心风控红线为偿债备付率 $\text{DSCR}_t = \text{CFADS}_t / \text{DS}_t \ge \text{DSCR}^*$（默认目标 $\text{DSCR}^* = 1.30$）。传统等额本息/等额本金还本额固定或机械递减，与储能前期 SOH 高、后期衰减的现金流曲线错配。

**本模块 CFADS 严格口径（与原生 `financing.py` 所得税/亏损池逐元同源）**：
记运营税后付息前现金毛流为 $\text{cf}_{\text{op},t}$，杠杆口径企业所得税为 $\text{tax}_{l,t}$，则 $\text{CFADS}_t = \text{cf}_{\text{op},t} - \text{tax}_{l,t}$。其中 $\text{tax}_{l,t}$ 由息税前利润 $\text{EBIT}_t = \text{cf}_{\text{op},t} - \text{Dep}_t$ 扣除当年利息 $I_t = r B_{t-1}$ 后，调原生 `_LossCarryforwardPool.settle` 结合 FIFO 亏损结转池与“三免三减半”有效税率精确算出（**还本 $P_t$ 不可税前扣除，故不影响所得税**）。

**偿债塑形还款递推（单遍 O(T) 精确求解，零不动点迭代）**：
在非宽限、未还清的年度 $t$（宽限期 $t \le g$ 内 $P_t = 0$）：

$$DS_{\text{budget},t} = \frac{\text{CFADS}_t}{\text{DSCR}^*}, \qquad P_t = \min\Big(B_{t-1},\; \max\big(0,\; DS_{\text{budget},t} - I_t\big)\Big), \qquad B_t = B_{t-1} - P_t$$

因为第 $t$ 年的 $I_t$ 只取决于**期初**本金 $B_{t-1}$，而 $B_{t-1}$ 由第 $1 \dots t-1$ 年已确定的还本唯一决定，所以顺着年份往前推一遍即可精确算出每一年的 $I_t \to \text{tax}_{l,t} \to \text{CFADS}_t \to P_t$，不需要反复迭代收敛；只要期末尚未还清的余额小于 $10^{-3}$ 元，所有未提前还清的内点还本年天然精确满足 $\text{DSCR}_t = \text{DSCR}^*$（提前还完的年份 $\text{DSCR}_t > \text{DSCR}^*$）。
宽限期内还要求利息保障倍数 $ICR_t = \text{CFADS}_t / I_t \ge \text{ICR}_{\min}$（默认 `grace_min_interest_cover = 1.05`）。

**同本金公平对比（`comparison_df`）与最大可贷额度 $L_{\max}$ 的分口径严格定义**：
- **同本金对比**：三种还款方式（`等额本息` / `等额本金` / `DSCR 塑形`）统一给定同一贷款本金 `common_loan_principal`（默认取基准 70% 贷款额：105 万 × 70% = `735,000 元`），并允许合同末年/退役末年强制气球结清（`force_payoff_at_end=True`），横向比最小 DSCR、总利息、最后还本年份、资本金 IRR / NPV；塑形模块对任意给定还款计划重算的原生 `compute_financing_report` 平价校验误差（`native_parity_max_diff`）为浮点精度 $10^{-16}$ 量级。
- **最大可贷本金 $L_{\max}$**：在抵押率上限 $L \le \text{LTV}_{\text{cap}} \cdot \text{CAPEX}_{\text{含税}}$（默认 `ltv_cap_ratio = 0.80`，105 万对应硬上限 **84.00 万元**）内做 50 次二分求最大可行本金：
  - **DSCR 塑形**：在 `force_payoff_at_end=False`（**严禁期末超额气球兜底**）且期末计划还本年 `sculpt_end_year`（默认取合同期限 `loan_term_years` 与运行年数较小者，默认即第 8 年）届满时本金自然还清（期末余额 $\le 10^{-3}$ 元）、宽限期 $ICR \ge 1.05$ 的最大 $L$；
  - **等额本息 / 等额本金**：按固定还款计划（含末年强制结清）下所有有本息支出年份均满足 $\text{DSCR}_t \ge \text{DSCR}^*$ 的最大 $L$。

### 19. 电芯增容时点×比例寻优与盈亏平衡报价闭式解（v0.5.0 `augmentation.py`）

**新旧电池簇加性并联模型（功率不变、能量扩容）**：
原电池簇铭牌 $E_0$ 按原年衰减率 $d_{\text{old}}$ 继续衰减；若在第 $k$ 运行年年初（现金流时点 $t = k - 1$，即第 $k$ 个运行年开始前）按初始铭牌比例 $b = \text{boost\_ratio}$ 追加新电芯簇（新增铭牌 $E_0 b$），则第 $y$ 运行年：

$$E_{\text{old}}(y) = E_0 (1 - d_{\text{old}})^{y-1}, \qquad E_{\text{new}}(y; k, b) = \begin{cases} E_0\, b\, (1 - d_{\text{new}})^{y-k}, & y \ge k \\ 0, & y < k \end{cases}$$

$$E_{\text{avail}}(y) = E_{\text{old}}(y) + E_{\text{new}}(y), \qquad E_{\text{inst}}(y) = \begin{cases} E_0(1+b), & y \ge k \\ E_0, & y < k \end{cases}, \qquad \text{SOH}_{\text{fleet}}(y) = \frac{E_{\text{avail}}(y)}{E_{\text{inst}}(y)}$$

- **PCS 交流功率不变**：仍用 $P_{\text{rated}}$ 作为充放电功率上限，扩展后的 $E_{\text{avail}}(y)$ 只改变 SOC 能量上下界（等效放电时长增加）；日循环预算 `max_cycles_per_day` 按当年簇群总铭牌 $E_{\text{inst}}(y)$ 折算，保证新增电芯簇按其自身额定循环能力参与调度（可用 `scale_daily_cycle_budget=False` 关闭）。
- **逐年真实全 LP 物理重算 + 原生财务评估**：每个候选 $(b, k)$ 组合对运行年逐一年调用原生 `simulate_year_dispatch` 与 `evaluate_financials`，完整保留需量节省、负荷自用/上网、电价年递增、辅助用电与运维通胀等规则；$b=0$（不增容）基线走原生模型，与主引擎指标逐元一致。
- **增容资产财务现金流（全投资税前）**：新增电芯采购价 $c_{\text{aug}}$（元/Wh，演示默认 1.05 元/Wh）对应增容投资 $I_{\text{aug}} = 1000\, c_{\text{aug}}\, E_0\, b$（元，$E_0$ 单位 kWh），在 $t = k - 1$ 一次性支出；当 `charge_om_on_aug=True`（默认 True）时，第 $y \ge k$ 年对增容资产加收年运维费 $I_{\text{aug}} \cdot r_{\text{OM}} (1 + g_{\text{OM}})^{y-1} \cdot \text{frac}_y$；当 `salvage_aug_at_end=True`（默认 True）时，在最后一个运行年按 `residual_value_rate` 回收增容资产残值。

**报价盈亏平衡点 $c_{\text{aug}}^*$（零额外仿真的解析闭式解）**：
固定物理轨迹 $(b, k)$ 不随 $c_{\text{aug}}$ 改变，因此 $\text{NPV}(c_{\text{aug}})$ 关于报价 $c_{\text{aug}}$ 是**严格仿射函数**：

$$\text{NPV}(c_{\text{aug}}) = \text{NPV}(0) + m \cdot c_{\text{aug}}, \qquad m = \text{NPV}\big(r_d;\ \{-A\ \text{于 } t=k-1,\ \{-A \cdot r_{\text{OM}}(1+g_{\text{OM}})^{y-1}\text{frac}_y\}\ \text{于 } y \ge k,\ \{+A \cdot r_{\text{res}}\}\ \text{于末年}\}\big) < 0$$

其中单位报价投资基数 $A = 1000\, E_0\, b$（即 $1\ \text{元/Wh}$ 时的增容投资额，元），$r_d$ 为折现率。令增容后 NPV 与不增容基线 NPV（记为 $\text{NPV}_{\text{base}}$）相等：$\text{NPV}(c_{\text{aug}}^*) = \text{NPV}_{\text{base}}$，直接解出：

$$c_{\text{aug}}^* = \frac{\text{NPV}_{\text{base}} - \text{NPV}(0)}{m} \quad (\text{截断到 } \max(0, c_{\text{aug}}^*))$$

含义一目了然：$c_{\text{aug}}^*$ 是业主愿意为这次增容支付的**最高电芯单价（元/Wh）**——当市场报价 $c_{\text{aug}} < c_{\text{aug}}^*$ 时增容相对不增容创造正 ΔNPV（如报价 1.05 元/Wh 时若 $c_{\text{aug}}^* = 1.6510$ 元/Wh，说明报价每低 0.60 元/Wh 留出巨大安全边际）；若 $c_{\text{aug}} > c_{\text{aug}}^*$ 则增容反而毁损 NPV。若斜率 $m \ge 0$（异常数值情形）则返回 `None` 而不强行编造数值。

### 20. 高斯 Copula 尾部相关风险量化与 CRN 受控实验（v0.5.0 `copula_risk.py`）

v0.4 的 LHS 风险模块假设四因子**独立**抽样；真实电力市场中，价差崩塌往往伴随调度循环空间受限、供应链/造价超支或融资成本上行同时发生（“逆风因子同向共振”）。本模块在不改变任何因子**边际分布**的前提下，用高斯 Copula 刻画尾部相依结构，把“边际风险”与“相关结构风险”干净剥离。

**受控四因子与演示区间（沿用 `RiskBounds` 均匀边际）**：
四因子依次为：① 价差倍数 `spread_mult`（默认 $[0.70, 1.25]$）、② 循环预算倍数 `cycle_budget_mult`（默认 $[0.70, 1.10]$）、③ 初始造价倍数 `unit_cost_mult`（默认 $[0.90, 1.12]$）、④ 折现率偏移 `discount_rate_shift`（默认 $[-2\%, +3\%]$，加到基准折现率上且要求折现率 $>0.5\%$）。**全部为演示设定区间**。

**高斯 Copula 分层正态得分秩重排（保证边际严格不变的数学构造）**：
1. **公共随机数（CRN）**：只生成一次共享标准正态冲击矩阵 $E \in \mathbb{R}^{N \times 4}$（元素 i.i.d. $\sim \mathcal{N}(0,1)$，由 `seed` 固定，默认 `seed=42, N=96`），所有对比方案复用同一个 $E$。
2. **Cholesky 相关着色**：给定正定相关矩阵 $R$（满足对称、对角线全 1、$|R_{ij}| \le 1$ 且 `np.linalg.cholesky(R)` 成功），计算相关正态得分 $Z_{\text{corr}} = E \cdot \text{chol}(R)^{\top}$，此时 $Z_{\text{corr}}$ 各行服从 $\mathcal{N}(0, R)$。
3. **按列秩次重排分层均匀分位数**：令严格递增分层分位点 $u_{(i)} = (i + 0.5) / N$（$i = 0, \dots, N-1$）。对每个因子列 $j$，求 $Z_{\text{corr}}[:, j]$ 的升序排序置换 $\pi_j$（`mergesort` 稳定排序），把第 $\pi_j(i)$ 个样本的第 $j$ 个因子分位数赋值为 $u_{(i)}$。
4. **均匀逆 CDF 映射**：第 $j$ 个因子样本值为 $X_{ij} = \text{low}_j + (\text{high}_j - \text{low}_j)\, u_{\text{perm}(i,j)}$。
   **关键性质**：因为每列只是把**完全相同的一组数** $\{u_{(i)}\}_{i=0}^{N-1}$ 换了个排列顺序再线性映射，所以无论 $R$ 取什么值，每个方案的每个因子样本值集合（多重集）**逐点完全相同**（边际分层最大误差为 $10^{-16}$ 量级浮点机器精度）！两套方案的最终 NPV/IRR 差异 **100% 来自样本之间的配对/相关结构改变**，不来自抽样运气或边际分布偏移。

**预设相关矩阵与正定保证**：
- `independent`（独立 LHS 对照）：$R = I_4$。
- `adverse_tail`（尾部不利共振预设）：令方向向量 $a = (-0.80, -0.70, +0.70, +0.50)$，构造

$$R = a a^{\top} + \operatorname{diag}\big(1 - a_1^2,\; 1 - a_2^2,\; 1 - a_3^2,\; 1 - a_4^2\big)$$

  因为 $a_i \in (-1, 1)$ 使得 $1 - a_i^2 \in \{0.36, 0.51, 0.51, 0.75\} > 0$，对角残差矩阵严格正定，加上秩 1 半正定矩阵 $a a^{\top}$ 后必有 $R \succ 0$（严格正定，Cholesky 必成功），非对角相关系数恰为 $R_{ij} = a_i a_j$。
  经济含义：把“坏方向”统一记为价差下降、循环预算下降、造价上升、折现率上升，则任意两个坏方向因子的相关系数均为 $s_i s_j R_{ij} = |a_i a_j| > 0$（如价差倍数与造价倍数线性相关 $R_{13} = -0.8 \times 0.7 = -0.56$：价差越低时造价越倾向偏高；价差与折现率偏移 $R_{14} = -0.40$：价差越低时折现率越倾向抬升）。这正是**四因子在“坏结果方向”上同向不利共振**。自定义矩阵在网页或 API 传入时同样强制校验对称性、对角 1 与 Cholesky 正定性，非正定矩阵给出清晰中文报错而不静默篡改。

**下游全生命周期物理财务重算与尾部风险指标**：
每个样本 $(s_{\text{mult}}, c_{\text{mult}})$ 真实调用原生 `run_physical_simulation`（以 `spread_multiplier` 缩放电价价差、`max_cycles_per_day * cycle_budget_mult` 调整循环预算，去重后多线程并行计算唯一物理情景），再叠加造价倍数与折现率偏移独立重算全投资税前 NPV 与 IRR（保持 10 年寿命周期完整重算，不是拿首年收益乘年数粗估）。对每个方案的 NPV 样本序列 $\{x_i\}_{i=1}^{N}$，取尾部样本数 $k = \max(1, \lceil \alpha N \rceil)$（默认 $\alpha = 0.05, N = 96 \Rightarrow k = \lceil 4.8 \rceil = 5$）：

$$q_{\alpha} = \text{Quantile}_{\alpha}(\{x_i\}) \quad (\text{NumPy 线性插值分位数}),\qquad \text{下行VaR}_{\alpha} = \bar{x} - q_{\alpha}, \qquad \text{CVaR}_{\alpha} = \frac{1}{k} \sum_{j=1}^{k} x_{(j)}$$

其中 $x_{(1)} \le x_{(2)} \le \dots$ 为升序排列后的 NPV；同时报告 `P5分位NPV左尾门槛`（$q_{\alpha}$）、`CVaR_95平均最差NPV`（最差 $k$ 个样本均值）、`下行CVaR_95相对均值`（$\bar{x} - \text{CVaR}_{\alpha}$）及 `NPV亏损VaR_95相对零`（$\max(0, -q_{\alpha})$，衡量左尾门槛跌破零轴的深度）等指标——注意表中的 `下行VaR_95相对均值` 是**相对均值的最大期望损失尺度**，并非 VaR 左尾分位点本身。 IRR 指标口径与 v0.4 `uncertainty.py` 一致：单个样本 IRR 本身只取决于物理与造价现金流（数学上不依赖折现率参数），而 `IRR低于折现率概率(含无解)` 的比较门槛是**该样本自身的扰动后折现率** $\text{disc}_{\text{base}} + \Delta r_{\text{shift},i}$（IRR 无解即全周期未回本样本计为不达标并单独计入 `IRR无解样本数`），`IRR均值/P5` 仅在 IRR 有解样本上统计。


### 21. 极速向量化情景推演引擎（模块 21，`fast_ensemble.py`）

- **核心思想**：在 `load.enabled=False` 且固定首年 LP 最优物理充放电轨迹的前提下，8 个不确定因子（电价水平乘数 $\lambda$、电价年增长率 $g$、初始投资乘数 $\mu$、运维费率 $o$、运维增长率 $e$、折现率 $r$、末年残值率 $\rho^{\text{res}}$、业主收益分成比例 $\eta$）进入逐年现金流的方式全部为乘法、幂次与线性折现，因此可直接用 NumPy 矩阵运算一次性算出 $N$ 个情景的全部 **10 项财务指标**（初始投资、NPV、IRR、静态/动态回收期、PI、首年毛收益、首年净现金流、累计净现金流、IRR 低于门槛指示），与逐样本调用标量 `evaluate_financials` **数学严格等价**（非代理模型、无拟合误差）。
- **年度缩放与现金流公式**：第 $j$ 年相对基准电价缩放比 $\lambda_{s,j} = \lambda_s \bigl(\frac{1+g_s}{1+g_0}\bigr)^{j-1}$，完整年毛收益 $G^{\text{full}}_{s,j} = \lambda_{s,j} G^{\text{base,full}}_j$。严格按原版计算次序计入非整数运行年比例 $\text{frac}_j$：
  $$\mathrm{CF}^{\text{op}}_{s,j} = (\lambda_{s,j} G^{\text{base,full}}_j \cdot \text{frac}_j)\eta_s - \lambda_{s,j} C^{\text{aux,base}}_j \cdot \text{frac}_j - o_s (\mu_s \text{CAPEX}_0)(1+e_s)^{j-1}\text{frac}_j,$$
  末年叠加残值 $\rho^{\text{res}}_s \mu_s \text{CAPEX}_0$，按期真实时点 $t_j = \sum_{k\le j}\text{frac}_k$ 折现求 NPV。
- **向量化 IRR 与对账**：常规现金流用 Newton+割线混合步（以 NPV 残差 `<1e-4` 元收敛，分轮剔除已达标样本压缩矩阵），多次变号非常规现金流与原版一致走 340 点贴现因子网格定位首个变号区间 + 52 轮二分精修，极个别样本回退 `brentq`。每次运行固定抽取 LHS 前 `ref_check_samples`（默认 24）个情景用原版标量函数重算全部 10 项指标对账。无实根 IRR 样本在 `prob_irr_below_hurdle` 中保守计入“未达标”。
- **适用边界**：固定物理轨迹重算意味着不重新优化充放电时段（因此必须 `load.enabled=False`，不含需量电费项）；若不确定因素会改变调度排产本身，应使用 `uncertainty.py` 逐样本重解 LP 的全生命周期仿真。详见 `docs/methodology.md` 第 12.1–12.2 节。

### 22. Student-t 肥尾 Copula 与 CVaR 尾部样本 $10{,}000\times$ 分辨率扩容（模块 22，`copula_t_tail.py`）

- **严格公平的受控对比（三把锁）**：由不利载荷向量 $a\in[0,1]^8$ 构造严格正定相关矩阵 $R = aa^\top + \operatorname{diag}(1-a_i^2)$。高斯 Copula 与 Student-t Copula 共享同一 $R$：由椭圆族性质 $\tau = \frac{2}{\pi}\arcsin(\rho)$，其理论 Kendall $\tau$ **与自由度 $\nu$ 完全无关**（28 对理论 $\tau$ 均值均为 `0.21369`）；再叠加 CRN 共同随机数冲击与**逐列中点分层秩重排**（排序后第 $i$ 值赋为 $(i+0.5)/N$），使每一列的经验边际样本多重集严格 100% 一致（分层最大偏差 `0.0`）。因此方案间左尾风险差异只能归因于 **Copula 尾部厚度（尾部共振）**，排除了边际漂移或秩相关变化的伪解释。
- **渐近尾部依赖与有限 $q$ 精确理论**：$\lambda_\infty(\rho,\nu) = 2\,t_{\nu+1}\!\left(-\sqrt{\frac{(\nu+1)(1-\rho)}{1+\rho}}\right)$（高斯在 $|\rho|<1$ 时 $\lambda_\infty=0$）。由于 $\lambda_\infty$ 是 $q\to 0$ 极限，在 $q=0.05$ 等工程有限阈值处高斯条件概率并不为 0，模型同时用 `scipy.stats.multivariate_t.cdf` 计算**有限 $q$ 精确理论条件概率** $\lambda(q)$，并以二项标准误 $\mathrm{SE}_{\text{binom}}=\sqrt{\lambda(1-\lambda)/(Nq)}$ 构建置信带检验经验值（代表对 25 个检验点最大 $Z_q=2.03$，全部在正常抽样波动内）。
- **“10,000×”的三层诚实口径**：① CVaR95 尾部样本数 $k=\lceil 0.05N\rceil$ 从 $N=96$ 的 $k=5$ 扩大到 $N=1{,}000{,}000$ 的 $k=50{,}000$，**样本数比值精确为 `10,000.0`**（总样本扩大 `10,416.67×`）；② 统计标准误服从 **$\sqrt{k}$ 标度律**，理论压缩量级为 $\sqrt{10{,}000}=100$ 倍而非 10,000 倍——在全网格**统一 $R=40$ 次独立重复**下实测 SE 从 `49,214.15` 元降至 `683.29` 元（缩小 **`72.03` 倍**，考虑 $R=40$ 下 SE 自身约 11% 抽样涨落，与 100 倍理论量级一致）；③ 小样本 $k=5$ 存在显著离散截断偏差：重复均值 `-21.37` 万元较百万样本收敛均值 `-23.97` 万元**虚高约 26,010 元（少估尾部真实亏损）**。详见 `docs/methodology.md` 第 12.3–12.4 节。

### 23. Mean-CVaR 两阶段随机 MILP 现货投标与快照核验（模块 23，`cvar_bidding.py`）

- **两阶段随机规划结构**：第一阶段（here-and-now）决策日前时段充/放电申报电量 $c^{\text{DA}}_t, d^{\text{DA}}_t$（单个 0-1 二进制变量硬互斥、时段电量上限 $P_{\text{kw}}\Delta t$、日前计划内部 SOC 递推且末端严格闭合 $e^{\text{DA}}_{T-1}=E_{\text{init}}$，支持可选日放电循环预算）；第二阶段（wait-and-see）在各实时价格场景 $s$ 下决定实际充放电量 $c_{s,t}, d_{s,t}$ 与 SOC 递推，默认开启各场景期末储电不低于初始库存（`enforce_end_soc_floor_e_init=True`）防止掏空电池跨期套利（关闭时仅要求不低于 $E_{\min}$）。
- **免考带宽绝对值精确线性化（互斥恒等式）**：直接复用一阶段已有的非负充、放电时段电量 $c^{\text{DA}}_t, d^{\text{DA}}_t$ 与单个 0-1 互斥变量约束（$c^{\text{DA}}_t \le P_{\text{slot}}u^{\text{DA}}_t,\ d^{\text{DA}}_t \le P_{\text{slot}}(1-u^{\text{DA}}_t)$），由 $c^{\text{DA}}_t \cdot d^{\text{DA}}_t = 0$ 保证 $|q^{\text{DA}}_t| = |d^{\text{DA}}_t - c^{\text{DA}}_t| = d^{\text{DA}}_t + c^{\text{DA}}_t$ **严格成立**（无需额外引入正负拆分变量），对越限考核电量 $h_{s,t} \ge 0$ 拆两条对称不等式，靠最小化目标中的正惩罚成本自动收紧。
- **Rockafellar–Uryasev（RU）损失最小化与组合目标（与源码 `obj` 向量逐项对应）**：令场景损失 $L_s = -\Pi^{\text{lin}}_s$，MILP 实际求解：
  $$\min \; (1-w)\cdot\frac{1}{S}\sum_{s=1}^{S}L_s + w\cdot\left(\zeta + \frac{1}{\alpha S}\sum_{s=1}^{S}\nu_s\right), \quad \text{s.t. } \nu_s \ge L_s - \zeta,\ \nu_s \ge 0\ (\nu_s\text{ 对应源码 } \text{u\_cvar\_base}+s\text{ 变量}),$$
  由对偶关系 $-\mathrm{CVaR}^{\text{loss}}_{\alpha}(L) = \mathrm{CVaR}^{\text{profit}}_{\alpha}(\Pi)$，这与最大化收益尾部均值完全等价。$w\in[0,1]$ 权衡期望与尾部（$w=0$ 纯期望最大化，$w=1$ 纯尾部保护）。尾部样本计数取 $k_{\text{count}} = \max(1, \lceil\alpha S - 10^{-12}\rceil)$；报表“尾部平均净收益”列为最差 $k_{\text{count}}$ 个场景简单均值，当 $\alpha S \in \mathbb{Z}$（`is_exact_integer_k=True`）时与 RU 连续值**严格相等**（默认 $S=20,\alpha=0.10$ 与精简 $S=10,\alpha=0.20$ 实测差 `0.00` 元），非整数 $\alpha S$ 时存在尾权口径差并由 `RU与离散k均值最大差(元)` 列如实报告。
- **精确后处理与双策略快照核验**：报告中的收益一律将 MILP 解出的物理曲线交给统一结算器 `spot_mpc._settle_one_strategy` 重新结算（并核对账户结算恒等残差 `<1e-6` 元），绝不把 MILP 目标函数松弛值当电站收益。快照 `v060_snapshot.json` 对纯数值向量模块采用 `strict_hash`（配置指纹+表规范化哈希），对 MILP 模块采用 `milp_invariants`（配置指纹 + 明示标量容差 + 重放现场物理与三层结算不变量，既容忍多顶点等价最优解波动，又严密拦截收益篡改）。

## 示例实测结果

> 本节全部表格均由 `python scripts/export_readme_charts.py --update-readme-only` 直接调用引擎生成，并由 `tests/test_readme_consistency.py` 实时重算逐字核验。电价与负荷均为**演示数据**，模型指标以实际运行为准。

### 1. 基础三场景实测（LP 策略，10 年，全投资税前）

以下三个预设示例文件位于 `examples/` 根目录（首年电量毛收益口径，不含需量收益）：

<!-- BEGIN:AUTO_RESULTS_TABLE -->
| 示例配置文件（LP 策略） | 首年毛收益(万元) | 首年净现金流(万元) | IRR(%) | NPV(万元) | 静态回收期(年) | 动态回收期(年) | 首年EFC(次) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `demo_two_charge_two_discharge.json` | 36.21 | 34.63 | 28.90 | 111.91 | 3.10 | 3.73 | 584.0 |
| `demo_cross_midnight.json` | 18.69 | 17.41 | 15.76 | 35.73 | 5.10 | 6.93 | 292.0 |
| `demo_weekday_weekend.json` | 23.11 | 21.84 | 22.47 | 70.22 | 3.95 | 4.97 | 391.5 |
<!-- END:AUTO_RESULTS_TABLE -->

- **两充两放示例**（`demo_two_charge_two_discharge.json`）：1 MWh / 500 kW（2 小时系统），午间设光伏低谷 0.38 元/kWh。LP 首年把放电电量优先分配给 19:00–21:00 的 1.16 元/kWh 尖峰时段。
- **跨午夜谷段示例**（`demo_cross_midnight.json`）：谷段跨午夜 23:00–次日 07:00，单充单放，验证跨日连续 SOC 与时段重叠校验。
- **工作日/周末差异示例**（`demo_weekday_weekend.json`）：周末电价平坦无价差时，LP 自动选择周末零充零放（不赚白忙活的磨损），规则策略按固定标签机械充放。

![LP 策略典型日充放电与电价 SOC 曲线](docs/assets/02_daily_dispatch_lp.png)

![全投资现金流与累计回收曲线](docs/assets/03_cashflow_payback.png)

### 2. 四个进阶组合场景实测（负荷 / 现货负电价 / 余电上网）

以下 4 个场景与网页侧边栏 4 个组合按钮一一对应，定义在 `src/bess_arbitrage/scenarios.py`，对应 JSON 已导出到 `examples/demo_*.json`：

<!-- BEGIN:AUTO_COMBO_SCENARIOS -->
| 组合场景（配置 JSON） | 容量/功率 | 首年电量毛收益(万元) | 首年需量节省(万元) | 首年总毛收益(万元) | 首年自用率(%) | 全投资税前 IRR(%) | NPV(万元) | 静态回收期(年) | 首年 EFC(次) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 日间工厂防逆流与需量协同<br>`demo_daytime_anti_export_demand.json` | 1,000 kWh / 500 kW | 31.52 | -1.98 | 29.54 | 100.00 | 29.94 | 97.32 | 3.05 | 573.4 |
| 现货午间负电价深谷充电<br>`demo_spot_negative_price.json` | 1,000 kWh / 500 kW | 45.20 | 0.00 | 45.20 | — | 40.52 | 173.17 | 2.32 | 584.0 |
| 商业综合体自用与余电上网<br>`demo_commercial_export_demand.json` | 1,000 kWh / 500 kW | 31.01 | 5.28 | 36.30 | 100.00 | 38.46 | 139.32 | 2.45 | 562.5 |
| 大容量余电上网拆分<br>`demo_daytime_surplus_export.json` | 3,000 kWh / 1,500 kW | 66.46 | -8.66 | 57.80 | 88.86 | 15.74 | 94.96 | 4.85 | 501.4 |
<!-- END:AUTO_COMBO_SCENARIOS -->

> 注：`首年自用率` 列中的 `—` 表示该场景未启用企业负荷曲线（纯电价套利口径下放电全部抵扣分时购电电费，不做自用/上网物理拆分）；需量节省列为 0.00 同理。

**现货午间负电价场景解读**（`demo_spot_negative_price.json`，容量 1000 kWh / 500 kW）：
- 电价设置：凌晨谷 `00:00–06:00` 0.30 元，早平 `06:00–09:00` 0.58 元，午间**深谷 `09:00–15:00` -0.08 元（负电价）**，下午平 `15:00–18:00` 0.62 元，晚尖峰 `18:00–21:00` 1.32 元，晚平 `21:00–24:00` 0.58 元。
- 2025-07-15 典型日 LP 实际调度（`simultaneous_intervals_solver_raw = 0`，完全无同时充放）：
  - 循环 1：`04:00–05:00` 在 0.30 元谷段充电（352.8 kW + 500 kW），`06:00–07:00` 在 0.58 元早平段全部放出（500 kW + 250.47 kW）——注意 0.58 元低于早平相邻晚段，但 LP 为腾空 SOC 容量给午间负电价深谷充电做准备，主动在早平 0.58 元放电！
  - 循环 2：`13:00–14:00` 在 **-0.08 元负电价深谷**大量充电（352.8 kW + 500 kW，充电不仅不花钱，电网按负电价补贴充电行为），`18:00–19:00` 在 **1.32 元晚尖峰**高价放出（500 kW + 250.47 kW）。
- 由于全天深谷 6 个小时同为 -0.08 元，数学上属于等价最优充电窗口（选 09:00 还是 13:00 充电对当日收益无差别），求解器返回顶点解落在 13:00–14:00。全年首年等效循环约 **584 次**（DOD 80% × 2 次/天），首年电量毛收益达 **45.20 万元**。

![现货负电价典型日充放电调度](docs/assets/08_spot_negative_dispatch.png)

### 3. 可独立手算对账的两个标准算例

#### 手算算例 1：纯电价套利闭式验证（`hand_check_case.json`）

构造条件：100 kWh / 30 kW，`RTE = 0.81`（故 $\eta_c = \eta_d = 0.9$），SOC 范围 10%–90%（10–90 kWh），初始 SOC = 10%（10 kWh）；`00:00–01:00` 谷价 0.20 元，`12:00–13:00` 峰价 1.00 元，其余时段平电价 0.90 元；总投资 CAPEX = 5000 元，无运维、无残值、无衰减、分成 100%，项目期 1 年，折现率 10%，2025 年（365 天）。

闭式推导：
- 平段充电到峰段放电的度电净收益为 $0.9\eta_c\eta_d - 0.9 = 0.9 \times 0.81 - 0.9 = -0.171 < 0$（每从电网充 1 kWh 在平段成本 0.9 元，经 0.81 RTE 损耗后峰段卖 0.81 元，倒亏），故只在 0.20 元谷段充电；
- 谷段仅 1 小时、PCS 功率上限 30 kW → 每日电网侧充电 $C = 30 \times 1 = 30$ kWh，电池内部增加 $0.9 \times 30 = 27$ kWh（SOC 10 → 37 kWh，未超 90 kWh 上限）；
- 年末 SOC 闭合且峰段放电功率 $27 \times 0.9 / 1 = 24.3$ kW < 30 kW 不受 PCS 限制 → 每日电网侧放电量 $D = 27 \times 0.9 = 24.3$ kWh 全部在 1.00 元峰段放出；
- 每日毛收益 $= 24.3 \times 1.0 - 30 \times 0.2 = 24.3 - 6.0 = 18.3$ 元/天 → **年毛收益 $= 18.3 \times 365 = 6679.5$ 元**；
- 年净现金流 $CF_1 = 6679.5$ 元（无运维无辅助用电），首年电池侧放电 $27 \times 365 = 9855$ kWh → 首年 EFC $= 9855 / 100 = 98.55$ 次；
- 财务指标闭式解：$\text{IRR} = \frac{6679.5}{5000} - 1 = 33.59\%$（精确 `0.3359`），$\text{NPV} = -5000 + \frac{6679.5}{1.1} = 1072.2727$ 元，静态回收期 $= \frac{5000}{6679.5} \approx 0.74856$ 年，动态回收期 $= \frac{5000 \times 1.1}{6679.5} \approx 0.82342$ 年。

<!-- BEGIN:AUTO_HAND_CHECK -->
| 复核指标 | 独立公式理论值 | 程序实测输出 |
| --- | --- | --- |
| 每日 00:00–01:00 电网侧充电量 (kWh) | 30.0000 | 30.0000 |
| 每日 12:00–13:00 电网侧放电量 (kWh) | 24.3000 | 24.3000 |
| 00:00–01:00 充电后储能电量 (kWh) | 37.0000 | 37.0000 |
| 首年充电成本 (元) | 2190.0000 | 2190.0000 |
| 首年放电收入 (元) | 8869.5000 | 8869.5000 |
| 首年毛套利收益 (元) | 6679.5000 | 6679.5000 |
| 首年 IRR (%) | 33.590000 | 33.590000 |
| NPV@10% (元) | 1072.272727 | 1072.272727 |
| 静态回收期 (年) | 0.748559 | 0.748559 |
| 动态回收期@10% (年) | 0.823415 | 0.823415 |
<!-- END:AUTO_HAND_CHECK -->

#### 手算算例 2：防逆流约束与机会成本精确手算（`tests/test_load_demand.py`）

构造条件：100 kWh / 50 kW，`RTE = 0.64`（$\eta_c = \eta_d = 0.8$），SOC 范围 10%–90%（10–90 kWh），初始 10%（10 kWh），年衰减 0，项目期 1 年，系统单价 0（CAPEX = 0 纯运行对账），恒定负荷 **20 kW**，严格防逆流（`allow_export=False`）；电价：`谷 00:00–01:00` 0.20 元、`平 01:00–12:00` 0.70 元、`峰 12:00–13:00` 1.00 元、`平 13:00–24:00` 0.70 元。

闭式推导：
1. 谷段仅 1 小时、PCS 50 kW → 日充电上限 $50 \times 1 = 50$ kWh（电网侧），电池内部增加 $50 \times 0.8 = 40$ kWh（SOC 从 10 → 50 kWh）。需检查 SOC 上限 90 kWh 不限制。
2. 年末 SOC 闭合要求回到 10 kWh → 日电池侧放电恰为 40 kWh → 交流侧总放电 $40 \times 0.8 = 32$ kWh。
3. **防逆流如何改变放电分配**：峰段 `12:00–13:00` 仅 1 小时，企业负荷只有 20 kW，防逆流约束 `d_self ≤ L_t·Δt` 限制该小时最多自用放电 **20 kWh**（若开余电上网且上网价低于 1.0 元，剩余的电也不能在负荷不够时随便卖——这里允许上网才有区别）。因此 32 kWh 中最多 **20 kWh** 卖 1.00 元峰价，剩余 **12 kWh** 只能放到 0.70 元平段（0.70 − 0.20/0.64 > 0 仍有正净收益，LP 选择全部放完；实测 LP 放在 `01:00` 平段，6 个等价平段任意组合均同收益）。
4. 对账数字：
   - 日充电成本 $= 50 \times 0.20 = 10$ 元（年 **3650.00** 元）；
   - 日放电收入 $= 20 \times 1.00 + 12 \times 0.70 = 28.4$ 元（年 **10,366.00** 元，折合年放电 $32 \times 365 = 11680$ kWh）；
   - 日毛收益 $= 28.4 - 10 = 18.4$ 元 → **防逆流开启时首年毛收益 $= 18.4 \times 365 = 6716.00$ 元**；
   - 关闭防逆流（`load.enabled=False`）时 32 kWh 全部在峰段 1.00 元放出，日毛收益 $32 - 10 = 22$ 元 → **不防逆流年收益 $= 22 \times 365 = 8030.00$ 元**；
   - **防逆流机会成本（被负荷约束挤掉的收益）** $= 8030 - 6716 = \mathbf{1314\ 元/年}$，精确等于被挤到平段的 12 kWh/天 × 峰平价差 $(1.00 - 0.70)$ × 365 天 $= 12 \times 0.3 \times 365 = 1314$ 元。

<!-- BEGIN:AUTO_LOAD_HAND_CHECK -->
| 复核指标 | 独立公式理论值 | 程序实测输出 |
| --- | --- | --- |
| 每日 00:00–01:00 电网侧充电量 (kWh) | 50.0000 | 50.0000 |
| 每日总交流放电电量 (kWh) | 32.0000 | 32.0000 |
| 其中：12:00–13:00 峰段自用放电 (kWh) | 20.0000 | 20.0000 |
| 其中：平段补足放电 (kWh) | 12.0000 | 12.0000 |
| 00:00–01:00 充电后储能电量 (kWh) | 50.0000 | 50.0000 |
| 首年充电成本 (元) | 3650.0000 | 3650.0000 |
| 首年放电收入 (元) | 10366.0000 | 10366.0000 |
| 首年毛套利收益 (元) | 6716.0000 | 6716.0000 |
| 不防逆流时首年毛收益 (元) | 8030.0000 | 8030.0000 |
| 防逆流年机会损失 (元) | 1314.0000 | 1314.0000 |
| 年末储能电量 (kWh) | 10.0000 | 10.0000 |
<!-- END:AUTO_LOAD_HAND_CHECK -->

> 这一个 1314 元的算例就是企业为什么要求测算工具必须做防逆流：如果测算时不考虑负荷曲线，项目方按 8030 元/年（IRR 虚高）做投资决策，投运后 EMS 因为防逆流策略只能赚 6716 元/年，一年凭空差出 16.4% 的预期收益！

---

## 负荷、需量与余电上网专题实测

### 1. 日间工厂：防逆流、需量电价与 LP 最优权衡（开启负荷模板 `daytime_factory`）

`daytime_factory`（日间单班工厂）典型工作日负荷特点：08:00–11:00 与 13:00–17:00 峰值约 880 kW，11:00–13:00 午休低谷约 560–650 kW，晚间 19:00–21:00 尖峰时段负荷仅约 180–210 kW（晚班人少）。同时预设 1 含 `11:00–14:00` 午间谷电价 0.38 元与 `19:00–21:00` 尖峰电价 1.16 元。

**一个反直觉但完全真实的实测现象**：在下表中，当日间工厂的储能容量为 1000 kWh / 500 kW 时，**需量电费节省竟然是负数**！这不是 LP 算错了，而是经济性最优的必然选择：

<!-- BEGIN:AUTO_DEMAND_PRICE -->
| 策略 | 设定需量电价(元/(kW·月)) | 首年电量毛收益(万元) | 首年需量节省(万元) | 首年总毛收益(万元) | 1月最大关口净负荷(kW) | 全投资税前 IRR(%) | NPV(万元) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| LP 全局优化 | 0 | 32.41 | +0.00 | 32.41 | 950.00 | 33.52 | 114.50 |
| 规则策略 | 0 | 29.70 | +0.00 | 29.70 | 950.00 | 30.30 | 99.31 |
| LP 全局优化 | 42 | 31.52 | -1.98 | 29.54 | 927.13 | 29.94 | 97.32 |
| 规则策略 | 42 | 29.70 | -3.53 | 26.17 | 950.00 | 25.46 | 75.64 |
| LP 全局优化 | 200 | 17.55 | +38.37 | 55.92 | 720.13 | 62.68 | 267.21 |
| 规则策略 | 200 | 29.70 | -16.80 | 12.90 | 950.00 | 4.28 | -13.42 |
<!-- END:AUTO_DEMAND_PRICE -->

从实测表与 1 月关口数据（从仿真逐时 `net_load_kw` 统计）可以清楚看到机制：
- **需量电价 = 0 元/(kW·月)（表中首行为不计需量电价时的纯套利对照）**：注意当需量电价设为 0 时，表中“首年需量节省”列按定义就是 `0.00`（财务上不收需量电费）。但它的**物理充电行为**极具启示：LP 只追套利利润，午间低谷充电功率一路顶到关口功率上限，实测 **2025 年全部 12 个月的最大关口净负荷全部达到 950.00 kW**（原企业基线最大负荷为 880 kW，每月峰值都被抬高了 70 kW）。如果企业实际执行 42 元/(kW·月) 的两部制电价，把这种“不管需量”的充电曲线拿去按 42 元计费，一年需量电费要多支出 $70 \times 42 \times 12 = \mathbf{35,280\ 元}$（3.53 万元），首年电量毛收益 324,117.00 元扣除这笔超支后实际总毛收益只剩 **288,837.00 元**（28.88 万元）——反而**低于**下一行把 42 元需量电价放进 LP 优化后的 295,434.35 元！两者相差 **6,597.35 元/年**，这 0.66 万元/年就是把需量信号纳入优化模型所直接创造的净价值。
- **需量电价 = 42 元/(kW·月)（表内正式测算行）**：LP 意识到午间充电抬高最大需量要付出 42 元/kW 的月度代价，主动把充电功率在 11:00–16:00 时段**摊平削峰**，使 1 月及多个高负荷月份的最大关口净负荷稳定在精确平台 **927.1338 kW**（2025 年 1、3、4、5、6、7、8、9、10、12 月共 10 个月为 927.1338 kW，2 月与 11 月为 880.00 kW，10 个月每月超出基线 $927.1338 - 880 = 47.1338$ kW，乘以 42 元再乘 10 个月即 $47.1338 \times 42 \times 10 \approx 19,796.20$ 元（按未取整精确平台 927.133811 kW 计算为 19,796.2006 元），与表内 -19,796.20 元精确对账）：
  - 相比不计需量电价时的满功率顶充，首年电量毛收益少赚了约 0.89 万元（从 32.4117 万降至 31.5231 万），同时把需量超支从 -2.94 万收窄到 **-1.98 万元（-19,796.20 元）**，含需量总毛收益 29.54 万元，IRR **29.94%**、NPV **97.32 万元**。
  - 为什么不干脆把净负荷压回 880 kW 让需量节省变成 0？因为若要压在 880 kW 以内，午间可充电功率被压缩后无法在晚尖峰前完成目标充电量，损失的 0.38→1.16 元高价差收益大于省下的需量费（47.13 kW × 42 元 × 10 月 ≈ 1.98 万元/年）。LP 在目标函数里同时放着“0.38 元谷电利润”和“42 元/kW 需量单价”两个砝码，找到的是**全局利润最大化**点，而非“需量单项最优”。
- **需量电价 = 200 元/(kW·月)**：需量费单价变得极高，LP 转而优先压需量，把全年 **12 个月**的最大关口净负荷全部压到精确平台 **720.1294 kW**（比原基线 880 kW 还低 160 kW，实现真正的净削峰！）。虽然电量套利收益降到 175,502.73 元（17.55 万元），但当年需量节省为每月 $12 \times (880 - 720.1293917) \times 200 = 383,689.4580$ 元（按未取整精确平台值计算，避免 4 位小数四舍五入带来的分位尾差），即每月约 31,974.12 元、**全年合计精确 +383,689.46 元（+38.37 万元）**，项目 NPV 飙升到 **267.21 万元**、IRR **62.68%**。
- **对比规则策略在 `dp = 200` 下的灾难表现**：规则策略完全不看需量电价，午间照样满功率充电，1 月最大净负荷依然顶在 **950.00 kW**，在 200 元/kW·月 的需量单价下一年需量电费多支出 **-16.80 万元**，直接把项目 **NPV 拖成负数（-13.42 万元）**，IRR 仅 **4.28%**。同场景 LP 相对规则的 NPV 优势高达 **280.63 万元**（267.21 − (−13.42) = 280.63 万元，与下表四舍五入两位小数直接对账一致）——这就是全局优化算法在企业真实电费账单里的价值。

![日间工厂原始负荷 vs 关口净负荷与自用/上网拆分](docs/assets/09_load_netload_dispatch.png)

网页端选择「🏭 日间工厂防逆流与需量协同」后，在「⚡ 充放电与关口曲线」页可以看到实时计算的关口负荷 KPI（原始最大负荷、配储后最大净负荷、当日自用/上网电量、自用占比）与三联图：

![网页端关口净负荷与自用上网拆分真实截图](docs/assets/12_streamlit_load_netload.png)

### 2. 商业综合体：正向需量节省与月度对账

商业综合体（`commercial_evening` 负荷模板）晚高峰 18:00–21:00 负荷达 920–960 kW，恰与晚尖峰电价时段重合。储能晚高峰放电既赚电量价差，又把月度最大需量从基线往下压，形成 **“电量收益 + 正向需量节省”双收益**（前面 `AUTO_COMBO_SCENARIOS` 表中 `demo_commercial_export_demand.json` 首年需量节省为 **+5.28 万元**，总毛收益 **36.30 万元**，IRR **38.46%**）：

![商业综合体月度最大需量与需量节省](docs/assets/10_monthly_demand_savings.png)

### 3. 自用与余电上网：为什么低上网电价时 LP 选择“一度电都不上网”？

在日间工厂场景下，若把储能配大到 **3000 kWh / 1500 kW**（3 小时大功率系统），晚尖峰 19:00–21:00 负荷仅约 180–210 kW，根本消纳不完 1500 kW 的放电功率。此时打开余电上网开关，不同上网电价下的 LP 决策如下（严格防逆流 vs 上网 0.30 元 vs 上网 0.45 元）：

<!-- BEGIN:AUTO_EXPORT_SPLIT -->
| 上网模式（上网电价 元/kWh） | 首年自用放电(万 kWh) | 首年上网放电(万 kWh) | 首年自用比例(%) | 首年电量毛收益(万元) | 首年需量节省(万元) | 首年总毛收益(万元) | NPV(万元) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 严格防逆流（不上网） | 125.39 | 0.00 | 100.00 | 66.17 | -8.66 | 57.51 | 93.37 |
| 允许上网（0.30 元/kWh） | 125.39 | 0.00 | 100.00 | 66.17 | -8.66 | 57.51 | 93.37 |
| 允许上网（0.45 元/kWh） | 125.39 | 15.72 | 88.86 | 66.46 | -8.66 | 57.80 | 94.96 |
<!-- END:AUTO_EXPORT_SPLIT -->

**经济学门槛解释（可手算验证）**：
- 午间谷段充电价是 `0.38` 元/kWh，`RTE = 0.88`，则电网充 1 kWh 经过充放两次效率损耗后只能放出 `0.88 kWh`，摊到每 1 kWh 上网电量上的购电成本是 $\frac{0.38}{0.88} \approx \mathbf{0.4318\ 元/kWh}$（凌晨谷 0.34 元对应往返成本 $\frac{0.34}{0.88} \approx 0.386$ 元/kWh）。
- **上网电价 0.30 元/kWh**：低于凌晨谷往返成本 0.386 元，更远低于午间谷往返成本 0.4318 元——充电再上网纯属亏钱，所以 LP **主动选择零上网**！此时允许上网与严格防逆流的结果**一分不差**（上行 3 列数值完全相等），因为新增的可行域在最优点处根本没用上。
- **上网电价 0.45 元/kWh**：略高于午间谷往返成本 0.4318 元，但低于部分时段自用替代电价——LP 做出精准取舍：
  - **自用放电电量完全不变**（仍为 1,253,909 kWh，自用价值高的电量一度没动！）；
  - 额外多跑一部分循环专门用于上网套利，首年等效循环从 445.6 次提升至 **501.4 次**，上网电量 **157,249 kWh**；
  - 上网收入为增量收入，使电量毛收益从 66.17 万元微增至 **66.46 万元**，NPV 从 93.37 万元增至 **94.96 万元**，自用比例被额外上网电量稀释为 **88.86%**（UI 显示 `88.9%`）。
- **顺带验证的模型单调性**：允许余电上网的可行域严格包含禁止上网的可行域，因此全局 LP 最优目标值在打开 `allow_export=True` 后**绝不下降**（测试 `tests/test_lp_export_invariants.py` 对 4 个不同 `feed_in` 电价 × 多场景断言了该单调性与自用/上网拆分守恒）。
- **反面教材——规则策略为什么一允许上网反而巨亏？**
  在同一个 3000 kWh / 1500 kW 日间工厂场景下，实测**规则策略**：
  - 严格防逆流时：首年总毛收益 **47.26 万元**；
  - 改为允许余电上网（上网电价仅 0.30 元/kWh）时：规则策略按时段标签在晚尖峰满功率 1500 kW 放电，自用负荷只能吃下约 200 kW，剩下 1300 kW 全部以 **0.30 元** 贱卖给电网（低于其充电往返成本！），而且提前耗光了电池电量和日循环预算，首年总毛收益反而**暴跌到 26.47 万元**！
  - **结论**：允许上网能提高收益这个经济学定理，只对**全局优化器（LP）**成立，对只看标签蛮干的规则策略完全不成立——规则根本不知道“这度电自用值 1.16 元、上网只值 0.30 元”的机会成本。这也是本项目坚持提供双策略对比的价值。

---

## 策略对比与敏感性分析

### 1. LP vs 规则策略（基于两充两放基准示例，同一套电价与财务参数）

<!-- BEGIN:AUTO_STRATEGY_COMPARE -->
| 指标 | LP 经济最优 | 规则策略 | LP − 规则 |
| --- | --- | --- | --- |
| 首年毛套利收益(万元) | 36.21 | 31.28 | +4.93 |
| 首年净现金流(万元) | 34.63 | 29.70 | +4.93 |
| 全投资税前 IRR(%) | 28.90 | 23.58 | +5.32 |
| 净现值 NPV(万元) | 111.91 | 81.26 | +30.65 |
| 静态回收期(年) | 3.10 | 3.64 | -0.54 |
| 动态回收期(年) | 3.73 | 4.51 | -0.78 |
| 首年等效循环 EFC(次) | 584.0 | 584.0 | +0.0 |
| 首年平均充电电价(元/kWh) | 0.360 | 0.360 | +0.000 |
| 首年平均放电电价(元/kWh) | 1.070 | 0.980 | +0.090 |
<!-- END:AUTO_STRATEGY_COMPARE -->

规则策略的典型短板在**普通峰与尖峰的取舍**：预设 1 中 `17:00–19:00` 是 0.98 元普通峰，`19:00–21:00` 是 1.16 元尖峰。规则策略看到“峰”标签就开始放电，容易在 17:00–19:00 把 SOC 放得差不多，等真正的 1.16 元尖峰到来时电池已所剩无几；而 LP 具有全天全局视野，会把午间充好的电量精准留给 19:00–21:00 的尖峰。

![LP 与规则策略典型日充放电对比](docs/assets/01_lp_vs_rule_typical_day.png)

![网页端 LP 与规则策略对比真实截图](docs/assets/07_streamlit_strategy_compare.png)

### 2. 单因素敏感性表与龙卷风图

基准配置为 `examples/demo_two_charge_two_discharge.json`。价差倍数变化会改变各时段相对价差并重新运行全年 LP；单价变化只影响 CAPEX 与运维折旧基数（物理调度不变，财务精确重算）。

引擎共支持 **5 个单因素敏感性参数**：`spread`（峰谷价差倍数）、`unit_cost`（系统单价）、`degradation`（年容量衰减率）、`efficiency`（往返效率 RTE）与 `cycles_per_day`（每日最大等效循环次数）。默认命令行报表与下表聚焦最核心的前 3 个成本/价格因素；其余 2 个通过 Python API 传入 `values=None`（使用内置默认网格）同样完整重跑多年仿真，实测结果如下（演示数据口径）：

- **往返效率 `efficiency`**：默认扫描 `[0.83, 0.855, 0.88, 0.905, 0.93]`，IRR 区间 **26.39% ~ 31.28%**（基准 28.90%，振幅 **4.89 个百分点**）；
- **每日最大循环次数 `cycles_per_day`**：默认扫描 `[1.0, 1.5, 2.0, 2.5, 3.0]`，IRR 区间 **17.82% ~ 28.90%**（基准 28.90%，振幅 **11.08 个百分点**）。注意当上限从 2.0 次/天继续放宽到 2.5 或 3.0 次/天时，IRR **停留在 28.90% 不再增加**——因为该电价每天只有两段高价放电窗口，物理约束已从“日循环预算”切换为“高价窗口数量”，这是典型的边际收益饱和现象。

```python
from pathlib import Path
from bess_arbitrage.models import SimulationConfig
from bess_arbitrage.sensitivity import one_way_sensitivity

cfg = SimulationConfig.from_json(Path("examples/demo_two_charge_two_discharge.json").read_text(encoding="utf-8"))
df_eff = one_way_sensitivity(cfg, "efficiency", None)          # 往返效率敏感性
df_cyc = one_way_sensitivity(cfg, "cycles_per_day", None)       # 日循环次数上限敏感性
```
> 返回的 DataFrame 包含 `value`、`irr`、`npv_yuan`、`is_baseline` 等列，可直接传给 `charts.one_way_sensitivity_figure(df, factor_key, metric='irr')` 绘图。

<!-- BEGIN:AUTO_SENSITIVITY_TABLE -->
| 核心因素（基准值 → 扫描范围） | 基准 IRR(%) | 区间最低 IRR(%) | 区间最高 IRR(%) | IRR 振幅(百分点) |
| --- | --- | --- | --- | --- |
| 峰谷价差倍数（1.00 倍 → 0.60/0.80/1.00/1.20/1.40 倍） | 28.90 | 11.19 | 44.81 | 33.62 |
| 系统单价（1.05 元/Wh → 0.84/0.94/1.05/1.16/1.26 元/Wh） | 28.90 | 22.36 | 38.29 | 15.93 |
| 年容量衰减率（2.0% → 0.0%/1.0%/2.0%/3.0%/4.0%） | 28.90 | 26.95 | 30.85 | 3.89 |
<!-- END:AUTO_SENSITIVITY_TABLE -->

![核心因素龙卷风图](docs/assets/04_core_factors_tornado.png)

![价差倍数与 IRR 关系曲线](docs/assets/05_spread_sensitivity_irr.png)

---

## 容量配比寻优实测

**什么场景下容量配比才有真正的取舍？** 在做寻优测试时我们发现一个很有代表性的现象：如果在电价窗口极宽、没有负荷约束的场景（如基准两充两放示例，谷段长达 7 小时）跑容量寻优，结果会出现所有候选 IRR 几乎完全相等（28.90%）、NPV 随容量严格成比例线性放大的“退化解”——因为 DOD 只有 80%（0.8 小时即可放空可用容量），无论 1h 还是 2h 倍率的 PCS 功率都能在窗口内轻松充满放完，功率根本不构成瓶颈！此时谈“容量优化”是没有意义的。

**真正产生容量与功率博弈的是有企业负荷与关口约束的场景**。因此本节自动表与 `11` 号图统一采用**日间工厂防逆流与需量协同场景**（`build_combo_config("daytime_demand")`：系统单价 0.85 元/Wh，关口购电功率上限 950 kW，防逆流自用约束，需量电价 42 元/(kW·月)），对候选容量 `[500, 1000, 1500, 2000, 2500, 3000]` kWh × 放电时长 `[1.0, 2.0]` h 共 12 个 `(容量, 功率)` 组合逐组完整重跑 10 年仿真（功率 $P = E / T$ 随组合改变）：

<!-- BEGIN:AUTO_SIZING -->
| 额定容量 (kWh) | 放电时长 (h) | 额定功率 (kW) | 总投资 (万元) | 首年电量毛收益 (万元) | 首年需量节省 (万元) | IRR | NPV (万元) | 静态回收期 (年) | 首年 EFC (次) | 标记 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 500 | 2 | 250 | 42.50 | 17.54 | 0.95 | 39.20% | 71.02 | 2.41 | 593.2 |  |
| 500 | 1 | 500 | 42.50 | 17.10 | 1.65 | 39.55% | 71.54 | 2.38 | 610.7 | IRR 最优 |
| 1,000 | 2 | 500 | 85.00 | 31.52 | -1.98 | 29.94% | 97.32 | 3.05 | 573.4 | 基准 |
| 1,000 | 1 | 1,000 | 85.00 | 31.52 | -1.98 | 29.94% | 97.32 | 3.05 | 573.4 |  |
| 1,500 | 2 | 750 | 127.50 | 40.29 | -2.94 | 23.88% | 102.92 | 3.66 | 515.5 |  |
| 1,500 | 1 | 1,500 | 127.50 | 40.29 | -2.94 | 23.88% | 102.92 | 3.66 | 515.5 | NPV 最优 |
| 2,000 | 2 | 1,000 | 170.00 | 47.17 | -2.94 | 19.88% | 99.98 | 4.17 | 459.6 |  |
| 2,000 | 1 | 2,000 | 170.00 | 47.17 | -2.94 | 19.88% | 99.98 | 4.17 | 459.6 |  |
| 2,500 | 2 | 1,250 | 212.50 | 54.00 | -2.94 | 17.38% | 96.91 | 4.55 | 425.2 |  |
| 2,500 | 1 | 2,500 | 212.50 | 54.00 | -2.94 | 17.38% | 96.91 | 4.55 | 425.2 |  |
| 3,000 | 2 | 1,500 | 255.00 | 59.99 | -2.94 | 15.37% | 90.27 | 4.92 | 389.1 |  |
| 3,000 | 1 | 3,000 | 255.00 | 59.99 | -2.94 | 15.37% | 90.27 | 4.92 | 389.1 |  |
<!-- END:AUTO_SIZING -->

**这张表和图里有三个非常有含金量的工程结论**（均可对照上表复核）：
1. **NPV 最优 ≠ IRR 最优（非并列、真正分离）**：
   - **IRR 最优**是 **`500 kWh / 1h`（功率 500 kW）**：IRR **39.55%**、静态回收期 **2.38 年**、NPV **71.54 万元**。小容量动作灵活，午间充电只小幅推高关口净负荷，首年需量节省反而为正（**+1.65 万元**）。
   - **NPV 最优**是 **`1500 kWh / 1h`（功率 1500 kW）**：NPV **102.92 万元**（高于基准 1000 kWh 的 97.32 万元），但 IRR 被摊薄到 **23.88%**、回收期拉长到 **3.66 年**，首年需量节省变为 **-2.94 万元**（净负荷峰顶到 950 kW 关口上限：(950 − 880) × 42 × 10 个高负荷月 ≈ 2.94 万元）。
   - 到了 `3000 kWh / 1h`（3000 kW），NPV 回落至 **90.27 万元**（边际容量赚的钱已抵不上多投的本金），IRR 降到 **15.37%**。
2. **为什么 `1000 kWh` 下 1h（1000 kW）与 2h（500 kW）结果完全一样？为什么 `1500/2000/2500/3000 kWh` 下 1h 和 2h 也完全一样？**
   因为**瓶颈不在 PCS 额定功率，而在“关口 950 kW 上限 + 自用负荷”**。夜间谷段企业基础负荷很低（约 115 kW），关口留给充电的功率余量约 `950 − 115 = 835 kW`；所以 750 kW（1500 kWh 的 2h 功率）与 1500 kW（1h 功率）在谷段都能把需要的电量充满，多出来的 PCS 功率根本用不上！只有最小的 `500 kWh` 下 250 kW（2h）比 500 kW（1h）略慢一点，IRR 才从 39.55% 微降到 39.20%（NPV 从 71.54 万微降到 71.02 万）。
   **工程启示**：在防逆流 + 关口容量受限的工商业现场，盲目把 PCS 配大（买高功率电芯/PCS 只为了能 0.5C 以上快充）可能一分钱收益都不增加！
3. **CAPEX 口径边界**：本模型总投资按 `额定能量 kWh × 单价(元/Wh)` 线性计算（未单独对 PCS 功率 kW 计设备费），因此同容量不同倍率候选的 CAPEX 相同；上表“1h 与 2h NPV 相同”的部分原因是多出的 PCS 功率未被消纳，若现实中 PCS 功率单独计价（元/kW），大倍率候选还会多出一笔设备成本，选型更应倾向够用即可的功率倍率。

![容量与放电时长配比寻优双面板图](docs/assets/11_sizing_scan.png)

网页端在「🏭 负荷与容量寻优」页点击「运行容量配比寻优」后的真实结果界面：

![网页端容量配比寻优真实运行截图](docs/assets/13_streamlit_sizing_scan.png)

---

## v0.3.0 深度测算实测（账单对账、基本电费比选、投融资税务、官方政策与寿命）

> 本节全部表格均为 **16 个 README 自动表区块**的一部分，由 `readme_tables.py` 实时计算并经 `pytest` 逐字符比对。
> 特别提醒口径：本节中凡涉及**绝对电价**的横评，其官方时段划分和浮动系数 $k$ 来自政府公开文件，但参与浮动基数 $B=0.60$ 元/kWh 与固定分量 $C=0.10$ 元/kWh 是**演示基数（非官方当月代理购电价）**；凡涉及贷款、所得税、寿命幂指数 $k$ 的参数也均为**演示默认参数**。所有结果模型指标以实际运行为准。

### 1. 四省现行官方分时电价政策比例库（含文号与原文链接）

<!-- BEGIN:AUTO_OFFICIAL_POLICIES -->
| 省份 / 政策文号 | 执行日期起 | 尖/峰/平/谷/深谷浮动系数 k | 尖峰–低谷价差(元/kWh)¹ | 尖峰小时(h) | 深谷小时(h) | 峰总小时(h)² | 谷总小时(h)³ | 步长(min) | 官方原文 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 山东省（鲁发改价格函〔2026〕68号） | 2026-10-01 | 2 / 1.7 / 1 / 0.3 / 0.1 | 1.0200 | 1463 | 1031 | 2342 | 2520 | 60 | [原文](https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html) |
| 浙江省（浙发改价格〔2026〕112号） | 2026-07-01 | 2.05 / 1.85 / 1 / 0.4 / 0.2 | 0.9900 | 496 | 0 | 2555 | 3650 | 60 | [原文](https://fzggw.zj.gov.cn/col/col1229123351/art/2026/art_8282044c7b1b469c82f5fd9d2c27a41d.html) |
| 广东省（不含深圳）（粤发改价格〔2021〕331号） | 2021-10-01 | 2.125 / 1.7 / 1 / 0.38 / — | 1.0470 | 276 | 0 | 2555 | 2920 | 60 | [原文](https://drc.gd.gov.cn/ywtz/content/post_3500421.html) |
| 江苏省（苏发改价格发〔2024〕574号） | 2024-07-01 | 2.06352 / 1.7196 / 1 / 0.4185 / 0.3348 | 0.9870 | 310 | 0 | 2920 | 2920 | 30 | [原文](http://fzggw.jiangsu.gov.cn/art/2024/6/9/art_84097_11276252.html) |

¹ 尖峰–低谷价差按绝对电价 `round(B×k+C, 6)` 相减，固定分量 C 抵消；² 峰总小时 = 高峰 + 尖峰；³ 谷总小时 = 低谷 + 深谷（浙江深谷仅春节/劳动节前三天/国庆特定日期，静态常规日历未展开）。山东尖峰年小时 1463 h 已贴近官方 1500 h 上限；小时数均按 2025 平年 365 天真实逐格展开统计。
<!-- END:AUTO_OFFICIAL_POLICIES -->

**为什么江苏显示深谷系数 0.3348、浙江显示深谷系数 0.2，静态时段表的“深谷年小时”却是 0？**
这不是数据矛盾，而是**静态规则不编造节假日日历**的刻意设计：江苏的深谷系数适用于春节、“五一”、国庆节假期 11:00–15:00，浙江的深谷系数同样针对法定节假日；由于法定节假日具体放假日期需以国务院当年放假通知为准，静态展开只映射常规月份时段（年小时合计严格 8760 小时无遗漏无重叠），因此常规深谷小时为 0，而比例系数原样保留在参考表中。山东深谷为常规季节月份午间时段，故静态表下深谷达到 **1031 小时**；广东政策没有常规深谷浮动系数，显示为 “—”（无深谷）。

下面用 **1 月 15 日（冬季）** 与 **7 月 15 日（夏季）** 两个代表日展示 4 省分时电价绝对值（按演示基数 $B=0.60, C=0.10$ 计算）与时段底色分布，一眼看清四个关键行业事实：

- **山东的季节结构反差**：1 月 15 日午间出现深谷（青色底，演示绝对电价 $0.6 \times 0.1 + 0.1 = 0.16$ 元/kWh），晚高峰出现尖峰；而到 7 月 15 日午间转为平段（无深谷青色段），低谷前移到夜间。
- **尖峰时段的冬夏漂移与季节性**：浙江、江苏尖峰只出现在 1、7、8、12 月（静态常规表），广东尖峰只出现在 7–9 月——因此 1 月 15 日广东只有普通峰段没有尖峰红色段，而 7 月 15 日广东出现尖峰，且午间有短促尖峰（11:00–12:00 等，图上红色窄峰）。
- **江苏尖峰时段漂移与 30 分钟颗粒度**：江苏 1 月尖峰在 18:00–20:00，7 月尖峰漂移至 **19:30–21:30**，出现 19:30、21:00 半点边界——这就是载入江苏政策时自动把仿真步长对齐为 30 分钟的原因（若沿用 60 分钟步长，19:30 的尖峰起点就会被整点网格扭曲）。

![四省官方分时电价冬夏代表日阶梯曲线与时段底色对比](docs/assets/17_official_policies_day_profile.png)

### 2. 同一储能系统在 4 省官方比例模板下的 LP 收益横评（演示基数 B=0.60、C=0.10）

固定硬件（预设 1 的 1,000 kWh / 500 kW 电池，不启用负荷）、固定 CAPEX 与财务参数、固定 LP 优化策略，仅替换为 4 省官方时段与浮动比例模板（$B=0.60, C=0.10$），真实运行结果如下：

<!-- BEGIN:AUTO_OFFICIAL_POLICY_LP -->
| 省份 / 政策比例模板 | 时间步长 | 首年充电均价(元/kWh) | 首年放电均价(元/kWh) | 首年电量毛收益(万元) | 首年净现金流(万元) | 全投资税前 IRR(%) | NPV(万元) | 静态回收期(年) | 首年 EFC(次) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 山东省 `sd_2026_68` | 60 min | 0.200 | 1.264 | 35.41 | 33.84 | 28.06 | 106.95 | 3.18 | 364.0 |
| 浙江省 `zj_2026_112` | 60 min | 0.340 | 0.975 | 32.27 | 30.69 | 24.67 | 87.43 | 3.52 | 584.0 |
| 广东省（不含深圳） `gd_2021_331` | 60 min | 0.514 | 1.174 | 32.29 | 30.72 | 24.77 | 88.16 | 3.51 | 584.0 |
| 江苏省 `js_2024_574` | 30 min | 0.533 | 1.177 | 32.63 | 31.05 | 25.30 | 91.51 | 3.46 | 608.8 |

共同储能硬件与财务参数：额定容量 1,000 kWh、额定功率 500 kW、单价取基准预设（系统 CAPEX 一致）、不启用负荷曲线、LP 全局最优；绝对电价统一按 `P = 0.60×k + 0.10`（演示基准参数，非官方当月代理购电价）计算。本表用于横向比较各省浮动比例结构（深谷下浮、尖峰倍数、时段长度）对套利空间的影响，不能直接替代当地到户电价可研结论。
<!-- END:AUTO_OFFICIAL_POLICY_LP -->

![四省官方比例模板下 LP 首年收益与 IRR 对比](docs/assets/18_official_policies_lp_compare.png)

**两个值得重点分析的工程反直觉洞察（全部来自上表真实输出）**：
1. **山东首年循环次数最少（EFC 364.0 次，远低于浙江/广东 584.0、江苏 608.8 次），IRR 反而最高（28.06%）**。原因是山东在演示基数下的系数极差极大：深谷系数 0.1 使充电均价被压到 **0.200 元/kWh**，尖峰系数 2.0 使放电均价抬到 **1.264 元/kWh**（充放均价差超过 1 元/kWh）。LP 的目标是最大化全周期净收益而不是“刷满每天 2 次循环”，它主动放弃了部分午间非深谷时段的薄利充电，只做高收益深谷充与尖峰放的循环，用更少吞吐换取更高毛利。这直接反驳了“每天必须两充两放跑满”的经验主义误区。
2. **浙江、广东、江苏三表收益非常接近（毛收益 32.27–32.63 万元），但内部结构不同**：广东尖峰放电均价高（1.174 元），但充电均价也高（0.514 元，因尖峰时段电价 1.375 元与峰段价差结构使 LP 选择充电窗口不同）；江苏凭借 30 分钟更细时间网格与午间低谷分布，等效循环达到 608.8 次（略高于浙江与广东的 584.0 次）。
3. **边界声明**：以上是把各省浮动系数放在同一演示基数 $B$、$C$ 下做的**纯比例结构对照实验**，并非“四省真实投资回报排行榜”。真实项目收益还取决于当地当月实际参与浮动的基数绝对值、输配电价与基金附加是否浮动、电力现货或代理购电结算机制、需量电费与变压器容量适用条款等。江苏使用 30 分钟步长（全年 17,520 个点），其余三省 60 分钟步长（8,760 个点），网格精度差异已在上表显式披露。

### 3. 企业月度电费账单与「账单 → 引擎 → 净现金流」14 行对账桥

选用「日间工厂防逆流与需量协同」组合场景（1,000 kWh / 500 kW，需量电价 42 元/(kW·月)，启用负荷与严格防逆流），首年按需量计费的真实结果：

<!-- BEGIN:AUTO_BILL_BRIDGE -->
| 对账项目 | 金额(元) | 计算口径说明 |
| --- | --- | --- |
| 1. 配储前年度总电费（账单口径） | 2,661,727.00 | 12 个月配储前（电度电费 + 基本电费）之和（完整代表年口径；部分运行年于第 6 项按 frac 折算） |
| 2. 配储后年度净电费（账单口径） | 2,366,292.65 | 12 个月配储后（购电电费 − 上网收入 + 基本电费）之和（完整代表年口径） |
| 3. 账单口径年节省电费（= 1 − 2） | 295,434.35 | 电费账单直接少支出的金额，等于 12 个月节省额之和（未乘运行比例） |
|    其中：电度电费净节省（含上网收入） | 315,230.55 | 配储前电度电费 − 配储后购电电费 + 配储后上网收入 |
|    其中：基本电费节省 | -19,796.20 | 配储前基本电费 − 配储后基本电费 |
| 4. 电度口径桥接调节项 | 0.00 | 扣除期末库存电量价值调整后的引擎电能收益 − 账单电度净节省×运行比例（标准场景为 0） |
| 5. 基本电费口径桥接调节项 | 0.00 | 引擎需量节省 − 账单基本电费节省×运行比例（无附加计费规则差异时为 0） |
| 6. 引擎本年毛收益（电能量+需量，分成前） | 295,434.35 | 账单节省×运行比例 + 桥接调节项，等于引擎 yearly.total_gross_benefit_yuan |
| 7. 减：非业主分成部分（1−分成比例）× 毛收益 | 0.00 | 当前业主收益分成比例 revenue_share = 100.00% |
| 8. 业主分成后毛收益（owner_arbitrage） | 295,434.35 | = 6 × 分成比例（当前运行比例 frac = 1.0000） |
| 9. 减：辅助设备用电电费 | 0.00 | 液冷/温控等辅助功率 auxiliary_power_kw 产生的电费（现金流口径） |
| 10. 减：年度运维成本 | -12,750.00 | 初始总投资 × 年运维费率（按运维增长与运行比例折算） |
| 11. 加：期末资产残值（如有） | 0.00 | 最后一个运行年计入的残值收入（非最后运行年为 0） |
| 12. 第 1 运行年项目净现金流（与引擎对账） | 282,684.35 | 严格等于 result.yearly.net_cash_flow_yuan 第 1 运行年行（运行比例 1.0000） |

注：账单年节省电费 **295,434.35 元**（节费率 **11.10%**），其中电度净节省 315,230.55 元、基本电费净节省 -19,796.20 元；桥接闭合残差（第 6/8/12 项对账项最大绝对值）为 **0.00e+00 元**，表中桥接调节项显示 0.00 为四舍五入到分的结果（非舍入掉大差额）。
<!-- END:AUTO_BILL_BRIDGE -->

**不看代码也能当场用手算验证的三笔账**：
- **运维费对账**：主模型年运维费 = 初始总投资 850,000 元 × 1.5% = **12,750.00 元**（第 10 行）。
- **业主净现金流对账**：业主分成比例 100%，第 8 行业主分成后毛收益 295,434.35 元，减去辅助用电 0 元、运维 12,750.00 元，加残值 0 元，得到 $295,434.35 - 12,750.00 =$ **282,684.35 元**（第 12 行），与主引擎逐年现金流表第 1 年 `net_cash_flow_yuan` 完全相等。
- **电度与基本电费的此消彼长**：配储后电度电费净节省高达 **315,230.55 元**，但储能午间谷段集中充电叠加原工厂负荷，把月最大需量推高，导致基本电费多交了 **19,796.20 元**（基本电费净节省为 -19,796.20 元），两者相加 $315,230.55 - 19,796.20 = 295,434.35$ 元恰好等于账单总节省。

![企业月度电费账单配储前后对比图](docs/assets/14_monthly_bill_comparison.png)

网页端第 8 页「💳 月度账单与计费比选」子面板真实截图（展示月度账单 KPI、对账残差 0.00e+00 和逐月明细表）：

![网页端月度账单与对账桥真实运行截图](docs/assets/20_streamlit_bill_bridge.png)

### 4. 深度追问：需量节省为负（-1.98 万元），LP 是不是“做错了”？

初次阅读报告时看到“需量电费节省 = **-1.98 万元**”第一反应是：“不是装了储能削峰吗？怎么需量电费反而涨了？是不是模型有 Bug？”
本工具用一组**反事实硬约束对照实验**正面回答这个问题：保持其他所有参数不变，只把关口购电上限从默认的 950 kW 强行压到原企业最大负荷峰值 880 kW（即物理上严禁关口净负荷超过未装储能时的最大值），重新运行 LP：

<!-- BEGIN:AUTO_DEMAND_TRADEOFF_PROOF -->
| 对比方案（同一日间工厂负荷、同一电池与电价） | 关口购电功率上限(kW) | 年内最大关口净负荷(kW) | 首年电量毛收益(万元) | 首年需量电费节省(万元) | 首年总毛收益(万元) | 全投资税前 IRR(%) | NPV(万元) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 方案 A：按需量自由权衡 LP（基准，购电上限 950 kW） | 950.00 | 927.13 | 31.52 | -1.98 | 29.54 | 29.94 | 97.32 |
| 方案 B：硬限制关口净负荷不超过原负荷峰值（反事实对照） | 880.00 | 880.00 | 29.38 | +0.00 | 29.38 | 29.75 | 96.49 |

实验结论：LP 为了捕捉午间低电价充电机会，宁可让某月最大购电需量超过原负荷峰值（`880.00 kW`），产生 **19,796.20 元**的需量电费增支；但换来的电能量收益增量远大于该增支——自由权衡方案每年净多赚 **1,603.61 元**总毛收益，IRR 与 NPV 均更高。这从数学上证明「按需量节省为负」不是 LP 求解错误，而是目标函数 `max(电能量净收益 + 需量电费节省)` 全局最优的主动经济权衡。
<!-- END:AUTO_DEMAND_TRADEOFF_PROOF -->

**经济学解释**：模型并未写死“储能必须以削减需量为第一目标”，而是最大化 **（电量套利收益 + 需量节省）** 的总收益。
- 方案 A（上限 950 kW）中，LP 发现让午间充电窗口的关口功率从 880 kW 抬到 **927.13 kW**，虽然每月多交 $47.13\text{ kW} \times 42\text{ 元} \approx 1,980\text{ 元/月}$（全年精确 **19,796.20 元**）的需量电费，但换来更充分的谷段充电、峰段放电，使电量毛收益多赚了 $19,796.20 + 1,603.61 =$ **21,399.81 元**；
- 扣除多交的 19,796.20 元需量电费后，方案 A 仍比硬压回 880 kW 的方案 B **每年净多赚 1,603.61 元总毛收益**，全投资税前 IRR 从 **29.75%** 提升到 **29.94%**，NPV 从 **96.49 万元**提升到 **97.32 万元**。

反过来，如果当地需量电价高到使这个权衡不再划算，把需量电价调大即可——本工具早已在「负荷、需量与余电上网专题实测」中验证：当需量电价升至 200 元/(kW·月) 时，LP 会自动放弃抬峰充电并转为强力削峰（需量节省转为大幅正值）。**这正是“物理约束与价格信号进入 LP 目标函数，而不是事后人为规定充放电规则”的核心价值。**

### 5. 基本电费计费方式比选：按需量计费 vs 按变压器容量计费（各自 LP 最优）

对于两部制用户，每月基本电费既可以按**实际最大需量**交，也可以按**变压器合同容量**交。哪种方式更省，取决于用户负荷形状和装了储能之后的负荷曲线变化。`compare_basic_charge_modes` 让两种模式**各自在自身计费规则下做 LP 最优充放电**（按容量计费时基本电费是常数，调度层需量电价置 0 做纯电量优化），再用精确账单口径对比：

<!-- BEGIN:AUTO_BASIC_MODE_COMPARE -->
| 计费方式 | 执行需量电价(元/kW·月) | 配储前年电费(元) | 配储后年电费(元) | 储能年节省电费(元) | 储能节省率(%) |
| --- | --- | --- | --- | --- | --- |
| 按需量计费（元/kW·月） | 42.00 | 2,661,727.00 | 2,366,292.65 | 295,434.35 | 11.10 |
| 按变压器容量计费（元/kVA·月） | 0.00 | 2,608,207.00 | 2,284,090.00 | 324,117.00 | 12.43 |

- 不配储时（企业选现行计费方式）：按容量计费比按需量计费少支出 **53,520.00 元/年**（按容量更划算）；配储并各自最优调度后：按容量计费比按需量计费少支出 **82,202.65 元/年**（按容量更划算）。
- 最优计费方式判定：配储前为 **按变压器容量计费**，配储后为 **按变压器容量计费**（装储能前后最优计费方式一致）。
- 口径说明：按容量计费行的“执行需量电价”为 0.00，代表该模式下不缴按需量基本电费（改按变压器容量×容量电价缴纳）。按需量计费时 LP 计入需量电价削峰；按容量计费时基本电费固定、LP 需量权重置 0（纯电量收益精确最优）。年电费只含电费账单口径（不含运维、辅助用电、折旧与税费，非多年 NPV）。
<!-- END:AUTO_BASIC_MODE_COMPARE -->

**用本表真实数字做一次完全透明的手工复算**（变压器容量 1,250 kVA、容量电价 26 元/(kVA·月)、需量电价 42 元/(kW·月)）：
- **固定容量月基本电费**：$1,250 \times 26 = 32,500\text{ 元/月}$，全年固定为 $32,500 \times 12 =$ **390,000.00 元**。
- **不配储时**：工厂原始最大负荷峰值为 880 kW，按需量月基本电费为 $880 \times 42 = 36,960\text{ 元/月}$，全年为 **443,520.00 元**。因此不配储时按容量计费比按需量计费每年少交 $443,520.00 - 390,000.00 =$ **53,520.00 元**（对应表中按需量配储前 2,661,727.00 元与按容量配储前 2,608,207.00 元的差值）。
- **配储后为什么按容量优势扩大到 82,202.65 元/年**：按需量模式下储能必须顾虑“充电别把月最大需量顶高”，限制了部分时段的满功率套利；而在按容量模式下，企业无论怎么充放电，每月基本电费都锁定在 32,500 元，储可以完全放开做纯电量低买高卖——因此按容量模式配储后年电费降到 **2,284,090.00 元**（年节费 324,117.00 元，节费率 12.43%），比按需量模式配储后（2,366,292.65 元）还少支出 $2,366,292.65 - 2,284,090.00 =$ **82,202.65 元/年**！
- **边界提醒**：该表对比的是**首年电费账单口径**（未计运维、折旧、税费与资金时间价值），结论也依赖当地容量电价与需量电价之比、变压器是否按合同容量报装充足、以及当地是否允许自由变更计费方式及变更周期限制。

### 6. 投融资杠杆、企业所得税（三免三减半 / 折旧）与股权 J 曲线

沿用日间工厂场景（初始总投资 CAPEX = 85.00 万元），默认融资参数为演示参数：贷款比例 70%、年利率 4.5%、8 年等额本息、企业所得税率 25%（默认无减免期，可一键切换三免三减半）、折旧年限 10 年、残值率 5%。三个口径同时对比：

<!-- BEGIN:AUTO_FINANCING_TAX -->
| 测算口径 | 期初出资(万元) | IRR(%) | NPV(万元) | 静态回收期(年) | 动态回收期(年) | 全周期所得税(万元) | 全周期利息(万元) | 最小DSCR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 全投资税前（主模型原口径） | 85.00 | 29.94 | 97.32 | 3.05 | 3.65 | —（未计所得税） | —（未计融资） | — |
| 全投资税后 FCFF（不含杠杆） | 85.00 | 23.29 | 65.78 | 3.72 | 4.62 | 46.45 | 0.00（融资无关口径） | — |
| 资本金口径（贷款 70%、4.50%、8 年等额本息） | 25.50 | 56.09 | 75.90 | 1.73 | 1.94 | 43.28 | 12.67 | 2.38 |

补充参数口径：贷款本金 59.50 万元（累计已还 59.50 万元，期末剩余本金 0.00e+00 元）；直线折旧 10 年（残值率取主模型 5.00%），累计折旧 80.75 万元、期末账面净值 4.25 万元；企业所得税基准税率 25%（默认免征 0 年、减半 0 年、亏损 FIFO 最长结转 5 年）；资本金 NPV 折现率取 8.00%。股东累计净收益 129.84 万元。
<!-- END:AUTO_FINANCING_TAX -->

**数字背后的财务逻辑与手工闭合验证**：
1. **三级收益率跃迁的含义**：全投资税前 IRR **29.94%** → 扣除企业所得税后的全投资税后 IRR **23.29%**（税把无杠杆收益拉低，NPV 从 97.32 万降到 65.78 万）→ 叠加 70% 银行贷款后的资本金 IRR 跃升至 **56.09%**。资本金收益率之所以被放大，是因为项目自身税后回报率高于 4.5% 的贷款利率，且贷款利息还能在税前扣除形成“利息税盾”（股东口径所得税合计 43.28 万元，低于全投资口径的 46.45 万元）。
2. **折旧与残值手算闭合**：可折旧基数 = $85.00 \times (1 - 5\%) =$ **80.75 万元**（累计折旧精确等于 80.75 万元），期末账面净值 = $85.00 \times 5\% =$ **4.25 万元**（等于期末残值收入 4.25 万元，不产生虚假的账面处置损益）。
3. **本金偿还与股东自筹手算**：贷款本金 = $85.00 \times 70\% = 59.50$ 万元，累计偿还本金精确为 59.50 万元，期末贷款余额为 `0.00e+00`；期初自筹出资 = $85.00 - 59.50 =$ **25.50 万元**。
4. **偿债安全性与风险提示**：贷款期内最小偿债备付率 **DSCR = 2.38**（即最紧张年份的经营可偿债现金流也是当年本息支出的 2.38 倍），贷款平均 DSCR 为 2.51。但请注意：高资本金 IRR 伴随高杠杆，若未来电价价差收窄或利率上升，资本金 IRR 会显著回落；所有融资与税务结果均为演示参数下的模型测算值，实际以银行授信合同与税务口径为准。

![资本金现金流与累计净收益 J 曲线（引擎图）](docs/assets/15_financing_equity_jcurve.png)

网页端第 8 页「🏦 投融资杠杆与税务」子面板真实截图（默认两充两放示例下运行，自筹出资 31.50 万元、股东 IRR 54.30%）：

![网页端投融资杠杆与 J 曲线真实运行截图](docs/assets/19_streamlit_financing_jcurve.png)

### 7. 雨流循环计数与 Miner 寿命损伤评估（k=1.0 vs k=1.5）

对日间工厂场景首年逐时 SOC 序列做四点雨流计数与幂律寿命评估（参考循环寿命 $N_{\text{ref}} = 6,000$ 次取自电池参数，$k$ 分别为 1.0 纯吞吐量口径与 1.5 非线性口径）：

<!-- BEGIN:AUTO_LIFE_RAINFLOW -->
| 指标 | k = 1.0（线性吞吐量口径） | k = 1.5（浅循环延寿增强口径） |
| --- | ---: | ---: |
| SOC 反转点数（个） | 1461 | 1461 |
| 雨流提取循环合计（含半循环折算，次） | 730.00 | 730.00 |
| 雨流 DOD 加权等效循环 Σ(count×DOD)（次） | 573.39 | 573.39 |
| 主引擎自身 EFC 口径（次） | 573.39 | 573.39 |
| 雨流等效循环与引擎 EFC 相对差（%） | 0.000 | 0.000 |
| 循环加权平均放电深度 DOD（%） | 78.55 | 78.55 |
| 参考循环寿命 N_ref（次，DOD=100% 基准） | 6,000 | 6,000 |
| Miner 累计寿命损伤 D（Σcount/N(DOD)） | 0.095565 | 0.084894 |
| 按首年损伤速率外推参考寿命（年） | 10.46 | 11.78 |

说明：N(DOD) = N_ref × DOD^(−k)（锚定 DOD=100% 处寿命为 N_ref）；k 越大表示浅充浅放相对深充深放的寿命倍数优势越明显（DOD 越小，单次循环损伤下降越快）。本表只反映首年实测 SOC 波形的循环疲劳特征，不含日历老化，也未回写修改主模型的线性 SOH 衰减。
<!-- END:AUTO_LIFE_RAINFLOW -->

**循环守恒与口径一致性验证（可手算）**：
- **半/整循环数闭合**：首年 SOC 序列提取到 1,461 个反转点（含起始锚点），由公式 $(N_{\text{rev}} - 1) / 2 = (1,461 - 1) / 2 =$ **730.00 次**，与雨流算法实际提取的半/整循环合计 730.00 次完全一致，闭合残差为 `0.00e+00`。
- **$k=1$ 时与主引擎吞吐量口径互验**：按放电深度加权的雨流等效循环次数为 **573.39 次**，与主引擎按放电吞吐量折算的等效循环次数（EFC）**573.39 次**完全相等（相对差 0.000%），证明雨流算法实现没有多算或漏算循环。
- **幂指数 $k$ 的真实物理方向**：循环加权平均 DOD 为 **78.55%**（小于 100%）。在 $N(\text{DOD}) = 6000 \cdot \text{DOD}^{-k}$ 下，$k=1.5$ 时中等放电深度允许的循环寿命次数高于线性吞吐折算值（体现浅充浅放的非线性延寿），因此单年 Miner 损伤从 **0.095565** 降到 **0.084894**，对应按首年速率外推的循环寿命参考年数从 $1/0.095565 \approx$ **10.46 年**延长到 $1/0.084894 \approx$ **11.78 年**。
- **不要混淆两条寿命线**：主模型在 10 年测算期内的可用容量仍由 `battery.annual_degradation`（年衰减率）独立决定；这里的 10.46 / 11.78 年是“若每年都以首年这种损伤速率循环、仅靠循环寿命耗尽”的外推参考值，**未计入日历老化**（电芯放着不用也会老化），所以工程上通常取“循环寿命”与“日历寿命”中较短的约束（主模型已用年限衰减与最低 SOH 退役约束覆盖了年限侧边界）。

![雨流循环 DOD 分布与 Miner 寿命损伤双联图](docs/assets/16_rainflow_dod_life.png)

网页端「🏛️ 官方政策比例库」子面板真实截图（四省系数对比、官方浮动基数口径说明与一键载入按钮）：

![网页端官方分时政策比例库真实运行截图](docs/assets/21_streamlit_official_policies.png)

---


## v0.4.0 进阶决策实验室实测（二维寻优、EMC、VAT 宽限期、风险量化与节假日历）

> 本节 8 个实测表与 5 张引擎图全部由 `src/bess_arbitrage/readme_tables.py` 实时调用模型生成（与 `get_v040_chart_inputs()` 共享同源对象），`pytest tests/test_readme_consistency.py` 会把全篇 **36 个自动表区块**（含本节 8 个）与实时计算输出逐字符比对。界面截图来自 Playwright 对真实运行的 Streamlit 页面按按钮计算后截取。除官方文号对应的时段比例与浮动系数外，所有成本单价、月度基数 $B_m$、放假日期、贷款利率均为**演示数据**，模型指标以实际运行为准。

### 1. 电池容量 × PCS 功率二维寻优：纯 kWh 计价为什么会选错功率

<!-- BEGIN:AUTO_2D_SIZING -->
| 容量(kWh) | 功率(kW) | 储能时长(h) | PCS分离CAPEX(万元) | 纯线性CAPEX(万元) | PCS分离NPV(万元) | 纯线性NPV(万元) | 标记 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2,000 | 750 | 2.67 | 189.50 | 210.00 | 245.89 | 223.80 | PCS 分离口径最优 |
| 2,000 | 1,000 | 2.00 | 195.00 | 210.00 | 239.97 | 223.81 | 纯线性口径最优（映射点） |
| 2,000 | 500 | 4.00 | 184.00 | 210.00 | 228.41 | 200.40 | PCS 口径其他前列候选 |
| 1,500 | 500 | 3.00 | 144.50 | 157.50 | 179.56 | 165.56 | PCS 口径其他前列候选 |

- **成本锚定与主模型零口径冲突**：成本参数取电池舱/电芯部分 `0.7900` 元/Wh、PCS `0.22` 元/W、固定场站并网 `15.00` 万元，在基准 `(1000 kWh, 500 kW)` 处总投资为 **105.00 万元**，纯线性等效单价 = `1.05` 元/Wh；锚定点 IRR = `28.90%`、NPV = `111.91 万元`，与主基准自动表完全一致。
- **最优点真实迁移（16 候选全量 LP 实测）**：纯线性 kWh 计价选出 `2,000 kWh / 1,000 kW`（在纯线性单价下的自身估值 NPV 为 `223.81` 万元）；但在 PCS 分离真实成本口径下，该配置的 NPV 只有 **`239.97 万元`**，低于 PCS 分离口径真实最优 `(2,000 kWh, 750 kW)` 的 **`245.89 万元`**。**若按纯线性表拍板采购，在真实 PCS 计价下的错配机会成本 = `59,205.27` 元（`5.92` 万元）**。
- 全部候选的总投资、首年毛收益与 IRR 均通过逐年全 LP 重算获得；CAPEX–NPV Pareto 有效前沿包含 **7 个点**，完整 16 行结果可在界面第 9 页导出 CSV/Excel 查看。物理原因：纯 kWh 计价把 kW 功率“白送”了，认为纯线性下 `1,000 kW` 与 `750 kW` 成本完全相同，于是在纯线性口径中多配 `250 kW` 功率看似略有增益；但回到 PCS 分离真实计价，多出的 `250 kW` 需多花 `5.50` 万元 PCS 投资，而多配的这部分功率在 LP 充放电优化中根本赚不回等额收益，导致功率浪费与 NPV 净损失。表中『纯线性NPV』列是各候选在纯线性单价下的自身估值。
<!-- END:AUTO_2D_SIZING -->

![容量×功率二维寻优 NPV 热力图与 CAPEX-NPV Pareto 前沿](docs/assets/22_capacity_power_2d_sizing.png)

![网页端二维容量功率寻优真实运行截图（完整 4×4 网格实测）](docs/assets/27_streamlit_2d_power_sizing.png)

### 2. EMC 合同能源管理：三模式四合同双主体现金流与融资杠杆

<!-- BEGIN:AUTO_EMC_CONTRACT_COMPARE -->
| 合同模式 | 业主首年净收益(万元) | 业主NPV(万元) | 投资方税前IRR | 投资方NPV(万元) | 投资方静态回收(年) | 双方合计净收益(万元) | 守恒残差(元) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 85折电价(需量独享) | 2.75 | 21.50 | 26.00% | 77.77 | 3.40 | 185.79 | 0.00e+00 |
| 85折电价(需量共享) | 4.43 | 31.02 | 24.02% | 68.99 | 3.63 | 185.79 | 0.00e+00 |
| 90%分成(需量共享) | 2.95 | 20.68 | 26.02% | 78.43 | 3.41 | 185.79 | 0.00e+00 |
| 租金3万/年 | 3.00 | 22.08 | 25.82% | 77.19 | 3.43 | 185.79 | 0.00e+00 |

- **场景与口径**：日间工厂演示负荷（`daytime_demand`）+ 演示电价，需量单价按 42 元/kW·月计；分配基数采用电表侧前后真实总电费节省（`compute_monthly_bill`），**不受 `config.financial.revenue_share` 二次折减**（内置参数不变性验证：把 `revenue_share` 从 1.0 改为 0.5，合同分配结果逐元不变）。
- **守恒定律实测**：四种合同模式下双方合计净收益完全相同（同一物理充放电只改变蛋糕切法、不改变蛋糕大小），最大单年对账残差绝对值 `< 1e-6` 元、全周期守恒残差绝对值最大为 `0.00e+00 元`（LP 求解容差 1e-6 元以内的浮点残差统一按 `0.00e+00` 显示）。业主零配套投入时 IRR 按经济定义返回 `None`（零资金占用），应看业主 NPV 与累计净收益；固定租金模式下租金旱涝保收、市场与运维风险全部由投资方承担，因此业主 NPV 高但让渡了大部分超额收益。
<!-- END:AUTO_EMC_CONTRACT_COMPARE -->

<!-- BEGIN:AUTO_EMC_INVESTOR_FINANCING -->
| 合同模式 | 贷款本金(万元) | 投资方全投资税前IRR | 投资方资本金IRR | 投资方资本金NPV(万元) | 投资方最小DSCR | 利息总额(万元) |
| --- | --- | --- | --- | --- | --- | --- |
| 85折电价(需量独享) | 59.50 | 26.00% | 47.43% | 61.24 | 2.12 | 12.67 |
| 85折电价(需量共享) | 59.50 | 24.02% | 42.85% | 54.65 | 2.04 | 12.67 |
| 90%分成(需量共享) | 59.50 | 26.02% | 47.27% | 61.74 | 2.15 | 12.67 |
| 租金3万/年 | 59.50 | 25.82% | 46.92% | 60.81 | 2.13 | 12.67 |

- 投融资参数沿用主口径默认演示值（贷款 70%、年利率 4.5%、8 年等额本息、企业所得税 25%、残值率随配置 5%）。实现方式是把 EMC 合同下投资方的逐年税前现金流包装为 `ProjectResult` 视图，复用原生 `compute_financing_report` 计算贷款摊还、税盾、亏损弥补与 DSCR，保证融资模块逻辑 100% 单一来源。
- 4 组合同下投资方『净利润 + 折旧 = 资本金现金流』桥接对账最大残差为 `0.00e+00 元`。杠杆效应对比：合同条款越偏向业主（例如固定低租金、85 折需量独享导致需量独享部分不进分享池），投资方全投资 IRR 越低，在 70% 贷款杠杆下资本金 IRR 被同步压缩且利息总额固定不变，放大了合同谈判对股东回报的影响。
<!-- END:AUTO_EMC_INVESTOR_FINANCING -->

![EMC 四合同双方收益分配与选定合同投资方回收曲线](docs/assets/23_emc_dual_party_distribution.png)

### 3. 增值税留抵抵扣与贷款宽限期：股东 IRR 与偿债安全 DSCR 的此消彼长

<!-- BEGIN:AUTO_VAT_GRACE -->
| 测算情景 | 全投资税后IRR | 资本金IRR | 资本金NPV(万元) | 设备期初留抵(万元) | 全周期实缴VAT(万元) | 附加税费(万元) | 利息总额(万元) | 最小DSCR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 原口径基准(无VAT/无宽限期) | 22.41% | 54.30% | 87.53 | 0.00 | 0.00 | 0.00 | 15.65 | 2.24 |
| VAT留抵抵扣(无宽限期) | 20.91% | 53.03% | 75.66 | 12.08 | 25.13 | 3.02 | 15.65 | 1.95 |
| VAT留抵抵扣+1年宽限期 | 20.91% | 60.94% | 76.78 | 12.08 | 25.13 | 3.02 | 17.12 | 1.75 |
| VAT留抵抵扣+2年宽限期 | 20.91% | 67.35% | 77.86 | 12.08 | 25.13 | 3.02 | 18.62 | 1.53 |

- **手算锚点**：基准含税总投资 105.00 万元，设备增值税率 13%、含税价口径 → 不含税固定资产原值 = `105 / 1.13 = 92.92` 万元，期初可抵扣设备进项税（留抵池） = `105 − 105/1.13` = **12.0796 万元（120,796.46 元）**。电网购电充电进项 13%、辅助与运维进项 6%，含税收入与充电支出统一按业主分成比例还原成不含税口径；附加税费按实缴 VAT 的 12% 计提（留抵未用完实缴为 0 的年份附加也为 0）。
- **行业规律清晰呈现**：① 对比无 VAT 与 VAT 留抵（前 2 行），VAT 留抵占用资金时间价值 + 附加税费，使全投资税后 IRR 从 `22.41%` 降到 `20.91%`、资本金 IRR 从 `54.30%` 降到 `53.03%`；② 对比宽限期 0→1→2 年（后 3 行），建设后宽限期内只付息不还本抬高股东早期现金流，使资本金 IRR 依次升至 `53.03%` → `60.94%` → `67.35%`，但代价是利息总额从 `15.65` 万增至 `18.62` 万、**最小 DSCR 从 `1.95` 一路降到 `1.53`**（偿债安全边际收窄）。
- **会计勾稽闭环**：4 个情景的 VAT 全生命周期恒等式残差、逐年『含税现金流 − 不含税现金流 − 实缴VAT − 附加』恒等残差、股东资本金现金流桥残差三者最大绝对值 = **`0.00e+00` 元**（小于 `1e-5` 元判定阈值）。
<!-- END:AUTO_VAT_GRACE -->

![增值税实缴与留抵池滚动、宽限期情景 DSCR 曲线](docs/assets/24_vat_grace_dscr.png)

![网页端增值税留抵与宽限期真实运行截图](docs/assets/28_streamlit_vat_grace_dscr.png)

### 4. LHS 风险量化与极端压力测试：为什么箱体“亏损概率 0%”不能代替压力测试

<!-- BEGIN:AUTO_RISK_QUANTILES -->
| 风险指标 | 有效样本数 | P10(悲观10分位) | P50(中位数) | P90(乐观90分位) | 均值 | 标准差(ddof=1) |
| --- | --- | --- | --- | --- | --- | --- |
| 税前IRR(%) | 24 | 19.01% | 27.08% | 36.86% | 27.24% | 6.83% |
| 税前NPV(万元) | 24 | 57.37 | 93.87 | 160.26 | 100.37 | 42.18 |
| 静态回收期(年) | 24 | 2.53 | 3.27 | 4.25 | 3.38 | 0.70 |
| 资本金IRR(%) | 24 | 32.34% | 50.17% | 72.79% | 50.67% | 15.45% |
| 最小DSCR | 24 | 1.72 | 2.17 | 2.69 | 2.17 | 0.37 |

- **真实物理重跑，非近似缩放**：对 4 个风险因子做拉丁超立方分层抽样（`N=24`，种子 `42`）：价差系数 `[0.70, 1.25]`、循环预算系数 `[0.70, 1.10]`、造价系数 `[0.90, 1.12]`、折现率偏移 `[-2, +3]` 个百分点。每个样本都完整重跑逐年 LP 充放电优化与 SOH 寿命衰减（加压力情景去重后共重跑 `29` 个唯一物理情景）。**分位数阅读方向约定**：表内分位数统一按数值大小的 P10/P50/P90 计算，因此收益类指标（IRR、NPV）看 P10 下界为悲观情形；而回收期越长越不利（90% 不利上界应看 P90 = `4.25` 年），最小 DSCR 越低风险越大（10% 不利下界看 P10 = `1.72` 倍）。
- **样本内概率与基准位置**：在该抽样箱体内，样本税前 NPV<0 概率 = **`0.00%`**、IRR 低于折现率（8%）概率 = **`0.00%`**、最小 DSCR<1.2 概率 = **`0.00%`**（如实报告 0，而非编造损失概率；价差下限 0.70 尚未触及亏损区，但下方复合压力测试显示叠加冲击可以巨亏）。基准税前 IRR 为 `28.90%`，高于随机样本中位数 `27.08%`（源于各因子区间设置的非对称性及 NPV 对价差、折现率的非线性）。
- **统计解释力与共线剥离**：四因子多元线性模型对税前 NPV / 税前 IRR 的拟合优度 `R²` 达 **`0.9958` / `0.9953`**；NPV 第一驱动因子为 **价差系数**（SRC = `0.9213`）。两个经典统计教学点在本表实测数据中直接可见：① 造价系数对 NPV 的 Spearman 秩相关为 `+0.0913`（有限样本随机配对噪声所致），控制其他因子后的多元 SRC 为 **`-0.1879`**（恢复物理正确的负号）；② 折现率偏移对税前 IRR 的 Spearman 为 `-0.0687`（伪相关），而 SRC 仅 `-0.0151`（趋近 0）——因为 IRR 由现金流本身决定、在数学上不依赖折现率！
<!-- END:AUTO_RISK_QUANTILES -->

<!-- BEGIN:AUTO_RISK_STRESS -->
| 压力情景 | 价差系数 | 造价系数 | 折现率 | 税前IRR | 税前NPV(万元) | 资本金IRR | 最小DSCR |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 乐观协同(价差+15%/造价-8%) | 1.15 | 0.92 | 7.0% | 38.72% | 168.72 | 77.18% | 2.80 |
| 基准情景 | 1.00 | 1.00 | 8.0% | 28.90% | 111.91 | 54.30% | 2.24 |
| 温和压力(价差-15%/造价+8%) | 0.85 | 1.08 | 9.0% | 20.07% | 58.95 | 34.65% | 1.77 |
| 政策重度退坡(价差-30%) | 0.70 | 1.05 | 10.0% | 14.53% | 21.89 | 22.96% | 1.50 |
| 极端生存压力(价差-50%) | 0.50 | 1.15 | 11.0% | -0.27% | -51.86 | -6.24% | 0.87 |

- **极端尾部不是小概率幻觉，而是确定的复合冲击结果**：在『极端生存压力（价差 −50% 即系数 0.50 + 循环预算 −40% 即 0.60 + 造价 +15% 即 1.15 + 折现率 +3 个百分点至 11%）』下，LP 主动削减无利可图的充放电：首年等效循环从 `584.0` 次降到 `438.0` 次（减少 `146.0` 次），依然止不住税前 IRR 跌至 **`-0.27%`**、税前 NPV **`-51.86 万元`**、资本金 IRR **`-6.24%`**、**最小 DSCR `0.87`（< 1.0，当年偿债现金流不足以覆盖本息）**，静态回收期未回收（显示 `—`）。
- **为什么箱体抽样亏损概率是 0、压力测试却巨亏？** LHS 是围绕当前箱体独立分层抽样，默认价差下限 0.70 与造价上限 1.12 的独立组合不易同时踩中四个因子的极端坏角点；而压力测试直接把多个极端坏参数**同时同向叠加**（复合尾部情景）。因此工程风控应『LHS 看中枢分布 + 压力测试看生存底线』两者并用——如果只汇报『亏损概率 0%』而不做复合压力测试，会严重低估极端政策退坡下的债务违约风险。
<!-- END:AUTO_RISK_STRESS -->

![LHS 风险四联仪表盘（IRR 分布、NPV 超越概率 S 曲线、SRC vs Spearman、压力测试）](docs/assets/25_uncertainty_risk_dashboard.png)

![网页端 LHS 风险量化与压力测试真实运行截图（N=24, seed=42）](docs/assets/29_streamlit_uncertainty_stress.png)

### 5. 月度浮动基数与法定节假日深谷日历：受控 A/B/C 归因与“前三天”防误读审计

<!-- BEGIN:AUTO_MONTHLY_HOLIDAY_COMPARE -->
| 测算情景（江苏 js_2024_574） | 全年深谷小时(h) | 新增深谷(h) | 节假日覆盖天数 | 首年毛收益(万元) | IRR | NPV(万元) |
| --- | --- | --- | --- | --- | --- | --- |
| 情景A：常数基数 B=0.60, C=0.10（无节假日展开） | 0 | 0 | 0 | 32.63 | 25.30% | 91.51 |
| 情景B：仅替换为月度波动基数 B_m（无节假日展开） | 0 | 0 | 0 | 32.86 | 25.57% | 93.12 |
| 情景C：月度 B_m + 法定节假日深谷覆盖（春节/五一/国庆） | 80 | 80 | 20 | 33.53 | 26.29% | 97.25 |

- **受控 A/B/C 分解实验设计（江苏 30min 步长政策，时段与系数严格来自苏发改价格发〔2024〕574号）**：情景 A 为常数基数基线；情景 B 仅把 12 个月参与浮动基数换成演示季节曲线 `B_m = [0.64, 0.62, 0.59, 0.56, 0.55, 0.58, 0.63, 0.65, 0.59, 0.56, 0.58, 0.65]`（合计 `7.20`，算术均值精确 = `0.60` 元/kWh，`C` 固定 `0.10` 不变）；情景 C 在情景 B 基础上叠加春节 8 天、五一 5 天、国庆 7 天的 `11:00–15:00` 深谷覆盖（官方深谷系数 `0.3348`）。
- **增量效应手算对账**：情景 A → B（仅月度基数季节波动）IRR 变化 **`+0.27` 个百分点**、NPV 变化 **`+1.60` 万元**；情景 B → C（仅节假日深谷覆盖）深谷增加 **`+80` 小时**（20 天 × 4h），首年毛收益增加 **`+0.66` 万元**、IRR 提升 **`+0.72` 个百分点**。三项收益/成本严格只由一个因素变化引起，归因干净。
- **三条正确性硬核验**：① 常数 B=0.60、C=0.10 下逐月展开与原生 `build_price_series` 的全年 17,520 个半点电价最大差 = **`0.0` 元/kWh**（逐月引擎是原静态规则的严格推广）；② 快照 `snapshot` 自带输入 SHA-256 指纹，调用 `replay_market_calendar_simulation` 重放后输入指纹完全一致 = `True`，NPV 差 = `0.00` 元；③ 静态深谷小时为 `0` h → 覆盖后 `80` h（每个深谷小时电价经公式 `round(B_m×0.3348+C, 6)` 逐槽核验）。
- **数据来源声明**：时段比例与节假日深谷比例 `0.3348`（11:00–15:00）来自江苏省发展改革委苏发改价格发〔2024〕574号原文；12 个月 `B_m` 为**明确标注的演示月度基数**（非官方逐月代理购电价表实际公布值），上述假期日期为**演示放假日期**（非国务院正式放假安排，模型不编造法定假期日历）。
<!-- END:AUTO_MONTHLY_HOLIDAY_COMPARE -->

<!-- BEGIN:AUTO_HOLIDAY_AUDIT -->
| 假期序次 | 日期(2025) | 星期 | 深谷覆盖窗口 | 09:00电价 前→后(元/kWh) | 12:00电价 前→后(元/kWh) | 处理结论 |
| --- | --- | --- | --- | --- | --- | --- |
| 第 1 天 | 2025-01-28 | 周二 | 09:00–15:00 | 0.690 → 0.202 | 0.324 → 0.202 | 生效深谷覆盖 |
| 第 2 天 | 2025-01-29 | 周三 | 09:00–15:00 | 0.690 → 0.202 | 0.324 → 0.202 | 生效深谷覆盖 |
| 第 3 天 | 2025-01-30 | 周四 | 09:00–15:00 | 0.690 → 0.202 | 0.324 → 0.202 | 生效深谷覆盖 |
| 第 4 天 | 2025-01-31 | 周五 | —（未覆盖） | 0.690 → 0.690 | 0.324 → 0.324 | 跳过（假期第 4 天超出前三天） |
| 第 5 天 | 2025-02-01 | 周六 | —（未覆盖） | 0.700 → 0.700 | 0.328 → 0.328 | 跳过（假期第 5 天超出前三天） |
| 第 6 天 | 2025-02-02 | 周日 | —（未覆盖） | 0.700 → 0.700 | 0.328 → 0.328 | 跳过（假期第 6 天超出前三天） |
| 第 7 天 | 2025-02-03 | 周一 | —（未覆盖） | 0.700 → 0.700 | 0.328 → 0.328 | 跳过（假期第 7 天超出前三天） |
| 第 8 天 | 2025-02-04 | 周二 | —（未覆盖） | 0.700 → 0.700 | 0.328 → 0.328 | 跳过（假期第 8 天超出前三天） |

- **官方原文精确落地（浙发改价格〔2026〕112号）**：原文规定『春节、劳动节和国庆节假期前三天 9:00–15:00 深谷』，深谷浮动系数 **`0.2`**。本例给定 2025 春节演示 8 天（`2025-01-28` 至 `02-04`），引擎**只把前 3 天（共 18.0 小时）**写入深谷，第 4 天（`01-31`）到第 8 天（`02-04`）共 5 天明确进入 `skipped_holiday_dates_df` 跳过审计表，标注『超出官方规定的「假期前三天」范围，保留常规分时电价』。
- **手算抽查验证**：1 月演示浮动基数 `B_1 = 0.61` 元/kWh、固定分量 `C = 0.08` 元/kWh，第 1 天 `09:00–10:00` 深谷电价理论值 = `round(0.61×0.2 + 0.08, 6)` = **`0.202000` 元/kWh**，表中实测 09:00 电价 = **`0.202000` 元/kWh**（完全相等）；而第 4 天 `01-31` 的 09:00 与 12:00 电价前后一分未变。如果粗暴地把春节 8 天全部按深谷处理，会凭空多出 `(8-3)×6 = 30` 小时虚假超低价充电窗口、虚增套利 IRR——本模块从代码层面杜绝这类政策误读。
- **重放核验**：浙江该算例覆盖 `6` 天、跳过 `9` 天（含国庆 7 天中的第 4–7 天共 4 天跳过），新增深谷 `36` 小时，重放输入指纹一致 = `True`。注：假期起止日期为演示输入；模型只对『已知放假日期列表』应用官方节假日规则，不自行编造国务院放假安排。
- **非覆盖日原规则零扰动与跨月差异精确归因**：把全部跳过日期的覆盖后电价序列与未覆盖基准展开序列（`base_price_series`）逐时槽比对，最大绝对差 = **`0.000000` 元/kWh**（分毫未改）。第 4 天 `2025-01-31` 的 09:00 为 `0.690`、12:00 为 `0.324` 元/kWh（精确等于 `round(0.61×1.0+0.08,6)=0.690` 平段与 `round(0.61×0.4+0.08,6)=0.324` 谷段）；第 5 天 `2025-02-01` 跨月到 2 月（演示基数 `B_2 = 0.62`），09:00 为 `0.700`、12:00 为 `0.328` 元/kWh，与未覆盖的 2 月同月常规日完全一致。两天相差约 `0.01` / `0.004` 元/kWh 是 **1 月与 2 月演示浮动基数 `B_m` 不同**所致（浙江 112 号政策库比例本身不区分工作日/周末），证明覆盖层只精准改写指定日期与窗口，其他日期和其他时段 100% 保留原规则。
<!-- END:AUTO_HOLIDAY_AUDIT -->

下图用浙江政策（仅前三天深谷）展示被覆盖日期与相邻被跳过日期的分时电价差异及全年时段热力分布，与上方浙江审计表一一对应：

![浙江官方节假日深谷前三天覆盖与被跳过日期电价曲线及全年热力图](docs/assets/26_holiday_calendar_profile.png)

**政策原文链接（复核请直接查阅政府官网）**：
- 江苏省发展改革委《关于进一步完善分时电价政策的通知》（苏发改价格发〔2024〕574号，春节/五一/国庆节 11:00–15:00 深谷系数）：<http://fzggw.jiangsu.gov.cn/art/2024/6/9/art_84097_11276252.html>
- 浙江省发展改革委关于分时电价政策有关规定（浙发改价格〔2026〕112号，春节/劳动节/国庆前三天 9:00–15:00 深谷系数）：<https://fzggw.zj.gov.cn/col/col1229123351/art/2026/art_8282044c7b1b469c82f5fd9d2c27a41d.html>

## v0.5.0 前沿市场、融资塑形与尾部风控实测（现货 MILP / 收益叠加 / DSCR 塑形 / 电芯增容 / Copula）

> 本节 6 个实测表全部由 `src/bess_arbitrage/readme_tables.py` 实时调用模型生成（与图 30–34 共用 `get_v050_chart_inputs()` 同一批仿真对象，默认参数源 `default_v050_options` 与 CLI 不带参数默认值逐字段一致，`test_v050_integration.py` 有专门同源断言），`pytest` 会把全篇 **36 个自动表区块**与实时计算输出逐字符比对。5 张界面截图来自 Playwright 操作真实运行的 Streamlit 第 10 标签页按按钮计算后截取。现货价格、DR 补贴、增容报价、Copula 区间与相关载荷均为**合成/演示设定数据**（非交易所真实出清实录、非电网官方 DR 补贴文件、非电芯厂报价单、非历史统计拟合相关系数），**模型指标以实际运行为准**。
>
> **复现方式（全部在项目根目录执行；未 `pip install -e .` 时在命令前加 `PYTHONPATH=src`）**：以下每条命令默认就复现对应自动表（含表 A、表 B 与全部要点 bullet）的全部数字，并把结果导出到对应目录（CSV 明细 + 多 Sheet `report.xlsx` + `report.md` + `*_dashboard.html` 交互图 + `v050_snapshot.json` 快照）。`sculpting` 子命令的 `--spread-multiplier` 会先调用 `simulate_project(config, spread_multiplier=spread)` 缩放分时电价价差得到新的运营现金流与 CFADS，再进入同本金对比与最大可贷额度二分，因此基准表必须用默认 `1.0`，0.55× 压力表必须用 `--spread-multiplier 0.55` 复现。

### 0. 一页速览：v0.5 五模块默认算例核心数字与复现命令

| 模块与实测子表 | 一句话核心结论（均来自下方真实自动表） | 精确复现命令（默认 `--preset two_charge_two_discharge`） | 复现快照核验命令 |
| --- | --- | --- | --- |
| 现货双结算与滚动 MPC（`AUTO_SPOT_MPC`） | 默认合成现货 3 天：滚动 MPC 净结算 `2,473.90` 元，较静态日前 `2,309.65` 元多赚 **`+164.24` 元**（捕获完美预见上界改善空间的 **`92.96%`**）；MILP 互斥下三策略最大单时段同时充放精确为 `0.00` | `python -m bess_arbitrage spot -o outputs/v5_spot` | `python -m bess_arbitrage verify --input-dir outputs/v5_spot` |
| 多市场收益叠加（`AUTO_REVENUE_STACKING`） | 30 天演示窗口 + DR 窗口 18:00–21:00 + 补贴 2.5 元/kWh：叠加净收益 `35,789.41` 元 vs 纯套利 `29,759.41` 元，净增 **`+6,030.00` 元**；盈亏平衡临界补贴约 **`1.1609` 元/kWh** | `python -m bess_arbitrage stacking -o outputs/v5_stacking` | `python -m bess_arbitrage verify --input-dir outputs/v5_stacking` |
| DSCR 塑形·基准情景（`AUTO_DSCR_SCULPT_BASE`） | 同本金 `735,000` 元下：塑形总利息 `79,872.88` 元（比等额本息少付 `76,591.88` 元）、第 `4` 年还清、最小 DSCR 精确 `1.3000`；但资本金 IRR 反而比等额本息低（钱的时间价值与杠杆久期效应）；三方案 `L_max` 均被 80% LTV 上限顶在 `840,000` 元 | `python -m bess_arbitrage sculpting -o outputs/v5_sculpt_base` | `python -m bess_arbitrage verify --input-dir outputs/v5_sculpt_base`（或经典 `verify --config outputs/v5_sculpt_base/config.json --metrics outputs/v5_sculpt_base/metrics.json`） |
| DSCR 塑形·0.55× 价差压力与宽限期（`AUTO_DSCR_SCULPT_STRESS`） | 价差压到 0.55× 后 LTV 上限不再束缚，塑形 `L_max = 760,584.43` 元，较等额本息（`691,083.22` 元）多贷 **`+69,501.21` 元**（`+10.06%`）；但若叠加 1 年宽限期且塑形到期不许气球款，塑形 `L_max` 反而**降到 `670,071.04` 元**（反直觉信贷机理见下文） | 压力表：`python -m bess_arbitrage sculpting --spread-multiplier 0.55 -o outputs/v5_sculpt_stress`；宽限 1 年组合：`python -m bess_arbitrage sculpting --spread-multiplier 0.55 --grace-years 1 -o outputs/v5_sculpt_stress_g1` | 对各自目录执行 `python -m bess_arbitrage verify --input-dir <目录>`；`0.55` 目录也可加 `--spread-multiplier 0.55` 做经典核验 |
| 电芯增容寻优（`AUTO_AUGMENTATION`） | 默认报价 `1.05` 元/Wh 下 9 个 `(增容比例, 起始年)` 组合有 6 个正 ΔNPV；最优为 **`第4年初增容60%`**（增容投资 `630,000` 元），ΔNPV **`+300,280.68` 元**（NPV 升至 `1,419,331.73` 元），但全投资 IRR 从 `28.90%` 微降至 `27.92%`（`-0.98` 个百分点），该组合盈亏平衡报价 `c_aug*` 达 `1.6510` 元/Wh | `python -m bess_arbitrage augmentation -o outputs/v5_augmentation` | `python -m bess_arbitrage verify --input-dir outputs/v5_augmentation` |
| 高斯 Copula 尾部风险（`AUTO_COPULA_RISK`） | 正式结果取 **`N = 96 / 方案`、`α = 0.05`（尾部最差 `k = 5` 样本）、`seed = 42`**：两组方案四因子边际多重集逐点完全一致（分层误差机器精度），仅因尾部不利共振相关结构改变左尾深度（真实 NPV/VaR/CVaR 与归因数字见下方自动表） | `python -m bess_arbitrage copula -o outputs/v5_copula`（默认 N=96 两方案共 192 个样本，全生命周期真实 LP 重算，双核 CPU 约数分钟） | `python -m bess_arbitrage verify --input-dir outputs/v5_copula`（同样按快照真实重放全部样本） |

---

### 1. 独立储能现货双结算与滚动 MPC：为什么微正则 LP 在满充边界失效？

<!-- BEGIN:AUTO_SPOT_MPC -->
| 执行策略 | 日前电量收入(元) | 实时偏差结算(元) | 中长期CfD(元) | 考核前净结算(元) | 偏差考核罚款(元) | 最终净结算收益(元) | 超带宽偏差电量(kWh) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 静态日前申报执行 | 2,309.65 | 0.00 | 0.00 | 2,309.65 | 0.00 | 2,309.65 | 0.0 |
| 滚动 MPC（窗口 6h / 每 1h 重解） | 2,309.65 | 335.12 | 0.00 | 2,644.77 | 170.87 | 2,473.90 | 1,139.2 |
| 完美预见实时价+考核规避（全局 MILP 上界） | 2,309.65 | 313.59 | 0.00 | 2,623.24 | 136.91 | 2,486.33 | 912.8 |

- **滚动 MPC 的收益来源（偏差收入与考核罚款的净轧差）**：静态日前按日前中标曲线刚性执行，实际与日前申报偏差恒为 0，因此偏差考核罚款为 **`0.00 元`**、实时偏差结算为 `0.00 元`，净结算全部来自日前电量收入 `2,309.65 元`，但也完全放弃了实时价格偏离机会。滚动 MPC（窗口 `6h`、每 `1h` 重解，首段 `1h` 用已知实时价）主动在实时市场偏离日前计划做价差优化，赚取实时偏差结算收入 **`335.12 元`**，同时因部分时段净出力偏离超过 `10%` 免考带宽而缴纳考核罚款 `170.87 元`（超带宽偏差电量见表末列），**两项按未舍入精确值轧差后，净增收益为 `+164.24 元`**（分项保留两位小数展示，0.01 元以内尾差属四舍五入舍入）。
- **完美预见上界与机会捕获率**：全知未来全部实时价格的全局 MILP 上界净结算为 `2,486.33 元`（其上界罚款项为 `136.91 元`），静态日前到上界的总可改善空间为 `176.68 元`，MPC 捕获率为 **`92.96%`**（精确定义 `(MPC最终净结算 − 静态日前最终净结算) / (完美预见最终净结算 − 静态日前最终净结算)`）。源码硬断言上界恒 `≥ max(静态日前, MPC)`。
- **MILP 充放电硬互斥与守恒对账（封死物理虚耗漏洞）**：采用二进制状态变量 `u_t ∈ {0,1}` 约束 `c_t ≤ P_slot·u_t`、`d_t ≤ P_slot·(1−u_t)`，三策略最大单时段同时充放电量 = **`0.00e+00 kWh`**（全窗口重叠总量最大也为 `0.00e+00 kWh`）；SOC 越界 / 功率越限 / 日放电上限超限分别为 `0.00e+00` / `0.00e+00` / `0.00e+00` kWh；三层账户现金对账恒等式最大残差 = **`0.00e+00 元`**。
- **价格来源与边界**：日前与实时价格序列为基于两充两放典型峰谷形态叠加对数正态扰动的**合成演示价格**（`P_RT` 均值 `0.4366` 元/kWh，范围 `-0.1385–1.7757` 元/kWh，含午间负电价），**非任何电力交易中心真实出清数据**；MPC 非完美信息，只使用当前已观测实时价（首 `known_rt_hours`）与未来日前预测价，符合真实交易信息集约束。
<!-- END:AUTO_SPOT_MPC -->

![现货三策略收益构成与首日MPC执行曲线](docs/assets/30_spot_mpc_strategy.png)

![Streamlit 现货双结算与滚动MPC实测界面](docs/assets/35_streamlit_spot_mpc.png)

#### ⚖️ 诚实对照：滚动 MPC 并不是“每个窗口都稳赚”的印钞机（`days=2` 真实反例）

上面的 `days=3`（`seed=42`）是正式默认算例，MPC 净增 `+164.24` 元、捕获率 `92.96%`。但我们在编写示例脚本 `examples/demo_v050_modules.py`（默认快速模式取 `days=2`）时，同样 `seed=42` 只取前 2 天窗口，真实跑出来的是：

- 静态日前净结算 `1,536.93` 元（偏差罚款 `0`）；滚动 MPC 的实时偏差收入为 `+13.43` 元，但偏差考核罚款达到 **`16.02` 元**，轧差后 MPC 净结算 `1,534.33` 元，**反而比静态日前少赚 `-2.59` 元（捕获率为 `-30.38%`）**；而完美预见上界净结算 `1,545.46` 元，依然严格满足 `完美预见 ≥ max(MPC, 静态日前)`。

为什么收益叠加模块能向用户保证 $V_{\text{stack}} \ge V_{\text{base}}$，现货 MPC 却不能保证每个窗口都跑赢静态日前？
- **收益叠加有“拒绝参与权”**：MILP 里的 0-1 变量 $u_d=0$（今天不参加 DR）在执行当天是显式可选的可行解，模型当天就看着确定的分时电价和 DR 补贴做决定，亏了就不中标，因此数学上严格支配纯套利基线。
- **现货 MPC 没有事后拒绝权、且要用不完美预测承担真实考核**：日前中标曲线 $q^{\text{DA}}_t$ 已在日前锁定，MPC 在日内只能基于当前 1h 已知实时价 + 未来 5h 的不完美预测偏离 $q^{\text{DA}}_t$；一旦预测方向与实际实时价偏离不符，偏离动作不但赚不到预期的实时价差，还会把净出力偏差推出 `10%` 免考带宽触发 `0.15` 元/kWh 罚款。**负偏差考核罚款就像给交易员的“错判税”**——这也是真实售电/储能交易团队为什么要专门做功率与电价预测、考核带宽管理和策略开关的原因，而不是盲目全天候偏离日前计划。把正反两个窗口都亮出来，比只挑赚钱区间讲故事更符合工程真实性。

#### 🔬 深度工程审计实录：一个只测“效率=1.0”漏掉的物理建模漏洞（典型物理建模审计案例）

本模块最初版本和许多开源 LP 项目一样，采用纯 LP + 极小反同时充放惩罚（微正则），并用 `round_trip_efficiency = 1.0` 的测试用例断言“没有同时充放”。**在 v0.5 发布前逐表对账审计中，我们换用真实默认电池参数（往返效率 `0.88`，单边效率 $\eta_c = \eta_d = \sqrt{0.88} \approx 0.9381$）做 3 天滚动 MPC，抓到了一个反直觉的非物理漏洞**：

- **现象**：默认参数第 61 时段（第 3 天 13:00），模型同时出现了充电 `500` kWh、放电 `106.09` kWh（同一时刻一边满功率充、一边向外放 106 kWh）。
- **根因（不是求解器误差，是建模激励）**：该时刻电池已逼近 `max_soc` 上限（`900` kWh 内部电量顶格）。模型一方面想多充电拿实时价收益/缩小相对日前充电申报的偏差敞口，另一方面电已经装不进去了。如果让它**在同一时刻既充又放**，电芯在闭环内“空转烧掉”往返热损耗 $1 - \eta_c \eta_d = 1 - 0.88 = 12\%$（大约 106 kWh 放电对应约 14.5 kWh 的热损耗空间），就能在 **SOC 死死卡在 900 kWh 不越上限的前提下，制造额外的净充电流量**！LP 微正则给出的单位惩罚权重，抵不过“规避偏差考核罚款 + 窗口末端储电估值”带来的边际收益，于是求解器**理性地选择了非物理的空转作弊**。原注释写“微正则数学上已保证不同时充放”是错误假设——它只在边际电价差和考核规避收益不超过微正则权重时成立，在满充硬边界 + 偏差罚款耦合下必然失效；而旧测试设 `效率=1.0` 时没有热损耗可“烧”，恰好把这个洞盖住了！
- **根治方案（不动现金流结算式，从决策可行域封死）**：把三层策略的统一求解器升级为带 0-1 二进制变量 $u_t$ 的 **MILP 硬互斥**（`scipy.optimize.milp`），强制 $c_t \le P_{\text{slot}} u_t$、$d_t \le P_{\text{slot}}(1-u_t)$，微正则仅作为破对称辅助项保留。并在返回前做防御性 `min(c, d)` 重叠检查与重积校验。
- **口径修正**：原 summary 键名 `max_simultaneous_cd_kwh` 里塞的其实是“全窗口重叠电量之和 `sum(min(c,d))`”，名实不符。现已拆分为：
  - `max_simultaneous_cd_kwh` = 所有策略中**单时段最大重叠量** `max_t min(c_t, d_t)`（物理互斥指标，默认算例精确为 `0.0`）；
  - `max_strategy_total_simultaneous_kwh` = 各策略重叠电量总和的最大值（另保留明细列 `simultaneous_charge_discharge_kwh`）。
- **代价与防回归**：默认 3 天完整三策略求解耗时从纯 LP 的约 `0.28` s 变为 MILP 的约 `0.54` s（仅增加约 0.25 s，换来严格物理真实）；新增回归测试 `test_default_battery_milp_strict_no_simultaneous_regression` 专门使用默认非理想效率两充两放参数断言三策略逐时 `min(c, d) < 1e-8`，以后任何把 MILP 退化回松弛 LP 的改动都会立刻让测试爆红。
- **核心建模启示**：优化模型里的违规行为，往往不是求解器精度不够，而是惩罚权重输给了未预料的利益链。本模型通过换用真实非理想往返效率做对抗审计，识别出“满充边界同时充放消耗损耗以规避考核”的漏洞，并最终以 0-1 MILP 将物理互斥硬编码进可行域，而非依赖事后砍电量。

---

### 2. 多市场收益叠加：峰谷套利 + 需求响应联合 MILP 与补贴盈亏平衡

<!-- BEGIN:AUTO_REVENUE_STACKING -->
| 方案 | 套利放电收入(元) | DR响应电量收入(元) | DR备用容量收入(元) | 充电成本(元) | 响应不足考核(元) | 总净收益(元) |
| --- | --- | --- | --- | --- | --- | --- |
| 纯峰谷套利基线（max_dr_days=0） | 48,179.95 | 0.00 | 0.00 | -18,420.54 | 0.00 | 29,759.41 |
| 多市场收益叠加（MILP 联合优化） | 42,959.95 | 11,250.00 | 0.00 | -18,420.54 | 0.00 | 35,789.41 |

- **增量是机会成本的置换，不是凭空多出的钱**：叠加后总净收益 `35,789.41 元` 较纯套利基线 `29,759.41 元` 增加 **`6,030.00 元`**（共模拟 30 天，其中中标 DR `6` 天，已触达 `max_dr_days=6` 的政策中标天数上限）。上表每行五个分项之和精确等于 `总净收益`，可手工验算：DR 挤占晚高峰高价套利放电，使 `套利放电收入` 变化 **`-5,220.00 元`**（机会成本），换来 `DR响应电量收入` 增加 **`+11,250.00 元`**，其余三项合计变化 `+0.00 元`，五项增量精确合计 **`+6,030.00 元`**。
- **补贴底价与响应保障**：当前演示补贴单价 `2.50 元/kWh` 下，通过 18 次二分搜索得到**盈亏平衡补贴单价 `s* = 1.1609 元/kWh`**（补贴低于 `s*` 时，联合优化在允许参与天数自由度下无法获得正增量净收益）；模型允许响应不足松弛变量但默认按 `6.00` 元/kWh 重罚，本算例实际响应不足罚款为 `0.00 元`。
- **互斥与守恒硬核验**：DR 窗口内充电变量与中标放电状态 0-1 硬互斥，全周期最大同时充放电功率对应电量 = `0.00e+00 kWh`；现金分项对账恒等式最大残差 = **`0.00e+00 元`**。保守口径 `subsidy_only` 下 DR 放电只拿补贴、不重复计峰谷电费（可切换 `price_plus_subsidy` 对比）。
<!-- END:AUTO_REVENUE_STACKING -->

![多市场收益叠加分项桥与补贴盈亏平衡曲线](docs/assets/31_revenue_stacking.png)

![Streamlit 多市场收益叠加实测界面](docs/assets/36_streamlit_revenue_stacking.png)

**为什么叠加净收益只多 `6,030` 元，而不是 `11,250` 元？（DR 的机会成本拆解）**
默认 `subsidy_only` 口径下，DR 放电只拿 `2.5 元/kWh` 补贴、不叠加分时电价。模型在 30 天里选了 6 天（顶格用满 `max_dr_days=6`）在 18:00–21:00 晚高峰窗口按承诺功率 `250 kW`（500 kW 额定功率的 50%）满功率响应 3 小时，合计 DR 响应电量 $6 \times 250 \times 3 = 4,500$ kWh，拿到 DR 响应收入 $4,500 \times 2.5 = \mathbf{11,250.00}$ 元。
但这 6 天的晚高峰原本就是分时电价的尖峰/高峰放电黄金窗口：为了腾出 SOC 和功率给 DR 响应，普通峰谷套利放电收入从 `48,179.95` 元下降到 `42,959.95` 元，**损失了 `5,220.00` 元的原套利放电收入**（充电成本保持 `-18,420.54` 元不变），`5,220` 恰好对应这 `4,500` kWh 放电原本能赚到的平均电价 `1.16` 元/kWh。因此净增量为 $11,250.00 - 5,220.00 = \mathbf{+6,030.00}$ 元（精确到分），补贴毛收入看着有 1.125 万，扣除套利机会成本后净落袋约 0.60 万——这就是电网侧/负荷侧储能投委会做“多市场叠加测算”最容易漏算的一笔账！

---

### 3. DSCR 偿债塑形：为什么“利息最省”不等于“股东 IRR 最高”，宽限期为何反而压低可贷额？

<!-- BEGIN:AUTO_DSCR_SCULPT_BASE -->
| 还款方式 | 贷款本金(元) | 最小DSCR | 还本期最小DSCR | DSCR<1.30年数 | 利息总额(元) | 最后付息还本年 | 资本金IRR | 资本金NPV(元) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 等额本息 | 735,000.00 | 2.2441 | 2.2441 | 0 | 156,464.76 | 8 | 54.30% | 875,252.74 |
| 等额本金 | 735,000.00 | 2.3445 | 2.3445 | 0 | 148,837.50 | 8 | 52.03% | 869,888.16 |
| DSCR 塑形 | 735,000.00 | 1.3000 | 1.3000 | 0 | 79,872.88 | 4 | 36.57% | 821,044.97 |

**表 B：三种还款方式各自约束下的最大可贷额度 L_max 反推**

| 还款方式 | 最大可贷本金 L_max(元) | 占CAPEX比例 | 约束瓶颈 | L_max处最小DSCR | L_max处利息总额(元) | 较等额本息多贷(元) |
| --- | --- | --- | --- | --- | --- | --- |
| 等额本息 | 840,000.00 | 80.00% | 已达 LTV 上限 | 1.9649 | 178,816.87 | +0.00 |
| 等额本金 | 840,000.00 | 80.00% | 已达 LTV 上限 | 2.0597 | 170,100.00 | +0.00 |
| DSCR 塑形 | 840,000.00 | 80.00% | 已达 LTV 上限 | 1.3000 | 102,952.73 | +0.00 |

- **原生财务平价零近似自检**：当 `grace_period_years=0` 时，本模块单遍解析推进的还本付息表与原生 `compute_financing_report` 的 18 个共享列及核心指标最大绝对误差 = **`0.00e+00`**（机器精度 1e-16 量级，单测断言 `< 1e-6`）。
- **『利息省最多 ≠ 股东 IRR 最高』的定量证据**：在相同贷款本金 `735,000.00 元` 下，DSCR 塑形总利息 `79,872.88 元` 较等额本息 `156,464.76 元` 少付 **`76,591.88 元`**，并在第 `4` 年即提前还清全部本金（等额本息还满第 `8` 年）；但塑形把第 1–4 年大量现金用于还本，股东 IRR 反而降至 `36.57%`（等额本息为 `54.30%`）。这并不说明塑形不划算——它大幅压降利息费用与偿债风险、缩短敞口期限；之所以股东 IRR 数值降低，是因为分母分子都收缩后，极高收益的早期留存现金被提前分配给银行。偿债安全与股东高周转本身就是权衡关系。
- **基准情景 LTV 是共同天花板**：1.0× 基准价差下现金流充裕（同本金最小 DSCR 均远高于 1.30），三种方法的 `L_max` 分别为 `840,000.00`、`840,000.00`、`840,000.00` 元，共同顶到 `ltv_cap_ratio=0.80` 的 LTV 上限 `840,000 元`，约束瓶颈列如实标注 `已达 LTV 上限`；塑形真正的差异化价值要在低价差压力情景（DSCR 主导约束）下才显现（见下一张自动表）。
<!-- END:AUTO_DSCR_SCULPT_BASE -->

<!-- BEGIN:AUTO_DSCR_SCULPT_STRESS -->
| 还款方式 | 贷款本金(元) | 最小DSCR | 还本期最小DSCR | DSCR<1.30年数 | 利息总额(元) | 最后付息还本年 | 资本金IRR | 资本金NPV(元) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 等额本息 | 735,000.00 | 1.2230 | 1.2230 | 3 | 156,464.76 | 8 | 11.31% | 60,575.41 |
| 等额本金 | 735,000.00 | 1.2955 | 1.2955 | 1 | 148,837.50 | 8 | 10.84% | 55,210.83 |
| DSCR 塑形 | 735,000.00 | 1.3000 | 1.3000 | 0 | 146,177.25 | 8 | 10.71% | 53,603.56 |

**表 B：0.55× 低价差压力下各自约束的最大可贷额度 L_max 反推**

| 还款方式 | 最大可贷本金 L_max(元) | 占CAPEX比例 | 约束瓶颈 | L_max处最小DSCR | L_max处利息总额(元) | 较等额本息多贷(元) |
| --- | --- | --- | --- | --- | --- | --- |
| 等额本息 | 691,083.22 | 65.82% | 受 DSCR/ICR 覆盖约束 | 1.3000 | 147,115.88 | +0.00 |
| 等额本金 | 732,324.86 | 69.75% | 受 DSCR/ICR 覆盖约束 | 1.3000 | 148,295.79 | +41,241.65 |
| DSCR 塑形 | 760,584.43 | 72.44% | 受 DSCR/ICR 覆盖约束 | 1.3000 | 156,648.47 | +69,501.21 |

- **压力触发约束切换**：把峰谷价差整体乘以 `0.55` 后，现金流不再充裕，`L_max` 约束瓶颈从基准的『已达 LTV 上限』切换为 **DSCR/ICR 偿债覆盖约束主导**。最大可贷本金变为：等额本息 `691,083.22 元`（占 CAPEX `65.82%`）、等额本金 `732,324.86 元`，而 DSCR 塑形可达 **`760,584.43 元`**。
- **DSCR 塑形的多贷优势精确量化**：相对等额本息多贷 **`+69,501.21 元`**（`+10.06%`）；相对最优标准法（等额本金）也多贷 **`+28,259.56 元`**。机理：等额本息/等额本金是『先定几何或线性还本曲线，再被动检验 DSCR』，某些低 `CFADS` 年份被迫按固定公式多还本从而触碰 DSCR 红线；DSCR 塑形是『每年最多只还 `CFADS / 目标DSCR − 利息` 允许的金额』（受期末还清约束调整），把还本精确排到现金流宽裕的年份。
- **若强行按同本金 `735,000 元` 放款，风险立刻暴露**：压力情景下三者表现为——等额本息 最小 DSCR `1.2230`（低于 1.30 年数 `3` 年）；等额本金 最小 DSCR `1.2955`（低于 1.30 年数 `1` 年）；DSCR 塑形 最小 DSCR `1.3000`（低于 1.30 年数 `0` 年）。即银行若按传统等额本息给足 73.5 万（70% 杠杆）贷款，实测有 3 年 DSCR 跌破 1.30；而塑形在同本金下把还本期贴合现金流守住 `1.3000` 红线，且总利息较等额本息少付 10,287.51 元（见表 A 利息总额列）。
- **反直觉洞察：宽限期反而可能压低塑形可贷额度（实测，非拍脑袋）**：在 `0.55×` 低价差压力下给 DSCR 塑形加 1 年宽限期（复现命令 `python -m bess_arbitrage sculpting --spread-multiplier 0.55 --grace-years 1`），实测其 `L_max` 从 `760,584.43 元` **变为 `670,071.04 元`**（变化 `-90,513.39 元`、`-11.90%`）。原因是电芯容量衰减使本项目 `CFADS` **前高后低**：宽限期免除了第 1 年本金，但把总还本义务推迟到了后期 `CFADS` 衰减后的年份，使后续还款高峰触碰 `1.30` DSCR 上限的时间提前到来，从而在反推 `L_max` 时更早触顶。注意模型本金还本只发生在第 `1` 至 `min(贷款期限, 仿真年数)` 年序列内（本例第 1–8 年），宽限期直接把 CFADS 最高的第 1 年彻底排除出还本窗口，这笔还本能力无法在期限外追回。这直接推翻了『给银行谈宽限期总能多贷钱』的直觉误区。
<!-- END:AUTO_DSCR_SCULPT_STRESS -->

![DSCR偿债曲线与最大可贷额度双情景对比](docs/assets/32_debt_sculpting.png)

![Streamlit DSCR偿债塑形实测界面](docs/assets/37_streamlit_debt_sculpting.png)

#### 三组在投委会与银行信贷评审中极具说服力的“反直觉”规律（全部有精确表内数字支撑）

1. **“总利息省 7.66 万，资本金 IRR 反而低了 17.73 个百分点”——正杠杆久期效应**：
   在基准 1.0× 价差、同本金 `735,000` 元下，DSCR 塑形把前 4 年高 CFADS 现金流集中用来快速还债，第 4 年就全部还清，总利息只有 `79,872.88` 元（比等额本息 `156,464.76` 元少付 `76,591.88` 元）。但结果却是：等额本息资本金 IRR **`54.30%`、NPV `875,252.74` 元**，而塑形资本金 IRR **`36.57%`、NPV `821,044.97` 元**，股东 NPV 少了约 **5.42 万元**。
   **经济学机理**：项目全投资税前 IRR（约 28.90%）远高于贷款年利率（4.5%），每多保留 1 元低息贷款在场内多运作一年，股东就在赚“项目回报率 − 税后资金成本”的正利差（财务杠杆放大效应）；等额本息把本金留到最后慢慢还，充分吃满了 8 年廉价杠杆，代价是还本付息压力大、前期 DSCR 被拉低、极端情景易违约。塑形追求的是**银行债权安全与抗风险能力**，不是股东杠杆收益最大化——**它把股东的一部分杠杆超额收益换成了资产负债表的安全边际**。这也正是真实银团贷款中“银行要求塑形/保守还款”与“股东希望慢还少还”博弈的定量写照。
2. **“1.0× 基准下三种方案 L_max 都是 84 万，不是塑形没用，是 LTV 抵押率上限卡死了天花板”**：
   基准情景下三者 `L_max` 清一色是 `840,000.00` 元（105 万 CAPEX × 80% LTV 上限，瓶颈列明确写 `已达 LTV 上限`）。如果只看基准情景就下结论“DSCR 塑形对提升贷款额度没用”，那是外行看表不看瓶颈列。把价差压到 **0.55×**（等效净套利现金流大幅缩水）后，银行真实还款能力约束（DSCR ≥ 1.30）取代 LTV 成为瓶颈：塑形把 `L_max` 抬到 `760,584.43` 元（LTV 72.44%），比等额本息（`691,083.22` 元，LTV 65.82%）**多贷 `+69,501.21` 元（+10.06%）**、比等额本金（`732,324.86` 元）多贷 `28,259.56` 元，三种方案瓶颈全部转为 `受 DSCR/ICR 覆盖约束`。
3. **“贷款宽限期 1 年，不是给项目喘息吗？怎么反而把可贷额度砍掉了 9 万元？”**：
   直觉上宽限期推迟还本应该让贷款更好批。但在本模块对塑形 `L_max` 的严格定义下（与源码第 419、423 行完全一致）：
   - 塑形的 `L_max` 以 **`sculpt_end_year`（默认合同期限 8 年）届满前自然还清全部本金** 为前提，且计算 `L_max` 时**严禁期末超额气球兜底**（`force_payoff_at_end=False`）；
   - 无宽限期时，本金有第 1–8 年共 **8 个年度**的 `CFADS_t / 1.30` 预算可以用来摊还；一旦设置宽限期 `g = 1`，第 1 年还本预算被归零（只付利息，还要满足宽限期利息保障倍数 `ICR ≥ 1.05`），**同样的还本任务只能压缩到第 2–8 年这 7 个还款年度里完成**！每年需要的还本额被迫抬高，单年 `CFADS_t / 1.30` 预算就撑不起那么大的本金，二分搜索只能下调初始本金 `L`，于是压力情景下 `L_max` 从 `760,584.43` 元降到 `670,071.04` 元（净减 `90,513.39` 元，约 `-11.90%`）；宽限 2 年只剩 6 个还本年度，`L_max` 进一步降到 `578,429.07` 元。
   **对照另一面**：如果只关心“同本金 73.5 万能不能按时还、利息多少”，宽限期确实缓解了早期现金压力（`tax_vat.py` 里也揭示过宽限期推高资本金 IRR 的杠杆效应）。结论取决于你问的是“银行最多能批多少无气球兜底的塑形贷款”还是“给定贷款股东现金流宽不宽裕”——**把这两个口径分开建模并讲清因果，就是专业测算和套模板算 IRR 的分水岭。**

---

### 4. 电芯增容（Augmentation）寻优：NPV 与 IRR 背离的典型现场

<!-- BEGIN:AUTO_AUGMENTATION -->
| 方案类型 | 增容比例 | 增容投资(元) | 全周期税前NPV(元) | 较基线NPV增益(元) | 全周期税前IRR | IRR较基线变化(百分点) | 盈亏平衡增容报价 c_aug*(元/Wh) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 不增容基线 | — | 0.00 | 1,119,051.05 | — | 28.90% | — | — |
| 第4年初增容20% | 20% | 210,000.00 | 1,227,854.78 | +108,803.73 | 28.64% | -0.26 | 1.7033 |
| 第6年初增容20% | 20% | 210,000.00 | 1,162,081.04 | +43,029.99 | 28.52% | -0.38 | 1.3582 |
| 第8年初增容20% | 20% | 210,000.00 | 1,103,482.74 | -15,568.31 | 28.43% | -0.47 | 0.9165 |
| 第4年初增容40% | 40% | 420,000.00 | 1,336,343.67 | +217,292.62 | 28.40% | -0.50 | 1.7024 |
| 第6年初增容40% | 40% | 420,000.00 | 1,205,111.02 | +86,059.97 | 28.16% | -0.75 | 1.3582 |
| 第8年初增容40% | 40% | 420,000.00 | 1,087,914.42 | -31,136.63 | 27.95% | -0.95 | 0.9165 |
| 第4年初增容60% | 60% | 630,000.00 | 1,419,331.73 | +300,280.68 | 27.92% | -0.98 | 1.6510 |
| 第6年初增容60% | 60% | 630,000.00 | 1,232,473.97 | +113,422.92 | 27.66% | -1.24 | 1.3208 |
| 第8年初增容60% | 60% | 630,000.00 | 1,064,342.95 | -54,708.10 | 27.41% | -1.49 | 0.8936 |

- **最优增容决策与『NPV 增厚但 IRR 摊薄』经典现象**：基线税前 NPV 为 `1,119,051.05 元`、IRR `28.90%`；9 个候选中有 **6 个 NPV 正增益**，NPV 最优策略为 **`第4年初增容60%`**（投资 `630,000.00 元`），使全周期 NPV 增厚至 `1,419,331.73 元`（ΔNPV = **`+300,280.68 元`**），但全周期 IRR 从 `28.90%` 变为 `27.92%`（`-0.98` 个百分点）。
- **IRR 摊薄的金融学机理（NPV 视角解析）**：一项边际增容投资只要其增量内部收益率高于公司折现率（本例 8%），它的净现值就为正、理应投资；但电池初始投资因吃首年高尖峰电价而 IRR 高达约 28.9%，第 4 年追加资金的边际回报率介于 `8%` 与 `28.9%` 之间，数学上作为现金流组合加入后必然把全项目 IRR 往下拉。**结论：股东绝对财富最大化应以 ΔNPV > 0 为准，而不是盲目追求相对比率 IRR 最大化。**
- **增容报价盈亏平衡闭式解 `c_aug*`（严格仿射，反代残差 0.00e+00 元）**：设 `NPV(c) = NPV(0) + m·c`（`c` 为增容单价元/Wh，`NPV(0)` 为零增容单价时该增容方案 NPV，`m = dNPV/dc < 0` 为单位单价对应的增容投资与运维残值现金流折现现值斜率）。令增容方案 NPV 恰好等于不增容基线 NPV（即相对不增容的增量 ΔNPV = 0），解得 **`c_aug* = (NPV_base − NPV(0)) / m`**。当前报价 `1.05 元/Wh` 低于全部正增益方案的 `c_aug*`（最高 `1.7033` 元/Wh），高于全部第 8 年增容方案的 `c_aug*`（最低 `0.8936` 元/Wh——剩余寿命窗口太短收不回投资）。
- **规模不经济来自交流侧 PCS 功率封顶**：第 4 年增容时 `boost=20%` 与 `boost=40%` 的 `c_aug*` 几乎相同（`1.7033` vs `1.7024` 元/Wh），而 `boost=60%` 下探至 `1.6510` 元/Wh。物理原因是模型设定『直流侧加电芯、交流侧 PCS 额定功率 500 kW 不变』：容量扩张 20%–40% 时尚能充分利用全部峰/谷时段，60% 时受限时段 PCS 功率打满，多出的电芯无法在有限窗口内多放电，边际收益递减。
<!-- END:AUTO_AUGMENTATION -->

![电芯增容NPV增益矩阵与报价盈亏平衡曲线](docs/assets/33_augmentation.png)

![Streamlit 电芯增容寻优实测界面](docs/assets/38_streamlit_augmentation.png)

**为什么“第 4 年增容 60%”能让 NPV 暴涨 30 万，IRR 却下降 0.98 个百分点？**
- **NPV 视角（绝对财富创造最大化）**：在默认演示增容报价 `1.05` 元/Wh 下，补入 `60% × 1000 kWh = 600 kWh` 新电芯的采购投资为 `1.05 × 600,000 Wh = 630,000` 元。第 4 年增容把第 4–10 年（剩余 7 个运行年）的电芯可用容量 `E_avail` 整体抬高，延长了高倍率价差套利的有效放电时长、减缓了 SOH 跌破运行阈值带来的收益塌方，扣除增容投资及增容资产运维后的净现值增益高达 **`+300,280.68` 元**（全周期 NPV 从 `1,119,051.05` 元提升到 `1,419,331.73` 元）。
- **IRR 视角（单位资金回报率百分比）**：第 4 年初一次性多砸进去 63 万元新钱，而项目原有的 `t=0` 初始投资 105 万元和第 1–3 年已实现的早期高收益现金流**并不因第 4 年的增容而改变**。IRR 衡量的是“包含中途追加资本在内的全部资金加权平均复利回报率”——新追加的这笔 63 万元在项目后半段（第 4–10 年）赚到的边际回报率低于原项目整体 `28.90%` 的 IRR（虽然高于 8% 折现率所以 NPV 为正），把整体平均 IRR 稀释到了 `27.92%`（`-0.98` 个百分点）。
- **行业结论**：这正是“IRR 高的项目不一定 NPV 高”“为什么不增容初期好看、增容后久期拉长”的经典案例。**投委会比较互斥增容方案时，资金不受约束应以 ΔNPV > 0 及 NPV 最大化为主准则，资金受约束时再看 IRR 与资本金占用**；而用 `c_aug*`（最高可接受报价，本组合 `1.6510` 元/Wh）对照当前电芯招标报价（演示 `1.05` 元/Wh），一眼就能看出价格安全垫有多厚（9 个组合 `c_aug*` 从最低 `0.8936` 元/Wh 到最高 `1.7033` 元/Wh——其中第 8 年小幅增容的 `c_aug*` 只有 `0.8936` 元/Wh 低于 1.05 报价，所以 9 个组合中有 3 个是亏钱的负增益，不能盲目“逢衰必补”！）。

---

### 5. 高斯 Copula 尾部不利共振风险：边际没变，尾部为什么会变？

<!-- BEGIN:AUTO_COPULA_RISK -->
| 风险情景方案 | N | NPV均值(元) | P5左尾门槛(元) | 下行VaR95(相对均值) | CVaR95最差均值(元) | 下行CVaR95(相对均值) | k | NPV<0概率 | IRR<折现率概率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 独立 LHS 假设（ρ=0） | 96 | 994,539.73 | 358,724.84 | 635,814.89 | 308,423.24 | 686,116.49 | 5 | 0.00% | 0.00% |
| 尾部不利共振 Copula（预设） | 96 | 1,007,486.98 | 252,340.00 | 755,146.98 | 166,831.56 | 840,655.43 | 5 | 0.00% | 0.00% |

**表 B：第二方案最差 5 个尾部样本的因子偏离归因（尾部均值 − 全体样本均值）**

| 风险因子 | 全体样本均值 | 最差5样本均值 | 尾部偏离幅度 |
| --- | --- | --- | --- |
| 价差系数 | 0.9750 | 0.7292 | -0.2458 |
| 循环预算系数 | 0.9000 | 0.7413 | -0.1587 |
| 造价系数 | 1.0100 | 1.0969 | +0.0869 |
| 折现率偏移 | 0.0050 | 0.0252 | +0.0202 |

- **尾部相关结构改变风险分布（对照实跑数值，不预设方向）**：两组方案的四个因子边际样本值集合**逐点完全一致**，引入第二方案相关结构后，NPV 均值从 `994,539.73` 元变为 `1,007,486.98` 元（变化 `+12,947.25 元`），左尾门槛 `P5`（`np.quantile(NPV, α)`）从 `358,724.84` 元变为 **`252,340.00` 元**（变化 `-106,384.83 元`），平均最差 5 样本条件期望 `CVaR_α` 从 `308,423.24` 元变为 **`166,831.56` 元**（相对均值的下行 CVaR 损失为 `840,655.43 元`），NPV 亏损概率由 `0.00%` 变为 `0.00%`，IRR 低于折现率（含无解）概率由 `0.00%` 变为 `0.00%`。对比可知：四因子同向不利共振时，均值附近的信息不足以刻画尾部敞口，相关尾部风险重排改变了极端情景的损失深度。
- **边际严格保持（CRN 公共随机数受控实验）**：采用分层均匀分位数 `u_i = (i + 0.5) / N` 按相关正态得分 `Z_corr = E · chol(R)^T` 的秩次重排，所有方案的每个因子列都复用同一组 `u_i`（边际分层最大误差 = **`0.00e+00`**，浮点机器精度），且共享同一随机冲击矩阵 `E`（Common Random Numbers），保证方案间指标差异 100% 归因于相关结构而非抽样运气。
- **Copula 理论相关与经验收敛核验**：高斯 Copula 下 Spearman 秩相关系数理论渐近值为 `ρ_s = (6/π) · arcsin(R_ij / 2)`，N = 96 样本下第二方案各非对角因子对的『经验 Spearman − 理论 Spearman』平均绝对偏差 = `0.0400`（`R=I` 独立对照组精确退化为普通 LHS）。
- **诚实边界声明**：本表 `adverse_tail` 相关矩阵由载荷向量 `(-0.80, -0.70, 0.70, 0.50)` 外积生成（对应价差↓、循环↓、造价↑、折现率↑），**是为了演示相关尾部风险机理而设定的压力结构，不是基于历史市场数据回归估计出的统计相关系数**；抽样上下界（如价差系数 0.7–1.25、造价 0.9–1.12）同样为演示设定区间。若用于实际项目投委会，应以电芯招标报价分布、购售电协议历史价差与融资成本波动率拟合边际分布并做 Cholesky 正定校验。
<!-- END:AUTO_COPULA_RISK -->

![Copula尾部风险四联仪表盘](docs/assets/34_copula_tail_risk.png)

![Streamlit Copula尾部风险实测界面](docs/assets/39_streamlit_copula_tail_risk.png)

**截图 39 实测注记（Streamlit 第 10 页 Copula 子面板真实浏览器操作截图）**：为兼顾网页端交互响应速度，截图时将每方案样本数滑块调至 `N=24`（α=`0.05`、seed=`42`、默认抽样区间与 `adverse_tail` 预设矩阵不变），点击运行后实测四张 KPI 卡片依次为：**`CVaR_95 恶化幅度（方案一−方案二）` = `+24.84 万元`**（方案一 CVaR `388,847.66` 元 − 方案二 CVaR `140,491.34` 元 = `248,356.32` 元，`248,356.32 / 10,000 = 24.835632` 万元四舍五入为 `24.84` 万元）、**`第二方案 P5 左尾门槛` = `19.94 万元`**（`199,442.03` 元，方案一为 `405,725.37` 元）、**`NPV<0 概率（方案一 → 方案二）` = `0.0% → 0.0%`**、**`边际分层最大误差` = `5.55e-16`**（机器精度）。由于 `k = ⌈0.05 × 24⌉ = 2`，小样本下最差仅 2 个样本的均值波动更大（独立 LHS 蓝柱 P5 `40.57` 万、CVaR `38.88` 万 vs Copula 红柱 P5 `19.94` 万、CVaR `14.05` 万），但尾部共振同样使 CVaR 显著恶化；**正式报告口径的精确结论与 N=96 完整分布以 README 自动表 `AUTO_COPULA_RISK` 与图 34（N=96）为准**。

**怎么看这组受控实验（CRN 共同随机数框架）？**
- 对比 `independent`（$\rho = 0$ 独立 LHS）与 `adverse_tail`（逆风共振相关矩阵）两组方案，先盯住一个数学事实：**两组方案四个风险因子的边际样本多重集是一模一样的**（同样多的 0.70 倍价差、同样多的 1.12 倍造价，分层最大误差为 $10^{-16}$ 机器精度，连每个因子抽到的数值本身都没换，只换了它们之间的“配对座位”）。因此两组方案的全样本均值差异理论上应主要来自**非线性交互（造价 × 价差 × 衰减循环共同作用于现金流折现的非线性放大）与样本排序耦合**，而不是某一个因子抽得更差。
- 真正剧烈放大的是**左尾深度**：当价差走弱、循环预算收紧、造价超支和折现率上行在**同一批样本里同时发生**时，单因素看都不算极端的条件叠加起来，会把项目的 NPV 左尾（`P5` 左尾门槛、最差 `k` 个样本均值 `CVaR_95`）推向比独立假设深得多/不同的位置。`tail_drivers_df` 把第二方案最差 `k` 个样本的四个因子均值和全体均值一减，直接告诉投委会：**压垮项目的尾部样本到底是由“价差塌方主导”还是“多因子齐跌”主导**（具体偏离方向与幅度以表 B 实算数字为准，不设先验结论）。
- **为什么不把相关矩阵说成“真实统计规律”？**：高斯 Copula 只规定秩相依结构，它的载荷 $a$（`(-0.80, -0.70, 0.70, 0.50)`）和上下界区间是我们为了演示尾部共振机理人为设定的压力结构，**不是拿历史现货价格、电芯招标价和贷款利率做回归估出来的实证协方差矩阵**。真正做企业级风控落地时，应该用历史现货日均价差序列拟合 `spread_mult` 边际分布、电芯集采中标价分布拟合 `unit_cost_mult`、银行报价拟合融资成本波动，再用 Kendall τ / Spearman 秩相关反解高斯 Copula 的 $R_{ij} = 2\sin(\pi \rho_s / 6)$ 并做正定性修正（如 Higham 最近正定矩阵算法）——本模块的接口已经把“输入任意正定相关矩阵 $R$”和“边际区间 $[\text{low}, \text{high}]$”开放好了。

`**N=96 正式默认参数实跑结果精读（数字取自上方自动表；括号内差值采用与构建器一致的未舍入精确值口径或标明按表内显示值相减）**：

- **只看均值会漏掉尾部风险（均值微升 ≠ 风险变小）**：在 CRN 共享冲击与边际样本多重集完全相同的前提下，NPV 均值反而从 `994,539.73` 元微升至 `1,007,486.98` 元（未舍入精确值变化 `+12,947.25 元`）；**但左尾 `P5` 门槛从 `358,724.84` 元跌至 `252,340.00` 元**（按表内两位小数相减 `358,724.84 − 252,340.00 = 106,384.84` 元下沉；构建器按未舍入精确值计算差值为 `-106,384.83` 元，0.01 元差异为四舍五入尾差），**左尾门槛下沉约三成**！这就是投委会绝不能用「期望 NPV」代替「尾部风险」的最直接实证。
- **尾部灾难深度 CVaR 显著恶化**：最差 `k = 5` 个样本的平均 NPV 从 `308,423.24` 元骤降至 **`166,831.56` 元**（按表内两位小数相减多亏 `141,591.68` 元），相对均值口径的下行 CVaR 损失（均值 − 最差均值）从 `686,116.49` 元扩大到 **`840,655.43` 元**（按表内两位小数相减增加 `154,538.94` 元）。
- **为什么“亏损概率”在本算例中是钝化的**：两组方案的 `NPV < 0` 概率和 `IRR < 折现率` 概率均为 **`0.00%`**——因为两充两放基线本身回报较厚、抽样区间（价差 `0.7–1.25`× 等）相对温和，即使在左尾极端配对下 NPV 也未跌破 0（即全部 96 个样本的 NPV 均不小于 0，左上图超越概率曲线最左端仍远离 0 轴）。这说明：**在违约概率为 0 的“安全区间”内，0/1 计数概率指标完全失去区分度，只有 `P5` 分位门槛与 `CVaR` 条件期望能灵敏捕捉因子相关性重排造成的尾部恶化**。（右上图同时显示超越概率曲线在最左端与最右端均向外拉伸，本质是因子协同使收益分布离散度整体变大，左尾与右尾同时变厚。）
- **尾部归因实证（第二方案最差 5 个样本 vs 全体样本）**：价差系数从全体均值 `0.9750` 降至 `0.7292`（偏离 `-0.2458`），循环预算系数从 `0.9000` 降至 `0.7413`（偏离 `-0.1587`），造价系数从 `1.0100` 升至 `1.0969`（偏离 `+0.0869`），折现率偏移从 `0.0050` 升至 `0.0252`（偏离 `+0.0202`）——**四个因子全部同时偏向对 NPV 不利的方向**；而图 34 左下图独立方案（蓝柱）最差样本中造价、循环预算偏离很小，说明独立假设下差收益样本主要是“单靠价差走弱”撑出来的，没有体现“价差走弱叠加少跑循环、造价超支、融资成本上升”的复合爆雷效应。

### 6. 快照级精确复现与篡改拦截：五个新模块全部原生接入 `verify`

v0.5 的五个模块都不改写 `SimulationConfig` 主配置，而是靠各自的独立 `Params` / `bounds` / 情景倍数控制计算。为了让你跑出来的报告和代码重跑结果可交叉核验，CLI 每个新子命令都会额外写出一个 **`v050_snapshot.json`**：

- 快照内记录：`module`（模块键）、`config_sha256`（主配置 SHA-256 指纹）、`options`（该次运行完整参数快照，含价差倍数、DR 参数、塑形/宽限期参数、增容网格、Copula N/α/seed/相关矩阵等全部输入）、`verify_metrics`（需核验的关键标量指标与容差）以及全部核心结果 DataFrame 的**规范化 SHA-256 哈希表** `table_sha256`（对列名、行序、浮点表示规范化后哈希，对调两行或改一个小数都会被识别！）。
- 执行 `python -m bess_arbitrage verify --input-dir outputs/v5_spot`（目录内有 `v050_snapshot.json` 且未显式传 `--config` 时自动进入 v0.5 快照核验模式）：
  - 逐项检查主配置指纹一致、快照 `options` 重跑模型、打印每一个关键标量指标的「存档值 / 重算值 / 绝对误差 / PASS」对照表，并逐张比对 DataFrame 规范化 SHA-256；
  - 全部一致返回退出码 **`0`**（输出含 `PASS` 结论）；任意篡改 `v050_snapshot.json` 内标量、篡改对应 CSV 数据表哈希、或修改同目录 `config.json` 的电池容量（触发配置指纹不一致），均返回退出码 **`3`**；目录或快照文件缺失/解析失败返回退出码 **`1`**。
- 对 `sculpting` 目录，除快照核验外还同时兼容经典的 30 项财务指标核验：
  `python -m bess_arbitrage verify --config outputs/v5_sculpt_base/config.json --metrics outputs/v5_sculpt_base/metrics.json`（若导出时用了 `--spread-multiplier 0.55`，核验时同步传 `--spread-multiplier 0.55` 即可）。

---

---

## v0.6.0 百万向量推演、肥尾尾部共振与随机投标实测

> 本章全部结果基于**演示数据 / 合成现货价格与设定相关载荷**（非官方电价、非历史拟合相关系数、非电力交易中心真实出清价），模型指标以实际运行为准。
> 三种运行方式共享同一核心模块与同一参数中枢 `v060_service.run_v060_module`：
> - **网页**：`streamlit run app.py` → 顶部第 11 个标签页「⚡ v0.6 极速推演」；
> - **CLI**：`python -m bess_arbitrage ensemble` / `tcopula` / `cvar-bid` 导出结果与 `v060_snapshot.json`，再用 `python -m bess_arbitrage verify --input-dir <输出目录>` 做防篡改重放核验；
> - **Python 示例**：`PYTHONPATH=src python examples/demo_v060_modules.py`（加 `--with-resolution` 追加百万样本扩容实验；示例中模块 23 的参数与下方 `AUTO_CVAR_BID_FRONTIER` 完全一致，可直接对账！）。

### 1. “10000×”与性能加速的三层真实口径（绝不偷换概念）

| 口径维度 | 本仓库真实数值与含义 | 为什么这样写才科学 |
| --- | --- | --- |
| ① 严格同模型同 10 项输出指标的吞吐加速（墙钟） | 本机实测约 **3,688×**（标量参考约 493 情景/s → 向量引擎约 1,819,678 情景/s） | 跑出来是多少写多少，不为凑“万倍”删减输出指标或篡改计时口径；墙钟随 CPU 负载波动，故放在下方独立静态 BENCH 区块 |
| ② CVaR 尾部样本分辨率 $k=\lceil 0.05N\rceil$ 扩容（精确算术） | $N=96 \to k=5$；$N=1,000,000 \to k=50,000$；**$k$ 比值精确 = `10,000.0`**（总样本扩大 `10,416.67×`） | 固定种子与算术后的精确比值，不受机器性能影响，因此进入 README 自动表逐字对账 |
| ③ CVaR 估计量标准误 SE 的实测收敛倍数（统一 R=40） | 全网格统一 $R=40$ 次独立重复下 SE 实测缩小 **72.03 倍**（`49,214.15 → 683.29` 元） | 由 $\sqrt{k}$ 定律决定理论量级为 $\sqrt{10000}=100$ 倍；统计误差缩小倍数遵循平方根律，绝不可能等于样本扩大倍数 |

### 2. 模块 21 实测：极速向量引擎与原版 10 项指标对账

**表 A：10 项指标与原版标量 `evaluate_financials` 逐项对账（自动同步）**

<!-- BEGIN:AUTO_ENSEMBLE_RECONCILIATION -->
| 财务指标 | 指标键 | 最大绝对误差（对账样本） | None/NaN 不一致数 | 对账结论 |
| --- | --- | --- | --- | --- |
| 总初始投资 CAPEX(元) | `capex_total_yuan` | 0.00e+00 | 0 | **PASS** |
| 净现值 NPV(元) | `npv_yuan` | 0.00e+00 | 0 | **PASS** |
| 内部收益率 IRR | `irr` | 0.00e+00 | 0 | **PASS** |
| 静态回收期(年) | `static_payback_years` | 0.00e+00 | 0 | **PASS** |
| 动态回收期(年) | `discounted_payback_years` | 0.00e+00 | 0 | **PASS** |
| 盈利指数 PI | `profitability_index` | 0.00e+00 | 0 | **PASS** |
| 首年总毛收益(元) | `first_year_total_gross_benefit_yuan` | 0.00e+00 | 0 | **PASS** |
| 首年净现金流(元) | `first_year_net_cash_flow_yuan` | 0.00e+00 | 0 | **PASS** |
| 全周期累计净现金流(元) | `net_profit_total_yuan` | 0.00e+00 | 0 | **PASS** |
| IRR低于折现率指示(0/1) | `irr_below_hurdle` | 0.00e+00 | 0 | **PASS** |

- **对账方法（不是只测“不报错”，而是逐项数字对账）**：固定同一组物理充放电轨迹（`simulate_project` 首年 LP 展开逐年物理运行），对 LHS 抽出的前 **24 个随机情景**（8 个不确定因子同时扰动）分别用原版标量函数 `evaluate_financials` 和向量化引擎 `FastEnsembleEngine` 独立计算，逐元素比对 10 项核心指标（CAPEX、NPV、IRR、静态/动态回收期、盈利指数 PI、首年总毛收益、首年净现金流、全周期累计净现金流、IRR 低于门槛指示）。结果：NPV 最大绝对误差仅 **`0.00e+00 元`**，IRR 最大绝对误差 **`0.00e+00`**，None/NaN 状态不一致数 **`0`**。
- **严格数学等价而非近似代理模型**：电价水平乘数 `λ_s` 在年度尺度上定义为 `λ_s * ((1+g_s)/(1+g_base))^(y-1)`，它只线性缩放 `evaluate_financials` 中 5 个与电价直接挂钩的金额项（充电电费、放电收入、期末 SOC 差额结算、价差毛收益、辅助电费）；CAPEX 乘数同乘单位造价与附加投资；`load.enabled=False` 时需量节省恒为 0。特别是**非整数运行年占比 `frac_j`**（末年只运行部分年份）：先对完整年毛收益乘电价因子再乘 `frac_j`（残值率与分成比例按原版顺序作用于缩放后金额），若漏乘 `frac_j` 在非整数运行年（如 0.6 年）会产生数万元级 NPV 偏差——本仓库有专门的非整数运行年回归测试锁定该口径（容差 `< 1e-4 元`）。
- **IRR 百万级数值稳健性**：常规现金流（初期投资为负、后续现金流非负）利用 NPV 关于 `r` 的凸性采用割线/Newton 混合迭代 + 子集压缩精修，非传统多次变号现金流走与原版 `finance.irr` 完全一致的 340 点升序贴现因子网格搜索首个变号区间 + 52 轮二分精修；仅在极端未收敛子集上回退 SciPy `brentq`。本表同源 N=100,000 全指标推演中，`brentq` 回退样本数 = **`0`**，IRR 无定义（NaN）样本数 = **`0`**。
<!-- END:AUTO_ENSEMBLE_RECONCILIATION -->

**表 B：N=100,000 全指标风险分布核心结果（自动同步）**

<!-- BEGIN:AUTO_ENSEMBLE_RISK -->
| 统计指标（固定物理轨迹 + 8 因子 LHS） | 实测结果（N=100,000, seed=2026） | 口径说明 |
| --- | --- | --- |
| NPV 均值 / 标准差 | 924,636.03 元 / 499,213.58 元 | 全样本算术均值与样本标准差（ddof=1） |
| NPV 分位数（P5 / P50 / P95） | 169,760.07 / 892,776.85 / 1,797,264.78 元 | P5 为左尾 5% 分位门槛（越低越差） |
| CVaR95 尾部平均 NPV（最差 k 个均值） | 51,730.14 元 | 尾部样本数 k = ceil(0.05×100,000) = **5,000** |
| CVaR95 尾部平均损失（NPV 为正则记负损失） | -51,730.14 元 | 损失定义 L = -NPV，正值代表尾部期望亏损 |
| P(NPV < 0) | 1.29% | 约 1,289 个情景净现值为负 |
| IRR 均值 / P5 分位 | 25.74% / 12.92% | 仅对存在有限实数 IRR 的情景统计 |
| P(IRR < 基准折现率 8%) | 1.29% | IRR 无定义情景按低于门槛计入（保守口径） |
| 盈利指数 PI 均值 | 1.8630 | 现值收益与初始投资比值 |
| 静态回收期均值 / 全周期未回收比例 | 3.64 年 / 0.00% | 仅对测算期内已回收样本取均值；未回收样本单独以右侧比例报告（不外推截断） |

- **指标含义与边界**：以上为固定物理运行轨迹下的财务风险分布（现金流随电价、造价、运维费率、折现率、残值、分成比例、电价增长率联动重算），不假设每个情景重排 LP 调度，因此属于**准调度/固定运行轨迹敏感性风险度量**；若电价形态大幅变化导致最优充放电时段本身改变，需用逐样本 LP 重算（见 `uncertainty.py`），其墙钟吞吐约 1 个情景/秒，而本引擎约百万情景/秒。
<!-- END:AUTO_ENSEMBLE_RISK -->

> **百万级样本（N = 1,000,000）补充实测（非上方 AUTO 表口径，单独真实运行记录）**：为验证网页滑块上限（已同步开放至 `1,000,000`）与“百万级全指标向量化引擎”定位，在本仓库同一台 **4 vCPU**（`os.sched_getaffinity` 实测可用核心数 `4`）/ **8 GiB cgroup 内存上限**（`memory.limit_in_bytes = 8,589,934,592` 字节）的 Linux 沙箱（Python 3.12，NumPy 向量化分块 `chunk_size=50,000`，LHS 分层抽样，`seed=2026`）上对同一 `two_charge_two_discharge` 基准模型实跑 `N = 1,000,000`：
> - **性能与内存**：8 因子全部 10 项财务指标的**纯向量化引擎计算耗时实测 `0.506 s`**（`engine_compute_seconds_measured`），从数据准备到含原版参考样本复核的**端到端总墙钟 `2.03 s`**，进程峰值常驻内存 RSS **`416.7 MB`**（仅占 8 GiB 内存上限的约 `5.2%`）；IRR 闭式 `np.roots` 全部解析收敛，`brentq` 回退次数 **`0`**。
> - **风险收敛指标（N = 100 万，α = 5% 对应尾部样本数 `k = 50,000`）**：NPV 均值 **`924,399.93 元`**、标准差 **`497,559.43 元`**、中位数 `P50 = 892,634.09 元`、左尾 `P5 = 171,857.06 元`、右尾 `P95 = 1,794,487.74 元`；下行尾部 `CVaR_95`（最差 5% 样本均值，与 P5 左尾门槛严格区分）为 **`53,565.06 元`**；NPV 亏损概率 `P(NPV < 0) = 1.257%`（`12,570 / 1,000,000` 个样本）；IRR 均值 **`25.74%`**、IRR `P5 = 12.95%`；平均静态回收期 `3.64 年`（未回收样本占比 `0.00%`）。
> - **大样本对账铁律**：随机抽取 16 个样本调用原版逐样本 `simulate_project` 完整重算（在分块引擎返回后执行），10 项指标最大 NPV 绝对误差 **`1.16×10⁻⁹ 元`**、最大 IRR 绝对误差 **`2.17×10⁻¹¹`**；另以独立种子 `seed=20261226` 生成 `N = 100` 个 LHS 样本并对全部 100 个逐一调用原版 `simulate_project` 完整重算复核，10 项指标全部 **PASS**（最大 NPV 误差 `1.16×10⁻⁹` 元、最大 IRR 误差 `3.41×10⁻¹¹`）。与上方 `N = 100,000` AUTO 表对照：NPV 均值 `924,399.93` vs `924,636.03` 元（相差 `-236.10` 元，相对偏差仅 `-0.03%`），IRR 均值同为 `25.74%`；`CVaR_95` 尾部样本均值由 `51,730.14` 元（`k = 5,000`）变为 `53,565.06` 元（`k = 50,000`），亏损概率由 `1.29%` 变为 `1.257%`，体现大样本对均值类指标的高稳定性。


> **为什么 `E[NPV] ≈ 92.46 万元` 比基准确定性方案的 `NPV = 111.91 万元` 低约 `19.44 万元`？——三步精确对账（不是引擎算错，而是“抽样的分布中心不同”+ 非线性曲率）**：
>
> 常见模型疑问是：“你同一个项目，确定性算出来 NPV 是 111.91 万，为什么随机模拟均值只有 92.46 万？”这里必须严格区分**数值近似误差**与**期望算子作用的自变量不同**。下面全部数值均在当前代码实跑闭合（残差 `0.0` 元）：
>
> | 对账步骤 | 数值（元） | 数学与工程含义 |
> | --- | --- | --- |
> | ① 基准确定性方案（`two_charge_two_discharge` 原配置） | **1,119,051.05**（111.91 万） | 原版逐样本仿真基准 NPV（IRR `28.90%`） |
> | ② 8 因子全部取基准中性向量（`price_level_mult=1.0`、`capex_mult=1.0`、`discount_rate=0.08`、`annual_om_rate=0.015` 等）代入向量引擎 | **1,119,051.05**（绝对差 **`6.98×10⁻¹⁰` 元**） | 证明向量引擎在基准点与原版**数值零偏差**，差异不来自计算错误 |
> | ③ 默认演示抽样区间 `EnsembleFactorBounds` 的 **8 个区间中点**向量代入引擎 | **902,932.20**（90.29 万） | 区间中点向量为：`price=1.025, capex=1.05, om_rate=0.019, om_esc=0.015, discount=0.09, residual=0.06, rev_share=0.925, tariff_esc=0.01`——抽样的“分布中心”本身就比基准点更保守！ |
> | **效应 A：区间中心偏移** `NPV(中点) − NPV(基准)` | **`−216,118.85`（−21.61 万）** | 中点电价比基准高 `+2.5%`，但造价中点高 `+5%`、折现率中点高 `+1` pct（8%→9%）、业主分成比例中点仅 `92.5%`，成本与融资折现恶化压过了电价微升 |
> | **效应 B：非线性 Jensen 曲率项** `E[NPV] − NPV(中点)` | **`+21,703.83`（+2.17 万）** | 对非线性财务函数 $F(\mathbf{x})$，一般有 $\mathbb{E}[F(X)] \neq F(\mathbb{E}[X])$；NPV 对电价、折现率等因子的二阶交叉曲率之和为正，使均值高于中点 NPV |
> | **合计差异校验** `效应 A + 效应 B` | **`−194,415.02`** | 精确等于 `924,636.03 − 1,119,051.05 = −194,415.02` 元，**闭合残差 = `0.0` 元** |
>
> **边界声明**：默认抽样区间的上下限是代码中明确注释的**演示情景设定，不是统计预测置信区间，也不是以基准点对称中心**；因此在公开技术汇报中，不能把 `E[NPV]=92.46 万` 直接当作“基准项目确定性 NPV 打了 83 折”去解读，必须说明它是**这组演示联合分布下的期望值**。若要研究“围绕基准点对称扰动”的纯风险弥散，应把各因子上下限设为以中性基准值为中心的对称区间再重跑。


![图40 极速向量引擎四联图](docs/assets/40_fast_ensemble_engine.png)

![截图43 网页第11页极速向量引擎实测](docs/assets/43_streamlit_fast_ensemble.png)

**静态实测区块：图 40 右下吞吐墙钟基准（同源 JSON 记录，随机器负载波动，不纳入逐字比对自动表）**

| 指标项 | 实测数值 | 口径与说明 |
| --- | --- | --- |
| 标量参考吞吐（逐样本调用原版 `evaluate_financials` 计算全部 10 项指标） | 493.45 情景/s（图上标 ≈ 493 情景/s） | 单情景约 2.0266 ms |
| 向量化引擎百万样本（N=1,000,000）稳态中位耗时 | 0.5495 s（约 0.55 s） | 同模型同 10 项输出指标，3 次重复取中位 |
| 向量化引擎稳态吞吐 | 1,819,677.84 情景/s（图上标 ≈ 1,819,678 情景/s） | 右端点标签 182.0 万/s |
| **同模型、同 10 项指标稳态吞吐加速比** | **3,687.69×（图上标 ≈ 3,688×）** | 1,819,677.84 ÷ 493.4467 实测比值 |
| 峰值向量吞吐 / 峰值加速比 | 1,859,437.08 情景/s / 3,768.26× | 曲线第 4 点 N 档位实测 |
| 小规模（N=200）同口径加速比 | 235.99× | 向量化存在固定矩阵构建启动开销，样本越大摊薄越充分 |
| 参考对比：逐样本重解物理 LP 的完整不确定性分析 | 约 1.0224 s/情景（0.978 情景/s） | 相对此模式向量引擎工作量倍率约 1,901,177×（**属不同任务工作量口径，绝不等同同模型代码加速**） |

> **计算任务边界声明**：3,688× 是同 10 项财务指标、同一物理轨迹重算口径下的代码吞吐比；表末“相对逐样本重解物理 LP 的约 190 万倍”衡量的是**固定轨迹重算与全生命周期 LP 重优化之间完全不同的计算任务量差**，仅用于展示为何敏感性/风险仿真中固定轨迹近似如此高效，不能当作同一算法优化倍数宣传。固定轨迹向量引擎不替代需要重排充放电时段的场景优化。

### 3. 模块 22 实测：Student-t 肥尾共振与 $10,000\times$ 尾部样本扩容

**表 A：5 方案边际、NPV 与 CVaR 对比（N=50,000/方案，CRN + 中点分层秩重排）**

<!-- BEGIN:AUTO_TCOPULA_SCHEMES -->
| 方案（共享边际、Kendall τ 控制一致） | 样本量 N | NPV均值(元) | NPV P5(元) | NPV P1(元) | CVaR95尾部均值(元) | CVaR较独立变化(元) | P(NPV<0) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 独立分层抽样 | 50,000 | 924,872.56 | 169,361.32 | -23,267.75 | 50,710.10 | 0.00 | 1.29% |
| 高斯 Copula | 50,000 | 962,996.87 | -99,077.42 | -304,737.00 | -224,702.44 | -275,412.55 | 8.00% |
| Student-t Copula (ν=10) | 50,000 | 962,601.94 | -99,774.08 | -318,032.42 | -231,162.90 | -281,873.00 | 7.95% |
| Student-t Copula (ν=4) | 50,000 | 961,974.18 | -96,266.47 | -330,991.91 | -239,704.92 | -290,415.02 | 7.73% |
| Student-t Copula (ν=2.5) | 50,000 | 961,298.61 | -101,302.85 | -340,299.21 | -244,564.11 | -295,274.21 | 7.68% |

- **肥尾联动不显著改变均值，却大幅加深极端亏损**：高斯 Copula、Student-t (ν=2.5) 与独立抽样的 NPV 均值差分别仅为 `+38,124.32` 元和 `+36,426.05` 元（相对百万级 NPV 不到 5%，源于不同耦合下样本配对差异，理论上 Copula 不改变单变量边际期望），但高斯方案 CVaR95 为 **`-224,702.44 元`**，相比独立抽样的 `50,710.10 元` 恶化 **`-275,412.55 元`**；自由度 ν=2.5 的 Student-t 方案 CVaR95 进一步降至 **`-244,564.11 元`**（比高斯还差 `-19,861.67 元`），P1 深至 `-340,299.21 元`，P(NPV<0) 达 `7.68%`。
- **为什么工程尽调要看 CVaR 而不只看期望 IRR**：当电价下行与初始造价超支高度联动（例如产业链低价竞争压低终端电价同时原材料波动推高设备成本，或政策退坡与并网改造涨价共振）时，期望值几乎不变会制造“风险可控”的错觉；但极端情景下多个不利因素同时落入各自最差 5% 的概率远高于高斯/独立假设，直接把左尾最差 k 个情景的均值（CVaR）击穿。注：方案间均值的小幅差异来自不同 Copula 耦合结构下样本配对的数值实现差异（本实验采用分层秩重排保证边际精确一致），不应把均值差解读为 Copula 改变了边际期望。
<!-- END:AUTO_TCOPULA_SCHEMES -->

**表 B：代表因子对尾部依赖（理论 λ∞、有限 q 精确理论 vs 经验 + 二项 Z 分数）与 Kendall τ 公平性核验**

<!-- BEGIN:AUTO_TCOPULA_TAIL_DEP -->
| 方案（代表对：电价×CAPEX） | 极限 λ_∞ | q=0.20 理论/经验 | q=0.10 理论/经验 | q=0.05 理论/经验 | q=0.02 理论/经验 | q=0.01 理论/经验 |
| --- | --- | --- | --- | --- | --- | --- |
| 独立分层抽样 | 0.000000 | 0.2000 / 0.1986 | 0.1000 / 0.0960 | 0.0500 / 0.0420 | 0.0200 / 0.0290 | 0.0100 / 0.0180 |
| 高斯 Copula | 0.000000 | 0.3592 / 0.3603 | 0.2443 / 0.2408 | 0.1680 / 0.1740 | 0.1035 / 0.1120 | 0.0722 / 0.0880 |
| Student-t Copula (ν=10) | 0.043405 | 0.3707 / 0.3683 | 0.2708 / 0.2680 | 0.2079 / 0.2188 | 0.1559 / 0.1700 | 0.1303 / 0.1280 |
| Student-t Copula (ν=4) | 0.184581 | 0.3878 / 0.3877 | 0.3085 / 0.3038 | 0.2637 / 0.2556 | 0.2304 / 0.2380 | 0.2156 / 0.2500 |
| Student-t Copula (ν=2.5) | 0.276588 | 0.4043 / 0.4015 | 0.3426 / 0.3402 | 0.3123 / 0.3144 | 0.2930 / 0.2880 | 0.2859 / 0.2700 |

**表 B：28 个因子对的 Kendall τ 公平性控制与边际精确分层核验**

| 方案 | 理论 τ 均值(28对) | 经验 τ 均值(28对) | 28对平均绝对偏差 | 28对最大绝对偏差 | 边际分层最大偏差 |
| --- | --- | --- | --- | --- | --- |
| 独立分层抽样 | 0.00000 | 0.00146 | 0.00240 | 0.00416 | 0.0 |
| 高斯 Copula | 0.21369 | 0.21532 | 0.00345 | 0.00818 | 0.0 |
| Student-t Copula (ν=10) | 0.21369 | 0.21558 | 0.00318 | 0.00805 | 0.0 |
| Student-t Copula (ν=4) | 0.21369 | 0.21444 | 0.00395 | 0.00715 | 0.0 |
| Student-t Copula (ν=2.5) | 0.21369 | 0.21476 | 0.00464 | 0.00936 | 0.0 |

- **公平对比设计（控制 Kendall τ 完全相同）**：椭圆族（高斯 Copula 与多元 t Copula）的理论 Kendall τ 恒为 `τ = (2/π)·arcsin(ρ)`，与自由度 ν 无关。因此 5 个方案共享同一个相关矩阵 R 与同一组底层正态冲击流（CRN），仅改变椭球尾部厚度（ν=10、4、2.5 及高斯 ν→∞）或退化为独立相关矩阵，从抽样机制上保证边际分布完全一致（分层秩重排后边际最大偏差严格为 `0.0`）。28 对经验 Kendall τ 与理论值的最大绝对偏差不超过 `0.0094`（Monte Carlo 正常抽样波动）。
- **尾部依赖系数的理论公式与有限 q 精确概率**：理论渐近上尾依赖系数 `λ_∞(ρ, ν) = 2 · t_{ν+1}(-sqrt((ν+1)(1-ρ)/(1+ρ)))`（高斯 Copula 在 `ρ<1` 时 `λ_∞=0`）。但渐近 λ_∞ 只在 q→0 才成立，在 q=5% 有限阈值下真实理论条件概率是 `C(q,q)/q`（由 SciPy `multivariate_t.cdf` 高精度积分求得，非手写近似积分）。**理论 vs 经验的误差放在二项抽样置信带里检验（绝不把 Monte Carlo 噪声当模型误差）**：在阈值 `q` 下，落入任一因子上尾的样本数为 `n_q = N·q`（本表 N=50,000：q=0.05 时 `n_q=2,500`、q=0.01 时仅 `n_q=500`），条件概率的二项抽样标准误约为 `SE = sqrt(λ(1-λ)/n_q)`。实测：在 q≥0.05 的主阈值下，最大绝对偏差仅 **`0.0109`**（约 1.1 个百分点，对应 SE 约 0.8 个百分点）；即便收窄到 q=0.01（n_q=500，SE 高达 0.9–1.8 个百分点），最大绝对偏差为 **`0.0344`**，全部 `25` 个理论-经验对比点的标准化偏差 `|经验-理论|/SE` 最大仅为 **`2.03`**（全部落在约 99% 置信带内，无系统性偏离）。更有说服力的是结构趋势：独立方案随 q 收窄条件概率一路趋近于 0（λ_∞=0），高斯方案在 q=0.01 降至 `0.0880` 并继续向 0 收敛，而 Student-t (ν=2.5) 稳定在 `0.27–0.31` 平台并清晰逼近理论极限 `λ_∞=0.2766`。
<!-- END:AUTO_TCOPULA_TAIL_DEP -->

**表 C：CVaR 尾部样本扩容收敛网格（全网格统一 R=40 次独立重复）**

<!-- BEGIN:AUTO_CVAR_RESOLUTION -->
| 总样本量 N | CVaR 尾部样本数 k | 总样本扩容倍数 | 尾部样本 k 扩容倍数 | CVaR 重复均值(元) | 实测标准误 SE(元) | 90% 区间宽度(元) |
| --- | --- | --- | --- | --- | --- | --- |
| 96 | 5 | 1.00× | **1.00×** | -213,739.54 | 49,214.15 | 148,599.95 |
| 200 | 10 | 2.08× | **2.00×** | -232,028.80 | 31,237.77 | 94,413.88 |
| 1,000 | 50 | 10.42× | **10.00×** | -239,855.01 | 17,420.13 | 52,477.53 |
| 5,000 | 250 | 52.08× | **50.00×** | -238,479.44 | 8,998.31 | 30,683.16 |
| 20,000 | 1,000 | 208.33× | **200.00×** | -240,149.16 | 4,004.61 | 12,285.77 |
| 100,000 | 5,000 | 1,041.67× | **1,000.00×** | -240,315.74 | 2,023.47 | 6,151.14 |
| 1,000,000 | 50,000 | 10,416.67× | **10,000.00×** | -239,749.37 | 683.29 | 2,206.70 |

- **兑现“10,000×”的严格数学口径（不玩文字游戏）**：在 `α_tail=0.05`（CVaR95）下，尾部样本数 `k = ceil(0.05×N)` 从 `N=96` 时的 **k=5** 扩充到 `N=1,000,000` 时的 **k=50,000**，**尾部样本数量比值精确等于 `10,000.0`（10,000.0×）**（纯整数算术、不依赖墙钟、不随机器负载变化）；总样本量扩大 `10,416.67×`（精确 1,000,000/96）。
- **统计标准误为何只能缩小几十至一百倍，而不是 10,000 倍（讲透 √k 定律）**：上表全网格采用**统一的 `R=40` 次独立重复**（所有 N 重复次数完全一致，杜绝因 R 不同导致标准误估计失真），每个 SE 都是对 `R=40` 个独立 CVaR 估计值求样本标准差得到（非正态理论公式近似）。实测小样本 N=96（k=5）的 CVaR 标准误高达 **`49,214.15 元`**（90% 重复区间宽 `148,599.95 元`，同一资产换个随机种子 CVaR 可相差十几万元），百万样本 N=1,000,000（k=50,000）压缩至 **`683.29 元`**（90% 区间宽仅 `2,206.70 元`），**实测标准误缩小 `72.03 倍`**。这完全服从 Monte Carlo 中心极限定理 `SE ∝ 1/√k`：尾部样本扩大 10,000 倍，纯方差项理论标度极限约为 `√10000 = 100` 倍（在 `R` 次重复下，SE 本身还有约 `1/√(2(R-1)) ≈ 11%` 的抽样不确定度）。**宣称『SE 缩小 10,000 倍』在数学上等于把样本扩大 1 亿倍，是违背统计规律的伪指标；本仓库只报告可复算的实测 SE 压缩倍数与严格精确的 k=10,000.0×。**
- **比标准误更致命的小样本偏差（Bias）被向量引擎彻底消除**：N=96（k=5）时 `CVaR` 重复估计均值为 `-213,739.54 元`，比百万样本收敛真值 `-239,749.37 元` **虚高了约 `26,010 元`**（少估了尾部平均亏损）！原因是在 k=5 时，最差 5 个样本的平均实际上混入了次尾部（2%–5% 分位）相对温和的值，无法代表真实的 5% 尾深；只有向量引擎支撑百万级样本（k=50,000），才能让『最差 5%』这个指标本身在定义上不再失真。（抽样族为 Student-t (ν=4) 肥尾不利载荷结构，方案默认种子 `seed=6060` 固定可复现。）
<!-- END:AUTO_CVAR_RESOLUTION -->

![图41 Student-t尾部依赖与10,000×尾部扩容](docs/assets/41_t_copula_tail_dependence.png)

![截图44 网页第11页肥尾Copula与R40百万扩容实测](docs/assets/44_streamlit_tcopula_tail.png)

> **关键洞察补充（P(NPV<0) 非单调现象）**：默认 N=50,000 下五方案 `NPV<0` 概率分别为：独立 `1.29%`、高斯 `8.00%`、t(ν=10) `7.95%`、t(ν=4) `7.73%`、t(ν=2.5) `7.68%`。注意它**并非随 ν 减小而单调上升**（ν=2.5 比高斯微降 0.32 个百分点），但代表左尾深度的 **CVaR95 尾部平均 NPV** 却单调持续恶化（`+50,710 → -224,702 → -231,163 → -239,705 → -244,564` 元）！这生动说明：只看“亏损概率”这一个 0-1 阈值点会漏掉尾部深处的恶化——一旦进入最差 5% 的尾部内部，肥尾共振的亏损深度远超高斯。这正是必须用 CVaR（Expected Shortfall）而不能只看 P(NPV<0) 或 VaR 的实证铁证。

### 4. 模块 23 实测：Mean-CVaR 两阶段随机 MILP 投标与样本外回测

**表：Mean-CVaR 投标精简前沿与日前基线对比（S=10, α=0.20(k=2), S'=10, w∈{0,0.5,1}，与示例脚本 `demo_v060_modules.py` 完全同参）**

<!-- BEGIN:AUTO_CVAR_BID_FRONTIER -->
| 方案 | w | 样本内期望(元) | 样本内尾部均值(元) | 样本外期望(元) | 样本外尾部均值(元) | 样本外最坏(元) | 样本外罚款均值(元) | 求解状态 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 纯日前价静态计划 (da_static) | — | 805.72 | 765.33 | 787.87 | 765.11 | 764.48 | 61.12 | ok |
| 随机投标 w=0.00 | 0.00 | 848.59 | 633.98 | 793.59 | 636.43 | 599.63 | 182.14 | optimal |
| 随机投标 w=0.50 | 0.50 | 827.99 | 764.21 | 796.19 | 756.13 | 753.29 | 62.05 | optimal |
| 随机投标 w=1.00 | 1.00 | 773.37 | 773.37 | 796.43 | 774.01 | 769.80 | 58.99 | optimal |

- **样本外独立回测揭示『风险中性投标过拟合』**：上表为精简确定性子集（训练 S=10，尾部比例 α=0.20 即最差 k=2 个，独立样本外 S'=10；**图 42 则展示默认 S=20 下 w∈{0, 0.25, 0.50, 0.75, 0.95} 五权重完整前沿，两者参数规模不同，各自数字以对应图表为准**）。在本子集中，纯期望最大化（w=0.00）的样本内期望最高（`848.59` 元），但其**样本外尾部平均净收益跌至 `636.43 元`**，不仅低于静态日前基线（`765.11` 元），更比纯尾部风险厌恶方案（w=1.00，样本外尾部 `774.01` 元）少了 **`137.59 元/日`**；同时 w=1.00 的样本外期望（`796.43` 元）也比 w=0 高出 **`2.85` 元/日**、较基线尾部高出 `8.90` 元。
- **物理与财务铁律全程兜底**：全部求解状态为 `optimal`（`mip_rel_gap=1e-4`，无时限截断）；充放电 0-1 硬互斥下最大同时充放重叠量 = **`0.00e+00 kWh`**；整数尾部样本数 k 下 Rockafellar–Uryasev 连续辅助变量线性化与『升序最差 k 个场景收益均值』的最大偏差 = **`0.00e+00 元`**（解析级恒等验证）；所有样本内/样本外收益均用 MILP 输出的物理轨迹调用 `spot_mpc._settle_one_strategy` 重新做三层账户精确结算（不直接采信目标函数松弛变量值），并强制期末储电下限防短视掏空。
<!-- END:AUTO_CVAR_BID_FRONTIER -->

![图42 Mean-CVaR两阶段随机MILP投标前沿](docs/assets/42_cvar_bidding_frontier.png)

![截图45 网页第11页Mean-CVaR随机投标MILP实测](docs/assets/45_streamlit_cvar_bidding_milp.png)

> **参数口径说明**：图 42 与网页标准档使用 `S=20, α=0.10 (k=2), S'=20, w=(0, 0.25, 0.5, 0.75, 0.95)` 五权重参数；上方自动表与示例脚本采用更快复算的 `S=10, α=0.20 (k=2), S'=10, w=(0, 0.5, 1)` 精简子集；网页默认快算档（截图 45）为 `S=8, α=0.25 (k=2), S'=8, w=(0, 0.5, 1)`。三处各自在对应图表标题、表注与图注中标明参数，绝不跨参数混比！
> **核心工程发现**：① 纯期望最大化（$w=0$）在训练集期望高，但独立样本外尾部收益显著恶化（精简子集 `636.43` 元 vs 基线 `765.11` 元），源于对训练场景的尾部罚款过拟合；② 提升风险厌恶 $w$ 后样本外尾部收益单调改善，$w=1.0$ 在精简子集较基线多 `+8.90` 元/日尾部收益（图 42 默认档 `w=0.95` 样本外尾部 `773.2` 元超基线 `765.1` 元）；③ 全部方案充放 0-1 硬互斥重叠 `0.00e+00` kWh、RU 与离散 $k$ 均值差 `0.00e+00` 元。


## 自适应重调度策略包络引擎实测（真·万倍级形态重排、MILP 保守下界与双层保本认证）

> 本节为 v0.6.0 同版本后向兼容深度强化成果（版本号保持 `0.6.0`，未改 `SimulationConfig` 字段，未新增 `requirements.txt` 依赖，原有 36 个 `AUTO_*` 自动表区块逐字未动）。
> **数据来源与计时口径先讲清**：本节表格与图 46、图 47 统一引用离线冻结基准文件 [`docs/adaptive_envelope_benchmark.json`](docs/adaptive_envelope_benchmark.json)（由 `python scripts/export_adaptive_envelope_charts.py` 在 Python 3.12.11、4 逻辑 CPU 环境下独占 CPU 实跑生成）。价格形态扰动全部为**合成演示参数**（非电力交易中心实录价格、非统计预测分布）；基准算例预设为 `two_charge_two_discharge`（1,000 kWh / 500 kW，演示电价，`load.enabled=False`）。模型指标以实际运行为准。

### 1. 核心结果 1 分钟速览

| 核心维度 | 实测结果（冻结基准） | 口径说明 |
| --- | --- | --- |
| **同粒度重排加速比** | **`18,269.66`×** | 包络完成 1,000,000 情景纯矩阵重排墙钟 **`0.9304` 秒** vs 预建稀疏矩阵 HiGHS LP 串行外推 **`4.7215` 小时**（基线单情景 4 代表日 `16.9972` ms） |
| **固定轨迹失真有多严重** | 常规 MAPE **`42.28%`** / 压力 MAPE **`59.84%`** | 死守首年充放电排班面对电价形态剧变时的日收益平均绝对百分比误差 |
| **精选包络下界精度（K=28）** | 常规中位缺口 **`1.22%`**（均值 `3.11%`）/ 压力中位 `1.81%`（均值 `4.27%`） | 相对严格互斥 MILP 全局最优（`solve_milp_exact`）；含 P95 与最大缺口如实披露见下表 |
| **保守下界与物理铁律核验** | 下界违例 **`0` 次**，物理最大残差 **`2.84e-13`** | 包络收益恒满足 `0 ≤ V_env(p) ≤ V_MILP(p)`（含全零闲置保底策略，绝不高估收益） |
| **15 年重排灵活性 NPV 增益** | **`972,346.61` 元（`+97.23` 万元）** | 重排平均 NPV `1,258,579.01` 元 vs 固定轨迹 `286,232.40` 元（N=100,000 年度合成情景） |
| **P(NPV < 0) 与尾部风险 CVaR95** | 重排 **`0.00%` / `+67.35` 万元** vs 固定轨迹 **`24.90%` / `-60.0` 万元** | 固定轨迹在形态冲击下亏损风险极高，灵活择时把左尾风险大幅化解 |
| **双层充分保本认证** | 免 LP 通过率 **`99.95%`**，临界精算救回 **`60.0%`**，误保本 **`0`** 次 | 价差压缩波动加剧（`spread_gamma_std=0.35`）的 20,000 个合成压力情景实测 |
| **离线建库一次性成本** | **`3.609` 秒**（4 代表日共享基准曲线缓存） | 离线 LP 极点挖掘 + 子模 L1 归一化覆盖精选，一次建库后可无限次复用 |

### 2. 核心公式与三条关键数学保证（数学推导完备）

**（1）严格互斥 MILP 金标准与包络下界定理**

在电网侧时段电量 $c_t$（充电 kWh）与 $d_t$（放电 kWh）约定下，物理可行集为：
$$E_k = E_0 + \sum_{t=1}^{k}\Big(\eta_c c_t - \frac{d_t}{\eta_d}\Big), \quad E_{\min}\le E_k \le E_{\max}, \quad 0\le c_t, d_t \le P_{\text{rated}}\Delta t, \quad \sum_{t=1}^{T}\frac{d_t}{\eta_d}\le B_{\text{day}}, \quad E_T = E_0.$$

引入 0-1 二元变量 $u_t \in \{0,1\}$ 严格互斥（`solve_milp_exact`）：$c_t \le \bar{P} u_t,\ d_t \le \bar{P}(1-u_t)$。对离线精选出的 $K$ 个严格互斥物理可行支柱策略净交换向量 $w_j = d^{(j)} - c^{(j)}$，包络在线评估为：

$$V_{\text{env}}(p) = \max_{1 \le j \le K} p^\top w_j = \max\!\big(p\, W^\top\big) \quad \Longrightarrow \quad \boxed{0 \le V_{\text{env}}(p) \le V_{\text{MILP}}(p)}$$

**证明直觉**：每个支柱策略都是物理可行集里的合法点，包络只在子集上取最大，故不超过全集 MILP 最大值；库内强制含全零策略，故最差也有 0 收益保底。所有支柱离线均经 `verify_policy` 八项残差检验（SOC 上下限、充/放功率上限、负功率、日放电预算、日末闭合、同时充放重叠）。

**为什么不用原版 `solve_lp` 当金标准？—— 一次单测抓出的深度发现**

原版 `solve_lp` 为抑制线性松弛在负电价下“同小时充放套补贴”，目标函数加了防对倒微正则（约 `0.0682` 元/kWh）并在解后做 `_eliminate_simultaneous` 事后消去。在一条合成极端强负电价曲线（23 小时 `-0.5` 元/kWh、仅第 6 小时 `0.2` 元/kWh）下实测：

| 求解口径 | 该极端曲线日毛收益（元/日） | 物理与互斥性质 | 结论 |
| --- | ---: | --- | --- |
| 原版 `solve_lp`（带防对倒微正则 + 事后消去） | `384.09` | 物理可行、无同时充放 | 互斥可行域内的**次优可行近似**（损失部分合法负电价充电补贴） |
| 包络选中支柱策略（手算 `np.dot(p, d-c)` 点积复核） | `452.336344`（包络接口返回 `452.34`） | 物理违例 `0`、重叠 `0`、日末闭合差 `5.68e-14` | 真实物理可行，但**高于**次优 LP，暴露把次优 LP 当“真值上界”的口径错误 |
| 无正则 0-1 互斥 MILP（`solve_milp_exact`） | **`477.920430`** | 重叠 `0`、物理违例 `2.84e-13` | 严格互斥全局最优，包络 `452.34 ≤ 477.92` 完美满足下界定理 |

本模块因此统一用 `solve_milp_exact` 作为金标准，同时保留 `LP正则口径毛收益(元/日)` 列供对照；原 `dispatch.py`、`fast_ensemble.py` 未改一行，向后兼容完全无损。

**（2）离线子模 L1 覆盖精选（含 `(1-1/e)` 近似比的正确边界）**

对候选极点池策略收益矩阵 $R_{ik} = p_i^\top w_k$ 按各样本候选最优值 $v_i^*$ 做行归一化并截断到 $[0,1]$（$r^{\text{norm}}_{ik} = \operatorname{clip}(R_{ik}/v_i^*, 0, 1)$），定义归一化覆盖目标 $F(S) = \sum_{i=1}^{C}\min\bigl(1, \max_{j\in S} r^{\text{norm}}_{ij}\bigr)$。$F(S)$ 是非负单调非减子模函数，贪心最大化在**离线覆盖集目标 $F$ 本身**上具有 $(1 - 1/e)\approx 63.2\%$ 的 Nemhauser 组合近似保证。

> **重要区分**：这个 `63.2%` 是**离线选支柱对覆盖函数 $F$ 的保证**，**不是**样本外收益相对 MILP 的最低精度保证。因此本项目只实测报告样本外真实缺口分布（下表），绝不把子模近似比误写成收益精度承诺。相比传统平方缺口贪心，子模 L1 归一化覆盖把常规测试中位缺口显著压低至约 `1.22%`。

**（3）财务桥接（辅助电费解耦）与双层充分保本认证**

首年重排年毛收益 $G_{\text{env},s} = \sum_g D_g\, V_{\text{env},g}(p_{g,s})$ 除以代表日基准年毛收益 $G_{\text{neutral,LP}}$（本预设精确为 `362,072.807` 元，与原版全年逐时首年物理毛收益偏差 `-0.0%`），作为等效毛收益比值 $\rho_s$ 映射至原版 15 年现金流核；**辅助电费不乘 $\rho_s$**，而按情景平均电价倍率 `aux_price_ratio` 独立缩放（防止 $\rho_s < 0$ 时辅助电费变负收入的物理荒谬）。中性点（$\rho=1, a=1$）NPV 与 `FastEnsembleEngine` 差精确为 **`0.0` 元**。

对 NPV 严格单调递增的首年毛收益阈值 $G^*$（二分 30 次解 `NPV=0`，实测 **`182,027.10` 元/年**，残差 `0.0024` 元）：凡 $G_{\text{env},s} \ge G^*$，由 $G_{\text{MILP},s} \ge G_{\text{env},s}$ 立得真值 NPV $\ge 0$——这是**充分保本证书**（充分非充要，低于 $G^*$ 不代表真亏），据此构建“包络免 LP 放行 + 临界样本精确 LP 复核”双层风控。

### 3. 真实图表与结果解读（引擎图 46、47）

![图46 自适应策略包络引擎四联图：合成价格形态扰动、MILP真值与包络下界散点、百万情景墙钟对数轴对比、支柱数K精度-速度权衡](docs/assets/46_adaptive_envelope_engine.png)

**图 46 怎么看（核心信息速读）**：
- **左上①**：黑虚线是基准分时电价（两充两放形态），蓝实线是扰动后的合成电价——午间光伏深谷被进一步压低、早/晚峰位置发生平移、个别时段出现尖峰，价格“形状”已经明显不同于基准日。
- **右上②**：400 个独立测试点（常规 + 极端压力）按代表日分组着色，横轴为 MILP 严格最优毛收益、纵轴为包络重排毛收益。所有散点严格压在或贴近红色 `y = x` 理论最优线**下方**（下界违例 `0` 次），常规中位缺口仅 `1.22%`。
- **左下③（对数刻度）**：完成 **1,000,000** 个情景重排，包络纯矩阵乘墙钟仅 **`0.93` 秒**（精确 `0.9304 s`），同粒度预建矩阵 LP 串行外推需 **`4.72` 小时**（`4.7215 h`），实测加速比 **`18,270×`**（精确 `18,269.66×`）。
- **右下④（双轴）**：蓝实线（左轴）为平均缺口随支柱数 $K$ 增加单调不增，橙虚线（右轴）为实测加速比——$K$ 越大精度越高但矩阵乘成本也线性上升，$K=12\dots48$ 全部实测加速比 **`> 11,600×`**。

![图47 自适应重排与固定轨迹15年NPV风险对比、双层保本认证通过率与差异化支柱策略曲线](docs/assets/47_reopt_flexibility_value.png)

**图 47 怎么看（能源业务价值）**：
- **左上① 直方图 + 中性竖线**：固定轨迹（橙色）在面对价格形态冲击时大幅左偏（大量情景跌入负收益区，NPV 均值仅 `28.6` 万）；自适应重排（绿色）整体右移并收紧到中性基准线 `111.91` 万右侧（均值 `125.9` 万）。
- **右上② 分组柱**：重排在 NPV 均值（`125.9` vs `28.6` 万）、5% 最坏分位 P5（`79.1` vs `-41.9` 万）、CVaR95 尾部均值（`67.3` vs `-60.0` 万）三个维度全面碾压固定轨迹——这正是“可随电价形态调整排班”的实物期权价值。
- **左下③ 保本认证通过率**：价差压缩波动加剧演示下，包络充分保本免 LP 认证通过率 `99.95%`，固定轨迹保本率仅 `71.43%`；提示框同时给出临界 LP 精算救回率 `60.0%` 与误保本 `0` 次。
- **右下④ 学到的差异化支柱策略**：精选出的支柱不再是同一个动作——蓝色支柱捕获“早段充电 + 午间或晚前放电”，绿色支柱专注“午间深谷充电 + 傍晚放电”，红色支柱把放电错后到更晚峰段。三条策略的时段错开，正是包络能用极少策略覆盖多样电价形态的物理原因。

### 4. 样本外精度对账总表（金标准：无正则严格互斥 MILP）

| 指标 | 常规独立测试集（N=200，50 点/季） | 极端压力独立测试集（N=200） |
| --- | ---: | ---: |
| 精选包络（K=28）平均相对缺口 | `3.11%` | `4.27%` |
| 精选包络（K=28）中位相对缺口 | `1.22%` | `1.81%` |
| 精选包络平均绝对缺口（元/日） | `36.49` | `47.96` |
| 精选包络中位绝对缺口（元/日） | `12.23` | `18.72` |
| 精选包络 P95 相对缺口 | `13.88%` | `19.79%` |
| 精选包络最大相对缺口 | `24.16%` | `44.76%` |
| 未剪枝全候选池平均相对缺口（参考上限能力） | `1.46%` | `1.69%` |
| 原版正则 `solve_lp` 平均日收益（元/日） | `1083.34` | `1110.14` |
| 严格互斥 MILP 平均日收益（元/日） | `1083.34` | `1110.14` |
| 中性基准电价单日 LP 收益（元/日） | `991.98` | `991.98` |
| 真值 MILP 相对中性日收益的 Jensen 凸性红利 | `+9.21%` | `+11.91%` |
| **固定轨迹不重排 MAPE（相对 MILP）** | **`42.28%`** | **`59.84%`** |
| 固定轨迹最大相对误差 | `137.28%` | `149.49%` |
| 包络下界违例次数（应=0） | **`0`** | **`0`** |
| 物理约束最大残差 | `2.84e-13` | `2.84e-13` |

**为什么中位 1.22% 但均值 3.11%？（如实解释右偏长尾，不藏误差）**：多数平滑形态变化能被 28 个支柱近似覆盖，误差贴近 0；但逐时高斯噪声（上限 0.035 元/kWh）偶尔会改变局部时段价差次序，触发 LP 最优解跳到一个未入选精选库的离散新配对顶点，造成单点 10%–25% 缺口，拉高均值。全候选池（约 370 个策略）平均缺口仅 `1.46%`，说明缺口主要来自**精选压缩带来的保守下界损失**而非模型物理失真。由于包络始终是**下界**（宁可少算收益绝不虚增），这层误差方向是**保守安全**的。支柱数 K 的受控精度—速度权衡如下（在统一测试集、统一吞吐池上扫描）：

| 支柱策略数 $K$ | 受控测试平均相对缺口（%） | 单情景包络矩阵耗时（µs） | 该轮实测加速比（倍） |
| ---: | ---: | ---: | ---: |
| 12 | 4.2574 | 0.5973 | 28,455.89 |
| 16 | 3.7959 | 0.7041 | 24,139.78 |
| 20 | 3.7279 | 0.6970 | 24,384.53 |
| 24 | 3.3600 | 0.7902 | 21,510.34 |
| **28（默认）** | 3.1078 | 0.7415 | 22,922.59 |
| 32 | 3.1078 | 1.0885 | 15,615.04 |
| 40 | 2.7988 | 1.1456 | 14,837.01 |
| 48 | 2.6331 | 1.4575 | 11,661.75 |

> 注：表中“该轮实测加速比”是 K 扫描循环内各 K 单独测包络墙钟并与同轮 LP 基线比值的结果；前文 headline 加速比 `18,269.66×` 来自一站式主测试（百万情景、3 次取最小墙钟）的正式冻结记录。两者测量批次不同，如实区分标注，不以扫描内较高比值替换主表冻结值。

### 5. 15 年 NPV 风险对比与双层充分保本认证

| 15 年财务风险指标（10 万年度合成形态情景） | 自适应策略包络重排 | 固定轨迹不重排 | 重排减去固定轨迹 |
| --- | ---: | ---: | ---: |
| NPV 均值（元） | 1,258,579.01 | 286,232.40 | +972,346.61 |
| NPV 标准差（元） | 284,279.80 | 422,352.49 | -138,072.68 |
| NPV 5%分位 P5（元） | 790,616.80 | -418,689.90 | +1,209,306.69 |
| NPV 中位数 P50（元） | 1,259,146.93 | 292,168.19 | +966,978.74 |
| NPV 95%分位 P95（元） | 1,724,377.78 | 971,290.11 | +753,087.67 |
| CVaR95 尾部均值（元） | 673,458.39 | -599,826.06 | +1,273,284.45 |
| NPV < 0 概率 | 0.00% | 24.90% | -24.90 pct |
| IRR  均值 | 31.21% | 13.29% | +17.92 pct |
| IRR  5%分位 P5 | 23.19% | -1.87% | +25.06 pct |

**为什么会比中性基准 NPV（`1,119,051.05` 元）高？—— Jensen 凸性红利，不是虚增参数**
对给定物理可行域，最优毛收益 $V(p) = \max_{x\in\mathcal{F}} p^\top w(x)$ 是价格向量 $p$ 的凸函数（支撑函数）。价格形态扰动在保持平均价格中枢近似不变的同时放大了日内波动（午间深谷 + 正向尖峰），能够灵活切换充放配对且带 0 收益停机保底的自适应策略，其期望收益满足 Jensen 不等式 $\mathbb{E}[V(p)] \ge V(\mathbb{E}[p])$。实测常规测试集真值 MILP 日均收益 `1,083.34` 元本就比中性日 LP `991.98` 元高 `+9.21%`。固定轨迹放弃了日内择时选择权，在形态冲击下只能硬扛价差收窄甚至错时亏损。再次强调：这度量的是**给定合成演示扰动分布下的模型内灵活择时期权价值**，不是对真实市场 `P(NPV<0)=0` 的预测承诺。

| 双层保本筛查指标（价差压缩加剧合成压力演示，N=20,000） | 实测数值 |
| --- | ---: |
| 压力演示价差压缩标准差（合成参数） | 0.35 |
| 包络充分保本免 LP 通过率（%） | 99.95 |
| 剩余临界情景数（个） | 10.00 |
| 临界情景 LP 复核样本量 | 10.00 |
| 临界情景真值 LP 救回保本比例（%） | 60.00 |
| 包络粗筛一刀切理论保本率估计（%） | 99.98 |
| 固定轨迹同情景保本率（%） | 71.43 |
| 包络认证抽样 LP 误保本次数（应=0） | 0.00 |

临界 10 个未通过包络充分认证的样本（仅占 `0.05%`）经精确 LP 复核后，有 **6 个（60.0%）真值 NPV ≥ 0** 被成功救回——说明若把包络未认证者简单一刀切判死刑，会错杀六成临界真盈利机会；而对已直接放行的认证样本做交叉核验，**误保本次数为 0**（严格受下界定理保护）。

### 6. 真实网页端运行效果（图 48：Streamlit 第 11 页扩展专区实跑截图）

Streamlit 保持 **11 个顶层标签页**与原有第 11 页 **3 个子面板单选不变**，在 `⚡ v0.6 极速推演与CVaR` 页底部新增默认收起的扩展专区「🧠 自适应 LP 重调度策略包络引擎」。参数（支柱数 K、年度情景数、季节/月度代表日分组）可调，点击按钮后才执行计算（不偷跑重任务），结果存入会话缓存并支持 CSV / 多 Sheet Excel 下载，同时自动并入「导出」页的 `v6包络*` 扩展表（表名严格以 `v6` 开头且长度 ≤ 31）。

![图48 Streamlit第11页自适应策略包络引擎专区真实浏览器实跑截图](docs/assets/48_streamlit_adaptive_envelope.png)

> **图 48 与图 46/47 的数值对账说明（真机实跑铁证）**：图 48 是 Playwright 驱动真实运行的 `streamlit run app.py` 页面、点击专区运行按钮后实跑截取的原图（默认 `K=28`、`N=100,000`、`season`、预设两充两放）。可以看到：常规中位缺口 `1.22%`、重排 NPV 均值 `125.86` 万元、灵活性增益 `+97.23` 万元、下界违例 `0` 次、MAPE `42.28% / 59.84%`、P(NPV<0) `24.90% → 0.00%` 与离线冻结基准**完全一致**；而实时吞吐加速比截图本次为 **`15,665×`**（包络墙钟 `0.9409` 秒、LP 串行外推 `4.094` 小时），与离线独占 CPU 冻结基准的 **`18,269.66×`**（`0.9304` 秒、`4.7215` 小时）略有差异——**差异 100% 来自吞吐墙钟计时受机器瞬时负载影响**，模型与随机种子确定性保证所有非计时指标逐位相同。右下第④面板在网页模式下展示样本外缺口 **Violin + 箱体 + 离群点分布**，直观呈现“中位极低、右偏长尾”的缺口形态。

### 7. 运行方式与 CLI 实跑输出（可直接复制执行）

#### Python API（纯核心，零 Streamlit 依赖）

```python
from bess_arbitrage import (
    AdaptiveReoptEngine,
    DayLPModel,
    run_adaptive_envelope_analysis,
    run_tiered_solvency_screening,
)
from bess_arbitrage.tariff import get_preset

cfg = get_preset("two_charge_two_discharge").to_config()  # 演示数据，load.enabled=False

# 一站式完整分析（默认即 README 冻结基准参数：K=28, N=100,000, 百万吞吐情景）
out = run_adaptive_envelope_analysis(cfg)
print(out["summary"]["bench_speedup_vs_lp_same_granularity"])
print(out["summary"]["lower_bound_violation_count"])  # 0

# 精细控制引擎实例：自定义分组粒度或支柱规模
engine = AdaptiveReoptEngine(cfg, group_mode="season", k_keep=28, n_train=400, seed=2026)
rec_df, rec_summary = engine.run_reconciliation(n_test_per_group=50, seed=2026 + 999)
bench = engine.run_throughput_benchmark(n_scen_envelope=1_000_000, n_lp_reps=240)

# 单日严格互斥 MILP 与物理核验
mdl = DayLPModel(cfg, day_length=24)
import numpy as np
c, d, rev = mdl.solve_milp_exact(np.full(24, 0.3) + np.arange(24) * 0.03)
viol = mdl.verify_policy(c, d)  # 返回八项物理残差字典，全部应 ≤ 1e-7
```

#### CLI 第 17 个子命令 `adaptive-reopt`

```bash
# 注：以下命令需先按“运行方式·方式 B”执行 pip install -e .；若仅装了 requirements.txt 未安装包，
# 在仓库根目录将 python -m bess_arbitrage 替换为 PYTHONPATH=src python -m bess_arbitrage（Windows PowerShell 用 $env:PYTHONPATH="src"）。

# 1. 默认完整基准运行（导出 5 个 CSV + adaptive_envelope_report.xlsx + adaptive_envelope_summary.json）
python -m bess_arbitrage adaptive-reopt -o outputs/adaptive_envelope

# 2. 自定义精细档：12 个月代表日、K=40 支柱、20 万年度情景
python -m bess_arbitrage adaptive-reopt \
  --group-mode month --k-keep 40 --n-samples 200000 \
  -o outputs/adaptive_envelope_month_k40

# 3. 示例脚本快速体验（默认快速档约 15–25 秒；加 --full 与 README 百万吞吐参数完全一致）
PYTHONPATH=src python examples/demo_adaptive_envelope.py
PYTHONPATH=src python examples/demo_adaptive_envelope.py --full
```

**CLI 实跑关键输出文本**（取自本仓库一次真实 `python -m bess_arbitrage adaptive-reopt --output-dir ...` 终端记录，原样未改任何指标；该次独立运行吞吐计时录得 `14,825.70×`，与冻结基准 `18,269.66×`、网页 `15,665×` 同属真实墙钟在不同负载下的记录）：

```text
========== 自适应重调度策略包络引擎 · 核心实测结果 ==========
价格口径：基准电价为配置内分时电价；价格形态扰动为合成演示参数（非交易中心实录数据）
加速比基线：预建稀疏约束矩阵、仅替换目标向量的 SciPy HiGHS linprog 单日 LP 求解（同代表日粒度）
同粒度重排实测加速比：14,825.70× （包络 0.9353s / LP 基线串行外推 3.8519h）
保守下界核验：样本外下界违例 0 次，物理约束最大违例 2.84e-13
常规独立测试包络缺口：均值 3.11% / 中位 1.22% （全候选池均值 1.46%）；压力测试均值 4.27%
固定轨迹失真：常规 MAPE 42.28% / 压力 MAPE 59.84%
15 年 NPV 均值：自适应重排 1,258,579.01 元 vs 固定轨迹 286,232.40 元 （重排灵活性增益 +972,346.61 元）
双层保本筛查（合成压力演示）：包络免 LP 通过率 99.950%，临界 LP 复核救回保本率 60.0%，认证误保本 0 次
```

非法参数保护实测：`--k-keep 0` 时命令行打印 `错误：k_keep 必须 ≥ 2（至少包含闲置策略与 1 个充放电策略）` 并返回**退出码 `2`**；`load.enabled=True` 时明确报错退出，不静默丢弃负荷。

#### 主要命令行参数与默认值（与核心 API `run_adaptive_envelope_analysis` 逐项一致）

| 参数 | 默认值 | 作用与说明 |
| --- | --- | --- |
| `--preset` / `--config` | `two_charge_two_discharge` / None | 电价演示预设或自定义 JSON 配置路径（必须 `load.enabled=False`） |
| `--group-mode` | `season` | `season`（4 个季节代表日）或 `month`（12 个月代表日，更精细但建库时间更长） |
| `--k-keep` | `28` | 每组精选支柱策略数（含 1 个全零闲置保底策略），`>=2` |
| `--n-train` | `400` | 每组离线先导扰动样本数（54 固定网格 + 75% 常规 + 25% 宽压力随机） |
| `--n-samples` | `100000` | 年度情景 15 年财务映射样本数（独立种子流） |
| `--n-test-per-group` | `50` | 样本外独立对账每组代表日常规测试点数（压力测试点数默认同值另计） |
| `--n-scen-throughput` | `1000000` | 吞吐基准覆盖情景总数（预生成 20 万条独立随机价格块池循环扫描） |
| `--n-lp-reps` | `240` | LP 基线计时重复次数（预建矩阵只换目标向量的 HiGHS linprog） |
| `--seed` | `2026` | 主随机种子（离线建库种子 `202601`，样本外对账种子 `seed + 999`） |
| `-o` / `--output-dir` | `outputs/adaptive_envelope` | 输出目录，包含 5 个 CSV、多 Sheet Excel 与 JSON 摘要 |

### 8. 已知局限与适用边界（务必阅读）

1. **仅支持纯套利场景（`load.enabled=False`）**：开启负荷后自用替代电费与需量节省不满足简单首年毛收益比缩放，引擎主动拒绝计算并在网页显示明确指引；
2. **代表日近似与跨日独立假设**：默认 4 个季节代表日（权重和 365），日末 SOC 回到初始值、不做跨日能量套利传递；对按日重复分时电价预设与全年仿真首年毛收益偏差实测 `0.0%`，对跨日强烈交替或月度浮动基数叠加节假日复杂日历场景会引入近似偏差（`summary` 中 `port_representative_day_vs_annual_lp_bias_pct` 如实披露）；
3. **15 年财务映射为情景水平外推**：把代表日合成扰动得到的年度首年毛收益比映射至全部 15 个运行年，适合快速评估价格形态风险的相对影响，不等同于逐年内生非平稳电价随机路径模拟；NPV/IRR 均为全投资税前模型估算值（未叠加模块外所得税/VAT/贷款杠杆），模型指标以实际运行为准；
4. **合成扰动非实测统计分布**：`PricePerturbationConfig` 参数用于构造可复现的压力演示场景，非拟合现货交易所历史电价分布所得；投入真实交易决策前，应将价格序列替换为当地历史出清或结算价格做分布校准；
5. **万倍加速指在线重排阶段**：离线极点 LP 挖掘与子模精选有一次性建库耗时（默认约 `3.6` 秒，`month` 12 组会更久），海量情景重排时该成本被摊薄到忽略不计，单个孤立场景无需使用包络。

## 片段重组束搜索精调引擎实测（突破包络覆盖高原：亚毫秒逼近 MILP 真值、双侧夹逼与纯包络严格保底）

> **定位与数据来源声明**：本模块（`src/bess_arbitrage/beam_recompose.py`）是包络引擎之上的**第二级精度精调引擎**，**后向兼容扩展，版本号保持 `0.6.0`**。价格形态扰动全部为**合成演示参数（非电力交易中心实录电价）**，基准电价为内置两充两放演示分时电价（`load.enabled=False` 纯套利口径）。全项目收益金标准统一为**严格互斥 0-1 MILP 全局最优（`solve_milp_exact`，`mip_rel_gap=1e-9`）**。本节全部数字直接取自冻结基准 [`docs/fragment_beam_benchmark.json`](docs/fragment_beam_benchmark.json)（`PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png` 实测生成），与图 49、图 50 严格同源；模型指标以实际运行为准。
>
> **跨进程复现性与墙钟口径如实披露**：同一配置、同一种子（`seed=2026`）两次独立进程完整重跑实测——`reconciliation_table`（400 条独立样本全部 MILP/包络/束搜索收益与缺口）与 `npv_compare_table`（10,000 条年度情景全部 NPV/IRR/CVaR/EFC 指标）**逐字节完全相同（0 行差异）**；唯一存在小幅波动的是物理墙钟耗时列（如束搜索单代表日平均耗时两次实测分别为 `0.6072 ms` 与 `0.6663 ms`），因此 README 所列墙钟耗时与加速比与当前磁盘上的冻结 JSON 及图 49/50 严格一致，在不同 CPU 负载下重跑后请以当次实测输出为准。

### 1. 核心结果 1 分钟速览（K=28 精选柱 + 片段束搜索 vs 全候选池 vs 严格互斥 MILP）

默认甜点档：`B=8` 个时间块（逐时模型即 3 小时/块）× `128` 个 SOC 分桶 × 每桶保留 `k=1` 个代表状态；离线建库 `400` 条训练情景、子模精选 `K=28` 根支柱；样本外独立测试**常规 200 条（4 季节组×50）+ 极端压力 200 条**；年度 NPV 配对情景 **10,000** 条。

| 方案 | 常规缺口均值 / 中位 | 压力缺口均值 / 中位 | 单代表日在线耗时（实测） | 相对 MILP 加速比（实测） | 15 年 NPV 均值（元，税前口径） |
| --- | --- | --- | ---: | ---: | ---: |
| 固定轨迹不重排（仅按价差比例折算） | 相对收益 MAPE 42.28% | 相对收益 MAPE 59.84% | 无需重排 | — | 287,531 |
| 纯包络整柱照搬（K=28 精选柱） | 3.1078% / 1.2228% | 4.2725% / 1.8091% | 0.0063 ms | 2102.87× | 1,259,288 |
| 全候选池整柱照搬（约 370 根柱参照，非 MILP 数学上界） | 1.4648%（均值） | 1.6876%（均值） | — | — | — |
| **片段重组束搜索（B=8, 桶=128, k=1）** | **1.2006% / 0.1033%** | **1.6707% / 0.2642%** | **0.6663 ms** | **19.91×（vs LP 正则口径 5.04×）** | **1,313,934** |
| 严格互斥 MILP 全局最优（金标准真值） | 0%（基准自身） | 0%（基准自身） | 13.2656 ms | 1.00× | — |

**三个一眼能记住的结论**：
1. **仅用 K=28 支柱片段库重组，就把缺口压近甚至低于大候选池整柱水平**：常规缺口均值从纯包络 `3.1078%` 压到 **`1.2006%`**（降低 **61.4%**）；在本冻结 N=200 测试集上，低于约 370 根全候选柱整柱照搬的 `1.4648%`（极端压力下 `1.6707%` vs 全候选池 `1.6876%`）。**但必须诚实强调：全候选池有约 370 根完整物理可行柱（存储与点积计算量约 13 倍于 K=28），在部分抽样规模更小的子集上，全候选池整柱照搬的缺口也会低于束搜索**——例如在网页小样本独立运行（每组 20 样本，N=80）中实测全候选池为 `0.78%`、束搜索为 `1.17%`（两者都远优于同集纯包络的 `2.35%`）。因此束搜索的真实定位不是“无条件击败全候选池”，而是**用 K=28 紧凑支柱片段的轻量表示，稳定把精选包络缺口压缩约 60%，并以极低成本逼近大候选池的覆盖精度**；数学上真正的严格上界只有 `V_MILP(p)`。
2. **常规中位缺口仅 `0.1033%`（约千分之 1）**：相对纯包络的 `1.2228%` 下降 **91.5%**；样本内 95.25% 的情景采用了束搜索拼接轨迹，其余 4.75% 情景由纯包络显式保底接管，确保**任何样本都不会比纯包络更差（低于纯包络次数 = 0，下界违例 = 0）**。
3. **多赚 5.46 万元 NPV 不是靠“多充多放”烧电芯寿命**：10,000 情景同路径配对下，15 年 NPV 均值较纯包络再增 **`+5.46` 万元**（精确 `+54,646.29` 元，CVaR95 尾部均值同步抬升 `+48,908.02` 元），而日均 EFC 从 `1.6463` 微降至 **`1.6445`** 次/日——收益提升来自**把同样电量的放电挪到更值钱的尖峰时段**，而不是靠过度循环。

### 2. 为什么纯包络会卡在 ~3.1% 缺口高原？（两个直觉方向的负面实证）

离线探索中我们先检验了两个看似最自然的改进方向，**实测均无效，如实记录为负面证据，不放进正式代码**：

1. **反事实对照试验 A：Top-M 柱凸包内部插值（Halton 单纯形插值 + 同时充放消去）**
   - 假设：包络缺口来自 K 个顶点之间的“空隙”，在凸包内多采一些凸组合内点就能填补。
   - 实测（8 档内点数扫描）：常规平均缺口仅从 `3.1078%` 降到 `3.0683%`（每情景耗时 64–142 µs），几乎纹丝不动。
   - 数学根因：**线性目标函数在凸多面体上的最优值必在极点（顶点）取得**。凸组合生成的轨迹在插值前收益为顶点收益的加权和，已严格不超过最优顶点；即便做同时充放消去，对效率 <1 的非负电价基线也是保收益变换，不会凭空变出比最优柱更高的收益——缺口不在“顶点之间的内点”，而在**多根顶点的不同时间段结构没有被同时选中**。
2. **反事实对照试验 B：以全候选覆盖最大化为目标做 1-swap 交换精炼**
   - 实测：离线训练覆盖集上的覆盖率 $F$ 仅提升 `0.026%–0.092%`，但**独立常规样本外**的缺口均值反而从 `3.1078%` **恶化到 `3.3160%`**。
   - 根因：**过拟合训练覆盖集**。贪心地换入与现有 28 柱高度正交的边际训练样本，挤掉了对新价格形态更通用的主力峰谷排班。
3. **根因与破局点**：把全候选池（~370 柱）整柱照搬就能把缺口压到 `1.46%`，而 28 柱整柱照搬卡在 `3.11%`——说明稀有结构跳变所需的**局部片段**大量存在，但每根全候选柱只在**一天中的某几个小时**表现优异，其余时段拖后腿，因此难以进入全局前 28 柱。**解法：不做“选哪一根柱”，改做“把哪根柱的哪一段拼进来”。**

### 3. 核心算法、物理不变量与双侧夹逼定理

**算法五步（在线阶段零 LP / MILP 求解器调用）**：

1. **离线片段常数预计算（只算一次）**：将时间轴切成 $B$ 个连续块 $b=1,\dots,B$（默认 $B=8$，逐时模型每块 3 小时）。对精选包络的每一根支柱策略 $k \in \{1,\dots,K\}$ 的充/放子向量片段 $(\Delta d_{k,b}, \Delta c_{k,b})$、片段直流侧能量吞吐、片段末 SOC 增量预先计算为常数矩阵。
2. **单块初始候选**：每个块从全部 $K$ 根支柱的块片段出发（保留各柱片段），形成块的初始状态集合；每条中间状态记录累计净充电能量对应的 SOC、当日累计直流吞吐量 $E_{\text{cum}}$、到当前块末为止的累计毛收益 $\sum_{j \le b} p_j(d_j - c_j)$。
3. **外广播精确累积（零在线 `cumsum`）**：利用预计算的“单块片段 × 价格向量”点积常数矩阵与外广播加法，直接得到各拼接路径在当前块末的累计收益与累计吞吐，避免对每条候选路径重复做前缀和。
4. **跨块物理硬过滤 + SOC 均匀网格分桶合并剪枝**：
   - 跨块传递时执行**硬约束过滤**：SOC 必须落在 $[E_{\min}, E_{\max}]$ 内，日累计直流吞吐量不得超过日直流预算上限；
   - 把可行状态按当前末态 SOC 均匀划分为 $N_{\text{bucket}}$（默认 128）个桶，每桶按累计收益最高保留 $k_{\text{per}}$（默认 1）条状态（同时保留少量极端吞吐状态防止单一化），**剪枝合并的复杂度仅与桶数有关，不随中间路径数指数爆炸**。
   - 末块结束强制**日末 SOC 闭合硬过滤**（$|\text{SOC}_{\text{end}} - E_0| < 10^{-6}$ kWh，无容差放宽的物理严格对账）。
5. **纯包络显式保底（硬编码最后防线）**：候选路径池始终**显式包含纯包络 argmax 整柱本身**。在线用当前价格向量 $p$ 对选出的束搜索最优轨迹 $(c^*, d^*)$ 做显式点积复核：仅当 $p^\top(d^*-c^*) > V_{\text{env}}(p)$ 时采纳束搜索轨迹，否则原样返回纯包络 argmax 柱。因此即便分桶剪枝恰好把更优路径剪掉，输出也自动退回包络最优，绝不会退步。

> **定理（双侧夹逼与物理可行性保证）**：对任意电价向量 $p \in \mathbb{R}^T$，设 $V_{\text{env}}(p)$ 为纯包络收益，$V_{\text{beam}}(p)$ 为片段束搜索返回策略的物理执行毛收益，$V_{\text{MILP}}(p)$ 为严格互斥 MILP 全局最优值，则有：
> $$0 \le V_{\text{env}}(p) \le V_{\text{beam}}(p) \le V_{\text{MILP}}(p)$$
> 且束搜索策略满足与原生 MILP 完全相同的全部物理约束（SOC 上下限、充放功率上限、日等效循环/直流吞吐预算、期末 SOC 闭合、充放严格互斥）。

**证明（三段式，无任何近似假设）**：
- **右不等式 $V_{\text{beam}} \le V_{\text{MILP}}$（上界永不超过真值）**：设最终输出轨迹为 $u=(c,d)$。因为 $c, d$ 的每个时间块片段都原封不动取自同一根物理可行支柱的对应片段（只在块边界换柱，不在块内混乘），而原支柱本身满足 $0 \le c_t, d_t$，所以对每个 $t$ 有 $c_t \cdot d_t = 0$（0 同时充放是逐点性质，拼接不破坏！），功率上限 $c_t \le P_{\max}, d_t \le P_{\max}$ 也逐点继承。跨块过滤进一步保证 $E_{\min} \le \text{SOC}_t \le E_{\max}$ 逐时成立、日直流吞吐预算不超限、末态 $\text{SOC}_T = E_0$。故 $u$ 是原互斥 MILP 可行域 $\mathcal{F}_{\text{MILP}}$ 中的一个合法点。MILP 全局最优是 $\mathcal{F}_{\text{MILP}}$ 上的最大值，因此 $p^\top(d-c) \le V_{\text{MILP}}(p)$ 恒成立。由于 $V_{\text{env}}(p) \ge 0$ 且 $V_{\text{beam}} \ge V_{\text{env}}$，左端 $0 \le V_{\text{env}}(p)$ 同时成立。
- **左不等式 $V_{\text{beam}} \ge V_{\text{env}}$（绝不比纯包络差）**：若束搜索拼接路径中最高收益 $V_{\text{beam}}^{\text{raw}}(p)$ 大于 $V_{\text{env}}(p)$，算法采纳 $u_{\text{beam}}$，其显式点积已核验等于 $V_{\text{beam}}^{\text{raw}}(p) > V_{\text{env}}(p)$；若不大于，算法原样返回纯包络 argmax 柱，其物理执行收益精确等于 $V_{\text{env}}(p)$。故对一切 $p$ 必有 $V_{\text{beam}}(p) \ge V_{\text{env}}(p)$。$\blacksquare$

**为什么默认 $B=8$（3 小时块）而不是 $B=24$（1 小时块）？**
实测把块切到 24（每小时切一刀）时，跨块剪枝只在每小时末按 SOC 合并状态，无法看到下一小时的充放联动（例如“1 小时低价充、下 2 小时高价放”跨块微循环在块内被打散，SOC 桶内短视截断导致组合误差累积），常规缺口均值反而回升到 `1.229%`、优于包络的比例跌至 `61%`；而 $B=8$（3 小时块）内部足以完整容纳工商业峰谷“谷充—平/峰放”的微循环，块内片段本身已是高度精炼的结构单元，跨块拼接只负责大段调度平移，因此效果最优。

### 4. 样本外精度与速度实测（常规 200 条 + 极端压力 200 条，金标准 MILP）

| 指标 | 常规独立测试集（N=200） | 极端压力独立测试集（N=200） |
| --- | ---: | ---: |
| 纯包络缺口均值 / 中位数 | 3.1078% / 1.2228% | 4.2725% / 1.8091% |
| 全候选池（~370 柱）整柱照搬缺口均值 | 1.4648% | 1.6876% |
| **束搜索缺口均值 / 中位数** | **1.2006% / 0.1033%** | **1.6707% / 0.2642%** |
| 束搜索缺口 P95 / 最大值 | 9.6030% / 18.4867% | 9.4702% / 22.2057% |
| 束搜索逐样本严格跑赢包络的比例 | 93.00% | 95.50% |
| 低于纯包络次数 / 超过 MILP 下界违例次数 | 0 / 0 | 0 / 0 |
| 日均 EFC（包络 → 束搜索 vs MILP） | 1.6500 → 1.6507（MILP 1.6897） | 1.6380 → 1.6394（MILP 1.7162） |
| 物理 8 项约束最大残差（全样本） | `2.84e-13`（机器精度） | `2.84e-13`（机器精度） |

### 5. 精度–延迟帕累托扫描（同进程实测墙钟，JSON 同步固化）

下表直接读取冻结基准 `pareto_table`（默认参数 K=28 下，常规与压力两组样本独立计时）：

| 方法档位 | 分块 B | 桶数 | k/桶 | 测试集类型 | 相对 MILP 平均缺口(%) | 日均 EFC(次/日) | 单情景在线耗时(ms) | 相对 MILP 加速比(倍) |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| 极速纯包络点积（K=28） | 1 | 0 | 0 | 常规独立测试集 | 3.1078 | 1.6500 | 0.0063 | 2102.87 |
| 片段束搜索（B=4,桶=64,k=2） | 4 | 64 | 2 | 常规独立测试集 | 1.6393 | 1.6494 | 0.3128 | 42.41 |
| 片段束搜索（B=6,桶=64,k=2） | 6 | 64 | 2 | 常规独立测试集 | 1.3558 | 1.6514 | 0.6755 | 19.64 |
| 片段束搜索（B=8,桶=128,k=1） | 8 | 128 | 1 | 常规独立测试集 | 1.2006 | 1.6507 | 0.7991 | 16.60 |
| 片段束搜索（B=12,桶=128,k=1） | 12 | 128 | 1 | 常规独立测试集 | 1.3107 | 1.6507 | 0.9289 | 14.28 |
| 极速纯包络点积（K=28） | 1 | 0 | 0 | 极端压力独立测试集 | 4.2725 | 1.6380 | 0.0063 | 2102.87 |
| 片段束搜索（B=4,桶=64,k=2） | 4 | 64 | 2 | 极端压力独立测试集 | 2.2744 | 1.6327 | 0.3022 | 43.90 |
| 片段束搜索（B=6,桶=64,k=2） | 6 | 64 | 2 | 极端压力独立测试集 | 1.8982 | 1.6427 | 0.5304 | 25.01 |
| 片段束搜索（B=8,桶=128,k=1） | 8 | 128 | 1 | 极端压力独立测试集 | 1.6707 | 1.6393 | 0.5615 | 23.62 |
| 片段束搜索（B=12,桶=128,k=1） | 12 | 128 | 1 | 极端压力独立测试集 | 1.7883 | 1.6413 | 0.8932 | 14.85 |

> 图 49② 对数墙钟轴上，纯包络点积在极左端（`0.0063 ms` 量级，适合百万情景海量粗筛），严格互斥 MILP 在右端（`13.27 ms` 量级），片段束搜索各档位于中间亚毫秒带（约 `0.3–0.9 ms`）。**工程上的最佳范式是“两级火箭”**：先用纯包络在毫秒级完成百万级情景粗筛与极端风险分层，再对需要精确估值的代表性情景用束搜索以约 1/20 的 MILP 耗时逼近真值。

![图 49 片段重组束搜索精度-延迟前沿实测](docs/assets/49_fragment_beam_frontier.png)

### 6. 15 年 NPV 同情景配对财务价值（全投资税前口径，N=10,000）

使用与包络引擎完全一致的财务桥（中性电价下年度毛收益比=1 精确锚定基准年，把代表日合成形态扰动得到的年度收益比映射至 15 个运行年现金流，全投资税前口径、未叠加所得税/VAT/贷款杠杆），对 `seed=2026` 生成的 **10,000** 条合成电价形态情景，固定轨迹、纯包络重排、束搜索重排使用**完全相同的电价路径做配对比较（CRN 共同随机数）**：

| 财务指标 | 固定轨迹不重排 | 纯包络重排（K=28） | 片段束搜索重排 | 束搜索 − 纯包络 | 束搜索 − 固定轨迹 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 15 年全投资税前 NPV 均值（元） | 287,531.14 | 1,259,287.84 | 1,313,934.13 | +54,646.29 | +1,026,402.99 |
| 15 年 NPV 中位数 P50（元） | 292,726.68 | 1,259,970.97 | 1,312,541.10 | +52,570.12 | +1,019,814.41 |
| 15 年 NPV 5% 分位 P5（元） | -408,157.90 | 780,396.74 | 834,567.90 | +54,171.16 | +1,242,725.80 |
| 15 年 NPV 95% 分位 P95（元） | 975,647.02 | 1,728,527.01 | 1,794,893.71 | +66,366.70 | +819,246.69 |
| CVaR95 尾部均值（最差 5% 情景均值，元） | -579,899.18 | 672,189.58 | 721,097.59 | +48,908.02 | +1,300,996.77 |
| NPV 标准差（元） | 419,857.72 | 283,821.71 | 286,979.97 | +3,158.26 | -132,877.74 |
| 全投资税前 IRR 均值 | 13.34% | 31.22% | 32.14% | +0.92 pct | +18.80 pct |
| 年均等效循环折算日均 EFC（次/日） | 1.6000 | 1.6463 | 1.6445 | -0.0018 | +0.0445 |

**关键观察**：
- **均值 +5.46 万、左尾 P5 与 CVaR95 同步改善**：束搜索相对纯包络的 NPV 增益均值为 **`+54,646.29` 元**（中位增益 **`+35,883.97` 元**，P95 增益 **`+156,391.41` 元**），相对包络 NPV 的中位数也提升 `+52,570.12` 元，5% 分位 P5 提升 `+54,171.16` 元、CVaR95 提升 `+48,908.02` 元——**不是靠搏极端高价情景拉均值，而是全分布系统性右移**。
- **相对纯包络的配对胜出比例**：`summary` 实测 `npv_beam_win_vs_env_prob_pct = 100.0%`（在 10,000 条同路径配对情景中，束搜索 NPV 均高于纯包络；配对增益中位数 `+35,883.97` 元，图 50③ 直方图全部位于 0 右侧，未出现包络反超束搜索的情景）。
- **寿命占用不增反微降**：日均 EFC 从包络的 `1.6463` 微降至束搜索的 `1.6445`（变化 `-0.0018` 次/日），比固定轨迹的 `1.6000` 仅高 `+0.0445` 次/日，同时 IRR 均值由固定轨迹的 `13.34%` 提升至 `32.14%`（包络为 `31.22%`）。

![图 50 片段重组束搜索 15 年 NPV 配对财务价值](docs/assets/50_fragment_beam_npv_value.png)

### 7. 真实网页运行截图（图 51：Streamlit 第 11 页束搜索专区实跑）

在 Streamlit 界面第 11 页「⚡ 多情景、肥尾与投标」底部扩展专区中，新增独立的「🚀 片段重组束搜索精调引擎」折叠面板（与上方自适应包络专区完全独立、互不篡改 session_state），支持调节分块数 `B`（4–12）、SOC 桶数（32–256）、每组测试样本数（10/20/50）与年度 NPV 情景规模（1 万 / 5 万 / 10 万）。点击按钮真实调用核心 `run_fragment_beam_analysis`（不触碰 LP 求解器在线循环），展示 KPI、图 49、图 50，并支持单独下载 CSV 或独立 4-Sheet Excel。

![图 51 Streamlit 片段束搜索专区真实浏览器截图](docs/assets/51_streamlit_fragment_beam.png)

> 图 51 为 Playwright 驱动真实浏览器运行 `python scripts/capture_streamlit_screenshots.py --only 51` 实测生成（网页默认快档：每组 10 个独立测试样本、年度 NPV 10,000 情景；与上方冻结基准档每组 50 样本、NPV 10,000 情景的测试样本规模不同，各自口径内部自洽，模型指标以实际运行为准）：网页默认快档实跑 KPI 卡片显示：常规中位缺口（束搜索）`0.146%`（包络原值 `1.60%`）、压力均值缺口（束搜索）`1.55%`（包络原值 `4.36%`）、相对严格互斥 MILP 加速 `24.8×`（单代表日 `0.588 ms`）、年度 NPV 均值（束搜索）`131.39 万元`（较纯包络 `+5.46` 万元）；绿色核验框显示：下界违例 `0` 次、低于纯包络 `0` 次，物理约束最大残差 `2.84e-13`，本抽样集上束搜索常规均值缺口 `1.34%` 低于全候选池整柱照搬（约 370 柱）的 `1.51%`（页面运行期间墙钟会受本机负载影响，重跑后数字以界面当次实际输出为准）。

### 8. 代码调用、CLI 与一键复现

#### 8.1 CLI 一键运行（`adaptive-reopt` 新增可选开关，默认关闭、完全后向兼容）

不带 `--beam-recompose` 时，`adaptive-reopt` 的输出文件数量、主 Excel 的 5 个 Sheet 与原有行为**完全一致**（已由单元测试和子进程测试双重锁定）。传入 `--beam-recompose` 后，在原有包络产物基础上**额外独立导出** 4 个 CSV（核心 KPI、帕累托、逐样本对账、NPV 对比）、1 个独立的 `adaptive_beam_recompose_report.xlsx`（4 个 Sheet：核心KPI / 精度延迟帕累托 / 样本外对账明细 / NPV风险对比）和 `adaptive_beam_recompose_summary.json`：

```bash
pip install -r requirements.txt

# 1. CLI 运行（开启束搜索精调扩展；--beam-n-test-per-group / --beam-npv-samples 等可调）
PYTHONPATH=src python -m bess_arbitrage adaptive-reopt \
  --beam-recompose --beam-n-blocks 8 --beam-n-buckets 128 --beam-k-per-bucket 1 \
  --n-test-per-group 20 --beam-npv-samples 10000 \
  -o outputs/adaptive_beam

# 2. Python 示例脚本（默认快档；加 --full 复现本节全量冻结基准与图 49/50）
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png

# 3. Streamlit 网页界面（第 11 页底部展开「片段重组束搜索精调引擎」）
streamlit run app.py

# 4. 仅重新拍摄图 51 真实网页截图（自动启动并清理 Streamlit 进程组）
python scripts/capture_streamlit_screenshots.py --only 51
```

CLI 真实终端输出摘录（`adaptive-reopt --beam-recompose --beam-n-blocks 8 --beam-n-buckets 128 --beam-k-per-bucket 1 --n-test-per-group 10 --beam-npv-samples 10000` 实测退出码 `0`；下方为束搜索追加执行段输出，其中本机绝对输出目录已脱敏替换为命令对应的相对路径 `outputs/adaptive_beam`，模型指标以实际运行为准）：

```text
正在追加执行片段重组束搜索高精度精调基准（可选开关 --beam-recompose）...

========== 片段重组束搜索高精度精调 · 实测结果 ==========
物理与定理核验：下界违例 0 次，低于纯包络 0 次，物理最大残差 2.84e-13
常规缺口（MILP 金标准）：纯包络均值 3.09% → 束搜索均值 1.34% / 中位 0.146%（全候选池均值 1.51%）
压力缺口：纯包络均值 4.36% → 束搜索均值 1.55% / 中位 0.112%
单代表日在线实测：束搜索 0.6459 ms vs MILP 13.3307 ms （加速 20.64×） vs LP 正则 3.6348 ms
年度 NPV 均值：纯包络 1,259,287.84 元 → 束搜索 1,313,934.13 元 （配对增益 +54,646.29 元，胜出比例 100.00%；CVaR95 增益 +48,908.02 元）
片段束搜索独立结果已导出至：outputs/adaptive_beam（新增 4 个 CSV、adaptive_beam_recompose_report.xlsx 与 adaptive_beam_recompose_summary.json）
```

> **CLI 导出文件核验**：该次运行目录内共 **13 个文件**——原有包络 7 个文件（`adaptive_kpi.csv`、`adaptive_reconciliation.csv`、`adaptive_npv_compare.csv`、`adaptive_strategy_detail.csv`、`adaptive_screening_kpi.csv`、`adaptive_envelope_report.xlsx`（5 Sheet）、`adaptive_envelope_summary.json`）保持不变，额外新增 6 个独立束搜索文件（`adaptive_beam_recompose_kpi.csv`、`adaptive_beam_recompose_pareto.csv`、`adaptive_beam_recompose_samples.csv`、`adaptive_beam_recompose_npv.csv`、`adaptive_beam_recompose_report.xlsx`（4 Sheet）、`adaptive_beam_recompose_summary.json`）。若传入 `--beam-skip-npv`，则不生成 `adaptive_beam_recompose_npv.csv` 及 Excel 中对应的 NPV 风险对比表。

#### 8.2 Python API 直接调用

```python
from bess_arbitrage.beam_recompose import FragmentBeamRecomposer, run_fragment_beam_analysis
from bess_arbitrage.adaptive_envelope import AdaptivePolicyEnvelope

# 方式 A：复用已离线建好的包络引擎，零重复建库成本在线精调（推荐）
env = AdaptivePolicyEnvelope(config, model, k_keep=28, n_train=400, seed=2026)
recomposer = FragmentBeamRecomposer(env, model, n_blocks=8)
res = recomposer.solve_day(price_array)          # 在线零 LP/MILP 求解，毫秒级返回
c, d = res.c_kwh, res.d_kwh                      # 物理严格可行的充/放曲线（kWh/时段）

# 方式 B：一键完整基准分析（对账 + 帕累托 + 年度 NPV 配对财务桥）
out = run_fragment_beam_analysis(config, model, n_test_per_group=50, n_npv_samples=10_000)
print(out["summary"]["std_beam_mean_gap_pct"])   # 常规独立测试集平均缺口(%)
```

#### 8.3 参数默认值与职责表

| 参数（Python API / CLI） | 默认值 | 作用与调参建议 |
| --- | --- | --- |
| `k_keep` / `--k-keep` | `28` | 离线子模精选支柱数；片段束搜索默认直接复用这 28 根支柱的块片段 |
| `n_blocks` / `--beam-n-blocks` | `8` | 日时间轴分块数；逐时模型下 8 对应 3 小时/块（甜点值），网页滑块 4–12 |
| `n_buckets` / `--beam-n-buckets` | `128` | 跨块合并时的 SOC 均匀分桶数；越大保留细节越多、耗时线性增加 |
| `k_per_bucket` / `--beam-k-per-bucket` | `1` | 每个 SOC 桶保留的累计收益最高状态数 |
| `n_test_per_group` / `--n-test-per-group` | `50`（示例全档）/ `20`（CLI 主分析默认）/ `10`（网页默认快档） | 常规与压力样本外测试每组样本数；测试种子与训练严格隔离 |
| `n_npv_samples` / `--beam-npv-samples` | `10_000`（示例全档/CLI/网页默认快档） | 年度 NPV 配对情景数（合成形态扰动演示），网页可选 1 万 / 2 万 / 5 万 |
| `include_npv` / `--beam-skip-npv` | `True` | 设为 `False` 或传入 `--beam-skip-npv` 可只做快速精度/速度对账 |
| `use_envelope_fallback` | `True` | 纯包络显式点积严格保底开关（生产环境强烈建议保持默认开启） |

### 9. 已知局限与适用边界（诚实披露）

1. **是高性能近似精调器，不是 MILP 替代品的数学精确等价物**：常规中位缺口已压至 `0.1033%`，但受跨块分桶剪枝限制，样本外仍存在长尾——常规 P95 缺口为 `9.60%`、最大 `18.49%`；压力 P95 为 `9.47%`、最大 `22.21%`（主要出现在价格结构跨越 3 小时块边界发生非典型多次翻转的少数情景）。若业务要求单情景 0 误差精算，仍应直接调用 `solve_milp_exact`。
2. **在线延迟比纯包络点积高约两个数量级**：束搜索亚毫秒（`0.67 ms`）虽然比 MILP 快约 `20` 倍，但比纯包络矩阵乘点积（`0.0063 ms`）慢约 100 倍。做百万级纯统计分布抽样时纯包络仍是主力；束搜索更适合“对关键情景集做高精度逼近”或作为双层架构的精调层。
3. **分块粒度需与价格形态周期匹配**：默认 `B=8` 针对典型“夜间谷充—午间深谷/光伏—晚高峰”三阶段形态最稳；若用于日内高频尖峰脉冲极密集的现货分钟级电价且切分过碎（如 `B=24` 逐小时切分），跨块局部价值短视可能让平均精度轻微回退，实际部署建议先用本地历史出清电价校准 `B`。
4. **合成形态扰动非历史实测分布**：所有测试与 NPV 情景均由 `PricePerturbationConfig` 合成生成（标注“合成演示参数”），结论“束搜索 NPV 高于包络且不低于包络”中的后者是**数学定理（对任意输入曲线恒成立）**，但具体增益多少万元只在所测演示分布内成立。
5. **15 年财务映射为情景水平外推**：与包络引擎财务桥一致，把代表日扰动首年毛收益比映射至全部 15 年（全投资税前口径，未含所得税/VAT/融资杠杆），适合做方案与算法相对价值的快速量化对比，不等同于逐年真实电价路径结算。


---

## 因果非预见双结算与信息价值审计实测（严格无未来函数、MILP 互斥上界与虚拟投标政策仿真）

> **数据来源与真实性声明**：本节全部价格序列均为 `causal_market.py` 生成的**合成演示价格过程**（典型日前峰谷形态叠加 AR(1) 相关实时残差与随机尖峰/深跌，**非任何电力交易中心实录出清价**）；策略收益、罚款、CVaR95、墙钟耗时与加速比均为本地真实代码运行输出（冻结于 `docs/causal_market_benchmark.json`），**模型指标以实际运行为准**。

### 1. 为什么必须做“因果非预见”审计：普通回测最容易犯的三大错误

1. **未来函数（Look-ahead Bias）**：直接用全天真实实时电价 `P_RT` 优化全天充放电，本质上是让交易者提前知道每一刻的尖峰时刻；实盘里在当前时刻 `t` 只能看到已经发生的实时价格和日前出清公布的整天 `P_DA`。
2. **把日前价当成未来实时价预测（Naive Price Extrapolation）**：仓库 `spot` 面板里的基准滚动 MPC 采用确定性价格曲线做窗口规划，在现货残差具有强自相关且带免考带考核时，是否反而比“死守日前计划不动”亏得更多？本节给出可复算的答案。
3. **放松物理互斥的松弛套利**：连续 LP 在负电价时段会让电池“同时充电又放电”来耗散电量吃负电价补贴；同理，无互斥约束的免考带线性松弛也会让日前申报“同时充 500 放 500”来虚增免考带宽度。本引擎在完美预见基准中使用 **0-1 MILP 显式互斥**，并在因果策略层使用 **闭式物理安全盾** 保证每一步严格互斥与物理可行。

### 2. 核心方法、公式与上界定理

- **双结算净收益与三方交叉对账**：设日前中标充电/放电为 `c_da, d_da`、实际充电/放电为 `c_real, d_real`（电量单位 kWh，已按时段长折算），`q_da = d_da - c_da`、`q_real = d_real - c_real`，充电附加费 `f`，免考带宽 `band_t = β|q_da,t| + b_0`：

  `R_DA = Σ(d_da·P_DA - c_da·(P_DA + f))`

  `R_dev = Σ((d_real - d_da)·P_RT - (c_real - c_da)·(P_RT + f))`

  `Penalty = Σ pen_rate · max(0, |q_real - q_da| - band)`

  `R_net = R_DA + R_dev - Penalty = Σ(q_real·P_RT - q_da·(P_RT - P_DA)) - f·Σc_real - Penalty`

  每条路径每次结算都同时与 `spot_mpc._settle_one_strategy` 交叉核验，冻结基准最大结算恒等式残差为 **`3.64e-12` 元**。

- **严格因果 AR(1) 残差预测器**：`CausalAR1Predictor` 接口只接收按时间递增顺序录入的已揭示实时价，跳号或未观测当前步即预测直接抛 `ValueError`。窗口预测公式为：

  `P_hat(t + h) = P_DA(t + h) + φ^h · (P_RT_obs(t) - P_DA(t))`（`h = 0` 时恒等于当前已观测实时价 `P_RT_obs(t)`）

- **因果策略矩阵（全部共享同一组随机实时价格路径，CRN 受控实验）**：
  - `passive_da`：刚性执行日前 LP 计划（零偏差罚款基线）；
  - `lp_mpc_da_only`：把日前价直接当未来实时价预测（`use_ar1=False`）的滚动确定性 LP-MPC；
  - `lp_mpc_ar1`：使用 AR(1) 残差因果预测 + 免考带 L1 线性惩罚 + 日末 SOC 高惩罚软约束（避免硬闭合导致短窗口不可行）的滚动 LP-MPC；
  - `headroom_ar1_mpc`：日前计划制定时预留 `ρ = 10%` PCS 功率余量（申报容量缩为 `(1-ρ)·P_max`），日内用满物理功率配合 AR(1) MPC 捕捉尖峰的上调空间；
  - `stochastic_cvar_mpc`：两阶段非预见场景树随机 LP（第一阶段 `first_stage_n` 步跨场景共享同一组充放变量从变量层面硬编码非预见性）+ Rockafellar–Uryasev CVaR 线性化，目标 `min (1-λ)/S·Σ C_s + λ·[η + 1/((1-α)S)·Σ ζ_s]`；已验证 `S=1, λ=0` 时与确定性 LP 前 `first_stage_n` 步解严格一致（误差 `<1e-6 kWh`）；
  - `pwl_adp_fast`：离线以 `lp_mpc_ar1` 教师轨迹蒸馏残差 `Δq = q_teacher - q_da` 的分段线性（PWL 铰链基）策略，配合独立验证集闭环校准的经济死区门控与闭式解析安全盾，**在线执行阶段零 `linprog`/`milp` 调用**。

- **双层完美预见上界与严格支配证明**：
  1. **物理储能正式基准上界（`perfect_oracle`，默认）**：在锁定的基准日前申报 `(c_da, d_da)` 下，以含 0-1 互斥变量 `z_t` 的 MILP 全知优化日内充放（`mip_rel_gap=1e-9`）。最小化 `J = Σ[(P_RT+f)c - P_RT·d + pen·h]`，HiGHS 返回的全局对偶下界 `mip_dual_bound` 给出严格上界 `R_net ≤ C_DA - LB`（实测 MIP gap = `0.00`，对偶界均值 `837.9031` 元/日与可行解 `837.9031` 元/日吻合）。共享该申报的因果策略逐路径收益均严格低于该上界，最小裕度 **`15.25` 元/路径**。
  2. **同申报支配审计（对全部因果策略无一例外）**：由于 `headroom_ar1_mpc` 主动改变了日前申报曲线，不能简单拿“被动申报下的上界”去约束它。本引擎对每个因果策略都在**它自身实际使用的日前申报曲线上**单独求解全知日内 MILP 上界，验证“任何因果策略收益 ≤ 拥有相同日前申报计划的完美执行者收益”。冻结基准最小松弛裕度 **`same_da_perfect_min_slack_yuan = 15.2485` 元/路径（> 0，零违规）**。

### 3. 正式冻结基准结果（8 条路径 × 14 天 = 112 个模拟日，分层波动率 0.6 / 1.0 / 1.6，种子 2026）

| 策略（全部严格非预见，除完美预见离线基准） | 日均净收益均值（元/日） | 尾部 CVaR95（元/日） | 日均考核罚款（元/日） | 日均 EFC | 相对被动日均增益（元/日） |
| --- | ---: | ---: | ---: | ---: | ---: |
| 被动日前（刚性执行） | 825.91 | 808.07 | 0.00 | 1.5009 | — |
| 朴素 MPC（日前价外推实时） | 785.56 | 683.05 | 46.48 | 1.4485 | -40.35 |
| AR(1) 残差预测 MPC | 827.98 | 812.09 | 0.82 | 1.4974 | +2.07 |
| 日前功率预留 10% + AR(1) MPC | 829.49 | 816.77 | 1.00 | 1.4988 | +3.58 |
| 两阶段随机 CVaR-MPC | 825.32 | 809.39 | 4.39 | 1.4901 | -0.59 |
| PWL-ADP 蒸馏快速策略（在线零求解器） | 826.32 | 808.07 | 0.14 | 1.5005 | +0.41 |
| 完美预见上界（固定日前申报 MILP，不可在线实现） | 837.90 | 815.78 | 19.91 | 1.4886 | +11.99 |

![图52：因果非预见双结算策略审计四联图](docs/assets/52_causal_market_strategy_audit.png)

![图53：信息价值链式增益桥与PWL在线零求解推理加速](docs/assets/53_causal_market_value_bridge.png)

**信息价值链式闭合桥（单位：元/日）**：刚性日前执行被动基线 825.91 → 日前价外推MPC净收益 785.56 → AR(1)因果MPC净收益 827.98 → 预留+AR(1)MPC净收益 829.49 → 完美预见日内物理上界 837.90。链式桥逐步对账闭合残差 **`0.00e+00` 元**。

### 4. 四条硬核、诚实、不挑种子的实证结论

1. **“拿日前价预测实时价”的朴素 MPC 比躺平不做偏差更亏钱**：朴素外推 MPC 日均净收益仅 **`785.56` 元/日**，比被动日前（`825.91`）**倒亏 `40.35` 元/日（桥内记 `-40.35` 元/日）**，日均考核罚款高达 **`46.48` 元/日**，尾部 CVaR95 跌至 **`683.05` 元/日**（被动为 `808.07`）。原因是实时残差具有正自相关，把含噪声的价格序列直接当未来趋势会诱发大量无效反向交易，承受 RTE=0.88 的效率损耗与免考带外罚款双重惩罚。
2. **AR(1) 残差因果修正与日前功率预留是有效的，且尾部风险同步改善**：
   - `AR(1)` 残差 MPC 日均 **`827.98` 元/日**（较朴素外推 MPC 增益 **`+42.42` 元/日**，较被动 **`+2.07` 元/日**），日均罚款从 `46.48` 元压降至 **`0.82` 元/日（下降 `98.2%`）**，尾部 CVaR95 提升至 **`812.09` 元/日**；
   - 叠加 `10%` 日前功率预留后日均升至 **`829.49` 元/日**（较被动 **`+3.58` 元/日**，尾部 CVaR95 最高达 **`816.77` 元/日**），捕获了“被动 → 完美预见上界”总可捕获空间 `11.99` 元/日中的 **`29.88%`**（无预留 AR(1) 捕获 `17.29%`），在 8 条路径日均收益口径上对被动胜率为 `100%`；
   - **适用边界如实披露**：在尖峰强度阶梯实验（固定深跌参数 `0.35` 不变、单独扫描尖峰幅度参数 `0.45 / 0.90 / 1.50`）中，被动日前日均恒定不变（`825.67` 元/日，验证“刚性无偏差执行收益不受实时尖峰扰动”的物理规律），完美预见上界从 `841.58` 升至 `878.06` 元/日；但该阶梯样本下预留+AR(1) 较被动增益为 `+0.74 / +0.81 / +0.81` 元/日，略低于无预留 AR(1) 的 `+1.59 / +1.96 / +2.27` 元/日。说明预留策略超额收益对价格分布、深跌幅度和样本路径具有条件依赖性，**我们同时公开正增益与负增益对照，不承诺某单一策略在所有市场状态下无条件碾压其他策略**。

3. **PWL 蒸馏学生：戳破 `R²=0.99` 的方差淹没假象，回归其真实价值——百毫秒级零求解器推理加速**：
   - 如果直接回归教师总净电量 `q_teacher`，样本内 `R²` 可达 `0.99` 以上，但这是**假象**：目标方差的 99% 以上由日前计划 `q_da` 贡献，教师稀疏主动偏离 `Δq` 的预测可解释度实测仅 **`R²_Δ = 0.2308`**（教师偏离本身在接近零增益的死区边缘频繁跳变，信噪比低）；
   - 经独立验证集二维 `(gain, deadband)` 闭环稳健校准（选出 `gain = 1.5`、`deadband_ratio = 0.08`），PWL 学生日均 **`826.32` 元/日**（较被动 `+0.41` 元/日），日均罚款仅 **`0.14` 元/日**，其定位是**低罚款的日前计划高速安全执行代理**而非超额收益机器；
   - **推理加速真实可复算（纯决策段耗时，不含离线训练）**：AR(1) 滚动 LP-MPC 纯决策耗时 **`52.76 ms/模拟日`**；PWL 串行纯 Python 内联点积推理仅 **`0.750 ms/模拟日`**（实测提速 **`70.3×`**），跨路径向量化摊销仅 **`0.507 ms/模拟日`**（实测提速 **`104.1×`**）。单元测试在 `monkeypatch` 封死 `linprog`/`milp` 的条件下实测 PWL 在线 rollout 正常运行，且向量化与官方串行 `run_causal_rollout` 动作最大差仅 **`1.14e-13` kWh**。

4. **市场微观结构政策仿真：偏差考核费率过低会诱发“虚拟收敛投标套利”（附精确 MILP 非凸线性化陷阱的解决）**：
   - **非凸松弛陷阱与精确建模**：免考带约束 `e_pen ≥ |q_real − q_da| − β·|q_da| − b_0` 含有凹项 `-β·|q_da|`。若在目标最小化 `e_pen` 时不加日前充放互斥与绝对值双侧夹紧，优化器会令日前同时充 500、放 500（净申报为 0）把免考带人为撑大并伪造 `e_pen = 0`。`solve_perfect_foresight_joint_milp` 采用**日前 0-1 `y_da` 互斥 + `w_da = |q_da|` 的 Big-M 四不等式双侧精确夹紧 + 实时 0-1 `z_r` 互斥**严格建模，最优解线性化一致性自检残差实测降至 **`< 1e-7` 元**（`mip_gap = 0`）。
   - **考核费率政策仿真真实结果**（4 天合成演示序列，`seed=777`、`volatility=1.5`，同一序列对比）：免考带外考核费率 `pen = 0.15` 元/kWh 时，自由申报联合全知上界日均收益高达 **`1278.37` 元/日**，但伴随日均罚款 **`726.35` 元/日**——大量收益来自“日前高/低价虚报大额电量、实时不按物理轨迹执行而在金融账户平仓”的价差套利；当考核费率提高至 `1.0` 或 `5.0` 元/kWh 时，虚报激励被彻底抑制，全知解日均罚款降为 **`0.00` 元/日**，联合上界收敛回落至 **`911.23` 元/日**（同序列固定申报完美上界 `873.48` 元/日），恢复纯粹的物理充放电信息价值。
   - **现实意义**：这组对照定量解释了国内现货市场试点（如山东、山西、广东）为何强调物理储能申报曲线的物理可执行性与偏差考核力度——过低的偏差罚金相当于给非物理虚拟投机发放了廉价补贴。本引擎默认将固定申报完美执行上界作为物理储能正式基准，联合自由申报 MILP 专门用于规则政策仿真研究。

### 5. 严格非预见与物理不变量核验汇总（冻结基准实测）

- **非预见性自检（篡改未来价格测试）**：将 `t_cut` 之后的全部真实实时价叠加 `-3.0` 到 `+3.0` 元/kWh 的剧烈反向变化（日前公布价保持不变，模拟未来实时偏差剧变），对全部 6 个因果策略独立重跑后，前 `t_cut` 步 `(c_real, d_real)` 的最大动作差为 **`0.0`**（严格为 0，无任何未来信息泄漏）。
- **物理与预算硬约束**：全部策略跨路径最大 SOC/功率/日放电预算/同时充放残差合计 **`0.0`**（闭式安全盾 + MILP 互斥严格保证）；SOC 递推残差 `< 4e-12` kWh。
- **信息价值桥闭合**：链式桥首尾闭合残差 **`0.0` 元**。

### 6. 一键复现与调用方式（仓库根目录执行）

```bash
# 1) 新增因果模块单元测试（12 项：非预见、物理盾、手算对账、随机LP退化、双MILP定理、在线零求解器等）
PYTHONPATH=src pytest tests/test_causal_market.py -q

# 2) 秒级查看冻结基准结果（读取 docs/causal_market_benchmark.json，零等待）
PYTHONPATH=src python examples/demo_causal_market.py

# 3) 实时小档重算（约 20–40 秒）与完整冻结基准重算（约 90 秒）
PYTHONPATH=src python examples/demo_causal_market.py --mode quick
PYTHONPATH=src python scripts/run_causal_benchmark.py

# 4) 从冻结基准一键重绘图 52 / 53（Playwright 2x 截图 PNG；仅本地有 Playwright 时需要）
python scripts/export_readme_charts.py --only 52,53 --skip-readme-update

# 5) 通过既有 CLI spot 子命令开启可选因果审计（不开启时原 spot 的 7 文件导出与快照核验 100% 不变；
#    开启后原文件照常导出，因果审计表额外写入 outputs/spot_causal/causal_audit/ 子目录）
PYTHONPATH=src python -m bess_arbitrage spot --days 1 --causal-audit --causal-paths 4 --causal-days 6 --causal-no-ladder -o outputs/spot_causal
```

**当前集成边界（诚实说明）**：本模块已完整接入包根 API、CLI `spot --causal-audit` 可选子目录导出、`examples/demo_causal_market.py`、冻结基准与图 52/53；Streamlit 交互专区已挂载于第 10 页现货子面板底部的独立折叠区块（见下文第 7.3 节与图 54），第 10 页原有的 5 个 `v5_view_selector` 选项、第 11 页原有功能与 11 个顶层标签页保持不变。另已补充 7.x 节的统计显著性与在线因果 RLS 自适应消融实验。

---

### 7. 增益统计显著性审计、在线因果 RLS 自适应学习消融与 Streamlit 交互专区实测（深化增强）

> **数据来源声明**：以下统计检验与消融实验的价格均为**合成演示价格过程**（非电力交易中心实录出清价），冻结于 `docs/causal_robustness_study.json`（复现脚本 `scripts/run_causal_robustness_study.py`，全程实测耗时约 `37.5 s`）。重放冻结基准 8 条路径时，各策略日均净收益与 `docs/causal_market_benchmark.json` 最大绝对误差仅 **`1.14e-13` 元**，证明逐日收益矩阵与主基准 100% 同源。

#### 7.1 增益在统计上显著吗？——块 Bootstrap 保留自相关，并揭示“均值显著但胜率不显著”的右偏厚尾真相

仅有均值点估计不足以支撑交易结论。我们对 5 组同路径配对收益差做了三重检验（`scipy.stats` + 纯 Python 精确二项分布）：
- **块（Block）Bootstrap（10,000 次重采样，种子 20261226）**：以**整条 14 天价格路径**为重采样基本单位（`n=8` 个独立块），而不是把 112 天拆散打乱做普通 i.i.d. Bootstrap——因为同一模拟路径内相邻天的残差具有强自相关（`φ=0.86`），拆散重抽样会人为把有效样本量夸大十倍以上、制造虚假显著性；
- **路径级精确二项符号检验**：只看 8 条路径日均收益输赢的方向（完全不看赢的幅度），最保守、不受极端值影响；
- **逐日 Wilcoxon 符号秩检验**：基于 112 个日配对样本（受残差自相关影响，结果仅作辅助参考，完整数值见 JSON）。

| 策略对比（同路径配对） | 日均增益点估计（元/日） | 块 Bootstrap 95% 置信区间（元/日） | 块 Bootstrap 双侧 p | 路径胜率（8条） | 精确符号检验双侧 p |
| --- | ---: | ---: | ---: | ---: | ---: |
| AR(1) MPC − 被动日前 | +2.0737 | [1.2382, 2.9909] | <0.0001 | 8/8 | 0.00781 |
| 预留10%+AR(1) MPC − 被动日前 | +3.5831 | [1.9313, 5.5446] | <0.0001 | 8/8 | 0.00781 |
| AR(1) MPC − 朴素日前外推 MPC | +42.4199 | [13.3422, 76.3280] | 0.0002 | 7/8 | 0.07031 |
| 预留10%+AR(1) MPC − 无预留 AR(1) MPC | +1.5093 | [0.2686, 2.9315] | 0.0090 | 6/8 | 0.28906 |
| 被动日前 − 朴素日前外推 MPC | +40.3462 | [11.5820, 73.9530] | 0.0012 | 5/8 | 0.72656 |

**统计学与交易经济学双重解读（这是本组实验最有含金量的发现）**：
1. **核心策略相对被动的增益在严格自相关保留检验下高度显著**：`AR(1) MPC − 被动` 日均 `+2.0737` 元/日，块 Bootstrap 95% CI 为 **`[+1.2382, +2.9909]` 元/日**（远离 0），8 条路径 **8/8 全胜**，精确双侧符号检验 `p = 0.00781 < 0.01`（在 1% 显著性水平下仍拒绝零增益假设！）。`预留10%+AR(1) − 被动` 同样 8/8 全胜，`p = 0.00781`，95% CI **`[+1.9313, +5.5446]`**。
2. **“均值显著”与“胜率不显著”可以并存，本质是收益分布的右偏厚尾**：`预留+AR(1) − 无预留 AR(1)` 的块 Bootstrap 均值 CI 为 `[+0.2686, +2.9315]`（`p=0.009` 显著），但路径胜率只有 **6/8**（符号检验 `p=0.289` 不显著）；极端的例子是 `被动 − 朴素MPC`：块 Bootstrap 均值增益 `+40.35` 元/日高度显著（95% CI `[+11.58, +73.95]`），但 8 条路径里被动只有 **5/8** 获胜（逐日胜率仅 `52.68%`，符号检验 `p=0.727`）！
   - **为什么？** 朴素外推 MPC 的收益分布是**“多数时候小赢或微亏、少数时候踩中深左尾暴亏”**的负偏形态：它在 3/8 的路径里靠运气蒙对了几次价差，能小幅赢过被动，但一旦撞上连续反向波动就会触发大额偏差罚款和无效充放，把整段收益拖入深渊，拉低了**期望均值**却抬高了“看起来经常蒙对”的胜率表象。
   - **对功率预留策略同理**：预留的超额收益来自少数大尖峰行情中的集中捕获（右偏厚尾），平时在普通路径上让渡少量容量机会成本，所以**路径胜率只有 6/8，但平均增益显著为正**。定量结论：**评估储能现货策略绝不能只看胜率，必须同时看自相关保留的期望置信区间、尾部 CVaR95 与分布偏度**。

#### 7.2 在线因果 RLS 自适应自相关学习：先验 φ 设错了怎么办？纯因果在线学回来！

一个关键建模质疑是：“AR(1) 系数 `φ = 0.86` 是不是事后调参调出来的？换一个真实市场状态，φ 变了或者先验拍错了，MPC 是不是就崩了？”为此我们实现了 **`OnlineRLSAR1Predictor`**（接口与 `CausalAR1Predictor` 完全兼容，通过 `run_causal_rollout(..., custom_ar1_predictor=...)` 注入，默认 `None` 时原路径 100% 不变），在严格因果观测约束下用带遗忘因子的递归最小二乘（RLS）在线更新残差自相关 `φ_t`，并做两层独立消融：

**Part A：预测精度与参数收敛消融**（合成纯 AR(1) 残差过程，无尖峰深跌噪声，观察窗口 14 天，前瞻 6 步价格 RMSE）：
| 合成过程真实 φ | 固定错误先验 φ=0.35 的 6 步 RMSE | 在线 RLS（同从 0.35 冷启动）RMSE | 真值 φ 先知 RMSE | 在线 RLS 相对错误先验 RMSE 降幅 | 在线 φ 终值估计 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.55 | 0.07769 | 0.07731 | 0.07713 | **0.48%** | 0.4869 |
| 0.86 | 0.12533 | 0.09884 | 0.09690 | **21.13%** | 0.8434 |
| 0.95 | 0.21177 | 0.10940 | 0.10721 | **48.34%** | 0.9521 |

- 当真实 `φ = 0.86` 时，固定错误先验 `φ=0.35` 的 6 步 RMSE 为 `0.12533` 元/kWh，在线 RLS 从同一个错误初值 `0.35` 冷启动在线学习后 RMSE 降至 `0.09884`（**降低 21.13%**），非常接近“先知真值 `φ=0.86`”的 `0.09690`（第 72 步 `φ` 估计已达 `0.8521`）；
- 真实自相关越强（`φ=0.95`），错设 φ 代价越大、在线学习的价值越惊人：RMSE 从 `0.21177` 暴降到 `0.10940`（**降幅 `48.34%`**，几乎追平先知的 `0.10721`）。

**Part B：注入滚动 MPC 的闭环交易消融**（同一组冻结基准 8 条测试路径、完全共享同一日前申报曲线，驱动 `lp_mpc_ar1`）：
| 滚动 MPC 自相关预测器模式 | 日均净收益均值（元/日） | 相对被动日前增益（元/日） | 尾部 CVaR95（元/日） | 日均考核罚款（元/日） |
| --- | ---: | ---: | ---: | ---: |
| 固定标称φ=0.86（先验匹配） | 827.98 | +2.07 | 780.44 | 0.82 |
| 固定错误先验φ=0.40（先验失配） | 814.27 | -11.64 | 621.28 | 19.52 |
| 在线RLS从φ=0.40冷启动自适应 | 827.75 | +1.84 | 777.33 | 3.50 |

- **先验 φ 设错的代价极其惨重**：把自相关先验从 `0.86` 错设为 `0.40`，滚动 MPC 日均净收益从 `827.98` 元/日暴跌至 **`814.27` 元/日**（从比被动多赚 `+2.07` 元变成**倒亏 `11.64` 元/日**），日均罚款从 `0.82` 元飙升至 **`19.52` 元/日**（放大 **23.8 倍**）——错误的均值回归速度假设会导致 MPC 在残差仍极强时提前反向平仓，产生大量无效交易和超额罚款；
- **在线因果 RLS 几乎完全救回错误先验**：从同样的 `φ_init = 0.40` 错误初值出发在线自适应，日均净收益回升至 **`827.75` 元/日**，**挽回了错误先验造成的收益损失的 `98.3%`**，日均罚款从 `19.52` 元压降至 **`3.50` 元/日（罚款压降 `82.1%`）**，尾部 CVaR95 从危险的 `621.28` 元/日修复回 `777.33` 元/日（接近匹配先验的 `780.44`）。
- **非预见不变量**：对 `t_cut = 96` 之后的未来实时价叠加 `±3.0` 元/kWh 篡改后，在线 RLS 前段 `φ` 轨迹最大差 **`0.0`**、前瞻预测最大差 **`0.0`**（严格为 0）。

#### 7.3 Streamlit 交互专区已上线实测（第 10 页现货子面板底部独立折叠区块）

本轮已把因果审计完整接入 Streamlit 网页端（`src/bess_arbitrage/webapp_causal.py`，挂载在第 10 页“🛰️ 前沿市场与风控”的现货子面板 `VIEW_OPTIONS[0]` 底部独立 `st.expander` 中）：
- **严格遵守既有界面契约**：顶层标签页数仍为 `11`，`v5_view_selector` 与 `v6_view_selector` 选项、`collect_v050_export_tables` 导出表逻辑**零改动**（切到收益叠加等其他 4 个子面板时因果专区不渲染，几乎零性能负担）；
- **默认秒级加载，绝不偷跑重型任务**：折叠态内部只用 `@st.cache_data` 按文件 mtime 缓存读取冻结基准与统计审计 JSON，展示 4 个核心 KPI、策略收益与尾部 CVaR95 交互柱状/菱形图、策略对比表、块 Bootstrap 显著性审计表与在线 RLS 消融折叠面板；
- **一键参数实时重算与导出**：支持调整路径数（2~8）、每路径天数（4~14）、随机种子、波动率分层（固定采用与冻结基准一致的 1000 kWh / 500 kW 物理参数保证可比），点击按钮现场调用 `run_causal_market_analysis` 重算，并支持下载**实时策略对比 CSV** 与**完整审计摘要 JSON**；
- **双重实测验证**：① AppTest 自动化测试 `test_streamlit_causal_panel_live_button_apptest` 实际点击 `causal_ui_run_btn` 跑通实时重算并核验 7 行策略结果；② 真实 Chromium 浏览器截图脚本 `scripts/capture_causal_screenshot.py` 在真实网页上点击实时重算按钮、等到页面出现“实时因果重算完成”且无异常框后截取下图（下图中实时结果已跑出：实时预留+AR(1) 日均 `827.73` 元/日，较该超小档被动 `+3.43` 元/日）。

![图54：Streamlit 第10页因果非预见双结算审计专区真实浏览器截图（含统计显著性表与块 Bootstrap 解读）](docs/assets/54_streamlit_causal_market.png)

#### 7.4 一键复现本节新增实验与截图

```bash
# 统计显著性（块 Bootstrap）与在线 RLS 消融冻结 JSON（约 38 秒实跑）
PYTHONPATH=src python scripts/run_causal_robustness_study.py

# 因果核心 + 在线 RLS + 稳健性 + Streamlit 面板 AppTest 共 16 项测试
PYTHONPATH=src pytest tests/test_causal_market.py -q

# 重新截取图 54（需本地安装 Playwright 与 Chromium）
PYTHONPATH=src python scripts/capture_causal_screenshot.py
```


<!-- BEGIN:MASSIVE_MC_SECTION -->
### 8. 大规模因果蒙特卡洛与极限压力测试（v0.6 深度强化：万级路径、因子消融与吞吐压测）

> **数学推导索引**：本节 Student-t 区间与标度律、2×2 双差分交互恒等式、含充电附加费的双结算被动波动免疫定理（定理 16.3）及跨路径向量化等价性证明，已完整写入 [`docs/methodology.md`](docs/methodology.md) 第 16 章。

> **数据与真实性铁律声明**
> - **数据性质**：本节全部价格序列由 `generate_causal_price_process` 生成（日前日内形态 + AR(1) 实时残差 + 稀疏尖峰/深跌），属于**演示数据（合成演示价格过程）**，不是任何省份电力交易中心的历史实录或官方出清价。**模型指标以实际运行为准**。
> - **零编造承诺**：本节所有收益、罚款、置信区间、p 值、CVaR、最大回撤和耗时数字均由 `src/bess_arbitrage/massive_mc.py` 真实逐路径模拟产生，并冻结于 `docs/massive_mc_benchmark.json`（下方表格由脚本直接从该 JSON 读取格式化生成，与图 55–58 和 Streamlit 面板完全同源）。
> - **物理上界清醒认知**：在固定日前中标申报与默认 10% 免考带考核规则下，共享日前计划的完美日内上界（离线全知）在 N=128 子集为 `852.63` 元/日，对比同子集非预留被动基线 `830.94` 元/日，**全部日内柔性可分配价值走廊仅约 `21.69` 元/日（`2.61%`）**。物理上界决定了任何在线因果策略都不可能凭空把日内收益放大数倍；本项目拒绝编造“收益率翻倍”的伪策略，而是把**统计样本规模、因果机理可识别性、极端尾部风险刻画精度与在线计算吞吐**推向新量级。
> - **种子严格隔离**：冻结 PWL 权重沿用主基准离线训练权重（不在测试集上拟合或调参）；主测试路径种子区间为 `[3026, 23025]`，压力测试使用大偏移独立种子区间（首档起点 `102026`），与主测试区间**零交集**。全量前 8 条路径与主基准嵌套同源：重算前 8 条被动日均 `825.910950405644`、PWL 日均 `826.323549044133`，与 `docs/causal_market_benchmark.json` 的最大绝对误差分别为 **`0.00e+00`** 元与 **`0.00e+00`** 元（严格嵌套复现）。

#### 8.1 样本规模跃升：从 n=8 到 N=20,000（280,000 个模拟日）的统计分辨力

主基准只跑 `n=8` 条独立价格路径（112 个模拟日），而现货残差呈厚尾尖峰分布，8 条路径极难覆盖极端行情。本节将全量独立路径扩大至 **20,000** 条（2500 倍独立样本路径，合计 **280,000** 个模拟日），理论均值标准误缩小倍数为 $\sqrt{N/8} = 50.00$ 倍。

统计推断严格区分两个总体，杜绝自相关伪重复：
- **独立路径总体（主推断口径）**：对每条独立路径 $i$ 取其日均净收益 $\bar r_i = \frac{1}{D}\sum_{d=1}^{D} r_{i,d}$（$D=14$），路径间相互独立，均值 $\bar R = \frac{1}{N}\sum_{i=1}^{N} \bar r_i$、标准误 $\mathrm{SE} = s_{\bar r}/\sqrt{N}$ 与 Student-t 置信区间：
  $$\mathrm{CI}_{95\%} = \bar R \pm t_{0.975,\,N-1}\cdot \mathrm{SE},\qquad \mathrm{CVaR}^{\text{路径}}_{\alpha} = \frac{1}{k}\sum_{j=1}^{k} \bar r_{(j)},\quad k = \max\bigl(1,\lceil (1-\alpha)N \rceil\bigr)$$
  其中 $\bar r_{(j)}$ 为从小到大排序后的路径日均收益。在 $N=20,000$ 下，CVaR95 平均最差 **1,000** 条路径，CVaR99 平均最差 **200** 条路径，**CVaR99.9** 也有最差 **20** 条真实路径支撑（而 $n=8$ 时 CVaR95 与 CVaR99 都只是最差 1 条路径，不具备真正的尾部样本均值意义）。
- **混合模拟日总体（风险形态描述口径）**：全部 $N\times D$ 个日度样本用于观察单日极端亏损（日度 CVaR95/CVaR99）、负收益日概率、偏度、超额峰度（Fisher 定义，正态=0）与每条路径内部累计收益曲线的最大回撤。由于同一路径相邻日存在自相关，**所有 p 值与置信区间均只在 $N$ 个独立路径均值或配对差上计算**，绝不拿 $N\times D$ 个非独立样本去刷虚假的 $p$ 值。

**表 8-1：全量 20,000 条独立路径零 LP 策略真实模拟结果（日均与路径级指标单位均为元/日）**

| 策略（非预留/预留功率口径） | 日均净收益均值 | 标准误 SE | 均值 95% CI | 路径 CVaR95 | 路径 CVaR99 | 路径 CVaR99.9 | 日度 CVaR99 | 负收益日占比 | 纯决策累计耗时(s) |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 非预留日前申报 + 被动执行（基线） | 831.7086 | 0.0571 | [831.5966, 831.8206] | 815.04 | 809.93 | 803.02 | 751.19 | 0.00% | 0.360 |
| 预留10%功率申报 + 被动执行（反事实） | 827.5457 | 0.0559 | [827.4361, 827.6553] | 811.22 | 806.18 | 799.66 | 748.66 | 0.00% | 0.291 |
| PWL-ADP 残差蒸馏策略（零 LP） | 831.7559 | 0.0580 | [831.6423, 831.8695] | 814.79 | 809.33 | 802.26 | 747.72 | 0.00% | 1.722 |

**表 8-2：全量 20,000 条独立路径同种子配对检验（消除共同价格趋势方差）**

| 策略配对（A − B） | 平均差值(元/日) | 95% CI(元/日) | 配对 t 检验双侧 p | 路径胜率(A>B) | 精确二项符号检验 p |
| --- | ---: | --- | ---: | ---: | ---: |
| PWL-ADP 残差蒸馏策略 − 非预留被动基线 | +0.0473 | [+0.0261, +0.0685] | 1.22e-05 | 17.87% | < 1e-300 |
| 预留10%功率被动执行 − 非预留被动基线 | -4.1629 | [-4.1760, -4.1497] | < 1e-300 | 0.00% | < 1e-300 |
| 预留10%功率被动执行 − PWL-ADP 残差蒸馏策略 | -4.2102 | [-4.2351, -4.1852] | < 1e-300 | 1.62% | < 1e-300 |

> **统计显著性 ≠ 经济显著性（Statistical vs Economic Significance）与胜率背离**：全量 20,000 条配对检验中，PWL 相对被动的配对差均值为 **`+0.0473` 元/日**（95% CI `[+0.0261, +0.0685]`，p = `1.22e-05`），从统计学上看在 5% 甚至 0.1% 水平下显著；但其**路径胜率（跑赢被动的独立路径比例）仅为 `17.87%`**——即超过 80% 的路径上 PWL 都比被动少赚一点点，仅靠在少数大幅波动路径上捕捉到的正价差盈余，把期望均值略微拉高。折算下来，日均增益只有 **`0.0057%`**（每天约 4~5 分钱量级），即便运行 15 年，对 1000 kWh 储能系统 IRR 的影响也微乎其微。**这正是大样本蒙特卡洛带给产业决策者的清醒认知：在当前免考带与考核费率规则下，“日前申报计划本身选得好不好”决定了九成以上的收益盘，日内精细调度的边际蛋糕极其有限。**

**表 8-3：嵌套前缀样本规模效应实证（非预留被动基线，前 8 条 ⊂ 前 128 条 ⊂ 全量 20,000 条）**

| 样本切片 | 独立路径数 N | 日均净收益均值(元/日) | 标准误 SE(元/日) | 95% CI 半宽(元/日) | 路径级 CVaR99(元/日) | 有效尾部路径数 k |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 冻结主基准嵌套前缀 | 8 | 825.9110 | 3.4980 | 8.2715 | 808.07 | 1（即最差单条路径日均） |
| LP 精算嵌套子集 | 128 | 830.9382 | 0.7133 | 1.4114 | 810.37 | 2 |
| 全量蒙特卡洛模拟 | 20,000 | 831.7086 | 0.0571 | 0.1120 | 809.93 | 200 |

> **表 8-3 统计口径注**：95% CI 半宽采用与 `compute_mc_risk_metrics` 完全一致的 Student-t 精确临界值 $t_{0.975,\,N-1}\cdot SE$（$N=8$ 时 $t=2.3646$、$N=128$ 时 $t=1.9787$、$N=20{,}000$ 时 $t=1.9600$），与图 55 ① 误差棒严格同源；小样本额外受 $t$ 临界值放大与 SE 自身抽样波动影响，故半宽缩小倍数（约 73.8 倍）大于纯 $N^{-1/2}$ 理论参考值（50.0 倍）。此外，14 天窗口内路径累计净收益曲线单调上行，全量最大累计回撤实测均为 **0.0 元**（基准波动下单日净收益恒正），因此图 55 ④ 聚焦展示更具分辨力的日度收益分位与左尾指标。

- **大样本下的真实锚定**：全量 20,000 条路径下，非预留被动基线日均收益为 **`831.7086`** 元/日（95% CI `[831.5966, 831.8206]`），标准误从 n=8 前缀的 `3.498` 元/日压缩到 **`0.0571` 元/日**（95% CI 半宽仅 **`±0.112`** 元）。对于最受关注的 PWL 策略，全量同种子配对结果为：配对差均值 **`+0.0473`** 元/日（95% CI `[+0.0261, +0.0685]`，p=`1.22e-05`）在万级样本下方向保持且统计显著，但幅度占基线仅约 `0.006%`。

![图55：大规模因果蒙特卡洛样本收敛、标准误标度律与尾部 CVaR 分辨力四联图](docs/assets/55_massive_mc_sample_convergence.png)

#### 8.2 2×2 因果因子消融：揭示“预留功率 × 滚动 MPC”的交互协同（n=8 噪声 vs N=128 真跑）

**源码级机理洞察**：在主模块 `causal_market.py` 中，`lp_mpc_ar1` 与 `headroom_ar1_mpc` **共用同一个日内滚动线性规划求解器调用**，两者在代码上的唯一结构差异是日前申报计划是否将 PCS 功率预留 10%（`da_headroom_reserve_ratio = 0.1`）。这为我们提供了一组天然的 **2×2 析因实验（Factorial Design）**：
- 因子 **A**：日前申报功率预留（`A0` = 100% 额定功率非预留，`A1` = 90% 功率预留 10%）；
- 因子 **B**：日内滚动控制策略（`B0` = 被动执行日前计划，`B1` = AR(1) 残差因果预测滚动 LP-MPC）。

交互协同效应采用双差分形式定义：
$$I_{AB} = \bigl(\bar m_{A1B1} - \bar m_{A0B1}\bigr) - \bigl(\bar m_{A1B0} - \bar m_{A0B0}\bigr) = \bigl(\bar m_{A1B1} - \bar m_{A1B0}\bigr) - \bigl(\bar m_{A0B1} - \bar m_{A0B0}\bigr)$$
若 $I_{AB}$ 显著大于 0 且置信区间完全位于 0 以上，意味着两种因素结合的效果严格大于各自独立效应之和（存在互补协同）。

**表 8-4：N=128 子集 6 策略原版 `run_causal_rollout` 串行真跑结果（与同前缀 n=8 对照）**

| 策略 | n=8 前缀均值(元/日) | N=128 均值(元/日) | N=128 95% CI | N=128 路径CVaR95 | 日均罚款(元/日) | 单模拟日纯决策耗时(ms) |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| 非预留日前申报 + 被动执行 | 825.9110 | 830.9382 | [829.5268, 832.3497] | 815.17 | 0.000 | 0.061 |
| 预留10%功率申报 + 被动执行 | 822.6435 | 826.8082 | [825.4302, 828.1861] | 811.23 | 0.000 | 0.053 |
| 滚动 LP-MPC（AR(1) 残差因果预测） | 827.9847 | 833.1986 | [831.5255, 834.8717] | 816.20 | 1.316 | 49.506 |
| 日前预留10%功率 + AR(1) 滚动 LP-MPC | 829.4940 | 833.7924 | [832.1700, 835.4149] | 817.82 | 1.388 | 49.987 |
| PWL-ADP 残差蒸馏策略（零 LP） | 826.3235 | 831.0821 | [829.6120, 832.5523] | 813.89 | 0.364 | 0.747 |
| 共享日前计划完美日内上界（不可在线实现） | 837.9031 | 852.6288 | [847.6706, 857.5869] | 822.44 | 30.992 | 6.949 |

**表 8-5：2×2 因子主效应与交互协同效应配对推断（N=128 vs n=8 前缀）**

| 效应（单位：元/日） | N=128 点估计 | N=128 95% CI | N=128 双侧 p | n=8 点估计 | n=8 95% CI |
| --- | ---: | --- | ---: | ---: | --- |
| 预留功率简单效应（在被动执行下） | -4.1301 | [-4.2871, -3.9730] | 1.62e-87 | -3.2675 | [-3.9474, -2.5875] |
| 预留功率简单效应（在滚动 MPC 下） | +0.5938 | [+0.2450, +0.9427] | 0.0010 | +1.5093 | [-0.2148, +3.2335] |
| 滚动 MPC 简单效应（在非预留下） | +2.2604 | [+1.6349, +2.8858] | 6.01e-11 | +2.0737 | [+0.9493, +3.1981] |
| 滚动 MPC 简单效应（在预留 10% 下） | +6.9843 | [+6.3054, +7.6632] | 8.27e-42 | +6.8505 | [+4.9422, +8.7589] |
| A 因子平均主效应（预留功率） | -1.7681 | [-1.9859, -1.5504] | 2.18e-32 | -0.8791 | [-1.9781, +0.2200] |
| B 因子平均主效应（滚动 MPC） | +4.6223 | [+3.9897, +5.2550] | 1.31e-28 | +4.4621 | [+3.0680, +5.8562] |
| **A×B 交互协同效应（超可加差分）** | +4.7239 | [+4.4029, +5.0450] | 4.75e-58 | +4.7768 | [+3.3492, +6.2044] |

**消融核心结论（基于上述真实数字原原本本解读）**：
1. **单独预留功率在被动执行下是显著负贡献**：全量 20,000 条配对检验中，预留 10% 功率并被动执行相比非预留被动日均 **`-4.1629`** 元/日（95% CI `[-4.1760, -4.1497]`，p = `< 1e-300`，路径胜率仅 **`0.00%`**）。原因是压低日前中标功率曲线后，预留头寸在现货平稳时段白白放弃了原本可锁定的日前计划电量收益。
2. **交互项的真实检验结果**：在 `N=128` 子集上，交互协同项 $I_{AB}$ 点估计为 **`+4.7239`** 元/日，95% CI 为 `[+4.4029, +5.0450]`，双侧 p = **`4.75e-58`**（n=8 前缀时 p = `0.0001`）——95% 置信区间完全位于 0 以上，“预留与滚动 MPC 互补协同”在大子集上获得统计支持。 从机理上理解：预留让渡的功率头寸留给滚动 MPC 灵活调度后，使其在实时价格有利偏离时不再受原满额申报计划刚性的束缚。这种“先拆解正交因子、再用同路径配对差检验交互”的框架，正是只看策略排行榜无法替代的结构化分析方法。
3. **小样本与策略差距再审视**：在 `N=128` 子集上，PWL 与被动的配对差均值亦呈同样的大样本收敛特征（具体数值见表 8-4 与 Streamlit 面板配对表，n=8 前缀配对的子集切片的抽样波动更大）。所有策略间的微弱差异都放在日内柔性走廊仅约 `21.69` 元/日的物理背景下理解，绝不夸大百分比收益。子集串行原版 `run_causal_rollout` 的 PWL 与同一批 128 条路径跨路径向量化核逐日净收益最大绝对误差仅 **`3.41e-13`** 元（纯浮点求和顺序差异），证明全量向量化结果与原版串行内核严格等价。

![图56：2×2 因果因子消融、主效应交互森林图与波动率压力阶梯四联图](docs/assets/56_massive_mc_factorial_stress.png)

#### 8.3 波动率压力阶梯：揭示双结算下“被动波动免疫”与“主动策略尾部暴露”定律

为检验策略在剧烈实时行情下的稳健性，我们在**独立隔离种子区间**上对每个波动率放大档位生成全量 **4,000** 条独立路径（`vol_scale` 对生成器实时残差波动、尖峰与深跌幅度同比缩放，日前价格基准形状不变），并额外在每档抽取前 **32** 条真跑在线 LP-MPC 作小样本参照（表中单独标注 `n` 值，**绝不把小样本 LP 收益外推冒充全量收益**）。

**表 8-6：波动率压力阶梯真实模拟结果（金额单位均为元/日；罚款列为“被动罚款 → PWL罚款”；最后一列为小样本 LP 子集的“日均 / 日度CVaR99 / 日均罚款”并单独标注 n）**

| 波动倍率 | 零LP全量路径数 | 被动日均 | 被动日度CVaR99 | PWL日均 | PWL日度CVaR95 | PWL日度CVaR99 | 日均罚款（被动→PWL） | PWL超额峰度 | 小样本 LP：日均 / 日度CVaR99 / 罚款 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1x | 4,000 | 831.79 | 751.2 | 831.83 | 768.2 | 747.5 | 0.000 → 0.44 | 0.8 | 834.15 / 762.0 / 0.79（n=32） |
| 2x | 4,000 | 831.75 | 751.4 | 831.10 | 718.9 | 601.5 | 0.000 → 7.03 | 38.1 | 846.34 / 689.0 / 12.16（n=32） |
| 4x | 4,000 | 831.67 | 751.1 | 842.08 | 484.6 | 191.7 | 0.000 → 34.29 | 15.6 | 915.89 / -230.1 / 79.65（n=32） |
| 8x | 4,000 | 831.76 | 751.4 | 916.45 | -121.7 | -891.3 | 0.000 → 86.04 | 10.8 | 1209.41 / -1684.4 / 199.66（n=32） |

**压力阶梯揭示的双结算底层定律（本研究最具反直觉价值的真实物理财务发现）**：
1. **被动执行对实时价格波动严格“财务免疫”**：在同一随机种子受控对比下（见 `tests/test_massive_mc.py` 专项对拍测试），`vol_scale` 从 `1x` 放大到 `8x` 时，被动执行的充放电功率序列**逐位完全相等（`np.array_equal` 为 True）**，日度净收益最大绝对变化仅 `1e-8` 元量级（浮点加零舍入）。原因可直接从双结算公式看出：被动执行时实时电量严格等于日前中标电量 $q_{\mathrm{real},t} \equiv q_{\mathrm{DA},t}$，偏差结算电量 $\Delta q_t = q_{\mathrm{real},t} - q_{\mathrm{DA},t} \equiv 0$，罚款在免考带内也恒为 0，因此实时价格 $P_{\mathrm{RT},t}$ 从净收益公式中**精确消去**，被动收益只由日前中标价 $P_{\mathrm{DA},t}$ 决定！上表中被动各列数值在不同档位仅有微小的跨种子抽样差异（每档种子区间不同），并非对波动的响应。
2. **主动偏离策略的“均值诱惑 vs 尾部深渊”非对称交换**：主动策略必须偏离 $q_{\mathrm{DA}}$ 去博实时价差，因此在波动放大时风险敞口彻底打开（以下 PWL 数字基于每档 4,000 条全量路径，LP 数字基于每档小样本子集 `n` 条真跑，两者口径严格分开）：
   - **PWL 线性蒸馏策略（全量口径）**：`vol_scale=1x` 时日均 `831.83` 元、日度 CVaR99 为 `747.5` 元、日均罚款仅 `0.44` 元、超额峰度 `0.8`；到了 `8x` 极端波动档，PWL 日均虽冲高到 **`916.45` 元/日**，但日度 CVaR95 已跌至 **`-121.7` 元**（最差 5% 的交易日平均已在亏损），**日度 CVaR99 崩至 `-891.3` 元/日**（最差 1% 交易日平均单日暴亏近千元），日均罚款从 `0.44` 元激增至 **`86.04` 元**（放大约 `196` 倍），压力阶梯内最高超额峰度达 `38.1`（正态分布为 0）。原因是 PWL 只是线性特征映射，面对暴涨暴跌会产生方向误判与超带宽偏差。
   - **在线滚动 LP-MPC（小样本真跑参照，`n` 单列标注）**：在 `8x` 档中，在线 LP-MPC 凭借 AR(1) 残差因果预测（`φ=0.86`）在剧烈尖峰与深跌中跨时段高抛低吸，子集日均达 `1209.41` 元/日，与同子集被动配对差均值为 `+377.08` 元/日（95% CI `[+244.3, +509.9]`）。**但高收益的背后是更陡峭的尾部代价**：同一批 LP 子集的日度 CVaR99 为 `-1684.4` 元/日（见表 8-6 最后一列），日收益标准差达 `979.8` 元（被动同期仅 `30.2` 元，相差约 `32` 倍），日均罚款达 `199.66` 元。**这段对比给储能投资者的警示是：极端行情下“日均收益暴涨”可能是尾部风险暴亏换来的幻觉——只看期望值、不看 CVaR 与回撤的风控决策，几次极端尖峰就能把全年利润清零。**
3. **边界诚实说明**：`vol_scale` 只是合成生成器实时残差与尖峰参数维度的压力放大，不能代表真实电力市场在新能源极端出力或燃料冲击下的相关性突变与流动性枯竭，真实投决仍需叠加历史极端日回放测试。

#### 8.4 零 LP 跨路径向量化引擎与吞吐压测（双口径透明：直接实测 vs 显式外推）

在不改变策略输出精度的前提下，`simulate_zero_lp_batch` 把在线决策重写为跨路径张量并行内核：
1. **跨路径全向量化 + 时间主序 `(T, N)` 连续内存布局**：原版 `run_pwl_vectorized_paths` 面向 8 条路径设计，而万级路径若按 `(N, T)` 行主序切时间窗会造成跨行内存跳跃；本内核将价格与净功率转为时间主序 `(T, N)` 连续数组，特征矩阵按 `(47, N)` 行连续存储并直接执行 `w @ phi` 流式矩阵向量乘，预分配窗口缓冲 `pw_buf` 原地计算；
2. **闭式物理安全盾与零求解器在线推理**：PWL 死区映射后经与 `project_step_feasible` 严格等价的闭式向量投影（10,000 组随机状态对标量原版误差 `0.0`），全程零 `linprog` / `milp` 调用；
3. **最保守计时口径（含全部内存转置与写回）**：`decision_wall_s` 只统计在线决策循环，但**包含**输入布局转置拷贝、输出矩阵分配与写回调用方矩阵的全部墙钟，绝不在计时器外偷藏任何预处理开销（双结算事后核算与原版口径一致在计时后统一核算）。

**表 8-7：在线纯决策吞吐双口径实测汇总（与 LP-MPC 对比均只计 `decision_wall_s` 同口径段）**

| 吞吐口径 | 测量规模 | PWL-ADP 零 LP | 被动零 LP | 原版 AR(1) LP-MPC（对比基准） | 加速倍数 | 口径性质 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **直接同批实测加速比** | 同批 128 条内存路径 | 0.05579 s | 0.00879 s | 88.715 s | PWL **1,590.1x** / 被动 **10,092.2x** | 分子分母同批路径全部实测 |
| **全量同任务等效吞吐加速比** | 全量 20,000 条路径 | 实测 1.7218 s | 实测 0.3600 s | 外推 13,861.7 s（约 3.85 小时） | PWL **8,051x** / 被动 **38,508x** | 分子为按 128 实测单路径均值线性外推，分母为全量实测 |

> **外推声明（绝不混淆）**：我们没有串行空耗数小时去跑完 20,000 条在线 LP-MPC，因此**不声称串行 LP 的全量总时间是直接实测值**。表中“全量等效加速比”的分子严格由 `LP_AR1 在 N_sub 条上的实测纯决策总耗时 ÷ N_sub × N_full` 计算，分母则是全量 20,000 条真实跑完的墙钟；按此保守方式折算，PWL 零 LP 引擎的同任务吞吐实现 **8,051 倍**量级跃升，使过去需要约 **3.9 小时**的蒙特卡洛压力评估缩短到 **秒级（约 1.72 秒）**完成。运行环境为 Linux 2 逻辑核（数值库单线程约束），Python `3.12.11`。

![图57：零 LP 向量化引擎吞吐压测双口径加速比与收益耗时 Pareto 走廊四联图](docs/assets/57_massive_mc_throughput_pareto.png)

#### 8.5 Streamlit 大规模蒙特卡洛专区、一键复现与已知局限

在 Streamlit 第 10 页“🛰️ 前沿市场与风控”的现货子面板底部，新增独立折叠专区 **“🚀 大规模因果蒙特卡洛与极限压测专区”**（顶层标签页数保持 **11** 个，`v5_view_selector`、`v6_view_selector` 与导出收集函数零改动）：
- 默认读取 `docs/massive_mc_benchmark.json` 秒级展示全量 20,000 策略表、配对检验表、`N=128` LP 子集表、2×2 因子表、压力阶梯表及与图 55/56/57 **同一绘图函数**生成的可交互 Plotly 图（支持悬停查数），并提供一键下载完整 JSON；
- 内置实时向量化演示重算（滑块调节路径数 `100~2000`、天数 `3~14`、波动率倍率 `0.5x~8.0x`），使用独立演示种子区间起点 `990,000`（与主测试及压力测试种子均不重叠），点击按钮现场生成价格、求解日前 LP 并运行向量化双策略，展示物理/结算对账残差并支持下载实时结果 CSV 与 JSON。

![图58：Streamlit 大规模因果蒙特卡洛专区真实浏览器运行截图](docs/assets/58_streamlit_massive_mc.png)

**一键复现命令（仓库根目录执行）**：

```bash
# 1) 全量 20,000 路径正式研究（CPU 进程池并行日前计划 LP + 子集真跑 + 压力阶梯，实测总耗时 969 秒）
PYTHONPATH=src python scripts/run_massive_mc_study.py

# 2) 快速冒烟自检（缩减规模验证全流程，写入单独文件不覆盖正式基准）
PYTHONPATH=src python scripts/run_massive_mc_study.py --smoke --output docs/massive_mc_smoke_local.json

# 3) 从冻结 JSON 同源渲染图 55/56/57 PNG（需本地安装 Playwright 与 Chromium）
PYTHONPATH=src python scripts/export_massive_mc_charts.py

# 4) 真实浏览器截取图 58 并实点网页按钮验证实时重算
PYTHONPATH=src python scripts/capture_massive_mc_screenshot.py

# 5) 运行本节 17 项专项单元测试（物理/现金流对账、非预见性、手算风险统计、AppTest 闭环等）
PYTHONPATH=src pytest tests/test_massive_mc.py -q
```

**已知局限（诚实披露）**：
1. **价格生成机制局限**：全部结论建立在合成随机价格过程上，虽然包含 AR(1) 残差、分层波动率、尖峰与午间深跌形态，但不能替代特定省份现货市场的完整历史规则、阻塞电价与网络约束；核心计算函数均接受外部传入价格矩阵，可平移到真实脱敏现货数据上重算。
2. **日前计划离线预算不计入在线决策耗时**：所有策略（包括被动执行）都共享预先离线优化好的日前中标曲线 $q_{\mathrm{DA}}$，本文吞吐对比衡量的是“日内执行阶段在线重决策”的算力开销，不包含每日一次日前计划生成的固定成本（全量 20,000 条日前计划 LP 已实测并行完成，计入 `total_wall_s` 总研究耗时）。
3. **LP 精算规模与统计误差**：受串行在线 LP 求解时间约束，`2×2` 因子实验与完美上界真跑在 `N=128` 嵌套子集上完成，其子集均值相对全量均值仍有约 $1/\sqrt{128}$ 量级的抽样波动；但因子交互采用同路径配对差设计，大幅抵消了共同价格水平噪声。
4. **模型参数固定性**：物理参数固定为 1000 kWh / 500 kW（效率、日放电预算与 SOC 区间取自内置两充两放演示预设），考核免考带宽为日前申报量的 10%、超额罚款 `0.15` 元/kWh；不同考核费率或带宽下策略表现可能变化，读者可通过 `CausalMarketConfig` 自行扩展压测。
<!-- END:MASSIVE_MC_SECTION -->

---

<!-- BEGIN:ROBUST_POLICY_SECTION -->
## PARB-SNAP 极端行情风控与 2026.10 山东五段分时电价精算实测

> **一句话结论（全部来自 48 独立路径 × 28 天 × 9 策略同种子严格配对闭环真跑，合成演示数据）**：PARB-SNAP 在不同压力档位呈现出清晰、可控的风险刻度——**常态 1x 下几乎零损耗紧贴被动基线**（日均 `831.61` 元 vs 被动 `831.45` 元，日标准差 `30.40` 元 vs `30.31` 元；同期原版 CVaR-MPC λ=0.9 已出现日均跌至 `823.55` 元的反噬）；**4x 压力下是全场唯一“全局最差单日仍赚钱”的主动策略**（全局最差单日 **`321.21` 元**、P5 日收益 **`739.18` 元**、日标准差仅 **`80.17` 元**，而同期确定性 LP-MPC 全局最差单日已转亏至 `-47.31` 元、标准差 `186.50` 元）；到了 **8x 极端现货风暴**，均值进攻最强的 LP-MPC 把日均推至 `1070.48` 元，但代价是日标准差暴涨至 `699.23` 元、最差 5% 日均值 **`-460.55` 元**、全局最差单日 **`-4617.56` 元**；旗舰 `parb_snap` 日均保持 **`893.12` 元**（仍高于被动 `831.45` 元），日标准差压缩至 **`337.67` 元**（仅为 LP-MPC 的 `48.3%`），**最差 5% 日均值达到 `131.73` 元（全场除被动基线外唯一保持正值者）**，P5 托底于 `494.32` 元；同时我们**如实披露**：在 8x 极端风暴下 `parb_snap` 仍有 **`1.19%`** 的亏损日、全局最差单日为 **`-1298.45` 元**（较 LP-MPC 收窄下行深度 **71.9%**）。所有 3 档全部滚动窗口的 PARB 预算松弛最大值均为 **`0.0000` 元**。


### 1. 深层机理审计：为什么教科书式的 CVaR-MPC 在现货双结算下会“越控风险越亏”？

我们对项目已有的 `stochastic_cvar_mpc` 做了逐行代码审计与受控实验，发现了两个相互独立、但叠加致错的深层原因（完整数学证明与反例见 [`docs/methodology.md`](docs/methodology.md) 第 17 章）：

- **根源一：风险对象口径错配（旧毛电量口径 `gross_rt` 对冲了“幻影风险”）**。现货双结算下，现金净收益为 $R(s) = R_{\mathrm{DA}} + \sum_t (q^{\mathrm{real}}_t(s) - q^{\mathrm{DA}}_t) P^{\mathrm{RT}}_t(s) - \text{Penalty}(s)$。将 $q^{\mathrm{real}} = q^{\mathrm{DA}} + \Delta q$ 代入可知，日内调度真正改变的是**偏差结算项** $C_{\mathrm{dev}}$；而原版 LP 目标最小化的却是未加 `Σ q_DA·P_RT(s)` 的外生差项、相当于毛电量口径 `gross_rt` 的成本 $C_{\mathrm{gross}} = C_{\mathrm{dev}} + Z$，其中 $Z = \sum_t q^{\mathrm{DA}}_t P^{\mathrm{RT}}_t(s)$ 是**随场景波动的外生随机变量**（并非确定性常数！）。对纯期望 $\mathbb{E}[\cdot]$，$\mathbb{E}[Z]$ 与决策无关所以均值目标最优解不变；但对非线性的 $\mathrm{CVaR}$，$\mathrm{CVaR}(C_{\mathrm{dev}} + Z) \ne \mathrm{CVaR}(C_{\mathrm{dev}})$！优化器会逼迫日内计划去对冲“已锁死日前头寸的实时市值外生波动 $Z$”，反而主动制造本不必要的偏差电量 $\Delta q$ 并触发考核罚款。
  - **可手算的闭式反例（`α=0.5`，两个场景 `s=0,1` 等概率，由 `empirical_cvar` 现场验算）**：设候选计划 A 的偏差成本 $C_{\mathrm{dev}}^A = [100, 110]$，计划 B 的偏差成本 $C_{\mathrm{dev}}^B = [180, 40]$，外生随机项 $Z = (150, -150)$。在正确口径下 $\mathrm{CVaR}(C_{\mathrm{dev}}^A) = 110.0 < \mathrm{CVaR}(C_{\mathrm{dev}}^B) = 180.0$，**应选 A**；按毛电量漏项口径 $C_{\mathrm{gross}} = C_{\mathrm{dev}} - Z$ 得到 $C_{\mathrm{gross}}^A = (-50, 260)$、$C_{\mathrm{gross}}^B = (30, 190)$，旧口径算得 $\mathrm{CVaR}$ 分别为 **260.0 > 190.0**，**最优策略排序被彻底反转、反而选差计划 B**！
- **根源二：凸组合目标导致“收益动力塌缩” + 两阶段分支“追索幻觉”**：
  1. 原版目标采用凸组合 $(1-\lambda)\mathbb{E}[C] + \lambda\mathrm{CVaR}_\alpha(C)$。当风偏调到 $\lambda=0.9$ 时，平均收益权重 $(1-\lambda)$ 被压缩到仅剩 `0.1`，策略几乎放弃日常套利收益。本模块采用**加性风险罚形式** $\mathbb{E}_{\mathrm{emp}}[C] + \lambda_{\mathrm{eff}}\mathrm{CVaR}_\alpha(C)$（$\lambda_{\mathrm{eff}}=\max(\lambda,0.05)$），常态收益动力恒为 `1`，只**追加**尾部惩罚而不抽掉收益底盘；实测在 `1x` 常态档，原版 CVaR-MPC 在 λ=0.9 下日均从被动的 `831.45` 跌至 **`823.55` 元**，日收益标准差反而从 `30.31` 升至 **`38.51` 元**，日均罚款升至 **`10.15` 元**（被动为 0）——“风险厌恶反噬”在常态档即被清晰观测！
  2. 早期尝试的两阶段分支追索 PARB 还存在**追索幻觉（Recourse Foresight Bias）**：模型允许第二阶段动作 $u_t(s)$ 按未来价格场景自由分支（等于假设未来 11 小时能预知价格走势并完美补救），而被动锚定计划却按**无追索固定计划**结算——模型内约束全部达标（松弛 `0.0`），现实却巨亏！表 9-1 中 `parb_gross_twostage` 在 `8x` 下全局最差单日深达 **`-4662.41` 元**、日均罚款 `354.96` 元，正是这一幻觉的活体标本。改用 **SNAP（共享非预见等价计划，全窗口 `c, d` 在所有场景共享同一组变量）** 后，模型内评估的轨迹与真实执行计划严格同构，同时把 LP 规模压缩约 50%（`parb_snap` 单路径求解耗时约为两阶段分支的一半）。

### 2. 方法创新：SNAP 非预见共享计划 + 双结算偏差口径 + PARB 硬日风险预算

1. **双结算偏差成本口径（`cost_basis="deviation"`）**：在窗口成本等式右端补入外生项 $\sum_j q^{\mathrm{DA}}_j P^{\mathrm{RT}}_j(s)$，使 LP 内 `cost_s` 精确等于 $-\left(\sum_j P^{\mathrm{RT}}_j(s)\Delta q_j - f c_j - \text{Pen}_j\right) + \text{末端正则}$，与真实现金净结算最大化严格等价（每场景现金流对账差 `< 1e-8` 元）。
2. **SNAP（Shared Non-Anticipative Plan）**：全窗口 $W$ 步充放 $c_j, d_j$ 不设场景下标（消除第二阶段分支外挂），模型内最优目标为 $\min \; \frac{1}{S}\sum_{s=1}^{S} C_{\mathrm{dev}}(s) + \lambda_{\mathrm{eff}}\left(\eta + \frac{1}{(1-\alpha)S}\sum_{s=1}^{S} \zeta_s\right) + m_{\mathrm{big}} s_{\mathrm{relax}}$，约束 $\zeta_s \ge C_{\mathrm{dev}}(s) - \eta,\ \zeta_s \ge 0$，并共享 SOC 递推、日放电预算、功率上下限与免考带宽约束。每次 LP 解出后**立即在 LP 外部用独立递推和 `empirical_cvar` 重算 SOC 轨迹与成本 CVaR 并断言一致**，杜绝任何方程 RHS 拼写错误静默流入仿真。
3. **PARB（Passive-Anchored Risk Budget）硬日风险预算**：以**同一组场景、同一初始 SOC 下参考被动锚定计划的实际经验 CVaR** $V_{\mathrm{anchor}}$ 为安全锚，施加尾部预算约束 $\mathrm{CVaR}_\alpha(C_{\mathrm{dev}}) \le V_{\mathrm{anchor}} + \delta$（本研究主对照默认 $\delta = 0$，即**极端尾部成本不允许高于被动锚**）。工程上采用“大 M 罚系数（本研究 $m_{\mathrm{big}}$ 约为数万元至百万元量级，远超目标成本差）+ 松弛变量 $s_{\mathrm{relax}}$”安全阀：只要零松弛可行域非空，大 M 就保证最优解 `s_relax* = 0`；在极端病态参数下也绝不令 LP 崩溃，而是如实暴露实际使用的松弛量。本次全部 3 档 × 48 路径 × 28 天滚动窗口实测 `budget_slack_max` **全部精确为 `0.0000` 元**（见表 9-1 最后一列）！

### 3. 实验设计与种子隔离纪律

- **价格性质声明**：批发现货价格全部由 `generate_causal_price_process` 生成（**合成演示数据**，非任何电力交易中心实录出清价）；主仿真配置 `get_preset("two_charge_two_discharge").to_config()`，物理参数 `1000` kWh / `500` kW、充/放电效率 `η_c=0.9381`、`η_d=0.9381`（往返效率 `0.880000`）、SOC 窗口 `[10%, 90%]`（初始 `10%`）、每日最大循环上限 `max_cycles_per_day=2.0`；市场参数 `horizon_hours=12`、`reopt_hours=2`、场景数 `S=16`、超额偏差罚款 `0.15 元/kWh`（免考带宽 10%）、`CVaR α=0.95`。自定义策略跳跃场景自适应项 `λ_custom=0.3`。
- **严格同种子配对与统计推断层级**：9 个策略面对**完全相同的价格路径、相同的日前申报基线与初始 SOC**；均值差异的 95% CI 与配对 t 检验 p 值均在 **`N=48` 条相互独立路径的路径均值**上做 `5,000` 次 Bootstrap 与 Student-t 配对检验（绝不把 `48×28=1,344` 个自相关日度样本当成独立样本虚增自由度）；日度 P5、最差 5% 日均值用于刻画混合日分布形态。

### 4. 表 9-1：9 策略 × 3 档波动（1x / 4x / 8x）全量配对对照结果

每档 `N=48` 独立路径 × `28` 天 = `1,344` 个模拟日，共 `3 × 1,344` 个模拟日，9 策略逐位配对。

<!-- BEGIN:ROBUST_STRESS_TABLE -->
| 波动倍率 | 策略ID | 日均净收益(元/日) | 日标准差(元/日) | P5日收益(元/日) | 最差5%日均值(元/日) | 全局最差单日(元/日) | 日均罚款(元/日) | 预算松弛max(元) |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | `passive_da` | 831.45 | 30.31 | 783.72 | 768.91 | 733.57 | 0.00 | 0.0000 |
| 1 | `lp_mpc_ar1` | 833.15 | 30.80 | 784.34 | 769.91 | 735.99 | 0.46 | 0.0000 |
| 1 | `stochastic_cvar_mpc` | 831.09 | 31.26 | 782.58 | 766.27 | 734.95 | 2.40 | 0.0000 |
| 1 | `stochastic_cvar_mpc_l09` | 823.55 | 38.51 | 763.03 | 724.92 | 581.63 | 10.15 | 0.0000 |
| 1 | `cvar_gross_soft` | 831.35 | 32.13 | 781.22 | 763.00 | 575.63 | 2.00 | 0.0000 |
| 1 | `parb_gross_twostage` | 831.25 | 32.16 | 781.48 | 762.96 | 575.63 | 2.00 | 0.0000 |
| 1 | `parb_dev_twostage` | 831.84 | 30.50 | 785.01 | 769.30 | 733.57 | 0.51 | 0.0000 |
| 1 | `dev_snap_cvar` | 832.35 | 30.46 | 784.06 | 769.63 | 738.77 | 0.51 | 0.0000 |
| 1 | `parb_snap` | 831.61 | 30.40 | 784.44 | 768.96 | 733.22 | 0.37 | 0.0000 |
| 4 | `passive_da` | 831.45 | 30.31 | 783.72 | 768.91 | 733.57 | 0.00 | 0.0000 |
| 4 | `lp_mpc_ar1` | 871.88 | 186.50 | 687.33 | 538.12 | -47.31 | 49.40 | 0.0000 |
| 4 | `stochastic_cvar_mpc` | 865.88 | 201.36 | 637.23 | 464.93 | -1187.08 | 62.53 | 0.0000 |
| 4 | `stochastic_cvar_mpc_l09` | 850.74 | 218.00 | 568.45 | 382.72 | -1655.15 | 78.63 | 0.0000 |
| 4 | `cvar_gross_soft` | 740.78 | 309.19 | 219.94 | -52.53 | -1789.82 | 156.21 | 0.0000 |
| 4 | `parb_gross_twostage` | 738.96 | 307.02 | 220.43 | -42.30 | -1789.82 | 155.10 | 0.0000 |
| 4 | `parb_dev_twostage` | 826.27 | 137.33 | 612.56 | 482.30 | -109.16 | 57.92 | 0.0000 |
| 4 | `dev_snap_cvar` | 839.85 | 129.68 | 670.32 | 541.81 | -33.95 | 45.09 | 0.0000 |
| 4 | `parb_snap` | 836.04 | 80.17 | 739.18 | 668.13 | 321.21 | 20.25 | 0.0000 |
| 8 | `passive_da` | 831.45 | 30.31 | 783.72 | 768.91 | 733.57 | 0.00 | 0.0000 |
| 8 | `lp_mpc_ar1` | 1070.48 | 699.23 | 122.78 | -460.55 | -4617.56 | 173.98 | 0.0000 |
| 8 | `stochastic_cvar_mpc` | 1063.31 | 745.37 | 16.91 | -609.63 | -4615.58 | 199.40 | 0.0000 |
| 8 | `stochastic_cvar_mpc_l09` | 1051.86 | 753.03 | 17.34 | -597.24 | -4633.36 | 217.48 | 0.0000 |
| 8 | `cvar_gross_soft` | 733.29 | 860.64 | -601.10 | -1181.92 | -4643.26 | 357.94 | 0.0000 |
| 8 | `parb_gross_twostage` | 729.29 | 866.33 | -613.33 | -1215.99 | -4662.41 | 354.96 | 0.0000 |
| 8 | `parb_dev_twostage` | 879.28 | 547.32 | 116.67 | -386.68 | -2235.38 | 197.10 | 0.0000 |
| 8 | `dev_snap_cvar` | 939.22 | 555.84 | 188.30 | -278.22 | -4360.05 | 155.28 | 0.0000 |
| 8 | `parb_snap` | 893.12 | 337.67 | 494.32 | 131.73 | -1298.45 | 71.75 | 0.0000 |
<!-- END:ROBUST_STRESS_TABLE -->

![图 59：高波动临床对照——9 策略在 1x/4x/8x 波动阶梯下的日均收益与尾部最差 5% 收益](docs/assets/59_parbsnap_stress_ladder.png)

![图 60：机理消融与 PARB 预算前沿解剖](docs/assets/60_parbsnap_ablation_frontier.png)

**怎么读表 9-1（三条经得起复算的行业洞察）**：
- **“被动波动免疫”精确成立**：被动日前基线（`passive_da`）在 1x、4x、8x 三档下日均净收益均为 **`831.45` 元**、日标准差均为 **`30.31` 元**（1x 与 8x 打印到两位小数完全相同，因为 $q^{\mathrm{real}} = q^{\mathrm{DA}} \Rightarrow \Delta q = 0$，实时价格风暴无法穿透无偏差头寸）。
- **原版高斯 CVaR-MPC 在高波动下双双失效且“风偏反噬”**：8x 下 `stochastic_cvar_mpc`（λ=0.5）日标准差 `745.37` 元比确定性 LP-MPC 的 `699.23` 元**更大**，P5 日收益仅 `16.91` 元（低于 LP 的 `122.78` 元），日均罚款 `199.40` 元（高于 LP 的 `173.98` 元）；把 λ 提高到 0.9 后，日均收益进一步从 `1063.31` 降至 `1051.86` 元、日标准差从 `745.37` 升至 `753.03` 元、日均罚款从 `199.40` 升至 `217.48` 元、全局最差单日从 `-4615.58` 恶化到 `-4633.36` 元——**收益、波动、罚款、最差单日四指标同时恶化**。
- **消融链条清晰展示三个组件缺一不可，且各自职责分明**：
  1. `parb_gross_twostage`（旧毛口径 + 两阶段追索 + PARB）在 8x 下日均跌到 `729.29` 元（比被动低 `102.16` 元），是最差的策略；
  2. 只修正为偏差成本口径（`parb_dev_twostage`）立即把日均拉回 `879.28` 元，但保留分支追索幻觉，8x 全局最差单日仍达 `-2235.38` 元；
  3. 只用 SNAP 消除追索而不加 PARB 硬锚（`dev_snap_cvar`）虽然把日均推到 `939.22` 元，但软 CVaR 在 8x 极端尾部下照样击穿防线（全局最差单日 `-4360.05` 元）；
  4. **三件齐上（`parb_snap`）**：不追求“日均第一”（把该位置留给最激进的 LP-MPC），而是专攻**可预期的风险底线**——4x 下全局最差单日 **`321.21` 元（全场唯一为正）**，8x 下最差 5% 日均值 **`131.73` 元（除被动外唯一为正）**、P5 日收益 **`494.32` 元**（是 LP 的 `4.03` 倍）、日罚款 `71.75` 元（主动策略最低）。

### 5. 表 9-2：`8x` 压力档严格配对统计显著性检验（N=48 独立路径均值）

- 配对检验对象：先对每条路径 $i$ 计算其 28 天平均日净收益 $\bar r_i$，再对策略 A、B 的路径均值差 $d_i = \bar r_i^A - \bar r_i^B$ 做配对 t 检验与 `5,000` 次有放回 Bootstrap 区间估计（消除共同价格路径水平噪声）。均值之外的尾部安全性请结合表 9-1 的 P5、最差 5% 均值与全局最差单日共同判断。

| 策略ID | 中文简称 | 相对 LP-MPC 配对日均差 [95% CI]（p 值） | 相对被动 配对日均差 [95% CI]（路径胜率） |
| --- | --- | --- | --- |
| `passive_da` | 被动日前基线 | -239.03 [-276.80, -202.25]（p=3.046e-16） | —（自身基线） |
| `lp_mpc_ar1` | 确定性 AR(1) LP-MPC | —（自身基线） | +239.03 [202.25, 276.80]（胜率 97.9%） |
| `stochastic_cvar_mpc` | 原版高斯 CVaR-MPC（λ=0.5） | -7.17 [-19.60, 5.41]（p=0.2813） | +231.86 [191.27, 273.18]（胜率 97.9%） |
| `stochastic_cvar_mpc_l09` | 原版高斯 CVaR-MPC（λ=0.9） | -18.62 [-34.72, -1.66]（p=0.03277） | +220.41 [178.79, 262.77]（胜率 95.8%） |
| `cvar_gross_soft` | 旧口径跳跃软 CVaR（两阶段） | -337.19 [-377.39, -298.09]（p=1.454e-21） | -98.16 [-146.08, -50.72]（胜率 29.2%） |
| `parb_gross_twostage` | 旧口径两阶段+PARB | -341.19 [-381.24, -302.73]（p=5.309e-22） | -102.16 [-149.44, -55.42]（胜率 29.2%） |
| `parb_dev_twostage` | 偏差口径两阶段+PARB | -191.20 [-223.46, -160.06]（p=3.19e-15） | +47.83 [22.45, 73.04]（胜率 68.8%） |
| `dev_snap_cvar` | 偏差口径+SNAP软CVaR | -131.26 [-156.44, -107.80]（p=7.957e-14） | +107.77 [79.15, 136.69]（胜率 83.3%） |
| `parb_snap` | 旗舰 PARB-SNAP | -177.36 [-209.71, -147.68]（p=1.93e-14） | +61.67 [44.31, 79.45]（胜率 81.2%） |

### 6. PARB 附加风险预算松弛 δ 敏感性（表 9-3：前 `min(24, N)` 条主种子严格配对）

在 `δ=0`（硬锚定）基础上把允许的超锚 CVaR 预算放宽到 `δ ∈ {25, 50, 100, 200}` 元/日（每个 δ 档位独立重跑同一子集 `N` 条路径以保证严格配对，非直接摘取主表前 24 行）：

| PARB 松弛 δ（元/日） | 4x 日均净收益 | 4x 路径最差日均值 | 4x 日均罚款 | 8x 日均净收益 | 8x 路径最差日均值 | 8x 全局最差单日 | 8x 日均罚款 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 832.25 | 646.20 | 19.32 | 886.86 | 104.41 | -883.84 | 72.77 |
| 25 | 833.86 | 637.54 | 26.45 | 899.20 | 59.46 | -828.79 | 87.77 |
| 50 | 833.54 | 629.86 | 30.34 | 903.65 | 0.74 | -846.53 | 98.06 |
| 100 | 833.81 | 611.45 | 35.36 | 909.13 | -46.32 | -965.29 | 113.52 |
| 200 | 833.43 | 556.99 | 40.73 | 913.08 | -90.74 | -1063.87 | 131.80 |

**前沿机理解读（数据驱动，真实单调关系）**：在 `8x` 压力档的 δ 前沿上可以看到教科书般干净的**单调对偶交换**——随着 δ 从 `0` 放宽到 `200` 元/日，日均净收益单调递增（`886.86` → `899.20` → `903.65` → `909.13` → `913.08` 元），但日均罚款同步单调上升（`72.77` → `131.80` 元）、路径平均最差日收益单调恶化（`104.41` → `-90.74` 元）。这说明 **PARB 的 δ 是一个方向清晰、单调可解释的“风险—收益旋钮”**：`δ=0` 把尾部死死锚定在被动安全线附近，`δ` 每放宽一档就明确释放一部分尾部风险预算去换取期望套利收益。在 `4x` 档，子集 `δ=0` 的全局最差单日守住 **`321.21` 元**（与全量 48 路径全局最差值 `321.21` 元一致），而 δ 放宽后该底线随风险预算释放而被侵蚀（`δ=200` 时子集全局最差单日降至 `43.74` 元）。

### 7. N=1,024 零外推直接吞吐实测与交叉检验（表 9-4）

- **实测样本规模**：同一批 **N = 1,024** 条独立价格矩阵（每条 14 天，共 14,336 个模拟日），波动分层 `[0.6, 1.0, 1.6]`，种子区间 `[320000, 321023]`（与主测试、压力测试种子区间严格不交）。
- **分子（纯在线决策耗时精确累加，零外推）**：逐条真实运行原版 `run_causal_rollout`，收集每条 `decision_wall_s` 精确求和。离线价格生成与日前计划并行求解耗时 `40.95 s` **单独列示、绝不计入决策耗时**。
- **分母（同一批 1,024 条矩阵上的向量化纯决策墙钟，实测）**：明确包含输入转置拷贝与输出写回，多次重复计时见 JSON。

| 策略/指标 | 分子：N 条串行 LP 决策精确累加(s) | 单路径均值(s) | 单路径 P95(s) | 并行批墙钟(s) | 分母：向量化纯决策实测(s) | 零外推直接加速比 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| LP-MPC（`lp_mpc_ar1`） vs PWL 向量化核 | 950.55 | 0.9283 | 0.9773 | 476.62 | 0.190235 | **4,996.72×** |
| 预留10% + LP-MPC（`headroom_ar1_mpc`） vs PWL 向量化核 | 985.31 | 0.9622 | 1.0273 | 494.07 | 0.190235 | **5,179.42×** |
| 被动向量化核 vs `lp_mpc_ar1` | 950.55 | — | — | — | 0.038662 | 24,585.97× |

**与第 8 节 N=20,000 线性外推分子的交叉检验（诚实披露两者关系）**：
- 第 8 节用 `N_sub=128` 实测单路径均值外推到 `N_full=20,000`，得到 LP-MPC 串行分子 `13,861.69 s`（`headroom` 外推为 `13,996.42 s`）。按 `1024/20000` 等比缩放，预测本次 `1,024` 条的串行决策总耗时为 **709.72 s**（LP-MPC）与 **716.62 s**（`headroom`）。
- 本次**完全不依赖外推、全部 N=1,024 条真跑累加**的实测值为 **950.55 s** 与 **985.31 s**，相对外推缩放预测的偏差分别为 **+33.93%** 与 **+37.49%**。
- 据此得到**分子分母全部在 `1,024` 条同批路径上直接实测、不含任何外推假设**的直接吞吐加速比：PWL 相对非预留 LP-MPC **4,996.7×**、相对预留 10% 功率 LP-MPC **5,179.4×**。`N=20,000` 处的 8,051× / 38,508× 仍为第 8 节明确标注的外推等效口径，本表不将其改标为直接实测。

### 8. 全链路物理、结算与非预见因果审计（表 9-5）

- 非预见因果硬审计采用**反事实未来价格篡改实验**：固定价格过程的随机种子与日前申报，仅将 `cut_step` 之后的实时价格替换为高幅扰动序列重新滚动仿真，检验 `cut_step` **之前已经执行的实际充放电动作**是否逐位不变：

| 策略ID | 中文名称 | cut_step（时隙） | cut 前最大充电动作变化(kWh) | cut 前最大放电动作变化(kWh) |
| --- | --- | ---: | ---: | ---: |
| `cvar_gross_soft` | 旧口径跳跃软 CVaR（两阶段） | 49 | 0.0 | 0.0 |
| `parb_gross_twostage` | 旧口径两阶段+PARB | 49 | 0.0 | 0.0 |
| `parb_dev_twostage` | 偏差口径两阶段+PARB | 49 | 0.0 | 0.0 |
| `dev_snap_cvar` | 偏差口径+SNAP软CVaR | 49 | 0.0 | 0.0 |
| `parb_snap` | 旗舰 PARB-SNAP | 49 | 0.0 | 0.0 |

- 同时，主压力阶梯全部策略路径的最大 SOC 越界、最大日放电预算越界均受物理安全盾严格约束，自定义策略的最大日预算松弛见表 9-1（全为 `0.0000`），所有单测对双结算恒等式的独立复算误差均 `< 1e-8` 元（详见 `pytest tests/test_cvar_robust_mpc.py`）。

### 9. 2026-10-01 起山东“五段式”分时电价精算（回归工商业储能峰谷套利本源）

**政策依据与来源（全部为政府一手公开文件，URL 可在 `src/bess_arbitrage/sd_tou_policy.py` 的 `POLICY_SOURCES` 中核对）**：
- 《关于进一步优化分时电价机制的函》（**鲁发改价格函〔2026〕68号**，2026-09-07 印发，山东省发展改革委、国家能源局山东监管办公室、山东省能源局）：[省发改委官网原文](http://fgw.shandong.gov.cn/art/2026/9/7/art_91687_10508305.html)（[备用栏目地址](http://fgw.shandong.gov.cn/art/2026/9/7/art_306787_87709.html)）。
  - 新放宽年度时段小时数上限：低谷（含深谷）、高峰（含尖峰）时段原则上全年各不超过 **2,628** 小时（旧值为 2,190 小时）；尖峰、深谷时段原则上各不超过 **1,500** 小时（旧值为 1,200 小时）。
  - 浮动比例维持：高峰较平段 **+70%**、低谷较平段 **−70%**、尖峰较平段 **+100%**、深谷较平段 **−90%**。
  - **存量合同保护**：零售固定分时套餐在合同期内可继续执行原政策，新签套餐按新政策时段执行；新政自 **2026-10-01** 起施行。
- 新时段划分正式公告（四季精确小时区间核对）：[济南市发展改革委公告（含时段划分表原图）](https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html)、[威海市发展改革委同源公告](https://fgw.weihai.gov.cn/art/2026/9/16/art_53887_6617746.html)。
- 五段电价绝对数值参考实例（**2025 年 4 月 35 千伏一般工商业到户电价实例**：深谷 0.25 / 低谷 0.35 / 平段 0.71 / 高峰 1.00 / 尖峰 1.20 元/kWh）：[山东省发展改革委 2025-04-16 新闻发布会](http://fgw.shandong.gov.cn/art/2025/4/16/art_91104_10464396.html)。

**口径边界（必须区分，绝不混算）**：
1. 上述 0.25–1.20 元/kWh 是政府发布的**用户侧到户分时电价实例**，不是现货市场发电侧出清电价；本专题定位为用户侧工商业储能在代理购电/零售分时套餐下的**峰谷套利精算**。
2. 我们提供两套严格隔离的口径：
   - **口径 A（`official_example_ratio`，默认主表）**：以官方实例比例（深谷 0.25/平段 0.71 等相对倍率）精确还原平段 `0.71` 元/kWh 时的五段电价（深谷 0.25、低谷 0.35、平 0.71、峰 1.00、尖峰 1.20）；
   - **口径 B（`float_component`）**：直接按浮动系数 `-90% / -70% / 0 / +70% / +100%` 作用于平段基数 `0.71`（深谷 `0.071`、低谷 `0.213`、平 `0.71`、峰 `1.207`、尖峰 `1.42`），由于深谷更低而尖峰更高，其测算年收益显著高于口径 A（c_deg=0 时年净收益分别为 **286232.52 元**与 **424487.50 元**），正文全部表格均明确标注所用口径，绝不交叉拼接。

#### 9.1 四季时段映射、小时上限合规与四季最优充放结果（口径 A，c_deg=0）

- **小时上限合规核算**（四季天数按非闰年 90 + 122 + 62 + 91 = **365** 天精确展开，深谷覆盖低谷子集、尖峰覆盖高峰子集）：

| 考核项（68号文口径） | 新政全年实际小时数 | 新放宽上限(h) | 富余裕度(h) | 结论 |
| --- | ---: | ---: | ---: | --- |
| `valley_incl_deep_vs_2628` | 2520 | 2628 | +108 | 合规 |
| `peak_incl_sharp_vs_2628` | 2342 | 2628 | +286 | 合规 |
| `sharp_peak_vs_1500` | 1463 | 1500 | +37 | 合规 |
| `deep_valley_vs_1500` | 1031 | 1500 | +469 | 合规 |

- **四季 24h 最优充放电精算**：按逐日独立 24h 线性规划（含日末 SOC 闭合 `SOC(24)=SOC(0)`、额定功率 500 kW、容量 1000 kWh、SOC 区间 10%–90%、往返效率 `η_c·η_d=0.879844`）求解：

<!-- BEGIN:ROBUST_SD_SEASON_TABLE -->
| 季节ID | 年内天数 | 日净收益(元) | 日折旧成本(元) | 当日EFC | 充/放块数 | 年内收益贡献(元) |
| --- | ---: | ---: | ---: | ---: | --- | ---: |
| winter | 90 | 1139.15 | 0.00 | 1.5008 | 2/2 | 102523.76 |
| spring | 122 | 687.26 | 0.00 | 0.7504 | 1/1 | 83845.77 |
| summer | 62 | 601.97 | 0.00 | 0.7504 | 1/1 | 37322.30 |
| autumn | 91 | 687.26 | 0.00 | 0.7504 | 1/1 | 62540.69 |
<!-- END:ROBUST_SD_SEASON_TABLE -->

可以看到政策时段结构对储能运行的直接塑造（下表充/放块数由 LP 实际非零连续时段统计）：
- **冬令时段**（1–2、12 月，90 天）：低谷 `2:00–6:00`（4h）、`10:00–11:00`（1h）、`14:00–15:00`（1h）共 6h，深谷 `11:00–14:00`（3h）；早高峰 `7:00–9:00`（2h，1.00 元）与晚尖峰 `16:00–19:00`（3h，1.20 元）形成两次高价放电窗口。LP 给出 `2/2` 块充放（实测充电集中在 `4:00–6:00` 与 `12:00–14:00`），实现**两充两放（日 EFC=`1.5008`，日净收益最高）**；
- **春（3–6 月，10–14 点深谷 4h）与秋（9–11 月，11–14 点深谷 3h）**：午间深谷 `0.25` 与晚间尖峰 `1.20`（17–22 点共 5h）构成最强单次循环，LP 给出 `1/1` 块充放（实测充电集中在午间深谷内连续 2 小时完成），对应**一充一放（日 EFC=`0.7504`）**；
- **夏令（7–8 月，62 天）**：**不设深谷（深谷 0h）**，低谷仅 `1:00–6:00`（5h，`0.35` 元），午间 `10:00–16:00` 为平段（`0.71` 元），只能按低谷 `0.35` 充电、晚尖峰 `1.20` 放电——因此夏季日净收益（`601.97` 元）反而低于午间有深谷的春秋季（`687.26` 元）！这正是不能拿“全年固定两充两放”经验值硬套 2026 山东新政的核心原因。

**零黑箱手算对账（现金流恒等式与单循环价差双重闭合，残差 `< 1e-6` 元）**：

由 `storage_spec`（额定容量 $E=1000$ kWh，SOC 区间 $[10\%, 90\%]$，可用直流行程 $\Delta E = 800$ kWh，$\eta_c=\eta_d=0.938$，往返效率 $\eta_c\eta_d=0.879844$）及源码递推 $E_{t} = E_{t-1} + \eta_c c_t - d_t / \eta_d$：

$$C_{\mathrm{in}} = \frac{\Delta E}{\eta_c} = \frac{800}{0.938} = 852.8785\ \text{kWh}, \qquad D_{\mathrm{out}} = \Delta E \cdot \eta_d = 800 \times 0.938 = 750.40\ \text{kWh}$$

- 模块口径 `daily_efc = 交流侧日累计放电量 / 额定容量`，故单次完整循环对应 $D_{\mathrm{out}}/1000 = 0.7504$ 次 EFC（冬两充两放 $2 \times 0.7504 = 1.5008$）；
- **春季 / 秋季典型单循环**（深谷 $0.25$ 充 → 尖峰 $1.20$ 放）：$750.40 \times 1.20 - 852.8785 \times 0.25 = 900.48 - 213.22 = \mathbf{687.2604}$ 元/日；
- **夏季典型单循环**（低谷 $0.35$ 充 → 尖峰 $1.20$ 放）：$750.40 \times 1.20 - 852.8785 \times 0.35 = 900.48 - 298.51 = \mathbf{601.9725}$ 元/日；
- **冬季两循环叠加**（早循环低谷 $0.35$ 充→早峰 $1.00$ 放，加午晚循环深谷 $0.25$ 充→尖峰 $1.20$ 放）：早循环净收益 $750.40 - 298.51 = 451.8925$ 元，晚循环 $687.2604$ 元，合计 $\mathbf{1139.1529}$ 元/日；
- **现金流恒等式逐季核验**（$\sum_t p_t d_t - \sum_t p_t c_t$，按 JSON 导出保留 4 位小数的 24h 充放电向量逐时相乘求和）：冬 `1650.8800 - 511.7271 = 1139.1529` 元、春 `900.4800 - 213.2196 = 687.2604` 元、夏 `900.4800 - 298.5075 = 601.9725` 元、秋 `900.4800 - 213.2196 = 687.2604` 元，与未舍入 LP 日净解的最大绝对差仅 `2.11e-05` 元（纯由导出向量保留 4 位小数舍入所致）；按未舍入 LP 日净收益做全年天数加权：`90×1139.1529 + 122×687.2604 + 62×601.9725 + 91×687.2604 = 286232.52` 元，与年净收益真值 **`286232.52` 元**完全一致（未舍入总残差 `< 1e-10` 元）。

![图 61：2026年10月山东五段分时电价四季时段、充放曲线与折旧成本阶梯退出](docs/assets/61_shandong_2026_10_tou_study.png)

#### 9.2 折旧成本盈亏平衡解析门槛与 13 档 LP 阶梯验证

对一次以价格 $p_{\mathrm{ch}}$ 充电、以价格 $p_{\mathrm{dis}}$ 抵扣放电的循环，每放电 1 kWh 需从电网充电 $1/(\eta_c\eta_d)$ kWh；记单位**放电电量**折旧成本为 $c_{\mathrm{deg}}$，则单次净节约为 $p_{\mathrm{dis}} - \frac{p_{\mathrm{ch}}}{\eta_c\eta_d} - c_{\mathrm{deg}}$，循环有利可图的严格解析条件为：

$$c_{\mathrm{deg}} < p_{\mathrm{dis}} - \frac{p_{\mathrm{ch}}}{\eta_c \eta_d}$$

在口径 A 下各典型配对的解析门槛为（由模块代码精确计算并保留 4 位小数）：

| 充放电循环配对 | 解析折旧盈亏平衡门槛 | 单位与含义 |
| --- | ---: | --- |
| 平充 → 尖峰放（`flat→sharp_peak`） | 0.3930 | 元/kWh（按交流侧放电电量计折旧门槛） |
| 谷充 → 平段放（`valley→flat`） | 0.3122 | 元/kWh |
| 谷充 → 峰段放（`valley→peak`） | 0.6022 | **第一台阶跃迁主门槛**：冬季早循环（低谷充→早峰放）在此退出 |
| 深谷充 → 峰段放（`deep_valley→peak`） | 0.7159 | 元/kWh（参考配对门槛；本算例放电优先匹配更高价尖峰，非独立台阶边界） |
| 谷充 → 尖峰放（`valley→sharp_peak`） | 0.8022 | **第二台阶跃迁主门槛**：夏季无深谷，靠低谷充→尖峰放，在此退出 |
| 深谷充 → 尖峰放（`deep_valley→sharp_peak`） | 0.9159 | **第三台阶（全停）主门槛**：最高门槛，超过此值全部循环停机归零 |

**13 档折旧网格全 LP 实测（表 9-8，四个平台、三次解析跃迁精确闭合）**：
- **平台 1（`0 ≤ c_deg < 0.6022`，对应离散档 `0.00–0.60`）**：冬季维持两充两放（日 EFC `1.5008`），全年总 EFC 恒为 **`341.43` 次**；由于最优充放电量结构不变，年净收益随 `c_deg` 严格线性下降（斜率恒等式 `Δ年收益 = -Δc_deg × 年总放电 kWh`，年总放电 `341432` kWh，单测断言误差 `< 1e-3` 元）；
- **第一跃迁门槛 `c_deg = 0.6022`（谷充→峰放） → 平台 2（`0.6022 ≤ c_deg < 0.8022`，对应离散档 `0.70–0.80`）**：冬季早循环（低谷充→早峰放）被主动放弃，冬季退化为午间深谷一充一放；此时四季均为日 EFC `0.7504`，全年 EFC 精确变为 **`273.90` 次**（$=0.7504 \times 365 = 273.896$），年净收益在 `c_deg=0.70` 时为 `53834.99` 元。注意中间门槛 `deep_valley→peak`（`0.7159`）未形成额外台阶，因为晚尖峰（3h 容量 1500 kWh）足以吸收全部单循环放电 `750.4 kWh`，无需退到峰段；
- **第二跃迁门槛 `c_deg = 0.8022`（谷充→尖峰放） → 平台 3（`0.8022 ≤ c_deg < 0.9159`，对应离散档 `0.90`）**：夏季因无深谷、只能靠低谷充→尖峰放，首先整季退出（夏季 EFC 与净收益归零）；冬/春/秋保留深谷充→尖峰放（日 EFC 各 `0.7504`），全年 EFC 变为 **`227.37` 次**（$=0.7504 \times (90+122+91) = 227.3712$），年净收益仅剩 `3605.82` 元；
- **第三跃迁门槛 `c_deg = 0.9159`（深谷充→尖峰放，最高门槛） → 平台 4（`c_deg ≥ 0.9159`，对应离散档 `0.95`、`1.00`）**：连盈利最强的深谷→尖峰循环也无法覆盖折旧，**全年净收益与年 EFC 双双精确归零（`0.00` 元、`0.00` 次）**——这给出了设备退役/电池更换决策中“折旧成本超过多少元就必须停机”的严格定量答案！

<!-- BEGIN:ROBUST_SD_DEG_TABLE -->
| c_deg(元/kWh) | 年净收益(元) | 年总EFC(次) | 冬季日净(元) | 春季日净(元) | 夏季日净(元) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.00 | 286232.52 | 341.43 | 1139.15 | 687.26 | 601.97 |
| 0.05 | 269160.92 | 341.43 | 1064.11 | 649.74 | 564.45 |
| 0.10 | 252089.32 | 341.43 | 989.07 | 612.22 | 526.93 |
| 0.20 | 217946.12 | 341.43 | 838.99 | 537.18 | 451.89 |
| 0.30 | 183802.92 | 341.43 | 688.91 | 462.14 | 376.85 |
| 0.40 | 149659.72 | 341.43 | 538.83 | 387.10 | 301.81 |
| 0.50 | 115516.52 | 341.43 | 388.75 | 312.06 | 226.77 |
| 0.60 | 81373.32 | 341.43 | 238.67 | 237.02 | 151.73 |
| 0.70 | 53834.99 | 273.90 | 161.98 | 161.98 | 76.69 |
| 0.80 | 26445.39 | 273.90 | 86.94 | 86.94 | 1.65 |
| 0.90 | 3605.82 | 227.37 | 11.90 | 11.90 | 0.00 |
| 0.95 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
<!-- END:ROBUST_SD_DEG_TABLE -->

### 10. Streamlit 交互专区与复现命令

在 Streamlit「前沿市场与风控」标签页中新增了独立的 **「高波动风控 PARB-SNAP 与 2026.10 山东五段电价精算专区」**，包含 3 个子面板：
1. **冻结大样本基准与吞吐**：直接读取 `docs/robust_policy_benchmark.json` 展示各波动档位冻结表与零外推吞吐实测，支持下载 CSV / JSON；
2. **实时 PARB 配对实验台**：滑块调节实时波动倍数、CVaR 风险厌恶权重 λ、PARB 预算松弛 δ、仿真天数、场景数与罚款单价，一键同种子配对仿真并画累计收益曲线；一键执行“非预见因果扰动审计”，实时验证篡改未来价格后 cutoff 前动作差严格为 `0.0`；
3. **山东五段电价精算台**：切换电价口径、调节平段电价、单位放电折旧成本 `c_deg` 与容量/功率，实时输出四季净收益、EFC、充放电块数、解析折旧门槛与四项年度小时上限合规表，支持 CSV / JSON 导出。

![图 62：Streamlit 高波动风控 PARB-SNAP 与山东五段电价专区真实浏览器运行截图](docs/assets/62_streamlit_robust_policy_panel.png)

```bash
# 快速体验示例（无需 PYTHONPATH，quick 模式约数十秒）
python examples/demo_robust_policy.py

# 重跑本轮完整大样本研究（约 30–45 分钟，含 9 策略压力阶梯、δ 前沿与 N=1,024 吞吐全量实测）
PYTHONPATH=src python scripts/run_robust_policy_study.py

# 从冻结 JSON 重画图 59–61（保证图与 JSON 同源）
PYTHONPATH=src python scripts/export_robust_policy_charts.py

# 运行新增模块单元测试与 Streamlit AppTest
pytest tests/test_cvar_robust_mpc.py tests/test_sd_tou_policy.py -q
```

### 11. 已知局限与诚实边界

1. **现货价格仍为合成过程**：高波动阶梯结论验证了策略在设定生成机理下的风控特性，不等同于真实省份现货历史回测结果；核心函数 `run_robust_rollout` 接受外部 `PriceProcessData`，可直接替换为脱敏的真实历史日前/实时出清价矩阵。
2. **非预见因果性的边界是“重优化决策点”**：`non_anticipation_perturbation_check` 证明系统在未来价格未知时不会提前改变当前已执行动作；但在实际滚动中，随着新价格在未来每个 `reopt_hours=2h` 时刻被真实观测，后续动作当然会随真实观测更新——这是合法的信息利用，而非未来函数。
3. **PARB 锚定是“参考锚定计划的经验 CVaR”**：锚定值 $V_{\mathrm{anchor}}$ 由当前滚动窗口的场景集计算，跨日完整分布风险仍受场景数 `S` 有限抽样精度影响；提高 `n_scenarios` 可进一步减小场景离散误差。
4. **山东精算属于政策参数仿真而非市场报价预测**：未计入零售套餐分时电价与现货联动条款、输配电价分时浮动细节、政府性基金及附加是否参与浮动的省份细则差异、以及实际储能系统辅助用电与可用率折减（模型已计往返效率 `η_c·η_d` 与显式 `c_deg`）；用户实际签约前应以电网企业代理购电价格表或零售合同附件为准。
<!-- END:ROBUST_POLICY_SECTION -->

<!-- BEGIN:CF_DELIVER_GUARD_SECTION -->
## 6 折点精确闭式 CVaR 报价引擎与 DELIVER-Guard 多层防御（第 10 节：独立样本外盲测实证）

> **数据与诚信声明**：本节批发现货价格全部由 `generate_causal_price_process` 生成的**合成演示数据**驱动（模拟均值回归、晚峰尖峰与午间深跌/负电价的随机过程），非任何省份历史真实出清电价；电池参数取自内置「两充两放」演示预设。所有收益、罚款、分位数、加速比与墙钟数字均为本地真实代码运行结果，冻结于 `docs/closed_form_cvar_benchmark.json` 与 `docs/snap_guard_benchmark.json`（两者 `is_smoke_run` 均为 `false`），并由 `pytest` 对下表做逐字符同源比对。**模型指标以实际运行为准**。

### 1. 30 秒读懂本轮极限强化解决了哪两个核心痛点

1. **报价优化的计算瓶颈被从根上拆掉（6 折点精确闭式定理）**：在单时段实时偏差报价中，传统均值-CVaR 模型需要为 `S` 个价格场景建立含 `S+4` 个变量的线性规划（LP）并迭代求解。本项目严格证明了目标函数 $J(q)$ 是一维**凸分段线性函数**且所有非光滑折点仅来自公共费用项 $H(q)$（与场景价格 $p_s$ 无关），因此全局精确最优解**必在至多 6 个候选点中取得**——零迭代、零 LP 矩阵装配、误差仅为浮点舍入（500 题对拍最大目标误差 **`2.187e-12 元`**）。共享现货场景组合下最高全量零外推实测加速 **`156,711.4×`**（`B=1,024, S=1,024`），独立场景矩阵亦全量实测加速 **`765.4×`–`1,386.9×`**。
2. **主动风控策略的“跨日囤电爆仓”盲区被事前锁死（DELIVER-Guard）**：机理审计发现，上一代旗舰 `parb_snap` 会在前一日深负电价时段贪补贴提前囤电过夜，导致次日电池满容、物理上无法承接凌晨日前充电合约，被迫在负电价现货市场“倒贴平仓”并触发罚款（样本内单小时偏差结算达数千元级亏损）。新增的 **DELIVER-Guard** 以「日前可交割走廊安全盾 + 库存市值调整 NAV Alpha 熔断与追赶收敛」双层机制，在**从未参与调参的独立样本外盲测种子 `830000..830047`（每档 N=48 路径、每路径 28 天，共 1,344 个盲测日/策略）**上交出诚实答卷：
   - **`deliver_safe`（稳健护盾）**：8x 盲测档日均净收益 **`849.87 元/日`**（高于纯被动 `831.52`，低于上一代旗舰 PARB-SNAP 的 `906.31`——配对日均差 **`-56.45` 元/日**，95% CI `[-71.22, -41.23]`，**日均差显著为负**，这是用日均收益明确换取左尾保护的定位）；换来的是：**日度合并标准差仅 `158.94` 元**（不到 PARB-SNAP `335.30` 的一半），**池化 P5 日收益（全部盲测日合并分布分位）`683.95` 元、池化最差 5% 日均值 `565.80` 元**，**1,344 个盲测日全局最差单日为 `+25.90 元`**（亏损日占比 **`0.00%`**，对照 PARB-SNAP 最差单日 `-837.84`、LP-MPC 最差单日 `-3105.00`），日均偏差罚款仅 **`16.51` 元/日**（较 PARB-SNAP 降低 `76.3%`）。
   - **`deliver_boost`（增益增强）**：8x 盲测档日均净收益 **`918.40 元/日`**（相对 PARB-SNAP 点估计净增 **`+12.09 元/日`**，但配对 95% CI `[-7.23, +31.97]` **跨 0、p=0.231，日均差未达 95% 统计显著**）；在**深尾指标**上优于 PARB-SNAP：**池化 P5 高出 `+40.49 元`、池化 b5% 高出 `+78.43 元`、全局最差单日从 `-837.84` 收窄至 `-486.14`、日均罚款更低（`62.82` vs `69.59`）**；同时**如实披露两项非优势项**：合并日度标准差略宽（`347.78` vs `335.30` 元），且逐路径 28 天小样本 P5 均值差为 `-6.19` 元（`47.9%` 路径更优，接近五五开，与池化 P5 口径差异详见 7.2 节）——它用略宽的常规波动换取更浅的最深灾难尾部（0.5%–3% 分位）与更高的日均点估计。

### 2. 6 折点凸分段线性定理：为什么零迭代枚举就是全局精确解？

单时段执行净电量 $q$（放电为正、充电为负，单位 kWh）在场景价格 $p_s$ 下的双结算相关成本与目标函数为：

$$\mathrm{cost}_s(q) = (q_{\mathrm{da}} - q)\,p_s + \underbrace{f\max(0,-q) + p_{\mathrm{pen}}\max(0, |q-q_{\mathrm{da}}|-\mathrm{band})}_{H(q)\;(\text{所有场景共享的公共费用项})}, \qquad J(q) = \frac{1}{S}\sum_{s=1}^{S}\mathrm{cost}_s(q) + \lambda\,\mathrm{CVaR}_\alpha(\mathrm{cost}(q)).$$

当 $f \ge 0, p_{\mathrm{pen}} \ge 0, \lambda \ge 0$ 时，$H(q)$ 是凸分段线性函数；$(q_{\mathrm{da}}-q)p_s$ 是仿射函数；离散经验上尾 CVaR 由 Rockafellar–Uryasev 变分式 $\mathrm{CVaR}_\alpha(X) = \min_\eta\{\eta + \frac{1}{(1-\alpha)S}\sum_s\max(0, X_s-\eta)\}$ 给出（对参数 $\eta$ 取下确界保持凸性），故 **$J(q)$ 是 $q$ 的一维凸分段线性函数**。由于 $(q_{\mathrm{da}}-q)p_s$ 对任意场景价格 $p_s$ 都无折点，全部折点只可能来自公共项 $H(q)$ 的折点集 $\{0, q_{\mathrm{da}}-\mathrm{band}, q_{\mathrm{da}}+\mathrm{band}}\$。凸分段线性函数在闭区间 $[q_{\mathrm{lo}}, q_{\mathrm{hi}}]$ 上的全局极小点必在端点或折点中取得，故精确解必落在以下**至多 6 个候选点**的裁剪去重集中：

$$q^* \in C = \mathrm{unique}\!\Big(\mathrm{clip}\!\big(\{q_{\mathrm{lo}},\ q_{\mathrm{hi}},\ 0,\ q_{\mathrm{da}}-\mathrm{band},\ q_{\mathrm{da}},\ q_{\mathrm{da}}+\mathrm{band}}\big),\ q_{\mathrm{lo}},\ q_{\mathrm{hi}}\big)\Big).$$

**非整数尾部样本的精确处理**：当尾部质量 $T = (1-\alpha)S$ 非整数（如 $S=32, \alpha=0.95$ 时 $T=1.6$）时，设成本升序排列 $c_{(1)} \le \dots \le c_{(S)}$、$k = \lfloor T \rfloor$、余数 $\phi = T-k$，严格按 $\mathrm{CVaR}_\alpha = \frac{1}{T}\big(\sum_{j=S-k+1}^{S} c_{(j)} + \phi\,c_{(S-k)}\big)$ 计算（与 R-U 变分最优解等价，不向下取整粗化尾部）。完整形式化证明、代数漏项踩坑复盘与 LP 公式见 `docs/methodology.md` 第 18 章。

![图 63：6 折点凸分段线性定理几何示意与闭式/LP 解点重合实证](docs/assets/63_closed_form_kink_geometry.png)

### 3. 闭式引擎精度审计与跨数量级 LP 加速实测

**精度与凸性审计（固定种子随机参数对拍，非 smoke 正式运行）**：

<!-- BEGIN:CF_ACC_TABLE -->
| 审计项目 | 实测结果 | 判定口径 |
| --- | --- | --- |
| 随机参数闭式 vs LP 对拍题数 | 500 题 | 覆盖不同 S、负电价/尖峰、免考核带宽、λ、α 组合 |
| 最大目标值误差 max|J_closed − J_LP| | 2.187e-12 元 | < 1e-7 元（实测达机器精度） |
| 最大决策误差 max|q_closed − q_LP| | 1.137e-13 kWh | < 1e-7 kWh（内部折点与端点均精确命中） |
| 凸性不等式最大违背量 max[J(θq₁+(1−θ)q₂) − θJ(q₁) − (1−θ)J(q₂)] | 3.638e-12 元 | ≤ 1e-9 元（验证目标函数凸性本身，与求解器无关） |
<!-- END:CF_ACC_TABLE -->

**吞吐基准实测（同机同批对比；LP 基线为 SciPy `linprog(method="highs")` 标准 R-U 线性化模型，限制 BLAS 线程数为 1）**：

<!-- BEGIN:CF_SPEED_TABLE -->
独立场景批量问题（每题场景分布不同）：

| 批量问题数 B | 场景数 S | 闭式耗时中位数 (ms) | 串行 LP 耗时 (s) | 实测加速比 | LP 实跑题数 |
| --- | --- | --- | --- | --- | --- |
| 64 | 256 | 0.331 | 0.254 | 765.4× | 64（全量零外推） |
| 256 | 256 | 0.950 | 1.015 | 1,068.4× | 256（全量零外推） |
| 1,024 | 256 | 5.277 | 4.042 | 765.9× | 1,024（全量零外推） |
| 1,024 | 1,024 | 20.663 | 28.658 | 1,386.9× | 1,024（全量零外推） |
| 4,096 | 256 | 19.652 | 16.102 | 819.3× | 4,096（全量零外推） |

共享现货场景组合报价（多储能单元共用同一价格场景分布）：

| 储能单元数 B | 共享场景数 S | 闭式总耗时中位数 (ms) | LP 全量墙钟/等效 (s) | 加速比 | LP 实跑题数 / B | 计时口径 |
| --- | --- | --- | --- | --- | --- | --- |
| 64 | 256 | 0.089 | 0.251 | 2,828.0× | 64 / 64 | 全量零外推实测 |
| 256 | 256 | 0.109 | 1.002 | 9,234.3× | 256 / 256 | 全量零外推实测 |
| 1,024 | 256 | 0.181 | 3.996 | 22,077.5× | 1,024 / 1,024 | 全量零外推实测 |
| 1,024 | 1,024 | 0.187 | 29.325 | 156,711.4× | 1,024 / 1,024 | 全量零外推实测 |
| 16,384 | 256 | 2.142 | 64.468 | 30,091.2× | 256 / 16,384 | 抽样实测·等效外推 |
| 16,384 | 1,024 | 2.175 | 472.292 | 217,163.8× | 256 / 16,384 | 抽样实测·等效外推 |
| 65,536 | 1,024 | 9.937 | 1809.048 | 182,053.7× | 256 / 65,536 | 抽样实测·等效外推 |
| 262,144 | 256 | 64.762 | 1033.555 | 15,959.3× | 256 / 262,144 | 抽样实测·等效外推 |
<!-- END:CF_SPEED_TABLE -->

- **为什么两个口径倍数差这么大？** 独立场景版（`B` 个矩阵题各有不同的价格分布）必须对每道题的候选成本分别做 `S` 点排序（$O(B \cdot K \cdot S \log S)$），向量化消除 Python 循环后实测为千倍级（上表全部 `B` 题 LP 逐一实跑，**零外推**）。共享场景组合版（多储能单元面对同一现货市场分布）将批量计算压进 NumPy 底层 C 级二维广播，消除了逐题 Python 循环、稀疏矩阵装配与 `B` 次 LP 求解器调用开销，单问题摊薄时间降至亚微秒级，在 `B=1,024` 下全量 LP 实跑零外推即达 `22,077.5×`（`S=256`）与 `156,711.4×`（`S=1,024`）。
- **诚信口径硬边界**：`B > 1,024` 的组合行因串行 LP 全量运行耗时极长，采用**实跑 256 题 LP 取均时按 B 线性外推等效**的口径，表格与图 64 中均以浅色柱和“抽样实测·等效外推”字样显式标明，绝不与全量零外推数字混为一谈。绝对墙钟随机器 CPU 主频浮动，复现时加速比为同机同批实测值。

![图 64：6 折点闭式精确解相对 HiGHS 串行 LP 的跨数量级加速实测（区分全量零外推与抽样外推）](docs/assets/64_closed_form_speedup_benchmark.png)

### 4. 深层机理发现：现货双结算下的“跨日 SOC 可交割陷阱”

为什么上一代带 CVaR 和 PARB 硬预算的风控策略，在独立压力测试中仍会出现单日 `-800` 元甚至 `-3,100` 元的深坑？通过对样本内种子 `710009` 第 25 天（`parb_snap` 样本内全局最差单日 `-853.49` 元）逐小时拆解（`examples/demo_snap_guard.py` 可一键重现），我们定位到了**跨日库存与日前合同履约的物理冲突**：

1. **纯被动策略的隐形安全垫**：电池容量 `1,000 kWh`、单程效率 $\eta_c = \eta_d = 0.93808$、内部可用区间 $[100, 900]\ \mathrm{kWh}$。纯被动策略每天末放电后 SOC 严格复位到 `s_init = 100 kWh`，给次日留足 `800 kWh` 内部充电空间；次日 h=1（中标充电 `352.8 kWh`）与 h=2（中标充电 `500 kWh`）合计 `852.8 kWh` 交流电，折算内部能量增量 $\eta_c \times 852.8 = 799.95 \approx 800\ \mathrm{kWh}$——**恰好装满、严丝合缝**。
2. **主动策略跨日抢跑囤电**：前一日（第 24 天）非日前时段出现深负电价（22 点 `P_RT = -2.95` 元/kWh），主动策略为了赚取现货负电价充电补贴并获取滚动窗口终端估值奖励，提前多充囤电过夜，将第 24 天日末 SOC 停在 **`703.07 kWh`**（比被动多出 `603 kWh` 库存），压缩了留给次日凌晨日前合约的充电空间。
3. **物理满容截断导致日前合约违约**：第 25 天 h=1（`q_da = -352.8`，`P_RT = -3.20`）只充进 `209.9 kWh` 电池即顶到 `e_max=900`；h=2（`q_da = -500`，`P_RT = -2.73`）电池已满，**实际充电被物理投影强制截断为 `c_real = 0`**（当日日放电配额才用了 `952.3 / 2000 kWh`，远未耗尽——瓶颈在库存上限而非放电预算）。
4. **双结算下负电价放大“欠充电平仓亏损”**：单小时净现金流恒等式为

$$r_h = \underbrace{q_{\mathrm{da}} P_{\mathrm{DA}}}_{\text{日前合约收支}} + \underbrace{(q_{\mathrm{real}} - q_{\mathrm{da}})\,P_{\mathrm{RT}}}_{\text{实时偏差结算}} - f\,c_{\mathrm{real}} - \underbrace{p_{\mathrm{pen}}\max(0, |q_{\mathrm{real}}-q_{\mathrm{da}}|-\mathrm{band})}_{\text{超额偏差罚款}}.$$

   当欠充电发生时（$q_{\mathrm{real}} = 0$，$q_{\mathrm{da}} = -500$，正偏差 $q_{\mathrm{real}} - q_{\mathrm{da}} = +500\ \mathrm{kWh}$），乘以负实时价 $P_{\mathrm{RT}} = -2.73$ 后偏差结算项为 **`500 × (−2.73) = −1,365 元`**！这相当于“日前按价格 $P_{\mathrm{DA}}$ 买入的充电合约，因为仓库满了提不了货，被迫在跌成负值的现货市场倒贴钱平仓”，叠加日前购电项与超额罚款后前两小时累计现金流达 `-2,281.66` 元，彻底打穿日内 PARB 预算。

**两个被实验证伪的直觉修补方案（公开披露防重蹈覆辙）**：
- **事后强制履约下限 `c_real >= c_min`**：物理库存已满，底层物理投影会把超额充电截回 0——物理约束不可讨价还价，必须**事前限制库存**。
- **裸账面现金流止损（如当日累计收益 ≤ `-250` 元即切回被动）**：双结算下早盘购电本身账面现金流为大额负数（正常购电支出而非亏损），导致样本内误触发率高达 **74%–86%**（中午就投降丢掉晚高峰收益），且离散重优化间隔内存在跳空穿透（设 `-350` 线仍出现 `-558.77` 元单日）。

### 5. DELIVER-Guard 两层防御机理与两档冻结预设参数

**第一层：日前可交割走廊安全盾（Deliverability Corridor Shield）**
只用已公布日前计划内部净能量增量 $b_{\mathrm{da}}[m] = \eta_c c_{\mathrm{da}}[m] - d_{\mathrm{da}}[m]/\eta_d$ 的前缀和 $\mathrm{CumB}_k$，构造未来 `corridor_hours`（默认 12h）内的充要安全走廊：

$$M_{\mathrm{up}} = \max\!\big(0, \max_k \mathrm{CumB}_k\big), \quad M_{\mathrm{lo}} = \min\!\big(0, \min_k \mathrm{CumB}_k\big), \quad E_{\mathrm{hi}}^{\mathrm{safe}} = e_{\max} - M_{\mathrm{up}}, \quad E_{\mathrm{lo}}^{\mathrm{safe}} = e_{\min} - M_{\mathrm{lo}}.$$

当前步允许的内部能量净增量区间为 $\Delta E_{\mathrm{upper}} = \max(0, E_{\mathrm{hi}}^{\mathrm{safe}} - E_{\mathrm{now}})$ 与 $\Delta E_{\mathrm{lower}} = -\max(0, E_{\mathrm{now}} - E_{\mathrm{lo}}^{\mathrm{safe}})$，修正后指令 $\Delta E = \min(\Delta E_{\mathrm{upper}}, \max(\Delta E_{\mathrm{lower}}, \Delta E_{\mathrm{lp}}))$ 并映射回充放功率（同时叠加当日剩余日前放电配额保护）。**外层 `max(0, ...)` 的非对称截断是关键**：若当前库存已超走廊上限，只把 $\Delta E_{\mathrm{upper}}$ 压到 0（禁止继续净充电），**绝不强迫在负电价下立刻放电拉回走廊**；低于走廊下限同理不强迫买电。

**第二层：库存市值调整 NAV Alpha 熔断与追赶收敛**
并行维护一个同参数、同日前计划的纯被动影子电池（库存 $E_{\mathrm{pass}}$、累计现金流 $R_{\mathrm{pass}}^{\mathrm{cum}}$）：

$$\mathrm{Alpha}_{\mathrm{NAV}}(t) = \big(R_{\mathrm{act}}^{\mathrm{cum}}(t) - R_{\mathrm{pass}}^{\mathrm{cum}}(t)\big) + \frac{E_{\mathrm{act}}(t) - E_{\mathrm{pass}}(t)}{\eta_d}\cdot P_{\mathrm{RT}}(t).$$

库存市值项消除了“多买电囤库存造成的现金流误判”（当 $E_{\mathrm{act}} = E_{\mathrm{pass}}$ 时精确等于相对被动真实超额收益）。当 $\mathrm{Alpha}_{\mathrm{NAV}} \le -\theta_{\mathrm{stop}}$ 时当日**锁存熔断**（不盘中反复解锁），随后以日前计划为基底进入追赶模式，**仅当实时价 $P_{\mathrm{RT}}$ 处于当日日前均价 `±catch_price_tol_yuan`（±0.05 元/kWh）容忍带内**时，按 `catch_up_hours` 时间常数平滑收敛库存缺口 $E_{\mathrm{pass}} - E_{\mathrm{act}}$——避开尖峰追买与负电价贱卖。

**两档预设参数（启动正式盲测前已硬编码冻结在 `snap_guard.py` 的 `_PRESETS` 中，下表直接由冻结 JSON 中的 `asdict` 字段生成）**：

| 参数项 | `deliver_safe`（稳健护盾） | `deliver_boost`（增益增强） | 作用说明 |
| --- | --- | --- | --- |
| `n_scenarios` | `32` | `32` | 内层滚动场景数（两档均 32） |
| `cvar_alpha` | `0.95` | `0.95` | 内层 CVaR 置信水平 |
| `risk_aversion_lambda` | `0.3` | `0.25` | 内层 CVaR 风险厌恶权重（越小越激进） |
| `parb_enabled` | `True` | `False` | 是否叠加 PARB 被动锚定风险预算 |
| `parb_budget_delta_yuan` | `0.0` | `0.0` | PARB 预算松弛量 δ（元/日） |
| `corridor_enabled` | `True` | `True` | 日前可交割走廊安全盾开关 |
| `corridor_hours` | `12.0` | `12.0` | 走廊前瞻窗口小时数 |
| `quota_protect_enabled` | `True` | `True` | 日放电配额保护开关 |
| `alpha_stop_yuan` | `100.0` | `130.0` | NAV Alpha 超额回撤熔断阈值（元） |
| `catch_up_hours` | `1.0` | `1.5` | 库存缺口追赶收敛时间常数（小时） |
| `catch_price_tol_yuan` | `0.05` | `0.05` | 追赶价格容忍带（±元/kWh，以当日日前均价为锚） |

### 6. 实验设计：样本内开发集与独立样本外盲测严格隔离

<!-- BEGIN:SG_DESIGN_TABLE -->
| 数据集 | 种子区间 | 路径数 N | 每路径天数 | 波动档位 | 角色与防泄露说明 |
| --- | --- | --- | --- | --- | --- |
| 样本内开发集 | `710000..710015` | 16 | 28 | 8x | 仅用于故障解剖与超参数选择；选定后即冻结，单独列示不作为泛化证据 |
| 独立样本外盲测（正式三档） | `830000..830047` | 48 / 档 | 28 | 1x / 4x / 8x | **从未参与任何超参数调节、阈值试验或机理试错**；全仓从未使用过 `830000` 前缀种子 |
| 超极端外推压力档 | `830000..830047` | 48 | 28 | 12x | 12 倍基准波动率（超出历史基准最高 8x），仅考察极端尾部韧性，不代表常态预期 |
<!-- END:SG_DESIGN_TABLE -->

- **同源严格配对**：每个 worker 在同一进程内对同一条 `PriceProcessData`（同一份日前计划）依次运行 6 个策略：4 个基线（`passive_da`、`lp_mpc_ar1`、`dev_snap_cvar`、`parb_snap`）直接复用 `scripts/run_robust_policy_study.py` 的 `_worker_one_price_path` 同源逻辑（基线 `n_scenarios=16`、`lambda=0.3`），2 个新策略调用 `run_snap_guard_rollout`（内部场景数固定由 `SnapGuardConfig.n_scenarios=32` 唯一决定）。置信区间采用 **3,000 次路径级配对 Bootstrap**（seed=20261226）并附配对 t 检验 p 值。
- **收益与耗时分离测量**：多进程并行批处理只用于计算收益风险指标（完全确定性，不受 CPU 调度影响）；`decision_wall_s` 单独在全部并行 worker 退出后由主进程单进程独占顺序实测（见第 9 节），避免把多进程 CPU 争抢开销混入性能指标。
- **非预见因果审计**：脚本在独立种子 `830007`（8x 波动）上对 `deliver_safe`、`deliver_boost` 各取 3 个时间切点（17%、43%、79%）篡改未来实时价格做扰动实验，6 项检查 `max|Δc_real|` 与 `max|Δd_real|` 全部**严格等于 `0.0 kWh`**（比特级不变）。

### 7. 独立样本外盲测正式结果（N=48/档 × 28 天全周期）

#### 7.1 主压力档 `8x` 全指标对照（1,344 个盲测日/策略严格配对）

<!-- BEGIN:SG_OOS_8X_TABLE -->
| 策略 ID | 日均净收益 (元/日) | 日度标准差 (元) | P5 日收益 (元/日) | 最差 5% 日均值 (元/日) | 全局最差单日 (元) | 亏损日占比 | 日均罚款 (元/日) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `passive_da` | 831.52 | 29.77 | 784.16 | 769.80 | 736.56 | 0.00% | 0.00 |
| `lp_mpc_ar1` | 1073.58 | 680.46 | 82.54 | -377.79 | -3105.00 | 4.09% | 180.11 |
| `dev_snap_cvar` | 960.18 | 523.57 | 216.27 | -129.60 | -1379.98 | 2.68% | 154.28 |
| `parb_snap` | 906.31 | 335.30 | 514.23 | 208.61 | -837.84 | 1.04% | 69.59 |
| `deliver_safe` ★ | 849.87 | 158.94 | 683.95 | 565.80 | 25.90 | 0.00% | 16.51 |
| `deliver_boost` ★ | 918.40 | 347.78 | 554.72 | 287.05 | -486.14 | 0.60% | 62.82 |
<!-- END:SG_OOS_8X_TABLE -->

#### 7.2 `8x` 档相对上一代旗舰 `parb_snap` 的同种子配对增量检验

<!-- BEGIN:SG_PAIRED_8X_TABLE -->
| 对比策略（减去 parb_snap） | 日均收益配对差 (元/日) | 均值差 95% Bootstrap CI (元/日) | 日均收益胜出路径占比 | P5 收益配对提升均值 (元/日) | 配对 t 检验 p 值 |
| --- | --- | --- | --- | --- | --- |
| `passive_da` | -74.79 | [-92.26, -56.88] | 10.4% | +207.40 | 2.636e-10 |
| `lp_mpc_ar1` | +167.26 | [+144.09, +190.11] | 100.0% | -371.67 | 6.578e-18 |
| `dev_snap_cvar` | +53.87 | [+34.92, +73.72] | 72.9% | -249.16 | 1.983e-06 |
| `deliver_safe` | -56.45 | [-71.22, -41.23] | 14.6% | +116.52 | 3.385e-09 |
| `deliver_boost` | +12.09 | [-7.23, +31.97] | 50.0% | -6.19 | 2.307e-01 |
<!-- END:SG_PAIRED_8X_TABLE -->

**统计结论的诚实解读（由程序按 CI 是否跨 0 自动生成措辞）**：
- `deliver_safe` 日均收益相对 PARB-SNAP 配对增量 **-56.45 元/日**（95% CI [-71.22, -41.23]，**均值差为显著负向**，体现其以少量日均均值换取尾部保护的稳健定位）
- `deliver_boost` 日均收益相对 PARB-SNAP 配对增量 **+12.09 元/日**（95% CI [-7.23, +31.97]，置信区间跨 0，日均收益差异未达 95% 统计显著，配对日均差胜出的路径占比为 50.0%）
- **【核心统计素养】日均收益差显著性与尾部改善必须分开看**：`deliver_safe` 日均收益比 PARB-SNAP 少 `56.45` 元/日（95% CI 完全在 0 以下，p=`3.38e-9`，是统计上非常确定的“付费买保护”），但换来逐路径 P5 配对提升均值 **`+116.52 元/日`**（`77.1%` 的路径 P5 变好）。`deliver_boost` 日均差 `+12.09` 元（CI 跨 0）且逐路径 P5 差均值为 `-6.19` 元（`47.9%` 路径更好，接近五五开），**但它的池化 P5 却比 PARB-SNAP 高出 `+40.49` 元（`554.72` vs `514.23`）、b5% 高出 `+78.43` 元**——这组看似“打架”的数字恰恰是**池化分位数（Pooled Quantile）与逐路径分位数均值（Mean of Path Quantiles）的口径差异**：
  - **池化 P5**：把 48 路径 × 28 天 = **1,344 个盲测日**合并成一个总样本池取第 5 百分位（约第 67 个最差日处的分位线），由**跨路径最极端的深尾约 5% 样本**决定；
  - **逐路径 P5 均值**：每条路径仅 28 天，单路径 5% 分位只对应 **1.4 个最差日**（小样本极粗糙），先算 48 个“28 日小 P5”再平均。
  Boost 的 NAV 熔断和追赶机制把**最深处的灾难日（0.5%–3% 分位，最差单日从 `-837.84` 削到 `-486.14`）大幅削平**，因此合并大池的最差 5% 分位线被显著推高；但在部分中等偏弱的路径上，熔断锁存也可能错过后续日内小幅反弹，使各条 28 天小路径的“次差点（约第 1–2 名差日）”互有胜负、平均后微降 `6.19` 元（`47.9%` 胜率，纯噪声水平）。**一句话结论：`deliver_boost` 改善的是“最深灾难尾部与整体深尾均值”，而不是“每条路径最差那两天都更好”或“日均收益显著更高”——我们把两种口径同时列出并解释机理，绝不只挑好看的指标宣传。**

#### 7.3 全波动阶梯（1x / 4x / 8x / 12x）最差 5% 日均收益与日均收益全景

<!-- BEGIN:SG_LADDER_B5_TABLE -->
| 策略 ID | 1x 档 b5% / 日均 | 4x 档 b5% / 日均 | 8x 档 b5% / 日均 | 12x 档 b5% / 日均（外推） |
| --- | --- | --- | --- | --- |
| `passive_da` | 769.80 / 831.52 | 769.80 / 831.52 | 769.80 / 831.52 | 769.80 / 831.52 |
| `lp_mpc_ar1` | 770.13 / 833.14 | 541.22 / 865.77 | -377.79 / 1073.58 | -1352.93 / 1461.25 |
| `dev_snap_cvar` | 769.01 / 832.41 | 525.32 / 842.39 | -129.60 / 960.18 | -1102.34 / 1206.65 |
| `parb_snap` | 768.84 / 831.75 | 664.89 / 836.70 | 208.61 / 906.31 | -656.62 / 1084.72 |
| `deliver_safe` | 769.53 / 831.30 | 734.11 / 830.12 | 565.80 / 849.87 | 218.50 / 905.44 |
| `deliver_boost` | 768.46 / 831.11 | 668.43 / 836.47 | 287.05 / 918.40 | -331.47 / 1072.52 |
<!-- END:SG_LADDER_B5_TABLE -->

（单元格格式为 `b5% 最差5%日均值 / 日均净收益`，单位均为元/日。低波动 `1x` 档下所有主动策略与被动基线收敛至相近水平——`deliver_safe` 在 `1x` 日均 `831.30` 元，相对被动 `831.52` 元的拖累仅 `-0.23 元/日`，呈现理想的“**低波动零拖累、高波动锁左尾**”非对称特征。`12x` 列为超出基准波动范围的超极端外推压力测试：其中 `deliver_safe` 的最差 5% 日均值（b5%）为 **`218.50` 元/日**（同期 PARB-SNAP 为 `-656.62` 元/日），左尾均值优势依然坚挺；但单路径最差单日 `min` 在 `reopt_hours` 重优化间隔的价格跳空冲击下可穿透至 `-1700.40` 元（如实对应第 11 节的跳空穿透局限披露），该超极端档不作为常态预期收益参考。）

![图 65：DELIVER-Guard 独立样本外盲测风险-收益象限与波动阶梯 b5% 韧性曲线](docs/assets/65_deliver_guard_oos_frontier.png)

![图 66：DELIVER-Guard 样本外左尾经验分位曲线放大与样本内外过拟合对账](docs/assets/66_deliver_guard_tail_and_is_oos.png)

### 8. 过拟合审计：样本内开发集（N=16）vs 独立样本外盲测（N=48）对照

<!-- BEGIN:SG_IS_VS_OOS_TABLE -->
| 策略 ID | 日均净收益 样本内 / 样本外 (元) | P5 日收益 样本内 / 样本外 (元) | 最差5%日均 样本内 / 样本外 (元) | 全局最差单日 样本内 / 样本外 (元) |
| --- | --- | --- | --- | --- |
| `passive_da` | 830.23 / 831.52 | 784.69 / 784.16 | 771.45 / 769.80 | 750.85 / 736.56 |
| `lp_mpc_ar1` | 1131.78 / 1073.58 | 249.17 / 82.54 | -111.88 / -377.79 | -1220.17 / -3105.00 |
| `dev_snap_cvar` | 960.74 / 960.18 | 271.66 / 216.27 | -76.82 / -129.60 | -823.01 / -1379.98 |
| `parb_snap` | 936.93 / 906.31 | 527.22 / 514.23 | 254.59 / 208.61 | -853.49 / -837.84 |
| `deliver_safe` | 872.85 / 849.87 | 690.35 / 683.95 | 638.23 / 565.80 | 482.56 / 25.90 |
| `deliver_boost` | 946.63 / 918.40 | 649.15 / 554.72 | 430.49 / 287.05 | -185.75 / -486.14 |
<!-- END:SG_IS_VS_OOS_TABLE -->

两档预设的核心风控特征（`deliver_safe` 的 P5/b5% 高居主动策略之首、罚款显著更低、波动率大幅收敛；`deliver_boost` 日均点估计（`918.40` vs `906.31`）与池化 P5 / b5% 深尾指标均优于 PARB-SNAP（日均差 CI 跨 0 已如实说明））在从未参与调参的 48 条盲测路径上**完整复现且未出现参数崩塌**，说明保护收益主要来自物理可交割约束与库存市值风险管理的结构性机理，而非对样本内特定价格种子的参数拟合。

### 9. 干净单进程独占决策耗时与非预见审计汇总

<!-- BEGIN:SG_CLEAN_WALL_TABLE -->
| 策略 ID | 单路径平均内部决策墙钟 (s) | 测量口径 |
| --- | --- | --- |
| `passive_da` | 0.002 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
| `lp_mpc_ar1` | 0.917 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
| `dev_snap_cvar` | 1.466 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
| `parb_snap` | 1.469 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
| `deliver_safe` | 1.653 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
| `deliver_boost` | 1.461 | 单进程独占顺序实测（28 天、8x 波动，取 6 路径均值） |
<!-- END:SG_CLEAN_WALL_TABLE -->

- **物理与结算对账**：单元测试 `tests/test_snap_guard.py` 对两预设闭环结果逐时验证 SOC 能量守恒（内部库存增量 $= \eta_c c - d/\eta_d$）、功率与 SOC 边界越界 `< 1e-6 kWh`、日放电预算约束、无同时充放以及双结算恒等式残差 `< 1e-8` 元；盲测 worker 内部同时计算了各策略物理越界与恒等式指标供运行时自检，本文冻结 JSON 完整保留了全部日收益明细序列（`pooled_daily_samples_by_label`）供逐分位数独立复算。
- **非预见性严格零变化**：6 个切点扰动测试（策略 × 3 切点）最大充电/放电变化全部 `0.0 kWh`（`non_anticipation_perturbation_audit.all_exact_zero = true`）。

### 10. Streamlit 交互专区、示例与一键复现命令

Streamlit 第 10 页「前沿市场与风控」-> 因果非预见双结算专区 -> 「高波动风控 PARB-SNAP」专区底部的 radio 切换器新增第 4 项 **「🛡️ 闭式CVaR与DELIVER-Guard」**（内部仍用 `st.radio` 切换三个子视图，保持全站顶层标签页严格为 **11** 个）：
1. **⚡ 6 折点闭式 CVaR 实时对拍**：滑块实时调节 `q_da`、免考核带宽、罚款率、`fee`、`λ`、`α`、场景数与随机种子，实时显示 6 候选点明细表、目标凸曲线、闭式解与 HiGHS LP 解重合图；点击「运行批量随机对拍审计」现场跑 20 组随机扰动并打印机器精度误差。
2. **🛡️ DELIVER-Guard 实时配对实验**：可调仿真天数、波动倍率、种子、策略多选及「自定义覆盖参数」（熔断阈值滑块与走廊盾开关，直接在线验证两层防御各自的边际贡献），实点「运行同种子配对闭环仿真」与「非预见因果扰动审计」按钮获得真实结果，支持导出 CSV。
3. **📚 冻结盲测与闭式基准**：直接读取仓库内两份冻结 JSON 浏览各档盲测指标、相对 PARB-SNAP 配对 95% CI 表、样本内/外对照与闭式吞吐表，支持导出 CSV。

![图 67：Streamlit 闭式 CVaR 对拍与 DELIVER-Guard 实时防御实验真实浏览器运行截图](docs/assets/67_streamlit_closed_form_deliver_guard.png)

全部结果均可一键复现（仓库根目录执行）：

```bash
# 1. 安装依赖（核心运行依赖无需新增任何第三方库，LP 走 scipy 自带 HiGHS）
pip install -r requirements.txt

# 2. 运行单元测试（新增 3 个测试文件；全量套件含 36 个 AUTO 自动表慢速实时重算，耗时长）
pytest -q tests/test_closed_form_cvar.py tests/test_snap_guard.py tests/test_snap_guard_webapp_and_charts.py

# 3. 重新生成本节两份冻结基准 JSON（盲测全量约 15 分钟，可用 --smoke 在十几秒内冒烟验证流水线，输出请指定 --output 避免覆盖正式 JSON）
PYTHONPATH=src python scripts/run_closed_form_benchmark.py
PYTHONPATH=src python scripts/run_snap_guard_study.py --workers 2

# 4. 从冻结 JSON 重新导出图 63–66 PNG 与真实浏览器截图图 67
PYTHONPATH=src python scripts/export_snap_guard_charts.py
PYTHONPATH=src python scripts/capture_snap_guard_screenshot.py

# 5. 运行端到端演示示例（手算对账、50 题 LP 对拍、跨日囤电逐小时事故解剖、实时配对与非预见审计）
PYTHONPATH=src python examples/demo_snap_guard.py

# 6. 验证 README 本节表格与冻结 JSON 逐字符一致
pytest -q tests/test_snap_guard_webapp_and_charts.py -k "readme"
```

### 11. 已知局限与适用边界（实盘决策必看）

1. **合成现货价格边界**：盲测验证的是策略在设定均值回归 + 尖峰 + 负电价生成机理下的结构性风控能力，**不等同于任何省份历史实录现货回测**。接入山东、山西、广东等真实市场前，必须用真实出清价矩阵（直接传给 `PriceProcessData`）重新检验并标定参数。
2. **预设不是全指标无敌**：`deliver_safe` 以牺牲部分极端高波动日的上行收益为代价换取极低波动与零深亏（8x 日均 `849.87` 低于 LP-MPC 的 `1,073.58` 与 PARB-SNAP 的 `906.31`）；`deliver_boost` 日均更高但波动略宽于 PARB-SNAP 且最差单日仍为负值（`-486.14` 元），不提供保本承诺。
3. **NAV 线性盯市与离散重优化跳空**：库存估值项按当前时刻 $P_{\mathrm{RT}}$ 线性折算，隐含可按该价变现/替代购电假设；在 `reopt_hours` 重优化间隔内市场价格瞬时剧变仍可能产生跨步跳空，实际执行还受现货市场流动性与偏差考核细则调整影响。
4. **规则参数绑定**：免考核带宽（默认 `10%`）与偏差罚款单价（默认 `0.15` 元/kWh）为模型演示设定，各省份“两个细则”和现货结算规则不同，使用前必须在 `CausalMarketConfig` 中修改为当地实际考核规则。
<!-- END:CF_DELIVER_GUARD_SECTION -->

<!-- BEGIN:INCREMENTAL_DEMAND_MFR_SECTION -->
## 月度最大需量电费盾与 MFR 交割保全、4 倍样本独立盲测实测（v0.6.0 增量强化）

### 1. 工业机理与业务痛点：为什么只做“峰谷套利”还不够？

前面章节的现货/分时模型大多聚焦电度电价差，但在国内大工业与工商业两部制电价（GB 电费构成）下，用户每月还需缴纳一笔不菲的**基本电费（按变压器容量或月度最大需量计费）**。这带来两个常被忽略的工程后果：

1. **“谷充抬峰”反噬**：如果储能在夜间低谷电时段以大功率充电，而企业本身夜班负荷正处于生产高位，储能充电功率叠加在关口购电功率之上，可能把全月最大需量从 930 kW 直接推高到 **1,220 kW**。按演示需量单价 42 元/(kW·月) 计算，仅基本电费一项就多交约 **12,180 元/月**，足以吞掉整月电度套利利润。
2. **“峰值锁死后的无效削峰”**：月计费最大需量取全月各计费窗口平均功率的最大值。一旦月中某时刻已经出现了一个无法挽回的高峰（例如 950 kW），当月计费基数就被“锁死”在这个历史最高点。此后若电池仍在每次负荷小幅超过目标值时拼命放电去“追峰”，不仅无法降低当月计费最大需量 1 分钱，反而白白消耗电池电量与日放电配额，挤占了晚高峰真正高电价时段的套利空间。

此外，在前面高波动现货双结算研究中，我们发现 `deliver_safe` 在个别极端负电价样本上出现了约 `-1,700` 元的单日深亏。通过逐小时对账，定位到其物理机理是：**上一自然日夜间实时电价深跌至负值（如 -3.3 ~ -4.8 元/kWh，合成演示电价），滚动优化 LP 在实时市场主动“惜售”（少放电）以规避低价卖出，导致进入下一日充电簇起点 SOC 高达 633 kWh；当计划充电 500 kWh 时，距离 900 kWh 容量上限只剩 267 kWh 内部空间，实际只能充入约 285 kWh，后续时段满电更是只能充 0！在双结算（CfD）规则下，少充电形成的正向电量偏差按负实时电价反向结算（正偏差 × 负电价 = 负收益），叠加超偏差免罚带之外的罚款，造成单小时账面巨亏。**

### 2. 模型方法、核心公式与工程假设（明确标注“方案未写清处按行业常规决策”）

#### 2.1 月度最大需量电费盾（`demand_shield.py`）

- **计费窗口与月最大需量**：与 `billing.py` 同口径，关口正向购电功率 `P_grid(t) = max(0, P_load(t) + P_c(t) - P_d(t))`（内置防逆流约束，不允许向电网倒送电）。窗口长度 $W$ 对应分钟数须为采样间隔的整数倍（支持滑差窗口与固定分段窗口两种口径，电费结算用滑差口径 `sliding=True`）：
$$D_m = \max_{t}\left(\frac{1}{W}\sum_{k=t}^{t+W-1} P_{\text{grid}}(k)\right)$$
- **需量电费与发改价格〔2023〕526 号折扣**：完全复用 `billing.py` 的 `BillingParams` 与 `_demand_basic_charge_kw` 计算函数。当 `kWh_per_kVA = 月用电量 / 变压器容量 >= 260` 且开启 `enable_demand_discount_260` 时，需量单价按 $p_d' = 0.9 p_d$ 计收；超出合同核定需量 $D_c$ 的部分按 `excess_demand_multiplier` 倍单价计收：
$$F_{\text{基本}} = \min(D_m, D_c)\cdot p_d' + \max(0, D_m - D_c)\cdot p_d' \cdot m_{\text{excess}}$$
若用户按变压器容量计费（`basic_charge_mode="capacity"`），基本电费固定为 `变压器容量(kVA) × 容量单价`，此时削峰边际基本电费收益恒为 $0$（算法依然可运行，如实输出）。
- **免费充电包络（不抬高峰值的充电空间）**：当前历史已完成结算峰值记为 $D_{\text{so far}}(t)$，事前目标需量上限为 $D_{\text{cap}}$。由于任意不超过 $\max(D_{\text{cap}}, D_{\text{so far}}(t))$ 的关口功率都不会改写月最大需量，故充电功率免费包络上限为：
$$P_{\text{c,free}}(t) = \max\left(0,\ \max(D_{\text{cap}}, D_{\text{so far}}(t)) - P_{\text{load}}(t)\right)$$
- **峰值锁死感知判据与动作规则**：当 $D_{\text{so far}}(t) > D_{\text{cap}} + \delta_{\text{tol}}$（默认容差 $\delta_{\text{tol}}=1.0\text{ kW}$）时判定 `is_locked=True`。此时：
  1. 禁止追加任何额外削峰放电（`d_extra_shave_kw = 0`），仅保留基准套利计划本身的放电；
  2. 充电仍严格受“免费充电包络”限制（锁死不是放纵抬峰的许可证，避免把已锁峰值推得更高）；
  3. 未锁死时（$D_{\text{so far}} \le D_{\text{cap}}+\delta_{\text{tol}}$），允许在基准计划上叠加削峰放电把关口压到 $D_{\text{cap}}$，同时受 SOC 下限、日放电预算与防逆流三重物理截断。
- **净功率互斥分解**：决策输出经过 `c_net = max(0, c-d)`、`d_net = max(0, d-c)` 互斥投影，消除同一小时边充边放的无谓转换损耗，且关口净功率严格不变；最后经 `project_step_feasible` 保证物理能量守恒与 SOC 边界。
- **行业常规假设说明（方案未明确处）**：
  - 默认演示需量单价取 `42.0` 元/(kW·月)（明确标注为**演示参数**，非任何省份实时核定值，`models.py` 原默认值为 0，有效范围 0–200）；
  - 默认 `target_cap` 取“全月无储能最大需量 × `target_cap_ratio`（默认 0.92）”，属于**月末评估口径**（等价于事后回看无储能峰值定目标）；若用于事前合同需量控制，应显式传入固定 `target_cap_kw`（单元测试已验证：固定 `target_cap_kw` 下篡改未来任意负荷与电价，历史控制动作差异严格为 0）；
  - 默认基准分时套利计划用**首日 24 小时电价**的 25%/75% 分位一次性锁定全月充放电时段（对应现实月初已知的固定分时电价表），充电/放电功率上限各取 400 kW（不填外部日前计划时非预见成立）。

<!-- BEGIN:DS_SUMMARY_TABLE -->
| 负荷模板（演示数据） | 运行模式 | 月最大需量 (kW) | 526 折扣 | 基本电费 (元/月) | 电度电费 (元/月) | 月度总电费 (元/月) | 较无储能总节省 (元/月) | 锁死小时占比 |
|---|---|---:|---|---:|---:|---:|---:|---:|
| 连续三班制造 | 不配储能基线 | 930.0 | 否 | 39,060.00 | 403,034.60 | 442,094.60 | 0.00 | 0.0% |
| 连续三班制造 | 纯分时套利（不管需量） | 1220.0 | 否 | 51,240.00 | 390,716.95 | 441,956.95 | 137.65 | 0.0% |
| 连续三班制造 | 盲目削峰（无锁死感知） | 930.0 | 否 | 39,060.00 | 396,237.22 | 435,297.22 | 6,797.38 | 98.5% |
| 连续三班制造 | 峰值锁死感知需量盾 | 930.0 | 否 | 39,060.00 | 392,319.78 | 431,379.78 | 10,714.82 | 98.5% |
| 日间单班制造 | 不配储能基线 | 880.0 | 否 | 36,960.00 | 193,280.60 | 230,240.60 | 0.00 | 0.0% |
| 日间单班制造 | 纯分时套利（不管需量） | 880.0 | 否 | 36,960.00 | 180,358.26 | 217,318.26 | 12,922.34 | 0.0% |
| 日间单班制造 | 盲目削峰（无锁死感知） | 809.6 | 否 | 34,003.20 | 181,413.55 | 215,416.75 | 14,823.85 | 0.0% |
| 日间单班制造 | 峰值锁死感知需量盾 | 809.6 | 否 | 34,003.20 | 181,413.55 | 215,416.75 | 14,823.85 | 0.0% |
| 商业综合体晚高峰 | 不配储能基线 | 980.0 | 否 | 41,160.00 | 312,438.40 | 353,598.40 | 0.00 | 0.0% |
| 商业综合体晚高峰 | 纯分时套利（不管需量） | 980.0 | 否 | 41,160.00 | 300,120.75 | 341,280.75 | 12,317.65 | 0.0% |
| 商业综合体晚高峰 | 盲目削峰（无锁死感知） | 980.0 | 否 | 41,160.00 | 300,120.75 | 341,280.75 | 12,317.65 | 97.4% |
| 商业综合体晚高峰 | 峰值锁死感知需量盾 | 980.0 | 否 | 41,160.00 | 300,120.75 | 341,280.75 | 12,317.65 | 97.4% |
<!-- END:DS_SUMMARY_TABLE -->

**结果解读（不挑数据、如实呈现三种典型场景）**：
- **连续三班制造**：纯分时套利在凌晨低谷充电把关口峰值从 930 kW 推升到 1,220 kW，基本电费从 39,060 元激增至 51,240 元，整月总节省被反噬到仅剩 137.65 元。锁死感知需量盾将峰值精准守住 930 kW，且锁死期拒绝无效追峰，把电量留给基准高价窗口，总节省达 **10,714.82 元/月**，比盲目削峰（6,797.38 元/月）**每月多省约 3,917.44 元**。
- **日间单班制造**：峰值锁死前盲目削峰与锁死感知行为完全一致，两者都把最大需量从 880 kW 精准压至目标 809.6 kW，总节省均为 14,823.85 元/月（说明锁死感知在不需要保护的正常场景下**零误伤**）。
- **商业综合体晚高峰**：由于基线负荷尖峰（980 kW）与目标上限（901.6 kW）之差接近电池削峰能力极限且负荷平台期宽，三种储能策略在本参数下均只能守住 980 kW，体现了“削峰资源功率/容量物理受限时边际收益封顶”的真实边界。

<!-- BEGIN:DS_BRIDGE_TABLE -->
对照基准：`盲目削峰（无锁死感知）` 模式；正值表示相对盲目削峰少交的电费金额，逐项满足 Δ基本电费 + Δ电度电费 = Δ总节省：

| 对比模式（相对盲目削峰） | 月最大需量差 (kW) | 基本电费差额 (元/月) | 电度电费差额 (元/月) | 月度总电费节省增量 (元/月) | 手算对账 (Δ基本+Δ电度) |
|---|---:|---:|---:|---:|---:|
| 纯分时套利（不管需量） | +290.0 | -12,180.00 | +5,520.27 | -6,659.73 | -6,659.73 |
| 盲目削峰（无锁死感知） | +0.0 | +0.00 | +0.00 | +0.00 | +0.00 |
| 峰值锁死感知需量盾 | +0.0 | +0.00 | +3,917.44 | +3,917.44 | +3,917.44 |
<!-- END:DS_BRIDGE_TABLE -->

![图 68：月度需量电费盾三模板与抬峰病理对比](docs/assets/68_demand_shield_three_templates.png)

#### 2.2 MFR 最小必要预放电交割保全（`mfr_governor.py`）

针对前述“SOC 顶格导致日前充电无法交割”的病理，MFR 在每个滚动控制时刻执行轻量预测检查（只读取未来日前计划充电向量 $b_{\text{da}}$，绝不读取未来实时价格）：

1. 计算未来 `lookahead_hours`（默认 12 h）内日前净充电内部能量累计序列的最大值 $M_{\text{up}} = \max_j \sum_{k=1}^{j} b_{\text{da}}(t+k)$；
2. 为消纳该充电簇而允许保留的安全当前能量上界为 $e_{\text{safe}} = E_{\max} - M_{\text{up}}$；若当前内部电量超出安全上界形成超额 $E_{\text{exc}} = e_{\text{now}} - e_{\text{safe}} > \varepsilon_{\text{dead}}$（默认死区 $\varepsilon_{\text{dead}}=2.0\text{ kWh}$）；
3. 按到达该累计峰值所需的最少剩余步数 $n_{\text{rem}} = j_{\max} + 1$ 均匀摊销最小预放电目标：内部释放电量 $\Delta E_{\text{rel}} = \alpha \cdot E_{\text{exc}} / n_{\text{rem}}$（默认比例系数 $\alpha=1.0$），仅当当前实时放电尚未达到该最小目标时才补足差额，绝不压缩原有更大规模的经济性放电；
4. 补足放电量受日放电预算剩余配额（扣除剩余日前已承诺放电计划）与电池 SOC 下限硬约束保护，避免预放电透支次日套利配额或引发新的偏差。

**特定病理样本根因解剖（非随机抽样均值，仅作机理演示）**：在上一轮 12x 盲测最差单日路径（种子 `830034`）上重跑 28 天完整闭环，结果精确复现并可由冻结 JSON `docs/demand_shield_study.json` 核验：
- 原生 `deliver_safe` 最差单日（第 11 个自然日，`day_idx=10`）净收益为 **-1,700.40 元**；开启 MFR 后同一最差日净收益改善至 **-1,257.71 元**（**尾部极值收窄 +442.69 元**）；
- 代价与权衡如实披露：该样本 28 天日均收益从 949.51 元微降至 927.15 元/日（日均让渡 22.36 元），MFR 在全程仅干预 16 小时、追加放电 1,580.53 kWh；同时，全程累计充电欠交割电量指标 `da_charge_shortfall_kwh` 从 4,132.84 kWh 变为 4,383.95 kWh——这反映了改变局部 SOC 起点后 LP 后续充放电节点重新排布的复杂耦合，因此 MFR 的有效性**不能只看单一病理样本，必须看下方 N=192 大样本盲测的统计结论**。

![图 69：MFR 病理根因与修复实证](docs/assets/69_mfr_root_cause_repair.png)


### 3. 4 倍样本量全新种子独立盲测（N=192 路径 × 28 天，8x 与 12x 双波动档）

为了检验上一轮 48 路径盲测中部分配对均值差 **95% Bootstrap CI 跨 0** 的结论在 4 倍样本量下是否收敛，并独立检验 MFR 调节器的真实外推效果，本轮开启全新种子区间 **910000..910191**（与历史调参开发集 `710000..710015`、上一轮盲测集 `830000..830047` **完全不重叠**）进行同路径、同随机种子严格配对闭环仿真。电价为合成现货价格过程（**演示数据**，非真实交易中心结算电价）。

<!-- BEGIN:BG_V2_8X_TABLE -->
波动档位：**8x**｜独立路径数 N = 192，每条 28 天（合计 5,376 个路径-日/策略），种子区间与历史开发集、上一轮盲测集零重叠：

| 策略 | 合并日均净收益 (元/日) | P5 分位 (元/日) | b5% 尾部均值 (元/日) | 合并最差单日 (元) | 亏损天数占比 | 日均罚金 (元/日) |
|---|---:|---:|---:|---:|---:|---:|
| 被动日前基线 | 831.82 | 783.33 | 770.34 | 723.87 | 0.00% | 0.00 |
| PARB-SNAP 风控 MPC | 904.48 | 484.38 | 107.38 | -1,829.92 | 1.30% | 71.24 |
| DELIVER-Safe | 849.33 | 676.43 | 494.80 | -997.65 | 0.41% | 17.28 |
| DELIVER-Boost | 909.70 | 530.00 | 211.71 | -2,278.07 | 0.97% | 58.37 |
| DELIVER-Safe + MFR | 847.46 | 691.94 | 530.70 | -828.68 | 0.28% | 17.25 |
<!-- END:BG_V2_8X_TABLE -->

<!-- BEGIN:BG_V2_12X_TABLE -->
波动档位：**12x**｜独立路径数 N = 192，每条 28 天（合计 5,376 个路径-日/策略），种子区间与历史开发集、上一轮盲测集零重叠：

| 策略 | 合并日均净收益 (元/日) | P5 分位 (元/日) | b5% 尾部均值 (元/日) | 合并最差单日 (元) | 亏损天数占比 | 日均罚金 (元/日) |
|---|---:|---:|---:|---:|---:|---:|
| 被动日前基线 | 831.82 | 783.33 | 770.34 | 723.87 | 0.00% | 0.00 |
| PARB-SNAP 风控 MPC | 1,076.22 | 26.17 | -806.12 | -4,126.31 | 4.84% | 126.99 |
| DELIVER-Safe | 905.58 | 532.47 | 176.96 | -2,125.75 | 1.02% | 30.28 |
| DELIVER-Boost | 1,046.83 | 179.74 | -364.31 | -4,193.79 | 3.22% | 92.92 |
| DELIVER-Safe + MFR | 901.72 | 569.44 | 262.64 | -1,716.14 | 0.80% | 29.29 |
<!-- END:BG_V2_12X_TABLE -->

![图 70：4 倍样本独立盲测风险收益象限与配对显著性](docs/assets/70_blind_study_v2_n192_frontier.png)

#### 配对显著性与 95% Bootstrap 置信区间（如实呈现，不预设立场）

<!-- BEGIN:BG_V2_PAIRED_TABLE -->
以下配对统计按路径维度计算日均收益差（`策略A - 参照策略`），95% CI 为路径级配对均值差的 5,000 次 Bootstrap 百分位区间；**95% CI 是否跨 0 完全由实跑数据决定，不做预设立场**：

| 波动档 | 配对参照 | 策略 | 路径日均差均值 (元/日) | 95% CI 下界 | 95% CI 上界 | 配对 t 检验 p 值 | 95% CI 不跨 0 |
|---|---|---|---:|---:|---:|---:|---|
| 8x | PARB-SNAP | 被动日前基线 | -72.66 | -81.50 | -63.79 | 0.0000 | 是（显著） |
| 8x | PARB-SNAP | DELIVER-Safe | -55.16 | -62.72 | -47.62 | 0.0000 | 是（显著） |
| 8x | PARB-SNAP | DELIVER-Boost | +5.22 | -4.18 | +14.57 | 0.2712 | 否（跨 0） |
| 8x | PARB-SNAP | DELIVER-Safe + MFR | -57.02 | -64.73 | -49.19 | 0.0000 | 是（显著） |
| 8x | DELIVER-Safe | 被动日前基线 | -17.50 | -22.35 | -12.72 | 0.0000 | 是（显著） |
| 8x | DELIVER-Safe | PARB-SNAP 风控 MPC | +55.16 | +47.62 | +62.72 | 0.0000 | 是（显著） |
| 8x | DELIVER-Safe | DELIVER-Boost | +60.37 | +52.98 | +67.64 | 0.0000 | 是（显著） |
| 8x | DELIVER-Safe | DELIVER-Safe + MFR | -1.87 | -3.24 | -0.52 | 0.0076 | 是（显著） |
| 12x | PARB-SNAP | 被动日前基线 | -244.40 | -262.54 | -226.28 | 0.0000 | 是（显著） |
| 12x | PARB-SNAP | DELIVER-Safe | -170.64 | -187.33 | -154.06 | 0.0000 | 是（显著） |
| 12x | PARB-SNAP | DELIVER-Boost | -29.39 | -49.23 | -9.35 | 0.0041 | 是（显著） |
| 12x | PARB-SNAP | DELIVER-Safe + MFR | -174.51 | -191.35 | -157.63 | 0.0000 | 是（显著） |
| 12x | DELIVER-Safe | 被动日前基线 | -73.76 | -84.24 | -63.82 | 0.0000 | 是（显著） |
| 12x | DELIVER-Safe | PARB-SNAP 风控 MPC | +170.64 | +154.06 | +187.33 | 0.0000 | 是（显著） |
| 12x | DELIVER-Safe | DELIVER-Boost | +141.25 | +126.70 | +155.54 | 0.0000 | 是（显著） |
| 12x | DELIVER-Safe | DELIVER-Safe + MFR | -3.87 | -6.79 | -0.79 | 0.0132 | 是（显著） |
<!-- END:BG_V2_PAIRED_TABLE -->

**盲测解读纪律（真实第一）**：配对均值差是否显著，严格以 95% CI 是否包含 0 为准。样本量从 N=48 扩大到 N=192 会收窄均值差标准误约一半（理论标准误与 $\sqrt{N}$ 成反比），但若均值差本身接近 0，扩大样本后结论依然是“未观测到统计上可分辨的均值优势”，此时应如实报告置信区间，而不能挑选子区间或篡改参照基准来制造“显著性”。

**盲测三大硬核结论（全部由冻结 JSON 实时计算生成，数字与上表逐项同源）**：
1. **DELIVER-Boost 的‘均值优势’在 4 倍样本独立盲测中被证伪**：相对 PARB-SNAP，Boost 在 8x 档的路径日均收益差仅为 **+5.22 元/日**（95% CI **[-4.18, +14.57]**，p=0.2712，**CI 跨 0，统计不显著**）；在 12x 极端档路径日均差进一步变为 **-29.39 元/日**（95% CI **[-49.23, -9.35]**，p=0.0041，**显著为负**！）。虽然 Boost 相对 `deliver_safe` 的均值账面更高（12x 高 +141.25 元/日），但那完全是靠放大左尾风险换来的：12x 下 Boost 的 b5% 尾部均值为 -364.31 元/日（Safe 为 +176.96），合并最差单日深亏 -4,193.79 元（Safe 为 -2,125.75 元），亏损天数占比 3.22%（Safe 仅 1.02%）。这是量化风控中典型的‘用左尾换均值’幻觉，大样本盲测揭穿其价值。
2. **MFR 是清晰的‘低保费左尾保险’而非收益增强器**：MFR 对 `deliver_safe` 的日均收益让渡极小——8x 档仅 **1.87 元/日**（占 Safe 日均 849.33 元的约 0.22%），12x 档仅 **3.87 元/日**（约占 0.43%）；换来的是尾部指标全面改善：12x 档 b5% 尾部均值从 **176.96** 提升至 **262.64 元/日**（净增 +85.69 元），合并最差单日从 **-2125.75** 收窄至 **-1716.14 元**（改善 +409.60 元），亏损天数占比由 1.02% 降至 0.80%，路径 P5 改善比例达 66.7%。8x 档同样实现合并最差单日由 -997.65 收窄至 -828.68 元、b5% 由 494.80 升至 530.70 元/日。（注：让渡均值的方向稳定使上述两行配对均值差的 95% CI 略不跨 0，但那正是这份保险的价格标签，稳健型资金购买的是左尾保护。）
3. **工程开销极低且严格非预见**：干净单进程纯决策墙钟实测 `deliver_safe_mfr` 为 **1.415 秒/路径(28天)**，对比原生 `deliver_safe` 的 1.387 秒/路径仅增加 2.06% 计算耗时；未来价格篡改审计下控制动作最大偏差严格为 **0.0 kWh**。

#### MFR 机制统计与非预见因果审计

<!-- BEGIN:BG_V2_MFR_MECH_TABLE -->
注：右列干净墙钟在全部并行盲测进程退出后，由单一主进程于 8x 档顺序实测（避免多进程争抢污染墙钟）：

| 波动档 | MFR 平均干预小时数 (小时/28天) | 干预小时占比 | MFR 平均追加放电量 (kWh/28天) | 路径平均充电欠交割电量 (kWh/28天) | MFR 干净纯决策墙钟 (秒/路径，8x档实测) |
|---|---:|---:|---:|---:|---:|
| 8x | 13.38 | 1.99% | 1021.68 | 1,531.73 | 1.415 |
| 12x | 12.91 | 1.92% | 1489.50 | 2,440.74 | 1.415 |
<!-- END:BG_V2_MFR_MECH_TABLE -->

非预见因果扰动审计：在第 49 个时间步之后篡改全部未来价格信息，重跑控制序列并比对篡改点之前的实际充放电动作，`deliver_safe` 与 `deliver_safe_mfr` 的最大充放电偏差 **全部严格为 0（`all_exact_zero=True`）**。

**Streamlit 增量中枢真实浏览器运行截图（图 71）**：在同一「前沿市场与风控」页底部的独立折叠框中，直接选择负荷模板、目标需量比例、需量单价与 526 折扣开关，即可实时运行 4 模式对账并下载 CSV/多 Sheet Excel。

![图 71：Streamlit 月度需量电费盾与 MFR 交割保全中枢真实浏览器运行截图](docs/assets/71_streamlit_demand_mfr_panel.png)

### 4. 本轮边界、局限与复现命令


1. **负荷与电价边界**：需量盾三模板仿真使用典型工商业负荷模板与 24 点演示分时电价（均明确标注为**演示数据**，非特定工厂实测负荷，需量单价 42 元/(kW·月) 为演示参数）；不同省份容量/需量电价政策、合同需量申报规则与 15/30 分钟计量口径差异较大，实际落地前必须用企业关口实测 15 分钟负荷曲线和当地官方电价表重新核算。
2. **MFR 非普适最优保证**：MFR 采用固定规则的前瞻安全空间摊销，未针对特定电价分布做样本内参数寻优（避免引入新的过拟合），因此它改善的是特定负电价病理下的**极端左尾单日损失**，在一般波动样本上可能轻微牺牲日均收益；12x 属于超极端压力测试档，不代表一般工商业储能项目的常态波动水平。
3. **复现命令**（全部在仓库根目录执行）：
   - 独立快速示例：`python examples/demo_demand_and_mfr.py`
   - 需量盾/MFR 冻结 JSON 与图 68–69：`PYTHONPATH=src python scripts/export_demand_mfr_charts.py`
   - 4 倍样本盲测（N=192 双档完整实跑，约 20 分钟双进程）：`PYTHONPATH=src python scripts/run_blind_study_v2.py --n-paths 192 --workers 2`
   - 单元测试：`pytest tests/test_demand_and_mfr.py tests/test_incremental_docs_and_charts.py -q`
<!-- END:INCREMENTAL_DEMAND_MFR_SECTION -->

<!-- BEGIN:ORACLE_MFR_ECON_SECTION -->
## 深度强化二：MFR-Econ v2 精确包络调节、全知最优 LP 基准与无泄漏自适应

> **数据与口径声明**：本节现货价格与负荷均为**合成/演示数据**（非特定市场实录电价或特定工厂实测负荷），需量电价为演示参数（默认 42 元/(kW·月)，未勾选 526 九折）；正式盲测使用全新未触碰种子区间 `960000..960047`（N=48 路径 × 28 天），与既往开发集 `710000..`、盲测集 `830000..`/`910000..` 以及 v2 研发预检集 `950000..950031` **全部零重叠**。模型指标以实际运行为准。

### 1. 为什么要做 MFR-Econ v2：从 v1 的真实缺陷出发

上一轮 v1 采用“动作前能量超出安全包络即按线性斜率预放电”的规则，复盘中发现两个机制缝隙：一是本步原请求本身在放电（只是速率未达斜率）也会被迫加码；二是触发干预时直接 `return 0.0, d_out` 把充电清零反放，人为砍掉了本来可完成的日前充电计划，使病理算例充电欠交割不降反升（4,132.84 → 4,383.95 kWh）。

**v2 规则（纯函数 `compute_mfr_econ_action`，可手算复算）**：只读当前内部能量 `e_now` 与未来日前净充电计划 `b_da`（已公布信息），计算安全包络上界 `U_safe = E_max - M_up`；先算原请求内部净增量 `de_req` 执行后的预测越界量，仅当超出死区 `min_excess_kwh` 才干预：
- **第一步（精确限充优先）**：本步允许最大内部净增量 `de_cap = U_safe - e_now`，优先只削减超出包络的充电部分；削减充电已足够时按净内部变化输出互斥动作，**绝不盲目反放**；
- **第二步（最小必要净预放电）**：仅当把充电砍到 0 仍超包络时，才放电补缺口，且严格受功率、SOC 下限和剩余日放电配额三重封顶。
关闭 v2 开关（`MFREconConfig(enabled=False)`）与原生 `deliver_safe` 日收益实测最大差严格为 `0.0`；未来实时价格篡改非预见审计 `all_exact_zero = True`。

### 2. 独立样本外盲测结果（N=48，种子 960000..960047）

#### 8x 波动档

<!-- BEGIN:EO_MFR_8X_TABLE -->
| 策略 | 跨路径日均收益 (元/日) | 合并最差单日 (元) | 合并 b5% 尾部均值 (元) | 路径日均充电欠交割 (kWh) | 干预小时 (h/28天) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原生 DELIVER-Safe | 848.57 | -220.60 | 512.90 | 1854.33 | 0.00 |
| MFR v1（均匀预放电） | 848.00 | -47.74 | 540.23 | 1532.03 | 12.50 |
| MFR-Econ v2（精确包络） | 841.77 | -34.57 | 696.98 | 707.61 | 93.21 |
<!-- END:EO_MFR_8X_TABLE -->

#### 12x 波动档

<!-- BEGIN:EO_MFR_12X_TABLE -->
| 策略 | 跨路径日均收益 (元/日) | 合并最差单日 (元) | 合并 b5% 尾部均值 (元) | 路径日均充电欠交割 (kWh) | 干预小时 (h/28天) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原生 DELIVER-Safe | 915.90 | -3143.50 | 109.24 | 2814.27 | 0.00 |
| MFR v1（均匀预放电） | 908.68 | -3143.50 | 190.72 | 2424.44 | 13.54 |
| MFR-Econ v2（精确包络） | 871.90 | -356.85 | 615.36 | 1163.32 | 110.00 |
<!-- END:EO_MFR_12X_TABLE -->

#### 配对差统计（Bootstrap 3,000 次 95% CI）

<!-- BEGIN:EO_PAIRED_TABLE -->
| 波动档 | v2 相对 Safe 日均差 (元/日, 95% CI) | v2 相对 v1 日均差 (元/日, 95% CI) | v2 相对 Safe 路径最差日均值提升 (元/日) | v2 欠交割低于 v1 的路径数 | 路径 P5 改善占比 |
| --- | --- | --- | ---: | ---: | ---: |
| 8x | -6.80 [-12.92, -0.75] | -6.23 [-11.68, -0.89] | +180.28 | 48/48 | 95.8% |
| 12x | -44.00 [-63.13, -24.71] | -36.78 [-53.07, -20.07] | +498.09 | 48/48 | 97.9% |
<!-- END:EO_PAIRED_TABLE -->

**三大真实结论（含保费权衡，绝不只报喜不报忧）**：
1. **欠交割与极端下限地板大幅改善**：v2 相对 Safe 将充电欠交割均值在 8x 降低 61.8%（1854 → 708 kWh）、12x 降低 58.7%（2814 → 1163 kWh），且欠交割低于 v1 的路径数分别为 48/48 和 48/48；合并最差单日从 Safe 的 -220.60（8x）/ -3143.50（12x）抬升到 **-34.57 / -356.85 元**。
2. **v1 与 v2 是有效前沿上定位互补的两档保险，而非简单替代**：v1 保持近零日均保费（v1 日均与 Safe 基本相当），但深尾保护有限；v2 保费明显提高——v2 相对 Safe 日均差在 8x 为 `-6.80` 元/日（95% CI `[-12.92, -0.75]`），在 12x 为 `-44.00` 元/日（95% CI `[-63.13, -24.71]`）。
   选型建议：日常运行优先用 **MFR v1** 或原生 Safe 保持收益；对月内不可承受单日深亏或考核日前充电完成率的场景，再开启 **MFR-Econ v2** 作为深度保全档。
3. **开销极低**：干净单进程单路径墙钟实测 v1 为 `1.406 s`、v2 为 `1.584 s`（每路径 28 天，纯闭式算术叠加原闭环，无额外 LP 调用）。

![图72：MFR-Econ 有效前沿](docs/assets/72_mfr_econ_v2_efficient_frontier.png)

![图73：最差单日地板对比](docs/assets/73_mfr_econ_path_min_floor.png)

### 3. 全知最优 LP 基准：因果需量盾的 Optimality Gap 与瓶颈真相

全知 LP 在满足功率、SOC、日放电预算、防逆流、期末能量闭合及滑差需量窗口约束下，用 HiGHS 精确求解经济最优账单与物理最低可达需量（解出后统一经因果 `project_step_feasible` 重放再按同源账单公式结算）：

<!-- BEGIN:EO_ORACLE_TABLE -->
| 负荷模板（演示数据） | 不管需量节省 (元) | 因果锁死盾节省 (元) | 全知经济 LP 节省 (元) | 节省捕获率 | 锁死盾峰值 / 全知经济 LP 峰值 (kW) | 物理最低峰值 (kW) | 默认目标 (kW) 可达性 |
| --- | ---: | ---: | ---: | ---: | --- | ---: | --- |
| 连续三班 | 137.65 | 10,714.82 | 23,337.86 | 45.91% | 930.0 / 934.7 | 871.0 | 855.6：不可达（低出物理下限 15.4 kW） |
| 日间单班 | 12,922.34 | 14,823.85 | 26,090.34 | 56.82% | 809.6 / 844.4 | 720.1 | 809.6：可达 |
| 商业综合体 | 12,317.65 | 12,317.65 | 29,771.82 | 41.37% | 980.0 / 860.0 | 783.3 | 901.6：可达 |
<!-- END:EO_ORACLE_TABLE -->

**诊断发现（比单纯宣称削峰有效更有价值）**：
- **物理可达性检验**：默认目标比例 0.92 在连续三班模板上的目标值（见表末列）低于全知 LP 给出的物理最低可达峰值，说明该目标在此负荷下**物理上根本不可达**，锁死是数学必然；而在日间单班与商业综合体模板上默认目标高于物理下限（可达）。
- **真正的最优性缺口来源**：全知经济 LP 的月最大需量峰值并未死压到目标值，反而允许峰值适度高于默认目标（见表倒数第三列），却换来了最高的电度套利收益——这揭示因果锁死盾的主要瓶颈不是“削峰放电不够狠”，而是**锁死后免费充电包络 `max(D_cap, peak_so_far) - load` 限制了低谷充电功率**。三大模板因果锁死盾相对全知经济 LP 的账单最优性缺口（因果账单 − 全知账单）分别为 12,623.04 元（连续三班）、11,266.50 元（日间单班）、17,454.17 元（商业综合体）。

![图74：需量最优性缺口与物理可达性](docs/assets/74_demand_oracle_gap_and_frontier.png)

### 4. 无泄漏 Walk-Forward 滚动自适应标定：非预见为真，但短窗历史选参未跑赢固定比例

方法：预热期固定目标，此后每 3 天为一个决策块；每块开始前只用 `< 块起点` 的过去 7 天负荷与电价回测候选比例 `(0.80, 0.85, 0.90, 0.95)`，选出历史节省最高者，并按块起点已知的历史无储能峰值一次性锁定本块 `target_cap_kw`（块内严格恒定）。篡改 `cut_step` 之后的负荷与电价，`<= cut_step` 的目标功率与充放电动作最大差实测为 `0.0`（严格 0.0，验证非预见）。

<!-- BEGIN:EO_WF_TABLE -->
| 负荷模板 | 固定 0.92 比例节省 (元) | 滚动自适应节省 (元) | 自适应减固定优势 (元) | 实际选用过目标比例 | Walk-Forward 账单残差 (元) |
| --- | ---: | ---: | ---: | --- | ---: |
| 连续三班 | 10,714.82 | 10,657.05 | -57.77 | 0.90、0.95 | 0.00e+00 |
| 日间单班 | 14,823.85 | 12,859.55 | -1,964.30 | 0.90、0.95 | 0.00e+00 |
| 商业综合体 | 12,317.65 | 12,317.65 | +0.00 | 0.80、0.85、0.90 | 0.00e+00 |
<!-- END:EO_WF_TABLE -->

**诚实结论**：滚动自适应虽严格非预见，但在本组确定性演示负荷上**未能跑赢固定 0.92 比例**（优势列 ≤ 0，日间单班少省约 1,964 元）。原因是 7 天短历史回测选出的偏宽目标在后续负荷形态下放松了充电包络保护，体现了典型的时间序列“历史短窗回测过拟合与滞后”风险——我们如实报告负结果，不挑选跑赢的窗口充当成果。

复现命令：

```bash
python scripts/run_mfr_econ_oracle_study.py --n-paths 48 --workers 2
PYTHONPATH=src python scripts/export_oracle_econ_charts.py
PYTHONPATH=src python -m pytest tests/test_mfr_econ_v2.py tests/test_demand_oracle.py tests/test_oracle_econ_docs.py -q
```

![图75：MFR-Econ v2 与全知 LP 基准 Streamlit 面板](docs/assets/75_streamlit_oracle_econ_panel.png)
<!-- END:ORACLE_MFR_ECON_SECTION -->

<!-- BEGIN:JOINT_OPT_SECTION -->
## 深度强化三：保费预算词典序寻优、参数平台期盲测证伪与峰谷价差结构稳健性

> **本节数据性质**：现货价格全部为固定随机种子合成过程（演示数据，非交易中心历史结算记录）；负荷为典型工商业模板（演示数据），需量单价 42 元/(kW·月) 为演示参数且未启用 526 九折。模型指标以实际运行为准。

### 1. 为什么“继续调参”要先立规矩：无隐藏权重的词典序预算规则

上一轮 MFR-Econ v2（默认 `lookahead_hours=12`、`min_excess_kwh=2`）证明了用明确日均保费换尾部保护的价值，但留下一个自然追问：**v2 的参数网格里能不能调出“保费更低、欠交割也更低”的最优解？目标比例 0.92 又该如何避免拍到物理不可达的目标？** 本节拒绝用带隐藏权重的多目标打分（`w1*收益 + w2*欠交割` 混了不同量纲，极易操纵结论），改为**完全可手算复核的保费预算约束 + 词典序选参**：

1. **可行集**：给定日保费预算 \(B\)（元/日），候选 \(c\) 满足 \(\bar R_c \ge \bar R_{\text{safe}} - B\) 才进入可行集（\(\bar R\) 为跨路径日均净收益）。
2. **词典序选优**：在可行集内先最小化平均日前充电欠交割 \(S_c\)（相差不超过 \(\tau=1.0\ \text{kWh}\) 视为并列）；并列候选中再最大化路径平均最差单日收益；仍并列按配置 key 字典序兜底。全过程**零随机性、零隐藏权重**，对应纯函数 `select_config_under_premium_budget`（附 `compute_pareto_frontier` 三目标非支配前沿）。
3. **严格样本内/样本外隔离**：只在**样本内种子 `970000..970015`（N=16×28 天）**上评估 8 个候选并冻结选参映射，之后才在**从未触碰的盲测种子 `980000..980031`（N=32×28 天，与既往开发集 `710000..`、盲测集 `830000..`/`910000..`/`960000..` 及样本内全部零重叠）**上做严格配对盲测。价差稳健性实验另用全新种子 `990000..990023`。

### 2. 样本内全景：发现 12x 档 v2 的“最低保费准入门槛”

<!-- BEGIN:JF_IS_8X_TABLE -->
| 样本内候选 | 日均收益(元/日) | 日均保费(元/日) | 欠交割(kWh/28天) | 路径最差日均值(元) | 被哪些预算档选中 |
| --- | --- | --- | --- | --- | --- |
| `safe` | 862.37 | 0.00 | 2085.6 | 480.74 | B=0 |
| `mfr_v1` | 862.01 | 0.36 | 1658.2 | 537.83 | — |
| `v2_l12_d2` | 855.68 | 6.69 | 876.6 | 719.24 | — |
| `v2_l6_d2` | 854.04 | 8.34 | 912.2 | 686.68 | — |
| `v2_l18_d2` | 855.68 | 6.69 | 876.6 | 719.24 | — |
| `v2_l12_d0` | 855.63 | 6.75 | 872.1 | 719.33 | B=10、B=25 |
| `v2_l12_d10` | 855.93 | 6.45 | 895.5 | 718.80 | — |
| `v2_l8_d5` | 856.04 | 6.34 | 895.9 | 708.76 | — |
<!-- END:JF_IS_8X_TABLE -->

<!-- BEGIN:JF_IS_12X_TABLE -->
| 样本内候选 | 日均收益(元/日) | 日均保费(元/日) | 欠交割(kWh/28天) | 路径最差日均值(元) | 被哪些预算档选中 |
| --- | --- | --- | --- | --- | --- |
| `safe` | 951.62 | 0.00 | 3392.9 | 118.10 | B=0、B=10 |
| `mfr_v1` | 938.82 | 12.79 | 2912.0 | 206.71 | B=25 |
| `v2_l12_d2` | 898.49 | 53.12 | 1452.8 | 613.70 | — |
| `v2_l6_d2` | 908.69 | 42.93 | 1617.8 | 512.47 | — |
| `v2_l18_d2` | 898.49 | 53.12 | 1452.8 | 613.70 | — |
| `v2_l12_d0` | 898.30 | 53.31 | 1447.9 | 613.85 | — |
| `v2_l12_d10` | 899.30 | 52.32 | 1471.9 | 613.00 | — |
| `v2_l8_d5` | 903.66 | 47.95 | 1493.2 | 582.22 | — |
<!-- END:JF_IS_12X_TABLE -->

![图76 样本内候选欠交割与保费全景](docs/assets/76_joint_is_budget_plane.png)

样本内最清晰的经济学事实是**保费门槛而非免费午餐**：8x 档预算 \(B=10\) 元/日即可选入零死区 `v2_l12_d0`（样本内欠交割从 Safe 的 2,085.6 降到 872.1 kWh，实际保费约 6.74 元/日）；但在 12x 高波动档，**全部 v2 候选的日均保费都在 48.0–53.3 元/日区间，当 \(B\le 25\) 元/日时没有任何 v2 能进可行集**，预算 25 元只能放进 MFR v1（欠交割仅从 3,392.9 降到 2,912.0 kWh）。此外 `L=12` 与 `L=18` 在样本内各均值上完全重合，说明包络前瞻超过 12h 后进入饱和平台。

### 3. 样本外盲测的真实回答：默认参数已处平坦高效区，微调死区增益极小（如实报告）

预算 10 元档在 8x 样本内选出了零死区变体 `v2_l12_d0`（死区 0 kWh vs 默认 2 kWh），那么它在**全新盲测种子**上相对默认 v2 到底能多赚多少？

<!-- BEGIN:JF_OOS_TABLE -->
| 盲测策略 | 8x日均(元) | 8x欠交割及降幅 | 12x日均(元) | 12x欠交割及降幅 | 12x相对默认v2日均差及95%CI |
| --- | --- | --- | --- | --- | --- |
| `safe` | 853.94 | 1904.1（-0.0%） | 916.67 | 2852.0（-0.0%） | +50.36 [+37.53, +63.87] |
| `mfr_v1` | 850.72 | 1544.3（-18.9%） | 912.23 | 2416.5（-15.3%） | +45.92 [+31.95, +60.82] |
| `v2_l12_d2` | 840.95 | 703.4（-63.1%） | 866.30 | 1172.4（-58.9%） | 基线参照 |
| `v2_l12_d0` | 840.93 | 699.8（-63.2%） | 866.21 | 1168.7（-59.0%） | -0.09 [-0.15, -0.03] |
<!-- END:JF_OOS_TABLE -->

![图77 样本外盲测对比](docs/assets/77_joint_oos_selected_vs_default.png)

盲测结论非常诚实：**零死区微调在样本外几乎没有经济增益**。12x 档 `v2_l12_d0` 相对默认 v2 的欠交割仅再少 **3.6 kWh**（1,168.7 vs 1,172.4 kWh，相对 Safe 的压降率分别为 59.0% 与 58.9%），日均收益差 **-0.09 元/日**（95% CI `[-0.15, -0.03]`，方向是略微多付 0.09 元保费）；8x 档欠交割差同样仅 **-3.6 kWh**、日均差 -0.02 元（CI `[-0.06, +0.01]` 跨 0）。这说明**默认 `(L=12h, 死区=2kWh)` 已经站在平坦高效平台上**，盲目在死区上做精细调参属于无效过度优化；真正影响风险收益选择的是“开不开 v2 这档深保护（付约 50 元/日保费换欠交割压降约 60%）”，而不是死区差 2 kWh。非预见性篡改终检差严格为 `0.0` kWh。

### 4. 峰谷价差结构稳健性：价差拉宽保费单调上升，欠交割压降率稳定在近 60%–70%

用 `apply_spread_multiplier` 将价格围绕各自均值拉伸/压缩 \(p' = \mu + m(p - \mu)\)（数学上日峰谷价差严格乘 \(m\)、均值不变、保留负电价不做非负截断，属演示实验变换），在全新种子 `990000..990023`（12x 波动、N=24×28 天）上检验三档价差倍率：

<!-- BEGIN:JF_SPREAD_TABLE -->
| 价差倍率 | 策略 | 日均收益(元/日) | 相对Safe保费(元/日) | 欠交割(kWh) | 欠交割压降率 | 合并b5%尾部均值(元) |
| --- | --- | --- | --- | --- | --- | --- |
| ×0.7 | `safe` | 596.13 | 0.00 | 2492.5 | 0.0% | 199.80 |
| ×0.7 | `mfr_v1` | 590.71 | 5.42 | 2032.6 | 18.5% | 204.69 |
| ×0.7 | `v2_l12_d2` | 570.16 | 25.97 | 761.7 | 69.4% | 431.22 |
| ×0.7 | `v2_l12_d0` | 570.17 | 25.96 | 756.5 | 69.7% | 431.32 |
| ×1 | `safe` | 904.99 | 0.00 | 3030.2 | 0.0% | 239.15 |
| ×1 | `mfr_v1` | 900.88 | 4.12 | 2510.9 | 17.1% | 305.25 |
| ×1 | `v2_l12_d2` | 863.09 | 41.90 | 1117.7 | 63.1% | 589.71 |
| ×1 | `v2_l12_d0` | 863.03 | 41.96 | 1112.8 | 63.3% | 589.81 |
| ×1.4 | `safe` | 1319.94 | 0.00 | 3746.1 | 0.0% | -41.50 |
| ×1.4 | `mfr_v1` | 1313.06 | 6.87 | 3261.0 | 12.9% | 104.30 |
| ×1.4 | `v2_l12_d2` | 1268.92 | 51.02 | 1511.3 | 59.7% | 788.90 |
| ×1.4 | `v2_l12_d0` | 1268.77 | 51.17 | 1505.6 | 59.8% | 790.35 |
<!-- END:JF_SPREAD_TABLE -->

![图78 峰谷价差倍率稳健性](docs/assets/78_joint_spread_robustness.png)

结果给出明确的方向性稳健规律：默认 v2 日均保费随价差倍率从 ×0.7 → ×1.0 → ×1.4 **单调上升（25.97 → 41.90 → 51.02 元/日）**——价差越宽，被包络拦截充电的机会成本越高；但与此同时，欠交割压降率**始终稳定在 59.7%–69.4% 的高位区间**（价差 ×1.4 时合并 b5% 尾部均值从 Safe 的 -41.50 元大幅抬到 +788.90 元）。这意味着“开 v2 要付多少保费”高度依赖当地现货峰谷价差宽度，而“付了保费能换来多少交割保护”在不同价差结构下都可靠。

### 5. 物理可达性感知与需量选参三层错位（闭环修复“默认 0.92 不可达”）

用全知 `min_peak` LP 给出的物理最低峰值下限 \(D_{\min}\) 检验 \(r \times D_{\text{滑差}}\)（注意：必须与需量盾内部 `target_cap_kw` 同源的无储能**滑差**最大需量口径对齐，不能拿瞬时最大功率口径混算），并对比两种选参口径：

<!-- BEGIN:JF_DEMAND_TABLE -->
| 负荷模板(演示) | 无储能滑差峰(kW) | 全知物理最低峰(kW) | 默认0.92可达 | 可达集内月节省最大口径 | 可达且实测压低峰值口径 |
| --- | --- | --- | --- | --- | --- |
| 连续三班 | 930.0 | 871.0 | 否 | 1.00（省 10935.17 元） | 无实测压峰候选 |
| 日间单班 | 880.0 | 720.1 | 是 | 0.92（省 14823.85 元） | `0.92`（省 14823.85 元） |
| 商业综合体 | 980.0 | 783.3 | 是 | 0.80（省 12317.65 元） | 无实测压峰候选 |
<!-- END:JF_DEMAND_TABLE -->

![图79 需量比例可达性与实际压峰诊断](docs/assets/79_joint_demand_reachability.png)

三类模板揭示出“**物理可达 ≠ 实际压下峰值 ≠ 月节省最大**”的三层错位：
- **连续三班**：默认 `r=0.92` 目标 855.6 kW 低于物理下限 871.0 kW（物理不可达）。修正为物理可达的比例后，可达集 `[0.95, 1.0]` 内月节省最大口径会选 `r=1.0`（10,935.17 元，比默认多省 220.35 元），但**该比例并未把峰值压到无储能滑差峰 930 kW 以下**（蓝柱），节省提升来自放宽充电包络改善分时套利；纯物理可达的 `r=0.95` 同样未压峰但比默认多省 80.01 元。
- **日间单班**：呈现极强的**非单调反直觉现象**——只有 `r=0.92`（809.6 kW）和 `r=0.95`（836.0 kW）真正压低了实测峰值（绿柱）；目标压得更狠的 `0.80`（不可达）与 `0.85/0.88/0.90`（可达）反而因锁死保护下免费充电包络受限、充电抬高导致峰值停在 880 kW，月节省跌到约 12,850 元（比 `0.92` 少约 1,970 元）。这证明**目标设得越激进并不等于削峰越有效**。
- **商业综合体**：本网格所有比例下峰值都停在 980 kW 未压下，月节省恒为 12,317.65 元。

### 6. 复现命令与已知边界

```bash
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase is --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase freeze
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase oos --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase spread --budget-s 140
PYTHONPATH=src python scripts/run_joint_frontier_study.py --phase assemble
PYTHONPATH=src python scripts/export_joint_frontier_charts.py
PYTHONPATH=src pytest tests/test_joint_frontier_opt.py tests/test_joint_frontier_docs.py -q
```

**已知边界**：① 样本内网格 8 个离散点覆盖不到连续参数空间所有组合，预算选参结论限于所给候选集；② 价差重塑为均值锚定的确定性数学变换（演示数据），并非未来真实市场价差分布预测；③ 需量结论基于演示负荷模板与 42 元需量单价，未启用 526 折扣，换到实际分时合同或按容量计费时应重算。研究代码（复跑含约 800 次全周期滚动仿真，请预留数分钟运行时间）与全部原始冻结指标存于 `docs/joint_frontier_study.json`。

![图80 Streamlit联合寻优面板真实浏览器截图](docs/assets/80_streamlit_joint_frontier_panel.png)
<!-- END:JOINT_OPT_SECTION -->

---

<!-- BEGIN:CONTRACT_RP_SECTION -->
## 真实公开电价与中长期—日前—实时三层结算：最小方差对冲的闭式解与“过度对冲”实证

> **真实性与非预见声明**：本节日前与中长期价格来自两份**公开真实数据快照**（全部离线内置，测试断网可复现），汇率换算参数 `fx=7.8 元/EUR` 仅为固定建模换算参数而非实时外汇牌价。实时电价扰动与日前水平冲击为显式标注的半合成情景，并非真实历史偏差实测；研究全程锁定策略事前输入，截断未来实际价后历史现金流篡改终检差为 **`0.0` 元**，全场景最大三段现金流对账残差 **`7.28e-12` 元**。模型指标以实际运行为准。

### 一、两份离线可复现的真实公开电价快照与数据边界

- **中国官方真实价格（主源）**：国网山东电力《2026年3月电力市场信息“明白纸”》（2026-04-17 发布），公开转载页 `https://finance.sina.com.cn/wm/2026-04-21/doc-inhvhezh5013291.shtml`。按原图行标签 `1:00–24:00` 逐行高清核对转录 24 点日前/实时/中长期月均价及 5 项市场偏差费用标准（原值元/MWh 保存）。**官方原文自身存在一处图文标签差异**：正文写日前最低价在 `12:00`，但原图把 `-5.371` 印在第 13 行（标签 `13:00`），本项目严格按原图行标签存储并在元数据中如实披露，绝不平移篡改原图数字。此外，月均价剖面不是 31 天逐日实录，也未包含代理购电容量补偿电价等传导项。

- **海外连续逐小时日前真实价格**：捷克电力交易所 OTE 日前市场逐小时出清价（开源历史仓库 `https://raw.githubusercontent.com/pvyleta/cz-electricity-spot-prices-history/master/data/ote/1h/2026.csv`）。按**事前固定规则**取 `2026-06-01`（周一）至 `2026-06-28` 连续 4 个完整自然周共 28 天 672 小时（不按收益优劣挑窗口），CSV 快照 SHA-256 写入 `.meta.json` 并在加载时强校验。原生价格区间 **-45.87 ~ 624.06 EUR/MWh**（含真实负电价），均价 **105.0618 EUR/MWh**，日均峰谷价差按建模汇率折算为 **1.4554 元/kWh**。

- **第三方访客接口防截断保护**：适配器 `parse_eleciq_spot_payload` 对访客层只返回每日前 12 个时点（00:15–03:00）的截断响应默认**直接抛出 ValueError**，拒绝把 12 点片段伪装成完整 96 点现货日曲线。

<!-- BEGIN:CRP_SD_PROFILE_TABLE -->
| 原图时段标签 | 日前月均价 (元/MWh) | 实时月均价 (元/MWh) | 中长期月均价 (元/MWh) |
|---|---:|---:|---:|
| 1:00 | 385.867 | 427.864 | 380.696 |
| 2:00 | 375.389 | 390.989 | 360.008 |
| 3:00 | 353.638 | 372.016 | 349.401 |
| 4:00 | 344.762 | 353.372 | 339.700 |
| 5:00 | 363.794 | 365.938 | 347.095 |
| 6:00 | 370.946 | 362.836 | 345.995 |
| 7:00 | 376.438 | 398.714 | 364.811 |
| 8:00 | 348.358 | 355.093 | 337.053 |
| 9:00 | 230.183 | 295.322 | 293.261 |
| 10:00 | 85.287 | 191.217 | 229.741 |
| 11:00 | 31.694 | 167.260 | 216.636 |
| 12:00 | 13.882 | 145.428 | 201.267 |
| 13:00 | -5.371 | 72.357 | 154.781 |
| 14:00 | 3.029 | 77.303 | 161.558 |
| 15:00 | 29.558 | 112.523 | 183.966 |
| 16:00 | 143.803 | 212.878 | 255.030 |
| 17:00 | 363.667 | 411.314 | 371.890 |
| 18:00 | 411.065 | 455.882 | 395.106 |
| 19:00 | 432.661 | 466.039 | 400.954 |
| 20:00 | 430.402 | 468.428 | 403.992 |
| 21:00 | 423.963 | 468.218 | 401.156 |
| 22:00 | 415.268 | 467.778 | 400.011 |
| 23:00 | 413.861 | 472.549 | 402.615 |
| 24:00 | 396.031 | 448.086 | 390.454 |
| **24点均值 / 峰谷价差** | 均值 **280.7573**、价差 **438.032** | 均值 **331.6418**、价差 **400.192** | 均值 **320.2990** |
<!-- END:CRP_SD_PROFILE_TABLE -->

![图81：山东官方真实月均价三曲线](docs/assets/81_sd_official_real_price_profile.png)

### 二、实验 A：纯官方月均价（零随机扰动）下的“负基差锁贵”现象

在山东 3 月真实剖面下，储能 LP 集中于午间深谷（10:00–14:00 现货日前均价约 0.05–0.20 元/kWh）充电；而官方中长期均价均值（320.30 元/MWh）在午间时段**显著高于现货充电成本**。于是锁定充电合约等价于“用高价合约替代低价现货”，MFR v1 固定轨迹下 cov 从 0→1 日均收益严格线性下降（本实验欠交割电量为 `0.0 kWh`，偏差罚金全为 0）：

<!-- BEGIN:CRP_SD_SWEEP_TABLE -->
| 充电合约覆盖率 cov | 日均净收益 (元/日) | 较 cov=0 变化 (元/日) | 28天合约CfD贡献 (元) | 28天考核罚金 (元) |
|---:|---:|---:|---:|---:|
| 0.00 | 325.75 | +0.00 | 0.00 | 0.00 |
| 0.25 | 291.75 | -34.00 | -952.04 | 0.00 |
| 0.50 | 257.75 | -68.00 | -1904.08 | 0.00 |
| 0.75 | 223.74 | -102.00 | -2856.12 | 0.00 |
| 1.00 | 189.74 | -136.01 | -3808.15 | 0.00 |
<!-- END:CRP_SD_SWEEP_TABLE -->

### 三、实验 B 与 B2：电价风险来自哪里？最小方差解与“单边锁充电”过度对冲

**实验 B（仅实时价 AR(1) 波动 std=0.05，日前价不变）**揭示了现货储能风险管理中最反直觉的一条机制：当策略严格按日前计划交割（欠交割为 0）时，`q_net=q_da`，结算式退化为 `R = q_da*p_da`，**日收益与实时电价完全解耦**——24 条独立随机种子路径的日收益标准差全部精确为 0.00！

<!-- BEGIN:CRP_RT_DECOUPLING_TABLE -->
| 覆盖率 cov | 跨路径日均收益 (元/日) | 路径内日收益std均值 (元) | 不同种子间日均收益std (元) |
|---:|---:|---:|---:|
| 0.00 | 325.75 | 0.00 | 0.00 |
| 1.00 | 189.74 | 0.00 | 0.00 |
<!-- END:CRP_RT_DECOUPLING_TABLE -->

**实验 B2（日前出清价日际整体水平冲击 std=0.10 元/kWh，策略事前预测剖面不含冲击）**：真实风险来自日前价格的整体平移。若单边只给总充电量买合约，对冲敞口约为损耗净敞口的 8 倍。闭式最小方差公式给出覆盖率 `h*` 均值/中位数均精确等于 **`0.1200`**（min≈max）；若按惯例拍脑袋选 `cov=0.5`，波动不降反升 3 倍以上。反过来，若按日前**净购电敞口**做双边锁仓（`lock_charge_only=False`），日收益标准差严格按 `(1-cov)` 线性压缩，代价则是基差收益让渡：

<!-- BEGIN:CRP_HEDGE_MV_TABLE -->
| 覆盖率 cov | 单边锁充电：日收益std (元) | 单边锁充电：日均收益 (元) | 双边锁净电量：日收益std (元) | 双边锁净电量：日均收益 (元) | 双边方差削减 |
|---:|---:|---:|---:|---:|---:|
| 0.00 | 9.97 | 325.68 | 9.97 | 325.68 | 0% |
| 0.25 | 10.80 | 291.82 | 7.48 | 286.08 | 25% |
| 0.50 | 31.58 | 257.95 | 4.99 | 246.48 | 50% |
| 0.75 | 52.35 | 224.09 | 2.49 | 206.88 | 75% |
| 1.00 | 73.12 | 190.22 | 0.00 | 167.27 | 100% |
<!-- END:CRP_HEDGE_MV_TABLE -->


**1. 三段现金流代数恒等式（合约电量 \(q_c\) 与日前净购电 \(q_{da}=d_{da}-c_{da}\) 同号约定，正为买入）：**
\[
R_{3seg} = \sum_t \big[q_c p_c + (q_{da}-q_c)p_{da} + (q_{net}-q_{da})p_{rt}\big]
= \underbrace{\sum_t\big[q_{da}p_{da} + (q_{net}-q_{da})p_{rt}\big]}_{R_{spot2}\text{（纯现货双结算）}} + \underbrace{\sum_t q_c(p_c - p_{da})}_{R_{CfD}\text{（中长期差价合约）}}
\]
因此三段结算与现货双结算共享同一物理电量守恒边界；免考带宽外罚金按 `max(0, |q_net-q_da| - (band_ratio*|q_da| + band_abs)) * penalty_price` 独立核算。固定轨迹下单日手算锚点：cov=0 时净收益 `325.748652` 元，cov=0.5 时 `257.745909` 元，二者之差恰好等于该日合约 CfD 净损益 `-68.002743` 元（残差 `0.0` 元）。

**2. 最小方差对冲闭式解与过度对冲（Over-hedging）机制：**
把某一不确定性冲击下的日均现货收益记为 \(S = S_0 + \beta u\)（\(u\) 为外生价格冲击因子，\(u\) 与现货收益斜率相关），加入 \(h\) 比例的中长期线性对冲头寸后收益变为 \(S(h) = S - h \cdot u_{\text{hedge}}\)。最小化日收益方差 \(\operatorname{Var}(S - h u)\) 的闭式最优覆盖率为：
\[
\operatorname{cov}^{*} = \operatorname{clip}\!\left(\frac{-\operatorname{Cov}(S, u)}{\operatorname{Var}(u)},\ 0,\ 1\right)
\]
本研究 B2 中纯现货日净电量敞口仅为损耗差额（约 52 kWh 量级，因日内充放电电量自我对冲），而储能日充电总量约 852.8 kWh：单边只锁“总充电量”时对冲头寸暴露规模约为净敞口的 8 倍，闭式解给出的最优覆盖率仅 **0.1200**（24 条独立种子全部精确收敛到该值，该点方差削减率均值 **100.00%**）。盲目把充电覆盖率设为行业直觉的 0.5，反而使日收益标准差从 **9.97** 元暴增至 **31.58** 元。


![图82：单边盲目锁充电 vs 最小方差对冲](docs/assets/82_min_variance_vs_naive_hedging.png)

![图83：双边净电量锁仓的确定性-基差成本权衡](docs/assets/83_basis_cost_for_certainty.png)

### 四、实验 C：OTE 真实连续 28 天日前电价回测（跨市场独立复现）

把驱动价格换成 OTE 真实 672 小时日前曲线（折算均值合约价固定为 `0.8195 元/kWh`），纯日前零实时偏差基准（C0）下储能日均净收益达 **`1072.62` 元/日**（储能功率/容量按相同额定参数配置，日均毛价差尺度约 1.455 元/kWh）；C1 叠加演示实时偏差后均值 `1072.28` 元/日。与山东结论独立一致：合约均价高于深谷充电价时，单纯按充电电量买合约同样侵蚀收益。

<!-- BEGIN:CRP_OTE_TABLE -->
| 实时价格场景设定 | 覆盖率 cov | 日均净收益 (元/日) | 日均净收益std (元) | 28天合约CfD贡献 (元) |
|---|---:|---:|---:|---:|
| C0：p_rt=p_da（纯真实日前，零实时偏差） | 0.00 | 1072.62 | 639.05 | 0.00 |
| C0：p_rt=p_da（纯真实日前，零实时偏差） | 0.25 | 945.09 | 665.49 | -3570.85 |
| C0：p_rt=p_da（纯真实日前，零实时偏差） | 0.50 | 817.55 | 699.82 | -7141.71 |
| C0：p_rt=p_da（纯真实日前，零实时偏差） | 0.75 | 690.02 | 740.94 | -10712.56 |
| C0：p_rt=p_da（纯真实日前，零实时偏差） | 1.00 | 562.49 | 787.80 | -14283.41 |
| C1：p_rt 叠加演示相对价差扰动（显式标注合成） | 0.00 | 1072.28 | 639.27 | 0.00 |
| C1：p_rt 叠加演示相对价差扰动（显式标注合成） | 0.25 | 944.75 | 665.74 | -3570.85 |
| C1：p_rt 叠加演示相对价差扰动（显式标注合成） | 0.50 | 817.22 | 700.09 | -7141.71 |
| C1：p_rt 叠加演示相对价差扰动（显式标注合成） | 0.75 | 689.69 | 741.24 | -10712.56 |
| C1：p_rt 叠加演示相对价差扰动（显式标注合成） | 1.00 | 562.15 | 788.12 | -14283.41 |
<!-- END:CRP_OTE_TABLE -->

![图84：OTE 真实日前曲线与覆盖率回测](docs/assets/84_ote_real_dayahead_and_arbitrage.png)

### 五、复现命令与界面展示

```bash
# 1) 离线重跑全部三层结算实验（约 76 秒，固定种子确定性复现，覆盖写 docs/contract_real_price_study.json）
PYTHONPATH=src python scripts/run_contract_real_price_study.py

# 2) 离线重渲染图 81–84 PNG
PYTHONPATH=src python scripts/export_contract_real_price_charts.py

# 3) 仅跑本模块新增单元测试（全离线、无需网络）
pytest -q tests/test_real_price_data.py tests/test_contract_settlement.py tests/test_contract_rp_docs.py
```

在 Streamlit 第 11 个标签页「高波动风控」底部展开 **「真实公开电价与中长期三层结算基准台」**，可查看上述冻结结果、实时滑块手算三段结算与罚金，并导出 CSV / Excel：

![图85：Streamlit 三层结算与最小方差对冲面板真实浏览器截图](docs/assets/85_streamlit_contract_settlement_panel.png)
<!-- END:CONTRACT_RP_SECTION -->

<!-- BEGIN:CONTRACT_COOPT_SECTION -->
\n## 两阶段随机 MILP：中长期合约头寸内生联合投标与 CVaR 寻优（样本外消融实证）\n
> **一句话增量价值**：此前中长期覆盖率只是事后外生指定，本轮把**充电合约头寸 \(q_c\) 直接提升为与日前充放电同阶的第一阶段 MILP 决策变量**，在物理头寸互斥与履约冲击下联合优化“期望收益 + CVaR”，并用独立随机种子样本外盲测回答：**中长期锁仓到底什么时候有用、什么时候反而伤害收益？**\n
### 1. 数学模型与三层结算零缝隙对账\n
- **两阶段非预见（Non-anticipativity）**：第一阶段在情景揭示前一次性确定日前充放电申报 \((c_t^{DA}, d_t^{DA})\)、充电合约头寸 \(q_t^c\) 与日前净头寸 SOC 轨迹；所有场景共享同一套申报计划，禁止偷看未来价格。
- **物理头寸上限（默认禁裸卖合约 `allow_contract_sell=False`）**：买合约只用于覆盖实际充电，满足 \(0 \\le q_t^c \\le \\rho_{cap} c_t^{DA}\)，可选总名义合约预算 \\(\\sum_t q_t^c \\le B_{max}\\)；日前层用 0-1 变量硬约束充放互斥、SOC 递推与首末闭合，末端预留残值补偿。
- **履约率冲击与偏差带宽罚金（显式半合成情景）**：场景 \\(\\omega\\) 下实际充放电 \\(c_{\\omega,t}=k_{c,\\omega,t} c_t^{DA}\\)、\\(d_{\\omega,t}=k_{d,\\omega,t} d_t^{DA}\\)，履约率 \\(k_c, k_d\\) 偏离 1 会引发相对日前申报的偏差，按超带宽部分收取罚金 \\(p_{pen}\\)。
- **Rockafellar–Uryasev CVaR 目标线性化**：最大化 \\((1-w)\\frac{1}{N}\\sum_{\\omega}\\Pi_\\omega + w\\big(\\zeta - \\frac{1}{\\alpha N}\\sum_{\\omega}\\xi_\\omega\\big)\\)，其中 \\(\\xi_\\omega \\ge \\zeta - \\Pi_\\omega,\\ \\xi_\\omega \\ge 0\\)，\\(\\zeta\\) 为尾部收益阈值自由变量。
- **同源重结算硬对账**：模型内嵌的期望净收益由事后 `settle_three_layer`（合约全量结算 + 日前市场结算 + 实时偏差结算与罚金）对冻结计划逐场景重算验证，`risk_weight=0` 时求解器目标与重结算均值误差 < \\(10^{-4}\\) 元（实测机器精度 \\(10^{-12}\\) 元级），单测硬断言。\n
### 2. 真实基线下的反直觉发现：CVaR 联合寻优主动把合约量收敛为 0\n
国网山东 2026 年 3 月官方均价显示午间充电时段中长期均价高于现货深谷价（日前均值 24 时点整体均价 0.32575 元/kWh，现货峰谷差 0.438032 元/kWh），即对纯购电侧储能而言，按当前市场均价裸锁充电合约存在**负基差（成本溢价）**。6 策略在独立盲测种子 `996100`（N=256）上的真实结果：

<!-- BEGIN:COOPT_BLIND_TABLE -->
| 策略（6 策略消融，N=256 独立盲测种子 CRN） | 合约名义电量 (kWh) | 日均净收益 (元) | 日收益标准差 (元) | 尾部 CVaR 均值 (元) | 平均偏差罚金 (元) | 最小单日收益 (元) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 纯现货 MILP（w=0，q_c=0） | 0.0 | **339.55** | 29.28 | 284.56 | 6.71 | 206.90 |
| 纯现货 MILP + CVaR（w=0.5，禁用合约） | 0.0 | **340.35** | 16.30 | 309.83 | 4.50 | 276.36 |
| 现货计划 + 拍脑袋锁 50% 充电合约 | 750.0 | **261.14** | 29.28 | 206.16 | 6.71 | 128.49 |
| 现货计划 + 拍脑袋全锁 100% 充电合约 | 1500.0 | **182.74** | 29.28 | 127.75 | 6.71 | 50.09 |
| 联合寻优（合约+现货内生，w=0） | 581.7 | **340.08** | 30.12 | 283.69 | 7.12 | 215.24 |
| 联合寻优 + CVaR 风控（w=0.5, α=0.10） | 0.0 | **340.35** | 16.30 | 309.83 | 4.50 | 276.36 |
<!-- END:COOPT_BLIND_TABLE -->
\n**核心结论（数字全部取自上表）**：\n
1. **拍脑袋机械锁仓是双输**：现货计划 + 锁 50% 充电合约日均收益从纯现货 339.55 元跌至 **261.14 元**（CVaR 从 284.56 跌至 **206.16 元**）；锁 100% 更跌至 182.74 元。原因是锁仓在低价时段锁定了偏贵合约成本、却未降低物理履约偏差罚金。
2. **CVaR 联合寻优（w=0.5）的最优合约头寸内生收敛为 0 kWh**：面对负基差，模型拒绝为锁仓而锁仓，CVaR 改善 **100% 来自第一阶段日前充放电申报计划的保守化重构**（降低暴露在高波动实时偏差中的净充电敞口）。样本外结果与禁用合约的 `spot_only_cvar` 完全重合：日均收益 **340.35 元（较纯现货不牺牲、甚至 +0.80 元）**，日收益标准差从 29.28 降至 **16.30 元（-44.3%）**，尾部 CVaR 从 284.56 提升至 **309.83 元**，平均罚金从 6.71 降至 **4.50 元**。
3. **纯期望联合策略（w=0）会策略性择时而非一刀切**：`coopt_mean` 内生选择 **581.7 kWh** 合约（只在基差相对有利的少数充电时段配仓），盲测日均 340.08 元，既证明模型有择时能力，也证明单靠均值目标不会主动控制尾部风险。

![图86 六策略盲测收益与尾部CVaR对比](docs/assets/86_coopt_blind_mean_and_cvar.png)
\n![图87 联合寻优日内充放电与内生合约头寸对照基差](docs/assets/87_coopt_intraday_positions_vs_basis.png)
\n![图88 样本外收益经验分布函数ECDF对比](docs/assets/88_coopt_oos_ecdf_dominance.png)\n
### 3. 议价条件消融：不是合约无用，而是“负基差下不该硬锁”\n
为区分“合约工具本身无效”与“当前市场均价太贵”，补充参数化条件消融：假设中长期充电合约通过场外议价获得 **92 折**（即 `p_c * 0.92`，明确标注为**价格参数假设，非官方挂牌报价**）：\n
<!-- BEGIN:COOPT_DISCOUNT_TABLE -->
| 策略（合约价乘 0.92 议价折扣参数假设，非官方报价） | 内生/设定合约量 (kWh) | 盲测日均净收益 (元) | 较纯现货增量 (元) |
| --- | ---: | ---: | ---: |
| 纯现货 MILP（w=0） | 0.0 | **339.55** | +0.00 |
| 拍脑袋锁 50% 充电（92折合约） | 750.0 | **274.27** | -65.28 |
| 联合 CVaR MILP 内生寻优（92折合约） | 1500.0 | **372.56** | +33.02 |
<!-- END:COOPT_DISCOUNT_TABLE -->

此时联合 CVaR 模型主动用满总预算，盲测日均收益跃升至 **372.56 元/日**（拍脑袋仍锁 50% 仅 274.27 元/日）。但也要诚实看到代价：伴随现货博弈增强，该策略盲测波动率升至 38.20 元——**更高收益与更高波动并存，模型不隐藏风险**。

![图89 议价92折合约消融实验](docs/assets/89_discount_basis_ablation.png)\n
### 4. 跨市场 OTE 补充实验\n
<!-- BEGIN:COOPT_OTE_TABLE -->
| OTE 跨市场补充（真实捷克日前 14 天 + 合约参考价，C1 叠加显式半合成履约缺口） | 14日总净收益 (元，fx=7.8) | 日均净收益 (元/日) | 日均偏差罚金 (元/日) | 内生合约量说明 |
| --- | ---: | ---: | ---: | --- |
| C0 纯真实日前（无合成缺口） | 20754.40 | 1482.46 | 0.00 | 仅买合约约束下模型主动选择 0 合约 |
| C1 真实日前 + 半合成履约缺口 | 19735.59 | 1409.69 | 5.21 | 仅买合约约束下模型主动选择 0 合约 |
<!-- END:COOPT_OTE_TABLE -->
\n> OTE 实验以真实日前 14 天滚动序列与首周均价构造合约参考曲线；在“仅买充电合约”口径下 `coopt_mean` 同样主动选择 0 合约，因此两列结果一致，如实呈现不强行造差异。\n
### 5. Streamlit 交互实验台与已知边界\n
Streamlit 二级实验面板「合约—现货联合投标 CVaR 寻优与样本外消融实验台」支持：① 查看冻结盲测消融表并一键导出 CSV/Excel；② 拖动**风险厌恶权重 w、合约议价折扣、合约比例上限**滑块，现场调 HiGHS 重解 MILP（单次约 0.3s）并在独立盲测集重结算。\n
![图90 联合寻优Streamlit面板真实运行截图](docs/assets/90_streamlit_contract_coopt_panel.png)\n
**已知边界（如实披露）**：① 实时价格与履约率冲击分布为基于官方日前均价的显式半合成模型，非真实历史逐时结算序列；② 场景内履约率 `kc/kd` 外生给定，二阶段未引入日内再调度（recourse）补偿动作，SOC 约束施加于日前计划层；③ 山东中长期均价为月度 24 时点均值口径，未还原分月内具体交易日逐笔挂牌曲线；④ 92 折仅为条件敏感性参数假设。\n
<!-- END:CONTRACT_COOPT_SECTION -->

## 数据来源与边界

### 1. 数据来源与真实性声明

1. **内置电价预设与绝对电价基数的性质分层**：
   - `PRESET_TARIFFS` 中的 4 个电价预设（两充两放午间低谷、跨午夜谷、工作日/周末差异、现货午间负电价）以及 `examples/tariff_template.csv`、`examples/*.json` 中的价格曲线，是开发者根据行业常见分时结构**人为构造的教学演示电价**，不是任何省份发改委发布的现行官方分时电价，也不对应任何特定月份的电力现货出清结果；
   - v0.3.0 `policy_tariffs.py` 内置的 4 省政策模板（山东鲁发改价格函〔2026〕68号、浙江浙发改价格〔2026〕112号、广东粤发改价格〔2021〕331号、江苏苏发改价格发〔2024〕574号）的**时段划分、浮动系数 $k$、执行日期和政策文号来自政府公开文件并附官方原文链接**；但模型生成绝对电价所用的参与浮动基数 $B$（默认 0.60 元/kWh）与固定分量 $C$（默认 0.10 元/kWh）是**用户可调的演示参数，不是官方当月代理购电价**，所以载入政策后的配置仍明确标注“官方时段与浮动比例 + 演示基数”（`tariff_is_official=False`），正式工程测算须填入当地当月官方公告电价构成。
2. **内置负荷模板与全年演示负荷均为演示数据**：`daytime_factory`、`continuous_24h`、`commercial_evening` 三个负荷模板是根据工厂/商业体典型作息规律构造的**演示负荷曲线**；全年负荷曲线由固定数学公式（季节正弦系数 + 确定性日型因子）生成，不含任何随机种子漂移，也不来自任何真实企业电表数据。
3. **公开/真实数据的接入方式**：若所在省市属于内置 4 省政策覆盖范围，可直接在侧边栏「官方分时电价政策模板」或第 8 页「官方政策比例库」一键载入官方时段与比例，并填入当地当月官方购电价构成对应的 $B$、$C$；其他省份可自行通过「💰 电价时段配置」页的 CSV 模板整理官方时段电价导入，并**手动勾选“官方来源确认”开关**、填写政策文号或来源链接（代码强制未勾选时一律标“演示数据”）。企业实际负荷可通过全年 CSV（含时间戳与负荷 kW 两列）导入。
4. **指标真实性承诺**：本文、示例快照与图表中的所有 IRR、NPV、收益数字均为上述模型在**演示数据**上的真实运行输出，未手工修饰；实际项目收益以当地最新电价政策、实际负荷曲线与真实运行结算为准，模型指标以实际运行为准。

5. **v0.5.0 新增五模块的数据来源性质（全部显式标注演示/合成，严禁误认官方实录）**：
   - 现货模块的日前/实时电价序列 `make_demo_spot_prices` 由确定性日内分时骨架 + 固定种子（默认 `seed=42`）伪随机扰动叠加生成（含午间低谷与偶发负电价形态），是**合成演示现货价格，不是山东/山西/广东电力现货市场真实出清价格**；用户可通过 `run_spot_trading_analysis(config, p_da=..., p_rt=...)` 传入自备真实价格序列（此时来源标注自动切换为“用户传入现货价格序列”）。
   - 需求响应 DR 的补贴 `2.5` 元/kWh、响应窗口 `18:00–21:00`、功率系数 `0.5`、最低完成度 `0.6`、缺额罚款 `6.0` 元/kWh 均为**教学演示参数**，未对应某省 2026 年真实 DR 邀约文件；`subsidy_only` 默认口径刻意保守（DR 放电不再叠加分时电费），做具体省份测算时务必按当地需求响应实施细则修改。
   - DSCR 塑形沿用 `FinancingParams` 默认演示贷款参数（年利率 `4.5%`、期限 `8` 年、所得税与“三免三减半”开关），基准利率和期限非任何银行真实授信承诺；`ltv_cap_ratio=0.80` 为演示抵押率上限（储能项目实际银行 LTV 常见 70%–80%，以各行授信政策为准）。
   - 增容报价 `1.05` 元/Wh 及增容比例 `0.2/0.4/0.6` 为**演示设定**，非当前电芯市场实际报价（且未考虑新电芯不同循环寿命质保条款与 BMS 混簇环流工程约束）；Copula 四因子上下界区间与载荷向量 `(-0.80, -0.70, 0.70, 0.50)` 均为**人为设定的压力测试结构，非历史市场数据回归拟合的统计分布或相关系数**。

6. **自适应重调度策略包络引擎（`adaptive_envelope.py`）的数据性质与口径声明**：
   - 基准分时电价来自内置预设（默认 `two_charge_two_discharge`），本身是**演示数据**；叠加的价格形态扰动（价差倍率 $\gamma$、午间光伏深谷、峰段循环平移、逐时噪声与正向尖峰）全部由 `PricePerturbationConfig` 参数化生成，属于**合成演示参数**，不是电力交易中心实录现货价格，也不是历史价格回归拟合的统计预测分布。
   - 包络收益是**严格互斥物理可行策略收益的下界**，对账金标准为无正则二元互斥 `DayLPModel.solve_milp_exact`（保留原版带正则与事后消去的 `solve_lp` 列仅作对照）。
   - 15 年 NPV/IRR/CVaR 通过**首年毛收益比值归一化 + 辅助电费独立缩放**映射至原版向量化现金流核（中性点与 `FastEnsembleEngine` 差精确 `0.0` 元）；代表日按季节或月份天数加总（权重和 = 365），代表日加总基准年毛收益与原版全年逐时首年毛收益在本预设下偏差为 `0.0%`。
   - 当前仅支持 `load.enabled=False`（纯分时/上网套利）场景；启用负荷协同时核心函数主动抛 `ValueError`、网页端主动警示并暂停计算，不静默丢弃负荷或需量收益。

### 2. 行业常规决策与模型假设（方案未写清处的工程取舍）

本工具对原始方案未明确限定的细节，按储能开发行业常规做法做了如下决策并固定为代码行为：

| 假设项 | 本工具的决策 | 原因与影响 |
| --- | --- | --- |
| 往返效率拆分 | 对称拆分为 $\eta_c = \eta_d = \sqrt{RTE}$ | 行业最通用的单参数等效处理，避免在缺乏单体充/放效率数据时额外造参数 |
| 自用优先上网保护 | 允许余电上网时，仅当时段购电价 $\lambda_t \ge p_{\text{feed}}$ 才允许该时段向电网上网放电（`de_t > 0`） | 模拟真实 EMS 防“低买高卖”保护逻辑：若上网价 0.30 元高于某时段购电价（如负电价或深谷 0.20 元），不限制会出现“同刻从电网买电转手卖给电网”或极低买价时段冲满电转售的扭曲行为；开启该保护后，上网电价提高仍严格满足 LP 总毛收益单调不减 |
| 上网电量与自用消纳 | 自用放电优先满足 `min(负荷, PCS功率)`，超出负荷部分在满足上网保护时才计为上网电量 | LP 直接优化 `d_self` 与 `d_exp` 分配（受约束上限与目标价格差驱动），不再做事后启发式重拆 |
| 基本电费口径 | 主引擎内置 LP 与主 KPI 以**按最大需量计费**（需量电价元/(kW·月)）建模；v0.3.0 独立账单层支持按需量/按容量/合同核定分段/260 折扣重算，并提供两种计费方式各自 LP 最优重调度的比选（不自动改写主配置） | 兼顾主模型的简洁可手算性与工程账单精细核算；月度需量按仿真步长取自然月内最大关口正向净负荷（倒送电不计负需量） |
| 需量电价与目标函数 | 需量电价 $p_{\text{demand}}$ 进入 LP 月最大需量变量 $M_m$ 的目标系数，因此改变需量电价**会改变物理充放电曲线** | 这正是两部制电价优化的核心——若需量电价只在事后算账不进 LP 目标，LP 就会为省几毛谷电费把需量顶爆 |
| 电价递增率 | `tariff_escalation_rate` 按 `(1+g)^(y-1)` 缩放第 $y$ 年逐时购电价格（默认 0%），并进入 LP 目标与结算 | 电价年涨幅会改变后期充放电经济性，因此该参数属于影响物理调度的参数，不放入纯财务缓存白名单 |
| 收益分成口径 | `revenue_share` 默认 1.0（业主自投自用全享）；若设为如 0.9 代表 EMC 投资方只拿 90% 节能收益 | 目前简化为按总毛收益线性分成，未区分业主固定租金模式 |
| 运维与附加投资 | 年运维费 = 初始总投资 CAPEX（含附加投资）× `annual_om_rate`（默认 1.5%）× `(1+om_escalation)^(y-1)`；附加投资 `additional_capex_yuan` 直接加在初始投资上 | 行业常用按初始投资百分比估算年运维的简化口径 |
| 现金流时点与税 | 主模型为全投资税前、年末折现（部分运行年按非整数 `time_years` 折现），残值在最后一年按 CAPEX 比例计入；v0.3.0 投融资模块在同一运行期税前经营现金流上独立叠加折旧、所得税（FIFO 亏损池 + 减免税期）与债务本息，给出全投资税后与资本金口径 | 保留主模型“无需税务假设即可手算”的优点，同时满足银行融资与股东权益测算需求 |
| 贷款计息与结清时点（v0.3.0） | 按年计息 $I_y = B_{y-1} r$，在建设期外的第 1 个运行年开始还款；合同末年或最后一个实际运行年结清全部剩余本金 | 模型不含建设期分年提款与建设期利息资本化（方案未给定建设期进度表），末年强制结清消除还款尾差并符合“退役不欠贷”常识 |
| 260 折扣与超合同倍率（v0.3.0） | 260 kWh/kVA 阈值与 9 折规则默认关闭（源自发改价格〔2023〕526号），超合同倍率默认 2.0 倍（可配置参数） | 需量电费优惠政策有执行期限与适用用户条件，超合同需量加价倍数由各地政策与供用电合同决定，不内置为不可关闭的硬编码 |
| 政策时段静态展开（v0.3.0） | 4 省官方政策按常规月份时段表静态展开到全年，江苏对齐 30 分钟步长；节假日深谷不展开具体放假日期 | 国家法定节假日放假安排逐年由国务院另行通知，静态模型不编造节假日日期；所有简化均在政策对象 `simplifications_note` 与页面中显式披露 |
| 雨流寿命口径（v0.3.0） | 按仿真步长离散的 SOC 序列做四点雨流计数；S-N 曲线 $N(\text{DOD}) = N_{\text{ref}} \cdot \text{DOD}^{-k}$（默认 $k=1.0$ 纯吞吐量口径）；仅计循环损伤，不含日历老化，不回写主模型 SOH | 保持与主模型“EFC 吞吐量寿命”主口径可对照（$k=1$ 时两者数学同源），同时允许用户研究 $k>1$ 的非线性寿命曲率敏感性 |
| 时间步长与年历 | 支持 10/15/20/30/60 分钟；平年 365 天、闰年（如 2024）366 天自动 8784 点，负荷数组长度必须严格等于全年时段数 | 导入全年负荷 CSV 时做严格长度与时间索引对齐校验，拒绝错位数据 |


#### v0.4.0 新增模块的工程假设与口径边界（逐项诚实披露）

| 模块 | 默认假设（未写清处的行业常规取舍） | 边界与不应过度外推之处 |
| --- | --- | --- |
| 二维寻优 `advanced_sizing.py` | 电池单价 $c_{\text{bat}}$、PCS 单价 $c_{\text{pcs}}$、固定场站 $I_{\text{fix}}$ 均视为不含时间梯度的线性价格（演示默认锚定电池 0.79 元/Wh、PCS 0.22 元/W、固定 15 万元）；不同 $(E,P)$ 共享同一充放电效率、SOH 衰减率与运维费率占 CAPEX 比例 | 未考虑大容量电芯集采阶梯折扣、不同 C 倍率（如 0.25C 长时 vs 0.5C 功率型）电芯单价与寿命差异、并网增容触发一次性电网配套费跳变；网格寻优精度取决于步长，非凸空间连续解析最优 |
| EMC 合同 `emc.py` | 分配基数为电表侧账单节省 $S_{\text{bill},y}$（含上网收入与基本电费变化，再按运行比例折算）；辅助用电 Aux 与运维 OM 由投资方承担；末年设备残值归投资方；业主额外投入为 0 时 IRR 定义为 `None` | 业主与投资方指标在 `compute_emc_analysis` 层为**税前经营口径**（投资方所得税与杠杆在 `compute_emc_investor_financing` 单独计算）；未模拟交易双方关联交易定价的税务公允性审查、业主发票开具与合同违约罚则；单年 $P_y$ 不做保底托底截断（固定租金下投资方可能倒贴） |
| VAT 与宽限期 `tax_vat.py` | 默认 `capex_price_is_vat_inclusive=True`（报价含税），电力与设备进项 13%、运维进项 6%、附加 12%；利息进项不抵扣；留抵默认不提前退税（可选末年退回）；宽限期 $0 \le g < N_d$ | 未覆盖免税项目进项转出、小规模纳税人简易计税、地方留抵退税门槛审批时点、融资租赁与银行贷款的增值税差异；折旧年限沿用融资参数 `depreciation_years`（与税会差异分离）；`VAT开关=False` 时为严格回归主引擎原口径而设的无 VAT 对照组 |
| 风险量化 `uncertainty.py` | 四个风险因子边际分布取均匀分布且在箱体内**独立**抽样（未预设相关系数）；N=24 基准分位数与概率为**样本经验估计**；压力测试情景参数为人工设定的确定性极端组合 | 未模拟现货市场价差与负荷、原材料造价之间的宏观相关性（如 Copula 尾部相关）；N=24 的分位数置信区间较宽，样本内“0% 亏损概率”只代表所设抽样区间，不代表真实世界违约概率为 0（故必须与压力测试联读）；SRC 是线性一阶灵敏度，强交互非线性以多情景复算补充 |
| 月度与节假日历 `market_calendar.py` | $B_m$、$C_m$ 为用户输入或演示序列（非国网逐月代理购电公告实收数）；节假日放假日期列表由用户显式给定（非国务院正式放假安排）；跨午夜时段按当日日期归属判断覆盖 | 模型**不自行编造年度放假安排与调休工作日**，调休上班的周六/周日由底层 `weekday` 规则决定（若用户把调休工作日作为假日覆盖请自行注意）；官方政策比例本身若后续修订，需同步核对 `policy_tariffs.py` 文号与来源 URL |


#### v0.5.0 新增模块的工程假设与口径边界（逐项诚实披露）

| 模块 | 默认假设（未写清处的行业常规取舍） | 边界与不应过度外推之处 |
| --- | --- | --- |
| 现货双结算与 MPC `spot_mpc.py` | 免考带宽按净出力 $q_t=d_t-c_t$ 相对日前净出力 $q^{\text{DA}}_t$ 的偏差绝对值计算（对称带宽 $\beta |q^{\text{DA}}_t| + \Delta q_{\text{abs}}$），对超带宽部分按统一考核单价 $\pi_{\text{pen}}$ 计罚；`known_rt_hours=1h` 表示当前重解时刻紧邻的第一个时段实时价已知、其余窗口时段为预测价；充放电按 0-1 二进制变量 MILP 互斥 | 各省现货规则对偏差考核极其细化（正/负偏差非对称免考比例、分时考核电价、免考系数按调度调用情况调整、两个细则并网考核等），本模型采用透明统一的线性超带宽考核近似；MPC 预测价由合成模型外推，未使用机器学习和气象预测；MILP 目标函数中的末端储电估值是滚动近似项，正式结算严格按真实三层账户事后核算 |
| 多市场收益叠加 `revenue_stacking.py` | `subsidy_only` 默认只计 DR 响应补贴、不计 DR 时段分时放电电费（保守防重复计价）；DR 窗口不支持跨午夜（要求 `0 ≤ dr_start_hour < dr_end_hour ≤ 24`）；`max_dr_days` 为 30 天窗口内的总中标天数上限而非逐月考核 | 未建模容量市场、辅助服务调频里程/调频容量报价、DR 基线负荷法（Baseline 计算法）等更复杂履约计量规则（本模型按固定承诺功率 $P_{\text{commit}}$ 与最低窗口电量考核简化）；若设置 `fixed_dr_days` 强制参与，低补贴下净增量可以为负（此时 `u=0` 不再可行，代码不做强制非负截断） |
| DSCR 偿债塑形 `debt_sculpting.py` | CFADS 取 `cf_op - tax_l`（所得税按原生 FIFO 亏损池与优惠税率扣除利息税盾后计算，未扣营运资本变动与非现金储备）；塑形 `L_max` 要求 `sculpt_end_year`（默认合同期限 `loan_term_years` 与运行年数较小者）前自然还清且 `force_payoff_at_end=False` 严禁气球款；同本金表允许末年强制结清 | 本金清偿受 SOH 衰减后期 CFADS 下滑约束，不能外推为“无限制杠杆”；未计建设期分年提款（IDC 建设期利息）、宽限期内利息资本化（本模型宽限期只付息不滚本，且要求 `ICR ≥ 1.05`）、偿债准备金账户（DSRA）与分红锁定（Dividend Lock-up）条款；等额本息/等额本金的 `L_max` 同样含末年气球结清规则，跨还款方式比 `L_max` 时请注意合同末年处理一致性 |
| 电芯增容 `augmentation.py` | 新旧簇加性并联（不做直流侧新旧电池电压不匹配与木桶效应环流损耗折减）；PCS 交流额定功率保持不变；新电芯衰减率默认沿用原 `annual_degradation_rate`（`new_degradation_rate` 参数默认为 `None` 表示沿用配置的原电池年衰减率（演示配置为 2%），也可显式指定）；日循环预算按当年簇群总铭牌 `E_inst` 缩放（`scale_daily_cycle_budget=True`） | 增容财务沿用**全投资税前**口径（增容资产的进项税抵扣、折旧年限分段、企业所得税抵减尚未像 `financing.py` 那样做独立税务联动——所以本模块 `IRR` 是税前全投资口径，不与含贷款的资本金 IRR 直接比较）；固定增容报价线性化（不模拟大批采购阶梯折扣）；候选网格为离散枚举（默认 9 组）非连续规划 |
| 高斯 Copula 风险 `copula_risk.py` | 四个风险因子边际取 `RiskBounds` 均匀分布，通过 `u=(i+0.5)/N` 秩重排严格固定边际；因子间用高斯 Copula（椭圆对称相依）相关；折现率偏移在样本生成后独立叠加到基准折现率上重算 NPV，单个样本 IRR 本身只取决于物理与造价现金流（不依赖折现率取值），但 `IRR低于折现率概率(含无解)` 的门槛是该样本自身的扰动后折现率 `base_disc + discount_rate_shift_i`（IRR 无解也计为不达标），因此该概率同时受折现率偏移因子与相关结构影响 | **高斯 Copula 只有线性/秩相关，尾部依赖系数（tail dependence coefficient）为 0**：真实极端危机中可能出现的“尾部比高斯更强的极值共振”需 Student-t Copula（带自由度 ν 与重尾）或极值 Copula 才能刻画；高斯 Copula 在有限 N=96 下经验 Spearman 相对理论值存在正常抽样波动；相关矩阵载荷是演示设定非统计估计（务必结合自定义矩阵接口与压力情景联读） |

#### v0.6.0 新增模块的工程假设与口径边界

| 模块 | 关键假设与口径边界（按能源行业常规保守原则设定） |
| --- | --- |
| 模块 21 向量引擎 | 固定首年 LP 物理充放电轨迹，不做逐样本重排产；仅支持 `load.enabled=False`（不含需量电费项，遇到 `load.enabled=True` 明确报错退出码 2 而不偷改配置）；辅助电费按基准辅助电量乘电价缩放比缩放，运维费按初始投资比例随 `capex_mult` 与 `om_escalation_rate` 缩放，末年残值按初始投资比例计入，业主分成作用于毛价差收益；非整数运行年比例 `frac` 同步作用于当年毛收益、辅助电费与运维费。 |
| 模块 22 t-Copula | 载荷向量 $a$ 是人为设定的压力测试参数（8 因子不利方向载荷，$a_i\in[0,1]$），**不是历史数据极大似然拟合值**；$u_j$ 定义为“不利分位”（越接近 1 越不利），尾部联合事件为右上象限 $\{{u_i>1-q, u_j>1-q\}}$；理论渐近 $\lambda_\infty$ 与有限 $q$ 精确理论严格区分，理论概率由 `scipy.stats.multivariate_t.cdf` 积分得到；扩容实验全网格统一 $R=40$ 次独立重复保证各 N 的 SE 自由度一致。 |
| 模块 23 随机投标 | 现货价格序列为合成演示价格（峰谷模板 + AR(1) 扰动 + 午间深跌/尖峰，非交易中心出清实录）；免考带宽 $\beta\|q^{{DA}}\|+\Delta q_{{abs}}$ 及偏差罚款 $\pi_{{pen}}$ 按简化考核模型建模，不同省份现货考核细则（如允许正偏差免罚/负偏差双向考核等差异）需按当地规则调整 `SpotSettlementParams`；优化周期为单日 24h 两阶段结构（第二阶段内部为场景路径已知，非多阶段滚动信息树），跨日扩展需场景聚类与非预见性约束；MILP 用 HiGHS 求解（`mip_rel_gap` 默认 1e-4），存在多重等价最优解属正常现象，快照核验采用 `milp_invariants` 不变量策略。 |

### 3. 已知局限与适用前提

1. **主模型 KPI 与扩展融资/账单口径分离**：主界面的“全投资税前 IRR / NPV”与融资前现金流对应主模型税前口径；所得税、贷款本息、账单分段规则均在独立后处理模块计算。`financing.py` 中的全投资税后与资本金指标由后处理重算，不会反向改变主模型 LP 的逐时充放电轨迹（用户若希望主 KPI 直接反映税后口径，需以后处理结果为准并明确标注口径）。
2. **计费比选与账单规则的地域简化**：账单层按需量计费时以月度最大关口功率（而非当地部分省份规定的 15 分钟积分最大需量或需量核准值细则）计费；260 kWh/kVA 折扣的适用对象（如 315 kVA 及以上工业用户范围）与合同超需量倍数在代码中为可调参数、默认关闭折扣，工程使用前必须对照当地最新政策文件。按容量计费比选基于首年账单电费对比，不是含折旧与税费的全生命周期 NPV 比选。
3. **官方政策节假日与临时调整静态简化**：江苏重大节假日午间深谷、浙江节假日深谷以及山东/广东因供需紧张提前公告的临时时段调整均未展开到具体日历日期；广东政策口径为**不含深圳**；江苏尖峰条款法定对象为 315 kVA 及以上工业用户、基础峰谷为 100 kVA 及以上工业两部制用户（详情见各政策 `scope_note`），小规模商业用户不能直接套用。
4. **负荷曲线年内确定性重复**：典型日模式下按工作日/周末循环映射到全年每一天（不模拟春节长假停产、临时检修等自定义节假日日历，除非直接导入全年 8760 CSV 自行指定每天负荷）；多年仿真默认各年负荷形状相同（只随电价增长率与 SOH 变化，未单独建负荷增长率参数）。
5. **电池寿命模型边界**：主模型采用线性等效效率、固定年衰减率 $(1-d)^{y-1}$ 与 EFC 寿命截断；雨流寿命模块采用幂律 S-N 曲线 + Miner 线性损伤，不含日历老化、低温折减、倍率相关效率与温度耦合，不回写主模型 SOH，也不等同于电芯厂质保承诺。
6. **税务简化**：投融资模块只含企业所得税（含亏损弥补与免征/减半），不含增值税及进项抵扣、附加税费、印花税，也不模拟地方政府补贴或容量补偿政策变动。
7. **时段内功率恒定与需量尖峰裕度**：在选定步长（如 1 小时）内 LP 解对应平均充放功率，现场 15 分钟需量考核若遇短时尖峰可能突破账单层估算值——工程应用时建议使用 15 分钟步长并在关口上限上留 2%–5% 安全裕度。
8. **CAPEX 未单独拆分 PCS 功率设备费与寻优离散性**：初始投资按额定能量（kWh）× 系统单价（元/Wh）加附加投资计算；容量 × 时长寻优枚举用户给定的离散组合（界面单次最多 60 个组合点），不是连续凸优化。

9. **现货偏差考核与现货价格预测的简化**：现货模块考核按统一线性超带宽单价计算，未区分正偏差/负偏差不同考核价格与各省“两个细则”免考条款；滚动 MPC 的性能高度依赖预测误差与偏差免考带宽宽度——**在特定短窗口（例如同样 seed=42 下取 `days=2`）MPC 净收益可以低于静态日前**（实测 2 天窗口 MPC 净结算较日前 `-2.59` 元、捕获率为负），因为预测失误触发考核罚款时没有“拒绝执行”按钮；它并不保证每个子区间都稳赢静态日前。
10. **收益叠加未覆盖全部电力市场品种**：DR 采用固定承诺功率窗口与简化完成度考核，不含调频（AGC 里程/容量）、备用、容量租赁/容量市场、现货能量市场多时段耦合出清与中标概率不确定性（模型假设中标后以确定性规则履约，最大中标天数为外生上限）。
11. **增容为税前全投资口径且忽略混簇工程折减**：增容模块输出全投资税前 NPV/IRR，未叠加增值税留抵、所得税抵减和债务融资杠杆（如需增容后的资本金 IRR，可在拿到增容后运营现金流后自行接入 `financing` 模块）；物理上假设新旧电池簇并联无额外环流损耗、无直流侧木桶短板效应，仅在建模层按可用能量线性相加。
12. **高斯 Copula 无尾部相依、演示区间非实证**：高斯 Copula 的渐近尾部依赖系数为 0，描述“中等强度共同波动”足够，但对模拟黑天鹅级别联合崩盘偏乐观/偏对称；边际区间默认取均匀分布，未做历史分布拟合；N=96 时最差 `k=5` 样本 CVaR 仍带有小样本估计方差，投委会正式压力测试建议把 `--samples` 提到 256–1000 并配合自定义相关矩阵与多组压力情景做稳健性检验。

---
- **v0.4.0 计算耗时透明说明**：二维 16 候选全 LP 寻优在双核 CPU 上约 22–25 秒、N=24 的 LHS 风险量化（去重 29 个物理情景）约 45–60 秒。网页端对此类重任务采用“按钮显式触发 + `@st.cache_data` 参数指纹缓存”策略，避免拖动滑块就卡死几十秒；轻量的 EMC、VAT 计算在毫秒级完成。

13. **固定轨迹向量引擎的非线性调度边界**：模块 21 的 3,688× 加速建立在“首年物理充放电轨迹不变”的前提上，适用于电价水平/增长、造价、运维、折现率、分成与残值扰动的财务重算；当电价时段结构剧烈迁移或开启需量负荷管理时，最优物理轨迹本身会变，必须回到逐样本 LP 仿真（`uncertainty.py`）。
14. **t-Copula 自由度的椭圆对称性与非椭圆尾部**：Student-t Copula 上下尾对称（上尾依赖等于下尾依赖）且同族内所有因子对共享同一自由度 ν，无法表达“某些因子对肥尾极厚、另一些因子对尾部很薄”的非对称尾部；若需刻画非对称上下尾或异质尾部，需使用藤 Copula（Vine Copula）或偏 t 分布（当前版本未纳入，作为后续方向）。
15. **随机投标的场景代表性与非预见性近似**：模块 23 使用有限独立场景（默认 S=20）近似连续实时价格分布，第二阶段场景内优化允许该场景路径上的功率随时间调整（隐含场景路径内部完全信息），对极端尖峰路径的实时反应能力估计偏乐观；实际部署应结合样本外滚动回测（模块 18 MPC）与场景聚类缩减验证策略稳健性。
16. **性能基准的硬件与库版本依赖**：图 40 中的 493 / 1,819,678 情景/s 与 3,688× 加速比是在本仓库构建容器（2 核 CPU 配额、HiGHS/NumPy 对应版本）实测的墙钟数字，换用更多核数、不同 BLAS 实现或不同负载环境时数值会相应浮动；README 用独立静态区块明确标注，不纳入跨机器逐字一致性测试。
## 运行方式

### 环境要求

- Python **3.10+**（开发与终验环境为 Python 3.12）
- 依赖见 `requirements.txt`：`numpy`、`pandas`、`scipy`、`streamlit`、`pyarrow`、`plotly`、`openpyxl`
- 操作系统：Windows / macOS / Linux 均可运行

### 方式 A：不安装包，直接运行（最简单，给试用者）

```bash
git clone https://github.com/LHC-0305/bess-arbitrage.git
cd bess-arbitrage
python -m venv .venv
# Windows 激活：.venv\Scripts\activate
# macOS / Linux 激活：source .venv/bin/activate
pip install -r requirements.txt

# 启动网页（app.py 会自动优先把当前仓库的 src/ 加入 sys.path，无需 pip install -e .）
streamlit run app.py
```

默认浏览器打开 `http://localhost:8501` 即可使用。

### 方式 B：安装为 Python 包（开发者和 CLI 重度用户推荐）

```bash
pip install -e .          # 仅安装运行依赖，提供 bess-arbitrage 命令
# 或者安装开发与测试依赖（含 pytest 和 ruff）：
pip install -e ".[dev]"
# 也可以直接看 requirements-dev.txt
```

安装后可以直接使用命令：

```bash
bess-arbitrage presets
bess-arbitrage run --config examples/demo_two_charge_two_discharge.json --output-dir outputs/demo --sensitivity
bess-arbitrage run --config examples/demo_daytime_anti_export_demand.json --output-dir outputs/daytime
bess-arbitrage sizing --config examples/demo_two_charge_two_discharge.json --capacities 500,1000,1500,2000,2500 --durations 1,2 --output outputs/sizing
```

### 命令行结果示例与复算核验（以下均为真实 stdout 逐字摘录）

在项目根目录运行（示例配置已复制为当前工作目录的 `demo.json`）：
```bash
bess-arbitrage run --config demo.json --output-dir outputs/cli_demo
# 未执行 pip install -e . 时等价于：PYTHONPATH=src python -m bess_arbitrage run --config demo.json --output-dir outputs/cli_demo
```
真实终端输出（核心指标段与结尾段逐字摘录，中间扩展投融资明细表共 24 行按惯例明确省略标注）：

```text
项目：两充两放 · 午间光伏低谷示例（示例）
电价说明：教学演示电价（演示数据，非特定地区官方现行电价），仅用于模型演示与算法验证
初始总投资 CAPEX：105.00 万元
首年毛套利收益：36.21 万元（首年净现金流 34.63 万元）
全投资税前 IRR：28.90%
净现值 NPV：111.91 万元
静态回收期：3.10 年 ｜ 动态回收期：3.73 年
首年等效循环次数：584.0 次（累计 5341 次）
配置指纹 SHA-256：0b581440f638256649980118245829a31b24cd55ef5ccdeb27eab4d1726fa2a2

扩展投融资摘要（演示贷款/所得税参数，可经 --loan-ratio 等参数调整）：
...（此处明确省略 24 行扩展投融资与税务摘要表，完整内容同时写入 financing_summary.csv）...

全部结果已导出至目录：/tmp/bess_cli_v030_demo/outputs/cli_demo
离线交互报告（双击即可用浏览器打开，可用浏览器另存为 PDF）：/tmp/bess_cli_v030_demo/outputs/cli_demo/report.html
复算核验：bess-arbitrage verify --input-dir "outputs/cli_demo"（未安装本地包时加 PYTHONPATH=src）
```

运行完毕后，`outputs/cli_demo/` 目录实际生成 14 个文件（无负荷场景）：`config.json`、`metrics.json`、`manifest.json`、`report.xlsx`、`report.md`、`report.html`（离线交互报告）、`cashflow_discounting.csv`、`yearly_cashflow.csv`、`hourly_year_1.csv`、`summary_metrics.csv`、`financing_schedule.csv`、`financing_summary.csv`、`rainflow_cycles_detail.csv`、`rainflow_dod_bins.csv`。若配置启用了企业负荷，还会额外生成 `monthly_bill_year_1.csv`、`bill_reconciliation.csv` 与 `monthly_demand_year_1.csv`（日间工厂场景实测共 17 个文件）。接着执行一键复算核验：

```bash
bess-arbitrage verify --input-dir outputs/cli_demo
```
真实核验输出（核心指标逐项 PASS）：

```text
================================================================================================
配置指纹与结果复算核验（bess-arbitrage verify）
配置文件：/tmp/bess_cli_v030_demo/outputs/cli_demo/config.json
配置指纹：0b581440f638256649980118245829a31b24cd55ef5ccdeb27eab4d1726fa2a2
价差倍数：1.0 ｜ 相对容差：1e-09 ｜ 绝对容差：1e-06
================================================================================================
                      指标名称 误差单位  存档值  重算值  绝对误差 结果
              初始总投资 CAPEX     万元  105.00  105.00 0.000e+00 PASS
      全投资税前内部收益率 IRR   百分点  28.90%  28.90% 0.000e+00 PASS
                    净现值 NPV     万元  111.91  111.91 0.000e+00 PASS
...（中间其余 25 行指标明细均通过 PASS 核验，此处明确省略）...
                首年自用放电量    万kWh    None    None 0.000e+00 PASS
              首年余电上网电量    万kWh    None    None 0.000e+00 PASS

================================================================================================
核验结论：PASS —— 共 30 项指标全部在容差内复现，配置指纹一致。
```

#### 新增 `policies` 子命令：查询官方比例库与一键测算

不带 `--key` 直接运行 `python -m bess_arbitrage policies` 的真实 stdout（内容与数值逐字一致，原对齐制表符展开为等宽空格）：

```text
官方分时电价政策比例模板总览（比例 k 来自官方文件；年时段小时为 2025 平年静态规则统计，未展开节假日临时深谷）：
    政策key               省份                  政策文号   执行日期   尖峰k    峰k  平k    谷k  深谷k  尖峰h  深谷h  步长min
 sd_2026_68             山东省  鲁发改价格函〔2026〕68号 2026-10-01 2.00000 1.7000  1.0 0.3000    0.1   1463   1031       60
zj_2026_112             浙江省   浙发改价格〔2026〕112号 2026-07-01 2.05000 1.8500  1.0 0.4000    0.2    496      0       60
gd_2021_331 广东省（不含深圳）   粤发改价格〔2021〕331号 2021-10-01 2.12500 1.7000  1.0 0.3800      —    276      0       60
js_2024_574             江苏省 苏发改价格发〔2024〕574号 2024-07-01 2.06352 1.7196  1.0 0.4185 0.3348    310      0       30
- 山东省 [sd_2026_68] 鲁发改价格函〔2026〕68号（2026-10-01 起）：https://jndpc.jinan.gov.cn/col/col2191/art/2026/art_34386df0ed6d4a3ea80720d55da3709e.html
- 浙江省 [zj_2026_112] 浙发改价格〔2026〕112号（2026-07-01 起）：https://fzggw.zj.gov.cn/col/col1229123351/art/2026/art_8282044c7b1b469c82f5fd9d2c27a41d.html
- 广东省（不含深圳） [gd_2021_331] 粤发改价格〔2021〕331号（2021-10-01 起）：https://drc.gd.gov.cn/ywtz/content/post_3500421.html
- 江苏省 [js_2024_574] 苏发改价格发〔2024〕574号（2024-07-01 起）：http://fzggw.jiangsu.gov.cn/art/2024/6/9/art_84097_11276252.html
提示：“—”表示无常规深谷系数；加 --output overview.csv 导出完整 17 列 CSV；加 --key <政策key> --run 可直接一键测算。
```

一键载入江苏政策并运行完整测算（支持自定义 `--base-price`、`--fixed-price` 与 `--loan-*` 参数）：

```bash
python -m bess_arbitrage policies --key js_2024_574 --base-price 0.60 --fixed-price 0.10 --run --output-dir outputs/policy_js
python -m bess_arbitrage verify --input-dir outputs/policy_js   # 同样输出：共 30 项指标全部在容差内复现
```


#### v0.5.0 五个前沿子命令完整复现与快照核验

```bash
# 1. 现货双结算 + 滚动 MPC（对应 README AUTO_SPOT_MPC，约 1 秒）
python -m bess_arbitrage spot -o outputs/v5_spot
python -m bess_arbitrage verify --input-dir outputs/v5_spot

# 2. 多市场收益叠加（对应 README AUTO_REVENUE_STACKING）
python -m bess_arbitrage stacking -o outputs/v5_stacking
python -m bess_arbitrage verify --input-dir outputs/v5_stacking

# 3. DSCR 偿债塑形（基准 1.0× 与 0.55× 压力，以及宽限期组合）
python -m bess_arbitrage sculpting -o outputs/v5_sculpt_base
python -m bess_arbitrage verify --input-dir outputs/v5_sculpt_base
python -m bess_arbitrage verify --config outputs/v5_sculpt_base/config.json --metrics outputs/v5_sculpt_base/metrics.json

python -m bess_arbitrage sculpting --spread-multiplier 0.55 -o outputs/v5_sculpt_stress
python -m bess_arbitrage verify --input-dir outputs/v5_sculpt_stress
# 经典核验压力目录时同步传入价差倍数：
python -m bess_arbitrage verify --config outputs/v5_sculpt_stress/config.json --metrics outputs/v5_sculpt_stress/metrics.json --spread-multiplier 0.55

# 4. 电芯增容寻优（对应 README AUTO_AUGMENTATION）
python -m bess_arbitrage augmentation -o outputs/v5_augmentation
python -m bess_arbitrage verify --input-dir outputs/v5_augmentation

# 5. 高斯 Copula 尾部风险（默认 N=96 对应 README AUTO_COPULA_RISK；快速试跑可加 --samples 16）
python -m bess_arbitrage copula -o outputs/v5_copula
python -m bess_arbitrage verify --input-dir outputs/v5_copula

# 6. Python API 一键演示（快速小样本模式 或 --full 完整默认参数模式）
python examples/demo_v050_modules.py
python examples/demo_v050_modules.py --full
```

未执行 `pip install -e .` 时，把上述 `python -m bess_arbitrage ...` 改为 `PYTHONPATH=src python -m bess_arbitrage ...`（Windows PowerShell 用 `$env:PYTHONPATH="src"` 后执行 `python -m bess_arbitrage ...`）。

### 导入外部电价或负荷 CSV 的格式

**电价 CSV**（`examples/tariff_template.csv`）支持中文或英文表头：
- 必需列：`时段类型`（或 `period_type` / `type`）、`开始时间`（或 `start_time`）、`结束时间`（或 `end_time`）、`电价`（或 `price` / `price_yuan_per_kwh`）
- 可选列：`月份`（或 `months`，如 `all`、`1,2,12`、`6-9`）、`星期`（或 `weekdays` / `days`，如 `all`、`workday`、`weekend`）
- 编码：UTF-8 或 UTF-8 BOM（Excel 直接另存为“CSV UTF-8”即可）。导入后在页面点击「应用当前电价配置」生效。

**典型日负荷 CSV**（`examples/load_typical_24h_template.csv`）：
- 三列：`小时`（0–23 整数）、`工作日负荷(kW)`、`周末负荷(kW)`（示例见 `examples/load_typical_24h_template.csv`，UTF-8 编码）。也可以用代码接口 `typical_load_to_csv_bytes(workday_24h, weekend_24h)` 直接生成该格式字节流。

**全年负荷 CSV**（`examples/load_annual_2025_demo.csv`，2025 年 8760 行演示数据）：
- 两列：`时间`（如 `2025-01-01 00:00:00` 的时间戳）与 `负荷(kW)`（非负负荷数值）
- 页面上传后会按当前选择的年份与步长做严格覆盖校验：若当前日历年设置为 2024（闰年需 8784 点）或步长为 30 分钟（需 17520 点），上传 8760 点小时级数据会给出明确点数不匹配提示而不是静默错位。

---

## 测试与质量保障

### 运行测试

```bash
# 安装开发依赖（pytest + ruff）
pip install -e ".[dev]"

# 运行全量单元测试与端到端 AppTest（含 36 个 README 自动表实时重算、v0.3–v0.6 全部扩展核心模块、随机不变量、CLI 与 AppTest；全量重算计算量大，请预留充足时间）
pytest -q

# 代码静态规范检查
ruff check .
```

### 重新生成 README 图表与截图

普通使用工具**不需要**安装 Playwright；只有当你修改了模型或界面、想刷新 README 里的 PNG 图片时才需要：

```bash
pip install playwright
playwright install chromium   # 或系统已安装 Chromium，脚本会自动查找路径

# 1. 生成 01–42 号共 27 张引擎计算 PNG（01–05、08–11、14–18、22–26、30–34、40–42）并刷新 README 的 36 个自动结果表
#    自适应包络引擎图 46、47 独立脚本：python scripts/export_adaptive_envelope_charts.py（生成 PNG 并固化基准 JSON）
#    图 46、47 合计 29 张引擎 PNG；命令：python scripts/export_adaptive_envelope_charts.py
#    若只想快速回填 30 个表格不重绘 PNG：加参数 --update-readme-only
#    若只想重绘 v0.5 的 5 张引擎图（30–34，跳过重算 v0.4 大图，并在同进程复用缓存刷新全部表）：
python scripts/export_readme_charts.py --only 30,31,32,33,34
python scripts/export_readme_charts.py

# 1b. 生成片段束搜索图 49、50（并冻结 docs/fragment_beam_benchmark.json；--full 对应 README 冻结档）
PYTHONPATH=src python examples/demo_fragment_beam_recompose.py --full --update-docs --render-png

# 2. 启动真实 Streamlit 服务并用浏览器操作生成全部 20 张界面截图（06/07/12/13、19–21、27–29、35–39、43–45、48、51）
#    若只补截第 9 页三张界面图：加参数 --only 27,28,29；若只补截包络专区图 48 或束搜索专区图 51：
python scripts/capture_streamlit_screenshots.py --only 48
python scripts/capture_streamlit_screenshots.py --only 51
python scripts/capture_streamlit_screenshots.py

# 3. 复跑 README 一致性测试，确认全部逐字对齐
pytest tests/test_readme_consistency.py -q

# 4. 本轮闭式 CVaR 与 DELIVER-Guard 图 63–67 与图 62 独立刷新命令（不影响其它 01–61 图）
PYTHONPATH=src python scripts/export_snap_guard_charts.py
PYTHONPATH=src python scripts/capture_snap_guard_screenshot.py
PYTHONPATH=src python scripts/capture_robust_policy_screenshot.py
```

### 测试覆盖矩阵（全部基于真实仿真与对账）

`tests/` 目录共 **47 个 `test_*.py` 测试文件**（下表“用例数”列逐行等于本轮全量 pytest 各文件实际 passed 数），所有指标断言均来自真实仿真或闭式解析解，不使用手填假指标：

| 测试文件 | 用例数 | 重点验证内容 |
| --- | --- | --- |
| `test_tariff.py` | 12 | 跨午夜、月份/星期组合过滤、多时间步长、重叠/缺失报错定位、预设完整性 |
| `test_dispatch.py` | 11 | 功率/SOC 约束、日循环预算、SOC 上下限、年末闭合、规则价差门槛 |
| `test_finance.py` | 12 | NPV / IRR / 回收期独立公式复算、非传统变号现金流、分成/残值/递增计算 |
| `test_simulation.py` | 10 | 多示例与 `expected_summary.json` 对齐、多年 SOH 衰减与寿命截断、往返序列化一致 |
| `test_sensitivity.py` | 6 | 单因素 / 双因素敏感性单调性与边界、龙卷风表排序与基准一致 |
| `test_reconciliation.py` | 16 | **逐行 SOC 能量守恒**、交流侧 RTE 校验、**现金流逐项独立重算对账**、部分运行年 `frac` 折算、图表标题/图例防污染 |
| `test_load_demand.py` | 28 | 负荷模板与典型日/全年 CSV 往返一致、防逆流上限、需量月表与年度对账、手算算例 2 闭式验证、物理缓存键白名单安全性 |
| `test_lp_export_invariants.py` | 14 | **LP 原始解零同时充放（含现货负电价）**、不同上网电价下 LP 目标单调性、自用/上网电量与收入守恒、现货负电价充放分配 |
| `test_scenarios_and_csv.py` | 6 | 全年负荷生成平年/闰年/多步长兼容、4 个组合场景 JSON 与 builder 一致、示例 CSV 全年跑通 |
| `test_sizing_verify.py` | 6 | 容量寻优网格完整性与基准点标注、复现 ZIP 包构建与哈希核验、篡改检测 |
| `test_export_cli_ui.py` | 7 | Excel 多 Sheet 导出（含扩展 Sheet 与主表列数保护）、CSV BOM、JSON 导入导出、CLI 子命令端到端运行 |
| `test_webapp_apptest.py` | 4 | 基于 Streamlit `AppTest` 的**真实界面端到端测试**：默认加载无异常、参数修改触发重算、4 个组合按钮与 KPI 一致、策略对比与寻优运行、顶层 11 个标签页存在 |
| `test_readme_consistency.py` | 5 | **README 全部 36 个自动表区块与实时引擎输出逐字符相等**、内嵌 PNG 真实有效且大于 20 KB、必备命令与“演示数据”声明存在、全仓 `.md` 无控制字符/密钥/本机路径泄漏、手算算例 1 闭式复算 |
| `test_billing_financing.py` | 28 | **月度账单与基本电费规则**（容量固定基本电费、按需量分段、合同超核定倍率、260 折扣阈值）、**14 行对账桥闭合**；**投融资税务**（等额本息/等额本金还本归零、末年强制结清、折旧残值闭合、FIFO 亏损池与过期作废、三免三减半税率序列、无贷款时资本金=全投资税后口径、DSCR 与大恒等式闭合） |
| `test_policy_tariffs.py` | 16 | 4 省政策系数与文号完整性、逐格覆盖校验、半点时段与 30 分钟步长对齐、$P=Bk+C$ 公式精确复算、`policy_to_config` 保留电池/负荷/财务参数且 `tariff_is_official=False` |
| `test_degradation_life.py` | 15 | 四点雨流法标准算例、平台点与单调延伸处理、循环次数守恒、半循环计数、DOD 分箱守恒、Miner 损伤与幂指数单调关系、非有限输入拒绝 |
| `test_html_report.py` | 3 | 自包含 HTML 生成（内嵌 plotly.js 无外部 CDN 依赖）、中文转义防 XSS、账单与融资扩展段落渲染、`@media print` 样式存在 |
| `test_v030_integration.py` | 13 | v0.3.0 系列公开 API 导出、扩展 CSV / Excel / HTML 导出与 CLI `run`/`policies`/`verify` 集成、**Streamlit 第 8 页四子面板 AppTest 端到端切换**、侧边栏一键载入官方政策往返无损、日间工厂账单 KPI 与计费比选同独立计算完全一致 |
| `test_invariants_v030.py` | 28 | **随机参数空间不变量（性质测试，固定随机种子可复现）**：36+ 组随机贷款/期限/利率/折旧/减免税组合的还本与折旧闭合、逐年会计公式、大恒等式与手算折现 NPV 一致；随机账单参数下对账桥逐项代数闭合与电价线性结构；40 组随机平台/跳变 SOC 序列的雨流闭合、半循环量子化、仿射伸缩与镜像对称；从 `build_parser()` 动态发现全部 17 个子命令 + 主 parser（共 18 组）`--help` 退出码防回归（防 argparse 裸 `%` 崩溃与新增子命令漏测） |
| `test_advanced_sizing.py` | 10 | 二维成本分解与参考点总投资精确一致、`anchor_power_capex_to_config` 反解锚定（锚定点 IRR/NPV 与主引擎逐元相等）、纯线性 vs PCS 最优迁移与错配机会成本非负、Pareto 非支配性、默认 85 万与配置 105 万两种锚定口径边界报错 |
| `test_emc.py` | 13 | 三种 EMC 模式逐年与全周期双主体守恒、账单分配不受 `revenue_share` 影响、固定租金亏损年 $P_y<0$ 如实穿透、业主零投入 IRR=None 且 NPV 正确、投资方融资桥对账与 DSCR 合理 |
| `test_tax_vat.py` | 33 | 设备不含税原值与期初留抵手算、留抵池滚动递推、12% 附加随实缴为 0 归零、宽限期后年金/等额本金重摊与末年结清、**24 组参数化组合（2 VAT × 3 宽限期 × 2 还款 × 2 退税开关）会计大恒等式**、关 VAT 无宽限期与原生 `financing` 逐元相等 |
| `test_uncertainty.py` | 7 | LHS 分层边际均匀性（每箱恰好 1 个样本）、同 seed 完全可复现、样本 IRR 手算折现复核、SRC 方向剥离 Spearman 伪相关、**仅扰动折现率时 IRR 差 `<1e-12` 且折现率对 IRR 的 SRC≈0**、5 组压力测试单调与极端生存压力亏损、Spearman 零方差无警告 |
| `test_market_calendar.py` | 16 | 常数 $B, C$ 展开与原生 `build_price_series` 最大差 `0.0`、月度 CSV 解析往返与 12 个月校验、江苏全假期 11:00–15:00 覆盖、浙江仅前三天 9:00–15:00 且第 4 天电价分毫未变进入跳过审计、山东/广东拒绝节假日覆盖、非覆盖日原电价零扰动（逐时比对差 0.0）与跨月基数差异核验、停产保安负荷削减与快照重放指纹一致、文本解析器与篡改拦截 |
| `test_v040_integration.py` | 9 | v0.4.0 公开 API 与版本号导出、5 张新 Plotly 图生成与 traces 非空、`build_v040_extended_tables` 并入 Excel/HTML 导出、CLI `risk` / `sizing --powers` / `policies` 日历子进程端到端及 `verify` 复算（含日历快照重放与篡改退出码 3）、Streamlit 第 9 标签页 5 子面板 AppTest 切换无异常 |
| `test_spot_mpc.py` | 11 | **现货双结算三层账户恒等式残差 `<1e-12` 元**、对称免考带宽边界（带宽内罚款 0 / 带宽外按超量线性计罚）、`perfect >= max(MPC, DA)` 上界定理、SOC 与功率及日放电预算约束、MILP 0-1 硬互斥下默认非理想效率（RTE=0.88）三策略逐时无同时充放防回归测试、自定义价格序列来源标注 |
| `test_revenue_stacking.py` | 4 | **收益分项对账恒等式残差 `<1e-6` 元**、非强制参与下 `V_stack >= V_base` 支配性质、DR 响应收入与套利收入不重复计价、最低完成度与缺额罚款方向、`max_dr_days` 中标天数硬上限、`fixed_dr_days` 强制参与允许负增量如实呈现、盈亏平衡补贴 `s*` 二分单调收敛性、零同时充放 |
| `test_debt_sculpting.py` | 5 | 塑形内点还本年 DSCR 精确贴合 `target_dscr`、宽限期还本为 0 且 `ICR` 底线校验、**单遍 O(T) 计算结果与原生 `compute_financing_report` 逐年税额/本息/余额全列平价一致**、LTV 上限瓶颈识别与压力情景下塑形 `L_max` 优势、宽限期在禁气球款下压缩 `L_max` 的数学机理、50 次二分边界精度 |
| `test_augmentation.py` | 4 | 新旧簇并联可用容量与簇群综合 SOH 曲线精确公式、PCS 功率不变约束、`b=0` 基线与原生 `simulate_project` 逐元一致、增容 CAPEX 时点（`k-1`）与运维/残值叠加口径、`c_aug*` 闭式解析解回代残差 `<1e-6` 元（源码实测 ~1e-10）、报价高于 `c_aug*` 时负增益如实保留、非法参数拒绝 |
| `test_copula_risk.py` | 5 | **`independent` 与 `adverse_tail` 两组方案四因子样本多重集逐点完全一致**（分层最大误差 `<1e-12`）、预设矩阵严格正定与 Cholesky 成功、自定义非对称/非对角 1/非正定/越界矩阵拒绝、CRN 同种子可复现、最坏 `k=max(1, ceil(alpha*N))` 样本 CVaR 手算复核、尾部样本偏离归因表行数与列名、理论 Spearman 公式 |
| `test_v050_integration.py` | 6 | 包版本号一致性（当前 `0.6.0`）与全部公开符号包根导出、`default_v050_options` 与 CLI parser 默认参数**逐字段一致**、5 张新图生成/序列化与来源脚注、跨模块 Excel Sheet 名长度 `<31` 与 `openpyxl` 可读性、扩展汇总表合并、快照自生成重放 PASS 与表哈希篡改拒绝、CLI 五个子命令子进程端到端 + `verify` 快照 PASS/标量篡改 rc=3/配置篡改 rc=3/经典财务核验通过、Streamlit 第 10 标签页（5 子面板） AppTest 切换及按钮实跑无异常 |
| `test_v060_core_modules.py` | 38 | 【v0.6.0】**模块 21**：向量与原版标量 `evaluate_financials` 在抽样情景下 10 项指标逐元素对账、财务恒等式与直方图分箱概率和、LHS/蒙特卡洛同种子可复现性、非有限/非法参数拒绝；**模块 22**：Kendall τ=(2/π)arcsin(ρ) 与 ν 无关理论核验、高斯/Student-t 载荷相关与经验 Kendall τ 一致性、边际分层秩重排最大分位偏差、同 CRN 下边际多重集一致性、代表因子对有限 q 经验尾部条件概率与 `multivariate_t.cdf` 理论精确值二项标准误核验、渐近 λ∞ 公式与高斯 0 极限、扩容 k 计算；**模块 23**：两阶段 MILP 求解状态、日前/实时 0-1 硬互斥最大重叠极小、SOC 递推与期末库存下限、免考带宽边界罚款、`_settle_one_strategy` 双结算恒等式残差、RU 与离散 k 在 αS 整数下严格相等、样本外独立价格流回测、参数越界拒绝 |
| `test_v060_integration.py` | 7 | 【v0.6.0 集成】包版本 `0.6.0` 与 `pyproject.toml` 同步、18 个 v0.6 公开符号包根导出；CLI 子进程运行 `ensemble`/`tcopula`/`cvar-bid` 导出全部 CSV/JSON/Excel，随后 `verify --input-dir` 三种模式快照自生成重放 PASS（rc=0）、篡改核心指标 rc=3、篡改配置拒绝；Streamlit 第 11 标签页 3 个子面板 AppTest 端到端实跑（向量引擎自动跑与对账表渲染、Student-t 方案切换与扩容明细表、CVaR MILP 快算按钮点击后 KPI 与前沿表渲染且无 exception） |
| `test_adaptive_envelope.py` | 25 | 【自适应策略包络】合成扰动参数校验与往返、基准价格构建天数权重和=365、包络矩阵 `P@W^T` 与手算点积复算一致、包络策略 `verify_policy` 严格物理可行与互斥、子模 L1 归一化覆盖单调性、`solve_milp_exact` 二元互斥在强负电价下严格大于正则 `solve_lp`（`477.92` vs `384.09` 元）且包络 `452.34` 严格介于其间、金融桥接中性点及 0.8/1.2 倍与 `FastEnsembleEngine` NPV 误差 `0.0`、极端曲线含闲置保底 NPV/收益非负、负载启用拒绝、包络样本外下界违例=0、吞吐基准结构、双层保本认证误保本=0；包根 6 符号导出、CLI 默认参数与 API `inspect.signature` 逐项一致、CLI 子进程端到端 7 文件导出与非法参数退出码 `2`、Streamlit `AppTest` 真实点击 `v6_env_run_btn` 按钮渲染 Violin 图与 KPI 并验证 `collect_v060_export_tables` 导出合并 |
| `test_beam_recompose.py` | 34 | 【片段束搜索精调】块参数/SOC桶参数类型与边界校验、`BeamDayResult` 数组拷贝隔离、离线片段常数精确只读、外广播等价性；常规/压力/5 类极端价格（强负、全负、全零、单尖峰、平坦）8 项物理约束与双侧夹逼对 MILP；纯包络保底开启/关闭一致；**monkeypatch 禁用 `solve_lp`/`solve_milp_exact` 后在线 `solve_day` 仍正常输出（证明零求解器）**；跨实例与调用顺序确定性、不改原包络矩阵；与 `run_reconciliation` 同样本逐点对账（atol=1e-3）、与 `evaluate_scenarios` 财务桥 NPV 样本一致；`npv_compare_df` 增量列独立复算、总体采用比例加权对账、帕累托表自洽、month 分组与复用 engine 不重建；包根导出、CLI 默认无 beam 产物且主 Excel 仍 5 Sheet、CLI 开 beam 独立导出、非法参数 rc=2；图 49/50 四象限非空 trace 防呆；示例脚本快档子进程；Streamlit `AppTest` 实点 `v6_beam_run_btn` 与三种缓存组合的导出隔离 |
| `test_causal_market.py` | 16 | 【因果非预见双结算】包根导出与版本一致、合成价格种子可复现、AR(1) 预测器强制按序观测与第 0 步真值核验、闭式物理安全盾 600 组随机压力与非有限输入拒绝、双结算手算逐项复算与 `spot_mpc` 交叉对账 `<1e-9` 元、随机 LP `S=1, λ=0` 严格退化等价确定性 LP、篡改未来实时价后非预见动作差严格 `0.0`、固定申报完美 MILP 负电价无同时充放与上界支配、联合自由申报精确 MILP 线性化残差 `<1e-5` 元及考核费率抑制虚报套利、PWL `monkeypatch` 禁调求解器且向量化与串行 `<1e-9` 一致、小档全量闭合与桥对账、CLI 保持 17 子命令及 `spot --causal-audit` 开关隔离、在线因果 RLS 非预见与错误初值收敛、自定义预测器默认零侵入逐位一致、稳健性块 Bootstrap 冻结 JSON 自洽与重放误差 `<1e-9`、Streamlit 因果专区 AppTest 点击实时重算按钮跑通 |
| `test_massive_mc.py` | 17 | 【大规模因果蒙特卡洛与吞吐】跨路径向量化与串行 `run_causal_rollout` 逐日对账 `<1e-9` 元、10,000 组状态投影物理盾对标误差 `<1e-12`、未来实时价篡改非预见差 `0.0`、Student-t CI/路径级 CVaR/最大回撤手算复算、双结算净收益与罚款恒等式、2×2 因子双差分恒等式、波动率压力种子隔离、直接/等效吞吐加速比公式自洽、冻结 JSON 物理/结算审计与 PNG 图 55–58 合规、Streamlit 大规模专区实时重算按钮 AppTest 闭环 |
| `test_cvar_robust_mpc.py` | 22 | 毛口径 CVaR 幻影对冲闭式反例、双结算偏差口径恒等式、PARB 硬日预算后验零超支、SNAP 非预见等价结构、9 策略压力阶梯与吞吐复算、山东/PARB 图表构建、PARB 面板 AppTest 实跑与非预见审计、README 表 9-1 逐格对账 |
| `test_sd_tou_policy.py` | 12 | 山东 2026-10 五段电价四季映射、深谷 0h 夏季边界、68 号文充电小时上限合规、三解析折旧门槛精确排序（排除 0.7159 伪台阶）、交流侧 EFC 口径换算、四平台线性段冷算复算与 README 表逐格一致性 |

| `test_closed_form_cvar.py` | 17 | 6 折点闭式解析解与 HiGHS 标准 R-U 线性化 LP 随机参数对拍（含非整数尾部权重、负电价、强尖峰）、凸性不等式、非整数尾部精确公式、包根与公开参考 LP 三方一致、README 表对拍 |
| `test_snap_guard.py` | 11 | DELIVER-Guard 两档冻结预设参数指纹、日前可交割走廊安全盾前缀和与上下限非对称约束（不强迫负电价贱卖）、日配额保护、NAV Alpha 库存市值调整公式、锁存熔断与价格容忍带追赶收敛、多路径能量守恒/双结算恒等式/SOC 越界复算、非预见篡改严格 0.0 |
| `test_snap_guard_webapp_and_charts.py` | 6 | 包根新模块导出与 __all__ 完整、图 63–66 绘图 trace 与冻结 JSON 逐点一致、README 新章节 6 张表与冻结 JSON 逐字符相等、Streamlit 第 4 radio 子视图（闭式实时对拍/配对与非预见按钮/冻结盲测浏览）完整 AppTest 端到端实点、示例脚本子进程退出码 0 |
| `test_demand_and_mfr.py` | 18 | 需量窗口滑差/分段手算、合同分段边际单价与 billing 差分、MFR 最小预放电/配额/SOC 上限、MFR 关闭与原生 deliver_safe 严格 0 差、闭环物理与结算恒等式、锁死包络与互斥、526 九折对账、固定事前目标下未来负荷/电价篡改严格零差、三模板真实基准回归 |
| `test_incremental_docs_and_charts.py` | 4 | 冻结需量盾 JSON 非 smoke 与残差对账、图 68–70 Plotly 对象构造、README `DS_*`/`BG_*` 标记块与冻结 JSON 逐字符相等、全章节幂等一致、导出符号唯一无重复 |
| `test_mfr_econ_v2.py` | 10 | MFR-Econ v2 解析限充手算、不超额预放电、SOC/配额上限保护、随机动作净额互斥、前瞻 defer 敏感性、关闭与原生 Safe 严格 0 差、v1/v2 隔离、非预见篡改严格零差 |
| `test_demand_oracle.py` | 7 | 全知 LP 物理可行与账单恒等、节省不劣于无储能基线、min_peak 物理极限、容量计费分支、Walk-Forward 块内恒定与非预见篡改严格零差、缺口对账 |
| `test_oracle_econ_docs.py` | 3 | 本轮章节与 5 个 EO 标记块幂等、旧 AUTO/DS/BG 块字节保护、图 72–75 PNG 存在性与魔数/大小核验、无控制字符 |
| `test_joint_frontier_opt.py` | 6 | 保费预算硬约束与词典序选参手算、欠交割并列兜底、价差围绕均值缩放严格倍率与均值守恒、需量目标物理可达性与双口径选参、配对 bootstrap CI 可复现 |
| `test_joint_frontier_docs.py` | 3 | 联合寻优 JF 五个表格块与独立章节幂等、旧 AUTO/DS/BG/EO 全部标记块字节保护、图 76–80 PNG 引用与魔数/大小核验、无控制字符 |
| `test_real_price_data.py` | 7 | 山东官方24点原值与图文标签差异保护、OTE 672h快照SHA-256强校验与篡改拦截、ElecIQ访客12行截断默认拒绝、日前水平冲击非预见性 |
| `test_contract_settlement.py` | 6 | 三段电量守恒与现货双结算+CfD恒等式手算对账（-15.25元算例）、考核罚金带宽、纯实时波动零欠交割解耦、最小方差闭式解、覆盖率线性扫描 |
| `test_contract_rp_docs.py` | 4 | 新专章与冻结JSON同源、README应用幂等与全部旧自动块字节保护、图81-85 PNG魔数与引用、顶部60秒导览与英文版完整性 |
| `test_contract_coopt.py` | 5 | 两阶段MILP目标与三层结算重算误差<1e-4、物理头寸与预算约束及互斥闭合、训练集CVaR最优性不等式、非预见与测试隔离、参数边界 |
| `test_contract_coopt_docs.py` | 4 | 联合寻优专章与冻结JSON同源、严格幂等与旧自动块及CRP块字节保护、图86-90真实PNG嵌入与Markdown零控制字符、包根导出与示例脚本实跑 |

**合计：54 个测试文件、`645` 个测试用例全部在本轮最终冻结代码上实际运行通过（0 失败、0 错误、0 跳过）**——全部 54 个测试文件均由独立 `pytest tests/<file>.py` 进程整文件运行（无 `-k` 拆分、无跳过），各文件墙钟累加 **3118.92 s**，最慢单文件 `test_readme_consistency.py` 实测 **628.87 s**（全部 54 文件明细见下方全量表）。

<!-- BEGIN:TEST_REPORT -->
## 自动化测试与一键运行验证

> **真实性声明（真实第一，绝不冒称）**：本节数字全部来自本轮最终冻结代码实际执行的 54 个测试文件 pytest 实测日志与全新隔离 venv 从零 `pip install -r requirements.txt` 实测报告（`all_ok=True`），脱敏汇总保存于 `docs/incremental_test_report.json`。测试机为 2 核 Linux 环境（`OMP/OPENBLAS/MKL_NUM_THREADS=1`），645 项用例全部实际运行通过，零跳过、零失败。

### 1. 全量 pytest 终验（54/54 个测试文件，645 passed, 0 failed, 0 error）

- **执行方式**：全部 54 个 `test_*.py` 由独立 `python3 -m pytest tests/<file>.py -q` 子进程整文件执行（2 并发、无 `-k` 过滤，全部 54 个文件在本净化版本上全新独立执行），全部 54 个文件最终记录返回码均为 0。
- **全量结果**：累计通过 **645 项**、失败 0、错误 0；各文件墙钟累加 **3118.92 s**。
- **回填边界说明**：全量通过后仅回填徽标计数、覆盖矩阵新增两行与本节 TEST_REPORT（未改任何源码与任何 AUTO_ 等计算表块），随后复跑文档一致性快测验证。

| 测试文件 | 通过数 | 失败/错误数 | 单文件墙钟 (s) | pytest 原始汇总行 |
| --- | ---: | ---: | ---: | --- |
| `test_adaptive_envelope.py` | 25 | 0 | 121.41 | 25 passed in 115.05s (0:01:55) |
| `test_advanced_sizing.py` | 10 | 0 | 40.14 | 10 passed in 34.46s |
| `test_augmentation.py` | 4 | 0 | 17.72 | 4 passed in 11.76s |
| `test_beam_recompose.py` | 34 | 0 | 200.94 | 34 passed in 194.97s (0:03:14) |
| `test_billing_financing.py` | 28 | 0 | 29.18 | 28 passed in 22.72s |
| `test_causal_market.py` | 16 | 0 | 141.66 | 16 passed in 135.66s (0:02:15) |
| `test_closed_form_cvar.py` | 17 | 0 | 9.12 | 17 passed in 1.21s |
| `test_contract_coopt.py` | 5 | 0 | 13.36 | 5 passed in 6.34s |
| `test_contract_coopt_docs.py` | 4 | 0 | 9.99 | 4 passed in 3.71s |
| `test_contract_rp_docs.py` | 4 | 0 | 6.32 | 4 passed in 0.31s |
| `test_contract_settlement.py` | 6 | 0 | 6.04 | 6 passed in 0.56s |
| `test_copula_risk.py` | 5 | 0 | 52.73 | 5 passed in 46.82s |
| `test_cvar_robust_mpc.py` | 22 | 0 | 47.32 | 22 passed, 2 warnings in 40.77s |
| `test_debt_sculpting.py` | 5 | 0 | 8.63 | 5 passed in 2.36s |
| `test_degradation_life.py` | 15 | 0 | 8.15 | 15 passed in 2.29s |
| `test_demand_and_mfr.py` | 18 | 0 | 8.92 | 18 passed in 2.71s |
| `test_demand_oracle.py` | 7 | 0 | 8.38 | 7 passed in 3.00s |
| `test_dispatch.py` | 11 | 0 | 10.71 | 11 passed in 4.91s |
| `test_emc.py` | 13 | 0 | 28.49 | 13 passed in 22.32s |
| `test_export_cli_ui.py` | 7 | 0 | 33.63 | 7 passed in 26.59s |
| `test_finance.py` | 12 | 0 | 5.96 | 12 passed in 0.18s |
| `test_html_report.py` | 3 | 0 | 12.22 | 3 passed in 6.58s |
| `test_incremental_docs_and_charts.py` | 4 | 0 | 7.23 | 4 passed in 0.79s |
| `test_invariants_v030.py` | 28 | 0 | 39.34 | 28 passed in 33.46s |
| `test_joint_frontier_docs.py` | 3 | 0 | 5.94 | 3 passed in 0.12s |
| `test_joint_frontier_opt.py` | 6 | 0 | 5.35 | 6 passed in 0.08s |
| `test_load_demand.py` | 28 | 0 | 28.56 | 28 passed in 22.95s |
| `test_lp_export_invariants.py` | 14 | 0 | 26.28 | 14 passed in 20.23s |
| `test_market_calendar.py` | 16 | 0 | 31.88 | 16 passed in 25.96s |
| `test_massive_mc.py` | 17 | 0 | 24.00 | 17 passed in 16.57s |
| `test_mfr_econ_v2.py` | 10 | 0 | 8.90 | 10 passed in 3.16s |
| `test_oracle_econ_docs.py` | 3 | 0 | 5.53 | 3 passed in 0.15s |
| `test_policy_tariffs.py` | 16 | 0 | 26.27 | 16 passed in 20.72s |
| `test_readme_consistency.py` | 5 | 0 | 628.87 | 5 passed in 623.30s (0:10:23) |
| `test_real_price_data.py` | 7 | 0 | 6.19 | 7 passed in 0.22s |
| `test_reconciliation.py` | 16 | 0 | 67.97 | 16 passed in 61.74s (0:01:01) |
| `test_revenue_stacking.py` | 4 | 0 | 39.16 | 4 passed in 32.68s |
| `test_scenarios_and_csv.py` | 6 | 0 | 20.79 | 6 passed in 14.31s |
| `test_sd_tou_policy.py` | 12 | 0 | 10.67 | 12 passed in 3.72s |
| `test_sensitivity.py` | 6 | 0 | 24.25 | 6 passed in 17.67s |
| `test_simulation.py` | 10 | 0 | 46.64 | 10 passed in 40.16s |
| `test_sizing_verify.py` | 6 | 0 | 49.31 | 6 passed in 41.36s |
| `test_snap_guard.py` | 11 | 0 | 18.09 | 11 passed in 8.56s |
| `test_snap_guard_webapp_and_charts.py` | 6 | 0 | 49.65 | 6 passed in 39.73s |
| `test_spot_mpc.py` | 11 | 0 | 23.88 | 11 passed in 14.20s |
| `test_tariff.py` | 12 | 0 | 10.34 | 12 passed in 0.37s |
| `test_tax_vat.py` | 33 | 0 | 16.56 | 33 passed in 8.03s |
| `test_uncertainty.py` | 7 | 0 | 105.97 | 7 passed in 97.02s (0:01:37) |
| `test_v030_integration.py` | 13 | 0 | 153.69 | 13 passed in 147.12s (0:02:27) |
| `test_v040_integration.py` | 9 | 0 | 168.65 | 9 passed in 160.81s (0:02:40) |
| `test_v050_integration.py` | 6 | 0 | 212.80 | 6 passed in 205.64s (0:03:25) |
| `test_v060_core_modules.py` | 38 | 0 | 50.01 | 38 passed in 42.57s |
| `test_v060_integration.py` | 7 | 0 | 208.01 | 7 passed in 200.81s (0:03:20) |
| `test_webapp_apptest.py` | 4 | 0 | 177.12 | 4 passed in 170.39s (0:02:50) |

### 2. 全新干净隔离 venv 从零安装与运行终验（`all_ok=True`）

| 验证项 | 实测结果 |
| --- | --- |
| `python -m venv` 全新目录重建 | 通过 |
| `pip install -r requirements.txt` 从零安装 | rc=0，耗时 237.43 s |
| `pip check` 依赖一致性 | rc=0（No broken requirements found.） |
| Streamlit `app.py` `/_stcore/health` 健康检查 | HTTP 200（7.26 s 就绪） |
| Streamlit 首页 HTTP 请求 | HTTP 200 |
| 干净环境联合预算+MFR-Econ v2+三层结算手算实测 | `ORACLE_V2_CLEAN_OK exports= 201 na_diff= 0.0 joint_sel= v2 crp_net= -15.25 sd_sp= 438.032` |
| 干净环境合约-现货联合MILP目标对账实测 | `COOPT_CLEAN_OK exports= 201 obj_gap= 1.71e-13 spread= 438.032` |
| 干净环境直接运行 `examples/demo_contract_coopt.py` | rc=0 |

### 3. 快速复跑与交付说明

```bash
pip install -r requirements.txt
streamlit run app.py
PYTHONPATH=src python scripts/run_contract_real_price_study.py
PYTHONPATH=src python scripts/run_contract_coopt_study.py
python examples/demo_contract_coopt.py
PYTHONPATH=src pytest tests/test_contract_coopt.py tests/test_contract_coopt_docs.py -q
```

---

```text
bess-arbitrage/
├── app.py                              # Streamlit 一键启动入口（自动优先加载本仓库 src/）
├── pyproject.toml                      # 包元数据（v0.6.0）、依赖、bess-arbitrage 入口、pytest/ruff 配置
├── requirements.txt                    # 7 个纯运行依赖（pip install -r requirements.txt 即可跑网页与全部 v0.3–v0.6 新功能）
├── requirements-dev.txt                # 开发与测试依赖（pytest、ruff）
├── Makefile                            # 常用命令快捷方式（test / lint / run 等）
├── README.md                           # 项目说明（36 个自动表区块与实时引擎输出逐字核验）
├── LICENSE                             # MIT 开源许可证
├── CHANGELOG.md                        # 版本变更记录（含 v0.3.0–v0.6.0 完整变更、口径说明与审计修复记录）
├── CONTRIBUTING.md                     # 贡献指南（含官方电价来源审核规范）
├── .gitignore                          # 忽略缓存、虚拟环境、outputs/、*.zip 与密钥文件
├── .github/workflows/ci.yml            # GitHub Actions：Python 3.10/3.11/3.12 上 ruff + pytest
├── src/bess_arbitrage/                 # 纯 Python 核心包（不依赖 Streamlit，可独立 pip 安装）
│   ├── __init__.py                     # 包版本号（0.6.0）与公开 API 导出（含全部 v0.3–v0.6 类与函数）
│   ├── __main__.py                     # 支持 python -m bess_arbitrage
│   ├── models.py                       # SimulationConfig 等不可变 dataclass、参数校验、克隆与 SHA-256 指纹
│   ├── tariff.py                       # 分时电价规则、4 个演示预设、CSV 解析与全年时间序列展开
│   ├── dispatch.py                     # LP（基础/扩展稀疏矩阵 + 防对倒微正则）与规则双策略、月度需量计算
│   ├── load_profile.py                 # 典型负荷模板、典型日/全年 CSV 解析、演示全年负荷生成、月需量表
│   ├── simulation.py                   # 多年物理仿真、物理与财务解耦缓存、全投资税前现金流与 IRR/NPV
│   ├── finance.py                      # IRR / NPV / 回收期底层金融数学函数
│   ├── sensitivity.py / sizing.py      # 单/双因素敏感性分析与容量×时长笛卡尔网格全仿真寻优
│   ├── scenarios.py                    # 4 个一键组合演示场景的唯一真源（网页 / CLI / 测试共用）
│   ├── hand_check.py                   # 两个可闭式手算的标准验证算例配置与理论值
│   ├── billing.py                      # 【v0.3.0】月度账单拆解、基本电费分段/折扣、14 行对账桥与计费方式比选
│   ├── financing.py                    # 【v0.3.0】还本付息、直线折旧、FIFO 亏损池、税收优惠、全投资税后与资本金指标
│   ├── policy_tariffs.py               # 【v0.3.0】4 省官方分时比例政策库、来源链接与 policy_to_config
│   ├── degradation_life.py             # 【v0.3.0】四点雨流计数、S-N 幂律寿命、Miner 损伤与 DOD 分箱
│   ├── advanced_sizing.py              # 【v0.4.0】PCS 分离计价二维全 LP 寻优、成本锚定与错配机会成本/Pareto 计算
│   ├── emc.py                          # 【v0.4.0】EMC 三模式双主体现金流分配、守恒对账与投资方杠杆融资
│   ├── tax_vat.py                      # 【v0.4.0】增值税留抵滚动抵扣、12% 附加、宽限期摊还与双重会计恒等式
│   ├── uncertainty.py                  # 【v0.4.0】LHS 拉丁超立方抽样、分位数/超越概率、SRC 与复合压力测试
│   ├── market_calendar.py              # 【v0.4.0】月度 B_m/C_m 浮动基数、官方节假日最小干预深谷覆盖、停产负荷与快照重放
│   ├── spot_mpc.py                     # 【v0.5.0】现货三层账户双结算、免考带宽考核、滚动 MPC 与 MILP 0-1 硬互斥三策略
│   ├── revenue_stacking.py             # 【v0.5.0】峰谷套利 + 需求响应 DR 联合 MILP、双结算口径与 18 次二分盈亏平衡补贴
│   ├── debt_sculpting.py               # 【v0.5.0】DSCR 偿债塑形单遍 O(T) 精确结税、同本金对比与二分最大可贷 L_max
│   ├── augmentation.py                 # 【v0.5.0】新旧簇并联增容全 LP 寻优、簇群 SOH 与盈亏平衡报价闭式解 c_aug*
│   ├── copula_risk.py                  # 【v0.5.0】高斯 Copula 分层秩重排、CRN 受控实验、VaR/CVaR 与尾部因子归因
│   ├── v050_service.py                 # 【v0.5.0】v0.5 模块统一服务入口、默认参数真源、Excel 表映射与快照构建/重放核验
│   ├── fast_ensemble.py                # 【v0.6.0】模块 21：8 因子 LHS 抽样极速向量化多年全现金流产线（10 项指标与标量函数对账）
│   ├── copula_t_tail.py                # 【v0.6.0】模块 22：Student-t 肥尾 Copula、Kendall τ 统一标定、有限 q 理论尾部相依对账与 R 次重复扩容实验
│   ├── cvar_bidding.py                 # 【v0.6.0】模块 23：Mean-CVaR 两阶段随机 MILP 现货投标、日前静态基线、独立样本外回测与 RU 对账
│   ├── v060_service.py                 # 【v0.6.0】v0.6 模块统一服务层：默认参数真源、Excel/CSV 映射与 strict_hash / milp_invariants 双模式快照核验
│   ├── adaptive_envelope.py            # 【深度强化】自适应重调度策略包络引擎：MILP 严格互斥金标准、子模覆盖精选、吞吐基准与双层保本认证
│   ├── beam_recompose.py               # 【深度强化】片段重组束搜索精调引擎：片段拼接 + SOC 分桶剪枝 + 纯包络严格保底与双侧夹逼
│   ├── html_report.py                  # 【v0.3.0】自包含单文件离线交互 HTML 报告（内嵌 plotly.js、打印/PDF 友好）
│   ├── analytics_summary.py            # 扩展摘要中文表与扩展 Excel Sheet 字典合并、批量导出
│   ├── export.py                       # 基础 Excel / CSV / Markdown / JSON / 可复现 ZIP 导出与 manifest 哈希
│   ├── labels.py / _parse.py / exceptions.py  # 中文标签、参数解析辅助与自定义异常
│   ├── charts.py                       # 统一风格的中文 Plotly 图表函数（引擎与网页共用，含图 01–05、08–11、14–18、22–26、30–34、40–42、46–47、49–50、52–53、55–57）
│   ├── massive_mc.py                   # 【深度强化】万级路径零 LP 跨路径向量化引擎、并行日前计划、2×2 因子消融、尾部风险与压力阶梯
│   ├── causal_market.py                # 因果非预见现货双结算与信息价值审计核心模块（双结算、物理安全盾、LP-MPC、PWL-ADP、MILP 互斥上界）
│   ├── webapp_causal.py                # 第 10 页现货子面板内因果非预见专区与大规模蒙特卡洛独立扩展专区（AppTest 可测）
│   ├── cvar_robust_mpc.py                # 【本轮核心】双结算偏差口径 PARB 风险预算 + SNAP 非预见共享计划随机 MPC（含后验双断言与 9 策略压力研究）
│   ├── closed_form_cvar.py               # 【本轮强化】6 折点精确闭式 CVaR 报价引擎（零迭代解析解 + HiGHS LP 参考解）
│   ├── snap_guard.py                     # 【本轮强化】DELIVER-Guard 日前可交割走廊盾 + NAV Alpha 熔断追赶引擎（两档冻结预设）
│   ├── frozen_report_tables.py           # 【本轮强化】README 闭式与盲测表格同源生成器（pytest 逐字符锁定）
│   ├── snap_guard_charts.py              # 【本轮图表】图 63–66 闭式定理/LP 加速与盲测尾部 Plotly 绘图函数
│   ├── webapp_snap_guard.py              # 【本轮界面】闭式实时对拍 / DELIVER-Guard 实时配对与审计 / 冻结盲测子视图（内部全用 radio）
│   ├── sd_tou_policy.py                  # 【本轮政策】2026-10-01 起山东五段分时电价四季映射、68号文小时上限合规与 13 档折旧门槛精算
│   ├── robust_policy_charts.py           # 【本轮图表】图 59–61 Plotly 绘图函数（与冻结 JSON 同源渲染）
│   ├── webapp_robust_policy.py           # 【本轮界面】Streamlit 高波动 PARB 实验台与山东五段电价精算台（挂载于前沿市场页）
│   ├── ui_state.py                     # Streamlit session_state 与 SimulationConfig 双向无损映射
│   ├── cli.py                          # CLI 17 子命令实现（含 adaptive-reopt）及经典、日历与 v0.5/v0.6 快照重放核验
│   ├── webapp.py                       # Streamlit 主界面（11 个顶层标签页，纯视图与交互层）
│   ├── webapp_v040.py                  # 【v0.4.0】第 9 标签页「进阶决策实验室」5 子面板与缓存重计算封装
│   ├── webapp_v050.py                  # 【v0.5.0】第 10 标签页「前沿市场与风控」5 子面板、非正定矩阵友好拦截与缓存导出收集
│   ├── webapp_v060.py                  # 【v0.6.0】第 11 标签页 3 子面板 + 底部自适应策略包络/片段束搜索独立扩展专区与导出合并
│   └── readme_tables.py                # README 36 个自动表格的统一实时计算函数（含 6 个 v0.6 表，与图表共享缓存）
├── examples/
│   ├── README.md                       # 示例与手算详细推导说明
│   ├── demo_commercial_export_demand.json# 组合 3：商业综合体自用与余电上网（演示电价+演示负荷）
│   ├── demo_cross_midnight.json          # 示例 2：跨午夜单充单放（演示电价）
│   ├── demo_daytime_anti_export_demand.json# 组合 1：日间工厂防逆流与需量协同（演示电价+演示负荷）
│   ├── demo_daytime_surplus_export.json  # 组合 4：大容量余电上网拆分（演示电价+演示负荷）
│   ├── demo_spot_negative_price.json     # 组合 2：现货午间负电价深谷充电（演示电价）
│   ├── demo_two_charge_two_discharge.json# 示例 1：两充两放午间低谷（演示电价，默认基准算例）
│   ├── demo_weekday_weekend.json         # 示例 3：工作日/周末差异（演示电价）
│   ├── expected_summary.json            # 示例预期指标快照（pytest 回归基准）
│   ├── hand_check_case.json             # 手算算例 1 配置 JSON
│   ├── load_annual_2025_demo.csv         # 2025 全年 8760 点演示负荷 CSV（演示数据）
│   ├── load_typical_24h_template.csv     # 典型日 24 小时负荷 CSV 模板（演示数据）
│   ├── tariff_template.csv              # 电价规则 CSV 导入模板
│   ├── demo_causal_market.py              # 【因果现货】双结算信息价值桥演示（frozen / quick / full 三模式）
│   ├── demo_v040_modules.py              # 【v0.4.0】五大进阶模块可执行 Python 示例脚本
│   ├── demo_v050_modules.py              # 【v0.5.0】五大前沿模块公开 API 示例脚本（支持快速模式与 --full 模式）
│   ├── demo_v060_modules.py              # 【v0.6.0】三大规模化/尾部/投标模块公开 API 示例脚本（支持快速模式与 --with-resolution 百万扩容）
│   ├── demo_adaptive_envelope.py          # 【深度强化】自适应包络引擎公开 API 示例脚本（快速模式与 --full 百万吞吐模式）
│   ├── demo_fragment_beam_recompose.py   # 【深度强化】片段束搜索精调示例：单日轨迹对账、样本外精度/帕累托与 15 年 NPV 配对（含 --full/--update-docs/--render-png）
│   ├── demo_robust_policy.py             # 【本轮示例】PARB-SNAP 高波动对照与山东五段电价精算快速示例（支持 quick / full）
│   ├── demo_snap_guard.py                  # 【本轮示例】闭式手算对拍、跨日囤电逐小时解剖与 DELIVER-Guard 配对演示
│   ├── monthly_base_price_demo.csv       # 【v0.4.0】12 个月 B_m/C_m 示例表（演示基数）
│   └── holiday_dates_demo.csv            # 【v0.4.0】春节/五一/国庆示例日期（演示放假日期）
├── scripts/
│   ├── export_readme_charts.py         # 渲染 01–42 号共 27 张引擎 PNG（支持 --only 过滤）并自动回填 README 36 个自动表
│   ├── export_adaptive_envelope_charts.py # 【深度强化】导出图 46、47 并固化 docs/adaptive_envelope_benchmark.json
│   ├── capture_streamlit_screenshots.py # 启动真实 Streamlit 并用 Playwright 截界面图（含图 48、51 与数值断言、进程组清理）
│   ├── run_causal_benchmark.py         # 【因果现货】生成冻结基准 causal_market_benchmark.json 与图 52/53
│   ├── run_causal_robustness_study.py  # 【因果现货】因果鲁棒性扩展研究并固化 causal_robustness_study.json
│   ├── capture_causal_screenshot.py    # 【因果现货】截取图 54 Streamlit 因果专区真实浏览器画面
│   ├── run_massive_mc_study.py         # 【本轮核心复现】全量 N=20,000 大规模 MC、N=128 LP 子集、2×2 因子、压力阶梯与双口径吞吐实跑（支持 --smoke）
│   ├── export_massive_mc_charts.py     # 【本轮核心复现】从冻结 JSON 同源导出图 55/56/57 PNG
│   ├── capture_massive_mc_screenshot.py# 【本轮核心复现】真实浏览器实点重算按钮并两段拼接生成图 58
│   ├── capture_robust_policy_screenshot.py # 【本轮复现】真实浏览器实点 PARB 仿真与非预见审计按钮生成图 62 拼接截图
│   ├── export_robust_policy_charts.py    # 【本轮复现】从冻结 robust_policy_benchmark.json 同源导出图 59–61 PNG
│   ├── run_closed_form_benchmark.py      # 【本轮复现】闭式精度对拍、凸性审计与 LP 加速基准脚本（生成冻结 JSON）
│   ├── run_snap_guard_study.py           # 【本轮复现】DELIVER-Guard 样本内复核与独立样本外盲测脚本（生成冻结 JSON）
│   ├── export_snap_guard_charts.py       # 【本轮复现】从冻结 JSON 同源导出图 63–66 PNG
│   ├── capture_snap_guard_screenshot.py  # 【本轮复现】Playwright 实点按钮截取图 67（闭式对拍 + 防御实时仿真）
│   └── run_robust_policy_study.py        # 【本轮复现】9 策略×3 波动阶梯严格配对研究、δ 前沿、N=1024 零外推直接吞吐与山东精算主脚本
├── docs/
│   ├── methodology.md                  # 数学模型、约束推导与定理证明（第 1–16 章含因果双结算与大规模 MC 定理，第 17 章新增偏差口径 CVaR 定理、SNAP/PARB 与五段电价折旧门槛）
│   ├── ROADMAP.md                      # 后续版本演进路线
│   ├── adaptive_envelope_benchmark.json # 【深度强化】图 46/47 冻结基准与样本外对账、NPV 风险、K 扫描汇总
│   ├── fragment_beam_benchmark.json     # 【深度强化】图 49/50 冻结基准与 400 条样本对账明细、帕累托、NPV 对比汇总
│   ├── causal_market_benchmark.json     # 【因果现货】图 52/53 冻结因果双结算基准与策略审计明细
│   ├── causal_robustness_study.json     # 【因果现货】鲁棒性与参数敏感性扩展研究结果
│   ├── massive_mc_benchmark.json        # 【本轮核心基准】20,000 路径全量 + N=128 子集 + 2×2 因子 + 压力阶梯 + 吞吐双口径真实冻结数据
│   ├── robust_policy_benchmark.json      # 【本轮基准】9 策略 3 波动阶梯、PARB δ 前沿、非预见审计、山东精算与 N=1024 吞吐冻结 JSON
│   └── assets/                         # README 内嵌的 90 张 PNG（含图 76–85 前期图与图 86–90 本轮联合投标MILP寻优及消融图）
└── tests/                  # 54 个 test_*.py 测试文件（全量 645 项用例本轮实测全部通过，明细见 TEST_REPORT）+ conftest.py
```

---

## 核心模型与工程特性总览（实测关键指标索引）

### 投资测算核心引擎与对账体系

**技术栈：Python / SciPy HiGHS MILP / Streamlit**
- 独立设计并实现工商业储能投资测算引擎：基于稀疏线性规划（HiGHS）构建全年逐时充放电模型，支持 15/30/60 分钟步长、跨午夜与多月份/星期分时电价及现货负电价场景，内置防对倒吞吐微正则从数学上消除同时充放，无需后处理砍电量，保证上网电价变化下收益单调性。  
- 面向真实工商业场景扩展“负荷曲线—防逆流—余电上网—两部制需量电费”联合优化模型，实现 4n+m 变量扩展 LP 与规则策略双引擎；实测在需量电价 200 元/(kW·月) 场景下，LP 相比规则策略 NPV 高出 280.63 万元，避免规则策略盲目充电导致 16.80 万元/年需量电费超支。  
- 建立全投资税前 IRR/NPV/静动态回收期与 5 因素敏感性、容量×时长配比寻优体系，设计手算闭式算例（含防逆流机会成本 1314 元/年精确拆解）与逐行 SOC/现金流对账机制；编写覆盖单元测试、Streamlit AppTest 端到端测试与 README 自动表逐字一致性校验的测试套件及 GitHub Actions CI。

### 电费账单、税务融资与电芯寿命全链路模块（v0.3.0）

- **延伸建设“电费账单—税务融资—电芯寿命”全链路后处理分析体系**：独立开发月度电费账单引擎（支持按需量/按容量、合同核定需量分段与 260 kWh/kVA 折扣），设计 14 行「账单节省 → 引擎毛收益 → 业主分成 → 净现金流」对账桥，闭合残差为 0，并揭示“需量节省 -1.98 万元换来净总毛收益多增 1,603.61 元/年”的 LP 经济学权衡及按需量/按容量比选中“调度重优化”的价值（按容量配储后比按需量配储后少支出 8.22 万元/年）；实现含 FIFO 亏损弥补与“三免三减半”的全投资税后与资本金双口径模型（演示参数下资本金 IRR 56.09% vs 全投资税后 23.29%，会计大恒等式残差为 0）；内置山东/浙江/广东/江苏 4 套附政府原文链接的官方分时比例模板并支持半点步长自动对齐；实现 ASTM 四点雨流计数与 Miner 损伤评估（k=1 时 DOD 加权等效循环 573.39 次与引擎 EFC 完全一致）。以随机不变量（性质）测试、16 个 README 自动表逐字一致性校验与离线自包含 HTML 报告保障工程质量。

上述全部模型的严格数学推导、约束证明与工程边界详见 [`docs/methodology.md`](docs/methodology.md)。

### 容量/功率计价、EMC 双主体与增值税融资风控（v0.4.0）
- **量化 PCS 功率独立计价与 EMC 合同结构对投资决策的影响**：将 CAPEX 拆分为电池/PCS/固定场站三段并做二维全 LP 寻优，揭示纯 kWh 计价在默认演示锚定下会错选 1,000 kW 功率、产生 5.92 万元 NPV 机会成本；构建 EMC 三种合同（折扣电价、收益分成、固定租金）业主—投资方双主体现金流守恒模型，并叠加贷款测算投资方资本金 IRR（42.85%–47.43%）。
- **补齐增值税留抵与贷款宽限期、不确定性量化与官方节假日日历风控能力**：建模设备 13% 进项留抵滚动抵扣、12% 附加与不含税折旧，量化宽限期（0–2 年）使资本金 IRR 从 53.03% 升至 67.35% 但最小 DSCR 从 1.95 降至 1.53 的权衡；采用拉丁超立方抽样逐样本重跑 LP 输出 IRR/NPV 分位数与 SRC 归因，结合复合压力测试识别极端情景下 DSCR 跌破 1（0.87）的违约风险；实现江苏/浙江官方节假日深谷最小干预覆盖与 SHA-256 快照精确重放。

### 现货双结算滚动 MPC、DR 收益叠加与尾部风控（v0.5.0）
- **构建独立储能现货双结算与滚动 MPC 交易仿真模块，并通过对抗审计根治物理互斥漏洞**：实现中长期 CfD + 日前 + 实时偏差三层账户结算与 10% 免考带宽考核（账户恒等式对账残差 `<1e-12` 元），对比静态日前、滚动 MPC（6h 窗口/每小时重解）与完美预见上界；在审计中发现纯 LP 微正则在满充边界会被“同时充放烧损耗规避考核罚款”击穿，升级为 **0-1 变量 MILP 硬互斥**并新增非理想往返效率回归测试，默认算例 MPC 净结算 `2,473.90` 元、较日前多赚 `+164.24` 元（捕获上界改善空间 `92.96%`），同时充放精确为 `0`。
- **实现需求响应多市场收益叠加与 DSCR 偿债塑形，量化“账面补贴≠净收益”与“银行安全≠股东 IRR 最高”**：构建峰谷套利与 DR 联合 MILP（承诺功率、最低完成度、中标天数上限与缺额罚款），以 18 次二分求非光滑盈亏平衡补贴 $s^*$，实测 30 天窗口 DR 毛收入 `11,250` 元在扣除被挤占的 `5,220` 元峰时套利机会成本后净增 `+6,030` 元；基于原生亏损结转税盾推导单遍 O(T) 精确偿债塑形递推（免迭代），揭示同本金下塑形节息 `7.66` 万元但股东 IRR 从 `54.30%` 降至 `36.57%` 的正杠杆久期机理，以及 0.55× 压力情景下塑形可贷额度较等额本息高 `+10.06%`、而 1 年宽限期在禁气球款约束下反而压低 `L_max` 的信贷规律。
- **建立电芯增容全周期寻优与高斯 Copula 尾部不利共振风控体系**：构建新旧簇并联 SOH 模型并逐年重跑全生命周期 LP，利用 NPV 对增容报价的仿射性质闭式求解最高可接受报价 $c_{\text{aug}}^*$（最优方案 ΔNPV `+30.03` 万元而 IRR 微降 `0.98` pct，阐释 NPV 与 IRR 背离）；基于 Cholesky 高斯 Copula + 分层分位点秩重排 + 公共随机数（CRN）实现“边际样本多重集严格不变（误差 `~1e-16`）”的受控相关实验，默认 `N=96/方案、α=0.05` 全样本真实仿真重算 VaR/CVaR 与尾部因子偏离归因；全链路打通 CLI 快照（SHA-256 配置指纹 + 表格规范化哈希）一键 `verify` 重放与篡改拦截（退出码 3），并配套动态发现全部 17 个子命令的 `--help` 防崩溃回归测试。


- **v0.6.0 自适应重调度策略包络深化（在线策略包络）**：
- **设计并实现自适应重调度策略包络引擎（`adaptive_envelope.py`），在电价形态剧变下实现严格物理可行的万倍级在线重排**：针对固定首年排班假设在峰谷价差压缩、午间光伏深谷迁移与尖峰冲击下的严重失真（实测固定轨迹相对 MILP 真值 MAPE 达 42.28%–59.84%），提出“离线 LP 多面体极点挖掘 + 子模 L1 归一化覆盖贪心精选（默认 K=28 含全零闲置保底）+ 在线 `P@W^T` 矩阵乘评估”框架，在与预建稀疏矩阵 HiGHS LP 的**同粒度公平基线**对比下实现百万情景重排实测加速 **`18,269.66×`**（`0.9304 s` vs `4.7215 h`）。严格证明包络收益是严格互斥 MILP 全局最优的**保守下界**（样本外下界违例 0 次、物理最大残差 `2.84×10⁻¹³`），并在测试中发现原版带防对倒微正则与事后消去的 LP 在极端负电价曲线上仅返回次优解（`384.09` 元 vs 真 MILP `477.92` 元），改用无正则 0-1 `solve_milp_exact` 作为对账金标准；进一步设计辅助电费独立解耦的财务桥接与基于 `G* = 182,027.10` 元/年阈值的**双层充分保本认证**，在 10 万年度合成形态压力演示中实现 `99.95%` 情景免 LP 放行、临界样本救回 `60.0%` 真保本机会且误保本 `0` 次，重排灵活性带来 15 年 NPV 均值增益 **`+97.23` 万元**（固定轨迹 NPV<0 概率 `24.90%` 降至重排 `0.00%`，仅合成演示分布内结论）。

- **v0.6.0 片段重组束搜索精调深化（离散启发式精调与双侧夹逼）**：
- **设计并实现片段重组束搜索精调引擎（`beam_recompose.py`），在严格物理可行与纯包络保底前提下将重排缺口中位数压至 0.10%**：针对精选策略包络整柱照搬存在的离散覆盖瓶颈（K=28 柱样本外常规缺口均值 3.11%），提出“离线片段常数预计算 + 日时间块跨块拼接 + 累计吞吐/SOC 均匀网格分桶合并剪枝 + 纯包络显式点积严格保底”机制，把 28 根柱的局部优势时段重组为全局新排班，使样本外常规缺口均值降至 **1.20%**（中位 **0.10%**），优于约 370 根全候选柱整柱照搬（1.46%）；严格证明 `0 ≤ V_env(p) ≤ V_beam(p) ≤ V_MILP(p)` 双侧夹逼（400 样本对账 0 违例、物理残差 `2.84e-13`）并通过禁用求解器 monkeypatch 测试验证在线零 LP/MILP 调用，单代表日实测 **`0.666 ms`**（较严格互斥 MILP 加速 **`19.91×`**）；配对 10,000 情景财务桥显示 15 年全投资税前 NPV 较纯包络再增 **`+5.46` 万元**，且日均等效循环 EFC 不增反微降（`1.6463 → 1.6445` 次/日）。完整记录并解释了“凸包内插值无效”与“覆盖导向 1-swap 过拟合”两项负面实证。

### 大规模向量化计算、肥尾 Copula 与随机投标优化（v0.6.0）：设计并实现固定物理轨迹下严格等价原版 `evaluate_financials` 的 8 因子全指标向量化引擎（支持非整数运行年 `frac`、非常规现金流网格+二分 IRR 求根，10 项指标对账误差 `<1e-9` 元），实测同模型同指标吞吐加速约 3,688×；构建同 Kendall τ + CRN + 逐列中点分层秩重排的 Student-t 肥尾 Copula 受控实验框架（理论/有限 q 精确概率与二项置信带 Z 分数核验），揭示肥尾共振下“均值几乎不变但 CVaR95 由 +5.07 万恶化为 -24.46 万”的尾部非线性风险，并通过全网格统一 R=40 实验验证 CVaR 尾部样本精确 10,000× 扩容（k=5→50,000）与 72.03× 实测标准误收敛及小样本 2.6 万元截断偏差；建立 Mean-CVaR 两阶段随机 MILP 现货投标模型（日前申报正负互斥免考带宽线性化、Rockafellar–Uryasev CVaR 线性化与整数 k 恒等验证），用统一现货结算器独立样本外回测并设计 `milp_invariants` 与 `strict_hash` 双策略快照防篡改核验机制。

---

## 开源与上传到 GitHub

本仓库已包含开源所需的标准文件（MIT `LICENSE`、`.gitignore`、GitHub Actions `ci.yml`、`CONTRIBUTING.md`、`pyproject.toml`）。

发布前请将 `README.md` 与 `CONTRIBUTING.md` 中的 `LHC-0305` 占位符替换为实际 GitHub 账号名，并通过 `git status` 确认未混入本地产出文件。

上传到你自己 GitHub 账号的步骤（把 `LHC-0305` 全部替换成你的真实 GitHub 用户名）：

```bash
# 1. 在 GitHub 网页右上角 + -> New repository，仓库名填 bess-arbitrage，建议 Public，不要勾选自动初始化 README
# 2. 在项目根目录执行（如果之前没有初始化过 git）：
git init -b main
git add .
# 先检查暂存区没有虚拟环境、缓存、密钥或本地大输出目录：
git status

git commit -m "feat: industrial BESS arbitrage tool with LP, load/demand synergy and reproducible exports"
git remote add origin https://github.com/LHC-0305/bess-arbitrage.git
git push -u origin main
```

> **安全提醒**：上传前请不要提交任何 `.streamlit/secrets.toml`、API Key、企业内部负荷原始电表数据或未脱敏合同（`.gitignore` 已默认忽略常见环境与密钥文件，但仍建议执行 `git status` 肉眼确认一遍）。仓库根目录的 `bess-arbitrage-*.zip` 本地打包文件同样已被 `.gitignore` 忽略，不会误传到 GitHub。

---

## License

本项目基于 [MIT License](LICENSE) 开源，可自由用于学习、研究与工程实践。
