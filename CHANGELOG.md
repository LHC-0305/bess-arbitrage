# 更新日志（Changelog）

本项目遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/) 的格式约定。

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

