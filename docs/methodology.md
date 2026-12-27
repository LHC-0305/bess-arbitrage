# 数学模型、计算口径与模型边界（Methodology）

本文档完整说明 BESS Arbitrage 的建模假设、数学公式、调度算法、财务口径及适用边界。所有公式均与 `src/bess_arbitrage/` 下的实现一一对应。

---

## 1. 统一单位与物理边界

| 量 | 符号 / 字段 | 单位 | 物理位置 |
| --- | --- | --- | --- |
| 时段索引 | \(t = 1, \dots, N\)（代码中下标从 0 开始） | — | 单个运行年内 |
| 时间步长 | \(\Delta t = \text{interval\_minutes}/60\) | h | 模型允许 `10 / 15 / 20 / 30 / 60` 分钟（CLI `--interval` 快捷参数提供 15/30/60） |
| 年度时段数 | \(N = 8760 \times (60/\Delta t_{\min})\)（平年） | — | 日历年含闰年时按实际小时数（8784 h 在 60 分钟步长下） |
| 电价 | \(p_t\) | 元/kWh | 用户购电侧结算电价（用于充电成本与放电抵扣电费） |
| 电网侧充电量 | \(c_t\)（`charge_grid_kwh`） | kWh | 电表（并网点/交流侧）计量到的充电电量 |
| 电网侧放电量 | \(d_t = d^{\text{self}}_t + d^{\text{exp}}_t\)（`discharge_grid_kwh`） | kWh | 电表计量到的总放电电量；未开负荷时全部自用抵扣，开负荷后拆分为自用 `self_use_discharge_kwh` 与上网 `export_discharge_kwh` |
| 交流侧额定功率 | \(P_{\max}\)（`power_kw`） | kW | 电网侧充/放电功率上限：`c_t ≤ P_max·Δt`、`d_t ≤ P_max·Δt` |
| 额定能量容量 | \(E_{\text{nom}}\)（`nominal_capacity_kwh`） | kWh | 电池铭牌能量容量，用于计算 SOH 基准与 EFC 基准 |
| 第 \(y\) 年可用容量 | \(E_y\) | kWh | \(E_y = E_{\text{nom}} \cdot \text{SOH}_y\)，用于约束当年 SOC 上下限 |
| 时段末储能电量 | \(s_t\)（`soc_kwh`） | kWh | 电池侧直流/储能侧储存的能量，`soc_pct` = \(s_t / E_y \times 100\%\) |

**效率口径**：往返效率 `RTE`（`round_trip_efficiency`，记作 \(\eta_{\text{rt}}\)）对称分配到充电和放电环节：

\[
\eta_c = \sqrt{\eta_{\text{rt}}}, \qquad \eta_d = \sqrt{\eta_{\text{rt}}}, \qquad \eta_c \cdot \eta_d = \eta_{\text{rt}}
\]

**储能递推方程**：充电使电池储能增加 \(\eta_c c_t\)，放电使电池储能减少 \(d_t / \eta_d\)：

\[
s_t = s_{t-1} + \eta_c c_t - \frac{d_t}{\eta_d}, \qquad t = 1, \dots, N
\]

**自发自用与余电上网收益口径**：当 `load.enabled = False` 时，模型假设放电全部抵扣用户自身电费（自发自用）：

\[
\text{充电成本} = \sum_{t=1}^{N} p_t c_t, \qquad \text{放电收益} = \sum_{t=1}^{N} p_t d_t
\]

当启用企业负荷曲线（`load.enabled = True`）时，自用放电受负荷消纳与关口约束，超出自用部分在满足自用优先上网保护时计为余电上网，按上网电价 \(p_{\text{feed}}\) 结算：

\[
R_{\text{dis}} = \sum_{t=1}^{N} \big( p_t d^{\text{self}}_t + p_{\text{feed}} d^{\text{exp}}_t \big), \qquad d^{\text{self}}_t \le L_t \Delta t \quad(\text{严格防逆流时 } d^{\text{exp}}_t = 0)
\]

对于恒为正的电价，\(d_t > 0\) 的收益来自少买高价电（或上网售电）。若用户输入负电价（电价允许范围 `[-10, 50]` 元/kWh，代码会提示超出该范围可能是元/MWh 与元/kWh 单位混淆），代表该时段充电反而获得电网补贴，模型按 `p_t·c_t` 计入负的充电成本（即充电产生正收益），并通过下文防对倒微正则保证调度不空转。

---

## 2. 分时电价展开与覆盖校验（`tariff.py`）

一条规则 `TariffRule(period_type, start, end, price, months, days)` 的匹配条件为时间戳 \(t\) 同时满足：

1. **月份匹配**：`months` 为 `all`（1–12 月全集）或逗号分隔的月份与区间（如 `"6-8,12"`）解析出的集合，且 \(t.\text{month}\) 属于该集合。
2. **星期匹配**：`days` 支持 `all`、`workday`（周一到周五，ISO weekday `1..5`）、`weekend`（周六、周日 `6,7`）或数字区间（如 `"1-5"`、`"6,7"`，1=周一，7=周日）。
3. **时刻区间匹配**（按时段**起点**所属分钟 `tod = hour*60 + minute` 判断）：
   - 普通不跨午夜（`start_min < end_min`）：`start_min ≤ tod < end_min`；
   - 跨午夜（`start_min > end_min`）：`tod ≥ start_min 或 tod < end_min`。例如 `23:00–07:00` 覆盖 `[1380, 1440) ∪ [0, 420)`，共 8 小时；`22:00–00:00`（`end_min = 0`）只覆盖 `22:00` 与 `23:00` 两个小时。
   - `start == end` 在 `TariffRule` 构造时直接报错（避免歧义），全天规则请写 `00:00–24:00`。

**严格校验**：
- 步长对齐检查：每条规则的 `start` 与 `end`（除 1440 外）分钟数必须能被 `interval_minutes` 整除，否则报错并提示改用更细步长（例如含 `10:30` 边界的规则需要 30 分钟步长）。
- 生成 `[calendar_year-01-01 00:00, 次年 01-01 00:00)` 的完整时间索引（含闰年 2 月 29 日，如 2024 年），对每个时间戳统计命中规则数 `count(t)`：
  - 若任一 `count(t) == 0`，抛出 `TariffValidationError`，指出未覆盖时间点数、首个未覆盖时刻，并给出修正建议；
  - 若任一 `count(t) > 1`，抛出 `TariffValidationError`，指出重叠时间点数、首个冲突时刻以及**具体是哪几条规则序号**发生重叠。

**谷段参考电价 `valley_reference_price`**：取 `period_type == "谷"` 时段的电价均值；若规则中没有标签为 `谷` 的时段，则退化为全年最低电价。

**峰谷价差缩放（敏感性 `spread` 倍数 \(k\)）**：

\[
p'_t(k) = p_{\text{ref}} + k \cdot \big(p_t - p_{\text{ref}}\big)
\]

- \(k = 1.0\)：原电价恒等不变；
- \(k = 0.0\)：全天电价拉平为 \(p_{\text{ref}}\)，峰谷价差为 0（可用于测算无价差时的保底运维消耗与残值）；
- \(k = 1.2\)：各时段相对谷段参考价的溢价放大 20%，而谷段均价保持 \(p_{\text{ref}}\) 不变。该设计避免了“直接给所有电价乘倍数”导致谷段充电成本也被同步抬高、价差方向失真的问题。

---

## 3. 调度策略

### 3.1 策略 A：线性规划经济最优（`strategy = "lp"`）

每年独立求解一个线性规划（`simulate_year_lp`），使用 `scipy.optimize.linprog(..., method="highs")` 与 `scipy.sparse.coo_matrix` 稀疏矩阵组装（无 Python 双重循环拼矩阵）。

**决策变量**：未启用负荷曲线的基础 LP 共 \(3N\) 个变量；启用负荷曲线（`load.enabled = True`）时切换为扩展 LP，共 \(4N + M_{\text{mon}}\) 个变量（\(M_{\text{mon}}\) 为自然月数，含 12 个月最大需量辅助变量，详见 3.4 节）。基础 LP 向量：

\[
x = (c_1, \dots, c_N,\; d_1, \dots, d_N,\; s_1, \dots, s_N)^\top
\]

**目标函数（最小化等效购电成本，等价于最大化充放套利净收益）**：

\[
\min_{c, d, s} \quad \sum_{t=1}^{N} \Big[ (p_t + 10^{-6})\, c_t + \big(-p_t + \theta\big)\, d_t \Big],
\qquad \theta = \max(0, p_{\text{obj}}) + \pi_{\text{anti}}, \quad p_{\text{obj}} = w_{\text{wear}} + \theta_{\min}\text{（折时引导权重，源码为标量 obj\_penalty）}
\]

其中：
- \(10^{-6}\) 元/kWh 是充电微小正则项：防止在同价或零价差时段出现无意义的充放抖动退化；
- \(w_{\text{wear}}\)（`wear_cost_yuan_per_kwh`）为调度磨损引导成本，\(\theta_{\min}\)（`min_spread_threshold`）为最低净收益门槛（单位均为元/kWh **电网侧放电电量**），两者**只进入调度目标函数，引导少做低收益、高损耗的充放循环**。

> **为什么 \(\theta\) 不再从项目现金流里扣一遍？**
> 电池老化的经济成本已经体现在两个地方：① 初始投资 CAPEX（买电池的钱）；② 逐年 SOH 衰减导致后期可用容量 \(E_y\) 缩小、可放电量变少。如果在财务现金流里再按吞吐量扣一次“电池折旧费”，就等于把同一笔电池老化成本重复计算了两次。因此本项目坚持“\(\theta\) 只引导最优时机，不进现金流”的原则（这是保证财务口径不重复计费的关键原则）。

**约束条件**：

1. **SOC 动力学等式（\(N\) 行）**：
   \[
   s_t - s_{t-1} - \eta_c c_t + \frac{d_t}{\eta_d} =
   \begin{cases}
   s_{\text{init}}, & t = 1 \quad (\text{首行无 } s_0 \text{ 变量，常数移到右端 } b_{\text{eq},0}=s_{\text{init}})\\[2pt]
   0, & t \ge 2
   \end{cases}
   \]
   其中 \(s_{\text{init}} = \text{initial\_soc} \times E_y\)。
2. **年度首尾 SOC 闭合等式（1 行）**：
   \[
   s_N = s_{\text{init}}
   \]
   强制年末储能回到年初水平，不允许靠“年底把电池掏空”虚增最后一年收益；由此每个运行年的物理模型相互独立（不同年份的并行调度不需要传递上一年末 SOC）。
3. **自然日放电循环预算（每日 1 行不等式）**：
   \[
   \sum_{t \in \text{第 } m \text{ 个自然日}} \frac{d_t}{\eta_d} \;\le\; \text{max\_cycles\_per\_day} \times E_{\text{nom}}, \qquad m = 1, \dots, D_{\text{year}}
   \]
   注意左端为**电池侧放电电量**（把电网侧放电除以放电效率还原回电池侧），右端按**额定容量** \(E_{\text{nom}}\) 计预算。
4. **变量上下界（Bounds）**：
   \[
   0 \le c_t \le P_{\max}\Delta t, \qquad 0 \le d_t \le P_{\max}\Delta t, \qquad e_{\min} \le s_t \le e_{\max}
   \]
   其中 \(e_{\min} = \text{min\_soc} \cdot E_y\)，\(e_{\max} = \text{max\_soc} \cdot E_y\)。

**可行解保证**：由于 `BatteryParams` 强制校验 `0 ≤ min_soc ≤ initial_soc ≤ max_soc ≤ 1`，即使价差为 0 或极端负价差，“全时段 \(c_t = d_t = 0\)、\(s_t \equiv s_{\text{init}}\)” 也是一个严格满足全部等式与不等式约束的可行解，因此 LP 永远有可行域，不会因约束冲突导致无解（求解器自身数值异常除外，此时抛出 `DispatchError`）。

**防同时充放吞吐微正则（`_anti_simul_penalty`，v0.2.0 核心改进）**：

上述目标中 `pen_total`（源码变量 `pen_total = max(0, obj_penalty) + _anti_simul_penalty(price, eta_c, eta_d)`）包含关键的防对倒微正则：

\[
\pi_{\text{anti}} = \max\!\left(0,\; -\lambda_{\min}\left(\frac{1}{RTE} - 1\right)\right) + 10^{-5}, \qquad \lambda_{\min} = \min_t \lambda_t
\]

**为什么必须加它（v0.1.0 仅靠事后消除在负电价与上网场景下失真）**：
- 在现货负电价（如 `-0.08` 元/kWh）时段，同时充 `δc`、放 `RTE·δc` 保持电池 SOC 完全不变，此时从电网充进 `δc`、向电网放出 `RTE·δc`，从电网净买入的电量为 `(1 - RTE)·δc > 0`，对应净购电成本为 `λ_t·(1 - RTE)·δc`。因为电价 `λ_t < 0`（从电网买电电网倒找钱），该净购电成本为负值，即电池空转一圈反而净赚 `-λ_t·(1 - RTE)·δc` 的现货补贴！因此纯电价 LP 在负电价窗口会大量同时充放刷补贴（v0.1.0 实测 `spot_negative_price` 预设求解器原始解同时充放时段达 **475 个**！），事后硬砍电量后，电量被砍小、SOC 闭合虽然保持不变，但 LP 已经不再是在“优化后的可行轨迹”上做真实最优，产生扭曲。
- 证明 \(\pi_{\text{anti}}\) 严格消除同时充放：同时削减 \(c_t\) 与 \(d_t\) 各 \(\delta c\) 和 \(RTE\cdot\delta c\)，SOC 变化为零。在基础 3N LP 中目标增量为：
  \[
  \frac{\Delta Z}{\delta c} = -(p_t + 10^{-6}) + RTE(p_t - p_{\text{pen}}) = -p_t(1-RTE) - RTE\,p_{\text{pen}} - 10^{-6}
  \]
  代入 \(p_{\text{pen}} \ge \pi_{\text{anti}}\) 与 \(RTE\,\pi_{\text{anti}} \ge -\lambda_{\min}(1-RTE) + RTE\cdot 10^{-5}\)：
  \[
  \frac{\Delta Z}{\delta c} \le -(\lambda_t - \lambda_{\min})(1-RTE) - RTE\cdot 10^{-5} - 10^{-6} \le -RTE\cdot 10^{-5} - 10^{-6} < 0
  \]
  （注意这个证明**不需要假设电价非负**，对任意 \(\lambda_t \ge \lambda_{\min}\) 包括负电价都严格成立！）若某时刻同时存在 \(c_t>0\) 与 \(d_t>0\)，取 \(\delta c = \min(c_t, d_t/RTE) > 0\) 同时削减两者，即可在不改变 SOC 轨迹的前提下严格降低目标值，与 LP 最优性矛盾。对偶互补松弛条件（complementary slackness）同样表明，当充放同时为正时二者目标系数之和为零才可能退化，而这里净吞吐每单位至少增加正成本 \(RTE\cdot 10^{-5} + 10^{-6}\)。

**与 `_eliminate_simultaneous` 的关系（如实说明当前代码）**：
代码在 LP 求解后仍保留 `_eliminate_simultaneous` 作为对求解器浮点残差的**防御性数值清理**（阈值 `1e-6`），但因微正则已从根源杜绝非平凡同时充放，实测全部 4 个内置预设与 4 个组合场景的 `simultaneous_intervals_solver_raw`（阈值 `1e-6` 以上的原始同时充放时段数）**全部为 0**——即后处理在正常场景下是**恒等 no-op**，不再砍电量。同时 v0.2.0 在启用负荷时把 LP 解出的 `ds_lp` 与 `de_lp` 通过 `ds_direct / de_direct` 直接传给结算层（`_finalize_result`），**不再使用启发式 `_split_discharge_for_revenue` 重新拆分自用与上网电量**（该启发式重拆是早期版本“上网电价升高、总收益反降”Bug 的根源之一）。

### 3.2 策略 B：规则策略（`strategy = "rule"`）

按时间顺序逐时段推进（`simulate_year_rule`），面向业务人员透明可解释，也可直接手算模拟：

- **可充电标签集合** `charge_labels`（默认 `("谷",)`）与**可放电标签集合** `discharge_labels`（默认 `("峰", "尖峰")`）必须在 `DispatchConfig` 中不重叠（构造时强校验），因此规则策略天然不会在同一时段既充又放。
- **前瞻窗口与回望窗口**（支持环形周期 `np.roll`，使年末与年初在规则判断上首尾相接）：
  - 未来 `lookahead_hours` 小时内最高电价 \(\hat{p}^{\max}_t\)；
  - 过去 `lookahead_hours` 小时内最低电价 \(\hat{p}^{\min}_t\)。
- **充电条件**：当 \(t\) 时段标签属于 `charge_labels` 且满足
  \[
  \underbrace{\hat{p}^{\max}_t - \frac{p_t}{\eta_{\text{rt}}}}_{\text{折算到单位电网放电的预期净价差}} \;\ge\; \theta_{\min} + w_{\text{wear}}
  \]
  且当前储能 \(s_{t-1} < e_{\max} - 10^{-12}\) 时，以尽可能大功率充至 `max_soc`：
  \[
  c_t = \min\big(P_{\max}\Delta t,\; (e_{\max} - s_{t-1})/\eta_c\big)
  \]
- **放电条件**：当 \(t\) 时段标签属于 `discharge_labels`，满足 `p_t - p_min_hat / RTE ≥ θ_min + w_wear`，且 \(s_{t-1} > e_{\min} + 10^{-12}\)，当日剩余电池侧放电预算 `budget_left` 大于 0 时：
  \[
  d_t = \min\big(P_{\max}\Delta t,\; (s_{t-1} - e_{\min})\eta_d,\; \text{budget\_left}\cdot \eta_d\big)
  \]
  启用负荷时规则策略同样施加自用优先保护：当时段电价 `price_t < feed_in_price`（或 `allow_export=False`）时，放电上限压到 `min(P_max·Δt, load_t·Δt)`；反之允许上网时按 `p_max_energy` 放电，事后再按自用容量上限拆 `d_self`/`d_export`（`_split_discharge_for_revenue` 仅用于规则策略结算）。
  日预算按每个自然日 0 点重置（`day_batt_discharged` 累计电池侧放电电量）。
- **年末库存结算（`soc_settlement_yuan`）**：规则策略不强制 `s_N = s_init`，为避免把“消耗了初始库存电量”误计为利润，按谷段参考电价 \(p_{\text{ref}}\) 对年末储能偏差 \(\Delta s = s_N - s_{\text{init}}\) 做结算：
  \[
  \text{soc\_settlement} =
  \begin{cases}
  -\dfrac{|\Delta s|}{\eta_c}\, p_{\text{ref}}, & \Delta s < 0 \quad (\text{电池被多消耗，需补购充电的虚拟成本})\\[6pt]
  \Delta s \cdot \eta_d \cdot p_{\text{ref}}, & \Delta s > 0 \quad (\text{年末多存了电，可变现的库存价值})
  \end{cases}
  \]

单年毛套利收益统一为：

\[
\text{gross\_arbitrage\_yuan} = \underbrace{\sum_t p_t d_t}_{\text{放电收入}} - \underbrace{\sum_t p_t c_t}_{\text{充电成本}} + \text{soc\_settlement\_yuan}
\]

（LP 策略因 `s_N = s_init` 闭合，`soc_settlement_yuan = 0`。）

### 3.3 EFC（等效满充满放循环次数）的定义与口径

\[
\text{EFC}_{\text{year}} = \frac{\sum_t d_t / \eta_d}{E_{\text{nom}}} = \frac{\text{电池侧年放电电量}}{\text{额定容量}}
\]

- **为什么按额定容量 \(E_{\text{nom}}\) 而不是当年衰减后容量 \(E_y\) 折算？** 因为电芯厂商给出的额定循环寿命（如 6000 次）是相对于初始标称容量定义的吞吐量指标。按铭牌容量折算后，`累计 EFC` 可以直接与 `cycle_life` 对标（若按逐年衰减后的可用容量折算，会出现后期每放一次小循环 EFC 反而虚高的问题）。
- **与 SOC 窗口的关系**：若 SOC 限定在 10%–90%（窗口宽度 0.8），那么一次“10%→90%→10%”完整 SOC 往返对应的电池侧放电量为 \(0.8 E_{\text{nom}}\)，即 `0.8` 次额定 EFC，而不是 1 次。因此 `max_cycles_per_day = 2.0` 在日预算上允许每天完成 2.5 次满窗口摆动或 2 次完整循环外加余量（本工具两个预设中日预算 2.0 时实测首年 EFC 为 584 次，即日均约 1.6 次额定 EFC——正好对应每天 2 次 0.8 深度的 SOC 摆动）。
  > 实测印证：两充两放示例在 SOC 10%–90% 窗口下每天做两次完整 0.8 深度往返，电池侧日放电量 = \(2 \times 0.8 \times 1000 = 1600\) kWh，折算额定 EFC = 1.6，低于日循环预算 2.0，全年 365 天合计 `365 × 1.6 = 584` 次，与 LP 实测 `first_year_equivalent_cycles = 584.0` 完全一致！

---

### 3.4 扩展 LP：企业负荷、防逆流、余电上网与两部制需量协同

当 `config.load.enabled = True` 时，`dispatch.py::_build_lp_matrices_extended` 构建 \(4N + n_{\text{mon}}\) 维稀疏 LP：

**决策向量**：
\[
x = \big[\underbrace{c_1,\dots,c_N}_{\text{电网充电}},\; \underbrace{d^{\text{self}}_1,\dots,d^{\text{self}}_N}_{\text{自用放电}},\; \underbrace{d^{\text{exp}}_1,\dots,d^{\text{exp}}_N}_{\text{上网放电}},\; \underbrace{s_1,\dots,s_N}_{\text{时段末 SOC 电量}},\; \underbrace{M_1,\dots,M_{n_{\text{mon}}}}_{\text{各自然月最大关口净需量}}\big]^\top
\]

**目标函数**（`c_vec` 精确组装）：
- `c_vec[:n] = price + 1e-6`；
- `c_vec[idx_ds:...] = -price + pen_total`；
- `c_vec[idx_de:...] = -feed_in_price + pen_total`；
- `c_vec[idx_m:] = demand_price`（需量电价，元/(kW·月)）。

最小化 \(Z\) 即最大化“电量毛收益 + 需量电费节省 − 非财务引导项”。为什么需量电价必须进目标函数？因为 \(M_m\) 同时作为不等式右端限制了该月所有时段净购电功率：若降低 1 kW 的 \(M_m\) 可以在不减少套利充放电的前提下完成（例如把充电从晚高峰挪到后半夜），LP 会自动赚这笔需量节省；若压需量会牺牲套利收益，LP 比较 `demand_price` 与边际电价差后自动权衡。

**关键约束**（记企业原始负荷功率为 \(L_t\) kW、关口最大购电上限 \(P_{\text{grid,max}}\)、自用优先上网保护）：

| 约束类型 | 数学形式 |
| --- | --- |
| 功率平衡（关口净购电） | \(P_{\text{net},t} = L_t + \frac{c_t - d^{\text{self}}_t - d^{\text{exp}}_t}{\Delta t}\)（单位 kW） |
| 月度最大需量界定 | 对每个自然月 \(m\) 的所有 \(t\)：\(P_{\text{net},t} \le M_m\)，且 \(M_m \ge 0\)。因此 \(M_m\) 在最优解中精确等于 \(\max(0, \max_{t\in m} P_{\text{net},t})\)（若存在 \(P_{\text{demand}}>0\) 或同价退化下不超过该上界；结算时始终按逐时序列重算真实最大值） |
| 自用防逆流 | \(0 \le d^{\text{self}}_t \le \min\big(P_{\max}\Delta t,\; L_t\Delta t\big)\) |
| 自用优先上网保护 | `allow_export=False` 时 \(d^{\text{exp}}_t = 0\)；`allow_export=True` 时仅 \(\lambda_t \ge p_{\text{feed}} - 10^{-12}\) 的时段允许 \(0 \le d^{\text{exp}}_t \le P_{\max}\Delta t\)，其余时段 \(d^{\text{exp}}_t\) 上界设为 0 |
| 关口最大购电上限 | 仅当 `max_grid_import_kw > 0` 时生效：\(L_t\Delta t + c_t - d^{\text{self}}_t - d^{\text{exp}}_t \le P_{\text{grid,max}}\Delta t\)。若用户填的关口上限低于企业原始最大负荷且储能也无法削减到其以下，LP 求解器会返回不可行（`res.success=False`），代码抛出带中文排查建议的 `DispatchError` |

**自用优先上网保护的工程含义**：
不加上述 \(\lambda_t \ge p_{\text{feed}}\) 限制时，若用户把上网电价设得比谷电购电价高（例如 `feed_in = 0.45` > 谷价 `0.34`），LP 会在谷段同一小时“充 500 kW 电网电、同时把另一路电池电量 0.45 元卖给电网”，甚至跨越时段做低买高卖套利，导致目标函数表面上奖励“左手充、右手卖”的非自用行为。限制上网只发生在 \(\lambda_t \ge p_{\text{feed}}\) 时段后，意味着**储能上网放电的机会成本至少不低于上网电价**，从物理规则上杜绝了“倒买倒卖”型虚假最优，同时也让 \(\frac{\Delta Z}{\delta c}\) 在 \(f_s=0\) 端点的证明严格闭合（见上文微正则证明）。

**需量电费节省结算**（`_finalize_result` 与 `build_monthly_demand_table` 口径完全一致）：
\[
\Delta C_{\text{demand},y} = \sum_{m=1}^{12} \Big[ \max_{t\in m} L_t - \max\big(0, \max_{t\in m} P_{\text{net},t}\big) \Big] \cdot p_{\text{demand}}
\]
注意两点：
1. 基线需量按企业**原始负荷** \(L_t\) 的最大值算（不是储能运行后的负荷），配储后需量取关口净负荷最大值与 0 的较大者（向电网反送电不能被记为“负需量抵扣”）；
2. 当 \(p_{\text{demand}} = 0\) 时，结算列 `demand_savings_yuan` 为 `0.00`（即使物理净负荷峰值已被抬高），评估“不考虑需量优化的物理曲线若按真实需量电价计费会亏多少”时，必须把该物理曲线的净负荷峰值乘以实际需量电价折算。

### 3.5 负荷曲线来源与全年映射（`load_profile.py`）

- `LoadConfig.source_type` 支持 3 种来源：
  - `"preset"`：3 套内置典型负荷模板 `daytime_factory`（日间单班，谷段约 115 kW、工作高峰约 880 kW、晚尖峰 19–21 点约 180–210 kW）、`continuous_24h`（连续 24h 生产，约 800–930 kW）、`commercial_evening`（商业综合体晚高峰，18–21 点约 920–960 kW、凌晨约 145–160 kW）。
  - `"typical"`：用户提供工作日与周末各 24 小时典型负荷数组 `workday_24h_kw` / `weekend_24h_kw`，映射到日历年每个整点；`interval_minutes < 60` 时在小时内线性插值展开（保持小时均值）。
  - `"annual"`：用户导入全年逐时负荷序列 `annual_hourly_kw`，长度必须严格等于日历年小时数（平年 8760 / 闰年 8784），若步长非 60 分钟按整小时内重复/插值展开并校验长度。
- 季节性波动：内置典型模板映射到全年时乘以确定性的月度季节系数（`build_annual_load_from_typical` 实现，无随机数，跨年与重复运行结果完全一致）；CSV 全年导入则直接使用用户给定的每一天数值，不做额外平滑。
- 演示全年数据生成器 `build_demo_annual_hourly(year, interval_minutes, preset_key)`：生成含季节正弦因子、工作日/周末差异与早晚峰结构的确定性演示全年曲线（已修复 pandas 2.2 中 `DatetimeIndex.dayofweek` 返回 `np.ndarray` 无 `.to_numpy()` 方法的兼容问题，统一用 `np.asarray(...)` 转换，测试覆盖平年/闰年与多步长）。

### 3.6 容量 × 时长配比寻优（`sizing.py`）

给定额定容量集合 \(\{E_i\}\) 与放电时长集合 \(\{T_j\}\)，对每一对 \((E_i, T_j)\) 设置额定功率 \(P_{ij} = E_i / T_j\)（\(C\) 倍率 `c_rate = 1/T_j`），通过 `config.clone_with(battery={"nominal_capacity_kwh": E_i, "power_kw": P_ij})` 克隆参数后**逐候选完整运行 `simulate_project`**（不线性外推首年收益，因此每个候选各自重新受 SOC 窗口、PCS 功率、日循环预算、负荷自用上限与关口上限约束）。自动补入当前基准 `(E_base, T_base)` 并标记 `is_baseline`。`best_sizing_rows` 用 `idxmax` 分别取 `npv_yuan` 与 `irr` 最大行（精确并列时取行序首个，结果确定性）。

**边界提示**：CAPEX 公式为 `nominal_capacity_kwh × 1000 × unit_cost_yuan_per_wh + additional_capex_yuan`，暂未单独对 PCS 功率 `power_kw`（kW）计设备费。因此当容量 \(E_i\) 固定时，不同放电时长 \(T_j\)（即不同 PCS 功率 \(P_{ij}\)）的候选 CAPEX 相同，功率差异只通过“窗口内能否完成充放电量”影响收益。工程解读与实测案例见 README「容量配比寻优实测」。

---

## 4. 多年运行、寿命边界与可用容量

`simulate_project` 在单年仿真之上处理第 \(y = 1, \dots, Y_{\max}\) 个运行年（`project_years`）：

1. **SOH 与可用容量**：
   \[
   \text{SOH}_y = (1 - d_{\text{deg}})^{y-1}, \qquad E_y = E_{\text{nom}} \cdot \text{SOH}_y
   \]
   首年（\(y=1\)）\(\text{SOH}_1 = 1\)，可用容量等于额定容量。充电效率、功率上限 \(P_{\max}\) 暂不随 SOH 二次折减（属于常见的容量-only 简化假设，见第 7 节边界）。
2. **最低 SOH 退役阈值 `min_soh`**：当 `min_soh > 0` 且某年第 \(y\) 年 \(\text{SOH}_y < \text{min\_soh} - 10^{-12}\) 时，从第 \(y\) 年起提前停止运行，`stopped_reason` 记录退役原因；`min_soh = 0` 表示不按 SOH 提前退役。
3. **循环寿命上限 `cycle_life` 与开关 `enable_cycle_life_limit`**：
   - 关闭时：所有候选年份独立并行仿真，跑完后若 `累计 EFC > cycle_life`，在 `warnings` 中给出寿命超额与未计更换成本的警告。
   - 开启时：逐年累加 EFC。若第 \(y\) 年的完整年 EFC 超出剩余寿命预算 `remaining_efc`，计算当年实际运行比例：
     \[
     \text{frac}_y = \frac{\text{remaining\_efc}}{\text{year\_efc}_y} \in (0, 1)
     \]
     当年该比例之前的部分正常运行，达到寿命即退役，后续年份不再运行。折现时点为：
     \[
     \text{time\_years}_y = (y - 1) + \text{frac}_y
     \]
     例如第 3 年只运行了 0.4 年，则现金流发生在 \(t = 2.4\) 年末（近似按该部分年均匀结束折算），NPV/IRR/回收期函数均接收非等距 `times` 数组精确处理。
4. **逐年价格增长**：第 \(y\) 年的分时电价为 \(p_{y,t} = p'_t \cdot (1 + g_{\text{price}})^{y-1}\)，其中 \(p'_t\) 为经价差倍数缩放后的基础电价，`g_price` 为 `tariff_escalation_rate`（默认 0）。

---

## 5. 全投资财务模型（`evaluate_financials`）

### 5.1 初始总投资（CAPEX）

\[
\text{CAPEX} = E_{\text{nom}} \times 1000 \times u_{\text{cost}} + C_{\text{add}}
\]

其中 \(u_{\text{cost}}\) 为系统单价（元/Wh，注意 \(1\text{ 元/Wh} = 1000\text{ 元/kWh}\)），\(C_{\text{add}}\) 为其他初始投资（元，`additional_capex_yuan`，用于并网工程、场地、EMS 额外费用等）。

### 5.2 年度经营现金流与辅助用电

- **当年运维费（O&M）**（基于初始 CAPEX 计提，而非随残值递减）：
  \[
  \text{OM}_y = \text{CAPEX} \times r_{\text{om}} \times (1 + g_{\text{om}})^{y-1} \times \text{frac}_y
  \]
  其中 \(r_{\text{om}}\) 为 `annual_om_rate`，\(g_{\text{om}}\) 为 `om_escalation_rate`。
- **辅助用电成本**：将辅助用电功率 `auxiliary_power_kw`（\(P_{\text{aux}}\)，代表空调、液冷、BMS/EMS 待机与温控等持续性厂用电负荷）视为全年持续消耗的功率，按各时段电价计费：
  \[
  \text{aux\_cost}_{\text{full}} = \sum_{t=1}^{N} P_{\text{aux}} \cdot \Delta t \cdot p_{y,t}
  \]
  部分运行年同样乘以 `frac_y`。默认 \(P_{\text{aux}} = 0\)（即用户暂未单独计列辅电，或认为已在价差/效率中隐含吸收，实际项目建议显式填入 3–10 kW 量级厂用电评估影响）。
- **年净现金流（运行年，非折现时点 t=0）**：
  \[
  \text{CF}_{y} = \text{gross}_y \times \text{share} - \text{aux\_cost}_y - \text{OM}_y + \text{RV}_y
  \]
  其中 `share` 为收益分成比例 `revenue_share`（业主自投自用为 1.0；EMC 合同能源管理模式下业主方分成部分填小数）。
- **期末残值**：仅在最后一个实际运行年的净现金流中一次性加入（部分运行末年也不对折现比例二次缩放残值，残值按期末资产回收处理）：
  \[
  \text{RV}_{\text{last}} = \text{CAPEX} \times r_{\text{res}}
  \]
  即 `residual_value_rate`（默认 5%）。
- **时点 0 初始现金流**：\(\text{CF}_0 = -\text{CAPEX}\)，对应 \(t_0 = 0\)。

因此完整现金流序列的时间点为 \((0,\; t_1,\; \dots,\; t_m)\)（常规完整年时 \(t_y = y\)，寿命截断部分年时按 `time_years` 取非整数）。

### 5.3 评价指标公式

- **净现值 NPV**（折现率 \(r\) 为 `discount_rate`）：
  \[
  \text{NPV}(r) = \sum_{i=0}^{m} \frac{\text{CF}_i}{(1+r)^{t_i}}
  \]
  要求 \(r > -1\)。
- **内部收益率 IRR**：满足 \(\text{NPV}(\text{IRR}) = 0\) 的折现率（单位：年化小数）。
  - 常规现金流（\(\text{CF}_0 < 0\) 且后续均非负）：在 \([-0.9999,\; 1.0]\) 上求值并用逐步扩大上界（×10 直至 \(10^7\)）寻找异号区间，用 `scipy.optimize.brentq`（Brent 方法）求解到 `xtol=1e-12`，数值稳定无牛顿法发散问题。
  - **关于负 IRR 的解释**：如果项目亏损但亏损幅度不至于让折现率趋近 -100%，仍可能存在负实根（例如 `[-100, 40, 40]` 的 IRR ≈ `-13.67%`，表示在 -13.67% 的“负资金成本”假设下现值恰好为 0）。这并不矛盾于“静态回收期为 None”（静态回收期看的是不折现时累计现金流是否回正，本例不折现累计为 -20 < 0）。界面遇到 IRR < 0 会如实展示负百分比，提醒项目经济性不达标。
  - **非传统多次变号现金流**（如未来扩展中途大额换电池投资导致现金流正负交替）：`irr` 按从低到高的利率网格扫描第一个穿越零点的区间求根；全同号或不存在实根时返回 `None`（界面显示“无有效解”并给出中文建议，绝不显示 `nan` 或崩溃）。这也是财务分析中为什么通常建议**同时参考 NPV 与回收期**而不能只盯 IRR。
- **静态 / 动态投资回收期**：
  - 静态：折现率取 0（累计未折现现金流）。
  - 动态：折现率取 `discount_rate`（累计折现现金流）。
  - 设第 \(i-1\) 期后累计现金流 `cum[i-1] < 0` 而第 \(i\) 期后 `cum[i] ≥ 0`，在 `[t_{i-1}, t_i]` 内按现金流均匀发生做线性插值：
    \[
    T_{\text{payback}} = t_{i-1} + \frac{-\text{cum}[i-1]}{\text{cum}[i] - \text{cum}[i-1]} \cdot (t_i - t_{i-1})
    \]
    若测算期（含寿命截断）内 `cum` 从未达到 ≥ 0，返回 `None`（界面显示“未回收”）。
- **盈利指数 PI（Profitability Index）**：
  \[
  \text{PI} = \frac{\text{NPV} + \text{CAPEX}}{\text{CAPEX}} = \frac{\text{未来净现金流现值合计}}{\text{初始投资}}
  \]
  PI > 1 等价于在设定折现率下 NPV > 0。

---

## 6. 敏感性分析实现细节（`sensitivity.py`）

支持 5 个因素（`SUPPORTED_FACTORS`）：

| 因素 key | 中文名称 | 改变方式 | 是否需要重新跑 LP/规则仿真 |
| --- | --- | --- | --- |
| `spread` | 峰谷价差倍数 | `p'_t(k) = p_ref + k(p_t - p_ref)` | 需要（电价变了，最优充放时机可能变） |
| `unit_cost` | 系统单价（元/Wh） | `financial.unit_cost_yuan_per_wh` | **不需要**（见下方精确复用说明） |
| `degradation` | 年容量衰减率 | `battery.annual_degradation_rate` | 需要（影响第 2 年起可用容量） |
| `efficiency` | 往返效率 RTE | `battery.round_trip_efficiency` | 需要（影响充放效率与套利经济性） |
| `cycles_per_day` | 每日最大等效循环次数 | `dispatch.max_cycles_per_day` | 需要（影响日放电预算约束） |

**单价敏感性的精确财务复用**：
系统单价 \(u_{\text{cost}}\) 不出现在任何物理或调度约束与 LP 目标函数中，因此改变单价时最优 \(c_t, d_t\) 轨迹完全不变！它只改变 \(\text{CAPEX}\)，进而改变基于初始 CAPEX 计提的运维费 \(\text{OM}_y\) 和期末残值 \(\text{RV}\)。
因此 `one_way_sensitivity(..., "unit_cost", ...)` 只运行一次 `simulate_project`，随后对每个单价采样值调用 `evaluate_financials(base_res.operations, cfg_v)` 精确重算现金流。测试中专门验证了这条快路径与对每个单价完整重跑 `simulate_project` 的结果在 `rel=1e-11` 精度内完全一致。双因素敏感性只要其中一个因素是 `unit_cost`，同样对另一维的每个取值只求解一次物理调度，再在内层精确重算所有单价网格点。

**并行策略**：非单价单因素的外层采样最多开 2 个线程，内层 `simulate_project` 强制 `max_workers=1`（避免“外层线程 × 内层年份线程”的嵌套线程池过度争抢 CPU）；常规单次项目仿真在未开启循环寿命截断时，各运行年相互独立，内部最多开 4 个线程并行。

---

## 7. 模型边界与未包含因素（重要：实盘使用必看）

v0.3.0 已覆盖企业负荷与防逆流、余电上网、两部制需量与按容量计费比选、月度账单与现金流对账桥、贷款本息与企业所得税（折旧抵税、FIFO 亏损弥补、三免三减半）、4 省官方分时浮动比例模板、四点雨流与 Miner 寿命评估，但以下边界仍然明确存在（诚实告知比吹嘘“包算准”更专业）：

1. **官方比例真实 ≠ 电价绝对值官方：浮动基数 B 与固定分量 C 默认仍是演示值**。政策库中的月份时段表、尖/峰/平/谷/深谷浮动比例系数 $k$、文号与政府官网链接均来自公开政策原文；但展开电价公式 $P_t = B\cdot k_t + C$ 中的参与浮动基数 $B$（默认 0.60 元/kWh）与不随浮动部分固定分量 $C$（默认 0.10 元/kWh）是单一常数演示值，不是各省逐月发布的代理购电价格表。因此 `policy_to_config` **强制保持 `tariff_is_official=False`** 并在 `tariff_source_note` 写明基数为演示设定；真实项目应按当地电网企业逐月代理购电价格公告手动填入当月 $B, C$，或待后续接入月度 $B_m, C_m$ 序列。
2. **法定节假日深谷不展开具体放假日期，且比例计算统一 6 位小数舍入**。江苏、浙江政策中节假日深谷浮动系数保留在比例系数表 `ratios` 中供参考，但静态时段规则 `segments` 只映射常规月份时段，不编造春节/劳动节/国庆具体放假日期（因此江苏、浙江静态年深谷小时为 0h，常规时段合计严格 8760h）。`build_policy_rules` 展开电价时对 `B·k + C` 做 `round(..., 6)` 舍入（最大舍入误差 $\le 5\times 10^{-7}$ 元/kWh），测试按此闭式舍入复算。
3. **余电上网电价固定且带自用优先上网保护**：上网电价采用单一固定单价 `feed_in_tariff_yuan_per_kwh`，未模拟现货上网电价分时波动；采用“自用优先上网保护”（仅在时段购电价 ≥ 上网电价时允许上网放电，防止谷充上网转售扭曲）。
4. **负荷曲线与部分运行年折算口径**：典型日负荷按固定季节系数与日型映射，不模拟春节停产与气温非线性，也不含企业负荷年增长参数；寿命截断产生的部分运行年（`operating_fraction` $=\varphi<1$）中，`hourly(year)` 保留该运行年的完整代表年曲线，引擎在年度汇总层统一乘以 $\varphi$ 折算现金流与电量（对账桥同样用 `bill_save × frac` 对齐，因此部分运行年桥接残差仍严格为 0，但并非逐小时截断到退役当日）。
5. **税务与融资模型的简化（不含增值税、未严格区分免税期亏损抵扣细则、无宽限期）**：
   - 企业所得税覆盖直线折旧抵税、贷款利息税盾、FIFO 亏损池（默认 5 年）与免征/减半优惠，但**不含增值税进销项抵扣与城建/教育费附加**；折旧年限与税率需按资产类别与税法口径自行配置（默认 10 年折旧、25% 所得税为演示参数）。
   - 亏损弥补与优惠税率的实现顺序为：先清理过期亏损桶并入库当年新亏损 → 再用 FIFO 亏损桶抵减当年正的弥补前应税所得 → 最后将剩余净应税所得乘以当年适用税率 $\tau_y^{\text{eff}}$（免征年 $\tau_y^{\text{eff}}=0$）。这意味着**免征/减半年的正应税所得也会先消耗历史亏损桶余额**；若实务中享受免税的项目所得不参与亏损抵减，需按当地税务口径另行调整。第 $v$ 年亏损可抵减第 $v+1, \dots, v+M$ 年所得（恰 $M$ 个纳税年度，代码判据 `year_seq - vintage > max_years` 时作废，默认 $M=5$）。
   - 还本付息按期初余额计息，不支持建设期宽限期（只付息不还本）；第 0 期贷款发放与初始投资按净额自筹出资计入资本金现金流；期末残值计入全投资税后与资本金现金流（视为回收投入），而 CFADS 分子不含残值。EMC 仅以单一 `revenue_share` 比例分成，未拆业主/投资方双主体独立报表。
6. **雨流寿命评估独立于事主财务模型，幂律参数为演示经验值**：S-N 曲线 $N(\text{DOD}) = N_{\text{ref}}\cdot \text{DOD}^{-k}$ 中 $k$（默认 1.0，测试对比 1.5）与 $N_{\text{ref}}$（取电池参数 `cycle_life` 默认 6000 次）是通用演示参数，不是特定电芯厂商实测曲线；输入 SOC 按 0–100 百分数处理，`dod = clip(range/100, 0, 1)`，损伤计算时 `dod` 下限取 `1e-12`。模块**不回写**主引擎逐年 `annual_degradation_rate` 或循环寿命截断，避免未标定的幂律与主引擎年限衰减双重计损；“按首年损伤外推寿命年数 $1/D$”也未计入日历老化（日历老化与循环老化存在耦合协同效应）。
7. **电池与 PCS 成本线性、时段内功率恒定**：CAPEX 主体按 kWh 线性计价（PCS 功率独立成本与升压站可并入 `additional_capex_yuan` 但未单设单价参数，也无中途增容 Augmentation 资本开支计划）；在选定时长步长（如 60/30/15 分钟）内充放功率视为恒定，未对 15 分钟最大需量考核窗口内的瞬时尖峰留额外安全裕度（工程实操建议关口上限或需量目标预留 2%–5% 裕度）；寻优为离散网格全仿真枚举，非连续凸优化。

---

## 8. 标准手算复核算例验算汇总

完整推导见根目录 `README.md` 与 `examples/README.md`，此处列出独立公式与代码交叉验证的核心数值（平年 2025，`build_hand_check_config`）：

- \(\eta_c = \eta_d = \sqrt{0.81} = 0.9\)，\(P_{\max}\Delta t = 30\text{ kWh}\)。
- 每日 00:00–01:00 充 \(c = 30\text{ kWh}\)（储能 +27 kWh 至 37 kWh）；12:00–13:00 放 \(d = 27 \times 0.9 = 24.3\text{ kWh}\)（储能回到 10 kWh，满足闭合）。
- 每日充电成本 \(30 \times 0.2 = 6\) 元；放电收入 \(24.3 \times 1.0 = 24.3\) 元；日毛利 \(18.3\) 元。
- 全年：`charge_grid_kwh = 10950`、`discharge_grid_kwh = 8869.5`、`charge_cost_yuan = 2190`、`discharge_revenue_yuan = 8869.5`、`gross_arbitrage_yuan = 6679.5`。
- 首年 EFC = \((8869.5 / 0.9) / 100 = 98.55\)。
- CAPEX = 5000 元，\(\text{CF}_0 = -5000\)，\(\text{CF}_1 = 6679.5\)：
  - \(\text{IRR} = 6679.5/5000 - 1 = 0.3359\)；
  - \(\text{NPV}(10\%) = -5000 + 6679.5/1.1 = 1072.272727...\)；
  - 静态回收期 = \(5000/6679.5 = 0.7485590239...\) 年；
  - 动态回收期（折现率 10%，按期初/期末折现现金流线性插值）：第 1 年末折现现金流为 \(6679.5/1.1 = 6072.2727...\) 元，故 \(T_{\text{dpb}} = 0 + \dfrac{5000}{6072.2727...}\times 1 = 0.8234149263...\) 年（模拟结果同为 `0.823414926`）。

---

## 9. v0.3.0 扩展模块数学模型详解（与源码逐行对应）

本章对应 `billing.py`、`financing.py`、`policy_tariffs.py`、`degradation_life.py` 与 `html_report.py` 的真实实现，所有不等号、舍入位与下标口径均已对照代码与单元测试核验。

### 9.1 月度电费账单与 14 行对账桥（`billing.py`）

#### （1）月度关口电量与电价结算
设第 $m$ 个月包含的仿真步集合为 $T_m$，步长 $\Delta t$（小时，等于 `interval_minutes / 60`），负荷功率 $L_t$、关口净负荷功率 $P_t^{\text{net}}$（配储后）与时段电价 $p_t$。关口购电功率与上网功率非负分解：
$$P_{t}^{\text{imp}} = \max(P_t^{\text{net}}, 0), \qquad P_{t}^{\text{exp}} = \max(-P_t^{\text{net}}, 0)$$
记变压器容量 $K_{\text{kva}}$，上网电价 $p_{\text{fi}}$，第 $m$ 月：
- 配储前电度电费：$E_m^{\text{pre}} = \sum_{t \in T_m} L_t \Delta t \cdot p_t$（未配储且无负荷内部发电时，配储前关口购电等于负荷 $L_t$）；
- 配储后电度电费与上网收入：$E_m^{\text{post}} = \sum_{t \in T_m} P_t^{\text{imp}}\Delta t \cdot p_t$，上网收入 $R_m^{\text{fi}} = p_{\text{fi}} \sum_{t \in T_m} P_t^{\text{exp}}\Delta t$；
- 配储前后计费最大需量：$D_m^{\text{pre}} = \max_{t \in T_m} L_t$，$D_m^{\text{post}} = \max_{t \in T_m} P_t^{\text{imp}}$（即 `max(net_kw, 0)`，净上网时段不计购电需量，与 `dispatch.py` 的 `max(0, max(net_load))` 完全等价）。

#### （2）基本电费三种计费规则
设按需量单价基准 $p_d$（`BillingParams.demand_price_yuan_per_kw_month` 为空时取配置 `demand_charge_price_yuan_per_kw_month`），容量单价 $p_{\text{kva}}$：
- **260 kWh/kVA 阈值折扣（仅按需量模式且开关启用时）**：当
  $$\frac{E_{m,\text{load}}}{K_{\text{kva}}} \ge \theta_{260} - 10^{-12}, \qquad E_{m,\text{load}} = \sum_{t \in T_m} L_t \Delta t$$
  满足时令当月执行单价 $p_d^{\text{appl}} = p_d \cdot \alpha_{\text{disc}}$（默认 $\theta_{260}=260$、$\alpha_{\text{disc}}=0.9$），否则 $p_d^{\text{appl}} = p_d$。折扣在配置折扣参数后**对配储前后账单统一采用该月基于负荷的阈值判定结果**（即配储前后执行同一 $p_d^{\text{appl}}$，规则源自发改价格〔2023〕526 号按变压器容量对应月用电量水平执行折扣的精神，具体执行月份口径以当地电网规则为准）。
- **按需量计费基本电费函数**（合同核定需量 $D_c$ 可选，超合同倍数 $\alpha_{\text{over}} \ge 1$）：
  $$C^{\text{basic}}(D, p_d^{\text{appl}}) = \begin{cases} p_d^{\text{appl}} \cdot D, & D_c \text{ 未设置（None）} \\ p_d^{\text{appl}} \min(D, D_c) + p_d^{\text{appl}}\,\alpha_{\text{over}} \max(0, D - D_c), & D_c \text{ 已设置} \end{cases}$$
- **按容量计费基本电费**：$C_m^{\text{basic,pre}} = C_m^{\text{basic,post}} = K_{\text{kva}} \cdot p_{\text{kva}}$（常数，与储能充放无关，故月基本电费节省恒为 0，同时网页展示需量单价应用值为 0 代表不按需量计收）。

第 $m$ 月总账单与节省：
$$B_m^{\text{pre}} = E_m^{\text{pre}} + C_m^{\text{basic,pre}}, \qquad B_m^{\text{post}} = E_m^{\text{post}} - R_m^{\text{fi}} + C_m^{\text{basic,post}}, \qquad S_m = B_m^{\text{pre}} - B_m^{\text{post}}$$
全年节费率 $= \dfrac{\sum_m S_m}{\sum_m B_m^{\text{pre}}} \times 100\%$（分母 $>0$ 时）。

#### （3）14 行对账桥严格代数闭合证明
记所选运行年在 `result.yearly` 中对应行的运行比例为 $\varphi$（`operating_fraction`），业主分成比例为 $\phi$（`revenue_share`），引擎该年指标为：
- `gross_arbitrage_yuan` $= G$，含期末库存电量价值结算项 `soc_settlement_yuan` $= S_{\text{soc}}$（主模型关系 $G = (\text{放电收入} - \text{充电成本})\varphi + S_{\text{soc}}$；LP 策略因年末 SOC 闭合恒有 $S_{\text{soc}} = 0$）；
- `demand_savings_yuan` $= D_{\text{eng}}$（已含 $\varphi$ 折算），`total_gross_benefit_yuan` $= G + D_{\text{eng}}$；
- `owner_arbitrage_yuan` $= (G + D_{\text{eng}})\phi$，辅助电费 `aux_cost_yuan` $= A$、运维 `om_cost_yuan` $= O$、残值 `residual_value_yuan` $= R$、`net_cash_flow_yuan` $= \text{CF}_{\text{net}} = (G+D_{\text{eng}})\phi - A - O + R$。

定义账单侧合计：
$$\Delta E_{\text{bill}} = \sum_{m=1}^{12} (E_m^{\text{pre}} - E_m^{\text{post}} + R_m^{\text{fi}}), \quad \Delta B_{\text{bill}} = \sum_{m=1}^{12} (C_m^{\text{basic,pre}} - C_m^{\text{basic,post}}), \quad S_{\text{bill}} = \Delta E_{\text{bill}} + \Delta B_{\text{bill}}$$
14 行对账桥中各桥接项与第 6 项构造为：
$$\text{Gap}_{\text{elec}} = (G - S_{\text{soc}}) - \Delta E_{\text{bill}}\varphi, \qquad \text{Gap}_{\text{basic}} = D_{\text{eng}} - \Delta B_{\text{bill}}\varphi$$
$$\text{Row6} = S_{\text{bill}}\varphi + \text{Gap}_{\text{elec}} + \text{Gap}_{\text{basic}}$$
代入 $\text{Gap}$ 展开，$\Delta E_{\text{bill}}\varphi$ 与 $\Delta B_{\text{bill}}\varphi$ **代数抵消**：
$$\text{Row6} = (\Delta E_{\text{bill}} + \Delta B_{\text{bill}})\varphi + (G - S_{\text{soc}} - \Delta E_{\text{bill}}\varphi) + (D_{\text{eng}} - \Delta B_{\text{bill}}\varphi) = (G - S_{\text{soc}}) + D_{\text{eng}}$$
- 在标准 LP 场景（$S_{\text{soc}}=0$，无桥接差）下 $\text{Row6} = G + D_{\text{eng}} = \text{total\_gross\_benefit\_yuan}$，`bridge_row6_vs_engine_yuan` 残差恒为 0；
- 对寿命截断的部分运行年（$\varphi < 1$），`hourly(year)` 提供完整代表年曲线，账单节省是代表年未缩放值，乘以 $\varphi$ 后恰好等于引擎年度折算值，因此第 4、5 桥接项与第 6 行残差**在 $\varphi=0.5808$ 等部分运行年实测仍全部为 0**（已写入 `tests/test_billing_financing.py::test_monthly_bill_partial_fractional_year_bridge_closes` 防回归）；
- 第 7–12 行依次是：$-\text{非业主分成} = -(1-\phi)(G+D_{\text{eng}})$（`reconciliation_df` 第 7 行存负数）、第 8 行 $=\text{Row6} + \text{Row7} = (G+D_{\text{eng}})\phi$、第 9 行 $-A$、第 10 行 $-O$、第 11 行 $+R$、第 12 行 $=\text{CF}_{\text{net}}$。若用户配置了与调度层不一致的合同超量倍数或 260 折扣，第 5 桥接项会显式非零并解释差额去向——这就是对账桥“既不掩盖口径差也不允许对不上账”的设计意义。

#### （4）基本电费方式比选 `compare_basic_charge_modes`
对模式 $\mu \in \{\text{demand}, \text{capacity}\}$，分别构造配置并**重新运行仿真**（保持 `keep_hourly=True`）：
- 按需量模式：调度层需量电价取 `demand_price_for_dispatch`（默认同需量单价 $p_d$），LP 目标含月度最大需量项；
- 按容量模式：调度层需量电价显式置为 **0.0**，因为按容量基本电费 $K_{\text{kva}}p_{\text{kva}}$ 是不随调度改变的常数，不应进入最优目标函数扭曲充放电；LP 在物理约束下做纯电量收益最大化（额外桥接层再按分段倍率与折扣精确结算账单）。

随后分别用 `compute_monthly_bill` 按各自账单参数精确重算配储前后年电费，输出年节省与最优计费方式。注意比选口径是**首年电费账单（不含运维、税费与资本时间价值）**。

### 9.2 投融资杠杆、企业所得税与寿命周期会计恒等式（`financing.py`）

设初始总投资 $C_0 = \text{CAPEX}$，贷款比例 $\ell \in [0, 0.9]$，贷款年利率 $r$，贷款期限 $N_d$ 年（整数），所得税基准税率 $\tau$，折旧年限 $N_{\text{dep}}$ 年，残值率 $\gamma$，亏损最长弥补年限 $M$（默认 5）。

#### （1）还本付息计划与强制结清
- 贷款本金 $L_0 = C_0 \ell$，期初自筹出资 $E_0 = C_0 - L_0$。
- 等额本息计划年本息额：$A = \begin{cases} L_0 \dfrac{r}{1 - (1+r)^{-N_d}}, & r > 0 \\ L_0 / N_d, & r = 0 \end{cases}$
- 第 $i$ 个实际运行年（序号 `seq` $= i+1$，$i=0, 1, \dots, n_{\text{rows}}-1$，$n_{\text{rows}}$ 为寿命截断后实际仿真运行年数）：
  - 期初余额 $B_{i,\text{start}} = \max(0, B_{i-1,\text{end}})$；利息 $I_i = B_{i,\text{start}} \cdot r$（若 $B_{i,\text{start}} \le 10^{-9}$ 则本金利息均置 0）；
  - 若 `seq == n_rows` 或 `seq >= N_d`：**强制偿还全部剩余本金** $\text{Prin}_i = B_{i,\text{start}}$，保证末年结清残差为 0（项目寿命短于贷款期时退役即结清贷款）；
  - 否则等额本息还本 $\text{Prin}_i = \min(\max(0, A - I_i), B_{i,\text{start}})$，等额本金还本 $\text{Prin}_i = \min(L_0 / N_d, B_{i,\text{start}})$；
  - 期末余额 $B_{i,\text{end}} = \max(0, B_{i,\text{start}} - \text{Prin}_i)$，本息支出 $\text{DS}_i = \text{Prin}_i + I_i$。

#### （2）直线折旧与末年残值对齐
可折旧基数 $D_{\text{base}} = C_0(1 - \gamma)$，基准年折旧 $d_{\text{ann}} = D_{\text{base}} / N_{\text{dep}}$，当年运行比例 $\varphi_i = \text{operating\_fraction}_i$：
- 非最后运行年且 `seq <= N_dep`：$\text{Dep}_i = \min(d_{\text{ann}}\varphi_i,\ \max(0, D_{\text{base}} - \text{cumDep}_{i-1}))$；
- 非最后运行年且 `seq > N_dep`：$\text{Dep}_i = 0$；
- **最后运行年（`seq == n_rows`）**：$\text{Dep}_{\text{last}} = \max(0, D_{\text{base}} - \text{cumDep}_{\text{last}-1})$（补提全部未提足折旧）。
由数学归纳立得全周期**累计折旧** $\sum_i \text{Dep}_i = D_{\text{base}}$，期末账面净值 $C_0 - \sum \text{Dep}_i = C_0\gamma = \text{residual\_value\_yuan}$，因此期末处置残值不产生任何虚假账面处置损益。

#### （3）FIFO 亏损弥补池与双口径所得税
池内维护按发生年份升序排列的桶列表 `[vintage_year, remaining_amount]`。第 `seq` 运行年结算步骤严格按代码顺序：
1. **过期清理**（$M > 0$ 时）：凡满足 `year_seq - vintage > M` 的桶，剩余额度全部计入 `expired`（过期作废亏损）并移除；$M = 0$ 时清空所有历史桶。
2. **当年亏损入库**：若弥补前应税所得 $\text{TI} < 0$ 且 $M > 0$，新建桶 `[seq, -TI]`；若 $M = 0$ 则当年亏损不入池（不可后转）。
3. **FIFO 抵减**：初始 `net_taxable = max(0, TI)`。若 `net_taxable > 0`，按桶的入池先后顺序依次抵扣 `take = min(remaining_income, bucket_amount)`，直至 `net_taxable` 归零或池耗尽；统计当年弥补亏损额 `used_loss`。
4. **税额计算**：$\text{Tax} = \max(0, \text{net\_taxable}) \cdot \tau_{\text{eff}}$，其中执行税率按**实际运行序号** `seq` 决定（非日历年号）：
   $$\tau_{\text{eff}}(\text{seq}) = \begin{cases} 0, & \text{seq} \le n_{\text{free}} \\ 0.5\tau, & n_{\text{free}} < \text{seq} \le n_{\text{free}} + n_{\text{half}} \\ \tau, & \text{seq} > n_{\text{free}} + n_{\text{half}} \end{cases}$$
`with_three_free_three_half(**kw)` 即设置 `tax_free_years=3, tax_half_years=3`。
本模块维护两个**相互独立**的 `_LossCarryforwardPool` 实例：
- 全投资池：弥补前应税所得 $\text{EBIT}_i^{\text{U}} = \text{CF}_{op,i} - \text{Dep}_i$（其中税前经营现金流 $\text{CF}_{op,i} = \text{owner\_arbitrage} - \text{aux\_cost} - \text{om\_cost}$）；
- 股东池：弥补前应税所得 $\text{TI}_i^{L} = \text{EBIT}_i^{\text{U}} - I_i$（扣除利息费用，体现利息税盾）。

#### （4）三口径现金流序列与折现时点
现金流时点数组为 `times = [0.0] + list(yearly["time_years"])`，其中主模型折现时点 `time_years` $= (\text{op.year} - 1) + \varphi_i$（支持非整数寿命截断年末时点）：
- **全投资税前（主模型口径）**：$t_0$ 为 $-C_0$，第 $i$ 年为 $\text{CF}_{op,i} + R_i$（即 `result.yearly.net_cash_flow_yuan`）；
- **全投资税后 FCFF（融资无关）**：$t_0$ 为 $-C_0$，第 $i$ 年为
  $$\text{CF}_{U,i} = \text{CF}_{op,i} - \text{Tax}_{U,i} + R_i$$
  用主模型折现率 $r_{\text{disc}}$（`financial.discount_rate`）折现求 NPV 与 IRR，满足 $\text{IRR}_{U,\text{税后}} \le \text{IRR}_{\text{税前}}$（正收益征税）且与贷款比例无关（严格融资无关性已由随机不变量测试断言）；
- **资本金现金流（股东口径）**：$t_0$ 为 $-E_0$，第 $i$ 年为
  $$\text{CF}_{E,i} = \text{CF}_{op,i} - \text{Tax}_{L,i} - \text{Prin}_i - I_i + R_i$$
  用资本金折现率 $r_{\text{eq}}$（默认取主模型折现率，`equity_discount_rate` 可覆盖）求 NPV。

#### （5）CFADS、DSCR 与会计大恒等式闭式证明
- 可偿债现金流（不含期末处置残值，行业融资审查标准口径）：$\text{CFADS}_i = \text{CF}_{op,i} - \text{Tax}_{L,i}$；
- 偿债备付率：仅在本息支出 $\text{DS}_i > 10^{-6}$ 的年份计算 $\text{DSCR}_i = \text{CFADS}_i / \text{DS}_i$，其余年份为 `None`（统计最小/平均 DSCR 与低于 1.0 / 1.2 的年数时忽略）。
- **股东累计净现金流大恒等式**：把全部运行年与 $t=0$ 的 `cfs_equity` 求和：
  $$\begin{aligned}
  \sum_{i=0}^{n_{\text{rows}}} \text{CF}_{E,i}
  &= -E_0 + \sum_{i=1}^{n_{\text{rows}}} (\text{CF}_{op,i} - I_i - \text{Prin}_i - \text{Tax}_{L,i} + R_i) \\
  &= \Big(-E_0 - \sum_{i=1}^{n_{\text{rows}}} \text{Prin}_i\Big) + \sum_{i=1}^{n_{\text{rows}}} (\text{CF}_{op,i} + R_i) - \sum_{i=1}^{n_{\text{rows}}} I_i - \sum_{i=1}^{n_{\text{rows}}} \text{Tax}_{L,i}
  \end{aligned}$$
  由于本金全部还清（$\sum \text{Prin}_i = L_0$）且 $E_0 + L_0 = C_0$，而主模型累计税前净利润恰为 $\text{net\_profit\_total\_yuan} = -C_0 + \sum_{i=1}^{n_{\text{rows}}}(\text{CF}_{op,i} + R_i)$，因此严格有：
  $$\sum_{i=0}^{n_{\text{rows}}} \text{CF}_{E,i} = \text{net\_profit\_total\_yuan} - \sum_{i=1}^{n_{\text{rows}}} I_i - \sum_{i=1}^{n_{\text{rows}}} \text{Tax}_{L,i}$$
  这就是 `metrics["equity_profit_bridge_residual_yuan"]` 在任意随机参数下均严格为 `0.00`（浮点精度内 $\sim 10^{-10}$ 元）的代数根源。
  同理，若你拿 `schedule_df["资本金现金流(元)"]` 单列求和（只有 $n_{\text{rows}}$ 个运行年行，**不含 $t=0$ 的 $-E_0$ 期初出资行**），它与股东全周期净收益的关系是 `lifetime_equity_net_profit_yuan == sum(schedule_df_col) - equity_initial_yuan`——随机不变量测试专门对这条关系做了精确断言（这也是初版测试少减期初自筹而差出恰好 `equity_initial_yuan` 元时揪出的口径认知）。

### 9.3 官方分时电价比例模板与电价展开（`policy_tariffs.py`）

每个 `OfficialPolicy` 记录：
- `ratios: dict[str, float]`：时段类型名到浮动系数 $k$ 的映射（平段基准 $k_{\text{平}} = 1.0$，例如山东尖/峰/谷/深谷为 $2 / 1.7 / 0.3 / 0.1$）；
- `segments`：按月份分组与时段类型组织的每日时段区间列表（支持 `HH:MM` 半点边界与跨午夜/星期规则）；
- `slot_minutes`：政策时间网格的最小时间步长（山东/浙江/广东为 60，江苏因尖峰与深谷出现 19:30、11:00 等半点边界而取 30）；
- 元数据：政府文号 `document_number`、执行日期 `effective_date`、适用说明 `scope_note`、简化说明 `simplifications_note` 与官方原文链接 `source_urls`。

展开规则电价时，对时间索引 $t$ 所属时段类型 $\text{type}(t)$ 计算：
$$P_t = \operatorname{round}(B \cdot k_{\text{type}(t)} + C,\ 6)$$
（`round(..., 6)` 为 Python 十进制舍入；最大绝对舍入误差 $\le 5\times 10^{-7}$ 元/kWh。）`build_policy_type_grid` 生成的静态时段标签序列满足：
1. 索引为带时区的 `DatetimeIndex`，长度严格等于 $\dfrac{8760 \times 60}{\text{slot\_minutes}}$（按 2025 平年展开；闰年由主仿真日历年参数决定），严格单调递增、无重复、无缺口；
2. `period_type` 取值集合是 `ratios` 键的子集，全年各类型小时数之和严格等于 8760h；
3. 不将节假日深谷强制映射到猜测的日期上（江苏/浙江常规静态深谷小时为 0，但深谷系数原样保留）。

`policy_to_config(policy_key, base_config=None, *, floating_base_yuan_per_kwh=0.60, fixed_component_yuan_per_kwh=0.10)` 的不可破坏约束：
- 生成的 `TariffRule` 时段规则与原 `base_config`（若给定）的**电池、负荷、财务参数完全不变**（不可变 dataclass 深拷贝替换电价规则），`dispatch.interval_minutes` 自动设为 `pol.slot_minutes`；
- 强制设置 `tariff_is_official = False`，并在 `tariff_source_note` 中写入政策文号、官方链接与「浮动基数 B 与固定分量 C 为设定演示基数，非官方当月购电价」声明。

### 9.4 雨流循环计数与 Miner 寿命损伤（`degradation_life.py`）

#### （1）反转点提取与起始锚点口径
对原始序列 $x_0, x_1, \dots, x_{N-1}$：
- 首点 $x_0$ 无条件作为起始锚点 `(0, x_0)` 入反转序列；与上一个已记录反转值相等的平台点直接忽略；
- 若新点与上一段方向相同（`d_prev` 与 `d_cur` 同正或同负），则**用当前更极端的点原位替换栈顶反转点**（保留其最新原始索引 `i`）；
- 否则追加为新反转点。设最终提取到 $m$ 个严格交替反转点 $\{(i_j, v_j)\}_{j=0}^{m-1}$，因为包含起点锚点且相邻段首尾相连，半/整循环数闭合守恒恒等式为：
  $$\sum_{c} \text{count}_c = \frac{m - 1}{2}$$
  例如全平序列 `[50.0]*500` 返回 `[(0, 50.0)]`（`m=1`，提取 0 个循环，公式给出 `(1-1)/2=0`）；单调序列 `[0, 10, 30, 60, 100]` 返回 2 个反转点（`m=2`），流结束时栈内 1 段残余发散段计 0.5 个循环，`(2-1)/2 = 0.5` 精确一致。

#### （2）栈式三点判据（ASTM E1049-85 雨流计数等价实现）
维护栈 `st` 与起始边界索引标记 `z_idx`（初始为 `rev[0]` 的原始索引）。依次遍历每个反转点压入 `st`，只要栈内元素数 $\ge 3$ 就检查最新两段幅值：
$$X = |v_{\text{top}} - v_{\text{top}-1}|, \qquad Y = |v_{\text{top}-1} - v_{\text{top}-2}|$$
若 $X < Y - 10^{-12}$，则不满足雨流下落条件，跳出内层循环继续读下一个反转点；若 $X \ge Y - 10^{-12}$（容差处理浮点等幅），提取栈底相邻两点构成的 $Y$ 循环：
- **边界半循环判定**：若该 $Y$ 段的左端点原始索引等于 `z_idx`（说明到达当前已识别最左边界），计数 $\text{count} = 0.5$，从栈中弹出最底部一个点 `st.pop(0)`，并更新 `z_idx` 为新栈底索引；
- **内部整循环判定**：否则计数 $\text{count} = 1.0$，删除构成 $Y$ 的两个中间点 `st[-3]` 与 `st[-2]`，保留更早的栈底元素和最新点 `st[-1]`。
输入序列流全部结束后，栈内剩余的每一对相邻残余点 $(v_i, v_{i+1})$ 各计为 $\text{count} = 0.5$ 的半循环。
实现已与权威开源算法参考 `iamlikeme/rainflow`（MIT 协议，仅作测试基准对拍参考）与 ASTM E1049-85 基准算例核对（`tests/test_degradation_life.py`），且满足数学对称性：对任意仿射变换 $x' = a x + b$（$a > 0$）循环次数不变、`range` 放大 $|a|$ 倍（即幅值精确线性缩放）；镜像变换 $x' = 100 - x$ 下各循环 `range`、`count` 与 Miner 损伤不变。

#### （3）S-N 幂律与 Miner 线性累积损伤
输入序列按 **SOC 百分数（0–100）** 解释：每个循环的全幅差 `range`（单位：百分点）对应的放电深度为：
$$\text{DOD}_c = \operatorname{clip}(\text{range}_c / 100,\ 0,\ 1)$$
采用参考点寿命曲线（`cycle_life_at_dod`）：
$$N_{\text{life}}(\text{DOD}) = N_{\text{ref}} \cdot \left(\frac{\text{DOD}}{DOD_{\text{ref}}}\right)^{-k}, \qquad DOD_{\text{ref}} = 1.0$$
（参数校验要求 `dod > 0, N_ref > 0, DOD_ref > 0, k > 0`；计算 `damage` 时防除零将 $\text{DOD}$ 下限钳制在 $10^{-12}$）。第 $c$ 个提取循环的寿命损伤贡献与总 Miner 损伤：
$$d_c = \frac{\text{count}_c}{N_{\text{life}}(\text{DOD}_c)}, \qquad D = \sum_c d_c$$
按首年损伤线性外推的循环寿命参考年数 $T_{\text{cycle}} = 1 / D$（要求 $D > 0$，若 $D=0$ 即全年无循环则为 `None`）。
**其他三个关键汇总指标（可直接手算）**：
- 循环合计（含半循环折算）：$N_{\text{cyc}} = \sum_c \text{count}_c$；
- DOD 加权等效循环次数：$N_{\text{EFC}}^{\text{rf}} = \sum_c \text{count}_c \cdot \text{DOD}_c$——它代表“放电深度加权的循环次数”，每个完整循环电池放电 $\text{DOD}\cdot Q_{\text{nom}}$，半循环对称折算一半，因此 $k=1$ 时物理含义与主引擎按电池侧年放电电量/额定容量计算的 EFC 完全对应（日间工厂场景实测两者均为 **573.39** 次）；
- 循环加权平均放电深度：$\overline{\text{DOD}} = \dfrac{\sum_c \text{count}_c \text{DOD}_c}{\sum_c \text{count}_c}$。

**为什么 $k > 1$ 反而使日间工厂外推寿命变长（防止讲反方向）？**
因为 $N_{\text{ref}}$ 锚定在 $\text{DOD}=1$（100% DOD）处。对 $\text{DOD} < 1$ 的循环，$k$ 增大使 $N(\text{DOD}) = N_{\text{ref}}\text{DOD}^{-k}$ 增大（即同等浅放电深度下可承受更多次循环），损伤 $n_i / N(\text{DOD})$ 减小。当平均 DOD 为 78.55%（小于 100%）时，$k$ 从 1.0 增至 1.5，单年损伤从 **0.095565** 降至 **0.084894**，外推循环寿命从 10.46 年增至 11.78 年。物理含义正是「浅充浅放对深充深放的非线性延寿优势在 $k>1$ 时被放大」，而非“深充深放更延寿”。

### 9.5 离线交互 HTML 报告与可复现性（`html_report.py` / `analytics_summary.py`）
- 报告生成的所有指标、表格与图表直接调用与 Streamlit 相同的底层仿真 `ProjectResult` 和扩展模块函数，**不另起第二套计算公式**，保证 README、Streamlit、Excel/CSV 与离线 HTML 数字同源一致。
- 第 1 张 Plotly 图用 `include_plotlyjs="inline"` 内嵌完整 plotly.js 源码，后续图表用 `include_plotlyjs=False` 复用同一页面脚本上下文，因此**断网双击单个 `.html` 文件也能缩放、悬浮读数**，无任何外部 CDN 网络请求；同时引入 `@media print` CSS（隐藏多余外边距、允许分页符避免图被切断、表格缩放适配 A4 宽度）支持浏览器“打印 → 另存为 PDF”。
- 安全与编码：嵌入 HTML 表格前对字符串做标准 HTML 转义，防止用户自定义 `project_name` 或来源备注含 `<script>` 时触发脚本注入；CSV 统一 `utf-8-sig`（带 BOM，Excel 中文打开不乱码）；JSON 配置往返保留全部 v0.3.0 参数。
---

## 10. v0.4.0 进阶模块数学模型与恒等式推导

本节补充 v0.4.0 五个独立模块的严格数学关系、工程近似边界与对账证明。五个模块全部通过组合原生公开原语工作，不修改 `SimulationConfig` 指纹，因此所有快照与旧配置 `config.to_dict()` 哈希保持不变。

### 10.1 二维容量功率寻优（`advanced_sizing.py`）：锚定与物理/财务解耦的精确性证明

**成本模型**：给定电池单价 $c_{\text{bat}}$（元/Wh）、PCS 单价 $c_{\text{pcs}}$（元/W）、固定投资 $I_{\text{fix}}$（元）：
$$\text{CAPEX}(E, P) = 1000\,c_{\text{bat}}\,E + 1000\,c_{\text{pcs}}\,P + I_{\text{fix}}$$

**锚定恒等式**：设基准配置额定容量 $E_0$、额定功率 $P_0$，原生总投资 $I_{\text{base}} = 1000\,u_0 E_0$（其中 $u_0$ 为元/Wh）。`anchor_power_capex_to_config` 取 $c_{\text{bat}} = \frac{I_{\text{base}} - 1000 c_{\text{pcs}} P_0 - I_{\text{fix}}}{1000 E_0}$，代入得
$$\text{CAPEX}(E_0, P_0) = 1000 E_0 \cdot \frac{I_{\text{base}} - 1000 c_{\text{pcs}} P_0 - I_{\text{fix}}}{1000 E_0} + 1000 c_{\text{pcs}} P_0 + I_{\text{fix}} = I_{\text{base}}$$
故锚点总投资与主模型分毫不差（浮点误差 $< 10^{-9}$ 元）。注意必须要求 $I_{\text{base}} - 1000 c_{\text{pcs}}P_0 - I_{\text{fix}} > 0$，否则电池单价非正，构造时立即抛出 `ValueError`。

**物理/财务解耦精确性定理**：原生 `run_physical_simulation(cfg)` 生成的逐年充放电功率序列 $\{p^{\text{ch}}_{t}, p^{\text{dis}}_{t}\}$ 取决于电价序列、负荷曲线、`BatteryParams`（容量 $E$、功率上限 $P$、效率、SOC 窗口、倍率与寿命约束）、运维目标函数中的磨损与需量成本系数以及 `DispatchConfig`；**它不读取 `FinancialParams` 中的折现率、所得税率、残值率或总投资单价**（运维成本率在引擎内若按固定元/kWh 计费，则同样不随 CAPEX 缩放而变）。设某候选配置通过 `clone_with` 把总投资精确实现为 $\text{CAPEX}_{\text{target}}(E,P)$（即调整合并后的单位容量单价 `unit_cost` 并清零附加固定投资 `additional_capex_yuan`，使 `battery.capacity_kwh * 1000 * unit_cost + additional_capex_yuan` 精确等于目标三部分和），则：
- 对纯线性估值口径与 PCS 分离估值口径，调用同一个 `phys = run_physical_simulation(cfg_pcs)`，分别传入两个仅财务参数不同的克隆配置给 `run_project_from_physical(phys, cfg_x)`；
- 两次财务评估得到的逐年充放电电量、循环寿命、衰减折减系数 **100% 相同**，唯一差异是总投资 $I$ 以及以 $I$ 为基数计算的按比例运维费与期末残值（残值率 `residual_value_rate` 乘 $I$）。

因此「纯线性最优解映射到 PCS 真实成本下的 NPV」不是线性插值近似，而是**严格把同一物理运行序列代入另一套真实财务公式计算出的精确解**。

**Pareto 非支配判定**：候选点 $i=(I_i, V_i)$（投资 $I$、NPV $V$）为 Pareto 有效，当且仅当不存在 $j$ 使得 $(I_j \le I_i \land V_j \ge V_i) \land (I_j < I_i \lor V_j > V_i)$。等价于按 $I$ 升序排序后仅保留 NPV 严格创历史新高的前缀极大值点（相同投资并列时保留最大 NPV 去重，避免并列投资互相误判为非支配）。

### 10.2 EMC 双主体守恒定理与业主零投入 IRR 不存在的证明（`emc.py`）

对任意运行年 $y$，电表侧真实总账单节省 $S_{\text{bill},y}$ 由 `compute_monthly_bill` 汇总得到（该值由物理电价、负荷与调度唯一确定，不读取 `financial.revenue_share`——`revenue_share` 只是主模型用来切分净收益给业主的参数，若在 EMC 合同里先乘一次 `revenue_share` 再乘合同折扣 $\alpha_{\text{disc}}$，相当于把收益切了两遍，属于口径错误）。

按合同定义投资方应收结算款 $P_y$（三模式定义见 README 方法第 12 节），双方现金流定义为：
$$\text{OwnerNet}_y = S_{\text{bill},y} - P_y, \qquad \text{InvOpCF}_y = P_y - Aux_y - OM_y$$
两式相加，合同结算项 $P_y$ 正负抵消：
$$\text{OwnerNet}_y + \text{InvOpCF}_y = S_{\text{bill},y} - Aux_y - OM_y \quad \blacksquare$$
由于右端不含任何合同参数 $(\alpha_{\text{disc}}, \beta_{\text{inv}}, R)$，对 $y=1,\dots,N_{\text{op}}$ 求和并加上各自期初投入与残值归属：
$$\sum_{y=1}^{N_{\text{op}}}\text{OwnerNet}_y + \text{OwnerCF}_0 + \sum_{y=1}^{N_{\text{op}}}\text{InvOpCF}_y + \text{InvCF}_0 = \underbrace{\sum_{y=1}^{N_{\text{op}}}(S_{\text{bill},y} - Aux_y - OM_y) - I_{\text{CAPEX}} + \text{Salvage}}_{\text{全项目税前经营净收益}}$$
这就是「蛋糕总量恒定，合同只改变切法与风险承担」的代数证明。固定租金模式下 $P_y = S_{\text{bill},y} - R_y$：当 $S_{\text{bill},y} < R_y$ 时 $P_y < 0$，物理含义是当年项目收益不够付业主固定租金，差额由投资方自有资金补足——代码不做 `max(0, P_y)` 截断，截断会直接破坏上述守恒恒等式！

**零投入业主 IRR 为何返回 `None`**：当业主期初额外投入 $C_{\text{own},0}=0$ 且各年净收益 $\text{OwnerNet}_y \ge 0$（且至少一年严格 $>0$）时，业主净现金流序列为 $(0, \ge 0, \dots, >0)$，全非负。对任意实数 $r > -1$，净现值函数
$$f(r) = \sum_{y=0}^{N} \frac{\text{OwnerNet}_y}{(1+r)^y} > 0$$
在定义域 $(-1, +\infty)$ 内**严格为正、永不为零**，故不存在任何有限 IRR（若按数值二分硬解会被推向 $r \to +\infty$ 发散点）。因此按财务经济学严格定义返回 `None`，网页与报告展示为「—（零投入纯收益）」，同时正常计算业主净收益现值 $NPV = \sum_y \text{OwnerNet}_y/(1+r_{\text{disc}})^y > 0$。业主侧指标为**税前净收益口径**，若接入贷款杠杆则使用 `compute_emc_investor_financing` 对投资方现金流单独计算税后杠杆指标。

### 10.3 增值税留抵滚动抵扣与现金-权责恒等式证明（`tax_vat.py`）

**固定资产与进项拆分**：含税投资 $I_{\text{incl}}$ 拆为不含税设备原值 $I_{\text{ex}} = I_{\text{incl}}/(1+r_{\text{eq}})$ 和期初留抵 $L_0 = I_{\text{incl}} - I_{\text{ex}}$（$r_{\text{eq}}=0.13$ 时 $L_0/I_{\text{incl}} = 0.13/1.13 \approx 11.5044\%$，105 万元对应 $L_0 = 120{,}796.46$ 元）。折旧基数用 $I_{\text{ex}}$（不含可抵扣进项税），残值回收按不含税原值乘残值率估算（主引擎默认残值率为 `FinancialParams` 原值，折现与现金流尾年保持不变）。

**留抵递推核心关系式**：设第 $t$ 年含税额为 $R^{\text{incl}}_t$（电度收益）与 $C^{\text{incl}}_t$（充电成本 + 运维支出等），按 `总额法` 分解时不含税收入与不含税成本分别满足
$$R^{\text{incl}}_t - R^{\text{ex}}_t = O_t\;(\text{销项税额}), \qquad C^{\text{incl}}_t - C^{\text{ex}}_t = I_t\;(\text{当期进项税额})$$
留抵池状态转移方程（年初余额 $L_{t-1}$，年末余额 $L_t$，实缴增值税 $V_t = \text{VAT}^{\text{paid}}_t$）：
$$L_t = \max\big(0,\; L_{t-1} + I_t - O_t\big), \qquad V_t = \max\big(0,\; O_t - (L_{t-1} + I_t)\big)$$
将两式相加消去 $\max$ 算子（对任意实数 $x$，$\max(0,x) + \max(0,-x) = |x|$，而 $\max(0,x) - \max(0,-x) = x$ 恒成立！令 $x = O_t - L_{t-1} - I_t$）：
$$L_t - V_t = (L_{t-1} + I_t - O_t)$$
移项即得**逐年增值税资金占用恒等式**：
$$O_t - I_t - V_t = L_{t-1} - L_t \quad \blacksquare$$
注意这个等式对**任何非负 $O_t, I_t$ 以及任意留抵余额 $L_{t-1}$ 都精确成立，没有近似**！

由此推导「含税现金收付法」与「不含税权责法」的精确桥接（符号与源码第 201–290 行一一对应）：

- 含税结算总收入 $R^{\text{incl}}_t = (\text{放电总收入} + \text{SOC 结算} + \text{需量节省}) \cdot s$、含税充电成本 $C^{\text{incl}}_t = \text{充电成本} \cdot s$（$s$ 为主配置 `financial.revenue_share`），代码强制自检 $R^{\text{incl}}_t - C^{\text{incl}}_t = \text{owner\_arbitrage}_t$（容差 $<10^{-6}$ 元）。
- 拆分规则：含税总收入按电力税率 $r_{\text{电}}$ 拆为 $R^{\text{ex}}_t = R^{\text{incl}}_t/(1+r_{\text{电}})$ 与销项税 $O_t = R^{\text{incl}}_t - R^{\text{ex}}_t$；含税充电支出拆为 $C^{\text{ex}}_t$ 与购电进项 $I_{\text{充},t}$；辅助电费 $Aux_t$ 同样按 $r_{\text{电}}$ 拆为 $Aux^{\text{ex}}_t$ 与 $I_{\text{辅},t}$；运维 $OM_t$ 当 `om_cost_is_vat_inclusive=True`（默认）时按运维税率 $r_{\text{运}}=6\%$ 拆为 $OM^{\text{ex}}_t$ 与 $I_{\text{运},t}$（设为 `False` 时 $OM^{\text{ex}}_t=OM_t$、$I_{\text{运},t}=0$，下述恒等式依然成立）。记当期进项合计 $I_t = I_{\text{充},t} + I_{\text{辅},t} + I_{\text{运},t}$。
- 引擎口径含税税前经营现金流为 $CF^{\text{经营,含税}}_t = \text{owner\_arbitrage}_t - Aux_t - OM_t$。把 $\text{owner\_arbitrage}_t = (R^{\text{ex}}_t - C^{\text{ex}}_t) + (O_t - I_{\text{充},t})$ 以及 $Aux_t = Aux^{\text{ex}}_t + I_{\text{辅},t}$、$OM_t = OM^{\text{ex}}_t + I_{\text{运},t}$ 代入，含税经营现金流**减去实缴增值税 $V_t$**后为：

$$\begin{aligned}
CF^{\text{税后VAT前现金流}}_t &= (R^{\text{ex}}_t - C^{\text{ex}}_t - Aux^{\text{ex}}_t - OM^{\text{ex}}_t) + (O_t - I_t - V_t) \\
&= (R^{\text{ex}}_t - C^{\text{ex}}_t - Aux^{\text{ex}}_t - OM^{\text{ex}}_t) + (L_{t-1} - L_t^{\text{after}}),
\end{aligned}$$

其中最后一步用到了上一节证得的留抵核心恒等式 $O_t - I_t - V_t = L_{t-1} - L_t^{\text{after}}$（$L_t^{\text{after}}$ 为经营抵扣后、退税前的留抵余额）。

再把附加税费、企业所得税 $T_t$、期末残值 $\text{Salv}_t$ 与（若开启 `refund_ending_credit` 时最后一年的留抵现金退回 $\text{Refund}_t$）纳入，并利用 $L_t = L_t^{\text{after}} - \text{Refund}_t \;\Longrightarrow\; -L_t^{\text{after}} + \text{Refund}_t = -L_t$，就得到模块逐年自检（源码第 288 行 `cf_u_rhs`）的**严格现金-权责勾稽恒等式**：

$$\underbrace{(R^{\text{incl}}_t - C^{\text{incl}}_t - Aux_t - OM_t) - V_t - \text{附加}_t - T_t + \text{Salv}_t + \text{Refund}_t}_{\text{实际银行账户全投资税后含 VAT 净现金流 } CF^{U}_t} = \underbrace{(R^{\text{ex}}_t - C^{\text{ex}}_t - Aux^{\text{ex}}_t - OM^{\text{ex}}_t - \text{附加}_t - T_t) + \text{Salv}_t + (L_{t-1} - L_t)}_{\text{不含税权责净收益现金化 } + \text{ 留抵池释放/占用}} \quad \blacksquare$$

该等式对**任意年份、任意宽限期、任意退税率开关**都精确成立，24 组参数组合实测最大残差仅 `4.66e-10` 元（纯浮点舍入量级）。

**为什么启用 VAT 后 NPV 会下降**：第 0 年企业的现金支出是含税总投资 $I_{\text{incl}} = I_{\text{ex}} + L_0$（多付出 $L_0=12.08$ 万元给供应商）；全周期把上式按年求和时，左端 $t=0$ 期初投入为 $-I_{\text{incl}}$，右端 telescoping 项 $\sum_t (L_{t-1}-L_t) = L_0 - L_N$ 恰好把 $t=0$ 多付的 $L_0$ 在总账上加回（若末年不退税则 $L_N$ 留在账上未变现，右端减去 $L_N$ 真实反映未回收税款债权）。两相抵消后的差额体现在**时间分布**上：$L_0$ 的抵回依赖于未来各年 $O_t - I_t$ 的累积，前 3 年抵留抵、第 4 年起才实缴 VAT，导致前几年留存给股东的现金变少——货币折现后，资本金 NPV 从 87.53 万元降至 75.66 万元（全投资税后 IRR 22.41%→20.91%）。这 11.87 万元差额就是「留抵资金占用时间成本 + 附加税费」的真实净现值效应，已在测试中用现金流手算复核。

**宽限期重摊本金恒等式**：设贷款本金 $L$，年利率 $i$，总期限 $N_d$，宽限期 $g$。前 $g$ 年不还本金，第 $g$ 年末剩余本金仍为 $L$；第 $g+1$ 年起剩余 $N_{\text{amort}} = N_d - g$ 期，等额本息年金 $A = L \cdot i / (1 - (1+i)^{-N_{\text{amort}}})$。等额本金每期还本 $P_{\text{prin}} = L / N_{\text{amort}}$。两种还款法均满足 $\sum_{t=1}^{N_d} \text{还本}_t = L$（最后一期若因浮点累计差产生尾差，强制取 `min(期初余额, 当期应还)` 结清归零）。**为什么宽限期拉长资本金 IRR 反而降低 DSCR**：宽限期把第 1–$g$ 年的大额本金流出推迟到 $g+1\dots N_d$ 年，由于货币时间价值（折现率 $r$ 作用于 $(1+r)^{-t}$），延期现金流出提高了现值口径的资本金 IRR；但进入非宽限期后，每年要偿还的本金从 $L/N_d$ 提高到 $L/(N_d-g)$，年度偿债支出 $DS_t = \text{还本}_t + \text{利息}_t$ 上升，在银行考核指标 $DSCR_t = CFADS_t / DS_t$ 的分母变大时，最小 DSCR 被显著压缩（实测从 1.95 降至 1.53）。厘清这一点即可区分「股东收益指标」与「银行偿债安全指标」的冲突。

### 10.4 LHS 分层覆盖与 SRC/Spearman 解耦机制（`uncertainty.py`）

**分层抽样性质**：对第 $j$ 个因子的分位抽样 $u_{i,j} = (\pi_j(i) - 1 + v_{i,j})/N$，第 $k$ 层区间 $[\frac{k-1}{N}, \frac{k}{N})$ 内恰好落入且仅落入一个样本（因为 $\pi_j$ 是 $\{1,\dots,N\}$ 的双射排列）。映射到区间 $[x^{\min}_j, x^{\max}_j]$ 后，每个等宽子区间 $I_{j,k} = [x^{\min}_j + \frac{k-1}{N}(x^{\max}_j-x^{\min}_j),\; x^{\min}_j + \frac{k}{N}(x^{\max}_j-x^{\min}_j)]$ 内**严格各有一个样本**（单测直接断言每箱计数等于 1，无需像纯 Monte Carlo 那样祈祷不聚堆）。

**标准回归系数（SRC）与单变量秩相关的差异**：设标准化矩阵 $\tilde X \in \mathbb{R}^{N\times 4}$（每列均值 0、标准差 1）与目标向量 $\tilde Y \in \mathbb{R}^N$，最小二乘解为
$$\widehat{\text{SRC}} = (\tilde X^\top \tilde X)^{-1} \tilde X^\top \tilde Y, \qquad R^2 = 1 - \frac{\|\tilde Y - \tilde X\,\widehat{\text{SRC}}\|_2^2}{\|\tilde Y\|_2^2}$$
单变量 Spearman 相关系数 $\rho_j$ 等价于把其他因子变化也混进 $X_j$ 的边缘效应。若抽样规模小、某两因子排序碰巧同向，Spearman 符号可能被偶然协变带偏（实测造价系数对 NPV 的 Spearman 为 $+0.0913$，但控制价差、循环预算、折现率后的多元回归系数 SRC 为 $-0.1879$，恢复「成本越贵 NPV 越低」的正确物理方向）。

**IRR 对折现率数学不变量**：全投资税前 IRR $r^\star$ 定义为 $\sum_{t=0}^{T} CF_t(r_{\text{物理}}, r_{\text{循环}}) / (1+r^\star)^t = 0$ 的根。方程右端的分子不含评价折现率 $r_{\text{disc}}$（现金流本身不产生利息资本化，NPV 用外部资金成本折算，IRR 是项目内生回报率）。因此仅改变 $r_{\text{disc}}$ 的样本，只要价差、循环预算、造价三者相同，其现金流序列与 IRR 完全相同（实测仅扰动折现率时样本 IRR 与基准差 `< 10^{-12}`）。但 DSCR 也不受折现率影响（DSCR 分子 CFADS、分母本息均只与贷款合同利率有关），而 **NPV 强烈依赖折现率**——验证模型输出的指标指标间正交关系是否符合金融第一性原理，是极好的单元测试不变量。

### 10.5 月度基数展开等价性与快照重放确定性（`market_calendar.py`）

设官方政策第 $m$ 月某时段类型为 $s\in\{\text{尖, 峰, 平, 谷, 深谷}\}$ 的浮动系数为 $k_s$。原生静态 `build_price_series(policy, B, C)` 对所有属于该时段的半小时槽 $t$ 赋价 $p^{\text{static}}_t = \text{round}(B \cdot k_s + C, 6)$。`market_calendar` 逐月展开函数 `monthly_float_price_series(policy_key, B_list, C_list)` 赋价 $p^{\text{monthly}}_t = \text{round}(B_{m(t)} \cdot k_{s(t)} + C_{m(t)}, 6)$。当 $B_{m}\equiv B, C_{m}\equiv C$ 时，对任意 $t$ 有 $B_{m(t)}=B$ 且 $C_{m(t)}=C$，两者计算的是**同一个双精度浮点表达式的 `round(..., 6)` 结果**，IEEE-754 运算确定性保证逐位相等（17,520 槽最大绝对差实测 `0.0`，单测断言 `== 0.0`）。

节假日覆盖采用**稀疏字典 `overrides = {(timestamp_index): (override_price, period_label)}` 覆盖层**：仅对计划器确认要覆盖的日期×时段槽位执行映射替换；未命中覆盖层的时间戳走原规则查询——因此：
1. 浙江被跳过的非前三天日期，在覆盖字典里根本没有条目，其电价、时段类型与原生静态展开结果逐点相等（实测第 4 天同时段与原工作日/周末价完全一致）；
2. 同一日期不允许出现在两个覆盖批次里（若用户输入跨假期组重复日期，字典键冲突在建表阶段即抛 `ValueError`，不静默覆盖）；
3. 计划停产通过直接缩放企业负荷数组 $L^{\text{sd}}_t = \eta_{\text{sd}} L_t \cdot \mathbb{1}_{\text{停产}}(t)$ 实现，缩放后的负荷数组直接进入原生防逆流与关口净功率 LP 求解，约束 `充电功率 ≤ 关口负荷`（负荷侧自用充电）与 `放电功率 ≤ 负荷` 在停产日自动收紧，物理逻辑无需重写。

每次测算把输入参数（政策 key、$B_m, C_m$、覆盖区间、跳过清单、停产日期与系数、电池/财务配置）规范序列化为 JSON（键排序 `sort_keys=True`，消除字典插入顺序差异）后计算 SHA-256 十六进制摘要作为 `input_fingerprint`；重放函数 `replay_market_calendar_simulation(snapshot, base_config)` 仅从快照数据重建并调用同一 `run_monthly_policy_calendar_simulation` 核心实现，输出与首次测算全指标一致（30 项指标差 `0.0`，CLI `verify` 对日历快照目录直接执行此重放比对，不依赖静态 `config.json`——因为静态 `TariffRule` 表无法同时表示逐月不同 $B_m$ 和特定日期覆盖，强行写进 `config.json` 再 verify 会造出假的不一致！）。


---

## 11. v0.5.0 前沿模块数学定理与形式化证明

本节对 v0.5 五个模块最关键的正确性命题给出严格证明，保证技术复核与独立复算时有据可查（代码位置均在 `src/bess_arbitrage/` 对应文件内）。

### 11.1 现货三层结算账户代数恒等式（对账残差严格为 0）

**定理 1**：对任意日前中标序列 $(c^{\text{DA}}_t, d^{\text{DA}}_t)$、实际执行序列 $(c_t, d_t)$、日前价 $P^{\text{DA}}_t$、实时价 $P^{\text{RT}}_t$、中长期电量 $e^{\text{LT}}_t$ 与固定价格 $P^{\text{LT}}$ 及充电附加费 $f$，下列两个账户表达在实数域严格相等：

$$R_{\text{DA}} + R_{\text{dev}} + R_{\text{LT}} \;=\; \sum_t \Big[(q_t - q^{\text{DA}}_t) P^{\text{RT}}_t + (q^{\text{DA}}_t - e^{\text{LT}}_t) P^{\text{DA}}_t + e^{\text{LT}}_t P^{\text{LT}}\Big] - f \sum_t c_t$$

其中 $q_t = d_t - c_t$，$q^{\text{DA}}_t = d^{\text{DA}}_t - c^{\text{DA}}_t$。

**证明**：把 $R_{\text{DA}}$、$R_{\text{dev}}$、$R_{\text{LT}}$ 展开并按价格类型 $P^{\text{RT}}_t, P^{\text{DA}}_t$ 与常数 $f$ 合并同类项。
1. 含 $P^{\text{RT}}_t$ 的项：$(d_t - d^{\text{DA}}_t) P^{\text{RT}}_t - (c_t - c^{\text{DA}}_t) P^{\text{RT}}_t = (q_t - q^{\text{DA}}_t) P^{\text{RT}}_t$。
2. 含 $P^{\text{DA}}_t$ 的项：$d^{\text{DA}}_t P^{\text{DA}}_t - c^{\text{DA}}_t P^{\text{DA}}_t - e^{\text{LT}}_t P^{\text{DA}}_t = (q^{\text{DA}}_t - e^{\text{LT}}_t) P^{\text{DA}}_t$。
3. 中长期固定价收入项：$R_{\text{LT}} = \sum_t e^{\text{LT}}_t P^{\text{LT}} - \sum_t e^{\text{LT}}_t P^{\text{DA}}_t$，其中 $-\sum e^{\text{LT}}_t P^{\text{DA}}_t$ 已并入第 2 步，剩余 $+\sum e^{\text{LT}}_t P^{\text{LT}}$。
4. 充电附加费项：$-f \sum_t c^{\text{DA}}_t - f \sum_t (c_t - c^{\text{DA}}_t) = -f \sum_t c^{\text{DA}}_t - f \sum_t c_t + f \sum_t c^{\text{DA}}_t = -f \sum_t c_t$（$\sum c^{\text{DA}}_t$ 精确抵消！）。
四项相加即为右侧表达式。∎

代码在 `_settle_one_strategy` 中同时独立计算左侧与右侧，返回 `identity_residual_yuan = |r_before_pen - r_equiv|`，实测默认算例残差在 $10^{-13}$ 元量级（纯 IEEE 754 浮点求和顺序差）。

**中长期差价的物理含义**：当 `lt_contract_ratio > 0` 时，合约电量 $e^{\text{LT}}_t$ 不论实际物理放电多少都按 $P^{\text{LT}}$ 锁定差价（CfD），现货侧只暴露纯现货敞口 $(q_t - e^{\text{LT}}_t)$：若中长期合约价 $P^{\text{LT}}$ 高于日前均价 $P^{\text{DA}}$，$R_{\text{LT}} > 0$ 形成正向套保收益。

### 11.2 为什么纯 LP + 微正则不能数学保证非理想效率电池“不同时充放”？（构造性反例）

**定理 2（微正则失效的构造性证明）**：记交流侧时段充电电量为 $c_t$、放电电量为 $d_t$，单边效率 $\eta_c, \eta_d$，往返效率 $\text{RTE} = \eta_c \eta_d < 1$。内部直流储电量平衡为 $e_t = e_{t-1} + \eta_c c_t - d_t / \eta_d$。设在某个原可行方案 $(c, d)$ 上叠加一对**同时充放对倒增量** $(\Delta c, \Delta d)$（$\Delta c, \Delta d > 0$）：
1. **SOC 不变条件**：要使内部储电净增量为 0，只需令 $\eta_c \Delta c - \Delta d / \eta_d = 0$，即

$$\Delta c = \frac{\Delta d}{\eta_c \eta_d} = \frac{\Delta d}{\text{RTE}} > \Delta d$$

   （本算例 $\text{RTE}=0.88$，故 $\Delta d = 106.09$ kWh 同时放电对应 $\Delta c = 106.09 / 0.88 \approx 120.56$ kWh 的额外充电配对）。
2. **电量守恒表象下的账面后果**：尽管内部 SOC 一毫米都没多存（刚好卡在 $e_{\max}$ 硬上限上、不会触发 SOC 越界），但从电网侧计量看，**总充电量表显多走了 $\Delta c = \Delta d/\text{RTE}$**，**净购电量 $c_t - d_t$ 净增加了 $\Delta c - \Delta d = \Delta d(\frac{1}{\text{RTE}} - 1) > 0$**——这多出来的 $\Delta d(\frac{1}{\text{RTE}} - 1)$（本例约 `14.47` kWh）交流电量被模型在电芯内部直接烧成热量扔掉了！
3. **为什么 LP 愿意烧这 14.47 kWh 热量**：现货偏差考核罚款计算的是净出力偏差 $|q_t - q^{\text{DA}}_t|$（$q_t = d_t - c_t$）。当电池满充又必须向电网多吸收净充电功率（或需要把净出力 $q_t$ 往日前计划方向移动但物理容量已被塞满）时，只要“每调整 1 kWh 净出力 $\Delta q$ 能规避的考核罚款/价差损失”折算到每单位对倒电量上的收益大于微正则成本 $\pi_{\text{anti}}(\Delta c + \Delta d) = \pi_{\text{anti}} \Delta d (1 + 1/\text{RTE})$，LP 的最优解就会主动选择 $\Delta c > 0, \Delta d > 0$！
   更本质地说：偏差考核在免考带宽内罚款斜率为 0、出带宽后斜率恒定为 $-\pi_{\text{pen}}$（分段线性凸函数），**这个带宽外固定的罚款斜率与充放电效率、SOC 上界耦合后，打破了“同一时段同价充放必亏”的原始对偶条件**——模型正是利用热损耗这个“免费泄压阀”，在不碰 SOC 红线的前提下换取净购电/净出力额度。

因此，**“目标函数加微小罚系数即可在任意参数下保证原始解不同时充放”在数学上是一个假命题**（它只在 $\eta=1$ 无热损耗或 $\pi_{\text{anti}}$ 大于一切可能的边际净收益上界时才成立）。要无条件保证物理互斥，必须把可行域收紧为非凸并集的凸包离散化：引入 0-1 整数变量 $u_t \in \{0,1\}$ 满足 $c_t \le P_{\text{slot}} u_t$ 与 $d_t \le P_{\text{slot}}(1 - u_t)$。证明：若 $c_t > 0$，则 $u_t \ge c_t / P_{\text{slot}} > 0$，而 $u_t$ 只能取 0 或 1，故必有 $u_t = 1$，代入第二式得 $d_t \le P_{\text{slot}}(1-1) = 0$，结合非负约束得 $d_t = 0$。同理若 $d_t > 0$ 则 $c_t = 0$。∎

**为什么主引擎基础分时电价 LP（`dispatch.py`）未改 MILP 而现货模块改 MILP？**
主引擎的 LP 结算结构满足更严格的线性对偶条件：单时段自用放电替代购电的价格 $P_t$ 与充电成本 $P_t$ 同号同源（除极小数值防抖 `1e-6` 外），往返效率 $\eta_c \eta_d < 1$ 意味着“充 1 度再放出来卖给自己”必然净亏钱（亏损 $P_t(\eta^2_{\text{往返}} - 1)$），且主引擎测试 `test_lp_export_invariants.py` 在负电价场景下显式断言原始解无同时充放并通过；而现货模块额外叠加了**与物理电量非线性耦合的偏差考核罚款账户**（免考带宽 $\beta |q^{\text{DA}}_t|$ 制造了一个零点不可微的“免费缓冲走廊”——在走廊内部偏差罚款斜率为 0！）以及末端储电估值 $\lambda_{\text{term}}$，走廊内的边际偏差激励可以独立为正而不被现货价差覆盖，从而打破了“同价自对冲必亏”的对偶平衡。**这是理解“什么时候 LP 微正则够用、什么时候必须上 MILP”最本质的判据。**

### 11.3 收益叠加在非强制参与下的纯套利支配定理

**定理 3**：当 `fixed_dr_days = ()`（不强制任何日期参与 DR）且物理可行域（SOC 上下限、充放功率、日循环预算、防逆流约束等）在 `max_dr_days=0` 的纯套利基线与 `max_dr_days = M` 的叠加模型中完全一致时，必有叠加最优净收益 $V_{\text{stack}} \ge V_{\text{base}}$。

**证明**：考察叠加 MILP 的混合整数可行域 $\mathcal{F}_{\text{stack}}$。将第 2 组 0-1 变量固定为 $u_1 = \dots = u_D = 0$（所有日期均不中标/不参与 DR）构成的子集记为 $\mathcal{F}_{u=0}$。
1. 当 $u_d = 0$ 时，DR 响应电量下界约束为 $\sum_{t \in \mathcal{W}} d^{\text{DR}}_{d,t} \ge \eta_{\min} P_{\text{commit}} T_{\text{DR}} u_d = 0$，结合非负上界 $0 \le d^{\text{DR}}_{d,t} \le P_{\text{commit}} u_d = 0$ 立即推出所有 DR 响应变量 $d^{\text{DR}}_{d,t} = 0$；DR 中标天数约束 $\sum u_d = 0 \le M$ 自动满足；DR 前 SOC 预留约束若写为对中标日生效的条件约束（以 $u_d$ 为右端系数或 Big-M 激活），在 $u_d=0$ 时松弛为原物理约束（代码内已单测验证纯套利基线所有逐时解代入 $u=0$ 后满足全部约束）。
2. 因此 $\mathcal{F}_{u=0}$ 非空且与纯套利可行域 $\mathcal{F}_{\text{base}}$ 同构，目标函数中所有含 $d^{\text{DR}}$ 或 $u_d$ 的项在 $d^{\text{DR}}=0, u=0$ 时全部归零，目标函数退化为纯套利目标函数。
3. 全局最大化满足 $V_{\text{stack}} = \max_{\mathcal{F}_{\text{stack}}} \Pi \ge \max_{\mathcal{F}_{u=0}} \Pi = \max_{\mathcal{F}_{\text{base}}} \Pi = V_{\text{base}}$（大集合上的最大值不小于其子集上的最大值）。∎

**附注（为什么 $V(s)$ 关于补贴 $s$ 单调不减，且可以二分）**：
对任意两个补贴单价 $s_1 \le s_2$，最优调度在 $s_1$ 下的净收益记为 $V(s_1)$。当补贴升高到 $s_2$ 时，把 $s_1$ 下的最优决策原封不动拿过来作为 $s_2$ 的一个可行解，其净收益变为 $V(s_1) + (s_2 - s_1) \sum d^{\text{DR}} \ge V(s_1)$（因 DR 电量非负）。故全局最优 $V(s_2)$ 不小于该可行解的目标值，即 $V(s_2) \ge V(s_1)$——**$V(s)$ 对 $s$ 单调不减（但非严格凹、含阶梯跳跃）**，单调性保证了二分搜索收敛到唯一的最小 $s$ 使 $V(s) - V_{\text{base}} \ge \Delta_{\text{target}}$（单调不减有界函数的广义反函数存在性）。

### 11.4 DSCR 偿债塑形单遍 O(T) 精确性归纳证明

**定理 4**：在给定初始本金 $L_0$ 与参数 $(r, \text{term}, \text{DSCR}^*, g, \text{贷款期限}, \dots)$ 下，沿年份 $t = 1, \dots, T$ 按 `b_start`（期初余额）→ `interest` → 原生 `_LossCarryforwardPool.settle` 结税 → `CFADS` → `principal_pay` → `b_end` 顺序单遍计算，所得每一年的所得税 `tax_l,t`、利息 `interest_t` 与本息 `DS_t` 与把最终还款序列一次性交给原生 `compute_financing_report` 计算的结果完全一致（浮点精度内，实测全列最大差 `native_parity_max_diff` 为 `0.0` 或 $\sim 10^{-10}$ 元）。

**证明（数学归纳法）**：
记 $S_{t-1}$ 为第 $t$ 年初的完整状态（期初贷款本金 $B_{t-1}$、杠杆亏损结转池 `pool_levered` 在 $t-1$ 年末的状态、累计折旧 `cum_dep`）。
- **基础步（$t=1$）**：$B_0 = L_0$、初始亏损池为空、累计折旧为 0，均只取决于模型外生参数，状态已知且确定。
- **归纳步**：假设第 $t$ 年初状态 $S_{t-1}$ 与原生模块第 $t$ 年初状态完全一致。考察第 $t$ 年内各量的依赖 DAG：
  - 运营毛现金流 $\text{cf}_{\text{op},t}$ 与 EBIT 中的折旧 $\text{Dep}_t$：由物理仿真结果与固定资产原值/残值/折旧年限决定（末年补提规则只依赖年份序号 `seq` 与累计折旧，**均不依赖还款计划**）。
  - 利息 $I_t = r \cdot B_{t-1}$：只依赖 $S_{t-1}$ 中的 $B_{t-1}$。
  - 应纳税所得额 $\text{taxable}_{l,t} = \text{EBIT}_t - I_t$：只依赖 $\text{EBIT}_t$ 与 $I_t$，**不含当年还本 $P_t$**。
  - 调用原生 `pool_levered.settle(taxable_l, t, eff_rate)`：传入参数仅为当期应纳税所得额、年份序号（决定三免三减半税率）与年初亏损池状态——三者在原生模块中同样完全不读取当年的还本安排。因此输出的 `tax_l,t` 与新亏损池状态 `pool_l_end` 与原生模块一致。
  - $\text{CFADS}_t = \text{cf}_{\text{op},t} - \text{tax}_{l,t}$ 随之唯一确定；按计划规则计算 $P_t$（等额本息常数年金扣息、等额本金固定 `L0/n_term`、塑形 `min(B_{t-1}, max(0, CFADS_t/DSCR* - I_t))`）与期末本金 $B_t = \max(0, B_{t-1} - P_t)$，得到下一期初状态 $S_t$ 的所有分量，且折旧累计 `cum_dep` 也只依赖年份序号与固定年折旧额，与还款计划无关。
由归纳原理，对所有 $t = 1, \dots, T$ 全部年份状态与现金流逐项一致。单遍循环共 $T$ 步，每步集合运算为常数时间（亏损池长度以年限 $L$ 为界），时间复杂度严格为 $O(T)$，无需任何外层不动点迭代。∎

**为什么可以二分求 $L_{\max}$（单调性来源）**：在其他参数固定时，给定还款机制下初始本金 $L$ 越大，期初及后续各年的还本付息负担 $DS_t(L)$ 随 $L$ 不减（利息与本金同比例放大；即便亏损池存在使税率非线性的局部折点，还本预算对应的可承载本金上限仍按单调性外沿搜索），满足全部 DSCR/ICR 及期末余额约束的可行本金集合为区间 $[0, L_{\max}]$。代码固定执行 50 次二分，区间相对精度达 $2^{-50} \approx 8.9 \times 10^{-16}$（远低于 1 元精度）。

### 11.5 增容 NPV 关于报价 $c_{\text{aug}}$ 的仿射闭式定理

**定理 5**：固定增容物理方案 $(b, k)$、配置 $f$ 及开关 `charge_om_on_aug, salvage_aug_at_end`，则全周期税前 NPV 函数 $c_{\text{aug}} \mapsto \text{NPV}(c_{\text{aug}})$ 为严格仿射函数：

$$\text{NPV}(c_{\text{aug}}) = \text{NPV}(0) + m \cdot c_{\text{aug}}$$

且 $c_{\text{aug}}^* = \frac{\text{NPV}_{\text{base}} - \text{NPV}(0)}{m}$（当 $m < 0$ 且结果有限时，截断至 $[0, +\infty)$）精确满足 $\text{NPV}(c_{\text{aug}}^*) = \text{NPV}_{\text{base}}$（未截断情形下）。

**证明**：物理层 `effective_capacity_curve` 与逐年 LP 调度的输入只包含容量 $E_{\text{avail}}(y)$、铭牌 $E_{\text{inst}}(y)$、功率 $P_{\text{rated}}$ 与电价，**完全不读取 `unit_cost_aug_yuan_per_wh`**。因此候选 $(b, k)$ 确定后，各运行年物理毛收益与原生净现金流序列 $\text{cf}_{\text{op},y}$ 是常数，不随 $c_{\text{aug}}$ 改变。
在财务叠加层 `_evaluate_aug_financials` 中，增容投资 $I_{\text{aug}} = A \cdot c_{\text{aug}}$（$A = 1000 E_0 b$ 为常数），其引起的额外现金流仅有三处且全部与 $c_{\text{aug}}$ 成线性正比：
1. 时点 $t = k - 1$：$-\Delta CF = A c_{\text{aug}}$（流出）；
2. 年份 $y \ge k$：额外运维 $-\Delta CF_y = A c_{\text{aug}} \cdot r_{\text{OM}}(1+g_{\text{OM}})^{y-1}\text{frac}_y$；
3. 最后一年残值回收：$+\Delta CF_{\text{end}} = A c_{\text{aug}} \cdot r_{\text{res}}$。
而折现因子 $(1+r_d)^{-t}$ 与 $c_{\text{aug}}$ 无关，因此 $\text{NPV}(c_{\text{aug}}) = \text{NPV}(0) - c_{\text{aug}} \sum_{\tau} \frac{w_\tau}{(1+r_d)^{t_\tau}} = \text{NPV}(0) + m c_{\text{aug}}$，其中 $m = -A \left[\frac{1}{(1+r_d)^{k-1}} + \sum_{y \ge k} \frac{r_{\text{OM}}(1+g_{\text{OM}})^{y-1}\text{frac}_y}{(1+r_d)^{t_y}} - \frac{r_{\text{res}}}{(1+r_d)^{t_{\text{end}}}}\right]$（源码用单位斜率现金流数组直接调原生 `npv` 计算 $m$，避免手写求和与浮点时序 `time_years` 不一致）。
将 $c_{\text{aug}} = c_{\text{aug}}^*$ 代入 $\text{NPV}(0) + m c_{\text{aug}}^* = \text{NPV}(0) + m \frac{\text{NPV}_{\text{base}} - \text{NPV}(0)}{m} = \text{NPV}_{\text{base}}$。实测回代误差 $| \text{NPV}(c_{\text{aug}}^*) - \text{NPV}_{\text{base}} | \sim 10^{-10}$ 元（浮点精度极限）。∎

### 11.6 Copula 秩重排边际多重集不变定理与预设矩阵正定性

**定理 6（边际严格不变）**：设给定 $N$ 个样本数与四因子上下界 $[l_j, h_j]$，对任意通过正定性校验的相关矩阵 $R$ 与任意共享冲击矩阵 $E \in \mathbb{R}^{N \times 4}$（无并列秩，`mergesort` 保证即使有并列也按索引稳定定序），`sample_copula_factors` 输出的第 $j$ 个因子列样本多重集满足

$$\{X_{1j}, X_{2j}, \dots, X_{Nj}\} = \left\{ l_j + (h_j - l_j)\frac{i + 0.5}{N} \;\middle|\; i = 0, 1, \dots, N-1 \right\}$$

且该集合**不依赖于 $R$ 与 $E$ 的具体取值**（从而任何两组方案之间的因子边际分位数、均值、方差、KS 距离全部严格相等，差值为 0）。

**证明**：`sample_copula_factors` 先计算 $Z_{\text{corr}} = E \cdot \text{chol}(R)^\top$。对固定的第 $j$ 列，令 `order` 为 `np.argsort(z_corr[:, j], kind="mergesort")` 的返回置换数组。代码执行 `u_mat[order, j] = u_sorted`，其中 `u_sorted` 是按严格递增顺序排列的数组 $\{u_{(0)}, \dots, u_{(N-1)}\}$（两两严格不同，因 $(i+0.5)/N$ 对 $i$ 严格递增）。
NumPy 的高级索引赋值语义 `u_mat[order, j] = u_sorted` 表示：对位置 $k = 0, \dots, N-1$，把第 `order[k]` 行的元素赋值为 `u_sorted[k]`。由于 `order` 是 $\{0, \dots, N-1\}$ 的一个双射（排列），随着 $k$ 遍历 $0 \dots N-1$，行下标 `order[k]` 恰好不重不漏地遍历所有行一次，每次写入互不相同的值 `u_sorted[k]`。故第 $j$ 列全体元素的集合（计重数的完全多重集）就是 $\{u_{(k)}\}_{k=0}^{N-1}$。
最后线性映射 $u \mapsto l_j + (h_j - l_j) u$（因 $h_j > l_j$ 为严格单调单射）把该多重集一一映射为 $\{l_j + (h_j-l_j)u_{(k)}\}_{k=0}^{N-1}$，映射结果只由 $l_j, h_j, N$ 决定，与 $Z_{\text{corr}}$ 的数值（即与 $R, E$）无关。∎

**推论（CRN 受控归因原理）**：由于方案 $A$（独立 $I_4$）与方案 $B$（相关 $R$）共享完全相同的冲击矩阵 $E$（CRN）以及完全相同的四因子边际样本值池，样本 $i$ 的四因子取值向量 $\mathbf{x}^{(A)}_i$ 与 $\mathbf{x}^{(B)}_i$ 之间的差异**仅来自四个坐标配对方式的变化**。在物理模拟 `run_physical_simulation` 中，每个样本物理结果只取决于 $(s_{\text{mult}, i}, c_{\text{mult}, i})$ 这一对坐标，而造价值 $u_{\text{mult}, i}$ 与折现率偏移 $d_{\text{shift}, i}$ 是在财务重算 `run_project_from_physical(phys, cfg_f)` 时分别独立缩放造价/附加投资与折现率。模块还去重了 $(s_{\text{mult}}, c_{\text{mult}})$ 的浮点键（按 `round(..., 12)` 去重，实际 LP 传入原始未舍入精确浮点值）并行计算，保证同一 $(s, c)$ 物理对在任意方案中复用同一份 `PhysicalRun` 结果（无跨方案数值漂移）。

**命题 7（`adverse_tail` 相关矩阵严格正定性）**：设 $a \in (-1, 1)^4$，$D = \operatorname{diag}(1 - a_i^2)$，则矩阵 $R = a a^\top + D$ 是对称正定矩阵（SPD），且主对角线元素恰为 1，非对角线元素为 $R_{ij} = a_i a_j$（$i \ne j$）。

**证明**：对任意非零向量 $x \in \mathbb{R}^4 \setminus \{0\}$，
$$x^\top R x = x^\top (a a^\top) x + x^\top D x = (a^\top x)^2 + \sum_{i=1}^{4} (1 - a_i^2) x_i^2.$$
因 $a a^\top$ 半正定，第一项 $(a^\top x)^2 \ge 0$；因 $a_i \in (-1,1)$ 有 $1 - a_i^2 > 0$，若 $x \ne 0$ 则至少存在一个坐标 $j$ 使 $x_j \ne 0$，对应项 $(1-a_j^2) x_j^2 > 0$ 且其余平方项非负，故总和严格大于 0。由对称矩阵正定的定义，$R \succ 0$。再由 $(aa^\top)_{ii} = a_i^2$ 得对角元 $a_i^2 + (1 - a_i^2) = 1$。∎

**高斯 Copula 的渐近尾部依赖提醒（诚实数学边界）**：对标准二元高斯 Copula（相关系数 $|\rho| < 1$），其上下尾部依赖系数
$$\lambda_U = \lim_{u \to 1^-} P(X_2 > F_2^{-1}(u) \mid X_1 > F_1^{-1}(u)) = 0, \qquad \lambda_L = 0$$
（Sibuya 经典定理）。因此高斯 Copula 实现的是“相关程度由 $R_{ij}$ 控制的联合偏离”，在**极端 0.01% 分位**上不会像 Student-t Copula（$\lambda_L = 2 t_{\nu+1}(-\sqrt{\frac{\nu+1}{1+\rho}(1-\rho)}) > 0$）那样具有尾部渐近相依性。在有限的 $\alpha = 5\%$、$N=96$（$k=5$）分位区间它仍然能清晰展示左尾共振放大（实测对比见 README `AUTO_COPULA_RISK`），关于“为什么不直接用 t-Copula 模拟金融危机级黑天鹅”，答案正是上述尾部依赖系数公式——我们诚实选择实现透明、参数少、CRN 分层精确可控的高斯 Copula 作为基础版，并把 t-Copula 列为后续可扩展方向。

**理论 Spearman 秩相关公式**：对于高斯 Copula（与边际分布无关），$\rho_S = \frac{6}{\pi} \arcsin\left(\frac{\rho}{2}\right)$（Kendall τ 则为 $\tau = \frac{2}{\pi}\arcsin(\rho)$）。代码用此公式生成理论值，并与经验 Spearman（样本秩的 Pearson 相关）对比评估 $N$ 样本的蒙特卡洛收敛误差。
---

## 12. v0.6.0 硬核计算模块数学定理与形式化证明

本章给出 v0.6.0 三个核心模块（`fast_ensemble.py`、`copula_t_tail.py`、`cvar_bidding.py`）的严格数学推导、恒等式证明与统计口径证明。所有数值结论均可由仓库单元测试或 `readme_tables.py` 自动表直接复算。

### 12.1 固定物理轨迹下电价与造价扰动的现金流线性缩放定理（`fast_ensemble.py`）

**前提与记号**：固定某配置基准情景下由 LP 求得的首年逐时充放电物理轨迹（`simulate_project` 的 `physical` 输出，满足 `load.enabled=False`，无需量电费项），其运行年限为 $K$（允许最后一年为非整数运行比例 $\text{frac}_K \in (0,1]$），第 $j$ 年的运行比例记为 $\text{frac}_j \in (0,1]$，初始总投资为 $\text{CAPEX}_0$（单位造价项 $I_u$ + 附加投资项 $I_a$）。

基准情景下 `evaluate_financials` 计算第 $j$ 年毛收益 $G^{\text{base}}_j$ 的构成为：
$$G^{\text{base}}_j = R^{\text{dis}}_j - C^{\text{ch}}_j + V^{\text{soc}}_j + S^{\text{dem}}_j$$
其中在 `load.enabled=False` 下需量节省 $S^{\text{dem}}_j \equiv 0$；放电收入 $R^{\text{dis}}_j$、充电电费 $C^{\text{ch}}_j$ 与期末 SOC 库存价值差额 $V^{\text{soc}}_j$ 均为**电价序列 $p_{j,t}$ 的一次齐次线性函数**。

对第 $s$ 个抽样情景，设其 8 个扰动因子为：
- 电价水平乘数 $\lambda_s$（`price_level_mult`）与电价年递增率 $g_s$（`tariff_escalation_rate`，基准为 $g_{\text{base}}$）；
- 初始投资乘数 $\mu_s$（`capex_mult`）、年运维费率 $o_s$ 与运维递增率 $e_s$；
- 折现率 $r_s$、末年残值率 $\rho^{\text{res}}_s$、业主收益分成比例 $\eta_s$（`revenue_share`）。

**年度缩放因子**：第 $j$ 年电价相对基准第 $j$ 年电价的比值为
$$\lambda_{s,j} = \lambda_s \cdot \left(\frac{1+g_s}{1+g_{\text{base}}}\right)^{j-1}, \qquad j = 1,\dots,K.$$

**定理 12.1（完整年毛收益与各项现金流的精确仿射缩放）**：若物理充放电轨迹不变且 `load.enabled=False`，则情景 $s$ 在第 $j$ 年的首年口径价差毛收益（折年前）满足
$$G^{\text{full}}_{s,j} = \lambda_{s,j} \cdot G^{\text{base,full}}_{j}.$$
进而，按照原版 `evaluate_financials` 的计算次序（先乘运行比例 $\text{frac}_j$，再乘业主分成比例 $\eta_s$，再扣减运维与辅助电费），当年业主税前净经营现金流为：
$$\mathrm{CF}^{\text{op}}_{s,j} = \underbrace{\bigl(\lambda_{s,j} G^{\text{full}}_{j} \cdot \text{frac}_j\bigr) \cdot \eta_s}_{\text{业主分成后经营毛收益}} \;-\; \underbrace{\lambda_{s,j} C^{\text{aux,base}}_{j} \cdot \text{frac}_j}_{\text{辅助用电成本}} \;-\; \underbrace{o_s \cdot (\mu_s \text{CAPEX}_0) \cdot (1+e_s)^{j-1} \cdot \text{frac}_j}_{\text{年运维费}}.$$

**证明要点**：辅助电费（用于把 SOC 维持在上下限带内或补充自放电的辅助功率用电，代码中按基准电量与电价线性计）同样正比于电价序列，故也乘 $\lambda_{s,j}$；而运维费定义在初始投资 $\mu_s \text{CAPEX}_0$ 的百分比费率 $o_s$ 上，**不随电价缩放**，只随 $\mu_s$ 与 $(1+e_s)^{j-1}$ 缩放。末年残值回收额加在最后一个运行时点现金流上：
$$\mathrm{RV}_{s} = \rho^{\text{res}}_s \cdot (\mu_s \text{CAPEX}_0).$$
把时点 $t_j = \sum_{k=1}^{j} \text{frac}_k$（非整数运行年时 $t_j$ 为非整数折现时点）代入净现值定义：
$$\mathrm{NPV}_s = -\mu_s \text{CAPEX}_0 + \sum_{j=1}^{K} \frac{\mathrm{CF}^{\text{net}}_{s,j}}{(1+r_s)^{t_j}}, \qquad \mathrm{CF}^{\text{net}}_{s,j} = \mathrm{CF}^{\text{op}}_{s,j} + \mathbb{1}[j=K]\,\mathrm{RV}_s.$$
以上各项全部是常数因子乘加与幂运算，对样本维 $N$ 完全向量化，与逐样本调用标量 `evaluate_financials` 数学严格等价（浮点差异仅在求和与幂运算的结合顺序，实测 24–100 样本最大绝对误差约 $10^{-9}$ 元，远低于 0.01 元对账门槛）。$\blacksquare$

> **反面警示（`frac` 漏乘 Bug 的数值代价）**：若在实现中误写为 `(G_full[j] * frac_j) * price_mult[j]` 以外的错误顺序，或遗漏最外层 `frac_j`（例如对分成后金额忘记乘 `frac`），在末年 `frac_K = 0.6` 的非整数运行年算例中，会产生约 **75,360.53 元** 的 NPV 误差和约 **0.98 pct** 的 IRR 误差（本仓库开发期真实复现并被单测捕获，现已由 `test_v060_core_modules.py` 锁定 `abs(NPV_err) < 1e-4` 元回归防线）。

### 12.2 向量化 IRR 求解器的收敛性与非传统现金流处理

**常规（单符号变号）现金流**：设净现金流序列满足初期投资 $c_0 < 0$ 且其后至少一期为正、无多次正负交替，定义关于折现率 $r > -1$ 的净现值函数 $f(r) = \sum_{j=0}^{M} c_j (1+r)^{-t_j}$。在正根存在区间 $f(r)$ 连续且二阶导数性质保证割线/Newton 更新稳定。向量引擎对 $N$ 个样本并行维护区间 $[r_L, r_S]$（初始覆盖 $[-0.9, 10.0]$）与当前估计 $r^{(k)}$：
1. 用 $f(r)$ 与解析导数 $f'(r) = -\sum_j t_j c_j (1+r)^{-t_j - 1}$ 做 Newton 步与割线步择优，并以 **NPV 残差绝对值（单位：元，而非相对误差）** 作为收敛判据（阈值 $10^{-4}$ 元）；
2. 主迭代固定 4 轮后，筛出未达残差门槛的子集（`active` 掩码）动态压缩向量维度，继续精修；
3. 对现金流存在多次正负变号（非常规现金流，如增容叠加、末年大额残值抵扣后变号等）的样本，切换至与原版 `finance.irr` 完全一致的 **340 点升序贴现因子网格搜索第一个变号区间 + 52 轮二分精修**；
4. 极个别仍未收敛样本回退 `scipy.optimize.brentq`（记录 `brentq_fallback_count`，在 README 基准算例 $N=100{,}000$ 下实测回退次数为 **0**）。

**IRR 无定义（NaN）口径**：若全部现金流非正（无回收）或网格全域不变号，IRR 返回 `NaN`（统计指标 `irr_nan_count`）；在计算 `prob_irr_below_hurdle`（IRR 低于基准折现率概率）时，**无实根 IRR 样本按“未达门槛”计入分子**（保守口径，与主引擎 `simulation.py` 完全一致），避免“无解不算亏”的幸存者偏差。计算 `irr_mean` 与 `irr_p5` 时则仅对有限实数 IRR 样本统计并在表格中注明。

#### 12.2.1 抽样期望与基准确定性 NPV 的三步精确分解（中心偏移 + Jensen 曲率）

设 8 维不确定性因子向量为 $\mathbf{X} = (X_1,\dots,X_8) \sim \mu_{\text{demo}}$（默认演示区间均匀分布的 LHS 抽样），基准中性参数向量为 $\mathbf{x}_0$，财务映射为 $F(\mathbf{x}) = \mathrm{NPV}(\mathbf{x})$。在大样本极限下，抽样均值与基准点之差的精确代数分解为：

$$
\mathbb{E}_{\mu_{\text{demo}}}[F(\mathbf{X})] - F(\mathbf{x}_0)
= \underbrace{\bigl[F(\boldsymbol{\mu}_{\mathbf{X}}) - F(\mathbf{x}_0)\bigr]}_{\text{效应 A：区间中心偏移}}
+ \underbrace{\bigl[\mathbb{E}[F(\mathbf{X})] - F(\boldsymbol{\mu}_{\mathbf{X}})\bigr]}_{\text{效应 B：非线性 Jensen 曲率项}}
$$

其中 $\boldsymbol{\mu}_{\mathbf{X}}$ 为各抽样区间的几何中点。对当前代码默认参数实测（$N=100{,}000$，LHS，`seed=2026`）：

| 量 | 精确值（元） | 说明 |
| --- | --- | --- |
| $F(\mathbf{x}_0)$ | $1{,}119{,}051.0500128705$ | 基准点原版 NPV；向量引擎在 $\mathbf{x}_0$ 处给出 $1{,}119{,}051.0500128698$，绝对误差 $6.98\times10^{-10}$ 元（纯浮点舍入量级） |
| $\mathbf{F}(\boldsymbol{\mu}_{\mathbf{X}})$ 处的 $F(\boldsymbol{\mu}_{\mathbf{X}})$ | $902{,}932.1975581453$ | 中点向量 $(1.025, 1.05, 0.019, 0.015, 0.09, 0.06, 0.925, 0.01)$，分布中心本身比基准更保守 |
| 效应 A：中心偏移 | $-216{,}118.8525$ | $F(\boldsymbol{\mu}_{\mathbf{X}}) - F(\mathbf{x}_0)$，造价与折现率中点偏高、分成中点偏低主导了负向偏移 |
| 效应 B：Jensen 曲率 | $+21{,}703.8322$ | $\mathbb{E}[F] - F(\boldsymbol{\mu}_{\mathbf{X}})$，对 $F$ 在 $\boldsymbol{\mu}_{\mathbf{X}}$ 处作二阶 Taylor 展开，其期望主项为 $\frac{1}{2}\mathrm{tr}(\nabla^2 F \cdot \Sigma_{\mathbf{X}})$（当 $\mu$ 分布对称时高阶奇次项为零） |
| 效应 A + B 与总差 | $-194{,}415.0202$ | 与 $\mathbb{E}[F] - F(\mathbf{x}_0)$ 完全相等，闭合残差 $= 0.0$ |

**建模启示**：在现金流现值计算中，折现因子的凸性 $(1+r)^{-t}$ 与高电价下放电收入非线性叠加会产生非零 Jensen 项；做 Monte Carlo 风险分析时，若希望 $\mathbb{E}[\mathrm{NPV}]$ 直接围绕确定性基准展开，必须让抽样分布以基准点 $\mathbf{x}_0$ 为均值/中心（或将相对基准的偏移设计为均值 0），否则均值偏移与分布不确定性效应会混在一起。

### 12.3 Student-t Copula 的同 Kendall $\tau$ 控制、边际不变与尾部依赖定理（`copula_t_tail.py`）

#### 12.3.1 相关矩阵严格正定性

设不利载荷向量 $a = (a_1,\dots,a_d)^\top \in [0,1]^d$（$d=8$），构造：
$$R = a a^\top + \operatorname{diag}(1 - a_1^2, \dots, 1 - a_d^2).$$
对任意非零向量 $x \in \mathbb{R}^d$：
$$x^\top R x = (a^\top x)^2 + \sum_{i=1}^{d} (1-a_i^2) x_i^2 > 0$$
（因为 $(a^\top x)^2 \ge 0$，且若 $x \neq 0$ 则至少一项 $(1-a_i^2)x_i^2 > 0$）。同时 $R_{ii} = a_i^2 + (1-a_i^2) = 1$，故 $R$ 是严格正定的合法相关系数矩阵，Cholesky 分解 $R = L L^\top$ 必存在。

#### 12.3.2 同 Kendall $\tau$ 的椭圆族受控实验定理

**定理 12.2（椭圆分布族 Kendall $\tau$ 与自由度无关）**：若二维随机向量 $(X_1, X_2)$ 服从相关系数为 $\rho$（$|\rho|<1$）的二元椭圆分布（含二元正态分布与任意自由度 $\nu>0$ 的二元 Student-t 分布），则其 Kendall 秩相关系数为：
$$\tau = \Pr\bigl((X_1-\tilde X_1)(X_2-\tilde X_2) > 0\bigr) - \Pr\bigl((X_1-\tilde X_1)(X_2-\tilde X_2) < 0\bigr) = \frac{2}{\pi}\arcsin(\rho),$$
其中 $(\tilde X_1, \tilde X_2)$ 为独立同分布副本。

**意义**：在比较“独立抽样（$R=I$） vs 高斯 Copula vs Student-t ($\nu=10, 4, 2.5$)”五种方案时，只要共享同一载荷向量 $a$ 构造的 $R$（独立方案除外），它们的**理论 Kendall $\tau$ 完全相同**（本例 28 对理论 $\tau$ 均值均为 `0.21369`）。再叠加：
1. **CRN（共同随机数）**：共享同一个底层标准正态矩阵 $Z \in \mathbb{R}^{N \times d}$（$t$ 族由 $T = \frac{Z_{\text{chol}}}{\sqrt{W/\nu}}$ 生成，其中 $W \sim \chi^2_\nu$ 且 $Z_{\text{chol}} = Z L^\top$；为公平，不同族使用同一种子流），使得方案间的点对应关系高度对齐；
2. **逐列精确中点分层秩重排**：对第 $j$ 列抽取值 $X_{\cdot j}$ 排序，把第 $(i)$ 小的样本赋值为 $u_{(i),j} = (i+0.5)/N$（再按样本原始顺序或共享秩次重排），使每一列的经验边际分位数多重集**严格等于确定性集合 $\{(i+0.5)/N\}_{i=1}^N$**，边际最大偏差 $\max |u - (i+0.5)/N|$ 恒为 `0.0`。
因此五种方案之间唯一变化的系统性因素就是 **Copula 的尾部耦合厚度（渐近尾部依赖）**，边际均值、边际方差、边际分位数完全不能成为借口。

> **u 的不利方向约定**：本模块把 $u_j$ 定义为第 $j$ 个因子的**“不利分位”**（$u_j$ 越接近 1 越不利：电价乘数越小越不利，故取 $u_{\text{price}} = 1 - \Phi(z_{\text{price}})$ 方向；造价乘数越大越不利，取 $u_{\text{capex}} = \Phi(z_{\text{capex}})$ 方向，具体映射由 `adverse_uniforms_to_factors` 统一处理）。因此联合不利尾部对应右上象限 $\{u_i > 1-q,\ u_j > 1-q\}$，条件概率即 $P(u_j > 1-q \mid u_i > 1-q) = C(1-q,1-q)/q$（上尾依赖定义下记作 $\lambda(q)$）。

#### 12.3.3 尾部依赖系数：渐近极限与有限 $q$ 精确条件概率

**定理 12.3（二元 Student-t Copula 的渐近上尾依赖系数）**：对相关系数 $\rho \in (-1, 1)$ 和自由度 $\nu > 0$ 的多元 Student-t 分布，其 Copula 的渐近上（下，由对称性相等）尾依赖系数为：
$$\lambda_\infty(\rho, \nu) = \lim_{q \to 0^+} P\bigl(U_j > 1-q \,\big|\, U_i > 1-q\bigr) = 2\,t_{\nu+1}\!\left( -\sqrt{\frac{(\nu+1)(1-\rho)}{1+\rho}} \right),$$
其中 $t_{\nu+1}(\cdot)$ 是自由度为 $\nu+1$ 的标准 Student-t 分布的累积分布函数。当 $\nu \to \infty$（退化为高斯 Copula）时，若 $|\rho| < 1$，$\lambda_\infty = 0$。

**证明概要（极值/尾部积分法）**：多元 $t_\nu(\Sigma)$ 可表示为 $X = Z / \sqrt{S/\nu}$，$Z \sim N(0, \Sigma)$，$S \sim \chi^2_\nu$ 与 $Z$ 独立。当 $q \to 0^+$ 时，事件 $X_1 > t_q$ 的概率由 $t_\nu$ 尾部主导，分母 $q \sim \frac{2\nu^{\nu/2}}{\Gamma(\nu/2)...}$；利用卡方变量在联合极值条件下的渐近尺度 $S \to \nu/(1+\rho)$ 条件期望化简，可将联合尾部积分化为自由度 $\nu+1$ 的单变量 $t$ 积分，即得上式（标准结论，Embrechts et al., 2002）。

**工程关键（为什么不能拿 $\lambda_\infty$ 直接和 $q=0.05$ 的经验值比）**：$\lambda_\infty$ 是 $q \to 0$ 的极限，在 $q=0.05$ 这样的工程风险阈值处，高斯 Copula 的条件概率**并不是 0**（例如代表对在高斯下 $q=0.05$ 理论条件概率为 `0.1680`，远大于 0，只是随着 $q \to 0$ 最终趋于 0）！若直接拿渐近 $\lambda_\infty=0$ 对比 $q=0.05$ 的经验值 `0.1740`，会误判“模型误差 17.4%”。因此本模块同时给出：
- 渐近极限参考线 $\lambda_\infty$（图中水平点线）；
- **有限 $q$ 精确理论条件概率** $\lambda(q) = P(U_j > 1-q \mid U_i > 1-q)$，直接调用 SciPy 高精度多元分布积分器 `scipy.stats.multivariate_t.cdf`（针对 `lower_limit` 尾部生存概率或 $1 - F_{2}(t_{1-q}, \infty)$ 等代数变换精确计算 $C(q,q)/q$，**不手写数值积分网格、不用蒙特卡洛估理论值**）；
- 经验条件概率 $\hat{\lambda}_{\text{emp}}(q)$ 与**二项抽样置信带**：由于落在 $u_i > 1-q$ 内的有效独立样本数为 $n_q = N \cdot q$，$\hat{\lambda}_{\text{emp}}(q)$ 服从二项分布 $\text{Binomial}(n_q, \lambda(q))/n_q$，其理论标准误为
$$\mathrm{SE}_{\text{binom}}(q) = \sqrt{\frac{\lambda(q)\bigl(1-\lambda(q)\bigr)}{N q}}.$$
定义标准化偏差 $Z_q = |\hat{\lambda}_{\text{emp}}(q) - \lambda(q)| / \mathrm{SE}_{\text{binom}}(q)$。在 README 默认算例代表因子对（电价×CAPEX）的全部 25 个 `(方案, q)` 理论-经验对比点上，最大 $Z_q = 2.03$（q≥0.05 主阈值最大 Z=1.84、最大绝对偏差 `0.0109`），对于代表对 25 次二项抽样而言完全在正常随机波动范围内，证明模型抽样与理论积分在统计置信带内高度一致。

### 12.4 CVaR 尾部样本数 $10{,}000\times$、$\sqrt{k}$ 标度律与小样本截断偏差

设损失变量为 $L = -\mathrm{NPV}$（损失越大越差），置信水平 $\alpha_{\text{tail}} = 0.05$ 的离散 CVaR95 估计量为把 $N$ 个样本 NPV 从小到大排序后的前 $k$ 个均值（$k = \lceil \alpha_{\text{tail}} N \rceil$）：
$$\widehat{\mathrm{CVaR}}_{95} = \frac{1}{k} \sum_{i=1}^{k} \mathrm{NPV}_{(i)}, \qquad k = \lceil 0.05 N \rceil.$$

1. **严格精确的尾部样本扩容倍数**：当 $N_0 = 96$ 时 $k_0 = \lceil 4.8 \rceil = 5$；当 $N_1 = 1{,}000{,}000$ 时 $k_1 = \lceil 50{,}000 \rceil = 50{,}000$。因此尾部样本数量比值为
$$\frac{k_1}{k_0} = \frac{50{,}000}{5} = 10{,}000.0 \quad (\text{精确算术恒等式，不受随机种子与机器负载影响}).$$
总样本扩容倍数为 $1{,}000{,}000 / 96 = 10{,}416.6667\times$。

2. **为什么统计标准误缩小倍数是 $O(\sqrt{k})$ 而不是 $O(k)$**：在独立同分布（或弱相关遍历）抽样下，由中心极限定理（在尾部分布二阶矩存在时，如 $\nu > 2$ 的 Student-t），CVaR 估计量渐近服从正态分布，其标准误满足
$$\mathrm{SE}\bigl(\widehat{\mathrm{CVaR}}\bigr) \propto \frac{1}{\sqrt{k}}.$$
尾部样本数扩大 $10{,}000$ 倍，标准误的理论渐近压缩倍数为 $\sqrt{10{,}000} = 100$ 倍。**任何宣称“尾部样本扩大 10,000 倍使估计标准误缩小 10,000 倍”的说法都违背了 $\sqrt{k}$ 定律**（标准误若缩小 $10^4$ 倍，需要的尾部样本数是 $10^8$ 倍）。本仓库实测全网格统一 $R=40$ 次独立重复（避免不同 R 导致样本标准差自由度不同）下，SE 从 $49{,}214.15$ 元降至 $683.29$ 元，**实测缩小 72.03 倍**，落在以 100 倍为中心、受 $R=40$ 标准差抽样涨落（SE 自身的相对标准误约为 $1/\sqrt{2(R-1)} \approx 11.3\%$）影响的合理区间内。此外 Student-t 重尾与 $N=96$ 离散格点位置偏差也会轻微扰动实测比值，必须如实报告实测值而非硬凑 100。

3. **比方差更严重的偏差（Bias）——为什么小样本 $k=5$ 不够用**：
   小样本 $N=96$（$k=5$）时，5% 尾部均值实际上是用经验分布中排序最低的 5 个点做平均。由于 $N=96$ 的分位步长为 $1/96 \approx 1.04\%$，这 5 个点覆盖的是经验分布的 `0%–5.2%` 区间，与真实连续分布精确左尾 $(0, 5\%]$ 的条件期望存在系统性**截断离散偏差**。实测 $R=40$ 次重复均值：$N=96$ 时为 `-213,739.54` 元，而 $N=1{,}000{,}000$ 收敛均值为 `-239,749.37` 元——**小样本把尾部亏损少估了约 26,010 元（CVaR 估值虚高 26,010 元）**！这才是算力与向量引擎真正的价值：百万级样本让 $k=50{,}000$ 的离散格点步长细化到 $0.002\%$，使“最差 5%”的样本均值真正收敛到连续定义的 CVaR。

### 12.5 Mean-CVaR 两阶段随机投标 MILP 的精确线性化与恒等定理（`cvar_bidding.py`）

#### 12.5.1 两阶段决策与风险厌恶权重语义

第一阶段决策（here-and-now，日前申报时实时价格未知）为各时段 $t \in \{1,\dots,24\}$（或相应步长时段）的日前充/放电申报电量 $c^{\text{DA}}_t, d^{\text{DA}}_t \ge 0$ 及互斥二进制变量 $u^{\text{DA}}_t, v^{\text{DA}}_t \in \{0,1\}$：
$$0 \le c^{\text{DA}}_t \le P_{\text{rated}} \Delta t \cdot u^{\text{DA}}_t, \qquad 0 \le d^{\text{DA}}_t \le P_{\text{rated}} \Delta t \cdot v^{\text{DA}}_t, \qquad u^{\text{DA}}_t + v^{\text{DA}}_t \le 1.$$
净放电申报功率电量记为 $q^{\text{DA}}_t = d^{\text{DA}}_t - c^{\text{DA}}_t$（放电为正、充电为负）。

第二阶段（wait-and-see，实时价格 $P^{\text{RT}}_{s,t}$ 揭晓后）为场景 $s \in \{1,\dots,S\}$ 下的实际充/放电量 $c_{s,t}, d_{s,t} \ge 0$（同样 0-1 互斥），满足实际 SOC 递推与期末储电下限：
$$e_{s,t} = e_{s,t-1} + \eta_c c_{s,t} - \frac{d_{s,t}}{\eta_d}, \qquad e_{s,0} = e_{\text{init}}, \qquad e_{s,T} \ge e_{\text{end}}^{\min}.$$
若开启 `enforce_end_soc_floor_e_init=True`，则 $e_{\text{end}}^{\min} = e_{\text{init}}$，从机制上杜绝“日内掏空初始库存虚增单日套利收益、把成本留给明天”的投标短视幻觉。

#### 12.5.2 决策变量、物理约束与免考带宽 $|q_{s,t} - q^{\text{DA}}_t|$ 的精确线性化

本节公式与 `cvar_bidding.py::_solve_two_stage_cvar_milp` 源码逐行对应（符号与代码变量的映射在括号内注明）。所有充放变量 $c, d$ 均表示**时段电量（kWh/时段）**，功率换算为 $P_t = c_t / \Delta t$（kW）。

**1. 变量集合与上下界（源码 `lb_var` / `ub_var` / `integrality`）**

| 物理含义 | 数学符号 | 源码索引变量 | 类型 | 下界 | 上界 |
| --- | --- | --- | --- | --- | --- |
| 一阶段日前充/放电时段电量 | $c^{\text{DA}}_t,\ d^{\text{DA}}_t$ | `c_da`, `d_da` | 连续 | $0$ | $P_{\text{slot}} = P_{\text{kw}}\cdot\Delta t$ |
| 一阶段日前计划内部储电 | $e^{\text{DA}}_t$ | `e_da` | 连续 | $E_{\min}$ | $E_{\max}$ |
| 一阶段日前互斥二进制变量 | $u^{\text{DA}}_t$ | `u_da` | 0-1 整数 | $0$ | $1$ |
| 场景 $s$ 实际充/放电时段电量 | $c_{s,t},\ d_{s,t}$ | `cs`, `ds` | 连续 | $0$ | $P_{\text{slot}}$ |
| 场景 $s$ 内部储电 | $e_{s,t}$ | `es` | 连续 | $E_{\min}$ | $E_{\max}$ |
| 场景 $s$ 超免考带宽偏差考核电量 | $h_{s,t}$ | `hs` | 连续 | $0$ | $+\infty$ |
| 场景 $s$ 实际互斥二进制变量 | $u_{s,t}$ | `us` | 0-1 整数 | $0$ | $1$ |
| 损失 CVaR 阈值（VaR 水平） | $\zeta$ | `zeta_idx` | 连续 | $-10^{7}$ | $+10^{7}$ |
| 场景 $s$ CVaR 超额损失辅助变量 | $\nu_s$ | `u_cvar_base+s`（记作 $\nu_s$，避免与互斥 $u_{s,t}$ 混淆） | 连续 | $0$ | $+\infty$ |

> 关于 $\zeta \in [-10^7, 10^7]$ 的有界设定：$\zeta$ 的物理含义是单日电价场景损失分布的分位数（量级为千元/日），$10^7$ 元比任何可行解损失大 3–4 个数量级，属于纯数值稳定性宽界（防止 HiGHS 无界列数值病态），不会截断真实最优 $\zeta^*$。CVaR 辅助变量 $\nu_s$ 下界严格为 $0.0$，这是离散 Rockafellar–Uryasev 公式成立不可或缺的非负条件。

**2. SOC 递推、互斥与期末约束**

内部储电递推（源码 `e_t - eta_c·c_t + (1/eta_d)·d_t = e_{t-1}`）：
$$e_t = e_{t-1} + \eta_c c_t - \frac{d_t}{\eta_d}, \qquad e_0 = E_{\text{init}},$$
一阶段日前计划链与二阶段每个场景链均从同一初始储电 $E_{\text{init}}$ 出发独立递推。

充放互斥由单个 0-1 变量双边约束实现（源码 `_put_ub` 两行）：
$$c_t \le P_{\text{slot}}\, y_t, \qquad d_t \le P_{\text{slot}}\,(1 - y_t),$$
其中一阶段 $y_t = u^{\text{DA}}_t$、二阶段 $y_t = u_{s,t}$，故任一整数解均严格满足 $c_t \cdot d_t = 0$。

期末库存约束分两层（极易混淆，特此明示）：
- **一阶段日前计划内部链无条件严格闭合**：$e^{\text{DA}}_{T-1} = E_{\text{init}}$（硬等式约束，保证日前申报计划本身首尾自洽）；
- **二阶段各场景实际库存链期末下限**：$e_{s,T-1} \ge E_{\text{end\_floor}}$，其中 $E_{\text{end\_floor}} = E_{\text{init}}$（当 `enforce_end_soc_floor_e_init=True`）或 $E_{\min}$（当为 `False` 时允许用库存下限内的余电换收益）。
- 若配置了 `spot_params.daily_discharge_cycle_limit`（日放电循环次数上限 $L_{\text{cyc}}$），一阶段 $d^{\text{DA}}$ 与各场景 $d_{s}$ 均按自然日分组施加硬约束 $\sum_{t\in \text{day }d} d_t \le L_{\text{cyc}}\cdot E_{\text{rated}}$（单位 kWh）。

**3. 免考带宽恒等式（不额外引入正负拆分变量的实现）**

定义净放电申报电量 $q^{\text{DA}}_t = d^{\text{DA}}_t - c^{\text{DA}}_t$，实际时段净放电电量 $q_{s,t} = d_{s,t} - c_{s,t}$。免考带宽为 $B^{\text{band}}_t = r_{\text{band}}|q^{\text{DA}}_t| + b_{\text{abs}}$（$r_{\text{band}}$ 即 `dev_band_ratio`，$b_{\text{abs}}$ 即 `dev_band_abs_kwh`）。

由于互斥约束已经保证 $c^{\text{DA}}_t, d^{\text{DA}}_t \ge 0$ 且 $c^{\text{DA}}_t \cdot d^{\text{DA}}_t = 0$，非负充、放电量之和恰好就是净申报绝对值：
$$|q^{\text{DA}}_t| = |d^{\text{DA}}_t - c^{\text{DA}}_t| = d^{\text{DA}}_t + c^{\text{DA}}_t \quad \text{（严格恒等，零松弛，无需额外 } q^{\text{DA},+}, q^{\text{DA},-} \text{ 变量）}.$$
代入越限电量定义 $h_{s,t} \ge \max\bigl(0,\; |q_{s,t} - q^{\text{DA}}_t| - B^{\text{band}}_t\bigr)$，拆成两条对称线性不等式：
$$h_{s,t} \ge (d_{s,t} - c_{s,t}) - (d^{\text{DA}}_t - c^{\text{DA}}_t) - r_{\text{band}}\bigl(d^{\text{DA}}_t + c^{\text{DA}}_t\bigr) - b_{\text{abs}},$$
$$h_{s,t} \ge -(d_{s,t} - c_{s,t}) + (d^{\text{DA}}_t - c^{\text{DA}}_t) - r_{\text{band}}\bigl(d^{\text{DA}}_t + c^{\text{DA}}_t\bigr) - b_{\text{abs}}.$$
将其展开合并同类项，得到与源码 `_put_ub` 完全相同的稀疏系数写法（对应列顺序 `[d_s, c_s, d_DA, c_DA, h]`，右端项 `b_abs`）：
$$d_{s,t} - c_{s,t} - (1+r_{\text{band}})\,d^{\text{DA}}_t + (1-r_{\text{band}})\,c^{\text{DA}}_t - h_{s,t} \le b_{\text{abs}},$$
$$-d_{s,t} + c_{s,t} + (1-r_{\text{band}})\,d^{\text{DA}}_t - (1+r_{\text{band}})\,c^{\text{DA}}_t - h_{s,t} \le b_{\text{abs}}.$$
**无虚增带宽漏洞说明**：模型以最小化损失为目标（见 12.5.3），惩罚项 $\pi_{\text{pen}}\cdot h_{s,t}$ 在最小化目标中以**正成本系数** $(1-w)p_s\pi_{\text{pen}}$（当 $w<1,\pi_{\text{pen}}>0$ 时为正）出现，最小化驱动会把 $h_{s,t}$ 压到允许的最小下界；结合一阶段物理互斥与价差套利收益约束，在给定 MIP 容差内最优解处 $h^*_{s,t}$ 与定义公式 `max(0, |Δq| - band)` 吻合。代码后处理 `_settle_one_strategy` 还会完全脱离模型中的 $h_{s,t}$ 变量，按定义公式重算偏差罚款并输出结算恒等残差核验。

**4. 场景收益精确线性映射（日前–实时双结算账户）**

源码构造的每个场景净收益线性表达式 $\Pi^{\text{lin}}_s$（`vals` 向量按列顺序 `[d_da, c_da, d_s, c_s, h_s]` 组装）为：
$$\Pi^{\text{lin}}_s = \sum_{t=1}^{T}\Big[ \bigl(P^{\text{DA}}_t - P^{\text{RT}}_{s,t}\bigr)d^{\text{DA}}_t + \bigl(P^{\text{RT}}_{s,t} - P^{\text{DA}}_t\bigr)c^{\text{DA}}_t + P^{\text{RT}}_{s,t}d_{s,t} - \bigl(P^{\text{RT}}_{s,t} + f\bigr)c_{s,t} - \pi_{\text{pen}} h_{s,t} \Big],$$
其中 $P^{\text{DA}}_t$ 为已知固定日前出清价，$P^{\text{RT}}_{s,t}$ 为场景 $s$ 实时价，$f$ 为充电附加费（`charge_extra_fee_yuan_per_kwh`），$\pi_{\text{pen}}$ 为偏差考核费率（`dev_penalty_yuan_per_kwh`）。前两项是日前合约头寸与按实时价交割之间的价差结算，后三项是实时实际充放电量的现货收支、附加费与超带宽考核罚款。

#### 12.5.3 Rockafellar–Uryasev（RU）损失最小化线性化与整数 $k$ 恒等定理

代码在 MILP 中采用**损失最小化**形式书写目标。定义场景净损失 $L_s = -\Pi^{\text{lin}}_s$，其 Rockafellar–Uryasev 连续 CVaR（期望损失短fall）定义为：
$$\mathrm{CVaR}^{\text{loss}}_{\alpha}(L) = \min_{\zeta \in \mathbb{R}} \left\{ \zeta + \frac{1}{\alpha}\,\mathbb{E}\bigl[\max(0,\; L - \zeta)\bigr] \right\}, \qquad \alpha = \text{tail\_alpha} \in (0,1).$$
在等概率离散场景 $p_s = 1/S$ 下，由 $\nu_s \ge L_s - \zeta$ 与 $\nu_s \ge 0$，MILP 实际最小化的组合目标函数为（与源码 `obj` 向量逐项对应：`obj[zeta_idx] = w`，`obj[u_cvar_base+s] = w·p_s/α`，场景决策变量在 `obj` 中的系数为 `-(1-w)·p_s·vals` 即损失 `L_s` 系数 `(1-w)·p_s`）：
$$\min_{x,\,\zeta,\,\nu} \;\; (1-w)\cdot\left(\frac{1}{S}\sum_{s=1}^{S} L_s\right) + w\cdot\left(\zeta + \frac{1}{\alpha S}\sum_{s=1}^{S}\nu_s\right), \qquad \text{s.t. } L_s - \zeta - \nu_s \le 0,\ \ \nu_s \ge 0 \ \ (s=1,\dots,S),\quad w \in [0,1].$$
损失口径与收益口径严格对偶：最小化 $\mathrm{CVaR}^{\text{loss}}_{\alpha}(L)$ 等价于最大化收益尾部平均 $\mathrm{CVaR}^{\text{profit}}_{\alpha}(\Pi) = -\mathrm{CVaR}^{\text{loss}}_{\alpha}(-\Pi)$。同时，模型在目标外的辅助变量下界（如 $h_{s,t}\ge0$）在纯最小化损失时对非尾部场景起放松作用，因此代码在后处理阶段强制脱离模型 $h_{s,t}$，用 `_settle_one_strategy` 按真实定义重算罚款与收益，保证最终报表金额精确。
- 当 $w = 0$ 时退化为纯期望收益最大化（风险中性）；
- 当 $w = 1$ 时退化为纯收益尾部均值最大化（最保守尾部保护）；
- 当 $w \in (0,1)$ 时沿 Mean–CVaR 有效前沿移动，给出“期望收益换尾部保护”的边际价格。

**定理 12.4（整数尾部样本数下的 RU–离散均值恒等式）**：若 $k := \alpha S$ 为正整数（例如 $S=20, \alpha=0.10 \Rightarrow k=2$，或精简子集 $S=10, \alpha=0.20 \Rightarrow k=2$），设场景收益升序排列为 $\Pi_{(1)} \le \Pi_{(2)} \le \dots \le \Pi_{(S)}$，则上述最小化问题最优目标对应的收益尾部均值严格等于最小 $k$ 个收益的简单算术平均：
$$-\min\text{的 RU 尾部损失项} = \max_{\zeta}\left\{\zeta - \frac{1}{k}\sum_{s=1}^{S}\max(0, \zeta - \Pi_s)\right\} = \frac{1}{k}\sum_{i=1}^{k}\Pi_{(i)}.$$

**证明**：令 $g(\zeta) = \zeta - \frac{1}{k}\sum_{s=1}^{S}\max(0, \zeta - \Pi_s)$（即最小化损失 $g_{\text{loss}}(\zeta) = \zeta + \frac{1}{k}\sum_{s}\max(0, L_s - \zeta)$ 取负，$L_s = -\Pi_s$）。$g(\zeta)$ 是连续分段线性凹函数，其右、左导数为：
$$g'(\zeta^+) = 1 - \frac{1}{k}\#\{s : \Pi_s < \zeta\}, \qquad g'(\zeta^-) = 1 - \frac{1}{k}\#\{s : \Pi_s \le \zeta\}.$$
- 当 $\zeta < \Pi_{(k)}$ 时，$\#\{s : \Pi_s < \zeta\} \le k-1 \Rightarrow g'(\zeta^+) \ge 1 - (k-1)/k = 1/k > 0$，函数严格递增；
- 当 $\zeta > \Pi_{(k)}$ 时，$\#\{s : \Pi_s \le \zeta\} \ge k \Rightarrow g'(\zeta^-) \le 0$，函数不增（若 $\Pi_{(k)} = \Pi_{(k+1)}$ 则在两点之间进入最大值平台段）。
故 $g(\zeta)$ 的最大值在 $\zeta^* = \Pi_{(k)}$（或最大平台段）取得。代入直接化简得 $g(\zeta^*) = \frac{1}{k}\sum_{i=1}^{k}\Pi_{(i)}$。$\blacksquare$

> **整数 $k_{\text{count}}$ 与连续 $\alpha$ 的精确口径关系（源码实测验证）**：
> - 代码中展示的尾部样本计数定义为 $k_{\text{count}} = \max\bigl(1, \lceil \alpha S - 10^{-12}\rceil\bigr)$（对应 `CVarBiddingParams.tail_count_k`；减去 $10^{-12}$ 是为了消除 `0.2*10 = 2.0000000000000004` 浮点尾差导致误进位；样本外同理 $k'_{\text{count}} = \max(1,\lceil \alpha S' - 10^{-12}\rceil)$）；
> - MILP 优化目标内嵌的是**连续 RU-CVaR**（第 $s$ 个辅助变量系数为 $\frac{w}{\alpha S}$）；
> - 报表列 `样本内/外尾部平均净收益(元)` 调用 `summarize_profit_vector`，计算的是**升序前 $k_{\text{count}}$ 个收益的简单算术平均**（源码 `np.mean(srt[:k])`）；
> - 源码用 `compute_ru_cvar_loss`（凸分段线性函数在断点集 `{L_s}` 精确枚举全局最小值）对**后处理 `_settle_one_strategy` 重算出的场景收益向量**独立求连续 CVaR，并与离散简单均值求绝对差记入 `RU与离散k均值最大差(元)`：
>   - 当 $\alpha S \in \mathbb{Z}$（`is_exact_integer_k = True`）：二者**严格相等**，默认 $S=20,\alpha=0.10$ 与精简 $S=10,\alpha=0.20$ 实测差均为 `0.00` 元；
>   - 当 $\alpha S \notin \mathbb{Z}$：连续 CVaR 对第 $k_{\text{count}}$ 个次序统计量只赋予剩余部分权重，而离散简单均值对其赋予完整权重 $1/k_{\text{count}}$，故存在口径差异。独立实测 $S=10, \alpha=0.15$（$\alpha S=1.5$）时随机向量上二者差约 `13.93` 元（非零）。因此工程上推荐优先选取满足 $\alpha \cdot S \in \mathbb{Z}$ 的参数组合，保证优化目标与报表尾部指标口径完全一致。

#### 12.5.4 为什么后处理必须用 `_settle_one_strategy` 精确结算，且快照核验采用 `milp_invariants`

1. **不直接采信 MILP 目标函数值的原因**：MILP 目标中包含为线性化引入的辅助变量（$\nu_s, h_{s,t}$）、风险权重加权项、求解器 MIP 相对间隙（`mip_rel_gap`）允许的次优偏差，以及浮点解清理（`_clean_overlap` 将 `<1e-7` 微重叠置零并从另一项扣除重叠量）带来的物理轨迹微调。代码在求解后抽取日前计划 `(c_da_sol, d_da_sol)` 与各场景清理后实际曲线 `(cs, ds)`，逐场景调用统一结算器 `spot_mpc._settle_one_strategy` 重算日前电费、实时偏差电费、考核罚款，记录 `r_net_settlement_yuan` 与账户守恒残差 `identity_residual_yuan`（汇总为 `settlement_identity_max_residual`），确保报告中的每一分收益都能用现货双结算公式手算复核，绝不拿目标函数松弛值冒充电站真实收益。
2. **为什么 `cvar_bid` 快照核验采用 `milp_invariants` 而非整表哈希**：整数规划可行域在多个等价最优顶点之间允许求解器返回目标值相近但冗余时段分配略不同的顶点（不同 CPU 指令集、HiGHS 版本或容差下均可能出现），逐元素 `to_csv` 后的 SHA-256 对此过于敏感（假阳性误报篡改）。因此 `v060_service.py` 对纯确定性数值向量模块 `ensemble`/`tcopula` 采用 `strict_hash`（配置指纹 + 全部结果表规范化 CSV 的 SHA-256 逐位核验 + 标量容差），对 `cvar_bid` 采用 `milp_invariants`：① 配置指纹严格一致；② 核心标量指标容差比对（当调用方默认容差 `rel_tol<=1e-9, abs_tol<=1e-6` 时，自动提升至 **`rel_tol=5e-3, abs_tol=5.0`** 并在重放输出表 `tol_label` 中明示）；③ **重放对象现场物理与结算硬不变量验证**。篡改快照标量、伪造物理曲线或改配置均返回 `ok=False`（CLI `verify` 退出码 3）。

---

## 13. 自适应重调度策略包络引擎（`adaptive_envelope.py`）数学定理与边界

> 本节对应模块 `src/bess_arbitrage/adaptive_envelope.py`、CLI 子命令 `adaptive-reopt`、Streamlit 第 11 页底部「自适应 LP 重调度策略包络引擎」扩展专区与示例脚本 `examples/demo_adaptive_envelope.py`。版本号保持 `0.6.0` 向后兼容，未改动 `SimulationConfig` 字段，未新增 `requirements.txt` 依赖。

### 13.1 动机：固定物理轨迹假设在“价格形态剧变”下的失效

v0.6 模块 21（`fast_ensemble.py`）的严格等价前提是：**充放电物理轨迹固定**，仅电价水平乘数 $\lambda_p$、造价、运维、折现率等 8 个因子线性缩放首年毛收益。当电价只是整体抬高/压低（$p'_t = \lambda_p p_t$）时，线性规划目标向量同比例缩放不改变最优顶点，因此固定轨迹严格最优。

但在真实电力市场中，更常见的是**价格曲线形状本身改变**：
- 新能源午间大发导致午间谷段进一步压低甚至转负（光伏深谷加深与时段迁移）；
- 峰谷价差收窄（$\gamma$ 压缩）或尖峰电价时段整体平移（晚峰前移/后移）；
- 局部随机扰动与偶发尖峰脉冲改变日内最优充放电配对顺序。

此时死守首年排班 $w^{\text{fix}} = d^{\text{base}} - c^{\text{base}}$ 不能根据新价差迁移充电与放电时刻，会产生严重的“固定轨迹失真”。实测在本项目默认 `two_charge_two_discharge` 预设下（1,000 kWh / 500 kW，演示电价），常规与极端压力合成形态扰动下，固定轨迹相对严格互斥 MILP 最优日收益的 MAPE 分别为 **42.28%** 与 **59.84%**（最大相对误差达 137.28% / 149.49%）。

自适应策略包络（Adaptive Policy Envelope）的目标：**用极少量离线精选出的物理可行充放电“支柱策略”，在线通过一次矩阵乘法快速逼近新电价形态下的最优重调度收益**，同时严格保证重排策略物理可执行且收益不高于真实全局最优（保守下界）。

### 13.2 单日多面体可行域、MILP 互斥金标准与下界定理

设代表日时间步长为 $\Delta t$（小时），时段数 $T = 24/\Delta t$（默认 60 分钟时 $T=24$）。变量采用**电网侧时段电量** $c_t, d_t \ge 0$（单位 kWh/时段，充电为正、放电为正分别记录）。

**物理可行集 $\mathcal{F}$**（与 `DayLPModel` 及 `verify_policy` 逐项对应）：

$$
\begin{aligned}
E_k &= E_0 + \sum_{t=1}^{k}\left(\eta_c c_t - \frac{d_t}{\eta_d}\right), \quad k = 1,\dots,T \\
E_{\min} \le E_k &\le E_{\max}, \quad k = 1,\dots,T \\
0 \le c_t \le \bar{P}, \quad 0 \le d_t &\le \bar{P}, \quad t = 1,\dots,T, \quad \text{其中 } \bar{P} = P_{\text{rated}} \cdot \Delta t \\
\sum_{t=1}^{T} \frac{d_t}{\eta_d} &\le B_{\text{day}} \quad \text{（日电池侧放电预算，对应 } \text{days}\cdot\text{EFC}_{\max}\text{）} \\
\sum_{t=1}^{T}\left(\eta_c c_t - \frac{d_t}{\eta_d}\right) &= 0 \quad \text{（日末储电量严格回到 } E_0 \text{）}
\end{aligned}
$$

**严格充放互斥**：真实物理运行要求 $c_t \cdot d_t = 0$。引入 0-1 二元变量 $u_t \in \{0,1\}$，写为线性约束：

$$
c_t \le \bar{P}\, u_t, \qquad d_t \le \bar{P}\,(1 - u_t), \qquad u_t \in \{0,1\}.
$$

**MILP 严格互斥全局最优（金标准）**：`DayLPModel.solve_milp_exact` 用 `scipy.optimize.milp`（HiGHS 分支定界，`mip_rel_gap = 1e-9`）直接求解

$$
V_{\text{MILP}}(p) = \max_{(c,d)\in \mathcal{F}_{\text{MILP}}} \sum_{t=1}^{T} p_t (d_t - c_t) = \max_{(c,d)\in\mathcal{F}_{\text{MILP}}} p^\top (d - c).
$$

> **重要工程发现：为什么本引擎的对账金标准是 `solve_milp_exact` 而不是原版 `solve_lp`？**
> 原版 `dispatch._build_lp_matrices` 为消除纯线性松弛在负电价下“同小时充放套取负电价充电补贴”的虚假顶点，在目标函数中加入了防同时充放微正则系数 $\rho_{\text{anti-simul}}$（本预设折合约 $0.0682$ 元/kWh 惩罚），并在求解后执行 `_eliminate_simultaneous` 事后重叠消去。这对正常分时电价与常规负电价既快又准；但在**极端强负电价曲线**（例如测试用例中 23 小时 $-0.5$ 元/kWh、仅第 6 小时 $0.2$ 元/kWh）下，正则罚项与事后消去会损失一部分合法的“高价时段前错峰放电、负价时段纯电充电”安排：
> - 原版 `solve_lp` 在该曲线上返回 **`384.09` 元/日**（严格互斥可行，但非全局最优）；
> - `solve_milp_exact` 求得严格互斥全局最优为 **`477.920430` 元/日**（重叠电量 `0`、物理最大违例 `2.84e-13`）；
> - 早期若误把正则 `solve_lp` 当“全局真值上界”，会出现“包络收益 `452.34` 元 > LP 384.09 元”的假性下界违例。
>
> 因此本模块**统一以无正则、无事后消去的 `solve_milp_exact` 作为真值金标准**，同时保留 `LP正则口径毛收益(元/日)` 列供读者对照。原 `dispatch.py` 与 `fast_ensemble.py` 一行未改，保证向后兼容。

**包络策略库与保守下界定理**：

设离线阶段为第 $g$ 个代表日分组精选出 $K_g$ 个**严格互斥物理可行**的支柱策略 $(c^{(j)}, d^{(j)}) \in \mathcal{F}_{\text{MILP}}$（$j = 1,\dots,K_g$），定义净交换矩阵行向量 $w_j = d^{(j)} - c^{(j)} \in \mathbb{R}^T$，构成包络库 $\mathcal{P}_g = \{w_1,\dots,w_{K_g}\}$。在线包络评估为离散最大化：

$$
V_{\text{env}}(p) = \max_{j \in \{1,\dots,K_g\}} p^\top w_j = \max\bigl((P W_g^\top)\bigr)\quad \text{（向量化对 } N \text{ 条曲线一次矩阵乘法）}.
$$

**定理 13.1（保守下界定理与非负保底）**：对任意电价曲线 $p \in \mathbb{R}^T$，有
$$
0 \le V_{\text{env}}(p) \le V_{\text{MILP}}(p).
$$
**证明**：(i) 由于库中每个支柱策略 $w_j = d^{(j)} - c^{(j)}$ 都取自严格互斥可行集 $\mathcal{F}_{\text{MILP}}$，包络最大值是在可行集的某个非空子集 $\mathcal{S}_{\text{env}} = \{(c^{(j)}, d^{(j)})\}_{j=1}^{K} \subseteq \mathcal{F}_{\text{MILP}}$ 上取最大，而全局 MILP 是在全集 $\mathcal{F}_{\text{MILP}}$ 上取最大，子集最大值不超过全集最大值，故 $V_{\text{env}}(p) \le V_{\text{MILP}}(p)$；(ii) 候选支柱集**强制包含全零闲置策略** $c = d = 0$（其 $p^\top(0-0) = 0$），因此 $\max_j p^\top w_j \ge 0$，即使在全天负电价极端曲线下，引擎也可自动选择“停机不充放”，绝不会因硬充硬放导致日毛收益为负。$\blacksquare$

本引擎默认精选库离线覆盖收益矩阵的行数包含全零策略；实测样本外独立测试（常规 200 点 + 极端压力 200 点，共 400 个独立样本，每组代表日各 50 点）**下界违例次数 = 0**，样本外物理约束最大残差 **`2.84×10⁻¹³`**（纯 IEEE-754 浮点累加舍入量级），相对缺口 $(V_{\text{MILP}} - V_{\text{env}})/V_{\text{MILP}} \ge 0$ 恒成立。

### 13.3 价格形态合成扰动模型（显式标注：合成演示参数，非统计预测）

为在无交易中心逐时历史价差统计的前提下检验重排算法，模块用 `PricePerturbationConfig` 参数化生成扰动价格曲线 $\tilde{p}_t$（基准为预设的分时价格 $p^{\text{base}}_t$ 及其谷平均值中枢 $\mu_{\text{base}}$）：

$$
\tilde{p} = \Pi_{\ge p_{\min}}\Big[\; \mathcal{T}_{\delta}(p^{\text{shift}}) \odot \gamma_{\text{shape}} + \epsilon^{\text{level}} + \epsilon^{\text{noise}}_t + \mathrm{Spike}_t \;\Big]
$$

各项组件与默认参数（全部写在 `PricePerturbationConfig` 中，可序列化复现）：

| 组件 | 数学构造 | 默认参数（均为合成演示设定） |
| --- | --- | --- |
| 峰段循环平移 $\mathcal{T}_\delta$ | 整体曲线循环平移小数小时 $\delta \sim \mathcal{U}[-\delta_{\max}, \delta_{\max}]$（整数移位 + 相邻小时线性插值，完全向量化） | `peak_shift_hours_max = 2.0` 小时 |
| 价差压缩/扩张 $\gamma$ | 截断正态抽样 $\gamma \sim \max\{\gamma_{\min}, \min(\gamma_{\max}, \mathcal{N}(1, \sigma_\gamma^2))\}$，围绕基准均值中枢缩放价差 $p^{\text{spread}}_t = \bar{p} + \gamma (p_t - \bar{p})$ | `spread_gamma_std = 0.22`，区间 `[0.35, 1.45]` |
| 午间光伏深谷压低 | 叠加高斯钟形下压项 $-\alpha_{\text{mid}}\, s_{\text{beta}} \exp\bigl(-0.5((t - 12.5)/1.8)^2\bigr)$（$s_{\text{beta}}\sim\text{Beta}(2,5)$ 缩放幅度） | `midday_depth_scale = 0.35` |
| 整体价格水平偏移 | 电价均值整体平移 $\epsilon^{\text{level}} \sim \mathcal{N}(0, \sigma_{\text{lvl}}^2)$（绝对价格水平） | `price_level_shift_std = 0.04` 元/kWh |
| 逐时高斯噪声 | 打破规则分时平台，模拟现货连续竞价形态 | `hourly_noise_std_max = 0.035` 元/kWh |
| 正向尖峰脉冲 | 每个小时以概率 $p_{\text{spike}}$ 叠加正向尖峰（幅度与价差尺度成正比） | `spike_prob = 0.01`，`spike_magnitude_mult = 0.8` |
| 价格下限保护 | 最终电价做下界截断 $\max(\tilde{p}_t, p_{\min})$，防止无限深负值非物理发散 | `min_price_floor = -0.20` 元/kWh |

离线先导样本与覆盖集构建采用“固定网格 + 常规随机（75%）+ 宽压力随机（25%）”混合策略（`wider=True` 时把 `spread_gamma_std`、`midday_depth_scale` 等适度放大以覆盖更极端的形态组合）；独立测试集严格使用**独立随机种子**（`seed + 999`）生成，与离线训练先导样本不共享曲线。

### 13.4 离线极点挖掘与子模 L1 归一化覆盖贪心精选

**候选策略极点库（Candidate Pool）**：多面体线性规划的最优解必然出现在可行域顶点（极点）上。因此对每组代表日，先用随机扰动价格批量求解 LP（复用预建稀疏约束矩阵 `_build_lp_matrices`，只替换目标向量 $c_{\text{obj}} = -(p_t)$ 或按内部符号约定）并收集去重后的 `(c, d)` 最优轨迹顶点；默认每组先导规模 `n_train = 400`，候选去重后每组成分池规模实测约为 **370** 个唯一候选策略（`port_candidate_counts = [370, 370, 370, 370]`）。同时从中采样 `cover_size = 3,000` 条独立价格曲线（75% 常规 + 25% 宽压力），计算候选策略收益矩阵 $R_{ik} = p_i^\top w_k$。

**子模 L1 归一化覆盖目标**：若直接最大化平方覆盖或简单取最大单策略均值，贪心会优先挑“高价区间极强但低价/亏损区间表现差”的单一风格策略，而忽略对中低收益样本的安全托底。本模块将覆盖集每个样本 $i$ 的收益相对其候选池最优值 $v_i^* = \max_k R_{ik}$ 归一化并截断到 $[0,1]$（若某样本最优值非正则取 0 处理）：

$$
r^{\text{norm}}_{ik} = \operatorname{clip}\!\left(\frac{R_{ik}}{v_i^*},\, 0,\, 1\right) \quad (v_i^* > 0),
$$

并定义子集 $S \subseteq \{1,\dots,M\}$（$|S| = K - 1$，另 1 席固定留给全零闲置策略）的**归一化覆盖函数**：

$$
F(S) = \sum_{i=1}^{C} \min\!\left(1,\; \max_{j \in S} r^{\text{norm}}_{ij}\right).
$$

**命题 13.2（单调非减子模性与贪心 $(1-1/e)$ 覆盖保证）**：$F(S)$ 是非负、单调非减的子模函数（覆盖函数的线性正组合）。根据 Nemhauser–Wolsey–Fisher 经典定理，标准贪心算法每步选择边际增益 $\Delta(j\mid S) = F(S \cup \{j\}) - F(S)$ 最大的策略 $j$，所得 $K-1$ 元集合 $S^{\text{greedy}}$ 满足

$$
F(S^{\text{greedy}}) \;\ge\; \left(1 - \frac{1}{e}\right) F(S^*) \;\approx\; 63.2\%\, F(S^*),
$$

其中 $S^*$ 是最大化同一覆盖函数 $F$ 的全局最优 $(K-1)$ 子集。

> **理论表述红线（严格区分）**：$(1 - 1/e)$ 是**离线选择支柱子集时、对覆盖目标函数 $F(S)$ 自身的组合优化近似保证**；它**不是**“任意新价格曲线上 $V_{\text{env}}(p)$ 相对 $V_{\text{MILP}}(p)$ 的收益缺口上界保证”。因为子模最大化是在离散候选池和归一化截断目标上定义的，而样本外收益缺口取决于新价格曲线对应的最优顶点是否被支柱集覆盖。
> 因此本项目在 README 和输出中**只实测报告样本外真实收益缺口分布（均值、中位数、P95、最大缺口）**，绝不把 $(1-1/e)$ 包装成样本外收益精度承诺。

**计算复杂度**：离线精选只需对收益矩阵做元素级比较与加法（$O(K \cdot C \cdot M)$），无需二次规划；在线评估对 $N$ 条曲线按块（`chunk_size=8192`）做预分配 `buf` 与 `np.dot(P_chunk, W.T)`（BLAS 优化的矩阵乘），再取 `argmax`/`max` 即得到策略索引与包络收益。实测在共享 4 个代表日基准电价曲线（各季基准曲线在 `1e-12` 精度内一致）时，离线建库与子模精选总初始化耗时仅约 **`3.61` 秒**（一次性成本，不在在线评估计时内）。

### 13.5 财务桥接：首年毛收益比映射与辅助电费物理解耦

要把代表日重排收益映射到 15 年全投资财务指标（NPV、IRR、回收期、CVaR），本引擎不直接复用 `FastEnsembleEngine` 的单一电价水平乘数（因为固定轨迹在极端价差压缩下首年毛收益比可能小于 0，且辅助电费不能乘以负比值变成负收入），而是实现子类桥接器 `_ReoptFinancialBridge(FastEnsembleEngine)`：

- **中性基准年毛收益归一**：先算各代表日基准分时电价的 LP 毛收益 $r^{\text{base}}_g$ 与天数权重 $D_g$（春夏秋冬天数权重之和严格为 365），得到代表日加总基准年毛收益

  $$
  G_{\text{neutral,LP}}^{\text{reopt}} = \sum_{g=1}^{G} D_g \, r^{\text{base}}_g.
  $$

  在本预设下（电价按日恒定且日末 SOC 严格闭合，各日 LP 独立无跨日耦合），该值等于 **`362,072.807` 元/年**，与原版全年逐时物理仿真首年毛收益 `g_base_physical_y1` **相对偏差为 `-0.0%`**（精确一致）。若用户自定义跨日交替分时电价，模块在 `summary` 中输出 `port_representative_day_vs_annual_lp_bias_pct` 如实披露代表日近似偏差。

- **首年重排与固定轨迹年毛收益**：
  - 自适应重排情景：$G_{\text{env},s} = \sum_{g=1}^{G} D_g \, V_{\text{env},g}(p_{g,s})$；
  - 固定轨迹情景：$G_{\text{fix},s} = \sum_{g=1}^{G} D_g \, p_{g,s}^\top w^{\text{fix}}_g$（允许小于 0，硬亏不止损的真实后果如实呈现）；
  - 相对基准中性毛收益比值：$\rho^{\text{env}}_s = G_{\text{env},s} / G_{\text{neutral,LP}}^{\text{reopt}}$，$\rho^{\text{fix}}_s = G_{\text{fix},s} / G_{\text{neutral,LP}}^{\text{reopt}}$。

- **第 $j$ 个运行年（$j=1,\dots,T_{\text{op}}$）现金流逐项公式**（与 `evaluate_from_gross_ratio` 源码一致）：
  - 毛收益缩放项：$\mathrm{Rev}_{s,j}^{\text{gross}} = \mathrm{Gross}^{\text{base}}_j \cdot \rho_s \cdot \pi_j \cdot f_j$；
  - 辅助电费项（按情景平均电价倍率 $a_s = \bar{p}_s / \bar{p}_{\text{base}}$ **独立缩放**，与收益比值 $\rho_s$ 解耦，防止负收益比值把电费“乘”成负成本）：$\mathrm{Aux}_{s,j} = \mathrm{Aux}^{\text{base}}_j \cdot a_s \cdot \pi_j \cdot f_j$；
  - 运维项（按基准配置造价与运维率计算，不随收益比值缩放）：$\mathrm{OM}_{s,j} = C_0 \cdot \mathrm{OM}_{\text{rate}} \cdot (1 + g_{\text{OM}})^{j-1} \cdot f_j$；
  - 净现金流（业主分成比例 $\alpha_{\text{share}}$、残值率 $r_{\text{res}}$）：
    $$
    \mathrm{CF}_{0,s} = -C_0,\qquad \mathrm{CF}_{j,s} = \alpha_{\text{share}}\,\mathrm{Rev}_{s,j}^{\text{gross}} - \mathrm{Aux}_{s,j} - \mathrm{OM}_{s,j} \quad (+C_0 r_{\text{res}} \text{ 于末年 } j=T_{\text{op}}).
    $$

  其中 $\pi_j = \left(\frac{1 + \text{tariff\_escalation}}{1 + g_{\text{base\_price}}}\right)^{j-1}$、$f_j$ 为运行年天数占比折算。之后直接调用 `FastEnsembleEngine` 原生的 `_paybacks_both_stream`、`_compute_irr_all`、`_summarize` 计算 NPV、IRR、静动态回收期、PI 与 CVaR95。

- **中性零误差验证（单测锁定）**：当 $\rho = 1.0, a = 1.0$（即中性基准），桥接器计算出的 15 年 NPV 为 **`1,119,051.05001287` 元**，与 `FastEnsembleEngine.evaluate_factors({"price_level_mult": 1.0})` 的差精确为 **`0.0` 元**（单测另覆盖 $\rho = 0.8, 1.0, 1.2$ 倍与原版在纯电价水平乘数下逐分一致）。

### 13.6 双层充分保本认证（Sufficient Solvency Certification）

**定义**：对年度情景，若全周期净现值 $\mathrm{NPV} \ge 0$ 称该情景“保本”。记固定其他中性财务参数下，首年基准缩放毛收益 $G$ 与 NPV 的关系（NPV 对正首年毛收益 $\rho$ 严格单调递增，因 $\alpha_{\text{share}} > 0$、折现现金流线性正系数）。用二分法在财务桥上解方程 $\mathrm{NPV}(G^*) = 0$（30 轮二分），得到**毛收益保本临界线** $G^*$。

在本预设中性财务参数下实测：
$$
G^* = 182{,}027.10 \text{ 元/年}, \qquad |\mathrm{NPV}(G^*)| = 0.0024 \text{ 元（二分数值残差）}.
$$

**定理 13.3（充分保本认证定理）**：对任一电价形态情景 $s$，若自适应包络年毛收益满足
$$
G_{\text{env},s} \ge G^*,
$$
则在同一财务模型下，真实 MILP 最优重排的年毛收益 $G_{\text{MILP},s} \ge G_{\text{env},s} \ge G^*$，从而必有
$$
\mathrm{NPV}_{\text{MILP reopt},s} \ge 0.
$$
**证明**：由定理 13.1，包络年毛收益是 MILP 年毛收益的逐情景保守下界（$G_{\text{env},s} \le G_{\text{MILP},s}$），故 $G_{\text{env},s} \ge G^*$ 蕴含 $G_{\text{MILP},s} \ge G^*$；又 NPV 随正系数毛收益单调非减，故 $\mathrm{NPV}_{\text{MILP},s} \ge \mathrm{NPV}(G^*) = 0$。$\blacksquare$

**为什么叫“充分”而非“充要”**：$G_{\text{env},s} < G^*$ 只说明**包络保守下界不足以证明保本**，并不代表真值 $G_{\text{MILP},s} < G^*$（因为包络本身可能有正的下界缺口，低估了该情景的真实盈利能力）。如果把“包络未通过认证”一刀切等同于“亏损止损”，会误杀部分真盈利机会！

`run_tiered_solvency_screening` 用“**包络亚微秒粗筛 + 临界样本精确 LP 复核**”量化这一效应（注意该复核函数为追求千级样本快速统计采用 `solve_lp` 正则口径精算临界项，并在函数 docstring 中说明；严格 MILP 互斥样本验证见模块 `DayLPModel` 与对账单测）：

- 包络充分认证样本（`G_env >= G*`）：**零 LP 求解直接放行**。实测价差压缩波动加剧（`spread_gamma_std = 0.35`）的 20,000 个合成压力演示样本中：
  - 免 LP 直接认证通过率 = **`99.95%`**；
  - 对认证样本随机抽取 60 个用 LP 复核 NPV，**误保本次数 = 0 次**（复核样本最小 NPV = `553,490.75` 元，与定理 13.3 一致）；
- 剩余未认证临界样本（本例仅 **10 个**，占 0.05%）全部做精确 LP 复核：其中 **6 个（60.0%）真值 NPV ≥ 0** 被成功“救回”——证明若对未通过包络粗筛者一刀切砍掉，会错杀 60% 的临界真盈利机会；
- 同一批情景下，**固定轨迹策略的真实 LP/毛收益保本通过率仅为 `71.43%`**，远低于包络重排的灵活性水平。

### 13.7 吞吐计时公平协议、冻结实测汇总与适用边界

**1. 公平比较基线与计时协议（防“忽悠”三条红线）**
- **基线是“预建矩阵的快速 LP”，不是慢速重建 LP**：基线 `DayLPModel.solve_lp` 在建模时一次性用 `scipy.sparse` 构建好约束矩阵 $A_{\text{eq}}, b_{\text{eq}}, A_{\text{ub}}, b_{\text{ub}}$ 和变量上下界，每次新电价只替换目标向量后调用 `scipy.optimize.linprog(method="highs")` 做单代表日 LP。4 个代表日各计时多轮取均值后求和，单情景（4 代表日合计）LP 重排基线实测约 **`16.997 ms`**（每季代表日约 `3.7–4.7 ms`）。基线已经是同粒度下工程上最快的 LP 用法，因此 **18,270× 加速完全不是靠“挑一个慢的基线”刷出来的**。
- **计时口径只含纯矩阵重排计算**：吞吐基准预生成 `200,000` 条独立随机价格曲线分块池（模拟流式到来并循环扫描累计满 `1,000,000` 个情景），计时区间内**只做包络矩阵乘法与取最大**，不把随机数生成算进包络时间；连续独立跑 3 趟取稳态最小墙钟（`min_of_3`，避免操作系统调度毛刺）得 **`0.9304` 秒**。
- **串行外推口径透明**：1,000,000 情景若用串行预建矩阵 LP 求解，外推耗时为 $10^6 \times 16.997\text{ ms} = 16{,}997.246\text{ 秒} = \mathbf{4.7215\text{ 小时}}$；同粒度实测加速比 $= 16{,}997.246 / 0.9304 = \mathbf{18{,}269.66\times}$。
  - **离线吞吐与网页吞吐计时差异说明**：吞吐墙钟是机器实时物理时间测量，受 CPU 瞬时负载、涡轮频率和操作系统调度影响。冻结基准脚本在独占 CPU 下测得 **18,269.66×（0.9304 s）**；README 图 48 的真实网页浏览器截图（第 11 页按钮实跑）在网页服务多标签运行环境下测得 **15,665×（0.9409 s）**。两组数值都是真机实跑，差异纯粹来自计时环境负载，而非模型或算法改动；精度、物理残差与财务指标在两者间**逐位一致**。包络耗时随支柱数 $K$ 近似线性增长，受控 $K$ 扫描（固定测试集 `n_test_per_group=50`）覆盖 $K=12\dots48$：

| 支柱策略数 $K$ | 受控测试平均相对缺口（%） | 单情景包络矩阵耗时（µs） | 该轮实测加速比（倍） |
| ---: | ---: | ---: | ---: |
| 12 | 4.2574 | 0.5973 | 28,455.89 |
| 16 | 3.7959 | 0.7041 | 24,139.78 |
| 20 | 3.7279 | 0.6970 | 24,384.53 |
| 24 | 3.3600 | 0.7902 | 21,510.34 |
| 28（默认） | 3.1078 | 0.7415 | 22,922.59 |
| 32 | 3.1078 | 1.0885 | 15,615.04 |
| 40 | 2.7988 | 1.1456 | 14,837.01 |
| 48 | 2.6331 | 1.4575 | 11,661.75 |

> 注：上表“该轮实测加速比”是 $K$ 扫描循环内逐个 $K$ 测量包络耗时并与同轮 LP 基线比值的结果；顶部 headline 加速比 `18,269.66×` 来自一站式主测试（`n_scen_throughput = 1,000,000`、预热取 3 次最小墙钟）的单次正式记录。两者计时批次不同，如实分开标注。

**2. 样本外精度与尾部缺口的诚实披露（金标准 MILP）**

在完全独立于训练先导与覆盖集的种子下（常规独立测试 200 点 + 极端压力独立测试 200 点）：

| 精度指标（相对 `solve_milp_exact` 严格互斥最优） | 常规独立测试集（N=200） | 极端压力独立测试集（N=200） |
| --- | ---: | ---: |
| 精选包络平均相对缺口 | **3.1078%** | **4.2725%** |
| 精选包络中位相对缺口 | **1.2228%** | **1.8091%** |
| 精选包络平均绝对缺口（元/日） | **36.49**（中位绝对缺口 **12.23**） | **47.96**（中位绝对缺口 **18.72**） |
| 精选包络 P95 相对缺口 | **13.88%** | **19.79%** |
| 精选包络最大相对缺口 | **24.16%** | **44.76%** |
| 未剪枝全候选池包络平均相对缺口 | **1.4648%** | **1.6876%** |
| 固定轨迹相对 MILP 的 MAPE | **42.28%**（最大误差 137.28%） | **59.84%**（最大误差 149.49%） |
| 真值 MILP 相对中性日 LP 毛收益增幅（Jensen 凸性红利） | **+9.21%**（真值 MILP 日均 1,083.34 元 vs 中性 991.98 元） | **+11.91%**（日均 1,110.14 元） |
| 包络下界违例次数 | **0** | **0** |

**为什么中位数只有 1.22%，平均缺口却有 3.11%？**
包络缺口的分布是**高度右偏的“尖峰长尾”分布**（见图 48 右下 Violin 图）：多数电价形态只是价差与峰位的平滑变化，精选 28 个支柱已能精确覆盖，缺口接近 0；但逐时高斯噪声（`hourly_noise_std_max=0.035`）偶尔会打乱某两个时段的价差排序，使 LP 最优解切换到某个“跨时段非对称配对”的离散新顶点——若这个特定配对不在 $K=28$ 的精选支柱里，该单个样本就会出现 10%–25% 的缺口，拉高整体算术平均值。
这也解释了为什么全候选池（`K≈370`）平均缺口只有 1.46% 而精选 28 个支柱后为 3.11%：工程上用 **约 1.65 个百分点的额外平均缺口** 换取了支柱数减少 92%（370 → 28）与超亚微秒级吞吐。用户若对特定精细场景要求更小缺口，可增大 `--k-keep`（如 40–48）或调低噪声参数。

**3. 为什么自适应重排的平均 NPV 和 P(NPV<0) 优于中性基准？—— Jensen 凸性红利**

实测 100,000 个年度合成情景（代表日按季权重加总后重复 15 年现金流映射）：
- 自适应重排 15 年 NPV 均值 = **`1,258,579.01` 元（125.86 万）**，高于中性基准单点 NPV **`1,119,051.05` 元（111.91 万）**；
- 重排平均首年毛收益 = **`384,521.66` 元**，高于中性基准 **`362,072.81` 元**（+6.2%），平均日等效满充满放次数 EFC 为 **`1.6469`**（基准为 `1.60`）；
- 固定轨迹不止损的 NPV 均值跌至 **`286,232.40` 元（28.62 万）**，CVaR95 为 **`-599,826.06` 元（-60.0 万）**，`P(NPV<0)` 高达 **`24.90%`**；自适应重排下 `P(NPV<0)` 实测为 **`0.00%`**（样本内 0 次，CVaR95 为 **`+673,458.39` 元**）。

**机理不是“模型凭空造钱”，而是凸函数期望性质（Jensen 不等式）**：对固定可行域 $\mathcal{F}$，最优毛收益 $V(p) = \max_{x\in\mathcal{F}} p^\top w(x)$ 是价格向量 $p$ 的**支撑函数（一组线性函数逐点上确界）**，因此 $V(p)$ 关于 $p$ 是**凸函数**。只要扰动包含正尖峰脉冲与午间深谷（价格波动率增大），只要存在像重排策略这样能随形态自由切换充放配对（且含 0 收益闲置保底）的机制，就有

$$
\mathbb{E}_p\!\left[V(p)\right] \;\ge\; V\!\left(\mathbb{E}[p]\right).
$$

日内择时“把坏价格波动变成低充高放机会”的选择权本身具有期权（real option）价值；固定轨迹放弃了这份灵活择时权，所以在均值回归对称扰动下只有下行没有上行。强调边界：这只是给定合成扰动分布下的模型内期权价值度量，**不构成真实电价分布下收益承诺**。

**4. 适用边界与假设清单（README 与本节同步）**
1. **负荷协同边界**：当前 `AdaptiveReoptEngine` 仅支持纯分时/上网套利（`load.enabled=False`），开启负荷时模块与网页主动抛出 `ValueError` / 显示警示并暂停计算，绝不静默丢弃负荷伪造结果；
2. **代表日粒度与跨日独立假设**：默认 `season` 4 个季节代表日（可切 `month` 12 个月代表日），权重为各季/月真实天数（总和 = 365）；假设日末 SOC 回到初始值、无跨日连续套利转移（对电价按日重复的分时预设严格成立，偏差 `0.0%`）；
3. **15 年情景映射口径**：将 1 年随机价格形态抽样后的首年毛收益比 $\rho_s$ 按现金流桥外推至整个 15 年测算期（即假设该情景首年形态比代表全周期价格形态的相对水平，未做逐年价格路径非马尔可夫演化模拟），IRR/回收期/NPV 为该映射口径下的模型估算值，模型指标以实际运行为准；
4. **合成扰动非实录统计**：所有 `PricePerturbationConfig` 参数为教学与压力测试用合成演示参数，未拟合任何电力交易中心历史现货价格分布；用于真实项目投标前，应替换为当地现货或中长期结算电价历史序列做校准；
5. **离线成本摊销**：包络的万倍级吞吐指的是**离线建好支柱库之后的在线重排阶段**；首次离线建库 + 子模精选约需 3.6–10 秒（视 $K$ 与代表日组数而定），在需要评估成千上万情景时该一次性成本可忽略不计，但若只对单条曲线算一次，直接跑一次 MILP/LP 更直接。
---

## 14. 片段重组束搜索精调引擎（`beam_recompose.py`）数学定理、机制辨析与边界

### 14.1 问题定位：纯包络的“缺口高原”与结构稀疏瓶颈

设第 \(g\) 个代表日组的 LP/MILP 可行策略多面体为 \(\mathcal{F}_g\)。离线极点挖掘与子模 L1 覆盖精选得到 \(K\) 个物理可行支柱（默认 \(K=28\)，含闲置零策略），构成包络矩阵 \(\mathcal{W} = \{w_1,\dots,w_K\}\)，其中每个 \(w_k = (d_k - c_k)\in\mathbb{R}^{T}\) 是净放电向量，\(W \in \mathbb{R}^{K\times T}\)。

纯包络在线策略为 \(\hat{k}(p) = \arg\max_{1\le k\le K} p^\top w_k\)，即**整段照搬单一最优支柱**。样本外实测表明：将 \(K\) 从 28 增到 48，常规平均缺口仅从 `3.1078%` 缓降至 `2.63%`（且存在大量 \(K=32\) 与 \(K=28\) 缺口完全相同的样本）；而把所有离线候选极点（约 370 个/组）全部放入候选池，平均缺口立即降到 `1.46%`。

这说明纯包络的精度瓶颈**不是支柱之间插值不够细**，而是：**少量稀有结构跳变价格样本所需的关键局部充放结构，根本没有被压缩进 \(K=28\) 个整柱代表中**。如果增大 \(K\) 到数百个整柱，矩阵乘吞吐的优势就会被稀释；若允许把不同支柱的局部片段拼接起来，则不必扩大在线矩阵乘维度即可恢复关键局部结构。

### 14.2 两个看似美好但被真实实验证伪的方向（负面结果如实披露）

在正式采用片段束搜索之前，本项目用同一批样本（200 常规 + 200 压力合成价格，MILP 金标准，种子与 13 章一致）严格检验了两个“直觉上应该有效”的非线性精调方向，二者均被实测证伪，特此公开以避免后续重蹈覆辙：

#### 方向 A：Top-M 支柱凸包内点插值（Halton 单纯形权重 + 消去收益局部搜索）——收益为零级微增，机理上不成立

设想在纯包络收益最高的前 \(M\) 个支柱的凸组合 \(\bar{x} = \sum_{m=1}^{M}\lambda_m x_m\)（\(\lambda_m\ge 0,\ \sum_m\lambda_m=1\)）附近，用确定性 Halton 低差异序列采样单纯形权重，再配合消除同时充放的非线性映射搜索更高收益。同时充放消除公式（与 `_eliminate_simultaneous` 数学等价）为：
\[
\bar{c}_t' = \max\!\left(\bar{c}_t - \frac{\bar{d}_t}{\eta_c \eta_d},\ 0\right), \qquad
\bar{d}_t' = \max\!\left(\bar{d}_t - \eta_c\eta_d\,\bar{c}_t,\ 0\right).
\]
（说明：与 `adaptive_envelope.py` 中 \(\Delta s = \eta_c c - d/\eta_d\) 守恒式严格一致：同时减少电池侧能量 \(\delta\)，等价于减少充电 \(\delta/\eta_c\) 与减少放电 \(\eta_d \delta\) 需保持 \(\eta_c \delta_c = \delta_d / \eta_d\)，即 \(\delta_c = \delta_d / (\eta_c\eta_d)\)。）

8 档参数网格实测：常规平均缺口仅从 `3.1078%` 微降至 `3.0683%`（几乎无改善），单情景耗时却升至 `64–142 µs`。

**根因（线性规划基本定理）**：原目标是线性函数 \(p^\top (d - c)\)，线性函数在凸组合上的取值满足
\[
p^\top \sum_{m=1}^M \lambda_m (d_m - c_m) = \sum_{m=1}^M \lambda_m \big(p^\top w_m\big) \le \max_{m} p^\top w_m.
\]
即**任何凸组合内点在消去前的线性点积收益，数学上都不可能超过最优顶点**；而事后消去只是为了消除凸组合引入的非物理同时充放（部分修复损耗，且 \(\eta_c\eta_d<1\) 时消去会改变总量结构），并不能让凸组合突破其支撑顶点的上界。**因此，在凸组合内部做插值融合不是正确的搜索空间。**

#### 方向 B：覆盖目标上的离线 1-swap 交换精炼——优化集内目标上升，独立样本外反而过拟合恶化

另一直觉是对子模贪心选出的 \(K\) 支柱做局部交换精炼：每次找出未入选候选 \(a\) 与已入选支柱 \(b\)，若替换后覆盖函数 \(F(S)\)（L1 覆盖收益和）严格增大则执行 1-swap。实测结果：

- 覆盖集上 \(F(S)\) 确实提升了，但幅度极小（4 组交换 7–10 次，目标值仅增加 `0.026%–0.092%`）；
- **独立样本外常规平均缺口反而从 `3.1078%` 恶化至 `3.3160%`**；压力平均缺口仅从 `4.2725%` 微动到 `4.2398%`。

这直观展示了**组合优化中的过拟合**：贪心初选已经在同一覆盖集上做足了局部最优搜索，继续在固定有限训练集上做 1-swap 只会把有限的 \(K\) 个名额从“代表罕见但重要的极端结构”挪去“微调常见模式的边际覆盖”，损害了未见样本的泛化能力。**因此正式版不采用 1-swap，保留原生 `(1-1/e)` 近似保证的子模贪心精选结果。**

### 14.3 核心算法：片段重组分桶束搜索（Fragment Recomposition Bucketed Beam Search）

#### 14.3.1 片段空间构造：局部可组合、物理性质逐块继承

把时间轴 \([0, T)\) 等分为 \(B\) 个时间块（默认 \(B=8\)，对 \(T=24\) 小时逐时模型即每块 \(3\) 小时），边界为 \(0 = \tau_0 < \tau_1 < \dots < \tau_B = T\)。

束搜索的候选片段**不是任意插值向量，而是严格取自单一物理可行支柱的连续子段**。在第 \(b\) 块（\(b=0,\dots,B-1\)）上，我们允许从 \(K\) 个支柱中任选第 \(k_b\) 个支柱的块内片段 \((c^{(k_b)}[\tau_b:\tau_{b+1}],\, d^{(k_b)}[\tau_b:\tau_{b+1}])\)。

**命题 1（块内物理性质继承）**：任意从单一物理可行极点截取的连续片段，自动满足：
- 功率上下限 \(0 \le c_t \le P_{\max}\)、\(0 \le d_t \le P_{\max}\)；
- **严格充放互斥** \(c_t \cdot d_t = 0\)（因为原极点 \(k_b\) 本身无同时充放，截段不引入新的非零项）；
- 非负性 \(c_t, d_t \ge 0\)。

因此整条拼接轨迹**不需要任何事后消去或投影修补**，互斥与功率约束是**按构造严格成立**的（浮点残差仅为机器精度 `0.0`）。

#### 14.3.2 跨块耦合约束与离线片段常数预计算

拼接唯一需要跨块传递的状态是**储电能量（SOC）与累计日直流放电预算**。

对第 \(b\) 块的每个支柱 \(k\)，离线一次性预计算（只读数组，在线零 `cumsum`）：
\[
\Delta s_{b,k}(u) = \sum_{j=\tau_b}^{\tau_b+u-1} \left(\eta_c c^{(k)}_j - \frac{d^{(k)}_j}{\eta_d}\right), \qquad u = 1,\dots,\tau_{b+1}-\tau_b
\]
及其四个片段常数：
\[
m^{\min}_{b,k} = \min_u \Delta s_{b,k}(u), \qquad
m^{\max}_{b,k} = \max_u \Delta s_{b,k}(u), \qquad
m^{\mathrm{end}}_{b,k} = \Delta s_{b,k}(L_b), \qquad
B^{\mathrm{dis}}_{b,k} = \sum_{j=\tau_b}^{\tau_{b+1}-1} \frac{d^{(k)}_j}{\eta_d},
\]
以及预计算的片段点积常数 \(W^{\mathrm{rev}}_{b,k} = \sum_{j=\tau_b}^{\tau_{b+1}-1} p_j (d^{(k)}_j - c^{(k)}_j)\)（在线仅用 \(K\times L_b\) 的切片外积平移 \(p_{\mathrm{blk}}^\top D_b - p_{\mathrm{blk}}^\top C_b\) 一次算全 \(K\) 个候选块收益）。

若进入第 \(b\) 块的候选束状态 \(r\) 具有起始 SOC \(s^{\mathrm{cur}}_r\) 和累计电池侧放电量 \(Q^{\mathrm{cur}}_r\)，则拼接支柱 \(k\) 后：
\[
s^{\mathrm{path}}_u = s^{\mathrm{cur}}_r + \Delta s_{b,k}(u), \qquad
s^{\mathrm{path}}_{\min} = s^{\mathrm{cur}}_r + m^{\min}_{b,k}, \qquad
s^{\mathrm{path}}_{\max} = s^{\mathrm{cur}}_r + m^{\max}_{b,k}.
\]
利用外广播平移 \(s^{\mathrm{cur}}_r[:,None] + m^{\min}_{b,k}[None,:]\) 即可一次性完成全部 \((N_{\mathrm{cand}} \times K)\) 条扩展路径的**严格硬过滤**（无需逐条循环模拟 SOC）：
1. **块内全程 SOC 上下限**：\(s^{\mathrm{path}}_{\min} \ge E_{\min} - \varepsilon_{\mathrm{soc}}\) 且 \(s^{\mathrm{path}}_{\max} \le E_{\max} + \varepsilon_{\mathrm{soc}}\)（代码容差 \(\varepsilon_{\mathrm{soc}} = 10^{-9}\) kWh）；
2. **日直流放电预算**：\(Q^{\mathrm{cur}}_r + B^{\mathrm{dis}}_{b,k} \le Q_{\max}^{\mathrm{daily}} + \varepsilon_Q\)（\(\varepsilon_Q = 10^{-9}\)）；
3. **日末 SOC 严格闭合（最后一块专用约束）**：进入最后一块时额外要求 \(s^{\mathrm{cur}}_r + m^{\mathrm{end}}_{B-1,k} = s_{\mathrm{init}} \pm \varepsilon_{\mathrm{term}}\)（代码取 \(\varepsilon_{\mathrm{term}} = 10^{-8}\) kWh，以兼顾严格闭合与 \(10^{-16}\) 级浮点累加误差）。

#### 14.3.3 SOC 均匀网格状态合并（Bucketing）与剪枝

仅按累计点积收益取 Top-\(M\) 的传统束搜索存在**严重短视**：大量最优前缀会把 SOC 推向同一个极端位置（例如都早早充满到 90%），导致后续块只能放不能充，而真正好的策略需要保留不同的“SOC 位置多样性”。

本算法采用**状态网格合并（近似动态规划的状态聚合，Value Function Approximation 的离散网格形式）**：
- 将 SOC 区间 \([E_{\min}, E_{\max}]\) 均匀划分为 \(N_{\mathrm{bucket}}\) 个桶（默认 `n_buckets = 128`，桶宽 \((E_{\max}-E_{\min})/128\)）；
- 对每条通过硬过滤的候选路径 \(q\)，计算其块末 SOC \(s^{\mathrm{end}}_q = s^{\mathrm{cur}}_q + m^{\mathrm{end}}_{b,k_q}\) 所属桶号 \(\beta_q = \min(N_{\mathrm{bucket}}-1, \lfloor (s^{\mathrm{end}}_q - E_{\min})/\Delta E_{\mathrm{bucket}}\rfloor)\)；
- 在每个桶内，仅保留按**累计已实现毛收益 \(R^{\mathrm{acc}}_q\)** 排名前 \(k_{\mathrm{pb}}\) 条路径（默认 `k_per_bucket = 1`），不同 SOC 桶之间互不挤占名额！

这一步不需要给收益加上人工影子价格 \(\alpha \cdot s_{\mathrm{end}}\) 修正——早期原型曾引入 VFA 影子价格 \(\alpha\)，实测在桶隔离后 \(\alpha \in \{0.0, 0.8, 1.0\}\) 输出逐位相同（因为桶间名额已被硬隔离，同桶内候选末态 SOC 仅差 \(\le\) 桶宽 \(\Delta E\)，线性收益主导排序）。**正式版删去了这个多余超参，保持参数极简透明。**

为什么分块数 \(B\) 存在甜点而非越大越好？实测对比发现：当 \(B=24\)（每小时切一块）时，束搜索仍要对未来十几个小时的尖峰结构做跨块剪枝，而桶内排序只看**已实现累计收益**（无未来价格前瞻估值），导致跨块短视误差累积，常规缺口均值回升到 `1.23%`、胜出纯包络占比跌至约 `61%`。而在 **\(B=8\)（3 小时块）** 下，每个片段块内部已经是一个完整、物理合理的“微充放循环”，跨块状态耦合数量适中，精度与延迟同时处于最优点。

#### 14.3.4 纯包络显式严格保底（Envelope Floor Fallback）

束搜索在有限桶宽与有限柱数下属于启发式动态规划，理论上仍可能对个别罕见价格曲线产生低于最优单柱的拼接结果。为此，正式算法在返回前强制执行一步**显式点积比较保底**：

1. 计算纯包络最优策略点积收益 \(V_{\mathrm{env}}(p) = \max_{1\le k\le K} p^\top w_k\)；
2. 对束搜索最终拼接得到的轨迹 \((c^{\mathrm{beam}}, d^{\mathrm{beam}})\)，用原始价格直接计算点积 \(V_{\mathrm{beam}}^{\mathrm{raw}}(p) = p^\top (d^{\mathrm{beam}} - c^{\mathrm{beam}})\)（不信任中间累加值，防止浮点误差）；
3. 仅当 \(V_{\mathrm{beam}}^{\mathrm{raw}}(p) > V_{\mathrm{env}}(p)\)（严格大于）时采纳束搜索轨迹并置 `used_beam=True`；否则**原样返回纯包络最优支柱** \((c_{\hat{k}}, d_{\hat{k}})\) 并置 `used_beam=False`。

### 14.4 三大可证明性质（定理表述与证明）

#### 定理 1（严格双侧夹逼与物理可行性定理）

对任意价格向量 \(p \in \mathbb{R}^T\)，设 `solve_milp_exact(p)` 的严格互斥全局最优值为 \(V_{\mathrm{MILP}}(p)\)，纯包络最优值为 \(V_{\mathrm{env}}(p)\)，则正式算法 `solve_day(p)` 的输出 \((c, d)\) 恒满足：

\[
V_{\mathrm{env}}(p) \;\le\; p^\top (d - c) \;\le\; V_{\mathrm{MILP}}(p),
\]
且 \((c, d)\) 严格物理可行：满足充放功率上限、严格充放互斥 \(c_t d_t = 0\)、SOC 上下限、日直流放电预算、首尾 SOC 闭合（残差 \(< 10^{-7}\) kWh）。

**证明**：
- **左侧不等式**：由 14.3.4 保底规则，算法返回值要么是点积严格超过 \(V_{\mathrm{env}}(p)\) 的束搜索轨迹，要么直接就是取得 \(V_{\mathrm{env}}(p)\) 的物理可行支柱本身，故返回值点积 \(\ge V_{\mathrm{env}}(p)\) 恒成立。
- **右侧不等式**：因为返回轨迹 \((c,d)\) 满足 MILP 的全部物理约束（命题 1 保证功率与互斥；14.3.2 三步硬过滤保证 SOC、日预算与末态闭合；若回退到包络支柱，由包络构造亦满足全部约束），故 \((c,d)\) 是 MILP 问题 \(\max_{(c,d)\in\mathcal{F}_{\mathrm{MILP}}} p^\top(d-c)\) 的一个**合法可行解**。全局最优解的目标值不小于任何可行解的目标值，故 \(p^\top(d-c) \le V_{\mathrm{MILP}}(p)\)。\(\blacksquare\)

**推论（零高估财务承诺）**：与纯包络一样，片段束搜索输出的收益永远不会超出严格互斥 MILP 的真实物理上限，不会犯“放松互斥 LP 高估收益”或“负电价下正则消去次优/虚高收益”的错误；同时相对纯包络提供了单调不减的精度改进保证（逐样本 `V_beam >= V_env`，实测低于纯包络次数 = `0`）。

#### 定理 2（在线零求解器定理）

在线 `solve_day(p)` 的全部计算仅包含：实数向量点积（`BLAS gemv`）、浮点加减法、数组比较、分桶哈希整数化与 `np.maximum.at` / 排序操作，**不调用 `scipy.optimize.linprog`、`scipy.optimize.milp` 或任何迭代线性方程求解器**。

**证明**：直接由 `FragmentBeamRecomposer.solve_day` 源码的算子闭集可得；并由单元测试 `test_online_recomposition_calls_no_lp_or_milp_solvers` 在运行时用 `monkeypatch` 将 `DayLPModel.solve_lp` 与 `DayLPModel.solve_milp_exact` 替换为立即抛错的桩函数后，验证 `solve_day` 依然正常输出满足物理约束与下界的结果。\(\blacksquare\)

#### 定理 3（跨块状态递推等价性）

外广播偏移公式计算的块内 SOC 最小/最大值，与逐时递推 \(s_t = s_{t-1} + \eta_c c_t - d_t/\eta_d\) 的结果误差不超过双精度浮点累加误差（实测 \(< 10^{-12}\) kWh）。

**证明**：SOC 递推是关于初值的线性系统，对线性系统有 \(s_{t_0+u}(s_{\mathrm{start}}) = s_{\mathrm{start}} + \Delta s(u)\)（叠加原理），对 \(u\) 取 \(\min\) 与 \(\max\) 保持平移不变性。单元测试 `test_precomputed_block_offsets_exact_and_readonly` 与 `test_outer_broadcast_extrema_match_direct_concatenation` 对该恒等式做了数值级验证。\(\blacksquare\)

### 14.5 时间复杂度与内存开销

设时间轴长度为 \(T\)、分块数 \(B\)、每块平均长度 \(L = T/B\)、支柱数 \(K\)、状态桶数 \(N_{\mathrm{bucket}}\)、每桶保留数 \(k_{\mathrm{pb}}\)，单条候选路径的扩展数为 \(K\)：
- 离线预计算（每组一次）：读取 \(C, D \in \mathbb{R}^{K\times T}\)，累计计算 \(\Delta s\) 与块常数，时间 \(O(KT)\)，预计算内存 \(O(KT)\)（每个代表日组 K=28, T=24 时仅约几十 KB）；
- 在线单块扩展：每步束状态最多 \(N_{\mathrm{bucket}} \cdot k_{\mathrm{pb}}\) 个，扩展出 \(N_{\mathrm{bucket}} \cdot k_{\mathrm{pb}} \cdot K\) 个候选；SOC 极值与收益通过矩阵外广播计算，耗时 \(O(N_{\mathrm{bucket}} \cdot k_{\mathrm{pb}} \cdot K \cdot L)\) 的向量化浮点运算与 \(O(N_{\mathrm{bucket}} \cdot k_{\mathrm{pb}} \cdot K \log(N_{\mathrm{bucket}} k_{\mathrm{pb}} K))\) 的分桶排序；
- 默认 \(B=8, N_{\mathrm{bucket}}=128, k_{\mathrm{pb}}=1, K=28\) 时，每一步候选数仅 \(128 \times 28 = 3{,}584\) 条，全部 8 块合计约 \(2.87 \times 10^4\) 条候选向量操作——这就是纯 NumPy 在 **亚毫秒级（实测约 `0.6663` ms/日）** 完成精确物理可行重排的算术根源。

### 14.6 冻结基准实测汇总与适用边界（与 `docs/fragment_beam_benchmark.json` 逐字同源）

冻结口径：`two_charge_two_discharge` 预设（演示电价，1 MWh / 500 kW），`group_mode="season"`（4 季节代表日）、\(K=28\)、离线 \(n_{\mathrm{train}}=400\)、常规独立测试集每组 50 条（共 200 条，种子 `2026+999`）与极端压力独立测试集每组 50 条（共 200 条，种子 `2026+1554`）、年度 NPV 配对情景 \(N=10{,}000\)（种子 `2026`）。所有数值见 `docs/fragment_beam_benchmark.json` 与 README 图 49/50 对应表格。

适用边界（在包络既有边界之上补充）：
1. **同样的负荷边界**：与 `AdaptiveReoptEngine` 一致，仅支持 `load.enabled=False` 纯分时/上网套利；开启负荷协同直接抛 `ValueError`；
2. **时间均匀分块假设**：默认按时段索引均匀切 \(B\) 块，不随电价季节自动改变切点（因纯包络支柱本身已编码了季节性时段偏移）；若未来接入非平稳日内多模态电价，可考虑在峰段边界做自适应非均匀切分（列为后续方向）；
3. **逐样本不低于包络而非等于 MILP**：束搜索把平均缺口压缩了约三分之二以上，但它是**启发式近似算法**，对极少数结构极度罕见的样本仍会保留残余缺口（尾部 P95/最大缺口如实披露），需要绝对精确最优解的场景仍应直接调用 `solve_milp_exact`；
4. **墙钟耗时随硬件负载波动**：`beam_ms_per_day` 与 `milp_ms_per_day` 为同一次运行内的真实实测均值比，非理论外推；离线建库成本（含 LP 极点挖掘与对账用 MILP 求值）不包含在“在线单情景重排耗时”中，README 已明确标注。


### 14.7 全候选池参照的正确解读与样本规模敏感性（诚实边界实证）

在样本外对账中，本文同时给出了全候选包络池（离线训练库经过去重后保留的全部候选极点，本算例约 370 柱）做整柱 Top-1 评估的平均缺口（常规 `1.4648%`、压力 `1.6876%`，N=200 冻结集）。对此指标的正确解读包含三点：

1. **全候选池不是 MILP 数学上界，只是更大规模离散候选集**：全候选池同样只是离线训练生成的一批离散策略集合，其收益上界为 $V_{\text{full}}(p) = \max_{k \in \mathcal{P}_{\text{full}}} p^\top u_k \le V_{\text{MILP}}(p)$。它与 MILP 之间的差距正是“离线候选生成未覆盖测试点真实最优极点”的离散表示误差。
2. **全候选池与束搜索的差距随抽样样本规模存在正常波动**：全候选池含约 370 根完整物理可行柱，约为精选库 $K=28$ 的 13 倍，其覆盖能力天然强于 K=28 子集。在 N=200 冻结常规集上，束搜索平均缺口（`1.2006%`）恰好低于全候选池（`1.4648%`）；而在网页小样本独立运行（每组 20 个常规测试样本，共 80 条）的实测中，纯包络缺口为 `2.35%`、束搜索为 `1.17%`、全候选池为 `0.78%`——小样本下全候选池整柱照搬可以更低。这是完全正常的统计现象：全候选池拥有 13 倍候选基数，若某条测试曲线恰好接近训练集中的某根未精选柱，全候选池就能整柱命中，而束搜索只能在 28 根支柱的片段空间内重组。
3. **正确的工程评价维度是“紧凑表示下的缺口压缩率与单位存储效率”**：束搜索的离线片段库完全源自 K=28 精选支柱，在线不需要存储或遍历 370 根完整柱，只需在 $K \times B$ 量级的片段与 128 个桶的状态集上搜索。它以 K=28 紧凑表示把包络缺口均值压缩约 60%（常规 `3.1078% → 1.2006%`），逼近大候选池的覆盖能力，同时保持 `V_beam ≥ V_env` 的严格保底性质。这才是衡量该精调引擎价值的客观口径。

---

## 15. 因果非预见双结算、信息价值上界与虚拟收敛投标政策仿真（`causal_market.py`）

### 15.1 非预见信息集与因果交易时序
设第 $t$ 时段长度为 $\Delta t$（默认 1h），决策者在该时段开始时可用的信息集为 $\mathcal{F}_t = \sigma(P_{\mathrm{DA}}[0:N],\ \{P_{\mathrm{RT}}[k]\}_{k \le t})$：日前出清价格在 D-1 日发布后对整个交割日已知；实时价格仅当前时刻已揭示值已知。任何因果策略的可行动作 $(c_t, d_t)$ 必须满足可测性 $ (c_t, d_t) \in \mathcal{F}_t $。
- 本文采用接口级隔离的 `CausalAR1Predictor`：内部只存已按顺序观测的残差历史 $\{P_{\mathrm{RT}}[k] - P_{\mathrm{DA}}[k]\}$，强制 `observe(t)` 下标连续递增，`forecast(t_now, H)` 要求 `last_observed_t == t_now`，第 0 步预测恒等于已观测真值 $P_{\mathrm{RT}}[t]$，$h \ge 1$ 步为 $P_{\mathrm{DA}}[t+h] + \phi^h \Delta e_t$。
- 非预见不变量采用“未来反事实篡改法”检验：保持 $t < t_{\mathrm{cut}}$ 的一切输入不变，将 $t \ge t_{\mathrm{cut}}$ 的真实实时价格施加大幅异变后重跑，前段动作差 $\max_{t < t_{\mathrm{cut}}} \|u^{(1)}_t - u^{(2)}_t\|_\infty = 0$。实测对 6 个因果策略该差值严格为 `0.0`。

### 15.2 双结算恒等式与闭式物理安全盾
记 $q^{\mathrm{DA}}_t = d^{\mathrm{DA}}_t - c^{\mathrm{DA}}_t$，$q^{\mathrm{r}}_t = d^{\mathrm{r}}_t - c^{\mathrm{r}}_t$，充电附加费 $f$，免考带 $\mathcal{B}_t = \beta |q^{\mathrm{DA}}_t| + b_0$，超额偏差 $e^{\mathrm{pen}}_t = \max(0, |q^{\mathrm{r}}_t - q^{\mathrm{DA}}_t| - \mathcal{B}_t)$。双账户结算与净额等价式恒等：
$$ R_{\mathrm{net}} = \underbrace{\sum_t \left[d^{\mathrm{DA}}_t P^{\mathrm{DA}}_t - c^{\mathrm{DA}}_t (P^{\mathrm{DA}}_t + f)\right]}_{R_{\mathrm{DA}}} + \underbrace{\sum_t \left[(d^{\mathrm{r}}_t - d^{\mathrm{DA}}_t)P^{\mathrm{RT}}_t - (c^{\mathrm{r}}_t - c^{\mathrm{DA}}_t)(P^{\mathrm{RT}}_t + f)\right]}_{R_{\mathrm{dev}}} - p_{\mathrm{pen}} \sum_t e^{\mathrm{pen}}_t = \sum_t \left[q^{\mathrm{r}}_t P^{\mathrm{RT}}_t - q^{\mathrm{DA}}_t (P^{\mathrm{RT}}_t - P^{\mathrm{DA}}_t)\right] - f \sum_t c^{\mathrm{r}}_t - p_{\mathrm{pen}} \sum_t e^{\mathrm{pen}}_t. $$
安全盾 `project_step_feasible` 按净意图方向闭式计算最大允许充电量 $\bar c_t = \min(P_{\max}\Delta t,\ (e_{\max} - e_t)/\eta_c)$ 与最大允许放电量 $\bar d_t = \min(P_{\max}\Delta t,\ \eta_d(e_t - e_{\min}),\ B_{\mathrm{day}} - D_{\mathrm{used},t})$（放电量乘以放电效率 $\eta_d$ 折算为交流侧输出），保证输出互斥、SOC 不越界且日直流放电预算守恒。

### 15.3 滚动确定性 LP、两阶段非预见 CVaR 随机 LP 与日末软约束
滚动 LP 目标最小化窗口内净成本（含免考带分段 L1 惩罚）：$J_{\mathrm{win}} = \sum_{k=0}^{W-1} [(p^{\mathrm{chg}}_k + f)c_k - p^{\mathrm{dis}}_k d_k + p_{\mathrm{pen}} h_k] - v_{\mathrm{term}} E_{W-1}$。日末窗口采用软末端约束 $E_{W-1} - u^+ + u^- = E_{\mathrm{target}}$（惩罚系数 2.5 元/kWh）以保证零动作恒可行。
两阶段场景树 LP 的前 $m$ 步 $(c_k^{(1)}, d_k^{(1)})$ 在所有场景间共享同一变量实现非预见约束；Rockafellar–Uryasev CVaR 项为 $\eta + \frac{1}{(1-\alpha)S}\sum_s \zeta_s$，$\zeta_s \ge C_s - \eta,\ \zeta_s \ge 0$。必须将 $\eta$ 与场景成本变量 $C_s$ 的下界设为 $-\infty$（否则默认非负下界会使优化器对“负成本即盈利”失明，严重扭曲 CVaR 解——这是本项目实测抓到并修复的真实实现陷阱）。当 $S=1,\ \lambda=0$ 时模型精确退化为确定性 LP，单元测试验证首段动作差 $< 10^{-6}$ kWh。

### 15.4 物理储能上界、同申报支配与非凸免考带精确 MILP 线性化
1. **固定申报完美日内执行上界**：锁定 $q^{\mathrm{DA}}$，最小化 $J = \sum [(P^{\mathrm{RT}}_t + f)c_t - P^{\mathrm{RT}}_t d_t + p_{\mathrm{pen}} h_t]$，施加 0-1 互斥 $c_t \le P_{\max} z_t,\ d_t \le P_{\max}(1-z_t)$。HiGHS `mip_dual_bound` 给出严格上界 $R_{\mathrm{net}} \le C_{\mathrm{DA}} - \mathrm{LB}$。该上界支配所有共享同一 $q^{\mathrm{DA}}$ 的因果策略。
2. **同申报支配定理（对不同申报策略的统一比较）**：对任意因果策略 $\pi$，记其实际使用的完整日前申报为 $q^{\mathrm{DA},\pi}$，则必有 $V(\pi) \le V_{\mathrm{oracle}}(q^{\mathrm{DA},\pi})$。该性质消除了“不同日前申报功率预留策略之间拿错上界比较”的口径谬误。
3. **联合自由申报 MILP 的非凸陷阱**：约束 $e^{\mathrm{pen}}_t \ge |q^{\mathrm{r}}_t - q^{\mathrm{DA}}_t| - \beta |q^{\mathrm{DA}}_t| - b_0$ 含凹函数 $-\beta|q^{\mathrm{DA}}_t|$，在最小化 $e^{\mathrm{pen}}_t$ 时，若允许 $c^{\mathrm{DA}}_t, d^{\mathrm{DA}}_t$ 同时为正且用 $w^{\mathrm{DA}}_t$ 松弛表示 $|q^{\mathrm{DA}}_t|$ 仅有下界，则优化器会放大 $w^{\mathrm{DA}}_t$（令日前同时充放）虚增免考带，破坏上界对偶一致性。
   精确建模必须同时包含：
   - 日前互斥二元变量 $y_t \in \{0,1\}$：$c^{\mathrm{DA}}_t \le P_{\max} y_t,\ d^{\mathrm{DA}}_t \le P_{\max}(1-y_t)$；
   - $w^{\mathrm{DA}}_t = |q^{\mathrm{DA}}_t|$ 的 Big-M 双侧等式锚定（取 $M = P_{\max}$）：$w - c \le M(1-y)$、$w - c \ge -M(1-y)$、$w - d \le M y$、$w - d \ge -M y$（其中 $y=1$ 对应充电模式 $d^{\mathrm{DA}}=0$ 故 $w=c^{\mathrm{DA}}=|q^{\mathrm{DA}}|$，$y=0$ 对应 $c^{\mathrm{DA}}=0$ 故 $w=d^{\mathrm{DA}}=|q^{\mathrm{DA}}|$）；
   - 实时互斥二元变量 $z_t$。此精确 MILP 在最优解上满足 $|(-J) - R_{\mathrm{net}}| < 10^{-7}$ 元，且 `mip_dual_bound` 给出严格支配一切因果策略组合的全局上界。

### 15.5 虚拟收敛投标套利与考核费率政策仿真
当允许日前自由申报且免考带外考核单价 $p_{\mathrm{pen}}$ 低于某些时段 $|P^{\mathrm{DA}}_t - P^{\mathrm{RT}}_t|$ 时，全知优化器倾向于在 $P^{\mathrm{DA}} \gg P^{\mathrm{RT}}$ 时段虚报大额放电申报、在实时少放或不放（在金融账户按 $P^{\mathrm{RT}}$ 低价回购平仓），赚取 $(P^{\mathrm{DA}} - P^{\mathrm{RT}})$ 价差并仅支付相对低廉的 $p_{\mathrm{pen}}$ 罚款。这属于金融性收敛投标（Convergence / Virtual Bidding）而非物理储能时移收益。政策仿真实测：在 `seed=777, volatility=1.5` 的 4 天合成演示序列上，考核费率从 `0.15` 元/kWh 提高至 `1.0` 元/kWh 时，联合上界由 `1278.37` 元/日（罚款 `726.35` 元/日）回落至 `911.23` 元/日（罚款 `0.00` 元/日），再提至 `5.0` 元/kWh 上界保持 `911.23` 元/日收敛。因此正式物理储能收益评估采用固定申报完美日内上界，联合自由申报上界仅用于市场规则设计与反投机研究。

### 15.6 PWL-ADP 蒸馏的方差淹没、残差学习与诚实边界
总电量回归目标 $q^{\mathrm{teacher}} = q^{\mathrm{DA}} + \Delta q$ 的方差中 $\mathrm{Var}(q^{\mathrm{DA}})$ 占比超过 99%，导致直接最小二乘虽得 $R^2 \approx 0.99$，却将关键主动偏移 $\Delta q$ 压缩至极小幅度（均值收缩）。改用残差学习并以 17 个基特征 + 6×5 铰链展开（47 维）配合独立验证集 $(gain, deadband)$ 二维闭环回测校准，实测 $R^2_\Delta = 0.231$，日均收益贴近被动基线（`+0.41` 元/日）但罚款极低（`0.14` 元/日），其核心价值为推理侧零求解器调用带来的 `70.3×`（串行内联）至 `104.1×`（向量化摊销）纯决策加速，且向量化与标量串行动作在数值容差（`<2e-13` kWh）内严格等价。

### 15.7 在线因果 RLS 自适应自相关估计与边界一致性（`OnlineRLSAR1Predictor`）

令残差 $e_t = P_{\mathrm{RT}}[t] - P_{\mathrm{DA}}[t]$，在线一维 AR(1) 估计 $e_t \approx \phi e_{t-1}$ 的带遗忘因子 $\lambda_{\mathrm{forg}} \in [0.5, 1]$ 递归最小二乘递推为：
$$ k_t = \frac{P_{t-1} x_t}{\lambda_{\mathrm{forg}} + x_t P_{t-1} x_t},\quad x_t = e_{t-1},\qquad \hat\phi_t = \Pi_{[\phi_{\min}, \phi_{\max}]}\left(\hat\phi_{t-1} + k_t (e_t - \hat\phi_{t-1} x_t)\right),\qquad P_t = \frac{P_{t-1} - k_t x_t P_{t-1}}{\lambda_{\mathrm{forg}}} $$
其中投影算子 $\Pi_{[0.0, 0.98]}$ 保证参数平稳且防止数值发散，$P_{-1}$ 由先验精度 `prior_precision` 控制冷启动步长；当 $|e_{t-1}| < 10^{-4}$ 时跳过更新避免信噪比过低放大噪声。预测输出满足末端截断一致性：$\text{idx}_h = \min(t + h, N-1)$，第 0 步强制等于当前已观测值 $P_{\mathrm{RT}}[t]$。
- **单测抓出并修复的真实工程 bug**：初版 `OnlineRLSAR1Predictor.forecast` 未做索引上界截断，在序列最后一天调用 `forecast(n-1, 6)` 时触发 `IndexError`；单元测试捕获后补充与 `CausalAR1Predictor` 一致的 `np.minimum(t + h, N - 1)` 截断并通过测试。

### 15.8 自相关序列的块 Bootstrap 与“均值显著—胜率不显著”背离机制

- **为什么必须按块重采样**：独立重采样单日的标准 i.i.d. Bootstrap 隐含观测相互独立假设；但残差自相关 $\phi = 0.86$ 时，日收益差的自协方差函数 $\gamma(h) \neq 0$，长期方差为 $\mathrm{Var}(\bar d) \approx \frac{1}{N}\sum_{h=-\infty}^{\infty} \gamma(h)$，大于 $\gamma(0)/N$。以整条 $D$ 天路径为块单位重采样保留块内自协方差，避免人为压低方差。
- **精确双侧符号检验定义**：$n$ 个独立同分布方向样本中正样本数为 $K \sim \mathrm{Binomial}(n, 0.5)$，记 $p_k = \binom{n}{k} 2^{-n}$，则双侧精确 $p$ 值为 $\sum_{i:\, p_i \le p_K + 10^{-15}} p_i$（采用 R `binom.test` 相同的概率排序定义，而非简单的单侧乘 2 近似：$n=8, K=8$ 时 $p = 2 \times (1/256) = 0.00781$；$K=7$ 时满足 $p_i \le p_7 = 8/256$ 的点只有 $k \in \{0,1,7,8\}$，合计 $p = (1+8+8+1)/256 = 0.07031$——用脚本 `math.comb` 精确核验，绝不凭手算印象写数。）

## 16. 大规模因果蒙特卡洛、2×2 因子交互与双结算波动免疫定理（`massive_mc.py`）

> 本章对应 README 第 8 节与冻结基准 `docs/massive_mc_benchmark.json`（20,000 条独立测试路径 × 14 天 = 280,000 个模拟日）。价格序列均为合成演示过程（非交易中心实录出清价），但所有统计推断、代数恒等式与尾部风险指标均为逐路径真实模拟输出。本节核心数值与 JSON 逐项对账。

### 16.1 Student-t 精确置信区间、$N^{-1/2}$ 标度律与极尾部 CVaR 分辨率
设 $N$ 条独立测试路径的第 $i$ 条路径在 $D=14$ 天内的日均净收益为 $m_i = \frac{1}{D}\sum_{d=1}^{D} R_{\mathrm{net},i,d}$。各路径由独立随机种子区间 $[3026, 23025]$ 驱动（与压力测试种子区间严格隔离且互不重叠），满足独立同分布近似。记样本均值 $\bar m_N = \frac{1}{N}\sum_{i=1}^N m_i$ 与无偏样本标准差 $s_{m,N} = \sqrt{\frac{1}{N-1}\sum_{i=1}^N (m_i - \bar m_N)^2}$，标准误 $SE_N = s_{m,N}/\sqrt{N}$，95% 双侧 Student-t 精确置信区间为
$$ \mathrm{CI}_{95}(\mu_m) = \left[ \bar m_N - t_{0.975,\,N-1} SE_N,\quad \bar m_N + t_{0.975,\,N-1} SE_N \right]. $$
当路径间独立时 $\mathrm{Var}(\bar m_N) = \sigma_m^2 / N$，故标准误服从 $SE(N) \propto N^{-1/2}$ 标度律：样本量扩大 $2500$ 倍（$8 \to 20{,}000$）理论标准误缩小 $\sqrt{2500} = 50.0$ 倍。实测非预留被动基线前 8 条前缀 $SE_8 = 3.4980$ 元/日、全量 $SE_{20000} = 0.0571$ 元/日（半宽由 $8.2715$ 缩至 $0.1120$ 元/日，因小样本 $t_{0.975,7}=2.3646$ 大于大样本 $t_{0.975,19999}\approx 1.9600$ 且小样本 $s_m$ 存在抽样偏高，实际半宽缩小 $73.8$ 倍）。

**极尾部 CVaR 的有效样本支撑数**：对置信水平 $\alpha$，经验 CVaR（预期短缺 ES）定义为最差 $(1-\alpha)$ 比例路径日均收益的均值，其有效尾部路径数 $k_\alpha = \lceil (1-\alpha) N \rceil$。当 $N=8$ 时 CVaR99 对应 $k = 1$（退化为“最差单条路径”，根本无法区分尾部均值与极值）；当 $N=20{,}000$ 时，CVaR95 / CVaR99 / CVaR99.9 分别由 $k = 1{,}000$ / $200$ / $20$ 条真实路径支撑（非预留被动实测分别为 `815.04` / `809.93` / `803.02` 元/日），首次使 99.9% 极尾部风险具备统计意义。

### 16.2 2×2 因子实验的双差分交互恒等式与方差消除机理
将策略收益差异的正交来源拆分为两个二元因子：因子 $A \in \{A_0, A_1\}$（日前功率不预留 / 预留 10%，即 $q^{\mathrm{DA}}$ 是否乘以 $0.9$）与因子 $B \in \{B_0, B_1\}$（日内被动执行 / AR(1) 滚动 LP-MPC）。四单元均值 $\bar m_{A_a B_b}$ 对应同种子路径下第 $(a,b)$ 组合的跨路径均值。定义交互协同效应（Interaction）为双差分：
$$ I_{AB} = (\mu_{A_1 B_1} - \mu_{A_0 B_1}) - (\mu_{A_1 B_0} - \mu_{A_0 B_0}) = \mu_{A_1 B_1} - \mu_{A_0 B_1} - \mu_{A_1 B_0} + \mu_{A_0 B_0}, $$
其样本估计量 $\hat I_{AB}$ 由同一批 $N$ 条路径的配对均值差计算。由于四条序列在每条路径上共享同一随机价格实现 $P^{(i)}$，双差分消去了加性路径效应 $\alpha_i$：若 $m^{(i)}_{ab} = \alpha_i + \mu_{ab} + \varepsilon^{(i)}_{ab}$，则对第 $i$ 条路径做同样双差分 $d^{(i)}_{AB} = m^{(i)}_{11} - m^{(i)}_{01} - m^{(i)}_{10} + m^{(i)}_{00}$ 时，公共市场趋势 $\alpha_i$ 被严格消去（$\alpha_i - \alpha_i - \alpha_i + \alpha_i = 0$），仅剩策略交互真值与更小幅度的特异残差，从而大幅降低配对 t 检验方差。对 $N=128$ 条配对路径差序列做自由度 $N-1$ 的单样本 t 检验（公式见 16.1，将 $m_i$ 替换为 $d^{(i)}_{AB}$），实测：
- $I_{AB}$ 点估计 **`+4.7239` 元/日**，95% CI `[+4.4029, +5.0450]`，p = `4.75e-58`（强正协同超可加）；
- 因子 A 在被动下的简单效应 $\mu_{A_1 B_0} - \mu_{A_0 B_0} = -4.1301$ 元/日（p=`1.62e-87`），但在滚动 MPC 下反转为 **`+0.5938` 元/日**（p=`0.0010`）；
- 因子 B（滚动 MPC）在非预留下的简单效应为 `+2.2604` 元/日，在预留 10% 下放大至 **`+6.9843` 元/日**（验证恒等式 $6.9843 - 2.2604 = 4.7239 = I_{AB}$，四单元数值自洽）。

### 16.3 定理（双结算下被动执行对实时价格波动的严格财务免疫）
**定理 16.3**　在 15.2 节含充电附加费 $f$、免考带 $\mathcal{B}_t$ 与偏差考核 $p_{\mathrm{pen}}$ 的完整双结算恒等式下，任何严格执行日前中标计划的被动策略（即逐时段满足 $q^{\mathrm{r}}_t = q^{\mathrm{DA}}_t$，等价于 $c^{\mathrm{r}}_t = c^{\mathrm{DA}}_t$ 且 $d^{\mathrm{r}}_t = d^{\mathrm{DA}}_t$），其路径净收益 $R_{\mathrm{net}}$ 不依赖于实时价格序列 $\{P^{\mathrm{RT}}_t\}$。亦即对任意两条具有完全相同日前价格 $\{P^{\mathrm{DA}}_t\}$ 与日前计划 $(c^{\mathrm{DA}}, d^{\mathrm{DA}})$、仅实时价格不同（$P^{\mathrm{RT},(1)} \ne P^{\mathrm{RT},(2)}$）的价格路径，必有 $R_{\mathrm{net}}^{(1)} = R_{\mathrm{net}}^{(2)}$。

**证明**：将 $q^{\mathrm{r}}_t = q^{\mathrm{DA}}_t$ 代入 15.2 节双账户等价净额式：
$$ R_{\mathrm{dev}} = \sum_t \left[(d^{\mathrm{r}}_t - d^{\mathrm{DA}}_t)P^{\mathrm{RT}}_t - (c^{\mathrm{r}}_t - c^{\mathrm{DA}}_t)(P^{\mathrm{RT}}_t + f)\right] = \sum_t [0 \cdot P^{\mathrm{RT}}_t - 0 \cdot (P^{\mathrm{RT}}_t + f)] = 0. $$
同时超额偏差 $e^{\mathrm{pen}}_t = \max(0, |q^{\mathrm{r}}_t - q^{\mathrm{DA}}_t| - \mathcal{B}_t) = \max(0, 0 - \mathcal{B}_t) = 0$（因免考带 $\mathcal{B}_t = \beta|q^{\mathrm{DA}}_t| + b_0 \ge 0$），故罚款项 $p_{\mathrm{pen}}\sum_t e^{\mathrm{pen}}_t = 0$。代回净额等价式得：
$$ R_{\mathrm{net}}^{\mathrm{passive}} = R_{\mathrm{DA}} + 0 - 0 = \sum_t \left[d^{\mathrm{DA}}_t P^{\mathrm{DA}}_t - c^{\mathrm{DA}}_t(P^{\mathrm{DA}}_t + f)\right]. $$
右端仅含 $P^{\mathrm{DA}}_t$、$q^{\mathrm{DA}}_t$ 与 $f$，与 $P^{\mathrm{RT}}_t$ 无关。即使 $P^{\mathrm{RT}}_t$ 的波动率放大至任意倍率（`vol_scale` $= \kappa$），只要被动执行的实际功率不因价格改变（确定性规则跟踪 $q^{\mathrm{DA}}$），功率序列逐位不变（`np.array_equal` 为 True），收益不变。$\blacksquare$

**实证对照**：同种子受控测试中 $\kappa = 1$ 与 $\kappa = 8$ 下被动充放功率数组逐位相等，日净收益最大差仅 $10^{-8}$ 元量级（浮点零加运算）。独立压力种子区间的全量模拟（每档 4,000 条路径）进一步显示：被动日度 CVaR99 在 1x/2x/4x/8x 各档稳定在 `751.2 / 751.4 / 751.1 / 751.4` 元（仅跨种子抽样抖动），而主动偏离策略 $q^{\mathrm{r}}_t \ne q^{\mathrm{DA}}_t$ 时 $P^{\mathrm{RT}}_t$ 乘在偏差电量 $(q^{\mathrm{r}}_t - q^{\mathrm{DA}}_t)$ 上无法消去，尾部完全暴露：PWL 日度 CVaR99 由 `747.5` 崩至 **`-891.3` 元/日**（日均罚款由 `0.44` 增至 `86.04` 元，超额峰度最高 `38.1`），在线 AR(1) LP-MPC 小样本（每档 $n=32$）日均虽升至 `1209.41` 元，但日度 CVaR99 深跌至 **`-1684.4` 元**、日收益标准差达 `979.8` 元（被动 `30.2` 元的约 `32` 倍）。

**边界限定（诚实声明）**：定理 16.3 的前提是“被动执行严格跟踪 $q^{\mathrm{DA}}$ 且不根据实时价格改变充放功率”。若策略根据实时价格修改动作（任何 MPC/ADP/主动纠偏策略），即属于主动策略，不再适用该免疫定理，必须承担实时价格波动与偏差考核的非对称风险。

### 16.4 跨路径零 LP 向量化的严格等价性与双口径加速比定义
PWL-ADP 在线残差推断对单路径仅执行特征映射 $u = w^{\top}\phi(\mathcal{F}_t)$、死区阈值与闭式安全盾投影，任意两条路径 $i \ne j$ 的特征构造与参数 $w$ 完全无共享状态、无跨路径耦合（未来实时价格严格通过掩码截断在 $\mathcal{F}_t$ 内）。因此将 $N$ 条路径的特征堆叠为时间主序矩阵 $\Phi_t \in \mathbb{R}^{47 \times N}$ 后，矩阵向量积 $w^{\top}\Phi_t$ 的第 $i$ 列在精确算术中严格等于第 $i$ 条路径单独计算的 $w^{\top}\phi^{(i)}_t$，后续安全盾投影 `project_batch_feasible` 已证明与逐状态标量 `project_step_feasible` 误差 `< 10^{-12}` kWh（50×200 组随机状态对标实测）。正式 20,000 路径实测中，向量化核与串行内核的逐日净收益最大绝对差为 `3.41e-13` 元（纯 IEEE-754 浮点求和顺序差异），全量物理约束最大违约精确为 `0.0` kWh，结算恒等式残差最大 `2.27e-13` 元。

**计时边界与双口径加速比公式**：记 $T_{\mathrm{LP}}(N)$ 为原版串行 `run_causal_rollout` 在 $N$ 条路径上的纯在线决策墙钟累计（对应接口返回的 `decision_wall_s`，排除离线日前 LP 预生成、价格生成与事后结算）；$T_{\mathrm{vec}}(N)$ 为零 LP 向量化核在相同 $N$ 条路径上的纯在线决策墙钟（显式包含输入转置拷贝 `(T,N)` 与输出矩阵写回，绝不把内存搬运移到计时器外）。定义：
1. **直接同批实测加速比**（分子分母在同一批 $N_{\mathrm{sub}}=128$ 条内存路径上全部实测）：
   $$ S_{\mathrm{direct}} = \frac{T_{\mathrm{LP}}^{\mathrm{serial}}(N_{\mathrm{sub}})}{T_{\mathrm{vec}}^{\mathrm{measured}}(N_{\mathrm{sub}})}. $$
   本轮实测 $T_{\mathrm{LP}}^{\mathrm{serial}}(128) = 88.715$ s、$T_{\mathrm{PWL}}^{\mathrm{vec}}(128) = 0.05579$ s、$T_{\mathrm{passive}}^{\mathrm{vec}}(128) = 0.00879$ s，得 $S_{\mathrm{direct}}^{\mathrm{PWL}} = 1{,}590.08$ 倍、$S_{\mathrm{direct}}^{\mathrm{passive}} = 10{,}092.16$ 倍（直接实测破万）。
2. **全量同任务等效吞吐加速比**（显式外推分子 / 全量实测分母）：全量 $N_{\mathrm{full}} = 20{,}000$ 条串行 LP 需实跑约 $13{,}861.7$ s（约 3.85 小时），本研究未虚报已实跑该部分，而是按 $N_{\mathrm{sub}}$ 实测单路径决策均值线性外推 $\widehat T_{\mathrm{LP}}(N_{\mathrm{full}}) = (N_{\mathrm{full}} / N_{\mathrm{sub}}) \cdot T_{\mathrm{LP}}^{\mathrm{serial}}(N_{\mathrm{sub}})$，分母采用全量向量化核真实实测 $T_{\mathrm{vec}}(N_{\mathrm{full}})$：
   $$ S_{\mathrm{equiv}}(N_{\mathrm{full}}) = \frac{\widehat T_{\mathrm{LP}}(N_{\mathrm{full}})}{T_{\mathrm{vec}}^{\mathrm{measured}}(N_{\mathrm{full}})}. $$
   本轮全量实测 $T_{\mathrm{PWL}}^{\mathrm{vec}}(20{,}000) = 1.7218$ s、$T_{\mathrm{passive}}^{\mathrm{vec}}(20{,}000) = 0.3600$ s，对应等效加速比 `8,051x` 与 `38,508x`。等效口径假设单路径 LP 求解时间在不同路径间平稳（无线性规模瓶颈或内存换页），仅作为吞吐上界参照，绝不与直接实测口径混用。

<!-- BEGIN:ROBUST_METHOD_CH17 -->
## 17. 双结算偏差口径随机 MPC、PARB-SNAP 非预见共享计划与山东五段电价精算模型

> 本章对应代码模块 `src/bess_arbitrage/cvar_robust_mpc.py` 与 `src/bess_arbitrage/sd_tou_policy.py`，以及 README 第 9 节全部结果（图 59–62）。价格部分为合成演示数据，模型指标以实际运行为准；山东部分为政府公开政策参数精算。

### 17.1 双结算下的现金流恒等式与风险口径错位定理

设在重优化窗口 $t=1,\dots,W$ 内，日前中标净放电功率（放电为正、充电为负）为 $q^{\mathrm{DA}}_t$，实际执行净放电功率为 $q^{\mathrm{real}}_t = d_t - c_t$（$c_t$ 为电网侧充电电量输入功率，$d_t$ 为放电侧输出功率），日前价与实时出清价分别为 $P^{\mathrm{DA}}_t$ 与 $P^{\mathrm{RT}}_t(s)$，充电附加费率 $f$，超额偏差罚款率 $\pi_{\mathrm{pen}}$，免考带宽 $\mathcal{B}_t$。超额偏差辅助变量 $h_t \ge |q^{\mathrm{real}}_t - q^{\mathrm{DA}}_t| - \mathcal{B}_t$，$h_t \ge 0$。

双结算现金流净收益（相对未配置储能）在场景 $s$ 下的代数展开为：
$$R(s) = \underbrace{\sum_t q^{\mathrm{DA}}_t P^{\mathrm{DA}}_t}_{R_{\mathrm{DA}}\text{（与日内策略无关的锁定常数）}} + \sum_{t=1}^{W} (q^{\mathrm{real}}_t - q^{\mathrm{DA}}_t) P^{\mathrm{RT}}_t(s) - \sum_{t=1}^{W} f\,c_t - \pi_{\mathrm{pen}}\sum_{t=1}^{W} h_t(s) + \text{末端正则}.$$

定义**决策可控的超额成本（偏差口径，`deviation`）**（忽略与动作无关常数 $R_{\mathrm{DA}}$ 并取相反号）：
$$C_{\mathrm{dev}}(s) = \sum_{t=1}^{W} \Big[ (P^{\mathrm{RT}}_t(s)+f)c_t - P^{\mathrm{RT}}_t(s)d_t + \pi_{\mathrm{pen}} h_t(s) \Big] + \sum_{t=1}^{W} q^{\mathrm{DA}}_t P^{\mathrm{RT}}_t(s) = \sum_{t=1}^{W} P^{\mathrm{RT}}_t(s)\big(q^{\mathrm{DA}}_t - q^{\mathrm{real}}_t\big) + f\sum_t c_t + \pi_{\mathrm{pen}}\sum_t h_t(s) + \text{末端正则},$$
使得 $R(s) = R_{\mathrm{DA}} - C_{\mathrm{dev}}(s)$ 对任意场景 $s$ 精确成立（代码单测跨场景验证 `cost_dev(s) + R_net(s) - R_DA` 极差 `< 1e-8` 元）。

而在原始毛电量购电口径（`gross_rt`）下，LP 内部写的成本函数不含 $\sum_t q^{\mathrm{DA}}_t P^{\mathrm{RT}}_t(s)$ 项，记：
$$C_{\mathrm{gross}}(s) = \sum_{t=1}^{W} \Big[ (P^{\mathrm{RT}}_t(s)+f)c_t - P^{\mathrm{RT}}_t(s)d_t + \pi_{\mathrm{pen}} h_t(s) \Big] = C_{\mathrm{dev}}(s) - Z(s), \qquad Z(s) := \sum_{t=1}^{W} q^{\mathrm{DA}}_t P^{\mathrm{RT}}_t(s).$$

**定理 17.1（均值不变性与尾部风险非不变性）**：在 $q^{\mathrm{DA}}$ 给定的条件下，$Z(s)$ 是不依赖决策变量 $(c, d)$ 的**场景外生随机变量**（注意：尽管 $q^{\mathrm{DA}}$ 固定，$P^{\mathrm{RT}}_t(s)$ 随场景 $s$ 变化，故 $Z(s)$ **不是确定性常数**）。则有：
1. **期望线性性**：$\mathbb{E}[C_{\mathrm{gross}}] = \mathbb{E}[C_{\mathrm{dev}}] - \mathbb{E}[Z]$，由于 $\mathbb{E}[Z]$ 与策略选择无关，以纯期望成本最小化为目标的优化问题其最优解集合 $\arg\min$ 严格不变；
2. **CVaR 非平移不变性**：对尾部置信水平 $\alpha \in (0,1)$，一般地 $\mathrm{CVaR}_\alpha(C_{\mathrm{dev}} - Z) \ne \mathrm{CVaR}_\alpha(C_{\mathrm{dev}}) - \text{const}$，其差依赖于 $C_{\mathrm{dev}}$ 与 $Z$ 的联合尾部相依结构，导致 $\arg\min \mathrm{CVaR}_\alpha(C_{\mathrm{dev}})$ 与 $\arg\min \mathrm{CVaR}_\alpha(C_{\mathrm{gross}})$ **可以给出完全相反的最优策略**。

**证明与可复算闭式反例**：第一部分由期望算子线性性显然成立。第二部分用 Rockafellar–Uryasev 变分公式 $\mathrm{CVaR}_\alpha(X) = \min_{\eta \in \mathbb{R}} \left\{ \eta + \frac{1}{(1-\alpha)S} \sum_{s=1}^{S} \max(0, X_s - \eta) \right\}$（本文采用等概率离散场景经验 CVaR 同形式）直接数值验证：取 $S=2,\ \alpha=0.5$，计划 A 的 $C_{\mathrm{dev}}^A = (100, 110)$，计划 B 的 $C_{\mathrm{dev}}^B = (180, 40)$，共同外生随机变量 $Z = (-150, 150)$：
- 偏差口径下 $\mathrm{CVaR}_{0.5}(C_{\mathrm{dev}}^A) = 110.0 < \mathrm{CVaR}_{0.5}(C_{\mathrm{dev}}^B) = 180.0$，最小化偏差成本 CVaR 时严格选择计划 **A**；
- 毛电量漏项口径下 $C_{\mathrm{gross}} = C_{\mathrm{dev}} - Z$，代入同一外生序列 $Z = (150, -150)$ 得 $C_{\mathrm{gross}}^A = (-50, 260)$、$C_{\mathrm{gross}}^B = (30, 190)$，则 $\mathrm{CVaR}_{0.5}(C_{\mathrm{gross}}^A) = 260.0 > \mathrm{CVaR}_{0.5}(C_{\mathrm{gross}}^B) = 190.0$，最小化该错误目标反而选择 **B**，策略排序完全反转！
（手算验证：对 $C_{\mathrm{gross}}^A=(-50,260)$，在 $\eta\in[-50,260]$ 上 $F(\eta) = \eta + \frac{(260-\eta)_+}{0.5\times2} = 260$ 恒成立，故最小值为 $260$；对 $C_{\mathrm{gross}}^B=(30,190)$ 同理得 $190$。）证毕。$\blacksquare$
（注：手算验证 $\eta=40$ 时 $40 + \frac{(180-40)_+ + (40-40)_+}{0.5\times 2} = 40 + 140 = 180$，故 B 的 CVaR 为 $180$；而 $C_{\mathrm{gross}}^A = (-50, 260)$ 的最大值为 $260$，取 $\eta=260$ 时 $F(\eta)=260$ 为其最小值。）证毕。$\blacksquare$

**经济学解释**：日前申报 $q^{\mathrm{DA}}$ 在日前市场关闭后已经锁定结算，其实时市值波动 $Z$ 属于“存量已锁死头寸的沉没外生风险”。主动日内策略的唯一自由度是 $\Delta q = q^{\mathrm{real}} - q^{\mathrm{DA}}$。若风险约束对 $C_{\mathrm{gross}}$（漏掉 $Z$ 或混入口径不一的毛电量）进行惩罚，优化器无法通过改变 $q^{\mathrm{DA}}$ 来改变 $Z$，只能通过改变 $\Delta q$ 去“伪对冲”外生价格波动，由此引入不必要的实时价差暴露与免考带外罚款 $\pi_{\mathrm{pen}} h_t$——这就是原版 `stochastic_cvar_mpc` 在 8x 波动下全局最差单日深跌至 **`-4615.58` 元**、且 $\lambda=0.9$ 比 $\lambda=0.5$ 更差的代数根源之一。

### 17.2 风险厌恶反噬的第二根源：凸组合目标权重塌缩 vs 加性风险罚

原版 `stochastic_cvar_mpc` 的目标为凸组合 $(1-\lambda)\mathbb{E}_{\mathrm{emp}}[C] + \lambda\mathrm{CVaR}_\alpha(C)$（代码中通过缩放目标向量体现 $(1-\lambda)$ 与 $\lambda$ 权重）。当 $\lambda = 0.9$ 时，日常期望成本项权重仅剩 `0.1`：在大量未触发极端尾部的普通日内场景中，偏离被动计划去博取小幅价差的收益贡献被乘以 $0.1$ 折扣，而触发罚款或 SOC 末端偏离的固定代价却按原值计入，造成日常收益动力塌缩（表 9-1 中 `stochastic_cvar_mpc_l09` 在 1x 常态档日均 `823.55` 元低于被动的 `831.45` 元，即为实证）。

本模块自定义策略统一采用**加性风险罚目标**：
$$\min_{c, d, e, h, \eta, \zeta, s_{\mathrm{relax}}} \quad \frac{1}{S}\sum_{s=1}^{S} C(s) + \lambda_{\mathrm{eff}}\left(\eta + \frac{1}{(1-\alpha)S}\sum_{s=1}^{S} \zeta_s\right) + m_{\mathrm{big}} s_{\mathrm{relax}},$$
其中 $\lambda_{\mathrm{eff}} = \max(\lambda, 0.05)$。常态期望成本权重恒为 `1`（等价于目标乘以正常数不改变 $\arg\min$，即 $1 \cdot \mathbb{E}[C] + \lambda_{\mathrm{eff}} \mathrm{CVaR}(C)$ 与凸组合 $\frac{1}{1+\lambda_{\mathrm{eff}}}\mathbb{E}[C] + \frac{\lambda_{\mathrm{eff}}}{1+\lambda_{\mathrm{eff}}}\mathrm{CVaR}(C)$ 最优解完全一致！**加性形式与凸组合在数学上等价，但通过固定均值系数为 1 并配合 PARB 硬预算底线，避免了单独使用高凸组合权重而无预算底线时缺乏明确物理参照锚的问题**）。

### 17.3 两阶段分支追索幻觉（Recourse Foresight Bias）与 SNAP 根治

传统两阶段随机 LP 仅强制第一阶段首时隙动作 $(c_1, d_1)$ 全场景共享，而窗口后续 $W-1$ 步 $(c_t(s), d_t(s))$ 允许按场景 $s$ 自由取值。设追索集 $\mathcal{U}_{\mathrm{rec}}(s)$ 随场景变化，则有经典随机规划追索价值不等式：
$$\min_{(c_1,d_1)} \mathcal{R}\!\left(\left\{ \min_{(c_{\scriptscriptstyle -1},d_{\scriptscriptstyle -1})(s)} C_{\mathrm{path}}((c_1,d_1), (c_{\scriptscriptstyle -1},d_{\scriptscriptstyle -1})(s), s) \right\}_{s=1..S}\right) \;\le\; \min_{\text{非预见固定计划 }(c,d)} \mathcal{R}\!\left(\left\{ C_{\mathrm{path}}(c, d, s) \right\}_{s=1..S}\right),$$
其中 $\mathcal{R}$ 为任意单调风险泛函（均值或 CVaR 均满足单调性）。即：**允许事后分支补救的模型内风险指标必然系统性优于（小于等于）承诺一套固定非预见计划的实际风险指标**。

当 PARB 预算锚 $V_{\mathrm{anchor}}$ 由无追索的被动固定计划计算时，两阶段策略是在用“带追索外挂的分支成本分布”去对比“无追索锚定分布”——这就是**非对称追索对比**。实证中 `parb_gross_twostage` 在全部窗口均满足 `budget_slack = 0.0`（模型内 100% 合规），但在 8x 真实滚动中全局最差单日深达 `-4662.41` 元，正是追索幻觉的直接后果。

**SNAP（Shared Non-Anticipative Plan）构造**：在窗口 LP 内部直接令 $c_t(s) \equiv c_t,\ d_t(s) \equiv d_t$（所有 $s$ 共享同一组变量），于是场景成本 $C(s) = C(c, d, s)$ 就是这套共享计划本身在场景 $s$ 下的真实成本，不存在任何分支补救外挂。模型内评估的 $C(s)$ 与外部 `_simulate_fixed_plan_costs(c_sol, d_sol, ...)` 独立重算的序列**严格相等**（代码中每次求解后断言 `|CVaR_LP_expr - CVaR_recalc| <= 2e-3 * max(1, |CVaR_recalc|)` 且 SOC 手算递推差 `< 1e-4` kWh）。

**与滚动重优化（receding horizon）的非预见兼容**：SNAP 求解长度为 $W=12\,\mathrm{h}$ 的窗口，但控制器只把窗口前 `reopt_hours=2h` 的 $(c_0, d_0)$ 下发执行；2 小时后观测到新的真实价格历史，再滑动窗口重新求解 SNAP。整个闭环在任意时刻 $t$ 的动作仅是**截至 $t$ 已观测历史价格、日前申报与固定随机种子的函数**，严格满足因果非预见（由 17.5 节反事实篡改测试验证差值精确 `0.0`）。此外，由于 SNAP 消去了 $(S-1)\times 2(W-\text{first\_stage\_n})$ 个分支动作变量与大量分支约束，单次 LP 求解耗时较两阶段分支方案下降约一半。

### 17.4 PARB 硬预算的大 M 安全阀充分条件与零松弛后验验证

PARB 约束写作：
$$\eta + \frac{1}{(1-\alpha)S}\sum_{s=1}^{S} \zeta_s - s_{\mathrm{relax}} \le V_{\mathrm{anchor}} + \delta, \qquad \zeta_s \ge C(s) - \eta,\quad \zeta_s \ge 0,\quad s_{\mathrm{relax}} \ge 0,$$
目标函数中 $s_{\mathrm{relax}}$ 的罚系数为 $m_{\mathrm{big}} = 10^4 \cdot \bar p \cdot \max(1, W/12)$（$\bar p$ 为场景平均绝对电价）。注意 $\eta + \frac{1}{(1-\alpha)S}\sum\zeta_s$ 的最小值恒等于有限经验分布的 $\mathrm{CVaR}$（因最优处 $\eta$ 取某一 $C(s)$ 分位点），且对可行域内任意两个仅 $s_{\mathrm{relax}}$ 不同的可行解，其余项相同。设所有满足物理与 SOC 边界的候选解目标中非松弛部分的最大差值为 $\Delta_{\max}$，则只要 $m_{\mathrm{big}} > \Delta_{\max}$（本模块 `m_big` 取百万量级而候选收益差通常在千元量级，充分满足该不等式）且存在 `s_relax = 0` 的可行解，任何 `s_relax > 0` 的解都严格劣于对应 `s_relax = 0` 的可行解，故 LP 全局最优解必满足 $s_{\mathrm{relax}}^* = 0$。

保留非负松弛变量而不直接硬写 `CVaR <= V_anchor` 的唯一目的是**病态可行性安全阀**：当人为将 $\delta$ 设为很大的负数或物理 SOC 紧贴边界导致零松弛域为空时，求解器仍返回数值解而不抛出中断异常，并将实际被迫使用的松弛量记入 `budget_slack_max_yuan` 公开披露。本专题全部 3 档压力阶梯的 `budget_slack_max_yuan` 实测最大值均为 `0.0000` 元，证明 PARB 在全部滚动步中均以零松弛硬满足。

### 17.5 滚动闭环因果非预见性的反事实干预检验

数学上，策略在时刻 $t$ 的实际动作满足 $a_t = \pi(\mathcal{F}_t)$，其中信息集 $\mathcal{F}_t = \sigma(\{P^{\mathrm{DA}}_{\tau}\}_{\tau}, \{P^{\mathrm{RT}}_{\tau}\}_{\tau < t}, q^{\mathrm{DA}}, \text{seed})$（场景预测残差 `P_hat` 仅由历史观测外推，在线波动率估计 `online_innovation_sigma` 仅使用截至当前已观测创新残差序列递推，场景第 0 列精确对齐当前观测实时价）。
仅审计 LP 矩阵的因果掩码不足以证明**整个闭环代码**（含 SOC 状态更新、日前计划读取、在线波动率估计器更新、罚款累计器）无未来泄露。因此我们执行**反事实干预测试**：固定同一价格生成器种子生成两条数据序列，仅在第二条中将时隙 $k \ge \text{cut\_step}$ 的 $P^{\mathrm{RT}}$ 替换为经过大幅抬升/翻转的扰动序列，完整重跑闭环滚动仿真，要求所有 $t < \text{cut\_step}$ 的实际执行充放电功率数组满足：
$$\max_{0 \le t < \text{cut\_step}} |c_t^{\mathrm{base}} - c_t^{\mathrm{pert}}| = 0, \qquad \max_{0 \le t < \text{cut\_step}} |d_t^{\mathrm{base}} - d_t^{\mathrm{pert}}| = 0.$$
由于仿真代码中动作轨迹由离散步进状态机确定性产生，在无任何未来信息读取路径时上述差值在 IEEE-754 浮点运算下严格逐位等于 `0.0`（实测 5 个新自定义策略与基线策略全部为精确 `0.0`）。

### 17.6 N 路径串行决策墙钟精确累加的等价性定理（零外推吞吐口径）

**命题 17.6**：设原版 `run_causal_rollout` 对每条路径的在线决策段（显式排除离线日前计划 LP、价格矩阵生成与事后财务结算）无跨路径共享可变全局状态。记单进程串行依次执行第 $i$ 条路径在线决策的墙钟为 $\tau_i$（函数返回的 `decision_wall_s`）。则依次串行跑完全部 $N$ 条路径的总在线决策墙钟严格等于
$$T_{\mathrm{serial}}^{\mathrm{exact}}(N) = \sum_{i=1}^{N} \tau_i,$$
与采用何种并行队列分发执行这些独立任务无关（多进程并行跑完收集全部 $\tau_i$ 再精确求和，避免了为计时而强行单进程串行等待数小时的工程不可行性，同时与单进程顺序累加在数学上严格等价）。
据此，同批 $N$ 条价格矩阵上的**零外推直接吞吐加速比**定义为：
$$S_{\mathrm{direct}}^{(N)} = \frac{\sum_{i=1}^{N} \tau_i^{\mathrm{LP}}}{T_{\mathrm{vec}}^{\mathrm{measured}}(N)},$$
分子分母在同一批 $N$ 条内存矩阵上实测；向量化分母显式包含矩阵转置与写回开销。第 8 节旧口径的等效外推分子 $\widehat T_{\mathrm{LP}}(20{,}000) = \frac{20{,}000}{128}\sum_{i=1}^{128}\tau_i / 1$ 被保留并明确标注“外推”，与本节零外推直接加速比分开列表。

### 17.7 用户侧分时电价单循环解析折旧门槛与四台阶退出机理

用户侧储能以充电价格 $p_{\mathrm{ch}}$ 购电、在放电时段按放电价格 $p_{\mathrm{dis}}$ 抵扣原本需缴纳的电费（即每放 1 kWh 少交 $p_{\mathrm{dis}}$ 元购电费，非向电网售电套利），充电侧电量 $E_{\mathrm{ch}}$ 经效率 $\eta_c$ 存入电池、经 $\eta_d$ 放出，故放电电量 $E_{\mathrm{dis}} = \eta_c \eta_d E_{\mathrm{ch}}$，即 $E_{\mathrm{ch}} = \frac{E_{\mathrm{dis}}}{\eta_c \eta_d}$。本预设 $\eta_c = 0.938000,\ \eta_d = 0.938000$，往返效率 $\eta_{\mathrm{rt}} = \eta_c\eta_d = 0.879844$。

按单位放电电量折旧成本 $c_{\mathrm{deg}}$（元/kWh）计，单循环净现金节约与放行充要条件为：
$$\Delta \Pi_{\mathrm{cycle}} = E_{\mathrm{dis}}\left(p_{\mathrm{dis}} - \frac{p_{\mathrm{ch}}}{\eta_c\eta_d} - c_{\mathrm{deg}}\right) > 0 \quad \Longleftrightarrow \quad c_{\mathrm{deg}} < p_{\mathrm{dis}} - \frac{p_{\mathrm{ch}}}{\eta_c\eta_d}.$$

在多时段、SOC 区间与日末闭合约束耦合下，某对区间 $(p_{\mathrm{ch}}, p_{\mathrm{dis}})$ 退出最优计划的确切位置取决于其它可用充放区间的竞争，但所有价差循环的“最终底线门槛”必然等于全表最大正毛价差对应的最深谷充→最高尖峰放门槛：
$$c_{\mathrm{deg}}^{\max} = p_{\mathrm{sharp\ peak}} - \frac{p_{\mathrm{deep\ valley}}}{\eta_c\eta_d} = 0.9159\ \text{元/kWh}.$$
一旦 $c_{\mathrm{deg}} > c_{\mathrm{deg}}^{\max}$，任何可行充放循环在边际上都无法覆盖购电成本、能量损耗与电池折旧之和，故日放电功率恒为零、全年 EFC 与年净收益精确为 `0.0`（已由 LP 在 `c_deg = 0.95, 1.00` 实测验证归零）。而中间三次台阶跃迁精确对应三条局部最优循环的退出临界：第一跃迁门槛为谷充峰放门槛 `0.6022`（冬季早循环“低谷充→早峰放”退出，冬季由两充两放退化为一充一放，前两个平台的全年 EFC 依次为 `341.43 → 273.90` 次）；第二跃迁门槛为谷充尖峰放门槛 `0.8022`（夏令 7–8 月无深谷时段，只能靠低谷充→尖峰放，该循环率先退出，全年 EFC 降至 `227.37` 次）；第三跃迁即最高底线门槛 `0.9159`（剩余冬/春/秋“深谷充→尖峰放”循环也全部退出，年净收益与 EFC 双双归零，见表 9-8 与图 61④）。
<!-- END:ROBUST_METHOD_CH17 -->


<!-- BEGIN:METHODOLOGY_CF_GUARD -->
## 18. 6 折点精确闭式 CVaR 报价定理与 DELIVER-Guard 多层防御机理（`closed_form_cvar.py` 与 `snap_guard.py`）

> 本章对应第 10 节新增的两大核心模块，给出与源码逐行对应的严格数学推导、被实验证伪的试错机理披露，以及样本内开发与独立样本外盲测隔离协议。现货价格序列均为 `generate_causal_price_process` 生成的合成演示数据（非真实历史出清电价），模型指标以实际运行为准。

### 18.1 单时段偏差报价的均值-CVaR 问题与公共费用分解

给定日前已锁定的净中标电量 $q_{\mathrm{da}} = d_{\mathrm{da}} - c_{\mathrm{da}}$（放电为正、充电为负，单位 kWh）、执行净电量物理区间 $[q_{\mathrm{lo}}, q_{\mathrm{hi}}]$、免考核带宽 $\mathrm{band} \ge 0$、超额偏差罚款率 $p_{\mathrm{pen}} \ge 0$、充电附加费率 $f \ge 0$，以及 $S$ 个等权实时价格场景 $p = (p_1, \dots, p_S)$（允许负电价与尖峰），执行净电量 $q$ 的场景相关双结算成本为：

\[
\mathrm{cost}_s(q) = (q_{\mathrm{da}} - q)\,p_s + f \max(0, -q) + p_{\mathrm{pen}} \max\!\big(0,\ |q - q_{\mathrm{da}}| - \mathrm{band}\big).
\]

它与完整双结算净现金流

\[
R = q_{\mathrm{da}} P_{\mathrm{DA}} + (q_{\mathrm{real}} - q_{\mathrm{da}}) P_{\mathrm{RT}} - f\,c_{\mathrm{real}} - \mathrm{pen}
\]

严格等价（相差常数项 $-q_{\mathrm{da}} P_{\mathrm{DA}} + q_{\mathrm{da}} P_{\mathrm{RT}}$ 的常数偏移：$R = -\mathrm{cost}(q) + q_{\mathrm{da}} P_{\mathrm{DA}}$），因此对收益最大化而言，最小化 $\mathrm{cost}(q)$ 与最大化 $R$ 完全等价。目标函数采用与 `cvar_robust_mpc.py` 相同的**加性均值-CVaR 口径**：

\[
J(q) = \frac{1}{S}\sum_{s=1}^{S} \mathrm{cost}_s(q) + \lambda \cdot \mathrm{CVaR}_{\alpha}(\mathrm{cost}(q)), \qquad \lambda \ge 0,\ \alpha \in (0, 1).
\]

### 18.2 6 折点凸分段线性结构定理（Exact Six-Kink Theorem）

令公共非线性费用项

\[
H(q) = f \max(0, -q) + p_{\mathrm{pen}} \max\!\big(0,\ |q - q_{\mathrm{da}}| - \mathrm{band}\big),
\]

则 $\mathrm{cost}_s(q) = (q_{\mathrm{da}} - q) p_s + H(q)$。定义离散等权经验分布的上尾条件均值（尾部质量 $T = (1-\alpha)S$）：

\[
\mathrm{CVaR}_{\alpha}(X) = \frac{1}{T} \int_{1-\alpha}^{1} \mathrm{VaR}_{u}(X)\,\mathrm{d}u
\quad\Longleftrightarrow\quad
\mathrm{CVaR}_{\alpha}(X) = \min_{\eta \in \mathbb{R}} \left\{ \eta + \frac{1}{(1-\alpha)S} \sum_{s=1}^{S} \max(0, X_s - \eta) \right\}.
\]

**定理 18.1（6 折点精确解存在性）**：当 $p_{\mathrm{pen}} \ge 0$、$f \ge 0$、$\lambda \ge 0$ 时，凸分段线性优化问题 $\min_{q \in [q_{\mathrm{lo}}, q_{\mathrm{hi}}]} J(q)$ 的全局极小值点必可在如下至多 6 个候选点组成的集合 $C$ 中取得：

\[
q^* \in C = \mathrm{unique}\Big( \mathrm{clip}\big(\{q_{\mathrm{lo}},\ q_{\mathrm{hi}},\ 0,\ q_{\mathrm{da}} - \mathrm{band},\ q_{\mathrm{da}},\ q_{\mathrm{da}} + \mathrm{band}\},\ q_{\mathrm{lo}},\ q_{\mathrm{hi}}\big) \Big).
\]

**严格证明**（分三步）：

1. **凸性保持**：$\max(0, -q)$ 与 $\max(0, \pm(q - q_{\mathrm{da}}) - \mathrm{band})$ 均为关于 $q$ 的凸分段线性函数，非负系数 $f, p_{\mathrm{pen}}$ 加权后 $H(q)$ 仍为凸分段线性函数。每个场景成本 $\mathrm{cost}_s(q) = (q_{\mathrm{da}} - q) p_s + H(q)$ 是“仿射函数 + 凸函数”，故亦凸分段线性。由 Rockafellar–Uryasev 变分表示，$\mathrm{CVaR}_{\alpha}(X(q)) = \min_{\eta} \{\eta + \frac{1}{(1-\alpha)S}\sum_s \max(0, \mathrm{cost}_s(q) - \eta)\}$：花括号内对每个固定 $\eta$ 是 $q$ 的凸函数（正部函数 $\max(0,\cdot)$ 非减且凸，与凸函数复合保凸），对参数 $\eta$ 取下确界保持凸性。故 $\mathrm{CVaR}_{\alpha}(\mathrm{cost}(q))$ 关于 $q$ 为凸函数，与均值项非负加权求和后 $J(q)$ 为凸分段线性函数。
2. **折点来源有限**：场景线性项 $(q_{\mathrm{da}} - q) p_s$ 对任意 $p_s$（含负电价、尖峰）都是关于 $q$ 的无折点仿射函数。一切非光滑折点只来自所有场景**共享的公共项** $H(q)$：$f\max(0, -q)$ 的折点在 $q=0$；$p_{\mathrm{pen}}\max(0, |q-q_{\mathrm{da}}|-\mathrm{band})$ 的折点在 $q = q_{\mathrm{da}} - \mathrm{band}$ 与 $q = q_{\mathrm{da}} + \mathrm{band}$（当 $\mathrm{band}=0$ 时二者重合于 $q_{\mathrm{da}}$，额外列入 $q_{\mathrm{da}}$ 是无害冗余，保证 `band` 取零时边界覆盖语义统一）。对凸函数取下确界不会产生新的自变量折点类型（由 R-U 表达式可见 $\zeta_s$ 对 $\eta$ 最优解在 $\mathrm{VaR}_\alpha$ 处取得，分段斜率变化仅源于 $\mathrm{cost}_s$ 斜率改变点，即上述三点）。
3. **紧凸区间上多面体函数的极小点必在候选集取得**：$J(q)$ 在闭有界区间 $[q_{\mathrm{lo}}, q_{\mathrm{hi}}]$ 上连续，必取得最小值，且最小值集合 $M$ 为非空紧凸集（闭区间或单点）。若 $J(q)$ 在子区间内部严格单调或斜率恒非零，最小值必落在端点 $\{q_{\mathrm{lo}}, q_{\mathrm{hi}}\}$；若最小值在某平坦区间或拐点内部取得，其最左端点必为斜率由负变非负（或大于 0 变为 0）的折点，故该折点属于 $\{0, q_{\mathrm{da}}-\mathrm{band}, q_{\mathrm{da}}+\mathrm{band}\} \cup \{q_{\mathrm{lo}}, q_{\mathrm{hi}}\}$（我们也列入 $q_{\mathrm{da}}$，共 6 个原始候选）。因此全局最小值必在 $\mathrm{clip}$ 到 $[q_{\mathrm{lo}}, q_{\mathrm{hi}}]$ 并去重后的候选集 $C$（基数 $|C| \le 6$）中取得。证毕。

**推论（零迭代精确求解）**：无需任何迭代搜索、无需构建 $S$ 个辅助变量的线性规划矩阵，只需计算 $|C| \le 6$ 个候选点的真实目标值并取最小即可得到**解析级精确全局最优解**（误差仅来自浮点舍入，实测与 HiGHS LP 偏差在 $10^{-12}$ 元量级）。

### 18.3 非整数尾部权重的精确经验 CVaR 公式与一次 `np.sort` 实现

由于 $(1-\alpha)S$ 不一定是整数（例如 $S=32, \alpha=0.95$ 时尾部质量 $T = 0.05 \times 32 = 1.6$ 个样本），直接取“最大整数个样本均值”会系统性高估 CVaR。正确的离散经验上尾均值公式为：设场景成本排序后 $c_{(1)} \le c_{(2)} \le \dots \le c_{(S)}$，令

\[
k = \big\lfloor T \big\rfloor = \lfloor (1-\alpha)S \rfloor, \qquad \phi = T - k \in [0, 1),
\]

则

\[
\mathrm{CVaR}_{\alpha}(\mathrm{cost}) = \frac{1}{T}\left( \sum_{j=S-k+1}^{S} c_{(j)} + \phi\, c_{(S-k)} \right),
\]

其中当 $k=0$ 时求和项为空和 $0$，由次高值 $c_{(S)}$ 乘权重 $\phi$ 构成（代码对 `1e-12` 容差做整数截断防护）。这恰好是 R-U 变分式在 $\eta^* = c_{(S-k)}$ 处的最优解值。

**代数踩坑复盘（已修复并写入回归测试）**：在原型推导阶段曾试图用拆分公式快速算 $J(q)$：设 $Y_s = (q_{\mathrm{da}} - q) p_s$，因 $H(q)$ 对所有场景相同是常数，利用平移不变性 $\mathrm{CVaR}_{\alpha}(Y + H) = \mathrm{CVaR}_{\alpha}(Y) + H$，正确的目标分解是

\[
J(q) = (q_{\mathrm{da}} - q)\,\bar{p} + (1 + \lambda)\,H(q) + \lambda\,\mathrm{CVaR}_{\alpha}\!\big((q_{\mathrm{da}} - q)p\big).
\]

原型初稿误写为 $(q_{\mathrm{da}} - q)\bar{p} + H(q) + \lambda \mathrm{CVaR}_{\alpha}(Y)$（漏掉了 $\lambda H(q)$ 项），在免考核带内 $H(q)=0$ 时两者一致不会暴露，一旦报价超出免罚带偏差，原型解析式与 LP 出现最高 `27` 元偏差！正式模块 `solve_scalar_cvar_closed` 采取最稳妥策略：**直接对至多 6 个候选点构建 $(K, S)$ 成本矩阵并用精确排序计算 $\mathrm{CVaR}$**，彻底消除代数化简笔误可能；批量化版本 `solve_batch_cvar_closed` 与 `solve_portfolio_cvar_closed` 对候选矩阵统一做 `np.sort(axis=1)` 单次排序同时取最高/最低尾部（实测比两次 `np.partition` 枢轴查找更快且无 `kth` 索引歧义）。

### 18.4 为什么独立场景版只快约千倍、共享场景组合版却能快 15 万倍？

单题闭式求解的直接矩阵法复杂度为 $O(K \cdot S \log S)$（$K \le 6$ 行，每行 $S$ 个场景成本需排序求尾部均值），而标准线性规划求解复杂度随 $S$ 个尾部变量 $z_s$ 与单纯形/内点迭代上升：
- **独立场景版（`solve_batch_cvar_closed`）**：$B$ 个问题各有各的场景价格矩阵 $P \in \mathbb{R}^{B \times S}$，每个问题的场景成本向量互不相同，必须分别排序，总复杂度 $O(B \cdot K \cdot S \log S)$。向量化 `np.sort` 消除了 Python 循环与 LP 建模开销，实测对 HiGHS 串行 LP 稳定加速 **765×–1,387×**（全部 LP 题零外推实跑）。
- **共享场景组合版（`solve_portfolio_cvar_closed`）**：多储能单元 $b = 1, \dots, B$ 面临的是**同一个现货市场出清价格场景分布 $p \in \mathbb{R}^S$**！虽然各单元 $q_{\mathrm{da}, b}$ 和物理上下界 $[q_{\mathrm{lo},b}, q_{\mathrm{hi},b}]$ 不同（因此折点位置 $q_{\mathrm{da},b} \pm \mathrm{band}$ 各不相同、成本值 $(q_{\mathrm{da},b} - q)p_s + H_b(q)$ 仍需逐单元计算），但代码利用 NumPy 二维广播一次性生成 `(B, K, S)` 或分块 `(chunk, K, S)` 视图并调用底层 C 级 SIMD 排序/求和，完全去掉了 Python 层逐题循环与 $B$ 次 LP 稀疏矩阵装配调用；每题摊薄耗时从 LP 的毫秒级降至 **亚微秒级（约 0.17 µs）**。在 $B=1,024, S=1,024$ 全量 LP 实跑基准中，串行 LP 耗时 29.325 秒，闭式组合接口总耗时仅 0.187 毫秒（9 次中位数），实测加速 **156,711.4×（约 15.67 万倍）**，且解的精度与 LP 完全一致（最大目标误差 $< 3\times 10^{-13}$ 元）。

### 18.5 跨日 SOC“可交割陷阱”机理：为什么纯被动策略安全，主动风控策略反而会在凌晨巨亏？

通过对样本内种子 `710009` 最差单日（第 25 天）逐小时结算解剖（电池容量 `1000 kWh`，充放电单程效率 $\eta_c = \eta_d = 0.93808$，内部 SOC 区间 $[100, 900]\ \mathrm{kWh}$，日放电预算 `2000 kWh`），找到了比“市场判断失误”更深层的**跨市场物理履约约束冲突**：

1. **被动基线的天然安全边界**：纯被动日前策略每天日末放电后 SOC 精确复位到 $E_{\mathrm{end}} = s_{\mathrm{init}} = 100\ \mathrm{kWh}$，为次日凌晨预留了整整 $900 - 100 = 800\ \mathrm{kWh}$ 的内部净充电空间。次日 h=1、h=2 日前分别中标交流侧充电 `352.8 kWh` 和 `500 kWh`（合计 `852.8 kWh` 交流电，折算内部能量增量 $\eta_c \times 852.8 = 799.95 \approx 800\ \mathrm{kWh}$）——**恰好装满但不溢出**！被动策略不是运气好，而是它的日末状态天然满足日前中标计划的“物理可交割性”。
2. **主动策略的“跨日抢跑囤电”**：主动策略在前一日（第 24 天）非日前锁定时段看到深负实时电价（22 点 $P_{\mathrm{RT}} = -2.95$ 元/kWh，充电不仅不花钱还能拿现货补贴）以及窗口末端正终端估值奖励，倾向于**在非日前时段提前充电囤电过夜**，将第 24 天日末 SOC 停在 **$E_{\mathrm{start}} = 703.07\ \mathrm{kWh}$**。午夜过后滚动窗口刷新，终端估值继续鼓励高库存。
3. **物理满容导致的合约违约（欠充电）**：进入第 25 天，h=1（日前 $q_{\mathrm{da}} = -352.8$ 即中标充电 352.8 度，实时 $P_{\mathrm{RT}} = -3.20$）电池只能再容纳约 197 度内部能量（交流侧 `209.9 kWh`）就顶到 $e_{\max} = 900\ \mathrm{kWh}$；到 h=2（日前 $q_{\mathrm{da}} = -500$ 充电 500 度，实时 $P_{\mathrm{RT}} = -2.73$）电池已满，**实际充电物理投影强制截断为 $c_{\mathrm{real}} = 0$**！
4. **双结算下的基差巨额兑现**：此时不能归咎于“放电配额不够”（当天放电配额只用了 `952.3 / 2000 kWh`，远未用光），而是**欠充电偏差**触发了双结算惩罚公式：

\[
r_h = \underbrace{q_{\mathrm{da}} P_{\mathrm{DA}}}_{\text{日前合约收支}} + \underbrace{(q_{\mathrm{real}} - q_{\mathrm{da}})\,P_{\mathrm{RT}}}_{\text{实时偏差结算}} - f\,c_{\mathrm{real}} - \underbrace{\max\!\big(0,\ |q_{\mathrm{real}} - q_{\mathrm{da}}| - \mathrm{band}\big)\cdot p_{\mathrm{pen}}}_{\text{超额偏差罚款}}.
\]

   当 $q_{\mathrm{da}} = -500$、实际只能充 $q_{\mathrm{real}} = 0$（净偏差 $q_{\mathrm{real}} - q_{\mathrm{da}} = +500\ \mathrm{kWh}$）时，实时偏差现金流为 $+500 \times (-2.73) = -1,365$ 元！叠加日前已锁定的负向购电项 $q_{\mathrm{da}} P_{\mathrm{DA}}$ 以及超出 10% 免考核带宽部分的罚款，h=2 单小时净现金流惨跌至巨额负数（前两小时累计净现金流 `-2,281.66` 元），直接打穿了 PARB 原本设置的日内风险预算与 CVaR 保护，全天净现金流跌至 `-853.49` 元。

**三个已被实验证伪的错误修补方向（诚实披露）**：
- **方向 A：到履约时刻强加约束“实际充电不得低于计划下限 $c_{\mathrm{real}} \ge c_{\min}$”**。失败原因：物理 SOC 已顶到 $e_{\max}$，任何 $c_{\mathrm{real}} > 0$ 的指令都会被底层物理可行性投影（`project_step_feasible`）强制截断回 0。**物理约束不可讨价还价，必须事前约束库存、而不是事后命令电池违反能量守恒。**
- **方向 B：按“当日累计账面现金流亏损”设熔断线（如当日累计收益 $R_{\mathrm{day}}^{\mathrm{cum}} \le -250$ 元即止损退回被动）**。失败原因：现货双结算下，早盘日前买入/充电合约在现货价格高于预期时的正常购电现金流本身就可能呈现大额账面负值（这是正常的经营购电支出，而非策略跑输基线的超额亏损！）。实测样本内该止损线触发率高达 **74%–86%**，导致策略在中午就早早投降退回被动，丢掉晚高峰真实套利收益；同时离散单步重优化间隔内还存在单步跳空穿透（设定 `-350` 止损线仍出现 `-558.77` 元的更差单日）。

### 18.6 第一层防御：日前可交割走廊安全盾（Deliverability Corridor Shield）

**核心思想**：已公布的日前中标充放电计划 $(c_{\mathrm{da}}, d_{\mathrm{da}})$ 在日前出清后属于**确定性的已知量**（不含未来实时价格信息，严格因果）。既然未来 $H_{\mathrm{corr}}$（默认 12 小时）内“承诺要交付的日前净充放电任务”已经明确，那么当前允许电池偏离日前计划的内部能量调整量，就应当以保证**未来 $H_{\mathrm{corr}}$ 小时内纯执行日前计划仍不触及物理 SOC 上下限**为硬约束——也就是把“非日前时段的抢跑囤电”锁死在一个可交割安全走廊内！

定义第 $m$ 个未来小时日前计划带来的内部能量净增量（交流侧充电乘 $\eta_c$，交流侧放电除以 $\eta_d$）：

\[
b_{\mathrm{da}}[m] = \eta_c \cdot c_{\mathrm{da}}[m] - \frac{d_{\mathrm{da}}[m]}{\eta_d}, \qquad m = 1, \dots, M_{\mathrm{corr}},
\]

其前缀累计和为 $\mathrm{CumB}_k = \sum_{m=1}^{k} b_{\mathrm{da}}[m]$（$k=1,\dots,M_{\mathrm{corr}}$）。定义纯日前执行轨迹在未来 $M_{\mathrm{corr}}$ 小时内的最大累计净注入与最大累计净抽出：

\[
M_{\mathrm{up}} = \max\!\big(0,\ \max_{1 \le k \le M_{\mathrm{corr}}} \mathrm{CumB}_k\big), \qquad
M_{\mathrm{lo}} = \min\!\big(0,\ \min_{1 \le k \le M_{\mathrm{corr}}} \mathrm{CumB}_k\big).
\]

若要求电池从当前内部能量 $E_{\mathrm{now}}$ 出发，即便未来每一小时都“严格按日前计划 $b_{\mathrm{da}}$ 运行、不做任何额外偏离修正”，也不会在 $M_{\mathrm{corr}}$ 小时内撞到 $e_{\max}$ 或跌破 $e_{\min}$，则当前内部能量 $E_{\mathrm{now}}$ 必须落在**安全走廊区间** $[E_{\mathrm{lo}}^{\mathrm{safe}}, E_{\mathrm{hi}}^{\mathrm{safe}}]$ 内：

\[
E_{\mathrm{hi}}^{\mathrm{safe}} = e_{\max} - M_{\mathrm{up}}, \qquad
E_{\mathrm{lo}}^{\mathrm{safe}} = e_{\min} - M_{\mathrm{lo}}.
\]

**推导验证**：若 $E_{\mathrm{now}} \le E_{\mathrm{hi}}^{\mathrm{safe}}$，则对任意 $k \le M_{\mathrm{corr}}$，$E_{\mathrm{now}} + \mathrm{CumB}_k \le (e_{\max} - M_{\mathrm{up}}) + M_{\mathrm{up}} = e_{\max}$；同理 $E_{\mathrm{now}} \ge E_{\mathrm{lo}}^{\mathrm{safe}}$ 保证 $E_{\mathrm{now}} + \mathrm{CumB}_k \ge (e_{\min} - M_{\mathrm{lo}}) + M_{\mathrm{lo}} = e_{\min}$。反之，若当前主动调整后的内部能量超出该走廊，则未来存在至少一个时刻仅执行已知日前计划就会发生充电溢出或放电枯竭——这就从数学上给出了**充要的安全状态边界**！

在当前这一步，设 LP 或基础策略给出的内部能量净增量指令为 $\Delta E_{\mathrm{lp}}$，定义当前步允许的内部能量净增量区间：

\[
\Delta E_{\mathrm{upper}} = \max\!\big(0,\ E_{\mathrm{hi}}^{\mathrm{safe}} - E_{\mathrm{now}}\big), \qquad
\Delta E_{\mathrm{lower}} = -\max\!\big(0,\ E_{\mathrm{now}} - E_{\mathrm{lo}}^{\mathrm{safe}}\big),
\]

修正后的内部能量净增量 $\Delta E = \min\big(\Delta E_{\mathrm{upper}},\ \max(\Delta E_{\mathrm{lower}},\ \Delta E_{\mathrm{lp}})\big)$（当 $\Delta E_{\mathrm{lower}} > \Delta E_{\mathrm{upper}}$ 走廊上下界冲突的罕见极端情形，上限优先 `min(upper, ...)`，即绝对保证不再继续净充电撑大溢价风险），再映射回充放电功率：
- 若 $\Delta E > \Delta E_{\mathrm{lp}}$（需要多放/少充），优先削减充电指令 $c_{\mathrm{adj}} = \max(0, c_{\mathrm{req}} - \Delta / \eta_c)$（其中 $\Delta = \Delta E - \Delta E_{\mathrm{lp}}$），其次增加放电；
- 若 $\Delta E < \Delta E_{\mathrm{lp}}$（需要少充/多放），优先削减放电指令 $d_{\mathrm{adj}} = \max(0, d_{\mathrm{req}} + \Delta \cdot \eta_d)$（注意 $\Delta < 0$），其次增加充电。

**关键工程性质（区别于粗暴 SOC 截断）**：
1. **绝不强迫“负电价贱卖放电”**：当电池已经因为历史原因高于 $E_{\mathrm{hi}}^{\mathrm{safe}}$ 时（例如 $E_{\mathrm{now}} > E_{\mathrm{hi}}^{\mathrm{safe}}$），$\Delta E_{\mathrm{upper}} = \max(0, E_{\mathrm{hi}}^{\mathrm{safe}} - E_{\mathrm{now}}) = 0$——它只**禁止继续净充电**（阻止风险扩大），而**不会强迫立即放电把 SOC 拉回走廊**（因为若在负电价 $P_{\mathrm{RT}} < 0$ 时强行放电，会把电量倒贴钱卖给电网！）。同样当 $E_{\mathrm{now}} < E_{\mathrm{lo}}^{\mathrm{safe}}$ 时，$\Delta E_{\mathrm{lower}} = -\max(0, E_{\mathrm{now}} - E_{\mathrm{lo}}^{\mathrm{safe}}) = 0$，只禁止继续净放电、不强迫立即高价买电。这一非对称设计（`max(0, ...)` 单侧夹紧）是我们多轮实验验证后定型的关键，既保护了未来日前合约的可交割空间，又不制造当下新的负电价贱卖损失。
2. **日放电配额保护（Quota Protect）**：附加约束当前步放电不能透支当日剩余时段已公布的日前计划放电需求 `Σ future d_da`，避免非日前提前放空导致当日晚间日前放电合约无法履约。

### 18.7 第二层防御：库存市值调整 NAV Alpha 熔断与追赶收敛（NAV Alpha Circuit Breaker with Catch-up）

走廊安全盾解决了“物理上能不能接货”的问题，但若现货价格出现持续的、未被日前预见到的逆向趋势，主动策略相对纯被动基线仍可能产生超额回撤。为此我们同步维护一个**纯被动影子电池**（与主动策略共享同一个初始状态、同一份日前计划 $(c_{\mathrm{da}}, d_{\mathrm{da}})$、同一个物理可行性投影规则，但不做任何主动偏离，逐时记录其内部能量 $E_{\mathrm{pass}}$ 和累计实现净现金流 $R_{\mathrm{pass}}^{\mathrm{cum}}$）。

定义**库存市值调整的相对净值超额收益（Mark-to-Market NAV Alpha）**：

\[
\mathrm{Alpha}_{\mathrm{NAV}}(t) = \Big(R_{\mathrm{act}}^{\mathrm{cum}}(t) - R_{\mathrm{pass}}^{\mathrm{cum}}(t)\Big) + \frac{E_{\mathrm{act}}(t) - E_{\mathrm{pass}}(t)}{\eta_d} \cdot P_{\mathrm{RT}}(t).
\]

**经济学与会计含义**：右侧第一项是主动策略相对被动基线的**已实现累计现金流差额**；第二项把当前主动策略比被动策略多囤（或少囤）的内部电量 $(E_{\mathrm{act}} - E_{\mathrm{pass}})$ 按放电效率 $\eta_d$ 折算成当前时刻可对外交付的交流侧电量，再乘以**当前已出清的实时现货价格 $P_{\mathrm{RT}}(t)$** 进行市值重估（Mark-to-Market），得到未实现库存公允价值差额。

- **消除“早盘购电现金流误判”**：当主动策略与被动策略当前库存完全相等 $E_{\mathrm{act}}(t) = E_{\mathrm{pass}}(t)$ 时，库存市值项精确为 0，$\mathrm{Alpha}_{\mathrm{NAV}}(t) = R_{\mathrm{act}}^{\mathrm{cum}}(t) - R_{\mathrm{pass}}^{\mathrm{cum}}(t)$ **精确等于主动策略相对被动基线的真实超额收益**！如果主动策略只是比被动多买了一些电（库存更高 $E_{\mathrm{act}} > E_{\mathrm{pass}}$）而现金流暂时为负，这些电在现货市场的潜在出售/替代价值已被第二项补偿计入，不会触发误杀。
- **锁存熔断（Latching Circuit Breaker）**：当 $\mathrm{Alpha}_{\mathrm{NAV}}(t) \le -\theta_{\mathrm{stop}}$（`alpha_stop_yuan`）时，当日锁存置位 `tripped_today = True`（锁存一旦触发当日不再因盘中反弹解除，避免反复开平仓震荡打脸），次日零点自动复位重新评估。
- **追赶收敛（Catch-up Convergence）而非简单“一刀切归零”**：进入熔断状态后，策略并不是粗暴地把自己的 SOC 立刻砸向 `s_init`（那样可能为了强行对齐库存在极端价格下产生新的贱卖损失），而是以日前中标计划 $(c_{\mathrm{da}}, d_{\mathrm{da}})$ 为基础，**仅当实时价格 $P_{\mathrm{RT}}(t)$ 处于当日日前均价 $P_{\mathrm{DA}}^{\mathrm{day,avg}} \pm \text{catch\_price\_tol}$（默认 `±0.05` 元/kWh）的合理容忍带内时**，才在 `catch_up_hours` 时间尺度（如 1.0 h 或 1.5 h）内平滑地补电/多放，使库存缺口 $(E_{\mathrm{pass}} - E_{\mathrm{act}})$ 按指数时间常数收敛归零。换言之：**只在价格不贵也不贱的时刻悄悄把仓位调回被动轨道，在尖峰或负电价时段严守日前计划不动**——这就是为什么它能同时做到“锁死左尾深亏”又“保留正常波动日的主动超额收益”。

### 18.8 非预见因果性证明与篡改审计协议

**定理 18.2（严格因果非预见性）**：`DELIVER-Guard`（`deliver_safe` 与 `deliver_boost` 预设）在任意时刻 $t$ 的实际充放电决策 $(c_{\mathrm{real}}(t), d_{\mathrm{real}}(t))$ 与内部状态（$E_{\mathrm{act}}, E_{\mathrm{pass}}, R_{\mathrm{act}}^{\mathrm{cum}}, R_{\mathrm{pass}}^{\mathrm{cum}}, \mathrm{tripped\_today}$）仅为以下 $\mathcal{F}_t$ 可测信息的函数：
1. 截至 $t$ 时刻已公布确定的日前中标计划 $(c_{\mathrm{da}}(\tau), d_{\mathrm{da}}(\tau))$（未来时段日前计划若在日前市场统一出清公布，则属于先验已知常数）；
2. 截至当前时刻已实现的实时价格序列 $\{P_{\mathrm{RT}}(\tau) : \tau \le t\}$ 与当日日前均价 $P_{\mathrm{DA}}^{\mathrm{day,avg}}$（由已公布的日前价格决定）；
3. 历史执行到 $t$ 时刻的物理库存 $E_{\mathrm{act}}(t), E_{\mathrm{pass}}(t)$ 与历史累计现金流。

内部决策过程不调用任何未来实时价格索引（内层滚动 LP 的场景价格由在线因果生成器 `generate_adaptive_scenarios` 基于历史残差与在线波动率生成，不读取真实未来 `p_rt` 序列）。因此，**若仅篡改 $t_{\mathrm{cut}}$ 之后的真实未来价格序列**（将 `p_rt[cut_step:]` 替换为任意极端值），则对所有 $\tau < t_{\mathrm{cut}}$，上述全部可测输入逐位不变，从而历史充放电轨迹严格逐位不变：

\[
\max_{\tau < t_{\mathrm{cut}}} |c_{\mathrm{real}}^{\mathrm{orig}}(\tau) - c_{\mathrm{real}}^{\mathrm{pert}}(\tau)| = 0, \qquad
\max_{\tau < t_{\mathrm{cut}}} |d_{\mathrm{real}}^{\mathrm{orig}}(\tau) - d_{\mathrm{real}}^{\mathrm{pert}}(\tau)| = 0.
\]

正式模块 `non_anticipation_snap_guard_check` 实现了这一扰动实验，冻结盲测脚本在独立盲测种子 `830007` 上对两预设各取 3 个切点（17%、43%、79% 处）做硬断言，实测结果全部**严格等于 `0.0` kWh**（非近似误差，是逐位比特级一致）。

### 18.9 样本内开发与独立样本外盲测隔离协议（防止数据泄露）

为了回答“DELIVER-Guard 的参数是不是针对特定测试种子调出来的过拟合产物”这一灵魂拷问，本研究执行了比常规回测更严格的**双重隔离纪律**：

| 数据集角色 | 随机种子区间 | 路径数 N | 单路径天数 | 波动档位 | 用途边界 |
| --- | --- | --- | --- | --- | --- |
| 样本内开发集（In-Sample Dev） | `710000..710015` | 16 | 28 天 | 8x | **仅**用于故障机理解剖与 `SnapGuardConfig` 超参数选择，参数一旦选定即硬编码冻结进 `snap_guard._PRESETS` |
| 独立样本外盲测（Out-of-Sample Blind） | `830000..830047` | 48（每档） | 28 天 | 1x / 4x / 8x 正式盲测 + 12x 超极端外推压力档 | **从未参与任何超参数调节、阈值试验或机理试错**（全仓代码与文档从未使用 `830000` 前缀种子），一次性运行到底并原样冻结输出 |
| 抽样独立新种子（网页实时实验台默认值） | 如 `88001` 等 | 用户自设 | 3–21 天 | 用户滑块调节 | 用于前端交互实时仿真，不进入冻结基准结论 |

**配对统计检验口径**：所有 6 个策略（`passive_da`、`lp_mpc_ar1`、`dev_snap_cvar`、`parb_snap`、`deliver_safe`、`deliver_boost`）在每一条价格路径上由同一进程共享完全相同的 `PriceProcessData` 与日前计划依次闭环运行（严格同种子配对）。跨路径均值差、P5 差的置信区间采用 3,000 次路径级非参数配对 Bootstrap 重采样估计（保持同一路径内两策略的配对相关性），显著性辅以配对 t 检验 $p$ 值交叉验证。收益风险指标为确定性计算（不受多进程 CPU 调度影响），而**决策墙钟耗时**额外在并行 worker 全部退出后由单一主进程独占顺序实测并单独报告，绝不把多进程争抢 CPU 的耗时冒充独占性能。

所有结果冻结于 `docs/snap_guard_benchmark.json`，README 表格由 `src/bess_arbitrage/frozen_report_tables.py` 直接从该 JSON 生成并由 `pytest` 逐字符比对。

### 18.10 独立样本外盲测结果数值档案与“池化 P5 vs 逐路径 P5”统计口径辨析

以下数值直接取自正式运行冻结文件 `docs/snap_guard_benchmark.json`（`is_smoke_run=false`，样本外种子 `830000..830047`，每档 48 路径 × 28 天 = 1,344 个盲测日/策略，现货价格均为合成演示数据）：

| 策略 ID | 样本外 8x 日均净收益 (元/日) | 日度合并标准差 (元) | 池化 P5 (元) | 池化 b5% (元) | 全局最差单日 (元) | 亏损日占比 (%) | 日均罚款 (元) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `passive_da` | 831.52 | 29.77 | 784.16 | 769.80 | 736.56 | 0.00 | 0.00 |
| `lp_mpc_ar1` | 1073.58 | 680.46 | 82.54 | -377.79 | -3105.00 | 4.09 | 180.11 |
| `dev_snap_cvar` | 960.18 | 523.57 | 216.27 | -129.60 | -1379.98 | 2.68 | 154.28 |
| `parb_snap` | 906.31 | 335.30 | 514.23 | 208.61 | -837.84 | 1.04 | 69.59 |
| `deliver_safe` | 849.87 | 158.94 | 683.95 | 565.80 | 25.90 | 0.00 | 16.51 |
| `deliver_boost` | 918.40 | 347.78 | 554.72 | 287.05 | -486.14 | 0.60 | 62.82 |

**相对上一代旗舰 `parb_snap` 的配对统计检验（3,000 次路径级配对 Bootstrap，8x 档）**：

| 配对对比 | 日均差均值 (元/日) | 日均差 95% CI | 配对 t 检验 p | 日均胜出路径占比 | 逐路径 P5 差均值 (元) | 路径 P5 改善占比 |
| --- | --- | --- | --- | --- | --- | --- |
| `deliver_safe` vs `parb_snap` | -56.45 | [-71.22, -41.23] | 3.385e-09 | 14.6% | +116.52 | 77.1% |
| `deliver_boost` vs `parb_snap` | +12.09 | [-7.23, +31.97] | 0.2307 | 50.0% | -6.19 | 47.9% |

**统计口径的严格数学区分（防止误读左尾指标）**：
1. **池化分位数 $Q_{\mathrm{pool}}(p)$**：将全部 $N_{\mathrm{paths}} \times D$ 个日度净收益合并为单一经验分布 $\hat{F}_{\mathrm{pool}}(x) = \frac{1}{N_{\mathrm{paths}} D} \sum_{i=1}^{N_{\mathrm{paths}}} \sum_{d=1}^{D} \mathbf{1}\{r_{i,d} \le x\}$ 后取 $p$ 分位数。对 $N_{\mathrm{paths}}=48, D=28$ 与 $p=5\%$，总样本 1,344 个，尾部样本约 $67.2$ 个，由跨路径最极端的深尾日决定。
2. **逐路径分位数均值 $\overline{Q}_{\mathrm{path}}(p)$**：$\frac{1}{N_{\mathrm{paths}}} \sum_{i=1}^{N_{\mathrm{paths}}} \hat{Q}_{i}(p)$，其中每条路径仅 $D=28$ 个观测，$\hat{Q}_{i}(0.05)$ 仅依赖排序后的第 1–2 个最小观测（有效尾样本仅 $1.4$ 个），估计方差远大于池化分位。
3. **为何 `deliver_boost` 池化 P5 高 `+40.49` 元而逐路径 P5 均值差为 `-6.19` 元**：`deliver_boost` 对**极端左尾 0.5%–3% 区域**的截断效应更强（全局最差单日由 `-837.84` 收窄至 `-486.14`，池化 b5% 由 `208.61` 升至 `287.05`），推高了大样本池中的尾部位置；但在部分中弱路径上锁存熔断亦可能减少个别日内回补弹性，令各 28 日小样本第 1–2 差日的均值互有抵消（路径改善占比 `47.9%` 接近随机抛硬币水平）。因此科学结论必须表述为：**`deliver_boost` 改善的是深尾极值区与整体深尾均值，而非每条路径的小样本分位数一致改善，其日均收益点估计优势亦未达统计显著（CI 跨 0）**。同理，`deliver_safe` 日均差显著为负（`-56.45` 元/日，p=3.38e-09）是其以确定性日均收益购买“1,344 天零亏损日、最低波动与最低罚款”的明确对价。

**超极端 `12x` 外推压力档（超出基准波动范围，仅作韧性极限参考）**：`parb_snap` 池化 b5% 为 `-656.62` 元/日、池化 P5 为 `76.54` 元/日、全局最差单日 `-3367.31` 元、亏损日占比 `4.69%`；`deliver_safe` 池化 b5% 仍为正 **`218.50` 元/日**、池化 P5 为 `575.76` 元/日、亏损日占比降至 `0.97%`，但全局最差单日受 `reopt_hours=2h` 重优化间隔价格跳空穿透影响达到 `-1700.40` 元——清晰印证了走廊盾防“慢性欠交割”，但无法消除“两步决策之间瞬时价格跳变”的物理执行间隙风险。

**干净单进程独占决策墙钟（28 天、8x 波动、取 6 抽样路径内部 `decision_wall_s` 均值，无并行 CPU 争抢）**：

| 策略 ID | 单路径 28 天决策墙钟 (s) | 折算单重优化步均摊耗时 |
| --- | --- | --- |
| `passive_da` | 0.0017 | 0.0 ms/步（336 次滚动重优化） |
| `lp_mpc_ar1` | 0.9175 | 2.7 ms/步（336 次滚动重优化） |
| `dev_snap_cvar` | 1.4655 | 4.4 ms/步（336 次滚动重优化） |
| `parb_snap` | 1.4691 | 4.4 ms/步（336 次滚动重优化） |
| `deliver_safe` | 1.6528 | 4.9 ms/步（336 次滚动重优化） |
| `deliver_boost` | 1.4610 | 4.3 ms/步（336 次滚动重优化） |

注：DELIVER-Guard 单路径决策耗时（约 1.46–1.65 s / 28 天）比纯被动基线高，源于每次重优化仍需解一个小规模内层滚动 LP（本引擎内层随机滚动规划沿用项目既有 LP-MPC 内核，而第 2 节的 6 折点精确闭式引擎针对的是单时段报价对冲子问题）；折算每次重优化约 0.14–0.15 s，远快于实时市场出清决策时间窗口。

<!-- END:METHODOLOGY_CF_GUARD -->

<!-- BEGIN:METHODOLOGY_DEMAND_MFR -->
## 增量方法学补篇：月度最大需量电费盾与 MFR 最小必要预放电

### A. 月度最大需量计费与峰值锁死控制律（`demand_shield.py`）

1. **窗口平均功率与月最大需量**：关口购电功率严格非负（防逆流）$P_g(t)=\max(0, P_L(t)+P_c(t)-P_d(t))$。对窗口长度 $W$（采样点数，须满足窗口分钟数为采样间隔分钟数的整数倍），月计费最大需量 $D_m = \max_t \bar{P}_g(t; W)$（滑差窗口口径）。
2. **基本电费函数（同源 `billing.py`）**：按需量计费且满足月每 kVA 电量 $E_m / S_{kVA} \ge 260$（或按配置阈值）且启用 526 折扣时，适用单价 $p_d' = 0.9 p_d$，否则 $p_d'=p_d$。分段基本电费为：
$$F_{\text{基本}} = \min(D_m, D_c)\,p_d' + \max(0, D_m-D_c)\,p_d' \cdot m_{\text{excess}}$$
按容量计费时 $F_{\text{基本}} = S_{kVA} \cdot p_{\text{cap}}$ 与削峰动作无关（边际基本电费节省为 0）。
3. **锁死感知与免费充电包络**：仅用截至上一时刻 `t-1` 已写入 `grid_kw[:t]` 的历史序列计算 $D_{\text{so far}}(t)$（严禁把当前步未削峰负荷混入）。当 $D_{\text{so far}} > D_{\text{cap}} + \delta_{\text{tol}}$（$\delta_{\text{tol}}=1.0\text{ kW}$）时进入锁死态：不追加额外削峰放电（`d_extra_shave_kw=0`），但充电受 $P_c \le \max(0, \max(D_{\text{cap}}, D_{\text{so far}})-P_L)$ 包络限制；未锁死时允许在基础计划 $d_{\text{base}}$ 上叠加 $\max(0, P_L+P_c-P_d - D_{\text{cap}})$ 削峰量，统一经净功率互斥分解、防逆流截断与 `project_step_feasible` 物理投影。
4. **口径边界声明**：默认 `target_cap_ratio=0.92` 乘全月无储能最大需量属于月末评估口径；非预见篡改测试通过显式固定 `target_cap_kw` 验证（固定事前目标下篡改第 10 天后的负荷和电价，前 10 天充放电动作差异严格 `0.0`）。默认基准套利阈值只取首日 24h 电价分位数一次性锁定，不引用未来日价格分布。默认需量单价 42 元/(kW·月) 为演示参数，默认未开启 526 折扣（与界面初始未勾选一致，用户可勾选切换九折情景）。

### B. MFR 最小必要预放电（`mfr_governor.py`）

- 定义未来 $H_{\text{look}}$（默认 12h）内日前充电内部能量 $b_{\text{da}}$ 的累积前缀和 $S_j = \sum_{k=1}^{j} b_{\text{da}}(t+k)$，取最大累计充电需求 $M_{\text{up}} = \max_j S_j$ 及达到峰值的最小步数下标 $j_{\max}$，则到达该峰值前的均匀摊销步数为 $n_{\text{rem}} = j_{\max}+1$。
- 安全起始能量上界 $e_{\text{safe}} = E_{\max} - M_{\text{up}}$；超额电量 $E_{\text{exc}} = e_{\text{now}} - e_{\text{safe}}$ 超过死区 $\varepsilon_{\text{dead}}=2.0\text{ kWh}$ 时，最小目标内部释放量 $\Delta E_{\text{rel}} = \alpha \cdot E_{\text{exc}} / n_{\text{rem}}$（默认 $\alpha=1.0$），折算目标交流放电 $\Delta E_{\text{ac}} = \eta_d \Delta E_{\text{rel}}$。若原请求放电 $d_{\text{req}} \cdot \Delta t$ 已大于等于该目标则原样放行（绝不压制经济性主动放电）。
- 物理保护上限：可用交流放电配额受 `(daily_dis_budget - used_dis_day - rem_da_dis)` 剩余空间、SOC 高于 $E_{\min}$ 的可放空间 $\eta_d(e_{\text{now}}-E_{\min})$ 与单机额定功率 `p_slot_e` 三重封顶。预放电先于后续滚动 LP 执行时按修正后的 SOC 与预算推进闭环；模块同时输出结算恒等式残差与欠交割电量指标供审计。
- 为什么没采用“全时域强制拉回走廊”：研发原型曾测试把每步 $\Delta E$ 强行投影进下一步安全区间与按相对日前偏差阈值砍单两种方案，实测会破坏 LP 在低价多充、高价多放的经济调度链并在负电价时强迫放电，使 8x 单点日均收益从约 910 元恶化至 387 元、最差日跌至 -1,552 元，因此果断否决，只保留稀疏触发的 MFR。
<!-- END:METHODOLOGY_DEMAND_MFR -->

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
