#!/usr/bin/env python3
"""截取图 54：Streamlit 第 10 页因果非预见审计专区真实浏览器运行截图。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/capture_causal_screenshot.py
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
for p in (str(SRC_DIR), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from capture_streamlit_screenshots import (  # noqa: E402
    _click_tab_by_keyword,
    _find_chromium,
    _free_port,
    _wait_healthy,
)

OUT_PNG = ROOT / "docs" / "assets" / "54_streamlit_causal_market.png"


def main() -> int:
    port = _free_port()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [
        sys.executable, "-m", "streamlit", "run", "app.py",
        "--server.headless", "true", "--server.port", str(port),
        "--browser.gatherUsageStats", "false",
    ]
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        _wait_healthy(port, proc)
        with sync_playwright() as p:
            kw = {"headless": True, "args": ["--no-sandbox"]}
            ep = _find_chromium()
            if ep:
                kw["executable_path"] = ep
            browser = p.chromium.launch(**kw)
            page = browser.new_page(viewport={"width": 1440, "height": 1200}, device_scale_factor=1.5)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(1500)

            _click_tab_by_keyword(page, "前沿市场与风控")
            page.get_by_text("滚动 MPC 净结算收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(1000)

            summary = page.locator('[data-testid="stExpander"] summary', has_text="因果非预见双结算").first
            summary.scroll_into_view_if_needed()
            summary.click()
            page.get_by_text("策略日均净收益与尾部风险对比", exact=False).first.wait_for(state="visible", timeout=60_000)
            page.wait_for_timeout(800)

            # 网页端真实点击“运行因果审计实时重算”按钮并确认成功（与 AppTest 双重验证）
            run_btn = page.get_by_role("button", name="运行因果审计实时重算")
            run_btn.scroll_into_view_if_needed()
            run_btn.click()
            page.get_by_text("实时因果重算完成", exact=False).first.wait_for(state="visible", timeout=180_000)
            print("[OK] 网页端实时重算按钮实跑成功，页面出现实时因果重算完成提示", flush=True)
            page.wait_for_timeout(1500)

            # 检查无异常框
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("页面存在 stException 异常框，中止截图")

            # 仅隐藏侧边栏与顶栏，使用仓库验证过的滚动容器定位法把 summary 滚到视口顶 36px，设置恰好容纳到统计结论框的视口高度
            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
                [data-testid="stMainBlockContainer"], .block-container {
                    max-width: 1360px !important; padding-left: 24px !important; padding-right: 24px !important;
                }
            """)
            page.wait_for_timeout(1200)

            def _scroll_sum_and_get_span():
                return page.evaluate(
                    """(topOff) => {
                        const sums = Array.from(document.querySelectorAll('[data-testid="stExpander"] summary'));
                        const s = sums.find(el => el.innerText.includes('因果非预见双结算'));
                        const alerts = Array.from(document.querySelectorAll('[data-testid="stAlert"]'));
                        const a = alerts.find(el => el.innerText.includes('以整条 14 天路径为重采样单元'));
                        // 从里到外滚动所有可滚动祖先
                        const conts = [];
                        let p = s.parentElement;
                        while (p && p !== document.body) {
                            const oy = getComputedStyle(p).overflowY;
                            if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 20) conts.push(p);
                            p = p.parentElement;
                        }
                        for (const c of conts.reverse()) {
                            c.scrollTop = Math.max(0, c.scrollTop + (s.getBoundingClientRect().top - topOff));
                        }
                        window.scrollBy({top: s.getBoundingClientRect().top - topOff, left: 0, behavior: 'instant'});
                        const rs = s.getBoundingClientRect();
                        const ra = a.getBoundingClientRect();
                        return {top_rel: rs.top, span: ra.bottom - rs.top, left: rs.left, width: Math.max(rs.width, ra.right - rs.left)};
                    }"""
                , 36)

            info = _scroll_sum_and_get_span()
            vp_h = int(min(3300, max(1000, info["span"] + 72)))
            page.set_viewport_size({"width": 1440, "height": vp_h})
            page.wait_for_timeout(600)
            _scroll_sum_and_get_span()
            page.wait_for_timeout(600)
            OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(OUT_PNG), full_page=False)
            print(f"[OK] 已保存 {OUT_PNG.relative_to(ROOT)}，大小 {OUT_PNG.stat().st_size / 1024:.1f} KB", flush=True)
            browser.close()
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=15)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
