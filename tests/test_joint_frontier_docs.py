"""联合寻优 README 章节一致性、图表有效性与旧自动表/增量块保护测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

from bess_arbitrage.joint_frontier_docs import (
    apply_joint_opt_section_to_readme,
    render_joint_opt_section_md,
)

ROOT = Path(__file__).resolve().parents[1]


def _load_doc() -> dict:
    p = ROOT / "docs" / "joint_frontier_study.json"
    assert p.is_file(), "缺少联合寻优正式冻结 JSON"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["is_smoke_run"] is False
    return d


def test_joint_section_control_char_free_and_seeds_separated() -> None:
    doc = _load_doc()
    md = render_joint_opt_section_md(doc, include_shot80=True)
    for ch in md:
        assert ch in ("\n", "\r") or (32 <= ord(ch) != 127), "Markdown 不得含控制字符"
    for seed_txt in ("970000", "980000", "980031", "990000"):
        assert seed_txt in md
    assert "v2_l12_d0" in md and "v2_l12_d2" in md


def test_joint_apply_idempotent_and_preserves_all_prior_blocks() -> None:
    doc = _load_doc()
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    once = apply_joint_opt_section_to_readme(readme, doc, include_shot80=True)
    twice = apply_joint_opt_section_to_readme(once, doc, include_shot80=True)
    assert once == twice
    pat = r"<!-- BEGIN:([A-Z0-9_]+) -->(.*?)<!-- END:\1 -->"
    old_blocks = {m.group(1): m.group(0) for m in re.finditer(pat, readme, flags=re.S)}
    for k, blk in old_blocks.items():
        assert blk in once, f"应用联合寻优新章节后旧标记块 {k} 内容发生变化"
    assert "<!-- BEGIN:ORACLE_MFR_ECON_SECTION -->" in once
    assert "<!-- BEGIN:JOINT_OPT_SECTION -->" in once


def test_joint_readme_references_figures_76_to_80_valid_png() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "BEGIN:JOINT_OPT_SECTION" in readme
    for prefix in ("76_", "77_", "78_", "79_", "80_"):
        matches = re.findall(rf"docs/assets/({prefix}[^\s)]+\.png)", readme)
        assert matches, f"README 未引用 {prefix} 开头的图片"
        raw = (ROOT / "docs" / "assets" / matches[0]).read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
    for tag in ("JF_IS_8X_TABLE", "JF_IS_12X_TABLE", "JF_OOS_TABLE", "JF_SPREAD_TABLE", "JF_DEMAND_TABLE"):
        m = re.search(rf"<!-- BEGIN:{tag} -->.*?<!-- END:{tag} -->", readme, flags=re.S)
        assert m is not None, f"README 缺少表格块 {tag}"
