#!/usr/bin/env python3
"""截取图 67：Streamlit 闭式 CVaR 对拍与 DELIVER-Guard 实时防御实验真实浏览器高清拼接截图。

上半段：第 10 页「🛰️ 前沿市场与风控」-> 展开外层因果专区与内层 PARB 专区 -> 切至第 4 个 radio 选项
「🛡️ 闭式CVaR与DELIVER-Guard」-> 实点「运行批量随机对拍审计」按钮并等待成功绿条出现，截取闭式实时对拍界面。
下半段：同一浏览器会话内切到内部第 2 项 radio「🛡️ DELIVER-Guard实时配对实验」，把连续仿真天数调至 3 天，
依次实点「运行同种子配对闭环仿真」与「非预见因果扰动审计」两个按钮，截取双成功提示、实时对比表与累计收益曲线。
两段均使用与图 62 相同的 DOM 真实边界裁剪方法并拼接深蓝说明栏。

运行方式（仓库根目录）：
    PYTHONPATH=src python scripts/capture_snap_guard_screenshot.py
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT / "src"
for p in (str(SRC_DIR), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from capture_robust_policy_screenshot import _capture_cropped_box  # noqa: E402
from capture_streamlit_screenshots import (  # noqa: E402
    _click_tab_by_keyword,
    _find_chromium,
    _free_port,
    _wait_healthy,
)
from playwright.sync_api import sync_playwright  # noqa: E402

OUT_PNG = ROOT / "docs" / "assets" / "67_streamlit_closed_form_deliver_guard.png"
SCALE = 1.5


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
        with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="sg_cap_") as tmpd:
            kw = {"headless": True, "args": ["--no-sandbox"]}
            ep = _find_chromium()
            if ep:
                kw["executable_path"] = ep
            browser = p.chromium.launch(**kw)
            page = browser.new_page(viewport={"width": 1440, "height": 1300}, device_scale_factor=SCALE)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="attached", timeout=120_000)
            page.wait_for_timeout(1800)

            _click_tab_by_keyword(page, "前沿市场与风控")
            page.get_by_text("滚动 MPC 净结算收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(1000)

            outer_summary = page.locator('[data-testid="stExpander"] summary', has_text="因果非预见双结算与信息价值审计专区").first
            outer_summary.scroll_into_view_if_needed()
            if outer_summary.get_attribute("aria-expanded") != "true":
                outer_summary.click()
            page.get_by_text("选择冻结波动阶梯档位", exact=False).first.wait_for(state="attached", timeout=60_000)

            inner_summary = page.locator('[data-testid="stExpander"] summary', has_text="高波动风控 PARB-SNAP").first
            inner_summary.scroll_into_view_if_needed()
            if inner_summary.get_attribute("aria-expanded") != "true":
                inner_summary.click()
            page.wait_for_timeout(1200)

            # 切到第 4 个 radio 选项（闭式 CVaR 与 DELIVER-Guard）
            tab_sg = page.locator("label").filter(has_text="闭式CVaR与DELIVER-Guard").first
            tab_sg.scroll_into_view_if_needed()
            tab_sg.click()
            page.get_by_text("运行批量随机对拍审计", exact=False).first.wait_for(state="visible", timeout=60_000)
            page.wait_for_timeout(1500)

            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
                [data-testid="stMainBlockContainer"], .block-container {
                    max-width: 1360px !important; padding-left: 24px !important; padding-right: 24px !important;
                }
            """)
            page.wait_for_timeout(1000)

            # 实点闭式 20 组随机对拍按钮，等待成功绿条
            cf_btn = page.locator('button:visible', has_text="运行批量随机对拍审计").first
            cf_btn.scroll_into_view_if_needed()
            cf_btn.click()
            page.get_by_text("闭式与 HiGHS LP 对拍通过", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(1800)
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("上半段页面存在 stException 异常框，中止截图")
            top_out = str(Path(tmpd) / "part_top_cropped.png")
            _capture_cropped_box(page, top_out, "top", max_vp_h=3400)
            print("[OK] 上半段闭式实时对拍按钮实点成功并已裁剪", flush=True)

            # 下半段：切内部第 2 项 radio 到 DELIVER-Guard 实时配对实验
            inner_live = page.locator("label").filter(has_text="DELIVER-Guard实时配对实验").first
            inner_live.scroll_into_view_if_needed()
            inner_live.click()
            page.wait_for_timeout(2000)  # 默认首次进入已自动执行一次轻量仿真

            run_btn = page.locator('button:visible', has_text="运行同种子配对闭环仿真").first
            run_btn.scroll_into_view_if_needed()
            run_btn.click()
            page.get_by_text("配对仿真，总墙钟", exact=False).last.wait_for(state="visible", timeout=240_000)
            page.wait_for_timeout(1500)
            print("[OK] DELIVER-Guard 实时配对按钮实跑成功", flush=True)

            na_btn = page.locator('button:visible', has_text="非预见因果扰动审计").first
            na_btn.scroll_into_view_if_needed()
            na_btn.click()
            page.get_by_text("非预见性硬审计通过", exact=False).last.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(2500)
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("下半段页面存在 stException 异常框，中止截图")
            print("[OK] DELIVER-Guard 非预见性审计按钮实跑通过，双成功提示同时保留", flush=True)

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
            font = ImageFont.truetype(font_path, 23)
            label = (
                "▲ 上半：6 折点闭式 CVaR 实时参数调节与批量 LP 对拍按钮实测   ｜   "
                "▼ 下半：DELIVER-Guard 实时同种子配对与非预见因果审计按钮实测"
            )
            bbox = draw.textbbox((0, 0), label, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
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
