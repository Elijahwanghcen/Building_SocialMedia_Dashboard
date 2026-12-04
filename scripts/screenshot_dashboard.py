"""Screenshot every dashboard page at 1440x900 into reports/screenshots/ (dev/QA helper).

Usage: python scripts/screenshot_dashboard.py [--port 8501] [--out reports/screenshots]
Needs `reeltracker serve` (or streamlit) already running on the port.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = [("1_this_week", ""), ("2_reel_gallery", "reel_gallery"), ("3_whats_working", "whats_working"),
         ("4_property_profiles", "property_profiles"), ("4b_trends", "trends"), ("5_digests", "digests"), ("6_data_export", "data_export")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8501)
    ap.add_argument("--out", default="reports/screenshots")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        for name, path in PAGES:
            page.goto(f"http://localhost:{args.port}/{path}", wait_until="networkidle", timeout=60000)
            page.wait_for_selector('[data-testid="stMainBlockContainer"], [data-testid="stAppViewBlockContainer"]',
                                   timeout=60000)
            page.wait_for_timeout(1500)
            for _ in range(60):  # wait for Streamlit's "Running..." indicator to clear
                if not page.locator('[data-testid="stStatusWidget"]').is_visible():
                    break
                page.wait_for_timeout(500)
            page.wait_for_timeout(2500)  # let plotly finish drawing
            errors = page.locator('[data-testid="stException"]').count()
            dest = out / f"{name}.png"
            page.screenshot(path=str(dest), full_page=True)
            print(f"{dest}  exceptions_on_page={errors}")
        browser.close()


if __name__ == "__main__":
    main()
