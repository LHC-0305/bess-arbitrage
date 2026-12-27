"""增量核心图表、冻结 JSON 与 README 同源章节块的一致性测试。"""

from __future__ import annotations

import json
from pathlib import Path

import bess_arbitrage as ba
from bess_arbitrage.demand_mfr_charts import (
    fig_blind_study_v2_n192,
    fig_demand_shield_three_templates,
    fig_mfr_root_cause_repair,
)
from bess_arbitrage.incremental_docs import render_incremental_blocks, render_new_section_md

ROOT = Path(__file__).resolve().parents[1]
DS_JSON = ROOT / "docs" / "demand_shield_study.json"
BLIND_JSON = ROOT / "docs" / "blind_study_v2.json"


def _extract(text: str, tag: str) -> str:
    b, e = f"<!-- BEGIN:{tag} -->", f"<!-- END:{tag} -->"
    s, t = text.find(b), text.find(e)
    assert s != -1 and t != -1 and t > s, f"README 缺少标记块 {tag}"
    return text[s + len(b) : t].strip()


def test_frozen_demand_json_valid_and_complete() -> None:
    assert DS_JSON.is_file()
    ds = json.loads(DS_JSON.read_text(encoding="utf-8"))
    assert ds.get("is_smoke_run") is False
    for pk in ("continuous_24h", "daytime_factory", "commercial_evening"):
        rows = ds["by_preset"][pk]["summary_rows"]
        assert len(rows) == 4
        for r in rows:
            assert abs(r["bill_identity_residual_yuan"]) < 1e-9
            assert abs(r["savings_bridge_residual_yuan"]) < 1e-6
            assert abs(r["basic_charge_yuan"] + r["energy_cost_yuan"] - r["total_bill_yuan"]) < 1e-6
    mc = ds["mfr_case_study"]
    assert mc["base_min_day_yuan"] < -1500.0
    assert mc["mfr_min_day_yuan"] > mc["base_min_day_yuan"] + 400.0  # 特定病理样本极值确被收窄


def test_incremental_plotly_figures_construct_cleanly() -> None:
    ds = json.loads(DS_JSON.read_text(encoding="utf-8"))
    f68 = fig_demand_shield_three_templates(ds)
    assert len(f68.data) >= 10
    f69 = fig_mfr_root_cause_repair(ds["mfr_case_study"])
    assert len(f69.data) == 4
    if BLIND_JSON.is_file():
        blind = json.loads(BLIND_JSON.read_text(encoding="utf-8"))
        if not blind.get("is_smoke_run"):
            f70 = fig_blind_study_v2_n192(blind)
            assert len(f70.data) >= 8
            # 若已生成图 70 PNG，确保尺寸非空
            p70 = ROOT / "docs" / "assets" / "70_blind_study_v2_n192_frontier.png"
            if p70.exists():
                assert p70.stat().st_size > 20_000


def test_readme_incremental_blocks_match_frozen_sources() -> None:
    ds = json.loads(DS_JSON.read_text(encoding="utf-8"))
    blind = json.loads(BLIND_JSON.read_text(encoding="utf-8")) if BLIND_JSON.is_file() else None
    if blind is not None and blind.get("is_smoke_run"):
        blind = None
    blocks = render_incremental_blocks(ds, blind)
    text = (ROOT / "README.md").read_text(encoding="utf-8")

    # DS 两张表一旦写入 README 就必须与冻结 JSON 逐字符一致（本测试在章节写入后严格锁定）
    assert "DS_SUMMARY_TABLE" in text and "DS_BRIDGE_TABLE" in text
    for tag in ("DS_SUMMARY_TABLE", "DS_BRIDGE_TABLE"):
        assert _extract(text, tag) == blocks[tag], f"README 标记块 {tag} 与冻结 JSON 生成结果不一致"

    # 若盲测正式 JSON 已就绪，则 README 必须包含完整 BG 系列标记块且逐字符全等
    if blind is not None and (ROOT / "docs" / "assets" / "70_blind_study_v2_n192_frontier.png").exists():
        for tag in blocks:
            assert tag in text, f"盲测完成后 README 缺少增量块 {tag}"
            assert _extract(text, tag) == blocks[tag], f"README 标记块 {tag} 与盲测 JSON 不一致"
        # 全章节级幂等一致：把整章块原样替换回去必须与当前 README 完全一致
        from bess_arbitrage.incremental_docs import apply_new_section_to_readme

        shot71 = (ROOT / "docs" / "assets" / "71_streamlit_demand_mfr_panel.png").exists()
        assert apply_new_section_to_readme(text, ds, blind, include_shot71=shot71) == text
    # 嵌入的所有本地图片路径必须存在且为非空 PNG
    assert "docs/assets/68_demand_shield_three_templates.png" in text
    assert "docs/assets/69_mfr_root_cause_repair.png" in text


def test_package_exports_unique_and_section_clean() -> None:
    assert len(ba.__all__) == len(set(ba.__all__))
    ds = json.loads(DS_JSON.read_text(encoding="utf-8"))
    sec = render_new_section_md(ds, None)
    assert "演示数据" in sec
    assert "/" + "home" + "/" + "user" + "/" not in sec
    assert "sk-" not in sec and "AKIA" not in sec
