#!/usr/bin/env python3
"""Capture the public MindSpace prototype landing page."""
from __future__ import annotations
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

def main() -> None:
    if len(sys.argv)!=3: raise SystemExit("usage: capture_public_page.py URL OUTPUT_PNG")
    url, output=sys.argv[1:]
    target=Path(output); target.parent.mkdir(parents=True,exist_ok=True)
    with sync_playwright() as p:
        browser=p.chromium.launch()
        page=browser.new_page(viewport={"width":1600,"height":1100},device_scale_factor=1)
        response=page.goto(url,wait_until="domcontentloaded",timeout=90000)
        if response is None or response.status >= 400:
            raise RuntimeError(f"Public prototype returned HTTP {response.status if response else 'no response'}")
        page.wait_for_timeout(8000)
        title=page.title().strip()
        body=page.locator("body").inner_text(timeout=15000).strip()
        if not title and len(body)<80:
            raise RuntimeError("Page rendered no useful visible content")
        page.screenshot(path=str(target),full_page=True,animations="disabled")
        browser.close()

if __name__=="__main__": main()
