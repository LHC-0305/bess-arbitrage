#!/usr/bin/env python3
"""用 Playwright 驱动真实运行的 Streamlit 网页，截取 README 用的四张界面实截图。

截图文件（写入 ``docs/assets/``）：
- ``06_streamlit_overview.png``：默认「两充两放」示例的测算总览（KPI + 现金流曲线）；
- ``07_streamlit_strategy_compare.png``：LP vs 规则策略对比页实跑结果与典型日曲线；
- ``12_streamlit_load_netload.png``：日间工厂场景下的关口负荷视角（原始负荷 vs 净负荷 + 自用/上网拆分）；
- ``13_streamlit_sizing_scan.png``：日间工厂场景下的容量配比寻优（与 README ``AUTO_SIZING`` 完全同源）。

注意（Streamlit ``st.tabs`` 特性）：侧边栏按钮点击后只会重跑脚本，**不会程序化切换当前激活标签页**。
因此切场景前必须先切到「测算总览」标签页，再等待该页独有的「首年需量电费节省」卡片可见。

运行方式（需安装 Playwright 与 Chromium；普通运行工具不需要）：
    python scripts/capture_streamlit_screenshots.py                # 依次截取全部 4 张
    python scripts/capture_streamlit_screenshots.py --only 12,13   # 只重截指定编号（06/07/12/13 子集）
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
for p in (str(SRC_DIR), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from export_readme_charts import _find_chromium  # noqa: E402

ASSETS_DIR = ROOT / "docs" / "assets"
ALL_SHOTS = ("06", "07", "12", "13", "19", "20", "21", "27", "28", "29", "35", "36", "37", "38", "39", "43", "44", "45", "48", "51")
SCENARIO_BUTTON_NAME = re.compile(r"日间工厂防逆流与需量协同")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_healthy(port: int, proc: subprocess.Popen, timeout_s: float = 90.0) -> None:
    url = f"http://127.0.0.1:{port}/_stcore/health"
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            raise SystemExit(f"Streamlit 子进程提前退出，退出码：{proc.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if resp.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit("等待 Streamlit 健康检查超时。")


def _scroll_heading_to_top(page, tag_name: str, needle: str, top_offset: int = 76) -> None:
    """把指定标题精确滚到距浏览器视口顶部 ``top_offset`` px（兼容 window 与 Streamlit 内部滚动容器）。"""
    loc = page.locator(tag_name, has_text=needle).last
    loc.wait_for(state="visible", timeout=60_000)
    loc.evaluate(
        """(el, off) => {
            // 先由内向外修正可滚动祖先容器，最后按视口偏差修正 window
            const containers = [];
            let p = el.parentElement;
            while (p && p !== document.body) {
                const oy = getComputedStyle(p).overflowY;
                if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 20) {
                    containers.push(p);
                }
                p = p.parentElement;
            }
            for (const c of containers.reverse()) {
                const delta = el.getBoundingClientRect().top - off;
                c.scrollTop = Math.max(0, c.scrollTop + delta);
            }
            const deltaWin = el.getBoundingClientRect().top - off;
            window.scrollBy({top: deltaWin, left: 0, behavior: 'instant'});
        }""",
        top_offset,
    )
    page.wait_for_timeout(400)


def _fit_viewport_for_range(page, heading_loc, bottom_loc, max_height: int = 1680) -> None:
    """调整视口高度，使从标题到指定底部元素（含来源注记）完整落入一屏内，随后回滚定位标题。"""
    heading_loc.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    hb = heading_loc.bounding_box()
    bb = bottom_loc.bounding_box()
    assert hb is not None and bb is not None
    # bounding_box 相对视口；两者高度差不依赖当前滚动位置
    span_px = (bb["y"] + bb["height"]) - hb["y"]
    needed = int(min(max(span_px + 130, 1240), max_height))
    page.set_viewport_size({"width": 1440, "height": needed})
    page.wait_for_timeout(500)


def _click_tab_by_keyword(page, keyword: str) -> None:
    """点击顶部 tab 按钮并等待其进入 aria-selected=true 激活状态。"""
    tab = page.get_by_role("tab", name=re.compile(re.escape(keyword))).first
    tab.click()
    page.wait_for_function(
        "(el) => el.getAttribute('aria-selected') === 'true'",
        arg=tab.element_handle(),
        timeout=30_000,
    )
    page.wait_for_timeout(800)


def _ensure_daytime_demand_scenario(page) -> None:
    """确保当前处于「日间工厂防逆流与需量协同」场景（必要时切回测算总览并点击侧边栏场景按钮）。"""
    _click_tab_by_keyword(page, "测算总览")
    demand_kpi = page.get_by_text("首年需量电费节省", exact=False).first
    already_ok = False
    try:
        demand_kpi.wait_for(state="visible", timeout=3000)
        already_ok = "日间工厂" in page.locator('input[aria-label="项目名称"]').input_value()
    except Exception:
        already_ok = False
    if already_ok:
        print("[PAGE] 当前已是日间工厂场景，跳过重复场景切换。", flush=True)
        return

    page.get_by_role("button", name=SCENARIO_BUTTON_NAME).first.click()
    # 仅当启用负荷的场景加载完成且「测算总览」为激活页时，该卡片才会可见
    demand_kpi.wait_for(state="visible", timeout=240_000)
    page.wait_for_timeout(1500)
    print("[PAGE] 已切换到「日间工厂防逆流与需量协同」场景并加载完成。", flush=True)


def _shot_06(page) -> None:
    _click_tab_by_keyword(page, "测算总览")
    page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="visible", timeout=120_000)
    page.wait_for_timeout(2000)
    page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
    page.wait_for_timeout(500)
    out = ASSETS_DIR / "06_streamlit_overview.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_07(page) -> None:
    _click_tab_by_keyword(page, "高级参数与策略对比")
    btn = page.get_by_role("button", name="运行 LP vs 规则策略对比").first
    btn.wait_for(state="visible", timeout=60_000)
    btn.click()
    page.get_by_text("LP 相对规则策略首年毛套利收益", exact=False).first.wait_for(state="visible", timeout=300_000)
    page.wait_for_timeout(3500)
    heading = page.locator("h1, h2, h3", has_text="策略对比").first
    bottom_el = page.locator('[data-testid="stPlotlyChart"]').last
    _fit_viewport_for_range(page, heading, bottom_el)
    _scroll_heading_to_top(page, "h1, h2, h3", "策略对比", top_offset=70)
    page.wait_for_timeout(800)
    hb = heading.bounding_box()
    assert hb is not None and 20 <= hb["y"] <= 130, f"07 标题滚动位置异常: {hb}"
    out = ASSETS_DIR / "07_streamlit_strategy_compare.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_12(page) -> None:
    _ensure_daytime_demand_scenario(page)
    _click_tab_by_keyword(page, "充放电与关口曲线")
    page.get_by_text("关口负荷视角", exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(3500)
    page.set_viewport_size({"width": 1440, "height": 1520})
    page.wait_for_timeout(500)
    _scroll_heading_to_top(page, "h4", "关口负荷视角", top_offset=64)
    page.wait_for_timeout(1000)
    hb = page.locator("h4", has_text="关口负荷视角").first.bounding_box()
    assert hb is not None and 20 <= hb["y"] <= 130, f"12 标题滚动位置异常: {hb}"
    out = ASSETS_DIR / "12_streamlit_load_netload.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_13(page) -> None:
    _ensure_daytime_demand_scenario(page)
    _click_tab_by_keyword(page, "负荷与容量寻优")
    caps_input = page.locator('input[aria-label="候选额定容量列表（kWh，逗号分隔）"]')
    durs_input = page.locator('input[aria-label="候选放电时长列表（小时，逗号分隔，如 1, 2, 4）"]')
    caps_input.fill("500, 1000, 1500, 2000, 2500, 3000")
    durs_input.fill("1, 2")
    durs_input.press("Tab")
    page.get_by_role("button", name="运行容量配比寻优").click()
    page.get_by_text("容量配比寻优结果", exact=False).first.wait_for(state="visible", timeout=360_000)
    page.get_by_text("NPV 最优配比", exact=False).first.wait_for(state="visible", timeout=60_000)
    page.wait_for_timeout(3500)
    # 与 AUTO_SIZING 区块逐项对账：NPV 最优 1500 kWh -> NPV 102.92 万元；IRR 最优 500/1h -> IRR 39.55%
    body_text = page.locator("body").inner_text()
    for token in ("102.92", "39.55"):
        if token not in body_text:
            raise SystemExit(f"寻优页未出现预期实测指标 {token}，请检查场景是否切对（页面片段：{body_text[:400]}）")
    page.set_viewport_size({"width": 1440, "height": 1420})
    page.wait_for_timeout(500)
    _scroll_heading_to_top(page, "h4", "容量配比寻优结果", top_offset=64)
    page.wait_for_timeout(1000)
    hb = page.locator("h4", has_text="容量配比寻优结果").first.bounding_box()
    assert hb is not None and 20 <= hb["y"] <= 130, f"13 标题滚动位置异常: {hb}"
    out = ASSETS_DIR / "13_streamlit_sizing_scan.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)



def _select_adv_radio(page, needle: str, expect_text: str) -> None:
    """在第 8 页点击指定单选子面板并等待其特征文本出现。"""
    radio_label = page.locator('div[role="radiogroup"] label', has_text=needle).first
    radio_label.wait_for(state="visible", timeout=60_000)
    radio_label.click()
    page.get_by_text(expect_text, exact=False).first.wait_for(state="visible", timeout=120_000)
    page.wait_for_timeout(1800)


def _shot_19(page) -> None:
    _click_tab_by_keyword(page, "账单·投融资·寿命")
    _select_adv_radio(page, "投融资杠杆与税务", "资本金 IRR（含杠杆）")
    body_text = page.locator("body").inner_text()
    for token in ("资本金 IRR（含杠杆）", "全投资税后 IRR", "最小偿债备付率 DSCR"):
        if token not in body_text:
            raise SystemExit(f"19 投融资页缺少 KPI：{token}")
    page.set_viewport_size({"width": 1440, "height": 1660})
    page.wait_for_timeout(500)
    heading = page.locator("h3", has_text="账单对账").first
    bottom_el = page.locator('[data-testid="stPlotlyChart"]').last
    _fit_viewport_for_range(page, heading, bottom_el, max_height=1800)
    _scroll_heading_to_top(page, "h3", "账单对账", top_offset=80)
    page.wait_for_timeout(1000)
    hb = page.locator("h3", has_text="账单对账").last.bounding_box()
    assert hb is not None and 20 <= hb["y"] <= 150, f"19 标题滚动位置异常: {hb}"
    out = ASSETS_DIR / "19_streamlit_financing_jcurve.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_20(page) -> None:
    _ensure_daytime_demand_scenario(page)
    _click_tab_by_keyword(page, "账单·投融资·寿命")
    _select_adv_radio(page, "月度账单与计费比选", "账单口径年节省电费")
    page.get_by_text("对账桥最大闭合残差", exact=False).first.wait_for(state="visible", timeout=60_000)
    body_text = page.locator("body").inner_text()
    # 对账核心 KPI 与 AUTO_BILL_BRIDGE 同源（29.54 万元、11.10% 节费率、0 残差）
    for token in ("29.54", "11.10%", "0.00e+00"):
        if token not in body_text:
            raise SystemExit(f"20 账单页未出现预期实测值 {token}（页面片段：{body_text[:600]}）")
    page.set_viewport_size({"width": 1440, "height": 1660})
    page.wait_for_timeout(500)
    _scroll_heading_to_top(page, "h3", "账单对账", top_offset=80)
    page.wait_for_timeout(1000)
    hb = page.locator("h3", has_text="账单对账").last.bounding_box()
    assert hb is not None and 20 <= hb["y"] <= 150, f"20 标题滚动位置异常: {hb}"
    out = ASSETS_DIR / "20_streamlit_bill_bridge.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_21(page) -> None:
    _click_tab_by_keyword(page, "账单·投融资·寿命")
    _select_adv_radio(page, "官方政策比例库", "四省现行分时电价政策浮动比例与年时段小时对比")
    page.get_by_text("浮动基数官方口径", exact=False).first.wait_for(state="visible", timeout=60_000)
    body_text = page.locator("body").inner_text()
    for token in ("鲁发改价格函〔2026〕68号", "浮动基数官方口径", "官方原文/说明链接", "将此政策载入当前测算"):
        if token not in body_text:
            raise SystemExit(f"21 政策比例库缺少官方文号 {token}")
    page.set_viewport_size({"width": 1440, "height": 1720})
    page.wait_for_timeout(500)
    # 第 8 页大标题本就位于页面内容最顶端（自然位置距视口顶约 146px），
    # 直接把所有可滚动祖先容器与 window 归零回到自然顶部，避免半行副标题残字进入画面。
    page.evaluate(
        """() => {
            const hs = [...document.querySelectorAll('h3')].filter(e => e.innerText.includes('账单对账'));
            const el = hs[hs.length - 1];
            if (el) {
                let node = el.parentElement;
                while (node && node !== document.body) {
                    if (node.scrollHeight > node.clientHeight + 10) node.scrollTop = 0;
                    node = node.parentElement;
                }
            }
            window.scrollTo({top: 0, left: 0, behavior: 'instant'});
            document.documentElement.scrollTop = 0;
            document.body.scrollTop = 0;
        }"""
    )
    page.wait_for_timeout(800)
    hb = page.locator("h3", has_text="账单对账").last.bounding_box()
    assert hb is not None and 210 <= hb["y"] <= 240, f"21 标题自然顶部位置异常: {hb}"
    # 将视口底边收在底部蓝色声明框（stAlert）顶边上方 10px，避免视口最底端残留半行声明文字
    alert_boxes = page.locator('[data-testid="stAlert"]').all()
    alert_boxes_b = [b for b in (a.bounding_box() for a in alert_boxes) if b is not None and b["y"] > 1200]
    if alert_boxes_b:
        bottom_top_y = min(b["y"] for b in alert_boxes_b)
        new_h = int(bottom_top_y) - 10
        if 1400 <= new_h <= 1720:
            page.set_viewport_size({"width": 1440, "height": new_h})
            page.wait_for_timeout(400)
    out = ASSETS_DIR / "21_streamlit_official_policies.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)



def _scroll_to_v4_natural_top(page) -> None:
    """回到第 9 页自然顶部（所有可滚动容器归零），使第 9 页大标题与 radio 行完整入镜。"""
    page.evaluate(
        """() => {
            const node = document.querySelector('section.main') || document.documentElement;
            const all = [document.documentElement, document.body, node, ...document.querySelectorAll('div, section')];
            for (const el of all) {
                if (el && el.scrollHeight > el.clientHeight + 10) el.scrollTop = 0;
            }
            window.scrollTo({top: 0, left: 0, behavior: 'instant'});
        }"""
    )
    page.wait_for_timeout(900)


def _trim_viewport_bottom(page, max_h: int = 1780) -> None:
    """把视口底边收在最后一个 Plotly 图底部下方 16px（或 max_h 封顶），避免底部露出半截表格。"""
    page.set_viewport_size({"width": 1440, "height": max_h})
    page.wait_for_timeout(600)
    for _ in range(2):
        plots = page.locator('[data-testid="stPlotlyChart"]').all()
        boxes = [b for b in (p.bounding_box() for p in plots) if b is not None and b["height"] > 100]
        if not boxes:
            break
        last_b = max(boxes, key=lambda b: b["y"] + b["height"])
        target_h = max(900, min(max_h, int(last_b["y"] + last_b["height"]) + 8))
        cur_h = page.viewport_size["height"] if page.viewport_size else max_h
        if abs(target_h - cur_h) <= 3:
            break
        page.set_viewport_size({"width": 1440, "height": target_h})
        page.wait_for_timeout(600)


def _shot_27(page) -> None:
    """第 9 页：二维容量×功率寻优（完整 4×4 = 16 候选实测，复现 NPV 最优点迁移 5.92 万元错配成本）。"""
    _click_tab_by_keyword(page, "进阶决策实验室")
    _select_adv_radio(page, "二维容量功率寻优", "二维全 LP 寻优")
    grid_lbl = page.locator('div[role="radiogroup"] label', has_text="README 完整 4×4").first
    grid_lbl.wait_for(state="visible", timeout=30_000)
    grid_lbl.click()
    page.wait_for_timeout(800)
    btn = page.get_by_role("button", name=re.compile("运行二维容量")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    page.get_by_text("59,205", exact=False).first.wait_for(state="visible", timeout=240_000)
    page.wait_for_timeout(2000)
    body_text = page.locator("body").inner_text()
    for token in ("59,205", "245.89", "239.97", "2000 kWh / 750 kW"):
        if token not in body_text:
            raise SystemExit(f"27 二维寻优页缺少预期实测文本 {token}")
    _scroll_to_v4_natural_top(page)
    _trim_viewport_bottom(page, max_h=1760)
    out = ASSETS_DIR / "27_streamlit_2d_power_sizing.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_28(page) -> None:
    """第 9 页：增值税留抵抵扣与贷款宽限期（默认 0 宽限期与 12.080 万期初留抵手算锚点）。"""
    _click_tab_by_keyword(page, "进阶决策实验室")
    _select_adv_radio(page, "增值税留抵与宽限期", "增值税 VAT 留抵滚动抵扣")
    page.get_by_text("12.080 万元", exact=False).first.wait_for(state="visible", timeout=60_000)
    page.wait_for_timeout(1800)
    body_text = page.locator("body").inner_text()
    for token in ("12.080 万元", "25.13 万元", "会计勾稽闭环"):
        if token not in body_text:
            raise SystemExit(f"28 VAT 页缺少预期实测值 {token}")
    _scroll_to_v4_natural_top(page)
    _trim_viewport_bottom(page, max_h=1800)
    out = ASSETS_DIR / "28_streamlit_vat_grace_dscr.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_29(page) -> None:
    """第 9 页：LHS 风险量化与极端压力测试（默认 N=24、seed=42，与 README AUTO_RISK_QUANTILES 完全同源）。"""
    _click_tab_by_keyword(page, "进阶决策实验室")
    _select_adv_radio(page, "风险量化与压力测试", "拉丁超立方（LHS）参数不确定性传播")
    btn = page.get_by_role("button", name=re.compile("运行 LHS 风险量化")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    page.get_by_text("19.01% / 27.08% / 36.86%", exact=False).first.wait_for(state="visible", timeout=300_000)
    page.wait_for_timeout(2000)
    body_text = page.locator("body").inner_text()
    for token in ("19.01% / 27.08% / 36.86%", "57.4 / 93.9 / 160.3"):
        if token not in body_text:
            raise SystemExit(f"29 风险页缺少预期实测分位数 {token}")
    _scroll_to_v4_natural_top(page)
    _trim_viewport_bottom(page, max_h=1840)
    out = ASSETS_DIR / "29_streamlit_uncertainty_stress.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _select_v5_radio(page, needle: str, expect_text: str) -> None:
    """在第 10 页精确点击指定子面板单选项（限定在带『选择前沿分析模块』标签的 radiogroup 内，避免命中嵌套 radio）。"""
    group = page.locator('[data-testid="stRadio"]', has_text="选择前沿分析模块").first
    lbl = group.locator('label', has_text=needle).first
    lbl.wait_for(state="visible", timeout=60_000)
    lbl.click()
    page.get_by_text(expect_text, exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(1800)


def _fit_v5_viewport_and_capture(page, filename: str, tokens: tuple[str, ...]) -> None:
    """校验页面确实出现预期实跑数值、无报错框，再把视口调整为『大标题 + 参数控件 + KPI + 图 + 第一张表』完整入镜后截图。"""
    body_text = page.locator("body").inner_text()
    for token in tokens:
        if token not in body_text:
            raise SystemExit(f"{filename} 截图前校验失败：页面未出现预期实测文本 {token!r}")
    if page.locator('[data-testid="stException"]').count() > 0:
        raise SystemExit(f"{filename} 截图前页面存在 stException 异常框！")

    _scroll_to_v4_natural_top(page)
    heading_loc = page.locator("h2", has_text="前沿市场、融资与尾部风险决策室").last
    bottom_loc = page.locator('div[role="tabpanel"]:visible div[data-testid="stDataFrame"]').first
    bottom_loc.wait_for(state="visible", timeout=60_000)
    _fit_viewport_for_range(page, heading_loc, bottom_loc, max_height=1960)
    _scroll_heading_to_top(page, "h2", "前沿市场、融资与尾部风险决策室", top_offset=76)
    page.wait_for_timeout(1200)
    out = ASSETS_DIR / filename
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_35(page) -> None:
    """第 10 页：现货双结算与滚动 MPC（默认 3 天、seed=42 自动实跑，MPC 净收益 2,473.90 元）。"""
    _click_tab_by_keyword(page, "前沿市场与风控")
    _select_v5_radio(page, "现货双结算与MPC", "独立储能现货双结算与滚动 MPC")
    page.get_by_text("2,473.90", exact=False).first.wait_for(state="visible", timeout=60_000)
    page.wait_for_timeout(2000)
    _fit_v5_viewport_and_capture(page, "35_streamlit_spot_mpc.png", ("2,473.90", "+164.24", "92.96%"))


def _shot_36(page) -> None:
    """第 10 页：多市场收益叠加 MILP（默认 30 天实跑，增量收益 +6,030.00 元、盈亏补贴 1.1609 元/kWh）。"""
    _click_tab_by_keyword(page, "前沿市场与风控")
    _select_v5_radio(page, "多市场收益叠加", "多市场收益叠加 MILP（峰谷套利 + 需求响应）")
    btn = page.get_by_role("button", name=re.compile("运行多市场收益叠加 MILP")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    page.get_by_text("+6,030.00", exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(2200)
    _fit_v5_viewport_and_capture(page, "36_streamlit_revenue_stacking.png", ("35,789.41", "+6,030.00", "1.1609 元/kWh"))


def _shot_37(page) -> None:
    """第 10 页：DSCR 偿债塑形（基准 1.0× 自动实跑，同本金利息节约与原生平价 1e-16 对账）。"""
    _click_tab_by_keyword(page, "前沿市场与风控")
    _select_v5_radio(page, "DSCR偿债塑形", "DSCR 偿债塑形与最大可贷额度反推")
    page.get_by_text("原生财务平价最大误差", exact=False).first.wait_for(state="visible", timeout=90_000)
    page.get_by_text("735,000", exact=False).first.wait_for(state="visible", timeout=60_000)
    page.wait_for_timeout(2000)
    _fit_v5_viewport_and_capture(page, "37_streamlit_debt_sculpting.png", ("原生财务平价最大误差", "735,000", "等额本金", "DSCR 塑形"))


def _shot_38(page) -> None:
    """第 10 页：电芯增容寻优（默认 3×3 九组合按钮实跑，最优增容第 4 年+60% ΔNPV +30.03 万元、IRR -0.98pp）。"""
    _click_tab_by_keyword(page, "前沿市场与风控")
    _select_v5_radio(page, "电芯增容寻优", "电芯增容时点 × 比例寻优与报价盈亏平衡")
    btn = page.get_by_role("button", name=re.compile("运行电芯增容网格寻优")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    page.get_by_text("+30.03 万元", exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(2200)
    _fit_v5_viewport_and_capture(page, "38_streamlit_augmentation.png", ("+30.03 万元", "-0.98 个百分点", "1.6510 元/Wh"))


def _shot_39(page) -> None:
    """第 10 页：Copula 尾部风险（滑块调至 N=24 快速实跑约 50s，读回真实 KPI 文本并打印供 README 注记核对）。"""
    _click_tab_by_keyword(page, "前沿市场与风控")
    _select_v5_radio(page, "Copula尾部风险", "高斯 Copula 相关尾部风险（VaR / CVaR 与尾部归因）")

    slider_box = page.locator('[data-testid="stSlider"]', has_text="每方案样本数 N").first
    slider_input = slider_box.locator('input[type="range"]').first
    slider_input.wait_for(state="attached", timeout=30_000)
    # 新版 Streamlit 滑块可视轨道覆盖原生 range input，鼠标点击会被拦截；改用 DOM focus + 键盘 ArrowLeft。
    # 初始 48、步长 8、下界 16，步进序列 48->40->32->24 为 8 的等差网格且单调递减，循环内每次重读焦点和值，
    # 可免疫中途 Streamlit rerun 引起的 DOM 替换或按键吞没，绝不越过 24。
    for _ in range(15):
        if str(slider_input.input_value()) == "24":
            break
        slider_input.focus()
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(650)
    page.keyboard.press("Tab")
    for _ in range(30):
        if str(slider_input.input_value()) == "24":
            break
        page.wait_for_timeout(500)
    cur_slider_val = str(slider_input.input_value())
    if cur_slider_val != "24":
        raise SystemExit(f"Copula 样本数滑块未成功提交为 24（当前值为 {cur_slider_val!r}）")
    page.wait_for_timeout(1800)

    btn = page.get_by_role("button", name=re.compile("运行 Copula 尾部风险量化")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    page.get_by_text("边际分层最大误差", exact=False).first.wait_for(state="visible", timeout=240_000)
    page.get_by_text("CVaR_95 恶化幅度", exact=False).first.wait_for(state="visible", timeout=60_000)
    page.wait_for_timeout(2500)

    metrics_text = page.locator('[data-testid="stMetric"]').all_inner_texts()
    print("[SHOT-39 KPI] " + " | ".join(t.replace("\n", ": ") for t in metrics_text), flush=True)
    err_boxes = page.locator('[data-testid="stAlert"]').all_inner_texts()
    for t in err_boxes:
        if "未通过校验" in t or "失败" in t:
            raise SystemExit(f"Copula 面板弹出错误提示：{t}")

    _fit_v5_viewport_and_capture(
        page,
        "39_streamlit_copula_tail_risk.png",
        ("边际分层最大误差", "CVaR_95 恶化幅度", "+24.84 万元", "19.94 万元"),
    )

def _select_v6_radio(page, needle: str, expect_text: str) -> None:
    """在第 11 页精确点击指定子面板单选项并等待其子面板标题可见。"""
    group = page.locator('[data-testid="stRadio"]', has_text="选择 v0.6 深度推演模块").first
    lbl = group.locator('label', has_text=needle).first
    lbl.wait_for(state="visible", timeout=60_000)
    lbl.click()
    panel = page.locator('div[role="tabpanel"]:visible').last
    panel.get_by_text(expect_text, exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(1500)


def _fit_v6_viewport_and_capture(page, filename: str, tokens: tuple[str, ...]) -> None:
    """校验当前可见 tabpanel 内包含预期实测 KPI 且无异常，精确框选『页标题 + 参数 + KPI + 完整四联图（含图例与来源注记）』。"""
    panel = page.locator('div[role="tabpanel"]:visible').last
    body_text = panel.inner_text()
    for token in tokens:
        if token not in body_text:
            raise SystemExit(f"{filename} 截图前校验失败：页面未出现预期实测文本 {token!r}（片段：{body_text[:700]}）")
    if page.locator('[data-testid="stException"]').count() > 0:
        raise SystemExit(f"{filename} 截图前页面存在 stException 异常框！")

    bottom_loc = panel.locator('div[data-testid="stPlotlyChart"]').last
    bottom_loc.wait_for(state="visible", timeout=60_000)
    max_h = 2800
    for _ in range(3):
        page.set_viewport_size({"width": 1440, "height": max_h})
        _scroll_to_v4_natural_top(page)
        page.wait_for_timeout(600)
        bb = bottom_loc.bounding_box()
        assert bb is not None, f"{filename} 未获取到 Plotly 容器边界框"
        target_h = max(1240, min(max_h, int(bb["y"] + bb["height"]) + 12))
        cur_h = page.viewport_size["height"] if page.viewport_size else max_h
        if abs(target_h - cur_h) <= 3:
            break
        page.set_viewport_size({"width": 1440, "height": target_h})
        _scroll_to_v4_natural_top(page)
        page.wait_for_timeout(500)
    page.wait_for_timeout(500)
    out = ASSETS_DIR / filename
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_43(page) -> None:
    """第 11 页子面板 1：极速向量引擎（默认 N=50,000 自动实跑，10 项指标对账 PASS）。"""
    _click_tab_by_keyword(page, "v0.6 极速推演")
    panel = page.locator('div[role="tabpanel"]:visible').last
    panel.get_by_text("10 项指标对账全部 PASS", exact=False).first.wait_for(state="visible", timeout=120_000)
    page.wait_for_timeout(2000)
    md_texts = [t for t in panel.locator('[data-testid="stMarkdownContainer"]').all_inner_texts() if "核心结果锚点" in t]
    print("[SHOT-43 ANCHOR] " + (md_texts[0] if md_texts else "N/A"), flush=True)
    _fit_v6_viewport_and_capture(
        page,
        "43_streamlit_fast_ensemble.png",
        ("10 项指标对账全部 PASS", "核心结果锚点", "CVaR95尾部均值 =", "NPV 均值"),
    )


def _shot_44(page) -> None:
    """第 11 页子面板 2：肥尾 Copula 与百万尾部样本 10,000× 扩容（点击实跑统一 R=40 全网格）。"""
    _click_tab_by_keyword(page, "v0.6 极速推演")
    _select_v6_radio(page, "肥尾 Copula 与尾部扩容", "模块 22：Student-t 肥尾 Copula")
    btn = page.get_by_role("button", name=re.compile("运行百万样本 10,000× 全网格扩容")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    panel = page.locator('div[role="tabpanel"]:visible').last
    panel.get_by_text("10,000× 尾部样本扩容实证", exact=False).first.wait_for(state="visible", timeout=300_000)
    page.wait_for_timeout(2500)
    alerts = [t for t in panel.locator('[data-testid="stAlert"]').all_inner_texts() if "10,000×" in t]
    warns = [t for t in panel.locator('[data-testid="stAlert"]').all_inner_texts() if "尾部共振效应" in t]
    print("[SHOT-44 RESOLUTION] " + (alerts[0] if alerts else "N/A"), flush=True)
    print("[SHOT-44 TAIL] " + (warns[0] if warns else "N/A"), flush=True)
    _fit_v6_viewport_and_capture(
        page,
        "44_streamlit_tcopula_tail.png",
        ("10,000× 尾部样本扩容实证", "比值精确 10,000.0×", "尾部共振效应", "模块 22：Student-t 肥尾 Copula"),
    )


def _shot_45(page) -> None:
    """第 11 页子面板 3：Mean-CVaR 两阶段随机 MILP 投标（默认快算档按钮实跑）。"""
    _click_tab_by_keyword(page, "v0.6 极速推演")
    _select_v6_radio(page, "Mean-CVaR 随机投标", "模块 23：Mean-CVaR 两阶段随机 MILP")
    btn = page.get_by_role("button", name=re.compile("运行 Mean-CVaR 两阶段随机 MILP 投标优化")).first
    btn.wait_for(state="visible", timeout=30_000)
    btn.click()
    panel = page.locator('div[role="tabpanel"]:visible').last
    panel.get_by_text("MILP 物理与结算铁律自检通过", exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(2500)
    md_texts = [t for t in panel.locator('[data-testid="stMarkdownContainer"]').all_inner_texts() if "核心结果锚点" in t]
    print("[SHOT-45 ANCHOR] " + (md_texts[0] if md_texts else "N/A"), flush=True)
    _fit_v6_viewport_and_capture(
        page,
        "45_streamlit_cvar_bidding_milp.png",
        ("MILP 物理与结算铁律自检通过", "核心结果锚点", "0.00e+00 kWh", "Mean–CVaR 样本内外前沿对比表"),
    )


def _shot_48(page) -> None:
    """第 11 页扩展专区：自适应重调度策略包络引擎（展开专区、点击按钮实跑默认参数）。"""
    _click_tab_by_keyword(page, "v0.6 极速推演")
    _select_v6_radio(page, "Mean-CVaR 随机投标", "模块 23：Mean-CVaR 两阶段随机 MILP")

    expander = page.locator('[data-testid="stExpander"]', has_text="自适应 LP 重调度策略包络引擎").last
    expander.wait_for(state="visible", timeout=30_000)
    btn = expander.get_by_role("button", name=re.compile("运行自适应包络分析")).first
    if btn.count() == 0 or not btn.is_visible():
        expander.locator("summary").first.click(force=True)
    btn = expander.get_by_role("button", name=re.compile("运行自适应包络分析")).first
    btn.wait_for(state="visible", timeout=30_000)
    page.wait_for_timeout(500)
    btn.click()
    expander.get_by_text("下界定理核验", exact=False).first.wait_for(state="visible", timeout=180_000)
    page.wait_for_timeout(3000)

    body_text = expander.inner_text()
    for token in ("下界定理核验", "同粒度 LP 重排加速比", "自适应重排 NPV 均值", "固定轨迹失真警示"):
        if token not in body_text:
            raise SystemExit(f"48 截图校验失败：专区缺少文本 {token!r}，片段：{body_text[:600]}")
    if page.locator('[data-testid="stException"]').count() > 0:
        raise SystemExit("48 截图前页面存在 stException 异常框！")
    anchor_lines = [ln for ln in body_text.splitlines() if ("×" in ln or "缺口" in ln or "万元" in ln)][:12]
    print("[SHOT-48 ANCHOR] " + " | ".join(anchor_lines), flush=True)

    def _scroll_expander_to_top() -> None:
        expander.evaluate(
            """(el) => {
                let p = el.parentElement;
                while (p && p !== document.body) {
                    const oy = getComputedStyle(p).overflowY;
                    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 20) {
                        p.scrollTop = Math.max(0, p.scrollTop + el.getBoundingClientRect().top - 78);
                    }
                    p = p.parentElement;
                }
                window.scrollBy({top: el.getBoundingClientRect().top - 78, left: 0, behavior: 'instant'});
            }"""
        )
        page.wait_for_timeout(500)

    first_chart = expander.locator('div[data-testid="stPlotlyChart"]').first
    first_chart.wait_for(state="visible", timeout=30_000)
    target_h = 2100
    for _ in range(6):
        page.set_viewport_size({"width": 1440, "height": target_h})
        _scroll_expander_to_top()
        hb = expander.bounding_box()
        cb = first_chart.bounding_box()
        assert hb is not None and cb is not None
        needed = int(cb["y"] + cb["height"] - hb["y"] + 150)
        new_target = max(1400, min(2800, needed))
        if abs(new_target - target_h) <= 5:
            target_h = new_target
            page.set_viewport_size({"width": 1440, "height": target_h})
            _scroll_expander_to_top()
            break
        target_h = new_target
    page.wait_for_timeout(1200)
    out = ASSETS_DIR / "48_streamlit_adaptive_envelope.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def _shot_51(page) -> None:
    """第 11 页底部新增专区：片段重组束搜索精调引擎（展开专区、点击按钮实跑默认参数后截图）。"""
    _click_tab_by_keyword(page, "v0.6 极速推演")
    _select_v6_radio(page, "Mean-CVaR 随机投标", "模块 23：Mean-CVaR 两阶段随机 MILP")

    expander = page.locator('[data-testid="stExpander"]', has_text="片段重组束搜索精调引擎").last
    expander.wait_for(state="visible", timeout=30_000)
    btn = expander.get_by_role("button", name=re.compile("运行片段束搜索精调分析")).first
    if btn.count() == 0 or not btn.is_visible():
        expander.locator("summary").first.click(force=True)
        page.wait_for_timeout(600)
    btn = expander.get_by_role("button", name=re.compile("运行片段束搜索精调分析")).first
    btn.wait_for(state="visible", timeout=30_000)
    page.wait_for_timeout(500)
    btn.click()
    expander.get_by_text("双侧夹逼与物理核验", exact=False).first.wait_for(state="visible", timeout=360_000)
    page.wait_for_timeout(3500)

    body_text = expander.inner_text()
    for token in ("双侧夹逼与物理核验", "常规中位缺口（束搜索）", "压力均值缺口（束搜索）", "年度 NPV 均值（束搜索）"):
        if token not in body_text:
            raise SystemExit(f"51 截图校验失败：专区缺少文本 {token!r}，片段：{body_text[:600]}")
    if page.locator('[data-testid="stException"]').count() > 0:
        raise SystemExit("51 截图前页面存在 stException 异常框！")
    anchor_lines = [ln for ln in body_text.splitlines() if ("×" in ln or "缺口" in ln or "万元" in ln)][:12]
    print("[SHOT-51 ANCHOR] " + " | ".join(anchor_lines), flush=True)

    def _scroll_expander_to_top() -> None:
        expander.evaluate(
            """(el) => {
                let p = el.parentElement;
                while (p && p !== document.body) {
                    const oy = getComputedStyle(p).overflowY;
                    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 20) {
                        p.scrollTop = Math.max(0, p.scrollTop + el.getBoundingClientRect().top - 78);
                    }
                    p = p.parentElement;
                }
                window.scrollBy({top: el.getBoundingClientRect().top - 78, left: 0, behavior: 'instant'});
            }"""
        )
        page.wait_for_timeout(500)

    first_chart = expander.locator('div[data-testid="stPlotlyChart"]').first
    first_chart.wait_for(state="visible", timeout=30_000)
    target_h = 2100
    for _ in range(6):
        page.set_viewport_size({"width": 1440, "height": target_h})
        _scroll_expander_to_top()
        hb = expander.bounding_box()
        cb = first_chart.bounding_box()
        assert hb is not None and cb is not None
        needed = int(cb["y"] + cb["height"] - hb["y"] + 130)
        new_target = max(1400, min(2900, needed))
        if abs(new_target - target_h) <= 5:
            target_h = new_target
            page.set_viewport_size({"width": 1440, "height": target_h})
            _scroll_expander_to_top()
            break
        target_h = new_target
    page.wait_for_timeout(1200)
    out = ASSETS_DIR / "51_streamlit_fragment_beam.png"
    page.screenshot(path=str(out), full_page=False)
    print(f"[PNG] {out.relative_to(ROOT)} ({out.stat().st_size / 1024:.1f} KB)", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", type=str, default="", help="只截取指定编号，逗号分隔（如 35,36,37 或 35–39 用逗号列出）；默认全部 20 张。")
    args = parser.parse_args()
    wanted = set(ALL_SHOTS) if not args.only else {s.strip() for s in args.only.split(",") if s.strip()}
    unknown = wanted - set(ALL_SHOTS)
    if unknown:
        parser.error(f"未知截图编号：{sorted(unknown)}（可选 {ALL_SHOTS}）")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise SystemExit("截图需要 Playwright：pip install playwright 且本机有 Chromium。") from exc

    port = _free_port()
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(ROOT / "app.py"),
        "--server.headless", "true",
        "--server.port", str(port),
        "--browser.gatherUsageStats", "false",
    ]
    print(f"[STREAMLIT] 启动命令：{' '.join(cmd)}", flush=True)
    proc = subprocess.Popen(cmd, cwd=str(ROOT), start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        _wait_healthy(port, proc)
        print(f"[STREAMLIT] 健康检查通过：http://127.0.0.1:{port}/_stcore/health -> 200 ok", flush=True)
        with sync_playwright() as p:
            launch_kwargs = {"headless": True, "args": ["--no-sandbox"]}
            exec_path = _find_chromium()
            if exec_path:
                launch_kwargs["executable_path"] = exec_path
            browser = p.chromium.launch(**launch_kwargs)
            page = browser.new_page(viewport={"width": 1440, "height": 1240}, device_scale_factor=1.5)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(2000)

            ASSETS_DIR.mkdir(parents=True, exist_ok=True)
            handlers = {"06": _shot_06, "07": _shot_07, "12": _shot_12, "13": _shot_13, "19": _shot_19, "20": _shot_20, "21": _shot_21, "27": _shot_27, "28": _shot_28, "29": _shot_29, "35": _shot_35, "36": _shot_36, "37": _shot_37, "38": _shot_38, "39": _shot_39, "43": _shot_43, "44": _shot_44, "45": _shot_45, "48": _shot_48, "51": _shot_51}
            for key in ALL_SHOTS:
                if key in wanted:
                    handlers[key](page)

            # 截图结束前顺便确认无未捕获的 Streamlit 异常堆栈框
            err_boxes = page.locator('[data-testid="stException"]').count()
            if err_boxes > 0:
                raise SystemExit(f"页面存在 {err_boxes} 个 stException 报错框，截图中止。")
            browser.close()
    finally:
        try:
            if os.name == "posix":
                os.killpg(proc.pid, signal.SIGTERM)
            else:
                proc.terminate()
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
            except ProcessLookupError:
                pass
            proc.wait(timeout=10)
        print(f"[STREAMLIT] 服务进程组已关闭（返回码 {proc.returncode}）", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
