#!/usr/bin/env python3
"""截取图 58：Streamlit 大规模因果蒙特卡洛专区真实浏览器运行高清拼接图。

上半段展示：专区标题 + 核心 KPI + 全量策略表 + 配对检验表 + N_sub LP 子集表 + 2×2 因子交互表；
下半段展示：同页底部“实时向量化引擎演示重算”滑块、按钮与实点后的成功提示框及结果表。
两段均来自同一连续浏览器会话的真实视口截图（中间加分隔说明条），不做任何内容伪造。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/capture_massive_mc_screenshot.py
"""

from __future__ import annotations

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

OUT_PNG = ROOT / "docs" / "assets" / "58_streamlit_massive_mc.png"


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
        with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="mm_cap_") as tmpd:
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
            page.wait_for_timeout(1200)

            summary = page.locator('[data-testid="stExpander"] summary', has_text="大规模因果蒙特卡洛").first
            summary.scroll_into_view_if_needed()
            summary.click()
            page.get_by_text("全量独立路径数", exact=False).first.wait_for(state="visible", timeout=60_000)
            page.wait_for_timeout(1000)

            # 展开后 3 张 Plotly 大图较重，等待其 canvas/svg 渲染稳定
            page.locator('[data-testid="stPlotlyChart"]:visible').first.wait_for(state="visible", timeout=60_000)
            page.wait_for_timeout(2000)

            # 滑块调至最小值 100 条路径，实点实时重算按钮快速完成闭环
            slider = page.get_by_role("slider", name="实时路径数 N", exact=False)
            slider.focus()
            for _ in range(30):
                page.keyboard.press("ArrowLeft")
            page.wait_for_timeout(500)

            run_btn = page.get_by_role("button", name="运行万级向量化引擎实时演示重算", exact=False)
            run_btn.scroll_into_view_if_needed()
            run_btn.click()
            page.get_by_text("实时向量化重算完成", exact=False).first.wait_for(state="visible", timeout=180_000)
            print("[OK] 网页端实时向量化重算按钮实跑成功，页面出现成功提示", flush=True)
            page.wait_for_timeout(1800)

            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("页面存在 stException 异常框，中止截图")

            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
                [data-testid="stMainBlockContainer"], .block-container {
                    max-width: 1360px !important; padding-left: 24px !important; padding-right: 24px !important;
                }
            """)
            page.wait_for_timeout(1200)

            def _measure_and_align(mode: str, top_off: int = 30) -> dict[str, float]:
                return page.evaluate(
                    """(args) => {
                        const [mode, topOff] = args;
                        const sums = Array.from(document.querySelectorAll('[data-testid="stExpander"] summary'));
                        const s = sums.find(el => el.innerText.includes('大规模因果蒙特卡洛'));
                        const box = s.closest('[data-testid="stExpander"]') || s.parentElement;
                        const frames = Array.from(box.querySelectorAll('[data-testid="stDataFrame"]'));
                        // frames 顺序: 0 full_rows, 1 full_pairwise, 2 sub_rows, 3 eff_tbl, 4 stress_rows, (5 实时结果表)
                        const topEl = (mode === 'top') ? s : Array.from(box.querySelectorAll('h4')).find(h => h.innerText.includes('实时向量化引擎演示重算'));
                        const botEl = (mode === 'top') ? frames[3] : frames[frames.length - 1];
                        const align = () => {
                            const conts = [];
                            let p = s.parentElement;
                            while (p && p !== document.body) {
                                const oy = getComputedStyle(p).overflowY;
                                if ((oy === 'auto' || oy === 'scroll') && p.scrollHeight > p.clientHeight + 20) conts.push(p);
                                p = p.parentElement;
                            }
                            const delta = s.getBoundingClientRect().top - topOff;
                            if (mode === 'bottom_only_window') {
                                window.scrollBy({top: topEl.getBoundingClientRect().top - topOff, left: 0, behavior: 'instant'});
                            }
                            for (const c of conts.reverse()) {
                                const dt = topEl.getBoundingClientRect().top - topOff;
                                c.scrollTop = Math.max(0, c.scrollTop + dt);
                            }
                            window.scrollBy({top: topEl.getBoundingClientRect().top - topOff, left: 0, behavior: 'instant'});
                            return delta;
                        };
                        align();
                        const rs = topEl.getBoundingClientRect();
                        const rb = botEl.getBoundingClientRect();
                        return {top_rel: rs.top, span: rb.bottom - rs.top, frames_count: frames.length, left: rs.left};
                    }""",
                    [mode, top_off],
                )

            # --- 上半段：summary 到第 4 张表（2×2 因子表） ---
            info_top = _measure_and_align("top")
            print(f"[INFO] 上半段 frames={info_top['frames_count']} span={info_top['span']:.0f}px", flush=True)
            vp_top = int(min(3400, max(1400, info_top["span"] + 66)))
            page.set_viewport_size({"width": 1440, "height": vp_top})
            page.wait_for_timeout(800)
            _measure_and_align("top")
            page.wait_for_timeout(800)
            top_png = str(Path(tmpd) / "part_top.png")
            page.screenshot(path=top_png, full_page=False)

            # --- 下半段：实时重算标题到实时结果表 ---
            info_bot = _measure_and_align("bottom")
            vp_bot = int(min(2200, max(900, info_bot["span"] + 70)))
            page.set_viewport_size({"width": 1440, "height": vp_bot})
            page.wait_for_timeout(800)
            _measure_and_align("bottom")
            page.wait_for_timeout(800)
            bot_png = str(Path(tmpd) / "part_bot.png")
            page.screenshot(path=bot_png, full_page=False)
            browser.close()

            # 使用 Pillow 拼接并插入清晰分隔说明栏
            im_t = Image.open(top_png).convert("RGB")
            im_b = Image.open(bot_png).convert("RGB")
            # 两张图在相同 viewport 宽度下渲染，取共同宽度裁齐
            w = min(im_t.width, im_b.width)
            im_t = im_t.crop((0, 0, w, im_t.height))
            im_b = im_b.crop((0, 0, w, im_b.height))
            bar_h = 64
            canvas = Image.new("RGB", (w, im_t.height + bar_h + im_b.height), "#FFFFFF")
            canvas.paste(im_t, (0, 0))
            canvas.paste(im_b, (0, im_t.height + bar_h))
            draw = ImageDraw.Draw(canvas)
            draw.rectangle((0, im_t.height, w, im_t.height + bar_h), fill="#1E3A5F")
            font_path = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
            font = ImageFont.truetype(font_path, 24)
            label = (
                "▲ 上半：冻结基准全量与 N=128 子集 / 2×2 因子真跑表   ｜   "
                "▼ 下半：同页底部滑块与按钮实点后的实时重算结果（同一浏览器会话连续截取拼接）"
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
