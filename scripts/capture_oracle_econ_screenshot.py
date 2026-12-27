#!/usr/bin/env python3
"""截取图 75：MFR-Econ v2 与全知 LP 基准台真实浏览器运行界面（Playwright 实测）。"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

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
from playwright.sync_api import sync_playwright  # noqa: E402

OUT_PNG = ROOT / "docs" / "assets" / "75_streamlit_oracle_econ_panel.png"


def main() -> int:
    port = _free_port()
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.Popen(
        [sys.executable, "-m", "streamlit", "run", "app.py", "--server.headless", "true", "--server.port", str(port), "--browser.gatherUsageStats", "false"],
        cwd=str(ROOT), env=env, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        _wait_healthy(port, proc)
        with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="oe_cap_") as tmpd:
            kw = {"headless": True, "args": ["--no-sandbox"]}
            ep = _find_chromium()
            if ep:
                kw["executable_path"] = ep
            browser = p.chromium.launch(**kw)
            page = browser.new_page(viewport={"width": 1440, "height": 1700}, device_scale_factor=1.5)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="attached", timeout=120_000)
            page.wait_for_timeout(1500)
            _click_tab_by_keyword(page, "前沿市场与风控")
            page.get_by_text("滚动 MPC 净结算收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(800)
            # 先确保父级 PARB-SNAP 专区展开（绝不能点关）
            par = page.locator('[data-testid="stExpander"] summary', has_text="高波动风控 PARB-SNAP 与 2026.10").first
            par.scroll_into_view_if_needed()
            if "keyboard_arrow_down" not in (par.inner_text() or ""):
                par.click()
                page.wait_for_timeout(1200)
            # 收起同级大面板以精简视口
            for key_txt in ("因果非预见双结算与信息价值审计专区", "月度最大需量电费盾与 MFR 交割保全中枢"):
                s = page.locator('[data-testid="stExpander"] summary', has_text=key_txt).first
                s.scroll_into_view_if_needed()
                if "keyboard_arrow_down" in (s.inner_text() or ""):
                    s.click()
                    page.wait_for_timeout(800)
            par = page.locator('[data-testid="stExpander"] summary', has_text="高波动风控 PARB-SNAP 与 2026.10").first
            if "keyboard_arrow_down" not in (par.inner_text() or ""):
                par.click()
                page.wait_for_timeout(1000)
            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
            """)
            page.wait_for_timeout(600)
            es = page.locator('[data-testid="stExpander"] summary', has_text="MFR-Econ v2 与全知 LP 需量基准台").first
            es.scroll_into_view_if_needed()
            if "keyboard_arrow_down" not in (es.inner_text() or ""):
                es.click()
                page.wait_for_timeout(1500)
            alert_loc = page.locator('div[data-testid="stAlert"]').filter(has_text="已加载正式冻结结果").last
            alert_loc.wait_for(state="visible", timeout=60_000)
            page.evaluate("el => el.scrollIntoView({block: 'start'})", arg=es.element_handle())
            page.evaluate("window.scrollBy(0, -75)")
            page.wait_for_timeout(1000)
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("新面板存在 stException 异常框，中止截图")
            box = es.bounding_box()
            tmp_png = str(Path(tmpd) / "oe.png")
            page.screenshot(path=tmp_png, clip={"x": 45.0, "y": max(0.0, box["y"] - 8.0), "width": 1330.0, "height": 1055.0}, animations="disabled")
            im = Image.open(tmp_png).convert("RGB")
            im.save(OUT_PNG, format="PNG")
            print(f"[OK] 图75真实浏览器截图已保存：{im.width}x{im.height}，{OUT_PNG.stat().st_size:,} B")
            browser.close()
    finally:
        proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
