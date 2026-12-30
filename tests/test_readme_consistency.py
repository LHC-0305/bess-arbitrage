"""README 数字一致性、结果图片有效性、运行命令与合规自检测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from bess_arbitrage.hand_check import build_hand_check_config
from bess_arbitrage.readme_tables import compute_auto_tables
from bess_arbitrage.simulation import simulate_project

ROOT = Path(__file__).resolve().parents[1]
README_PATH = ROOT / "README.md"


def _extract_block(text: str, begin_tag: str, end_tag: str) -> str:
    start = text.find(begin_tag)
    end = text.find(end_tag)
    assert start != -1, f"README 缺少开始标记 {begin_tag}"
    assert end != -1 and end > start, f"README 缺少或顺序错误的结束标记 {end_tag}"
    return text[start + len(begin_tag) : end].strip()


@pytest.fixture(scope="module")
def live_auto_tables() -> dict[str, str]:
    """整个模块只计算一次实时自动表，避免重复跑全量敏感性拖慢测试套件。"""
    return compute_auto_tables()


def test_readme_all_auto_tables_match_live_simulation(live_auto_tables: dict[str, str]) -> None:
    """README 全部 36 个自动结果区块必须与实时引擎计算逐字符一致（禁止手抄漂移）。"""
    text = README_PATH.read_text(encoding="utf-8")
    assert len(live_auto_tables) == 36
    for tag, expected_md in live_auto_tables.items():
        actual_md = _extract_block(text, f"<!-- BEGIN:{tag} -->", f"<!-- END:{tag} -->")
        assert actual_md == expected_md, (
            f"README 自动表 {tag} 与引擎实际运行输出不一致，"
            "请运行 python scripts/export_readme_charts.py --update-readme-only 更新"
        )


def test_readme_embedded_images_exist_and_are_valid_png() -> None:
    """README 引用的所有本地图片必须存在、非空，且是真实 PNG 图像文件。"""
    text = README_PATH.read_text(encoding="utf-8")
    img_refs = re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text)
    assert len(img_refs) >= 4, "README 至少应嵌入 4 张结果图/界面截图，便于读者直观查看结果"
    for ref in img_refs:
        if ref.startswith("http://") or ref.startswith("https://"):
            continue
        img_path = ROOT / ref
        assert img_path.is_file(), f"README 引用的图片不存在：{ref}"
        data = img_path.read_bytes()
        if img_path.suffix.lower() == ".png":
            assert data.startswith(b"\x89PNG\r\n\x1a\n"), f"{ref} 不是有效 PNG 文件"
            assert len(data) > 20_000, f"{ref} 文件过小（{len(data)} B），疑似空白图"


def test_readme_has_required_sections_commands_and_disclaimer() -> None:
    """README 包含方案要求的章节、干净安装运行命令、“演示数据”标注与无密钥/个人信息声明。"""
    text = README_PATH.read_text(encoding="utf-8")
    for required in [
        "pip install -r requirements.txt",
        "streamlit run app.py",
        "pytest",
        "演示数据",
        "模型指标以实际运行为准",
        "## 背景",
        "## 方法",
        "## 功能",
        "## 数据来源与边界",
        "## 运行方式",
    ]:
        assert required in text, f"README 缺少必备内容：{required}"

    home_literal = "/" + "home" + "/" + "user" + "/"
    for forbidden in [home_literal, "sk-", "AKIA", "密码="]:
        assert forbidden not in text, f"README 包含不应出现的字符串：{forbidden}"


def test_hand_check_closed_form_irr_npv_and_payback() -> None:
    """手算算例（1 年期现金流 [-C0, CF]）的 IRR、NPV、静/动态回收期闭式公式独立复算。"""
    res = simulate_project(build_hand_check_config("lp"), keep_hourly=False)
    m = res.metrics
    r = res.config.financial.discount_rate
    c0 = m["capex_total_yuan"]
    cf1 = m["first_year_net_cash_flow_yuan"]
    assert (c0, cf1) == pytest.approx((5000.0, 6679.5))
    assert c0 < cf1 / (1.0 + r)
    assert m["irr"] == pytest.approx(cf1 / c0 - 1.0, abs=1e-12)
    assert m["static_payback_years"] == pytest.approx(c0 / cf1, abs=1e-12)
    assert m["discounted_payback_years"] is not None
    assert m["discounted_payback_years"] == pytest.approx(c0 * (1.0 + r) / cf1, abs=1e-12)
    assert m["npv_yuan"] == pytest.approx(-c0 + cf1 / (1.0 + r), abs=1e-9)


def test_all_markdown_files_free_of_latex_escape_control_chars() -> None:
    """防止非 raw 字符串写入 LaTeX（如 \\times / \\approx / \\frac）时把控制字符带进 Markdown。"""
    root = Path(__file__).resolve().parent.parent
    offenders: list[str] = []
    for md in root.rglob("*.md"):
        if any(part in {".git", ".pytest_cache", ".ruff_cache", "outputs"} for part in md.parts):
            continue
        text = md.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(keepends=True), 1):
            for ch in line:
                if (ord(ch) < 32 and ch not in ("\n", "\r")) or ord(ch) == 127:
                    offenders.append(f"{md.relative_to(root)}:{lineno} U+{ord(ch):04X}")
    assert not offenders, "Markdown 存在隐藏控制字符：" + ", ".join(offenders)


def test_data_sources_manifest_offline_check_and_policy_reconciliation() -> None:
    """来源表离线核验通过，且 4 省政策系数与代码 OFFICIAL_POLICIES 实时一致。"""
    import subprocess
    import sys as _sys

    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [_sys.executable, str(root / "scripts" / "verify_data_sources.py"), "--check"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "DATA_SOURCE_CHECK_PASS" in proc.stdout

    from bess_arbitrage.policy_tariffs import OFFICIAL_POLICIES, get_official_policy

    data = json.loads((root / "docs" / "data_sources.json").read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in data["sources"]}
    for sid in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2025_426"):
        item = by_id[sid]
        assert item["verification_status"] == "已复核" and item["used_in_model"] is True
        for pk, pv in item["model_values"]["ratios"].items():
            assert OFFICIAL_POLICIES[item["model_values"]["policy_key"]].ratios[
                pk
            ] == pytest.approx(pv)
    # 江苏 552 基础比例虽有历史官方出处，但自 2025-06-01 起被 426 号取代：降待核验并移出已核基准宣传
    js_item = by_id["js_2024_574"]
    assert js_item["verification_status"] == "待核验"
    assert js_item["used_in_model"] is False
    assert "426" in js_item["evidence_note"]
    assert "js_2024_574" not in OFFICIAL_POLICIES
    for pk, pv in js_item["model_values"]["ratios"].items():
        assert get_official_policy(js_item["model_values"]["policy_key"]).ratios[pk] == pytest.approx(pv)
    # 包1指定18条待核验与 NREL 效率中心一致性
    for pid in (
        "ndrc_2026_1077_transmission_pending", "js_552_transmission_pending", "js_2027_retail_11_pending",
        "ah_25_2026_pending", "hebei_south_tou_pending", "shanxi_tou_reform_pending",
        "mengxi_tou_pending", "mengdong_tou_pending", "liaoning_tou_reform_pending",
        "jilin_tou_reform_pending", "hubei_tou_reform_pending", "chongqing_tou_reform_pending",
        "hunan_tou_docno_pending", "hlj_2024_291_pending", "henan_2024_283_pending",
        "guizhou_481_47_tou_pending", "yunnan_2026_51_tou_pending", "shaanxi_2027_followup_tou_pending",
    ):
        assert by_id[pid]["verification_status"] == "待核验" and by_id[pid]["used_in_model"] is False
    assert by_id["nrel_atb_2025_bess_rte"]["model_values"]["rte"] == pytest.approx(0.85)
    assert by_id["nrel_atb_2025_bess_rte"]["used_in_model"] is True
    for s in data["sources"]:
        assert "CC BY" not in s["license"] and "cc-by" not in s["license"].lower()
    assert by_id["pending_tou_exit_date"]["verification_status"] == "待核验"
    assert by_id["pending_tou_exit_date"]["used_in_model"] is False
    # LFP 与折现参数三方一致、概念护栏与禁串持续守护（追加到现有测试函数，保持测试数不变）
    from bess_arbitrage import financing_anchors as F
    from bess_arbitrage import lfp_anchors as L

    manifest_all = json.loads((ROOT / "docs" / "data_sources.json").read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in manifest_all["sources"]}

    # 所有待核验条目强制 used_in_model is False（含全部新登记条目）
    for s in manifest_all["sources"]:
        if s["verification_status"] == "待核验":
            assert s["used_in_model"] is False, s["id"]

    assert (L.SANDIA_EFC_LOW, L.SANDIA_EFC_HIGH) == (2500, 9000)
    assert by_id["lfp_sandia_preger_2020_efc_window"]["model_values"]["efc_low"] == L.SANDIA_EFC_LOW
    assert by_id["lfp_sandia_preger_2020_efc_window"]["model_values"]["efc_high"] == L.SANDIA_EFC_HIGH
    tener_m = by_id["lfp_catl_tener_first_5y_zero_degradation_claim"]
    assert tener_m["used_in_model"] is False and tener_m["model_values"]["physical_zero_annual_rate"] is False
    assert tener_m["model_values"]["first_years_claim"] == L.TENER_CLAIM_FIRST_YEARS == 5

    assert by_id["lfp_blast_lite_pack_life_derate_20_30"]["model_values"]["caveats"] == list(L.BLAST_LIFETIME_CAVEATS)
    assert by_id["lfp_anchor_endpoint_sensitivity_bands"]["model_values"]["cases"] == L.build_lfp_sensitivity_cases()
    assert by_id["lfp_demo_annual_degradation_rate_assumption"]["model_values"]["assumption_label"] == "演示假设（非有来源年率）"
    assert "演示假设（非有来源年率）" in Path(ROOT / "src" / "bess_arbitrage" / "models.py").read_text(encoding="utf-8")

    # 概念护栏：社会折现率、LPR、再贷款/逆回购填入 WACC/ic 均须抛 ValueError；时点值缺 as_of 报错
    for fk, val, sc in (
        ("wacc", 0.08, "social_discount_rate"),
        ("wacc", 0.0125, "relending"),
        ("wacc", 0.0125, "policy_rate"),
        ("ic", 0.03, "lpr"),
        ("wacc", 0.035, "lpr"),
        ("wacc", 0.03, "unknown"),
    ):
        with pytest.raises(ValueError):
            F.validate_discount_field(fk, val, source_concept=sc)
    for bad_asof in (None, "", "2026/12/21"):
        with pytest.raises(ValueError):
            F.validate_time_point_as_of(bad_asof)
        with pytest.raises(ValueError):
            F.validate_discount_field("wacc", None, source_concept="lpr", as_of=bad_asof, is_time_point=True)
    # 合法社会折现率仅限 ENPV 常量语境与 WACC 通用情景校验对照
    F.validate_discount_field("wacc", 0.06, source_concept="self_defined_demo_scenario")
    assert F.SOCIAL_DISCOUNT_RATE_ENPV == 0.08 and F.SOCIAL_DISCOUNT_RATE_CONTEXT == "ENPV"
    for k in ("ic", "is", "lpr", "policy_rate", "rf", "wacc"):
        assert k in F.CONCEPT_TAXONOMY_6 and F.CONCEPT_TAXONOMY_6[k]["label"]

    # 时点锚每条带 as_of 与有效期说明
    for sid, item in F.FINANCE_TIME_ANCHORS.items():
        mv = by_id[sid]["model_values"]
        assert mv["as_of"] == item["as_of"] and mv["as_of"] in item["version_or_date"]
        assert "时点值、非长期常数" in mv["time_value_label"] and item["validity_note"]

    # IEA 禁用区间与其他弃用禁串在源码/文档/数据中零出现（拼接构造防自匹配）
    iea_banned = "8" + "–" + "9%"
    iea_banned_half = "8" + "-" + "9%"
    scan_targets = [ROOT / "README.md", ROOT / "docs" / "data_sources.json"]
    for p in (ROOT / "src").rglob("*.py"):
        scan_targets.append(p)
    for p in (ROOT / "docs").glob("*.md"):
        scan_targets.append(p)
    for p in (ROOT / "tests").glob("*.py"):
        scan_targets.append(p)
    import re as _re
    for fp in scan_targets:
        t = fp.read_text(encoding="utf-8")
        assert iea_banned not in t and iea_banned_half not in t, f"IEA 禁用 WACC 区间泄漏: {fp}"
        for b in ("2.3%" + "/年", "7" + "–" + "9/18" + "–" + "24", "2" + "–" + "6/12" + "–" + "16", "230" + "Ah", "10" + "年至" + "70%"):
            assert b not in t, f"禁用特征串泄漏 {b!r} in {fp}"
        assert _re.search(r"(?<![\d.])45\.1(?!\d)", t) is None, f"弃用外推数值泄漏: {fp}"
        assert _re.search(r"(?<![\d.])1\.5614(?!\d)", t) is None, f"上海 1.5 倍价差数值泄漏: {fp}"


def test_irr_assumption_cooling_and_policy_dates_documented() -> None:
    """README 明确写明 IRR 演示假设敏感性与政策时点，不含未复核退出分时日期断言。"""
    text = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    assert "IRR 收益降温与政策边界声明" in text
    assert "浙发改价格〔2026〕112号" in text
    assert "不构成收益承诺" in text
    assert text.count("<!-- BEGIN:DATA_SOURCE_TABLE -->") == 1
