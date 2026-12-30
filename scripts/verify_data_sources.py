"""数据来源表离线核验与 README 同源渲染脚本。

本文件完全自包含，仅依赖 Python 标准库，CI 离线环境可直接运行：
    python3 scripts/verify_data_sources.py --check            # 离线校验 schema、常量对账与 README 一致性
    python3 scripts/verify_data_sources.py --update-readme     # 幂等回写 README 来源表标记块
    python3 scripts/verify_data_sources.py --online           # 可选人工联网探测来源页 HTTP 状态（不写文件）
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import date as _date
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "docs" / "data_sources.json"
README_PATH = ROOT / "README.md"
BEGIN = "<!-- BEGIN:DATA_SOURCE_TABLE -->"
END = "<!-- END:DATA_SOURCE_TABLE -->"

REQUIRED_FIELDS = (
    "id",
    "name",
    "metric_or_scope",
    "value",
    "unit",
    "source_org",
    "url",
    "version_or_date",
    "license",
    "download_method",
    "verification_status",
    "used_in_model",
    "is_point_in_time",
    "evidence_note",
)
VALID_STATUS = {"已复核", "演示参数", "待核验"}
DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")


def load_data() -> dict:
    """读取本仓唯一来源表 JSON 文件。"""
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _escape_cell(text: object) -> str:
    """转义 Markdown 表格单元格中的竖线与换行，避免破列。"""
    s = str(text)
    return s.replace("|", "\\|").replace("\n", " ")


def render_full_block(data: dict) -> str:
    """根据来源 JSON 渲染 README 自动来源表标记块（保证表格数字与 JSON 唯一源一致）。"""
    lines = [
        BEGIN,
        "<!-- 本表由 scripts/verify_data_sources.py 根据 docs/data_sources.json 自动生成，请勿手改。 -->",
        f"> **数据口径与演示占比说明**：{data['demo_data_notice']}",
        (
            "> **核验状态说明**：`已复核` 表示于 "
            f"{data['verified_on']} 在线打开官方来源页核对过原文文号、数值或许可条款；"
            "`演示参数` 表示模型人为设定的演示假设（非外部实测事实）；"
            "`待核验` 表示外部线索尚未核到官方原页原文，强制不进入基准模型。"
        ),
        "",
        "| 名称 | 指标 / 口径与数值 | 版本 / 时点 | 许可与使用限制 | 核验状态 | 进基准模型 | 来源链接 | 下载方式 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in data["sources"]:
        if item["value"] is not None and str(item["value"]).strip():
            scope = f"{item['metric_or_scope']}｜{str(item['value']).strip()}"
        else:
            scope = item["metric_or_scope"]
        used = "是" if item["used_in_model"] else "否"
        link = f"[原页]({item['url']})"
        row = [
            item["name"],
            scope,
            item["version_or_date"],
            item["license"],
            item["verification_status"],
            used,
            link,
            item["download_method"],
        ]
        lines.append("| " + " | ".join(_escape_cell(c) for c in row) + " |")
    return "\n".join(lines) + "\n" + END


def validate_data(data: dict) -> tuple[int, int, int]:
    assert isinstance(data.get("slug"), str) and data["slug"].strip(), "slug 缺失"
    vo = str(data.get("verified_on", ""))
    assert DATE_RE.fullmatch(vo), f"verified_on 须为 YYYY-MM-DD 日期格式，实际为 {vo!r}"
    vo_date = _date.fromisoformat(vo)
    assert vo_date <= _date.today(), f"verified_on 不得晚于当前日期: {vo}"
    assert isinstance(data.get("sources"), list) and data["sources"], "sources 必须非空"
    ids = set()
    n_ver = n_demo = n_pend = 0
    for item in data["sources"]:
        assert isinstance(item, dict)
        for field in REQUIRED_FIELDS:
            assert field in item, f"来源 {item.get('id', '?')} 缺少字段 {field}"
        sid = item["id"]
        assert sid not in ids, f"重复的来源 id: {sid}"
        ids.add(sid)
        st = item["verification_status"]
        assert st in VALID_STATUS, f"非法核验状态 {st}"
        assert isinstance(item["used_in_model"], bool), f"{sid} used_in_model 必须是布尔值"
        assert isinstance(item["is_point_in_time"], bool), f"{sid} is_point_in_time 必须是布尔值"
        if st == "待核验":
            n_pend += 1
            assert item["used_in_model"] is False, f"待核验来源 {sid} 严禁进入基准模型"
        elif st == "演示参数":
            n_demo += 1
            blob = str(item["license"]) + str(item["evidence_note"])
            assert "演示" in blob, f"演示参数来源 {sid} 须明确标注演示字样"
        else:
            n_ver += 1
        if item["is_point_in_time"]:
            assert DATE_RE.search(str(item["version_or_date"])), (
                f"时点型指标 {sid} 必须在版本/时点字段精确标注 YYYY-MM-DD 日期"
            )
        url = str(item["url"])
        assert url.startswith(("https://", "http://")) and " " not in url, f"URL 格式非法: {url}"
        assert urlparse(url).path not in ("", "/"), (
            f"{sid} url 不得为裸域名首页，须指向具体页面/文件"
        )
        gh_root = f"https://github.com/LHC-0305/{data['slug']}"
        assert url.rstrip("/") != gh_root, f"{sid} 内部链接不得只指仓库根目录，须指向具体文件"
        if url.startswith(gh_root + "/blob/main/"):
            rel_target = url[len(gh_root + "/blob/main/") :].split("#")[0]
            assert rel_target and (ROOT / rel_target).is_file(), (
                f"{sid} 内部链接目标文件不存在: {rel_target}"
            )
        for field in ("name", "metric_or_scope", "license", "evidence_note", "version_or_date"):
            assert str(item[field]).strip(), f"{sid} 的 {field} 不能为空"
        # 防外部报告提取残留的标记与分段编号（拼接写法避免脚本自匹配）
        blob = json.dumps(item, ensure_ascii=False)
        leak_tokens = ["<report" + " id=", "[span" + "_", "snip" + "pet=", "Mod" + "e 1 思考"]
        for tok in leak_tokens:
            assert tok not in blob, f"{sid} 含外部提取残留标记: {tok}"
    return n_ver, n_demo, n_pend


def repo_extra_checks(data: dict) -> None:
    """本仓专属：代码内常量、缓存元数据与来源表数值对账。"""

    by_id = {s["id"]: s for s in data["sources"]}
    sys.path.insert(0, str(ROOT / "src"))
    from bess_arbitrage.policy_tariffs import (
        ALL_POLICIES,
        COMPARISON_POLICIES,
        INDUSTRIAL_315_POLICIES,
        OFFICIAL_POLICIES,
        get_official_policy,
        policy_annual_hours,
    )

    assert set(OFFICIAL_POLICIES) == {"sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2025_426"}
    for sid in ("sd_2026_68", "zj_2026_112", "gd_2021_331", "js_2025_426"):
        mv = by_id[sid]["model_values"]
        pol = OFFICIAL_POLICIES[mv["policy_key"]]
        assert by_id[sid]["verification_status"] == "已复核" and by_id[sid]["used_in_model"] is True
        for k, v in mv["ratios"].items():
            assert abs(float(pol.ratios[k]) - v) < 1e-12, f"{sid} 比例 {k} 与来源表不一致"
        if "annual_hour_limits" in mv:
            for hk, hv in mv["annual_hour_limits"].items():
                assert pol.reference_checks["annual_hour_limits"][hk] == hv

    # 对照政策库（4 省）与 315 工业专属情景与代码实时对账，仅作模板参照不进默认基准
    for dct in (COMPARISON_POLICIES, INDUSTRIAL_315_POLICIES):
        for pk, pol in dct.items():
            it = by_id[pk]
            assert it["model_values"]["policy_key"] == pk
            for k, v in it["model_values"]["ratios"].items():
                assert abs(float(pol.ratios[k]) - v) < 1e-12, f"{pk} 对照比例与来源表不一致"
            assert it["used_in_model"] is False

    # 历史 574 政策存于 HISTORICAL_POLICIES，通过统一查询接口对账
    _h574 = get_official_policy("js_2024_574")
    assert "js_2024_574" not in OFFICIAL_POLICIES and "js_2024_574" in ALL_POLICIES
    for k, v in by_id["js_2024_574"]["model_values"]["ratios"].items():
        assert abs(float(_h574.ratios[k]) - v) < 1e-12, f"js_2024_574 历史比例 {k} 不一致"
    disc_src = (ROOT / "src" / "bess_arbitrage" / "models.py").read_text(encoding="utf-8")
    assert "discount_rate: float = 0.08" in disc_src
    assert by_id["demo_finance_discount"]["model_values"]["discount_rate"] == 0.08
    assert by_id["pending_tou_exit_date"]["used_in_model"] is False

    # BEGIN extra handcheck hook
    import sys as _sys

    if str(ROOT) not in _sys.path:
        _sys.path.insert(0, str(ROOT))
    _sys.path.insert(0, str(ROOT / "src"))
    from bess_arbitrage.hand_check import expected_hand_check_values

    _hc = expected_hand_check_values(2025)
    _hmv = {s["id"]: s for s in data["sources"]}["hand_check_arbitrage_closed_form"]["model_values"]
    assert _hc["grid_charge_per_day_kwh"] == 30.0 and _hc["grid_discharge_per_day_kwh"] == 24.3
    assert abs(_hc["charge_cost_per_day_yuan"] - _hmv["daily_cost_yuan"]) < 1e-9
    assert abs(_hc["discharge_revenue_per_day_yuan"] - _hmv["daily_revenue_yuan"]) < 1e-9
    assert (
        abs((_hmv["daily_revenue_yuan"] - _hmv["daily_cost_yuan"]) - _hmv["daily_gross_yuan"])
        < 1e-9
    )
    assert abs(_hc["annual_gross_yuan"] - _hmv["annual_gross_yuan"]) < 1e-9
    assert "未能跑赢固定 0.92 比例" in (ROOT / "README.md").read_text(encoding="utf-8")
    # BEGIN bess neg result exact hook
    import json as _j2

    _mdoc = _j2.loads((ROOT / "docs" / "mfr_econ_oracle_study.json").read_text(encoding="utf-8"))
    _bp = _mdoc["demand_oracle"]["by_preset"]
    _n_mv = {s["id"]: s for s in data["sources"]}["negative_result_adaptive_vs_fixed"][
        "model_values"
    ]
    for _k_p, _k_v in (
        ("daytime_factory", "daytime_adv_yuan"),
        ("continuous_24h", "continuous_adv_yuan"),
        ("commercial_evening", "commercial_adv_yuan"),
    ):
        _wf = _bp[_k_p]["walkforward"]
        _diff = (
            _wf["walkforward_savings_vs_no_bess_yuan"] - _wf["fixed_ratio_savings_vs_no_bess_yuan"]
        )
        assert abs(_diff - _wf["wf_advantage_vs_fixed_savings_yuan"]) < 1e-6
        assert abs(_diff - _n_mv[_k_v]) < 1e-9 and _diff <= 1e-9
    # END bess neg hook
    # END extra handcheck hook

    # 江苏历史组合降待核验断言 + 明白纸/OTE 快照逐文件对账（首屏披露与 manifest 同源）
    import csv as _csv
    import hashlib as _hashlib

    _bmap = {s["id"]: s for s in data["sources"]}
    _js = _bmap["js_2024_574"]
    assert _js["verification_status"] == "待核验" and _js["used_in_model"] is False
    assert _js["model_values"]["replacement_policy"]["current_two_part_ratios"]["峰"] == 1.8
    for _sid in ("sd_mingbaizhi_202603_repost", "ote_dayahead_mirror_csv_202606"):
        _it = _bmap[_sid]
        assert _it["verification_status"] == "待核验" and _it["used_in_model"] is False
        _mv = _it["model_values"]
        assert _mv["in_default_baseline"] is False
        _fpath = ROOT / _mv["snapshot_file"]
        assert _hashlib.sha256(_fpath.read_bytes()).hexdigest() == _mv["sha256"], (
            f"{_sid} 快照 SHA-256 不一致"
        )
    _sdj = json.loads(
        (ROOT / _bmap["sd_mingbaizhi_202603_repost"]["model_values"]["snapshot_file"]).read_text(
            encoding="utf-8"
        )
    )
    _da = _sdj["dayahead_yuan_per_mwh"]
    _sdmv = _bmap["sd_mingbaizhi_202603_repost"]["model_values"]
    assert len(_da) == _sdmv["n_points"] == 24
    assert (
        abs(max(_da) - _sdmv["da_max_yuan_per_mwh"]) < 1e-9
        and abs(min(_da) - _sdmv["da_min_yuan_per_mwh"]) < 1e-9
    )
    assert abs((max(_da) - min(_da)) - _sdmv["da_spread_mwh"]) < 1e-9
    assert _sdj["cross_check_anchors"]["da_spread_mwh"] == _sdmv["da_spread_mwh"]
    _otrows = list(
        _csv.DictReader(
            (ROOT / _bmap["ote_dayahead_mirror_csv_202606"]["model_values"]["snapshot_file"])
            .read_text(encoding="utf-8")
            .splitlines()
        )
    )
    _prices = [float(r["price_eur_mwh"]) for r in _otrows]
    _otmv = _bmap["ote_dayahead_mirror_csv_202606"]["model_values"]
    assert len(_prices) == _otmv["n_hours"] == 672
    assert min(_prices) == _otmv["min_price_eur_mwh"] and max(_prices) == _otmv["max_price_eur_mwh"]

    # BEGIN batch-2 storage & policy benchmark hard checks
    import json as _json
    import re as _re

    from bess_arbitrage.models import BatteryParams
    from bess_arbitrage.storage_benchmarks import (
        CNESA_2025_10_COST_TIERS,
        NREL_ATB_2025_RTE,
        evaluate_rte_sensitivity,
    )

    # (a) 核心源码文件 SHA-256 完整性对账（改源码字节即拦截）
    ci = data.get("code_integrity") or {}
    assert set(ci) == {
        "src/bess_arbitrage/policy_tariffs.py",
        "src/bess_arbitrage/storage_benchmarks.py",
    }, "code_integrity 键集合不符"
    for rel, expected_sha in ci.items():
        actual_sha = _hashlib.sha256((ROOT / rel).read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"{rel} 源码 SHA-256 与 manifest code_integrity 不一致"

    # (b) 江苏 426 现行政策关键参数与时段年度小时对账
    js426 = by_id["js_2025_426"]
    assert js426["verification_status"] == "已复核" and js426["used_in_model"] is True
    pol426 = OFFICIAL_POLICIES["js_2025_426"]
    assert pol426.slot_minutes == 60 and pol426.ratios == {"峰": 1.8, "平": 1.0, "谷": 0.35}
    h426 = policy_annual_hours("js_2025_426", calendar_year=2025)
    for hk, hv in js426["model_values"]["annual_hours"].items():
        assert h426[hk] == hv, f"江苏 426 {hk} 年度小时与实时展开不符"

    # (c) 包 1 指定的 18 条待核验政策全部齐套、一律待核验且 used_in_model=False
    pkg1_pending_ids = {
        "ndrc_2026_1077_transmission_pending", "js_552_transmission_pending", "js_2027_retail_11_pending",
        "ah_25_2026_pending", "hebei_south_tou_pending", "shanxi_tou_reform_pending",
        "mengxi_tou_pending", "mengdong_tou_pending", "liaoning_tou_reform_pending",
        "jilin_tou_reform_pending", "hubei_tou_reform_pending", "chongqing_tou_reform_pending",
        "hunan_tou_docno_pending", "hlj_2024_291_pending", "henan_2024_283_pending",
        "guizhou_481_47_tou_pending", "yunnan_2026_51_tou_pending", "shaanxi_2027_followup_tou_pending",
    }
    assert pkg1_pending_ids.issubset(set(_bmap.keys())), "包1待核验条目缺失"
    for pid in pkg1_pending_ids:
        assert _bmap[pid]["verification_status"] == "待核验", f"{pid} 不得标已复核"
        assert _bmap[pid]["used_in_model"] is False, f"{pid} 禁止进基准模型"
    # 552 专属输配底盘条目不得携带政策时段模板键
    mv552 = _bmap["js_552_transmission_pending"]["model_values"]
    assert "policy_key" not in mv552 and "ratios" not in mv552

    # (d) 通用纪律：待核验一律不进模型；政府与商业来源许可字段严禁误标 CC BY
    for s in data["sources"]:
        if s["verification_status"] == "待核验":
            assert s["used_in_model"] is False, f"待核验条目 {s['id']} 不得 used_in_model=True"
        assert not _re.search(r"cc[\s\-_]*by", str(s["license"]), flags=_re.I), f"{s['id']} license 误标 CC BY"

    # (e) NREL ATB 2025 RTE 中心、BatteryParams 默认效率与 RTE 敏感性实测 NPV 对账
    nrel_it = by_id["nrel_atb_2025_bess_rte"]
    assert nrel_it["verification_status"] == "已复核" and nrel_it["used_in_model"] is True
    nrel_mv = nrel_it["model_values"]
    assert BatteryParams().round_trip_efficiency == nrel_mv["rte"] == NREL_ATB_2025_RTE == 0.85
    assert nrel_mv["life_years"] == 15.0 and nrel_mv["fom_pct"] == 0.04
    live_rte = evaluate_rte_sensitivity("js_2025_426")
    assert [round(r["rte"], 4) for r in live_rte] == [round(x, 4) for x in nrel_mv["sensitivity_rte_points"]]
    for lr, mv_npv in zip(live_rte, nrel_mv["sensitivity_npvs_wan"], strict=True):
        assert abs(lr["npv_wan"] - float(mv_npv)) < 1e-6, f"RTE={lr['rte']} 敏感性 NPV 与 manifest 记录不一致"

    # (f) CNESA 三层造价参数对账
    cn_mv = by_id["cnesa_2025_10_bess_cost_tiers"]["model_values"]
    _sys_t = CNESA_2025_10_COST_TIERS["system_device"]
    _epc_t = CNESA_2025_10_COST_TIERS["epc_turnkey"]
    assert cn_mv["4h_system_mean_cny_kwh"] == _sys_t["4h_mean_cny_per_kwh"]
    assert cn_mv["4h_system_low_cny_kwh"] == _sys_t["4h_low_cny_per_kwh"]
    assert cn_mv["4h_epc_mean_cny_kwh"] == _epc_t["4h_mean_cny_per_kwh"]
    assert cn_mv["4h_epc_high_cny_kwh"] == _epc_t["4h_high_cny_per_kwh"]

    # (g) 弃用具体数值禁写检查（连否定句中也不出现审核明令弃用的数值）
    raw_txt = _json.dumps(data, ensure_ascii=False)
    for banned_literal in ("0.3" + "\u2013" + "0.5", "0.3" + "-" + "0.5", "1.72" + ":1:" + "0.45"):
        assert banned_literal not in raw_txt, f"来源表出现禁写数字 {banned_literal}"

    # (h) README 同步包含 426 政策、RTE 中心、storage_benchmarks 及源码 SHA-256 指纹
    _readme_txt = README_PATH.read_text(encoding="utf-8")
    for token in ("苏发改价格发〔2025〕426号", "NREL ATB 2025", "storage_benchmarks.py", *ci.values()):
        assert token in _readme_txt, f"README 缺少政策/源码绑定要素：{token}"


def _replace_or_insert_block(readme_text: str, full_block: str, anchor_h2: str) -> str:
    """若 README 已有标记块则原地替换；否则插入指定 H2 小节末尾（幂等）。"""
    if BEGIN in readme_text and END in readme_text:
        i = readme_text.index(BEGIN)
        j = readme_text.index(END, i) + len(END)
        return readme_text[:i] + full_block + readme_text[j:]
    assert anchor_h2 in readme_text, f"README 找不到插入锚点标题: {anchor_h2}"
    h = readme_text.index(anchor_h2)
    nxt = readme_text.find("\n## ", h + len(anchor_h2))
    if nxt == -1:
        return readme_text.rstrip() + "\n\n" + full_block + "\n"
    return readme_text[:nxt].rstrip() + "\n\n" + full_block + "\n" + readme_text[nxt:]


def check_all() -> str:
    """执行离线全量校验，返回标准通过摘要字符串。"""
    data = load_data()
    _check_jiangsu_headline_anti_drift()
    n_ver, n_demo, n_pend = validate_data(data)
    repo_extra_checks(data)
    _check_b6_lfp_finance_locks(data)
    _check_b6_province_template_locks(data)
    readme = README_PATH.read_text(encoding="utf-8")
    expected_block = render_full_block(data)
    assert BEGIN in readme and END in readme, "README 缺少 DATA_SOURCE_TABLE 标记块"
    i = readme.index(BEGIN)
    j = readme.index(END, i) + len(END)
    assert readme[i:j] == expected_block, (

        "README 来源表与 docs/data_sources.json 不一致，请运行 --update-readme"
    )

    # 测试规模字符串锁边界说明：以下断言仅锁定 README 三处用例数文本声明彼此一致、防止局部漏改；
    # 字符串锁本身不等于运行时实测收集证明，真实收集数与通过数须以独占全量 pytest 运行日志汇总行为准。
    assert 'pytest-648%20passed' in readme and '**648 项**测试用例' in readme and '648 项 pytest 用例' in readme, 'README 测试数声明未同步为 648'
    assert '647 项' not in readme and 'pytest-647%20passed' not in readme, 'README 残留旧测试数 647'
    # 禁止本机绝对路径泄露
    assert ("/" + "home/user/") not in json.dumps(data, ensure_ascii=False), "来源表含本机绝对路径"
    slug = data.get("slug", "repo")
    return (
        f"DATA_SOURCE_CHECK_PASS repo={slug} "
        f"sources={len(data['sources'])} verified={n_ver} demo={n_demo} pending={n_pend}"
    )


def online_probe() -> None:
    """人工可选联网探测：仅打印官方来源 URL 的 HTTP 可达状态，不修改仓库文件。"""
    data = load_data()
    for item in data["sources"]:
        if item["verification_status"] != "已复核":
            continue
        url = item["url"]
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (data-source-check)"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f"[{resp.status}] {item['id']} {url}")
        except Exception as exc:  # noqa: BLE001 - 人工诊断脚本打印原因即可
            print(f"[UNREACHABLE] {item['id']} {url} -> {type(exc).__name__}: {exc}")


def main() -> None:
    """命令行入口：互斥选择离线检查、README 更新或在线探测。"""
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="离线校验 schema、常量与 README 同源")
    group.add_argument(
        "--update-readme", action="store_true", help="根据 JSON 幂等回写 README 标记块"
    )
    group.add_argument(
        "--online", action="store_true", help="联网探测已复核官方链接可达性（不写文件）"
    )
    parser.add_argument(
        "--anchor-h2", default="", help="首次插入 README 来源表时的目标 H2 标题原文"
    )
    args = parser.parse_args()
    if args.update_readme:
        assert args.anchor_h2, "--update-readme 首次插入需指定 --anchor-h2"
        text = README_PATH.read_text(encoding="utf-8")
        new_text = _replace_or_insert_block(text, render_full_block(load_data()), args.anchor_h2)
        README_PATH.write_text(new_text, encoding="utf-8")
        print(check_all())
    elif args.online:
        online_probe()
    else:
        print(check_all())





# --- 合并增量锚点、折现政策与五省可选模板守卫（离线校验） ---

def _b6_load_src_module(mod_name: str):
    import importlib
    import sys
    src_dir = str(ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    return importlib.import_module(mod_name)


def _check_jiangsu_headline_anti_drift() -> None:
    """江苏 426 默认场景分项与头条 NPV anti-drift 守卫（优先于其他增量守卫执行）。"""
    import inspect
    pt = _b6_load_src_module("bess_arbitrage.policy_tariffs")
    sb = _b6_load_src_module("bess_arbitrage.storage_benchmarks")
    js = pt.OFFICIAL_POLICIES["js_2025_426"]
    assert js.ratios == {"峰": 1.8, "平": 1.0, "谷": 0.35}, (
        f"JS_HEADLINE_ANTI_DRIFT: js_2025_426 ratios 被改动: {js.ratios}"
    )
    sig = inspect.signature(sb.evaluate_rte_sensitivity)
    fb = sig.parameters["floating_base_yuan_per_kwh"].default
    fc = sig.parameters["fixed_component_yuan_per_kwh"].default
    assert abs(float(fb) - 0.60) < 1e-12 and abs(float(fc) - 0.10) < 1e-12, (
        f"JS_HEADLINE_ANTI_DRIFT: evaluate_rte_sensitivity 默认浮动/固定分项被改动: fb={fb}, fc={fc}"
    )
    rows = sb.evaluate_rte_sensitivity("js_2025_426", rte_points=(0.85,))
    assert isinstance(rows, list) and len(rows) == 1, "JS_HEADLINE_ANTI_DRIFT: 敏感性返回结构异常"
    npv_wan = rows[0]["npv_wan"]
    assert abs(float(npv_wan) - 79.3849) < 1e-9, (
        f"JS_HEADLINE_ANTI_DRIFT: 江苏头条 RTE=0.85 NPV 漂移: {npv_wan} != 79.3849"
    )
    readme = README_PATH.read_text(encoding="utf-8")
    assert "79.38" in readme, "JS_HEADLINE_ANTI_DRIFT: README 头条 79.38 万元表述缺失"


def _b6_scan_banned_tokens(text: str) -> None:
    """扫描禁值/禁时段/计算器特征串；禁值以拼接构造避免源码自匹配。"""
    banned_literals = [
        "2.3%" + "/年",
        "7" + "–" + "9/18" + "–" + "24",
        "7" + "-" + "9/18" + "-" + "24",
        "2" + "–" + "6/12" + "–" + "16",
        "2" + "-" + "6/12" + "-" + "16",
        "8" + "–" + "9%",
        "8" + "-" + "9%",
        "230" + "Ah",
        "10" + "年至" + "70%",
        "15" + "年末SOH" + "55.0%",
    ]
    for b in banned_literals:
        assert b not in text, f"B6_BANNED_LITERAL_LEAK: 检出禁值/禁串片段 {b!r}"
    import re
    for pat in (r"(?<![\d.])45\.1(?!\d)", r"(?<![\d.])1\.5614(?!\d)"):
        m = re.search(pat, text)
        assert m is None, f"B6_BANNED_NUMBER_LEAK: 检出弃用独立数值 {m.group(0) if m else ''}"


def _b6_check_repo_texts_banned() -> None:
    roots = [ROOT / "docs", ROOT / "src", ROOT / "scripts", ROOT / "tests", ROOT / "examples"]
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if not p.is_file() or "__pycache__" in p.parts or ".git" in p.parts:
                continue
            if p.suffix not in (".py", ".md", ".json"):
                continue
            try:
                txt = p.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            _b6_scan_banned_tokens(txt)
    for name in ("README.md", "README.en.md", "CHANGELOG.md"):
        p = ROOT / name
        if p.exists():
            _b6_scan_banned_tokens(p.read_text(encoding="utf-8"))


def _check_b6_lfp_finance_locks(data: dict) -> None:
    L = _b6_load_src_module("bess_arbitrage.lfp_anchors")
    F = _b6_load_src_module("bess_arbitrage.financing_anchors")
    by_id = {s["id"]: s for s in data["sources"]}
    readme = README_PATH.read_text(encoding="utf-8")

    # 1) LFP 锚点三方一致 + 硬编码期望值快照（防代码与 manifest 同改）
    sandia_mv = by_id["lfp_sandia_preger_2020_efc_window"]["model_values"]
    assert (sandia_mv["efc_low"], sandia_mv["efc_high"], sandia_mv["eol_soh"]) == (2500, 9000, 0.80), "Sandia 区间快照不匹配"
    assert (sandia_mv["efc_low"], sandia_mv["efc_high"]) == (L.SANDIA_EFC_LOW, L.SANDIA_EFC_HIGH), "Sandia 代码与 manifest 不一致"

    tener = by_id["lfp_catl_tener_first_5y_zero_degradation_claim"]
    assert tener["used_in_model"] is False and tener["model_values"]["used_in_model"] is False, "天恒厂商宣称 used_in_model 必须为 False"
    assert tener["model_values"]["first_years_claim"] == 5 and tener["model_values"]["physical_zero_annual_rate"] is False
    assert tener["model_values"]["first_years_claim"] == L.TENER_CLAIM_FIRST_YEARS

    pnnl_cal = by_id["lfp_pnnl_33283_calendar_16y_and_eol60"]["model_values"]
    assert pnnl_cal["calendar_life_years"] == 16 and pnnl_cal["eol_soh_definition_example"] == 0.60
    assert pnnl_cal["calendar_life_years"] == L.PNNL_CALENDAR_LIFE_YEARS and pnnl_cal["eol_soh_definition_example"] == L.PNNL_EOL_SOH_DEFINITION_EXAMPLE
    pnnl_cyc = by_id["lfp_pnnl_cycle_2400efc_80dod"]["model_values"]
    assert pnnl_cyc["efc_at_80_dod_approx"] == 2400 and pnnl_cyc["efc_at_60_dod_approx"] == L.PNNL_EFC_AT_60_DOD_APPROX

    atb_mv = by_id["lfp_nrel_atb_2025_system_life_15y"]["model_values"]
    assert atb_mv["system_life_years"] == 15 and atb_mv["daily_cycle_assumption"] == 1 and atb_mv["annual_degradation_pct_disclosed"] is False
    assert atb_mv["system_life_years"] == L.ATB_SYSTEM_LIFE_YEARS

    blast_mv = by_id["lfp_blast_lite_pack_life_derate_20_30"]["model_values"]
    assert (blast_mv["pack_life_reduction_low"], blast_mv["pack_life_reduction_high"]) == (0.20, 0.30)
    assert blast_mv["caveats"] == list(L.BLAST_LIFETIME_CAVEATS)
    for c in L.BLAST_LIFETIME_CAVEATS:
        assert c in readme, f"README 缺少 BLAST caveat: {c}"

    for frac in ("lfp_keil_soc_step_70pct", "lfp_sungrow_powertitan_2_20y_frame", "lfp_tesla_megapack_25y_design_frame", "lfp_naumann_calendar_2018_dataset", "lfp_naumann_cycle_2020_dataset"):
        assert by_id[frac]["used_in_model"] is False
    assert by_id["lfp_keil_soc_step_70pct"]["model_values"]["soc_step_threshold_pct"] == 70 == L.KEIL_SOC_STEP_THRESHOLD_PCT
    assert by_id["lfp_sungrow_powertitan_2_20y_frame"]["model_values"]["lifecycle_frame_years"] == 20 == L.SUNGROW_FRAMEWORK_YEARS
    assert by_id["lfp_tesla_megapack_25y_design_frame"]["model_values"]["design_frame_years_max"] == 25 == L.TESLA_FRAMEWORK_YEARS

    demo_mv = by_id["lfp_demo_annual_degradation_rate_assumption"]
    assert demo_mv["verification_status"] == "演示参数" and demo_mv["model_values"]["assumption_label"] == L.DEMO_DEGRADATION_ASSUMPTION_LABEL
    cmp_expected = L.demo_lfp_anchor_comparison(0.02, 6000)
    assert demo_mv["model_values"]["anchor_comparison"] == cmp_expected, "演示衰减锚点对照表与代码实算不一致"
    for tok in ("演示假设（非有来源年率）", "11.05", "23.56", "53.85", "73.86", "72.38", "2,500", "9,000"):
        assert tok in readme, f"README LFP 专节缺少 token: {tok}"

    cases = L.build_lfp_sensitivity_cases()
    assert by_id["lfp_anchor_endpoint_sensitivity_bands"]["model_values"]["cases"] == cases
    assert by_id["lfp_anchor_endpoint_sensitivity_bands"]["model_values"]["uses_unsourced_blog_rates"] is False

    # 2) 折现率/融资政策三方一致与护栏
    fin_ids = tuple(sid for sid in by_id if sid.startswith("fin_") or sid.startswith("std_fin_"))
    F.validate_manifest_finance_entries(by_id, fin_ids)
    lpr1 = by_id["fin_lpr_1y_300"]
    lpr5 = by_id["fin_lpr_5y_plus_350"]
    assert abs(lpr1["model_values"]["lpr_1y"] - 0.03) < 1e-12 and lpr1["model_values"]["as_of"] == "2026-12-21"
    assert abs(lpr5["model_values"]["lpr_5y_plus"] - 0.035) < 1e-12 and lpr5["model_values"]["as_of"] == "2026-12-21"
    assert F.FINANCE_TIME_ANCHORS["fin_lpr_1y_300"]["values"]["lpr_1y"] == lpr1["model_values"]["lpr_1y"]
    assert F.FINANCE_TIME_ANCHORS["fin_lpr_5y_plus_350"]["values"]["lpr_5y_plus"] == lpr5["model_values"]["lpr_5y_plus"]
    assert F.FINANCE_TIME_ANCHORS["fin_lpr_1y_300"]["as_of"] == lpr1["model_values"]["as_of"] and F.FINANCE_TIME_ANCHORS["fin_lpr_1y_300"]["as_of"] == "2026-12-21"
    assert lpr1["model_values"]["time_value_label"] == "时点值、非长期常数" and lpr1["model_values"]["validity_note"]

    for k, item in F.FINANCE_TIME_ANCHORS.items():
        m = by_id[k]["model_values"]
        for vk, vv in item["values"].items():
            assert m[vk] == vv, f"时点锚 {k} 字段 {vk} 与代码常量不一致"
        assert m["as_of"] == item["as_of"] and m["validity_note"] == item["validity_note"]

    m136 = by_id["fin_mechanism_doc_136"]["model_values"]
    assert m136 == F.FINANCE_MECHANISMS["fin_mechanism_doc_136"]["model_values"]
    assert m136["written_date_note"] == "2025 年 1 月印发（精确日待核）" and m136["cutoff_date"] == "2025-06-01" and m136["scenario_switch_enabled"] is False
    m114 = by_id["fin_mechanism_doc_114"]["model_values"]
    assert m114 == F.FINANCE_MECHANISMS["fin_mechanism_doc_114"]["model_values"]
    assert m114["written_date"] == "2026-01-27" and m114["published_date"] == "2026-01-30"
    assert m114["uniform_capacity_price_amount"] is None and m114["scenario_switch_enabled"] is False and m114["conversion_ratio_cap"] == 1.0

    wacc_slot = by_id["fin_wacc_field_input_guard_slot"]["model_values"]
    for wkey in ("wacc", "ic", "wacc_from_is", "wacc_from_policy_rate"):
        assert wacc_slot.get(wkey) is None, f"WACC 护栏占位槽 {wkey} 必须保持 None，不得填入数值"

    iea_mv = by_id["fin_iea_techno_econ_wacc_bands"]["model_values"]
    assert (iea_mv["pv_onshore_wind_wacc_low"], iea_mv["pv_onshore_wind_wacc_high"]) == (0.04, 0.07) == F.IEA_WACC_BANDS["pv_onshore_wind_wacc"]
    assert (iea_mv["offshore_wind_wacc_low"], iea_mv["offshore_wind_wacc_high"]) == (0.05, 0.08) == F.IEA_WACC_BANDS["offshore_wind_wacc"]
    irena_mv = by_id["fin_irena_2024_global_wacc_band"]["model_values"]
    assert (irena_mv["wacc_band_low_europe"], irena_mv["wacc_band_high_africa"]) == (0.038, 0.12) == F.IRENA_2024_GLOBAL_WACC_BAND
    active = F.active_wacc_sensitivity_bands()
    assert 0.075 not in [v for pair in active.values() for v in pair], "IRENA 2016 历史对照值不得混入现行敏感性带"
    assert by_id["fin_irena_2016_china_wacc_historical_only"]["model_values"]["china_2016_historical_wacc"] == 0.075
    for sid in ("fin_iea_china_point_wacc_pending", "fin_irena_china_point_wacc_pending"):
        it = by_id[sid]
        assert it["verification_status"] == "待核验" and it["used_in_model"] is False and it["model_values"]["wacc_point_value"] is None
    for s in F.STANDARD_METADATA_REGISTRY:
        sid = "std_fin_" + "".join(ch.lower() if ch.isalnum() else "_" for ch in s["standard_no"]).strip("_")
        it = by_id[sid]
        assert it["verification_status"] == "待核验" and it["used_in_model"] is False and it["model_values"]["param_value"] is None

    bess_disc = by_id["demo_finance_discount"]["model_values"]["discount_rate"]
    assert bess_disc == 0.08, "bess 默认演示折现率 discount_rate 须保持 0.08 不改"
    assert F.SOCIAL_DISCOUNT_RATE_ENPV == 0.08 and F.SOCIAL_DISCOUNT_RATE_CONTEXT == "ENPV"
    for tok in ("2025—2026 年无全国统一商业新能源财务基准收益率常数", "4%–7%", "5%–8%", "3.8%", "12.0%", "7.5%", "时点值、非长期常数", "2026-12-21", "2026-11-02", "2027-12-31", "2026-01-27", "2026-01-30"):
        assert tok in readme, f"README 折现专节缺少 token: {tok}"

    # 3) 全仓禁值/禁串扫描
    _b6_check_repo_texts_banned()


def _check_b6_province_template_locks(data: dict) -> None:
    P = _b6_load_src_module("bess_arbitrage.province_templates")
    by_id = {s["id"]: s for s in data["sources"]}
    docs_file = ROOT / "docs" / "province_tou_templates.md"
    assert docs_file.exists(), "缺少 docs/province_tou_templates.md 明细登记文档"
    docs_text = docs_file.read_text(encoding="utf-8")

    expected_sh_float = {
        "agency_price": True, "line_loss": False, "transmission_energy": True,
        "system_op": False, "capacity_compensation": False, "fund": False,
    }
    assert P.PROVINCE_TEMPLATES["sh_50"]["floating_components"] == expected_sh_float

    mapping = [
        ("tou_tpl_sh_50", "sh_50"),
        ("tou_tpl_zj_112", "zj_112"),
        ("tou_tpl_gd_331", "gd_331"),
        ("tou_tpl_sd_68", "sd_68"),
        ("tou_tpl_ln_441", "ln_441"),
    ]
    for mid, key in mapping:
        tpl = P.PROVINCE_TEMPLATES[key]
        mv = by_id[mid]["model_values"]
        for f in ("doc_no", "effective_from", "template_status", "verified", "ratios", "floating_components"):
            assert mv[f] == tpl[f], f"{key} 字段 {f} 在代码与 manifest 不一致"
        assert by_id[mid]["used_in_model"] is False, f"{mid} 可选模板必须 used_in_model=false"

    # 浙江浮动基数与状态硬快照（输配不浮动，防误改布尔）
    zj_fc = P.PROVINCE_TEMPLATES["zj_112"]["floating_components"]
    assert zj_fc["transmission_energy"] is False and by_id["tou_tpl_zj_112"]["model_values"]["floating_components"]["transmission_energy"] is False
    assert zj_fc == {"agency_price": True, "line_loss": True, "transmission_energy": False, "system_op": True, "capacity_compensation": False, "fund": False}

    # 辽宁 experimental 与冲突未解硬快照
    ln = P.PROVINCE_TEMPLATES["ln_441"]
    assert ln["verified"] is False and by_id["tou_tpl_ln_441"]["model_values"]["verified"] is False
    assert by_id["tou_tpl_ln_441"]["verification_status"] == "待核验"
    assert ln["template_status"] == "experimental" and ln["base_conflict_unresolved"] is True
    assert ln["snapshot_2026_12"]["snapshot_month"] == "2026-12" and ln["snapshot_2026_12"]["source_level"] == "层级B"

    # 广东/山东关键边界硬快照
    assert P.PROVINCE_TEMPLATES["gd_331"]["floating_components"]["fund"] is False and P.PROVINCE_TEMPLATES["gd_331"]["floating_components"]["transmission_energy"] is True
    assert P.PROVINCE_TEMPLATES["sd_68"]["floating_components"]["capacity_compensation"] is True and P.PROVINCE_TEMPLATES["sd_68"]["capacity_charge"]["participates_in_tou_float"] is False

    assert "0.301044" in docs_text and "0.677434" in docs_text
    assert "0.046085" in docs_text, "上海快照残差分项 0.046085 须在省份明细文档登记"


if __name__ == "__main__":
    main()
