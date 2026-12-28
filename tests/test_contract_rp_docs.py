"""真实公开电价与三层结算文档、图表、英文版与幂等保护测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from bess_arbitrage.contract_real_price_docs import (
    CRP_BEGIN,
    CRP_END,
    PITCH_BEGIN,
    apply_crp_to_readme,
    load_study_doc,
    render_crp_section,
)

ROOT = Path(__file__).resolve().parents[1]


def _extract_blocks(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r"<!-- BEGIN:([A-Z0-9_]+) -->(.*?)<!-- END:\1 -->", text, flags=re.S):
        out[m.group(1)] = m.group(0)
    return out


def test_crp_section_matches_frozen_json_and_control_chars_clean() -> None:
    """README 新专章与冻结 JSON 同源生成，且全仓 Markdown 无隐藏控制字符。"""
    doc = load_study_doc(ROOT)
    rm = (ROOT / "README.md").read_text(encoding="utf-8")
    assert render_crp_section(doc) in rm
    sec = rm[rm.index(CRP_BEGIN):rm.index(CRP_END)]
    for anchor in ("325.75", "189.74", "1072.62", "438.032", "432.661", "-5.371"):
        assert anchor in sec, anchor
    for md in list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md")):
        s = md.read_text(encoding="utf-8")
        assert not [c for c in s if (ord(c) < 32 and c not in "\n\r") or ord(c) == 127], md.name
        assert ("/home" + "/user/") not in s, md.name


def test_apply_crp_idempotent_and_preserves_legacy_blocks() -> None:
    """重复应用完全幂等，且 README 所有既有自动表与章节块逐字节不变。"""
    doc = load_study_doc(ROOT)
    old = (ROOT / "README.md").read_text(encoding="utf-8")
    once = apply_crp_to_readme(old, doc)
    twice = apply_crp_to_readme(once, doc)
    assert once == twice
    old_blocks = _extract_blocks(old)
    new_blocks = _extract_blocks(once)
    for k, v in old_blocks.items():
        assert new_blocks[k] == v, f"旧块被改动: {k}"


def test_crp_five_pngs_exist_valid_and_embedded() -> None:
    """图 81–85 均真实生成（PNG 魔数合法且 >20KB）并被 README 引用。"""
    rm = (ROOT / "README.md").read_text(encoding="utf-8")
    pngs = sorted(p for p in (ROOT / "docs" / "assets").glob("*.png") if p.name[:2] in {"81", "82", "83", "84", "85"})
    assert len(pngs) == 5
    total_pngs = len(list((ROOT / "docs" / "assets").glob("*.png")))
    assert total_pngs == 90
    for p in pngs:
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
        assert f"docs/assets/{p.name}" in rm


def test_pitch_and_readme_en_consistency_and_panel_wiring() -> None:
    """顶部导览位于一句话定位前，README.en.md 与 Streamlit 新面板挂载有效。"""
    rm = (ROOT / "README.md").read_text(encoding="utf-8")
    assert rm.index(PITCH_BEGIN) < rm.index("> **一句话定位**")
    en = (ROOT / "README.en.md").read_text(encoding="utf-8")
    for kw in ("0.1.0", "438.032", "streamlit run app.py", "演示数据"):
        assert kw in en
    w = (ROOT / "src" / "bess_arbitrage" / "webapp_robust_policy.py").read_text(encoding="utf-8")
    assert "render_contract_settlement_panel()" in w
    d = json.loads((ROOT / "docs" / "contract_real_price_study.json").read_text(encoding="utf-8"))
    assert d["is_smoke_run"] is False
