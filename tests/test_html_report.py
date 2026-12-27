"""自包含离线 HTML 报告（html_report.py）单元测试。"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from bess_arbitrage.billing import compute_monthly_bill
from bess_arbitrage.degradation_life import analyze_project_year_life
from bess_arbitrage.financing import compute_financing_report
from bess_arbitrage.html_report import (
    build_html_report,
    report_download_filename,
    write_html_report,
)
from bess_arbitrage.policy_tariffs import get_official_policy
from bess_arbitrage.scenarios import build_combo_config
from bess_arbitrage.simulation import simulate_project
from bess_arbitrage.tariff import get_preset


@lru_cache(maxsize=4)
def _results():
    r_load = simulate_project(build_combo_config("daytime_demand"), keep_hourly=True)
    r_free = simulate_project(get_preset("two_charge_two_discharge").to_config(), keep_hourly=True)
    return r_load, r_free


def test_minimal_html_report_offline_and_consistent() -> None:
    _, res = _results()
    html = build_html_report(res, generated_at="2026-12-25 10:00:00")
    assert html.startswith("<!DOCTYPE html>") and html.endswith("</html>")
    assert res.config.project_name in html
    assert "模型指标以实际运行为准" in html
    assert "演示数据" in html
    assert str(res.config_hash) in html
    assert f"{res.metrics['irr'] * 100:.2f}%" in html
    # 离线自包含：不得引用外部 CDN 的 plotly.js 或外部脚本/样式文件
    import re
    assert not re.findall(r"<script[^>]*\ssrc\s*=", html, flags=re.IGNORECASE), "不允许存在外部 <script src=...> 标签"
    assert "plotly.js" in html  # 内嵌 Plotly 运行时代码确实存在于文件内
    assert '<link rel="stylesheet" href="http' not in html
    # 内嵌 plotly.js 一次 + 其它图复用
    assert len(html.encode("utf-8")) > 3_000_000


def test_full_html_report_all_sections_and_deterministic(tmp_path: Path) -> None:
    res, _ = _results()
    fin = compute_financing_report(res)
    bill = compute_monthly_bill(res)
    life = analyze_project_year_life(res)
    pol = get_official_policy("sd_2026_68")
    extra = {"自定义测试表": pd.DataFrame({"列A": [1, 2], "列B": ["甲", "乙"]})}

    kwargs = dict(
        financing_report=fin,
        bill_result=bill,
        life_analysis=life,
        policy=pol,
        extra_tables=extra,
        extra_notes=["安全测试 <script>window.hacked=1</script>"],
        generated_at="2026-12-25 10:00:00",
    )
    h1 = build_html_report(res, **kwargs)
    h2 = build_html_report(res, **kwargs)
    assert h1 == h2, "固定生成时间参数后，两次生成 HTML 必须字节级完全一致"

    for heading in (
        "一、核心投资测算指标",
        "二、典型运行曲线与模型输入参数",
        "三、逐年收益与全投资税前现金流明细",
        "四、月度电费账单前后对比与全链路对账",
        "五、项目融资杠杆、折旧所得税与双口径回报",
        "六、官方分时电价政策溯源与浮动比例",
        "七、ASTM E1049 雨流计数与电池循环寿命机理评估",
        "八、补充数据表",
    ):
        assert heading in h1, f"缺少章节：{heading}"

    assert "鲁发改价格函〔2026〕68号" in h1
    assert pol.source_urls[0] in h1
    assert "<script>window.hacked=1</script>" not in h1
    assert "&lt;script&gt;window.hacked=1&lt;/script&gt;" in h1
    assert "@media print" in h1

    out = tmp_path / "report.html"
    write_html_report(str(out), res, **kwargs)
    assert out.exists() and out.read_text(encoding="utf-8") == h1


def test_report_download_filename_sanitizes_illegal_chars() -> None:
    assert report_download_filename('测试/工厂:A*B?C"D<E>|') == "测试工厂ABCDE_测算报告.html"
    assert report_download_filename("   ") == "工商业储能_测算报告.html"
