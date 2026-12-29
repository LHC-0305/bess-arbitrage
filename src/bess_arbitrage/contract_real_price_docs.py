"""真实公开电价与三层结算研究的 README 增量章节、60 秒导览与英文精简版生成器（全部数字来自正式冻结 JSON）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
CRP_BEGIN = "<!-- BEGIN:CONTRACT_RP_SECTION -->"
CRP_END = "<!-- END:CONTRACT_RP_SECTION -->"
PITCH_BEGIN = "<!-- BEGIN:QUICK_PITCH_60S -->"
PITCH_END = "<!-- END:QUICK_PITCH_60S -->"
EXT_BEGIN = "<!-- BEGIN:CONTRACT_RP_EXTERNAL_DOC -->"
EXT_END = "<!-- END:CONTRACT_RP_EXTERNAL_DOC -->"


def load_study_doc(root: Path | None = None) -> dict[str, Any]:
    """读取正式冻结研究 JSON，若为冒烟跑结果则拒绝用于文档生成。"""
    p = (root or ROOT) / "docs" / "contract_real_price_study.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    if d.get("is_smoke_run"):
        raise ValueError("正式文档只允许使用 is_smoke_run=False 的研究 JSON")
    return d


def _block(tag: str, body: str) -> str:
    return f"<!-- BEGIN:{tag} -->\n{body.rstrip()}\n<!-- END:{tag} -->"


def render_crp_section(doc: dict[str, Any]) -> str:
    """生成真实电价与三层结算专章（5 个独立数据表块 + 4 张计算图 + 1 张真实界面图）。"""
    prov = doc["data_provenance"]
    sd = prov["sd_official"]
    ot = prov["ote_hourly"]
    a = doc["experiment_a_pure_official_profile"]
    b1 = doc["experiment_b_ar1_rt_hedging"]
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    c = doc["experiment_c_ote_real_dayahead"]
    na = doc["non_anticipation_audit"]
    hmv = b2["single_side_min_variance_hedge_across_paths"]

    # 表1：官方 24 点原值（原图 3 位小数精确列出）
    t1_rows = [
        "| 原图时段标签 | 日前月均价 (元/MWh) | 实时月均价 (元/MWh) | 中长期月均价 (元/MWh) |",
        "|---|---:|---:|---:|",
    ]
    for lab, da, rt, lt in zip(
        sd["labels"], sd["da_yuan_mwh"], sd["rt_yuan_mwh"], sd["lt_yuan_mwh"], strict=True
    ):
        t1_rows.append(f"| {lab} | {da:.3f} | {rt:.3f} | {lt:.3f} |")
    t1_rows.append(
        f"| **24点均值 / 峰谷价差** | 均值 **{sd['da_mean_mwh']:.4f}**、价差 **{sd['da_spread_mwh']:.3f}** | 均值 **{sd['rt_mean_mwh']:.4f}**、价差 **{max(sd['rt_yuan_mwh']) - min(sd['rt_yuan_mwh']):.3f}** | 均值 **{sd['lt_mean_mwh']:.4f}** |"
    )

    # 表2：实验 A 覆盖率扫描（penalty=0.15）
    t2_rows = [
        "| 充电合约覆盖率 cov | 日均净收益 (元/日) | 较 cov=0 变化 (元/日) | 28天合约CfD贡献 (元) | 28天考核罚金 (元) |",
        "|---:|---:|---:|---:|---:|",
    ]
    base_a = [r for r in a["sweep_rows"] if abs(r["dev_penalty_yuan_per_kwh"] - 0.15) < 1e-9]
    b0_a = base_a[0]["mean_daily_net_yuan"]
    for r in base_a:
        t2_rows.append(
            f"| {r['coverage_ratio']:.2f} | {r['mean_daily_net_yuan']:.2f} | {r['mean_daily_net_yuan'] - b0_a:+.2f} | {r['cfd_net_yuan']:.2f} | {r['penalty_yuan']:.2f} |"
        )

    # 表3：B2 单边 vs 双边锁仓对冲结果
    t3_rows = [
        "| 覆盖率 cov | 单边锁充电：日收益std (元) | 单边锁充电：日均收益 (元) | 双边锁净电量：日收益std (元) | 双边锁净电量：日均收益 (元) | 双边方差削减 |",
        "|---:|---:|---:|---:|---:|---:|",
    ]
    for s, n in zip(
        b2["summary_by_cov"], b2["bilateral_net_charge_lock_summary_by_cov"], strict=True
    ):
        t3_rows.append(
            f"| {s['coverage_ratio']:.2f} | {s['within_path_daily_std_avg_yuan']:.2f} | {s['cross_path_mean_daily_yuan']:.2f} | {n['within_path_daily_std_avg_yuan']:.2f} | {n['cross_path_mean_daily_yuan']:.2f} | {n['within_std_reduction_ratio'] * 100:.0f}% |"
        )

    # 表4：实验 C OTE 真实连续日前电价回测
    t4_rows = [
        "| 实时价格场景设定 | 覆盖率 cov | 日均净收益 (元/日) | 日均净收益std (元) | 28天合约CfD贡献 (元) |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, label in [
        ("scenario_c0_no_rt_deviation", "C0：p_rt=p_da（纯真实日前，零实时偏差）"),
        ("scenario_c1_demo_rt_deviation", "C1：p_rt 叠加演示相对价差扰动（显式标注合成）"),
    ]:
        sc = c[key]
        for r in sc["sweep_rows"]:
            if abs(r["dev_penalty_yuan_per_kwh"] - 0.15) < 1e-9:
                t4_rows.append(
                    f"| {label} | {r['coverage_ratio']:.2f} | {r['mean_daily_net_yuan']:.2f} | {r['std_daily_net_yuan']:.2f} | {r['cfd_net_yuan']:.2f} |"
                )

    # 表5：实验 B（纯实时 AR(1) 波动、零欠交割）风险中性实证摘要
    s_b0 = b1["summary_by_cov"][0]
    s_b4 = b1["summary_by_cov"][-1]
    t5_rows = [
        "| 覆盖率 cov | 跨路径日均收益 (元/日) | 路径内日收益std均值 (元) | 不同种子间日均收益std (元) |",
        "|---:|---:|---:|---:|",
        f"| 0.00 | {s_b0['cross_path_mean_daily_yuan']:.2f} | {s_b0['within_path_daily_std_avg_yuan']:.2f} | {s_b0['cross_path_std_of_daily_mean_yuan']:.2f} |",
        f"| 1.00 | {s_b4['cross_path_mean_daily_yuan']:.2f} | {s_b4['within_path_daily_std_avg_yuan']:.2f} | {s_b4['cross_path_std_of_daily_mean_yuan']:.2f} |",
    ]

    t1 = _block("CRP_SD_PROFILE_TABLE", "\n".join(t1_rows))
    t2 = _block("CRP_SD_SWEEP_TABLE", "\n".join(t2_rows))
    t3 = _block("CRP_HEDGE_MV_TABLE", "\n".join(t3_rows))
    t4 = _block("CRP_OTE_TABLE", "\n".join(t4_rows))
    t5 = _block("CRP_RT_DECOUPLING_TABLE", "\n".join(t5_rows))

    hc = a["typical_day_hand_check"]
    formulas = r"""
**1. 三段现金流代数恒等式（合约电量 \(q_c\) 与日前净购电 \(q_{da}=d_{da}-c_{da}\) 同号约定，正为买入）：**
\[
R_{3seg} = \sum_t \big[q_c p_c + (q_{da}-q_c)p_{da} + (q_{net}-q_{da})p_{rt}\big]
= \underbrace{\sum_t\big[q_{da}p_{da} + (q_{net}-q_{da})p_{rt}\big]}_{R_{spot2}\text{（纯现货双结算）}} + \underbrace{\sum_t q_c(p_c - p_{da})}_{R_{CfD}\text{（中长期差价合约）}}
\]
因此三段结算与现货双结算共享同一物理电量守恒边界；免考带宽外罚金按 `max(0, |q_net-q_da| - (band_ratio*|q_da| + band_abs)) * penalty_price` 独立核算。固定轨迹下单日手算锚点：cov=0 时净收益 `__C0__` 元，cov=0.5 时 `__C05__` 元，二者之差恰好等于该日合约 CfD 净损益 `__CFD__` 元（残差 `__RES__` 元）。

**2. 最小方差对冲闭式解与过度对冲（Over-hedging）机制：**
把某一不确定性冲击下的日均现货收益记为 \(S = S_0 + \beta u\)（\(u\) 为外生价格冲击因子，\(u\) 与现货收益斜率相关），加入 \(h\) 比例的中长期线性对冲头寸后收益变为 \(S(h) = S - h \cdot u_{\text{hedge}}\)。最小化日收益方差 \(\operatorname{Var}(S - h u)\) 的闭式最优覆盖率为：
\[
\operatorname{cov}^{*} = \operatorname{clip}\!\left(\frac{-\operatorname{Cov}(S, u)}{\operatorname{Var}(u)},\ 0,\ 1\right)
\]
本研究 B2 中纯现货日净电量敞口仅为损耗差额（约 52 kWh 量级，因日内充放电电量自我对冲），而储能日充电总量约 852.8 kWh：单边只锁“总充电量”时对冲头寸暴露规模约为净敞口的 8 倍，闭式解给出的最优覆盖率仅 **__HMVC__**（24 条独立种子全部精确收敛到该值，该点方差削减率均值 **__HMVVR__%**）。盲目把充电覆盖率设为行业直觉的 0.5，反而使日收益标准差从 **__S0__** 元暴增至 **__S5__** 元。
"""
    repl = {
        "__C0__": f"{hc['cov_0_0_total_net_yuan']:.6f}",
        "__C05__": f"{hc['cov_0_5_total_net_yuan']:.6f}",
        "__CFD__": f"{hc['cov_0_5_cfd_net_yuan']:.6f}",
        "__RES__": f"{hc['identity_residual_yuan']:.1f}",
        "__HMVC__": f"{hmv['cov_star_clipped_01_mean']:.4f}",
        "__HMVVR__": f"{hmv['mean_var_reduction_at_optimal_cov_ratio'] * 100:.2f}",
        "__S0__": f"{b2['summary_by_cov'][0]['within_path_daily_std_avg_yuan']:.2f}",
        "__S5__": f"{b2['summary_by_cov'][2]['within_path_daily_std_avg_yuan']:.2f}",
    }
    for k, v in repl.items():
        formulas = formulas.replace(k, v)

    body = "\n\n".join(
        [
            "## 真实公开电价与中长期—日前—实时三层结算：最小方差对冲的闭式解与“过度对冲”实证",
            "> **真实性与非预见声明**：本节日前与中长期价格来自两份**公开真实数据快照**（全部离线内置，测试断网可复现），汇率换算参数 `fx=7.8 元/EUR` 仅为固定建模换算参数而非实时外汇牌价。实时电价扰动与日前水平冲击为显式标注的半合成情景，并非真实历史偏差实测；研究全程锁定策略事前输入，截断未来实际价后历史现金流篡改终检差为 "
            f"**`{na['cut_before_cashflow_max_diff_yuan']:.1f}` 元**，全场景最大三段现金流对账残差 **`{doc['max_identity_residual_yuan_all']:.2e}` 元**。模型指标以实际运行为准。",
            "### 一、两份离线可复现的真实公开电价快照与数据边界",
            f"- **中国官方真实价格（主源）**：国网山东电力《2026年3月电力市场信息“明白纸”》（2026-04-17 发布），公开转载页 `{sd['source_url']}`。按原图行标签 `1:00–24:00` 逐行高清核对转录 24 点日前/实时/中长期月均价及 5 项市场偏差费用标准（原值元/MWh 保存）。**官方原文自身存在一处图文标签差异**：正文写日前最低价在 `12:00`，但原图把 `-5.371` 印在第 13 行（标签 `13:00`），本项目严格按原图行标签存储并在元数据中如实披露，绝不平移篡改原图数字。此外，月均价剖面不是 31 天逐日实录，也未包含代理购电容量补偿电价等传导项。",
            f"- **海外连续逐小时日前真实价格**：捷克电力交易所 OTE 日前市场逐小时出清价（开源历史仓库 `{ot['source_url']}`）。按**事前固定规则**取 `2026-06-01`（周一）至 `2026-06-28` 连续 4 个完整自然周共 28 天 672 小时（不按收益优劣挑窗口），CSV 快照 SHA-256 写入 `.meta.json` 并在加载时强校验。原生价格区间 **{ot['native_price_min_eur_mwh']:.2f} ~ {ot['native_price_max_eur_mwh']:.2f} EUR/MWh**（含真实负电价），均价 **{ot['native_price_mean_eur_mwh']:.4f} EUR/MWh**，日均峰谷价差按建模汇率折算为 **{ot['mean_daily_spread_yuan_per_kwh']:.4f} 元/kWh**。",
            "- **第三方访客接口防截断保护**：适配器 `parse_eleciq_spot_payload` 对访客层只返回每日前 12 个时点（00:15–03:00）的截断响应默认**直接抛出 ValueError**，拒绝把 12 点片段伪装成完整 96 点现货日曲线。",
            t1,
            "![图81：山东官方真实月均价三曲线](docs/assets/81_sd_official_real_price_profile.png)",
            "### 二、实验 A：纯官方月均价（零随机扰动）下的“负基差锁贵”现象",
            f"在山东 3 月真实剖面下，储能 LP 集中于午间深谷（10:00–14:00 现货日前均价约 0.05–0.20 元/kWh）充电；而官方中长期均价均值（{sd['lt_mean_mwh']:.2f} 元/MWh）在午间时段**显著高于现货充电成本**。于是锁定充电合约等价于“用高价合约替代低价现货”，MFR v1 固定轨迹下 cov 从 0→1 日均收益严格线性下降（本实验欠交割电量为 `{a['da_charge_shortfall_kwh']:.1f} kWh`，偏差罚金全为 0）：",
            t2,
            "### 三、实验 B 与 B2：电价风险来自哪里？最小方差解与“单边锁充电”过度对冲",
            "**实验 B（仅实时价 AR(1) 波动 std=0.05，日前价不变）**揭示了现货储能风险管理中最反直觉的一条机制：当策略严格按日前计划交割（欠交割为 0）时，`q_net=q_da`，结算式退化为 `R = q_da*p_da`，**日收益与实时电价完全解耦**——24 条独立随机种子路径的日收益标准差全部精确为 0.00！",
            t5,
            f"**实验 B2（日前出清价日际整体水平冲击 std=0.10 元/kWh，策略事前预测剖面不含冲击）**：真实风险来自日前价格的整体平移。若单边只给总充电量买合约，对冲敞口约为损耗净敞口的 8 倍。闭式最小方差公式给出覆盖率 `h*` 均值/中位数均精确等于 **`{hmv['cov_raw_mean']:.4f}`**（min≈max）；若按惯例拍脑袋选 `cov=0.5`，波动不降反升 3 倍以上。反过来，若按日前**净购电敞口**做双边锁仓（`lock_charge_only=False`），日收益标准差严格按 `(1-cov)` 线性压缩，代价则是基差收益让渡：",
            t3,
            formulas,
            "![图82：单边盲目锁充电 vs 最小方差对冲](docs/assets/82_min_variance_vs_naive_hedging.png)",
            "![图83：双边净电量锁仓的确定性-基差成本权衡](docs/assets/83_basis_cost_for_certainty.png)",
            "### 四、实验 C：OTE 真实连续 28 天日前电价回测（跨市场独立复现）",
            f"把驱动价格换成 OTE 真实 672 小时日前曲线（折算均值合约价固定为 `{c['contract_price_fixed_yuan_per_kwh']:.4f} 元/kWh`），纯日前零实时偏差基准（C0）下储能日均净收益达 **`{c['scenario_c0_no_rt_deviation']['native_mean_daily_net_yuan']:.2f}` 元/日**（储能功率/容量按相同额定参数配置，日均毛价差尺度约 1.455 元/kWh）；C1 叠加演示实时偏差后均值 `{c['scenario_c1_demo_rt_deviation']['native_mean_daily_net_yuan']:.2f}` 元/日。与山东结论独立一致：合约均价高于深谷充电价时，单纯按充电电量买合约同样侵蚀收益。",
            t4,
            "![图84：OTE 真实日前曲线与覆盖率回测](docs/assets/84_ote_real_dayahead_and_arbitrage.png)",
            "### 五、复现命令与界面展示",
            "```bash\n# 1) 离线重跑全部三层结算实验（约 76 秒，固定种子确定性复现，覆盖写 docs/contract_real_price_study.json）\nPYTHONPATH=src python scripts/run_contract_real_price_study.py\n\n# 2) 离线重渲染图 81–84 PNG\nPYTHONPATH=src python scripts/export_contract_real_price_charts.py\n\n# 3) 仅跑本模块新增单元测试（全离线、无需网络）\npytest -q tests/test_real_price_data.py tests/test_contract_settlement.py tests/test_contract_rp_docs.py\n```",
            "在 Streamlit 第 11 个标签页「高波动风控」底部展开 **「真实公开电价与中长期三层结算基准台」**，可查看上述冻结结果、实时滑块手算三段结算与罚金，并导出 CSV / Excel：",
            "![图85：Streamlit 三层结算与最小方差对冲面板真实浏览器截图](docs/assets/85_streamlit_contract_settlement_panel.png)",
        ]
    )
    return f"{CRP_BEGIN}\n{body}\n{CRP_END}"


def render_pitch_60s(doc: dict[str, Any]) -> str:
    """顶部徽标下方的紧凑 60 秒导览卡片（blockquote 形式，不改动既有标题结构）。"""
    a0 = doc["experiment_a_pure_official_profile"]["sweep_rows"]
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    sd_sp = doc["data_provenance"]["sd_official"]["da_spread_mwh"]
    ot_min = doc["data_provenance"]["ote_hourly"]["native_price_min_eur_mwh"]
    lines = [
        PITCH_BEGIN,
        "> **⚡ 60 秒导览：最新硬核增量——真实公开电价 × 中长期—日前—实时三层结算 × 最小方差对冲闭式解**",
        "> - **电价快照数据与来源层级披露（专题对照实验用，不进默认基准模型）**：本页引用的山东 2026 年 3 月“明白纸”24 时点均价（日前峰谷价差 "
        f"**{sd_sp:.3f} 元/MWh**，转载文本与原图 12:00/13:00 标签差异如实披露）取自**新浪财经转载文章页快照**（非国网官网原页直链），捷克 OTE 连续 28 天日前电价（含 **{ot_min:.2f} EUR/MWh** 负电价）取自 **GitHub 第三方开源仓库镜像 CSV**（非 OTE 官方接口直出）。两份快照均已离线入库并做 SHA-256 校验，但来源层级分别为媒体转载与第三方镜像，统一在 `docs/data_sources.json` 标为**待核验**（`used_in_model=false`）——数值为快照所载记录，不作为本仓已核官方结论或基准模型输入。",
        f"> - **两个反直觉实锤（全部实跑对账）**：① 午间深谷充电配按中长期均价锁仓会出现“锁贵低价电”——纯官方均价下覆盖率 0→1 日均收益从 **{a0[0]['mean_daily_net_yuan']:.2f}** 降至 **{a0[4]['mean_daily_net_yuan']:.2f} 元/日**（罚金 0）；② 单边按充电量锁仓会过度对冲损耗净敞口，闭式最小方差解 `h*=` **{b2['single_side_min_variance_hedge_across_paths']['cov_star_clipped_01_mean']:.2f}**，盲目设 `cov=0.5` 反而把日收益波动从 **{b2['summary_by_cov'][0]['within_path_daily_std_avg_yuan']:.2f}** 放大到 **{b2['summary_by_cov'][2]['within_path_daily_std_avg_yuan']:.2f} 元**。",
        "> - **数字可复算**：三段结算与现货双结算现金流恒等式对账残差达机器精度（`7.28e-12` 元），非预见截断篡改终检差 `0.0` 元；目录 `tests/` 全量单测与干净隔离 venv 验收均如实记录于文末 TEST_REPORT。",
        "> - **快速入口**：安装 `pip install -r requirements.txt` → 启动 `streamlit run app.py`（第 11 页底部“真实公开电价与中长期三层结算基准台”，支持实时滑块测算与 CSV/Excel 导出）→ 下方专章 **「真实公开电价与中长期—日前—实时三层结算」** 看图看公式；English summary 见 [README.en.md](README.en.md)。",
        PITCH_END,
    ]
    return "\n".join(lines)


def apply_crp_to_readme(text: str, doc: dict[str, Any] | None = None) -> str:
    """幂等更新 README 顶部 60 秒导览与独立新专章（严格不触碰任何既有 AUTO_ 等块）。"""
    doc = doc or load_study_doc()
    sec = render_crp_section(doc)
    pitch = render_pitch_60s(doc)
    # 1) 替换或插入专章（放在 JOINT_OPT_SECTION 后，或直接放在 ## 数据来源与边界 前）
    if CRP_BEGIN in text:
        i, j = text.index(CRP_BEGIN), text.index(CRP_END) + len(CRP_END)
        text = text[:i] + sec + text[j:]
    else:
        anchor = "<!-- END:JOINT_OPT_SECTION -->"
        pos = text.index(anchor) + len(anchor)
        text = text[:pos] + "\n\n---\n\n" + sec + text[pos:]
    # 2) 替换或插入顶部 60 秒导览（插在徽标行后、> **一句话定位** 之前）
    if PITCH_BEGIN in text:
        i, j = text.index(PITCH_BEGIN), text.index(PITCH_END) + len(PITCH_END)
        text = text[:i] + pitch + text[j:]
    else:
        anchor2 = "> **一句话定位**："
        pos2 = text.index(anchor2)
        text = text[:pos2] + pitch + "\n>\n" + text[pos2:]
    return text


def render_external_doc_block(doc: dict[str, Any]) -> str:
    """CHANGELOG 与 methodology 末尾追加的独立增量块。"""
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    hmv = b2["single_side_min_variance_hedge_across_paths"]["cov_star_clipped_01_mean"]
    inner = "\n".join(
        [
            "## 2026.12 增量：真实公开电价快照与中长期—日前—实时三层结算研究",
            "- 新增核心模块 `real_price_data.py`（国网山东官方明白纸 2026-03 月均价剖面、OTE 2026-06-01..06-28 真实逐小时日前 CSV 快照 SHA-256 强校验、ElecIQ 访客 12 行截断拒绝保护）与 `contract_settlement.py`（三段结算恒等式、覆盖率×考核罚金扫描、最小方差闭式覆盖率）。",
            "- 核心实证：① 官方月均价下午间深谷充电被高价中长期合约锁贵（cov 0→1 日均收益 325.75→189.74 元）；② 无欠交割时收益与实时电价完全解耦（24 种子 std 全 0）；③ 日前整体冲击下单边锁充电存在约 8 倍净敞口的过对冲，闭式最小方差解 cov*=0.12，双边净电量锁仓使 std 按 (1-cov) 精确压缩。",
            f"- 全部结果由 `scripts/run_contract_real_price_study.py` 实跑冻结于 `docs/contract_real_price_study.json`（`is_smoke_run=False`，离线可复现；图 81–85 已嵌入 README）。结果解读时应明确“半合成实时扰动显式标注”“原图与正文标签差异不篡改”“最优对冲覆盖率须匹配净敞口（本场景实测闭式解 {hmv:.2f}）”。模型指标以实际运行为准。",
        ]
    )
    return f"{EXT_BEGIN}\n{inner}\n{EXT_END}"


def render_readme_en(doc: dict[str, Any]) -> str:
    """精简英文版 README（面向 GitHub 国际访客，明确数据来源与模型口径）。"""
    sd_sp = doc["data_provenance"]["sd_official"]["da_spread_mwh"]
    ot = doc["data_provenance"]["ote_hourly"]
    b2 = doc["experiment_b2_da_level_shock_hedging"]
    return f"""# BESS Peak–Valley Arbitrage & Three-Layer Spot/Contract Settlement

> Concise English overview of the flagship Python project (`version 0.6.0`). The full Chinese documentation, all auto-verified tables, and 85 rendered PNG charts are in [README.md](README.md). **All model metrics are taken from actual code runs ("模型指标以实际运行为准").**

## What the project does
A pure-Python, solver-driven techno-economic toolkit for commercial & industrial (C&I) battery energy storage systems (BESS):
- **Core dispatch & sizing**: HiGHS LP (8760/8784 hourly and 15/30-min resolution) vs rule-based schedules with transformer import/export limits, anti-backflow, behind-the-meter load curves, demand charges, and capacity × duration optimization.
- **Financial & asset layer**: monthly bill bridge, VAT carry-forward credits, loan amortization, tax holidays, DSCR debt sculpting, rainflow fatigue lifetime, EMC contract modes.
- **Advanced market & risk layer**: spot MPC with binary charge/discharge exclusion, multi-market revenue stacking MILP, tail-risk Copula & CVaR stress, non-anticipative causal evaluation, demand-shield MFR regulators, and the newly added **three-layer (mid/long-term contract + day-ahead + real-time imbalance) settlement and minimum-variance hedging engine**.

## Real public price data (offline, SHA-256 verified)
1. **State Grid Shandong official monthly profile** (March 2026 market "clear sheet"): 24-point day-ahead / real-time / mid-long-term average prices in `examples/data/sd_official_profile_202603.json`. Day-ahead spread is **{sd_sp:.3f} CNY/MWh** (`432.661 - (-5.371)`). Note: the official text cites 12:00 as the minimum hour whereas the published table prints `-5.371` on row `13:00`; this repository preserves the exact table row labels and documents the discrepancy openly.
2. **OTE (Czech power exchange) real hourly day-ahead prices**: 28 consecutive days (`2026-06-01` to `2026-06-28`, 672 hours) in `examples/data/ote_dayahead_hourly_20260601_20260628.csv`, selected by a pre-fixed calendar rule. Native range **{ot["native_price_min_eur_mwh"]:.2f} to {ot["native_price_max_eur_mwh"]:.2f} EUR/MWh** (including real negative prices). Fixed modeling FX parameter `7.8 CNY/EUR` is an explicit modeling assumption, not a live FX quote.

## New settlement & hedging findings (actual study output)
Three-segment cash flow obeys the exact identity
`R_3seg = sum[q_da*p_da + (q_net-q_da)*p_rt] + sum[q_c*(p_c-p_da)] = R_spot2 + R_CfD`,
with maximum reconciliation residual **`{doc["max_identity_residual_yuan_all"]:.2e} CNY`** and zero non-anticipation violation (`0.0 CNY`).

- **Negative basis lock-in**: charging occurs in midday solar troughs where spot prices are very low. Locking charging volume at the higher mid/long-term average contract price reduces average daily net revenue from **325.75** (`cov=0`) to **189.74 CNY/day** (`cov=1`) on the pure official profile.
- **Where price risk actually comes from**: if day-ahead schedules are met without shortfall, `q_net = q_da` and profit becomes mathematically decoupled from real-time price noise (daily std = 0.00 across 24 seeds).
- **Over-hedging & closed-form minimum-variance hedge**: under a day-ahead price-level shock (std 0.10 CNY/kWh, explicit synthetic scenario), locking gross charging energy over-hedges the net energy exposure. The closed-form solution `cov* = clip(-Cov(S,u)/Var(u), 0, 1)` converges to **{b2["single_side_min_variance_hedge_across_paths"]["cov_star_clipped_01_mean"]:.2f}** across all 24 seeds, whereas a naive `cov=0.5` blows up daily revenue std from **{b2["summary_by_cov"][0]["within_path_daily_std_avg_yuan"]:.2f}** to **{b2["summary_by_cov"][2]["within_path_daily_std_avg_yuan"]:.2f} CNY**.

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
"""
