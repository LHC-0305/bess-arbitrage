"""MFR-Econ v2 / 全知 LP 新增章节与图 72–75 一致性、幂等性与旧块保护测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from bess_arbitrage.oracle_econ_docs import (
    apply_oracle_econ_section_to_readme,
    render_oracle_econ_section_md,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_doc() -> dict:
    p = ROOT / "docs" / "mfr_econ_oracle_study.json"
    assert p.is_file(), "缺少正式冻结 JSON"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["is_smoke_run"] is False
    return d


def _extract_block(text: str, name: str) -> str:
    pat = rf"<!-- BEGIN:{re.escape(name)} -->.*?<!-- END:{re.escape(name)} -->"
    m = re.search(pat, text, flags=re.S)
    assert m is not None, f"README 缺少标记块 {name}"
    return m.group(0)


def test_oracle_econ_section_pure_and_control_char_free() -> None:
    doc = _load_doc()
    md = render_oracle_econ_section_md(doc, include_shot75=True)
    for i in range(72, 76):
        assert f"{i}_" in md
    for ch in md:
        assert ch in ("\n", "\r") or ord(ch) >= 32, "Markdown 不得含控制字符"
    assert "960000" in md and "960047" in md
    assert "负值代表日均让渡" in md or "负" in md  # 如实报告负保费口径


def test_apply_section_idempotent_and_preserves_legacy_blocks() -> None:
    doc = _load_doc()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    once = apply_oracle_econ_section_to_readme(readme, doc, include_shot75=True)
    twice = apply_oracle_econ_section_to_readme(once, doc, include_shot75=True)
    assert once == twice
    for m in re.finditer(r"<!-- BEGIN:(?:AUTO_[A-Z0-9_]+|DS_[A-Z0-9_]+|BG_[A-Z0-9_]+) -->.*?<!-- END:(?:AUTO_[A-Z0-9_]+|DS_[A-Z0-9_]+|BG_[A-Z0-9_]+) -->", readme, flags=re.S):
        blk = m.group(0)
        assert blk in once, f"应用新章节后旧块内容变化：{blk[:60]}"


def test_readme_references_figures_72_to_75_valid_png() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "BEGIN:ORACLE_MFR_ECON_SECTION" in readme
    for prefix in ("72_", "73_", "74_", "75_"):
        matches = re.findall(rf"docs/assets/({prefix}[^\s)]+\.png)", readme)
        assert matches, f"README 未引用 {prefix} 开头的图片"
        p = ROOT / "docs" / "assets" / matches[0]
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
    for tag in ("EO_MFR_8X_TABLE", "EO_MFR_12X_TABLE", "EO_PAIRED_TABLE", "EO_ORACLE_TABLE", "EO_WF_TABLE"):
        blk = _extract_block(readme, tag)
        assert "演示" in blk or "|" in blk
