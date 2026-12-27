# 贡献指南（Contributing）

感谢你愿意为工商业储能峰谷套利测算工具贡献力量！本项目希望同时保持**领域严谨性**和**代码可验证性**。

## 开发环境准备

```bash
git clone https://github.com/LHC-0305/bess-arbitrage.git
cd bess-arbitrage
python -m venv .venv
# Windows: .venv\Scripts\Activate.ps1
# Linux/macOS: source .venv/bin/activate
python -m pip install -e ".[dev]"
```

提交 Pull Request 前请确保在本地执行并通过：

```bash
ruff check .
pytest -q
```

## 代码约定

- 支持 Python 3.10+，遵循 `pyproject.toml` 中的 ruff 规则（行宽 100，忽略 E501，启用 `E, F, I, W, UP, B`）。
- 内部金额计算一律使用**元**（浮点 `float`），仅在展示与导出层转换为“万元”；内部单位换算集中在 `ui_state.py` 与 `labels.py`。
- **参数新增分「双轨制」（v0.4.0 起明确纪律）**：
  - **轨道 A：核心物理规则参数**（改变充放电行为、电池约束、电价时段或主引擎原生财务字段）才在 `models.py` 的 `BatteryParams` / `FinancialParams` / `DispatchConfig` / `SimulationConfig` 中添加字段（`__post_init__` 校验抛 `ConfigValidationError`），并同步 `ui_state.py`（百分比加 `_pct` 后缀并乘/除 100，万元字段乘/除 `1e4`）、`webapp.py` 高级参数区、`labels.py` 与 `export.py` 中文标签单位，且补充 `to_json`/`from_json` 往返与**配置指纹变更预期检查**测试。注意：改动 `SimulationConfig` 序列化字段会改变旧 `config.json` 指纹，必须谨慎评估兼容性！
  - **轨道 B：跨切面测算与结构参数（优先采用，v0.4 五大模块即此模式）**：寻优造价结构（`PowerCapexParams`）、EMC 合同条款（`EMCContractParams`）、增值税与宽限期（`VATTaxParams`）、风险抽样区间（`RiskBounds`）等**独立扩展模型**，一律新建独立 `@dataclass` 参数对象，通过组合原引擎公开函数（`run_physical_simulation`、`run_project_from_physical`、`compute_monthly_bill`、`compute_financing_report` 等）实现，**不要为了传参方便就往 `SimulationConfig` 塞字段**。这样能保护旧 `config.json` 指纹与 `verify` 30 项复算契约零破坏。网页端交互按复杂度分流：轻计算放 `webapp.py` 或 `webapp_v040.py` 实时联动；重 LP 任务放 `webapp_v040.py` 采用按钮显式触发 + `@st.cache_data` 包装，`st.session_state` 只存纯参数字典（不塞庞大结果对象），导出时校验缓存参数与当前配置一致。
- 优先保持**物理约束与现金流口径的一致性**：任何改变充放电行为的因素都要考虑是否需要重跑调度；仅影响财务参数的因素（如单价、折现率、运维费率）可复用 `evaluate_financials` 精确重算。

## ⚡ 特别规则：如何贡献“真实地区官方电价”预设

由于分时电价政策具有强时效性和地域差异（各地发改委/电网公司会不定期调整时段划分与浮动比例），本项目对内置电价预设执行严格的**来源标注纪律**：

1. **禁止把教学构造电价命名为某省真实政策电价**（如不得把自编价格命名为 `jiangsu_2025_official`）。
2. 新增任何声称“官方现行/历史执行”的电价预设，PR 描述与代码注释中必须同时提供：
   - **发文机关与文号**（例如“××省发展和改革委员会《关于进一步完善分时电价机制有关事项的通知》（×发改价格〔20××〕××号）”）；
   - **官方公告原文 URL**（`gov.cn`、发改委官网或电网公司官方公告页面，不接受自媒体二手截图作为唯一依据）；
   - **明确执行日期区间**（生效日期与废止/失效日期，若已废止需标注 `historical` 或放在独立历史目录）；
   - **适用对象说明**（如一般工商业 1–10kV、两部制/单一制、代理购电价格 vs 直接交易用户等，因为工商业结算电价通常还包含代理购电价格、输配电价、政府性基金及附加的分时浮动规则）。
3. 代码层面：对应 `TariffPreset` 的 `is_official` 只有在满足上述材料后才允许标为 `True`，且 `source_note` 必须写明文号与执行日期；若只是参考官方价差结构但自行取整/简化，必须标 `is_official=False` 并说明“参考某政策时段结构简化的教学示例”。
4. 建议在独立 JSON/配置文件中附带 `policy_valid_from`、`policy_valid_until` 元数据（政策库规划与最新演进见 `docs/ROADMAP.md`）。

## 报告 Bug 与提出建议

请优先在 GitHub Issues 提交，并尽量附带：
- Python 版本、操作系统、依赖版本（`pip freeze` 关键部分）；
- 可直接复现的 `config.json`（网页端「导出与复算说明」可直接下载）或最小规则列表；
- 期望结果与实际结果（如已知的手算值或理论边界）。

## 行为准则

友善、就事论事，尊重不同背景贡献者。技术分歧尽量用可复算的算例和基准测试说话。
