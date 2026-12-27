#!/usr/bin/env python3
"""截取图 62：Streamlit PARB-SNAP 高波动风控与山东五段电价精算专区真实浏览器高清拼接图。

上半段：第 10 页「🛰️ 前沿市场与风控」-> 展开外层「因果非预见双结算与信息价值审计专区」-> 展开内层
「高波动风控 PARB-SNAP 与 2026.10 山东五段电价精算专区」，截取默认「冻结大样本基准与吞吐」标签页。
下半段：同一浏览器会话切到「实时 PARB 配对实验台」标签页，使用面板默认连续仿真天数，
依次实点「运行同种子配对闭环仿真」与「非预见因果扰动审计」按钮，截取参数区、双成功提示与实时结果。
两段均按目标 DOM 元素的真实视口边界做像素级裁剪后拼接深蓝说明栏，避免滚动残留或截断。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/capture_robust_policy_screenshot.py
"""

from __future__ import annotations

import math
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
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

OUT_PNG = ROOT / "docs" / "assets" / "62_streamlit_robust_policy_panel.png"
SCALE = 1.5


def _measure_box_rect(page, mode: str) -> dict[str, float]:
    """滚动目标内层 expander 至视口顶部附近，返回 {left, top, right, bottom} 真实视口像素坐标。"""
    return page.evaluate(
        """(args) => {
            const [mode, topOff] = args;
            const isVis = el => !!(el && el.getClientRects && el.getClientRects().length > 0);
            const sums = Array.from(document.querySelectorAll('[data-testid="stExpander"] summary'));
            const sInner = sums.find(el => el.innerText.includes('高波动风控 PARB-SNAP'));
            if (!sInner) return {left: 0, top: 0, right: 1200, bottom: 600, found: false};
            const box = sInner.closest('[data-testid="stExpander"]') || sInner.parentElement;
            // Scroll sInner toward topOff within all scrollable ancestors + window
            for (let pass = 0; pass < 4; pass++) {
                const curTop = sInner.getBoundingClientRect().top;
                const delta = curTop - topOff;
                if (Math.abs(delta) < 2) break;
                let p = sInner.parentElement;
                while (p && p !== document.body) {
                    const oy = getComputedStyle(p).overflowY;
                    if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 10) {
                        p.scrollTop += delta;
                    }
                    p = p.parentElement;
                }
                window.scrollBy({top: delta, left: 0, behavior: 'instant'});
            }
            const br = box.getBoundingClientRect();
            // Compute the maximum visible bottom inside the active tab panel of this box
            let maxB = br.bottom;
            const visNodes = Array.from(box.querySelectorAll('div[data-testid="stMarkdownContainer"], [data-testid="stDataFrame"], [data-testid="stPlotlyChart"], [data-testid="stDownloadButton"], [data-testid="stAlert"], [data-testid="stSlider"], [data-testid="stSelectbox"], [data-testid="stRadio"], [data-testid="stMultiSelect"]')).filter(isVis);
            for (const el of visNodes) {
                const r = el.getBoundingClientRect();
                if (r.bottom > maxB) maxB = r.bottom;
            }
            // Use box bottom when active panel fits well inside box, else maxB (guard against hidden sibling heights)
            const boxBottomUsed = Math.min(br.bottom, maxB);
            const left = Math.max(0, Math.min(br.left, sInner.getBoundingClientRect().left));
            const width = Math.max(br.width, sInner.getBoundingClientRect().width);
            return {
                left, top: sInner.getBoundingClientRect().top,
                right: left + width, bottom: Math.max(boxBottomUsed, maxB - 8),
                found: true,
            };
        }""",
        [mode, 24.0],
    )


def _capture_cropped_box(page, tmp_path: str, mode: str, max_vp_h: int) -> tuple[str, tuple[int, int, int, int]]:
    """对齐并调整视口高度，使目标框完整处于视口内部，随后截取并按真实矩形裁剪。"""
    info = _measure_box_rect(page, mode)
    need_h = int(min(max_vp_h, max(1250, math.ceil(info["bottom"] - 24.0) + 80)))
    if need_h > page.viewport_size["height"]:
        page.set_viewport_size({"width": 1440, "height": need_h})
        page.wait_for_timeout(700)
    # Second pass alignment so coordinates are exact for the final viewport
    info = _measure_box_rect(page, mode)
    # If bottom still exceeds viewport, expand viewport once more (up to max_vp_h)
    if info["bottom"] > need_h - 20 and need_h < max_vp_h:
        need_h = min(max_vp_h, int(math.ceil(info["bottom"] + 60)))
        page.set_viewport_size({"width": 1440, "height": need_h})
        page.wait_for_timeout(700)
        info = _measure_box_rect(page, mode)
    raw_png = tmp_path + f"_{mode}_raw.png"
    page.screenshot(path=raw_png, full_page=False)

    im = Image.open(raw_png).convert("RGB")
    pad = 14
    x0 = max(0, int(math.floor(info["left"] * SCALE)) - int(pad * SCALE))
    y0 = max(0, int(math.floor(info["top"] * SCALE)) - int(pad * SCALE))
    x1 = min(im.width, int(math.ceil(info["right"] * SCALE)) + int(pad * SCALE))
    y1 = min(im.height, int(math.ceil(info["bottom"] * SCALE)) + int(pad * SCALE))
    if y1 - y0 < 500:
        raise SystemExit(f"裁剪矩形高度异常过小：{y0}..{y1}（原始 info={info}）")
    im.crop((x0, y0, x1, y1)).save(tmp_path, format="PNG", optimize=True)
    print(f"[OK] {mode} 段已按 DOM 真实边界裁剪：画布 {x1 - x0}x{y1 - y0}px，边界={ {k: round(v, 1) for k, v in info.items() if isinstance(v, float)} }", flush=True)
    return tmp_path, (x0, y0, x1, y1)


def main() -> int:
    port = _free_port()
    env = dict(os.environ)
    env["OMP_NUM_THREADS"] = "1"
    env["OPENBLAS_NUM_THREADS"] = "1"
    env["MKL_NUM_THREADS"] = "1"
    env["PYTHONPATH"] = str(SRC_DIR) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [
        sys.executable, "-m", "streamlit", "run", "app.py",
        "--server.headless", "true", "--server.port", str(port),
        "--browser.gatherUsageStats", "false",
    ]
    proc = subprocess.Popen(
        cmd, cwd=str(ROOT), env=env, start_new_session=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
    )
    try:
        _wait_healthy(port, proc)
        with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="rp_cap_") as tmpd:
            kw = {"headless": True, "args": ["--no-sandbox"]}
            ep = _find_chromium()
            if ep:
                kw["executable_path"] = ep
            browser = p.chromium.launch(**kw)
            page = browser.new_page(viewport={"width": 1440, "height": 1300}, device_scale_factor=SCALE)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="attached", timeout=120_000)
            page.wait_for_timeout(2000)

            _click_tab_by_keyword(page, "前沿市场与风控")
            page.get_by_text("滚动 MPC 净结算收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(1200)

            # 先展开外层因果专区折叠框（内层嵌套在外层内部，不展开外层不可见）
            outer_summary = page.locator('[data-testid="stExpander"] summary', has_text="因果非预见双结算与信息价值审计专区").first
            outer_summary.scroll_into_view_if_needed()
            if outer_summary.get_attribute("aria-expanded") != "true":
                outer_summary.click()
            page.get_by_text("选择冻结波动阶梯档位", exact=False).first.wait_for(state="attached", timeout=60_000)

            inner_summary = page.locator('[data-testid="stExpander"] summary', has_text="高波动风控 PARB-SNAP").first
            inner_summary.scroll_into_view_if_needed()
            if inner_summary.get_attribute("aria-expanded") != "true":
                inner_summary.click()
            page.get_by_text("选择冻结波动阶梯档位", exact=False).first.wait_for(state="visible", timeout=60_000)
            page.wait_for_timeout(2500)
            print("[OK] 外层因果专区与内层高波动风控 PARB-SNAP 专区均已在浏览器展开", flush=True)

            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
                [data-testid="stMainBlockContainer"], .block-container {
                    max-width: 1360px !important; padding-left: 24px !important; padding-right: 24px !important;
                }
            """)
            page.wait_for_timeout(1200)

            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("上半段展开后页面存在 stException 异常框，中止截图")

            # ========== 上半段：默认「冻结大样本基准与吞吐」标签页 ==========
            top_out = str(Path(tmpd) / "part_top_cropped.png")
            _capture_cropped_box(page, top_out, "top", max_vp_h=3200)

            # ========== 下半段准备：切实时 PARB 实验台并实点两个按钮 ==========
            tab_live = page.locator("label").filter(has_text="实时 PARB 配对实验台").first
            tab_live.scroll_into_view_if_needed()
            tab_live.click()
            page.wait_for_timeout(1500)

            run_btn = page.get_by_role("button", name="运行同种子配对闭环仿真", exact=False).first
            run_btn.scroll_into_view_if_needed()
            run_btn.click()
            page.get_by_text("配对仿真，总墙钟", exact=False).first.wait_for(state="visible", timeout=240_000)
            print("[OK] 实时 PARB 配对仿真按钮实跑成功", flush=True)
            page.wait_for_timeout(1500)

            na_btn = page.get_by_role("button", name="非预见因果扰动审计", exact=False).first
            na_btn.scroll_into_view_if_needed()
            na_btn.click()
            page.get_by_text("非预见性硬审计通过", exact=False).first.wait_for(state="visible", timeout=120_000)
            print("[OK] 非预见因果扰动审计按钮实跑通过，页面同时保留两条实测成功提示", flush=True)
            page.wait_for_timeout(2500)
            page.get_by_text("配对仿真，总墙钟", exact=False).first.wait_for(state="visible", timeout=30_000)

            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("下半段页面存在 stException 异常框，中止截图")

            bot_out = str(Path(tmpd) / "part_bot_cropped.png")
            _capture_cropped_box(page, bot_out, "bot", max_vp_h=3600)
            browser.close()

            im_t = Image.open(top_out).convert("RGB")
            im_b = Image.open(bot_out).convert("RGB")
            w = min(im_t.width, im_b.width)
            if im_t.width != w:
                x0 = (im_t.width - w) // 2
                im_t = im_t.crop((x0, 0, x0 + w, im_t.height))
            if im_b.width != w:
                x0 = (im_b.width - w) // 2
                im_b = im_b.crop((x0, 0, x0 + w, im_b.height))
            bar_h = 78
            canvas = Image.new("RGB", (w, im_t.height + bar_h + im_b.height), "#FFFFFF")
            canvas.paste(im_t, (0, 0))
            canvas.paste(im_b, (0, im_t.height + bar_h))
            draw = ImageDraw.Draw(canvas)
            draw.rectangle((0, im_t.height, w, im_t.height + bar_h), fill="#1E3A5F")
            font_path = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
            font = ImageFont.truetype(font_path, 24)
            label = (
                "▲ 上半：冻结大样本基准（8x 波动档 9 策略实测表 + 象限气泡图 + N=1024 吞吐）   ｜   "
                "▼ 下半：同会话实点配对仿真与非预见审计按钮真实结果"
            )
            bbox = draw.textbbox((0, 0), label, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            draw.text(((w - tw) / 2, im_t.height + (bar_h - th) / 2 - bbox[1]), label, fill="#FFFFFF", font=font)

            OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
            canvas.save(str(OUT_PNG), format="PNG", optimize=True)
            print(
                f"[OK] 已保存 {OUT_PNG.relative_to(ROOT)}，尺寸 {canvas.width}x{canvas.height}px，"
                f"大小 {OUT_PNG.stat().st_size / 1024:.1f} KB",
                flush=True,
            )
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
