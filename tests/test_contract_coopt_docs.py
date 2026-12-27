"""合约—现货联合投标寻优的文档、图表、导出与示例脚本一致性测试。"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import bess_arbitrage as ba
from bess_arbitrage.contract_coopt_docs import (
    COOPT_BEGIN,
    COOPT_END,
    apply_coopt_to_readme,
    load_coopt_doc,
    render_coopt_section,
)
from bess_arbitrage.contract_real_price_docs import apply_crp_to_readme
from bess_arbitrage.contract_real_price_docs import load_study_doc as load_crp_doc

ROOT = Path(__file__).resolve().parents[1]


def _blocks(text: str) -> dict[str, str]:
    return {m.group(1): m.group(0) for m in re.finditer(r"<!-- BEGIN:([A-Z0-9_]+) -->(.*?)<!-- END:\1 -->", text, flags=re.S)}


def test_coopt_section_matches_frozen_json() -> None:
    doc = load_coopt_doc(ROOT)
    rm = (ROOT / "README.md").read_text(encoding="utf-8")
    assert render_coopt_section(doc) in rm
    sec = rm[rm.index(COOPT_BEGIN):rm.index(COOPT_END)]
    rows = {r["key"]: r for r in doc["sd_experiment"]["blind_rows"]}
    for anchor in (
        f"{rows['coopt_cvar']['mean_net_yuan']:.2f}",
        f"{rows['coopt_cvar']['std_net_yuan']:.2f}",
        f"{rows['coopt_cvar']['cvar_tail_mean_yuan']:.2f}",
        f"{rows['naive_lock_50']['mean_net_yuan']:.2f}",
        "372.56",
        "274.27",
    ):
        assert anchor in sec, anchor


def test_coopt_apply_strictly_idempotent_and_preserves_legacy() -> None:
    doc = load_coopt_doc(ROOT)
    crp_doc = load_crp_doc(ROOT)
    old = (ROOT / "README.md").read_text(encoding="utf-8")
    once = apply_coopt_to_readme(old, doc)
    assert once == old
    assert apply_coopt_to_readme(once, doc) == once
    after_crp = apply_crp_to_readme(old, crp_doc)
    b_old, b_crp = _blocks(old), _blocks(after_crp)
    for k, v in b_old.items():
        assert b_crp[k] == v, f"apply_crp 改动了旧块: {k}"


def test_coopt_five_pngs_valid_embedded_and_markdown_clean() -> None:
    rm = (ROOT / "README.md").read_text(encoding="utf-8")
    pngs = sorted(p for p in (ROOT / "docs" / "assets").glob("*.png") if p.name[:2] in {"86", "87", "88", "89", "90"})
    assert len(pngs) == 5
    assert len(list((ROOT / "docs" / "assets").glob("*.png"))) == 90
    for p in pngs:
        raw = p.read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 20_000
        assert f"docs/assets/{p.name}" in rm
    for md in list(ROOT.glob("*.md")) + list((ROOT / "docs").glob("*.md")) + list((ROOT / "examples").glob("*.md")):
        s = md.read_text(encoding="utf-8")
        assert not [c for c in s if (ord(c) < 32 and c not in "\n\r") or ord(c) == 127], md.name
        assert ("/home" + "/user/") not in s, md.name


def test_coopt_exports_demo_webapp_and_english_docs() -> None:
    for sym in ("ContractCooptConfig", "solve_contract_spot_coopt", "evaluate_plan_on_test", "evaluate_fixed_plan_scenarios"):
        assert sym in ba.__all__ and hasattr(ba, sym)
    assert len(ba.__all__) == len(set(ba.__all__))
    proc = subprocess.run([sys.executable, str(ROOT / "examples" / "demo_contract_coopt.py")], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert "联合CVaR" in proc.stdout and "拍脑袋锁50%" in proc.stdout
    w = (ROOT / "src" / "bess_arbitrage" / "webapp_robust_policy.py").read_text(encoding="utf-8")
    assert "render_contract_coopt_panel()" in w
    en = (ROOT / "README.en.md").read_text(encoding="utf-8")
    assert "372.56" in en and "contract_coopt.py" in en
