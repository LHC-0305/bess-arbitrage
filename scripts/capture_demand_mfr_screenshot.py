#!/usr/bin/env python3
"""截取图 71：Streamlit 月度需量电费盾与 MFR 交割保全中枢真实浏览器运行截图（上下双段拼接）。

上半段：展开需量盾测算台，默认连续三班制造模板与 0.92 目标比例，截取实时计算后的 4 模式汇总表与关口功率曲线；
下半段：点击内部 radio 切换至「MFR 交割保全与 4 倍样本独立盲测」，截取病理样本与盲测冻结结果展示。

运行方式（仓库根目录，需先生成 docs/demand_shield_study.json，可选 docs/blind_study_v2.json）：
    PYTHONPATH=src python scripts/capture_demand_mfr_screenshot.py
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

from capture_streamlit_screenshots import (  # noqa: E402
    _click_tab_by_keyword,
    _find_chromium,
    _free_port,
    _wait_healthy,
)
from playwright.sync_api import sync_playwright  # noqa: E402

OUT_PNG = ROOT / "docs" / "assets" / "71_streamlit_demand_mfr_panel.png"


def _shot_viewport_below(page, out_path: str, top_css_y: float, height_css: float = 1280.0) -> None:
    page.wait_for_timeout(800)
    clip_y = max(0.0, float(top_css_y))
    clip = {"x": 45.0, "y": clip_y, "width": 1330.0, "height": height_css}
    page.screenshot(path=out_path, clip=clip, animations="disabled")
    im = Image.open(out_path)
    if im.height < 500 or im.width < 800:
        raise SystemExit(f"视口裁剪截图尺寸异常：{im.width}x{im.height}")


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
        with sync_playwright() as p, tempfile.TemporaryDirectory(prefix="dm_cap_") as tmpd:
            kw = {"headless": True, "args": ["--no-sandbox"]}
            ep = _find_chromium()
            if ep:
                kw["executable_path"] = ep
            browser = p.chromium.launch(**kw)
            page = browser.new_page(viewport={"width": 1440, "height": 1600}, device_scale_factor=1.5)
            page.goto(f"http://127.0.0.1:{port}", wait_until="domcontentloaded", timeout=120_000)
            page.get_by_text("首年毛套利收益", exact=False).first.wait_for(state="attached", timeout=120_000)
            page.wait_for_timeout(1500)

            _click_tab_by_keyword(page, "前沿市场与风控")
            page.get_by_text("滚动 MPC 净结算收益", exact=False).first.wait_for(state="visible", timeout=120_000)
            page.wait_for_timeout(800)

            for key_txt in ("因果非预见双结算与信息价值审计专区", "高波动风控 PARB-SNAP"):
                s = page.locator('[data-testid="stExpander"] summary', has_text=key_txt).first
                s.scroll_into_view_if_needed()
                if "keyboard_arrow_down" not in (s.inner_text() or ""):
                    s.click()
                    page.wait_for_timeout(1200)

            page.add_style_tag(content="""
                section[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
                header[data-testid="stHeader"], [data-testid="stDecoration"] { display: none !important; }
            """)
            page.wait_for_timeout(800)

            es = page.locator('[data-testid="stExpander"] summary', has_text="月度最大需量电费盾与 MFR 交割保全中枢").first
            es.scroll_into_view_if_needed()
            page.wait_for_timeout(800)
            alert_loc = page.locator('div[data-testid="stAlert"]').filter(has_text="测算完成").last
            if "keyboard_arrow_down" not in (es.inner_text() or "") or not alert_loc.is_visible():
                es.click()
                page.wait_for_timeout(2500)
            if not alert_loc.is_visible():
                raise SystemExit("需量盾面板展开后测算完成提示条仍不可见，中止截图")
            page.wait_for_timeout(2000)
            page.evaluate("window.scrollBy(0, -90)")
            page.wait_for_timeout(1200)
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("增量面板存在 stException 异常框，中止截图")
            box_es = es.bounding_box()
            top_out = str(Path(tmpd) / "dm_top.png")
            _shot_viewport_below(page, top_out, box_es["y"] - 8.0, height_css=1005.0)
            print("[OK] 上半段需量盾测算台真实渲染截图完成", flush=True)

            mfr_lbl = page.locator("label").filter(has_text="MFR 交割保全与 4 倍样本独立盲测").last
            mfr_lbl.scroll_into_view_if_needed()
            mfr_lbl.click()
            page.get_by_text("特定病理样本根因解剖", exact=False).first.wait_for(state="attached", timeout=60_000)
            page.wait_for_timeout(2500)
            if page.locator('[data-testid="stException"]').count() > 0:
                raise SystemExit("MFR 子视图存在 stException 异常框，中止截图")
            es2 = page.locator('[data-testid="stExpander"] summary', has_text="月度最大需量电费盾与 MFR 交割保全中枢").first
            page.evaluate("el => el.scrollIntoView({block: 'start'})", arg=es2.element_handle())
            page.evaluate("window.scrollBy(0, -70)")
            page.wait_for_timeout(1000)
            box_es2 = es2.bounding_box()
            bot_out = str(Path(tmpd) / "dm_bot.png")
            _shot_viewport_below(page, bot_out, box_es2["y"] - 8.0, height_css=1150.0)
            print("[OK] 下半段 MFR 与盲测展示真实渲染截图完成", flush=True)
            browser.close()

            im_t, im_b = Image.open(top_out).convert("RGB"), Image.open(bot_out).convert("RGB")
            w = min(im_t.width, im_b.width)
            if im_t.width != w:
                im_t = im_t.crop(((im_t.width - w) // 2, 0, (im_t.width - w) // 2 + w, im_t.height))
            if im_b.width != w:
                im_b = im_b.crop(((im_b.width - w) // 2, 0, (im_b.width - w) // 2 + w, im_b.height))
            bar_h = 74
            canvas = Image.new("RGB", (w, im_t.height + bar_h + im_b.height), "#FFFFFF")
            canvas.paste(im_t, (0, 0))
            canvas.paste(im_b, (0, im_t.height + bar_h))
            draw = ImageDraw.Draw(canvas)
            draw.rectangle((0, im_t.height, w, im_t.height + bar_h), fill="#1E3A5F")
            fp = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc")
            font = ImageFont.truetype(str(fp), 21) if fp.exists() else ImageFont.load_default()
            label = "▲ 上半：月度需量盾 4 模式测算与关口曲线实测   ｜   ▼ 下半：MFR 根因解剖与盲测数据展示"
            bbox = draw.textbbox((0, 0), label, font=font)
            draw.text(((w - (bbox[2] - bbox[0])) / 2, im_t.height + (bar_h - (bbox[3] - bbox[1])) / 2 - bbox[1]), label, fill="#FFFFFF", font=font)
            OUT_PNG.parent.mkdir(parents=True, exist_ok=True)
            canvas.save(str(OUT_PNG), format="PNG", optimize=True)
            print(f"[OK] 已保存 {OUT_PNG.name}（{OUT_PNG.stat().st_size:,} 字节，{canvas.width}x{canvas.height}px）", flush=True)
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
